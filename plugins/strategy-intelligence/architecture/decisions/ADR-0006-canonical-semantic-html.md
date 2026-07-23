# ADR-0006: Canonical semantic HTML and deterministic evidence text

## Status and date

Accepted — 2026-07-19

## Context

Canonical Markdown preserved readable text, but it could not represent EPUB
structure, internal links, complex tables, figures, footnotes, or exact
element-level navigation without format-specific conventions. Keeping Markdown
and HTML as equal canonical formats would make evidence resolution and rebuilds
format-dependent. Treating raw publisher HTML as canonical would retain unsafe
or nondeterministic markup.

## Decision and protected invariants

Every supported source is normalized deterministically into the restricted
`semantic_html` profile. The canonical artifact is standalone semantic HTML
with stable element IDs, safe relative assets, functional attributes, and no
scripts, presentation markup, event handlers, or unsafe URL schemes.

The system also derives a deterministic reading-order text projection from the
HTML. Exact excerpts and text offsets resolve against that projection; source
navigation additionally resolves to the immutable source revision and stable
HTML element fragment. Models receive bounded readable text, never the complete
HTML document.

Canonical serialization is deterministic: UTF-8, LF line endings, normalized
whitespace, stable attribute ordering, stable IDs, and explicit escaping.
Markdown and plain-text inputs normalize to the same HTML profile. Arbitrary web
HTML is rejected unless a dedicated converter normalizes and validates it.
Internal EPUB links are rewritten to stable fragments before the EPUB may be
deleted. Registered assets are hashed and validated with the source revision.

The HTML document and its deterministic text projection are durable and
hash-verifiable. Semantic objects, anchors, mappings, indexes, and graph views
remain rebuildable.

## Alternatives considered

- Keep Markdown as the canonical source and add ad hoc link conventions.
- Preserve both Markdown and HTML as canonical formats.
- Store raw publisher or webpage HTML without normalization.
- Store only HTML and calculate evidence locations against raw markup bytes.

## Consequences and accepted trade-offs

Converters and ingestion share one stricter HTML serializer, validator, and
text-projection engine. Source archives become more expressive and navigable,
but canonical-format changes require a clean V4 rebuild. Two hashes are
maintained—canonical HTML and deterministic evidence text—to prove both source
durability and excerpt stability. Knowledge-object Markdown export remains an
optional derived view and is not a second canonical source format.

## Affected surfaces

EPUB and YouTube extractors, source routing, canonical source storage, schema
initialization, structural parsing, anchors, ingestion units, proposal evidence,
retrieval responses, rebuild/export, Evidence Graph source resolution, Strategy
Query, Company Outreach integration, skills, fixtures, and regression tests.

## Measurement and revisit triggers

Measure deterministic second-run hashes, invalid-markup rejection, internal-link
resolution, asset integrity, excerpt resolution, rebuild equivalence, and model
input size. Revisit the profile only when a measured source class cannot be
represented without losing decision-relevant semantics.

## Supersession

- supersedes: ADR-0001 canonical-serialization portion only
- superseded_by: none
