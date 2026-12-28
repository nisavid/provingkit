---
name: graphite
description: >-
  Use when working with Graphite `gt` stacks: creating or tracking stacked
  branches, navigating or reparenting a stack, restacking, submitting or
  updating stacked PRs, fixing Graphite metadata, or diagnosing stack ancestry
  and publication state.
---

# Graphite Stacks

## Boundary

Graphite owns stack topology, ancestry operations, restacking, submission, and
temporary draft transport only. The imported `git-ref-push` operation
(`versionkeeping:checkpointing-and-publishing-git-work`) owns commit/push safety.
[Publishing Reviewable PRs](../publishing-reviewable-prs/SKILL.md) immediately
owns canonical title/body and readiness repair; its writer owns content.

Do not maintain another PR-body format. `gt submit` is only draft transport;
complete it before invoking
[Publishing Reviewable PRs](../publishing-reviewable-prs/SKILL.md); the
publisher never wraps it. Publication requires verified canonical bodies.
The submit-draft path calls only the publisher's `pr-text-write`,
`pr-readiness-write`, and `publication-audit` operations; it does not inherit
every publisher mode and cannot mint provenance by reconciliation.

## Establish Live State

Before mutation, run `git status --short --branch`, `gt log short`, and `gt trunk`.
Bind branch, parent, order, tracking, PRs, and unrelated changes from live state.

Use `gt` navigation, `track`, `create`/`modify`, `restack`, `move`, and `rename`
when they express the operation. Use raw Git only for an unsupported or
documented recovery path, then restore and verify Graphite tracking.

## Create Or Extend A Stack

Start at the verified parent. Keep branches cohesive; stage task-owned paths,
follow repository policy, run branch checks, then restack and verify ancestry.

When adopting branches created outside Graphite, check out each branch in
bottom-to-top order and run `gt track`, selecting the true parent. A worktree
branch can be tracked without moving or deleting the worktree.

## Submit Or Update PRs

For new Issue-contributing PRs or material contribution/completion scope
changes, use
[Maintain Issue–PR Relations](../maintaining-issue-pr-relations/SKILL.md)
before preparing canonical pairs. Share the stable task ID and observations
across the stack; retain every member's own contribution roles. Carry planned
ledger content through the existing writer and publisher. After draft transport
and immediate canonical repair finish, resume pending relation reconciliation
with the verified PR identities and publication results. An ancestry-only
restack or unchanged resubmission does not reacquire relations or settings.

1. Verify root/base and checks; ensure each remote head will equal the recorded
   local commit. Bind each member's publication review mode and sorted
   specialist inventory under publication policy before invoking the PR writer
   for that member. Reuse a member's existing selection unless this submission
   invokes the writer for that member and policy requires a change. Pass the
   selection into any writer request and retain it unchanged in the canonical
   candidate, submit plan, and publication repair. Missing selection blocks
   authoring and submission.
   Then prepare every canonical pair and bound review-input file.
