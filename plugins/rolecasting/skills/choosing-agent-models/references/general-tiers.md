# General Model Tiers

The published-text rule applies to authorship on every route. Use these tiers only for work outside the three security classes after checking complete-operation Jev suitability. Follow any selection order a section gives; otherwise, among pairs that fit the applicable casting rule, select the lowest-cost proven pair preserving the assignment's judgment margin. Assess workers by task fit; use the role-specific defaults below for operational coordination and intake. The comparisons here are operator guidance and observations, not benchmark results or proof of live settings. Where this policy orders models by cost (such as "acceptable at higher cost", "the more economical exceptional option", or "costs less"), cost means the cost of using the model as the operator judges it, not its list price per token; that does not cover the comparison of Terra with Sonnet below, which rests on published prices.

## Cast by the next decision

Cast the worker by the judgment the next decision needs. Use the economical tiers for tasks that fit them and the specific role bindings for the roles they cover.

### Performance optimization and hill-climbing orchestration

For performance optimization and hill-climbing orchestration, select Gemini 4 Neon at `xhigh` with Swarm on. It is the only selection whenever a route to it exists and is [expected to be available](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available) within the time the task can wait; a task that can wait for that route waits for it. Only when no such route will be available in time does the ordinary casting below apply, with no separate fallback list. Gemini 4 Neon without Swarm is neither the top choice nor automatically next. When falling back, record the top choice, why it was unavailable, and what was selected; always [bind Gemini's model, effort, and Swarm state separately](capability-probes-and-fallbacks.md#bind-gemini-swarm). This rule covers only the orchestrating role; workers inside the effort follow the ordinary casting below, and this rule does not change the selection of a [standing coordination role](#coordination-and-intake-roles), such as a seated Orchestrator.

### Ordinary casting

- Select GPT-6.2 Sol when the caster can name an observation that shows the current increment is complete and a test can check it. Start precise, recoverable work at a supported `medium` when sufficient. Never default to Sol on an uncertain match.
- Name GPT-6.3 Astra when identifying that observation takes judgment. Name Astra for strategy or review even when a test can verify the result. For a second opinion on Sol's work, default to Astra. Use Claude Opus 5.6 for that second opinion only when Codex routing or quota is unavailable. Outside [creative work](#creative-work), Opus must not interpret intent.
- For hard technical problems, even when a test can verify the result, name GPT-6.3 Astra or Claude Opus 5.6, with no fixed order between them. Choose by fit first: Opus 5.6 fits where the difficulty is the technical problem itself, most of all an isolated problem, and Astra 6.3 fits where the difficulty is deep cognition, intuition, or judgment. Where both fit, select the lowest-cost proven pair that keeps the judgment margin.
- For unforeseen judgment, direction, policy, or intake and framing, and wherever else the skill names Claude Fable 5.2 below `max`, follow [Astra in place of Fable](#astra-in-place-of-fable), which says what it does not cover.
- For creative work, including visual, UI, UX, and agent-experience design, and 3D modeling, follow [Creative work](#creative-work) (and [Creative roles](#creative-roles) for Impeccable briefs that use the lead-and-executor split); creative work is work whose next decision is a creative judgment, and a UI change whose result is already specified and that a test can check follows the Sol rule above.

GPT models take long, low-judgment web flows and exploratory testing. The delegating agent that hands such a flow off still reads for itself any page it needs as evidence.

Among pairs that fit the applicable casting rule, prefer GPT for review. Before dispatch, when an eligible and authorized other-provider target would satisfy that preference or an applicable selection order (for performance orchestration, creative work, judgment, or published text), recommend target reconsideration to the owning delegating workflow and wait for its revised plan before selecting on that target. Do not silently change the settled worker target. An explicitly operator-fixed target or the sole eligible target remains in force. Disclose the preference limit and select a proven pair there only if it fits the assignment.

| Effort | Required judgment |
| --- | --- |
| Codex `ultra` | Bounded cognitive work that materially benefits from parallel reasoning. Encourage applicable adjudicated or reconciled collaborative or competitive panels, or similar workflows, with each participant selected under its own effort policy. |
| `max` | For OpenAI and Anthropic models, either a [named Max selection](effort-policy.md#named-max-selections) with its required gates or every gate in [effort eligibility](effort-policy.md#max-effort), including the frontier problem conjunction and adjudicated or reconciled loop/panel workflow; other providers retain their own applicable rules. |
| `xhigh` | Hard or complex, substantial unknowns, hard to reverse, or expensive mistakes; any one condition suffices. |
| `high` | Somewhat hard or complex work that is relatively well understood; the normal consequential-review starting point. |
| `medium` | Some complexity with well-understood behavior. |

For technical work on Claude Opus 5.6, the operator judges that at `medium` its technical ability is at least close to Astra 6.3 at `xhigh`; at `xhigh` no other model's output is better; and at `max` no other model equals it, at very high cost. On a hard technical problem, Opus 5.6 at `medium` can keep the judgment margin where the table would name a higher effort. Opus 5.6 at `max` still requires every [`max` gate](effort-policy.md#max-effort).

Choose from the target's supported efforts, rather than assuming every model exposes the table. Apply [effort eligibility](effort-policy.md) to all tiers, including the [named Max selections](effort-policy.md#named-max-selections); Opus is eligible for `max` only under its full conjunction and exact target support. Availability alone does not justify a higher effort. For a discretionary choice to use Codex Ultra, turn Claude Ultracode on, or turn Gemini Swarm on outside [performance optimization and hill-climbing orchestration](#performance-optimization-and-hill-climbing-orchestration), require material benefit from parallel cognition or parallel workers and support on the exact target. Encourage applicable adjudicated or reconciled collaborative or competitive panels, or similar workflows, with each participant selected under its own effort policy. None of these choices requires max-effort participants or the frontier problem qualification. [Bind Claude's effort and Ultracode state separately](capability-probes-and-fallbacks.md#bind-claude-ultracode), and [bind Gemini's effort and Swarm state separately](capability-probes-and-fallbacks.md#bind-gemini-swarm). Named role selections below govern operational coordination and established Sage modes.

### Long tasks on Opus and Sonnet

In the operator's judgment, Claude Opus 5.6 and Claude Sonnet 5.6 carry long tasks through very thoroughly, but both can be drawn off by side issues and lose sight of the task's intent more than their predecessors did. A long task fits either model when an overseer holding that intent reads the work, settles disputes, and steers it at increments set by the owning workflow, not only at the end. The owning workflow names the overseer (such as the delegating leader, a Sage or Advisor, or the operator, never the worker itself); the caster neither chooses the overseer nor picks a model for it, and [standing roles](#coordination-and-intake-roles) keep their defaults.

This is a condition of fit, not a gate. The [selection record](capability-probes-and-fallbacks.md#return-the-selection-record) names the overseer and checkpoints, or says that there is no overseer. Where there is none, tell the owning workflow before dispatch and recommend an overseer or shorter increments, then select as fit and cost direct without waiting for an answer, blocking the work, or changing the topology.

### Astra in place of Fable

Start GPT-6.3 Astra at `xhigh` for unforeseen judgment, direction, policy, or intake and framing, where the skill would otherwise start Claude Fable 5.2 at `high`. This ladder covers that work and any other passage of the skill that names Fable 5.2 below `max` outside the exclusions below; prefer Astra 6.3 one effort level higher, and fall back to Fable 5.2 at the original effort only when no Astra 6.3 route will be [available](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available) in time:

| Fable 5.2 effort otherwise selected | Preferred Astra 6.3 selection | Fable 5.2 fallback when no Astra 6.3 route will be available in time |
| --- | --- | --- |
| Fable 5.2 `medium` | Astra 6.3 `high` | Fable 5.2 `medium` |
| Fable 5.2 `high` | Astra 6.3 `xhigh` | Fable 5.2 `high` |
| Fable 5.2 `xhigh` | Astra 6.3 `max` ([named Max selection 3](effort-policy.md#named-max-selections)) | Fable 5.2 `xhigh` |

Where the ladder calls for Astra 6.3 at `max` and no route in time supports Astra 6.3 at `max`, even if one supports it at `xhigh`, fall back to Fable 5.2 at `xhigh`, the selection Astra 6.3 at `max` replaces.

- **Stepping above the start:** Going above the starting level for unforeseen judgment, direction, policy, or intake and framing still requires a stated reason. State why the assignment needs `max` before stepping above Astra 6.3 `xhigh`; that step uses [named Max selection 3](effort-policy.md#named-max-selections). On a Fable 5.2 fallback for that work, use `high` by default and `xhigh` only with the stated reason.
- **Codex Ultra:** Codex `ultra` is not a step on this ladder. It remains a separate choice for work that gains from parallel reasoning.
- **Proof and record:** Every fallback to Fable 5.2 requires a current successful [Fable target proof](capability-probes-and-fallbacks.md#prove-fable). [Record the preferred Astra 6.3 selection, why it was unavailable, and the Fable 5.2 selection made in its place](capability-probes-and-fallbacks.md#apply-fallbacks).
- **Opus 5.6:** Opus 5.6 is not a fallback for this work. It is a fallback only where another section explicitly allows it, such as a second opinion on Sol's work, [creative writing](#creative-work), or [published text](#published-text).
- **Work that demands Fable 5.2 at `max`:** Where a role or task demands Fable 5.2 at `max` (including [named Max selection 4](effort-policy.md#named-max-selections)), keep Fable 5.2 at `max` as preferred, with a current successful [Fable target proof](capability-probes-and-fallbacks.md#prove-fable) and [Max effort](effort-policy.md#max-effort). Astra 6.3 at `max` is an acceptable substitute that is not preferred.
- **What this ladder does not cover:** This ladder does not cover [creative work](#creative-work), [creative roles](#creative-roles), security routing, [standing coordination roles](#coordination-and-intake-roles), or the writer order of the [published-text](#published-text) rows, and it does not raise the effort of a selection the skill already gives to Astra, such as [exceptional cognitive work](#exceptional-cognitive-work).

## Published text

Published text speaks for the project and its operator to readers who cannot ask the writer what was meant. Apply the writer rule to every text intended for publication, including commit messages, source code comments, pull request and issue titles, descriptions, and comments, review replies, plugin and package descriptions, documentation, and release notes.

For published text below the top tier, follow the row's order from left to right. Where [top-tier creative work](#top-tier-creative-work), the [Astra-for-Fable judgment rule](#astra-in-place-of-fable), or a [named Max selection](effort-policy.md#named-max-selections) applies to the task, that rule picks the writer. The kind of text alone does not put Fable 5.2 or Astra 6.3 ahead of Gemini 4 Neon.

| Kind of published text | Preferred | Acceptable at higher cost | Everyone else |
| --- | --- | --- | --- |
| Routine, mechanical, or mediocrity-tolerant prose, such as source code comments and commit messages | Gemini 4 Neon, then Astra 6.3 | Opus 5.6 or Sol, then Fable 5.2 | Excluded |
| Pull request and issue titles and descriptions | Gemini 4 Neon, then Astra 6.3 | Fable 5.2, then Opus 5.6 or Sol | Excluded |
| Pull request and issue comments that publish or announce an update or a note to no one in particular, or that address or reply to a bot | Gemini 4 Neon, then Astra 6.3 | Fable 5.2, then Opus 5.6 or Sol | Excluded |
| Comments addressing or replying to a person | Gemini 4 Neon, then Astra 6.3 | Fable 5.2; Opus 5.6 only as the last resort below | Excluded |
| High-impact, high-consequence, or highly quality-sensitive creative work, such as a plugin description | Gemini 4 Neon, then Astra 6.3 | Fable 5.2; Opus 5.6 only as the last resort below | Excluded |

Astra 6.3 is preferred beside Gemini 4 Neon and is chosen where Gemini 4 Neon [cannot be used now](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available) or fits the task less well. Choose from the acceptable-at-higher-cost column only when neither preferred writer is [available](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available) in time. Then, in the first three rows, take the first writer in that column that can be used now, and do not wait for one higher-cost writer over another. The last two rows keep their own rule in the last resort below. On every row, when no writer eligible under these rules can be used now but one will be back in time, wait for whichever eligible writer is back first, not the first in the row's order. When no writer on the row is available in time, there is no eligible writer.

Use the [creative-writing efforts below the top tier](#creative-writing-below-the-top-tier), with [Fable target proof](capability-probes-and-fallbacks.md#prove-fable) for Fable 5.2; Sol writes at `high` or `xhigh`. Treat the current Sol as Opus's equal in the first three rows only; Sol does not write the last two rows.

**Last resort for the last two rows:** Opus 5.6 may write comments addressing or replying to a person, or high-impact, high-consequence, or highly quality-sensitive creative work, only at `xhigh` and only when Gemini 4 Neon, Astra 6.3, and Fable 5.2 are all unavailable and expected to stay unavailable for as long as the task can wait. If any of those three is expected back in time, the text waits for it. Opus 5.6 at `high` does not write those rows. When using this last resort, record all three unavailable models and why each was unavailable.

Sonnet writes no published text. Apply this rule with these interpretations:

- Terra, Haiku, Luna, Grok, and Gemini 4 Helium share Sonnet's exclusion.
- For an unlisted kind, use the nearest row. When two rows fit, use the stricter one.

Any model may apply a qualified writer's text word for word under the applicable action authority. Changing the wording is writing.

### When you would write it yourself

Choose the writer first under the published-text rules above whenever all three hold: you are about to write or substantially rewrite finished prose yourself, no writer has been chosen, and the text will be published or put to the operator for approval.

If the chosen writer is not your own model, hand the writing to the chosen model under authority you already hold ([delegating-cross-agent-work](../../delegating-cross-agent-work/SKILL.md) owns the handoff), supply the facts, and check the draft against them. Keep the writing local only when the chosen writer is your own model (coordinators still write no published text of their own). If a preferred writer cannot be used now, [record the preferred selection, why it could not be used, and what was selected](capability-probes-and-fallbacks.md#apply-fallbacks).

This check does not apply to:

- work where a writer is already chosen, including the chosen writer doing the work;
- mechanical fixes;
- applying approved text word for word;
- chat replies, question cards, messages to other agents, and working notes; or
- routine commit messages and source code comments by themselves. This exemption removes only the step of choosing a writer first: an agent whose model is on that row of the table writes its own at the effort it is already running at, an excluded model still assigns a writer from the row, and the published-text effort list applies when a writer is being chosen.

## Economical frontier and task fit

Compare useful cost, latency, and capability points within the task's quality and judgment requirements:

| Pair | Selection guidance |
| --- | --- |
| GPT-6 Luna `high` | Lower end of this comparison. Exclude Luna `xhigh` and `max` from consideration. |
| GPT-6.1 Terra `low` (Light) | About Luna `max` capability at much lower cost and latency; replaces Luna `max` and `xhigh`. Use only when task fit and judgment margin suffice. |
| Gemini 4 Helium `medium` | In the operator's judgment, about as capable as GPT-6 Luna `max`, the same point as Terra `low`. |
| GPT-6.1 Terra `medium` | Similar cost and latency to Sol Light with somewhat stronger capability; replaces Sol Light. |
| GPT-6.1 Terra `high` | Useful frontier point approaching Sol `medium` capability. |
| GPT-6.2 Sol `medium` | Prefer over Terra `xhigh`; this preference does not declare Terra `xhigh` unsupported. |
| Gemini 4 Helium `high` | In the operator's judgment, about as capable as Gemini 4 Neon `medium`. |

Terra Low/Medium/High bridge Luna High to Sol Medium. Terra is somewhat less capable at the top end than Sonnet 5.6 but substantially cheaper. Preserve outcome quality ahead of price; these comparisons do not impose a universal ranking across unlike tasks.

For work other than writing published text, Claude Sonnet 5.6 has two bands. At `low` and `medium`, use Sonnet 5.6 for some-complexity work beyond Haiku and Luna that shallow cognition can resolve without sensitivity to outcome quality. At `high` and `xhigh`, use Sonnet 5.6 as a technical worker for technical work, including work where outcome quality matters, when the difficulty is technical rather than deep reasoning or judgment.

In the operator's judgment, run one effort level higher than Gemini 4 Neon, Sonnet 5.6 is at least as strong technically and costs less, so Sonnet 5.6 at `high` stands for Gemini 4 Neon at `medium` and Sonnet 5.6 at `xhigh` stands for Gemini 4 Neon at `high`; where one of those Neon pairs would fit technical work, the standing lowest-cost rule selects the Sonnet 5.6 pair, while Gemini 4 Neon at `xhigh` has no Sonnet 5.6 equivalent.

Outside published-text authorship, route deep reasoning, judgment, wide synthesis, hard technical problems, or non-technical quality-sensitive outcomes to a suitable stronger pair, using the [next decision](#cast-by-the-next-decision) to select the worker. For writing, follow the [published-text writer rule](#published-text) whenever the text is intended for publication.

In the operator's judgment, Gemini 4 Helium is close to Sonnet 5.6 in cost, speed, and cognitive capacity. On a Gemini route in Antigravity, Gemini 4 Helium is a candidate, by fit and cost, for the middle-tier role that Sonnet 5.6 holds at `low` and `medium`; it creates no preference and is never a reason to recommend another target. The table above describes Helium at `medium` and `high`; any other supported effort requires the usual evidence that it preserves the judgment margin.

Sonnet and Haiku are outside the named-family medium floor and ineligible for `max` under [effort eligibility](effort-policy.md).

- **Committed code:** Terra is not an ordinary authoring default. Only `medium` or `high` may fit a narrowly predictable, contained, easy assignment with a clear judgment margin; `low` is outside this exception.
- **Computer and browser use:** consider Terra strongly for speed, price, and competence; the operator observes particularly fluid browser use at `medium`. Preserve actual correctness and interaction requirements.

Consider Claude Haiku 5.5 for simple, well-understood classification, extraction, and routing. For these bounded worker tasks, choose the lowest supported effort that preserves judgment and outcome quality. Eligible Luna and Grok pairs are also candidates when task fit permits. Grok 4.7 `high` may fit moderately complex, well-understood work within its role. Apply [effort eligibility](effort-policy.md) and [native label binding](capability-probes-and-fallbacks.md#prove-an-exact-pair) to every choice.

## Appointment configuration

Role defaults in this file resolve into a recipient's
[appointment configuration](appointment-and-scoped-overrides.md).

## Coordination and intake roles

Use these operating defaults for coordination and intake:

| Role | Codex | Claude |
| --- | --- | --- |
| Orchestrator | Terra 6.1 `medium` | Sonnet 5.6 `medium` |
| Dispatch | Terra 6.1 `low` | Haiku 5.5 `high` |
| Concierge | Terra 6.1 `medium` | Haiku 5.5 `xhigh` |
| Scoped operator-owned Reception | Sol 6.2 `high` | Opus 5.6 `high` |

A coordinating role assigns, tracks, and verifies the work. Workers carry it out. The coordinator writes no published text of its own, whatever model it runs on.

The orchestrator and Dispatch defaults assume Sage support for continuing intellectual leadership. For orchestrators, reserve `low` for demonstrably settled, simple coordination and `high` for difficult coordination itself. Route bounded demanding analysis to a worker cast by the next decision and continuing intellectual leadership or specialty arbitration to a Sage or Advisor. Keep these assignments separate from the orchestrator's coordination effort. Apply Terra's committed-code exception and other family effort rules independently.

Concierge uses its own effort for accurate routing and handoff. Route requests that need careful framing to scoped Reception, which assigns the framing work under the worker rules above. Check each Claude executor for the selected Haiku effort, including `xhigh` for Concierge.

The current operational Codex Foreman is an orchestrator. Target decision-facing Foremen are operator-owned harness-wide Sages with the adopted Astra 6.3 `ultra` and target Fable 5.2 `ultracode` selections. Their operational duties transfer only through accepted cutover; preserve these separate bindings rather than lowering them as orchestrators. These Sage policy selections do not establish effective native settings or activation. If the exact native model, effort, or required toggle is unsupported, retain an accepted interim through the owning workflow; add no proof-only invocation or cutover gate.

Treat defaults as selected policy. Verify supported model/effort controls, effective selection, and persistence separately; acceptance of a configuration request proves none of the other observations. Source guidance neither activates nor transfers a role. Evaluate missed escalation, authority and hold preservation, outcome quality, and total orchestration, handoff, recovery, and model cost under [#740](https://github.com/nisavid/provingkit/issues/740). The Sage serial/delegation and resource-stewardship study under [#804](https://github.com/nisavid/provingkit/issues/804) informs later guidance without becoming a current cutover prerequisite; no new experiment is required for this cutover.

## Creative work

Use these selections for creative work, separated into non-writing creative work (including visual, UI, UX, and agent-experience design, and 3D modeling) and creative writing. 3D modeling counts as creative work, including a first pass or prototype, regardless of roughness or detail. The selections below for design and other non-writing creative work do not cover writing, and finished copy inside a design gets its writer from the [published-text](#published-text) rule. For creative writing only, where a list below accepts either Fable 5.2 or Opus 5.6, neither comes first: choose by fit, then take the lowest-cost proven pair that keeps the judgment margin. The [published-text](#published-text) rows below the top tier keep their own order. Apply [availability](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available), [fallback recording](capability-probes-and-fallbacks.md#apply-fallbacks), [effort eligibility](effort-policy.md), and the [Fable target proof](capability-probes-and-fallbacks.md#prove-fable).

### Creative work below the top tier

Use this tier for most creative work.

#### Design and other non-writing creative work

- **Preferred:** Claude Opus 5.6 (`xhigh` or `high`, Ultracode on or off). Opus 5.6 is the only preferred model here because, in the operator's judgment, it leads the other models by a wide margin in visual and aesthetic work, and no other current model is a sound pick for design or 3D modeling. A task waits for Opus 5.6 when a route to it will be back within the time the task can wait ([availability](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available)).

#### Creative writing below the top tier

- **Preferred:** Gemini 4 Neon (`xhigh`, `high`, or `medium`, Swarm on or off), or GPT-6.3 Astra (`ultra`, `xhigh`, `high`, or `medium`). Gemini 4 Neon is the default; choose Astra 6.3 where Gemini 4 Neon cannot be used now or fits the task less well.
- **Acceptable at higher cost, when neither preferred model is available in time:** Claude Fable 5.2 (`high` or `medium`, Ultracode on or off), or Claude Opus 5.6 (`xhigh` or `high`, Ultracode on or off).

Never choose Fable 5.2 over Gemini 4 Neon when both are available: in the operator's judgment, Gemini 4 Neon is the better writer.

### Top-tier creative work

The top tier is creative work that is the most challenging, the most at stake, or the most risky. The kind of text or medium alone never puts a task there.

- **Creative lead:** select Claude Fable 5.2 at `max` ([named Max selection 1](effort-policy.md#named-max-selections)). It directs the work and leads by example. It prefers to consult GPT-6.3 Astra at `max` ([named Max selection 2](effort-policy.md#named-max-selections)) and reconcile with it before committing to an initiative, a judgment, or an adjudication. If Fable 5.2 at `max` cannot be used within the time the task can wait, Astra 6.3 at `max` ([named Max selection 2](effort-policy.md#named-max-selections)) leads. Because consultation is a preference, the work then goes on without a consultant, and the record says so (likewise if Astra 6.3 at `max` is unavailable as consultant while Fable 5.2 at `max` leads). If neither can be used at `max` in time, report that there is no eligible lead; never pick a weaker lead silently.
- **Most of the work (design and other non-writing creative work):** prefer Claude Opus 5.6 (`xhigh`, Ultracode on or off) first. When Opus 5.6 is unavailable in time, use GPT-6.3 Astra (`ultra`, `max`, `xhigh`, or `high`; `max` uses [named Max selection 2](effort-policy.md#named-max-selections)). Acceptable at much higher cost when neither is available in time: Claude Fable 5.2 (`xhigh` or `high`, Ultracode on or off).
- **Most of the work (creative writing):** prefer GPT-6.3 Astra (`ultra`, `max`, `xhigh`, or `high`; `max` uses [named Max selection 2](effort-policy.md#named-max-selections)). Acceptable at much higher cost when Astra 6.3 is unavailable in time: Claude Fable 5.2 (`xhigh` or `high`, Ultracode on or off), or Claude Opus 5.6 (`xhigh`, Ultracode on or off).

## Creative roles

Use these selections for a brief that runs on Impeccable's lead-and-executor split. They are role bindings for that brief. The stack that owns the repository the brief changes casts them; they create no standing seat.

| Role | Below the top tier | Top tier |
| --- | --- | --- |
| Creative lead: the direction contract and the comp round | Opus 5.6 (`xhigh` or `high`), where its route carries Impeccable and the medium. | [Top-tier creative lead](#top-tier-creative-work) |
| Comp approval, where the medium has a comp | The operator. No model approves in the operator's place. | The same |
| Executor: everything between the approved direction and the finish review | Opus 5.6 where a route carries the medium. Otherwise the lead's session builds. | Go down the [top-tier creative work](#top-tier-creative-work) non-writing list for most of the work (starting with Opus 5.6), and take the first selection whose route carries the medium. When the lead is Fable 5.2, a worker in the lead's own harness is Opus 5.6, and Fable 5.2 only when Opus 5.6 cannot run there. If no eligible route carries the medium, the lead's session builds, and the record says so. |
| Finish reviewer, in a fresh context that did not write the contract | The same choice as the lead's row | Fable 5.2 `max`, reconciled with Astra 6.3 `max` ([named Max selection 1](effort-policy.md#named-max-selections) and [top-tier creative lead](#top-tier-creative-work)). If Fable 5.2 at `max` cannot be used within the time the task can wait, Astra 6.3 at `max` ([named Max selection 2](effort-policy.md#named-max-selections)) reviews, still in a fresh context that did not write the contract, and the record says so. If neither can be used at `max` in time, report that there is no eligible finish reviewer. |

Check that a route carries the medium before casting an executor outside the lead's harness. Work the executor returns as text travels on any route that returns text. A built surface also needs the executor's harness to hold the same Impeccable version and engine as the lead's, with write access and a way to capture. Verify these on the target, and do not infer them from the model's capability or from another surface.

Impeccable's shipped agents declare `model: inherit`, so each takes the model of the session that starts it. Cast that session, or pass the model where the creation surface has a model field.

The lead takes work back on the three signals the equipment already gives: a `rebuild` disposition, two misses on one plate, or a gate that names its route after three failed attempts. It takes back the named regions or the first viewport, never the whole surface.

For a medium with no comp, the lead hands the executor two exemplars and one near miss with its reason, beside the contract. An exemplar states no fact the contract does not give. When the executor's harness has its own installed Impeccable, the brief says that the contract in the prompt governs.

Each brief records the model and effort that ran in each role, what the executor decided on its own, the review's disposition words, and the number of rebuilds.

Apply the [non-writing creative efforts below the top tier](#design-and-other-non-writing-creative-work) where the table names no narrower effort, [effort eligibility](effort-policy.md) (including [named Max selections](effort-policy.md#named-max-selections)), [availability](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available), [fallback recording](capability-probes-and-fallbacks.md#apply-fallbacks), and the [Fable target proof](capability-probes-and-fallbacks.md#prove-fable) as elsewhere.

## Exceptional cognitive work

The [published-text writer rule](#published-text) and [Creative work](#creative-work) govern authorship and creative assignments independently of the cognitive threshold below.

For work outside published-text authorship, creative work, the next-decision selections, and the named role bindings above, reserve GPT-6.3 Astra or Claude Fable 5.2 for work that is both **high-stakes** and demands at least one of deep cognition, intuitive hypothesis, analysis or synthesis, thoughtful articulation, or judgment over substantial unknown unknowns. Below `max`, prefer Astra 6.3 at the effort the [effort table](#ordinary-casting) gives, and use Fable 5.2 at that same effort only when no Astra 6.3 route will be [available](capability-probes-and-fallbacks.md#decide-whether-a-route-is-available) in time. For `max`, apply either a [named Max selection](effort-policy.md#named-max-selections) (including selection 4 for Fable 5.2 at `max`) or every [`max` gate](effort-policy.md#max-effort). Outside the named Max selections, casting Astra or Fable by the next decision selects the model alone, and the role counts as exceptional only if the assignment independently meets this high-stakes conjunction or uses Fable as the [authorized deep-cognition fallback when Daybreak Blue is unavailable](daybreak-routing.md#unavailable-daybreak-blue). Astra is the more economical exceptional option; use it for a bounded assignment that preserves the high-stakes judgment, not to enlarge scope. Every Fable selection requires a current successful [target proof](capability-probes-and-fallbacks.md#prove-fable). This general-tier conjunction does not replace the more specific Fable security fallback rule.
