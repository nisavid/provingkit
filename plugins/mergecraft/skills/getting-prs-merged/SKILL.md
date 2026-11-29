---
name: getting-prs-merged
description: Use when the operator explicitly requests a GitHub branch or PR merge outcome. A merge closeout may invoke the readiness owner as a guarded continuation when repository policy permits; use the readiness skill directly for readiness-only requests. Do not use for description, review, status, check, comment, draft, or publication work without merge.
---

# Getting PRs Merged

## Ownership

Name exact routes at first handoff. [getting-prs-ready-for-review](../getting-prs-ready-for-review/SKILL.md)
owns readiness; [addressing-pr-review-feedback](../addressing-pr-review-feedback/SKILL.md)
feedback; the imported `review-loop` operation (`tricritical:loop`) owns fresh
cycles; the
[`focused-ci` operation](references/gh-fix-ci-adapter.md) focused Actions; and
the imported `remote-ref-deletion` operation
(`versionkeeping:checkpointing-and-publishing-git-work`) separately authorized
post-merge cleanup.
This skill owns the `merge-outcome` and delegates the single authorized write
to the [`merge-actuation` operation](references/merge-actuator.md). It also owns the
CodeRabbit request decision and delegates its write to the
[`coderabbit-top-level-comment` actuator](scripts/post_coderabbit_comment.py).
PR text, Git/ref publication, feedback leaves, other comments, and deployment
remain outside.

Title/body-only work uses `writing-reviewable-pr-descriptions`; explicit mutation
authority adds `publishing-reviewable-prs`. Review-only work performs no closeout
mutation and reports findings or missing evidence before PR status.

## Workflow

Read [caller continuation](references/caller-continuation.md) before the first
owner handoff. Its invocation boundaries preserve the ongoing authorized task.

1. Bind repository/checkout, PR or intended base/branch, pushed OIDs, head
   repository/owner, draft, and target. Before mutation, bind policy, feedback,
   checks, approvals, merge method/protection/authority, deployment, and cleanup.
   Use `merge-inspection` only for this read-only merge-state acquisition.
2. If no PR exists, bind the missing-PR state and repository policy. When
   repository policy permits and readiness authority is available, invoke
   [getting-prs-ready-for-review](../getting-prs-ready-for-review/SKILL.md)
   through its `readiness-outcome` operation as the next operation. It owns
   checkpoint, publication, and guarded ready
   actuation; this coordinator does not perform those writes. Consume only its
   `ready`, `blocked`, or `ambiguous` result, then start a fresh merge
   invocation from live state after `ready`. If readiness authority is absent
   or the operation cannot be invoked safely, return the terminal
   `readiness-handoff` naming the bound target and gate.
