"""Consumer checks for the Cursor-leg evidence CLI.

Consumer: the grader of one fresh Cursor Agent CLI run in installed-member
acceptance. From the run's recorded ``--output-format stream-json`` transcript
and the host's folders, the grader must be able to tell which copy of a Skill
the run loaded, which of the installed candidate's files it was given, what
tools it used, how it ended, and which other copies of the member and Skill
Cursor could have reached.

Each test drives the CLI as the grader does and checks the JSON it prints.
The transcripts use the event shapes that Cursor Agent CLI 2026.12.02-5c6ebdc
writes (read statically from its bundle): a ``system``/``init`` event with
``apiKeySource``, ``cwd``, ``session_id``, ``model``, and ``permissionMode``;
``tool_call`` events whose ``tool_call`` is the protobuf JSON form of the tool
call (``{"readToolCall": {"args": {"path": ...}, "result": ...}}``); and a
``result``/``success`` event. No real Cursor recording existed when these were
written, so field shapes beyond what the bundle shows remain unproved.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parent.parent / "scripts" / "cursor_leg_evidence.py"
SESSION = "11111111-2222-4333-8444-555555555555"
SKILL = "configuring-repositories"
SKILL_BODY = "---\nname: configuring-repositories\ndescription: Configure.\n---\n\n# Body\n"
REFERENCE_BODY = "# Rulesets\n"


def sha(data):
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def run(*arguments):
    completed = subprocess.run(
        [sys.executable, str(CLI), *arguments],
        capture_output=True, text=True, check=False,
    )
    return completed


def observe(*arguments, expect=0):
    completed = run(*arguments)
    if completed.returncode != expect:
        raise AssertionError(
            f"exit {completed.returncode}, expected {expect}\n"
            f"stdout: {completed.stdout}\nstderr: {completed.stderr}")
    return json.loads(completed.stdout)


def write(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    return path


def make_member(root, *, version="0.1.0-alpha.1", skill_body=SKILL_BODY,
                reference_body=REFERENCE_BODY, manifests=(".cursor-plugin/plugin.json",)):
    for manifest in manifests:
        write(root / manifest, json.dumps({"name": "mergecraft", "version": version}))
    write(root / "skills" / SKILL / "SKILL.md", skill_body)
    write(root / "skills" / SKILL / "references" / "rulesets.md", reference_body)
    write(root / "skills" / "getting-prs-merged" / "SKILL.md", "---\nname: getting-prs-merged\n---\n")
    return root


# Event builders: the shapes Cursor Agent CLI 2026.12.02-5c6ebdc writes.

def init(cwd, session=SESSION, **extra):
    event = {"type": "system", "subtype": "init", "apiKeySource": "login",
             "cwd": str(cwd), "session_id": session, "model": "Fixture Model",
             "permissionMode": "default"}
    event.update(extra)
    return event


def user(text="Set up the repository's merge settings.", session=SESSION):
    return {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]},
            "session_id": session}


def tool(kind, args, call_id, subtype="started", result=None, session=SESSION, **extra):
    body = {"args": args}
    if result is not None:
        body["result"] = result
    event = {"type": "tool_call", "subtype": subtype, "call_id": call_id,
             "tool_call": {kind: body, "hookAdditionalContexts": []},
             "model_call_id": "model-call-1", "session_id": session, "timestamp_ms": 1}
    event.update(extra)
    return event


def read(path, call_id, content=None, error=None, session=SESSION, **args):
    started = tool("readToolCall", {"path": str(path), **args}, call_id, session=session)
    if content is None and error is None:
        return [started]
    if error is not None:
        outcome = {"error": {"errorMessage": error}}
    else:
        outcome = {"success": {"content": content, "isEmpty": content == "",
                               "exceededLimit": False, "totalLines": content.count("\n"),
                               "fileSize": str(len(content.encode())), "path": str(path),
                               "relatedCursorRulePaths": [], "relatedCursorRules": []}}
    completed = tool("readToolCall", {"path": str(path), **args}, call_id,
                     subtype="completed", result=outcome, session=session)
    return [started, completed]


def result(text="Done.", session=SESSION):
    return {"type": "result", "subtype": "success", "duration_ms": 1200, "duration_api_ms": 1200,
            "is_error": False, "result": text, "session_id": session, "request_id": "request-1"}


def transcript(path, *events):
    lines = []
    for event in events:
        for item in (event if isinstance(event, list) else [event]):
            lines.append(json.dumps(item))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class StreamReaderTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.candidate = make_member(self.root / "home/.cursor/plugins/local/mergecraft")
        self.skill_dir = self.candidate / "skills" / SKILL
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()

    def tearDown(self):
        self.directory.cleanup()

    def read_stream(self, path, skill=SKILL, expect=0):
        return observe("read-stream", str(path), "--candidate-root", str(self.candidate),
                       "--skill", skill, expect=expect)

    def test_reports_the_candidate_skill_and_the_files_it_delivered(self):
        path = transcript(
            self.root / "run.jsonl",
            init(self.workspace), user(),
            read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY),
            read(self.skill_dir / "references/rulesets.md", "c2", content=REFERENCE_BODY),
            result("Settings changed and read back."),
        )

        observed = self.read_stream(path)

        self.assertEqual(observed["start"], {
            "session_id": SESSION, "model": "Fixture Model", "apiKeySource": "login",
            "cwd": str(self.workspace), "permissionMode": "default", "unreviewed_fields": []})
        self.assertEqual(observed["result"]["text"], "Settings changed and read back.")
        self.assertTrue(observed["result"]["present"])
        self.assertTrue(observed["complete"])
        loaded = observed["candidate_skill"]
        self.assertTrue(loaded["loaded_from_candidate"])
        self.assertIs(loaded["delivered_candidate_body"], True)
        self.assertEqual(loaded["other_copies_loaded"], [])
        self.assertEqual(
            [(item["relative"], item["status"], item["content_matches_candidate"])
             for item in loaded["files_read"]],
            [("SKILL.md", "delivered", True), ("references/rulesets.md", "delivered", True)])
        self.assertEqual(loaded["files_not_read"], [])
        self.assertEqual(observed["tool_inventory"]["counts"], {"readToolCall": 2})
        self.assertEqual(observed["transcript_sha256"], sha(path.read_bytes()))

    def test_a_wrong_expected_skill_is_not_reported_as_loaded(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path, skill="getting-prs-merged")

        self.assertFalse(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertIs(observed["candidate_skill"]["delivered_candidate_body"], False)
        self.assertEqual(observed["candidate_skill"]["files_not_read"], ["SKILL.md"])

    def test_a_same_named_skill_from_another_copy_is_attributed_to_that_copy(self):
        other = make_member(self.root / "home/.claude/plugins/synced/a/mergecraft")
        other_skill = other / "skills" / SKILL / "SKILL.md"
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(other_skill, "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        self.assertFalse(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertIs(observed["candidate_skill"]["delivered_candidate_body"], False)
        self.assertEqual(observed["candidate_skill"]["other_copies_loaded"], [str(other_skill)])
        self.assertEqual(
            [(load["skill"], load["provider"], load["status"]) for load in observed["skill_loads"]],
            [(SKILL, "other", "delivered")])

    def test_failed_and_unfinished_reads_are_not_deliveries(self):
        path = transcript(
            self.root / "run.jsonl", init(self.workspace),
            read(self.skill_dir / "SKILL.md", "c1", error="File not found"),
            read(self.skill_dir / "references/rulesets.md", "c2"),
            result())

        observed = self.read_stream(path)

        self.assertFalse(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertEqual(
            [(item["relative"], item["status"]) for item in observed["candidate_skill"]["files_read"]],
            [("SKILL.md", "error"), ("references/rulesets.md", "unfinished")])
        self.assertEqual(observed["skill_loads"][0]["error"], "File not found")
        self.assertEqual(observed["candidate_skill"]["files_not_read"],
                         ["SKILL.md", "references/rulesets.md"])

    def test_sibling_prefixes_and_parent_traversal_are_not_the_candidate(self):
        sibling = make_member(self.root / "home/.cursor/plugins/local/mergecraft-old")
        escaped = f"{self.candidate}/skills/../../mergecraft-old/skills/{SKILL}/SKILL.md"
        path = transcript(
            self.root / "run.jsonl", init(self.workspace),
            read(sibling / "skills" / SKILL / "SKILL.md", "c1", content=SKILL_BODY),
            read(escaped, "c2", content=SKILL_BODY),
            result())

        observed = self.read_stream(path)

        self.assertFalse(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertEqual([load["provider"] for load in observed["skill_loads"]], ["other", "other"])
        self.assertEqual(observed["skill_loads"][1]["path"],
                         str(sibling / "skills" / SKILL / "SKILL.md"))

    def test_changed_bytes_at_the_candidate_path_are_not_the_candidate_body(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content="stale body\n"), result())

        observed = self.read_stream(path)

        self.assertTrue(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertIs(observed["candidate_skill"]["delivered_candidate_body"], False)
        load = observed["skill_loads"][0]
        self.assertEqual(load["content_sha256"], sha("stale body\n"))
        self.assertEqual(load["candidate_sha256"], sha(SKILL_BODY))
        self.assertFalse(load["content_matches_candidate"])

    def test_partial_reads_do_not_claim_a_full_body_match(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content="# Body\n", offset=5, limit=1),
                          result())

        observed = self.read_stream(path)

        load = observed["skill_loads"][0]
        self.assertTrue(load["partial"])
        self.assertIsNone(load["content_matches_candidate"])
        self.assertIsNone(observed["candidate_skill"]["delivered_candidate_body"])

    def test_relative_read_paths_resolve_against_the_start_directory(self):
        path = transcript(self.root / "run.jsonl", init(self.candidate),
                          read(f"skills/{SKILL}/SKILL.md", "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        self.assertTrue(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertEqual(observed["skill_loads"][0]["path"], str(self.skill_dir / "SKILL.md"))

    def test_tool_use_is_reported_without_shell_environment_snapshots(self):
        shell_result = {"success": {"exitCode": 0, "stdout": "ok", "stderr": ""}}
        path = transcript(
            self.root / "run.jsonl", init(self.workspace),
            tool("shellToolCall", {"command": f"cat {self.skill_dir}/SKILL.md"}, "s1"),
            tool("shellToolCall", {"command": f"cat {self.skill_dir}/SKILL.md"}, "s1",
                 subtype="completed", result=shell_result, env="SECRET_TOKEN=do-not-copy"),
            tool("mcpToolCall", {"name": "github-get", "providerIdentifier": "github",
                                 "toolName": "get_repository"}, "m1"),
            tool("lsToolCall", {"path": str(self.candidate / "skills")}, "l1"),
            {"type": "future_event", "session_id": SESSION},
            result())

        completed = run("read-stream", str(path), "--candidate-root", str(self.candidate),
                        "--skill", SKILL)

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn("SECRET_TOKEN", completed.stdout)
        observed = json.loads(completed.stdout)
        self.assertEqual(observed["tool_inventory"]["counts"],
                         {"lsToolCall": 1, "mcpToolCall": 1, "shellToolCall": 1})
        self.assertEqual(observed["tool_inventory"]["mcp_tools"], ["github:get_repository"])
        self.assertEqual(observed["shell_commands"], [f"cat {self.skill_dir}/SKILL.md"])
        self.assertFalse(observed["candidate_skill"]["loaded_from_candidate"])
        self.assertIn({"tool": "lsToolCall", "path": str(self.candidate / "skills"),
                       "provider": "candidate", "call_id": "l1"}, observed["path_evidence"])
        self.assertEqual(observed["unrecognized_events"], ["future_event"])

    def test_a_run_without_a_result_is_incomplete(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY))

        observed = self.read_stream(path)

        self.assertFalse(observed["complete"])
        self.assertEqual(observed["result"], {"present": False})

    def test_refuses_transcripts_that_are_not_one_session(self):
        cases = {
            "mixed sessions": [init(self.workspace),
                               read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY,
                                    session="other-session"), result()],
            "two starts": [init(self.workspace), init(self.workspace), result()],
            "no start": [read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY), result()],
            "two results": [init(self.workspace), result(), result()],
        }
        for label, events in cases.items():
            with self.subTest(label):
                path = transcript(self.root / f"{label}.jsonl", *events)
                completed = run("read-stream", str(path), "--candidate-root",
                                str(self.candidate), "--skill", SKILL)
                self.assertEqual(completed.returncode, 1, completed.stdout)
                self.assertEqual(json.loads(completed.stdout)["status"], "rejected")

    def test_refuses_lines_that_are_not_json_events(self):
        path = self.root / "run.jsonl"
        path.write_text(json.dumps(init(self.workspace)) + "\nWarning: stderr mixed in\n")

        completed = run("read-stream", str(path), "--candidate-root", str(self.candidate),
                        "--skill", SKILL)

        self.assertEqual(completed.returncode, 1)
        self.assertIn("line 2", json.loads(completed.stdout)["reason"])


class ShadowingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.candidate = make_member(self.home / ".cursor/plugins/local/mergecraft")

    def tearDown(self):
        self.directory.cleanup()

    def shadowing(self):
        return observe("check-shadowing", "--skill", SKILL, "--plugin", "mergecraft",
                       "--candidate-root", str(self.candidate), "--home", str(self.home),
                       "--workspace", str(self.workspace))

    def copy_for(self, observed, skill_dir):
        matches = [copy for copy in observed["copies"] if copy["skill_dir"] == str(skill_dir)]
        self.assertEqual(len(matches), 1, [copy["skill_dir"] for copy in observed["copies"]])
        return matches[0]

    def test_lists_every_copy_with_its_family_version_and_byte_equality(self):
        synced = make_member(self.home / ".claude/plugins/synced/a/mergecraft~g2",
                             version="0.1.0-trunk", manifests=(".claude-plugin/plugin.json",))
        standalone = self.home / ".agents/skills" / SKILL
        write(standalone / "SKILL.md", SKILL_BODY)
        write(standalone / "references/rulesets.md", "# Older rulesets\n")
        codex = write(self.home / ".codex/skills/repo-config/SKILL.md",
                      "---\nname: configuring-repositories\n---\nother\n").parent
        nested = self.workspace / "packages/app/.cursor/skills" / SKILL
        write(nested / "SKILL.md", SKILL_BODY)
        write(nested / "references/rulesets.md", REFERENCE_BODY)
        write(self.home / ".claude/skills/unrelated/SKILL.md", "---\nname: unrelated\n---\n")

        observed = self.shadowing()

        candidate = self.copy_for(observed, self.candidate / "skills" / SKILL)
        self.assertTrue(candidate["is_candidate"])
        self.assertEqual((candidate["family"], candidate["scope"]), (".cursor/plugins", "user"))
        copy = self.copy_for(observed, synced / "skills" / SKILL)
        self.assertEqual((copy["family"], copy["scope"], copy["kind"]),
                         (".claude/plugins", "user", "plugin-skill"))
        self.assertEqual(copy["manifest"], {"file": ".claude-plugin/plugin.json",
                                            "name": "mergecraft", "version": "0.1.0-trunk"})
        self.assertEqual((copy["is_candidate"], copy["skill_md_equal"], copy["skill_tree_equal"]),
                         (False, True, True))
        copy = self.copy_for(observed, standalone)
        self.assertEqual((copy["family"], copy["kind"]), (".agents/skills", "standalone-skill"))
        self.assertEqual((copy["skill_md_equal"], copy["skill_tree_equal"]), (True, False))
        self.assertEqual(copy["differences"], [{"path": "references/rulesets.md", "kind": "changed"}])
        copy = self.copy_for(observed, codex)
        self.assertEqual((copy["frontmatter_name"], copy["skill_md_equal"]), (SKILL, False))
        copy = self.copy_for(observed, nested)
        self.assertEqual((copy["family"], copy["scope"], copy["skill_tree_equal"]),
                         (".cursor/skills", "workspace", True))
        self.assertEqual(len(observed["copies"]), 5)
        self.assertEqual(observed["candidate"]["skill_md_sha256"], sha(SKILL_BODY))
        roots = {(root["scope"], root["family"]): root["present"] for root in observed["roots"]}
        self.assertEqual(len([key for key in roots if key[0] == "user"]), 9)
        self.assertTrue(roots[("user", ".claude/plugins")])
        self.assertFalse(roots[("user", ".grok/skills")])

    def test_reports_symlinks_and_where_they_lead(self):
        outside = make_member(self.root / "elsewhere/mergecraft")
        (self.home / ".claude/skills").mkdir(parents=True)
        (self.home / ".claude/skills" / SKILL).symlink_to(outside / "skills" / SKILL)
        (self.home / ".cursor/plugins/local/linked").symlink_to(outside)
        (self.home / ".agents/skills").mkdir(parents=True)
        (self.home / ".agents/skills/loop").symlink_to(self.home / ".agents/skills")

        observed = self.shadowing()

        copy = self.copy_for(observed, self.home / ".claude/skills" / SKILL)
        self.assertEqual(copy["via_symlinks"], [{
            "link": str(self.home / ".claude/skills" / SKILL),
            "target": str(outside / "skills" / SKILL), "outside_root": True}])
        local = {item["name"]: item for item in observed["local_plugins"]}
        self.assertEqual(local["linked"]["symlink_target"], str(outside))
        self.assertTrue(local["linked"]["target_outside_local"])
        self.assertFalse(local["mergecraft"]["target_outside_local"])
        self.assertEqual(local["mergecraft"]["manifest"]["version"], "0.1.0-alpha.1")
        links = {item["link"]: item for item in observed["symlinks"]}
        self.assertIn(str(self.home / ".agents/skills/loop"), links)
        self.assertFalse(links[str(self.home / ".agents/skills/loop")]["followed"])

    def test_reports_member_folders_that_lack_the_skill_and_claude_install_records(self):
        bare = self.home / ".claude/plugins/cache/market/mergecraft/0.0.9"
        write(bare / ".claude-plugin/plugin.json", json.dumps({"name": "mergecraft", "version": "0.0.9"}))
        listed = make_member(self.home / ".claude/plugins/cache/market/mergecraft/0.1.0",
                             manifests=(".claude-plugin/plugin.json",))
        write(self.home / ".claude/plugins/installed_plugins.json", json.dumps({
            "version": 2,
            "plugins": {"mergecraft@market": [{"scope": "user", "installPath": str(listed)}]}}))

        observed = self.shadowing()

        folders = {item["path"]: item for item in observed["plugin_folders"]}
        self.assertEqual(set(folders), {str(self.candidate), str(bare), str(listed)})
        self.assertTrue(folders[str(self.candidate)]["is_candidate"])
        self.assertFalse(folders[str(bare)]["has_skill"])
        self.assertTrue(folders[str(listed)]["has_skill"])
        self.assertTrue(self.copy_for(observed, listed / "skills" / SKILL)
                        ["listed_in_claude_installed_plugins"])

    def test_leaves_every_scanned_folder_unchanged(self):
        make_member(self.home / ".claude/plugins/synced/a/mergecraft")
        write(self.workspace / ".agents/skills" / SKILL / "SKILL.md", SKILL_BODY)

        def snapshot():
            entries = []
            for base in (self.home, self.workspace):
                for path in sorted(base.rglob("*")):
                    status = path.lstat()
                    entries.append((str(path), status.st_mode, status.st_size, status.st_mtime_ns))
            return entries

        before = snapshot()
        self.shadowing()
        self.assertEqual(snapshot(), before)


class InstalledMemberTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.candidate = make_member(self.root / "candidate/plugins/mergecraft")
        write(self.candidate / "scripts/run.py", "print('x')\n", mode=0o755)
        self.installed = self.root / "home/.cursor/plugins/local/mergecraft"

    def tearDown(self):
        self.directory.cleanup()

    def check(self, expect):
        return observe("check-installed", "--installed", str(self.installed),
                       "--candidate", str(self.candidate), expect=expect)

    def install_copy(self):
        for source in sorted(self.candidate.rglob("*")):
            if source.is_file():
                target = self.installed / source.relative_to(self.candidate)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
                target.chmod(source.stat().st_mode & 0o777)

    def test_an_exact_installed_copy_matches_the_candidate(self):
        self.install_copy()

        observed = self.check(expect=0)

        self.assertTrue(observed["equal"])
        self.assertEqual(observed["files"]["matching"], 5)
        for key in ("changed", "missing", "extra", "mode_changed", "symlinks"):
            self.assertEqual(observed["files"][key], [], key)
        self.assertEqual(observed["manifests"]["installed"],
                         {"file": ".cursor-plugin/plugin.json", "name": "mergecraft",
                          "version": "0.1.0-alpha.1"})

    def test_reports_changed_missing_extra_and_mode_differences(self):
        self.install_copy()
        changed = self.installed / "skills" / SKILL / "SKILL.md"
        changed.write_text("stale\n")
        (self.installed / "skills" / SKILL / "references/rulesets.md").unlink()
        write(self.installed / "skills" / SKILL / "agents/openai.yaml", "x: 1\n")
        (self.installed / "scripts/run.py").chmod(0o644)

        observed = self.check(expect=3)

        files = observed["files"]
        self.assertFalse(observed["equal"])
        self.assertEqual(files["changed"], [{
            "path": f"skills/{SKILL}/SKILL.md", "installed_sha256": sha("stale\n"),
            "candidate_sha256": sha(SKILL_BODY)}])
        self.assertEqual(files["missing"], [{"path": f"skills/{SKILL}/references/rulesets.md",
                                             "candidate_sha256": sha(REFERENCE_BODY)}])
        self.assertEqual(files["extra"], [{"path": f"skills/{SKILL}/agents/openai.yaml",
                                           "installed_sha256": sha("x: 1\n")}])
        self.assertEqual(files["mode_changed"], [{"path": "scripts/run.py",
                                                  "installed_mode": "0644",
                                                  "candidate_mode": "0755"}])

    def test_a_different_candidate_version_does_not_match(self):
        self.install_copy()
        other = make_member(self.root / "other/mergecraft", version="0.1.0-alpha.2",
                            skill_body=SKILL_BODY + "new\n")

        completed = run("check-installed", "--installed", str(self.installed),
                        "--candidate", str(other))

        self.assertEqual(completed.returncode, 3)
        observed = json.loads(completed.stdout)
        self.assertEqual(observed["manifests"]["candidate"]["version"], "0.1.0-alpha.2")
        self.assertIn(".cursor-plugin/plugin.json",
                      [item["path"] for item in observed["files"]["changed"]])

    def test_reports_symlinks_in_the_installed_folder_without_following_them(self):
        self.install_copy()
        outside = write(self.root / "elsewhere/secret.md", "outside\n")
        reference = self.installed / "skills" / SKILL / "references/rulesets.md"
        reference.unlink()
        reference.symlink_to(outside)

        observed = self.check(expect=3)

        self.assertEqual(observed["files"]["symlinks"], [{
            "side": "installed", "path": f"skills/{SKILL}/references/rulesets.md",
            "target": str(outside)}])
        self.assertEqual([item["path"] for item in observed["files"]["missing"]],
                         [f"skills/{SKILL}/references/rulesets.md"])

    def test_an_installed_folder_that_is_a_link_or_absent_is_reported(self):
        observed = self.check(expect=3)
        self.assertFalse(observed["installed"]["present"])
        self.assertEqual(len(observed["files"]["missing"]), 5)

        self.installed.parent.mkdir(parents=True)
        self.installed.symlink_to(self.candidate)
        observed = self.check(expect=3)
        self.assertEqual(observed["installed"]["symlink_target"], str(self.candidate))
        self.assertTrue(observed["installed"]["present"])

    def test_refuses_a_missing_candidate(self):
        completed = run("check-installed", "--installed", str(self.installed),
                        "--candidate", str(self.root / "absent"))

        self.assertEqual(completed.returncode, 1)
        self.assertEqual(json.loads(completed.stdout)["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
