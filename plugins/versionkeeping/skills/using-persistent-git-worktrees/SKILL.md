---
name: using-persistent-git-worktrees
description: Use when starting isolated feature work or choosing, auditing, moving, repairing, and handing off persistent Git worktrees, especially when an agent would otherwise use an ephemeral, global, or ambiguous worktree location.
---

# Using Persistent Git Worktrees

Apply this policy for durable, human-discoverable coding-agent worktrees. Read
repository worktree guidance first. Precedence is user instruction, repository
policy, this skill, then a compatible base worktree workflow.

## Ownership Boundary

This skill owns persistent Git worktree location, creation, movement, repair,
and handoff. It does not own Graphite worktrees or stack operations, terminal
branch/worktree cleanup, review or pull-request actuation, or model and
delegation policy. For any completion, discard, or cleanup, hand off to the
checkpointing skill in this plugin and load its terminal-cleanup reference.

## Directory Policy

Default to a sibling `.wt` directory beside the main clone unless repository
documentation or the user requires another persistent location.

```text
<parent>/project
<parent>/project.wt/<branch-or-task-name>
```

Do not place persistent worktrees under temporary, cache, or automatically
cleaned locations. Use those only for disposable experiments with no branch
work. Report the full path and branch after creation.

If the sibling path or shared Git metadata needs additional permission, request
it. Do not reroute durable work to an ephemeral path merely because it is
writable.

## Creation And Checks

Create through the bundled guarded operation:

```sh
scripts/validate_worktree_target.py --create \
  --main-clone <main-clone> --name feature-x --branch feature-x
```

Add `--existing-branch` only when the exact branch already exists. The operation
rejects absolute, traversing, option-like, symlinked, non-sibling, or already
present destinations, bare clones, and unsafe branch refs. It requires the
sibling parent, main clone, and worktree root to be current-user-owned and not
group- or world-writable; requires the clone's `.git` entry, and the Git
directory that a `.git` file names, to belong to the current user; creates a
missing root with mode `0700`; revalidates
the parent, clone, root, and target immediately around `git worktree add`; runs
its Git commands on the clone against the resolved Git directory it checked;
disables ambient Git hooks and terminal prompts; disables implicit signing;
switches configured hooks off per event (`hook.<event>.enabled=false`) on every
Git command it runs on the repository (aside from the control run in the
isolated scratch probe) so it never runs a configured hook, blocking on a
configured hook when the installed Git is not shown to honor the switch, when a
hook has no event, when a hook has a
valueless `event` or `command` declaration, when a hook targets an event the
creator does not switch off, or when a hook is named like a switched-off event
(matched case-insensitively); rejects any key other than `enabled` or `jobs`
under a switched-off event's name (matched case-insensitively, such as
`hook.<event>.parallel`, including valueless declarations) across repository and
worktree configuration before probing because Git can treat that name as a hook
friendly-name and ignore the per-event switch, and rejects any three-part
`hook.<name>.<key>` declaration with no value across repository and worktree
configuration (whatever the key or letter case, including `enabled` and `jobs`
under an event's name, with or without a command) before probing, while keeping
other hook names with `.parallel` allowed only when the key has a value; refuses
every include (`include.*` and `includeIf.*`)
in the repository's configuration before Git opens the clone; rejects filters,
signing programs, helpers, `core.hooksPath`, and other executable configuration
without exposing config values; uses a credential-minimized environment; closes
stdin; bounds every Git call; and verifies the resulting worktree's exact
symbolic branch. Any timeout or failure after the mutator starts is `unknown`,
even when no target directory remains; raw Git stderr is not returned.

A worktree can be created in a repository that guarded publication
(`checkpointing-and-publishing-git-work`) will still refuse. The worktree
creator runs only local worktree commands with verified hook suppression, so it
admits switched-off repository configured hooks (`hook.*.command`). Guarded
publication drives remote transport and credentials and rejects repository
configured hooks in both profiles before producing a ready plan. To publish
from such a worktree while keeping the hook, use an ordinary `git push` with
the hook on: pass `--no-follow-tags` so that it sends no tags; name the remote,
the exact commit, and the full branch ref; then check the remote ref. That is a
supported route, not a way around a gate, and it needs the same authority and
reviews. If the work will instead publish through guarded publication, those
repository hook settings need an authorized change and a fresh plan; the
worktree and local work remain intact.

When a hook is installed for an event the creator switches off, the creator
prints one `notice:` line on standard error that names each hook left out:
every executable hook file in the main clone's hooks directory, and every hook
defined in the main clone's Git configuration, whether or not
`git worktree add` reaches that event. A hook defined in configuration is left
out of the line when the configuration already switches it or its event off. An
executable hook file is still named when the configuration switches its event
off, because some Git versions still run the file then. The notice is built
from file names, file modes, configuration key names, and the event and enabled
values of configured hooks. It never runs a hook, never opens a hook file, and
never prints a hook file or a hook command, and the JSON result on standard
output does not change. Relay the notice to the user. The creator does not load
user-level or system-level Git configuration, so it does not list a hook
defined only there.
The creator checks the main clone's Git configuration when it starts, again
immediately before `git worktree add`, and again before the commands that
verify the new worktree. Configuration that fails a check before
`git worktree add` is `blocked`; configuration that fails the check after it is
`unknown`. These checks assume nothing else writes the main clone's Git
configuration while the creator runs: a filter or include written after a check
can still execute in the Git commands that follow it, and is reported only if a
later check still finds it.
Do not reconstruct a receipt, run the Git command separately, or override a
blocked or `unknown` result by hand.

Ordinary runtime selection trusts the host-supplied fixed Git executable and
system namespace. It binds and rechecks observable path identities without
requiring numeric root ownership; this does not attest host isolation. It
still rejects candidate-controlled runtime paths and unsafe configuration.

The worktree-directory guard prevents replacement by other local users once the immediate parent
and sibling root satisfy those permissions. A privileged process or another
process running as the same user remains outside this filesystem guarantee; do
not run concurrent worktree mutators. Initialize recursive submodules when the
task depends on them. At task start, handoff, and focus changes, inspect the main
checkout and active worktree and name the active path.

## Move, Repair, And Handoff

Prefer `git worktree move <old-path> <new-path>` for a wrongly placed worktree.
Never copy a worktree with `cp -a`. If moving fails and the worktree is clean,
remove and recreate only after confirming its identity. If it has uncommitted
work, stop and ask.

A handoff states the main checkout status, active worktree path and branch,
latest relevant commits, uncommitted files, and any stale copy or cleanup still
needed. This skill stops at that handoff; the checkpointing skill is the sole
terminal cleanup owner.
