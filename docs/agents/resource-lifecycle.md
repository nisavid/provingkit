# Resource lifecycle

Praxis maintains this procedure in Provingkit as `docs/agents/resource-lifecycle.md` (<https://github.com/nisavid/provingkit>). Load this reviewed reference directly, from the repository or from an installed copy; it does not require a packaged Praxis plugin. Any later relocation must move this maintained rule and its callers together, including installed copies and the instructions that load them, preserving revision and adoption evidence rather than leaving competing sources.

Keep disposable resources accountable, capacity-aware, and recoverable. Preserve the evidence and current inputs an effort needs; retire replaceable resources through their existing owners when their purpose is finished.

Load this contract before creating task resources (such as scratch directories, worktrees, containers, processes, and chats) and at success, failure, cancellation, interruption, pause, supersession, handoff, recovery, and closeout. Routine allocation can load it directly without starting another orchestration conversation. Keep resource records and unfinished obligations in the existing task record or handoff, not a second ledger. Give this contract to any delegate that will not load it, as a path the delegate can read or as text.

## Bind the resource and purpose

Before allocation, record the exact resource identity or the creation request that will establish it, its meaningful purpose, creator linkage, responsible owner, expected cost or growth, evidence and current inputs to retain, and intended disposition. After creation, bind the source-returned identity and observable result to that request. Record storage that a process or container will write, such as volumes, image stores, caches, and output trees, as a coupled resource of its own. A path, a matching name, the file owner, a title, an attachment, or an old task association alone does not establish ownership.

For an existing resource, reconcile its identity, current purpose, ownership, active users, coupled resources, retention needs, and outstanding effects before changing its disposition. Preserve shared or unknown ownership with a named owner request and clearing condition. An unavailable historical environment or an old timestamp does not authorize takeover or disposal.

For substantial allocation or another accumulating attempt, inspect the relevant headroom and the task's applicable bound. Count resources retained from earlier attempts as well as the proposed allocation. When capacity is tight or unknown, reconcile obsolete state or choose a smaller allocation through the relevant owner. If adequate headroom is still not established, hold that allocation until it is and record the shortfall with its clearing condition. Keep unrelated work eligible. Resource-specific limits remain with their owners; this contract adds no universal quota or polling schedule.

This step is complete when the allocation or existing-resource decision has a bound subject, current owner and authority, adequate capacity evidence or a recorded hold where required, and explicit retention or reconciliation obligations for every uncertainty that affects it.

## Place scratch in owned directories

Keep scratch in a directory you created outside every repository worktree, or at a path the task names for it, inside a worktree or not. A named path holds only what the task names it for. Before running a tool that chooses its own temporary location, direct it into such a directory, for example through `TMPDIR` or the tool's own option, so that the directory's disposition covers what the tool writes.

Scratch can disappear at a restart or in routine cleanup. Write anything a report cites or later work needs to durable storage, and cite that copy.

Give each delegate its own scratch directory, since a harness may give a caller and its delegate the same one; a delegate given none creates its own.

## Reassess at workflow events

At each named event, distinguish required evidence, current inputs, usable continuing workspaces, replaceable bulk state, and coupled live workers. Preserve the original attempt's result and failure evidence before replacing or retiring its resources.

Choose a disposition for each affected resource:

- Retain resources with a continuing purpose, required evidence, unsettled ownership, or unresolved effects. Record the reason, responsible owner, and the named event or condition for the next review or disposal.
- Transfer continuing resources only after the receiving owner accepts responsibility and the surviving workspace or context is verified usable for the agreed next work. Carry outstanding obligations and the return or clearing condition.
- Retire an exclusively owned resource whose purpose and retention needs are settled only through its supported operation and existing permission rules.

A proposed transfer does not discharge the creator. Before retiring the creator, reconcile every continuing worker and coupled resource. If transfer or usability cannot be verified, preserve the creator or required resources with a concrete recovery condition.

This step is complete when each affected resource has a supported disposition or a truthful unresolved result, with evidence, ownership, and the next condition preserved.

## Preserve evidence, then use the owning operation

Identify the exact requested effect, target, current grant, supported actuator, required observations, and evidence destination before invoking the owner. Verify that necessary evidence and the disposition record will survive the proposed operation. Preserve current inputs needed by continuing work.

When you choose cleanup targets yourself, select each by the exact identity bound at its creation or recorded in a transfer you accepted, such as a delegate's return, a handoff, or the record of the attempt you resumed; a directory so identified covers its contents. Outside such directories, do not select targets by pattern or attribute or by sweeping a shared location such as the system temporary directory, where a match can be another agent's live work. Preserve anything you cannot tie to such a record as unknown ownership.

Keep distinct effects distinct: process termination, chat archival, chat deletion, worktree retirement, and associated-file or bulk-storage disposal each need their own authority and result. Dispatch and model selection stay with Rolecasting, and Git and worktree mechanics with Versionkeeping, where each is available, and otherwise with the harness's own controls; cleanup operations stay with each resource's own owner. This contract adds no approval step and supplies no new deletion permission or cross-resource actuator.

Supported hooks or launcher wrappers may handle settled cases automatically. Before a possibly mutating operation, retain enough task-owned intent and subject evidence to reconcile an interrupted or unacknowledged result. A terminal hook alone does not cover a hard process kill. On a supported start or resume, reconcile unfinished resource obligations and observed source state before allocating a duplicate or retrying an uncertain effect.

Use source-specific readback to distinguish an operation that did not happen, a completed effect, partial completion, a failure, and an unknown result. A missing receipt is not proof that retry is safe. Preserve completed effects during recovery instead of repeating them; preserve uncertainty when the supported control cannot settle it.

This step is complete only when the requested effects have their own verified observations or recorded partial, failed, blocked, or unknown results. Confirm reclaimed storage by reading back the recorded path or store itself; a stopped process or empty container list does not prove it. Retained bytes do not prove a usable continuing workspace.

## Preserve usable work across a planned pause

Before a planned pause or restart can make work unavailable, reconcile actual assignments and attempts with the products and inputs needed by the next authorized actions and receivers. Include useful partial or failed returns, session-embedded products, dirty source, exact manifests and reconstruction dependencies. Checkpoint acknowledgments and a summary do not establish that those bytes survive. Verify persistent originals in place where useful; retain necessary volatile bytes with their original identity and an explicit source-to-retained locator mapping. Keep unavailable originals, unexamined scope and uncertain effects distinct. Use the Git and worktree owner named above for source and workspace mechanics; exclude credentials and authenticated profiles while preserving any required fresh-binding obligation.

Record verified preservation and failures incrementally in the existing task or handoff so interruption or exhausted capacity leaves a useful partial result. Prioritize irreplaceable inputs and carry any uncovered product as an owned obligation with its recovery condition. Do not copy reconstructible bulk or confirmed duplicates merely to increase a count; preserve the inputs needed for reconstruction. Retention authorizes no disposal or archive. An enumerated set passing readback does not establish complete discovery.

At reentry, reconcile current owners, grants, answers, holds, operation outcomes and locator mappings before dependent action. The receiver verifies that the retained product and its reconstruction inputs can be consumed for the agreed next work. A changed path must not silently change frozen input identity or a reviewed request. A missing exact manifest holds the action that needs it, even when its summary survives; independent authorized work may continue. Retained data does not restore a process, authenticate a session, release a pause, or authorize replay of an uncertain operation.

This branch is complete when the named necessary products and inputs are verified usable by their receivers, or each remaining gap has an accountable owner and concrete recovery condition. Preserve that bounded coverage and the reviewed revision used; a successful reboot, copied archive, or paused-worker label is not the branch's completion evidence.

## Name and retain chats deliberately

Classify disposable checks, continuing workers, useful experiment histories, and uncertain ownership separately. Give substantive work a concise meaningful saved name linked to its creator and purpose. Read back the saved name after normalization; a successful rename call alone does not establish a useful result.

Archive useful completed histories through the supported owner. Delete an exclusively owned finished probe chat only when no evidence or recovery need remains and the current deletion rules permit it. Preserve continuing or uncertain chats with their reason, owner, and next review condition. Chat archival, chat deletion, worker termination, and file disposal never stand in for each other's verification.

## Keep semantic judgments bounded

Use deterministic facts for exact identities, capacity arithmetic, recorded ownership, permission checks, and observed effects. A separately qualified System One (Sys1) judgment, from a fast model that answers typed questions with calibrated confidence, may answer a narrow semantic question over supplied evidence, such as whether a history still contains substantive work needing retention. Its uncertainty remains explicit.

Before that judgment influences retirement, its owning evaluation must establish reliability, useful effect, complete cost, and uncertainty handling for the claimed scope. A model answer cannot supply missing ownership, permission, or disposal evidence. Without an applicable qualified judgment, preserve the uncertain resource and return the specific question to its owner.

## Return and capture

Return source-bound observations or proposals through the caller's existing typed result contract. Include the contract revision used (its commit, or the file's SHA-256 when no commit is at hand), resource identities, triggering event, owner and authority, preserved evidence, verified effects, unfinished obligations, retained resources and reasons, accepted transfers, and remaining clearing conditions. Without such a contract, the final report names each retained resource with its identity, owner, reason, and next review condition; each effect left partial, failed, blocked, or unknown; each allocation held for lack of headroom; and each resource of unknown ownership left in place. Keep every result limited to the effect and evidence actually observed.

A caller with a typed result contract records that it loaded the reviewed contract revision, verifies the returned result, and feeds useful corrections to this maintained source. Source review, controlled behavior evidence, native disposition evidence, publication, installation or projection, consumer adoption, and demonstrated benefit remain separate claims.
