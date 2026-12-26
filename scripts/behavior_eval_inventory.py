#!/usr/bin/env python3
"""Discover immutable behavior inputs and compare their consumers across commits."""

from __future__ import annotations

from collections import Counter
import hashlib
import ast
import argparse
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from urllib.parse import unquote, urlsplit

if __package__:
    from . import behavior_eval_receipts as core
    from . import behavior_eval_corpora as corpora
else:
    import behavior_eval_receipts as core
    import behavior_eval_corpora as corpora

DEFINITION = "release/provingkit/definition-v1.json"
# Every path at which some commit keeps the Kit definition, newest first.
DEFINITION_PATHS = (DEFINITION,)
RENAMES = "release/plugin-renames-v1.json"
INPUT_MAP = "release/behavior-eval-input-map.json"
EXPECTATION_MAP = "release/behavior-eval-expectation-map.json"
INPUT_MAPPING_FIELDS = ("source", "pointer", "owners", "role", "behavior_inputs", "dependencies")
EXPECTATION_MAPPING_FIELDS = ("source", "pointer", "original", "id", "severity")


def _mapping_applicability(entry):
    """Project behavioral consumption separately from the full reviewed binding."""
    role = entry.get("role")
    if role == "current-corpus":
        source = entry.get("source")
        return {"source": {"path": source.get("path")} if isinstance(source, dict) else source,
                "pointer": entry.get("pointer"), "owners": entry.get("owners"),
                "role": role, "behavior_inputs": entry.get("behavior_inputs")}
    if role in ("current-support", "reference-only", "retained-evidence"):
        if entry.get("behavior_inputs") == []:
            return None
        return {"owners": entry.get("owners"), "behavior_inputs": entry.get("behavior_inputs")}
    # Preserve malformed accepted declarations so selecting their owners still
    # exposes the full mapping-validation diagnosis instead of dropping them.
    return entry


def _reviewed(entry, fields):
    """Tell whether an accepted map entry carries a review of exactly what it now says."""
    review = entry.get("review")
    return (isinstance(review, dict) and review.get("decision") == "accepted"
            and isinstance(review.get("reference"), str) and bool(review["reference"].strip())
            and review.get("mapping_sha256") == core.document_digest({field: entry.get(field) for field in fields}))


class InventoryError(ValueError):
    """The source cannot establish the requested inventory or comparison."""


class Source:
    """Read committed regular blobs without executing repository code."""

    def __init__(self, repository, revision):
        self.repository = repository
        self.revision = core.revision(repository, revision)
        self.files = {}
        self._bytes = {}
        for row in core.git(repository, "ls-tree", "-rz", self.revision).split(b"\0"):
            if row:
                metadata, path = row.split(b"\t", 1)
                mode, kind, oid = metadata.decode().split()
                self.files[path.decode()] = {"mode": mode, "kind": kind, "oid": oid}

    def read(self, path):
        core.relative_path(path)
        metadata = self.files.get(path)
        if not metadata or metadata["kind"] != "blob" or metadata["mode"] not in ("100644", "100755"):
            raise InventoryError(f"committed regular input is unavailable: {path}")
        if path not in self._bytes:
            self._bytes[path] = core.source_bytes(self.repository, self.revision, path)
        return self._bytes[path]

    def json(self, path):
        return core.read_json(self.read(path))

    def identity(self, path):
        return {**self.files[path], "sha256": hashlib.sha256(self.read(path)).hexdigest()}


def _definition_path(source):
    present = [path for path in DEFINITION_PATHS if path in source.files]
    if len(present) > 1:
        raise InventoryError("the commit holds more than one Kit definition: " + ", ".join(present))
    return present[0] if present else DEFINITION_PATHS[0]


def _slate(source):
    members = source.json(_definition_path(source)).get("membership", {}).get("members")
    if not isinstance(members, list) or not members:
        raise InventoryError("the committed Kit Slate is absent")
    return members


def _validator_path(plugin):
    return f"scripts/validate_{plugin.replace('-', '_')}.py"


def _roster(source):
    skills, diagnostics = {}, []
    seen = set()
    for member in _slate(source):
        plugin = member["id"]
        core.relative_path(plugin)
        if "/" in plugin or plugin in seen:
            raise InventoryError("duplicate or invalid Slate member")
        seen.add(plugin)
        topology_path = f"plugins/{plugin}/topology.json"
        topology = source.json(topology_path)
        nodes = topology.get("skills")
        if isinstance(nodes, list):
            names = [node["name"] for node in nodes]
            if len(names) != len(set(names)):
                raise InventoryError("duplicate topology skill")
            nodes = {node["name"]: node for node in nodes}
        if not isinstance(nodes, dict):
            raise InventoryError("unsupported topology roster")
        prefix = f"plugins/{plugin}/skills/"
        entrypoints = {
            path[len(prefix):-len("/SKILL.md")]
            for path in source.files
            if path.startswith(prefix) and path.endswith("/SKILL.md")
            and "/" not in path[len(prefix):-len("/SKILL.md")]
        }
        if set(nodes) != entrypoints:
            diagnostics.append({"kind": "roster-mismatch", "plugin": plugin,
                                "topology_only": sorted(set(nodes) - entrypoints),
                                "entrypoint_only": sorted(entrypoints - set(nodes))})
        for name in sorted(set(nodes) | entrypoints):
            if "/" in name or not name:
                raise InventoryError("invalid topology skill name")
            core.relative_path(name)
            skills[f"{plugin}/{name}"] = {
                "plugin": plugin, "skill": name,
                "entrypoint": prefix + name + "/SKILL.md",
                "content_lock": member["content_identity"]["path"],
                "topology_path": topology_path, "topology_node": nodes.get(name),
            }
    return skills, diagnostics


def _input_mappings(source, skills):
    if INPUT_MAP not in source.files:
        return [], [], []
    document = source.json(INPUT_MAP)
    if not isinstance(document, dict) or document.get("schema_version") != 1 or not isinstance(document.get("entries"), list):
        raise InventoryError("unsupported input mapping document")
    accepted, projected, diagnostics, seen = [], [], [], set()
    for entry in document["entries"]:
        if not isinstance(entry, dict):
            raise InventoryError("input mapping must be an object")
        if entry.get("status") != "accepted":
            continue
        # Applicability compares declarations independently from review metadata.
        # Invalid reviews still block use when the consumer is selected.
        projected.append({key: entry.get(key) for key in INPUT_MAPPING_FIELDS})
        try:
            semantic = {key: entry[key] for key in INPUT_MAPPING_FIELDS}
            path = semantic["source"]["path"]
            pointer = semantic["pointer"]
            coordinate = (path, pointer)
            if coordinate in seen:
                raise InventoryError("duplicate accepted input mapping")
            seen.add(coordinate)
            if semantic["source"]["sha256"] != source.identity(path)["sha256"]:
                raise InventoryError("stale input mapping")
            target = source.json(path)
            if pointer:
                if not pointer.startswith("/"):
                    raise InventoryError("input mapping pointer is invalid")
                for component in pointer[1:].split("/"):
                    component = component.replace("~1", "/").replace("~0", "~")
                    target = target[int(component)] if isinstance(target, list) else target[component]
            owners = semantic["owners"]
            if not isinstance(owners, list) or not owners or len(owners) != len(set(owners)) or not set(owners) <= set(skills):
                raise InventoryError("input mapping owners are outside the roster")
            if semantic["role"] not in ("current-corpus", "current-support", "reference-only", "retained-evidence"):
                raise InventoryError("unsupported input mapping role")
            for field in ("behavior_inputs", "dependencies"):
                if not isinstance(semantic[field], list):
                    raise InventoryError("input mapping paths must be arrays")
                for value in semantic[field]:
                    core.relative_path(value)
            if not _reviewed(entry, INPUT_MAPPING_FIELDS):
                raise InventoryError("input mapping has no matching reviewed decision")
            accepted.append(semantic)
        except (InventoryError, core.ReceiptError, KeyError, TypeError, ValueError, IndexError) as error:
            diagnostics.append({"code": "invalid-input-mapping", "message": str(error), "entry": entry})
    return accepted, projected, diagnostics


def _runtime_path(path):
    """Current control-plane runner's declared runtime-file selection rule."""
    parts = PurePosixPath(path).parts
    if any(part.lower() in {"__pycache__", "answer", "answers", "eval", "evals", "fixture", "fixtures", "test", "tests"} for part in parts[:-1]):
        return False
    tokens = set(re.split(r"[^a-z0-9]+", parts[-1].lower()))
    return not (tokens & {"answer", "answers"}
        or "rubric" in tokens and tokens & {"eval", "evaluation", "expected", "grader", "grading"}
        or "expected" in tokens and tokens & {"output", "response"})


def _ordinary_scope(item):
    return item.get("scope") != "production-release" or item.get("ordinary_required") is True


def _ordinary_record(record):
    return record["role"] in ("application", "trigger") and _ordinary_scope(record)


def _mapping_selects(row, record):
    return record["source"]["path"] == row["source"]["path"] and (
        not row["pointer"] or record["pointer"] == row["pointer"])


