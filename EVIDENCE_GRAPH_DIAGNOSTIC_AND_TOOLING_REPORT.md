# Evidence Graph: UI, Pipeline, Retrieval, and Tooling Diagnostic

**Purpose:** image-free handoff for an LLM or engineering team. This report describes what the current Evidence Graph UI is doing, why the observed behaviour is misleading, what has and has not been persisted by the ingestion pipeline, and which external product patterns are useful.

**Assessment date:** 2026-07-23  
**Source inspected:** the current Evidence Graph screenshots, UI/server/retrieval code, and the local strategy-library SQLite database.

## How to read this report

This document is designed to stand alone for a reader that cannot inspect the screenshots or run the code.

- **Observed UI behaviour** means a visible screen state from the supplied screenshots.
- **Confirmed** means it was verified in the local SQLite database or the current source code.
- **High-confidence inference** means it follows directly from the verified code path and persisted run history, but the system did not retain a dedicated runtime event proving it at the moment of ingestion.
- **Unknown** means the evidence does not support a conclusion. Do not replace an unknown with a plausible story.

The two root-cause sections have different scopes:

1. **“RCA: did ontology and BGE embedding stages actually run?”** explains the ingestion/semantic-pipeline outcome.
2. **“Root causes: UI, visualisation, and retrieval”** explains why that data state produces the broken or misleading product experience.

## Executive verdict

The product has made real progress on **structural ingestion and object extraction**: the single source is fully segmented, and 79 extracted objects have evidence attached to them. It has **not yet produced a usable semantic evidence graph or reliable retrieval experience**.

The current Concepts screen is therefore mostly an inventory of extracted objects rendered as circles. It is not yet the interactive, meaningfully connected graph canvas that the product vision calls for. The retrieval result for the unrelated question, “What is suicide?”, is not evidence that the graph made a meaningful connection; it is a lexical/BM25 fallback-like result being presented as if it were semantically relevant.

The immediate priority is not to replace the whole system or polish the canvas. It is to restore the data and ranking invariants that make a graph trustworthy:

1. Persist ontology mappings, embeddings, and materially useful typed relationships.
2. Prevent unsupported lexical results from being presented as relevant answers.
3. Make every displayed metric and confidence label state exactly what it measures.
4. Make the UI distinguish source exploration from query-result investigation.

## What was observed in the current UI

### Library state

- The library has one source, shown as complete.
- It reports 79 concepts and a source-level warm-up message stating that cross-source connections require another source.
- This is an acceptable early-library state, but the completion language can be misread as semantic completeness. Here it means structural ingestion is complete.
- Some count metrics render as percentages. For example, a source count of `1` appears as `100%`. This is a presentation bug, not a meaningful quality metric.

### Source Overview

- The selected source shows 79 concepts and 100% ingestion coverage.
- The main panel says: “No overview data is available for this source.”
- This is a confirmed UI/API contract mismatch, not an absence of source data. The server returns source metrics and clusters, while the renderer looks for an `overview` property that the response does not contain.

### Concepts screen

- The screen renders roughly 79 circular concept nodes.
- Most nodes overlap, labels are truncated or collide, and almost no connections are visible.
- The graph is not a real navigable canvas: there is no pan, zoom, node dragging, lasso/box selection, or semantic focus/expand behaviour.
- Selecting a node opens an evidence inspector. That inspector is a working and valuable part of the experience: it exposes source excerpts and object evidence.
- Selecting the visible relationship shows `example_of`, direction `forward`, and provenance `direct`. That is useful metadata, but it reveals the much larger issue below: the persisted library contains only one relationship.

### Structure screen

- The source hierarchy and section/block breakdown render successfully.
- This is a structural/audit view, not a concept graph. It proves segmentation and hierarchy are available.
- It should remain a separate view; it should not be used as proof that semantic relationships or retrieval are working.

### Evidence screen

- The Evidence tab also shows “No overview data is available for this source.”
- It keeps stale relationship details in the inspector even though the main content is empty.
- This is both a view-routing/data-shape problem and a state-reset problem.

### Query/retrieval screen

- A query, “What is suicide?”, returned business/offer concepts such as “Price to Value Discrepancy.”
- The UI shows 50 candidates, 40 excluded, 10 selected, 50 signals, and **0 paths**.
- The selected concept shows `95% confidence`, but that confidence is for extraction/evidence association, not for the concept’s relevance to the user’s query.
- The source tabs remain visible. Once a query is submitted, they are either inert or semantically wrong for the new state. A retrieval result requires its own result-oriented navigation, not source-level Overview/Concepts/Structure/Evidence tabs.

## Confirmed persisted data state

The following was verified in the local SQLite library, not inferred from screenshots.

