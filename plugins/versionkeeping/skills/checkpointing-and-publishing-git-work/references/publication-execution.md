# Publication Planning And Execution

Use the planner and executor from the loaded plugin root. Never rely on a
machine-local installation path:

- `skills/checkpointing-and-publishing-git-work/scripts/plan_git_publication.py`
- `skills/checkpointing-and-publishing-git-work/scripts/execute_git_publication.py`
- `skills/checkpointing-and-publishing-git-work/scripts/plan_git_remote_ref_deletion.py`
- `skills/checkpointing-and-publishing-git-work/scripts/execute_git_remote_ref_deletion.py`

## Planner Effects And States

The planner is not a read-only command. It may fetch bounded remote objects and
create target-local refs under `refs/versionkeeping/publication/`. It preserves
`FETCH_HEAD`, removes only the exact refs it reserved, and may leave fetched
objects in the repository object store.

Follow only `blocked`, `needs_reconciliation`, `ready`, or `verified`. Never
infer around a gate. Missing authorization for any SHA in `target_only_shas`
alone yields `needs_reconciliation`; another concurrent gate yields `blocked`.
The ordinary publication planner and executor never delete a remote ref.

## Default-Branch Policy Gate

Publication request schema version 2 includes one closed
`default_branch_policy` field:

```json
null
```

or:

```json
{
  "ref": "refs/heads/main",
  "direct_push_permitted": true
}
```

Use the object only for a separately verified repository policy/protection
decision. Its `ref` must be the exact full ref reported as the push endpoint's
symbolic default branch, and `direct_push_permitted` must be boolean. An
ordinary non-default destination may use `null`. The observed default branch
is blocked when the field is absent, false, or ref-mismatched; this does not
blanket-ban a branch named `main` when the endpoint reports another default or
when verified policy explicitly permits the direct push.

The planner fails closed if the endpoint's symbolic default branch is
unavailable or malformed. It records that ref in `destination.default_branch_ref`
and includes it in `destination.config_digest`. The executor re-observes the
same endpoint after validating the target lease and immediately before push
actuation, and blocks if the default branch changed.

Git does not provide a lease for symbolic `HEAD`, so the endpoint can still
change its default branch after that final observation and before it processes
the push. The executor closes every observable pre-actuation interval but
cannot turn symbolic `HEAD` into an atomic compare-and-swap condition.
Server-enforced repository policy/protection is the hard guarantee for direct
default-branch pushes; this client-side gate detects observed drift and never
substitutes for that enforcement.

## Trusted Plan Handoff

Capture the complete `ready` JSON file as exact reviewed plan bytes. Separately
capture its SHA-256 digest in trusted review state; the digest must not be read
from the plan or from mutable metadata beside it. Invoke the executor with both
the plan file and `--reviewed-plan-sha256 sha256:<64-lowercase-hex>`. It verifies
the digest before JSON decoding or repository access. Any byte change requires
a fresh planner run and review; never recompute the trusted digest for an edited
plan.

Invoke the executor only after publication authority is bound as `SKILL.md`
describes (Bind Publication Authority). Match the applicable grant to this
reviewed operation and destination; a valid standing grant or verified original
human request does not need to be elicited again for each covered push. A
`ready` plan and its digest prove no operator authority themselves.

The executor then requires the current destination remote, full ref, endpoint
fingerprint, default-branch ref, config digest, expected lease, skipped
`pre-push` hooks, and immutable source SHA to match.
It resolves the current push URL without printing it and binds an ephemeral
config-env remote alias to the captured endpoint string. A normal configured
remote name is discovery metadata, not a publication actuator.

## Authenticated HTTPS Boundary

Ordinary publication uses the `host-compatible` Git configuration profile by
default. It inherits the effective host Git configuration and credential
helpers visible to the harness, while retaining endpoint, ref, lease, prompt,
and post-push verification gates. This weaker, harness-trusting profile is
outside the guarded authenticated HTTPS contract; that distinction is a route
boundary, not an assertion that it provides hardened isolation. When the
publication needs no ambient executable Git configuration, one trusted
provider, and a fail-closed provider boundary, set
`VERSIONKEEPING_GIT_CONFIG_PROFILE=hardened` before planning and keep it
selected through execution. That profile clears global and system
configuration and permits only the validated platform provider described
below. The selected profile is included in the reviewed destination
configuration digest; changing it requires a fresh plan and review.

