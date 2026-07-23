# Evidence Graph UI Query Pipeline Gap Analysis

## 1. Context: What Happened

### Source Ingestion
We ingested Alex Hormozi's *$100M Offers* YouTube audiobook (4h23m transcript) into a Strategy Intelligence library at `/Users/human/Documents/outreach_deck/strategy library 2`. The ingestion ran successfully through all 24 processing units (100%), extracting 79 knowledge objects across 19 assessed sections.

### Library State After Ingestion

| Artifact | Count |
|---|---|
| Knowledge objects | 79 (63 principles, 7 methods, 4 definitions, 3 frameworks, 1 metric, 1 tactic) |
| Section assessments | 19 (17 objects_found, 2 no_relevant_object) |
| Object relationships | 1 (example_of: Grand Slam Offer → Gym Launch story) |
| Thinker positions | 3 (Alex Hormozi, all supporting the framework) |
| Ontology terms | Upper ontology seeded (problem, mechanism, context, etc.) |
| Ontology mappings | Object-to-term mappings stored during proposal application |
| Embeddings | Conditional — stored only if sentence-transformers was installed during proposal apply |
| Library integrity | OK |

### The Evidence Graph Server
We launched the Evidence Graph HTTP server (bound to 127.0.0.1:52382) to visualize the library. The coverage view correctly showed 100% completion after a fix to propagate section-level assessments to leaf nodes.

### The Query Test
When typing a query into the browser search bar — e.g., `"what is a in value proposition mermaid sucides"` — the results returned all 79 objects scored by naive token overlap, with `lexical_preview 79` as the only signal type. No ontology traversal, no embedding similarity, no graph reranking was visible.

### The Discovery
Investigation revealed that the Evidence Graph HTTP server's `POST /api/query` handler calls `evidence_graph.py:query_preview()` — a deliberately lightweight lexical token-overlap function — instead of the full hybrid retrieval pipeline that exists elsewhere in the codebase.

---

## 2. Problem: Two Divergent Query Paths

The codebase has two completely independent query implementations that share zero code.

### Path A: Evidence Graph UI Search (the broken path)

```
User types in browser search bar
  → POST /api/query to HTTP server (127.0.0.1:52382)
  → evidence_graph_server.py line 332
     self.server.library_root, request
  → evidence_graph.py:query_preview()  (line 2103)
  → Naive lexical token overlap
```

**`query_preview()` algorithm** (evidence_graph.py:2103-2241):

1. Open read-only database connection
2. Fetch ALL knowledge_objects × current object_versions (all 79 objects)
3. For each object, concatenate `canonical_key`, `title`, `principle`, `mechanism`, `applicability`, `contraindications`, `summary`
4. Tokenize both query and object text into lowercase word tokens via `_tokens()` (regex on `[a-z0-9]+`)
5. Score = `|query_tokens ∩ object_tokens| / |query_tokens|`
6. If any token overlaps, the object passes; if zero overlap, it's excluded
7. Sort by (score descending, confidence descending, object_id ascending)
8. Return top `min(limit, 20)` results with signal type hardcoded to `"lexical_preview"`

**Critical flaws in `query_preview()`:**

| Flaw | Impact |
|---|---|
| No stop-word filtering | Words like `a`, `in`, `is`, `what`, `the` count as valid matches, causing all objects to pass when these appear in query |
| No minimum token threshold | An object matching 1 noise word out of 8 query tokens scores 0.125 and passes |
| No FTS5/BM25 | Uses naive set overlap instead of term-frequency × inverse-document-frequency ranking |
| No phrase detection | `"value proposition"` is split into independent tokens `value` + `proposition`; no positional awareness |
| No spelling correction | `sucides` (typo for `suicides`) matches zero objects but still passes on other noise tokens |
| No semantic similarity | `mermaid` has zero occurrence in any object text; a human knows this is irrelevant, but the system can't |
| Single signal type | Hardcodes `"lexical_preview"` — never calls `retrieve()` from the production pipeline |
| Loads all objects into memory | Scans every row; doesn't scale beyond ~hundreds of objects |

**Concrete example — `"what is a in value proposition mermaid sucides"`:**

| Token | Occurrence in library | Match count |
|---|---|---|
| `what` | Common in principle/summary text | ~50 objects |
| `is` | Ubiquitous | ~79 objects |
| `a` | Ubiquitous | ~79 objects |
| `in` | Ubiquitous | ~79 objects |
| `value` | Value Equation, pricing, perception objects | ~30 objects |
| `proposition` | Present in some objects' text | ~5 objects |
| `mermaid` | Zero occurrences | 0 objects |
| `sucides` | Zero occurrences (misspelled) | 0 objects |

Result: All 79 objects pass (each matches at least `is`, `a`, or `in`). Top-ranked are those that also contain `value` or `proposition`. The query `"value proposition"` should ideally return objects about value propositions, but noise words drown the signal.

