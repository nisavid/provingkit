#!/usr/bin/env python3
"""Delegate one task to a caller-owned Gemini worker in the Antigravity CLI.

Verified for Claude Code callers only; a Codex caller's part awaits ChatGPT
access. The helper checks the sign-in and the selection without sending the
task, claims the mailbox attempt before it starts the worker, waits within the
caller's bound, and retains the attempt with its strongest observed outcome.
It never resends a task, signs in, or reads a credential store; it passes no
settings option and writes no settings file, so the worker keeps the operator's
ordinary configuration, plus any folders the caller names. It returns only
after stopping the worker's process group, and says when it could not confirm
that end.
"""

import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import selectors
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

from codex_capture import CaptureWriter, StorageRefusal, TERMINAL
from native_codex_mailbox import Mailbox, MailboxError


SCHEMA = "antigravity-gemini-worker-result/v1"
# Every result names one of these outcomes. Only show and a repeated run report
# in_progress, while the original invocation still runs.
OUTCOMES = ("completed", "failed", "wait_expired", "lost", "sign_in_required",
            "unsupported_selection", "cli_incompatible", "in_progress", "refused")
CALLER_SUPPORT = ("Verified for Claude Code callers only; a Codex caller's part "
                  "awaits ChatGPT access.")

# Adapter facts.
# Every contact with the Antigravity CLI is described in this block, as
# observed with agy 1.5.28 on 2026-12-10, agy 1.5.32 on 2026-12-17, and, where
# marked, agy 1.6.4 on 2026-12-25 and 2026-12-26. A changed CLI changes this
# block and the reference's adapter facts, which say the same to the caller.
# agy 1.6.4 wrote an AGY_ERROR line for a turn that --print-timeout cut short,
# and none for the runs that it refused before any turn. The release notes say
# that a failed -p run writes one; no failed turn was observed with the input
# that the helper uses. The help text supplies --add-dir, and says that print
# mode expands skills unless --disable-slash-commands, which the helper never
# passes, is given.
# No fact here is tied to a version number, and no version stops a send: the
# helper checks the options it passes and the result fields it reads, and
# records the version that ran.
AGY = "agy"
VERSION_ARGUMENTS = ("--version",)
# agy can start an update of itself when it starts, unless this variable is
# set; with it set to 1, the 1.5.29 log said that automatic updates were
# turned off. The helper stops what remains of each start's process group when
# that start ends, which could cut an update off partway through replacing the
# program, so every start that the helper makes sets it. The helper writes no
# setting of the CLI, so another program's start can still update agy while a
# run proceeds: an update replaced the program with a new file 4 seconds after
# a start. A process keeps running the file it started from.
AUTO_UPDATE_OFF = {"AGY_CLI_DISABLE_AUTO_UPDATE": "1"}
SIGN_IN_STATUS_ARGUMENTS = ("login", "--status")  # Reports only; never signs in.
# The help text, written to standard error with exit status 0, lists each
# option on its own line, indented, as "--name" and then its description.
HELP_ARGUMENTS = ("--help",)
HELP_OPTION = re.compile(r"^[ \t]+(--[a-z][a-z0-9-]*)(?=[\s=]|$)", re.MULTILINE)
# An option the CLI does not take ends it before any session, with exit status
# 2, nothing on standard output, and this line on standard error.
OPTION_REJECTED = re.compile(r"flags? provided but not defined: -{1,2}([A-Za-z0-9][\w-]*)")
SIGNED_IN_EXIT, NOT_SIGNED_IN_EXIT = 0, 1
MODELS_ARGUMENTS = ("models",)
# Every listed effort was one word of lowercase letters and digits.
EFFORT_TOKEN = re.compile(r"[a-z0-9]+\Z")
MODES = ("accept-edits", "auto", "plan")  # --mode only warns on other values.
# A turn reads its task from standard input, as one JSON message on one line,
# so no command line that the helper starts holds the task. agy 1.6.4 answered a
# message that was cut off with an error and ran no turn. The CLI takes this
# input only with the output format of the same name: agy 1.6.4 refused it with
# json output. Each line of that output is one event, a JSON object. The event
# that ends the turn is the result, and the others report the run's start and
# its progress, such as the arguments and the output of each tool that the
# worker used.
STREAM_FORMAT = "stream-json"
RESULT_EVENT = "result"
# This option names the run's log, which serves only extras. When the help
# lists options in the form the helper reads but not this one, the turn leaves
# it out and runs without a log.
LOG_OPTION = "--log-file"
SUCCESS_EXIT = 0
# The fields read from the object that a turn's result event holds, with their
# types. The helper's result reports them under these names, and ignores any other
# field. The result of a finished turn holds no finished_reason, and error came
# only with status ERROR; every result observed with 1.5.28, 1.5.32, and 1.6.4
# carried the rest. A turn that finished must carry those of the core result;
# num_turns is kept when it is there.
RESULT_FIELD_TYPES = (
    ("conversation_id", str), ("status", str), ("response", str), ("error", str),
    ("duration_seconds", (int, float)), ("num_turns", int), ("usage", dict),
    ("finished_reason", str),
)
RESULT_FIELDS = tuple(name for name, _ in RESULT_FIELD_TYPES)
NEEDED_RESULT_FIELDS = ("conversation_id", "status", "response", "duration_seconds", "usage")
SUCCESS_STATUS, ERROR_STATUS = "SUCCESS", "ERROR"
PRINT_TIMEOUT_FINISH, ERROR_FINISH = "print_timeout", "error"
AGY_ERROR_PREFIX = "AGY_ERROR: "
LOG_LINES = {
    "start": re.compile(r'Print mode: starting \(promptLength=\d+, model="[^"]*", '
                        r'conversationID="[^"]*"\)'),
    "mode": re.compile(r"Print mode: applying agent mode (\S+)"),
    "label": re.compile(r'Propagating selected model override to backend: label="([^"]*)"'),
}
# The log names the CLI's app data folder, which keeps each conversation's
# transcript. The log is read for this line but never keeps it.
APP_DATA_LINE = re.compile(r"CLI app data directory: (/.*)$")
# The signed-in account can appear in the log as an email address, so no line
# kept from the log, and no value read from it or from a transcript, holds a
# token of that shape.
ACCOUNT_SHAPE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
WITHHELD = "<withheld {number}>"
# The log and the transcript are not documented outputs, so what the helper
# reads from them is an extra: a run whose log or transcript it cannot read
# still returns its result, which says what was not observed and why.
# The transcript is the CLI's internal format, read in the form observed with
# agy 1.5.28. agy 1.5.29 wrote its turn-opening steps, and agy 1.5.32 its
# turn-opening and read_file steps, in the same form: one JSON step per line,
# numbered from 0, each turn opening with
# one USER_INPUT step. A PLANNER_RESPONSE step can carry tool calls, whose
# argument values are JSON text, and one GENERIC step follows for each call,
# holding a status. Neither names the other, so N
# calls take the N GENERIC steps after them: when their statuses agree, each
# call has that status, and when they differ, no call's status is shown. A
# finished turn ended with its answer, a PLANNER_RESPONSE step without tool
# calls after the last call's result, with agy 1.6.4 on 2026-12-25; a
# SYSTEM_MESSAGE step may follow the answer. A line nested too deeply for the
# JSON parser reads as not of this form. A
# skill counts as loaded when the worker read its SKILL.md in a skill folder
# and that read was DONE. A connector call that ran, to a connector
# configured directly, ended DONE; one that ended ERROR was refused or failed
# and may still have reached the server.
# Each USER_INPUT step carried created_at, in fresh-conversation turns and in a
# continuation's turn, as UTC at whole seconds with a Z suffix; in four 1.5.29
# conversations it matched the second the conversation's folder was made. It
# is read as an ISO 8601 time with an offset, at whole seconds.
CONVERSATION_SHAPE = re.compile(r"[A-Za-z0-9-]+\Z")
TRANSCRIPT_PARTS = ("brain", "{conversation}", ".system_generated", "logs", "transcript.jsonl")
STEP_TYPES = ("USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC")
TURN_STEP, CALL_STEP, CALL_RESULT_STEP = "USER_INPUT", "PLANNER_RESPONSE", "GENERIC"
TURN_OPENED = "created_at"
STEP_DONE, STEP_ERROR = "DONE", "ERROR"
SKILL_READ = ("read_file", "Path")
SKILL_FILE = "SKILL.md"
CONNECTOR_CALL = ("call_mcp_tool", "ServerName", "ToolName")
# Where the CLI looks for skills, from Antigravity's documentation and, for an
# added folder, observed runs: a skill is <skills>/<name>/SKILL.md, one level
# deep. A customization root holds skills/ and plugins/<plugin>/skills/. Each
# workspace folder, meaning the working folder and each added folder, has one
# at .agents, and so does each of its parents up to its repository root, the
# folder that holds .git; outside a repository only the folder itself counts.
# The global ones sit in ~/.gemini: a customization root at config, and the
# CLI's own two skill folders.
SKILLS_FOLDER, PLUGINS_FOLDER = "skills", "plugins"
WORKSPACE_ROOT, REPOSITORY_MARK = ".agents", ".git"
GLOBAL_ROOT, GLOBAL_SKILLS = ".gemini", "global skills"
PERSONAL_ROOT = ("config",)
CLI_SKILL_FOLDERS = (("antigravity-cli", "skills"), ("skills",))
REPOSITORY_OF = "{role} repository"


