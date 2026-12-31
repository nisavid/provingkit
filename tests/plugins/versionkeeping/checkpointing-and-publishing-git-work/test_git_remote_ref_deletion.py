from __future__ import annotations

import hashlib
import io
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
SKILL_DIR = (
    REPOSITORY / "plugins/versionkeeping/skills/checkpointing-and-publishing-git-work"
)
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import git_publication.adapter as publication_adapter  # noqa: E402
import git_publication.deletion as deletion_module  # noqa: E402
import execute_git_remote_ref_deletion as deletion_cli  # noqa: E402
from git_publication.adapter import MalformedRequest  # noqa: E402
from git_publication.deletion import (  # noqa: E402
    MalformedDeletionPlan,
    ReviewedDeletionPlanDigestMismatch,
    execute_remote_ref_deletion,
    plan_remote_ref_deletion,
    validate_ready_deletion_plan,
)
from git_publication.execution import validate_ready_plan  # noqa: E402
from test_git_publication_adapter import switches_off_configured_hooks  # noqa: E402


def git(repo: Path, *args: str) -> str:
    with tempfile.TemporaryDirectory() as home:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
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
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        ).stdout.strip()


def commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    git(repo, "add", "--", name)
    git(repo, "commit", "-m", name)
    return git(repo, "rev-parse", "HEAD")


def ref_exists(repo: Path, ref: str) -> bool:
    with tempfile.TemporaryDirectory() as home:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            {
                "HOME": home,
                "XDG_CONFIG_HOME": str(Path(home) / "xdg"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
            }
        )
        return (
            subprocess.run(
                ["git", "show-ref", "--verify", "--quiet", ref],
                cwd=repo,
                env=env,
                check=False,
            ).returncode
            == 0
        )