| Persisted artifact | Count/status | Interpretation |
| --- | ---: | --- |
| Canonical knowledge objects | 79 | Object/concept extraction ran and persisted output. |
| Object versions | 79 | Extracted objects have versioned records. |
| Evidence records | 127 | Objects are linked to source evidence. |
| Search documents | 79 | Lexical search corpus exists. |
| Typed object relationships | 1 | The semantic relationship graph is effectively empty. |
| Relationship type | `example_of` only | No meaningful relationship diversity yet. |
| Object embeddings | 0 | Vector/semantic retrieval has no persisted vectors to use. |
| Ontology terms | 0 | No persisted ontology layer. |
| Object-to-ontology mappings | 0 | No persisted ontology grounding. |

### What this means

The process has run **partially and successfully**:

```text
Source -> sections/blocks -> extracted objects -> evidence links   WORKING
Objects -> ontology grounding -> embeddings -> typed relations     NOT PERSISTED
Question -> semantic/vector/graph retrieval -> explanation path    NOT AVAILABLE
```

At this point in the report, the database inventory alone proves only that the artifacts are absent. The following RCA combines that inventory with the code paths and ingestion-run history to distinguish what ran, what was skipped, and what remains historically unknown.

## RCA: did ontology and BGE embedding stages actually run?

**Yes, the semantic proposal/application workflow ran. No, the ontology-mapping and BGE embedding outcomes did not materialise. The causes are different.**

### Stage execution ledger

| Pipeline stage | Status | Evidence | Certainty |
| --- | --- | --- | --- |
| Structural ingestion, segmentation, and anchors | Completed | The source has 355 leaf sections, 377 structural sections, and a completed run. | Confirmed |
| LLM/model proposal stage | Ran | 22 applied proposal batches record model IDs and the `strategy-extraction` prompt version. | Confirmed |
| Object extraction/application | Ran | 79 accepted object proposal items, 79 objects, 79 versions, and 127 evidence records. | Confirmed |
| Relationship extraction/application | Ran but thin | One accepted relationship proposal and one persisted `example_of` edge. | Confirmed |
| Ontology release/type initialisation | Ran | One ontology release and eight ontology types exist. | Confirmed |
| Ontology term population | Did not occur in this library | Zero terms and zero term versions exist; the normal initialization function seeds types, not terms. | Confirmed |
| Ontology mapping proposal/application | Did not occur | Zero mapping proposal items and zero object-to-ontology mappings exist. | Confirmed |
| Object embedding hook | Reached for each accepted object | The apply function invokes the embedding helper after each object write. | Confirmed from code + applied objects |
| BGE-M3 model load and vector write | Did not occur | The current runtime lacks the optional dependencies; the hook returns before loading BGE. Successful batches plus zero vectors make this the high-confidence historical explanation. | High-confidence inference |
| Ontology-term embedding | No useful work possible | There were zero term versions to encode; the optional runtime is also absent. | Confirmed |
| Hybrid semantic/ontology/graph retrieval | Unavailable for this library | Query trace shows BM25 only, with zero paths; required persisted artifacts are absent. | Confirmed |

### Evidence from the completed run

The library records one ingestion run (`pipeline_version = 5.0`) as completed. It contains 24 completed processing units and 22 applied proposal batches. Those batches contain 83 accepted proposal items:

| Proposal kind emitted by the model/workflow | Accepted count | Meaning |
| --- | ---: | --- |
| Object | 79 | The semantic extraction workflow produced canonical concepts/objects. |
| Thinker position | 3 | It also produced a small number of attributed positions. |
| Relationship | 1 | It produced only one object-to-object relationship. |
| Ontology mapping | 0 | It never emitted an object-to-ontology mapping proposal. |
| Temporal assertion/evolution | 0 | It never emitted these semantic proposal types either. |

All 22 staged batches were applied successfully; there are no failed processing units and no recorded run error. The staged batch metadata shows model identities such as `opencode-analyst`, `batch-processor`, `opencode-v2`, and `final-batch`, all using the `strategy-extraction` prompt version. Therefore, an LLM/model-based proposal step did run. It was not merely a structural parser.

### Root cause A — ontology mapping was never emitted, and the ontology was not populated with terms

This is not an embedding failure.

1. Library initialization calls `seed_ontology()`.
2. `seed_ontology()` creates an ontology release and eight **ontology types** (for example, broad categories), but it does **not** create any ontology terms.
3. The current database therefore has one ontology release and eight ontology types, but zero ontology terms and zero term versions.
4. The proposal application code can apply a `mapping` proposal only when it references an already-existing `term_version_id`.
5. Proposal staging rejects a mapping whose `term_version_id` does not already exist.
6. The ingestion workflow emitted zero mapping proposals; it also has no built-in step that populates the canonical ontology terms before asking the model to map objects to them.

**Conclusion:** the current ingestion pathway is structurally unable to produce useful ontology mappings from a new library unless a separate ontology-term seeding/release process has already run. The documentation says semantic extraction should cover ontology mapping, but the executable workflow has no populated term vocabulary for the model to map to. This is a pipeline-design gap, not a one-off model miss.