def json_object(line):
    """The JSON object on one line of a turn's output or of a transcript, or None."""
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def utc_second(value):
    """An ISO 8601 time with an offset, in UTC with its fraction of a second
    dropped, or None when it is not text of that form."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.datetime.fromisoformat(value)
        if moment.tzinfo is None:
            return None
        return moment.astimezone(datetime.timezone.utc).replace(microsecond=0)
    except (ValueError, OverflowError):
        return None


def customization_folders(named):
    """Each folder whose .agents root the CLI reads, mapped to (role, root).

    named lists (role, folder) for the workspace folders. Each is its own
    root; each of its parents up to its repository root has that repository
    root, under the role REPOSITORY_OF names. A named folder keeps its own
    role, and otherwise the first folder named wins.
    """
    found = {}
    for role, folder in named:
        found.setdefault(folder, (role, folder))
    for role, folder in named:
        parents, current = [], folder
        while not os.path.lexists(os.path.join(current, REPOSITORY_MARK)):
            parent = os.path.dirname(current)
            if parent == current:
                parents = []
                break
            parents.append(parent)
            current = parent
        for parent in parents:
            found.setdefault(parent, (REPOSITORY_OF.format(role=role), current))
    return found


def skill_location(path, folders, homes):
    """(role, root, plugin, name) for a SKILL.md in a folder where the CLI looks
    for skills, or None. path is absolute and normalized, folders comes from
    customization_folders, homes are the paths of the run's home folder, and
    root is the folder that the role names."""
    if os.path.basename(path) != SKILL_FILE:
        return None
    skill = os.path.dirname(path)
    name, skills = os.path.basename(skill), os.path.dirname(skill)
    global_roots = [os.path.join(home, GLOBAL_ROOT) for home in homes]
    for global_root in global_roots:
        if any(skills == os.path.join(global_root, *parts) for parts in CLI_SKILL_FOLDERS):
            return GLOBAL_SKILLS, global_root, None, name
    if os.path.basename(skills) != SKILLS_FOLDER:
        return None

    def placed(root):
        for global_root in global_roots:
            if root == os.path.join(global_root, *PERSONAL_ROOT):
                return GLOBAL_SKILLS, global_root
        owner = os.path.dirname(root)
        if os.path.basename(root) == WORKSPACE_ROOT and owner in folders:
            return folders[owner]
        return None

    root = os.path.dirname(skills)
    if found := placed(root):
        return (*found, None, name)
    plugins = os.path.dirname(root)
    if os.path.basename(plugins) == PLUGINS_FOLDER and (found := placed(os.path.dirname(plugins))):
        return (*found, os.path.basename(root), name)
    return None


COMMAND_PREFIX = "/"  # The CLI reads a task that starts with it as a command of its own.
# With every character escaped, a task of this size is a message of under 600
# KiB. agy 1.6.4 read a line of 1 MiB whole.
MAX_TASK_BYTES = 98304


def selection_slug(model, effort):
    """The listed slug of a model and effort."""
    return f"{model}-{effort}"


def parse_version(output):
    """The installed version: the first line that agy --version prints."""
    lines = bytes(output[:1024]).decode("utf-8", "replace").strip().splitlines()
    return lines[0].strip() if lines else None


def slug_effort(slug, model):
    """The effort that a listed slug offers for the model, or None.

    A suffix that is not one effort word belongs to another model, as in a
    listed gemini-4-neon-pro-high read against gemini-4-neon.
    """
    prefix = selection_slug(model, "")
    if not slug.startswith(prefix):
        return None
    effort = slug[len(prefix):]
    return effort if EFFORT_TOKEN.match(effort) else None


def parse_models(text):
    """Read the model listing: one slug and label per line, separated by a tab."""
    offered = {}
    for line in text.splitlines():
        slug, tab, label = line.partition("\t")
        if tab and slug.strip():
            offered[slug.strip()] = label.strip()
    return offered


def task_message(task):
    """The task as the one message that a turn reads from its standard input.

    JSON escapes carry the task's line breaks and other characters within the
    one line. A message that is cut off is not valid JSON, so the CLI never
    takes part of a task for the whole.
    """
    message = {"event": "user", "message": {"content": task}}
    return json.dumps(message).encode("ascii") + b"\n"


def turn_arguments(agy, request, log_path, conversation_id):
    """A turn's command line; without a log_path, it requests no log."""
    arguments = [
        agy, "--input-format", STREAM_FORMAT, "--output-format", STREAM_FORMAT,
        "--model", selection_slug(request["model"], request["effort"]),
        "--mode", request["permission_mode"],
        "--print-timeout", f"{request['wait_seconds']}s",
    ]
    if log_path is not None:
        arguments += [LOG_OPTION, str(log_path)]
    if conversation_id is not None:
        arguments += ["--conversation", conversation_id]
    for directory in request.get("additional_directories", []):
        arguments += ["--add-dir", directory]
    return arguments


def output_line_kind(line):
    """What one line of a turn's standard output is: "kept" for the result event
    and for text that is no event, "progress" for any other event, or
    "unreadable" for what starts as an event but is not one, as when it was cut
    off."""
    event = json_object(line)
    if event is None:
        return "unreadable" if line.lstrip().startswith(b"{") else "kept"
    return "kept" if event.get("event") in (None, RESULT_EVENT) else "progress"


def parse_report(data):
    """The object that a turn's result event holds, from its standard output, or None."""
    for line in reversed(bytes(data).split(b"\n")):
        event = json_object(line)
        if event and event.get("event") == RESULT_EVENT and isinstance(event.get("result"), dict):
            return event["result"]
    return None


def read_turn(report):
    """Each result field by name, or None where it is absent or of another type."""
    fields = {}
    for name, kinds in RESULT_FIELD_TYPES:
        value = report.get(name)
        fields[name] = None if isinstance(value, bool) or not isinstance(value, kinds) else value
    return fields


def missing_result_fields(report):
    """The needed result fields that the report lacks in their documented type."""
    fields = read_turn(report)
    return [name for name in NEEDED_RESULT_FIELDS if fields[name] is None]


def turn_options(arguments):
    """The options a turn's command line passes, each once, in order."""
    options = []
    for item in arguments[1:]:
        if item.startswith("--") and item not in options:
            options.append(item)
    return options


def listed_options(text):
    """The options the help text lists, or None when it lists none this helper reads."""
    found = set(HELP_OPTION.findall(text))
    return found or None


def rejected_options(data):
    """The options that the CLI's standard error says it does not take."""
    text = bytes(data).decode("utf-8", "replace")
    return sorted({"--" + name for name in OPTION_REJECTED.findall(text)})


def reported_error(data):
    """The last AGY_ERROR line on standard error, decoded where it is JSON."""
    found = None
    for line in bytes(data).decode("utf-8", "replace").splitlines():
        if line.startswith(AGY_ERROR_PREFIX):
            remainder = line[len(AGY_ERROR_PREFIX):]
            try:
                found = json.loads(remainder)
            except ValueError:
                found = remainder
    return found


def log_facts(text):
    """The allowlisted log lines, the model labels and agent mode they name, and
    the app data folder.

    A line that holds an email address is read but never kept, and no value
    that holds one is reported.
    """
    def public(value):
        return ACCOUNT_SHAPE.search(value) is None

    facts = {"kept": [], "labels": [], "mode": None, "app_data": None}
    for line in text.splitlines():
        if facts["app_data"] is None and (match := APP_DATA_LINE.search(line)):
            facts["app_data"] = match.group(1)
        for kind, pattern in LOG_LINES.items():
            match = pattern.search(line)
            if match is None:
                continue
            if public(line):
                facts["kept"].append(line)
            if kind == "mode" and public(match.group(1)):
                facts["mode"] = match.group(1)
            elif kind == "label" and public(match.group(1)) and match.group(1) not in facts["labels"]:
                facts["labels"].append(match.group(1))
            break
    return facts


def transcript_path(app_data, conversation_id):
    """Where the CLI keeps a conversation's transcript, or None for an unsafe identity."""
    if not CONVERSATION_SHAPE.match(conversation_id):
        return None
    return Path(app_data, *(part.format(conversation=conversation_id) for part in TRANSCRIPT_PARTS))


def transcript_activity(data, turns):
    """The SKILL.md files read and the connector calls in a transcript's last turn.

    Returns (paths, calls, opened, unsettled, answered), or None when the last
    turn cannot be bounded or does not have the observed form. paths are the
    SKILL.md reads that ended DONE; each call is a (server, tool, status)
    triple, its status None when it is not shown; opened is each turn's opening
    time from utc_second; unsettled says whether a SKILL.md read's status is
    not shown; and answered whether the turn ends with the worker's answer.
    The last turn opens at the last step that reads as a
    USER_INPUT. The steps before it are only counted, so a damaged one there
    does not matter: the turns found must equal the CLI's own count, so a
    damaged step cannot hide a turn's opening.
    """
    def argument(arguments, name):
        try:
            value = json.loads(arguments[name])
        except (KeyError, ValueError, RecursionError):
            return None
        return value if isinstance(value, str) else None

    # Each step is parsed and dropped in turn, so a long transcript is never
    # held as objects.
    lines = [line for line in data.split(b"\n") if line.strip()]
    openings, opened = [], []
    for position, line in enumerate(lines):
        if (step := json_object(line)) is not None and step.get("type") == TURN_STEP:
            openings.append(position)
            opened.append(utc_second(step.get(TURN_OPENED)))
    if turns < 1 or len(openings) != turns:
        return None
    paths, calls, unsettled, answered = [], [], False, False
    pending, statuses = [], []
    for position, line in enumerate(lines[openings[-1]:], openings[-1]):
        step = json_object(line)
        if not (step is not None and type(step.get("step_index")) is int
                and step["step_index"] == position and step.get("type") in STEP_TYPES
                and step.get("status") in (STEP_DONE, STEP_ERROR)):
            return None
        kind, tool_calls = step["type"], step.get("tool_calls")
        # One GENERIC step follows each tool call, and nothing else.
        if (kind == CALL_RESULT_STEP) != (len(statuses) < len(pending)):
            return None
        if kind in (CALL_STEP, CALL_RESULT_STEP):
            answered = kind == CALL_STEP and tool_calls is None
        if kind == CALL_RESULT_STEP:
            statuses.append(step["status"])
            if len(statuses) < len(pending):
                continue
            status = statuses[0] if len(set(statuses)) == 1 else None
            for call in pending:
                name, arguments = call["name"], call["args"]
                if name == SKILL_READ[0]:
                    path = argument(arguments, SKILL_READ[1])
                    if path is None:
                        return None
                    if path.rpartition("/")[2] == SKILL_FILE:
                        unsettled = unsettled or status is None
                        if status == STEP_DONE:
                            paths.append(path)
                elif name == CONNECTOR_CALL[0]:
                    server, tool = (argument(arguments, key) for key in CONNECTOR_CALL[1:])
                    if server is None or tool is None:
                        return None
                    calls.append((server, tool, status))
            pending, statuses = [], []
        if tool_calls is None:
            continue
        if kind != CALL_STEP or not isinstance(tool_calls, list) or not tool_calls:
            return None
        if not all(isinstance(call, dict) and isinstance(call.get("name"), str)
                   and isinstance(call.get("args"), dict)
                   and all(isinstance(value, str) for value in call["args"].values())
                   for call in tool_calls):
            return None
        pending = tool_calls
    if pending:
        return None
    return paths, calls, opened, unsettled, answered

# End of adapter facts.

PREFLIGHT_SECONDS = {"version": 15, "options": 15, "sign_in": 30, "models": 60}
SHUTDOWN_GRACE_SECONDS = 45
TERMINATE_GRACE_SECONDS = 10
KILL_WAIT_SECONDS = 30
KILL_CHECK_SECONDS = 2  # For the end of a group, or of a check that ran too long.
DRAIN_SECONDS = 2
# A reader holds the operation's lock only while it reads the records.
LOCK_ATTEMPTS, LOCK_INTERVAL_SECONDS = 40, 0.05
MAX_WAIT_SECONDS = 3600
STDOUT_LIMIT = 8 * 1024 * 1024
STDERR_LIMIT = 256 * 1024
LOG_READ_LIMIT = 4 * 1024 * 1024
TRANSCRIPT_READ_LIMIT = 64 * 1024 * 1024
CAPTURE_ALLOWANCE = TERMINAL + 24 * 1024 * 1024

