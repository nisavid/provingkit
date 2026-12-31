# Submit a peer message through an owned Claude MCP child

Use this procedure for a message to a Claude agent under the applicable
original or standing authority. The ordinary first send to a local Claude agent
addresses it by name: the sender starts its own `claude mcp serve` child, finds
the name in that child's `ListAgents` listing, and makes one `SendMessage` call.
The recipient does nothing first. Prepare that request with the `prepare`
operation of [Claude route nomination](claude-route-nomination.md), which
resolves the caller's own `claude` launcher. A recipient-prepared `uds:` route
from the same procedure remains the fallback, used only when the request
supplies it. Do not ask the operator to supply a launcher, socket, request JSON,
or authority URI. Load this reference
and record the reviewed source revision before dependent execution. [Peer
binding and authority](peer-messages.md) governs the communication boundary;
[mailbox bookkeeping](native-codex-mailbox.md) governs retained obligations and
reconciliation.

The sender module is [scripts/claude_mcp_sender.py](../scripts/claude_mcp_sender.py). It uses [peer_message.py](../scripts/peer_message.py) to serialize a retained message and actual submitting actor. This is source support for a narrow stdio MCP profile. It establishes no installed release, live compatibility, authenticated grant, or native peer identity. Operational use, Claude startup, private-data disclosure, sending, installation, and adoption retain their separate gates.

## Bind inputs and authority

Use an existing, explicitly bound local SQLite mailbox with working locking. Preserve its path across replacement intake; never substitute an empty store for a missing recovery store. The store retains payloads, requests, targets, and tool results that may be private. Keep the store, journals, request files, and evidence under the owning task's protection and retention policy, outside committed source.

Plan an immutable message with `message_id`, `sender`, `recipient`, `owner`, `payload`, and `authority_ref`; supply the actual `holds`. Identities contain exactly `thread_id` and `host_id`. Preserve the original sender when forwarding; the submitting `actor` identifies the forwarding actor separately. `owner` retains responsibility for the message obligation; it does not identify the native endpoint’s process owner. Neither identity is authenticated by this module.

Give each distinct message a unique immutable `message_id`. Optional `correlation_id` links related messages in an exchange; it is not the duplicate-suppression identity. When omitted, the serializer uses `message_id` as the envelope correlation value without adding that field to the stored legacy message. Adding it later changes immutable content and is rejected for an existing identity. Preserve payload text, authority references, holds, and the referenced constraints transitively; serialization does not resolve or verify those references. Check the original grant, releases, recipient, actual actor, and retained holds before action. Existing verified grants, including their valid transitive scope, can cover ordinary calls; helper use alone does not require a fresh per-hop approval. Forwarding grants no new authority or ownership.

The trusted local UTF-8 JSON request has exactly these fields, and for a later
attempt also the pair described under reconciliation below:

- `message_id`, `attempt_id`, and `evidence_ref`: nonempty strings; the JSON-escaped attempt ID is limited to 256 characters by the source validator.
- `actor` and `recipient`: the identity objects above. The request recipient must equal the planned recipient. On the name path its `thread_id` must also equal `name`; otherwise the sender returns `recipient_name_mismatch` before any claim or listing.
- Exactly one address: `name`, the recipient's readable name as a `ListAgents` row
  prints it, optionally with `selection: {"ref": ...}` to check a
  single row's reference or choose among rows sharing the name; or `target`, a
  nonempty recipient-prepared `uds:` route for `SendMessage.to`.
- `command`: a nonempty argument list whose executable path is absolute; the sender passes the exact argument vector with `shell=False`. An explicitly nominated launcher still has its own behavior and side effects.
- `limits`: exactly `operation_seconds`, `stdout_bytes`, and `stderr_bytes`, within the limits below.

The caller binds the executable, arguments, name or nominated endpoint, and
intended receiver using separately permitted evidence. Name preparation resolves
the caller's own `claude` launcher; route nomination obtains those transport
values from the selected receiver. Both preserve the launcher's invoked name.
A request that supplies a route is sent by that route, and the name path is not
tried for it. A name-only request that the name path refuses stays refused: the
sender does not look for a route itself, and no attempt follows a refusal with a
second path. The result's `path` says which was used. The retained request includes the command
arguments; use the authorized environment-backed credential route rather than
secret literals in those arguments. Matching the mailbox recipient does not
prove that the endpoint reaches that recipient. A trusted request is a caller
nomination, not proved binding, authentication, or permission. This module does
not inspect receiver configuration, select an installed build, or verify startup
side effects.