def _assign_records(records, mappings):
    for row in mappings:
        if (not isinstance(row.get("source"), dict) or not isinstance(row["source"].get("path"), str)
                or not isinstance(row.get("pointer"), str) or not isinstance(row.get("owners"), list)
                or any(not isinstance(owner, str) for owner in row["owners"])
                or row.get("role") not in ("current-corpus", "current-support", "reference-only", "retained-evidence")):
            continue
        for record in records:
            if _mapping_selects(row, record):
                record["owners"] = row["owners"]
                if row["role"] == "current-corpus":
                    record["ordinary_required"] = True
                else:
                    record["role"] = row["role"]


def _resource_inputs(source, skill, *, runtime_only=False):
    prefix = f"plugins/{skill['plugin']}/skills/{skill['skill']}/"
    pending = [path for path in source.files if path.startswith(prefix) and path.endswith(".md")
               and (not runtime_only or _runtime_path(path))]
    visited, resources = set(), set()
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        try:
            content = source.read(path).decode("utf-8")
        except (InventoryError, UnicodeError):
            continue
        for target in re.findall(r"\[[^\]]*\]\(([^\s)]+)(?:\s+[^)]*)?\)", content):
            target = target.strip("<>")
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(parsed.path)))
            if resolved not in source.files and re.fullmatch(r"[A-Z][A-Z0-9_]*", parsed.path):
                continue
            resources.add(resolved)
            if resolved in source.files and resolved.endswith(".md") and resolved not in visited:
                pending.append(resolved)
    return resources


def _catalog(source, skills):
    members = {skill["plugin"] for skill in skills.values()}
    documents, records, diagnostics = {}, [], []
    for path in sorted(source.files):
        parts = path.split("/")
        if not path.endswith(".json") or "fixtures" in parts:
            continue
        plugin, skill = None, None
        if path.startswith("evals/"):
            plugin = parts[1] if len(parts) > 2 and parts[1] in members else None
            if len(parts) > 4 and parts[2] == "skills":
                skill = parts[3]
        elif len(parts) > 3 and parts[0] == "plugins" and parts[1] in members and "evals" in parts:
            plugin = parts[1]
            if parts[2] == "skills" and len(parts) > 5:
                skill = parts[3]
        else:
            continue
        try:
            content = source.read(path)
            observed = corpora.inspect_document(path, content, plugin=plugin, skill=skill)
        except InventoryError as error:
            observed = {"source": {"path": path, "sha256": None}, "format": "unsupported", "role": "unsupported", "records": [],
                "references": [], "diagnostics": [{"code": "corpus-unavailable", "source": {"path": path}, "message": str(error)}]}
            corpora.apply_source_scope(path, observed)
        except (ValueError, KeyError, TypeError) as error:
            observed = {"source": {"path": path, "sha256": hashlib.sha256(content).hexdigest()},
                        "format": "unsupported", "role": "unsupported", "records": [],
                        "references": [], "diagnostics": [{"code": "malformed-corpus", "message": str(error)}]}
            corpora.apply_source_scope(path, observed)
        observed["context"] = {"plugin": plugin, "skill": skill}
        documents[path] = observed
        diagnostics.extend(observed["diagnostics"])
        for record in observed["records"]:
            owners = [owner.replace(":", "/", 1) for owner in record["owners"]]
            if record["role"] == "trigger" and not owners and plugin and skill:
                owners = [f"{plugin}/{skill}"]
            record["owners"] = owners
            record["context"] = observed["context"]
            records.append(record)
    return documents, records, diagnostics


def _validator_constants(source, plugin):
    """Read a validator's top-level assignments; one that is not a literal reads as None."""
    path, constants = _validator_path(plugin), {}
    if path not in source.files:
        return constants
    try:
        body = ast.parse(source.read(path)).body
    except SyntaxError as error:
        raise InventoryError(f"validator cannot be parsed: {path}") from error
    for node in body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if len(targets) == 1 and isinstance(targets[0], ast.Name) and node.value is not None:
            try:
                constants[targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, TypeError):
                constants.setdefault(targets[0].id, None)
    return constants


def _shared_source_rules(constants, name):
    """Yield the constants of each sharing rule with the links it gives this skill.

    A rule applies wherever its constants are declared, whatever the plugin is called.
    """
    def table(constant):
        value = constants.get(constant)
        return value if isinstance(value, dict) else {}

    target = table("MARKDOWN_AUTHORING_PROJECTIONS").get(name)
    shared = constants.get("MARKDOWN_AUTHORING_SOURCE")
    yield ("MARKDOWN_AUTHORING_PROJECTIONS", "MARKDOWN_AUTHORING_SOURCE"), {target: shared} if target and shared else {}
    yield ("SKILL_REFERENCES",), {"references/" + filename: "references/" + filename
                                  for filename in table("SKILL_REFERENCES").get(name, [])}
    for constant in ("SHARED_INPUT_BOUNDARY_PATH", "SHARED_INVOCATION_BOUNDARY_PATH"):
        shared = constants.get(constant)
        yield (constant,), {shared: shared} if shared else {}
    shared = constants.get("SHARED_OUTPUT_CONTRACT_PATH")
    listed = name in (constants.get("REVIEW_OUTPUT_SKILLS") or [])
    yield ("REVIEW_OUTPUT_SKILLS", "SHARED_OUTPUT_CONTRACT_PATH"), {shared: shared} if shared and listed else {}


def _projection_sources(source, skills):
    """Map each skill's copies to their shared sources; report each rule that links no skill."""
    links, diagnostics = {}, []
    for plugin in sorted({skill["plugin"] for skill in skills.values()}):
        constants = _validator_constants(source, plugin)
        declared, linked = set(), set()
        for key, skill in skills.items():
            if skill["plugin"] != plugin:
                continue
            links[key] = {}
            for rule, pairs in _shared_source_rules(constants, skill["skill"]):
                if set(rule) & set(constants):
                    declared.add(rule)
                if pairs:
                    linked.add(rule)
                links[key].update({f"plugins/{plugin}/skills/{skill['skill']}/{local}": f"plugins/{plugin}/{shared}"
                                   for local, shared in pairs.items()})
        for rule in sorted(declared - linked):
            diagnostics.append({"code": "shared-source-unlinked", "path": _validator_path(plugin),
                "plugin": plugin, "constants": list(rule),
                "message": "The validator declares shared files, but no skill of this plugin is linked to them."})
    return links, diagnostics


def _declared_resources(skill):
    node = skill["topology_node"] or {}
    paths = []
    for field in ("entrypoint", "interface"):
        if field in node:
            paths.append(node[field])
    for field in ("references", "scripts", "modules"):
        if not isinstance(node.get(field, []), list):
            raise InventoryError("topology resource declaration must be an array")
        paths.extend(node.get(field, []))
    for path in paths:
        core.relative_path(path)
    return {f"plugins/{skill['plugin']}/{path}" for path in paths}