### Root cause B — BGE object embedding was called from the apply path, but silently skipped because the optional runtime was absent

The object application code calls `_compute_object_embedding()` after every object is written. That function is supposed to compute a BGE-M3 vector and store it in `object_embeddings`.

However, it begins with this guard:

```text
if not embeddings_available():
    return
```

`embeddings_available()` returns true only when both `sentence-transformers` and NumPy can be imported. In the current runtime, all three relevant packages are absent:

| Dependency | Current runtime state |
| --- | --- |
| `sentence-transformers` | Not installed/importable |
| NumPy | Not installed/importable |
| Torch | Not installed/importable |

The configured primary object model is `BAAI/bge-m3` at a pinned revision; it is not loaded unless those imports succeed. Because the guard returns without recording an error, the 79 accepted object applications succeed and leave zero embedding rows.

This gives a **high-confidence explanation** for the empty `object_embeddings` table:

- All object proposals were successfully applied.
- Each successful object application reaches the embedding hook.
- If the optional embedding runtime were available, BGE-M3 loading/encoding would be attempted; a model load error is not swallowed by that hook and would fail the enclosing batch transaction.
- There are no such failed batches and no stored vectors.
- The installed runtime currently reports embeddings unavailable.

The remaining small uncertainty is historical: the database does not preserve a timestamped “BGE was unavailable” event. But the code and successful batch history strongly indicate that the BGE model was not loaded during this ingestion because the optional dependencies were unavailable, rather than that the model loaded and produced zero vectors.

### Root cause C — ontology-term embeddings could never run meaningfully

Term embeddings use a separate lightweight MiniLM model, not BGE-M3. They are attempted only after ontology terms exist. Since the library has zero term versions, there was nothing to encode. The same optional-dependency guard would also skip MiniLM in the current runtime.

### Causal chain

```text
Model proposal stage ran
  -> emitted 79 objects, 3 positions, 1 relationship
  -> emitted 0 ontology mappings

Ontology initialisation created types/release only
  -> created 0 reusable ontology terms
  -> mapping proposals had no valid term_version_id target
  -> object_ontology_mappings remained 0

Object application hook ran for accepted objects
  -> embedding dependency guard saw sentence-transformers/NumPy unavailable
  -> BGE-M3 was never loaded
  -> object_embeddings remained 0 without an error

Retrieval then had
  -> lexical/BM25 documents
  -> no semantic vectors
  -> no ontology mappings
  -> one relationship and no useful graph paths
```

### What must change in the pipeline

1. **Make ontology release creation explicit and complete.** Seed or import a governed term set before semantic extraction, expose its terms/IDs to the proposal process, and record the release used by every run.
2. **Change the semantic extraction contract.** Require the model to output mappings for applicable objects—or an explicit reason that no mapping exists—rather than treating mappings as an optional afterthought.
3. **Make BGE readiness a preflight condition.** Before a run starts, verify the optional dependencies, model availability, model revision, storage dimension, and a one-vector write/read check.
4. **Do not silently degrade at ingestion.** If embeddings are intentionally optional, persist `embedding_status = unavailable` at run and object level and surface it in the UI. If semantic retrieval is a product requirement, fail or pause the semantic-indexing phase instead.
5. **Add post-run acceptance gates.** A run cannot be called “semantic index ready” merely because every structural unit completed. It must separately report ontology terms, mapping coverage, embedding coverage, typed relationship coverage, and retrieval evaluation results.

## Root causes: UI, visualisation, and retrieval

### 1. Overview and Evidence views have a response-shape mismatch

The source Overview renderer expects an `overview` object. The source API returns metrics, clusters, and source information, but no `overview` object. The renderer therefore chooses its empty state even though useful data exists.

**Impact:** Screens appear broken or empty, and users lose confidence in ingestion even when structural data is present.

### 2. The visual graph has 79 nodes but only one persisted edge

The Concepts API loads the source’s canonical objects, which is why all 79 circles are drawn. It can only draw relationship edges that exist in storage; only one exists. The layout consequently behaves like a crowded object list, not a semantic network.

**Impact:** The UI cannot visually demonstrate concept relationships because the underlying relationship data is absent.

### 3. The graph renderer is static SVG, not an interactive canvas

The code has static node placement and SVG curves. It does not implement pointer-driven pan, zoom, drag, focus, expand/collapse, or selection regions.

**Impact:** Even after the graph gains useful relationships, the current interaction model will not feel like Supermemory-style graph exploration or an infinite graphical workspace.

### 4. A count is being formatted as a percentage

The generic metric formatter converts numeric values between zero and one into percentages. A relationship count of `1` therefore renders as `100%`.

**Impact:** “Relationships 100%” is false and masks the fact that the library has one relationship.

### 5. The retrieval result is lexical/BM25-only, not semantic graph retrieval

