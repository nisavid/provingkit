# Develop Surreal Intercom

Surreal Intercom owns communication mechanics and their maintained procedure.
Rolecasting owns delegation selection, authority interpretation, and supervision.

The extraction input is communication revision
`699365c7245edd249e3c6fd36c9479d9e5843351`. Runtime modules remain together under
`skills/communicating-with-agents/scripts/`; imports and installed links resolve
inside this plugin. Runtime stores and captures stay outside installed resources.

The owning source validator is `scripts/validate_surreal_intercom.py`. Its
documented `--write-content-lock` route writes
`release/plugin-content-locks/surreal-intercom.json`; run the ordinary validator
after regeneration. Run the command suites under
`tests/plugins/surreal_intercom/`, package validator tests, affected Rolecasting
checks, source-disposition checks, and the artifact projector's standalone
Agent Plugins and Claude cases. Evaluations belong under `evals/surreal-intercom/`.
Use the repository's maintained source-test schedule for final Kit checks.

The content lock binds plugin-relative source files and the external evaluation
files in a separate repository-relative `evaluations` section. The writer freezes
source and destination identities before validation and refuses observed drift
through the existing replacement transaction. It preserves the previous lock
on a failed source check and preserves a concurrent destination edit.

The [coordination register](https://github.com/nisavid/provingkit/tree/main/docs/coordination)
retains source and operating evidence. Catalog revision
`85f22c6d7fc93e52189219144f8245b70fe97750` and
[Daybreak research](https://github.com/nisavid/provingkit/blob/d94a859056129fa895685d9b0cd2c767e534d94d/docs/superpowers/research/2026-11-05-daybreak-invocation-surfaces.md)
are separate integration inputs. Keep historical claims and private records in
place; a path move supplies no new live qualification.

The [Codex Daybreak recipient procedure](skills/communicating-with-agents/references/codex-daybreak-recipient.md)
owns invocation of `codex_daybreak_sender.py`: caller-owned native creation and
reads, retained bootstrap evidence, claimed owner submission, task observation,
and explicit continuation on the same child. Keep its caller-control shapes and
retained input/status contracts aligned with the script. The helper is not a
native creation/read actuator or a general reply observer.

The [Antigravity Gemini worker procedure](skills/communicating-with-agents/references/antigravity-gemini-worker.md)
owns invocation of `antigravity_gemini_worker.py`. Its consumer examples run the
actual command against a scripted `agy` stand-in placed first on `PATH`, which
follows the adapter facts that the reference lists, and they read the request
example and the outcome table from the reference itself. Cover a completed
task, a failure that the harness reports, a wait that ran out, an unsupported
model or effort and a missing sign-in refused before any turn, a sign-in lost
during the run and the continuation that follows it, a continuation, and a
later attempt after conclusive nondelivery. Controls must show that success
without a worker turn, a continuation without a new turn, an unreadable result,
an exit by signal, an answer in another conversation, and a finished turn whose
message the helper did not write whole are not completion, and that a message
lacking only its closing line break counts as possibly delivered;
that a log naming another model is reported; that a repeated or conflicting
operation and an already claimed attempt start no second worker; that an
interruption just before the worker starts sends nothing; that the CLI keeps
the caller's file-creation mask while the records stay private; and that an
interrupted helper and a worker that outlives the wait end as `lost` or
`wait_expired` with no worker left running. Reading an operation must report a
run still in progress as `in_progress`, a helper killed before the worker
started as having sent nothing, and a killed helper or a missing or unreadable
final result after the claim as `lost`, with whether the worker still runs. A
refusal that no retained record settles, such as a conflicting request or an
operation folder that cannot be read, must report `task_sent` as `null`. No
outcome that possibly sent the task may direct a resend in the outcome table.
Added folders
must reach the worker as `--add-dir` arguments and appear in the result; the
worker must inherit the caller's environment and receive no flag beyond the
run's own. Every task that the helper accepts, up to the longest, must reach the
worker unchanged, in one message on the worker's standard input. For a new turn
and for a continued one, no argument of the helper or of an `agy` that it starts
may hold the task, and no file that another user can read may. A CLI whose help
shows that `--input-format` is missing must be sent nothing, and one that
refuses that option must not be sent the task another way. A worker that never
reads its input must still end at the wait. Of the worker's standard output, the
helper must keep no progress event, however long the turn, and must still read
the result that follows; a result that is too long or cut off is not read.
Every `agy` start that the helper makes must run in the caller's environment
with `AGY_CLI_DISABLE_AUTO_UPDATE` set to `1` and nothing else changed, so that
no start of the helper's own begins an update that clearing its process group
could cut off; the helper writes no setting of the CLI. It must look `agy` up
once, from the folder it was run in, and make that path absolute before any
start: each start runs in the workspace, where a relative `PATH` entry can lead
to another program. The tests must put such a program there and show that it
never runs. No version, whether
never named, older, or unreadable, may stop a send, and no test or check may
require a particular version; the helper's code names no version. Each result
must record the version that ran: the one the checks read when the worker
started from that program; otherwise that program's own, read after the run
once the helper has confirmed that it is still the file the worker started
from, as when an update replaced the program between the checks and the start
or its version could not be read then; and none when neither can be tied to
it. One function, `settle_version`, must decide `agy.version` and
`agy.version_read` for every result from observations alone, and no other code
may write them: what the checks read and from which program file, whether a
worker started and from which program file, and any reading after the run
while that program was still the file the worker started from. The run, the
exit after a helper failure, a refusal before the start, and every result that
`show` or a repeated `run` rebuilds, the shorter one included, must each take
their version from it. A helper failure after the worker's start must keep the
observations that the helper made as it ran, so a tie that it made at the start
holds even when no record of it was retained. A rebuilt result must carry the
version the checks read only when the claim and worker records tie it to the
program the worker started from, and none otherwise. Help that lists options
in the form the helper reads but lacks one that the turn needs must end in
`cli_incompatible` before any plan, claim, or send,
and help that the helper cannot read must stop nothing. The turn needs
every option it passes except `--log-file`, whose log serves only extras: help
in that form without it must leave it out of the turn, and the run must return
its core result. An option the CLI refuses at the start must end in
`cli_incompatible`, naming it. The needed result fields are the core result's,
and `num_turns` is not one: a turn that the CLI reports as failed or cut short
must keep its outcome whichever of them its result lacks, a turn that otherwise
finished without one must end in `cli_incompatible`, naming what is missing,
with the rest of its result kept, and every result read from the CLI must name
the needed fields it lacked as not observed. Result fields the helper does not
know are ignored. A run whose log and transcript cannot be read, or that
requested no log, must still return its core result and list each extra not
observed, with a reason that is true for that result.
`worker_activity` must report, only for the transcript's last turn and only
when that turn's opening step's time is at or after this run's worker start,
to the second, each skill read in a documented skill folder as an entry of its
own, placed by its folder's role and a path relative to that folder, with no
absolute path kept, each other `SKILL.md` read as a file read, never a read of
the worker's own saved tool output, and each connector tool call as its own
entry, with one that ended in an error as refused or failed, never as not made,
and one marked done as a call that ran was observed to end. Calls made in one
step take the result steps after it:
the examples must show three reads in one step reported, connector calls whose
results differ reported with `ended` as `unknown`, and a `SKILL.md` read among
results that differ, or fewer result steps than calls, reported as unknown. The
path must be `withheld` when the folder is `/` or
holds a home folder, the run's own included, or when the file lies in another
account's home folder or can no longer be found after the run, with one example
for each case; a home folder is the run's `HOME` or one that the system's user
database lists, a listed `/` aside.
The helper must follow the rules of the reference's
[Read The Outcome](skills/communicating-with-agents/references/antigravity-gemini-worker.md#read-the-outcome)
and
[Continue A Conversation](skills/communicating-with-agents/references/antigravity-gemini-worker.md#continue-a-conversation)
sections for which turn is this run's, when a run without one is `lost` with
`no_worker_turn`, when the report says that another run made turns since the
earlier result, and when the report is unknown, never none. The report must say
only what it looked for and what it does not cover, and must also be unknown
when a step of this run's turn, or an argument that the report needs, is nested
too deeply to parse. The stand-in stamps each turn's opening relative to the
run start it reads from the helper's worker record. The tests must show both a
damaged step in an earlier turn that leaves this turn's report and one that
leaves it unknown, under the rules that the reference states. `worker_activity`
must number each withheld value within the result so that two different names
stay different, and keep no step content and no value that holds the signed-in
account. A log longer than
the helper reads must leave `model_observed.matches_selection` unsettled. What
the helper keeps of the worker's output, and the CLI's error text, are as the
CLI wrote them.

Keep the helper's adapter block and the reference's adapter facts in step,
including every CLI command, flag, and result field that the helper uses. The
stand-in establishes the helper's behavior, not the installed CLI's. A live run
qualifies only the caller, CLI version, and selection it exercised; a Codex
caller's part awaits ChatGPT access and has no coverage. The adapter block
reads the transcript in the step shapes observed with agy 1.5.28, and the
consumer examples' transcripts copy those shapes with synthetic text, including
three reads made in one step, and a connector call that ran and ended `DONE`,
followed by the worker's read of its saved output. agy 1.5.29 and 1.5.32 wrote
the steps observed with them in the same shapes. A transcript of another form
leaves `worker_activity` unknown without changing the outcome, so a new CLI
version needs no revision unless what the helper needs is gone. The fixtures
under `tests/plugins/surreal_intercom/fixtures/antigravity/` hold CLI outputs
captured from more than one version, outputs derived from captures, and
synthesized ones standing for a later CLI; `provenance.json` says which each
is, and a new fixture needs an entry there. A turn's
`created_at` was observed as UTC at whole seconds with a `Z` suffix, the form
the examples use, and with 1.5.29 it matched the second when the conversation's
folder was made.

Synthetic coverage for this procedure must distinguish preparation, direct and
pending creation binding, completed/pending/unknown bootstrap, setup receipt and
saved-selection readback before task submission, accepted versus uncertain
submission, bounded caller-owned task observations, and fresh continuations.
Check conflicting and repeated intake, interruption barriers, missing or stale
references, remote-child refusal before an observation call, and unchanged
original attempts after uncertainty. Keep the Daybreak outgoing-frame limit at the shared framing
write checks, including protocol-generated responses, and require refusal before
the oversized frame reaches the peer. Ordinary existing transport profiles retain
their current limits.

The [Codex Worker observation diagnostic](skills/communicating-with-agents/references/codex-worker-observation-diagnostic.md)
owns the source-only, one-shot `codex_worker_observer.py` contract. Its CLI tests
must use test-owned Unix peers and files, exercise the actual command, prove the
read-only traffic allowlist and finite aggregate limits, and distinguish useful
selected views from binding, freshness, history, finalization, and closure
unknowns. Shared transport and snapshot changes retain the busy sender,
reconciler, and idle sender suites as regression gates. Native acquisition,
installation, recurring supervision, and recovery activation remain separate.

Run source checks and synthetic cases through the maintained test schedule;
retain the candidate revision and actual results. Procedure discovery and
caller application need their own consumer checks. None of these checks proves
effective Daybreak execution, current app behavior, installation, signal-safe
shutdown, or live recovery. The general matching-reply observer and finite Claude consuming-control lookup
remain separate source work. Advertise it only after implementation and checks at its
actual boundary.

When preparing the [technical readiness handoff](https://github.com/nisavid/provingkit/issues/854),
follow the [ordinary-use review procedure](../../docs/agents/consumer-specifications.md#complete-the-delivery).
Get the existing private #997 qualification handoff and its retained return
instructions from Provingkit Dispatch. Use those instructions for the expected
handoff digest and approved private destination and Proto-Factory recipient.
Verify the handoff and return details against that record. If any required
evidence is missing or a check fails, hold the successor and report the gap to
Dispatch through the existing route. Preserve the original handoff. On the
verified private surface, add the complete first-look record as a successor for
Proto-Factory's independent adoption decision. Link to the record only if
the approved recipient's access and the handoff's privacy boundary are
established. Otherwise include the record directly if permitted. If neither
form is available, hold the successor and report the gap to Dispatch.

Keep the procedure revision the reviewer loaded and record what was disclosed
after the first-look record was captured. Apply the qualification handoff's
return requirements to the actual observation. State which relevant active
behavior was left unobserved and why. Record the exercised resource digest and
actual native caller. Match the exercised bytes to the observed candidate
revision using the frozen source or its retained release or installation
evidence. For an installed resource, use the supported load readback to match
the loaded bytes to that evidence. If the match is missing or fails, record
the limit and attribute the active result only to the resource and caller
actually exercised.

The [Codex route nomination procedure](skills/communicating-with-agents/references/codex-route-nomination.md)
owns bounded direct-primary listener classification and private nomination
publication. Its public CLI fixture must keep unrelated held listeners in the
sample while distinguishing a single canonical primary pathname from zero or
several. Multiple rows with one name require one stable backing socket on a
supported filesystem. Cover missing or multiple matches and a changed socket
cookie or mount namespace through the public producer fixture. Shortened and
legacy routes remain unsupported. These
synthetic checks establish no installed route or live peer qualification.
Run exactly two complete classifications, each within the original descriptor,
link-byte, Unix-row, and Unix-byte limits, under one shared watchdog. Their
aggregate work is capped at twice the per-classification limits; the closed
record reports per-classification high-water counts. Require the same selected
listener and descriptor/socket identity. For rows that share one pathname,
require the same complete candidate set and backing evidence in both
classifications. Cover original maximum-range
success on both passes, the retained 694-descriptor/2,401-row sample, a final-only
second canonical listener, lost listening eligibility, an unrelated native-pipe
change, and every final-pass bound. This is not an atomic or perpetual-stability
claim.
Exercise list, `null`, string, and number request roots through the real public
CLI and require the stable no-publication/no-connection refusal before any
production observation.

Requested-reply coverage uses source-owned procedure examples, the ordinary
mailbox and peer serializer, and both detached projections. Exercise native and
nomination-backed readiness across all three reply/wait cases. Verified bound
native reach uses no nomination and no `reply_route`. For nomination-backed
readiness, a Claude origin constructs `claude-mcp` from its safe Claude result,
and a Codex origin constructs `codex-owner-admission` from its safe Codex result
and corroborated invocation. Pass both through actual planning and serialization;
keep no-reply messages byte-identical without `reply_route`. Reject identity or
correlation mismatch, malformed nomination specifications, unknown route kinds,
and raw endpoint fields before planning. Send a reply back through each route
kind with the route taken unchanged from the received envelope, and require the
original sender as destination and the original exchange correlation. These
cases establish source addressability, not current installation, permission,
delivery, or reply handling.

By-name Claude sends use a disposable stdio child that serves a catalog with
`SendMessage` and `ListAgents` and a synthetic listing object in the observed
`claude mcp serve` layout the
[Claude MCP sender](skills/communicating-with-agents/references/claude-mcp-sender.md)
documents. Build fixtures from that structure with invented names and
references only. Cover exactly one `ListAgents` call and one `SendMessage`
call, with the send reply retained as `unknown`. Cover both legacy listings
without section `source` (recorded through Claude Code 2.1.347) and listings
carrying `source: "peers"` (recorded from 2.1.353 on), optional or new status
tokens, optional or extended trailing display metadata, verified
`nobodyListed` empty listings, and benign unfamiliar JSON fields whose
names—never values—are recorded in `ignored_fields` in both CLI output and
durable records. Check that every listing hazard still refuses before
`SendMessage`, including unfamiliar completeness fields at top level and in the
section, and unfamiliar place fields and a non-`peers` `source` there and on the
target row (including nested objects and lists, while empty or effectively empty
values for the completeness and place keys pass, except an empty `source`); a
changed-name field or a whole-value place word on the target row; an unfamiliar
JSON value at top level, in the section, or on another row that equals the
requested name or starts with it followed by ` [`; a changed-name field on
another row whose value, nested or not, is a cut-short beginning of the
requested name; a `says it was <name>` phrase, with and without its
` until <age> ago` ending, in any position on the target row (trailing
included), or on another row when `<name>` is the requested name or a cut-short
beginning of it; contradictory or multi-sentence `nobodyListed`; and embedded
control text, a caller line or footer, blank or extra lines, a peer total that
differs from its row count, text rows that contradict the structured rows
(including exact `name` parity when a six-hex reference is present), notes,
other sections, and text outside the JSON listing object. Show that the
`claude mcp serve` layout names no caller to refuse as `self_destination` and
that a `waiting` or `shell` row is an ordinary peer. Exercise no matching row,
ambiguous name, ambiguous selection, and a selected reference absent from the
listing. Check that a singleton row with no trailing text but
`started <age> ago` sends the bare name, with and without a selection; that any
other trailing text on it sends `name [ref]`; that the same text on another row
changes nothing; and that selection qualifies an address when several rows carry
the name. Cover the 300-UTF-16-unit name and the 4,096-byte bare frame that
grows to 4,105 bytes with a reference, and refusal before `SendMessage` when
trailing text calls for a reference that does not fit. Check unrelated
unreadable titles and unrelated odd rows, the exact skipped-row counts and
ignored field names in results and durable records, and refusal when an odd or
unreadable row's name equals the requested name or starts with it followed by
` [`. Check that ordinary titles, folders, previews, and summaries that only
mention the requested name, a place, or a former name still send. Check every
parsed field of the example rows and restore the initialized mailbox before each
listing mutation. Show that the sender and `prepare` refuse a name the profile
cannot address before any claim. Show that a planned recipient whose `thread_id`
is not the requested name is refused by the sender and by `prepare` before any
listing, and that a reply through an unchanged route of either kind still
reaches the original sender when the outbound message went by name. Show that a
refusal before possible submission records `not_delivered` on both paths,
including the frame-size refusal, that an ambiguous name's refusal lists only
the rows that carry the name, and that a later attempt with the selection and
both `after_attempt` and `decision_ref` writes one send call and the mailbox
keeps its reconciliation. Show that one of those fields without the other is
refused before any claim, in the sender and in `prepare`, and that an attempt
that recorded possible submission is not followed by another. Show that a
supplied route is sent by that route with no listing, and that a refused name
request tries no second path. Cover the close: a child that exits on closed
input takes no signal, one that outlives it is terminated rather than killed,
one that writes while it stops is drained within the quotas, and a descendant
that holds the pipes does not extend the close. On overflow, confirm the first
error is retained and the other pipe keeps draining. Keep the listing profile and
its synthetic fixtures tied to the observed layout, and update the provisional
missing-status text note once a live missing-status text line is observed.
