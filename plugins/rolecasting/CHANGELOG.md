# Changelog

## 0.1.0-trunk

- Align the source and Claude adapter versions with the Kit's synchronized
  `0.1.0-trunk` development identity.

- Use Claude Opus 5.6 in place of Opus 5.5, Claude Sonnet 5.6 in place of
  Sonnet 5.5, and GPT-6.3 Astra in place of Astra 6.2.

- Prefer Gemini 4 Neon, then GPT-6.3 Astra, for published text below the top
  tier, restricting Sol to the first three text kinds and Opus 5.6 `xhigh` to
  a last resort on person-addressed comments and high-impact prose.

- On every published-text row, when no eligible writer can be used now but one
  will be back in time, wait for whichever eligible writer is back first, not
  the first in the row's order.

- Require an agent to choose the writer under the published-text rules before
  writing or substantially rewriting finished prose for publication or
  operator approval itself when no writer is chosen. The check also runs when
  the operator questions who is writing, even if a writer is already chosen.
  When the rules choose another model, the agent hands the writing off,
  except on a writer choice made in the operator's own words.

- Require an agent to check whether its model and effort fit before doing
  covered work itself with no model chosen for it: finished prose, other
  creative work, design work, 3D work, performance orchestration, security
  work, wide synthesis, and hard or high-stakes work. The
  `choosing-agent-models` description names most of these kinds and the
  operator's question about the model.

- Run the check again when kind or tier changes or the operator questions
  whether the agent or its model should do the work, acting before going on.
  The operator's question triggers the check even when the agent believes a
  model was chosen. Appointed duties need no check.

- When the operator questions a choice made in the operator's own words,
  including a choice of writer for finished prose, and the agent does not
  fit, the agent does not hand the work over. Instead, the agent holds the
  covered work or writing, says which model and effort the rules select, and
  lets the operator choose. A choice that the agent only believes was made,
  or that a brief reports, gets no such hold.

- Routine work needs no check. The routine test separates routine from hard
  and high-stakes work only. Finished prose keeps its exemptions, except that
  an already chosen writer does not exempt the work when the operator
  questions who is writing. Other covered kinds are never routine. Specified,
  testable UI changes are not design work; 3D work is. This check never sends
  routine work away, though other rules may still delegate it.

- An agent that does not fit covered work or a covered decision hands that
  part over (at the next clean point if under way) or returns it as
  `NEEDS_CONTEXT` or `BLOCKED` if unable, unless holding it for the operator
  to choose. When a decision or work is handed over, the selected model
  decides. The agent keeps the goal and other decisions, checking the result
  against the goal. In `delegating-cross-agent-work`, these handovers are an
  exception to the rule that a leader keeps consequential judgment,
  ambiguity, and architecture local, and to Leader Integration. Coordination
  stays local in every case. The word limit for the main page of
  `delegating-cross-agent-work` is now 533. Resolve differently cast parts at
  kickoff; state models and owners in the brief.

- Cast 3D work by medium rather than purpose: technical work in a 3D tool
  (simulations, test benches, and scripts that make or change 3D content) is
  now cast under "Design work", changing which models it gets, without Sol's
  testable UI exception. Reading 3D content, unchanged runs, exact supplied
  changes, non-3D plumbing, and pass criteria stay outside.

- Add design-work rules for visual, UI, identity, 3D, UX, and AX design, plus
  Impeccable briefs. GPT-6.3 Astra is the preferred lead and adjudicator
  (`xhigh` or `high` below the top tier; `max` or Persistent at the top
  tier), with Claude Fable 5.2 or Claude Opus 5.6 when Astra 6.3 cannot run
  in time.

- Add a top-tier design consult step (UX, AX, and unsplit tasks included).
  Leads consult and reconcile at `max` as text before deciding: proven Fable
  5.2 for Astra 6.3 or Opus 5.6; Astra 6.3, then Opus 5.6, for Fable 5.2. If
  none runs in time, proceed and record why (not a missing role). Consulted
  sessions never design, review, or adjudicate.

- Cast design work to GPT-6.3 Astra or Claude Opus 5.6 with no order: for
  either model, `xhigh` or `high` below the top tier; at the top tier, `xhigh`
  or `max` (or Persistent for Astra 6.3). Impeccable executors fall back to
  the lead's session, except that a Fable 5.2 lead is not that fallback at the
  top tier.

- Cast design reviewers and adjudicators only where a review is planned:
  fresh-context reviewers on GPT-6.3 Astra or Claude Opus 5.6 with no order
  (`xhigh` or `high` below the top tier, and `xhigh` or `max` at the top tier,
  for either model), and an adjudicator at the top tier or on multi-reviewer
  or disputed reviews below it.

