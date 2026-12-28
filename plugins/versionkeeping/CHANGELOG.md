# Changelog

## 0.1.0-trunk

- Align the source and Claude adapter versions with the Kit's synchronized
  `0.1.0-trunk` development identity.
- Tighten Git configuration and hook handling across
  `using-persistent-git-worktrees` and `checkpointing-and-publishing-git-work`:
  point every Git command at an empty hooks directory, switch hooks off per
  event with scratch-probe verification, report skipped hooks on standard error,
  recheck repository configuration around Git commands, run publication
  transport checks, probes, and notices in the push-endpoint configuration
  context, check repository config files for includes before Git opens the
  clone and pin worktree-creation Git commands on the clone to the checked Git
  directory, refuse a bare main clone, refuse any valueless `hook.<name>.<key>`
  declaration across every loaded scope (whatever the key or letter case,
  including `enabled` and `jobs` under an event's name, with or without a
  command), and refuse any key other than `enabled` or `jobs` under a
  switched-off hook event's name (matched case-insensitively, including
  `hook.<event>.parallel`, worktree config, and included user-level or
  system-level files) before probing while keeping other hook names with a
  valued `.parallel` allowed.
- Document that `using-persistent-git-worktrees` can create a worktree in a
  repository that guarded publication (`checkpointing-and-publishing-git-work`)
  will still refuse: worktree creation runs only local worktree commands and
  admits verified switched-off repository configured hooks, whereas guarded
  publication drives remote transport and credentials and rejects repository
  configured hooks in both profiles before planning.
- Read `hook.<name>.enabled` and `hook.<event>.enabled` with Git's boolean
  rules when listing skipped hooks, leaving out configured hooks that the
  configuration already switches off while always naming executable hook files
  even when their event is switched off. In `publication-execution.md`, tell
  the caller to check before executing when the plan's notice names a
  `pre-push` hook or says that the hooks could not be listed, and if the push
  depends on that hook, to use an ordinary `git push` for a publication plan
  or an ordinary lease-guarded deletion push and absence check (under the same
  merge verification and authorizations) for a deletion plan. Tell the caller
  to report that notice if it first appears during execution, with the pushed
  commit and ref for a publication or the deleted ref and the commit it
  pointed to for a deletion. State that an ordinary push runs hooks unless Git
  configuration switches a hook or its event off; in that case, the caller
  does by hand, before the push, what the hook would have done.

## 0.1.0-alpha.8

- Synchronize the source and Claude adapter versions with Provingkit
  `0.1.0-alpha.8`.

## 0.1.0-alpha.7

- Use the Alpha 7 version for the Agent Plugins and Claude projections.

## Historical source changes (mistakenly labeled 1.0.0)

Initial dual-harness release, 2026-07-20:

- Uses Agent Plugins v1 as the canonical package format, with a native Claude
  manifest projection and skill-local Codex metadata.
- Migrates the canonical checkpoint and publication planner with exact leases,
  literal path commits, target-only SHA authorization, and endpoint verification.
- Adds durable sibling worktree guidance with explicit harness, agent, user, and
  unknown provenance boundaries for cleanup.
- Adds history-preserving fork synchronization without pull-request text,
  readiness, or merge actuation.
- Adds a strict contract validator, portable evaluation corpus, and focused
  tests for ownership, cleanup provenance, and source-path leakage.
- Binds publication execution to the reviewed endpoint fingerprint and exact
  lease through an ephemeral config-env alias. Execution verifies a separately
  retained digest of the exact reviewed plan bytes before parsing, and every
  transport disables ambient hooks while preserving endpoint secrecy.
- Keeps strict JSON, sanitized Git environments, bounded timeouts, and no
  automatic retry across planning and execution.
- Carries discovered fork remotes and full refs through independent fetches and
  final verification, including non-default remote and branch coverage.
- Moves rare terminal cleanup and evaluation-integrity rules behind explicit
  skill references and records the plugin topology as canonical metadata.
