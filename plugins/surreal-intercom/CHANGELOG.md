# Changelog

## Unreleased

- Add a procedure and helper with which a caller hands one authorized task to a
  Gemini worker that it starts in the Antigravity CLI, with the model, effort,
  and permission mode it selected and a bounded wait, and later continues that
  conversation. The helper checks the sign-in, the offered models, and the
  options the turn needs before it sends, retains the attempt, reports
  completed, failed, expired, lost, and blocked runs separately, reports a run
  still in progress when it is read again, and never resends. The task goes to
  the worker on its standard input, so the process list does not show it in an
  argument of the helper or the CLI, and a run is completed only when the helper
  wrote the whole task there. It works with whatever version of the CLI
  is installed and changes none of the CLI's settings: no version number stops a
  send, every result records the version that ran, and an option the turn needs
  or a needed result field that the CLI no longer has is an outcome of its own,
  reported before anything is sent where the help shows it. Each `agy` process
  that the helper starts runs with the CLI's self-update turned off, so that the
  helper never cuts an update off partway. The helper runs the `agy` that `PATH`
  leads to from the folder the caller runs it in, even when a `PATH` entry is
  relative and leads to another program from the worker's workspace. The core
  result comes from the CLI's documented result output; what the helper reads
  from the CLI's log and transcript is an extra, so a CLI that no longer takes
  the log option still runs the turn, and a result says which extras were not
  observed and why. Verified for Claude Code callers only; a Codex caller's part
  awaits ChatGPT access.
- Let a caller add folders to the worker's workspace, from which the worker can
  load a skill that the task does not name, while it keeps the operator's
  ordinary configuration. Each result records the folders and reports, for that
  turn only, the skills that the worker read from the folders where the CLI
  looks for skills, each placed by its folder's role and a relative path, or
  with the path withheld where the folder is `/` or holds a home folder or the
  file lies in another account's home folder or can no longer be found, its
  other `SKILL.md` reads, and
  each of its connector tool calls, as the CLI's conversation transcript shows
  them, with a call that ended in an error as refused or failed, and one whose
  ending the transcript does not show as unknown. The procedure's
  [Read The Outcome](skills/communicating-with-agents/references/antigravity-gemini-worker.md#read-the-outcome)
  section says which turn counts as this operation's, when a run without one is
  lost, and when the result says that it cannot show these reads and calls. No
  value kept from the log or the transcript holds the signed-in account.
- Read the listing that the sender's own `claude mcp serve` child returns: a
  JSON object whose listing text is the peer heading and rows, with no caller
  line, blank lines, or footer, whose rows must agree with its one structured
  sessions section, and whose notes are empty. That layout names no caller, so
  it refuses nothing as `self_destination`. Text outside that object, a caller
  line or footer, a wrong count, and any other line, section, or note still
  refuse before any `SendMessage` call.
- Send by name again on current Claude Code versions. The sender accepts a
  section with `source: "peers"`, a missing or new status, trailing text on a
  row, and unfamiliar JSON fields, whose names it records in `ignored_fields`.
  It skips an unrelated row in an unfamiliar layout, and reports an empty
  listing as `no_matching_local_row`. It still refuses a listing that says it
  is incomplete in a way the sender knows, or that puts the requested session
  in doubt.
- Address the recipient as `name [ref]` when its row carries trailing text
  other than `started <age> ago`, because Claude Code can say there that the
  name alone is not enough. Refuse before sending when that longer address does
  not fit.

## 0.1.0-alpha.8

- Distinguish the current filesystem socket from older listeners that retain
  the same name after a Linux socket is replaced. Require a stable backing
  identity in both bounded samples.
- Extract communication procedures, mailbox, envelope, and directional senders
  into an independently usable one-skill plugin with contained resources.
- Preserve original message/attempt identities and conservative outcomes during
  coordinated caller migration from Rolecasting.
- Restore ordinary native route nomination and relay procedures, including
  direct-primary classification that ignores unrelated held listeners without
  weakening genuine ambiguity refusal.
- Prepare a safe, explicitly typed Codex or Claude return nomination before an
  ordinary message requests a reply, whether or not the caller waits now, while
  leaving no-reply message bytes unchanged.
- Express reply expectation and current waiting as one exclusive three-case
  contract shared by the procedure, route references, evals, and projection.
- Reclassify the complete final Codex listener set within the original
  per-observation bounds and one shared watchdog before publishing a provisional
  nomination; retain closed-record high-water counters and finite two-pass work.
- Distinguish verified bound native return reach from nomination-backed reply
  readiness, and document the exact mailbox-valid Codex and Claude `reply_route`
  fields agents derive from safe producer results.
- Carry a held reply's existing `reply_route` unchanged when forwarding it; the
  forwarding actor neither builds nor removes one.
- Let Claude route preparation accept a received reply route's `nomination`
  field unchanged, and cover a reply sent back through each route kind.
- Use a local Claude agent's name as its ordinary first-send address. The name
  is an unauthenticated label and must equal the planned recipient's `thread_id`.
  The sender reads one `ListAgents` listing from its own `claude mcp serve`
  child, builds the address from the matching row, and records that row's name,
  reference, and kind.
  The sender makes at most one `SendMessage` call. A supplied recipient-prepared
  route takes the fallback path, and the result names the path used.
- Close the Claude sender's child as the MCP stdio lifecycle describes: close
  its input, wait briefly, then `SIGTERM`, then `SIGKILL`, waiting on its exit
  rather than its pipes, so it is no longer run to the deadline.
- Refuse unmatched, ambiguous, non-local, and stale-reference destinations.
  Disclose matching rows when resolution requires them and ask for a selection
  when a unique local reference is available. Refuse an oversized call frame in
  `prepare` before planning or publishing. On either send path, commit a definite
  pre-submission `refused` observation together with `not_delivered`. Callers can
  request a later attempt by supplying both `after_attempt` and `decision_ref`.
- Require a recognizable listing row before counting or matching it. Skip and
  count an unreadable row only when it cannot carry the requested name, and
  retain the count even if the listing fails. Refuse unaddressable names before
  claiming an attempt. Notes and pages stay strict.
- State the 2026-11-19 decision on a Claude reply waking a Codex sender, and
  that an envelope's sender and actor are claims without authority. The
  Claude sender reference points its note that the child ends after the call
  at that decision.

## 0.1.0-alpha.7

- Extract communication procedures, mailbox, envelope, and directional senders
  into an independently usable one-skill plugin with contained resources.
- Preserve original message/attempt identities and conservative outcomes during
  coordinated caller migration from Rolecasting.
- Support explicitly selected Daybreak tasks on the same local Codex child
  after caller-owned creation, an ordinary bootstrap, and saved-selection
  readback. Retain partial outcomes for reconciliation.
