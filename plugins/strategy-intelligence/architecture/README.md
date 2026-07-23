# Strategy Intelligence Architecture

This folder preserves maintenance decisions. It is not a runtime skill,
reference, hook, or prompt input.

## Protected invariants

1. Canonical `semantic_html`, its deterministic evidence-text projection,
   and approved assets are durable; every semantic structure is rebuildable.
2. SQLite is the only canonical operational writer.
3. Exact evidence anchors remain resolvable to immutable source revisions.
4. LLM output is a proposal; deterministic validation and transactions create
   canonical records.
5. Structural work units are scheduling boundaries, never canonical knowledge
   chunks.
6. Ontology is versioned, open-world, many-to-many, and retrieval-gated.
7. Valid time is used only when evidence supports it; recorded time is always
   preserved for accepted semantic records.
8. Repeated mentions attach evidence to rich canonical objects instead of
   producing node-per-mention graphs.
9. Major versions may rebuild derived storage without compatibility code.
10. The Evidence Graph is visual-first, bounded, local, and evidence-resolving.
11. Relationship names and behavior come from one versioned registry; every
    ordered relation pair has one explicit outcome.
12. Paths, inverse views, and derived relations remain attributable read-time
    results and are never silently committed as direct canonical facts.
13. Required regression verification is deterministic and makes no model,
    embedding, API, or network calls.
14. Markdown and plain-text inputs normalize deterministically into canonical
    semantic HTML; arbitrary raw HTML is rejected, and models receive only
    bounded readable text.
15. Proposal and Strategy Query contracts are the only runtime authorities.
    Traversal is registry-governed, budget-bounded, evidence-resolving, and
    explicit about truncation or abstention.

## Decision index

- [ADR-0001](decisions/ADR-0001-canonical-sources-derived-context.md) —
  canonical sources and rebuildable context; partially superseded by ADR-0006
- [ADR-0002](decisions/ADR-0002-deterministic-semantic-boundary.md) — deterministic versus semantic responsibilities
- [ADR-0003](decisions/ADR-0003-dense-object-graph.md) — dense object graph and growth controls
- [ADR-0004](decisions/ADR-0004-selective-bitemporal-thinker-evolution.md) — selective bitemporality and thinker evolution
- [ADR-0005](decisions/ADR-0005-evidence-graph-interaction-model.md) — one visual-first Evidence Graph
- [ADR-0006](decisions/ADR-0006-canonical-semantic-html.md) — canonical
  semantic HTML and deterministic evidence text; partially supersedes ADR-0001
- [ADR-0007](decisions/ADR-0007-executable-semantic-contracts.md) — executable semantic contracts and bounded graph reasoning
- [ADR-0008](decisions/ADR-0008-embedding-retrieval.md) — embedding retrieval, hybrid signals, and deterministic boundary

## Upgrade checklist

Before a V5 or later redesign:

1. Read every accepted ADR that affects the proposed change.
2. Preserve the canonical source bundle and reviewed curation export.
3. Add a new ADR that supersedes an old decision; do not rewrite accepted ADRs.
4. Rebuild from source into a fresh database and compare HTML and evidence-text
   hashes, anchor and fragment resolution, ingestion coverage, retrieval
   metrics, relation-pair behavior, and visual audit tasks.
5. Verify exact local HTML-fragment navigation, registered assets, labeled
   noncommitted derived paths, and zero-model/network required tests.
6. Swap derived storage only after validation and retain a rollback artifact.

Runtime `SKILL.md` files must not link to this folder. The plugin must not ship
an `AGENTS.md` or a hook that injects this archive.
