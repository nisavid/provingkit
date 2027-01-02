"""Consumer catalog refusal through a real CLI and disposable MCP child."""
from contextlib import contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

SCRIPTS = (
    Path(__file__).resolve().parents[3]
    / "plugins" / "surreal-intercom" / "skills" / "communicating-with-agents"
    / "scripts"
)


def retained_destination_catalog():
    """Retained structural profile; annotations are synthetic, never instructions."""
    return {"tools": [{"name": "SendMessage", "inputSchema": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "to": {
                "type": "string", "description": "Synthetic destination.",
                "allOf": [{"pattern": r"^[^\n\r]*$"}, {"pattern": r"^[\s\S]{0,300}$"}],
            },
            "message": {"type": "string", "default": ""},
            "summary": {"type": "string", "maxLength": 200},
            "notify_when_idle": {"type": "boolean"},
        },
        "required": ["to", "message"], "additionalProperties": False,
    }}]}


class ClaudeMcpSenderTests(unittest.TestCase):
    @contextmanager
    def consumer(
        self, mode="lost_reply", catalog=None, *, message_id="failure-1",
        original=None, actor=None,
        attempt_id="attempt-failure", evidence_ref="synthetic://evidence/failure",
        target="uds:/synthetic/selected-peer.sock",
    ):
        """Run only the public commands, with an invented store and stdio peer."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = root / "mailbox.sqlite3"
            trace = root / "child.jsonl"
            child = root / "peer_child.py"
            mailbox = SCRIPTS / "native_codex_mailbox.py"
            if original is None:
                original = {
                    "message_id": message_id, "correlation_id": "conversation-77",
                    "sender": {"thread_id": "original", "host_id": "origin-host"},
                    "recipient": {"thread_id": "recipient", "host_id": "peer-host"},
                    "owner": {"thread_id": "owner", "host_id": "local"},
                    "payload": "Intake only.\r\nKeep e\u0301 and café.\n",
                    "authority_ref": "synthetic://grant/intake",
                    "holds": ["No operational transfer.", "Publication remains held."],
                }
            source = root / "message.json"
            source.write_bytes(json.dumps(original).encode("utf-8"))

            def bookkeeping(*arguments, success=True):
                completed = subprocess.run(
                    [sys.executable, str(mailbox), "--store", str(store), *arguments],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(completed.returncode, 0 if success else 2, completed.stderr)
                return json.loads(completed.stdout if success else completed.stderr)

            bookkeeping("init")
            bookkeeping("plan", "--input", str(source))
            if catalog is None:
                catalog = {"tools": [{
                    "name": "SendMessage", "inputSchema": {
                        "type": "object", "properties": {
                            "to": {"type": "string"}, "message": {"type": "string"},
                        },
                        "required": ["to", "message"], "additionalProperties": False,
                    },
                }]}
            catalog_file = root / "catalog.json"
            catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
            child.write_text(textwrap.dedent("""\
                import json
                import os
                import subprocess
                import sys
                import time

                def retained():
                    shown = subprocess.run(
                        [sys.executable, sys.argv[4], "--store", sys.argv[5],
                         "show", sys.argv[6]],
                        capture_output=True, text=True, check=True, timeout=5,
                    )
                    return json.loads(shown.stdout)

                with open(sys.argv[1], "a", encoding="utf-8") as trace:
                    trace.write(json.dumps({
                        "started_pid": os.getpid(), "before_start": retained(),
                    }) + "\\n")
                    trace.flush()
                    for line in sys.stdin:
                        request = json.loads(line)
                        trace.write(json.dumps(request) + "\\n")
                        trace.flush()
                        method = request.get("method")
                        if method == "initialize":
                            response = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}
                        elif method == "notifications/initialized":
                            continue
                        elif method == "tools/list":
                            with open(sys.argv[2], encoding="utf-8") as source:
                                response = json.load(source)
                        elif method == "tools/call":
                            trace.write(json.dumps({"before_call": retained()}) + "\\n")
                            trace.flush()
                            if sys.argv[3] == "raw_rpc_reply":
                                reply_path = os.path.join(os.path.dirname(sys.argv[1]), "rpc-reply.json")
                                with open(reply_path, encoding="utf-8") as reply:
                                    try:
                                        print(reply.read(), flush=True)
                                    except BrokenPipeError:
                                        os._exit(23)
                                continue
                            if sys.argv[3] == "lost_reply":
                                os.close(sys.stdout.fileno())
                                continue
                            if sys.argv[3] == "stdout_overflow":
                                try:
                                    os.write(sys.stdout.fileno(), b"X" * 16385)
                                except BrokenPipeError:
                                    # The sender may close this pipe at its limit.
                                    pass
                                continue
                            if sys.argv[3] == "stderr_overflow":
                                remaining = memoryview(b"E" * (2 * 1048576))
                                while remaining:
                                    try:
                                        written = os.write(sys.stderr.fileno(), remaining)
                                    except BrokenPipeError:
                                        break
                                    remaining = remaining[written:]
                                continue
                            if sys.argv[3] == "call_deadline":
                                # Startup and catalog negotiation finish normally;
                                # only this owned child's call reply is delayed.
                                time.sleep(30)
                                continue
                            if sys.argv[3] == "envelope_submission":
                                response = {
                                    "content": [{"type": "text", "text": "Unvalidated tool text."}],
                                    "isError": False,
                                }
                            elif sys.argv[3] in ("tool_error", "tool_success"):
                                response = {
                                    "content": [{"type": "text", "text": "Private unvalidated tool text."}],
                                    "isError": sys.argv[3] == "tool_error",
                                }
                            elif sys.argv[3] in ("refusal_without_flag", "refusal_with_false_flag"):
                                response = {"content": [{"type": "text", "text": "Not sent: peer left."}]}
                                if sys.argv[3] == "refusal_with_false_flag":
                                    response["isError"] = False
                            elif sys.argv[3] in ("empty_without_flag", "empty_with_false_flag"):
                                response = {"content": []}
                                if sys.argv[3] == "empty_with_false_flag":
                                    response["isError"] = False
                            else:
                                raise SystemExit(90)
                        else:
                            raise SystemExit(91)
                        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": response}), flush=True)
                    trace.write(json.dumps({"stdin_eof": True}) + "\\n")
                raise SystemExit(23)
                """), encoding="utf-8")
            request = {
                "message_id": original["message_id"], "attempt_id": attempt_id,
                "actor": actor if actor is not None else {
                    "thread_id": "replacement", "host_id": "forward-host",
                },
                "recipient": original["recipient"],
                "target": target,
                "command": [
                    sys.executable, str(child), str(trace), str(catalog_file), mode,
                    str(mailbox), str(store), original["message_id"],
                ],
                "evidence_ref": evidence_ref,
                "limits": {"operation_seconds": 8, "stdout_bytes": 16384, "stderr_bytes": 4096},
            }
            request_file = root / "request.json"

            def send(raw=None):
                request_file.write_bytes(json.dumps(request).encode("utf-8") if raw is None else raw)
                completed = subprocess.run(
                    [sys.executable, "-B", str(SCRIPTS / "claude_mcp_sender.py"),
                     "--store", str(store), "--request", str(request_file)],
                    capture_output=True, text=True, timeout=12,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(completed.stderr, "")
                self.assertLessEqual(len(completed.stdout.encode("utf-8")), 2048)
                self.assertNotIn("Unvalidated tool text.", completed.stdout)
                return json.loads(completed.stdout)

            yield original, request, send, bookkeeping, trace, source

    def assert_no_receipt(self, retained, original):
        self.assertEqual({key: retained[key] for key in original}, original)
        for attempt in retained["attempts"]:
            for stage in ("received", "handled", "completed"):
                self.assertFalse(attempt[stage])

    def assert_no_replay(self, request, send, bookkeeping, trace, retained):
        trace_bytes = trace.read_bytes()
        for attempt_id in ("attempt-failure", "fresh-unreconciled-attempt"):
            request["attempt_id"] = attempt_id
            repeated = send()
            self.assertFalse(repeated["claimed"])
            self.assertEqual(repeated["reason"], "claim_not_acquired")
            self.assertEqual(repeated["owned_child"], {
                "started": False, "reaped": False, "exit_code": None,
            })
            self.assertEqual(trace.read_bytes(), trace_bytes)
            self.assertEqual(bookkeeping("show", "failure-1"), retained)

    def test_lost_reply_preserves_possible_submission_and_prevents_unreconciled_replay(self):
        for catalog in (None, retained_destination_catalog()):
            with self.subTest(catalog=catalog):
                with self.consumer(catalog=catalog) as (original, request, send, bookkeeping, trace, source):
                    result = send()
                    self.assertEqual(result["stage"], "call")
                    self.assertEqual(result["reason"], "stdout_eof")
                    self.assertEqual(result["peer_input"], "possible_submission")
                    self.assertTrue(result["claimed"])
                    self.assertEqual(result["owned_child"], {"started": True, "reaped": True, "exit_code": 23})
                    records = [json.loads(line) for line in trace.read_bytes().splitlines()]
                    self.assertGreater(records[0]["started_pid"], 0)
                    self.assertEqual([r["method"] for r in records if "method" in r], [
                        "initialize", "notifications/initialized", "tools/list", "tools/call",
                    ])
                    self.assertEqual(records[-1], {"stdin_eof": True})
                    retained = bookkeeping("show", "failure-1")
                    self.assert_no_receipt(retained, original)
                    self.assertEqual(retained["state"], "unknown")
                    self.assertEqual(len(retained["attempts"]), 1)
                    attempt = retained["attempts"][0]
                    self.assertEqual(attempt["actor"], request["actor"])
                    self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown", "unknown"])
                    self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                        "phase": "possible_submission", "path": "route", "to": "uds:/synthetic/selected-peer.sock",
                    })
                    self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_recipient_mismatch_preserves_plan_without_claim_or_child(self):
        with self.consumer() as (original, request, send, bookkeeping, trace, source):
            planned = bookkeeping("show", "failure-1")
            request["recipient"] = {"thread_id": "different-recipient", "host_id": "peer-host"}
            result = send()
            self.assertEqual(result["stage"], "claim")
            self.assertEqual(result["reason"], "recipient_mismatch")
            self.assertFalse(result["claimed"])
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertEqual(result["owned_child"], {
                "started": False, "reaped": False, "exit_code": None,
            })
            self.assertFalse(trace.exists())
            retained = bookkeeping("show", "failure-1")
            self.assertEqual(retained, planned)
            self.assertEqual(retained["state"], "planned")
            self.assertEqual(retained["attempts"], [])
            self.assert_no_receipt(retained, original)

    def test_unsupported_required_arguments_refuse_without_tool_call(self):
        schemas = (
            {"type": "object", "properties": {
                "to": {"type": "string"}, "message": {"type": "string"},
                "priority": {"type": "string"},
            }, "required": ["to", "message", "priority"], "additionalProperties": False},
            {"type": "object", "properties": {
                "to": {"type": "integer"}, "message": {"type": "string"},
            }, "required": ["to", "message"], "additionalProperties": False},
        )
        for schema in schemas:
            with self.subTest(schema=schema):
                catalog = {"tools": [{"name": "SendMessage", "inputSchema": schema}]}
                with self.consumer(catalog=catalog) as (original, request, send, bookkeeping, trace, source):
                    result = send()
                    self.assertEqual(result["stage"], "catalog")
                    self.assertEqual(result["reason"], "unsupported_sendmessage_schema")
                    self.assertEqual(result["peer_input"], "not_attempted")
                    self.assertTrue(result["claimed"])
                    self.assertEqual(result["owned_child"], {
                        "started": True, "reaped": True, "exit_code": 23,
                    })
                    records = [json.loads(line) for line in trace.read_bytes().splitlines()]
                    self.assertGreater(records[0]["started_pid"], 0)
                    self.assertEqual([r["method"] for r in records if "method" in r], [
                        "initialize", "notifications/initialized", "tools/list",
                    ])
                    self.assertEqual(records[-1], {"stdin_eof": True})
                    retained = bookkeeping("show", "failure-1")
                    self.assert_no_receipt(retained, original)
                    self.assertEqual(retained["state"], "refused")
                    self.assertEqual(len(retained["attempts"]), 1)
                    self.assertEqual([o["kind"] for o in retained["attempts"][0]["observations"]], [
                        "unknown", "refused", "not_delivered",
                    ])

    def test_malformed_input_refuses_without_claim_child_or_replay(self):
        cases = (
            ("huge_operation_seconds", "invalid_limits"),
            ("deeply_nested_json", "local_or_protocol_failure"),
        )
        for case, reason in cases:
            for prior_state in ("planned", "unknown"):
                with self.subTest(input=case, prior_state=prior_state):
                    with self.consumer() as (
                        original, request, send, bookkeeping, trace, source,
                    ):
                        if prior_state == "unknown":
                            initial = send()
                            self.assertTrue(initial["claimed"])
                            self.assertEqual(initial["reason"], "stdout_eof")
                            self.assertEqual(initial["peer_input"], "possible_submission")
                            self.assertEqual(initial["owned_child"], {
                                "started": True, "reaped": True, "exit_code": 23,
                            })
                        retained = bookkeeping("show", "failure-1")
                        self.assertEqual(retained["state"], prior_state)
                        self.assertEqual(len(retained["attempts"]), int(prior_state == "unknown"))
                        trace_before = trace.read_bytes() if trace.exists() else None
                        for attempt_id in ("attempt-failure", "fresh-unreconciled-attempt"):
                            malformed = {**request, "attempt_id": attempt_id}
                            if case == "huge_operation_seconds":
                                malformed["limits"] = {
                                    **request["limits"], "operation_seconds": 10 ** 399,
                                }
                                raw = json.dumps(malformed).encode("utf-8")
                            else:
                                # Keep the request within the byte ceiling while
                                # exceeding the decoder's ordinary nesting depth.
                                malformed["evidence_ref"] = "nested-input-placeholder"
                                raw = json.dumps(malformed).encode("utf-8").replace(
                                    b'"nested-input-placeholder"',
                                    b"[" * 4000 + b"0" + b"]" * 4000,
                                )
                            self.assertLessEqual(len(raw), 32768)
                            result = send(raw=raw)
                            self.assertEqual(result["stage"], "request")
                            self.assertEqual(result["reason"], reason)
                            self.assertFalse(result["claimed"])
                            self.assertEqual(result["peer_input"], "not_attempted")
                            self.assertEqual(result["owned_child"], {
                                "started": False, "reaped": False, "exit_code": None,
                            })
                            self.assertEqual(bookkeeping("show", "failure-1"), retained)
                            self.assertEqual(
                                trace.read_bytes() if trace.exists() else None, trace_before,
                            )
                            self.assert_no_receipt(retained, original)

    def test_request_at_32768_bytes_reaches_the_send_call(self):
        with self.consumer(mode="tool_success") as (
            original, request, send, bookkeeping, trace, source,
        ):
            encoded = json.dumps(request).encode("utf-8")
            self.assertLess(len(encoded), 32768)
            boundary = encoded + b" " * (32768 - len(encoded))
            self.assertEqual(len(boundary), 32768)
            result = send(raw=boundary)
            self.assertEqual(result["stage"], "call")
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["peer_input"], "possible_submission")
            self.assertTrue(result["claimed"])
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 23,
            })
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertGreater(records[0]["started_pid"], 0)
            self.assertEqual([r["method"] for r in records if "method" in r], [
                "initialize", "notifications/initialized", "tools/list", "tools/call",
            ])
            self.assertEqual(records[-1], {"stdin_eof": True})
            retained = bookkeeping("show", "failure-1")
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "unknown")
            self.assertEqual(len(retained["attempts"]), 1)
            self.assertEqual(
                [o["kind"] for o in retained["attempts"][0]["observations"]],
                ["unknown", "unknown", "unknown"],
            )
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_oversized_control_frame_records_refusal_before_possible_submission(self):
        # The minimal supported catalog has no destination-length constraint.
        # This destination alone exceeds the entire outgoing frame ceiling.
        with self.consumer(mode="tool_success", target="uds:" + "x" * 4096) as (
            original, request, send, bookkeeping, trace, source,
        ):
            result = send()
            self.assertEqual(result["stage"], "catalog")
            self.assertEqual(result["reason"], "control_frame_limit")
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertTrue(result["claimed"])
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 23,
            })
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertGreater(records[0]["started_pid"], 0)
            self.assertEqual([r["method"] for r in records if "method" in r], [
                "initialize", "notifications/initialized", "tools/list",
            ])
            self.assertEqual(records[-1], {"stdin_eof": True})
            retained = bookkeeping("show", "failure-1")
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "refused")
            self.assertEqual(len(retained["attempts"]), 1)
            attempt = retained["attempts"][0]
            self.assertEqual(attempt["actor"], request["actor"])
            self.assertEqual(attempt["submission"], "refused")
            self.assertEqual([o["kind"] for o in attempt["observations"]], [
                "unknown", "refused", "not_delivered",
            ])
            self.assertEqual(json.loads(attempt["observations"][0]["detail"]), request)
            self.assertIn("no tools/call was sent", attempt["observations"][1]["detail"])
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_oversized_payload_frame_records_refusal_without_a_call(self):
        oversized = {
            "message_id": "failure-1",
            "sender": {"thread_id": "original", "host_id": "origin-host"},
            "recipient": {"thread_id": "recipient", "host_id": "peer-host"},
            "owner": {"thread_id": "owner", "host_id": "local"},
            "payload": "x" * 4096, "authority_ref": "synthetic://grant/intake",
            "holds": [],
        }
        with self.consumer(mode="tool_success", original=oversized) as (
            original, request, send, bookkeeping, trace, source,
        ):
            result = send()
            self.assertEqual(result["reason"], "control_frame_limit")
            self.assertEqual(result["peer_input"], "not_attempted")
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertNotIn("tools/call", [r.get("method") for r in records])
            retained = bookkeeping("show", "failure-1")
            self.assertEqual(retained["state"], "refused")
            observations = retained["attempts"][0]["observations"]
            self.assertEqual([o["kind"] for o in observations], ["unknown", "refused", "not_delivered"])
            # The frame-size refusal is definite too: no call was written in this attempt.
            self.assertEqual(json.loads(observations[2]["detail"]), {
                "evidence": "sender_phase_record", "path": "route",
                "phase": "refused_before_possible_submission", "reason": "control_frame_limit"})

    def test_an_uncertain_attempt_is_not_followed_by_another_through_the_senders_record(self):
        with self.consumer() as (original, request, send, bookkeeping, trace, source):
            first = send()
            self.assertEqual(first["peer_input"], "possible_submission")
            retained = bookkeeping("show", "failure-1")
            trace_bytes = trace.read_bytes()
            later = {**request, "attempt_id": "attempt-later", "after_attempt": "attempt-failure",
                     "decision_ref": "synthetic://decision/later"}
            repeated = send(raw=json.dumps(later).encode("utf-8"))
            self.assertFalse(repeated["claimed"])
            self.assertEqual(repeated["reason"], "claim_not_acquired")
            self.assertEqual(trace.read_bytes(), trace_bytes)
            self.assertEqual(bookkeeping("show", "failure-1"), retained)

    def test_stderr_overflow_at_one_mib_preserves_failure_and_uncertainty(self):
        with self.consumer(mode="stderr_overflow") as (
            original, request, send, bookkeeping, trace, source,
        ):
            request["limits"]["stderr_bytes"] = 1048576
            result = send()
            self.assertEqual(result["stage"], "call")
            self.assertEqual(result["reason"], "stderr_limit")
            self.assertEqual(result["peer_input"], "possible_submission")
            self.assertTrue(result["claimed"])
            closure = result["owned_child"]
            self.assertTrue(closure["started"])
            self.assertTrue(closure["reaped"])
            self.assertIn(closure["exit_code"], (23, -15, -9))
            self.assertEqual(closure["closure_error"], "stderr_limit")
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertGreater(records[0]["started_pid"], 0)
            self.assertEqual([r["method"] for r in records if "method" in r], [
                "initialize", "notifications/initialized", "tools/list", "tools/call",
            ])
            retained = bookkeeping("show", "failure-1")
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "unknown")
            self.assertEqual(len(retained["attempts"]), 1)
            attempt = retained["attempts"][0]
            self.assertEqual(attempt["actor"], request["actor"])
            self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown", "unknown"])
            self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                "phase": "possible_submission", "path": "route", "to": request["target"],
            })
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_call_deadline_preserves_uncertainty_and_reaps_owned_child(self):
        with self.consumer(mode="call_deadline") as (
            original, request, send, bookkeeping, trace, source,
        ):
            # Keep the ordinary eight-second protocol budget for startup and
            # negotiation; the child delays its call reply for thirty seconds.
            result = send()
            self.assertEqual(result["stage"], "call")
            self.assertEqual(result["reason"], "deadline")
            self.assertEqual(result["peer_input"], "possible_submission")
            self.assertTrue(result["claimed"])
            # The child ignores its closed input while it sleeps, so the sender
            # stops it with SIGTERM rather than waiting or killing it.
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": -15,
                "closed_by": "terminate",
            })
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertGreater(records[0]["started_pid"], 0)
            self.assertEqual([r["method"] for r in records if "method" in r], [
                "initialize", "notifications/initialized", "tools/list", "tools/call",
            ])
            before_call = next(r["before_call"] for r in records if "before_call" in r)
            self.assertEqual(before_call["state"], "unknown")
            self.assertEqual(json.loads(before_call["attempts"][0]["observations"][-1]["detail"]), {
                "phase": "possible_submission", "path": "route", "to": request["target"],
            })
            self.assertFalse(any("stdin_eof" in r for r in records))
            retained = bookkeeping("show", "failure-1")
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "unknown")
            self.assertEqual(len(retained["attempts"]), 1)
            attempt = retained["attempts"][0]
            self.assertEqual(attempt["actor"], request["actor"])
            self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown", "unknown"])
            self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                "phase": "possible_submission", "path": "route", "to": request["target"],
            })
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_request_over_32768_bytes_is_rejected_without_claim_or_child(self):
        with self.consumer() as (original, request, send, bookkeeping, trace, source):
            planned = bookkeeping("show", "failure-1")
            encoded = json.dumps(request).encode("utf-8")
            oversized = encoded + b" " * (32769 - len(encoded))
            self.assertEqual(len(oversized), 32769)
            result = send(raw=oversized)
            self.assertEqual(result["stage"], "request")
            self.assertEqual(result["reason"], "request_limit")
            self.assertFalse(result["claimed"])
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertEqual(result["owned_child"], {
                "started": False, "reaped": False, "exit_code": None,
            })
            self.assertFalse(trace.exists())
            retained = bookkeeping("show", "failure-1")
            self.assertEqual(retained, planned)
            self.assertEqual(retained["attempts"], [])
            self.assert_no_receipt(retained, original)

    def test_non_error_and_tool_error_replies_both_stay_unknown(self):
        for mode, reason, state, peer_input in (
            ("tool_success", "unverified_tool_result", "unknown", "possible_submission"),
            ("tool_error", "tool_error", "unknown", "possible_submission"),
        ):
            with self.subTest(mode=mode):
                with self.consumer(mode=mode) as (original, request, send, bookkeeping, trace, source):
                    result = send()
                    self.assertEqual(result["stage"], "call")
                    self.assertEqual(result["reason"], reason)
                    self.assertEqual(result["peer_input"], peer_input)
                    self.assertNotIn("Private unvalidated tool text.", json.dumps(result))
                    self.assertTrue(result["claimed"])
                    self.assertEqual(result["owned_child"], {
                        "started": True, "reaped": True, "exit_code": 23,
                    })
                    records = [json.loads(line) for line in trace.read_bytes().splitlines()]
                    self.assertGreater(records[0]["started_pid"], 0)
                    self.assertEqual([r["method"] for r in records if "method" in r], [
                        "initialize", "notifications/initialized", "tools/list", "tools/call",
                    ])
                    self.assertEqual(records[-1], {"stdin_eof": True})
                    retained = bookkeeping("show", "failure-1")
                    self.assert_no_receipt(retained, original)
                    self.assertEqual(retained["state"], state)
                    self.assertEqual(len(retained["attempts"]), 1)
                    attempt = retained["attempts"][0]
                    self.assertEqual(attempt["actor"], request["actor"])
                    self.assertEqual(attempt["submission"], state)
                    self.assertEqual([o["kind"] for o in attempt["observations"]], [
                        "unknown", "unknown", state,
                    ])
                    self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                        "target": "uds:/synthetic/selected-peer.sock",
                        "tool_result": {
                            "content": [{"type": "text", "text": "Private unvalidated tool text."}],
                            "isError": mode == "tool_error",
                        },
                    })
                    self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_explicit_not_sent_reply_stays_unknown_with_an_absent_or_false_error_flag(self):
        for flag, mode in (({}, "refusal_without_flag"), ({"isError": False}, "refusal_with_false_flag")):
            with self.subTest(mode=mode), self.consumer(mode=mode) as (
                    original, request, send, bookkeeping, trace, _):
                result = send()
                self.assertEqual(result["stage"], "call")
                self.assertEqual(result["reason"], "tool_error")
                self.assertEqual(result["peer_input"], "possible_submission")
                self.assertTrue(result["claimed"])
                self.assertNotIn("Not sent: peer left.", json.dumps(result))
                retained = bookkeeping("show", original["message_id"])
                self.assert_no_receipt(retained, original)
                self.assertEqual(retained["state"], "unknown")
                attempt, = retained["attempts"]
                self.assertEqual(attempt["submission"], "unknown")
                self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown"] * 3)
                self.assertEqual(attempt["observations"][-1]["evidence_ref"], request["evidence_ref"])
                self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                    "target": request["target"],
                    "tool_result": {"content": [{"type": "text", "text": "Not sent: peer left."}],
                                    **flag},
                })
                self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_matching_jsonrpc_error_is_retained_without_allowing_replay(self):
        with self.consumer(mode="raw_rpc_reply") as (original, request, send, bookkeeping, trace, _):
            response = {"jsonrpc": "2.0", "id": 3, "error": {
                "code": -32000, "message": "Private RPC failure.", "data": {"detail": ["test", 1]},
            }}
            (trace.parent / "rpc-reply.json").write_text(json.dumps(response), encoding="utf-8")
            result = send()
            self.assertEqual(result["stage"], "call")
            self.assertEqual(result["reason"], "jsonrpc_error")
            self.assertEqual(result["peer_input"], "possible_submission")
            self.assertTrue(result["claimed"])
            self.assertEqual(result["owned_child"]["exit_code"], 23)
            self.assertNotIn("Private RPC failure.", json.dumps(result))
            retained = bookkeeping("show", original["message_id"])
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "unknown")
            attempt, = retained["attempts"]
            self.assertEqual(attempt["submission"], "unknown")
            self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown"] * 3)
            observation = attempt["observations"][-1]
            self.assertEqual(observation["evidence_ref"], request["evidence_ref"])
            self.assertEqual(json.loads(observation["detail"]), {
                "target": request["target"], "rpc_error": response,
            })
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_unmatched_malformed_or_oversized_jsonrpc_errors_are_unassociated(self):
        error = {"code": -32000, "message": "Synthetic failure."}
        matching = {"jsonrpc": "2.0", "id": 3, "error": error}
        for case, response, reason in (
            ("wrong ID", json.dumps({**matching, "id": 4}), "invalid_jsonrpc"),
            ("incomplete JSON", json.dumps(matching)[:-1], "invalid_jsonrpc"),
            ("result and error", json.dumps({**matching, "result": {}}), "invalid_jsonrpc"),
            ("invalid code", json.dumps({**matching, "error": {**error, "code": True}}), "invalid_jsonrpc"),
            ("missing message", json.dumps({**matching, "error": {"code": 1}}), "invalid_jsonrpc"),
            ("duplicate ID", json.dumps(matching).replace('"id": 3', '"id": 4, "id": 3'), "invalid_jsonrpc"),
            ("nonfinite data", json.dumps({**matching, "error": {**error, "data": float("nan")}}),
             "invalid_jsonrpc"),
            ("over stdout limit", json.dumps({**matching, "error": {**error, "data": "x" * 16384}}),
             "stdout_limit"),
        ):
            with self.subTest(case=case), self.consumer(mode="raw_rpc_reply") as (
                    original, request, send, bookkeeping, trace, _):
                (trace.parent / "rpc-reply.json").write_text(response, encoding="utf-8")
                result = send()
                self.assertEqual(result["stage"], "call")
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["peer_input"], "possible_submission")
                retained = bookkeeping("show", original["message_id"])
                self.assertEqual(retained["state"], "unknown")
                attempt, = retained["attempts"]
                self.assertEqual(attempt["submission"], "unknown")
                self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown"] * 2)
                self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_empty_content_stays_unknown_with_an_absent_or_false_error_flag(self):
        for mode, flag in (("empty_without_flag", {}), ("empty_with_false_flag", {"isError": False})):
            with self.subTest(mode=mode), self.consumer(mode=mode) as (
                    original, request, send, bookkeeping, trace, _):
                result = send()
                self.assertEqual(result["stage"], "call")
                self.assertEqual(result["reason"], "unsupported_tool_result")
                self.assertEqual(result["peer_input"], "possible_submission")
                retained = bookkeeping("show", original["message_id"])
                self.assertEqual(retained["state"], "unknown")
                attempt, = retained["attempts"]
                self.assertEqual(attempt["submission"], "unknown")
                self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown"] * 3)
                self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                    "target": request["target"], "tool_result": {"content": [], **flag},
                })
                self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_stdout_overflow_after_call_preserves_first_failure_and_uncertainty(self):
        with self.consumer(mode="stdout_overflow") as (original, request, send, bookkeeping, trace, source):
            result = send()
            self.assertEqual(result["stage"], "call")
            self.assertEqual(result["reason"], "stdout_limit")
            self.assertEqual(result["peer_input"], "possible_submission")
            self.assertTrue(result["claimed"])
            closure = result["owned_child"]
            self.assertTrue(closure["started"])
            self.assertTrue(closure["reaped"])
            self.assertIn(closure["exit_code"], (23, -15, -9))
            self.assertEqual(closure["closure_error"], "stdout_limit")
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertGreater(records[0]["started_pid"], 0)
            self.assertEqual([r["method"] for r in records if "method" in r], [
                "initialize", "notifications/initialized", "tools/list", "tools/call",
            ])
            if closure["exit_code"] == 23:
                self.assertEqual(records[-1], {"stdin_eof": True})
            retained = bookkeeping("show", "failure-1")
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "unknown")
            self.assertEqual(len(retained["attempts"]), 1)
            attempt = retained["attempts"][0]
            self.assertEqual(attempt["actor"], request["actor"])
            self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown", "unknown"])
            self.assertEqual(json.loads(attempt["observations"][-1]["detail"]), {
                "phase": "possible_submission", "path": "route", "to": "uds:/synthetic/selected-peer.sock",
            })
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_missing_sendmessage_refuses_before_peer_input_and_reaps_owned_child(self):
        original = {
            "message_id": "catalog-1",
            "sender": {"thread_id": "original", "host_id": "local"},
            "recipient": {"thread_id": "recipient", "host_id": "local"},
            "owner": {"thread_id": "owner", "host_id": "local"},
            "payload": "Intake only.\r\nKeep é and café.\n",
            "authority_ref": "synthetic://grant/intake",
            "holds": ["Publication remains held."],
        }
        actor = {"thread_id": "replacement", "host_id": "local"}
        with self.consumer(
            mode="catalog_only", catalog={"tools": []}, original=original, actor=actor,
            attempt_id="attempt-catalog", evidence_ref="synthetic://evidence/catalog",
            target="uds:/synthetic/nomination-only.sock",
        ) as (original, request, send, bookkeeping, trace, source):
            result = send()
            self.assertEqual(result["stage"], "catalog")
            self.assertEqual(result["reason"], "missing_sendmessage")
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertTrue(result["claimed"])
            self.assertEqual(result["attempt_id"], "attempt-catalog")
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 23,
            })
            records = [json.loads(line) for line in trace.read_text().splitlines()]
            before = records[0]["before_start"]
            self.assertEqual(before["state"], "unknown")
            self.assertEqual(before["attempts"][0]["actor"], actor)
            self.assertEqual(before["attempts"][0]["observations"][-1]["kind"], "unknown")
            self.assertEqual(
                [record["method"] for record in records[1:-1]],
                ["initialize", "notifications/initialized", "tools/list"],
            )
            self.assertEqual(records[-1], {"stdin_eof": True})
            retained = bookkeeping("show", "catalog-1")
            self.assertEqual({key: retained[key] for key in original}, original)
            self.assertEqual(retained["state"], "refused")
            attempt = retained["attempts"][0]
            self.assertEqual(attempt["attempt_id"], "attempt-catalog")
            self.assertEqual(attempt["actor"], actor)
            self.assertEqual([item["kind"] for item in attempt["observations"]], [
                "unknown", "refused", "not_delivered"])
            self.assertEqual(attempt["observations"][-1]["evidence_ref"], request["evidence_ref"])
            self.assertFalse(attempt["received"])
            self.assertFalse(attempt["handled"])
            self.assertFalse(attempt["completed"])

    def test_peer_envelope_preserves_content_and_the_reply_stays_unknown(self):
        catalogs = (
            ("minimal", {"tools": [{
                "name": "SendMessage",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "to": {"type": "string"},
                        "message": {"type": "string"},
                    },
                    "required": ["to", "message"],
                    "additionalProperties": False,
                },
            }]}),
            ("annotated_with_optional_priority", {"tools": [{
                "name": "SendMessage",
                "inputSchema": {
                    "type": "object",
                    "title": "Send a peer message",
                    "description": "Submit the supplied destination and message.",
                    "properties": {
                        "to": {
                            "type": "string", "title": "Destination",
                            "description": "The explicitly selected peer.",
                            "default": "uds:/annotation-only/default.sock",
                        },
                        "message": {
                            "type": "string", "title": "Message",
                            "description": "The supplied peer envelope.",
                            "default": "Annotation only; never send this text.",
                        },
                        "priority": {"type": "string", "enum": ["normal", "urgent"]},
                    },
                    "required": ["to", "message"],
                    "additionalProperties": False,
                },
            }]}),
        )
        for name, catalog in catalogs:
            with self.subTest(catalog=name):
                self._assert_peer_envelope_submission(catalog)

    def assert_catalog_refusal(self, catalog, target, reason, diagnosis=None):
        with self.consumer(mode="tool_success", catalog=catalog) as (
            original, request, send, bookkeeping, trace, source,
        ):
            request["target"] = target
            result = send()
            self.assertEqual(result["stage"], "catalog")
            self.assertEqual(result["reason"], reason)
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertTrue(result["claimed"])
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 23,
            })
            records = [json.loads(line) for line in trace.read_bytes().splitlines()]
            self.assertGreater(records[0]["started_pid"], 0)
            self.assertEqual([r["method"] for r in records if "method" in r], [
                "initialize", "notifications/initialized", "tools/list",
            ])
            self.assertEqual(records[-1], {"stdin_eof": True})
            retained = bookkeeping("show", "failure-1")
            self.assert_no_receipt(retained, original)
            self.assertEqual(retained["state"], "refused")
            self.assertEqual(len(retained["attempts"]), 1)
            observations = retained["attempts"][0]["observations"]
            self.assertEqual([o["kind"] for o in observations], ["unknown", "refused", "not_delivered"])
            self.assertEqual(json.loads(observations[0]["detail"])["target"], target)
            if diagnosis is not None:
                self.assertIn(diagnosis, observations[1]["detail"])
            self.assert_no_replay(request, send, bookkeeping, trace, retained)

    def test_destination_cr_or_lf_refuses_before_possible_submission(self):
        for target in ("uds:/synthetic/peer\r.sock", "uds:/synthetic/peer\n.sock"):
            with self.subTest(target=target):
                self.assert_catalog_refusal(
                    retained_destination_catalog(), target,
                    "destination_constraint_violation", "CR/LF",
                )

    def test_destination_above_300_code_units_refuses_before_possible_submission(self):
        self.assert_catalog_refusal(
            retained_destination_catalog(), "uds:" + "a" * 297,
            "destination_constraint_violation", "300 UTF-16 code units",
        )

    def test_astral_destination_above_300_code_units_refuses(self):
        self.assert_catalog_refusal(
            retained_destination_catalog(), "uds:" + "a" * 295 + "\U0001f600",
            "destination_constraint_violation", "300 UTF-16 code units",
        )

    def test_destination_at_300_code_units_preserves_the_supplied_target(self):
        for target in (
            "uds:" + "a" * 296,
            "uds:" + "é" * 296,
            "uds:" + "e\u0301" * 148,
            "uds:" + "\U0001f600" * 148,
        ):
            with self.subTest(target=target):
                self._assert_peer_envelope_submission(retained_destination_catalog(), target)

    def test_unknown_dialects_and_constraints_keep_unsupported_schema_refusal(self):
        mutations = (
            ("unknown_dialect", lambda schema: schema.update({"$schema": "https://example.invalid/schema"})),
            ("malformed_dialect", lambda schema: schema.update({"$schema": None})),
            ("root_constraint", lambda schema: schema.update({"maxProperties": 2})),
            ("direct_pattern", lambda schema: schema["properties"]["to"].update({"pattern": "^uds:"})),
            ("changed_pattern", lambda schema: schema["properties"]["to"].update({
                "allOf": [{"pattern": r"^[^\n\r]*$"}, {"pattern": r"^[\s\S]{0,301}$"}],
            })),
            ("extra_constraint", lambda schema: schema["properties"]["to"]["allOf"][0].update({"maxLength": 300})),
            ("partial_constraints", lambda schema: schema["properties"]["to"]["allOf"].pop()),
            ("malformed_constraints", lambda schema: schema["properties"]["to"].update({"allOf": {}})),
            ("message_constraint", lambda schema: schema["properties"]["message"].update({"maxLength": 100})),
            ("message_allof", lambda schema: schema["properties"]["message"].update({"allOf": []})),
        )
        for name, mutate in mutations:
            with self.subTest(profile=name):
                catalog = retained_destination_catalog()
                mutate(catalog["tools"][0]["inputSchema"])
                self.assert_catalog_refusal(
                    catalog, "uds:/synthetic/peer.sock", "unsupported_sendmessage_schema",
                )

    def test_legacy_profile_keeps_unconstrained_destination_behavior(self):
        catalog = retained_destination_catalog()
        schema = catalog["tools"][0]["inputSchema"]
        del schema["$schema"]
        del schema["properties"]["to"]["allOf"]
        schema["properties"]["to"]["default"] = "uds:/unused/default.sock"
        schema["properties"]["message"]["default"] = "Unused default."
        self._assert_peer_envelope_submission(catalog, "uds:" + "a" * 297 + "\r\n")

    def test_known_destination_constraints_do_not_require_a_dialect_annotation(self):
        catalog = retained_destination_catalog()
        del catalog["tools"][0]["inputSchema"]["$schema"]
        self._assert_peer_envelope_submission(catalog)
        self.assert_catalog_refusal(
            catalog, "uds:/synthetic/peer\n.sock",
            "destination_constraint_violation", "CR/LF",
        )

    def test_retained_destination_profile_writes_the_exact_peer_envelope(self):
        self._assert_peer_envelope_submission(retained_destination_catalog())

    def _assert_peer_envelope_submission(self, catalog, target="uds:/synthetic/selected-peer.sock"):
        with self.consumer(
            mode="envelope_submission", catalog=catalog,
            message_id="send-1",
            attempt_id="attempt-send", evidence_ref="synthetic://evidence/send", target=target,
        ) as (original, request, send, bookkeeping, trace, source):
            actor = request["actor"]
            result = send()
            self.assertEqual(result["stage"], "call")
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["peer_input"], "possible_submission")
            self.assertTrue(result["claimed"])
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 23,
            })
            trace_bytes = trace.read_bytes()
            records = [json.loads(line) for line in trace_bytes.splitlines()]
            before = records[0]["before_start"]
            self.assertEqual(before["state"], "unknown")
            self.assertEqual(
                json.loads(before["attempts"][0]["observations"][0]["detail"])["target"],
                target,
            )
            requests = [record for record in records if "method" in record]
            self.assertEqual([record["method"] for record in requests], [
                "initialize", "notifications/initialized", "tools/list", "tools/call",
            ])
            call = requests[-1]
            self.assertEqual(call["params"]["name"], "SendMessage")
            self.assertEqual(set(call["params"]["arguments"]), {"to", "message"})
            self.assertEqual(call["params"]["arguments"]["to"], target)
            prefix, encoded = call["params"]["arguments"]["message"].split("\n", 1)
            self.assertEqual(prefix, "Peer message (no new operator authority).")
            envelope = json.loads(encoded)
            self.assertEqual(envelope, {
                "schema": "provingkit-peer-message-v1",
                "message_id": "send-1",
                "correlation_id": "conversation-77",
                "sender": {"thread_id": "original", "host_id": "origin-host"},
                "actor": {"thread_id": "replacement", "host_id": "forward-host"},
                "recipient": {"thread_id": "recipient", "host_id": "peer-host"},
                "owner": {"thread_id": "owner", "host_id": "local"},
                "authority_ref": "synthetic://grant/intake",
                "holds": ["No operational transfer.", "Publication remains held."],
                "payload": "Intake only.\r\nKeep e\u0301 and café.\n",
            })
            before_call = next(record["before_call"] for record in records if "before_call" in record)
            self.assertEqual(before_call["state"], "unknown")
            pending_detail = json.loads(before_call["attempts"][0]["observations"][-1]["detail"])
            self.assertEqual(pending_detail, {
                "phase": "possible_submission", "path": "route", "to": target,
            })
            self.assertEqual(records[-1], {"stdin_eof": True})
            retained = bookkeeping("show", "send-1")
            self.assertEqual({key: retained[key] for key in original}, original)
            self.assertEqual(retained["state"], "unknown")
            self.assertEqual(len(retained["attempts"]), 1)
            attempt = retained["attempts"][0]
            self.assertEqual(attempt["attempt_id"], "attempt-send")
            self.assertEqual(attempt["actor"], actor)
            self.assertEqual(attempt["submission"], "unknown")
            self.assertEqual([item["kind"] for item in attempt["observations"]], [
                "unknown", "unknown", "unknown",
            ])
            observation = attempt["observations"][-1]
            self.assertEqual(observation["evidence_ref"], "synthetic://evidence/send")
            self.assertEqual(json.loads(observation["detail"]), {
                "target": target,
                "tool_result": {
                    "content": [{"type": "text", "text": "Unvalidated tool text."}],
                    "isError": False,
                },
            })
            for stage in ("received", "handled", "completed"):
                self.assertFalse(attempt[stage])
            source.write_bytes(json.dumps({**original, "correlation_id": "changed"}).encode("utf-8"))
            self.assertIn("error", bookkeeping("plan", "--input", str(source), success=False))
            self.assertEqual(bookkeeping("show", "send-1"), retained)
            repeated = send()
            self.assertFalse(repeated["claimed"])
            self.assertEqual(repeated["reason"], "claim_not_acquired")
            self.assertEqual(repeated["owned_child"], {
                "started": False, "reaped": False, "exit_code": None,
            })
            self.assertEqual(trace.read_bytes(), trace_bytes)
            self.assertEqual(bookkeeping("show", "send-1"), retained)


NAME_CHILD = textwrap.dedent("""\
    import json
    import os
    import subprocess
    import sys
    import time

    trace_path, config_path = sys.argv[1], sys.argv[2]
    with open(config_path, encoding="utf-8") as source:
        config = json.load(source)
    pages = list(config["pages"])

    def record(value):
        with open(trace_path, "a", encoding="utf-8") as trace:
            trace.write(json.dumps(value) + "\\n")

    record({"started_pid": os.getpid()})
    if config.get("mode") in ("writes_while_stopping", "stderr_overflow_while_stopping"):
        import signal

        def stop(*_):
            if config["mode"] == "stderr_overflow_while_stopping":
                remaining = memoryview(b"x" * 262144)
                try:
                    while remaining:
                        written = os.write(2, remaining)
                        remaining = remaining[written:]
                except BrokenPipeError:
                    record({"stderr_read_end_closed": True})
                else:
                    os._exit(89)
            os.write(1, b"x" * 262144)
            os._exit(0)

        signal.signal(signal.SIGTERM, stop)
    if config.get("mode") == "descendant_holds_pipes":
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        record({"holder_pid": holder.pid})
    for line in sys.stdin:
        request = json.loads(line)
        record(request)
        method = request.get("method")
        if method == "initialize":
            response = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            response = config["catalog"]
        elif request["params"]["name"] == "ListAgents":
            page = pages.pop(0)
            if "outer" in page:
                print(page["outer"], flush=True)
                continue
            response = {"content": [{"type": "text", "text": page["text"]}]}
        else:
            record({"sendmessage_frame_bytes": len(line.encode("utf-8"))})
            response = {"content": [{"type": "text", "text":
                        "Message sent to the session; in that session's inbox, not yet read."}]}
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": response}), flush=True)
    record({"stdin_eof": True})
    if config.get("mode") in ("lingers_after_input_closes", "writes_while_stopping",
                              "stderr_overflow_while_stopping"):
        time.sleep(30)
    raise SystemExit(0)
    """)

LISTAGENTS_TOOL = {"name": "ListAgents", "inputSchema": {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
    "properties": {
        "channel": {"type": "string", "maxLength": 256},
        "q": {"type": "string", "maxLength": 256},
        "cursor": {"type": "string", "maxLength": 256},
    },
    "additionalProperties": False,
}}

DOT = "  ·  "
CALLER = (
    "This session is Fixture Origin [ab12ef] — the name other sessions use to message it "
    "(it is not listed below; a message to it would be a message to yourself)."
)
FOOTER = (
    "[Cloud sessions and other computers are not listed because Remote Control is off "
    "in this session. The user can turn it on with the Remote Control switch in the app; "
    "then list again.]"
)


# A row note in the program files of Claude Code 2.1.353 and 2.1.358.
NAME_NOT_ENOUGH = (
    "send to the name and [ref] at the start of this row: the name alone is not enough"
)


def desktop_row(name, ref, *, status="idle", age="8h"):
    return "  " + DOT.join((
        f"{name} [{ref}]", "interactive", status, "Claude Desktop session", f"started {age} ago",
    ))


def in_session_listing(*rows, caller=CALLER):
    """The layout an agent's own ListAgents call shows; the sender refuses it."""
    return "\n".join((caller, "", f"Peer sessions ({len(rows)}):", *rows, "", FOOTER))


