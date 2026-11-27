# Provingkit

Provingkit is a coordinated Kit of agent plugins built around constraining vibes with verification, and a proving ground for architectures that may later become generic Agentworks equipment. Where the [Agent Plugins Specification v1.0.0](https://agent-plugins.org/specification) defines a term, its definition governs here; Claude Code's equivalent is noted second.

## Language

### First principles

**First principles**:
The statements the rest of Provingkit answers to, kept in `docs/first-principles.md`. That page holds the core principle and this project's account of where to begin with it; the account is a starting point, not a further principle.

**Core principle**:
The principle the maintainer declared on 2026-11-22, quoted at the head of the first principles. The first principles also say how a statement that is called core to one part of the project relates to it.

**Dynamically adaptive**:
The property the core principle requires of software and systems. The first principles give a starting reading of it.

**Dynamically hyperadaptive**:
The property the core principle requires of agents, Agent Equipment, agentic workflows, and agentic systems. The maintainer's definition, quoted in the first principles, names its five traits and governs.

**Invulnerable Operator Escape Hatch**:
The fifth trait in the definition of *dynamically hyperadaptive*. Its conditions are stated only in that definition, and the first principles give starting points for keeping it. *The Escape Hatch*, or *the hatch* where the context is plain, is its shorthand.
_Avoid_: Kill switch, override

**Operator**:
A term of the Invulnerable Operator Escape Hatch, which speaks of "an operator of that agent's harness". The first principles give a starting reading of who an operator is and of what counts as an operator's direct command.

### Packaging

**Plugin**:
A self-contained directory with a manifest and optional components. Claude Code uses the same word; its native package additionally carries an adapter manifest.
_Avoid_: Package (as the unit's name), bundle, extension

**Plugin root**:
The top-level directory of a plugin. Every path a client resolves from the package stays inside it.

**Manifest**:
The `plugin.json` at the plugin root, carrying the plugin's canonical identity and metadata. Claude Code's `.claude-plugin/plugin.json` is an adapter manifest projected from it, never a second identity.
_Avoid_: Metadata file, package descriptor

**Component**:
A skill or MCP server supplied through one of the two component types the specification standardizes.
_Avoid_: Feature, capability

**Skill**:
A direct child of `skills/` containing `SKILL.md`, conforming to the Agent Skills specification; its `scripts/`, `references/`, and `assets/` are resources of that skill. Claude Code surfaces the same skills and also loads flat-file "commands", which are native components here.
_Avoid_: Command, prompt

**MCP server**:
A server entry in the plugin's `mcp.json`. Claude Code reads the same shape from `.mcp.json` or a `mcpServers` block.

**Client**:
A tool that discovers, installs, loads, and executes plugin components, such as Claude Code, Codex, or Cursor. This repository says *harness* for the same tool when the topic is its runtime behavior rather than plugin loading.

**Client extension**:
Client-specific manifest data under a reverse-domain extension namespace in `extensions`, a same-named top-level directory, or both. The standard assigns it no portable semantics; the owning client does.
_Avoid_: Vendor data, custom fields

**Native component**:
A feature one client packages that the specification does not standardize: Claude Code agents, hooks, and commands; Codex apps and hooks; Cursor rules.
_Avoid_: Extra component, plugin feature

**Adapter manifest**:
A client-native manifest retained only because that client cannot consume the standard package or needs a native component. It is a validated projection of the manifest.
_Avoid_: Client manifest, secondary manifest

**Marketplace**:
Claude Code's catalog of installable plugins, declared in `.claude-plugin/marketplace.json` at the repository root. The specification defines no marketplace; this one lists the Kit's prompt-bearing plugins for Claude Code only.
_Avoid_: Registry, catalog, store

**Package support artifact**:
A README, license, changelog, topology, eval corpus, content lock, receipt, or validation file that ships with or validates a plugin without being a component.

**Ambient runtime capability**:
A facility of the client or environment that a skill's instructions rely on but the plugin does not provide: shell and file access, Git or forge access, user elicitation, delegation, model selection, browser or computer use, scheduling.
_Avoid_: Plugin capability, feature

**Semantic writer**:
A skill or operation that owns valid human-facing content and its exact output bytes. Authoring coverage does not grant authority to post, submit, or otherwise actuate that content.
_Avoid_: Poster, transport, actuator

**Actuator**:
An operation-specific component that performs a separately authorized state change from fully bound inputs. When it consumes semantic-writer output, that content remains opaque unless the operation contract explicitly says otherwise.
_Avoid_: Writer, generic GitHub client

### Managerial scope

**Repository (repo)**:
The scope of a maintained source repository and its repository-level stewardship and policy.

**Effort**:
The scope of a defined outcome and the work and obligations needed to reach it. An effort can span repositories, and a repository can carry several efforts.

**Aspect**:
The scope of a continuing responsibility or specialty, such as Software Delivery or Proto-Factory, which can serve several repositories and efforts.

**Harness instance**:
A particular operational deployment of a harness and the agents represented in it. A harness is the runtime product, such as Codex or Claude Code.

An appointment binds a role to a domain: a repository, effort, Aspect, or harness instance. It can also identify the harness instance where the role operates. An accepted counterpart can represent the same domain in another instance. The request and accepted appointments determine the responsible owner.

For example, one appointment can cover responsibility for a harness instance itself; another can cover an effort represented in that instance.

For example, a release effort can touch a package repository and a host configuration repository while the Software Delivery Aspect supplies delivery responsibility. Each repository retains its own source policy, and the effort retains its outcome owner. When a recipient accepts a particular handoff, that recipient has custody of the handed-off work while the effort retains its outcome owner.

Two Orchestrators can represent the same effort in different harness instances. When using standing authority for counterpart coordination, verify the accepted counterpart and a supported route.

Sharing a harness product or workspace confers no communication authority. When relying on authority tied to appointments, verify the accepted command-chain or counterpart relationship and the applicable grant. A separate standing grant can cover the actual operation and recipient independently of that relationship. Evaluate permission to send a message separately from permission to perform an action requested in it.

### Authority and closeout

**Human operator**:
The person these agents act for, never an agent that directs your work.

**Standing authority**:
Permission for a class of operations recorded before the task in a durable, reviewable statement, rather than given in the operator's words for this task.
_Avoid_: Blanket approval, pre-approval

**Autonomy declaration**:
A repository's durable statement of which operations it leaves open to agents acting on standing authority and which it reserves.
_Avoid_: Autonomy mode (for the repository's statement)

**Merge closeout**:
Carrying a pull request through readiness for review, required checks, routine review feedback, merge, and branch and worktree cleanup.
_Avoid_: Landing (for the whole closeout), shipping

### Judgment models

**System One** (shorthand: Sys1). A judgment model that answers typed questions about text fast and with calibrated confidence, called by our own equipment. Jev is one. A harness's own permission or safety classifier, such as Claude Code's auto-mode classifier, is not a System One model.

### Kit and release

**Provingkit**:
The coordinated Kit of Rolecasting, Tricritical, Versionkeeping, Mergecraft, Artifact Customs, Proseweaving, and Surreal Intercom. *The Kit* is its shorthand. Task Witness is optional future equipment, outside the current Slate; any resurrection must define a fresh contract and adapter.
_Avoid_: Suite, bundle, the six

**Amberbridge**:
The release-evidence bridge that binds a public candidate to verified private deployment evidence and public checks. Its contracts are present in the source stage; live release routes remain unavailable. See `docs/amberbridge.md`.
_Avoid_: Release stage number, plugin, agent

**Release**:
An immutable whole-Kit compatibility claim over exact, independently releasable member identities. A partial selection is not Provingkit.
_Avoid_: Version (for the Kit as a whole), drop

**Slate**:
The set of plugins a release comprises. It is frozen before installation and live verification begin.
_Avoid_: Roster (for plugins), lineup, membership

**Roster**:
The set of skills a plugin carries.
_Avoid_: Slate (for skills), skill list

**Projection**:
An artifact derived from canonical source and verified against it byte for byte or semantically: an adapter manifest, a per-skill copy of a shared reference, a generated README block. Projections are regenerated, never edited.
_Avoid_: Copy, mirror, duplicate

**Content lock**:
The recorded digests that pin a plugin's canonical source and behavior-evaluation evidence at a candidate revision. The plugin's validator writes it.
_Avoid_: Lockfile, checksum file

**Topology**:
A plugin's `topology.json`: its sole machine-readable map of components, their calls, authority, and ownership.
_Avoid_: Dependency graph, call map

**Candidate**:
The exact bytes proposed for qualification and release. Evidence bound to a candidate goes stale when those bytes change.
_Avoid_: Build, snapshot

**Receipt**:
A recorded, independently checkable result of a release or deployment step, bound to the exact inputs it covers.
_Avoid_: Log, report

### Source and evidence

**Source skill**:
A skill maintained outside the Kit, such as one of Ivan's dotfiles-managed skills, whose behaviors feed a canonical plugin. Each of its contributions receives a disposition.
_Avoid_: Upstream skill, legacy skill

**Disposition**:
The terminal ruling on one source contribution, with evidence: adopted, corrected, superseded, or intentionally excluded.
_Avoid_: Status, verdict

**Disposition ledger**:
The machine-checked record of every source contribution's disposition and evidence. A release is forbidden while any contribution is undisposed.
_Avoid_: Tracking sheet, migration list

**Refresh contract**:
The requirement to rescout upstream source changes at the last responsible moment before candidate qualification and promotion, and to invalidate downstream evidence whenever candidate bytes change.
_Avoid_: Sync policy, update rule

**Rescout**:
Screening the installed instruction library for material changed since the last completed rescout that may need to feed a canonical plugin.
_Avoid_: Audit, re-scan

**Base Loadout**:
The portable declaration in `nisavid/agents` that selects a Provingkit release; it is that repository's only Loadout.
_Avoid_: Profile, preset

**Host Binding Profile**:
The dotfiles-owned, host-specific binding that materializes a selected Loadout on one machine.
_Avoid_: Host config, machine profile

**Agent Equipment**:
Skills, MCP servers, plugins, scripts, policy frameworks, workflows, agent roles, and other tools an agent or agentic system can equip.
_Avoid_: Tooling, agent tools

**Agentworks**:
The formal generic Agent Equipment project, with *the Works* as its shorthand. Provingkit architectures may graduate into it after independent use and conformance evidence.
_Avoid_: Agent Armory, the Armory