2. Build a schema-v2 absolute-path JSON request for the exact bottom-to-top stack
   and run
   `scripts/submit_draft_stack.py plan`. Review its content-addressed private
   plan. Git operations use the host-compatible configuration profile by
   default, keeping the host's global/system config, credential providers, and
   normal command path available. Both profiles point `core.hooksPath` at an
   empty directory (aside from the default-profile `rev-parse --git-path hooks`
   lookup) and switch Git hooks off per event (`hook.<event>.enabled=false`,
   aside from the control run in the isolated scratch probe) for every Git and
   Graphite command the tool runs.
   The empty directory keeps hook files out, and the switch keeps out a
   hook defined in Git configuration, so a repository that depends on a
   `pre-push` hook, such as a hook manager, does not get it from this tool. In
   a repository that uses Git LFS, the Git LFS `pre-push` hook uploads the
   large files, and this tool does not run it. Before uploading, check two
   things: every address Git LFS could upload to, and that each stack branch
   tip is the commit to submit. A repository `.lfsconfig` can name another
   server. Run `git config --includes --file .lfsconfig --list` and
   `git config --get-regexp '(url|insteadof)$'` from the root to read it and
   Git config. Neither writes or contacts a server. If `.lfsconfig` is missing
   from the working tree, Git LFS reads the staged copy or else `HEAD`; use
   `--blob :.lfsconfig` or `--blob HEAD:.lfsconfig` for `--file .lfsconfig`, or
   skip that command if there is none. Check `lfs.` and `remote.<remote>.` line
   addresses in either list (upload remote only); skip `remote.<remote>.url` if
   the second list has `remote.<remote>.pushurl`. A `url.<base>.insteadof` or
   `url.<base>.pushinsteadof` line can replace the start of an address with
   `<base>`. When one of those addresses starts with the line's value, check
   the rewritten address too.
   Upload only if each is on a server that may receive the objects. Then
   upload the LFS objects with `git lfs push --all <remote> <branch>` for each
   stack branch before running `submit_draft_stack.py` (or afterward if this
   tool has already pushed the branch and the remote accepted it). Run any
   other check that depends on a hook yourself before you submit. An ordinary
   `git push` runs local hooks unless Git configuration switches a hook or its
   event off, but it does not submit Graphite PRs or produce the repair handoff.
   The tool stops when Git does not report the empty directory among the
   configuration it read for a command. The default profile loads
   global/system config, and a hook defined there has only the switch to keep
   it out: the tool first tries the switch for that hook's events in a scratch
   repository that loads no global/system config, and stops when the installed
   Git is not shown to honor it, or when such a hook has no event, has a
   valueless `event` or `command` declaration, names an event the tool does
   not switch off, or is named like an event (matched case-insensitively).
   Both profiles also stop before probing when repository or worktree
   configuration, or (in the default profile) global/system configuration and
   files it includes, sets any key other than `enabled` or `jobs` under a
   switched-off event's name (matched case-insensitively, such as
   `hook.<event>.parallel`, including valueless declarations), because Git can
   treat that name as a hook friendly-name and ignore the per-event switch, or
   declares any three-part `hook.<name>.<key>` with no value (whatever the key
   or letter case, including `enabled` and `jobs` under an event's name, with
   or without a command); other hook names with `.parallel` stay allowed only
   when the key has a value.
   These settings reach the commands the tool starts in this repository. They
   do not reach the repository that receives a push, which runs its own Git
   process: a hosting service runs its server-side hooks as it does for any
   push, and a remote at a local path runs its own hooks in both profiles. In
   the default profile it also runs hooks defined in global/system config, and
   a hooks directory named there takes the place of its own.
   `plan` and `execute` print one `notice:` line on standard error once their
   first Git configuration check passes, naming each hook left out in this
   repository, and print none when request or plan validation fails before Git
   runs or when the tool refuses a repository for its Git configuration. The
   line names every executable hook file in the hooks directory Git would use,
   and every hook defined in Git configuration, for any event the tool switches
   off, whether or not the run reaches that event. A hook defined in
   configuration is left out of the line when the configuration already
   switches it or its event off. An executable hook file is still named when
   the configuration switches its event off, because some Git versions still
   run the file then. The notice is built from file names, file modes,
   configuration key names, and the event and enabled values of configured
   hooks. Building the notice never runs a hook, never opens a hook file, and
   never prints a hook file or a hook command. `plan` records the skipped
   `pre-push` hooks in its top-level `skipped_pre_push_hooks` list using the
   same names as the notice, and stops when the hooks cannot be listed. Hooks
   for other events stay in the notice only, and neither the notice nor the
   plan ever includes a hook file or a hook command. Relay the notice to the
   user.
   `execute` refuses a plan from before this field. It rebuilds the plan and
   lists the skipped `pre-push` hooks again just before starting `gt submit`.
   If the list differs or cannot be made, `execute` stops without submitting or
   writing a handoff; make and review a new plan. `execute` still cannot see a
   listed hook file whose content changes after planning, a listed configured
   hook whose command changes after the plan is rebuilt, or a hook added after
   the last check. Because `execute` prints its notice once after its first
   configuration check, a hook added after the last check does not appear in
   the notice at all.
   When `plan` lists a `pre-push` hook in `skipped_pre_push_hooks` and names it
   in the notice, find out before running `execute` whether that hook is a
   check that the push depends on. If it is, do not execute the plan as it
   stands. Either run the check by hand on the commits that the plan submits
   and execute only after it passes, or publish with an ordinary `git push`. An
   ordinary `git push` does not submit Graphite PRs or produce the repair
   handoff. It runs the hook unless Git configuration switches the hook or its
   event off. In that case, run the check by hand before the push. The
   hardened profile does not load global/system config, so it does not list a
   hook defined only there. `repair` runs no Git or Graphite command and prints
   no notice. Set
   `MERGECRAFT_GIT_CONFIG_PROFILE=hardened` for the explicit closed profile;
   it masks global/system config, uses a fixed trusted command path, disables
   implicit commit/tag/push signing, and rejects executable local/worktree
   configuration (including signing programs). Both profiles reject unsafe
   repository/worktree configuration, unsafe includes, and unsupported remotes
   without printing their values. The
   plan binds the clean worktree, current branch, local base/head OIDs, the exact
   current-to-trunk chain and revisions from validated read-only Graphite
   metadata, Graphite 1.8.6's target repository, and the selected remote's exact
   fetch/push endpoint hashes to the stack's single head repository. It also
   binds the selected Git configuration profile and effective configuration
   digest so a plan cannot be executed under a different profile, along with
   diagnostic Graphite log/trunk hashes, candidate inputs, existing PR
   preimages, skipped `pre-push` hooks, and each entry's mandatory
   `review_mode`, `review_bundle`
   (absolute only for `required`, otherwise null), and sorted explicit
   `selected_specialists`. Stop if the typed mutation inventory differs from
   the reviewed bottom-to-top request, the version or metadata schema is
   unsupported, or either repository binding differs.
