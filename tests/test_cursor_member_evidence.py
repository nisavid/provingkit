"""Consumer checks for the evidence CLI for installed members in Cursor.

Consumer: the grader of one fresh Cursor Agent CLI run in installed-member
acceptance. From the run's recorded ``--output-format stream-json`` transcript
and the host's folders, the grader must be able to tell which copy of a Skill
the run read, which of the installed copy's files it was given, what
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

import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock


REPOSITORY = Path(__file__).resolve().parent.parent
CLI = REPOSITORY / "scripts" / "cursor_member_evidence.py"
PROJECTOR = REPOSITORY / "scripts" / "build_release_artifacts.py"
GIT = shutil.which("git")
EACCES = os.strerror(errno.EACCES)
ENOENT = os.strerror(errno.ENOENT)
NOT_GRADED = "not graded: install route not supported"
# What check-shadowing records of git rev-parse: a repository found, or git's fatal
# "not a git repository" status.
GIT_FOUND_REPOSITORY = {"exit_status": 0, "error": None}
GIT_FOUND_NO_REPOSITORY = {"exit_status": 128, "error": None}
SESSION = "11111111-2222-4333-8444-555555555555"
SKILL = "configuring-repositories"
SKILL_BODY = "---\nname: configuring-repositories\ndescription: Configure.\n---\n\n# Body\n"
REFERENCE_BODY = "# Rulesets\n"
# A stand-in for Cursor's executable: if anything ran it, it would leave a file.
CLIENT_BODY = '#!/bin/sh\ntouch "$(dirname "$0")/client-ran"\n'


def sha(data):
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def run(*arguments, timeout=60):
    completed = subprocess.run(
        [sys.executable, str(CLI), *arguments],
        capture_output=True, text=True, check=False, timeout=timeout,
    )
    return completed


def git(*arguments, cwd=None):
    """Run git without GIT_DIR or GIT_WORK_TREE, which a git hook can export."""
    environment = {name: value for name, value in os.environ.items()
                   if name not in ("GIT_DIR", "GIT_WORK_TREE")}
    return subprocess.run([GIT, *arguments], cwd=cwd, env=environment,
                          capture_output=True, text=True, check=False)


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


def derivative(folder, member_dir, *, member="mergecraft", version="0.1.0-alpha.1",
               target="agent-plugins"):
    """A DERIVATIVE.json in member_zip.py's shape, describing member_dir's tree."""
    entries = []
    for path in sorted(member_dir.rglob("*")):
        relative = path.relative_to(member_dir).as_posix()
        status = path.lstat()
        directory = stat.S_ISDIR(status.st_mode)
        data = b"" if directory else path.read_bytes()
        entries.append({"path": relative + ("/" if directory else ""),
                        "projection_path": f"plugins/{member}/{relative}",
                        "kind": "directory" if directory else "file",
                        "mode": f"{stat.S_IMODE(status.st_mode):04o}", "bytes": len(data),
                        "sha256": None if directory else sha(data)})
    entries.sort(key=lambda entry: entry["path"].rstrip("/"))
    record = {"schema": "provingkit-member-zip-derivative-v1", "target": target,
              "member": member, "identity": {"version": version},
              "member_root": {"path": f"plugins/{member}",
                              "mode": f"{stat.S_IMODE(member_dir.stat().st_mode):04o}"},
              "entries": entries,
              "zip": {"name": f"provingkit-{member}-{version}.zip", "sha256": "ab" * 32,
                      "bytes": 1}}
    path = folder / "DERIVATIVE.json"
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")) + "\n", encoding="utf-8")
    return path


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
                               "fileSize": str(len(content.encode("utf-8", "surrogatepass"))),
                               "path": str(path),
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
        self.installed = make_member(self.root / "home/.cursor/plugins/local/mergecraft")
        self.skill_dir = self.installed / "skills" / SKILL
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.client = write(self.root / "bin/agent-2026.12.02", CLIENT_BODY, mode=0o755)

    def tearDown(self):
        self.directory.cleanup()

    def stream_arguments(self, path, skill=SKILL, client=None):
        return ("read-stream", str(path), "--installed-root", str(self.installed),
                "--skill", skill, "--client", str(client or self.client))

    def run_stream(self, path, **options):
        return run(*self.stream_arguments(path, **options))

    def read_stream(self, path, skill=SKILL, expect=0, client=None):
        return observe(*self.stream_arguments(path, skill, client), expect=expect)

    def test_reports_the_installed_skill_and_the_files_it_delivered(self):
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
        loaded = observed["installed_skill"]
        self.assertIs(loaded["read_from_installed"], True)
        self.assertIs(loaded["installed_body_read"], True)
        self.assertEqual(loaded["other_copies_read_by_read_tool"], [])
        self.assertEqual(
            [(item["relative"], item["status"], item["content_matches_installed"])
             for item in loaded["files_read"]],
            [("SKILL.md", "delivered", True), ("references/rulesets.md", "delivered", True)])
        self.assertEqual(loaded["files_not_read_by_read_tool"], [])
        self.assertEqual(observed["tool_inventory"]["counts"], {"readToolCall": 2})
        self.assertEqual(observed["transcript_sha256"], sha(path.read_bytes()))
        self.assertEqual(observed["contract"], "cursor-member-stream-observation-v1")

    def test_a_wrong_expected_skill_is_not_reported_as_read(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path, skill="getting-prs-merged")

        self.assertIsNone(observed["installed_skill"]["read_from_installed"])
        self.assertIsNone(observed["installed_skill"]["installed_body_read"])
        self.assertEqual(observed["installed_skill"]["files_not_read_by_read_tool"], ["SKILL.md"])

    def test_a_same_named_skill_from_another_copy_is_attributed_to_that_copy(self):
        other = make_member(self.root / "home/.claude/plugins/synced/a/mergecraft")
        other_skill = other / "skills" / SKILL / "SKILL.md"
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(other_skill, "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        self.assertIsNone(observed["installed_skill"]["read_from_installed"])
        self.assertIsNone(observed["installed_skill"]["installed_body_read"])
        self.assertEqual(observed["installed_skill"]["other_copies_read_by_read_tool"], [str(other_skill)])
        self.assertEqual(
            [(load["skill"], load["provider"], load["status"]) for load in observed["skill_reads"]],
            [(SKILL, "other", "delivered")])

    def test_a_cloud_skill_read_is_attributed_to_another_copy(self):
        cloud = self.root / "home/.cursor/cloud-skills" / f"{SKILL}.md"
        write(cloud, SKILL_BODY)
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(cloud, "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        self.assertEqual(observed["installed_skill"]["other_copies_read_by_read_tool"], [str(cloud)])
        self.assertEqual(
            [(load["path"], load["skill"], load["provider"], load["status"])
             for load in observed["skill_reads"]],
            [(str(cloud), SKILL, "other", "delivered")])

    def test_another_copy_is_matched_by_cursors_normalized_skill_name(self):
        renamed = self.root / "home/.codex/skills/Repo Config/SKILL.md"
        body = "---\nname: Configuring Repositories\n---\nold body\n"
        write(renamed, body)
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(renamed, "c1", content=body), result())

        observed = self.read_stream(path)

        self.assertEqual(observed["installed_skill"]["other_copies_read_by_read_tool"], [str(renamed)])

    def test_a_renamed_copy_is_known_by_the_name_in_the_content_it_delivered(self):
        renamed = self.root / "home/.codex/skills/repo-config/SKILL.md"
        body = "---\nname: configuring-repositories\ndescription: Old.\n---\nold body\n"
        write(renamed, body)
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(renamed, "c1", content=body), result())

        observed = self.read_stream(path)

        self.assertEqual(observed["installed_skill"]["other_copies_read_by_read_tool"], [str(renamed)])
        self.assertEqual([(load["skill"], load["frontmatter_name"]) for load in observed["skill_reads"]],
                         [("repo-config", SKILL)])

    def test_failed_and_unfinished_reads_are_not_deliveries(self):
        path = transcript(
            self.root / "run.jsonl", init(self.workspace),
            read(self.skill_dir / "SKILL.md", "c1", error="File not found"),
            read(self.skill_dir / "references/rulesets.md", "c2"),
            result())

        observed = self.read_stream(path)

        self.assertIsNone(observed["installed_skill"]["read_from_installed"])
        self.assertEqual(
            [(item["relative"], item["status"]) for item in observed["installed_skill"]["files_read"]],
            [("SKILL.md", "error"), ("references/rulesets.md", "unfinished")])
        self.assertEqual(observed["skill_reads"][0]["error"], "File not found")
        self.assertEqual(observed["installed_skill"]["files_not_read_by_read_tool"],
                         ["SKILL.md", "references/rulesets.md"])

    def test_sibling_prefixes_and_parent_traversal_are_not_the_installed_copy(self):
        sibling = make_member(self.root / "home/.cursor/plugins/local/mergecraft-old")
        escaped = f"{self.installed}/skills/../../mergecraft-old/skills/{SKILL}/SKILL.md"
        path = transcript(
            self.root / "run.jsonl", init(self.workspace),
            read(sibling / "skills" / SKILL / "SKILL.md", "c1", content=SKILL_BODY),
            read(escaped, "c2", content=SKILL_BODY),
            result())

        observed = self.read_stream(path)

        self.assertIsNone(observed["installed_skill"]["read_from_installed"])
        self.assertEqual([load["provider"] for load in observed["skill_reads"]], ["other", "other"])
        self.assertEqual(observed["skill_reads"][1]["path"],
                         str(sibling / "skills" / SKILL / "SKILL.md"))

    def test_changed_bytes_at_the_installed_path_are_not_the_installed_body(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content="stale body\n"), result())

        observed = self.read_stream(path)

        self.assertIs(observed["installed_skill"]["read_from_installed"], True)
        self.assertIs(observed["installed_skill"]["installed_body_read"], False)
        load = observed["skill_reads"][0]
        self.assertEqual(load["content_sha256"], sha("stale body\n"))
        self.assertEqual(load["installed_sha256"], sha(SKILL_BODY))
        self.assertFalse(load["content_matches_installed"])

    def test_partial_reads_do_not_claim_a_full_body_match(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content="# Body\n", offset=5, limit=1),
                          result())

        observed = self.read_stream(path)

        load = observed["skill_reads"][0]
        self.assertTrue(load["partial"])
        self.assertIsNone(load["content_matches_installed"])
        self.assertIs(observed["installed_skill"]["read_from_installed"], True)
        self.assertIsNone(observed["installed_skill"]["installed_body_read"])
        note = next((note for note in observed["notes"] if "installed_body_read is true" in note),
                    None)
        self.assertIsNotNone(note, observed["notes"])
        rule = next(sentence for sentence in note.split(". ")
                    if sentence.startswith("read_from_installed"))
        self.assertIn("no delivered read-tool read", rule)
        self.assertNotIn("complete", rule)
        mixed = transcript(self.root / "mixed.jsonl", init(self.workspace),
                           read(self.skill_dir / "SKILL.md", "c1", content="stale body\n"),
                           read(self.skill_dir / "SKILL.md", "c2", content="# Body\n",
                                offset=5, limit=1),
                           result())
        self.assertIsNone(self.read_stream(mixed)["installed_skill"]["installed_body_read"])

    def test_a_double_slash_path_to_the_installed_skill_counts_as_read_from_installed(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(f"/{self.skill_dir}/SKILL.md", "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        self.assertIs(observed["installed_skill"]["read_from_installed"], True)
        self.assertIs(observed["installed_skill"]["installed_body_read"], True)

    def test_an_unrecognized_tool_call_key_is_reported_and_keeps_the_read(self):
        events = read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY)
        for event in events:
            event["tool_call"]["newMeta"] = {"origin": "future"}
        path = transcript(self.root / "run.jsonl", init(self.workspace), events, result())

        observed = self.read_stream(path)

        self.assertIs(observed["installed_skill"]["read_from_installed"], True)
        self.assertEqual(observed["tool_inventory"]["counts"], {"readToolCall": 1})
        self.assertEqual(observed["unrecognized_tool_call_keys"], ["newMeta"])

    def test_states_what_a_transcript_cannot_show_about_skill_content(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace), result())

        observed = self.read_stream(path)

        self.assertTrue(any("request" in note and "check-shadowing" in note
                            for note in observed["notes"]), observed["notes"])
        self.assertTrue(any("SKILL.md" in item for item in observed["open_items"]),
                        observed["open_items"])
        # What the notes say of Cursor names the build it was read from.
        self.assertTrue(any("Cursor Agent CLI 2026.12.02-5c6ebdc" in note
                            for note in observed["notes"]), observed["notes"])

    def test_relative_read_paths_resolve_against_the_start_directory(self):
        path = transcript(self.root / "run.jsonl", init(self.installed),
                          read(f"skills/{SKILL}/SKILL.md", "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        self.assertIs(observed["installed_skill"]["read_from_installed"], True)
        self.assertEqual(observed["skill_reads"][0]["path"], str(self.skill_dir / "SKILL.md"))

    def test_tool_use_is_reported_without_shell_environment_snapshots(self):
        shell_result = {"success": {"exitCode": 0, "stdout": "ok", "stderr": ""}}
        path = transcript(
            self.root / "run.jsonl", init(self.workspace),
            tool("shellToolCall", {"command": f"cat {self.skill_dir}/SKILL.md"}, "s1"),
            tool("shellToolCall", {"command": f"cat {self.skill_dir}/SKILL.md"}, "s1",
                 subtype="completed", result=shell_result, env="SECRET_TOKEN=do-not-copy"),
            tool("mcpToolCall", {"name": "github-get", "providerIdentifier": "github",
                                 "toolName": "get_repository"}, "m1"),
            tool("lsToolCall", {"path": str(self.installed / "skills")}, "l1"),
            tool("grepToolCall", {"pattern": "rulesets"}, "g1"),
            {"type": "future_event", "session_id": SESSION},
            result())

        completed = self.run_stream(path)

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn("SECRET_TOKEN", completed.stdout)
        observed = json.loads(completed.stdout)
        self.assertEqual(observed["tool_inventory"]["counts"],
                         {"grepToolCall": 1, "lsToolCall": 1, "mcpToolCall": 1,
                          "shellToolCall": 1})
        self.assertEqual(observed["tool_inventory"]["mcp_tools"], ["github:get_repository"])
        self.assertEqual(observed["shell_commands"], [f"cat {self.skill_dir}/SKILL.md"])
        self.assertIsNone(observed["installed_skill"]["read_from_installed"])
        self.assertIn({"tool": "lsToolCall", "path": str(self.installed / "skills"),
                       "provider": "installed", "call_id": "l1"}, observed["path_evidence"])
        self.assertNotIn("g1", [item["call_id"] for item in observed["path_evidence"]])
        self.assertEqual(observed["unrecognized_events"], ["future_event"])
        note = next((note for note in observed["notes"] if "Only read-tool calls" in note), None)
        self.assertIsNotNone(note, observed["notes"])
        for phrase in ("shell_commands", "path_evidence", "tool_inventory", "names none",
                       "files_not_read_by_read_tool", "read_from_installed",
                       "listed in symlinks, special, and unreadable"):
            self.assertIn(phrase, note)

    def test_lists_the_installed_skills_links_special_and_unreadable_entries(self):
        references = self.skill_dir / "references"
        (references / "link.md").symlink_to("rulesets.md")
        os.mkfifo(references / "pipe")
        write(references / "locked.md", "locked\n", mode=0)
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY), result())

        observed = self.read_stream(path)

        loaded = observed["installed_skill"]
        self.assertEqual(loaded["symlinks"], ["references/link.md"])
        self.assertEqual(loaded["special"], ["references/pipe"])
        if os.geteuid() == 0:  # root reads files whatever their mode
            self.assertEqual(loaded["unreadable"], [])
        else:
            self.assertEqual(loaded["unreadable"],
                             [{"path": "references/locked.md", "error": EACCES}])
            self.assertEqual(loaded["files_not_read_by_read_tool"], ["references/rulesets.md"])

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
                completed = self.run_stream(path)
                self.assertEqual(completed.returncode, 1, completed.stdout)
                self.assertEqual(json.loads(completed.stdout)["status"], "rejected")

    def test_refuses_tool_calls_without_a_usable_call_id(self):
        started = tool("readToolCall", {"path": str(self.skill_dir / "SKILL.md")}, "x")
        cases = {"missing": None, "empty": "", "list": ["c1"], "number": 7}
        for label, call_id in cases.items():
            with self.subTest(label):
                event = dict(started)
                if call_id is None:
                    event.pop("call_id")
                else:
                    event["call_id"] = call_id
                path = transcript(self.root / f"id-{label}.jsonl", init(self.workspace), event, result())
                completed = self.run_stream(path)
                self.assertEqual(completed.returncode, 1, completed.stdout)
                observed = json.loads(completed.stdout)
                self.assertEqual(observed["status"], "rejected")
                self.assertIn("call_id", observed["reason"])

    def test_refuses_a_call_id_reused_for_another_path_or_tool(self):
        other = make_member(self.root / "home/.claude/plugins/synced/a/mergecraft")
        two_tools = tool("readToolCall", {"path": str(self.skill_dir / "SKILL.md")}, "c1")
        two_tools["tool_call"]["lsToolCall"] = {"args": {"path": str(self.skill_dir)}}
        cases = {
            "path": [read(other / "skills" / SKILL / "SKILL.md", "c1", content=SKILL_BODY),
                     read(self.skill_dir / "SKILL.md", "c1")],
            "tool": [read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY),
                     tool("lsToolCall", {"path": str(self.skill_dir / "SKILL.md")}, "c1")],
            "two tools": [two_tools],
            "two results": [read(self.skill_dir / "SKILL.md", "c1", content=SKILL_BODY),
                            read(self.skill_dir / "SKILL.md", "c1", content="other body\n")],
        }
        for label, events in cases.items():
            with self.subTest(label):
                path = transcript(self.root / f"reuse-{label}.jsonl", init(self.workspace),
                                  *events, result())
                completed = self.run_stream(path)
                self.assertEqual(completed.returncode, 1, completed.stdout)
                observed = json.loads(completed.stdout)
                self.assertEqual(observed["status"], "rejected")
                self.assertIn("c1", observed["reason"])

    def test_records_the_client_executable_without_running_it(self):
        link = self.root / "bin/cursor-agent"
        link.symlink_to(self.client)
        path = transcript(self.root / "run.jsonl", init(self.workspace), result())

        observed = self.read_stream(path, client=link)

        self.assertEqual(observed["client"], {
            "path": str(link), "resolved": str(self.client), "sha256": sha(CLIENT_BODY)})
        self.assertFalse((self.root / "bin/client-ran").exists())
        note = next((note for note in observed["notes"] if "does not name" in note), None)
        self.assertIsNotNone(note, observed["notes"])
        for phrase in ("same across Cursor builds", "folder holding the resolved executable"):
            self.assertIn(phrase, note)

    def test_omitting_the_client_is_a_usage_error(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace), result())

        completed = run("read-stream", str(path), "--installed-root", str(self.installed),
                        "--skill", SKILL)

        self.assertEqual(completed.returncode, 2, completed.stdout)
        self.assertIn("--client", completed.stderr)
        self.assertEqual(completed.stdout, "")
        # The description --help prints names every exit status.
        described = " ".join(run("--help").stdout.split())
        for status in ("0 when the observation was made", "3 when ``check-installed`` finds",
                       "4 when ``check-installed`` does not grade", "1 when an input is refused",
                       "2 when the command line is malformed"):
            self.assertIn(status, described)

    def test_reports_linked_parent_folders_of_the_installed_root(self):
        link = self.root / "linked-home"
        link.symlink_to(self.root / "home")
        via = link / ".cursor/plugins/local/mergecraft"
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(via / "skills" / SKILL / "SKILL.md", "c1", content=SKILL_BODY),
                          result())

        observed = observe("read-stream", str(path), "--installed-root", str(via),
                           "--skill", SKILL, "--client", str(self.client))

        self.assertIn({"path": str(link), "target": str(self.root / "home")},
                      observed["installed_root_links"])
        self.assertIs(observed["installed_skill"]["read_from_installed"], True)

    def test_unicode_line_separators_inside_events_do_not_split_lines(self):
        body = "---\nname: configuring-repositories\n---\nA\u2028B\u2029C\u0085D\n"
        (self.skill_dir / "SKILL.md").write_text(body, encoding="utf-8")
        assistant = {"type": "assistant", "session_id": SESSION, "message": {
            "role": "assistant", "content": [{"type": "text", "text": "x\u2028y\u2029z\u0085"}]}}
        events = [init(self.workspace), assistant,
                  *read(self.skill_dir / "SKILL.md", "c1", content=body), result()]
        path = self.root / "run.jsonl"
        # Cursor's writer (JSON.stringify) leaves these characters unescaped.
        path.write_text("".join(json.dumps(event, ensure_ascii=False) + "\r\n" for event in events),
                        encoding="utf-8")
        self.assertIn("\u2028", path.read_text(encoding="utf-8"))

        observed = self.read_stream(path)

        self.assertEqual(observed["event_count"], 5)
        self.assertIs(observed["installed_skill"]["installed_body_read"], True)

    def test_a_lone_surrogate_in_delivered_content_is_digested_not_refused(self):
        content = "---\nname: x\n---\n\ud800\n"
        path = transcript(self.root / "run.jsonl", init(self.workspace),
                          read(self.skill_dir / "SKILL.md", "c1", content=content), result())

        observed = self.read_stream(path)

        self.assertEqual(observed["skill_reads"][0]["content_sha256"],
                         sha(content.encode("utf-8", "surrogatepass")))
        self.assertIs(observed["installed_skill"]["installed_body_read"], False)

    def test_an_unexpected_failure_is_a_refusal_not_a_traceback(self):
        path = self.root / "run.jsonl"
        path.write_text(json.dumps(init(self.workspace)) + "\n" + "[" * 200000 + "]" * 200000 + "\n")

        completed = self.run_stream(path)

        self.assertEqual(completed.returncode, 1, completed.stderr[-500:])
        self.assertEqual(json.loads(completed.stdout),
                         {"status": "rejected", "reason": "RecursionError"})
        self.assertNotIn("Traceback", completed.stderr)

    def test_refuses_lines_that_are_not_json_events(self):
        path = self.root / "run.jsonl"
        path.write_text(json.dumps(init(self.workspace)) + "\nWarning: stderr mixed in\n")

        completed = self.run_stream(path)

        self.assertEqual(completed.returncode, 1)
        self.assertIn("line 2", json.loads(completed.stdout)["reason"])

    def test_refuses_a_transcript_that_is_not_a_regular_file_without_waiting_on_it(self):
        # A named pipe that no process writes to would block a plain read forever.
        fifo = self.root / "run.jsonl"
        os.mkfifo(fifo)

        completed = run(*self.stream_arguments(fifo), timeout=20)

        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertEqual(json.loads(completed.stdout), {
            "status": "rejected", "reason": "cannot read transcript: not a regular file"})

    def test_refuses_a_number_that_json_cannot_carry_rather_than_printing_it(self):
        path = transcript(self.root / "run.jsonl", init(self.workspace), result())
        path.write_text(path.read_text().replace('"duration_ms": 1200', '"duration_ms": 1e400'))

        completed = self.run_stream(path)

        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertEqual(json.loads(completed.stdout)["status"], "rejected")
        self.assertNotIn("Infinity", completed.stdout)


class ShadowingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
        # git finds no repository above the temporary folder, wherever that lies.
        ceiling = unittest.mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)})
        ceiling.start()
        self.addCleanup(ceiling.stop)

    def tearDown(self):
        for path in self.root.rglob("*"):
            if not path.is_symlink():
                path.chmod(0o755 if path.is_dir() else 0o644)
        self.directory.cleanup()

    def shadowing(self, timeout=60, workspaces=None):
        folders = [argument for folder in workspaces or [self.workspace]
                   for argument in ("--workspace", str(folder))]
        completed = run("check-shadowing", "--skill", SKILL, "--plugin", "mergecraft",
                        "--installed-root", str(self.installed), "--home", str(self.home),
                        *folders, timeout=timeout)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        return json.loads(completed.stdout)

    def copy_for(self, observed, skill_dir):
        matches = [copy for copy in observed["copies"] if copy["skill_dir"] == str(skill_dir)]
        self.assertEqual(len(matches), 1, [copy["skill_dir"] for copy in observed["copies"]])
        return matches[0]

    def route_for(self, observed, skill_dir):
        """The copy reached at skill_dir, and that route (its own or an alias)."""
        for copy in observed["copies"]:
            if copy["skill_dir"] == str(skill_dir):
                return copy, {"path": copy["skill_dir"], "via_symlinks": copy["via_symlinks"]}
            for alias in copy["also_reached_via"]:
                if alias["path"] == str(skill_dir):
                    return copy, alias
        raise self.failureException(f"no copy reached at {skill_dir}")

    def git_init(self, folder):
        if GIT is None:
            self.skipTest("git is not installed")
        completed = git("init", "-q", str(folder))
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def assert_each_path_listed_once(self, observed):
        paths = [root["path"] for root in observed["roots"]]
        self.assertEqual(len(paths), len(set(paths)), paths)

    def test_finds_copies_nested_inside_skill_folders(self):
        team = write(self.home / ".agents/skills/team" / SKILL / "SKILL.md", "stale user copy\n").parent
        group = write(self.workspace / ".cursor/skills/group" / SKILL / "SKILL.md",
                      "stale workspace copy\n").parent
        hidden = write(self.home / ".agents/skills/.hidden" / SKILL / "SKILL.md", "x\n").parent
        vendored = write(self.home / ".agents/skills/node_modules" / SKILL / "SKILL.md", "x\n").parent

        observed = self.shadowing()

        self.assertEqual(self.copy_for(observed, team)["family"], ".agents/skills")
        self.assertEqual(self.copy_for(observed, group)["scope"], "workspace")
        dirs = [copy["skill_dir"] for copy in observed["copies"]]
        self.assertNotIn(str(hidden), dirs)
        self.assertNotIn(str(vendored), dirs)

    def test_walks_workspaces_with_cursors_workspace_exclusions(self):
        included = [self.workspace / ".devcontainer/.cursor/skills" / SKILL,
                    self.workspace / ".claude/worktrees/y/.agents/skills" / SKILL,
                    self.workspace / "packages/app/.config/.agents/skills" / SKILL]
        excluded = [self.workspace / "pkg/.cursor/skills/.archive" / SKILL,
                    self.workspace / "node_modules/x/.cursor/skills" / SKILL,
                    self.workspace / "Build/y/.agents/skills" / SKILL]
        for folder in included + excluded:
            write(folder / "SKILL.md", SKILL_BODY)

        observed = self.shadowing()

        for folder in included:
            self.assertEqual(self.copy_for(observed, folder)["scope"], "workspace")
        dirs = [copy["skill_dir"] for copy in observed["copies"]]
        for folder in excluded:
            self.assertNotIn(str(folder), dirs)

    def test_finds_nested_family_folders_without_regard_to_case(self):
        upper = self.workspace / "pkg/.Cursor/skills" / SKILL
        mixed = self.workspace / "lib/.agents/Skills" / SKILL
        for folder in (upper, mixed):
            write(folder / "SKILL.md", SKILL_BODY)
        # Cursor labels a read as a cloud-skill read only on the exact-case path.
        clouds = [write(self.workspace / folder / f"{SKILL}.md", SKILL_BODY)
                  for folder in ("pkg/.Cursor/cloud-skills", "app/.cursor/Cloud-Skills")]

        observed = self.shadowing()

        self.assertEqual([self.copy_for(observed, folder)["family"] for folder in (upper, mixed)],
                         [".cursor/skills", ".agents/skills"])
        for cloud in clouds:
            self.assertNotIn(str(cloud), [copy["skill_dir"] for copy in observed["copies"]])

    def test_a_workspace_root_family_folder_must_match_its_name_exactly(self):
        # At a workspace's root Cursor joins family names exactly; only below it does it
        # match them without regard to case.
        top = self.workspace / ".Cursor/skills" / SKILL
        write(top / "SKILL.md", SKILL_BODY)
        if (self.workspace / ".cursor/skills").is_dir():
            self.skipTest("the file system ignores case")

        observed = self.shadowing()

        self.assertNotIn(str(top), [copy["skill_dir"] for copy in observed["copies"]])

    def test_follows_and_records_linked_workspace_subfolders(self):
        shared = self.root / "shared/pkg"
        write(shared / ".cursor/skills" / SKILL / "SKILL.md", "stale linked-package copy\n")
        (self.workspace / "packages").mkdir(parents=True)
        (self.workspace / "packages/linked").symlink_to(shared)

        observed = self.shadowing()

        linked_skill = self.workspace / "packages/linked/.cursor/skills" / SKILL
        self.assertEqual(self.copy_for(observed, linked_skill)["scope"], "workspace")
        links = {item["link"]: item for item in observed["symlinks"]}
        self.assertTrue(links[str(self.workspace / "packages/linked")]["followed"])
        # Once from the workspace search, once from the root that lies behind the link.
        self.assertEqual([item["link"] for item in observed["symlinks"]].count(
            str(self.workspace / "packages/linked")), 2)

    def test_reports_where_the_depth_limit_cut_off_the_scan(self):
        base = self.home / ".agents/skills"
        within_limit = base.joinpath(*[f"d{i}" for i in range(1, 10)], SKILL)
        beyond_limit = base.joinpath(*[f"d{i}" for i in range(1, 11)], SKILL)
        write(within_limit / "SKILL.md", "depth ten\n")
        write(beyond_limit / "SKILL.md", "depth eleven\n")

        observed = self.shadowing()

        self.assertEqual(self.copy_for(observed, within_limit)["family"], ".agents/skills")
        self.assertNotIn(str(beyond_limit), [copy["skill_dir"] for copy in observed["copies"]])
        self.assertIn({"scope": "user", "family": ".agents/skills", "path": str(beyond_limit),
                       "limit": 10}, observed["depth_cutoffs"])

    def test_scans_claude_install_paths_outside_the_plugin_folder(self):
        elsewhere = make_member(self.root / "elsewhere/mergecraft",
                                manifests=(".claude-plugin/plugin.json",))
        write(self.home / ".claude/plugins/installed_plugins.json", json.dumps({
            "version": 2,
            "plugins": {"mergecraft@market": [{"scope": "user", "installPath": str(elsewhere)}]}}))

        observed = self.shadowing()

        copy = self.copy_for(observed, elsewhere / "skills" / SKILL)
        self.assertEqual(copy["scope"], "claude-install-record")
        self.assertTrue(copy["listed_in_claude_installed_plugins"])

    def test_records_workspace_claude_plugin_settings(self):
        write(self.workspace / ".claude/settings.json",
              json.dumps({"enabledPlugins": {"mergecraft@market": True}}))

        observed = self.shadowing()

        self.assertEqual(observed["workspace_claude_settings"], [{
            "workspace": str(self.workspace), "file": ".claude/settings.json",
            "enabledPlugins": {"mergecraft@market": True}}])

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

        installed = self.copy_for(observed, self.installed / "skills" / SKILL)
        self.assertTrue(installed["is_installed"])
        self.assertEqual((installed["family"], installed["scope"]), (".cursor/plugins", "user"))
        copy = self.copy_for(observed, synced / "skills" / SKILL)
        self.assertEqual((copy["family"], copy["scope"], copy["kind"]),
                         (".claude/plugins", "user", "plugin-skill"))
        self.assertEqual(copy["manifest"], {"file": ".claude-plugin/plugin.json",
                                            "name": "mergecraft", "version": "0.1.0-trunk"})
        self.assertEqual((copy["is_installed"], copy["skill_md_equal"], copy["skill_tree_equal"]),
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
        self.assertEqual(observed["contract"], "cursor-member-shadowing-v1")
        self.assertEqual(observed["installed"]["skill_md_sha256"], sha(SKILL_BODY))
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

        _, route = self.route_for(observed, self.home / ".claude/skills" / SKILL)
        self.assertEqual(route["via_symlinks"], [{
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

    def test_reports_linked_parent_folders_of_a_root(self):
        real = self.root / "real-claude"
        write(real / "skills" / SKILL / "SKILL.md", "stale\n")
        (self.home / ".claude").symlink_to(real)

        observed = self.shadowing()

        expected = {"path": str(self.home / ".claude"), "target": str(real)}
        roots = {(root["scope"], root["family"]): root for root in observed["roots"]}
        self.assertIn(expected, roots[("user", ".claude/skills")]["linked_components"])
        self.assertEqual(roots[("user", ".cursor/skills")]["linked_components"], [])
        copy = self.copy_for(observed, self.home / ".claude/skills" / SKILL)
        self.assertEqual(copy["via_symlinks"][-1]["link"], str(self.home / ".claude"))
        self.assertEqual(copy["root"], str(self.home / ".claude/skills"))

    def test_a_family_folder_linked_to_another_records_both_routes(self):
        write(self.home / ".agents/skills" / SKILL / "SKILL.md", "stale\n")
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".claude/skills").symlink_to(self.home / ".agents/skills")

        observed = self.shadowing()

        copy, _ = self.route_for(observed, self.home / ".claude/skills" / SKILL)
        other, route = self.route_for(observed, self.home / ".agents/skills" / SKILL)
        self.assertIs(copy, other)
        self.assertEqual(copy["family"], ".claude/skills")
        self.assertEqual((route["family"], route["scope"]), (".agents/skills", "user"))
        for anchor, phrases in (
                ("walked on its own", ("once per root", "first root", "family and kind",
                                       "also_reached_via", "frontmatter", "in root",
                                       "one route at most", "separate file names",
                                       "another root")),
                ("workspace's search", ("symlink", "unreadable", "depth cut-off", "each root",
                                        "workspace search")),
                ("byte order", ("last entry first", "route listed", "depth limit",
                                "one search", "deeper_search", "plugin roots",
                                "user's .cursor/skills-cursor", "workspace's .cursor/rules")),
                ("roots lists the roots", ("standalone Skills", "deeper_search", "home folder",
                                           "git", "no repository", "All other roots follow",
                                           "family and kind", "listed once",
                                           "first root at that path")),
                ("via_symlinks lists", ("own path", "further links", "symlinks"))):
            note = next((note for note in observed["notes"] if anchor in note), None)
            self.assertIsNotNone(note, observed["notes"])
            for phrase in phrases:
                self.assertIn(phrase, note)
        # Claims withdrawn from earlier notes stay out of every note.
        for withdrawn in ("name order", "inner root's family", "listed under each",
                          "each root that reached it", "listed as the workspace's"):
            for note in observed["notes"]:
                self.assertNotIn(withdrawn, note)

    def test_a_route_reached_again_is_recorded_once(self):
        app = self.workspace / "packages/app"
        write(app / ".cursor/skills" / SKILL / "SKILL.md", "stale\n")
        (app / ".agents").mkdir(parents=True)
        (app / ".agents/skills").symlink_to(app / ".cursor/skills")

        # Once the outer workspace is a git repository, its search below the root also
        # reaches app's Skill folders, which are app's own root folders too.
        for searched in (False, True):
            if searched:
                self.git_init(self.workspace)

            observed = self.shadowing(workspaces=[self.workspace, app])

            with self.subTest(searched=searched):
                self.assertEqual([search["runs"] for search in observed["deeper_search"]],
                                 [searched, searched])
                self.assert_each_path_listed_once(observed)
                copies = [copy for copy in observed["copies"] if not copy["is_installed"]]
                self.assertEqual(len(copies), 1, [copy["skill_dir"] for copy in copies])
                routes = [copies[0]["skill_dir"]] + [item["path"]
                                                     for item in copies[0]["also_reached_via"]]
                self.assertEqual(sorted(routes), sorted([str(app / ".agents/skills" / SKILL),
                                                         str(app / ".cursor/skills" / SKILL)]))

    def test_two_links_to_one_shared_folder_record_both_routes(self):
        shared = self.root / "shared/pack"
        write(shared / SKILL / "SKILL.md", "stale\n")
        for family in (".claude/skills", ".agents/skills"):
            (self.home / family).mkdir(parents=True)
            (self.home / family / "pack").symlink_to(shared)

        observed = self.shadowing()

        copy, _ = self.route_for(observed, self.home / ".claude/skills/pack" / SKILL)
        other, route = self.route_for(observed, self.home / ".agents/skills/pack" / SKILL)
        self.assertIs(copy, other)
        self.assertEqual(route["family"], ".agents/skills")
        self.assertEqual(len([item for item in observed["copies"]
                              if not item["is_installed"]]), 1)

    def test_a_folder_reached_again_credits_copies_found_through_links_inside_it(self):
        dotfiles = self.root / "dotfiles/skills" / SKILL
        write(dotfiles / "SKILL.md", "stale\n")
        (self.home / ".claude/skills").mkdir(parents=True)
        (self.home / ".claude/skills" / SKILL).symlink_to(dotfiles)
        (self.home / ".agents").mkdir(parents=True)
        (self.home / ".agents/skills").symlink_to(self.home / ".claude/skills")

        observed = self.shadowing()

        copy, _ = self.route_for(observed, self.home / ".claude/skills" / SKILL)
        other, route = self.route_for(observed, self.home / ".agents/skills" / SKILL)
        self.assertIs(copy, other)
        self.assertEqual(copy["family"], ".claude/skills")
        self.assertEqual(route["family"], ".agents/skills")
        self.assertEqual([item["link"] for item in route["via_symlinks"]],
                         [str(self.home / ".agents/skills"),
                          str(self.home / ".agents/skills" / SKILL)])

    def test_a_copy_that_only_a_later_root_walks_into_is_found_by_that_root(self):
        shared = self.root / "shared"
        write(shared / ".kept" / SKILL / "SKILL.md", "stale\n")
        (self.home / ".claude/plugins").mkdir(parents=True)
        (self.home / ".claude/skills").symlink_to(shared)
        (self.home / ".claude/plugins/pack").symlink_to(shared)

        observed = self.shadowing()

        copy = self.copy_for(observed, self.home / ".claude/plugins/pack/.kept" / SKILL)
        self.assertEqual((copy["family"], copy["also_reached_via"]), (".claude/plugins", []))

    def test_a_route_the_reaching_family_would_not_walk_is_not_credited(self):
        pack = self.home / ".claude/plugins/pack"
        hidden = pack / ".hidden" / SKILL
        deep = pack.joinpath(*[f"d{i}" for i in range(1, 11)], SKILL)
        for folder in (hidden, deep):
            write(folder / "SKILL.md", "stale\n")
        (self.home / ".agents").mkdir(parents=True)
        (self.home / ".agents/skills").symlink_to(pack)

        observed = self.shadowing()

        for folder in (hidden, deep):
            with self.subTest(str(folder.relative_to(pack))):
                copy = self.copy_for(observed, folder)
                self.assertEqual(copy["family"], ".claude/plugins")
                self.assertEqual(copy["also_reached_via"], [])

    def routes_of(self, copy):
        """Each route to a copy, with the family whose walk took it."""
        return {copy["skill_dir"]: copy["family"],
                **{item["path"]: item["family"] for item in copy["also_reached_via"]}}

    def test_links_back_into_a_root_add_no_route_from_that_root(self):
        for count in (20, 40):
            with self.subTest(links=count):
                self.home = self.root / f"loop-{count}" / "home"
                self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
                skills = self.home / ".agents/skills"
                write(skills / SKILL / "SKILL.md", "stale\n")
                for index in range(count):
                    (skills / f"z{index:02d}").symlink_to(skills)

                observed = self.shadowing(timeout=20)

                self.assertEqual(self.copy_for(observed, skills / SKILL)["also_reached_via"], [])

    def test_every_root_that_reaches_a_copy_lists_its_route_from_either_plugin_family(self):
        # The copy's standalone route is walked first; a user or a workspace plugin root
        # reaches the copy after it.
        for order in ("user-plugins", "workspace-plugins"):
            with self.subTest(order):
                base = self.root / order
                self.home = base / "home"
                self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
                shared = base / "shared"
                write(shared / ".kept" / SKILL / "SKILL.md", "stale\n")
                (self.home / ".claude").mkdir(parents=True)
                (self.home / ".claude/skills").symlink_to(shared)
                (self.home / ".agents/skills").mkdir(parents=True)
                (self.home / ".agents/skills" / SKILL).symlink_to(shared / ".kept" / SKILL)
                if order == "user-plugins":
                    plugins, family = self.home / ".claude/plugins/pack", ".claude/plugins"
                else:
                    plugins, family = base / "workspace/.cursor/plugins", ".cursor/plugins"
                plugins.parent.mkdir(parents=True)
                plugins.symlink_to(shared)

                observed = self.shadowing(workspaces=[base / "workspace"])

                copy, _ = self.route_for(observed, self.home / ".agents/skills" / SKILL)
                self.assertEqual(self.routes_of(copy), {
                    str(plugins / ".kept" / SKILL): family,
                    str(self.home / ".agents/skills" / SKILL): ".agents/skills"})

    def test_a_link_back_to_a_walked_folder_gives_each_other_root_one_route(self):
        for name in ("aa", "sub"):
            with self.subTest(name):
                self.home = self.root / name / "home"
                self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
                shared = self.root / name / "shared"
                write(shared / SKILL / "SKILL.md", "stale\n")
                (shared / name).mkdir()
                (shared / name / "back").symlink_to(shared)
                (self.home / ".claude").mkdir(parents=True)
                (self.home / ".claude/skills").symlink_to(shared)
                (self.home / ".agents").mkdir(parents=True)
                (self.home / ".agents/skills").symlink_to(shared / name)

                observed = self.shadowing()

                copy, _ = self.route_for(observed, self.home / ".claude/skills" / SKILL)
                self.assertEqual(self.routes_of(copy), {
                    str(self.home / ".claude/skills" / SKILL): ".claude/skills",
                    str(self.home / ".agents/skills/back" / SKILL): ".agents/skills"})

    def test_a_cloud_skill_reached_through_a_skills_family_gets_no_route_from_it(self):
        cloud = write(self.home / ".cursor/cloud-skills" / f"{SKILL}.md", SKILL_BODY)
        (self.home / ".agents").mkdir(parents=True)
        (self.home / ".agents/skills").symlink_to(self.home / ".cursor/cloud-skills")

        observed = self.shadowing()

        self.assertEqual(self.copy_for(observed, cloud)["also_reached_via"], [])

    def route_pairs(self, copy):
        """Each listed route to a copy as (path, family), in order, repeats kept."""
        return [(item["path"], item["family"]) for item in copy["also_reached_via"]]

    def test_a_root_takes_the_route_through_the_sibling_that_sorts_last(self):
        # Cursor lists a folder in byte order and takes the last entry first.
        shared = self.root / "shared"
        write(shared / SKILL / "SKILL.md", "stale\n")
        skills = self.home / ".agents/skills"
        skills.mkdir(parents=True)
        for name in ("a", "z"):
            (skills / name).symlink_to(shared)

        observed = self.shadowing()

        copy = self.copy_for(observed, skills / "z" / SKILL)
        self.assertEqual(copy["also_reached_via"], [])

    def test_near_the_depth_limit_a_root_reaches_a_copy_as_cursor_does(self):
        # A short link and a long chain of folders both lead to shared, whose copy lies
        # one level past the limit by the long route. Cursor takes the "z" side first.
        for short, deep in (("a", "z"), ("z", "a")):
            with self.subTest(short=short):
                base = self.root / f"short-{short}"
                self.home = base / "home"
                self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
                shared = base / "shared"
                write(shared / "x" / SKILL / "SKILL.md", "stale\n")
                skills = self.home / ".agents/skills"
                chain = skills.joinpath(*[f"{deep}{index}" for index in range(1, 9)])
                chain.mkdir(parents=True)
                (chain / "f").symlink_to(shared)
                (skills / short).symlink_to(shared)

                observed = self.shadowing()

                copies = [copy["skill_dir"] for copy in observed["copies"]
                          if not copy["is_installed"]]
                cutoffs = [item["path"] for item in observed["depth_cutoffs"]]
                expected = {"a": ([], [str(chain / "f/x" / SKILL)]),
                            "z": ([str(skills / "z/x" / SKILL)], [])}[short]
                self.assertEqual((copies, cutoffs), expected)

    def test_a_folder_reached_past_the_depth_limit_is_still_entered_by_a_shorter_route(self):
        for short, deep in (("a", "z"), ("z", "a")):
            with self.subTest(short=short):
                base = self.root / f"short-{short}"
                self.home = base / "home"
                self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
                shared = base / "shared"
                write(shared / SKILL / "SKILL.md", "stale\n")
                skills = self.home / ".agents/skills"
                chain = skills.joinpath(*[f"{deep}{index}" for index in range(1, 11)])
                chain.mkdir(parents=True)
                (chain / "f").symlink_to(shared)
                (skills / short).symlink_to(shared)

                observed = self.shadowing()

                self.copy_for(observed, skills / short / SKILL)
                self.assertIn({"scope": "user", "family": ".agents/skills",
                               "path": str(chain / "f"), "limit": 10}, observed["depth_cutoffs"])

    def test_a_cloud_skill_file_reached_by_two_names_lists_each(self):
        cloud = self.home / ".cursor/cloud-skills"
        target = write(cloud / f"{SKILL}.md", SKILL_BODY)
        (cloud / "alias.md").symlink_to(target)

        observed = self.shadowing()

        copy, _ = self.route_for(observed, target)
        self.assertEqual(sorted(self.routes_of(copy)), sorted([str(cloud / "alias.md"),
                                                                str(target)]))

    def test_a_root_inside_another_roots_folders_lists_routes_at_the_copys_own_path(self):
        plugins = self.workspace / ".cursor/plugins"
        skills, inner = plugins / "pack/.cursor/skills", plugins / "pack/.cursor/plugins"
        # The Skill folder is walked before any plugin folder, and the workspace's own
        # plugin folder before the one found inside it.
        cases = {skills / SKILL: (skills, plugins),
                 inner / "x/skills" / SKILL: (plugins, inner)}
        for folder in cases:
            write(folder / "SKILL.md", "stale\n")
        self.git_init(self.workspace)

        observed = self.shadowing()

        for folder, (first, then) in cases.items():
            with self.subTest(str(first.relative_to(self.workspace))):
                copy = self.copy_for(observed, folder)
                self.assertEqual(self.roots_of(copy), [(str(folder), str(first)),
                                                       (str(folder), str(then))])

    def roots_of(self, copy):
        """The copy's own path and each listed route, with the root whose walk took it."""
        return [(copy["skill_dir"], copy["root"])] + [(item["path"], item["root"])
                                                      for item in copy["also_reached_via"]]

    def test_a_route_that_repeats_the_copys_path_names_the_root_that_took_it(self):
        # The workspace lies inside the user's .cursor/plugins, which walks into it too.
        project = self.home / ".cursor/plugins/local/proj"
        skills = project / ".agents/skills"
        write(skills / SKILL / "SKILL.md", "stale\n")

        observed = self.shadowing(workspaces=[project])

        copy = self.copy_for(observed, skills / SKILL)
        self.assertEqual((copy["family"], copy["scope"]), (".agents/skills", "workspace"))
        plugins = self.home / ".cursor/plugins"
        self.assertEqual(self.roots_of(copy), [(str(skills / SKILL), str(skills)),
                                               (str(skills / SKILL), str(plugins))])
        self.assertEqual([(item["family"], item["scope"]) for item in copy["also_reached_via"]],
                         [(".cursor/plugins", "user")])
        walked = [root["path"] for root in observed["roots"]]
        self.assertLessEqual({str(skills), str(plugins)}, set(walked))

    def test_a_cloud_skill_folder_that_two_links_lead_to_is_entered_once(self):
        shared = self.root / "shared"
        write(shared / f"{SKILL}.md", SKILL_BODY)
        cloud = self.home / ".cursor/cloud-skills"
        cloud.mkdir(parents=True)
        for name in ("a", "b"):
            (cloud / name).symlink_to(shared)

        observed = self.shadowing()

        # The walk takes "b" first, last entry first, and skips "a", which leads to the same
        # folder.
        copy = self.copy_for(observed, cloud / "b" / f"{SKILL}.md")
        self.assertEqual(copy["also_reached_via"], [])
        links = {item["link"]: item["followed"] for item in observed["symlinks"]}
        self.assertEqual((links[str(cloud / "a")], links[str(cloud / "b")]), (False, True))

    def test_a_route_counts_only_where_its_name_or_the_frontmatter_names_the_skill(self):
        for declared in (False, True):
            with self.subTest(frontmatter=declared):
                base = self.root / f"frontmatter-{declared}"
                self.home = base / "home"
                self.installed = make_member(self.home / ".cursor/plugins/local/mergecraft")
                shared = write(base / "shared" / SKILL / "SKILL.md",
                               SKILL_BODY if declared else "stale\n").parent
                for link in (self.home / ".claude/skills/alias",
                             self.home / ".agents/skills" / SKILL):
                    link.parent.mkdir(parents=True)
                    link.symlink_to(shared)

                observed = self.shadowing()

                named = (self.home / ".agents/skills" / SKILL, ".agents/skills")
                alias = (self.home / ".claude/skills/alias", ".claude/skills")
                copy, routes = (alias, [named]) if declared else (named, [])
                found = self.copy_for(observed, copy[0])
                self.assertEqual(found["family"], copy[1])
                self.assertEqual(self.route_pairs(found),
                                 [(str(path), family) for path, family in routes])

    def test_roots_are_walked_in_the_order_cursor_loads_skills(self):
        # Cursor loads Skills from each workspace's .cursor/rules and root Skill folders, a
        # workspace at a time, then the user's Skill folders and .cursor/skills-cursor,
        # then the Skill folders below the root of each workspace it searches (both are git
        # repositories here), and keeps the first path to each SKILL.md. It loads none
        # with that walk from a workspace's .cursor/skills-cursor or a plugin folder, and
        # none from .cursor/rules anywhere but at a workspace's root.
        shared = self.root / "shared" / SKILL
        write(shared / "SKILL.md", "stale\n")
        other = self.root / "workspace2"
        expected = [self.workspace / ".cursor/rules", self.workspace / ".cursor/skills",
                    self.workspace / ".agents/skills", other / ".cursor/rules",
                    other / ".claude/skills", self.home / ".cursor/skills",
                    self.home / ".grok/skills", self.home / ".agents/skills",
                    self.home / ".cursor/skills-cursor", self.workspace / "pkg/.codex/skills",
                    other / "lib/.agents/skills", self.workspace / ".cursor/skills-cursor",
                    self.home / ".claude/plugins/x"]
        ignored = [self.home / ".cursor/rules", self.workspace / "pkg/.cursor/rules"]
        for folder in expected + ignored:
            folder.mkdir(parents=True)
            (folder / SKILL).symlink_to(shared)
        for workspace in (self.workspace, other):
            self.git_init(workspace)

        observed = self.shadowing(workspaces=[self.workspace, other])

        self.assertEqual(observed["deeper_search"], [
            {"workspace": str(workspace), "runs": True, "git": GIT_FOUND_REPOSITORY}
            for workspace in (self.workspace, other)])
        copy = self.copy_for(observed, expected[0] / SKILL)
        self.assertEqual((copy["family"], copy["scope"], copy["kind"]),
                         (".cursor/rules", "workspace", "standalone-skill"))
        self.assertEqual([path for path, _ in self.roots_of(copy)],
                         [str(folder / SKILL) for folder in expected])
        self.assertEqual(self.roots_of(copy)[-1][1], str(self.home / ".claude/plugins"))

    def test_deeper_skill_folders_come_first_only_in_a_workspace_cursor_searches(self):
        # Cursor searches a workspace for Skill folders below its root only where git finds
        # a repository, whatever repository a hook's GIT_DIR names.
        hook_repository = self.root / "hook-repository"
        self.git_init(hook_repository)
        stale = make_member(self.workspace / ".cursor/plugins/old/mergecraft") / "skills" / SKILL
        plugins = self.workspace / ".cursor/plugins"
        linked = self.workspace / "pkg/.claude/skills" / SKILL
        linked.parent.mkdir(parents=True)
        linked.symlink_to(stale)

        with unittest.mock.patch.dict(os.environ, {"GIT_DIR": str(hook_repository / ".git")}):
            observed = self.shadowing()

        self.assertEqual(observed["deeper_search"],
                         [{"workspace": str(self.workspace), "runs": False,
                           "git": GIT_FOUND_NO_REPOSITORY}])
        copy = self.copy_for(observed, stale)
        self.assertEqual((copy["family"], copy["kind"]), (".cursor/plugins", "plugin-skill"))
        self.assertEqual(self.roots_of(copy), [(str(stale), str(plugins)),
                                               (str(linked), str(linked.parent))])

        self.git_init(self.workspace)
        observed = self.shadowing()

        self.assertEqual(observed["deeper_search"],
                         [{"workspace": str(self.workspace), "runs": True,
                           "git": GIT_FOUND_REPOSITORY}])
        copy = self.copy_for(observed, linked)
        self.assertEqual((copy["family"], copy["kind"]), (".claude/skills", "standalone-skill"))
        self.assertEqual(self.roots_of(copy), [(str(linked), str(linked.parent)),
                                               (str(stale), str(plugins))])

    def test_a_workspace_is_not_searched_below_its_root_when_git_cannot_run(self):
        self.git_init(self.workspace)
        no_git = self.root / "no-git"
        no_git.mkdir()

        with unittest.mock.patch.dict(os.environ, {"PATH": str(no_git)}):
            observed = self.shadowing()

        self.assertEqual(observed["deeper_search"], [
            {"workspace": str(self.workspace), "runs": False,
             "git": {"exit_status": None, "error": f"{ENOENT}: git"}}])

    def test_a_missing_workspace_is_named_as_why_git_could_not_run(self):
        missing = self.root / "no-such-workspace"

        observed = self.shadowing(workspaces=[missing])

        self.assertEqual(observed["deeper_search"], [
            {"workspace": str(missing), "runs": False,
             "git": {"exit_status": None, "error": f"{ENOENT}: {missing}"}}])

    def test_cursor_does_not_search_the_home_folder_below_its_root(self):
        self.git_init(self.home)
        stale = make_member(self.home / ".cursor/plugins/old/mergecraft") / "skills" / SKILL
        linked = self.home / "proj/.agents/skills" / SKILL
        linked.parent.mkdir(parents=True)
        linked.symlink_to(stale)
        # Cursor loads the home folder's Skill folders as the workspace's before it loads
        # them as the user's.
        own = write(self.home / ".claude/skills" / SKILL / "SKILL.md", "stale\n").parent

        observed = self.shadowing(workspaces=[self.home])

        self.assertEqual(observed["deeper_search"],
                         [{"workspace": str(self.home), "runs": False, "git": None}])
        self.assert_each_path_listed_once(observed)
        copy = self.copy_for(observed, stale)
        self.assertEqual(copy["family"], ".cursor/plugins")
        self.assertIn((str(linked), str(linked.parent)), self.roots_of(copy))
        self.assertEqual(self.copy_for(observed, own)["scope"], "workspace")

    def test_a_root_takes_sibling_folders_in_byte_order_whatever_their_case(self):
        # "B" sorts before "a" by byte order, so Cursor takes "a" first.
        shared = self.root / "shared"
        write(shared / SKILL / "SKILL.md", "stale\n")
        skills = self.home / ".agents/skills"
        skills.mkdir(parents=True)
        for name in ("B", "a"):
            (skills / name).symlink_to(shared)

        observed = self.shadowing()

        self.assertEqual(self.copy_for(observed, skills / "a" / SKILL)["also_reached_via"], [])

    def test_a_member_folder_reached_by_two_roots_is_listed_once(self):
        (self.home / ".claude/plugins").mkdir(parents=True)
        (self.home / ".claude/plugins/linked").symlink_to(self.installed)

        observed = self.shadowing()

        real = os.path.realpath(self.installed)
        self.assertEqual([os.path.realpath(item["path"]) for item in observed["plugin_folders"]
                          ].count(real), 1)
        copy, route = self.route_for(observed, self.home / ".claude/plugins/linked/skills" / SKILL)
        self.assertTrue(copy["is_installed"])
        self.assertEqual(route["family"], ".claude/plugins")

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
        self.assertEqual(set(folders), {str(self.installed), str(bare), str(listed)})
        self.assertTrue(folders[str(self.installed)]["is_installed"])
        self.assertFalse(folders[str(bare)]["has_skill"])
        self.assertTrue(folders[str(listed)]["has_skill"])
        self.assertTrue(self.copy_for(observed, listed / "skills" / SKILL)
                        ["listed_in_claude_installed_plugins"])

    def test_matches_skill_names_as_cursor_normalizes_them(self):
        copy_dir = self.home / ".agents/skills/Configuring-Repositories"
        write(copy_dir / "SKILL.md", "---\nname: Configuring Repositories\n---\nbody\n")

        observed = self.shadowing()

        copy = self.copy_for(observed, copy_dir)
        self.assertEqual(copy["frontmatter_name"], "Configuring Repositories")

    def test_lists_a_cloud_skill_file_named_for_the_skill(self):
        cloud = self.home / ".cursor/cloud-skills" / f"{SKILL}.md"
        write(cloud, SKILL_BODY)
        write(self.home / ".cursor/cloud-skills/getting-prs-merged.md", "other\n")

        observed = self.shadowing()

        copy = self.copy_for(observed, cloud)
        self.assertEqual((copy["kind"], copy["family"], copy["scope"]),
                         ("cloud-skill", ".cursor/cloud-skills", "user"))
        self.assertIs(copy["skill_md_equal"], True)
        self.assertNotIn(str(self.home / ".cursor/cloud-skills/getting-prs-merged.md"),
                         [item["skill_dir"] for item in observed["copies"]])

    def test_both_operations_name_a_copy_by_the_same_rule(self):
        cloud = self.home / ".cursor/cloud-skills"
        skills = self.home / ".agents/skills"
        files = [  # In read order, each with whether it names the Skill.
            (cloud / "Configuring-Repositories.md", "something-else", True),
            (cloud / "getting-prs-merged.md", "getting-prs-merged", False),
            (cloud / "old-config.md", "Configuring Repositories", True),
            # A SKILL.md in a cloud-skill folder is named by that folder, as a read of it is.
            (cloud / "Configuring-Repositories/SKILL.md", "something-else", True),
            (skills / " Configuring  Repositories!/SKILL.md", "something-else", True),
            (skills / "configuring-repositories./SKILL.md", "something-else", False),
            (skills / "repo-config/SKILL.md", "Configuring Repositories", True),
        ]
        for path, declared, _ in files:
            write(path, f"---\nname: {declared}\n---\nbody\n")

        observed = self.shadowing()

        listed = [copy["skill_dir"] for copy in observed["copies"]]
        for path, _, names in files:
            with self.subTest(f"check-shadowing {path.relative_to(self.home)}"):
                copy_path = str(path if path.is_relative_to(cloud) else path.parent)
                (self.assertIn if names else self.assertNotIn)(copy_path, listed)
        cloud_note = next((note for note in observed["notes"] if "cloud-skills" in note), None)
        self.assertIsNotNone(cloud_note, observed["notes"])
        self.assertIn("folder the walk entered", cloud_note)
        client = write(self.root / "bin/agent", CLIENT_BODY, mode=0o755)
        run_path = transcript(self.root / "run.jsonl", init(self.workspace),
                              *[read(path, f"c{number}", content=path.read_text())
                                for number, (path, _, _) in enumerate(files)],
                              result())
        stream = observe("read-stream", str(run_path), "--installed-root", str(self.installed),
                         "--skill", SKILL, "--client", str(client))
        self.assertEqual(stream["installed_skill"]["other_copies_read_by_read_tool"],
                         [str(path) for path, _, names in files if names])

    @unittest.skipIf(os.geteuid() == 0, "root reads files whatever their mode")
    def test_unreadable_entries_in_another_copy_are_reported_on_that_copy(self):
        file_copy = self.home / ".agents/skills" / SKILL
        write(file_copy / "SKILL.md", SKILL_BODY)
        write(file_copy / "references/rulesets.md", REFERENCE_BODY).chmod(0)
        folder_copy = self.workspace / ".cursor/skills" / SKILL
        write(folder_copy / "SKILL.md", SKILL_BODY)
        write(folder_copy / "references/rulesets.md", REFERENCE_BODY)
        (folder_copy / "references").chmod(0)
        body_copy = self.home / ".claude/skills" / SKILL
        write(body_copy / "SKILL.md", SKILL_BODY).chmod(0)

        observed = self.shadowing()

        for copy_dir, unreadable in ((file_copy, "references/rulesets.md"),
                                     (folder_copy, "references/"),
                                     (body_copy, "SKILL.md")):
            with self.subTest(str(copy_dir)):
                copy = self.copy_for(observed, copy_dir)
                self.assertEqual([item["path"] for item in copy["unreadable"]], [unreadable])
                self.assertIsNone(copy["skill_tree_equal"])
        self.assertIsNone(self.copy_for(observed, body_copy)["skill_md_equal"])
        self.assertEqual([item for item in self.copy_for(observed, folder_copy)["differences"]
                          if item["kind"] == "missing"], [])
        self.assertEqual(self.copy_for(observed, self.installed / "skills" / SKILL)["unreadable"], [])

    def test_refuses_an_installed_skill_it_cannot_compare(self):
        references = self.installed / "skills" / SKILL / "references"

        def refused():
            return run("check-shadowing", "--skill", SKILL, "--plugin", "mergecraft",
                       "--installed-root", str(self.installed), "--home", str(self.home))

        with self.subTest("symlink"):
            link = references / "link.md"
            link.symlink_to("rulesets.md")
            completed = refused()
            link.unlink()
            self.assertEqual(completed.returncode, 1, completed.stdout)
            self.assertIn("installed Skill contains symbolic links",
                          json.loads(completed.stdout)["reason"])
        with self.subTest("special entry"):
            # Otherwise a copy without the named pipe would compare as equal to this one.
            pipe = references / "pipe"
            os.mkfifo(pipe)
            completed = refused()
            pipe.unlink()
            self.assertEqual(completed.returncode, 1, completed.stdout)
            self.assertEqual(json.loads(completed.stdout)["reason"],
                             "installed Skill contains a special entry: references/pipe")
        with self.subTest("not fully readable"):
            if os.geteuid() == 0:
                self.skipTest("root reads files whatever their mode")
            references.chmod(0)
            completed = refused()
            self.assertEqual(completed.returncode, 1, completed.stdout)
            self.assertIn("installed Skill is not fully readable",
                          json.loads(completed.stdout)["reason"])

    def test_malformed_claude_plugin_records_do_not_stop_the_scan(self):
        write(self.home / ".claude/plugins/installed_plugins.json",
              json.dumps({"version": 2, "plugins": ["mergecraft@market"]}))
        write(self.home / ".claude/settings.json", json.dumps({"enabledPlugins": ["mergecraft"]}))
        write(self.workspace / ".claude/settings.json", json.dumps(["not", "an", "object"]))

        observed = self.shadowing()

        self.assertEqual(observed["claude_installed_plugins"], [])
        self.assertEqual(observed["workspace_claude_settings"][0]["enabledPlugins"], None)

    def test_a_number_that_json_cannot_carry_makes_its_file_unreadable_not_the_scan(self):
        synced = make_member(self.home / ".claude/plugins/synced/a/mergecraft",
                             manifests=(".claude-plugin/plugin.json",))
        write(synced / ".claude-plugin/plugin.json", '{"name": "mergecraft", "version": NaN}')
        write(self.home / ".cursor/settings.json", '{"enabled_plugins": {"mergecraft": 1e400}}')

        completed = run("check-shadowing", "--skill", SKILL, "--plugin", "mergecraft",
                        "--installed-root", str(self.installed), "--home", str(self.home))

        self.assertEqual(completed.returncode, 0, completed.stdout)

        def not_json(name):
            raise AssertionError(f"the output holds {name}")

        observed = json.loads(completed.stdout, parse_constant=not_json)
        self.assertEqual(self.copy_for(observed, synced / "skills" / SKILL)["manifest"],
                         {"file": ".claude-plugin/plugin.json", "error": "unreadable manifest"})
        self.assertIsNone(observed["cursor_settings_enabled_plugins"])

    def test_json_nested_too_deeply_makes_its_file_unreadable_not_the_scan(self):
        nested = "[" * 200000 + "]" * 200000
        write(self.home / ".cursor/plugins/other/plugin.json", nested)
        write(self.workspace / ".claude/settings.json", nested)

        observed = self.shadowing()

        self.assertEqual(observed["workspace_claude_settings"], [
            {"workspace": str(self.workspace), "file": ".claude/settings.json",
             "error": "ValueError"}])

    def test_json_nested_more_than_256_levels_makes_its_file_unreadable(self):
        # The parser takes 2000 levels, but Python 3.12 cannot write them out, so
        # without the limit the whole scan would be refused there.
        def settings(levels):
            """An object whose enabledPlugins makes the file nest levels deep."""
            return '{"enabledPlugins": ' + "[" * (levels - 1) + "]" * (levels - 1) + "}"

        deep, edge = self.root / "deep", self.root / "edge"
        write(deep / ".claude/settings.json", settings(2000))
        write(deep / ".claude/settings.local.json", settings(257))
        write(edge / ".claude/settings.json", settings(256))

        observed = self.shadowing(workspaces=[deep, edge])

        self.assertEqual(observed["workspace_claude_settings"], [
            {"workspace": str(deep), "file": ".claude/settings.json", "error": "ValueError"},
            {"workspace": str(deep), "file": ".claude/settings.local.json",
             "error": "ValueError"},
            {"workspace": str(edge), "file": ".claude/settings.json",
             "enabledPlugins": json.loads(settings(256))["enabledPlugins"]}])

    @unittest.skipIf(os.geteuid() == 0, "root searches folders whatever their mode")
    def test_a_link_whose_target_cannot_be_read_is_recorded_as_unreadable(self):
        # A folder that can be listed but not searched shows its links' names but not
        # their targets. The installed member moves out of the folder that is locked.
        local = self.home / ".cursor/plugins/local"
        shutil.rmtree(self.installed)
        self.installed = make_member(self.root / "installed/mergecraft")
        locked = self.home / ".cursor/skills/locked"
        locked.mkdir(parents=True)
        (locked / "alink").symlink_to("/nonexistent-target")
        (local / "linked").symlink_to(self.root / "elsewhere")
        for folder in (locked, local):
            folder.chmod(0o644)
        try:
            observed = self.shadowing()
        finally:
            for folder in (locked, local):
                folder.chmod(0o755)

        for link in (locked / "alink", local / "linked"):
            self.assertIn({"path": str(link), "error": EACCES}, observed["unreadable"])
            self.assertIn({"link": str(link), "target": None, "resolved": None,
                           "outside_root": None, "followed": False}, observed["symlinks"])
        self.assertEqual(
            [(record["name"], record["symlink_target"], record["target_outside_local"])
             for record in observed["local_plugins"]], [("linked", None, None)])

    def test_never_waits_on_a_fifo(self):
        fifos = self.root / "fifos"
        fifos.mkdir()
        for name in ("plugins", "claude-settings", "cursor-settings", "workspace-settings",
                     "skill", "cloud"):
            os.mkfifo(fifos / name)
        (self.home / ".claude/plugins").mkdir(parents=True)
        (self.home / ".claude/plugins/installed_plugins.json").symlink_to(fifos / "plugins")
        (self.home / ".claude/settings.json").symlink_to(fifos / "claude-settings")
        (self.home / ".cursor/settings.json").symlink_to(fifos / "cursor-settings")
        (self.workspace / ".claude").mkdir(parents=True)
        (self.workspace / ".claude/settings.json").symlink_to(fifos / "workspace-settings")
        piped = self.home / ".claude/plugins/cache/m/mergecraft/skills" / SKILL
        piped.mkdir(parents=True)
        (piped / "SKILL.md").symlink_to(fifos / "skill")
        (self.home / ".cursor/cloud-skills").mkdir(parents=True)
        (self.home / ".cursor/cloud-skills" / f"{SKILL}.md").symlink_to(fifos / "cloud")

        observed = self.shadowing(timeout=20)

        self.assertIsNone(observed["claude_installed_plugins"])
        self.assertIsNone(observed["cursor_settings_enabled_plugins"])
        self.assertEqual(observed["workspace_claude_settings"][0]["error"], "OSError")
        self.assertNotIn(str(piped), [copy["skill_dir"] for copy in observed["copies"]])

    def test_mutually_linked_folders_are_each_walked_once(self):
        mesh = self.home / ".claude/plugins/mesh"
        folders = [mesh / f"d{index}" for index in range(8)]
        for folder in folders:
            folder.mkdir(parents=True)
        for folder in folders:
            for index, other in enumerate(folders):
                if other != folder:
                    (folder / f"l{index}").symlink_to(other)

        observed = self.shadowing(timeout=20)

        walked = [item["resolved"] for item in observed["symlinks"] if item["followed"]]
        self.assertEqual(len(walked), len(set(walked)))
        self.assertLessEqual(len(walked), 7)
        self.assertEqual(len(observed["symlinks"]), 56)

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


