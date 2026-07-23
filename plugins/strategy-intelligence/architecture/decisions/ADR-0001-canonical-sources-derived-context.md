# ADR-0001: Canonical sources, rebuildable context

## Status and date

Accepted — 2026-07-19

## Context

Future context models must be free to change without downloading, converting,
or manually reconstructing the corpus again.

## Decision and protected invariants

Canonical normalized Markdown, approved assets, metadata, identifiers, and
hashes are durable. SQLite semantic tables, indexes, ontology mappings,
embeddings, graph projections, and visual layouts are derived and rebuildable.
The exact Markdown exists both as a tangible file and transactionally in the
database with matching SHA-256.

## Alternatives considered

- Preserve every historical derived schema through migrations.
- Make a graph database canonical.
- Make human-authored Obsidian pages the only canonical representation.

## Consequences and accepted trade-offs

Major upgrades deliberately reprocess canonical sources. This costs semantic
inference again, but avoids compatibility debt and preserves innovation.
Reviewed curation is exported separately so human judgment is not discarded.

## Affected surfaces

Source archive, schema initialization, validation, rebuild, exports, ingestion
skills, and all evidence-resolution tests.

## Measurement and revisit triggers

Revisit only if rebuild cost or archive duplication becomes material at
measured corpus scale without sacrificing portability or exact provenance.

## Supersession

- supersedes: none
- superseded_by: none