## Bounds and supported protocol

Request reading is capped at 32,769 bytes to reject files larger than 32,768 bytes. That read occurs before the operation deadline. The source does not restrict the request to a regular file or bound blocking open/read acquisition. Use a trusted prepared local file; do not claim a total invocation time bound. Mailbox acquisition and process creation also lack a complete wall-clock bound.

`operation_seconds` must be finite, greater than zero, and at most 60. One deadline covers protocol I/O and the wait after the child's input closes. Each stdout/stderr limit is an integer from 1 through 1,048,576 bytes for that invocation's pipe reads. The reader may consume one extra byte to detect overflow. Outgoing newline-delimited JSON control frames have a 4,096-byte ceiling, including the serialized envelope. This is a source-profile pipe-write ceiling, not a native peer message limit. Partial or failed writes remain uncertain.

The profile requests MCP `2024-11-05`, requires that returned protocol version and a tools capability object, then requests one complete `tools/list` catalog. A non-null continuation cursor is unsupported. It requires exactly one `SendMessage` entry when present. The supported schema profile requires an object with string `to` and `message` properties, exactly those required names, and `additionalProperties: false`. Root title/description annotations and property title/description/default annotations are accepted. The root `$schema` may be absent or exactly `https://json-schema.org/draft/2020-12/schema`; this recognizes a dialect annotation without implementing that dialect generally. Other optional properties may have object schemas and are not sent. Annotations never supply the destination or message.

The `to` property may additionally contain exactly this literal `allOf` pair, in the shown order:

```json
{"allOf": [{"pattern": "^[^\\n\\r]*$"}, {"pattern": "^[\\s\\S]{0,300}$"}]}
```

The sender requires a by-name address to contain no CR or LF and to fit within
300 UTF-16 code units, even in a catalog without `to.allOf`. It applies the limit
to the address checked before listing and to any selection it offers. A supplied
route gets the same check when the catalog includes the recognized `allOf` pair.
Astral characters count as two code units. BMP characters and combining marks
each count as one. Existing request and control-frame bounds also apply.

A name request also requires exactly one `ListAgents` entry whose object schema has a string `cursor` property, no required properties, and `additionalProperties: false`; the sender calls it once with an empty arguments object. Without it the request records `unsupported_listagents` and no call is made.

Unknown dialects, altered or partial pattern pairs, extra constraints on supplied arguments, and unknown root constraints remain unsupported before the call. The sender compares literal constraint forms; it does not evaluate arbitrary patterns, resolve schemas, or validate a general schema. A recognized profile with an unmet destination constraint records `destination_constraint_violation`, a constraint diagnosis, and refusal before `tools/call` or possible submission. An unsupported profile retains `unsupported_sendmessage_schema`. Inspect those outcomes separately from submission.

Replies must be newline-delimited JSON-RPC objects with the expected integer ID.
The ordinary reply has an object `result`. After `SendMessage`, the sender also
retains a reply containing only `jsonrpc`, `id`, and an `error` object with an
integer `code`, a string `message`, and optional `data`. It rejects duplicate
members and non-finite numbers in these error replies. Notification
interleaving and other protocol variants are outside this parser's scope. Tool
results support only text content items with exactly `type` and `text`, an
optional Boolean `isError`, and optional object `_meta`. Other content shapes
are unsupported. The outer `ListAgents` reply rejects duplicate members and
non-finite numbers before any send. Other ordinary results still allow them. Broader support requires a reviewed source change and new
evidence before use.

## Find the named recipient

A name request makes one `ListAgents` call before it can call `SendMessage`.
The result's single text item must be a JSON object carrying at least `listing`,
`sections`, and `notes`, as the sender's own `claude mcp serve` child returns
it. `notes` must be empty. `sections` must hold at most one object, whose
`kind` is `sessions`, whose optional `source` (absent from the listings recorded
through Claude Code 2.1.347, present in those from 2.1.353 on) is `peers` when
present, whose integer `total` equals its row count, and whose `rows` are JSON
objects carrying string `name` and optional string or null `ref`, `type`, and
`status`. The JSON may not repeat a member or carry a non-finite number. The
`listing` text is the peer heading followed by its rows, one per line, with no
caller line, blank line, or footer. Each text row must align in order with its
structured row on name, reference, `interactive` type (for addressable rows),
and status whenever both sides supply a non-empty status string. The names and
references below are synthetic.

