# Surreal Intercom

Surreal Intercom supplies communication between agents: addressed messages,
retained attempts, exchange correlation, and truthful partial outcomes. It is
usable independently of Rolecasting, which retains delegation and supervision.

Invoke `$surreal-intercom:communicating-with-agents` in Codex, or load
[Communicate With Agents](skills/communicating-with-agents/SKILL.md) through the
client's supported skill mechanism. Resolve helpers from that skill's installed
resources. The Claude projection serves Claude Code; actual Claude Desktop
exposure is established separately during adoption.

The source supports two distinct directions between existing conversations:

- [To Claude](skills/communicating-with-agents/references/claude-mcp-sender.md):
  the ordinary first send addresses a local Claude agent by name, through the
  sender's own `claude mcp serve` child, one `ListAgents` listing, and one
  `SendMessage` call, with no step by the recipient. A recipient-prepared route
  remains the fallback when the caller supplies one. The layout comes from an
  observed `ListAgents` result of a `claude mcp serve` child listing Claude
  Desktop sessions. The supported duration units come from the Claude Code
  2.1.331 formatter.
- [Claude to Codex](skills/communicating-with-agents/references/codex-owner-admission.md)
  through exact-recipient owner discovery and inherited-settings admission.

The [Codex Daybreak recipient](skills/communicating-with-agents/references/codex-daybreak-recipient.md)
source procedure adds a fresh local, projectless, unforked child with a harmless
ordinary bootstrap, followed by explicitly selected tasks. The native caller
creates and reads the child; the helper retains those observations, checks saved
Daybreak selection, and submits each task with `gpt-6-sol`, `medium`, and
`daybreakBlue`. Pending observations and explicit continuations retain their
original references without replay. Effective program/backend selection and live
compatibility remain unqualified.

The [Antigravity Gemini worker](skills/communicating-with-agents/references/antigravity-gemini-worker.md)
procedure hands one authorized task to a Gemini worker that the caller starts in
the Antigravity CLI, with the model, effort, and permission mode the caller
selected, and can continue that conversation later. It checks the sign-in, the
offered models, and the options it passes before it sends, whatever version of
the CLI is installed, reports each outcome separately, and never resends. It is verified for Claude Code callers only; a
Codex caller's part awaits ChatGPT access.

The [older explicit busy and idle operations](skills/communicating-with-agents/references/codex-ipc-sender.md)
retain their separate contracts. Selecting one is an explicit operation choice.

Each caller supplies its actual recipient binding, applicable permission and
holds, and a protected external store/capture location. Existing settings remain
inherited by ordinary sends. Source and synthetic checks do not qualify current
app compatibility, receiver reliability, installation, or ordinary adoption.

A normal send reports observed status and stable references. Submission does not
imply receipt, a reply, or completed work. The
[retained mailbox](skills/communicating-with-agents/references/native-codex-mailbox.md)
preserves original attempts; caller-owned reply observation and reconciliation
continue those references without automatic resend. These sender commands do not
supply a portable reply observer or background waiter.

The operator decided on 2026-11-19 that Claude's requested reply starts a turn
in a Codex sender's chat while the sender's app is running. Nothing is promised
across Quit, and the mechanism is still to be chosen; this source does not yet
provide that wake.

The plugin includes one skill and contained Python resources. It supplies no MCP
server or daemon. [License](LICENSE).