On POSIX, the host-compatible profile also trusts the host-supplied interpreter,
fixed `/usr/bin/git` and `/usr/bin/ssh`, and filesystem root namespace without
requiring UID 0. It selects neither executable from ambient `PATH` or repository
configuration. Executable targets must be regular, executable, free of
redirection and group/other write permission, and outside the candidate
repository. Their ancestor modes and identities remain checked. The operation
binds the selected paths and rechecks their identities before and after Git
execution, including credential preflight. Observable replacement blocks
further execution; a failure after push begins retains the unknown-outcome
contract below. These checks detect drift but do not independently authenticate
the host or rule out concurrent same-user mutation. The hardened profile keeps
its root-owned executable requirements and never falls back to ordinary trust.
Windows retains its existing registration and ACL requirements.

Directory identities exclude entry-activity timestamps, size and link count:
POSIX records device, inode, mode, owner and group; Windows records device,
inode and mode alongside its separate registration and ACL admission checks.
Selected files and symlink entries retain their full identity observations.
This avoids invalidating an operation for unrelated directory activity while
reducing incidental metadata/history signals; it does not establish ACL
continuity or the absence of intervening mutation. A plan containing the prior
credential-provider identity representation requires fresh planning and review;
the reviewed configuration digest is not migrated or bypassed.

On Linux, ordinary GitHub HTTPS transport can use an existing `GH_TOKEN` or,
when absent, `GITHUB_TOKEN` through the explicitly configured
`!/usr/bin/gh auth git-credential` helper. This bounded exception checks the
fixed executable's identity and the full potentially matching helper chain;
conflicting or ambiguous declarations are refused after gh is selected. A matching
path-specific declaration cannot hide a conflicting helper. The operation
seals the known helper, TLS verification, disabled redirects, and empty hooks
for each transport. Ambient HTTP overrides, other credential controls and
URL rewrites are not admitted by this token-bearing path. Other host providers
retain their existing behavior without receiving these token variables.
This route also requires no conditional-include directives, including inactive
conditions or directives reached through ordinary includes. Their selection
can differ in transport context, so the expanded key inventory is checked on
every policy validation before constructing a token-bearing environment.
Ordinary unconditional includes remain supported when their expanded contents
pass these checks. Unselected providers and deletion retain their prior include
behavior and scrubbed environment.
The exception also binds the fixed `/usr/bin/false` nonprompting fallback and
sets absolute askpass paths; helper failure cannot select a fallback from
ambient `PATH`.

Only the selected token variable reaches matching credential preflight,
`ls-remote`, `fetch`, and `push` subprocesses. Other Git calls, authorities,
SSH/local transport and hardened mode receive no new token environment.
Debug/tracing and client redirection variables remain scrubbed. Git and its
children can read the token; this is not gh-exclusive secret isolation.
The token is never persisted, printed, passed in arguments, or hashed into
the plan. The credential policy, source-variable name, helper declarations
and executable identities are bound into the reviewed configuration digest.
Token rotation under the same source name does not bind a new principal.
Execution compares that identity before any credential-bearing preflight or
transport, then independently rechecks the live default branch and lease.
Only the ordinary publication planner and executor activate this capability.
The shared remote-ref-deletion operations retain their previous scrubbed
environment and credential contract; this exception does not authorize or
enable deletion.

The harness owns helper configuration. It can select the standard helper in
a private external Git config without storing a token; preserve existing
configuration and use the same selection for planning and execution. This
operation never installs gh, writes configuration, or creates a token store.
The environment-token exception currently supports the fixed Linux path;
macOS, Windows and enterprise authorities retain their existing provider
routes and require separate qualification for such an exception.

The hardened publication profile supports noninteractive HTTPS credentials on
modern macOS, Linux, and Windows through closed platform-provider sets:

- macOS uses `git-credential-osxkeychain` from the trusted system Git exec
  directory;
- Linux uses the system Git installation's memory-only
  `git-credential-cache`; and
- Windows uses `git-credential-manager.exe` (or the allowlisted legacy
  `git-credential-manager-core.exe`) only from the selected Git for Windows
  installation, with the `wincredman` store forced through GCM's environment
  contract and at command scope.

