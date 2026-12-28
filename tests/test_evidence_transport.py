from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import tempfile
import unittest
import re
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "scripts/evidence_transport.py"
SPEC = importlib.util.spec_from_file_location("evidence_transport_test", PATH)
assert SPEC and SPEC.loader
SUPPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SUPPORT)


class SupportError(RuntimeError):
    pass


class EvidenceTransportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        os.chmod(self.root, 0o700)

    def parse(self, content: bytes):
        return SUPPORT.strict_json_bytes(
            content, label="fixture", error_factory=SupportError
        )

    def test_strict_json_rejects_duplicate_and_non_finite_numbers(self) -> None:
        for content in (
            b'{"key":1,"key":2}',
            b'{"value":NaN}',
            b'{"value":Infinity}',
            b'{"value":-Infinity}',
            b'{"value":1e400}',
        ):
            with self.subTest(content=content):
                with self.assertRaises(SupportError):
                    self.parse(content)

    def test_atomic_write_is_private_durable_and_cleans_partial_temp(self) -> None:
        output = self.root / "nested" / "artifact.json"
        with mock.patch.object(
            SUPPORT.os, "fsync", wraps=SUPPORT.os.fsync
        ) as synchronize:
            SUPPORT.private_atomic_write(
                output, b'{"ok":true}\n', error_factory=SupportError
            )
        self.assertEqual(output.read_bytes(), b'{"ok":true}\n')
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertGreaterEqual(synchronize.call_count, 2)

        failed = self.root / "nested" / "failed.json"
        with mock.patch.object(SUPPORT.os, "replace", side_effect=OSError("fault")):
            with self.assertRaisesRegex(SupportError, "durably write"):
                SUPPORT.private_atomic_write(
                    failed, b"partial", error_factory=SupportError
                )
        self.assertFalse(failed.exists())
        self.assertEqual(list(failed.parent.glob(f".{failed.name}.*.tmp")), [])

    def test_symlink_output_or_parent_is_rejected(self) -> None:
        real = self.root / "real"
        real.mkdir(mode=0o700)
        linked = self.root / "linked"
        linked.symlink_to(real, target_is_directory=True)
        with self.assertRaisesRegex(SupportError, "not private and owned"):
            SUPPORT.private_atomic_write(
                linked / "artifact", b"x", error_factory=SupportError
            )

        target = real / "target"
        target.write_bytes(b"old")
        output = real / "output"
        output.symlink_to(target)
        with self.assertRaisesRegex(SupportError, "symlink"):
            SUPPORT.private_atomic_write(output, b"new", error_factory=SupportError)
        self.assertEqual(target.read_bytes(), b"old")

    def test_raw_stream_identity_preserves_exact_bytes(self) -> None:
        first = SUPPORT.stream_identity(b"line\x00\xff\n")
        second = SUPPORT.stream_identity(b"line\x00\xff\r\n")
        self.assertEqual(first["byte_count"], 7)
        self.assertNotEqual(first["sha256"], second["sha256"])

    def test_shared_runtime_validates_models_paths_origins_and_executables(
        self,
    ) -> None:
        self.assertTrue(SUPPORT.exact_claude_model("claude-sonnet-5"))
        self.assertFalse(SUPPORT.exact_claude_model("sonnet"))
        nested = self.root / "nested"
        nested.mkdir()
        artifact = nested / "artifact.json"
        artifact.write_text("{}\n", encoding="utf-8")
        self.assertEqual(
            SUPPORT.safe_regular_file(
                self.root,
                "nested/artifact.json",
                label="artifact",
                error_factory=SupportError,
            ),
            artifact,
        )
        with self.assertRaises(SupportError):
            SUPPORT.safe_relative_path(
                "../escape", label="artifact", error_factory=SupportError
            )
        canonical = "https://github.com/nisavid/provingkit"
        self.assertEqual(
            SUPPORT.normalize_repository_origin(
                "git@github.com:nisavid/provingkit.git",
                canonical=canonical,
                aliases={canonical, "git@github.com:nisavid/provingkit.git"},
                error_factory=SupportError,
                error_message="wrong origin",
            ),
            canonical,
        )
        executable = self.root / "claude"
        executable.write_bytes(b"runtime")
        executable.chmod(0o700)
        completed = subprocess.CompletedProcess(
            [str(executable), "--version"], 0, b"2.1.0 (Claude Code)\n", b""
        )
        with (
            mock.patch.object(SUPPORT.shutil, "which", return_value=str(executable)),
            mock.patch.object(SUPPORT.subprocess, "run", return_value=completed),
        ):
            identity = SUPPORT.resolve_executable_identity(
                "claude",
                error_factory=SupportError,
                display_name="Claude Code",
                version_validator=lambda value: value.endswith("(Claude Code)"),
            )
        self.assertEqual(identity["path"], str(executable))
        self.assertEqual(identity["sha256"], SUPPORT.digest_bytes(b"runtime"))

    def test_shared_runtime_owns_failure_and_attempt_envelopes(self) -> None:
        failure = SUPPORT.ProviderTransportFailure(
            "timed out", stdout=b"partial", stderr=b"warning", timed_out=True
        )
        self.assertEqual(SUPPORT.failure_streams(failure), (b"partial", b"warning"))
        self.assertTrue(failure.timed_out)

        attempts = self.root / "attempts"
        attempts.mkdir()
        writer = mock.Mock()
        document = SUPPORT.persist_attempt_envelope(
            attempts / "attempt-0001.json",
            {"status": "started"},
            writer=writer,
            signer=lambda value: value | {"sha256": "bound"},
        )
        self.assertEqual(document["sha256"], "bound")
        writer.assert_called_once_with(attempts / "attempt-0001.json", document)
        (attempts / "attempt-0001.json").write_text("{}\n", encoding="utf-8")
        self.assertEqual(
            SUPPORT.next_attempt_envelope(
                attempts,
                pattern=re.compile(r"attempt-(\d{4})\.json"),
                error_factory=SupportError,
            ),
            2,
        )

    def test_shared_attempt_journal_corpus_covers_both_runner_layouts(self) -> None:
        layouts = {
            "routing": {
                "statuses": {
                    "started": "running",
                    "success": "success",
                    "failure": "failed",
                    "timeout": "timeout",
                },
                "stream_fields": {
                    "stdout": ("stdout_relpath", "stdout_sha256"),
                    "stderr": ("stderr_relpath", "stderr_sha256"),
                },
            },
            "control": {
                "statuses": {
                    "started": "started",
                    "success": "completed",
                    "failure": "failed",
                    "timeout": "timeout",
                },
                "stream_fields": {
                    "stdout": ("stdout_artifact_relpath", "stdout_sha256"),
                    "stderr": ("stderr_artifact_relpath", "stderr_sha256"),
                },
            },
        }
        outcomes = ("success", "failure", "timeout")
        for layout_name, layout in layouts.items():
            for outcome in outcomes:
                with self.subTest(layout=layout_name, outcome=outcome):
                    root = self.root / layout_name / outcome
                    SUPPORT.prepare_private_directory(root, error_factory=SupportError)
                    allocation = SUPPORT.allocate_attempt_journal(
                        root,
                        attempt_relpath="attempts/attempt-0001.json",
                        stream_relpaths={
                            "stdout": "streams/stdout.bin",
                            "stderr": "streams/stderr.bin",
                        },
                        error_factory=SupportError,
                    )

                    def write_document(path, value):
                        SUPPORT.private_atomic_write(
                            path,
                            SUPPORT.json_file_bytes(value),
                            error_factory=SupportError,
                        )

                    def write_artifact(path, content):
                        SUPPORT.frozen_atomic_write(
                            path, content, error_factory=SupportError
                        )

                    clock_values = iter(("start", "finish"))

                    def invoke():
                        started = SUPPORT.read_strict_json(
                            allocation.attempt_path,
                            label="attempt",
                            error_factory=SupportError,
                        )
                        self.assertEqual(
                            started["status"], layout["statuses"]["started"]
                        )
                        if outcome == "success":
                            return SUPPORT.AttemptSuccess(
                                value="accepted",
                                streams={"stdout": b"answer", "stderr": b""},
                                fields={"returncode": 0},
                            )
                        raise SUPPORT.ProviderTransportFailure(
                            outcome,
                            stdout=b"partial",
                            stderr=b"diagnostic",
                            returncode=None if outcome == "timeout" else 7,
                            timed_out=outcome == "timeout",
                        )

                    if outcome == "success":
                        value, _document = SUPPORT.run_attempt_journal(
                            allocation,
                            initial={"schema_version": 1},
                            invoke=invoke,
                            document_writer=write_document,
                            artifact_writer=write_artifact,
                            clock=lambda: next(clock_values),
                            status_names=layout["statuses"],
                            stream_fields=layout["stream_fields"],
                            digest=SUPPORT.digest_bytes,
                        )
                        self.assertEqual(value, "accepted")
                    else:
                        with self.assertRaises(SUPPORT.ProviderTransportFailure):
                            SUPPORT.run_attempt_journal(
                                allocation,
                                initial={"schema_version": 1},
                                invoke=invoke,
                                document_writer=write_document,
                                artifact_writer=write_artifact,
                                clock=lambda: next(clock_values),
                                status_names=layout["statuses"],
                                stream_fields=layout["stream_fields"],
                                digest=SUPPORT.digest_bytes,
                            )
                    terminal = SUPPORT.read_strict_json(
                        allocation.attempt_path,
                        label="attempt",
                        error_factory=SupportError,
                    )
                    self.assertEqual(terminal["status"], layout["statuses"][outcome])
                    self.assertEqual(terminal["started_at"], "start")
                    self.assertEqual(terminal["finished_at"], "finish")
                    expected_stdout = b"answer" if outcome == "success" else b"partial"
                    expected_stderr = b"" if outcome == "success" else b"diagnostic"
                    self.assertEqual(
                        allocation.stream_paths["stdout"].read_bytes(), expected_stdout
                    )
                    self.assertEqual(
                        allocation.stream_paths["stderr"].read_bytes(), expected_stderr
                    )
                    self.assertEqual(
                        SUPPORT.attempt_history(
                            root,
                            root / "attempts",
                            "attempt-*.json",
                            error_factory=SupportError,
                        ),
                        ["attempts/attempt-0001.json"],
                    )

    def test_ordinary_candidate_git_uses_fixed_runtime_with_hostile_path(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT, prefix="candidate-consumer-") as scratch:
            workspace = Path(scratch)
            candidate = workspace / "candidate"
            candidate.mkdir(mode=0o700)
            subprocess.run(["/usr/bin/git", "init", "-q", str(candidate)], check=True)
            (candidate / "content.txt").write_text("candidate\n")
            malicious_bin = workspace / "bin"
            malicious_bin.mkdir(mode=0o700)
            marker = workspace / "candidate-git-ran"
            fake_git = malicious_bin / "git"
            fake_git.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 0\n")
            fake_git.chmod(0o700)
            with mock.patch.dict(os.environ, {"PATH": str(malicious_bin)}):
                result = SUPPORT.run_candidate_git(
                    candidate, ["ls-files", "-co", "--exclude-standard", "-z"],
                    error_factory=SupportError, operation="enumerate fixture",
                    runtime_policy="host-compatible",
                )
            self.assertEqual(result, b"content.txt\0")
            self.assertFalse(marker.exists())
            subprocess.run(
                ["/usr/bin/git", "-C", str(candidate), "config",
                 "filter.attack.smudge", "untrusted-command"], check=True,
            )
            with self.assertRaisesRegex(SupportError, "unsafe candidate Git configuration"):
                SUPPORT.run_candidate_git(
                    candidate, ["ls-files"], error_factory=SupportError,
                    operation="enumerate fixture", runtime_policy="host-compatible",
                )

    def test_candidate_identity_keeps_hardened_runtime_default(self) -> None:
        original = Path.lstat

        def foreign_system_root(path):
            metadata = original(path)
            if path == Path("/"):
                fields = list(metadata)
                fields[4] = 65534
                return os.stat_result(fields)
            return metadata

        with mock.patch.object(Path, "lstat", foreign_system_root), mock.patch.object(
            SUPPORT, "bind_host_executable", wraps=SUPPORT.bind_host_executable
        ) as ordinary:
            with self.assertRaisesRegex(SupportError, "trusted Git executable is unavailable"):
                SUPPORT.candidate_content_identity(self.root, error_factory=SupportError)
            ordinary.assert_not_called()

    def test_candidate_runtime_policy_is_closed_and_never_falls_back(self) -> None:
        for policy in ("unknown", "hardened"):
            with self.subTest(policy=policy), mock.patch.object(
                SUPPORT, "_trusted_candidate_git_executable",
                side_effect=SupportError("strict unavailable"),
            ), mock.patch.object(SUPPORT.subprocess, "run") as run:
                with self.assertRaises(SupportError):
                    SUPPORT.run_candidate_git(
                        self.root, ["status"], error_factory=SupportError,
                        operation="inspect fixture", runtime_policy=policy,
                    )
                run.assert_not_called()

    def test_repository_discovery_from_root_and_nested_directory(self) -> None:
        checkout = self.root / "checkout"
        subprocess.run(
            ["/usr/bin/git", "init", "-q", str(checkout)],
            check=True,
            capture_output=True,
        )
        nested = checkout / "nested" / "directory"
        nested.mkdir(parents=True)
        for start in (checkout, nested):
            with self.subTest(start=start):
                self.assertEqual(
                    SUPPORT.candidate_repository_root(
                        start, error_factory=SupportError
                    ),
                    checkout,
                )

    def test_candidate_git_reuses_binding_and_checks_command_completion(self) -> None:
        with mock.patch.object(
            SUPPORT, "bind_host_executable", wraps=SUPPORT.bind_host_executable
        ) as bind, mock.patch.object(
            SUPPORT, "recheck_host_executable", wraps=SUPPORT.recheck_host_executable
        ) as recheck, mock.patch.object(
            SUPPORT.subprocess, "run",
            side_effect=lambda command, **kwargs: subprocess.CompletedProcess(
                command, 0, b"", b""
            ),
        ) as run:
            SUPPORT.run_candidate_git(
                self.root, ["status"], error_factory=SupportError,
                operation="inspect fixture", runtime_policy="host-compatible",
            )
        self.assertEqual(bind.call_count, 1)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(recheck.call_count, 6)
        self.assertTrue(all(call.args[0] is recheck.call_args.args[0]
                            for call in recheck.call_args_list))
        with mock.patch.object(
            SUPPORT, "recheck_host_executable",
            side_effect=[None, SUPPORT.HostTrustError("changed")],
        ), mock.patch.object(SUPPORT.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, b"", b""
        )) as run:
            with self.assertRaisesRegex(SupportError, "changed during execution"):
                SUPPORT.run_candidate_git(
                    self.root, ["status"], error_factory=SupportError,
                    operation="inspect fixture", runtime_policy="host-compatible",
                )
            self.assertEqual(run.call_count, 1)

    def test_candidate_and_semantic_identities_bind_paths_and_bytes(self) -> None:
        subprocess.run(
            ["git", "init", "--quiet", str(self.root)],
            check=True,
            capture_output=True,
        )
        semantic = self.root / "semantic"
        semantic.mkdir()
        source = semantic / "source.txt"
        source.write_text("first\n", encoding="utf-8")
        candidate_before = SUPPORT.candidate_content_identity(
            self.root, error_factory=SupportError, runtime_policy="host-compatible"
        )
        semantic_before = SUPPORT.semantic_tree_digest(
            self.root, ("semantic",), error_factory=SupportError
        )

        source.write_text("second\n", encoding="utf-8")

        self.assertNotEqual(
            candidate_before,
            SUPPORT.candidate_content_identity(
                self.root, error_factory=SupportError, runtime_policy="host-compatible"
            ),
        )
        self.assertNotEqual(
            semantic_before,
            SUPPORT.semantic_tree_digest(
                self.root, ("semantic",), error_factory=SupportError
            ),
        )

    def test_candidate_git_config_classifier_closes_unsafe_classes(self) -> None:
        cases = {
            "core.alternateRefsCommand": "core.alternateRefsCommand",
            "core.askPass": "core.askPass",
            "core.gitProxy": "core.gitProxy",
            "core.sshCommand": "core.sshCommand",
            "include.path": "include*.path",
            "include..path": "include*.path",
            "includeIf.onbranch:topic.path": "include*.path",
            "includeIf..path": "include*.path",
            "protocol..allow": "protocol.*.allow",
            "protocol.custom.allow": "protocol.*.allow",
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
        for key, expected in cases.items():
            with self.subTest(key=key):
                self.assertEqual(
                    SUPPORT._unsafe_candidate_git_config_class(key), expected
                )
        for allowed in (
            "credential.helper",
            "protocol.allow",
            "protocol.https.allow",
            "remote.origin.url",
            "remote.origin.fetch",
            "branch.main.merge",
            "branch.main.remote",
            "hook.x.event",
            "hook..event",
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
        ):
            with self.subTest(allowed=allowed):
                self.assertIsNone(SUPPORT._unsafe_candidate_git_config_class(allowed))

    def test_candidate_git_blocks_configured_filters_and_disables_hook_events(
        self,
    ) -> None:
        config_pairs = dict(SUPPORT._CANDIDATE_GIT_CONFIG)
        env = SUPPORT._candidate_git_environment()
        env_pairs = {
            env[f"GIT_CONFIG_KEY_{index}"]: env[f"GIT_CONFIG_VALUE_{index}"]
            for index in range(int(env["GIT_CONFIG_COUNT"]))
        }
        for event in SUPPORT._DISABLED_HOOK_EVENTS:
            self.assertEqual(config_pairs.get(f"hook.{event}.enabled"), "false")
            self.assertEqual(env_pairs.get(f"hook.{event}.enabled"), "false")

        candidate = self.root / "candidate-filters"
        candidate.mkdir(mode=0o700)
        isolated_home = self.root / "isolated-home"
        isolated_home.mkdir(mode=0o700)
        isolated_env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "HOME": str(isolated_home),
            "XDG_CONFIG_HOME": str(isolated_home / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        subprocess.run(
            ["/usr/bin/git", "init", "-q", str(candidate)],
            check=True,
            env=isolated_env,
        )
        (candidate / "file.txt").write_text("content\n", encoding="utf-8")
        subprocess.run(
            ["/usr/bin/git", "-C", str(candidate), "add", "."],
            check=True,
            env=isolated_env,
        )
        subprocess.run(
            [
                "/usr/bin/git",
                "-C",
                str(candidate),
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
            env=isolated_env,
        )
        base_config = (candidate / ".git/config").read_text(encoding="utf-8")
        for snippet in (
            '[filter ""]\n\tsmudge = "cat"\n',
            '[hook ""]\n\tevent = post-index-change\n\tcommand = "true"\n',
        ):
            with self.subTest(snippet=snippet):
                (candidate / ".git/config").write_text(
                    base_config + snippet, encoding="utf-8"
                )
                with self.assertRaisesRegex(
                    SupportError, "unsafe candidate Git configuration"
                ):
                    SUPPORT.run_candidate_git(
                        candidate,
                        ["ls-files"],
                        error_factory=SupportError,
                        operation="enumerate fixture",
                        runtime_policy="host-compatible",
                    )

        marker = self.root / "candidate-hook-ran"
        (candidate / ".git/config").write_text(
            base_config
            + '[hook "probe"]\n'
            + "\tevent = reference-transaction\n"
            + f'\tcommand = "touch {marker}"\n'
            + "\tenabled = true\n"
            + '[hook "reference-transaction"]\n'
            + "\tenabled = true\n",
            encoding="utf-8",
        )
        runtime = SUPPORT._bind_candidate_git_runtime(
            candidate, error_factory=SupportError, runtime_policy="host-compatible"
        )
        SUPPORT._run_candidate_git_raw(
            candidate,
            ["update-ref", "refs/heads/probe", "HEAD"],
            error_factory=SupportError,
            operation="update probe ref",
            runtime=runtime,
        )
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
