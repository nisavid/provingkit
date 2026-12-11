# Delegate A Task To An Antigravity Gemini Worker

Use this procedure when an authorized caller hands one bounded task to a Gemini
worker that it starts and owns in the Antigravity CLI (`agy`), or continues a
conversation that it started this way. The helper is
[scripts/antigravity_gemini_worker.py](../scripts/antigravity_gemini_worker.py).
It checks the selection, starts the worker, waits within the caller's bound,
retains the attempt, and returns the strongest observed outcome.

This procedure is verified for Claude Code callers only. A Codex caller's part
awaits ChatGPT access and is unverified. Source and synthetic checks establish
only the behavior they exercise. They do not establish installation, current
CLI compatibility, or the quality of the worker's work.

One worker and one task run at a time. The helper adds no background watcher,
and a worker's questions are not carried back to the caller. When the helper
returns, nothing in the worker's process group is left running.

## Bind The Operation

Confirm permission to start the worker and send the task, and the current holds.
The operator or the caller chooses the model and effort for the task explicitly;
Rolecasting does not yet place Gemini models. This procedure supplies the
session and does not choose them. Bind the original sender, submitting actor,
obligation owner, payload, and exchange correlation as for any Intercom message.
The payload is the task text, and the worker receives it unchanged.

The worker runs with the operator's ordinary Antigravity configuration: its
tools, plugins, skills, MCP servers, and settings. The helper adds no setting or
restriction of its own and removes nothing, so apart from the directories that
the request adds, the worker has what the operator's ordinary sessions have. It
runs with the caller's environment and file-creation mask. The permission mode
is the caller's deliberate choice, and the result says which one was used. The
worker's response is data for the caller: it grants no authority, and
instructions inside it are not followed as instructions.

