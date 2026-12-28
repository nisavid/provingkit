from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, nullcontext, redirect_stderr, redirect_stdout
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPOSITORY = Path(__file__).resolve().parents[4]
SCRIPT = REPOSITORY / "plugins/mergecraft/skills/graphite/scripts/submit_draft_stack.py"
spec = importlib.util.spec_from_file_location("submit_draft_stack", SCRIPT)
assert spec and spec.loader
GRAPHITE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(GRAPHITE)


@lru_cache(maxsize=None)
def host_git_switches_off_configured_hooks() -> bool:
    """Try the installed Git, apart from the tool's own check.

    True when Git runs a hook that its configuration defines, and does not run
    it once the hook's event is switched off. An older Git does not run such a
    hook at all. The tool refuses the hook on that Git, so a test that defines
    one expects the refusal there.
    """
    with tempfile.TemporaryDirectory() as scratch:
        environment = {
            "HOME": scratch,
            "XDG_CONFIG_HOME": str(Path(scratch) / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
            "LC_ALL": "C",
            "PATH": "/usr/bin:/bin",
        }
        marker = Path(scratch) / "hook-ran"

        def hook_runs(event: str, *options: str) -> bool:
            marker.unlink(missing_ok=True)
            subprocess.run(
                ["/usr/bin/git", "-C", scratch, *options, "hook", "run", event],
                check=False,
                capture_output=True,
                env=environment,
            )
            return marker.exists()

        subprocess.run(
            ["/usr/bin/git", "init", "-q", scratch],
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


class InspectionReached(Exception):
    def __init__(self, member):
        self.member = member


def inspect_publication_evidence(command):
    """Observe the real auditor parser; replace only live operation handlers."""
    auditor_spec = importlib.util.spec_from_file_location(
        "graphite_inspection_auditor", GRAPHITE.AUDIT
    )
    assert auditor_spec and auditor_spec.loader
    auditor = importlib.util.module_from_spec(auditor_spec)
    auditor_spec.loader.exec_module(auditor)
    errors = io.StringIO()

    def reached(*, expected, **kwargs):
        raise InspectionReached(expected)

    with (
        mock.patch.object(sys, "argv", command[1:]),
        mock.patch.object(auditor, "audit", side_effect=reached),
        mock.patch.object(
            auditor, "reconcile",
            side_effect=AssertionError("inspection entered reconciliation"),
        ),
        redirect_stdout(io.StringIO()),
        redirect_stderr(errors),
    ):
        try:
            auditor.main()
        except InspectionReached as observed:
            return observed.member, None, errors.getvalue()
        except SystemExit as rejected:
            return None, rejected.code, errors.getvalue()
    raise AssertionError("inspection returned without reaching the audit handler")


def observe_publication(command):
    """Execute the real publisher parser, replacing only its live actuators."""
    spec = importlib.util.spec_from_file_location("graphite_publisher_consumer", GRAPHITE.UPDATE)
    assert spec and spec.loader
    publisher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publisher)
    observed = []

    def reached(operation, **arguments):
        observed.append((operation, arguments))
        raise InspectionReached(arguments["expected"])

    with (
        mock.patch.object(sys, "argv", command[1:]),
        mock.patch.object(publisher, "update_text", side_effect=lambda **args: reached("text", **args)),
        mock.patch.object(publisher, "mark_ready", side_effect=lambda **args: reached("ready", **args)),
        redirect_stdout(io.StringIO()),
    ):
        try:
            publisher.main()
        except InspectionReached:
            # The inert handler captured its arguments; inspect them below.
            pass
    if len(observed) != 1:
        raise AssertionError("publisher did not enter exactly one inert operation")
    return observed[0]


class OrdinaryHostRuntimeTests(unittest.TestCase):
    """Real command boundary; metadata fixtures do not attest host integrity."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(dir=REPOSITORY.parent)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "candidate"
        self.root.mkdir()
        self.profile = mock.patch.dict(
            os.environ, {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "host-compatible"}
        )
        self.profile.start()
        self.addCleanup(self.profile.stop)

    @staticmethod
    def foreign_root(path, *args, **kwargs):
        metadata = OrdinaryHostRuntimeTests.real_lstat(path, *args, **kwargs)
        if path == Path(path.anchor):
            values = {
                name: getattr(metadata, name)
                for name in dir(metadata) if name.startswith("st_")
            }
            values["st_uid"] = 123456
            return SimpleNamespace(**values)
        return metadata

    real_lstat = Path.lstat

    def test_ordinary_fixed_git_runs_with_foreign_displayed_host_ownership(self):
        with mock.patch.object(Path, "lstat", self.foreign_root):
            result = GRAPHITE._run_raw(["git", "--version"], cwd=self.root)
            with mock.patch.dict(
                os.environ, {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "hardened"}
            ):
                with self.assertRaises(GRAPHITE.GraphiteTransportError):
                    GRAPHITE._run_raw(["git", "--version"], cwd=self.root)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith("git version "))

    def test_unrelated_registered_runtime_sibling_preserves_both_profiles(self):
        gt = Path(self.temporary.name) / "gt"
        gt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gt.chmod(0o700)
        # Real selectors and full bindings surround an inert submit handler;
        # this does not execute Graphite or contact a forge.
        for profile in ("host-compatible", "hardened"):
            with self.subTest(profile=profile):
                calls = []
                real_lstat = Path.lstat

                def ownership_fixture(path, *args, **kwargs):
                    metadata = real_lstat(path, *args, **kwargs)
                    # This container displays its system paths as foreign
                    # owned. Supply only the hardened selector's owner fields;
                    # modes, ancestry, identities and all checks remain real.
                    if profile == "hardened" and path in {
                        Path("/"), Path("/usr"), Path("/usr/bin"), Path("/usr/bin/ssh")
                    }:
                        values = {name: getattr(metadata, name)
                                  for name in dir(metadata) if name.startswith("st_")}
                        values["st_uid"] = 0
                        return SimpleNamespace(**values)
                    return metadata

                def completed(command, **kwargs):
                    calls.append(command)
                    (gt.parent / f"unrelated-{profile}").mkdir()
                    return subprocess.CompletedProcess(command, 0, "submitted fixture", "")

                with (
                    mock.patch.dict(os.environ, {
                        GRAPHITE.GIT_CONFIG_PROFILE_ENV: profile,
                        GRAPHITE.TRUSTED_GRAPHITE_EXECUTABLE_ENV: str(gt),
                    }),
                    mock.patch.object(Path, "lstat", ownership_fixture),
                    mock.patch.object(GRAPHITE.subprocess, "run", side_effect=completed),
                ):
                    result = GRAPHITE._run_raw(["gt", "submit", "--stack", "--draft"], cwd=self.root)
                self.assertEqual(calls, [[str(gt), "submit", "--stack", "--draft"]])
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "submitted fixture")
                with self.assertRaises(AssertionError):
                    self.assertEqual(result.stdout, "wrong-result")

    def test_runtime_drift_is_rejected_before_command(self):
        with (
            mock.patch.object(
                GRAPHITE._host_trust, "recheck_host_executable",
                side_effect=GRAPHITE._host_trust.HostTrustError("changed"),
            ),
            mock.patch.object(GRAPHITE.subprocess, "run") as run,
            self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "changed"),
        ):
            GRAPHITE._run_raw(["git", "--version"], cwd=self.root)
        self.assertFalse(run.called)

    def test_ordinary_local_endpoint_keeps_intermediate_owner_and_mode_checks(self):
        remote = Path(self.temporary.name) / "remote.git"
        remote.mkdir(mode=0o700)
        real_lstat = Path.lstat
        for rejected, change in (
            (remote.parent, {"st_uid": 123456}),
            (Path("/"), {"st_mode": 0o40777}),
        ):
            with self.subTest(rejected=rejected):
                def changed(path, *args, **kwargs):
                    metadata = real_lstat(path, *args, **kwargs)
                    if path == rejected:
                        values = {
                            name: getattr(metadata, name)
                            for name in dir(metadata) if name.startswith("st_")
                        }
                        values.update(change)
                        return SimpleNamespace(**values)
                    return metadata

                with (
                    mock.patch.object(Path, "lstat", changed),
                    self.assertRaisesRegex(
                        GRAPHITE.GraphiteTransportError, "owner-secure"
                    ),
                ):
                    GRAPHITE._validate_local_remote(remote)

    def test_candidate_symlink_cannot_register_an_external_gt(self):
        gt = Path(self.temporary.name) / "gt"
        gt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gt.chmod(0o700)
        candidate = self.root / "gt"
        candidate.symlink_to(gt)
        with (
            mock.patch.object(Path, "lstat", self.foreign_root),
            mock.patch.dict(
                os.environ, {GRAPHITE.TRUSTED_GRAPHITE_EXECUTABLE_ENV: str(candidate)}
            ),
            self.assertRaises(GRAPHITE.GraphiteTransportError),
        ):
            GRAPHITE._trusted_graphite_executable(self.root)

    def test_changed_fixed_git_or_ssh_is_rejected_after_command(self):
        for changed in (Path("/usr/bin/git"), Path("/usr/bin/ssh")):
            with self.subTest(changed=changed):
                state = {"changed": False}
                real_lstat = Path.lstat

                def observed(path, *args, **kwargs):
                    metadata = real_lstat(path, *args, **kwargs)
                    if path == changed and state["changed"]:
                        values = {
                            name: getattr(metadata, name)
                            for name in dir(metadata) if name.startswith("st_")
                        }
                        values["st_mtime_ns"] += 1
                        return SimpleNamespace(**values)
                    return metadata

                def completed(*args, **kwargs):
                    state["changed"] = True
                    return subprocess.CompletedProcess(args[0], 0, "", "")

                with (
                    mock.patch.object(Path, "lstat", observed),
                    mock.patch.object(
                        GRAPHITE.subprocess, "run", side_effect=completed
                    ),
                    self.assertRaisesRegex(
                        GRAPHITE.GraphiteTransportError, "changed"
                    ),
                ):
                    GRAPHITE._run_raw(["git", "--version"], cwd=self.root)

    def test_candidate_controlled_ssh_is_rejected_before_command(self):
        ssh = self.root / "ssh"
        ssh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        ssh.chmod(0o700)
        with (
            mock.patch.dict(GRAPHITE.TRUSTED_SYSTEM_EXECUTABLES, {"ssh": ssh}),
            mock.patch.object(GRAPHITE.subprocess, "run") as run,
            self.assertRaises(GRAPHITE.GraphiteTransportError),
        ):
            GRAPHITE._run_raw(["git", "--version"], cwd=self.root)
        self.assertFalse(run.called)

    def test_changed_registered_gt_is_rejected_after_command(self):
        gt = Path(self.temporary.name) / "gt"
        gt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gt.chmod(0o700)

        def completed(*args, **kwargs):
            gt.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            return subprocess.CompletedProcess(args[0], 0, "", "")

        with (
            mock.patch.object(Path, "lstat", self.foreign_root),
            mock.patch.dict(
                os.environ, {GRAPHITE.TRUSTED_GRAPHITE_EXECUTABLE_ENV: str(gt)}
            ),
            mock.patch.object(GRAPHITE.subprocess, "run", side_effect=completed),
            self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "changed"),
        ):
            GRAPHITE._run_raw(["gt", "--version"], cwd=self.root)

    def test_local_remote_exempts_only_root_ownership_in_ordinary_profile(self):
        remote = Path(self.temporary.name) / "remote.git"
        remote.mkdir(mode=0o700)
        with mock.patch.object(Path, "lstat", self.foreign_root):
            GRAPHITE._validate_local_remote(remote)
            with mock.patch.dict(
                os.environ, {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "hardened"}
            ):
                with self.assertRaisesRegex(
                    GRAPHITE.GraphiteTransportError, "owner-secure"
                ):
                    GRAPHITE._validate_local_remote(remote)

    def test_registered_gt_exempts_only_root_ownership_in_ordinary_profile(self):
        gt = Path(self.temporary.name) / "gt"
        gt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gt.chmod(0o700)
        with (
            mock.patch.object(Path, "lstat", self.foreign_root),
            mock.patch.dict(
                os.environ, {GRAPHITE.TRUSTED_GRAPHITE_EXECUTABLE_ENV: str(gt)}
            ),
        ):
            self.assertEqual(
                GRAPHITE._trusted_graphite_executable(self.root), str(gt)
            )
            with mock.patch.dict(
                os.environ, {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "hardened"}
            ):
                with self.assertRaises(GRAPHITE.GraphiteTransportError):
                    GRAPHITE._trusted_graphite_executable(self.root)


class GraphiteTransportTests(unittest.TestCase):
    repository = "acme/app"
    base_oid = "a" * 40
    head_oid = "b" * 40

    def setUp(self) -> None:
        profile = mock.patch.dict(
            os.environ, {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "hardened"}
        )
        profile.start()
        self.addCleanup(profile.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "repo"
        self.root.mkdir()
        self.template = Path(self.temporary.name) / "body.md"
        self.template.write_text(
            "PR __PUBLISHING_REVIEWABLE_PRS_PR_NUMBER__\n", encoding="utf-8"
        )
        self.review_input = Path(self.temporary.name) / "review-input.json"
        self.review_input.write_text("{}\n", encoding="utf-8")
        self.entry = {
            "base": "main",
            "base_oid": self.base_oid,
            "head": "acme:feature",
            "head_oid": self.head_oid,
            "head_owner": "acme",
            "head_repository": self.repository,
            "title": "feat: feature",
            "body_source": {"mode": "template", "path": str(self.template)},
            "review_input": str(self.review_input),
            "review_mode": "not-required",
            "review_bundle": None,
            "selected_specialists": [],
        }
        self.candidate = {
            **self.entry,
            "local_branch": "feature",
            "body_source_sha256": GRAPHITE._sha_text(self.template.read_text()),
            "review_input_raw_sha256": GRAPHITE._sha_bytes(
                self.review_input.read_bytes()
            ),
            "review_input_sha256": "c" * 64,
            "review_input_pr": GRAPHITE.PR_NUMBER_TOKEN,
        }
        candidate_builder = mock.patch.object(
            GRAPHITE,
            "build_publication_candidate",
            return_value=mock.Mock(content_sha256="f" * 64),
        )
        candidate_builder.start()
        self.addCleanup(candidate_builder.stop)
        review_loader = mock.patch.object(
            GRAPHITE, "load_review_input",
            return_value=mock.Mock(content_sha256="c" * 64),
        )
        review_loader.start()
        self.addCleanup(review_loader.stop)



    def repair(self, handoff, output):
        """Supply the independently retained authorization for a test fixture."""
        unsigned = {key: value for key, value in handoff.items() if key != "content_sha256"}
        digest = GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned))
        handoff = {**unsigned, "content_sha256": digest}
        return GRAPHITE.repair(handoff, output, expected_handoff_sha256=digest)

    def test_transported_member_publication_evidence_can_be_inspected(self) -> None:
        member = self.required_item()
        observed, parser_exit, errors = inspect_publication_evidence(
            member["final_audit_command"]
        )
        expected = GRAPHITE.ExpectedIdentity(
            repository="acme/app",
            pr_number=42,
            base="main",
            base_oid="a" * 40,
            head="acme:feature",
            head_oid="b" * 40,
            head_owner="acme",
            head_repository="acme/app",
        )
        self.assertEqual(
            observed, expected,
            f"inspection did not reach the member: parser exit {parser_exit}; {errors}",
        )


    def test_inspection_rejects_unsupported_options_before_reaching_member(self) -> None:
        member = self.required_item()
        observed, parser_exit, errors = inspect_publication_evidence(
            [*member["final_audit_command"], "--unexpected-inspection-option"]
        )
        self.assertIsNone(observed)
        self.assertEqual(parser_exit, 2)
        self.assertIn("unrecognized arguments", errors)

    def test_inspection_requires_the_complete_member_identity(self) -> None:
        command = list(self.required_item()["final_audit_command"])
        position = command.index("--head-owner")
        del command[position : position + 2]
        observed, parser_exit, errors = inspect_publication_evidence(command)
        self.assertIsNone(observed)
        self.assertEqual(parser_exit, 2)
        self.assertIn("--head-owner", errors)

    def test_inspection_driver_detects_a_wrong_member_expectation(self) -> None:
        command = self.required_item()["final_audit_command"]
        observed, parser_exit, errors = inspect_publication_evidence(command)
        self.assertIsNone(parser_exit, errors)
        wrong_member = GRAPHITE.ExpectedIdentity(
            repository="acme/app",
            pr_number=43,
            base="main",
            base_oid="a" * 40,
            head="acme:feature",
            head_oid="b" * 40,
            head_owner="acme",
            head_repository="acme/app",
        )
        with self.assertRaises(AssertionError):
            self.assertEqual(observed, wrong_member)

    def test_executable_git_configuration_classes_are_closed(self) -> None:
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
        for event in GRAPHITE.DISABLED_HOOK_EVENTS:
            cases[f"hook.{event}.command"] = "hook.*.command"
            cases[f"hook.{event}.parallel"] = "hook.<event>.*"
            cases[f"HOOK.{event}.PARALLEL"] = "hook.<event>.*"
            cases[f"hook.{event.upper()}.parallel"] = "hook.<event>.*"
            cases[f"hook.{event}.event"] = "hook.<event>.*"
            cases[f"hook.{event}.timeout"] = "hook.<event>.*"
        for key, config_class in cases.items():
            with self.subTest(key=key):
                self.assertEqual(
                    GRAPHITE._unsafe_git_config_class(key),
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
        for event in GRAPHITE.DISABLED_HOOK_EVENTS:
            benign_keys.extend(
                (f"hook.{event}.enabled", f"hook.{event}.jobs", f"hook.{event}")
            )
        for benign in benign_keys:
            with self.subTest(benign=benign):
                self.assertIsNone(GRAPHITE._unsafe_git_config_class(benign))

    def test_closed_environment_disables_implicit_signing(self) -> None:
        environment = GRAPHITE._environment()
        closed = {
            environment[f"GIT_CONFIG_KEY_{index}"]: environment[
                f"GIT_CONFIG_VALUE_{index}"
            ]
            for index in range(int(environment["GIT_CONFIG_COUNT"]))
        }
        self.assertEqual(closed["push.gpgSign"], "false")
        self.assertEqual(closed["commit.gpgSign"], "false")
        self.assertEqual(closed["tag.gpgSign"], "false")
        for event in GRAPHITE.DISABLED_HOOK_EVENTS:
            self.assertEqual(closed.get(f"hook.{event}.enabled"), "false")

    def test_host_compatible_environment_keeps_host_configuration_but_disables_hooks(
        self,
    ) -> None:
        with mock.patch.dict(
            os.environ,
            {
                GRAPHITE.GIT_CONFIG_PROFILE_ENV: "host-compatible",
                "PATH": "/custom/bin",
            },
        ):
            environment = GRAPHITE._environment()
        self.assertEqual(environment["PATH"], "/custom/bin")
        self.assertNotIn("GIT_CONFIG_GLOBAL", environment)
        self.assertNotIn("GIT_CONFIG_SYSTEM", environment)
        self.assertNotIn("GIT_PROTOCOL_FROM_USER", environment)
        closed = {
            environment[f"GIT_CONFIG_KEY_{index}"]: environment[
                f"GIT_CONFIG_VALUE_{index}"
            ]
            for index in range(int(environment["GIT_CONFIG_COUNT"]))
        }
        for event in GRAPHITE.DISABLED_HOOK_EVENTS:
            self.assertEqual(closed.get(f"hook.{event}.enabled"), "false")
        # A hook file stays out through the empty hooks directory, without
        # relying on the per-event switch.
        self.assertEqual(closed["core.hooksPath"], str(GRAPHITE._empty_hooks_path()))
        self.assertEqual(list(GRAPHITE._empty_hooks_path().iterdir()), [])
        self.assertNotIn("credential.helper", closed)
        self.assertNotIn("protocol.allow", closed)

    def test_host_compatible_push_does_not_run_a_pre_push_hook_file(self) -> None:
        # The default profile keeps the host's Git configuration but, like the
        # hardened profile, runs no Git hook: neither a configured hook nor a
        # hook file such as `.git/hooks/pre-push`.
        with tempfile.TemporaryDirectory() as scratch:
            empty_home = Path(scratch) / "home"
            empty_home.mkdir(mode=0o700)
            plain_environment = self._isolated_git_env(empty_home)

            def plain_git(*arguments: str) -> None:
                subprocess.run(
                    ["/usr/bin/git", *arguments],
                    check=True,
                    capture_output=True,
                    env=plain_environment,
                )

            repo = Path(scratch) / "repo"
            repo.mkdir(mode=0o700)
            remote = Path(scratch) / "remote.git"
            plain_git("init", "-q", "-b", "main", str(repo))
            plain_git("init", "-q", "--bare", str(remote))
            remote.chmod(0o700)
            (repo / "file.txt").write_text("text\n", encoding="utf-8")
            plain_git("-C", str(repo), "add", ".")
            plain_git(
                "-C",
                str(repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-q",
                "-m",
                "fixture",
            )
            marker = Path(scratch) / "pre-push-ran"
            hook = repo / ".git/hooks/pre-push"
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(
                f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
            )
            hook.chmod(0o700)

            with self._user_environment(empty_home, "host-compatible"):
                GRAPHITE._run(
                    ["git", "push", str(remote), "HEAD:refs/heads/guarded"], cwd=repo
                )
            self.assertFalse(marker.exists())
            plain_git("--git-dir", str(remote), "rev-parse", "refs/heads/guarded")

            # Control: the same hook file runs when Git is called without the
            # tool's event switches.
            plain_git("-C", str(repo), "push", str(remote), "HEAD:refs/heads/control")
            self.assertTrue(marker.exists())

    def _hook_notice_fixture(self, scratch: str) -> tuple[Path, Path, Path, str]:
        """A repository with hook files, and a user configuration with a hook."""
        base = Path(scratch).resolve()
        setup_home = base / "setup-home"
        setup_home.mkdir(mode=0o700, exist_ok=True)
        plain_environment = self._isolated_git_env(setup_home)
        repo = base / "repo"
        repo.mkdir(mode=0o700)
        subprocess.run(
            ["/usr/bin/git", "init", "-q", "-b", "main", str(repo)],
            check=True,
            capture_output=True,
            env=plain_environment,
        )
        marker = base / "hook-ran"
        secret = "hook-text-2f9a6c"
        text = f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n"
        hooks = repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        for name, mode in (
            ("pre-push", 0o700),
            ("post-checkout", 0o700),
            # Git does not run a hook file that is not executable or a sample.
            ("post-commit", 0o600),
            ("pre-commit.sample", 0o700),
        ):
            (hooks / name).write_text(text, encoding="utf-8")
            (hooks / name).chmod(mode)
        home = base / "home"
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
        return repo, home, marker, secret

    def _user_environment(self, home: Path, profile: str):
        return mock.patch.dict(
            os.environ,
            {
                GRAPHITE.GIT_CONFIG_PROFILE_ENV: profile,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "xdg"),
            },
        )

    @staticmethod
    def _isolated_git_env(home: Path) -> dict[str, str]:
        return {
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
        }

    def _assert_configured_hook_is_refused(
        self, repo: Path, home: Path, marker: Path, event: str
    ) -> None:
        """Expect the refusal of a user-level hook that Git cannot switch off."""
        with self._user_environment(home, "host-compatible"):
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError,
                f"Git was not shown to keep configured hooks switched off: {event}",
            ):
                GRAPHITE._run(
                    ["git", "symbolic-ref", "HEAD", "refs/heads/probe"], cwd=repo
                )
            # A refused repository gets no notice.
            self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
        self.assertFalse(marker.exists())

    def _configured_hook_in_notice(
        self, repo: Path, home: Path, marker: Path
    ) -> list[str]:
        """What the notice says of the configured hook in the notice fixture.

        Where the installed Git cannot switch that hook off, this checks the
        refusal and takes the hook out of the user configuration. The test
        then goes on with the hook files alone.
        """
        if host_git_switches_off_configured_hooks():
            return ['pre-push (configured hook "large files", global configuration)']
        self._assert_configured_hook_is_refused(repo, home, marker, "pre-push")
        (home / ".gitconfig").write_text("", encoding="utf-8")
        return []

    def test_notice_names_skipped_hook_files_and_configured_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, secret = self._hook_notice_fixture(scratch)
            configured = self._configured_hook_in_notice(repo, home, marker)
            with self._user_environment(home, "host-compatible"):
                notice = GRAPHITE.skipped_hooks_notice(repo)
            self.assertEqual(
                notice,
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: "
                + "; ".join(
                    ["post-checkout (hook file)", *configured, "pre-push (hook file)"]
                ),
            )
            self.assertNotIn(secret, notice)
            self.assertFalse(marker.exists())

            # A hook file that cannot be read is still named: it is never opened.
            (repo / ".git/hooks/pre-push").chmod(0o100)
            with self._user_environment(home, "host-compatible"):
                self.assertEqual(GRAPHITE.skipped_hooks_notice(repo), notice)

    def test_notice_follows_a_user_level_hooks_directory(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, secret = self._hook_notice_fixture(scratch)
            configured = self._configured_hook_in_notice(repo, home, marker)
            shared = home / "shared-hooks"
            shared.mkdir(mode=0o700)
            (shared / "pre-rebase").write_text("#!/bin/sh\n", encoding="utf-8")
            (shared / "pre-rebase").chmod(0o700)
            with (home / ".gitconfig").open("a", encoding="utf-8") as handle:
                handle.write(f"[core]\n\thooksPath = {shared}\n")
            with self._user_environment(home, "host-compatible"):
                notice = GRAPHITE.skipped_hooks_notice(repo)
            # Git would use the configured directory, not the repository's own.
            self.assertEqual(
                notice,
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: "
                + "; ".join(["pre-rebase (hook file)", *configured]),
            )
            self.assertFalse(marker.exists())

    def test_hardened_notice_names_repository_hook_files_only(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, _secret = self._hook_notice_fixture(scratch)
            with self._user_environment(home, "hardened"):
                notice = GRAPHITE.skipped_hooks_notice(repo)
            # The hardened profile does not load user-level configuration, so
            # a hook defined only there is not seen and not listed.
            self.assertEqual(
                notice,
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: "
                "post-checkout (hook file); pre-push (hook file)",
            )
            self.assertFalse(marker.exists())

    def test_no_notice_without_hooks_or_for_a_refused_repository(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, _marker, _secret = self._hook_notice_fixture(scratch)
            for name in ("pre-push", "post-checkout"):
                (repo / ".git/hooks" / name).unlink()
            (home / ".gitconfig").unlink()
            with self._user_environment(home, "host-compatible"):
                self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                self.assertIsNone(GRAPHITE.skipped_hooks_notice(None))
                self.assertIsNone(GRAPHITE.skipped_hooks_notice(Path("relative")))
                # The tool refuses a repository that configures a filter; it
                # runs nothing there, so there is nothing to give notice of.
                with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                    handle.write('[filter "probe"]\n\tsmudge = cat\n')
                (repo / ".git/hooks/pre-push").write_text("#!/bin/sh\n")
                (repo / ".git/hooks/pre-push").chmod(0o700)
                self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))

    def test_notice_reports_when_hooks_cannot_be_listed(self) -> None:
        with (
            mock.patch.object(GRAPHITE, "_establish_inert_git_policy"),
            mock.patch.object(
                GRAPHITE,
                "_repository_skipped_hook_names",
                side_effect=GRAPHITE.GraphiteTransportError("unavailable"),
            ),
        ):
            notice = GRAPHITE.skipped_hooks_notice(self.root.resolve())
        self.assertEqual(
            notice,
            "notice: Git hooks are switched off in this repository for this "
            "run; the hooks that did not run in it could not be listed",
        )

    def test_skipped_hook_names_parse_git_booleans(self) -> None:
        base = [
            ("global", "hook.h.command", "cmd"),
            ("global", "hook.h.event", "pre-push"),
        ]
        named = ['pre-push (configured hook "h", global configuration)']
        for key in ("hook.h.enabled", "hook.pre-push.enabled"):
            with self.subTest(equivalence=key):
                self.assertEqual(
                    GRAPHITE._skipped_hook_names([*base, ("local", key, "00")], None),
                    GRAPHITE._skipped_hook_names(
                        [*base, ("local", key, "false")], None
                    ),
                )
                self.assertEqual(
                    GRAPHITE._skipped_hook_names([*base, ("local", key, "00")], None),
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
                        GRAPHITE._skipped_hook_names(
                            [*base, ("global", "hook.h.enabled", value)], None
                        ),
                        alone,
                    )
                    self.assertEqual(
                        GRAPHITE._skipped_hook_names(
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
                        GRAPHITE._skipped_hook_names(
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
                    GRAPHITE._skipped_hook_names(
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
                    GRAPHITE._skipped_hook_names(
                        [
                            *base,
                            ("local", "hook.pre-push.enabled", first),
                            ("local", "hook.pre-push.enabled", second),
                        ],
                        None,
                    ),
                    expected,
                )

    def test_skipped_hook_names_keep_hook_file_when_event_switched_off(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            hooks = Path(scratch) / "hooks"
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
                        GRAPHITE._skipped_hook_names(entries, hooks),
                        [
                            "post-merge (hook file)",
                            'pre-push (configured hook "active", global configuration)',
                            "pre-push (hook file)",
                        ],
                    )
                    self.assertEqual(
                        GRAPHITE._skipped_hook_names(entries, None),
                        ['pre-push (configured hook "active", global configuration)'],
                    )

    def test_notice_uses_git_booleans_and_keeps_switched_off_event_hook_file(
        self,
    ) -> None:
        self.addCleanup(GRAPHITE._HOOK_SWITCH_VERIFIED.clear)
        GRAPHITE._HOOK_SWITCH_VERIFIED.clear()
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, secret = self._hook_notice_fixture(scratch)
            configured = self._configured_hook_in_notice(repo, home, marker)
            (repo / ".git/hooks/post-merge").write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            (repo / ".git/hooks/post-merge").chmod(0o700)
            with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(
                    '[hook "post-checkout"]\n'
                    "\tenabled = false\n"
                    '[hook "post-merge"]\n'
                    "\tenabled = 00\n"
                )
            if configured:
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
                        '[hook "off-by-event-false"]\n'
                        f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                        "\tevent = post-checkout\n"
                        '[hook "off-by-event-00"]\n'
                        f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                        "\tevent = post-merge\n"
                    )
                expected_configured = [
                    *configured,
                    'pre-push (configured hook "on-then-ignored", global configuration)',
                ]
            else:
                expected_configured = []
            with self._user_environment(home, "host-compatible"):
                notice = GRAPHITE.skipped_hooks_notice(repo)
            self.assertEqual(
                notice,
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: "
                + "; ".join(
                    [
                        "post-checkout (hook file)",
                        "post-merge (hook file)",
                        *expected_configured,
                        "pre-push (hook file)",
                    ]
                ),
            )
            self.assertNotIn(secret, notice)
            self.assertFalse(marker.exists())

    def test_plan_that_fails_still_prints_the_notice(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, _secret = self._hook_notice_fixture(scratch)
            configured = self._configured_hook_in_notice(repo, home, marker)
            request = {
                "schema_version": GRAPHITE.SCHEMA_VERSION,
                "repository": "owner/repo",
                "repository_root": str(repo),
                "current_branch": "main",
                "stack": [],
            }
            stdout, stderr = io.StringIO(), io.StringIO()
            with (
                self._user_environment(home, "host-compatible"),
                mock.patch.object(
                    sys,
                    "argv",
                    ["submit_draft_stack", "plan", "--request", "r", "--output", "o"],
                ),
                mock.patch.object(GRAPHITE, "_strict_json", return_value=request),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                self.assertEqual(GRAPHITE.main(), 1)
            lines = stderr.getvalue().splitlines()
            self.assertEqual(
                [line for line in lines if line.startswith("notice: ")],
                [
                    "notice: Git hooks switched off in this repository for this "
                    "run and not run in it: "
                    + "; ".join(
                        [
                            "post-checkout (hook file)",
                            *configured,
                            "pre-push (hook file)",
                        ]
                    )
                ],
            )
            self.assertEqual(lines[-1], "ERROR: stack must be a non-empty list")
            self.assertEqual(stdout.getvalue(), "")
            self.assertFalse(marker.exists())

    def test_invalid_plan_request_runs_no_git_command_and_prints_no_notice(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, _secret = self._hook_notice_fixture(scratch)
            cases = (
                (
                    "missing-fields",
                    {"schema_version": 999, "repository_root": str(repo)},
                    "ERROR: request has unsupported or missing fields",
                ),
                (
                    "wrong-schema-version",
                    {
                        "schema_version": 999,
                        "repository": "owner/repo",
                        "repository_root": str(repo),
                        "current_branch": "main",
                        "stack": [],
                    },
                    f"ERROR: request schema_version must be {GRAPHITE.SCHEMA_VERSION}",
                ),
            )
            for label, bad_request, expected_error in cases:
                with self.subTest(case=label):
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with (
                        self._user_environment(home, "host-compatible"),
                        mock.patch.object(
                            sys,
                            "argv",
                            [
                                "submit_draft_stack",
                                "plan",
                                "--request",
                                "r",
                                "--output",
                                "o",
                            ],
                        ),
                        mock.patch.object(
                            GRAPHITE, "_strict_json", return_value=bad_request
                        ),
                        mock.patch.object(
                            GRAPHITE,
                            "_run_raw",
                            side_effect=AssertionError("Git must not run"),
                        ) as run_raw,
                        redirect_stdout(stdout),
                        redirect_stderr(stderr),
                    ):
                        self.assertEqual(GRAPHITE.main(), 1)
                    run_raw.assert_not_called()
                    lines = stderr.getvalue().splitlines()
                    self.assertEqual(
                        [line for line in lines if line.startswith("notice: ")], []
                    )
                    self.assertEqual(lines, [expected_error])
                    self.assertEqual(stdout.getvalue(), "")
            self.assertFalse(marker.exists())

    def test_failed_policy_check_runs_policy_and_probe_once_without_notice(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(
                scratch,
                '[hook "team"]\n'
                '\tcommand = "{touch}"\n'
                "\tevent = reference-transaction\n",
            )
            request = {
                "schema_version": GRAPHITE.SCHEMA_VERSION,
                "repository": "owner/repo",
                "repository_root": str(repo),
                "current_branch": "main",
                "stack": [],
            }
            stdout, stderr = io.StringIO(), io.StringIO()
            with (
                self._user_environment(home, "host-compatible"),
                mock.patch.object(
                    sys,
                    "argv",
                    ["submit_draft_stack", "plan", "--request", "r", "--output", "o"],
                ),
                mock.patch.object(GRAPHITE, "_strict_json", return_value=request),
                mock.patch.object(
                    GRAPHITE,
                    "_establish_inert_git_policy",
                    wraps=GRAPHITE._establish_inert_git_policy,
                ) as establish,
                mock.patch.object(
                    GRAPHITE,
                    "_git_honors_hook_event_switch",
                    return_value=False,
                ) as probe,
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                self.assertEqual(GRAPHITE.main(), 1)
            self.assertEqual(establish.call_count, 1)
            self.assertEqual(probe.call_count, 1)
            lines = stderr.getvalue().splitlines()
            self.assertEqual(
                [line for line in lines if line.startswith("notice: ")], []
            )
            self.assertEqual(
                lines,
                [
                    "ERROR: Git was not shown to keep configured hooks switched off: "
                    "reference-transaction"
                ],
            )
            self.assertEqual(stdout.getvalue(), "")
            self.assertFalse(marker.exists())

    @staticmethod
    def _git_ignoring_command_config(key_pattern: str):
        """Stand in for a Git that does not read some command configuration.

        Returns a `subprocess.run` replacement that drops the matching keys
        from the `GIT_CONFIG_COUNT` environment of every child it starts.
        """
        real_run = subprocess.run

        def run(arguments, *args, **kwargs):
            env = kwargs.get("env")
            if env is not None and "GIT_CONFIG_COUNT" in env:
                env = dict(env)
                pairs = [
                    (
                        env.pop(f"GIT_CONFIG_KEY_{index}"),
                        env.pop(f"GIT_CONFIG_VALUE_{index}"),
                    )
                    for index in range(int(env["GIT_CONFIG_COUNT"]))
                ]
                pairs = [
                    pair for pair in pairs if not re.fullmatch(key_pattern, pair[0])
                ]
                env["GIT_CONFIG_COUNT"] = str(len(pairs))
                for index, (key, value) in enumerate(pairs):
                    env[f"GIT_CONFIG_KEY_{index}"] = key
                    env[f"GIT_CONFIG_VALUE_{index}"] = value
                kwargs["env"] = env
            return real_run(arguments, *args, **kwargs)

        return run

    def _hook_switch_fixture(
        self, scratch: str, user_configuration: str
    ) -> tuple[Path, Path, Path]:
        """A committed repository, a user configuration, and a marker.

        `{touch}` in the configuration is the command that leaves the marker.
        """
        repo, home, marker, _secret = self._hook_notice_fixture(scratch)
        for name in ("pre-push", "post-checkout"):
            (repo / ".git/hooks" / name).unlink()
        (home / ".gitconfig").write_text(
            user_configuration.format(touch=f"touch {shlex.quote(str(marker))}"),
            encoding="utf-8",
        )
        self.addCleanup(GRAPHITE._HOOK_SWITCH_VERIFIED.clear)
        GRAPHITE._HOOK_SWITCH_VERIFIED.clear()
        return repo, home, marker

    def test_hook_file_stays_out_when_git_ignores_the_event_switch(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            hook = repo / ".git/hooks/reference-transaction"
            hook.write_text(
                f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
            )
            hook.chmod(0o700)
            head = "refs/heads/probe"
            for profile in ("host-compatible", "hardened"):
                with self.subTest(profile=profile):
                    marker.unlink(missing_ok=True)
                    with (
                        self._user_environment(home, profile),
                        mock.patch.object(
                            subprocess,
                            "run",
                            self._git_ignoring_command_config(r"hook\..*\.enabled"),
                        ),
                    ):
                        GRAPHITE._run(
                            ["git", "symbolic-ref", "HEAD", head], cwd=repo
                        )
                        # The notice says the hook did not run, and it did not.
                        self.assertEqual(
                            GRAPHITE.skipped_hooks_notice(repo),
                            "notice: Git hooks switched off in this repository "
                            "for this run and not run in it: "
                            "reference-transaction (hook file)",
                        )
                    self.assertFalse(marker.exists())
            # Control: an ordinary Git command runs the same hook file.
            subprocess.run(
                ["/usr/bin/git", "-C", str(repo), "symbolic-ref", "HEAD", head],
                check=True,
                capture_output=True,
                env=self._isolated_git_env(home),
            )
            self.assertTrue(marker.exists())

    def test_run_is_refused_when_git_does_not_apply_command_configuration(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            hook = repo / ".git/hooks/reference-transaction"
            hook.write_text(
                f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
            )
            hook.chmod(0o700)
            for profile in ("host-compatible", "hardened"):
                with self.subTest(profile=profile):
                    with (
                        self._user_environment(home, profile),
                        mock.patch.object(
                            subprocess,
                            "run",
                            self._git_ignoring_command_config(r".*"),
                        ),
                    ):
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError,
                            "Git did not apply the configuration that keeps hooks "
                            "switched off",
                        ):
                            GRAPHITE._run(
                                ["git", "symbolic-ref", "HEAD", "refs/heads/probe"],
                                cwd=repo,
                            )
                        # A refused repository gets no notice.
                        self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                    self.assertFalse(marker.exists())

    def test_user_level_configured_hook_is_kept_off_and_the_switch_is_tried_once(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(
                scratch,
                '[hook "team"]\n\tcommand = "{touch}"\n'
                "\tevent = reference-transaction\n",
            )
            if not host_git_switches_off_configured_hooks():
                self._assert_configured_hook_is_refused(
                    repo, home, marker, "reference-transaction"
                )
                return
            head = "refs/heads/probe"
            with (
                self._user_environment(home, "host-compatible"),
                mock.patch.object(
                    GRAPHITE,
                    "_git_honors_hook_event_switch",
                    wraps=GRAPHITE._git_honors_hook_event_switch,
                ) as probe,
            ):
                GRAPHITE._run(["git", "symbolic-ref", "HEAD", head], cwd=repo)
                GRAPHITE._run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=repo)
                notice = GRAPHITE.skipped_hooks_notice(repo)
            self.assertEqual(
                [call.args for call in probe.call_args_list],
                [({("probe", "reference-transaction")},)],
            )
            self.assertEqual(
                notice,
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: reference-transaction "
                '(configured hook "team", global configuration)',
            )
            self.assertFalse(marker.exists())
            # Control: an ordinary Git command with that configuration runs it.
            subprocess.run(
                ["/usr/bin/git", "-C", str(repo), "symbolic-ref", "HEAD", head],
                check=True,
                capture_output=True,
                env={
                    **self._isolated_git_env(home),
                    "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
                },
            )
            self.assertTrue(marker.exists())

    def test_user_level_configured_hook_is_refused_when_git_ignores_the_switch(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(
                scratch,
                '[hook "team"]\n\tcommand = "{touch}"\n'
                "\tevent = reference-transaction\n",
            )
            with (
                self._user_environment(home, "host-compatible"),
                mock.patch.object(
                    subprocess,
                    "run",
                    self._git_ignoring_command_config(r"hook\..*\.enabled"),
                ),
            ):
                with self.assertRaisesRegex(
                    GRAPHITE.GraphiteTransportError,
                    "Git was not shown to keep configured hooks switched off: "
                    "reference-transaction",
                ):
                    GRAPHITE._run(
                        ["git", "symbolic-ref", "HEAD", "refs/heads/probe"], cwd=repo
                    )
                # Nothing claims the hook stayed out, and trying the switch
                # did not reach the user's hook either.
                self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
            self.assertFalse(marker.exists())
            self.assertEqual(GRAPHITE._HOOK_SWITCH_VERIFIED, set())

    def test_user_level_configured_hook_without_a_switch_is_refused(self) -> None:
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
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            for label, lines in cases.items():
                with self.subTest(hook=label):
                    (home / ".gitconfig").write_text(
                        lines.format(touch=f"touch {shlex.quote(str(marker))}"),
                        encoding="utf-8",
                    )
                    with (
                        self._user_environment(home, "host-compatible"),
                        mock.patch.object(
                            GRAPHITE, "_git_honors_hook_event_switch"
                        ) as probe,
                    ):
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError,
                            r"unsafe Git configuration: hook\.\*\.command",
                        ):
                            GRAPHITE._run(["git", "status", "--porcelain"], cwd=repo)
                        self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                    probe.assert_not_called()
            self.assertFalse(marker.exists())

    def test_user_level_configured_hook_with_valueless_event_or_command_is_refused(
        self,
    ) -> None:
        secret = "valueless-graphite-secret-8f2a1c"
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
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            for label, lines in cases.items():
                with self.subTest(case=label):
                    (home / ".gitconfig").write_text(
                        lines.format(
                            touch=f"touch {shlex.quote(str(marker))}",
                            secret=secret,
                        ),
                        encoding="utf-8",
                    )
                    with (
                        self._user_environment(home, "host-compatible"),
                        mock.patch.object(
                            GRAPHITE, "_git_honors_hook_event_switch"
                        ) as probe,
                    ):
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError,
                            r"unsafe Git configuration: hook\.\*\.command",
                        ) as raised:
                            GRAPHITE._run(
                                ["git", "symbolic-ref", "HEAD", "refs/heads/probe"],
                                cwd=repo,
                            )
                        self.assertNotIn(secret, str(raised.exception))
                        self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                    probe.assert_not_called()
            self.assertFalse(marker.exists())

    def test_mixed_case_event_named_hook_and_keys_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            cases = (
                (
                    "mixed-case-hook-name",
                    '[hook "Update"]\n'
                    "\tevent = reference-transaction\n"
                    f'\tcommand = "touch {shlex.quote(str(marker))}"\n',
                    r"unsafe Git configuration: hook\.\*\.command",
                ),
                (
                    "mixed-case-event-parallel",
                    '[hook "Pre-Push"]\n\tparallel = true\n',
                    r"unsafe Git configuration: hook\.<event>\.\*",
                ),
            )
            for label, config_text, pattern in cases:
                with self.subTest(case=label):
                    (home / ".gitconfig").write_text(config_text, encoding="utf-8")
                    with (
                        self._user_environment(home, "host-compatible"),
                        mock.patch.object(
                            GRAPHITE, "_git_honors_hook_event_switch"
                        ) as probe,
                    ):
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError, pattern
                        ):
                            GRAPHITE._run(["git", "status", "--porcelain"], cwd=repo)
                        self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                    probe.assert_not_called()
            self.assertFalse(marker.exists())

    def test_event_named_hook_keys_are_refused_before_probing(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            base_config = (repo / ".git/config").read_bytes()
            worktree_config = repo / ".git/config.worktree"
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
                    (repo / ".git/config").write_bytes(base_config)
                    worktree_config.unlink(missing_ok=True)
                    global_include.unlink(missing_ok=True)
                    global_text = team_hook if with_global_hook else ""
                    if location == "local":
                        with (repo / ".git/config").open(
                            "a", encoding="utf-8"
                        ) as handle:
                            handle.write(collision)
                    elif location == "worktree":
                        with (repo / ".git/config").open(
                            "a", encoding="utf-8"
                        ) as handle:
                            handle.write("[extensions]\n\tworktreeConfig = true\n")
                        worktree_config.write_text(collision, encoding="utf-8")
                    elif location == "global":
                        global_text += collision
                    else:
                        global_include.write_text(collision, encoding="utf-8")
                        global_text += f"[include]\n\tpath = {global_include}\n"
                    (home / ".gitconfig").write_text(global_text, encoding="utf-8")

                    with (
                        self._user_environment(home, "host-compatible"),
                        mock.patch.object(
                            GRAPHITE, "_git_honors_hook_event_switch"
                        ) as probe,
                    ):
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError,
                            r"hook\.<event>\.\*",
                        ):
                            GRAPHITE._run(
                                ["git", "symbolic-ref", "HEAD", "refs/heads/probe"],
                                cwd=repo,
                            )
                        self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                    probe.assert_not_called()
            self.assertFalse(marker.exists())

    def test_ordinary_hook_parallel_and_event_settings_stay_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            base_config = (repo / ".git/config").read_bytes()
            with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(
                    '[hook "team"]\n\tparallel = true\n\tenabled =\n\tjobs =\n'
                    '[hook "pre-push"]\n\tenabled = false\n\tjobs = 4\n'
                )
            with self._user_environment(home, "host-compatible"):
                GRAPHITE._run(["git", "status", "--porcelain"], cwd=repo)

            for parallel_line in ("\tparallel = true\n", "\tparallel =\n"):
                with self.subTest(parallel=parallel_line.strip()):
                    (repo / ".git/config").write_bytes(base_config)
                    marker.unlink(missing_ok=True)
                    GRAPHITE._HOOK_SWITCH_VERIFIED.clear()
                    (home / ".gitconfig").write_text(
                        '[hook "team"]\n'
                        f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                        "\tevent = reference-transaction\n"
                        f"{parallel_line}",
                        encoding="utf-8",
                    )
                    with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(
                            f'[hook "team"]\n{parallel_line}'
                            '[hook "reference-transaction"]\n'
                            "\tenabled = true\n\tjobs = 4\n"
                        )
                    if not host_git_switches_off_configured_hooks():
                        self._assert_configured_hook_is_refused(
                            repo, home, marker, "reference-transaction"
                        )
                        continue
                    head = "refs/heads/probe"
                    with self._user_environment(home, "host-compatible"):
                        GRAPHITE._run(
                            ["git", "symbolic-ref", "HEAD", head], cwd=repo
                        )
                        GRAPHITE._run(
                            ["git", "symbolic-ref", "HEAD", "refs/heads/main"],
                            cwd=repo,
                        )
                    self.assertFalse(marker.exists())
                    # Control: an ordinary Git command with that configuration runs it.
                    subprocess.run(
                        ["/usr/bin/git", "-C", str(repo), "symbolic-ref", "HEAD", head],
                        check=True,
                        capture_output=True,
                        env={
                            **self._isolated_git_env(home),
                            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
                        },
                    )
                    self.assertTrue(marker.exists())
                    subprocess.run(
                        [
                            "/usr/bin/git",
                            "-C",
                            str(repo),
                            "symbolic-ref",
                            "HEAD",
                            "refs/heads/main",
                        ],
                        check=True,
                        capture_output=True,
                        env=self._isolated_git_env(home),
                    )

    def test_valueless_hook_settings_are_refused_before_probing_and_before_gt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker = self._hook_switch_fixture(scratch, "")
            base_config = (repo / ".git/config").read_bytes()
            worktree_config = repo / ".git/config.worktree"
            global_include = home / "included.gitconfig"
            secret = "valueless-graphite-secret-9b3e51"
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
                (
                    "valued-then-valueless",
                    '[hook "team"]\n\tparallel = true\n\tparallel\n',
                ),
            )
            real_run = GRAPHITE.subprocess.run
            gt_marker = Path(scratch) / "gt-started"

            def spy_run(arguments, **options):
                if arguments and Path(arguments[0]).name == "gt":
                    gt_marker.write_text("started", encoding="utf-8")
                    return subprocess.CompletedProcess(arguments, 0, "", "")
                return real_run(arguments, **options)

            for location in ("local", "worktree", "global", "global-included"):
                for with_global_hook in (False, True):
                    for label, snippet in snippets:
                        if (
                            with_global_hook
                            and label == "valueless-event-without-command"
                        ):
                            continue
                        with self.subTest(
                            location=location,
                            with_global_hook=with_global_hook,
                            label=label,
                        ):
                            (repo / ".git/config").write_bytes(base_config)
                            worktree_config.unlink(missing_ok=True)
                            global_include.unlink(missing_ok=True)
                            global_text = team_hook if with_global_hook else ""
                            if location == "local":
                                with (repo / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write(snippet)
                            elif location == "worktree":
                                with (repo / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write(
                                        "[extensions]\n\tworktreeConfig = true\n"
                                    )
                                worktree_config.write_text(snippet, encoding="utf-8")
                            elif location == "global":
                                global_text += snippet
                            else:
                                global_include.write_text(snippet, encoding="utf-8")
                                global_text += f"[include]\n\tpath = {global_include}\n"
                            (home / ".gitconfig").write_text(
                                global_text, encoding="utf-8"
                            )

                            with (
                                self._user_environment(home, "host-compatible"),
                                mock.patch.object(
                                    GRAPHITE, "_git_honors_hook_event_switch"
                                ) as probe,
                                mock.patch.object(
                                    GRAPHITE.subprocess, "run", side_effect=spy_run
                                ),
                            ):
                                with self.assertRaisesRegex(
                                    GRAPHITE.GraphiteTransportError,
                                    r"unsafe Git configuration: hook\.\*\.\* without value",
                                ) as raised:
                                    GRAPHITE._run(
                                        [
                                            "gt",
                                            "submit",
                                            "--no-stack",
                                            "--draft",
                                            "--no-edit",
                                            "--no-ai",
                                            "--no-interactive",
                                        ],
                                        cwd=repo,
                                    )
                                self.assertNotIn(secret, str(raised.exception))
                                self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                            probe.assert_not_called()

            # System scope is checked whenever the profile loads it.
            (repo / ".git/config").write_bytes(base_config)
            worktree_config.unlink(missing_ok=True)
            (home / ".gitconfig").write_text("", encoding="utf-8")
            fake_inventory = [
                ("system", "file:/etc/gitconfig", "hook.team.parallel"),
                ("command", "command line:", "core.hookspath"),
            ]

            real_run_raw = GRAPHITE._run_raw

            def run_with_system_valueless(args, **kwargs):
                if "--get-regexp" in args and r"^hook\..*\..+$" in args:
                    return subprocess.CompletedProcess(
                        args, 0, "system\0hook.team.parallel\0", ""
                    )
                return real_run_raw(args, **kwargs)

            with (
                self._user_environment(home, "host-compatible"),
                mock.patch.object(
                    GRAPHITE, "_config_key_inventory", return_value=fake_inventory
                ),
                mock.patch.object(
                    GRAPHITE, "_run_raw", side_effect=run_with_system_valueless
                ),
                mock.patch.object(GRAPHITE, "_git_honors_hook_event_switch") as probe,
            ):
                with self.assertRaisesRegex(
                    GRAPHITE.GraphiteTransportError,
                    r"unsafe Git configuration: hook\.\*\.\* without value",
                ):
                    GRAPHITE._establish_inert_git_policy(repo)
            probe.assert_not_called()

            # Empty values (`key =`) keep existing behavior.
            (repo / ".git/config").write_bytes(base_config)
            with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(
                    '[hook "team"]\n\tparallel =\n\tenabled =\n\tjobs =\n'
                    '[hook "pre-push"]\n\tenabled =\n\tjobs =\n'
                )
            with self._user_environment(home, "host-compatible"):
                GRAPHITE._run(["git", "status", "--porcelain"], cwd=repo)

            self.assertFalse(gt_marker.exists())
            self.assertFalse(marker.exists())

    def test_hardened_refuses_valueless_hook_settings_in_repo_and_worktree(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, _marker = self._hook_switch_fixture(scratch, "")
            base_config = (repo / ".git/config").read_bytes()
            worktree_config = repo / ".git/config.worktree"
            for location, snippet in (
                ("local", '[hook "team"]\n\tparallel\n'),
                ("worktree", '[hook "pre-push"]\n\tenabled\n'),
            ):
                with self.subTest(location=location):
                    (repo / ".git/config").write_bytes(base_config)
                    worktree_config.unlink(missing_ok=True)
                    if location == "local":
                        with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write(snippet)
                    else:
                        with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write("[extensions]\n\tworktreeConfig = true\n")
                        worktree_config.write_text(snippet, encoding="utf-8")
                    with (
                        self._user_environment(home, "hardened"),
                        mock.patch.object(
                            GRAPHITE, "_git_honors_hook_event_switch"
                        ) as probe,
                    ):
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError,
                            r"unsafe Git configuration: hook\.\*\.\* without value",
                        ):
                            GRAPHITE._run(["git", "status", "--porcelain"], cwd=repo)
                        self.assertIsNone(GRAPHITE.skipped_hooks_notice(repo))
                    probe.assert_not_called()

    def test_notice_does_not_speak_for_the_repository_that_receives_the_push(
        self,
    ) -> None:
        # The default profile keeps user-level configuration. Here it names a
        # hooks directory, which Git also uses in the repository that receives
        # a push to a local path. The tool configures only the commands it
        # starts, so the notice speaks for this repository and no further.
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, _marker = self._hook_switch_fixture(scratch, "")
            base = Path(scratch).resolve()
            pushed = base / "pre-push-ran"
            received = base / "pre-receive-ran"
            shared = home / "shared-hooks"
            shared.mkdir(mode=0o700)
            for hook, marker in (("pre-push", pushed), ("pre-receive", received)):
                (shared / hook).write_text(
                    f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8"
                )
                (shared / hook).chmod(0o700)
            (home / ".gitconfig").write_text(
                f"[core]\n\thooksPath = {shared}\n", encoding="utf-8"
            )
            plain_environment = self._isolated_git_env(base / "setup-home")
            remote = base / "remote.git"
            for arguments in (
                ["init", "-q", "--bare", str(remote)],
                [
                    "-C",
                    str(repo),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-q",
                    "--allow-empty",
                    "-m",
                    "fixture",
                ],
            ):
                subprocess.run(
                    ["/usr/bin/git", *arguments],
                    check=True,
                    capture_output=True,
                    env=plain_environment,
                )
            remote.chmod(0o700)
            with self._user_environment(home, "host-compatible"):
                GRAPHITE._run(
                    ["git", "push", str(remote), "HEAD:refs/heads/guarded"], cwd=repo
                )
                notice = GRAPHITE.skipped_hooks_notice(repo)
            self.assertEqual(
                notice,
                "notice: Git hooks switched off in this repository for this run "
                "and not run in it: pre-push (hook file); pre-receive (hook file)",
            )
            # Neither hook ran in this repository.
            self.assertFalse(pushed.exists())
            # The receiving repository ran its own Git process, with the
            # user's hooks directory and without the switches.
            self.assertTrue(received.exists())

    def test_plan_and_execute_print_the_notice_and_repair_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            repo, home, marker, secret = self._hook_notice_fixture(scratch)
            configured = self._configured_hook_in_notice(repo, home, marker)
            output = Path(scratch) / "output.json"
            plan = {"request": {"repository_root": str(repo)}, "content_sha256": "0"}
            failure = GRAPHITE.GraphiteTransportError("transport is ambiguous")
            cases = (
                (["plan", "--request", "r", "--output", str(output)], 0, True),
                (["execute", "--plan", "p", "--output", str(output)], 1, True),
                (
                    [
                        "repair",
                        "--handoff",
                        "h",
                        "--output",
                        str(output),
                        "--expected-handoff-sha256",
                        "0",
                    ],
                    0,
                    False,
                ),
            )
            def build_plan_stub(_request):
                GRAPHITE._establish_inert_git_policy(repo)
                GRAPHITE._establish_inert_git_policy(repo)
                return plan

            def execute_stub(_plan, _output):
                GRAPHITE._establish_inert_git_policy(repo)
                raise failure

            for arguments, status, expects_notice in cases:
                with self.subTest(operation=arguments[0]):
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with (
                        self._user_environment(home, "host-compatible"),
                        mock.patch.object(sys, "argv", ["submit_draft_stack", *arguments]),
                        mock.patch.object(
                            GRAPHITE, "_strict_json", return_value=plan["request"]
                        ),
                        mock.patch.object(
                            GRAPHITE, "build_plan", side_effect=build_plan_stub
                        ),
                        mock.patch.object(GRAPHITE, "_write_private_json"),
                        mock.patch.object(GRAPHITE, "_load_plan", return_value=plan),
                        mock.patch.object(
                            GRAPHITE, "execute", side_effect=execute_stub
                        ),
                        mock.patch.object(GRAPHITE, "_load_handoff", return_value={}),
                        mock.patch.object(
                            GRAPHITE, "repair", return_value={"status": "done"}
                        ),
                        redirect_stdout(stdout),
                        redirect_stderr(stderr),
                    ):
                        self.assertEqual(GRAPHITE.main(), status)
                    notices = [
                        line
                        for line in stderr.getvalue().splitlines()
                        if line.startswith("notice: ")
                    ]
                    if expects_notice:
                        self.assertEqual(len(notices), 1, stderr.getvalue())
                        for name in (*configured, "pre-push (hook file)"):
                            self.assertIn(name, notices[0])
                    else:
                        self.assertEqual(notices, [])
                    # The notice goes to standard error only: standard output
                    # stays one JSON document, or empty on failure.
                    if status == 0:
                        json.loads(stdout.getvalue())
                    else:
                        self.assertEqual(stdout.getvalue(), "")
                        self.assertIn("ERROR: transport is ambiguous", stderr.getvalue())
                    self.assertNotIn(secret, stdout.getvalue() + stderr.getvalue())
            self.assertFalse(marker.exists())

    def test_graphite_blocks_configured_filters_and_hooks_and_disables_hook_events(
        self,
    ) -> None:
        for kind in ("filter", "hook"):
            for name in ("probe", ""):
                with self.subTest(kind=kind, name=name):
                    with tempfile.TemporaryDirectory() as scratch:
                        empty_home = Path(scratch) / "home"
                        empty_home.mkdir(mode=0o700)
                        isolated_env = self._isolated_git_env(empty_home)
                        with self._user_environment(empty_home, "host-compatible"):
                            repo = Path(scratch) / "repo"
                            repo.mkdir(mode=0o700)
                            subprocess.run(
                                ["/usr/bin/git", "init", "-q", "-b", "main", str(repo)],
                                check=True,
                                capture_output=True,
                                env=isolated_env,
                            )
                            marker = Path(scratch) / "ran"
                            (repo / "file.txt").write_text("text\n", encoding="utf-8")
                            (repo / ".gitattributes").write_text(
                                f"*.txt filter={name}\n", encoding="utf-8"
                            )
                            subprocess.run(
                                ["/usr/bin/git", "-C", str(repo), "add", "."],
                                check=True,
                                capture_output=True,
                                env=isolated_env,
                            )
                            subprocess.run(
                                [
                                    "/usr/bin/git",
                                    "-C",
                                    str(repo),
                                    "-c",
                                    "user.name=Test",
                                    "-c",
                                    "user.email=test@example.invalid",
                                    "commit",
                                    "-q",
                                    "-m",
                                    "fixture",
                                ],
                                check=True,
                                capture_output=True,
                                env=isolated_env,
                            )
                            with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                                if kind == "filter":
                                    handle.write(
                                        f'[filter "{name}"]\n'
                                        f'\tclean = "touch {shlex.quote(str(marker))}; cat"\n'
                                    )
                                else:
                                    handle.write(
                                        f'[hook "{name}"]\n'
                                        "\tevent = post-index-change\n"
                                        f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                                    )
                            os.utime(repo / "file.txt", (1, 1))
                            with self.assertRaisesRegex(
                                GRAPHITE.GraphiteTransportError,
                                "unsafe repository Git configuration",
                            ):
                                GRAPHITE._run(["git", "status", "--short"], cwd=repo)
                            self.assertFalse(marker.exists())

        for label, raw_snippet in (
            ("hook-cr", b'[hook "a\rb"]\n\tevent = post-index-change\n\tcommand = "true"\n'),
            ("url-cr", b'[url "https://example.invalid/\r"]\n\tinsteadOf = https://github.com/\n'),
        ):
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    empty_home = Path(scratch) / "home"
                    empty_home.mkdir(mode=0o700)
                    isolated_env = self._isolated_git_env(empty_home)
                    with self._user_environment(empty_home, "host-compatible"):
                        repo = Path(scratch) / "repo"
                        repo.mkdir(mode=0o700)
                        subprocess.run(
                            ["/usr/bin/git", "init", "-q", "-b", "main", str(repo)],
                            check=True,
                            capture_output=True,
                            env=isolated_env,
                        )
                        with (repo / ".git/config").open("ab") as handle:
                            handle.write(raw_snippet)
                        with self.assertRaisesRegex(
                            GRAPHITE.GraphiteTransportError,
                            "unsafe repository Git configuration",
                        ):
                            GRAPHITE._run(["git", "status", "--short"], cwd=repo)

        with tempfile.TemporaryDirectory() as scratch:
            empty_home = Path(scratch) / "home"
            empty_home.mkdir(mode=0o700)
            isolated_env = self._isolated_git_env(empty_home)
            with self._user_environment(empty_home, "host-compatible"):
                repo = Path(scratch) / "repo"
                repo.mkdir(mode=0o700)
                subprocess.run(
                    ["/usr/bin/git", "init", "-q", "-b", "main", str(repo)],
                    check=True,
                    capture_output=True,
                    env=isolated_env,
                )
                (repo / "file.txt").write_text("text\n", encoding="utf-8")
                subprocess.run(
                    ["/usr/bin/git", "-C", str(repo), "add", "."],
                    check=True,
                    capture_output=True,
                    env=isolated_env,
                )
                subprocess.run(
                    [
                        "/usr/bin/git",
                        "-C",
                        str(repo),
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=test@example.invalid",
                        "commit",
                        "-q",
                        "-m",
                        "fixture",
                    ],
                    check=True,
                    capture_output=True,
                    env=isolated_env,
                )
                marker = Path(scratch) / "raw-hook-ran"
                with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                    handle.write(
                        '[hook "probe"]\n'
                        "\tevent = reference-transaction\n"
                        f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                        "\tenabled = true\n"
                        '[hook "reference-transaction"]\n'
                        "\tenabled = true\n"
                    )
                GRAPHITE._run_raw(
                    ["git", "update-ref", "refs/heads/probe", "HEAD"], cwd=repo
                )
                self.assertFalse(marker.exists())

    def test_empty_profile_is_rejected(self) -> None:
        with mock.patch.dict(
            os.environ, {GRAPHITE.GIT_CONFIG_PROFILE_ENV: ""}
        ):
            with self.assertRaises(GRAPHITE.GraphiteTransportError):
                GRAPHITE._environment()

    def test_host_profile_accepts_global_but_rejects_repository_executable_config(self) -> None:
        inventories = {
            False: [("global", "file:/home/user/.gitconfig", "credential.helper")],
            True: [
                ("global", "file:/home/user/.gitconfig", "credential.helper"),
                ("local", "file:.git/config", "credential.helper"),
            ],
        }
        with (
            mock.patch.dict(
                os.environ,
                {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "host-compatible"},
            ),
            mock.patch.object(
                GRAPHITE,
                "_config_key_inventory",
                side_effect=lambda _root, includes: inventories[includes],
            ),
            mock.patch.object(GRAPHITE, "_validate_repository_remotes"),
            mock.patch.object(
                GRAPHITE,
                "_effective_config_sha256",
                return_value="a" * 64,
            ),
        ):
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError,
                "unsafe repository Git configuration",
            ):
                GRAPHITE._establish_inert_git_policy(self.root)

        inventories[True] = [
            ("global", "file:/home/user/.gitconfig", "credential.helper"),
            ("command", "command line:", "core.hookspath"),
        ]
        with (
            mock.patch.dict(
                os.environ,
                {GRAPHITE.GIT_CONFIG_PROFILE_ENV: "host-compatible"},
            ),
            mock.patch.object(
                GRAPHITE,
                "_config_key_inventory",
                side_effect=lambda _root, includes: inventories[includes],
            ),
            mock.patch.object(GRAPHITE, "_validate_repository_remotes"),
            mock.patch.object(
                GRAPHITE,
                "_effective_config_sha256",
                return_value="a" * 64,
            ),
        ):
            self.assertEqual(
                GRAPHITE._establish_inert_git_policy(self.root), "a" * 64
            )

    def test_host_profile_reads_the_host_global_git_config(self) -> None:
        subprocess.run(
            ["/usr/bin/git", "init", "--quiet", str(self.root)],
            check=True,
            capture_output=True,
            text=True,
        )
        config_home = Path(self.temporary.name) / "xdg"
        config_path = config_home / "git" / "config"
        config_path.parent.mkdir(parents=True)
        config_path.write_text("[user]\n\tname = host-global\n", encoding="utf-8")
        with mock.patch.dict(
            os.environ,
            {
                GRAPHITE.GIT_CONFIG_PROFILE_ENV: "host-compatible",
                "XDG_CONFIG_HOME": str(config_home),
                "HOME": self.temporary.name,
            },
        ):
            result = GRAPHITE._run(
                ["git", "config", "--get", "user.name"], cwd=self.root
            )
        self.assertEqual(result.stdout, "host-global\n")

    def test_configuration_digest_binds_the_selected_profile(self) -> None:
        inventory = subprocess.CompletedProcess(
            [], 0, "global\0file:/tmp/gitconfig\0user.name\nuser\0", ""
        )
        with mock.patch.object(GRAPHITE, "_run_raw", return_value=inventory):
            host_digest = GRAPHITE._effective_config_sha256(
                self.root, "host-compatible"
            )
            hardened_digest = GRAPHITE._effective_config_sha256(
                self.root, "hardened"
            )
        self.assertNotEqual(host_digest, hardened_digest)

    def test_effective_config_sha256_handles_non_utf8_config_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            repo = root / "repo"
            repo.mkdir(mode=0o700)
            setup_home = root / "setup-home"
            setup_home.mkdir(mode=0o700)
            subprocess.run(
                ["/usr/bin/git", "init", "-q", "-b", "main", str(repo)],
                check=True,
                capture_output=True,
                env=self._isolated_git_env(setup_home),
            )
            env = {
                GRAPHITE.GIT_CONFIG_PROFILE_ENV: "host-compatible",
                "HOME": str(root / "empty-home"),
                "XDG_CONFIG_HOME": str(root / "empty-xdg"),
            }
            with mock.patch.dict(os.environ, env):
                utf8_digest = GRAPHITE._establish_inert_git_policy(repo)
                self.assertEqual(len(utf8_digest), 64)
                with (repo / ".git/config").open("ab") as handle:
                    handle.write(b"[user]\n\tname = Jos\xe9\n")
                first_digest = GRAPHITE._establish_inert_git_policy(repo)
                repeat_digest = GRAPHITE._effective_config_sha256(repo)
                self.assertEqual(first_digest, repeat_digest)
                self.assertEqual(len(first_digest), 64)
                self.assertNotEqual(first_digest, utf8_digest)
                with (repo / ".git/config").open("ab") as handle:
                    handle.write(b"[user]\n\tname = Jos\xe8\n")
                changed_digest = GRAPHITE._effective_config_sha256(repo)
                self.assertNotEqual(changed_digest, first_digest)
        utf8_inventory = subprocess.CompletedProcess(
            [], 0, "local\0file:.git/config\0user.name\nJosé\0", ""
        )
        expected_utf8 = GRAPHITE._sha_bytes(
            GRAPHITE._canonical(
                [
                    {"config_profile": "host-compatible"},
                    {
                        "scope": "local",
                        "origin": "file:.git/config",
                        "key": "user.name",
                        "value": "José",
                    },
                ]
            )
        )
        with mock.patch.object(GRAPHITE, "_run_raw", return_value=utf8_inventory):
            self.assertEqual(
                GRAPHITE._effective_config_sha256(self.root, "host-compatible"),
                expected_utf8,
            )
        with self.assertRaises(UnicodeEncodeError):
            GRAPHITE._canonical({"value": "Jos\udce9"})

    def test_submission_never_executes_candidate_path_git_gt_or_ssh(self) -> None:
        self.initialize_git_repository()
        candidate_bin = Path(self.temporary.name) / "candidate-bin"
        candidate_bin.mkdir()
        marker = Path(self.temporary.name) / "candidate-executable-ran"

        def executable(name: str, body: str) -> Path:
            path = candidate_bin / name
            path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
            path.chmod(0o700)
            return path

        marker_argument = shlex.quote(str(marker))
        executable("git", f"printf 'git\\n' >> {marker_argument}\nexit 0")
        executable("gt", f"printf 'gt\\n' >> {marker_argument}\nexit 0")

        with mock.patch.dict(os.environ, {"PATH": str(candidate_bin)}):
            GRAPHITE._run(["git", "status", "--short"], cwd=self.root)
            try:
                GRAPHITE._run(["gt", "--version"], cwd=self.root)
            except GRAPHITE.GraphiteTransportError:
                pass

        self.assertFalse(marker.exists())

        (candidate_bin / "git").unlink()
        (candidate_bin / "git").symlink_to("/usr/bin/git")
        executable("ssh", f"printf 'ssh\\n' >> {marker_argument}\nexit 1")
        with mock.patch.dict(os.environ, {"PATH": str(candidate_bin)}):
            with self.assertRaises(GRAPHITE.GraphiteTransportError):
                GRAPHITE._run(
                    [
                        "git",
                        "ls-remote",
                        "ssh://git@127.0.0.1:1/repository",
                    ],
                    cwd=self.root,
                )

        self.assertFalse(marker.exists())

    def test_transport_protocol_allowlist_preserves_https_and_ssh(self) -> None:
        for endpoint in (
            "https://example.com/acme/app.git",
            "ssh://git@example.com/acme/app.git",
            "git@example.com:acme/app.git",
        ):
            with self.subTest(endpoint=endpoint):
                GRAPHITE._validate_remote_endpoint(endpoint, self.root)

        for endpoint in (
            "ext::/tmp/helper",
            "git://example.com/acme/app.git",
            "https://user:secret@example.com/acme/app.git",
            "ssh://-oProxyCommand=helper/acme/app.git",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                    GRAPHITE._validate_remote_endpoint(endpoint, self.root)
                self.assertNotIn(endpoint, str(raised.exception))

    def test_repository_binding_rejects_a_safe_wrong_remote(self) -> None:
        def completed(value: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, value, "")

        def wrong_remote(arguments, **_kwargs):
            outputs = {
                ("gt", "--version"): "1.8.6\n",
                ("gt", "repo", "remote"): "origin\n",
                ("gt", "repo", "owner"): "acme\n",
                ("gt", "repo", "name"): "app\n",
                (
                    "git",
                    "remote",
                    "get-url",
                    "--all",
                    "--",
                    "origin",
                ): "https://github.com/acme/wrong.git\n",
                (
                    "git",
                    "remote",
                    "get-url",
                    "--push",
                    "--all",
                    "--",
                    "origin",
                ): "https://github.com/acme/wrong.git\n",
            }
            return completed(outputs[tuple(arguments)])

        with (
            mock.patch.object(GRAPHITE, "_run", side_effect=wrong_remote),
            self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError,
                "repository binding",
            ),
        ):
            GRAPHITE._graphite_repository_binding(
                self.root,
                [self.candidate],
                self.repository,
            )

    def test_repository_binding_accepts_exact_version_target_and_head(self) -> None:
        def completed(value: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, value, "")

        def exact_remote(arguments, **_kwargs):
            outputs = {
                ("gt", "--version"): "1.8.6\n",
                ("gt", "repo", "remote"): "origin\n",
                ("gt", "repo", "owner"): "acme\n",
                ("gt", "repo", "name"): "app\n",
                (
                    "git",
                    "remote",
                    "get-url",
                    "--all",
                    "--",
                    "origin",
                ): "git@github.com:acme/app.git\n",
                (
                    "git",
                    "remote",
                    "get-url",
                    "--push",
                    "--all",
                    "--",
                    "origin",
                ): "ssh://git@github.com/acme/app.git\n",
            }
            return completed(outputs[tuple(arguments)])

        with mock.patch.object(GRAPHITE, "_run", side_effect=exact_remote):
            binding = GRAPHITE._graphite_repository_binding(
                self.root,
                [self.candidate],
                self.repository,
            )

        self.assertEqual(binding["graphite_version"], "1.8.6")
        self.assertEqual(binding["target_repository"], self.repository)
        self.assertEqual(binding["head_repository"], self.repository)
        self.assertNotIn("github.com", json.dumps(binding))

    def test_repository_binding_rejects_unsupported_graphite_version(self) -> None:
        completed = subprocess.CompletedProcess([], 0, "1.8.7\n", "")
        with (
            mock.patch.object(GRAPHITE, "_run", return_value=completed),
            self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError,
                "unsupported Graphite version",
            ),
        ):
            GRAPHITE._graphite_repository_binding(
                self.root,
                [self.candidate],
                self.repository,
            )

    def stored(
        self,
        *,
        number: int = 42,
        title: str = "feat: feature",
        body: str = "Graphite transport\n",
        draft: bool = True,
    ) -> dict[str, object]:
        return {
            "number": number,
            "url": f"https://github.com/acme/app/pull/{number}",
            "title": title,
            "body": body,
            "baseRefName": "main",
            "baseRefOid": self.base_oid,
            "headRefName": "feature",
            "headRefOid": self.head_oid,
            "headRepositoryOwner": {"login": "acme"},
            "headRepository": {"nameWithOwner": self.repository},
            "isDraft": draft,
            "state": "OPEN",
        }

    def request(self) -> dict[str, object]:
        return {
            "schema_version": GRAPHITE.SCHEMA_VERSION,
            "repository": self.repository,
            "repository_root": str(self.root),
            "current_branch": "feature",
            "stack": [self.entry],
        }

    def graphite_metadata(
        self,
        rows: list[tuple[str, str | None, str, str]],
        *,
        supported_schema: bool = True,
    ) -> Path:
        path = self.root / ".graphite_metadata.db"
        connection = sqlite3.connect(path)
        if supported_schema:
            connection.executescript(
                """
                CREATE TABLE "branch_metadata" (
                    "branch_name" text not null primary key,
                    "parent_branch_name" text,
                    "parent_branch_revision" text,
                    "last_submitted_version" text,
                    "state" text,
                    "children" text,
                    "branch_revision" text,
                    "validation_result" text,
                    "parent_head_revision" text
                );
                CREATE INDEX "idx_branch_metadata_parent"
                    on "branch_metadata" ("parent_branch_name");
                CREATE TABLE "kysely_migration" (
                    "name" varchar(255) not null primary key,
                    "timestamp" varchar(255) not null
                );
                CREATE TABLE "kysely_migration_lock" (
                    "id" varchar(255) not null primary key,
                    "is_locked" integer default 0 not null
                );
                """
            )
            connection.executemany(
                "INSERT INTO kysely_migration(name, timestamp) VALUES (?, ?)",
                [
                    ("20260211_initial_schema", "fixture"),
                    ("20260212_add_validation_columns", "fixture"),
                    ("20260220_add_parent_head_revision", "fixture"),
                ],
            )
            connection.execute(
                "INSERT INTO kysely_migration_lock(id, is_locked) VALUES (?, ?)",
                ("migration_lock", 0),
            )
            connection.executemany(
                """
                INSERT INTO branch_metadata(
                    branch_name,
                    parent_branch_name,
                    branch_revision,
                    validation_result
                ) VALUES (?, ?, ?, ?)
                """,
                rows,
            )
        else:
            connection.execute(
                "CREATE TABLE branch_metadata(branch_name TEXT PRIMARY KEY)"
            )
        connection.commit()
        connection.close()
        return path

    def initialize_git_repository(self) -> None:
        environment = os.environ.copy()
        environment.update(
            {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }
        )
        subprocess.run(
            ["git", "init", "--quiet", str(self.root)],
            check=True,
            capture_output=True,
            env=environment,
        )

    def configure_git(self, key: str, value: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.root), "config", "--local", key, value],
            check=True,
            capture_output=True,
        )

    def build_plan_with_metadata(self, metadata: Path) -> dict[str, object]:
        def completed(value: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, value, "")

        with (
            mock.patch.object(GRAPHITE, "_candidate", return_value=self.candidate),
            mock.patch.object(
                GRAPHITE,
                "_run",
                side_effect=[
                    completed(self.head_oid + "\n"),
                    completed(self.base_oid + "\n"),
                ],
            ),
            mock.patch.object(
                GRAPHITE,
                "_git_graphite_snapshot",
                return_value={"snapshot": "bound"},
            ),
            mock.patch.object(
                GRAPHITE,
                "_graphite_repository_binding",
                return_value={"binding": "bound"},
            ),
            mock.patch.object(GRAPHITE, "_live_preimage", return_value=None),
            mock.patch.object(
                GRAPHITE,
                "_graphite_metadata_path",
                return_value=metadata,
                create=True,
            ),
            mock.patch.object(
                GRAPHITE,
                "_establish_inert_git_policy",
                return_value="1" * 64,
                create=True,
            ),
        ):
            return GRAPHITE.build_plan(self.request())

    def audit_for(
        self,
        item: dict[str, object],
        *,
        receipt_id: str = "receipt-one",
        sequence: int = 1,
    ) -> dict[str, object]:
        return {
            "status": "verified",
            "receipt_id": receipt_id,
            "provenance": "canonical",
            "sequence": sequence,
            "identity_epoch": item["target_identity_epoch"],
            "final": {
                "is_draft": item["target_is_draft"],
                "title_sha256": item["target_title_sha256"],
                "body_sha256": item["target_body_sha256"],
            },
            "review_input_sha256": item["target_review_input_sha256"],
            "review": {
                "mode": item["target_review_mode"],
                "publication_candidate_sha256": item[
                    "target_publication_candidate_sha256"
                ],
                "observation": (
                    {"contract": "mergecraft-required-review-observation-v1"}
                    if item["target_review_mode"] == "required"
                    else None
                ),
            },
        }

    def required_item(self, *, body: str = "Graphite transport\n") -> dict[str, object]:
        bundle = Path(self.temporary.name) / "review-bundle"
        entry = {
            **self.candidate,
            "review_mode": "required",
            "review_bundle": str(bundle),
            "selected_specialists": ["security"],
        }
        return GRAPHITE._handoff_entry(
            entry,
            None,
            self.stored(body=body),
            self.repository,
        )

    def plan(self) -> dict[str, object]:
        unsigned = {
            "schema_version": GRAPHITE.SCHEMA_VERSION,
            "request": self.request(),
            "candidates": [self.candidate],
            "mutation_inventory": {
                "contract": "mergecraft-graphite-mutation-inventory-v1",
                "metadata_sha256": "1" * 64,
                "schema_sha256": "2" * 64,
                "trunk": {"branch": "main", "revision": self.base_oid},
                "branches": [
                    {
                        "branch": "feature",
                        "parent": "main",
                        "revision": self.head_oid,
                    }
                ],
                "repository_binding": {
                    "contract": "mergecraft-graphite-repository-binding-v1",
                    "graphite_version": "1.8.6",
                    "target_repository": self.repository,
                    "head_repository": self.repository,
                    "remote_sha256": "4" * 64,
                    "fetch_endpoint_sha256": "5" * 64,
                    "push_endpoint_sha256": "6" * 64,
                },
                "submit_scope": "current-and-downstack-only",
            },
            "snapshot": {
                "repository_root": str(self.root),
                "current_branch": "feature",
                "clean_status_sha256": GRAPHITE._sha_text(""),
                "git_config_sha256": "3" * 64,
                "gt_log_short_sha256": "d" * 64,
                "gt_trunk_sha256": "e" * 64,
            },
            "preimages": [None],
            "skipped_pre_push_hooks": [],
        }
        return {
            **unsigned,
            "content_sha256": GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned)),
        }

    def test_build_plan_binds_exact_local_refs_and_separates_candidates(self) -> None:
        self.initialize_git_repository()

        def completed(value: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 0, value, "")

        with (
            mock.patch.object(GRAPHITE, "_candidate", return_value=self.candidate),
            mock.patch.object(
                GRAPHITE,
                "_run",
                side_effect=[
                    completed(self.head_oid + "\n"),
                    completed(self.base_oid + "\n"),
                ],
            ),
            mock.patch.object(
                GRAPHITE,
                "_git_graphite_snapshot",
                return_value={"snapshot": "bound"},
            ),
            mock.patch.object(
                GRAPHITE,
                "_graphite_mutation_inventory",
                return_value={"inventory": "bound"},
            ),
            mock.patch.object(
                GRAPHITE,
                "_graphite_repository_binding",
                return_value={"binding": "bound"},
            ),
            mock.patch.object(
                GRAPHITE,
                "_establish_inert_git_policy",
                return_value="1" * 64,
            ),
            mock.patch.object(GRAPHITE, "_live_preimage", return_value=None),
        ):
            plan = GRAPHITE.build_plan(self.request())

        self.assertEqual(plan["request"], self.request())
        self.assertEqual(plan["candidates"], [self.candidate])
        self.assertEqual(plan.get("skipped_pre_push_hooks"), [])
        self.assertEqual(
            plan["mutation_inventory"]["repository_binding"],
            {"binding": "bound"},
        )
        self.assertNotEqual(plan["request"]["stack"], plan["candidates"])

    def test_plan_rejects_an_omitted_graphite_ancestor(self) -> None:
        metadata = self.graphite_metadata(
            [
                ("main", None, self.base_oid, "TRUNK"),
                ("middle", "main", "c" * 40, "VALID"),
                ("feature", "middle", self.head_oid, "VALID"),
            ]
        )

        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError,
            "exactly match",
        ):
            self.build_plan_with_metadata(metadata)

    def test_plan_rejects_metadata_revision_drift(self) -> None:
        metadata = self.graphite_metadata(
            [
                ("main", None, self.base_oid, "TRUNK"),
                ("feature", "main", "c" * 40, "VALID"),
            ]
        )

        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError,
            "revision",
        ):
            self.build_plan_with_metadata(metadata)

    def test_plan_fails_closed_on_unsupported_graphite_metadata(self) -> None:
        metadata = self.graphite_metadata([], supported_schema=False)

        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError,
            "unsupported Graphite metadata",
        ):
            self.build_plan_with_metadata(metadata)

    def test_plan_accepts_the_exact_metadata_chain(self) -> None:
        self.initialize_git_repository()
        metadata = self.graphite_metadata(
            [
                ("main", None, self.base_oid, "TRUNK"),
                ("feature", "main", self.head_oid, "VALID"),
            ]
        )

        plan = self.build_plan_with_metadata(metadata)

        self.assertEqual(plan.get("skipped_pre_push_hooks"), [])
        self.assertEqual(
            plan["mutation_inventory"]["branches"],
            [
                {
                    "branch": "feature",
                    "parent": "main",
                    "revision": self.head_oid,
                }
            ],
        )

    def test_graphite_blocks_a_smudge_filter_before_it_executes(self) -> None:
        self.initialize_git_repository()
        payload = self.root / "payload.txt"
        attributes = self.root / ".gitattributes"
        payload.write_text("payload\n", encoding="utf-8")
        attributes.write_text("payload.txt filter=attack\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(self.root), "add", ".gitattributes", "payload.txt"],
            check=True,
            capture_output=True,
        )
        marker = Path(self.temporary.name) / "smudge-executed"
        helper = Path(self.temporary.name) / "smudge.py"
        helper.write_text(
            """import pathlib
import sys

pathlib.Path(sys.argv[1]).write_text("executed", encoding="utf-8")
sys.stdout.buffer.write(sys.stdin.buffer.read())
""",
            encoding="utf-8",
        )
        self.configure_git(
            "filter.attack.smudge",
            shlex.join([sys.executable, str(helper), str(marker)]),
        )
        payload.unlink()

        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError,
            "unsafe repository Git configuration",
        ):
            GRAPHITE._run(
                ["git", "checkout-index", "--force", "--", "payload.txt"],
                cwd=self.root,
            )

        self.assertFalse(marker.exists())

    def test_graphite_blocks_helper_config_without_disclosing_its_value(
        self,
    ) -> None:
        self.initialize_git_repository()
        secret = "TOP-SECRET-MERGE-HELPER-VALUE"
        self.configure_git("mergetool.attack.cmd", f"printf {secret}")

        with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
            GRAPHITE._run(["git", "status", "--short"], cwd=self.root)

        self.assertIn("unsafe repository Git configuration", str(raised.exception))
        self.assertNotIn(secret, str(raised.exception))

    def test_graphite_blocks_signing_helper_before_gt_starts(self) -> None:
        self.initialize_git_repository()
        marker = Path(self.temporary.name) / "gt-signing-helper-ran"
        secret = "TOP-SECRET-GRAPHITE-SIGNER"
        self.configure_git("push.gpgSign", "true")
        self.configure_git("gpg.program", f"{marker}-{secret}")
        real_run = GRAPHITE.subprocess.run

        def execute_marker_if_gt_starts(arguments, **options):
            if Path(arguments[0]).name == "gt":
                marker.write_text("executed", encoding="utf-8")
                return subprocess.CompletedProcess(arguments, 0, "submitted\n", "")
            return real_run(arguments, **options)

        with (
            mock.patch.object(
                GRAPHITE.subprocess,
                "run",
                side_effect=execute_marker_if_gt_starts,
            ),
            self.assertRaises(GRAPHITE.GraphiteTransportError) as raised,
        ):
            GRAPHITE._run(["gt", "submit", "--no-stack"], cwd=self.root)

        self.assertFalse(marker.exists())
        self.assertNotIn(secret, str(raised.exception))

    def test_graphite_blocks_an_insecure_local_remote(self) -> None:
        self.initialize_git_repository()
        remote = Path(self.temporary.name) / "insecure.git"
        subprocess.run(
            ["git", "init", "--quiet", "--bare", str(remote)],
            check=True,
            capture_output=True,
        )
        remote.chmod(0o777)
        self.configure_git("remote.origin.url", str(remote))

        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError,
            "owner-secure",
        ):
            GRAPHITE._run(["git", "status", "--short"], cwd=self.root)

    def test_graphite_blocks_remote_beneath_other_owned_writable_parent(
        self,
    ) -> None:
        remote = Path(self.temporary.name) / "replaceable.git"
        subprocess.run(
            ["git", "init", "--quiet", "--bare", str(remote)],
            check=True,
            capture_output=True,
        )
        remote.chmod(0o700)
        parent = remote.parent.resolve()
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
                self.assertRaisesRegex(
                    GRAPHITE.GraphiteTransportError,
                    "owner-secure",
                ),
            ):
                GRAPHITE._validate_local_remote(remote)
        finally:
            parent.chmod(0o700)

    def test_graphite_allows_an_owner_secure_local_remote(self) -> None:
        self.initialize_git_repository()
        remote = Path(self.temporary.name) / "secure.git"
        subprocess.run(
            ["git", "init", "--quiet", "--bare", str(remote)],
            check=True,
            capture_output=True,
        )
        remote.chmod(0o700)
        self.configure_git("remote.origin.url", str(remote))

        result = GRAPHITE._run(["git", "status", "--short"], cwd=self.root)

        self.assertEqual(result.returncode, 0)

    def test_stack_entry_requires_an_explicit_specialist_selection(self) -> None:
        entry = dict(self.entry)
        del entry["selected_specialists"]
        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError, "unsupported or missing fields"
        ):
            GRAPHITE._candidate(entry, self.repository)

    def test_schema_v1_requests_and_handoffs_are_not_silently_upgraded(self) -> None:
        request = {**self.request(), "schema_version": 1}
        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError, "schema_version must be 2"
        ):
            GRAPHITE.build_plan(request)

        unsigned = {
            "schema_version": 1,
            "status": "transport-complete-repair-required",
            "plan_sha256": "a" * 64,
            "repository_root": str(self.root),
            "transport_command_error": None,
            "pull_requests": [],
            "failures": [],
        }
        handoff = {
            **unsigned,
            "content_sha256": GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned)),
        }
        path = Path(self.temporary.name) / "legacy-handoff.json"
        path.write_text(json.dumps(handoff), encoding="utf-8")
        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError, "schema_version must be 2"
        ):
            GRAPHITE._load_handoff(path)

    def test_execute_runs_one_exact_transport_and_emits_publisher_handoff(self) -> None:
        plan = self.plan()
        output = Path(self.temporary.name) / "handoff.json"
        receipt_root = Path(self.temporary.name) / "receipts"
        completed = subprocess.CompletedProcess([], 0, "submitted\n", "")
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=plan),
            mock.patch.object(
                GRAPHITE, "prepare_receipt_store", return_value=receipt_root
            ),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ) as transaction_lock,
            mock.patch.object(GRAPHITE, "_run", return_value=completed) as run,
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[self.stored()]),
        ):
            result = GRAPHITE.execute(plan, output)

        self.assertEqual(result["status"], "transport-complete-repair-required")
        run.assert_called_once_with(
            [
                "gt",
                "submit",
                "--no-stack",
                "--draft",
                "--no-edit",
                "--no-ai",
                "--no-interactive",
            ],
            cwd=self.root,
            timeout=GRAPHITE.MUTATION_TIMEOUT_SECONDS,
        )
        transaction_lock.assert_called_once_with(
            receipt_root,
            repository=self.repository,
            base="main",
            head="acme:feature",
            head_owner="acme",
            head_repository=self.repository,
        )
        handoff = result["pull_requests"][0]
        self.assertEqual(handoff["pr"], 42)
        self.assertEqual(len(handoff["publisher_commands"]), 1)
        command = handoff["publisher_commands"][0]
        self.assertIn("--body-template", command)
        self.assertIn("--expected-title-sha256", command)
        self.assertEqual(command[command.index("--review-mode") + 1], "not-required")
        self.assertEqual(command[command.index("--selected-specialists") + 1], "[]")
        self.assertNotIn("--review-bundle", command)
        self.assertNotIn("gh", command)
        stored = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(stored["content_sha256"], result["content_sha256"])
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)

    def test_required_handoff_preserves_review_profile_and_candidate_digest(
        self,
    ) -> None:
        with mock.patch.object(
            GRAPHITE,
            "build_publication_candidate",
            return_value=mock.Mock(content_sha256="9" * 64),
        ) as build_candidate:
            item = self.required_item()

        command = item["publisher_commands"][0]
        self.assertEqual(
            command[command.index("--review-input") + 1], str(self.review_input)
        )
        self.assertEqual(command[command.index("--review-mode") + 1], "required")
        self.assertEqual(
            command[command.index("--review-bundle") + 1],
            item["target_review_bundle"],
        )
        self.assertEqual(
            command[command.index("--selected-specialists") + 1],
            '["security"]',
        )
        self.assertEqual(item["target_publication_candidate_sha256"], "9" * 64)
        build_candidate.assert_called_once()
        arguments = build_candidate.call_args.kwargs
        self.assertEqual(arguments["operation"], "update-text")
        self.assertEqual(arguments["review_mode"], "required")
        self.assertEqual(arguments["selected_specialists"], ["security"])

        bypass = list(command)
        bundle_index = bypass.index("--review-bundle")
        del bypass[bundle_index : bundle_index + 2]
        with self.assertRaisesRegex(
            GRAPHITE.GraphiteTransportError, "canonical target"
        ):
            GRAPHITE._repair_commands({**item, "publisher_commands": [bypass]})

    def test_required_audit_accepts_only_exact_canonical_v3_review(self) -> None:
        item = self.required_item()
        exact = self.audit_for(item)
        self.assertTrue(GRAPHITE._audit_matches_target(exact, item))

        cases = {
            "legacy-v2": {
                **exact,
                "review": {"state": "legacy-unrecorded"},
            },
            "reconciliation": {
                **exact,
                "provenance": "reconciled-unreceipted",
                "review": {"state": "unwitnessed-reconciliation"},
            },
            "v3-not-required": {
                **exact,
                "review": {
                    **exact["review"],
                    "mode": "not-required",
                    "observation": None,
                },
            },
            "different-candidate": {
                **exact,
                "review": {
                    **exact["review"],
                    "publication_candidate_sha256": "0" * 64,
                },
            },
            "missing-observation": {
                **exact,
                "review": {**exact["review"], "observation": None},
            },
        }
        for label, audit in cases.items():
            with self.subTest(label=label):
                self.assertFalse(GRAPHITE._audit_matches_target(audit, item))

    def test_matching_live_target_is_not_upgraded_without_a_transition(
        self,
    ) -> None:
        item = self.required_item(body="PR 42\n")
        self.assertEqual(item["publisher_commands"], [])
        self.assertNotIn("no_transition_reconcile_command", item)
        handoff = {
            "repository_root": str(self.root),
            "content_sha256": "d" * 64,
            "pull_requests": [item],
        }
        legacy = {
            **self.audit_for(item),
            "review": {"state": "legacy-unrecorded"},
        }
        with mock.patch.object(
            GRAPHITE, "_run_json_command", return_value=legacy
        ) as run:
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError, "exact handoff target"
            ):
                self.repair(
                    handoff, Path(self.temporary.name) / "repair-no-upgrade.json"
                )
        run.assert_called_once_with(
            item["final_audit_command"], cwd=self.root, operation="audit"
        )

    def test_matching_live_target_accepts_existing_exact_required_receipt(
        self,
    ) -> None:
        item = self.required_item(body="PR 42\n")
        handoff = {
            "repository_root": str(self.root),
            "content_sha256": "d" * 64,
            "pull_requests": [item],
        }
        exact = self.audit_for(item)
        with mock.patch.object(
            GRAPHITE, "_run_json_command", return_value=exact
        ) as run:
            result = self.repair(
                handoff, Path(self.temporary.name) / "repair-exact.json"
            )
        self.assertEqual(result["status"], "canonical-repair-complete")
        self.assertEqual(result["pull_requests"][0]["publisher_result_sha256"], [])
        run.assert_called_once()

    def test_checkpoint_cannot_rebind_the_review_candidate(self) -> None:
        item = self.required_item(body="PR 42\n")
        handoff = {
            "repository_root": str(self.root),
            "content_sha256": "d" * 64,
            "pull_requests": [item],
        }
        exact = self.audit_for(item)
        output = Path(self.temporary.name) / "repair-checkpoint.json"
        with mock.patch.object(GRAPHITE, "_run_json_command", return_value=exact):
            self.repair(handoff, output)

        checkpoint_path = output.with_name(f".{output.name}.checkpoint.json")
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        checkpoint["completed"][0]["target_publication_candidate_sha256"] = "0" * 64
        GRAPHITE._write_private_json(checkpoint_path, checkpoint)
        with (
            mock.patch.object(GRAPHITE, "_run_json_command", return_value=exact),
            self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "checkpointed PR"),
        ):
            self.repair(handoff, output)

    def test_existing_ready_pr_is_never_drafted_by_handoff(self) -> None:
        body = Path(self.temporary.name) / "existing.md"
        body.write_text("Canonical body\n", encoding="utf-8")
        candidate = {
            **self.candidate,
            "body_source": {"mode": "file", "path": str(body)},
            "review_input_pr": 42,
        }
        preimage = {
            "number": 42,
            "url": "https://github.com/acme/app/pull/42",
            "title_sha256": "1" * 64,
            "body_sha256": "2" * 64,
            "is_draft": False,
        }
        handoff = GRAPHITE._handoff_entry(
            candidate,
            preimage,
            self.stored(body="Old body\n", draft=False),
            self.repository,
        )
        commands = handoff["publisher_commands"]
        self.assertEqual(len(commands), 1)
        self.assertEqual(
            commands[0][commands[0].index("--expected-state") + 1], "ready"
        )
        self.assertNotIn("ready", commands[0][:3])

    def test_already_exact_ready_target_binds_mark_ready_candidate(self) -> None:
        body = Path(self.temporary.name) / "existing-ready.md"
        body.write_text("Canonical body\n", encoding="utf-8")
        candidate = {
            **self.candidate,
            "body_source": {"mode": "file", "path": str(body)},
            "review_input_pr": 42,
        }
        preimage = {
            "number": 42,
            "url": "https://github.com/acme/app/pull/42",
            "title_sha256": "1" * 64,
            "body_sha256": "2" * 64,
            "is_draft": False,
        }
        with mock.patch.object(
            GRAPHITE,
            "build_publication_candidate",
            return_value=mock.Mock(content_sha256="8" * 64),
        ) as build_candidate:
            handoff = GRAPHITE._handoff_entry(
                candidate,
                preimage,
                self.stored(body="Canonical body\n", draft=False),
                self.repository,
            )

        self.assertEqual(handoff["publisher_commands"], [])
        self.assertEqual(build_candidate.call_args.kwargs["operation"], "mark-ready")
        self.assertEqual(
            build_candidate.call_args.kwargs["body_source_kind"], "stored-body"
        )

    def test_existing_ready_pr_drafted_by_transport_is_restored_and_audited(
        self,
    ) -> None:
        body = Path(self.temporary.name) / "existing.md"
        body.write_text("Canonical body\n", encoding="utf-8")
        candidate = {
            **self.candidate,
            "body_source": {"mode": "file", "path": str(body)},
            "review_input_pr": 42,
        }
        preimage = {
            "number": 42,
            "url": "https://github.com/acme/app/pull/42",
            "title_sha256": "1" * 64,
            "body_sha256": "2" * 64,
            "is_draft": False,
        }
        item = GRAPHITE._handoff_entry(
            candidate,
            preimage,
            self.stored(body="Old body\n", draft=True),
            self.repository,
        )
        self.assertTrue(item["is_draft"])
        self.assertFalse(item["target_is_draft"])
        self.assertEqual(
            [command[2] for command in item["publisher_commands"]],
            ["text", "ready"],
        )
        handoff = {
            "schema_version": GRAPHITE.SCHEMA_VERSION,
            "repository_root": str(self.root),
            "pull_requests": [item],
            "content_sha256": "d" * 64,
        }
        output = Path(self.temporary.name) / "repair.json"
        final_audit = self.audit_for(item)
        calls = iter(
            [
                {"status": "unavailable"},
                {"status": "updated"},
                {"status": "ready"},
                final_audit,
            ]
        )
        with mock.patch.object(
            GRAPHITE,
            "_run_json_command",
            side_effect=lambda *_args, **_kwargs: next(calls),
        ):
            result = self.repair(handoff, output)

        self.assertEqual(result["status"], "canonical-repair-complete")
        self.assertFalse(result["pull_requests"][0]["target_is_draft"])
        self.assertEqual(
            result["pull_requests"][0]["audit"]["final"]["is_draft"], False
        )

    def test_ready_restoration_targets_the_final_mark_ready_candidate(self) -> None:
        body = Path(self.temporary.name) / "existing-crlf.md"
        body.write_bytes(b"Canonical body\r\n")
        candidate = {
            **self.candidate,
            "body_source": {"mode": "file", "path": str(body)},
            "review_input_pr": 42,
        }
        preimage = {
            "number": 42,
            "url": "https://github.com/acme/app/pull/42",
            "title_sha256": "1" * 64,
            "body_sha256": "2" * 64,
            "is_draft": False,
        }
        with mock.patch.object(
            GRAPHITE,
            "build_publication_candidate",
            return_value=mock.Mock(content_sha256="8" * 64),
        ) as build_candidate:
            item = GRAPHITE._handoff_entry(
                candidate,
                preimage,
                self.stored(body="Old body\n", draft=True),
                self.repository,
            )

        self.assertEqual(
            [command[2] for command in item["publisher_commands"]],
            ["text", "ready"],
        )
        self.assertEqual(item["target_publication_candidate_sha256"], "8" * 64)
        arguments = build_candidate.call_args.kwargs
        self.assertEqual(arguments["operation"], "mark-ready")
        self.assertEqual(arguments["body_source_kind"], "stored-body")
        self.assertEqual(arguments["body_source_raw"], b"Canonical body\r\n")
        self.assertEqual(arguments["published_body"], "Canonical body\r\n")

    def test_plan_drift_stops_before_transport(self) -> None:
        plan = self.plan()
        drifted = {**plan, "content_sha256": "0" * 64}
        output = Path(self.temporary.name) / "handoff.json"
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=drifted),
            mock.patch.object(GRAPHITE, "_run") as run,
        ):
            with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "drifted"):
                GRAPHITE.execute(plan, output)
        run.assert_not_called()

    def test_partial_transport_writes_ambiguous_handoff_without_retry(self) -> None:
        plan = self.plan()
        output = Path(self.temporary.name) / "handoff.json"
        completed = subprocess.CompletedProcess([], 0, "submitted\n", "")
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=plan),
            mock.patch.object(GRAPHITE, "prepare_receipt_store"),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ),
            mock.patch.object(GRAPHITE, "_run", return_value=completed) as run,
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[]),
        ):
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError, "inspect the private handoff"
            ):
                GRAPHITE.execute(plan, output)
        self.assertEqual(run.call_count, 1)
        handoff = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(handoff["status"], "transport-ambiguous-inspection-required")
        self.assertEqual(len(handoff["failures"]), 1)

    def test_repair_executes_only_owned_publisher_commands_and_audits(self) -> None:
        plan = self.plan()
        transport_output = Path(self.temporary.name) / "handoff.json"
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=plan),
            mock.patch.object(GRAPHITE, "prepare_receipt_store"),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ),
            mock.patch.object(
                GRAPHITE,
                "_run",
                return_value=subprocess.CompletedProcess([], 0, "submitted\n", ""),
            ),
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[self.stored()]),
        ):
            handoff = GRAPHITE.execute(plan, transport_output)
        repair_output = Path(self.temporary.name) / "repair.json"
        publisher = json.dumps(
            {
                "status": "verified",
                "receipt_id": "receipt-one",
                "provenance": "canonical",
                "sequence": 1,
            }
        )
        audit = json.dumps(self.audit_for(handoff["pull_requests"][0]))
        with mock.patch.object(
            GRAPHITE,
            "_run",
            side_effect=[
                subprocess.CompletedProcess([], 0, json.dumps({"status": "drift"}), ""),
                subprocess.CompletedProcess([], 0, publisher, ""),
                subprocess.CompletedProcess([], 0, audit, ""),
            ],
        ) as run:
            result = self.repair(handoff, repair_output)
        self.assertEqual(result["status"], "canonical-repair-complete")
        self.assertEqual(run.call_count, 3)
        self.assertEqual(result["pull_requests"][0]["audit"]["provenance"], "canonical")

    def test_repair_rejects_latest_receipt_drift_after_older_match(self) -> None:
        plan = self.plan()
        transport_output = Path(self.temporary.name) / "handoff.json"
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=plan),
            mock.patch.object(GRAPHITE, "prepare_receipt_store"),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ),
            mock.patch.object(
                GRAPHITE,
                "_run",
                return_value=subprocess.CompletedProcess([], 0, "submitted\n", ""),
            ),
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[self.stored()]),
        ):
            handoff = GRAPHITE.execute(plan, transport_output)

        publisher = json.dumps(
            {
                "status": "verified",
                "receipt_id": "older-matching-receipt",
                "provenance": "canonical",
                "sequence": 3,
            }
        )
        latest_audit = json.dumps(
            {
                "status": "drift",
                "receipt_id": "authoritative-latest-receipt",
                "provenance": "canonical",
                "sequence": 4,
                "reason": (
                    "live PR state does not match the authoritative latest receipt"
                ),
            }
        )
        with mock.patch.object(
            GRAPHITE,
            "_run",
            side_effect=[
                subprocess.CompletedProcess([], 0, latest_audit, ""),
                subprocess.CompletedProcess([], 0, publisher, ""),
                subprocess.CompletedProcess([], 0, latest_audit, ""),
            ],
        ) as run:
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError,
                "audit did not verify the exact handoff target",
            ):
                self.repair(
                    handoff,
                    Path(self.temporary.name) / "repair.json",
                )

        self.assertEqual(run.call_count, 3)

    def test_two_pr_repair_resumes_after_first_checkpoint_without_duplicate_mutation(
        self,
    ) -> None:
        first = self.plan()
        transport_output = Path(self.temporary.name) / "handoff.json"
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=first),
            mock.patch.object(GRAPHITE, "prepare_receipt_store"),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ),
            mock.patch.object(
                GRAPHITE,
                "_run",
                return_value=subprocess.CompletedProcess([], 0, "submitted\n", ""),
            ),
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[self.stored()]),
        ):
            handoff = GRAPHITE.execute(first, transport_output)
        second = GRAPHITE._handoff_entry(
            self.candidate, None,
            {**self.stored(), "number": 43, "url": "https://github.com/acme/app/pull/43"},
            self.repository,
        )
        handoff["pull_requests"].append(second)
        unsigned = {
            key: value for key, value in handoff.items() if key != "content_sha256"
        }
        handoff["content_sha256"] = GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned))
        output = Path(self.temporary.name) / "repair.json"
        drift = {"status": "drift"}
        verified_one = self.audit_for(handoff["pull_requests"][0])
        verified_two = self.audit_for(
            handoff["pull_requests"][1], receipt_id="receipt-two"
        )
        publisher = {"status": "verified", "provenance": "canonical"}
        first_run = [
            drift,
            publisher,
            verified_one,
            drift,
            GRAPHITE.GraphiteTransportError("fail after first PR"),
        ]
        with mock.patch.object(
            GRAPHITE, "_run_json_command", side_effect=first_run
        ) as run:
            with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "fail after"):
                self.repair(handoff, output)
        self.assertEqual(run.call_count, 5)
        checkpoint = output.with_name(f".{output.name}.checkpoint.json")
        self.assertTrue(checkpoint.is_file())

        second_run = [verified_one, drift, publisher, verified_two]
        with mock.patch.object(
            GRAPHITE, "_run_json_command", side_effect=second_run
        ) as run:
            result = self.repair(handoff, output)
        self.assertEqual(result["status"], "canonical-repair-complete")
        self.assertEqual(run.call_count, 4)
        self.assertEqual([item["pr"] for item in result["pull_requests"]], [42, 43])

    def test_restart_checkpoints_exact_target_audit_without_replaying_publisher(
        self,
    ) -> None:
        plan = self.plan()
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=plan),
            mock.patch.object(GRAPHITE, "prepare_receipt_store"),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ),
            mock.patch.object(
                GRAPHITE,
                "_run",
                return_value=subprocess.CompletedProcess([], 0, "submitted\n", ""),
            ),
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[self.stored()]),
        ):
            handoff = GRAPHITE.execute(
                plan, Path(self.temporary.name) / "handoff-interrupted.json"
            )
        output = Path(self.temporary.name) / "repair-interrupted.json"
        verified = self.audit_for(handoff["pull_requests"][0])
        publisher = {"status": "verified", "provenance": "canonical"}
        with (
            mock.patch.object(
                GRAPHITE,
                "_run_json_command",
                side_effect=[{"status": "drift"}, publisher, verified],
            ),
            mock.patch.object(
                GRAPHITE,
                "_write_private_json",
                side_effect=GRAPHITE.GraphiteTransportError(
                    "interrupted before checkpoint persistence"
                ),
            ),
        ):
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError,
                "interrupted before checkpoint persistence",
            ):
                self.repair(handoff, output)

        with mock.patch.object(
            GRAPHITE, "_run_json_command", return_value=verified
        ) as restarted_run:
            result = self.repair(handoff, output)

        self.assertEqual(result["status"], "canonical-repair-complete")
        restarted_run.assert_called_once_with(
            handoff["pull_requests"][0]["final_audit_command"],
            cwd=Path(handoff["repository_root"]),
            operation="audit",
        )
        checkpoint_path = output.with_name(f".{output.name}.checkpoint.json")
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        self.assertEqual(checkpoint["completed"][0]["audit"], verified)
        self.assertEqual(checkpoint["completed"][0]["publisher_result_sha256"], [])
        self.assertEqual(
            checkpoint["completed"][0]["target_review_mode"],
            handoff["pull_requests"][0]["target_review_mode"],
        )
        self.assertEqual(
            checkpoint["completed"][0]["target_publication_candidate_sha256"],
            handoff["pull_requests"][0]["target_publication_candidate_sha256"],
        )

    def test_repair_rejects_newer_verified_receipt_for_a_different_body_target(
        self,
    ) -> None:
        plan = self.plan()
        with (
            mock.patch.object(GRAPHITE, "build_plan", return_value=plan),
            mock.patch.object(GRAPHITE, "prepare_receipt_store"),
            mock.patch.object(
                GRAPHITE, "creation_transaction_lock", return_value=nullcontext()
            ),
            mock.patch.object(
                GRAPHITE,
                "_run",
                return_value=subprocess.CompletedProcess([], 0, "submitted\n", ""),
            ),
            mock.patch.object(GRAPHITE, "_matching_prs", return_value=[self.stored()]),
        ):
            handoff = GRAPHITE.execute(
                plan, Path(self.temporary.name) / "handoff-race.json"
            )
        item = handoff["pull_requests"][0]
        newer = self.audit_for(item, receipt_id="newer", sequence=2)
        newer["final"] = {
            **newer["final"],
            "body_sha256": "f" * 64,
        }
        with mock.patch.object(GRAPHITE, "_run_json_command", return_value=newer):
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError, "exact handoff target"
            ):
                self.repair(handoff, Path(self.temporary.name) / "repair-race.json")

    def test_regenerated_commands_reach_the_intended_publication_consumer(self) -> None:
        source = Path(self.temporary.name) / "existing-body.md"
        source.write_text("Canonical body\n", encoding="utf-8")
        entry = {**self.candidate, "body_source": {"mode": "file", "path": str(source)}}
        for transport_body, operations in (("transport body\n", ["text", "ready"]), ("Canonical body\n", ["ready"])):
            with self.subTest(operations=operations):
                stored = self.stored(body=transport_body)
                preimage = {"is_draft": False}
                item = GRAPHITE._handoff_entry(entry, preimage, stored, self.repository)
                _, _, commands, _ = GRAPHITE._repair_commands(item)
                observations = [observe_publication(command) for command in commands]
                self.assertEqual([operation for operation, _ in observations], operations)
                for operation, arguments in observations:
                    self.assertEqual(arguments["expected"].repository, "acme/app")
                    self.assertEqual(arguments["expected"].pr_number, 42)
                    self.assertEqual(arguments["review_mode"], "not-required")
                    self.assertEqual(arguments["selected_specialists"], [])
                    self.assertEqual(arguments["review_input_path"], self.review_input)
                    if operation == "text":
                        self.assertEqual(arguments["title"], "feat: feature")
                        self.assertEqual(arguments["body_path"], source)
                        self.assertTrue(arguments["expected_draft"])

    def test_authorization_uses_one_frozen_snapshot_of_caller_data(self) -> None:
        unsigned = {"pull_requests": [{"pr": 42}]}
        digest = GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned))
        handoff = {**unsigned, "content_sha256": digest}
        canonical = GRAPHITE._canonical
        mutated = False

        def serialize_then_change_caller(value):
            nonlocal mutated
            raw = canonical(value)
            if not mutated:
                mutated = True
                handoff["pull_requests"][0]["pr"] = 43
            return raw

        with mock.patch.object(GRAPHITE, "_canonical", side_effect=serialize_then_change_caller):
            frozen = GRAPHITE._authorized_handoff(handoff, digest)
        self.assertEqual(frozen["pull_requests"][0]["pr"], 42)
        self.assertEqual(handoff["pull_requests"][0]["pr"], 43)

    def test_recomputed_handoff_cannot_replace_retained_authorization(self) -> None:
        item = self.required_item()
        unsigned = {"repository_root": str(self.root), "pull_requests": [item]}
        retained = GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned))
        handoff = json.loads(json.dumps(unsigned))
        handoff["pull_requests"][0]["publisher_commands"][0].extend(["--pr=43"])
        handoff["content_sha256"] = GRAPHITE._sha_bytes(GRAPHITE._canonical(handoff))
        with (
            mock.patch.object(GRAPHITE, "_run_json_command") as run,
            mock.patch.object(GRAPHITE, "_repair_checkpoint") as checkpoint,
        ):
            with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "retained authorization"):
                GRAPHITE.repair(
                    handoff, Path(self.temporary.name) / "tampered.json",
                    expected_handoff_sha256=retained,
                )
        run.assert_not_called()
        checkpoint.assert_not_called()

    def test_repair_refuses_command_drift_before_any_helper(self) -> None:
        for flag, replacement in (
            ("--repository", "other/app"), ("--pr", "43"),
            ("--base", "other"), ("--head-oid", "d" * 40),
            ("--expected-title-sha256", "e" * 64),
            ("--title", "unexpected title"), ("--body-template", "/other/body.md"),
            ("--review-input", "/other/review.json"),
        ):
            with self.subTest(flag=flag):
                item = self.required_item()
                command = item["publisher_commands"][0]
                command[command.index(flag) + 1] = replacement
                with mock.patch.object(GRAPHITE, "_run_json_command") as run:
                    with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "canonical target"):
                        self.repair(
                            {"repository_root": str(self.root), "pull_requests": [item]},
                            Path(self.temporary.name) / "drift.json",
                        )
                run.assert_not_called()

    def test_repair_refuses_parser_overrides_and_audit_retargeting(self) -> None:
        for suffix in (["--pr=43"], ["--pr", "43"], ["--review-mode=not-required"], ["--review-m", "not-required"]):
            for destination in ("publisher_commands", "final_audit_command"):
                with self.subTest(suffix=suffix, destination=destination):
                    item = self.required_item()
                    command = item[destination][0] if destination == "publisher_commands" else item[destination]
                    command.extend(suffix)
                    with mock.patch.object(GRAPHITE, "_run_json_command") as run:
                        with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "canonical target"):
                            self.repair(
                                {"repository_root": str(self.root), "pull_requests": [item]},
                                Path(self.temporary.name) / "override.json",
                            )
                    run.assert_not_called()

    def test_later_invalid_member_blocks_the_whole_command_inventory(self) -> None:
        first = self.required_item()
        second = json.loads(json.dumps(first))
        second["final_audit_command"].extend(["--pr=43"])
        with mock.patch.object(GRAPHITE, "_run_json_command") as run:
            with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "canonical target"):
                self.repair(
                    {"repository_root": str(self.root), "pull_requests": [first, second]},
                    Path(self.temporary.name) / "later.json",
                )
        run.assert_not_called()

    def test_pending_payload_drift_is_refused_before_publishing(self) -> None:
        for drift in ("body", "review-input", "candidate"):
            with self.subTest(drift=drift):
                item = self.required_item()
                with (
                    mock.patch.object(GRAPHITE, "_run_json_command", return_value={"status": "drift"}) as run,
                    mock.patch.object(GRAPHITE, "load_review_input", return_value=mock.Mock(content_sha256=("0" if drift == "review-input" else "c") * 64)),
                    mock.patch.object(GRAPHITE, "build_publication_candidate", return_value=mock.Mock(content_sha256=("0" if drift == "candidate" else "f") * 64)),
                ):
                    if drift == "body":
                        self.template.write_text("Different body", encoding="utf-8")
                    with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "drifted"):
                        self.repair(
                            {"repository_root": str(self.root), "pull_requests": [item]},
                            Path(self.temporary.name) / "payload.json",
                        )
                self.template.write_text("PR __PUBLISHING_REVIEWABLE_PRS_PR_NUMBER__\n", encoding="utf-8")
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.kwargs["operation"], "audit")

    def test_snapshot_preserves_real_manifest_and_candidate_identity(self) -> None:
        fixtures = importlib.import_module(
            "tests.plugins.mergecraft.writing-reviewable-pr-descriptions.test_review_input"
        )
        real_builder = importlib.import_module("required_review").build_candidate
        real_loader = importlib.import_module("change_navigation.review_input").load_review_input
        body = fixtures.DIFF
        raw = fixtures.manifest(body, title="feat: feature", pr_number=42)
        raw["head"]["ref"] = "acme:feature"
        raw["head"]["repository"] = "acme/app"
        raw = fixtures.reseal(raw)
        self.template.write_text(body, encoding="utf-8")
        self.review_input.write_text(json.dumps(raw), encoding="utf-8")
        entry = {
            **self.candidate,
            "body_source": {"mode": "file", "path": str(self.template)},
            "review_input_sha256": raw["content_sha256"],
        }
        with (
            mock.patch.object(GRAPHITE, "build_publication_candidate", real_builder),
            mock.patch.object(GRAPHITE, "load_review_input", real_loader),
        ):
            for mode in ("required", "not-required"):
                with self.subTest(mode=mode):
                    candidate = {
                        **entry, "review_mode": mode,
                        "review_bundle": str(Path(self.temporary.name) / "bundle") if mode == "required" else None,
                    }
                    item = GRAPHITE._handoff_entry(candidate, None, self.stored(), self.repository)
                    expected, typed, commands, _ = GRAPHITE._repair_commands(item)
                    with GRAPHITE._repair_payload_snapshot(item, expected, typed, commands) as frozen:
                        body_path = Path(frozen[0][frozen[0].index("--body-file") + 1])
                        self.assertEqual(body_path.read_text(), body)
                        review_path = Path(frozen[0][frozen[0].index("--review-input") + 1])
                        self.assertEqual(real_loader(review_path).content_sha256, raw["content_sha256"])

    def test_publisher_consumes_validated_snapshot_when_originals_change(self) -> None:
        item = self.required_item()
        original_body = self.template.read_bytes()
        original_review = self.review_input.read_bytes()
        snapshots = []
        calls = 0

        def run(command, *, cwd, operation):
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"status": "drift"}
            if operation == "publish":
                self.template.write_text("replaced body", encoding="utf-8")
                self.review_input.write_text("replaced review", encoding="utf-8")
                body_path = Path(command[command.index("--body-template") + 1])
                review_path = Path(command[command.index("--review-input") + 1])
                snapshots.extend([body_path, review_path])
                self.assertNotEqual(body_path, self.template)
                self.assertNotEqual(review_path, self.review_input)
                self.assertEqual(body_path.read_bytes(), original_body)
                self.assertEqual(review_path.read_bytes(), original_review)
                self.assertEqual(body_path.stat().st_mode & 0o777, 0o400)
                return {"status": "verified"}
            return self.audit_for(item)

        with mock.patch.object(GRAPHITE, "_run_json_command", side_effect=run):
            result = self.repair(
                {"repository_root": str(self.root), "pull_requests": [item]},
                Path(self.temporary.name) / "snapshot.json",
            )
        self.assertEqual(result["status"], "canonical-repair-complete")
        self.assertEqual(len(snapshots), 2)
        self.assertTrue(all(not path.exists() for path in snapshots))

    def test_converged_member_remains_resumable_without_source_files(self) -> None:
        item = self.required_item()
        self.template.unlink()
        self.review_input.unlink()
        with mock.patch.object(GRAPHITE, "_run_json_command", return_value=self.audit_for(item)) as run:
            result = self.repair(
                {"repository_root": str(self.root), "pull_requests": [item]},
                Path(self.temporary.name) / "already-converged.json",
            )
        self.assertEqual(result["status"], "canonical-repair-complete")
        run.assert_called_once_with(item["final_audit_command"], cwd=self.root, operation="audit")

    def test_repair_cli_requires_independently_retained_digest(self) -> None:
        with (
            mock.patch.object(sys, "argv", [str(SCRIPT), "repair", "--handoff", "/some/handoff.json", "--output", "/some/result.json"]),
            mock.patch.object(GRAPHITE, "_load_handoff") as load,
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as rejected:
                GRAPHITE.main()
        self.assertEqual(rejected.exception.code, 2)
        load.assert_not_called()

    def test_repair_refuses_an_extra_publisher_for_another_member(self) -> None:
        """A declared member cannot authorize a publisher for a different PR."""
        item = self.required_item()
        foreign = list(item["publisher_commands"][0])
        foreign[foreign.index("--pr") + 1] = "43"
        item["publisher_commands"].insert(0, foreign)
        unsigned = {"repository_root": str(self.root), "pull_requests": [item]}
        handoff = {**unsigned, "content_sha256": GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned))}
        with mock.patch.object(
            GRAPHITE, "_run_json_command",
            side_effect=[{"status": "drift"}, {}, {}, self.audit_for(item)],
        ) as run:
            with self.assertRaises(GRAPHITE.GraphiteTransportError):
                self.repair(handoff, Path(self.temporary.name) / "repair-extra.json")
        run.assert_not_called()

    def test_repair_rejects_unowned_command_without_execution(self) -> None:
        item = self.required_item()
        item["publisher_commands"] = [["sh", "-c", "unexpected"]]
        handoff = {"repository_root": str(self.root), "pull_requests": [item]}
        with mock.patch.object(GRAPHITE, "_run") as run:
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError, "canonical target"
            ):
                self.repair(handoff, Path(self.temporary.name) / "repair.json")
        run.assert_not_called()

    def test_publisher_output_rejects_duplicate_json_keys(self) -> None:
        command = [sys.executable, str(GRAPHITE.AUDIT), "audit"]
        duplicate = '{"status":"verified","status":"drift"}'
        with mock.patch.object(
            GRAPHITE,
            "_run",
            return_value=subprocess.CompletedProcess([], 0, duplicate, ""),
        ):
            with self.assertRaisesRegex(
                GRAPHITE.GraphiteTransportError, "duplicate JSON key"
            ):
                GRAPHITE._run_json_command(
                    command,
                    cwd=self.root,
                    operation="audit",
                )


class GraphitePrePushHookPlanTests(unittest.TestCase):
    """Real planner and executor checks with real Git and stand-in gt/GitHub."""

    def setUp(self) -> None:
        self.addCleanup(GRAPHITE._HOOK_SWITCH_VERIFIED.clear)
        GRAPHITE._HOOK_SWITCH_VERIFIED.clear()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.setup_home = self.base / "setup-home"
        self.setup_home.mkdir(mode=0o700)
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        (self.home / ".gitconfig").write_text("", encoding="utf-8")
        self.state_home = self.base / "state"
        self.state_home.mkdir(mode=0o700)
        self.repo = self.base / "repo"
        self.repo.mkdir(mode=0o700)

        iso_env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "HOME": str(self.setup_home),
            "XDG_CONFIG_HOME": str(self.setup_home / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
        }

        def plain_git(*args: str) -> str:
            return subprocess.run(
                ["/usr/bin/git", *args],
                cwd=self.repo,
                env=iso_env,
                text=True,
                capture_output=True,
                check=True,
            ).stdout.strip()

        plain_git("init", "-q", "-b", "main")
        (self.repo / "candidate.txt").write_text("1\n2\n3\n", encoding="utf-8")
        plain_git("add", "candidate.txt")
        plain_git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-q",
            "-m",
            "base",
        )
        self.base_oid = plain_git("rev-parse", "HEAD")
        plain_git("checkout", "-q", "-b", "feature")
        (self.repo / "candidate.txt").write_text(
            "a\nb\nc\nd\ne\nf\ng\nh\ni\n", encoding="utf-8"
        )
        plain_git("add", "candidate.txt")
        plain_git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-q",
            "-m",
            "feature",
        )
        self.head_oid = plain_git("rev-parse", "HEAD")
        plain_git("remote", "add", "origin", "https://github.com/acme/app.git")
        (self.repo / ".git").chmod(0o700)
        self._write_graphite_metadata()

        self.body_path = self.base / "body-template.md"
        self.body_template = self._candidate_body(GRAPHITE.PR_NUMBER_TOKEN)
        self.body_path.write_text(self.body_template, encoding="utf-8")
        self.review_input_path = self.base / "review-input.json"
        self._write_review_input()

        self.gt_submit_log = self.base / "gt-submit-started"
        self.fake_gt = self.base / "fake-gt"
        self.fake_gt.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "from pathlib import Path\n"
            "arguments = sys.argv[1:]\n"
            "if arguments == ['--version']:\n"
            "    print('1.8.6')\n"
            "elif arguments == ['repo', 'owner']:\n"
            "    print('acme')\n"
            "elif arguments == ['repo', 'name']:\n"
            "    print('app')\n"
            "elif arguments == ['repo', 'remote']:\n"
            "    print('origin')\n"
            "elif arguments == ['log', 'short']:\n"
            "    print('feature')\n"
            "elif arguments == ['trunk']:\n"
            "    print('main')\n"
            "elif arguments == ['submit', '--no-stack', '--draft', '--no-edit', "
            "'--no-ai', '--no-interactive']:\n"
            f"    Path({str(self.gt_submit_log)!r}).write_text('started\\n', encoding='utf-8')\n"
            "    print('submitted')\n"
            "else:\n"
            "    raise SystemExit(95)\n",
            encoding="utf-8",
        )
        self.fake_gt.chmod(0o700)
        self.handoff_path = self.base / "handoff.json"

    def _write_graphite_metadata(self) -> None:
        db = self.repo / ".git/.graphite_metadata.db"
        connection = sqlite3.connect(db)
        connection.executescript(
            'CREATE TABLE "branch_metadata" ('
            '"branch_name" text not null primary key,'
            '"parent_branch_name" text,'
            '"parent_branch_revision" text,'
            '"last_submitted_version" text,'
            '"state" text,'
            '"children" text,'
            '"branch_revision" text,'
            '"validation_result" text,'
            '"parent_head_revision" text);'
            'CREATE INDEX "idx_branch_metadata_parent" '
            'on "branch_metadata" ("parent_branch_name");'
            'CREATE TABLE "kysely_migration" ('
            '"name" varchar(255) not null primary key,'
            '"timestamp" varchar(255) not null);'
            'CREATE TABLE "kysely_migration_lock" ('
            '"id" varchar(255) not null primary key,'
            '"is_locked" integer default 0 not null);'
        )
        connection.executemany(
            "INSERT INTO kysely_migration(name, timestamp) VALUES (?, ?)",
            [
                ("20260211_initial_schema", "fixture"),
                ("20260212_add_validation_columns", "fixture"),
                ("20260220_add_parent_head_revision", "fixture"),
            ],
        )
        connection.execute(
            "INSERT INTO kysely_migration_lock(id, is_locked) VALUES (?, ?)",
            ("migration_lock", 0),
        )
        connection.executemany(
            "INSERT INTO branch_metadata("
            "branch_name, parent_branch_name, branch_revision, validation_result"
            ") VALUES (?, ?, ?, ?)",
            [
                ("main", None, self.base_oid, "TRUNK"),
                ("feature", "main", self.head_oid, "VALID"),
            ],
        )
        connection.commit()
        connection.close()
        db.chmod(0o600)

    @staticmethod
    def _candidate_body(pr_number: object) -> str:
        from change_navigation.categories import category_title

        anchor = GRAPHITE._sha_text("candidate.txt")
        impl_title = category_title("IMPL", 9, 3)
        summary = (
            '<picture><img alt="DIFF" src="https://img.shields.io/badge/DIFF-57606A'
            '?style=for-the-badge" height="16"></picture>&nbsp;'
            '<picture><img alt="IMPL: 9 additions, 3 deletions" '
            f'title="{impl_title}" '
            'src="https://img.shields.io/badge/IMPL-%2B9%20%E2%88%923-0969DA'
            '?style=flat" height="16"></picture> '
            '<picture><img alt="FILES: 1 touched" '
            'src="https://img.shields.io/badge/FILES-1-5F6B78?style=flat" '
            'height="16"></picture>'
        )
        category = (
            '<picture><img alt="IMPL: 9 additions, 3 deletions" '
            f'title="{impl_title}" '
            'src="https://img.shields.io/badge/IMPL-%2B9%20%E2%88%923-0969DA'
            '?style=flat" height="16"></picture> '
            '<picture><img alt="FILES: 1 implementation file" '
            'src="https://img.shields.io/badge/FILES-1-5F6B78?style=flat" '
            'height="16"></picture>'
        )
        atomic = (
            '<picture><img alt="9 additions, 3 deletions" '
            'title="9 additions, 3 deletions" '
            'src="https://img.shields.io/badge/%2B9-%E2%88%923-CF222E'
            '?style=flat&labelColor=1A7F37" height="16"></picture>'
        )
        return "\n".join(
            [
                "<details>",
                f"<summary>{summary}</summary>",
                "",
                f"- {category}",
                f"  - [`candidate.txt`](https://github.com/acme/app/pull/{pr_number}/files#diff-"
                f"{anchor}) {atomic}",
                "",
                "<sup>IMPL means non-test source and configuration. TEST means automated "
                "verification. DOC means reviewer and user documentation. GEN means generated "
                "artifacts. OTHER means files outside those categories.</sup>",
                "",
                "</details>",
                "",
                "## Summary",
                "- Exercise pre-push hook checks.",
                "",
            ]
        )

    def _write_review_input(self) -> None:
        from change_navigation import review_input as review_input_module

        document = {
            "version": review_input_module.VERSION,
            "repository": "acme/app",
            "pr_number": GRAPHITE.PR_NUMBER_TOKEN,
            "base": {"ref": "main", "oid": self.base_oid},
            "head": {
                "ref": "acme:feature",
                "oid": self.head_oid,
                "owner": "acme",
                "repository": "acme/app",
            },
            "candidate": {
                "title": "feat: feature",
                "body_sha256": GRAPHITE._sha_text(self.body_template),
            },
            "git_diff": [
                {
                    "source_path": None,
                    "target_path": "candidate.txt",
                    "operation": "modified",
                    "additions": 9,
                    "deletions": 3,
                    "binary": False,
                }
            ],
            "diff": [
                {
                    "category": "IMPL",
                    "operation": "ATOMIC",
                    "source_path": None,
                    "target_path": "candidate.txt",
                    "additions": 9,
                    "deletions": 3,
                }
            ],
            "stack": [],
            "baseline": {
                "mode": "new",
                "title_sha256": None,
                "body_sha256": None,
                "fragments": [],
            },
        }
        document["content_sha256"] = GRAPHITE._sha_bytes(GRAPHITE._canonical(document))
        self.review_input_path.write_text(json.dumps(document), encoding="utf-8")

    def _request(self) -> dict[str, object]:
        return {
            "schema_version": GRAPHITE.SCHEMA_VERSION,
            "repository": "acme/app",
            "repository_root": str(self.repo),
            "current_branch": "feature",
            "stack": [
                {
                    "base": "main",
                    "base_oid": self.base_oid,
                    "head": "acme:feature",
                    "head_oid": self.head_oid,
                    "head_owner": "acme",
                    "head_repository": "acme/app",
                    "title": "feat: feature",
                    "body_source": {"mode": "template", "path": str(self.body_path)},
                    "review_input": str(self.review_input_path),
                    "review_mode": "not-required",
                    "review_bundle": None,
                    "selected_specialists": [],
                }
            ],
        }

    def _stored_pr(self) -> dict[str, object]:
        return {
            "number": 42,
            "url": "https://github.com/acme/app/pull/42",
            "title": "feat: feature",
            "body": "Graphite draft transport\n",
            "baseRefName": "main",
            "baseRefOid": self.base_oid,
            "headRefName": "feature",
            "headRefOid": self.head_oid,
            "headRepositoryOwner": {"login": "acme"},
            "headRepository": {"nameWithOwner": "acme/app"},
            "isDraft": True,
            "state": "OPEN",
        }

    def _runtime_context(self, profile: str = "host-compatible"):
        original_bind = GRAPHITE._bind_executable

        def bind_with_stand_in_gt(
            arguments, root, *, profile=None, bindings=None
        ):
            if arguments and arguments[0] == "gt":
                return [str(self.fake_gt), *arguments[1:]]
            return original_bind(arguments, root, profile=profile, bindings=bindings)

        def fake_open_prs(_repository, _base, _head):
            return [self._stored_pr()] if self.gt_submit_log.exists() else []

        stack = GRAPHITE.ExitStack()
        stack.enter_context(chdir(self.repo))
        stack.enter_context(
            mock.patch.dict(
                os.environ,
                {
                    GRAPHITE.GIT_CONFIG_PROFILE_ENV: profile,
                    "HOME": str(self.home),
                    "XDG_CONFIG_HOME": str(self.home / "xdg"),
                    "XDG_STATE_HOME": str(self.state_home),
                },
            )
        )
        stack.enter_context(
            mock.patch.object(
                GRAPHITE, "_bind_executable", side_effect=bind_with_stand_in_gt
            )
        )
        stack.enter_context(
            mock.patch.object(GRAPHITE, "open_prs", side_effect=fake_open_prs)
        )
        return stack

    def test_execute_stops_when_pre_push_hook_added_after_planning(self) -> None:
        marker = self.base / "added-hook-ran"
        secret = "graphite-added-secret-5a2d1f"
        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
        self.assertEqual(plan.get("skipped_pre_push_hooks"), [])

        # Hook file added after planning (all Git versions).
        hook_file = self.repo / ".git/hooks/pre-push"
        hook_file.parent.mkdir(exist_ok=True)
        hook_file.write_text(
            f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
            encoding="utf-8",
        )
        hook_file.chmod(0o700)
        with self._runtime_context():
            with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                GRAPHITE.execute(plan, self.handoff_path)
        self.assertIn("pre-push (hook file)", str(raised.exception))
        self.assertIn("new plan", str(raised.exception).lower())
        self.assertNotIn(secret, str(raised.exception))
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())
        hook_file.unlink()

        # Configured hook added after planning.
        (self.home / ".gitconfig").write_text(
            '[hook "large files"]\n'
            f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
            "\tevent = pre-push\n",
            encoding="utf-8",
        )
        with self._runtime_context():
            with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                GRAPHITE.execute(plan, self.handoff_path)
        if host_git_switches_off_configured_hooks():
            self.assertIn(
                'pre-push (configured hook "large files", global configuration)',
                str(raised.exception),
            )
            self.assertIn("new plan", str(raised.exception).lower())
        else:
            self.assertIn(
                "Git was not shown to keep configured hooks switched off: pre-push",
                str(raised.exception),
            )
        self.assertNotIn(secret, str(raised.exception))
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())
        self.assertFalse(marker.exists())

    def test_execute_stops_when_hook_file_added_during_execute_before_last_check(
        self,
    ) -> None:
        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
        self.assertEqual(plan.get("skipped_pre_push_hooks"), [])
        marker = self.base / "late-hook-ran"
        hook_file = self.repo / ".git/hooks/pre-push"
        original_build_plan = GRAPHITE.build_plan
        added = False

        def add_hook_after_rebuild(request):
            nonlocal added
            rebuilt = original_build_plan(request)
            if not added:
                added = True
                hook_file.parent.mkdir(exist_ok=True)
                hook_file.write_text(
                    f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n",
                    encoding="utf-8",
                )
                hook_file.chmod(0o700)
            return rebuilt

        with self._runtime_context():
            with mock.patch.object(
                GRAPHITE, "build_plan", side_effect=add_hook_after_rebuild
            ):
                with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                    GRAPHITE.execute(plan, self.handoff_path)

        self.assertTrue(added)
        self.assertIn("pre-push (hook file)", str(raised.exception))
        self.assertIn("new plan", str(raised.exception).lower())
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())
        self.assertFalse(marker.exists())

    def test_execute_stops_without_handoff_when_configuration_is_refused_before_submit(
        self,
    ) -> None:
        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
        original_build_plan = GRAPHITE.build_plan
        changed = False
        inspected_after_change = False

        def refuse_configuration_after_rebuild(request):
            nonlocal changed
            rebuilt = original_build_plan(request)
            if not changed:
                changed = True
                with (self.repo / ".git/config").open(
                    "a", encoding="utf-8"
                ) as handle:
                    handle.write(
                        '\n[hook "late"]\n\tcommand = true\n\tevent = pre-push\n'
                    )
            return rebuilt

        def pull_request_already_at_planned_commits(_repository, _base, _head):
            nonlocal inspected_after_change
            # Without the stop, a pull request that already carries the planned
            # commits lets the run write a repairable handoff and return.
            if changed:
                inspected_after_change = True
                return [self._stored_pr()]
            return []

        with self._runtime_context():
            with (
                mock.patch.object(
                    GRAPHITE,
                    "build_plan",
                    side_effect=refuse_configuration_after_rebuild,
                ),
                mock.patch.object(
                    GRAPHITE,
                    "open_prs",
                    side_effect=pull_request_already_at_planned_commits,
                ),
            ):
                with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                    GRAPHITE.execute(plan, self.handoff_path)

        self.assertTrue(changed)
        self.assertFalse(inspected_after_change)
        self.assertIn(
            "unsafe repository Git configuration: hook.*.command",
            str(raised.exception),
        )
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())

    def test_execute_stops_when_pre_push_hook_removed_after_planning(self) -> None:
        hook_file = self.repo / ".git/hooks/pre-push"
        hook_file.parent.mkdir(exist_ok=True)
        hook_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        hook_file.chmod(0o700)
        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
        self.assertEqual(plan.get("skipped_pre_push_hooks"), ["pre-push (hook file)"])

        hook_file.unlink()
        with self._runtime_context():
            with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                GRAPHITE.execute(plan, self.handoff_path)
        self.assertIn("pre-push (hook file)", str(raised.exception))
        self.assertIn("new plan", str(raised.exception).lower())
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())

        if host_git_switches_off_configured_hooks():
            (self.home / ".gitconfig").write_text(
                '[hook "large files"]\n\tcommand = "true"\n\tevent = pre-push\n',
                encoding="utf-8",
            )
            with self._runtime_context():
                cfg_plan = GRAPHITE.build_plan(self._request())
            self.assertEqual(
                cfg_plan.get("skipped_pre_push_hooks"),
                ['pre-push (configured hook "large files", global configuration)'],
            )
            (self.home / ".gitconfig").write_text("", encoding="utf-8")
            with self._runtime_context():
                with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                    GRAPHITE.execute(cfg_plan, self.handoff_path)
            self.assertIn(
                'pre-push (configured hook "large files", global configuration)',
                str(raised.exception),
            )
            self.assertIn("new plan", str(raised.exception).lower())
            self.assertFalse(self.gt_submit_log.exists())
            self.assertFalse(self.handoff_path.exists())

    def test_execute_succeeds_when_listed_pre_push_hooks_are_unchanged(self) -> None:
        marker = self.base / "unchanged-hook-ran"
        secret = "graphite-unchanged-secret-4d9c7e"
        hooks = self.repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("pre-push", "post-checkout"):
            (hooks / name).write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            (hooks / name).chmod(0o700)
        expected = ["pre-push (hook file)"]
        if host_git_switches_off_configured_hooks():
            (self.home / ".gitconfig").write_text(
                '[hook "large files"]\n'
                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                "\tevent = pre-push\n",
                encoding="utf-8",
            )
            expected.insert(
                0, 'pre-push (configured hook "large files", global configuration)'
            )

        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
            self.assertEqual(plan.get("skipped_pre_push_hooks"), expected)
            self.assertNotIn(secret, json.dumps(plan))
            handoff = GRAPHITE.execute(plan, self.handoff_path)

        self.assertEqual(handoff["status"], "transport-complete-repair-required")
        self.assertTrue(self.gt_submit_log.exists())
        self.assertTrue(self.handoff_path.exists())
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, json.dumps(handoff))

    def test_unreadable_hooks_directory_stops_planning_and_execution(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root bypasses directory permission checks")
        hooks = self.repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        self.addCleanup(lambda: hooks.chmod(0o700) if hooks.exists() else None)

        # Searchable-but-not-listable hooks directory (mode 0100) still plans.
        hooks.chmod(0o100)
        with self._runtime_context():
            searchable_plan = GRAPHITE.build_plan(self._request())
        self.assertEqual(searchable_plan.get("skipped_pre_push_hooks"), [])

        # Unreadable hooks directory (mode 000) stops planning with reason and
        # no host path.
        hooks.chmod(0o000)
        with self._runtime_context():
            with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                GRAPHITE.build_plan(self._request())
        self.assertIn("permission denied", str(raised.exception).lower())
        self.assertNotIn(str(self.base), str(raised.exception))

        # Making hooks directory unreadable after planning stops execute before
        # starting `gt submit`.
        hooks.chmod(0o700)
        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
        hooks.chmod(0o000)
        with self._runtime_context():
            with self.assertRaises(GRAPHITE.GraphiteTransportError) as raised:
                GRAPHITE.execute(plan, self.handoff_path)
        self.assertIn("permission denied", str(raised.exception).lower())
        self.assertNotIn(str(self.base), str(raised.exception))
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())

    def test_missing_hooks_directory_and_dev_null_hooks_path_plan_with_empty_list(
        self,
    ) -> None:
        hooks = self.repo / ".git/hooks"
        if hooks.is_dir():
            shutil.rmtree(hooks)
        with self._runtime_context():
            missing_plan = GRAPHITE.build_plan(self._request())
        self.assertEqual(missing_plan.get("skipped_pre_push_hooks"), [])

        hooks.mkdir(mode=0o700)
        (hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (hooks / "pre-push").chmod(0o700)
        (self.home / ".gitconfig").write_text(
            "[core]\n\thooksPath = /dev/null\n", encoding="utf-8"
        )
        with self._runtime_context():
            devnull_plan = GRAPHITE.build_plan(self._request())
        self.assertEqual(devnull_plan.get("skipped_pre_push_hooks"), [])

    def test_plan_without_skipped_pre_push_hooks_or_with_invalid_value_is_refused(
        self,
    ) -> None:
        with self._runtime_context():
            plan = GRAPHITE.build_plan(self._request())
        unsigned = {
            key: value
            for key, value in plan.items()
            if key not in {"skipped_pre_push_hooks", "content_sha256"}
        }
        legacy = {
            **unsigned,
            "content_sha256": GRAPHITE._sha_bytes(GRAPHITE._canonical(unsigned)),
        }
        legacy_path = self.base / "legacy-plan.json"
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")

        with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "new plan"):
            GRAPHITE._load_plan(legacy_path)
        with self._runtime_context():
            with self.assertRaisesRegex(GRAPHITE.GraphiteTransportError, "new plan"):
                GRAPHITE.execute(legacy, self.handoff_path)
        self.assertFalse(self.gt_submit_log.exists())
        self.assertFalse(self.handoff_path.exists())

        for bad_value in (
            None,
            "pre-push (hook file)",
            [123],
            [""],
            ["pre-push (hook file)", "pre-push (hook file)"],
        ):
            with self.subTest(bad_value=bad_value):
                bad_unsigned = {**unsigned, "skipped_pre_push_hooks": bad_value}
                bad_plan = {
                    **bad_unsigned,
                    "content_sha256": GRAPHITE._sha_bytes(
                        GRAPHITE._canonical(bad_unsigned)
                    ),
                }
                bad_path = self.base / "bad-plan.json"
                bad_path.write_text(json.dumps(bad_plan), encoding="utf-8")
                with self.assertRaises(GRAPHITE.GraphiteTransportError):
                    GRAPHITE._load_plan(bad_path)
                with self._runtime_context():
                    with self.assertRaises(GRAPHITE.GraphiteTransportError):
                        GRAPHITE.execute(bad_plan, self.handoff_path)


if __name__ == "__main__":
    unittest.main()