RUN = f"skills/{SKILL}/scripts/run.py"
OPENAI = f"skills/{SKILL}/agents/openai.yaml"
# The member root and the 12 entries of the Agent Plugins member ZIP that
# InstalledMemberTests' candidate stands for.
CANDIDATE_ENTRIES = 13


def make_agent_plugins_member(root, **options):
    """A member laid out as member_zip.py's Agent Plugins ZIP holds it: a root
    plugin.json, a Skill's agents/openai.yaml, scripts inside a Skill, and no
    .cursor-plugin/."""
    make_member(root, manifests=("plugin.json",), **options)
    write(root / OPENAI, "interface:\n  display_name: Configuring repositories\n")
    write(root / RUN, "print('x')\n", mode=0o755)
    return root


class InstalledMemberTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.source = make_agent_plugins_member(self.root / "candidate/plugins/mergecraft")
        self.record = derivative(self.root / "derivative", self.source)
        self.installed = self.root / "home/.cursor/plugins/local/mergecraft"

    def tearDown(self):
        for path in self.root.rglob("*"):
            if not path.is_symlink():
                path.chmod(0o755 if path.is_dir() else 0o644)
        self.directory.cleanup()

    def check(self, expect, record=None):
        return observe("check-installed", "--installed", str(self.installed),
                       "--candidate", str(record or self.record), expect=expect)

    def install_copy(self):
        self.installed.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.source, self.installed)

    def test_an_exact_installed_copy_matches_the_candidate_record(self):
        self.install_copy()

        observed = self.check(expect=0)

        self.assertTrue(observed["equal"])
        self.assertEqual(observed["verdict"], "equal")
        # Matching files say nothing of the route that installed them.
        self.assertEqual(observed["install_route"], "unknown")
        self.assertEqual(observed["contract"], "cursor-member-installed-v1")
        self.assertEqual(observed["entries"]["matching"], CANDIDATE_ENTRIES)
        for key in ("changed", "missing", "extra", "mode_changed", "kind_changed",
                    "symlinks", "special", "unreadable"):
            self.assertEqual(observed["entries"][key], [], key)
        self.assertEqual(observed["candidate"], {
            "record": str(self.record), "record_sha256": sha(self.record.read_bytes()),
            "schema": "provingkit-member-zip-derivative-v1", "target": "agent-plugins",
            "member": "mergecraft", "version": "0.1.0-alpha.1",
            "zip_name": "provingkit-mergecraft-0.1.0-alpha.1.zip", "zip_sha256": "ab" * 32,
            "entries": CANDIDATE_ENTRIES})
        self.assertEqual(observed["installed"]["manifest"],
                         {"file": "plugin.json", "name": "mergecraft",
                          "version": "0.1.0-alpha.1"})
        notes = " ".join(observed["notes"])
        for phrase in ("Agent Plugins or Claude target", "holds that ZIP's files with their modes",
                       "not graded", "install_route is unknown",
                       "Files present in both the folder and the record are compared",
                       "compare candidate.record_sha256", "member_zip.py derive",
                       "member_zip.py verify"):
            self.assertIn(phrase, notes)

    def test_reports_changed_missing_and_extra_files(self):
        self.install_copy()
        (self.installed / "skills" / SKILL / "SKILL.md").write_text("stale\n")
        (self.installed / "skills" / SKILL / "references/rulesets.md").unlink()
        write(self.installed / "skills" / SKILL / "notes/extra.md", "x: 1\n")

        observed = self.check(expect=3)

        entries = observed["entries"]
        self.assertFalse(observed["equal"])
        self.assertEqual(observed["verdict"], "different")
        # Without .cursor-plugin/ the check does not guess which route installed it.
        self.assertEqual(observed["install_route"], "unknown")
        self.assertEqual(entries["changed"], [{
            "path": f"skills/{SKILL}/SKILL.md", "installed_sha256": sha("stale\n"),
            "candidate_sha256": sha(SKILL_BODY)}])
        self.assertEqual(entries["missing"], [{"path": f"skills/{SKILL}/references/rulesets.md",
                                               "kind": "file",
                                               "candidate_sha256": sha(REFERENCE_BODY)}])
        self.assertEqual(entries["extra"], [
            {"path": f"skills/{SKILL}/notes/", "kind": "directory", "installed_sha256": None},
            {"path": f"skills/{SKILL}/notes/extra.md", "kind": "file",
             "installed_sha256": sha("x: 1\n")}])

    def test_a_folder_that_holds_the_cursor_projection_marker_is_not_graded(self):
        # Every other entry matches; .cursor-plugin/ alone marks the Cursor projection.
        self.install_copy()
        write(self.installed / ".cursor-plugin/plugin.json",
              json.dumps({"name": "mergecraft", "version": "0.1.0-alpha.1"}))

        observed = self.check(expect=4)

        self.assertEqual(observed["verdict"], NOT_GRADED)
        self.assertEqual(observed["install_route"], "cursor-projection")
        self.assertIsNone(observed["equal"])
        self.assertIsNone(observed["entries"])

    def test_a_lost_exec_bit_a_setuid_bit_and_an_extra_empty_folder_are_each_detected(self):
        cases = {
            "lost exec bit": (lambda: (self.installed / RUN).chmod(0o644),
                              "mode_changed", {"path": RUN,
                                               "installed_mode": "0644",
                                               "candidate_mode": "0755"}),
            "setuid bit": (lambda: (self.installed / RUN).chmod(0o4755),
                           "mode_changed", {"path": RUN,
                                            "installed_mode": "4755",
                                            "candidate_mode": "0755"}),
            "extra empty folder": (lambda: (self.installed / "skills/empty").mkdir(),
                                   "extra", {"path": "skills/empty/", "kind": "directory",
                                             "installed_sha256": None}),
        }
        for label, (change, key, expected) in cases.items():
            with self.subTest(label):
                if self.installed.exists():
                    shutil.rmtree(self.installed)
                self.install_copy()
                change()

                observed = self.check(expect=3)

                self.assertEqual(observed["entries"][key], [expected])
                self.assertEqual(observed["entries"]["matching"],
                                 CANDIDATE_ENTRIES if key == "extra" else CANDIDATE_ENTRIES - 1)

    def test_a_changed_folder_mode_is_detected(self):
        self.install_copy()
        # The candidate's mode follows the umask, so pick a mode that differs from it.
        candidate_mode = f"{stat.S_IMODE(self.source.joinpath('skills').stat().st_mode):04o}"
        installed_mode = "0700" if candidate_mode != "0700" else "0750"
        (self.installed / "skills").chmod(int(installed_mode, 8))

        observed = self.check(expect=3)

        self.assertEqual(observed["entries"]["mode_changed"], [
            {"path": "skills/", "installed_mode": installed_mode,
             "candidate_mode": candidate_mode}])

    def test_a_folder_whose_files_all_match_can_differ_only_in_mode_and_the_notes_say_why(self):
        # As an installer that drops the exec bit would leave it.
        self.install_copy()
        (self.installed / RUN).chmod(0o644)

        observed = self.check(expect=3)

        entries = observed["entries"]
        for key in ("changed", "missing", "extra", "kind_changed"):
            self.assertEqual(entries[key], [], key)
        self.assertEqual(entries["mode_changed"], [
            {"path": RUN, "installed_mode": "0644", "candidate_mode": "0755"}])
        notes = " ".join(observed["notes"])
        for phrase in ("The installer, not the record, sets an installed folder's modes",
                       "how the Claude marketplace sets them has not been observed",
                       "a folder whose files all match can still differ in mode_changed"):
            self.assertIn(phrase, notes)

    def test_the_member_folders_own_mode_is_reported_beside_the_comparison(self):
        self.install_copy()
        candidate_mode = f"{stat.S_IMODE(self.source.stat().st_mode):04o}"
        installed_mode = "0750" if candidate_mode != "0750" else "0700"
        self.installed.chmod(int(installed_mode, 8))

        observed = self.check(expect=0)

        self.assertTrue(observed["equal"])
        self.assertEqual(observed["entries"]["mode_changed"], [])
        self.assertEqual(observed["entries"]["matching"], CANDIDATE_ENTRIES)
        self.assertEqual(observed["root_mode"],
                         {"installed": installed_mode, "candidate": candidate_mode})

    def test_installed_bytes_that_differ_from_the_candidate_can_match_what_the_run_read(self):
        self.install_copy()
        stale = "---\nname: configuring-repositories\n---\nstale installed body\n"
        (self.installed / "skills" / SKILL / "SKILL.md").write_text(stale)
        client = write(self.root / "bin/agent", CLIENT_BODY, mode=0o755)
        path = transcript(self.root / "run.jsonl", init(self.root),
                          read(self.installed / "skills" / SKILL / "SKILL.md", "c1",
                               content=stale), result())

        seen = observe("read-stream", str(path), "--installed-root", str(self.installed),
                       "--skill", SKILL, "--client", str(client))
        observed = self.check(expect=3)

        self.assertIs(seen["installed_skill"]["installed_body_read"], True)
        note = next((note for note in seen["notes"]
                     if "check-installed" in note and "content_sha256" in note), None)
        self.assertIsNotNone(note, seen["notes"])
        self.assertIn("does not change between the two runs", note)
        self.assertIn("skill_reads", note)
        self.assertIn("does not grade a folder that holds .cursor-plugin/, as one installed "
                      "from the Cursor projection does", note)
        self.assertNotIn("binds that copy", note)
        self.assertEqual(observed["entries"]["changed"], [{
            "path": f"skills/{SKILL}/SKILL.md", "installed_sha256": sha(stale),
            "candidate_sha256": sha(SKILL_BODY)}])

    def test_a_different_candidate_version_does_not_match(self):
        self.install_copy()
        other = make_agent_plugins_member(self.root / "other/mergecraft", version="0.1.0-alpha.2",
                                          skill_body=SKILL_BODY + "new\n")
        record = derivative(self.root / "other-derivative", other, version="0.1.0-alpha.2")

        observed = self.check(expect=3, record=record)

        self.assertEqual(observed["candidate"]["version"], "0.1.0-alpha.2")
        self.assertEqual([item["path"] for item in observed["entries"]["changed"]],
                         ["plugin.json", f"skills/{SKILL}/SKILL.md"])

    def test_reports_symlinks_in_the_installed_folder_without_following_them(self):
        self.install_copy()
        outside = write(self.root / "elsewhere/secret.md", "outside\n")
        reference = self.installed / "skills" / SKILL / "references/rulesets.md"
        reference.unlink()
        reference.symlink_to(outside)

        observed = self.check(expect=3)

        self.assertEqual(observed["entries"]["symlinks"], [{
            "path": f"skills/{SKILL}/references/rulesets.md", "target": str(outside)}])
        self.assertEqual(observed["entries"]["kind_changed"], [{
            "path": f"skills/{SKILL}/references/rulesets.md", "installed_kind": "symlink",
            "candidate_kind": "file"}])

    def test_an_installed_path_that_is_absent_a_file_or_a_link_is_reported(self):
        observed = self.check(expect=3)
        self.assertEqual(observed["installed"]["kind"], "absent")
        self.assertEqual(len(observed["entries"]["missing"]), CANDIDATE_ENTRIES)

        write(self.installed, "not a folder\n")
        observed = self.check(expect=3)
        self.assertEqual(observed["installed"]["kind"], "file")
        self.assertEqual(len(observed["entries"]["missing"]), CANDIDATE_ENTRIES)

        self.installed.unlink()
        self.installed.symlink_to(self.source)
        observed = self.check(expect=3)
        self.assertEqual(observed["installed"]["symlink_target"], str(self.source))
        self.assertEqual(observed["installed"]["kind"], "directory")

    @unittest.skipIf(os.geteuid() == 0, "root reads files whatever their mode")
    def test_unreadable_installed_entries_are_differences_not_refusals(self):
        for label, target, recorded in (
                ("file", RUN, RUN),
                ("folder", f"skills/{SKILL}/references", f"skills/{SKILL}/references/"),
                ("member folder", ".", "./")):
            with self.subTest(label):
                if self.installed.exists():
                    for path in self.installed.rglob("*"):
                        path.chmod(0o755)
                    shutil.rmtree(self.installed)
                self.install_copy()
                (self.installed / target).chmod(0)
                try:
                    observed = self.check(expect=3)
                finally:
                    (self.installed / target).chmod(0o755)

                self.assertEqual([item["path"] for item in observed["entries"]["unreadable"]],
                                 [recorded])
                self.assertEqual(observed["entries"]["missing"], [])

    @unittest.skipIf(os.geteuid() == 0, "root reads files whatever their mode")
    def test_entries_under_a_folder_listed_but_not_searchable_are_unseen_not_missing(self):
        # Read without search permission: the walk sees each name but not its kind.
        self.install_copy()
        skill = self.installed / "skills" / SKILL
        skill.chmod(0o644)
        try:
            observed = self.check(expect=3)
        finally:
            skill.chmod(0o755)

        entries = observed["entries"]
        self.assertEqual([item["path"] for item in entries["unreadable"]],
                         [f"skills/{SKILL}/{name}"
                          for name in ("SKILL.md", "agents", "references", "scripts")])
        self.assertEqual(entries["missing"], [])
        self.assertEqual([item["path"] for item in entries["mode_changed"]], [f"skills/{SKILL}/"])

    def test_a_manifest_in_a_linked_folder_is_not_read(self):
        outside = write(self.root / "elsewhere/plugin.json",
                        json.dumps({"name": "other", "version": "9.9.9"})).parent
        for folder in (".cursor-plugin", ".claude-plugin"):
            with self.subTest(folder):
                if self.installed.exists():
                    shutil.rmtree(self.installed)
                self.install_copy()
                (self.installed / folder).symlink_to(outside)

                observed = self.check(expect=3)

                self.assertEqual(observed["installed"]["manifest"],
                                 {"file": "plugin.json", "name": "mergecraft",
                                  "version": "0.1.0-alpha.1"})
                self.assertEqual(observed["entries"]["symlinks"],
                                 [{"path": folder, "target": str(outside)}])

    def test_refuses_a_candidate_that_is_not_a_derivative_record(self):
        self.install_copy()
        record = json.loads(self.record.read_text())
        traversal = dict(record, entries=record["entries"] + [
            {"path": "../outside", "kind": "file", "mode": "0644", "bytes": 0, "sha256": sha("")}])
        cases = {
            "absent": self.root / "absent.json",
            "folder": self.source,
            "other schema": write(self.root / "schema.json",
                                  json.dumps(dict(record, schema="something-else"))),
            "traversal": write(self.root / "traversal.json", json.dumps(traversal)),
        }
        for label, candidate in cases.items():
            with self.subTest(label):
                completed = run("check-installed", "--installed", str(self.installed),
                                "--candidate", str(candidate))

                self.assertEqual(completed.returncode, 1, completed.stdout)
                self.assertEqual(json.loads(completed.stdout)["status"], "rejected")


