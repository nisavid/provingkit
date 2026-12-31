#!/usr/bin/env python3
"""Submit one peer envelope through an owned stdio `claude mcp serve` child.

A request addresses its recipient either by name, resolved in this attempt's
own `ListAgents` listing, or by a recipient-prepared `uds:` route that the
caller supplies. This source profile uses MCP 2024-11-05 negotiation; the
listing profile is limited to the observed `claude mcp serve` result: a JSON
object whose listing text is a peer heading and rows with no caller line.
Submission never establishes receiver receipt. A name or route is a caller
nomination, not authentication or permission. operation_seconds bounds
protocol I/O and the wait after closing the child's input; the signal steps
that follow, and reaping, may exceed it. No descendant closure is asserted.
"""
import argparse
from collections import Counter
import json
import math
import os
import re
import selectors
import sqlite3
import subprocess
import time

from native_codex_mailbox import Mailbox, MailboxError, text
from peer_message import serialize_peer_message


class InspectionError(ValueError):
    pass


class JsonRpcErrorReply(InspectionError):
    def __init__(self, response):
        super().__init__("invalid_jsonrpc")
        self.response = response


class PathRefusal(Exception):
    """A definite refusal before any SendMessage call, with its reason.

    `candidates` lists matching rows from this attempt's listing.
    """

    def __init__(self, reason, detail, candidates=None):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.candidates = candidates


# Close the child's input, then wait this long (within the deadline) for exit.
INPUT_CLOSE_GRACE_SECONDS = 3
# After SIGTERM, wait this long before SIGKILL; this wait may pass the deadline.
TERMINATE_GRACE_SECONDS = 2
ROUTE_PREFIX = "uds:"
REF_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SURROGATE_PATTERN = re.compile(r"[\ud800-\udfff]")
RECONCILIATION_FIELDS = frozenset({"after_attempt", "decision_ref"})


def utf16_units(value):
    return sum(2 if ord(character) > 0xFFFF else 1 for character in value)


def validate(request):
    base = {
        "message_id", "attempt_id", "actor", "recipient", "command",
        "evidence_ref", "limits",
    }
    if not isinstance(request, dict):
        raise InspectionError("invalid_request")
    keys = set(request)
    # A later attempt names the latest attempt and the caller's decision: both or neither.
    reconciliation = keys & RECONCILIATION_FIELDS
    if reconciliation:
        if reconciliation != RECONCILIATION_FIELDS or any(
            not isinstance(request[key], str) or not request[key].strip()
            for key in RECONCILIATION_FIELDS
        ):
            raise InspectionError("invalid_reconciliation")
        keys -= reconciliation
    if keys not in (base | {"target"}, base | {"name"}, base | {"name", "selection"}):
        raise InspectionError("invalid_request")
    for key in ("message_id", "attempt_id", "evidence_ref"):
        text(request[key], key)
    if len(json.dumps(request["attempt_id"], ensure_ascii=True)) > 256:
        raise InspectionError("attempt_id_limit")
    for key in ("actor", "recipient"):
        identity = request[key]
        if not isinstance(identity, dict) or identity.keys() != {"thread_id", "host_id"}:
            raise InspectionError("invalid_identity")
        for field in ("thread_id", "host_id"):
            text(identity[field], field)
    if "target" in request:
        target = request["target"]
        if not isinstance(target, str) or not target.startswith(ROUTE_PREFIX) or not target[4:]:
            raise InspectionError("invalid_nomination")
    else:
        name = request["name"]
        if name == "main":
            raise InspectionError("self_destination")
        if (
            not supported_listing_label(name) or unreadable_listing_label(name)
            # A name is never sent as a route: the sender does not look for one itself.
            or name.startswith(ROUTE_PREFIX)
        ):
            raise InspectionError("invalid_name")
        if "selection" in request:
            selection = request["selection"]
            if (
                not isinstance(selection, dict) or selection.keys() != {"ref"}
                or not isinstance(selection["ref"], str)
                or REF_PATTERN.fullmatch(selection["ref"]) is None
            ):
                raise InspectionError("invalid_selection")
    command = request["command"]
    if (
        not isinstance(command, list) or not command
        or any(not isinstance(item, str) or "\0" in item for item in command)
        or not os.path.isabs(command[0])
    ):
        raise InspectionError("invalid_command")
    limits = request["limits"]
    if not isinstance(limits, dict) or limits.keys() != {
        "operation_seconds", "stdout_bytes", "stderr_bytes",
    }:
        raise InspectionError("invalid_limits")
    seconds = limits["operation_seconds"]
    if (
        type(seconds) not in (int, float) or not 0 < seconds <= 60
        or not math.isfinite(seconds)
    ):
        raise InspectionError("invalid_limits")
    for key in ("stdout_bytes", "stderr_bytes"):
        if type(limits[key]) is not int or not 1 <= limits[key] <= 1048576:
            raise InspectionError("invalid_limits")


def encoded_frame(value):
    data = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
    # A source-profile ceiling for atomic Linux pipe writes, not a native peer limit.
    if len(data) > 4096:
        raise InspectionError("control_frame_limit")
    return data


def sendmessage_call(message, actor, target, identity=3):
    """Build the one SendMessage call frame for a planned message."""
    return {
        "jsonrpc": "2.0", "id": identity, "method": "tools/call",
        "params": {
            "name": "SendMessage",
            "arguments": {
                "to": target,
                "message": serialize_peer_message(message, actor),
            },
        },
    }


def name_destination(name, ref=None):
    """The SendMessage `to` for a name: bare, or `name [ref]` for a selected row."""
    return name if ref is None else f"{name} [{ref}]"


def request_destination(request):
    """The address checked before listing, including a reference when selected."""
    if "target" in request:
        return request["target"]
    selection = request.get("selection")
    return name_destination(request["name"], None if selection is None else selection["ref"])


def frame_fits(value):
    try:
        encoded_frame(value)
    except InspectionError:
        return False
    return True


# Recognized literal profile only: never evaluate arbitrary schema patterns.
DESTINATION_CONSTRAINTS = [
    {"pattern": r"^[^\n\r]*$"},
    {"pattern": r"^[\s\S]{0,300}$"},
]


def supports_sendmessage(tool):
    schema = tool["inputSchema"]
    properties = schema.get("properties")
    required = schema.get("required")
    if (
        not schema.keys() <= {
            "type", "properties", "required", "additionalProperties", "title", "description", "$schema",
        }
        or schema.get("$schema", "https://json-schema.org/draft/2020-12/schema")
        != "https://json-schema.org/draft/2020-12/schema"
        or schema.get("type") != "object"
        or not isinstance(properties, dict)
        or not {"to", "message"} <= properties.keys()
        or any(not isinstance(value, dict) for value in properties.values())
        or not isinstance(required, list) or len(required) != 2
        or any(not isinstance(item, str) for item in required)
        or set(required) != {"to", "message"}
        or schema.get("additionalProperties") is not False
        or any(
            name in schema and not isinstance(schema[name], str)
            for name in ("title", "description")
        )
    ):
        return False
    return all(
        properties[name].keys() <= (
            {"type", "title", "description", "default", "allOf"}
            if name == "to" else {"type", "title", "description", "default"}
        )
        and ("allOf" not in properties[name] or properties[name]["allOf"] == DESTINATION_CONSTRAINTS)
        and properties[name].get("type") == "string"
        and all(
            annotation not in properties[name]
            or isinstance(properties[name][annotation], str)
            for annotation in ("title", "description")
        )
        for name in ("to", "message")
    )