```json
{
  "listing": "Peer sessions (2):\n  Fixture Team · Receiver [aa12bc]  ·  interactive  ·  idle  ·  Claude Desktop session  ·  started 8h ago\n  Second Peer [bb34cd]  ·  interactive  ·  waiting  ·  Claude Desktop session  ·  started 3m ago",
  "sections": [{"kind": "sessions", "total": 2, "rows": [
    {"name": "Fixture Team · Receiver", "ref": "aa12bc", "type": "interactive", "status": "idle"},
    {"name": "Second Peer", "ref": "bb34cd", "type": "interactive", "status": "waiting"}
  ]}],
  "notes": []
}
```

The `listing` text reads:

```text
Peer sessions (2):
  Fixture Team · Receiver [aa12bc]  ·  interactive  ·  idle  ·  Claude Desktop session  ·  started 8h ago
  Second Peer [bb34cd]  ·  interactive  ·  waiting  ·  Claude Desktop session  ·  started 3m ago
```

When `ListAgents` reports an empty directory with a truthy `nobodyListed`
marker (`true` or the exact string `No reachable agents.`), `listing` equal to
exact `No reachable agents.`, empty `notes`, no completeness or place refusal
fields, and either empty `sections` or a single empty `sessions` section
(`total: 0`, `rows: []`, optional `source: "peers"`), the sender refuses
directly as `no_matching_local_row` before any `SendMessage` call. Any extra
sentence, control phrase, non-empty `notes`, or non-empty section alongside
`nobodyListed` refuses as `listing_incomplete`.

The first line of a non-empty listing must be the peer heading, and it must
declare the exact positive row count (up to nine digits without zero padding).
Each addressable row uses two leading spaces, a readable name and a required
six-digit lowercase hexadecimal reference, `interactive`, an optional non-empty
status segment, and `Claude Desktop session`, followed by optional trailing
display segments: `started <age> ago`, where the age is one number and any
duration unit, or other text. The sender does not use `status` or trailing text
to choose a peer. On the requested row, trailing text other than
`started <age> ago` changes only the form of the address, as described below.
Known statuses from Claude Code 2.1.330 through 2.1.332 are `idle`, `busy`,
`waiting`, and `shell` (the interactive presence writer reports `shell` for an
idle session with an unfinished background shell task; the SDK writer reports
only `busy`, `waiting`, or `idle`). A row whose structured `status` is absent or
`null` is still accepted when both sides verify `name`, six-hex `ref`,
`interactive`, and `Claude Desktop session`, in either the four-segment layout
(omitting the status segment) or the five-segment layout (printing a non-empty
status token). Both missing-status text layouts are provisional guesses until a
live missing-status text line is observed and recorded. The field separator is a
middle dot with two spaces on each side; a middle dot with single spaces can be
part of a name. Row names must fit the name bounds and contain no field
separators or listing control text, including headings, caller lines, footer
text, and notices about missing, hidden, or unreadable sessions. Control
characters, line separators, and unpaired surrogates anywhere in a row refuse
the whole listing.

Unfamiliar JSON fields—including keys inside nested objects and lists under
those fields—are split into words at capital-letter boundaries, underscores,
hyphens, and non-letter separators and matched by whole word without regard to
case. Values are compared as whole values rather than searched inside free
text. An empty or falsy value (`null`, `false`, `0`, `""`, `[]`, `{}`, or a
nested container whose leaves are all empty/falsy) says nothing and does not
refuse, except in a `source` field, where any value but `peers` refuses:

- **Completeness** (top-level and section -> `listing_incomplete`): words
  `cursor`, `next`, `more`, `truncated`, `truncation`, `incomplete`, `partial`,
  `omitted`, `hidden`, `skipped`, `missing`, `dropped`, `excluded`,
  `unavailable`, `unreadable`, `failed`, `failure`, `failures`, `error`,
  `errors`, `warning`, `warnings`, `notes`, `note`, `paging`, `pagination`,
  `continuation`, `filtered`, `withheld`, `unlisted`, `remaining`, `capped`,
  `clipped`. Unfamiliar string values at top level or in the section also
  refuse as `listing_incomplete` if they match `LISTING_CONTROL_TEXT`.