def serve_listing(*rows):
    """The `claude mcp serve` layout: the peer heading and rows, nothing else."""
    return "\n".join((f"Peer sessions ({len(rows)}):", *rows))


class RawText(str):
    """A ListAgents tool text served as given, without the JSON listing object."""


class RawOuterReply(str):
    """A ListAgents JSON-RPC reply served without re-encoding."""


def structured_rows(listing):
    """One structured row per two-space line, split as the text shows it."""
    rows = []
    for line in listing.split("\n"):
        if not line.startswith("  "):
            continue
        fields = line[2:].split(DOT)
        label = re.fullmatch(r"(.*) \[([0-9a-f]{6})\]", fields[0])
        rows.append({
            "name": label[1] if label else fields[0], "ref": label[2] if label else "",
            "type": fields[1] if len(fields) > 1 else "",
            "status": fields[2] if len(fields) > 2 else "",
        })
    return rows


def listing_object(listing, *, rows=None, total=None, kind="sessions", notes=()):
    rows = structured_rows(listing) if rows is None else rows
    return {"listing": listing, "sections": [{
        "kind": kind, "total": len(rows) if total is None else total, "rows": rows,
    }], "notes": list(notes)}


def listing_text(page):
    """The ListAgents text item: the observed JSON object unless the page is raw."""
    if isinstance(page, RawText):
        return str(page)
    if isinstance(page, dict):
        return json.dumps(page, ensure_ascii=False)
    return json.dumps(listing_object(page), ensure_ascii=False)


