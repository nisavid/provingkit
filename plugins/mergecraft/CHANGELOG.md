# Changelog

## Unreleased

- Tighten Git configuration and hook handling in `graphite`: point every Git and
  Graphite command at an empty hooks directory, switch hooks off per event with
  scratch-probe verification, report skipped hooks on standard error only after
  the first passing configuration check, refuse any valueless
  `hook.<name>.<key>` declaration across every loaded scope (whatever the key
  or letter case, including `enabled` and `jobs` under an event's name, with or
  without a command), refuse any key other than `enabled` or `jobs` under a
  switched-off hook event's name (matched case-insensitively, including
  `hook.<event>.parallel`, worktree config, and included global/system files)
  before probing while keeping other hook names with a valued `.parallel`
  allowed, and handle valueless keys when digesting effective configuration.
- Read `hook.<name>.enabled` and `hook.<event>.enabled` with Git's boolean
  rules when listing skipped hooks (treating in-range `0b` numbers as on so
  hooks are never under-reported across C libraries), leaving out configured
  hooks that the configuration already switches off while always naming
  executable hook files even when their event is switched off. In `graphite`,
  tell the caller to check before `execute` when a plan lists a `pre-push`
  hook, and to run a required check by hand before executing or publish with an
  ordinary `git push` instead. State that an ordinary `git push` runs local
  hooks unless Git configuration switches a hook or its event off; in that
  case, the caller runs the check by hand before the push. State that in a Git
  LFS repository, the tool does not run the LFS hook or upload large files; the
  caller uses an ordinary `git push` for a branch, or
  `git lfs push --all <remote> <branch>` (each branch tip at the commit to be
  published) before submitting a stack or if the tool already pushed a branch.
  State that the tool and guide do not check where Git and Git LFS settings,
  including `.lfsconfig`, send files and credentials or which programs run; the
  caller pushes or uploads only from a repository with trusted settings.
- Record skipped `pre-push` hooks in `skipped_pre_push_hooks` on Graphite
  submission plans, stop planning when hooks cannot be listed, refuse plans
  without that field or with an invalid list, and re-check the list during
  `execute` both when rebuilding the plan and just before `gt submit` so
  submission stops without writing a handoff if `pre-push` hooks were added,
  removed, or became unreadable. When the Git configuration and hook-switch
  check that runs just before `gt submit` refuses, `execute` also stops with
  the refusal without inspecting GitHub or writing a handoff. A failure while
  `gt submit` starts or runs still writes a handoff.

## 0.1.0-alpha.8

- Add `configuring-repositories` for GitHub repository creation, assessment,
  contextual defaults, authorized focused changes, and project-specific CI
  hardening, with native-tool application and explicit evidence boundaries.
- Never post `@coderabbitai approve` or a top-level `@coderabbitai resolve`,
  and judge whether CodeRabbit reviewed the head from its own reports for that
  head rather than a passing check. Request `@coderabbitai review` only for an
  unreviewed head, `@coderabbitai full review` only to clear a stale
  changes-requested review that no open thread supports, and count a Greptile
  approval as the hosted review when CodeRabbit has not reviewed the head.

## 0.1.0-alpha.7

- Use the Alpha 7 version for the Agent Plugins and Claude projections.

## Historical source changes (mistakenly labeled 1.0.0)

- Maintain evidenced Issue–PR contribution ledgers and Development links through
  the existing lifecycle, with task-wide setting reuse, bounded cross-task
  caching, explicit completion gates, and reconciled partial outcomes.
- Add guarded historical PR ledger edits that preserve title, state, and
  unrelated content without requiring a surviving branch.
- Add the portable seven-field GitHub Markdown authoring skill, generated
  writer-local projections, conflict-safe exact-body ownership, and raw behavior
  and routing corpora.
- Use Agent Plugins v1 as the canonical package format, with a native Claude
  manifest projection and skill-local Codex metadata.
- Bind create, text, and ready publication to an explicit review mode, exact
  publication candidate, trust-anchored Task Witness observation, and v3
  append-only receipt; make required mode fail closed when that chain is absent.
- Carry the exact review mode and publication-candidate digest through Graphite
  schema-v2 repair so legacy, reconciled, or weaker receipts cannot converge.
- Reconcile writer and publisher behavior with the pinned personal source:
  reviewer-visible merge-base statistics, grammatical and executable navigation,
  field-scoped mutations, explicit extension and concurrency boundaries, and
  retained behavioral and routing evals.
- Publish portable Mergecraft PR lifecycle skills and validation corpus.
- Reconcile the review-writing cluster with the pinned personal source at dotfiles
  f700471: fix failure narratives and shared-scenario deduplication in the
  writer contract, the clean-diff approval request for CodeRabbit, and ledger
  dispositions for the reviewer-side succession and writing-style ownership.
