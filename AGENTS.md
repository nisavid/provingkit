# Repository instructions

## Agent skills

### Issue tracker

Issues, specs, and Wayfinder maps are created in GitHub Issues for
`nisavid/provingkit` and managed through their synchronized Linear issues where
Linear supports the operation, except private work, which is filed in Linear
only (see `docs/agents/issue-tracker.md`).

For release publication or presentation changes, use
`docs/agents/release-presentation.md`. For release changes, release-associated
rollout results that affect tracked outcomes, or stale Linear release records, use
`docs/agents/linear-release-reconciliation.md`.
For a commissioned internal Provingkit rollout, including a standalone change,
use `docs/agents/internal-plugin-rollout.md`.

For an installed companion update that changes Provingkit references, use
`docs/agents/companion-migration-handoffs.md`.

For commissioned Worker-recovery preparation, review, or qualification
planning, read [the project reference](docs/agents/worker-recovery.md) before
dependent work.

### Triage labels

Use the canonical `needs-triage`, `needs-info`, `ready-for-agent`,
`ready-for-human`, and `wontfix` labels. See
`docs/agents/triage-labels.md`.

### Domain docs

This is a single-context repository with root `GLOSSARY.md` and system-wide
ADRs under `docs/adr/`. See `docs/agents/domain.md`.

## Sys1 incidents

For observed [System One (Sys1)](GLOSSARY.md) denials, supervision
misdirection, repeated intervention after approval, or unexpected
service-failure behavior, use
`handling-sys1-incidents` from `.agents/skills/handling-sys1-incidents/`.
Maintain that canonical source; regenerate `.claude/skills/handling-sys1-incidents/`
from it and verify byte equality before publishing procedure changes.

## Project context

Before planning or editing, read the core principle in
`docs/first-principles.md`. It states the project-wide commitment and the
Invulnerable Operator Escape Hatch that bounds adaptation. The same page
gives starting points for applying the principle and keeping the hatch.

Read `GLOSSARY.md` before planning or editing, and use its canonical language
in code, tests, documentation, issues, and commits. Where the glossary gives an
Agent Plugins term and a Claude equivalent, the Agent Plugins term is the
repository's word. Keep `README.md` as the verified human entrypoint and keep
detailed contracts, research, and specs under `docs/`.

Equipment is designed principle-first. Before writing, revising, or reviewing
it, read the maxim that opens `docs/plugin-system/design-principles.md`. Read
it with the core principle. The closing section of
`docs/first-principles.md` explains how they guide the work together. For
software behavior changes, use `docs/agents/consumer-specifications.md` to
bind consumer examples to the tested interface before implementation.

Each member under `plugins/` is a package. Its README is the front page for
people using the plugin and ships in installed copies, so its relative links
name only files the release projection includes. Its developer page,
`DEVELOPING.md` where the member has one and otherwise the README, names its
validator (`scripts/validate_<plugin>.py`), tests, evals, governed content
identity, and supported regeneration commands. Edit canonical source first. Use
`--write-content-lock` only where the member's validator documents that mode;
Rolecasting, Versionkeeping, Mergecraft, and Artifact Customs write only their
content locks, while Tricritical also regenerates its per-skill reference
projections. Task Witness uses an independently reviewed source-shape identity,
has no mechanical writer, and must never be rebaselined as an ordinary content
lock.

## Git and validation

Before freezing formal inputs for an independent review of consumer behavior or
agent guidance, the review leader uses
[Complete the delivery](docs/agents/consumer-specifications.md#complete-the-delivery)
to decide whether the candidate needs an independent first look.

Keep history machine-checkable: use Conventional Commits for commits and PR
titles (Cocogitto adapter: `commit-msg`/`pre-push`, installed by
`cog install-hook --all`).

Verify changed behavior before publication; failing or unavailable required
checks hold it. Derive invocation from maintained developer guidance.
Git adapter: every change requires `git diff --check`.
Python adapters: plugin changes require their validator
(`python scripts/validate_<plugin>.py .`) and `python -m unittest` suites;
changes under `plugins/` or `release/`, or to the disposition ledger, require
`python scripts/validate_source_skill_disposition.py .`.

## Cross-Harness Work

A concern is cross-harness when it is meant to hold in more than one agent
harness: a rule, a skill, a tool binding, or a behavior they share, and
anything built to implement or enforce one of those, such as a hook. Work on it
covers every harness it reaches at every stage: spec, architecture, design,
implementation, tests, review, deployment, and regression coverage. A change
that starts in one harness's part settles what it means for the others before
publication.

Keep one canonical source for what the harnesses share, and let their parts
differ only where the harnesses differ. Test each part in its own harness, and
against the same cases wherever the parts share a contract. Evidence from one
harness is not evidence for another.

Have an agent in each harness the change reaches review it; a review in one
harness does not stand in for a review in another. The governing review policy
still decides how deep each review goes and when it ends.

When a harness is left out, because it cannot carry its part or because its
part comes later, say which and why in the spec and the pull request (subject
to [Pull requests](CONTRIBUTING.md#pull-requests) and Rule 15 of
[Standing tracker rules](docs/agents/issue-tracker.md#standing-tracker-rules)),
track what remains, and never describe the work as covering a harness it leaves
out.

### Retained source-lineage entrypoints

For changes to the retained lineage validator, refresher, recovery moves, or
their tests, follow the maintained
[source-lineage procedure](docs/agents/source-skill-lineage.md). It defines the
historical/current boundary, rescout ownership, locking and no-replace
contracts, supported commands, and acceptance evidence.

## Operating Policy

- This repository uses agentic engineering and operations. Agents should perform assigned tasks autonomously until they reach a boundary that requires stakeholder policy or an unavailable control surface.
- The human operator (the person these agents act for, never an agent that directs your work) reserves authority over project initiatives and over initiation or continuation of work sessions. Within an active requester-directed session, agents should drive execution, review loops, commits, publication steps, and cleanup unless escalation is required.
- Escalate when a decision or action impacts stakeholder concerns and the stakeholder's policy is unknown or uncertain.
- Escalate when an action must be taken but the agent lacks an autonomous control surface for it.
- When escalating a decision and a set of plausible, distinct choices is known, use a multiple-choice input tool if one is available in the interactive context. Include a way for the human operator to provide custom input.
- When escalating an action with a known prescribed path, present the steps clearly for the human operator to perform. Prefer fewer steps; present commands in easily copyable blocks, and prefer a single one-line command when practical.
- For every escalation, make the return contract clear: state exactly what result, confirmation, artifact, or output is needed to hand control back to the agent, and make it easy to validate.
- Prefer verified repository facts over guesses or aspirational guidance.
- When adding new agent-facing instructions, ask whether the information is durable, non-obvious, and useful before scouting a task.
- Remove guidance that becomes redundant with ordinary file discovery.
