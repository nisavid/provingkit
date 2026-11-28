#!/usr/bin/env python3
"""Read-only audit and reconciliation for reviewable-PR publication receipts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from publication_receipts import (
    AuditResult,
    audit_publication,
    prepare_receipt_ledger,
    prepare_receipt_store,
    receipt_ledger_lock,
    record_reconciliation,
    verified_transition,
)
from publication_support import expected_identity as _expected_identity
from publication_support import validate_pr_content
from reviewable_pr_state import (
    ExpectedIdentity,
    PublicationError,
    stored_pr,
)

WRITER_SCRIPTS = (
    Path(__file__).parents[2] / "writing-reviewable-pr-descriptions/scripts"
)
if str(WRITER_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(WRITER_SCRIPTS))
from change_navigation.review_input import (  # noqa: E402
    ReviewInputError,
    bind_review_input,
    load_review_input,
)
from change_navigation.bot_body import BotBodyError, authored_body  # noqa: E402
from change_navigation.categories import STACK_TAXONOMY_NOTE  # noqa: E402
from change_navigation.parsing import (  # noqa: E402
    extract_leading_details,
    source_lines,
)
from change_navigation.sensitive_content import suspected_secret_error  # noqa: E402
from change_navigation.types import classify_disclosures  # noqa: E402


def _expected(args: argparse.Namespace) -> ExpectedIdentity:
    return _expected_identity(
        repository=args.repository,
        pr_number=args.pr,
        base=args.base,
        base_oid=args.base_oid,
        head=args.head,
        head_oid=args.head_oid,
        head_owner=args.head_owner,
        head_repository=args.head_repository,
    )


def audit(
    *, expected: ExpectedIdentity, receipt_directory: Path | None = None
) -> AuditResult:
    """Return verified, drift, or unavailable without mutating local or forge state."""

    live: dict[str, Any] = {}

    def read_live() -> dict[str, Any]:
        live.update(stored_pr(expected.repository, expected.pr_number))
        return live

    result = audit_publication(
        root=receipt_directory,
        expected=expected,
        read_live=read_live,
    )
    if result.status != "verified" or result.receipt is None:
        return result
    try:
        authored = authored_body(
            str(live["body"]),
            expected_sha256=result.receipt.final_state.body_sha256,
        )
    except (BotBodyError, KeyError):
        return result
    if _diff_block_carries_stack_note(authored):
        return AuditResult(
            status="drift",
            receipt=result.receipt,
            reason=(
                "live Diff disclosure carries the Stack taxonomy note, whose FILES "
                "notation the Diff block does not use; republish the description "
                "through the writer"
            ),
        )
    return result


def _diff_block_carries_stack_note(body: str) -> bool:
    blocks = extract_leading_details(source_lines(body))
    return any(
        label == "DIFF" and STACK_TAXONOMY_NOTE in block
        for label, block in zip(classify_disclosures(blocks), blocks)
    )


def _validate_live_state(
    *, expected: ExpectedIdentity, title: str, body: str, review_input_path: Path
) -> tuple[int, str, str]:
    try:
        manifest = load_review_input(review_input_path)
        body_sha256 = str(manifest.raw["candidate"]["body_sha256"])
        authored = authored_body(body, expected_sha256=body_sha256)
        bind_review_input(
            manifest,
            repository=expected.repository,
            pr_number=expected.pr_number,
            base=expected.base,
            base_oid=expected.base_oid,
            head=expected.head,
            head_oid=expected.head_oid,
            head_owner=expected.head_owner,
            head_repository=expected.head_repository,
            title=title,
            body=authored,
            git_repository=Path.cwd(),
        )
        review_input_version = int(manifest.raw["version"])
        review_input_sha256 = manifest.content_sha256
    except (ReviewInputError, BotBodyError) as error:
        raise PublicationError(f"review input drift: {error}") from error
    validate_pr_content(
        authored,
        expected.repository,
        expected.pr_number,
        title,
        review_input_path,
    )
    return review_input_version, review_input_sha256, body_sha256


def reconcile(
    *,
    expected: ExpectedIdentity,
    receipt_directory: Path | None = None,
    review_input_path: Path,
):
    """Create an irreversible reconciled-unreceipted receipt for exact live state."""

    receipt_root = prepare_receipt_store(receipt_directory)
    prepare_receipt_ledger(receipt_root, expected)
    with receipt_ledger_lock(receipt_root, expected) as lease:
        first = stored_pr(expected.repository, expected.pr_number)
        body = first.get("body")
        if not isinstance(body, str):
            raise PublicationError("PR body is unreadable")
        title = first.get("title")
        if not isinstance(title, str):
            raise PublicationError("PR title is unreadable")
        if any(suspected_secret_error(value) is not None for value in (title, body)):
            raise PublicationError(
                "existing PR publication text contains a suspected credential or "
                "secret; reconciliation is blocked pending authorized removal and "
                "rotation"
            )
        review_input_schema_version, review_input_sha256, body_sha256 = (
            _validate_live_state(
                expected=expected,
                title=title,
                body=body,
                review_input_path=review_input_path,
            )
        )
        second = stored_pr(expected.repository, expected.pr_number)
        second_body = second.get("body")
        if not isinstance(second_body, str):
            raise PublicationError("PR body is unreadable")
        if suspected_secret_error(second_body) is not None:
            raise PublicationError(
                "existing PR publication text contains a suspected credential or "
                "secret; reconciliation is blocked pending authorized removal and "
                "rotation"
            )
        try:
            first_owned = {
                **first,
                "body": authored_body(body, expected_sha256=body_sha256),
            }
            second_owned = {
                **second,
                "body": authored_body(second_body, expected_sha256=body_sha256),
            }
        except BotBodyError as error:
            raise PublicationError(
                "live PR state changed during reconciliation; no receipt was written"
            ) from error
        if second_owned != first_owned:
            raise PublicationError(
                "live PR state changed during reconciliation; no receipt was written"
            )
        transition = verified_transition(
            expected=expected,
            operation="reconcile",
            preimage=first,
            final_reread=second,
            review_input_schema_version=review_input_schema_version,
            review_input_sha256=review_input_sha256,
            review=None,
            candidate=None,
            preimage_body_sha256=body_sha256,
            final_body_sha256=body_sha256,
        )
        return record_reconciliation(
            root=receipt_root, transition=transition, lease=lease
        )


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repository", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--base", required=True)
    parser.add_argument("--base-oid", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--head-oid", required=True)
    parser.add_argument("--head-owner", required=True)
    parser.add_argument("--head-repository", required=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    audit_parser = subparsers.add_parser("audit")
    _add_common(audit_parser)
    reconcile_parser = subparsers.add_parser("reconcile")
    _add_common(reconcile_parser)
    reconcile_parser.add_argument("--review-input", required=True, type=Path)
    args = parser.parse_args()
    try:
        expected = _expected(args)
        if args.operation == "audit":
            result = audit(expected=expected)
            print(json.dumps(result.as_json(), sort_keys=True))
            return 0 if result.status == "verified" else 1
        receipt = reconcile(
            expected=expected,
            receipt_directory=None,
            review_input_path=args.review_input,
        )
    except PublicationError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(json.dumps(receipt.summary("reconciled-unreceipted"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