- **Place** (top-level, section, and target row -> `unrecognized_listing`):
  words `remote`, `cloud`, `machine`, `host`, `hostname`, `device`, `account`,
  and any `source` field whose value is not `peers`. On the target row, a whole
  string value (in an unfamiliar field, an unknown status token, or a trailing
  segment) that equals one place word also refuses as `unrecognized_listing`.
- **Changed name** (target row and non-target checks ->
  `unrecognized_listing`): words `former`, `formerly`, `previous`,
  `previously`, `renamed`, `rename`, `alias`, `aliases`, `prev`, `prior`. On
  the target row, any non-empty changed-name field refuses. On another row, a
  changed-name field refuses only when a whole string value in it, at any
  depth, equals the requested name or is cut short (`…` / `...`) to a beginning
  of the requested name.
- **Unfamiliar JSON values at any depth** (top-level, section, or another row
  -> `unrecognized_listing`): any whole string value that equals the requested
  name or starts with the requested name followed by ` [` refuses.
- **Text fields after the first, on any row** (`unrecognized_listing`): refuse
  only when the field reads `says it was <name>`, with or without the ending
  ` until <age> ago`. On the target row, any such field refuses. On another
  row, it refuses when `<name>`, read with and without that ending, equals the
  requested name, starts with it followed by ` [`, or is cut short (`…` /
  `...`) to a beginning of it. A cut inside the ending, after the whole
  requested name, refuses too. The phrase was recorded from earlier Claude Code
  versions; the program files of 2.1.347, 2.1.353, and 2.1.358 do not contain
  it as row text.

Every other unfamiliar JSON field is ignored. Known limits: a name shortened
in the middle (such as `al…ha`) and a completeness field whose name gives no
sign of it (such as `limitReached`) are not detected, and only the recorded
field list shows that an unfamiliar field appeared. If the listing cuts a
row's own name short (such as `alp…` for `alpha`), the sender treats it as a
different name. These accepted limits also remain:

- Page counts (such as `page` and `totalPages`), `complete: false`,
  `isComplete: false`, `local: false`, and `nonLocal: true` are ignored; no
  Claude Code version is known to send them.
- Another session whose Claude Desktop title equals the requested name does not
  refuse the send, because the name is the address and the title is not.
- A former name used as a JSON key, `Remote Control` as a value, and a note
  inside a row's JSON that the listing is incomplete are not detected.

Once listing begins, the sender records the deduplicated outer names of
ignored unfamiliar JSON fields—never their values—in `ignored_fields` in both
the CLI result and the mailbox's `possible_submission` or `not_delivered`
evidence (capped at 32 field names of at most 64 characters each). When an
unfamiliar field (including a nested key) causes refusal, the `refused`
observation detail names the refusing field or dotted field path without echoing
its value.

An altered, missing, or repeated required part, extra line, blank line, caller
line, footer, other section, note, non-empty field named by a completeness word
above, title block, or unverified empty listing refuses the entire listing
before any `SendMessage` call. A `ListAgents` call that fails, runs out of
time, or returns an outer reply with duplicate members or non-finite numbers
records `listing_failed`. A result outside the supported tool-result shape
above, or with other than exactly one text item, records
`unsupported_listing_result`, and a supported result flagged as an error records
`listing_error`. The sender then checks the result in this order. The first
check that fails records its reason, so each refused listing has exactly one
reason:

1. The text item must decode, with no repeated member or non-finite number,
   to an object with the required members and core member types above: string
   `listing`, `sections` and `notes` lists, optional Boolean, string, or `null`
   `nobodyListed`, each section's string `kind`, non-negative integer `total`,
   optional string `source`, and `rows` list of objects whose optional `ref`,
   `type`, and `status` members are strings or `null`. Anything else records
   `unsupported_listing_result`.
2. Any entry in top-level `notes`, or any non-empty unfamiliar completeness
   field (including nested keys) at top level, records `listing_incomplete`.
   Any non-empty unfamiliar place field or non-`peers` `source` at top level
   records `unrecognized_listing`.