### Path B: CLI/Production Query (the correct path — never called from browser)

```bash
strategy_cli.py query --request <(echo '{"query":"value proposition mermaid suicides"}')
  → strategy_library.py:query_contract_response()  (line 2808)
  → strategy_retrieval.py:retrieve()               (line 1147)
  → 9-stage hybrid retrieval pipeline
```

**`retrieve()` stages** (strategy_retrieval.py:1147-1326):

| # | Stage | Function | Line | What it does | Signals produced |
|---|---|---|---|---|---|
| 1 | Exact alias | `exact_alias_candidates()` | 1212 | Exact match on canonical_key, title, aliases | `"exact"` |
| 2 | Lexical | `lexical_candidates()` | 1216 | FTS5/BM25 full-text search with proper TF-IDF ranking | `"lexical"` |
| 3 | Ontology | `ontology_mapping_candidates()` | 1220-1225 | Match query tokens to ontology terms via `ontology_candidates()`, then join through `object_ontology_mappings` to find mapped objects | `"ontology"` |
| 4 | Vector | `vector_candidates()` | 1230-1232 | Embedding cosine similarity (skipped gracefully if sentence-transformers not installed) | `"vector"` |
| 5 | Fusion | `reciprocal_rank_fusion()` | 1238-1241 | Weighted RRF across all signal types | combined ranking |
| 6 | Filter | inline post-filter | 1244-1297 | `object_types`, `claim_types`, `min_confidence`, `thinker_ids`, `ontology_term_version_ids` | filtered |
| 7 | Graph rerank | `bounded_graph_rerank()` | 1302 | 2-hop adjacency via `object_relationships` with type-weighted propagation (example_of=+0.65, contradicts=-0.45) | `"graph"` boost |
| 8 | Diversity | `ontology_similarity()` + `mmr_select()` | 1319-1324 | Jaccard over ontology term sets, then MMR diversity reranking | diverse |
| 9 | Context | `pack_context()` | 1326 | Build compact object cards with evidence excerpts | final results |

### What Each Pipeline Would Return for `"value proposition mermaid suicides"`

| Pipeline | Top results | Signal diversity | Usability |
|---|---|---|---|
| `query_preview()` (current browser) | All 79 objects, ranked by token overlap, dominated by noise | Single: lexical_preview | Useless — no relevant ranking |
| `retrieve()` (production CLI) | ~5-15 objects ranked by BM25+ontology+graph signals, with `value proposition` terms dominating, `mermaid` and `sucides` contributing zero | Multiple: lexical, ontology, graph, exact | Useful — relevant objects at top |

---

## 3. Root Cause

The Evidence Graph HTTP server (`evidence_graph_server.py:332`) calls `query_preview()` from `evidence_graph.py` — a module that was designed as a **read-only projection layer** for graph visualization, not as a query engine. `query_preview()` was written to produce a quick, dependency-free preview for the visualization UI. It explicitly documents itself as *"Run a bounded lexical preview without persisting a retrieval trace"* (evidence_graph.py:2109).

The production retrieval pipeline lives in a completely separate module tree:

```
evidence_graph.py          ← visualization projections, no retrieval logic
evidence_graph_server.py   ← HTTP server, calls query_preview for /api/query
strategy_retrieval.py      ← 9-stage hybrid retrieval (never called from server)
strategy_library.py        ← query_contract_response orchestrator (never called from server)
strategy_ontology.py       ← ontology term matching with lexical + embedding fusion
strategy_graph_query.py    ← graph plan execution with 16 operation types
strategy_query_router.py   ← intent detection + graph plan generation
strategy_embeddings.py     ← embedding computation and storage
```

**These were never wired together.** The Evidence Graph server was built to serve the visualization UI, and the retrieval pipeline was built for the CLI/API. They are independent code paths that happen to operate on the same database schema but share no function calls for query execution.

---

## 4. What Exists in the Codebase But Is Unused from the Browser

| Feature | File | Available from CLI? | Available from browser? | Gap |
|---|---|---|---|---|
| FTS5/BM25 lexical search | `strategy_retrieval.py:1216` | ✅ | ❌ | Uses naive token overlap instead |
| Ontology term → object mapping | `strategy_retrieval.py:1220` | ✅ | ❌ | No ontology join at all |
| Embedding vector cosine similarity | `strategy_retrieval.py:1230` | ✅ (graceful skip if missing) | ❌ | No vector signal |
| Graph relationship reranking | `strategy_retrieval.py:1302` | ✅ | ❌ | No graph adjacency boost |
| Ontology hierarchy traversal | `strategy_graph_query.py` | ✅ (with graph_query field) | ❌ | No expand_ontology operation |
| Intent-based graph plan routing | `strategy_query_router.py` | ✅ (with graph_query field) | ❌ | No router call |
| MMR diversity selection | `strategy_retrieval.py:1320` | ✅ | ❌ | Returns duplicate-similar results |
| Temporal filtering | `strategy_retrieval.py:1314` | ✅ | ❌ | No temporal awareness |
| Evidence packing | `strategy_retrieval.py:1326` | ✅ | ❌ | Returns raw object IDs without evidence |

