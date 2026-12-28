from __future__ import annotations

import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPOSITORY = Path(__file__).resolve().parents[4]
SKILL_ROOT = REPOSITORY / "plugins/versionkeeping/skills/using-persistent-git-worktrees"
VALIDATOR = SKILL_ROOT / "scripts" / "validate_worktree_target.py"


def load_validator_module():
    specification = importlib.util.spec_from_file_location("worktree_target", VALIDATOR)
    module = importlib.util.module_from_spec(specification)
    assert specification.loader is not None
    specification.loader.exec_module(module)
    return module


class ValidateWorktreeTargetTests(unittest.TestCase):
    _host_hook_capability: tuple[bool, tuple[str, ...]] | None = None

    @classmethod
    def _host_git_hook_switch_support(cls) -> tuple[bool, tuple[str, ...]]:
        if cls._host_hook_capability is not None:
            return cls._host_hook_capability
        module = load_validator_module()
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            root.chmod(0o700)
            repo = root / "probe"
            repo.mkdir(mode=0o700)
            empty_hooks = root / "empty-hooks"
            empty_hooks.mkdir(mode=0o700)
            base_env = {
                "HOME": str(root),
                "XDG_CONFIG_HOME": str(root / "xdg"),
                "PATH": "/usr/bin:/bin",
                "LANG": "C",
                "LC_ALL": "C",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
            }
            init = subprocess.run(
                ["/usr/bin/git", "init", "-q", str(repo)],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if init.returncode != 0:
                cls._host_hook_capability = (False, ())
                return cls._host_hook_capability
            base_cfg = (repo / ".git/config").read_bytes()
            marker = root / "marker"
            supported: list[str] = []
            for event in module.DISABLED_HOOK_EVENTS:
                if marker.exists():
                    marker.unlink()
                (repo / ".git/config").write_bytes(base_cfg)
                with (repo / ".git/config").open("a", encoding="utf-8") as handle:
                    handle.write(
                        f'\n[hook "probe"]\n'
                        f"\tevent = {event}\n"
                        f'\tcommand = "printf ok > {shlex.quote(str(marker))}"\n'
                        "\tenabled = true\n"
                        f'[hook "{event}"]\n'
                        "\tenabled = true\n"
                    )
                on = subprocess.run(
                    [
                        "/usr/bin/git",
                        "-c",
                        f"core.hooksPath={empty_hooks}",
                        "-C",
                        str(repo),
                        "hook",
                        "run",
                        event,
                    ],
                    env=base_env,
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    check=False,
                )
                if on.returncode != 0 or not marker.exists():
                    continue
                marker.unlink()
                off_env = {
                    **base_env,
                    "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": f"hook.{event}.enabled",
                    "GIT_CONFIG_VALUE_0": "false",
                }
                off = subprocess.run(
                    [
                        "/usr/bin/git",
                        "-c",
                        f"core.hooksPath={empty_hooks}",
                        "-C",
                        str(repo),
                        "hook",
                        "run",
                        event,
                    ],
                    env=off_env,
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    check=False,
                )
                if off.returncode == 0 and not marker.exists():
                    supported.append(event)
            required = {"post-checkout", "post-index-change", "reference-transaction", "pre-push"}
            cls._host_hook_capability = (
                required.issubset(supported),
                tuple(supported),
            )
            return cls._host_hook_capability

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name).resolve()
        self.clone = self.root / "project"
        self.clone.mkdir(mode=0o700)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_executable_git_configuration_classes_are_closed(self) -> None:
        module = load_validator_module()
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
        for event in module.DISABLED_HOOK_EVENTS:
            cases[f"hook.{event}.command"] = "hook.*.command"
            cases[f"hook.{event}.parallel"] = "hook.<event>.*"
            cases[f"HOOK.{event}.PARALLEL"] = "hook.<event>.*"
            cases[f"hook.{event.upper()}.parallel"] = "hook.<event>.*"
            cases[f"hook.{event}.event"] = "hook.<event>.*"
            cases[f"hook.{event}.timeout"] = "hook.<event>.*"
        for key, config_class in cases.items():
            with self.subTest(key=key):
                self.assertEqual(
                    module.unsafe_git_config_class(key),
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
            "hook.post-checkout.extra.parallel",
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
        for event in module.DISABLED_HOOK_EVENTS:
            benign_keys.extend(
                (f"hook.{event}.enabled", f"hook.{event}.jobs", f"hook.{event}")
            )
        for benign in benign_keys:
            with self.subTest(benign=benign):
                self.assertIsNone(module.unsafe_git_config_class(benign))

    def test_closed_environment_disables_implicit_signing(self) -> None:
        module = load_validator_module()
        environment = module.git_environment(self.root / "empty-hooks")
        closed = {
            environment[f"GIT_CONFIG_KEY_{index}"]: environment[
                f"GIT_CONFIG_VALUE_{index}"
            ]
            for index in range(int(environment["GIT_CONFIG_COUNT"]))
        }
        self.assertEqual(closed["push.gpgSign"], "false")
        self.assertEqual(closed["commit.gpgSign"], "false")
        self.assertEqual(closed["tag.gpgSign"], "false")

    def test_policy_bootstrap_never_executes_candidate_path_git(self) -> None:
        module = load_validator_module()
        subprocess.run(["/usr/bin/git", "init", "-q"], cwd=self.clone, check=True)
        candidate_bin = self.root / "candidate-bin"
        candidate_bin.mkdir()
        marker = self.root / "candidate-git-ran"
        fake_git = candidate_bin / "git"
        fake_git.write_text(
            "#!/bin/sh\n"
            f"printf 'executed\\n' >> {shlex.quote(str(marker))}\n"
            "exit 0\n",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        hooks = self.root / "empty-hooks"
        hooks.mkdir()

        git_dirs = module._resolve_clone_git_dirs(self.clone)
        with mock.patch.dict(os.environ, {"PATH": str(candidate_bin)}):
            module.establish_inert_git_policy(
                module.run_command,
                self.clone,
                hooks,
                git_dirs=git_dirs,
            )

        self.assertFalse(marker.exists())

    def run_validator(
        self,
        *,
        name: str = "feature",
        branch: str = "topic/feature",
        create: bool = False,
        existing_branch: bool = False,
    ):
        arguments = [
            sys.executable,
            str(VALIDATOR),
            "--main-clone",
            str(self.clone),
            "--name",
            name,
            "--branch",
            branch,
        ]
        if create:
            arguments.append("--create")
        if existing_branch:
            arguments.append("--existing-branch")
        return subprocess.run(
            arguments,
            check=False,
            capture_output=True,
            text=True,
        )

    def test_public_creation_in_owned_workspace_verifies_exact_branch(self) -> None:
        with tempfile.TemporaryDirectory(prefix="worktree-consumer-", dir=REPOSITORY) as scratch:
            clone = Path(scratch) / "project"
            isolated_env = self._isolated_git_env(Path(scratch) / "home")
            self._init_committed_clone(clone, env=isolated_env)
            result = subprocess.run(
                [sys.executable, str(VALIDATOR), "--main-clone", str(clone),
                 "--name", "feature", "--branch", "topic/feature", "--create"],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            receipt = json.loads(result.stdout)
            self.assertEqual(receipt["status"], "created")
            target = Path(scratch) / "project.wt" / "feature"
            self.assertEqual(receipt["worktree_path"], str(target))
            actual_branch = subprocess.check_output(
                ["/usr/bin/git", "-C", str(target), "symbolic-ref", "--short", "HEAD"],
                text=True,
                env=isolated_env,
                stdin=subprocess.DEVNULL,
            ).strip()
            self.assertEqual(actual_branch, "topic/feature")
            self.assertNotEqual(actual_branch, "topic/wrong-branch")

    def test_installed_worktree_import_does_not_need_source_checkout(self) -> None:
        with tempfile.TemporaryDirectory(dir=REPOSITORY, prefix="installed-worktree-") as scratch:
            installed = Path(scratch) / "scripts"
            installed.mkdir()
            for name in ("validate_worktree_target.py", "host_trust.py"):
                shutil.copyfile(VALIDATOR.with_name(name), installed / name)
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(installed / VALIDATOR.name), "--help"],
                cwd=scratch, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--main-clone", result.stdout)

    def test_returns_exact_sibling_target(self) -> None:
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stdout)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "valid")
        self.assertEqual(payload["worktree_root"], str(self.root / "project.wt"))
        self.assertEqual(
            payload["worktree_path"], str(self.root / "project.wt" / "feature")
        )
        self.assertEqual(payload["branch"], "topic/feature")

    def test_rejects_absolute_traversal_and_option_like_names(self) -> None:
        for name in ("/tmp/feature", "../feature", "nested/feature", "-feature"):
            with self.subTest(name=name):
                result = self.run_validator(name=name)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(json.loads(result.stdout)["status"], "blocked")

    def test_rejects_unsafe_branch_refs(self) -> None:
        for branch in (
            "/topic",
            "../topic",
            "-topic",
            "topic..other",
            "topic@{1}",
            "topic.lock",
            ".hidden/topic",
            "topic//other",
        ):
            with self.subTest(branch=branch):
                result = self.run_validator(branch=branch)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(json.loads(result.stdout)["status"], "blocked")

    def test_rejects_symlinked_clone_and_sibling_root(self) -> None:
        real_clone = self.root / "real-project"
        self.clone.rename(real_clone)
        self.clone.symlink_to(real_clone, target_is_directory=True)
        self.assertEqual(self.run_validator().returncode, 2)

        self.clone.unlink()
        real_clone.rename(self.clone)
        external = self.root / "external"
        external.mkdir()
        (self.root / "project.wt").symlink_to(external, target_is_directory=True)
        self.assertEqual(self.run_validator().returncode, 2)

    def test_rejects_symlinked_target_outside_sibling_root(self) -> None:
        sibling_root = self.root / "project.wt"
        sibling_root.mkdir()
        external = self.root / "external"
        external.mkdir()
        (sibling_root / "feature").symlink_to(external, target_is_directory=True)
        result = self.run_validator()
        self.assertEqual(result.returncode, 2)
        self.assertIn("symlink", json.loads(result.stdout)["reason"])

    def test_creation_rejects_root_replacement_after_receipt(self) -> None:
        module = load_validator_module()
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        sibling_root = self.root / "project.wt"
        sibling_root.mkdir(mode=0o700)
        external = self.root / "external"
        external.mkdir()
        sibling_root.rmdir()
        sibling_root.symlink_to(external, target_is_directory=True)
        calls = []

        def runner(*args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("Git must not run for a replaced root")

        with self.assertRaises(module.InvalidTarget):
            module.create_worktree(receipt, runner=runner)
        self.assertEqual(calls, [])

    def test_creation_rejects_boolean_or_float_receipt_schema(self) -> None:
        module = load_validator_module()
        for malformed in (True, 1.0):
            with self.subTest(malformed=malformed):
                receipt = module.validated_target(
                    self.clone, f"feature-{malformed}", "topic/feature"
                )
                receipt["schema_version"] = malformed
                with self.assertRaisesRegex(
                    module.InvalidTarget, "receipt schema is invalid"
                ):
                    module.create_worktree(receipt)

    def _init_minimal_git_dir(self, clone: Path) -> None:
        git_dir = clone / ".git"
        git_dir.mkdir(mode=0o700, exist_ok=True)
        (git_dir / "objects").mkdir(mode=0o700, exist_ok=True)
        (git_dir / "refs").mkdir(mode=0o700, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "config").write_text(
            "[core]\n\trepositoryformatversion = 0\n\tbare = false\n",
            encoding="utf-8",
        )
        (git_dir / "config").chmod(0o600)

    def test_creation_uses_one_guarded_git_flow_and_verifies_result(self) -> None:
        module = load_validator_module()
        self._init_minimal_git_dir(self.clone)
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        target = self.root / "project.wt" / "feature"
        resolved_git_dir = (self.clone / ".git").resolve()
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if "--is-bare-repository" in command:
                return subprocess.CompletedProcess(command, 0, "false\n", "")
            if "--git-common-dir" in command:
                return subprocess.CompletedProcess(command, 0, ".git\n", "")
            if "show-ref" in command:
                return subprocess.CompletedProcess(command, 1, "", "")
            if "worktree" in command and "add" in command:
                target.mkdir()
                return subprocess.CompletedProcess(command, 0, "created\n", "")
            if command[-2:] == ["list", "--porcelain"]:
                return subprocess.CompletedProcess(
                    command, 0, f"worktree {target}\nHEAD deadbeef\n", ""
                )
            if "symbolic-ref" in command:
                return subprocess.CompletedProcess(command, 0, "topic/feature\n", "")
            return subprocess.CompletedProcess(command, 0, "", "")

        with (
            mock.patch.dict(os.environ, {"GH_TOKEN": "secret"}),
            mock.patch.object(
                module,
                "_resolve_clone_git_dirs",
                wraps=module._resolve_clone_git_dirs,
            ) as resolve_spy,
        ):
            result = module.create_worktree(receipt, runner=runner)
        self.assertEqual(result["status"], "created")
        self.assertEqual(resolve_spy.call_count, 1)
        commands = [command for command, _ in calls]
        add_command = next(command for command in commands if "add" in command)
        self.assertEqual(
            add_command[3:],
            [
                "-C",
                str(self.clone),
                f"--git-dir={resolved_git_dir}",
                f"--work-tree={self.clone}",
                "worktree",
                "add",
                "-b",
                "topic/feature",
                "--",
                str(target),
            ],
        )
        self.assertTrue(add_command[2].startswith("core.hooksPath="))
        # Three configuration checks of three commands each (at the start,
        # before `git worktree add`, and before the post-creation commands)
        # plus show-ref, the hooks directory lookup for the skipped-hook
        # notice, worktree add, worktree list, status and symbolic-ref.
        self.assertEqual(len(commands), 15)
        add_index = commands.index(add_command)
        self.assertEqual(
            commands[3][3:8],
            [
                "-C",
                str(self.clone),
                f"--git-dir={resolved_git_dir}",
                f"--work-tree={self.clone}",
                "show-ref",
            ],
        )
        self.assertEqual(
            commands[add_index - 4][3:],
            [
                "-C",
                str(self.clone),
                f"--git-dir={resolved_git_dir}",
                f"--work-tree={self.clone}",
                "rev-parse",
                "--git-common-dir",
            ],
        )
        for first in (0, add_index - 3, add_index + 1):
            self.assertTrue(
                "config" in commands[first]
                and "--file" in commands[first]
                and "--no-includes" in commands[first]
            )
            self.assertFalse(
                any(arg.startswith(("--git-dir=", "--work-tree=")) for arg in commands[first])
            )
            self.assertEqual(
                commands[first + 1][3:],
                [
                    "-C",
                    str(self.clone),
                    f"--git-dir={resolved_git_dir}",
                    "rev-parse",
                    "--is-bare-repository",
                ],
            )
            self.assertEqual(
                commands[first + 2][3:],
                [
                    "-C",
                    str(self.clone),
                    f"--git-dir={resolved_git_dir}",
                    f"--work-tree={self.clone}",
                    "config",
                    "--null",
                    "--show-scope",
                    "--includes",
                    "--list",
                ],
            )
        self.assertEqual(
            commands[add_index + 4][3:],
            [
                "-C",
                str(self.clone),
                f"--git-dir={resolved_git_dir}",
                f"--work-tree={self.clone}",
                "worktree",
                "list",
                "--porcelain",
            ],
        )
        for post_cmd in (commands[add_index + 5], commands[add_index + 6]):
            self.assertEqual(post_cmd[3:5], ["-C", str(target)])
            self.assertFalse(
                any(arg.startswith(("--git-dir=", "--work-tree=")) for arg in post_cmd)
            )
        for _, options in calls:
            self.assertIs(options["stdin"], subprocess.DEVNULL)
            self.assertEqual(options["timeout"], module.GIT_TIMEOUT_SECONDS)
            self.assertEqual(options["env"]["GIT_TERMINAL_PROMPT"], "0")
            self.assertNotIn("GH_TOKEN", options["env"])
            closed = {
                options["env"][f"GIT_CONFIG_KEY_{index}"]: options["env"][
                    f"GIT_CONFIG_VALUE_{index}"
                ]
                for index in range(int(options["env"]["GIT_CONFIG_COUNT"]))
            }
            for event in module.DISABLED_HOOK_EVENTS:
                self.assertEqual(closed.get(f"hook.{event}.enabled"), "false")

    def test_unrelated_runtime_sibling_preserves_completed_creation(self) -> None:
        module = load_validator_module()
        self._init_minimal_git_dir(self.clone)
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        # Git effects are inert; selection, binding, checks and result handling
        # execute normally. This does not prove a live Git worktree operation.
        with tempfile.TemporaryDirectory(dir=REPOSITORY.parent) as runtime_dir:
            runtime = Path(runtime_dir)
            selected_git = runtime / "git"
            selected_git.write_text("#!/bin/sh\nexit 0\n")
            selected_git.chmod(0o700)
            calls = []

            def runner(command, **kwargs):
                calls.append(command)
                self.assertEqual(command[0], str(selected_git))
                if "--is-bare-repository" in command:
                    return subprocess.CompletedProcess(command, 0, "false\n", "")
                if "show-ref" in command:
                    return subprocess.CompletedProcess(command, 1, "", "")
                if "worktree" in command and "add" in command:
                    Path(receipt["worktree_path"]).mkdir()
                    (runtime / "unrelated-entry").mkdir()
                output = (f"worktree {receipt['worktree_path']}\n"
                          if "--porcelain" in command else
                          "topic/feature\n" if "symbolic-ref" in command else "")
                return subprocess.CompletedProcess(command, 0, output, "")

            with mock.patch.object(module, "TRUSTED_GIT_EXECUTABLE", selected_git):
                result = module.create_worktree(receipt, runner=runner)
        self.assertEqual(result["status"], "created", result)
        self.assertEqual(sum("add" in command for command in calls), 1)
        self.assertEqual(result["branch"], "topic/feature")
        with self.assertRaises(AssertionError):
            self.assertEqual(result["status"], "unknown")

    def test_runtime_drift_before_execution_blocks_without_running_git(self) -> None:
        module = load_validator_module()
        self._init_minimal_git_dir(self.clone)
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        runner = mock.Mock()
        with mock.patch.object(
            module, "recheck_host_executable", side_effect=module.HostTrustError("changed")
        ):
            with self.assertRaisesRegex(module.InvalidTarget, "changed before execution"):
                module.create_worktree(receipt, runner=runner)
        runner.assert_not_called()

    def test_runtime_drift_after_mutation_is_unknown(self) -> None:
        module = load_validator_module()
        self._init_minimal_git_dir(self.clone)
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        mutated = False
        original = module.recheck_host_executable

        def check(runtime):
            if mutated:
                raise module.HostTrustError("changed")
            original(runtime)

        def runner(command, **kwargs):
            nonlocal mutated
            if "--is-bare-repository" in command:
                return subprocess.CompletedProcess(command, 0, "false\n", "")
            if "show-ref" in command:
                return subprocess.CompletedProcess(command, 1, "", "")
            if "worktree" in command and "add" in command:
                mutated = True
                Path(receipt["worktree_path"]).mkdir()
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(module, "recheck_host_executable", side_effect=check):
            result = module.create_worktree(receipt, runner=runner)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("changed during execution", result["reason"])
        self.assertTrue(mutated)

    def test_failed_or_timed_out_mutation_is_unknown_without_a_target(self) -> None:
        module = load_validator_module()
        self._init_minimal_git_dir(self.clone)

        for outcome in ("failed", "timeout"):
            with self.subTest(outcome=outcome):
                receipt = module.validated_target(
                    self.clone, f"feature-{outcome}", f"topic/{outcome}"
                )

                def runner(command, **kwargs):
                    if "config" in command and "--list" in command:
                        return subprocess.CompletedProcess(command, 0, "", "")
                    if "--is-bare-repository" in command:
                        return subprocess.CompletedProcess(command, 0, "false\n", "")
                    if "show-ref" in command:
                        return subprocess.CompletedProcess(command, 1, "", "")
                    if outcome == "timeout":
                        raise subprocess.TimeoutExpired(
                            command, module.GIT_TIMEOUT_SECONDS
                        )
                    return subprocess.CompletedProcess(command, 1, "", "failed")

                result = module.create_worktree(receipt, runner=runner)
                self.assertEqual(result["status"], "unknown")
                self.assertFalse(Path(receipt["worktree_path"]).exists())

    def test_existing_branch_requires_and_verifies_exact_local_branch(self) -> None:
        module = load_validator_module()
        self._init_minimal_git_dir(self.clone)
        receipt = module.validated_target(self.clone, "feature", "topic/existing")
        target = Path(receipt["worktree_path"])
        commands = []

        def runner(command, **kwargs):
            commands.append(command)
            if "--is-bare-repository" in command:
                return subprocess.CompletedProcess(command, 0, "false\n", "")
            if "show-ref" in command:
                return subprocess.CompletedProcess(command, 0, "a" * 40 + "\n", "")
            if "worktree" in command and "add" in command:
                target.mkdir()
                return subprocess.CompletedProcess(command, 0, "created\n", "")
            if command[-2:] == ["list", "--porcelain"]:
                return subprocess.CompletedProcess(
                    command, 0, f"worktree {target}\nHEAD {'a' * 40}\n", ""
                )
            if "symbolic-ref" in command:
                return subprocess.CompletedProcess(command, 0, "topic/existing\n", "")
            return subprocess.CompletedProcess(command, 0, "", "")

        result = module.create_worktree(receipt, existing_branch=True, runner=runner)
        self.assertEqual(result["status"], "created")
        add_command = next(command for command in commands if "add" in command)
        self.assertNotIn("-b", add_command)

        absent_receipt = module.validated_target(self.clone, "other", "topic/tag-only")

        def absent_runner(command, **kwargs):
            if "config" in command and "--list" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if "--is-bare-repository" in command:
                return subprocess.CompletedProcess(command, 0, "false\n", "")
            return subprocess.CompletedProcess(command, 1, "", "")

        with self.assertRaises(module.InvalidTarget):
            module.create_worktree(
                absent_receipt, existing_branch=True, runner=absent_runner
            )

    def test_real_creation_suppresses_ambient_post_checkout_hook(self) -> None:
        self._init_committed_clone(self.clone)
        marker = self.root / "hook-ran"
        hook = self.clone / ".git/hooks/post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        os.chmod(hook, 0o755)

        result = self.run_validator(create=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "created")
        self.assertFalse(marker.exists())
        self.assertTrue((self.root / "project.wt/feature").is_dir())

    def test_creation_blocks_smudge_filter_before_checkout(self) -> None:
        for filter_name in ("attack", ""):
            with self.subTest(filter_name=filter_name):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    isolated_env = self._isolated_git_env(base / "home")
                    clone.mkdir(mode=0o700)
                    subprocess.run(
                        ["git", "init", str(clone)],
                        check=True,
                        capture_output=True,
                        env=isolated_env,
                    )
                    marker = base / "smudge-ran"
                    helper = base / "smudge-filter"
                    helper.write_text(f"#!/bin/sh\ntouch '{marker}'\ncat\n")
                    helper.chmod(0o700)
                    (clone / ".gitattributes").write_text(
                        f"tracked.txt filter={filter_name}\n"
                    )
                    (clone / "tracked.txt").write_text("tracked\n")
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(
                            f'[filter "{filter_name}"]\n\tsmudge = {helper}\n'
                        )
                    subprocess.run(
                        ["git", "-C", str(clone), "add", ".gitattributes", "tracked.txt"],
                        check=True,
                        capture_output=True,
                        env=isolated_env,
                    )
                    subprocess.run(
                        [
                            "git",
                            "-C",
                            str(clone),
                            "-c",
                            "user.name=Test",
                            "-c",
                            "user.email=test@example.com",
                            "commit",
                            "-m",
                            "test",
                        ],
                        check=True,
                        capture_output=True,
                        env=isolated_env,
                    )

                    result = subprocess.run(
                        [
                            sys.executable,
                            str(VALIDATOR),
                            "--main-clone",
                            str(clone),
                            "--name",
                            "feature",
                            "--branch",
                            "topic/feature",
                            "--create",
                        ],
                        check=False,
                        capture_output=True,
                        text=True,
                    )

                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], "blocked")
                    self.assertFalse(marker.exists())
                    self.assertFalse((base / "project.wt/feature").exists())

    def test_creation_does_not_run_configured_post_checkout_hook(self) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        self._init_committed_clone(self.clone)
        isolated_env = self._isolated_git_env(self.root / "isolated-home")
        marker = self.root / "named-hook-ran"
        secret = "named-hook-config-secret-605a46"
        subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
                "config",
                "hook.attack.command",
                f"touch '{marker}' # {secret}",
            ],
            check=True,
            capture_output=True,
            env=isolated_env,
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
                "config",
                "--add",
                "hook.attack.event",
                "post-checkout",
            ],
            check=True,
            capture_output=True,
            env=isolated_env,
        )

        result = self.run_validator(create=True)

        if honors_switch:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "created")
            self.assertTrue((self.root / "project.wt/feature").is_dir())
        else:
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "blocked")
            self.assertIn("hook.*.command", payload["reason"])
            self.assertFalse((self.root / "project.wt").exists())
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_mutation_failure_does_not_expose_config_value_from_git_stderr(
        self,
    ) -> None:
        isolated_env = self._isolated_git_env(self.root / "isolated-home")
        self._init_committed_clone(self.clone, env=isolated_env)
        secret = "inert-config-secret-c74dbd"
        subprocess.run(
            [
                "/usr/bin/git",
                "-C",
                str(self.clone),
                "config",
                "checkout.workers",
                secret,
            ],
            check=True,
            capture_output=True,
            env=isolated_env,
            stdin=subprocess.DEVNULL,
        )

        result = self.run_validator(create=True)

        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "unknown")
        self.assertNotIn("stderr", payload)
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_creation_blocks_merge_tool_command_without_exposing_its_value(self) -> None:
        isolated_env = self._isolated_git_env(self.root / "isolated-home")
        self._init_committed_clone(self.clone, env=isolated_env)
        marker = self.root / "merge-tool-ran"
        secret = "config-value-secret-7f70f8"
        command = f"touch '{marker}' # {secret}"
        subprocess.run(
            [
                "/usr/bin/git",
                "-C",
                str(self.clone),
                "config",
                "mergetool.attack.cmd",
                command,
            ],
            check=True,
            capture_output=True,
            env=isolated_env,
            stdin=subprocess.DEVNULL,
        )

        result = self.run_validator(create=True)

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "blocked")
        self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertFalse(marker.exists())
        self.assertFalse((self.root / "project.wt").exists())

    def test_creation_rejects_insecure_sibling_parent(self) -> None:
        module = load_validator_module()
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        self.root.chmod(0o777)
        try:
            with self.assertRaises(module.InvalidTarget):
                module.create_worktree(receipt)
        finally:
            self.root.chmod(0o700)

    @staticmethod
    def _isolated_git_env(
        home: Path, base: dict[str, str] | None = None
    ) -> dict[str, str]:
        source = os.environ if base is None else base
        env = {k: v for k, v in source.items() if not k.startswith("GIT_")}
        env.update(
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }
        )
        return env

    def _init_committed_clone(
        self,
        clone: Path,
        *,
        attributes: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        with tempfile.TemporaryDirectory() as isolated_home:
            git_env = (
                self._isolated_git_env(Path(isolated_home)) if env is None else env
            )
            clone.mkdir(mode=0o700, exist_ok=True)
            subprocess.run(
                ["/usr/bin/git", "init", "-q", "-b", "main", str(clone)],
                check=True,
                capture_output=True,
                env=git_env,
                stdin=subprocess.DEVNULL,
            )
            (clone / ".git").chmod(0o700)
            (clone / ".git/config").chmod(0o600)
            (clone / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            if attributes is not None:
                (clone / ".gitattributes").write_text(attributes, encoding="utf-8")
            subprocess.run(
                ["/usr/bin/git", "-C", str(clone), "add", "."],
                check=True,
                capture_output=True,
                env=git_env,
                stdin=subprocess.DEVNULL,
            )
            subprocess.run(
                [
                    "/usr/bin/git",
                    "-C",
                    str(clone),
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
                env=git_env,
                stdin=subprocess.DEVNULL,
            )

    def _run_validator_for(
        self,
        clone: Path,
        *,
        name: str = "feature",
        branch: str = "topic/feature",
        create: bool = True,
        existing_branch: bool = False,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        arguments = [
            sys.executable,
            str(VALIDATOR),
            "--main-clone",
            str(clone),
            "--name",
            name,
            "--branch",
            branch,
        ]
        if create:
            arguments.append("--create")
        if existing_branch:
            arguments.append("--existing-branch")
        return subprocess.run(
            arguments,
            check=False,
            capture_output=True,
            text=True,
            env=env,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )

    def _init_separate_gitdir_clone(
        self,
        clone: Path,
        git_dir: Path,
        gitfile_target: str,
        env: dict[str, str],
    ) -> None:
        clone.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(
            [
                "/usr/bin/git",
                "init",
                "-q",
                "-b",
                "main",
                f"--separate-git-dir={git_dir}",
                str(clone),
            ],
            check=True,
            capture_output=True,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        git_dir.chmod(0o700)
        (git_dir / "config").chmod(0o600)
        (clone / ".git").write_text(f"gitdir: {gitfile_target}\n", encoding="utf-8")
        (clone / "tracked.txt").write_text("tracked\n", encoding="utf-8")
        subprocess.run(
            ["/usr/bin/git", "-C", str(clone), "add", "tracked.txt"],
            check=True,
            capture_output=True,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                "/usr/bin/git",
                "-C",
                str(clone),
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
            env=env,
            stdin=subprocess.DEVNULL,
        )

    def _init_linked_worktree_of_bare(
        self, base: Path, env: dict[str, str]
    ) -> tuple[Path, Path]:
        seed = base / "seed"
        self._init_committed_clone(seed, env=env)
        bare = base / "bare.git"
        subprocess.run(
            ["/usr/bin/git", "init", "-q", "--bare", "-b", "main", str(bare)],
            check=True,
            capture_output=True,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        bare.chmod(0o700)
        (bare / "config").chmod(0o600)
        subprocess.run(
            ["/usr/bin/git", "-C", str(seed), "push", "-q", str(bare), "main:main"],
            check=True,
            capture_output=True,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        linked = base / "linked-of-bare"
        subprocess.run(
            [
                "/usr/bin/git",
                f"--git-dir={bare}",
                "worktree",
                "add",
                "-q",
                str(linked),
                "main",
            ],
            check=True,
            capture_output=True,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        linked.chmod(0o700)
        return bare, linked

    def test_repository_includes_are_refused_without_exposing_target(self) -> None:
        scenarios = (
            ("good-file", "plain", "regular"),
            ("missing-file", "plain", "missing"),
            ("valueless", "plain", "valueless"),
            ("subsection", "plain", "subsection"),
            ("uppercase-section", "plain", "uppercase"),
            ("include-if", "plain", "include-if"),
            ("beside-hooks-path", "plain", "beside-hooks-path"),
            ("plain-fifo", "plain", "fifo"),
            ("worktree-config-regular", "worktree-config", "regular"),
            ("worktree-config-fifo", "worktree-config", "fifo"),
            ("worktree-config-off-via-include-fifo", "worktree-off-via-include", "fifo"),
            ("symlink-dot-git-relative-regular", "symlink-dot-git", "regular"),
            ("symlink-dot-git-relative-fifo", "symlink-dot-git", "fifo"),
            ("symlink-config-regular", "symlink-config", "regular"),
            ("symlink-config-fifo", "symlink-config", "fifo"),
            ("gitfile-regular", "gitfile", "regular"),
            ("gitfile-fifo", "gitfile", "fifo"),
            ("gitfile-symlink-dir-regular", "gitfile-symlink-dir", "regular"),
            ("gitfile-symlink-dir-fifo", "gitfile-symlink-dir", "fifo"),
            ("linked-worktree-common-regular", "linked-common", "regular"),
            ("linked-worktree-common-fifo", "linked-common", "fifo"),
            ("linked-worktree-wt-config-regular", "linked-wt-config", "regular"),
            ("linked-worktree-wt-config-fifo", "linked-wt-config", "fifo"),
        )
        for label, layout, kind in scenarios:
            with self.subTest(scenario=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    env = self._isolated_git_env(base / "home")
                    secret_target = f"inc-target-secret-{label}"
                    secret_value = f"inc-value-secret-{label}"

                    if layout == "gitfile":
                        clone = base / "project"
                        git_dir = base / "separate-git-dir"
                        self._init_separate_gitdir_clone(
                            clone, git_dir, "../separate-git-dir", env
                        )
                        target_dir = git_dir
                        config_file = git_dir / "config"
                    elif layout == "gitfile-symlink-dir":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        real_parent = base / "real-parent"
                        real_parent.mkdir(mode=0o700)
                        real_git_dir = real_parent / "gitdir"
                        (clone / ".git").rename(real_git_dir)
                        link_parent = base / "link-parent"
                        link_parent.symlink_to(real_parent, target_is_directory=True)
                        (clone / ".git").write_text(
                            "gitdir: ../link-parent/gitdir\n", encoding="utf-8"
                        )
                        target_dir = real_git_dir
                        config_file = real_git_dir / "config"
                    elif layout == "symlink-dot-git":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        real_git_dir = base / "real-git-dir"
                        (clone / ".git").rename(real_git_dir)
                        (clone / ".git").symlink_to(
                            real_git_dir, target_is_directory=True
                        )
                        target_dir = real_git_dir
                        config_file = real_git_dir / "config"
                    elif layout == "symlink-config":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        ext_dir = base / "external-config"
                        ext_dir.mkdir(mode=0o700)
                        real_config = ext_dir / "repo.gitconfig"
                        (clone / ".git/config").rename(real_config)
                        (clone / ".git/config").symlink_to(real_config)
                        target_dir = clone / ".git"
                        config_file = real_config
                    elif layout in {"linked-common", "linked-wt-config"}:
                        main_clone = base / "main-clone"
                        self._init_committed_clone(main_clone, env=env)
                        created = self._run_validator_for(
                            main_clone,
                            name="linked",
                            branch="topic/linked",
                            env=env,
                            timeout=10,
                        )
                        self.assertEqual(
                            created.returncode, 0, created.stdout + created.stderr
                        )
                        clone = base / "main-clone.wt" / "linked"
                        clone.chmod(0o700)
                        if layout == "linked-common":
                            target_dir = main_clone / ".git"
                            config_file = main_clone / ".git/config"
                        else:
                            with (main_clone / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write("[extensions]\n\tworktreeConfig = true\n")
                            target_dir = main_clone / ".git/worktrees/linked"
                            config_file = target_dir / "config.worktree"
                    else:
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        target_dir = clone / ".git"
                        if layout == "worktree-config":
                            with (clone / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write("[extensions]\n\tworktreeConfig = true\n")
                            config_file = target_dir / "config.worktree"
                        elif layout == "worktree-off-via-include":
                            off_cfg = target_dir / "off.cfg"
                            off_cfg.write_text(
                                "[extensions]\n\tworktreeConfig = false\n",
                                encoding="utf-8",
                            )
                            off_cfg.chmod(0o600)
                            with (clone / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write(
                                    "[extensions]\n\tworktreeConfig = true\n"
                                    "[include]\n\tpath = off.cfg\n"
                                )
                            config_file = target_dir / "config.worktree"
                        else:
                            config_file = target_dir / "config"

                    if kind == "fifo":
                        inc_file = target_dir / f"{secret_target}.fifo"
                        os.mkfifo(inc_file, 0o600)
                        directive = f"[include]\n\tpath = {inc_file.name}\n"
                    elif kind == "missing":
                        directive = f"[include]\n\tpath = {secret_target}.cfg\n"
                    elif kind == "valueless":
                        directive = "[include]\n\tpath\n"
                    else:
                        inc_file = target_dir / f"{secret_target}.cfg"
                        inc_file.write_text(
                            f"[user]\n\tname = {secret_value}\n", encoding="utf-8"
                        )
                        inc_file.chmod(0o600)
                        if kind == "subsection":
                            directive = f'[include "sub"]\n\tpath = {inc_file.name}\n'
                        elif kind == "uppercase":
                            directive = f"[INCLUDE]\n\tPATH = {inc_file.name}\n"
                        elif kind == "include-if":
                            directive = (
                                f'[includeIf "onbranch:main"]\n\tpath = {inc_file.name}\n'
                            )
                        elif kind == "beside-hooks-path":
                            directive = (
                                f"[core]\n\thooksPath = {secret_value}\n"
                                f"[include]\n\tpath = {inc_file.name}\n"
                            )
                        else:
                            directive = f"[include]\n\tpath = {inc_file.name}\n"

                    with config_file.open("a", encoding="utf-8") as handle:
                        handle.write(directive)
                    config_file.chmod(0o600)

                    result = self._run_validator_for(
                        clone,
                        name="nested",
                        branch="topic/nested",
                        env=env,
                        timeout=10,
                    )
                    self.assertEqual(
                        result.returncode, 2, result.stdout + result.stderr
                    )
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertEqual(
                        payload["reason"], "unsafe Git configuration: include*.path"
                    )
                    self.assertFalse(
                        clone.with_name(f"{clone.name}.wt").exists()
                    )
                    combined = result.stdout + result.stderr
                    self.assertNotIn(secret_target, combined)
                    self.assertNotIn(secret_value, combined)

    def test_non_regular_or_broken_config_files_are_refused(self) -> None:
        cases = (
            ("config-fifo", "Git configuration file must be a regular file"),
            (
                "symlink-to-fifo-config",
                "Git configuration file must be a regular file",
            ),
            ("broken-symlink-config", "Git configuration preflight failed"),
            ("worktree-config-fifo", "Git configuration file must be a regular file"),
        )
        for scenario, expected_reason in cases:
            with self.subTest(scenario=scenario):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    env = self._isolated_git_env(base / "home")
                    clone = base / "project"
                    self._init_committed_clone(clone, env=env)
                    if scenario == "config-fifo":
                        (clone / ".git/config").unlink()
                        os.mkfifo(clone / ".git/config", 0o600)
                    elif scenario == "symlink-to-fifo-config":
                        fifo = base / "config.fifo"
                        os.mkfifo(fifo, 0o600)
                        (clone / ".git/config").unlink()
                        (clone / ".git/config").symlink_to(fifo)
                    elif scenario == "broken-symlink-config":
                        (clone / ".git/config").unlink()
                        (clone / ".git/config").symlink_to(base / "missing.gitconfig")
                    else:
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write("[extensions]\n\tworktreeConfig = true\n")
                        os.mkfifo(clone / ".git/config.worktree", 0o600)

                    result = self._run_validator_for(clone, env=env, timeout=10)
                    self.assertEqual(
                        result.returncode, 2, result.stdout + result.stderr
                    )
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertEqual(payload["reason"], expected_reason)
                    self.assertFalse((base / "project.wt").exists())

    def test_include_added_between_file_check_and_inventory_is_refused(self) -> None:
        module = load_validator_module()
        self._init_committed_clone(self.clone)
        inc = self.clone / ".git/late.cfg"
        inc.write_text("[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8")
        inc.chmod(0o600)
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        injected = False

        def runner(arguments, **options):
            nonlocal injected
            result = module.run_command(arguments, **options)
            if not injected and "--is-bare-repository" in arguments:
                injected = True
                with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
                    handle.write("[include]\n\tpath = late.cfg\n")
            return result

        with self.assertRaises(module.InvalidTarget) as raised:
            module.create_worktree(receipt, runner=runner)
        self.assertEqual(
            str(raised.exception), "unsafe Git configuration: include*.path"
        )
        self.assertTrue(injected)
        self.assertFalse((self.root / "project.wt/feature").exists())

    def test_creates_worktree_across_supported_clone_layouts(self) -> None:
        module = load_validator_module()
        layouts = (
            "worktree-config-off-with-include",
            "worktree-config-true-then-false-with-include",
            "worktree-config-false-with-malformed-worktree-config",
            "worktree-config-00-with-malformed-worktree-config",
            "worktree-config-00-with-include",
            "symlink-dot-git",
            "symlink-git-config",
            "gitdir-through-symlink-dir",
            "relative-gitdir",
            "linked-worktree",
            "linked-worktree-of-bare",
            "spaces-and-colon-path",
        )
        for layout in layouts:
            with self.subTest(layout=layout):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    env = self._isolated_git_env(base / "home")
                    if layout == "worktree-config-off-with-include":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        fifo = clone / ".git/unused.fifo"
                        os.mkfifo(fifo, 0o600)
                        (clone / ".git/config.worktree").write_text(
                            f"[include]\n\tpath = {fifo.name}\n", encoding="utf-8"
                        )
                    elif layout == "worktree-config-true-then-false-with-include":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write(
                                "[extensions]\n"
                                "\tworktreeConfig = true\n"
                                "\tworktreeConfig = false\n"
                            )
                        fifo = clone / ".git/unused.fifo"
                        os.mkfifo(fifo, 0o600)
                        (clone / ".git/config.worktree").write_text(
                            f"[include]\n\tpath = {fifo.name}\n", encoding="utf-8"
                        )
                    elif layout in (
                        "worktree-config-false-with-malformed-worktree-config",
                        "worktree-config-00-with-malformed-worktree-config",
                    ):
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        setting = (
                            "false"
                            if layout
                            == "worktree-config-false-with-malformed-worktree-config"
                            else "00"
                        )
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write(
                                f"[extensions]\n\tworktreeConfig = {setting}\n"
                            )
                        (clone / ".git/config.worktree").write_text(
                            "[broken\n", encoding="utf-8"
                        )
                    elif layout == "worktree-config-00-with-include":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write(
                                "[extensions]\n"
                                "\tworktreeConfig = true\n"
                                "\tworktreeConfig = 00\n"
                            )
                        fifo = clone / ".git/unused.fifo"
                        os.mkfifo(fifo, 0o600)
                        (clone / ".git/config.worktree").write_text(
                            f"[include]\n\tpath = {fifo.name}\n", encoding="utf-8"
                        )
                    elif layout == "symlink-dot-git":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        real_git_dir = base / "real-git-dir"
                        (clone / ".git").rename(real_git_dir)
                        (clone / ".git").symlink_to(
                            real_git_dir, target_is_directory=True
                        )
                        self.assertEqual(
                            module._resolve_clone_git_dirs(clone),
                            (real_git_dir.resolve(), real_git_dir.resolve()),
                        )
                    elif layout == "symlink-git-config":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        ext_dir = base / "external-config"
                        ext_dir.mkdir(mode=0o700)
                        real_config = ext_dir / "repo.gitconfig"
                        (clone / ".git/config").rename(real_config)
                        (clone / ".git/config").symlink_to(real_config)
                    elif layout == "gitdir-through-symlink-dir":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        real_parent = base / "real-parent"
                        real_parent.mkdir(mode=0o700)
                        real_git_dir = real_parent / "gitdir"
                        (clone / ".git").rename(real_git_dir)
                        link_parent = base / "link-parent"
                        link_parent.symlink_to(real_parent, target_is_directory=True)
                        (clone / ".git").write_text(
                            "gitdir: ../link-parent/gitdir\n", encoding="utf-8"
                        )
                    elif layout == "relative-gitdir":
                        clone = base / "project"
                        self._init_separate_gitdir_clone(
                            clone,
                            base / "separate-git-dir",
                            "../separate-git-dir",
                            env,
                        )
                    elif layout == "linked-worktree":
                        main_clone = base / "main-clone"
                        self._init_committed_clone(main_clone, env=env)
                        first = self._run_validator_for(
                            main_clone,
                            name="linked",
                            branch="topic/linked",
                            env=env,
                            timeout=10,
                        )
                        self.assertEqual(
                            first.returncode, 0, first.stdout + first.stderr
                        )
                        clone = base / "main-clone.wt" / "linked"
                        clone.chmod(0o700)
                    elif layout == "linked-worktree-of-bare":
                        _bare, clone = self._init_linked_worktree_of_bare(base, env)
                    else:
                        clone = base / "repo:with space "
                        self._init_committed_clone(clone, env=env)

                    result = self._run_validator_for(
                        clone,
                        name="feature",
                        branch="topic/feature",
                        env=env,
                        timeout=10,
                    )
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "created")
                    actual_branch = subprocess.check_output(
                        [
                            "/usr/bin/git",
                            "-C",
                            payload["worktree_path"],
                            "symbolic-ref",
                            "--short",
                            "HEAD",
                        ],
                        text=True,
                        env=env,
                        stdin=subprocess.DEVNULL,
                    ).strip()
                    self.assertEqual(actual_branch, "topic/feature")

    def test_worktree_config_invalid_boolean_and_local_include_precedence(self) -> None:
        fifo = object()
        cases = (
            (
                "invalid-bool-without-worktree-config",
                "[extensions]\n\tworktreeConfig = maybe\n",
                None,
                "Git configuration preflight failed",
            ),
            (
                "invalid-bool-with-benign-worktree-config",
                "[extensions]\n\tworktreeConfig = maybe\n",
                "[user]\n\tname = Example\n",
                "Git configuration preflight failed",
            ),
            (
                "invalid-bool-with-worktree-include",
                "[extensions]\n\tworktreeConfig = maybe\n",
                "[include]\n\tpath = extra.cfg\n",
                "Git configuration preflight failed",
            ),
            (
                "invalid-bool-with-worktree-fifo",
                "[extensions]\n\tworktreeConfig = maybe\n",
                fifo,
                "Git configuration preflight failed",
            ),
            (
                "invalid-bool-malformed-worktree",
                "[extensions]\n\tworktreeConfig = maybe\n",
                "[broken\n",
                "Git configuration preflight failed",
            ),
            (
                "00-then-true-malformed-worktree",
                "[extensions]\n\tworktreeConfig = 00\n\tworktreeConfig = true\n",
                "[broken\n",
                "Git configuration preflight failed",
            ),
            (
                "invalid-bool-with-local-include",
                "[extensions]\n\tworktreeConfig = maybe\n[include]\n\tpath = extra.cfg\n",
                None,
                "unsafe Git configuration: include*.path",
            ),
            (
                "00-with-local-include",
                "[extensions]\n\tworktreeConfig = 00\n[include]\n\tpath = extra.cfg\n",
                None,
                "unsafe Git configuration: include*.path",
            ),
        )
        for label, local_extra, worktree_content, expected_reason in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    env = self._isolated_git_env(base / "home")
                    clone = base / "project"
                    self._init_committed_clone(clone, env=env)
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(local_extra)
                    if worktree_content is fifo:
                        os.mkfifo(clone / ".git/config.worktree", 0o600)
                    elif worktree_content is not None:
                        (clone / ".git/config.worktree").write_text(
                            worktree_content, encoding="utf-8"
                        )
                    result = self._run_validator_for(clone, env=env, timeout=10)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertEqual(payload["reason"], expected_reason)
                    self.assertFalse((base / "project.wt").exists())

    def test_creates_worktree_when_caller_cwd_is_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            isolated_env = self._isolated_git_env(base / "home")
            clone = base / "project"
            self._init_committed_clone(clone, env=isolated_env)
            vanished = base / "vanished"
            vanished.mkdir(mode=0o700)
            launcher = (
                "import os, sys; "
                "os.chdir(sys.argv[1]); "
                "os.rmdir(sys.argv[1]); "
                "os.environ.pop('PYTHONPATH', None); "
                "os.execv(sys.executable, [sys.executable, *sys.argv[2:]])"
            )
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    launcher,
                    str(vanished),
                    str(VALIDATOR),
                    "--main-clone",
                    str(clone),
                    "--name",
                    "feature",
                    "--branch",
                    "topic/feature",
                    "--create",
                ],
                check=False,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "created")
            target = base / "project.wt" / "feature"
            self.assertEqual(payload["worktree_path"], str(target))
            self.assertTrue(target.is_dir())
            actual_branch = subprocess.check_output(
                [
                    "/usr/bin/git",
                    "-C",
                    str(target),
                    "symbolic-ref",
                    "--short",
                    "HEAD",
                ],
                text=True,
                env=isolated_env,
                stdin=subprocess.DEVNULL,
            ).strip()
            self.assertEqual(actual_branch, "topic/feature")

    def test_gitfile_two_spaces_and_outer_bare_repo_fallback_regressions(
        self,
    ) -> None:
        # Two spaces after `gitdir:` make the second space part of the target
        # path, matching Git.
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            env = self._isolated_git_env(base / "home")
            clone = base / "project"
            self._init_committed_clone(clone, env=env)
            spaced_git = clone / " real.git"
            plain_git = clone / "real.git"
            shutil.copytree(clone / ".git", spaced_git)
            (clone / ".git").rename(plain_git)
            (clone / ".git").write_text("gitdir:  real.git\n", encoding="utf-8")

            # Clean ` real.git` is used even while `real.git` has a FIFO include.
            plain_fifo = plain_git / "plain-unused.fifo"
            os.mkfifo(plain_fifo, 0o600)
            plain_base_cfg = (plain_git / "config").read_bytes()
            with (plain_git / "config").open("a", encoding="utf-8") as handle:
                handle.write(f"[include]\n\tpath = {plain_fifo.name}\n")

            with self.subTest(case="two-spaces-clean-target"):
                created = self._run_validator_for(
                    clone,
                    name="from-spaced",
                    branch="topic/from-spaced",
                    env=env,
                    timeout=10,
                )
                self.assertEqual(
                    created.returncode, 0, created.stdout + created.stderr
                )
                payload = json.loads(created.stdout)
                self.assertEqual(payload["status"], "created")
                listing = subprocess.check_output(
                    [
                        "/usr/bin/git",
                        f"--git-dir={spaced_git}",
                        "worktree",
                        "list",
                        "--porcelain",
                    ],
                    text=True,
                    env=env,
                    stdin=subprocess.DEVNULL,
                )
                self.assertIn(f"worktree {payload['worktree_path']}\n", listing)

            # Include in ` real.git` is refused at once even when `real.git` is clean.
            (plain_git / "config").write_bytes(plain_base_cfg)
            spaced_fifo = spaced_git / "spaced-secret.fifo"
            os.mkfifo(spaced_fifo, 0o600)
            with (spaced_git / "config").open("a", encoding="utf-8") as handle:
                handle.write(f"[include]\n\tpath = {spaced_fifo.name}\n")

            with self.subTest(case="two-spaces-fifo-include-refused"):
                refused = self._run_validator_for(
                    clone,
                    name="blocked-spaced",
                    branch="topic/blocked-spaced",
                    env=env,
                    timeout=10,
                )
                self.assertEqual(
                    refused.returncode, 2, refused.stdout + refused.stderr
                )
                payload = json.loads(refused.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"], "unsafe Git configuration: include*.path"
                )
                self.assertNotIn("spaced-secret", refused.stdout + refused.stderr)
                self.assertFalse((base / "project.wt/blocked-spaced").exists())

            for bad_prefix in ("gitdir:\treal.git\n", "gitdir:real.git\n"):
                with self.subTest(case=f"bad-prefix-{bad_prefix!r}"):
                    (clone / ".git").write_text(bad_prefix, encoding="utf-8")
                    bad = self._run_validator_for(
                        clone,
                        name="bad-prefix",
                        branch="topic/bad-prefix",
                        env=env,
                        timeout=10,
                    )
                    self.assertEqual(bad.returncode, 2, bad.stdout + bad.stderr)
                    payload = json.loads(bad.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertEqual(
                        payload["reason"],
                        "main clone must be a Git repository top-level directory",
                    )

        # Invalid `.git/HEAD` inside a directory that is also a bare repository
        # whose own config includes a FIFO is refused at once.
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            env = self._isolated_git_env(base / "home")
            clone = base / "project"
            clone.mkdir(mode=0o700)
            subprocess.run(
                ["/usr/bin/git", "init", "-q", "--bare", "-b", "main", str(clone)],
                check=True,
                capture_output=True,
                env=env,
                stdin=subprocess.DEVNULL,
            )
            outer_fifo = clone / "outer-fifo-secret.fifo"
            os.mkfifo(outer_fifo, 0o600)
            with (clone / "config").open("a", encoding="utf-8") as handle:
                handle.write(f"[include]\n\tpath = {outer_fifo.name}\n")

            inner_git = clone / ".git"
            inner_git.mkdir(mode=0o700)
            (inner_git / "objects").mkdir(mode=0o700)
            (inner_git / "refs").mkdir(mode=0o700)
            (inner_git / "HEAD").write_text("garbage\n", encoding="utf-8")
            (inner_git / "config").write_text(
                "[core]\n\trepositoryformatversion = 0\n\tbare = false\n",
                encoding="utf-8",
            )
            (inner_git / "config").chmod(0o600)

            with self.subTest(case="invalid-head-with-outer-bare-fifo"):
                result = self._run_validator_for(clone, env=env, timeout=10)
                self.assertEqual(
                    result.returncode, 2, result.stdout + result.stderr
                )
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "main clone must be a Git repository top-level directory",
                )
                self.assertNotIn("outer-fifo-secret", result.stdout + result.stderr)
                self.assertFalse((base / "project.wt").exists())

    def test_bare_main_clone_is_refused(self) -> None:
        cases = (
            "core-bare-in-config",
            "core-bare-in-worktree-config",
            "linked-worktree-of-bare-with-worktree-config",
        )
        for scenario in cases:
            with self.subTest(scenario=scenario):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    env = self._isolated_git_env(base / "home")
                    if scenario == "core-bare-in-config":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write("[core]\n\tbare = true\n")
                    elif scenario == "core-bare-in-worktree-config":
                        clone = base / "project"
                        self._init_committed_clone(clone, env=env)
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write("[extensions]\n\tworktreeConfig = true\n")
                        (clone / ".git/config.worktree").write_text(
                            "[core]\n\tbare = true\n", encoding="utf-8"
                        )
                    else:
                        bare, clone = self._init_linked_worktree_of_bare(base, env)
                        with (bare / "config").open("a", encoding="utf-8") as handle:
                            handle.write("[extensions]\n\tworktreeConfig = true\n")

                    result = self._run_validator_for(clone, env=env, timeout=10)
                    self.assertEqual(
                        result.returncode, 2, result.stdout + result.stderr
                    )
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertEqual(
                        payload["reason"], "main clone must not be a bare repository"
                    )
                    self.assertFalse(
                        clone.with_name(f"{clone.name}.wt").exists()
                    )

    def test_foreign_owned_git_entry_or_gitfile_target_is_refused(self) -> None:
        module = load_validator_module()
        real_lstat = Path.lstat
        cases = ("dot-git-dir", "dot-git-symlink", "dot-git-file", "gitfile-target-dir")
        for scenario in cases:
            with self.subTest(scenario=scenario):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    env = self._isolated_git_env(base / "home")
                    clone = base / "project"
                    if scenario == "dot-git-dir":
                        self._init_committed_clone(clone, env=env)
                        foreign_path = clone / ".git"
                    elif scenario == "dot-git-symlink":
                        self._init_committed_clone(clone, env=env)
                        real_git_dir = base / "real-git-dir"
                        (clone / ".git").rename(real_git_dir)
                        (clone / ".git").symlink_to(
                            real_git_dir, target_is_directory=True
                        )
                        foreign_path = clone / ".git"
                    elif scenario == "dot-git-file":
                        sep_git_dir = base / "separate-git-dir"
                        self._init_separate_gitdir_clone(
                            clone, sep_git_dir, "../separate-git-dir", env
                        )
                        foreign_path = clone / ".git"
                    else:
                        sep_git_dir = base / "separate-git-dir"
                        self._init_separate_gitdir_clone(
                            clone, sep_git_dir, "../separate-git-dir", env
                        )
                        foreign_path = sep_git_dir.resolve()

                    receipt = module.validated_target(
                        clone, "feature", "topic/feature"
                    )

                    def foreign_lstat(
                        path: Path, *args, target_path=foreign_path, **kwargs
                    ):
                        st = real_lstat(path, *args, **kwargs)
                        if path == target_path:
                            fields = list(st)
                            fields[4] = os.getuid() + 1
                            return os.stat_result(fields)
                        return st

                    def fail_if_called(*args, **kwargs):
                        raise AssertionError(
                            "Git must not run for a foreign-owned Git directory"
                        )

                    with mock.patch.object(Path, "lstat", foreign_lstat):
                        with self.assertRaises(module.InvalidTarget) as raised:
                            module.create_worktree(receipt, runner=fail_if_called)
                    self.assertEqual(
                        str(raised.exception),
                        "main clone Git directory must be owned by the current user",
                    )
                    self.assertFalse((base / "project.wt").exists())

    def test_creation_handles_non_ascii_and_non_utf8_config_values(self) -> None:
        cases = (
            ("utf8-under-c-locale", b"[user]\n\tname = Jos\xc3\xa9 Garc\xc3\xada\n", True),
            ("latin1-in-local-config", b"[user]\n\tname = Jos\xe9 Garc\xeda\n", False),
        )
        for label, payload_bytes, c_locale in cases:
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    with (clone / ".git/config").open("ab") as handle:
                        handle.write(payload_bytes)
                    run_env = dict(os.environ)
                    if c_locale:
                        run_env.update({"LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"})
                    result = self._run_validator_for(clone, env=run_env)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], "created")

        honors_switch, _supported = self._host_git_hook_switch_support()
        for label, dir_bytes, extra_env in (
            ("non-utf8-tmpdir", b"tmp-\xff-hook", {}),
            (
                "utf8-tmpdir-under-c-locale",
                "tmp-café-hook".encode("utf-8"),
                {"LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"},
            ),
        ):
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(
                            '[hook "check"]\n\tevent = pre-push\n\tcommand = "true"\n'
                        )
                    custom_tmp = os.fsdecode(os.fsencode(base) + b"/" + dir_bytes)
                    os.mkdir(custom_tmp, 0o700)
                    run_env = {**os.environ, **extra_env, "TMPDIR": custom_tmp}
                    result = self._run_validator_for(clone, env=run_env)
                    payload = json.loads(result.stdout)
                    if honors_switch:
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertEqual(payload["status"], "created")
                    else:
                        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                        self.assertEqual(payload["status"], "blocked")

    def test_creation_blocks_control_character_subsection_keys(self) -> None:
        module = load_validator_module()
        for label, raw_snippet, expected_class in (
            (
                "hook-unswitched",
                b'[hook "a\rb"]\n\tevent = custom-unswitched-event\n\tcommand = "true"\n',
                "hook.*.command",
            ),
            (
                "url-rewrite",
                b'[url "https://example.invalid/\r"]\n\tinsteadOf = https://github.com/\n',
                "url.*.(insteadOf|pushInsteadOf)",
            ),
            (
                "remote-uploadpack",
                b'[remote "a\rb"]\n\tuploadpack = /bin/true\n',
                "remote.*.(vcs|uploadpack|receivepack)",
            ),
        ):
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    with (clone / ".git/config").open("ab") as handle:
                        handle.write(raw_snippet)
                    result = self._run_validator_for(clone)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertIn(expected_class, payload["reason"])

        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            clone = base / "project"
            self._init_committed_clone(clone)
            marker = base / "cr-hook-ran"
            with (clone / ".git/config").open("ab") as handle:
                handle.write(
                    b'[hook "a\rb"]\n'
                    b"\tevent = post-checkout\n"
                    + f'\tcommand = "touch {shlex.quote(str(marker))}"\n'.encode("utf-8")
                )
            receipt = module.validated_target(clone, "feature", "topic/feature")

            def no_switch_runner(arguments, **options):
                if "hook" in arguments and "run" in arguments:
                    return subprocess.CompletedProcess(
                        arguments, 1, "", "error: cannot find hook\n"
                    )
                stripped_env = {
                    key: value
                    for key, value in options["env"].items()
                    if not (
                        key == "GIT_CONFIG_COUNT"
                        or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
                    )
                }
                return module.run_command(arguments, **{**options, "env": stripped_env})

            with self.assertRaises(module.InvalidTarget) as raised:
                module.create_worktree(receipt, runner=no_switch_runner)
            self.assertIn("hook.*.command", str(raised.exception))
            self.assertFalse(marker.exists())

    def test_configured_pre_push_hook_creates_worktree_and_still_runs_on_push(
        self,
    ) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            clone = base / "project"
            empty_home = base / "home"
            empty_home.mkdir(mode=0o700)
            isolated_git_env = self._isolated_git_env(empty_home)
            self._init_committed_clone(clone, env=isolated_git_env)
            remote = base / "remote.git"
            subprocess.run(
                ["/usr/bin/git", "init", "-q", "--bare", str(remote)],
                check=True,
                capture_output=True,
                env=isolated_git_env,
            )
            subprocess.run(
                ["/usr/bin/git", "-C", str(clone), "remote", "add", "origin", str(remote)],
                check=True,
                capture_output=True,
                env=isolated_git_env,
            )
            marker = base / "pre-push-ran"
            hook_cfg = (
                '[hook "check"]\n'
                "\tevent = pre-push\n"
                f'\tcommand = "echo RAN >> {shlex.quote(str(marker))}; exit 1"\n'
            )
            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(hook_cfg)

            before_config = (clone / ".git/config").read_bytes()
            result = self._run_validator_for(clone, env=isolated_git_env)
            if honors_switch:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "created")
                self.assertFalse(marker.exists())
                self.assertEqual((clone / ".git/config").read_bytes(), before_config)

                worktree = base / "project.wt/feature"
                push = subprocess.run(
                    ["/usr/bin/git", "-C", str(worktree), "push", "origin", "topic/feature"],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=isolated_git_env,
                )
                self.assertNotEqual(push.returncode, 0)
                self.assertTrue(marker.exists())
            else:
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertIn("hook.*.command", payload["reason"])
                self.assertFalse(marker.exists())
                self.assertEqual((clone / ".git/config").read_bytes(), before_config)

    def test_hook_that_clears_its_events_first_creates_worktree_and_refuses_push(
        self,
    ) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            isolated_env = self._isolated_git_env(base / "home")
            clone = base / "project"
            self._init_committed_clone(clone, env=isolated_env)
            remote = base / "remote.git"

            def fixture_git(*arguments: str) -> str:
                return subprocess.run(
                    ["/usr/bin/git", *arguments],
                    check=True,
                    capture_output=True,
                    text=True,
                    env=isolated_env,
                    stdin=subprocess.DEVNULL,
                ).stdout.strip()

            fixture_git("init", "-q", "--bare", str(remote))
            fixture_git("-C", str(clone), "remote", "add", "origin", str(remote))
            commit = fixture_git("-C", str(clone), "rev-parse", "HEAD")
            ref = "refs/heads/topic/feature"
            marker = base / "never-push-arguments"
            script = base / "never-push"
            script.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$@\" >> {shlex.quote(str(marker))}\n"
                "exit 1\n",
                encoding="utf-8",
            )
            script.chmod(0o700)
            # An empty `event` clears the events listed before it. It is not a
            # valueless `event`, which the creator refuses.
            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(
                    '[hook "never-push"]\n'
                    "\tevent = custom-unswitched-event\n"
                    "\tevent = post-checkout\n"
                    "\tevent =\n"
                    "\tevent = pre-push\n"
                    f"\tcommand = {script} --commit {commit} --ref {ref} --\n"
                )
            before_config = (clone / ".git/config").read_bytes()

            result = self._run_validator_for(clone, env=isolated_env)

            self.assertFalse(marker.exists())
            self.assertEqual((clone / ".git/config").read_bytes(), before_config)
            payload = json.loads(result.stdout)
            if not honors_switch:
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertEqual(payload["status"], "blocked")
                self.assertIn("hook.*.command", payload["reason"])
                return
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(payload["status"], "created")
            self.assertEqual(
                self._notices(result.stderr),
                [
                    "notice: Git hooks switched off for this run and not run: "
                    'pre-push (configured hook "never-push", local configuration)'
                ],
            )

            push = subprocess.run(
                [
                    "/usr/bin/git",
                    "-C",
                    str(base / "project.wt/feature"),
                    "push",
                    "origin",
                    "topic/feature",
                ],
                check=False,
                capture_output=True,
                text=True,
                env=isolated_env,
                stdin=subprocess.DEVNULL,
            )
            self.assertNotEqual(push.returncode, 0, push.stdout + push.stderr)
            self.assertEqual(
                marker.read_text(encoding="utf-8").splitlines(),
                ["--commit", commit, "--ref", ref, "--", "origin", str(remote)],
            )
            self.assertEqual(
                fixture_git("-C", str(remote), "for-each-ref", "--format=%(refname)"),
                "",
            )

    def test_configured_hooks_do_not_run_during_creation(self) -> None:
        module = load_validator_module()
        honors_switch, supported_events = self._host_git_hook_switch_support()
        events_to_configure = (
            supported_events if honors_switch else module.DISABLED_HOOK_EVENTS
        )
        if honors_switch:
            self.assertTrue(
                {"post-checkout", "post-index-change", "reference-transaction", "pre-push"}.issubset(
                    events_to_configure
                )
            )
        for existing in (False, True):
            for mode in ("direct", "enabled-true", "pre-add-config"):
                with self.subTest(existing=existing, mode=mode):
                    with tempfile.TemporaryDirectory() as scratch:
                        base = Path(scratch).resolve()
                        base.chmod(0o700)
                        isolated_env = self._isolated_git_env(base / "home")
                        clone = base / "project"
                        self._init_committed_clone(clone, env=isolated_env)
                        branch = "topic/existing" if existing else "topic/new"
                        if existing:
                            subprocess.run(
                                ["/usr/bin/git", "-C", str(clone), "branch", branch],
                                check=True,
                                capture_output=True,
                                env=isolated_env,
                            )
                        marker = base / "hook-ran"
                        hook_text = "".join(
                            f'[hook "probe-{event}"]\n'
                            f"\tevent = {event}\n"
                            f'\tcommand = "echo {event} >> {shlex.quote(str(marker))}; true"\n'
                            + ("\tenabled = true\n" if mode == "enabled-true" else "")
                            for event in events_to_configure
                        )
                        hook_text += (
                            '[hook ""]\n'
                            "\tevent = post-index-change\n"
                            f'\tcommand = "echo blank >> {shlex.quote(str(marker))}; true"\n'
                        )
                        event_enable_text = "".join(
                            f'[hook "{event}"]\n\tenabled = true\n'
                            for event in events_to_configure
                        )
                        if mode == "direct":
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write(hook_text)
                        elif mode == "enabled-true":
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write(
                                    hook_text
                                    + "[extensions]\n\tworktreeConfig = true\n"
                                    + event_enable_text
                                )
                            wt_cfg = clone / ".git/config.worktree"
                            wt_cfg.write_text(event_enable_text, encoding="utf-8")
                            wt_cfg.chmod(0o600)

                        receipt = module.validated_target(clone, "feature", branch)
                        before_config = (clone / ".git/config").read_bytes()

                        def runner(arguments, **options):
                            if (
                                mode == "pre-add-config"
                                and "worktree" in arguments
                                and "add" in arguments
                            ):
                                with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                    handle.write(hook_text + event_enable_text)
                            return module.run_command(arguments, **options)

                        if honors_switch:
                            result = module.create_worktree(
                                receipt,
                                existing_branch=existing,
                                runner=runner,
                            )
                            self.assertEqual(result["status"], "created", result)
                        elif mode == "pre-add-config":
                            # Hooks written after the check that precedes
                            # `git worktree add` are found by the check that
                            # follows it, so the result is not `created`.
                            result = module.create_worktree(
                                receipt,
                                existing_branch=existing,
                                runner=runner,
                            )
                            self.assertEqual(result["status"], "unknown", result)
                            self.assertIn("hook.*.command", result["reason"])
                        else:
                            with self.assertRaises(module.InvalidTarget) as raised:
                                module.create_worktree(
                                    receipt,
                                    existing_branch=existing,
                                    runner=runner,
                                )
                            self.assertIn("hook.*.command", str(raised.exception))
                        self.assertFalse(marker.exists())
                        if mode != "pre-add-config":
                            self.assertEqual(
                                (clone / ".git/config").read_bytes(), before_config
                            )

    @staticmethod
    def _notices(stderr: str) -> list[str]:
        return [line for line in stderr.splitlines() if line.startswith("notice: ")]

    def test_creation_names_skipped_hook_files_without_running_or_reading_them(
        self,
    ) -> None:
        module = load_validator_module()
        self._init_committed_clone(self.clone)
        marker = self.root / "hook-ran"
        secret = "hook-file-text-4c1d7e"
        hooks = self.clone / ".git/hooks"
        if hooks.is_dir():
            shutil.rmtree(hooks)
        # No hook is installed yet, so there is nothing to give notice of.
        plain = self.run_validator(name="plain", branch="topic/plain", create=True)
        self.assertEqual(plain.returncode, 0, plain.stdout + plain.stderr)
        self.assertEqual(self._notices(plain.stderr), [])
        hooks.mkdir()
        for name, mode in (
            ("post-checkout", 0o755),
            ("pre-push", 0o755),
            # Git does not run a hook file that is not executable, a sample,
            # or a file whose name is not a hook event.
            ("post-merge", 0o644),
            ("pre-commit.sample", 0o755),
            ("not-a-hook-event", 0o755),
        ):
            (hooks / name).write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            os.chmod(hooks / name, mode)
        # A hook file that cannot be read is still named: it is never opened.
        os.chmod(hooks / "pre-push", 0o111)

        result = self.run_validator(create=True)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "created")
        expected = "; ".join(
            f"{event} (hook file)"
            for event in module.DISABLED_HOOK_EVENTS
            if event in {"post-checkout", "pre-push"}
        )
        self.assertEqual(
            self._notices(result.stderr),
            [f"notice: Git hooks switched off for this run and not run: {expected}"],
        )
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_creation_names_skipped_configured_hook_without_its_command(self) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        self._init_committed_clone(self.clone)
        marker = self.root / "named-hook-ran"
        secret = "named-hook-command-7be03a"
        with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                '[hook "format check"]\n'
                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                "\tevent = post-checkout\n"
                "\tevent = pre-push\n"
                # The user switched this hook off: this tool is not what skips it.
                '[hook "already-off"]\n'
                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                "\tevent = post-checkout\n"
                "\tenabled = false\n"
            )

        result = self.run_validator(create=True)

        if honors_switch:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "created")
            self.assertEqual(
                self._notices(result.stderr),
                [
                    "notice: Git hooks switched off for this run and not run: "
                    'post-checkout (configured hook "format check", local configuration); '
                    'pre-push (configured hook "format check", local configuration)'
                ],
            )
        else:
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "blocked")
            self.assertIn("hook.*.command", payload["reason"])
            self.assertEqual(self._notices(result.stderr), [])
            self.assertFalse((self.root / "project.wt").exists())
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_skipped_hook_names_follow_git_hook_configuration_rules(self) -> None:
        module = load_validator_module()
        hooks = self.root / "hooks"
        hooks.mkdir()
        for name in ("pre-push", "post-merge"):
            (hooks / name).write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(hooks / name, 0o755)
        entries = [
            ("local", "hook.lint.command", "lint-command-text"),
            ("local", "hook.lint.event", "pre-commit"),
            # An empty event clears the events read so far.
            ("local", "hook.lint.event", ""),
            ("local", "hook.lint.event", "pre-push"),
            ("local", "hook.lint.event", "unknown-wrapper-event"),
            ("local", "hook.Odd\x1b[31m.name.command", "odd-command-text"),
            ("local", "hook.Odd\x1b[31m.name.event", "post-checkout"),
            ("local", "hook.valueless.command", "valueless-command-text"),
            ("local", "hook.valueless.event", "post-checkout"),
            ("local", "hook.valueless.enabled", None),
            ("local", "hook.off.command", "off-command-text"),
            ("local", "hook.off.event", "post-checkout"),
            ("local", "hook.off.enabled", "no"),
            # No command: Git has nothing to run for this name.
            ("local", "hook.no-command.event", "post-checkout"),
            # Switching post-merge off omits configured hooks for it, not the hook file.
            ("local", "hook.post-merge-configured.command", "post-merge-command-text"),
            ("local", "hook.post-merge-configured.event", "post-merge"),
            ("local", "hook.post-merge.enabled", "false"),
            # This tool's own switches are not the user's configuration.
            ("command", "hook.pre-push.enabled", "false"),
            ("local", "hook.jobs", "4"),
        ]

        names = module.skipped_hook_names(entries, hooks)

        self.assertEqual(
            names,
            [
                'post-checkout (configured hook "Odd\\u001b[31m.name", local configuration)',
                'post-checkout (configured hook "valueless", local configuration)',
                "post-merge (hook file)",
                'pre-push (configured hook "lint", local configuration)',
                "pre-push (hook file)",
            ],
        )
        self.assertNotIn("command-text", "".join(names))
        self.assertEqual(
            module.skipped_hook_names(entries, None),
            [name for name in names if not name.endswith("(hook file)")],
        )
        self.assertIsNone(module.skipped_hooks_notice([]))
        self.assertIn("could not be listed", module.skipped_hooks_notice(None))

    def test_skipped_hook_names_parse_git_booleans(self) -> None:
        module = load_validator_module()
        base = [
            ("local", "hook.h.command", "cmd"),
            ("local", "hook.h.event", "pre-push"),
        ]
        named = ['pre-push (configured hook "h", local configuration)']
        for key in ("hook.h.enabled", "hook.pre-push.enabled"):
            with self.subTest(equivalence=key):
                self.assertEqual(
                    module.skipped_hook_names([*base, ("local", key, "00")], None),
                    module.skipped_hook_names([*base, ("local", key, "false")], None),
                )
                self.assertEqual(
                    module.skipped_hook_names([*base, ("local", key, "00")], None), []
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
                        module.skipped_hook_names(
                            [*base, ("local", "hook.h.enabled", value)], None
                        ),
                        alone,
                    )
                    self.assertEqual(
                        module.skipped_hook_names(
                            [
                                *base,
                                ("local", "hook.h.enabled", "false"),
                                ("local", "hook.h.enabled", value),
                            ],
                            None,
                        ),
                        after_false,
                    )
                    self.assertEqual(
                        module.skipped_hook_names(
                            [
                                *base,
                                ("local", "hook.h.enabled", "true"),
                                ("local", "hook.h.enabled", value),
                            ],
                            None,
                        ),
                        after_true,
                    )

        for value in ("0b0", "0B0", "-0b0", " 0b00k"):
            with self.subTest(event_alone=value):
                self.assertEqual(
                    module.skipped_hook_names(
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
                    module.skipped_hook_names(
                        [
                            *base,
                            ("local", "hook.pre-push.enabled", first),
                            ("local", "hook.pre-push.enabled", second),
                        ],
                        None,
                    ),
                    expected,
                )

    def test_creation_notice_uses_git_booleans_and_keeps_switched_off_event_hook_file(
        self,
    ) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        self._init_committed_clone(self.clone)
        marker = self.root / "hook-ran"
        secret = "boolean-hook-secret-6c9a12"
        hooks = self.clone / ".git/hooks"
        if hooks.is_dir():
            shutil.rmtree(hooks)
        hooks.mkdir()
        for name in ("post-checkout", "post-merge", "pre-push"):
            (hooks / name).write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            os.chmod(hooks / name, 0o755)
        base_config = (self.clone / ".git/config").read_bytes()
        event_switches = (
            '[hook "post-checkout"]\n'
            "\tenabled = false\n"
            '[hook "post-merge"]\n'
            "\tenabled = 00\n"
        )
        configured_hooks = (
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
        with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(event_switches + configured_hooks)

        result = self.run_validator(create=True)

        if honors_switch:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "created")
            self.assertEqual(
                self._notices(result.stderr),
                [
                    "notice: Git hooks switched off for this run and not run: "
                    "post-checkout (hook file); "
                    "post-merge (hook file); "
                    'pre-push (configured hook "on-then-ignored", local configuration); '
                    "pre-push (hook file)"
                ],
            )
        else:
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "blocked")
            self.assertIn("hook.*.command", payload["reason"])
            self.assertEqual(self._notices(result.stderr), [])
            self.assertFalse((self.root / "project.wt").exists())
            (self.clone / ".git/config").write_bytes(
                base_config + event_switches.encode("utf-8")
            )
            hook_only = self.run_validator(create=True)
            self.assertEqual(
                hook_only.returncode, 0, hook_only.stdout + hook_only.stderr
            )
            self.assertEqual(json.loads(hook_only.stdout)["status"], "created")
            self.assertEqual(
                self._notices(hook_only.stderr),
                [
                    "notice: Git hooks switched off for this run and not run: "
                    "post-checkout (hook file); "
                    "post-merge (hook file); "
                    "pre-push (hook file)"
                ],
            )
            self.assertNotIn(secret, hook_only.stdout + hook_only.stderr)
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_filter_written_after_first_check_is_not_reported_created(self) -> None:
        module = load_validator_module()
        for when in ("before-add", "during-add"):
            with self.subTest(when=when):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone, attributes="*.txt filter=probe\n")
                    marker = base / "filter-ran"
                    receipt = module.validated_target(clone, "feature", "topic/new")
                    written = []

                    def runner(arguments, **options):
                        trigger = (
                            "show-ref" in arguments
                            if when == "before-add"
                            else "worktree" in arguments and "add" in arguments
                        )
                        if trigger and not written:
                            written.append(True)
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write(
                                    '[filter "probe"]\n'
                                    f'\tsmudge = "echo ran >> {shlex.quote(str(marker))}; cat"\n'
                                )
                        return module.run_command(arguments, **options)

                    if when == "before-add":
                        with self.assertRaises(module.InvalidTarget) as raised:
                            module.create_worktree(receipt, runner=runner)
                        self.assertIn(
                            "filter.*.(clean|smudge|process)", str(raised.exception)
                        )
                        self.assertFalse(marker.exists())
                        self.assertFalse((base / "project.wt" / "feature").exists())
                    else:
                        # The recheck cannot stop a filter written while
                        # `git worktree add` runs; it only keeps the result
                        # from being reported as created.
                        result = module.create_worktree(receipt, runner=runner)
                        self.assertEqual(result["status"], "unknown", result)
                        self.assertIn(
                            "filter.*.(clean|smudge|process)", result["reason"]
                        )
                    self.assertTrue(written)

    def test_main_clone_must_be_git_repository_top_level(self) -> None:
        for scenario in (
            "subdir-decoy-missing",
            "subdir-decoy-symlink-writable",
            "subdir-decoy-nested-missing",
            "subdir-no-decoy-with-include",
            "subdir-no-decoy-plain",
            "git-dir",
            "non-git-dir",
        ):
            with self.subTest(scenario=scenario):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    secret = f"toplevel-secret-{scenario}"
                    writable_dir = None
                    try:
                        if scenario == "non-git-dir":
                            target_clone = base / "plain-dir"
                            target_clone.mkdir(mode=0o700)
                        else:
                            repo = base / "repo"
                            self._init_committed_clone(repo)
                            if scenario == "git-dir":
                                target_clone = repo / ".git"
                            else:
                                subdir = repo / "subdir"
                                subdir.mkdir(mode=0o700)
                                target_clone = subdir
                                if scenario.startswith("subdir-decoy-"):
                                    decoy_git = subdir / ".git"
                                    decoy_git.mkdir(mode=0o700)
                                    (decoy_git / "config").write_text(
                                        f"[include]\n\tpath = {secret}.cfg\n",
                                        encoding="utf-8",
                                    )
                                    (decoy_git / "config").chmod(0o600)
                                    decoy_extra = decoy_git / f"{secret}.cfg"
                                    decoy_extra.write_text(
                                        "[merge]\n\tconflictStyle = zdiff3\n",
                                        encoding="utf-8",
                                    )
                                    decoy_extra.chmod(0o600)
                                    with (repo / ".git/config").open(
                                        "a", encoding="utf-8"
                                    ) as handle:
                                        handle.write(
                                            f"[include]\n\tpath = {secret}.cfg\n"
                                        )
                                    if scenario == "subdir-decoy-symlink-writable":
                                        writable_dir = base / f"{secret}-ww"
                                        writable_dir.mkdir(mode=0o700)
                                        ext_cfg = writable_dir / "ext.cfg"
                                        ext_cfg.write_text(
                                            "[merge]\n\tconflictStyle = zdiff3\n",
                                            encoding="utf-8",
                                        )
                                        ext_cfg.chmod(0o666)
                                        writable_dir.chmod(0o777)
                                        (repo / ".git" / f"{secret}.cfg").symlink_to(
                                            ext_cfg
                                        )
                                    elif scenario == "subdir-decoy-nested-missing":
                                        real_extra = repo / ".git" / f"{secret}.cfg"
                                        real_extra.write_text(
                                            f"[include]\n\tpath = {secret}-missing.cfg\n",
                                            encoding="utf-8",
                                        )
                                        real_extra.chmod(0o600)
                                elif scenario == "subdir-no-decoy-with-include":
                                    real_extra = repo / ".git" / f"{secret}.cfg"
                                    real_extra.write_text(
                                        "[merge]\n\tconflictStyle = zdiff3\n",
                                        encoding="utf-8",
                                    )
                                    real_extra.chmod(0o600)
                                    with (repo / ".git/config").open(
                                        "a", encoding="utf-8"
                                    ) as handle:
                                        handle.write(
                                            f"[include]\n\tpath = {secret}.cfg\n"
                                        )

                        result = self._run_validator_for(target_clone)
                        self.assertEqual(
                            result.returncode, 2, result.stdout + result.stderr
                        )
                        payload = json.loads(result.stdout)
                        self.assertEqual(payload["status"], "blocked")
                        self.assertIn("top-level", payload["reason"])
                        self.assertNotIn(secret, result.stdout + result.stderr)
                        self.assertFalse(
                            target_clone.with_name(f"{target_clone.name}.wt").exists()
                        )
                    finally:
                        if writable_dir is not None:
                            writable_dir.chmod(0o700)

    def test_configured_hook_with_older_event_set_allows_supported_and_blocks_unknown(
        self,
    ) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        module = load_validator_module()
        for event, expect_created in (
            ("pre-push", honors_switch),
            ("receive-report", False),
        ):
            with self.subTest(event=event):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(
                            '[hook "check"]\n'
                            f"\tevent = {event}\n"
                            '\tcommand = "true"\n'
                        )
                    receipt = module.validated_target(clone, "feature", "topic/feature")

                    def git_without_receive_report(arguments, **options):
                        if (
                            "hook" in arguments
                            and "run" in arguments
                            and "receive-report" in arguments
                        ):
                            return subprocess.CompletedProcess(
                                arguments,
                                1,
                                "",
                                "error: unknown hook event 'receive-report'\n",
                            )
                        return module.run_command(arguments, **options)

                    if expect_created:
                        result = module.create_worktree(
                            receipt, runner=git_without_receive_report
                        )
                        self.assertEqual(result["status"], "created", result)
                    else:
                        with self.assertRaises(module.InvalidTarget) as raised:
                            module.create_worktree(
                                receipt, runner=git_without_receive_report
                            )
                        self.assertIn("hook.*.command", str(raised.exception))

    def test_configured_hook_blocks_when_git_does_not_honor_event_switch(self) -> None:
        module = load_validator_module()
        for hook_name in ("attack", ""):
            for failure_mode in ("switch-ignored", "no-config-hooks"):
                with self.subTest(hook_name=hook_name, failure_mode=failure_mode):
                    with tempfile.TemporaryDirectory() as scratch:
                        base = Path(scratch).resolve()
                        base.chmod(0o700)
                        clone = base / "project"
                        self._init_committed_clone(clone)
                        marker = base / "hook-ran"
                        secret = "hook-fallback-secret-903a"
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write(
                                f'[hook "{hook_name}"]\n'
                                "\tevent = post-checkout\n"
                                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                            )
                        receipt = module.validated_target(
                            clone, "feature", "topic/feature"
                        )

                        def simulated_old_git(arguments, **options):
                            if "hook" in arguments and "run" in arguments:
                                if failure_mode == "no-config-hooks":
                                    return subprocess.CompletedProcess(
                                        arguments, 1, "", "error: cannot find hook\n"
                                    )
                                stripped_env = {
                                    key: value
                                    for key, value in options["env"].items()
                                    if not (
                                        key == "GIT_CONFIG_COUNT"
                                        or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
                                    )
                                }
                                return module.run_command(
                                    arguments, **{**options, "env": stripped_env}
                                )
                            return module.run_command(arguments, **options)

                        with self.assertRaises(module.InvalidTarget) as raised:
                            module.create_worktree(receipt, runner=simulated_old_git)
                        self.assertIn("hook.*.command", str(raised.exception))
                        self.assertNotIn(secret, str(raised.exception))
                        self.assertFalse(marker.exists())
                        self.assertFalse((base / "project.wt").exists())

    def test_configured_hook_blocks_for_unswitched_event(self) -> None:
        for label, snippet in (
            ("custom-event", '[hook "custom"]\n\tevent = custom-unswitched-event\n\tcommand = "true # {secret}"\n'),
            ("blank-name-custom-event", '[hook ""]\n\tevent = custom-unswitched-event\n\tcommand = "true # {secret}"\n'),
            ("no-event", '[hook "no-event"]\n\tcommand = "true # {secret}"\n'),
            (
                "valueless-event-then-reset",
                '[hook "bad-event"]\n\tevent\n\tevent =\n\tevent = pre-push\n\tcommand = "true # {secret}"\n',
            ),
            (
                "valueless-command",
                '[hook "bad-cmd"]\n\tevent = pre-push\n\tcommand\n',
            ),
            (
                "valueless-command-then-command",
                '[hook "bad-cmd-2"]\n\tevent = pre-push\n\tcommand\n\tcommand = "true # {secret}"\n',
            ),
        ):
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    secret = "unswitched-hook-secret-77c1"
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(snippet.format(secret=secret))
                    result = self._run_validator_for(clone)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertIn("hook.*.command", payload["reason"])
                    self.assertNotIn(secret, result.stdout + result.stderr)
                    self.assertFalse((base / "project.wt").exists())

    def test_creation_blocks_colliding_event_named_hook_keys(self) -> None:
        module = load_validator_module()
        scenarios = (
            ("parallel-true", '[hook "post-checkout"]\n\tparallel = true\n'),
            ("parallel-valueless", '[hook "post-checkout"]\n\tparallel\n'),
            ("parallel-false", '[hook "post-checkout"]\n\tparallel = false\n'),
            ("unknown-event-key", '[hook "post-checkout"]\n\ttimeout = 10\n'),
            ("event-key-under-event-name", '[hook "post-checkout"]\n\tevent = pre-push\n'),
        )
        for location in ("direct", "worktree"):
            for with_command in (True, False):
                for label, collision_cfg in scenarios:
                    if not with_command and label not in (
                        "parallel-true",
                        "parallel-valueless",
                        "unknown-event-key",
                    ):
                        continue
                    with self.subTest(
                        location=location, with_command=with_command, label=label
                    ):
                        with tempfile.TemporaryDirectory() as scratch:
                            base = Path(scratch).resolve()
                            base.chmod(0o700)
                            clone = base / "project"
                            self._init_committed_clone(clone)
                            marker = base / "hook-ran"
                            secret = "event-collision-secret-61f8"
                            attack_cfg = (
                                '[hook "attack"]\n'
                                "\tevent = post-checkout\n"
                                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                                if with_command
                                else ""
                            )
                            if location == "direct":
                                with (clone / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write(attack_cfg + collision_cfg)
                            else:
                                with (clone / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write(
                                        attack_cfg
                                        + "[extensions]\n\tworktreeConfig = true\n"
                                    )
                                wt_cfg = clone / ".git/config.worktree"
                                wt_cfg.write_text(collision_cfg, encoding="utf-8")
                                wt_cfg.chmod(0o600)

                            receipt = module.validated_target(
                                clone, "feature", "topic/feature"
                            )
                            with mock.patch.object(
                                module, "git_honors_hook_event_switch"
                            ) as probe:
                                with self.assertRaises(module.InvalidTarget) as raised:
                                    module.create_worktree(receipt)
                            self.assertIn("hook.<event>.*", str(raised.exception))
                            self.assertNotIn(secret, str(raised.exception))
                            probe.assert_not_called()
                            self.assertFalse(marker.exists())
                            self.assertFalse((base / "project.wt").exists())

    def test_ordinary_configured_hook_with_parallel_stays_allowed(self) -> None:
        honors_switch, _supported = self._host_git_hook_switch_support()
        for location in ("direct", "worktree"):
            for parallel_line in ("\tparallel = true\n", "\tparallel =\n"):
                with self.subTest(location=location, parallel=parallel_line.strip()):
                    with tempfile.TemporaryDirectory() as scratch:
                        base = Path(scratch).resolve()
                        base.chmod(0o700)
                        clone = base / "project"
                        self._init_committed_clone(clone)
                        marker = base / "hook-ran"
                        hook_cfg = (
                            '[hook "team"]\n'
                            "\tevent = post-checkout\n"
                            f'\tcommand = "touch {shlex.quote(str(marker))}"\n'
                            f"{parallel_line}"
                            '[hook "post-checkout"]\n'
                            "\tjobs = 4\n"
                        )
                        if location == "direct":
                            with (clone / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write(hook_cfg)
                        else:
                            with (clone / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write(
                                    "[extensions]\n\tworktreeConfig = true\n"
                                )
                            wt_cfg = clone / ".git/config.worktree"
                            wt_cfg.write_text(hook_cfg, encoding="utf-8")
                            wt_cfg.chmod(0o600)

                        result = self._run_validator_for(clone)
                        if honors_switch:
                            self.assertEqual(
                                result.returncode, 0, result.stdout + result.stderr
                            )
                            self.assertEqual(
                                json.loads(result.stdout)["status"], "created"
                            )
                        else:
                            self.assertEqual(
                                result.returncode, 2, result.stdout + result.stderr
                            )
                            payload = json.loads(result.stdout)
                            self.assertEqual(payload["status"], "blocked")
                            self.assertIn("hook.*.command", payload["reason"])
                        self.assertFalse(marker.exists())

    def test_creation_blocks_valueless_hook_settings_across_loaded_scopes(
        self,
    ) -> None:
        module = load_validator_module()
        scenarios = (
            ("team-parallel", '[hook "team"]\n\tparallel\n'),
            ("uppercase-section-and-key", '[HOOK "TEAM"]\n\tPARALLEL\n'),
            ("blank-hook-name-parallel", '[hook ""]\n\tparallel\n'),
            ("event-enabled", '[hook "post-checkout"]\n\tenabled\n'),
            ("event-jobs", '[hook "post-checkout"]\n\tjobs\n'),
            ("mixed-case-event-enabled", '[hook "Post-Checkout"]\n\tENABLED\n'),
            ("unknown-key", '[hook "team"]\n\tunknownkey\n'),
            ("valueless-event-without-command", '[hook "team"]\n\tevent\n'),
            (
                "valued-then-valueless",
                '[hook "team"]\n\tparallel = true\n\tparallel\n',
            ),
        )
        for location in ("direct", "worktree"):
            for with_command in (True, False):
                for label, valueless_cfg in scenarios:
                    if with_command and label == "valueless-event-without-command":
                        continue
                    with self.subTest(
                        location=location,
                        with_command=with_command,
                        label=label,
                    ):
                        with tempfile.TemporaryDirectory() as scratch:
                            base = Path(scratch).resolve()
                            base.chmod(0o700)
                            clone = base / "project"
                            self._init_committed_clone(clone)
                            marker = base / "hook-ran"
                            secret = "valueless-worktree-secret-41a9"
                            hook_cmd = (
                                '[hook "team"]\n'
                                "\tevent = post-checkout\n"
                                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                                if with_command
                                else ""
                            )
                            if location == "direct":
                                with (clone / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write(hook_cmd + valueless_cfg)
                            else:
                                with (clone / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write(
                                        hook_cmd
                                        + "[extensions]\n\tworktreeConfig = true\n"
                                    )
                                wt_cfg = clone / ".git/config.worktree"
                                wt_cfg.write_text(valueless_cfg, encoding="utf-8")
                                wt_cfg.chmod(0o600)

                            receipt = module.validated_target(
                                clone, "feature", "topic/feature"
                            )
                            with mock.patch.object(
                                module, "git_honors_hook_event_switch"
                            ) as probe:
                                with self.assertRaises(module.InvalidTarget) as raised:
                                    module.create_worktree(receipt)
                            self.assertIn(
                                "hook.*.* without value", str(raised.exception)
                            )
                            self.assertNotIn(secret, str(raised.exception))
                            probe.assert_not_called()
                            self.assertFalse(marker.exists())
                            self.assertFalse((base / "project.wt").exists())

        # CLI check: leaves no .wt directory and prints no skipped-hooks notice.
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            env = self._isolated_git_env(base / "home")
            clone = base / "project"
            self._init_committed_clone(clone, env=env)
            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write('[hook "post-checkout"]\n\tenabled\n')
            result = self._run_validator_for(clone, env=env, timeout=10)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "blocked")
            self.assertIn("hook.*.* without value", payload["reason"])
            self.assertEqual(result.stderr, "")
            self.assertFalse((base / "project.wt").exists())

        # User-level configuration is not loaded by the worktree creator, so a
        # valueless hook setting there does not block creation.
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            home = base / "user-home"
            home.mkdir(mode=0o700)
            (home / ".gitconfig").write_text(
                '[hook "team"]\n\tparallel\n[hook "post-checkout"]\n\tenabled\n',
                encoding="utf-8",
            )
            env = self._isolated_git_env(home)
            env["GIT_CONFIG_GLOBAL"] = str(home / ".gitconfig")
            clone = base / "project"
            self._init_committed_clone(clone, env=self._isolated_git_env(base / "setup"))
            result = self._run_validator_for(clone, env=env, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "created")

        # Keys written with an empty value (`key =`) keep existing behavior.
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            env = self._isolated_git_env(base / "home")
            clone = base / "project"
            self._init_committed_clone(clone, env=env)
            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(
                    '[hook "team"]\n\tparallel =\n\tenabled =\n\tjobs =\n'
                    '[hook "post-checkout"]\n\tenabled =\n\tjobs =\n'
                )
            result = self._run_validator_for(clone, env=env, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "created")

    def test_mixed_case_event_named_hook_and_keys_are_refused(self) -> None:
        cases = (
            (
                "mixed-case-hook-name-command-only",
                '[hook "Update"]\n\tcommand = "true"\n',
                "hook.*.command",
            ),
            (
                "mixed-case-hook-name-with-event",
                '[hook "Update"]\n'
                "\tevent = post-checkout\n"
                '\tcommand = "true"\n',
                "hook.<event>.*",
            ),
            (
                "mixed-case-event-parallel",
                '[hook "Post-Checkout"]\n\tparallel = true\n',
                "hook.<event>.*",
            ),
        )
        for label, snippet, expected_class in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(snippet)
                    result = self._run_validator_for(clone, timeout=10)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertIn(expected_class, payload["reason"])
                    self.assertFalse((base / "project.wt").exists())

    def test_hook_event_switches_apply_to_every_git_command(self) -> None:
        module = load_validator_module()
        self._init_committed_clone(self.clone)
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        observed_envs = []

        def recording_runner(arguments, **options):
            observed_envs.append(options["env"])
            return module.run_command(arguments, **options)

        result = module.create_worktree(receipt, runner=recording_runner)
        self.assertEqual(result["status"], "created", result)
        self.assertTrue(observed_envs)
        for env in observed_envs:
            closed = {
                env[f"GIT_CONFIG_KEY_{index}"]: env[f"GIT_CONFIG_VALUE_{index}"]
                for index in range(int(env["GIT_CONFIG_COUNT"]))
            }
            for event in module.DISABLED_HOOK_EVENTS:
                self.assertEqual(closed.get(f"hook.{event}.enabled"), "false")


if __name__ == "__main__":
    unittest.main()