3. A second section, a section whose `kind` is not `sessions`, or a section
   whose `source` is present and not `peers` records `unrecognized_listing`.
   Any non-empty unfamiliar completeness field (including section `notes` and
   nested keys) in the section records `listing_incomplete`; any non-empty
   unfamiliar place field in the section records `unrecognized_listing`.
4. A verified empty `nobodyListed` payload records `no_matching_local_row`; a
   contradictory or embellished `nobodyListed` payload records
   `listing_incomplete`. Otherwise, a missing section or a section `total` that
   differs from its row count records `listing_incomplete`.
5. A first text line that is not a peer heading with a positive count records
   `unrecognized_listing`.
6. Any empty line, including one left by a trailing newline, records
   `listing_incomplete`.
7. Row by row, in order, a line that repeats an earlier row records
   `listing_incomplete`. Bad indentation, unsafe characters, embedded control
   text, or an unsupported label records `unrecognized_listing`. Any mismatch
   between the text row and its paired structured row (on exact name parity
   when a six-hex reference is present, label alignment otherwise, both-present
   reference, normal-row `interactive` type, or both-present non-empty status)
   records `listing_incomplete`. Any row whose text label or structured name
   equals the requested name, or starts with it followed by ` [`, must be an
   exact addressable match for the requested name and pass every check above
   for the target row, or it records `unrecognized_listing` (even if its layout
   otherwise looks normal). Any other row records `unrecognized_listing` only
   when a text field after the first or an unfamiliar JSON field refuses under
   the rules above.
8. A heading total or structured row count that differs from the text row count
   records `listing_incomplete`.

The `claude mcp serve` child has no session of its own, so its layout names
no caller: the sender has no caller name or reference to compare and refuses
nothing from the listing as `self_destination`. The reserved name `main` still
refuses before any claim. If the invoking agent's own session is listed, its
row is an ordinary peer row, and a request for its name addresses it; the
caller must not request its own name. A name or selection that matches no
row, or matches more than one, refuses as described below.

A row that fails the normal addressable local-interactive shape—such as a title
containing a square bracket or starting with `(`, a background row, a row
missing its six-digit reference or `Claude Desktop session`, or an unfamiliar
missing-status text layout—is skipped only when all six conditions hold:

1. Whole-row safety passes (no duplicate line, exact two-space indentation
   followed by a non-space, no control characters or unpaired surrogates, and
   no embedded listing control text).
2. The text row and structured row agree on the label and on any six-digit
   reference present on both sides (any disagreement refuses as
   `listing_incomplete`).
3. Its structured name neither equals the requested name nor starts with the
   requested name followed by a space and `[`.
4. Its text first field and parsed label satisfy the same non-collision check.
5. No identity contradiction appears between text and structured fields.
6. Whole-value checks pass on unfamiliar JSON fields (no whole string equals
   the requested name or starts with `<name> [`, and no changed-name field
   matches or cut-short-prefixes the requested name), and no text field after
   the first refuses under the `says it was <name>` rule above. This sixth
   condition applies to every non-target row, normal rows included.

Otherwise the sender refuses the whole send as `unrecognized_listing`. On the
target row itself, a `says it was ...` field refuses wherever it stands,
including in a trailing segment. Skipped rows count toward the peer total. Once
listing begins, `unreadable_rows` records how many rows were skipped and
`ignored_fields` records which unfamiliar field names were ignored, in both the
sender result and the possible-submission or `not_delivered` record. A refusal
retains only the skips and ignored field names already recorded.

A name that matches no row records `no_matching_local_row`. If exactly one
local row carries the name, the sender uses that row's bare name, and a
selection only checks the reference. If that row carries trailing text other
than `started <age> ago`, the sender uses `name [ref]` instead, whether or not
a selection was given. Claude Code can say there that the name alone is not
enough, and the sender does not depend on its wording. With several rows
carrying the name, the sender requires a selection and builds `name [ref]`
from the selected row. It records `ambiguous_name` when no selection is
given. A selected reference that matches no row for that name records
`selection_not_in_listing`, and one that matches more than one records
`ambiguous_selection`; a reference from an earlier attempt is
never reused, because each attempt starts its own child and lists again. For
`ambiguous_name`, `selection_not_in_listing`, and `ambiguous_selection`, the
result lists the matching rows in `candidates`. Each entry gives the `name`,
`ref`, `kind`, and whether the row is `local`. The result says
`needs: "selection"` when a local row has a reference no other matching row
shares and its qualified address fits the destination and call-frame limits.