def supports_listagents(tool):
    """Recognize the catalog entry before calling ListAgents without arguments."""
    schema = tool["inputSchema"]
    properties = schema.get("properties")
    return (
        schema.keys() <= {"type", "properties", "required", "additionalProperties",
                          "title", "description", "$schema"}
        and schema.get("$schema", "https://json-schema.org/draft/2020-12/schema")
        == "https://json-schema.org/draft/2020-12/schema"
        and schema.get("type") == "object"
        and isinstance(properties, dict)
        and isinstance(properties.get("cursor"), dict)
        and properties["cursor"].get("type") == "string"
        and schema.get("required", []) == []
        and schema.get("additionalProperties") is False
    )


def destination_violation(target):
    if "\r" in target or "\n" in target:
        return "Destination contains CR/LF."
    # Conservative source limit: astral characters consume two UTF-16 code units.
    if utf16_units(target) > 300:
        return "Destination exceeds the supported 300 UTF-16 code units."
    return None


def supported_tool_result(result):
    # This slice supports only MCP text content; other content stays unknown.
    return (
        result.keys() <= {"content", "isError", "_meta"}
        and isinstance(result.get("content"), list)
        and ("isError" not in result or type(result["isError"]) is bool)
        and ("_meta" not in result or isinstance(result["_meta"], dict))
        and all(
            isinstance(item, dict) and item.keys() == {"type", "text"}
            and item["type"] == "text" and isinstance(item["text"], str)
            for item in result["content"]
        )
    )


def strict_json(data):
    """Decode JSON that has no duplicate members and no non-finite numbers."""
    def unique_object(fields):
        value = dict(fields)
        if len(value) != len(fields):
            raise ValueError("duplicate JSON member")
        return value

    def finite_number(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("non-finite JSON number")
        return number

    return json.loads(data, object_pairs_hook=unique_object,
                      parse_constant=finite_number, parse_float=finite_number)


def parse_error_reply(line):
    try:
        response = strict_json(line)
    except (ValueError, RecursionError) as error:
        raise InspectionError("invalid_jsonrpc") from error
    error = response["error"]
    if (
        response.keys() != {"jsonrpc", "id", "error"}
        or not isinstance(error, dict) or not error.keys() <= {"code", "message", "data"}
        or type(error.get("code")) is not int or not isinstance(error.get("message"), str)
    ):
        raise InspectionError("invalid_jsonrpc")
    return response


# The observed ListAgents layout: the `claude mcp serve` result is a JSON object
# whose `listing` text is the peer heading and its rows. Known statuses are the
# Claude Code 2.1.330-2.1.332 session-registry status domain.
LISTING_FIELD_SEPARATOR = "  ·  "
LISTING_COUNT = r"[1-9][0-9]{0,8}"
LISTING_TITLE = re.compile(r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]{1,300}")
LISTING_LABEL_WITH_REF = re.compile(
    rf"(?P<name>{LISTING_TITLE.pattern}) \[(?P<ref>[0-9a-f]{{6}})\]"
)
TRAILING_BRACKET_PATTERN = re.compile(r" \[[^\]]+\]$")
LISTING_SECTION = re.compile(rf"Peer sessions \((?P<total>{LISTING_COUNT})\):")
ROW_UNSAFE_CHAR_PATTERN = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")
KNOWN_LISTING_STATUSES = frozenset({"idle", "busy", "waiting", "shell"})
STARTED_AGE_PATTERN = re.compile(rf"started (?:0s|{LISTING_COUNT}[a-z]+) ago")
KEY_WORD_PATTERN = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z]?[a-z]+|[0-9]+")
ELLIPSIS_PATTERN = re.compile(r"…|\.\.\.")
BARE_ELLIPSIS_PATTERN = re.compile(r"(?:^|[\s\"'()\[\]<>:;,{}])(?:…|\.\.\.)")
FORMER_NAME_PHRASE_PATTERN = re.compile(r"\bsays\s+it\b", re.IGNORECASE)
CLIPPED_SAYS_IT_WA_PATTERN = re.compile(r"\bsays\s+it\s+wa\b", re.IGNORECASE)
WAS_WORD_PATTERN = re.compile(r"\bwas\b", re.IGNORECASE)
UNTIL_WORD_PATTERN = re.compile(r"\buntil\b", re.IGNORECASE)
LEADING_WAS_PATTERN = re.compile(r"^\s*was\b", re.IGNORECASE)
NON_LOCAL_TEXT_PATTERN = re.compile(r"\b(?:non|not)[\s_-]+local\b", re.IGNORECASE)
EMPTY_LISTING_TEXT = "No reachable agents."

# Unfamiliar listing field-name words that still refuse before SendMessage.
# Keep these groups together so a future listing change adds a word rather than
# a new mechanism.
# Completeness (top-level and section -> listing_incomplete): refuses when an
# unfamiliar field (including nested keys) signals paging, truncation, omitted
# or filtered rows, notes, or read failures that could hide another session
# sharing the requested name.
COMPLETENESS_FIELD_WORDS = frozenset({
    "cursor", "next", "more", "truncated", "truncation", "incomplete", "partial",
    "omitted", "hidden", "skipped", "missing", "dropped", "excluded",
    "unavailable", "unreadable", "failed", "failure", "failures",
    "error", "errors", "warning", "warnings",
    "notes", "note", "page", "paging", "pagination", "continuation",
    "filtered", "withheld", "unlisted", "remaining", "capped", "clipped",
})
# Place (top-level, section, and target row -> unrecognized_listing): refuses
# when an unfamiliar field (including nested keys) or target text field signals
# a cloud, remote, account, or other-machine session outside the local peer profile.
PLACE_FIELD_WORDS = frozenset({
    "remote", "cloud", "machine", "host", "hostname", "device", "account",
})
# Changed name (target row and non-target cut-short checks -> unrecognized_listing):
# refuses when an unfamiliar field (including nested keys) or text on the target
# row signals a renamed or aliased session, or when a cut-short or truncated
# former-name field appears on another row.
CHANGED_NAME_FIELD_WORDS = frozenset({
    "former", "formerly", "previous", "previously",
    "renamed", "rename", "alias", "aliases", "prev", "prior",
})

# Bounds for recording ignored unfamiliar field names (never values).
MAX_IGNORED_FIELDS = 32
MAX_IGNORED_FIELD_NAME_CHARS = 64