LISTING = serve_listing(
    desktop_row("claude-receiver", "3fa9c1", age="5m"),
    desktop_row("twin", "aa11bb", status="busy", age="1m"),
    desktop_row("twin", "cc22dd", age="2m"),
)


class ClaudeNameSendTests(unittest.TestCase):
    @contextmanager
    def name_consumer(self, *, name="claude-receiver", selection=None, pages=(LISTING,),
                      mode="ordinary", target=None, seconds=8, stdout_bytes=65536,
                      recipient_thread=None, payload="Compare the two results.\n",
                      constrained_destination=True):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = root / "mailbox.sqlite3"
            trace = root / "child.jsonl"
            child = root / "name_child.py"
            child.write_text(NAME_CHILD, encoding="utf-8")
            mailbox = SCRIPTS / "native_codex_mailbox.py"
            if recipient_thread is None:
                # On the name path the planned recipient is named by the requested name.
                recipient_thread = name if target is None else "claude-receiver"
            original = {
                "message_id": "send-1", "correlation_id": "exchange-9",
                "sender": {"thread_id": "original", "host_id": "origin-host"},
                "recipient": {"thread_id": recipient_thread, "host_id": "local"},
                "owner": {"thread_id": "owner", "host_id": "local"},
                "payload": payload,
                "authority_ref": "synthetic://grant/compare", "holds": ["No publication."],
            }
            (root / "message.json").write_text(json.dumps(original), encoding="utf-8")
            send_tool = retained_destination_catalog()["tools"][0]
            if not constrained_destination:
                del send_tool["inputSchema"]["properties"]["to"]["allOf"]
            config = {
                "pages": [
                    {"outer": str(page)} if isinstance(page, RawOuterReply)
                    else {"text": listing_text(page)}
                    for page in pages
                ],
                "mode": mode, "catalog": {"tools": [send_tool, LISTAGENTS_TOOL]},
            }
            (root / "config.json").write_text(json.dumps(config), encoding="utf-8")

            def bookkeeping(*arguments):
                completed = subprocess.run(
                    [sys.executable, str(mailbox), "--store", str(store), *arguments],
                    capture_output=True, text=True, timeout=10, check=True)
                return json.loads(completed.stdout)

            bookkeeping("init")
            bookkeeping("plan", "--input", str(root / "message.json"))
            request = {
                "message_id": "send-1", "attempt_id": "send-1/attempt/1",
                "actor": {"thread_id": "forwarder", "host_id": "local"},
                "recipient": original["recipient"],
                "command": [sys.executable, str(child), str(trace), str(root / "config.json")],
                "evidence_ref": "synthetic://evidence/name",
                "limits": {"operation_seconds": seconds, "stdout_bytes": stdout_bytes,
                           "stderr_bytes": 4096},
            }
            if target is None:
                request["name"] = name
            else:
                request["target"] = target
            if selection is not None:
                request["selection"] = selection

            def send():
                (root / "request.json").write_text(json.dumps(request), encoding="utf-8")
                started = time.monotonic()
                completed = subprocess.run(
                    [sys.executable, "-B", str(SCRIPTS / "claude_mcp_sender.py"),
                     "--store", str(store), "--request", str(root / "request.json")],
                    capture_output=True, text=True, timeout=40)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)
                result["elapsed"] = time.monotonic() - started
                return result

            def calls():
                records = [json.loads(line) for line in trace.read_text().splitlines()]
                return [r["params"] for r in records if r.get("method") == "tools/call"]

            try:
                yield original, request, send, bookkeeping, calls, trace
            finally:
                for line in trace.read_text().splitlines() if trace.exists() else []:
                    holder = json.loads(line).get("holder_pid")
                    if holder:
                        try:
                            os.kill(holder, signal.SIGKILL)
                        except ProcessLookupError:
                            # The fixture's pipe holder already exited.
                            pass

    def assert_refused_without_send(self, result, reason, calls, bookkeeping, unreadable_rows=0,
                                    ignored_fields=()):
        self.assertEqual(result["path"], "name")
        self.assertEqual(result["reason"], reason)
        self.assertEqual(result["peer_input"], "not_attempted")
        self.assertNotIn("SendMessage", [call["name"] for call in calls()])
        retained = bookkeeping("show", "send-1")
        self.assertEqual(retained["state"], "refused")
        observations = retained["attempts"][0]["observations"]
        self.assertEqual([o["kind"] for o in observations], ["unknown", "refused", "not_delivered"])
        self.assertIn("no sendmessage was sent", observations[1]["detail"].lower())
        # The sender's own phase record is the evidence that the attempt did not deliver.
        evidence = json.loads(observations[2]["detail"])
        self.assertEqual(result["unreadable_rows"], unreadable_rows)
        self.assertEqual(result["ignored_fields"], list(ignored_fields))
        self.assertEqual(evidence, {
            "evidence": "sender_phase_record", "path": "name",
            "phase": "refused_before_possible_submission", "reason": reason,
            "unreadable_rows": unreadable_rows,
            "ignored_fields": list(ignored_fields)})
        return observations[1]["detail"]

    def test_name_writes_one_send_call_and_closes_without_a_signal(self):
        with self.name_consumer() as (original, request, send, bookkeeping, calls, trace):
            result = send()
            self.assertEqual(result["path"], "name")
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 0})
            made = calls()
            self.assertEqual([call["name"] for call in made], ["ListAgents", "SendMessage"])
            self.assertEqual(made[0]["arguments"], {})
            self.assertEqual(made[1]["arguments"]["to"], "claude-receiver")
            envelope = json.loads(made[1]["arguments"]["message"].split("\n", 1)[1])
            self.assertEqual(envelope["sender"], original["sender"])
            self.assertEqual(envelope["actor"], request["actor"])
            self.assertEqual(envelope["correlation_id"], "exchange-9")
            retained = bookkeeping("show", "send-1")
            self.assertEqual(retained["state"], "unknown")
            bound = json.loads(retained["attempts"][0]["observations"][1]["detail"])
            # The route path records the same shape without the row.
            self.assertEqual(set(bound), {
                "phase", "path", "to", "row", "unreadable_rows", "ignored_fields",
            })
            self.assertEqual(result["unreadable_rows"], 0)
            self.assertEqual(bound["unreadable_rows"], 0)
            self.assertEqual(result["ignored_fields"], [])
            self.assertEqual(bound["ignored_fields"], [])
            self.assertEqual(bound["phase"], "possible_submission")
            self.assertEqual(bound["path"], "name")
            self.assertEqual(bound["to"], "claude-receiver")
            # The record keeps the row it addressed: its name, reference and kind.
            self.assertEqual(
                {key: bound["row"][key] for key in ("name", "ref", "kind")},
                {"name": "claude-receiver", "ref": "3fa9c1", "kind": "interactive"})
            self.assertEqual(retained["recipient"]["thread_id"], request["name"])

    def test_the_planned_recipient_must_carry_the_requested_name(self):
        # The record and the address must say the same thing; a session id is not the name.
        with self.name_consumer(recipient_thread="3fa9c1-session-id") as (
                _, request, send, bookkeeping, calls, trace):
            result = send()
            self.assertEqual(result["reason"], "recipient_name_mismatch")
            self.assertFalse(result["claimed"])
            self.assertEqual(result["owned_child"], {
                "started": False, "reaped": False, "exit_code": None})
            self.assertFalse(trace.exists())
            self.assertEqual(bookkeeping("show", "send-1")["state"], "planned")

    def test_a_child_that_outlives_its_closed_input_is_terminated_not_killed(self):
        with self.name_consumer(mode="lingers_after_input_closes", seconds=20) as (
                original, request, send, bookkeeping, calls, trace):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": -15,
                "closed_by": "terminate"})
            # Input-close grace plus SIGTERM, far short of the 20-second deadline.
            self.assertLess(result["elapsed"], 10)

    def test_a_child_that_writes_while_it_stops_is_drained_not_killed(self):
        with self.name_consumer(mode="writes_while_stopping", seconds=20,
                                stdout_bytes=1048576) as (
                original, request, send, bookkeeping, calls, trace):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            # It exits by itself once its 256 KiB reach the drained pipe.
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 0,
                "closed_by": "terminate"})
            self.assertLess(result["elapsed"], 10)

    def test_closure_drains_stdout_after_stderr_overflows(self):
        with self.name_consumer(mode="stderr_overflow_while_stopping", seconds=20,
                                stdout_bytes=1048576) as (_, request, send, bookkeeping, _, trace):
            request["limits"]["stderr_bytes"] = 1
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(bookkeeping("show", "send-1")["state"], "unknown")
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 0,
                "closed_by": "terminate", "closure_error": "stderr_limit",
            })
            self.assertEqual(json.loads(trace.read_text().splitlines()[-1]), {
                "stderr_read_end_closed": True,
            })

    def test_a_descendant_holding_the_pipes_does_not_extend_the_close(self):
        with self.name_consumer(mode="descendant_holds_pipes", seconds=20) as (
                original, request, send, bookkeeping, calls, trace):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["owned_child"], {
                "started": True, "reaped": True, "exit_code": 0})
            self.assertLess(result["elapsed"], 10)

    def test_a_name_with_no_local_row_is_refused_before_the_call(self):
        with self.name_consumer(name="nobody") as (_, request, send, bookkeeping, calls, _t):
            self.assert_refused_without_send(send(), "no_matching_local_row", calls, bookkeeping)

    TWINS = [
        {"name": "twin", "ref": "aa11bb", "kind": "interactive", "local": True},
        {"name": "twin", "ref": "cc22dd", "kind": "interactive", "local": True},
    ]

    def test_an_ambiguous_name_without_selection_is_refused_before_the_call(self):
        with self.name_consumer(name="twin") as (_, request, send, bookkeeping, calls, _t):
            result = send()
            detail = self.assert_refused_without_send(result, "ambiguous_name", calls, bookkeeping)
            self.assertIn("2 rows", detail)
            # Each matching row of this attempt's listing, and no other row.
            self.assertEqual(result["needs"], "selection")
            self.assertCountEqual(result["candidates"], self.TWINS)

    def test_a_refused_ambiguous_name_continues_as_a_reconciled_later_attempt(self):
        with self.name_consumer(name="twin") as (_, request, send, bookkeeping, calls, trace):
            first = send()
            self.assertEqual(first["reason"], "ambiguous_name")
            self.assertCountEqual(first["candidates"], self.TWINS)
            # The caller asks for the later attempt with the selection and both fields.
            request.update({
                "attempt_id": "send-1/attempt/2", "selection": {"ref": "cc22dd"},
                "after_attempt": "send-1/attempt/1",
                "decision_ref": "synthetic://decision/select-cc22dd",
            })
            second = send()
            self.assertTrue(second["claimed"])
            self.assertEqual(second["reason"], "unverified_tool_result")
            made = calls()
            self.assertEqual([call["name"] for call in made],
                             ["ListAgents", "ListAgents", "SendMessage"])
            self.assertEqual(made[-1]["arguments"]["to"], "twin [cc22dd]")
            retained = bookkeeping("show", "send-1")
            self.assertEqual(retained["state"], "unknown")
            first_attempt, second_attempt = retained["attempts"]
            self.assertEqual([o["kind"] for o in first_attempt["observations"]],
                             ["unknown", "refused", "not_delivered"])
            self.assertIsNone(first_attempt["reconciliation"])
            self.assertEqual(second_attempt["reconciliation"], {
                "after_attempt": "send-1/attempt/1",
                "nondelivery_ref": request["evidence_ref"],
                "decision_ref": "synthetic://decision/select-cc22dd",
            })
            self.assertEqual([o["kind"] for o in second_attempt["observations"]],
                             ["unknown", "unknown", "unknown"])

    def test_one_reconciliation_field_without_the_other_is_refused_before_any_claim(self):
        for field in ("after_attempt", "decision_ref"):
            with self.subTest(field=field), self.name_consumer() as (
                    _, request, send, bookkeeping, calls, trace):
                request[field] = "synthetic://only-one"
                result = send()
                self.assertEqual(result["reason"], "invalid_reconciliation")
                self.assertFalse(result["claimed"])
                self.assertFalse(trace.exists())
                self.assertEqual(bookkeeping("show", "send-1")["state"], "planned")

    def test_an_unverified_reply_does_not_allow_another_attempt(self):
        with self.name_consumer() as (_, request, send, bookkeeping, calls, trace):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            retained = bookkeeping("show", "send-1")
            request.update({"attempt_id": "send-1/attempt/2", "after_attempt": "send-1/attempt/1",
                            "decision_ref": "synthetic://decision/again"})
            repeated = send()
            self.assertFalse(repeated["claimed"])
            self.assertEqual(repeated["reason"], "claim_not_acquired")
            self.assertEqual([call["name"] for call in calls()], ["ListAgents", "SendMessage"])
            self.assertEqual(bookkeeping("show", "send-1"), retained)

    def test_a_selected_row_is_addressed_by_its_name_and_this_listings_ref(self):
        with self.name_consumer(name="twin", selection={"ref": "cc22dd"}) as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "twin [cc22dd]")

    def test_a_selection_with_a_unique_name_must_match_that_row(self):
        with self.name_consumer(selection={"ref": "zz99yy"}) as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assert_refused_without_send(
                result, "selection_not_in_listing", calls, bookkeeping)
            self.assertEqual([call["name"] for call in calls()], ["ListAgents"])
            self.assertEqual(result["candidates"], [
                {"name": "claude-receiver", "ref": "3fa9c1", "kind": "interactive", "local": True}])
        with self.name_consumer(selection={"ref": "3fa9c1"}) as (
                _, request, send, bookkeeping, calls, _t):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "claude-receiver")
            bound = json.loads(
                bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"])
            # A matching singleton selection checks the ref and sends the name bare.
            self.assertEqual(bound["to"], "claude-receiver")
            self.assertEqual((bound["row"]["name"], bound["row"]["ref"]),
                             ("claude-receiver", "3fa9c1"))

    def test_a_name_that_looks_like_a_route_is_refused_before_any_claim(self):
        route_name = "uds:/synthetic/outside.sock"
        listing = "\n".join([
            "Peer sessions (1):", "  " + route_name + DOT + "interactive" + DOT + "idle"])
        with self.name_consumer(name=route_name, pages=(listing,)) as (
                _, request, send, bookkeeping, calls, trace):
            result = send()
            self.assertEqual(result["reason"], "invalid_name")
            self.assertFalse(result["claimed"])
            self.assertFalse(trace.exists())
            self.assertEqual(bookkeeping("show", "send-1")["state"], "planned")

    def test_invalid_selection_reports_name_path_before_claim_or_child_start(self):
        with self.name_consumer(selection={"ref": "bad ref"}) as (
                _, request, send, bookkeeping, _, trace):
            result = send()
            self.assertEqual(result["reason"], "invalid_selection")
            self.assertEqual(result["path"], "name")
            self.assertFalse(result["claimed"])
            self.assertFalse(result["owned_child"]["started"])
            self.assertFalse(trace.exists())
            self.assertEqual(bookkeeping("show", "send-1")["attempts"], [])

            request["target"] = "uds:/synthetic/route.sock"
            ambiguous = send()
            self.assertEqual(ambiguous["reason"], "invalid_request")
            self.assertNotIn("path", ambiguous)
            self.assertFalse(ambiguous["claimed"])
            self.assertFalse(ambiguous["owned_child"]["started"])
            self.assertFalse(trace.exists())
            self.assertEqual(bookkeeping("show", "send-1")["attempts"], [])

    def test_a_selection_must_match_exactly_one_row(self):
        for statuses in (("idle", "busy"), ("busy", "idle")):
            listing = serve_listing(
                *(desktop_row("twin", "cc22dd", status=status) for status in statuses))
            with self.subTest(statuses=statuses), self.name_consumer(
                    name="twin", selection={"ref": "cc22dd"}, pages=(listing,)) as (
                    _, request, send, bookkeeping, calls, _t):
                result = send()
                detail = self.assert_refused_without_send(
                    result, "ambiguous_selection", calls, bookkeeping)
                self.assertIn("2 rows", detail)
                self.assertNotIn("needs", result)
                self.assertCountEqual(result["candidates"], [
                    {"name": "twin", "ref": "cc22dd", "kind": "interactive", "local": True},
                    {"name": "twin", "ref": "cc22dd", "kind": "interactive", "local": True},
                ])

    def test_no_matching_row_does_not_request_a_selection(self):
        with self.name_consumer(name="nobody", selection={"ref": "a1"}) as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assert_refused_without_send(result, "selection_not_in_listing", calls, bookkeeping)
            self.assertEqual(result["candidates"], [])
            self.assertNotIn("needs", result)

    def test_an_inseparable_reference_collision_does_not_request_a_selection(self):
        listing = serve_listing(
            desktop_row("alpha", "aa12bc"), desktop_row("alpha", "aa12bc", status="busy"))
        with self.name_consumer(name="alpha", pages=(listing,)) as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assert_refused_without_send(result, "ambiguous_name", calls, bookkeeping)
            self.assertCountEqual([row["ref"] for row in result["candidates"]], ["aa12bc", "aa12bc"])
            self.assertNotIn("needs", result)

    def test_a_unique_local_reference_alternative_prompts_for_selection(self):
        listing = serve_listing(
            desktop_row("alpha", "aa12bc"), desktop_row("alpha", "aa12bc", status="busy"),
            desktop_row("alpha", "bb34cd"))
        with self.name_consumer(name="alpha", selection={"ref": "aa12bc"}, pages=(listing,)) as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assert_refused_without_send(result, "ambiguous_selection", calls, bookkeeping)
            self.assertEqual(result["needs"], "selection")
            self.assertIn({
                "name": "alpha", "ref": "bb34cd", "kind": "interactive", "local": True,
            }, result["candidates"])

    def test_a_300_unit_singleton_name_sends_bare_and_refuses_selection_before_listing(self):
        name = "x" * 300
        listing = serve_listing(desktop_row(name, "aa12bc"))
        with self.name_consumer(name=name, pages=(listing,)) as (
                _, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], name)
        with self.name_consumer(name=name, pages=(listing,), selection={"ref": "aa12bc"}) as (
                _, _, send, bookkeeping, calls, _):
            result = send()
            self.assertEqual(result["reason"], "destination_constraint_violation")
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertEqual(calls(), [])
            self.assertNotIn("unreadable_rows", result)
            self.assertNotIn("ignored_fields", result)
            observations = bookkeeping("show", "send-1")["attempts"][0]["observations"]
            self.assertEqual([item["kind"] for item in observations],
                             ["unknown", "refused", "not_delivered"])
            self.assertNotIn("unreadable_rows", json.loads(observations[-1]["detail"]))
            self.assertNotIn("ignored_fields", json.loads(observations[-1]["detail"]))

    def test_selected_300_unit_name_refuses_before_listing_in_both_catalog_profiles(self):
        name = "x" * 300
        listing = serve_listing(desktop_row(name, "aa12bc"), desktop_row(name, "bb34cd"))
        for constrained in (True, False):
            with self.subTest(constrained=constrained), self.name_consumer(
                    name=name, pages=(listing,), selection={"ref": "aa12bc"},
                    constrained_destination=constrained) as (_, _, send, bookkeeping, calls, _):
                result = send()
                self.assertEqual(result["reason"], "destination_constraint_violation")
                self.assertEqual(result["peer_input"], "not_attempted")
                self.assertEqual(calls(), [])
                observations = bookkeeping("show", "send-1")["attempts"][0]["observations"]
                self.assertEqual([item["kind"] for item in observations],
                                 ["unknown", "refused", "not_delivered"])

    def test_a_singleton_bare_frame_sends_at_4096_bytes(self):
        listing = serve_listing(desktop_row("alpha", "aa12bc"))
        with self.name_consumer(name="alpha", pages=(listing,), payload="x" * 3484) as (
                _, _, send, _, calls, trace):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
            records = (json.loads(line) for line in trace.read_text().splitlines())
            self.assertEqual([record["sendmessage_frame_bytes"] for record in records
                              if "sendmessage_frame_bytes" in record], [4096])

    def test_a_selection_hint_requires_a_qualified_destination_that_fits(self):
        name = "x" * 300
        listing = serve_listing(desktop_row(name, "aa12bc"), desktop_row(name, "bb34cd"))
        for constrained in (True, False):
            with self.subTest(constrained=constrained), self.name_consumer(
                    name=name, pages=(listing,), constrained_destination=constrained) as (
                    _, _, send, bookkeeping, calls, _):
                result = send()
                self.assert_refused_without_send(result, "ambiguous_name", calls, bookkeeping)
                self.assertCountEqual(result["candidates"], [
                    {"name": name, "ref": "aa12bc", "kind": "interactive", "local": True},
                    {"name": name, "ref": "bb34cd", "kind": "interactive", "local": True},
                ])
                self.assertNotIn("needs", result)

    def test_a_selection_hint_requires_a_qualified_frame_that_fits(self):
        listing = serve_listing(
            desktop_row("alpha", "bb34cd"), desktop_row("alpha", "aa12bc"))
        # A qualified reference adds nine bytes. At 3,475 payload bytes it
        # fits exactly, while a bare address can carry 3,484.
        for length, needs, continuation in (
            (3484, None, "control_frame_limit"), (3475, "selection", "unverified_tool_result"),
        ):
            with self.subTest(length=length), self.name_consumer(
                    name="alpha", pages=(listing,), payload="x" * length) as (
                    _, request, send, bookkeeping, calls, _t):
                result = send()
                self.assert_refused_without_send(result, "ambiguous_name", calls, bookkeeping)
                self.assertEqual(result.get("needs"), needs)
                request.update({
                    "attempt_id": "send-1/attempt/2", "selection": {"ref": "aa12bc"},
                    "after_attempt": "send-1/attempt/1",
                    "decision_ref": "synthetic://decision/select-aa12bc",
                })
                self.assertEqual(send()["reason"], continuation)
                if continuation == "unverified_tool_result":
                    self.assertEqual(calls()[-1]["arguments"]["to"], "alpha [aa12bc]")
                else:
                    self.assertEqual([call["name"] for call in calls()], ["ListAgents"])

    def test_a_reference_not_in_this_attempts_listing_is_refused(self):
        # A ref that an earlier attempt's listing showed is not shown in this one.
        with self.name_consumer(name="twin", selection={"ref": "0ld0ne"}) as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assert_refused_without_send(
                result, "selection_not_in_listing", calls, bookkeeping)
            self.assertCountEqual(result["candidates"], self.TWINS)

    def test_a_refused_name_send_tries_no_second_path_and_cannot_be_replayed(self):
        with self.name_consumer(name="nobody") as (_, request, send, bookkeeping, calls, _t):
            send()
            retained = bookkeeping("show", "send-1")
            self.assertEqual([call["name"] for call in calls()], ["ListAgents"])
            repeated = send()
            self.assertFalse(repeated["claimed"])
            self.assertEqual(repeated["reason"], "claim_not_acquired")
            self.assertEqual(bookkeeping("show", "send-1"), retained)

    def test_a_failure_between_refusal_observations_commits_neither(self):
        for path, target in (("name", None), ("route", "uds:" + "x" * 300)):
            with self.subTest(path=path), self.name_consumer(name="nobody", target=target) as (
                    _, request, send, bookkeeping, calls, trace):
                connection = sqlite3.connect(trace.parent / "mailbox.sqlite3")
                try:
                    connection.execute("""
                        CREATE TRIGGER fail_after_refused BEFORE INSERT ON observations
                        WHEN NEW.kind = 'not_delivered' AND EXISTS (
                            SELECT 1 FROM observations
                            WHERE attempt_id = NEW.attempt_id AND kind = 'refused'
                        )
                        BEGIN
                            SELECT RAISE(ABORT, 'synthetic failure after refused');
                        END
                    """)
                finally:
                    connection.close()

                result = send()
                self.assertEqual(result["path"], path)
                self.assertEqual(result["reason"], "local_or_protocol_failure")
                self.assertEqual(result["peer_input"], "not_attempted")
                self.assertNotIn("SendMessage", [call["name"] for call in calls()])
                # The show command opens a new connection after the failed sender exits.
                observations = bookkeeping("show", "send-1")["attempts"][0]["observations"]
                self.assertEqual([observation["kind"] for observation in observations], ["unknown"])

    def test_a_supplied_route_is_sent_by_that_route_without_the_name_path(self):
        with self.name_consumer(target="uds:/synthetic/prepared.sock") as (
                _, request, send, bookkeeping, calls, _t):
            result = send()
            self.assertEqual(result["path"], "route")
            self.assertEqual(result["reason"], "unverified_tool_result")
            made = calls()
            self.assertEqual([call["name"] for call in made], ["SendMessage"])
            self.assertEqual(made[0]["arguments"]["to"], "uds:/synthetic/prepared.sock")

    def test_a_short_interactive_title_cannot_supply_a_bare_destination(self):
        for row in (
            "  alpha [draft]" + DOT + "interactive" + DOT + "idle",
            desktop_row("alpha [draft]", "aa12bc").replace(" [aa12bc]", ""),
        ):
            with self.subTest(row=row):
                self.assert_listing_refuses(serve_listing(row), reason="unrecognized_listing")

    def assert_listing_refuses(self, *pages, name="alpha", selection=None, reason,
                               unreadable_rows=0, ignored_fields=(), stdout_bytes=65536):
        with self.name_consumer(name=name, selection=selection, pages=pages,
                                stdout_bytes=stdout_bytes) as (
                _, _, send, bookkeeping, calls, _):
            result = send()
            detail = self.assert_refused_without_send(
                result, reason, calls, bookkeeping, unreadable_rows, ignored_fields)
            self.assertNotIn("candidates", result)
            self.assertEqual(calls(), [{"name": "ListAgents", "arguments": {}}])
            return detail

    def test_a_clipped_former_name_cannot_hide_a_second_matching_peer(self):
        clipped = "  " + DOT.join(("alpha", "says it wa other until 1m ago", "bg", "idle"))
        self.assert_listing_refuses(serve_listing(desktop_row("alpha", "aa12bc"), clipped),
                                    reason="unrecognized_listing")

    def test_a_reachability_count_cannot_authorize_sends_on_a_second_page(self):
        peers = [desktop_row(name, ref) for name, ref in (("beta", "bb34cd"), ("gamma", "cc56de"))]
        first = "\n".join(("Peer sessions (3):", desktop_row("alpha", "aa12bc"), "",
                           '(… 2 more not shown — call again with cursor="1234abcd" for the next '
                           'page; SendMessage still finds 1 of them by name, or by a unique prefix '
                           'of 3+ characters)'))
        second = "\n".join(("Peer sessions (3):", *peers))
        for name in ("beta", "gamma"):
            with self.subTest(name=name):
                self.assert_listing_refuses(first, second, name=name, reason="listing_incomplete")

    def test_conflicting_reachability_counts_cannot_authorize_a_send(self):
        def page(row, cursor, remaining, reachable):
            return "\n".join(("Peer sessions (4):", row, "",
                              f'(… {remaining} more not shown — call again with cursor="{cursor}" '
                              f'for the next page; SendMessage still finds {reachable} of them by '
                              'name, or by a unique prefix of 3+ characters)'))

        first = page(desktop_row("alpha", "aa12bc"), "1234abcd", 3, "1")
        second = page(desktop_row("beta", "bb34cd"), "2345bcde", 2, "all")
        third = "\n".join(("Peer sessions (4):", desktop_row("gamma", "cc56de"),
                           desktop_row("delta", "dd78ef")))
        self.assert_listing_refuses(first, second, third, reason="listing_incomplete")

    def test_a_title_with_a_missing_row_notice_refuses_the_listing(self):
        self.assert_listing_refuses(serve_listing(
            desktop_row("alpha", "aa12bc"),
            desktop_row('Draft "… and 2 more sessions not shown" notes', "bb34cd"),
        ), reason="unrecognized_listing")

    def test_a_title_with_a_listing_failure_notice_refuses_the_listing(self):
        self.assert_listing_refuses(serve_listing(
            desktop_row("alpha", "aa12bc"),
            desktop_row('Draft "(nothing more to list; other sessions could not be read)" notes',
                        "bb34cd"),
        ), reason="unrecognized_listing")

    def test_embedded_heading_footer_and_formatter_notices_refuse_the_listing(self):
        for text in (
            "(session list too long to fetch completely — sessions beyond the first pages "
            "are missing from this listing)",
            "(session names and directories not chosen by a human are withheld on this "
            "connection — /rename a session on its own machine to give it an addressable "
            "name here)",
            "session list too long",
            "missing from this listing",
            "not chosen by a human",
            "withheld on this connection",
            "This session:",
            "not messageable by name",
            "message it by this exact name",
            "Remote Control is off",
            "Remote Control switch",
            "then list again",
            "call again with cursor",
            "for the next page",
            "SendMessage still finds",
            "the name other sessions use to message it",
            "would be a message to yourself",
            "address the main conversation",
        ):
            with self.subTest(control=text):
                self.assert_listing_refuses(serve_listing(
                    desktop_row("alpha", "aa12bc"), desktop_row(f"Draft {text}", "bb34cd"),
                ), reason="unrecognized_listing")

    def test_main_is_refused_before_claim_or_listing(self):
        listing = serve_listing(desktop_row("main", "aa12bc"))
        with self.name_consumer(name="main", pages=(listing,)) as (
                _, _, send, bookkeeping, _, trace):
            result = send()
            self.assertEqual(result["path"], "name")
            self.assertEqual(result["reason"], "self_destination")
            self.assertFalse(result["claimed"])
            self.assertFalse(trace.exists())
            self.assertEqual(bookkeeping("show", "send-1")["attempts"], [])

    def test_the_process_main_session_heading_is_unsupported(self):
        process_heading = (
            "This process's main session is Fixture Origin [ab12ef] — the name OTHER sessions "
            'use to message it (it is not listed below; from inside this process, address the '
            'main conversation as "main").'
        )
        alpha = desktop_row("alpha", "aa12bc")
        for page in (in_session_listing(alpha, caller=process_heading),
                     "\n".join((process_heading, serve_listing(alpha)))):
            with self.subTest(page=page):
                self.assert_listing_refuses(page, reason="unrecognized_listing")

    def test_trailing_display_metadata_variations_send_while_hazards_refuse(self):
        # After `Claude Desktop session`, an omitted age or a new duration unit keeps
        # the bare name. Any other text there adds the row's reference to the address.
        alpha = desktop_row("alpha", "aa12bc")
        no_age = "  " + DOT.join(("alpha [aa12bc]", "interactive", "idle", "Claude Desktop session"))
        for row, destination in (
            (alpha, "alpha"),
            (desktop_row("alpha", "aa12bc", age="2w"), "alpha"),
            (no_age, "alpha"),
            (alpha + DOT + NAME_NOT_ENOUGH, "alpha [aa12bc]"),
            (no_age + DOT + NAME_NOT_ENOUGH, "alpha [aa12bc]"),
            (alpha + DOT + 'titled "draft" in Claude Desktop', "alpha [aa12bc]"),
            # Free text that only mentions a place or a former name does not refuse.
            (alpha + DOT + "remote host", "alpha [aa12bc]"),
            (alpha + DOT + "cloud session", "alpha [aa12bc]"),
            (alpha + DOT + "formerly beta", "alpha [aa12bc]"),
            (alpha + DOT + "renamed from beta", "alpha [aa12bc]"),
            (alpha + DOT + "previous beta", "alpha [aa12bc]"),
            (alpha + DOT + "alias beta", "alpha [aa12bc]"),
        ):
            with self.subTest(row=row), self.name_consumer(
                    name="alpha", pages=(serve_listing(row),)) as (
                    _, _, send, bookkeeping, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], 0)
                self.assertEqual(calls()[-1]["arguments"]["to"], destination)
                bound = json.loads(
                    bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"])
                self.assertEqual(bound["to"], destination)
                self.assertEqual(bound["row"]["extra_text"], destination != "alpha")
        # Trailing display segments on the target row still refuse control text,
        # a whole-value place word, and Claude Code's `says it was` phrase.
        for bad_trailing in (
            "one session hidden",
            "remote",
            "says it was beta until 1m ago",
        ):
            with self.subTest(bad_trailing=bad_trailing):
                self.assert_listing_refuses(
                    serve_listing(alpha + DOT + bad_trailing), reason="unrecognized_listing")

    def test_a_note_on_another_row_leaves_the_requested_name_bare(self):
        listing = serve_listing(desktop_row("alpha", "aa12bc"),
                                desktop_row("beta", "bb34cd") + DOT + NAME_NOT_ENOUGH)
        with self.name_consumer(name="alpha", pages=(listing,)) as (_, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")

    def test_a_selection_keeps_its_reference_when_the_row_carries_extra_text(self):
        listing = serve_listing(desktop_row("alpha", "aa12bc") + DOT + NAME_NOT_ENOUGH)
        with self.name_consumer(name="alpha", pages=(listing,), selection={"ref": "aa12bc"}) as (
                _, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "alpha [aa12bc]")

    def test_a_row_that_needs_its_reference_refuses_when_the_longer_address_does_not_fit(self):
        # Each name or message fits with the bare name; the reference adds nine units.
        long_name = "x" * 292
        for name, payload, reason in (
            (long_name, "Compare the two results.\n", "destination_constraint_violation"),
            ("alpha", "x" * 3476, "control_frame_limit"),
        ):
            row = desktop_row(name, "aa12bc")
            with self.subTest(reason=reason, extra_text=False), self.name_consumer(
                    name=name, pages=(serve_listing(row),), payload=payload) as (
                    _, _, send, _, calls, _):
                self.assertEqual(send()["reason"], "unverified_tool_result")
                self.assertEqual(calls()[-1]["arguments"]["to"], name)
            with self.subTest(reason=reason, extra_text=True), self.name_consumer(
                    name=name, pages=(serve_listing(row + DOT + NAME_NOT_ENOUGH),),
                    payload=payload) as (_, _, send, bookkeeping, calls, _):
                result = send()
                self.assert_refused_without_send(result, reason, calls, bookkeeping)
                self.assertNotIn("needs", result)
                self.assertEqual([call["name"] for call in calls()], ["ListAgents"])
        with self.name_consumer(
                name=long_name[1:], pages=(serve_listing(
                    desktop_row(long_name[1:], "aa12bc") + DOT + NAME_NOT_ENOUGH),)) as (
                _, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], long_name[1:] + " [aa12bc]")

    def test_unsafe_rows_refuse_while_provably_unrelated_odd_rows_skip(self):
        # Embedded control text, unsafe characters, bad indentation, and structured
        # names carrying the field separator refuse on any row.
        alpha = desktop_row("alpha", "aa12bc")
        for bad in (
            desktop_row("other Peer sessions (9): draft", "bb34cd"),
            desktop_row("other Cloud sessions and other computers are not listed", "bb34cd"),
            desktop_row("other No reachable agents", "bb34cd"),
            desktop_row("other one session hidden", "bb34cd"),
            desktop_row("other (cloud session list could not be fetched just now)", "bb34cd"),
            desktop_row("other\u2028foreign line", "bb34cd"),
            desktop_row("other", "bb34cd").replace("  other", "   other"),
        ):
            with self.subTest(bad=bad):
                self.assert_listing_refuses(serve_listing(alpha, bad),
                                            reason="unrecognized_listing")
        bad_sep_listing = serve_listing(alpha, desktop_row("other" + DOT + "draft", "bb34cd"))
        bad_sep_rows = [
            {"name": "alpha", "ref": "aa12bc", "type": "interactive", "status": "idle"},
            {"name": "other" + DOT + "draft", "ref": "bb34cd", "type": "interactive",
             "status": "idle"},
        ]
        self.assert_listing_refuses(
            listing_object(bad_sep_listing, rows=bad_sep_rows), reason="unrecognized_listing")

        # Non-conforming rows on a provably unrelated session skip cleanly and
        # increment unreadable_rows; the exact same shape on the target refuses.
        odd_templates = (
            "  " + DOT.join(("{name} [bb34cd]", "interactive", "idle")),
            "  " + DOT.join(("{name} [bb34cd]", "bg", "idle", "started 8h ago")),
            "  " + DOT.join(("{name} [bb34cd]", "Remote Control", "idle")),
            "  " + DOT.join(("{name} [bb34cd]", "cloud", "idle")),
            "  " + DOT.join(("{name} [bb34cd]", "chat")),
            desktop_row("{name}", "BB34CD"),
            desktop_row("{name}", "b2"),
            desktop_row("{name}", "bb34cd").replace(" [bb34cd]", ""),
        )
        for template in odd_templates:
            unrelated = template.format(name="other")
            with self.subTest(unrelated=unrelated), self.name_consumer(
                    name="alpha", pages=(serve_listing(alpha, unrelated),)) as (
                    _, _, send, bookkeeping, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], 1)
                self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
                bound = json.loads(
                    bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"])
                self.assertEqual(bound["unreadable_rows"], 1)
            target_odd = template.format(name="alpha")
            with self.subTest(target_odd=target_odd):
                self.assert_listing_refuses(
                    serve_listing(alpha, target_odd), reason="unrecognized_listing")

        # New non-empty status tokens on a normal row send (unreadable_rows == 0).
        for status in ("idle (waiting)", "sleeping", "starting", "Busy"):
            row = desktop_row("other", "bb34cd", status=status)
            with self.subTest(status=status), self.name_consumer(
                    name="alpha", pages=(serve_listing(alpha, row),)) as (
                    _, _, send, _, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], 0)
                self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")

    def test_unrelated_bracketed_and_parenthesized_titles_are_skipped_and_counted(self):
        # The last two contain the requested name, but each whole title is another name.
        for title in ("other [draft]", "(draft) other", "[draft] other",
                      "(alpha)", "[draft] alpha"):
            with self.subTest(title=title):
                listing = serve_listing(desktop_row("alpha", "aa12bc"),
                                          desktop_row(title, "bb34cd"))
                with self.name_consumer(name="alpha", pages=(listing,)) as (
                        _, _, send, bookkeeping, calls, _):
                    result = send()
                    self.assertEqual(result["reason"], "unverified_tool_result")
                    self.assertEqual(result["unreadable_rows"], 1)
                    self.assertEqual([call["name"] for call in calls()],
                                     ["ListAgents", "SendMessage"])
                    self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
                    observations = bookkeeping("show", "send-1")["attempts"][0]["observations"]
                    self.assertEqual(json.loads(observations[1]["detail"])["unreadable_rows"], 1)

    def test_an_unreadable_title_that_could_carry_the_requested_name_refuses(self):
        for title, selection in (("alpha [draft]", None),
                                 ("alpha [aa12bc]", {"ref": "aa12bc"})):
            with self.subTest(title=title, selection=selection):
                self.assert_listing_refuses(serve_listing(
                    desktop_row("other [draft]", "cc56de"),
                    desktop_row("alpha", "aa12bc"),
                    desktop_row(title, "bb34cd"),
                ), selection=selection, reason="unrecognized_listing", unreadable_rows=1)
        # A normal readable sibling whose name merely starts with the target
        # (such as `alpha-2`) does not collide with `alpha`.
        with self.name_consumer(
                name="alpha",
                pages=(serve_listing(desktop_row("alpha", "aa12bc"),
                                     desktop_row("alpha-2", "bb34cd")),)) as (
                _, _, send, _, calls, _):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["unreadable_rows"], 0)
            self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")

    def test_running_subagent_compaction_and_shadowed_teammate_are_refused(self):
        for section, fields in (
            ("Subagents", ("other [b2]", "reviewer", "running", "started 1m ago",
                           "compacting its conversation for 1m")),
            ("Teammates", ("other", "reviewer", "roster",
                           "not messageable by name while a subagent in this session is "
                           "registered under that name (the name reaches the subagent)")),
        ):
            with self.subTest(section=section):
                listing = (serve_listing(desktop_row("alpha", "aa12bc"))
                           + f"\n{section} (1):\n  " + DOT.join(fields))
                self.assert_listing_refuses(listing, reason="unrecognized_listing")

    def test_a_listing_with_other_sections_or_notes_is_refused(self):
        for line in (
            "Cloud and Remote Control sessions (1):",
            "Subagents (1):",
            "Teammates (1):",
            "Chats (1):",
            '<other-sessions nonce="0123456789abcdef" untrusted="true">',
            "No reachable agents.",
            "(the session list on this machine could not be read just now)",
            "… and 2 more sessions not shown",
        ):
            with self.subTest(line=line):
                listing = serve_listing(desktop_row("alpha", "aa12bc"), line)
                self.assert_listing_refuses(listing, reason="unrecognized_listing")

    def test_empty_listing_forms_and_a_mismatched_peer_total_are_refused(self):
        # A first line other than a positive peer heading is outside the profile.
        for listing, reason in (
            ("", "unrecognized_listing"), ("No reachable agents.", "unrecognized_listing"),
            (serve_listing(), "unrecognized_listing"),
            ("Peer sessions (0):\n" + desktop_row("alpha", "aa12bc"), "unrecognized_listing"),
            ({"listing": "Peer sessions (0):", "sections": [], "notes": []}, "listing_incomplete"),
            ({"listing": serve_listing(desktop_row("alpha", "aa12bc")), "sections": [],
              "notes": []}, "listing_incomplete"),
            (listing_object("Peer sessions (0):", rows=[]), "unrecognized_listing"),
            (serve_listing(desktop_row("alpha", "aa12bc")).replace("sessions (1)", "sessions (2)"),
             "listing_incomplete"),
        ):
            with self.subTest(listing=listing):
                self.assert_listing_refuses(listing, reason=reason)

    def test_a_repeated_row_refuses_even_with_a_matching_count(self):
        other = desktop_row("other", "bb34cd")
        self.assert_listing_refuses(serve_listing(desktop_row("alpha", "aa12bc"), other, other),
                                    reason="listing_incomplete")

    def test_a_later_duplicate_row_retains_the_earlier_skip(self):
        unreadable = desktop_row("other [draft]", "bb34cd")
        target = desktop_row("alpha", "aa12bc")
        self.assert_listing_refuses(serve_listing(unreadable, target, target),
                                    reason="listing_incomplete", unreadable_rows=1)

    def test_unpaired_surrogate_in_any_peer_refuses_listing(self):
        for suffix in ("\ud800", "\udc00"):
            with self.subTest(suffix=ascii(suffix)):
                self.assert_listing_refuses(serve_listing(
                    desktop_row("alpha", "aa12bc"), desktop_row("other" + suffix, "bb34cd"),
                ), reason="unrecognized_listing")

    def test_an_unrelated_301_character_peer_title_refuses_the_listing(self):
        self.assert_listing_refuses(serve_listing(
            desktop_row("alpha", "aa12bc"), desktop_row("x" * 301, "bb34cd"),
        ), reason="unrecognized_listing")

    def test_the_documented_listings_parse_and_address_each_example_row(self):
        reference = (SCRIPTS.parent / "references" / "claude-mcp-sender.md").read_text(
            encoding="utf-8")
        section = reference.split("## Find the named recipient", 1)[1]
        result_text = section.split("```json\n", 1)[1].split("\n```", 1)[0]
        serve_text = section.split("```text\n", 1)[1].split("\n```", 1)[0]
        documented = json.loads(result_text)
        # The documented text block is the documented object's listing.
        self.assertEqual(documented["listing"], serve_text)
        self.assertEqual(documented["sections"][0]["rows"], structured_rows(serve_text))
        expected = [
            {"name": name, "ref": ref, "section": "Peer sessions", "kind": "interactive",
             "local": True, "extra_text": False}
            for name, ref in (("Fixture Team · Receiver", "aa12bc"), ("Second Peer", "bb34cd"))
        ]
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        self.assertEqual(sender.decode_listing_result(result_text, expected[0]["name"]),
                         (serve_text, documented["sections"][0]["rows"]))
        self.assertEqual(list(sender.parse_listing(serve_text, expected[0]["name"])), expected)
        for row in expected:
            with self.subTest(name=row["name"]), self.name_consumer(
                    name=row["name"], pages=(serve_text,)) as (_, _, send, bookkeeping, calls, _):
                self.assertEqual(send()["reason"], "unverified_tool_result")
                self.assertEqual(calls()[-1]["arguments"]["to"], row["name"])
                record = bookkeeping("show", "send-1")
                self.assertEqual(record["state"], "unknown")
                bound = json.loads(record["attempts"][0]["observations"][1]["detail"])
                self.assertEqual(bound["row"], row)
                self.assertEqual(bound["to"], row["name"])
        with self.name_consumer(name=expected[0]["name"], pages=(RawText(result_text),)) as (
                _, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")

    def test_the_listing_parser_accepts_the_duration_formatter_units(self):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        examples = (
            ("Just Started", "a1b2c3", "idle", "0s"),
            ("Seconds", "d4e5f6", "busy", "12s"),
            ("Minutes", "c3d4e5", "idle", "5m"),
            ("Days", "b2c3d4", "busy", "2d"),
        )
        listing = serve_listing(*(desktop_row(name, ref, status=status, age=age)
                                    for name, ref, status, age in examples))
        self.assertEqual(list(sender.parse_listing(listing, examples[0][0])), [
            {"name": name, "ref": ref, "section": "Peer sessions", "kind": "interactive",
             "local": True, "extra_text": False}
            for name, ref, _, _ in examples
        ])

    def test_listing_grammar_mutations_are_self_consistency_checks(self):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        class ListingChild:
            def __init__(self, listing):
                self.listing = listing
                self.calls = []

            def start(self, _command):
                pass

            def send(self, request):
                self.request = request
                if request["method"] == "tools/call":
                    self.calls.append(request["params"]["name"])

            def reply(self, identity, *, strict=False):
                if self.request["id"] != identity:
                    raise AssertionError("The sender read a reply for a different request.")
                if self.request["method"] == "initialize":
                    return {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}
                if self.request["method"] == "tools/list":
                    return {"tools": [retained_destination_catalog()["tools"][0], LISTAGENTS_TOOL]}
                if self.calls[-1] == "ListAgents":
                    return {"content": [{"type": "text", "text": listing_text(self.listing)}]}
                return {"content": [{"type": "text", "text": "Synthetic tool reply."}]}

            def close(self):
                return {"started": True, "reaped": True, "exit_code": 0}

        # One target and a second peer exercise both row statuses. Independently
        # mutate safety-invariant parts of the literal fixture (heading, framing,
        # blank/foreign lines, duplicates, target identity and locality, and
        # unrelated row indentation/framing), while keeping cosmetic/unused-field
        # variations in explicit positive resilience checks below.
        lines = serve_listing(desktop_row("alpha", "aa12bc"), desktop_row(
            "other", "bb34cd", status="busy", age="3h")).split("\n")
        mutations = {}

        def replace_line(index, replacement, description):
            listing = "\n".join((*lines[:index], *replacement, *lines[index + 1:]))
            mutations.setdefault(listing, (index, description))

        for index, line in enumerate(lines):
            replace_line(index, (), "delete line")
            replace_line(index, (line, line), "duplicate line")
            for destination in range(len(lines)):
                reordered = lines.copy()
                reordered.insert(destination, reordered.pop(index))
                if reordered != lines:
                    mutations.setdefault("\n".join(reordered), (index, "move line", destination))
            if index == 0:
                for digits in re.finditer(r"[0-9]+", line):
                    changed = line[:digits.start()] + "9" * 4400 + line[digits.end():]
                    replace_line(index, (changed,), ("oversize digits", digits.start()))
                    changed = line[:digits.start()] + line[digits.end():]
                    replace_line(index, (changed,), ("delete digits", digits.start()))
                for mark in re.finditer(r"[\[\]():;.—]", line):
                    changed = line[:mark.start()] + line[mark.end():]
                    replace_line(index, (changed,), ("delete punctuation", mark.start()))
                for word in re.finditer(r"[A-Za-z]+", line):
                    for length in range(len(word[0])):
                        changed = line[:word.start() + length] + line[word.end():]
                        replace_line(index, (changed,), ("keyword prefix", word[0], length))
            else:
                # Row framing/indentation mutations refuse on every row.
                for prefix in (line[1:], line[2:], line.replace("  ", "   ", 1)):
                    replace_line(index, (prefix,), "alter row indentation")
                if index == 1:
                    # Target row identity & local-peer markers (`[ref]`,
                    # `interactive`, `Claude Desktop session`) must refuse.
                    for mark in re.finditer(r"[\[\]]|  ·  ", line):
                        changed = line[:mark.start()] + line[mark.end():]
                        replace_line(index, (changed,), ("target punctuation", mark.start()))
                    fields = line.split(DOT)
                    for field in (0, 1, 3):
                        changed = DOT.join(fields[:field] + fields[field + 1:])
                        replace_line(index, (changed,), ("delete target field", field))
                    for keyword in ("interactive", "Claude", "Desktop", "session"):
                        match = re.search(rf"\b{keyword}\b", line)
                        for length in range(len(keyword)):
                            changed = line[:match.start() + length] + line[match.end():]
                            replace_line(index, (changed,), ("target keyword", keyword, length))
                    replace_line(index, (re.sub(r" \[.+?\]", "", line, count=1),),
                                 "delete target ref")
                    replace_line(index, (re.sub(r"^  [^[]+", "  ", line),),
                                 "delete target name")
        for index in range(len(lines) + 1):
            mutations["\n".join((*lines[:index], "Foreign line.", *lines[index:]))] = (
                index, "add foreign line")
            mutations["\n".join((*lines[:index], "", *lines[index:]))] = (index, "add blank line")
        # Peer row order carries no meaning.
        del mutations["\n".join((lines[0], lines[2], lines[1]))]
        # Both leave a row that no longer carries the target's name, so it is skipped:
        # the bare `[aa12bc]`, and `alpha aa12bc]` once its opening bracket is gone.
        skipped_targets = {
            (1, "delete target name"), (1, ("target punctuation", lines[1].index("["))),
        }
        cases = [
            (listing, description, 1 if description in skipped_targets else 0, False)
            for listing, description in mutations.items()
        ]
        skipped = desktop_row("other [draft]", "bb34cd")
        odd_other = "  " + DOT.join(("other [bb34cd]", "bg", "busy", "started 3h ago"))
        no_status_alpha = "  " + DOT.join((
            "alpha [aa12bc]", "interactive", "Claude Desktop session", "started 8h ago",
        ))
        cases.extend((
            (serve_listing(lines[1], skipped), "unrelated unreadable label", 1, True),
            (serve_listing(lines[1], odd_other), "unrelated odd row", 1, True),
            (serve_listing(desktop_row("alpha", "aa12bc", age="2w"), lines[2]),
             "extended trailing age unit", 0, True),
            (serve_listing(desktop_row("alpha", "aa12bc", status="starting"), lines[2]),
             "new non-empty status token", 0, True),
            (listing_object(
                serve_listing(no_status_alpha, lines[2]),
                rows=[
                    {"name": "alpha", "ref": "aa12bc", "type": "interactive"},
                    {"name": "other", "ref": "bb34cd", "type": "interactive", "status": "busy"},
                ],
            ), "missing status 4-segment layout", 0, True),
            (serve_listing(skipped, "Foreign line."), "unknown line after skip", 1, False),
            (serve_listing(skipped).replace("Peer sessions (1):", "Peer sessions (2):"),
             "count mismatch after skip", 1, False),
        ))

        with self.name_consumer(name="alpha") as (_, request, _, _, _, trace):
            store = trace.parent / "mailbox.sqlite3"
            request_path = trace.parent / "mutation.json"
            initialized_store = store.read_bytes()
            request_path.write_text(json.dumps(request), encoding="utf-8")
            for listing, description, expected_skips, sends in cases:
                with self.subTest(case=description):
                    store.write_bytes(initialized_store)
                    child = ListingChild(listing)
                    output = io.StringIO()
                    with redirect_stdout(output), patch.object(
                            sender, "StdioMcpChild", return_value=child), patch.object(sys, "argv", [
                                "claude_mcp_sender.py", "--store", str(store),
                                "--request", str(request_path)]):
                        self.assertEqual(sender.main(), 0)
                    result = json.loads(output.getvalue())
                    self.assertEqual(result["unreadable_rows"], expected_skips)
                    mailbox = sender.Mailbox(store)
                    try:
                        record = mailbox.get(request["message_id"])
                    finally:
                        mailbox.close()
                    observations = record["attempts"][0]["observations"]
                    kinds = [item["kind"] for item in observations]
                    if sends:
                        self.assertEqual(child.calls, ["ListAgents", "SendMessage"])
                        self.assertEqual(result["peer_input"], "possible_submission")
                        self.assertEqual(record["state"], "unknown")
                        self.assertEqual(kinds, ["unknown", "unknown", "unknown"])
                        evidence = json.loads(observations[1]["detail"])
                        self.assertEqual(evidence["to"], "alpha")
                    else:
                        self.assertEqual(child.calls, ["ListAgents"])
                        self.assertEqual(result["peer_input"], "not_attempted")
                        self.assertIn(result["reason"], {
                            "unrecognized_listing", "listing_incomplete",
                            "no_matching_local_row",
                        })
                        self.assertEqual(record["state"], "refused")
                        self.assertEqual(kinds, ["unknown", "refused", "not_delivered"])
                        evidence = json.loads(observations[-1]["detail"])
                    self.assertEqual(evidence["unreadable_rows"], expected_skips)

    def test_a_name_the_profile_cannot_address_is_refused_before_any_claim(self):
        for name in ("left" + DOT + "right", "(draft) review", "No reachable agents.", "<alpha",
                     "alpha\tpeer", "alpha\u2028peer", "alpha\0peer", "", " ", None,
                     "alpha\ud800", "alpha\udc00"):
            recipient = name if isinstance(name, str) and name.strip() else "fixture"
            with self.subTest(name=name), self.name_consumer(name=name, recipient_thread=recipient) as (
                    _, request, send, bookkeeping, calls, trace):
                request["evidence_ref"] = f"claude-name:{name}"
                result = send()
                self.assertEqual(result["reason"], "invalid_name")
                self.assertEqual(result["path"], "name")
                self.assertFalse(result["claimed"])
                self.assertFalse(result["owned_child"]["started"])
                self.assertFalse(trace.exists())
                retained = bookkeeping("show", "send-1")
                self.assertEqual(retained["state"], "planned")
                self.assertEqual(retained["attempts"], [])

    def test_a_supplementary_character_in_a_name_remains_addressable(self):
        name = "alpha \U0001f680"
        listing = serve_listing(desktop_row(name, "aa12bc"))
        with self.name_consumer(name=name, pages=(listing,)) as (_, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], name)

    def test_the_sender_reference_points_its_child_end_at_the_wake_decision(self):
        # Where the reference says no process remains for a later notice, it must not
        # read as saying that no wake is intended.
        reference = (SCRIPTS.parent / "references" / "claude-mcp-sender.md").read_text(
            encoding="utf-8")
        paragraph = next(part for part in reference.split("\n\n")
                         if "has no process to reach" in part)
        self.assertIn("2026-11-19 decision", paragraph)
        self.assertIn("(../SKILL.md)", paragraph)

    def test_a_listing_that_fails_records_a_refusal_without_a_send(self):
        # The child fails on the listing call, so no SendMessage could be written.
        with self.name_consumer(pages=()) as (_, request, send, bookkeeping, calls, _t):
            detail = self.assert_refused_without_send(send(), "listing_failed", calls, bookkeeping)
            self.assertIn("stdout_eof", detail)

    def test_reply_read_oserror_preserves_the_boundary_between_listing_and_send(self):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        reply = sender.StdioMcpChild.reply
        for failed_id in (3, 4):
            with self.subTest(reply_id=failed_id), self.name_consumer() as (
                    _, request, send, bookkeeping, calls, trace):
                store = trace.parent / "mailbox.sqlite3"
                request_path = trace.parent / "request.json"
                request_path.write_text(json.dumps(request), encoding="utf-8")

                def read_reply(child, identity, *, strict=False):
                    if identity == failed_id:
                        raise OSError("Synthetic read failure with private details")
                    return reply(child, identity, strict=strict)

                output = io.StringIO()
                with redirect_stdout(output), patch.object(sender.StdioMcpChild, "reply", read_reply), \
                        patch.object(sys, "argv", ["claude_mcp_sender.py", "--store", str(store),
                                                  "--request", str(request_path)]):
                    self.assertEqual(sender.main(), 0)
                result = json.loads(output.getvalue())
                if failed_id == 3:
                    detail = self.assert_refused_without_send(result, "listing_failed", calls, bookkeeping)
                    self.assertIn("reply_read_failed", detail)
                    self.assertNotIn("private details", detail)
                    self.assertEqual([call["name"] for call in calls()], ["ListAgents"])
                else:
                    self.assertEqual(result["stage"], "call")
                    self.assertEqual(result["reason"], "local_or_protocol_failure")
                    self.assertEqual(result["peer_input"], "possible_submission")
                    retained = bookkeeping("show", "send-1")
                    self.assertEqual(retained["state"], "unknown")
                    attempt, = retained["attempts"]
                    self.assertEqual(attempt["submission"], "unknown")
                    self.assertEqual([o["kind"] for o in attempt["observations"]], ["unknown"] * 2)
                    request.update(attempt_id="send-1/attempt/2", after_attempt="send-1/attempt/1",
                                   decision_ref="synthetic://decision/again")
                    self.assertEqual(send()["reason"], "claim_not_acquired")
                    self.assertEqual(bookkeeping("show", "send-1"), retained)
                    self.assertEqual([call["name"] for call in calls()], ["ListAgents", "SendMessage"])

    # The `claude mcp serve` layout: a heading and rows, with no caller line,
    # blank line, or footer, inside the JSON listing object.
    SERVE_ROWS = (
        desktop_row("Example Peer A", "a1b2c3", age="5h"),
        desktop_row("Example Peer B", "d4e5f6", status="waiting", age="2h"),
        desktop_row("Example Peer C", "0a1b2c", status="busy", age="7m"),
    )

    def test_the_serve_layout_sends_once_to_the_matching_peer(self):
        for name, ref in (("Example Peer A", "a1b2c3"), ("Example Peer B", "d4e5f6")):
            with self.subTest(name=name), self.name_consumer(
                    name=name, pages=(serve_listing(*self.SERVE_ROWS),)) as (
                    _, _, send, bookkeeping, calls, trace):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["peer_input"], "possible_submission")
                self.assertEqual(result["unreadable_rows"], 0)
                made = calls()
                self.assertEqual([call["name"] for call in made], ["ListAgents", "SendMessage"])
                self.assertEqual(made[1]["arguments"]["to"], name)
                records = [json.loads(line) for line in trace.read_text().splitlines()]
                self.assertEqual(len([r for r in records if "sendmessage_frame_bytes" in r]), 1)
                retained = bookkeeping("show", "send-1")
                self.assertEqual(retained["state"], "unknown")
                bound = json.loads(retained["attempts"][0]["observations"][1]["detail"])
                self.assertEqual(bound["to"], name)
                self.assertEqual(bound["row"], {"name": name, "ref": ref,
                                                "section": "Peer sessions",
                                                "kind": "interactive", "local": True,
                                                "extra_text": False})

    def test_the_serve_layout_names_no_caller_to_refuse_as_self(self):
        # With no caller line there is no caller name or reference to compare.
        rows = (desktop_row("Fixture Origin", "ab12ef"), desktop_row("alpha", "aa12bc"))
        with self.name_consumer(name="Fixture Origin", pages=(serve_listing(*rows),)) as (
                _, _, send, _, calls, _):
            self.assertEqual(send()["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "Fixture Origin")
        with self.name_consumer(name="alpha", selection={"ref": "ab12ef"},
                                pages=(serve_listing(*rows),)) as (_, _, send, bookkeeping, calls, _):
            result = send()
            self.assert_refused_without_send(result, "selection_not_in_listing", calls, bookkeeping)
            self.assertEqual(result["candidates"], [
                {"name": "alpha", "ref": "aa12bc", "kind": "interactive", "local": True}])




    def test_a_serve_layout_count_that_differs_from_its_rows_refuses(self):
        rows = self.SERVE_ROWS
        text = serve_listing(*rows)
        for page in (
            text.replace("Peer sessions (3):", "Peer sessions (2):"),
            listing_object(text, total=4),
            listing_object(text, rows=structured_rows(text)[:2], total=2),
        ):
            with self.subTest(page=page):
                self.assert_listing_refuses(page, reason="listing_incomplete")



    def test_an_unrecognized_serve_layout_row_or_heading_refuses(self):
        alpha = desktop_row("alpha", "aa12bc")
        for page in (
            serve_listing(alpha) + "\nChats (1):",
            serve_listing(alpha) + "\n" + FOOTER,
            # A first line that is no peer heading is outside the profile.
            serve_listing(alpha).replace("Peer sessions", "Peer Sessions"),
            "Chats (1):\n" + alpha,
        ):
            with self.subTest(page=page):
                self.assert_listing_refuses(page, reason="unrecognized_listing")

    def test_a_shell_status_row_is_an_ordinary_peer(self):
        # Claude Code 2.1.330-2.1.332 list an idle session with an unfinished
        # background shell task as `shell`.
        alpha = desktop_row("alpha", "aa12bc")
        shell = desktop_row("other", "bb34cd", status="shell")
        for name, rows in (("alpha", (alpha, shell)), ("other", (alpha, shell))):
            with self.subTest(name=name), self.name_consumer(
                    name=name, pages=(serve_listing(*rows),)) as (
                    _, _, send, bookkeeping, calls, trace):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], 0)
                made = calls()
                self.assertEqual([call["name"] for call in made], ["ListAgents", "SendMessage"])
                self.assertEqual(made[1]["arguments"]["to"], name)
                records = [json.loads(line) for line in trace.read_text().splitlines()]
                self.assertEqual(len([r for r in records if "sendmessage_frame_bytes" in r]), 1)
                bound = json.loads(
                    bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"])
                self.assertEqual(bound["row"]["name"], name)

    def test_an_extra_trailing_serve_layout_line_refuses(self):
        alpha = desktop_row("alpha", "aa12bc")
        for extra in ("… and 2 more sessions not shown",
                      '(… 2 more not shown — call again with cursor="1234abcd" for the next page)'):
            with self.subTest(extra=extra):
                self.assert_listing_refuses(serve_listing(alpha) + "\n" + extra,
                                            reason="unrecognized_listing")

    def test_a_blank_serve_layout_line_refuses(self):
        alpha = desktop_row("alpha", "aa12bc")
        for page in (serve_listing(alpha) + "\n", serve_listing(alpha) + "\n\n",
                     serve_listing(alpha) + "\n\n" + FOOTER,
                     "Peer sessions (1):\n\n" + alpha):
            with self.subTest(page=page):
                self.assert_listing_refuses(page, reason="listing_incomplete")
        # The heading is checked before blank lines, so a blank first line is no heading.
        page = "\n" + serve_listing(alpha)
        with self.subTest(page=page):
            self.assert_listing_refuses(page, reason="unrecognized_listing")
        # Only an empty line is blank; a whitespace-only line is outside the row form.
        bravo = desktop_row("bravo", "bb34cd")
        for page in ("Peer sessions (1):\n" + alpha + "\n  ",
                     "\n".join(("Peer sessions (2):", alpha, "   ", bravo))):
            with self.subTest(page=page):
                self.assert_listing_refuses(page, reason="unrecognized_listing")


    def test_the_in_session_layout_inside_the_listing_object_refuses(self):
        # No production consumer reads an agent's own in-session listing.
        alpha = desktop_row("alpha", "aa12bc")
        for page, name, selection in (
            (in_session_listing(alpha), "alpha", None),
            (in_session_listing(alpha), "alpha", {"ref": "aa12bc"}),
            (in_session_listing(desktop_row("Fixture Origin", "aa12bc")), "Fixture Origin", None),
            ("\n".join((CALLER, serve_listing(alpha))), "alpha", None),
        ):
            with self.subTest(page=page, name=name, selection=selection):
                self.assert_listing_refuses(page, name=name, selection=selection,
                                            reason="unrecognized_listing")

    def test_outer_listing_reply_refuses_duplicate_json_before_send(self):
        result = {"content": [{"type": "text", "text": json.dumps(listing_object(serve_listing(desktop_row("alpha", "aa12bc"))))}]}
        ordinary = json.dumps({"jsonrpc": "2.0", "id": 3, "result": result})
        for raw in (ordinary.replace('"id": 3, ', '"id": 4, "id": 3, ', 1),
                    ordinary.replace('"result": ', '"result": {}, "result": ', 1),
                    ordinary.replace('"result": {', '"result": {"_meta": {"score": NaN}, ', 1)):
            with self.subTest(raw=raw):
                self.assert_listing_refuses(RawOuterReply(raw), reason="listing_failed")

    def test_a_listing_result_outside_the_text_profile_refuses(self):
        # The first two hold a good listing, so a send would follow if the result
        # around it were not judged. Nesting too deep to decode is a refusal too,
        # not an uncertain send that would block a later attempt.
        item = {"type": "text", "text": json.dumps(
            listing_object(serve_listing(desktop_row("alpha", "aa12bc"))))}
        too_deep = "[" * 100000 + "]" * 100000

        def reply(result):
            return RawOuterReply(f'{{"jsonrpc": "2.0", "id": 3, "result": {result}}}')

        for case, page, reason in (
            ("flagged as an error", reply(json.dumps({"content": [item], "isError": True})),
             "listing_error"),
            ("two text items", reply(json.dumps({"content": [item, item]})),
             "unsupported_listing_result"),
            ("a text item nested too deeply", RawText(too_deep), "unsupported_listing_result"),
            ("a reply nested too deeply", reply(too_deep), "listing_failed"),
        ):
            with self.subTest(case=case):
                self.assert_listing_refuses(page, reason=reason, stdout_bytes=1048576)

    def test_a_listing_without_the_observed_json_object_refuses(self):
        text = serve_listing(desktop_row("alpha", "aa12bc"))
        good = listing_object(text)
        duplicate = json.dumps(good)[:-1] + ', "notes": []}'
        pair = serve_listing(desktop_row("alpha", "aa12bc"), desktop_row("beta", "bb34cd"))
        for page, reason in (
            (listing_object(pair, rows=structured_rows(pair)[::-1]), "listing_incomplete"),
            (RawText(text), "unsupported_listing_result"),
            (RawText(in_session_listing(desktop_row("alpha", "aa12bc"))),
             "unsupported_listing_result"),
            (RawText(json.dumps(text)), "unsupported_listing_result"),
            (RawText(json.dumps([good])), "unsupported_listing_result"),
            (RawText(duplicate), "unsupported_listing_result"),
            (RawText(json.dumps(good) + "\n" + json.dumps(good)), "unsupported_listing_result"),
            (RawText(json.dumps(good).replace('"total": 1', '"total": NaN')),
             "unsupported_listing_result"),
            ({"listing": text}, "unsupported_listing_result"),
            ({**good, "cursor": "1234abcd"}, "listing_incomplete"),
            ({**good, "listing": [text]}, "unsupported_listing_result"),
            ({**good, "notes": None}, "unsupported_listing_result"),
            ({**good, "nobodyListed": 123}, "unsupported_listing_result"),
            (listing_object(text, total="1"), "unsupported_listing_result"),
            (listing_object(text, total=True), "unsupported_listing_result"),
            (listing_object(text, total=1.0), "unsupported_listing_result"),
            (listing_object(text, total=-1), "unsupported_listing_result"),
            ({**good, "sections": [{**good["sections"][0], "source": 123}]},
             "unsupported_listing_result"),
            ({**good, "sections": [{**good["sections"][0], "source": None}]},
             "unsupported_listing_result"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "ref": 123}]),
             "unsupported_listing_result"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "type": 123}]),
             "unsupported_listing_result"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "status": 123}]),
             "unsupported_listing_result"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "ref": None}]),
             "unrecognized_listing"),
            ({**good, "sections": [{**good["sections"][0], "cursor": "x"}]},
             "listing_incomplete"),
            ({**good, "sections": [{**good["sections"][0], "notes": ["one session hidden"]}]},
             "listing_incomplete"),
            (listing_object(text, notes=["… and 2 more sessions not shown"]), "listing_incomplete"),
            (listing_object(text, notes=[{}]), "listing_incomplete"),
            (listing_object(text, kind="chats"), "unrecognized_listing"),
            ({**good, "sections": good["sections"] * 2}, "unrecognized_listing"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "status": "busy"}]),
             "listing_incomplete"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "ref": "bb34cd"}]),
             "listing_incomplete"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "name": "beta"}]),
             "listing_incomplete"),
            (listing_object(text, rows=[{**structured_rows(text)[0], "type": "bg"}]),
             "listing_incomplete"),
        ):
            with self.subTest(page=page, reason=reason):
                self.assert_listing_refuses(page, reason=reason)

    def test_section_source_peers_and_legacy_layout_send_while_non_peers_refuse(self):
        text = serve_listing(
            desktop_row("alpha", "aa12bc", status="idle"),
            desktop_row("other", "bb34cd", status="shell"),
        )
        legacy = listing_object(text)
        with_source = {
            **legacy,
            "sections": [{**legacy["sections"][0], "source": "peers"}],
        }
        for label, payload in (("legacy_no_source", legacy), ("source_peers", with_source)):
            with self.subTest(label=label), self.name_consumer(
                    name="alpha", pages=(payload,)) as (_, _, send, bookkeeping, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], 0)
                self.assertEqual(result["ignored_fields"], [])
                self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
                bound = json.loads(
                    bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"])
                self.assertEqual(bound["ignored_fields"], [])
        for bad_source in ("cloud", "remote", "remote-control", "account", ""):
            payload = {
                **legacy,
                "sections": [{**legacy["sections"][0], "source": bad_source}],
            }
            with self.subTest(source=bad_source):
                detail = self.assert_listing_refuses(payload, reason="unrecognized_listing")
                self.assertIn("source", detail)

    def test_former_name_outside_first_field_refuses_in_all_positions(self):
        alpha = desktop_row("alpha", "aa12bc")
        beta = desktop_row("beta", "bb34cd")
        # Another row refuses when its `says it was <name> until <age> ago` phrase or its
        # changed-name key gives the requested name or a cut-short beginning of it.
        middle_row = "  " + DOT.join((
            "beta [bb34cd]", "says it was alpha until 1m ago", "interactive", "idle",
            "Claude Desktop session", "started 5m ago",
        ))
        trailing_row = beta + DOT + "says it was alpha until 1m ago"
        cut_middle_ellipsis = "  " + DOT.join((
            "beta [bb34cd]", "says it was alp… until 1m ago", "interactive", "idle",
            "Claude Desktop session", "started 5m ago",
        ))
        cut_trailing_dots = beta + DOT + "says it was alp... until 1m ago"
        cut_empty_prefix = beta + DOT + "says it was … until 1m ago"
        pair_text = serve_listing(alpha, beta)
        pair_rows = structured_rows(pair_text)
        structured_cases = (
            ("structured_former_name", listing_object(
                pair_text, rows=[pair_rows[0], {**pair_rows[1], "formerName": "alpha"}]),
             "formerName"),
            ("structured_nested_value", listing_object(
                pair_text, rows=[pair_rows[0], {**pair_rows[1], "meta": {"old": ["alpha"]}}]),
             "meta"),
            ("structured_cut_short_ellipsis", listing_object(
                pair_text, rows=[pair_rows[0], {**pair_rows[1], "formerName": "alp…"}]),
             "formerName"),
            ("structured_cut_short_dots", listing_object(
                pair_text, rows=[pair_rows[0], {**pair_rows[1], "formerName": "alp..."}]),
             "formerName"),
        )
        for label, listing in (
            ("middle_field", serve_listing(alpha, middle_row)),
            ("trailing_field", serve_listing(alpha, trailing_row)),
            ("cut_middle_ellipsis", serve_listing(alpha, cut_middle_ellipsis)),
            ("cut_trailing_dots", serve_listing(alpha, cut_trailing_dots)),
            ("cut_empty_prefix", serve_listing(alpha, cut_empty_prefix)),
        ):
            with self.subTest(case=label):
                self.assert_listing_refuses(listing, reason="unrecognized_listing")
        for label, payload, field_name in structured_cases:
            with self.subTest(case=label):
                detail = self.assert_listing_refuses(payload, reason="unrecognized_listing")
                self.assertIn(field_name, detail)

    def test_a_former_name_phrase_on_another_row_refuses_only_for_the_requested_name(self):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        for name, former, sends in (
            ("alpha", "alpha", False),
            ("alpha", "alpha [bb34cd] until 1m ago", False),
            ("alpha", "alp…", False),
            # The cut can fall inside the ending, after the whole name.
            ("alpha", "alpha until 1…", False),
            ("alpha", "alpha unt…", False),
            ("alpha", "zeta until 1m ago", True),
            ("alpha", "zeta… until 1m ago", True),
            ("alpha", "zeta…", True),
            ("alpha", "alphabet until 1m ago", True),
            # A name can itself contain " until ".
            ("wait until noon", "wait until noon until 1m ago", False),
            ("wait until noon", "wait until noon", False),
            ("wait", "wait until noon until 1m ago", True),
        ):
            listing = serve_listing(desktop_row(name, "aa12bc"),
                                    desktop_row("beta", "bb34cd") + DOT + "says it was " + former)
            with self.subTest(name=name, former=former), self.in_process_listing_runner(
                    sender, name=name) as run:
                result, _, calls = run(listing)
                if sends:
                    self.assertEqual(result["reason"], "unverified_tool_result")
                    self.assertEqual(calls[-1]["arguments"]["to"], name)
                else:
                    self.assertEqual(result["reason"], "unrecognized_listing")
                    self.assertEqual([call["name"] for call in calls], ["ListAgents"])

    def test_target_row_former_name_field_refuses_in_trailing_and_structured_forms(self):
        alpha = desktop_row("alpha", "aa12bc")
        beta = desktop_row("beta", "bb34cd")
        with self.subTest(trailing="says it was beta"):
            self.assert_listing_refuses(
                serve_listing(alpha + DOT + "says it was beta", beta),
                reason="unrecognized_listing",
            )
        pair_text = serve_listing(alpha, beta)
        pair_rows = structured_rows(pair_text)
        for key in ("formerName", "formerlyKnownAs", "previousTitle", "renamedFrom", "alias"):
            with self.subTest(target_key=key):
                detail = self.assert_listing_refuses(
                    listing_object(pair_text, rows=[{**pair_rows[0], key: "beta"}, pair_rows[1]]),
                    reason="unrecognized_listing",
                )
                self.assertIn(key, detail)
            with self.subTest(target_empty_key=key), self.name_consumer(
                    name="alpha", pages=(listing_object(
                        pair_text, rows=[{**pair_rows[0], key: ""}, pair_rows[1]]),)) as (
                    _, _, send, _, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["ignored_fields"], [key])
                self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")

    def test_unfamiliar_completeness_fields_refuse_when_non_empty_and_send_when_empty(self):
        text = serve_listing(desktop_row("alpha", "aa12bc"))
        good = listing_object(text)
        non_empty_cases = (
            ("omittedCount", 3),
            ("nextPageToken", "x"),
            ("hasMoreSessions", True),
            ("next_cursor", "abc"),
            ("is-truncated", True),
            ("warnings", ["partial"]),
            ("errors", {"read": 1}),
        )
        for key, value in non_empty_cases:
            with self.subTest(scope="top", key=key):
                detail = self.assert_listing_refuses({**good, key: value},
                                                     reason="listing_incomplete")
                self.assertIn(key, detail)
            with self.subTest(scope="section", key=key):
                payload = {**good, "sections": [{**good["sections"][0], key: value}]}
                detail = self.assert_listing_refuses(payload, reason="listing_incomplete")
                self.assertIn(key, detail)
        for key in ("omittedCount", "nextPageToken", "hasMoreSessions"):
            for empty_value in (None, False, 0, "", [], {}):
                with self.subTest(key=key, empty=repr(empty_value)), self.name_consumer(
                        name="alpha", pages=({**good, key: empty_value},)) as (
                        _, _, send, bookkeeping, calls, _):
                    result = send()
                    self.assertEqual(result["reason"], "unverified_tool_result")
                    self.assertEqual(result["ignored_fields"], [key])
                    self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
                    bound = json.loads(
                        bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"])
                    self.assertEqual(bound["ignored_fields"], [key])

    def test_benign_unfamiliar_fields_send_and_record_only_names_bounded(self):
        text = serve_listing(desktop_row("alpha", "aa12bc"))
        good = listing_object(text)
        secret_version = "2.1.358-private-build-tag"
        secret_generated = "2026-12-31T08:00:00Z-private-stamp"
        secret_section = "/private/path/Secret Section Heading"
        secret_cwd = "/private/home/secret-project"
        payload = {
            **good,
            "version": secret_version,
            "generatedAt": secret_generated,
            "page": 1,
            "sections": [{
                **good["sections"][0],
                "source": "peers",
                "sectionLabel": secret_section,
                "rows": [{
                    **good["sections"][0]["rows"][0],
                    "id": "row-id-secret",
                    "cwd": secret_cwd,
                    "startedAt": "2026-12-31T07:00:00Z",
                    "model": "synthetic-model",
                }],
            }],
        }
        with self.name_consumer(name="alpha", pages=(payload,)) as (
                _, _, send, bookkeeping, calls, _):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
            expected_names = [
                "generatedAt", "page", "version", "sectionLabel",
                "cwd", "id", "model", "startedAt",
            ]
            self.assertEqual(result["ignored_fields"], expected_names)
            serialized_result = json.dumps(result)
            bound_raw = bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"]
            bound = json.loads(bound_raw)
            self.assertEqual(bound["ignored_fields"], expected_names)
            for secret in (secret_version, secret_generated, secret_section,
                           secret_cwd, "row-id-secret", "synthetic-model"):
                self.assertNotIn(secret, serialized_result)
                self.assertNotIn(secret, bound_raw)

        # Count and name length are capped even when many long unfamiliar keys appear.
        long_key = "customField" + "X" * 80
        many_keys = {f"extraField{i:02d}": f"secret-{i}" for i in range(40)}
        capped_payload = {**good, long_key: "secret-long", **many_keys}
        with self.name_consumer(name="alpha", pages=(capped_payload,)) as (
                _, _, send, bookkeeping, calls, _):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(len(result["ignored_fields"]), 32)
            self.assertTrue(all(len(name) <= 64 for name in result["ignored_fields"]))
            self.assertIn(long_key[:61] + "...", result["ignored_fields"])
            self.assertNotIn("secret-long", json.dumps(result))
            bound_raw = bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"]
            self.assertEqual(json.loads(bound_raw)["ignored_fields"], result["ignored_fields"])
            self.assertNotIn("secret-long", bound_raw)

    def test_place_and_local_fields_refuse_on_target_scope_but_send_on_unrelated_row(self):
        pair_text = serve_listing(
            desktop_row("alpha", "aa12bc"), desktop_row("beta", "bb34cd"),
        )
        pair_good = listing_object(pair_text)
        alpha_row, beta_row = pair_good["sections"][0]["rows"]
        # Target row with unfamiliar place key or whole-value place word refuses.
        for key, value in (
            ("hostName", "remote-box-1"),
            ("remote", True),
            ("cloudRegion", "us-west"),
            ("machineId", "machine-2"),
            ("deviceName", "laptop"),
            ("accountId", "acct-9"),
            ("kind", "cloud"),
        ):
            payload = listing_object(pair_text, rows=[{**alpha_row, key: value}, beta_row])
            with self.subTest(target_key=key):
                detail = self.assert_listing_refuses(payload, reason="unrecognized_listing")
                self.assertIn(key, detail)
                if isinstance(value, str) and value != "cloud":
                    self.assertNotIn(value, detail)
        # Top-level and section place keys also refuse.
        for key, value in (("hostName", "remote-box-1"), ("cloud", True)):
            with self.subTest(top_key=key):
                detail = self.assert_listing_refuses(
                    {**pair_good, key: value}, reason="unrecognized_listing")
                self.assertIn(key, detail)
            with self.subTest(section_key=key):
                payload = {**pair_good, "sections": [{**pair_good["sections"][0], key: value}]}
                detail = self.assert_listing_refuses(payload, reason="unrecognized_listing")
                self.assertIn(key, detail)
        # Target row unfamiliar text status token equal to one place word refuses.
        for bad_status in ("remote", "cloud"):
            with self.subTest(target_status=bad_status):
                self.assert_listing_refuses(
                    serve_listing(desktop_row("alpha", "aa12bc", status=bad_status)),
                    reason="unrecognized_listing",
                )
        # Same `hostName` key on an unrelated row sends cleanly and records only its name.
        unrelated_payload = listing_object(
            pair_text, rows=[alpha_row, {**beta_row, "hostName": "unrelated-box-9"}],
        )
        with self.name_consumer(name="alpha", pages=(unrelated_payload,)) as (
                _, _, send, bookkeeping, calls, _):
            result = send()
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["unreadable_rows"], 0)
            self.assertEqual(result["ignored_fields"], ["hostName"])
            self.assertNotIn("unrelated-box-9", json.dumps(result))
            self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")
            bound_raw = bookkeeping("show", "send-1")["attempts"][0]["observations"][1]["detail"]
            self.assertEqual(json.loads(bound_raw)["ignored_fields"], ["hostName"])
            self.assertNotIn("unrelated-box-9", bound_raw)

    def test_missing_status_and_odd_row_traps(self):
        alpha_normal = desktop_row("alpha", "aa12bc")
        alpha_4seg = "  " + DOT.join((
            "alpha [aa12bc]", "interactive", "Claude Desktop session", "started 5m ago",
        ))
        alpha_5seg_unknown = desktop_row("alpha", "aa12bc", status="unknown")
        other_4seg = "  " + DOT.join((
            "other [bb34cd]", "interactive", "Claude Desktop session", "started 5m ago",
        ))
        other_5seg_unknown = desktop_row("other", "bb34cd", status="unknown")
        other_unfamiliar = "  " + DOT.join(("other [bb34cd]", "interactive", "started 5m ago"))

        # Unrelated row missing status in 4-seg, 5-seg unknown, and unfamiliar layout.
        for label, other_line, s_other, expected_skips in (
            ("unrelated_4seg_absent", other_4seg,
             {"name": "other", "ref": "bb34cd", "type": "interactive"}, 0),
            ("unrelated_4seg_null", other_4seg,
             {"name": "other", "ref": "bb34cd", "type": "interactive", "status": None}, 0),
            ("unrelated_5seg_unknown", other_5seg_unknown,
             {"name": "other", "ref": "bb34cd", "type": "interactive"}, 0),
            ("unrelated_unfamiliar_layout", other_unfamiliar,
             {"name": "other", "ref": "bb34cd", "type": "interactive"}, 1),
        ):
            payload = listing_object(
                serve_listing(alpha_normal, other_line),
                rows=[
                    {"name": "alpha", "ref": "aa12bc", "type": "interactive", "status": "idle"},
                    s_other,
                ],
            )
            with self.subTest(case=label), self.name_consumer(
                    name="alpha", pages=(payload,)) as (_, _, send, _, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], expected_skips)
                self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")

        # Target row missing status in 4-seg and 5-seg unknown sends cleanly.
        for label, alpha_line, s_alpha in (
            ("target_4seg_absent", alpha_4seg,
             {"name": "alpha", "ref": "aa12bc", "type": "interactive"}),
            ("target_4seg_null", alpha_4seg,
             {"name": "alpha", "ref": "aa12bc", "type": "interactive", "status": None}),
            ("target_5seg_unknown", alpha_5seg_unknown,
             {"name": "alpha", "ref": "aa12bc", "type": "interactive"}),
        ):
            payload = listing_object(serve_listing(alpha_line), rows=[s_alpha])
            with self.subTest(case=label), self.name_consumer(
                    name="alpha", pages=(payload,)) as (_, _, send, _, calls, _):
                result = send()
                self.assertEqual(result["reason"], "unverified_tool_result")
                self.assertEqual(result["unreadable_rows"], 0)
                self.assertEqual(calls()[-1]["arguments"]["to"], "alpha")

        # Target row missing status with unfamiliar text layout refuses.
        target_unfamiliar = "  " + DOT.join(("alpha [aa12bc]", "interactive", "started 5m ago"))
        self.assert_listing_refuses(
            listing_object(
                serve_listing(target_unfamiliar),
                rows=[{"name": "alpha", "ref": "aa12bc", "type": "interactive"}],
            ),
            reason="unrecognized_listing",
        )

        # Mismatched odd-row name refuses as listing_incomplete.
        mismatched_odd = listing_object(
            serve_listing(alpha_normal, other_unfamiliar),
            rows=[
                {"name": "alpha", "ref": "aa12bc", "type": "interactive", "status": "idle"},
                {"name": "different", "ref": "bb34cd", "type": "interactive"},
            ],
        )
        self.assert_listing_refuses(mismatched_odd, reason="listing_incomplete")

    def test_nobody_listed_empty_listing_and_negative_traps(self):
        # Verified 2.1.353+ empty listing classifies directly as no_matching_local_row.
        clean_empty = {
            "listing": "No reachable agents.",
            "sections": [],
            "notes": [],
            "nobodyListed": "No reachable agents.",
        }
        empty_section = {
            "listing": "No reachable agents.",
            "sections": [{"kind": "sessions", "source": "peers", "total": 0, "rows": []}],
            "notes": [],
            "nobodyListed": "No reachable agents.",
        }
        bool_marker = {**clean_empty, "nobodyListed": True}
        with_version = {**clean_empty, "version": "2.1.358"}
        for label, payload, expected_ignored in (
            ("exact_2_1_353", clean_empty, ()),
            ("empty_peers_section", empty_section, ()),
            ("bool_marker", bool_marker, ()),
            ("with_benign_version", with_version, ("version",)),
        ):
            with self.subTest(case=label):
                self.assert_listing_refuses(
                    payload, reason="no_matching_local_row", ignored_fields=expected_ignored)

        # Negative traps: second sentence, control phrases, notes, non-empty sections,
        # pagination, or missing nobodyListed must refuse as listing_incomplete.
        alpha_good = listing_object(serve_listing(desktop_row("alpha", "aa12bc")))
        for label, payload in (
            ("second_sentence_in_nobody_listed", {
                **clean_empty,
                "nobodyListed": "No reachable agents. Some sessions were filtered.",
            }),
            ("second_sentence_in_listing", {
                **clean_empty,
                "listing": "No reachable agents. Some sessions were filtered.",
            }),
            ("second_sentence_control_phrase", {
                "listing": "No reachable agents. Remote Control is off.",
                "sections": [],
                "notes": [],
                "nobodyListed": "No reachable agents. Remote Control is off.",
            }),
            ("read_failure_in_listing", {
                **clean_empty,
                "listing": "No reachable agents.\n(other sessions could not be read)",
            }),
            ("non_empty_notes", {**clean_empty, "notes": ["Remote Control is off"]}),
            ("non_empty_sections", {**alpha_good, "nobodyListed": "No reachable agents."}),
            ("with_cursor", {**clean_empty, "cursor": "1234abcd"}),
            ("empty_sections_without_nobody_listed", {
                "listing": "No reachable agents.",
                "sections": [],
                "notes": [],
            }),
        ):
            with self.subTest(trap=label):
                self.assert_listing_refuses(payload, reason="listing_incomplete")

    @contextmanager
    def in_process_listing_runner(self, sender, *, name="alpha"):
        """Reuse one initialized SQLite mailbox across cases, restoring it before each."""
        class SingleListingChild:
            def __init__(self, page):
                self.page = page
                self.calls = []

            def start(self, _command):
                pass

            def send(self, request):
                self.request = request
                if request["method"] == "tools/call":
                    self.calls.append(request["params"])

            def reply(self, identity, *, strict=False):
                if self.request["id"] != identity:
                    raise AssertionError("Mismatched reply ID.")
                if self.request["method"] == "initialize":
                    return {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}
                if self.request["method"] == "tools/list":
                    return {"tools": [retained_destination_catalog()["tools"][0], LISTAGENTS_TOOL]}
                if self.calls[-1]["name"] == "ListAgents":
                    return {"content": [{"type": "text", "text": listing_text(self.page)}]}
                return {"content": [{"type": "text", "text": "Synthetic tool reply."}]}

            def close(self):
                return {"started": True, "reaped": True, "exit_code": 0}

        with self.name_consumer(name=name) as (_, request, _, _, _, trace):
            store = trace.parent / "mailbox.sqlite3"
            request_path = trace.parent / "inproc.json"
            initialized_store = store.read_bytes()
            request_path.write_text(json.dumps(request), encoding="utf-8")

            def run(payload):
                store.write_bytes(initialized_store)
                child = SingleListingChild(payload)
                output = io.StringIO()
                with redirect_stdout(output), patch.object(
                        sender, "StdioMcpChild", return_value=child), patch.object(sys, "argv", [
                            "claude_mcp_sender.py", "--store", str(store),
                            "--request", str(request_path)]):
                    self.assertEqual(sender.main(), 0)
                result = json.loads(output.getvalue())
                mailbox = sender.Mailbox(store)
                try:
                    record = mailbox.get(request["message_id"])
                finally:
                    mailbox.close()
                return result, record, child.calls

            yield run

    def test_whole_value_rules_bracketed_titles_and_ordinary_listing_send(self):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        # Finding 1: bracketed titles skip cleanly (exact same behavior as main).
        with self.in_process_listing_runner(sender, name="alpha") as run:
            result, record, calls = run(serve_listing(
                desktop_row("alpha", "aa12bc"),
                desktop_row("Explain arr[...] indexing", "bb34cd"),
            ))
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["unreadable_rows"], 1)
            self.assertEqual([c["name"] for c in calls], ["ListAgents", "SendMessage"])
            self.assertEqual(calls[-1]["arguments"]["to"], "alpha")
            self.assertEqual(record["state"], "unknown")

            # Structured name including `[ref]` contradicts text_name when text has [6hex].
            alpha = desktop_row("alpha", "aa12bc")
            bad_name_parity = listing_object(
                serve_listing(alpha),
                rows=[{"name": "alpha [aa12bc]", "ref": "aa12bc",
                       "type": "interactive", "status": "idle"}],
            )
            result, record, calls = run(bad_name_parity)
            self.assertEqual(result["reason"], "listing_incomplete")
            self.assertEqual(result["peer_input"], "not_attempted")
            self.assertEqual([c["name"] for c in calls], ["ListAgents"])
            self.assertEqual(record["state"], "refused")

            # Finding 2: top-level/section unfamiliar fields refuse on whole-value match
            # or LISTING_CONTROL_TEXT match.
            good = listing_object(serve_listing(alpha))
            for label, payload, expected_reason in (
                ("top_agents_name", {**good, "agents": [{"name": "alpha"}]}, "unrecognized_listing"),
                ("top_ambiguous_names", {**good, "ambiguousNames": ["alpha"]}, "unrecognized_listing"),
                ("top_footer_control", {**good, "footer": "more sessions not shown"}, "listing_incomplete"),
            ):
                with self.subTest(case=label):
                    result, record, calls = run(payload)
                    self.assertEqual(result["reason"], expected_reason)
                    self.assertEqual(result["peer_input"], "not_attempted")
                    self.assertEqual([c["name"] for c in calls], ["ListAgents"])
                    self.assertEqual(record["state"], "refused")

            # Finding 3: realistic listing with ordinary titles, folders, previews, and summaries sends.
            beta = desktop_row("beta", "bb34cd")
            realistic = listing_object(
                serve_listing(
                    alpha + DOT + "Rename the config loader",
                    beta + DOT + "was fixing tests…",
                    desktop_row("Explain arr[...] indexing", "cc56de"),
                ),
                rows=[
                    {"name": "alpha", "ref": "aa12bc", "type": "interactive", "status": "idle",
                     "summary": "Rename the config loader"},
                    {"name": "beta", "ref": "bb34cd", "type": "interactive", "status": "idle",
                     "preview": "was fixing tests…", "cwd": "/home/dev/alpha"},
                    {"name": "Explain arr[...] indexing", "ref": "cc56de",
                     "type": "interactive", "status": "idle"},
                ],
            )
            result, record, calls = run(realistic)
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["unreadable_rows"], 1)
            self.assertEqual([c["name"] for c in calls], ["ListAgents", "SendMessage"])
            self.assertEqual(calls[-1]["arguments"]["to"], "alpha [aa12bc]")
            self.assertEqual(record["state"], "unknown")

        with self.in_process_listing_runner(sender, name="Dispatch") as run_dispatch:
            result, record, calls = run_dispatch(serve_listing(
                desktop_row("Dispatch", "aa12bc"),
                desktop_row("[Stewardship] Dispatch", "bb34cd"),
            ))
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["unreadable_rows"], 1)
            self.assertEqual([c["name"] for c in calls], ["ListAgents", "SendMessage"])
            self.assertEqual(calls[-1]["arguments"]["to"], "Dispatch")
            self.assertEqual(record["state"], "unknown")

        with self.in_process_listing_runner(sender, name="provingkit") as run_pk:
            result, record, calls = run_pk(listing_object(
                serve_listing(
                    desktop_row("provingkit", "aa12bc"),
                    desktop_row("other", "bb34cd") + DOT + "/home/dev/provingkit",
                ),
                rows=[
                    {"name": "provingkit", "ref": "aa12bc", "type": "interactive", "status": "idle"},
                    {"name": "other", "ref": "bb34cd", "type": "interactive", "status": "idle",
                     "cwd": "/home/dev/provingkit"},
                ],
            ))
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual([c["name"] for c in calls], ["ListAgents", "SendMessage"])
            self.assertEqual(calls[-1]["arguments"]["to"], "provingkit")

    def test_nested_completeness_and_place_refusals(self):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        text = serve_listing(desktop_row("alpha", "aa12bc"))
        good = listing_object(text)

        completeness_refusals = (
            ("pagination_cursor", {**good, "pagination": {"cursor": "page2"}},
             "pagination.cursor"),
            ("page_info_active", {**good, "pageInfo": {"hasNextPage": True, "endCursor": "abc"}},
             "pageInfo."),
            ("section_meta_truncated", {
                **good,
                "sections": [{**good["sections"][0], "meta": {"truncated": True, "omittedCount": 5}}],
            }, "meta."),
            ("filtered_count", {**good, "filteredCount": 3}, "filteredCount"),
            ("withheld_count", {**good, "withheldCount": 2}, "withheldCount"),
            ("continuation_token", {**good, "continuationToken": "xyz"}, "continuationToken"),
            ("remaining", {**good, "remaining": 4}, "remaining"),
            ("truncation", {**good, "truncation": "limit"}, "truncation"),
            ("section_notes_custom", {
                **good,
                "sections": [{**good["sections"][0], "sectionNotes": ["hidden"]}],
            }, "sectionNotes"),
        )
        place_refusals = (
            ("hostname_lower", {**good, "hostname": "remote-box"}, "hostname"),
            ("top_source_cloud", {**good, "source": "cloud"}, "source"),
        )
        with self.in_process_listing_runner(sender, name="alpha") as run:
            for label, payload, expected_detail in completeness_refusals:
                with self.subTest(case=label):
                    result, record, calls = run(payload)
                    self.assertEqual(result["reason"], "listing_incomplete")
                    self.assertEqual(result["peer_input"], "not_attempted")
                    self.assertEqual([c["name"] for c in calls], ["ListAgents"])
                    self.assertIn(expected_detail, record["attempts"][0]["observations"][1]["detail"])

            for label, payload, expected_detail in place_refusals:
                with self.subTest(case=label):
                    result, record, calls = run(payload)
                    self.assertEqual(result["reason"], "unrecognized_listing")
                    self.assertEqual(result["peer_input"], "not_attempted")
                    self.assertEqual([c["name"] for c in calls], ["ListAgents"])
                    self.assertIn(expected_detail, record["attempts"][0]["observations"][1]["detail"])

            # Effectively empty nested pageInfo and empty section notes send cleanly.
            benign = {
                **good,
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "sections": [{**good["sections"][0], "notes": []}],
            }
            result, record, calls = run(benign)
            self.assertEqual(result["reason"], "unverified_tool_result")
            self.assertEqual(result["ignored_fields"], ["pageInfo", "notes"])
            self.assertEqual([c["name"] for c in calls], ["ListAgents", "SendMessage"])
            bound = json.loads(record["attempts"][0]["observations"][1]["detail"])
            self.assertEqual(bound["ignored_fields"], ["pageInfo", "notes"])

    def assert_row_field_outcomes(self, row_index, refusals, sends):
        """Add one unfamiliar field to the `alpha` (0) or `beta` (1) row and send to `alpha`."""
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            import claude_mcp_sender as sender

        text = serve_listing(desktop_row("alpha", "aa12bc"), desktop_row("beta", "bb34cd"))

        def payload(key, value):
            rows = structured_rows(text)
            rows[row_index][key] = value
            return listing_object(text, rows=rows)

        with self.in_process_listing_runner(sender, name="alpha") as run:
            for key, value, field_path in refusals:
                with self.subTest(refuses=field_path, value=value):
                    result, record, calls = run(payload(key, value))
                    self.assertEqual(result["reason"], "unrecognized_listing")
                    self.assertEqual(result["peer_input"], "not_attempted")
                    self.assertEqual([c["name"] for c in calls], ["ListAgents"])
                    self.assertIn(repr(field_path),
                                  record["attempts"][0]["observations"][1]["detail"])
            for key, value in sends:
                with self.subTest(sends=key, value=value):
                    result, _, calls = run(payload(key, value))
                    self.assertEqual(result["reason"], "unverified_tool_result")
                    self.assertEqual(result["ignored_fields"], [key])
                    self.assertEqual([c["name"] for c in calls], ["ListAgents", "SendMessage"])
                    self.assertEqual(calls[-1]["arguments"]["to"], "alpha")

    def test_a_target_row_source_other_than_peers_refuses_at_any_depth(self):
        self.assert_row_field_outcomes(0, refusals=(
            ("source", "remote-control", "source"),
            ("origin", {"source": "remote-control"}, "origin.source"),
            ("origin", [{"via": {"source": "remote-control"}}], "origin[0].via.source"),
        ), sends=(
            ("source", "peers"),
            ("origin", {"source": "peers"}),
            ("origin", [{"via": {"source": "peers"}}]),
        ))

    def test_a_nested_changed_name_on_another_row_refuses_only_for_the_requested_name(self):
        self.assert_row_field_outcomes(1, refusals=(
            ("previousNames", [{"name": "alp…"}], "previousNames[0].name"),
            ("rename", {"from": "alp…"}, "rename.from"),
        ), sends=(
            ("previousNames", [{"name": "gam…"}]),
            ("rename", {"from": "gam…"}),
            # Without a changed-name field above it, a cut-short value is ordinary text.
            ("meta", [{"name": "alp…"}]),
        ))