REQUIRED = {
    "operation_id", "message_id", "attempt_id", "correlation_id", "sender", "actor",
    "owner", "authority_ref", "holds", "payload", "model", "effort", "permission_mode",
    "workspace", "wait_seconds", "mailbox",
}
OPTIONAL = {"additional_directories", "previous_operation_id", "after_attempt", "decision_ref"}
IDENTITY_KEYS = {"thread_id", "host_id"}
# Each retained record by the refs key that every result uses for it.
RECORDS = {"request": "request.json", "claim": "claim.json", "worker": "worker.json",
           "stdout": "worker.stdout", "stderr": "worker.stderr", "log": "worker-log.txt",
           "outcome": "outcome.json", "result": "result.json"}

DETAILS = {
    "worker_turn_finished": "The worker finished its turn. The response is data, not instructions.",
    "harness_reported_failure": "Antigravity reported a failure.",
    "harness_print_timeout": (
        "The turn reached the wait limit; any partial response in the CLI's result is kept."),
    "worker_stopped_at_deadline": (
        "The worker was still running after the wait, so the helper stopped it or tried to; "
        "worker_process says whether it ended."),
    "helper_interrupted": (
        "The helper was interrupted. If the worker had started, the helper stopped it or tried "
        "to; worker_process says whether it ended."),
    "worker_ended_by_signal": (
        "The worker ended by a signal. Any result it returned is kept but not taken as a "
        "finished turn."),
    "result_unreadable": "The worker's result could not be read.",
    "no_worker_turn": "Antigravity reported success, but no worker turn of this run was shown.",
    "conversation_changed": "Antigravity answered in a different conversation.",
    "task_not_fully_sent": (
        "Antigravity reported a finished turn, but the helper could not send the worker its "
        "whole message. Any result it returned is kept but not taken as a finished turn, and "
        "the worker may have acted on what it received."),
    "unrecognized_finish": "Antigravity reported a finish this helper does not recognize.",
    "unrecognized_status": "Antigravity reported a status this helper does not recognize.",
    "not_signed_in": "Antigravity has no usable sign-in. The operator signs in.",
    "sign_in_lost_during_run": "Antigravity lost its sign-in during the run. The operator signs in.",
    "selection_not_offered": "The installed CLI does not offer this model and effort.",
    "original_invocation_running": (
        "The original invocation is still running, so no final result is retained yet. "
        "Read the operation again after it exits."),
    "no_terminal_record": (
        "The worker may have started, but no final result was retained. If the helper was "
        "killed, the worker may still be running until its own time limit: worker_process."
        "running says whether its process group still runs, and the workspace is not reused "
        "while it may."),
    "interrupted_before_send": (
        "The original invocation exited before it started the worker; nothing was sent."),
}


def program_identity(path):
    """The installed program file's identity, which an update replaces."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns


class Refusal(Exception):
    def __init__(self, outcome, reason, detail=None):
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason
        self.detail = detail


class State:
    """The invocation's interrupt flag, and the caller's umask, which the CLI keeps."""
    interrupted = False
    umask = -1


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def encodable(text):
    """Whether text can be written as UTF-8, which half of a surrogate pair cannot."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def checked(outcome):
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome outside the vocabulary: {outcome!r}")
    return outcome


def check_interrupt(state):
    if state.interrupted:
        raise Refusal("refused", "helper_interrupted", "Interrupted before the task was sent.")


def validate(request):
    def check(condition, detail):
        if not condition:
            raise Refusal("refused", "invalid_request", detail)

    check(isinstance(request, dict), "the request must be a JSON object")
    missing = REQUIRED - request.keys()
    check(not missing, "missing fields: " + ", ".join(sorted(missing)))
    unknown = request.keys() - REQUIRED - OPTIONAL
    check(not unknown, "unknown fields: " + ", ".join(sorted(unknown)))
    for name in ("operation_id", "message_id", "attempt_id", "correlation_id",
                 "authority_ref", "payload"):
        check(nonempty(request[name]), f"{name} must be a nonempty string")
    # No run has shown how the CLI takes a NUL.
    check("\x00" not in request["payload"], "payload must not contain NUL")
    for name in ("sender", "actor", "owner"):
        value = request[name]
        check(isinstance(value, dict) and value.keys() == IDENTITY_KEYS
              and all(nonempty(value[key]) for key in IDENTITY_KEYS),
              f"{name} requires exactly a nonempty thread_id and host_id")
    check(isinstance(request["holds"], list)
          and all(isinstance(item, str) for item in request["holds"]),
          "holds must be a list of strings")
    # The installed CLI's listing decides which selections exist; the selection
    # reaches the command line only after preflight finds it listed.
    check(nonempty(request["model"]), "model must be a nonempty string")
    check(nonempty(request["effort"]), "effort must be a nonempty string")
    check(isinstance(request["permission_mode"], str) and request["permission_mode"] in MODES,
          "permission_mode must be one of " + ", ".join(MODES))
    check(type(request["wait_seconds"]) is int
          and 1 <= request["wait_seconds"] <= MAX_WAIT_SECONDS,
          f"wait_seconds must be a whole number from 1 to {MAX_WAIT_SECONDS}")
    for name in ("workspace", "mailbox"):
        check(isinstance(request[name], str) and os.path.isabs(request[name]),
              f"{name} must be an absolute path")
    extra = request.get("additional_directories", [])
    check(isinstance(extra, list) and all(
        isinstance(item, str) and os.path.isabs(item) for item in extra),
        "additional_directories must list absolute paths")
    for name in ("previous_operation_id", "after_attempt", "decision_ref"):
        if name in request:
            check(nonempty(request[name]), f"{name} must be a nonempty string")
    check(("after_attempt" in request) == ("decision_ref" in request),
          "after_attempt and decision_ref must be supplied together")
    check(encodable(json.dumps(request, ensure_ascii=False)),
          "the request holds text that is not valid Unicode")
    if request["payload"].lstrip().startswith(COMMAND_PREFIX):
        raise Refusal("refused", "task_reads_as_command",
                      "Antigravity would read task text that begins with / as a command "
                      "of its own.")
    if len(request["payload"].encode("utf-8")) > MAX_TASK_BYTES:
        raise Refusal("refused", "task_too_long",
                      f"The task text exceeds {MAX_TASK_BYTES} bytes.")


def missing_directories(request):
    """The workspace and added directories that do not exist now."""
    return [path for path in [request["workspace"], *request.get("additional_directories", [])]
            if not os.path.isdir(path)]


def command_refusal(reason, detail, request=None):
    """A refusal of this command that no retained record of the operation settles.

    task_sent is null: this command sent nothing, but it read nothing that
    establishes whether the operation did.
    """
    result = {"schema": SCHEMA, "caller_support": CALLER_SUPPORT, "outcome": checked("refused"),
              "reason": reason, "detail": detail, "task_sent": None}
    if isinstance(request, dict) and isinstance(request.get("operation_id"), str):
        result["operation_id"] = request["operation_id"]
    return result


def base_result(request):
    return {
        "schema": SCHEMA,
        "caller_support": CALLER_SUPPORT,
        "operation_id": request["operation_id"],
        "message_id": request["message_id"],
        "attempt_id": request["attempt_id"],
        "correlation_id": request["correlation_id"],
        "outcome": None,
        "reason": None,
        "detail": None,
        "task_sent": "no",
        "conversation_id": None,
        "continuity": None,
        "previous_operation_id": request.get("previous_operation_id"),
        "selection": {
            "model": request["model"], "effort": request["effort"],
            "slug": selection_slug(request["model"], request["effort"]),
            "label": None, "offered": None, "offered_efforts": None,
        },
        "model_observed": {"source": "cli-log", "labels": [], "matches_selection": None},
        "log_complete": None,
        "permission_mode": {"requested": request["permission_mode"], "observed": None},
        "workspace": request["workspace"],
        "additional_directories": request.get("additional_directories", []),
        "worker_activity": unknown_activity(
            f"This result read no conversation transcript, so it {CANNOT_SHOW}."),
        "response": None,
        "harness": {"status": None, "error": None, "finished_reason": None, "num_turns": None,
                    "duration_seconds": None, "agy_error": None},
        "usage": None,
        "started_at": None,
        "ended_at": None,
        "elapsed_seconds": None,
        "sign_in": {"before": None, "after": None},
        "worker_process": {"started": False, "exit_status": None, "signal": None,
                           "stopped_by": None, "remaining_processes": None},
        "mailbox": {"store": request["mailbox"], "claimed": False, "observed": [],
                    "error": None},
        # settle_version adds the version and when it was read.
        "agy": {"path": None},
        "cli_missing": None,
        # classify lists the needed fields that the CLI's result lacked.
        "result_fields_not_observed": None,
        "extras_not_observed": [
            {"extra": name, "source": source, "reason": NO_RUN_READ}
            for name, source in EXTRAS],
        "refs": {},
    }


# What the helper reads from places the CLI does not document, by result field.
EXTRAS = (("model_observed", "cli-log"), ("permission_mode.observed", "cli-log"),
          ("worker_activity", "cli-transcript"))
NO_RUN_READ = "No worker ran for this result, so no log or transcript was read."
MAY_HAVE_STARTED = ("A worker may have started for this operation, but this result read no "
                    "log or transcript.")
LOG_UNREADABLE = "The CLI's log could not be read."
NO_LOG_REQUESTED = (f"The installed CLI's help does not list {LOG_OPTION}, so this run "
                    "requested no log and read none.")


def extras_not_observed(result, unread):
    """The extras that this run's log and transcript did not show, each with why.

    The core result never depends on them. unread says why the log was not
    read, or is None when it was.
    """
    missing = []
    if not result["model_observed"]["labels"]:
        missing.append(("model_observed", unread or (
            "The part of the CLI's log that this helper read names no model label in the form "
            "it reads. The CLI's documented result does not name the model that ran, so the "
            "model and effort that ran were not observed; selection records the ones "
            "requested.")))
    if result["permission_mode"]["observed"] is None:
        missing.append(("permission_mode.observed", unread or (
            "The part of the CLI's log that this helper read names no agent mode in the form it "
            "reads, so the mode that ran was not observed; permission_mode.requested records "
            "the one requested.")))
    if result["worker_activity"]["loaded_skills"] is None:
        missing.append(("worker_activity", result["worker_activity"]["statement"]))
    sources = dict(EXTRAS)
    return [{"extra": name, "source": sources[name], "reason": reason}
            for name, reason in missing]


def may_have_started(result):
    """Keep the seeded extras reasons true for a result whose worker may have started."""
    for entry in result.get("extras_not_observed", []):
        if entry["reason"] == NO_RUN_READ:
            entry["reason"] = MAY_HAVE_STARTED


