#!/usr/bin/env python3
"""Read-only evidence for installed-member acceptance in Cursor.

Each operation prints one JSON document for the person or agent grading a
Cursor Agent CLI run of an installed Provingkit member.

``read-stream TRANSCRIPT --installed-root ROOT --skill NAME --client EXECUTABLE``
    Reads one ``cursor-agent -p --output-format stream-json`` transcript,
    saved as a regular file; a pipe is refused. Reports the start event's
    fields, the result, every ``SKILL.md`` the run read with the read tool
    and which copy it came from, which files of the installed Skill it read
    with the read tool and whether those bytes match the installed copy, the
    installed Skill's links, special entries, and unreadable entries, the
    tools the run used, and its shell commands, which are listed, not
    analyzed. Cursor's start event lists no Skills, plugins, or tools, so
    reads and tool use come only from tool-call events.

``check-shadowing --skill NAME --plugin NAME --installed-root ROOT [--home DIR] [--workspace DIR ...]``
    Lists every copy of the Skill and every folder of the member under the
    path families Cursor recognizes, at user level and anywhere in each
    workspace, and every copy of the Skill in each workspace's .cursor/rules,
    where Cursor also loads Skills, with its version and whether its bytes
    equal the installed copy. Symbolic links that its folder walks meet are
    followed only after they are reported; the settings files and Claude's
    installed_plugins.json are read through links without a record. Each
    root is walked on its own, as Cursor 2026.12.02 walks its Skill folders
    at user level and at a workspace's root, so a copy takes the family and
    kind of the first root that reaches it and lists the other routes the
    walks took to it; the output's notes say how to read this. It runs
    ``git rev-parse --show-toplevel`` in each workspace, as Cursor does, to
    tell whether Cursor searches the workspace below its root, and records
    git's outcome.

``check-installed --installed DIR --candidate DERIVATIVE.json``
    Compares the member folder Cursor reads with the member ZIP that
    ``member_zip.py`` builds for the Agent Plugins or Claude target, as the
    ZIP's record describes it: each file's SHA-256 digest, each file's and
    subfolder's full mode, and missing, extra, linked, and unreadable
    entries. Of the member folder itself only the kind is compared; its mode
    and the record's member root mode are reported beside the comparison,
    since the installer, not the candidate, sets it. It is meant for folders
    installed from that ZIP or, with the Claude ZIP's record, from the Claude
    marketplace. A folder that holds .cursor-plugin/, as every install from
    the Cursor projection does and neither ZIP does, is taken as installed
    from that projection and is not graded, since it could never equal the
    record. The check sees only the folder, not how it was installed, so for
    any other folder it reports the route as unknown.

Exit status: 0 when the observation was made (for ``check-installed``, when
the folder equals the record); 3 when ``check-installed`` finds a
difference; 4 when ``check-installed`` does not grade the folder because it
holds .cursor-plugin/; 1 when an input is refused, with
``{"status": "rejected", "reason": ...}`` on stdout; 2 when the command
line is malformed, with usage on stderr and nothing on stdout.

Nothing here starts Cursor or writes to the folders it reads. The event
shapes are those Cursor Agent CLI 2026.12.02-5c6ebdc writes, read statically
from its bundle; another version can change them.
"""

import argparse
import errno
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys


START_FIELDS = ("session_id", "model", "apiKeySource", "cwd", "permissionMode")
KNOWN_EVENTS = {"system", "user", "assistant", "tool_call", "thinking", "usage",
                "interaction_query", "retry", "connection", "result"}
TOOL_CALL_METADATA = {"hookAdditionalContexts", "toolCallId", "startedAtMs", "completedAtMs"}
PATH_ARGUMENTS = {"readToolCall": "path", "lsToolCall": "path", "grepToolCall": "path",
                  "globToolCall": "targetDirectory", "editToolCall": "path",
                  "deleteToolCall": "path"}
# Cursor's manifest search order, from the same bundle.
MANIFESTS = (".cursor-plugin/plugin.json", ".claude-plugin/plugin.json", "plugin.json")
MANIFEST_FOLDERS = {".cursor-plugin", ".claude-plugin"}
# The Skill folders, in the order Cursor 2026.12.02 loads Skills from them at a
# workspace's root and at user level. It also loads Skills from them below the
# root of each workspace it searches for them (ShadowScan.deeper_search_runs).
SKILL_FOLDERS = (".cursor/skills", ".claude/skills", ".codex/skills", ".grok/skills",
                 ".agents/skills")
RULES = ".cursor/rules"
# The path families Cursor recognizes, and how each is scanned. "skills" walks
# a folder as Cursor 2026.12.02 walks skill folders: up to SKILL_DEPTH levels,
# following links, skipping dot-names and CURSOR_SKIPPED_NAMES. "plugins" walks
# member folders more widely, dot-folders included. "cloud" lists .md files, each
# named as read-stream names a read of it (a SKILL.md by its folder, any other
# file by its stem) and by its frontmatter, under the rule other copies follow.
# The Skill folders come first, then .cursor/skills-cursor, which Cursor loads
# Skills from after them, at user level only. .cursor/rules is a family only at a
# workspace's root, the one place Cursor loads Skills from it, so it is not in
# FAMILIES.
FAMILY_SCAN = {
    **dict.fromkeys(SKILL_FOLDERS, "skills"), ".cursor/skills-cursor": "skills",
    ".cursor/cloud-skills": "cloud", ".cursor/plugins": "plugins",
    ".claude/plugins": "plugins", RULES: "skills",
}
FAMILIES = tuple(family for family in FAMILY_SCAN if family != RULES)
# The variable that points git at a repository other than the one around the folder
# it runs in. A git hook exports it, so a scan run from a hook would otherwise find
# that repository from every workspace.
GIT_REDIRECT = "GIT_DIR"
GIT_TIMEOUT = 15
# The first folder of each family. Below a workspace's root Cursor 2026.12.02
# matches family folders without regard to case; at the root it joins the
# names exactly. .cursor/cloud-skills is matched by its exact name everywhere,
# as Cursor's read labeler matches it.
CONFIG_FOLDERS = {family.split("/")[0] for family in FAMILIES}
CURSOR_SKIPPED_NAMES = {"node_modules", "__pycache__", "dist", "build"}
# The folders Cursor 2026.12.02 leaves out when it searches a workspace for
# .cursor, .agents, and other family folders (its excludeGlobs list), matched
# without regard to case, as its walker's --iglob matches them.
WORKSPACE_EXCLUDED_NAMES = {
    "node_modules", ".git", ".turbo", ".next", ".cache", ".pnpm", ".yarn", "dist", "build",
    "out", "target", ".vscode", ".idea", "venv", "__pycache__", "logs", "tmp", "temp",
}
PLUGIN_SKIPPED_NAMES = {".git", "node_modules", "__pycache__"}
SKILL_DEPTH = 10
PLUGIN_DEPTH = 12
WORKSPACE_DEPTH = 10
DIFFERENCE_LIMIT = 50
STREAM_NOTES = (
    "Skill reads are reads of SKILL.md seen in tool-call events. Cursor sends "
    "Skill content in the request context, which the transcript does not record, "
    "so it cannot show which copies Cursor sent; check-shadowing shows which "
    "copies Cursor could see.",
    "read_from_installed is true when a read-tool read of the installed SKILL.md was "
    "delivered, and null when there was no delivered read-tool read of it: not observed, "
    "not absent. installed_body_read is true when a complete read without line numbers "
    "delivered the installed bytes, false when every delivered read was complete, without "
    "line numbers, and different, and null otherwise, as when one complete read differed "
    "and another was partial.",
    "Only read-tool calls are analyzed. Shell, grep, and other tools can also read "
    "Skill files: shell_commands lists shell calls, path_evidence lists calls that "
    "name a path (read, ls, grep, glob, edit, and delete), and a grep or glob call that "
    "names none, like calls of other tools, appears only in tool_inventory. A file in "
    "files_not_read_by_read_tool had no delivered read-tool read in the transcript, "
    "which is why read_from_installed is null rather than false when SKILL.md is in "
    "that list: the file may still have reached the model another way. That list holds "
    "only regular files that could be read; the installed Skill's links, special "
    "entries, and unreadable entries are listed in symlinks, special, and unreadable.",
    "Delivered bytes are compared with the installed copy as it is when read-stream runs, "
    "and check-installed compares the installed copy with the candidate as it is when "
    "check-installed runs. Together they bind the delivered bytes to the candidate only "
    "if the installed copy does not change between the two runs and check-installed finds "
    "it equal. check-installed is meant for folders installed from the Agent Plugins or "
    "Claude member ZIP or from the Claude marketplace, and does not grade a folder that "
    "holds .cursor-plugin/, as one installed from the Cursor projection does. For a "
    "complete read of the installed SKILL.md without line numbers, the content_sha256 in "
    "its skill_reads entry can also be compared with the candidate record's digest for "
    "that file.",
    "The transcript does not name the client that wrote it; client records the "
    "executable the grader named, its resolved path, and its SHA-256. The launcher's "
    "bytes are the same across Cursor builds, so its digest does not name the build; "
    "the folder holding the resolved executable does.",
    "The tool inventory lists only tools the run called; Cursor's start event lists "
    "no tools, Skills, or plugins.",
    "Paths are compared as written in the transcript, after resolving relative paths "
    "against the start event's cwd; symbolic links are not resolved.",
    "What these notes say of Cursor, and the event shapes read here, come from a static "
    "read of Cursor Agent CLI 2026.12.02-5c6ebdc; another build can change them.",
)
STREAM_OPEN_ITEMS = (
    "Whether the model reads SKILL.md through the read tool at all, rather than "
    "working from the Skill content in its request, is unobserved until the first "
    "real recording.",
)


