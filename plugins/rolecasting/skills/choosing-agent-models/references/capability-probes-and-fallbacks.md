# Capability Probes And Fallbacks

## Distinguish Messages From Execution Assignments

Determine what the operation asks the recipient to do before selecting settings.
An ordinary peer message communicates within an already accepted assignment,
without assigning new execution or selecting a settings change. Use
`surreal-intercom:communicating-with-agents` and preserve the recipient's
applicable selection. Omit optional model and effort overrides, even when the
message tool exposes them. The sender's model, role, or coordination defaults
supply no recipient selection.

If the actuator requires a model or effort value, use the recipient's applicable
bound selection for each required field. When a required binding is unknown,
retain that uncertainty and return `NEEDS_CONTEXT` for the missing binding;
leave the send unresolved rather than filling it from caller or global defaults.
An omitted override establishes request shape, not effective or persistent
settings preservation.

Creating a worker, assigning new execution, or continuing selected execution
uses Rolecasting's selection and continuation gates below. An intentional
settings change also requires its applicable authority and capability. Determine
the branch from the work and accepted assignment, not labels such as "follow-up"
or "handoff" or the presence of a message field. Preservation never waives an
applicable task requirement, security classification, account binding, or
invocation authority; unresolved requirements keep their existing disposition.
Those gates apply to the selection resolved under
[appointment configuration and scoped overrides](appointment-and-scoped-overrides.md).

## Prove An Exact Pair

1. Identify the exact target family, surface, version, executor, and transport
   from the frozen invocation plan; an explicitly witnessed consumer also binds
   the authenticated invocation topology receipt.
2. Require a currently fresh catalog observation. For Daybreak, including continuations, reuse an unchanged observation inside its declared freshness window; refresh only when missing, stale, or invalidated. Use `codex debug models` for a needed Codex refresh or the target harness's live model catalog for another target.
3. Inspect the target executor tool or schema for accepted model slugs and reasoning efforts.
4. Resolve the newest proven same-name GPT or Claude version below, then apply [effort eligibility](effort-policy.md), including fixed and default efforts.
5. Map display labels such as Terra Light/Low to the exact executor's supported native model and effort labels using current target evidence. A release announcement or comparison is not execution support; never invent a Terra slug or a native `light` alias.
6. Record the exact live-catalog and target-executor-schema intersection, and pass only a pair present in both.