# A free-form label must not absorb any of the listing's control text. Match
# fragments that identify the controls even where their counts or refs vary.
LISTING_CONTROL_TEXT = re.compile(
    r"This session is |This session:|This process's main session is |it is not listed below"
    r"|the name other sessions use to message it|would be a message to yourself"
    r"|address the main conversation"
    r"|(?:Peer sessions|Cloud and Remote Control sessions|Chats|Subagents|Teammates) \([^)]*\):"
    r"|Cloud sessions and other computers are not listed|Remote Control is off"
    r"|Remote Control switch|then list again|No reachable agents"
    r"|No other session appears in this listing|The brackets after each name below"
    r"|Your user allowed this session to message the chats below"
    r"|People or other Claude sessions wrote the titles in this block|</?other-sessions\b"
    r"|Session names and \[ref\]s listed here|nothing more to list"
    r"|one session hidden|(?:sessions?|agents?) (?:hidden|not shown)"
    r"|more(?: sessions)? not shown|missing from this listing|agents may be missing from this page"
    r"|call again with cursor|for the next page|SendMessage still finds"
    r"|other sessions could not be read|the session list on this machine could not be read"
    r"|account session list incomplete|the Remote Control session list for your account"
    r"|cloud session list could not be fetched|Cross-session messaging is switched off"
    r"|None of the agents below can be messaged"
    r"|session list too long|not chosen by a human|withheld on this connection"
    r"|not messageable by name|message it by this exact name"
)


def supported_listing_label(name):
    return (
        isinstance(name, str)
        and LISTING_TITLE.fullmatch(name) is not None
        and name == name.strip()
        and not name.startswith("<")
        and SURROGATE_PATTERN.search(name) is None
        and utf16_units(name) <= 300
        and LISTING_FIELD_SEPARATOR not in name
        and LISTING_CONTROL_TEXT.search(name) is None
    )


def check_listing_label(name):
    if not supported_listing_label(name):
        raise PathRefusal("unrecognized_listing", "A listing label is outside the profile; "
                          "no SendMessage was sent.")


def unreadable_listing_label(name):
    return name.startswith("(") or "[" in name or "]" in name


LISTING_RESULT_REQUIRED_KEYS = frozenset({"listing", "sections", "notes"})
LISTING_RESULT_KNOWN_KEYS = LISTING_RESULT_REQUIRED_KEYS | {"nobodyListed"}
LISTING_SECTION_REQUIRED_KEYS = frozenset({"kind", "total", "rows"})
LISTING_SECTION_KNOWN_KEYS = LISTING_SECTION_REQUIRED_KEYS | {"source"}
LISTING_ROW_KNOWN_KEYS = frozenset({"name", "ref", "type", "status"})


def field_name_words(name):
    return {word.lower() for word in KEY_WORD_PATTERN.findall(name)}


def is_empty_value(value):
    if value is None or value is False:
        return True
    if type(value) in (int, float) and value == 0:
        return True
    return isinstance(value, (str, list, dict)) and not value


def is_effectively_empty(value):
    """Return True when `value` (or every leaf inside nested dicts/lists) is empty/falsy."""
    stack = [value]
    while stack:
        current = stack.pop()
        if is_empty_value(current):
            continue
        if isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
        else:
            return False
    return True


def bounded_field_name(name):
    cleaned = ROW_UNSAFE_CHAR_PATTERN.sub("?", name)
    if len(cleaned) > MAX_IGNORED_FIELD_NAME_CHARS:
        return cleaned[:MAX_IGNORED_FIELD_NAME_CHARS - 3] + "..."
    return cleaned


def record_ignored_field(ignored_fields, name):
    if ignored_fields is None:
        return
    bounded = bounded_field_name(name)
    if bounded not in ignored_fields and len(ignored_fields) < MAX_IGNORED_FIELDS:
        ignored_fields.append(bounded)


def iter_nested_key_values(root_key, root_value):
    """Return `(key, value, dotted_path)` entries for nested dicts/lists, deepest first."""
    entries = []
    stack = [(root_key, root_value, root_key)]
    while stack:
        key, value, path = stack.pop()
        entries.append((key, value, path))
        if isinstance(value, dict):
            for subkey in reversed(sorted(value.keys())):
                stack.append((subkey, value[subkey], f"{path}.{subkey}"))
        elif isinstance(value, list):
            for idx in range(len(value) - 1, -1, -1):
                item = value[idx]
                if isinstance(item, (dict, list)):
                    stack.append((None, item, f"{path}[{idx}]"))
    nested = [entry for entry in entries[1:] if entry[0] is not None]
    return nested + [entries[0]]


def iter_direct_strings(value):
    """Yield strings directly in `value` or nested lists, skipping nested dicts."""
    if isinstance(value, str):
        yield value
        return
    if not isinstance(value, list):
        return
    stack = list(reversed(value))
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, list):
            stack.extend(reversed(item))


def is_former_name_text(value):
    if FORMER_NAME_PHRASE_PATTERN.search(value) is not None:
        return True
    if LEADING_WAS_PATTERN.search(value) is not None:
        return True
    was_match = WAS_WORD_PATTERN.search(value)
    if was_match is not None and (
        UNTIL_WORD_PATTERN.search(value, was_match.end()) is not None
        or ELLIPSIS_PATTERN.search(value, was_match.end()) is not None
    ):
        return True
    return bool(field_name_words(value) & CHANGED_NAME_FIELD_WORDS)


def is_cut_short_former_name_text(value):
    if not is_former_name_text(value):
        return False
    return (
        ELLIPSIS_PATTERN.search(value) is not None
        or CLIPPED_SAYS_IT_WA_PATTERN.search(value) is not None
    )


def contains_target_name(text_value, target):
    if target not in text_value:
        return False
    prefix = r"(?<![^\W_])" if target[0].isalnum() else ""
    suffix = r"(?![^\W_])" if target[-1].isalnum() else ""
    return re.search(prefix + re.escape(target) + suffix, text_value) is not None


def is_truncated_prefix_of(label, target):
    for ellipsis in ("…", "..."):
        if label.endswith(ellipsis):
            if target.startswith(label[:-len(ellipsis)]):
                return True
    return False


def has_truncated_target_token(text_value, target):
    if is_truncated_prefix_of(text_value, target):
        return True
    target_first = target[0]
    need_boundary = target_first.isalnum()
    for match in ELLIPSIS_PATTERN.finditer(text_value):
        pos = match.start()
        start_bound = max(0, pos - len(target))
        idx = text_value.find(target_first, start_bound, pos)
        while idx != -1:
            if not need_boundary or idx == 0 or not text_value[idx - 1].isalnum():
                if target.startswith(text_value[idx:pos]):
                    return True
            idx = text_value.find(target_first, idx + 1, pos)
    return False


def could_carry_target_name(candidate, target, *, check_unreadable=False):
    stripped = TRAILING_BRACKET_PATTERN.sub("", candidate)
    if (
        candidate == target
        or candidate.startswith(target + " [")
        or is_truncated_prefix_of(candidate, target)
        or is_truncated_prefix_of(stripped, target)
    ):
        return True
    if check_unreadable and unreadable_listing_label(candidate):
        return (
            contains_target_name(candidate, target)
            or has_truncated_target_token(candidate, target)
            or BARE_ELLIPSIS_PATTERN.search(candidate) is not None
        )
    return False


