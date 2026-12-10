"""Consumer examples: a Claude Code caller delegates one task to a Gemini worker.

The helper runs as its caller runs it, through its command line, against a
scripted stand-in for the Antigravity CLI placed first on PATH. The stand-in
records every invocation; no network, account, or real CLI is used. These
examples establish the helper's behavior against that stand-in only, not the
installed CLI's behavior.
"""

import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "plugins/surreal-intercom/skills/communicating-with-agents"
SCRIPTS = SKILL / "scripts"
HELPER = SCRIPTS / "antigravity_gemini_worker.py"
MAILBOX = SCRIPTS / "native_codex_mailbox.py"
REFERENCE = SKILL / "references/antigravity-gemini-worker.md"

MODELS = [
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
]
NEW_CONVERSATION = "4d0c9a5e-1f6b-4c1e-9d55-0a7e7c2b9f10"
OTHER_CONVERSATION = "9b1f3e77-2c4d-4e8a-8f00-6a5d4c3b2a19"
USAGE = {"input_tokens": 25992, "output_tokens": 412, "thinking_tokens": 1306,
         "cache_read_tokens": 0, "total_tokens": 27710}
NEON_XHIGH_LOG = [
    'I1210 15:42:00.875988 1 printmode.go:209] Print mode: starting '
    '(promptLength=70, model="gemini-4-neon-xhigh", conversationID="")',
    "I1210 15:42:00.894185 1 printmode.go:966] Print mode: applying agent mode plan",
    'I1210 15:42:01.444214 1 model_config_manager.go:379] Propagating selected '
    'model override to backend: label="Gemini 4 Neon (XHigh)"',
]

# The stand-in follows the adapter facts the reference lists. A scenario file
# scripts each answer, and every invocation is appended to a calls file.
STAND_IN = r'''
import json, os, signal, sys, time

scenario = json.load(open(os.environ["FAKE_AGY_SCENARIO"]))
argv = sys.argv[1:]
with open(os.environ["FAKE_AGY_CALLS"], "a") as calls:
    calls.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "pid": os.getpid()}) + "\n")
signed_out = os.path.exists(os.environ["FAKE_AGY_CALLS"] + ".signed-out")
if argv == ["--version"]:
    print(scenario.get("version", "1.5.28"))
    sys.exit(0)
if argv == ["login", "--status"]:
    if scenario.get("signed_in", True) and not signed_out:
        print("Signed in as someone@example.invalid (Google OAuth).")
        sys.exit(0)
    print("Not signed in.")
    sys.exit(1)
if argv[:1] == ["login"]:
    sys.exit(97)
if argv == ["models"]:
    print("Fetching available models...", file=sys.stderr)
    for slug, label in scenario["models"]:
        print(slug + "\t" + label)
    sys.exit(scenario.get("models_exit", 0))
prompts = [item for item in argv if item.startswith("--print=")]
if len(prompts) != 1:
    print("error: unsupported stand-in invocation", file=sys.stderr)
    sys.exit(2)
options = {}
index = 0
while index < len(argv):
    item = argv[index]
    if item.startswith("--print="):
        index += 1
        continue
    options.setdefault(item, []).append(argv[index + 1])
    index += 2
turn = scenario["turn"]
with open(options["--log-file"][0], "a") as log:
    for line in turn.get("log", []):
        log.write(line + "\n")
with open(os.environ["FAKE_AGY_CALLS"] + ".pid", "w") as marker:
    marker.write(str(os.getpid()))
if turn.get("sign_out"):
    open(os.environ["FAKE_AGY_CALLS"] + ".signed-out", "w").close()
if turn.get("ignore_term"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
limit = int(options["--print-timeout"][0].rstrip("s"))
if turn.get("sleep"):
    if turn.get("honor_print_timeout", True) and turn["sleep"] > limit:
        time.sleep(limit)
        print(json.dumps(turn["timeout_result"]))
        print("[agy] print timeout after %ds" % limit, file=sys.stderr)
        sys.exit(3)
    time.sleep(turn["sleep"])
if turn.get("die"):
    os.kill(os.getpid(), signal.SIGKILL)
stdout = turn.get("stdout", "")
sys.stdout.write(stdout if isinstance(stdout, str) else json.dumps(stdout) + "\n")
sys.stderr.write(turn.get("stderr", ""))
sys.exit(turn.get("exit", 0))
'''