Anthropic lists `claude-haiku-5-5` for the Claude API and advertises
`xhigh` and `max` for it there. Verify the selected Haiku pair on the exact
Claude executor. Rolecasting excludes Haiku `max` under [effort eligibility](effort-policy.md).
[Haiku 5.5 model ID](https://platform.claude.com/docs/en/models/haiku-5-5/overview) · [Claude effort support](https://platform.claude.com/docs/en/build-with-claude/effort)

For an explicitly selected versioned ordinary current-tree Cloud profile,
product build may be recorded as unavailable when the consumer does not need
it and the exact surface/controller capability binding is frozen. Bind the
profile revision and actual observations; an environment publication version
is not a product version. Desktop/CLI and witnessed requirements are unchanged.

Catalog presence never proves that a native subagent, task, CLI, app-server,
remote API, or peer accepts the pair. Proof for one product surface does not
prove its paired surface. Model support also does not prove relationship,
ownership, transport, or assurance. Apply the [model and effort
rules](#pass-every-supported-selection-field), including fixed bindings for absent controls,
and the [Ultracode rules](#bind-claude-ultracode) for the exact executor.

## Pass Every Supported Selection Field

For model and effort, choose deliberately under the existing selection order
before creating any agent thread, task, session, or subagent. Inspect each
field independently. Apply the [separate Ultracode rules](#bind-claude-ultracode)
to the toggle.

| Target controls | Creation request and selection record |
| --- | --- |
| Model and effort | Pass the selected model and effort explicitly, even when they equal the global, desktop, or parent defaults. |
| Model only | Pass the selected model. Record that the surface exposes no effort control and the observed fixed effort or its absence. |
| Effort only | Pass the selected effort. Record the inherited model binding and the absence of a model control. |
| Neither | Record the inherited model and effort binding and why neither can be set. |

For creation and execution selection, omit a model or effort field only when
the exact surface does not expose it. Model inheritance is
permitted only without a model field, with its binding and reason recorded.
For every unavailable control, establish the fixed binding sufficiently to
pass suitability, effort eligibility, and consumer requirements before sending
task data. A missing effort control does not waive a named-family effort floor;
an unknown or ineligible binding returns `NEEDS_CONTEXT` or `BLOCKED` through
the existing route gates. Never invent an unsupported field or value.

Claude Code's Agent tool and native Codex subagent or task creation follow the
same rule. Set Claude Code Agent `model` and `effort` when supported; this is
the instruction to expose its effort control. If the actual tool schema still
lacks effort, set model and record that limitation. For CLI and app-server
creation, bind the outgoing creation fields and any separate turn-level effort
control before the first worker inference. A selected pair written only in a
plan or worker prompt does not apply an exposed request field.

Retain the actual outgoing selection fields with the selection record, including
omission reasons and proven fixed bindings. This establishes requested
configuration, not actual model execution or product-enforced authority.

## Bind Claude Ultracode

Claude Ultracode is a mode with a separate on/off state. A legacy
`Ultracode` selection requests `xhigh` effort with Ultracode on. Record
model, effort, and the toggle selection independently, including an explicit
on, off, or executor-default choice. A default is not a claim that the mode
is on or off. Use the exact executor's supported native fields and values.
For executor-default, use the exact executor's documented default selection
form, including omission of the toggle field when that is its supported form.
Record the deliberate default selection and its supporting evidence at creation
and continuation. This toggle-specific rule does not relax the model or effort
field requirements; never infer an on/off state from default selection.

When a specific toggle state is required, bind its supported control or a
proven fixed state before dispatch, apply supported controls, and verify the
required state separately from the effort. An unsupported required state makes
the route unavailable; an unknown required state returns `NEEDS_CONTEXT`.
Keep requested settings separate from effective selection and persistence
readback. [Claude Code model configuration](https://code.claude.com/docs/en/model-config)

## Bind Gemini Swarm

Gemini Swarm is a separate on/off mode in Antigravity. Record model, effort,
and Swarm state independently, stating whether Swarm is on, off, or left to the
harness's default. A default is not a claim that Swarm is on or off; use the
exact executor's supported native fields and values. An executor's own label
can join the model and the effort, as in Antigravity's `gemini-4-neon-xhigh`,
and still requires recording model, effort, and Swarm state separately.
[Antigravity model documentation](https://antigravity.google/docs/models/)

Swarm on is required for [performance optimization and hill-climbing
orchestration](general-tiers.md#performance-optimization-and-hill-climbing-orchestration).
Elsewhere, turning Swarm on is a deliberate choice made when the work gains
from parallel workers. A route whose controls cannot turn Swarm on cannot carry
a selection that requires it (see
[route availability](#decide-whether-a-route-is-available) for the
consequence); an unknown required state returns `NEEDS_CONTEXT`. The Ultracode
rules for [verification](#bind-claude-ultracode),
[continuation](#re-prove-continuation-capability),
[probe failure](#handle-probe-failure), and
[scoped overrides](appointment-and-scoped-overrides.md) apply to Swarm in the
same way.

## Resolve Named Successors

The written GPT and Claude versions are baselines for their named roles. Always select a newer available version of the same named model instead of any lower version, even when the written policy has not caught up. GPT-6.2 Sol supersedes every earlier Sol. Preserve the named model's role, provider preference, effort policy, authority, and all capability or proof gates; an Astra successor stays Astra, and a Sol successor stays Sol.

Use current provider or target-catalog evidence that establishes the exact advertised slug, same named lineage, and version ordering. A similar slug, guessed version arithmetic, or another named family is not successor proof. Record that evidence and the chosen pair's catalog/schema intersection. Fable successors also need their own current successful target proof; an older version's proof does not transfer.

When a proven newer version is advertised but its required pair is unsupported on the frozen executor, report that route unavailable rather than downgrade to an older version. When an alleged successor's identity or ordering is unproven, report the missing evidence and do not guess or silently select a lower version. A contract-preserving fallback to another eligible named family still follows the owning workflow's target and authority rules. An operator-fixed older model or immutable environment binding that conflicts with this policy requires `NEEDS_CONTEXT` or `BLOCKED`; do not silently alter it or treat it as a version exception.

## Return The Selection Record

For ordinary same-leader work, return `adapter:model-selection-record` bound to
the dispatch identity, execution role, exact target, selected
model and effort or inherited fixed-model binding, current catalog and executor
schema observations, and existing selection authority. Record the source and
freshness of those observations, successor lineage/version evidence, and
effort eligibility, including the task-fit or role-default branch, its judgment evidence, native label mapping, and for `max` requests either the applicable [named Max selection](effort-policy.md#named-max-selections) (which of the four it rests on, why the assignment meets it, and its required gates) or every `max` gate. This record establishes the selected request
and available capability; it does not attest the model that actually executed.
The completed plan binds this record's identity before dispatch. Do not describe opaque provider rerouting as an observed execution fact.

When the selection specifies a Claude Ultracode toggle or a Gemini Swarm state
(on, off, or harness default), record that choice separately from model and
effort, together with any required native control or fixed-state evidence. When
a preferred selection cannot be used now, record the preferred selection, why
it could not be used, and the selection made in its place, along with any extra
unavailability facts required by the applicable selection order (such as all
three unavailable models for the [published-text last
resort](general-tiers.md#published-text) or an omitted [top-tier creative
consultant](general-tiers.md#top-tier-creative-work)). When the task waits for
a route instead of taking another selection, record the selection it waits for,
why that selection cannot be used now, and when it is expected back.

An explicitly witnessed consumer additionally requires its authenticated
`adapter:model-selection-receipt`. An ordinary record cannot substitute for
that receipt, create issuer authority, or increase any assurance dimension.
Stronger model or effective-authority minima still block an insufficient route.

Model selection does not grant authority to invoke a model, peer, CLI, API, or external harness. Capability inspection and any proof invocation must remain within the authority already granted by the operator and worker contract.

During an already authorized no-task-data refresh, you may inspect route metadata exposed for unrelated tasks, including advertised model availability; this does not authorize reading task data. An existing task is eligible only when delegation created it for the current source task and bounded purpose, or the operator identified it as a same-purpose companion. Do not use an unrelated task as an execution or authorization route for current-task work, including to execute with its model or under its account, entitlement, permissions, or context.

## Re-prove Continuation Capability

Apply this section to execution continuations under the
[operation boundary](#distinguish-messages-from-execution-assignments).

### Ordinary current-tree Cloud

For the explicitly selected versioned native-tree profile, establish that the
current controller still owns the exact observed target and binding generation
for the authorized bounded purpose. Retain the original requested selection,
its source, current capability observations, authority, and consumer minima.
Reclassify the continuation's work and confirm that this retained selection
remains suitable. Reuse unchanged observations within their valid binding and
freshness window; refresh when stale, absent, or invalidated by a relevant
change. Initial selection alone does not establish continued suitability.

Pass the supported selection fields under the field-specific rules above,
including the documented Ultracode executor-default form. If it exposes
none, retain the established requested binding and record that no field can
change it; do not invent a separate account or served-model readback. This
establishes requested configuration and current native capability, not actual
model execution. Missing required binding or capability blocks the operation.
A required Ultracode state must also be verified separately on continuation;
an unchanged requested model or effort does not establish its toggle state.
A replacement child must meet creation requirements. A new root or lost
controller continuity requires verified new bindings or explicit handoff, not
restoration from an old target string.

This branch applies only to ordinary current-tree Cloud operations. It does
not relax Desktop/CLI, foreign/account-routed, or witnessed requirements, and
cannot satisfy a consumer requiring stronger model or account evidence.

### Other continuation routes

Initial capability proof does not prove continuation capability. Before sending continuation task data, require a currently fresh observation of the same private account binding and the exact selected model on the continuation surface. Reuse an unchanged observation inside its declared freshness window; run a new no-task-data refresh only when the observation is missing, stale, or invalidated by a tuple change. A task or session ID and its stored provider or model are useful identity facts, but a shared session database is not account-affinity evidence.

Require the continuation actuator to select and observe the same private account binding used for the successful initial dispatch. If it cannot, treat capability as unproven and fail closed without sending the continuation payload. A newly created dedicated task or session still requires the owning workflow's creation authority and a fresh capability proof; it does not make an unrelated task eligible.

Pass the deliberately resolved model and effort in every supported continuation
field. When a continuation has no selection control, verify and record its
retained binding; a stored model alone cannot establish current account affinity
or effort. Apply the field-specific rules above without silently inheriting a
global, desktop, or parent default. A continuation that creates a replacement
thread, task, session, or subagent must also satisfy the creation requirement.
Recheck any required Ultracode state separately before sending task data. Apply
any supported native control and require confirming state evidence or a
currently proven matching fixed state; a setter alone is not confirmation. A
stored model alone does not establish the toggle.

## Handle Probe Failure

Treat capability as unproven when the executable is absent, a probe exits nonzero, output is malformed or unparseable, or the surface cannot isolate the requested scope and authority. Record the attempted surface, probe, and result. Never invent a slug, selection field, or dispatch.

When a task that must be isolated cannot be created or verified, do not dispatch: return `NEEDS_CONTEXT` or `BLOCKED` so the owning workflow can select its no-runnable-route disposition. Unrelated-task reuse is never a fallback.

Use a sufficient native route only when it preserves the original task contract.
Apply the [model and effort rules](#pass-every-supported-selection-field) and the
[Ultracode rules](#bind-claude-ultracode) to that route, including any
documented omission that selects executor-default. Unknown defaults cannot
establish a required suitability or policy gate. Fixed low defaults are
ineligible for Astra/Fable and Sol/Opus, while other models follow their own
effort rules. If no eligible binding can be established, do not dispatch:
return `NEEDS_CONTEXT` with the missing fact or `BLOCKED` with the
failed-probe evidence.

## Decide Whether A Route Is Available

For every route bound to an account, a route is available when the caller observes that it exists and that its sign-in works, and no current observation shows its subscription out of quota with no reset inside the task's schedule. Record a quota that cannot be read as unknown; it does not make the route unavailable. A route that is unavailable cannot be used now, and a route that is out of quota now with a reset inside the task's schedule is available but likewise cannot be used now. A route that cannot carry the effort or the Swarm state that a selection requires is unavailable for that selection.

Between two preferred models, use the one that can be used now; do not wait for the default one. Before moving below the preferred models, whether to a substitute, a higher-cost model, or a last resort, wait for a preferred model that will be back in time.

[Exact model and effort proof](#prove-an-exact-pair) for the target (including [Fable target proof](#prove-fable)) and the conditions for [Daybreak routes](daybreak-routing.md) are separate requirements.

## Apply Fallbacks

When a preferred selection is not [available](#decide-whether-a-route-is-available) in time, use the next eligible selection in the order the applicable section gives, and do not go outside that order. Where a section gives no order, such as [ordinary casting](general-tiers.md#ordinary-casting), the rest of this section applies. A `max` selection keeps the [named Max selection and Max effort rules](effort-policy.md#max-effort), whichever model it falls to. Record the preferred selection, why it could not be used, and the selection made in its place whenever a preferred selection cannot be used now. A policy preference is not a request for one exact model, so stepping down an applicable order is not a silent substitution when the record says so. Never run a model merely to prove a route. A [Fable proof invocation](#prove-fable) needs the operator's explicit authorization.

Within a selected model's allowed efforts and for roles without a fixed effort, choose the lowest accepted effort that preserves the task's judgment margin and passes [effort eligibility](effort-policy.md). Raise effort before widening scope or changing models when reasoning can resolve the uncertainty.

Prove every replacement model-effort pair independently in both the current catalog and executor schema, including a lower effort on the same model. Outside a rule that sets an explicit selection order, consider eligible Terra alongside Sol or Opus when the task fits its economical frontier and existing target/authority boundaries. Rejecting the requested pair establishes no capability for an alternative. Evidence for GPT does not prove an Opus pair, and schema support alone does not prove catalog availability. Leave any unproven replacement unselected. If no proven authorized alternative preserves the task contract, return `NEEDS_CONTEXT` or `BLOCKED` with the missing evidence.

When an eligible GPT-6 Luna pair fits and no stricter selection order excludes it, but the target executor schema lacks it, apply the same fallback gates. Where fallback is authorized, consider suitable Terra, Haiku, Sol, or Opus pairs proven on the settled executor. Pass every supported model and effort field; use a proven eligible fixed binding only for an absent control. Never invent a slug or effort, and report a fallback that materially changes confidence, cost, or speed.

For another harness, inspect its local capability surface and use only its exact supported values. Report an unavailable user-requested exact model rather than silently substituting; moving to the next eligible choice in a policy preference order follows the first paragraph above.

## Prove Fable

Anthropic lists `claude-fable-5-2` for the Claude API. Verify the executor's own model and effort labels. [Claude Fable 5.2 model overview](https://platform.claude.com/docs/en/models/fable-5-2/overview)

Every Fable version requires current successful proof for the exact model-effort pair and target. The proof record must contain:

- harness and version;
- exact slug and requested effort;
- invocation result; and
- an observable successful response.

Help or catalog advertisement is insufficient. If no current successful proof exists, do not invoke Fable merely to establish one. Only the operator's explicit authorization for the exact proof invocation permits the attempt; that authorization does not itself prove availability. Until all fields are recorded after an authorized successful invocation, treat the requested Fable pair as unavailable. A fallback consent decision authorizes only its stated scope; it is not proof that Fable ran or authority to make a proof-only invocation.