def check_completeness_field(key, value, scope_label, *, field_path=None):
    display = bounded_field_name(field_path or key)
    words = field_name_words(key)
    if (words & COMPLETENESS_FIELD_WORDS) and not is_effectively_empty(value):
        raise PathRefusal(
            "listing_incomplete",
            f"{scope_label} carries completeness field {display!r}; "
            "no SendMessage was sent.",
        )
    if "complete" in words:
        if key.lower() == "complete" or words <= {"is", "complete"}:
            if value is not True and value is not None:
                raise PathRefusal(
                    "listing_incomplete",
                    f"{scope_label} carries incomplete field {display!r}; "
                    "no SendMessage was sent.",
                )
        elif value is False:
            raise PathRefusal(
                "listing_incomplete",
                f"{scope_label} carries incomplete field {display!r}; "
                "no SendMessage was sent.",
            )


def check_place_field(key, value, scope_label, *, field_path=None):
    display = bounded_field_name(field_path or key)
    if key.lower() == "source":
        if value != "peers":
            raise PathRefusal(
                "unrecognized_listing",
                f"{scope_label} carries unsupported field {display!r}; "
                "no SendMessage was sent.",
            )
        return
    words = field_name_words(key)
    if (words & PLACE_FIELD_WORDS) and not is_effectively_empty(value):
        raise PathRefusal(
            "unrecognized_listing",
            f"{scope_label} carries unsupported place field {display!r}; "
            "no SendMessage was sent.",
        )
    if "local" in words:
        if words & {"non", "not"}:
            if not is_effectively_empty(value):
                raise PathRefusal(
                    "unrecognized_listing",
                    f"{scope_label} carries non-local field {display!r}; "
                    "no SendMessage was sent.",
                )
        elif key.lower() == "local" or words <= {"is", "local"}:
            if value is not True and value is not None:
                raise PathRefusal(
                    "unrecognized_listing",
                    f"{scope_label} carries non-local field {display!r}; "
                    "no SendMessage was sent.",
                )
        elif (
            value is False
            or (type(value) in (int, float) and value == 0)
            or (isinstance(value, str)
                and bool(field_name_words(value) & (PLACE_FIELD_WORDS | {"false", "no", "non", "not"})))
        ):
            raise PathRefusal(
                "unrecognized_listing",
                f"{scope_label} carries non-local field {display!r}; "
                "no SendMessage was sent.",
            )


def check_container_extra_fields(mapping, known_keys, scope_label, ignored_fields):
    extra_keys = sorted(mapping.keys() - known_keys)
    nested_by_key = [(key, iter_nested_key_values(key, mapping[key])) for key in extra_keys]
    for _key, nested_entries in nested_by_key:
        for subkey, subval, subpath in nested_entries:
            check_completeness_field(subkey, subval, scope_label, field_path=subpath)
    for _key, nested_entries in nested_by_key:
        for subkey, subval, subpath in nested_entries:
            check_place_field(subkey, subval, scope_label, field_path=subpath)
    for key in extra_keys:
        record_ignored_field(ignored_fields, key)


def check_target_unfamiliar_text(text_value, field_label):
    if (
        (field_name_words(text_value) & PLACE_FIELD_WORDS)
        or NON_LOCAL_TEXT_PATTERN.search(text_value) is not None
    ):
        raise PathRefusal(
            "unrecognized_listing",
            f"The target row carries place text in {field_label}; no SendMessage was sent.",
        )
    if is_former_name_text(text_value):
        raise PathRefusal(
            "unrecognized_listing",
            f"The target row carries changed-name text in {field_label}; no SendMessage was sent.",
        )


def check_other_row_text(text_value, target, field_label):
    if contains_target_name(text_value, target):
        raise PathRefusal(
            "unrecognized_listing",
            f"Another row's {field_label} mentions the requested name; no SendMessage was sent.",
        )
    if is_cut_short_former_name_text(text_value):
        raise PathRefusal(
            "unrecognized_listing",
            f"Another row's {field_label} carries a cut-short former name; no SendMessage was sent.",
        )
    if has_truncated_target_token(text_value, target):
        raise PathRefusal(
            "unrecognized_listing",
            f"Another row's {field_label} may truncate the requested name; no SendMessage was sent.",
        )


def check_other_row_structured_field(root_key, root_value, target):
    """Inspect every string dict key and value inside an unfamiliar field on another row.

    Propagates `in_changed_name_context` through nested containers so cut-short
    values or truncation flags under any changed-name key still refuse.
    """
    field_label = f"field {bounded_field_name(root_key)!r}"
    stack = [(root_key, root_value, False)]
    while stack:
        key, value, parent_changed_name = stack.pop()
        key_words = field_name_words(key) if key is not None else frozenset()
        in_changed_name = parent_changed_name or bool(key_words & CHANGED_NAME_FIELD_WORDS)
        if key is not None and key != root_key:
            check_other_row_text(key, target, field_label)
            if in_changed_name and ELLIPSIS_PATTERN.search(key) is not None:
                raise PathRefusal(
                    "unrecognized_listing",
                    f"Another row's {field_label} carries a cut-short former name; "
                    "no SendMessage was sent.",
                )
        if (
            in_changed_name
            and (key_words & COMPLETENESS_FIELD_WORDS)
            and not is_effectively_empty(value)
        ):
            raise PathRefusal(
                "unrecognized_listing",
                f"Another row's {field_label} signals a truncated former name; "
                "no SendMessage was sent.",
            )
        if isinstance(value, str):
            check_other_row_text(value, target, field_label)
            if in_changed_name and ELLIPSIS_PATTERN.search(value) is not None:
                raise PathRefusal(
                    "unrecognized_listing",
                    f"Another row's {field_label} carries a cut-short former name; "
                    "no SendMessage was sent.",
                )
        elif isinstance(value, dict):
            for subkey in reversed(sorted(value.keys())):
                stack.append((subkey, value[subkey], in_changed_name))
        elif isinstance(value, list):
            for item in reversed(value):
                stack.append((None, item, in_changed_name))


def check_target_row(text_status, trailing_fields, s_row, s_status, ignored_fields):
    if text_status is not None and text_status not in KNOWN_LISTING_STATUSES:
        check_target_unfamiliar_text(text_status, "status")
    if isinstance(s_status, str) and s_status and s_status not in KNOWN_LISTING_STATUSES:
        check_target_unfamiliar_text(s_status, "field 'status'")
    for seg in trailing_fields:
        check_target_unfamiliar_text(seg, "a trailing field")
    if s_row is None:
        return
    extra_row_keys = sorted(s_row.keys() - LISTING_ROW_KNOWN_KEYS)
    for key in extra_row_keys:
        for subkey, subval, subpath in iter_nested_key_values(key, s_row[key]):
            check_place_field(subkey, subval, "The target row", field_path=subpath)
            if (
                (field_name_words(subkey) & CHANGED_NAME_FIELD_WORDS)
                and not is_effectively_empty(subval)
            ):
                raise PathRefusal(
                    "unrecognized_listing",
                    f"The target row carries changed-name field "
                    f"{bounded_field_name(subpath)!r}; no SendMessage was sent.",
                )
            for string_value in iter_direct_strings(subval):
                if is_former_name_text(string_value):
                    raise PathRefusal(
                        "unrecognized_listing",
                        f"The target row carries changed-name text in field "
                        f"{bounded_field_name(subpath)!r}; no SendMessage was sent.",
                    )
    for key in extra_row_keys:
        record_ignored_field(ignored_fields, key)