class Refusal(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def within(path, root):
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def skipped(name, mode):
    if mode == "plugins":
        return name in PLUGIN_SKIPPED_NAMES
    return name.startswith(".") or name in CURSOR_SKIPPED_NAMES


def read_link(path):
    """A symbolic link's target and None, or None and why it could not be read."""
    try:
        return os.readlink(path), None
    except OSError as error:
        return None, error.strerror


def linked_components(path):
    """Each component of an absolute path that is a symbolic link, with its target
    (None when it cannot be read).

    Empty when the path resolves to itself.
    """
    if os.path.realpath(path) == path:
        return []
    links, current = [], os.sep
    for part in path.split(os.sep):
        if part:
            current = os.path.join(current, part)
            if os.path.islink(current):
                links.append({"path": current, "target": read_link(current)[0]})
    return links


def manifest_of(directory, linked_folders=True):
    """The first manifest in Cursor's order that is a regular file, not a link.

    With linked_folders false, a manifest whose folder is a link is passed over too.
    """
    for name in MANIFESTS:
        path = os.path.join(directory, name)
        folder = os.path.dirname(name)
        if folder and not linked_folders and os.path.islink(os.path.join(directory, folder)):
            continue
        if os.path.isfile(path) and not os.path.islink(path):
            try:
                value = read_json(path)
            except (OSError, ValueError):
                return {"file": name, "error": "unreadable manifest"}
            if not isinstance(value, dict):
                return {"file": name, "error": "manifest is not an object"}
            return {"file": name, "name": value.get("name"), "version": value.get("version")}
    return None


def read_regular(path, follow=True, limit=None):
    """The bytes of a regular file (at most limit); never blocks on a FIFO or device.

    Raises OSError when the path is not a regular file (or, with follow
    false, is a link).
    """
    flags = os.O_RDONLY | os.O_NONBLOCK | (0 if follow else os.O_NOFOLLOW)
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", path)
        chunks, size = [], 0
        while limit is None or size < limit:
            chunk = os.read(descriptor, 1 << 20 if limit is None else min(1 << 20, limit - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def finite_number(text):
    """A JSON number as a float; ValueError when it is too large for one."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"number out of range: {text}")
    return value


def no_constant(name):
    raise ValueError(f"not a JSON value: {name}")


JSON_DEPTH_LIMIT = 256


def nests_too_deeply(value):
    """Whether value's arrays and objects nest more than JSON_DEPTH_LIMIT levels deep.

    The walk keeps its own stack, so a deep value cannot exhaust Python's.
    """
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            if depth > JSON_DEPTH_LIMIT:
                return True
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, depth + 1) for child in children)
    return False


def read_json(path):
    """A regular file's JSON value; OSError or ValueError when it is not one.

    NaN and Infinity are not JSON, and a number with a fraction or exponent too
    large for a float would read as an infinity, so a file holding any of them is
    unreadable rather than a source of output that is not JSON. So is a value whose
    arrays and objects nest more than 256 levels deep, a limit set well below the
    depth at which the parser or the output can fail.
    """
    text = read_regular(path).decode("utf-8")
    try:
        value = json.loads(text, parse_constant=no_constant, parse_float=finite_number)
    except RecursionError as error:
        raise ValueError("JSON nested too deeply") from error
    if nests_too_deeply(value):
        raise ValueError("JSON nested too deeply")
    return value


def walk_tree(top):
    """Every entry under top without following links: kind, full mode, file digest.

    Folder keys end in "/". An entry that cannot be read is listed in
    unreadable; the walk goes on.
    """
    entries, unreadable = {}, []
    stack = [""]
    while stack:
        prefix = stack.pop()
        try:
            with os.scandir(os.path.join(top, prefix) if prefix else top) as iterator:
                children = sorted(iterator, key=lambda entry: entry.name)
        except OSError as error:
            unreadable.append({"path": prefix or "./", "error": error.strerror})
            continue
        for child in children:
            relative = prefix + child.name
            try:
                status = os.lstat(child.path)
                mode = stat.S_IMODE(status.st_mode)
                if stat.S_ISLNK(status.st_mode):
                    entries[relative] = {"kind": "symlink", "mode": mode, "sha256": None,
                                         "target": os.readlink(child.path)}
                elif stat.S_ISDIR(status.st_mode):
                    entries[relative + "/"] = {"kind": "directory", "mode": mode, "sha256": None}
                    stack.append(relative + "/")
                elif stat.S_ISREG(status.st_mode):
                    entries[relative] = {"kind": "file", "mode": mode, "sha256": None}
                    entries[relative]["sha256"] = digest(read_regular(child.path, follow=False))
                else:
                    entries[relative] = {"kind": "special", "mode": mode, "sha256": None}
            except OSError as error:
                unreadable.append({"path": relative, "error": error.strerror})
    unreadable.sort(key=lambda item: item["path"])
    return entries, unreadable


def client_record(path):
    """Which executable the grader says wrote the transcript; it is read, never run."""
    return {"path": path, "resolved": os.path.realpath(path),
            "sha256": digest(read_regular(path))}


def file_digest(path):
    """SHA-256 of a regular file's bytes, or None when it cannot be read as one."""
    try:
        return digest(read_regular(path))
    except OSError:
        return None


def skill_tree(top):
    """A Skill folder's readable files by digest, its links and special entries, and what failed."""
    entries, unreadable = walk_tree(top)
    files = {path: entry["sha256"] for path, entry in entries.items()
             if entry["kind"] == "file" and entry["sha256"] is not None}
    links = sorted(path for path, entry in entries.items() if entry["kind"] == "symlink")
    special = sorted(path for path, entry in entries.items() if entry["kind"] == "special")
    return files, links, special, unreadable


# read-stream

def parse_events(path):
    try:
        raw = read_regular(path)
    except OSError as error:
        raise Refusal(f"cannot read transcript: {error.strerror}") from error
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Refusal("transcript is not UTF-8") from error
    events = []
    # Only "\n" ends an event: JSON.stringify leaves U+0085, U+2028, and U+2029
    # unescaped inside strings, and str.splitlines() would split on them.
    for number, line in enumerate(text.split("\n"), start=1):
        line = line.removesuffix("\r")
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError as error:
            raise Refusal(f"line {number} is not JSON") from error
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise Refusal(f"line {number} is not a stream-json event")
        events.append(event)
    return raw, events


def merge_tool_calls(events):
    """Join each call's started and completed events; one call_id names one call.

    The tool is the one key ending in ``ToolCall`` (the protobuf oneof); a
    call with two such keys is refused, and one with none is kept as
    ``unknown``. Any other key that is not known metadata is collected, not
    allowed to hide the call. A second, different result for one call_id is
    refused.
    """
    calls, unrecognized = {}, []
    for number, event in enumerate(events, start=1):
        if event["type"] != "tool_call":
            continue
        call_id = event.get("call_id")
        if not isinstance(call_id, str) or not call_id:
            raise Refusal(f"event {number}: tool call has no non-empty string call_id")
        tool_call = event.get("tool_call")
        if not isinstance(tool_call, dict):
            raise Refusal(f"tool call {call_id!r} carries no tool")
        kinds = [key for key in tool_call if key.endswith("ToolCall")]
        if len(kinds) > 1:
            raise Refusal(f"call_id {call_id!r} names more than one tool: {', '.join(sorted(kinds))}")
        kind = kinds[0] if kinds else "unknown"
        for key in tool_call:
            if (key not in TOOL_CALL_METADATA and not key.endswith("ToolCall")
                    and key not in unrecognized):
                unrecognized.append(key)
        body = tool_call.get(kind) if kind != "unknown" else {}
        body = body if isinstance(body, dict) else {}
        args = body.get("args") if isinstance(body.get("args"), dict) else None
        call = calls.get(call_id)
        if call is None:
            call = calls[call_id] = {"kind": kind, "args": {}, "result": None}
        elif call["kind"] != kind:
            raise Refusal(f"call_id {call_id!r} changes its tool from {call['kind']} to {kind}")
        if args is not None:
            key = PATH_ARGUMENTS.get(kind, "path")
            if call["args"] and call["args"].get(key) != args.get(key):
                raise Refusal(f"call_id {call_id!r} changes its {key} argument")
            call["args"] = args
        if isinstance(body.get("result"), dict):
            if call["result"] is not None and call["result"] != body["result"]:
                raise Refusal(f"call_id {call_id!r} has two different results")
            call["result"] = body["result"]
    return calls, sorted(unrecognized)


def skill_key(name):
    """A Skill name as Cursor 2026.12.02 compares it: trimmed, lowercased,
    each run of whitespace as "-", and characters outside [a-z0-9.-] removed."""
    if not isinstance(name, str):
        return None
    return re.sub(r"[^a-z0-9.-]", "", re.sub(r"\s+", "-", name.strip().lower()))


def names_skill(skill, name, declared):
    """Whether a copy named name, whose frontmatter declares declared, is the Skill.

    The one rule both operations use, for folder and cloud-skill copies alike.
    """
    return skill_key(skill) in (skill_key(name), skill_key(declared))


def frontmatter_name_in(text):
    """The name a SKILL.md's frontmatter declares, or None."""
    lines = text[:8192].split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            return None
        if line.startswith("name:"):
            return line[len("name:"):].strip().strip("'\"") or None
    return None


def skill_name(path):
    if os.path.basename(path) == "SKILL.md":
        return os.path.basename(os.path.dirname(path)) or None
    if "/.cursor/cloud-skills/" in path and path.endswith(".md"):
        return os.path.basename(path)[:-3]
    return None


def observe_read(call_id, call, cwd, roots):
    path = call["args"].get("path")
    if not isinstance(path, str):
        return None
    if not os.path.isabs(path) and cwd:
        path = os.path.join(cwd, path)
    path = os.path.normpath(path)
    installed_root = next((root for root in roots if within(path, root)), None)
    outcome = call["result"] or {}
    success = outcome.get("success") if isinstance(outcome.get("success"), dict) else None
    failure = outcome.get("error") if isinstance(outcome.get("error"), dict) else None
    status = "delivered" if success is not None else "error" if failure is not None else "unfinished"
    content = success.get("content") if success is not None else None
    content = content if isinstance(content, str) else None
    args = call["args"]
    partial = bool(args.get("offset") is not None or args.get("limit") is not None
                   or (success or {}).get("readRange") or (success or {}).get("exceededLimit"))
    numbered = bool(args.get("includeLineNumbers") or (success or {}).get("includeLineNumbers"))
    installed_sha256 = file_digest(path) if installed_root else None
    content_sha256 = (digest(content.encode("utf-8", "surrogatepass"))
                      if content is not None else None)
    matches = None
    if (status == "delivered" and content_sha256 and installed_sha256
            and not partial and not numbered):
        matches = content_sha256 == installed_sha256
    return {
        "call_id": call_id, "path": path,
        "provider": "installed" if installed_root else "other",
        "installed_relative": os.path.relpath(path, installed_root) if installed_root else None,
        "status": status,
        "error": failure.get("errorMessage") if failure is not None else None,
        "content_sha256": content_sha256, "installed_sha256": installed_sha256,
        "content_matches_installed": matches, "partial": partial,
        "line_numbered": numbered,
        "frontmatter_name": (frontmatter_name_in(content)
                             if content is not None and not numbered else None),
    }


def read_stream(arguments):
    raw, events = parse_events(arguments.transcript)
    starts = [event for event in events
              if event["type"] == "system" and event.get("subtype") == "init"]
    if len(starts) != 1:
        raise Refusal(f"expected one start event, found {len(starts)}")
    start = starts[0]
    session = start.get("session_id")
    if not isinstance(session, str) or not session:
        raise Refusal("start event has no session_id")
    for number, event in enumerate(events, start=1):
        if "session_id" in event and event["session_id"] != session:
            raise Refusal(f"event {number} belongs to another session")
    results = [event for event in events if event["type"] == "result"]
    if len(results) > 1:
        raise Refusal(f"expected at most one result event, found {len(results)}")

    cwd = start.get("cwd") if isinstance(start.get("cwd"), str) else None
    given_root = os.path.normpath(os.path.abspath(arguments.installed_root))
    roots = [given_root]
    if os.path.realpath(given_root) != given_root:
        roots.append(os.path.realpath(given_root))
    calls, unrecognized_keys = merge_tool_calls(events)
    client = client_record(arguments.client)

    reads, evidence, counts, mcp_tools, shell_commands = [], [], {}, [], []
    for call_id, call in calls.items():
        kind = call["kind"]
        counts[kind] = counts.get(kind, 0) + 1
        args = call["args"]
        if kind == "readToolCall":
            observation = observe_read(call_id, call, cwd, roots)
            if observation is not None:
                reads.append(observation)
        if kind in PATH_ARGUMENTS and isinstance(args.get(PATH_ARGUMENTS[kind]), str):
            path = args[PATH_ARGUMENTS[kind]]
            if not os.path.isabs(path) and cwd:
                path = os.path.join(cwd, path)
            path = os.path.normpath(path)
            evidence.append({"tool": kind, "path": path, "call_id": call_id,
                             "provider": "installed" if any(within(path, root) for root in roots)
                             else "other"})
        if kind == "mcpToolCall":
            name = (f"{args.get('providerIdentifier')}:{args.get('toolName')}"
                    if args.get("providerIdentifier") and args.get("toolName")
                    else args.get("name"))
            if name and name not in mcp_tools:
                mcp_tools.append(name)
        if kind == "shellToolCall" and isinstance(args.get("command"), str):
            shell_commands.append(args["command"])

    skill_reads = []
    for observation in reads:
        name = skill_name(observation["path"])
        if name is not None:
            skill_reads.append({"skill": name, **observation})

    skill = arguments.skill
    skill_directories = [os.path.join(root, "skills", skill) for root in roots]
    other_copies = []
    for load in skill_reads:
        if (names_skill(skill, load["skill"], load["frontmatter_name"])
                and load["provider"] == "other"
                and load["status"] == "delivered" and load["path"] not in other_copies):
            other_copies.append(load["path"])
    files_read = []
    delivered = set()
    for observation in reads:
        directory = next((item for item in skill_directories
                          if within(observation["path"], item)), None)
        if directory is None:
            continue
        relative = os.path.relpath(observation["path"], directory)
        files_read.append({"relative": relative, "call_id": observation["call_id"],
                           "status": observation["status"],
                           "content_matches_installed": observation["content_matches_installed"]})
        if observation["status"] == "delivered":
            delivered.add(relative)
    installed_reads = [item for item in files_read
                       if item["relative"] == "SKILL.md" and item["status"] == "delivered"]
    matches = [item["content_matches_installed"] for item in installed_reads]
    if True in matches:
        body = True
    elif matches and all(match is False for match in matches):
        body = False
    else:
        body = None
    if os.path.isdir(skill_directories[0]):
        on_disk, links, special, unreadable = skill_tree(skill_directories[0])
        files_not_read = [relative for relative in sorted(on_disk) if relative not in delivered]
    else:
        files_not_read = links = special = unreadable = None

    unrecognized = []
    for event in events:
        if event["type"] not in KNOWN_EVENTS and event["type"] not in unrecognized:
            unrecognized.append(event["type"])
    result = results[0] if results else None
    if result is None:
        result_view = {"present": False}
    else:
        result_view = {"present": True, "subtype": result.get("subtype"),
                       "is_error": result.get("is_error"), "text": result.get("result"),
                       "duration_ms": result.get("duration_ms")}
    return 0, {
        "contract": "cursor-member-stream-observation-v1",
        "transcript": str(arguments.transcript),
        "transcript_sha256": digest(raw),
        "client": client,
        "event_count": len(events),
        "installed_root": given_root,
        "installed_root_links": linked_components(given_root),
        "skill": skill,
        "start": {**{field: start.get(field) for field in START_FIELDS},
                  "unreviewed_fields": sorted(set(start) - {"type", "subtype", *START_FIELDS})},
        "result": result_view,
        "complete": bool(result and result.get("subtype") == "success"
                         and result.get("is_error") is False),
        "installed_skill": {
            "read_from_installed": True if installed_reads else None,
            "installed_body_read": body,
            "other_copies_read_by_read_tool": other_copies,
            "files_read": files_read,
            "files_not_read_by_read_tool": files_not_read,
            "symlinks": links,
            "special": special,
            "unreadable": unreadable,
        },
        "skill_reads": skill_reads,
        "path_evidence": evidence,
        "tool_inventory": {"source": "tool calls observed in the transcript",
                           "counts": dict(sorted(counts.items())), "mcp_tools": mcp_tools},
        "shell_commands": shell_commands,
        "unrecognized_events": unrecognized,
        "unrecognized_tool_call_keys": unrecognized_keys,
        "notes": list(STREAM_NOTES),
        "open_items": list(STREAM_OPEN_ITEMS),
    }


# check-shadowing

SHADOW_NOTES = (
    "Each root is walked on its own, entering each real folder once per root, as Cursor "
    "2026.12.02 walks its Skill folders at user level and at a workspace's root. A copy "
    "takes the family and kind of the first root that reaches it, and the other routes the "
    "walks took to it are listed in also_reached_via. Only a path whose name, or the "
    "copy's frontmatter, names the Skill counts as the copy's own path or a route to it. "
    "The copy and each route give, in root, the path of the root whose walk took them, as "
    "roots lists it. Since one root's walk enters each real folder once, by the first route "
    "it takes there, it takes one route at most to a Skill folder, and enters a cloud-skill "
    "folder that several routes lead to by one of them only; separate file names that lead "
    "to one cloud-skill file are separate routes. A root that lies inside another root's "
    "folders reaches some of the same paths, so a route can repeat the copy's own path, or "
    "another route's, from another root.",
    "Each root's walk, and each workspace's search for family folders, reports its own "
    "symlink, unreadable, and depth cut-off records. So one link, unreadable folder, or "
    "cut-off path can appear once for each root or workspace search that reached it, as "
    "when one root's folder is linked into another's, one root lies inside another's "
    "folders, or a root lies inside a workspace.",
    "Within a root the scan takes sibling folders in the order Cursor 2026.12.02 takes them "
    "in each folder it walks to load Skills: the Skill folders at user level and at a "
    "workspace's root, the user's .cursor/skills-cursor, and a workspace's .cursor/rules. "
    "Each listing is sorted by byte order and taken last entry first. So where one of those "
    "folders reaches a folder by more than one route, the route listed, and near the depth "
    "limit whether it reaches a copy at all, match Cursor's. For family folders deeper "
    "inside a workspace, which Cursor, where deeper_search says it runs, finds by one search "
    "of the whole workspace rather than by walking each one, and for plugin roots, which the "
    "scan walks more widely than Skill folders, neither is established.",
    "roots lists the roots in the order the scan walks them. The folders Cursor 2026.12.02 "
    "loads standalone Skills from come first, in this order: each workspace's .cursor/rules "
    "and Skill folders at its root, the user's Skill folders and .cursor/skills-cursor, and "
    "the Skill folders below the root of each workspace where deeper_search says Cursor's "
    "search runs. That search runs unless the workspace is the home folder or git, run in "
    "the workspace, finds no repository there; deeper_search's git gives git's exit status "
    "or why it could not run, and is null where git is not run. All other roots follow, so "
    "a copy that any of those folders reaches takes its family and kind. Each path is "
    "listed once, as the first root at that path.",
    "via_symlinks lists each link on a route's own path, from its root's parent folders "
    "down, as that root's walk took it. A link whose target passes through further links "
    "lists only its own target; its resolved path is in symlinks.",
    "Cursor Agent CLI 2026.12.02 refers to .cursor/cloud-skills only to label reads of "
    "files there and loads no Skills from that folder, so a cloud-skill copy is one a run "
    "could read. A SKILL.md there takes the name of the folder the walk entered it through, "
    "and any other .md file its stem.",
)


def plugin_table(installed_plugins):
    """installed_plugins.json's plugins object, or {} when the file has none."""
    plugins = (installed_plugins.get("plugins")
               if isinstance(installed_plugins, dict) else None)
    return plugins if isinstance(plugins, dict) else {}


def frontmatter_name(path):
    try:
        head = read_regular(path, limit=8192).decode("utf-8", "replace")
    except OSError:
        return None
    return frontmatter_name_in(head)


def unseen(relative, unreadable):
    """Whether a path could not be seen: it, or an entry holding it, was unreadable.

    walk_tree records an unreadable top folder as "./", which holds every path,
    and an entry it listed but could not stat without "/", since its kind is
    unknown; nothing under either was seen.
    """
    return any(item["path"] == "./" or relative == item["path"]
               or relative.startswith(item["path"].rstrip("/") + "/")
               for item in unreadable)


def compare_trees(observed, installed, unreadable=()):
    """File differences from the installed copy, leaving out paths that could not be read."""
    differences = []
    for relative in sorted(set(observed) | set(installed)):
        if unseen(relative, unreadable):
            continue
        if relative not in observed:
            differences.append({"path": relative, "kind": "missing"})
        elif relative not in installed:
            differences.append({"path": relative, "kind": "extra"})
        elif observed[relative] != installed[relative]:
            differences.append({"path": relative, "kind": "changed"})
    return differences


class ShadowScan:
    def __init__(self, arguments):
        self.skill = arguments.skill
        self.plugin = arguments.plugin
        self.home = os.path.normpath(os.path.abspath(arguments.home or os.path.expanduser("~")))
        self.workspaces = [os.path.normpath(os.path.abspath(item)) for item in arguments.workspace]
        self.installed_root = os.path.normpath(os.path.abspath(arguments.installed_root))
        self.installed_skill = os.path.join(self.installed_root, "skills", self.skill)
        if not os.path.isfile(os.path.join(self.installed_skill, "SKILL.md")):
            raise Refusal("installed root has no skills/<skill>/SKILL.md")
        files, links, special, unreadable = skill_tree(self.installed_skill)
        if links:
            raise Refusal("installed Skill contains symbolic links")
        if special:
            raise Refusal(f"installed Skill contains a special entry: {special[0]}")
        if unreadable:
            raise Refusal(f"installed Skill is not fully readable: {unreadable[0]['path']}")
        self.installed_files = files
        self.installed_skill_real = os.path.realpath(self.installed_skill)
        self.installed_root_real = os.path.realpath(self.installed_root)
        self.roots, self.copies, self.plugin_folders = [], [], []
        self.symlinks, self.unreadable, self.depth_cutoffs = [], [], []
        self.seen_folders = set()
        self.copy_by_real = {}
        self.claude_install_paths = self.claude_install_records()

    def claude_install_records(self):
        path = os.path.join(self.home, ".claude/plugins/installed_plugins.json")
        try:
            value = read_json(path)
        except (OSError, ValueError):
            return None
        paths = set()
        for entries in plugin_table(value).values():
            for entry in entries if isinstance(entries, list) else ():
                if isinstance(entry, dict) and isinstance(entry.get("installPath"), str):
                    paths.add(os.path.normpath(entry["installPath"]))
        return paths

    def link_target(self, link):
        """A link's target, or None after recording the link as unreadable."""
        target, error = read_link(link)
        if error is not None:
            self.unreadable.append({"path": link, "error": error})
        return target

    def note_link(self, link, root_real, followed):
        """Record a link. One whose target cannot be read is also recorded as
        unreadable, with a null target, resolved path, and outside_root."""
        target = self.link_target(link)
        resolved = os.path.realpath(link) if target is not None else None
        outside = not within(resolved, root_real) if resolved is not None else None
        record = {"link": link, "target": target, "resolved": resolved,
                  "outside_root": outside, "followed": followed}
        self.symlinks.append(record)
        return record, {"link": link, "target": target, "outside_root": outside}

    def add_root(self, scope, family, path):
        present = os.path.isdir(path)
        components = linked_components(path)
        entry = {"scope": scope, "family": family, "path": path, "present": present,
                 "symlink_target": self.link_target(path) if os.path.islink(path) else None,
                 "linked_components": components}
        self.roots.append(entry)
        if not present:
            return
        root_real = os.path.realpath(path)
        chain = [self.note_link(item["path"], root_real, True)[1] for item in components]
        self.walk(scope, family, path, root_real, chain)

    def entries(self, path):
        try:
            with os.scandir(path) as iterator:
                return sorted(iterator, key=lambda entry: entry.name)
        except OSError as error:
            self.unreadable.append({"path": path, "error": error.strerror})
            return []

    def cut_off(self, scope, family, path, limit):
        self.depth_cutoffs.append({"scope": scope, "family": family, "path": path, "limit": limit})

    def walk(self, scope, family, root, root_real, chain):
        """Walk one root as Cursor 2026.12.02 walks a Skill root: depth limit checked
        first, each real folder once, sibling folders in reverse byte order."""
        mode = FAMILY_SCAN[family]
        limit = PLUGIN_DEPTH if mode == "plugins" else SKILL_DEPTH
        visited = set()
        stack = [(root, 0, chain, None)]
        while stack:
            directory, depth, chain, link_record = stack.pop()
            if depth > limit:
                self.cut_off(scope, family, directory, limit)
                continue
            real = os.path.realpath(directory)
            if real in visited:
                continue
            visited.add(real)
            if link_record is not None:
                link_record["followed"] = True
            if mode == "plugins":
                self.consider_folder(scope, family, directory, chain)
            children = []
            for entry in self.entries(directory):
                linked = entry.is_symlink()
                if linked:
                    try:
                        status = os.stat(entry.path)
                    except OSError:
                        self.note_link(entry.path, root_real, False)
                        continue
                    is_directory, is_file = stat.S_ISDIR(status.st_mode), stat.S_ISREG(status.st_mode)
                else:
                    is_directory = entry.is_dir(follow_symlinks=False)
                    is_file = entry.is_file(follow_symlinks=False)
                if is_directory:
                    if skipped(entry.name, mode):
                        if linked:
                            self.note_link(entry.path, root_real, False)
                        continue
                    record, item = (self.note_link(entry.path, root_real, False) if linked
                                    else (None, None))
                    children.append((entry.path, depth + 1, chain + [item] if item else chain,
                                     record))
                elif is_file and self.matches(entry.name, mode):
                    item_chain = chain
                    if linked:
                        item_chain = chain + [self.note_link(entry.path, root_real, True)[1]]
                    if mode == "cloud":
                        self.consider(scope, family, entry.path, item_chain, root, cloud=True)
                    else:
                        self.consider(scope, family, directory, item_chain, root)
                elif linked:
                    self.note_link(entry.path, root_real, False)
            # Cursor's listings come sorted by byte order (libuv sorts them), and its
            # stack takes the last entry first. entries() sorts UTF-8 names the same way.
            stack.extend(children)

    def matches(self, name, mode):
        if mode == "cloud":
            return name.endswith(".md")
        return name == "SKILL.md"

    def consider_folder(self, scope, family, path, chain):
        name = os.path.basename(path)
        if name in MANIFEST_FOLDERS:
            return
        manifest = manifest_of(path)
        if manifest is None:
            return
        named = manifest.get("name") == self.plugin
        if not (named or name == self.plugin or name.startswith(self.plugin + "~")):
            return
        real = os.path.realpath(path)
        if real in self.seen_folders:
            return
        self.seen_folders.add(real)
        self.plugin_folders.append({
            "path": path, "family": family, "scope": scope, "manifest": manifest,
            "has_skill": os.path.isfile(os.path.join(path, "skills", self.skill, "SKILL.md")),
            "is_installed": os.path.realpath(path) == self.installed_root_real,
            "via_symlinks": chain,
        })

    def plugin_root(self, skill_dir, root_path):
        current = os.path.dirname(skill_dir)
        while within(current, root_path):
            if manifest_of(current) is not None:
                return current
            if current == root_path:
                break
            current = os.path.dirname(current)
        return None

    def consider(self, scope, family, skill_dir, chain, root_path, cloud=False):
        skill_file = skill_dir if cloud else os.path.join(skill_dir, "SKILL.md")
        declared = frontmatter_name(skill_file)
        name = skill_name(skill_dir) if cloud else os.path.basename(skill_dir)
        if not names_skill(self.skill, name, declared):
            return
        real = os.path.realpath(skill_dir)
        if real in self.copy_by_real:
            self.copy_by_real[real]["also_reached_via"].append(
                {"path": skill_dir, "family": family, "scope": scope, "root": root_path,
                 "via_symlinks": chain})
            return
        if cloud:
            kind, plugin_root = "cloud-skill", None
        elif FAMILY_SCAN[family] == "skills":
            kind, plugin_root = "standalone-skill", None
        else:
            plugin_root = self.plugin_root(skill_dir, root_path)
            kind = "plugin-skill" if plugin_root else "unmanaged-skill"
        body = file_digest(skill_file)
        skill_md_equal = None if body is None else body == self.installed_files["SKILL.md"]
        if cloud:
            tree_equal, differences = None, []
            unreadable = [] if body is not None else [
                {"path": os.path.basename(skill_dir), "error": "not readable as a regular file"}]
        else:
            files, links, other, unreadable = skill_tree(skill_dir)
            differences = compare_trees(files, self.installed_files, unreadable)
            differences += [{"path": relative, "kind": "symlink"} for relative in links]
            differences += [{"path": relative, "kind": "special"} for relative in other]
            tree_equal = None if unreadable else not differences
        listed = None
        if family == ".claude/plugins" and self.claude_install_paths is not None:
            listed = bool(plugin_root) and (
                os.path.normpath(plugin_root) in self.claude_install_paths
                or os.path.realpath(plugin_root) in self.claude_install_paths)
        copy = {
            "skill_dir": skill_dir, "family": family, "scope": scope, "root": root_path,
            "kind": kind, "frontmatter_name": declared, "plugin_root": plugin_root,
            "manifest": manifest_of(plugin_root) if plugin_root else None,
            "is_installed": real == self.installed_skill_real,
            "skill_md_equal": skill_md_equal, "skill_tree_equal": tree_equal,
            "differences": differences[:DIFFERENCE_LIMIT],
            "differences_truncated": len(differences) > DIFFERENCE_LIMIT,
            "unreadable": unreadable,
            "via_symlinks": chain,
            "also_reached_via": [],
            "listed_in_claude_installed_plugins": listed,
        }
        self.copy_by_real[real] = copy
        self.copies.append(copy)

    def workspace_roots(self, workspace):
        """Family folders below a workspace's root, following linked subfolders."""
        found, visited = [], set()
        workspace_real = os.path.realpath(workspace)
        stack = [(workspace, 0, None)]
        while stack:
            directory, depth, link_record = stack.pop()
            if depth > WORKSPACE_DEPTH:
                self.cut_off("workspace", None, directory, WORKSPACE_DEPTH)
                continue
            real = os.path.realpath(directory)
            if real in visited:
                continue
            visited.add(real)
            if link_record is not None:
                link_record["followed"] = True
            listing = self.entries(directory)
            if depth:
                found += self.nested_families(listing)
            children = []
            for entry in listing:
                if entry.name.lower() in WORKSPACE_EXCLUDED_NAMES:
                    continue
                if entry.is_symlink():
                    if os.path.isdir(entry.path):
                        record, _ = self.note_link(entry.path, workspace_real, False)
                        children.append((entry.path, depth + 1, record))
                elif entry.is_dir(follow_symlinks=False):
                    children.append((entry.path, depth + 1, None))
            stack.extend(reversed(children))
        return found

    @staticmethod
    def nested_families(listing):
        """Family folders in one folder below a workspace's root, matched without
        regard to case (.cursor/cloud-skills by its exact name) and named by their
        family, in FAMILIES order.

        A config folder that cannot be listed adds no unreadable record here; the
        workspace walk records it when it goes in.
        """
        found = []
        for entry in listing:
            config = entry.name.lower()
            if config not in CONFIG_FOLDERS or not os.path.isdir(entry.path):
                continue
            try:
                with os.scandir(entry.path) as iterator:
                    names = sorted(item.name for item in iterator)
            except OSError:
                continue
            for name in names:
                family = f"{config}/{name.lower()}"
                path = os.path.join(entry.path, name)
                if (FAMILY_SCAN.get(family) == "cloud"
                        and f"{entry.name}/{name}" != family):
                    continue
                if family in FAMILIES and os.path.isdir(path):
                    found.append((family, path))
        return sorted(found, key=lambda item: (FAMILIES.index(item[0]), item[1]))

    def workspace_claude_settings(self):
        records = []
        for workspace in self.workspaces:
            for name in (".claude/settings.json", ".claude/settings.local.json"):
                path = os.path.join(workspace, name)
                if not os.path.exists(path):
                    continue
                try:
                    value = read_json(path)
                except (OSError, ValueError) as error:
                    records.append({"workspace": workspace, "file": name,
                                    "error": type(error).__name__})
                    continue
                records.append({"workspace": workspace, "file": name,
                                "enabledPlugins": value.get("enabledPlugins")
                                if isinstance(value, dict) else None})
        return records

    def local_plugins(self):
        local = os.path.join(self.home, ".cursor/plugins/local")
        local_real = os.path.realpath(local)
        records = []
        for entry in self.entries(local) if os.path.isdir(local) else []:
            linked = entry.is_symlink()
            # The walk of .cursor/plugins records a link here whose target cannot be read.
            target = read_link(entry.path)[0] if linked else None
            directory = os.path.isdir(entry.path)
            records.append({
                "name": entry.name, "path": entry.path,
                "symlink_target": target,
                "target_outside_local": (False if not linked else None if target is None
                                         else not within(os.path.realpath(entry.path),
                                                         local_real)),
                "is_directory": directory,
                "manifest": manifest_of(entry.path) if directory else None,
            })
        return records

    def claude_plugin_records(self):
        path = os.path.join(self.home, ".claude/plugins/installed_plugins.json")
        settings_path = os.path.join(self.home, ".claude/settings.json")
        try:
            installed = read_json(path)
        except (OSError, ValueError):
            return None
        try:
            enabled = read_json(settings_path).get("enabledPlugins") or {}
        except (OSError, ValueError, AttributeError):
            enabled = {}
        records = []
        for key, entries in sorted(plugin_table(installed).items()):
            if key.split("@", 1)[0] != self.plugin:
                continue
            for entry in entries if isinstance(entries, list) else []:
                if isinstance(entry, dict):
                    records.append({"key": key, "installPath": entry.get("installPath"),
                                    "version": entry.get("version"), "scope": entry.get("scope"),
                                    "enabled": enabled.get(key) if isinstance(enabled, dict)
                                    else None})
        return records

    def cursor_settings(self):
        path = os.path.join(self.home, ".cursor/settings.json")
        try:
            value = read_json(path)
        except (OSError, ValueError):
            return None
        return value.get("enabled_plugins") if isinstance(value, dict) else None

    def deeper_search_runs(self, workspace):
        """Whether Cursor 2026.12.02 searches a workspace for family folders below its
        root (not when the workspace is the home folder, and not when git, run in the
        workspace, finds no repository there), and git's outcome: its exit status or
        why it could not run, or None when it is not run."""
        if workspace == self.home:
            return False, None
        environment = {name: value for name, value in os.environ.items()
                       if name != GIT_REDIRECT}
        try:
            completed = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"], cwd=workspace, env=environment,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=GIT_TIMEOUT, check=False)
        except subprocess.TimeoutExpired:
            return False, {"exit_status": None, "error": f"timed out after {GIT_TIMEOUT} s"}
        except OSError as error:
            reason = (error.strerror if error.filename is None
                      else f"{error.strerror}: {error.filename}")
            return False, {"exit_status": None, "error": reason}
        return completed.returncode == 0, {"exit_status": completed.returncode, "error": None}

    def run(self):
        roots = [("workspace", family, os.path.join(workspace, family))
                 for workspace in self.workspaces for family in (RULES,) + FAMILIES
                 if os.path.isdir(os.path.join(workspace, family))]
        roots += [("user", family, os.path.join(self.home, family)) for family in FAMILIES]
        # Cursor 2026.12.02 loads Skills from each workspace's .cursor/rules and root
        # Skill folders, then the user's Skill folders and .cursor/skills-cursor, then
        # the Skill folders below the root of each workspace it searches, and keeps the
        # first path it finds to each SKILL.md. The scan walks those roots first, in that
        # order, and then the others in the order they are collected here: plugin and
        # cloud-skill folders, a workspace's .cursor/skills-cursor, Claude install
        # records, and the other family folders below a workspace's root. It takes each
        # path once, as the first of those roots at that path.
        loaded = [(scope, family, path) for scope, family, path in roots
                  if family in (RULES,) + SKILL_FOLDERS
                  or (scope, family) == ("user", ".cursor/skills-cursor")]
        plugins_real = os.path.realpath(os.path.join(self.home, ".claude/plugins"))
        roots += [("claude-install-record", ".claude/plugins", path)
                  for path in sorted(self.claude_install_paths or ())
                  if not within(os.path.realpath(path), plugins_real)]
        deeper_search = []
        for workspace in self.workspaces:
            runs, git = self.deeper_search_runs(workspace)
            deeper_search.append({"workspace": workspace, "runs": runs, "git": git})
        for search in deeper_search:
            deeper = [("workspace", family, path)
                      for family, path in self.workspace_roots(search["workspace"])]
            roots += deeper
            if search["runs"]:
                loaded += [root for root in deeper if root[1] in SKILL_FOLDERS]
        first_at_path = {}
        for root in loaded + roots:
            first_at_path.setdefault(root[2], root)
        for root in first_at_path.values():
            self.add_root(*root)
        return 0, {
            "contract": "cursor-member-shadowing-v1",
            "skill": self.skill, "plugin": self.plugin,
            "home": self.home, "workspaces": self.workspaces, "deeper_search": deeper_search,
            "installed": {"root": self.installed_root, "skill_dir": self.installed_skill,
                          "skill_md_sha256": self.installed_files["SKILL.md"],
                          "files": len(self.installed_files)},
            "roots": self.roots,
            "copies": self.copies,
            "plugin_folders": self.plugin_folders,
            "local_plugins": self.local_plugins(),
            "claude_installed_plugins": self.claude_plugin_records(),
            "cursor_settings_enabled_plugins": self.cursor_settings(),
            "workspace_claude_settings": self.workspace_claude_settings(),
            "symlinks": self.symlinks,
            "depth_cutoffs": self.depth_cutoffs,
            "unreadable": self.unreadable,
            "notes": list(SHADOW_NOTES),
        }


# check-installed

DERIVATIVE_SCHEMA = "provingkit-member-zip-derivative-v1"
ROOT_ENTRY = "./"
# The folder the Cursor projection adds to every member, and neither member ZIP has.
CURSOR_MARKER = ".cursor-plugin"
NOT_GRADED = "not graded: install route not supported"
NOT_GRADED_STATUS = 4
INSTALLED_NOTES = (
    "The candidate record describes the member ZIP that member_zip.py builds for the "
    "Agent Plugins or Claude target, and equal is true only when the folder holds that "
    "ZIP's files with their modes. The check is meant for folders installed from that ZIP "
    "or, with the Claude ZIP's record, from the Claude marketplace.",
    "The installer, not the record, sets an installed folder's modes, and how the Claude "
    "marketplace sets them has not been observed, so a folder whose files all match can "
    "still differ in mode_changed.",
    "A folder that holds .cursor-plugin/ is taken as installed from the Cursor projection, "
    "the one projection that adds that folder. Neither ZIP holds it, so such a folder "
    "could never equal the record, and it is not graded: verdict says so, equal and "
    "entries are null, and the exit status is 4. The check sees only the folder, so "
    "install_route and verdict state the route it takes the folder to have, not one it "
    "observed: a folder installed from a ZIP that has since gained .cursor-plugin/ gets "
    "the same result, and its other differences are not listed.",
    "Without .cursor-plugin/ the check does not infer an install route, so install_route "
    "is unknown, and a difference can come from changed files or from an install route the "
    "check does not grade. Files present in both the folder and the record are compared "
    "whatever else differs.",
    "To tie the result to the ZIP, compare candidate.record_sha256 with the record digest "
    "kept from member_zip.py derive and checked by member_zip.py verify.",
)


def octal_mode(value, where):
    if not isinstance(value, str) or len(value) != 4 or any(c not in "01234567" for c in value):
        raise Refusal(f"candidate record has a malformed mode at {where}")
    return int(value, 8)


def load_derivative(path):
    """The entries a member_zip.py DERIVATIVE.json records, keyed as walk_tree keys them."""
    raw = read_regular(path)
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise Refusal("candidate record is not JSON") from error
    if not isinstance(record, dict) or record.get("schema") != DERIVATIVE_SCHEMA:
        raise Refusal(f"candidate is not a {DERIVATIVE_SCHEMA} record")
    rows, root = record.get("entries"), record.get("member_root")
    if not isinstance(rows, list) or not isinstance(root, dict):
        raise Refusal("candidate record has no entries or member root")
    expected = {ROOT_ENTRY: {"kind": "directory", "mode": octal_mode(root.get("mode"), "root"),
                             "sha256": None}}
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in ("file", "directory"):
            raise Refusal("candidate record has an entry that is not a file or folder")
        name, kind, sha256 = row.get("path"), row["kind"], row.get("sha256")
        if not isinstance(name, str) or name.endswith("/") != (kind == "directory"):
            raise Refusal("candidate record has a malformed entry path")
        parts = name.rstrip("/").split("/")
        if name.startswith("/") or any(part in ("", ".", "..") for part in parts):
            raise Refusal(f"candidate record has an entry outside the member: {name!r}")
        if (sha256 is not None) if kind == "directory" else not (
                isinstance(sha256, str) and len(sha256) == 64):
            raise Refusal(f"candidate record has a malformed digest at {name!r}")
        if name in expected:
            raise Refusal(f"candidate record lists {name!r} twice")
        expected[name] = {"kind": kind, "mode": octal_mode(row.get("mode"), name),
                          "sha256": sha256}
    identity = record.get("identity") if isinstance(record.get("identity"), dict) else {}
    archive = record.get("zip") if isinstance(record.get("zip"), dict) else {}
    summary = {"record": path, "record_sha256": digest(raw), "schema": DERIVATIVE_SCHEMA,
               "target": record.get("target"), "member": record.get("member"),
               "version": identity.get("version"), "zip_name": archive.get("name"),
               "zip_sha256": archive.get("sha256"), "entries": len(expected)}
    return summary, expected


def holds_cursor_marker(folder):
    """Whether folder holds .cursor-plugin/ as a folder of its own, not a link."""
    try:
        return stat.S_ISDIR(os.lstat(os.path.join(folder, CURSOR_MARKER)).st_mode)
    except OSError:
        return False


def check_installed(arguments):
    summary, expected = load_derivative(arguments.candidate)
    installed = os.path.normpath(os.path.abspath(arguments.installed))
    linked = os.path.islink(installed)
    target, link_error = read_link(installed) if linked else (None, None)
    try:
        status = os.stat(installed)
        kind = ("directory" if stat.S_ISDIR(status.st_mode)
                else "file" if stat.S_ISREG(status.st_mode) else "special")
    except OSError:
        status, kind = None, "absent"
    problems, found, unreadable = [], {}, []
    if linked:
        problems.append("installed folder is a symbolic link")
    if link_error is not None:
        problems.append(f"installed folder's link target cannot be read: {link_error}")
    if kind != "directory":
        problems.append(f"installed path is not a folder ({kind})")
    document = {
        "contract": "cursor-member-installed-v1",
        "installed": {"path": installed, "kind": kind, "symlink_target": target,
                      "manifest": (manifest_of(installed, linked_folders=False)
                                   if kind == "directory" else None)},
        "candidate": summary,
        "root_mode": {
            "installed": f"{stat.S_IMODE(status.st_mode):04o}" if kind == "directory" else None,
            "candidate": f"{expected[ROOT_ENTRY]['mode']:04o}",
        },
        "problems": problems,
        "notes": list(INSTALLED_NOTES),
    }
    if kind == "directory" and holds_cursor_marker(installed):
        return NOT_GRADED_STATUS, {**document, "install_route": "cursor-projection",
                                   "verdict": NOT_GRADED, "equal": None, "entries": None}
    if kind == "directory":
        found, unreadable = walk_tree(installed)
        found[ROOT_ENTRY] = {"kind": "directory", "mode": stat.S_IMODE(status.st_mode),
                             "sha256": None}
    entries = {"matching": 0, "changed": [], "missing": [], "extra": [], "mode_changed": [],
               "kind_changed": [], "symlinks": [], "special": [], "unreadable": unreadable}
    for path in sorted(set(expected) | set(found)):
        want, have = expected.get(path), found.get(path)
        if have is not None and have["kind"] == "symlink":
            entries["symlinks"].append({"path": path, "target": have["target"]})
        elif have is not None and have["kind"] == "special":
            entries["special"].append({"path": path})
        if have is None:
            if unseen(path, unreadable):
                continue
            entries["missing"].append({"path": path, "kind": want["kind"],
                                       "candidate_sha256": want["sha256"]})
            continue
        if want is None:
            entries["extra"].append({"path": path, "kind": have["kind"],
                                     "installed_sha256": have["sha256"]})
            continue
        if have["kind"] != want["kind"]:
            entries["kind_changed"].append({"path": path, "installed_kind": have["kind"],
                                            "candidate_kind": want["kind"]})
            continue
        same = True
        if want["kind"] == "file" and have["sha256"] is not None and have["sha256"] != want["sha256"]:
            entries["changed"].append({"path": path, "installed_sha256": have["sha256"],
                                       "candidate_sha256": want["sha256"]})
            same = False
        if path != ROOT_ENTRY and have["mode"] != want["mode"]:
            entries["mode_changed"].append({"path": path, "installed_mode": f"{have['mode']:04o}",
                                            "candidate_mode": f"{want['mode']:04o}"})
            same = False
        if same and (want["kind"] == "directory" or have["sha256"] is not None):
            entries["matching"] += 1
    equal = not problems and all(not value for key, value in entries.items() if key != "matching")
    return (0 if equal else 3), {**document, "install_route": "unknown",
                                 "verdict": "equal" if equal else "different",
                                 "equal": equal, "entries": entries}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    stream = commands.add_parser("read-stream", help="read one stream-json transcript")
    stream.add_argument("transcript")
    stream.add_argument("--installed-root", required=True,
                        help="the installed member's plugin folder, as Cursor sees it")
    stream.add_argument("--skill", required=True, help="the Skill the case expects")
    stream.add_argument("--client", required=True, metavar="EXECUTABLE",
                        help="the Cursor Agent CLI executable that wrote the transcript "
                             "(recorded and hashed, never run)")
    shadow = commands.add_parser("check-shadowing", help="list competing copies")
    shadow.add_argument("--skill", required=True)
    shadow.add_argument("--plugin", required=True)
    shadow.add_argument("--installed-root", required=True,
                        help="the installed member's plugin folder, as Cursor sees it")
    shadow.add_argument("--home", help="the profile's home folder (default: $HOME)")
    shadow.add_argument("--workspace", action="append", default=[])
    installed = commands.add_parser(
        "check-installed", help="compare an installed member with its member ZIP's record")
    installed.add_argument(
        "--installed", required=True, metavar="DIR",
        help="the member folder Cursor reads, installed from the Agent Plugins or Claude "
             "member ZIP or from the Claude marketplace; a folder that holds "
             ".cursor-plugin/, as one installed from the Cursor projection does, is not "
             "graded")
    installed.add_argument(
        "--candidate", required=True, metavar="DERIVATIVE.json",
        help="the record of that Agent Plugins or Claude member ZIP, as member_zip.py "
             "verify checked it")
    arguments = parser.parse_args(argv)
    operations = {"read-stream": read_stream,
                  "check-shadowing": lambda value: ShadowScan(value).run(),
                  "check-installed": check_installed}
    try:
        status, document = operations[arguments.command](arguments)
        text = json.dumps(document, indent=2, sort_keys=True, allow_nan=False)
    except (Refusal, OSError) as error:
        reason = str(error) if isinstance(error, Refusal) else f"{error.filename}: {error.strerror}"
        print(json.dumps({"status": "rejected", "reason": reason}))
        return 1
    except Exception as error:  # noqa: BLE001 - any other failure is a refusal, not a traceback
        print(json.dumps({"status": "rejected", "reason": type(error).__name__}))
        return 1
    print(text)
    return status


if __name__ == "__main__":
    sys.exit(main())