def _link_references(source, documents, records, skills, mappings):
    """Resolve declared selectors without assigning neighboring unowned cases."""
    diagnostics, consumed, matrix_consumption, whole_inputs = [], {}, {}, {}
    for row in mappings:
        if row["role"] == "current-corpus" and not any(
                record["role"] in ("application", "trigger") and _mapping_selects(row, record)
                for record in records):
            diagnostics.append({"code": "corpus-coordinate-unresolved", "source": row["source"],
                "pointer": row["pointer"], "owners": row["owners"],
                "message": "The current-corpus mapping does not select an original application or trigger coordinate."})
    for record in records:
        scenario = record.get("scenario")
        if scenario is None:
            continue
        ordinary_owners = record["owners"] if _ordinary_scope(record) else []
        selected = [item for item in records if item["role"] == "application"
            and item["source"]["path"] == scenario["source"]
            and (item["name"] if scenario["kind"] == "skill-evals" else
                 item["key"] if scenario["kind"] == "tricritical-corpus" else item["id"]) == scenario["selector"]]
        if len(selected) != 1:
            diagnostics.append({"code": "scenario-selector-unresolved", "source": record["source"],
                "pointer": record["pointer"], "owners": record["owners"],
                "ordinary_owners": ordinary_owners,
                "scope": "ordinary" if _ordinary_scope(record) else "production-release",
                "message": "The declared scenario selector does not resolve exactly one current case."})
            continue
        selected[0]["owners"] = sorted(set(selected[0]["owners"] + ordinary_owners))
        for owner in ordinary_owners:
            consumed.setdefault(owner, set()).add(record["source"]["path"])
    for document in documents.values():
        document_owners = sorted({owner for record in document["records"] for owner in record["owners"]})
        production_scope = not _ordinary_scope(document)
        adoptions = [row for row in mappings if row["role"] == "current-corpus"
            and row["source"]["path"] == document["source"]["path"]]
        adopted = {owner for row in adoptions for owner in row["owners"]}
        if production_scope and adopted and document["format"] == "unsupported":
            diagnostics.append({"code": "unsupported-adopted-corpus", "source": document["source"],
                "owners": sorted(adopted), "message": "An explicitly required corpus has an unsupported source format."})
        for reference in document["references"]:
            declared_owners = [owner.replace(":", "/", 1) for owner in reference.get("owners", [])]
            owners = declared_owners or document_owners
            ordinary_owners = sorted({owner for row in adoptions
                if not declared_owners or any(_mapping_selects(row, record)
                    and set(record["owners"]) & set(declared_owners) for record in document["records"])
                for owner in row["owners"]}) if production_scope else owners
            path = reference["path"]
            if path not in source.files:
                problem = "reference-missing"
            elif source.files[path]["kind"] != "blob" or source.files[path]["mode"] not in ("100644", "100755"):
                problem = "reference-unavailable"
            elif reference.get("sha256") and source.identity(path)["sha256"] != reference["sha256"]:
                problem = "reference-digest-mismatch"
            else:
                problem = None
            if problem:
                diagnostics.append({"code": problem, "source": document["source"],
                    "pointer": reference["pointer"], "owners": owners,
                    "ordinary_owners": ordinary_owners,
                    "scope": "production-release" if production_scope and not ordinary_owners else "ordinary",
                    "message": "The declared referenced bytes are absent or differ from the bound digest."})
            for owner in ordinary_owners:
                consumed.setdefault(owner, set()).add(path)
                whole_inputs.setdefault(owner, set()).add(path)
        raw = document.get("raw")
        if document["format"] == "scenario-matrix":
            runtime_dependencies = {}
            for owner, paths in raw.get("runtime_dependencies", {}).items():
                runtime_dependencies.setdefault(owner.replace(":", "/", 1), set()).update(paths)
            runtime_dependencies = {owner: sorted(paths) for owner, paths in runtime_dependencies.items()}
            if not production_scope:
                # Compare consumed declarations without narrowing the full
                # matrix byte binding already recorded in consumed inputs.
                matrix_path = document["source"]["path"]
                for owner in set(document_owners) | set(runtime_dependencies):
                    consumed.setdefault(owner, set()).add(matrix_path)
                    matrix_consumption.setdefault(owner, {})[matrix_path] = {
                        "declarations": [record["raw"] for record in document["records"] if owner in record["owners"]],
                        "runtime_dependencies": runtime_dependencies.get(owner, []),
                        "companions": {},
                    }
            for owner, paths in runtime_dependencies.items():
                runtime_files = {path: [name for name in source.files if name == path or name.startswith(path + "/")]
                                 for path in paths}
                if owner not in skills:
                    diagnostics.append({"code": "unknown-owner", "source": document["source"],
                        "owners": [owner], "ordinary_owners": [] if production_scope else [owner],
                        "inputs": sorted({name for files in runtime_files.values() for name in files}),
                        "scope": "production-release" if production_scope else "ordinary",
                        "message": "Declared runtime consumer is outside the committed roster."})
                for path, files in runtime_files.items():
                    if not production_scope:
                        consumed.setdefault(owner, set()).update(files)
                        whole_inputs.setdefault(owner, set()).update(files)
                    if not files:
                        diagnostics.append({"code": "runtime-input-missing", "source": document["source"],
                            "ordinary_owners": [] if production_scope else [owner],
                            "scope": "production-release" if production_scope else "ordinary",
                            "owners": [owner], "message": "Declared runtime input is unavailable: " + path})
            declarations = {}
            for record in document["records"]:
                for owner in record["owners"]:
                    declarations.setdefault(owner, []).append(record["raw"])
            for owner, owner_declarations in declarations.items():
                pending = [companion for declaration in owner_declarations for companion in declaration.get("companions", [])]
                visited = {owner}
                while pending:
                    companion = pending.pop().replace(":", "/", 1)
                    if companion in visited:
                        continue
                    visited.add(companion)
                    if not production_scope:
                        companion_rows = declarations.get(companion)
                        matrix_consumption[owner][matrix_path]["companions"][companion] = None if companion_rows is None else {
                            "declarations": [{"entrypoint": row.get("entrypoint"), "companions": row.get("companions", [])}
                                             for row in companion_rows],
                            "runtime_dependencies": runtime_dependencies.get(companion, []),
                        }
                    if companion not in declarations or companion not in skills:
                        diagnostics.append({"code": "companion-unresolved", "source": document["source"],
                            "ordinary_owners": [] if production_scope else [owner],
                            "scope": "production-release" if production_scope else "ordinary",
                            "owners": [owner], "message": "Declared companion is absent from this matrix or roster: " + companion})
                        continue
                    companion_skill = skills[companion]
                    prefix = str(PurePosixPath(companion_skill["entrypoint"]).parent) + "/"
                    paths = {path for path in source.files if path.startswith(prefix) and _runtime_path(path)}
                    paths.add(companion_skill["entrypoint"])
                    paths.update(_resource_inputs(source, companion_skill, runtime_only=True))
                    for declared in runtime_dependencies.get(companion, []):
                        files = {path for path in source.files if (path == declared or path.startswith(declared + "/")) and _runtime_path(path)}
                        paths.update(files or {declared})
                    if not production_scope:
                        consumed.setdefault(owner, set()).update(paths)
                        whole_inputs.setdefault(owner, set()).update(paths)
                    pending.extend(nested for row in declarations[companion] for nested in row.get("companions", []))
    for owner, paths in whole_inputs.items():
        for path in paths:
            # A reference or runtime input can also consume the complete file.
            matrix_consumption.get(owner, {}).pop(path, None)
    return diagnostics, consumed, matrix_consumption


def discover(repository, revision):
    """Return the Slate's roster and explicit completeness observations at a commit."""
    source = Source(repository, revision)
    skills, diagnostics = _roster(source)
    roster_complete = not diagnostics
    mappings, projections, mapping_diagnostics = _input_mappings(source, skills)
    diagnostics.extend(mapping_diagnostics)
    documents, records, corpus_diagnostics = _catalog(source, skills)
    diagnostics.extend(corpus_diagnostics)
    reference_diagnostics, consumed, matrix_consumption = _link_references(source, documents, records, skills, mappings)
    diagnostics.extend(reference_diagnostics)
    # Applicability uses accepted declarations independent of review metadata;
    # normalization below uses only mappings whose full binding was validated.
    applicability_records = [record.copy() for record in records]
    _assign_records(applicability_records, projections)
    _assign_records(records, mappings)
    unresolved = [record for record in records if _ordinary_record(record)
                  and (not record["owners"] or not set(record["owners"]) <= set(skills))]
    for record in records:
        unknown = sorted(set(record["owners"]) - set(skills))
        if unknown:
            diagnostics.append({"code": "unknown-owner", "source": record["source"],
                "pointer": record["pointer"], "owners": unknown,
                "scope": "ordinary" if record.get("ordinary_required") else record.get("scope", "ordinary"),
                "message": "Declared consumers are outside the committed roster."})
    expectation_map = source.json(EXPECTATION_MAP) if EXPECTATION_MAP in source.files else {"schema_version": 1, "entries": []}
    entries = expectation_map.get("entries", []) if isinstance(expectation_map, dict) else []
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        entries = []
    projections_by_skill, projection_diagnostics = _projection_sources(source, skills)
    for key, skill in skills.items():
        skill["mapping_projection"] = sorted(
            [projected for row in projections
             if isinstance(row.get("owners"), list) and key in row["owners"]
             if (projected := _mapping_applicability(row)) is not None],
            key=core.canonical_bytes)
        skill["case_selection_projection"] = sorted([
            {"source": record["source"]["path"], "pointer": record["pointer"], "role": record["role"]}
            for record in applicability_records
            if key in record["owners"] and _ordinary_record(record)
        ], key=core.canonical_bytes)
        skill["diagnostics"] = [row for row in mapping_diagnostics
            if key in row["entry"].get("owners", [])]
        skill["diagnostics"].extend(row for row in reference_diagnostics if key in row.get("ordinary_owners", row["owners"]))
        for document in documents.values():
            context = document["context"]
            relevant = context["plugin"] == skill["plugin"] and context["skill"] in (None, skill["skill"])
            if relevant and document["role"] == "unsupported":
                skill["diagnostics"].extend(document["diagnostics"])
        for record in unresolved:
            if record["context"]["plugin"] in (None, skill["plugin"]):
                skill["diagnostics"].append({"code": "unresolved-owner", "source": record["source"],
                    "pointer": record["pointer"], "message": "A current record has no declared or reviewed owner."})
        selected = [record for record in records if key in record["owners"]]
        skill["records"] = selected
        skill["expectation_mapping_projection"] = corpora.mapping_projection(entries,
            [record for record in selected if _ordinary_record(record)])
        skill["projections"] = projections_by_skill[key]
        skill["diagnostics"].extend(row for row in projection_diagnostics if row["plugin"] == skill["plugin"])
        skill["shared_references"] = sorted(set(skill["projections"].values()))
        support = {path for path, document in documents.items()
            if document["role"] == "support" and document["context"]["plugin"] == skill["plugin"]
            and document["context"]["skill"] in (None, skill["skill"])}
        skill["dependencies"] = sorted(support | {
            path for row in mappings if key in row["owners"]
            for path in row["dependencies"] + ([row["source"]["path"]] if row["role"] == "current-support" else [])
        } | {path for path in (_definition_path(source), skill["topology_path"], skill["content_lock"], INPUT_MAP, EXPECTATION_MAP)
             if path in source.files})
        try:
            declared_resources = _declared_resources(skill)
        except (InventoryError, core.ReceiptError, TypeError) as error:
            declared_resources = set()
            skill["diagnostics"].append({"code": "topology-input-invalid", "message": str(error)})
        direct_inputs = _resource_inputs(source, skill) | declared_resources | {
            path for row in mappings if key in row["owners"]
            for path in ([row["source"]["path"]] if row["role"] == "current-corpus" else []) + row["behavior_inputs"]
        }
        skill["matrix_consumption"] = {path: projection for path, projection in matrix_consumption.get(key, {}).items()
                                       if path not in direct_inputs}
        skill["behavior_inputs"] = sorted(direct_inputs | consumed.get(key, set()) | {
            path for record in selected if _ordinary_record(record)
            for path in [record["source"]["path"]] + [fixture["path"] for fixture in record["fixtures"] if fixture["path"]]
        })
        prefix = f"plugins/{skill['plugin']}/skills/{skill['skill']}/"
        inputs = set(skill["behavior_inputs"] + skill["shared_references"] + skill["dependencies"])
        inputs.update(skill["projections"])
        inputs.update(path for path in source.files if path.startswith(prefix))
        inputs.update((skill["entrypoint"], skill["topology_path"], skill["content_lock"]))
        skill["source_identities"] = {}
        for path in sorted(inputs):
            try:
                skill["source_identities"][path] = source.identity(path)
            except (InventoryError, core.ReceiptError, KeyError) as error:
                skill["diagnostics"].append({"code": "input-unavailable", "path": path,
                    "message": f"Committed regular input is unavailable: {error}"})
        for local, canonical in skill["projections"].items():
            if local in skill["source_identities"] and canonical in skill["source_identities"]:
                if skill["source_identities"][local]["sha256"] != skill["source_identities"][canonical]["sha256"]:
                    skill["diagnostics"].append({"code": "projection-bytes-mismatch",
                        "path": local, "canonical": canonical,
                        "message": "Per-skill projection differs from its declared canonical source."})
    return {"schema_version": 1, "revision": source.revision, "skills": skills,
            "roster_complete": roster_complete, "diagnostics": diagnostics,
            "documents": documents, "unresolved_records": unresolved,
            "input_mapping_projection": projections}