3. Run `scripts/submit_draft_stack.py execute` on that unchanged plan. It invokes
   exactly one `gt submit --no-stack --draft --no-edit --no-ai
   --no-interactive`. This submits the reviewed current branch and its exact
   downstack chain without unreviewed descendants; add no branch selector or
   broader stack flag. The script never retries an ambiguous transport, maps
   every branch to one exact PR, and writes a private repair handoff. Stop on any
   partial or mismatched result. Retain `content_sha256` from the original
   successful execution result independently of the mutable handoff file. A
   digest read or recomputed from that file cannot establish authorization.
4. Immediately run `scripts/submit_draft_stack.py repair` on the complete
   handoff, supplying the retained digest with `--expected-handoff-sha256`.
   Missing typed targets in older handoffs fail closed. If independent
   authorization is unavailable, stop for recovery; do not replay transport or
   derive a digest from the handoff to bypass the refusal. Repair regenerates
   publisher and audit commands from typed targets and verifies pending payload
   bindings. It executes only the owned publisher commands, bottom-to-top,
   preserves existing ready state, repairs the temporary Graphite text, and
   audits the authoritative latest receipt for every PR. On a new run or resume,
   an uncheckpointed PR whose latest audit already matches the exact handoff
   target is durably checkpointed before any publisher command is considered;
   stale preimage commands are never replayed after convergence. When transport
   already equals the candidate, repair succeeds only if the latest canonical
   v3 audit already has the exact review mode and publication-candidate digest;
   otherwise it blocks. It never upgrades legacy, reconciled, or not-required
   provenance and never manufactures a no-op transition.
5. Verify stored/rendered bodies, denominator, bases, dependencies, navigation,
   current marker, and the repair receipt. An older matching receipt does not
   verify current publication. Rebuild every Stack/Diff from its pushed
   base/head and use guarded readiness only for intended draft-to-ready changes.

If Graphite is unavailable, use the standalone publisher only for a truly
standalone workflow; otherwise stop.

## Restack And Recovery

Checkpoint/order before restacking; resolve conflicts bottom-up with checks.
After raw rebase restore tracking and verify `gt log short`. After interruption
inspect Git and Graphite. Regenerate navigation/diffs after force-update.

## Destructive Changes

Deleting a branch, discarding commits, moving a subtree, or rewriting a
published stack requires a verified impact inventory and the authority supplied
by the operator and repository policy. Preserve remote work with exact leases.
Never delete a harness-owned worktree as incidental Graphite cleanup.

## Completion

Report the final bottom-to-top stack, each branch and PR URL with its retained
review mode and sorted specialist inventory, base/head SHAs, validation,
submission result, receipt id/provenance/sequence and audit status,
canonical-body verification, and any unresolved Graphite or reviewer-owned
action.

Return the retained task relation context, or explicit absence, with every
terminal result. Carry the [relation result contract](../maintaining-issue-pr-relations/SKILL.md#procedure):
plan identity, per-pair results, pending handoffs or verified receipts, original
setting observation metadata, read counts, limitations, and unresolved gates.
Preserve that context for the caller to resume pending work without rediscovery
or renewing observation timestamps. Keep relation-publication receipts distinct
from canonical publication evidence.
