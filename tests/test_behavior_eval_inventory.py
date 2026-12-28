"""Immutable source discovery and affected consumers; no model executions."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import behavior_eval_inventory as inventory


RENAMES = "release/plugin-renames-v1.json"
DECISION = "https://example.invalid/decision/1"


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Inventory Tests")
        self.git("config", "user.email", "inventory@example.invalid")
        self.write("release/provingkit/definition-v1.json", {
            "membership": {"members": [{"id": "example", "content_identity": {
                "path": "release/plugin-content-locks/example.json"}}]}})
        self.write("release/plugin-content-locks/example.json", {})
        self.write("plugins/example/topology.json", {"skills": {
            "writing": {"calls": []}, "editing": {"calls": []}}})
        for skill in ("writing", "editing"):
            self.write(f"plugins/example/skills/{skill}/SKILL.md", f"Do {skill}.\n")
        self.base = self.commit("base")

    def git(self, *args):
        return subprocess.check_output([
            "git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
            *args], cwd=self.repo, text=True).strip()

    def write(self, path, value):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value if isinstance(value, str) else json.dumps(value) + "\n")

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def current_corpus(self):
        for name in ("writing", "editing"):
            self.write(f"plugins/example/skills/{name}/SKILL.md",
                       f"---\nname: {name}\ndescription: Use for {name}.\n---\nDo {name}.\n")
        self.write("plugins/example/skills/writing/evals/evals.json", {
            "skill_name": "writing", "evals": [{"id": 0, "prompt": "Write the answer.",
                "fixture_paths": [], "expectations": [
                    {"id": "keep", "text": "Keep the supplied meaning.", "severity": "quality"}]}]})
        self.write("plugins/example/skills/writing/evals/trigger-evals.json", [
            {"query": "Write the answer.", "should_trigger": True},
            {"query": "What time is it?", "should_trigger": False}])
        for path in (inventory.INPUT_MAP, inventory.EXPECTATION_MAP):
            self.write(path, {"schema_version": 1, "entries": []})

    def processing_sources(self):
        source = Path(__file__).resolve().parents[1]
        for path in ("release/behavior-eval-policy.json", "release/behavior-eval-receipt-v1.schema.json",
                     "scripts/behavior_eval_receipts.py", "scripts/behavior_eval_corpora.py",
                     "scripts/behavior_eval_inventory.py"):
            self.write(path, (source / path).read_text())

    def ordinary_corpora_with_phase_two_source(self):
        self.current_corpus()
        self.processing_sources()
        writing = json.loads((self.repo / "plugins/example/skills/writing/evals/evals.json").read_text())
        writing["skill_name"] = "editing"
        self.write("plugins/example/skills/editing/evals/evals.json", writing)
        self.write("plugins/example/skills/editing/evals/trigger-evals.json", [
            {"query": "Edit the note.", "should_trigger": True},
            {"query": "What time is it?", "should_trigger": False}])
        base = self.commit("ordinary corpora")
        self.write("evals/control.json", {"skills": []})
        document = {"semantic_definition": {"path": "evals/control.json", "sha256": hashlib.sha256(
            (self.repo / "evals/control.json").read_bytes()).hexdigest()}, "skills": [
                {"id": "example:" + name, "cold_start": "Select " + name,
                 "explicit": "Use " + name, "supplemental": {"positive": "Try " + name,
                    "positive_expected_skills": [name], "negative": "Use the neighboring skill.",
                    "negative_expected_skills": ["editing" if name == "writing" else "writing"]}}
                for name in ("writing", "editing")]}
        self.write("evals/skill-routing-matrix.json", document)
        return base, document

    def test_phase_two_scope_preserves_records_without_ordinary_denominator_or_selection(self):
        base, document = self.ordinary_corpora_with_phase_two_source()
        document["semantic_definition"]["sha256"] = "0" * 64
        document["skills"].append({"id": "future:unknown", "cold_start": "Future request.", "explicit": "Future skill."})
        self.write("evals/skill-routing-matrix.json", document)
        candidate = self.commit("separate production routing inventory")
        discovered = inventory.discover(self.repo, candidate)
        matrix = discovered["documents"]["evals/skill-routing-matrix.json"]
        self.assertEqual(matrix["raw"], document)
        self.assertEqual(matrix["scope"], "production-release")
        self.assertEqual(len(matrix["records"]), 10)
        for name in ("writing", "editing"):
            described = inventory.descriptor(self.repo, candidate, "example/" + name)
            self.assertEqual(described["status"], "ready", described["diagnostics"])
            self.assertEqual(len(described["cases"]), 1)
            self.assertEqual(len(described["triggers"]), 2)
            self.assertTrue(all("should_trigger" in trigger for trigger in described["triggers"]))
            self.assertTrue(all(row["source"] != "evals/skill-routing-matrix.json"
                                for row in described["descriptor"]["case_selection"]))
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["status"], "complete", compared)
        self.assertEqual(compared["affected_skills"], [])
        self.assertTrue(any(row["code"] == "unknown-owner" and row.get("scope") == "production-release"
                            for row in compared["inventory_diagnostics"]["candidate"]))
        self.assertEqual(inventory.check(self.repo, base, candidate, "release/receipts")["status"], "not-required")

    def test_check_landed_accepts_a_complete_context_with_no_selected_consumers(self):
        self.write("README.md", "An unrelated landing change.\n")
        candidate = self.commit("unrelated landing change")
        context = {
            "contract": "provingkit.receipt-correspondence/v1",
            "original_base": self.base,
            "reviewed_head": self.base,
            "reviewed_target": self.base,
            "operation": "rebase",
            "consumer_revision": self.base,
            "procedure_revision": self.base,
            "receipt_root": "release/receipts",
            "receipts": {},
        }
        landing = {
            "contract": "provingkit.receipt-correspondence/v1",
            "context_sha256": inventory.core.document_digest(context),
            "operation": "rebase",
            "reviewed_head": self.base,
            "target_before": self.base,
            "candidate_revision": candidate,
        }

        result = inventory.check_landed(self.repo, context=context, landing=landing)

        self.assertEqual(result["status"], "not-required")
        self.assertEqual(result["coverage_basis"], "complete-inventory")
        self.assertEqual(result["selection_complete"], True)

    def test_check_landed_does_not_allow_the_reviewed_binding_set_to_narrow_selection(self):
        self.write("plugins/example/skills/writing/SKILL.md", "A changed writing skill.\n")
        reviewed = self.commit("reviewed skill change")
        self.write("README.md", "An unrelated landing change.\n")
        candidate = self.commit("land reviewed change")
        context = {
            "contract": "provingkit.receipt-correspondence/v1",
            "original_base": self.base,
            "reviewed_head": reviewed,
            "reviewed_target": self.base,
            "operation": "rebase",
            "consumer_revision": self.base,
            "procedure_revision": self.base,
            "receipt_root": "release/receipts",
            "receipts": {},
        }
        landing = {
            "contract": "provingkit.receipt-correspondence/v1",
            "context_sha256": inventory.core.document_digest(context),
            "operation": "rebase",
            "reviewed_head": reviewed,
            "target_before": self.base,
            "candidate_revision": candidate,
        }

        result = inventory.check_landed(self.repo, context=context, landing=landing)

        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["selection_complete"])
        self.assertEqual(result["reason_code"], "selection-changed")
        self.assertEqual([row["skill"] for row in result["skills"]], ["example/writing"])
        self.assertEqual(result["skills"][0]["status"], "fail")

    def test_reviewed_consumer_adoption_requires_its_phase_two_coordinate_without_changing_neighbors(self):
        _, document = self.ordinary_corpora_with_phase_two_source()
        base = self.commit("retained separate routing scope")
        path = "evals/skill-routing-matrix.json"
        semantic = {"source": {"path": path, "sha256": hashlib.sha256((self.repo / path).read_bytes()).hexdigest()},
            "pointer": "/skills/0/cold_start", "owners": ["example/writing"], "role": "current-corpus",
            "behavior_inputs": [], "dependencies": []}
        entry = {**semantic, "status": "accepted", "review": {"decision": "accepted", "reference": "constructed-scope-adoption",
            "mapping_sha256": inventory.core.document_digest(semantic)}}
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [entry]})
        adopted = self.commit("explicit ordinary consumer requirement")
        writer = inventory.descriptor(self.repo, adopted, "example/writing")
        editor = inventory.descriptor(self.repo, adopted, "example/editing")
        self.assertEqual(writer["status"], "ready", writer["diagnostics"])
        self.assertEqual(len(writer["triggers"]), 3)
        self.assertEqual(len(editor["triggers"]), 2)
        self.assertIn({"source": path, "pointer": "/skills/0/cold_start"}, writer["descriptor"]["case_selection"])
        self.assertEqual(inventory.compare(self.repo, base, adopted)["affected_skills"], ["example/writing"])
        with self.assertRaisesRegex(inventory.core.ReceiptError, "trigger coverage"):
            self.prepared_receipt(adopted)
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": []})
        removed = self.commit("remove explicit ordinary requirement")
        self.assertEqual(inventory.compare(self.repo, adopted, removed)["affected_skills"], ["example/writing"])
        self.assertEqual(len(inventory.descriptor(self.repo, removed, "example/writing")["triggers"]), 2)

    def test_production_scope_precedes_scenario_ownership_and_runtime_effects(self):
        self.ordinary_corpora_with_phase_two_source()
        source = "plugins/example/skills/editing/evals/evals.json"
        case = json.loads((self.repo / source).read_text())
        case["evals"][0]["name"] = "editor-case"
        self.write(source, case)
        base = self.commit("ordinary corpora and separate routing source")
        path = "evals/skill-routing-matrix.json"
        self.write(path, {"skills": [{"id": "example:writing", "companions": ["example:missing"],
            "scenario": {"kind": "skill-evals", "source": source, "selector": "editor-case", "id": 0}}],
            "runtime_dependencies": {"example:writing": ["support/missing-runtime.md"]}})
        candidate = self.commit("separate production scenario source")
        observed = inventory.discover(self.repo, candidate)
        writer = observed["skills"]["example/writing"]
        self.assertNotIn(path, writer["behavior_inputs"])
        self.assertNotIn(source, writer["behavior_inputs"])
        self.assertFalse(writer["diagnostics"])
        described = inventory.descriptor(self.repo, candidate, "example/writing")
        self.assertEqual(described["status"], "ready", described["diagnostics"])
        self.assertEqual(len(described["cases"]), 1)
        self.assertEqual(observed["documents"][path]["scope"], "production-release")
        self.assertEqual(len(observed["documents"][path]["records"]), 1)
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["status"], "complete", compared)
        self.assertEqual(compared["affected_skills"], [])
        retained = [row for row in compared["inventory_diagnostics"]["candidate"]
                    if row["code"] in ("runtime-input-missing", "companion-unresolved")]
        self.assertEqual(len(retained), 2)
        self.assertTrue(all(row["scope"] == "production-release" and row["ordinary_owners"] == [] for row in retained))

    def test_production_expectation_mappings_do_not_select_ordinary_consumers(self):
        self.ordinary_corpora_with_phase_two_source()
        path = "evals/skill-routing-matrix.json"
        self.write(path, {"skill_name": "example:writing", "evals": [
            {"id": "release", "prompt": "Release case.", "expectations": ["Release expectation."]}]})
        base = self.commit("separate production application source")
        entry = {"source": {"path": path, "sha256": hashlib.sha256((self.repo / path).read_bytes()).hexdigest()},
            "pointer": "/evals/0/expectations/0", "original": "Release expectation.",
            "id": "release-check", "severity": "safety", "status": "accepted"}
        entry["review"] = {"decision": "accepted", "reference": "constructed-release-expectation",
            "mapping_sha256": inventory.corpora.mapping_digest(entry)}
        self.write(inventory.EXPECTATION_MAP, {"schema_version": 1, "entries": [entry]})
        candidate = self.commit("review production expectation")
        described = inventory.descriptor(self.repo, candidate, "example/writing")
        self.assertEqual(described["status"], "ready", described["diagnostics"])
        self.assertEqual(len(described["cases"]), 1)
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["affected_skills"], [])
        self.assertEqual(compared["status"], "complete", compared)

    def test_malformed_source_links_are_diagnostics_in_their_declared_scope(self):
        self.ordinary_corpora_with_phase_two_source()
        scenario = {"skills": [{"id": "example:writing", "companions": [], "scenario": {
            "kind": "skill-evals", "source": "plugins/example/skills/writing/evals/evals.json", "selector": 0}}],
            "runtime_dependencies": {}}
        routing = {"semantic_definition": {"path": "evals/control.json"}, "skills": [
            {"id": "example:writing", "cold_start": "Write.", "explicit": "$writing"}]}
        malformed = []
        for value in ({}, {"path": []}, {"path": None}, {"path": 3}, {"path": ""}):
            malformed.append({**routing, "semantic_definition": value})
        for value in ([], None, 3, "runtime", {"example:writing": None},
                      {"example:writing": 3}, {"example:writing": [3]}, {"example:writing": [""]}):
            malformed.append({**scenario, "runtime_dependencies": value})
        for field, value in (("id", 3), ("id", None), ("id", ""), ("companions", None),
                             ("companions", 3), ("companions", [3]), ("companions", [""])):
            malformed.append({**scenario, "skills": [{**scenario["skills"][0], field: value}]})
        for field, value in (("source", []), ("source", None), ("kind", []), ("kind", None)):
            malformed.append({**scenario, "skills": [{**scenario["skills"][0], "scenario": {
                **scenario["skills"][0]["scenario"], field: value}}]})
        base = self.commit("ordinary source and separate routing")
        for path, expected in (("evals/ordinary-malformed.json", "unsupported"),
                               ("evals/skill-routing-matrix.json", "complete")):
            for index, document in enumerate(malformed):
                with self.subTest(path=path, shape=index):
                    self.write(path, document)
                    candidate = self.commit("malformed source declaration")
                    compared = inventory.compare(self.repo, base, candidate)
                    self.assertEqual(compared["status"], expected, compared)
                    observed = inventory.discover(self.repo, candidate)["documents"][path]
                    self.assertEqual(observed["raw"], document)
                    self.assertIn("malformed-source", [row["code"] for row in observed["diagnostics"]])
                    if expected == "complete":
                        self.assertEqual(compared["affected_skills"], [])
                        self.assertTrue(all(row["scope"] == "production-release" for row in observed["diagnostics"]))
                        described = inventory.descriptor(self.repo, candidate, "example/writing")
                        self.assertEqual(described["status"], "ready", described["diagnostics"])
            (self.repo / path).unlink()
            self.commit("remove malformed source")

    def test_prepare_freezes_the_authoritative_normalized_descriptor(self):
        self.current_corpus()
        self.processing_sources()
        revision = self.commit("prepared source")
        snapshot = inventory.prepare(self.repo, revision, "example/writing")
        self.assertEqual(snapshot["candidate_revision"], revision)
        self.assertEqual(snapshot["skill"], inventory.descriptor(self.repo, revision, "example/writing")["descriptor"])
        self.assertIn(inventory.INPUT_MAP, snapshot["inputs"])
        self.assertIn(inventory.EXPECTATION_MAP, snapshot["inputs"])
        self.assertIn('"id":0', next(iter(inventory.core.corpus(self.repo, snapshot)[0])))

    def test_nonregular_phase_two_source_keeps_its_separate_scope(self):
        base, _ = self.ordinary_corpora_with_phase_two_source()
        path = "evals/skill-routing-matrix.json"
        (self.repo / path).unlink()
        (self.repo / path).symlink_to("control.json")
        candidate = self.commit("nonregular separate routing source")
        observed = inventory.discover(self.repo, candidate)
        self.assertEqual(observed["documents"][path]["scope"], "production-release")
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["status"], "complete", compared)
        self.assertEqual(compared["affected_skills"], [])
        self.assertTrue(any(row["code"] == "corpus-unavailable" and row["scope"] == "production-release"
                            for row in compared["inventory_diagnostics"]["candidate"]))
        self.assertEqual(inventory.check(self.repo, base, candidate, "release/receipts")["status"], "not-required")

    def test_adopted_consumer_inherits_document_and_original_owner_references(self):
        _, document = self.ordinary_corpora_with_phase_two_source()
        path = "evals/skill-routing-matrix.json"
        document["skills"] = [document["skills"][1]]
        document["semantic_definition"]["path"] = "evals/missing-semantic.json"
        document["existing_trigger_sources"] = [
            {"path": "evals/missing-editing.json", "skill": "example:editing"},
            {"path": "evals/unrelated-writing.json", "skill": "example:writing"}]
        self.write(path, document)
        semantic = {"source": {"path": path, "sha256": hashlib.sha256((self.repo / path).read_bytes()).hexdigest()},
            "pointer": "/skills/0/cold_start", "owners": ["example/writing"], "role": "current-corpus",
            "behavior_inputs": [], "dependencies": []}
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [{**semantic, "status": "accepted",
            "review": {"decision": "accepted", "reference": "constructed-adoption",
                "mapping_sha256": inventory.core.document_digest(semantic)}}]})
        candidate = self.commit("cross-consumer routing adoption")
        described = inventory.descriptor(self.repo, candidate, "example/writing")
        self.assertEqual(described["status"], "unresolved", described)
        observed = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        unavailable = {row["path"] for row in observed["diagnostics"] if row["code"] == "input-unavailable"}
        self.assertEqual(unavailable, {"evals/missing-semantic.json", "evals/missing-editing.json"})
        self.assertNotIn("evals/unrelated-writing.json", observed["behavior_inputs"])
        self.assertEqual(inventory.descriptor(self.repo, candidate, "example/editing")["status"], "ready")

    def test_current_corpus_mapping_must_select_an_original_case_coordinate(self):
        self.ordinary_corpora_with_phase_two_source()
        path = "evals/skill-routing-matrix.json"
        semantic = {"source": {"path": path, "sha256": hashlib.sha256((self.repo / path).read_bytes()).hexdigest()},
            "pointer": "/skills/0", "owners": ["example/writing"], "role": "current-corpus",
            "behavior_inputs": [], "dependencies": []}
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [{**semantic, "status": "accepted",
            "review": {"decision": "accepted", "reference": "constructed-adoption",
                "mapping_sha256": inventory.core.document_digest(semantic)}}]})
        candidate = self.commit("unmatched ordinary requirement")
        described = inventory.descriptor(self.repo, candidate, "example/writing")
        self.assertEqual(described["status"], "unresolved", described)
        self.assertTrue(any(row["code"] == "corpus-coordinate-unresolved" and row["pointer"] == "/skills/0"
                            for row in described["diagnostics"]))
        self.assertEqual(inventory.descriptor(self.repo, candidate, "example/editing")["status"], "ready")

    def test_compact_comparison_preserves_consumer_diagnostics_by_side(self):
        self.current_corpus()
        base = self.commit("ordinary inputs")
        self.write("plugins/example/skills/writing/SKILL.md", "Read [required](missing.md).\n")
        candidate = self.commit("missing declared behavior input")
        compared = inventory.compare(self.repo, base, candidate)
        expected = [{**row, "skill": "example/writing"} for row in
                    inventory.discover(self.repo, candidate)["skills"]["example/writing"]["diagnostics"]]
        self.assertTrue(expected)
        self.assertEqual(compared["affected_skills"], ["example/writing"])
        self.assertEqual(compared["inventory_diagnostics"]["candidate"], expected)
        self.assertEqual(compared["inventory_diagnostics"]["base"], [])
        checked = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual(checked["status"], "fail")
        self.assertEqual(checked["inventory_diagnostics"], compared["inventory_diagnostics"])

    def second_member(self):
        self.write(inventory.DEFINITION, {"membership": {"members": [
            {"id": member, "content_identity": {
                "path": f"release/plugin-content-locks/{member}.json"}}
            for member in ("example", "second")]}})
        self.write("release/plugin-content-locks/second.json", {})
        self.write("plugins/second/topology.json", {"skills": {"reviewing": {"calls": []}}})
        for suffix in ("SKILL.md", "evals/evals.json", "evals/trigger-evals.json"):
            original = (self.repo / f"plugins/example/skills/writing/{suffix}").read_text()
            self.write(f"plugins/second/skills/reviewing/{suffix}", original.replace("writing", "reviewing"))

    def test_member_check_preserves_full_selection_but_only_requires_own_receipts(self):
        self.current_corpus()
        self.second_member()
        self.processing_sources()
        base = self.commit("two member corpora")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        self.write("plugins/second/skills/reviewing/SKILL.md", "Review accurately.\n")
        source = self.commit("both members change")
        self.write("release/receipts/example/writing.json", self.prepared_receipt(source))
        candidate = self.commit("only example receipt")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")

        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["member"], "example")
        self.assertEqual(result["affected_skills"], ["example/writing", "second/reviewing"])
        self.assertEqual(result["checked_skills"], ["example/writing"])
        self.assertEqual([row["skill"] for row in result["skills"]], ["example/writing"])
        self.assertEqual(result["coverage_basis"]["receipt_scope"], "selected-member")
        compared = inventory.compare(self.repo, base, candidate)
        for field in ("affected_skills", "changed_paths", "selection_complete", "causes", "unsupported",
                      "inventory_diagnostics", "inventory_summary"):
            self.assertEqual(result[field], compared[field])
        self.assertEqual(inventory.check(self.repo, base, candidate, "release/receipts")["status"], "fail")

    def test_member_check_rejects_identities_outside_both_committed_slates(self):
        for member in ("exam", "example/writing", "second", "", None, ["example"]):
            with self.subTest(member=member):
                with self.assertRaisesRegex(inventory.InventoryError, "member.*committed.*Slate"):
                    inventory.check_member(self.repo, self.base, self.base, "release/receipts", member)

    def test_member_check_accepts_new_slate_member_and_requires_its_selected_receipt(self):
        self.current_corpus()
        base = self.commit("one member corpus")
        self.second_member()
        candidate = self.commit("add second member")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "second")

        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["checked_skills"], ["second/reviewing"])
        self.assertIn("committed regular input is unavailable", result["skills"][0]["reason"])

    def test_member_check_recognizes_slate_member_without_a_skill_prefix(self):
        self.current_corpus()
        self.second_member()
        self.commit("two member corpora")
        self.write("plugins/second/topology.json", {"skills": {}})
        self.git("rm", "-r", "plugins/second/skills")
        candidate = self.commit("declared member with empty roster")

        result = inventory.check_member(self.repo, candidate, candidate, "release/receipts", "second")

        self.assertEqual(result["status"], "not-required", result)
        self.assertEqual(result["checked_skills"], [])
        self.assertEqual(result["member"], "second")

    def test_member_check_unknown_ownership_fails_every_member_without_narrowing_diagnostics(self):
        self.current_corpus()
        self.second_member()
        base = self.commit("two member corpora")
        self.write("evals/unknown.json", {"skill_name": "missing", "evals": [
            {"id": 0, "prompt": "Unknown owner.", "expectations": []}]})
        candidate = self.commit("unknown ordinary owner")
        compared = inventory.compare(self.repo, base, candidate)
        for member in ("example", "second"):
            with self.subTest(member=member):
                result = inventory.check_member(self.repo, base, candidate, "release/receipts", member)
                self.assertEqual(result["status"], "fail", result)
                self.assertFalse(result["selection_complete"])
                self.assertEqual(result["checked_skills"], [])
                self.assertEqual(result["skills"], [])
                self.assertTrue(result["unsupported"])
                self.assertEqual(result["unsupported"], compared["unsupported"])
                self.assertEqual(result["inventory_diagnostics"], compared["inventory_diagnostics"])

    def test_member_check_incomplete_other_roster_cannot_become_not_required(self):
        self.current_corpus()
        self.second_member()
        base = self.commit("two member corpora")
        self.git("rm", "plugins/second/skills/reviewing/SKILL.md")
        candidate = self.commit("incomplete other roster")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")

        self.assertEqual(result["status"], "fail", result)
        self.assertFalse(result["selection_complete"])
        self.assertEqual(result["checked_skills"], [])
        self.assertTrue(any(row.get("kind") == "roster-mismatch"
                            for row in result["inventory_diagnostics"]["candidate"]))

    def test_member_check_transferred_input_keeps_old_and_new_consumers(self):
        self.current_corpus()
        self.second_member()
        self.write("evals/example/shared.json", {"cases": [{"id": "shared"}]})
        self.write("evals/example/shared.md", "Shared input.\n")
        self.write(inventory.INPUT_MAP, {"schema_version": 1,
            "entries": [self.accepted_input(["example/writing"])]})
        base = self.commit("original input owner")
        self.write(inventory.INPUT_MAP, {"schema_version": 1,
            "entries": [self.accepted_input(["second/reviewing"])]})
        candidate = self.commit("transferred input owner")
        for member, skill in (("example", "writing"), ("second", "reviewing")):
            with self.subTest(member=member):
                result = inventory.check_member(self.repo, base, candidate, "release/receipts", member)
                self.assertEqual(result["affected_skills"], ["example/writing", "second/reviewing"])
                self.assertEqual(result["checked_skills"], [f"{member}/{skill}"])
                self.assertEqual([row["skill"] for row in result["skills"]], [f"{member}/{skill}"])
                self.assertEqual(result["status"], "fail")
                self.assertTrue(any(row["kind"] == "operative-mapping-change"
                                    for row in result["causes"][f"{member}/{skill}"]))

    def test_member_check_removed_member_keeps_its_selected_skill_failure(self):
        self.current_corpus()
        self.second_member()
        base = self.commit("two member corpora")
        self.write(inventory.DEFINITION, {"membership": {"members": [
            {"id": "example", "content_identity": {
                "path": "release/plugin-content-locks/example.json"}}]}})
        self.git("rm", "-r", "plugins/second")
        candidate = self.commit("remove second member")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "second")

        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["checked_skills"], ["second/reviewing"])
        self.assertEqual(result["skills"][0]["skill"], "second/reviewing")
        self.assertEqual(result["skills"][0]["status"], "fail")
        self.assertIn({"code": "removed-or-renamed-skill", "skill": "second/reviewing"}, result["unsupported"])
        self.assertEqual(result["skills"][0]["diagnostics"][0]["code"], "unknown-skill")

    def test_member_check_ignores_other_threshold_failures_and_preserves_own_failure(self):
        self.current_corpus()
        self.second_member()
        self.processing_sources()
        base = self.commit("two member corpora")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        self.write("plugins/second/skills/reviewing/SKILL.md", "Review accurately.\n")
        source = self.commit("both members change")
        self.write("release/receipts/example/writing.json", self.prepared_receipt(source))
        self.write("release/receipts/second/reviewing.json",
                   self.prepared_receipt(source, "second/reviewing", failed_repetitions=(2, 3)))
        candidate = self.commit("passing and failing receipts")

        passing = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")
        failing = inventory.check_member(self.repo, base, candidate, "release/receipts", "second")
        complete = inventory.check(self.repo, base, candidate, "release/receipts")

        self.assertEqual(passing["status"], "pass", passing)
        self.assertEqual(failing["status"], "fail", failing)
        self.assertEqual(failing["skills"][0]["reason"], "threshold failed")
        self.assertEqual(complete["skills"], passing["skills"] + failing["skills"])
        self.assertNotIn("member", complete)
        self.assertNotIn("checked_skills", complete)
        self.assertEqual(complete["coverage_basis"], {
            "selection": "committed-inventory-comparison",
            "core_check": "candidate-as-both-revisions-with-explicit-selected-skill",
            "freshness": "evaluated-source-to-containing-commit"})

    def test_member_check_uses_committed_receipt_bytes_and_reports_missing_committed_receipt(self):
        self.current_corpus()
        self.processing_sources()
        base = self.commit("initial corpus")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        source = self.commit("evaluated behavior")
        receipt = self.prepared_receipt(source)
        path = "release/receipts/example/writing.json"
        raw = json.dumps(receipt, indent=4) + "\n"
        self.write(path, raw)
        candidate = self.commit("committed receipt")
        self.write(path, "Uncommitted invalid replacement.")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")
        missing = inventory.check_member(self.repo, base, source, "release/receipts", "example")

        self.assertEqual(result["status"], "pass", result)
        row = result["skills"][0]
        self.assertEqual(row["evaluated_revision"], source)
        self.assertEqual(row["receipt_raw_sha256"], hashlib.sha256(raw.encode()).hexdigest())
        self.assertEqual(row["receipt_sha256"], inventory.core.document_digest(receipt))
        self.assertEqual(row["receipt_source"]["path"], path)
        self.assertEqual(missing["status"], "fail")
        self.assertIn("committed regular input is unavailable", missing["skills"][0]["reason"])

    def test_member_check_preserves_stale_source_failure(self):
        self.current_corpus()
        self.processing_sources()
        base = self.commit("initial corpus")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        source = self.commit("evaluated behavior")
        self.write("release/receipts/example/writing.json", self.prepared_receipt(source))
        self.write("plugins/example/skills/writing/SKILL.md", "Write with different behavior.\n")
        candidate = self.commit("source changes after evaluation")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")

        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["skills"][0]["reason"], "stale evaluated input closure")

    def test_member_check_keeps_waiver_pending(self):
        self.current_corpus()
        self.processing_sources()
        base = self.commit("initial corpus")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        source = self.commit("evaluated behavior")
        receipt = self.prepared_receipt(source)
        waiver = {key: receipt[key] for key in (
            "schema_version", "candidate_revision", "snapshot", "attestation")}
        waiver.update(kind="waiver", reason="Constructed exception awaiting verification.",
            operator_decision={"issued_by": "operator", "decision_sha256": "a" * 64},
            expiry={"event": "next-release", "after_release": "test-release-1"})
        self.write("release/receipts/example/writing.json", waiver)
        candidate = self.commit("pending waiver")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")

        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["skills"][0]["status"], "waiver-pending")
        self.assertFalse(result["skills"][0]["operator_authority_verified"])
        self.assertFalse(result["skills"][0]["expiry_verified"])

    def test_member_check_noop_does_not_claim_other_selected_receipts_pass(self):
        self.current_corpus()
        self.second_member()
        base = self.commit("two member corpora")
        self.write("plugins/second/skills/reviewing/SKILL.md", "Review accurately.\n")
        candidate = self.commit("only second member changes")

        result = inventory.check_member(self.repo, base, candidate, "release/receipts", "example")

        self.assertEqual(result["status"], "not-required", result)
        self.assertEqual(result["affected_skills"], ["second/reviewing"])
        self.assertEqual(result["checked_skills"], [])
        self.assertEqual(result["skills"], [])
        self.assertTrue(result["selection_complete"])
        self.assertEqual(result["member"], "example")
        self.assertEqual(result["coverage_basis"]["receipt_scope"], "selected-member")
        self.assertEqual(inventory.check(self.repo, base, candidate, "release/receipts")["status"], "fail")

    def prepared_receipt(self, revision, skill="example/writing", *, failed_repetitions=(3,)):
        snapshot = inventory.prepare(self.repo, revision, skill)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        private = Path(temporary.name)
        plugin, name = skill.split("/")
        prefix = f"plugins/{plugin}/skills/{name}/evals"
        coordinate = {"source": f"{prefix}/evals.json", "pointer": "/evals/0", "id": 0}
        snapshot_hash = inventory.core.document_digest(snapshot)
        runs = []
        for repetition in (1, 2, 3):
            output = json.dumps({"snapshot_sha256": snapshot_hash, "case_id": coordinate,
                "repetition": repetition, "model_id": "test-executor", "response": "Constructed answer."}).encode()
            (private / f"output-{repetition}.json").write_bytes(output)
            (private / f"grade-{repetition}.json").write_text(json.dumps({
                "snapshot_sha256": snapshot_hash, "case_id": coordinate, "repetition": repetition,
                "model_id": "test-grader", "executor_output_sha256": hashlib.sha256(output).hexdigest(),
                "expectations": [{"id": "keep", "passed": repetition not in failed_repetitions}]}))
            runs.append({"case_id": coordinate, "repetition": repetition,
                         "executor_output": f"output-{repetition}.json", "grading": f"grade-{repetition}.json"})
        triggers = []
        for index, triggered in enumerate((True, False)):
            trigger = {"source": f"{prefix}/trigger-evals.json", "pointer": f"/{index}", "id": None}
            (private / f"trigger-{index}.json").write_text(json.dumps({
                "snapshot_sha256": snapshot_hash, "case_id": trigger, "model_id": "test-executor",
                "observation_kind": "recorded-invocation", "triggered": triggered}))
            triggers.append({"case_id": trigger, "observation": f"trigger-{index}.json"})
        results = private / "results.json"
        results.write_text(json.dumps({"schema_version": 1, "snapshot_sha256": snapshot_hash,
            "executor_model_id": "test-executor", "grader_model_id": "test-grader", "runs": runs, "triggers": triggers}))
        return inventory.core.produce(self.repo, snapshot, results)

    def test_committed_check_reads_containing_commit_bytes_and_reports_both_receipt_identities(self):
        self.current_corpus()
        self.processing_sources()
        base = self.commit("initial corpus")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        source = self.commit("evaluated behavior")
        receipt = self.prepared_receipt(source)
        path = "release/receipts/example/writing.json"
        raw = json.dumps(receipt, indent=4) + "\n"
        self.write(path, raw)
        containing = self.commit("receipt containing commit")
        self.write(path, "Uncommitted invalid replacement.")
        result = inventory.check(self.repo, base, containing, "release/receipts")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["affected_skills"], ["example/writing"])
        row = result["skills"][0]
        self.assertEqual(row["evaluated_revision"], source)
        self.assertEqual(row["receipt_raw_sha256"], hashlib.sha256(raw.encode()).hexdigest())
        self.assertEqual(row["receipt_sha256"], inventory.core.document_digest(receipt))
        self.assertEqual(row["receipt_source"]["path"], path)
        missing = inventory.check(self.repo, base, source, "release/receipts")
        self.assertEqual(missing["status"], "fail")
        self.assertIn("committed regular input is unavailable", missing["skills"][0]["reason"])

    def retained_original(self, source):
        """Record three constructed executions and both discovery observations at one commit."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        private = Path(temporary.name)
        corpus_path = "plugins/example/skills/writing/evals/evals.json"
        trigger_path = "plugins/example/skills/writing/evals/trigger-evals.json"
        runtime = "plugins/example/skills/writing/SKILL.md"
        case = json.loads((self.repo / corpus_path).read_text())["evals"][0]
        queries = json.loads((self.repo / trigger_path).read_text())
        original = {"runs": [{"revision": source, "corpus": hashlib.sha256((self.repo / corpus_path).read_bytes()).hexdigest(),
            "native_agent": f"constructed-execution-{repetition}", "case_id": 0, "repetition": repetition,
            "prompt": case["prompt"], "runtime": (self.repo / runtime).read_text(), "response": "Original answer.",
            "executor": "test-executor", "grader": "test-grader", "rubric": case["expectations"],
            "grades": [{"id": "keep", "passed": repetition != 3}]} for repetition in (1, 2, 3)],
            "triggers": [{"query": row["query"], "triggered": row["should_trigger"],
                "entrypoint": (self.repo / runtime).read_text(), "model": "test-executor"} for row in queries]}
        (private / "original.json").write_text(json.dumps(original))
        return private

    def reconciliation_manifest(self, private, plugin="example"):
        """Name the retained files by the paths that the source under reconciliation gives them."""
        raw = (private / "original.json").read_bytes()
        folder = f"plugins/{plugin}/skills/writing"
        corpus_path, trigger_path = f"{folder}/evals/evals.json", f"{folder}/evals/trigger-evals.json"
        runtime = f"{folder}/SKILL.md"
        def reference(pointer):
            return {"path": "original.json", "sha256": hashlib.sha256(raw).hexdigest(), "format": "json", "pointer": pointer}
        runs = []
        for index in range(3):
            prefix = f"/runs/{index}"
            runs.append({"case_id": {"source": corpus_path, "pointer": "/evals/0", "id": 0}, "repetition": index+1,
                "execution_record": reference(prefix), "original_revision": reference(prefix+"/revision"),
                "original_corpus_sha256": reference(prefix+"/corpus"), "prompt": reference(prefix+"/prompt"),
                "response": reference(prefix+"/response"), "grading_record": reference(prefix+"/grades"),
                "original_expectations": reference(prefix+"/rubric"), "grades": reference(prefix+"/grades"),
                "inputs": {runtime: {"representation": "utf8", "value": reference(prefix+"/runtime")}},
                "executor_model": {"basis": "configured", "value": reference(prefix+"/executor")},
                "grader_model": {"basis": "configured", "value": reference(prefix+"/grader")},
                "graded_response": {"representation": "utf8", "value": reference(prefix+"/response")},
                "rubric": {"representation": "expectations", "value": reference(prefix+"/rubric")},
                "previous_grading": [], "adjudication": None})
        triggers = [{"case_id": {"source": trigger_path, "pointer": f"/{index}", "id": None},
            "observation_kind": "recorded-invocation", "record": reference(f"/triggers/{index}"),
            "model": {"basis": "configured", "value": reference(f"/triggers/{index}/model")},
            "query": reference(f"/triggers/{index}/query"), "triggered": reference(f"/triggers/{index}/triggered"),
            "entrypoint": {"representation": "utf8", "value": reference(f"/triggers/{index}/entrypoint")},
            "limits": ["Constructed local records."]} for index in range(2)]
        results = private / "results.json"
        results.write_text(json.dumps({"schema_version": 1, "method": "reconciled-after-run",
            "executor_model_id": "test-executor", "grader_model_id": "test-grader", "runtime_inputs": [runtime],
            "runtime_inputs_complete": True, "runs": runs, "triggers": triggers}))
        return results

    def test_reconcile_uses_all_authoritative_coordinates_and_preserves_original_records(self):
        self.current_corpus()
        self.processing_sources()
        source = self.commit("retained source")
        private = self.retained_original(source)
        raw = (private / "original.json").read_bytes()
        results = self.reconciliation_manifest(private)
        receipt = inventory.reconcile(self.repo, source, "example/writing", results, source)
        self.assertEqual(receipt["method"], "reconciled-after-run")
        self.assertEqual(receipt["runs"][0]["case_id"]["id"], 0)
        self.assertIsNone(receipt["triggers"][0]["case_id"]["id"])
        self.assertEqual(receipt["runs"][2]["expectations"], [{"id": "keep", "severity": "quality", "passed": False}])
        self.assertEqual((private / "original.json").read_bytes(), raw)

    def test_new_mapping_to_unknown_consumer_fails_even_when_corpus_bytes_are_unchanged(self):
        self.write("evals/example/shared.json", {"cases": [{"id": "shared"}]})
        self.write("evals/example/shared.md", "Shared input.\n")
        base = self.commit("unowned original input")
        self.write(inventory.INPUT_MAP, {"schema_version": 1,
            "entries": [self.accepted_input(["example/missing"])]})
        candidate = self.commit("unknown proposed consumer accepted")
        result = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["selection_complete"])
        self.assertIn("unknown-owner", [row["code"] for row in result["unsupported"]])

    def test_cli_exposes_authoritative_descriptor_preparation_and_committed_check(self):
        self.current_corpus()
        self.processing_sources()
        revision = self.commit("CLI source")
        script = Path(inventory.__file__)
        def invoke(*args):
            return subprocess.run([sys.executable, str(script), "--repository", str(self.repo), *args],
                                  capture_output=True, text=True)
        described = invoke("descriptor", "--revision", revision, "--skill", "example/writing")
        self.assertEqual(described.returncode, 0, described.stderr)
        self.assertEqual(json.loads(described.stdout)["status"], "ready")
        prepared = invoke("prepare", "--revision", revision, "--skill", "example/writing")
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        self.assertEqual(json.loads(prepared.stdout)["skill"]["corpus_format"], "provingkit-v1")
        checked = invoke("check", "--base", revision, "--candidate", revision, "--receipt-root", "release/receipts")
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["status"], "not-required")
        invalid = invoke("check", "--base", revision, "--candidate", revision, "--receipt-root", "release/../receipts")
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("normalized repository-relative path", json.loads(invalid.stdout)["message"])

    def test_map_metadata_and_proposals_remain_noop_even_when_declared_as_an_input(self):
        self.current_corpus()
        self.write("evals/example/shared.json", {"scenarios": [{"id": "shared", "prompt": "Write.",
            "expectations": [{"id": "keep", "text": "Keep.", "severity": "quality"}]}]})
        entry = self.accepted_input(["example/writing"])
        entry["pointer"] = "/scenarios/0"
        entry["behavior_inputs"] = [inventory.INPUT_MAP]
        entry["review"]["mapping_sha256"] = inventory.core.document_digest({
            key: entry[key] for key in inventory.INPUT_MAPPING_FIELDS})
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [entry]})
        base = self.commit("operative owner decision")
        entry["rationale"] = "Only the explanation changed."
        proposal = {**entry, "owners": ["example/editing"], "status": "proposed"}
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [entry, proposal]})
        candidate = self.commit("metadata and unaccepted proposal")
        result = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual(result["status"], "not-required", result)
        self.assertEqual(result["affected_skills"], [])

    def test_catalog_rejects_duplicate_names_and_incomplete_rosters(self):
        self.current_corpus()
        self.write("release/provingkit/definition-v1.json", {"membership": {"members": [
            {"id": plugin, "content_identity": {"path": "release/plugin-content-locks/example.json"}}
            for plugin in ("example", "second")]}})
        self.write("plugins/second/topology.json", {"skills": {"writing": {}}})
        self.write("plugins/second/skills/writing/SKILL.md", "---\nname: writing\ndescription: Another writer.\n---\nWrite.\n")
        duplicate = self.commit("ambiguous unqualified name")
        with self.assertRaisesRegex(inventory.InventoryError, "duplicate unqualified"):
            inventory.canonical_catalog(self.repo, duplicate)
        self.git("rm", "plugins/second/skills/writing/SKILL.md")
        incomplete = self.commit("missing declared entrypoint")
        with self.assertRaisesRegex(inventory.InventoryError, "complete committed roster"):
            inventory.canonical_catalog(self.repo, incomplete)

    def test_committed_check_rejects_a_receipt_symlink(self):
        self.current_corpus()
        base = self.commit("source")
        self.write("plugins/example/skills/writing/SKILL.md", "Changed behavior.\n")
        target = self.repo / "release/receipts/example/writing.json"
        target.parent.mkdir(parents=True)
        target.symlink_to("elsewhere.json")
        candidate = self.commit("nonregular receipt")
        result = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual(result["status"], "fail")
        self.assertIn("committed regular input is unavailable", result["skills"][0]["reason"])

    def test_descriptor_does_not_report_ready_for_application_without_a_prompt(self):
        self.current_corpus()
        path = "plugins/example/skills/writing/evals/evals.json"
        corpus = json.loads((self.repo / path).read_text())
        del corpus["evals"][0]["prompt"]
        self.write(path, corpus)
        revision = self.commit("missing application prompt")
        result = inventory.descriptor(self.repo, revision, "example/writing")
        self.assertEqual(result["status"], "unresolved")
        self.assertIsNone(result["descriptor"])
        self.assertIn("unsupported-selected-corpus", [row["code"] for row in result["diagnostics"]])

    def test_malformed_scalar_source_cli_returns_json_diagnostics_before_preparation(self):
        self.current_corpus()
        path = self.repo / "plugins/example/skills/writing/evals/evals.json"
        original = path.read_bytes().rstrip()
        for value in (b'"\\ud800"', b'1e309'):
            with self.subTest(value=value):
                path.write_bytes(original[:-1] + b',"retained_metadata":' + value + b'}\n')
                revision = self.commit("malformed scalar source")
                for command, expected_code in (("normalize", 1), ("descriptor", 1), ("prepare", 2)):
                    with self.subTest(command=command):
                        completed = subprocess.run([sys.executable, str(Path(inventory.__file__)),
                            "--repository", str(self.repo), command, "--revision", revision,
                            "--skill", "example/writing"], capture_output=True, text=True)
                        self.assertEqual(completed.returncode, expected_code, completed.stdout + completed.stderr)
                        result = json.loads(completed.stdout)
                        self.assertIn("invalid-json", json.dumps(result))
                        self.assertNotIn("Traceback", completed.stderr)

    def test_missing_routing_values_cannot_disappear_behind_valid_direct_triggers(self):
        self.current_corpus()
        self.write("evals/control.json", {"skills": []})
        control_hash = hashlib.sha256((self.repo / "evals/control.json").read_bytes()).hexdigest()
        for missing in ("explicit", "positive_expected_skills", "negative_expected_skills"):
            with self.subTest(missing=missing):
                row = {"id": "example:writing", "cold_start": "Write.", "explicit": "$writing",
                    "supplemental": {"positive": "Write more.", "positive_expected_skills": ["writing"],
                                     "negative": "Edit.", "negative_expected_skills": ["editing"]}}
                del (row if missing == "explicit" else row["supplemental"])[missing]
                self.write("evals/routing.json", {"semantic_definition": {"path": "evals/control.json", "sha256": control_hash},
                                                 "skills": [row]})
                revision = self.commit("incomplete routing source")
                result = inventory.descriptor(self.repo, revision, "example/writing")
                self.assertEqual(result["status"], "unresolved", result)
                self.assertIsNone(result["descriptor"])
                self.assertIn("invalid-trigger", [item["code"] for item in result["diagnostics"]])

    def test_invalid_routing_container_or_owner_cannot_remove_required_matrix_coverage(self):
        self.current_corpus()
        self.write("evals/control.json", {"skills": []})
        control_hash = hashlib.sha256((self.repo / "evals/control.json").read_bytes()).hexdigest()
        for change in ({"supplemental": False}, {"id": None}, {"id": "example: "}):
            with self.subTest(change=change):
                row = {"id": "example:writing", "cold_start": "Write.", "explicit": "$writing", **change}
                self.write("evals/routing.json", {"semantic_definition": {"path": "evals/control.json", "sha256": control_hash},
                                                 "skills": [row]})
                revision = self.commit("invalid routing container or owner")
                result = inventory.descriptor(self.repo, revision, "example/writing")
                self.assertEqual(result["status"], "unresolved")
                self.assertIsNone(result["descriptor"])

    def test_descriptor_preserves_every_owned_case_and_external_fixture(self):
        self.current_corpus()
        self.write("evals/example/shared.json", {"scenarios": [{"id": "shared", "skill": "writing",
            "prompt": "Edit this.", "fixture_path": "fixtures/input.md", "expectations": [
                {"id": "keep", "text": "Keep the supplied meaning.", "severity": "quality"}]}]})
        self.write("evals/example/fixtures/input.md", "Original fixture.\n")
        revision = self.commit("complete current corpus")
        result = inventory.descriptor(self.repo, revision, "example/writing")
        self.assertEqual(result["status"], "ready", result["diagnostics"])
        spec = result["descriptor"]
        self.assertEqual(spec["corpus_format"], "provingkit-v1")
        self.assertEqual({(r["source"], r["pointer"]) for r in spec["case_selection"]}, {
            ("plugins/example/skills/writing/evals/evals.json", "/evals/0"),
            ("evals/example/shared.json", "/scenarios/0"),
            ("plugins/example/skills/writing/evals/trigger-evals.json", "/0"),
            ("plugins/example/skills/writing/evals/trigger-evals.json", "/1")})
        self.assertEqual([c["case_id"]["id"] for c in result["cases"]], ["shared", 0])
        self.assertIn("evals/example/fixtures/input.md", spec["behavior_inputs"])
        self.assertEqual(spec["expectation_map"], inventory.EXPECTATION_MAP)
        self.assertTrue({inventory.INPUT_MAP, inventory.EXPECTATION_MAP} <= set(spec["dependencies"]))
        self.assertTrue({inventory.INPUT_MAP, inventory.EXPECTATION_MAP}.isdisjoint(spec["behavior_inputs"]))

    def test_routing_descriptor_binds_full_catalog_without_selecting_unrelated_entrypoints(self):
        self.current_corpus()
        self.write("evals/control.json", {"skills": []})
        self.write("evals/routing.json", {"semantic_definition": {"path": "evals/control.json", "sha256":
            hashlib.sha256((self.repo / "evals/control.json").read_bytes()).hexdigest()}, "skills": [{"id": "example:writing",
            "cold_start": "Write.", "explicit": "$writing", "supplemental": {
                "positive": "Write more.", "positive_expected_skills": ["writing", "editing"],
                "negative": "Edit.", "negative_expected_skills": ["editing"]}}]})
        base = self.commit("routing corpus")
        catalog = inventory.canonical_catalog(self.repo, base)
        self.assertEqual(catalog["members"][0], {
            "skill": "example/editing", "name": "editing", "description": "Use for editing.",
            "entrypoint": {"path": "plugins/example/skills/editing/SKILL.md", "sha256":
                hashlib.sha256((self.repo / "plugins/example/skills/editing/SKILL.md").read_bytes()).hexdigest()}})
        result = inventory.descriptor(self.repo, base, "example/writing")
        self.assertEqual(result["status"], "ready", result["diagnostics"])
        self.assertEqual(len(result["triggers"]), 6)
        positive = next(r for r in result["triggers"] if r["case_id"]["pointer"] == "/skills/0/supplemental/positive")
        self.assertEqual(positive["expected_selection"], ["writing", "editing"])
        self.assertTrue(set(catalog["source_identities"]) <= set(result["descriptor"]["dependencies"]))
        self.write("plugins/example/skills/editing/SKILL.md", "---\nname: editing\ndescription: Edit carefully.\n---\nEdit.\n")
        candidate = self.commit("unrelated catalog member changes")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], ["example/editing"])

    def test_roster_is_discovered_from_committed_slate_and_topology(self):
        self.write("plugins/example/skills/local-only/SKILL.md", "Uncommitted.\n")
        observed = inventory.discover(self.repo, self.base)
        self.assertEqual(sorted(observed["skills"]), ["example/editing", "example/writing"])
        self.assertTrue(observed["roster_complete"])
        self.assertEqual(observed["revision"], self.base)

    def test_comparison_selects_owned_source_and_keeps_tools_freshness_only(self):
        self.write("scripts/behavior_eval_receipts.py", "# receipt tool change\n")
        tooling = self.commit("tooling")
        self.assertEqual(inventory.compare(self.repo, self.base, tooling)["affected_skills"], [])
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        candidate = self.commit("behavior")
        result = inventory.compare(self.repo, self.base, candidate)
        self.assertEqual(result["affected_skills"], ["example/writing"])
        self.assertEqual(result["causes"]["example/writing"][0]["path"],
                         "plugins/example/skills/writing/SKILL.md")

    def accepted_input(self, owners, plugin="example", dependencies=()):
        source = f"evals/{plugin}/shared.json"
        semantic = {
            "source": {"path": source, "sha256": hashlib.sha256(
                (self.repo / source).read_bytes()).hexdigest()},
            "pointer": "/cases/0", "owners": owners, "role": "current-corpus",
            "behavior_inputs": [f"evals/{plugin}/shared.md"], "dependencies": list(dependencies),
        }
        return self.reviewed_input(semantic)

    def reviewed_input(self, semantic):
        return {**semantic, "status": "accepted", "rationale": "Constructed owner decision.",
                "review": {"decision": "accepted", "reference": "https://example.invalid/review/1",
                           "mapping_sha256": hashlib.sha256(json.dumps(
                               semantic, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode()).hexdigest()}}

    def test_mapping_metadata_is_not_behavior_and_owner_change_selects_both_sides(self):
        self.write("evals/example/shared.json", {"cases": [{"id": "shared"}]})
        self.write("evals/example/shared.md", "A shared fixture.\n")
        entry = self.accepted_input(["example/writing"])
        self.write("release/behavior-eval-input-map.json", {"schema_version": 1, "entries": [entry]})
        base = self.commit("owned input")
        entry["rationale"] = "Same operative decision, clarified explanation."
        self.write("release/behavior-eval-input-map.json", {"schema_version": 1, "entries": [entry]})
        metadata = self.commit("metadata")
        self.assertEqual(inventory.compare(self.repo, base, metadata)["affected_skills"], [])
        self.write("release/behavior-eval-input-map.json", {
            "schema_version": 1, "entries": [self.accepted_input(["example/editing"])]})
        changed = self.commit("changed owner")
        self.assertEqual(inventory.compare(self.repo, base, changed)["affected_skills"],
                         ["example/editing", "example/writing"])
        checked = inventory.check(self.repo, base, changed, "release/receipts")
        self.assertEqual([row["skill"] for row in checked["skills"]], ["example/editing", "example/writing"])

    def test_shared_behavioral_resource_selects_every_declared_consumer(self):
        self.write("plugins/example/references/style.md", "Use plain language.\n")
        for skill in ("writing", "editing"):
            self.write(f"plugins/example/skills/{skill}/SKILL.md",
                       "Read [the style contract](../../references/style.md).\n")
        base = self.commit("shared reference")
        self.write("plugins/example/references/style.md", "State the outcome first.\n")
        candidate = self.commit("changed shared reference")
        result = inventory.compare(self.repo, base, candidate)
        self.assertEqual(result["affected_skills"], ["example/editing", "example/writing"])

    def test_compare_cli_keeps_large_retained_artifacts_in_explicit_discovery(self):
        path = "evals/example/grading.json"
        retained = {"results": [{"response": "Retained response. " * 100000}]}
        self.write(path, retained)
        original = (self.repo / path).read_bytes()
        base = self.commit("large retained result")
        self.write("plugins/example/skills/writing/SKILL.md", "Write accurately.\n")
        candidate = self.commit("writer changes")
        process = subprocess.run([sys.executable, str(Path(inventory.__file__)),
            "--repository", str(self.repo), "compare", "--base", base,
            "--candidate", candidate], capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertLess(len(process.stdout.encode()), 16000)
        compared = json.loads(process.stdout)
        self.assertEqual((compared["base_revision"], compared["candidate_revision"]), (base, candidate))
        self.assertEqual(compared["affected_skills"], ["example/writing"])
        self.assertNotIn("base", compared)
        self.assertNotIn("candidate", compared)
        for side, revision in (("base", base), ("candidate", candidate)):
            self.assertEqual(compared["inventory_summary"][side], {"revision": revision,
                "roster_complete": True, "skill_count": 2, "document_count": 1, "unresolved_record_count": 0})
            self.assertEqual(compared["inventory_diagnostics"][side][0]["code"], "scope-only")
        discovered = inventory.discover(self.repo, candidate)
        self.assertEqual(discovered["documents"][path]["raw"], retained)
        self.assertEqual((self.repo / path).read_bytes(), original)

    def test_comparison_retains_production_scope_diagnostics_without_ordinary_selection(self):
        path = "evals/skill-routing-matrix.json"
        self.write(path, {"semantic_definition": {"path": "evals/missing-control.json", "sha256": "a" * 64},
            "skills": [{"id": "example:retired", "cold_start": "Retired query.", "explicit": "$retired"}]})
        candidate = self.commit("separate production routing source")
        compared = inventory.compare(self.repo, self.base, candidate)
        self.assertEqual(compared["status"], "complete", compared["unsupported"])
        self.assertTrue(compared["selection_complete"])
        self.assertEqual(compared["affected_skills"], [])
        self.assertEqual(compared["unsupported"], [])
        diagnostics = compared["inventory_diagnostics"]["candidate"]
        self.assertEqual({row["code"] for row in diagnostics}, {"scope-only", "reference-missing", "unknown-owner"})
        self.assertTrue(all(row["scope"] == "production-release" for row in diagnostics))
        checked = inventory.check(self.repo, self.base, candidate, "release/receipts")
        self.assertEqual(checked["status"], "not-required")
        self.assertEqual(checked["inventory_diagnostics"], compared["inventory_diagnostics"])
        self.assertEqual(checked["inventory_summary"], compared["inventory_summary"])

    def test_compact_comparison_preserves_selection_and_unresolved_coverage_diagnostics(self):
        self.current_corpus()
        self.write("evals/example/grading.json", {"results": []})
        base = self.commit("current and retained sources")
        self.write("evals/example/unknown.json", {"skill_name": "missing", "evals": [
            {"id": 0, "prompt": "Unknown owner.", "expectations": []}]})
        self.write("evals/unowned.json", {"scenarios": [{"id": "unowned", "expectations": []}]})
        self.write("evals/unsupported.json", {"unknown_format": True})
        entrypoint = "plugins/example/skills/writing/SKILL.md"
        self.write(entrypoint, "Write accurately.\n")
        candidate = self.commit("changed writer and unresolved ordinary sources")
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["status"], "unsupported")
        self.assertFalse(compared["selection_complete"])
        self.assertEqual(compared["affected_skills"], ["example/writing"])
        self.assertEqual(compared["causes"], {"example/writing": [
            {"path": entrypoint, "side": "base", "kind": "behavioral-input"},
            {"path": entrypoint, "side": "candidate", "kind": "behavioral-input"}]})
        self.assertEqual({row["code"] for row in compared["unsupported"]},
                         {"unknown-owner", "unresolved-owner", "unsupported-corpus"})
        self.assertEqual({row["code"] for row in compared["inventory_diagnostics"]["candidate"]},
                         {"scope-only", "unsupported-format", "unknown-owner", "unresolved-owner"})
        self.assertEqual(compared["inventory_summary"]["candidate"]["unresolved_record_count"], 2)
        for side, revision in (("base", base), ("candidate", candidate)):
            observed = inventory.discover(self.repo, revision)
            for row in observed["diagnostics"]:
                self.assertIn(row, compared["inventory_diagnostics"][side])
            for key, skill in observed["skills"].items():
                for row in skill["diagnostics"]:
                    self.assertIn({**row, "skill": key}, compared["inventory_diagnostics"][side])
        process = subprocess.run([sys.executable, str(Path(inventory.__file__)),
            "--repository", str(self.repo), "check", "--base", base, "--candidate", candidate,
            "--receipt-root", "release/receipts"], capture_output=True, text=True)
        self.assertEqual(process.returncode, 1, process.stderr)
        checked = json.loads(process.stdout)
        self.assertEqual(checked["status"], "fail")
        for field in ("base_revision", "candidate_revision", "changed_paths", "affected_skills", "causes",
                      "selection_complete", "unsupported", "inventory_diagnostics", "inventory_summary"):
            self.assertEqual(checked[field], compared[field], field)
        self.assertEqual(checked["skills"][0]["skill"], "example/writing")
        self.assertIn("unresolved-owner", [row["code"] for row in checked["skills"][0]["diagnostics"]])

    def test_external_corpus_fixture_is_selected_without_reading_worktree_bytes(self):
        corpus = "evals/example/skills/writing/evals.json"
        fixture = "evals/example/skills/writing/fixtures/input.md"
        self.write(corpus, {"skill_name": "writing", "evals": [{"id": 0,
            "files": ["writing/fixtures/input.md"], "expectations": ["Keep its meaning."]}]})
        self.write(fixture, "Before.\n")
        base = self.commit("external corpus")
        self.write(fixture, "After.\n")
        candidate = self.commit("changed fixture")
        self.write(corpus, "invalid uncommitted JSON")
        result = inventory.compare(self.repo, base, candidate)
        self.assertEqual(result["affected_skills"], ["example/writing"])
        self.assertIn(fixture, inventory.discover(self.repo, candidate)["skills"]["example/writing"]["behavior_inputs"])

    def test_removed_skill_is_an_explicit_unsupported_consumer(self):
        self.git("rm", "plugins/example/skills/writing/SKILL.md")
        self.write("plugins/example/topology.json", {"skills": {"editing": {"calls": []}}})
        candidate = self.commit("retired skill")
        result = inventory.compare(self.repo, self.base, candidate)
        self.assertIn("example/writing", result["affected_skills"])
        self.assertEqual(result["unsupported"], [{"code": "removed-or-renamed-skill",
                                                 "skill": "example/writing"}])
        self.assertEqual(result["status"], "unsupported")
        checked = inventory.check(self.repo, self.base, candidate, "release/receipts")
        self.assertEqual(checked["status"], "fail")
        self.assertEqual(checked["skills"][0]["diagnostics"][0]["code"], "unknown-skill")

    def test_current_projection_consumers_include_their_canonical_source(self):
        repository = Path(__file__).resolve().parents[1]
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
        observed = inventory.discover(repository, revision)
        self.assertIn("plugins/mergecraft/skills/writing-github-issue-and-pr-markdown/references/authoring-contract.md",
                      observed["skills"]["mergecraft/writing-reviewable-pr-descriptions"]["shared_references"])
        self.assertIn("plugins/tricritical/references/review-input-boundary.md",
                      observed["skills"]["tricritical/intent"]["shared_references"])
        self.assertIn("plugins/artifact-customs/references/component-policy-contract.md",
                      observed["skills"]["artifact-customs/adopting-third-party-components"]["shared_references"])

    def test_normalization_reports_unclassified_cases_with_original_zero_identity(self):
        path = "evals/example/skills/writing/evals.json"
        self.write(path, {"skill_name": "writing", "evals": [
            {"id": 0, "files": [], "expectations": ["Keep its meaning."]}]})
        self.write("evals/example/skills/writing/trigger-evals.json", [
            {"query": "Write this.", "should_trigger": True}])
        revision = self.commit("unclassified corpus")
        result = inventory.normalize(self.repo, revision, "example/writing")
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["cases"][0]["case_id"],
                         {"source": path, "pointer": "/evals/0", "id": 0})
        self.assertIsNone(result["cases"][0]["expectations"][0]["severity"])
        self.assertEqual(result["triggers"][0]["query"], "Write this.")

    def test_mapping_review_metadata_does_not_select_but_invalidates_selected_coverage(self):
        self.write("evals/example/shared.json", {"scenarios": [{"id": "shared",
            "expectations": [{"id": "keep", "text": "Keep.", "severity": "quality"}]}]})
        self.write("evals/example/shared.md", "Shared fixture.\n")
        entry = self.accepted_input(["example/writing"])
        entry["pointer"] = "/scenarios/0"
        entry["review"]["mapping_sha256"] = inventory.core.document_digest({
            key: entry[key] for key in inventory.INPUT_MAPPING_FIELDS})
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [entry]})
        base = self.commit("reviewed mapping")
        entry["review"]["mapping_sha256"] = "0" * 64
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [entry]})
        candidate = self.commit("invalid review metadata")
        result = inventory.compare(self.repo, base, candidate)
        self.assertEqual(result["affected_skills"], [])
        normalized = inventory.normalize(self.repo, candidate, "example/writing")
        self.assertEqual(normalized["status"], "unresolved")
        self.assertIn("invalid-input-mapping", [d["code"] for d in normalized["diagnostics"]])

    def test_accepted_owner_mapping_selects_original_case_and_preserves_fixture_bytes(self):
        self.write("evals/example/shared.json", {"scenarios": [{"id": "shared",
            "fixture_path": "shared.md", "expectations": [
                {"id": "keep", "text": "Keep.", "severity": "quality"}]}]})
        self.write("evals/example/shared.md", "Shared fixture.\n")
        entry = self.accepted_input(["example/writing"])
        entry["pointer"] = "/scenarios/0"
        entry["review"]["mapping_sha256"] = inventory.core.document_digest({
            key: entry[key] for key in inventory.INPUT_MAPPING_FIELDS})
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [entry]})
        self.write("evals/example/skills/writing/trigger-evals.json", [
            {"query": "Write.", "should_trigger": True}])
        revision = self.commit("reviewed source owner")
        result = inventory.normalize(self.repo, revision, "example/writing")
        self.assertEqual(result["status"], "ready", result["diagnostics"])
        self.assertEqual(result["cases"][0]["case_id"], {
            "source": "evals/example/shared.json", "pointer": "/scenarios/0", "id": "shared"})

    def test_unowned_changed_corpus_is_explicitly_incomplete_and_tools_remain_noop(self):
        self.write("evals/example/shared.json", {"scenarios": [{"id": "unowned"}]})
        base = self.commit("unresolved owner")
        self.write("scripts/behavior_eval_receipts.py", "# tool update\n")
        tooling = self.commit("tool only")
        self.assertTrue(inventory.compare(self.repo, base, tooling)["selection_complete"])
        self.write("evals/example/shared.json", {"scenarios": [{"id": "unowned", "prompt": "Changed."}]})
        candidate = self.commit("unknown consumer")
        result = inventory.compare(self.repo, tooling, candidate)
        self.assertFalse(result["selection_complete"])
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("unresolved-owner", [x["code"] for x in result["unsupported"]])

    def test_topology_consumption_change_selects_only_changed_skill(self):
        self.write("plugins/example/topology.json", {"skills": {
            "writing": {"calls": ["editing"]}, "editing": {"calls": []}}})
        candidate = self.commit("new consumption")
        result = inventory.compare(self.repo, self.base, candidate)
        self.assertEqual(result["affected_skills"], ["example/writing"])

    def test_matrix_reference_resolves_only_selected_original_scenario_owner(self):
        self.write("evals/example/corpus.json", {"scenarios": [
            {"id": "selected", "expectations": ["Keep."]},
            {"id": "unresolved", "expectations": ["Other."]}]})
        self.write("evals/control-plane-matrix.json", {"skills": [{
            "id": "example:writing", "scenario": {"source": "evals/example/corpus.json",
                "kind": "simple-corpus", "selector": "selected", "id": "selected"}}]})
        revision = self.commit("declared scenario consumption")
        result = inventory.discover(self.repo, revision)
        applications = [r for r in result["skills"]["example/writing"]["records"] if r["role"] == "application"]
        self.assertEqual([r["id"] for r in applications], ["selected"])
        self.assertEqual([r["id"] for r in result["unresolved_records"]], ["unresolved"])

    def test_expectation_map_changes_only_its_operative_consumer(self):
        entries = []
        for skill in ("writing", "editing"):
            path = f"evals/example/skills/{skill}/evals.json"
            self.write(path, {"skill_name": skill, "evals": [{"id": 0, "expectations": ["Keep."]}]})
            entry = {"source": {"path": path, "sha256": hashlib.sha256((self.repo / path).read_bytes()).hexdigest()},
                "pointer": "/evals/0/expectations/0", "original": "Keep.", "id": "keep",
                "severity": "quality", "status": "accepted"}
            entry["review"] = {"decision": "accepted", "reference": "test-review",
                "mapping_sha256": inventory.corpora.mapping_digest(entry)}
            entries.append(entry)
        self.write(inventory.EXPECTATION_MAP, {"schema_version": 1, "entries": entries})
        base = self.commit("two reviewed classifications")
        entries[0]["rationale"] = "Clarified only."
        self.write(inventory.EXPECTATION_MAP, {"schema_version": 1, "entries": entries[::-1]})
        metadata = self.commit("reordered metadata")
        self.assertEqual(inventory.compare(self.repo, base, metadata)["affected_skills"], [])
        entries[0]["severity"] = "safety"
        entries[0]["review"]["mapping_sha256"] = inventory.corpora.mapping_digest(entries[0])
        self.write(inventory.EXPECTATION_MAP, {"schema_version": 1, "entries": entries})
        changed = self.commit("changed one classification")
        self.assertEqual(inventory.compare(self.repo, metadata, changed)["affected_skills"], ["example/writing"])

    def test_changed_unsupported_corpus_is_explicit_and_retained_probe_is_not_current(self):
        self.write("evals/example/new-format.json", {"future": [{"id": 0}]})
        self.write("evals/review-publication-handoffs/probe-1.json", [{"case": "historical", "action": "Hold."}])
        candidate = self.commit("unsupported corpus and retained result")
        result = inventory.compare(self.repo, self.base, candidate)
        self.assertFalse(result["selection_complete"])
        self.assertEqual([u["path"] for u in result["unsupported"] if u["code"] == "unsupported-corpus"],
                         ["evals/example/new-format.json"])

    def test_stale_routing_reference_is_reported_without_boolean_projection(self):
        self.write("evals/control.json", {"note": "A definition."})
        self.write("evals/routing.json", {"semantic_definition": {"path": "evals/control.json", "sha256": "0" * 64},
            "skills": [{"id": "example:writing", "cold_start": "Write.", "explicit": "$writing"}]})
        revision = self.commit("stale routing binding")
        result = inventory.discover(self.repo, revision)
        self.assertIn("reference-digest-mismatch", [d["code"] for d in result["skills"]["example/writing"]["diagnostics"]])

    def test_selected_malformed_corpus_cannot_hide_behind_other_supported_cases(self):
        self.write("plugins/example/skills/writing/evals/evals.json", {"skill_name": "writing", "evals": [
            {"id": 0, "expectations": [{"id": "keep", "text": "Keep.", "severity": "quality"}]}]})
        self.write("plugins/example/skills/writing/evals/trigger-evals.json", [
            {"query": "Write.", "should_trigger": True}])
        self.write("evals/example/skills/writing/evals.json", "{malformed")
        revision = self.commit("partial supported coverage")
        result = inventory.normalize(self.repo, revision, "example/writing")
        self.assertEqual(result["status"], "unresolved")
        self.assertIn("invalid-json", [item["code"] for item in result["diagnostics"]])
        self.write("scripts/tool.py", "# Only a tool change.\n")
        candidate = self.commit("unselected malformed source")
        comparison = inventory.compare(self.repo, revision, candidate)
        self.assertEqual(comparison["affected_skills"], [])
        self.assertTrue(comparison["selection_complete"])
        self.assertEqual(inventory.check(self.repo, revision, candidate, "release/receipts")["status"], "not-required")
        self.write("plugins/example/skills/writing/SKILL.md", "Changed writing behavior.\n")
        selected = self.commit("selected malformed consumer")
        checked = inventory.check(self.repo, candidate, selected, "release/receipts")
        self.assertEqual(checked["status"], "fail")
        self.assertIn("invalid-json", [row["code"] for row in checked["skills"][0]["diagnostics"]])

    def test_unknown_declared_owner_is_retained_and_changed_coverage_is_incomplete(self):
        self.write("evals/example/corpus.json", {"scenarios": [
            {"id": "unknown", "skill": "missing", "expectations": ["Keep."]}]})
        candidate = self.commit("unknown declared consumer")
        discovered = inventory.discover(self.repo, candidate)
        self.assertEqual(discovered["unresolved_records"][0]["owners"], ["example/missing"])
        self.assertIn("unknown-owner", [item["code"] for item in discovered["diagnostics"]])
        compared = inventory.compare(self.repo, self.base, candidate)
        self.assertFalse(compared["selection_complete"])
        self.assertIn("unresolved-owner", [item["code"] for item in compared["unsupported"]])

    def test_missing_shared_resource_and_nonregular_fixture_are_explicit_inputs(self):
        self.write("plugins/example/skills/writing/SKILL.md", "Read [style](../../references/missing.md).\n")
        self.write("evals/example/skills/writing/evals.json", {"skill_name": "writing", "evals": [
            {"id": 0, "files": ["writing/fixtures/input.md"], "expectations": ["Keep."]}]})
        fixture = self.repo / "evals/example/skills/writing/fixtures/input.md"
        fixture.parent.mkdir(parents=True)
        fixture.symlink_to("missing.md")
        candidate = self.commit("unavailable inputs")
        result = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        self.assertIn("plugins/example/references/missing.md", result["behavior_inputs"])
        unavailable = {item["path"] for item in result["diagnostics"] if item["code"] == "input-unavailable"}
        self.assertEqual(unavailable, {"plugins/example/references/missing.md", "evals/example/skills/writing/fixtures/input.md"})
        self.assertIn("plugins/example/skills/writing/SKILL.md", result["source_identities"])
        self.assertEqual(result["source_identities"]["plugins/example/skills/writing/SKILL.md"]["mode"], "100644")
        self.assertEqual(inventory.normalize(self.repo, candidate, "example/writing")["status"], "unresolved")

    def test_canonical_projection_drift_is_reported_for_its_consumer(self):
        self.write("release/provingkit/definition-v1.json", {"membership": {"members": [
            {"id": "artifact-customs", "content_identity": {"path": "release/plugin-content-locks/example.json"}}]}})
        self.write("plugins/artifact-customs/topology.json", {"skills": {"adopting": {}}})
        self.write("plugins/artifact-customs/skills/adopting/SKILL.md", "Adopt.\n")
        self.write("scripts/validate_artifact_customs.py", "SKILL_REFERENCES = {'adopting': ['contract.md']}\n")
        self.write("plugins/artifact-customs/references/contract.md", "Canonical.\n")
        self.write("plugins/artifact-customs/skills/adopting/references/contract.md", "Different.\n")
        revision = self.commit("drifted projection")
        result = inventory.discover(self.repo, revision)["skills"]["artifact-customs/adopting"]
        self.assertIn("projection-bytes-mismatch", [item["code"] for item in result["diagnostics"]])
        self.assertIn("plugins/artifact-customs/references/contract.md", result["source_identities"])

    def test_current_support_is_bound_as_freshness_without_selecting_behavior(self):
        support = "plugins/example/evals/delivery.json"
        self.write(support, {"executor": {"inputs": ["fixture"]}, "grader": {"inputs": ["response"]}})
        base = self.commit("delivery support")
        observed = inventory.discover(self.repo, base)["skills"]["example/writing"]
        self.assertIn(support, observed["dependencies"])
        self.assertIn(support, observed["source_identities"])
        self.assertNotIn(support, observed["behavior_inputs"])
        self.write(support, {"executor": {"inputs": ["fixture", "candidate"]}, "grader": {"inputs": ["response"]}})
        candidate = self.commit("support-only change")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], [])

    def test_refreshed_support_mapping_hash_and_dependencies_do_not_select_behavior(self):
        self.current_corpus()
        support = "plugins/example/evals/delivery.json"
        self.write(support, {"executor": {"inputs": ["fixture"]}, "grader": {"inputs": ["response"]}})
        self.write("support/runner-v1.txt", "Runner configuration.\n")
        def mapping(dependency):
            semantic = {"source": {"path": support, "sha256": hashlib.sha256((self.repo / support).read_bytes()).hexdigest()},
                "pointer": "", "owners": ["example/writing"], "role": "current-support",
                "behavior_inputs": [], "dependencies": [dependency]}
            return {**semantic, "status": "accepted", "review": {"decision": "accepted", "reference": "test-review",
                "mapping_sha256": inventory.core.document_digest(semantic)}}
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [mapping("support/runner-v1.txt")]})
        base = self.commit("reviewed support mapping")
        self.write(support, {"executor": {"inputs": ["fixture", "candidate"]}, "grader": {"inputs": ["response"]}})
        self.write("support/runner-v2.txt", "Updated runner configuration.\n")
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [mapping("support/runner-v2.txt")]})
        candidate = self.commit("support and reviewed binding refresh")
        result = inventory.compare(self.repo, base, candidate)
        self.assertEqual(result["status"], "complete", result["unsupported"])
        self.assertEqual(result["affected_skills"], [])
        selected = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        self.assertIn(support, selected["dependencies"])
        self.assertIn("support/runner-v2.txt", selected["dependencies"])
        self.assertFalse(selected["diagnostics"])

    def test_mapping_classification_changes_select_actual_old_and_new_corpus_consumers(self):
        self.current_corpus()
        base = self.commit("implicit writing corpus ownership")
        corpus = "plugins/example/skills/writing/evals/evals.json"
        semantic = {"source": {"path": corpus, "sha256": hashlib.sha256((self.repo / corpus).read_bytes()).hexdigest()},
            "pointer": "/evals/0", "owners": ["example/editing"], "role": "reference-only",
            "behavior_inputs": [], "dependencies": []}
        def write_mapping():
            self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [{**semantic, "status": "accepted",
                "review": {"decision": "accepted", "reference": "test-review",
                           "mapping_sha256": inventory.core.document_digest(semantic)}}]})
        for role in ("reference-only", "retained-evidence", "current-support"):
            with self.subTest(role=role):
                semantic["role"] = role
                write_mapping()
                suppressed = self.commit("classify existing corpus as " + role)
                result = inventory.compare(self.repo, base, suppressed)
                self.assertEqual(result["affected_skills"], ["example/writing"])
                self.assertFalse(any(row["role"] == "application" for row in
                    inventory.discover(self.repo, suppressed)["skills"]["example/editing"]["records"]))
        semantic["role"] = "current-corpus"
        write_mapping()
        transferred = self.commit("current corpus consumed by editing")
        self.assertEqual(inventory.compare(self.repo, base, transferred)["affected_skills"],
                         ["example/editing", "example/writing"])
        self.assertEqual(inventory.compare(self.repo, suppressed, transferred)["affected_skills"], ["example/editing"])

    def test_support_mappings_preserve_real_behavior_owners_without_source_path_fanout(self):
        self.current_corpus()
        self.write("support/runner-v1.json", {"runner": "first"})
        self.write("behavior/style.md", "Write plainly.\n")
        def mapping(source, owner):
            semantic = {"source": {"path": source, "sha256": hashlib.sha256((self.repo / source).read_bytes()).hexdigest()},
                "pointer": "", "owners": [owner], "role": "current-support",
                "behavior_inputs": ["behavior/style.md"], "dependencies": []}
            self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [{**semantic, "status": "accepted",
                "review": {"decision": "accepted", "reference": "test-review",
                           "mapping_sha256": inventory.core.document_digest(semantic)}}]})
        mapping("support/runner-v1.json", "example/writing")
        base = self.commit("behavior resource consumed by writer")
        mapping("support/runner-v1.json", "example/editing")
        transferred = self.commit("behavior resource consumed by editor")
        self.assertEqual(inventory.compare(self.repo, base, transferred)["affected_skills"],
                         ["example/editing", "example/writing"])
        self.write("support/runner-v2.json", {"runner": "second"})
        mapping("support/runner-v2.json", "example/editing")
        refreshed = self.commit("replace support source without changing behavior consumption")
        result = inventory.compare(self.repo, transferred, refreshed)
        self.assertEqual(result["affected_skills"], [])
        self.assertIn("support/runner-v2.json", inventory.discover(self.repo, refreshed)["skills"]["example/editing"]["dependencies"])

    def test_appended_matrix_row_selects_only_its_consumer(self):
        corpus = "evals/example/corpus.json"
        matrix = "evals/control-plane-matrix.json"
        self.write(corpus, {"scenarios": [
            {"id": "write", "skill": "writing", "expectations": ["Write."]},
            {"id": "edit", "skill": "editing", "expectations": ["Edit."]}]})
        rows = [{"id": "example:writing", "entrypoint": "plugins/example/skills/writing/SKILL.md", "companions": [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": "write", "id": "write"}}]
        self.write(matrix, {"skills": rows, "runtime_dependencies": {}})
        base = self.commit("writer scenario consumption")
        rows.append({"id": "example:editing", "entrypoint": "plugins/example/skills/editing/SKILL.md", "companions": [],
                     "scenario": {"kind": "simple-corpus", "source": corpus, "selector": "edit", "id": "edit"}})
        self.write(matrix, {"skills": rows, "runtime_dependencies": {}})
        candidate = self.commit("append independent editor scenario")
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["affected_skills"], ["example/editing"])
        self.assertEqual(compared["status"], "complete")
        self.assertTrue(compared["selection_complete"])
        for revision in (base, candidate):
            writer = inventory.discover(self.repo, revision)["skills"]["example/writing"]
            self.assertIn(matrix, writer["source_identities"])

    def test_direct_whole_matrix_resource_still_selects_its_consumer(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        self.write("plugins/example/skills/writing/SKILL.md",
                   "Read [the full matrix](../../../../evals/control-plane-matrix.json).\n")
        self.write(corpus, {"scenarios": [
            {"id": "writing", "skill": "writing", "expectations": ["Write."]},
            {"id": "editing", "skill": "editing", "expectations": ["Edit."]}]})
        rows = [{"id": "example:" + name, "entrypoint": f"plugins/example/skills/{name}/SKILL.md", "companions": [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": name, "id": name}}
                for name in ("writing", "editing")]
        self.write(matrix, {"skills": rows[:1]})
        base = self.commit("writer also reads complete matrix")
        self.write(matrix, {"skills": rows})
        candidate = self.commit("append editor to directly consumed matrix")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"],
                         ["example/editing", "example/writing"])

    def test_declared_whole_matrix_runtime_input_keeps_file_applicability(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        self.write(corpus, {"scenarios": [
            {"id": "writing", "skill": "writing", "expectations": ["Write."]},
            {"id": "editing", "skill": "editing", "expectations": ["Edit."]}]})
        rows = [{"id": "example:" + name, "entrypoint": f"plugins/example/skills/{name}/SKILL.md", "companions": [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": name, "id": name}}
                for name in ("writing", "editing")]
        runtime = {"example:writing": [matrix]}
        self.write(matrix, {"skills": rows[:1], "runtime_dependencies": runtime})
        base = self.commit("writer runtime reads complete matrix")
        self.write(matrix, {"skills": rows, "runtime_dependencies": runtime})
        candidate = self.commit("append editor to runtime matrix")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"],
                         ["example/editing", "example/writing"])

    def test_matrix_companion_changes_select_transitive_consumers(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        names = ("writing", "editing", "reading")
        self.write("plugins/example/topology.json", {"skills": {name: {"calls": []} for name in names}})
        self.write("plugins/example/skills/reading/SKILL.md", "Read.\n")
        self.write(corpus, {"scenarios": [{"id": name, "skill": name, "expectations": [name]} for name in names]})
        rows = [{"id": "example:" + name, "entrypoint": f"plugins/example/skills/{name}/SKILL.md",
                 "companions": ["example:editing"] if name == "writing" else [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": name, "id": name}}
                for name in names]
        self.write(matrix, {"skills": rows, "runtime_dependencies": {}})
        base = self.commit("writer consumes editor")
        rows[1]["companions"] = ["example:reading"]
        self.write(matrix, {"skills": rows, "runtime_dependencies": {}})
        candidate = self.commit("editor also consumes reader")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"],
                         ["example/editing", "example/writing"])
        writer = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        self.assertIn("plugins/example/skills/reading/SKILL.md", writer["behavior_inputs"])
        self.assertEqual(inventory.compare(self.repo, candidate, base)["affected_skills"],
                         ["example/editing", "example/writing"])

    def test_matrix_scenario_owner_and_removal_changes_select_old_and_new_consumers(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        self.write(corpus, {"scenarios": [
            {"id": "first", "skill": "writing", "expectations": ["First."]},
            {"id": "second", "skill": "writing", "expectations": ["Second."]}]})
        row = {"id": "example:writing", "entrypoint": "plugins/example/skills/writing/SKILL.md", "companions": [],
               "scenario": {"kind": "simple-corpus", "source": corpus, "selector": "first", "id": "first"}}
        self.write(matrix, {"skills": [row]})
        base = self.commit("first writer scenario")
        changes = [
            ([{**row, "scenario": {**row["scenario"], "selector": "second", "id": "second"}}], ["example/writing"]),
            ([{**row, "id": "example:editing", "entrypoint": "plugins/example/skills/editing/SKILL.md"}],
             ["example/editing", "example/writing"]),
            ([], ["example/writing"]),
        ]
        for rows, owners in changes:
            with self.subTest(rows=rows):
                self.write(matrix, {"skills": rows})
                candidate = self.commit("change matrix consumption")
                self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], owners)
                self.assertEqual(inventory.compare(self.repo, candidate, base)["affected_skills"], owners)
        self.git("rm", matrix)
        removed = self.commit("remove matrix source")
        self.assertEqual(inventory.compare(self.repo, base, removed)["affected_skills"], ["example/writing"])

    def test_matrix_runtime_changes_select_direct_and_transitive_consumers(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        names = ("writing", "editing", "reading")
        self.write("plugins/example/topology.json", {"skills": {name: {"calls": []} for name in names}})
        self.write("plugins/example/skills/reading/SKILL.md", "Read.\n")
        self.write(corpus, {"scenarios": [{"id": name, "skill": name, "expectations": [name]} for name in names]})
        rows = [{"id": "example:" + name, "entrypoint": f"plugins/example/skills/{name}/SKILL.md",
                 "companions": ["example:" + names[index + 1]] if index < 2 else [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": name, "id": name}}
                for index, name in enumerate(names)]
        for path in ("runtime/old.md", "runtime/new.md"):
            self.write(path, "Runtime input.\n")
        self.write(matrix, {"skills": rows, "runtime_dependencies": {"example:reading": ["runtime/old.md"]}})
        base = self.commit("transitive reader runtime")
        self.write(matrix, {"skills": rows, "runtime_dependencies": {"example:reading": ["runtime/new.md"]}})
        candidate = self.commit("change transitive runtime declaration")
        expected = ["example/editing", "example/reading", "example/writing"]
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], expected)
        self.assertEqual(inventory.compare(self.repo, candidate, base)["affected_skills"], expected)
        observed = inventory.discover(self.repo, candidate)
        for name in names:
            self.assertIn("runtime/new.md", observed["skills"]["example/" + name]["behavior_inputs"])
            self.assertNotIn("runtime/old.md", observed["skills"]["example/" + name]["behavior_inputs"])
        self.write("runtime/new.md", "Changed runtime bytes.\n")
        changed_bytes = self.commit("change transitive runtime bytes")
        self.assertEqual(inventory.compare(self.repo, candidate, changed_bytes)["affected_skills"], expected)

    def test_runtime_owner_aliases_preserve_direct_and_transitive_consumption(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        names = ("writing", "editing")
        self.write(corpus, {"scenarios": [{"id": name, "skill": name, "expectations": [name]} for name in names]})
        rows = [{"id": "example:" + name, "companions": ["example:editing"] if name == "writing" else [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": name}} for name in names]
        for path in ("runtime/shared.md", "runtime/old.md", "runtime/new.md"):
            self.write(path, "Runtime input.\n")
        runtime = {"example:editing": ["runtime/shared.md"], "example/editing": ["runtime/old.md"]}
        self.write(matrix, {"skills": rows, "runtime_dependencies": runtime})
        base = self.commit("runtime owner aliases with separate inputs")
        runtime["example/editing"] = ["runtime/new.md"]
        self.write(matrix, {"skills": rows, "runtime_dependencies": runtime})
        candidate = self.commit("change slash-form runtime owner input")
        expected = ["example/editing", "example/writing"]
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], expected)
        self.assertEqual(inventory.compare(self.repo, candidate, base)["affected_skills"], expected)
        for skill in inventory.discover(self.repo, candidate)["skills"].values():
            self.assertIn("runtime/shared.md", skill["behavior_inputs"])
            self.assertIn("runtime/new.md", skill["behavior_inputs"])
            self.assertNotIn("runtime/old.md", skill["behavior_inputs"])

    def test_runtime_only_matrix_consumer_keeps_full_source_binding(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        self.write(corpus, {"scenarios": [{"id": "edit", "skill": "editing", "expectations": ["Edit."]}]})
        row = {"id": "example:editing", "scenario": {
            "kind": "simple-corpus", "source": corpus, "selector": "edit"}}
        self.write("runtime/writing.md", "Runtime input.\n")
        runtime = {"example/writing": ["runtime/writing.md"]}
        self.write(matrix, {"skills": [row], "runtime_dependencies": runtime})
        base = self.commit("writer runtime declared outside scenario rows")
        writer = inventory.discover(self.repo, base)["skills"]["example/writing"]
        self.assertIn(matrix, writer["behavior_inputs"])
        self.assertIn(matrix, writer["source_identities"])
        row["entrypoint"] = "plugins/example/skills/editing/SKILL.md"
        self.write(matrix, {"skills": [row], "runtime_dependencies": runtime})
        candidate = self.commit("independent editor declaration change")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], ["example/editing"])
        self.assertNotEqual(writer["source_identities"][matrix],
                            inventory.discover(self.repo, candidate)["skills"]["example/writing"]["source_identities"][matrix])

    def test_unknown_runtime_only_owner_prevents_complete_matrix_selection(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        self.write(corpus, {"scenarios": [{"id": "write", "skill": "writing", "expectations": ["Write."]}]})
        rows = [{"id": "example:writing", "scenario": {
            "kind": "simple-corpus", "source": corpus, "selector": "write"}}]
        self.write("runtime/new.md", "Runtime input.\n")
        self.write(matrix, {"skills": rows})
        base = self.commit("known matrix consumers")
        self.write(matrix, {"skills": rows, "runtime_dependencies": {"unknown:owner": ["runtime/new.md"]}})
        candidate = self.commit("runtime declaration without a roster owner")
        for before, after in ((base, candidate), (candidate, base)):
            compared = inventory.compare(self.repo, before, after)
            self.assertEqual(compared["status"], "unsupported")
            self.assertFalse(compared["selection_complete"])
            self.assertEqual(compared["affected_skills"], [])
            unknown = [row for row in compared["unsupported"] if row["code"] == "unknown-owner"]
            self.assertEqual(len(unknown), 1)
            self.assertEqual(unknown[0]["owners"], ["unknown/owner"])
            self.assertEqual(unknown[0]["source"]["path"], matrix)
        discovered = inventory.discover(self.repo, candidate)
        self.assertTrue(any(row["code"] == "unknown-owner" and row["scope"] == "ordinary"
                            for row in discovered["diagnostics"]))

    def test_unknown_runtime_owner_covers_changes_to_its_declared_dependencies(self):
        matrix = "evals/control-plane-matrix.json"
        dependency = "runtime/unknown/input.md"
        self.write(matrix, {"skills": [], "runtime_dependencies": {"unknown:owner": ["runtime/unknown"]}})
        for change in ("bytes", "mode", "remove", "add"):
            with self.subTest(change=change):
                self.write(dependency, "Original runtime.\n")
                (self.repo / dependency).chmod(0o644)
                base = self.commit("unknown owner with a declared runtime directory " + change)
                changed_path = dependency
                if change == "bytes":
                    self.write(dependency, "Changed runtime.\n")
                elif change == "mode":
                    (self.repo / dependency).chmod(0o755)
                elif change == "remove":
                    (self.repo / dependency).unlink()
                else:
                    changed_path = "runtime/unknown/added.md"
                    self.write(changed_path, "Added runtime.\n")
                candidate = self.commit("change unknown owner's runtime " + change)
                self.assertEqual(inventory.compare(self.repo, base, candidate)["changed_paths"], [changed_path])
                for before, after in ((base, candidate), (candidate, base)):
                    compared = inventory.compare(self.repo, before, after)
                    self.assertEqual(compared["status"], "unsupported")
                    self.assertFalse(compared["selection_complete"])
                    self.assertEqual(compared["affected_skills"], [])
                    self.assertTrue(any(row["code"] == "unknown-owner" for row in compared["unsupported"]))
                    self.assertEqual(inventory.check(self.repo, before, after, "release/receipts")["status"], "fail")
        base = self.git("rev-parse", "HEAD")
        self.write("runtime/unrelated.md", "Unrelated runtime.\n")
        candidate = self.commit("change outside the unresolved dependency")
        self.assertEqual(inventory.check(self.repo, base, candidate, "release/receipts")["status"], "not-required")

    def test_unknown_production_runtime_owner_remains_outside_ordinary_selection(self):
        matrix = "evals/skill-routing-matrix.json"
        dependency = "runtime/production.md"
        self.write(matrix, {"skills": [], "runtime_dependencies": {"unknown:owner": [dependency]}})
        self.write(dependency, "Production runtime.\n")
        base = self.commit("separate production runtime with unknown owner")
        self.write(dependency, "Changed production runtime.\n")
        candidate = self.commit("change separate production runtime")
        checked = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual(checked["status"], "not-required")
        self.assertTrue(any(row["code"] == "unknown-owner" and row["scope"] == "production-release"
                            for row in checked["inventory_diagnostics"]["candidate"]))

    def test_multiple_matrix_rows_preserve_all_transitive_companions(self):
        matrix = "evals/control-plane-matrix.json"
        corpus = "evals/example/corpus.json"
        names = ("writing", "editing", "reading")
        self.write("plugins/example/topology.json", {"skills": {name: {"calls": []} for name in names}})
        self.write("plugins/example/skills/reading/SKILL.md", "Read.\n")
        self.write(corpus, {"scenarios": [{"id": name, "skill": name, "expectations": [name]} for name in names]})
        rows = [{"id": "example:" + name, "companions": ["example:editing"] if name == "writing" else [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": name}} for name in names]
        rows.append({**rows[1], "id": "example/editing"})
        self.write(matrix, {"skills": rows})
        base = self.commit("multiple editor declarations")
        rows[1]["companions"] = ["example:reading"]
        self.write(matrix, {"skills": rows})
        candidate = self.commit("first editor declaration adds a companion")
        expected = ["example/editing", "example/writing"]
        for before, after in ((base, candidate), (candidate, base)):
            compared = inventory.compare(self.repo, before, after)
            self.assertEqual(compared["affected_skills"], expected)
            self.assertEqual(compared["status"], "complete", compared["unsupported"])
        discovered = inventory.discover(self.repo, candidate)
        for name in ("writing", "editing"):
            self.assertIn("plugins/example/skills/reading/SKILL.md", discovered["skills"]["example/" + name]["behavior_inputs"])
        self.assertEqual(discovered["documents"][matrix]["raw"]["skills"], rows)

    def test_matrix_projection_keeps_full_source_freshness_in_descriptors_and_receipts(self):
        self.current_corpus()
        self.processing_sources()
        matrix = "evals/control-plane-matrix.json"
        corpus = "plugins/example/skills/writing/evals/evals.json"
        rows = [{"id": "example:writing", "entrypoint": "plugins/example/skills/writing/SKILL.md", "companions": [],
                 "scenario": {"kind": "simple-corpus", "source": corpus, "selector": 0, "id": 0}}]
        self.write(matrix, {"skills": rows})
        base = self.commit("prepared writer with matrix source")
        original = inventory.descriptor(self.repo, base, "example/writing")
        self.assertEqual(original["status"], "ready", original["diagnostics"])
        receipt = self.prepared_receipt(base)
        self.assertEqual(receipt["snapshot"]["inputs"][matrix]["sha256"],
                         hashlib.sha256((self.repo / matrix).read_bytes()).hexdigest())
        rows.append({**rows[0], "id": "example:editing", "entrypoint": "plugins/example/skills/editing/SKILL.md"})
        self.write(matrix, {"skills": rows})
        candidate = self.commit("independent editor matrix row")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], ["example/editing"])
        current = inventory.descriptor(self.repo, candidate, "example/writing")
        self.assertEqual(current["status"], "ready", current["diagnostics"])
        self.assertEqual(current["descriptor"], original["descriptor"])
        self.assertIn(matrix, current["descriptor"]["behavior_inputs"])
        checked = inventory.core.check(self.repo, {"schema_version": 1,
            "base_revision": candidate, "candidate_revision": candidate,
            "skills": [current["descriptor"]], "changed_skills": ["example/writing"], "inventory_complete": True},
            {"example/writing": json.dumps(receipt).encode()})
        self.assertEqual(checked["skills"][0]["status"], "fail")
        self.assertIn("stale evaluated input closure", checked["skills"][0]["reason"])

    def test_matrix_consumption_uses_observed_contextual_owner_coordinates(self):
        matrix = "evals/example/matrix.json"
        corpus = "evals/example/corpus.json"
        self.write(corpus, {"scenarios": [{"id": name, "skill": name, "expectations": [name]}
                                          for name in ("writing", "editing")]})
        rows = [
            {"id": "writing", "companions": ["example:editing"],
             "scenario": {"kind": "simple-corpus", "source": corpus, "selector": "writing"}},
            {"id": "example:editing", "companions": [],
             "scenario": {"kind": "simple-corpus", "source": corpus, "selector": "editing"}},
        ]
        for path in ("runtime/old.md", "runtime/new.md"):
            self.write(path, "Runtime input.\n")
        self.write(matrix, {"skills": rows, "runtime_dependencies": {"example:editing": ["runtime/old.md"]}})
        base = self.commit("matrix with contextual writer owner")
        self.write(matrix, {"skills": rows, "runtime_dependencies": {"example:editing": ["runtime/new.md"]}})
        candidate = self.commit("contextual owner's companion runtime changes")
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["affected_skills"], ["example/editing", "example/writing"])
        writer = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        self.assertIn("runtime/new.md", writer["behavior_inputs"])
        reference = next(record for record in writer["records"] if record["role"] == "scenario-reference")
        self.assertEqual(reference["id"], "writing")
        self.assertEqual(reference["pointer"], "/skills/0")

    def test_matrix_projection_keeps_unresolved_and_malformed_consumption_visible(self):
        self.current_corpus()
        matrix = "evals/control-plane-matrix.json"
        row = {"id": "example:writing", "companions": [], "scenario": {
            "kind": "simple-corpus", "source": "plugins/example/skills/writing/evals/evals.json", "selector": 0}}
        self.write(matrix, {"skills": [row]})
        base = self.commit("resolved scenario reference")
        row["scenario"]["selector"] = "absent"
        row["companions"] = ["example:absent"]
        self.write(matrix, {"skills": [row], "runtime_dependencies": {"example:writing": ["runtime/absent.md"]}})
        candidate = self.commit("unresolved scenario runtime and companion")
        compared = inventory.compare(self.repo, base, candidate)
        self.assertEqual(compared["affected_skills"], ["example/writing"])
        expected = {"scenario-selector-unresolved", "runtime-input-missing", "companion-unresolved"}
        self.assertTrue(expected <= {row["code"] for row in compared["inventory_diagnostics"]["candidate"]})
        described = inventory.descriptor(self.repo, candidate, "example/writing")
        self.assertEqual(described["status"], "unresolved")
        self.assertTrue(expected <= {row["code"] for row in described["diagnostics"]})
        checked = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual(checked["status"], "fail")
        self.assertEqual(checked["skills"][0]["diagnostics"], described["diagnostics"])
        self.write(matrix, {"skills": [row], "runtime_dependencies": False})
        malformed = self.commit("malformed runtime declaration")
        compared = inventory.compare(self.repo, base, malformed)
        self.assertEqual(compared["status"], "unsupported")
        self.assertEqual(compared["affected_skills"], ["example/writing"])
        self.assertIn("unsupported-corpus", [row["code"] for row in compared["unsupported"]])

    def test_declared_matrix_companions_supply_transitive_behavior_inputs(self):
        self.write("plugins/example/references/edit.md", "Edit carefully.\n")
        self.write("plugins/example/skills/editing/SKILL.md", "Read [edit](../../references/edit.md).\n")
        self.write("evals/example/corpus.json", {"scenarios": [
            {"id": "write", "expectations": ["Write."]}, {"id": "edit", "expectations": ["Edit."]}]})
        declarations = [
            {"id": "example:writing", "entrypoint": "plugins/example/skills/writing/SKILL.md", "companions": ["example:editing"],
             "scenario": {"kind": "simple-corpus", "source": "evals/example/corpus.json", "selector": "write", "id": "write"}},
            {"id": "example:editing", "entrypoint": "plugins/example/skills/editing/SKILL.md", "companions": [],
             "scenario": {"kind": "simple-corpus", "source": "evals/example/corpus.json", "selector": "edit", "id": "edit"}}]
        self.write("evals/control-plane-matrix.json", {"skills": declarations, "runtime_dependencies": {}})
        base = self.commit("declared composed inputs")
        discovered = inventory.discover(self.repo, base)["skills"]["example/writing"]
        self.assertIn("plugins/example/skills/editing/SKILL.md", discovered["behavior_inputs"])
        self.assertIn("plugins/example/references/edit.md", discovered["behavior_inputs"])
        self.assertEqual([record["id"] for record in discovered["records"] if record["role"] == "application"], ["write"])
        self.write("plugins/example/references/edit.md", "Edit precisely.\n")
        candidate = self.commit("companion behavior changed")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], ["example/editing", "example/writing"])

    def test_cli_exposes_immutable_discovery_comparison_and_unresolved_review_queue(self):
        path = "evals/example/skills/writing/evals.json"
        self.write(path, {"skill_name": "writing", "evals": [{"id": 0, "expectations": ["Original requirement."]}]})
        candidate = self.commit("unclassified application")
        script = Path(__file__).resolve().parents[1] / "scripts/behavior_eval_inventory.py"
        def run(*args):
            process = subprocess.run(["python", str(script), "--repository", str(self.repo), *args], capture_output=True, text=True)
            return process.returncode, json.loads(process.stdout)
        code, discovered = run("discover", "--revision", candidate)
        self.assertEqual(code, 0)
        self.assertEqual(discovered["revision"], candidate)
        code, compared = run("compare", "--base", self.base, "--candidate", candidate)
        self.assertEqual(code, 0)
        self.assertEqual(compared["affected_skills"], ["example/writing"])
        code, normalized = run("normalize", "--revision", candidate, "--skill", "example/writing")
        self.assertEqual(code, 1)
        self.assertEqual(normalized["status"], "unresolved")
        code, queue = run("proposals", "--revision", candidate, "--skill", "example/writing")
        self.assertEqual(code, 1)
        self.assertEqual(queue["expectations"][0]["original"], "Original requirement.")
        self.assertIsNone(queue["expectations"][0]["id"])
        self.assertIsNone(queue["expectations"][0]["severity"])
        self.assertEqual(queue["proposed_entries"], [])
        self.assertFalse((self.repo / inventory.EXPECTATION_MAP).exists())

    def test_nonregular_corpus_is_diagnostic_and_unselected_comparison_stays_noop(self):
        target = self.repo / "evals/example/skills/writing/evals.json"
        target.parent.mkdir(parents=True)
        target.symlink_to("elsewhere.json")
        base = self.commit("nonregular corpus")
        observed = inventory.discover(self.repo, base)
        self.assertIn("corpus-unavailable", [row["code"] for row in observed["skills"]["example/writing"]["diagnostics"]])
        self.write("scripts/tool.py", "# Tool only.\n")
        candidate = self.commit("unselected tool update")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["status"], "complete")

    def test_runner_documented_uppercase_placeholders_are_not_missing_resources(self):
        self.write("plugins/example/skills/writing/SKILL.md", "Read [contract](../../references/contract.md).\n")
        self.write("plugins/example/references/contract.md", "Example: `[files](FILES_URL)`. Read [real](real.md).\n")
        candidate = self.commit("link placeholder")
        observed = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        self.assertNotIn("plugins/example/references/FILES_URL", observed["behavior_inputs"])
        self.assertEqual([item["path"] for item in observed["diagnostics"] if item["code"] == "input-unavailable"], ["plugins/example/references/real.md"])

    def test_missing_local_resource_is_not_omitted_from_closure(self):
        self.write("plugins/example/skills/writing/SKILL.md", "Read [required](references/missing.md).\n")
        candidate = self.commit("missing local dependency")
        result = inventory.discover(self.repo, candidate)["skills"]["example/writing"]
        self.assertIn("plugins/example/skills/writing/references/missing.md", result["behavior_inputs"])
        self.assertIn("input-unavailable", [item["code"] for item in result["diagnostics"]])

    def test_topology_declared_external_resources_and_missing_paths_are_consumed(self):
        self.write("plugins/example/topology.json", {"skills": {
            "writing": {"references": ["references/shared.md"], "scripts": ["scripts/missing.py"]}, "editing": {}}})
        self.write("plugins/example/references/shared.md", "Shared behavior.\n")
        base = self.commit("explicit topology inputs")
        observed = inventory.discover(self.repo, base)["skills"]["example/writing"]
        self.assertIn("plugins/example/references/shared.md", observed["behavior_inputs"])
        self.assertIn("plugins/example/scripts/missing.py", observed["behavior_inputs"])
        self.assertIn("input-unavailable", [item["code"] for item in observed["diagnostics"]])
        self.write("plugins/example/references/shared.md", "Changed behavior.\n")
        candidate = self.commit("changed declared input")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"], ["example/writing"])

    def test_unknown_matrix_consumer_cannot_report_complete_selection(self):
        self.write("evals/example/corpus.json", {"scenarios": [{"id": "case", "skill": "writing", "expectations": ["Write."]}]})
        base = self.commit("owned source")
        self.write("evals/control-plane-matrix.json", {"skills": [{"id": "example:missing",
            "scenario": {"source": "evals/example/corpus.json", "kind": "simple-corpus", "selector": "case", "id": "case"}}]})
        candidate = self.commit("unknown matrix owner")
        result = inventory.compare(self.repo, base, candidate)
        self.assertFalse(result["selection_complete"])
        self.assertIn("unknown-owner", [item["code"] for item in result["unsupported"]])

    def test_nonregular_referenced_definition_is_a_selected_diagnostic(self):
        target = self.repo / "evals/control.json"
        target.parent.mkdir(parents=True)
        target.symlink_to("elsewhere.json")
        self.write("evals/routing.json", {"semantic_definition": {"path": "evals/control.json", "sha256": "0" * 64},
            "skills": [{"id": "example:writing", "cold_start": "Write.", "explicit": "$writing"}]})
        revision = self.commit("nonregular declared reference")
        result = inventory.discover(self.repo, revision)["skills"]["example/writing"]
        self.assertIn("reference-unavailable", [item["code"] for item in result["diagnostics"]])

    def test_projection_mapping_change_selects_its_old_and_new_consumer(self):
        self.write("release/provingkit/definition-v1.json", {"membership": {"members": [
            {"id": "artifact-customs", "content_identity": {"path": "release/plugin-content-locks/example.json"}}]}})
        self.write("plugins/artifact-customs/topology.json", {"skills": {"adopting": {}, "maintaining": {}}})
        for skill in ("adopting", "maintaining"):
            self.write(f"plugins/artifact-customs/skills/{skill}/SKILL.md", "Use the declared references.\n")
            self.write(f"plugins/artifact-customs/skills/{skill}/references/contract.md", "Contract.\n")
        self.write("plugins/artifact-customs/references/contract.md", "Contract.\n")
        self.write("scripts/validate_artifact_customs.py", "SKILL_REFERENCES = {'adopting': ['contract.md']}\n")
        base = self.commit("original projection consumer")
        self.write("scripts/validate_artifact_customs.py", "SKILL_REFERENCES = {'maintaining': ['contract.md']}\n")
        candidate = self.commit("new projection consumer")
        self.assertEqual(inventory.compare(self.repo, base, candidate)["affected_skills"],
                         ["artifact-customs/adopting", "artifact-customs/maintaining"])

    def list_renames(self, *names):
        self.write(RENAMES, {"schema_version": 1, "entries": [
            {"old": old, "new": new, "decision": DECISION} for old, new in names]})

    def move(self, old, new):
        if (self.repo / old).exists():
            (self.repo / new).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / old).rename(self.repo / new)

    def rename_plugin(self, old, new):
        """Move everything that carries a plugin's name, as a rename change does."""
        definition = json.loads((self.repo / inventory.DEFINITION).read_text())
        for member in definition["membership"]["members"]:
            if member["id"] == old:
                lock = member["content_identity"]["path"]
                member.update(id=new, content_identity={"path": lock.replace(old, new)})
                self.move(lock, lock.replace(old, new))
        self.write(inventory.DEFINITION, definition)
        for folder in ("plugins", "evals"):
            self.move(f"{folder}/{old}", f"{folder}/{new}")
        self.move(f"scripts/validate_{old.replace('-', '_')}.py", f"scripts/validate_{new.replace('-', '_')}.py")

    def rename_skill(self, plugin, old, new):
        for folder in ("plugins", "evals"):
            self.move(f"{folder}/{plugin}/skills/{old}", f"{folder}/{plugin}/skills/{new}")
        path = f"plugins/{plugin}/skills/{new}/evals/evals.json"
        self.write(path, {**json.loads((self.repo / path).read_text()), "skill_name": new})
        path = f"plugins/{plugin}/topology.json"
        skills = json.loads((self.repo / path).read_text())["skills"]
        self.write(path, {"skills": {new if name == old else name: node for name, node in skills.items()}})

    def review_maps(self, plugin):
        """Record both reviewed maps under the names that the plugin has in this commit."""
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [
            self.accepted_input([f"{plugin}/writing"], plugin, [f"evals/{plugin}/shared.md"])]})
        path = f"plugins/{plugin}/skills/writing/evals/evals.json"
        entry = {"source": {"path": path, "sha256": hashlib.sha256((self.repo / path).read_bytes()).hexdigest()},
            "pointer": "/evals/0/expectations/0", "id": "keep", "severity": "quality", "status": "accepted",
            "original": json.loads((self.repo / path).read_text())["evals"][0]["expectations"][0]}
        entry["review"] = {"decision": "accepted", "reference": "constructed-expectation",
            "mapping_sha256": inventory.corpora.mapping_digest(entry)}
        self.write(inventory.EXPECTATION_MAP, {"schema_version": 1, "entries": [entry]})

    def renamable_corpus(self):
        self.current_corpus()
        self.write("evals/example/shared.json", {"cases": [{"id": "shared"}]})
        self.write("evals/example/shared.md", "Shared input.\n")
        self.write("scripts/validate_example.py", "EXPECTED = 2\n")
        self.review_maps("example")
        return self.commit("complete corpus under the old name")

    def renamed_corpus(self):
        """Rename the plugin with its reviewed row; the caller adds any other change and commits."""
        base = self.renamable_corpus()
        self.rename_plugin("example", "surreal-example")
        self.review_maps("surreal-example")
        self.list_renames(("example", "surreal-example"))
        return base

    def test_renamed_plugin_with_a_reviewed_row_keeps_its_consumers(self):
        base = self.renamed_corpus()
        candidate = self.commit("rename the plugin and nothing else")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "complete", result["unsupported"])
        self.assertEqual(result["unsupported"], [])
        self.assertEqual(result["affected_skills"], [])
        self.assertEqual(result["applied_renames"], [
            {"old": "example", "new": "surreal-example", "decision": DECISION}])
        self.assertEqual(result["changed_paths"], sorted([
            inventory.DEFINITION, inventory.INPUT_MAP, inventory.EXPECTATION_MAP, RENAMES]))
        self.assertEqual(result["inventory_summary"]["base"]["skill_count"], 2)

    def test_one_changed_word_selects_the_renamed_skill_once_and_cites_candidate_paths(self):
        base = self.renamed_corpus()
        entrypoint = self.repo / "plugins/surreal-example/skills/writing/SKILL.md"
        entrypoint.write_text(entrypoint.read_text().replace("Do writing.", "Do careful writing."))
        candidate = self.commit("rename the plugin and change one skill")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "complete", result["unsupported"])
        self.assertEqual(result["affected_skills"], ["surreal-example/writing"])
        self.assertEqual({row["path"] for row in result["causes"]["surreal-example/writing"]},
                         {"plugins/surreal-example/skills/writing/SKILL.md"})

    def test_moved_file_with_another_mode_and_a_renamed_topology_call_each_select_their_skill(self):
        base = self.renamed_corpus()
        entrypoint = self.repo / "plugins/surreal-example/skills/writing/SKILL.md"
        entrypoint.chmod(0o755)
        mode = self.commit("rename with an executable entrypoint")
        self.assertEqual(inventory.compare(self.repo, base, mode)["affected_skills"], ["surreal-example/writing"])
        entrypoint.chmod(0o644)
        self.write("plugins/surreal-example/topology.json", {"skills": {
            "writing": {"calls": []}, "editing": {"calls": ["surreal-example:writing"]}}})
        call = self.commit("rename with a changed call")
        result = inventory.compare(self.repo, base, call)
        self.assertEqual(result["affected_skills"], ["surreal-example/editing"])
        self.assertEqual(result["causes"]["surreal-example/editing"], [
            {"path": "plugins/surreal-example/topology.json", "side": "both", "kind": "topology-consumption-change"}])

    def test_rename_without_a_committed_candidate_row_stays_unsupported(self):
        base = self.renamed_corpus()
        listed = (self.repo / RENAMES).read_text()
        (self.repo / RENAMES).unlink()
        unlisted = self.commit("rename without a row")
        self.write(RENAMES, listed)
        self.list_renames()
        empty = self.commit("rename with an empty list")
        self.write(RENAMES, listed)
        for candidate in (unlisted, empty):
            with self.subTest(candidate=candidate):
                result = inventory.compare(self.repo, base, candidate)
                self.assertEqual(result["status"], "unsupported")
                self.assertEqual(result["applied_renames"], [])
                self.assertEqual([row for row in result["unsupported"] if row["code"] == "removed-or-renamed-skill"], [
                    {"code": "removed-or-renamed-skill", "skill": "example/editing"},
                    {"code": "removed-or-renamed-skill", "skill": "example/writing"}])
                self.assertEqual(result["affected_skills"], ["example/editing", "example/writing",
                    "surreal-example/editing", "surreal-example/writing"])

    def test_renamed_plugin_that_drops_a_skill_still_reports_it(self):
        base = self.renamed_corpus()
        self.write("plugins/surreal-example/topology.json", {"skills": {"writing": {"calls": []}}})
        (self.repo / "plugins/surreal-example/skills/editing/SKILL.md").unlink()
        candidate = self.commit("rename and drop one skill")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["unsupported"], [
            {"code": "removed-or-renamed-skill", "skill": "surreal-example/editing"}])
        self.assertEqual(result["affected_skills"], ["surreal-example/editing"])
        checked = inventory.check_member(self.repo, base, candidate, "release/receipts", "surreal-example")
        self.assertEqual(checked["status"], "fail")
        self.assertEqual(checked["skills"][0]["diagnostics"][0]["code"], "unknown-skill")

    def test_corpus_folder_left_under_the_old_name_is_not_excused(self):
        base = self.renamed_corpus()
        self.move("evals/surreal-example", "evals/example")
        candidate = self.commit("rename without moving the corpora")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "unsupported")
        self.assertIn("evals/example/shared.json", result["changed_paths"])
        self.assertIn("evals/surreal-example/shared.json", result["changed_paths"])

    def test_rename_does_not_excuse_a_case_that_lost_its_owner(self):
        self.write("evals/example/suite.json", {"skill_name": "example:writing", "evals": [
            {"id": 1, "prompt": "Write.", "expectations": ["Keep facts."]}]})
        self.write("evals/example/unowned.json", {"evals": [
            {"id": 1, "prompt": "Write.", "expectations": ["Keep facts."]}]})
        base = self.commit("one owned case and one case without an owner")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        candidate = self.commit("move the case without updating the owner it names")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "unsupported")
        self.assertFalse(result["selection_complete"])
        self.assertEqual([(row["code"], row["side"], row["source"]["path"]) for row in result["unsupported"]],
                         [("unknown-owner", "candidate", "evals/surreal-example/suite.json"),
                          ("unresolved-owner", "candidate", "evals/surreal-example/suite.json")])

    MATRIX = "evals/control-plane-matrix.json"

    def assert_unchanged_matrix_is_not_excused(self, matrix, pointer, selected=("surreal-example/writing",)):
        """A matrix outside the plugin keeps the old owner; not even a passing receipt excuses that."""
        self.current_corpus()
        self.processing_sources()
        path = "plugins/example/skills/writing/evals/evals.json"
        cases = json.loads((self.repo / path).read_text())
        cases["evals"][0]["name"] = "write"
        self.write(path, cases)
        self.write("runtime/style.md", "Runtime input.\n")
        self.write(self.MATRIX, matrix)
        base = self.commit("matrix that names the skill")
        self.rename_plugin("example", "surreal-example")
        unlisted = self.commit("rename without a row")
        self.assertEqual({row["code"] for row in inventory.compare(self.repo, base, unlisted)["unsupported"]},
                         {"removed-or-renamed-skill"})
        self.list_renames(("example", "surreal-example"))
        source = self.commit("rename without updating the matrix")
        self.write("release/receipts/surreal-example/writing.json",
                   self.prepared_receipt(source, "surreal-example/writing"))
        candidate = self.commit("receipt for the renamed skill")

        checked = inventory.check(self.repo, base, candidate, "release/receipts")

        self.assertNotIn(self.MATRIX, checked["changed_paths"])
        self.assertEqual([(row["code"], row["side"], row["source"]["path"], row.get("pointer"), row["owners"])
                          for row in checked["unsupported"]],
                         [("unknown-owner", "candidate", self.MATRIX, pointer, ["example/writing"])])
        self.assertFalse(checked["selection_complete"])
        self.assertEqual([(row["skill"], row["status"]) for row in checked["skills"]],
                         [(skill, "pass") for skill in selected])
        self.assertEqual(checked["status"], "fail")

    def test_rename_does_not_excuse_an_old_runtime_owner_in_an_unchanged_matrix(self):
        self.assert_unchanged_matrix_is_not_excused(
            {"skills": [], "runtime_dependencies": {"example:writing": ["runtime/style.md"]}}, None)

    def test_rename_does_not_excuse_an_old_scenario_owner_in_an_unchanged_matrix(self):
        self.assert_unchanged_matrix_is_not_excused({"skills": [{"id": "example:writing", "scenario": {
            "source": "plugins/example/skills/writing/evals/evals.json", "kind": "skill-evals",
            "selector": "write"}}]}, "/skills/0")

    def test_rename_does_not_excuse_an_old_owner_beside_its_new_name(self):
        self.assert_unchanged_matrix_is_not_excused({"skills": [], "runtime_dependencies": {
            "example:writing": ["runtime/style.md"], "surreal-example:writing": ["runtime/style.md"]}}, None, selected=())

    def test_rename_does_not_excuse_an_old_owner_of_a_case_that_a_matrix_gives_to_its_new_name(self):
        """Before the rename the case has an unknown owner under the new name, and after it one under the old name."""
        self.write("evals/cases.json", {"scenarios": [{"id": "selected", "skill": "example:writing", "expectations": ["Keep."]}]})
        self.write(self.MATRIX, {"skills": [{"id": "surreal-example:writing", "scenario": {
            "source": "evals/cases.json", "kind": "simple-corpus", "selector": "selected"}}]})
        base = self.commit("a case under the old name and a scenario under the new one")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))

        result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

        self.assertEqual([(row["code"], row["side"], row["source"]["path"], row["owners"]) for row in result["unsupported"]],
                         [("unknown-owner", "candidate", "evals/cases.json", ["example/writing"])])

    def test_two_renames_do_not_excuse_an_old_skill_name_in_a_matrix_that_moved(self):
        """The moved row reads as the new plugin with the old skill, a name that neither roster has.

        A row beside it already gave that name before the rename, and that does not excuse it either.
        """
        self.current_corpus()
        self.processing_sources()
        self.write("evals/example/matrix.json", {"skills": [{"id": name, "scenario": {
            "source": "plugins/example/skills/writing/evals/evals.json", "kind": "skill-evals", "selector": "write"}}
            for name in ("writing", "surreal-example:writing")]})
        base = self.commit("plugin-relative matrix")
        self.rename_plugin("example", "surreal-example")
        self.rename_skill("surreal-example", "writing", "composing")
        self.list_renames(("example", "surreal-example"), ("surreal-example/writing", "surreal-example/composing"))
        source = self.commit("rename both without updating the matrix")
        self.write("release/receipts/surreal-example/composing.json",
                   self.prepared_receipt(source, "surreal-example/composing"))

        checked = inventory.check(self.repo, base, self.commit("receipt for the renamed skill"), "release/receipts")

        self.assertEqual([(row["code"], row["side"], row["source"]["path"], row["owners"])
                          for row in checked["unsupported"]],
                         [("unknown-owner", "candidate", "evals/surreal-example/matrix.json",
                           ["surreal-example/writing"])] * 2)
        self.assertEqual([(row["skill"], row["status"]) for row in checked["skills"]],
                         [("surreal-example/composing", "pass")])
        self.assertEqual(checked["status"], "fail")

    def test_rename_leaves_every_kind_of_older_unknown_owner_alone(self):
        scenario = {"source": "evals/scenarios/corpus.json", "kind": "simple-corpus", "selector": "selected"}
        self.write("evals/scenarios/corpus.json", {"scenarios": [{"id": "selected", "expectations": ["Keep."]}]})
        self.write(self.MATRIX, {"skills": [{"id": name, "scenario": scenario} for name in ("future:x", "example:retired")]})
        self.write("evals/example/matrix.json", {"skills": [{"id": "retired", "scenario": scenario}]})
        base = self.commit("three owners that the roster never had")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        candidate = self.commit("rename the plugin and nothing else")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual((result["status"], result["unsupported"]), ("complete", []))
        self.assertEqual({owner for row in result["inventory_diagnostics"]["candidate"]
                          if row["code"] == "unknown-owner" for owner in row["owners"]},
                         {"future/x", "example/retired", "surreal-example/retired"})

    def test_rename_reports_a_new_unknown_owner_and_leaves_older_ones_alone(self):
        older = {"unknown:owner": ["runtime/unknown.md"], "example:retired": ["runtime/unknown.md"]}
        self.write("runtime/unknown.md", "Runtime input.\n")
        self.write(self.MATRIX, {"skills": [], "runtime_dependencies": older})
        before = self.commit("two owners that the roster never had")
        self.write(self.MATRIX, {"skills": [], "runtime_dependencies": {
            **older, "example:writing": ["runtime/unknown.md"]}})
        beside = self.commit("a known owner beside them")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        renamed_beside = self.commit("rename without updating the known owner")
        self.write(self.MATRIX, {"skills": [], "runtime_dependencies": older})
        renamed = self.commit("rename with only the older owners")

        result = inventory.compare(self.repo, before, renamed)
        self.assertEqual((result["status"], result["unsupported"]), ("complete", []))
        self.assertEqual({tuple(row["owners"]) for row in result["inventory_diagnostics"]["candidate"]
                          if row["code"] == "unknown-owner"}, {("unknown/owner",), ("example/retired",)})
        result = inventory.compare(self.repo, beside, renamed_beside)
        self.assertEqual(result["status"], "unsupported")
        self.assertEqual([(row["code"], row["side"], row["owners"]) for row in result["unsupported"]],
                         [("unknown-owner", "candidate", ["example/writing"])])

    def test_base_side_inputs_of_a_renamed_plugin_are_compared_under_their_new_paths(self):
        """A base problem counts when its file changed, and that change is listed under the new path."""
        matrix = {"skills": [], "runtime_dependencies": {"unknown:owner": ["runtime/unknown.md"]}}
        self.write("runtime/unknown.md", "Runtime input.\n")
        self.write("evals/example/matrix.json", matrix)
        self.write("evals/example/retired.json", {"cases": []})
        self.write("evals/example/fixture.md", "Original fixture.\n")
        self.write("evals/example/cases.json", {"scenarios": [
            {"id": "unowned", "fixture_path": "fixture.md", "expectations": ["Keep."]}]})
        base = self.commit("unsupported and unowned inputs under the old name")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        renamed = self.commit("rename the plugin and nothing else")
        self.assertEqual(inventory.compare(self.repo, base, renamed)["unsupported"], [])
        for change, apply, expected in (
                ("remove the unknown owner",
                 lambda: self.write("evals/surreal-example/matrix.json", {"skills": []}),
                 ("unknown-owner", "evals/surreal-example/matrix.json")),
                ("delete the unsupported corpus",
                 lambda: (self.repo / "evals/surreal-example/retired.json").unlink(),
                 ("unsupported-corpus", "evals/surreal-example/retired.json")),
                ("change the unowned case's fixture",
                 lambda: self.write("evals/surreal-example/fixture.md", "Changed fixture.\n"),
                 ("unresolved-owner", "evals/surreal-example/cases.json"))):
            with self.subTest(change=change):
                apply()
                result = inventory.compare(self.repo, base, self.commit(change))
                self.assertEqual([(row["code"], row["path"] if "path" in row else row["source"]["path"])
                                  for row in result["unsupported"] if row["side"] == "base"], [expected])
                self.assertFalse(result["selection_complete"])
                # The base's own diagnostics still describe that commit as it is.
                self.assertIn("evals/example/matrix.json", [
                    row["source"]["path"] for row in result["inventory_diagnostics"]["base"]
                    if row["code"] == "unknown-owner"])
                self.git("reset", "-q", "--hard", renamed)

    def test_rename_onto_an_existing_folder_selects_the_skill_whichever_text_it_keeps(self):
        """Git lists one new name after the old one and the other before it."""
        for new, kept in (("surreal-example", "Do other writing.\n"), ("an-example", "Do writing.\n")):
            with self.subTest(new=new):
                self.git("reset", "-q", "--hard", self.base)
                path = f"plugins/{new}/skills/writing/SKILL.md"
                self.write(path, "Do other writing.\n")
                base = self.commit("a folder outside the Slate under the new name")
                self.git("rm", "-rq", f"plugins/{new}")
                self.rename_plugin("example", new)
                self.write(path, kept)
                self.list_renames(("example", new))

                result = inventory.compare(self.repo, base, self.commit("rename onto the folder that was there"))

                self.assertEqual(result["status"], "complete", result["unsupported"])
                self.assertEqual(result["affected_skills"], [f"{new}/writing"])
                self.assertIn(path, result["changed_paths"])

    def test_rename_selects_a_skill_that_takes_over_a_file_already_in_its_new_folder(self):
        """The file keeps its path and bytes, but it did not belong to the skill before."""
        plugin, skill = ("example", "surreal-example"), ("surreal-example/writing", "surreal-example/composing")
        for rows, stray, taken in (
                ([plugin], "plugins/surreal-example/skills/writing/notes.md",
                 "plugins/surreal-example/skills/writing/notes.md"),
                # The plugin's row moves this file, but only into the folder that the skill's row then takes.
                ([plugin, skill], "plugins/example/skills/composing/notes.md",
                 "plugins/surreal-example/skills/composing/notes.md")):
            with self.subTest(stray=stray):
                self.git("reset", "-q", "--hard", self.base)
                self.write(stray, "Notes.\n")
                base = self.commit("a file that no skill owns")
                self.git("rm", "-q", stray)
                self.rename_plugin("example", "surreal-example")
                if skill in rows:
                    self.move("plugins/surreal-example/skills/writing", "plugins/surreal-example/skills/composing")
                    self.write("plugins/surreal-example/topology.json", {"skills": {
                        "composing": {"calls": []}, "editing": {"calls": []}}})
                self.write(taken, "Notes.\n")
                self.list_renames(*rows)

                result = inventory.compare(self.repo, base, self.commit("rename onto the file"))

                self.assertEqual(result["status"], "complete", result["unsupported"])
                self.assertEqual(result["causes"], {taken.rsplit("/", 1)[0].replace("plugins/", "").replace("skills/", ""): [
                    {"path": taken, "side": side, "kind": "behavioral-input"} for side in ("base", "candidate")]})

    def test_rename_does_not_excuse_an_unsupported_corpus_that_shares_its_new_path(self):
        retired, supported = {"cases": []}, {"scenarios": []}
        for old, stray, sides in ((None, retired, ["base", "candidate"]), (retired, supported, ["base"])):
            with self.subTest(old=old, stray=stray):
                self.git("reset", "-q", "--hard", self.base)
                self.write("evals/surreal-example/cases.json", stray)
                if old:
                    self.write("evals/example/cases.json", old)
                base = self.commit("a corpus already under the new name")
                self.git("rm", "-rq", "evals")
                self.rename_plugin("example", "surreal-example")
                self.write("evals/surreal-example/cases.json", stray)
                self.list_renames(("example", "surreal-example"))

                result = inventory.compare(self.repo, base, self.commit("rename and keep that corpus"))

                self.assertEqual(result["unsupported"], [
                    {"code": "unsupported-corpus", "path": "evals/surreal-example/cases.json", "side": side}
                    for side in sides])
                self.assertFalse(result["selection_complete"])

    def test_rename_selects_a_skill_that_loses_one_of_two_matrices_at_the_same_new_path(self):
        self.write("runtime/style.md", "Runtime input.\n")
        self.write("evals/example/corpus.json", {"scenarios": [
            {"id": "selected", "skill": "writing", "expectations": ["Keep."]}]})
        self.write("evals/example/matrix.json", {"skills": [{"id": "writing", "scenario": {
            "source": "evals/example/corpus.json", "kind": "simple-corpus", "selector": "selected"}}]})
        self.write("evals/surreal-example/matrix.json", {
            "skills": [], "runtime_dependencies": {"example:writing": ["runtime/style.md"]}})
        base = self.commit("two matrices that name the skill")
        self.git("rm", "-rq", "evals/surreal-example")
        self.rename_plugin("example", "surreal-example")
        self.write("evals/surreal-example/matrix.json", {
            "skills": [], "runtime_dependencies": {"surreal-example:writing": ["runtime/style.md"]}})
        self.list_renames(("example", "surreal-example"))

        result = inventory.compare(self.repo, base, self.commit("rename and keep one matrix"))

        self.assertEqual(result["causes"], {"surreal-example/writing": [
            {"path": "evals/surreal-example/matrix.json", "side": "both", "kind": "matrix-consumption-change"}]})

    def test_rename_selects_a_skill_whose_linked_file_exists_only_afterwards(self):
        """The link already named the new path; the checker sees a symbolic link as a file of its own."""
        self.current_corpus()
        self.second_member()
        self.write("plugins/second/skills/reviewing/SKILL.md", "Read [the text](../../../surreal-example/shared.md).\n")
        start = self.commit("a link to a path that nothing holds yet")
        for symbolic in (False, True):
            with self.subTest(symbolic=symbolic):
                self.git("reset", "-q", "--hard", start)
                if symbolic:
                    (self.repo / "plugins/example/shared.md").symlink_to("skills/writing/SKILL.md")
                else:
                    self.write("plugins/example/shared.md", "Shared text.\n")
                base = self.commit("the file under the old name")
                self.rename_plugin("example", "surreal-example")
                self.list_renames(("example", "surreal-example"))

                result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

                self.assertNotIn("plugins/surreal-example/shared.md", result["changed_paths"])
                self.assertEqual(result["causes"], {"second/reviewing": [
                    {"path": "plugins/surreal-example/shared.md", "side": "candidate", "kind": "input-consumption-change"}]})

    def test_rename_does_not_excuse_an_input_that_an_unknown_owner_gains_or_loses(self):
        """The matrix, the unknown owners, and the bytes of the input all stay as they were.

        Each owner also has a scenario row, which is reported without any inputs, before the rename and after it.
        """
        old, new = "plugins/example/guide.md", "plugins/surreal-example/guide.md"
        for label, declared in (("gains", {"unknown:owner": [new]}), ("loses", {"unknown:owner": [old]}),
                                ("swap", {"unknown:first": [old], "unknown:second": [new]}),
                                ("swap between both names of a skill that the roster never had",
                                 {"example:retired": [old], "surreal-example:retired": [new]})):
            with self.subTest(label):
                self.git("reset", "-q", "--hard", self.base)
                self.write(old, "Runtime input.\n")
                self.write("evals/cases.json", {"scenarios": [{"id": "selected", "expectations": ["Keep."]}]})
                self.write(self.MATRIX, {"runtime_dependencies": declared, "skills": [{"id": owner, "scenario": {
                    "source": "evals/cases.json", "kind": "simple-corpus", "selector": "selected"}} for owner in declared]})
                base = self.commit("unknown owners with a scenario and a declared input")
                self.rename_plugin("example", "surreal-example")
                self.list_renames(("example", "surreal-example"))

                result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

                self.assertNotIn(new, result["changed_paths"])
                self.assertEqual([(row["code"], row["side"], row["owners"]) for row in result["unsupported"]],
                                 [("unknown-owner", "candidate", [owner.replace(":", "/")]) for owner in declared])
                self.assertFalse(result["selection_complete"])

    def test_rename_does_not_excuse_a_fixture_that_an_unowned_case_gains_or_loses(self):
        for name in ("surreal-example", "example"):
            with self.subTest(fixture_under=name):
                self.git("reset", "-q", "--hard", self.base)
                self.write("evals/example/fixture.md", "Fixture.\n")
                self.write("evals/cases.json", {"scenarios": [
                    {"id": "unowned", "fixture_path": f"{name}/fixture.md", "expectations": ["Keep."]}]})
                base = self.commit("a case without an owner outside the plugin's folders")
                self.rename_plugin("example", "surreal-example")
                self.list_renames(("example", "surreal-example"))

                result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

                self.assertEqual([(row["code"], row["side"], row["source"]["path"], row["pointer"])
                                  for row in result["unsupported"]],
                                 [("unresolved-owner", "candidate", "evals/cases.json", "/scenarios/0")])
                self.assertFalse(result["selection_complete"])

    def test_rename_does_not_excuse_an_unowned_case_whose_two_fixtures_trade_places(self):
        self.write("evals/example/fixture.md", "Fixture.\n")
        self.write("evals/shared/cases.json", {"scenarios": [{"id": "unowned", "expectations": ["Keep."], "fixture_paths": [
            f"{name}/fixture.md" for name in ("example", "surreal-example")]}]})
        base = self.commit("a case without an owner that gives one fixture under both names")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))

        result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

        self.assertEqual([(row["code"], row["side"]) for row in result["unsupported"]], [("unresolved-owner", "candidate")])

    def test_rename_does_not_excuse_a_case_that_an_unknown_owner_gains_or_loses(self):
        """The matrix still gives the path that the case left, or already gives the path that it reaches.

        A skill that the roster never had can also be written under both names, which is one name after the rename.
        """
        old, new = "evals/example/corpus.json", "evals/surreal-example/corpus.json"
        for label, owner, rows, expected in (
                ("gains", None, (("unknown:owner", new),), [("unknown-owner", self.MATRIX, "/skills/0"),
                                                            ("unknown-owner", new, "/scenarios/0"), ("unresolved-owner", new, "/scenarios/0")]),
                ("loses", None, (("unknown:owner", old),), [("unknown-owner", self.MATRIX, "/skills/0"),
                                                            ("unresolved-owner", new, "/scenarios/0")]),
                ("loses, beside its new name", "surreal-example:retired", (("example:retired", old),), [
                    ("unknown-owner", self.MATRIX, "/skills/0")]),
                ("swap between both names", None, (("example:retired", old), ("surreal-example:retired", new)), [
                    ("unknown-owner", self.MATRIX, "/skills/0"), ("unknown-owner", self.MATRIX, "/skills/1")])):
            with self.subTest(label):
                self.git("reset", "-q", "--hard", self.base)
                self.write(old, {"scenarios": [{"id": "selected", "skill": owner, "expectations": ["Keep."]}]})
                self.write(self.MATRIX, {"skills": [{"id": name, "scenario": {
                    "source": source, "kind": "simple-corpus", "selector": "selected"}} for name, source in rows]})
                base = self.commit("unknown owners with a scenario")
                self.rename_plugin("example", "surreal-example")
                self.list_renames(("example", "surreal-example"))

                result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

                self.assertEqual({row["side"] for row in result["unsupported"]}, {"candidate"})
                self.assertCountEqual([(row["code"], row["source"]["path"], row["pointer"]) for row in result["unsupported"]],
                                      expected)
                self.assertFalse(result["selection_complete"])

    def test_unowned_case_whose_missing_fixture_arrives_stays_reported_without_a_rename(self):
        """The base side names the declared path, although only the candidate has the file."""
        self.write("evals/cases.json", {"scenarios": [
            {"id": "unowned", "fixture_path": "fixture.md", "expectations": ["Keep."]}]})
        base = self.commit("a case without an owner or its fixture")
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [self.reviewed_input({
            "source": {"path": "evals/cases.json", "sha256": hashlib.sha256(
                (self.repo / "evals/cases.json").read_bytes()).hexdigest()},
            "pointer": "/scenarios/0", "owners": ["example/writing"], "role": "current-corpus",
            "behavior_inputs": [], "dependencies": []})]})
        self.write("evals/fixture.md", "Fixture.\n")

        result = inventory.compare(self.repo, base, self.commit("give the case an owner and its fixture"))

        self.assertEqual([(row["code"], row["side"]) for row in result["unsupported"]], [("unresolved-owner", "base")])

    def test_case_that_loses_its_entry_without_a_rename_selects_only_its_former_owner(self):
        self.write("evals/cases.json", {"scenarios": [{"id": "case", "expectations": ["Keep."]}]})
        self.map_case("evals/cases.json", "evals/cases.json", "/scenarios/0", "example/writing")
        base = self.commit("a case that an entry gives an owner")
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": []})

        result = inventory.compare(self.repo, base, self.commit("remove the entry"))

        self.assertEqual((result["status"], result["unsupported"]), ("complete", []))
        self.assertEqual(result["affected_skills"], ["example/writing"])

    def test_rename_selects_a_skill_whose_unchanged_files_still_name_the_old_path(self):
        self.current_corpus()
        self.second_member()
        self.processing_sources()
        self.write("evals/example/corpus.json", {"scenarios": [
            {"id": "selected", "skill": "writing", "expectations": ["Keep."]}]})
        self.write("evals/example/matrix.json", {"skills": [{"id": "writing", "scenario": {
            "source": "evals/example/corpus.json", "kind": "simple-corpus", "selector": "selected"}}]})
        self.write("plugins/example/shared.md", "Shared text.\n")
        self.write("plugins/second/skills/reviewing/SKILL.md", "Read [the text](../../../example/shared.md).\n")
        base = self.commit("a scenario path and a link into the plugin")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        candidate = self.commit("rename without updating either one")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["affected_skills"], ["second/reviewing", "surreal-example/writing"])
        self.assertEqual(result["causes"]["second/reviewing"], [
            {"path": "plugins/surreal-example/shared.md", "side": "base", "kind": "input-consumption-change"},
            {"path": "plugins/example/shared.md", "side": "candidate", "kind": "input-consumption-change"}])
        checked = inventory.check(self.repo, base, candidate, "release/receipts")
        self.assertEqual([(row["skill"], row["reason"]) for row in checked["skills"]], [
            (skill, "selected inventory is unresolved") for skill in result["affected_skills"]])

    def test_rename_selects_a_skill_whose_link_starts_to_work_as_its_runtime_input_disappears(self):
        """Both give one file under two paths, which the rename makes one path."""
        self.current_corpus()
        self.second_member()
        self.write("plugins/example/guide.md", "Guide.\n")
        self.write("plugins/second/skills/reviewing/SKILL.md", "Read [it](../../../surreal-example/guide.md).\n")
        self.write(self.MATRIX, {"skills": [], "runtime_dependencies": {"second:reviewing": ["plugins/example/guide.md"]}})
        base = self.commit("a runtime input under the old name and a link that gives the new one")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))

        result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

        self.assertEqual((result["status"], result["causes"]), ("complete", {"second/reviewing": [
            {"path": "plugins/surreal-example/guide.md", "side": "base", "kind": "input-consumption-change"}]}))

    def assert_gained_case_selects(self, base, skill, corpus, side="candidate"):
        """The file only moved and the skill already read it, so only the gained case can select."""
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        source = self.commit("rename the plugin and nothing else")

        checked = inventory.check(self.repo, base, source, "release/receipts")

        self.assertEqual((checked["unsupported"], checked["selection_complete"]), ([], True))
        self.assertNotIn(corpus, checked["changed_paths"])
        self.assertNotIn(inventory.INPUT_MAP, checked["changed_paths"])
        self.assertEqual(checked["causes"], {skill: [
            {"path": corpus, "side": side, "kind": "input-consumption-change"}]})
        self.assertEqual(checked["status"], "fail")
        self.assertEqual([(row["skill"], row["status"]) for row in checked["skills"]], [(skill, "fail")])
        self.assertIn(f"release/receipts/{skill}.json", checked["skills"][0]["reason"])

    def gained_corpus(self, *owners):
        self.current_corpus()
        self.second_member()
        self.processing_sources()
        self.write("evals/example/corpus.json", {"scenarios": [
            {"id": f"case-{index}", "prompt": "Write.", **({"skill": owner} if owner else {}),
             "expectations": [{"id": "keep", "text": "Keep facts.", "severity": "quality"}]}
            for index, owner in enumerate(owners)]})

    def test_rename_selects_a_skill_that_gains_a_case_already_written_for_its_new_name(self):
        self.gained_corpus("writing", "surreal-example:writing")
        base = self.commit("one plugin-relative case and one that gives the new name")
        path = "evals/surreal-example/corpus.json"
        self.assert_gained_case_selects(base, "surreal-example/writing", path)
        self.write(path, (self.repo / path).read_text().replace("Keep facts.", "Keep all facts."))
        # A file that changed as well already has its own cause.
        self.assertEqual(inventory.compare(self.repo, base, self.commit("change the cases too"))["causes"], {
            "surreal-example/writing": [{"path": path, "side": side, "kind": "behavioral-input"}
                                        for side in ("base", "candidate")]})

    def map_case(self, corpus, path, pointer, owner, role="current-corpus", **changes):
        """Record one accepted entry for a case of the corpus, at the path that the entry gives."""
        entry = self.reviewed_input({
            "source": {"path": path, "sha256": hashlib.sha256((self.repo / corpus).read_bytes()).hexdigest()},
            "pointer": pointer, "owners": [owner], "role": role, "behavior_inputs": [], "dependencies": []})
        self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [{**entry, **changes}]})

    def test_rename_selects_a_skill_that_gains_a_case_through_a_map_entry_for_the_new_path(self):
        self.gained_corpus("second:reviewing", None)
        self.map_case("evals/example/corpus.json", "evals/surreal-example/corpus.json", "/scenarios/1", "second/reviewing")
        base = self.commit("an entry of another plugin that gives the new path")
        self.assert_gained_case_selects(base, "second/reviewing", "evals/surreal-example/corpus.json")

    def test_unreviewed_entry_for_the_new_path_does_not_hide_a_gained_case(self):
        """Without a valid review the entry assigns nothing, so the skill that the case names still has to cover it."""
        self.gained_corpus("writing", "surreal-example:writing")
        start = self.commit("one plugin-relative case and one that gives the new name")
        for role, owner in (("reference-only", "second/reviewing"), ("current-corpus", "unknown/skill")):
            with self.subTest(role=role):
                self.git("reset", "-q", "--hard", start)
                self.map_case("evals/example/corpus.json", "evals/surreal-example/corpus.json", "/scenarios/1",
                              owner, role, review={})
                base = self.commit("an entry without a review that gives the new path")
                self.assert_gained_case_selects(base, "surreal-example/writing", "evals/surreal-example/corpus.json")

    def test_unreviewed_entry_for_the_new_path_still_selects_the_skill_whose_case_it_claims(self):
        self.gained_corpus("writing", "writing")
        self.map_case("evals/example/corpus.json", "evals/surreal-example/corpus.json", "/scenarios/1",
                      "second/reviewing", "reference-only", review={})
        base = self.commit("an entry without a review that gives the new path of one of the skill's two cases")
        self.assert_gained_case_selects(base, "surreal-example/writing", "evals/surreal-example/corpus.json", side="base")

    def test_unreviewed_entry_for_the_new_path_selects_the_skill_that_it_names_even_when_the_file_changed(self):
        """The skill does not read the file until the entry has its review, so the changed file alone does not select it."""
        self.gained_corpus("writing", "writing")
        self.map_case("evals/example/corpus.json", "evals/surreal-example/corpus.json", "/scenarios/1",
                      "second/reviewing", review={})
        base = self.commit("an entry without a review that gives the new path of a case to another plugin")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        path = "evals/surreal-example/corpus.json"
        gained = {"path": path, "side": "candidate", "kind": "input-consumption-change"}
        moved = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))
        self.assertEqual(moved["causes"]["second/reviewing"], [gained])
        self.write(path, (self.repo / path).read_text().replace("Keep facts.", "Keep all facts."))

        result = inventory.compare(self.repo, base, self.commit("change the cases too"))

        self.assertIn(path, result["changed_paths"])
        self.assertEqual(result["causes"], {"second/reviewing": [gained], "surreal-example/writing": [
            {"path": path, "side": side, "kind": "behavioral-input"} for side in ("base", "candidate")]})

    def test_rename_selects_a_skill_when_one_case_of_a_file_takes_the_place_of_another(self):
        """An entry without a review claims a case, but the case's own owner still has it. Each counts for itself."""
        before, after = "evals/example/corpus.json", "evals/surreal-example/corpus.json"
        for label, owners, entries, skill in (
                ("a claimed case for another", ("writing", "writing"),
                 ((before, 0, "second/reviewing"), (after, 1, "second/reviewing")), "second/reviewing"),
                ("an owned case for another", ("example:writing", "surreal-example:writing", "writing"),
                 ((before, 1, "example/writing"), (after, 0, "surreal-example/writing")), "surreal-example/writing"),
                ("an owned case for a claimed one", ("surreal-example:writing", "writing"),
                 ((before, 0, "example/writing"), (after, 0, "second/reviewing")), "surreal-example/writing")):
            with self.subTest(label):
                self.git("reset", "-q", "--hard", self.base)
                self.gained_corpus(*owners)
                claimed = []
                for path, index, owner in entries:
                    self.map_case(before, path, f"/scenarios/{index}", owner, review={})
                    claimed += json.loads((self.repo / inventory.INPUT_MAP).read_text())["entries"]
                self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": claimed})
                base = self.commit("entries without a review that give the old path and the new one")
                self.rename_plugin("example", "surreal-example")
                self.list_renames(("example", "surreal-example"))

                result = inventory.compare(self.repo, base, self.commit("rename the plugin and nothing else"))

                self.assertNotIn(after, result["changed_paths"])
                self.assertEqual([(cause["side"], cause["kind"]) for cause in result["causes"][skill] if cause["path"] == after],
                                 [("base", "input-consumption-change"), ("candidate", "input-consumption-change")])

    def test_rename_does_not_select_a_skill_when_only_a_neighbouring_matrix_row_changes(self):
        self.current_corpus()
        self.second_member()
        self.write("evals/cases.json", {"scenarios": [
            {"id": owner, "skill": owner, "expectations": ["Keep."]} for owner in ("second:reviewing", "surreal-example:writing")]})
        rows = [{"id": owner, "scenario": {"source": "evals/cases.json", "kind": "simple-corpus", "selector": owner}}
                for owner in ("surreal-example:writing", "second:reviewing")]
        self.write(self.MATRIX, {"skills": rows[1:]})
        base = self.commit("a matrix with one row")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        self.write(self.MATRIX, {"skills": rows})

        result = inventory.compare(self.repo, base, self.commit("rename the other plugin and add its row first"))

        self.assertIn(self.MATRIX, result["changed_paths"])
        self.assertEqual(result["affected_skills"], ["surreal-example/writing"])

    def test_rename_does_not_select_a_skill_that_gains_a_case_for_reference_only(self):
        self.gained_corpus("writing", None)
        self.map_case("evals/example/corpus.json", "evals/surreal-example/corpus.json", "/scenarios/1",
                      "second/reviewing", "reference-only")
        base = self.commit("a reviewed entry that gives the new path and asks for no run")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        checked = inventory.check(self.repo, base, self.commit("rename the plugin and nothing else"), "release/receipts")
        self.assertEqual((checked["unsupported"], checked["causes"], checked["status"]), ([], {}, "not-required"))

    def test_rename_selects_a_skill_whose_case_comes_or_goes_with_the_review_of_its_entry(self):
        self.gained_corpus()
        corpus = "evals/cases.json"
        self.write(corpus, {"scenarios": [
            {"id": "own", "skill": "second:reviewing", "expectations": ["Keep."]}, {"id": "mapped", "expectations": ["Keep."]}]})
        self.map_case(corpus, corpus, "/scenarios/1", "second/reviewing", review={})
        unreviewed = self.commit("a mapped case whose entry has no review")
        self.map_case(corpus, corpus, "/scenarios/1", "second/reviewing")
        reviewed = self.commit("a mapped case whose entry has its review")
        self.assertEqual(inventory.compare(self.repo, unreviewed, reviewed)["affected_skills"], [])
        for base, review, side in ((unreviewed, None, "candidate"), (reviewed, {}, "base")):
            with self.subTest(side=side):
                self.git("reset", "-q", "--hard", base)
                self.rename_plugin("example", "surreal-example")
                self.list_renames(("example", "surreal-example"))
                self.map_case(corpus, corpus, "/scenarios/1", "second/reviewing", **({} if review is None else {"review": review}))
                result = inventory.compare(self.repo, base, self.commit("rename and change the review"))
                self.assertEqual(result["causes"], {"second/reviewing": [
                    {"path": corpus, "side": side, "kind": "input-consumption-change"}]})

    def test_rename_does_not_excuse_a_mapping_that_was_not_reviewed_again(self):
        base = self.renamed_corpus()
        for path in (inventory.INPUT_MAP, inventory.EXPECTATION_MAP):
            reviewed = (self.repo / path).read_text()
            entry = json.loads(reviewed)["entries"][0]
            old = json.loads(self.git("show", f"{base}:{path}"))["entries"][0]
            review = entry["review"]
            variants = {
                "the review of the old names": {"review": old["review"]},
                "no review": {"review": {}},
                "another pointer and the old review": {"pointer": entry["pointer"][:-1] + "1", "review": old["review"]},
                "a review that is not an object": {"review": "accepted"},
                "a rejected decision": {"review": {**review, "decision": "rejected"}},
                "a blank reference": {"review": {**review, "reference": " "}},
                "no reference": {"review": {key: value for key, value in review.items() if key != "reference"}},
            }
            if path == inventory.INPUT_MAP:
                variants["old dependencies and the old review"] = {
                    "dependencies": old["dependencies"], "review": old["review"]}
                variants["the old source path and the old review"] = {
                    "source": old["source"], "review": old["review"]}
            else:
                variants["the old source path and the old review of another severity"] = {
                    "source": old["source"], "severity": "safety", "review": old["review"]}
                variants["left entirely as it was"] = old
            for label, fields in variants.items():
                with self.subTest(map=path, variant=label):
                    changed = {**entry, **fields}
                    self.write(path, {"schema_version": 1, "entries": [changed]})
                    result = inventory.compare(self.repo, base, self.commit(f"{path}: {label}"))
                    self.assertEqual(result["status"], "unsupported")
                    self.assertFalse(result["selection_complete"])
                    self.assertEqual(result["unsupported"], [{"code": "renamed-mapping-unreviewed", "path": path,
                        "source": changed["source"], "pointer": changed["pointer"]}])
            self.write(path, reviewed)
        result = inventory.compare(self.repo, base, self.commit("review both maps again"))
        self.assertEqual((result["status"], result["affected_skills"]), ("complete", []), result["unsupported"])

    def test_rename_does_not_excuse_a_reviewed_mapping_that_still_gives_an_old_path(self):
        """A review that matches what an entry says does not make the old name in it right."""
        self.current_corpus()
        self.second_member()
        self.write("evals/example/support.json", {"cases": [{"id": "support"}]})
        self.write("evals/example/note.md", "A note.\n")
        self.write("evals/other.json", {"cases": [{"id": "other"}]})
        self.write("evals/older.json", {"cases": [{"id": "older"}]})

        def entry(source, *dependencies):
            return self.reviewed_input({
                "source": {"path": source, "sha256": hashlib.sha256((self.repo / source).read_bytes()).hexdigest()},
                "pointer": "", "owners": ["second/reviewing"], "role": "current-support",
                "behavior_inputs": [], "dependencies": list(dependencies)})

        # Its review was missing before the rename, which gives it no old name to report.
        older = {**entry("evals/older.json"), "review": {}}

        def record(*entries):
            self.write(inventory.INPUT_MAP, {"schema_version": 1, "entries": [*entries, older]})

        support, other = entry("evals/example/support.json", "evals/example/note.md"), entry("evals/other.json", "evals/example/note.md")
        record(support, other)
        base = self.commit("two support entries owned by another plugin")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        moved = entry("evals/surreal-example/support.json", "evals/surreal-example/note.md")
        other_moved = entry("evals/other.json", "evals/surreal-example/note.md")
        for label, entries, left in (
                ("a support entry left as it was", (support, other_moved), support),
                ("a new review of an old dependency", (
                    kept := entry("evals/surreal-example/support.json", "evals/example/note.md"), other_moved), kept),
                ("an entry left as it was whose only old path is a dependency", (moved, other), other)):
            with self.subTest(label=label):
                record(*entries)
                result = inventory.compare(self.repo, base, self.commit(label))
                self.assertEqual(result["status"], "unsupported")
                self.assertFalse(result["selection_complete"])
                self.assertEqual(result["unsupported"], [{"code": "renamed-mapping-unreviewed",
                    "path": inventory.INPUT_MAP, "source": left["source"], "pointer": ""}])
        record(moved, other_moved)
        renamed = self.commit("review both entries again")
        result = inventory.compare(self.repo, base, renamed)
        self.assertEqual((result["status"], result["affected_skills"]), ("complete", []), result["unsupported"])

        # A later rename, with this one's row still listed, asks nothing of entries that it does not touch.
        self.rename_skill("surreal-example", "writing", "composing")
        self.list_renames(("example", "surreal-example"), ("surreal-example/writing", "surreal-example/composing"))
        result = inventory.compare(self.repo, renamed, self.commit("rename a skill that neither entry names"))
        self.assertEqual([row["old"] for row in result["applied_renames"]], ["surreal-example/writing"])
        self.assertEqual((result["status"], result["unsupported"]), ("complete", []))

    def test_matrix_that_moves_with_its_plugin_keeps_its_consumers(self):
        self.write("evals/scenarios/corpus.json", {"scenarios": [{"id": "selected", "expectations": ["Keep."]}]})
        self.write("evals/example/matrix.json", {"skills": [{"id": "writing", "scenario": {
            "source": "evals/scenarios/corpus.json", "kind": "simple-corpus", "selector": "selected"}}]})
        base = self.commit("plugin-relative matrix")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        renamed = self.commit("rename the plugin")
        result = inventory.compare(self.repo, base, renamed)
        self.assertEqual((result["status"], result["affected_skills"]), ("complete", []), result["causes"])
        self.write("evals/scenarios/corpus.json", {"scenarios": [{"id": "selected", "expectations": ["Change."]}]})
        changed = self.commit("change the scenario")
        self.assertEqual(inventory.compare(self.repo, base, changed)["affected_skills"], ["surreal-example/writing"])

    def test_renamed_skill_is_followed_alone_and_together_with_its_plugin(self):
        self.current_corpus()
        self.write("evals/example/skills/writing/notes.md", "Constructed notes.\n")
        base = self.commit("skill under its old name")
        self.rename_skill("example", "writing", "composing")
        self.list_renames(("example/writing", "example/composing"))
        alone = self.commit("rename one skill")
        result = inventory.compare(self.repo, base, alone)
        self.assertEqual(result["status"], "complete", result["unsupported"])
        # Its own cases name the skill, so the rename changes that one file.
        self.assertEqual(result["affected_skills"], ["example/composing"])
        self.assertEqual({row["path"] for row in result["causes"]["example/composing"]},
                         {"plugins/example/skills/composing/evals/evals.json"})
        self.assertEqual([row["new"] for row in result["applied_renames"]], ["example/composing"])
        self.assertNotIn("evals/example/skills/composing/notes.md", result["changed_paths"])

        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"), ("surreal-example/writing", "surreal-example/composing"))
        self.write("plugins/surreal-example/skills/composing/SKILL.md", "Compose.\n")
        both = self.commit("rename the plugin and the skill, and change the skill")
        result = inventory.compare(self.repo, base, both)
        self.assertEqual(result["status"], "complete", result["unsupported"])
        self.assertEqual(result["affected_skills"], ["surreal-example/composing"])
        self.assertEqual([row["new"] for row in result["applied_renames"]],
                         ["surreal-example", "surreal-example/composing"])

        self.list_renames(("example", "surreal-example"), ("example/writing", "example/composing"))
        stale = self.commit("name the skill's plugin by its old name")
        self.assertIn({"code": "removed-or-renamed-skill", "skill": "surreal-example/writing"},
                      inventory.compare(self.repo, base, stale)["unsupported"])

    def assert_refused(self, base, candidate, row, message):
        """A refused list renames nothing, names its row, and lets no check pass."""
        result = inventory.compare(self.repo, base, candidate)
        self.assertEqual(result["status"], "unsupported")
        self.assertFalse(result["selection_complete"])
        self.assertEqual(result["applied_renames"], [])
        refusals = [item for item in result["unsupported"] if item["code"] == "rename-list-refused"]
        self.assertIn(row, [item["row"] for item in refusals])
        self.assertTrue(any(item["row"] == row and message in item["message"] for item in refusals), refusals)
        self.assertEqual(inventory.check(self.repo, base, candidate, "release/receipts")["status"], "fail")

    def test_ambiguous_or_malformed_rename_lists_are_refused_and_name_the_row(self):
        def row(old, new, **fields):
            return {"old": old, "new": new, "decision": DECISION, **fields}
        base = self.renamed_corpus()
        rename = row("example", "surreal-example")
        for rows, named, message in (
                ([rename, row("example", "other")], row("example", "other"), "same old name"),
                ([rename, row("other", "surreal-example")], row("other", "surreal-example"), "same new name"),
                ([rename, row("surreal-example", "third")], rename, "is an old name"),
                ([rename, row("other", "other")], row("other", "other"), "is an old name"),
                ([rename, row("a/b", "a/c"), row("a/b", "a/d")], row("a/b", "a/d"), "same old name"),
                ([rename, row("a/b", "a/d"), row("a/c", "a/d")], row("a/c", "a/d"), "same new name"),
                ([rename, row("a/b", "a/c"), row("a/c", "a/d")], row("a/b", "a/c"), "is an old name"),
                ([rename, row("a", "b/c")], row("a", "b/c"), "two skills of one plugin"),
                ([rename, row("a/b", "c/b")], row("a/b", "c/b"), "two skills of one plugin"),
                ([rename, row("../a", "b")], row("../a", "b"), "two skills of one plugin"),
                ([row("example", "surreal-example", decision="agreed")],
                 row("example", "surreal-example", decision="agreed"), "decision link"),
                ([row("example", "surreal-example", note="extra")],
                 row("example", "surreal-example", note="extra"), "decision link"),
                (["example"], "example", "decision link")):
            with self.subTest(rows=rows):
                self.write(RENAMES, {"schema_version": 1, "entries": rows})
                self.assert_refused(base, self.commit("list under test"), named, message)
        for document, message in (("not JSON", "invalid"), ({"schema_version": 2, "entries": [rename]}, "schema_version 1"),
                                  ({"schema_version": True, "entries": [rename]}, "schema_version 1"),
                                  ({"schema_version": 1.0, "entries": [rename]}, "schema_version 1"),
                                  ({"schema_version": 1, "entries": {}}, "entries array"), ([rename], "entries array")):
            with self.subTest(document=document):
                self.write(RENAMES, document)
                self.assert_refused(base, self.commit("document under test"), None, message)

    def test_rows_that_contradict_either_roster_are_refused(self):
        self.current_corpus()
        self.second_member()
        base = self.commit("two members")
        for old, new, message in (
                ("example", "second", "already in the base"), ("example", "third", "still in the candidate"),
                ("example/writing", "example/editing", "already in the base"),
                ("example/writing", "example/composing", "still in the candidate")):
            with self.subTest(old=old, new=new):
                self.list_renames((old, new))
                self.assert_refused(base, self.commit("contradicted row"),
                                    {"old": old, "new": new, "decision": DECISION}, message)

    def test_row_left_in_place_after_the_rename_has_no_effect(self):
        self.renamed_corpus()
        base = self.commit("already renamed")
        self.write("plugins/surreal-example/skills/writing/SKILL.md", "Write accurately.\n")
        candidate = self.commit("later ordinary change")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "complete", result["unsupported"])
        self.assertEqual(result["applied_renames"], [])
        self.assertEqual(result["affected_skills"], ["surreal-example/writing"])
        self.assertEqual(result["changed_paths"], ["plugins/surreal-example/skills/writing/SKILL.md"])

    # Each member's validator, and each skill's copies with the shared files they come from.
    SHARING = {
        "mergecraft": ("MARKDOWN_AUTHORING_SOURCE = 'skills/authoring/references/contract.md'\n"
                       "MARKDOWN_AUTHORING_PROJECTIONS = {'describing': 'references/authoring.md'}\n",
                       {"authoring": {}, "describing": {
                           "references/authoring.md": "skills/authoring/references/contract.md"}}),
        "artifact-customs": ("SKILL_REFERENCES = {'adopting': ['contract.md']}\n",
                             {"adopting": {"references/contract.md": "references/contract.md"}, "assessing": {}}),
        "tricritical": ("SHARED_INPUT_BOUNDARY_PATH: str = 'references/input.md'\n"
                        "SHARED_INVOCATION_BOUNDARY_PATH = 'references/invocation.md'\n"
                        "SHARED_OUTPUT_CONTRACT_PATH = 'references/output.md'\n"
                        "REVIEW_OUTPUT_SKILLS = ('intent',)\n",
                        {"intent": {f"references/{name}.md": f"references/{name}.md"
                                    for name in ("input", "invocation", "output")},
                         "loop": {f"references/{name}.md": f"references/{name}.md"
                                  for name in ("input", "invocation")}}),
    }
    NEW_NAMES = {"mergecraft": "surreal-mergecraft", "artifact-customs": "surreal-customs",
                 "tricritical": "surreal-tricritical"}

    def sharing_members(self):
        self.write(inventory.DEFINITION, {"membership": {"members": [
            {"id": plugin, "content_identity": {"path": f"release/plugin-content-locks/{plugin}.json"}}
            for plugin in self.SHARING]}})
        for plugin, (validator, skills) in self.SHARING.items():
            self.write(f"scripts/validate_{plugin.replace('-', '_')}.py", validator)
            self.write(f"release/plugin-content-locks/{plugin}.json", {})
            self.write(f"plugins/{plugin}/topology.json", {"skills": {skill: {} for skill in skills}})
            for skill, copies in skills.items():
                self.write(f"plugins/{plugin}/skills/{skill}/SKILL.md", f"Do {skill}.\n")
                for copy, shared in copies.items():
                    for path in (shared, f"skills/{skill}/{copy}"):
                        self.write(f"plugins/{plugin}/{path}", "Shared text.\n")

    def sharing_links(self, names):
        return {f"{names[plugin]}/{skill}": {
            f"plugins/{names[plugin]}/skills/{skill}/{copy}": f"plugins/{names[plugin]}/{shared}"
            for copy, shared in copies.items()}
            for plugin, (_, skills) in self.SHARING.items() for skill, copies in skills.items()}

    def rename_sharing_members(self):
        for old, new in self.NEW_NAMES.items():
            self.rename_plugin(old, new)
        self.list_renames(*self.NEW_NAMES.items())

    def test_shared_files_keep_their_links_and_consumers_across_a_rename(self):
        self.sharing_members()
        base = self.commit("shared files under old names")
        self.rename_sharing_members()
        renamed = self.commit("rename every sharing member")
        old_names = {plugin: plugin for plugin in self.SHARING}
        for revision, names in ((base, old_names), (renamed, self.NEW_NAMES)):
            observed = inventory.discover(self.repo, revision)["skills"]
            self.assertEqual({key: skill["projections"] for key, skill in observed.items()}, self.sharing_links(names))
            self.assertEqual([row for skill in observed.values() for row in skill["diagnostics"]], [])
        result = inventory.compare(self.repo, base, renamed)
        self.assertEqual((result["status"], result["affected_skills"]), ("complete", []), result["causes"])

        for plugin, shared, consumers in (
                ("mergecraft", "skills/authoring/references/contract.md", ("authoring", "describing")),
                ("artifact-customs", "references/contract.md", ("adopting",)),
                ("tricritical", "references/input.md", ("intent", "loop")),
                ("tricritical", "references/invocation.md", ("intent", "loop")),
                ("tricritical", "references/output.md", ("intent",))):
            with self.subTest(shared=shared, plugin=plugin):
                new = self.NEW_NAMES[plugin]
                path = f"plugins/{new}/{shared}"
                self.write(path, "Changed shared text.\n")
                changed = self.commit("change one shared file alone")
                compared = inventory.compare(self.repo, base, changed)
                self.assertEqual(compared["affected_skills"], [f"{new}/{skill}" for skill in consumers])
                linked = [skill for skill in consumers if self.SHARING[plugin][1][skill]]
                for skill in linked:
                    drift = [row for row in inventory.discover(self.repo, changed)["skills"][f"{new}/{skill}"]
                             ["diagnostics"] if row["code"] == "projection-bytes-mismatch"]
                    self.assertEqual([row["canonical"] for row in drift], [path])
                self.write(path, "Shared text.\n")
                self.commit("restore the shared file")

    def test_rename_selects_a_skill_that_gains_or_loses_its_shared_file(self):
        """The unchanged validator already gives the renamed skill's folder, or still gives the old one."""
        self.sharing_members()
        behind = self.commit("a shared file declared where it is")
        validator, path = "scripts/validate_mergecraft.py", "plugins/mergecraft/skills/composing/references/contract.md"
        self.write(validator, (self.repo / validator).read_text().replace("authoring/references", "composing/references"))
        ahead = self.commit("a shared file declared where the renamed skill will have it")
        for base, causes in ((ahead, [{"path": path, "side": "candidate", "kind": "input-consumption-change"}]),
                             (behind, [{"path": path, "side": "base", "kind": "input-consumption-change"},
                                       {"path": validator, "side": "both", "kind": "projection-consumption-change"}])):
            with self.subTest(side=causes[0]["side"]):
                self.git("reset", "-q", "--hard", base)
                self.move("plugins/mergecraft/skills/authoring", "plugins/mergecraft/skills/composing")
                self.write("plugins/mergecraft/topology.json", {"skills": {"composing": {}, "describing": {}}})
                self.list_renames(("mergecraft/authoring", "mergecraft/composing"))

                result = inventory.compare(self.repo, base, self.commit("rename the skill and nothing else"))

                self.assertTrue({path, validator}.isdisjoint(result["changed_paths"]))
                self.assertEqual((result["status"], result["causes"]), ("complete", {"mergecraft/describing": causes}))

    def test_declared_shared_files_that_link_no_skill_are_reported(self):
        for plugin, declaration, constants in (
                ("mergecraft", "MARKDOWN_AUTHORING_PROJECTIONS = {'writing-elsewhere': 'references/authoring.md'}\n"
                 "MARKDOWN_AUTHORING_SOURCE = 'references/contract.md'\n",
                 ["MARKDOWN_AUTHORING_PROJECTIONS", "MARKDOWN_AUTHORING_SOURCE"]),
                ("artifact-customs", "SKILL_REFERENCES = {'writing-elsewhere': ['contract.md']}\n", ["SKILL_REFERENCES"]),
                ("artifact-customs", "SKILL_REFERENCES: dict = dict(adopting=['contract.md'])\n", ["SKILL_REFERENCES"]),
                ("tricritical", "SHARED_INPUT_BOUNDARY_PATH = '/'.join(('references', 'input.md'))\n",
                 ["SHARED_INPUT_BOUNDARY_PATH"]),
                ("tricritical", "REVIEW_OUTPUT_SKILLS = ('writing-elsewhere',)\n"
                 "SHARED_OUTPUT_CONTRACT_PATH = 'references/output.md'\n",
                 ["REVIEW_OUTPUT_SKILLS", "SHARED_OUTPUT_CONTRACT_PATH"])):
            with self.subTest(declaration=declaration):
                self.sharing_members()
                path = f"scripts/validate_{plugin.replace('-', '_')}.py"
                self.write(path, declaration)
                revision = self.commit("declaration that links no skill")
                observed = inventory.discover(self.repo, revision)["skills"]
                for key, skill in observed.items():
                    reported = [(row["path"], row["constants"]) for row in skill["diagnostics"]
                                if row["code"] == "shared-source-unlinked"]
                    self.assertEqual(reported, [(path, constants)] if skill["plugin"] == plugin else [], key)
        self.write("scripts/validate_tricritical.py", "SHARED_INPUT_BOUNDARY_PATH = (\n")
        broken = self.commit("validator that does not parse")
        with self.assertRaisesRegex(inventory.InventoryError, "cannot be parsed: scripts/validate_tricritical.py"):
            inventory.discover(self.repo, broken)

    def test_validator_left_under_the_old_name_is_reported(self):
        self.sharing_members()
        base = self.commit("shared files under old names")
        self.rename_sharing_members()
        self.move("scripts/validate_surreal_tricritical.py", "scripts/validate_tricritical.py")
        candidate = self.commit("rename without one validator")

        result = inventory.compare(self.repo, base, candidate)

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["unsupported"], [{"code": "renamed-validator-missing",
            "path": "scripts/validate_surreal_tricritical.py",
            "row": {"old": "tricritical", "new": "surreal-tricritical", "decision": DECISION}}])

    def test_kit_definition_is_read_from_its_known_path_at_each_commit(self):
        moved = "release/surreal-swarm/definition-v1.json"
        base = self.renamed_corpus()
        self.move(inventory.DEFINITION, moved)
        candidate = self.commit("rename the plugin and move the Kit definition")
        with mock.patch.object(inventory, "DEFINITION_PATHS", (moved, inventory.DEFINITION)):
            result = inventory.compare(self.repo, base, candidate)
            self.assertEqual((result["status"], result["affected_skills"]), ("complete", []), result["unsupported"])
            self.assertIn(moved, inventory.canonical_catalog(self.repo, candidate)["source_identities"])
            self.assertIn(moved, inventory.discover(self.repo, candidate)["skills"]["surreal-example/writing"]
                          ["dependencies"])
            self.assertEqual(inventory.check_member(
                self.repo, base, candidate, "release/receipts", "surreal-example")["status"], "not-required")
            self.write(inventory.DEFINITION, (self.repo / moved).read_text())
            both = self.commit("keep both definitions")
            with self.assertRaisesRegex(inventory.InventoryError, "more than one Kit definition"):
                inventory.compare(self.repo, base, both)
        with self.assertRaisesRegex(inventory.InventoryError, "input is unavailable: " + inventory.DEFINITION):
            inventory.discover(self.repo, candidate)

    def test_checks_across_a_rename_require_receipts_under_the_new_name(self):
        self.current_corpus()
        self.second_member()
        self.processing_sources()
        base = self.commit("two members under old names")
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        entrypoint = "plugins/surreal-example/skills/writing/SKILL.md"
        self.write(entrypoint, (self.repo / entrypoint).read_text() + "Check the facts.\n")
        source = self.commit("rename the plugin and change one skill")
        receipt = self.prepared_receipt(source, "surreal-example/writing")
        self.write("release/receipts/example/writing.json", receipt)
        old_name = self.commit("receipt under the old name")
        self.move("release/receipts/example", "release/receipts/surreal-example")
        candidate = self.commit("receipt under the new name")

        for result in (inventory.check(self.repo, base, candidate, "release/receipts"),
                       inventory.check_member(self.repo, base, candidate, "release/receipts", "surreal-example")):
            self.assertEqual(result["status"], "pass", result)
            self.assertEqual([row["skill"] for row in result["skills"]], ["surreal-example/writing"])
            self.assertEqual([row["old"] for row in result["applied_renames"]], ["example"])
        self.assertEqual(inventory.check_member(
            self.repo, base, candidate, "release/receipts", "second")["status"], "not-required")
        missing = inventory.check(self.repo, base, old_name, "release/receipts")
        self.assertEqual(missing["status"], "fail")
        self.assertIn("release/receipts/surreal-example/writing.json", missing["skills"][0]["reason"])
        with self.assertRaisesRegex(inventory.InventoryError, "example is now named surreal-example"):
            inventory.check_member(self.repo, base, candidate, "release/receipts", "example")

    def test_check_landed_follows_a_rename_from_the_retained_base(self):
        base = self.renamed_corpus()
        candidate = self.commit("rename the plugin and nothing else")
        context = {"contract": "provingkit.receipt-correspondence/v1", "original_base": base,
            "reviewed_head": candidate, "reviewed_target": base, "operation": "squash",
            "consumer_revision": base, "procedure_revision": base,
            "receipt_root": "release/receipts", "receipts": {}}
        landing = {"contract": context["contract"], "context_sha256": inventory.core.document_digest(context),
            "operation": "squash", "reviewed_head": candidate, "target_before": base, "candidate_revision": candidate}

        result = inventory.check_landed(self.repo, context=context, landing=landing)

        self.assertEqual(result["status"], "not-required", result)
        self.assertTrue(result["selection_complete"])
        for side in ("reviewed", "landed"):
            self.assertEqual([row["new"] for row in result["comparisons"][side]["applied_renames"]], ["surreal-example"])

    def test_retained_runs_are_reused_after_a_rename_only_for_identical_files(self):
        self.current_corpus()
        self.processing_sources()
        original = self.commit("evaluated under the old name")
        private = self.retained_original(original)
        self.rename_plugin("example", "surreal-example")
        self.list_renames(("example", "surreal-example"))
        renamed = self.commit("rename the plugin and nothing else")
        results = self.reconciliation_manifest(private, "surreal-example")

        receipt = inventory.reconcile(self.repo, renamed, "surreal-example/writing", results, renamed)

        self.assertEqual((receipt["snapshot"]["skill"]["plugin"], receipt["candidate_revision"]),
                         ("surreal-example", renamed))
        self.assertEqual({run["reconciliation"]["original_revision"] for run in receipt["runs"]}, {original})
        entrypoint = "plugins/surreal-example/skills/writing/SKILL.md"
        self.write(entrypoint, (self.repo / entrypoint).read_text().replace("Do writing.", "Do careful writing."))
        changed = self.commit("change one word of the renamed skill")
        with self.assertRaisesRegex(inventory.core.ReceiptError, "delivered input differs from current source"):
            inventory.reconcile(self.repo, changed, "surreal-example/writing", results, changed)

if __name__ == "__main__":
    unittest.main()