def normalize(repository, revision, skill):
    """Preserve selected source coordinates and report unsupported coverage explicitly."""
    observed = discover(repository, revision)
    if skill not in observed["skills"]:
        raise InventoryError("skill is outside the committed roster")
    source = Source(repository, revision)
    selected = observed["skills"][skill]
    records = [record for record in selected["records"] if _ordinary_record(record)]
    mappings = source.json(EXPECTATION_MAP) if EXPECTATION_MAP in source.files else {"schema_version": 1, "entries": []}
    documents = {record["source"]["path"]: source.read(record["source"]["path"])
                 for record in records}
    for record in records:
        for fixture in record["fixtures"]:
            if fixture["path"] in source.files:
                try:
                    documents[fixture["path"]] = source.read(fixture["path"])
                except InventoryError:
                    pass  # Discovery and normalization retain the missing-input diagnosis.
    result = corpora.normalize_records(records, mappings, documents)
    result["diagnostics"].extend(selected["diagnostics"])
    for field in ("cases", "triggers"):
        if not result[field]:
            result["diagnostics"].append({"code": "missing-" + field,
                "message": "No current " + field + " have a supported owner."})
    result.update(skill=skill, revision=revision,
                  status="unresolved" if result["diagnostics"] else "ready")
    return result


def canonical_catalog(repository, revision):
    """Read the complete Slate's skill metadata and original source identities."""
    source = Source(repository, revision)
    skills, diagnostics = _roster(source)
    if diagnostics:
        raise InventoryError("canonical catalog requires a complete committed roster")
    paths = {_definition_path(source), *(
        f"plugins/{member['id']}/topology.json" for member in _slate(source))}
    members, names = [], set()
    for key, skill in sorted(skills.items()):
        path = skill["entrypoint"]
        metadata = core._probe_metadata(source.read(path).decode("utf-8"))
        if metadata["name"] in names:
            raise InventoryError("canonical catalog has duplicate unqualified skill names")
        names.add(metadata["name"])
        paths.add(path)
        members.append({"skill": key, **metadata,
                        "entrypoint": {"path": path, "sha256": source.identity(path)["sha256"]}})
    return {"revision": source.revision, "members": members,
            "source_identities": {path: source.identity(path) for path in sorted(paths)}}


def descriptor(repository, revision, skill):
    """Describe every current owned case and its complete committed input closure."""
    observed = discover(repository, revision)
    if skill not in observed["skills"]:
        return {"status": "unresolved", "revision": observed["revision"], "skill": skill,
                "descriptor": None, "cases": [], "triggers": [],
                "diagnostics": [{"code": "unknown-skill", "message": "Skill is outside the committed roster."}]}
    selected = observed["skills"][skill]
    normalized = normalize(repository, revision, skill)
    diagnostics = list(normalized["diagnostics"])
    if not observed["roster_complete"]:
        diagnostics.extend(item for item in observed["diagnostics"] if item.get("kind") == "roster-mismatch")
    catalog_inputs = set()
    if any("expected_selection" in trigger for trigger in normalized["triggers"]):
        try:
            catalog_inputs.update(canonical_catalog(repository, revision)["source_identities"])
        except (InventoryError, core.ReceiptError, UnicodeError) as error:
            diagnostics.append({"code": "catalog-unavailable", "message": str(error)})
    spec = None
    if not diagnostics:
        maps = {INPUT_MAP, EXPECTATION_MAP}
        spec = {key: selected[key] for key in ("plugin", "skill", "content_lock", "shared_references")}
        spec.update(
            dependencies=sorted(set(selected["dependencies"]) | catalog_inputs),
            behavior_inputs=sorted(set(selected["behavior_inputs"]) - maps),
            evals=normalized["cases"][0]["case_id"]["source"],
            trigger_evals=normalized["triggers"][0]["case_id"]["source"],
            closure_complete=True, corpus_format="provingkit-v1",
            case_selection=sorted([
                {"source": record["source"]["path"], "pointer": record["pointer"]}
                for record in selected["records"] if _ordinary_record(record)
            ], key=lambda row: (row["source"], row["pointer"])))
        if EXPECTATION_MAP in selected["source_identities"]:
            spec["expectation_map"] = EXPECTATION_MAP
        try:
            core.validate(spec, "skill")
            core.corpus(repository, {"candidate_revision": revision, "skill": spec})
        except core.ReceiptError as error:
            diagnostics.append({"code": "unsupported-selected-corpus", "message": str(error)})
            spec = None
    return {"status": "unresolved" if diagnostics else "ready", "revision": observed["revision"],
            "skill": skill, "descriptor": spec, "cases": normalized["cases"],
            "triggers": normalized["triggers"], "diagnostics": diagnostics}


def _ready_descriptor(repository, revision, skill):
    result = descriptor(repository, revision, skill)
    if result["status"] != "ready":
        raise InventoryError("selected inventory is unresolved: " + json.dumps(result["diagnostics"], sort_keys=True))
    return result["descriptor"]


def prepare(repository, revision, skill):
    """Freeze the full normalized inventory; do not execute an evaluation."""
    return core.prepare(repository, revision, _ready_descriptor(repository, revision, skill))


def reconcile(repository, revision, skill, results_path, processing_revision):
    """Reconcile retained observations against every current owned coordinate."""
    return core.reconcile(repository, revision, _ready_descriptor(repository, revision, skill),
                          results_path, processing_revision)