The Linux provider and both its lexical and resolved directory ancestries must
be root-owned, non-writable by group or other, and free of shell
metacharacters; only a root-owned package symlink may redirect the helper. The
macOS candidates are limited to Git's absolute exec path and closed system
Command Line Tools locations. Each candidate and its ancestry must satisfy the
same root-owned, non-writable contract, and the trusted `/usr/bin/codesign` must
also verify Apple's exact `git-credential-osxkeychain` requirement.
On Windows, Git, SSH, the non-prompting askpass command, the shell, the closed
command path, and GCM must all resolve without redirection inside the same
machine-registered Git for Windows installation under the operating system's
machine-wide Program Files boundary. Per-user and custom-location installations
are not trusted. The executor reads machine registration and Program Files
locations instead of ambient `PATH` or directory environment variables. Paths
containing command syntax are rejected, and helper paths are escaped before
entering command-scope Git configuration. A missing, redirected, mutable, or
unsupported provider yields
`HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE` before any push attempt. A Linux
credential must already be present in Git's user-private memory cache. The
executor neither starts an interactive acquisition flow nor reads a persistent
desktop secret store whose API may request an unlock prompt; a cache miss fails
closed.

In the hardened profile, the executor installs an empty command-scope `credential.helper` to clear
all ambient helpers, rejects every repository or worktree `credential.*`
setting for HTTPS execution, and then appends only the validated platform
helper. Every repository or worktree `http.*` setting is rejected so transport,
proxy, redirect, TLS, header, cookie, and client-certificate behavior cannot be
changed below the reviewed endpoint. Credential lookup retains Git's standard
authority-level matching so existing host-scoped credentials remain usable. A
closed askpass command,
`GIT_TERMINAL_PROMPT=0`, and `GCM_INTERACTIVE=never` remain in force. Before
helper activation, ambient `SSL_CERT_FILE`, `SSL_CERT_DIR`, and `GIT_SSL_*`
variables are also removed. This prevents a narrower Git configuration or
process environment from weakening TLS beneath the authenticated endpoint.
Rejected setting values are never read into diagnostics.

Credential-provider response bytes remain between Git and the system helper.
The executor sends credential-preflight stdout and stderr to the null device
and decides availability only from the return code; it never receives or
inspects provider response bytes. Credential bytes never enter arguments,
diagnostics, plans, receipts, or repository configuration. SSH and
ancestry-guarded local endpoints do not enable a credential helper and retain
their existing contracts.

Ordinary local endpoint ancestry exempts only the filesystem root's owner
from the ownership check. It retains directory mode and symlink checks,
current-user endpoint ownership, regular-file link-count checks, and the
ownership checks on intermediate ancestors. A foreign-owned writable temporary
root is not admitted through this exemption; use an owned workspace path.
Hardened local endpoint ancestry retains its existing root/current-user owner
requirements throughout.

## Terminal Remote-Ref Deletion

Remote-ref deletion is a separate planner and executor surface owned by this
skill. It is not an ordinary publication update and must not be supplied to
`execute_git_publication.py`. It is outside this guarded authenticated HTTPS
claim and must establish any credential/profile claim under its own contract.
Before planning, the deletion request requires a
verified merge outcome plus explicit repository and operator authorization. Each
authorization repeats and exactly binds the remote, full `refs/heads/...` ref,
and `expected_target_sha`; the verified merged source SHA must equal that
expected target SHA.

The deletion planner captures the exact remote/ref, endpoint fingerprint, and
configuration digest. It returns terminal `verified` when the exact ref is
already absent. Otherwise it returns `ready` only if that exact ref resolves to
the expected target SHA. Capture complete `ready` JSON as exact reviewed plan
bytes and separately retain its SHA-256 digest. Invoke
`execute_git_remote_ref_deletion.py` with
`--reviewed-plan-sha256 sha256:<64-lowercase-hex>`; it validates the digest
before parsing or repository access.

The executor rechecks configuration and endpoint identity, probes the exact ref,
and treats absence as terminal verified. It deletes only `:<full-ref>` using the
exact `--force-with-lease=<full-ref>:<expected-target-sha>` lease, with one
endpoint-bound attempt and no blind retry. It then verifies that the exact ref
is absent. A moved, ambiguous, malformed, unauthorized, or drifted request
blocks before actuation. Any timeout or failure after deletion actuation begins
returns `POST_DELETION_STATE_UNKNOWN` with `deletion_attempted: true`; re-probe
the captured endpoint and ref before deciding whether another reviewed plan is
safe.

