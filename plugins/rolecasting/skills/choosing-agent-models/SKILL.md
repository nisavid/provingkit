---
name: choosing-agent-models
description: Use when selecting model and effort for new workers or execution continuations, classifying execution security scope, diagnosing routing blocks or refusals, or when the operator questions whether you or your model should do the work. Also use before taking on yourself, even within your own task, with no model chosen for that work, finished prose for publication or operator approval; other creative work; visual, UI, or UX design, or an interface agents use; building or changing anything in a 3D tool; a hard technical problem, such as one you cannot yet see how to solve; drawing a conclusion or recommendation from many sources; security work; or a decision hard to reverse, costly if wrong, or built on later.
---

# Choosing Agent Models

## Scope

Own model and effort selection after [delegating-cross-agent-work](../delegating-cross-agent-work/SKILL.md) settles target, ownership, transport, authority, and assurance. Model choice is a separate decision; it cannot repair those boundaries. These rules select by the work, whoever does it. Before doing covered work yourself with no model chosen for it, or when the operator questions your model, apply [the check](references/general-tiers.md#when-you-would-do-the-work-yourself). First distinguish [ordinary peer messages from execution assignments](references/capability-probes-and-fallbacks.md#distinguish-messages-from-execution-assignments). Classify complete bounded execution before each assignment, continuation, and review; read [scope classification and refusal diagnosis](references/classifying-security-work.md). Previous assignments do not carry classification forward.

Apply [appointment configuration and scoped overrides](references/appointment-and-scoped-overrides.md).

## Selection Order

[Published-text rules](references/general-tiers.md#published-text) supersede conflicting tiers.

Apply [effort eligibility](references/effort-policy.md) everywhere: Astra/Fable and Sol/Opus require `medium` or higher (including inherited or fixed); OpenAI and Anthropic `max` requires every gate unless a [named Max selection](references/effort-policy.md#named-max-selections) applies. Terra Low/Medium/High follow task and role boundaries; exclude Luna XHigh/Max and Sol Light.

1. Select Jev first only when the **complete narrow operation** is a suitable System One typed text judgment passing current availability, capability, effort eligibility, and authority [gates](references/jev-suitability.md); then stop.
2. For actual cybersecurity work, obviously cybersecurity-related work with another primary domain, and cybersecurity-adjacent work, apply [Daybreak Blue routing and fallbacks](references/daybreak-routing.md).
3. Otherwise [cast by the next decision](references/general-tiers.md) using its tiers and role bindings.

## Prove Target Capability

Select model and effort deliberately under the selection order for every new thread, task, session, or subagent, passing all supported creation fields; global, desktop, and parent defaults never substitute. Set model on model-only surfaces, recording missing effort control; inherit model only without a model field, recording proven binding and reason. Apply [field and continuation rules](references/capability-probes-and-fallbacks.md#pass-every-supported-selection-field), including native Codex subagents and Claude Code's Agent tool.

Use the newest proven version of the same named GPT or Claude model (GPT-6.2 Sol supersedes earlier Sol), preserving its role and gates. Read [capability and fallbacks](references/capability-probes-and-fallbacks.md) for successor identity, exact catalog/schema intersection, fixed selection, Fable proof, availability, and fallbacks. Never invent a slug, infer support from another surface, or treat selection as invocation authority. Return `adapter:model-selection-record` for ordinary same-leader selection; it proves the selected request and observed capability, not actual execution or authority.
