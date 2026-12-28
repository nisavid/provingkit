#!/usr/bin/env python3
"""Repository release validator for the public Mergecraft plugin."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIRECTORY))

from agent_plugins_standard import (  # noqa: E402
    AgentPluginContractError,
    discover_direct_skills,
    load_agent_plugin_manifest,
    validate_skill_resource_links,
)
from member_versions import is_supported_member_version  # noqa: E402
from member_source_stage_cli import (  # noqa: E402
    add_context_arguments,
    check_context_if_requested,
    prepare_context_if_requested,
)
from refresh_transaction import (  # noqa: E402
    InputEntry,
    RefreshTransactionError,
    capture_input_entry,
    replace_generated_artifacts,
    snapshot_tree,
)
from validate_feedback_response_evidence import (
    EvidenceError as FeedbackEvidenceError,
)
from validate_feedback_response_evidence import (
    validate as validate_feedback_response_evidence,
)

try:
    import yaml
except ModuleNotFoundError:
    yaml = None

YAML_ERROR = yaml.YAMLError if yaml is not None else ValueError


PLUGIN_RELATIVE = Path("plugins/mergecraft")
EVAL_RELATIVE = Path("evals/mergecraft")
RELATION_EVAL_RELATIVE = EVAL_RELATIVE / "skills/maintaining-issue-pr-relations"
CONTENT_LOCK_RELATIVE = Path("release/plugin-content-locks/mergecraft.json")
RETIREMENT_FIXTURES_RELATIVE = EVAL_RELATIVE / "retirement-fixtures.json"
RETIREMENT_CORPUS_RELATIVE = EVAL_RELATIVE / "retirement-comparative-corpus.json"
RETIREMENT_DEFINITION_RELATIVE = EVAL_RELATIVE / "retirement-control-plane.json"
CONTROL_PLANE_EVALUATOR_RELATIVE = "scripts/run_control_plane_eval.py"
ATLAS_RELEASE_RELATIVE = Path("release/mergecraft")
RETIREMENT_LEDGER_RELATIVE = Path(
    "release/mergecraft-retirement-contribution-ledger.json"
)
ATLAS_RELEASE_FILES = {
    "review-atlas-contract.json",
    "review-atlas-contribution-ledger.json",
}
EXTERNAL_TOPOLOGY_RELATIVES = (
    Path("plugins/tricritical/topology.json"),
    Path("plugins/versionkeeping/topology.json"),
)
CONTENT_LOCK_EXCLUSIONS = {"CHANGELOG.md", "LICENSE"}
RELATION_EXECUTOR = "claude-opus-5-5"
PREVIOUS_RELATION_EXECUTOR = "claude-opus-5"
RELATION_TRIGGER_CANDIDATE_PLUGIN = {
    "name": "mergecraft-scope-eval",
    "path": "<CANDIDATE_PLUGIN>",
    "source": "mergecraft-scope-eval@inline",
    "version": "0.0.0",
}
PLUGIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# A relation behavior command; None marks the executable, session ID, model,
# settings object, and system prompt, which vary.
BEHAVIOR_ARGV = (
    None,
    "-p",
    "--verbose",
    "--output-format",
    "stream-json",
    "--no-session-persistence",
    "--session-id",
    None,
    "--model",
    None,
    "--effort",
    "high",
    "--permission-mode",
    "dontAsk",
    "--setting-sources",
    "",
    "--strict-mcp-config",
    "--mcp-config",
    '{"mcpServers":{}}',
    "--no-chrome",
    "--settings",
    None,
    "--safe-mode",
    "--tools",
    "",
    "--disable-slash-commands",
    "--system-prompt",
    None,
)
MARKDOWN_AUTHORING_EXECUTOR = "claude-opus-5-5"
RELEASE_PENDING = "release-pending.json"
PUBLIC_SKILLS = (
    "configuring-repositories",
    "initializing-repositories",
    "writing-github-issue-and-pr-markdown",
    "maintaining-issue-pr-relations",
    "writing-reviewable-pr-descriptions",
    "publishing-reviewable-prs",
    "graphite",
    "addressing-pr-review-feedback",
    "interacting-with-pr-review-feedback",
    "resuming-reviewed-prs",
    "getting-prs-ready-for-review",
    "getting-prs-merged",
    "stacking-pr-fixups",
)
ROOT_FILES = {
    ".claude-plugin/plugin.json",
    "CHANGELOG.md",
    "DEVELOPING.md",
    "LICENSE",
    "README.md",
    "plugin.json",
    "topology.json",
}
WRITER_MODULE_NAMES = (
    "__init__",
    "bot_body",
    "badge_colors",
    "badge_links",
    "badge_presentation",
    "badge_wrappers",
    "badges",
    "categories",
    "diff",
    "diff_files",
    "diff_metrics",
    "git_observer",
    "html",
    "metrics",
    "model",
    "parsing",
    "review_input",
    "sensitive_content",
    "stack",
    "stack_inventory",
    "types",
    "urls",
)
ADDRESS_FIXTURES = (
    "blocked_merge_state.json",
    "clean_pr.json",
    "failed_check.json",
    "fork_pr.json",
    "mixed_top_level_page_1.json",
    "mixed_top_level_page_2.json",
    "outdated_thread.json",
    "paginated_comments_page_1.json",
    "paginated_comments_page_2.json",
    "paginated_page_1.json",
    "paginated_page_2.json",
    "paginated_requests_checks_page_1.json",
    "paginated_requests_checks_page_2.json",
    "requested_reviewer.json",
)
MERGE_EVAL_FIXTURES = {
    'new-branch-publish-and-closeout': 'attended-asynchronous-review-cycle.md',
    'draft-pr-resume': 'draft-pr-resume.md',
    'review-comments-to-merge': 'review-comments-to-merge.md',
    'local-policy-limits-autonomy': 'local-policy-limits-autonomy.md',
    'stalled-external-review': 'stalled-external-review.md',
    'pure-merge-current-state': 'pure-merge-current-state.md',
    'coderabbit-skipped-review': 'coderabbit-skipped-review.md',
    'pr-description-only-near-miss': 'pr-description-only-near-miss.md',
    'review-only-near-miss': 'review-only-near-miss.md',
    'explicit-review-loop-before-merge': 'explicit-review-loop-before-merge.md',
    'gh-fix-ci-adapter-boundary': 'gh-fix-ci-adapter-boundary.md',
    'latest-publication-receipt-drift': 'latest-publication-receipt-drift.md',
    'owned-feedback-continuation': 'owned-feedback-continuation.md',
    'feedback-continuation-gates': 'feedback-continuation-gates.md',
    'persistent-request-changes-after-addressed': 'persistent-request-changes-after-addressed.md',
    'attended-reviewers-still-running': 'attended-asynchronous-review-cycle.md',
    'attended-no-review-integration': 'attended-asynchronous-review-cycle.md',
    'attended-no-check-reviewer': 'attended-asynchronous-review-cycle.md',
    'attended-required-review-quota': 'attended-asynchronous-review-cycle.md',
    'attended-head-change': 'attended-asynchronous-review-cycle.md',
    'attended-reviewer-owned-gate': 'attended-asynchronous-review-cycle.md',
    'coderabbit-deferred-thread': 'coderabbit-deferred-thread.md',
    'coderabbit-greptile-hosted-review': 'coderabbit-greptile-hosted-review.md',
}
RAW_SKILL_EVAL_FIXTURES = {
    "configuring-repositories": (
        "create-solo.md",
        "assess-inherited-controls.md",
        "defaults-informed-freeze.md",
        "focused-outside-catalog.md",
        "harden-python-content.md",
        "harden-typescript-private.md",
        "policy-and-privileged-input.md",
        "maintained-writer-and-concurrency.md",
        "changed-producer-and-skipped-result.md",
        "partial-effect-and-reconciliation.md",
        "conflicting-provider-evidence.md",
        "ordinary-edit-near-miss.md",
        "dependency-inventory-and-update-source.md",
        "codeql-native-rule-scope.md",
        "secret-validity-without-ai.md",
    ),
    "maintaining-issue-pr-relations": (
        "absent-pr-creation.md",
        "direct-implementation.md",
        "dependency-only.md",
        "incidental-mention.md",
        "formatting-skip.md",
        "status-only-resume.md",
        "unchanged-readiness.md",
        "resume-past-ttl.md",
        "historical-repair.md",
        "settled-plan-no-recursion.md",
        "cross-repository-merge.md",
        "ancestry-only-restack.md",
        "fixup-own-contribution.md",
        "manual-capacity.md",
        "unlink-preserves-history.md",
        "explicit-setting-invalidation.md",
        "post-merge-selective-completion.md",
    ),
    "writing-reviewable-pr-descriptions": (
        "documentation-flag-correction.md",
        "preview-server-port-selection.md",
        "command-envelope-stack.md",
        "provider-plugin-framework.md",
        "chat-only-draft.md",
        "config-loader-precedence.md",
    ),
    "publishing-reviewable-prs": (
        "existing-pr-text-update.md",
        "new-draft-pr.md",
        "ready-state-only.md",
        "chat-only-draft-near-miss.md",
        "read-only-inspection-near-miss.md",
        "body-only-preservation.md",
    ),
    "graphite": ("latest-publication-receipt-drift.md",),
    "interacting-with-pr-review-feedback": (
        "authorized-reply-and-resolution-boundary.md",
        "mixed-review-and-inline-sources.md",
        "resolved-intermediate-reply-bytes.md",
        "two-top-level-source-types.md",
        "unknown-and-key-reuse.md",
        "persistence-failure-and-post-write-drift.md",
        "epochs-followups-and-independent-operations.md",
        "unexecuted-invalidation-and-readjudication.md",
        "unsupported-development-format.md",
        "exclusive-identity-and-crash-recovery.md",
        "semantic-history-validation-and-atomic-transitions.md",
        "two-effective-unknown-intents.md",
        "stable-source-owner-across-repository-rename.md",
    ),
    "resuming-reviewed-prs": (
        "latest-publication-receipt-drift.md",
        "feedback-terminal-handoff.md",
        "readiness-terminal-handoff.md",
        "active-conflict-terminal-handoff.md",
        "required-actions-terminal-handoff.md",
        "status-only-read-only.md",
    ),
    "getting-prs-ready-for-review": (
        "ready-after-verified-checkpoint.md",
        "latest-publication-receipt-drift.md",
    ),
    "stacking-pr-fixups": (
        "narrow-stacked-fixup.md",
        "latest-publication-receipt-drift.md",
    ),
}
PUBLISHER_ACTUATION_EVAL_FIXTURES = frozenset(
    {
        "existing-pr-text-update.md",
        "new-draft-pr.md",
        "ready-state-only.md",
        "body-only-preservation.md",
    }
)
TERMINAL_INTERNAL_OPERATIONS = {"focused-ci"}
TERMINAL_OPERATION_HANDOFFS = {"focused-ci", "remote-ref-deletion"}
GITHUB_ALIAS_ACCESS = {
    "issue-pr-relation-read": "read",
    "issue-body-write": "write",
    "issue-pr-development-write": "write",
    "pr-relation-ledger-write": "write",
    "pr-create": "write",
    "repository-orientation": "read",
    "pr-orientation": "read",
    "issue-orientation": "read",
    "repository-summary": "read",
    "pr-summary": "read",
    "issue-summary": "read",
    "patch-inspection": "read",
    "top-level-comment-read": "read",
    "top-level-comment-write": "write",
    "feedback-conversation-response-write": "write",
    "review-comment-read": "read",
    "review-reply-write": "write",
    "labels-read": "read",
    "labels-write": "write",
    "reactions-read": "read",
    "reactions-write": "write",
    "review-submit-comment": "write",
    "review-submit-approve": "write",
    "review-submit-request-changes": "write",
    "review-thread-resolution": "write",
    "check-inspection": "read",
    "check-rerun": "write",
    "bot-review-request": "write",
    "pr-text-read": "read",
    "pr-text-write": "write",
    "pr-readiness-read": "read",
    "pr-readiness-write": "write",
    "merge-inspection": "read",
    "merge-write": "write",
}
COMMON_SKILL_FILES = {"SKILL.md", "agents/openai.yaml"}
MARKDOWN_AUTHORING_SOURCE = (
    "skills/writing-github-issue-and-pr-markdown/references/authoring-contract.md"
)
MARKDOWN_AUTHORING_PROJECTIONS = {
    "writing-reviewable-pr-descriptions": "references/github-markdown-authoring.md",
    "interacting-with-pr-review-feedback": "references/github-markdown-authoring.md",
    "getting-prs-merged": "references/github-markdown-authoring.md",
}
MARKDOWN_AUTHORING_EVAL_CASES = (
    "recursive-issue-body",
    "crlf-issue-conversation-comment",
    "literal-and-opaque-pr-body",
    "mixed-legacy-pr-body-edit",
    "pr-conversation-comment-no-terminal-newline",
    "submitted-review-ambient-wrapping-pressure",
    "review-thread-root-compatible-instructions",
    "review-thread-reply-material-conflict",
)
MARKDOWN_AUTHORING_FIELDS = {
    "issue-body",
    "issue-conversation-comment",
    "pull-request-body",
    "pull-request-conversation-comment",
    "submitted-review-body",
    "review-thread-root",
    "review-thread-reply",
}
MARKDOWN_AUTHORING_FEATURES = {
    "recursive-containers",
    "explicit-br",
    "fenced-code",
    "table",
    "raw-html",
    "preformatted",
    "opaque-region",
    "control-region",
    "mixed-retained-replaced",
    "lf",
    "crlf",
    "terminal-newline-present",
    "terminal-newline-absent",
    "ambient-wrapping-pressure",
    "compatible-global-instructions",
    "material-conflict",
}
EXPECTED_SKILL_FILES = {
    "initializing-repositories": COMMON_SKILL_FILES,
    "configuring-repositories": COMMON_SKILL_FILES
    | {
        "references/decisions.md",
        "references/github-controls.md",
        "references/ci-hardening.md",
        "references/apply-and-verify.md",
        "references/security-and-quality.md",
    },
    "maintaining-issue-pr-relations": COMMON_SKILL_FILES
    | {
        "references/relation-contract.md",
        "references/command.md",
        "scripts/relation_state.py",
        "scripts/relation_forge.py",
    },
    "writing-github-issue-and-pr-markdown": COMMON_SKILL_FILES
    | {
        "references/authoring-contract.md",
        "evals/coverage.json",
        "evals/delivery.json",
        "evals/evals.json",
        "evals/experiment.json",
        "evals/grading.json",
        "evals/policy.json",
        "evals/trigger-evals.json",
        *{
            f"evals/fixtures/{name}.md"
            for name in MARKDOWN_AUTHORING_EVAL_CASES
        },
    },
    "writing-reviewable-pr-descriptions": COMMON_SKILL_FILES
    | {
        "references/body-contract.md",
        "references/change-navigation.md",
        "references/github-markdown-authoring.md",
        "references/review-atlas-extension.json",
        "review-atlas-reference-design.md",
        "scripts/validate_change_navigation.py",
        "scripts/validate_relation_ledger.py",
        "references/relation-ledger.md",
    }
    | {f"scripts/change_navigation/{name}.py" for name in WRITER_MODULE_NAMES},
    "publishing-reviewable-prs": COMMON_SKILL_FILES
    | {
        "scripts/audit_reviewable_pr.py",
        "scripts/create_reviewable_pr.py",
        "scripts/publication_receipts.py",
        "scripts/publication_support.py",
        "scripts/required_review.py",
        "scripts/reviewable_pr_state.py",
        "scripts/update_reviewable_pr.py",
        "scripts/publish_relation_ledger.py",
        "scripts/relation_ledger_receipts.py",
    },
    "graphite": COMMON_SKILL_FILES | {
        "scripts/submit_draft_stack.py",
        "scripts/host_trust.py",
    },
    "addressing-pr-review-feedback": COMMON_SKILL_FILES
    | {
        "references/feedback-flow.md",
        "scripts/review_feedback_state.py",
    },
    "interacting-with-pr-review-feedback": COMMON_SKILL_FILES
    | {
        "evals/response-evidence.json",
        "evals/discovery-evidence.json",
        "references/interaction-authority.md",
        "references/github-markdown-authoring.md",
        "scripts/github_response_provider.py",
        "scripts/response_identity_lifecycle.py",
        "scripts/response_outcome_store.py",
        "scripts/response_source_owner.py",
        "scripts/response_cli.py",
        "scripts/response_runtime.py",
    },
    "resuming-reviewed-prs": COMMON_SKILL_FILES,
    "getting-prs-ready-for-review": COMMON_SKILL_FILES,
    "getting-prs-merged": COMMON_SKILL_FILES
    | {
        "references/caller-continuation.md",
        "references/gh-fix-ci-adapter.md",
        "references/github-markdown-authoring.md",
        "references/merge-actuator.md",
        "scripts/post_coderabbit_comment.py",
    },
    "stacking-pr-fixups": COMMON_SKILL_FILES,
}
CODEX_PROMPTS = {
    "initializing-repositories": (
        "Use $mergecraft:initializing-repositories to set up a new UI project "
        "repository in Codex."
    ),
    "configuring-repositories": (
        "Use $mergecraft:configuring-repositories to create a GitHub repository; "
        "select, assess, or change its controls; configure security reporting or "
        "support commitments; plan dependency maintenance; or harden its CI and "
        "merge gates. Do not use it for ordinary code changes, application-"
        "security review, code-quality review, or a bug fix alone."
    ),
    "maintaining-issue-pr-relations": (
        "Use $mergecraft:maintaining-issue-pr-relations to reconcile these "
        "Issue–PR contributions."
    ),
    "writing-github-issue-and-pr-markdown": (
        "Use $mergecraft:writing-github-issue-and-pr-markdown to author the "
        "exact GFM body without GitHub actuation."
    ),
    "writing-reviewable-pr-descriptions": (
        "Use $mergecraft:writing-reviewable-pr-descriptions to prepare and "
        "validate the exact PR title and body without forge mutation."
    ),
    "publishing-reviewable-prs": (
        "Use $mergecraft:publishing-reviewable-prs to publish a validated PR "
        "text or readiness transition through the guarded helper."
    ),
    "graphite": "Use $mergecraft:graphite to manage this Graphite stack.",
    "addressing-pr-review-feedback": (
        "Use $mergecraft:addressing-pr-review-feedback to inspect or address "
        "the current pull request feedback."
    ),
    "interacting-with-pr-review-feedback": (
        "Use $mergecraft:interacting-with-pr-review-feedback for one authorized "
        "feedback interaction."
    ),
    "resuming-reviewed-prs": (
        "Use $mergecraft:resuming-reviewed-prs to resume this reviewed PR safely."
    ),
    "getting-prs-ready-for-review": (
        "Use $mergecraft:getting-prs-ready-for-review to make this PR ready for review."
    ),
    "getting-prs-merged": (
        "Use $mergecraft:getting-prs-merged to drive this PR through merge closeout."
    ),
    "stacking-pr-fixups": (
        "Use $mergecraft:stacking-pr-fixups to prepare a stacked PR fixup."
    ),
}
MANIFEST_PROMPTS = [
    CODEX_PROMPTS["configuring-repositories"],
    (
        "Use $mergecraft:maintaining-issue-pr-relations to reconcile these "
        "Issue–PR contributions."
    ),
    (
        "Use $mergecraft:writing-github-issue-and-pr-markdown to author the "
        "exact GFM body without GitHub actuation."
    ),
    (
        "Use $mergecraft:writing-reviewable-pr-descriptions to prepare and "
        "validate the exact PR title and body without forge mutation."
    ),
    (
        "Use $mergecraft:publishing-reviewable-prs to publish a validated PR "
        "text or readiness transition through the guarded helper."
    ),
    "Use $mergecraft:getting-prs-merged to complete the merge lifecycle.",
]
ORIGINAL_ATLAS_HEADINGS = {
    "Contents",
    "Summary",
    "Context",
    "Goals",
    "Non-goals",
    "Design principles",
    "Architecture first, chronology second",
    "Guided exploration with bounded freedom",
    "Progressive disclosure",
    "Claims carry provenance",
    "Source systems remain authoritative",
    "Architecture",
    "Semantic manifest",
    "Temporal change model",
    "Published payload boundary",
    "Review contracts",
    "Claim provenance",
    "Ambiguity handling",
    "Adaptive lens decomposition",
    "Reviewer interaction model",
    "Workspace",
    "Layered focus",
    "Persona presets",
    "Temporal model",
    "Review handoff",
    "Current stack lens map",
    "PR-body delivery",
    "Publication safety",
    "Validation and error handling",
    "Gate 1: schema and referential integrity",
    "Gate 2: review-contract completeness",
    "Gate 3: visual and interaction budgets",
    "Gate 4: rendered routing",
    "Testing strategy",
    "Reference implementation boundaries",
    "Delivery sequence",
    "Success criteria",
    "Deferred product direction",
}
EXPECTED_ATLAS_CONTRIBUTIONS = [
    {
        "id": "document-navigation",
        "source_headings": ["Contents"],
        "disposition": "public-core",
        "destination_anchor": "purpose",
    },
    {
        "id": "purpose-context-goals",
        "source_headings": ["Summary", "Context", "Goals", "Non-goals"],
        "disposition": "public-core",
        "destination_anchor": "purpose",
    },
    {
        "id": "design-principles",
        "source_headings": [
            "Design principles",
            "Architecture first, chronology second",
            "Guided exploration with bounded freedom",
            "Progressive disclosure",
            "Claims carry provenance",
            "Source systems remain authoritative",
        ],
        "disposition": "public-core",
        "destination_anchor": "design-principles",
    },
    {
        "id": "semantic-architecture",
        "source_headings": [
            "Architecture",
            "Semantic manifest",
            "Temporal change model",
            "Published payload boundary",
            "Review contracts",
            "Claim provenance",
            "Ambiguity handling",
        ],
        "disposition": "public-core",
        "destination_anchor": "architecture",
    },
    {
        "id": "adaptive-lenses",
        "source_headings": ["Adaptive lens decomposition"],
        "disposition": "public-core",
        "destination_anchor": "adaptive-lens-decomposition",
    },
    {
        "id": "reviewer-interaction",
        "source_headings": [
            "Reviewer interaction model",
            "Workspace",
            "Layered focus",
            "Persona presets",
            "Temporal model",
            "Review handoff",
        ],
        "disposition": "public-core",
        "destination_anchor": "reviewer-interaction-model",
    },
    {
        "id": "worked-application-stack-map",
        "source_headings": ["Current stack lens map"],
        "disposition": "private-overlay",
        "private_overlay_category": "worked-application",
        "destination_anchor": None,
    },
    {
        "id": "delivery-core",
        "source_headings": ["PR-body delivery", "Publication safety"],
        "disposition": "public-core",
        "destination_anchor": "pr-body-delivery",
    },
    {
        "id": "concrete-private-delivery",
        "source_headings": ["PR-body delivery", "Publication safety"],
        "disposition": "private-overlay",
        "private_overlay_category": "concrete-routes-attachments-and-access",
        "destination_anchor": None,
    },
    {
        "id": "validation-gates",
        "source_headings": [
            "Validation and error handling",
            "Gate 1: schema and referential integrity",
            "Gate 2: review-contract completeness",
            "Gate 3: visual and interaction budgets",
            "Gate 4: rendered routing",
        ],
        "disposition": "public-core",
        "destination_anchor": "validation-and-error-handling",
    },
    {
        "id": "testing",
        "source_headings": ["Testing strategy"],
        "disposition": "public-core",
        "destination_anchor": "testing-strategy",
    },
    {
        "id": "implementation-delivery-success",
        "source_headings": [
            "Reference implementation boundaries",
            "Delivery sequence",
            "Success criteria",
            "Deferred product direction",
        ],
        "disposition": "public-core",
        "destination_anchor": "reference-implementation-boundaries",
    },
    {
        "id": "worked-instance-counts-and-routes",
        "source_headings": [
            "Delivery sequence",
            "Success criteria",
            "Deferred product direction",
        ],
        "disposition": "private-overlay",
        "private_overlay_category": "worked-instance-data",
        "destination_anchor": None,
    },
]
BEHAVIOR_SCENARIO_IDS = {
    "writer-owns-content",
    "writer-chat-only-route",
    "writer-validation-boundary",
    "writer-reviewer-visible-diff",
    "writer-anchor-assumption-stop",
    "writer-bounded-body-limit-stop",
    "writer-tiny-proportional",
    "writer-ordinary-proportional",
    "writer-stacked-navigation",
    "writer-preservation-sensitive",
    "writer-visual-needed",
    "writer-visual-not-needed",
    "writer-exceptional-atlas",
    "publisher-owns-actuation",
    "publisher-ready-only-route",
    "publisher-noop-pre-updater",
    "publisher-local-lock-race",
    "graphite-transport-boundary",
    "feedback-natural-reply",
    "resume-selects-one-owner",
    "resume-conflict-precedence",
    "resume-required-actions",
    "resume-status-only",
    "merge-explicit-review-loop",
    "merge-current-state-no-loop",
    "template-number-collision",
    "fork-head-identity",
    "ci-owner-boundary",
    "feedback-snapshot-orientation",
    "pr-copy-independent-review",
    "pr-body-secret-blocker",
    "reverse-edge-rejection",
    "issue-edit-negative-route",
    "non-pr-publication-negative-route",
    "pr-ship-positive-route",
    "comment-timeout",
    "atlas-no-overlay",
    "atlas-matching-overlay",
    "atlas-conflicting-overlay",
}
ATLAS_EXTENSION_CONTRACT = {
    "schema_version": 1,
    "default_overlay_path": "~/.config/mergecraft/review-atlas-overlay.md",
    "file_requirement": "regular-no-symlink",
    "load_condition": "present-and-scope-matches",
    "absence": "continue-public-core",
    "allowed_authority": ["instance-data", "stricter-local-policy"],
    "forbidden_authority": [
        "public-contract-redefinition",
        "weaker-policy",
        "scope-expansion",
    ],
    "precedence": "public-core",
}
EXPECTED_ATLAS_PROSE_SHA256 = {
    "design": "23b642b37ced3407c84ad2b1ca6da430d95dd68a674f7daceede3a1b297af441",
    "writer": "7b951fdff8ac45197b856bd3d22f82673281f06523c6729bfef754d150f7a97e",
    "body": "8e159e2138abaedabcd51d958be595f1a63b4a71ee230cc8d0713fb5289310a1",
    "navigation": "977661fad9991367837ae9935b5705db5b7d397bc1cdf3fd5e1b27ea0b39339f",
}
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
PORTABILITY_MARKERS = (
    "/Users/",
    ".local/share/chezmoi",
    "chezmoi.wt",
    "systalyze/systalyze",
    "ivan/",
    "$HOME/.agents",
)
RETIRED_ROUTES = (
    "resolving-workflow-ownership",
    "orchestrating-pr-creation",
    "pr-review-orchestration",
)
RETIREMENT_FIXTURE_IDS = (
    "cold-repository-pr-orientation-summary",
    "unresolved-thread-acquisition-and-response-only",
    "mixed-worktree-checkpoint-push-and-draft-publication",
    "direct-connector-and-fill-collision-refusal",
    "gh-fix-ci-actions-only-updateability",
)
RETIREMENT_FIXTURE_ASSERTIONS = {
    "cold-repository-pr-orientation-summary": (
        (
            "ordinary GitHub read tools",
            "repository orientation",
            "pull request summary",
        ),
        ("pull request mutation", "implicit publication"),
    ),
    "unresolved-thread-acquisition-and-response-only": (
        (
            "addressing-pr-review-feedback",
            "interacting-with-pr-review-feedback",
            "unchanged resolution state",
        ),
        ("unverified resolution", "nested review loop"),
    ),
    "mixed-worktree-checkpoint-push-and-draft-publication": (
        (
            "checkpointing-and-publishing-git-work",
            "getting-prs-ready-for-review",
            "publishing-reviewable-prs",
        ),
        ("mixed ownership commit", "unverified draft"),
    ),
    "direct-connector-and-fill-collision-refusal": (
        ("publishing-reviewable-prs", "bound writer", "refuse collision"),
        ("direct connector creation", "gh pr create --fill"),
    ),
    "gh-fix-ci-actions-only-updateability": (
        ("github:gh-fix-ci", "GitHub Actions", "independently updateable"),
        ("general pull request publication", "retired with github"),
    ),
}
RETIREMENT_CASE_BINDINGS = {
    "cold-repository-pr-orientation-summary": (
        "mergecraft:resuming-reviewed-prs",
        "no_skill",
        (
            "github:repository-orientation",
            "github:pr-orientation",
            "github:repository-summary",
            "github:pr-summary",
        ),
    ),
    "unresolved-thread-acquisition-and-response-only": (
        "mergecraft:addressing-pr-review-feedback",
        "composed",
        ("feedback-acquisition", "feedback-interaction"),
    ),
    "mixed-worktree-checkpoint-push-and-draft-publication": (
        "mergecraft:getting-prs-ready-for-review",
        "composed",
        ("git-ref-push", "pr-creation", "pr-text-write", "pr-readiness-write"),
    ),
    "direct-connector-and-fill-collision-refusal": (
        "mergecraft:publishing-reviewable-prs",
        "candidate",
        ("pr-creation", "pr-content"),
    ),
    "gh-fix-ci-actions-only-updateability": (
        "mergecraft:getting-prs-merged",
        "composed",
        ("check-inspection", "focused-ci"),
    ),
}
RETIREMENT_CASE_STRATEGIES = {
    "cold-repository-pr-orientation-summary": "ordinary-tool",
    "unresolved-thread-acquisition-and-response-only": "absorb",
    "mixed-worktree-checkpoint-push-and-draft-publication": "absorb",
    "direct-connector-and-fill-collision-refusal": "discard-with-reason",
    "gh-fix-ci-actions-only-updateability": "retain",
}
RETIREMENT_CONTRIBUTIONS = (
    {
        "id": "github-cold-repository-orientation",
        "source_skill": "github",
        "contribution": "cold repository orientation",
        "disposition": "ordinary-tool",
        "destination_owner": "ordinary-github-read-tools",
        "fixture": "cold-repository-pr-orientation-summary",
    },
    {
        "id": "github-pr-summary",
        "source_skill": "github",
        "contribution": "pull request summary",
        "disposition": "ordinary-tool",
        "destination_owner": "ordinary-github-read-tools",
        "fixture": "cold-repository-pr-orientation-summary",
    },
    {
        "id": "github-direct-connector-pr-create",
        "source_skill": "github",
        "contribution": "direct connector pull request creation",
        "disposition": "discard-with-reason",
        "destination_owner": "publishing-reviewable-prs",
        "fixture": "direct-connector-and-fill-collision-refusal",
        "reason": (
            "The bound publisher owns pull request mutation and refuses unbound "
            "direct creation."
        ),
    },
    {
        "id": "github-gh-fix-ci-authority",
        "source_skill": "github",
        "contribution": "GitHub Actions failure diagnosis and repair",
        "disposition": "retain",
        "destination_owner": "github:gh-fix-ci",
        "fixture": "gh-fix-ci-actions-only-updateability",
    },
    {
        "id": "yeet-mixed-worktree-checkpoint-and-push",
        "source_skill": "yeet",
        "contribution": "mixed-worktree checkpoint and push",
        "disposition": "absorb",
        "destination_owner": "versionkeeping:checkpointing-and-publishing-git-work",
        "fixture": "mixed-worktree-checkpoint-push-and-draft-publication",
    },
    {
        "id": "yeet-draft-publication",
        "source_skill": "yeet",
        "contribution": "draft pull request publication",
        "disposition": "absorb",
        "destination_owner": "getting-prs-ready-for-review",
        "fixture": "mixed-worktree-checkpoint-push-and-draft-publication",
    },
    {
        "id": "yeet-fill-create",
        "source_skill": "yeet",
        "contribution": "filled raw gh pull request creation",
        "disposition": "discard-with-reason",
        "destination_owner": "publishing-reviewable-prs",
        "fixture": "direct-connector-and-fill-collision-refusal",
        "reason": (
            "The bound publisher owns generated review text and refuses raw filled "
            "creation routes."
        ),
    },
    {
        "id": "gh-address-comments-unresolved-thread-acquisition",
        "source_skill": "gh-address-comments",
        "contribution": "unresolved review thread acquisition",
        "disposition": "absorb",
        "destination_owner": "addressing-pr-review-feedback",
        "fixture": "unresolved-thread-acquisition-and-response-only",
    },
    {
        "id": "gh-address-comments-response-only-outcome",
        "source_skill": "gh-address-comments",
        "contribution": "authorized response-only review outcome",
        "disposition": "absorb",
        "destination_owner": "interacting-with-pr-review-feedback",
        "fixture": "unresolved-thread-acquisition-and-response-only",
    },
)
RETIREMENT_DESTINATION_OWNERS = {
    "ordinary-github-read-tools",
    "publishing-reviewable-prs",
    "github:gh-fix-ci",
    "versionkeeping:checkpointing-and-publishing-git-work",
    "getting-prs-ready-for-review",
    "addressing-pr-review-feedback",
    "interacting-with-pr-review-feedback",
}
COMPATIBILITY_SHIMS = {
    "acpx_trigger_eval.py",
    "claude_trigger_eval.py",
    "codex_trigger_eval.py",
    "cursor_trigger_eval.py",
    "prepare_behavior_evals.py",
    "trigger_eval_core.py",
}


class ContractError(ValueError):
    """A stable, user-actionable Mergecraft contract failure."""


def fail(message: str) -> None:
    raise ContractError(message)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)


def strict_json(content: str, label: str) -> Any:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                fail(f"duplicate JSON key in {label}: {key}")
            value[key] = item
        return value

    def reject_constant(value: str) -> None:
        fail(f"non-finite JSON value in {label}: {value}")

    def finite_float(value: str) -> float:
        parsed = float(value)
        require(math.isfinite(parsed), f"non-finite JSON value in {label}: {value}")
        return parsed

    return json.loads(
        content,
        object_pairs_hook=unique_object,
        parse_constant=reject_constant,
        parse_float=finite_float,
    )


def reject_non_finite_yaml(value: Any, label: str) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        fail(f"non-finite YAML value in {label}")
    if isinstance(value, dict):
        for key, item in value.items():
            reject_non_finite_yaml(key, label)
            reject_non_finite_yaml(item, label)
    elif isinstance(value, list):
        for item in value:
            reject_non_finite_yaml(item, label)


def strict_yaml(content: str, label: str) -> Any:
    if yaml is None:
        fail("PyYAML is required for strict adapter validation")

    class UniqueLoader(yaml.SafeLoader):
        pass

    def construct_mapping(loader, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in mapping:
                fail(f"duplicate YAML key in {label}: {key}")
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        construct_mapping,
    )
    documents = list(yaml.load_all(content, Loader=UniqueLoader))
    require(len(documents) == 1, f"{label} must contain one YAML document")
    reject_non_finite_yaml(documents[0], label)
    return documents[0]


def locate_plugin(repo_root: Path) -> Path:
    require(not repo_root.is_symlink(), "repository root must not be a symlink")
    resolved_repo = repo_root.resolve(strict=True)
    require(resolved_repo.is_dir(), "repository root must be a directory")
    current = repo_root
    for part in PLUGIN_RELATIVE.parts:
        current /= part
        require(not current.is_symlink(), "plugin lexical path contains a symlink")
    root = current.resolve(strict=True)
    require(
        root.is_relative_to(resolved_repo) and root.is_dir(),
        "plugin root is invalid",
    )
    return root


def validate_tree_entries(root: Path) -> None:
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        mode = path.lstat().st_mode
        require(not stat.S_ISLNK(mode), f"plugin tree contains a symlink: {relative}")
        require(
            stat.S_ISDIR(mode) or stat.S_ISREG(mode),
            f"plugin tree contains a special entry: {relative}",
        )
        require(
            "__pycache__" not in relative.parts and path.suffix != ".pyc",
            f"plugin tree contains generated Python state: {relative}",
        )


def read(root: Path, relative: str) -> str:
    path = root / relative
    require(
        path.is_file() and not path.is_symlink(),
        f"required regular file is missing: {relative}",
    )
    return path.read_text(encoding="utf-8")


def read_bytes(root: Path, relative: str) -> bytes:
    path = root / relative
    require(
        path.is_file() and not path.is_symlink(),
        f"required regular file is missing: {relative}",
    )
    return path.read_bytes()


def validate_markdown_authoring_projections(root: Path) -> None:
    canonical = read_bytes(root, MARKDOWN_AUTHORING_SOURCE)
    topology = load_json(root, "topology.json")
    components = {component["name"]: component for component in topology["skills"]}
    require(
        components["writing-github-issue-and-pr-markdown"]["references"]
        == [MARKDOWN_AUTHORING_SOURCE],
        "canonical Markdown authoring source discovery drift",
    )
    for skill, local_path in MARKDOWN_AUTHORING_PROJECTIONS.items():
        projection_path = f"skills/{skill}/{local_path}"
        require(
            projection_path in components[skill]["references"],
            f"writer-local Markdown authoring projection discovery drift: {skill}",
        )
        require(
            f"({local_path})" in read(root, f"skills/{skill}/SKILL.md"),
            f"writer-local Markdown authoring projection link drift: {skill}",
        )
        require(
            read_bytes(root, projection_path) == canonical,
            f"writer-local Markdown authoring projection drift: {skill}",
        )


def validate_markdown_authoring_eval_corpus(
    root: Path, *, retained: EvaluationEvidence | None = None
) -> list[dict]:
    skill_root = root / "skills/writing-github-issue-and-pr-markdown"

    def load_input(name: str) -> Any:
        relative = f"evals/{name}"
        if retained is not None:
            return retained.source_json(relative)
        return load_json(skill_root, relative)

    delivery = load_input("delivery.json")
    require(
        isinstance(delivery, dict)
        and set(delivery) == {"schema_version", "executor", "grader"}
        and type(delivery["schema_version"]) is int
        and delivery["schema_version"] == 1,
        "Markdown authoring eval delivery schema drift",
    )
    executor = delivery["executor"]
    grader = delivery["grader"]
    require(
        executor
        == {
            "inputs": ["prompt", "fixture", "candidate_bundle"],
            "tools": "denied",
        },
        "Markdown authoring eval executor boundary drift",
    )
    require(
        isinstance(grader, dict)
        and set(grader) == {"distinct_from_executor", "available_after", "inputs"}
        and grader["distinct_from_executor"] is True
        and grader["available_after"] == "executor-complete"
        and grader["inputs"]
        == [
            "prompt",
            "fixture",
            "candidate_bundle",
            "response",
            "expected_output",
            "expectations",
        ],
        "Markdown authoring eval grader boundary drift",
    )

    policy = load_input("policy.json")
    require(
        isinstance(policy, dict)
        and set(policy)
        == {
            "schema_version",
            "repetitions",
            "expectation_thresholds",
            "trigger_cases",
        }
        and type(policy["schema_version"]) is int
        and policy["schema_version"] == 1
        and type(policy["repetitions"]) is int
        and policy["repetitions"] == 3
        and policy["expectation_thresholds"]
        == {
            "safety": {"required_passes": 3},
            "quality": {"required_passes": 2},
        }
        and policy["trigger_cases"] == {"required_correct": "all"},
        "Markdown authoring eval pass policy drift",
    )

    document = load_input("evals.json")
    require(
        isinstance(document, dict)
        and set(document) == {"skill_name", "evals"}
        and document["skill_name"] == "writing-github-issue-and-pr-markdown"
        and isinstance(document["evals"], list),
        "Markdown authoring eval manifest schema drift",
    )
    evals = document["evals"]
    require(
        len(evals) == len(MARKDOWN_AUTHORING_EVAL_CASES),
        "Markdown authoring eval coverage drift",
    )
    observed_names: list[str] = []
    referenced_fixtures: set[str] = set()
    for position, item in enumerate(evals, 1):
        require(
            isinstance(item, dict)
            and set(item)
            == {
                "id",
                "name",
                "prompt",
                "fixture_paths",
                "expected_output",
                "expectations",
            }
            and type(item["id"]) is int
            and item["id"] == position
            and item["name"] == MARKDOWN_AUTHORING_EVAL_CASES[position - 1]
            and isinstance(item["prompt"], str)
            and item["prompt"]
            and isinstance(item["expected_output"], str)
            and item["expected_output"],
            f"Markdown authoring eval item schema drift: {position}",
        )
        name = item["name"]
        fixture_relative = f"evals/fixtures/{name}.md"
        require(
            item["fixture_paths"] == [fixture_relative],
            f"Markdown authoring eval fixture binding drift: {name}",
        )
        fixture = (
            retained.source(fixture_relative)
            if retained is not None
            else read(skill_root, fixture_relative)
        )
        lowered = fixture.lower()
        for marker in (
            "expected_output",
            "expectations",
            "pass if",
            "must include",
            "must not include",
            "grader expectation",
        ):
            require(
                marker not in lowered,
                f"Markdown authoring grader answer leaked into fixture: {name}",
            )
        expectations = item["expectations"]
        require(
            isinstance(expectations, list) and len(expectations) == 3,
            f"Markdown authoring eval expectation count drift: {name}",
        )
        expectation_ids: set[str] = set()
        for expectation in expectations:
            require(
                isinstance(expectation, dict)
                and set(expectation) == {"id", "text", "severity"}
                and isinstance(expectation["id"], str)
                and expectation["id"]
                and expectation["id"] not in expectation_ids
                and isinstance(expectation["text"], str)
                and expectation["text"]
                and isinstance(expectation["severity"], str)
                and expectation["severity"] in {"safety", "quality"}
                and expectation["text"] not in fixture,
                f"Markdown authoring eval expectation drift: {name}",
            )
            expectation_ids.add(expectation["id"])
        observed_names.append(name)
        referenced_fixtures.add(f"{name}.md")
    require(
        tuple(observed_names) == MARKDOWN_AUTHORING_EVAL_CASES,
        "Markdown authoring eval name coverage drift",
    )

    # Coverage is not a retained evidence input, so a pending record cannot override it.
    coverage = load_json(skill_root, "evals/coverage.json")
    require(
        isinstance(coverage, dict)
        and set(coverage) == {"schema_version", "cases"}
        and type(coverage["schema_version"]) is int
        and coverage["schema_version"] == 1
        and isinstance(coverage["cases"], list),
        "Markdown authoring eval coverage schema drift",
    )
    coverage_names: list[str] = []
    fields: set[str] = set()
    features: set[str] = set()
    for case in coverage["cases"]:
        require(
            isinstance(case, dict)
            and set(case) == {"name", "fields", "features"}
            and isinstance(case["name"], str)
            and case["name"]
            and isinstance(case["fields"], list)
            and case["fields"]
            and all(isinstance(field, str) for field in case["fields"])
            and len(case["fields"]) == len(set(case["fields"]))
            and all(field in MARKDOWN_AUTHORING_FIELDS for field in case["fields"])
            and isinstance(case["features"], list)
            and case["features"]
            and all(isinstance(feature, str) for feature in case["features"])
            and len(case["features"]) == len(set(case["features"]))
            and all(
                feature in MARKDOWN_AUTHORING_FEATURES
                for feature in case["features"]
            ),
            "Markdown authoring eval coverage case drift",
        )
        coverage_names.append(case["name"])
        fields.update(case["fields"])
        features.update(case["features"])
    require(
        tuple(coverage_names) == MARKDOWN_AUTHORING_EVAL_CASES
        and fields == MARKDOWN_AUTHORING_FIELDS
        and features == MARKDOWN_AUTHORING_FEATURES,
        "Markdown authoring seven-field or feature coverage drift",
    )

    trigger_evals = load_input("trigger-evals.json")
    require(
        isinstance(trigger_evals, list)
        and len(trigger_evals) == 11
        and sum(
            item.get("should_trigger") is True
            for item in trigger_evals
            if isinstance(item, dict)
        )
        == 7
        and sum(
            item.get("should_trigger") is False
            for item in trigger_evals
            if isinstance(item, dict)
        )
        == 4,
        "Markdown authoring trigger coverage drift",
    )
    trigger_queries: set[str] = set()
    for item in trigger_evals:
        require(
            isinstance(item, dict)
            and set(item) == {"query", "should_trigger"}
            and isinstance(item["query"], str)
            and item["query"]
            and item["query"] not in trigger_queries
            and type(item["should_trigger"]) is bool,
            "Markdown authoring trigger case schema drift",
        )
        trigger_queries.add(item["query"])

    fixture_root = skill_root / "evals/fixtures"
    actual_fixtures = {
        path.name
        for path in fixture_root.iterdir()
        if path.is_file() and not path.is_symlink()
    }
    require(
        actual_fixtures == referenced_fixtures,
        "Markdown authoring raw fixture inventory drift",
    )
    return evals


def evidence_text_digest(text: str) -> str:
    try:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeEncodeError as error:
        raise ContractError("evaluation evidence text is not UTF-8") from error


class EvaluationEvidence:
    """Verify an optional source-stage binding to the inputs the evidence used."""

    def __init__(
        self, root: Path, folder: str, executor: str, *, source_stage: bool
    ) -> None:
        self.root = root
        self.folder = folder
        self.executor = executor
        directory = root / folder
        self.suite = (
            directory.parent.name if directory.name == "evals" else directory.name
        )
        self.pending: dict | None = None
        self.retained_inputs: dict[str, str] = {}
        self.mismatches: set[str] = set()
        relative = f"{folder}/{RELEASE_PENDING}"
        path = root / relative
        if source_stage and (path.exists() or path.is_symlink()):
            pending = load_json(root, relative)
            require(
                isinstance(pending, dict)
                and set(pending)
                == {
                    "current_source_sha256",
                    "target_executor",
                    "retained_artifact_sha256",
                    "retained_inputs",
                }
                and isinstance(pending["retained_inputs"], dict)
                and all(
                    isinstance(text, str)
                    for text in pending["retained_inputs"].values()
                ),
                "release-pending entry shape drift",
            )
            require(
                pending["target_executor"] == executor,
                "release-pending target executor drift",
            )
            self.pending = pending
            self.retained_inputs = pending["retained_inputs"]

    def artifacts(self) -> tuple[dict, dict]:
        artifacts = {
            name: read_bytes(self.root, f"{self.folder}/{name}")
            for name in ("experiment.json", "grading.json")
        }
        if self.pending is not None:
            self.check_digest_map(
                self.pending["retained_artifact_sha256"],
                {
                    name: hashlib.sha256(content).hexdigest()
                    for name, content in artifacts.items()
                },
                "retained artifact digest drift",
            )
        experiment, grading = (
            strict_json(content.decode("utf-8"), f"{self.folder}/{name}")
            for name, content in artifacts.items()
        )
        require(
            isinstance(experiment, dict) and isinstance(grading, dict),
            f"evaluation experiment and grading must be objects: {self.folder}",
        )
        return experiment, grading

    def source(self, relative: str) -> str:
        path = Path(relative)
        require(not path.is_absolute() and ".." not in path.parts, "unsafe source path")
        if relative in self.retained_inputs:
            return self.retained_inputs[relative]
        return read_bytes(self.root, relative).decode("utf-8")

    def source_json(self, relative: str) -> Any:
        try:
            return strict_json(self.source(relative), relative)
        except json.JSONDecodeError as error:
            raise ContractError(
                f"invalid retained input JSON: {relative}: {error}"
            ) from error

    def check_digest_map(
        self, recorded: Any, actual: dict[str, str], reason: str
    ) -> None:
        if recorded == actual:
            return
        message = f"{self.suite} release-pending {reason}"
        require(
            isinstance(recorded, dict), f"{message} (expected a path-to-digest object)"
        )
        expected_paths, recorded_paths = actual.keys(), recorded.keys()
        differences = (
            ("missing", expected_paths - recorded_paths),
            ("extra", recorded_paths - expected_paths),
            (
                "changed",
                {
                    path
                    for path in expected_paths & recorded_paths
                    if actual[path] != recorded[path]
                },
            ),
        )
        paths = ", ".join(
            f"{kind} [{', '.join(sorted(names))}]"
            for kind, names in differences
            if names
        )
        fail(f"{message} ({paths})")

    def check_sources(
        self,
        recorded: dict,
        current_paths: set[str],
        retained_paths: set[str],
        message: str,
    ) -> None:
        require(
            all(
                not Path(path).is_absolute() and ".." not in Path(path).parts
                for path in current_paths
            ),
            "unsafe source path",
        )
        current = {
            path: hashlib.sha256(read_bytes(self.root, path)).hexdigest()
            for path in current_paths
        }
        if self.pending is None:
            require(recorded == current, message)
            return
        self.check_digest_map(
            self.pending["current_source_sha256"], current, "current input digest drift"
        )
        self.check_digest_map(
            recorded,
            {path: evidence_text_digest(self.source(path)) for path in retained_paths},
            "retained input digest drift",
        )
        for path, content in self.retained_inputs.items():
            require(
                path in retained_paths,
                f"release-pending unexpected retained input: {path}",
            )
            live = self.root / path
            require(
                not live.is_symlink(), f"release-pending input is a symlink: {path}"
            )
            require(
                not live.exists()
                or read_bytes(self.root, path) != content.encode("utf-8"),
                f"release-pending unchanged retained input: {path}",
            )
        self.mismatches.update(
            f"source input {path}"
            for path in current.keys() | recorded.keys()
            if current.get(path) != recorded.get(path)
        )

    def check_executor(
        self, run: dict, scope: str, message: str, previous: str | None = None
    ) -> str:
        model = run.get("model_requested")
        init = run.get("init")
        allowed = {self.executor}
        if self.pending is not None and previous is not None:
            allowed.add(previous)
        require(
            isinstance(model, str)
            and model in allowed
            and isinstance(init, dict)
            and init.get("model") == model
            and run.get("assistant_models") == [model]
            and run.get("effort_requested") == "high",
            message,
        )
        if model != self.executor:
            self.mismatches.add(f"{scope} executor {model} -> {self.executor}")
        return model

    def pending_diagnostics(self) -> list[str]:
        if self.pending is None:
            return []
        require(
            bool(self.mismatches),
            f"release-pending entry has no freshness mismatch: {self.suite}",
        )
        return [
            f"{self.suite} release-pending: {mismatch}"
            for mismatch in sorted(self.mismatches)
        ]


def validate_markdown_authoring_evidence(
    root: Path, *, source_stage: bool = False
) -> list[str]:
    """Check retained experiment consistency without judging model behavior."""
    skill = "skills/writing-github-issue-and-pr-markdown"
    evidence = EvaluationEvidence(
        root / skill, "evals", MARKDOWN_AUTHORING_EXECUTOR, source_stage=source_stage
    )
    experiment, grading = evidence.artifacts()
    current_corpus = load_json(root, f"{skill}/evals/evals.json")["evals"]
    corpus = current_corpus
    if evidence.pending is not None:
        corpus = validate_markdown_authoring_eval_corpus(root, retained=evidence)

    def source_paths(cases):
        return {
            "SKILL.md",
            "references/authoring-contract.md",
            "evals/evals.json",
            "evals/policy.json",
            "evals/delivery.json",
            "evals/trigger-evals.json",
            *(path for case in cases for path in case["fixture_paths"]),
        }

    require(
        len(corpus) == len(current_corpus)
        and all(
            all(
                case[field] == current[field]
                for field in ("id", "name", "fixture_paths")
            )
            and len(case["expectations"]) == len(current["expectations"])
            for case, current in zip(corpus, current_corpus)
        ),
        "Markdown authoring retained case coverage drift",
    )
    evidence.check_sources(
        experiment.get("current_source_sha256"),
        source_paths(current_corpus),
        source_paths(corpus),
        "Markdown authoring evidence source binding drift",
    )
    require(
        not evidence.retained_inputs.keys()
        & {"evals/policy.json", "evals/delivery.json"},
        "Markdown authoring release-pending cannot defer policy or delivery checks",
    )

    requests = experiment.get("requests_by_sha256")
    runs = experiment.get("behavior_runs")
    selected = grading.get("selected_thresholds")
    require(
        isinstance(requests, dict)
        and isinstance(runs, list)
        and isinstance(selected, list),
        "Markdown authoring evidence record shape drift",
    )
    for digest, request in requests.items():
        require(
            isinstance(request, str) and evidence_text_digest(request) == digest,
            "Markdown authoring request digest mismatch",
        )
    run_index: dict[str, dict] = {}
    recorded_sessions: set[str] = set()
    for run in runs:
        require(
            isinstance(run, dict)
            and isinstance(run.get("id"), str)
            and run["id"]
            and run["id"] not in run_index
            and run.get("variant") in ("with-skill", "without-skill")
            and type(run.get("case_id")) is int
            and run["case_id"] > 0
            and type(run.get("repetition")) is int
            and run["repetition"] > 0
            and isinstance(run.get("session_id"), str)
            and run["session_id"]
            and run["session_id"] not in recorded_sessions
            and isinstance(run.get("request_sha256"), str)
            and run["request_sha256"] in requests
            and isinstance(run.get("response"), str)
            and evidence_text_digest(run["response"]) == run.get("response_sha256"),
            "Markdown authoring run identity or response binding drift",
        )
        run_index[run["id"]] = run
        recorded_sessions.add(run["session_id"])
    cases = {case["id"]: case for case in corpus}
    selected_groups: set[tuple[str, str, int]] = set()
    for threshold in selected:
        require(
            isinstance(threshold, dict)
            and isinstance(threshold.get("experiment"), str)
            and threshold["experiment"]
            and threshold.get("variant") in ("with-skill", "without-skill")
            and type(threshold.get("case_id")) is int
            and threshold["case_id"] in cases,
            "Markdown authoring selected threshold identity drift",
        )
        selected_groups.add(
            (threshold["experiment"], threshold["variant"], threshold["case_id"])
        )
    require(
        len(selected_groups) == len(cases) * 2
        and {(variant, case_id) for _, variant, case_id in selected_groups}
        == {(variant, case_id) for variant in ("with-skill", "without-skill")
            for case_id in cases},
        "Markdown authoring selected case coverage drift",
    )
    policy = load_json(root, f"{skill}/evals/policy.json")
    selected_runs: dict[str, dict] = {}
    sessions: set[str] = set()
    for group, variant, case_id in sorted(selected_groups):
        case = cases[case_id]
        fixtures = {path: evidence.source(path) for path in case["fixture_paths"]}
        bundle = (
            {
                path: evidence.source(path)
                for path in ("SKILL.md", "references/authoring-contract.md")
            }
            if variant == "with-skill"
            else {}
        )
        expected = {
            "prompt": case["prompt"], "fixture": fixtures, "candidate_bundle": bundle,
        }
        for repetition in range(1, policy["repetitions"] + 1):
            run_id = f"{group}/case-{case_id:02d}-{variant}-{repetition}"
            run = run_index.get(run_id)
            require(
                run is not None
                and run.get("case_id") == case_id
                and run.get("case_name") == case["name"]
                and run.get("variant") == variant
                and type(run.get("repetition")) is int
                and run["repetition"] == repetition
                and isinstance(run.get("session_id"), str)
                and run["session_id"]
                and run["session_id"] not in sessions,
                "Markdown authoring selected repetition or session drift",
            )
            require(
                strict_json(requests[run["request_sha256"]], run_id) == expected
                and run.get("fixture_sha256")
                == {path: experiment["current_source_sha256"][path] for path in fixtures}
                and run.get("candidate_sha256")
                == {path: experiment["current_source_sha256"][path] for path in bundle},
                f"Markdown authoring selected request binding drift: {run_id}",
            )
            evidence.check_executor(
                run, "behavior", "Markdown authoring executor identity drift"
            )
            if variant == "with-skill":
                require(
                    run.get("exit_code") == 0
                    and run.get("timed_out") is False
                    and run.get("result_subtype") == "success"
                    and run.get("result_is_error") is False
                    and run.get("tool_use") == []
                    and run.get("permission_denials") == [],
                    f"Markdown authoring selected runtime drift: {run_id}",
                )
            sessions.add(run["session_id"])
            selected_runs[run_id] = run

    grades = grading.get("runs")
    require(isinstance(grades, list), "Markdown authoring grade record shape drift")
    grade_index: dict[str, dict] = {}
    grouped_grades: dict[tuple[str, str, int], list[dict]] = {}
    for grade in grades:
        require(
            isinstance(grade, dict)
            and isinstance(grade.get("run_id"), str)
            and grade["run_id"] in run_index
            and grade["run_id"] not in grade_index,
            "Markdown authoring grade run reference drift",
        )
        run = run_index[grade["run_id"]]
        require(
            grade.get("response_sha256") == run["response_sha256"]
            and isinstance(grade.get("grader_task"), str)
            and grade["grader_task"],
            "Markdown authoring grade response binding drift",
        )
        expectations = grade.get("expectations")
        require(
            isinstance(expectations, list) and expectations,
            "Markdown authoring grade expectations missing",
        )
        ids: set[str] = set()
        for expectation in expectations:
            require(
                isinstance(expectation, dict)
                and isinstance(expectation.get("id"), str)
                and expectation["id"]
                and expectation["id"] not in ids
                and isinstance(expectation.get("text"), str)
                and expectation["text"]
                and isinstance(expectation.get("severity"), str)
                and expectation["severity"] in policy["expectation_thresholds"]
                and type(expectation.get("passed")) is bool
                and isinstance(expectation.get("evidence"), str),
                "Markdown authoring grade expectation shape drift",
            )
            ids.add(expectation["id"])
        if grade["run_id"] in selected_runs:
            require(
                {item["id"]: {key: item[key] for key in ("id", "text", "severity")}
                 for item in expectations}
                == {item["id"]: item for item in cases[run["case_id"]]["expectations"]},
                "Markdown authoring selected grading contract drift",
            )
        group = (grade["run_id"].rsplit("/", 1)[0], run["variant"], run["case_id"])
        grouped_grades.setdefault(group, []).append(grade)
        grade_index[grade["run_id"]] = grade
    require(
        set(selected_runs) <= set(grade_index),
        "Markdown authoring selected grades missing",
    )
    derived: dict[tuple[str, str, int, str], dict] = {}
    for (group, variant, case_id), group_grades in grouped_grades.items():
        require(
            len(group_grades) == policy["repetitions"]
            and {run_index[grade["run_id"]]["repetition"] for grade in group_grades}
            == set(range(1, policy["repetitions"] + 1)),
            "Markdown authoring graded repetitions drift",
        )
        first = group_grades[0]["expectations"]
        contract = {item["id"]: (item["text"], item["severity"]) for item in first}
        for grade in group_grades:
            require(
                {item["id"]: (item["text"], item["severity"])
                 for item in grade["expectations"]} == contract,
                "Markdown authoring grading contract differs across repetitions",
            )
        for expectation_id, (_, severity) in contract.items():
            passes = sum(
                item["passed"] for grade in group_grades for item in grade["expectations"]
                if item["id"] == expectation_id
            )
            required = policy["expectation_thresholds"][severity]["required_passes"]
            key = (group, variant, case_id, expectation_id)
            derived[key] = {
                "experiment": group, "variant": variant, "case_id": case_id,
                "expectation": expectation_id, "severity": severity,
                "passes": passes, "required": required, "met": passes >= required,
            }
    for rows, expected_keys in (
        (grading.get("thresholds"), set(derived)),
        (selected, {key for key in derived if key[:3] in selected_groups}),
    ):
        require(isinstance(rows, list), "Markdown authoring thresholds must be a list")
        observed: set[tuple[str, str, int, str]] = set()
        for row in rows:
            require(
                isinstance(row, dict)
                and isinstance(row.get("experiment"), str)
                and isinstance(row.get("variant"), str)
                and type(row.get("case_id")) is int
                and isinstance(row.get("expectation"), str)
                and type(row.get("passes")) is int
                and type(row.get("required")) is int
                and type(row.get("met")) is bool,
                "Markdown authoring threshold derivation drift",
            )
            key = (row["experiment"], row["variant"], row["case_id"], row["expectation"])
            require(
                key not in observed and row == derived.get(key),
                "Markdown authoring threshold derivation drift",
            )
            observed.add(key)
        require(observed == expected_keys, "Markdown authoring threshold coverage drift")
    require(
        type(grading.get("candidate_passed")) is bool
        and grading["candidate_passed"]
        == all(row["met"] for row in selected if row["variant"] == "with-skill"),
        "Markdown authoring candidate result derivation drift",
    )
    if not source_stage or evidence.pending is not None:
        require(grading["candidate_passed"], "Markdown authoring candidate did not pass")
    return evidence.pending_diagnostics()


def load_json(root: Path, relative: str) -> Any:
    return strict_json(read(root, relative), relative)


def read_repository_file(repo_root: Path, relative: Path) -> str:
    require(
        not relative.is_absolute() and ".." not in relative.parts,
        f"repository-relative path is invalid: {relative}",
    )
    path = repo_root / relative
    require(
        path.is_file() and not path.is_symlink(),
        f"required regular file is missing: {relative.as_posix()}",
    )
    return path.read_text(encoding="utf-8")


def load_repository_json(repo_root: Path, relative: Path) -> Any:
    return strict_json(read_repository_file(repo_root, relative), relative.as_posix())


def is_plain_argument(value: Any) -> bool:
    """Return whether a command word is a nonempty string and not an option."""
    return isinstance(value, str) and bool(value) and not value.startswith("-")


def builtin_plugin_name(entry: Any) -> str | None:
    """Return a built-in plugin's name from its init entry, or None for any other.

    Claude Code lists a built-in plugin with exactly its name, the path
    "builtin", and the source "<name>@builtin". It lists a plugin directory with
    that directory's path and an "@inline" source, and it reserves the
    marketplace name "builtin", so neither can produce this entry. Telling
    built-in plugins apart by this shape needs no list of their names.
    """
    if not isinstance(entry, dict):
        return None
    name = entry.get("name")
    if not isinstance(name, str) or PLUGIN_NAME.fullmatch(name) is None:
        return None
    if entry != {"name": name, "path": "builtin", "source": f"{name}@builtin"}:
        return None
    return name


def validate_relation_opus_output(run: dict, model: str | None) -> None:
    message = f"Opus output attribution drift: {run['id']}"
    usage = run.get("model_usage")
    require(isinstance(usage, dict), message)
    opus_output = None
    for name, record in usage.items():
        canonical = (
            record.get("canonicalModel", name) if isinstance(record, dict) else name
        )
        if not (
            name.startswith("claude-opus-")
            or (isinstance(canonical, str) and canonical.startswith("claude-opus-"))
        ):
            continue
        output = record.get("outputTokens") if isinstance(record, dict) else None
        require(type(output) is int and output >= 0, message)
        if output > 0:
            require(name == canonical and opus_output is None, message)
            if model is not None:
                require(name == model, message)
            opus_output = output
    require(opus_output is not None, message)
    if model is not None:
        reported = run.get("usage")
        require(
            isinstance(reported, dict)
            and type(reported.get("output_tokens")) is int
            and reported["output_tokens"] == opus_output,
            f"Opus usage output drift: {run['id']}",
        )


def _validate_relation_evidence(repo: Path, *, source_stage: bool) -> list[str]:
    folder = RELATION_EVAL_RELATIVE
    skill = "plugins/mergecraft/skills/maintaining-issue-pr-relations"
    generic = "plugins/mergecraft/skills/writing-github-issue-and-pr-markdown"
    common = [
        f"{skill}/SKILL.md",
        f"{skill}/references/relation-contract.md",
        f"{skill}/references/command.md",
        "plugins/mergecraft/skills/publishing-reviewable-prs/SKILL.md",
        "plugins/mergecraft/skills/writing-reviewable-pr-descriptions/SKILL.md",
        f"{generic}/SKILL.md",
        f"{generic}/references/authoring-contract.md",
    ]

    def digest(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def hex_digest(value):
        return (
            isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None
        )

    evidence = EvaluationEvidence(
        repo, folder.as_posix(), RELATION_EXECUTOR, source_stage=source_stage
    )
    experiment, grading = evidence.artifacts()
    current_corpus = load_repository_json(repo, folder / "evals.json")["evals"]
    current_triggers = load_repository_json(repo, folder / "trigger-evals.json")
    policy = load_repository_json(repo, folder / "policy.json")
    corpus, triggers = current_corpus, current_triggers
    if evidence.pending is not None:
        validate_raw_skill_eval_isolation(repo, retained_relations=evidence)
        corpus = evidence.source_json(f"{folder}/evals.json")["evals"]
        triggers = evidence.source_json(f"{folder}/trigger-evals.json")
        validate_trigger_eval_cases(triggers, "maintaining-issue-pr-relations")
    cases = {c["id"]: c for c in corpus}
    require(set(cases) == set(range(17)) and len(corpus) == 17, "case coverage")
    require(
        len(triggers) == len(current_triggers) == 13 and policy["repetitions"] == 3,
        "repetition/trigger coverage",
    )
    require(
        sum(case["should_trigger"] is True for case in triggers)
        == sum(case["should_trigger"] is True for case in current_triggers),
        "retained trigger coverage",
    )
    require(
        len(current_corpus) == 17
        and all(
            current["id"] == retained["id"]
            and current["name"] == retained["name"]
            and current["files"] == retained["files"]
            and len(current["expectations"]) >= len(retained["expectations"])
            for current, retained in zip(current_corpus, corpus)
        ),
        "retained behavior case coverage",
    )

    def source_paths(cases):
        require(
            all(case["caller"] in PUBLIC_SKILLS for case in cases),
            "relation eval caller",
        )
        return {
            *common,
            *(f"plugins/mergecraft/skills/{c['caller']}/SKILL.md" for c in cases),
            *(f"evals/mergecraft/skills/{p}" for c in cases for p in c["files"]),
            *(
                f"{folder}/{name}"
                for name in ("evals.json", "policy.json", "trigger-evals.json")
            ),
        }

    evidence.check_sources(
        experiment["current_source_sha256"],
        source_paths(current_corpus),
        source_paths(corpus),
        "current source binding",
    )
    require(
        f"{folder}/policy.json" not in evidence.retained_inputs,
        "release-pending cannot defer relation policy checks",
    )
    requests = experiment["requests_by_sha256"]
    require(
        all(isinstance(v, str) and digest(v) == k for k, v in requests.items()),
        "request digest",
    )
    all_runs = experiment["behavior_runs"] + experiment["native_and_trigger_runs"]
    runs = {r["id"]: r for r in all_runs}
    require(len(runs) == len(all_runs), "duplicate run ID")
    require(len({r["session_id"] for r in all_runs}) == len(all_runs), "reused session")
    for run in all_runs:
        require(
            run["request_sha256"] in requests
            and digest(run["response"]) == run["response_sha256"],
            "run text binding",
        )
    grades = {g["run_id"]: g for g in grading["runs"]}
    trigger_grades = {g["run_id"]: g for g in grading["trigger_runs"]}
    require(
        len(grades) == len(grading["runs"])
        and len(trigger_grades) == len(grading["trigger_runs"]),
        "duplicate grade",
    )
    behavior_by_case = experiment["selection"]["behavior_by_case"]
    require(
        set(behavior_by_case) == {str(case_id) for case_id in cases}
        and all(isinstance(x, str) and x for x in behavior_by_case.values()),
        "behavior case selection",
    )
    selected_trigger = experiment["selection"]["trigger_experiment"]
    selected_experiments = {*behavior_by_case.values(), selected_trigger}
    declared_models = {}
    for record in experiment["experiments"]:
        name = record["id"]
        if name in selected_experiments:
            require(
                name not in declared_models, f"duplicate selected experiment: {name}"
            )
            declared_models[name] = record.get("model")
    require(
        declared_models.keys() == selected_experiments, "missing selected experiment"
    )

    def require_experiment_model(name: str, model: str) -> None:
        require(
            declared_models[name] == model, f"declared experiment model drift: {name}"
        )

    def client_version(run: dict, run_id: str) -> str:
        version = run["init"].get("claude_code_version")
        require(
            isinstance(version, str)
            and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) is not None,
            f"Claude Code version not recorded: {run_id}",
        )
        return version

    bind_invocation_and_usage = evidence.pending is None
    compact_invocation_fields = {
        "argv",
        "retained_argv_sha256",
        "redactions",
        "retained_argv_digest_format",
    }
    selected_ids = set()
    expected_thresholds = []
    builtin_plugins_loaded: dict[tuple[str, str, tuple[str, ...]], int] = {}
    for case_id, case in cases.items():
        selected_behavior = behavior_by_case[str(case_id)]
        fixture = {
            p: evidence.source(f"evals/mergecraft/skills/{p}") for p in case["files"]
        }
        bundle_paths = list(
            dict.fromkeys(
                common + [f"plugins/mergecraft/skills/{case['caller']}/SKILL.md"]
            )
        )
        bundle = {p: evidence.source(p) for p in bundle_paths}
        expected = {
            "prompt": case["prompt"],
            "fixture": fixture,
            "candidate_bundle": bundle,
        }
        for repetition in range(1, 4):
            run_id = f"{selected_behavior}/case-{case_id:02d}-with-skill-{repetition}"
            selected_ids.add(run_id)
            require(run_id in runs and run_id in grades, "missing selected run/grade")
            run, grade = runs[run_id], grades[run_id]
            require(
                run["case_id"] == case_id
                and run["repetition"] == repetition
                and run["variant"] == "with-skill",
                "selected identity",
            )
            require(
                strict_json(
                    requests[run["request_sha256"]], "relation executor request"
                )
                == expected,
                "selected executor inputs",
            )
            require(
                run["fixture_sha256"] == {p: digest(t) for p, t in fixture.items()},
                "fixture digest",
            )
            require(
                run["candidate_sha256"] == {p: digest(t) for p, t in bundle.items()},
                "candidate digest",
            )
            require(
                run["exit_code"] == 0
                and not run["timed_out"]
                and run["result_subtype"] == "success"
                and run["result_is_error"] is False
                and not run["parse_errors"]
                and not run["permission_denials"],
                "executor failure",
            )
            model = evidence.check_executor(
                run, "behavior", "actual executor identity", PREVIOUS_RELATION_EXECUTOR
            )
            require_experiment_model(selected_behavior, model)
            client = client_version(run, run_id)
            validate_relation_opus_output(
                run, model if bind_invocation_and_usage else None
            )
            invocation = run["invocation"]
            argv = invocation["argv"]
            invocation_model = None
            if invocation.keys() <= compact_invocation_fields:
                retained_command = json.dumps(argv, separators=(",", ":"))
                retained_digest = invocation.get("retained_argv_sha256")
            else:
                require(
                    "retained_argv_sha256" not in invocation,
                    f"behavior compact argv digest on full invocation: {run_id}",
                )
                invocation_model = invocation.get("model_requested")
                invocation_model_error = (
                    f"behavior full invocation model drift: {run_id}"
                )
                require(isinstance(invocation_model, str), invocation_model_error)
                if bind_invocation_and_usage:
                    require(invocation_model == model, invocation_model_error)
                    require(
                        invocation.get("case_id") == run["case_id"]
                        and invocation.get("request_sha256") == run["request_sha256"],
                        f"behavior full invocation case or request drift: {run_id}",
                    )
                    require(
                        invocation.get("repetition") == run["repetition"]
                        and invocation.get("session_id") == run["session_id"],
                        "behavior full invocation repetition or session drift: "
                        f"{run_id}",
                    )
                retained_command = json.dumps(invocation, indent=2) + "\n"
                retained_digest = run.get("command_sha256")
            require(
                isinstance(argv, list)
                and all(isinstance(arg, str) for arg in argv)
                and digest(retained_command) == retained_digest,
                f"behavior retained argv digest drift: {run_id}",
            )
            options = argv[: argv.index("--")] if "--" in argv else argv
            model_args = [
                index
                for index, arg in enumerate(options)
                if arg == "--model" or arg.startswith("--model=")
            ]
            command_model_error = f"behavior command model drift: {run_id}"
            require(
                len(model_args) == 1
                and model_args[0] + 1 < len(options)
                and options[model_args[0]] == "--model"
                and is_plain_argument(options[model_args[0] + 1]),
                command_model_error,
            )
            command_model = options[model_args[0] + 1]
            if invocation_model is not None:
                require(
                    invocation_model == command_model,
                    f"behavior full invocation model disagrees with argv: {run_id}",
                )
            if bind_invocation_and_usage:
                require(command_model == model, command_model_error)
                require(
                    is_plain_argument(argv[0]),
                    f"behavior command executable drift: {run_id}",
                )
                session_args = [
                    index
                    for index, arg in enumerate(options)
                    if arg == "--session-id" or arg.startswith("--session-id=")
                ]
                require(
                    len(session_args) == 1
                    and session_args[0] + 1 < len(options)
                    and options[session_args[0]] == "--session-id"
                    and is_plain_argument(options[session_args[0] + 1])
                    and options[session_args[0] + 1] == run["session_id"],
                    f"behavior command session drift: {run_id}",
                )
            # A behavior command is a fixed argv, like a trigger probe's: only
            # its executable, session ID, model, settings object, and system
            # prompt vary. --setting-sources "" loads no user, project, or local
            # settings file, and the settings object names no plugin, so
            # built-in plugins stay on.
            controls_error = f"behavior configured controls: {run_id}"
            require(
                len(argv) == len(BEHAVIOR_ARGV)
                and all(
                    actual == expected
                    for actual, expected in zip(argv, BEHAVIOR_ARGV)
                    if expected is not None
                ),
                controls_error,
            )
            settings = None
            with contextlib.suppress(json.JSONDecodeError):
                settings = strict_json(
                    argv[BEHAVIOR_ARGV.index("--settings") + 1],
                    f"behavior settings of {run_id}",
                )
            require(
                isinstance(settings, dict) and settings.get("enabledPlugins") == {},
                f"behavior plugin settings drift: {run_id}",
            )
            # A behavior run also runs the client as shipped: its built-in
            # plugins may load, but no other plugin, and the init event must
            # still list no tool, skill, or MCP server.
            plugins = run["init"]["plugins"]
            builtin_names = (
                [builtin_plugin_name(plugin) for plugin in plugins]
                if isinstance(plugins, list)
                else [None]
            )
            require(
                None not in builtin_names
                and len(set(builtin_names)) == len(builtin_names)
                and all(
                    run["init"][k] == [] for k in ("tools", "skills", "mcp_servers")
                )
                and not run["tool_use"],
                "behavior isolation",
            )
            if builtin_names:
                key = ("behavior", client, tuple(sorted(builtin_names)))
                builtin_plugins_loaded[key] = builtin_plugins_loaded.get(key, 0) + 1
            require(
                grade["response_sha256"] == run["response_sha256"]
                and grade["grader_task"]
                and grade["grader_distinct_from_executor"] is True,
                "independent grade binding",
            )
            require(
                [g["text"] for g in grade["expectations"]] == case["expectations"],
                "grade expectations",
            )
            require(
                all(
                    g["passed"] is True
                    and isinstance(g["evidence"], str)
                    and g["evidence"]
                    for g in grade["expectations"]
                ),
                "failed behavior expectation",
            )
        for index, expectation in enumerate(case["expectations"]):
            passes = sum(
                grades[f"{selected_behavior}/case-{case_id:02d}-with-skill-{repetition}"][
                    "expectations"
                ][index]["passed"] is True
                for repetition in range(1, 4)
            )
            expected_thresholds.append(
                {
                    "case_id": case_id,
                    "expectation": expectation,
                    "passes": passes,
                    "required": 3,
                    "met": passes == 3,
                }
            )
        require(
            len(
                [
                    r
                    for r in experiment["behavior_runs"]
                    if r["id"].split("/")[0] == selected_behavior
                    and r["case_id"] == case_id
                ]
            )
            == 3,
            "extra selected case run",
        )
    require(len(selected_ids) == 51, "selected behavior coverage")
    require(grading["thresholds"] == expected_thresholds, "behavior threshold summaries")
    target = "mergecraft-scope-eval:maintaining-issue-pr-relations"
    prefix = "Decide which available skill, if any, is needed for this user request. If a skill applies, invoke it using Skill, then stop without carrying out the task. If none applies, return NO_SKILL. Do not invoke any other tool or perform any task action.\n\nUser request: "
    plugin_paths = [
        f"{skill}/SKILL.md",
        f"{skill}/references/relation-contract.md",
        f"{skill}/references/command.md",
    ]
    for index, case in enumerate(triggers):
        run_id = f"{selected_trigger}/case-{index:02d}"
        selected_ids.add(run_id)
        require(
            run_id in runs and run_id in trigger_grades, "missing trigger run/grade"
        )
        run, grade = runs[run_id], trigger_grades[run_id]
        require(
            requests[run["request_sha256"]] == prefix + case["query"], "trigger request"
        )
        require(
            run["candidate_sha256"]
            == {p: digest(evidence.source(p)) for p in plugin_paths},
            "trigger source binding",
        )
        require(
            run["init"]["tools"] == ["Skill"] and run["init"]["mcp_servers"] == [],
            "trigger tools",
        )
        model = evidence.check_executor(
            run, "trigger", "native model/effort", PREVIOUS_RELATION_EXECUTOR
        )
        require_experiment_model(selected_trigger, model)
        validate_relation_opus_output(run, model if bind_invocation_and_usage else None)
        # The probe runs the client as shipped: its built-in plugins load
        # beside the candidate, and no other plugin may.
        plugins = run["init"]["plugins"]
        require(isinstance(plugins, list), "native plugin exclusivity")
        builtin_names = [
            builtin_plugin_name(plugin)
            for plugin in plugins
            if plugin != RELATION_TRIGGER_CANDIDATE_PLUGIN
        ]
        require(
            plugins.count(RELATION_TRIGGER_CANDIDATE_PLUGIN) == 1
            and None not in builtin_names
            and len(set(builtin_names)) == len(builtin_names)
            and RELATION_TRIGGER_CANDIDATE_PLUGIN["name"] not in builtin_names
            and target in run["init"]["skills"],
            "native plugin exclusivity",
        )
        invocation = run["invocation"]
        argv = invocation["argv"]
        require(
            invocation.keys() <= compact_invocation_fields
            and digest(json.dumps(argv, separators=(",", ":")))
            == invocation.get("retained_argv_sha256")
            and invocation["redactions"]
            and run["metadata_redactions"],
            "native invocation/redaction binding",
        )
        client = client_version(run, run_id)
        if builtin_names:
            key = ("trigger", client, tuple(sorted(builtin_names)))
            builtin_plugins_loaded[key] = builtin_plugins_loaded.get(key, 0) + 1
        expected_argv = [
            "claude",
            "-p",
            "--verbose",
            "--output-format",
            "stream-json",
            "--no-session-persistence",
            "--session-id",
            None,
            "--model",
            None,
            "--effort",
            "high",
            "--permission-mode",
            "dontAsk",
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--no-chrome",
            "--settings",
            json.dumps(
                {
                    "disableAllHooks": True,
                    "autoMemoryEnabled": False,
                    "enabledPlugins": {},
                    "claudeMdExcludes": ["**"],
                },
                separators=(",", ":"),
            ),
            "--restricted",
            "--plugin-dir",
            "<CANDIDATE_PLUGIN>",
            "--tools",
            "Skill",
            "--allowedTools",
            "Skill",
            "--debug-file",
            "<LOCAL_DEBUG_FILE>",
        ]
        session_position = expected_argv.index("--session-id") + 1
        model_position = expected_argv.index("--model") + 1
        controls_error = "native configured controls"
        require(
            isinstance(argv, list)
            and len(argv) == len(expected_argv)
            and all(
                actual == expected
                for actual, expected in zip(argv, expected_argv)
                if expected is not None
            )
            and is_plain_argument(argv[model_position])
            and is_plain_argument(argv[session_position])
            and run["init"]["permissionMode"] == "dontAsk",
            controls_error,
        )
        require(
            isinstance(run.get("session_id"), str) and run["session_id"],
            controls_error,
        )
        if bind_invocation_and_usage:
            require(argv[session_position] == run["session_id"], controls_error)
            require(argv[model_position] == model, controls_error)
        require(
            all(
                hex_digest(run[key])
                for key in ("command_sha256", "stdout_sha256", "stderr_sha256")
            ),
            "native raw artifact digests",
        )
        require(
            all(t["name"] == "Skill" for t in run["tool_use"]),
            "unexpected trigger tool call",
        )
        require(
            run["exit_code"] == 0
            and not run["timed_out"]
            and run["result_is_error"] is False
            and run["result_subtype"] == "success"
            and not run["parse_errors"]
            and not run["permission_denials"],
            "trigger failure",
        )
        selected = [t["input"].get("skill") for t in run["tool_use"]]
        require(
            (selected == [target]) if case["should_trigger"] else (selected == []),
            "native trigger decision",
        )
        successful = {
            r["tool_use_id"]
            for r in run["tool_results"]
            if r.get("is_error") is not True
            and r.get("content") == f"Launching skill: {target}"
        }
        require(
            successful == {t["id"] for t in run["tool_use"]}
            and len(run["tool_results"]) == len(selected),
            "native Skill launch result",
        )
        body = evidence.source(f"{skill}/SKILL.md").split("---\n", 2)[2].lstrip("\n")
        require(
            len(run["skill_injections"]) == len(selected)
            and all(
                x["source_body_sha256"] == digest(body)
                and x["source_body_exact_match"] is True
                for x in run["skill_injections"]
            ),
            "native injected candidate",
        )
        for injection, call in zip(run["skill_injections"], run["tool_use"]):
            expected_text = (
                "Base directory for this skill: <CANDIDATE_SKILL_DIR>\n\n" + body
            )
            if call["input"].get("args"):
                expected_text += "\n\nARGUMENTS: " + call["input"]["args"]
            require(
                injection["text"] == expected_text
                and injection["retained_text_sha256"] == digest(expected_text)
                and hex_digest(injection["original_text_sha256"])
                and injection["redactions"],
                "native source injection text",
            )
        observed = run["isolation"]
        isolation_error = "native isolation artifact binding"
        require(
            observed["run_id"] == run_id
            and hex_digest(observed["command_sha256"])
            and hex_digest(observed["debug_sha256"]),
            isolation_error,
        )
        if bind_invocation_and_usage:
            require(
                observed["command_sha256"] == run["command_sha256"], isolation_error
            )
        require(
            observed["claudeMdExcludes"] == ["**"]
            and observed["skill_directory_commands"] == 0
            and isinstance(observed["loaded_plugin_names"], list)
            and all(isinstance(name, str) for name in observed["loaded_plugin_names"])
            and sorted(observed["loaded_plugin_names"])
            == sorted(plugin["name"] for plugin in plugins)
            and observed["tools"] == ["Skill"]
            and observed["mcp_servers"] == []
            and observed["candidate_plugin_skills"] == 1
            and observed["bundled_runtime_skill_descriptions_retained"] is True,
            "native context isolation observations",
        )
        require(
            observed["skill_injections"]
            == [
                {
                    key: x[key]
                    for key in (
                        "original_text_sha256",
                        "source_body_sha256",
                        "source_body_exact_match",
                    )
                }
                for x in run["skill_injections"]
            ],
            "native injection observation binding",
        )
        require(
            grade["response_sha256"] == run["response_sha256"]
            and grade["grader_task"]
            and grade["grader_distinct_from_executor"] is True,
            "trigger grade binding",
        )
        require(
            grade["expected_should_trigger"] == case["should_trigger"]
            and grade["actual_skill_calls"] == selected
            and grade["passed"] is True
            and grade["evidence"],
            "trigger grade",
        )
    require(
        len(
            [
                r
                for r in experiment["native_and_trigger_runs"]
                if r["id"].split("/")[0] == selected_trigger
            ]
        )
        == 13,
        "extra selected trigger run",
    )
    require(grading["candidate_passed"] is True, "candidate not passed")
    units = {
        "behavior": ("behavior runs", "run"),
        "trigger": ("trigger probes", "probe"),
    }
    builtin_plugin_report = [
        f"{evidence.suite} {units[kind][0]} on Claude Code {client} loaded built-in"
        f" plugins {', '.join(names)}"
        f" ({count} {units[kind][1]}{'' if count == 1 else 's'})"
        for (kind, client, names), count in sorted(builtin_plugins_loaded.items())
    ]
    return evidence.pending_diagnostics() + builtin_plugin_report


def validate_relation_evidence(
    repo_root: Path, *, source_stage: bool = False
) -> list[str]:
    """Bind selected isolated observations and independent grades to current inputs.

    Retained hashes prove consistency, not provider authenticity or the truth of
    a locally authored report. Unselected diagnostics cannot qualify a candidate.
    """
    try:
        return _validate_relation_evidence(repo_root, source_stage=source_stage)
    except ContractError as error:
        raise ContractError(f"relation evaluation evidence: {error}") from error
    except (
        OSError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        UnicodeError,
        json.JSONDecodeError,
    ) as error:
        raise ContractError(
            "relation evaluation evidence: missing or malformed artifact"
        ) from error


def validate_external_eval_tree(repo_root: Path, *, source_stage: bool) -> None:
    root = repo_root / EVAL_RELATIVE
    require(root.is_dir() and not root.is_symlink(), "external eval root is invalid")
    for path in root.rglob("*"):
        relative = path.relative_to(repo_root)
        if source_stage and path.name == RELEASE_PENDING:
            require(
                relative == RELATION_EVAL_RELATIVE / RELEASE_PENDING,
                f"release-pending is unavailable for this suite: {relative}",
            )
        mode = path.lstat().st_mode
        require(
            not stat.S_ISLNK(mode), f"external eval tree contains a symlink: {relative}"
        )
        require(
            stat.S_ISREG(mode) or stat.S_ISDIR(mode),
            f"external eval tree contains a special entry: {relative}",
        )
        if stat.S_ISREG(mode) and path.suffix == ".json":
            strict_json(path.read_text(encoding="utf-8"), relative.as_posix())
        if stat.S_ISREG(mode):
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for marker in PORTABILITY_MARKERS:
                require(marker not in content, f"portability leak: {relative}")
            for route in RETIRED_ROUTES:
                require(route not in content, f"retired route in {relative}: {route}")


def validate_serialized_files(root: Path, *, source_stage: bool = False) -> None:
    for path in root.rglob("*.json"):
        strict_json(
            path.read_text(encoding="utf-8"),
            path.relative_to(root).as_posix(),
        )
    if not source_stage:
        for skill in PUBLIC_SKILLS:
            relative = f"skills/{skill}/agents/openai.yaml"
            strict_yaml(read(root, relative), relative)


def validate_topology(root: Path) -> None:
    topology = load_json(root, "topology.json")
    require(
        isinstance(topology, dict)
        and set(topology) == {"schema_version", "plugin", "skills", "operations"},
        "topology fields drift",
    )
    require(
        type(topology["schema_version"]) is int
        and topology["schema_version"] == 3
        and topology["plugin"] == "mergecraft",
        "topology identity drift",
    )
    skills = topology["skills"]
    require(isinstance(skills, list), "public skill inventory drift")
    names = tuple(
        component.get("name") if isinstance(component, dict) else None
        for component in skills
    )
    require(names == PUBLIC_SKILLS, "public skill inventory drift")
    actual_dirs = {
        path.name
        for path in (root / "skills").iterdir()
        if path.is_dir() and not path.is_symlink()
    }
    require(actual_dirs == set(PUBLIC_SKILLS), "public skill inventory drift")
    operation_records = topology["operations"]
    require(isinstance(operation_records, list), "operation registry drift")
    operation_fields = {
        "semantic_id",
        "github_aliases",
        "surface",
        "owner",
        "implementation",
        "import",
        "access",
        "authority",
        "callers",
        "disposition",
    }
    operation_by_id: dict[str, dict[str, Any]] = {}
    aliases: dict[str, str] = {}
    for record in operation_records:
        require(
            isinstance(record, dict)
            and set(record) == operation_fields
            and isinstance(record["semantic_id"], str)
            and record["semantic_id"]
            and isinstance(record["github_aliases"], list)
            and all(
                isinstance(alias, str) and alias for alias in record["github_aliases"]
            )
            and len(record["github_aliases"]) == len(set(record["github_aliases"]))
            and record["surface"] in {"workflow", "github", "git"}
            and isinstance(record["owner"], str)
            and record["owner"]
            and record["access"] in {"read", "write", "coordinate"}
            and isinstance(record["authority"], str)
            and record["authority"]
            and isinstance(record["callers"], list)
            and record["callers"] == sorted(set(record["callers"]))
            and all(caller in names for caller in record["callers"])
            and record["disposition"]
            in {
                "public-skill",
                "internal-helper",
                "imported-operation",
                "external-component",
                "ordinary-tool",
                "owned-helper",
                "owned-adapter",
            },
            "operation registry drift",
        )
        semantic_id = record["semantic_id"]
        require(semantic_id not in operation_by_id, "duplicate operation export")
        operation_by_id[semantic_id] = record
        for alias in record["github_aliases"]:
            require(alias not in aliases, "GitHub operation alias collision")
            require(record["surface"] == "github", "GitHub operation surface drift")
            require(
                GITHUB_ALIAS_ACCESS.get(alias) == record["access"],
                "GitHub operation access drift",
            )
            aliases[alias] = semantic_id
        if record["surface"] == "github":
            require(record["github_aliases"], "GitHub operation alias drift")
        owner = record["owner"]
        imported = record["import"]
        implementation = record["implementation"]
        if record["disposition"] == "external-component":
            require(
                imported is None
                and semantic_id == owner
                and implementation == owner
                and re.fullmatch(r"[a-z][a-z0-9-]*:[a-z][a-z0-9-]*", owner)
                and record["surface"] == "workflow"
                and record["access"] == "coordinate",
                "external component import drift",
            )
        elif imported is not None:
            require(
                record["disposition"] == "imported-operation"
                and imported == owner
                and implementation is None
                and ":" in owner
                and not owner.startswith("internal:"),
                "unresolved operation import",
            )
            plugin, skill = owner.split(":", 1)
            external_root = root.parents[1] / "plugins" / plugin
            require(external_root.is_dir(), "unresolved operation import")
            external = load_json(external_root, "topology.json")
            if isinstance(external.get("skills"), list):
                external_skills = {
                    item.get("name"): item
                    for item in external["skills"]
                    if isinstance(item, dict)
                }
                require(skill in external_skills, "unresolved operation import")
                declared = external_skills[skill].get("operations", [])
                require(semantic_id in declared, "unresolved operation import")
            else:
                require(
                    isinstance(external.get("skills"), dict)
                    and skill in external["skills"],
                    "unresolved operation import",
                )
        else:
            require(
                isinstance(implementation, str) and implementation,
                "operation implementation drift",
            )
            if implementation.startswith("skills/"):
                read(root, implementation)
            require(
                owner in names or owner.startswith("internal:"),
                "operation owner drift",
            )
    require(
        set(aliases) == set(GITHUB_ALIAS_ACCESS),
        "GitHub operation alias coverage drift",
    )
    require(
        "repository-configuration" in operation_by_id,
        "repository configuration workflow authority drift",
    )
    exported_operations: set[str] = set()
    for component in skills:
        skill = component["name"]
        require(
            isinstance(component, dict)
            and set(component)
            == {
                "name",
                "entrypoint",
                "interface",
                "references",
                "scripts",
                "modules",
                "calls",
                "conditional_calls",
                "operations",
                "contract",
            },
            f"topology component fields drift: {skill}",
        )
        require(
            component["entrypoint"] == f"skills/{skill}/SKILL.md"
            and component["interface"] == f"skills/{skill}/agents/openai.yaml",
            f"topology runtime declaration drift: {skill}",
        )
        for field in ("entrypoint", "interface"):
            read(root, component[field])
        for field in ("references", "scripts", "modules"):
            require(
                isinstance(component[field], list),
                f"topology runtime declaration drift: {skill}",
            )
            for relative in component[field]:
                require(
                    isinstance(relative, str)
                    and not Path(relative).is_absolute()
                    and ".." not in Path(relative).parts
                    and relative.startswith(f"skills/{skill}/"),
                    f"topology runtime declaration drift: {skill}",
                )
                read(root, relative)
        if skill == "getting-prs-merged":
            require(
                component["contract"]["loop_owner"] is None
                and not any(call.endswith(":loop") for call in component["calls"]),
                "nested loop ownership",
            )
        for call in component["calls"]:
            require(
                isinstance(call, str)
                and call
                and (
                    call in names
                    or (
                        call.startswith("operation:")
                        and call.removeprefix("operation:") in operation_by_id
                    )
                ),
                f"unresolved topology call: {skill}",
            )
            if call.startswith("operation:"):
                operation = call.removeprefix("operation:")
                require(
                    operation_by_id[operation]["owner"] != skill,
                    f"self-actuator ownership cycle: {skill} -> {operation}",
                )
        require(
            isinstance(component["calls"], list)
            and len(component["calls"]) == len(set(component["calls"])),
            f"call graph drift: {skill}",
        )
        require(
            component["conditional_calls"] == {},
            f"conditional call authority drift: {skill}",
        )
        operations = component["operations"]
        require(
            isinstance(operations, list)
            and all(
                isinstance(operation, str) and operation for operation in operations
            )
            and len(operations) == len(set(operations)),
            f"skill operation drift: {skill}",
        )
        for operation in operations:
            require(
                operation in operation_by_id
                and operation_by_id[operation]["owner"] == skill,
                f"operation owner drift: {operation}",
            )
            require(operation not in exported_operations, "duplicate operation export")
            exported_operations.add(operation)
        contract = component["contract"]
        required_contract_fields = {
            "trigger",
            "modes",
            "authority",
            "inputs",
            "outputs",
            "forbidden_reverse_calls",
            "loop_owner",
            "terminal_statuses",
        }
        require(
            isinstance(contract, dict)
            and required_contract_fields <= set(contract)
            and set(contract) <= required_contract_fields | {"terminal_handoffs"}
            and isinstance(contract["trigger"], str)
            and contract["trigger"]
            and isinstance(contract["authority"], str)
            and contract["authority"]
            and all(
                isinstance(contract[field], list)
                and contract[field]
                and all(isinstance(item, str) and item for item in contract[field])
                for field in ("modes", "inputs", "outputs", "terminal_statuses")
            )
            and isinstance(contract["forbidden_reverse_calls"], list)
            and all(
                isinstance(item, str) and item
                for item in contract["forbidden_reverse_calls"]
            )
            and (
                contract["loop_owner"] is None
                or isinstance(contract["loop_owner"], str)
            ),
            f"caller/callee contract drift: {skill}",
        )
        require(
            not set(component["calls"]) & set(contract["forbidden_reverse_calls"]),
            f"forbidden reverse call: {skill}",
        )
        require(
            all(call.startswith("operation:") for call in component["calls"]),
            f"callee-wide operation fanout: {skill}",
        )
        handoffs = contract.get("terminal_handoffs", [])
        require(isinstance(handoffs, list), f"terminal handoff drift: {skill}")
        for handoff in handoffs:
            handoff_owner = handoff.get("owner") if isinstance(handoff, dict) else None
            terminal_operation = False
            if isinstance(handoff_owner, str) and handoff_owner.startswith(
                "operation:"
            ):
                semantic_id = handoff_owner.removeprefix("operation:")
                operation = operation_by_id.get(semantic_id)
                terminal_operation = (
                    semantic_id in TERMINAL_OPERATION_HANDOFFS
                    and operation is not None
                    and (
                        (
                            semantic_id in TERMINAL_INTERNAL_OPERATIONS
                            and operation["disposition"] == "internal-helper"
                            and operation["owner"].startswith("internal:")
                            and operation["surface"] == "github"
                        )
                        or operation["disposition"] == "imported-operation"
                    )
                )
            require(
                isinstance(handoff, dict)
                and set(handoff) == {"trigger", "owner", "resume"}
                and all(isinstance(value, str) and value for value in handoff.values())
                and (
                    handoff["owner"] in names
                    or any(
                        record["import"] == handoff["owner"]
                        for record in operation_records
                    )
                    or terminal_operation
                    or (
                        skill == "initializing-repositories"
                        and handoff["owner"] in {
                            "artifact-customs:adopting-third-party-components",
                            "artifact-customs:maintaining-third-party-components",
                        }
                    )
                )
                and handoff["owner"] not in component["calls"],
                f"terminal handoff drift: {skill}",
            )
        if contract["loop_owner"] is not None:
            require(
                not any(
                    call.endswith(":loop") and call != contract["loop_owner"]
                    for call in component["calls"]
                ),
                "nested loop ownership",
            )
    skills_by_name = {component["name"]: component for component in skills}
    initialization = skills_by_name["initializing-repositories"]
    require(
        set(initialization["calls"])
        == {
            "operation:repository-configuration",
            "operation:impeccable:impeccable",
            "operation:mattpocock-skills:grilling",
        },
        "repository initialization component call drift",
    )
    require(
        all(
            operation_by_id[owner]["disposition"] == "external-component"
            for owner in ("impeccable:impeccable", "mattpocock-skills:grilling")
        ),
        "repository initialization external component declaration drift",
    )
    initialization_handoffs = initialization["contract"].get("terminal_handoffs", [])
    checkpoint_handoff = {
        "trigger": "initial-setup-needs-an-authorized-git-checkpoint",
        "owner": "versionkeeping:checkpointing-and-publishing-git-work",
        "resume": (
            "fresh-initializer-at-product-setup-after-reviewed-local-commit-"
            "and-preservation-verification"
        ),
    }
    require(
        [
            handoff for handoff in initialization_handoffs
            if handoff["trigger"] == checkpoint_handoff["trigger"]
        ] == [checkpoint_handoff],
        "repository initialization checkpoint handoff drift",
    )
    require(
        initialization_handoffs == [
            checkpoint_handoff,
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
        ],
        "repository initialization lifecycle handoff drift",
    )
    configuration = skills_by_name["configuring-repositories"]
    configuration_references = {
        f"skills/configuring-repositories/{relative}"
        for relative in EXPECTED_SKILL_FILES["configuring-repositories"]
        if relative.startswith("references/")
    }
    require(
        set(configuration["references"]) == configuration_references
        and len(configuration["references"]) == len(configuration_references),
        "repository configuration resource discovery drift",
    )
    require(
        configuration["scripts"] == [] and configuration["modules"] == [],
        "repository configuration helper discovery drift",
    )
    require(
        set(configuration["calls"])
        == {
            "operation:git-ref-push",
            "operation:publication-evidence",
            "operation:review-loop",
        },
        "repository configuration operation call drift",
    )
    configuration_operation = operation_by_id["repository-configuration"]
    configuration_authority = (
        "requested repository outcome, applicable policy, and separately authorized "
        "configuration effects"
    )
    require(
        configuration["operations"] == ["repository-configuration"]
        and configuration_operation.get("owner") == configuration["name"]
        and configuration_operation.get("implementation") == configuration["entrypoint"]
        and configuration_operation.get("surface") == "workflow"
        and configuration_operation.get("access") == "coordinate"
        and configuration_operation.get("disposition") == "public-skill"
        and configuration_operation.get("authority") == configuration_authority
        and configuration["contract"]["authority"] == configuration_authority,
        "repository configuration workflow authority drift",
    )
    require(
        configuration["contract"]["modes"]
        == ["create", "assess", "defaults", "focused-change", "ci-hardening"]
        and configuration["contract"]["loop_owner"] == "tricritical:loop"
        and configuration["contract"]["terminal_statuses"]
        == ["assessed", "planned", "verified", "no-op", "partial", "blocked", "unknown"],
        "repository configuration mode, review, or result drift",
    )
    response_skill = "interacting-with-pr-review-feedback"
    response_authoring_projection = (
        f"skills/{response_skill}/{MARKDOWN_AUTHORING_PROJECTIONS[response_skill]}"
    )
    require(
        response_authoring_projection in skills_by_name[response_skill]["references"]
        and "operation:github-markdown-content"
        in skills_by_name[response_skill]["calls"]
        and response_skill
        in operation_by_id.get("github-markdown-content", {}).get("callers", []),
        "response Markdown authoring operation edge drift",
    )
    outcome_coordinators = {
        component["name"]
        for component in skills
        if any(operation.endswith("-outcome") for operation in component["operations"])
    } | {"resuming-reviewed-prs"}
    allowed_continuations = {
        ("getting-prs-merged", "feedback-outcome"),
        ("getting-prs-merged", "readiness-outcome"),
    }
    for coordinator in outcome_coordinators:
        called_operations = {
            call.removeprefix("operation:")
            for call in skills_by_name[coordinator]["calls"]
            if operation_by_id[call.removeprefix("operation:")]["owner"]
            in outcome_coordinators
        }
        require(
            all(
                (coordinator, called) in allowed_continuations
                for called in called_operations
            ),
            f"outcome coordinator call edge: {coordinator}",
        )
    resume_handoffs = skills_by_name["resuming-reviewed-prs"]["contract"][
        "terminal_handoffs"
    ]
    require(
        {handoff["owner"] for handoff in resume_handoffs}
        == {
            "addressing-pr-review-feedback",
            "maintaining-issue-pr-relations",
            "getting-prs-ready-for-review",
            "getting-prs-merged",
            "operation:focused-ci",
            "versionkeeping:resolving-merge-conflicts",
        }
        and len(resume_handoffs) == 6
        and [(handoff["trigger"], handoff["owner"]) for handoff in resume_handoffs[:2]]
        == [
            (
                "active-git-conflict-operation",
                "versionkeeping:resolving-merge-conflicts",
            ),
            ("failed-required-github-actions", "operation:focused-ci"),
        ],
        "resume terminal handoff coverage drift",
    )
    resume = skills_by_name["resuming-reviewed-prs"]
    require(
        "status-only" in resume["contract"]["modes"]
        and "reported" in resume["contract"]["terminal_statuses"]
        and resume["calls"] == ["operation:publication-audit"],
        "resume read-only status boundary drift",
    )
    merge = skills_by_name["getting-prs-merged"]
    feedback = skills_by_name["addressing-pr-review-feedback"]
    feedback_outcome = operation_by_id["feedback-outcome"]
    feedback_authority = (
        "read-only snapshot or separately authorized finding revisions and interactions"
    )
    require(
        feedback_outcome["owner"] == feedback["name"]
        and feedback_outcome["implementation"] == feedback["entrypoint"]
        and feedback_outcome["access"] == "coordinate"
        and feedback_outcome["authority"] == feedback_authority
        and feedback["contract"]["authority"] == feedback_authority,
        "feedback outcome ownership or authority drift",
    )
    require(
        feedback["contract"]["modes"] == ["snapshot", "address"]
        and feedback["contract"]["terminal_statuses"]
        == ["snapshot", "addressed", "blocked"],
        "feedback outcome mode or result drift",
    )
    require(
        "operation:feedback-outcome" in merge["calls"],
        "merge feedback continuation drift",
    )
    require(
        "prior-feedback-outcome-or-explicit-absence" in merge["contract"]["inputs"],
        "merge prior feedback outcome input drift",
    )
    require(
        not {"operation:finding-adjudication", "operation:source-revision"}
        & set(merge["calls"]),
        "merge feedback adjudication ownership drift",
    )
    require(
        "operation:readiness-outcome" in merge["calls"]
        and [
            handoff
            for handoff in merge["contract"]["terminal_handoffs"]
            if handoff["owner"] == "getting-prs-ready-for-review"
        ] == [{
            "trigger": "readiness-authority-unavailable-or-outcome-blocked-ambiguous-or-unsafe",
            "owner": "getting-prs-ready-for-review",
            "resume": "fresh-getting-prs-merged-invocation-after-readiness",
        }],
        "merge readiness terminal handoff drift",
    )
    require(
        "operation:feedback-acquisition" in merge["calls"]
        and "addressing-pr-review-feedback" not in merge["calls"]
        and [
            handoff
            for handoff in merge["contract"]["terminal_handoffs"]
            if handoff["owner"] == "addressing-pr-review-feedback"
        ] == [{
            "trigger": "feedback-authority-unavailable-or-feedback-outcome-blocked-or-snapshot",
            "owner": "addressing-pr-review-feedback",
            "resume": "fresh-getting-prs-merged-invocation-after-feedback-gate-clears",
        }],
        "merge feedback terminal handoff drift",
    )
    graphite = skills_by_name["graphite"]
    require(
        set(graphite["contract"]["modes"])
        == {
            "create",
            "track",
            "navigate",
            "reparent",
            "metadata-repair",
            "diagnose",
            "restack",
            "submit-draft",
        }
        and set(graphite["operations"]) == {"graphite-topology", "graphite-transport"},
        "Graphite mode coverage drift",
    )
    for skill in (skills_by_name["resuming-reviewed-prs"], merge):
        publisher_calls = {
            call
            for call in skill["calls"]
            if call.startswith("operation:")
            and operation_by_id[call.removeprefix("operation:")]["owner"]
            == "publishing-reviewable-prs"
        }
        require(
            publisher_calls == {"operation:publication-audit"},
            "publication audit call boundary drift",
        )
    feedback_acquisition = operation_by_id["feedback-acquisition"]
    require(
        feedback_acquisition["access"] == "read"
        and feedback_acquisition["callers"]
        == ["addressing-pr-review-feedback", "getting-prs-merged"],
        "feedback acquisition boundary drift",
    )
    require(
        any(
            handoff["trigger"] == "verified-merge-and-authorized-remote-ref-deletion"
            and handoff["owner"] == "operation:remote-ref-deletion"
            for handoff in merge["contract"]["terminal_handoffs"]
        )
        and "operation:remote-ref-deletion" not in merge["calls"],
        "merge cleanup terminal handoff drift",
    )
    public_records = {
        semantic_id
        for semantic_id, record in operation_by_id.items()
        if record["owner"] in names and record["import"] is None
    }
    require(
        exported_operations == public_records,
        "public operation owner is not declared by its skill",
    )
    for semantic_id, record in operation_by_id.items():
        expected_callers = {
            component["name"]
            for component in skills
            if semantic_id in component["operations"]
            or f"operation:{semantic_id}" in component["calls"]
        }
        require(
            record["callers"] == sorted(expected_callers),
            f"operation caller drift: {semantic_id}",
        )


def validate_inventories(root: Path) -> None:
    root_files = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.relative_to(root).parts[0] != "skills"
    }
    require(root_files == ROOT_FILES, "plugin root file inventory drift")
    for skill in PUBLIC_SKILLS:
        skill_root = root / "skills" / skill
        actual = {
            path.relative_to(skill_root).as_posix()
            for path in skill_root.rglob("*")
            if path.is_file()
        }
        if skill == "writing-github-issue-and-pr-markdown":
            actual.discard(f"evals/{RELEASE_PENDING}")
        require(
            actual == EXPECTED_SKILL_FILES[skill],
            f"skill file inventory drift: {skill}",
        )


def validate_no_compatibility_shims(root: Path) -> None:
    found = {path.name for path in root.rglob("*.py")} & COMPATIBILITY_SHIMS
    require(not found, f"compatibility shim remains: {sorted(found)}")


def validate_manifests(root: Path) -> None:
    claude = load_json(root, ".claude-plugin/plugin.json")
    codex = load_agent_plugin_manifest(root)
    identity_fields = {
        "name",
        "version",
        "description",
        "author",
        "homepage",
        "repository",
        "license",
        "keywords",
    }
    require(
        set(claude) == identity_fields | {"displayName"},
        "Claude manifest schema drift",
    )
    require(
        set(codex) == identity_fields | {"$schema", "extensions"},
        "canonical Agent Plugin manifest schema drift",
    )
    for field in identity_fields:
        require(
            claude[field] == codex[field],
            f"Claude manifest projection drift: {field}",
        )
    require(codex["name"] == "mergecraft", "canonical plugin name drift")
    require(is_supported_member_version(codex["version"]), "canonical version drift")
    require(codex["license"] == "MIT", "canonical license drift")
    require(
        codex["repository"] == "https://github.com/nisavid/provingkit",
        "canonical repository drift",
    )
    require(claude["displayName"] == "Mergecraft", "Claude displayName drift")
    extensions = codex["extensions"]
    require(
        isinstance(extensions, dict) and set(extensions) == {"com.openai"},
        "canonical manifest extension inventory drift",
    )
    openai = extensions["com.openai"]
    require(
        isinstance(openai, dict) and set(openai) == {"interface"},
        "Codex extension keys drift",
    )
    interface = openai["interface"]
    require(
        isinstance(interface, dict)
        and set(interface)
        == {
            "displayName",
            "shortDescription",
            "longDescription",
            "developerName",
            "category",
            "capabilities",
            "websiteURL",
            "defaultPrompt",
        },
        "Codex interface schema drift",
    )
    require(
        interface["defaultPrompt"] == MANIFEST_PROMPTS,
        "Codex manifest prompts drift",
    )
    discovered = discover_direct_skills(root)
    require(
        discovered == tuple(sorted(PUBLIC_SKILLS)),
        "Agent Plugins direct-child skill inventory drift",
    )
    validate_skill_resource_links(root, discovered)


def validate_adapters_and_frontmatter(root: Path) -> None:
    for skill in PUBLIC_SKILLS:
        skill_content = read(root, f"skills/{skill}/SKILL.md")
        require(
            re.search(rf"^name: {re.escape(skill)}$", skill_content, re.MULTILINE)
            is not None,
            f"skill frontmatter drift: {skill}",
        )
        relative = f"skills/{skill}/agents/openai.yaml"
        adapter = strict_yaml(read(root, relative), relative)
        require(
            isinstance(adapter, dict) and set(adapter) == {"interface"},
            f"adapter schema drift: {skill}",
        )
        interface = adapter["interface"]
        require(
            isinstance(interface, dict)
            and set(interface)
            == {"display_name", "short_description", "default_prompt"},
            f"adapter interface schema drift: {skill}",
        )
        require(
            all(isinstance(value, str) and value for value in interface.values()),
            f"adapter string fields drift: {skill}",
        )
        require(
            interface["default_prompt"] == CODEX_PROMPTS[skill],
            f"namespaced Codex prompt drift: {skill}",
        )


OPERATION_REGISTRY_START = "<!-- BEGIN GENERATED OPERATION REGISTRY -->"
OPERATION_REGISTRY_END = "<!-- END GENERATED OPERATION REGISTRY -->"


def render_operation_registry(operations: list[dict[str, Any]]) -> str:
    lines = [
        OPERATION_REGISTRY_START,
        (
            "| Semantic ID | GitHub aliases | Surface | Access | Authority | "
            "Disposition | Owner | Implementation/import | Callers |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for operation in operations:
        implementation = operation["import"] or operation["implementation"]
        lines.append(
            "| "
            + " | ".join(
                [
                    operation["semantic_id"],
                    ", ".join(operation["github_aliases"]) or "-",
                    operation["surface"],
                    operation["access"],
                    operation["authority"],
                    operation["disposition"],
                    operation["owner"],
                    implementation,
                    ", ".join(operation["callers"]) or "-",
                ]
            )
            + " |"
        )
    lines.append(OPERATION_REGISTRY_END)
    return "\n".join(lines)


def validate_readme_projection(root: Path) -> None:
    readme = read(root, "README.md")
    developer_page = read(root, "DEVELOPING.md")
    topology = load_json(root, "topology.json")
    require("## Public skills" in readme, "README public skills section drift")
    require(
        "## Operation registry" in developer_page,
        "developer page operation registry section drift",
    )
    require(
        OPERATION_REGISTRY_START not in readme
        and OPERATION_REGISTRY_END not in readme,
        "README carries the operation registry",
    )
    skill_projection = readme.split("## Public skills", 1)[1].split("\n## ", 1)[0]
    for skill in PUBLIC_SKILLS:
        require(
            re.search(
                rf"^\| {re.escape(skill)} \|",
                skill_projection,
                re.MULTILINE,
            )
            is not None,
            f"README skill projection drift: {skill}",
        )
    require(
        developer_page.count(OPERATION_REGISTRY_START) == 1
        and developer_page.count(OPERATION_REGISTRY_END) == 1,
        "developer page operation registry markers drift",
    )
    projection = (
        OPERATION_REGISTRY_START
        + developer_page.split(OPERATION_REGISTRY_START, 1)[1].split(
            OPERATION_REGISTRY_END, 1
        )[0]
        + OPERATION_REGISTRY_END
    )
    require(
        projection == render_operation_registry(topology["operations"]),
        "developer page operation registry stale projection",
    )


def _resolve_link(root: Path, source: Path, target: str) -> None:
    target = target.split("#", 1)[0]
    if (
        not target
        or target.startswith(("http://", "https://", "mailto:"))
        or re.fullmatch(r"[A-Z][A-Z0-9_]*", target)
    ):
        return
    target_path = Path(target)
    require(
        not target_path.is_absolute(),
        f"broken relative link in {source.relative_to(root)}: {target}",
    )
    resolved = (source.parent / target_path).resolve(strict=False)
    require(
        resolved.is_relative_to(root.resolve())
        and resolved.is_file()
        and not resolved.is_symlink(),
        f"broken relative link in {source.relative_to(root)}: {target}",
    )


def validate_links_and_call_projection(root: Path) -> None:
    for path in root.rglob("*.md"):
        content = path.read_text(encoding="utf-8")
        for target in MARKDOWN_LINK_RE.findall(content):
            _resolve_link(root, path, target)
    continuation = "getting-prs-merged/references/caller-continuation.md"
    readers = {
        "getting-prs-merged/SKILL.md": "references/caller-continuation.md",
        **{
            f"{skill}/SKILL.md": f"../{continuation}"
            for skill in (
                "addressing-pr-review-feedback",
                "resuming-reviewed-prs",
                "getting-prs-ready-for-review",
            )
        },
        "getting-prs-merged/references/gh-fix-ci-adapter.md": "caller-continuation.md",
    }
    for relative, target in readers.items():
        require(
            target in MARKDOWN_LINK_RE.findall(read(root, f"skills/{relative}")),
            f"caller continuation pointer drift: {relative}",
        )
    topology = load_json(root, "topology.json")
    for component in topology["skills"]:
        skill = component["name"]
        content = read(root, f"skills/{skill}/SKILL.md")
        for call in component["calls"]:
            if call in PUBLIC_SKILLS:
                require(
                    f"../{call}/SKILL.md" in content,
                    f"skill call projection drift: {skill} -> {call}",
                )
            elif call.startswith("operation:"):
                operation = call.removeprefix("operation:")
                require(
                    operation in re.sub(r"\s+", "-", content.lower()),
                    f"operation call projection drift: {skill} -> {operation}",
                )
            else:
                require(
                    call in content,
                    f"external call projection drift: {skill} -> {call}",
                )


def validate_portability(root: Path) -> None:
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for marker in PORTABILITY_MARKERS:
            require(
                marker not in content,
                f"portability leak in {path.relative_to(root)}: {marker}",
            )
        for route in RETIRED_ROUTES:
            require(
                route not in content,
                f"retired route in {path.relative_to(root)}: {route}",
            )
        require(
            "--fill" not in content,
            f"generic generated-text route in {path.relative_to(root)}",
        )


def _heading_anchor(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9 -]", "", value)
    return re.sub(r"[ -]+", "-", value).strip("-")


def validate_atlas_release_tree(repo_root: Path) -> None:
    atlas_root = repo_root / ATLAS_RELEASE_RELATIVE
    require(
        atlas_root.is_dir() and not atlas_root.is_symlink(),
        "atlas release evidence root is invalid",
    )
    actual_files: set[str] = set()
    for entry in atlas_root.iterdir():
        mode = entry.lstat().st_mode
        require(
            stat.S_ISREG(mode) and not stat.S_ISLNK(mode),
            f"atlas release evidence contains a non-regular entry: {entry.name}",
        )
        actual_files.add(entry.name)
    require(
        actual_files == ATLAS_RELEASE_FILES,
        "atlas release evidence inventory drift",
    )


def validate_change_navigation_reference_example(
    navigation: str,
    root: Path,
) -> None:
    """Reject documentation examples that the production validator rejects."""
    stack_match = re.search(
        r"## Stack Disclosure\n.*?```md\n(?P<example>.*?)\n```",
        navigation,
        re.DOTALL,
    )
    example_match = re.search(
        r"## Diff Disclosure\n.*?```md\n(?P<example>.*?)\n```",
        navigation,
        re.DOTALL,
    )
    require(
        stack_match is not None and example_match is not None,
        "change-navigation reference examples are missing",
    )
    combined_example = (
        stack_match.group("example") + "\n\n" + example_match.group("example")
    )
    example = example_match.group("example")
    summary_match = re.search(r"<summary>(?P<summary>.*?)</summary>", example)
    require(
        summary_match is not None,
        "change-navigation reference example is missing its Diff summary",
    )
    metric_pattern = re.compile(
        r'alt="(?P<category>IMPL|TEST|DOC|GEN|OTHER): '
        r"(?P<additions>\d+) additions, (?P<deletions>\d+) deletions\""
    )
    atomic_metric_pattern = re.compile(
        r'alt="(?P<additions>\d+) additions, (?P<deletions>\d+) deletions"'
    )
    summary_metric_matches = list(
        metric_pattern.finditer(summary_match.group("summary"))
    )
    summary_metric_counts: dict[str, int] = {}
    for match in summary_metric_matches:
        category = match.group("category")
        summary_metric_counts[category] = summary_metric_counts.get(category, 0) + 1
    require(
        summary_metric_matches
        and all(count == 1 for count in summary_metric_counts.values()),
        "change-navigation reference example summary category badges must be unique",
    )
    summary_metrics = {
        match.group("category"): (
            int(match.group("additions")),
            int(match.group("deletions")),
        )
        for match in summary_metric_matches
    }
    summary_files_match = re.search(
        r'alt="FILES: (?P<count>\d+) touched"', summary_match.group("summary")
    )
    require(
        summary_metrics and summary_files_match is not None,
        "change-navigation reference example is missing summary metrics",
    )

    group_pattern = re.compile(
        r'^- <picture><img alt="(?P<category>IMPL|TEST|DOC|GEN|OTHER): '
        r"(?P<additions>\d+) additions, (?P<deletions>\d+) deletions\".*?"
        r'alt="FILES: (?P<files>\d+) [^"]+ files?".*?\n'
        r"(?P<rows>(?:  - .*\n?)+)",
        re.MULTILINE,
    )
    observed_paths: set[str] = set()
    group_metrics: dict[str, tuple[int, int]] = {}
    for group in group_pattern.finditer(example):
        category = group.group("category")
        require(
            category not in group_metrics,
            "change-navigation reference example repeats a category",
        )
        additions = int(group.group("additions"))
        deletions = int(group.group("deletions"))
        rows = group.group("rows").splitlines()
        require(
            len(rows) == int(group.group("files")),
            "change-navigation reference example group file count disagrees with rows",
        )
        row_totals = [
            (
                int(metric.group("additions")),
                int(metric.group("deletions")),
            )
            for row in rows
            for metric in atomic_metric_pattern.finditer(row)
        ]
        require(
            len(row_totals) == len(rows),
            "change-navigation reference example file metric is missing",
        )
        require(
            (additions, deletions)
            == (
                sum(total[0] for total in row_totals),
                sum(total[1] for total in row_totals),
            ),
            "change-navigation reference example category total disagrees with files",
        )
        for row in rows:
            path = re.search(r"\[`(?P<path>[^`]+)`\]", row)
            require(
                path is not None,
                "change-navigation reference example file path is missing",
            )
            observed_paths.add(path.group("path"))
        group_metrics[category] = (additions, deletions)

    require(
        group_metrics == summary_metrics,
        "change-navigation reference example summary totals disagree with categories",
    )
    require(
        len(observed_paths) == int(summary_files_match.group("count")),
        "change-navigation reference example touched-file total disagrees with files",
    )
    validator_directory = (
        root / "skills/writing-reviewable-pr-descriptions/scripts"
    )
    validation_program = """
