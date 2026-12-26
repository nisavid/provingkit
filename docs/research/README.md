# Research and evidence

These records preserve the observations, comparisons, and source decisions
behind Provingkit. Start with the [design principles](../plugin-system/design-principles.md)
for current ownership and the [release boundary](../release-boundary.md) for
what the retained evidence establishes.

## Source decisions and refresh

- [Source-skill lineage and drift](../superpowers/research/2026-08-18-source-skill-lineage-and-drift.md)
  records the historical source and installation census.
- [Source-skill disposition and release refresh](2026-08-23-source-skill-disposition-and-release-refresh.md)
  records contribution decisions and the refresh contract. The design principles
  govern current plugin-family ownership; the [structured refresh contract](../../release/source-skill-disposition/release-refresh-contract.json)
  carries the validation requirements.
- [Review-writing reconciliation](2026-09-01-review-writing-cluster-reconciliation.md)
  records the source comparison behind the writing and review owners.

## Integration studies

- [Agent Plugins standard adoption](2026-08-12-agent-plugins-standard-adoption.md)
  records packaging research.
- [GitHub Development relation qualification](../superpowers/research/2026-09-17-github-development-relation-qualification.md)
  records the tested relation surface; the [relation inventory](2026-09-17-mergecraft-relation-inventory.md)
  records its callers and rollout state at the time.
- [Sys1 whole-workflow comparison](2026-09-29-sys1-whole-workflow-comparison.md)
  records the comparison and links its evidence. The [incident procedure](../../.agents/skills/handling-sys1-incidents/SKILL.md)
  is the maintained entry point for incident work.

## Historical paths and original context

The retained research and evidence moved without content changes in
[the documentation relocation](https://github.com/nisavid/provingkit/issues/657).
For each moved file, only this prefix changed:

| Recorded path | Present location |
| --- | --- |
| `docs/superpowers/research/` | `docs/research/` |

Four files stay at their recorded paths under `docs/superpowers/research/`:

- `2026-08-18-source-skill-lineage-and-drift.md`
- `2026-09-17-github-development-relation-qualification.md`
- `2026-09-17-mergecraft-relation-command-qualification.md`
- `2026-09-17-mergecraft-relation-publication-qualification.md`

The three relation-qualification records stay where current links reach them.
The lineage report stays because the historical lineage validator and its test
fixture, both pinned by content hash, name that path.

The Task Witness specifications also remain under `docs/superpowers/specs/`.

The source at commit
[`504050037bd7fce1b3a8055ba1d406732301670b`](https://github.com/nisavid/provingkit/commit/504050037bd7fce1b3a8055ba1d406732301670b)
contains all 506 moved files (7,022,765 bytes) at their recorded paths,
including the evidence subtrees. The [original research tree](https://github.com/nisavid/provingkit/tree/504050037bd7fce1b3a8055ba1d406732301670b/docs/superpowers/research)
retains the directory context in which relative links and captured paths were
written. Follow that immutable tree when tracing an old relative link;
the mapping above locates the same file in the current checkout.

Captured scripts, manifests, old lineage fixtures, and Task Witness source-shape
records retain their original paths and identities. Relocation does not make
those historical records current qualification or authorize replaying their
commands. Commit-pinned links, source attribution, and license evidence remain
part of their original context.
