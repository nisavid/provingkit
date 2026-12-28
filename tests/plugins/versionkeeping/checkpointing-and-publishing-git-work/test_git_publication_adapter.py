import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from functools import lru_cache
from pathlib import Path
from unittest import mock


REPOSITORY = Path(__file__).resolve().parents[4]
SKILL_DIR = (
    REPOSITORY / "plugins/versionkeeping/skills/checkpointing-and-publishing-git-work"
)
SCRIPTS = SKILL_DIR / "scripts"
CLI = SCRIPTS / "plan_git_publication.py"
sys.path.insert(0, str(SCRIPTS))

import git_publication.adapter as adapter  # noqa: E402
from git_publication.adapter import (  # noqa: E402
    MalformedRequest,
    parse_request,
    plan_repository,
)
from git_publication.deletion import (  # noqa: E402
    execute_remote_ref_deletion,
    plan_remote_ref_deletion,
)
from git_publication.execution import execute_repository  # noqa: E402


def git(repo, *args, env=None):
    with tempfile.TemporaryDirectory() as home:
        merged = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        merged.update(
            {
                "HOME": home,
                "XDG_CONFIG_HOME": str(Path(home) / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
        )
        if env:
            merged.update(env)
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            env=merged,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        ).stdout.strip()


def git_ignoring_command_config(key_pattern):
    """Stand in for a Git that does not read some command configuration.

    Returns a `subprocess.run` replacement that drops the matching keys from
    the `GIT_CONFIG_COUNT` environment of every child before starting it.
    """
    real_run = subprocess.run

    def run(arguments, *args, **kwargs):
        env = kwargs.get("env")
        if env is not None and "GIT_CONFIG_COUNT" in env:
            env = dict(env)
            pairs = [
                (env.pop(f"GIT_CONFIG_KEY_{index}"), env.pop(f"GIT_CONFIG_VALUE_{index}"))
                for index in range(int(env["GIT_CONFIG_COUNT"]))
            ]
            pairs = [pair for pair in pairs if not re.fullmatch(key_pattern, pair[0])]
            env["GIT_CONFIG_COUNT"] = str(len(pairs))
            for index, (key, value) in enumerate(pairs):
                env[f"GIT_CONFIG_KEY_{index}"] = key
                env[f"GIT_CONFIG_VALUE_{index}"] = value
            kwargs["env"] = env
        return real_run(arguments, *args, **kwargs)

    return run


@lru_cache(maxsize=None)
def switches_off_configured_hooks(git_executable):
    """Try one Git executable, apart from the adapter's own check.

    True when Git runs a hook that its configuration defines, and does not run
    it once the hook's event is switched off. An older Git does not run such a
    hook at all. The adapter refuses the hook on that Git, so a test that
    defines one expects the refusal there.
    """
    with tempfile.TemporaryDirectory() as scratch:
        environment = {
            "HOME": scratch,
            "XDG_CONFIG_HOME": str(Path(scratch) / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
            "LC_ALL": "C",
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        marker = Path(scratch) / "hook-ran"

        def hook_runs(event, *options):
            marker.unlink(missing_ok=True)
            subprocess.run(
                [git_executable, "-C", scratch, *options, "hook", "run", event],
                check=False,
                capture_output=True,
                env=environment,
            )
            return marker.exists()

        subprocess.run(
            [git_executable, "init", "-q", scratch],
            check=True,
            capture_output=True,
            env=environment,
        )
        events = ("pre-push", "reference-transaction")
        with (Path(scratch) / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                f'[hook "probe"]\n\tcommand = "touch {shlex.quote(str(marker))}"\n'
                + "".join(f"\tevent = {event}\n" for event in events)
            )
        return all(
            hook_runs(event) and not hook_runs(event, "-c", f"hook.{event}.enabled=false")
            for event in events
        )


def commit(repo, name):
    (Path(repo) / name).write_text(name, encoding="utf-8")
    git(repo, "add", "--", name)
    git(repo, "commit", "-m", name)
    return git(repo, "rev-parse", "HEAD")


def raw_request(start, source, **overrides):
    value = {
        "schema_version": 2,
        "start_head": start,
        "source_sha": source,
        "task_owned_commits": [source] if source != start else [],
        "adopted_commits": [],
        "removal_authorized_commits": [],
        "explicit_destination": {"remote": "publish", "ref": "refs/heads/topic"},
        "default_branch_policy": None,
        "allow_create": False,
        "creation_base_ref": None,
    }
    value.update(overrides)
    return value


class RequestTests(unittest.TestCase):
    def test_executable_git_configuration_classes_are_closed(self):
        cases = {
            "core.alternateRefsCommand": "core.alternateRefsCommand",
            "core.askPass": "core.askPass",
            "core.fsmonitor": "core.fsmonitor",
            "core.gitProxy": "core.gitProxy",
            "core.hooksPath": "core.hooksPath",
            "core.sshCommand": "core.sshCommand",
            "include.path": "include*.path",
            "include..path": "include*.path",
            "includeIf.onbranch:topic.path": "include*.path",
            "includeIf..path": "include*.path",
            "protocol.allow": "protocol.*.allow",
            "protocol..allow": "protocol.*.allow",
            "protocol.ext.allow": "protocol.*.allow",
            "protocol.a.b.allow": "protocol.*.allow",
            "filter.attack.clean": "filter.*.(clean|smudge|process)",
            "filter.attack.smudge": "filter.*.(clean|smudge|process)",
            "filter.attack.process": "filter.*.(clean|smudge|process)",
            "filter..clean": "filter.*.(clean|smudge|process)",
            "filter..smudge": "filter.*.(clean|smudge|process)",
            "filter..process": "filter.*.(clean|smudge|process)",
            "hook.attack.command": "hook.*.command",
            "hook..command": "hook.*.command",
            "hook.a\rb.command": "hook.*.command",
            "hook.a\nb.command": "hook.*.command",
            "gpg.program": "gpg.program",
            "gpg.openpgp.program": "gpg.*.program",
            "gpg..program": "gpg.*.program",
            "gpg.ssh.defaultKeyCommand": "gpg.ssh.defaultKeyCommand",
            "credential.helper": "credential.*.helper",
            "credential..helper": "credential.*.helper",
            "credential.example.com.helper": "credential.*.helper",
            "diff.external": "diff.external",
            "diff.attack.command": "diff.*.(command|textconv)",
            "diff.attack.textconv": "diff.*.(command|textconv)",
            "diff..command": "diff.*.(command|textconv)",
            "diff..textconv": "diff.*.(command|textconv)",
            "difftool.attack.cmd": "difftool.*.cmd",
            "difftool..cmd": "difftool.*.cmd",
            "merge.attack.driver": "merge.*.driver",
            "merge..driver": "merge.*.driver",
            "mergetool.attack.cmd": "mergetool.*.cmd",
            "mergetool..cmd": "mergetool.*.cmd",
            "remote.origin.vcs": "remote.*.(vcs|uploadpack|receivepack)",
            "remote.origin.uploadpack": "remote.*.(vcs|uploadpack|receivepack)",
            "remote.origin.receivepack": "remote.*.(vcs|uploadpack|receivepack)",
            "remote..vcs": "remote.*.(vcs|uploadpack|receivepack)",
            "remote..uploadpack": "remote.*.(vcs|uploadpack|receivepack)",
            "remote..receivepack": "remote.*.(vcs|uploadpack|receivepack)",
            "remote.a\rb.uploadpack": "remote.*.(vcs|uploadpack|receivepack)",
            "url.ext::.insteadOf": "url.*.(insteadOf|pushInsteadOf)",
            "url.ext::.pushInsteadOf": "url.*.(insteadOf|pushInsteadOf)",
            "url..insteadOf": "url.*.(insteadOf|pushInsteadOf)",
            "url..pushInsteadOf": "url.*.(insteadOf|pushInsteadOf)",
            "url.https://example.invalid/\r.insteadOf": "url.*.(insteadOf|pushInsteadOf)",
            "submodule.attack.update": "submodule.*.update",
            "submodule..update": "submodule.*.update",
        }
        for event in adapter.DISABLED_HOOK_EVENTS:
            cases[f"hook.{event}.command"] = "hook.*.command"
            cases[f"hook.{event}.parallel"] = "hook.<event>.*"
            cases[f"HOOK.{event}.PARALLEL"] = "hook.<event>.*"
            cases[f"hook.{event.upper()}.parallel"] = "hook.<event>.*"
            cases[f"hook.{event}.event"] = "hook.<event>.*"
            cases[f"hook.{event}.timeout"] = "hook.<event>.*"
        for key, config_class in cases.items():
            with self.subTest(key=key):
                self.assertEqual(
                    adapter._unsafe_git_config_class(key),
                    config_class,
                )
        benign_keys = [
            "remote.origin.url",
            "remote.origin.fetch",
            "branch.main.merge",
            "branch.main.remote",
            "hook.x.event",
            "hook..event",
            "hook.x.parallel",
            "hook..parallel",
            "hook.pre-push.extra.parallel",
            "hook.jobs",
            "filter.lfs.required",
            "diff.algorithm",
            "merge.conflictstyle",
            "submodule.recurse",
            "submodule.x.url",
            "url.x.other",
            "user.name",
            "core.bare",
            "credential.usehttppath",
            "protocol.version",
            "gpg.format",
        ]
        for event in adapter.DISABLED_HOOK_EVENTS:
            benign_keys.extend(
                (f"hook.{event}.enabled", f"hook.{event}.jobs", f"hook.{event}")
            )
        for benign in benign_keys:
            with self.subTest(benign=benign):
                self.assertIsNone(adapter._unsafe_git_config_class(benign))

    def test_https_credential_configuration_classes_are_closed(self):
        cases = {
            "http.sslVerify": "http.*",
            "http.https://example.com.sslCAInfo": "http.*",
            "http.https://example.com.sslCAPath": "http.*",
            "http.https://example.com.sslVerify": "http.*",
            "http.extraHeader": "http.*",
            "http.https://example.com.extraHeader": "http.*",
            "http.cookieFile": "http.*",
            "http.emptyAuth": "http.*",
            "http.delegation": "http.*",
            "http.sslCert": "http.*",
            "http.sslKey": "http.*",
            "http.sslCertPasswordProtected": "http.*",
            "http.sslVersion": "http.*",
            "http.sslCipherList": "http.*",
            "http.sslBackend": "http.*",
            "http.proxySSLCAInfo": "http.*",
            "http.proxySSLCert": "http.*",
            "http.proxySSLKey": "http.*",
            "http.followRedirects": "http.*",
            "http.proxy": "http.*",
        }
        for key, config_class in cases.items():
            with self.subTest(key=key):
                self.assertEqual(
                    adapter._unsafe_https_git_config_class(key),
                    config_class,
                )
                self.assertIsNone(adapter._unsafe_git_config_class(key))

        for key in (
            "credential.username",
            "credential.example.com.username",
            "credential.https://a\rb.username",
            "credential.https://a\nb.username",
        ):
            with self.subTest(key=key):
                self.assertEqual(
                    adapter._unsafe_https_git_config_class(key),
                    "credential.*",
                )

    def test_git_repository_environment_disables_all_hook_events(self):
        fake_runtime = adapter._TrustedGitRuntime(
            git_executable="/usr/bin/git",
            ssh_executable="/usr/bin/ssh",
            askpass="false",
            shell="/bin/sh",
            command_path=adapter.TRUSTED_COMMAND_PATH,
            windows_root=None,
            host_executables=(),
        )
        for profile in ("host-compatible", "hardened"):
            with self.subTest(profile=profile):
                with mock.patch.object(
                    adapter, "_trusted_git_runtime", return_value=fake_runtime
                ):
                    with adapter.GitRepository(
                        Path("/controlled/repository"), config_profile=profile
                    ) as repo:
                        closed = {
                            repo.env[f"GIT_CONFIG_KEY_{index}"]: repo.env[
                                f"GIT_CONFIG_VALUE_{index}"
                            ]
                            for index in range(int(repo.env["GIT_CONFIG_COUNT"]))
                        }
                for event in adapter.DISABLED_HOOK_EVENTS:
                    self.assertEqual(closed.get(f"hook.{event}.enabled"), "false")
                if profile == "host-compatible":
                    self.assertNotIn("credential.helper", closed)
                    self.assertNotIn("protocol.allow", closed)
                else:
                    self.assertEqual(closed.get("credential.helper"), "")
                    self.assertEqual(closed.get("protocol.allow"), "never")

    def test_transport_protocol_allowlist_preserves_https_and_ssh(self):
        for endpoint in (
            "https://example.com/acme/app.git",
            "ssh://git@example.com/acme/app.git",
            "git@example.com:acme/app.git",
        ):
            with self.subTest(endpoint=endpoint):
                adapter._validate_transport_endpoint(endpoint)

        for endpoint in (
            "ext::/tmp/helper",
            "git://example.com/acme/app.git",
            "https://user:secret@example.com/acme/app.git",
            "ssh://-oProxyCommand=helper/acme/app.git",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(adapter.PolicyGate) as raised:
                    adapter._validate_transport_endpoint(endpoint)
                self.assertNotIn(endpoint, str(raised.exception))

    def test_rejects_missing_extra_and_short_sha_fields(self):
        complete = raw_request("a" * 40, "b" * 40)
        for bad in (
            {key: value for key, value in complete.items() if key != "source_sha"},
            dict(complete, extra=True),
            dict(complete, source_sha="deadbeef"),
            dict(complete, schema_version=1),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(MalformedRequest):
                    parse_request(bad)

    def test_rejects_option_injection_but_allows_leading_dash_remote(self):
        complete = raw_request("a" * 40, "b" * 40)
        with self.assertRaises(MalformedRequest):
            parse_request(
                dict(
                    complete,
                    explicit_destination={"remote": "bad\nname", "ref": "refs/heads/x"},
                )
            )
        parsed = parse_request(
            dict(
                complete,
                explicit_destination={"remote": "-publish", "ref": "refs/heads/x"},
            )
        )
        self.assertEqual(parsed.explicit_destination["remote"], "-publish")
        with self.assertRaises(MalformedRequest):
            parse_request(
                dict(
                    complete,
                    explicit_destination={
                        "remote": "publish",
                        "ref": "refs/heads/x:refs/heads/y",
                    },
                )
            )

    def test_credential_bearing_endpoint_never_enters_transport_argv(self):
        endpoint = "https://user:secret@example.invalid/repository"

        class RecordingRepository:
            def __init__(self):
                self.args = None
                self.env_overrides = None
                self.hooks_path = Path("/controlled/empty-hooks")

            def run_transport(self, args, endpoint, check=True, env_overrides=None):
                self.args = args
                self.env_overrides = env_overrides
                return subprocess.CompletedProcess(["git", *args], 0, "", "")

        repo = RecordingRepository()
        adapter._run_endpoint(repo, endpoint, ["ls-remote", "--heads"])

        self.assertNotIn(endpoint, repo.args)
        self.assertNotIn("secret", " ".join(repo.args))
        self.assertEqual(
            repo.args[:4],
            [
                "-c",
                "http.sslVerify=true",
                "-c",
                "core.hooksPath=/controlled/empty-hooks",
            ],
        )
        self.assertEqual(
            repo.env_overrides, {"VERSIONKEEPING_PUBLICATION_ENDPOINT": endpoint}
        )

    def test_https_credential_preflight_includes_repository_path(self):
        repository = object.__new__(adapter.GitRepository)
        repository._host_runtime = ()
        repository._windows_runtime_identities = {}
        repository.git_executable = "git"
        repository.path = Path("/controlled/repository")
        repository.env = {}
        repository.config_profile = "hardened"
        repository.timeout_seconds = 1
        repository.enable_https_credentials = mock.Mock()
        completed = subprocess.CompletedProcess(
            ["git", "credential", "fill"], 0, "protocol=https\n", ""
        )
        with mock.patch.object(
            adapter.subprocess, "run", return_value=completed
        ) as run:
            repository.ensure_https_credentials(
                "https://github.com/nisavid/provingkit.git"
            )

        repository.enable_https_credentials.assert_called_once_with(
            "https://github.com/nisavid/provingkit.git"
        )
        self.assertEqual(
            run.call_args.kwargs["input"],
            "protocol=https\nhost=github.com\npath=nisavid/provingkit.git\n\n",
        )

    def test_https_credential_preflight_uses_only_return_code(self):
        repository = object.__new__(adapter.GitRepository)
        repository._host_runtime = ()
        repository._windows_runtime_identities = {}
        repository.git_executable = "git"
        repository.path = Path("/controlled/repository")
        repository.env = {}
        repository.timeout_seconds = 1
        repository.config_profile = "hardened"
        repository.enable_https_credentials = mock.Mock()
        completed = (
            subprocess.CompletedProcess(
                ["git", "credential", "fill"], 0, "", ""
            ),
            subprocess.CompletedProcess(
                ["git", "credential", "fill"], 1, None, None
            ),
        )
        with mock.patch.object(
            adapter.subprocess, "run", side_effect=completed
        ) as run:
            try:
                repository.ensure_https_credentials(
                    "https://github.com/nisavid/provingkit.git"
                )
            except adapter.PolicyGate as gate:
                self.fail(f"zero return code was rejected: {gate.code}")

            with self.assertRaises(adapter.PolicyGate) as raised:
                repository.ensure_https_credentials(
                    "https://github.com/nisavid/provingkit.git"
                )

        self.assertEqual(raised.exception.code, "HTTPS_CREDENTIALS_UNAVAILABLE")
        for call in run.call_args_list:
            self.assertIs(call.kwargs["check"], False)
            self.assertIs(call.kwargs["stdout"], subprocess.DEVNULL)
            self.assertIs(call.kwargs["stderr"], subprocess.DEVNULL)

    def test_cached_https_credentials_recheck_host_configuration(self):
        repository = object.__new__(adapter.GitRepository)
        repository.path = Path("/controlled/repository")
        repository.config_profile = "host-compatible"
        repository._https_credentials_enabled = True
        repository._reject_configured_classes = mock.Mock()

        repository.enable_https_credentials("https://github.com/nisavid/provingkit.git")

        repository._reject_configured_classes.assert_called_once_with(
            adapter._unsafe_https_git_config_class,
            scopes={"local", "worktree"},
        )

    def test_remote_push_selection_and_digest_share_one_config_snapshot(self):
        class ChangingConfigRepository:
            def __init__(self):
                self.remote_push_reads = 0

            def output(self, args, allowed=()):
                if args == ["remote"]:
                    return "publish"
                if args == ["symbolic-ref", "-q", "HEAD"]:
                    return "refs/heads/topic"
                if args[0] == "for-each-ref":
                    return "publish\x00refs/heads/topic"
                raise AssertionError(args)

            def config_all(self, key):
                values = {
                    "branch.topic.pushRemote": ["publish"],
                    "remote.pushDefault": [],
                    "push.default": ["simple"],
                }
                if key == "remote.publish.push":
                    self.remote_push_reads += 1
                    return [
                        "refs/heads/topic"
                        if self.remote_push_reads == 1
                        else "refs/heads/topic:refs/heads/changed"
                    ]
                return values[key]

        repo = ChangingConfigRepository()
        request = parse_request(
            raw_request("a" * 40, "b" * 40, explicit_destination=None)
        )

        _, ref, selection = adapter._resolve_destination(repo, request)

        self.assertEqual(ref, "refs/heads/topic")
        self.assertEqual(selection["remote_push"], ["refs/heads/topic"])
        self.assertEqual(repo.remote_push_reads, 1)

    def test_request_json_rejects_duplicate_keys(self):
        from io import StringIO

        with self.assertRaises(MalformedRequest):
            adapter.load_request_json(
                StringIO('{"schema_version":1,"schema_version":1}')
            )

    def test_default_branch_policy_is_closed_and_ref_bound(self):
        complete = raw_request("a" * 40, "b" * 40)
        parsed = parse_request(
            dict(
                complete,
                default_branch_policy={
                    "ref": "refs/heads/main",
                    "direct_push_permitted": True,
                },
            )
        )
        self.assertEqual(
            parsed.default_branch_policy,
            {"ref": "refs/heads/main", "direct_push_permitted": True},
        )
        for policy in (
            {},
            {"ref": "refs/heads/main"},
            {
                "ref": "refs/heads/main",
                "direct_push_permitted": True,
                "extra": True,
            },
            {"ref": "main", "direct_push_permitted": True},
            {"ref": "refs/heads/main", "direct_push_permitted": 1},
        ):
            with self.subTest(policy=policy):
                with self.assertRaises(MalformedRequest):
                    parse_request(dict(complete, default_branch_policy=policy))

    def test_object_format_contract_rejects_unknown_mixed_and_wrong_width_ids(self):
        class FormatRepository:
            def __init__(self, value):
                self.value = value

            def output(self, args, allowed=()):
                self.assertEqual(args, ["rev-parse", "--show-object-format=storage"])
                return self.value

            def assertEqual(self, actual, expected):
                if actual != expected:
                    raise AssertionError((actual, expected))

        for value in ("unknown", "sha1\nsha256"):
            with self.subTest(value=value):
                with self.assertRaises(adapter.PolicyGate):
                    adapter._object_format(FormatRepository(value))

        request = parse_request(raw_request("a" * 40, "b" * 40))
        with self.assertRaises(adapter.PolicyGate):
            adapter._bind_request_object_format(
                request, adapter.GitObjectFormat("sha256", 64)
            )

    def test_probe_requires_one_lowercase_bound_tab_record(self):
        class ProbeRepository:
            def __init__(self, output):
                self.output = output
                self.hooks_path = Path("/controlled/empty-hooks")

            def run_transport(self, *args, **kwargs):
                return subprocess.CompletedProcess(["git"], 0, self.output, "")

        reference = "refs/heads/topic"
        for output in (
            "A" * 64 + "\t" + reference + "\n",
            "a" * 40 + " " + reference + "\n",
            "a" * 64 + "\t" + reference + "\n\n",
            "a" * 64 + "\t" + reference + "\n" + "b" * 64 + "\t" + reference + "\n",
        ):
            with self.subTest(output=output):
                with self.assertRaises(adapter.PolicyGate):
                    adapter._probe_ref(
                        ProbeRepository(output),
                        "https://example.invalid/repo",
                        reference,
                        adapter.GitObjectFormat("sha256", 64),
                    )

        self.assertEqual(
            adapter._probe_ref(
                ProbeRepository("a" * 64 + "\t" + reference + "\n"),
                "https://example.invalid/repo",
                reference,
                adapter.GitObjectFormat("sha256", 64),
            ),
            "a" * 64,
        )


class RepositoryPlanningTests(unittest.TestCase):
    def setUp(self):
        self.profile = mock.patch.dict(
            os.environ,
            {adapter.GIT_CONFIG_PROFILE_ENV: "hardened"},
        )
        self.profile.start()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.root = root
        self.remote = root / "remote.git"
        self.repo = root / "repo"
        git(root, "init", "--bare", str(self.remote))
        git(root, "init", "-b", "topic", str(self.repo))
        self.start = commit(self.repo, "base")
        git(self.repo, "remote", "add", "publish", str(self.remote))
        git(self.repo, "push", "publish", f"{self.start}:refs/heads/topic")
        git(self.repo, "push", "publish", f"{self.start}:refs/heads/main")
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/main")

    def tearDown(self):
        self.temp.cleanup()
        self.profile.stop()

    def plan(self, request):
        return plan_repository(self.repo, request)

    def test_unknown_git_config_profile_is_typed(self):
        with self.assertRaises(adapter.PolicyGate) as raised:
            adapter.GitRepository(self.repo, config_profile="unknown")
        self.assertEqual(raised.exception.code, "GIT_CONFIG_PROFILE_UNSUPPORTED")

    def test_host_compatible_profile_reads_global_git_config(self):
        home = self.root / "host-home"
        config_home = self.root / "host-config" / "git"
        config_home.mkdir(parents=True)
        (config_home / "config").write_text(
            "[user]\n\tname = Host Config User\n",
            encoding="utf-8",
        )
        with mock.patch.dict(
            os.environ,
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(config_home.parent),
                adapter.GIT_CONFIG_PROFILE_ENV: "host-compatible",
            },
            clear=False,
        ):
            with adapter.GitRepository(self.repo) as repository:
                self.assertEqual(
                    repository.output(["config", "--get", "user.name"]),
                    "Host Config User",
                )
                self.assertEqual(
                    repository.env["XDG_CONFIG_HOME"],
                    str(config_home.parent),
                )
                self.assertNotIn("GIT_CONFIG_GLOBAL", repository.env)
                self.assertNotIn("GIT_CONFIG_NOSYSTEM", repository.env)

    def test_hardened_profile_masks_global_git_config(self):
        home = self.root / "hardened-home"
        config_home = home / ".config" / "git"
        config_home.mkdir(parents=True)
        (config_home / "config").write_text(
            "[user]\n\tname = Host Config User\n",
            encoding="utf-8",
        )
        with mock.patch.dict(
            os.environ,
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                adapter.GIT_CONFIG_PROFILE_ENV: "hardened",
            },
            clear=False,
        ):
            with adapter.GitRepository(self.repo) as repository:
                self.assertEqual(
                    repository.output(
                        ["config", "--get", "user.name"], allowed=(1,)
                    ),
                    "",
                )
                self.assertEqual(repository.env["GIT_CONFIG_GLOBAL"], os.devnull)
                self.assertEqual(repository.env["GIT_CONFIG_NOSYSTEM"], "1")

    def test_policy_bootstrap_never_executes_candidate_path_git(self):
        candidate_bin = self.root / "candidate-bin"
        candidate_bin.mkdir()
        marker = self.root / "candidate-git-ran"
        fake_git = candidate_bin / "git"
        fake_git.write_text(
            "#!/bin/sh\n"
            f"printf 'executed\\n' >> {shlex.quote(str(marker))}\n"
            "case \"$*\" in\n"
            "  *config*--name-only*) exit 0 ;;\n"
            "  *rev-parse*--show-object-format=storage*) printf 'sha1\\n'; exit 0 ;;\n"
            "  *) exit 1 ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)

        with mock.patch.dict(os.environ, {"PATH": str(candidate_bin)}):
            with adapter.GitRepository(self.repo) as repository:
                self.assertEqual(
                    repository.output(["rev-parse", "--show-object-format=storage"]),
                    "sha1",
                )

        self.assertFalse(marker.exists())

    def test_existing_fast_forward_and_terminal_verified(self):
        source = commit(self.repo, "change")
        result = self.plan(raw_request(self.start, source))
        self.assertEqual(result["status"], "ready")
        self.assertEqual(
            result["push"]["lease"],
            f"--force-with-lease=refs/heads/topic:{self.start}",
        )
        self.assertEqual(result["source_sha"], source)

        plan_bytes = (
            json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        digest = "sha256:" + hashlib.sha256(plan_bytes).hexdigest()
        execution = execute_repository(self.repo, plan_bytes, digest)
        self.assertEqual(execution["status"], "verified")
        verified = self.plan(raw_request(self.start, source))
        self.assertEqual(verified["status"], "verified")
        self.assertIsNone(verified["push"])

    def test_owner_secure_relative_local_remote_is_supported(self):
        git(
            self.repo,
            "remote",
            "set-url",
            "publish",
            os.path.relpath(self.remote, self.repo),
        )
        source = commit(self.repo, "relative-remote-change")

        result = self.plan(raw_request(self.start, source))

        self.assertEqual(result["status"], "ready")

    def test_observed_default_branch_cannot_become_ready_without_permission(self):
        source = commit(self.repo, "default-branch-change")
        destination = {"remote": "publish", "ref": "refs/heads/main"}

        absent = self.plan(
            raw_request(self.start, source, explicit_destination=destination)
        )
        denied = self.plan(
            raw_request(
                self.start,
                source,
                explicit_destination=destination,
                default_branch_policy={
                    "ref": "refs/heads/main",
                    "direct_push_permitted": False,
                },
            )
        )
        permitted = self.plan(
            raw_request(
                self.start,
                source,
                explicit_destination=destination,
                default_branch_policy={
                    "ref": "refs/heads/main",
                    "direct_push_permitted": True,
                },
            )
        )

        self.assertEqual(absent["status"], "blocked")
        self.assertEqual(
            absent["reasons"][0]["code"], "DEFAULT_BRANCH_POLICY_NOT_VERIFIED"
        )
        self.assertEqual(denied["status"], "blocked")
        self.assertEqual(
            denied["reasons"][0]["code"], "DEFAULT_BRANCH_DIRECT_PUSH_NOT_PERMITTED"
        )
        self.assertEqual(permitted["status"], "ready")
        self.assertEqual(
            permitted["destination"]["default_branch_ref"], "refs/heads/main"
        )
        self.assertEqual(
            permitted["push"]["lease"],
            f"--force-with-lease=refs/heads/main:{self.start}",
        )

    def test_missing_default_branch_observation_blocks_ordinary_ref(self):
        source = commit(self.repo, "change-with-missing-default")
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/missing")

        result = self.plan(raw_request(self.start, source))

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["reasons"][0]["code"], "DEFAULT_BRANCH_OBSERVATION_MALFORMED"
        )

    def test_sha256_repository_uses_64_character_bound_object_ids(self):
        sha256_remote = self.root / "sha256-remote.git"
        sha256_repo = self.root / "sha256-repo"
        git(self.root, "init", "--bare", "--object-format=sha256", str(sha256_remote))
        git(
            self.root, "init", "-b", "topic", "--object-format=sha256", str(sha256_repo)
        )
        start = commit(sha256_repo, "base")
        git(sha256_repo, "remote", "add", "publish", str(sha256_remote))
        git(sha256_repo, "push", "publish", f"{start}:refs/heads/topic")
        git(sha256_repo, "push", "publish", f"{start}:refs/heads/main")
        git(sha256_remote, "symbolic-ref", "HEAD", "refs/heads/main")
        source = commit(sha256_repo, "change")

        plan = plan_repository(sha256_repo, raw_request(start, source))

        self.assertEqual(len(start), 64)
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["source_sha"], source)
        plan_bytes = (
            json.dumps(plan, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        result = execute_repository(
            sha256_repo,
            plan_bytes,
            "sha256:" + hashlib.sha256(plan_bytes).hexdigest(),
        )
        self.assertEqual(result["status"], "verified")

    def test_source_sha_is_immutable_when_head_moves(self):
        source = commit(self.repo, "change")
        later = commit(self.repo, "later")
        result = self.plan(raw_request(self.start, source))
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["push"]["refspec"], f"{source}:refs/heads/topic")
        self.assertNotIn(later, result["push"]["refspec"])

    def test_absent_target_requires_allow_create_and_advertised_start(self):
        source = commit(self.repo, "change")
        request = raw_request(
            self.start,
            source,
            explicit_destination={"remote": "publish", "ref": "refs/heads/new"},
        )
        self.assertEqual(self.plan(request)["status"], "blocked")
        result = self.plan(dict(request, allow_create=True))
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["push"]["lease"], "--force-with-lease=refs/heads/new:")

    def test_non_explicit_push_remote_and_remote_push_must_agree_with_default(self):
        source = commit(self.repo, "change")
        git(self.repo, "config", "branch.topic.pushRemote", "publish")
        git(self.repo, "config", "branch.topic.remote", "publish")
        git(self.repo, "config", "branch.topic.merge", "refs/heads/topic")
        request = raw_request(self.start, source, explicit_destination=None)
        self.assertEqual(self.plan(request)["destination"]["ref"], "refs/heads/topic")

        git(
            self.repo,
            "config",
            "remote.publish.push",
            "refs/heads/topic:refs/heads/other",
        )
        blocked = self.plan(request)
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["reasons"][0]["code"], "PUSH_TARGET_CONFLICT")

    def test_push_remote_diverging_from_upstream_blocks_simple_default(self):
        other = Path(self.temp.name) / "other.git"
        git(Path(self.temp.name), "init", "--bare", str(other))
        git(self.repo, "remote", "add", "other", str(other))
        git(self.repo, "config", "branch.topic.remote", "publish")
        git(self.repo, "config", "branch.topic.merge", "refs/heads/topic")
        git(self.repo, "config", "branch.topic.pushRemote", "other")
        source = commit(self.repo, "change")

        result = self.plan(raw_request(self.start, source, explicit_destination=None))

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "PUSH_DEFAULT_AMBIGUOUS")

    def test_fetch_and_push_url_divergence_uses_push_endpoint(self):
        push_remote = Path(self.temp.name) / "push.git"
        git(Path(self.temp.name), "init", "--bare", str(push_remote))
        git(self.repo, "push", str(push_remote), f"{self.start}:refs/heads/topic")
        git(self.repo, "push", str(push_remote), f"{self.start}:refs/heads/main")
        git(push_remote, "symbolic-ref", "HEAD", "refs/heads/main")
        git(self.repo, "remote", "set-url", "--push", "publish", str(push_remote))
        source = commit(self.repo, "change")

        result = self.plan(raw_request(self.start, source))

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["target"]["sha"], self.start)
        self.assertNotIn(str(push_remote), json.dumps(result))

    def test_narrow_fetch_refspec_does_not_hide_push_target(self):
        git(self.repo, "config", "--unset-all", "remote.publish.fetch")
        git(
            self.repo,
            "config",
            "remote.publish.fetch",
            "+refs/heads/main:refs/remotes/publish/main",
        )
        source = commit(self.repo, "change")
        result = self.plan(raw_request(self.start, source))
        self.assertEqual(result["status"], "ready")

    def test_leading_dash_remote_is_safe_after_option_terminator(self):
        git(self.repo, "config", "remote.-publish.url", str(self.remote))
        source = commit(self.repo, "change")
        request = raw_request(
            self.start,
            source,
            explicit_destination={"remote": "-publish", "ref": "refs/heads/topic"},
        )
        result = self.plan(request)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["destination"]["remote"], "-publish")
        self.assertNotIn("argv", result["push"])

    def test_multiple_push_urls_block_and_raw_urls_are_never_output(self):
        source = commit(self.repo, "change")
        git(
            self.repo,
            "remote",
            "set-url",
            "--add",
            "--push",
            "publish",
            "https://user:secret@example.invalid/repo",
        )
        result = self.plan(raw_request(self.start, source))
        serialized = json.dumps(result)
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("secret", serialized)
        self.assertNotIn(str(self.remote), serialized)

    def test_ext_remote_is_blocked_before_its_helper_executes(self):
        marker = self.root / "ext-helper-ran"
        helper = self.root / "remote-helper"
        helper.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
        helper.chmod(0o700)
        git(self.repo, "config", "protocol.ext.allow", "always")
        git(self.repo, "remote", "set-url", "publish", f"ext::{helper}")
        source = commit(self.repo, "change")

        result = self.plan(raw_request(self.start, source))

        self.assertEqual(result["status"], "blocked")
        self.assertFalse(marker.exists())
        self.assertEqual(
            result["reasons"][0]["code"],
            "UNSAFE_GIT_CONFIGURATION",
        )

    def test_alternate_refs_command_is_blocked_before_fetch_executes_it(self):
        source = commit(self.repo, "change")
        peer = self.root / "alternate-command-peer"
        git(
            self.root,
            "clone",
            "--branch",
            "topic",
            str(self.remote),
            str(peer),
        )
        remote_only = commit(peer, "remote-only")
        git(peer, "push", "origin", f"{remote_only}:refs/heads/topic")
        alternate = self.root / "alternate.git"
        git(self.root, "init", "--bare", str(alternate))
        object_info = self.repo / ".git/objects/info"
        object_info.mkdir(parents=True, exist_ok=True)
        (object_info / "alternates").write_text(
            str(alternate / "objects") + "\n",
            encoding="utf-8",
        )
        marker = self.root / "alternate-command-ran"
        helper = self.root / "alternate-command"
        helper.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        helper.chmod(0o700)
        secret = "alternate-config-secret-10d339"
        git(
            self.repo,
            "config",
            "core.alternateRefsCommand",
            f"{helper} {secret}",
        )

        result = self.plan(raw_request(self.start, source))

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["reasons"][0]["code"],
            "UNSAFE_GIT_CONFIGURATION",
        )
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, json.dumps(result))

    def test_insecure_local_remote_is_blocked_before_transport(self):
        source = commit(self.repo, "change")
        self.remote.chmod(0o777)
        try:
            result = self.plan(raw_request(self.start, source))
        finally:
            self.remote.chmod(0o700)

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "UNSAFE_GIT_REMOTE")

    def test_other_owned_writable_remote_parent_is_blocked(self):
        self.remote.chmod(0o700)
        parent = self.remote.parent.resolve()
        parent.chmod(0o777)
        real_lstat = Path.lstat

        def other_owned_parent(path: Path, *args, **kwargs):
            metadata = real_lstat(path, *args, **kwargs)
            if path == parent:
                fields = list(metadata)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            return metadata

        try:
            with (
                mock.patch.object(Path, "lstat", other_owned_parent),
                self.assertRaises(adapter.PolicyGate),
            ):
                adapter._guard_local_remote(self.remote)
        finally:
            parent.chmod(0o700)

    def test_temporary_refs_and_fetch_head_are_untouched(self):
        source = commit(self.repo, "change")
        peer = Path(self.temp.name) / "peer"
        git(
            Path(self.temp.name),
            "clone",
            "--branch",
            "topic",
            str(self.remote),
            str(peer),
        )
        remote_only = commit(peer, "downloaded-only")
        git(peer, "push", "origin", f"{remote_only}:refs/heads/topic")
        self.assertNotEqual(
            subprocess.run(
                ["git", "cat-file", "-e", f"{remote_only}^{{commit}}"],
                cwd=self.repo,
                stderr=subprocess.DEVNULL,
            ).returncode,
            0,
        )
        fetch_head = Path(git(self.repo, "rev-parse", "--git-path", "FETCH_HEAD"))
        if not fetch_head.is_absolute():
            fetch_head = self.repo / fetch_head
        fetch_head.write_text("sentinel\n", encoding="utf-8")

        result = self.plan(raw_request(self.start, source))

        self.assertEqual(result["status"], "needs_reconciliation")
        self.assertEqual(fetch_head.read_text(encoding="utf-8"), "sentinel\n")
        self.assertEqual(
            git(
                self.repo,
                "for-each-ref",
                "--format=%(refname)",
                "refs/versionkeeping/publication",
            ),
            "",
        )
        # Exact-fetch objects may persist even though every temporary ref is removed.
        self.assertEqual(git(self.repo, "cat-file", "-t", remote_only), "commit")
        self.assertEqual(
            result["planner_effects"],
            {
                "local_mutation_possible": True,
                "bounded_object_fetch": True,
                "objects_may_persist": True,
                "temporary_ref_namespace": "refs/versionkeeping/publication/",
                "fetch_head_preserved": True,
            },
        )

    def test_every_git_subprocess_scrubs_hostile_routing_and_suppresses_prompts(self):
        source = commit(self.repo, "change")
        real_run = subprocess.run
        observed = []
        observed_commands = []
        observed_stdin = []
        hostile = {
            "GIT_DIR": "/hostile/git-dir",
            "GIT_WORK_TREE": "/hostile/work-tree",
            "GIT_INDEX_FILE": "/hostile/index",
            "GIT_OBJECT_DIRECTORY": "/hostile/objects",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/hostile/alternates",
            "GIT_CONFIG_GLOBAL": "/hostile/config",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "remote.publish.url",
            "GIT_CONFIG_VALUE_0": "https://attacker.invalid/repo",
            "GIT_SSL_NO_VERIFY": "true",
            "GIT_SSL_CAINFO": "/hostile/ca.pem",
            "GIT_SSL_CAPATH": "/hostile/ca-directory",
            "GIT_SSH_COMMAND": "ssh -F /hostile/config",
            "GIT_ASKPASS": "/hostile/askpass",
            "SSH_ASKPASS": "/hostile/ssh-askpass",
            "GIT_EDITOR": "/hostile/editor",
        }

        def recording_run(*args, **kwargs):
            command = args[0] if args else kwargs.get("args")
            if (
                command
                and Path(command[0]) == adapter.TRUSTED_SYSTEM_EXECUTABLES["git"]
                and kwargs.get("cwd") == str(self.repo)
            ):
                observed.append(kwargs["env"])
                observed_commands.append(command)
                observed_stdin.append(kwargs["stdin"])
            return real_run(*args, **kwargs)

        with mock.patch.dict(os.environ, hostile, clear=False):
            adapter.subprocess.run = recording_run
            try:
                result = self.plan(raw_request(self.start, source))
            finally:
                adapter.subprocess.run = real_run

        self.assertEqual(result["status"], "ready")
        self.assertTrue(observed)
        self.assertTrue(all(value == subprocess.DEVNULL for value in observed_stdin))
        self.assertTrue(
            all(
                env.get("GIT_NO_LAZY_FETCH") == "1"
                and env.get("GIT_NO_REPLACE_OBJECTS") == "1"
                and env.get("GIT_TERMINAL_PROMPT") == "0"
                and env.get("GCM_INTERACTIVE") == "never"
                and env.get("GIT_ASKPASS") == "false"
                and env.get("GIT_EDITOR") == "true"
                and "BatchMode=yes" in env.get("GIT_SSH_COMMAND", "")
                and env.get("GIT_SSH_COMMAND", "").startswith("/usr/bin/ssh ")
                and env.get("PATH") == adapter.TRUSTED_COMMAND_PATH
                and "GIT_DIR" not in env
                and "GIT_WORK_TREE" not in env
                and "GIT_INDEX_FILE" not in env
                and "GIT_OBJECT_DIRECTORY" not in env
                and "GIT_ALTERNATE_OBJECT_DIRECTORIES" not in env
                and env.get("GIT_CONFIG_GLOBAL") == os.devnull
                and env.get("GIT_CONFIG_SYSTEM") == os.devnull
                and env.get("GIT_CONFIG_NOSYSTEM") == "1"
                and int(env.get("GIT_CONFIG_COUNT", "0")) >= 8
                and "remote.publish.url"
                not in {
                    env.get(f"GIT_CONFIG_KEY_{index}")
                    for index in range(int(env.get("GIT_CONFIG_COUNT", "0")))
                }
                and "https://attacker.invalid/repo" not in env.values()
                and "GIT_SSL_NO_VERIFY" not in env
                and "GIT_SSL_CAINFO" not in env
                and "GIT_SSL_CAPATH" not in env
                and "SSH_ASKPASS" not in env
                for env in observed
            )
        )
        self.assertTrue(
            all(command[0] == "/usr/bin/git" for command in observed_commands)
        )
        transport_commands = [
            command
            for command in observed_commands
            if "ls-remote" in command or "fetch" in command
        ]
        self.assertTrue(transport_commands)
        self.assertTrue(
            all(
                str(self.remote) not in argument
                for command in transport_commands
                for argument in command
            )
        )

    def test_git_timeout_is_a_deterministic_gate_without_retry(self):
        source = commit(self.repo, "change")
        real_run = adapter.subprocess.run
        calls = 0

        def timeout_once(*args, **kwargs):
            nonlocal calls
            calls += 1
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        adapter.subprocess.run = timeout_once
        try:
            result = self.plan(raw_request(self.start, source))
        finally:
            adapter.subprocess.run = real_run

        self.assertEqual(calls, 1)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "GIT_COMMAND_TIMEOUT")
        self.assertEqual(result["reasons"][0]["evidence"]["operation"], "config")

    def test_target_change_after_exact_fetch_gates_and_cleans_temp_ref(self):
        source = commit(self.repo, "change")
        original_probe = adapter._probe_ref
        target_probes = 0

        def delete_before_stability_probe(repo, endpoint, ref, object_format):
            nonlocal target_probes
            if ref == "refs/heads/topic":
                target_probes += 1
                if target_probes == 2:
                    git(self.repo, "push", "publish", f":{ref}")
            return original_probe(repo, endpoint, ref, object_format)

        adapter._probe_ref = delete_before_stability_probe
        try:
            result = self.plan(raw_request(self.start, source))
        finally:
            adapter._probe_ref = original_probe

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["reasons"][0]["code"], "REMOTE_REF_CHANGED_DURING_FETCH"
        )
        self.assertEqual(
            git(
                self.repo,
                "for-each-ref",
                "--format=%(refname)",
                "refs/versionkeeping/publication",
            ),
            "",
        )
        self.assertEqual(result["destination"]["remote"], "publish")
        self.assertEqual(result["target"], {"present": True, "sha": self.start})
        self.assertNotIn(str(self.remote), json.dumps(result))

    def test_target_creation_between_absence_probes_gates(self):
        source = commit(self.repo, "change")
        request = raw_request(
            self.start,
            source,
            explicit_destination={"remote": "publish", "ref": "refs/heads/new"},
            allow_create=True,
        )
        original_probe = adapter._probe_ref
        calls = 0

        def create_between_probes(repo, endpoint, ref, object_format):
            nonlocal calls
            value = original_probe(repo, endpoint, ref, object_format)
            if ref == "refs/heads/new":
                calls += 1
                if calls == 1:
                    git(self.repo, "push", "publish", f"{self.start}:{ref}")
            return value

        adapter._probe_ref = create_between_probes
        try:
            result = self.plan(request)
        finally:
            adapter._probe_ref = original_probe

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["reasons"][0]["code"], "REMOTE_REF_APPEARED_DURING_PROBE"
        )

    def test_divergence_requires_exact_target_only_removal_authorization(self):
        remote_only = commit(self.repo, "remote-only")
        git(self.repo, "push", "publish", f"{remote_only}:refs/heads/topic")
        git(self.repo, "reset", "--hard", self.start)
        source = commit(self.repo, "local-only")
        request = raw_request(self.start, source)

        blocked = self.plan(request)
        self.assertEqual(blocked["status"], "needs_reconciliation")
        ready = self.plan(dict(request, removal_authorized_commits=[remote_only]))
        self.assertEqual(ready["status"], "ready")
        self.assertTrue(ready["rewrite_required"])

    def test_explicit_creation_base_requires_adoption(self):
        git(self.repo, "push", "publish", f"{self.start}:refs/heads/main")
        git(self.repo, "push", "publish", ":refs/heads/topic")
        middle = commit(self.repo, "middle")
        source = commit(self.repo, "source")
        request = raw_request(
            middle,
            source,
            explicit_destination={"remote": "publish", "ref": "refs/heads/new"},
            allow_create=True,
            creation_base_ref="refs/heads/main",
        )

        blocked = self.plan(request)
        self.assertEqual(blocked["status"], "blocked")
        ready = self.plan(dict(request, adopted_commits=[middle]))
        self.assertEqual(ready["status"], "ready")

    def test_replace_ref_and_in_progress_operation_block(self):
        source = commit(self.repo, "change")
        git(self.repo, "replace", source, self.start)
        replaced = self.plan(raw_request(self.start, source))
        self.assertEqual(replaced["reasons"][0]["code"], "REPLACE_REFS_PRESENT")
        git(self.repo, "replace", "-d", source)

        merge_head = Path(git(self.repo, "rev-parse", "--git-path", "MERGE_HEAD"))
        if not merge_head.is_absolute():
            merge_head = self.repo / merge_head
        merge_head.write_text(self.start + "\n", encoding="ascii")
        in_progress = self.plan(raw_request(self.start, source))
        self.assertEqual(in_progress["reasons"][0]["code"], "GIT_OPERATION_IN_PROGRESS")

    def test_partial_clone_and_nonempty_grafts_block(self):
        source = commit(self.repo, "change")
        git(self.repo, "config", "remote.publish.promisor", "true")
        partial = self.plan(raw_request(self.start, source))
        self.assertEqual(
            partial["reasons"][0]["code"], "PARTIAL_OR_PROMISOR_REPOSITORY"
        )
        git(self.repo, "config", "--unset", "remote.publish.promisor")

        grafts = Path(git(self.repo, "rev-parse", "--git-path", "info/grafts"))
        if not grafts.is_absolute():
            grafts = self.repo / grafts
        grafts.parent.mkdir(parents=True, exist_ok=True)
        grafts.write_text(self.start + "\n", encoding="ascii")
        grafted = self.plan(raw_request(self.start, source))
        self.assertEqual(grafted["reasons"][0]["code"], "LEGACY_GRAFTS_PRESENT")

    def test_shallow_repository_blocks(self):
        shallow = Path(self.temp.name) / "shallow"
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/topic")
        git(
            Path(self.temp.name),
            "clone",
            "--depth=1",
            f"file://{self.remote}",
            str(shallow),
        )
        result = plan_repository(shallow, raw_request(self.start, self.start))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "SHALLOW_REPOSITORY")

    def test_cli_malformed_request_is_nonzero_json(self):
        request_file = Path(self.temp.name) / "request.json"
        request_file.write_text("{}", encoding="utf-8")
        run = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--repo",
                str(self.repo),
                "--request",
                str(request_file),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertNotEqual(run.returncode, 0)
        error = json.loads(run.stdout)
        self.assertEqual(error["schema_version"], 1)
        self.assertEqual(error["error"]["code"], "MALFORMED_REQUEST")

    def test_cli_duplicate_request_key_is_malformed(self):
        request_file = Path(self.temp.name) / "duplicate-request.json"
        request_file.write_text(
            '{"schema_version":1,"schema_version":1}', encoding="utf-8"
        )
        run = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--repo",
                str(self.repo),
                "--request",
                str(request_file),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["error"]["code"], "MALFORMED_REQUEST")

    def test_cli_non_finite_request_value_is_malformed(self):
        request_file = Path(self.temp.name) / "non-finite-request.json"
        request_file.write_text('{"schema_version":NaN}', encoding="utf-8")
        run = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--repo",
                str(self.repo),
                "--request",
                str(request_file),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["error"]["code"], "MALFORMED_REQUEST")

    def test_cli_missing_and_unknown_arguments_are_versioned_json(self):
        for argv in (
            [sys.executable, str(CLI)],
            [sys.executable, str(CLI), "--unknown"],
        ):
            with self.subTest(argv=argv):
                run = subprocess.run(
                    argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
                self.assertNotEqual(run.returncode, 0)
                error = json.loads(run.stdout)
                self.assertEqual(error["schema_version"], 1)
                self.assertEqual(error["error"]["code"], "MALFORMED_INVOCATION")

    def test_simple_without_upstream_is_blocked_at_public_seam(self):
        source = commit(self.repo, "change")
        git(self.repo, "config", "branch.topic.pushRemote", "publish")
        result = self.plan(raw_request(self.start, source, explicit_destination=None))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "PUSH_DEFAULT_AMBIGUOUS")

    def test_invalid_configured_push_remote_is_a_repository_gate(self):
        source = commit(self.repo, "change")
        git(self.repo, "config", "branch.topic.pushRemote", "")

        result = self.plan(raw_request(self.start, source, explicit_destination=None))

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "DESTINATION_REMOTE_INVALID")

    def test_remote_push_without_colon_resolves_current_branch(self):
        source = commit(self.repo, "change")
        git(self.repo, "config", "branch.topic.pushRemote", "publish")
        git(self.repo, "config", "branch.topic.remote", "publish")
        git(self.repo, "config", "branch.topic.merge", "refs/heads/topic")
        git(self.repo, "config", "remote.publish.push", "refs/heads/topic")

        result = self.plan(raw_request(self.start, source, explicit_destination=None))

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["destination"]["ref"], "refs/heads/topic")

    def test_every_named_in_progress_operation_blocks_at_public_seam(self):
        source = commit(self.repo, "change")
        markers = {
            "MERGE_HEAD": False,
            "rebase-merge": True,
            "rebase-apply": True,
            "CHERRY_PICK_HEAD": False,
            "REVERT_HEAD": False,
            "BISECT_LOG": False,
            "sequencer": True,
        }
        for marker, is_directory in markers.items():
            path = Path(git(self.repo, "rev-parse", "--git-path", marker))
            if not path.is_absolute():
                path = self.repo / path
            if is_directory:
                path.mkdir(parents=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(self.start + "\n", encoding="ascii")
            try:
                result = self.plan(raw_request(self.start, source))
                self.assertEqual(result["status"], "blocked", marker)
                self.assertEqual(
                    result["reasons"][0]["code"], "GIT_OPERATION_IN_PROGRESS"
                )
                self.assertIn(marker, result["reasons"][0]["evidence"]["markers"])
            finally:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)

    def test_temp_ref_collision_is_blocked_without_overwrite_or_cleanup(self):
        source = commit(self.repo, "change")
        token = "1" * 32
        temp_ref = f"refs/versionkeeping/publication/{token}"
        git(self.repo, "update-ref", temp_ref, source)
        original_token_hex = adapter.secrets.token_hex
        adapter.secrets.token_hex = lambda _size: token
        try:
            result = self.plan(raw_request(self.start, source))
        finally:
            adapter.secrets.token_hex = original_token_hex

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "TEMP_REF_COLLISION")
        self.assertEqual(git(self.repo, "rev-parse", temp_ref), source)

    def test_temp_ref_cleanup_failure_is_blocked_with_safe_observation_context(self):
        source = commit(self.repo, "change")
        original_run = adapter.GitRepository.run

        def fail_delete(repo, args, check=True, allowed=(), env_overrides=None):
            if args[:2] == ["update-ref", "-d"]:
                return subprocess.CompletedProcess(
                    ["git", *args], 1, "", "injected cleanup failure"
                )
            return original_run(
                repo,
                args,
                check=check,
                allowed=allowed,
                env_overrides=env_overrides,
            )

        adapter.GitRepository.run = fail_delete
        try:
            result = self.plan(raw_request(self.start, source))
        finally:
            adapter.GitRepository.run = original_run

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "TEMP_REF_CLEANUP_FAILED")
        self.assertEqual(result["destination"]["remote"], "publish")
        self.assertEqual(result["destination"]["ref"], "refs/heads/topic")
        self.assertTrue(
            result["destination"]["endpoint_fingerprint"].startswith("sha256:")
        )
        self.assertTrue(result["destination"]["config_digest"].startswith("sha256:"))
        self.assertEqual(result["target"], {"present": True, "sha": self.start})
        self.assertNotIn(str(self.remote), json.dumps(result))

    def test_existing_target_does_not_probe_unrelated_advertised_heads(self):
        source = commit(self.repo, "change")
        original_run_endpoint = adapter._run_endpoint

        def malformed_heads(repo, endpoint, prefix, suffix=(), **kwargs):
            if prefix == ["ls-remote", "--heads"]:
                return subprocess.CompletedProcess(
                    ["git", *prefix], 0, "malformed-output\n", ""
                )
            return original_run_endpoint(repo, endpoint, prefix, suffix, **kwargs)

        adapter._run_endpoint = malformed_heads
        try:
            result = self.plan(raw_request(self.start, source))
        finally:
            adapter._run_endpoint = original_run_endpoint

        self.assertEqual(result["status"], "ready")

    def test_absent_target_malformed_advertised_heads_is_a_stable_policy_gate(self):
        source = commit(self.repo, "change")
        original_run_endpoint = adapter._run_endpoint

        def malformed_heads(repo, endpoint, prefix, suffix=(), **kwargs):
            if prefix == ["ls-remote", "--heads"]:
                return subprocess.CompletedProcess(
                    ["git", *prefix], 0, "malformed-output\n", ""
                )
            return original_run_endpoint(repo, endpoint, prefix, suffix, **kwargs)

        adapter._run_endpoint = malformed_heads
        try:
            result = self.plan(
                raw_request(
                    self.start,
                    source,
                    explicit_destination={
                        "remote": "publish",
                        "ref": "refs/heads/new",
                    },
                    allow_create=True,
                )
            )
        finally:
            adapter._run_endpoint = original_run_endpoint

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"][0]["code"], "REMOTE_REF_PROBE_MALFORMED")
        self.assertEqual(result["destination"]["remote"], "publish")
        self.assertNotIn(str(self.remote), json.dumps(result))

    def test_push_plan_is_data_not_a_remote_name_actuator(self):
        source = commit(self.repo, "change")
        result = self.plan(raw_request(self.start, source))
        self.assertEqual(
            result["push"]["options"],
            ["--no-follow-tags", "--recurse-submodules=check"],
        )
        self.assertEqual(result["push"]["refspec"], f"{source}:refs/heads/topic")
        self.assertNotIn("argv", result["push"])
        self.assertNotIn("publish", json.dumps(result["push"]))

    def test_configured_hooks_block_and_event_switches_disable_hooks(self):
        for hook_name in ("probe", ""):
            with self.subTest(hook_name=hook_name):
                with tempfile.TemporaryDirectory() as scratch:
                    empty_home = Path(scratch) / "home"
                    empty_home.mkdir(mode=0o700)
                    with self._notice_environment(empty_home, "host-compatible"):
                        repo_path = Path(scratch) / "repo"
                        git(Path(scratch), "init", "-b", "topic", str(repo_path))
                        commit(repo_path, "base")
                        marker = Path(scratch) / "hook-ran"
                        with (repo_path / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write(
                                f'[hook "{hook_name}"]\n'
                                "\tevent = reference-transaction\n"
                                f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                            )
                        with adapter.GitRepository(
                            repo_path, config_profile="host-compatible"
                        ) as repo:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["update-ref", "refs/heads/probe", "HEAD"])
                            self.assertEqual(
                                raised.exception.code, "UNSAFE_GIT_CONFIGURATION"
                            )
                        self.assertFalse(marker.exists())

        for label, raw_snippet in (
            ("hook-cr", b'[hook "a\rb"]\n\tevent = reference-transaction\n\tcommand = "true"\n'),
            ("url-cr", b'[url "https://example.invalid/\r"]\n\tpushInsteadOf = https://github.com/\n'),
            ("remote-cr", b'[remote "a\rb"]\n\tuploadpack = /bin/true\n'),
            ("credential-cr", b'[credential "https://a\rb"]\n\thelper = /bin/true\n'),
        ):
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    empty_home = Path(scratch) / "home"
                    empty_home.mkdir(mode=0o700)
                    with self._notice_environment(empty_home, "host-compatible"):
                        repo_path = Path(scratch) / "repo"
                        git(Path(scratch), "init", "-b", "topic", str(repo_path))
                        commit(repo_path, "base")
                        with (repo_path / ".git/config").open("ab") as handle:
                            handle.write(raw_snippet)
                        with adapter.GitRepository(
                            repo_path, config_profile="host-compatible"
                        ) as repo:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo._establish_inert_policy()
                            self.assertEqual(
                                raised.exception.code, "UNSAFE_GIT_CONFIGURATION"
                            )

        with tempfile.TemporaryDirectory() as scratch:
            empty_home = Path(scratch) / "home"
            empty_home.mkdir(mode=0o700)
            with self._notice_environment(empty_home, "host-compatible"):
                repo_path = Path(scratch) / "repo"
                git(Path(scratch), "init", "-b", "topic", str(repo_path))
                commit(repo_path, "base")
                marker = Path(scratch) / "late-hook-ran"
                with adapter.GitRepository(
                    repo_path, config_profile="host-compatible"
                ) as repo:
                    repo._establish_inert_policy()
                    with (repo_path / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(
                            '[hook "probe"]\n'
                            "\tevent = reference-transaction\n"
                            f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                            "\tenabled = true\n"
                            '[hook "reference-transaction"]\n'
                            "\tenabled = true\n"
                        )
                    with self.assertRaises(adapter.PolicyGate) as raised:
                        repo.run(["update-ref", "refs/heads/probe", "HEAD"])
                    self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                    # Without the recheck, the event switches alone keep the hook
                    # from running.
                    repo._run_raw(["update-ref", "refs/heads/probe", "HEAD"])
                self.assertFalse(marker.exists())

    def test_filter_written_after_first_check_blocks_next_command(self):
        for profile in ("host-compatible", "hardened"):
            with self.subTest(profile=profile):
                with tempfile.TemporaryDirectory() as scratch:
                    empty_home = Path(scratch) / "home"
                    empty_home.mkdir(mode=0o700)
                    with self._notice_environment(empty_home, profile):
                        repo_path = Path(scratch) / "repo"
                        git(Path(scratch), "init", "-b", "topic", str(repo_path))
                        commit(repo_path, "base")
                        (repo_path / ".gitattributes").write_text(
                            "* filter=probe\n", encoding="utf-8"
                        )
                        git(repo_path, "add", "--", ".gitattributes")
                        git(repo_path, "commit", "-m", "attributes")
                        marker = Path(scratch) / "filter-ran"
                        with adapter.GitRepository(
                            repo_path, config_profile=profile
                        ) as repo:
                            repo.run(["status", "--porcelain"])
                            with (repo_path / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write(
                                    '[filter "probe"]\n'
                                    f'\tclean = "touch {shlex.quote(str(marker))}; cat"\n'
                                )
                            (repo_path / "base").write_text("changed", encoding="utf-8")
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["status", "--porcelain"])
                            self.assertEqual(
                                raised.exception.code, "UNSAFE_GIT_CONFIGURATION"
                            )
                        self.assertFalse(marker.exists())

    def _install_hooks_for_notice(self, repo_path: Path) -> tuple[Path, Path, str]:
        """Hook files in the repository and a hook in a user configuration."""
        marker = self.root / "hook-ran"
        secret = "hook-text-83d1f0"
        text = f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n"
        hooks = repo_path / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        for name, mode in (
            ("pre-push", 0o700),
            ("reference-transaction", 0o700),
            # Git does not run a hook file that is not executable or a sample.
            ("post-commit", 0o600),
            ("pre-commit.sample", 0o700),
        ):
            (hooks / name).write_text(text, encoding="utf-8")
            (hooks / name).chmod(mode)
        home = self.root / "notice-home"
        home.mkdir(mode=0o700)
        (home / ".gitconfig").write_text(
            '[hook "large files"]\n'
            f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
            "\tevent = pre-push\n"
            '[hook "switched-off-by-user"]\n'
            f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
            "\tevent = pre-push\n"
            "\tenabled = false\n",
            encoding="utf-8",
        )
        return home, marker, secret

    def _notice_environment(self, home: Path, profile: str):
        return mock.patch.dict(
            os.environ,
            {
                adapter.GIT_CONFIG_PROFILE_ENV: profile,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "xdg"),
            },
        )

    @staticmethod
    def _notices(stderr: str) -> list[str]:
        return [line for line in stderr.splitlines() if line.startswith("notice: ")]

    def _refuses_configured_hook(self, home: Path, marker: Path, event: str) -> bool:
        """Check the refusal where the installed Git cannot switch the hook off.

        Returns whether the user-level hook for `event` in `home` is refused.
        """
        with adapter.GitRepository(self.repo, config_profile="host-compatible") as repo:
            if switches_off_configured_hooks(repo.git_executable):
                return False
        stderr = io.StringIO()
        with (
            self._notice_environment(home, "host-compatible"),
            redirect_stderr(stderr),
        ):
            with adapter.GitRepository(self.repo) as repo:
                with self.assertRaises(adapter.PolicyGate) as raised:
                    repo.run(["update-ref", "refs/heads/probe", self.start])
        self.assertEqual(raised.exception.code, "GIT_HOOK_SWITCH_UNVERIFIED")
        self.assertEqual(raised.exception.evidence, {"events": [event]})
        # A refused run gives no notice and reaches no hook.
        self.assertEqual(self._notices(stderr.getvalue()), [])
        self.assertFalse(marker.exists())
        return True

    def test_planner_names_skipped_hooks_on_standard_error_only(self):
        source = commit(self.repo, "change")
        without_hooks = self.plan(raw_request(self.start, source))
        home, marker, secret = self._install_hooks_for_notice(self.repo)
        configured = 'pre-push (configured hook "large files", global configuration); '
        if self._refuses_configured_hook(home, marker, "pre-push"):
            # Go on with the hook files alone.
            (home / ".gitconfig").write_text("", encoding="utf-8")
            configured = ""
        expected = {
            "host-compatible": (
                "notice: Git hooks switched off in this repository for this run "
                f"and not run in it: {configured}"
                "pre-push (hook file); reference-transaction (hook file)"
            ),
            # The hardened profile does not load user-level configuration, so
            # a hook defined only there is not seen and not listed.
            "hardened": (
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: "
                "pre-push (hook file); reference-transaction (hook file)"
            ),
        }
        for profile, notice in expected.items():
            with self.subTest(profile=profile):
                stderr = io.StringIO()
                with self._notice_environment(home, profile), redirect_stderr(stderr):
                    result = self.plan(raw_request(self.start, source))
                self.assertEqual(result["status"], "ready", result)
                self.assertEqual(self._notices(stderr.getvalue()), [notice])
                self.assertEqual(without_hooks.get("skipped_pre_push_hooks"), [])
                expected_pre_push = (
                    [
                        'pre-push (configured hook "large files", global configuration)',
                        "pre-push (hook file)",
                    ]
                    if profile == "host-compatible" and configured
                    else ["pre-push (hook file)"]
                )
                self.assertEqual(
                    result.get("skipped_pre_push_hooks"), expected_pre_push
                )
                self.assertEqual(set(result), set(without_hooks))
                self.assertNotIn(secret, stderr.getvalue() + json.dumps(result))
        self.assertFalse(marker.exists())

    def test_notice_is_printed_once_and_only_when_a_hook_is_skipped(self):
        hooks = self.repo / ".git/hooks"
        if hooks.is_dir():
            shutil.rmtree(hooks)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            with adapter.GitRepository(self.repo) as repo:
                repo.run(["status", "--porcelain"])
        # No hook is installed yet, so there is nothing to give notice of.
        self.assertEqual(self._notices(stderr.getvalue()), [])

        home, marker, _secret = self._install_hooks_for_notice(self.repo)
        # A hook file that cannot be read is still named: it is never opened.
        (hooks / "pre-push").chmod(0o100)
        stderr = io.StringIO()
        with self._notice_environment(home, "hardened"), redirect_stderr(stderr):
            with adapter.GitRepository(self.repo) as repo:
                repo.run(["status", "--porcelain"])
                repo.run(["status", "--porcelain"])
        self.assertEqual(
            self._notices(stderr.getvalue()),
            [
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: "
                "pre-push (hook file); reference-transaction (hook file)"
            ],
        )

        # The tool refuses a repository that configures a filter; it runs no
        # further Git command there, so there is nothing to give notice of.
        with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write('[filter "probe"]\n\tsmudge = cat\n')
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            with adapter.GitRepository(self.repo) as repo:
                with self.assertRaises(adapter.PolicyGate):
                    repo.run(["status", "--porcelain"])
        self.assertEqual(self._notices(stderr.getvalue()), [])
        self.assertFalse(marker.exists())

    def test_notice_follows_a_user_level_hooks_directory(self):
        home, marker, _secret = self._install_hooks_for_notice(self.repo)
        shared = home / "shared-hooks"
        shared.mkdir(mode=0o700)
        (shared / "pre-rebase").write_text("#!/bin/sh\n", encoding="utf-8")
        (shared / "pre-rebase").chmod(0o700)
        with (home / ".gitconfig").open("a", encoding="utf-8") as handle:
            handle.write(f"[core]\n\thooksPath = {shared}\n")
        with self._notice_environment(home, "host-compatible"):
            with adapter.GitRepository(self.repo) as repo:
                notice = repo.skipped_hooks_notice()
        # Git would use the configured directory, not the repository's own.
        self.assertEqual(
            notice,
            "notice: Git hooks switched off in this repository for this run "
            "and not run in it: "
            "pre-rebase (hook file); "
            'pre-push (configured hook "large files", global configuration)',
        )
        self.assertFalse(marker.exists())

    def test_notice_reports_when_hooks_cannot_be_listed(self):
        with adapter.GitRepository(self.repo) as repo:
            with mock.patch.object(
                repo,
                "_repository_skipped_hook_names",
                side_effect=adapter.PolicyGate("GIT_COMMAND_TIMEOUT"),
            ):
                notice = repo.skipped_hooks_notice()
        self.assertEqual(
            notice,
            "notice: Git hooks are switched off in this repository for "
            "this run; the hooks that did not run in it could not be listed",
        )

    def test_skipped_hook_names_parse_git_booleans(self):
        base = [
            ("global", "hook.h.command", "cmd"),
            ("global", "hook.h.event", "pre-push"),
        ]
        named = ['pre-push (configured hook "h", global configuration)']
        for key in ("hook.h.enabled", "hook.pre-push.enabled"):
            with self.subTest(equivalence=key):
                self.assertEqual(
                    adapter._skipped_hook_names([*base, ("local", key, "00")], None),
                    adapter._skipped_hook_names([*base, ("local", key, "false")], None),
                )
                self.assertEqual(
                    adapter._skipped_hook_names([*base, ("local", key, "00")], None),
                    [],
                )

        false_values = (
            "", "false", "FALSE", "False", "no", "NO", "off", "OFF",
            "0", "00", "000", "+0", "-0", "0x0", "0X00",
            "0k", "0K", "0m", "0M", "0g", "0G", "00k", "0x0k", "-0k",
            " 0", "\t0", "\n0", "\v0", "\f0", "\r0", " 00k",
        )
        true_values = (
            None, "true", "TRUE", "True", "yes", "YES", "on", "ON",
            "1", "01", "010", "0x1", "0b0", "0B0", "+0b0", "-0b0", " 0b0",
            "0b00k", "0b1", "0B1", "+0b1", "-0b1", " 0b1", "0b1k",
            "-0b10000000000000000000000000000000",
            "0b1111111111111111111111111111111",
            "-1", "+1", "2", "1k", " 1",
            "2147483647", "-2147483648", "2097151k", "-2097152k", "1g", "-2g",
            "2047m", "-2048m", "0x7fffffff", "-0x80000000", "017777777777",
            "-020000000000",
        )
        ignored_values = (
            "maybe", "f", "n", "t", "y", "0.0", "0 ", "0\n", "0 k", "0kb",
            "08", "09", "0x", "0b", "0b2", "0xk", "0bk", "0o0", "+", "+-0", "0_0",
            "0b10000000000000000000000000000000",
            "-0b10000000000000000000000000000001",
            "0b10g",
            " false", "false ", "2147483648", "-2147483649", "2097152k",
            "-2097153k", "2048m", "-2049m", "2g", "-3g", "99999999999999999999",
            "1" + "0" * 5000, "\u0660", "0\u212a", "\u00a00", "ye\u017f",
            "o\ufb00", "\x1c0",
        )
        groups = (
            ("false", false_values, ([], [], [])),
            ("true", true_values, (named, named, named)),
            ("ignored", ignored_values, (named, [], named)),
        )
        for group, values, (alone, after_false, after_true) in groups:
            for value in values:
                with self.subTest(group=group, value=value):
                    self.assertEqual(
                        adapter._skipped_hook_names(
                            [*base, ("global", "hook.h.enabled", value)], None
                        ),
                        alone,
                    )
                    self.assertEqual(
                        adapter._skipped_hook_names(
                            [
                                *base,
                                ("global", "hook.h.enabled", "false"),
                                ("global", "hook.h.enabled", value),
                            ],
                            None,
                        ),
                        after_false,
                    )
                    self.assertEqual(
                        adapter._skipped_hook_names(
                            [
                                *base,
                                ("global", "hook.h.enabled", "true"),
                                ("global", "hook.h.enabled", value),
                            ],
                            None,
                        ),
                        after_true,
                    )

        for value in ("0b0", "0B0", "-0b0", " 0b00k"):
            with self.subTest(event_alone=value):
                self.assertEqual(
                    adapter._skipped_hook_names(
                        [*base, ("local", "hook.pre-push.enabled", value)],
                        None,
                    ),
                    named,
                )

        for first, second, expected in (
            ("false", "maybe", []),
            ("00", "2147483648", []),
            ("true", "maybe", named),
            ("false", "0b1", named),
            ("true", "0b0", named),
            ("false", "0b0", named),
            ("true", "0b00k", named),
        ):
            with self.subTest(event_switch=(first, second)):
                self.assertEqual(
                    adapter._skipped_hook_names(
                        [
                            *base,
                            ("local", "hook.pre-push.enabled", first),
                            ("local", "hook.pre-push.enabled", second),
                        ],
                        None,
                    ),
                    expected,
                )

    def test_skipped_hook_names_keep_hook_file_when_event_switched_off(self):
        hooks = self.root / "event-off-hooks"
        hooks.mkdir(mode=0o700)
        for name in ("post-merge", "pre-push"):
            (hooks / name).write_text("#!/bin/sh\n", encoding="utf-8")
            (hooks / name).chmod(0o700)
        for values in (("false",), ("00",), ("false", "maybe")):
            with self.subTest(values=values):
                entries = [
                    ("global", "hook.event-off.command", "cmd"),
                    ("global", "hook.event-off.event", "post-merge"),
                    ("global", "hook.active.command", "cmd"),
                    ("global", "hook.active.event", "pre-push"),
                    *(
                        ("local", "hook.post-merge.enabled", value)
                        for value in values
                    ),
                ]
                self.assertEqual(
                    adapter._skipped_hook_names(entries, hooks),
                    [
                        "post-merge (hook file)",
                        'pre-push (configured hook "active", global configuration)',
                        "pre-push (hook file)",
                    ],
                )
                self.assertEqual(
                    adapter._skipped_hook_names(entries, None),
                    ['pre-push (configured hook "active", global configuration)'],
                )

    def test_planner_notice_uses_git_booleans_and_keeps_switched_off_event_hook_file(
        self,
    ):
        source = commit(self.repo, "change")
        home, marker, secret = self._install_hooks_for_notice(self.repo)
        refuses = self._refuses_configured_hook(home, marker, "pre-push")
        hooks = self.repo / ".git/hooks"
        (hooks / "post-merge").write_text(
            f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
            encoding="utf-8",
        )
        (hooks / "post-merge").chmod(0o700)
        with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                '[hook "post-merge"]\n'
                "\tenabled = 00\n"
                '[hook "reference-transaction"]\n'
                "\tenabled = false\n"
            )
        if refuses:
            (home / ".gitconfig").write_text("", encoding="utf-8")
            expected_configured: list[str] = []
        else:
            with (home / ".gitconfig").open("a", encoding="utf-8") as handle:
                handle.write(
                    '[hook "off-by-00"]\n'
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    "\tevent = pre-push\n"
                    "\tenabled = 00\n"
                    '[hook "off-then-ignored"]\n'
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    "\tevent = pre-push\n"
                    "\tenabled = false\n"
                    "\tenabled = maybe\n"
                    '[hook "on-then-ignored"]\n'
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    "\tevent = pre-push\n"
                    "\tenabled = true\n"
                    "\tenabled = maybe\n"
                    '[hook "off-by-event-00"]\n'
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    "\tevent = post-merge\n"
                    '[hook "off-by-event-false"]\n'
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    "\tevent = reference-transaction\n"
                )
            expected_configured = [
                'pre-push (configured hook "large files", global configuration)',
                'pre-push (configured hook "on-then-ignored", global configuration)',
            ]
        expected_notice = (
            "notice: Git hooks switched off in this repository for this run "
            "and not run in it: "
            + "; ".join(
                [
                    "post-merge (hook file)",
                    *expected_configured,
                    "pre-push (hook file)",
                    "reference-transaction (hook file)",
                ]
            )
        )
        stderr = io.StringIO()
        with (
            self._notice_environment(home, "host-compatible"),
            redirect_stderr(stderr),
        ):
            result = self.plan(raw_request(self.start, source))
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(self._notices(stderr.getvalue()), [expected_notice])
        self.assertNotIn(secret, stderr.getvalue() + json.dumps(result))
        self.assertFalse(marker.exists())

    def _command_config(self, repo) -> dict[str, str]:
        return {
            repo.env[f"GIT_CONFIG_KEY_{index}"]: repo.env[f"GIT_CONFIG_VALUE_{index}"]
            for index in range(int(repo.env["GIT_CONFIG_COUNT"]))
        }

    def _user_hook_home(self, lines: str) -> tuple[Path, Path]:
        """A user configuration that defines one hook; `{touch}` runs it."""
        marker = self.root / "user-hook-ran"
        home = self.root / "user-hook-home"
        home.mkdir(mode=0o700)
        (home / ".gitconfig").write_text(
            lines.format(touch=f"touch {shlex.quote(str(marker))}"),
            encoding="utf-8",
        )
        return home, marker

    def test_both_profiles_point_every_command_at_an_empty_hooks_directory(self):
        for profile in ("host-compatible", "hardened"):
            with self.subTest(profile=profile):
                with adapter.GitRepository(self.repo, config_profile=profile) as repo:
                    config = self._command_config(repo)
                    self.assertEqual(config["core.hooksPath"], str(repo.hooks_path))
                    self.assertEqual(list(repo.hooks_path.iterdir()), [])
                    for event in adapter.DISABLED_HOOK_EVENTS:
                        self.assertEqual(config[f"hook.{event}.enabled"], "false")
                    # The default profile adds nothing else from the closed set.
                    self.assertEqual(
                        "credential.helper" in config, profile == "hardened"
                    )

    def test_hook_file_stays_out_when_git_ignores_the_event_switch(self):
        marker = self.root / "hook-file-ran"
        hooks = self.repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "reference-transaction").write_text(
            f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
        )
        (hooks / "reference-transaction").chmod(0o700)
        empty_home = self.root / "empty-home"
        empty_home.mkdir(mode=0o700)
        for profile in ("host-compatible", "hardened"):
            with self.subTest(profile=profile):
                marker.unlink(missing_ok=True)
                stderr = io.StringIO()
                with (
                    self._notice_environment(empty_home, profile),
                    mock.patch.object(
                        subprocess,
                        "run",
                        git_ignoring_command_config(r"hook\..*\.enabled"),
                    ),
                    redirect_stderr(stderr),
                ):
                    with adapter.GitRepository(self.repo) as repo:
                        repo.run(["update-ref", "refs/heads/probe", self.start])
                        repo.run(["update-ref", "-d", "refs/heads/probe"])
                # The notice says the hook did not run, and it did not.
                self.assertEqual(
                    self._notices(stderr.getvalue()),
                    [
                        "notice: Git hooks switched off in this repository for "
                        "this run and not run in it: "
                        "reference-transaction (hook file)"
                    ],
                )
                self.assertFalse(marker.exists())
        # Control: an ordinary Git command runs the same hook file.
        git(
            self.repo,
            "update-ref",
            "refs/heads/probe",
            self.start,
            env={
                "HOME": str(empty_home),
                "XDG_CONFIG_HOME": str(empty_home / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            },
        )
        self.assertTrue(marker.exists())

    def test_run_is_refused_when_git_does_not_apply_command_configuration(self):
        marker = self.root / "hook-file-ran"
        hooks = self.repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "reference-transaction").write_text(
            f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
        )
        (hooks / "reference-transaction").chmod(0o700)
        for profile in ("host-compatible", "hardened"):
            with self.subTest(profile=profile):
                stderr = io.StringIO()
                with (
                    mock.patch.object(
                        subprocess, "run", git_ignoring_command_config(r".*")
                    ),
                    redirect_stderr(stderr),
                ):
                    with adapter.GitRepository(
                        self.repo, config_profile=profile
                    ) as repo:
                        with self.assertRaises(adapter.PolicyGate) as raised:
                            repo.run(["update-ref", "refs/heads/probe", self.start])
                self.assertEqual(
                    raised.exception.code, "GIT_COMMAND_CONFIGURATION_NOT_APPLIED"
                )
                # A refused run gives no notice and reaches no hook.
                self.assertEqual(self._notices(stderr.getvalue()), [])
                self.assertFalse(marker.exists())

    def test_user_level_configured_hook_is_kept_off_and_the_switch_is_tried_once(
        self,
    ):
        home, marker = self._user_hook_home(
            '[hook "team"]\n\tcommand = "{touch}"\n\tevent = reference-transaction\n'
        )
        if self._refuses_configured_hook(home, marker, "reference-transaction"):
            return
        stderr = io.StringIO()
        with (
            self._notice_environment(home, "host-compatible"),
            redirect_stderr(stderr),
        ):
            with adapter.GitRepository(self.repo) as repo:
                with mock.patch.object(
                    repo,
                    "_git_honors_hook_event_switch",
                    wraps=repo._git_honors_hook_event_switch,
                ) as probe:
                    repo.run(["update-ref", "refs/heads/probe", self.start])
                    repo.run(["update-ref", "-d", "refs/heads/probe"])
                self.assertEqual(
                    [call.args for call in probe.call_args_list],
                    [({("probe", "reference-transaction")},)],
                )
        self.assertEqual(
            self._notices(stderr.getvalue()),
            [
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: reference-transaction "
                '(configured hook "team", global configuration)'
            ],
        )
        self.assertFalse(marker.exists())
        # Control: an ordinary Git command with that configuration runs it.
        git(
            self.repo,
            "update-ref",
            "refs/heads/probe",
            self.start,
            env={
                "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        self.assertTrue(marker.exists())

    def test_user_level_configured_hook_is_refused_when_git_ignores_the_switch(
        self,
    ):
        source = commit(self.repo, "change")
        home, marker = self._user_hook_home(
            '[hook "team"]\n\tcommand = "{touch}"\n\tevent = reference-transaction\n'
        )
        stderr = io.StringIO()
        with (
            self._notice_environment(home, "host-compatible"),
            mock.patch.object(
                subprocess, "run", git_ignoring_command_config(r"hook\..*\.enabled")
            ),
            redirect_stderr(stderr),
        ):
            result = self.plan(raw_request(self.start, source))
        self.assertEqual(result["status"], "blocked", result)
        self.assertEqual(
            result["reasons"],
            [
                {
                    "code": "GIT_HOOK_SWITCH_UNVERIFIED",
                    "evidence": {"events": ["reference-transaction"]},
                }
            ],
        )
        # Nothing claims the hook stayed out, and trying the switch did not
        # reach the user's hook either.
        self.assertEqual(self._notices(stderr.getvalue()), [])
        self.assertFalse(marker.exists())
        self.assertNotIn(str(marker), stderr.getvalue() + json.dumps(result))

    def test_user_level_configured_hook_without_a_switch_is_refused(self):
        cases = {
            "an event the tool does not switch off": (
                '[hook "team"]\n\tcommand = "{touch}"\n\tevent = not-a-listed-event\n'
            ),
            "one listed event and one that is not": (
                '[hook "team"]\n\tcommand = "{touch}"\n'
                "\tevent = pre-push\n\tevent = not-a-listed-event\n"
            ),
            "no event": '[hook "team"]\n\tcommand = "{touch}"\n',
            "a name that is itself an event": (
                '[hook "pre-push"]\n\tcommand = "{touch}"\n\tevent = pre-push\n'
            ),
        }
        home, marker = self._user_hook_home("")
        for label, lines in cases.items():
            with self.subTest(hook=label):
                (home / ".gitconfig").write_text(
                    lines.format(touch=f"touch {shlex.quote(str(marker))}"),
                    encoding="utf-8",
                )
                stderr = io.StringIO()
                with (
                    self._notice_environment(home, "host-compatible"),
                    redirect_stderr(stderr),
                ):
                    with adapter.GitRepository(self.repo) as repo:
                        with mock.patch.object(
                            repo, "_git_honors_hook_event_switch"
                        ) as probe:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["status", "--porcelain"])
                self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                self.assertEqual(
                    raised.exception.evidence, {"config_classes": ["hook.*.command"]}
                )
                probe.assert_not_called()
                self.assertEqual(self._notices(stderr.getvalue()), [])
        self.assertFalse(marker.exists())

    def test_event_named_hook_keys_are_refused_before_probing(self):
        base_config = (self.repo / ".git/config").read_bytes()
        worktree_config = self.repo / ".git/config.worktree"
        home, marker = self._user_hook_home("")
        global_include = home / "included.gitconfig"
        team_hook = (
            '[hook "team"]\n'
            f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
            "\tevent = reference-transaction\n"
        )
        scenarios = (
            ("local-parallel-true", "local", True, '[hook "reference-transaction"]\n\tparallel = true\n'),
            ("local-parallel-valueless", "local", True, '[hook "reference-transaction"]\n\tparallel\n'),
            ("local-parallel-no-hook", "local", False, '[hook "pre-push"]\n\tparallel = true\n'),
            ("local-unknown-key", "local", False, '[hook "pre-push"]\n\ttimeout = 10\n'),
            ("local-event-key", "local", False, '[hook "pre-push"]\n\tevent = pre-push\n'),
            ("worktree-parallel-true", "worktree", True, '[hook "reference-transaction"]\n\tparallel = true\n'),
            ("worktree-parallel-valueless", "worktree", True, '[hook "reference-transaction"]\n\tparallel\n'),
            ("global-parallel-true", "global", True, '[hook "reference-transaction"]\n\tparallel = true\n'),
            ("global-parallel-valueless", "global", True, '[hook "reference-transaction"]\n\tparallel\n'),
            ("global-parallel-no-hook", "global", False, '[hook "pre-push"]\n\tparallel = true\n'),
            ("global-included-parallel-true", "global-included", True, '[hook "reference-transaction"]\n\tparallel = true\n'),
            ("global-included-parallel-valueless", "global-included", True, '[hook "reference-transaction"]\n\tparallel\n'),
        )
        for label, location, with_global_hook, collision in scenarios:
            with self.subTest(case=label):
                (self.repo / ".git/config").write_bytes(base_config)
                worktree_config.unlink(missing_ok=True)
                global_include.unlink(missing_ok=True)
                global_text = team_hook if with_global_hook else ""
                if location == "local":
                    with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(collision)
                elif location == "worktree":
                    with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write("[extensions]\n\tworktreeConfig = true\n")
                    worktree_config.write_text(collision, encoding="utf-8")
                elif location == "global":
                    global_text += collision
                else:
                    global_include.write_text(collision, encoding="utf-8")
                    global_text += f"[include]\n\tpath = {global_include}\n"
                (home / ".gitconfig").write_text(global_text, encoding="utf-8")

                stderr = io.StringIO()
                with (
                    self._notice_environment(home, "host-compatible"),
                    redirect_stderr(stderr),
                ):
                    with adapter.GitRepository(self.repo) as repo:
                        with mock.patch.object(
                            repo, "_git_honors_hook_event_switch"
                        ) as probe:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["update-ref", "refs/heads/probe", self.start])
                self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                self.assertEqual(
                    raised.exception.evidence, {"config_classes": ["hook.<event>.*"]}
                )
                probe.assert_not_called()
                self.assertEqual(self._notices(stderr.getvalue()), [])
        self.assertFalse(marker.exists())

    def test_ordinary_hook_parallel_and_event_settings_stay_allowed(self):
        base_config = (self.repo / ".git/config").read_bytes()
        home, marker = self._user_hook_home("")
        with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                '[hook "team"]\n\tparallel = true\n\tenabled =\n\tjobs =\n'
                '[hook "pre-push"]\n\tenabled = false\n\tjobs = 4\n'
            )
        with self._notice_environment(home, "host-compatible"):
            with adapter.GitRepository(self.repo) as repo:
                repo.run(["status", "--porcelain"])

        for parallel_line in ("\tparallel = true\n", "\tparallel =\n"):
            with self.subTest(parallel=parallel_line.strip()):
                (self.repo / ".git/config").write_bytes(base_config)
                marker.unlink(missing_ok=True)
                (home / ".gitconfig").write_text(
                    '[hook "team"]\n'
                    f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                    "\tevent = reference-transaction\n"
                    f"{parallel_line}",
                    encoding="utf-8",
                )
                with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
                    handle.write(
                        f'[hook "team"]\n{parallel_line}'
                        '[hook "reference-transaction"]\n\tenabled = true\n\tjobs = 4\n'
                    )
                if self._refuses_configured_hook(
                    home, marker, "reference-transaction"
                ):
                    continue
                with self._notice_environment(home, "host-compatible"):
                    with adapter.GitRepository(self.repo) as repo:
                        repo.run(["update-ref", "refs/heads/probe", self.start])
                        repo.run(["update-ref", "-d", "refs/heads/probe"])
                self.assertFalse(marker.exists())
                # Control: an ordinary Git command with that configuration runs it.
                git(
                    self.repo,
                    "update-ref",
                    "refs/heads/probe",
                    self.start,
                    env={
                        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
                        "GIT_CONFIG_NOSYSTEM": "1",
                    },
                )
                self.assertTrue(marker.exists())
                git(
                    self.repo,
                    "update-ref",
                    "-d",
                    "refs/heads/probe",
                    env={
                        "GIT_CONFIG_GLOBAL": os.devnull,
                        "GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_SYSTEM": os.devnull,
                    },
                )

    def test_valueless_hook_settings_are_refused_before_probing(self):
        base_config = (self.repo / ".git/config").read_bytes()
        worktree_config = self.repo / ".git/config.worktree"
        home, marker = self._user_hook_home("")
        global_include = home / "included.gitconfig"
        secret = "valueless-pub-secret-3c81e7"
        team_hook = (
            '[hook "team"]\n'
            f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
            "\tevent = reference-transaction\n"
        )
        snippets = (
            ("team-parallel", '[hook "team"]\n\tparallel\n'),
            ("uppercase-section-and-key", '[HOOK "TEAM"]\n\tPARALLEL\n'),
            ("blank-hook-name-parallel", '[hook ""]\n\tparallel\n'),
            ("event-enabled", '[hook "pre-push"]\n\tenabled\n'),
            ("event-jobs", '[hook "pre-push"]\n\tjobs\n'),
            ("mixed-case-event-enabled", '[hook "Pre-Push"]\n\tENABLED\n'),
            ("unknown-key", '[hook "team"]\n\tunknownkey\n'),
            ("valueless-event-without-command", '[hook "team"]\n\tevent\n'),
            ("valued-then-valueless", '[hook "team"]\n\tparallel = true\n\tparallel\n'),
        )
        for location in ("local", "worktree", "global", "global-included"):
            for with_global_hook in (False, True):
                for label, snippet in snippets:
                    if with_global_hook and label == "valueless-event-without-command":
                        continue
                    with self.subTest(
                        location=location,
                        with_global_hook=with_global_hook,
                        label=label,
                    ):
                        (self.repo / ".git/config").write_bytes(base_config)
                        worktree_config.unlink(missing_ok=True)
                        global_include.unlink(missing_ok=True)
                        global_text = team_hook if with_global_hook else ""
                        if location == "local":
                            with (self.repo / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write(snippet)
                        elif location == "worktree":
                            with (self.repo / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write("[extensions]\n\tworktreeConfig = true\n")
                            worktree_config.write_text(snippet, encoding="utf-8")
                        elif location == "global":
                            global_text += snippet
                        else:
                            global_include.write_text(snippet, encoding="utf-8")
                            global_text += f"[include]\n\tpath = {global_include}\n"
                        (home / ".gitconfig").write_text(global_text, encoding="utf-8")

                        stderr = io.StringIO()
                        with (
                            self._notice_environment(home, "host-compatible"),
                            redirect_stderr(stderr),
                        ):
                            with adapter.GitRepository(self.repo) as repo:
                                with mock.patch.object(
                                    repo, "_git_honors_hook_event_switch"
                                ) as probe:
                                    with self.assertRaises(adapter.PolicyGate) as raised:
                                        repo.run(["status", "--porcelain"])
                        self.assertEqual(
                            raised.exception.code, "UNSAFE_GIT_CONFIGURATION"
                        )
                        self.assertEqual(
                            raised.exception.evidence,
                            {"config_classes": ["hook.*.* without value"]},
                        )
                        probe.assert_not_called()
                        self.assertEqual(self._notices(stderr.getvalue()), [])
                        self.assertNotIn(
                            secret,
                            stderr.getvalue()
                            + str(raised.exception)
                            + json.dumps(raised.exception.evidence),
                        )

        # System scope is checked whenever the profile loads it.
        (self.repo / ".git/config").write_bytes(base_config)
        worktree_config.unlink(missing_ok=True)
        (home / ".gitconfig").write_text("", encoding="utf-8")
        with self._notice_environment(home, "host-compatible"):
            with adapter.GitRepository(self.repo) as repo:
                real_run_raw = repo._run_raw
                fake_inventory = [
                    ("system", "file:/etc/gitconfig", "hook.team.parallel"),
                    ("command", "command line:", "core.hookspath"),
                ]

                def run_with_system_valueless(args, **kwargs):
                    if "--get-regexp" in args and r"^hook\..*\..+$" in args:
                        return subprocess.CompletedProcess(
                            args, 0, "system\0hook.team.parallel\0", ""
                        )
                    return real_run_raw(args, **kwargs)

                with (
                    mock.patch.object(
                        repo, "_config_key_inventory", return_value=fake_inventory
                    ),
                    mock.patch.object(
                        repo, "_run_raw", side_effect=run_with_system_valueless
                    ),
                    mock.patch.object(
                        repo, "_git_honors_hook_event_switch"
                    ) as probe,
                ):
                    with self.assertRaises(adapter.PolicyGate) as raised:
                        repo._establish_inert_policy()
                self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                self.assertEqual(
                    raised.exception.evidence,
                    {"config_classes": ["hook.*.* without value"]},
                )
                probe.assert_not_called()

        # Empty values (`key =`) keep existing behavior.
        (self.repo / ".git/config").write_bytes(base_config)
        with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                '[hook "team"]\n\tparallel =\n\tenabled =\n\tjobs =\n'
                '[hook "pre-push"]\n\tenabled =\n\tjobs =\n'
            )
        with self._notice_environment(home, "host-compatible"):
            with adapter.GitRepository(self.repo) as repo:
                repo.run(["status", "--porcelain"])
        self.assertFalse(marker.exists())

    def test_hardened_refuses_valueless_hook_settings_in_repo_and_worktree(self):
        base_config = (self.repo / ".git/config").read_bytes()
        worktree_config = self.repo / ".git/config.worktree"
        for location, snippet in (
            ("local", '[hook "team"]\n\tparallel\n'),
            ("worktree", '[hook "pre-push"]\n\tenabled\n'),
        ):
            with self.subTest(location=location):
                (self.repo / ".git/config").write_bytes(base_config)
                worktree_config.unlink(missing_ok=True)
                if location == "local":
                    with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(snippet)
                else:
                    with (self.repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write("[extensions]\n\tworktreeConfig = true\n")
                    worktree_config.write_text(snippet, encoding="utf-8")
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    with adapter.GitRepository(self.repo, config_profile="hardened") as repo:
                        with mock.patch.object(
                            repo, "_git_honors_hook_event_switch"
                        ) as probe:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["status", "--porcelain"])
                self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                self.assertEqual(
                    raised.exception.evidence,
                    {"config_classes": ["hook.*.* without value"]},
                )
                probe.assert_not_called()
                self.assertEqual(self._notices(stderr.getvalue()), [])

    def test_user_level_configured_hook_with_valueless_event_or_command_is_refused(
        self,
    ):
        secret = "valueless-hook-command-secret-5e1c9d"
        cases = {
            "valueless event after valid event": (
                '[hook "team"]\n'
                "\tevent = reference-transaction\n"
                "\tevent\n"
                '\tcommand = "{touch} # {secret}"\n'
            ),
            "valueless event before valid event": (
                '[hook "team"]\n'
                "\tevent\n"
                "\tevent = reference-transaction\n"
                '\tcommand = "{touch} # {secret}"\n'
            ),
            "valueless event then reset then valid event": (
                '[hook "team"]\n'
                "\tevent\n"
                "\tevent =\n"
                "\tevent = reference-transaction\n"
                '\tcommand = "{touch} # {secret}"\n'
            ),
            "valueless command": (
                '[hook "team"]\n'
                "\tevent = reference-transaction\n"
                "\tcommand\n"
            ),
            "valueless command before valid command": (
                '[hook "team"]\n'
                "\tevent = reference-transaction\n"
                "\tcommand\n"
                '\tcommand = "{touch} # {secret}"\n'
            ),
            "valueless command after valid command": (
                '[hook "team"]\n'
                "\tevent = reference-transaction\n"
                '\tcommand = "{touch} # {secret}"\n'
                "\tcommand\n"
            ),
        }
        home, marker = self._user_hook_home("")
        for label, lines in cases.items():
            with self.subTest(case=label):
                (home / ".gitconfig").write_text(
                    lines.format(
                        touch=f"touch {shlex.quote(str(marker))}",
                        secret=secret,
                    ),
                    encoding="utf-8",
                )
                stderr = io.StringIO()
                with (
                    self._notice_environment(home, "host-compatible"),
                    redirect_stderr(stderr),
                ):
                    with adapter.GitRepository(self.repo) as repo:
                        with mock.patch.object(
                            repo, "_git_honors_hook_event_switch"
                        ) as probe:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["update-ref", "refs/heads/probe", self.start])
                self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                self.assertEqual(
                    raised.exception.evidence, {"config_classes": ["hook.*.command"]}
                )
                probe.assert_not_called()
                self.assertEqual(self._notices(stderr.getvalue()), [])
                self.assertNotIn(
                    secret,
                    stderr.getvalue()
                    + str(raised.exception)
                    + json.dumps(raised.exception.evidence),
                )
        self.assertFalse(marker.exists())

    def test_mixed_case_event_named_hook_and_keys_are_refused(self):
        home, marker = self._user_hook_home("")
        cases = (
            (
                "mixed-case-hook-name",
                '[hook "Update"]\n'
                "\tevent = reference-transaction\n"
                f'\tcommand = "touch {shlex.quote(str(marker))}"\n',
                ["hook.*.command"],
            ),
            (
                "mixed-case-event-parallel",
                '[hook "Pre-Push"]\n\tparallel = true\n',
                ["hook.<event>.*"],
            ),
        )
        for label, config_text, expected_classes in cases:
            with self.subTest(case=label):
                (home / ".gitconfig").write_text(config_text, encoding="utf-8")
                stderr = io.StringIO()
                with (
                    self._notice_environment(home, "host-compatible"),
                    redirect_stderr(stderr),
                ):
                    with adapter.GitRepository(self.repo) as repo:
                        with mock.patch.object(
                            repo, "_git_honors_hook_event_switch"
                        ) as probe:
                            with self.assertRaises(adapter.PolicyGate) as raised:
                                repo.run(["status", "--porcelain"])
                self.assertEqual(raised.exception.code, "UNSAFE_GIT_CONFIGURATION")
                self.assertEqual(
                    raised.exception.evidence, {"config_classes": expected_classes}
                )
                probe.assert_not_called()
                self.assertEqual(self._notices(stderr.getvalue()), [])
        self.assertFalse(marker.exists())

    @staticmethod
    def _reviewed_json(document: dict) -> tuple[bytes, str]:
        raw = (
            json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        return raw, "sha256:" + hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _deletion_request(expected_target_sha: str) -> dict:
        return {
            "schema_version": 1,
            "remote": "publish",
            "ref": "refs/heads/topic",
            "expected_target_sha": expected_target_sha,
            "verified_merge": {
                "status": "verified",
                "merged_source_sha": expected_target_sha,
                "merged_result_sha": "f" * 40,
            },
            "authorization": {
                "repository": {
                    "authorized": True,
                    "remote": "publish",
                    "ref": "refs/heads/topic",
                    "expected_target_sha": expected_target_sha,
                },
                "operator": {
                    "authorized": True,
                    "remote": "publish",
                    "ref": "refs/heads/topic",
                    "expected_target_sha": expected_target_sha,
                },
            },
        }

    def _pushurl_hasconfig_fixture(self, scratch: Path) -> dict[str, object]:
        setup_home = scratch / "setup-home"
        setup_home.mkdir(mode=0o700)
        isolated_git = {
            "HOME": str(setup_home),
            "XDG_CONFIG_HOME": str(setup_home / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        endpoint_token = "push-endpoint-secret-4f9b2a"
        fetch_remote = scratch / "fetch-remote.git"
        push_remote = scratch / f"{endpoint_token}.git"
        repo = scratch / "repo"
        git(scratch, "init", "--bare", "-b", "main", str(fetch_remote), env=isolated_git)
        git(scratch, "init", "--bare", "-b", "main", str(push_remote), env=isolated_git)
        git(scratch, "init", "-b", "main", str(repo), env=isolated_git)
        fetch_remote.chmod(0o700)
        push_remote.chmod(0o700)
        repo.chmod(0o700)
        (repo / "base").write_text("base\n", encoding="utf-8")
        git(repo, "add", "--", "base", env=isolated_git)
        git(repo, "commit", "-m", "base", env=isolated_git)
        base_sha = git(repo, "rev-parse", "HEAD", env=isolated_git)
        git(repo, "remote", "add", "publish", str(fetch_remote), env=isolated_git)
        git(repo, "remote", "set-url", "--push", "publish", str(push_remote), env=isolated_git)
        git(repo, "push", str(fetch_remote), f"{base_sha}:refs/heads/main", env=isolated_git)
        git(repo, "push", str(push_remote), f"{base_sha}:refs/heads/main", env=isolated_git)
        git(fetch_remote, "symbolic-ref", "HEAD", "refs/heads/main", env=isolated_git)
        git(push_remote, "symbolic-ref", "HEAD", "refs/heads/main", env=isolated_git)
        git(repo, "checkout", "-b", "topic", env=isolated_git)
        git(repo, "push", str(push_remote), f"{base_sha}:refs/heads/topic", env=isolated_git)
        (repo / "change").write_text("change\n", encoding="utf-8")
        git(repo, "add", "--", "change", env=isolated_git)
        git(repo, "commit", "-m", "change", env=isolated_git)
        source_sha = git(repo, "rev-parse", "HEAD", env=isolated_git)
        home = scratch / "user-home"
        home.mkdir(mode=0o700)
        return {
            "repo": repo,
            "fetch_remote": fetch_remote,
            "push_remote": push_remote,
            "endpoint_token": endpoint_token,
            "base_sha": base_sha,
            "source_sha": source_sha,
            "home": home,
            "pub_request": raw_request(base_sha, source_sha),
            "del_request": self._deletion_request(base_sha),
        }

    def test_transport_endpoint_hasconfig_parallel_collision_blocks_publication_and_deletion(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            fx = self._pushurl_hasconfig_fixture(Path(td).resolve())
            repo = fx["repo"]
            home = fx["home"]
            push_remote = fx["push_remote"]
            endpoint_token = fx["endpoint_token"]
            secret = "hasconfig-parallel-secret-9c41e2"
            prepush_marker = Path(td) / "prepush-ran"
            reftrx_marker = Path(td) / "reftrx-ran"

            # Build valid reviewed publication and deletion plans before enabling
            # the endpoint-only include so execution paths can be exercised directly.
            (home / ".gitconfig").write_text("", encoding="utf-8")
            with self._notice_environment(home, "host-compatible"):
                ready_pub = plan_repository(repo, fx["pub_request"])
                self.assertEqual(ready_pub["status"], "ready", ready_pub)
                pub_bytes, pub_digest = self._reviewed_json(ready_pub)
                ready_del = plan_remote_ref_deletion(repo, fx["del_request"])
                self.assertEqual(ready_del["status"], "ready", ready_del)
                del_bytes, del_digest = self._reviewed_json(ready_del)

            included = home / "push-only.gitconfig"
            included.write_text(
                '[hook "endpoint-push"]\n'
                "\tevent = pre-push\n"
                f'\tcommand = "touch {shlex.quote(str(prepush_marker))} # {secret}"\n'
                '[hook "pre-push"]\n'
                "\tparallel = true\n"
                '[hook "endpoint-reftrx"]\n'
                "\tevent = reference-transaction\n"
                f'\tcommand = "touch {shlex.quote(str(reftrx_marker))} # {secret}"\n'
                '[hook "reference-transaction"]\n'
                "\tparallel = true\n",
                encoding="utf-8",
            )
            (home / ".gitconfig").write_text(
                f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                f"\tpath = {included}\n",
                encoding="utf-8",
            )

            operations = (
                ("plan-publication", lambda: plan_repository(repo, fx["pub_request"]), None),
                (
                    "execute-publication",
                    lambda: execute_repository(repo, pub_bytes, pub_digest),
                    "push_attempted",
                ),
                ("plan-deletion", lambda: plan_remote_ref_deletion(repo, fx["del_request"]), None),
                (
                    "execute-deletion",
                    lambda: execute_remote_ref_deletion(repo, del_bytes, del_digest),
                    "deletion_attempted",
                ),
            )
            real_run = subprocess.run
            for label, action, attempted_key in operations:
                with self.subTest(operation=label):
                    stderr = io.StringIO()
                    observed_argv: list[list[str]] = []

                    def recording_run(arguments, *args, **kwargs):
                        observed_argv.append(list(arguments))
                        return real_run(arguments, *args, **kwargs)

                    with (
                        self._notice_environment(home, "host-compatible"),
                        mock.patch.object(
                            adapter.GitRepository, "_git_honors_hook_event_switch"
                        ) as probe,
                        mock.patch.object(subprocess, "run", recording_run),
                        redirect_stderr(stderr),
                    ):
                        result = action()
                    self.assertEqual(result["status"], "blocked", result)
                    if attempted_key is not None:
                        self.assertFalse(result[attempted_key])
                    self.assertEqual(
                        result["reasons"],
                        [
                            {
                                "code": "UNSAFE_GIT_CONFIGURATION",
                                "evidence": {"config_classes": ["hook.<event>.*"]},
                            }
                        ],
                    )
                    probe.assert_not_called()
                    self.assertEqual(self._notices(stderr.getvalue()), [])
                    combined = stderr.getvalue() + json.dumps(result)
                    self.assertNotIn(str(push_remote), combined)
                    self.assertNotIn(endpoint_token, combined)
                    self.assertNotIn(secret, combined)
                    for argv in observed_argv:
                        joined = " ".join(argv)
                        self.assertNotIn(str(push_remote), joined)
                        self.assertNotIn(endpoint_token, joined)
            self.assertFalse(prepush_marker.exists())
            self.assertFalse(reftrx_marker.exists())

    def test_transport_endpoint_hasconfig_ordinary_hook_blocks_when_switch_unverified(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            fx = self._pushurl_hasconfig_fixture(Path(td).resolve())
            repo = fx["repo"]
            home = fx["home"]
            push_remote = fx["push_remote"]
            endpoint_token = fx["endpoint_token"]
            secret = "hasconfig-ordinary-secret-7a82b4"
            prepush_marker = Path(td) / "prepush-ran"
            reftrx_marker = Path(td) / "reftrx-ran"

            (home / ".gitconfig").write_text("", encoding="utf-8")
            with self._notice_environment(home, "host-compatible"):
                ready_pub = plan_repository(repo, fx["pub_request"])
                self.assertEqual(ready_pub["status"], "ready", ready_pub)
                pub_bytes, pub_digest = self._reviewed_json(ready_pub)
                ready_del = plan_remote_ref_deletion(repo, fx["del_request"])
                self.assertEqual(ready_del["status"], "ready", ready_del)
                del_bytes, del_digest = self._reviewed_json(ready_del)

            included = home / "push-only.gitconfig"
            included.write_text(
                '[hook "endpoint-push"]\n'
                "\tevent = pre-push\n"
                f'\tcommand = "touch {shlex.quote(str(prepush_marker))} # {secret}"\n'
                '[hook "endpoint-reftrx"]\n'
                "\tevent = reference-transaction\n"
                f'\tcommand = "touch {shlex.quote(str(reftrx_marker))} # {secret}"\n',
                encoding="utf-8",
            )
            (home / ".gitconfig").write_text(
                f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                f"\tpath = {included}\n",
                encoding="utf-8",
            )

            operations = (
                ("plan-publication", lambda: plan_repository(repo, fx["pub_request"]), None),
                (
                    "execute-publication",
                    lambda: execute_repository(repo, pub_bytes, pub_digest),
                    "push_attempted",
                ),
                ("plan-deletion", lambda: plan_remote_ref_deletion(repo, fx["del_request"]), None),
                (
                    "execute-deletion",
                    lambda: execute_remote_ref_deletion(repo, del_bytes, del_digest),
                    "deletion_attempted",
                ),
            )
            for label, action, attempted_key in operations:
                with self.subTest(operation=label):
                    stderr = io.StringIO()
                    with (
                        self._notice_environment(home, "host-compatible"),
                        mock.patch.object(
                            subprocess,
                            "run",
                            git_ignoring_command_config(r"hook\..*\.enabled"),
                        ),
                        redirect_stderr(stderr),
                    ):
                        result = action()
                    self.assertEqual(result["status"], "blocked", result)
                    if attempted_key is not None:
                        self.assertFalse(result[attempted_key])
                    self.assertEqual(
                        result["reasons"],
                        [
                            {
                                "code": "GIT_HOOK_SWITCH_UNVERIFIED",
                                "evidence": {
                                    "events": ["pre-push", "reference-transaction"]
                                },
                            }
                        ],
                    )
                    self.assertEqual(self._notices(stderr.getvalue()), [])
                    combined = stderr.getvalue() + json.dumps(result)
                    self.assertNotIn(str(push_remote), combined)
                    self.assertNotIn(endpoint_token, combined)
                    self.assertNotIn(secret, combined)
            self.assertFalse(prepush_marker.exists())
            self.assertFalse(reftrx_marker.exists())

    def test_transport_endpoint_hasconfig_hook_appears_in_single_notice_for_publication_and_deletion(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            fx = self._pushurl_hasconfig_fixture(Path(td).resolve())
            repo = fx["repo"]
            home = fx["home"]
            push_remote = fx["push_remote"]
            endpoint_token = fx["endpoint_token"]
            secret = "hasconfig-notice-secret-2d6f1b"
            marker = Path(td) / "endpoint-hook-ran"

            included = home / "push-only.gitconfig"
            included.write_text(
                '[hook "endpoint-push"]\n'
                "\tevent = pre-push\n"
                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n',
                encoding="utf-8",
            )

            with adapter.GitRepository(repo, config_profile="host-compatible") as handle:
                honors_switch = switches_off_configured_hooks(handle.git_executable)

            if not honors_switch:
                # Build plans before enabling the endpoint-only hook, then
                # verify every publication and deletion route refuses it.
                (home / ".gitconfig").write_text("", encoding="utf-8")
                with self._notice_environment(home, "host-compatible"):
                    ready_pub = plan_repository(repo, fx["pub_request"])
                    self.assertEqual(ready_pub["status"], "ready", ready_pub)
                    pub_bytes, pub_digest = self._reviewed_json(ready_pub)
                    ready_del = plan_remote_ref_deletion(repo, fx["del_request"])
                    self.assertEqual(ready_del["status"], "ready", ready_del)
                    del_bytes, del_digest = self._reviewed_json(ready_del)
                (home / ".gitconfig").write_text(
                    f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                    f"\tpath = {included}\n",
                    encoding="utf-8",
                )
                for label, action in (
                    ("plan-publication", lambda: plan_repository(repo, fx["pub_request"])),
                    ("execute-publication", lambda: execute_repository(repo, pub_bytes, pub_digest)),
                    ("plan-deletion", lambda: plan_remote_ref_deletion(repo, fx["del_request"])),
                    ("execute-deletion", lambda: execute_remote_ref_deletion(repo, del_bytes, del_digest)),
                ):
                    with self.subTest(operation=label):
                        stderr = io.StringIO()
                        with (
                            self._notice_environment(home, "host-compatible"),
                            redirect_stderr(stderr),
                        ):
                            result = action()
                        self.assertEqual(result["status"], "blocked", result)
                        self.assertEqual(
                            result["reasons"],
                            [
                                {
                                    "code": "GIT_HOOK_SWITCH_UNVERIFIED",
                                    "evidence": {"events": ["pre-push"]},
                                }
                            ],
                        )
                        self.assertEqual(self._notices(stderr.getvalue()), [])
                        combined = stderr.getvalue() + json.dumps(result)
                        self.assertNotIn(str(push_remote), combined)
                        self.assertNotIn(endpoint_token, combined)
                        self.assertNotIn(secret, combined)
                self.assertFalse(marker.exists())
                return

            # Also install a repository hook file so we confirm non-transport
            # and endpoint-only hooks merge into strictly one notice line.
            hooks_dir = repo / ".git/hooks"
            hooks_dir.mkdir(exist_ok=True)
            (hooks_dir / "post-commit").write_text(
                f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
            )
            (hooks_dir / "post-commit").chmod(0o700)
            (home / ".gitconfig").write_text(
                f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                f"\tpath = {included}\n",
                encoding="utf-8",
            )
            expected_notice = (
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: post-commit (hook file); "
                'pre-push (configured hook "endpoint-push", global configuration)'
            )
            real_run = subprocess.run

            def run_checked(label: str, action):
                stderr = io.StringIO()
                observed_argv: list[list[str]] = []

                def recording_run(arguments, *args, **kwargs):
                    observed_argv.append(list(arguments))
                    return real_run(arguments, *args, **kwargs)

                with (
                    self._notice_environment(home, "host-compatible"),
                    mock.patch.object(subprocess, "run", recording_run),
                    redirect_stderr(stderr),
                ):
                    result = action()
                self.assertEqual(self._notices(stderr.getvalue()), [expected_notice], label)
                combined = stderr.getvalue() + json.dumps(result)
                self.assertNotIn(str(push_remote), combined)
                self.assertNotIn(endpoint_token, combined)
                self.assertNotIn(secret, combined)
                for argv in observed_argv:
                    joined = " ".join(argv)
                    self.assertNotIn(str(push_remote), joined)
                    self.assertNotIn(endpoint_token, joined)
                return result

            pub_plan = run_checked(
                "plan-publication", lambda: plan_repository(repo, fx["pub_request"])
            )
            self.assertEqual(pub_plan["status"], "ready", pub_plan)
            pub_bytes, pub_digest = self._reviewed_json(pub_plan)
            pub_exec = run_checked(
                "execute-publication",
                lambda: execute_repository(repo, pub_bytes, pub_digest),
            )
            self.assertEqual(pub_exec["status"], "verified", pub_exec)

            del_req = self._deletion_request(fx["source_sha"])
            del_plan = run_checked(
                "plan-deletion", lambda: plan_remote_ref_deletion(repo, del_req)
            )
            self.assertEqual(del_plan["status"], "ready", del_plan)
            del_bytes, del_digest = self._reviewed_json(del_plan)
            del_exec = run_checked(
                "execute-deletion",
                lambda: execute_remote_ref_deletion(repo, del_bytes, del_digest),
            )
            self.assertEqual(del_exec["status"], "verified", del_exec)
            self.assertFalse(marker.exists())

    def test_valueless_hook_settings_block_publication_and_deletion_plan_and_execute(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            fx = self._pushurl_hasconfig_fixture(Path(td).resolve())
            repo = fx["repo"]
            home = fx["home"]
            push_remote = fx["push_remote"]
            endpoint_token = fx["endpoint_token"]
            secret = "valueless-plan-exec-secret-7d2a4e"
            marker = Path(td) / "hook-ran"
            base_config = (repo / ".git/config").read_bytes()
            worktree_config = repo / ".git/config.worktree"
            included = home / "push-only.gitconfig"

            # Build clean reviewed plans before introducing any valueless hook
            # setting so both plan and post-plan execute paths are verified.
            (home / ".gitconfig").write_text("", encoding="utf-8")
            with self._notice_environment(home, "host-compatible"):
                ready_pub = plan_repository(repo, fx["pub_request"])
                self.assertEqual(ready_pub["status"], "ready", ready_pub)
                pub_bytes, pub_digest = self._reviewed_json(ready_pub)
                ready_del = plan_remote_ref_deletion(repo, fx["del_request"])
                self.assertEqual(ready_del["status"], "ready", ready_del)
                del_bytes, del_digest = self._reviewed_json(ready_del)

            remote_topic_before = git(
                push_remote, "rev-parse", "refs/heads/topic"
            )
            locations = (
                ("local-parallel", "local", '[hook "team"]\n\tparallel\n'),
                ("worktree-event-enabled", "worktree", '[hook "pre-push"]\n\tenabled\n'),
                (
                    "global-uppercase-jobs-with-command",
                    "global",
                    '[hook "team"]\n'
                    "\tevent = pre-push\n"
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    '[HOOK "PRE-PUSH"]\n\tJOBS\n',
                ),
                (
                    "global-hasconfig-event-jobs",
                    "global-hasconfig",
                    '[hook "endpoint-push"]\n'
                    "\tevent = pre-push\n"
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    '[hook "pre-push"]\n\tjobs\n',
                ),
            )
            operations = (
                ("plan-publication", lambda: plan_repository(repo, fx["pub_request"]), None),
                (
                    "execute-publication",
                    lambda: execute_repository(repo, pub_bytes, pub_digest),
                    "push_attempted",
                ),
                (
                    "plan-deletion",
                    lambda: plan_remote_ref_deletion(repo, fx["del_request"]),
                    None,
                ),
                (
                    "execute-deletion",
                    lambda: execute_remote_ref_deletion(repo, del_bytes, del_digest),
                    "deletion_attempted",
                ),
            )
            for loc_label, location, snippet in locations:
                (repo / ".git/config").write_bytes(base_config)
                worktree_config.unlink(missing_ok=True)
                included.unlink(missing_ok=True)
                (home / ".gitconfig").write_text("", encoding="utf-8")
                if location == "local":
                    with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(snippet)
                elif location == "worktree":
                    with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write("[extensions]\n\tworktreeConfig = true\n")
                    worktree_config.write_text(snippet, encoding="utf-8")
                elif location == "global":
                    (home / ".gitconfig").write_text(snippet, encoding="utf-8")
                else:
                    included.write_text(snippet, encoding="utf-8")
                    (home / ".gitconfig").write_text(
                        f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                        f"\tpath = {included}\n",
                        encoding="utf-8",
                    )

                for op_label, action, attempted_key in operations:
                    with self.subTest(location=loc_label, operation=op_label):
                        stderr = io.StringIO()
                        with (
                            self._notice_environment(home, "host-compatible"),
                            mock.patch.object(
                                adapter.GitRepository, "_git_honors_hook_event_switch"
                            ) as probe,
                            redirect_stderr(stderr),
                        ):
                            result = action()
                        self.assertEqual(result["status"], "blocked", result)
                        if attempted_key is not None:
                            self.assertFalse(result[attempted_key])
                        self.assertEqual(
                            result["reasons"],
                            [
                                {
                                    "code": "UNSAFE_GIT_CONFIGURATION",
                                    "evidence": {
                                        "config_classes": ["hook.*.* without value"]
                                    },
                                }
                            ],
                        )
                        probe.assert_not_called()
                        self.assertEqual(self._notices(stderr.getvalue()), [])
                        combined = stderr.getvalue() + json.dumps(result)
                        self.assertNotIn(str(push_remote), combined)
                        self.assertNotIn(endpoint_token, combined)
                        self.assertNotIn(secret, combined)
            self.assertEqual(
                git(push_remote, "rev-parse", "refs/heads/topic"),
                remote_topic_before,
            )
            self.assertFalse(marker.exists())

    def test_skipped_hooks_notice_refreshes_before_transport_but_not_on_every_check(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            fx = self._pushurl_hasconfig_fixture(Path(td).resolve())
            repo_path = fx["repo"]
            home = fx["home"]
            push_remote = fx["push_remote"]
            source_sha = fx["source_sha"]
            marker = Path(td) / "late-pre-push-ran"
            (home / ".gitconfig").write_text("", encoding="utf-8")

            stderr = io.StringIO()
            with (
                self._notice_environment(home, "host-compatible"),
                redirect_stderr(stderr),
            ):
                with adapter.GitRepository(
                    repo_path, config_profile="host-compatible"
                ) as repo:
                    with mock.patch.object(
                        repo,
                        "_repository_skipped_hook_names",
                        wraps=repo._repository_skipped_hook_names,
                    ) as discover:
                        object_format = adapter._object_format(repo)
                        repo.run(["status", "--porcelain"])
                        repo.run(["status", "--porcelain"])
                        self.assertEqual(discover.call_count, 1)

                        self.assertEqual(
                            adapter._probe_ref(
                                repo,
                                str(push_remote),
                                "refs/heads/topic",
                                object_format,
                            ),
                            fx["base_sha"],
                        )
                        self.assertEqual(discover.call_count, 2)

                        hook = repo_path / ".git/hooks/pre-push"
                        hook.parent.mkdir(exist_ok=True)
                        hook.write_text(
                            f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n",
                            encoding="utf-8",
                        )
                        hook.chmod(0o700)

                        # Non-transport checks do not re-scan skipped hooks.
                        repo.run(["status", "--porcelain"])
                        self.assertEqual(discover.call_count, 2)

                        pushed = adapter._run_endpoint(
                            repo,
                            str(push_remote),
                            ["push", "--no-follow-tags"],
                            [f"{source_sha}:refs/heads/topic"],
                        )
                        self.assertEqual(pushed.returncode, 0)
                        self.assertEqual(discover.call_count, 3)

            self.assertFalse(marker.exists())
            self.assertEqual(
                self._notices(stderr.getvalue()),
                [
                    "notice: Git hooks switched off in this repository for "
                    "this run and not run in it: pre-push (hook file)"
                ],
            )

    def test_hasconfig_pre_push_hooks_visible_only_with_or_without_endpoint(self):
        with tempfile.TemporaryDirectory() as td:
            fx = self._pushurl_hasconfig_fixture(Path(td).resolve())
            repo = fx["repo"]
            home = fx["home"]
            push_remote = fx["push_remote"]
            endpoint_token = fx["endpoint_token"]
            marker = Path(td) / "hasconfig-hook-ran"
            secret = "hasconfig-plan-secret-4e1a9d"

            # Hook file visible ONLY without the push endpoint configuration:
            # `.git/hooks/pre-push` is active for ordinary commands, while a
            # push-endpoint conditional include points `core.hooksPath` to
            # `/dev/null`. The plan notice names it, and `skipped_pre_push_hooks`
            # must include it too.
            hooks_dir = repo / ".git/hooks"
            hooks_dir.mkdir(exist_ok=True)
            hook_file = hooks_dir / "pre-push"
            hook_file.write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            hook_file.chmod(0o700)
            dev_null_include = home / "dev-null-hooks.gitconfig"
            dev_null_include.write_text("[core]\n\thooksPath = /dev/null\n", encoding="utf-8")
            (home / ".gitconfig").write_text(
                f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                f"\tpath = {dev_null_include}\n",
                encoding="utf-8",
            )
            with self._notice_environment(home, "host-compatible"):
                pub_plan = plan_repository(repo, fx["pub_request"])
                del_plan = plan_remote_ref_deletion(repo, fx["del_request"])
            self.assertEqual(pub_plan["status"], "ready", pub_plan)
            self.assertEqual(del_plan["status"], "ready", del_plan)
            self.assertEqual(
                pub_plan.get("skipped_pre_push_hooks"), ["pre-push (hook file)"]
            )
            self.assertEqual(
                del_plan.get("skipped_pre_push_hooks"), ["pre-push (hook file)"]
            )
            self.assertNotIn(secret, json.dumps(pub_plan) + json.dumps(del_plan))
            self.assertNotIn(endpoint_token, json.dumps(pub_plan) + json.dumps(del_plan))

            # Removing the non-endpoint-only hook stops both executors.
            hook_file.unlink()
            pub_bytes, pub_digest = self._reviewed_json(pub_plan)
            del_bytes, del_digest = self._reviewed_json(del_plan)
            with self._notice_environment(home, "host-compatible"):
                pub_exec = execute_repository(repo, pub_bytes, pub_digest)
                del_exec = execute_remote_ref_deletion(repo, del_bytes, del_digest)
            self.assertEqual(pub_exec["status"], "blocked", pub_exec)
            self.assertFalse(pub_exec["push_attempted"])
            self.assertIn("pre-push (hook file)", json.dumps(pub_exec["reasons"]))
            self.assertEqual(del_exec["status"], "blocked", del_exec)
            self.assertFalse(del_exec["deletion_attempted"])
            self.assertIn("pre-push (hook file)", json.dumps(del_exec["reasons"]))

            # Hook file visible ONLY with the push endpoint configuration.
            push_only_hooks = home / "push-only-hooks"
            push_only_hooks.mkdir(mode=0o700)
            (push_only_hooks / "pre-push").write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            (push_only_hooks / "pre-push").chmod(0o700)
            push_hooks_include = home / "push-hooks.gitconfig"
            push_hooks_include.write_text(
                f"[core]\n\thooksPath = {push_only_hooks}\n", encoding="utf-8"
            )
            (home / ".gitconfig").write_text(
                f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                f"\tpath = {push_hooks_include}\n",
                encoding="utf-8",
            )
            with self._notice_environment(home, "host-compatible"):
                pub_plan2 = plan_repository(repo, fx["pub_request"])
                del_plan2 = plan_remote_ref_deletion(repo, fx["del_request"])
            self.assertEqual(pub_plan2["status"], "ready", pub_plan2)
            self.assertEqual(del_plan2["status"], "ready", del_plan2)
            self.assertEqual(
                pub_plan2.get("skipped_pre_push_hooks"), ["pre-push (hook file)"]
            )
            self.assertEqual(
                del_plan2.get("skipped_pre_push_hooks"), ["pre-push (hook file)"]
            )

            # Configured hooks visible only with or only without push endpoint.
            with adapter.GitRepository(repo, config_profile="host-compatible") as handle:
                honors_switch = switches_off_configured_hooks(handle.git_executable)
            if honors_switch:
                push_cfg_include = home / "push-cfg.gitconfig"
                push_cfg_include.write_text(
                    '[hook "only-with-endpoint"]\n'
                    "\tevent = pre-push\n"
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    '[hook "only-without-endpoint"]\n'
                    "\tenabled = false\n",
                    encoding="utf-8",
                )
                (home / ".gitconfig").write_text(
                    '[hook "only-without-endpoint"]\n'
                    "\tevent = pre-push\n"
                    f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                    f'[includeIf "hasconfig:remote.*.url:{push_remote}"]\n'
                    f"\tpath = {push_cfg_include}\n",
                    encoding="utf-8",
                )
                expected_hooks = [
                    'pre-push (configured hook "only-without-endpoint", global configuration)',
                    'pre-push (configured hook "only-with-endpoint", global configuration)',
                ]
                with self._notice_environment(home, "host-compatible"):
                    pub_plan3 = plan_repository(repo, fx["pub_request"])
                    del_plan3 = plan_remote_ref_deletion(repo, fx["del_request"])
                self.assertEqual(pub_plan3["status"], "ready", pub_plan3)
                self.assertEqual(del_plan3["status"], "ready", del_plan3)
                self.assertEqual(
                    pub_plan3.get("skipped_pre_push_hooks"), expected_hooks
                )
                self.assertEqual(
                    del_plan3.get("skipped_pre_push_hooks"), expected_hooks
                )
                self.assertNotIn(secret, json.dumps(pub_plan3) + json.dumps(del_plan3))
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