def success(response, conversation=NEW_CONVERSATION, **fields):
    return {"conversation_id": conversation, "status": "SUCCESS", "response": response,
            "duration_seconds": 41.5, "num_turns": 1, "usage": USAGE, **fields}


def reference_request():
    """The procedure's own request example, as a caller would copy it."""
    text = REFERENCE.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)```", text, re.DOTALL)
    assert len(blocks) == 1, "the procedure has exactly one request example"
    return json.loads(blocks[0])


def reference_outcomes():
    text = REFERENCE.read_text(encoding="utf-8")
    section = text.split("## Read The Outcome", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\| `([a-z_]+)` \|", section, re.MULTILINE)


class Caller(unittest.TestCase):
    """A caller with a private capture root, a mailbox, and a workspace."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        stand_in_dir = self.base / "bin"
        stand_in_dir.mkdir()
        stand_in = stand_in_dir / "agy"
        stand_in.write_text("#!" + sys.executable + "\n" + STAND_IN, encoding="utf-8")
        stand_in.chmod(0o755)
        self.root = self.base / "captures"
        self.root.mkdir(mode=0o700)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.mailbox = self.base / "mailbox.sqlite"
        subprocess.run([sys.executable, "-B", str(MAILBOX), "--store", str(self.mailbox), "init"],
                       check=True, capture_output=True)
        # The helper's private log folder lands under the test root, so a helper
        # that a test kills outright leaves nothing behind.
        (self.base / "tmp").mkdir()
        self.scenario_path = self.base / "scenario.json"
        self.calls_path = self.base / "calls.jsonl"
        self.env = {**os.environ, "PATH": f"{stand_in_dir}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_AGY_SCENARIO": str(self.scenario_path),
                    "FAKE_AGY_CALLS": str(self.calls_path), "TMPDIR": str(self.base / "tmp")}
        self.script(turn={"stdout": success("No factual errors found.")})

    def script(self, *, turn, signed_in=True, models=MODELS):
        self.scenario_path.write_text(json.dumps(
            {"signed_in": signed_in, "models": models, "turn": turn}), encoding="utf-8")

    def request(self, **changes):
        value = reference_request()
        value.update(workspace=str(self.workspace), mailbox=str(self.mailbox))
        value.update(changes)
        return value

    def run_helper(self, request, *arguments, timeout=60):
        path = self.base / f"request-{time.monotonic_ns()}.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "-B", str(HELPER), "--root", str(self.root),
             *(arguments or ("run", "--input", str(path)))],
            env=self.env, capture_output=True, text=True, timeout=timeout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def show(self, operation_id):
        return self.run_helper(None, "show", operation_id)

    def calls(self):
        if not self.calls_path.exists():
            return []
        return [json.loads(line) for line in self.calls_path.read_text().splitlines()]

    def turns(self):
        return [call for call in self.calls() if any(
            item.startswith("--print=") for item in call["argv"])]

    def attempt(self, message_id):
        completed = subprocess.run(
            [sys.executable, "-B", str(MAILBOX), "--store", str(self.mailbox), "show", message_id],
            capture_output=True, text=True)
        return json.loads(completed.stdout) if completed.returncode == 0 else None

    # Consumer assertions, stated in the caller's terms.

    def assert_completed(self, result, *, response, conversation_id):
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(result["task_sent"], "yes")
        self.assertEqual(result["response"], response)
        self.assertEqual(result["conversation_id"], conversation_id)

    def assert_not_sent(self, result, outcome):
        self.assertEqual(result["outcome"], outcome, result)
        self.assertEqual(result["task_sent"], "no")
        self.assertEqual(self.turns(), [])

    def assert_uncertain(self, result, outcome):
        self.assertEqual(result["outcome"], outcome, result)
        self.assertEqual(result["task_sent"], "possibly")
        self.assertNotEqual(result["outcome"], "completed")

    def assert_record(self, result, *, effort="xhigh", slug="gemini-4-neon-xhigh"):
        self.assertEqual(result["selection"]["model"], "gemini-4-neon")
        self.assertEqual(result["selection"]["effort"], effort)
        self.assertEqual(result["selection"]["slug"], slug)
        self.assertEqual(result["permission_mode"]["requested"], "plan")


class ConsumerExamples(Caller):
    def test_completed_task_returns_the_response_and_its_record(self):
        self.script(turn={"stdout": success("Line 3: the date is wrong."),
                          "log": NEON_XHIGH_LOG})
        request = self.request()
        result = self.run_helper(request)

        self.assert_completed(result, response="Line 3: the date is wrong.",
                              conversation_id=NEW_CONVERSATION)
        self.assert_record(result)
        self.assertEqual(result["selection"]["label"], "Gemini 4 Neon (XHigh)")
        self.assertTrue(result["selection"]["offered"])
        self.assertEqual(result["model_observed"],
                         {"source": "cli-log", "labels": ["Gemini 4 Neon (XHigh)"],
                          "matches_selection": True})
        self.assertEqual(result["permission_mode"], {"requested": "plan", "observed": "plan"})
        self.assertEqual(result["usage"], USAGE)
        self.assertEqual(result["harness"]["duration_seconds"], 41.5)
        self.assertEqual(result["harness"]["status"], "SUCCESS")
        self.assertIsInstance(result["elapsed_seconds"], float)
        self.assertEqual(result["continuity"], "new")

        [turn] = self.turns()
        argv = turn["argv"]
        self.assertEqual(turn["cwd"], str(self.workspace))
        self.assertIn("--print=" + request["payload"], argv)
        for flag, value in (("--model", "gemini-4-neon-xhigh"), ("--mode", "plan"),
                            ("--output-format", "json"), ("--print-timeout", "900s")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        for restriction in ("--sandbox", "--dangerously-skip-permissions", "--settings",
                            "--conversation", "--effort"):
            self.assertNotIn(restriction, argv)
        self.assertNotIn(["login"], [call["argv"] for call in self.calls()])

        attempt = self.attempt(request["message_id"])
        self.assertEqual(attempt["state"], "completed")
        self.assertEqual(attempt["attempts"][0]["attempt_id"], request["attempt_id"])
        self.assertEqual(self.show(request["operation_id"])["outcome"], "completed")

    def test_failure_the_harness_reports_is_returned_and_never_resent(self):
        failure = {"conversation_id": NEW_CONVERSATION, "status": "ERROR",
                   "response": "Partial", "error": "model request failed",
                   "duration_seconds": 3.0, "num_turns": 1, "usage": USAGE,
                   "finished_reason": "error"}
        self.script(turn={"stdout": failure, "exit": 3,
                          "stderr": 'AGY_ERROR: {"status":"UNAVAILABLE","retryable":true}\n'})
        request = self.request()
        result = self.run_helper(request)

        self.assert_uncertain(result, "failed")
        self.assertEqual(result["harness"]["error"], "model request failed")
        self.assertEqual(result["harness"]["agy_error"],
                         {"status": "UNAVAILABLE", "retryable": True})
        self.assertEqual(result["conversation_id"], NEW_CONVERSATION)
        self.assertEqual(result["response"], "Partial")
        self.assertEqual(self.attempt(request["message_id"])["state"], "unknown")

        again = self.run_helper(request)
        self.assertEqual(again["outcome"], "failed")
        self.assertEqual(len(self.turns()), 1)

    def test_wait_that_ran_out_keeps_the_partial_result_without_resending(self):
        partial = {"conversation_id": NEW_CONVERSATION, "status": "ERROR",
                   "response": "Reviewed lines 1-40 so far.", "error": "print timeout",
                   "duration_seconds": 1.0, "num_turns": 1, "usage": USAGE,
                   "finished_reason": "print_timeout"}
        self.script(turn={"sleep": 5, "timeout_result": partial})
        request = self.request(wait_seconds=1)
        result = self.run_helper(request)

        self.assert_uncertain(result, "wait_expired")
        self.assertEqual(result["reason"], "harness_print_timeout")
        self.assertEqual(result["response"], "Reviewed lines 1-40 so far.")
        self.assertEqual(result["conversation_id"], NEW_CONVERSATION)
        self.assertEqual(self.attempt(request["message_id"])["state"], "unknown")

        again = self.run_helper(request)
        self.assertEqual(again["outcome"], "wait_expired")
        self.assertEqual(len(self.turns()), 1)

    def test_unsupported_model_or_effort_is_refused_before_anything_is_sent(self):
        for model, effort, offered in (
            ("gemini-4-neon", "max", ["high", "low", "medium", "xhigh"]),
            ("gemini-4-carbon", "xhigh", ["high", "low", "medium"]),
            ("gemini-9-ultra", "high", []),
        ):
            with self.subTest(model=model, effort=effort):
                request = self.request(operation_id=f"{model}-{effort}", model=model,
                                       effort=effort)
                result = self.run_helper(request)
                self.assert_not_sent(result, "unsupported_selection")
                self.assertEqual(result["selection"]["model"], model)
                self.assertEqual(result["selection"]["effort"], effort)
                self.assertFalse(result["selection"]["offered"])
                self.assertEqual(result["selection"]["offered_efforts"], offered)
                self.assertIsNone(self.attempt(request["message_id"]))
                self.assertEqual(self.show(request["operation_id"])["selection"]["effort"],
                                 effort)

    def test_missing_sign_in_is_an_operator_blocker_and_nothing_is_sent(self):
        self.script(signed_in=False, turn={"stdout": success("unused")})
        request = self.request()
        result = self.run_helper(request)

        self.assert_not_sent(result, "sign_in_required")
        self.assertEqual(result["reason"], "not_signed_in")
        self.assertEqual([call["argv"] for call in self.calls()],
                         [["--version"], ["login", "--status"]])
        self.assertIsNone(self.attempt(request["message_id"]))

    def test_sign_in_lost_during_the_run_is_reported_as_the_blocker(self):
        failure = {"conversation_id": NEW_CONVERSATION, "status": "ERROR", "response": "",
                   "error": "You are not logged into Antigravity.", "duration_seconds": 0.5,
                   "num_turns": 0, "usage": USAGE, "finished_reason": "error"}
        self.script(turn={"stdout": failure, "exit": 1, "sign_out": True})
        result = self.run_helper(self.request())

        self.assert_uncertain(result, "sign_in_required")
        self.assertEqual(result["reason"], "sign_in_lost_during_run")
        self.assertEqual(result["harness"]["error"], "You are not logged into Antigravity.")

    def test_continuation_sends_the_follow_up_to_the_same_conversation(self):
        self.script(turn={"stdout": success("Line 3: the date is wrong.")})
        first = self.request()
        self.assert_completed(self.run_helper(first), response="Line 3: the date is wrong.",
                              conversation_id=NEW_CONVERSATION)

        self.script(turn={"stdout": success("The correct date is 1969.")})
        follow_up = self.request(operation_id="review-notes-2", message_id="review-notes-2",
                                 attempt_id="review-notes-2-attempt-1",
                                 payload="What is the correct date on line 3?",
                                 previous_operation_id=first["operation_id"])
        result = self.run_helper(follow_up)

        self.assert_completed(result, response="The correct date is 1969.",
                              conversation_id=NEW_CONVERSATION)
        self.assertEqual(result["continuity"], "same")
        self.assertEqual(result["previous_operation_id"], first["operation_id"])
        argv = self.turns()[-1]["argv"]
        self.assertEqual(argv[argv.index("--conversation") + 1], NEW_CONVERSATION)
        self.assertIn("--print=What is the correct date on line 3?", argv)
        self.assertEqual(len(self.turns()), 2)


class Controls(Caller):
    """Mechanism success without the caller's result must not read as completion."""

    def test_wrong_expectations_fail(self):
        self.script(turn={"stdout": success("Done.")})
        result = self.run_helper(self.request())
        with self.assertRaises(AssertionError):
            self.assert_completed(result, response="Done.", conversation_id=OTHER_CONVERSATION)
        with self.assertRaises(AssertionError):
            self.assert_completed(result, response="Something else.",
                                  conversation_id=NEW_CONVERSATION)
        with self.assertRaises(AssertionError):
            self.assert_uncertain(result, "failed")

    def test_success_status_without_a_worker_turn_is_not_completion(self):
        self.script(turn={"stdout": success("", conversation="", num_turns=0)})
        result = self.run_helper(self.request())
        self.assert_uncertain(result, "lost")
        self.assertEqual(result["reason"], "no_worker_turn")

    def test_unreadable_result_is_lost_even_with_exit_status_zero(self):
        self.script(turn={"stdout": "Done, everything looks fine.\n"})
        result = self.run_helper(self.request())
        self.assert_uncertain(result, "lost")
        self.assertEqual(result["reason"], "result_unreadable")

    def test_worker_ended_by_a_signal_is_lost(self):
        self.script(turn={"die": True})
        result = self.run_helper(self.request())
        self.assert_uncertain(result, "lost")
        self.assertEqual(result["reason"], "worker_ended_by_signal")
        self.assertEqual(result["worker_process"]["signal"], signal.SIGKILL)

    def test_continuation_answered_in_another_conversation_is_not_completion(self):
        first = self.request()
        self.run_helper(first)
        self.script(turn={"stdout": success("Answer.", conversation=OTHER_CONVERSATION)})
        result = self.run_helper(self.request(
            operation_id="next", message_id="next", attempt_id="next-1",
            previous_operation_id=first["operation_id"]))
        self.assert_uncertain(result, "lost")
        self.assertEqual(result["reason"], "conversation_changed")
        self.assertEqual(result["continuity"], "different")

    def test_a_log_naming_another_model_is_reported(self):
        log = [line.replace("(XHigh)", "(High)") for line in NEON_XHIGH_LOG]
        self.script(turn={"stdout": success("Done."), "log": log})
        result = self.run_helper(self.request())
        self.assertEqual(result["model_observed"]["matches_selection"], False)
        self.assertEqual(result["model_observed"]["labels"], ["Gemini 4 Neon (High)"])

    def test_continuation_refuses_conversations_this_caller_did_not_start(self):
        unsupported = self.request(operation_id="unsupported", message_id="unsupported",
                                   attempt_id="unsupported-1", effort="max")
        self.run_helper(unsupported)
        started = self.request(operation_id="started", message_id="started",
                               attempt_id="started-1")
        self.run_helper(started)
        stranger = {"thread_id": "someone-else", "host_id": "local"}
        for previous, owner, reason in (
            ("never-ran", None, "previous_operation_unknown"),
            ("unsupported", None, "previous_conversation_unavailable"),
            ("started", stranger, "previous_owner_mismatch"),
        ):
            with self.subTest(reason=reason):
                changes = {"operation_id": "follow-" + reason, "message_id": "m-" + reason,
                           "attempt_id": "a-" + reason, "previous_operation_id": previous}
                if owner is not None:
                    changes["owner"] = owner
                result = self.run_helper(self.request(**changes))
                self.assertEqual(result["outcome"], "refused", result)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["task_sent"], "no")
        self.assertEqual(len(self.turns()), 1)

    def test_same_operation_with_a_different_request_is_refused(self):
        request = self.request()
        self.run_helper(request)
        result = self.run_helper(self.request(payload="A different task."))
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(result["reason"], "operation_conflict")
        self.assertEqual(len(self.turns()), 1)

    def test_task_text_that_reads_as_a_harness_command_is_refused(self):
        result = self.run_helper(self.request(payload="  /logout"))
        self.assert_not_sent(result, "refused")
        self.assertEqual(result["reason"], "task_reads_as_command")

    def test_invalid_selection_fields_and_modes_are_refused_before_any_harness_call(self):
        for changes in ({"permission_mode": "default"}, {"effort": "x high"},
                        {"wait_seconds": 0}, {"workspace": "relative/path"},
                        {"sender": {"thread_id": "caller"}}, {"surprise": True}):
            with self.subTest(changes=changes):
                result = self.run_helper(self.request(**changes))
                self.assertEqual(result["outcome"], "refused")
                self.assertEqual(result["reason"], "invalid_request")
        self.assertEqual(self.calls(), [])

    def test_a_claimed_attempt_is_not_claimed_again_under_a_new_operation(self):
        request = self.request()
        self.run_helper(request)
        result = self.run_helper(self.request(operation_id="retry"))
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(result["reason"], "attempt_not_claimed")
        self.assertEqual(result["task_sent"], "no")
        self.assertEqual(len(self.turns()), 1)


class Interruption(Caller):
    def wait_for_turn(self):
        deadline = time.monotonic() + 20
        while not Path(str(self.calls_path) + ".pid").exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        return int(Path(str(self.calls_path) + ".pid").read_text())

    def start_helper(self, request):
        path = self.base / "request.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        return subprocess.Popen(
            [sys.executable, "-B", str(HELPER), "--root", str(self.root), "run",
             "--input", str(path)], env=self.env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)

    def assert_gone(self, pid):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        os.kill(pid, signal.SIGKILL)
        self.fail("the worker outlived the helper")

    def test_interrupted_helper_stops_the_worker_and_records_lost(self):
        self.script(turn={"sleep": 30, "honor_print_timeout": False})
        request = self.request()
        helper = self.start_helper(request)
        worker = self.wait_for_turn()
        helper.send_signal(signal.SIGTERM)
        stdout, stderr = helper.communicate(timeout=30)
        self.assertEqual(helper.returncode, 0, stderr)
        result = json.loads(stdout)
        self.assert_uncertain(result, "lost")
        self.assertEqual(result["reason"], "helper_interrupted")
        self.assert_gone(worker)
        self.assertEqual(self.show(request["operation_id"])["reason"], "helper_interrupted")

    def test_records_that_stop_after_the_worker_started_read_as_lost(self):
        self.script(turn={"sleep": 30, "honor_print_timeout": False})
        request = self.request()
        helper = self.start_helper(request)
        worker = self.wait_for_turn()
        helper.kill()
        helper.communicate(timeout=10)
        try:
            result = self.show(request["operation_id"])
            self.assert_uncertain(result, "lost")
            self.assertEqual(result["reason"], "no_terminal_record")
            self.assertEqual(len(self.turns()), 1)
            again = self.run_helper(request)
            self.assertEqual(again["reason"], "no_terminal_record")
            self.assertEqual(len(self.turns()), 1)
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.kill(worker, signal.SIGKILL)

    def test_worker_that_outlives_the_wait_is_stopped(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        helper = importlib.import_module("antigravity_gemini_worker")
        for ignore_term, stopped_by in ((False, "terminate"), (True, "kill")):
            with self.subTest(ignore_term=ignore_term):
                for marker in (Path(str(self.calls_path) + ".pid"),):
                    marker.unlink(missing_ok=True)
                self.script(turn={"sleep": 30, "honor_print_timeout": False,
                                  "ignore_term": ignore_term})
                path = self.base / f"stop-{stopped_by}.json"
                path.write_text(json.dumps(self.request(
                    operation_id="stop-" + stopped_by, message_id="stop-" + stopped_by,
                    attempt_id="stop-" + stopped_by, wait_seconds=1)), encoding="utf-8")
                output = io.StringIO()
                with mock.patch.dict(os.environ, self.env, clear=True), \
                        mock.patch.object(helper, "SHUTDOWN_GRACE_SECONDS", 1), \
                        mock.patch.object(helper, "TERMINATE_GRACE_SECONDS", 1), \
                        contextlib.redirect_stdout(output):
                    code = helper.main(["--root", str(self.root), "run", "--input", str(path)])
                self.assertEqual(code, 0)
                result = json.loads(output.getvalue())
                self.assert_uncertain(result, "wait_expired")
                self.assertEqual(result["reason"], "worker_stopped_at_deadline")
                self.assertEqual(result["worker_process"]["stopped_by"], stopped_by)
                self.assert_gone(int(Path(str(self.calls_path) + ".pid").read_text()))


class ProcedureBinding(unittest.TestCase):
    def test_the_outcome_table_is_the_helper_vocabulary(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        helper = importlib.import_module("antigravity_gemini_worker")
        self.assertEqual(reference_outcomes(), list(helper.OUTCOMES))

    def test_the_request_example_names_the_verified_selection(self):
        request = reference_request()
        self.assertEqual((request["model"], request["effort"]), ("gemini-4-neon", "xhigh"))
        self.assertIn("verified for Claude Code callers only",
                      REFERENCE.read_text(encoding="utf-8"))
        self.assertIn("awaits ChatGPT access", REFERENCE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