def check_other_row(
    name, fields, text_normal, text_ref, text_status, trailing_fields,
    s_row, s_ref, s_type, s_status, ignored_fields,
):
    # Sixth condition on every non-target row (normal and odd alike):
    # the requested name cannot appear in other text fields or unfamiliar
    # structured values/keys, and no former-name field may be cut short.
    if text_normal:
        if text_status is not None and text_status not in KNOWN_LISTING_STATUSES:
            check_other_row_text(text_status, name, "status")
        for seg_index, seg in enumerate(trailing_fields):
            if seg_index == 0 and STARTED_AGE_PATTERN.fullmatch(seg) is not None:
                continue
            check_other_row_text(seg, name, "trailing field")
    else:
        for seg in fields[1:]:
            if (
                seg in KNOWN_LISTING_STATUSES
                or seg in ("interactive", "Claude Desktop session")
                or STARTED_AGE_PATTERN.fullmatch(seg) is not None
            ):
                continue
            check_other_row_text(seg, name, "text field")
    if s_row is None:
        return
    if isinstance(s_ref, str) and s_ref and text_ref != s_ref:
        check_other_row_text(s_ref, name, "field 'ref'")
    if isinstance(s_type, str) and s_type and s_type != "interactive":
        check_other_row_text(s_type, name, "field 'type'")
    if isinstance(s_status, str) and s_status and s_status not in KNOWN_LISTING_STATUSES:
        check_other_row_text(s_status, name, "field 'status'")
    extra_row_keys = sorted(s_row.keys() - LISTING_ROW_KNOWN_KEYS)
    for key in extra_row_keys:
        check_other_row_structured_field(key, s_row[key], name)
    for key in extra_row_keys:
        record_ignored_field(ignored_fields, key)


def decode_listing_result(text, *, ignored_fields=None):
    """Return the listing text and structured rows of the observed JSON tool result.

    Requires `listing`, `sections`, and `notes`; empty `notes`; at most one
    `sessions` section (with optional `source: "peers"`); and no completeness or
    place signal in unfamiliar fields. A verified `nobodyListed` empty listing
    refuses directly as `no_matching_local_row`.
    """
    unsupported = PathRefusal(
        "unsupported_listing_result",
        "The ListAgents result is not the observed listing object; no SendMessage was sent.")
    try:
        value = strict_json(text)
    except (ValueError, RecursionError) as error:
        raise unsupported from error
    if (
        not isinstance(value, dict) or not LISTING_RESULT_REQUIRED_KEYS <= value.keys()
        or not isinstance(value["listing"], str) or not isinstance(value["sections"], list)
        or not isinstance(value["notes"], list)
        or ("nobodyListed" in value
            and value["nobodyListed"] is not None
            and not isinstance(value["nobodyListed"], (bool, str)))
    ):
        raise unsupported
    sections = value["sections"]
    for section in sections:
        if (
            not isinstance(section, dict) or not LISTING_SECTION_REQUIRED_KEYS <= section.keys()
            or not isinstance(section["kind"], str) or type(section["total"]) is not int
            or section["total"] < 0 or not isinstance(section["rows"], list)
            or ("source" in section and not isinstance(section["source"], str))
            or any(
                not isinstance(row, dict)
                or any(
                    key in row and row[key] is not None and not isinstance(row[key], str)
                    for key in ("ref", "type", "status")
                )
                for row in section["rows"]
            )
        ):
            raise unsupported
    if value["notes"]:
        raise PathRefusal("listing_incomplete", "The listing carries notes; "
                          "no SendMessage was sent.")
    check_container_extra_fields(value, LISTING_RESULT_KNOWN_KEYS, "The listing", ignored_fields)
    if len(sections) > 1 or (sections and sections[0]["kind"] != "sessions"):
        raise PathRefusal("unrecognized_listing", "The listing has a section outside the "
                          "profile; no SendMessage was sent.")
    if sections:
        section = sections[0]
        if "source" in section and section["source"] != "peers":
            raise PathRefusal("unrecognized_listing", "The listing's section carries unsupported "
                              "field 'source'; no SendMessage was sent.")
        check_container_extra_fields(
            section, LISTING_SECTION_KNOWN_KEYS, "The listing's section", ignored_fields,
        )
    nobody_listed = value.get("nobodyListed")
    if nobody_listed is True or (isinstance(nobody_listed, str) and nobody_listed):
        empty_section = not sections or (
            sections[0]["total"] == 0 and not sections[0]["rows"]
        )
        if (
            not empty_section
            or (isinstance(nobody_listed, str) and nobody_listed != EMPTY_LISTING_TEXT)
            or value["listing"] != EMPTY_LISTING_TEXT
        ):
            raise PathRefusal(
                "listing_incomplete",
                "The listing's 'nobodyListed' marker contradicts the listing or carries extra text; "
                "no SendMessage was sent.",
            )
        raise PathRefusal(
            "no_matching_local_row",
            "The listing reports no reachable agents; no SendMessage was sent.",
        )
    if not sections or sections[0]["total"] != len(sections[0]["rows"]):
        raise PathRefusal("listing_incomplete", "The listing's sessions section is missing or "
                          "its total differs from its rows; no SendMessage was sent.")
    return value["listing"], sections[0]["rows"]


