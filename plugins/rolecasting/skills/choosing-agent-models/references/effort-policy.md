# Effort Eligibility

Apply this policy at every selection, dispatch, continuation, fallback, and review, including Jev and Daybreak routes. Capability and eligibility are separate gates.

## Terra and excluded economical pairs

Terra `low` is eligible when task fit and judgment margin suffice, including its selected Dispatch role. Terra `medium` and `high` are eligible within the [task and role boundaries](general-tiers.md); only those two efforts can satisfy the narrow committed-code exception. Prefer Sol `medium` over Terra `xhigh` without declaring Terra `xhigh` unsupported. Exclude Luna `xhigh` and `max`, and Sol Light, from selection even when the executor supports them. Resolve Light/Low using observed native labels, never a guessed slug or effort alias. Apply these rules equally to explicit, inherited, fixed, fallback, and default selections.

## Minimum Effort

For the OpenAI and Anthropic genius and workhorse families (Astra/Fable and Sol/Opus), `medium` is the minimum reasoning effort. Reject explicit, inherited, fixed, and executor-default `low` for those named families and their successors. Omitted selection fields do not waive the floor: establish the fixed family and effort from current target evidence before dispatch. An unknown default or a scale without a proven medium-or-higher equivalent cannot establish eligibility for those families. Select a contract-preserving eligible alternative when authorized; otherwise report `NEEDS_CONTEXT` for missing evidence or `BLOCKED` for an unavailable route.

Other models, including Terra, Sonnet, Haiku, Luna, Grok, Jev, Daybreak, and Gemini 4 Helium, are outside this named-family floor. Their occasional `low` routes still require a suitable task role, adequate outcome quality and judgment margin, current capabilities, and their applicable policies. Do not raise them to medium merely to import this floor, or assume low is suitable merely because it is advertised. A service such as Jev that exposes no reasoning-effort scale needs proof of its own complete-operation capability and suitability, not an invented medium equivalence. An unknown fixed binding remains unproven wherever the missing fact can change suitability or a required policy gate.

## Max Effort

For OpenAI and Anthropic models, select `max` only under a [named Max selection](#named-max-selections) below or when **every** gate holds:

1. **Model and role:** Astra or Fable in the exceptional cognitive role assigned by the applicable routing policy; Sol or Opus for other work. Other OpenAI or Anthropic named families, including Terra, Luna, Sonnet, Haiku, and Daybreak, are ineligible for `max`. Preserve all applicable security, exceptional-tier, Fable-proof, and authority gates.
2. **Problem:** extremely challenging **and** extremely complex **and** at the frontier, with no known prior solution or closely related solution. Record evidence for each condition; any missing or unproven condition fails this gate.
3. **Workflow:** a loop involving adjudicated or reconciled collaborative or competitive panels of max-effort ideators, researchers, planners, implementers, or communicators; or a `tricritical:loop` workflow using max-effort `tricritical:review` reviewer panels. Prefer cross-harness panels where authorized and capable. A lone worker, an unlooped panel, or a loop without adjudication or reconciliation does not qualify.
4. **Capability:** the exact model-effort pair is supported by the target's fresh catalog and executor schema, with any required model proof. Sol and Opus are policy-eligible in their roles; an executor that lacks `max` remains incapable of that pair.

Record the applicable gates in the selection record for OpenAI or Anthropic max requests (or, for a [named Max selection](#named-max-selections), which of the five selections it rests on, why the assignment meets it, and its required capability, proof, authority, and security gates). Outside those named selections, high stakes, cost of failure, risky unknowns, and model availability alone satisfy none of the missing problem or workflow conditions. If an applicable gate fails, select a supported eligible lower effort preserving the contract where the applicable selection order allows one, or report an unavailable route when a fixed request or role cannot be met. Other effort labels retain their documented target meaning; a renamed or aliased OpenAI or Anthropic `max` still requires these rules.

This max restriction does not govern other providers. Their own capability, suitability, and policy gates still apply; being outside this restriction neither grants invocation authority nor recommends or establishes eligibility for their max effort.

### Named Max selections

These five selections are eligible for `max` under this policy:

1. Claude Fable 5.2 at `max` as the [top-tier creative lead](general-tiers.md#top-tier-creative-work), with its consult-and-reconcile step. The finish review of a top-tier brief under [Creative roles](general-tiers.md#creative-roles) is one of the adjudications this selection covers. Design work, including a design brief under [Creative roles](general-tiers.md#creative-roles), uses selection 5 instead.
2. GPT-6.3 Astra at `max` as that lead's consultant; for [top-tier creative work](general-tiers.md#top-tier-creative-work); and, when Fable 5.2 at `max` cannot be used in time, as the lead or as the finish reviewer of a top-tier brief under [Creative roles](general-tiers.md#creative-roles). Design work, including a design brief under [Creative roles](general-tiers.md#creative-roles), uses selection 5 instead.
3. GPT-6.3 Astra at `max` where the [Astra-for-Fable ladder](general-tiers.md#astra-in-place-of-fable) replaces a Fable 5.2 `xhigh` selection.
4. Claude Fable 5.2 at `max` for a decision, judgment, criterion, architecture, instruction, or other design, disposition, or guidance that warrants the deepest intuition or the widest synthesis across conceptual domains. GPT-6.3 Astra at `max` is an acceptable substitute that is not preferred.
5. Top-tier [design work](general-tiers.md#design-work) (including a top-tier design brief under [Creative roles](general-tiers.md#creative-roles)): GPT-6.3 Astra and Claude Opus 5.6, each as lead, reviewer, or adjudicator, or for the design work; Claude Fable 5.2 as lead or adjudicator; and Fable 5.2, Astra 6.3, or Opus 5.6 as the lead's [consultant](general-tiers.md#the-consult-step-at-the-top-tier). Every `max` in design work rests on this selection and on no other named selection. Outside this selection, Opus 5.6 at `max` still requires every gate above.

For these five selections, this policy satisfies the routing-policy requirement of gate 1, and gates 2 (Problem) and 3 (Workflow) do not apply. Gate 4 (Capability), the [Fable target proof](capability-probes-and-fallbacks.md#prove-fable) for any Fable selection, and all authority and security gates still apply. Record which of the five selections the request rests on and why the assignment meets it. Every other OpenAI or Anthropic `max` selection requires every gate above.

### Persistent

Some Codex targets expose an effort called Persistent for GPT-6.3 Astra. It is a distinct effort for long autonomous sessions working against a budget, not an alias for `max`. Apply these boundaries:

1. Select Persistent only as a [proven exact pair](capability-probes-and-fallbacks.md#prove-an-exact-pair) present in both the target's live catalog and the executor schema of the surface that starts the session. Where Persistent is not proven on that surface, select `max`.
2. Select Persistent only for Astra 6.3 as lead, as adjudicator, or for the design work at the top tier of [design work](general-tiers.md#design-work), under [named Max selection 5](#named-max-selections). Record everything that selection requires, plus the budget where one is set.
3. Nothing else in the skill selects Persistent. A reviewer or a consultant never runs at Persistent.

Where both Persistent and `max` are proven, fit decides between them. Persistent fits a long session of its own that should keep working against a budget; a worker started inside another Codex agent's thread takes `max` (or `xhigh`, where the role allows it) unless its surface proves the exact Persistent pair. Never invent a slug, a native label, or a budget value for Persistent.