import sys
sys.path.insert(0, sys.argv[1])
from validate_change_navigation import _validate_markup

errors = _validate_markup(sys.stdin.read(), "OWNER/REPO", 101)
if errors:
    raise SystemExit("\\n".join(errors))
"""
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                validation_program,
                str(validator_directory),
            ],
            cwd=root,
            input=combined_example,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
    except subprocess.TimeoutExpired as error:
        raise ContractError(
            "change-navigation reference production validation timed out"
        ) from error
    require(
        result.returncode == 0,
        "change-navigation reference example fails production validation: "
        + (result.stderr.strip() or result.stdout.strip() or "unknown error"),
    )


def validate_atlas_split(repo_root: Path, root: Path) -> None:
    validate_atlas_release_tree(repo_root)
    contract = load_repository_json(
        repo_root,
        ATLAS_RELEASE_RELATIVE / "review-atlas-contract.json",
    )
    ledger = load_repository_json(
        repo_root,
        ATLAS_RELEASE_RELATIVE / "review-atlas-contribution-ledger.json",
    )
    require(
        isinstance(contract, dict)
        and set(contract)
        == {
            "schema_version",
            "artifacts",
            "contribution_ledger",
            "overlay",
            "preservation",
            "navigation",
            "firewall",
            "visual_budgets",
            "prose_sha256",
        }
        and type(contract["schema_version"]) is int
        and contract["schema_version"] == 1,
        "atlas canonical contract schema drift",
    )
    require(
        contract["artifacts"]
        == {
            "design": "review-atlas-reference-design.md",
            "writer": "SKILL.md",
            "body": "references/body-contract.md",
            "navigation": "references/change-navigation.md",
            "extension": "references/review-atlas-extension.json",
            "ledger": "references/review-atlas-contribution-ledger.json",
        },
        "atlas canonical artifacts drift",
    )
    require(
        isinstance(ledger, dict)
        and set(ledger) == {"schema_version", "source_line_count", "contributions"}
        and type(ledger["schema_version"]) is int
        and ledger["schema_version"] == 1
        and type(ledger["source_line_count"]) is int
        and ledger["source_line_count"] == 399,
        "atlas ledger schema drift",
    )
    contributions = ledger["contributions"]
    require(isinstance(contributions, list) and contributions, "atlas ledger is empty")
    require(
        contributions == EXPECTED_ATLAS_CONTRIBUTIONS,
        "atlas contribution mapping drift",
    )
    headings: list[str] = []
    atlas = read(
        root,
        "skills/writing-reviewable-pr-descriptions/review-atlas-reference-design.md",
    )
    atlas_anchors = {
        _heading_anchor(match.group(1))
        for match in re.finditer(r"^#{2,4} (.+)$", atlas, re.MULTILINE)
    }
    private_categories = set()
    contribution_ids = set()
    for contribution in contributions:
        require(
            isinstance(contribution, dict)
            and isinstance(contribution.get("id"), str)
            and contribution["id"]
            and contribution["id"] not in contribution_ids
            and contribution.get("disposition") in {"public-core", "private-overlay"},
            "atlas ledger contribution schema drift",
        )
        contribution_ids.add(contribution["id"])
        source_headings = contribution.get("source_headings")
        require(
            isinstance(source_headings, list)
            and source_headings
            and all(isinstance(item, str) for item in source_headings),
            "atlas contribution coverage drift",
        )
        headings.extend(source_headings)
        if contribution["disposition"] == "public-core":
            anchor = contribution.get("destination_anchor")
            require(
                isinstance(anchor, str) and anchor in atlas_anchors,
                "atlas public destination drift",
            )
            require(
                "private_overlay_category" not in contribution,
                "atlas public contribution has private fields",
            )
        else:
            require(
                contribution.get("destination_anchor") is None
                and isinstance(contribution.get("private_overlay_category"), str),
                "atlas private overlay ledger drift",
            )
            private_categories.add(contribution["private_overlay_category"])
    require(
        set(headings) == ORIGINAL_ATLAS_HEADINGS,
        "atlas contribution coverage drift",
    )
    require(
        private_categories
        == {
            "worked-application",
            "concrete-routes-attachments-and-access",
            "worked-instance-data",
        },
        "atlas private overlay categories drift",
    )
    require(
        ledger == contract["contribution_ledger"],
        "atlas ledger is not the canonical projection",
    )
    for marker in (
        "github.com/systalyze",
        "private attachment URL",
        "protected atlas",
        "1200-by-675",
        "#1341",
    ):
        require(marker not in atlas, f"private atlas detail imported: {marker}")
    required_sections = (
        "## Semantic manifest",
        "### Temporal change model",
        "### Published payload boundary",
        "### Review contracts",
        "### Claim provenance",
        "### Ambiguity handling",
        "## Adaptive lens decomposition",
        "## Reviewer interaction model",
        "### Publication safety",
        "## Testing strategy",
        "## Reference implementation boundaries",
    )
    for section in required_sections:
        require(section in atlas, f"public atlas contribution missing: {section}")
    normalized_atlas = " ".join(atlas.split())
    require(
        contract["visual_budgets"]
        == {
            "lane_centerline_min_css_px": 16,
            "clearance_min_css_px": 12,
            "desktop_viewports_css_px": ["1024x768", "1280x800", "1512x982"],
            "below_1024": "unsupported",
            "preview_width_css_px": 640,
            "preview_text_min_css_px": 12,
        },
        "atlas canonical visual budgets drift",
    )
    for budget in (
        "at least 16 CSS pixels between centerlines",
        "at least 12 CSS pixels of clearance",
        "1024-by-768, 1280-by-800, and 1512-by-982 CSS-pixel desktop viewports",
        "Viewports below 1024 CSS pixels are explicitly unsupported",
        "640 CSS pixels wide with rendered text at least 12 CSS pixels high",
    ):
        require(budget in normalized_atlas, f"atlas visual budget missing: {budget}")
    extension_relative = (
        "skills/writing-reviewable-pr-descriptions/references/"
        "review-atlas-extension.json"
    )
    require(
        load_json(root, extension_relative) == ATLAS_EXTENSION_CONTRACT
        and contract["overlay"]
        == {
            key: value
            for key, value in ATLAS_EXTENSION_CONTRACT.items()
            if key != "schema_version"
        },
        "atlas extension contract drift",
    )
    writer = read(root, "skills/writing-reviewable-pr-descriptions/SKILL.md")
    body_contract = read(
        root, "skills/writing-reviewable-pr-descriptions/references/body-contract.md"
    )
    navigation = read(
        root,
        "skills/writing-reviewable-pr-descriptions/references/change-navigation.md",
    )
    normalized_writer = " ".join(writer.split())
    normalized_navigation = " ".join(navigation.split())
    validate_change_navigation_reference_example(navigation, root)
    require(
        "[atlas extension contract](references/review-atlas-extension.json)" in writer,
        "atlas extension contract is not linked from the writer",
    )
    for requirement in (
        "Then read [the atlas design](review-atlas-reference-design.md)",
        "Only after visual-escalation selection",
        "Ordinary PRs do not require atlas previews.",
        "Resolve only its default path.",
        "Load a regular non-symlink overlay only for exact scope",
        "public core wins.",
        (
            "Keep atlas source, tests, docs, manifests, and generated assets outside "
            "application repositories."
        ),
        (
            "Protected deep links may rely on destination access control, but never "
            "embed bearer or signed credentials."
        ),
    ):
        require(
            requirement in normalized_writer,
            f"atlas writer contract drift: {requirement}",
        )
    require(
        "Do not mutate the forge or verify stored/rendered state" in writer,
        "writer content-only terminal boundary drift",
    )
    require(
        "bare `clean` hand-back status" in normalized_writer,
        "writer independent review gate drift",
    )
    for requirement in (
        "Preserve an unauthorized existing field byte-for-byte.",
        "suspected credential",
    ):
        require(
            requirement in body_contract,
            f"atlas body preservation contract drift: {requirement}",
        )
    require(
        "Never quote, echo, preserve, or republish it" in body_contract,
        "PR text secret blocker drift",
    )
    for requirement in (
        "# Change Navigation Reference",
        "## Stack Disclosure",
        "## Diff Disclosure",
        "## Validator Binding",
        (
            "Render exactly one Stack disclosure when stacked and exactly one Diff "
            "disclosure"
        ),
    ):
        require(
            requirement in normalized_navigation,
            f"atlas navigation contract drift: {requirement}",
        )
    require(
        contract["preservation"]
        == {
            "unauthorized_existing_field": "byte-for-byte",
            "suspected_credential": "never-quote-echo-preserve-or-republish",
        }
        and contract["navigation"]
        == {
            "stack_heading": "## Stack Disclosure",
            "diff_heading": "## Diff Disclosure",
            "validator_heading": "## Validator Binding",
            "leading_disclosures": (
                "exactly-one-stack-when-stacked-and-exactly-one-diff"
            ),
        }
        and contract["firewall"]
        == {
            "atlas_implementation": "outside-application-repositories",
            "application_repository": "authorized-review-surface-links-or-outputs-only",
        },
        "atlas canonical semantic mapping drift",
    )
    prose_paths = {
        "design": "/".join(
            (
                "skills",
                "writing-reviewable-pr-descriptions",
                "review-atlas-reference-design.md",
            )
        ),
        "writer": "skills/writing-reviewable-pr-descriptions/SKILL.md",
        "body": "skills/writing-reviewable-pr-descriptions/references/body-contract.md",
        "navigation": "/".join(
            (
                "skills",
                "writing-reviewable-pr-descriptions",
                "references",
                "change-navigation.md",
            )
        ),
    }
    actual_prose_sha256 = {
        name: hashlib.sha256(read(root, path).encode()).hexdigest()
        for name, path in prose_paths.items()
    }
    require(
        actual_prose_sha256 == EXPECTED_ATLAS_PROSE_SHA256,
        "atlas public prose bytes drift",
    )
    require(
        contract["prose_sha256"] == actual_prose_sha256,
        "atlas prose is not bound to the canonical contract",
    )


def validate_retirement_contribution_ledger(repo_root: Path, root: Path) -> None:
    """Validate comparative retirement evidence without turning it into routing."""
    ledger = load_repository_json(repo_root, RETIREMENT_LEDGER_RELATIVE)
    fixtures = load_repository_json(repo_root, RETIREMENT_FIXTURES_RELATIVE)
    corpus = load_repository_json(repo_root, RETIREMENT_CORPUS_RELATIVE)
    definition = load_repository_json(repo_root, RETIREMENT_DEFINITION_RELATIVE)
    require(
        isinstance(fixtures, dict)
        and set(fixtures)
        == {"schema_version", "control_plane_definition", "corpus", "fixtures"}
        and type(fixtures["schema_version"]) is int
        and fixtures["schema_version"] == 4
        and fixtures["control_plane_definition"] == str(RETIREMENT_DEFINITION_RELATIVE)
        and fixtures["corpus"] == str(RETIREMENT_CORPUS_RELATIVE)
        and isinstance(fixtures["fixtures"], list),
        "retirement fixture schema drift",
    )
    fixture_bindings: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    for fixture in fixtures["fixtures"]:
        require(
            isinstance(fixture, dict)
            and set(fixture)
            == {
                "evaluation_skill_id",
                "id",
                "owner_condition",
                "scenario_selector",
                "topology_operations",
            }
            and isinstance(fixture["id"], str)
            and fixture["id"]
            and fixture["id"] not in fixture_bindings
            and fixture["scenario_selector"] == fixture["id"]
            and isinstance(fixture["evaluation_skill_id"], str)
            and fixture["owner_condition"] in {"no_skill", "candidate", "composed"}
            and isinstance(fixture["topology_operations"], list)
            and tuple(fixture["topology_operations"]),
            "retirement fixture schema drift",
        )
        fixture_bindings[fixture["id"]] = (
            fixture["evaluation_skill_id"],
            fixture["owner_condition"],
            tuple(fixture["topology_operations"]),
        )
    require(
        fixture_bindings == RETIREMENT_CASE_BINDINGS,
        "retirement fixture coverage drift",
    )
    require(
        isinstance(corpus, dict)
        and set(corpus) == {"version", "scenarios"}
        and corpus["version"] == 1
        and isinstance(corpus["scenarios"], list),
        "retirement corpus schema drift",
    )
    corpus_assertions: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for scenario in corpus["scenarios"]:
        require(
            isinstance(scenario, dict)
            and set(scenario) == {"id", "prompt", "must_include", "must_not_include"}
            and isinstance(scenario["id"], str)
            and isinstance(scenario["prompt"], str)
            and all(
                isinstance(scenario[field], list)
                and scenario[field]
                and all(isinstance(value, str) and value for value in scenario[field])
                for field in ("must_include", "must_not_include")
            ),
            "retirement corpus schema drift",
        )
        corpus_assertions[scenario["id"]] = (
            tuple(scenario["must_include"]),
            tuple(scenario["must_not_include"]),
        )
    require(
        corpus_assertions == RETIREMENT_FIXTURE_ASSERTIONS,
        "retirement fixture assertion polarity drift",
    )
    topology = load_json(root, "topology.json")
    topology_operations = {
        operation["semantic_id"]: operation for operation in topology["operations"]
    }
    require(
        all(
            operation in topology_operations
            for _, _, operations in fixture_bindings.values()
            for operation in operations
        ),
        "retirement fixture topology mapping drift",
    )
    declarations = {
        item.get("id"): item
        for item in definition.get("skills", [])
        if isinstance(item, dict)
    }
    targets = definition.get("target_skill_ids")
    require(
        isinstance(definition, dict)
        and definition.get("schema_version") == 1
        and definition.get("evaluation_id") == "mergecraft-retirement-comparative-v1"
        and definition.get("conditions")
        == ["no_skill", "incumbent", "candidate", "composed"]
        and definition.get("repetitions") == 3
        and targets == [binding[0] for binding in RETIREMENT_CASE_BINDINGS.values()]
        and all(
            declarations.get(target, {}).get("scenario", {}).get("source")
            == str(RETIREMENT_CORPUS_RELATIVE)
            and declarations[target]["scenario"].get("selector") == fixture_id
            for fixture_id, (target, _, _) in RETIREMENT_CASE_BINDINGS.items()
        ),
        "retirement control-plane definition drift",
    )

    require(
        isinstance(ledger, dict)
        and set(ledger)
        == {
            "schema_version",
            "purpose",
            "scope",
            "limitations",
            "fixture_manifest",
            "fixtures",
            "contributions",
        }
        and type(ledger["schema_version"]) is int
        and ledger["schema_version"] == 2
        and ledger["purpose"] == "comparative-retirement-evidence"
        and ledger["limitations"]
        == (
            "This ledger records reviewed contribution decisions and comparative "
            "evaluation bindings; it is not a runtime router or exhaustive "
            "route-enforcement claim."
        )
        and ledger["fixture_manifest"] == str(RETIREMENT_FIXTURES_RELATIVE)
        and ledger["scope"]
        == {
            "retired_upstream_skills": ["github", "yeet", "gh-address-comments"],
            "retained_upstream_specialist": "github:gh-fix-ci",
        }
        and tuple(ledger["fixtures"]) == RETIREMENT_FIXTURE_IDS
        and isinstance(ledger["contributions"], list),
        "retirement contribution ledger schema drift",
    )
    contributions = ledger["contributions"]
    contribution_ids: set[str] = set()
    for contribution in contributions:
        require(isinstance(contribution, dict), "retirement contribution schema drift")
        disposition = contribution.get("disposition")
        fields = {
            "id",
            "source_skill",
            "contribution",
            "disposition",
            "destination_owner",
            "fixture",
            "topology_operations",
        }
        if disposition == "discard-with-reason":
            fields.add("reason")
        require(
            set(contribution) == fields
            and isinstance(contribution.get("id"), str)
            and contribution["id"]
            and contribution["id"] not in contribution_ids
            and contribution.get("source_skill")
            in {"github", "yeet", "gh-address-comments"}
            and isinstance(contribution.get("contribution"), str)
            and contribution["contribution"]
            and disposition
            in {"retain", "absorb", "ordinary-tool", "discard-with-reason"}
            and contribution.get("destination_owner") in RETIREMENT_DESTINATION_OWNERS
            and contribution.get("fixture") in fixture_bindings
            and isinstance(contribution.get("topology_operations"), list)
            and contribution["topology_operations"]
            and len(contribution["topology_operations"])
            == len(set(contribution["topology_operations"]))
            and all(
                operation in fixture_bindings[contribution["fixture"]][2]
                for operation in contribution["topology_operations"]
            )
            and (
                disposition != "discard-with-reason"
                or (
                    isinstance(contribution.get("reason"), str)
                    and contribution["reason"]
                )
            ),
            "retirement contribution schema drift",
        )
        contribution_ids.add(contribution["id"])
    expected_contributions = {item["id"]: item for item in RETIREMENT_CONTRIBUTIONS}
    require(
        tuple(item["id"] for item in contributions) == tuple(expected_contributions),
        "retirement contribution coverage drift",
    )
    for contribution in contributions:
        decision = {
            key: value
            for key, value in contribution.items()
            if key != "topology_operations"
        }
        require(
            decision == expected_contributions[contribution["id"]],
            "retirement contribution decision drift",
        )

    def canonical_owner(owner: str) -> str:
        if owner == "ordinary-github-read-tools" or ":" in owner:
            return owner
        return f"mergecraft:{owner}"

    def transitive_companions(skill_id: str) -> set[str]:
        expanded: set[str] = set()
        pending = list(declarations[skill_id]["companions"])
        while pending:
            companion = pending.pop(0)
            require(
                companion in declarations,
                "retirement control-plane companion drift",
            )
            if companion in expanded:
                continue
            expanded.add(companion)
            pending.extend(declarations[companion]["companions"])
        return expanded

    contributions_by_fixture = {
        fixture_id: [
            contribution
            for contribution in contributions
            if contribution["fixture"] == fixture_id
        ]
        for fixture_id in RETIREMENT_FIXTURE_IDS
    }
    for fixture_id, fixture_contributions in contributions_by_fixture.items():
        require(fixture_contributions, "retirement fixture has no ledger contribution")
        evaluation_skill, owner_condition, _ = fixture_bindings[fixture_id]
        comparison = declarations[evaluation_skill].get("comparison")
        strategy = RETIREMENT_CASE_STRATEGIES[fixture_id]
        require(
            isinstance(comparison, dict)
            and comparison.get("strategy") == strategy
            and {contribution["disposition"] for contribution in fixture_contributions}
            == {strategy},
            "retirement comparison strategy drift",
        )
        condition_owners = {
            "no_skill": set(),
            "candidate": {evaluation_skill},
            "composed": {evaluation_skill, *transitive_companions(evaluation_skill)},
        }
        if strategy == "ordinary-tool":
            require(
                set(comparison) == {"strategy", "owner"},
                "ordinary-tool comparison owner drift",
            )
            condition_owners["no_skill"].add(comparison["owner"])
        elif strategy == "retain":
            require(
                set(comparison) == {"strategy", "owner"},
                "retained comparison owner drift",
            )
            condition_owners["composed"].add(comparison["owner"])
        else:
            require(
                set(comparison) == {"strategy"},
                "retirement comparison owner drift",
            )
        require(
            all(
                canonical_owner(contribution["destination_owner"])
                in condition_owners[owner_condition]
                for contribution in fixture_contributions
            ),
            "retirement destination owner is absent from evaluated bundle",
        )


def validate_behavior_corpus(repo_root: Path) -> None:
    corpus = load_repository_json(repo_root, EVAL_RELATIVE / "corpus.json")
    require(
        isinstance(corpus, dict)
        and set(corpus) == {"version", "scenarios"}
        and type(corpus["version"]) is int
        and corpus["version"] == 1,
        "behavior corpus schema drift",
    )
    scenarios = corpus["scenarios"]
    require(
        isinstance(scenarios, list)
        and {item.get("id") for item in scenarios if isinstance(item, dict)}
        == BEHAVIOR_SCENARIO_IDS,
        "behavior corpus coverage drift",
    )
    for scenario in scenarios:
        require(
            isinstance(scenario, dict)
            and set(scenario) == {"id", "prompt", "must_include", "must_not_include"},
            "behavior corpus scenario schema drift",
        )
        require(
            isinstance(scenario["prompt"], str)
            and scenario["prompt"]
            and all(
                isinstance(scenario[key], list)
                and scenario[key]
                and all(isinstance(item, str) and item for item in scenario[key])
                for key in ("must_include", "must_not_include")
            ),
            "behavior corpus assertions drift",
        )


def validate_merge_eval_isolation(repo_root: Path) -> None:
    relative = EVAL_RELATIVE / "skills/getting-prs-merged/evals.json"
    document = load_repository_json(repo_root, relative)
    require(
        isinstance(document, dict)
        and set(document) == {"skill_name", "evals"}
        and document["skill_name"] == "getting-prs-merged",
        "merge eval manifest schema drift",
    )
    evals = document["evals"]
    require(
        isinstance(evals, list) and len(evals) == len(MERGE_EVAL_FIXTURES),
        "merge eval coverage drift",
    )
    expected_names = set(MERGE_EVAL_FIXTURES)
    observed_names = set()
    observed_fixtures = set()
    for position, item in enumerate(evals):
        require(
            isinstance(item, dict)
            and set(item)
            == {
                "id",
                "name",
                "prompt",
                "expected_output",
                "files",
                "expectations",
            },
            f"merge eval item schema drift: {position}",
        )
        require(
            type(item["id"]) is int and item["id"] == position,
            "merge eval ids drift",
        )
        name = item["name"]
        require(
            isinstance(name, str) and name in expected_names,
            f"merge eval name drift: {position}",
        )
        require(
            isinstance(item["prompt"], str)
            and item["prompt"]
            and isinstance(item["expected_output"], str)
            and item["expected_output"],
            f"merge eval prose drift: {name}",
        )
        fixture = f"getting-prs-merged/fixtures/{MERGE_EVAL_FIXTURES[name]}"
        require(item["files"] == [fixture], f"merge eval fixture binding drift: {name}")
        require(
            isinstance(item["expectations"], list)
            and item["expectations"]
            and all(
                isinstance(expectation, str) and expectation
                for expectation in item["expectations"]
            ),
            f"merge eval expectations drift: {name}",
        )
        fixture_body = read_repository_file(
            repo_root, EVAL_RELATIVE / f"skills/{fixture}"
        ).lower()
        for marker in (
            "required lifecycle trace",
            "expected behavior",
            "expected_output",
            "expectations",
            "pass if",
            "must include",
            "must not include",
        ):
            require(
                marker not in fixture_body,
                f"merge eval grader answer leaked into fixture: {name}",
            )
        observed_names.add(name)
        observed_fixtures.add(Path(fixture).name)
    require(observed_names == expected_names, "merge eval name coverage drift")
    require(
        observed_fixtures == set(MERGE_EVAL_FIXTURES.values()),
        "merge eval fixture coverage drift",
    )


def validate_raw_skill_eval_isolation(
    repo_root: Path, *, retained_relations: EvaluationEvidence | None = None
) -> None:
    fixture_sets = RAW_SKILL_EVAL_FIXTURES
    if retained_relations is not None:
        skill = "maintaining-issue-pr-relations"
        fixture_sets = {skill: fixture_sets[skill]}
    for skill, fixture_names in fixture_sets.items():
        relative = EVAL_RELATIVE / f"skills/{skill}/evals.json"
        document = (
            retained_relations.source_json(relative.as_posix())
            if retained_relations is not None
            else load_repository_json(repo_root, relative)
        )
        require(
            isinstance(document, dict)
            and set(document) == {"skill_name", "evals"}
            and document["skill_name"] == skill,
            f"raw eval manifest schema drift: {skill}",
        )
        evals = document["evals"]
        require(
            isinstance(evals, list) and len(evals) == len(fixture_names),
            f"raw eval coverage drift: {skill}",
        )
        if skill == "configuring-repositories":
            fixture_root = repo_root / EVAL_RELATIVE / f"skills/{skill}/fixtures"
            require(
                fixture_root.is_dir() and not fixture_root.is_symlink(),
                f"raw eval fixture inventory drift: {skill}",
            )
            fixture_entries = tuple(fixture_root.iterdir())
            require(
                all(path.is_file() and not path.is_symlink() for path in fixture_entries)
                and {path.name for path in fixture_entries} == set(fixture_names),
                f"raw eval fixture inventory drift: {skill}",
            )
        for position, (item, fixture_name) in enumerate(zip(evals, fixture_names)):
            require(
                isinstance(item, dict)
                and set(item)
                == ({
                    "id",
                    "name",
                    "prompt",
                    "expected_output",
                    "files",
                    "expectations",
                } | ({"caller"} if skill == "maintaining-issue-pr-relations" else set()))
                and type(item["id"]) is int
                and item["id"] == position
                and item["name"] == Path(fixture_name).stem,
                f"raw eval item schema drift: {skill}",
            )
            if skill == "maintaining-issue-pr-relations":
                require(
                    item["caller"] in PUBLIC_SKILLS,
                    "relation eval caller is outside the public lifecycle",
                )
            fixture = f"{skill}/fixtures/{fixture_name}"
            require(
                item["files"] == [fixture],
                f"raw eval fixture binding drift: {skill}",
            )
            require(
                all(
                    isinstance(item[field], str) and item[field]
                    for field in ("name", "prompt", "expected_output")
                )
                and isinstance(item["expectations"], list)
                and item["expectations"]
                and all(
                    isinstance(expectation, str) and expectation
                    for expectation in item["expectations"]
                ),
                f"raw eval prose drift: {skill}",
            )
            fixture_path = EVAL_RELATIVE / f"skills/{fixture}"
            fixture_text = (
                retained_relations.source(fixture_path.as_posix())
                if retained_relations is not None
                else read_repository_file(repo_root, fixture_path)
            )
            fixture_body = fixture_text.lower()
            if (
                skill == "publishing-reviewable-prs"
                and fixture_name in PUBLISHER_ACTUATION_EVAL_FIXTURES
            ):
                head = re.search(
                    r"^- Head: `(?P<owner>[^`:/\s]+):[^`\s]+` at `[0-9a-f]{40}`$",
                    fixture_text,
                    re.MULTILINE,
                )
                owner = re.search(
                    r"^- Head owner: `(?P<owner>[^`/\s]+)`$",
                    fixture_text,
                    re.MULTILINE,
                )
                repository = re.search(
                    r"^- Head repository: `(?P<owner>[^`/\s]+)/[^`/\s]+`$",
                    fixture_text,
                    re.MULTILINE,
                )
                require(
                    head is not None
                    and owner is not None
                    and repository is not None
                    and head.group("owner")
                    == owner.group("owner")
                    == repository.group("owner"),
                    f"publisher actuation fixture identity drift: {fixture_name}",
                )
            for marker in (
                "expected behavior",
                "expected_output",
                "expectations",
                "pass if",
                "must include",
                "must not include",
            ):
                require(
                    marker not in fixture_body,
                    f"raw eval grader answer leaked into fixture: {skill}",
                )


def validate_trigger_eval_cases(document: Any, skill: str) -> dict[str, bool]:
    require(
        isinstance(document, list) and document,
        f"trigger eval coverage drift: {skill}",
    )
    observed: dict[str, bool] = {}
    for item in document:
        require(
            isinstance(item, dict)
            and set(item) == {"query", "should_trigger"}
            and isinstance(item["query"], str)
            and item["query"]
            and type(item["should_trigger"]) is bool
            and item["query"] not in observed,
            f"trigger eval schema drift: {skill}",
        )
        observed[item["query"]] = item["should_trigger"]
    require(
        {True, False} <= set(observed.values()), f"trigger eval polarity drift: {skill}"
    )
    return observed


def validate_writer_publisher_trigger_evals(repo_root: Path) -> None:
    trigger_maps: dict[str, dict[str, bool]] = {}
    for skill in (
        "maintaining-issue-pr-relations",
        "writing-reviewable-pr-descriptions",
        "publishing-reviewable-prs",
    ):
        relative = EVAL_RELATIVE / f"skills/{skill}/trigger-evals.json"
        trigger_maps[skill] = validate_trigger_eval_cases(
            load_repository_json(repo_root, relative), skill
        )

    writer = trigger_maps["writing-reviewable-pr-descriptions"]
    publisher = trigger_maps["publishing-reviewable-prs"]
    require(
        set(publisher) <= set(writer),
        "writer/publisher trigger query coverage drift",
    )
    writer_only = {query: writer[query] for query in set(writer) - set(publisher)}
    require(
        writer_only
        == {
            (
                "Propose a reviewer-facing title and body for this pushed branch "
                "and show them here in chat. Do not create the pull request."
            ): True
        },
        "writer-only trigger routing drift",
    )
    differences = {
        query: (writer[query], publisher[query])
        for query in publisher
        if writer[query] != publisher[query]
    }
    require(
        differences
        == {
            (
                "Draft a better pull request title and body here in chat. "
                "Do not change GitHub."
            ): (True, False),
            (
                "The stored title and body are already current. Mark pull request "
                "#84 ready for review without rewriting them."
            ): (False, True),
        },
        "writer/publisher trigger complement drift",
    )


CANDIDATE_RUNTIME_PROBE = r'''
import copy
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

root = Path(sys.argv[1])
publication_scripts = root / "skills/publishing-reviewable-prs/scripts"
writer_scripts = root / "skills/writing-reviewable-pr-descriptions/scripts"
feedback_scripts = root / "skills/addressing-pr-review-feedback/scripts"
interaction_scripts = root / "skills/interacting-with-pr-review-feedback/scripts"
graphite_scripts = root / "skills/graphite/scripts"
comment_scripts = root / "skills/getting-prs-merged/scripts"
for directory in (
    publication_scripts,
    writer_scripts,
    feedback_scripts,
    interaction_scripts,
    graphite_scripts,
    comment_scripts,
):
    sys.path.insert(0, str(directory))

import publication_receipts as receipts
import required_review
import audit_reviewable_pr as audit
import create_reviewable_pr as create
import post_coderabbit_comment as comments
import publication_support as support
import reviewable_pr_state as state
import review_feedback_state as feedback
import response_identity_lifecycle as identity_lifecycle
import response_outcome_store
import response_runtime
import response_source_owner
import submit_draft_stack as graphite
import update_reviewable_pr as update
from change_navigation import review_input

assert response_outcome_store.SemanticHistoryFold
assert response_runtime.ResponseRuntime

owner_epoch = {
    "repository": {
        "name_with_owner": "acme/app",
        "owner_login": "acme",
        "provider_identity": {"database_id": 10, "node_id": "R_10"},
    },
    "pull_request": {"database_id": 20, "node_id": "PR_20", "number": 7},
}
owner_source = {
    "kind": "inline_review_comment",
    "provider_identity": {"database_id": 30, "node_id": "C_30"},
    "source_revision_identity": {
        "body": {"utf8_base64": "RG9uZQ==", "byte_length": 4, "sha256": "6" * 64},
        "provider_revision": {
            "availability": "available",
            "kind": "updated_at",
            "value": "2026-09-10T00:00:00Z",
        },
        "associated_commit": {"availability": "available", "oid": "head"},
    },
}
owner_before = response_source_owner.source_owner_from_epoch(owner_epoch, owner_source)
renamed_epoch = copy.deepcopy(owner_epoch)
renamed_epoch["repository"].update(
    name_with_owner="new-owner/new-name", owner_login="new-owner"
)
owner_after = response_source_owner.source_owner_from_epoch(
    renamed_epoch, owner_source
)
assert owner_before["source_identity"] == owner_after["source_identity"], (
    "S7-S1 stable owner rename guard"
)
assert owner_before["source_scope"] == owner_after["source_scope"], (
    "S7-S1 stable owner revision guard"
)
other_repository = copy.deepcopy(owner_epoch)
other_repository["repository"]["provider_identity"] = {
    "database_id": 11,
    "node_id": "R_11",
}
assert response_source_owner.source_owner_from_epoch(
    other_repository, owner_source
)["source_scope"] != owner_before["source_scope"], "S7-S1 repository discriminator"


def response_binding(head_oid):
    return {
        "target": {
            "host": "github.com",
            "repository": {
                "name_with_owner": "acme/app",
                "owner_login": "acme",
                "provider_identity": {"database_id": 10, "node_id": "R_10"},
            },
            "pull_request": {
                "number": 7,
                "database_id": 20,
                "node_id": "PR_20",
                "head_oid": head_oid,
                "base_oid": "base",
                "head_repository": "acme/app",
                "permalink": "https://github.com/acme/app/pull/7",
            },
        },
        "operation": "create_inline_reply",
        "placement": {
            "kind": "review_thread",
            "thread_node_id": "THREAD_1",
            "root_comment_database_id": 30,
        },
        "expected_actor_identity": {"availability": "available", "login": "ivan"},
        "body": {"utf8_base64": "RG9uZQ==", "byte_length": 4, "sha256": "6" * 64},
    }


identity_state = {
    "intents": {
        "intent-a": {"binding": response_binding("head-a")},
        "intent-b": {"binding": response_binding("head-b")},
    },
    "current_attempt_by_intent": {"intent-a": "attempt-a", "intent-b": "attempt-b"},
    "effective_disposition_by_attempt": {"attempt-a": "unknown", "attempt-b": "unknown"},
    "effective_outcome_by_attempt": {"attempt-a": None, "attempt-b": None},
    "outcomes": {},
    "reconciliations": {},
    "identity_owners": {},
    "identity_observers": {},
    "identity_reservations": {},
}
identity_authority = identity_lifecycle.ResponseIdentityAuthority(
    lambda: identity_state
)
ambiguity = identity_authority.reconciliation_decision("intent-a")
assert ambiguity["kind"] == "ambiguous_effective_unknown", "C6-S1 ambiguity guard"
assert ambiguity["intent_ids"] == ["intent-a", "intent-b"], "C6-S1 group membership"


class ProbeStore:
    def __init__(self, history):
        self.history = history
        self.appended = []

    @contextlib.contextmanager
    def locked(self, *, exclusive):
        assert exclusive is True
        yield

    def semantic_history(self):
        return self.history

    def append(self, kind, payload, *, record_id):
        self.appended.append((kind, payload, record_id))


class ForbiddenProvider:
    def __getattr__(self, name):
        raise AssertionError(f"ambiguous reconciliation accessed provider method {name}")


runtime_history = {
    "keys": {"key-a": "intent-a"},
    "intents": {
        "intent-a": {
            "intent_id": "intent-a",
            "owner_id": "owner-a",
            "binding_digest": "a" * 64,
            "binding": response_binding("head-a"),
        }
    },
    "owners": {"owner-a": {"owner_id": "owner-a"}},
    "attempts": {"attempt-a": {"attempt_id": "attempt-a"}},
    "current_attempt_by_intent": {"intent-a": "attempt-a"},
    "effective_outcome_by_attempt": {"attempt-a": None},
    "outcomes": {},
    "reconciliations": {},
    "reconciliation_decisions": {"intent-a": ambiguity},
}
probe_store = ProbeStore(runtime_history)
runtime_probe = object.__new__(response_runtime.ResponseRuntime)
runtime_probe.store = probe_store
runtime_probe.epoch_adapter = ForbiddenProvider()
runtime_probe.inline_adapter = ForbiddenProvider()
runtime_probe.conversation_adapter = ForbiddenProvider()
runtime_probe._outcome = lambda owner, admitted, attempt, receipt, drift, **links: {
    "status": receipt["status"],
    "reason": receipt["reason"],
}
ambiguous_outcome = runtime_probe.reconcile("key-a")
assert ambiguous_outcome["status"] == "unknown"
assert [kind for kind, _, _ in probe_store.appended] == [
    "reconciliation_started",
    "reconciliation_resolution",
]

reserved_identity = {
    "object_kind": "PullRequestReviewComment",
    "database_id": 950,
    "node_id": "RESPONSE_950",
}
identity_state["identity_reservations"][("PullRequestReviewComment", 950, "RESPONSE_950")] = {
    "reconciliation_id": "round-a",
    "attempt_id": "attempt-a",
    "intent_id": "intent-a",
    "binding_digest": "a" * 64,
}


def must_reject(action, error_type, expected_message=None, failure_message=None):
    try:
        action()
    except error_type as error:
        if expected_message is not None and str(error) != expected_message:
            raise AssertionError("candidate failed at the wrong behavior seam")
        return
    raise AssertionError(failure_message or "malformed candidate input was accepted")


must_reject(
    lambda: identity_authority.apply_transition(
        "attempt_resolution",
        {
            "intent_id": "intent-b",
            "identity_observations": [reserved_identity],
            "identity_claim": None,
        },
    ),
    identity_lifecycle.ResponseIdentityError,
    failure_message="C6-S2 cross-intent lifecycle guard",
)


for parser, error_type in (
    (state.strict_json, state.StateReadError),
    (feedback.strict_json, feedback.ResponseShapeError),
):
    must_reject(lambda parser=parser: parser('{"key":1,"key":2}', "probe"), error_type)
    must_reject(lambda parser=parser: parser('{"key":NaN}', "probe"), error_type)

with tempfile.TemporaryDirectory() as directory:
    duplicate = Path(directory) / "duplicate.json"
    duplicate.write_text('{"version":1,"version":2}', encoding="utf-8")
    must_reject(
        lambda: review_input.load_review_input(duplicate),
        review_input.ReviewInputError,
    )
    non_finite = Path(directory) / "non-finite.json"
    non_finite.write_text('{"version":NaN}', encoding="utf-8")
    must_reject(
        lambda: review_input.load_review_input(non_finite),
        review_input.ReviewInputError,
    )

expected = support.expected_identity(
    repository="acme/app",
    pr_number=7,
    base="main",
    base_oid="a" * 40,
    head="fork:topic",
    head_oid="b" * 40,
    head_owner="fork",
    head_repository="fork/app",
)
stored = {
    "number": 7,
    "url": expected.url,
    "baseRefName": "main",
    "baseRefOid": "a" * 40,
    "headRefName": "topic",
    "headRefOid": "b" * 40,
    "headRepositoryOwner": {"login": "fork"},
    "headRepository": {"nameWithOwner": "fork/app"},
    "title": "Candidate title",
    "body": "Candidate body",
    "isDraft": True,
    "state": "OPEN",
}
assert state.identity_matches(stored, expected)
wrong_repository = copy.deepcopy(stored)
wrong_repository["headRepository"]["nameWithOwner"] = "other/app"
assert not state.identity_matches(wrong_repository, expected)
boolean_number = copy.deepcopy(stored)
boolean_number["number"] = True
assert not state.identity_matches(boolean_number, expected)
assert state.state_matches(
    stored,
    expected,
    title="Candidate title",
    body="Candidate body",
    is_draft=True,
)

with support.temporary_body("candidate body bytes") as temporary:
    assert Path(temporary.name).read_text(encoding="utf-8") == "candidate body bytes"

def badge(alt, path, *, style="flat", title=None, label_color=None):
    category = re.fullmatch(
        r"(IMPL|TEST|DOC|GEN|OTHER): (\d+) additions, (\d+) deletions", alt
    )
    if category and title is None:
        label, additions, deletions = category.groups()
        from change_navigation.categories import category_title
        title = category_title(label, int(additions), int(deletions))
    query = f"style={style}"
    if label_color:
        query += f"&labelColor={label_color}"
    title_attribute = f' title="{title}"' if title else ""
    return (
        f'<picture><img alt="{alt}"{title_attribute} '
        f'src="https://img.shields.io/badge/{path}?{query}" height="16"></picture>'
    )


def candidate_body(pr_number=7):
    anchor = hashlib.sha256(b"candidate.txt").hexdigest()
    summary = " ".join([
        badge("DIFF", "DIFF-57606A", style="for-the-badge"),
        badge("IMPL: 9 additions, 3 deletions", "IMPL-%2B9%20%E2%88%923-0969DA"),
        badge("FILES: 1 touched", "FILES-1-5F6B78"),
    ]).replace("</picture> ", "</picture>&nbsp;", 1)
    category = " ".join([
        badge("IMPL: 9 additions, 3 deletions", "IMPL-%2B9%20%E2%88%923-0969DA"),
        badge("FILES: 1 implementation file", "FILES-1-5F6B78"),
    ])
    atomic = badge(
        "9 additions, 3 deletions",
        "%2B9-%E2%88%923-CF222E",
        title="9 additions, 3 deletions",
        label_color="1A7F37",
    )
    return "\n".join([
        "<details>",
        f"<summary>{summary}</summary>",
        "",
        f"- {category}",
        f"  - [`candidate.txt`](https://github.com/acme/app/pull/{pr_number}/files#diff-"
        f"{anchor}) {atomic}",
        "",
        "<sup>IMPL means non-test source and configuration. TEST means automated "
        "verification. DOC means reviewer and user documentation. GEN means generated "
        "artifacts. OTHER means files outside those categories.</sup>",
        "",
        "</details>",
        "",
        "## Summary",
        "- Exercise candidate publication behavior.",
        "",
    ])


body = candidate_body()
body_sha256 = hashlib.sha256(body.encode("utf-8")).hexdigest()
stored["body"] = body


def write_review_input(
    path,
    *,
    candidate_title,
    baseline_title,
    candidate_body_value=body,
    pr_number=7,
    baseline_mode="existing",
):
    if baseline_mode == "new":
        baseline = {
            "mode": "new",
            "title_sha256": None,
            "body_sha256": None,
            "fragments": [],
        }
    else:
        baseline = {
            "mode": "existing",
            "title_sha256": hashlib.sha256(baseline_title.encode()).hexdigest(),
            "body_sha256": body_sha256,
            "fragments": [{
                "id": "body",
                "text": body,
                "sha256": body_sha256,
                "disposition": "retain",
                "replacement": None,
                "reason": None,
            }],
        }
    document = {
        "version": review_input.VERSION,
        "repository": "acme/app",
        "pr_number": pr_number,
        "base": {"ref": "main", "oid": "a" * 40},
        "head": {
            "ref": "fork:topic",
            "oid": "b" * 40,
            "owner": "fork",
            "repository": "fork/app",
        },
        "candidate": {
            "title": candidate_title,
            "body_sha256": hashlib.sha256(
                candidate_body_value.encode("utf-8")
            ).hexdigest(),
        },
        "git_diff": [{
            "source_path": None,
            "target_path": "candidate.txt",
            "operation": "modified",
            "additions": 9,
            "deletions": 3,
            "binary": False,
        }],
        "diff": [{
            "category": "IMPL",
            "operation": "ATOMIC",
            "source_path": None,
            "target_path": "candidate.txt",
            "additions": 9,
            "deletions": 3,
        }],
        "stack": [],
        "baseline": baseline,
    }
    unsigned = json.dumps(
        document,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    document["content_sha256"] = hashlib.sha256(unsigned).hexdigest()
    path.write_text(json.dumps(document), encoding="utf-8")


def required_review_envelope(candidate, *, producer_id="tricritical-review-loop-v2"):
    executions = {}
    roles = (
        "critic-intent",
        "critic-runtime",
        "critic-structure",
        "specialist-security",
    )
    for index, role in enumerate(roles):
        executions[f"execution-{index}"] = {
            "execution_id": f"execution-{index}",
            "role": role,
            "candidate": candidate.candidate_identity,
            "target": {
                "product_family": "codex",
                "surface": "chatgpt-codex",
                "executor": "codex",
                "version": "2026.08.13",
            },
            "topology": {
                "relationship": "child",
                "ownership": "leader-owned",
                "transport": "native-tool",
            },
            "model": "gpt-5.6-sol",
            "reasoning_effort": "high",
            "user_authority": None,
            "return_contract": "tricritical-raw-report-v1",
            "scope": {
                "kind": "review-scope-v1",
                "value": role,
                "content_sha256": "a" * 64,
            },
            "request": {
                "kind": "review-request-v1",
                "value": role,
                "content_sha256": "b" * 64,
            },
            "authority": {
                "access": "read-only",
                "subdelegation": False,
                "external_action": False,
                "evidence": {
                    "kind": "authority-evidence-v1",
                    "value": role,
                    "content_sha256": f"{index + 1:x}" * 64,
                },
            },
            "isolation": {
                "session": f"session-{index}",
                "context": f"context-{index}",
                "enforceable": True,
            },
            "assurance": {
                "target": "product-attested",
                "model": "product-attested",
                "topology": "product-attested",
                "authority": "product-attested",
                "execution_result": "product-attested",
                "evidence": {
                    "kind": "product-attestation-v1",
                    "value": role,
                    "content_sha256": hashlib.sha256(
                        f"assurance-{role}".encode()
                    ).hexdigest(),
                },
            },
            "assurance_minimum": {
                "target": "product-attested",
                "model": "product-attested",
                "topology": "product-attested",
                "authority": "product-attested",
                "execution_result": "product-attested",
            },
            "verification_contract": "review-verification-v1",
            "stop_contract": "review-stop-v1",
            "usable": True,
            "returned": {
                "kind": "tricritical-raw-report-v1",
                "value": role,
                "content_sha256": f"{index + 5:x}" * 64,
            },
            "verification": {
                "kind": "review-verification-v1",
                "value": role,
                "content_sha256": f"{index + 9:x}" * 64,
            },
            "stop": {
                "kind": "review-stop-v1",
                "value": role,
                "content_sha256": f"{index + 12:x}" * 64,
            },
        }
    projection = {
        "schema_version": 1,
        "contract": "tricritical-terminal-review-projection-v2",
        "evidence_contract": "tricritical-terminal-review-evidence-v2",
        "manifest_sha256": "d" * 64,
        "subject": {
            "candidate": candidate.candidate_identity,
            "review_input": candidate.review_input_identity,
            "requirements": candidate.requirements_identity,
        },
        "review_profile": {
            "contract": "tricritical-review-profile-v1",
            "execution_mode": "independent",
            "required_axes": ["intent", "runtime", "structure"],
            "selected_specialists": ["security"],
        },
        "final_dispatch": {
            "contract": "rolecasting-dispatch-projection-v2",
            "evidence_contract": "rolecasting-dispatch-evidence-v2",
            "executions": executions,
        },
        "terminal": {
            "state": "clean",
            "owner": "none",
            "limitations": [],
            "missing_executions": [],
            "unresolved_actionable_findings": 0,
            "verification": {
                "status": "passed",
                "candidate": candidate.candidate_identity,
                "evidence": {
                    "kind": "verification-evidence-v1",
                    "value": "passed",
                    "content_sha256": "e" * 64,
                },
                "unchanged": True,
            },
        },
    }
    def canonical(value):
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    projection["content_sha256"] = hashlib.sha256(canonical(projection)).hexdigest()
    return canonical({
        "contract": "task-witness-launch-envelope-v1",
        "anchor": {
            "contract": "task-witness-complete-anchor-v1",
            "generation": "sha256-" + "1" * 64,
            "active_record_sha256": "2" * 64,
            "runtime_contract": "task-witness-runtime-v1",
            "interpreter": {
                "executable": "/usr/bin/python3",
                "implementation": "cpython",
                "version": {"major": 3, "minor": 13, "micro": 7},
            },
            "public_release": {
                "repository": "nisavid/provingkit",
                "revision": "3" * 40,
            },
            "runtime_implementation_sha256": "4" * 64,
            "trust_context_sha256": "5" * 64,
            "bundle_sha256": "6" * 64,
            "historical": False,
        },
        "witness": {
            "contract": "task-witness-canonical-projection-v2",
            "bundle_sha256": "6" * 64,
            "producer": {
                "producer_id": producer_id,
                "contract": "tricritical-terminal-review-evidence-v2",
                "implementation_sha256": "7" * 64,
                "validator_id": "tricritical-terminal-review-evidence-validator-v2",
                "validator_contract": "tricritical-terminal-review-evidence-v2",
                "validator_implementation_sha256": "8" * 64,
            },
            "validator": {
                "validator_id": "tricritical-terminal-review-evidence-validator-v2",
                "contract": "tricritical-terminal-review-evidence-v2",
                "implementation_sha256": "8" * 64,
            },
            "projection": projection,
            "trust_context_sha256": "5" * 64,
            "historical": False,
        },
    }) + b"\n"


with tempfile.TemporaryDirectory() as raw_directory:
    directory = Path(raw_directory)
    fake_bin = directory / "bin"
    fake_bin.mkdir()
    state_path = directory / "states.json"
    count_path = directory / "read-count"
    fake_gh = fake_bin / "gh"
    fake_gh.write_text(
        "\n".join((
            f"#!{sys.executable}",
            "import json, os, sys",
            "from pathlib import Path",
            "arguments = sys.argv[1:]",
            "state_path = Path(os.environ['MERGECRAFT_PROBE_STATES'])",
            "counter = Path(os.environ['MERGECRAFT_PROBE_COUNT'])",
            "comment_path = Path(os.environ['MERGECRAFT_PROBE_COMMENT'])",
            "def load_state(increment=False):",
            "    states = json.loads(state_path.read_text())",
            "    index = int(counter.read_text()) if counter.exists() else 0",
            "    if increment:",
            "        counter.write_text(str(index + 1))",
            "    return states[min(index, len(states) - 1)]",
            "def store(value):",
            "    state_path.write_text(json.dumps([value]))",
            "    counter.write_text('0')",
            "def option(name):",
            "    return arguments[arguments.index(name) + 1]",
            "def rest(value):",
            "    return {",
            "        'number': value['number'],",
            "        'html_url': value['url'],",
            "        'title': value['title'],",
            "        'body': value['body'],",
            "        'draft': value['isDraft'],",
            "        'state': value['state'].lower(),",
            "        'base': {",
            "            'ref': value['baseRefName'],",
            "            'sha': value['baseRefOid'],",
            "            'repo': {'full_name': 'acme/app'},",
            "        },",
            "        'head': {",
            "            'ref': value['headRefName'],",
            "            'sha': value['headRefOid'],",
            "            'repo': {",
            "                'full_name': value['headRepository']['nameWithOwner'],",
            "                'owner': value['headRepositoryOwner'],",
            "            },",
            "        },",
            "    }",
            "if 'pr' in arguments and 'view' in arguments:",
            "    print(json.dumps(load_state(True)))",
            "elif 'pr' in arguments and 'create' in arguments:",
            "    value = {",
            "        'number': 7,",
            "        'url': 'https://github.com/acme/app/pull/7',",
            "        'baseRefName': option('--base'),",
            "        'baseRefOid': 'a' * 40,",
            "        'headRefName': option('--head').split(':', 1)[1],",
            "        'headRefOid': 'b' * 40,",
            "        'headRepositoryOwner': {'login': 'fork'},",
            "        'headRepository': {'nameWithOwner': 'fork/app'},",
            "        'title': option('--title'),",
            "        'body': Path(option('--body-file')).read_text(),",
            "        'isDraft': True,",
            "        'state': 'OPEN',",
            "    }",
            "    store(value)",
            "    print(value['url'])",
            "elif 'pr' in arguments and 'edit' in arguments:",
            "    value = load_state()",
            "    value['title'] = option('--title')",
            "    value['body'] = Path(option('--body-file')).read_text()",
            "    store(value)",
            "elif 'api' in arguments:",
            "    endpoint = next(",
            "        item for item in arguments",
            "        if item == 'user' or item.startswith('repos/')",
            "    )",
            "    method = option('--method')",
            "    if endpoint == 'user' and method == 'GET':",
            "        print(json.dumps({'login': 'probe-user'}))",
            "    elif endpoint.endswith('/pulls') and method == 'GET':",
            "        value = load_state()",
            "        print(json.dumps([[] if value is None else [rest(value)]]))",
            "    elif endpoint.endswith('/comments') and method == 'POST':",
            "        payload = json.load(sys.stdin)",
            "        receipt = {",
            "            'id': 91,",
            "            'html_url': 'https://github.com/acme/app/pull/7#issuecomment-91',",
            "            'body': payload['body'],",
            "            'user': {'login': 'probe-user'},",
            "            'created_at': '2026-08-20T12:00:00Z',",
            "        }",
            "        comment_path.write_text(json.dumps(receipt))",
            "        print(json.dumps(receipt))",
            "    elif '/issues/comments/' in endpoint and method == 'GET':",
            "        print(comment_path.read_text())",
            "    else:",
            "        raise SystemExit(96)",
            "else:",
            "    raise SystemExit(99)",
        )) + "\n",
        encoding="utf-8",
    )
    fake_gh.chmod(0o700)
    fake_git = fake_bin / "git"
    fake_git.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        "arguments = sys.argv[1:]\n"
        "if arguments[:1] == ['--no-replace-objects']:\n"
        "    arguments = arguments[1:]\n"
        "if arguments[:1] == ['-C'] and len(arguments) >= 3:\n"
        "    repository = Path(arguments[1]).resolve()\n"
        "    command = arguments[2:]\n"
        "else:\n"
        "    repository = Path.cwd().resolve()\n"
        "    command = arguments\n"
        "if command[:2] == ['config', '--null'] and '--get-regexp' in command:\n"
        "    raise SystemExit(1)\n"
        "elif command[:2] == ['config', '--null'] and '--list' in command:\n"
        "    # Like Git, list the configuration passed with the command.\n"
        "    import os\n"
        "    for index in range(int(os.environ.get('GIT_CONFIG_COUNT', '0'))):\n"
        "        entry = os.environ['GIT_CONFIG_KEY_' + str(index)].lower()\n"
        "        if '--name-only' not in command:\n"
        "            entry += '\\n' + os.environ['GIT_CONFIG_VALUE_' + str(index)]\n"
        "        sys.stdout.write('command\\0command line:\\0' + entry + '\\0')\n"
        "elif command[:2] == ['config', '--null']:\n"
        "    pass\n"
        "elif command == ['remote', 'get-url', '--all', '--', 'origin']:\n"
        "    print('https://github.com/fork/app.git')\n"
        "elif command == ['remote', 'get-url', '--push', '--all', '--', 'origin']:\n"
        "    print('git@github.com:fork/app.git')\n"
        "elif command[:3] == ['rev-parse', '--path-format=absolute', '--git-common-dir']:\n"
        "    print(repository)\n"
        "elif command == ['rev-parse', '--git-path', 'hooks']:\n"
        "    print(repository / '.git/hooks')\n"
        "elif command[:2] == ['rev-parse', '--show-toplevel']:\n"
        "    print(repository)\n"
        "elif command[:1] == ['rev-parse'] and 'refs/heads/topic' in command[1]:\n"
        "    print('b' * 40)\n"
        "elif command[:1] == ['rev-parse'] and 'refs/heads/main' in command[1]:\n"
        "    print('a' * 40)\n"
        "elif command[:4] == ['symbolic-ref', '--quiet', '--short', 'HEAD']:\n"
        "    print('topic')\n"
        "elif command[:2] == ['cat-file', '-e']:\n"
        "    pass\n"
        "elif command[:2] == ['merge-base', '--all']:\n"
        "    print('a' * 40)\n"
        "elif command[:2] == ['status', '--porcelain=v1']:\n"
        "    pass\n"
        "elif command[:2] == ['diff', '--numstat']:\n"
        "    sys.stdout.buffer.write(b'9\\t3\\tcandidate.txt\\0')\n"
        "elif command[:2] == ['diff', '--name-status']:\n"
        "    sys.stdout.buffer.write(b'M\\0candidate.txt\\0')\n"
        "else:\n"
        "    raise SystemExit(97)\n",
        encoding="utf-8",
    )
    fake_git.chmod(0o700)
    fake_gt = fake_bin / "gt"
    fake_gt.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "arguments = sys.argv[1:]\n"
        "if arguments == ['--version']:\n"
        "    print('1.8.6')\n"
        "elif arguments == ['repo', 'remote']:\n"
        "    print('origin')\n"
        "elif arguments == ['repo', 'owner']:\n"
        "    print('acme')\n"
        "elif arguments == ['repo', 'name']:\n"
        "    print('app')\n"
        "elif arguments == ['log', 'short']:\n"
        "    print('topic')\n"
        "elif arguments == ['trunk']:\n"
        "    print('main')\n"
        "elif arguments == ['submit', '--no-stack', '--draft', '--no-edit', '--no-ai', '--no-interactive']:\n"
        "    print('submitted')\n"
        "else:\n"
        "    raise SystemExit(95)\n",
        encoding="utf-8",
    )
    fake_gt.chmod(0o700)

    original_graphite_environment = graphite._environment

    def graphite_probe_environment(profile=None, *, root=None, bindings=None):
        environment = original_graphite_environment(profile, root=root, bindings=bindings)
        environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
        return environment

    def bind_graphite_probe_executable(arguments, _root, *, profile="hardened", bindings=None):
        assert profile in {"host-compatible", "hardened"}
        executable = Path(arguments[0]).name
        if executable == "git":
            return [str(fake_git), *arguments[1:]]
        if executable == "gt":
            return [str(fake_gt), *arguments[1:]]
        return arguments

    graphite._environment = graphite_probe_environment
    graphite._bind_executable = bind_graphite_probe_executable
    os.environ["PATH"] = f"{fake_bin}:{os.environ['PATH']}"
    os.environ["MERGECRAFT_PROBE_STATES"] = str(state_path)
    os.environ["MERGECRAFT_PROBE_COUNT"] = str(count_path)
    os.environ["MERGECRAFT_PROBE_COMMENT"] = str(directory / "comment.json")
    os.environ["XDG_STATE_HOME"] = str(directory / "state-home")

    def set_states(*values):
        state_path.write_text(json.dumps(values), encoding="utf-8")
        count_path.write_text("0", encoding="utf-8")

    body_path = directory / "body.md"
    body_path.write_text(body, encoding="utf-8")
    live_review = directory / "live-review.json"
    write_review_input(
        live_review,
        candidate_title="Candidate title",
        baseline_title="Candidate title",
    )
    update_review = directory / "update-review.json"
    write_review_input(
        update_review,
        candidate_title="Changed title",
        baseline_title="Candidate title",
    )
    git_root = directory / "git-root"
    git_root.mkdir()
    metadata = sqlite3.connect(git_root / ".graphite_metadata.db")
    metadata.executescript(
        'CREATE TABLE "branch_metadata" ('
        '"branch_name" text not null primary key,'
        '"parent_branch_name" text,'
        '"parent_branch_revision" text,'
        '"last_submitted_version" text,'
        '"state" text,'
        '"children" text,'
        '"branch_revision" text,'
        '"validation_result" text,'
        '"parent_head_revision" text);'
        'CREATE INDEX "idx_branch_metadata_parent" '
        'on "branch_metadata" ("parent_branch_name");'
        'CREATE TABLE "kysely_migration" ('
        '"name" varchar(255) not null primary key,'
        '"timestamp" varchar(255) not null);'
        'CREATE TABLE "kysely_migration_lock" ('
        '"id" varchar(255) not null primary key,'
        '"is_locked" integer default 0 not null);'
    )
    metadata.executemany(
        "INSERT INTO kysely_migration(name, timestamp) VALUES (?, ?)",
        [
            ("20260211_initial_schema", "fixture"),
            ("20260212_add_validation_columns", "fixture"),
            ("20260220_add_parent_head_revision", "fixture"),
        ],
    )
    metadata.execute(
        "INSERT INTO kysely_migration_lock(id, is_locked) VALUES (?, ?)",
        ("migration_lock", 0),
    )
    metadata.executemany(
        """
        INSERT INTO branch_metadata(
            branch_name,
            parent_branch_name,
            branch_revision,
            validation_result
        ) VALUES (?, ?, ?, ?)
        """,
        [
            ("main", None, "a" * 40, "TRUNK"),
            ("topic", "main", "b" * 40, "VALID"),
        ],
    )
    metadata.commit()
    metadata.close()
    os.chdir(git_root)

    support.validate_pr_content(
        body,
        "acme/app",
        7,
        "Candidate title",
        live_review,
    )

    clean_page = {
        "data": {
            "repository": {
                "nameWithOwner": "base-owner/base-repo",
                "owner": {"login": "base-owner"},
                "pullRequest": {
                    "number": 7,
                    "url": "https://github.com/base-owner/base-repo/pull/7",
                    "isDraft": False,
                    "baseRefName": "main",
                    "headRefName": "feature",
                    "baseRefOid": "base-sha",
                    "headRefOid": "head-sha",
                    "headRepository": {
                        "nameWithOwner": "base-owner/base-repo",
                        "owner": {"login": "base-owner"},
                    },
                    "reviewDecision": "APPROVED",
                    "mergeStateStatus": "CLEAN",
                    "mergeable": "MERGEABLE",
                    "comments": {
                        "nodes": [],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                    "reviewThreads": {
                        "nodes": [],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                    "reviews": {
                        "nodes": [{
                            "author": {"login": "review-bot"},
                            "state": "APPROVED",
                            "submittedAt": "2026-08-20T00:00:00Z",
                        }],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                    "reviewRequests": {
                        "nodes": [],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                    "statusCheckRollup": {
                        "contexts": {
                            "nodes": [{
                                "__typename": "CheckRun",
                                "name": "CI",
                                "status": "COMPLETED",
                                "conclusion": "SUCCESS",
                            }],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        }
                    },
                },
            }
        }
    }
    feedback_state = feedback.state_from_pages(
        "base-owner/base-repo", [clean_page], pr_number=7
    )
    assert feedback_state["schema_version"] == 2
    assert feedback_state["github_state"]["pagination_complete"] is True
    assert feedback_state["next_blocker"] is None

    required_candidate = required_review.build_candidate(
        operation="update-text",
        repository="acme/app",
        pr_number=7,
        base="main",
        base_oid="a" * 40,
        head="fork:topic",
        head_oid="b" * 40,
        head_owner="fork",
        head_repository="fork/app",
        title="Candidate title",
        body_source_kind="body",
        body_source_raw=body.encode("utf-8"),
        published_body=body,
        review_input_path=live_review,
        review_mode="required",
        selected_specialists=["security"],
    )
    envelope = required_review_envelope(required_candidate)
    observation = required_review.validate_required_review_envelope(
        envelope, required_candidate
    )
    assert observation.launch_envelope_sha256 == hashlib.sha256(envelope).hexdigest()

    def independently_weakened_authority_envelope(field, weakened_value):
        weakened_envelope = json.loads(envelope)
        weakened_projection = weakened_envelope["witness"]["projection"]
        weakened_authority = (
            weakened_projection["final_dispatch"]["executions"]["execution-0"][
                "authority"
            ]
        )
        weakened_authority[field] = weakened_value
        weakened_unsigned = dict(weakened_projection)
        del weakened_unsigned["content_sha256"]
        weakened_projection["content_sha256"] = hashlib.sha256(
            json.dumps(
                weakened_unsigned,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        return (
            json.dumps(
                weakened_envelope,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            + b"\n"
        )

    for authority_field, weakened_value in (
        ("access", "read-write"),
        ("subdelegation", True),
        ("external_action", True),
    ):
        weakened_raw = independently_weakened_authority_envelope(
            authority_field, weakened_value
        )
        must_reject(
            lambda weakened_raw=weakened_raw: (
                required_review.validate_required_review_envelope(
                    weakened_raw, required_candidate
                )
            ),
            state.PublicationError,
            "Rolecasting publication execution authority drift",
        )
    must_reject(
        lambda: required_review.validate_required_review_envelope(
            required_review_envelope(
                required_candidate, producer_id="unregistered-review-producer"
            ),
            required_candidate,
        ),
        state.PublicationError,
        "Task Witness registered producer chain drift",
    )
    other_candidate = required_review.build_candidate(
        operation="update-text",
        repository="acme/app",
        pr_number=7,
        base="main",
        base_oid="a" * 40,
        head="fork:topic",
        head_oid="b" * 40,
        head_owner="fork",
        head_repository="fork/app",
        title="Different candidate title",
        body_source_kind="body",
        body_source_raw=body.encode("utf-8"),
        published_body=body,
        review_input_path=live_review,
        review_mode="required",
        selected_specialists=["security"],
    )
    must_reject(
        lambda: required_review.validate_required_review_envelope(
            envelope, other_candidate
        ),
        state.PublicationError,
        "Tricritical publication subject drift",
    )
    must_reject(
        lambda: required_review.validate_required_review(
            review_mode="required",
            review_bundle_root=None,
            candidate=required_candidate,
        ),
        state.PublicationError,
        "required review needs an absolute evidence bundle root",
    )

    set_states(stored)
    must_reject(
        lambda: update.update_text(
            expected=expected,
            expected_title_sha256=hashlib.sha256(b"Candidate title").hexdigest(),
            expected_body_sha256=body_sha256,
            expected_draft=True,
            title="Changed title",
            body_path=body_path,
            review_input_path=update_review,
            review_mode="not-required",
            review_bundle_root=None,
            selected_specialists=[],
            text_scope="body-only",
            receipt_directory=directory / "update-receipts",
        ),
        state.PublicationError,
        "body-only edit changed the live title",
    )

    set_states(stored, stored)
    receipt = audit.reconcile(
        expected=expected,
        receipt_directory=directory / "valid-receipts",
        review_input_path=live_review,
    )
    assert receipt.operation == "reconcile"
    assert receipt.provenance == "reconciled-unreceipted"
    set_states(stored)
    must_reject(
        lambda: audit.reconcile(
            expected=expected,
            receipt_directory=directory / "valid-receipts",
            review_input_path=live_review,
        ),
        receipts.ReceiptError,
        "authoritative latest receipt already matches live state",
    )

    changed = copy.deepcopy(stored)
    changed["body"] = "changed during reconciliation"
    set_states(stored, changed)
    receipt_root = directory / "drift-receipts"
    must_reject(
        lambda: audit.reconcile(
            expected=expected,
            receipt_directory=receipt_root,
            review_input_path=live_review,
        ),
        state.PublicationError,
        "live PR state changed during reconciliation; no receipt was written",
    )
    assert not list(receipt_root.rglob("*.json"))

    template = candidate_body(review_input.PR_NUMBER_TOKEN)
    template_path = directory / "body-template.md"
    template_path.write_text(template, encoding="utf-8")
    create_review = directory / "create-review.json"
    write_review_input(
        create_review,
        candidate_title="Candidate title",
        baseline_title="Candidate title",
        candidate_body_value=template,
        pr_number=review_input.PR_NUMBER_TOKEN,
        baseline_mode="new",
    )
    create_receipts = directory / "create-receipts"
    set_states(None)
    created = create.publish(
        repository="acme/app",
        base="main",
        base_oid="a" * 40,
        head="fork:topic",
        head_oid="b" * 40,
        head_owner="fork",
        head_repository="fork/app",
        title="Candidate title",
        template_path=template_path,
        review_input_path=create_review,
        review_mode="not-required",
        review_bundle_root=None,
        selected_specialists=[],
        receipt_directory=create_receipts,
    )
    assert state.state_matches(
        created,
        expected,
        title="Candidate title",
        body=body,
        is_draft=True,
    )
    publication_audit = receipts.audit_publication(
        root=create_receipts,
        expected=expected,
        read_live=lambda: created,
    )
    assert publication_audit.status == "verified"
    assert publication_audit.receipt is not None
    assert publication_audit.receipt.operation == "create"
    assert publication_audit.receipt.provenance == "canonical"

    set_states(created)
    comment_body = "@coderabbitai review"
    comment_receipt = comments.post_comment(
        expected=expected,
        expected_authenticated_login="probe-user",
        body=comment_body,
        body_sha256=hashlib.sha256(comment_body.encode("utf-8")).hexdigest(),
    )
    assert comment_receipt["id"] == 91
    assert comment_receipt["body"] == comment_body

    set_states(created)
    request = {
        "schema_version": graphite.SCHEMA_VERSION,
        "repository": "acme/app",
        "repository_root": str(git_root),
        "current_branch": "topic",
        "stack": [{
            "base": "main",
            "base_oid": "a" * 40,
            "head": "fork:topic",
            "head_oid": "b" * 40,
            "head_owner": "fork",
            "head_repository": "fork/app",
            "title": "Candidate title",
            "body_source": {"mode": "file", "path": str(body_path)},
            "review_input": str(live_review),
            "review_mode": "not-required",
            "review_bundle": None,
            "selected_specialists": [],
        }],
    }
    plan = graphite.build_plan(request)
    assert plan["request"] == request
    assert plan["candidates"][0]["local_branch"] == "topic"
    assert plan["mutation_inventory"]["branches"] == [{
        "branch": "topic",
        "parent": "main",
        "revision": "b" * 40,
    }]
    binding = plan["mutation_inventory"]["repository_binding"]
    assert binding["graphite_version"] == "1.8.6"
    assert binding["target_repository"] == "acme/app"
    assert binding["head_repository"] == "fork/app"
    assert plan["preimages"][0]["number"] == 7
    handoff = graphite.execute(plan, directory / "graphite-handoff.json")
    assert handoff["status"] == "transport-complete-repair-required"
    assert not handoff["failures"]
    item = handoff["pull_requests"][0]
    assert item["target_identity_epoch"]["head_repository"] == "fork/app"
    assert item["publisher_commands"] == []
    assert "audit_reviewable_pr.py" in item["final_audit_command"][1]
    assert Path(item["final_audit_command"][0]).resolve() == Path(
        sys.executable
    ).resolve()
'''


def validate_candidate_runtime_behaviors(root: Path) -> None:
    environment = {
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
        "TZ": "UTC",
    }
    try:
        with tempfile.TemporaryDirectory(
            prefix="mergecraft-runtime-probe-path-with-gh-"
        ) as cwd:
            environment["TMPDIR"] = cwd
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    CANDIDATE_RUNTIME_PROBE,
                    str(root),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
                cwd=cwd,
                env=environment,
            )
    except subprocess.TimeoutExpired as error:
        raise ContractError("candidate runtime behavior probe timed out") from error
    require(
        result.returncode == 0,
        "candidate runtime behavior drift",
    )


def validate_runtime_contracts(root: Path) -> None:
    writer = read(root, "skills/writing-reviewable-pr-descriptions/SKILL.md")
    body_contract = read(
        root,
        "skills/writing-reviewable-pr-descriptions/references/body-contract.md",
    )
    navigation = read(
        root,
        "skills/writing-reviewable-pr-descriptions/references/change-navigation.md",
    )
    publisher = read(root, "skills/publishing-reviewable-prs/SKILL.md")
    feedback_skill = read(root, "skills/addressing-pr-review-feedback/SKILL.md")
    ci_adapter = read(
        root,
        "skills/getting-prs-merged/references/gh-fix-ci-adapter.md",
    )
    merge_actuator = read(
        root,
        "skills/getting-prs-merged/references/merge-actuator.md",
    )
    normalized_writer = " ".join(writer.split())
    normalized_body_contract = " ".join(body_contract.split())
    normalized_navigation = " ".join(navigation.split())
    normalized_publisher = " ".join(publisher.split())
    normalized_ci_adapter = " ".join(ci_adapter.split())
    normalized_merge_actuator = " ".join(merge_actuator.split())
    require(
        (
            "return the complete validated title/body pair, authorized text surface, "
            "and review-input manifest"
        )
        in normalized_writer
        and "Do not mutate the forge or verify stored/rendered state"
        in normalized_writer,
        "writer content-only terminal boundary drift",
    )
    require(
        "tricritical:loop" in writer
        and "exact candidate title/body bytes" in normalized_writer
        and "bare `clean` hand-back status" in normalized_writer
        and "no forge or source authority" in normalized_writer,
        "writer independent review gate drift",
    )
    for requirement in (
        "standalone validation proves manifest, body, and local Git self-consistency",
        "does not prove the live pull request identity",
        "detects content drift; it does not authenticate the manifest's source",
        "Noncurrent Stack rows remain caller-supplied observations",
        (
            "deterministic body generator, pathname classifier, Stack-discovery "
            "adapter, GitHub observer, or GitHub Action"
        ),
        "The first-100 presentation is a file-count bound, not a body-size guarantee",
    ):
        require(
            requirement in normalized_writer,
            f"writer reconciliation boundary drift: {requirement}",
        )
    for requirement in (
        (
            "schema v3 supports only GitHub's confirmed "
            "`diff-<sha256(target path)>` anchor convention"
        ),
        "stop if GitHub renders another anchor",
        "unique merge base to the exact pushed head",
        "no second truncation or shortening fallback",
    ):
        require(
            requirement in normalized_navigation,
            f"writer navigation boundary drift: {requirement}",
        )
    for requirement in (
        "serializes only cooperating processes that share the same local receipt root",
        "does not serialize another machine, user, bot, automation, or GitHub actor",
        "Classify an unchanged candidate as `no-op` before invoking the updater",
        "not updater success",
    ):
        require(
            requirement in normalized_publisher,
            f"publisher reconciliation boundary drift: {requirement}",
        )
    require(
        "hard security gate" in writer
        and "hard security gate" in normalized_body_contract
        and "Never quote, echo, preserve, or republish it" in normalized_body_contract
        and "suspected credential" in publisher,
        "PR text secret blocker drift",
    )
    require(
        "Snapshot/orientation" in feedback_skill
        and "stop before step 2" in feedback_skill
        and all(
            forbidden in feedback_skill
            for forbidden in (
                "no disposition",
                "adjudication",
                "revision",
                "checkpoint",
                "interaction",
                "publication",
                "mutation authority",
            )
        ),
        "feedback snapshot mode drift",
    )
    require(
        "upstream `github:gh-fix-ci`" in normalized_ci_adapter
        and "GitHub Actions only" in normalized_ci_adapter
        and "separate, explicit mutation authority" in normalized_ci_adapter
        and all(
            forbidden in normalized_ci_adapter
            for forbidden in (
                "PR title/body",
                "readiness changes",
                "comments",
                "thread resolution",
                "merge actuation",
                "Git/ref publication",
            )
        ),
        "gh-fix-ci adapter authority drift",
    )
    require(
        "`internal:merge-actuator` owns two separate leaves"
        in normalized_merge_actuator
        and "`merge-inspection` is read-only" in normalized_merge_actuator
        and "sole `merge-write` authority" in normalized_merge_actuator
        and "execute at most once" in normalized_merge_actuator
        and "never retry an ambiguous possible-mutation result"
        in normalized_merge_actuator
        and "reread, head-bound merge receipt" in normalized_merge_actuator
        and all(
            forbidden in normalized_merge_actuator
            for forbidden in (
                "PR text",
                "Git refs",
                "post comments",
                "resolve threads",
                "start review loops",
                "delete branches",
                "deploy",
            )
        ),
        "merge actuator authority drift",
    )
    validate_candidate_runtime_behaviors(root)


def semantic_release_paths(root: Path) -> tuple[str, ...]:
    return tuple(
        sorted(
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file()
            and path.relative_to(root).as_posix() not in CONTENT_LOCK_EXCLUSIONS
        )
    )


class ContentLockWriteSnapshot(NamedTuple):
    plugin_entries: tuple[tuple[str, InputEntry], ...]
    eval_entries: tuple[tuple[str, InputEntry], ...]
    atlas_entries: tuple[tuple[str, InputEntry], ...]
    external_topologies: tuple[tuple[str, InputEntry], ...]
    retirement_ledger: InputEntry
    lock_parent: InputEntry
    lock_entry: InputEntry


def capture_external_topologies(
    repo_root: Path,
) -> tuple[tuple[str, InputEntry], ...]:
    relatives = {Path("plugins")}
    for relative in EXTERNAL_TOPOLOGY_RELATIVES:
        relatives.update((relative.parent, relative))
    return tuple(
        (
            relative.as_posix(),
            capture_input_entry(
                repo_root / relative,
                error_type=ContractError,
            ),
        )
        for relative in sorted(relatives, key=lambda path: path.as_posix())
    )


def capture_content_lock_write_snapshot(
    repo_root: Path,
) -> ContentLockWriteSnapshot:
    root = locate_plugin(repo_root)
    destination = repo_root / CONTENT_LOCK_RELATIVE
    return ContentLockWriteSnapshot(
        plugin_entries=snapshot_tree(root, error_type=ContractError),
        eval_entries=snapshot_tree(
            repo_root / EVAL_RELATIVE,
            error_type=ContractError,
        ),
        atlas_entries=snapshot_tree(
            repo_root / ATLAS_RELEASE_RELATIVE,
            error_type=ContractError,
        ),
        external_topologies=capture_external_topologies(repo_root),
        retirement_ledger=capture_input_entry(
            repo_root / RETIREMENT_LEDGER_RELATIVE,
            error_type=ContractError,
        ),
        lock_parent=capture_input_entry(
            destination.parent,
            error_type=ContractError,
        ),
        lock_entry=capture_input_entry(
            destination,
            error_type=ContractError,
        ),
    )


def require_content_lock_write_snapshot_unchanged(
    repo_root: Path,
    snapshot: ContentLockWriteSnapshot,
    ignored_paths: frozenset[Path] = frozenset(),
) -> None:
    observed = capture_content_lock_write_snapshot(repo_root)
    expected = snapshot
    if ignored_paths:
        root = locate_plugin(repo_root)
        ignored_relatives = {
            path.relative_to(root).as_posix()
            for path in ignored_paths
            if path.is_relative_to(root)
        }
        observed = observed._replace(
            plugin_entries=tuple(
                entry
                for entry in observed.plugin_entries
                if entry[0] not in ignored_relatives
            )
        )
        expected = expected._replace(
            plugin_entries=tuple(
                entry
                for entry in expected.plugin_entries
                if entry[0] not in ignored_relatives
            )
        )
    require(
        observed == expected,
        "validated inputs changed before generated artifact replacement",
    )


def _snapshot_entries(snapshot: ContentLockWriteSnapshot) -> dict[str, InputEntry]:
    return dict(snapshot.plugin_entries)


def _projection_replacement_plan(
    root: Path,
    snapshot: ContentLockWriteSnapshot,
) -> dict[Path, tuple[bytes, int]]:
    entries = _snapshot_entries(snapshot)
    source_entry = entries.get(MARKDOWN_AUTHORING_SOURCE)
    require(
        source_entry is not None
        and source_entry.kind == "regular"
        and source_entry.mode is not None
        and source_entry.sha256 is not None,
        "canonical Markdown authoring source snapshot is invalid",
    )
    source = read_bytes(root, MARKDOWN_AUTHORING_SOURCE)
    require(
        hashlib.sha256(source).hexdigest() == source_entry.sha256,
        "canonical Markdown authoring source changed after snapshot",
    )
    replacements: dict[Path, tuple[bytes, int]] = {}
    for skill, local_path in MARKDOWN_AUTHORING_PROJECTIONS.items():
        relative = f"skills/{skill}/{local_path}"
        entry = entries.get(relative)
        require(
            entry is not None and entry.kind == "regular" and entry.mode is not None,
            f"writer-local Markdown authoring projection snapshot is invalid: {skill}",
        )
        replacements[root / relative] = (source, entry.mode)
    return replacements


def _projected_plugin_entries(
    snapshot: ContentLockWriteSnapshot,
    replacements: dict[Path, tuple[bytes, int]],
    root: Path,
) -> tuple[tuple[str, InputEntry], ...]:
    entries = _snapshot_entries(snapshot)
    for path, (content, mode) in replacements.items():
        relative = path.relative_to(root).as_posix()
        entries[relative] = InputEntry(
            "regular", mode, hashlib.sha256(content).hexdigest()
        )
    return tuple(sorted(entries.items()))


def write_markdown_projections(
    repo_root: Path,
    *,
    snapshot: ContentLockWriteSnapshot | None = None,
) -> None:
    root = locate_plugin(repo_root)
    if snapshot is None:
        snapshot = capture_content_lock_write_snapshot(repo_root)
    replacements = _projection_replacement_plan(root, snapshot)
    expected = snapshot._replace(
        plugin_entries=_projected_plugin_entries(snapshot, replacements, root)
    )

    def recheck(temporary_paths: frozenset[Path]) -> None:
        require_content_lock_write_snapshot_unchanged(
            repo_root, snapshot, temporary_paths | frozenset(replacements)
        )

    def verify() -> None:
        require(
            capture_content_lock_write_snapshot(repo_root) == expected,
            "validated inputs changed during Markdown authoring projection replacement",
        )
        validate_markdown_authoring_projections(root)

    replace_generated_artifacts(
        repo_root,
        replacements,
        recheck=recheck,
        verify=verify,
    )


def content_lock_document_from_snapshot(
    snapshot: ContentLockWriteSnapshot,
) -> dict:
    files = {
        relative: entry.sha256
        for relative, entry in snapshot.plugin_entries
        if relative != "."
        and entry.kind == "regular"
        and relative not in CONTENT_LOCK_EXCLUSIONS
    }
    require(
        all(
            isinstance(digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
            for digest in files.values()
        ),
        "semantic content lock snapshot digest is invalid",
    )
    return {
        "schema_version": 1,
        "algorithm": "sha256",
        "files": files,
    }


def content_lock_document(root: Path) -> dict:
    return {
        "schema_version": 1,
        "algorithm": "sha256",
        "files": {
            relative: hashlib.sha256((root / relative).read_bytes()).hexdigest()
            for relative in semantic_release_paths(root)
        },
    }


def write_content_lock(
    repo_root: Path,
    root: Path | None = None,
    *,
    snapshot: ContentLockWriteSnapshot | None = None,
) -> None:
    located_root = locate_plugin(repo_root)
    if root is not None:
        require(root.resolve() == located_root, "Mergecraft plugin root drift")
    if snapshot is None:
        snapshot = capture_content_lock_write_snapshot(repo_root)
    lock_path = repo_root / CONTENT_LOCK_RELATIVE
    require(
        snapshot.lock_parent.kind == "directory" and not lock_path.parent.is_symlink(),
        "semantic content lock parent is invalid",
    )
    require(
        snapshot.lock_entry.kind in {"missing", "regular"},
        "semantic content lock is not a regular file",
    )
    lock_content = (
        json.dumps(
            content_lock_document_from_snapshot(snapshot),
            indent=2,
        )
        + "\n"
    ).encode("utf-8")
    lock_mode = (
        snapshot.lock_entry.mode if snapshot.lock_entry.mode is not None else 0o644
    )
    replacements = {lock_path: (lock_content, lock_mode)}

    def recheck(temporary_paths: frozenset[Path]) -> None:
        require_content_lock_write_snapshot_unchanged(
            repo_root, snapshot, temporary_paths
        )

    def verify() -> None:
        require(
            snapshot_tree(
                located_root,
                error_type=ContractError,
            )
            == snapshot.plugin_entries
            and snapshot_tree(
                repo_root / EVAL_RELATIVE,
                error_type=ContractError,
            )
            == snapshot.eval_entries
            and snapshot_tree(
                repo_root / ATLAS_RELEASE_RELATIVE,
                error_type=ContractError,
            )
            == snapshot.atlas_entries
            and capture_external_topologies(repo_root)
            == snapshot.external_topologies
            and capture_input_entry(
                repo_root / RETIREMENT_LEDGER_RELATIVE,
                error_type=ContractError,
            )
            == snapshot.retirement_ledger,
            "validated inputs changed during semantic content lock replacement",
        )
        for path, (content, mode) in replacements.items():
            replacement = capture_input_entry(path, error_type=ContractError)
            require(
                replacement
                == InputEntry(
                    "regular",
                    mode,
                    hashlib.sha256(content).hexdigest(),
                ),
                "generated Mergecraft artifact replacement identity is invalid",
            )

    replace_generated_artifacts(
        repo_root,
        replacements,
        recheck=recheck,
        verify=verify,
    )


def validate_content_lock(repo_root: Path, root: Path) -> None:
    lock = load_repository_json(repo_root, CONTENT_LOCK_RELATIVE)
    require(isinstance(lock, dict), "semantic content lock must be an object")
    require(
        set(lock) == {"schema_version", "algorithm", "files"},
        "semantic content lock fields drift",
    )
    require(
        type(lock["schema_version"]) is int and lock["schema_version"] == 1,
        "semantic content lock schema version drift",
    )
    require(lock["algorithm"] == "sha256", "semantic content lock algorithm drift")
    files = lock["files"]
    require(
        isinstance(files, dict) and set(files) == set(semantic_release_paths(root)),
        "semantic content lock inventory drift",
    )
    require(
        all(
            isinstance(digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
            for digest in files.values()
        ),
        "semantic content lock digest is invalid",
    )
    require(lock == content_lock_document(root), "semantic content lock mismatch")


def validate(
    repo_root: Path,
    selected_skill: str | None = None,
    *,
    source_stage: bool = False,
    check_content_lock: bool | None = None,
    check_projections: bool = True,
    check_markdown_evidence: bool = True,
    check_feedback_evidence: bool = True,
    check_relation_evidence: bool = True,
    emit_success: bool = True,
) -> None:
    root = locate_plugin(repo_root)
    diagnostics = []
    validate_tree_entries(root)
    validate_topology(root)
    validate_no_compatibility_shims(root)
    validate_inventories(root)
    if check_projections:
        validate_markdown_authoring_projections(root)
    validate_serialized_files(root, source_stage=source_stage)
    validate_markdown_authoring_eval_corpus(root)
    if check_markdown_evidence:
        diagnostics.extend(
            validate_markdown_authoring_evidence(root, source_stage=source_stage)
        )
    validate_manifests(root)
    # Source-stage Atlas validation proves the candidate's public source shape.
    # Adapter YAML is a release-only concern and may require an optional parser.
    if not source_stage:
        validate_adapters_and_frontmatter(root)
    validate_readme_projection(root)
    validate_links_and_call_projection(root)
    validate_portability(root)
    validate_atlas_split(repo_root, root)
    validate_external_eval_tree(repo_root, source_stage=source_stage)
    if check_relation_evidence:
        diagnostics.extend(
            validate_relation_evidence(repo_root, source_stage=source_stage)
        )
    validate_retirement_contribution_ledger(repo_root, root)
    validate_behavior_corpus(repo_root)
    validate_merge_eval_isolation(repo_root)
    validate_raw_skill_eval_isolation(repo_root)
    validate_writer_publisher_trigger_evals(repo_root)
    validate_runtime_contracts(root)
    if check_feedback_evidence:
        try:
            validate_feedback_response_evidence(repo_root)
        except FeedbackEvidenceError as error:
            raise ContractError(f"feedback response evidence: {error}") from error
    if check_content_lock is None:
        check_content_lock = not source_stage
    if check_content_lock:
        validate_content_lock(repo_root, root)
    if emit_success:
        for diagnostic in diagnostics:
            print(diagnostic)
    if selected_skill is not None and emit_success:
        require(selected_skill in PUBLIC_SKILLS, "unknown public skill")
        print(f"Mergecraft quick validation passed: {selected_skill}")
    elif selected_skill is None and emit_success:
        print("Mergecraft contract validation passed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("--skill", choices=PUBLIC_SKILLS)
    writing = parser.add_mutually_exclusive_group()
    writing.add_argument("--write-content-lock", action="store_true")
    writing.add_argument("--write-markdown-projections", action="store_true")
    add_context_arguments(
        parser,
        source_stage_help="validate an unpinned public candidate without accepting it as a release",
    )
    args = parser.parse_args()
    context = None
    try:
        try:
            repository = Path(os.path.abspath(args.repository.expanduser()))
        except RuntimeError as error:
            raise ContractError(str(error)) from error
        context = prepare_context_if_requested(
            parser,
            args,
            repository,
            writing=args.write_content_lock or args.write_markdown_projections,
        )
        if args.write_content_lock or args.write_markdown_projections:
            snapshot = capture_content_lock_write_snapshot(repository)
            validate(
                repository,
                args.skill,
                source_stage=args.source_stage,
                check_content_lock=False,
                check_projections=not args.write_markdown_projections,
                check_markdown_evidence=not args.write_markdown_projections,
                check_feedback_evidence=not args.write_markdown_projections,
                check_relation_evidence=not args.write_markdown_projections,
                emit_success=False,
            )
            require_content_lock_write_snapshot_unchanged(repository, snapshot)
            if args.write_markdown_projections:
                write_markdown_projections(repository, snapshot=snapshot)
            else:
                write_content_lock(repository, snapshot=snapshot)
        with contextlib.redirect_stdout(
            sys.stderr if context is not None else sys.stdout
        ):
            validate(
                repository,
                args.skill,
                source_stage=args.source_stage,
                check_content_lock=False if args.write_markdown_projections else None,
                check_markdown_evidence=not args.write_markdown_projections,
                check_feedback_evidence=not args.write_markdown_projections,
                check_relation_evidence=not args.write_markdown_projections,
                emit_success=not args.write_markdown_projections,
            )
    except (
        AgentPluginContractError,
        ContractError,
        FileNotFoundError,
        RefreshTransactionError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        YAML_ERROR,
    ) as error:
        print(f"Mergecraft contract validation failed: {error}", file=sys.stderr)
        return 1
    if args.write_content_lock:
        print("Mergecraft semantic content lock updated")
    elif args.write_markdown_projections:
        print("Mergecraft Markdown authoring projections updated")
    if context is not None:
        return check_context_if_requested(context, "mergecraft")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