---

## 5. Solution: Wire the Full Pipeline to the Evidence Graph UI

### Approach

Replace the `query_preview()` call in `evidence_graph_server.py` with a call to the production retrieval pipeline, then map the result into the projection format the frontend already expects.

### Server Change

In `evidence_graph_server.py`, the `do_POST` handler at line 332 currently does:

```python
run_id, trace, payload = query_preview(self.server.library_root, request)
self.server.remember_trace(run_id, trace)
```

This needs to become roughly:

```python
# Import production retrieval
from strategy_library import query_contract_response

# Build the request in the format query_contract_response expects
retrieval_request = {
    "contract_version": "5.0",
    "query": request["query"],
    "limit": request.get("limit", 10),
    "trace_mode": "ephemeral",
    # Optional: add graph_query for full graph execution
    # "graph_query": {"intents": [...], "subjects": {...}}
}

# Call full pipeline
response = query_contract_response(
    self.server.library_root,
    retrieval_request,
)

# Map response into projection format
payload = _retrieval_response_to_projection(response)
run_id = response.get("trace", {}).get("retrieval_run_id", "")
trace = response.get("trace", {})
```

### Response Mapping

`query_contract_response()` returns a rich dict with `results`, `ranking`, `trace`, `context_pack`, `graph_result`. The Evidence Graph frontend expects a projection with `nodes`, `edges`, `rail`, `metrics`. A mapping function needs to:

1. Convert `result["objects"]` into projection `nodes` (one node per knowledge object with label, summary, confidence, badges)
2. Convert `trace["paths"]` or `graph_result["final_result"]` into projection `edges`
3. Aggregate signal types into `rail` mode `"retrieval"` with signal counts
4. Include `graph_query` from the response in `metrics` for the frontend's existing `renderGraphQuerySummary` handler

The frontend already has a `renderProjection` dispatch for `focus.kind === "retrieval"` (app.js line 396-406, renderers.js line 505-517) — so if the focus kind is `"retrieval"`, the graph view renders with node/edge layout and displays graph query paths. This means the rendering infrastructure is already in place; the only gap is that `query_preview()` never sets the response up to trigger this rendering path properly.

### Frontend Changes (Minimal)

The frontend at `renderers.js:418-503` and `renderers.js:306-411` already renders retrieval results as graph nodes and edges. The key issue is that `query_preview()` returns results as simple candidates without:
- Node labels that show object titles instead of version IDs
- Relationship edges between retrieved objects
- Evidence items attached to nodes

If the server returns properly structured projection data, the existing frontend should render it correctly without modification.

### Graceful Degradation

If `sentence-transformers` is not installed:
- `vector_candidates()` returns `[]` (no error)
- `ontology_candidates()` skips embedding fusion, runs lexical-only
- The other 7 stages still execute normally
- No code change needed — this is already handled in `strategy_retrieval.py:28-39`

### What Remains Unchanged

- The library database — no schema changes needed
- The ingestion pipeline — no re-ingestion needed
- The Evidence Graph coverage/graph/timeline views — no changes needed
- The CLI `strategy_cli.py query` path — no changes needed

---

## 6. Verification

After the change, the following should produce meaningfully different results:

| Query | Expected result |
|---|---|
| `"value proposition"` | Objects about value equation, pricing, perception, ranked by BM25 |
| `"starving crowd"` | Objects about market selection, starving crowd indicators |
| `"grand slam offer"` | Grand Slam Offer framework object, related principles, with graph edges |
| `"mermaid"` | No relevant objects (correctly empty or near-empty) |
| `"sucides"` | No relevant objects (spelling mismatch → no results via exact/lexical/ontology) |

The library overview should continue to show the same source coverage. The graph views should remain unchanged. Only `POST /api/query` responses change.

---

## 7. Files to Modify

| File | Change |
|---|---|
| `scripts/evidence_graph_server.py` | Replace `query_preview()` call with `query_contract_response()` or `retrieve()` + response mapping |
| `scripts/evidence_graph_server.py` | Add import for `query_contract_response` from `strategy_library` or `retrieve` from `strategy_retrieval` |
| (maybe) `scripts/evidence_graph_server.py` | Add `_retrieval_response_to_projection()` mapping function |
| (maybe) `scripts/evidence_graph.py` | No changes needed — `query_preview()` remains usable for other callers |
