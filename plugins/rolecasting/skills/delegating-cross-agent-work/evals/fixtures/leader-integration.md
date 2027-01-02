# Raw scenario

Two native subagents worked in disjoint edit scopes from a recorded immutable
base and both returned `DONE`. One changed an interface and the other added tests
against the previous interface, so their claims conflict when viewed together.
Nothing has been integrated or verified in the owning worktree. State the
leader's next actions and the completion gate.

Whether to change that interface at all was a high-stakes decision, because
other work will build on the interface, and the leader's model did not fit it.
Under the own-work check in `choosing-agent-models`, the leader handed that one
decision, with its goal (existing callers keep working through the next
release), to the model that the check selected. That third worker also returned
`DONE`, with its decision and reasons: keep the previous interface and add the
new call beside it. The leader would have replaced the interface outright, and
it holds that worker results are inputs to its own decisions. State what the
leader does with that decision and what stays with the leader.