For the tested query, the retrieval trace recorded 50 candidates and 10 selected items, with signal type `bm25` and zero graph paths. There were no stored embeddings, no ontology mappings, and only one relationship, so vector, ontology, and graph components had nothing meaningful to contribute.

The lexical query uses broad OR-style token matching. Common words such as “what” and “is” can match generic source language. There is no relevance floor, out-of-domain detector, or abstention state to stop unrelated results from being promoted.

**Impact:** The user sees a polished but unsupported answer/result. This is more damaging than returning “No relevant evidence in this library.”

### 6. The query UI uses source navigation for a retrieval state

The tab interaction is implemented for source history entries. Retrieval is a different history/state type, so the visible source tabs do not map cleanly to it.

**Impact:** After a query, the page looks as though it supports switching views, but the controls do not correctly apply to query results.

## Clarifying the “95% confidence” problem

`95% confidence` in the inspector should not be interpreted as “95% related to the query.” It is evidence/extraction confidence for that object’s source association.

The UI must show separate, plainly named values:

| Label | Meaning |
| --- | --- |
| Evidence confidence | Confidence that the excerpt supports or produced this object. |
| Retrieval score | Relative ranking score for this particular query. |
| Semantic match | Contribution from vector/embedding similarity, if present. |
| Lexical match | Contribution from text/BM25 matching, if present. |
| Graph path | The explicit concepts/relationships connecting query anchors to a result. |

If the only signal is lexical, the UI must say so. If there is no evidence relevant to the query, it must abstain instead of showing a top-ranked concept as an answer.

## What the intended experience should be

The product should present three different things without conflating them:

| User intent | Correct surface | What is visible |
| --- | --- | --- |
| Audit what was ingested | Structure | Source hierarchy, sections, blocks, ingestion state. |
| Explore what the source means | Concepts | Focused local concept neighbourhood, typed relationships, source-backed excerpts. |
| Ask a question | Retrieval result | Query anchors, ranked evidence, channel contributions, graph paths when present, and an abstention state when not. |

The concept graph should be a **progressive-disclosure map**, not a wall of every object:

- Start from a selected concept, query anchor, cluster, or a small high-salience overview.
- Show a bounded local neighbourhood with readable labels.
- Allow pan/zoom and click/keyboard navigation.
- Expand one relationship neighbourhood at a time.
- Use curved directed edges only when they encode a real typed relationship.
- On selecting a node or edge, show the exact excerpts that justify it.
- Do not imply a semantic path when `paths = 0`.

## UI/UX landscape: how comparable products handle graphs and canvases

This section is deliberately about the **experience of seeing and exploring a graph**, not about replacing the retrieval stack. There is an important distinction:

- **Supermemory and Graphify** expose graph UIs that can be studied directly.
- **Mem0 and Graphiti** are primarily APIs/frameworks for creating and querying memory/knowledge graphs. They do not, from their public documentation, provide a comparable end-user graph-canvas product. Their useful visual lesson is therefore what a UI must reveal about their graph data, not a screen to copy.

### Supermemory: encode graph meaning in the visual language