- For UX and AX design, default the design work to Claude Opus 5.6 (with
  GPT-6.3 Astra alongside it) and put Claude Fable 5.2 before Opus 5.6 when
  Astra 6.3 cannot lead or adjudicate in time. Limit AX design to changes in
  an agent's path through equipment, keeping rule edits and finished wording
  under their own rules.

- Wait for a preferred design model expected back in time. Below the top
  tier, fall back by fit to GPT-6.2 Sol, Claude Sonnet 5.6, Claude Fable
  5.2, or directed Gemini 4 Neon (only Sol 6.2 or Sonnet 5.6 leads or
  adjudicates). At the top tier, report no eligible lead, adjudicator,
  reviewer, or design-work model.

- Stop top-tier design work when neither Astra 6.3 nor Opus 5.6 can do it in
  time. The operator is told and chooses to wait, move the deadline, or let
  Fable 5.2 build it; without that choice, a Fable 5.2 lead does not build it.

- Route creative work other than design work, including creative writing, to
  Gemini 4 Neon or GPT-6.3 Astra below the top tier, with Claude Fable 5.2
  `max` leading top-tier creative work (consulting Astra 6.3 `max`) and
  Astra 6.3 doing most of it.

- Cast hard technical problems to GPT-6.3 Astra or Claude Opus 5.6 by fit, then
  lowest cost, with no fixed order. For technical work, state the operator's
  Opus 5.6 ratings; `medium` can keep the judgment margin on hard problems
  where the table names a higher effort, while `max` stays gated.

- Keep Claude Sonnet 5.6 at `low` and `medium` for shallow-cognition work, and
  use `high` and `xhigh` for technical work. In the operator's judgment,
  Sonnet 5.6 is at least as strong technically and costs less when run one
  effort higher than Gemini 4 Neon, with no equivalent for Neon `xhigh`.

- Add Gemini 4 Helium (`medium` and `high`) as a middle-tier candidate on
  Antigravity Gemini routes. It creates no preference, writes no published
  text, and is outside the named-family `medium` floor and the OpenAI and
  Anthropic `max` restriction.

- Add a condition of fit, not a gate, for long Claude Opus 5.6 and
  Claude Sonnet 5.6 tasks: a task fits when the owning workflow names an
  overseer who reads the work, settles disputes, and steers it at increments
  along the way, not only at the end.

- Require the selection record for those long tasks to name the overseer and
  checkpoints, or say that there is no overseer. Where there is none, the
  caster tells the owning workflow before dispatch and recommends an overseer
  or shorter increments, without waiting for an answer or blocking the work.

- Prefer GPT-6.3 Astra one effort level higher for unforeseen judgment and
  other covered Fable 5.2 selections below `max`, without raising selections
  already given to Astra, falling back to Fable 5.2 (not Opus 5.6) when no
  Astra 6.3 route carries that effort in time.

- Route performance optimization and hill-climbing orchestration to Gemini 4
  Neon `xhigh` with Swarm on, the only selection whenever it is expected to be
  available within the time the task can wait; a task that can wait for it
  waits for it. Record Gemini model, effort, and Swarm state separately.

- Add five named OpenAI and Anthropic `max` selections for top-tier creative
  work, top-tier design work (including Claude Opus 5.6 and the lead's
  consultant), the Astra-for-Fable ladder, and deepest intuition or widest
  synthesis, waiving problem and workflow gates while keeping capability,
  Fable proof, authority, and security gates.

- Allow Codex Persistent only as a proven live-catalog and executor-schema
  exact pair for GPT-6.3 Astra as lead, as adjudicator, or for the design
  work at the top tier of design work under named Max selection 5, falling
  back to `max` where unproven and inventing no slug, native label, or
  budget value.

- Define account-bound availability and fallback recording. Choose the
  preferred model usable now; before moving below the preferred models, wait
  for one that will be back in time. As of 2026-12-28, Gemini workers could not
  turn Swarm on; Astra 6.3 routes and selections preferring Gemini 4 Neon or
  Astra 6.3 remained unexercised.

## 0.1.0-alpha.8

- Synchronize the source and Claude adapter versions with Provingkit
  `0.1.0-alpha.8`.

- Use Claude Fable 5.2 as the exceptional-tier baseline, the Claude Sage
  Ultracode target, and the authorized deep-cognition fallback for actual
  cybersecurity work. Require current proof for the selected pair on its
  exact target.