## Transport And Push Boundary

All planner and executor Git subprocesses scrub ambient repository, index,
object, config, SSH, credential, and editor routing; disable prompts; close
stdin; and use a bounded timeout. Every transport command overrides
`core.hooksPath` with a controlled empty directory, so ambient Git hooks in this
repository cannot observe endpoint or credential-bearing environment data. A
timeout before push actuation is a deterministic gate. A timeout after push
actuation begins has an unknown remote outcome. Neither is retried
automatically.

In both configuration profiles, every planner and executor Git subprocess on the
repository points `core.hooksPath` at that empty directory (aside from the
default-profile `rev-parse --git-path hooks` lookup) and switches Git hooks off
per event (`hook.<event>.enabled=false`, aside from the control run in the
isolated scratch probe). The empty directory keeps hook files out.
The switch keeps out a hook defined in Git configuration. The tools stop with
`GIT_COMMAND_CONFIGURATION_NOT_APPLIED` when Git does not report the empty
directory among the configuration it read for a command. This includes
`pre-push` hooks. Publish a repository that depends on one, such as a safety
check, a hook manager, or the Git LFS upload, with an ordinary `git push`
instead of these tools. If a tool has already pushed a Git LFS branch, first
check every address Git LFS could upload to. A repository `.lfsconfig` can name
another server. Run `git config --includes --file .lfsconfig --list` and
`git config --get-regexp '(url|insteadof)$'` from the root to read it and Git
config. Neither writes or contacts a server. If `.lfsconfig` is missing from
the working tree, Git LFS reads the staged copy or else `HEAD`; use
`--blob :.lfsconfig` or `--blob HEAD:.lfsconfig` for `--file .lfsconfig`, or
skip that command if there is none. Check `lfs.` and `remote.<remote>.` line
addresses in either list (upload remote only); skip `remote.<remote>.url` if
the second list has `remote.<remote>.pushurl`. A `url.<base>.insteadof` or
`url.<base>.pushinsteadof` line can replace the start of an address with
`<base>`. When one of those addresses starts with the line's value, check
the rewritten address too. Run
`git lfs push --all <remote> <branch>` only if each is on a server that may
receive the objects; otherwise do not upload. An ordinary
push runs the repository's hooks unless Git configuration switches a hook or
its event off. In that case, do by hand, before the push, what the hook would
have done.

