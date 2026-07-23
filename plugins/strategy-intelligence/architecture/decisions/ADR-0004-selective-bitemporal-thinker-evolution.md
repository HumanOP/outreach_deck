# ADR-0004: Selective bitemporality and thinker evolution

## Status and date

Accepted — 2026-07-19

## Context

A thinker may discuss one concept across many years. Publication time,
expression time, real-world validity, and library recording time answer
different questions.

## Decision and protected invariants

Every accepted semantic version preserves recorded time. Sources preserve
publication and event time separately with precision, confidence, and origin.
Thinker positions preserve observed time; observed time is never silently
treated as valid-from. Valid intervals are optional, half-open, evidence-backed,
and limited to knowledge whose real-world applicability genuinely changes.
Silence never means abandonment and contradiction never auto-invalidates.

## Alternatives considered

- One undated thinker profile.
- Treat publication time as all temporal meanings.
- Automatically invalidate old statements when newer text conflicts.
- Force valid-time intervals onto every framework.

## Consequences and accepted trade-offs

The model stores more temporal qualifiers and may leave time unknown. This is
preferable to invented chronology. Evolution links require evidence from both
positions.

## Affected surfaces

Source revisions, assertions, thinker positions, evolution relations, temporal
filters, query traces, timelines, and temporal validation.

## Measurement and revisit triggers

Expose public point-in-time queries only after golden temporal cases prove the
valid-time semantics and reviewer agreement.

## Supersession

- supersedes: none
- superseded_by: none