class _Renames:
    """Restate a base commit's names and paths as the candidate gives them.

    Only names and paths that this checker derives or its reviewed maps declare
    are restated. The contents of any other file stay as written, so a rename
    that also edits what a skill reads still selects that skill.

    A declared path can also start or stop leading to a file without any change
    of bytes. So while a rename is in effect, compare weighs what each side's
    files actually supply, not only the paths that they list.
    """

    def __init__(self):
        self.rows = []
        self._plugins, self._skills, self._files, self._folders = {}, {}, {}, []

    def add_plugin(self, row, old_lock, new_lock):
        old, new = row["old"], row["new"]
        self.rows.append(row)
        self._plugins[old] = new
        self._files.update({old_lock: new_lock, _validator_path(old): _validator_path(new)})
        self._folders.extend((f"{root}/{old}", f"{root}/{new}") for root in ("plugins", "evals"))

    def add_skill(self, row):
        plugin, old = row["old"].split("/")
        new = row["new"].split("/")[1]
        self.rows.append(row)
        self._skills[row["old"]] = row["new"]
        self._folders.extend((f"{root}/{plugin}/skills/{old}", f"{root}/{plugin}/skills/{new}")
                             for root in ("plugins", "evals"))

    def skill(self, key):
        plugin, separator, name = key.partition("/")
        key = self._plugins.get(plugin, plugin) + separator + name
        return self._skills.get(key, key)

    def path(self, path):
        if path in self._files:
            return self._files[path]
        for old, new in self._folders:
            if path == old or path.startswith(old + "/"):
                path = new + path[len(old):]
        return path

    def already_there(self, path):
        """Tell whether a base file was in a new folder although no row moved it there."""
        for old, new in self._folders:
            if path.startswith(old + "/"):
                path = new + path[len(old):]
            elif path.startswith(new + "/"):
                return True
        return False

    def declaration(self, row):
        """Restate one mapping, record, or diagnostic; keep a malformed field as it is."""
        row = dict(row)
        for field, restate in (("owners", self.skill), ("ordinary_owners", self.skill), ("inputs", self.path),
                               ("behavior_inputs", self.path), ("dependencies", self.path)):
            if isinstance(row.get(field), list):
                row[field] = [restate(value) if isinstance(value, str) else value for value in row[field]]
        origin = row.get("source")
        if isinstance(origin, str):
            row["source"] = self.path(origin)
        elif isinstance(origin, dict) and isinstance(origin.get("path"), str):
            row["source"] = {**origin, "path": self.path(origin["path"])}
        return row

    def inventory(self, observed, files):
        """Restate everything that compare reads from an inventory, and tell which declared files its commit has.

        Two old files can meet at one new path. Neither one hides the other's document or matrix.
        """
        skills = {}
        for key, skill in observed["skills"].items():
            matrices = {}
            for path, row in skill["matrix_consumption"].items():
                matrices.setdefault(self.path(path), []).append(row)
            skills[self.skill(key)] = {"topology_node": skill["topology_node"], "matrix_consumption": matrices,
                **{present: [self.path(path) for path in skill[field] if path in files]
                   for present, field in (("present_inputs", "behavior_inputs"), ("present_shared", "shared_references"))},
                **{field: [self.path(path) for path in skill[field]] for field in ("shared_references", "behavior_inputs")},
                **{field: sorted(map(self.declaration, skill[field]), key=core.canonical_bytes) for field in (
                    "mapping_projection", "case_selection_projection", "expectation_mapping_projection")},
                "records": [self.declaration(record) for record in skill["records"]],
                "projections": {self.path(copy): self.path(shared) for copy, shared in skill["projections"].items()}}
        return {**observed, "skills": skills,
            "input_mapping_projection": [self.declaration(row) for row in observed["input_mapping_projection"]],
            "diagnostics": [self.declaration(row) for row in observed["diagnostics"]],
            "documents": [(self.path(path), document) for path, document in observed["documents"].items()],
            "unresolved_records": [{**self.declaration(record), "fixtures": [
                {"path": self.path(fixture["path"]) if fixture["path"] else fixture["path"],
                 "present": fixture["path"] in files}
                for fixture in record["fixtures"]]} for record in observed["unresolved_records"]]}

    def changed_paths(self, base_files, candidate_files):
        """List paths whose bytes or mode differ, so a file that only moved is unchanged."""
        before, after = {}, {path: [entry] for path, entry in candidate_files.items()}
        for path, entry in base_files.items():
            # Two entries never match a single new file: two old files that meet at one new path,
            # or one that was already there, which now belongs to whatever the rename brings.
            before.setdefault(self.path(path), []).extend([entry] * (1 + self.already_there(path)))
        return sorted(path for path in {*before, *after} if before.get(path) != after.get(path))

    def unreviewed(self, base_source, candidate_source):
        """List the candidate's mappings that still give an old name, or that a rename restated without a new review."""
        def accepted(source, path):
            document = source.json(path) if path in source.files else {}
            entries = document.get("entries") if isinstance(document, dict) else None
            return [entry for entry in entries if isinstance(entry, dict) and entry.get("status") == "accepted"
                    ] if isinstance(entries, list) else []

        def coordinate(entry):
            origin = entry.get("source")
            return origin.get("path") if isinstance(origin, dict) else origin, entry.get("pointer")

        rows = []
        for path, fields in ((INPUT_MAP, INPUT_MAPPING_FIELDS), (EXPECTATION_MAP, EXPECTATION_MAPPING_FIELDS)):
            restated = [coordinate(new) for entry in accepted(base_source, path)
                        if (new := self.declaration(entry)) != entry]
            rows.extend({"code": "renamed-mapping-unreviewed", "path": path,
                         "source": entry.get("source"), "pointer": entry.get("pointer")}
                        for entry in accepted(candidate_source, path)
                        if self.declaration(entry) != entry
                        or coordinate(entry) in restated and not _reviewed(entry, fields))
        return rows


def _refused(message, row=None):
    return {"code": "rename-list-refused", "path": RENAMES, "row": row, "message": message}


