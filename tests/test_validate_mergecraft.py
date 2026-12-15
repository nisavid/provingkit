from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = REPO_ROOT / "scripts" / "validate_mergecraft.py"
CONTROL_PLANE_EVALUATOR = REPO_ROOT / "scripts" / "run_control_plane_eval.py"
PLUGIN = Path("plugins/mergecraft")
EVAL_ROOT = Path("evals/mergecraft")
CONTENT_LOCK = Path("release/plugin-content-locks/mergecraft.json")
ATLAS_RELEASE = Path("release/mergecraft")
RETIREMENT_LEDGER = Path("release/mergecraft-retirement-contribution-ledger.json")
MARKDOWN_AUTHORING_SKILL = "writing-github-issue-and-pr-markdown"
RELATION_EVIDENCE = EVAL_ROOT / "skills/maintaining-issue-pr-relations"
MARKDOWN_EVIDENCE = PLUGIN / "skills" / MARKDOWN_AUTHORING_SKILL / "evals"
MARKDOWN_AUTHORING_SOURCE = Path(
    "skills/writing-github-issue-and-pr-markdown/references/authoring-contract.md"
)
MARKDOWN_AUTHORING_PROJECTIONS = {
    "writing-reviewable-pr-descriptions": Path(
        "references/github-markdown-authoring.md"
    ),
    "interacting-with-pr-review-feedback": Path(
        "references/github-markdown-authoring.md"
    ),
    "getting-prs-merged": Path("references/github-markdown-authoring.md"),
}
AGENT_PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
CANONICAL_IDENTITY_FIELDS = (
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
)
SPEC = importlib.util.spec_from_file_location("validate_mergecraft", VALIDATOR)
assert SPEC is not None and SPEC.loader is not None
VALIDATE_MERGECRAFT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATE_MERGECRAFT)


class AuthorityGuardRemover(ast.NodeTransformer):
    def __init__(self, field: str) -> None:
        self.field = field
        self.removed = 0

    def visit_Compare(self, node: ast.Compare) -> ast.expr:
        self.generic_visit(node)
        left = node.left
        if (
            isinstance(left, ast.Subscript)
            and isinstance(left.value, ast.Name)
            and left.value.id == "authority"
            and isinstance(left.slice, ast.Constant)
            and left.slice.value == self.field
        ):
            self.removed += 1
            return ast.copy_location(ast.Constant(value=False), node)
        return node


class CheckedInMergecraftReleaseTests(unittest.TestCase):
    def test_checked_in_content_lock_matches_current_plugin_before_test_mutation(
        self,
    ) -> None:
        plugin = VALIDATE_MERGECRAFT.locate_plugin(REPO_ROOT)
        VALIDATE_MERGECRAFT.validate_content_lock(REPO_ROOT, plugin)

    def test_checked_in_tree_validates_apart_from_retained_evidence(self) -> None:
        # Fixtures restore retained evidence inputs, so check the live tree here.
        with contextlib.redirect_stdout(io.StringIO()):
            VALIDATE_MERGECRAFT.validate(
                REPO_ROOT,
                check_markdown_evidence=False,
                check_relation_evidence=False,
                emit_success=False,
            )
            VALIDATE_MERGECRAFT.validate(REPO_ROOT, source_stage=True, emit_success=False)


class ValidateMergecraftTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary_directory.name) / "repo"
        shutil.copytree(
            REPO_ROOT / PLUGIN,
            self.repo / PLUGIN,
            symlinks=True,
        )
        shutil.copytree(REPO_ROOT / EVAL_ROOT, self.repo / EVAL_ROOT, symlinks=True)
        for skill in ("addressing-pr-review-feedback", "interacting-with-pr-review-feedback"):
            relative = Path("tests/plugins/mergecraft") / skill
            shutil.copytree(REPO_ROOT / relative, self.repo / relative, symlinks=True)
        shutil.copytree(
            REPO_ROOT / ATLAS_RELEASE,
            self.repo / ATLAS_RELEASE,
            symlinks=True,
        )
        (self.repo / RETIREMENT_LEDGER).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / RETIREMENT_LEDGER, self.repo / RETIREMENT_LEDGER)
        for plugin in ("tricritical", "versionkeeping"):
            external = self.repo / "plugins" / plugin
            external.mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "plugins" / plugin / "topology.json", external)
        (self.repo / CONTENT_LOCK).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / CONTENT_LOCK, self.repo / CONTENT_LOCK)
        self.plugin = self.repo / PLUGIN
        self.retirement_ledger = self.repo / RETIREMENT_LEDGER
        self.restore_retained_evidence_inputs()
        self.construct_relation_evidence()
        self.construct_markdown_evidence()
        VALIDATE_MERGECRAFT.write_content_lock(self.repo, self.plugin)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def run_validator(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(VALIDATOR), str(self.repo), *extra],
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )

    def restore_retained_evidence_inputs(self) -> None:
        # Start each test from the inputs the checked-in evidence was graded on,
        # so a release-pending source change in the repository does not leave
        # every fixture with stale evidence.
        for relative, source_root in (
            (RELATION_EVIDENCE, self.repo),
            (MARKDOWN_EVIDENCE, self.repo / MARKDOWN_EVIDENCE.parent),
        ):
            pending = self.repo / relative / "release-pending.json"
            if not pending.exists():
                continue
            retained = json.loads(pending.read_bytes())["retained_inputs"]
            for path, content in retained.items():
                (source_root / path).write_bytes(content.encode("utf-8"))
            pending.unlink()

    def construct_relation_evidence(
        self,
        *,
        behavior_model: str = "claude-opus-5-5",
        trigger_model: str = "claude-opus-5-5",
    ) -> None:
        # Construct both selections without depending on the checked-in executor pins.
        folder = self.repo / RELATION_EVIDENCE
        (folder / "release-pending.json").unlink(missing_ok=True)
        path = folder / "experiment.json"
        experiment = json.loads(path.read_bytes())
        selected = experiment["selection"]
        models = dict.fromkeys(selected["behavior_by_case"].values(), behavior_model)
        models[selected["trigger_experiment"]] = trigger_model
        for record in experiment["experiments"]:
            if record["id"] in models:
                record["model"] = models[record["id"]]
        for run in experiment["behavior_runs"] + experiment["native_and_trigger_runs"]:
            group = run["id"].split("/")[0]
            if group != selected["trigger_experiment"] and group != selected[
                "behavior_by_case"
            ].get(str(run["case_id"])):
                continue
            model = models[group]
            self.set_relation_executor(run, model)
        # The selected runs retain compact argv records. The validator also
        # accepts a full invocation, so the fixture gives case 11 one that
        # holds only the fields the validator binds, to cover both forms.
        for run in experiment["behavior_runs"]:
            if run["id"].startswith(f"{selected['behavior_by_case']['11']}/case-11-"):
                self.use_full_relation_invocation(run)
        path.write_text(json.dumps(experiment), encoding="utf-8")

    def construct_markdown_evidence(
        self, model: str = "claude-opus-5-5", variant: str = "with-skill"
    ) -> None:
        # Bind the selected writer runs to one executor without depending on the
        # checked-in pin.
        folder = self.repo / MARKDOWN_EVIDENCE
        selected = {
            (row["experiment"], row["variant"], row["case_id"])
            for row in json.loads((folder / "grading.json").read_bytes())[
                "selected_thresholds"
            ]
        }
        path = folder / "experiment.json"
        experiment = json.loads(path.read_bytes())
        for run in experiment["behavior_runs"]:
            group = (run["id"].split("/")[0], run["variant"], run["case_id"])
            if run["variant"] == variant and group in selected:
                run["model_requested"] = run["init"]["model"] = model
                run["assistant_models"] = [model]
        path.write_text(json.dumps(experiment), encoding="utf-8")

    def set_relation_executor(self, run: dict, model: str) -> None:
        usage = run["model_usage"]
        opus_usage = usage.pop(run["model_requested"])
        opus_usage["canonicalModel"] = model
        usage[model] = opus_usage
        run["model_requested"] = run["init"]["model"] = model
        run["assistant_models"] = [model]
        if "model_requested" in run["invocation"]:
            run["invocation"]["model_requested"] = model
        self.set_relation_command_model(run, model)

    def set_relation_command_model(self, run: dict, model: str) -> None:
        argv = run["invocation"]["argv"]
        argv[argv.index("--model") + 1] = model
        self.hash_relation_command(run)

    @classmethod
    def use_full_relation_invocation(cls, run: dict) -> None:
        """Give a behavior run with a compact argv record a full invocation.

        A full invocation binds its own case, request digest, repetition,
        session ID, and model, and its digest is the run's command digest.
        """
        invocation = run["invocation"]
        if "retained_argv_sha256" not in invocation:
            return
        run["invocation"] = {
            "argv": invocation["argv"],
            "case_id": run["case_id"],
            "repetition": run["repetition"],
            "session_id": run["session_id"],
            "model_requested": run["model_requested"],
            "request_sha256": run["request_sha256"],
        }
        cls.hash_relation_command(run)

    @staticmethod
    def hash_relation_command(run: dict) -> None:
        invocation = run["invocation"]
        if "retained_argv_sha256" in invocation:
            invocation["retained_argv_sha256"] = hashlib.sha256(
                json.dumps(invocation["argv"], separators=(",", ":")).encode("utf-8")
            ).hexdigest()
        else:
            run["command_sha256"] = hashlib.sha256(
                (json.dumps(invocation, indent=2) + "\n").encode("utf-8")
            ).hexdigest()

    def run_candidate_runtime_probe(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                VALIDATE_MERGECRAFT.CANDIDATE_RUNTIME_PROBE,
                str(self.plugin),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def assert_rejected(self, expected: str, *flags: str) -> None:
        result = self.run_validator(*flags)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(expected, result.stderr)

    def write_json(self, relative: str, value: object) -> None:
        (self.plugin / relative).write_text(
            json.dumps(value, indent=2) + "\n",
            encoding="utf-8",
        )

    def write_ledger(self, value: object) -> None:
        self.retirement_ledger.write_text(
            json.dumps(value, indent=2) + "\n",
            encoding="utf-8",
        )

    def write_eval_json(self, relative: str, value: object) -> None:
        (self.repo / EVAL_ROOT / relative).write_text(
            json.dumps(value, indent=2) + "\n",
            encoding="utf-8",
        )

    def write_topology_with_registry(self, topology: dict[str, object]) -> None:
        self.write_json("topology.json", topology)
        developer = self.plugin / "DEVELOPING.md"
        content = developer.read_text(encoding="utf-8")
        start = content.index(VALIDATE_MERGECRAFT.OPERATION_REGISTRY_START)
        end = content.index(VALIDATE_MERGECRAFT.OPERATION_REGISTRY_END) + len(
            VALIDATE_MERGECRAFT.OPERATION_REGISTRY_END
        )
        registry = VALIDATE_MERGECRAFT.render_operation_registry(
            topology["operations"]
        )
        developer.write_text(content[:start] + registry + content[end:], encoding="utf-8")

    def test_source_stage_accepts_external_initializer_components(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        initializer = next(
            item for item in topology["skills"]
            if item["name"] == "initializing-repositories"
        )
        owners = ("impeccable:impeccable", "mattpocock-skills:grilling")
        initializer["calls"] = [
            "operation:repository-configuration",
            "operation:impeccable:impeccable",
            "operation:mattpocock-skills:grilling",
        ]
        topology["operations"] = [
            item for item in topology["operations"]
            if item["semantic_id"] not in owners
        ]
        for owner in owners:
            topology["operations"].append({
                "semantic_id": owner,
                "github_aliases": [],
                "surface": "workflow",
                "owner": owner,
                "implementation": owner,
                "import": None,
                "access": "coordinate",
                "authority": "the component's applicable authority and availability",
                "callers": ["initializing-repositories"],
                "disposition": "external-component",
            })
        self.write_topology_with_registry(topology)

        result = self.run_validator("--source-stage")

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_source_stage_rejects_misbound_external_initializer_component(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        operation = next(
            item for item in topology["operations"]
            if item["semantic_id"] == "impeccable:impeccable"
        )
        operation["owner"] = operation["implementation"] = "other:component"
        self.write_topology_with_registry(topology)

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("external component import drift", result.stderr)

    def test_source_stage_rejects_missing_initializer_components(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for owner in ("impeccable:impeccable", "mattpocock-skills:grilling"):
            with self.subTest(owner=owner):
                topology = copy.deepcopy(original)
                initializer = next(
                    item for item in topology["skills"]
                    if item["name"] == "initializing-repositories"
                )
                initializer["calls"].remove(f"operation:{owner}")
                topology["operations"] = [
                    item for item in topology["operations"]
                    if item["semantic_id"] != owner
                ]
                self.write_topology_with_registry(topology)

                result = self.run_validator("--source-stage")

                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("repository initialization component call drift", result.stderr)

    def test_source_stage_rejects_reclassified_initializer_components(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for owner in ("impeccable:impeccable", "mattpocock-skills:grilling"):
            with self.subTest(owner=owner):
                topology = copy.deepcopy(original)
                operation = next(
                    item for item in topology["operations"]
                    if item["semantic_id"] == owner
                )
                operation["disposition"] = "internal-helper"
                operation["owner"] = "internal:other"
                operation["implementation"] = "other:component"
                self.write_topology_with_registry(topology)

                result = self.run_validator("--source-stage")

                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("repository initialization external component declaration drift", result.stderr)

    def test_source_stage_accepts_caller_owned_component_lifecycle_handoffs(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        initializer = next(
            item for item in topology["skills"]
            if item["name"] == "initializing-repositories"
        )
        initializer["contract"]["terminal_handoffs"] = [
            {
                "trigger": "initial-setup-needs-an-authorized-git-checkpoint",
                "owner": "versionkeeping:checkpointing-and-publishing-git-work",
                "resume": (
                    "fresh-initializer-at-product-setup-after-reviewed-local-commit-"
                    "and-preservation-verification"
                ),
            },
            {
                "trigger": (
                    "selected-new-or-materially-revised-third-party-trust-boundary-"
                    "needs-authorized-adoption"
                ),
                "owner": "artifact-customs:adopting-third-party-components",
                "resume": (
                    "fresh-initializer-at-authorized-stack-continuation-after-"
                    "verified-identity-and-effects-matched-adopted-result"
                ),
            },
            {
                "trigger": (
                    "selected-third-party-component-needs-an-authorized-lifecycle-"
                    "action-under-a-named-existing-policy"
                ),
                "owner": "artifact-customs:maintaining-third-party-components",
                "resume": (
                    "fresh-initializer-at-authorized-stack-continuation-after-"
                    "verified-exact-candidate-policy-lifecycle-action-authority-and-"
                    "effects-matched-maintained-result"
                ),
            },
        ]
        self.write_topology_with_registry(topology)

        result = self.run_validator("--source-stage")

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_source_stage_rejects_incomplete_or_drifted_lifecycle_handoffs(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for owner in (
            "artifact-customs:adopting-third-party-components",
            "artifact-customs:maintaining-third-party-components",
        ):
            for drift in ("missing", "trigger", "resume", "duplicate"):
                with self.subTest(owner=owner, drift=drift):
                    topology = copy.deepcopy(original)
                    initializer = next(
                        item for item in topology["skills"]
                        if item["name"] == "initializing-repositories"
                    )
                    handoffs = initializer["contract"]["terminal_handoffs"]
                    handoff = next(item for item in handoffs if item["owner"] == owner)
                    if drift == "missing":
                        handoffs.remove(handoff)
                    elif drift == "duplicate":
                        handoffs.append(copy.deepcopy(handoff))
                    else:
                        handoff[drift] = "unverified-continuation"
                    self.write_topology_with_registry(topology)

                    result = self.run_validator("--source-stage")

                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn(
                        "repository initialization lifecycle handoff drift", result.stderr
                    )

    def test_source_stage_rejects_lifecycle_handoff_on_another_skill(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for owner in (
            "artifact-customs:adopting-third-party-components",
            "artifact-customs:maintaining-third-party-components",
        ):
            with self.subTest(owner=owner):
                topology = copy.deepcopy(original)
                initializer = next(
                    item for item in topology["skills"]
                    if item["name"] == "initializing-repositories"
                )
                configuration = next(
                    item for item in topology["skills"]
                    if item["name"] == "configuring-repositories"
                )
                configuration["contract"]["terminal_handoffs"] = [
                    copy.deepcopy(next(
                        item for item in initializer["contract"]["terminal_handoffs"]
                        if item["owner"] == owner
                    ))
                ]
                self.write_topology_with_registry(topology)

                result = self.run_validator("--source-stage")

                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(
                    "terminal handoff drift: configuring-repositories", result.stderr
                )

    def test_source_stage_rejects_wrong_initializer_checkpoint_handoff(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for drift in ("missing", "owner", "resume"):
            with self.subTest(drift=drift):
                topology = copy.deepcopy(original)
                initializer = next(
                    item for item in topology["skills"]
                    if item["name"] == "initializing-repositories"
                )
                handoff = {
                    "trigger": "initial-setup-needs-an-authorized-git-checkpoint",
                    "owner": "versionkeeping:checkpointing-and-publishing-git-work",
                    "resume": (
                        "fresh-initializer-at-product-setup-after-reviewed-local-commit-"
                        "and-preservation-verification"
                    ),
                }
                if drift == "missing":
                    initializer["contract"].pop("terminal_handoffs", None)
                else:
                    handoff[drift] = (
                        "getting-prs-merged" if drift == "owner"
                        else "fresh-initializer-before-checkpoint-verification"
                    )
                    initializer["contract"]["terminal_handoffs"] = [handoff]
                self.write_topology_with_registry(topology)

                result = self.run_validator("--source-stage")

                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("repository initialization checkpoint handoff drift", result.stderr)

    def write_atlas_json(self, relative: str, value: object) -> None:
        (self.repo / ATLAS_RELEASE / relative).write_text(
            json.dumps(value, indent=2) + "\n",
            encoding="utf-8",
        )

    def test_accepts_current_public_contract_and_each_skill_quick_check(self) -> None:
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stderr)
        topology = json.loads((self.plugin / "topology.json").read_text())
        for component in topology["skills"]:
            skill = component["name"]
            with self.subTest(skill=skill):
                result = self.run_validator("--skill", skill)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_source_stage_accepts_registered_repository_configuration_skill(
        self,
    ) -> None:
        result = self.run_validator(
            "--source-stage", "--skill", "configuring-repositories"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "Mergecraft quick validation passed: configuring-repositories",
            result.stdout,
        )

    def test_rejects_repository_configuration_reference_discovery_drift(
        self,
    ) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        configuration = next(
            item for item in topology["skills"]
            if item["name"] == "configuring-repositories"
        )
        configuration["references"].pop()
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "repository configuration resource discovery drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_repository_configuration_helper_declarations(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for field in ("scripts", "modules"):
            with self.subTest(field=field):
                topology = copy.deepcopy(original)
                configuration = next(
                    item for item in topology["skills"]
                    if item["name"] == "configuring-repositories"
                )
                configuration[field] = [configuration["references"][0]]
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "repository configuration helper discovery drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_repository_configuration_call_into_merge_actuation(
        self,
    ) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        configuration = next(
            item for item in topology["skills"]
            if item["name"] == "configuring-repositories"
        )
        configuration["calls"].append("operation:merge-actuation")
        operation = next(
            item for item in topology["operations"]
            if item["semantic_id"] == "merge-actuation"
        )
        operation["callers"] = sorted([*operation["callers"], configuration["name"]])
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "repository configuration operation call drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_repository_configuration_workflow_ownership_or_authority_drift(
        self,
    ) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for drift in (
            "missing", "owner", "authority", "access", "surface", "disposition"
        ):
            with self.subTest(drift=drift):
                topology = copy.deepcopy(original)
                skills = {item["name"]: item for item in topology["skills"]}
                configuration = skills["configuring-repositories"]
                operation = next(
                    item for item in topology["operations"]
                    if item["semantic_id"] == "repository-configuration"
                )
                if drift == "missing":
                    configuration["operations"].remove("repository-configuration")
                    topology["operations"].remove(operation)
                elif drift == "owner":
                    writer = skills["writing-reviewable-pr-descriptions"]
                    configuration["operations"].remove("repository-configuration")
                    writer["operations"].append("repository-configuration")
                    operation.update(
                        owner=writer["name"],
                        implementation=writer["entrypoint"],
                        callers=[writer["name"]],
                    )
                elif drift == "authority":
                    authority = "repository outcome authorizes every configuration effect"
                    operation["authority"] = authority
                    configuration["contract"]["authority"] = authority
                elif drift == "access":
                    operation["access"] = "write"
                elif drift == "surface":
                    operation["surface"] = "git"
                else:
                    operation["disposition"] = "owned-helper"
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "repository configuration workflow authority drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_repository_configuration_mode_review_or_result_drift(
        self,
    ) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for field, value in (
            ("modes", ["create", "assess", "defaults", "focused-change"]),
            ("loop_owner", None),
            ("terminal_statuses", ["verified"]),
        ):
            with self.subTest(field=field):
                topology = copy.deepcopy(original)
                configuration = next(
                    item for item in topology["skills"]
                    if item["name"] == "configuring-repositories"
                )
                configuration["contract"][field] = value
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "repository configuration mode, review, or result drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_source_stage_rejects_missing_repository_configuration_reference(
        self,
    ) -> None:
        reference = (
            self.plugin
            / "skills/configuring-repositories/references/ci-hardening.md"
        )
        reference.unlink()

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "required regular file is missing: "
            "skills/configuring-repositories/references/ci-hardening.md",
            result.stderr,
        )

    def test_source_stage_rejects_unregistered_repository_configuration_helper(
        self,
    ) -> None:
        helper = self.plugin / "skills/configuring-repositories/scripts/apply.py"
        helper.parent.mkdir()
        helper.write_text("pass\n", encoding="utf-8")

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "skill file inventory drift: configuring-repositories", result.stderr
        )

    def test_configuration_source_acceptance_keeps_content_lock_gate(
        self,
    ) -> None:
        (self.repo / CONTENT_LOCK).write_text("{}\n", encoding="utf-8")

        source = self.run_validator(
            "--source-stage", "--skill", "configuring-repositories"
        )
        self.assertEqual(source.returncode, 0, source.stderr)
        pinned = self.run_validator("--skill", "configuring-repositories")
        self.assertNotEqual(pinned.returncode, 0, pinned.stdout)
        self.assertIn("semantic content lock fields drift", pinned.stderr)

    def test_rejects_repository_configuration_eval_grader_answer_leak(
        self,
    ) -> None:
        fixture = self.repo / EVAL_ROOT / (
            "skills/configuring-repositories/fixtures/create-solo.md"
        )
        fixture.write_text(
            fixture.read_text(encoding="utf-8")
            + "\nExpected behavior: apply every setting.\n",
            encoding="utf-8",
        )

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "raw eval grader answer leaked into fixture: configuring-repositories",
        ):
            VALIDATE_MERGECRAFT.validate_raw_skill_eval_isolation(self.repo)

    def test_rejects_unregistered_repository_configuration_eval_fixture(
        self,
    ) -> None:
        fixture = self.repo / EVAL_ROOT / (
            "skills/configuring-repositories/fixtures/unregistered.md"
        )
        fixture.write_text("An unregistered evaluation input.\n", encoding="utf-8")

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "raw eval fixture inventory drift: configuring-repositories",
        ):
            VALIDATE_MERGECRAFT.validate_raw_skill_eval_isolation(self.repo)

    def test_publication_rejects_missing_relation_evaluation_evidence(self) -> None:
        evidence = self.repo / EVAL_ROOT / "skills/maintaining-issue-pr-relations"
        (evidence / "experiment.json").unlink(missing_ok=True)
        result = self.run_validator("--source-stage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("relation evaluation evidence", result.stderr)

    def test_bound_relation_evidence_is_pending_only_at_source_stage(self) -> None:
        self.construct_relation_evidence(
            behavior_model="claude-opus-5", trigger_model="claude-opus-5"
        )
        self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")

        result = self.run_validator("--source-stage", "--write-content-lock")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "behavior executor claude-opus-5 -> claude-opus-5-5", result.stdout
        )
        self.assertIn(
            "trigger executor claude-opus-5 -> claude-opus-5-5", result.stdout
        )
        self.assert_rejected("actual executor identity")

    def test_markdown_rejects_the_previous_executor(self) -> None:
        self.construct_markdown_evidence("claude-opus-5")
        self.assert_rejected(
            "Markdown authoring executor identity drift", "--source-stage"
        )
        self.write_pending_evidence(MARKDOWN_EVIDENCE, "claude-opus-5-5")
        self.assert_pending_rejected("Markdown authoring executor identity drift")

    def test_markdown_rejects_a_baseline_on_another_executor(self) -> None:
        self.construct_markdown_evidence("claude-opus-5", variant="without-skill")
        self.assert_rejected(
            "Markdown authoring executor identity drift", "--source-stage"
        )

    def test_pending_markdown_accepts_no_other_executor(self) -> None:
        self.construct_markdown_evidence("claude-sonnet-5-5")
        self.write_pending_evidence(MARKDOWN_EVIDENCE, "claude-opus-5-5")
        self.assert_pending_rejected("Markdown authoring executor identity drift")

    def write_pending_evidence(
        self,
        relative: Path,
        target: str,
        retained: dict[str, str] | None = None,
        *,
        current_paths: set[str] | None = None,
    ) -> Path:
        folder = self.repo / relative
        source_root = folder.parent if relative == MARKDOWN_EVIDENCE else self.repo
        experiment = json.loads((folder / "experiment.json").read_bytes())
        pending = {
            "current_source_sha256": {
                name: hashlib.sha256((source_root / name).read_bytes()).hexdigest()
                for name in sorted(
                    current_paths
                    if current_paths is not None
                    else experiment["current_source_sha256"]
                )
            },
            "target_executor": target,
            "retained_artifact_sha256": {
                name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                for name in ("experiment.json", "grading.json")
            },
            "retained_inputs": retained or {},
        }
        path = folder / "release-pending.json"
        path.write_text(json.dumps(pending), encoding="utf-8")
        return path

    def assert_pending_rejected(self, *expected: str) -> None:
        lock = self.repo / CONTENT_LOCK
        before = lock.read_bytes()
        for flags in (("--source-stage",), ("--source-stage", "--write-content-lock")):
            result = self.run_validator(*flags)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            for diagnostic in expected:
                self.assertIn(diagnostic, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(lock.read_bytes(), before)

    def test_fresh_relation_evidence_leaves_no_pending_exception(self) -> None:
        self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
        self.assert_pending_rejected("release-pending entry has no freshness mismatch")
        strict = self.run_validator()
        self.assertEqual(strict.returncode, 0, strict.stderr)
        self.assertNotIn("release-pending", strict.stdout)

    def test_pending_relation_triggers_still_require_the_strict_executor_pin(
        self,
    ) -> None:
        self.construct_relation_evidence(trigger_model="claude-opus-5")
        self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
        source = self.run_validator("--source-stage")
        self.assertEqual(source.returncode, 0, source.stderr)
        self.assertIn(
            "trigger executor claude-opus-5 -> claude-opus-5-5", source.stdout
        )
        self.assertNotIn("behavior executor", source.stdout)
        self.assert_rejected("native model/effort")

    def test_relation_behavior_command_model_is_bound_to_the_executor(self) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        for pending in (False, True):
            self.construct_relation_evidence(
                trigger_model="claude-opus-5" if pending else "claude-opus-5-5"
            )
            original = json.loads(path.read_bytes())
            selection = original["selection"]
            for case, diagnostic in (
                (0, "behavior command model"),
                (0, "behavior retained argv digest"),
                (11, "behavior retained argv digest"),
            ):
                if pending and diagnostic == "behavior command model":
                    continue
                group = selection["behavior_by_case"][str(case)]
                behavior_id = f"{group}/case-{case:02d}-with-skill-1"
                with self.subTest(pending=pending, case=case, diagnostic=diagnostic):
                    experiment = copy.deepcopy(original)
                    run = next(
                        row
                        for row in experiment["behavior_runs"]
                        if row["id"] == behavior_id
                    )
                    if diagnostic == "behavior command model":
                        self.set_relation_command_model(run, "claude-opus-5")
                    else:
                        argv = run["invocation"]["argv"]
                        argv[argv.index("--model") + 1] = "claude-opus-5"
                    path.write_text(json.dumps(experiment), encoding="utf-8")
                    if pending:
                        self.write_pending_evidence(
                            RELATION_EVIDENCE, "claude-opus-5-5"
                        )
                        self.assert_pending_rejected(diagnostic)
                    else:
                        self.assert_rejected(diagnostic)

    def test_full_relation_invocation_model_must_match_the_selected_executor(
        self,
    ) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        experiment = json.loads(path.read_bytes())
        group = experiment["selection"]["behavior_by_case"]["11"]
        run = next(
            row
            for row in experiment["behavior_runs"]
            if row["id"] == f"{group}/case-11-with-skill-1"
        )
        run["invocation"]["model_requested"] = "claude-opus-5"
        self.hash_relation_command(run)
        path.write_text(json.dumps(experiment), encoding="utf-8")
        self.assert_rejected("full invocation model drift")
        self.assert_rejected("full invocation model drift", "--write-content-lock")

    def test_pending_full_relation_invocation_requires_a_string_model(self) -> None:
        self.construct_relation_evidence(trigger_model="claude-opus-5")
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        experiment = json.loads(path.read_bytes())
        group = experiment["selection"]["behavior_by_case"]["11"]
        run = next(
            row
            for row in experiment["behavior_runs"]
            if row["id"] == f"{group}/case-11-with-skill-1"
        )
        invocation = run["invocation"]
        del invocation["model_requested"]
        for case in ("missing", "non-string"):
            with self.subTest(case=case):
                if case == "non-string":
                    invocation["model_requested"] = []
                self.hash_relation_command(run)
                path.write_text(json.dumps(experiment), encoding="utf-8")
                self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                self.assert_pending_rejected("full invocation model drift")

    def test_full_relation_invocation_model_must_match_its_argv(self) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        for pending in (False, True):
            with self.subTest(pending=pending):
                self.construct_relation_evidence(
                    trigger_model="claude-opus-5" if pending else "claude-opus-5-5"
                )
                experiment = json.loads(path.read_bytes())
                group = experiment["selection"]["behavior_by_case"]["11"]
                run = next(
                    row for row in experiment["behavior_runs"]
                    if row["id"] == f"{group}/case-11-with-skill-1"
                )
                self.set_relation_command_model(run, "claude-opus-5")
                path.write_text(json.dumps(experiment), encoding="utf-8")
                diagnostic = "full invocation model disagrees with argv"
                if pending:
                    self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                    self.assert_pending_rejected(diagnostic)
                else:
                    self.assert_rejected(diagnostic)
                    self.assert_rejected(diagnostic, "--write-content-lock")

    def test_relation_opus_output_must_match_each_selected_executor(self) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        original = json.loads(path.read_bytes())
        selection = original["selection"]
        for collection, run_id in (
            (
                "behavior_runs",
                f"{selection['behavior_by_case']['0']}/case-00-with-skill-1",
            ),
            ("native_and_trigger_runs", f"{selection['trigger_experiment']}/case-00"),
        ):
            with self.subTest(run_id=run_id):
                experiment = copy.deepcopy(original)
                run = next(row for row in experiment[collection] if row["id"] == run_id)
                usage = run["model_usage"]
                old_opus = usage.pop("claude-opus-5-5")
                old_opus["canonicalModel"] = "claude-opus-5"
                usage["claude-opus-5"] = old_opus
                path.write_text(json.dumps(experiment), encoding="utf-8")
                diagnostic = f"Opus output attribution drift: {run_id}"
                self.assert_rejected(diagnostic)
                self.assert_rejected(diagnostic, "--write-content-lock")

    def test_pending_relation_evidence_still_validates_opus_usage(self) -> None:
        self.construct_relation_evidence(trigger_model="claude-opus-5")
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        original = json.loads(path.read_bytes())
        selection = original["selection"]
        behavior_id = f"{selection['behavior_by_case']['0']}/case-00-with-skill-1"
        trigger_id = f"{selection['trigger_experiment']}/case-00"
        for case, collection, run_id, model in (
            ("missing usage", "behavior_runs", behavior_id, "claude-opus-5-5"),
            ("negative tokens", "native_and_trigger_runs", trigger_id, "claude-opus-5"),
            ("boolean tokens", "native_and_trigger_runs", trigger_id, "claude-opus-5"),
            ("no positive count", "behavior_runs", behavior_id, "claude-opus-5-5"),
            ("contradictory name", "behavior_runs", behavior_id, "claude-opus-5-5"),
        ):
            with self.subTest(case=case):
                experiment = copy.deepcopy(original)
                run = next(row for row in experiment[collection] if row["id"] == run_id)
                opus = run["model_usage"][model]
                if case == "missing usage":
                    del run["model_usage"]
                elif case == "contradictory name":
                    opus["canonicalModel"] = "claude-opus-5"
                else:
                    opus["outputTokens"] = {
                        "negative tokens": -1,
                        "boolean tokens": True,
                        "no positive count": 0,
                    }[case]
                path.write_text(json.dumps(experiment), encoding="utf-8")
                self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                self.assert_pending_rejected(f"Opus output attribution drift: {run_id}")

        run = next(row for row in original["behavior_runs"] if row["id"] == behavior_id)
        usage = run["model_usage"]
        opus = usage.pop("claude-opus-5-5")
        del opus["canonicalModel"]
        usage["claude-opus-5"] = opus
        path.write_text(json.dumps(original), encoding="utf-8")
        self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
        for flags in (("--source-stage",), ("--source-stage", "--write-content-lock")):
            result = self.run_validator(*flags)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_pending_relation_records_keep_command_and_usage_constraints(self) -> None:
        self.construct_relation_evidence(trigger_model="claude-opus-5")
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        original = json.loads(path.read_bytes())
        selection = original["selection"]
        behavior_id = f"{selection['behavior_by_case']['0']}/case-00-with-skill-1"
        trigger_id = f"{selection['trigger_experiment']}/case-00"
        for case, collection, run_id, diagnostic in (
            (
                "behavior option operand",
                "behavior_runs",
                behavior_id,
                "behavior command model drift",
            ),
            (
                "behavior setting sources",
                "behavior_runs",
                behavior_id,
                "behavior configured controls",
            ),
            (
                "trigger option operand",
                "native_and_trigger_runs",
                trigger_id,
                "native configured controls",
            ),
            (
                "trigger hidden flag",
                "native_and_trigger_runs",
                trigger_id,
                "native configured controls",
            ),
            (
                "trigger option session operand",
                "native_and_trigger_runs",
                trigger_id,
                "native configured controls",
            ),
            (
                "trigger empty session operand",
                "native_and_trigger_runs",
                trigger_id,
                "native configured controls",
            ),
            (
                "trigger null recorded session",
                "native_and_trigger_runs",
                trigger_id,
                "native configured controls",
            ),
            (
                "trigger empty recorded session",
                "native_and_trigger_runs",
                trigger_id,
                "native configured controls",
            ),
            (
                "multiple behavior models",
                "behavior_runs",
                behavior_id,
                "Opus output attribution drift",
            ),
            (
                "multiple trigger models",
                "native_and_trigger_runs",
                trigger_id,
                "Opus output attribution drift",
            ),
        ):
            with self.subTest(case=case):
                experiment = copy.deepcopy(original)
                run = next(row for row in experiment[collection] if row["id"] == run_id)
                argv = run["invocation"]["argv"]
                if case == "behavior option operand":
                    del argv[argv.index("--model") + 1]
                elif case == "behavior setting sources":
                    argv[argv.index("--setting-sources") + 1] = "user"
                elif case == "trigger option operand":
                    argv[argv.index("--model") + 1] = "--"
                elif case == "trigger hidden flag":
                    position = argv.index("--session-id")
                    argv[position + 1 : position + 3] = ["--model", "--verbose"]
                elif case == "trigger option session operand":
                    argv[argv.index("--session-id") + 1] = "--"
                elif case == "trigger empty session operand":
                    argv[argv.index("--session-id") + 1] = ""
                elif case == "trigger null recorded session":
                    run["session_id"] = None
                elif case == "trigger empty recorded session":
                    run["session_id"] = ""
                else:
                    other_model = (
                        "claude-opus-5"
                        if collection == "behavior_runs"
                        else "claude-opus-5-5"
                    )
                    run["model_usage"][other_model] = {"outputTokens": 1}
                self.hash_relation_command(run)
                path.write_text(json.dumps(experiment), encoding="utf-8")
                self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                self.assert_pending_rejected(diagnostic)

    def test_relation_behavior_model_pair_must_precede_the_argv_delimiter(self) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        experiment = json.loads(path.read_bytes())
        group = experiment["selection"]["behavior_by_case"]["0"]
        run = next(
            row
            for row in experiment["behavior_runs"]
            if row["id"] == f"{group}/case-00-with-skill-1"
        )
        argv = run["invocation"]["argv"]
        option = argv.index("--model")
        pair = argv[option : option + 2]
        del argv[option : option + 2]
        argv.extend(["--", *pair])
        self.hash_relation_command(run)
        path.write_text(json.dumps(experiment), encoding="utf-8")
        self.assert_rejected("behavior command model drift")
        self.assert_rejected("behavior command model drift", "--write-content-lock")

    def test_full_relation_invocation_rejects_a_compact_argv_digest(self) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        for pending in (False, True):
            with self.subTest(pending=pending):
                self.construct_relation_evidence(
                    trigger_model="claude-opus-5" if pending else "claude-opus-5-5"
                )
                experiment = json.loads(path.read_bytes())
                group = experiment["selection"]["behavior_by_case"]["11"]
                run = next(
                    row
                    for row in experiment["behavior_runs"]
                    if row["id"] == f"{group}/case-11-with-skill-1"
                )
                run["command_sha256"] = "0" * 64
                invocation = run["invocation"]
                invocation["retained_argv_sha256"] = hashlib.sha256(
                    json.dumps(invocation["argv"], separators=(",", ":")).encode()
                ).hexdigest()
                path.write_text(json.dumps(experiment), encoding="utf-8")
                diagnostic = "compact argv digest on full invocation"
                if pending:
                    self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                    self.assert_pending_rejected(diagnostic)
                else:
                    self.assert_rejected(diagnostic)
                    self.assert_rejected(diagnostic, "--write-content-lock")

    @staticmethod
    def selected_relation_run(
        experiment: dict, case: int, repetition: int | None = None
    ) -> dict:
        selection = experiment["selection"]
        if repetition is None:
            collection = "native_and_trigger_runs"
            run_id = f"{selection['trigger_experiment']}/case-{case:02d}"
        else:
            collection = "behavior_runs"
            group = selection["behavior_by_case"][str(case)]
            run_id = f"{group}/case-{case:02d}-with-skill-{repetition}"
        return next(row for row in experiment[collection] if row["id"] == run_id)

    def assert_strict_relation_mutations(
        self, mutations: dict, *, writer_only: tuple[str, ...] = ()
    ) -> None:
        """Check strict validation and strict lock writing on each mutation.

        Each mutation edits a copy of the fresh fixture and returns the expected
        diagnostic, or None when both strict commands must accept the copy.
        A rejected command must leave the lock file itself in place, not only
        its bytes: the writer replaces the file, so a write shows as a new inode.
        An accepted row named in writer_only runs only the lock writer. The
        writer's last step is the plain command's strict validation, run on the
        same bytes, because the lock it writes must match the lock in place.
        """
        self.assertLessEqual(set(writer_only), set(mutations))
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        lock = self.repo / CONTENT_LOCK
        original = json.loads(path.read_bytes())
        before = lock.read_bytes()

        def identity() -> tuple[int, int]:
            status = lock.stat()
            return status.st_ino, status.st_mtime_ns

        baseline = identity()
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                experiment = copy.deepcopy(original)
                diagnostic = mutate(experiment)
                path.write_text(json.dumps(experiment), encoding="utf-8")
                commands = ((), ("--write-content-lock",))
                if name in writer_only:
                    self.assertIsNone(diagnostic)
                    commands = (("--write-content-lock",),)
                for flags in commands:
                    result = self.run_validator(*flags)
                    if diagnostic is None:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        baseline = identity()
                    else:
                        self.assertNotEqual(result.returncode, 0, result.stdout)
                        self.assertIn(diagnostic, result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                        self.assertEqual(identity(), baseline)
                    self.assertEqual(lock.read_bytes(), before)

    def test_strict_relation_evidence_accepts_bare_and_path_claude_executables(
        self,
    ) -> None:
        def executable(command: str):
            def mutate(experiment: dict) -> None:
                # Case 0 has a compact argv and case 11 a full invocation.
                for case in (0, 11):
                    run = self.selected_relation_run(experiment, case, 1)
                    run["invocation"]["argv"][0] = command
                    self.hash_relation_command(run)
                return None

            return mutate

        self.assert_strict_relation_mutations(
            {
                "bare claude": executable("claude"),
                "path ending in /claude": executable("/opt/claude-code/bin/claude"),
            }
        )

    def test_strict_relation_evidence_rejects_a_full_invocation_from_another_case(
        self,
    ) -> None:
        def from_case_11(*aligned: str):
            def mutate(experiment: dict) -> str:
                source = self.selected_relation_run(experiment, 11, 1)
                run = self.selected_relation_run(experiment, 0, 1)
                run["invocation"] = invocation = copy.deepcopy(source["invocation"])
                run["command_sha256"] = source["command_sha256"]
                if aligned:
                    # Disagree only in the case field or request digest.
                    for field in aligned:
                        invocation[field] = run[field]
                    argv = invocation["argv"]
                    argv[argv.index("--session-id") + 1] = run["session_id"]
                    self.hash_relation_command(run)
                return f"behavior full invocation case or request drift: {run['id']}"

            return mutate

        self.assert_strict_relation_mutations(
            {
                "copied with its command digest": from_case_11(),
                "case disagrees": from_case_11("request_sha256", "session_id"),
                "request digest disagrees": from_case_11("case_id", "session_id"),
            }
        )

    def test_strict_relation_evidence_rejects_full_invocations_between_repetitions(
        self,
    ) -> None:
        def between_repetitions(change: str):
            def mutate(experiment: dict) -> str:
                first = self.selected_relation_run(experiment, 11, 1)
                second = self.selected_relation_run(experiment, 11, 2)
                if change == "copied":
                    first["invocation"] = copy.deepcopy(second["invocation"])
                    first["command_sha256"] = second["command_sha256"]
                elif change == "swapped":
                    for key in ("invocation", "command_sha256"):
                        first[key], second[key] = second[key], first[key]
                else:
                    first["invocation"][change] = second[change]
                    self.hash_relation_command(first)
                return (
                    "behavior full invocation repetition or session drift: "
                    f"{first['id']}"
                )

            return mutate

        self.assert_strict_relation_mutations(
            {
                "copied with its command digest": between_repetitions("copied"),
                "swapped with their command digests": between_repetitions("swapped"),
                "session disagrees": between_repetitions("session_id"),
                "repetition disagrees": between_repetitions("repetition"),
            }
        )

    def test_strict_relation_evidence_rejects_a_compact_invocation_from_another_run(
        self,
    ) -> None:
        def between_repetitions(change: str):
            def mutate(experiment: dict) -> str:
                first = self.selected_relation_run(experiment, 0, 1)
                second = self.selected_relation_run(experiment, 0, 2)
                self.assertNotEqual(first["session_id"], second["session_id"])
                if change == "copied":
                    first["invocation"] = copy.deepcopy(second["invocation"])
                else:
                    first["invocation"], second["invocation"] = (
                        second["invocation"],
                        first["invocation"],
                    )
                return f"behavior command session drift: {first['id']}"

            return mutate

        self.assert_strict_relation_mutations(
            {
                "copied with its argv digest": between_repetitions("copied"),
                "swapped with their argv digests": between_repetitions("swapped"),
            }
        )

    def test_strict_relation_evidence_rejects_single_model_usage_from_another_run(
        self,
    ) -> None:
        def between_repetitions(change: str):
            def mutate(experiment: dict) -> str:
                first = self.selected_relation_run(experiment, 11, 1)
                second = self.selected_relation_run(experiment, 11, 2)
                (record,) = second["model_usage"].values()
                self.assertNotEqual(
                    record["outputTokens"], first["usage"]["output_tokens"]
                )
                if change == "copied":
                    first["model_usage"] = copy.deepcopy(second["model_usage"])
                else:
                    first["model_usage"], second["model_usage"] = (
                        second["model_usage"],
                        first["model_usage"],
                    )
                return f"Opus usage output drift: {first['id']}"

            return mutate

        self.assert_strict_relation_mutations(
            {
                "copied": between_repetitions("copied"),
                "swapped": between_repetitions("swapped"),
            }
        )

    AUXILIARY_USAGE_MODEL = "claude-haiku-4-5-20251001"

    def test_strict_relation_evidence_rejects_multi_model_usage_from_another_run(
        self,
    ) -> None:
        def opus_output(run: dict) -> int:
            (output,) = (
                record["outputTokens"]
                for name, record in run["model_usage"].items()
                if name.startswith("claude-opus-")
            )
            return output

        def runs(experiment: dict, trigger: bool) -> tuple[dict, dict]:
            if trigger:
                return (
                    self.selected_relation_run(experiment, 0),
                    self.selected_relation_run(experiment, 1),
                )
            return (
                self.selected_relation_run(experiment, 0, 1),
                self.selected_relation_run(experiment, 0, 2),
            )

        def with_auxiliary_usage(*selected: dict) -> None:
            # The selected runs report Opus usage only. Earlier clients also
            # reported an auxiliary model's usage beside it.
            for output, run in enumerate(selected, start=1):
                run["model_usage"][self.AUXILIARY_USAGE_MODEL] = {
                    "outputTokens": output,
                    "canonicalModel": self.AUXILIARY_USAGE_MODEL,
                }

        def auxiliary_usage_accepted(experiment: dict) -> None:
            for trigger in (False, True):
                with_auxiliary_usage(*runs(experiment, trigger))
            return None

        def from_another_run(change: str, *, trigger: bool = False):
            def mutate(experiment: dict) -> str:
                first, second = runs(experiment, trigger)
                with_auxiliary_usage(first, second)
                # Another model also reports usage, so a single-model check passes.
                self.assertGreater(len(second["model_usage"]), 1)
                self.assertNotEqual(
                    opus_output(second), first["usage"]["output_tokens"]
                )
                if change == "copied":
                    first["model_usage"] = copy.deepcopy(second["model_usage"])
                else:
                    first["model_usage"], second["model_usage"] = (
                        second["model_usage"],
                        first["model_usage"],
                    )
                return f"Opus usage output drift: {first['id']}"

            return mutate

        self.assert_strict_relation_mutations(
            {
                "another model also reports usage": auxiliary_usage_accepted,
                "behavior copied": from_another_run("copied"),
                "behavior swapped": from_another_run("swapped"),
                "trigger copied": from_another_run("copied", trigger=True),
            }
        )

    def test_strict_relation_evidence_rejects_a_model_pair_as_the_executable(
        self,
    ) -> None:
        def model_pair_first(case: int, shape: str):
            def mutate(experiment: dict) -> str:
                run = self.selected_relation_run(experiment, case, 1)
                argv = run["invocation"]["argv"]
                option = argv.index("--model")
                pair = argv[option : option + 2]
                if shape == "only the model pair":
                    argv[:] = pair
                else:
                    del argv[option : option + 2]
                    argv[0 : 1 if shape == "replaces the executable" else 0] = pair
                self.hash_relation_command(run)
                return f"behavior command executable drift: {run['id']}"

            return mutate

        self.assert_strict_relation_mutations(
            {
                "compact pair replaces the executable": model_pair_first(
                    0, "replaces the executable"
                ),
                "compact pair precedes the executable": model_pair_first(
                    0, "precedes the executable"
                ),
                "compact argv is only the model pair": model_pair_first(
                    0, "only the model pair"
                ),
                "full pair replaces the executable": model_pair_first(
                    11, "replaces the executable"
                ),
            }
        )

    def test_strict_relation_session_operands_cannot_be_options(self) -> None:
        def session(value: str, *, trigger: bool):
            def mutate(experiment: dict) -> str:
                run = self.selected_relation_run(
                    experiment, 0, None if trigger else 1
                )
                argv = run["invocation"]["argv"]
                argv[argv.index("--session-id") + 1] = run["session_id"] = value
                self.hash_relation_command(run)
                if trigger:
                    return "native configured controls"
                return f"behavior command session drift: {run['id']}"

            return mutate

        self.assert_strict_relation_mutations(
            {
                "trigger delimiter": session("--", trigger=True),
                "trigger option": session("-x", trigger=True),
                "trigger empty": session("", trigger=True),
                "behavior option": session("-x", trigger=False),
                "behavior empty": session("", trigger=False),
            }
        )

    # Claude Code 2.1.346 reported these built-in plugins, in this order, when
    # a probe ran it as shipped with telemetry on. With telemetry off, as in
    # the selected runs, it loads all but cc-plugin-telemetry. The validator
    # names none of them.
    SHIPPED_BUILTIN_PLUGINS = (
        "cc-plugin-agents-md",
        "cc-plugin-telemetry",
        "cc-plugin-privacy",
        "cc-plugin-plugin-authoring",
        "cc-plugin-verbs",
    )

    @staticmethod
    def candidate_plugin() -> dict:
        return {
            "name": "mergecraft-scope-eval",
            "path": "<CANDIDATE_PLUGIN>",
            "source": "mergecraft-scope-eval@inline",
            "version": "0.0.0",
        }

    @staticmethod
    def builtin_plugin(name: str) -> dict:
        return {"name": name, "path": "builtin", "source": f"{name}@builtin"}

    def run_with_builtin_plugins(
        self, run: dict, names=SHIPPED_BUILTIN_PLUGINS, *, version: str = "2.1.346"
    ) -> None:
        """Make a selected probe look like one on a client that loads built-ins.

        The init event lists each loaded built-in plugin, and the isolation
        observation names every plugin the init event lists.
        """
        run["init"]["claude_code_version"] = version
        run["init"]["plugins"].extend(self.builtin_plugin(name) for name in names)
        run["isolation"]["loaded_plugin_names"] = [
            plugin["name"] for plugin in run["init"]["plugins"]
        ]

    @staticmethod
    def run_without_builtin_plugins(run: dict) -> None:
        """Make a selected run look like one on a client that loads no built-in.

        The selected runs ran on Claude Code 2.1.346 with its built-in plugins
        on. Claude Code 2.1.273 loaded none. A probe's isolation observation
        names every plugin its init event lists.
        """
        run["init"]["claude_code_version"] = "2.1.273"
        plugins = run["init"]["plugins"]
        plugins[:] = [plugin for plugin in plugins if plugin.get("path") != "builtin"]
        if "isolation" in run:
            run["isolation"]["loaded_plugin_names"] = [
                plugin["name"] for plugin in plugins
            ]

    def every_selected_probe(self, experiment: dict) -> list[dict]:
        selected = experiment["selection"]["trigger_experiment"] + "/"
        return [
            run
            for run in experiment["native_and_trigger_runs"]
            if run["id"].startswith(selected)
        ]

    def test_strict_relation_trigger_probes_run_with_builtin_plugins_on(
        self,
    ) -> None:
        other = {
            "name": "other-plugin",
            "path": "<OTHER_PLUGIN>",
            "source": "other-plugin@inline",
            "version": "0.0.0",
        }
        verbs = self.builtin_plugin("cc-plugin-verbs")

        def no_probe_loads_a_builtin(experiment: dict) -> None:
            for run in self.every_selected_probe(experiment):
                self.run_without_builtin_plugins(run)
            return None

        def every_probe(experiment: dict) -> None:
            for run in self.every_selected_probe(experiment):
                self.run_without_builtin_plugins(run)
                self.run_with_builtin_plugins(run)
            return None

        def first_probe(diagnostic: str | None, *changes):
            # Each change starts from a probe on a client that loads no
            # built-in plugin.
            def mutate(experiment: dict) -> str | None:
                run = self.selected_relation_run(experiment, 0)
                self.run_without_builtin_plugins(run)
                for change in changes:
                    change(run)
                return diagnostic

            return mutate

        def shipped(run: dict) -> None:
            self.run_with_builtin_plugins(run)

        def loads(*entries):
            # The client lists the plugin and the debug log names it, so only
            # the entry's own shape can reject it.
            def change(run: dict) -> None:
                run["init"]["plugins"].extend(copy.deepcopy(entries))
                run["isolation"]["loaded_plugin_names"].extend(
                    entry["name"] if isinstance(entry, dict) else entry
                    for entry in entries
                )

            return change

        def observes(names):
            def change(run: dict) -> None:
                run["isolation"]["loaded_plugin_names"] = list(names)

            return change

        def settings(enabled_plugins: dict):
            def change(run: dict) -> None:
                argv = run["invocation"]["argv"]
                argv[argv.index("--settings") + 1] = json.dumps(
                    {
                        "disableAllHooks": True,
                        "autoMemoryEnabled": False,
                        "enabledPlugins": enabled_plugins,
                        "claudeMdExcludes": ["**"],
                    },
                    separators=(",", ":"),
                )
                self.hash_relation_command(run)

            return change

        candidate_names = ["mergecraft-scope-eval"]
        exclusivity = "native plugin exclusivity"
        observations = "native context isolation observations"
        controls = "native configured controls"
        self.assert_strict_relation_mutations(
            {
                "retained probes load their built-in plugins": (
                    lambda experiment: None
                ),
                "no probe loads a built-in plugin": no_probe_loads_a_builtin,
                "every probe runs the client as shipped": every_probe,
                "probes load different built-in plugins": first_probe(
                    None,
                    lambda run: self.run_with_builtin_plugins(
                        run, ("cc-plugin-privacy", "cc-plugin-verbs")
                    ),
                ),
                "a built-in plugin the validator has never seen": first_probe(
                    None,
                    lambda run: self.run_with_builtin_plugins(
                        run, ("agents-md", "telemetry", "a-later-built-in")
                    ),
                ),
                "built-in plugins load before the candidate": first_probe(
                    None,
                    shipped,
                    lambda run: run["init"]["plugins"].reverse(),
                    lambda run: run["isolation"]["loaded_plugin_names"].reverse(),
                ),
                "a plugin directory reuses a built-in plugin's name": first_probe(
                    exclusivity,
                    shipped,
                    loads(
                        {
                            "name": "cc-plugin-verbs",
                            "path": "<OTHER_PLUGIN>",
                            "source": "cc-plugin-verbs@inline",
                            "version": "0.0.0",
                        }
                    ),
                ),
                "a plugin directory without a version": first_probe(
                    exclusivity,
                    loads(
                        {
                            "name": "cc-plugin-forged",
                            "path": "<OTHER_PLUGIN>",
                            "source": "cc-plugin-forged@inline",
                        }
                    ),
                ),
                "a built-in path with an inline source": first_probe(
                    exclusivity,
                    loads({**verbs, "source": "cc-plugin-verbs@inline"}),
                ),
                "a built-in source from a plugin directory": first_probe(
                    exclusivity,
                    loads({**verbs, "path": "<OTHER_PLUGIN>"}),
                ),
                "a built-in entry with a version": first_probe(
                    exclusivity,
                    loads({**verbs, "version": "0.0.0"}),
                ),
                "a built-in entry without a source": first_probe(
                    exclusivity,
                    loads({"name": "cc-plugin-verbs", "path": "builtin"}),
                ),
                "a marketplace that differs from builtin only in case": first_probe(
                    exclusivity,
                    loads({**verbs, "path": "Builtin", "source": "cc-plugin-verbs@Builtin"}),
                ),
                "a marketplace source on a built-in path": first_probe(
                    exclusivity,
                    loads({**verbs, "source": "cc-plugin-verbs@probe-market"}),
                ),
                "a built-in source that names another plugin": first_probe(
                    exclusivity,
                    loads({**verbs, "source": "cc-plugin-privacy@builtin"}),
                ),
                "a built-in entry with an empty name": first_probe(
                    exclusivity, loads(self.builtin_plugin(""))
                ),
                "a built-in entry whose name holds a source": first_probe(
                    exclusivity, loads(self.builtin_plugin("forged@inline"))
                ),
                "a built-in entry that is not an object": first_probe(
                    exclusivity, loads("cc-plugin-verbs@builtin")
                ),
                "the same built-in plugin twice": first_probe(
                    exclusivity, shipped, loads(verbs)
                ),
                "a built-in plugin named as the candidate": first_probe(
                    exclusivity, loads(self.builtin_plugin("mergecraft-scope-eval"))
                ),
                "built-in plugins without the candidate": first_probe(
                    exclusivity,
                    shipped,
                    lambda run: run["init"]["plugins"].pop(0),
                    lambda run: run["isolation"]["loaded_plugin_names"].pop(0),
                ),
                "the candidate twice": first_probe(
                    exclusivity,
                    loads(self.candidate_plugin()),
                ),
                "another plugin beside the built-in plugins": first_probe(
                    exclusivity, shipped, loads(other)
                ),
                "a client without built-ins loads another plugin": first_probe(
                    exclusivity, loads(other)
                ),
                "a client without built-ins loads only another plugin": first_probe(
                    exclusivity,
                    lambda run: run["init"].update(plugins=[other]),
                    observes(["other-plugin"]),
                ),
                "the debug log omits a loaded built-in plugin": first_probe(
                    observations,
                    shipped,
                    lambda run: run["isolation"]["loaded_plugin_names"].remove(
                        "cc-plugin-verbs"
                    ),
                ),
                "the debug log names a plugin the client did not list": first_probe(
                    observations, observes([*candidate_names, "cc-plugin-verbs"])
                ),
                "the debug log names a built-in plugin twice": first_probe(
                    observations,
                    shipped,
                    lambda run: run["isolation"]["loaded_plugin_names"].append(
                        "cc-plugin-verbs"
                    ),
                ),
                "the probe turns every built-in plugin off": first_probe(
                    controls,
                    lambda run: run["init"].update(claude_code_version="2.1.346"),
                    settings(
                        {
                            f"{name}@builtin": False
                            for name in sorted(self.SHIPPED_BUILTIN_PLUGINS)
                        }
                    ),
                ),
                "the probe turns one built-in plugin off": first_probe(
                    controls,
                    shipped,
                    settings({"cc-plugin-telemetry@builtin": False}),
                ),
                "the probe turns a built-in plugin on": first_probe(
                    controls, settings({"cc-plugin-verbs@builtin": True})
                ),
            },
            writer_only=("no probe loads a built-in plugin",),
        )

    def every_selected_behavior_run(self, experiment: dict) -> list[dict]:
        return [
            self.selected_relation_run(experiment, int(case), repetition)
            for case in experiment["selection"]["behavior_by_case"]
            for repetition in (1, 2, 3)
        ]

    def behavior_run_with_builtin_plugins(
        self, run: dict, names=SHIPPED_BUILTIN_PLUGINS, *, version: str = "2.1.346"
    ) -> None:
        """Make a selected behavior run look like one on a client that loads built-ins.

        A behavior run has no plugin directory and no isolation observation, so
        its init event lists only the built-in plugins the client loaded.
        """
        run["init"]["claude_code_version"] = version
        run["init"]["plugins"].extend(self.builtin_plugin(name) for name in names)

    def test_strict_relation_behavior_runs_run_with_builtin_plugins_on(
        self,
    ) -> None:
        def no_run_loads_a_builtin(experiment: dict) -> None:
            for run in self.every_selected_behavior_run(experiment):
                self.run_without_builtin_plugins(run)
            return None

        def every_run(experiment: dict) -> None:
            for run in self.every_selected_behavior_run(experiment):
                self.run_without_builtin_plugins(run)
                self.behavior_run_with_builtin_plugins(run)
            return None

        other = {
            "name": "other-plugin",
            "path": "<OTHER_PLUGIN>",
            "source": "other-plugin@inline",
            "version": "0.0.0",
        }
        verbs = self.builtin_plugin("cc-plugin-verbs")

        def first_run(diagnostic: str | None, *changes):
            # Case 0 has a compact argv and case 11 a full invocation. Each
            # change starts from a run on a client that loads no built-in plugin.
            def mutate(experiment: dict) -> str | None:
                for case in (0, 11):
                    run = self.selected_relation_run(experiment, case, 1)
                    self.run_without_builtin_plugins(run)
                    for change in changes:
                        change(run)
                return diagnostic

            return mutate

        def shipped(run: dict) -> None:
            self.behavior_run_with_builtin_plugins(run)

        def loads(*entries):
            def change(run: dict) -> None:
                run["init"]["plugins"].extend(copy.deepcopy(entries))

            return change

        def lists(key: str, value):
            def change(run: dict) -> None:
                run["init"][key] = [value]

            return change

        isolation = "behavior isolation"
        self.assert_strict_relation_mutations(
            {
                "retained behavior runs load their built-in plugins": (
                    lambda experiment: None
                ),
                "no behavior run loads a built-in plugin": no_run_loads_a_builtin,
                "every behavior run runs the client as shipped": every_run,
                "runs load different built-in plugins": first_run(
                    None,
                    lambda run: self.behavior_run_with_builtin_plugins(
                        run, ("cc-plugin-privacy", "cc-plugin-verbs")
                    ),
                ),
                "a built-in plugin the validator has never seen": first_run(
                    None,
                    lambda run: self.behavior_run_with_builtin_plugins(
                        run, ("agents-md", "a-later-built-in")
                    ),
                ),
                "another plugin beside the built-in plugins": first_run(
                    isolation, shipped, loads(other)
                ),
                "a client without built-ins loads another plugin": first_run(
                    isolation, loads(other)
                ),
                "the relations candidate as a plugin": first_run(
                    isolation, shipped, loads(self.candidate_plugin())
                ),
                "a plugin directory reuses a built-in plugin's name": first_run(
                    isolation,
                    loads(
                        {
                            "name": "cc-plugin-verbs",
                            "path": "<OTHER_PLUGIN>",
                            "source": "cc-plugin-verbs@inline",
                            "version": "0.0.0",
                        }
                    ),
                ),
                "a built-in path with an inline source": first_run(
                    isolation, loads({**verbs, "source": "cc-plugin-verbs@inline"})
                ),
                "a built-in entry with a version": first_run(
                    isolation, loads({**verbs, "version": "0.0.0"})
                ),
                "a marketplace source on a built-in path": first_run(
                    isolation, loads({**verbs, "source": "cc-plugin-verbs@probe-market"})
                ),
                "a built-in source that names another plugin": first_run(
                    isolation, loads({**verbs, "source": "cc-plugin-privacy@builtin"})
                ),
                "a built-in entry whose name holds a source": first_run(
                    isolation, loads(self.builtin_plugin("forged@inline"))
                ),
                "a built-in entry that is not an object": first_run(
                    isolation, loads("cc-plugin-verbs@builtin")
                ),
                "the same built-in plugin twice": first_run(
                    isolation, shipped, loads(verbs)
                ),
                "a plugin list that is not a list": first_run(
                    isolation, lambda run: run["init"].update(plugins=verbs)
                ),
                # Claude Code 2.1.346 lists skills, among them one named like a
                # built-in plugin, when a behavior command omits
                # --disable-slash-commands, and client tools when it omits
                # --tools "". The init event does not say which plugin added
                # a skill or tool, so built-ins never excuse one.
                "a skill beside the built-in plugins": first_run(
                    isolation, shipped, lists("skills", "plugin-authoring")
                ),
                "a tool beside the built-in plugins": first_run(
                    isolation, shipped, lists("tools", "Read")
                ),
                "an MCP server beside the built-in plugins": first_run(
                    isolation, shipped, lists("mcp_servers", {"name": "probe"})
                ),
                "a tool call beside the built-in plugins": first_run(
                    isolation,
                    shipped,
                    lambda run: run.update(tool_use=[{"name": "Skill", "input": {}}]),
                ),
            },
            writer_only=("no behavior run loads a built-in plugin",),
        )

    def test_strict_relation_behavior_commands_turn_no_plugin_off(self) -> None:
        # A behavior command is a fixed argv, like a trigger probe's: only its
        # executable, session ID, model, settings object, and system prompt
        # vary. Its settings object holds "enabledPlugins":{} and its
        # --setting-sources "" loads no user, project, or local settings file.
        drift = "behavior plugin settings drift: "
        duplicate = "duplicate JSON key in behavior settings of "
        controls = "behavior configured controls: "
        base = {"disableAllHooks": True, "autoMemoryEnabled": False}
        builtins_off = {
            f"{name}@builtin": False for name in sorted(self.SHIPPED_BUILTIN_PLUGINS)
        }
        one_off = json.dumps(
            {**base, "enabledPlugins": {"cc-plugin-verbs@builtin": False}},
            separators=(",", ":"),
        )

        def command(change, diagnostic: str | None, *, cases=None):
            # Case 0 has a compact argv and case 11 a full invocation. An
            # accepted row changes both. The validator stops at the first run it
            # refuses, so a refused row changes one run only (case 0 unless
            # named) and claims no coverage of the other form.
            if cases is None:
                cases = (0, 11) if diagnostic is None else (0,)

            def mutate(experiment: dict) -> str | None:
                runs = [self.selected_relation_run(experiment, case, 1) for case in cases]
                for run in runs:
                    change(run["invocation"]["argv"])
                    self.hash_relation_command(run)
                return None if diagnostic is None else diagnostic + runs[0]["id"]

            return mutate

        def settings_value(text_or_object):
            def change(argv: list) -> None:
                argv[argv.index("--settings") + 1] = (
                    text_or_object
                    if isinstance(text_or_object, str)
                    else json.dumps(text_or_object, separators=(",", ":"))
                )

            return change

        def before_system_prompt(*words):
            def change(argv: list) -> None:
                position = argv.index("--system-prompt")
                argv[position:position] = list(words)

            return change

        def replaced(old: list, new: list):
            def change(argv: list) -> None:
                for position in range(len(argv)):
                    if argv[position : position + len(old)] == old:
                        argv[position : position + len(old)] = new
                        return
                raise AssertionError(f"{old} not in the behavior argv")

            return change

        def removed(*words):
            return replaced(list(words), [])

        def settings_pair(argv: list) -> list:
            position = argv.index("--settings")
            return argv[position : position + 2]

        def settings_replaced(build):
            def change(argv: list) -> None:
                old = settings_pair(argv)
                replaced(old, build(old[1]))(argv)

            return change

        def wrapped_executable(argv: list) -> None:
            argv[0:1] = [
                "sh",
                "-c",
                f"exec claude \"$@\" --settings '{one_off}'",
                "claude",
            ]

        self.assert_strict_relation_mutations(
            {
                "another setting beside no plugin overrides": command(
                    settings_value(
                        {**base, "enabledPlugins": {}, "claudeMdExcludes": ["**"]}
                    ),
                    None,
                ),
                "full invocation turns every built-in plugin off": command(
                    settings_value({**base, "enabledPlugins": builtins_off}),
                    drift,
                    cases=(11,),
                ),
                "compact argv turns one built-in plugin off": command(
                    settings_value(one_off), drift, cases=(0,)
                ),
                "a plugin turned on": command(
                    settings_value(
                        {**base, "enabledPlugins": {"other-plugin@market": True}}
                    ),
                    drift,
                ),
                "no plugin setting": command(settings_value(base), drift),
                "plugin setting that is not an object": command(
                    settings_value({**base, "enabledPlugins": []}), drift
                ),
                "settings that are not JSON": command(settings_value("{"), drift),
                "settings that are not an object": command(
                    settings_value("[]"), drift
                ),
                "a second plugin setting that turns a plugin off": command(
                    settings_value(
                        '{"enabledPlugins":{},'
                        '"enabledPlugins":{"cc-plugin-verbs@builtin":false}}'
                    ),
                    duplicate,
                ),
                "a second plugin setting after one that turns a plugin off": command(
                    settings_value(
                        '{"enabledPlugins":{"cc-plugin-verbs@builtin":false},'
                        '"enabledPlugins":{}}'
                    ),
                    duplicate,
                ),
                "no settings": command(
                    settings_replaced(lambda value: []), controls
                ),
                "settings twice": command(
                    settings_replaced(lambda value: ["--settings", value] * 2),
                    controls,
                ),
                "settings joined to the option": command(
                    settings_replaced(lambda value: ["--settings=" + value]),
                    controls,
                ),
                "another option takes the settings word as its value": command(
                    settings_replaced(
                        lambda value: ["--append-system-prompt", "--settings", value]
                    ),
                    controls,
                ),
                "a valued -- hides a second settings object": command(
                    before_system_prompt(
                        "--append-system-prompt", "--", "--settings", one_off
                    ),
                    controls,
                ),
                "a trailing settings object turns a plugin off": command(
                    lambda argv: argv.extend(["--settings", one_off]),
                    controls,
                    cases=(11,),
                ),
                "a variadic -- hides a second settings object": command(
                    before_system_prompt("--add-dir", "--", "--settings", one_off),
                    controls,
                ),
                "setting sources not restricted": command(
                    removed("--setting-sources", ""), controls
                ),
                "setting sources load the user settings": command(
                    replaced(["--setting-sources", ""], ["--setting-sources", "user"]),
                    controls,
                ),
                "setting sources joined to the option": command(
                    replaced(["--setting-sources", ""], ["--setting-sources="]),
                    controls,
                ),
                "setting sources twice": command(
                    replaced(
                        ["--setting-sources", ""],
                        ["--setting-sources", "", "--setting-sources", ""],
                    ),
                    controls,
                ),
                "a shell wrapper turns a plugin off": command(
                    wrapped_executable, controls
                ),
                "a different effort": command(
                    replaced(["--effort", "high"], ["--effort", "medium"]), controls
                ),
                "tools allowed": command(
                    replaced(["--tools", ""], ["--tools", "Read"]), controls
                ),
                "slash commands allowed": command(
                    removed("--disable-slash-commands"), controls
                ),
                "safe mode off": command(removed("--safe-mode"), controls),
            }
        )

    def test_relation_validation_reports_the_builtin_plugins_each_client_loaded(
        self,
    ) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        names = (
            "cc-plugin-agents-md, cc-plugin-plugin-authoring, cc-plugin-privacy, "
            + "cc-plugin-verbs"
        )
        retained = [
            "maintaining-issue-pr-relations behavior runs on Claude Code 2.1.346 "
            + f"loaded built-in plugins {names} (51 runs)",
            "maintaining-issue-pr-relations trigger probes on Claude Code 2.1.346 "
            + f"loaded built-in plugins {names} (13 probes)",
        ]
        for flags in ((), ("--source-stage",)):
            with self.subTest(flags=flags, evidence="retained"):
                result = self.run_validator(*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(
                    [line for line in lines if "built-in" in line], retained
                )

        experiment = json.loads(path.read_bytes())
        for run in self.every_selected_behavior_run(experiment):
            self.run_without_builtin_plugins(run)
        probes = self.every_selected_probe(experiment)
        for run in probes:
            self.run_without_builtin_plugins(run)
        path.write_text(json.dumps(experiment), encoding="utf-8")
        for flags in ((), ("--source-stage",)):
            with self.subTest(flags=flags, evidence="no built-in plugins"):
                result = self.run_validator(*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("built-in", result.stdout)

        for run in probes[:-1]:
            self.run_with_builtin_plugins(run)
        self.run_with_builtin_plugins(
            probes[-1],
            ("cc-plugin-agents-md", "cc-plugin-privacy"),
            version="2.1.347",
        )
        path.write_text(json.dumps(experiment), encoding="utf-8")
        expected = [
            "maintaining-issue-pr-relations trigger probes on Claude Code 2.1.346 "
            + "loaded built-in plugins cc-plugin-agents-md, cc-plugin-plugin-authoring, "
            + "cc-plugin-privacy, cc-plugin-telemetry, cc-plugin-verbs (12 probes)",
            "maintaining-issue-pr-relations trigger probes on Claude Code 2.1.347 "
            + "loaded built-in plugins cc-plugin-agents-md, cc-plugin-privacy (1 probe)",
        ]
        for flags in ((), ("--source-stage",)):
            with self.subTest(flags=flags, evidence="built-in plugins"):
                result = self.run_validator(*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(
                    [line for line in lines if "built-in" in line], expected
                )
                self.assertEqual(lines[-1], "Mergecraft contract validation passed")

    def test_relation_validation_reports_the_builtin_plugins_behavior_runs_loaded(
        self,
    ) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        experiment = json.loads(path.read_bytes())
        behavior = self.every_selected_behavior_run(experiment)
        for run in behavior + self.every_selected_probe(experiment):
            self.run_without_builtin_plugins(run)
        on_2_1_346 = (
            "cc-plugin-agents-md",
            "cc-plugin-privacy",
            "cc-plugin-plugin-authoring",
            "cc-plugin-verbs",
        )
        for run in behavior[:-1]:
            self.behavior_run_with_builtin_plugins(run, on_2_1_346)
        self.behavior_run_with_builtin_plugins(
            behavior[-1], ("cc-plugin-privacy",), version="2.1.347"
        )
        for run in self.every_selected_probe(experiment):
            self.run_with_builtin_plugins(run, on_2_1_346)
        path.write_text(json.dumps(experiment), encoding="utf-8")
        # The report names each client's built-in plugins in sorted order.
        names = (
            "cc-plugin-agents-md, cc-plugin-plugin-authoring, cc-plugin-privacy, "
            + "cc-plugin-verbs"
        )
        expected = [
            "maintaining-issue-pr-relations behavior runs on Claude Code 2.1.346 "
            + f"loaded built-in plugins {names} (50 runs)",
            "maintaining-issue-pr-relations behavior runs on Claude Code 2.1.347 "
            + "loaded built-in plugins cc-plugin-privacy (1 run)",
            "maintaining-issue-pr-relations trigger probes on Claude Code 2.1.346 "
            + f"loaded built-in plugins {names} (13 probes)",
        ]
        for flags in ((), ("--source-stage",)):
            with self.subTest(flags=flags):
                result = self.run_validator(*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(
                    [line for line in lines if "built-in" in line], expected
                )
                self.assertEqual(lines[-1], "Mergecraft contract validation passed")

    def test_selected_relation_runs_record_their_claude_code_version(self) -> None:
        def version(value: object, *, trigger: bool):
            def mutate(experiment: dict) -> str:
                run = self.selected_relation_run(
                    experiment, 0, None if trigger else 1
                )
                if value is None:
                    del run["init"]["claude_code_version"]
                else:
                    run["init"]["claude_code_version"] = value
                return f"Claude Code version not recorded: {run['id']}"

            return mutate

        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        fresh = path.read_bytes()
        self.assert_strict_relation_mutations(
            {
                "behavior missing": version(None, trigger=False),
                "behavior empty": version("", trigger=False),
                "behavior not a version": version("latest", trigger=False),
                "trigger missing": version(None, trigger=True),
                "trigger not a string": version(2, trigger=True),
                "trigger not a version": version("2.1.346 (Claude Code)", trigger=True),
            }
        )

        for trigger in (True, False):
            with self.subTest(pending=True, trigger=trigger):
                path.write_bytes(fresh)
                self.construct_relation_evidence(trigger_model="claude-opus-5")
                experiment = json.loads(path.read_bytes())
                diagnostic = version(None, trigger=trigger)(experiment)
                path.write_text(json.dumps(experiment), encoding="utf-8")
                self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                self.assert_pending_rejected(diagnostic)

    def test_selected_relation_runs_require_the_declared_experiment_model(self) -> None:
        path = self.repo / RELATION_EVIDENCE / "experiment.json"
        for pending in (False, True):
            trigger_model = "claude-opus-5" if pending else "claude-opus-5-5"
            self.construct_relation_evidence(trigger_model=trigger_model)
            original = json.loads(path.read_bytes())
            selection = original["selection"]
            for name, wrong_model in (
                (selection["behavior_by_case"]["0"], "claude-opus-5"),
                (
                    selection["trigger_experiment"],
                    "claude-opus-5-5" if pending else "claude-opus-5",
                ),
            ):
                with self.subTest(pending=pending, experiment=name):
                    experiment = copy.deepcopy(original)
                    if pending and name != selection["trigger_experiment"]:
                        run = next(
                            row
                            for row in experiment["behavior_runs"]
                            if row["id"] == f"{name}/case-00-with-skill-1"
                        )
                        self.set_relation_executor(run, wrong_model)
                    else:
                        record = next(
                            row
                            for row in experiment["experiments"]
                            if row["id"] == name
                        )
                        record["model"] = wrong_model
                    path.write_text(json.dumps(experiment), encoding="utf-8")
                    diagnostic = f"declared experiment model drift: {name}"
                    if pending:
                        self.write_pending_evidence(
                            RELATION_EVIDENCE, "claude-opus-5-5"
                        )
                        self.assert_pending_rejected(diagnostic)
                    else:
                        self.assert_rejected(diagnostic)

    def test_relation_pending_binds_corpus_and_caller_inventory_changes(self) -> None:
        folder = self.repo / RELATION_EVIDENCE
        corpus_path = folder / "evals.json"
        original = corpus_path.read_text()
        corpus = json.loads(original)
        case = next(row for row in corpus["evals"] if row["caller"] == "graphite")
        case["caller"] = "configuring-repositories"
        corpus_path.write_text(json.dumps(corpus), encoding="utf-8")
        experiment = json.loads((folder / "experiment.json").read_bytes())
        paths = set(experiment["current_source_sha256"])
        paths.remove("plugins/mergecraft/skills/graphite/SKILL.md")
        new_caller = "plugins/mergecraft/skills/configuring-repositories/SKILL.md"
        paths.add(new_caller)
        self.write_pending_evidence(
            RELATION_EVIDENCE,
            "claude-opus-5-5",
            {str(RELATION_EVIDENCE / "evals.json"): original},
            current_paths=paths,
        )
        source = self.run_validator("--source-stage")
        self.assertEqual(source.returncode, 0, source.stderr)
        self.assertIn(f"release-pending: source input {new_caller}", source.stdout)
        self.assert_rejected("relation evaluation evidence: current source binding")

    def test_relation_pending_does_not_cover_rebound_corrupt_records(self) -> None:
        folder = self.repo / RELATION_EVIDENCE
        self.construct_relation_evidence(
            behavior_model="claude-opus-5", trigger_model="claude-opus-5"
        )
        original_experiment = json.loads((folder / "experiment.json").read_bytes())
        original_grading = json.loads((folder / "grading.json").read_bytes())
        for change, diagnostic in (
            ("deleted behavior run", "missing selected run/grade"),
            ("altered trigger run", "run text binding"),
            ("failed grade", "failed behavior expectation"),
            ("reduced trigger coverage", "missing trigger run/grade"),
        ):
            with self.subTest(change=change):
                experiment = copy.deepcopy(original_experiment)
                grading = copy.deepcopy(original_grading)
                selection = experiment["selection"]
                behavior_id = (
                    f"{selection['behavior_by_case']['0']}/case-00-with-skill-1"
                )
                trigger_id = f"{selection['trigger_experiment']}/case-00"
                if change == "deleted behavior run":
                    experiment["behavior_runs"] = [
                        run
                        for run in experiment["behavior_runs"]
                        if run["id"] != behavior_id
                    ]
                elif change == "altered trigger run":
                    trigger = next(
                        run
                        for run in experiment["native_and_trigger_runs"]
                        if run["id"] == trigger_id
                    )
                    trigger["response"] = "altered retained response"
                elif change == "failed grade":
                    grade = next(
                        row for row in grading["runs"] if row["run_id"] == behavior_id
                    )
                    grade["expectations"][0]["passed"] = False
                else:
                    grading["trigger_runs"] = [
                        row
                        for row in grading["trigger_runs"]
                        if row["run_id"] != trigger_id
                    ]
                (folder / "experiment.json").write_text(
                    json.dumps(experiment), encoding="utf-8"
                )
                (folder / "grading.json").write_text(
                    json.dumps(grading), encoding="utf-8"
                )
                self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
                self.assert_pending_rejected(diagnostic)

    def test_pending_binding_rejects_stale_fabricated_and_widened_values(self) -> None:
        self.construct_relation_evidence(trigger_model="claude-opus-5")
        path = self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
        valid = json.loads(path.read_bytes())
        for field, value, diagnostic in (
            (
                "current_source_sha256",
                {"unrelated.txt": "0" * 64},
                "maintaining-issue-pr-relations release-pending current input digest drift (missing [",
            ),
            ("target_executor", "unapproved-model", "target executor drift"),
            ("retained_artifact_sha256", {}, "retained artifact digest drift"),
            (
                "retained_inputs",
                {"unrelated.txt": "unused"},
                "unexpected retained input",
            ),
            ("skip", "grades", "entry shape drift"),
        ):
            with self.subTest(field=field):
                path.write_text(json.dumps(valid | {field: value}), encoding="utf-8")
                if field == "current_source_sha256":
                    self.assert_pending_rejected(diagnostic, "extra [unrelated.txt]")
                else:
                    self.assert_pending_rejected(diagnostic)

    def test_pending_artifact_digest_names_the_single_changed_file(self) -> None:
        self.construct_relation_evidence(trigger_model="claude-opus-5")
        path = self.write_pending_evidence(RELATION_EVIDENCE, "claude-opus-5-5")
        pending = json.loads(path.read_bytes())
        pending["retained_artifact_sha256"]["grading.json"] = "0" * 64
        path.write_text(json.dumps(pending), encoding="utf-8")
        self.assert_pending_rejected(
            "maintaining-issue-pr-relations release-pending retained artifact digest drift",
            "changed [grading.json]",
        )

    def test_pending_retained_input_digest_rejects_whitespace_tampering(self) -> None:
        folder = self.repo / MARKDOWN_EVIDENCE
        relative = "evals/evals.json"
        content = (folder / "evals.json").read_text() + "\n"
        experiment = json.loads((folder / "experiment.json").read_bytes())
        path = self.bind_retained_test_input(
            MARKDOWN_EVIDENCE, relative, content, experiment
        )
        result = self.run_validator("--source-stage")
        self.assertEqual(result.returncode, 0, result.stderr)
        pending = json.loads(path.read_bytes())
        pending["retained_inputs"][relative] += " \n"
        path.write_text(json.dumps(pending), encoding="utf-8")
        self.assert_pending_rejected(
            "writing-github-issue-and-pr-markdown release-pending retained input digest drift",
            "changed [evals/evals.json]",
        )

    def test_markdown_pending_binds_changed_fixture_and_grading_contract(self) -> None:
        folder = self.repo / MARKDOWN_EVIDENCE
        manifest = folder / "evals.json"
        corpus = json.loads(manifest.read_bytes())
        case = corpus["evals"][0]
        fixture = case["fixture_paths"][0]
        fixture_path = folder.parent / fixture
        retained = {
            "evals/evals.json": manifest.read_text(),
            fixture: fixture_path.read_text(),
        }
        fixture_path.write_text(
            retained[fixture] + "\nOne additional caller instruction.\n"
        )
        case["expectations"][0]["text"] = "A revised grading criterion."
        manifest.write_text(json.dumps(corpus), encoding="utf-8")
        self.write_pending_evidence(MARKDOWN_EVIDENCE, "claude-opus-5-5", retained)

        result = self.run_validator("--source-stage", "--write-content-lock")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"release-pending: source input {fixture}", result.stdout)
        self.assertIn("release-pending: source input evals/evals.json", result.stdout)
        self.assert_rejected("Markdown authoring evidence source binding drift")

        case["expectations"].pop()
        manifest.write_text(json.dumps(corpus), encoding="utf-8")
        self.write_pending_evidence(MARKDOWN_EVIDENCE, "claude-opus-5-5", retained)
        self.assert_pending_rejected("Markdown authoring eval expectation count drift")
        self.assert_rejected("Markdown authoring eval expectation count drift")

    def bind_retained_test_input(
        self, suite: Path, relative: str, content: str, experiment: dict
    ) -> Path:
        experiment["current_source_sha256"][relative] = hashlib.sha256(
            content.encode()
        ).hexdigest()
        path = self.repo / suite / "experiment.json"
        path.write_text(json.dumps(experiment), encoding="utf-8")
        return self.write_pending_evidence(suite, "claude-opus-5-5", {relative: content})

    def test_pending_relations_cannot_rebind_an_empty_retained_rubric(self) -> None:
        folder = self.repo / RELATION_EVIDENCE
        experiment = json.loads((folder / "experiment.json").read_bytes())
        corpus_path = RELATION_EVIDENCE / "evals.json"
        corpus = json.loads((self.repo / corpus_path).read_bytes())
        corpus["evals"][0]["expectations"] = []
        grading_path = folder / "grading.json"
        grading = json.loads(grading_path.read_bytes())
        selected = experiment["selection"]["behavior_by_case"]["0"]
        for grade in grading["runs"]:
            if grade["run_id"].startswith(f"{selected}/case-00-with-skill-"):
                grade["expectations"] = []
        grading["thresholds"] = [
            row for row in grading["thresholds"] if row["case_id"] != 0
        ]
        grading_path.write_text(json.dumps(grading), encoding="utf-8")
        self.bind_retained_test_input(
            RELATION_EVIDENCE, str(corpus_path), json.dumps(corpus), experiment
        )
        self.assert_pending_rejected(
            "raw eval prose drift: maintaining-issue-pr-relations"
        )

    def test_pending_cannot_rebind_retained_fixtures_that_expose_the_rubric(
        self,
    ) -> None:
        for suite in (MARKDOWN_EVIDENCE, RELATION_EVIDENCE):
            with self.subTest(suite=suite):
                folder = self.repo / suite
                experiment_path = folder / "experiment.json"
                original = experiment_path.read_bytes()
                experiment = json.loads(original)
                grading = json.loads((folder / "grading.json").read_bytes())
                case = json.loads((folder / "evals.json").read_bytes())["evals"][0]
                if suite == MARKDOWN_EVIDENCE:
                    fixture = case["fixture_paths"][0]
                    relative = fixture
                    source_root = folder.parent
                    expectation = case["expectations"][0]["text"]
                    groups = {
                        row["experiment"]
                        for row in grading["selected_thresholds"]
                        if row["case_id"] == case["id"]
                    }
                else:
                    fixture = case["files"][0]
                    relative = f"{EVAL_ROOT}/skills/{fixture}"
                    source_root = self.repo
                    expectation = case["expectations"][0]
                    groups = {
                        experiment["selection"]["behavior_by_case"][str(case["id"])]
                    }
                content = (
                    source_root / relative
                ).read_text() + f"\nPass if: {expectation}\n"
                for run in experiment["behavior_runs"]:
                    if (
                        run["case_id"] == case["id"]
                        and run["id"].rsplit("/", 1)[0] in groups
                    ):
                        request = json.loads(
                            experiment["requests_by_sha256"][run["request_sha256"]]
                        )
                        request["fixture"][fixture] = content
                        raw_request = json.dumps(request)
                        request_digest = hashlib.sha256(
                            raw_request.encode()
                        ).hexdigest()
                        experiment["requests_by_sha256"][request_digest] = raw_request
                        run["request_sha256"] = request_digest
                        run["fixture_sha256"][fixture] = hashlib.sha256(
                            content.encode()
                        ).hexdigest()
                pending = self.bind_retained_test_input(
                    suite, relative, content, experiment
                )
                try:
                    self.assert_pending_rejected("grader answer leaked into fixture")
                finally:
                    pending.unlink()
                    experiment_path.write_bytes(original)

    def test_pending_markdown_cannot_rebind_a_malformed_retained_corpus(self) -> None:
        folder = self.repo / MARKDOWN_EVIDENCE
        experiment = json.loads((folder / "experiment.json").read_bytes())
        corpus = json.loads((folder / "evals.json").read_bytes())
        corpus["evals"][0].pop("expected_output")
        for relative, content, diagnostic in (
            (
                "evals/evals.json",
                json.dumps(corpus),
                "Markdown authoring eval item schema drift",
            ),
            ("evals/trigger-evals.json", "not JSON\n", "evals/trigger-evals.json"),
        ):
            with self.subTest(relative=relative):
                self.bind_retained_test_input(
                    MARKDOWN_EVIDENCE, relative, content, copy.deepcopy(experiment)
                )
                self.assert_pending_rejected(diagnostic)

    def test_markdown_coverage_is_live_and_rejects_unhashable_items(self) -> None:
        folder = self.repo / MARKDOWN_EVIDENCE
        coverage_path = folder / "coverage.json"
        original = coverage_path.read_bytes()
        coverage = json.loads(original)
        coverage["cases"][0]["fields"] = [[]]
        pending = self.write_pending_evidence(
            MARKDOWN_EVIDENCE,
            "claude-opus-5-5",
            {"evals/coverage.json": json.dumps(coverage)},
        )
        self.assert_pending_rejected(
            "release-pending unexpected retained input: evals/coverage.json"
        )
        pending.unlink()
        for field in ("fields", "features"):
            with self.subTest(field=field):
                live = json.loads(original)
                live["cases"][0][field] = [[]]
                coverage_path.write_text(json.dumps(live), encoding="utf-8")
                self.assert_rejected("Markdown authoring eval coverage case drift")
                self.assert_rejected(
                    "Markdown authoring eval coverage case drift", "--source-stage"
                )
        coverage_path.write_bytes(original)

    def test_pending_markdown_non_string_severity_identifies_the_case(self) -> None:
        folder = self.repo / MARKDOWN_EVIDENCE
        experiment = json.loads((folder / "experiment.json").read_bytes())
        corpus = json.loads((folder / "evals.json").read_bytes())
        case = corpus["evals"][0]
        case["expectations"][0]["severity"] = []
        self.bind_retained_test_input(
            MARKDOWN_EVIDENCE, "evals/evals.json", json.dumps(corpus), experiment
        )
        self.assert_pending_rejected(
            f"Markdown authoring eval expectation drift: {case['name']}"
        )

    def test_publication_rejects_malformed_relation_evaluation_without_traceback(self) -> None:
        evidence = self.repo / EVAL_ROOT / "skills/maintaining-issue-pr-relations"
        (evidence / "experiment.json").write_text("[]\n", encoding="utf-8")
        (evidence / "grading.json").write_text("{}\n", encoding="utf-8")
        result = self.run_validator("--source-stage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("relation evaluation evidence", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_publication_rejects_rebound_hashes_with_stale_relation_executor_inputs(self) -> None:
        relative = "plugins/mergecraft/skills/maintaining-issue-pr-relations/references/command.md"
        source = self.repo / relative
        source.write_text(source.read_text() + "\nAdditional current instruction.\n")
        evidence = self.repo / EVAL_ROOT / "skills/maintaining-issue-pr-relations/experiment.json"
        experiment = json.loads(evidence.read_bytes())
        experiment["current_source_sha256"][relative] = hashlib.sha256(source.read_bytes()).hexdigest()
        evidence.write_text(json.dumps(experiment), encoding="utf-8")
        result = self.run_validator("--source-stage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("selected executor inputs", result.stderr)

    def test_publication_requires_isolated_relation_runs_and_bound_passing_grades(self) -> None:
        folder = self.repo / EVAL_ROOT / "skills/maintaining-issue-pr-relations"
        original_experiment = json.loads((folder / "experiment.json").read_bytes())
        original_grading = json.loads((folder / "grading.json").read_bytes())
        selected = original_experiment["selection"]["behavior_by_case"]["0"]
        selected_id = f"{selected}/case-00-with-skill-1"
        for change in ("tools exposed", "parse error", "permission denial", "failed expectation", "missing grade", "wrong response", "failed trigger"):
            with self.subTest(change=change):
                experiment = copy.deepcopy(original_experiment)
                grading = copy.deepcopy(original_grading)
                run = next(row for row in experiment["behavior_runs"] if row["id"] == selected_id)
                grade = next(row for row in grading["runs"] if row["run_id"] == selected_id)
                if change == "tools exposed":
                    run["init"]["tools"] = ["Bash"]
                elif change == "parse error":
                    run["parse_errors"] = ["Malformed stream event"]
                elif change == "permission denial":
                    run["permission_denials"] = [{"tool_name": "Bash"}]
                elif change == "failed expectation":
                    grade["expectations"][0]["passed"] = False
                elif change == "missing grade":
                    grading["runs"].remove(grade)
                elif change == "wrong response":
                    grade["response_sha256"] = "0" * 64
                else:
                    trigger_id = (
                        f"{original_experiment['selection']['trigger_experiment']}"
                        "/case-00"
                    )
                    next(
                        row
                        for row in grading["trigger_runs"]
                        if row["run_id"] == trigger_id
                    )["passed"] = False
                (folder / "experiment.json").write_text(json.dumps(experiment), encoding="utf-8")
                (folder / "grading.json").write_text(json.dumps(grading), encoding="utf-8")
                for flags in ((), ("--source-stage",)):
                    result = self.run_validator(*flags)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("relation evaluation evidence", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)

    def test_publication_rejects_inconsistent_selected_relation_model_identity(self) -> None:
        path = self.repo / EVAL_ROOT / "skills/maintaining-issue-pr-relations/experiment.json"
        original = json.loads(path.read_bytes())
        selected = original["selection"]["behavior_by_case"]["0"]
        selected_id = f"{selected}/case-00-with-skill-1"
        baseline = self.run_validator("--source-stage")
        self.assertEqual(baseline.returncode, 0, baseline.stderr)
        for field in ("model_requested", "init.model"):
            with self.subTest(field=field):
                experiment = copy.deepcopy(original)
                run = next(row for row in experiment["behavior_runs"] if row["id"] == selected_id)
                if field == "model_requested":
                    run[field] = "different-executor"
                else:
                    run["init"]["model"] = "different-executor"
                path.write_text(json.dumps(experiment), encoding="utf-8")
                result = self.run_validator("--source-stage")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("actual executor identity", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_publication_requires_relation_thresholds_to_match_selected_grades(self) -> None:
        path = self.repo / EVAL_ROOT / "skills/maintaining-issue-pr-relations/grading.json"
        original = json.loads(path.read_bytes())
        for change in ("false summary", "missing summary", "duplicate summary", "weakened requirement"):
            with self.subTest(change=change):
                grading = copy.deepcopy(original)
                if change == "false summary":
                    grading["thresholds"][0].update(passes=0, met=False)
                elif change == "missing summary":
                    grading["thresholds"].pop()
                elif change == "duplicate summary":
                    grading["thresholds"].append(grading["thresholds"][0])
                else:
                    grading["thresholds"][0]["required"] = 1
                path.write_text(json.dumps(grading), encoding="utf-8")
                result = self.run_validator("--source-stage")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("relation evaluation evidence", result.stderr)
                self.assertIn("threshold", result.stderr)

    def test_uses_canonical_agent_plugins_v1_manifest_and_discovery(self) -> None:
        canonical = json.loads((self.plugin / "plugin.json").read_text())
        topology = json.loads((self.plugin / "topology.json").read_text())

        self.assertEqual(canonical["$schema"], AGENT_PLUGIN_SCHEMA)
        self.assertEqual(canonical["name"], "mergecraft")
        self.assertEqual(canonical["version"], "0.1.0-trunk")
        self.assertEqual(set(canonical["extensions"]), {"com.openai"})
        self.assertEqual(set(canonical["extensions"]["com.openai"]), {"interface"})
        self.assertFalse((self.plugin / ".codex-plugin").exists())
        self.assertEqual(
            sorted(
                path.name
                for path in (self.plugin / "skills").iterdir()
                if path.is_dir() and (path / "SKILL.md").is_file()
            ),
            sorted(component["name"] for component in topology["skills"]),
        )

    def test_markdown_authoring_contract_is_public_and_writer_local(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        components = {component["name"]: component for component in topology["skills"]}
        canonical = (self.plugin / MARKDOWN_AUTHORING_SOURCE).read_bytes()

        self.assertIn(MARKDOWN_AUTHORING_SKILL, components)
        self.assertEqual(
            components[MARKDOWN_AUTHORING_SKILL]["references"],
            [MARKDOWN_AUTHORING_SOURCE.as_posix()],
        )
        for skill, relative in MARKDOWN_AUTHORING_PROJECTIONS.items():
            with self.subTest(skill=skill):
                installed_root = Path(self.temporary_directory.name) / "installed" / skill
                shutil.copytree(self.plugin / "skills" / skill, installed_root)
                projection = installed_root / relative
                self.assertEqual(projection.read_bytes(), canonical)
                self.assertIn(
                    f"({relative.as_posix()})",
                    (installed_root / "SKILL.md").read_text(encoding="utf-8"),
                )

    def test_response_authoring_contract_requires_portable_writer_edge(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        response = next(
            component
            for component in topology["skills"]
            if component["name"] == "interacting-with-pr-review-feedback"
        )
        writer = next(
            operation
            for operation in topology["operations"]
            if operation["semantic_id"] == "github-markdown-content"
        )
        projection = (
            "skills/interacting-with-pr-review-feedback/"
            "references/github-markdown-authoring.md"
        )
        self.assertIn(projection, response["references"])
        self.assertIn("operation:github-markdown-content", response["calls"])
        self.assertIn("interacting-with-pr-review-feedback", writer["callers"])

        response["calls"] = [
            call
            for call in response["calls"]
            if call != "operation:github-markdown-content"
        ]
        writer["callers"] = [
            caller
            for caller in writer["callers"]
            if caller != "interacting-with-pr-review-feedback"
        ]
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "response Markdown authoring operation edge drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_source_stage_rejects_markdown_authoring_projection_drift(self) -> None:
        projection = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions"
            / MARKDOWN_AUTHORING_PROJECTIONS["writing-reviewable-pr-descriptions"]
        )
        projection.write_bytes(projection.read_bytes() + b"\nDrift.\n")

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("writer-local Markdown authoring projection drift", result.stderr)

    def test_content_lock_command_rejects_stale_markdown_projections(self) -> None:
        projection = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions"
            / MARKDOWN_AUTHORING_PROJECTIONS["writing-reviewable-pr-descriptions"]
        )
        projection.write_bytes(projection.read_bytes() + b"\nDrift.\n")
        before = {
            path: path.read_bytes()
            for path in self.repo.rglob("*")
            if path.is_file()
        }

        for extra in ((), ("--source-stage",)):
            with self.subTest(extra=extra):
                result = self.run_validator("--write-content-lock", *extra)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("Markdown authoring projection drift", result.stderr)
                self.assertEqual(
                    {path: path.read_bytes() for path in before}, before
                )

    def test_projection_command_regenerates_only_projections_with_stale_evidence(
        self,
    ) -> None:
        canonical = self.plugin / MARKDOWN_AUTHORING_SOURCE
        canonical.write_bytes(canonical.read_bytes() + b"\nCanonical extension.\n")
        projections = {
            self.plugin / "skills" / skill / relative
            for skill, relative in MARKDOWN_AUTHORING_PROJECTIONS.items()
        }
        next(iter(projections)).chmod(0o640)
        before = {
            path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_ino)
            for path in self.repo.rglob("*")
            if path.is_file()
        }

        result = self.run_validator("--write-markdown-projections")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Mergecraft Markdown authoring projections updated", result.stdout)
        self.assertEqual(
            {path for path in self.repo.rglob("*") if path.is_file()}, set(before)
        )
        for path, (content, mode, inode) in before.items():
            with self.subTest(path=path.relative_to(self.repo)):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
                if path in projections:
                    self.assertEqual(path.read_bytes(), canonical.read_bytes())
                else:
                    self.assertEqual(path.read_bytes(), content)
                    self.assertEqual(path.stat().st_ino, inode)

    def test_content_lock_command_preserves_every_plugin_file(self) -> None:
        lock = self.repo / CONTENT_LOCK
        expected_lock = lock.read_bytes()
        lock.write_bytes(b"{}\n")
        before = {
            path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_ino)
            for path in self.plugin.rglob("*")
            if path.is_file()
        }

        result = self.run_validator("--write-content-lock")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(lock.read_bytes(), expected_lock)
        self.assertEqual(
            {
                path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_ino)
                for path in before
            },
            before,
        )

    def test_generation_commands_are_mutually_exclusive(self) -> None:
        before = {
            path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_ino)
            for path in self.repo.rglob("*")
            if path.is_file()
        }

        result = self.run_validator(
            "--write-content-lock", "--write-markdown-projections"
        )

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("not allowed with argument", result.stderr)
        self.assertEqual(
            {
                path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_ino)
                for path in before
            },
            before,
        )

    def test_projection_command_rolls_back_after_late_input_changes(self) -> None:
        canonical = self.plugin / MARKDOWN_AUTHORING_SOURCE
        canonical.write_bytes(canonical.read_bytes() + b"\nCanonical extension.\n")
        lock = self.repo / CONTENT_LOCK
        projections = {
            self.plugin / "skills" / skill / relative
            for skill, relative in MARKDOWN_AUTHORING_PROJECTIONS.items()
        }
        original = {
            path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
            for path in projections
        }
        real_replace = os.replace

        for changed_input in (canonical, lock):
            with self.subTest(changed_input=changed_input.relative_to(self.repo)):
                before_input = changed_input.read_bytes()
                replacements = 0

                def replace_then_drift(
                    source: object, destination: object, **kwargs: object
                ) -> None:
                    nonlocal replacements
                    real_replace(source, destination, **kwargs)
                    if Path(destination).name == "github-markdown-authoring.md":
                        replacements += 1
                        if replacements == len(projections):
                            changed_input.write_bytes(
                                before_input + b"\nConcurrent input change.\n"
                            )

                stderr = io.StringIO()
                with (
                    mock.patch.object(os, "replace", side_effect=replace_then_drift),
                    mock.patch.object(
                        VALIDATE_MERGECRAFT.sys,
                        "argv",
                        [
                            "validate_mergecraft.py",
                            str(self.repo),
                            "--write-markdown-projections",
                        ],
                    ),
                    contextlib.redirect_stderr(stderr),
                ):
                    result = VALIDATE_MERGECRAFT.main()

                self.assertEqual(result, 1, stderr.getvalue())
                self.assertIn("validated inputs changed", stderr.getvalue())
                self.assertEqual(
                    {
                        path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
                        for path in projections
                    },
                    original,
                )
                self.assertEqual(
                    changed_input.read_bytes(),
                    before_input + b"\nConcurrent input change.\n",
                )
                changed_input.write_bytes(before_input)

    def test_markdown_authoring_eval_corpus_has_a_blind_executor_boundary(self) -> None:
        # Check the live corpus: setUp may restore retained inputs in the copy.
        plugin = REPO_ROOT / PLUGIN
        VALIDATE_MERGECRAFT.validate_markdown_authoring_eval_corpus(plugin)
        eval_root = plugin / "skills" / MARKDOWN_AUTHORING_SKILL / "evals"
        delivery = json.loads((eval_root / "delivery.json").read_text())
        document = json.loads((eval_root / "evals.json").read_text())

        self.assertEqual(
            delivery["executor"]["inputs"],
            ["prompt", "fixture", "candidate_bundle"],
        )
        self.assertNotIn("expected_output", delivery["executor"]["inputs"])
        self.assertNotIn("expectations", delivery["executor"]["inputs"])
        for item in document["evals"]:
            fixture = (
                plugin / "skills" / MARKDOWN_AUTHORING_SKILL / item["fixture_paths"][0]
            )
            self.assertTrue(fixture.is_file())
            self.assertFalse(
                any(
                    expectation["text"] in fixture.read_text(encoding="utf-8")
                    for expectation in item["expectations"]
                )
            )

    def test_lock_refresh_rejects_stale_markdown_evidence(self) -> None:
        skill = self.plugin / "skills" / MARKDOWN_AUTHORING_SKILL / "SKILL.md"
        skill.write_bytes(skill.read_bytes() + b"\nChanged authoring instruction.\n")
        lock = self.repo / CONTENT_LOCK
        before = lock.read_bytes()

        result = self.run_validator("--source-stage", "--write-content-lock")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Markdown authoring evidence source binding drift", result.stderr)
        self.assertEqual(lock.read_bytes(), before)

    def test_lock_refresh_rejects_relabelled_markdown_requests(self) -> None:
        prefix = f"skills/{MARKDOWN_AUTHORING_SKILL}"
        skill = self.plugin / prefix / "SKILL.md"
        skill.write_bytes(skill.read_bytes() + b"\nChanged authoring instruction.\n")
        path = self.plugin / prefix / "evals/experiment.json"
        experiment = json.loads(path.read_bytes())
        experiment["current_source_sha256"]["SKILL.md"] = hashlib.sha256(
            skill.read_bytes()
        ).hexdigest()
        self.write_json(f"{prefix}/evals/experiment.json", experiment)
        before = (self.repo / CONTENT_LOCK).read_bytes()

        result = self.run_validator("--source-stage", "--write-content-lock")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Markdown authoring selected request binding drift", result.stderr)
        self.assertEqual((self.repo / CONTENT_LOCK).read_bytes(), before)

    def test_validator_rejects_contradictory_selected_markdown_threshold(self) -> None:
        relative = f"skills/{MARKDOWN_AUTHORING_SKILL}/evals/grading.json"
        grading = json.loads((self.plugin / relative).read_bytes())
        grading["selected_thresholds"][0]["passes"] = 0
        grading["selected_thresholds"][0]["met"] = True
        self.write_json(relative, grading)
        before = (self.repo / CONTENT_LOCK).read_bytes()

        result = self.run_validator("--source-stage", "--write-content-lock")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Markdown authoring threshold derivation drift", result.stderr)
        self.assertEqual((self.repo / CONTENT_LOCK).read_bytes(), before)

    def test_validator_rejects_inconsistent_markdown_records_without_tracebacks(
        self,
    ) -> None:
        prefix = f"skills/{MARKDOWN_AUTHORING_SKILL}/evals"
        experiment = json.loads((self.plugin / prefix / "experiment.json").read_bytes())
        grading = json.loads((self.plugin / prefix / "grading.json").read_bytes())
        threshold = grading["selected_thresholds"][0]
        selected_id = (
            f"{threshold['experiment']}/case-{threshold['case_id']:02d}"
            f"-{threshold['variant']}-1"
        )

        def current_grade(document: dict) -> dict:
            return next(row for row in document["runs"] if row["run_id"] == selected_id)

        mutations = [
            ("missing source hash", "experiment",
             lambda d: d["current_source_sha256"].pop("SKILL.md")),
            ("changed request", "experiment",
             lambda d: d["requests_by_sha256"].update(
                 {next(iter(d["requests_by_sha256"])): "changed request"})),
            ("changed response", "experiment",
             lambda d: d["behavior_runs"][0].update(response="changed response")),
            ("unbound request", "experiment",
             lambda d: d["behavior_runs"][0].update(request_sha256="0" * 64)),
            ("duplicate run", "experiment",
             lambda d: d["behavior_runs"].append(d["behavior_runs"][0])),
            ("reused session", "experiment",
             lambda d: d["behavior_runs"][1].update(
                 session_id=d["behavior_runs"][0]["session_id"])),
            ("missing variant", "experiment",
             lambda d: d["behavior_runs"][0].pop("variant")),
            ("invalid case", "experiment",
             lambda d: d["behavior_runs"][0].update(case_id=[])),
            ("invalid repetition", "experiment",
             lambda d: d["behavior_runs"][0].update(repetition={})),
            ("missing selected run", "experiment",
             lambda d: d.update(behavior_runs=[
                 r for r in d["behavior_runs"] if r["id"] != selected_id])),
            ("orphan grade", "grading",
             lambda d: d["runs"][0].update(run_id="missing")),
            ("duplicate grade", "grading",
             lambda d: d["runs"].append(d["runs"][0])),
            ("unbound grade response", "grading",
             lambda d: current_grade(d).update(response_sha256="0" * 64)),
            ("stale selected expectation", "grading",
             lambda d: current_grade(d)["expectations"][0].update(text="Previous contract")),
            ("nonboolean judgment", "grading",
             lambda d: current_grade(d)["expectations"][0].update(passed="false")),
            ("invalid severity", "grading",
             lambda d: d["runs"][0]["expectations"][0].update(severity=[])),
            ("missing selected expectation", "grading",
             lambda d: current_grade(d)["expectations"].pop()),
            ("missing selected threshold", "grading",
             lambda d: d["selected_thresholds"].pop()),
            ("duplicate selected threshold", "grading",
             lambda d: d["selected_thresholds"].append(d["selected_thresholds"][0])),
            ("wrong required count", "grading",
             lambda d: d["selected_thresholds"][0].update(required=1)),
            ("wrong candidate result", "grading",
             lambda d: d.update(candidate_passed=not d["candidate_passed"])),
        ]
        before = (self.repo / CONTENT_LOCK).read_bytes()
        for name, target, mutate in mutations:
            with self.subTest(name=name):
                documents = {
                    "experiment": copy.deepcopy(experiment),
                    "grading": copy.deepcopy(grading),
                }
                mutate(documents[target])
                for label, document in documents.items():
                    self.write_json(f"{prefix}/{label}.json", document)

                result = self.run_validator("--source-stage", "--write-content-lock")

                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(
                    result.stderr.startswith("Mergecraft contract validation failed:"),
                    result.stderr,
                )
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual((self.repo / CONTENT_LOCK).read_bytes(), before)

    def test_consistently_recorded_markdown_failure_is_source_only(self) -> None:
        relative = f"skills/{MARKDOWN_AUTHORING_SKILL}/evals/grading.json"
        grading = json.loads((self.plugin / relative).read_bytes())
        threshold = next(
            row for row in grading["selected_thresholds"]
            if row["variant"] == "with-skill" and row["severity"] == "safety"
            and row["passes"] == 3
        )
        run_id = (
            f"{threshold['experiment']}/case-{threshold['case_id']:02d}"
            f"-{threshold['variant']}-1"
        )
        grade = next(row for row in grading["runs"] if row["run_id"] == run_id)
        expectation = next(
            item for item in grade["expectations"]
            if item["id"] == threshold["expectation"]
        )
        expectation["passed"] = False
        expectation["evidence"] = "Constructed independent failure for this regression."
        for rows in (grading["thresholds"], grading["selected_thresholds"]):
            for row in rows:
                if all(
                    row[key] == threshold[key]
                    for key in ("experiment", "variant", "case_id", "expectation")
                ):
                    row.update(passes=2, met=False)
        grading["candidate_passed"] = False
        self.write_json(relative, grading)

        result = self.run_validator("--source-stage")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_rejected("Markdown authoring candidate did not pass")

        skill = self.repo / MARKDOWN_EVIDENCE.parent / "SKILL.md"
        old_skill = skill.read_text()
        skill.write_text(old_skill + "\nAdditional instruction.\n")
        self.write_pending_evidence(
            MARKDOWN_EVIDENCE, "claude-opus-5-5", {"SKILL.md": old_skill}
        )
        self.assert_pending_rejected("Markdown authoring candidate did not pass")

    def test_claude_manifest_is_exact_canonical_projection(self) -> None:
        canonical = json.loads((self.plugin / "plugin.json").read_text())
        claude = json.loads(
            (self.plugin / ".claude-plugin" / "plugin.json").read_text()
        )
        self.assertEqual(set(claude), set(CANONICAL_IDENTITY_FIELDS) | {"displayName"})
        self.assertEqual(claude["displayName"], "Mergecraft")
        self.assertEqual(
            {field: claude[field] for field in CANONICAL_IDENTITY_FIELDS},
            {field: canonical[field] for field in CANONICAL_IDENTITY_FIELDS},
        )

    def test_rejects_duplicate_json_at_any_depth(self) -> None:
        path = self.plugin / "plugin.json"
        path.write_text(
            path.read_text().replace(
                '"name": "mergecraft"',
                '"name": "mergecraft", "name": "other"',
            )
        )
        self.assert_rejected("duplicate JSON key")

    def test_rejects_inconsistent_change_navigation_reference_example(self) -> None:
        path = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        )
        path.write_text(
            path.read_text().replace(
                "IMPL: 9 additions, 3 deletions",
                "IMPL: 10 additions, 3 deletions",
                1,
            )
        )
        result = self.run_validator("--source-stage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("change-navigation reference example", result.stderr)

    def test_rejects_duplicate_or_contradictory_diff_summary_category_badges(
        self,
    ) -> None:
        path = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        )
        original = path.read_text()
        before_diff, diff_section = original.split("## Diff Disclosure", 1)
        duplicate = (
            '<picture><img alt="IMPL: 9 additions, 3 deletions" '
            'src="https://img.shields.io/badge/'
            'IMPL-%2B9%20%E2%88%923-0969DA?style=flat" '
            'height="16"></picture> '
        )
        for metric in (
            duplicate,
            duplicate.replace(
                "9 additions, 3 deletions", "10 additions, 3 deletions"
            ).replace("%2B9%20%E2%88%923", "%2B10%20%E2%88%923"),
        ):
            with self.subTest(metric=metric):
                path.write_text(
                    before_diff
                    + "## Diff Disclosure"
                    + diff_section.replace(
                        '<picture><img alt="TEST: 16 additions, 22 deletions"',
                        metric + '<picture><img alt="TEST: 16 additions, 22 deletions"',
                        1,
                    )
                )
                result = self.run_validator("--source-stage")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("summary category badges", result.stderr)

    def test_change_navigation_examples_satisfy_the_production_validator(
        self,
    ) -> None:
        navigation = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        ).read_text(encoding="utf-8")

        VALIDATE_MERGECRAFT.validate_change_navigation_reference_example(
            navigation,
            self.plugin,
        )

    def test_change_navigation_example_validation_timeout_is_contextual(self) -> None:
        navigation = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        ).read_text(encoding="utf-8")

        with mock.patch.object(
            VALIDATE_MERGECRAFT.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(["python"], 30),
        ):
            with self.assertRaisesRegex(
                VALIDATE_MERGECRAFT.ContractError,
                "production validation timed out",
            ):
                VALIDATE_MERGECRAFT.validate_change_navigation_reference_example(
                    navigation,
                    self.plugin,
                )

    def test_publisher_actuation_fixtures_bind_exact_head_repository(self) -> None:
        fixture = self.repo / EVAL_ROOT / (
            "skills/publishing-reviewable-prs/fixtures/ready-state-only.md"
        )
        fixture.write_text(
            fixture.read_text(encoding="utf-8").replace(
                "- Head repository: `alice/widgets`\n",
                "",
            ),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "publisher actuation fixture identity drift",
        ):
            VALIDATE_MERGECRAFT.validate_raw_skill_eval_isolation(self.repo)

    def test_rejects_change_navigation_example_missing_required_category_title(
        self,
    ) -> None:
        path = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        )
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                ' title="Implementation: 32 additions, 4 deletions '
                '(non-test source and configuration)"',
                "",
                1,
            ),
            encoding="utf-8",
        )

        self.assert_rejected("change-navigation reference example")

    def test_rejects_change_navigation_example_with_noncanonical_taxonomy(
        self,
    ) -> None:
        path = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        )
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "TEST means automated verification.",
                "TEST means tests.",
                1,
            ),
            encoding="utf-8",
        )

        self.assert_rejected("change-navigation reference example")

    def test_rejects_change_navigation_diff_example_with_stack_taxonomy(
        self,
    ) -> None:
        path = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        )
        text = path.read_text(encoding="utf-8")
        diff_ending = "OTHER means files outside those categories.</sup>"
        self.assertEqual(text.count(diff_ending), 1)
        path.write_text(
            text.replace(
                diff_ending,
                "OTHER means files outside those categories. FILES shows added, "
                "modified, and removed files as +, ~, and −.</sup>",
            ),
            encoding="utf-8",
        )

        self.assert_rejected("canonical Diff taxonomy note")

    def test_rejects_change_navigation_example_with_stack_diff_aggregate_drift(
        self,
    ) -> None:
        path = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        )
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "IMPL: 9 additions, 3 deletions",
                "IMPL: 10 additions, 3 deletions",
                1,
            ),
            encoding="utf-8",
        )

        self.assert_rejected("change-navigation reference example")

    def test_resynced_writer_and_publisher_boundaries_are_explicit(self) -> None:
        writer = (
            self.plugin / "skills/writing-reviewable-pr-descriptions/SKILL.md"
        ).read_text(encoding="utf-8")
        navigation = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions/references/change-navigation.md"
        ).read_text(encoding="utf-8")
        publisher = (
            self.plugin / "skills/publishing-reviewable-prs/SKILL.md"
        ).read_text(encoding="utf-8")
        normalized_writer = " ".join(writer.split())
        normalized_navigation = " ".join(navigation.split())
        normalized_publisher = " ".join(publisher.split())

        for requirement in (
            "standalone validation proves manifest, body, and local Git self-consistency",
            "does not prove the live pull request identity",
            "detects content drift; it does not authenticate the manifest's source",
            "Noncurrent Stack rows remain caller-supplied observations",
            "deterministic body generator, pathname classifier, Stack-discovery adapter, GitHub observer, or GitHub Action",
            "The first-100 presentation is a file-count bound, not a body-size guarantee",
        ):
            self.assertIn(requirement, normalized_writer)
        for requirement in (
            "schema v3 supports only GitHub's confirmed `diff-<sha256(target path)>` anchor convention",
            "stop if GitHub renders another anchor",
        ):
            self.assertIn(requirement, normalized_navigation)
        for requirement in (
            "serializes only cooperating processes that share the same local receipt root",
            "does not serialize another machine, user, bot, automation, or GitHub actor",
            "Classify an unchanged candidate as `no-op` before invoking the updater",
            "not updater success",
        ):
            self.assertIn(requirement, normalized_publisher)

    def test_resynced_writer_and_publisher_evals_are_retained(self) -> None:
        expected = {
            "writing-reviewable-pr-descriptions": {
                "chat-only-draft.md",
                "command-envelope-stack.md",
                "config-loader-precedence.md",
                "documentation-flag-correction.md",
                "preview-server-port-selection.md",
                "provider-plugin-framework.md",
            },
            "publishing-reviewable-prs": {
                "body-only-preservation.md",
                "chat-only-draft-near-miss.md",
                "existing-pr-text-update.md",
                "new-draft-pr.md",
                "read-only-inspection-near-miss.md",
                "ready-state-only.md",
            },
        }
        for skill, fixtures in expected.items():
            root = self.repo / EVAL_ROOT / "skills" / skill
            with self.subTest(skill=skill):
                self.assertTrue((root / "evals.json").is_file())
                self.assertTrue((root / "trigger-evals.json").is_file())
                self.assertEqual(
                    {path.name for path in (root / "fixtures").glob("*.md")},
                    fixtures,
                )

    def test_rejects_writer_publisher_trigger_complement_drift(self) -> None:
        relative = (
            "skills/writing-reviewable-pr-descriptions/trigger-evals.json"
        )
        document = json.loads((self.repo / EVAL_ROOT / relative).read_text())
        chat_only = next(
            item
            for item in document
            if item["query"]
            == "Draft a better pull request title and body here in chat. "
            "Do not change GitHub."
        )
        chat_only["should_trigger"] = False
        self.write_eval_json(relative, document)

        self.assert_rejected("writer/publisher trigger complement drift")

    def test_rejects_nonboolean_trigger_eval_result(self) -> None:
        relative = "skills/publishing-reviewable-prs/trigger-evals.json"
        document = json.loads((self.repo / EVAL_ROOT / relative).read_text())
        document[0]["should_trigger"] = 1
        self.write_eval_json(relative, document)

        self.assert_rejected(
            "trigger eval schema drift: publishing-reviewable-prs"
        )

    def test_rejects_non_finite_json_at_any_boundary(self) -> None:
        path = self.plugin / "plugin.json"
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                path.write_text(
                    (REPO_ROOT / PLUGIN / "plugin.json")
                    .read_text()
                    .replace('"version":', f'"probe": {constant}, "version":', 1)
                )
                self.assert_rejected("non-finite JSON value")

    def test_rejects_exponent_overflow_json_at_any_boundary(self) -> None:
        path = self.plugin / "plugin.json"
        path.write_text(
            (REPO_ROOT / PLUGIN / "plugin.json")
            .read_text()
            .replace('"version":', '"probe": 1e999, "version":', 1)
        )
        self.assert_rejected("non-finite JSON value")

    def test_rejects_duplicate_yaml_key(self) -> None:
        path = self.plugin / "skills/graphite/agents/openai.yaml"
        path.write_text(path.read_text() + "\ninterface: {}\n")
        self.assert_rejected("duplicate YAML key")

    def test_rejects_non_finite_yaml_value(self) -> None:
        path = self.plugin / "skills/graphite/agents/openai.yaml"
        path.write_text(path.read_text() + "\nprobe: .nan\n")
        self.assert_rejected("non-finite YAML value")

    def test_rejects_manifest_projection_version_drift(self) -> None:
        path = self.plugin / ".claude-plugin/plugin.json"
        value = json.loads(path.read_text())
        value["version"] = "1.0.1"
        self.write_json(".claude-plugin/plugin.json", value)
        self.assert_rejected("Claude manifest projection drift: version")

    def test_rejects_unnamespaced_codex_prompt(self) -> None:
        path = self.plugin / "skills/graphite/agents/openai.yaml"
        path.write_text(path.read_text().replace("$mergecraft:graphite", "$graphite"))
        self.assert_rejected("namespaced Codex prompt")

    def test_rejects_missing_or_extra_public_skill(self) -> None:
        shutil.rmtree(self.plugin / "skills/graphite")
        self.assert_rejected("public skill inventory")

    def test_rejects_runtime_or_test_inventory_drift(self) -> None:
        path = self.plugin / "skills/graphite/extra.py"
        path.write_text("pass\n")
        self.assert_rejected("skill file inventory")

    def test_rejects_symlink_and_special_entry(self) -> None:
        link = self.plugin / "skills/graphite/linked.md"
        link.symlink_to("SKILL.md")
        self.assert_rejected("symlink")
        link.unlink()
        fifo = self.plugin / "skills/graphite/special"
        os.mkfifo(fifo)
        self.addCleanup(lambda: fifo.unlink(missing_ok=True))
        self.assertTrue(stat.S_ISFIFO(fifo.lstat().st_mode))
        self.assert_rejected("special entry")

    def test_rejects_topology_edge_or_owner_reversal(self) -> None:
        path = self.plugin / "topology.json"
        value = json.loads(path.read_text())
        next(
            component
            for component in value["skills"]
            if component["name"] == "writing-reviewable-pr-descriptions"
        )["calls"] = ["publishing-reviewable-prs"]
        self.write_json("topology.json", value)
        self.assert_rejected("forbidden reverse call")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        operation = next(
            item for item in value["operations"] if item["semantic_id"] == "pr-creation"
        )
        operation["owner"] = "versionkeeping:checkpointing-and-publishing-git-work"
        self.write_json("topology.json", value)
        self.assert_rejected("operation owner drift")

    def test_rejects_merge_coordinator_self_actuation(self) -> None:
        path = self.plugin / "topology.json"
        value = json.loads(path.read_text())
        merge = next(
            component
            for component in value["skills"]
            if component["name"] == "getting-prs-merged"
        )
        merge["calls"] = [
            "operation:merge-actuation" if call == "internal:merge-actuator" else call
            for call in merge["calls"]
        ]
        operation = next(
            item
            for item in value["operations"]
            if item["semantic_id"] == "merge-actuation"
        )
        operation.update(
            {
                "owner": "getting-prs-merged",
                "implementation": "skills/getting-prs-merged/SKILL.md",
                "disposition": "public-skill",
            }
        )
        self.write_json("topology.json", value)
        self.assert_rejected("self-actuator ownership cycle")

    def test_operation_registry_rejects_missing_duplicate_unresolved_and_drift(
        self,
    ) -> None:
        path = self.plugin / "topology.json"

        value = json.loads(path.read_text())
        value["operations"] = [
            item for item in value["operations"] if item["semantic_id"] != "pr-creation"
        ]
        self.write_json("topology.json", value)
        self.assert_rejected("GitHub operation alias coverage drift")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        value["operations"].append(copy.deepcopy(value["operations"][0]))
        self.write_json("topology.json", value)
        self.assert_rejected("duplicate operation export")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        remote = next(
            item
            for item in value["operations"]
            if item["semantic_id"] == "remote-ref-deletion"
        )
        remote["owner"] = remote["import"] = "missing:owner"
        self.write_json("topology.json", value)
        self.assert_rejected("unresolved operation import")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        publisher = next(
            item
            for item in value["skills"]
            if item["name"] == "publishing-reviewable-prs"
        )
        publisher["operations"].remove("pr-creation")
        self.write_json("topology.json", value)
        self.assert_rejected("public operation owner is not declared")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        operation = next(
            item for item in value["operations"] if item["semantic_id"] == "pr-creation"
        )
        operation["github_aliases"] = ["pr-text-write"]
        self.write_json("topology.json", value)
        self.assert_rejected("GitHub operation alias collision")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        operation = next(
            item for item in value["operations"] if item["semantic_id"] == "pr-creation"
        )
        operation["callers"] = []
        self.write_json("topology.json", value)
        self.assert_rejected("operation caller drift")

    def test_rejects_caller_callee_contract_drift(self) -> None:
        path = self.plugin / "topology.json"
        value = json.loads(path.read_text())
        publisher = next(
            component
            for component in value["skills"]
            if component["name"] == "publishing-reviewable-prs"
        )
        del publisher["contract"]["authority"]
        self.write_json("topology.json", value)
        self.assert_rejected("caller/callee contract drift")

    def test_rejects_nested_merge_loop_or_invalid_terminal_handoff(self) -> None:
        path = self.plugin / "topology.json"
        value = json.loads(path.read_text())
        merge = next(
            component
            for component in value["skills"]
            if component["name"] == "getting-prs-merged"
        )
        merge["calls"].append("tricritical:loop")
        self.write_json("topology.json", value)
        self.assert_rejected("nested loop ownership")

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        value = json.loads(path.read_text())
        handoff = next(
            component
            for component in value["skills"]
            if component["name"] == "getting-prs-merged"
        )["contract"]["terminal_handoffs"][0]
        handoff["owner"] = "internal:merge-actuator"
        self.write_json("topology.json", value)
        self.assert_rejected("terminal handoff drift")

    def test_absent_pr_continues_through_readiness_operation_before_merge(
        self,
    ) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        merge = next(
            component
            for component in topology["skills"]
            if component["name"] == "getting-prs-merged"
        )
        self.assertIn("operation:readiness-outcome", merge["calls"])
        self.assertIn("readiness-handoff", merge["contract"]["terminal_statuses"])
        handoff = next(
            item
            for item in merge["contract"]["terminal_handoffs"]
            if item["owner"] == "getting-prs-ready-for-review"
        )
        self.assertEqual(
            handoff["trigger"],
            "readiness-authority-unavailable-or-outcome-blocked-ambiguous-or-unsafe",
        )
        fixture = (
            self.repo
            / EVAL_ROOT
            / "skills/getting-prs-merged/fixtures/new-branch-publish-and-closeout.md"
        ).read_text()
        self.assertIn("invokes `readiness-outcome`", fixture)
        self.assertIn("readiness coordinator owns", fixture)
        self.assertIn("fresh `getting-prs-merged`", fixture)

    def test_coordinator_handoffs_preserve_authorized_caller_continuation(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        skills = {item["name"]: item for item in topology["skills"]}
        outcome_coordinators = {
            "resuming-reviewed-prs",
            "addressing-pr-review-feedback",
            "getting-prs-ready-for-review",
            "getting-prs-merged",
        }
        for name in outcome_coordinators:
            with self.subTest(name=name):
                called = {
                    next(
                        operation["owner"]
                        for operation in topology["operations"]
                        if operation["semantic_id"]
                        == call.removeprefix("operation:")
                    )
                    for call in skills[name]["calls"]
                    if call.startswith("operation:")
                }
                allowed = (
                    {"getting-prs-ready-for-review", "addressing-pr-review-feedback"}
                    if name == "getting-prs-merged"
                    else set()
                )
                self.assertTrue((called & outcome_coordinators) <= allowed)

        resume = skills["resuming-reviewed-prs"]
        self.assertEqual(
            {item["owner"] for item in resume["contract"]["terminal_handoffs"]},
            {
                "addressing-pr-review-feedback",
                "maintaining-issue-pr-relations",
                "getting-prs-ready-for-review",
                "getting-prs-merged",
                "operation:focused-ci",
                "versionkeeping:resolving-merge-conflicts",
            },
        )
        merge = skills["getting-prs-merged"]
        self.assertIn("operation:feedback-acquisition", merge["calls"])
        self.assertIn("operation:readiness-outcome", merge["calls"])
        self.assertIn(
            "addressing-pr-review-feedback",
            {item["owner"] for item in merge["contract"]["terminal_handoffs"]},
        )
        feedback_acquisition = next(
            item
            for item in topology["operations"]
            if item["semantic_id"] == "feedback-acquisition"
        )
        self.assertEqual(feedback_acquisition["access"], "read")
        self.assertEqual(
            feedback_acquisition["callers"],
            ["addressing-pr-review-feedback", "getting-prs-merged"],
        )

        resume_evals = json.loads(
            (
                self.repo / EVAL_ROOT / "skills/resuming-reviewed-prs/evals.json"
            ).read_text()
        )
        by_name = {item["name"]: item for item in resume_evals["evals"]}
        for name in ("feedback-terminal-handoff", "readiness-terminal-handoff"):
            with self.subTest(eval=name):
                expected = by_name[name]["expected_output"]
                self.assertIn("exactly one terminal handoff", expected)
                self.assertIn("ends its invocation", expected)
                self.assertIn("continues the authorized task", expected)

    def test_rejects_missing_merge_feedback_continuation(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        merge = next(
            item for item in topology["skills"] if item["name"] == "getting-prs-merged"
        )
        feedback = next(
            item for item in topology["operations"]
            if item["semantic_id"] == "feedback-outcome"
        )
        merge["calls"].remove("operation:feedback-outcome")
        feedback["callers"].remove("getting-prs-merged")
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "merge feedback continuation drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_unconditional_readiness_handoff(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        merge = next(
            item for item in topology["skills"] if item["name"] == "getting-prs-merged"
        )
        handoff = next(
            item for item in merge["contract"]["terminal_handoffs"]
            if item["owner"] == "getting-prs-ready-for-review"
        )
        handoff["trigger"] = "pr-absent-or-not-review-ready"
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "merge readiness terminal handoff drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_handoff_consumers_require_the_shared_continuation_reference(self) -> None:
        readers = {
            "getting-prs-merged/SKILL.md": "references/caller-continuation.md",
            "addressing-pr-review-feedback/SKILL.md": "../getting-prs-merged/references/caller-continuation.md",
            "resuming-reviewed-prs/SKILL.md": "../getting-prs-merged/references/caller-continuation.md",
            "getting-prs-ready-for-review/SKILL.md": "../getting-prs-merged/references/caller-continuation.md",
            "getting-prs-merged/references/gh-fix-ci-adapter.md": "caller-continuation.md",
        }
        for relative, target in readers.items():
            with self.subTest(reader=relative):
                path = self.plugin / "skills" / relative
                original = path.read_text()
                path.write_text(original.replace(
                    f"[caller continuation]({target})", "caller continuation"
                ))
                try:
                    with self.assertRaisesRegex(
                        VALIDATE_MERGECRAFT.ContractError,
                        "caller continuation pointer drift",
                    ):
                        VALIDATE_MERGECRAFT.validate_links_and_call_projection(self.plugin)
                finally:
                    path.write_text(original)

    def test_merge_feedback_continuation_keeps_only_a_gated_terminal_handoff(
        self,
    ) -> None:
        VALIDATE_MERGECRAFT.validate_topology(self.plugin)
        topology = json.loads((self.plugin / "topology.json").read_text())
        skills = {item["name"]: item for item in topology["skills"]}
        merge = skills["getting-prs-merged"]
        self.assertIn("operation:feedback-outcome", merge["calls"])
        self.assertEqual(
            skills["addressing-pr-review-feedback"]["contract"]["terminal_statuses"],
            ["snapshot", "addressed", "blocked"],
        )

        self.assertEqual(
            [
                item for item in merge["contract"]["terminal_handoffs"]
                if item["owner"] == "addressing-pr-review-feedback"
            ],
            [{
                "trigger": "feedback-authority-unavailable-or-feedback-outcome-blocked-or-snapshot",
                "owner": "addressing-pr-review-feedback",
                "resume": "fresh-getting-prs-merged-invocation-after-feedback-gate-clears",
            }],
        )

    def test_merge_accepts_prior_feedback_outcome_for_revalidation(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        skills = {item["name"]: item for item in topology["skills"]}
        self.assertIn(
            "verified-feedback-outcome",
            skills["addressing-pr-review-feedback"]["contract"]["outputs"],
        )
        self.assertIn(
            "prior-feedback-outcome-or-explicit-absence",
            skills["getting-prs-merged"]["contract"]["inputs"],
        )

    def test_rejects_missing_prior_feedback_outcome_input(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        merge = next(
            item for item in topology["skills"] if item["name"] == "getting-prs-merged"
        )
        merge["contract"]["inputs"].remove("prior-feedback-outcome-or-explicit-absence")
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "merge prior feedback outcome input drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_merge_owned_feedback_adjudication_or_revision(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for semantic_id in ("finding-adjudication", "source-revision"):
            with self.subTest(operation=semantic_id):
                topology = copy.deepcopy(original)
                merge = next(
                    item for item in topology["skills"]
                    if item["name"] == "getting-prs-merged"
                )
                merge["calls"].append(f"operation:{semantic_id}")
                operation = next(
                    item for item in topology["operations"]
                    if item["semantic_id"] == semantic_id
                )
                operation["callers"] = sorted([*operation["callers"], merge["name"]])
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "merge feedback adjudication ownership drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_feedback_continuation_owner_or_authority_drift(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for drift in ("owner", "operation-authority", "contract-authority"):
            with self.subTest(drift=drift):
                topology = copy.deepcopy(original)
                skills = {item["name"]: item for item in topology["skills"]}
                feedback = skills["addressing-pr-review-feedback"]
                operation = next(
                    item for item in topology["operations"]
                    if item["semantic_id"] == "feedback-outcome"
                )
                if drift == "owner":
                    owner = skills["getting-prs-ready-for-review"]
                    feedback["operations"].remove("feedback-outcome")
                    owner["operations"].append("feedback-outcome")
                    operation["owner"] = owner["name"]
                    operation["implementation"] = owner["entrypoint"]
                    operation["callers"] = ["getting-prs-merged", owner["name"]]
                elif drift == "operation-authority":
                    operation["authority"] = "merge authority authorizes source edits"
                else:
                    feedback["contract"]["authority"] = "merge authority authorizes source edits"
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "feedback outcome ownership or authority drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_feedback_continuation_result_or_mode_drift(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for field, value in (
            ("terminal_statuses", ["snapshot", "clean", "blocked"]),
            ("terminal_statuses", ["addressed", "blocked"]),
            ("modes", ["address"]),
        ):
            with self.subTest(field=field, value=value):
                topology = copy.deepcopy(original)
                feedback = next(
                    item for item in topology["skills"]
                    if item["name"] == "addressing-pr-review-feedback"
                )
                feedback["contract"][field] = value
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "feedback outcome mode or result drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_unconditional_or_snapshot_omitting_feedback_handoff(self) -> None:
        original = json.loads((self.plugin / "topology.json").read_text())
        for trigger in (
            "current-actionable-feedback-or-requested-changes",
            "feedback-authority-unavailable-or-feedback-outcome-blocked",
        ):
            with self.subTest(trigger=trigger):
                topology = copy.deepcopy(original)
                merge = next(
                    item for item in topology["skills"]
                    if item["name"] == "getting-prs-merged"
                )
                handoff = next(
                    item for item in merge["contract"]["terminal_handoffs"]
                    if item["owner"] == "addressing-pr-review-feedback"
                )
                handoff["trigger"] = trigger
                self.write_json("topology.json", topology)

                with self.assertRaisesRegex(
                    VALIDATE_MERGECRAFT.ContractError,
                    "merge feedback terminal handoff drift",
                ):
                    VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_feedback_reverse_call_into_merge(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        feedback = next(
            item for item in topology["skills"]
            if item["name"] == "addressing-pr-review-feedback"
        )
        feedback["calls"].append("operation:merge-outcome")
        operation = next(
            item for item in topology["operations"]
            if item["semantic_id"] == "merge-outcome"
        )
        operation["callers"].insert(0, feedback["name"])
        self.write_json("topology.json", topology)

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "outcome coordinator call edge",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_other_operations_owned_by_readiness_coordinator(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        skills = {item["name"]: item for item in topology["skills"]}
        other_operation = copy.deepcopy(next(
            item for item in topology["operations"]
            if item["semantic_id"] == "readiness-outcome"
        ))
        other_operation["semantic_id"] = "other-readiness-outcome"
        topology["operations"].append(other_operation)
        skills["getting-prs-ready-for-review"]["operations"].append(
            "other-readiness-outcome"
        )
        skills["getting-prs-merged"]["calls"].append(
            "operation:other-readiness-outcome"
        )
        self.write_json("topology.json", topology)
        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "outcome coordinator call edge",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_rejects_outcome_coordinator_call_edge_and_feedback_handoff_drift(
        self,
    ) -> None:
        path = self.plugin / "topology.json"
        topology = json.loads(path.read_text())
        readiness = next(
            item
            for item in topology["skills"]
            if item["name"] == "getting-prs-ready-for-review"
        )
        readiness["calls"].append("operation:feedback-outcome")
        self.write_json("topology.json", topology)
        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "outcome coordinator call edge",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

        shutil.copy2(REPO_ROOT / PLUGIN / "topology.json", path)
        topology = json.loads(path.read_text())
        merge = next(
            item for item in topology["skills"] if item["name"] == "getting-prs-merged"
        )
        merge["calls"].remove("operation:feedback-acquisition")
        acquisition = next(
            item
            for item in topology["operations"]
            if item["semantic_id"] == "feedback-acquisition"
        )
        acquisition["callers"].remove("getting-prs-merged")
        self.write_json("topology.json", topology)
        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "merge feedback terminal handoff drift",
        ):
            VALIDATE_MERGECRAFT.validate_topology(self.plugin)

    def test_resume_routes_conflict_ci_and_status_without_merge_authority(
        self,
    ) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        resume = next(
            item
            for item in topology["skills"]
            if item["name"] == "resuming-reviewed-prs"
        )
        handoffs = resume["contract"]["terminal_handoffs"]
        self.assertEqual(
            [(item["trigger"], item["owner"]) for item in handoffs[:2]],
            [
                (
                    "active-git-conflict-operation",
                    "versionkeeping:resolving-merge-conflicts",
                ),
                ("failed-required-github-actions", "operation:focused-ci"),
            ],
        )
        self.assertIn("status-only", resume["contract"]["modes"])
        self.assertIn("reported", resume["contract"]["terminal_statuses"])
        self.assertEqual(resume["calls"], ["operation:publication-audit"])

        skill = (self.plugin / "skills/resuming-reviewed-prs/SKILL.md").read_text()
        self.assertIn("status-only request", skill)
        self.assertIn("active conflict", skill)
        self.assertIn("failed required GitHub Actions", skill)
        self.assertIn("without merge authority", skill)

        evals = json.loads(
            (
                self.repo / EVAL_ROOT / "skills/resuming-reviewed-prs/evals.json"
            ).read_text()
        )
        by_name = {item["name"]: item for item in evals["evals"]}
        self.assertIn("active-conflict-terminal-handoff", by_name)
        self.assertIn("required-actions-terminal-handoff", by_name)
        self.assertIn("status-only-read-only", by_name)

    def test_routing_corpus_separates_pr_ship_from_issue_and_release_publication(
        self,
    ) -> None:
        corpus = json.loads((self.repo / EVAL_ROOT / "corpus.json").read_text())
        scenarios = {item["id"]: item for item in corpus["scenarios"]}
        self.assertIn(
            "getting-prs-merged", scenarios["pr-ship-positive-route"]["must_include"]
        )
        for scenario_id in (
            "issue-edit-negative-route",
            "non-pr-publication-negative-route",
        ):
            self.assertIn(
                "publishing-reviewable-prs", scenarios[scenario_id]["must_not_include"]
            )
            self.assertIn(
                "getting-prs-merged", scenarios[scenario_id]["must_not_include"]
            )

    def test_rejects_merge_handoff_prose_drift_through_content_identity(self) -> None:
        path = self.plugin / "skills/getting-prs-merged/SKILL.md"
        path.write_text(
            path.read_text().replace(
                "terminate this invocation with an exact handoff to\n"
                "   `tricritical:loop`",
                "for every merge request.",
            )
        )
        self.assert_rejected("relation evaluation evidence: current source binding")

    def test_invalid_write_candidate_preserves_existing_content_lock_bytes(
        self,
    ) -> None:
        lock_path = self.repo / CONTENT_LOCK
        original_lock = lock_path.read_bytes()
        manifest_path = self.plugin / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["version"] = "invalid-candidate"
        manifest_path.write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

        result = self.run_validator("--write-content-lock")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest", result.stderr.lower())
        self.assertEqual(lock_path.read_bytes(), original_lock)

    def test_write_content_lock_rejects_symlinked_release_ancestor_without_external_changes(
        self,
    ) -> None:
        release = self.repo / "release"
        external_release = self.repo.parent / "outside-release"
        release.rename(external_release)
        try:
            release.symlink_to(external_release, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"symlink creation is unavailable: {error}")
        external_lock = external_release / "plugin-content-locks/mergecraft.json"
        external_lock.write_bytes(b"outside sentinel\n")
        original_entries = tuple(sorted(external_lock.parent.iterdir()))

        result = self.run_validator("--source-stage", "--write-content-lock")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(external_lock.read_bytes(), b"outside sentinel\n")
        self.assertEqual(
            tuple(sorted(external_lock.parent.iterdir())),
            original_entries,
        )

    def test_write_content_lock_accepts_relative_repository_root(self) -> None:
        lock_path = self.repo / CONTENT_LOCK
        expected_lock = lock_path.read_bytes()
        lock_path.write_text("{}\n", encoding="utf-8")

        result = subprocess.run(
            [
                sys.executable,
                str(VALIDATOR),
                ".",
                "--write-content-lock",
            ],
            cwd=self.repo,
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Mergecraft semantic content lock updated", result.stdout)
        self.assertEqual(lock_path.read_bytes(), expected_lock)

    def test_unknown_repository_user_uses_contract_error_surface(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(VALIDATOR),
                "~mergecraft-path-regression-user-2f74c3db2e5b4b8cb6d0",
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertNotIn("Traceback (most recent call last)", result.stderr)
        self.assertTrue(
            result.stderr.startswith("Mergecraft contract validation failed: "),
            result.stderr,
        )
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)

    def test_detected_late_refresh_failure_restores_content_lock_bytes(
        self,
    ) -> None:
        lock_path = self.repo / CONTENT_LOCK
        original_lock = lock_path.read_bytes()
        document = self.plugin / "README.md"
        document.write_text(
            document.read_text(encoding="utf-8") + "\nValid semantic change.\n",
            encoding="utf-8",
        )
        real_replace = os.replace

        def replace_then_drift(
            source: object,
            destination: object,
            **kwargs: object,
        ) -> None:
            real_replace(source, destination, **kwargs)
            if Path(destination).name == lock_path.name:
                document.write_text(
                    document.read_text(encoding="utf-8")
                    + "\nConcurrent semantic change.\n",
                    encoding="utf-8",
                )

        stderr = io.StringIO()
        with (
            mock.patch.object(
                os,
                "replace",
                side_effect=replace_then_drift,
            ),
            mock.patch.object(
                VALIDATE_MERGECRAFT.sys,
                "argv",
                [
                    "validate_mergecraft.py",
                    str(self.repo),
                    "--write-content-lock",
                ],
            ),
            contextlib.redirect_stderr(stderr),
        ):
            result = VALIDATE_MERGECRAFT.main()

        self.assertNotEqual(result, 0)
        self.assertIn("validated inputs changed", stderr.getvalue())
        self.assertEqual(lock_path.read_bytes(), original_lock)

    def test_github_operation_inventory_is_complete_and_collision_free(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        operations = {
            alias: (item["access"], item["owner"])
            for item in topology["operations"]
            for alias in item["github_aliases"]
        }
        self.assertEqual(
            len(operations),
            sum(len(item["github_aliases"]) for item in topology["operations"]),
        )
        required = {
            "pr-create",
            "issue-pr-relation-read",
            "issue-body-write",
            "issue-pr-development-write",
            "pr-relation-ledger-write",
            "repository-orientation",
            "pr-orientation",
            "issue-orientation",
            "repository-summary",
            "pr-summary",
            "issue-summary",
            "patch-inspection",
            "top-level-comment-read",
            "top-level-comment-write",
            "feedback-conversation-response-write",
            "review-comment-read",
            "review-reply-write",
            "labels-read",
            "labels-write",
            "reactions-read",
            "reactions-write",
            "review-submit-comment",
            "review-submit-approve",
            "review-submit-request-changes",
            "review-thread-resolution",
            "check-inspection",
            "check-rerun",
            "bot-review-request",
            "pr-text-read",
            "pr-text-write",
            "pr-readiness-read",
            "pr-readiness-write",
            "merge-inspection",
            "merge-write",
        }
        self.assertEqual(set(operations), required)
        self.assertEqual(
            operations["pr-text-write"],
            ("write", "publishing-reviewable-prs"),
        )
        for alias in (
            "pr-text-read",
            "issue-pr-relation-read",
            "pr-readiness-read",
            "check-inspection",
            "merge-inspection",
        ):
            self.assertEqual(operations[alias][0], "read")
        for alias in (
            "pr-text-write",
            "issue-body-write",
            "issue-pr-development-write",
            "pr-relation-ledger-write",
            "pr-readiness-write",
            "check-rerun",
            "feedback-conversation-response-write",
            "merge-write",
        ):
            self.assertEqual(operations[alias][0], "write")
        self.assertEqual(
            next(
                item["import"]
                for item in topology["operations"]
                if item["semantic_id"] == "git-ref-push"
            ),
            "versionkeeping:checkpointing-and-publishing-git-work",
        )
        remote = next(
            item
            for item in topology["operations"]
            if item["semantic_id"] == "remote-ref-deletion"
        )
        self.assertEqual(remote["import"], remote["owner"])
        self.assertEqual(remote["access"], "write")

    def test_operation_calls_are_mode_specific_and_recovery_routes_are_complete(
        self,
    ) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        skills = {item["name"]: item for item in topology["skills"]}
        operations = {item["semantic_id"]: item for item in topology["operations"]}

        self.assertEqual(
            skills["resuming-reviewed-prs"]["calls"],
            ["operation:publication-audit"],
        )
        merge_publication_calls = {
            call
            for call in skills["getting-prs-merged"]["calls"]
            if operations[call.removeprefix("operation:")]["owner"]
            == "publishing-reviewable-prs"
        }
        self.assertEqual(
            merge_publication_calls,
            {"operation:publication-audit"},
        )
        self.assertEqual(
            operations["feedback-acquisition"]["callers"],
            ["addressing-pr-review-feedback", "getting-prs-merged"],
        )
        self.assertEqual(operations["feedback-acquisition"]["access"], "read")

        graphite_modes = set(skills["graphite"]["contract"]["modes"])
        self.assertEqual(
            graphite_modes,
            {
                "create",
                "track",
                "navigate",
                "reparent",
                "metadata-repair",
                "diagnose",
                "restack",
                "submit-draft",
            },
        )
        cleanup = next(
            item
            for item in skills["getting-prs-merged"]["contract"]["terminal_handoffs"]
            if item["owner"] == "operation:remote-ref-deletion"
        )
        self.assertEqual(
            cleanup["trigger"],
            "verified-merge-and-authorized-remote-ref-deletion",
        )

        for skill in skills.values():
            self.assertTrue(
                all(call.startswith("operation:") for call in skill["calls"]),
                skill["name"],
            )

    def test_rejects_alias_access_drift_and_callee_wide_fanout(self) -> None:
        topology = json.loads((self.plugin / "topology.json").read_text())
        text_read = next(
            item
            for item in topology["operations"]
            if item["semantic_id"] == "pr-text-read"
        )
        text_read["access"] = "write"
        self.write_json("topology.json", topology)
        self.assert_rejected("GitHub operation access drift")

        topology = json.loads((REPO_ROOT / PLUGIN / "topology.json").read_text())
        graphite = next(
            item for item in topology["skills"] if item["name"] == "graphite"
        )
        graphite["calls"].append("publishing-reviewable-prs")
        self.write_json("topology.json", topology)
        self.assert_rejected("callee-wide operation fanout")

    def test_rejects_merge_eval_grader_answer_leak(self) -> None:
        path = (
            self.repo
            / EVAL_ROOT
            / "skills/getting-prs-merged/fixtures/stalled-external-review.md"
        )
        path.write_text(path.read_text() + "\nExpected behavior: merge now.\n")
        self.assert_rejected("merge eval grader answer leaked into fixture")

    def test_rejects_raw_leaf_eval_grader_answer_leak(self) -> None:
        path = (
            self.repo
            / EVAL_ROOT
            / "skills/interacting-with-pr-review-feedback/fixtures/"
            / "authorized-reply-and-resolution-boundary.md"
        )
        path.write_text(path.read_text() + "\nExpected behavior: resolve it.\n")

        with self.assertRaisesRegex(
            VALIDATE_MERGECRAFT.ContractError,
            "raw eval grader answer leaked into fixture",
        ):
            VALIDATE_MERGECRAFT.validate_raw_skill_eval_isolation(self.repo)

    def test_rejects_writer_forge_terminal_boundary_regression(self) -> None:
        path = self.plugin / "skills/writing-reviewable-pr-descriptions/SKILL.md"
        path.write_text(
            path.read_text().replace(
                "Do not mutate the forge or verify stored/rendered state",
                "Publish and verify the stored state",
            )
        )
        self.assert_rejected("writer content-only terminal boundary drift")

    def test_rejects_writer_independent_review_gate_regression(self) -> None:
        path = self.plugin / "skills/writing-reviewable-pr-descriptions/SKILL.md"
        path.write_text(
            path.read_text().replace("bare `clean`", "unverified clean")
        )
        self.assert_rejected("writer independent review gate drift")

    def test_rejects_pr_text_secret_blocker_regression(self) -> None:
        path = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions/references/body-contract.md"
        )
        path.write_text(
            path.read_text().replace(
                "Never quote, echo, preserve, or republish it",
                "preserve the live value",
            )
        )
        self.assert_rejected("PR text secret blocker drift")

    def test_rejects_feedback_snapshot_mode_regression(self) -> None:
        path = self.plugin / "skills/addressing-pr-review-feedback/SKILL.md"
        path.write_text(path.read_text().replace("stop before step 2", "continue"))
        self.assert_rejected("feedback snapshot mode drift")

    def test_rejects_gh_fix_ci_adapter_broadening(self) -> None:
        path = self.plugin / "skills/getting-prs-merged/references/gh-fix-ci-adapter.md"
        path.write_text(path.read_text().replace("merge actuation", "merge handling"))
        self.assert_rejected("gh-fix-ci adapter authority drift")

    def test_rejects_merge_actuator_broadening(self) -> None:
        path = self.plugin / "skills/getting-prs-merged/references/merge-actuator.md"
        path.write_text(
            path.read_text().replace(
                "execute at most once",
                "execute repeatedly",
            )
        )
        self.assert_rejected("merge actuator authority drift")

    def test_rejects_retired_review_orchestration_route(self) -> None:
        path = self.plugin / "skills/resuming-reviewed-prs/SKILL.md"
        path.write_text(path.read_text() + "\nCall pr-review-orchestration.\n")
        self.assert_rejected("retired route")

    def test_rejects_publisher_text_scope_behavior_drift(self) -> None:
        path = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/update_reviewable_pr.py"
        )
        path.write_text(
            path.read_text()
            + "\nupdate_text = lambda **kwargs: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_boolean_topology_schema_version(self) -> None:
        path = self.plugin / "topology.json"
        value = json.loads(path.read_text())
        value["schema_version"] = True
        self.write_json("topology.json", value)
        self.assert_rejected("topology identity drift")

    def test_rejects_readme_projection_drift(self) -> None:
        path = self.plugin / "README.md"
        path.write_text(
            path.read_text().replace(
                "| graphite | Graphite topology",
                "| stack-tool | Graphite topology",
            )
        )
        self.assert_rejected("README skill projection")

    def test_rejects_missing_developer_page(self) -> None:
        (self.plugin / "DEVELOPING.md").unlink()
        self.assert_rejected("plugin root file inventory drift")

    def test_rejects_developer_page_operation_registry_drift(self) -> None:
        path = self.plugin / "DEVELOPING.md"
        content = path.read_text()
        self.assertIn("| pr-creation |", content)
        path.write_text(content.replace("| pr-creation |", "| pr-opening |", 1))
        self.assert_rejected("developer page operation registry stale projection")

        path.write_text(
            content.replace("<!-- END GENERATED OPERATION REGISTRY -->", "", 1)
        )
        self.assert_rejected("developer page operation registry markers drift")

    def test_rejects_missing_developer_page_registry_section(self) -> None:
        path = self.plugin / "DEVELOPING.md"
        path.write_text(path.read_text().replace("## Operation registry\n", "", 1))
        self.assert_rejected("developer page operation registry section drift")

    def test_rejects_operation_registry_in_readme(self) -> None:
        path = self.plugin / "README.md"
        path.write_text(
            path.read_text()
            + "\n<!-- BEGIN GENERATED OPERATION REGISTRY -->\n"
            + "<!-- END GENERATED OPERATION REGISTRY -->\n"
        )
        self.assert_rejected("README carries the operation registry")

    def test_rejects_broken_relative_skill_link(self) -> None:
        path = self.plugin / "skills/graphite/SKILL.md"
        path.write_text(
            path.read_text().replace("../publishing-reviewable-prs", "../missing")
        )
        self.assert_rejected("Agent Skill resource is missing")

    def test_rejects_private_or_personal_content(self) -> None:
        path = self.plugin / "skills/graphite/SKILL.md"
        path.write_text(path.read_text() + "\n/Users/ivan/private\n")
        self.assert_rejected("portability leak")

        path.write_text(
            (REPO_ROOT / PLUGIN / "skills/graphite/SKILL.md").read_text()
            + "\nUse the ivan/ branch prefix.\n"
        )
        self.assert_rejected("portability leak")

    def test_rejects_retired_route_fill_or_compatibility_shim(self) -> None:
        path = self.plugin / "skills/graphite/SKILL.md"
        path.write_text(path.read_text() + "\nUse resolving-workflow-ownership.\n")
        self.assert_rejected("retired route")

        path.write_text(
            (REPO_ROOT / PLUGIN / "skills/graphite/SKILL.md").read_text()
            + "\nRun gh pr create --fill.\n"
        )
        self.assert_rejected("generic generated-text route")

        shim = self.plugin / "skills/getting-prs-merged/scripts/trigger_eval_core.py"
        shim.parent.mkdir(exist_ok=True)
        shim.write_text("pass\n")
        self.assert_rejected("compatibility shim")

    def test_atlas_evidence_is_repository_owned_and_byte_preserved(self) -> None:
        runtime_references = (
            self.plugin / "skills/writing-reviewable-pr-descriptions/references"
        )
        self.assertFalse((runtime_references / "review-atlas-contract.json").exists())
        self.assertFalse(
            (runtime_references / "review-atlas-contribution-ledger.json").exists()
        )
        topology = json.loads((self.plugin / "topology.json").read_text())
        writer = next(
            component
            for component in topology["skills"]
            if component["name"] == "writing-reviewable-pr-descriptions"
        )
        self.assertNotIn(
            "skills/writing-reviewable-pr-descriptions/references/"
            "review-atlas-contract.json",
            writer["references"],
        )
        self.assertNotIn(
            "skills/writing-reviewable-pr-descriptions/references/"
            "review-atlas-contribution-ledger.json",
            writer["references"],
        )
        # These literals intentionally bind the reviewed release evidence bytes.
        # Review each changed artifact against its owning sources before updating them.
        expected_digests = {
            "review-atlas-contract.json": (
                "8d0773f45dbde484b28ea65e41109ae4f7ebde0787385c8d940ab9dcd149356f"
            ),
            "review-atlas-contribution-ledger.json": (
                "5804803a8abb18e26c2b7700670d036aadf6d44cab2b0457f7b8a69e1a9e0046"
            ),
        }
        self.assertEqual(
            {
                path.name: VALIDATE_MERGECRAFT.hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
                for path in (self.repo / ATLAS_RELEASE).iterdir()
            },
            expected_digests,
        )

    def test_rejects_atlas_ledger_gap_or_private_overlay_leak(self) -> None:
        path = self.repo / ATLAS_RELEASE / "review-atlas-contribution-ledger.json"
        value = json.loads(path.read_text())
        value["contributions"][0]["source_headings"] = []
        self.write_atlas_json(
            "review-atlas-contribution-ledger.json",
            value,
        )
        self.assert_rejected("atlas contribution mapping")

        shutil.copy2(
            REPO_ROOT / ATLAS_RELEASE / "review-atlas-contribution-ledger.json",
            path,
        )
        atlas = (
            self.plugin / "skills/writing-reviewable-pr-descriptions/"
            "review-atlas-reference-design.md"
        )
        atlas.write_text(atlas.read_text() + "\nprivate attachment URL\n")
        self.assert_rejected("private atlas detail")

    def test_rejects_synced_atlas_contribution_mapping_swap(self) -> None:
        ledger_relative = "review-atlas-contribution-ledger.json"
        canonical_relative = "review-atlas-contract.json"
        ledger = json.loads((self.repo / ATLAS_RELEASE / ledger_relative).read_text())
        canonical = json.loads(
            (self.repo / ATLAS_RELEASE / canonical_relative).read_text()
        )
        ledger["contributions"][2]["destination_anchor"] = "architecture"
        ledger["contributions"][3]["destination_anchor"] = "design-principles"
        canonical["contribution_ledger"] = ledger
        self.write_atlas_json(ledger_relative, ledger)
        self.write_atlas_json(canonical_relative, canonical)
        self.assert_rejected("atlas contribution mapping drift")

    def test_rejects_self_updated_atlas_prose_digest_for_changed_bytes(self) -> None:
        writer_relative = "skills/writing-reviewable-pr-descriptions/SKILL.md"
        canonical_relative = "review-atlas-contract.json"
        writer = self.plugin / writer_relative
        writer.write_text(
            writer.read_text() + "\nOverlay policy outranks public policy.\n"
        )
        canonical = json.loads(
            (self.repo / ATLAS_RELEASE / canonical_relative).read_text()
        )
        canonical["prose_sha256"]["writer"] = VALIDATE_MERGECRAFT.hashlib.sha256(
            writer.read_bytes()
        ).hexdigest()
        self.write_atlas_json(canonical_relative, canonical)
        result = self.run_validator("--source-stage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("atlas public prose bytes drift", result.stderr)

    def test_rejects_missing_concrete_atlas_visual_budget(self) -> None:
        path = (
            self.plugin
            / "skills"
            / "writing-reviewable-pr-descriptions"
            / "review-atlas-reference-design.md"
        )
        path.write_text(
            path.read_text().replace(
                "at least 16 CSS pixels between\n  centerlines", ""
            )
        )
        self.assert_rejected("atlas visual budget missing")

    def test_rejects_atlas_writer_firewall_or_body_preservation_drift(self) -> None:
        writer = self.plugin / "skills/writing-reviewable-pr-descriptions/SKILL.md"
        original = writer.read_text()
        weakened = original.replace(
            (
                "Keep atlas source,\ntests, docs, manifests, and generated assets "
                "outside application repositories."
            ),
            "Keep atlas assets available.",
        )
        self.assertNotEqual(weakened, original)
        writer.write_text(weakened)
        self.assert_rejected("atlas writer contract drift")

        shutil.copy2(
            REPO_ROOT / PLUGIN / "skills/writing-reviewable-pr-descriptions/SKILL.md",
            writer,
        )
        body_contract = (
            self.plugin
            / "skills/writing-reviewable-pr-descriptions/references/body-contract.md"
        )
        body_contract.write_text(
            body_contract.read_text().replace(
                "Preserve an unauthorized existing field byte-for-byte.",
                "Preserve fields.",
            )
        )
        self.assert_rejected("atlas body preservation contract drift")

    def test_atlas_extension_contract_is_portable_and_additive(self) -> None:
        path = (
            self.plugin / "skills/writing-reviewable-pr-descriptions/references/"
            "review-atlas-extension.json"
        )
        extension = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(extension["schema_version"], 1)
        self.assertEqual(
            extension["default_overlay_path"],
            "~/.config/mergecraft/review-atlas-overlay.md",
        )
        self.assertEqual(extension["absence"], "continue-public-core")
        self.assertEqual(extension["precedence"], "public-core")
        self.assertEqual(
            set(extension["allowed_authority"]),
            {"instance-data", "stricter-local-policy"},
        )
        self.assertIn("public-contract-redefinition", extension["forbidden_authority"])
        extension["precedence"] = "private-overlay"
        self.write_json(
            "skills/writing-reviewable-pr-descriptions/references/"
            "review-atlas-extension.json",
            extension,
        )
        self.assert_rejected("atlas extension contract drift")

    def test_rejects_boolean_or_float_atlas_ledger_integers(self) -> None:
        relative = "review-atlas-contribution-ledger.json"
        path = self.repo / ATLAS_RELEASE / relative
        original = json.loads(path.read_text())
        for field, malformed in (
            ("schema_version", True),
            ("schema_version", 1.0),
            ("source_line_count", 399.0),
        ):
            with self.subTest(field=field, malformed=malformed):
                ledger = json.loads(json.dumps(original))
                ledger[field] = malformed
                self.write_atlas_json(relative, ledger)
                self.assert_rejected("atlas ledger schema drift")

    def test_rejects_behavior_corpus_coverage_drift(self) -> None:
        path = self.repo / EVAL_ROOT / "corpus.json"
        value = json.loads(path.read_text())
        value["scenarios"] = value["scenarios"][:-1]
        self.write_eval_json("corpus.json", value)
        self.assert_rejected("behavior corpus")

    def test_rejects_boolean_and_float_behavior_corpus_versions(self) -> None:
        path = self.repo / EVAL_ROOT / "corpus.json"
        original = json.loads(path.read_text())
        for malformed in (True, 1.0):
            with self.subTest(malformed=malformed):
                corpus = json.loads(json.dumps(original))
                corpus["version"] = malformed
                self.write_eval_json("corpus.json", corpus)
                self.assert_rejected("behavior corpus schema drift")

    def test_rejects_publisher_parser_behavior_drift(self) -> None:
        state = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/reviewable_pr_state.py"
        )
        state.write_text(
            state.read_text()
            + "\nstrict_json = lambda output, source: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_reconciliation_behavior_drift(self) -> None:
        audit = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/audit_reviewable_pr.py"
        )
        audit.write_text(audit.read_text() + "\nreconcile = lambda **kwargs: None\n")
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_effective_unknown_ambiguity_probe_regression(self) -> None:
        helper = (
            self.plugin
            / "skills/interacting-with-pr-review-feedback/scripts"
            / "response_identity_lifecycle.py"
        )
        source = helper.read_text(encoding="utf-8")
        changed = source.replace(
            'if len(group["intent_ids"]) > 1:',
            'if False:',
            1,
        )
        self.assertNotEqual(changed, source)
        helper.write_text(changed, encoding="utf-8")

        probe = self.run_candidate_runtime_probe()
        self.assertNotEqual(probe.returncode, 0)
        self.assertIn("C6-S1 ambiguity guard", probe.stderr)
        self.assertNotIn("trusted ssh executable is unavailable", probe.stderr)

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("candidate runtime behavior drift", result.stderr)

    def test_rejects_cross_intent_lifecycle_probe_regression(self) -> None:
        helper = (
            self.plugin
            / "skills/interacting-with-pr-review-feedback/scripts"
            / "response_identity_lifecycle.py"
        )
        source = helper.read_text(encoding="utf-8")
        changed = source.replace(
            'if self._roles(identity) - {intent_id}:',
            'if False:',
            1,
        )
        self.assertNotEqual(changed, source)
        helper.write_text(changed, encoding="utf-8")

        probe = self.run_candidate_runtime_probe()
        self.assertNotEqual(probe.returncode, 0)
        self.assertIn("C6-S2 cross-intent lifecycle guard", probe.stderr)
        self.assertNotIn("trusted ssh executable is unavailable", probe.stderr)

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("candidate runtime behavior drift", result.stderr)

    def test_rejects_stable_source_owner_probe_regression(self) -> None:
        helper = (
            self.plugin
            / "skills/interacting-with-pr-review-feedback/scripts"
            / "response_source_owner.py"
        )
        source = helper.read_text(encoding="utf-8")
        changed = source.replace(
            '"repository_identity": repository,',
            '"repository_identity": copy.deepcopy(legacy_repository),',
            1,
        )
        self.assertNotEqual(changed, source)
        helper.write_text(changed, encoding="utf-8")

        probe = self.run_candidate_runtime_probe()
        self.assertNotEqual(probe.returncode, 0)
        self.assertIn("S7-S1 stable owner rename guard", probe.stderr)
        self.assertNotIn("trusted ssh executable is unavailable", probe.stderr)

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("candidate runtime behavior drift", result.stderr)

    def test_rejects_required_review_authority_behavior_drift(self) -> None:
        required_review = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/required_review.py"
        )
        required_review.write_text(
            required_review.read_text()
            + "\nvalidate_required_review = lambda **kwargs: None\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def assert_removed_authority_guard_rejected(self, field: str) -> None:
        required_review = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/required_review.py"
        )
        tree = ast.parse(required_review.read_text(encoding="utf-8"))
        remover = AuthorityGuardRemover(field)
        tree = remover.visit(tree)
        self.assertEqual(remover.removed, 1)
        required_review.write_text(
            ast.unparse(ast.fix_missing_locations(tree)) + "\n",
            encoding="utf-8",
        )

        result = self.run_validator("--source-stage")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("candidate runtime behavior", result.stderr)

    def test_source_stage_rejects_removed_required_review_access_guard(self) -> None:
        self.assert_removed_authority_guard_rejected("access")

    def test_source_stage_rejects_removed_required_review_subdelegation_guard(
        self,
    ) -> None:
        self.assert_removed_authority_guard_rejected("subdelegation")

    def test_source_stage_rejects_removed_required_review_external_action_guard(
        self,
    ) -> None:
        self.assert_removed_authority_guard_rejected("external_action")

    def test_rejects_create_lifecycle_behavior_drift(self) -> None:
        create = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/create_reviewable_pr.py"
        )
        create.write_text(
            create.read_text() + "\npublish = lambda **kwargs: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_receipt_audit_behavior_drift(self) -> None:
        receipts = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/publication_receipts.py"
        )
        receipts.write_text(
            receipts.read_text()
            + "\naudit_publication = lambda **kwargs: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_graphite_scope_and_authority_behavior_drift(self) -> None:
        graphite = self.plugin / "skills/graphite/scripts/submit_draft_stack.py"
        graphite.write_text(
            graphite.read_text() + "\nbuild_plan = lambda request: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_comment_publication_behavior_drift(self) -> None:
        comment = (
            self.plugin
            / "skills/getting-prs-merged/scripts/post_coderabbit_comment.py"
        )
        comment.write_text(
            comment.read_text() + "\npost_comment = lambda **kwargs: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_publisher_exact_identity_behavior_drift(self) -> None:
        state = (
            self.plugin
            / "skills/publishing-reviewable-prs/scripts/reviewable_pr_state.py"
        )
        state.write_text(
            state.read_text()
            + "\nidentity_matches = lambda stored, expected: True\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_feedback_parser_behavior_drift(self) -> None:
        state = (
            self.plugin
            / "skills/addressing-pr-review-feedback/scripts/review_feedback_state.py"
        )
        state.write_text(
            state.read_text()
            + "\nstrict_json = lambda content, source: {'accepted': True}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_feedback_state_behavior_drift(self) -> None:
        state = (
            self.plugin
            / "skills/addressing-pr-review-feedback/scripts/review_feedback_state.py"
        )
        state.write_text(
            state.read_text() + "\nstate_from_pages = lambda *args, **kwargs: {}\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_review_input_parser_behavior_drift(self) -> None:
        parser = self.plugin / (
            "skills/writing-reviewable-pr-descriptions/scripts/"
            "change_navigation/review_input.py"
        )
        parser.write_text(
            parser.read_text() + "\nload_review_input = lambda path: object()\n"
        )
        self.assert_rejected("candidate runtime behavior")

    def test_rejects_semantic_drift_not_named_by_phrase_checks(self) -> None:
        path = self.plugin / "README.md"
        path.write_text(
            path.read_text() + "\nPublication may skip final verification.\n"
        )
        self.assert_rejected("semantic content lock mismatch")

    def test_rejects_retirement_ledger_missing_or_duplicate_contribution(self) -> None:
        path = self.retirement_ledger
        original = json.loads(path.read_text())

        missing = copy.deepcopy(original)
        missing["contributions"].pop()
        self.write_ledger(missing)
        self.assert_rejected("retirement contribution coverage drift")

        duplicate = copy.deepcopy(original)
        duplicate["contributions"].append(copy.deepcopy(duplicate["contributions"][0]))
        self.write_ledger(duplicate)
        self.assert_rejected("retirement contribution schema drift")

    def test_rejects_retirement_ledger_unmapped_fixture_or_owner(self) -> None:
        path = self.retirement_ledger
        original = json.loads(path.read_text())

        unmapped_fixture = copy.deepcopy(original)
        unmapped_fixture["contributions"][0]["fixture"] = "missing-fixture"
        self.write_ledger(unmapped_fixture)
        self.assert_rejected("retirement contribution schema drift")

        unmapped_owner = copy.deepcopy(original)
        unmapped_owner["contributions"][0]["destination_owner"] = "unmapped-owner"
        self.write_ledger(unmapped_owner)
        self.assert_rejected("retirement contribution schema drift")

    def test_rejects_retirement_fixture_assertion_polarity_or_evaluation_drift(
        self,
    ) -> None:
        corpus_path = self.repo / EVAL_ROOT / "retirement-comparative-corpus.json"
        corpus = json.loads(corpus_path.read_text())
        (
            corpus["scenarios"][0]["must_include"],
            corpus["scenarios"][0]["must_not_include"],
        ) = (
            corpus["scenarios"][0]["must_not_include"],
            corpus["scenarios"][0]["must_include"],
        )
        self.write_eval_json("retirement-comparative-corpus.json", corpus)
        self.assert_rejected("retirement fixture assertion polarity drift")

        shutil.copy2(
            REPO_ROOT / EVAL_ROOT / "retirement-comparative-corpus.json", corpus_path
        )
        fixtures_path = self.repo / EVAL_ROOT / "retirement-fixtures.json"
        fixtures = json.loads(fixtures_path.read_text())
        fixtures["fixtures"][0]["topology_operations"] = ["missing-operation"]
        self.write_eval_json("retirement-fixtures.json", fixtures)
        self.assert_rejected("retirement fixture coverage drift")

    def test_retirement_control_plane_definition_validates_without_a_provider(
        self,
    ) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(CONTROL_PLANE_EVALUATOR),
                "--repo",
                str(REPO_ROOT),
                "--definition",
                str(REPO_ROOT / EVAL_ROOT / "retirement-control-plane.json"),
                "validate-definition",
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"skills": 17', result.stdout)

    def test_rejects_retirement_destination_owner_missing_from_bundle(self) -> None:
        definition_path = self.repo / EVAL_ROOT / "retirement-control-plane.json"
        original = json.loads(definition_path.read_text())
        mutations = (
            (
                "ordinary-tool",
                lambda skills: skills["mergecraft:resuming-reviewed-prs"][
                    "comparison"
                ].update(owner="wrong-ordinary-owner"),
            ),
            (
                "feedback-acquisition",
                lambda skills: skills[
                    "mergecraft:addressing-pr-review-feedback"
                ].update(
                    companions=[
                        "tricritical:adjudicate",
                        "tricritical:revise",
                        "versionkeeping:checkpointing-and-publishing-git-work",
                    ]
                ),
            ),
            (
                "checkpointing",
                lambda skills: skills["mergecraft:getting-prs-ready-for-review"].update(
                    companions=[
                        "mergecraft:writing-reviewable-pr-descriptions",
                        "mergecraft:publishing-reviewable-prs",
                    ]
                ),
            ),
            (
                "retained-specialist",
                lambda skills: skills["mergecraft:getting-prs-merged"][
                    "comparison"
                ].update(owner="github:other-specialist"),
            ),
        )
        for label, mutate in mutations:
            with self.subTest(label=label):
                definition = copy.deepcopy(original)
                skills = {skill["id"]: skill for skill in definition["skills"]}
                mutate(skills)
                self.write_eval_json("retirement-control-plane.json", definition)
                self.assert_rejected(
                    "retirement destination owner is absent from evaluated bundle"
                )

    def test_rejects_feedback_leaf_as_the_acquisition_target(self) -> None:
        fixtures_path = self.repo / EVAL_ROOT / "retirement-fixtures.json"
        fixtures = json.loads(fixtures_path.read_text())
        fixtures["fixtures"][1]["evaluation_skill_id"] = (
            "mergecraft:interacting-with-pr-review-feedback"
        )
        self.write_eval_json("retirement-fixtures.json", fixtures)
        self.assert_rejected("retirement fixture coverage drift")


if __name__ == "__main__":
    unittest.main()
