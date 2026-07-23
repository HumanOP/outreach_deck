# ADR-0002: Deterministic and semantic boundary

## Status and date

Accepted — 2026-07-19

## Context

Long books and transcripts cannot be processed reliably or economically by
repeatedly asking a model to rediscover file structure, state, and validation.

## Decision and protected invariants

Scripts own conversion, hashing, hierarchy, anchors, scheduling, leasing,
validation, transactions, indexes, scoring, traces, exports, and coverage.
Models make one schema-bound semantic proposal per structural work unit, with
optional compact adjudication only for ambiguous or high-impact decisions.
Models never write canonical tables directly.

## Alternatives considered

- Multiple full-source LLM passes.
- Free-form model-authored database writes.
- Fixed-size chunks as canonical knowledge.

## Consequences and accepted trade-offs

The semantic pipeline requires explicit proposal schemas and deterministic
validators. Retry and resume costs are bounded to failed work units, and every
accepted result remains auditable.

## Affected surfaces

Processing ledger, proposal batches, proposal application, skills, prompt
versions, content-addressed cache, and ingestion observability.

## Measurement and revisit triggers

Revisit work-unit sizing when measured context loss or token overhead exceeds
the benefit of bounded deterministic scheduling.

## Supersession

- supersedes: none
- superseded_by: none