Before listing, `prepare` and the sender check the bare frame without a
selection and the qualified frame with a selection. This budgets for a
second row appearing before send. After resolution, the sender checks the
actual address and frame again. If a row's trailing text calls for `name [ref]`
and that longer address does not fit, the sender refuses before `SendMessage`
with `destination_constraint_violation` or `control_frame_limit`. A
300-UTF-16-unit name fits the destination limit bare and fails with a
reference. A 4,096-byte bare frame fits the pipe limit, and the 4,105-byte
qualified frame does not.

On the name path the planned recipient's `thread_id` is the name as the listing
prints it. That name is a label the recipient session chose, not a session
identifier, and nothing authenticates it: the equality binds the mailbox record
to the address, not to a session. The attempt's possible-submission record
keeps the row it addressed, with its name, reference, kind, and `extra_text`,
which says whether the row carried trailing text other than `started <age> ago`.
When the bare name is the address, another session can take the same name
between the listing and the call, and what the tool does then is known only from
its description.

`prepare` and the sender both refuse a name the listing profile cannot read
as `invalid_name` before publication, claim, or listing. Names must fit within
300 UTF-16 code units and exclude unpaired surrogates, control characters,
line separators, surrounding whitespace, brackets, and the field separator.
A name cannot start with `(`, `<`, or `uds:`. The reserved name `main`
returns `self_destination` before publication, claim, or listing. The
recipient-prepared route is available for a session the name path cannot address.

## Capture, submit once, and inspect

Resolve helpers from the reviewed skill resources. Prepare the message and request before invocation. The following invented local placeholders illustrate initial setup, planning, sender invocation, and inspection from a source checkout. They select no operational destination and grant no startup, disclosure, or sending authority. Run the sender line only after those gates are satisfied.

```sh
SKILL_DIR=plugins/surreal-intercom/skills/communicating-with-agents
python "$SKILL_DIR/scripts/native_codex_mailbox.py" --store ./example-private/mailbox.sqlite3 init
python "$SKILL_DIR/scripts/native_codex_mailbox.py" --store ./example-private/mailbox.sqlite3 plan --input ./example-private/message.json
python "$SKILL_DIR/scripts/claude_mcp_sender.py" --store ./example-private/mailbox.sqlite3 --request ./example-private/request.json
python "$SKILL_DIR/scripts/native_codex_mailbox.py" --store ./example-private/mailbox.sqlite3 show message-example
python "$SKILL_DIR/scripts/native_codex_mailbox.py" --store ./example-private/mailbox.sqlite3 pending
```

Use `init` only for authorized initial setup. The request's `message_id` must match the planned record; `message-example` is illustrative.

The sender acquires the claim itself. Do not preclaim through the mailbox CLI: an existing claim prevents the sender from proceeding. Before launching its child, it commits the attempt and an `unknown` observation containing the request. A crash can leave uncertainty before or after any external effect. Repeated invocation of that attempt cannot acquire another claim; a fresh attempt ID alone cannot reopen the message.

After initialization and catalog inspection, the sender makes at most one
`SendMessage` call. A name request lists agents first. A missing tool, an
unsupported schema, a listing reply read failure (`listing_failed`), or a call
frame over the 4,096-byte ceiling (`control_frame_limit`) can cause refusal
before that call. Each recorded pre-call refusal gets a reason and a
`not_delivered` observation based on the sender's phase record.

Before writing a supported call, the sender records possible submission on both
paths with `phase`, `path`, and `to`. The name path also records the bound
listing `row`. Once writing may begin, the CLI reports `possible_submission`
and the mailbox remains `unknown`. The sender retains any tool result as an
`unknown` observation. An error flag or a text block beginning with `Not sent`
reports `tool_error`. An empty result content list or an unsupported result shape
reports `unsupported_tool_result` unless a supported result reports an error.
Other supported replies report `unverified_tool_result`. A reply read failure
after the send write also leaves the attempt `unknown`. A matching JSON-RPC
error within the read limits reports `jsonrpc_error` and is retained as
`rpc_error` in an `unknown` observation. A malformed or wrong-ID error adds no
reply observation. Read `owned_child.exit_code` for the child's exit status and
`peer_input` and `reason` for the send outcome. The sender CLI returns zero when
it prints its result, including on refusal or uncertainty.