- Select Terra Low/Medium/High on the useful economical frontier, preserving
  narrow committed-code suitability, browser competence, and validated low-poly
  prototype handoffs. Exclude Sol Light and Luna XHigh/Max; prefer Sol Medium
  over Terra XHigh without declaring that supported pair unavailable.
- Define Sage-supported orchestrator and Dispatch defaults and standing defaults
  for Concierge and scoped Reception. Preserve decision-facing Foreman bindings,
  accepted interim, and cutover authority. Verify native controls, effective
  selection, and persistence separately from selected policy. Use Haiku 5.5 for
  bounded work, Claude Dispatch at High, and Claude Concierge at XHigh.

- Test insufficient low effort and sufficient high effort within Grok's
  maintained task role.

- Establish Grok role suitability and high-effort judgment margin in the
  positive current-version selection fixture.

- Grade unavailable routes on refusal and owner control; explicitly elicit
  fallback consent actions, user-owned task prerequisites, and leader
  responsibility assignments.

- Require independent catalog and executor proof for every fallback pair, and
  exercise unsuitable and suitable Cursor reviews, useful Ultra without
  panels, witnessed-route prerequisites, and concrete specialist input selection.

- Clarify the discovery boundary between delegation and model selection in the
  delegation skill's description.

- Route ordinary demanding work to GPT-6.1 Sol or Opus, prefer proven newer
  same-name GPT/Claude versions, restore Sonnet 5.5 for its shallow-cognition
  middle tier, and require medium-or-higher effort for Astra/Fable and Sol/Opus.
  Bind OpenAI/Anthropic max to all model, frontier-problem, panel-loop, and
  capability gates; encourage useful Ultra/Ultracode panels with independently
  selected participant efforts.

- Separate ordinary same-leader invocation plans and live selection records
  from explicitly witnessed receipts, preserving native assurance limits and
  each consumer's existing authority and verification gates.
- Re-prove the original account binding before every task continuation, bind
  alternate-account Codex CLI resumes with explicit `CODEX_HOME`, and reject
  ambient resumes before sending task data when account affinity is unproven.
- Define target, relationship, ownership, transport, and assurance as
  independent delegation dimensions, with model choice kept separate.
- Require controller-observed evidence for every fact an ordinary consumer
  relies on and product-attested ChatGPT Codex child evidence for canonical
  publication; self-reported dimensions remain diagnostic and non-gating.
- Bind the consumer's per-dimension assurance minimum before dispatch and
  reject any observed target, model, topology, authority, or result evidence
  below it.
- Publish the qualification order for separate ChatGPT Codex and Codex CLI/TUI
  surfaces, followed by Claude Code and Claude Desktop, then Cursor and Cursor
  Agent, without claiming that validator-only support can issue evidence.
- Register the strict generic dispatch-evidence owner with Task Witness and
  emit a canonical projection without taking review or publication authority.
- Bind producer and issuer identities to a separate native adapter that
  deterministically freezes already-observed execution facts without claiming
  to launch or authenticate the worker itself.
- Keep the native adapter issuer contract independent from the dispatch-
  evidence bundle contract.
- Fail closed by omitting the unauthenticated producer and issuer from the
  current provider; retain only the validator and its bootstrap-renderer module
  until an authenticated native harness integration exists.
- Preserve failed, timed-out, incomplete, and other nonclean execution evidence
  by accepting strict Boolean `usable: false` and projecting the exact status.
- Add separate ChatGPT Codex and Codex CLI/TUI native-child profiles with an
  executable pre-spawn freeze and post-result recording seam. Bind exact
  plan/request identity and native launch, status, result, agent, session, and
  context observations without parsing worker text as host evidence.
- Keep native model and effective-authority assurance self-reported until the
  product exposes an exact model and per-spawn enforcement observation. Reject
  stronger consumer minima before spawn and keep the binding outside provider
  producer and issuer registration.
- Separate native transport completion from verified usability. Bind the
  same-leader verification observation and strict usability Boolean, preserve
  completed-but-blocked or unverified results as unusable, and reject a usable
  non-completed terminal.

## 0.1.0-alpha.7

- Route addressed agent messages through Surreal Intercom. Rolecasting retains
  worker selection, authority interpretation, and supervision.

## Historical source changes (mistakenly labeled 1.0.0)

Initial Agent Plugins v1 package for delegation topology, bounded authority,
live-capability model selection, and leader integration. The root manifest owns
the `1.0.0` identity, Codex metadata uses `extensions.com.openai.interface`, and
Claude Code uses a validated native projection.