def parse_listing(listing, name, structured_rows=None, *, ignored_fields=None):
    """Yield supported peers in order, with None for a provably unrelated odd row.

    The `claude mcp serve` layout is a peer heading and its rows, with no caller
    line, blank line, or footer. It names no caller, so no caller name or
    reference is compared. When `structured_rows` is given, each text row must
    align with its structured row in order on name, ref, type, and any status
    present on both sides.
    """
    lines = listing.split("\n")
    section = LISTING_SECTION.fullmatch(lines[0])
    if section is None:
        raise PathRefusal("unrecognized_listing", "A listing heading is outside the profile; "
                          "no SendMessage was sent.")
    if "" in lines:
        raise PathRefusal("listing_incomplete", "The listing lacks its complete observed "
                          "layout; no SendMessage was sent.")
    peer_lines = lines[1:]

    seen_lines = set()
    for index, line in enumerate(peer_lines):
        if line in seen_lines:
            raise PathRefusal("listing_incomplete", "The listing repeats a peer row; "
                              "no SendMessage was sent.")
        seen_lines.add(line)
        if len(line) < 3 or not line.startswith("  ") or line[2] == " ":
            raise PathRefusal("unrecognized_listing", "A listing row is outside the profile; "
                              "no SendMessage was sent.")
        if ROW_UNSAFE_CHAR_PATTERN.search(line) is not None:
            raise PathRefusal("unrecognized_listing", "A listing row contains unsupported "
                              "characters; no SendMessage was sent.")
        if LISTING_CONTROL_TEXT.search(line) is not None:
            raise PathRefusal("unrecognized_listing", "A listing row contains listing control "
                              "text; no SendMessage was sent.")

        fields = line[2:].split(LISTING_FIELD_SEPARATOR)
        first_field = fields[0]
        if not first_field or first_field != first_field.strip() or first_field.startswith("<"):
            raise PathRefusal("unrecognized_listing", "A listing label is outside the profile; "
                              "no SendMessage was sent.")
        label_match = LISTING_LABEL_WITH_REF.fullmatch(first_field)
        text_name = label_match["name"] if label_match else first_field
        text_ref = label_match["ref"] if label_match else None
        check_listing_label(text_name)

        s_row = None
        s_name = None
        s_ref = None
        s_type = None
        s_status = None
        if structured_rows is not None:
            if index >= len(structured_rows):
                raise PathRefusal("listing_incomplete", "The listing text and its structured rows "
                                  "differ; no SendMessage was sent.")
            s_row = structured_rows[index]
            if "name" not in s_row or not supported_listing_label(s_row["name"]):
                raise PathRefusal("unrecognized_listing", "A structured row name is outside the "
                                  "profile; no SendMessage was sent.")
            s_name = s_row["name"]
            s_ref = s_row.get("ref")
            s_type = s_row.get("type")
            s_status = s_row.get("status")
            if text_ref is not None:
                name_aligned = s_name == text_name
            else:
                name_aligned = (
                    first_field == s_name
                    or (isinstance(s_ref, str) and bool(s_ref)
                        and first_field == f"{s_name} [{s_ref}]")
                )
            if not name_aligned:
                raise PathRefusal("listing_incomplete", "The listing text and its structured rows "
                                  "differ; no SendMessage was sent.")
            if text_ref is not None and isinstance(s_ref, str) and s_ref and text_ref != s_ref:
                raise PathRefusal("listing_incomplete", "The listing text and its structured rows "
                                  "differ; no SendMessage was sent.")

        # Recognize normal interactive Claude Desktop rows with optional status
        # (4-segment omitting status, or 5-segment with a non-empty status token)
        # and optional trailing display segments.
        text_normal = False
        text_status = None
        trailing_fields = ()
        if (
            label_match is not None and not unreadable_listing_label(text_name)
            and len(fields) >= 3 and fields[1] == "interactive"
        ):
            if fields[2] == "Claude Desktop session":
                text_normal = True
                trailing_fields = tuple(fields[3:])
            elif (
                len(fields) >= 4 and fields[2] and fields[2] == fields[2].strip()
                and fields[3] == "Claude Desktop session"
            ):
                text_normal = True
                text_status = fields[2]
                trailing_fields = tuple(fields[4:])
            if text_normal and any(not seg or seg != seg.strip() for seg in trailing_fields):
                text_normal = False
                text_status = None
                trailing_fields = ()

        if text_normal and s_row is not None:
            if isinstance(s_type, str) and s_type and s_type != "interactive":
                raise PathRefusal("listing_incomplete", "The listing text and its structured rows "
                                  "differ; no SendMessage was sent.")
            if (
                text_status is not None and isinstance(s_status, str) and s_status
                and s_status != text_status
            ):
                raise PathRefusal("listing_incomplete", "The listing text and its structured rows "
                                  "differ; no SendMessage was sent.")

        normal_addressable = text_normal and (
            s_row is None or (s_name == text_name and s_type == "interactive" and s_ref == text_ref)
        )
        is_exact_target = text_name == name and (s_name is None or s_name == name)
        row_relates_to_target = (
            could_carry_target_name(first_field, name)
            or could_carry_target_name(text_name, name, check_unreadable=True)
            or (s_name is not None and could_carry_target_name(
                s_name, name, check_unreadable=True))
        )

        if row_relates_to_target:
            if not (is_exact_target and normal_addressable):
                raise PathRefusal(
                    "unrecognized_listing",
                    "A peer row that could carry the requested name is outside the profile; "
                    "no SendMessage was sent.",
                )
            check_target_row(text_status, trailing_fields, s_row, s_status, ignored_fields)
            yield {"section": "Peer sessions", "name": text_name, "ref": text_ref,
                   "kind": "interactive", "local": True}
        else:
            check_other_row(
                name, fields, text_normal, text_ref, text_status, trailing_fields,
                s_row, s_ref, s_type, s_status, ignored_fields,
            )
            if normal_addressable:
                yield {"section": "Peer sessions", "name": text_name, "ref": text_ref,
                       "kind": "interactive", "local": True}
            else:
                yield None

    if int(section["total"]) != len(peer_lines):
        raise PathRefusal("listing_incomplete", "The declared peer total differs from the row count; "
                          "no SendMessage was sent.")
    if structured_rows is not None and len(structured_rows) != len(peer_lines):
        raise PathRefusal("listing_incomplete", "The listing text and its structured rows differ; "
                          "no SendMessage was sent.")


def candidate_view(row):
    return {key: row[key] for key in ("name", "ref", "kind", "local")}


def select_row(rows, name, selection):
    """Bind a local listing row and use its reference only to disambiguate."""
    named = [row for row in rows if row["name"] == name]
    candidates = [candidate_view(row) for row in named]
    if selection is not None:
        chosen = [row for row in named if row["ref"] == selection["ref"]]
        if not chosen:
            raise PathRefusal(
                "selection_not_in_listing",
                "The selected reference is not shown for this name in this attempt's "
                "listing; no SendMessage was sent.", candidates)
        if len(chosen) > 1:
            raise PathRefusal(
                "ambiguous_selection",
                f"{len(chosen)} rows in this attempt's listing show this name and the "
                "selected reference; no SendMessage was sent.", candidates)
        row = chosen[0]
    elif not named:
        raise PathRefusal(
            "no_matching_local_row",
            "No row in this attempt's listing has this name; no SendMessage was sent.")
    elif len(named) > 1:
        raise PathRefusal(
            "ambiguous_name",
            f"{len(named)} rows in this attempt's listing have this name and no "
            "selection was supplied; no SendMessage was sent.", candidates)
    else:
        row = named[0]
    return row, name_destination(row["name"], row["ref"] if len(named) > 1 else None)


def has_actionable_selection(candidates, message, actor, identity):
    ref_counts = Counter(row["ref"] for row in candidates)
    for row in candidates:
        if ref_counts[row["ref"]] != 1:
            continue
        target = name_destination(row["name"], row["ref"])
        if destination_violation(target) is None and frame_fits(
            sendmessage_call(message, actor, target, identity)
        ):
            return True
    return False