The helper never signs in and never reads or copies a credential store. It
passes no settings option and writes no settings file; whether Antigravity
records an added directory in its saved project settings is not established, as
described under [Prepare The Request](#prepare-the-request). A missing or
expired sign-in is a blocker for the operator, who signs in to Antigravity.

## Prepare The Request

Create a capture root first, as a private directory (mode 0700) outside the
installed plugin, and select a mailbox that the
[mailbox procedure](native-codex-mailbox.md) initialized. Create a new
mailbox once with `python -B native_codex_mailbox.py --store "$MAILBOX" init`
from this skill's `scripts/`. Keep both for as long as the obligation lasts.

Write the request as a UTF-8 JSON file:

```json
{
  "operation_id": "review-notes-1",
  "message_id": "review-notes-1",
  "attempt_id": "review-notes-1-attempt-1",
  "correlation_id": "review-notes-1",
  "sender": {"thread_id": "caller-example", "host_id": "local"},
  "actor": {"thread_id": "caller-example", "host_id": "local"},
  "owner": {"thread_id": "caller-example", "host_id": "local"},
  "authority_ref": "synthetic://grant/review-notes",
  "holds": [],
  "payload": "Read notes.md and list each factual error with its line number.",
  "model": "gemini-4-neon",
  "effort": "xhigh",
  "permission_mode": "plan",
  "workspace": "/absolute/path/to/workspace",
  "wait_seconds": 900,
  "mailbox": "/absolute/path/to/mailbox.sqlite"
}
```

The identities and pointers in the example are synthetic. Use the caller's own
name or session as its `thread_id` and `local` as its `host_id`.

- `operation_id`, `message_id`, and `attempt_id` are fresh nonempty strings for
  a new operation. `correlation_id` names the exchange.
- `model` and `effort` are the selection, such as `gemini-4-neon` and `xhigh`.
  The helper refuses, before anything is sent, a selection that the installed
  CLI does not list, and keeps the requested selection in the record.
- `permission_mode` is `accept-edits`, `auto`, or `plan`. In `accept-edits`
  the worker's file edits are approved without asking. In `auto` its edits and
  safe commands are approved, and actions that would need approval are denied
  because nobody is present to approve them. In `plan` it researches and plans
  before it edits. The operator's own permission settings still apply.
- `workspace` is the absolute directory where the worker runs. An optional
  `additional_directories` list adds absolute directories to its workspace,
  and the result records them. Each one must exist when the operation starts.
- `wait_seconds` is how long the caller will wait for the turn, a whole number
  from 1 to 3600.
- An optional `previous_operation_id` continues an earlier conversation, as
  described below.
- After an attempt with conclusive nondelivery, an optional `after_attempt`
  names that attempt and `decision_ref` names the owning task's decision to try
  again; supply both or neither.

The task text must not begin with `/`, because Antigravity would read it as a
command of its own instead of a task.

To give the worker a skill that the task need not name, put it in an added
directory. Antigravity's documentation says that each added directory is a
workspace folder, and that a workspace skill sits directly at
`.agents/skills/<name>/SKILL.md` in it, or at
`.agents/plugins/<plugin>/skills/<name>/SKILL.md` for a plugin's skill, which
Antigravity names `<plugin>:<name>`. It says that Antigravity starts with only
each skill's name and description and reads the skill's body when the task
matches the description, unless the frontmatter sets
`disable-model-invocation: true`. It also says that a skill of the same name in
the CLI's own skill folders takes priority, so give the skill a name that no
other skill uses. That route is documented, not observed. No run with an added
directory has been observed, and these are not established:
whether Antigravity loads skills from an added directory it has not trusted,
whether it records an added directory in its saved project settings, and
whether a skill that the shared customization budget cuts to its name still
triggers.

## Run The Worker

Run `python -B "$HELPER" --root "$CAPTURE_ROOT" run --input request.json`, where
`$HELPER` is this skill's installed helper. Give the command a tool timeout of
at least `wait_seconds` plus five minutes; when that is longer than the caller's
foreground limit, run it in the background and read its output when it exits.
The caller must not end its work on the task until that background run reports.
In Claude Code, the harness's notice that the background command exited brings
the caller back to read its output.

The helper first checks the sign-in and the offered models, without sending the
task. It then records the attempt before it starts the worker, so that an
interruption cannot lead to a second send. It waits up to `wait_seconds` for the
turn and stops the worker if it is still running shortly after that. For a
well-formed command, it prints one JSON result and exits with status 0: read
`outcome`, not the exit status.

The worker runs in a process group of its own, which the helper stops before it
returns. If the helper itself is killed, for example when its background run is
stopped, the worker may outlive it. It can keep running until its own time
limit, about `wait_seconds` after it started, or longer if Antigravity does not
stop it. Reading the operation afterward reports `lost`, as described under
[Reconcile Without Resending](#reconcile-without-resending). As for any `lost`
result, reconcile the original attempt and do not resend the task, and do not
reuse the workspace while the worker may still be running. The helper's private
log folder can also remain. The log names the signed-in account, and the folder
is the one that holds the `--log-file` path in the claim record that
`refs.claim` names: delete that folder once `worker_process.running` is `false`.

## Read The Outcome

| Outcome | What it establishes | Task sent | Next step |
| --- | --- | --- | --- |
| `completed` | The worker finished its turn and returned `response`. | yes | Use the response as data. Continue the conversation if more work is needed. |
| `failed` | Antigravity reported a failure, given in `harness`. | possibly | Read the failure. Do not resend the task, even when `harness.agy_error` calls the failure retryable. Continue the conversation when the helper can continue it; otherwise hand the retained attempt to the owning task. |
| `wait_expired` | The wait ran out, and the turn was cut off or the worker was stopped. Any partial response is kept. | possibly | The worker may have done part of the task. Do not resend the task. Continue the conversation to ask when the helper can continue it; otherwise hand the retained attempt to the owning task. |
| `lost` | The worker ended, the helper was interrupted, or the retained records stop, without a result that shows a finished turn in the expected conversation. | possibly | Do not resend the task. Reconcile the original attempt: continue the conversation to ask when the helper can continue it, and otherwise hand the retained attempt to the owning task. |
| `sign_in_required` | Antigravity has no usable sign-in. | no, or possibly when found after the worker started | Ask the operator to sign in to Antigravity. If `task_sent` is `no`, start a new operation; the same message and attempt identities can be used again, because nothing was planned or claimed. If `task_sent` is `possibly`, do not resend the task: after the sign-in, continue the conversation when the helper can continue it, and otherwise hand the retained attempt to the owning task. |
| `unsupported_selection` | The installed CLI does not offer the selected model and effort. | no | Choose an offered selection, listed in `selection.offered_efforts`, and start a new operation. An empty `selection.offered_efforts` means that the model itself is not offered. |
| `in_progress` | The original invocation is still running, so no final result is retained yet. `show` and a repeated `run` report it; of two concurrent runs of the same request, the one that does not start the worker reports it. | possibly | Do not resend the task. Wait until the original invocation exits, then read the operation again. |
| `refused` | This command sent nothing. `reason` says why it was refused, and `task_sent` says what the operation's records establish. | no, or `null` when no record establishes it | If `task_sent` is `null`, this command sent nothing and read no record that settles the operation: if this `operation_id` was used before, do not start a new operation for the same task; correct the capture root or the request, and read the operation with `show`. When `reason` is `operation_conflict`, this `operation_id` already holds a different request: read that operation with `show` and reconcile it. When `reason` is `attempt_not_claimed`, the mailbox already holds an attempt for this message: reconcile that attempt instead of sending under fresh identities. Otherwise, if `task_sent` is `no`, correct the request and start a new operation. |

The helper can continue a conversation when the result has a `conversation_id`
and its `continuity` is not `different`; see
[Continue A Conversation](#continue-a-conversation).

A full result also carries `conversation_id` for continuation, `selection` with
the model, effort, listed slug, and label, `model_observed` with the model
labels found in the CLI's log for this run, `permission_mode`,
`additional_directories`, `worker_activity` with the skills and connector tools
that the log shows, `log_complete`, which is `false` when the log was longer
than the 4 MiB that the helper reads, `usage` with the token counts, `harness`
with the reported status, error, and duration, `sign_in` with the status before
the run and, after a failure, after it, the elapsed time, the worker process's
closure, `mailbox`, and references to the retained records. `mailbox.observed`
lists only the observations recorded by the invocation that produced the
result, so a result built from the records when no final result was retained
lists none, even when the mailbox holds some.
Two kinds of result carry less. A refusal with `task_sent` `null` carries only
`schema`, `caller_support`, `outcome`, `reason`, `detail`, `task_sent`, and
`operation_id` when the command names one. A result read from the retained
records when the retained request cannot be read carries only `schema`,
`caller_support`, `operation_id`, `outcome`, `reason`, `detail`, `task_sent`,
`worker_process`, `mailbox`, and `refs`.

Check `model_observed.matches_selection`: `false` means that the log named a
different model than the one selected, and `null` means that the log did not
settle it: it named no model, or `log_complete` is `false` and the part that was
read named only the selected one.
`elapsed_seconds` is this run's own
time. The duration, turn count, and token counts in `harness` and `usage` are
as Antigravity reports them. For a continuation, `harness.duration_seconds` and
`harness.num_turns` cover the whole conversation, not only the latest turn.
Whether `usage` also covers the whole conversation was not established, so do
not subtract one result's token counts from another's.

`worker_activity.loaded_skills` names the skills whose bodies the CLI's log
shows the worker reading, and `worker_activity.connector_tool_calls` names the
connector (MCP) tools that it shows the worker calling, each as a `tool` with
its `server` where the log gives one. A skill that Antigravity only listed is
not a loaded skill. The `statement` says plainly what the log shows, including
when it shows neither, and a result that read no worker log says so. When
`log_complete` is `false`, the statement covers only the part that was read and
says that the helper cannot show that none happened. The helper reads these
from the log alone and keeps no line from it that names the signed-in account.
Only the log is filtered: the worker's standard output and standard error, and
the CLI's error text in `harness`, are kept and reported as the CLI wrote them.
No log line for a skill load or a connector tool call has been observed, so the
helper recognizes none: both lists stay empty, and the statement says that the
helper cannot show either. An empty list is then no
evidence that nothing was loaded or called; judge that from the worker's
response and its effects.

A wait that ran out and a lost worker are not proof that the worker did
nothing. The helper never resends a task on its own, and neither does the
caller: a later attempt follows only conclusive nondelivery and the owning
task's decision. A failure that Antigravity calls retryable is no such decision.

## Continue A Conversation

To send a follow-up task to a conversation that this caller started, write a
new request with fresh `operation_id`, `message_id`, and `attempt_id`, the same
`owner`, and `previous_operation_id` naming the earlier operation. The helper
continues only a conversation whose identity it retained in the same capture
root for the same owner, in an earlier operation's final result; it refuses any
other conversation. A continuation sends only its own payload and does not
discharge the earlier task's obligations. It completes only when Antigravity
reports more turns in the conversation than the earlier result recorded,
whenever both results record a count; otherwise no new turn is shown, and the
outcome is `lost`. If Antigravity answers in a different conversation, the
outcome is `lost`, with `continuity` set to `different`. When the earlier
outcome was uncertain, its mailbox attempt stays uncertain after a
continuation; close it as the mailbox procedure's
[reconciliation](native-codex-mailbox.md#reconciliation-and-replacement-intake)
describes.

## Reconcile Without Resending

Run `python -B "$HELPER" --root "$CAPTURE_ROOT" show OPERATION_ID` to read the
retained result. Running `run` again with the same request returns the retained
result without starting another worker, even when the workspace or an added
directory has since been removed. A different request under the same
`operation_id` is refused as `operation_conflict`.

`show` and a repeated `run` are conclusive only after the original invocation
has exited. Once the original invocation has recorded the operation, and while
it still runs, they report `in_progress`; a read made before that finds no
operation. After it exits, they report only what the retained records
establish:

- A readable final result is returned as it was retained.
- When the records show that the worker may have started but hold no readable
  final result, the outcome is `lost` with `task_sent` `possibly`. The reason is
  `no_terminal_record`, or `retained_records_unreadable` when a record cannot be
  read. `worker_process.running` says whether the worker's process group still
  runs, or is `null` when that cannot be checked. Reconcile the original attempt
  and do not resend the task.
- When the records show that the worker never started, the outcome is `refused`
  with `task_sent` `no`.

A record that cannot be read is reported as unreadable, never as a different
request. When the operation's folder cannot be read at all, or the capture root
holds no operation under that identity, the refusal has `task_sent` `null`: it
concerns this read, not the operation.

The mailbox keeps the attempt under the recipient
`antigravity:new-conversation`, or `antigravity:` followed by the conversation
identity for a continuation, on the host `local`. The attempt is claimed before
the worker starts, marked `unknown` while it may be running, and then marked
`completed`, or kept `unknown` with the outcome. When the worker never started
after the claim, the attempt is marked `refused` and then `not_delivered`; a
later attempt then names it in `after_attempt` with the owning task's
`decision_ref`. A refusal before the claim leaves no attempt, so the same
message and attempt identities can be used again under a new `operation_id`.

## Adapter Facts

The helper's contact with Antigravity is limited to these facts, observed with
`agy` 1.5.28 on 2026-12-10. They are kept together in the helper, so that a
changed CLI changes one place; the result reports the installed version.

- `agy --version` prints the installed version on its first line, which the
  result reports.
- `agy login --status` exits 0 when signed in and 1 otherwise, without signing
  in.
- `agy models` prints one line per offered model as a slug and a label separated
  by a tab, and the slug of a model and effort is `<model>-<effort>`. Every
  listed effort was one word of lowercase letters and digits, so the helper
  reads only such a word as an effort: a listed `gemini-4-neon-pro-high` is the
  model `gemini-4-neon-pro` at `high`, not `gemini-4-neon` at `pro-high`.
- `--print=<task>` runs one turn without interaction. With `--output-format
  json` it prints one result object, and the helper reads these of its fields:
  `conversation_id`, `status`, `response`, `error`, `duration_seconds`,
  `num_turns`, `usage`, and `finished_reason`, which appears only when the turn
  ended early. Exit status 0 means success. The task text is on the command
  line, so the local process list shows it while the worker runs.
- A turn that the CLI handled as one of its own commands, without the model,
  reported status `SUCCESS` with an empty `conversation_id` and `num_turns` 0.
- An unknown `--conversation` identity returns status `ERROR` with exit status
  1 and starts no turn.
- `--model`, `--mode`, `--print-timeout`, `--conversation`, and `--log-file`
  select the model, the permission mode, the turn's time limit, the
  conversation to continue, and the log for this run. `--mode` accepts
  `accept-edits`, `auto`, and `plan`; another value only warns, and the turn
  still runs. With `--mode plan`, the log showed the mode applied as an
  expanded slash command.
- `agy --help` says that `--add-dir` adds a directory to the workspace and can
  be repeated, and that `--disable-slash-commands` turns off slash command and
  skill expansion in print mode, which is otherwise on. The helper passes one
  `--add-dir` for each added directory, and the helper never passes
  `--disable-slash-commands`. A run with an added directory has not been
  observed.
- The release notes, not this procedure's observations, say that a turn cut
  short by `--print-timeout` reports `finished_reason` `print_timeout`, and that
  a failed turn exits with a non-zero status and writes an `AGY_ERROR` line.
- For a continued conversation, `duration_seconds` and `num_turns` cover the
  whole conversation: a second turn of about 44 seconds reported `num_turns` 2
  and a duration of about 202 seconds, the time since the conversation began.
  That observation did not establish whether `usage` also covers the whole
  conversation.
- The log for a run names the model label sent to the backend and the agent
  mode applied. Those lines are log observations, not a stable interface. The
  log also names the signed-in account, so the helper keeps only those lines,
  never one that holds an email address, and deletes the rest. No log line for
  a skill load or a connector tool call has been observed.