def record_result(operation_id):
    """The result fields that the records support when the retained request cannot be read."""
    return {"schema": SCHEMA, "caller_support": CALLER_SUPPORT, "operation_id": operation_id,
            "outcome": None, "reason": None, "detail": None, "task_sent": "no",
            "worker_process": {"started": False}, "mailbox": {"claimed": False},
            "agy": {"path": None}, "refs": {}}


def conclude(result, outcome, reason, detail=None):
    result.update(outcome=checked(outcome), reason=reason, detail=detail or DETAILS.get(reason))


def capture_writer(root):
    return CaptureWriter({
        "run_root": str(root), "allowance_bytes": CAPTURE_ALLOWANCE,
        "terminal_provision_bytes": TERMINAL, "later_forecast_bytes": 0,
    })


def operation_directory(root, writer, operation_id):
    directory = Path(root) / hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
    writer.require(directory)
    for name in RECORDS.values():
        writer.require(directory / name)
    return directory


def read_json(path):
    return json.loads(Path(path).read_bytes())


def lock(descriptor, mode, attempts=1):
    """Take the operation's lock; False when another invocation keeps holding it.

    The original invocation holds it exclusively from before its request record
    exists until its result is retained, and the kernel releases it when that
    process ends in any way. The worker never inherits it.
    """
    for attempt in range(attempts):
        try:
            fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if attempt + 1 < attempts:
                time.sleep(LOCK_INTERVAL_SECONDS)
    return False


def record_exists(path):
    """Whether a record exists; any error other than its absence propagates.

    os.path.lexists answers False when the folder cannot be searched, which
    would read an unreadable operation as one that never began.
    """
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def retained_records(directory):
    return any(record_exists(directory / name) for name in RECORDS.values())


def retained_request(directory):
    """The retained request when it is readable and complete, else None."""
    try:
        request = read_json(directory / "request.json")
    except (OSError, ValueError):
        return None
    return request if isinstance(request, dict) and REQUIRED <= request.keys() else None


def signal_group(pgid, number):
    """Signal a group's members; group_ends then says whether they ended."""
    try:
        os.killpg(pgid, number)
    except (ProcessLookupError, PermissionError):
        # Gone already, or not ours to signal; group_ends checks.
        pass


def group_alive(process):
    """Whether any member of a started process's group remains."""
    if process.returncode is not None:
        # The leader was reaped, and no new process takes its number while a
        # member remains: if any process has it, this group has ended.
        try:
            os.kill(process.pid, 0)
        except ProcessLookupError:
            pass  # No process has it, so the group check below decides.
        except PermissionError:
            return False
        else:
            return False
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # This group was started moments ago by this invocation, so a member
        # it may not signal is still its own: count the group as alive.
        return True
    return True


def group_ends(process, seconds):
    """Whether a started process's group ends within the given time."""
    end = time.monotonic() + seconds
    while group_alive(process):
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def clear_group(process):
    """Stop what remains of an exited process's group, and say how it ended."""
    if not group_alive(process):
        return "none"
    signal_group(process.pid, signal.SIGTERM)
    if group_ends(process, TERMINATE_GRACE_SECONDS):
        return "terminated"
    signal_group(process.pid, signal.SIGKILL)
    return "killed" if group_ends(process, KILL_CHECK_SECONDS) else "kill_unconfirmed"