3. Acquire a complete head-bound feedback snapshot through the read-only
   `feedback-acquisition` capability implemented by
   `addressing-pr-review-feedback/scripts/review_feedback_state.py`. Retain any
   prior feedback outcome, dispositions, source/head bindings, and receipts.
   Revalidate their applicability against the fresh complete acquisition; use
   `--typed-epoch` when the orientation summary lacks exact source identity or
   revision evidence. This coordinator checks evidence continuity only;
   classification and adjudication remain with the feedback owner.
   For new or changed source feedback, missing disposition coverage, or stale
   or uncertain completion evidence, invoke
   [addressing-pr-review-feedback](../addressing-pr-review-feedback/SKILL.md)
   through its `feedback-outcome` operation in author-outcome mode when the
   caller has authorized the required source and feedback work. Carry the
   original scope and separate revision, publication, and interaction authority;
   merge authority alone grants none of them. The feedback owner performs its
   adjudication, revision, publication, and response handoffs. Continue the
   authorized task across that ownership boundary without asking for another
   instruction. Consume its declared `addressed` or `blocked` result.
   After `addressed`, start a fresh merge invocation that rereads all live state,
   including remaining feedback, head, checks, and approvals, and carries the
   returned dispositions and receipts into the revalidation above. `addressed`
   means the scoped feedback work completed; it does not establish merge readiness.
   Use [CodeRabbit request](#coderabbit-request) to assess a repository-required
   hosted review of the current head or a remaining CodeRabbit review,
   approval, or thread gate.
   When complete fresh evidence accounts for all source feedback and only a
   standing reviewer-owned approval or thread-resolution gate remains, and
   CodeRabbit request selects no command for it, report that actual gate and
   wait for its owner. Unchanged `CHANGES_REQUESTED`,
   `review_not_approved`, or unresolved-thread metadata alone never repeats
   author work, fixes, or replies. Those gates still prevent merge. A new or
   changed source or stale applicability still returns to the feedback owner;
   a prior `addressed` result never covers it automatically.
   A `snapshot` result is read-only and cannot satisfy this continuation.
   If required authority is absent or the result is `blocked` or `snapshot`,
   return one terminal `feedback-handoff` naming the owner and bound gate. Operator
   decisions, ambiguity, unknown effects, and unsupported results keep the
   affected work gated; never retry a possible mutation to obtain success.
4. Consume the current complete feedback, checks, approvals, and mergeability
   state for ordinary merge closeout; do not start or wrap `tricritical:loop`.
   If the operator explicitly requests fresh review-and-revise, or policy
   requires it, terminate this invocation with an exact handoff to
   `tricritical:loop`. A bare `clean` terminal permits a fresh merge-closeout
   invocation, which rereads all live state. Every other terminal remains
   blocked; `clean / degraded` never satisfies a required bare `clean`.
5. If the PR is draft or otherwise not review-ready, refresh policy and
   readiness authority. When policy permits, invoke the `readiness-outcome`
   operation as the next operation and consume only its `ready`, `blocked`, or
   `ambiguous` result. After `ready`, start a fresh merge invocation that
   rereads live state; readiness still owns `pr-readiness-write` and its
   publication audit. If readiness cannot be invoked safely, return the
   terminal `readiness-handoff`. Use `check-inspection` for the read-only
   required-Actions state; route failed required Actions through `focused-ci`
   only after a fresh merge invocation observes a review-ready PR.
6. When changed contribution intent or the planned merge has unresolved Issue
   closure consequences, use
   [Maintain Issue–PR Relations](../maintaining-issue-pr-relations/SKILL.md)
   with this task's existing observations and plan. Account for native links
   and relevant closing keywords; a link alone is not completion evidence.
   Resolve applicable relation/closure gates before merge, consuming any
   returned publication handoff through its existing owner before the audit
   below. A relation-publication receipt does not replace canonical publication
   evidence. Reuse a verified unchanged result; do not rediscover pairs or
   refresh settings just because readiness returned or merge inspection restarted.
   When canonical publication evidence applies, call
   [publishing-reviewable-prs](../publishing-reviewable-prs/SKILL.md) for a
   read-only audit and require the authoritative latest receipt to match live
   state before merge actuation. Do not substitute an older matching receipt.
7. Refresh policy, feedback, checks, approvals, base/head, and mergeability.
   When every gate and authority passes, call `merge-actuation` once
   with the exact repository, PR, base, head SHA, and selected method. Consume
   only its reread, head-bound `merged`, `blocked`, or `ambiguous` terminal; do
   not retry an ambiguous possible-mutation result.
   After verified merge, carry candidate Issue completions from the retained
   relation context to the ongoing caller. When Issue completion is within its
   authorized task, the caller uses the repository's Issue workflow to read
   each candidate Issue's current contract and state, including candidates with
   unfinished gates. A cached setting and a verified merge establish neither
   post-merge Issue state nor what caused a closure. Reuse the setting without
   another lookup; report Issue state only from the new Issue observation.
   Explicitly close an open Issue only when every current gate is evidenced,
   then independently verify its state. Leave open Issues with partial work or
   remaining deployment or acceptance gates open. Report an unexpected closed
   state for its owner's decision; do not reopen without authority. A Development
   link or merged PR alone is not completion evidence.
8. When remote-ref deletion is authorized, return one terminal cleanup handoff
   to `operation:remote-ref-deletion` and stop. It requires verified merge plus
   separate repository/operator authorization bound to exact remote, full ref,
   and expected SHA. The caller invokes it separately from live state; this
   coordinator never performs cleanup. Missing authority leaves cleanup gated,
   not merge. Hand deployment to its repository-defined owner.

## CodeRabbit request

Never post `@coderabbitai approve`, in any repository and whoever authored the
pull request: it can satisfy an approval requirement with no review of the
head. From live state, assess any repository-required hosted review of the
current head and any missing policy-required CodeRabbit review or approval.

Count the current head as reviewed by CodeRabbit only when CodeRabbit's own
report for that head says a review of it completed. A passing check is not
that report: skipped and rate-limited reviews can pass too. First set aside
any report CodeRabbit produced for a `resolve` or `approve` command; it says
the command was performed, not that a review ran. Then read every remaining
CodeRabbit report for the head, not only the latest:

- **Reviewed:** a report says a review of the head completed.
- **In progress:** a report says a review is queued or running.
- **Unreviewed:** every report ended without a completed review, such as a
  skipped, paused, or rate-limited one.
- **Unknown:** CodeRabbit left no report for the head, or a report fits none
  of these. A missing report is not evidence that no review ran.

A head can be reviewed and also have a review in progress. "Has not reviewed"
means any state other than reviewed. An empty `COMMENTED` review is a thread
reply, not a review of the head.

Current reports, as observed on GitHub with CodeRabbit Cloud; recheck them
when they look different:

- By default CodeRabbit reports each review as a check run named `CodeRabbit`
  from the `coderabbitai` app. A completed review ends `success`, and its
  summary gives the result `Review completed`; skipped and rate-limited
  reviews end `skipped` or `neutral`. A run can also end `skipped` with
  `No files to review`, or `success` with `Prior review carried forward`;
  neither is a completed review of the head. The `CodeRabbit Security` check
  run says nothing about review.
- With `reviews.review_progress` off, or as the check run's documented
  fallback, CodeRabbit posts a `CodeRabbit` commit status instead. Read its
  whole status history the same way; `Review in progress` followed by another
  status is one review that ended in that status. One head can carry both.
- A command's report has looked like the commit status
  `Approve command performed: Comments resolved. Approval completed`.

Then select:

- When CodeRabbit has not reviewed the current head and Greptile has approved
  that head, the hosted-review requirement is met. Say so in the report and
  select no CodeRabbit command to meet it. Greptile's approval is a standing
  approving pull-request review of that head; its passing check or status is
  not one. Assess any separate CodeRabbit review requirement independently.
- When the head is unreviewed, no review is in progress, no push is pending,
  and a gate still requires review of the current head, select
  `@coderabbitai review`, unless CodeRabbit's report found no files to review
  or carried a prior review forward, or CodeRabbit already replied
  `Already reviewed the last commit` for this head; then post nothing and
  report that report or reply as the gate.
- When the head is reviewed, at least one CodeRabbit thread is unresolved,
  and each unresolved CodeRabbit thread carries a finding whose revalidated
  disposition is `follow-up outside scope` and whose deferral the operator
  accepted in their own words, those threads may be resolved one thread at a
  time: in the thread with `@coderabbitai resolve` (preferred) or by hand. A
  reply under the operator's login may be an agent's, and CodeRabbit's
  agreement is not acceptance either. Never post `resolve` as a top-level
  comment, which resolves every CodeRabbit thread at once and can produce an
  approval. This procedure resolves no thread itself; its actuator posts only
  top-level comments. Post nothing, and report each such thread and how it
  may be resolved.
- To clear a stale CodeRabbit changes-requested review that no open thread
  still supports: when the head is reviewed, no review is in progress, no
  push is pending, no review thread from any reviewer is unresolved, and that
  changes-requested review remains, select `@coderabbitai full review`,
  within CodeRabbit's hourly review allowance. Post at most one per head: if a
  `@coderabbitai full review` comment was already posted on the pull request
  after this head SHA first became the pull request's head, by anyone, post
  nothing and report the stale review as the gate.
- Otherwise post nothing and report what holds the gate: a review in progress,
  an unknown review state, a pending push, an unresolved thread without an
  accepted deferral (name the operator decision it needs), a spent hourly
  review allowance, or a CodeRabbit review or approval that no command this
  section permits can supply.

For a selected `@coderabbitai review` or `@coderabbitai full review`, this
coordinator is the semantic writer for the top-level pull-request
conversation-comment body. Read the generated
[GitHub Markdown authoring contract](references/github-markdown-authoring.md),
compose compatible consumer instructions, own valid GFM and the exact body
bytes, and stop on a material conflict. Check readiness and any explicit
operator or repository limit, and require explicit authority for one
top-level comment. Bind PR/base/head and head repository/owner,
caller-supplied expected authenticated login, bytes, and SHA-256. Use the
helper once; independently verify the active login, then reread ID/URL, PR,
head, author, body, and timestamp. Possible-mutation timeout is ambiguous: do not retry. It cannot
edit PR text, feedback, CI, or merge.

## Stop conditions

Route actionable feedback through step 3. Stop for an unresolved feedback gate,
unsatisfied loop terminal, missing gate/authority, drift, conflicts, ambiguity,
or unresolved ownership. Green checks never replace complete feedback.

Return PR URL/final head, publication audit evidence, merge receipt or blocker,
cleanup receipt/gate, and any deployment handoff.

Return the retained task relation context, or explicit absence, with every
terminal result. Carry the [relation result contract](../maintaining-issue-pr-relations/SKILL.md#procedure):
plan identity, per-pair results, pending handoffs or verified receipts, original
setting observation metadata, read counts, limitations, and unresolved gates.
Preserve that context for the caller to resume pending work without rediscovery
or renewing observation timestamps. Keep relation-publication receipts distinct
from canonical publication evidence.
