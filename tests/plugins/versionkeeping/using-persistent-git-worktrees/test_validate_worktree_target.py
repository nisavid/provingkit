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

        with mock.patch.dict(os.environ, {"PATH": str(candidate_bin)}):
            module.establish_inert_git_policy(
                module.run_command,
                self.clone,
                hooks,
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
            clone.mkdir(mode=0o700)
            subprocess.run(["/usr/bin/git", "init", "-q", str(clone)], check=True)
            subprocess.run(
                ["/usr/bin/git", "-C", str(clone), "-c", "user.name=Fixture",
                 "-c", "user.email=fixture@example.invalid", "commit", "-q",
                 "--allow-empty", "-m", "fixture"], check=True,
            )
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
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if "--show-toplevel" in command:
                return subprocess.CompletedProcess(command, 0, f"{self.clone}\n", "")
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

        with mock.patch.dict(os.environ, {"GH_TOKEN": "secret"}):
            result = module.create_worktree(receipt, runner=runner)
        self.assertEqual(result["status"], "created")
        commands = [command for command, _ in calls]
        add_command = next(command for command in commands if "add" in command)
        self.assertEqual(
            add_command[3:],
            [
                "-C",
                str(self.clone),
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
            commands[add_index - 4][-2:], ["rev-parse", "--git-common-dir"]
        )
        for first in (0, add_index - 3, add_index + 1):
            self.assertTrue(
                "config" in commands[first] and "--no-includes" in commands[first]
            )
            self.assertEqual(
                commands[first + 1][-2:], ["rev-parse", "--show-toplevel"]
            )
            self.assertTrue(
                "config" in commands[first + 2] and "--includes" in commands[first + 2]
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
                if "--show-toplevel" in command:
                    return subprocess.CompletedProcess(
                        command, 0, f"{self.clone}\n", ""
                    )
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
            if "--show-toplevel" in command:
                return subprocess.CompletedProcess(command, 0, f"{self.clone}\n", "")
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
                    if "--show-toplevel" in command:
                        return subprocess.CompletedProcess(
                            command, 0, f"{self.clone}\n", ""
                        )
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
            if "--show-toplevel" in command:
                return subprocess.CompletedProcess(command, 0, f"{self.clone}\n", "")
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
            if "--show-toplevel" in command:
                return subprocess.CompletedProcess(command, 0, f"{self.clone}\n", "")
            return subprocess.CompletedProcess(command, 1, "", "")

        with self.assertRaises(module.InvalidTarget):
            module.create_worktree(
                absent_receipt, existing_branch=True, runner=absent_runner
            )

    def test_real_creation_suppresses_ambient_post_checkout_hook(self) -> None:
        subprocess.run(
            ["git", "init", str(self.clone)], check=True, capture_output=True
        )
        tracked = self.clone / "tracked.txt"
        tracked.write_text("tracked\n")
        subprocess.run(
            ["git", "-C", str(self.clone), "add", "tracked.txt"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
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
        )
        marker = self.root / "hook-ran"
        hook = self.clone / ".git/hooks/post-checkout"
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
                    clone.mkdir(mode=0o700)
                    subprocess.run(
                        ["git", "init", str(clone)], check=True, capture_output=True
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
        subprocess.run(
            ["git", "init", str(self.clone)], check=True, capture_output=True
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "--allow-empty",
                "-m",
                "test",
            ],
            check=True,
            capture_output=True,
        )
        secret = "inert-config-secret-c74dbd"
        subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
                "config",
                "checkout.workers",
                secret,
            ],
            check=True,
            capture_output=True,
        )

        result = self.run_validator(create=True)

        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "unknown")
        self.assertNotIn("stderr", payload)
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_creation_blocks_merge_tool_command_without_exposing_its_value(self) -> None:
        subprocess.run(
            ["git", "init", str(self.clone)], check=True, capture_output=True
        )
        marker = self.root / "merge-tool-ran"
        secret = "config-value-secret-7f70f8"
        command = f"touch '{marker}' # {secret}"
        subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
                "config",
                "mergetool.attack.cmd",
                command,
            ],
            check=True,
            capture_output=True,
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

    def _init_committed_clone(
        self,
        clone: Path,
        *,
        attributes: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        clone.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(
            ["/usr/bin/git", "init", "-q", "-b", "main", str(clone)],
            check=True,
            capture_output=True,
            env=env,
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

    def test_plain_include_with_admitted_keys_creates_worktree(self) -> None:
        self._init_committed_clone(self.clone)
        nested = self.clone / ".git/nested"
        nested.mkdir(mode=0o700)
        leaf = nested / "leaf.cfg"
        leaf.write_text("[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8")
        leaf.chmod(0o600)
        dotdot_target = self.clone / ".git/dotdot.cfg"
        dotdot_target.write_text("[core]\n\tautocrlf = false\n", encoding="utf-8")
        dotdot_target.chmod(0o600)
        first = self.clone / ".git/extra.cfg"
        first.write_text(
            "[include]\n\tpath = nested/./leaf.cfg\n"
            "\tpath = nested/../dotdot.cfg\n",
            encoding="utf-8",
        )
        first.chmod(0o600)
        literal_prefix_dir = self.clone / ".git/%(prefix)"
        literal_prefix_dir.mkdir(mode=0o700)
        literal_prefix_cfg = literal_prefix_dir / "literal.cfg"
        literal_prefix_cfg.write_text(
            "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
        )
        literal_prefix_cfg.chmod(0o600)
        home = self.root / "home"
        home.mkdir(mode=0o700)
        home_inc = home / "user.cfg"
        home_inc.write_text("[diff]\n\talgorithm = histogram\n", encoding="utf-8")
        home_inc.chmod(0o600)
        home_prefix_dir = home / "%(prefix)"
        home_prefix_dir.mkdir(mode=0o700)
        home_prefix_cfg = home_prefix_dir / "literal.cfg"
        home_prefix_cfg.write_text(
            "[diff]\n\talgorithm = histogram\n", encoding="utf-8"
        )
        home_prefix_cfg.chmod(0o600)
        with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                "[include]\n\tpath = extra.cfg\n"
                "\tpath = ./%(prefix)/literal.cfg\n"
                "\tpath = ~/user.cfg\n"
                "\tpath = ~//user.cfg\n"
                "\tpath = ~/%(prefix)/literal.cfg\n"
            )

        env = {**os.environ, "HOME": str(home)}
        result = self._run_validator_for(self.clone, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "created")
        self.assertTrue((self.root / "project.wt/feature").is_dir())

    def test_plain_include_allows_depth_ten_and_shared_leaf_includes(self) -> None:
        self._init_committed_clone(self.clone)
        for level in range(10):
            path = self.clone / ".git" / f"chain-{level}.cfg"
            text = (
                f"[include]\n\tpath = chain-{level + 1}.cfg\n"
                if level < 9
                else "[merge]\n\tconflictStyle = zdiff3\n"
            )
            path.write_text(text, encoding="utf-8")
            path.chmod(0o600)
        shared = self.clone / ".git/shared.cfg"
        shared.write_text("[diff]\n\talgorithm = histogram\n", encoding="utf-8")
        shared.chmod(0o600)
        for branch_name in ("left.cfg", "right.cfg"):
            branch_inc = self.clone / ".git" / branch_name
            branch_inc.write_text("[include]\n\tpath = shared.cfg\n", encoding="utf-8")
            branch_inc.chmod(0o600)
        with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(
                "[include]\n\tpath = chain-0.cfg\n"
                "\tpath = left.cfg\n"
                "\tpath = right.cfg\n"
            )
        result = self._run_validator_for(self.clone)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "created")

    def test_plain_include_with_refused_key_blocks_without_exposing_target(self) -> None:
        cases = (
            (
                "smudge",
                "[filter \"attack\"]\n\tsmudge = \"touch {marker}; cat\"\n",
                "filter.*.(clean|smudge|process)",
            ),
            (
                "hooks-path",
                "[core]\n\thooksPath = {secret}\n",
                "core.hooksPath",
            ),
        )
        for label, snippet, expected_class in cases:
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(
                        clone, attributes="tracked.txt filter=attack\n"
                    )
                    marker = base / "ran"
                    secret = f"include-target-secret-{label}"
                    target_file = clone / ".git" / f"{secret}.cfg"
                    target_file.write_text(
                        snippet.format(marker=marker, secret=secret),
                        encoding="utf-8",
                    )
                    target_file.chmod(0o600)
                    with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                        handle.write(f"[include]\n\tpath = {target_file.name}\n")

                    result = self._run_validator_for(clone)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["status"], "blocked")
                    self.assertIn(expected_class, payload["reason"])
                    self.assertNotIn(secret, result.stdout + result.stderr)
                    self.assertFalse(marker.exists())

    def test_plain_include_blocks_unresolved_cyclic_deep_and_unsafe_targets(
        self,
    ) -> None:
        expected_reasons = {
            "missing": "Git configuration include target is missing or unreadable",
            "unreadable": "Git configuration include target is missing or unreadable",
            "cycle": "Git configuration include cycle detected",
            "too-deep": "Git configuration include nesting exceeds limit",
            "fifo": "Git configuration include target must be a regular file",
            "world-writable": "Git configuration include target must not be group- or world-writable",
            "symlink-target": "Git configuration include target must not be a symlink",
            "symlink-ancestor": "Git configuration include target must not be a symlink",
            "symlink-dotdot": "Git configuration include target must not be a symlink",
            "writable-parent": "Git configuration include target ancestry must not be group- or world-writable",
            "writable-dotdot": "Git configuration include target ancestry must not be group- or world-writable",
            "writable-ancestor-dotdot": "Git configuration include target ancestry must not be group- or world-writable",
            "writable-external-dotdot": "Git configuration include target ancestry must not be group- or world-writable",
            "root-dotdot": "Git configuration include target ancestry is unsafe",
            "prefix-missing": "Git configuration include target cannot be resolved",
            "prefix-double-slash-writable": "Git configuration include target cannot be resolved",
            "prefix-nested": "Git configuration include target cannot be resolved",
            "directory-target": "Git configuration include target must be a regular file",
            "trailing-dot": "Git configuration include target is missing or unreadable",
            "tilde-trailing-dot": "Git configuration include target is missing or unreadable",
            "empty-value": "Git configuration include target is missing or unreadable",
            "valueless": "Git configuration include target is missing or unreadable",
            "subsection-include": "unsafe Git configuration: include*.path",
        }
        for scenario, expected_reason in expected_reasons.items():
            with self.subTest(scenario=scenario):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    secret = f"secret-{scenario}-inc"
                    unreadable_path = None
                    writable_dirs: list[Path] = []
                    extra_tempdir = None
                    try:
                        if scenario == "missing":
                            inc_val = f"{secret}.cfg"
                        elif scenario == "unreadable":
                            unreadable_path = clone / ".git" / f"{secret}.cfg"
                            unreadable_path.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            unreadable_path.chmod(0o000)
                            inc_val = unreadable_path.name
                        elif scenario == "cycle":
                            a = clone / ".git" / f"{secret}-a.cfg"
                            b = clone / ".git" / f"{secret}-b.cfg"
                            a.write_text(f"[include]\n\tpath = {b.name}\n", encoding="utf-8")
                            b.write_text(f"[include]\n\tpath = {a.name}\n", encoding="utf-8")
                            a.chmod(0o600)
                            b.chmod(0o600)
                            inc_val = a.name
                        elif scenario == "too-deep":
                            for level in range(11):
                                path = clone / ".git" / f"{secret}-{level}.cfg"
                                text = (
                                    f"[include]\n\tpath = {secret}-{level + 1}.cfg\n"
                                    if level < 10
                                    else "[merge]\n\tconflictStyle = zdiff3\n"
                                )
                                path.write_text(text, encoding="utf-8")
                                path.chmod(0o600)
                            inc_val = f"{secret}-0.cfg"
                        elif scenario == "fifo":
                            fifo = clone / ".git" / f"{secret}.fifo"
                            os.mkfifo(fifo, 0o600)
                            inc_val = fifo.name
                        elif scenario == "world-writable":
                            target = clone / ".git" / f"{secret}.cfg"
                            target.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            target.chmod(0o666)
                            inc_val = target.name
                        elif scenario == "symlink-target":
                            real = clone / ".git" / f"{secret}-real.cfg"
                            real.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            real.chmod(0o600)
                            link = clone / ".git" / f"{secret}-link.cfg"
                            link.symlink_to(real)
                            inc_val = link.name
                        elif scenario == "symlink-ancestor":
                            real_dir = base / f"{secret}-dir"
                            real_dir.mkdir(mode=0o700)
                            real = real_dir / "safe.cfg"
                            real.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            real.chmod(0o600)
                            link_dir = clone / ".git" / f"{secret}-linkdir"
                            link_dir.symlink_to(real_dir, target_is_directory=True)
                            inc_val = f"{link_dir.name}/safe.cfg"
                        elif scenario == "symlink-dotdot":
                            real_dir = base / f"{secret}-dir"
                            real_dir.mkdir(mode=0o700)
                            safe = clone / ".git" / f"{secret}-safe.cfg"
                            safe.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            safe.chmod(0o600)
                            link_dir = clone / ".git" / f"{secret}-linkdir"
                            link_dir.symlink_to(real_dir, target_is_directory=True)
                            inc_val = f"{link_dir.name}/../{safe.name}"
                        elif scenario == "writable-parent":
                            writable_dir = base / f"{secret}-shared"
                            writable_dir.mkdir(mode=0o700)
                            target = writable_dir / "safe.cfg"
                            target.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            target.chmod(0o600)
                            writable_dir.chmod(0o777)
                            writable_dirs.append(writable_dir)
                            inc_val = str(target)
                        elif scenario == "writable-dotdot":
                            ww_dir = clone / ".git" / f"{secret}-ww"
                            ww_dir.mkdir(mode=0o700)
                            safe = clone / ".git" / f"{secret}-safe.cfg"
                            safe.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            safe.chmod(0o600)
                            ww_dir.chmod(0o777)
                            writable_dirs.append(ww_dir)
                            inc_val = f"{ww_dir.name}/../{safe.name}"
                        elif scenario == "writable-ancestor-dotdot":
                            extra_tempdir = tempfile.TemporaryDirectory()
                            ext_root = Path(extra_tempdir.name).resolve()
                            ext_root.chmod(0o700)
                            ww_root = ext_root / f"{secret}-wwroot"
                            ww_root.mkdir(mode=0o700)
                            sub_dir = ww_root / "sub"
                            sub_dir.mkdir(mode=0o700)
                            victim_dir = ext_root / "victim"
                            victim_dir.mkdir(mode=0o700)
                            safe = victim_dir / f"{secret}.cfg"
                            safe.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            safe.chmod(0o600)
                            ww_root.chmod(0o777)
                            writable_dirs.append(ww_root)
                            inc_val = f"{sub_dir}/../../victim/{safe.name}"
                        elif scenario == "writable-external-dotdot":
                            extra_tempdir = tempfile.TemporaryDirectory()
                            ext_root = Path(extra_tempdir.name).resolve()
                            ext_root.chmod(0o700)
                            sticky = ext_root / "sticky"
                            sticky.mkdir(mode=0o700)
                            ww_dir = sticky / f"{secret}-ww"
                            ww_dir.mkdir(mode=0o700)
                            victim_dir = sticky / "victim"
                            victim_dir.mkdir(mode=0o700)
                            safe = victim_dir / f"{secret}.cfg"
                            safe.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            safe.chmod(0o600)
                            ww_dir.chmod(0o777)
                            sticky.chmod(0o1777)
                            writable_dirs.extend([ww_dir, sticky])
                            inc_val = f"{ww_dir}/../victim/{safe.name}"
                        elif scenario == "root-dotdot":
                            safe = clone / ".git" / f"{secret}.cfg"
                            safe.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            safe.chmod(0o600)
                            inc_val = f"/../{safe.relative_to('/')}"
                        elif scenario == "prefix-missing":
                            decoy_dir = clone / ".git/%(prefix)"
                            decoy_dir.mkdir(mode=0o700)
                            decoy = decoy_dir / f"{secret}.cfg"
                            decoy.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            decoy.chmod(0o600)
                            inc_val = f"%(prefix)/{secret}.cfg"
                        elif scenario == "prefix-double-slash-writable":
                            extra_tempdir = tempfile.TemporaryDirectory()
                            ext_root = Path(extra_tempdir.name).resolve()
                            ext_root.chmod(0o700)
                            ww_dir = ext_root / f"{secret}-ww"
                            ww_dir.mkdir(mode=0o700)
                            ext_cfg = ww_dir / f"{secret}.cfg"
                            ext_cfg.write_text("", encoding="utf-8")
                            ext_cfg.chmod(0o666)
                            ww_dir.chmod(0o777)
                            writable_dirs.append(ww_dir)
                            decoy = (
                                clone / ".git/%(prefix)" / ext_cfg.relative_to("/")
                            )
                            decoy.parent.mkdir(parents=True, mode=0o700)
                            decoy.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            decoy.chmod(0o600)
                            inc_val = f"%(prefix)/{ext_cfg}"
                        elif scenario == "prefix-nested":
                            decoy_dir = clone / ".git/%(prefix)"
                            decoy_dir.mkdir(mode=0o700)
                            decoy = clone / ".git" / f"{secret}.cfg"
                            decoy.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            decoy.chmod(0o600)
                            wrapper = clone / ".git/wrapper.cfg"
                            wrapper.write_text(
                                f"[include]\n\tpath = %(prefix)/../{secret}.cfg\n",
                                encoding="utf-8",
                            )
                            wrapper.chmod(0o600)
                            inc_val = wrapper.name
                        elif scenario == "directory-target":
                            directory = clone / ".git" / f"{secret}-dir"
                            directory.mkdir(mode=0o700)
                            inc_val = directory.name
                        elif scenario == "trailing-dot":
                            real = clone / ".git" / f"{secret}.cfg"
                            real.write_text(
                                '[filter "probe"]\n\tsmudge = "cat"\n',
                                encoding="utf-8",
                            )
                            real.chmod(0o600)
                            inc_val = f"{real.name}/."
                        elif scenario == "tilde-trailing-dot":
                            home = base / "home"
                            home.mkdir(mode=0o700)
                            real = home / f"{secret}.cfg"
                            real.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            real.chmod(0o600)
                            inc_val = f"~/{real.name}/."
                        elif scenario == "empty-value":
                            inc_val = ""
                        elif scenario == "valueless":
                            inc_val = None
                        else:
                            safe = clone / ".git" / f"{secret}.cfg"
                            safe.write_text(
                                "[merge]\n\tconflictStyle = zdiff3\n",
                                encoding="utf-8",
                            )
                            safe.chmod(0o600)
                            inc_val = safe.name

                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            if scenario == "valueless":
                                handle.write("[include]\n\tpath\n")
                            elif scenario == "subsection-include":
                                handle.write(f'[include ""]\n\tpath = {inc_val}\n')
                            else:
                                handle.write(f"[include]\n\tpath = {inc_val}\n")

                        env_home = (
                            base / "home"
                            if scenario == "tilde-trailing-dot"
                            else base / "empty-home"
                        )
                        env_home.mkdir(mode=0o700, exist_ok=True)
                        run_env = {
                            **os.environ,
                            "HOME": str(env_home),
                            "XDG_CONFIG_HOME": str(env_home / "xdg"),
                            "GIT_CONFIG_GLOBAL": os.devnull,
                            "GIT_CONFIG_NOSYSTEM": "1",
                            "GIT_CONFIG_SYSTEM": os.devnull,
                        }
                        result = self._run_validator_for(
                            clone, env=run_env, timeout=10
                        )
                        self.assertEqual(
                            result.returncode, 2, result.stdout + result.stderr
                        )
                        payload = json.loads(result.stdout)
                        self.assertEqual(payload["status"], "blocked")
                        self.assertEqual(payload["reason"], expected_reason)
                        self.assertNotIn(secret, result.stdout + result.stderr)
                    finally:
                        if unreadable_path is not None:
                            unreadable_path.chmod(0o600)
                        for path in writable_dirs:
                            path.chmod(0o700)
                        if extra_tempdir is not None:
                            extra_tempdir.cleanup()

    def test_plain_include_blocks_fifo_before_git_reads_config_across_layouts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            empty_home = base / "home"
            empty_home.mkdir(mode=0o700)
            isolated_env = {
                **os.environ,
                "HOME": str(empty_home),
                "XDG_CONFIG_HOME": str(empty_home / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }

            # 1. Separate git-dir (.git file with relative gitdir:)
            sep_git_dir = base / "separate-git-dir"
            rel_clone = base / "rel-checkout"
            rel_clone.mkdir(mode=0o700)
            subprocess.run(
                [
                    "/usr/bin/git",
                    "init",
                    "-q",
                    "-b",
                    "main",
                    f"--separate-git-dir={sep_git_dir}",
                    str(rel_clone),
                ],
                check=True,
                capture_output=True,
                env=isolated_env,
            )
            sep_git_dir.chmod(0o700)
            (sep_git_dir / "config").chmod(0o600)
            (rel_clone / ".git").write_text(
                "gitdir: ../separate-git-dir\n", encoding="utf-8"
            )
            (rel_clone / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            subprocess.run(
                ["/usr/bin/git", "-C", str(rel_clone), "add", "tracked.txt"],
                check=True,
                capture_output=True,
                env=isolated_env,
            )
            subprocess.run(
                [
                    "/usr/bin/git",
                    "-C",
                    str(rel_clone),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-q",
                    "-m",
                    "init",
                ],
                check=True,
                capture_output=True,
                env=isolated_env,
            )
            sep_fifo = sep_git_dir / "sep-secret.fifo"
            os.mkfifo(sep_fifo, 0o600)
            with (sep_git_dir / "config").open("a", encoding="utf-8") as handle:
                handle.write(f"[include]\n\tpath = {sep_fifo.name}\n")
            with self.subTest(layout="gitfile"):
                result = self._run_validator_for(
                    rel_clone, env=isolated_env, timeout=10
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must be a regular file",
                )
                self.assertNotIn("sep-secret", result.stdout + result.stderr)

            # 2. Linked worktree (commondir)
            main_clone = base / "main-clone"
            self._init_committed_clone(main_clone)
            created = self._run_validator_for(
                main_clone,
                name="linked",
                branch="topic/linked",
                env=isolated_env,
                timeout=10,
            )
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            linked_clone = base / "main-clone.wt" / "linked"
            linked_clone.chmod(0o700)
            common_fifo = main_clone / ".git" / "common-secret.fifo"
            os.mkfifo(common_fifo, 0o600)
            base_main_cfg = (main_clone / ".git/config").read_bytes()
            with (main_clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write(f"[include]\n\tpath = {common_fifo.name}\n")
            with self.subTest(layout="linked-worktree-commondir"):
                result = self._run_validator_for(
                    linked_clone,
                    name="nested",
                    branch="topic/nested",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must be a regular file",
                )
                self.assertNotIn("common-secret", result.stdout + result.stderr)

            # 3. config.worktree with include.path pointing to a FIFO
            (main_clone / ".git/config").write_bytes(base_main_cfg)
            with (main_clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write("[extensions]\n\tworktreeConfig = true\n")
            linked_git_dir = main_clone / ".git/worktrees/linked"
            wt_fifo = linked_git_dir / "wt-secret.fifo"
            os.mkfifo(wt_fifo, 0o600)
            wt_cfg = linked_git_dir / "config.worktree"
            wt_cfg.write_text(f"[include]\n\tpath = {wt_fifo.name}\n", encoding="utf-8")
            wt_cfg.chmod(0o600)
            with self.subTest(layout="config-worktree-include-fifo"):
                result = self._run_validator_for(
                    linked_clone,
                    name="nested-wt-inc",
                    branch="topic/nested-wt-inc",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "unsafe Git configuration: worktree include.path",
                )
                self.assertNotIn("wt-secret", result.stdout + result.stderr)

            # 4. config.worktree itself is a FIFO
            wt_cfg.unlink()
            os.mkfifo(wt_cfg, 0o600)
            with self.subTest(layout="config-worktree-itself-fifo"):
                result = self._run_validator_for(
                    linked_clone,
                    name="nested-wt-fifo",
                    branch="topic/nested-wt-fifo",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration file must be a regular file",
                )

    def test_creates_worktree_when_dot_git_is_symlink_to_git_dir(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            empty_home = base / "home"
            empty_home.mkdir(mode=0o700)
            isolated_env = {
                **os.environ,
                "HOME": str(empty_home),
                "XDG_CONFIG_HOME": str(empty_home / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }

            clone = base / "project"
            self._init_committed_clone(clone, env=isolated_env)
            real_git_dir = base / "real-git-dir"
            (clone / ".git").rename(real_git_dir)
            real_git_dir.chmod(0o700)
            (real_git_dir / "config").chmod(0o600)
            (clone / ".git").symlink_to(real_git_dir, target_is_directory=True)
            base_cfg = (real_git_dir / "config").read_bytes()

            with self.subTest(case="plain"):
                result = self._run_validator_for(
                    clone,
                    name="plain",
                    branch="topic/plain",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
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
                    env=isolated_env,
                    stdin=subprocess.DEVNULL,
                ).strip()
                self.assertEqual(actual_branch, "topic/plain")

            with self.subTest(case="absolute-include"):
                abs_inc = base / "safe.cfg"
                abs_inc.write_text(
                    "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
                )
                abs_inc.chmod(0o600)
                (real_git_dir / "config").write_bytes(base_cfg)
                with (real_git_dir / "config").open("a", encoding="utf-8") as handle:
                    handle.write(f"[include]\n\tpath = {abs_inc}\n")
                result = self._run_validator_for(
                    clone,
                    name="abs-inc",
                    branch="topic/abs-inc",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "created")

            with self.subTest(case="relative-fifo-include-blocked"):
                rel_fifo = real_git_dir / "dotgit-rel-secret.fifo"
                os.mkfifo(rel_fifo, 0o600)
                (real_git_dir / "config").write_bytes(base_cfg)
                with (real_git_dir / "config").open("a", encoding="utf-8") as handle:
                    handle.write(f"[include]\n\tpath = {rel_fifo.name}\n")
                result = self._run_validator_for(
                    clone,
                    name="rel-fifo",
                    branch="topic/rel-fifo",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must not be a symlink",
                )
                self.assertNotIn("dotgit-rel-secret", result.stdout + result.stderr)

            with self.subTest(case="absolute-fifo-include-blocked"):
                abs_fifo = base / "dotgit-abs-secret.fifo"
                os.mkfifo(abs_fifo, 0o600)
                (real_git_dir / "config").write_bytes(base_cfg)
                with (real_git_dir / "config").open("a", encoding="utf-8") as handle:
                    handle.write(f"[include]\n\tpath = {abs_fifo}\n")
                result = self._run_validator_for(
                    clone,
                    name="abs-fifo",
                    branch="topic/abs-fifo",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must be a regular file",
                )
                self.assertNotIn("dotgit-abs-secret", result.stdout + result.stderr)

    def test_creates_worktree_when_git_config_is_symlink_to_regular_file(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            empty_home = base / "home"
            empty_home.mkdir(mode=0o700)
            isolated_env = {
                **os.environ,
                "HOME": str(empty_home),
                "XDG_CONFIG_HOME": str(empty_home / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }

            clone = base / "project"
            self._init_committed_clone(clone, env=isolated_env)
            ext_dir = base / "external-config"
            ext_dir.mkdir(mode=0o700)
            real_config = ext_dir / "repo.gitconfig"
            (clone / ".git/config").rename(real_config)
            real_config.chmod(0o600)
            (clone / ".git/config").symlink_to(real_config)
            base_cfg = real_config.read_bytes()

            with self.subTest(case="plain"):
                result = self._run_validator_for(
                    clone,
                    name="plain",
                    branch="topic/plain",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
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
                    env=isolated_env,
                    stdin=subprocess.DEVNULL,
                ).strip()
                self.assertEqual(actual_branch, "topic/plain")

            with self.subTest(case="relative-include"):
                rel_inc = clone / ".git/extra.cfg"
                rel_inc.write_text(
                    "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
                )
                rel_inc.chmod(0o600)
                real_config.write_bytes(base_cfg)
                with real_config.open("a", encoding="utf-8") as handle:
                    handle.write("[include]\n\tpath = extra.cfg\n")
                result = self._run_validator_for(
                    clone,
                    name="rel-inc",
                    branch="topic/rel-inc",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "created")

            with self.subTest(case="self-cycle-to-symlink-target-blocked"):
                real_config.write_bytes(base_cfg)
                with real_config.open("a", encoding="utf-8") as handle:
                    handle.write(f"[include]\n\tpath = {real_config}\n")
                result = self._run_validator_for(
                    clone,
                    name="self-cycle",
                    branch="topic/self-cycle",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include cycle detected",
                )

            with self.subTest(case="fifo-include-blocked"):
                fifo_inc = clone / ".git/cfg-sym-secret.fifo"
                os.mkfifo(fifo_inc, 0o600)
                real_config.write_bytes(base_cfg)
                with real_config.open("a", encoding="utf-8") as handle:
                    handle.write(f"[include]\n\tpath = {fifo_inc.name}\n")
                result = self._run_validator_for(
                    clone,
                    name="fifo-inc",
                    branch="topic/fifo-inc",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must be a regular file",
                )
                self.assertNotIn("cfg-sym-secret", result.stdout + result.stderr)

            with self.subTest(case="symlink-to-fifo-config-blocked"):
                cfg_fifo = ext_dir / "config-target.fifo"
                os.mkfifo(cfg_fifo, 0o600)
                (clone / ".git/config").unlink()
                (clone / ".git/config").symlink_to(cfg_fifo)
                result = self._run_validator_for(
                    clone,
                    name="cfg-fifo",
                    branch="topic/cfg-fifo",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration file must be a regular file",
                )

            with self.subTest(case="broken-symlink-config-blocked"):
                (clone / ".git/config").unlink()
                (clone / ".git/config").symlink_to(ext_dir / "missing.gitconfig")
                result = self._run_validator_for(
                    clone,
                    name="broken-cfg",
                    branch="topic/broken-cfg",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration preflight failed",
                )

    def test_creates_worktree_when_gitdir_file_passes_through_symlinked_directory(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)
            empty_home = base / "home"
            empty_home.mkdir(mode=0o700)
            isolated_env = {
                **os.environ,
                "HOME": str(empty_home),
                "XDG_CONFIG_HOME": str(empty_home / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }

            clone = base / "project"
            self._init_committed_clone(clone, env=isolated_env)
            real_parent = base / "real-parent"
            real_parent.mkdir(mode=0o700)
            real_git_dir = real_parent / "gitdir"
            (clone / ".git").rename(real_git_dir)
            real_git_dir.chmod(0o700)
            (real_git_dir / "config").chmod(0o600)
            link_parent = base / "link-parent"
            link_parent.symlink_to(real_parent, target_is_directory=True)
            base_cfg = (real_git_dir / "config").read_bytes()

            with self.subTest(case="relative-gitdir-plain"):
                (clone / ".git").write_text(
                    "gitdir: ../link-parent/gitdir\n", encoding="utf-8"
                )
                result = self._run_validator_for(
                    clone,
                    name="rel-plain",
                    branch="topic/rel-plain",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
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
                    env=isolated_env,
                    stdin=subprocess.DEVNULL,
                ).strip()
                self.assertEqual(actual_branch, "topic/rel-plain")

            with self.subTest(case="absolute-gitdir-with-relative-include"):
                (clone / ".git").write_text(
                    f"gitdir: {link_parent}/gitdir\n", encoding="utf-8"
                )
                rel_inc = real_git_dir / "extra.cfg"
                rel_inc.write_text(
                    "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
                )
                rel_inc.chmod(0o600)
                (real_git_dir / "config").write_bytes(base_cfg)
                with (real_git_dir / "config").open("a", encoding="utf-8") as handle:
                    handle.write("[include]\n\tpath = extra.cfg\n")
                result = self._run_validator_for(
                    clone,
                    name="abs-rel-inc",
                    branch="topic/abs-rel-inc",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "created")

            with self.subTest(case="fifo-include-blocked"):
                fifo_inc = real_git_dir / "gitdir-sym-secret.fifo"
                os.mkfifo(fifo_inc, 0o600)
                (real_git_dir / "config").write_bytes(base_cfg)
                with (real_git_dir / "config").open("a", encoding="utf-8") as handle:
                    handle.write(f"[include]\n\tpath = {fifo_inc.name}\n")
                result = self._run_validator_for(
                    clone,
                    name="fifo-inc",
                    branch="topic/fifo-inc",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must be a regular file",
                )
                self.assertNotIn("gitdir-sym-secret", result.stdout + result.stderr)

            with self.subTest(case="include-through-symlink-dir-blocked"):
                (real_git_dir / "config").write_bytes(base_cfg)
                with (real_git_dir / "config").open("a", encoding="utf-8") as handle:
                    handle.write(
                        f"[include]\n\tpath = {link_parent}/gitdir/extra.cfg\n"
                    )
                result = self._run_validator_for(
                    clone,
                    name="inc-symlink-dir",
                    branch="topic/inc-symlink-dir",
                    env=isolated_env,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["status"], "blocked")
                self.assertEqual(
                    payload["reason"],
                    "Git configuration include target must not be a symlink",
                )

    def test_plain_include_blocks_foreign_owned_target_or_parent(self) -> None:
        module = load_validator_module()
        self._init_committed_clone(self.clone)
        secret = "foreign-owner-secret-inc"
        target_dir = self.root / f"{secret}-dir"
        target_dir.mkdir(mode=0o700)
        target = target_dir / f"{secret}.cfg"
        target.write_text("[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8")
        target.chmod(0o600)
        with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write(f"[include]\n\tpath = {target}\n")
        receipt = module.validated_target(self.clone, "feature", "topic/feature")
        real_fstat = os.fstat
        real_lstat = Path.lstat

        def foreign_target_fstat(fd: int):
            st = real_fstat(fd)
            if (st.st_dev, st.st_ino) == (target.stat().st_dev, target.stat().st_ino):
                fields = list(st)
                fields[4] = os.getuid() + 1
                return os.stat_result(fields)
            return st

        with mock.patch.object(module.os, "fstat", side_effect=foreign_target_fstat):
            with self.assertRaises(module.InvalidTarget) as raised:
                module.create_worktree(receipt)
        self.assertNotIn(secret, str(raised.exception))

        def foreign_parent_lstat(path: Path, *args, **kwargs):
            st = real_lstat(path, *args, **kwargs)
            if path == target_dir:
                fields = list(st)
                fields[4] = os.getuid() + 1
                return os.stat_result(fields)
            return st

        with mock.patch.object(Path, "lstat", foreign_parent_lstat):
            with self.assertRaises(module.InvalidTarget) as raised:
                module.create_worktree(receipt)
        self.assertNotIn(secret, str(raised.exception))

        with tempfile.TemporaryDirectory() as external_scratch:
            ext_root = Path(external_scratch).resolve()
            ext_root.chmod(0o700)
            for parent_label, parent_mode, subpath_parts, expected_fragment in (
                (
                    "nonsticky-direct",
                    0o755,
                    ("..", "victim"),
                    "must be owned by the current user",
                ),
                (
                    "nonsticky-nested",
                    0o755,
                    ("sub", "..", "..", "victim"),
                    "must be owned by the current user",
                ),
                (
                    "sticky-direct",
                    0o1777,
                    ("..", "victim"),
                    "must not be group- or world-writable",
                ),
            ):
                with self.subTest(parent_label=parent_label):
                    holder = ext_root / parent_label
                    holder.mkdir(mode=0o700)
                    foreign_dir = holder / f"{secret}-foreign"
                    foreign_dir.mkdir(mode=0o755)
                    foreign_sub = foreign_dir / "sub"
                    foreign_sub.mkdir(mode=0o755)
                    victim_dir = holder / "victim"
                    victim_dir.mkdir(mode=0o700)
                    ext_target = victim_dir / f"{secret}-ext.cfg"
                    ext_target.write_text(
                        "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
                    )
                    ext_target.chmod(0o600)
                    holder.chmod(parent_mode)
                    try:
                        clone_case = self.root / f"project-{parent_label}"
                        self._init_committed_clone(clone_case)
                        include_path = "/".join(
                            (str(foreign_dir), *subpath_parts, ext_target.name)
                        )
                        with (clone_case / ".git/config").open(
                            "a", encoding="utf-8"
                        ) as handle:
                            handle.write(f"[include]\n\tpath = {include_path}\n")
                        receipt_case = module.validated_target(
                            clone_case, "feature", "topic/feature"
                        )

                        def foreign_dotdot_lstat(
                            path: Path,
                            *args,
                            target_dirs=(foreign_dir, foreign_sub),
                            **kwargs,
                        ):
                            st = real_lstat(path, *args, **kwargs)
                            if path in target_dirs:
                                fields = list(st)
                                fields[4] = os.getuid() + 1
                                return os.stat_result(fields)
                            return st

                        with mock.patch.object(Path, "lstat", foreign_dotdot_lstat):
                            with self.assertRaises(module.InvalidTarget) as raised:
                                module.create_worktree(receipt_case)
                        self.assertIn(expected_fragment, str(raised.exception))
                        self.assertNotIn(secret, str(raised.exception))
                    finally:
                        holder.chmod(0o700)

    def test_conditional_include_blocks_directly_and_inside_included_file(self) -> None:
        for condition in ("onbranch:topic/**", "gitdir:**/worktrees/**"):
            for nested in (False, True):
                with self.subTest(condition=condition, nested=nested):
                    with tempfile.TemporaryDirectory() as scratch:
                        base = Path(scratch).resolve()
                        base.chmod(0o700)
                        clone = base / "project"
                        self._init_committed_clone(
                            clone, attributes="tracked.txt filter=probe\n"
                        )
                        marker = base / "smudge-ran"
                        secret = "cond-include-secret-target"
                        cond_file = clone / ".git" / f"{secret}.cfg"
                        cond_file.write_text(
                            f'[filter "probe"]\n\tsmudge = "touch \'{marker}\'; cat"\n',
                            encoding="utf-8",
                        )
                        cond_file.chmod(0o600)
                        directive = f'[includeIf "{condition}"]\n\tpath = {cond_file.name}\n'
                        if nested:
                            plain = clone / ".git/plain.cfg"
                            plain.write_text(directive, encoding="utf-8")
                            plain.chmod(0o600)
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write("[include]\n\tpath = plain.cfg\n")
                        else:
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write(directive)

                        result = self._run_validator_for(clone)
                        self.assertEqual(
                            result.returncode, 2, result.stdout + result.stderr
                        )
                        payload = json.loads(result.stdout)
                        self.assertEqual(payload["status"], "blocked")
                        self.assertNotIn(secret, result.stdout + result.stderr)
                        self.assertFalse(marker.exists())

    def test_per_worktree_include_blocks_before_checkout(self) -> None:
        self._init_committed_clone(
            self.clone, attributes="tracked.txt filter=probe\n"
        )
        marker = self.root / "worktree-smudge-ran"
        secret = "worktree-include-secret"
        harmless = self.root / f"{secret}.cfg"
        harmless.write_text("[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8")
        harmless.chmod(0o600)
        evil = self.clone / ".git" / f"{secret}.cfg"
        evil.write_text(
            f'[filter "probe"]\n\tsmudge = "touch \'{marker}\'; cat"\n',
            encoding="utf-8",
        )
        evil.chmod(0o600)
        with (self.clone / ".git/config").open("a", encoding="utf-8") as handle:
            handle.write("[extensions]\n\tworktreeConfig = true\n")
        wt_config = self.clone / ".git/config.worktree"
        wt_config.write_text(
            f"[include]\n\tpath = ../../{secret}.cfg\n", encoding="utf-8"
        )
        wt_config.chmod(0o600)

        result = self._run_validator_for(self.clone)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "blocked")
        self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertFalse(marker.exists())

    def test_creation_handles_non_ascii_and_non_utf8_config_values(self) -> None:
        cases = (
            ("utf8-under-c-locale", b"[user]\n\tname = Jos\xc3\xa9 Garc\xc3\xada\n", False, True),
            ("latin1-in-local-config", b"[user]\n\tname = Jos\xe9 Garc\xeda\n", False, False),
            ("latin1-in-included-file", b"[user]\n\tname = Jos\xe9 Garc\xeda\n", True, False),
        )
        for label, payload_bytes, via_include, c_locale in cases:
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    if via_include:
                        inc = clone / ".git/names.cfg"
                        inc.write_bytes(payload_bytes)
                        inc.chmod(0o600)
                        with (clone / ".git/config").open("ab") as handle:
                            handle.write(b"[include]\n\tpath = names.cfg\n")
                    else:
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
        for via_include in (False, True):
            with self.subTest(via_include=via_include):
                with tempfile.TemporaryDirectory() as scratch:
                    base = Path(scratch).resolve()
                    base.chmod(0o700)
                    clone = base / "project"
                    self._init_committed_clone(clone)
                    empty_home = base / "home"
                    empty_home.mkdir(mode=0o700)
                    isolated_git_env = {
                        **os.environ,
                        "HOME": str(empty_home),
                        "XDG_CONFIG_HOME": str(empty_home / "xdg"),
                        "GIT_CONFIG_GLOBAL": os.devnull,
                        "GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_SYSTEM": os.devnull,
                    }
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
                    if via_include:
                        inc = clone / ".git/hooks.cfg"
                        inc.write_text(hook_cfg, encoding="utf-8")
                        inc.chmod(0o600)
                        with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                            handle.write("[include]\n\tpath = hooks.cfg\n")
                    else:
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
            for mode in ("direct", "included", "enabled-true", "pre-add-config"):
                with self.subTest(existing=existing, mode=mode):
                    with tempfile.TemporaryDirectory() as scratch:
                        base = Path(scratch).resolve()
                        base.chmod(0o700)
                        clone = base / "project"
                        self._init_committed_clone(clone)
                        branch = "topic/existing" if existing else "topic/new"
                        if existing:
                            subprocess.run(
                                ["/usr/bin/git", "-C", str(clone), "branch", branch],
                                check=True,
                                capture_output=True,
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
                        elif mode == "included":
                            inc = clone / ".git/hooks.cfg"
                            inc.write_text(hook_text, encoding="utf-8")
                            inc.chmod(0o600)
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write("[include]\n\tpath = hooks.cfg\n")
                        elif mode == "enabled-true":
                            inc = clone / ".git/hooks.cfg"
                            inc.write_text(hook_text + event_enable_text, encoding="utf-8")
                            inc.chmod(0o600)
                            with (clone / ".git/config").open("a", encoding="utf-8") as handle:
                                handle.write(
                                    "[include]\n\tpath = hooks.cfg\n"
                                    "[extensions]\n\tworktreeConfig = true\n"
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
            # The user switched every post-merge hook off already.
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
                'pre-push (configured hook "lint", local configuration)',
                "pre-push (hook file)",
            ],
        )
        self.assertNotIn("command-text", "".join(names))
        self.assertEqual(module.skipped_hook_names(entries, None), names[:3])
        self.assertIsNone(module.skipped_hooks_notice([]))
        self.assertIn("could not be listed", module.skipped_hooks_notice(None))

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

    def test_plain_include_creates_worktree_for_linked_gitfile_and_special_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch).resolve()
            base.chmod(0o700)

            # 1. Path containing colon, internal space, and trailing space
            special_clone = base / "repo:with space "
            self._init_committed_clone(special_clone)
            special_inc = special_clone / ".git/extra.cfg"
            special_inc.write_text(
                "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
            )
            special_inc.chmod(0o600)
            with (special_clone / ".git/config").open("a", encoding="utf-8") as handle:
                handle.write("[include]\n\tpath = extra.cfg\n")
            result = self._run_validator_for(special_clone)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "created")

            # 2. Linked worktree passed as --main-clone
            linked_clone = base / "repo:with space .wt" / "feature"
            linked_clone.chmod(0o700)
            linked_result = self._run_validator_for(
                linked_clone, name="nested", branch="topic/nested"
            )
            self.assertEqual(
                linked_result.returncode, 0, linked_result.stdout + linked_result.stderr
            )
            self.assertEqual(json.loads(linked_result.stdout)["status"], "created")

            # 3. Relative-gitdir checkout (gitfile pointing at sibling .git dir)
            sep_git_dir = base / "separate-git-dir"
            rel_clone = base / "rel-checkout"
            rel_clone.mkdir(mode=0o700)
            subprocess.run(
                [
                    "/usr/bin/git",
                    "init",
                    "-q",
                    "-b",
                    "main",
                    f"--separate-git-dir={sep_git_dir}",
                    str(rel_clone),
                ],
                check=True,
                capture_output=True,
            )
            sep_git_dir.chmod(0o700)
            (sep_git_dir / "config").chmod(0o600)
            (rel_clone / ".git").write_text(
                "gitdir: ../separate-git-dir\n", encoding="utf-8"
            )
            (rel_clone / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            subprocess.run(
                ["/usr/bin/git", "-C", str(rel_clone), "add", "tracked.txt"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "/usr/bin/git",
                    "-C",
                    str(rel_clone),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-q",
                    "-m",
                    "init",
                ],
                check=True,
                capture_output=True,
            )
            sep_inc = sep_git_dir / "extra.cfg"
            sep_inc.write_text(
                "[merge]\n\tconflictStyle = zdiff3\n", encoding="utf-8"
            )
            sep_inc.chmod(0o600)
            with (sep_git_dir / "config").open("a", encoding="utf-8") as handle:
                handle.write("[include]\n\tpath = extra.cfg\n")
            rel_result = self._run_validator_for(rel_clone)
            self.assertEqual(
                rel_result.returncode, 0, rel_result.stdout + rel_result.stderr
            )
            self.assertEqual(json.loads(rel_result.stdout)["status"], "created")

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
        for location in ("direct", "included", "worktree"):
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
                            elif location == "included":
                                inc = clone / ".git/hooks.cfg"
                                inc.write_text(
                                    attack_cfg + collision_cfg, encoding="utf-8"
                                )
                                inc.chmod(0o600)
                                with (clone / ".git/config").open(
                                    "a", encoding="utf-8"
                                ) as handle:
                                    handle.write("[include]\n\tpath = hooks.cfg\n")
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
        module = load_validator_module()
        honors_switch, _supported = self._host_git_hook_switch_support()
        for location in ("direct", "included", "worktree"):
            for parallel_line in ("\tparallel = true\n", "\tparallel\n"):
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
                        elif location == "included":
                            inc = clone / ".git/hooks.cfg"
                            inc.write_text(hook_cfg, encoding="utf-8")
                            inc.chmod(0o600)
                            with (clone / ".git/config").open(
                                "a", encoding="utf-8"
                            ) as handle:
                                handle.write("[include]\n\tpath = hooks.cfg\n")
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