def _rename_rows(source):
    """Read the reviewed renames at one commit as plugin rows, skill rows, and refusals."""
    plugins, skills, refusals = [], [], []
    if RENAMES not in source.files:
        return plugins, skills, refusals
    try:
        document = source.json(RENAMES)
    except (InventoryError, core.ReceiptError) as error:
        return plugins, skills, [_refused(str(error))]
    if (not isinstance(document, dict) or document.get("schema_version") != 1
            or not isinstance(document.get("entries"), list)):
        return plugins, skills, [_refused("The list requires schema_version 1 and an entries array.")]
    for row in document["entries"]:
        valid = (isinstance(row, dict) and set(row) == {"old", "new", "decision"}
                 and all(isinstance(value, str) for value in row.values()) and row["decision"].startswith("https://"))
        if valid and all(re.fullmatch(r"[a-z0-9-]+", row[side]) for side in ("old", "new")):
            plugins.append(row)
        elif (valid and all(re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", row[side]) for side in ("old", "new"))
                and row["old"].split("/")[0] == row["new"].split("/")[0]):
            skills.append(row)
        else:
            refusals.append(_refused("A row requires an old name, a new name, and a decision link. "
                                     "It names two plugins, or two skills of one plugin.", row))
    for rows in (plugins, skills):
        old_names, new_names = [row["old"] for row in rows], [row["new"] for row in rows]
        for row in rows:
            if old_names.count(row["old"]) > 1:
                refusals.append(_refused("Another row has the same old name.", row))
            if new_names.count(row["new"]) > 1:
                refusals.append(_refused("Another row has the same new name.", row))
            if row["new"] in old_names:
                refusals.append(_refused("The new name is an old name in this list.", row))
    return plugins, skills, refusals


def _renames(base_source, candidate_source, base_skills, candidate_skills):
    """Resolve the candidate's list against both rosters; a refused list renames nothing."""
    plugins, skills, refusals = _rename_rows(candidate_source)
    renames = _Renames()
    if refusals:
        return renames, refusals

    def in_effect(rows, base_names, candidate_names):
        """Select the rows this comparison crosses; one with no old name left in the base is past."""
        crossed = [row for row in rows if row["old"] in base_names]
        for row in crossed:
            if row["old"] in candidate_names:
                refusals.append(_refused("The old name is still in the candidate.", row))
            if row["new"] in base_names:
                refusals.append(_refused("The new name was already in the base.", row))
        return [row for row in crossed if row["new"] in candidate_names]

    old_locks, new_locks = ({member["id"]: member["content_identity"]["path"] for member in _slate(source)}
                            for source in (base_source, candidate_source))
    for row in in_effect(plugins, old_locks, new_locks):
        renames.add_plugin(row, old_locks[row["old"]], new_locks[row["new"]])
    for row in in_effect(skills, {renames.skill(key) for key in base_skills}, candidate_skills):
        renames.add_skill(row)
    return (_Renames() if refusals else renames), refusals


def compare(repository, base_revision, candidate_revision):
    """Select old and new consumers without embedding full discovery records.

    Every name and path in the result is the candidate's, except in the base
    side's inventory diagnostics and summary, which describe that commit as it is.
    """
    observed_base, observed_candidate = discover(repository, base_revision), discover(repository, candidate_revision)
    base_source, candidate_source = Source(repository, base_revision), Source(repository, candidate_revision)
    renames, refusals = _renames(base_source, candidate_source, observed_base["skills"], observed_candidate["skills"])
    base = renames.inventory(observed_base, base_source.files)
    candidate = _Renames().inventory(observed_candidate, candidate_source.files)
    changed = renames.changed_paths(base_source.files, candidate_source.files)
    causes = {}
    for side, inventory in (("base", base), ("candidate", candidate)):
        for key, skill in inventory["skills"].items():
            plugin, name = key.split("/")
            prefix = f"plugins/{plugin}/skills/{name}/"
            for path in changed:
                if path in (INPUT_MAP, EXPECTATION_MAP):
                    continue  # Per-consumer operative projections own map applicability.
                if (path.startswith(prefix) or path in skill["shared_references"]
                        or path in skill["behavior_inputs"] and path not in skill["matrix_consumption"]):
                    causes.setdefault(key, []).append({"path": path, "side": side,
                                                       "kind": "behavioral-input"})
    for key in set(base["skills"]) | set(candidate["skills"]):
        old_matrices = base["skills"].get(key, {}).get("matrix_consumption", {})
        new_matrices = candidate["skills"].get(key, {}).get("matrix_consumption", {})
        for path in sorted(set(old_matrices) | set(new_matrices)):
            if old_matrices.get(path) != new_matrices.get(path):
                causes.setdefault(key, []).append({"path": path, "side": "both", "kind": "matrix-consumption-change"})
        if renames.rows and key in base["skills"] and key in candidate["skills"]:
            # An unchanged file or map entry can give an old or a new name, and so change what a skill consumes.
            # A declared input or shared file counts again when the commit has it, because a rename can bring it
            # or take it away. The projections already compare which shared files are declared.
            # An entry without a valid review counts in the declared cases, but not in the owned ones.
            # Two old paths that meet at one new path stay two, because the skill then loses one of them.
            old_inputs, new_inputs = (Counter([
                *((path, None, field) for field in ("behavior_inputs", "present_inputs", "present_shared")
                  for path in side["skills"][key][field]),
                *((case["source"], case["pointer"], "declared") for case in side["skills"][key]["case_selection_projection"]),
                *((record["source"]["path"], record["pointer"], "owned")
                  for record in side["skills"][key]["records"] if _ordinary_record(record)),
            ]) for side in (base, candidate))
            # A changed file has a cause of its own only for a skill that reads it.
            explained = {cause["path"] for cause in causes.get(key, [])}
            for side, inputs in (("base", old_inputs - new_inputs), ("candidate", new_inputs - old_inputs)):
                for path in sorted({path for path, *_ in inputs} - explained):
                    causes.setdefault(key, []).append({"path": path, "side": side,
                                                       "kind": "input-consumption-change"})
        old = base["skills"].get(key, {}).get("mapping_projection", [])
        new = candidate["skills"].get(key, {}).get("mapping_projection", [])
        if old != new:
            causes.setdefault(key, []).append({"path": INPUT_MAP, "side": "both",
                                               "kind": "operative-mapping-change"})
        old_cases = base["skills"].get(key, {}).get("case_selection_projection", [])
        new_cases = candidate["skills"].get(key, {}).get("case_selection_projection", [])
        if INPUT_MAP in changed and old_cases != new_cases:
            causes.setdefault(key, []).append({"path": INPUT_MAP, "side": "both",
                                               "kind": "corpus-consumption-change"})
        old_rubric = base["skills"].get(key, {}).get("expectation_mapping_projection", [])
        new_rubric = candidate["skills"].get(key, {}).get("expectation_mapping_projection", [])
        if old_rubric != new_rubric:
            causes.setdefault(key, []).append({"path": EXPECTATION_MAP, "side": "both",
                "kind": "operative-expectation-change"})
        old_projections = base["skills"].get(key, {}).get("projections", {})
        new_projections = candidate["skills"].get(key, {}).get("projections", {})
        if old_projections != new_projections:
            causes.setdefault(key, []).append({"path": _validator_path(key.split("/", 1)[0]),
                "side": "both", "kind": "projection-consumption-change"})
        old_node = base["skills"].get(key, {}).get("topology_node")
        new_node = candidate["skills"].get(key, {}).get("topology_node")
        if old_node != new_node:
            causes.setdefault(key, []).append({"path": f"plugins/{key.split('/')[0]}/topology.json",
                "side": "both", "kind": "topology-consumption-change"})
    unsupported = [{"code": "removed-or-renamed-skill", "skill": key}
                   for key in sorted(set(base["skills"]) - set(candidate["skills"]))]
    unsupported.extend(refusals)
    for row in renames.rows:
        # Without its validator a renamed plugin loses its shared files unseen.
        validator = _validator_path(row["old"])
        if validator in base_source.files and renames.path(validator) not in candidate_source.files:
            unsupported.append({"code": "renamed-validator-missing", "path": renames.path(validator), "row": row})
    unreviewed = renames.unreviewed(base_source, candidate_source)
    unsupported.extend(unreviewed)
    complete = base["roster_complete"] and candidate["roster_complete"] and not refusals and not unreviewed

    def supplied_case(record):
        """Identify a case without a known owner by its place, its owners' new names, and which fixtures its commit has."""
        return (record["source"]["path"], record["pointer"], frozenset(map(renames.skill, record["owners"])),
                tuple(fixture["path"] if fixture["present"] else None for fixture in record["fixtures"]))

    def lost_rows(observed):
        """List the scenario rows that do not find their case."""
        return {(row["source"]["path"], row["pointer"]) for row in observed["diagnostics"]
                if row.get("code") == "scenario-selector-unresolved"}

    def supplied_owner(diagnostic, owners, lost):
        """Identify unknown owners by their place, their names, and what the commit has for them: a row's case or inputs.

        A scenario row can give a name relative to its plugin, so its owners count under their new names.
        A runtime declaration, which has no pointer, always gives the full name, and a rename never changes that.
        """
        place = diagnostic["source"]["path"], diagnostic.get("pointer")
        names = owners if place[1] is None else map(renames.skill, owners)
        return *place, place in lost, frozenset(names), frozenset(diagnostic.get("inputs", []))

    def unknown_owner(row):
        return row.get("code") == "unknown-owner" and row.get("scope") != "production-release"

    unowned_before = set(map(supplied_case, base["unresolved_records"]))
    lost_before, lost_after = lost_rows(base), lost_rows(candidate)
    unknown_before = {supplied_owner(row, written["owners"], lost_before)
                      for row, written in zip(base["diagnostics"], observed_base["diagnostics"]) if unknown_owner(row)}
    # A skill row's old name can combine a new plugin with an old skill, which neither roster has.
    old_names = {*observed_base["skills"], *(row["old"] for row in renames.rows)}
    for side, observed in (("base", base), ("candidate", candidate)):
        other = candidate if side == "base" else base
        other_mappings = {core.canonical_bytes(row) for row in other["input_mapping_projection"]}
        for row in observed["input_mapping_projection"]:
            if core.canonical_bytes(row) in other_mappings:
                continue
            owners = row.get("owners")
            if not isinstance(owners, list) or not owners or any(not isinstance(owner, str) for owner in owners):
                complete = False
                unsupported.append({"code": "unresolved-owner", "source": row.get("source"), "side": side})
            elif not set(owners) <= set(observed["skills"]):
                complete = False
                unsupported.append({"code": "unknown-owner", "source": row.get("source"),
                    "owners": sorted(set(owners) - set(observed["skills"])), "side": side})
        for diagnostic in filter(unknown_owner, observed["diagnostics"]):
            # Without changing the file that names an owner, a rename can take that name
            # out of the roster, or bring or take away an input or a case of an owner that was never in it.
            by_rename = renames.rows and side == "candidate" and (
                not old_names.isdisjoint(diagnostic["owners"])
                or supplied_owner(diagnostic, diagnostic["owners"], lost_after) not in unknown_before)
            if by_rename or {diagnostic["source"]["path"], *diagnostic.get("inputs", [])}.intersection(changed):
                complete = False
                unsupported.append({**diagnostic, "side": side})
        for path, document in observed["documents"]:
            if path in changed and document["role"] == "unsupported":
                complete = False
                unsupported.append({"code": "unsupported-corpus", "path": path, "side": side})
        for record in observed["unresolved_records"]:
            paths = {record["source"]["path"], *[item["path"] for item in record["fixtures"]]}
            # Without changing a case's file, a rename can take away its owner, even an unknown one,
            # or bring or take away its fixture.
            by_rename = renames.rows and side == "candidate" and supplied_case(record) not in unowned_before
            if by_rename or paths.intersection(changed):
                complete = False
                unsupported.append({"code": "unresolved-owner", "source": record["source"],
                    "pointer": record["pointer"], "side": side})
    return {"schema_version": 1, "status": "complete" if complete and not unsupported else "unsupported",
            "base_revision": base_revision,
            "candidate_revision": candidate_revision, "applied_renames": renames.rows,
            "changed_paths": changed,
            "affected_skills": sorted(causes), "causes": causes,
            "selection_complete": complete, "unsupported": unsupported,
            "inventory_diagnostics": {side: observed["diagnostics"] + [
                {**row, "skill": key} for key, skill in sorted(observed["skills"].items())
                for row in skill["diagnostics"]
            ] for side, observed in (("base", observed_base), ("candidate", observed_candidate))},
            "inventory_summary": {side: {
                "revision": observed["revision"], "roster_complete": observed["roster_complete"],
                "skill_count": len(observed["skills"]), "document_count": len(observed["documents"]),
                "unresolved_record_count": len(observed["unresolved_records"]),
            } for side, observed in (("base", observed_base), ("candidate", observed_candidate))}}


def check(repository, base_revision, candidate_revision, receipt_root):
    """Check selected consumers using only regular receipt blobs committed at C.

    Inventory owns B-to-C applicability. Each core check receives C as both
    revisions and the one explicit selected skill, so whole mapping-file bytes
    cannot expand this selection. Core still checks the receipt's S-to-C closure.
    """
    receipt_root = core.relative_path(receipt_root)
    comparison = compare(repository, base_revision, candidate_revision)
    return _check_selected(repository, candidate_revision, receipt_root, comparison,
                           comparison["affected_skills"])


def check_member(repository, base_revision, candidate_revision, receipt_root, member):
    """Check one member's selected receipts while retaining full Slate applicability.

    A pass covers only checked_skills. Global selection failures still fail this
    call; receipt outcomes from other members are outside its receipt scope.
    """
    receipt_root = core.relative_path(receipt_root)
    comparison = compare(repository, base_revision, candidate_revision)
    for row in comparison["applied_renames"]:
        if row["old"] == member:
            raise InventoryError(f"member {member} is now named {row['new']}; check it under that name")
    members = set()
    for side in ("base", "candidate"):
        source = Source(repository, comparison["inventory_summary"][side]["revision"])
        members.update(row["id"] for row in _slate(source))
    if not isinstance(member, str) or member not in members:
        raise InventoryError("member is outside the committed old/new Slate")
    selected = [key for key in comparison["affected_skills"] if key.split("/", 1)[0] == member]
    result = _check_selected(repository, candidate_revision, receipt_root, comparison, selected)
    result.update(member=member, checked_skills=selected)
    result["coverage_basis"]["receipt_scope"] = "selected-member"
    return result


def _check_selected(repository, candidate_revision, receipt_root, comparison, selected):
    source = Source(repository, candidate_revision)
    results = []
    for key in selected:
        described = descriptor(repository, candidate_revision, key)
        row = {"skill": key, "diagnostics": described["diagnostics"]}
        if described["status"] != "ready":
            row.update(status="fail", reason="selected inventory is unresolved")
        else:
            path = f"{receipt_root}/{key}.json"
            try:
                raw = source.read(path)
                row["receipt_source"] = {"path": path, **source.identity(path)}
                request = {"schema_version": 1, "base_revision": candidate_revision, "candidate_revision": candidate_revision,
                           "skills": [described["descriptor"]], "changed_skills": [key], "inventory_complete": True}
                checked = core.check(repository, request, {key: raw})
                row.update(checked["skills"][0])
            except (InventoryError, core.ReceiptError) as error:
                row.update(status="fail", reason=str(error))
        results.append(row)
    failed = comparison["status"] != "complete" or any(row["status"] != "pass" for row in results)
    return {"schema_version": 1, "status": "fail" if failed else "pass" if results else "not-required",
            "base_revision": comparison["base_revision"], "candidate_revision": candidate_revision, "receipt_root": receipt_root,
            "coverage_basis": {"selection": "committed-inventory-comparison",
                "core_check": "candidate-as-both-revisions-with-explicit-selected-skill",
                "freshness": "evaluated-source-to-containing-commit"},
            "applied_renames": comparison["applied_renames"],
            "affected_skills": comparison["affected_skills"], "changed_paths": comparison["changed_paths"],
            "selection_complete": comparison["selection_complete"], "causes": comparison["causes"],
            "unsupported": comparison["unsupported"], "inventory_diagnostics": comparison["inventory_diagnostics"],
            "inventory_summary": comparison["inventory_summary"], "skills": results}


CORRESPONDENCE_CONTRACT = "provingkit.receipt-correspondence/v1"


def _validate_landed_context(repository, context):
    required = {"contract", "original_base", "reviewed_head", "reviewed_target", "operation",
                "consumer_revision", "procedure_revision", "receipt_root", "receipts"}
    core._correspondence_require(isinstance(context, dict) and set(context) == required,
        "request-malformed", "request", "Reviewed context fields are incomplete or unknown", status="error")
    core._correspondence_require(context["contract"] == CORRESPONDENCE_CONTRACT,
        "request-malformed", "request", "Reviewed context contract is unsupported", status="error")
    core._correspondence_require(isinstance(context["operation"], str),
        "request-malformed", "request", "Operation must be a string", status="error")
    core._correspondence_require(context["operation"] in ("squash", "rebase"),
        "operation-unsupported", "context", "Reviewed operation is unsupported")
    revisions = {field: core._correspondence_revision(repository, context[field], field)
        for field in ("original_base", "reviewed_head", "reviewed_target", "consumer_revision", "procedure_revision")}
    root = core.relative_path(context["receipt_root"])
    bindings = context["receipts"]
    core._correspondence_require(isinstance(bindings, dict), "request-malformed", "request",
        "Reviewed Receipt bindings must be an object", status="error")
    for key, binding in bindings.items():
        core._correspondence_require(isinstance(key, str) and re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", key),
            "request-malformed", "request", "Receipt key must be plugin/skill", status="error")
        core._validate_correspondence_binding(repository, binding)
        core._correspondence_require(binding["path"] == f"{root}/{key}.json",
            "context-mismatch", "context", f"Reviewed Receipt path differs for {key}")
    return {**revisions, "receipt_root": root, "receipts": bindings}


def _validate_landing(repository, context, landing):
    required = {"contract", "context_sha256", "operation", "reviewed_head", "target_before", "candidate_revision"}
    core._correspondence_require(isinstance(landing, dict) and set(landing) == required,
        "request-malformed", "request", "Landing fields are incomplete or unknown", status="error")
    core._correspondence_require(landing["contract"] == CORRESPONDENCE_CONTRACT
        and isinstance(landing["operation"], str)
        and isinstance(landing["context_sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", landing["context_sha256"]),
        "request-malformed", "request", "Landing contract, operation, or digest is invalid", status="error")
    for field in ("reviewed_head", "target_before", "candidate_revision"):
        core._correspondence_revision(repository, landing[field], field)
    core._correspondence_require(landing["operation"] in ("squash", "rebase"),
        "operation-unsupported", "landing", "Landing operation is unsupported")
    core._correspondence_require(landing["context_sha256"] == core.document_digest(context)
        and landing["operation"] == context["operation"]
        and landing["reviewed_head"] == context["reviewed_head"],
        "context-mismatch", "landing", "Actual landing differs from the reviewed context")
    core._correspondence_require(landing["target_before"] == context["reviewed_target"],
        "target-moved", "landing", "Landing target differs from the reviewed target")
    target, candidate = landing["target_before"], landing["candidate_revision"]
    try:
        core.git(repository, "merge-base", "--is-ancestor", target, candidate)
    except core.ReceiptError as error:
        raise core.CorrespondenceError("fail", "context-mismatch", "landing",
                                      "Landing target is not an ancestor of the candidate") from error
    if context["operation"] == "squash":
        parents = core.git(repository, "rev-list", "--parents", "-n", "1", candidate).decode().split()[1:]
        core._correspondence_require(parents == [target], "context-mismatch", "landing",
                                    "Squash landing must have only the reviewed target as parent")
    return candidate


def _landed_row(repository, key, binding, reviewed_source, landed_source, receipt_root):
    row = {"skill": key, "binding": binding, "status": "fail", "stage": "reviewed-receipt",
           "reason_code": "reviewed-receipt-mismatch", "reviewed_receipt": None,
           "landed_receipt": None, "reviewed_binding": None, "landed_correspondence": None}
    if binding is None:
        return {**row, "reason": "Required consumer has no reviewed Receipt binding"}
    try:
        path = binding["path"]
        # Preserve observed blob identities before parsing or resolving descriptors.
        h_raw = reviewed_source.read(path)
        row["reviewed_receipt"] = {"path": path, **reviewed_source.identity(path)}
        h_identity = row["reviewed_receipt"]
        core._correspondence_require(h_identity["sha256"] == binding["raw_sha256"]
            and h_identity["mode"] == binding["mode"], "reviewed-receipt-mismatch", "reviewed-receipt",
            "Reviewed Receipt bytes or mode differ")
        h_result = {"status": "fail", "stage": "binding", "reason_code": "reviewed-receipt-mismatch"}
        row["reviewed_binding"] = h_result
        try:
            core._read_bound_receipt(repository, h_raw, binding, h_result)
            h_result.update(status="pass", stage="complete", reason_code="complete",
                            reason="Reviewed Receipt binding verified")
        except core.CorrespondenceError as error:
            h_result.update(status=error.status, stage=error.stage, reason_code=error.code, reason=str(error))
        except core.ReceiptError as error:
            h_result.update(reason=str(error))
        if h_result["status"] != "pass":
            return {**row, "status": h_result["status"],
                    "reason_code": h_result["reason_code"] if h_result["status"] == "error" else "reviewed-receipt-mismatch",
                    "reason": h_result["reason"], "cause": h_result["reason_code"]}
        row.update(stage="landed-receipt", reason_code="receipt-missing")
        c_raw = landed_source.read(path)
        row["landed_receipt"] = {"path": path, **landed_source.identity(path)}
        c_identity = row["landed_receipt"]
        core._correspondence_require(c_identity["sha256"] == binding["raw_sha256"]
            and c_identity["mode"] == binding["mode"], "receipt-changed", "landed-receipt",
            "Landed Receipt bytes or mode differ")
        row.update(stage="descriptor", reason_code="descriptor-unresolved")
        c_descriptor = _ready_descriptor(repository, landed_source.revision, key)
        closure = core.input_closure(repository, landed_source.revision, c_descriptor,
                                    profile=binding["profile"], method=binding["method"])
        core._correspondence_require(not any(p == receipt_root or p.startswith(receipt_root + "/")
            for p in closure["inputs"]), "context-mismatch", "descriptor",
            "Receipt directory intersects the selected evaluated closure")
        c_result = core.check_correspondence(repository, candidate_revision=landed_source.revision,
            descriptor=c_descriptor, receipt_bytes=c_raw, binding=binding)
        row.update(landed_correspondence=c_result, status=c_result["status"], stage=c_result["stage"],
                   reason_code=c_result["reason_code"], reason=c_result["reason"])
    except core.CorrespondenceError as error:
        row.update(status=error.status, stage=error.stage, reason_code=error.code, reason=str(error))
    except (InventoryError, core.ReceiptError) as error:
        row.update(reason=str(error))
    return row


def check_landed(repository, *, context, landing):
    """Check every authoritative consumer and report explicit incomplete outcomes."""
    result = {"contract": CORRESPONDENCE_CONTRACT, "status": "error", "stage": "request",
        "reason_code": "request-malformed", "original_base": None, "reviewed_head": None,
        "target_before": None, "candidate_revision": None, "context_sha256": None,
        "consumer_revision": None, "procedure_revision": None, "coverage_basis": "complete-inventory",
        "comparisons": {"reviewed": None, "landed": None}, "selection_complete": False,
        "qualification_scope": "ordinary-receipt-correspondence", "member_qualification": "not-evaluated",
        "skills": []}
    # An identity can be available even when the claimed relations are rejected.
    for document, fields in ((context, ("original_base", "reviewed_head", "consumer_revision", "procedure_revision")),
                             (landing, ("target_before", "candidate_revision"))):
        if isinstance(document, dict):
            for field in fields:
                try:
                    result[field] = core._correspondence_revision(repository, document.get(field), field)
                except core.CorrespondenceError:
                    pass  # Full validation below reports the invalid or unavailable value.
    if isinstance(context, dict):
        try:
            result["context_sha256"] = core.document_digest(context)
        except (TypeError, ValueError):
            pass
    try:
        normalized = _validate_landed_context(repository, context)
        candidate = _validate_landing(repository, context, landing)
        result.update({field: normalized[field] for field in ("original_base", "reviewed_head",
                                                            "consumer_revision", "procedure_revision")})
        result.update(status="fail", target_before=normalized["reviewed_target"], candidate_revision=candidate,
                      context_sha256=core.document_digest(context), stage="selection", reason_code="selection-incomplete")
        reviewed = compare(repository, normalized["original_base"], normalized["reviewed_head"])
        landed = compare(repository, normalized["original_base"], candidate)
        result["comparisons"] = {"reviewed": reviewed, "landed": landed}
        expected = set(normalized["receipts"])
        required = set(reviewed["affected_skills"]) | set(landed["affected_skills"])
        complete = reviewed["status"] == "complete" and landed["status"] == "complete"
        matches = set(reviewed["affected_skills"]) == expected == set(landed["affected_skills"])
        result["selection_complete"] = complete and matches
        result["skills"] = [{"skill": key, "status": "not-checked", "reason": "Check has not completed"}
                            for key in sorted(required | expected)]
        h_source, c_source = Source(repository, normalized["reviewed_head"]), Source(repository, candidate)
        for index, key in enumerate(sorted(required | expected)):
            result["skills"][index] = _landed_row(repository, key, normalized["receipts"].get(key),
                                                h_source, c_source, normalized["receipt_root"])
        errors = [row for row in result["skills"] if row["status"] == "error"]
        failures = [row for row in result["skills"] if row["status"] != "pass"]
        if errors:
            result.update(status="error", stage=errors[0]["stage"], reason_code=errors[0]["reason_code"])
        elif not complete or not matches:
            result.update(status="fail", reason_code="selection-incomplete" if not complete else "selection-changed")
        elif failures:
            result.update(status="fail", stage=failures[0]["stage"], reason_code=failures[0]["reason_code"])
        else:
            result.update(status="pass" if result["skills"] else "not-required", stage="complete", reason_code="complete")
    except core.CorrespondenceError as error:
        result.update(status=error.status, stage=error.stage, reason_code=error.code, reason=str(error))
    except (InventoryError, core.ReceiptError) as error:
        result.update(reason=str(error))
    return result


def proposals(repository, revision, skill):
    """Return original unresolved values for review without proposing policy.

    Existing proposed map entries are retained separately. No semantic ID,
    severity, owner, or acceptance decision is generated by this operation.
    """
    observed = discover(repository, revision)
    if skill not in observed["skills"]:
        raise InventoryError("skill is outside the committed roster")
    normalized = normalize(repository, revision, skill)
    expectations = [expectation for case in normalized["cases"] for expectation in case["expectations"]
                    if expectation["id"] is None or expectation["severity"] is None]
    coordinates = {(record["source"]["path"], expectation["pointer"])
        for record in observed["skills"][skill]["records"] for expectation in record["expectations"]}
    source = Source(repository, revision)
    mapping = source.json(EXPECTATION_MAP) if EXPECTATION_MAP in source.files else {"entries": []}
    proposed = [entry for entry in mapping.get("entries", []) if entry.get("status") == "proposed"
        and (entry.get("source", {}).get("path"), entry.get("pointer")) in coordinates]
    plugin = observed["skills"][skill]["plugin"]
    owners = [record for record in observed["unresolved_records"]
              if record["context"]["plugin"] in (None, plugin)]
    return {"schema_version": 1, "revision": source.revision, "skill": skill,
            "status": normalized["status"], "expectations": expectations,
            "unresolved_owners": owners, "proposed_entries": proposed,
            "diagnostics": normalized["diagnostics"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=".", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    discover_parser = commands.add_parser("discover", help="Report committed source inventory and completeness observations")
    discover_parser.add_argument("--revision", required=True)
    compare_parser = commands.add_parser("compare", help="Summarize affected consumers and diagnostics; use discover for full source records")
    compare_parser.add_argument("--base", required=True)
    compare_parser.add_argument("--candidate", required=True)
    catalog_parser = commands.add_parser("catalog", help="Read canonical metadata for the complete committed Slate")
    catalog_parser.add_argument("--revision", required=True)
    check_parser = commands.add_parser("check", help="Check receipts committed at C for inventory-selected consumers")
    check_parser.add_argument("--base", required=True)
    check_parser.add_argument("--candidate", required=True)
    check_parser.add_argument("--receipt-root", required=True, help="Normalized repository directory containing plugin/skill.json receipts")
    landed_parser = commands.add_parser(
        "check-landed", help="Check reviewed Receipt bindings against an actual landed commit"
    )
    landed_parser.add_argument("--context", required=True, type=Path)
    landed_parser.add_argument("--landing", required=True, type=Path)
    for name in ("normalize", "proposals", "descriptor", "prepare", "reconcile"):
        command = commands.add_parser(name)
        command.add_argument("--revision", required=True)
        command.add_argument("--skill", required=True, help="plugin/skill from the committed roster")
        if name == "reconcile":
            command.add_argument("--results", required=True, type=Path)
            command.add_argument("--processing-revision", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "discover":
            result = discover(args.repository, args.revision)
            code = 0 if result["roster_complete"] else 1
        elif args.command == "compare":
            result = compare(args.repository, args.base, args.candidate)
            code = 0 if result["status"] == "complete" else 1
        elif args.command == "catalog":
            result, code = canonical_catalog(args.repository, args.revision), 0
        elif args.command == "check":
            result = check(args.repository, args.base, args.candidate, args.receipt_root)
            code = 1 if result["status"] == "fail" else 0
        elif args.command == "check-landed":
            context = core.read_json(args.context.read_bytes())
            landing = core.read_json(args.landing.read_bytes())
            result = check_landed(args.repository, context=context, landing=landing)
            code = {"pass": 0, "not-required": 0, "fail": 1, "error": 2}[result["status"]]
        elif args.command == "prepare":
            result, code = prepare(args.repository, args.revision, args.skill), 0
        elif args.command == "reconcile":
            result = reconcile(args.repository, args.revision, args.skill, args.results, args.processing_revision)
            code = 0
        else:
            action = {"normalize": normalize, "proposals": proposals, "descriptor": descriptor}[args.command]
            result = action(args.repository, args.revision, args.skill)
            code = 0 if result["status"] == "ready" else 1
    except (InventoryError, core.ReceiptError, ValueError, KeyError, TypeError, OSError) as error:
        result, code = {"status": "error", "message": str(error)}, 2
    print(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
