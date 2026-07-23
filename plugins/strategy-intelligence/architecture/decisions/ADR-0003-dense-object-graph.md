# ADR-0003: Dense canonical objects, bounded graph

## Status and date

Accepted — 2026-07-19

## Context

Node-per-mention and atomic-triplet models grow explosively, lose framework
context, and produce unreadable graphs.

## Decision and protected invariants

The semantic graph contains rich versioned knowledge objects, governed ontology
terms, and evidence-backed assertion or relationship instances. Repeated
mentions add evidence. Aliases and literal fields remain attributes or index
text. Similarity and transitive closure are computed on demand, not stored as
canonical edges. Retrieval and visualization use typed, bounded local
projections.

## Alternatives considered

- One node for every noun phrase or paragraph.
- Materialized all-pairs similarity.
- Generic subject-predicate-object decomposition of every statement.

## Consequences and accepted trade-offs

Objects require stronger identity resolution, but the graph stays meaningful,
portable, and auditable. Graph-only candidates cannot bypass direct relevance.

## Affected surfaces

Canonical identity, ontology mappings, assertions, retrieval expansion,
neighbor budgets, hub controls, exports, and Evidence Graph rendering.

## Measurement and revisit triggers

Revisit relation budgets only after labeled retrieval and graph-size metrics
show a missed category that cannot be solved by on-demand projection.

## Supersession

- supersedes: none
- superseded_by: none