def tree(folder):
    """Every entry under folder as check-installed names it: folders end in "/"."""
    return {path.relative_to(folder).as_posix() + ("/" if path.is_dir() else "")
            for path in folder.rglob("*")}


class ProjectionInstallTests(unittest.TestCase):
    """check-installed against one member as the release projector lays it out for
    each target, with records in member_zip.py's shape for the two ZIP targets."""

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        environment = {name: value for name, value in os.environ.items()
                       if name not in ("GIT_DIR", "GIT_WORK_TREE")}
        cls.members = {}
        for target in ("agent-plugins", "claude", "cursor"):
            output = cls.root / f"projection-{target}"
            completed = subprocess.run(
                [sys.executable, "-B", str(PROJECTOR), "--source", str(REPOSITORY),
                 "--output", str(output), "--target", target, "--slate", "mergecraft"],
                env=environment, capture_output=True, text=True, check=False, timeout=300)
            if completed.returncode != 0:
                raise AssertionError(f"projecting {target} failed:\n{completed.stderr}")
            cls.members[target] = output / "plugins/mergecraft"
        cls.records = {target: derivative(cls.root / f"record-{target}", cls.members[target],
                                          target=target)
                       for target in ("agent-plugins", "claude")}

    def install(self, target):
        installed = Path(tempfile.mkdtemp(dir=self.root)) / "mergecraft"
        shutil.copytree(self.members[target], installed)
        return installed

    def check(self, installed, target, expect):
        return observe("check-installed", "--installed", str(installed),
                       "--candidate", str(self.records[target]), expect=expect)

    def test_only_the_cursor_projection_holds_the_marker(self):
        agent = self.members["agent-plugins"]
        self.assertTrue((agent / "plugin.json").is_file())
        self.assertTrue(list(agent.glob("skills/*/agents/openai.yaml")))
        for target in ("agent-plugins", "claude"):
            self.assertFalse((self.members[target] / ".cursor-plugin").exists(), target)
        self.assertTrue((self.members["cursor"] / ".cursor-plugin").is_dir())

    def test_a_folder_installed_from_a_zip_targets_projection_can_equal_its_record(self):
        for target in ("agent-plugins", "claude"):
            with self.subTest(target):
                observed = self.check(self.install(target), target, expect=0)

                self.assertEqual((observed["verdict"], observed["install_route"]),
                                 ("equal", "unknown"))
                self.assertEqual(observed["candidate"]["target"], target)

    def test_a_folder_installed_from_the_cursor_projection_is_not_graded(self):
        installed = self.install("cursor")
        for target in ("agent-plugins", "claude"):
            with self.subTest(target):
                observed = self.check(installed, target, expect=4)

                self.assertEqual(observed["verdict"], NOT_GRADED)
                self.assertEqual(observed["install_route"], "cursor-projection")
                self.assertIsNone(observed["equal"])
                self.assertIsNone(observed["entries"])

    def test_without_its_marker_a_cursor_projection_differs_and_its_route_is_unknown(self):
        installed = self.install("cursor")
        shutil.rmtree(installed / ".cursor-plugin")
        agent = self.members["agent-plugins"]

        observed = self.check(installed, "agent-plugins", expect=3)

        self.assertEqual((observed["verdict"], observed["install_route"]),
                         ("different", "unknown"))
        entries = observed["entries"]
        missing = [item["path"] for item in entries["missing"]]
        extra = [item["path"] for item in entries["extra"]]
        # Entries only one projection holds are missing or extra, such as each Skill's
        # agents/openai.yaml, which the Cursor projection leaves out.
        self.assertEqual(missing, sorted(tree(agent) - tree(installed)))
        self.assertEqual(extra, sorted(tree(installed) - tree(agent)))
        self.assertTrue(missing or extra)
        # Files present in both are still compared, and match.
        self.assertEqual((entries["changed"], entries["mode_changed"]), ([], []))
        self.assertEqual(entries["matching"], len(tree(agent) & tree(installed)) + 1)


if __name__ == "__main__":
    unittest.main()