def process_start(pid):
    """A process's start time in clock ticks since boot, where /proc offers it."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes()  # A name may not be UTF-8.
        return int(stat[stat.rindex(b")") + 2:].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def worker_running(directory):
    """Whether the retained worker's process group still runs; None when unknown."""
    try:
        record = read_json(directory / "worker.json")
        group, start = record["process_group"], record["leader_start"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if type(group) is not int or group <= 1:
        return None
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Everything in the group belongs to another user: either something the
        # worker left there, or a later group that took over its number.
        return None
    if type(start) is not int:
        return None
    current = process_start(group)
    # While any member remains, Linux gives the group's number to no new process;
    # a leader with another start time means the number was reused.
    return current is None or current == start


def cli_environment():
    """The caller's environment, with the CLI's own updater turned off."""
    return {**os.environ, **AUTO_UPDATE_OFF}


def brief(arguments, cwd, seconds, keep_output, umask, with_errors=False):
    """Run a short preflight command in its own group; return (exit, output).

    The output is standard output, followed by standard error with_errors. The
    command runs in cli_environment().
    """
    try:
        process = subprocess.Popen(
            arguments, cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if keep_output else subprocess.DEVNULL,
            stderr=subprocess.STDOUT if with_errors else subprocess.DEVNULL,
            start_new_session=True, umask=umask, env=cli_environment())
    except OSError:
        return None, None
    try:
        output, _ = process.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        signal_group(process.pid, signal.SIGKILL)
        try:
            process.wait(timeout=KILL_CHECK_SECONDS)
        except subprocess.TimeoutExpired:
            pass  # A process it may not signal does not hold the helper.
        if process.stdout is not None:
            process.stdout.close()
        return None, None
    finally:
        clear_group(process)
    return process.returncode, output


def installed_version(agy, cwd, umask):
    code, output = brief([agy, *VERSION_ARGUMENTS], cwd, PREFLIGHT_SECONDS["version"], True,
                         umask)
    if code != SUCCESS_EXIT or not output:
        return None
    return parse_version(output)


def read_version(agy, cwd, umask):
    """One reading of the installed program's version, which settle_version weighs.

    It keeps the program's path, the identity of the program file it read, and
    the version. The identity is None when the file was missing, or when an
    update replaced it during the read, because that version belongs to no one
    file; the version is None when it could not be read.
    """
    before = program_identity(agy)
    version = installed_version(agy, cwd, umask)
    unchanged = before is not None and program_identity(agy) == before
    return {"path": agy, "identity": before if unchanged else None, "version": version}


def help_options(agy, cwd, umask):
    """The options the installed CLI's help lists, or None when they cannot be read."""
    code, output = brief([agy, *HELP_ARGUMENTS], cwd, PREFLIGHT_SECONDS["options"], True,
                         umask, with_errors=True)
    if code != SUCCESS_EXIT or not output:
        return None
    return listed_options(bytes(output).decode("utf-8", "replace"))


def version_named(version):
    return f"agy {Withholding()(version)}" if version else "agy (version not read)"


def sign_in_status(agy, cwd, umask):
    # The status text names the account; it is discarded unread.
    code, _ = brief([agy, *SIGN_IN_STATUS_ARGUMENTS], cwd, PREFLIGHT_SECONDS["sign_in"], False,
                    umask)
    if code == SIGNED_IN_EXIT:
        return "signed_in"
    if code == NOT_SIGNED_IN_EXIT:
        return "not_signed_in"
    return "unknown"


def offered_models(agy, cwd, umask):
    code, output = brief([agy, *MODELS_ARGUMENTS], cwd, PREFLIGHT_SECONDS["models"], True,
                         umask)
    if code != SUCCESS_EXIT or output is None:
        raise Refusal("refused", "models_unavailable",
                      "The installed CLI's model listing could not be read; nothing was sent.")
    offered = parse_models(output.decode("utf-8", "replace"))
    if not offered:
        raise Refusal("refused", "models_unavailable",
                      "The installed CLI listed no models; nothing was sent.")
    return offered


def preflight(request, result, umask, conversation, observed):
    """Check what the turn needs; return the program and whether the turn
    requests a log. The checks' reading of the version goes into observed.

    The version is recorded, never compared: no version stops a send.
    """
    agy = shutil.which(AGY)
    if agy is None:
        raise Refusal("refused", "harness_unavailable", "agy is not on PATH; nothing was sent.")
    if not os.path.isabs(agy):
        # A PATH entry can be relative to the caller's folder. Every start runs
        # in the workspace, where the same path could lead to another program.
        agy = os.path.join(os.getcwd(), agy)
    result["agy"]["path"] = agy
    workspace = request["workspace"]
    observed["checks"] = read_version(agy, workspace, umask)
    # No worker has started, so a refusal names the version the checks read.
    settle_version(result, observed)
    listed = help_options(agy, workspace, umask)
    # Help that lists no option in the form this helper reads cannot tell what
    # is missing, so it stops nothing; the run's own refusal would still show.
    # The log option serves only extras, so the turn needs every option but it.
    log_requested = listed is None or LOG_OPTION in listed
    if listed is not None:
        needed = turn_options(turn_arguments(agy, request, None, conversation))
        missing = [option for option in needed if option not in listed]
        if missing:
            result["cli_missing"] = {"options": missing}
            raise Refusal("cli_incompatible", "option_missing",
                          f"The installed {version_named(result['agy']['version'])} does not "
                          "list in its help these options that this turn needs: "
                          f"{', '.join(missing)}. Nothing was sent.")
    status = sign_in_status(agy, workspace, umask)
    result["sign_in"]["before"] = status
    if status == "not_signed_in":
        raise Refusal("sign_in_required", "not_signed_in")
    if status != "signed_in":
        raise Refusal("refused", "sign_in_status_unavailable",
                      "The sign-in status could not be read; nothing was sent.")
    offered = offered_models(agy, workspace, umask)
    selection = result["selection"]
    efforts = (slug_effort(slug, request["model"]) for slug in offered)
    selection["offered_efforts"] = sorted(effort for effort in efforts if effort)
    # The slug alone is not enough: gemini-4-neon at pro-high spells the listed
    # gemini-4-neon-pro-high, which is another model's selection.
    selection["offered"] = (selection["slug"] in offered
                            and slug_effort(selection["slug"], request["model"])
                            == request["effort"])
    if not selection["offered"]:
        raise Refusal("unsupported_selection", "selection_not_offered")
    selection["label"] = offered[selection["slug"]]
    return agy, log_requested


def incompatible_detail(result, reason):
    """The detail of a run that found something the helper needs gone, or None."""
    if reason not in ("option_rejected", "result_field_missing"):
        return None
    names = ", ".join(next(iter(result["cli_missing"].values())))
    found = ("refused these options, which this helper passes" if reason == "option_rejected"
             else "returned a result without these fields in their documented form, which "
             "this helper needs")
    return (f"The CLI that ran, {version_named(result['agy']['version'])}, {found}: {names}. "
            "Any result it returned is kept.")


def settle_version(result, observed):
    """Record a result's agy.version and agy.version_read; no other code writes them.

    It decides from observations alone, so every result reaches the same
    verdict for the same facts, whichever code produced it: launch, the exit
    after a helper failure, a refusal before the start, and a result rebuilt
    from the records. observed holds only what was seen:

    - checks: the checks' reading, as read_version returns it;
    - started_from: present once a worker may have started, the identity of
      the program file it started from, or None when that is not known;
    - after_run: a reading taken after the run, in the same form as checks.

    Before any worker starts, the result carries the checks' reading. Once one
    may have started, a reading counts only when it is of the program file
    that the worker started from: the checks' as during_checks, or else one
    taken after the run as after_run. Otherwise both are None.
    """
    def version_of(reading, identity):
        """The version that a reading took of the file with this identity, or None."""
        if not isinstance(reading, dict) or identity is None:
            return None
        version = reading.get("version")
        return version if reading.get("identity") == identity and nonempty(version) else None

    checks = observed.get("checks") or {}
    if "started_from" in observed:
        started = observed["started_from"]
        during = version_of(checks, started)
        after = version_of(observed.get("after_run"), started)
    else:
        during, after = version_of(checks, checks.get("identity")), None
    result["agy"]["version"], result["agy"]["version_read"] = (
        (during, "during_checks") if during else (after, "after_run") if after
        else (None, None))


def continuation_target(root, writer, request):
    """The earlier operation's conversation, and its recorded turn count or None.

    A count of 0 says nothing of how many turns the conversation holds, so it
    gives no count to compare, the same as a result without one.
    """
    directory = operation_directory(root, writer, request["previous_operation_id"])
    try:
        previous_request = read_json(directory / "request.json")
    except FileNotFoundError:
        raise Refusal("refused", "previous_operation_unknown",
                      "No operation with that identity is retained in this capture root.")
    except (OSError, ValueError):
        raise Refusal("refused", "previous_operation_unreadable")
    if not isinstance(previous_request, dict) or previous_request.get("owner") != request["owner"]:
        raise Refusal("refused", "previous_owner_mismatch",
                      "Only the owner of the earlier operation continues its conversation.")
    try:
        previous = read_json(directory / "result.json")
    except FileNotFoundError:
        raise Refusal("refused", "previous_conversation_unavailable",
                      "The earlier operation has no final result; read it with `show`.")
    except (OSError, ValueError):
        raise Refusal("refused", "previous_operation_unreadable")
    conversation = previous.get("conversation_id") if isinstance(previous, dict) else None
    if (not nonempty(conversation) or previous.get("continuity") == "different"
            or previous.get("operation_id") != request["previous_operation_id"]):
        raise Refusal("refused", "previous_conversation_unavailable",
                      "The earlier operation retained no conversation that this caller started.")
    harness = previous.get("harness")
    turns = harness.get("num_turns") if isinstance(harness, dict) else None
    return conversation, (turns if type(turns) is int and turns >= 1 else None)


class Sink:
    def __init__(self, limit):
        self.limit = limit
        self.data = bytearray()
        self.dropped = 0

    def add(self, chunk):
        room = max(0, self.limit - len(self.data))
        self.data += chunk[:room]
        self.dropped += max(0, len(chunk) - room)


class EventSink(Sink):
    """The turn's standard output without its progress events, which no record
    keeps: they hold the worker's tool arguments, its tool output, and its
    response as it is written, and a long turn's could fill the room that its
    result needs. A line that is longer than the limit, or an event that cannot
    be read, is dropped whole."""

    def __init__(self, limit):
        super().__init__(limit)
        self.line = Sink(limit)

    def add(self, chunk):
        *ended, rest = chunk.split(b"\n")
        for piece in ended:
            self.line.add(piece + b"\n")
            self.end_line()
        self.line.add(rest)

    def end_line(self):
        line, self.line = self.line, Sink(self.limit)
        kind = "unreadable" if line.dropped else output_line_kind(line.data)
        if kind == "unreadable":
            self.dropped += len(line.data) + line.dropped
        elif kind == "kept":
            super().add(line.data)


def supervise(process, message, deadline, state):
    """Send the worker its message, wait for its own exit, keep its output
    within bounds, and stop it if needed.

    The last value returned says whether the whole message was sent.
    """
    stdout, stderr = EventSink(STDOUT_LIMIT), Sink(STDERR_LIMIT)
    selector = None
    unsent = memoryview(message)

    def end_input():
        """Close the worker's standard input; what is unsent by then stays unsent."""
        if process.stdin.closed:
            return
        if selector is not None and process.stdin in selector.get_map():
            selector.unregister(process.stdin)
        process.stdin.close()

    def send():
        """Send what the pipe takes now, and end the input after the last of it."""
        nonlocal unsent
        try:
            unsent = unsent[os.write(process.stdin.fileno(), unsent):]
        except BlockingIOError:
            return
        except OSError:
            # The worker reads no more, so the rest stays unsent. Its own
            # result or exit says why.
            end_input()
            return
        if not unsent:
            end_input()

    def pump(timeout):
        if selector is None or not selector.get_map():
            time.sleep(timeout)
            return
        for key, _ in selector.select(timeout):
            if key.fileobj is process.stdin:
                send()
                continue
            try:
                chunk = os.read(key.fileobj.fileno(), 65536)
            except BlockingIOError:
                continue
            if chunk:
                key.data.add(chunk)
            else:
                selector.unregister(key.fileobj)

    def stop():
        end_input()
        signal_group(process.pid, signal.SIGTERM)
        end = time.monotonic() + TERMINATE_GRACE_SECONDS
        while process.poll() is None and time.monotonic() < end:
            pump(0.1)
        if process.poll() is not None:
            return "terminate"
        signal_group(process.pid, signal.SIGKILL)
        try:
            process.wait(timeout=KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            return "kill_unconfirmed"
        return "kill"

    stopped_by = None
    interrupted = False
    try:
        # The worker already runs, so a failure here must reach the stop below.
        selector = selectors.DefaultSelector()
        for stream, sink in ((process.stdout, stdout), (process.stderr, stderr)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, sink)
        os.set_blocking(process.stdin.fileno(), False)
        selector.register(process.stdin, selectors.EVENT_WRITE)
        while process.poll() is None:
            if state.interrupted:
                interrupted = True
                stopped_by = stop()
                break
            if time.monotonic() >= deadline:
                stopped_by = stop()
                break
            pump(0.2)
        end_input()
        end = time.monotonic() + DRAIN_SECONDS
        while selector.get_map() and time.monotonic() < end:
            pump(0.1)
        stdout.end_line()
    except BaseException:
        if process.poll() is None:
            stop()
        raise
    finally:
        end_input()
        if selector is not None:
            selector.close()
        process.stdout.close()
        process.stderr.close()
        remaining = clear_group(process)
    return stdout, stderr, stopped_by, interrupted, remaining, not unsent


def read_log(path):
    """The log's facts, keeping only the allowlisted lines; None if it is unreadable.

    Only the first LOG_READ_LIMIT bytes are read, up to their last full line;
    "complete" says whether that was the whole log.
    """
    try:
        with open(path, "rb") as handle:
            data = handle.read(LOG_READ_LIMIT + 1)
    except OSError:
        return None
    complete = len(data) <= LOG_READ_LIMIT
    if not complete:
        data = data[:LOG_READ_LIMIT].rpartition(b"\n")[0]
    facts = log_facts(data.decode("utf-8", "replace"))
    facts["complete"] = complete
    return facts


CANNOT_SHOW = "cannot show whether the worker loaded a skill or called a connector tool"
WORKSPACE_ROLE, ADDED_ROLE = "workspace", "added folder {number}"
WITHHELD_PATH = "withheld"
CALL_ENDINGS = {
    "done": "marked done, as an observed call that ran ended",
    "error": "refused or failed, with no success seen; it may still have reached the server",
    "unknown": ("ending not shown, since the calls made in its step did not all end the same "
                "way; it may have reached the server"),
}
ENDED = {STEP_DONE: "done", STEP_ERROR: "error", None: "unknown"}


def activity(skills, others, calls, statement):
    return {"source": "cli-transcript",
            "loaded_skills": skills, "other_skill_files": others,
            "connector_tool_calls": calls, "statement": statement}


def unknown_activity(statement):
    """A worker_activity that shows neither skill loads nor connector calls, and says why."""
    return activity(None, None, None, statement)


def reported_turn(result):
    """Whether this run's report named a conversation and, when it counted the
    conversation's turns, at least one."""
    turns = result["harness"]["num_turns"]
    return result["continuity"] != "unobserved" and (turns is None or turns >= 1)


def finished_turn(result, whole_task_sent):
    """Whether the helper sent the whole task, and the CLI reported this run's
    turn as finished and ended by itself."""
    harness, process = result["harness"], result["worker_process"]
    return (whole_task_sent
            and harness["status"] == SUCCESS_STATUS and harness["finished_reason"] is None
            and process["exit_status"] == SUCCESS_EXIT and process["stopped_by"] is None)


def no_new_turn(result, previous_turns):
    """Whether the CLI's count shows no turn after the earlier operation's, in a
    conversation not seen to change: another conversation's count is not
    compared with it."""
    turns = result["harness"]["num_turns"]
    return (previous_turns is not None and result["continuity"] != "different"
            and turns is not None and turns <= previous_turns)


def plural(count, noun):
    return f"{count} {noun}{'s' if count != 1 else ''}"


def activity_statement(skills, others, calls, turns, earlier, finished):
    """The activity in words: what was looked for and found, and what it does not cover.

    earlier is the earlier operation's turn count, or None, and finished is
    finished_turn's answer. It is written only for a last turn that opened
    after this run's worker started. Each name and path that a worker or a
    repository chose is quoted, so that none can read as the helper's words.
    """
    def place(path):
        return path if path == WITHHELD_PATH else json.dumps(path)

    read, call = SKILL_READ[0], CONNECTOR_CALL[0]
    opening = (f"In this operation's turn, turn {turns} of the conversation, the CLI's "
               "conversation transcript shows")
    shown = [json.dumps(entry["skill"])
             + (f" from plugin {json.dumps(entry['plugin'])}" if entry["plugin"] else "")
             + f" ({entry['found_in']}: {place(entry['path'])})" for entry in skills]
    sentences = [f"{opening} the worker completing {read} reads of the {SKILL_FILE} of these "
                 "skills: " + ", ".join(shown) + "." if shown
                 else f"{opening} no completed {read} of a {SKILL_FILE} in the skill folders "
                      "that this helper recognizes for this request's folders."]
    if others:
        kept = [f"{place(entry['path'])} ({entry['found_in']})"
                for entry in others if entry["path"]]
        if outside := len(others) - len(kept):
            kept.append(f"{plural(outside, 'file')} outside the working and added folders that "
                        "this request names")
        sentences.append(f"It also shows completed {read} reads of a {SKILL_FILE} outside the "
                         "skill folders that this helper recognizes, not counted as skills: "
                         + ", ".join(kept) + ".")
    if calls:
        sentences.append(f"It shows these {call} calls: " + ", ".join(
            f"{json.dumps(entry['server'])}/{json.dumps(entry['tool'])} "
            f"({CALL_ENDINGS[entry['ended']]})"
            for entry in calls) + ".")
    else:
        sentences.append(f"It shows no {call} call.")
    if not finished:
        sentences.append("This turn was not taken as finished, so the transcript may lack its "
                         "last steps.")
    sentences.append("The report covers only this turn, so an earlier turn, including one "
                     "that another run made or that was stopped, is not in it.")
    if earlier is not None and turns > earlier + 1:
        sentences.append(f"The earlier operation's result recorded {plural(earlier, 'turn')}, "
                         f"so another run made at least {plural(turns - earlier - 1, 'turn')} "
                         f"since; turn {turns} opened after this run's worker started.")
    sentences.append(f"It covers only {read} reads of a {SKILL_FILE} and {call} calls, not "
                     "shell commands, file writes, or other tools.")
    return " ".join(sentences)


def within(path, folder):
    """Whether a normalized absolute path lies in a folder, judged by its name alone."""
    return os.path.commonpath([path, folder]) == folder


def plain(path):
    """An absolute path normalized by its name alone, with one leading slash."""
    return os.sep + os.path.normpath(path).lstrip(os.sep)


def both_paths(path, strict=False):
    """An absolute path as given and with its links followed; none for a relative one.

    strict raises OSError when its links cannot be followed to something there.
    """
    if not os.path.isabs(path):
        return ()
    return tuple(dict.fromkeys((plain(path), os.path.realpath(path, strict=strict))))


def home_folders():
    """The run's own home folders and every other account's, as two sets, each
    folder by both of its paths.

    A home folder is the run's HOME or one that the system's user database
    lists for an account; the run's own are HOME and its own account's. A
    listed "/" is left out, since it would hold every path.
    """
    def folders(paths):
        return {form for path in paths for form in both_paths(path)}

    try:
        account = [pwd.getpwuid(os.getuid()).pw_dir]
    except KeyError:
        account = []
    own = folders([os.path.expanduser("~"), *account])
    return own, folders(entry.pw_dir for entry in pwd.getpwall()) - own - {os.sep}


class Folders:
    """The folders that place this turn's reads, and the home folders, each by
    both of its paths, since the CLI may record either.

    They are read before the worker starts, which can change what a link leads
    to and where a repository begins.
    """

    def __init__(self, request):
        """Raises OSError when a folder that the request names is not there."""
        self.named = [(role, form) for role, folder in (
            (WORKSPACE_ROLE, request["workspace"]),
            *((ADDED_ROLE.format(number=number), folder) for number, folder
              in enumerate(request.get("additional_directories", []), 1)))
            for form in both_paths(folder, strict=True)]
        self.skill_roots = customization_folders(self.named)
        self.real = {root: os.path.realpath(root) for _, root in self.skill_roots.values()}
        self.home = both_paths(os.path.expanduser("~"))
        self.own_homes, self.other_homes = home_folders()
        self.closed = {root for _, root in self.skill_roots.values() if self.holds_a_home(root)}

    def holds_a_home(self, root):
        """Whether a folder is "/" or holds a home folder, by either of its paths."""
        return any(form == os.sep or any(home != form and within(home, form)
                                         for home in self.own_homes | self.other_homes)
                   for form in both_paths(root))

    def withhold(self, path, root):
        """Whether a file's path from root is withheld: root is "/" or holds a
        home folder, before the run or now, or the file lies in another
        account's home folder, or can no longer be found to tell."""
        try:
            forms = both_paths(path, strict=True)
        except (OSError, ValueError):
            return True
        return (root in self.closed or self.holds_a_home(root)
                or any(within(form, home) for form in forms for home in self.other_homes))


class Withholding:
    """Withheld values within one result, each distinct value numbered from 1 in
    order of first appearance, so that two different names stay different."""

    def __init__(self):
        self.numbers = {}

    def whole(self, value):
        """value as one withheld value."""
        return WITHHELD.format(number=self.numbers.setdefault(value, len(self.numbers) + 1))

    def __call__(self, value):
        """value with each token that holds an email address withheld."""
        return ACCOUNT_SHAPE.sub(lambda match: self.whole(match.group(0)), value)

    def path(self, path, root, folders):
        """A path in root as relative to it, with each name that holds an email
        address withheld; or WITHHELD_PATH where folders withholds it."""
        if folders.withhold(path, root):
            return WITHHELD_PATH
        return "/".join(self(part) for part in os.path.relpath(path, root).split(os.sep))


def turn_placement(opened, started_at):
    """Where the transcript places its last turn against this run's worker start,
    both read in UTC at whole seconds: "unreadable" when the turn's opening time
    cannot be read, "before" when it opened before the start, "crowded" when
    the turn before it is not shown to have opened before the start, and "own"."""
    start = utc_second(started_at)
    if opened[-1] is None:
        return "unreadable"
    if opened[-1] < start:
        return "before"
    if len(opened) > 1 and (opened[-2] is None or opened[-2] >= start):
        return "crowded"
    return "own"


PLACEMENT_STATEMENTS = {
    "unreadable": ("The CLI's conversation transcript does not show when its last turn opened, "
                   "so it cannot show which turn is this operation's, and this result {}."),
    "before": ("The CLI's conversation transcript shows its last turn opening before this "
               "run's worker started, so that turn is not this operation's, and this result {}."),
    "crowded": ("The CLI's conversation transcript does not show that the turn before its last "
                "opened before this run's worker started, so more than one turn may have opened "
                "since then, and it cannot show which is this operation's; this result {}."),
}


def read_activity(app_data, result, folders, whole_task_sent, previous_turns=None, unread=None):
    """The skills loaded and connector tools called in this turn, as its transcript shows.

    Returns (worker_activity, placement), where placement is turn_placement's
    answer for a transcript of the observed form, or None. folders is this
    run's Folders, made before its worker started. whole_task_sent is
    supervise's answer. unread says why
    this run's log was not read, or is None when it was. The activity is
    unknown, never none, when this run's report names no conversation, no turn,
    or no turn count, the CLI answered in a different conversation or its count
    shows no turn after the earlier operation's, the log was not read or names
    no app data folder, the transcript is missing, unreadable, or not of the
    form the adapter facts describe, its last turn is not shown to be this
    run's alone, or that turn finished without its answer being shown. Each
    place is kept as a folder's role and a path relative to
    that folder, or withheld, never as a host or home path.
    """
    hide = Withholding()
    conversation, turns = result["conversation_id"], result["harness"]["num_turns"]
    if not reported_turn(result):
        return unknown_activity("The CLI reported no conversation or no turn for this run, "
                                "so this result read no conversation transcript and "
                                f"{CANNOT_SHOW}."), None
    if result["continuity"] == "different":
        return unknown_activity("The CLI answered in a different conversation, which has no "
                                "earlier count to show which turn is this operation's, so this "
                                f"result {CANNOT_SHOW}."), None
    if turns is None:
        return unknown_activity("The CLI reported no turn count for this run, which this "
                                "helper needs to tell which turn of the conversation "
                                "transcript is this operation's, so this result "
                                f"{CANNOT_SHOW}."), None
    if no_new_turn(result, previous_turns):
        return unknown_activity(f"The earlier operation's result recorded "
                                f"{plural(previous_turns, 'turn')} and this run's CLI reported "
                                f"{turns}, so no turn after the earlier result's count was shown "
                                f"and this result {CANNOT_SHOW}."), None
    if unread is not None:
        return unknown_activity(f"{unread} The CLI's log is where this helper finds "
                                "the app data folder that keeps the conversation transcript, so "
                                f"this result found no transcript and {CANNOT_SHOW}."), None
    if not app_data:
        return unknown_activity("The part of the CLI's log that this helper read does not name "
                                "its app data folder, so this result found no conversation "
                                f"transcript and {CANNOT_SHOW}."), None
    path = transcript_path(app_data, conversation)
    data = None
    if path is not None:
        try:
            with open(path, "rb") as handle:
                data = handle.read(TRANSCRIPT_READ_LIMIT + 1)
        except OSError:
            # Reported below as a transcript that could not be read.
            pass
    if data is None or len(data) > TRANSCRIPT_READ_LIMIT:
        return unknown_activity("The CLI's conversation transcript could not be found or read "
                                f"in full, so this result {CANNOT_SHOW}."), None
    found = transcript_activity(data, turns)
    if found is None:
        return unknown_activity("The CLI's conversation transcript does not have the form that "
                                f"this helper reads, so this result {CANNOT_SHOW}."), None
    paths, found_calls, opened, unsettled, answered = found
    placement = turn_placement(opened, result["started_at"])
    if placement != "own":
        return unknown_activity(PLACEMENT_STATEMENTS[placement].format(CANNOT_SHOW)), placement
    finished = finished_turn(result, whole_task_sent)
    if finished and not answered:
        return unknown_activity("The CLI reported a finished turn, but its conversation "
                                "transcript ends before the worker's answer, so steps may be "
                                f"missing from it and this result {CANNOT_SHOW}."), placement
    if unsettled:
        return unknown_activity(f"The CLI's conversation transcript shows a {SKILL_READ[0]} of "
                                f"a {SKILL_FILE} among calls made in one step whose results did "
                                "not all end the same way, so it does not show whether that "
                                f"read completed, and this result {CANNOT_SHOW}."), placement
    if not all(os.path.isabs(path) for path in paths):
        return unknown_activity(f"The CLI's conversation transcript shows a completed "
                                f"{SKILL_READ[0]} of a {SKILL_FILE} by a path that is not "
                                "absolute, so this helper cannot tell which folder it came "
                                f"from, and this result {CANNOT_SHOW}."), placement
    found_skills, found_others, seen = [], [], set()
    for path in map(plain, paths):
        location = skill_location(path, folders.skill_roots, folders.home)
        role, root = location[:2] if location else next(
            ((role, folder) for role, folder in folders.named if within(path, folder)),
            (None, None))
        # One entry for each place read, by whichever of its paths. The root's
        # real path keeps two skills of one name two entries where a linked
        # folder has a different repository on each of its paths.
        place = (role, folders.real.get(root), os.path.relpath(path, root) if root else path)
        if place in seen:
            continue
        seen.add(place)
        if location is None:
            found_others.append((role, path, root))
        else:
            found_skills.append((path, *location))
    # Built in the result's order, so withheld values are numbered as they appear.
    skills = [{"skill": hide(name), "plugin": plugin and hide(plugin), "found_in": role,
               "path": hide.path(path, root, folders)}
              for path, role, root, plugin, name in found_skills]
    others = [{"found_in": role, "path": root and hide.path(path, root, folders)}
              for role, path, root in found_others]
    calls = [{"server": hide(server), "tool": hide(tool), "ended": ENDED[status]}
             for server, tool, status in found_calls]
    return activity(skills, others, calls,
                    activity_statement(skills, others, calls, turns, previous_turns,
                                       finished)), placement


def classify(result, report, code, stopped_by, interrupted, previous, whole_task_sent):
    """Name the outcome; previous is the earlier operation's (conversation, turns) or None.

    The turn's own status and finish come first, so a turn that failed or was
    cut short keeps that outcome whichever needed fields its result lacks. Only
    a turn that otherwise finished must carry every needed field, and only one
    whose whole task was sent completes.
    """
    harness = result["harness"]
    conversation = None
    if report is not None:
        turn = read_turn(report)
        harness.update(status=turn["status"], error=turn["error"],
                       finished_reason=turn["finished_reason"], num_turns=turn["num_turns"],
                       duration_seconds=turn["duration_seconds"])
        result["usage"] = turn["usage"]
        result["response"] = turn["response"]
        result["result_fields_not_observed"] = missing_result_fields(report)
        conversation = turn["conversation_id"] if nonempty(turn["conversation_id"]) else None
    previous_conversation, previous_turns = previous or (None, None)
    if previous_conversation is None:
        result["conversation_id"] = conversation
        result["continuity"] = "new" if conversation else "unobserved"
    else:
        result["conversation_id"] = conversation or previous_conversation
        result["continuity"] = ("unobserved" if conversation is None
                                else "same" if conversation == previous_conversation
                                else "different")
    status, finished = harness["status"], harness["finished_reason"]
    if interrupted:
        return "lost", "helper_interrupted"
    if stopped_by:
        return "wait_expired", "worker_stopped_at_deadline"
    if code is None or code < 0:
        return "lost", "worker_ended_by_signal"
    if report is None:
        return "lost", "result_unreadable"
    if finished == PRINT_TIMEOUT_FINISH:
        return "wait_expired", "harness_print_timeout"
    if finished not in (None, ERROR_FINISH):
        return "lost", "unrecognized_finish"
    if status == ERROR_STATUS or code != SUCCESS_EXIT or finished == ERROR_FINISH:
        return "failed", "harness_reported_failure"
    missing = result["result_fields_not_observed"]
    if missing:
        result["cli_missing"] = {"result_fields": missing}
        return "cli_incompatible", "result_field_missing"
    if status == SUCCESS_STATUS:
        if not reported_turn(result):
            return "lost", "no_worker_turn"
        if result["continuity"] == "different":
            return "lost", "conversation_changed"
        if no_new_turn(result, previous_turns):
            return "lost", "no_worker_turn"
        if not whole_task_sent:
            return "lost", "task_not_fully_sent"
        return "completed", "worker_turn_finished"
    return "lost", "unrecognized_status"


def mailbox_observe(mailbox, request, result, observations, evidence):
    try:
        mailbox.observe_many(request["message_id"], request["attempt_id"], evidence, observations)
        result["mailbox"]["observed"] += [kind for kind, _ in observations]
    except (MailboxError, sqlite3.Error) as error:
        result["mailbox"]["error"] = str(error)
        return False
    return True


def observe_outcome(writer, directory, mailbox, request, result, outcome, reason, observations):
    """Record the attempt's last mailbox entries, citing a record kept before them.

    The final result is saved after these entries, and its save can fail. When
    this record cannot be kept either, the entries cite the claim or request
    record, and their own text says what was observed.
    """
    evidence = result["refs"].get("claim") or result["refs"]["request"]
    try:
        writer.write_json(directory / "outcome.json", {
            "attempt_id": request["attempt_id"],
            "worker_started": result["worker_process"]["started"],
            "outcome": outcome, "reason": reason,
            "conversation_id": result["conversation_id"]})
        evidence = result["refs"]["outcome"] = str(directory / "outcome.json")
    except (StorageRefusal, OSError) as error:
        result["refs"]["outcome"] = f"not retained: {error}"
    mailbox_observe(mailbox, request, result, observations, evidence=evidence)


def unreadable_operation(error, request):
    return command_refusal("operation_unreadable",
                           f"The operation's records could not be read: {error}", request)


def run_operation(root, request, state):
    """Start the operation, or report what its retained records establish.

    A refusal here that settles nothing about the operation reports task_sent
    null: only the invocation that writes the request record, and the records
    it leaves, can establish that the task was not sent.
    """
    try:
        writer = capture_writer(root)
        directory = operation_directory(root, writer, request["operation_id"])
        directory.mkdir(mode=0o700, exist_ok=True)
    except (StorageRefusal, OSError) as error:
        return command_refusal("capture_root_refused", str(error), request)
    try:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        return unreadable_operation(error, request)
    try:
        held = lock(descriptor, fcntl.LOCK_EX, LOCK_ATTEMPTS)
        try:
            if retained_records(directory) or not held:
                return read_operation(directory, request, running=not held)
        except OSError as error:
            return unreadable_operation(error, request)
        return start_operation(root, writer, directory, request, state)
    finally:
        os.close(descriptor)


def read_operation(directory, request, running):
    """A repeated run: the retained result, or a conflict that settles nothing."""
    retained = retained_request(directory)
    if retained is not None and retained != request:
        return command_refusal(
            "operation_conflict", "This operation identity already holds a different "
            "request. Read that operation with show and reconcile it.", request)
    return retained_result(directory, request["operation_id"], running,
                           matched=retained is not None)


def start_operation(root, writer, directory, request, state):
    # The folders are checked only for a new operation, so that a repeated run
    # still returns the retained result after they are gone.
    missing = missing_directories(request)
    if missing:
        return command_refusal("invalid_request",
                               "These folders do not exist: " + ", ".join(missing), request)
    try:
        writer.write_json(directory / "request.json", request)
    except (StorageRefusal, OSError) as error:
        return command_refusal("capture_failed",
                               f"The request record could not be retained: {error}", request)
    result = base_result(request)
    result["refs"]["request"] = str(directory / "request.json")
    result["refs"]["result"] = str(directory / "result.json")
    # What this invocation sees of the program, kept in memory for settle_version.
    observed = {}
    try:
        execute(root, writer, directory, request, result, state, observed)
    except Refusal as refusal:
        conclude(result, refusal.outcome, refusal.reason, refusal.detail)
    except Exception as error:  # Retain an outcome for any unexpected failure.
        started = result["worker_process"]["started"]
        conclude(result, "lost" if started else "refused", "helper_failed",
                 f"The helper failed: {type(error).__name__}: {error}")
        result["task_sent"] = "possibly" if started else "no"
        if started:
            may_have_started(result)
    # However the operation ended, its version comes from what this invocation
    # observed, so a tie it made at the start holds even when no record keeps it.
    settle_version(result, observed)
    try:
        writer.write_json(directory / "result.json", result)
    except (StorageRefusal, OSError) as error:
        result["refs"].pop("result", None)
        result["detail"] = f"{result['detail']} The result was not retained: {error}"
    return result


def execute(root, writer, directory, request, result, state, observed):
    previous = None
    if "previous_operation_id" in request:
        previous = continuation_target(root, writer, request)
    conversation = previous[0] if previous else None
    program = preflight(request, result, state.umask, conversation, observed)
    check_interrupt(state)
    recipient = {"thread_id": "antigravity:" + (conversation or "new-conversation"),
                 "host_id": "local"}
    message = {key: request[key] for key in (
        "message_id", "sender", "owner", "payload", "authority_ref", "holds", "correlation_id")}
    message["recipient"] = recipient
    try:
        mailbox = Mailbox(request["mailbox"])
    except (MailboxError, sqlite3.Error, OSError) as error:
        raise Refusal("refused", "mailbox_unavailable", str(error))
    try:
        try:
            mailbox.plan(message)
            claim = mailbox.claim(request["message_id"], request["attempt_id"], request["actor"],
                                  request.get("after_attempt"), request.get("decision_ref"))
        except (MailboxError, sqlite3.Error) as error:
            raise Refusal("refused", "mailbox_refused", str(error))
        if not claim["claimed"]:
            raise Refusal("refused", "attempt_not_claimed",
                          "The mailbox already holds this attempt or admits no new one; this "
                          "operation sent nothing. Reconcile the existing attempt.")
        result["mailbox"]["claimed"] = True
        try:
            launch(writer, directory, request, result, state, program, mailbox, previous,
                   observed)
        except BaseException as error:
            if not result["worker_process"]["started"]:
                # A claimed attempt whose worker never started ends in a
                # conclusive entry, so the owning task can decide a later attempt.
                # A helper killed before this point leaves it to the caller, as
                # the reference says.
                reason = error.reason if isinstance(error, Refusal) else "helper_failed"
                observe_outcome(
                    writer, directory, mailbox, request, result, "refused", reason,
                    [("refused", reason), ("not_delivered", "The worker did not start.")])
            raise
    finally:
        mailbox.close()


def record_worker(writer, directory, result, pid, started_from):
    """Retain the worker's process group, so that show can tell whether it still runs,
    and the identity of the program it started from.

    It runs between the worker's start and its supervision, so it never raises.
    """
    try:
        writer.write_json(directory / "worker.json", {
            "process_group": pid, "leader_start": process_start(pid),
            "started_at": result["started_at"],
            "started_from": list(started_from) if started_from else None})
        result["refs"]["worker"] = str(directory / "worker.json")
    except Exception as error:
        result["refs"]["worker"] = f"not retained: {error}"


def launch(writer, directory, request, result, state, program, mailbox, previous, observed):
    """Start the worker once, supervise it, and conclude the result.

    program is the CLI's path and whether the turn requests a log. observed
    holds the checks' reading; launch adds the identity of the program file the
    worker started from and any reading after the run, from which
    settle_version decides the version. Before the worker starts, an interrupt
    or a storage or process failure raises Refusal. Once it has started,
    worker_process.started is true, and an unexpected error propagates only
    after supervise has stopped the worker.
    """
    agy, log_requested = program
    checks = observed["checks"]
    conversation = previous[0] if previous else None
    log_directory = log_path = None
    try:
        try:
            if log_requested:
                log_directory = Path(tempfile.mkdtemp(prefix="antigravity-worker-"))
                log_path = log_directory / "agy.log"
            arguments = turn_arguments(agy, request, log_path, conversation)
            message = task_message(request["payload"])
            folders = Folders(request)
            check_interrupt(state)
            # The operation directory and its request record, made under the
            # operation's lock, keep any later invocation from starting this
            # worker. The claim record marks that the worker may have started.
            writer.write_json(directory / "claim.json", {
                "operation_id": request["operation_id"], "attempt_id": request["attempt_id"],
                "conversation_id": conversation, "claimed_at": now(),
                "arguments": arguments[1:],
                # The checks' reading, so that a result rebuilt from the records
                # decides its version from what this invocation observed: the
                # version they read, null when it could not be read, and the
                # identity of the program file they read it from, null when an
                # update replaced that file during the read.
                "agy_path": checks["path"], "agy_version": checks["version"],
                "version_read_from": (list(checks["identity"]) if checks["identity"]
                                      else None),
            })
            result["refs"]["claim"] = str(directory / "claim.json")
            # The claim record, which exists, is the evidence for the start.
            if not mailbox_observe(mailbox, request, result, [
                    ("unknown", "The worker is starting; the task may be sent.")],
                    evidence=result["refs"]["claim"]):
                raise Refusal("refused", "mailbox_observation_failed", result["mailbox"]["error"])
            check_interrupt(state)
            result["started_at"] = now()
            started = time.monotonic()
            before_start = program_identity(agy)
            process = subprocess.Popen(
                arguments, cwd=request["workspace"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                umask=state.umask, env=cli_environment())
        except (StorageRefusal, OSError) as error:
            raise Refusal("refused", "worker_start_failed", str(error)) from error
        # The worker's program file is known only when the same one is there on
        # both sides of the start; one replaced in between leaves it unknown.
        started_from = observed["started_from"] = (
            before_start if program_identity(agy) == before_start else None)
        result["worker_process"]["started"] = True
        result["task_sent"] = "possibly"
        record_worker(writer, directory, result, process.pid, started_from)
        deadline = started + request["wait_seconds"] + SHUTDOWN_GRACE_SECONDS
        stdout, stderr, stopped_by, interrupted, remaining, whole_task_sent = supervise(
            process, message, deadline, state)
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        result["ended_at"] = now()
        code = process.returncode
        result["worker_process"].update(
            exit_status=code if code is not None and code >= 0 else None,
            signal=-code if code is not None and code < 0 else None,
            stopped_by=stopped_by, remaining_processes=remaining)
        report = parse_report(stdout.data)
        outcome, reason = classify(result, report, code, stopped_by, interrupted, previous,
                                   whole_task_sent)
        result["harness"]["agy_error"] = reported_error(stderr.data)
        # The CLI can refuse only an option that this turn passed it.
        passed = turn_options(arguments)
        rejected = [option for option in rejected_options(stderr.data) if option in passed]
        if (outcome, reason) == ("lost", "result_unreadable") and code != SUCCESS_EXIT and rejected:
            outcome, reason = "cli_incompatible", "option_rejected"
            result["cli_missing"] = {"options": rejected}
        settle_version(result, observed)
        if (result["agy"]["version"] is None and started_from is not None
                and program_identity(agy) == started_from):
            # The checks read no version of the program the worker started
            # from, which is still the file there, so read its version now.
            observed["after_run"] = read_version(agy, request["workspace"], state.umask)
            settle_version(result, observed)
        if outcome == "failed" or (outcome == "lost" and reason == "result_unreadable"
                                   and code not in (SUCCESS_EXIT, None)):
            status = sign_in_status(agy, request["workspace"], state.umask)
            result["sign_in"]["after"] = status
            if status == "not_signed_in":
                outcome, reason = "sign_in_required", "sign_in_lost_during_run"
        facts = read_log(log_path) if log_requested else None
        # Why the log was not read, or None when it was. Every reason that
        # depends on the log is taken from this one value.
        unread = None if facts else LOG_UNREADABLE if log_requested else NO_LOG_REQUESTED
        kept, labels, mode, app_data = (
            (facts["kept"], facts["labels"], facts["mode"], facts["app_data"]) if facts
            else ([], [], None, None))
        result["log_complete"] = facts["complete"] if facts else None
        result["worker_activity"], placement = read_activity(
            app_data, result, folders, whole_task_sent, previous[1] if previous else None,
            unread)
        # A turn that the transcript shows opening before this worker started
        # is not this run's, whatever the count says.
        if outcome == "completed" and placement == "before":
            outcome, reason = "lost", "no_worker_turn"
        conclude(result, outcome, reason, incompatible_detail(result, reason))
        result["task_sent"] = "yes" if outcome == "completed" else "possibly"
        result["model_observed"].update(
            labels=labels,
            # A label naming another model settles the comparison; labels that all
            # match settle it only when the whole log was read.
            matches_selection=(False if any(label != result["selection"]["label"]
                                            for label in labels)
                               else True if labels and result["log_complete"] else None))
        result["permission_mode"]["observed"] = mode
        result["extras_not_observed"] = extras_not_observed(result, unread)
        for key, name, data in (
                ("stdout", "worker.stdout", bytes(stdout.data)),
                ("stderr", "worker.stderr", bytes(stderr.data)),
                ("log", "worker-log.txt", "".join(line + "\n" for line in kept).encode())):
            try:
                writer.write(directory / name, data)
                result["refs"][key] = str(directory / name)
            except (StorageRefusal, OSError) as error:
                result["refs"][key] = f"not retained: {error}"
        if stdout.dropped or stderr.dropped:
            result["output_truncated"] = {"stdout_bytes": stdout.dropped,
                                          "stderr_bytes": stderr.dropped}
        summary = json.dumps({"outcome": outcome, "reason": reason,
                              "conversation_id": result["conversation_id"]}, sort_keys=True)
        # A finished turn is the worker's handling of the task. Whether the
        # response completes the task is the caller's to judge and record.
        observe_outcome(writer, directory, mailbox, request, result, outcome, reason,
                        [("submitted", summary), ("handled", summary)]
                        if outcome == "completed" else [("unknown", summary)])
    finally:
        if log_directory is not None:
            shutil.rmtree(log_directory, ignore_errors=True)


def retained_result(directory, operation_id, running, matched=True):
    """Report only what the retained records establish.

    matched is False when the caller's request could not be compared with an
    unreadable or incomplete retained request; its final result is then not
    read as this request's result. A record whose presence cannot be checked
    raises OSError, because its absence would establish more than is known.
    """
    problem = None
    if matched:
        try:
            final = read_json(directory / "result.json")
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            problem = f"The retained result could not be read: {error}."
        else:
            if isinstance(final, dict) and final.get("outcome") in OUTCOMES:
                return final
            problem = "The retained result is not a result record."
    request = retained_request(directory)
    if request is None:
        problem = problem or "The retained request could not be read or is incomplete."
        if not matched:
            problem += (" This request cannot be compared with it, so any final result was "
                        "not read; read the operation with show.")
    result = base_result(request) if request is not None else record_result(operation_id)
    result["refs"] = {key: str(directory / name) for key, name in RECORDS.items()
                      if record_exists(directory / name)}
    claimed = record_exists(directory / "claim.json")
    result["mailbox"]["claimed"] = True if claimed else None
    if running:
        result["worker_process"]["started"] = None
        conclude(result, "in_progress", "original_invocation_running")
        result["task_sent"] = "possibly"
        may_have_started(result)
    elif claimed:
        result["worker_process"].update(started=None, running=worker_running(directory))
        may_have_started(result)
        if problem and not matched:
            conclude(result, "lost", "retained_records_unreadable", problem)
        elif problem:
            conclude(result, "lost", "retained_records_unreadable",
                     f"{problem} {DETAILS['no_terminal_record']}")
        else:
            conclude(result, "lost", "no_terminal_record")
        result["task_sent"] = "possibly"
    elif problem:
        conclude(result, "refused", "retained_records_unreadable",
                 f"{problem} No claim record is retained, so the worker never started and "
                 "nothing was sent.")
    else:
        conclude(result, "refused", "interrupted_before_send")
    # Every rebuilt result, the shorter one included, takes its version from
    # the observations that the records hold. No reading after the run is
    # among them: only the final result keeps one.
    observed = recorded_observations(directory)
    settle_version(result, observed)
    if result["agy"]["version"] is not None:
        result["agy"]["path"] = observed["checks"]["path"]
    return result


def recorded_observations(directory):
    """The original invocation's observations that its records hold, in the
    form settle_version takes.

    The claim record holds the checks' reading and marks that a worker may
    have started; the worker record holds the identity of the program file it
    started from. A record that cannot be read holds nothing, and one written
    without these fields holds none of them.
    """
    try:
        claim = read_json(directory / "claim.json")
    except (OSError, ValueError):
        return {}
    if not isinstance(claim, dict):
        return {}
    try:
        worker = read_json(directory / "worker.json")
    except (OSError, ValueError):
        worker = None
    started = worker.get("started_from") if isinstance(worker, dict) else None
    observed = {"started_from": tuple(started) if isinstance(started, list) else None}
    path, read_from = claim.get("agy_path"), claim.get("version_read_from")
    if isinstance(path, str):
        observed["checks"] = {
            "path": path, "version": claim.get("agy_version"),
            "identity": tuple(read_from) if isinstance(read_from, list) else None}
    return observed


def run(arguments, state):
    try:
        request = json.loads(Path(arguments.input).read_bytes())
    except (OSError, ValueError) as error:
        return command_refusal("invalid_request", f"the request could not be read: {error}")
    try:
        validate(request)
    except Refusal as refusal:
        # Validation reads no record, so it never settles whether an earlier
        # invocation under this operation identity sent the task.
        return command_refusal(refusal.reason, refusal.detail, request)
    return run_operation(Path(arguments.root), request, state)


def show(arguments):
    named = {"operation_id": arguments.operation_id}
    if not nonempty(arguments.operation_id):
        return command_refusal("invalid_request", "operation_id must be a nonempty string")
    if not encodable(arguments.operation_id):
        return command_refusal("invalid_request", "operation_id is not valid Unicode")
    try:
        writer = capture_writer(arguments.root)
        directory = operation_directory(arguments.root, writer, arguments.operation_id)
    except (StorageRefusal, OSError) as error:
        return command_refusal("capture_root_refused", str(error), named)
    unknown = "No operation with that identity is retained in this capture root."
    try:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError:
        return command_refusal("operation_unknown", unknown, named)
    except OSError as error:
        return unreadable_operation(error, named)
    try:
        # Another reader holds the lock only briefly, as a repeated run does.
        running = not lock(descriptor, fcntl.LOCK_SH, LOCK_ATTEMPTS)
        try:
            if not retained_records(directory) and not running:
                return command_refusal("operation_unknown", unknown, named)
            return retained_result(directory, arguments.operation_id, running)
        except OSError as error:
            return unreadable_operation(error, named)
    finally:
        os.close(descriptor)


def parser():
    result = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    result.add_argument("--root", required=True,
                        help="existing private capture root that retains each operation")
    commands = result.add_subparsers(dest="command", required=True)
    start = commands.add_parser("run", help="run one operation, or return its retained result")
    start.add_argument("--input", required=True, help="UTF-8 JSON request file")
    retained = commands.add_parser("show", help="read one operation's retained result")
    retained.add_argument("operation_id")
    return result


def main(argv=None):
    state = State()
    # The helper's own records stay private; the CLI it starts keeps the caller's mask.
    state.umask = os.umask(0o077)
    previous = {}
    try:
        arguments = parser().parse_args(argv)
        try:
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                previous[number] = signal.signal(
                    number, lambda _number, _frame: setattr(state, "interrupted", True))
        except ValueError:
            pass  # Not the main thread; the caller keeps its own handlers.
        result = run(arguments, state) if arguments.command == "run" else show(arguments)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        os.umask(state.umask)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