class StdioMcpChild:
    """One owned child; byte counts cover only this invocation's pipe reads."""

    def __init__(self, limits, deadline):
        self.deadline = deadline
        self.limits = limits
        self.counts = {"stdout": 0, "stderr": 0}
        self.buffer = bytearray()
        self.selector = selectors.DefaultSelector()
        self.process = None
        self.closure_error = None

    def start(self, command):
        if time.monotonic() >= self.deadline:
            raise InspectionError("deadline")
        self.process = subprocess.Popen(
            command, shell=False, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
        )
        for name in ("stdout", "stderr"):
            stream = getattr(self.process, name)
            os.set_blocking(stream.fileno(), False)
            self.selector.register(stream, selectors.EVENT_READ, name)
        os.set_blocking(self.process.stdin.fileno(), False)

    def send(self, value):
        if time.monotonic() >= self.deadline:
            raise InspectionError("deadline")
        data = encoded_frame(value)
        try:
            count = os.write(self.process.stdin.fileno(), data)
        except (OSError, ValueError) as error:
            raise InspectionError("control_write_failed") from error
        if count != len(data):
            raise InspectionError("control_write_failed")

    def read_ready(self, timeout, *, closing=False):
        events = self.selector.select(timeout)
        for key, _ in events:
            name = key.data
            available = self.limits[name + "_bytes"] - self.counts[name]
            try:
                data = os.read(key.fileobj.fileno(), min(4096, available + 1))
            except BlockingIOError:
                continue
            self.counts[name] += len(data)
            if self.counts[name] > self.limits[name + "_bytes"]:
                self.selector.unregister(key.fileobj)
                failure = name + "_limit"
                self.closure_error = self.closure_error or failure
                try:
                    key.fileobj.close()
                except OSError:
                    # Keep the first error and let the other pipe drain.
                    pass
                if not closing:
                    raise InspectionError(failure)
                continue
            if not data:
                self.selector.unregister(key.fileobj)
            elif name == "stdout":
                self.buffer.extend(data)
        return bool(events)

    def pump(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise InspectionError("deadline")
        if not self.read_ready(remaining):
            raise InspectionError("deadline")

    def reply(self, identity, *, strict=False):
        while True:
            if b"\n" in self.buffer:
                line, _, rest = self.buffer.partition(b"\n")
                self.buffer = bytearray(rest)
                try:
                    value = strict_json(line) if strict else json.loads(line)
                except (ValueError, UnicodeError, RecursionError) as error:
                    raise InspectionError("invalid_jsonrpc") from error
                if (
                    not isinstance(value, dict) or value.get("jsonrpc") != "2.0"
                    or type(value.get("id")) is not int or value["id"] != identity
                ):
                    raise InspectionError("invalid_jsonrpc")
                if "error" in value:
                    raise JsonRpcErrorReply(parse_error_reply(line))
                if not isinstance(value.get("result"), dict):
                    raise InspectionError("invalid_jsonrpc")
                return value["result"]
            if not any(key.data == "stdout" for key in self.selector.get_map().values()):
                raise InspectionError("stdout_eof")
            self.pump()

    def await_exit(self, until):
        """Drain the pipes until the child exits or `until` passes."""
        process = self.process
        while process.poll() is None:
            remaining = until - time.monotonic()
            if remaining <= 0:
                return
            if self.selector.get_map():
                self.read_ready(min(remaining, 0.05), closing=True)
            else:
                try:
                    process.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    return

    def close(self):
        """Close input, wait, then SIGTERM, then SIGKILL, as MCP's stdio shutdown."""
        process = self.process
        if process is None:
            self.selector.close()
            return {"started": False, "reaped": False, "exit_code": None}
        closed_by = None
        try:
            process.stdin.close()
        except (OSError, ValueError):
            self.closure_error = self.closure_error or "closure_failed"
        try:
            self.await_exit(time.monotonic() + max(0, min(
                INPUT_CLOSE_GRACE_SECONDS, self.deadline - time.monotonic())))
        except (OSError, ValueError):
            self.closure_error = self.closure_error or "closure_failed"
        if process.poll() is None:
            # The child outlived its closed input: stop it without waiting out the deadline.
            process.terminate()
            closed_by = "terminate"
            # Keep draining: a child that writes while it stops must not block on a full pipe.
            until = time.monotonic() + TERMINATE_GRACE_SECONDS
            try:
                self.await_exit(until)
            except (OSError, ValueError):
                self.closure_error = self.closure_error or "closure_failed"
                try:
                    process.wait(timeout=max(0, until - time.monotonic()))
                except subprocess.TimeoutExpired:
                    # The final poll below decides whether SIGKILL is still needed.
                    pass
        if process.poll() is None:
            process.kill()
            closed_by = "kill"
        # Reap only the process created by this invocation, never a group.
        process.wait()
        for stream in (process.stdout, process.stderr):
            stream.close()
        self.selector.close()
        # Exit ends this wait: a descendant holding a pipe does not extend it.
        closure = {"started": True, "reaped": True, "exit_code": process.returncode}
        if closed_by is not None:
            closure["closed_by"] = closed_by
        if self.closure_error is not None:
            closure["closure_error"] = self.closure_error
        return closure


def initialize_mcp(child):
    child.send({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "provingkit-catalog-inspector", "version": "1"},
        },
    })
    initialized = child.reply(1)
    if (
        initialized.get("protocolVersion") != "2024-11-05"
        or not isinstance(initialized.get("capabilities"), dict)
        or not isinstance(initialized["capabilities"].get("tools"), dict)
    ):
        raise InspectionError("incompatible_initialize")
    child.send({"jsonrpc": "2.0", "method": "notifications/initialized"})


