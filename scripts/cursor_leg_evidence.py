#!/usr/bin/env python3
"""Read-only evidence for the Cursor leg of installed-member acceptance.

Each operation prints one JSON document for the person or agent grading a
Cursor Agent CLI run of an installed Provingkit member.

``read-stream TRANSCRIPT --candidate-root ROOT --skill NAME``
    Reads one ``cursor-agent -p --output-format stream-json`` transcript.
    Reports the start event's fields, the result, every ``SKILL.md`` the run
    read and which copy it came from, which files of the candidate Skill were
    delivered and whether their bytes match the candidate, the tools the run
    used, and its shell commands. Cursor's start event lists no Skills,
    plugins, or tools, so loads and tool use come only from tool-call events.

``check-shadowing --skill NAME --plugin NAME --candidate-root ROOT [--home DIR] [--workspace DIR ...]``
    Lists every copy of the Skill and every folder of the member under the
    path families Cursor recognizes, at user level and anywhere in each
    workspace, with its version and whether its bytes equal the candidate.
    Symbolic links are followed only after they are reported.

``check-installed --installed DIR --candidate DIR``
    Compares the member folder Cursor reads with a candidate member folder:
    per-file SHA-256 digests, permission modes, and missing, extra, and
    linked files.

Exit status: 0 when the observation was made (for ``check-installed``, when
the folders match); 3 when ``check-installed`` finds a difference; 1 when an
input is refused, with ``{"status": "rejected", "reason": ...}`` on stdout.

Nothing here starts Cursor or writes to the folders it reads. The event
shapes are those Cursor Agent CLI 2026.12.02-5c6ebdc writes, read statically
from its bundle; another version can change them.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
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
SKILL_FAMILIES = (".cursor/skills", ".cursor/skills-cursor", ".claude/skills",
                  ".codex/skills", ".grok/skills", ".agents/skills")
CLOUD_FAMILY = ".cursor/cloud-skills"
PLUGIN_FAMILIES = (".cursor/plugins", ".claude/plugins")
FAMILIES = (".cursor/skills", ".cursor/skills-cursor", CLOUD_FAMILY, ".cursor/plugins",
            ".claude/skills", ".claude/plugins", ".codex/skills", ".grok/skills",
            ".agents/skills")
SKIP_DIRECTORIES = {".git", "node_modules", "__pycache__"}
PLUGIN_DEPTH = 12
WORKSPACE_DEPTH = 8
DIFFERENCE_LIMIT = 50
STREAM_NOTES = (
    "Skill loads are reads of SKILL.md seen in tool-call events; a body delivered "
    "through an explicit /skill selection does not appear as a read.",
    "The tool inventory lists only tools the run called; Cursor's start event lists "
    "no tools, Skills, or plugins.",
    "Paths are compared as written in the transcript, after resolving relative paths "
    "against the start event's cwd; symbolic links are not resolved.",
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


def manifest_of(directory):
    for name in MANIFESTS:
        path = os.path.join(directory, name)
        if os.path.isfile(path) and not os.path.islink(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    value = json.load(handle)
            except (OSError, ValueError):
                return {"file": name, "error": "unreadable manifest"}
            if not isinstance(value, dict):
                return {"file": name, "error": "manifest is not an object"}
            return {"file": name, "name": value.get("name"), "version": value.get("version")}
    return None


def tree(top):
    """Regular files (digest and mode), links, and other entries, without following links."""
    files, links, other, errors = {}, {}, [], []

    def failed(error):
        errors.append(f"{error.filename}: {error.strerror}")

    for directory, subdirectories, names in os.walk(top, followlinks=False, onerror=failed):
        for name in list(subdirectories):
            path = os.path.join(directory, name)
            if os.path.islink(path):
                links[os.path.relpath(path, top)] = os.readlink(path)
                subdirectories.remove(name)
        subdirectories.sort()
        for name in sorted(names):
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, top)
            status = os.lstat(path)
            if stat.S_ISLNK(status.st_mode):
                links[relative] = os.readlink(path)
            elif stat.S_ISREG(status.st_mode):
                with open(path, "rb") as handle:
                    files[relative] = (digest(handle.read()), status.st_mode & 0o777)
            else:
                other.append(relative)
    return files, links, other, errors


def file_digest(path):
    if os.path.isfile(path):
        with open(path, "rb") as handle:
            return digest(handle.read())
    return None


# read-stream

def parse_events(path):
    try:
        raw = Path(path).read_bytes()
    except OSError as error:
        raise Refusal(f"cannot read transcript: {error.strerror}") from error
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Refusal("transcript is not UTF-8") from error
    events = []
    for number, line in enumerate(text.splitlines(), start=1):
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
    calls = {}
    for event in events:
        if event["type"] != "tool_call":
            continue
        call_id = event.get("call_id")
        tool_call = event.get("tool_call")
        if not isinstance(tool_call, dict):
            raise Refusal(f"tool call {call_id!r} carries no tool")
        kinds = [key for key in tool_call if key not in TOOL_CALL_METADATA]
        kind = kinds[0] if len(kinds) == 1 else "unknown"
        body = tool_call.get(kind) if kind != "unknown" else {}
        body = body if isinstance(body, dict) else {}
        call = calls.setdefault(call_id, {"kind": kind, "args": {}, "result": None})
        if isinstance(body.get("args"), dict):
            call["args"] = body["args"]
        if isinstance(body.get("result"), dict):
            call["result"] = body["result"]
    return calls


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
    candidate_root = next((root for root in roots if within(path, root)), None)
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
    candidate_sha256 = file_digest(path) if candidate_root else None
    content_sha256 = digest(content.encode("utf-8")) if content is not None else None
    matches = None
    if (status == "delivered" and content_sha256 and candidate_sha256
            and not partial and not numbered):
        matches = content_sha256 == candidate_sha256
    return {
        "call_id": call_id, "path": path,
        "provider": "candidate" if candidate_root else "other",
        "candidate_relative": os.path.relpath(path, candidate_root) if candidate_root else None,
        "status": status,
        "error": failure.get("errorMessage") if failure is not None else None,
        "content_sha256": content_sha256, "candidate_sha256": candidate_sha256,
        "content_matches_candidate": matches, "partial": partial,
        "line_numbered": numbered,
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
    given_root = os.path.normpath(os.path.abspath(arguments.candidate_root))
    roots = [given_root]
    if os.path.realpath(given_root) != given_root:
        roots.append(os.path.realpath(given_root))
    calls = merge_tool_calls(events)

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
                             "provider": "candidate" if any(within(path, root) for root in roots)
                             else "other"})
        if kind == "mcpToolCall":
            name = (f"{args.get('providerIdentifier')}:{args.get('toolName')}"
                    if args.get("providerIdentifier") and args.get("toolName")
                    else args.get("name"))
            if name and name not in mcp_tools:
                mcp_tools.append(name)
        if kind == "shellToolCall" and isinstance(args.get("command"), str):
            shell_commands.append(args["command"])

    skill_loads = []
    for observation in reads:
        name = skill_name(observation["path"])
        if name is not None:
            skill_loads.append({"skill": name, **observation})

    skill = arguments.skill
    skill_directories = [os.path.join(root, "skills", skill) for root in roots]
    skill_files = {os.path.join(directory, "SKILL.md") for directory in skill_directories}
    candidate_loads = [load for load in skill_loads
                       if load["path"] in skill_files and load["status"] == "delivered"]
    matches = [load["content_matches_candidate"] for load in candidate_loads]
    if not candidate_loads:
        body = False
    elif True in matches:
        body = True
    elif all(match is False for match in matches):
        body = False
    else:
        body = None
    other_copies = []
    for load in skill_loads:
        if (load["skill"] == skill and load["provider"] == "other"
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
                           "content_matches_candidate": observation["content_matches_candidate"]})
        if observation["status"] == "delivered":
            delivered.add(relative)
    if os.path.isdir(skill_directories[0]):
        on_disk = sorted(tree(skill_directories[0])[0])
        files_not_read = [relative for relative in on_disk if relative not in delivered]
    else:
        files_not_read = None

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
        "contract": "cursor-leg-stream-observation-v1",
        "transcript": str(arguments.transcript),
        "transcript_sha256": digest(raw),
        "event_count": len(events),
        "candidate_root": given_root,
        "skill": skill,
        "start": {**{field: start.get(field) for field in START_FIELDS},
                  "unreviewed_fields": sorted(set(start) - {"type", "subtype", *START_FIELDS})},
        "result": result_view,
        "complete": bool(result and result.get("subtype") == "success"
                         and result.get("is_error") is False),
        "candidate_skill": {
            "loaded_from_candidate": bool(candidate_loads),
            "delivered_candidate_body": body,
            "other_copies_loaded": other_copies,
            "files_read": files_read,
            "files_not_read": files_not_read,
        },
        "skill_loads": skill_loads,
        "path_evidence": evidence,
        "tool_inventory": {"source": "tool calls observed in the transcript",
                           "counts": dict(sorted(counts.items())), "mcp_tools": mcp_tools},
        "shell_commands": shell_commands,
        "unrecognized_events": unrecognized,
        "notes": list(STREAM_NOTES),
    }


# check-shadowing

def frontmatter_name(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            head = handle.read(8192)
    except OSError:
        return None
    lines = head.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            return None
        if line.startswith("name:"):
            return line[len("name:"):].strip().strip("'\"") or None
    return None


def compare_trees(observed, candidate):
    differences = []
    for relative in sorted(set(observed) | set(candidate)):
        if relative not in observed:
            differences.append({"path": relative, "kind": "missing"})
        elif relative not in candidate:
            differences.append({"path": relative, "kind": "extra"})
        elif observed[relative][0] != candidate[relative][0]:
            differences.append({"path": relative, "kind": "changed"})
    return differences


class ShadowScan:
    def __init__(self, arguments):
        self.skill = arguments.skill
        self.plugin = arguments.plugin
        self.home = os.path.normpath(os.path.abspath(arguments.home or os.path.expanduser("~")))
        self.workspaces = [os.path.normpath(os.path.abspath(item)) for item in arguments.workspace]
        self.candidate_root = os.path.normpath(os.path.abspath(arguments.candidate_root))
        self.candidate_skill = os.path.join(self.candidate_root, "skills", self.skill)
        if not os.path.isfile(os.path.join(self.candidate_skill, "SKILL.md")):
            raise Refusal("candidate root has no skills/<skill>/SKILL.md")
        files, links, _, _ = tree(self.candidate_skill)
        if links:
            raise Refusal("candidate Skill contains symbolic links")
        self.candidate_files = files
        self.candidate_skill_real = os.path.realpath(self.candidate_skill)
        self.candidate_root_real = os.path.realpath(self.candidate_root)
        self.roots, self.copies, self.plugin_folders = [], [], []
        self.symlinks, self.unreadable = [], []
        self.seen_folders = set()
        self.claude_install_paths = self.claude_install_records()

    def claude_install_records(self):
        path = os.path.join(self.home, ".claude/plugins/installed_plugins.json")
        try:
            with open(path, encoding="utf-8") as handle:
                value = json.load(handle)
        except (OSError, ValueError):
            return None
        paths = set()
        for entries in (value.get("plugins") or {}).values() if isinstance(value, dict) else ():
            for entry in entries if isinstance(entries, list) else ():
                if isinstance(entry, dict) and isinstance(entry.get("installPath"), str):
                    paths.add(os.path.normpath(entry["installPath"]))
        return paths

    def note_link(self, link, root_real, followed):
        target = os.readlink(link)
        resolved = os.path.realpath(link)
        record = {"link": link, "target": target, "resolved": resolved,
                  "outside_root": not within(resolved, root_real), "followed": followed}
        self.symlinks.append(record)
        return {"link": link, "target": target, "outside_root": record["outside_root"]}

    def add_root(self, scope, family, path):
        present = os.path.isdir(path)
        entry = {"scope": scope, "family": family, "path": path, "present": present,
                 "symlink_target": os.readlink(path) if os.path.islink(path) else None}
        self.roots.append(entry)
        if not present:
            return
        root_real = os.path.realpath(path)
        chain = []
        if os.path.islink(path):
            chain = [self.note_link(path, root_real, True)]
        if family in SKILL_FAMILIES:
            self.scan_skill_family(scope, family, path, root_real, chain)
        else:
            depth = PLUGIN_DEPTH if family in PLUGIN_FAMILIES else 3
            self.walk(scope, family, path, root_real, chain, 0, depth, {root_real})

    def entries(self, path):
        try:
            with os.scandir(path) as iterator:
                return sorted(iterator, key=lambda entry: entry.name)
        except OSError as error:
            self.unreadable.append({"path": path, "error": error.strerror})
            return []

    def scan_skill_family(self, scope, family, path, root_real, chain):
        for entry in self.entries(path):
            link_chain = chain
            if entry.is_symlink():
                resolved = os.path.realpath(entry.path)
                follow = os.path.isdir(entry.path) and not within(root_real, resolved)
                link_chain = chain + [self.note_link(entry.path, root_real, follow)]
                if not follow:
                    continue
            elif not entry.is_dir(follow_symlinks=False):
                continue
            skill_file = os.path.join(entry.path, "SKILL.md")
            if os.path.isfile(skill_file):
                self.consider(scope, family, entry.path, link_chain, root_path=path)

    def walk(self, scope, family, path, root_real, chain, depth, limit, visited):
        if family in PLUGIN_FAMILIES:
            self.consider_folder(scope, family, path, chain)
        for entry in self.entries(path):
            if entry.name in SKIP_DIRECTORIES:
                continue
            if entry.is_symlink():
                resolved = os.path.realpath(entry.path)
                is_directory = os.path.isdir(entry.path)
                followed = is_directory and resolved not in visited and depth < limit
                link = self.note_link(entry.path, root_real, followed)
                if followed:
                    self.walk(scope, family, entry.path, root_real, chain + [link],
                              depth + 1, limit, visited | {resolved})
                elif not is_directory:
                    self.consider_file(scope, family, entry, chain + [link], path)
            elif entry.is_dir(follow_symlinks=False):
                resolved = os.path.realpath(entry.path)
                if depth < limit and resolved not in visited:
                    self.walk(scope, family, entry.path, root_real, chain, depth + 1, limit,
                              visited | {resolved})
            elif entry.is_file(follow_symlinks=False):
                self.consider_file(scope, family, entry, chain, path)

    def consider_file(self, scope, family, entry, chain, parent):
        if entry.name == "SKILL.md":
            self.consider(scope, family, parent, chain)
        elif family == CLOUD_FAMILY and entry.name == f"{self.skill}.md":
            self.consider(scope, family, entry.path, chain, cloud=True)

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
        if path in self.seen_folders:
            return
        self.seen_folders.add(path)
        self.plugin_folders.append({
            "path": path, "family": family, "scope": scope, "manifest": manifest,
            "has_skill": os.path.isfile(os.path.join(path, "skills", self.skill, "SKILL.md")),
            "is_candidate": os.path.realpath(path) == self.candidate_root_real,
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

    def consider(self, scope, family, skill_dir, chain, root_path=None, cloud=False):
        skill_file = skill_dir if cloud else os.path.join(skill_dir, "SKILL.md")
        declared = frontmatter_name(skill_file)
        if not cloud and os.path.basename(skill_dir) != self.skill and declared != self.skill:
            return
        root_path = root_path or next(
            (root["path"] for root in self.roots
             if root["family"] == family and root["scope"] == scope
             and within(skill_dir, root["path"])), None)
        if cloud:
            kind, plugin_root = "cloud-skill", None
        elif family in SKILL_FAMILIES:
            kind, plugin_root = "standalone-skill", None
        else:
            plugin_root = self.plugin_root(skill_dir, root_path) if root_path else None
            kind = "plugin-skill" if plugin_root else "unmanaged-skill"
        skill_md_equal = file_digest(skill_file) == self.candidate_files["SKILL.md"][0]
        if cloud:
            tree_equal, differences = None, []
        else:
            files, links, other, _ = tree(skill_dir)
            differences = compare_trees(files, self.candidate_files)
            differences += [{"path": relative, "kind": "symlink"} for relative in sorted(links)]
            differences += [{"path": relative, "kind": "special"} for relative in other]
            tree_equal = not differences
        listed = None
        if family == ".claude/plugins" and self.claude_install_paths is not None:
            listed = bool(plugin_root) and (
                os.path.normpath(plugin_root) in self.claude_install_paths
                or os.path.realpath(plugin_root) in self.claude_install_paths)
        self.copies.append({
            "skill_dir": skill_dir, "family": family, "scope": scope, "kind": kind,
            "frontmatter_name": declared, "plugin_root": plugin_root,
            "manifest": manifest_of(plugin_root) if plugin_root else None,
            "is_candidate": os.path.realpath(skill_dir) == self.candidate_skill_real,
            "skill_md_equal": skill_md_equal, "skill_tree_equal": tree_equal,
            "differences": differences[:DIFFERENCE_LIMIT],
            "differences_truncated": len(differences) > DIFFERENCE_LIMIT,
            "via_symlinks": chain,
            "listed_in_claude_installed_plugins": listed,
        })

    def workspace_roots(self, workspace):
        found = []

        def search(directory, depth):
            for family in FAMILIES:
                candidate = os.path.join(directory, family)
                if os.path.isdir(candidate):
                    found.append((family, candidate))
            if depth >= WORKSPACE_DEPTH:
                return
            for entry in self.entries(directory):
                if (entry.name in SKIP_DIRECTORIES or entry.is_symlink()
                        or not entry.is_dir(follow_symlinks=False)
                        or entry.name in {".cursor", ".claude", ".codex", ".grok", ".agents"}):
                    continue
                search(entry.path, depth + 1)

        if os.path.isdir(workspace):
            search(workspace, 0)
        return found

    def local_plugins(self):
        local = os.path.join(self.home, ".cursor/plugins/local")
        local_real = os.path.realpath(local)
        records = []
        for entry in self.entries(local) if os.path.isdir(local) else []:
            linked = entry.is_symlink()
            directory = os.path.isdir(entry.path)
            records.append({
                "name": entry.name, "path": entry.path,
                "symlink_target": os.readlink(entry.path) if linked else None,
                "target_outside_local": (not within(os.path.realpath(entry.path), local_real)
                                         if linked else False),
                "is_directory": directory,
                "manifest": manifest_of(entry.path) if directory else None,
            })
        return records

    def claude_plugin_records(self):
        path = os.path.join(self.home, ".claude/plugins/installed_plugins.json")
        settings_path = os.path.join(self.home, ".claude/settings.json")
        try:
            with open(path, encoding="utf-8") as handle:
                installed = json.load(handle)
        except (OSError, ValueError):
            return None
        try:
            with open(settings_path, encoding="utf-8") as handle:
                enabled = json.load(handle).get("enabledPlugins") or {}
        except (OSError, ValueError, AttributeError):
            enabled = {}
        records = []
        plugins = installed.get("plugins") if isinstance(installed, dict) else None
        for key, entries in sorted((plugins or {}).items()):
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
            with open(path, encoding="utf-8") as handle:
                value = json.load(handle)
        except (OSError, ValueError):
            return None
        return value.get("enabled_plugins") if isinstance(value, dict) else None

    def run(self):
        for family in FAMILIES:
            self.add_root("user", family, os.path.join(self.home, family))
        for workspace in self.workspaces:
            for family, path in self.workspace_roots(workspace):
                self.add_root("workspace", family, path)
        return 0, {
            "contract": "cursor-leg-shadowing-v1",
            "skill": self.skill, "plugin": self.plugin,
            "home": self.home, "workspaces": self.workspaces,
            "candidate": {"root": self.candidate_root, "skill_dir": self.candidate_skill,
                          "skill_md_sha256": self.candidate_files["SKILL.md"][0],
                          "files": len(self.candidate_files)},
            "roots": self.roots,
            "copies": self.copies,
            "plugin_folders": self.plugin_folders,
            "local_plugins": self.local_plugins(),
            "claude_installed_plugins": self.claude_plugin_records(),
            "cursor_settings_enabled_plugins": self.cursor_settings(),
            "symlinks": self.symlinks,
            "unreadable": self.unreadable,
        }


# check-installed

def check_installed(arguments):
    candidate = os.path.normpath(os.path.abspath(arguments.candidate))
    installed = os.path.normpath(os.path.abspath(arguments.installed))
    if not os.path.isdir(candidate):
        raise Refusal("candidate is not a folder")
    candidate_files, candidate_links, candidate_other, candidate_errors = tree(candidate)
    if candidate_errors:
        raise Refusal(f"candidate is not fully readable: {candidate_errors[0]}")
    linked = os.path.islink(installed)
    present = os.path.isdir(installed)
    problems = []
    if linked:
        problems.append("installed folder is a symbolic link")
    if present:
        files, links, other, errors = tree(installed)
        problems += [f"unreadable: {error}" for error in errors]
    else:
        files, links, other = {}, {}, []
        problems.append("installed folder is absent")
    changed, missing, extra, modes = [], [], [], []
    matching = 0
    for relative in sorted(set(files) | set(candidate_files)):
        if relative not in files:
            missing.append({"path": relative, "candidate_sha256": candidate_files[relative][0]})
        elif relative not in candidate_files:
            extra.append({"path": relative, "installed_sha256": files[relative][0]})
        else:
            if files[relative][0] == candidate_files[relative][0]:
                matching += 1
            else:
                changed.append({"path": relative, "installed_sha256": files[relative][0],
                                "candidate_sha256": candidate_files[relative][0]})
            if files[relative][1] != candidate_files[relative][1]:
                modes.append({"path": relative,
                              "installed_mode": f"{files[relative][1]:04o}",
                              "candidate_mode": f"{candidate_files[relative][1]:04o}"})
    symlinks = ([{"side": "installed", "path": path, "target": target}
                 for path, target in sorted(links.items())]
                + [{"side": "candidate", "path": path, "target": target}
                   for path, target in sorted(candidate_links.items())])
    special = ([{"side": "installed", "path": path} for path in other]
               + [{"side": "candidate", "path": path} for path in candidate_other])
    equal = not (problems or changed or missing or extra or modes or symlinks or special)
    return (0 if equal else 3), {
        "contract": "cursor-leg-installed-member-v1",
        "installed": {"path": installed, "present": present,
                      "symlink_target": os.readlink(installed) if linked else None},
        "candidate": {"path": candidate},
        "equal": equal,
        "problems": problems,
        "files": {"matching": matching, "changed": changed, "missing": missing,
                  "extra": extra, "mode_changed": modes, "symlinks": symlinks,
                  "special": special},
        "manifests": {"installed": manifest_of(installed) if present else None,
                      "candidate": manifest_of(candidate)},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    stream = commands.add_parser("read-stream", help="read one stream-json transcript")
    stream.add_argument("transcript")
    stream.add_argument("--candidate-root", required=True,
                        help="the installed candidate's plugin folder, as Cursor sees it")
    stream.add_argument("--skill", required=True, help="the Skill the case expects")
    shadow = commands.add_parser("check-shadowing", help="list competing copies")
    shadow.add_argument("--skill", required=True)
    shadow.add_argument("--plugin", required=True)
    shadow.add_argument("--candidate-root", required=True)
    shadow.add_argument("--home", help="the profile's home folder (default: $HOME)")
    shadow.add_argument("--workspace", action="append", default=[])
    installed = commands.add_parser("check-installed", help="compare installed member bytes")
    installed.add_argument("--installed", required=True)
    installed.add_argument("--candidate", required=True)
    arguments = parser.parse_args(argv)
    operations = {"read-stream": read_stream,
                  "check-shadowing": lambda value: ShadowScan(value).run(),
                  "check-installed": check_installed}
    try:
        status, document = operations[arguments.command](arguments)
    except (Refusal, OSError) as error:
        reason = str(error) if isinstance(error, Refusal) else f"{error.filename}: {error.strerror}"
        print(json.dumps({"status": "rejected", "reason": reason}))
        return 1
    print(json.dumps(document, indent=2, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