def deletion_request(expected_target_sha: str, **overrides: object) -> dict:
    value = {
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
    value.update(overrides)
    return value


def reviewed_plan(plan: dict) -> tuple[bytes, str]:
    plan_bytes = (
        json.dumps(plan, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    return plan_bytes, "sha256:" + hashlib.sha256(plan_bytes).hexdigest()


def execute(repo: Path, plan: dict) -> dict:
    plan_bytes, digest = reviewed_plan(plan)
    return execute_remote_ref_deletion(repo, plan_bytes, digest)


class RemoteRefDeletionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = mock.patch.dict(
            os.environ,
            {publication_adapter.GIT_CONFIG_PROFILE_ENV: "hardened"},
        )
        self.profile.start()
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.remote = self.root / "remote.git"
        self.repo = self.root / "repo"
        git(self.root, "init", "--bare", str(self.remote))
        git(self.root, "init", "-b", "topic", str(self.repo))
        self.target = commit(self.repo, "topic")
        git(self.repo, "remote", "add", "publish", str(self.remote))
        git(self.repo, "push", "publish", f"{self.target}:refs/heads/topic")
        self.plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
        self.assertEqual(self.plan["status"], "ready")

    def tearDown(self) -> None:
        self.tempdir.cleanup()
        self.profile.stop()

    def test_deletion_planner_and_executor_name_the_hook_they_do_not_run(
        self,
    ) -> None:
        marker = self.root / "pre-push-ran"
        hook = self.repo / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        hook.chmod(0o700)
        notice = (
            "notice: Git hooks switched off in this repository for this run "
            "and not run in it: pre-push (hook file)"
        )

        stderr = io.StringIO()
        with mock.patch.object(sys, "stderr", stderr):
            planned = plan_remote_ref_deletion(
                self.repo, deletion_request(self.target)
            )
        self.assertEqual(planned["status"], "ready", planned)
        self.assertEqual(
            planned.get("skipped_pre_push_hooks"), ["pre-push (hook file)"]
        )
        self.assertEqual(
            [
                line
                for line in stderr.getvalue().splitlines()
                if line.startswith("notice: ")
            ],
            [notice],
        )

        stderr = io.StringIO()
        with mock.patch.object(sys, "stderr", stderr):
            result = execute(self.repo, planned)
        self.assertEqual(result["status"], "verified", result)
        self.assertEqual(
            [
                line
                for line in stderr.getvalue().splitlines()
                if line.startswith("notice: ")
            ],
            [notice],
        )
        self.assertFalse(marker.exists())
        self.assertFalse(ref_exists(self.remote, "refs/heads/topic"))

    def _host_compatible_env(self, home: Path):
        return mock.patch.dict(
            os.environ,
            {
                publication_adapter.GIT_CONFIG_PROFILE_ENV: "host-compatible",
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "xdg"),
            },
        )

    def test_deletion_stops_when_pre_push_hook_added_after_planning(self) -> None:
        home = self.root / "home-added"
        home.mkdir(mode=0o700)
        (home / ".gitconfig").write_text("", encoding="utf-8")
        marker = self.root / "del-added-ran"
        secret = "del-added-secret-91a2c3"
        with self._host_compatible_env(home):
            plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
        self.assertEqual(plan["status"], "ready", plan)
        self.assertEqual(plan.get("skipped_pre_push_hooks"), [])

        # Hook file added after planning.
        hook_file = self.repo / ".git/hooks/pre-push"
        hook_file.parent.mkdir(exist_ok=True)
        hook_file.write_text(
            f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
            encoding="utf-8",
        )
        hook_file.chmod(0o700)
        with self._host_compatible_env(home):
            file_result = execute(self.repo, plan)
        self.assertEqual(file_result["status"], "blocked", file_result)
        self.assertFalse(file_result["deletion_attempted"])
        self.assertEqual(
            file_result["reasons"][0]["code"],
            "REVIEWED_SKIPPED_PRE_PUSH_HOOKS_CHANGED",
        )
        file_message = file_result["reasons"][0]["evidence"].get("message", "")
        self.assertIn("pre-push (hook file)", file_message)
        self.assertIn("new plan", file_message.lower())
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)
        self.assertNotIn(secret, json.dumps(file_result))
        hook_file.unlink()

        # Configured hook added after planning.
        (home / ".gitconfig").write_text(
            '[hook "large files"]\n'
            f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
            "\tevent = pre-push\n",
            encoding="utf-8",
        )
        with self._host_compatible_env(home):
            cfg_result = execute(self.repo, plan)
        self.assertEqual(cfg_result["status"], "blocked", cfg_result)
        self.assertFalse(cfg_result["deletion_attempted"])
        with publication_adapter.GitRepository(
            self.repo, config_profile="host-compatible"
        ) as handle:
            honors_switch = switches_off_configured_hooks(handle.git_executable)
        if honors_switch:
            self.assertEqual(
                cfg_result["reasons"][0]["code"],
                "REVIEWED_SKIPPED_PRE_PUSH_HOOKS_CHANGED",
            )
            cfg_message = cfg_result["reasons"][0]["evidence"].get("message", "")
            self.assertIn(
                'pre-push (configured hook "large files", global configuration)',
                cfg_message,
            )
            self.assertIn("new plan", cfg_message.lower())
        else:
            self.assertEqual(
                cfg_result["reasons"][0]["code"], "GIT_HOOK_SWITCH_UNVERIFIED"
            )
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)
        self.assertNotIn(secret, json.dumps(cfg_result))
        self.assertFalse(marker.exists())

    def test_deletion_stops_when_hook_file_added_during_execute_before_last_check(
        self,
    ) -> None:
        plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
        self.assertEqual(plan["status"], "ready", plan)
        self.assertEqual(plan.get("skipped_pre_push_hooks"), [])
        marker = self.root / "del-late-ran"
        hook_file = self.repo / ".git/hooks/pre-push"
        original_probe = deletion_module._probe_ref
        added = False

        def add_hook_after_probe(repo, endpoint, ref, object_format):
            nonlocal added
            observed = original_probe(repo, endpoint, ref, object_format)
            if not added:
                added = True
                hook_file.parent.mkdir(exist_ok=True)
                hook_file.write_text(
                    f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n",
                    encoding="utf-8",
                )
                hook_file.chmod(0o700)
            return observed

        with mock.patch.object(
            deletion_module, "_probe_ref", side_effect=add_hook_after_probe
        ):
            result = execute(self.repo, plan)

        self.assertTrue(added)
        self.assertEqual(result["status"], "blocked", result)
        self.assertFalse(result["deletion_attempted"])
        self.assertEqual(
            result["reasons"][0]["code"],
            "REVIEWED_SKIPPED_PRE_PUSH_HOOKS_CHANGED",
        )
        message = result["reasons"][0]["evidence"].get("message", "")
        self.assertIn("pre-push (hook file)", message)
        self.assertIn("new plan", message.lower())
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)
        self.assertFalse(marker.exists())

    def test_deletion_stops_when_pre_push_hook_removed_after_planning(self) -> None:
        home = self.root / "home-removed"
        home.mkdir(mode=0o700)
        (home / ".gitconfig").write_text("", encoding="utf-8")
        hook_file = self.repo / ".git/hooks/pre-push"
        hook_file.parent.mkdir(exist_ok=True)
        hook_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        hook_file.chmod(0o700)

        with self._host_compatible_env(home):
            plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
        self.assertEqual(plan["status"], "ready", plan)
        self.assertEqual(plan.get("skipped_pre_push_hooks"), ["pre-push (hook file)"])

        hook_file.unlink()
        with self._host_compatible_env(home):
            result = execute(self.repo, plan)
        self.assertEqual(result["status"], "blocked", result)
        self.assertFalse(result["deletion_attempted"])
        self.assertEqual(
            result["reasons"][0]["code"],
            "REVIEWED_SKIPPED_PRE_PUSH_HOOKS_CHANGED",
        )
        message = result["reasons"][0]["evidence"].get("message", "")
        self.assertIn("pre-push (hook file)", message)
        self.assertIn("new plan", message.lower())
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

        with publication_adapter.GitRepository(
            self.repo, config_profile="host-compatible"
        ) as handle:
            honors_switch = switches_off_configured_hooks(handle.git_executable)
        if honors_switch:
            (home / ".gitconfig").write_text(
                '[hook "large files"]\n\tcommand = "true"\n\tevent = pre-push\n',
                encoding="utf-8",
            )
            with self._host_compatible_env(home):
                cfg_plan = plan_remote_ref_deletion(
                    self.repo, deletion_request(self.target)
                )
            self.assertEqual(
                cfg_plan.get("skipped_pre_push_hooks"),
                ['pre-push (configured hook "large files", global configuration)'],
            )
            (home / ".gitconfig").write_text("", encoding="utf-8")
            with self._host_compatible_env(home):
                cfg_result = execute(self.repo, cfg_plan)
            self.assertEqual(cfg_result["status"], "blocked", cfg_result)
            self.assertFalse(cfg_result["deletion_attempted"])
            self.assertIn(
                'pre-push (configured hook "large files", global configuration)',
                cfg_result["reasons"][0]["evidence"].get("message", ""),
            )
            self.assertEqual(
                git(self.remote, "rev-parse", "refs/heads/topic"), self.target
            )

    def test_deletion_succeeds_when_listed_pre_push_hooks_are_unchanged(self) -> None:
        home = self.root / "home-unchanged"
        home.mkdir(mode=0o700)
        marker = self.root / "del-unchanged-ran"
        secret = "del-unchanged-secret-6b8e2f"
        hooks = self.repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("pre-push", "reference-transaction"):
            (hooks / name).write_text(
                f"#!/bin/sh\n# {secret}\ntouch {shlex.quote(str(marker))}\n",
                encoding="utf-8",
            )
            (hooks / name).chmod(0o700)
        expected = ["pre-push (hook file)"]
        with publication_adapter.GitRepository(
            self.repo, config_profile="host-compatible"
        ) as handle:
            honors_switch = switches_off_configured_hooks(handle.git_executable)
        if honors_switch:
            (home / ".gitconfig").write_text(
                '[hook "large files"]\n'
                f'\tcommand = "touch {shlex.quote(str(marker))} # {secret}"\n'
                "\tevent = pre-push\n",
                encoding="utf-8",
            )
            expected.insert(
                0, 'pre-push (configured hook "large files", global configuration)'
            )
        else:
            (home / ".gitconfig").write_text("", encoding="utf-8")

        with self._host_compatible_env(home):
            plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
            self.assertEqual(plan["status"], "ready", plan)
            self.assertEqual(plan.get("skipped_pre_push_hooks"), expected)
            self.assertNotIn(secret, json.dumps(plan))
            result = execute(self.repo, plan)

        self.assertEqual(result["status"], "verified", result)
        self.assertTrue(result["deletion_attempted"])
        self.assertFalse(ref_exists(self.remote, "refs/heads/topic"))
        self.assertFalse(marker.exists())
        self.assertNotIn(secret, json.dumps(result))

    def test_deletion_stops_when_hooks_directory_is_unreadable(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root bypasses directory permission checks")
        hooks = self.repo / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        self.addCleanup(lambda: hooks.chmod(0o700) if hooks.exists() else None)

        hooks.chmod(0o000)
        blocked_plan = plan_remote_ref_deletion(
            self.repo, deletion_request(self.target)
        )
        self.assertEqual(blocked_plan["status"], "blocked", blocked_plan)
        self.assertIn("skipped_pre_push_hooks", blocked_plan)
        self.assertIsNone(blocked_plan.get("skipped_pre_push_hooks"))
        self.assertEqual(
            blocked_plan["reasons"][0]["code"], "SKIPPED_HOOKS_UNLISTABLE"
        )
        plan_message = blocked_plan["reasons"][0]["evidence"].get("message", "")
        self.assertIn("permission denied", plan_message.lower())
        self.assertNotIn(str(self.root), json.dumps(blocked_plan))

        hooks.chmod(0o700)
        ready_plan = plan_remote_ref_deletion(
            self.repo, deletion_request(self.target)
        )
        self.assertEqual(ready_plan["status"], "ready", ready_plan)
        hooks.chmod(0o000)
        exec_result = execute(self.repo, ready_plan)
        self.assertEqual(exec_result["status"], "blocked", exec_result)
        self.assertFalse(exec_result["deletion_attempted"])
        self.assertEqual(
            exec_result["reasons"][0]["code"], "SKIPPED_HOOKS_UNLISTABLE"
        )
        exec_message = exec_result["reasons"][0]["evidence"].get("message", "")
        self.assertIn("permission denied", exec_message.lower())
        self.assertNotIn(str(self.root), json.dumps(exec_result))
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_deletion_plans_with_missing_hooks_dir_and_dev_null_hooks_path(
        self,
    ) -> None:
        hooks = self.repo / ".git/hooks"
        if hooks.is_dir():
            shutil.rmtree(hooks)
        missing_plan = plan_remote_ref_deletion(
            self.repo, deletion_request(self.target)
        )
        self.assertEqual(missing_plan["status"], "ready", missing_plan)
        self.assertEqual(missing_plan.get("skipped_pre_push_hooks"), [])

        hooks.mkdir(mode=0o700)
        (hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (hooks / "pre-push").chmod(0o700)
        home = self.root / "home-devnull"
        home.mkdir(mode=0o700)
        (home / ".gitconfig").write_text(
            "[core]\n\thooksPath = /dev/null\n", encoding="utf-8"
        )
        with self._host_compatible_env(home):
            devnull_plan = plan_remote_ref_deletion(
                self.repo, deletion_request(self.target)
            )
        self.assertEqual(devnull_plan["status"], "ready", devnull_plan)
        self.assertEqual(devnull_plan.get("skipped_pre_push_hooks"), [])

    def test_deletion_refuses_plan_without_skipped_pre_push_hooks_or_invalid_value(
        self,
    ) -> None:
        legacy = json.loads(json.dumps(self.plan))
        legacy.pop("skipped_pre_push_hooks", None)
        with self.assertRaisesRegex(MalformedDeletionPlan, "new plan"):
            execute(self.repo, legacy)
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

        for bad_value in (
            None,
            "pre-push (hook file)",
            [123],
            [""],
            ["pre-push (hook file)", "pre-push (hook file)"],
        ):
            with self.subTest(bad_value=bad_value):
                bad_plan = json.loads(json.dumps(self.plan))
                bad_plan["skipped_pre_push_hooks"] = bad_value
                with self.assertRaises(MalformedDeletionPlan):
                    validate_ready_deletion_plan(bad_plan)

    def test_deletes_exact_leased_ref_and_verifies_absence(self) -> None:
        result = execute(self.repo, self.plan)

        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["deletion_attempted"])
        self.assertFalse(ref_exists(self.remote, "refs/heads/topic"))

    def test_sha256_repository_binds_deletion_ids_and_null_width(self) -> None:
        remote = self.root / "sha256-remote.git"
        repo = self.root / "sha256-repo"
        git(self.root, "init", "--bare", "--object-format=sha256", str(remote))
        git(self.root, "init", "-b", "topic", "--object-format=sha256", str(repo))
        target = commit(repo, "topic")
        git(repo, "remote", "add", "publish", str(remote))
        git(repo, "push", "publish", f"{target}:refs/heads/topic")
        request = deletion_request(target)
        request["verified_merge"]["merged_result_sha"] = "f" * 64

        plan = plan_remote_ref_deletion(repo, request)
        result = execute(repo, plan)

        self.assertEqual(len(target), 64)
        self.assertEqual(result["status"], "verified")
        self.assertFalse(ref_exists(remote, "refs/heads/topic"))

    def test_absent_ref_is_terminal_verified_without_deletion_attempt(self) -> None:
        git(self.repo, "push", "publish", ":refs/heads/topic")

        plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))

        self.assertEqual(plan["status"], "verified")
        self.assertIsNone(plan["deletion"])
        self.assertEqual(plan["postchecks"][0]["kind"], "remote_ref_absent")

    def test_wrong_expected_sha_blocks_without_deleting(self) -> None:
        plan = plan_remote_ref_deletion(self.repo, deletion_request("a" * 40))

        self.assertEqual(plan["status"], "blocked")
        self.assertEqual(plan["reasons"][0]["code"], "EXPECTED_REMOTE_REF_MOVED")
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_missing_exact_operator_authorization_blocks_planning(self) -> None:
        request = deletion_request(self.target)
        request["authorization"]["operator"]["expected_target_sha"] = "a" * 40

        with self.assertRaises(MalformedRequest):
            plan_remote_ref_deletion(self.repo, request)

        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_endpoint_and_config_drift_block_before_deletion(self) -> None:
        changed = self.root / "changed.git"
        git(self.root, "init", "--bare", str(changed))
        git(self.repo, "remote", "set-url", "--push", "publish", str(changed))

        endpoint_result = execute(self.repo, self.plan)

        self.assertEqual(endpoint_result["status"], "blocked")
        self.assertFalse(endpoint_result["deletion_attempted"])
        self.assertEqual(
            endpoint_result["reasons"][0]["code"],
            "REVIEWED_DELETION_ENDPOINT_CHANGED",
        )

        git(self.repo, "remote", "set-url", "--push", "publish", str(self.remote))
        git(self.repo, "config", "remote.publish.push", "refs/heads/topic")
        config_plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
        git(
            self.repo,
            "config",
            "remote.publish.push",
            "refs/heads/topic:refs/heads/other",
        )

        config_result = execute(self.repo, config_plan)

        self.assertEqual(config_result["status"], "blocked")
        self.assertFalse(config_result["deletion_attempted"])
        self.assertEqual(
            config_result["reasons"][0]["code"], "REVIEWED_DELETION_CONFIG_CHANGED"
        )
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_tampered_reviewed_plan_bytes_block_before_parsing_or_deletion(
        self,
    ) -> None:
        plan_bytes, digest = reviewed_plan(self.plan)
        tampered = plan_bytes.replace(b"refs/heads/topic", b"refs/heads/other")

        with self.assertRaises(ReviewedDeletionPlanDigestMismatch):
            execute_remote_ref_deletion(self.repo, tampered, digest)

        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_structurally_malformed_reviewed_plan_blocks_before_deletion(self) -> None:
        malformed = json.loads(json.dumps(self.plan))
        malformed["deletion"]["refspec"] = ":refs/heads/other"
        plan_bytes, digest = reviewed_plan(malformed)

        with self.assertRaises(MalformedDeletionPlan):
            execute_remote_ref_deletion(self.repo, plan_bytes, digest)

        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_deletion_push_failure_is_not_retried(self) -> None:
        real_run = subprocess.run
        deletion_calls = 0

        def fail_delete(*args, **kwargs):
            nonlocal deletion_calls
            command = args[0] if args else kwargs.get("args")
            if (
                command
                and command[0]
                == str(publication_adapter.TRUSTED_SYSTEM_EXECUTABLES["git"])
                and "push" in command
                and ":refs/heads/topic" in command
            ):
                deletion_calls += 1
                return subprocess.CompletedProcess(command, 1, "", "failed")
            return real_run(*args, **kwargs)

        with mock.patch.object(publication_adapter.subprocess, "run", fail_delete):
            result = execute(self.repo, self.plan)

        self.assertEqual(deletion_calls, 1)
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(result["deletion_attempted"])
        reason = result["reasons"][0]
        self.assertEqual(reason["code"], "POST_DELETION_STATE_UNKNOWN")
        self.assertEqual(reason["evidence"]["failure_type"], "DELETION_PUSH_FAILED")

    def test_timeout_after_deletion_actuation_is_unknown_without_retry(self) -> None:
        real_run = subprocess.run
        deletion_calls = 0

        def timeout_delete(*args, **kwargs):
            nonlocal deletion_calls
            command = args[0] if args else kwargs.get("args")
            if (
                command
                and command[0]
                == str(publication_adapter.TRUSTED_SYSTEM_EXECUTABLES["git"])
                and "push" in command
                and ":refs/heads/topic" in command
            ):
                deletion_calls += 1
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return real_run(*args, **kwargs)

        with mock.patch.object(publication_adapter.subprocess, "run", timeout_delete):
            result = execute(self.repo, self.plan)

        self.assertEqual(deletion_calls, 1)
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(result["deletion_attempted"])
        self.assertEqual(result["reasons"][0]["code"], "POST_DELETION_STATE_UNKNOWN")

    def test_unsafe_config_before_deletion_start_blocks_as_unattempted(self) -> None:
        original_run_endpoint = deletion_module._run_endpoint
        real_run = subprocess.run
        deletion_started = 0
        mutated = False

        def add_unsafe_config(*args, **kwargs):
            nonlocal mutated
            prefix = args[2] if len(args) > 2 else kwargs.get("prefix", ())
            if "push" in prefix and not mutated:
                mutated = True
                git(self.repo, "config", "filter.late.clean", "cat")
            return original_run_endpoint(*args, **kwargs)

        def record_run(*args, **kwargs):
            nonlocal deletion_started
            command = args[0] if args else kwargs.get("args")
            if command and "push" in command:
                deletion_started += 1
            return real_run(*args, **kwargs)

        with (
            mock.patch.object(
                deletion_module, "_run_endpoint", side_effect=add_unsafe_config
            ),
            mock.patch.object(
                publication_adapter.subprocess, "run", side_effect=record_run
            ),
        ):
            result = execute(self.repo, self.plan)

        self.assertTrue(mutated)
        self.assertEqual(deletion_started, 0)
        self.assertEqual(result["status"], "blocked", result)
        self.assertFalse(result["deletion_attempted"])
        self.assertEqual(
            [reason["code"] for reason in result["reasons"]],
            ["UNSAFE_GIT_CONFIGURATION"],
        )
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_config_check_timeout_before_deletion_start_blocks_as_unattempted(
        self,
    ) -> None:
        original_run_endpoint = deletion_module._run_endpoint
        real_run = subprocess.run
        in_deletion_endpoint = False
        config_timed_out = False
        deletion_started = 0

        def wrap_run_endpoint(*args, **kwargs):
            nonlocal in_deletion_endpoint
            prefix = args[2] if len(args) > 2 else kwargs.get("prefix", ())
            if "push" in prefix:
                in_deletion_endpoint = True
                try:
                    return original_run_endpoint(*args, **kwargs)
                finally:
                    in_deletion_endpoint = False
            return original_run_endpoint(*args, **kwargs)

        def timeout_config_read(*args, **kwargs):
            nonlocal config_timed_out, deletion_started
            command = args[0] if args else kwargs.get("args")
            if in_deletion_endpoint and command and "config" in command:
                config_timed_out = True
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            if command and "push" in command:
                deletion_started += 1
            return real_run(*args, **kwargs)

        with (
            mock.patch.object(
                deletion_module, "_run_endpoint", side_effect=wrap_run_endpoint
            ),
            mock.patch.object(
                publication_adapter.subprocess, "run", side_effect=timeout_config_read
            ),
        ):
            result = execute(self.repo, self.plan)

        self.assertTrue(config_timed_out)
        self.assertEqual(deletion_started, 0)
        self.assertEqual(result["status"], "blocked", result)
        self.assertFalse(result["deletion_attempted"])
        self.assertEqual(
            [reason["code"] for reason in result["reasons"]],
            ["GIT_COMMAND_TIMEOUT"],
        )
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_runtime_drift_before_deletion_start_blocks_as_unattempted(self) -> None:
        home = self.root / "home-runtime-drift-before-deletion"
        home.mkdir(mode=0o700)
        (home / ".gitconfig").write_text("", encoding="utf-8")
        with self._host_compatible_env(home):
            plan = plan_remote_ref_deletion(self.repo, deletion_request(self.target))
        self.assertEqual(plan["status"], "ready", plan)

        original_run_raw = publication_adapter.GitRepository._run_raw
        original_recheck = publication_adapter.recheck_host_executable
        real_run = subprocess.run
        in_deletion_run_raw = False
        recheck_raised = False
        deletion_started = 0

        def wrap_run_raw(repo, *args, **kwargs):
            nonlocal in_deletion_run_raw
            git_args = args[0] if args else kwargs.get("args", ())
            if "push" in git_args:
                in_deletion_run_raw = True
                try:
                    return original_run_raw(repo, *args, **kwargs)
                finally:
                    in_deletion_run_raw = False
            return original_run_raw(repo, *args, **kwargs)

        def fail_before_deletion_start(bound):
            nonlocal recheck_raised
            if in_deletion_run_raw and deletion_started == 0:
                recheck_raised = True
                raise OSError("runtime drift before deletion start")
            return original_recheck(bound)

        def record_run(*args, **kwargs):
            nonlocal deletion_started
            command = args[0] if args else kwargs.get("args")
            if command and "push" in command:
                deletion_started += 1
            return real_run(*args, **kwargs)

        with (
            self._host_compatible_env(home),
            mock.patch.object(
                publication_adapter.GitRepository, "_run_raw", wrap_run_raw
            ),
            mock.patch.object(
                publication_adapter,
                "recheck_host_executable",
                side_effect=fail_before_deletion_start,
            ),
            mock.patch.object(
                publication_adapter.subprocess, "run", side_effect=record_run
            ),
        ):
            result = execute(self.repo, plan)

        self.assertTrue(recheck_raised)
        self.assertEqual(deletion_started, 0)
        self.assertEqual(result["status"], "blocked", result)
        self.assertFalse(result["deletion_attempted"])
        self.assertEqual(
            [reason["code"] for reason in result["reasons"]],
            ["TRUSTED_GIT_RUNTIME_CHANGED"],
        )
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_internal_error_before_deletion_start_is_raised(self) -> None:
        original = deletion_module._run_endpoint
        raised_before_deletion = False

        def fail_before_deletion(*args, **kwargs):
            nonlocal raised_before_deletion
            prefix = args[2] if len(args) > 2 else kwargs.get("prefix", ())
            if "push" in prefix:
                raised_before_deletion = True
                raise ValueError("boom before deletion")
            return original(*args, **kwargs)

        with mock.patch.object(
            deletion_module, "_run_endpoint", side_effect=fail_before_deletion
        ):
            with self.assertRaises(Exception) as raised:
                execute(self.repo, self.plan)

        self.assertTrue(raised_before_deletion)
        self.assertIs(type(raised.exception), RuntimeError)
        self.assertEqual(str(raised.exception), "ValueError")
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)

    def test_command_reports_internal_error_before_deletion_start_by_type(
        self,
    ) -> None:
        plan_path = self.root / "plan.json"
        plan_bytes, digest = reviewed_plan(self.plan)
        plan_path.write_bytes(plan_bytes)
        arguments = [
            "--repo",
            str(self.repo),
            "--plan",
            str(plan_path),
            "--reviewed-plan-sha256",
            digest,
        ]
        original = deletion_module._run_endpoint
        cases = (
            (
                FileNotFoundError(2, "No such file or directory", "/made-up/file"),
                "FileNotFoundError",
                "/made-up/file",
            ),
            (
                ValueError("made-up text"),
                "ValueError",
                "made-up text",
            ),
        )

        for error, expected_type, made_up in cases:
            with self.subTest(error_type=expected_type):
                raised_before_deletion = False

                def fail_before_deletion(*args, _error=error, **kwargs):
                    nonlocal raised_before_deletion
                    prefix = args[2] if len(args) > 2 else kwargs.get("prefix", ())
                    if "push" in prefix:
                        raised_before_deletion = True
                        raise _error
                    return original(*args, **kwargs)

                stdout = io.StringIO()
                stderr = io.StringIO()
                with (
                    mock.patch.object(
                        deletion_module,
                        "_run_endpoint",
                        side_effect=fail_before_deletion,
                    ),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                ):
                    returncode = deletion_cli.main(arguments)

                self.assertTrue(raised_before_deletion)
                self.assertEqual(returncode, 3)
                stdout_text = stdout.getvalue()
                stderr_text = stderr.getvalue()
                self.assertEqual(len(stdout_text.splitlines()), 1, stdout_text)
                document = json.loads(stdout_text)
                self.assertEqual(
                    document,
                    {
                        "schema_version": 1,
                        "error": {
                            "code": "INTERNAL_FAILURE",
                            "message": expected_type,
                        },
                    },
                )
                self.assertNotIn(made_up, stdout_text)
                self.assertNotIn(made_up, stderr_text)
                self.assertEqual(
                    git(self.remote, "rev-parse", "refs/heads/topic"), self.target
                )

    def test_unsafe_config_after_deletion_returns_unknown_state(self) -> None:
        real_run = subprocess.run
        deletion_started = 0

        def mutate_after_delete(*args, **kwargs):
            nonlocal deletion_started
            command = args[0] if args else kwargs.get("args")
            completed = real_run(*args, **kwargs)
            if command and "push" in command:
                deletion_started += 1
                git(self.repo, "config", "filter.late.clean", "cat")
            return completed

        with mock.patch.object(
            publication_adapter.subprocess, "run", side_effect=mutate_after_delete
        ):
            result = execute(self.repo, self.plan)

        self.assertEqual(deletion_started, 1)
        self.assertEqual(result["status"], "blocked", result)
        self.assertTrue(result["deletion_attempted"])
        self.assertEqual(
            [reason["code"] for reason in result["reasons"]],
            ["POST_DELETION_STATE_UNKNOWN"],
        )
        self.assertEqual(
            result["reasons"][0]["evidence"]["failure_type"],
            "UNSAFE_GIT_CONFIGURATION",
        )
        self.assertFalse(ref_exists(self.remote, "refs/heads/topic"))

    def test_deletion_transport_scrubs_hooks_tls_and_hostile_environment(
        self,
    ) -> None:
        real_run = subprocess.run
        observed = []

        def recording_run(*args, **kwargs):
            command = args[0] if args else kwargs.get("args")
            if (
                command
                and command[0]
                == str(publication_adapter.TRUSTED_SYSTEM_EXECUTABLES["git"])
                and kwargs.get("cwd") == str(self.repo)
            ):
                observed.append((command, kwargs["env"]))
            return real_run(*args, **kwargs)

        hostile = {
            "GIT_DIR": "/hostile/git-dir",
            "GIT_INDEX_FILE": "/hostile/index",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "remote.publish.url",
            "GIT_CONFIG_VALUE_0": "https://attacker.invalid/repo",
            "GIT_SSL_NO_VERIFY": "true",
            "GIT_SSL_CAINFO": "/hostile/ca.pem",
            "GIT_ASKPASS": "/hostile/askpass",
            "GIT_SSH_COMMAND": "ssh -F /hostile/config",
        }
        with mock.patch.dict(os.environ, hostile, clear=False):
            with mock.patch.object(
                publication_adapter.subprocess,
                "run",
                recording_run,
            ):
                result = execute(self.repo, self.plan)

        self.assertEqual(result["status"], "verified")
        deletion_commands = [
            item
            for item in observed
            if "push" in item[0] and ":refs/heads/topic" in item[0]
        ]
        self.assertEqual(len(deletion_commands), 1)
        command, env = deletion_commands[0]
        self.assertIn("http.sslVerify=true", command)
        self.assertTrue(any(item.startswith("core.hooksPath=") for item in command))
        self.assertNotIn("GIT_DIR", env)
        self.assertNotIn("GIT_INDEX_FILE", env)
        config_count = int(env["GIT_CONFIG_COUNT"])
        closed_config = {
            env[f"GIT_CONFIG_KEY_{index}"]: env[f"GIT_CONFIG_VALUE_{index}"]
            for index in range(config_count)
        }
        self.assertNotIn("remote.publish.url", closed_config)
        self.assertEqual(closed_config["protocol.allow"], "never")
        self.assertEqual(closed_config["protocol.ext.allow"], "never")
        self.assertEqual(closed_config["credential.helper"], "")
        self.assertNotIn("GIT_SSL_NO_VERIFY", env)
        self.assertEqual(env["GIT_ASKPASS"], "false")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])

    def test_normal_publication_executor_rejects_deletion_refspec(self) -> None:
        normal_plan = {
            "schema_version": 1,
            "status": "ready",
            "request": {
                "schema_version": 2,
                "start_head": self.target,
                "source_sha": self.target,
                "task_owned_commits": [],
                "adopted_commits": [],
                "removal_authorized_commits": [],
                "explicit_destination": {
                    "remote": "publish",
                    "ref": "refs/heads/topic",
                },
                "default_branch_policy": None,
                "allow_create": False,
                "creation_base_ref": None,
            },
            "planner_effects": {
                "local_mutation_possible": True,
                "bounded_object_fetch": True,
                "objects_may_persist": True,
                "temporary_ref_namespace": "refs/versionkeeping/publication/",
                "fetch_head_preserved": True,
            },
            "reasons": [],
            "source_sha": self.target,
            "destination": {
                "remote": "publish",
                "ref": "refs/heads/topic",
                "endpoint_fingerprint": "sha256:" + "a" * 64,
                "config_digest": "sha256:" + "b" * 64,
                "default_branch_ref": "refs/heads/main",
                "config_profile": "host-compatible",
            },
            "target": {"present": True, "sha": self.target},
            "outgoing_shas": [],
            "target_only_shas": [],
            "fast_forward": True,
            "rewrite_required": False,
            "skipped_pre_push_hooks": [],
            "push": {
                "source_sha": self.target,
                "ref": "refs/heads/topic",
                "refspec": ":refs/heads/topic",
                "lease": f"--force-with-lease=refs/heads/topic:{self.target}",
                "options": ["--no-follow-tags", "--recurse-submodules=check"],
                "config_overrides": {
                    "push.followTags": "false",
                    "push.recurseSubmodules": "check",
                },
                "expected_target": {"present": True, "sha": self.target},
            },
            "postchecks": [
                {
                    "kind": "remote_ref_equals",
                    "endpoint_fingerprint": "sha256:" + "a" * 64,
                    "ref": "refs/heads/topic",
                    "sha": self.target,
                }
            ],
        }

        with self.assertRaisesRegex(ValueError, "push refspec drift"):
            validate_ready_plan(normal_plan)

        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/topic"), self.target)


if __name__ == "__main__":
    unittest.main()