def read_listing(child, identity, name, *, ignored_fields=None):
    child.send({
        "jsonrpc": "2.0", "id": identity, "method": "tools/call",
        "params": {"name": "ListAgents", "arguments": {}},
    })
    try:
        result = child.reply(identity, strict=True)
    except OSError as error:
        raise InspectionError("reply_read_failed") from error
    if not supported_tool_result(result) or len(result["content"]) != 1:
        raise PathRefusal("unsupported_listing_result",
                          "The ListAgents result is outside the text profile; "
                          "no SendMessage was sent.")
    if result.get("isError", False):
        raise PathRefusal("listing_error", "ListAgents returned an error result; "
                          "no SendMessage was sent.")
    listing, structured_rows = decode_listing_result(
        result["content"][0]["text"], ignored_fields=ignored_fields,
    )
    return parse_listing(listing, name, structured_rows, ignored_fields=ignored_fields)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--request", required=True, help="explicit trusted local UTF-8 JSON request file path")
    arguments = parser.parse_args()
    result = {
        "stage": "request", "reason": "invalid_request", "claimed": False,
        "peer_input": "not_attempted",
        "owned_child": {"started": False, "reaped": False, "exit_code": None},
    }
    mailbox = None
    child = None
    try:
        with open(arguments.request, "rb", buffering=0) as request_file:
            request_bytes = request_file.read(32769)
        if len(request_bytes) > 32768:
            raise InspectionError("request_limit")
        request = json.loads(request_bytes.decode("utf-8"))
        if isinstance(request, dict) and "name" in request and "target" not in request:
            result["path"] = "name"
        validate(request)
        path = "route" if "target" in request else "name"
        result["path"] = path
        deadline = time.monotonic() + request["limits"]["operation_seconds"]
        result["stage"] = "claim"
        mailbox = Mailbox(arguments.store)
        planned = mailbox.get(request["message_id"])
        if planned["recipient"] != request["recipient"]:
            raise InspectionError("recipient_mismatch")
        # On the name path the record names its recipient by the address it is sent to.
        if path == "name" and planned["recipient"]["thread_id"] != request["name"]:
            raise InspectionError("recipient_name_mismatch")
        # The mailbox's own rule decides whether a requested later attempt may be claimed.
        claim = mailbox.claim(
            request["message_id"], request["attempt_id"], request["actor"],
            request.get("after_attempt"), request.get("decision_ref"),
        )
        result["claimed"] = claim["claimed"] is True
        result["attempt_id"] = request["attempt_id"]
        message = {
            key: value for key, value in planned.items()
            if key not in {"attempts", "state"}
        }

        def refuse(refusal):
            # No possible submission was recorded and no SendMessage call was written:
            # the sender's own phase record is the evidence that this attempt did not deliver.
            evidence = {
                "evidence": "sender_phase_record",
                "phase": "refused_before_possible_submission",
                "path": path, "reason": refusal.reason,
            }
            if "unreadable_rows" in result:
                evidence["unreadable_rows"] = result["unreadable_rows"]
            if "ignored_fields" in result:
                evidence["ignored_fields"] = result["ignored_fields"]
            mailbox.observe_many(
                request["message_id"], request["attempt_id"], request["evidence_ref"], (
                    ("refused", refusal.detail),
                    ("not_delivered", json.dumps(evidence, ensure_ascii=True, sort_keys=True)),
                ),
            )
            result["reason"] = refusal.reason
            if refusal.candidates is not None:
                result["candidates"] = refusal.candidates

        if not result["claimed"]:
            result["reason"] = "claim_not_acquired"
        else:
            # Commit bound uncertainty before launching any external process.
            mailbox.observe(
                request["message_id"], request["attempt_id"], "unknown",
                request["evidence_ref"], json.dumps(request, ensure_ascii=True, sort_keys=True),
            )
            result["stage"] = "startup"
            child = StdioMcpChild(request["limits"], deadline)
            child.start(request["command"])
            result["stage"] = "initialize"
            initialize_mcp(child)
            result["stage"] = "catalog"
            child.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            catalog = child.reply(2)
            tools = catalog.get("tools")
            if not isinstance(tools, list) or any(
                not isinstance(tool, dict) or not isinstance(tool.get("name"), str)
                or not isinstance(tool.get("inputSchema"), dict) for tool in tools
            ):
                raise InspectionError("invalid_catalog")
            if catalog.get("nextCursor") is not None:
                raise InspectionError("incomplete_catalog")
            nominated = [tool for tool in tools if tool["name"] == "SendMessage"]
            listers = [tool for tool in tools if tool["name"] == "ListAgents"]
            to = request_destination(request)
            identity = 3
            # One possible-submission record shape on both paths; a name adds its row.
            bound = {"phase": "possible_submission", "path": path, "to": to}
            try:
                # Every refusal below is definite and comes before any SendMessage call.
                if not nominated:
                    raise PathRefusal(
                        "missing_sendmessage",
                        "Complete tools/list catalog has no SendMessage; no tools/call was sent.")
                if len(nominated) != 1 or not supports_sendmessage(nominated[0]):
                    raise PathRefusal(
                        "unsupported_sendmessage_schema",
                        "SendMessage schema is outside the supported to/message string profile; "
                        "no tools/call was sent.")
                if path == "name" and (len(listers) != 1 or not supports_listagents(listers[0])):
                    raise PathRefusal(
                        "unsupported_listagents",
                        "The catalog offers no ListAgents in the supported profile; no tools/call was sent.")
                # The by-name profile budgets for a reference even in a legacy catalog.
                if path == "name" or "allOf" in nominated[0]["inputSchema"]["properties"]["to"]:
                    if violation := destination_violation(to):
                        raise PathRefusal("destination_constraint_violation",
                                          violation + " No tools/call was sent.")
                if not frame_fits(sendmessage_call(message, request["actor"], to)):
                    # Refuse oversized frames before any call or possible submission.
                    raise PathRefusal(
                        "control_frame_limit",
                        "SendMessage frame exceeds the 4,096-byte control-frame ceiling; "
                        "no tools/call was sent.")
                if path == "name":
                    result["stage"] = "listing"
                    result["unreadable_rows"] = 0
                    result["ignored_fields"] = []
                    rows = []
                    try:
                        for row in read_listing(
                            child, identity, request["name"],
                            ignored_fields=result["ignored_fields"],
                        ):
                            if row is None:
                                result["unreadable_rows"] += 1
                            else:
                                rows.append(row)
                    except InspectionError as error:
                        # Only ListAgents was written: nothing could have been submitted.
                        raise PathRefusal(
                            "listing_failed",
                            f"ListAgents did not complete ({error}); no SendMessage was sent.",
                        ) from error
                    identity += 1
                    row, to = select_row(rows, request["name"], request.get("selection"))
                    bound["to"] = to
                    # Check the frame with the address resolved from the listing.
                    if not frame_fits(sendmessage_call(message, request["actor"], to, identity)):
                        raise PathRefusal(
                            "control_frame_limit",
                            "SendMessage frame exceeds the 4,096-byte control-frame ceiling; "
                            "no SendMessage was sent.")
                    bound["row"] = row
                    bound["unreadable_rows"] = result["unreadable_rows"]
                    bound["ignored_fields"] = result["ignored_fields"]
            except PathRefusal as refusal:
                refuse(refusal)
                if refusal.candidates and has_actionable_selection(
                    refusal.candidates, message, request["actor"], identity
                ):
                    result["needs"] = "selection"
            else:
                call = sendmessage_call(message, request["actor"], to, identity)
                result["stage"] = "call"
                mailbox.observe(
                    request["message_id"], request["attempt_id"], "unknown",
                    request["evidence_ref"], json.dumps(bound, ensure_ascii=True, sort_keys=True),
                )
                # Once writing may begin, every uncertainty remains non-replayable.
                result["peer_input"] = "possible_submission"
                child.send(call)
                evidence = {"target": to}
                try:
                    tool_result = child.reply(identity)
                except JsonRpcErrorReply as error:
                    evidence["rpc_error"] = error.response
                    result["reason"] = "jsonrpc_error"
                else:
                    evidence["tool_result"] = tool_result
                    supported = supported_tool_result(tool_result)
                    if supported and (tool_result.get("isError", False) or any(
                        re.match(r"Not sent\b", item["text"]) for item in tool_result["content"]
                    )):
                        result["reason"] = "tool_error"
                    elif supported and tool_result["content"]:
                        result["reason"] = "unverified_tool_result"
                    else:
                        result["reason"] = "unsupported_tool_result"
                # No verified success form exists. Retain the reply as evidence of uncertainty.
                mailbox.observe(
                    request["message_id"], request["attempt_id"], "unknown",
                    request["evidence_ref"], json.dumps(evidence, ensure_ascii=True, sort_keys=True),
                )
    except InspectionError as error:
        result["reason"] = str(error)
    except (ValueError, RecursionError, OSError, sqlite3.Error, MailboxError):
        result["reason"] = "local_or_protocol_failure"
    finally:
        if child is not None:
            result["owned_child"] = child.close()
        if mailbox is not None:
            mailbox.close()
    # Fixed vocabulary, a bounded request, and candidate rows read within the stdout
    # limit keep this single result bounded.
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
