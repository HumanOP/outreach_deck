# ADR-0008: Embedding retrieval V5 — hybrid signals and deterministic boundary

## Status and date

Accepted — 2025-07-25

## Context

V4 retrieval used three lexical signals (exact alias, BM25, ontology Jaccard).
Gap analysis identified four capabilities missing from the encyclopedia model:
vector recall (Gap 1), ontology embedding matching (Gap 3), identity
deduplication (Gap 5), and temporal retrieval (Gap 4). All must comply with the
deterministic boundary: no model call at query time changes what is canonical.

## Decision and protected invariants

### Core architectural decision

The encyclopedia model remains the foundation. Embeddings add a thin adaptive
layer for recall and classification. They never violate the deterministic
boundary: vectors are precomputed at write time and read at query time. No
online inference, no feedback loops, no self-modifying retrieval.

### Three Problem Types typology

| Gap | Problem type | Mentality |
|-----|-------------|-----------|
| Gap 1 (Vector retrieval) | RECALL | Cast a wider net |
| Gap 3 (Ontology embedding) | CLASSIFICATION | Disambiguate meaning |
| Gap 5 (Identity resolution) | DEDUPLICATION | Prevent redundancy |

Shared infrastructure (`strategy_embeddings.py`), different mentality per gap.

### Model selection rationale

- **BGE-M3 primary** (568M params, 1024d, 8192 context): multi-functionality
  (dense + sparse + multi-vector), future-proof for scale growth.
- **MiniLM for ontology terms** (22M params, 384d): lightweight, sufficient for
  short label+definition text.
- **Why not late interaction (ColBERT)**: library scale too small (< 1000
  objects) for ColBERT's advantage to manifest; storage overhead unjustified.
- **Why not sparse learned**: FTS5 already covers lexical; adding SPLADE
  duplicates existing signal without new information.

### LES + Definition sweet spot

Sousa 2025 finding: Label-Extension-Strategy (LES) outperforms ESQ/SE for small
ontologies. Extension: embed `label + definition + aliases` for disambiguation
beyond bare labels.

### Canonical fingerprint weights

`1.0×embed(title) + 0.5×embed(principle) + 0.3×embed(ontology_labels)`

Rationale: title = highest identity information density; principle = mechanism
(vocabulary-dependent); ontology = coarse categorical anchor.

### RRF for ontology fusion

Ranks not raw scores. Robust to scale differences between Jaccard (sparse,
0–1 with many zeros) and cosine (dense, baseline ~0.3 for unrelated). Weights:
lexical 1.0, embedding 1.2.

### Deterministic Boundary Compliance

| Operation | When | Model needed | Deterministic |
|-----------|------|-------------|---------------|
| Object embedding compute | Ingestion (write) | Yes | Yes (pinned model) |
| Term embedding compute | Release creation (write) | Yes | Yes (pinned model) |
| Vector retrieval | Query (read) | Yes (encode query) | Yes (frozen vectors) |
| Ontology embedding match | Query (read) | Yes (encode query) | Yes (frozen vectors) |
| TF-IDF pre-filter | Ingestion (write) | No | Yes (pure Python) |
| Embedding confirmation | Ingestion (write) | Yes | Yes (pinned model) |
| Temporal post-filter | Query (read) | No | Yes (SQL + arithmetic) |
| RRF fusion | Query (read) | No | Yes (arithmetic) |

### Enhanced Pipeline Architecture

- **Ingestion time**: compute object embedding → store in `object_embeddings`
- **Release time**: compute term embeddings → store in `ontology_term_embeddings`
- **Retrieval time**: load frozen vectors → cosine top-k → RRF fusion → temporal filter

### Temporal two-layer architecture

- **Layer 1** (LLM): extracts temporal intent from natural language into
  structured `temporal_mode` + `temporal_anchor` fields (via skill file guidance).
- **Layer 2** (Pipeline): executes deterministic SQL/arithmetic post-filter.
  Regex fallback for direct API calls without LLM structuring.

### Model version pinning

Pin to HuggingFace commit hash via `revision=`. Store `"model_id@revision"` in
DB `embedding_model` field. Mixed-revision library is valid; retrieval filters
by active model string. Re-embedding is a maintenance command, not automatic.

### Graceful degradation

Missing model = missing signal (never crash). Without embeddings: identical to
V4 behavior (3-signal RRF, lexical ontology). Model corrupted → same as not
installed. `_EMBEDDINGS_AVAILABLE = False` → all functions return None/[].

## References

- Sousa 2025: LES outperforms ESQ/SE for small ontologies
- T-GRAG (ACM MM 2025): temporal-aware retrieval
- Hu 2025 (OM Workshop): ontology matching with embeddings
- BGE-M3: BAAI/bge-m3 multi-functionality model
- OntoDup: ontology-based duplicate detection

## Alternatives considered

- **ColBERT / late interaction**: rejected — library scale too small for
  advantage; storage overhead unjustified at < 1000 objects.
- **SPLADE / sparse learned**: rejected — FTS5 already covers lexical signal;
  adding sparse learned duplicates without new information.
- **Online embedding at query time**: rejected — violates deterministic boundary;
  precomputed vectors are the correct pattern.
- **Separate vector DB (FAISS, Qdrant)**: rejected — SQLite blob storage
  sufficient at current scale; no new infrastructure dependency.

## Consequences and accepted trade-offs

- Embedding computation adds latency to ingestion (acceptable: write-time cost).
- Model pinning means re-embedding is required for model upgrades (acceptable:
  maintenance command, not automatic).
- TF-IDF pre-filter is O(n) over all objects (acceptable: < 1000 objects).
- Without sentence-transformers installed, system degrades to V4 behavior
  (acceptable: graceful, never crashes).

## Affected surfaces

- `scripts/strategy_embeddings.py` (new shared module)
- `scripts/strategy_retrieval.py` (vector signal, temporal post-filter, timing)
- `scripts/strategy_ontology.py` (embedding matching, embed_ontology_terms)
- `scripts/strategy_proposals.py` (identity resolution, embedding at ingestion)
- `scripts/strategy_schema.py` (V5 schema, ontology_term_embeddings table)
- `schemas/strategy-query.schema.json` (temporal_mode, temporal_anchor)
- `skills/retrieve-strategy-patterns/SKILL.md` (temporal guidance)

## Measurement and revisit triggers

- RRF weight calibration: after 50+ debugging-mode traces with vector signal.
- Formal timing benchmarks: when timing data reveals a bottleneck.
- Object re-mapping: 50+ objects AND 2+ ontology releases with term changes.
- Scale review: if library exceeds 1000 objects (consider FAISS/ANN).

## Supersession

- supersedes: none
- superseded_by: none
