---
name: build-strategy-library
description: Build or extend a Strategy Intelligence library from local files or folders through automatic conversion, durable source archiving, resumable structural processing, one-read semantic proposals, deterministic validation, canonical resolution, ontology mapping, dated thinker positions, and coverage verification.
---

# Build Strategy Library

Read `<plugin-root>/references/evidence-policy.md`. The minimum request is a
source path, source folder, or YouTube URL. Conversion, discovery, ingestion,
deconstruction, consolidation, and verification are one internal workflow; do
not make the user name the stages or supply metadata the scripts can observe.

Resolve the library root from the explicit request or
`STRATEGY_INTELLIGENCE_ROOT`. Use one root containing only
`strategy-library.sqlite3`, recoverable `library.json`, and `sources/`.
Pass that root to every stateful command as `--library-root <library-root>`.

## Automatic workflow

1. Initialize the library and discover the input. Route EPUB and YouTube
   sources through their deterministic converters. Normalize Markdown and text
   deterministically into `semantic_html`; reject arbitrary supplied HTML
   rather than trusting publisher or web markup.
   Never put EPUB XML, subtitle sidecars, metadata JSON, or a whole unbounded
   book into model context.
2. Run `ingest-auto` for each source. It archives canonical semantic HTML and
   registered assets, records stable identifiers and file observations, creates
   a DOM-backed hierarchy and exact element/range anchors, and schedules the
   current revision. Unchanged content is idempotent. A changed file or
   registered asset creates a revision without relying on its title.
3. For each queued run, repeatedly call `lease-unit`. It returns exactly one
   contextual work unit with source dates, ancestor headings, and reading-order
   anchors. Read that bounded text unit semantically once. Never send the raw
   canonical HTML document to the model.
4. Emit one compact proposal response covering every relevant framework,
   principle, mechanism, tactic, example, anti-example, limitation,
   qualification, relationship, ontology mapping, temporal assertion, and
   attributed thinker position. Cite exact anchor IDs and verbatim excerpts.
   Use the authoritative proposal envelope and
   `no_relevant_object` when appropriate.
5. Call `stage-proposals`. Deterministic code verifies proposal shape, evidence
   scope and quotation, types, temporal values, identity candidates, and hashes.
   An LLM never writes canonical tables directly.
6. If validation succeeds and identity is unambiguous, call
   `apply-proposals`; the accepted change set commits atomically. Then call
   `complete-unit --assessment-status objects_found`. If no object exists,
   complete it as `no_relevant_object`. Record unresolved semantic or identity
   ambiguity with `fail-unit --ambiguous`; do not guess.
7. Continue until `run-status` shows every required structural leaf has a
   terminal assessment, every accepted proposal is applied, and no failed or
   ambiguous unit remains.
8. Rebuild the search projection, run representative authoritative Strategy
   Query requests, then run `validate` and `status`. Returned evidence must
   open an exact local HTML fragment. Graph traversal stays registry-governed
   and budget-bounded; direct edges and noncommitted derived paths remain
   labeled.
9. Before a major schema change or portable handoff, run
   `export-source-bundle`. Its manifest verifies canonical HTML, deterministic
   text, revision, structure, anchor, and registered-asset hashes. Use `rebuild`
   with either the live library or that exported bundle; clean rebuilds must
   reproduce the same revision, structural-node, anchor, run, and work-unit IDs
   and the same corpus fingerprints.

Use multiple agents only for non-overlapping sources or processing units. The
leader owns cross-source canonical identity, contradictions, and completion.
Retries lease only failed work; cached unchanged units are not reread.

Do not delete an input unless the user authorized
`--delete-source-after-ingest`. Canonical semantic HTML remains durable even after
temporary EPUB, VTT, and provider metadata files are removed.

Return the library root, source/revision counts, coverage states, accepted and
ambiguous proposal counts, new/reused/versioned object counts, dated thinker
positions, unresolved contradictions, and validation result.
