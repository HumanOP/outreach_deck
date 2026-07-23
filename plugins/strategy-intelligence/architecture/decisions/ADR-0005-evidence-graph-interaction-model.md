# ADR-0005: One visual-first Evidence Graph

## Status and date

Accepted — 2026-07-19

## Context

Users need to see whether ingestion was complete and correct, how knowledge is
connected, and why context was retrieved without reading database rows or four
separate dashboards.

## Decision and protected invariants

Provide one local read-only workspace with library, source, object, thinker, and
retrieval focus states. The default canvas uses progress geometry, hierarchy,
shape, pattern, position, and bounded local graphs. Full text, excerpts, and
diagnostics appear only on demand in the inspector. The whole graph is never
rendered by default, and color is never the sole status carrier.

## Alternatives considered

- Multiple text-heavy dashboards.
- A default force-directed graph of the complete library.
- Neo4j Bloom as the mandatory operational interface.

## Consequences and accepted trade-offs

The system owns purpose-built local projections and accessibility behavior.
This yields a clearer audit experience but requires explicit interaction tests
and stable layout keys.

## Affected surfaces

Observer server, read model, local UI, source coverage, thinker timelines,
retrieval traces, accessibility, and performance tests.

## Measurement and revisit triggers

Revisit rendering technology if bounded projections cannot meet the reference
latency, frame-rate, accessibility, or 500-visible-node cap.

## Supersession

- supersedes: none
- superseded_by: none
