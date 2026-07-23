# ADR-0007: Executable semantic contracts and bounded graph reasoning

## Status and date

Accepted — 2026-07-19

## Context

V3 relation names, proposal shapes, validation behavior, and graph assumptions
were repeated across schemas and runtime modules. Distributed definitions could
drift, while bidirectional traversal could silently imply semantics that were
never asserted. Robust graph reasoning requires explicit behavior for every
relation and every ordered relation pair, without promoting paths into facts.

## Decision and protected invariants

V4 uses executable, versioned authorities for proposal/query constants,
validation issues, and relationship semantics. Proposal schemas are generated
from or drift-checked against those authorities. Semantic model output remains
an untrusted proposal; deterministic validation and an atomic transaction decide
what becomes canonical.

`scripts/strategy_relation_semantics.py` governs all object, ontology, and
object-to-ontology relations. Every entry explicitly records its domains,
direction, inverse or symmetric view, logical transitivity, query reachability,
self-link and release policies, evidence and claim requirements, conflicts,
composition policy, and retirement/version policy. Relation names are qualified
by family because `related_to` exists in more than one family.

The registry generates a complete ordered-pair matrix. Each cell is explicitly
`derive`, `path_only`, `incompatible`, or `unsupported`. Derived and inverse
relationships are immutable read-time views carrying a rule ID and supporting
canonical edge IDs; they are never inserted as canonical relationship rows.
Logical transitivity and bounded reachability remain distinct.

Graph execution accepts only a validated closed plan over registered relations
and canonical identifiers. It enforces direction, evidence requirements,
release/version and retirement boundaries, deterministic ordering, cycle
protection, and explicit hop/node/edge/path budgets. A path supports retrieval
and explanation but is not proof of a new direct predicate. Query routing is
deterministic first; an optional classifier may only fill the closed plan and
cannot emit SQL or bypass budgets.

Validation returns stable, deterministically ordered issue reports and preserves
fail-closed exception boundaries for canonical mutation. Required regression
tests make no model, embedding, API, or network calls.

## Alternatives considered

- Continue maintaining enums and graph rules independently in each module.
- Treat all relations as bidirectional and composable during retrieval.
- Materialize inverse edges and transitive closure in canonical tables.
- Permit unconstrained model-generated SQL or graph traversal.
- Require model-backed semantic evaluation for ordinary regression testing.

## Consequences and accepted trade-offs

Adding or changing a relation requires one registry edit plus generated/static
contract checks. Conservative unsupported outcomes may abstain where a richer
future rule could answer, but they prevent silent semantic expansion. Read-time
derivation costs bounded computation and must return provenance. Graph plans and
validation reports add explicit structure while making behavior replicable,
auditable, and token-free to test.

## Affected surfaces

Proposal schemas and runtime, object and ontology writers, retrieval scoring,
derived relationship views, graph query execution, query routing, Strategy
Query, validation APIs, CLI behavior, Evidence Graph paths, skills, fixtures,
and zero-token regression tests.

## Measurement and revisit triggers

Track registry/schema drift, ordered-pair coverage, path validity, evidence
resolution, abstention reasons, traversal budget exhaustion, deterministic
reruns, and test runtime. Expand a composition rule only after labeled examples
show retrieval benefit without unsupported conclusions.

## Supersession

- supersedes: none
- superseded_by: none