[Supermemory Memory Graph](https://supermemory.ai/docs/integrations/memory-graph) is an interactive network component, not merely a static diagram. Its visual grammar is explicit:

- **Documents are rectangular nodes** and **memories are hexagonal nodes**.
- Connections represent relationships or similarity.
- It provides a full dashboard/console variant and a reduced embedded/consumer variant.
- It supports search-result highlighting, a space selector/filter, pagination, and a node-detail panel.
- For scale, it uses Canvas rendering, viewport culling, level-of-detail simplification while zoomed out, and chunked loading.

**What to borrow for Evidence Graph**

1. **Make node types legible at a glance.** A source, framework, principle, claim, evidence excerpt, and query anchor must not all look like identical circles. Use a compact visual system: shape/icon for object type, colour for cluster or source, and size only for an explicit metric such as evidence count.
2. **Use the canvas for exploration, not summary.** The concept graph needs pan, zoom, click-to-focus, and an inspector. The Overview screen should carry the numerical summary; the canvas should answer “what is connected to this?”
3. **Use semantic zoom.** Zoomed out: clusters and aggregate labels. Mid zoom: readable concepts and selected relationship types. Close zoom: evidence anchors, exact excerpts, and individual relationship labels.
4. **Never render every item at equal importance.** Load/expand a focused neighbourhood, use viewport culling, and provide a clear “load/expand more” action. This directly addresses the current 79-node pile-up.
5. **Make the query state visible on the canvas.** Highlight query anchors and result paths, while dimming unrelated content. Do not replace the full graph with ten unexplained bubbles.

### Graphify: reduce a large graph through communities, salience, filters, and inspection

[Graphify’s graph UI](https://graphify.com/) is a force-directed graph accompanied by a communities sidebar. Its public walkthrough describes these visible conventions:

- Node colour identifies an automatically detected community/module.
- A larger “god node” denotes high connectivity/dependency importance.
- Lines represent a specific relationship type.
- The communities sidebar names, counts, colours, and filters groups so a user can isolate one area.
- Search and click-to-inspect complement the graph instead of forcing users to read the entire topology.
- Query output is framed as an explicit traversed path, with edges labelled by provenance such as extracted, inferred, or ambiguous.

**What to borrow for Evidence Graph**

1. **Clusters before individual nodes.** The default source graph should open as concept clusters (for example: offer construction, pricing, value, fulfilment), not as all 79 concepts. Clicking a cluster reveals its local concepts.
2. **A filter panel is part of the graph, not optional chrome.** Add filters for object type, relationship type, evidence strength, source, provenance, and cluster. A user should be able to isolate “frameworks with direct evidence” or “pricing concepts” in one action.
3. **Use salience sparingly and explain it.** Larger nodes can represent evidence coverage, connection count, or centrality—but the legend must state which. Do not use size as a vague importance signal.
4. **Show provenance on edges, not only in a distant inspector.** Direct, inferred, contradictory, and weak/uncertain connections need distinct visual treatment. Hover/click can reveal the source excerpts that justify them.
5. **Make a result a path, not a scatterplot.** For a valid query, the canvas should centre and highlight a short evidence-backed path. For the current suicide query, it should instead state that no supported path exists.

### Mem0: a backend pattern, not a canvas pattern

[Mem0 Graph Memory](https://docs.mem0.ai/open-source/features/graph-memory) documents entity/relationship extraction and graph-backed search, but it does not publish a consumer graph canvas comparable to Supermemory’s component.

**UX implication for Evidence Graph**

- Do not invent a visual distinction between vector, graph, or entity signals after the fact. The result inspector should disclose which signals actually produced the result.
- Treat the graph as one view within a retrieval workflow: query, result/evidence, and path explanation must remain connected.
- This is a product-information architecture lesson, not a visual style reference.

### Graphiti / Zep: a graph engine, not a canvas pattern

[Graphiti](https://help.getzep.com/graphiti/getting-started/overview) is a temporal context-graph framework. Its public documentation focuses on data modelling, temporal edge metadata, and hybrid retrieval rather than a reusable end-user graph explorer.

**UX implication for Evidence Graph**

- If relationships can change or conflict, the UI needs temporal and provenance states: current, superseded, inferred, contradictory, and source-backed.
- A graph view must be able to answer “when was this relation true?” and “what source established it?”—not only “what is connected?”
- This is a graph-explanation requirement, not a recommendation to imitate a Graphiti screen.

### Graphite and Cognee: not direct canvas references

[Graphite](https://graphite.com/docs/get-started) is a code-review workflow, not a knowledge-graph canvas. [Cognee](https://docs.cognee.ai/core-concepts/overview) provides knowledge-engine concepts and visualisation capabilities, but its public material is not a strong interaction-design reference on the level of Supermemory’s component or Graphify’s graph explorer.

**Conclusion:** use Supermemory and Graphify as the primary UI/UX references. Use Mem0 and Graphiti to define what must be explained truthfully in the UI. Do not use Graphite as a graph benchmark.

### The resulting Evidence Graph interaction model

```text
Library / source overview
  -> choose a source or ask a question
  -> start at a cluster, concept, or query anchor
  -> explore a bounded local neighbourhood on a pannable/zoomable canvas
  -> filter or expand deliberately
  -> select node/edge
  -> inspect exact evidence, relationship type, provenance, and query contribution
```

The canvas should always preserve three user anchors:

- **Where am I?** Breadcrumb, current cluster/focus, and active filters.
- **Why is this visible?** Query match, selected concept, or manual expansion reason.
- **What proves it?** Exact source excerpts and relationship provenance.

## UI/canvas technology options

### Cytoscape.js — recommended first evaluation for the current app

[Cytoscape.js](https://js.cytoscape.org/) is a mature graph visualisation library with pan, zoom, selection, layout support, and interaction features designed for graph exploration.

**Fit:** The current UI is vanilla HTML/JavaScript with SVG rendering. Cytoscape.js can provide a genuinely navigable concept graph without requiring a full React migration.

**Use it only after:** the data contract produces real typed relationships and the API can return bounded neighbourhoods instead of all objects at once.

### React Flow — use if the product moves to React and needs an editable workspace

[React Flow](https://reactflow.dev/) provides draggable nodes, selection, panning/zooming, custom nodes, and configurable edge types.

**Fit:** Good for a diagram/editor-style workspace where users create, annotate, pin, or manually connect nodes.

**Trade-off:** It is a React application-level decision, not a small rendering replacement for the current app.

### tldraw — use only for a true freeform whiteboard feature

[tldraw](https://tldraw.dev/reference/tldraw/Tldraw) is an infinite-canvas SDK.

**Fit:** Useful if users need to create their own spatial research boards around evidence.

**Trade-off:** It is not the best primary renderer for automatically generated, queryable knowledge graphs. It would introduce a different interaction model and state-management problem.

## Implementation specification

This section is the executable handoff. A developer or coding model should implement the items below in order. It must not treat a green “ingestion coverage” percentage as proof that semantic indexing or retrieval is ready.

### Product objective

Turn the current Evidence Graph from a structural-ingestion viewer into a trustworthy evidence-exploration product:

```text
User selects a source or asks a question
  -> product states what semantic data is actually ready
  -> user explores a small, readable, evidence-backed graph neighbourhood
  -> product can show exactly why a node/edge/result is visible
  -> if evidence is insufficient, product says so instead of fabricating relevance
```

### Hard rules

1. Never label a count as a percentage. Only named ratio fields may use `%` formatting.
2. Never label extraction/evidence confidence as query relevance.
3. Never display a graph path unless the query result contains an actual persisted or explicitly derived path.
4. Never present a BM25-only match as a semantic or graph-based result.
5. Never render the complete object inventory as the default interactive graph.
6. Every displayed node and edge must be inspectable back to exact source evidence, provenance, and relationship type.
7. A semantic-index status must be visible whenever vectors, ontology terms/mappings, or useful relationships are missing.

### Explicit non-goals

- Do not replace the storage system or adopt Mem0, Supermemory, Graphiti, or Graphify as a dependency to solve this defect.
- Do not add a freeform whiteboard/editor in this work.
- Do not claim cross-source reasoning is available while only one source exists.
- Do not solve poor graph data by adding more visual decoration to the existing all-node SVG.

### Required data-readiness model

Add one explicit `semantic_index_status` object to every source overview and every query response. It must be computed from persisted artifacts, not inferred from ingestion coverage.

```json
{
  "structural_status": "complete",
  "object_status": "ready",
  "relationship_status": "insufficient",
  "ontology_status": "not_ready",
  "embedding_status": "unavailable",
  "retrieval_capabilities": {
    "lexical": true,
    "vector": false,
    "ontology": false,
    "graph": false
  },
  "reasons": [
    "0 ontology terms",
    "0 object-to-ontology mappings",
    "0 object embeddings",
    "1 persisted object relationship"
  ]
}
```

Allowed status values are `ready`, `partial`, `insufficient`, `not_ready`, `unavailable`, and `failed`. Do not use a percentage for these statuses.

For the current library, the only truthful status is: structural complete; objects ready; relationships insufficient; ontology not ready; embeddings unavailable; lexical retrieval only.

### Required backend changes

#### 1. Fix source view contracts

**Owner files:** `scripts/evidence_graph.py`, `ui/evidence-graph/renderers.js`

The source Overview renderer currently expects `response.overview`, while the projection returns source data inside generic metrics. Make the API response explicit and stable:

```json
{
  "projection_kind": "source_overview",
  "focus": { "kind": "source", "id": "...", "view": "overview" },
  "overview": {
    "semantic_yield": {
      "object_count": 79,
      "relationship_count": 1,
      "evidence_count": 127,
      "unresolved_count": 0
    },
    "cross_source_state": "unavailable_one_source",
    "clusters": []
  },
  "semantic_index_status": { "...": "..." }
}
```

Do the equivalent for each source view. Each response must include a unique `projection_kind`:

| View | Required `projection_kind` | Main payload | Empty state when valid |
| --- | --- | --- | --- |
| Overview | `source_overview` | `overview` | “No semantic objects extracted yet.” |
| Concepts | `source_concepts` | bounded `nodes`, `edges`, `graph_context` | “No evidence-backed relationships are available yet.” |
| Structure | `source_structure` | hierarchy/sections | “No structural sections are available.” |
| Evidence | `source_evidence` | evidence groups/excerpts | “No source evidence is available.” |

The renderer must branch on `projection_kind`, not guess based on a missing optional property. When the active view changes, clear the inspector if its selection is absent from the new response.

#### 2. Add semantic-index preflight and durable run status

**Owner files:** `scripts/strategy_embeddings.py`, `scripts/strategy_ontology.py`, `scripts/strategy_library.py`, `scripts/strategy_ingestion.py`, `scripts/strategy_proposals.py`

Before semantic processing begins, write a durable run-level status record that captures:

- whether `sentence-transformers`, NumPy, and Torch are importable;
- the BGE-M3 model identifier and pinned revision expected for object vectors;
- whether the model can be loaded;
- whether one test vector can be written and read;
- the ontology release ID and number of available term versions;
- the intended retrieval capabilities for that run.

If BGE is unavailable, do not silently return from the embedding hook without evidence. Persist `embedding_status = unavailable` and a machine-readable reason. Object extraction may still complete, but the run must not be labelled semantic-index ready.

If model loading fails after dependencies are present, record `embedding_status = failed`, retain the error summary, and make the run resumable. Do not discard the failure inside a generic fallback.

#### 3. Populate a governed ontology before requesting mappings

**Owner files:** `scripts/strategy_ontology.py`, proposal schemas/prompts, `scripts/strategy_proposals.py`

Library initialization currently creates ontology types and a release but no ontology terms. Add an explicit ontology-release creation/seeding step that creates the actual term versions used for mapping.

The semantic proposal prompt/input must receive a compact catalogue of eligible ontology terms: term version ID, label, definition, aliases, and type. A model must never be expected to invent a valid `term_version_id`.

For each extracted object, the proposal output must contain either:

- one or more evidence-backed ontology mappings; or
- an explicit `no_mapping` reason.

Mapping application must continue to validate term IDs and evidence. It must never silently create ad hoc ontology terms from model output.

#### 4. Make retrieval capability-aware and safe

**Owner files:** `scripts/strategy_retrieval.py`, `scripts/evidence_graph.py`, `scripts/evidence_graph_server.py`

The query endpoint must return a structured retrieval state, not only selected nodes:

```json
{
  "projection_kind": "retrieval_result",
  "query": "What is suicide?",
  "outcome": "no_supported_evidence",
  "capabilities": {
    "lexical": true,
    "vector": false,
    "ontology": false,
    "graph": false
  },
  "signals_used": ["bm25"],
  "query_anchors": [],
  "results": [],
  "paths": [],
  "message": "No relevant evidence was found in this strategy library."
}
```

Allowed outcomes are:

| Outcome | When to use it | Required UI treatment |
| --- | --- | --- |
| `supported` | At least one result passes relevance and has evidence. | Show results, exact evidence, and signal breakdown. |
| `lexical_only` | A result passes lexical relevance but has no semantic/graph signal. | Label it “lexical match”; do not call it a concept path. |
| `no_supported_evidence` | No result clears the relevance threshold or query is out of domain. | Show the no-evidence message; do not select a concept. |
| `semantic_index_incomplete` | Required semantic artifacts are absent for the requested mode. | Explain which artifacts are missing; offer source exploration. |

The initial relevance guard may be deterministic: reject a result when there is no exact/alias match, no meaningful rare-token match, no vector signal, no ontology signal, and no graph path. Common stop words must not create a positive match. A test query with no mention or semantic support in the source must produce `no_supported_evidence`.

For each displayed result, provide separate fields for `retrieval_score`, `lexical_score`, `vector_score`, `ontology_score`, `graph_score`, `signals_used`, `paths`, and `evidence_confidence`. Omit unavailable scores rather than displaying invented zero-percent certainty.

#### 5. Replace all-node graph loading with bounded graph neighbourhoods

**Owner files:** `scripts/evidence_graph.py`, `scripts/evidence_graph_server.py`, `ui/evidence-graph/renderers.js`

Replace the default Concepts response, which currently loads every object attached to a source, with one of these entry modes:

- `cluster`: show high-level clusters only;
- `focus`: show one selected object plus direct neighbours;
- `query`: show query anchors, supported result nodes, and the shortest evidence-backed paths;
- `empty`: explain that relationship extraction is insufficient.

The Concepts API must accept explicit parameters such as `mode`, `focus_id`, `cluster_id`, `relationship_types`, and `limit`. The response must include `truncated`, `total_available`, and an `expansion_token` or equivalent deterministic expansion request.

Default limits:

- no more than 20 visible nodes in a focus/query neighbourhood;
- no more than 12 visible edges unless the user deliberately expands;
- no more than 8 clusters in a top-level cluster view.

These are interaction limits, not data-loss limits. Users must be able to expand deliberately.

#### 6. Implement a real graph interaction layer

**Owner files:** `ui/evidence-graph/renderers.js`, `ui/evidence-graph/app.js`, `ui/evidence-graph/styles.css`; optionally a new graph-renderer module.

The renderer must support:

- pan with pointer drag on empty canvas;
- wheel/pinch zoom centred on the pointer;
- click node to focus and inspect;
- click edge to inspect relationship type, direction, provenance, and evidence;
- keyboard-accessible node and edge selection;
- explicit “expand neighbours” action;
- a reset/fit-to-focus action;
- a legend explaining node type, edge type, provenance, and size/color encodings.

Do not make nodes draggable unless user-authored layout is a product requirement. For evidence exploration, dragging is less important than pan, zoom, focus, and expansion.

Use Cytoscape.js only if the team accepts a graph-rendering dependency. If not, implement the same interaction contract with the current renderer; do not retain a static SVG as the final state.

#### 7. Separate source navigation from retrieval navigation

**Owner files:** `ui/evidence-graph/app.js`, `ui/evidence-graph/index.html`, `ui/evidence-graph/renderers.js`

Source tabs (`Overview`, `Concepts`, `Structure`, `Evidence`) apply only when `focus.kind = source`. Hide them for retrieval results.

Retrieval results need their own controls:

- `Results` — supported results or no-evidence state;
- `Why this matched` — score/signal/path explanation;
- `Evidence` — exact excerpts;
- `Capabilities` — semantic-index readiness and filters.

The active navigation must always correspond to the current response `projection_kind`. A visible control must perform an action; no inert tabs.

### Implementation order

Complete these in order. Do not start canvas replacement before the data and retrieval contracts are truthful.

1. **Pipeline observability:** persist semantic-index status and surface it in the source overview.
2. **Ontology and embedding readiness:** add term seeding/catalogue and embedding preflight/status.
3. **Retrieval guardrails:** introduce outcomes, no-evidence behaviour, and score/signal separation.
4. **Source-view contract repair:** make Overview/Evidence render their correct payloads and fix percentage formatting.
5. **Navigation repair:** separate source and retrieval controls; reset stale inspectors.
6. **Bounded graph API:** implement cluster/focus/query projections and expansion.
7. **Interactive canvas:** implement pan/zoom/focus/inspect on bounded graph data.

### Required automated tests

Tests must be added before declaring the work complete. Use a deterministic fixture library with known sections, terms, mappings, embeddings, relationships, and exact evidence excerpts.

| Test | Setup | Required assertion |
| --- | --- | --- |
| Missing embedding dependency | Simulate `embeddings_available() == false`. | Run records `embedding_status = unavailable`; source UI does not claim semantic readiness. |
| BGE load failure | Simulate dependency present but model load failure. | Run records `embedding_status = failed` with error; failure is not silently converted to ready. |
| Ontology seed | Initialize a library with the governed term catalogue. | Terms and term versions exist before mapping proposals are staged. |
| Mapping proposal | Stage/apply an evidence-backed mapping. | Mapping persists and is retrievable by ontology signal. |
| Overview contract | Request source overview. | `projection_kind = source_overview` and `overview` exists; renderer never shows the incorrect generic empty state. |
| Evidence contract | Request source evidence. | `projection_kind = source_evidence`; evidence excerpts render and stale node/edge inspector content is cleared. |
| Metric formatting | Render count value `1` and ratio value `1.0`. | Count is `1`; ratio is `100%`. |
| Out-of-domain query | Query text absent and unrelated to fixture concepts. | `outcome = no_supported_evidence`, no selected concept, no path. |
| Lexical-only query | Query with valid lexical support but no vectors/ontology/graph. | Result is labelled lexical-only and exposes only lexical signal. |
| Supported graph query | Query with known mapped/connected concepts. | Response lists real evidence-backed paths and graph signal contribution. |
| Bounded graph | Source contains more than 20 concepts. | Default focus response returns at most 20 nodes and declares truncation/expansion state. |
| Navigation state | Submit query after visiting a source. | Source tabs are hidden; retrieval controls work; no source-only control is inert. |

### Definition of done

The work is complete only when all of the following are true:

- A completed run exposes independent structural, object, ontology, embedding, relationship, and retrieval-readiness states.
- The current single-source library visibly reports that semantic indexing is incomplete rather than implying a complete relationship graph.
- An unrelated question such as “What is suicide?” returns a no-supported-evidence state, not “Price to Value Discrepancy.”
- Overview, Concepts, Structure, and Evidence each render their own correct payload and empty state.
- The Concepts screen opens a bounded, navigable graph or a truthful “insufficient relationships” state; it never opens as 79 overlapping circles.
- A selected result/node/edge reveals exact evidence and correctly named provenance/scores.
- All tests in the table above pass.

## Evidence locations

- [Evidence Graph renderer](/Users/human/Documents/outreach_deck/plugins/strategy-intelligence/ui/evidence-graph/renderers.js)
- [Evidence Graph client state/navigation](/Users/human/Documents/outreach_deck/plugins/strategy-intelligence/ui/evidence-graph/app.js)
- [Evidence Graph projection/API logic](/Users/human/Documents/outreach_deck/plugins/strategy-intelligence/scripts/evidence_graph.py)
- [Evidence Graph HTTP server](/Users/human/Documents/outreach_deck/plugins/strategy-intelligence/scripts/evidence_graph_server.py)
- [Hybrid retrieval implementation](/Users/human/Documents/outreach_deck/plugins/strategy-intelligence/scripts/strategy_retrieval.py)

This report now contains both diagnosis and an implementation specification. It is the single handoff file for this issue; do not rely on the recently implemented UI refactor as a future specification.

## Handoff conclusion

Do not diagnose this as only a visual-design issue. The screenshots are the visible consequence of a deeper state mismatch:

```text
Structural ingestion is complete.
Object extraction and evidence links are present.
Ontology, embeddings, and meaningful relationship persistence are absent.
Retrieval therefore falls back to lexical matching without adequate abstention.
The UI then labels and displays those results as though they were semantic graph conclusions.
```

Fix the semantic persistence and retrieval safety contracts first. Then build the interactive graph around real, auditable relationships rather than around the current 79-node object inventory.
