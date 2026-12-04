# Plugin system design principles

This repository develops six coordinated distributions for frontier agents:
Rolecasting, Versionkeeping, Tricritical, Mergecraft, Artifact Customs, and
Proseweaving. They form one equipment system, not a catalog of unrelated
skills. The system should contain the smallest set of durable contracts that
materially improves agent behavior across supported harnesses.

These principles describe the intended steady state. Package references
describe current behavior and authority. Release ledgers record what has been
proved for a particular candidate. A design principle never substitutes for
release evidence.

Read our [first principles](../first-principles.md) before applying
these principles to the plugin system.

## Equip agents to adapt from principles

The plugin system's maxim is to equip agents with guidelines and techniques by
which they can dynamically adapt their behavior to any circumstances, use
cases, and requirements, deriving situational policies from a foundation of
consistent principles toward a destination of satisfied intents. This
combination of grounding and agility keeps agents coherent and predictable
while enabling autonomy and flexibility.

This maxim gives us a way to apply the project-wide
[core principle](../first-principles.md#the-core-principle). Use governing
principles and the intents they serve to interpret the rules and examples
that express them. Where there is a sound reason to think an expression
misses its intent, check the terms and evidence and ask where the answer is
still unclear. [Principles-first design](../first-principles.md#principles-first-design)
describes how the maxim and the full commitment to hyperadaptivity inform
each other.

Equipment therefore codifies clear principles and boundaries within which
agents use their judgment case by case, rather than declaring specific
commands or command shapes to govern them. Tell the two approaches apart by
what a rule fixes:

- A **principle-first** rule names the intent it serves, the principle, and
  the boundary, and leaves the agent to derive the wording, commands, and steps
  each situation needs.
- A **shape-first** rule prescribes the wording or command itself. It fits only
  the situations its author foresaw; elsewhere an agent either forces the shape
  onto a case it does not fit or has no rule to follow.

Write equipment principle-first. Prescribe exact wording or commands only where
an external system matches on them, such as the Conventional Commits header
that Cocogitto's `commit-msg` hook checks. Mark that wording or command as an
adapter to the system and name the principle it serves, so agents use the
adapter only where that system applies and reason from the principle everywhere
else.

## Define acceptance in the consumer's terms

Apply consumer-domain acceptance at all layers of every component within
Provingkit and every component built by Provingkit. Identify the consumer at
each relevant boundary: a person, another component, or an agent performing
its task. Express the intended outcome and required assurances in that
consumer's behavioral language, then materialize the criteria as executable
acceptance specifications in the smallest adequate language. An existing
language with a clear consumer vocabulary is sufficient; a new framework is
not required.

Keep semantic assertions separate from the protocol driver that exercises the
consuming interface. A change of driver without a change of intended behavior
preserves those assertions. Check that wrong outcomes, wrong identities, and
convincing mechanism success without the required consumer result are rejected.
A delivered message, successful command, or merged pull request establishes
only what was observed, not every outcome its consumer needs.

Use the maintained [consumer-specification method](../agents/consumer-specifications.md)
when specifying, developing, or reviewing behavior. The rule applies across
component layers; evidence qualifies only the particular driver, seam, inputs,
and observations exercised. The existing offline Python CLI qualification does
not establish agent-behavior, user-interface, installed-use, or other runtime
qualification. Record those limits and the remaining consumer observations
rather than broadening a passing result into universal evidence.

## Design for the agents we have

Agent instructions are model-relative. Guidance that once rescued weaker
models may be inert, distracting, or actively harmful to current frontier
agents. Preserve an instruction because comparative behavior shows that it
helps, not because it was important to an earlier workflow.

Prune aggressively:

- Remove clauses that do not change behavior.
- Remove instructions that encourage ceremony, dogma, or needless work.
- State each retained behavior once, in its strongest precise form.
- Preserve distinctive cognitive framing only when it produces useful
  exploration or counters a demonstrated bias.
- Prefer a small contract plus deterministic support over a long prompt that
  asks the model to remember every invariant itself.

The desired result is not a complete migration of every source clause. It is a
better expression of every source behavior that still makes a positive
difference.

## Build one cohesive system

Each distribution owns a distinct part of the workflow:

| Distribution | Primary responsibility |
| --- | --- |
| Rolecasting | Select execution topology and a suitable model as separate, evidence-bound decisions. |
| Versionkeeping | Preserve Git, worktree, ref, conflict, and publication provenance. |
| Tricritical | Own general change review, finding adjudication, authorized revision, and fixed-point review loops. |
| Mergecraft | Own reviewer-facing pull-request content and the pull-request lifecycle. |
| Artifact Customs | Govern third-party components from assessment through adoption, maintenance, and retirement. |

One semantic capability or mutable surface has one owner. Outcome coordinators
sequence those owners; they do not copy their procedures. Capability owners do
not call back into their outcome coordinators. One outer loop owns repetition.
Adapters translate harness mechanics without becoming another semantic owner.

Model choice and invocation topology remain orthogonal. Portable skills define
roles, evidence, authority, and terminal states. Harness adapters select an
available execution mechanism and carry the portable contract without
rewriting it.

A public skill earns its place through a distinct user intent, authority
boundary, and useful direct invocation. Internal stages, detailed rubrics,
mechanical checks, and platform adapters belong in references, scripts, tests,
or private modules when they do not meet that bar.

## Follow evidence breadcrumbs

Agents reason more reliably when the workflow leaves a breadcrumb trail:
requirements, applicable standards, source observations, candidate identity,
commands run, outputs observed, findings, dispositions, and verification. Each
step should preserve enough evidence for the next step to test its claims
without trusting a narrative summary.

Deterministic equipment catches mismatches outside the model's awareness.
Content locks, topology validators, immutable candidate identities, receipts,
and source-lineage checks should bind claims to exact artifacts. Changing an
artifact invalidates its review and the dependent evidence that relied on it.
A fresh candidate needs fresh verification and, where required, fresh
independent review.

Actuators that publish or reconfigure run under the harness's permission
classifier. [Binding actuator authority under a permission
classifier](actuator-authority-binding.md) records the consent rule they
follow and how to test a skill against it.

Task Witness is deferred optional equipment for evidence that may need to cross
harness or release stages. Ordinary plugin workflows trust the host harness and
do not depend on it. A future witnessed route must qualify its producer, issuer,
validator, runtime, and trust controls for the exact use and report evidence as
unavailable when those controls are absent.

## Review through asymmetric falsification

Tricritical is the sole general code-review entry point. Its three critics are
deliberately asymmetric:

| Critic | Question |
| --- | --- |
| Intent | Does the candidate satisfy the accepted requirements, non-goals, scope, and authority? |
| Runtime | Can a causal path disprove correctness, security, compatibility, operability, or the claimed verification? |
| Structure | Can deletion, consolidation, repaired ownership, or a smaller coherent shape reduce reader and maintenance burden? |

Each critic receives the same frozen candidate and governing contract in a
distinct context. It does not receive sibling reports, the author's rationale,
expected findings, or later adjudication. A harness that cannot provide this
isolation must label the review's assurance as degraded. Synthesis receives the
preserved reports and verifies their claims against source; it does not average
reports or treat agreement as truth. Consequence-triggered specialists add
security, migration, accessibility, performance, deployment, or other domain
scrutiny without turning every review into an unbounded panel.

Requirements and specifications primarily ground Intent. Repository standards
and semantically triggered skill contracts are common evidence for every
critic, not a fourth critic or an exhaustive routing table. Route a possible
violation by its consequence: contract and scope failures to Intent, runtime or
operational failures to Runtime, and ownership or maintainability failures to
Structure. A single rule may bear on more than one critic.

Review, adjudication, revision, and repetition remain separate authority
surfaces:

- Review observes and returns evidence-bound candidate findings.
- Adjudication gives each internal or external finding one disposition.
- Revision applies only accepted findings within the original mutation scope.
- The loop freezes and reviews each successor afresh until it reaches a
  truthful terminal state.

This separation keeps a critic from editing the artifact it judges, prevents a
finding from expanding authority, and lets external review feedback share the
same evidence discipline without starting a competing review workflow.

## Counter persistent generation biases

The suite should firmly counter biases that still survive in frontier models:

- **Appeasement:** Treat the operator's framing and the candidate author's
  rationale as claims to test. Report concrete disproof attempts without
  softening them to protect the creator.
- **Addition bias:** Always test deletion, consolidation, and reuse before
  accepting new machinery.
- **Invisible human cost:** Count the effort required to understand, review,
  operate, and maintain generated content as a real design cost.
- **Local optimization:** Include long-term ownership, integration, upgrade,
  and maintenance costs when judging an apparently elegant local change.
- **Unrequested perfection:** Bound recommendations to accepted requirements,
  non-goals, and consequence. Preserve worthy adjacent ideas as follow-ups
  rather than turning them into blockers or enlarging the current solution.

These counterweights are cognitive instruments, not automatic findings. A
large module may be cohesive. An abstraction may be justified. A clean change
should remain clean. Evidence decides.

## Absorb behaviors, not documents

Thermos, Matt Pocock's `code-review`, Keystone `change-review`, and the
overlapping Superpowers review routes are source baselines for Tricritical.
They are not permanent competing general-review workflows. Distinct domain
specialists, such as security review, remain specialists invoked through the
review topology.

Mine each source at the behavior level. Useful units include independent
requirements review, causal runtime tracing, deletion pressure, adversarial
priming, evidence verification, and fixed-point semantics. Give each behavior
one destination or an explicit drop rationale. Avoid one-to-one clause maps:
they reward textual preservation instead of behavioral improvement. Track
source revision, license, and attribution separately and exactly.

Managed upstream skills remain immutable. When a useful personal behavior
resembles an upstream skill, place it in the appropriate personal plugin,
global instruction, extension, or maintained fork. Do not mutate the managed
source to make it conform to this suite. Once replacement behavior is proved,
retire or disable the superseded broad route so users and agents still have one
general owner.

Before release, screen the entire currently installed instruction library that
changed since its last completed rescout for apparent relevance or overlap.
This first-pass boundary includes global instructions, plugin-provided,
managed, external-tool-managed, and standalone skills, plus their conditional
references and supporting material. Only then select the hits for deeper
comparison. Reconcile each hit across the historical import, current source,
and current plugin. End with one behavior-level disposition: retain with its
existing owner, migrate to a named owner, or drop with a reason.

## Treat evaluation as part of design

Static prose review cannot prove that instructions improve agent behavior.
Compare no-guidance, incumbent, candidate, and composed workflows in blinded,
repeated runs. Use ablations to test the mechanisms under debate: critic
priming, independent contexts, source verification, smell vocabulary, model
heterogeneity, and synthesis rules.

An execution context receives only the raw prompt or fixture and, for a guided
run, the candidate equipment. Graders receive expectations only after execution.
Keep execution, grading, adjudication, and revision in distinct contexts; no
grader revises the output it judged in the same context.

Fixtures need true opportunities and traps: wrong requirements implemented
cleanly, runtime regressions hidden by green tests, needless compatibility
layers, speculative abstractions, deletable code, a large but cohesive module,
an intentionally clean change, misleading author framing, and authority
boundaries.

Measure behavior that matters:

- unique valid findings and false positives;
- evidence quality and causal completeness;
- deletion or simplification value;
- scope and authority preservation;
- human review and maintenance burden;
- trigger precision, latency, and collisions with neighboring owners; and
- truthful limitations when a harness cannot supply the intended isolation or
  assurance.

Run these evaluations on the current supported model and harness matrix.
Historical importance, familiar wording, and a favorable static score do not
establish continued value.

## Keep design, release, and history distinct

This page owns durable design rationale. The
[source contribution ledger](../../release/source-skill-lineage/contribution-ledger.json)
and
[disposition ledger](../../release/source-skill-disposition/disposition-ledger.json)
are intended to be the structured owners of behavior-level provenance and
migration decisions. They are currently pre-reconciliation. Until the
first-release reconciliation makes them conform to this page and revalidates
their enforcement, this page controls plugin-family ownership and replacement
direction; the ledgers remain evidence inputs, not authority to retain or
retire routes. The
[source-skill disposition and release-refresh contract](../superpowers/research/2026-08-23-source-skill-disposition-and-release-refresh.md)
owns source freshness and qualification prerequisites. Package references own
their current runtime behavior and limitations.

This synthesis was reconstructed from the initial Systalyze PR-body review
effort, its successor plugin-overhaul work, and the July 20 PR publication and
review skill-stack closeout plan. Their raw transcripts and plan remain research
inputs while archive ownership is unsettled. Promote their durable principles,
evidence, and unsettled work into the owners above; do not make a historical
execution ledger a second current specification.