The default profile loads user-level and system-level Git configuration, and a
hook defined there has only the switch to keep it out. When one is defined, the
tools first try the switch for that hook's events, once per run for each event,
in a scratch repository that loads no user-level or system-level configuration.
They stop with `GIT_HOOK_SWITCH_UNVERIFIED` when the installed Git is not shown
to honor the switch, and with `UNSAFE_GIT_CONFIGURATION` when such a hook has
no event, has a valueless `event` or `command` declaration, names an event the
tools do not switch off, or is named like an event (matched
case-insensitively). Both profiles also stop with `UNSAFE_GIT_CONFIGURATION`
before probing when repository or worktree configuration, or (in the default
profile) user-level or system-level configuration and files they include, sets
any key other than `enabled` or `jobs` under a switched-off event's name
(matched case-insensitively, such as `hook.<event>.parallel`, including
valueless declarations), because Git can treat that name as a hook
friendly-name and ignore the per-event switch, or declares any three-part
`hook.<name>.<key>` with no value (whatever the key or letter case, including
`enabled` and `jobs` under an event's name, with or without a command). Other
hook names with `.parallel` stay allowed only when the key has a value.
Transport commands (`ls-remote`, `fetch`, and `push`) run these configuration
checks and probes in the same ephemeral push-endpoint configuration context as
the transport command itself, so conditional user-level or system-level
includes matching the push endpoint are judged before transport runs.

`using-persistent-git-worktrees` can create a worktree in a repository that
guarded publication still refuses. Worktree creation runs only local commands
with verified hook suppression and admits switched-off repository configured
hooks, whereas guarded publication drives remote transport and credentials and
rejects repository configured hooks in both profiles before producing a ready
plan. To publish from such a worktree while keeping the hook, use an ordinary
`git push` with the hook on: pass `--no-follow-tags` so that it sends no tags;
name the remote, the exact commit, and the full branch ref; then check the
remote ref. That is a supported route, not a way around a gate, and it needs
the same authority and reviews. Guarded publication needs an authorized change
to those hook settings and a fresh plan.

These settings reach the Git commands the tools start in this repository, for
local commands and for the sending side of transport. They do not reach the
repository that receives a push, which runs its own Git process. A hosting
service runs its server-side hooks as it does for any push. For a remote at a
local path, the receiving repository runs its own hooks in both profiles. In
the default profile it also runs hooks defined in user-level and system-level
configuration, and a hooks directory named there takes the place of its own.

Each planner and executor, for publication and for remote ref deletion, prints
one `notice:` line on standard error that names each hook left out in this
repository. The notice speaks for this repository only: a hook it names can
still run in the repository that receives a push, as described above. It prints
the line once per run when at least one configuration check passes, naming
every executable hook file in the hooks directory Git would use and every hook
defined in Git configuration (including hooks revealed only by the transport
endpoint configuration) for any event the tools switch off, whether or not the
run reaches that event. A hook defined in configuration is left out of the line
when the configuration already switches it or its event off. An executable hook
file is still named when the configuration switches its event off, because some
Git versions still run the file then. The hardened profile does not load
user-level or system-level Git configuration, so it does not list a hook
defined only there. The notice is built from file names, file modes,
configuration key names, and the event and enabled values of configured hooks.
Building the notice never runs a hook, never opens a hook file, and never
prints a hook file or a hook command. Each plan document records the skipped
`pre-push` hooks in its top-level `skipped_pre_push_hooks` list using the same
names as the notice, or `null` when planning stops before listing them. Hooks
for other events appear in the notice only. Neither the notice nor the plan
ever includes a hook file or a hook command. Planning stops when the hooks
cannot be listed. Relay the notice to the user.

Both executors require `skipped_pre_push_hooks` and refuse a plan from before
this field. Just before changing the remote, the executor lists the skipped
`pre-push` hooks again and compares them with the plan. If the list differs or
cannot be made, the executor stops before the push or deletion; make and review
a new plan. The executor still cannot see a listed hook whose content or
command changes after planning, or a hook added after that check.

When a plan lists a `pre-push` hook in `skipped_pre_push_hooks` and names it in
the notice, find out before executing whether that hook is a check that the
publication or deletion depends on. If the publication depends on that check,
do not execute the plan. Publish instead with an ordinary `git push` in the
form given above. It needs the same authority and reviews. That push runs the
hook unless Git configuration switches the hook or its event off. In that case,
run the check by hand before the push. If the deletion depends on that hook's
check, do not execute the plan as it stands. Run the check by hand, and execute
the plan only after the check passes. If the check cannot be run by hand, stop
and ask the operator. If the push or deletion went through and the notice names
a `pre-push` hook that the plan does not list, or says that the hooks could not
be listed, report it at once: for a publication, with the commit and the ref
that were pushed; for a deletion, with the ref that was deleted and the commit
it pointed to.

The planner and executor check the repository's Git configuration again before
each Git command they run on the repository or against a remote, instead of
reusing the first result. The Git configuration reads of the check itself and
of the credential policy, and the HTTPS credential-provider check, run without
a preceding check. Configuration that fails a check stops the run before that command: a
deterministic gate before push actuation, an unknown remote outcome after push
actuation begins. These checks assume nothing else writes the repository's Git
configuration during a run: a filter or include written after a check can still
execute in the command that follows it, and is reported only if a later check
still finds it.

Execute one immutable source SHA, one explicit nonempty
`<source_sha>:<full-ref>` branch-update refspec, the exact existing or absent
`--force-with-lease`, options before `--`, no followed tags, and submodule mode
`check`. Never use a deletion refspec, mutable `HEAD`, bare, `--all`, `--mirror`,
a wildcard, multiple refspecs, or unconditional force.

The executor performs one push with no blind retry, then re-probes the same
captured endpoint and full ref. Completion requires terminal `verified`
evidence for the immutable source SHA.

If an unexpected failure occurs after the push begins, return
`POST_PUSH_STATE_UNKNOWN` with `push_attempted: true`, the expected SHA, exact
ref, endpoint fingerprint, and safe re-probe instruction. Never expose the raw
exception or retry. A typed blocked execution exits 1; malformed input exits 2;
an internal failure before a possible push exits 3, so automation cannot
mistake an implementation failure for an ordinary publication gate.