Until a verified success form exists, confirm delivery through an authorized
read of the intended receiver's transcript. Match the original message and
attempt using native identifiers or the retained payload. State what a
correlated ACK establishes. Report handling or completion only when the
receiver evidence establishes it. The child ends
after the call, so a later cross-session delivery notice has no process to reach.
The [skill entry](../SKILL.md) states the operator's 2026-11-19 decision that
Claude's requested reply starts a turn in a Codex sender's chat while its app
is running, with the mechanism still to be chosen. Preserve uncertainty if the
read is unavailable or does not establish delivery.

The sender counts stderr but discards its bytes. It buffers stdout for protocol parsing and stores selected request/result details, not a complete transcript. Retain the returned result and actual evidence behind `evidence_ref`; a pointer alone proves nothing. Bound and protect any separately authorized capture. Even a complete capture within its limits cannot prove absence outside those limits, on other channels, or in the receiver.

## Closure and reconciliation

The sender follows the MCP 2024-11-05 stdio shutdown sequence. It closes the
child's input and drains for up to three seconds within the remaining deadline.
If the child stays alive, the sender requests `SIGTERM` and drains for up to
two more seconds before requesting `SIGKILL` if needed. The signal waits and
reaping can pass the operation deadline. The sender waits for its own child's
exit, so a descendant holding a pipe does not extend the close.

When a pipe exceeds its read quota, the sender records the error, unregisters
the pipe, and closes its read end. The other pipe can still drain during the
grace period. A writer to the closed pipe, including a descendant sharing it,
can receive `EPIPE` or `SIGPIPE`. In `owned_child`, `closed_by` records the last
escalation the sender requested (`terminate` or `kill`). Read `exit_code` for
how the child exited and `closure_error` for the first pipe or closure failure.
These fields describe the owned child and its pipes. Receiver delivery requires
separate evidence. Closure against the installed app remains unverified.

After uncertainty or interruption, inspect the same mailbox and reconcile through separately authorized receiver observations. A bounded history with no match is not conclusive nondelivery. Preserve claims, evidence, original sender, actual actor, owner, and holds across replacement intake. Do not automatically resend, start a fallback, change settings, or release a hold.

Mailbox bookkeeping permits a later claim only when it names the latest attempt, every earlier attempt ended `not_delivered`, and none shows receipt, handling, or completion. A later attempt is a new attempt ID under the same message identity, made only when the caller asks for it: the request then carries both `after_attempt` (the latest attempt) and `decision_ref` (the owning task's decision for this attempt), and the sender passes them to the claim unchanged. One without the other returns `invalid_reconciliation` before any claim. After a refused name send, for example, the caller supplies the missing `selection` from the refusal's `candidates` with both fields; the new attempt lists again and checks the selection against its own listing. The sender never starts a later attempt itself. An attempt that recorded possible submission stays `unknown` in the sender's record. A later claim requires receiver-side evidence of nondelivery, as [mailbox bookkeeping](native-codex-mailbox.md) describes. Preclaiming does not bridge the gap, and a new message identity for the same obligation is not a later attempt.

## Consumer completion and compatibility

Keep compatibility claims graduated: reviewed source and parser checks; synthetic consumers at the real sender CLI with replaced external effects; separately authorized exact-surface negotiation; correlated receiver receipt; handling and fulfillment; installation and operational adoption. Passing one stage does not establish the next. Claude product surfaces require separate qualification.

Before completing source delivery, obtain current owning validation, independent review, and consumer evidence on the final revision and relevant dependencies. Exercise discovery separately from procedure application. Consumer cases should distinguish legacy and explicit correlation, original sender and forwarding actor, retained authority and holds, claimed-attempt refusal, unverified tool replies, relevant protocol failures, limits, and owned-child closure. Synthetic evidence must identify the actual module exercised, replacements, source revision, commands, results, and assurance limits; it cannot qualify a live receiver.

A dependent consumer loads this procedure before execution and returns the reviewed revision, permitted route-binding evidence, mailbox/message/attempt bindings, actual actor, retained holds, bounded acquisition and observation limits, submission outcome, child closure, separately observed receiver stages, and unresolved gaps. Keep private evidence in its owning protected records. Changed source or evidence dependencies invalidate affected passes. Installation, adoption, and live acceptance remain with their existing owners.
