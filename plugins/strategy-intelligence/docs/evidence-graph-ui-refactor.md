# Evidence Graph UI Refactor — Implementation Plan

## Requirements summary

Replace the current ingestion-structure-first experience with a semantic, evidence-first workspace while preserving the existing local, read-only, bounded Evidence Graph contract. The key user outcome is: from a source or library, a user can see what knowledge was extracted, inspect why it is supported, and understand what cannot yet be inferred from a one-source library.

This is the single source of truth for the Evidence Graph UI refactor. It contains the product/design contract, code findings, implementation plan, and validation requirements.

## Consolidated UI design contract

### Product intent and visual language

- **Product job:** help strategy researchers and reviewers assess ingestion quality, navigate meaningful knowledge structure, understand relationships, and resolve every important claim to exact evidence.
- **Non-goals:** rendering the entire database, treating structural processing as knowledge completeness, or using a force-directed graph as the default interface.
- **Success signal:** a user can tell what is known, connected, missing, and retrieved—and open proof for each important visual claim.
- **Brand:** precise, calm, research-grade, quietly confident. The dark/violet/mint language stays, but mint means completed processing rather than verified truth.
- **Visual rules:** meaning over inventory; bounded legibility; evidence one interaction away; honest incompleteness; no colour-only meaning; readable labels rather than pervasive ellipsis.
- **Core route:** Library → Source Overview → Concept/relationship focus → Evidence inspector.

### Library — collection landing page

- The Library is a collection overview, never a canvas with a lone source card floating in empty space.
- With one source, show: `1 source`, `Ingestion coverage: 100%`, and `Cross-source connections: available after another source is added`.
- Include a purposeful **Library is warming up** panel that offers `Explore concepts`, `Audit source structure`, and `Open source evidence`.
- Each source card shows full title, creator, source type, word count, ingestion coverage, semantic yield (concepts/claims), and unresolved count.
- With multiple sources, show source-card filtering by source type, status, creator, and semantic yield. Reveal cross-source links only where evidence-backed overlap actually exists.
- Never render leaf structural nodes in Library.

### Source — default and modes

Opening a source defaults to **Overview**, not structural coverage.

- **Overview:** source identity plus ingestion coverage, concept count, claim count, unresolved count, and 3–8 semantic cluster cards. Each cluster has a label, object count, strongest relationships, and one exact evidence excerpt.
- **Concepts:** a bounded local graph of canonical concepts, relationships, and evidence stacks.
- **Structure:** the existing weighted reading-order coverage map, explicitly framed as an audit/debug view.
- **Evidence:** a searchable excerpt list grouped by chapter/section, each linked to the exact local source fragment.
- If no semantic objects exist, show the honest no-objects state with `Audit source structure` and `Open source evidence`; do not render a fake graph.

### Relationship curves — graph interaction language

Curves are a reasoning aid, never decoration. A visible curve must answer: *What supports this? What qualifies or contradicts it? Where does it recur in another source? Why was it retrieved?*

- **One source:** only show concept-to-concept and concept-to-evidence curves supported by that source; no implied cross-source synthesis.
- **Two or more sources:** add cross-source bridge curves only for canonical objects with evidence-backed overlap across distinct source revisions. Highlight bridges on demand, not all at once.
- **Query focus:** show only the curves that explain a retrieved result or bounded derived path.
- **Layout:** selected concept in the centre; relation-type bands around it; evidence stacks under the concept they support. Curves bow outward, retain stable endpoints, and never pass through a node or label.
- **Direct relationship:** solid curve; directional arrow when applicable; relation label/evidence count on focus; proof in the inspector.
- **Derived relationship:** dashed curve plus explicit `Derived` label, rule ID, and supporting direct edges in the inspector. It must never look like a canonical fact.
- **Qualifying/contradictory relationship:** distinct dash/polarity treatment and inspector text; never colour alone.
- **Evidence strength:** three modest width tiers for 1, 2–3, and 4+ supporting anchors. Width never means confidence, truth, or importance.
- **Interaction:** hover previews relationship/evidence count; click opens proof; Enter focuses a neighbour; Escape leaves focused graph mode. Each curve is keyboard-reachable and has a descriptive label.
- **Clutter limit:** maximum 12 visible curves per focused graph. Rank direct evidence-backed relationships first and expose the remainder as `+N more relationships`.

### Inspector, metrics, and interaction states

- Inspector starts with contextual guidance, not a generic empty rail. On selection it shows a type-specific proof panel: concept, structural section, evidence stack, or relationship.
- Relationship proof includes label, direction, direct/derived state, rule ID when derived, truncation state, evidence count, and exact excerpts/deep links.
- Raw fields are available only under collapsed **Technical details**.
- Metric labels are curated. Use `Ingestion coverage`, `Concepts`, `Claims`, `Evidence sources`, and `Unresolved sections`; never expose `Weighted Text Length` by default.
- Errors state whether the source, projection, or evidence is unavailable and provide Retry plus Return to Library.
- Desktop is primary. At <=900px the inspector becomes a stacked panel/drawer; the graph is not merely squeezed smaller.

### Accessibility and constraints

- Target WCAG 2.2 AA intent: keyboard navigation for every node/curve, visible focus, text equivalents for graph content, reduced-motion support, and no colour-only status.
- Preserve loopback-only/read-only behaviour, exact source-anchor links, source-security policy, no unsafe HTML, and the protected 500-visible-node cap.
- Use the existing SVG renderer in the first implementation pass; add no graph dependency.

## Current implementation and what it means

### What the system already builds

The underlying knowledge system is already designed to deconstruct sources into canonical knowledge objects, attach exact evidence, and create canonical object relationships.

- `object_focus()` creates the central concept node from a canonical knowledge object and attaches its exact supporting evidence (`scripts/evidence_graph.py:1179-1200`).
- It queries `object_relationships`, turns each connected canonical object into a graph node, and emits direct relationship edges with relation type, direction, evidence, polarity, and provenance (`scripts/evidence_graph.py:1205-1303`).
- It also creates evidence-stack nodes for source revisions and connects them to the concept with `evidence_for` edges (`scripts/evidence_graph.py:1304-1347`).
- The graph renderer already renders those nodes and edges for object/retrieval focus, but it uses straight SVG lines and a simple radial layout (`ui/evidence-graph/renderers.js:282-406`).

So the answer is: **yes, the intended graph is made from concepts and the relationships/evidence discovered during source deconstruction.** Those concepts become nodes, relationships become edges/curves, and exact source excerpts become evidence-stack nodes and inspector proof.

### What the current UI actually shows instead

The screenshots are not this semantic graph. They show a **structural coverage map**:

- The source read model emits every structural node from the source hierarchy (document, chapter, section, block) and its processing state (`scripts/evidence_graph.py:761-905`).
- The UI always routes source focus to `renderCoverage()` (`ui/evidence-graph/renderers.js:501-512`), which draws these hierarchy rows as small rectangles (`renderers.js:229-279`).
- The semantic object graph appears only after opening a specific object or a retrieval result—not by opening a source—because only non-library/non-source focus calls `renderGraph()`.

Therefore, the source has been structurally visualised and the semantic graph machinery exists, but the UI does **not yet** make the source’s concepts and their relationships the default visible experience. That is the precise gap this refactor closes.

## Current implementation issues and bug pointers

| Priority | Issue | Evidence | Required correction |
| --- | --- | --- | --- |
| P0 | Source defaults to structural coverage, not its semantic concepts/relationships. | `renderProjection()` sends `source` focus to `renderCoverage()` in `renderers.js:501-512`; structural rows are emitted in `evidence_graph.py:810-853`. | Add a Source Overview projection; retain coverage only as Structure mode. |
| P0 | `100%` means weighted source processing, not library/knowledge completeness. | `completion_ratio` is calculated from completed leaf weight in `evidence_graph.py:854-904` and rendered without qualification in `app.js:63-71` and `renderers.js:189-220`. | Rename to `Ingestion coverage`; add semantic-yield and cross-source-availability metrics. |
| P0 | One-source Library looks empty and does not explain the next valuable action. | `renderLibrary()` only renders source cards in `renderers.js:179-227`. | Add the low-density Library is warming up state. |
| P1 | Structure labels collapse into unreadable fragments such as `blo…`. | Width-driven truncation is in `renderers.js:39-42` and `250-279`. | Aggregate small siblings rather than render them individually. |
| P1 | Graph layout uses array-order radial positioning and straight, unbounded edges. | `graphPositions()` at `renderers.js:282-300`; edges are SVG lines at `330-368`. | Use deterministic grouped layout, curved paths, and the 12-curve focused-graph limit. |
| P1 | Inspector and metrics begin from generic/mechanical terminology. | Generic inspector is in `index.html:71-75`; metric labels are mechanically generated in `app.js:49-71`. | Use context-specific proof guidance and a curated metric registry. |
| P2 | Inspector permanently consumes space even when it has no meaningful selection. | Two-column layout is always reserved in `styles.css:226-267`. | Allow collapse in Library/low-density states. |
| P2 | Errors offer no recovery route. | Error text replaces loading state in `app.js:159-176` and `386-405`. | Add Retry and Return to Library actions with error category. |

## Refactor boundaries

- Reuse the existing loopback server, read-only contract, provenance model, source deep links, and accessibility foundation.
- Do not alter canonical ingestion, relationship semantics, source storage, or the security policy during this UI refactor.
- Add summary data in `evidence_graph.py` only where rendering it in the browser would duplicate database/business logic.

## Existing implementation facts

- Library cards are produced by `renderLibrary()` in `plugins/strategy-intelligence/ui/evidence-graph/renderers.js:179-227`.
- Source focus always produces a structural coverage map through `renderProjection()` at `renderers.js:501-512`.
- Source coverage returns structural-node rows and computes `completion_ratio` from weighted leaf processing in `plugins/strategy-intelligence/scripts/evidence_graph.py:761-905`.
- The existing object focus, inspector, source deep-link, and provenance fields already support a semantic/evidence view; they must remain intact (`app.js:210-405`, `renderers.js:70-176`).
- Existing UI and read-model coverage lives in `plugins/strategy-intelligence/tests/test_evidence_graph_ui.py` and `plugins/strategy-intelligence/tests/test_evidence_graph_read_model.py`.

## Acceptance criteria

1. The library with one source displays a purposeful low-density state with the exact distinction between ingestion coverage and cross-source evidence; it does not render an otherwise empty canvas.
2. Every visible generic `Completion Ratio` label becomes `Ingestion coverage` (or an equally explicit label), and its help text states that it measures processed source text, not knowledge completeness.
3. Opening a source defaults to Overview mode, showing semantic clusters or a truthful “no semantic objects yet” state. Structure is available only by an explicit mode control.
4. Structure mode continues to show all source coverage states without rendering sibling labels below a 64px available width; small siblings are aggregated into an accessible summary control.
5. Selecting a concept, structure item, or graph edge shows exact evidence and source deep links in the inspector. Direct versus derived relationships remain visibly and textually distinct.
6. Library, Source Overview, Concepts, Structure, Evidence, selection, no-objects, no-connections, loading, and recoverable-error states are keyboard reachable and tested.
7. The source summary projection, UI code, and tests preserve the existing no-network, loopback-only, no-unsafe-HTML requirements.
8. Rendering remains bounded by the existing 500-visible-node contract; no new graph runtime dependency is introduced.
9. Every visible graph curve has an explicit evidence-bearing purpose, direct/derived treatment, keyboard-accessible relationship label, and no more than 12 visible curves in a focused graph.

## Implementation steps

### 1. Define semantic summary data for a source

**Files:** `plugins/strategy-intelligence/scripts/evidence_graph.py`, `plugins/strategy-intelligence/tests/test_evidence_graph_read_model.py`

- Add a read-only `source_overview()` projection, or add an explicit `view=overview` variant to `source_coverage()`. It should return source metadata, ingestion coverage, semantic yield counts, unresolved counts, 3–8 ordered semantic clusters, and representative evidence excerpts/actions.
- Build clusters exclusively from canonical object/evidence records and source anchors. Do not infer relationships or create persisted facts inside the UI layer.
- Return an explicit `cross_source_state`: `unavailable_one_source`, `available`, or `no_evidence_backed_overlap`.
- Preserve `source_coverage()` unchanged as the Structure/audit projection to avoid breaking existing routes and tests.
- Add fixture cases for: fully processed one source with objects; fully processed one source with no objects; multi-source library with and without evidence-backed overlap; mixed/ambiguous source coverage.

### 2. Expose the new view safely from the observer server

**Files:** `plugins/strategy-intelligence/scripts/evidence_graph_server.py`, `plugins/strategy-intelligence/tests/test_evidence_graph_server.py`

- Extend `/api/focus` with a validated `view` parameter only for `kind=source`; reject unsupported views with the existing `EvidenceGraphError` path.
- Keep the existing `/api/source/{revision}/coverage` endpoint as an audit-compatible alias for Structure mode.
- Add request/response tests for Overview and Structure, including no canonical database mutation and loopback security headers.

### 3. Introduce explicit view state and truthful metric vocabulary

**Files:** `plugins/strategy-intelligence/ui/evidence-graph/index.html`, `plugins/strategy-intelligence/ui/evidence-graph/app.js`, `plugins/strategy-intelligence/ui/evidence-graph/styles.css`, `plugins/strategy-intelligence/tests/test_evidence_graph_ui.py`

- Add source-level mode controls: Overview, Concepts, Structure, Evidence. Store the active view in client state and reset it predictably when focus changes.
- Replace automatic snake-case metric labels with a curated display registry. Surface only meaningful metrics on each page and provide concise definition text where ambiguity matters.
- Add a contextual empty inspector state and a recoverable error component with Retry and Return to Library actions.
- Allow the inspector rail to collapse on Library and low-density states, while maintaining a stable two-column evidence-work layout for Concept/Structure/Evidence modes.

### 4. Build the library and source-overview presentations

**Files:** `plugins/strategy-intelligence/ui/evidence-graph/renderers.js`, `plugins/strategy-intelligence/ui/evidence-graph/styles.css`, `plugins/strategy-intelligence/tests/test_evidence_graph_ui.py`

- Replace `renderLibrary()`’s canvas-only source-card output with a collection overview that supports a purpose-built one-source low-density panel and expandable source cards.
- Implement `renderSourceOverview()` using semantic cluster cards, semantic-yield summary, a representative evidence preview, and explicit next actions.
- Each card must use full accessible labels and expose its exact count/status; no important information can exist only in a title attribute or colour.
- On empty semantic yield, show the truthful no-objects state with `Audit source structure` and `Open source evidence`, not a fake graph.

### 5. Make the specialised visual modes legible

**Files:** `plugins/strategy-intelligence/ui/evidence-graph/renderers.js`, `plugins/strategy-intelligence/ui/evidence-graph/styles.css`

- Retain `renderCoverage()` solely for Structure mode. Aggregate sub-64px sibling nodes by parent and let the aggregate open a list/inspector summary; do not render unreadable “blo…” labels.
- Keep `renderGraph()` for Concepts and retrieval focus. Replace array-order radial placement with a deterministic grouped arrangement: selected object centre, relation-type bands around it, and evidence stacks directly beneath the related object.
- Replace straight SVG edge lines with deterministic curved SVG paths. Curves bow away from the centre, avoid node/label collisions, and use a stable relation-type offset so the same focus does not jump between reloads.
- Render at most 12 direct/evidence-backed relationship curves. Rank direct relationships before derived paths; include an accessible `+N more relationships` control rather than rendering a global hairball.
- Preserve all existing direct/derived, directional, polarity, and truncation encodings; add a visible legend. Curve width may encode evidence-anchor count in three labelled tiers, never confidence or truth.
- Add hover preview, click-to-inspect, Enter-to-focus-neighbour, and keyboard focus labels that state relation, provenance, direction, and evidence count.
- Implement `renderEvidence()` as the source-mode list visual, grouped by structural section and linked to exact local source evidence.

### 6. Tighten the inspector and interaction model

**Files:** `plugins/strategy-intelligence/ui/evidence-graph/app.js`, `plugins/strategy-intelligence/ui/evidence-graph/renderers.js`, `plugins/strategy-intelligence/ui/evidence-graph/styles.css`

- Replace raw field-first inspector rendering with object-specific templates: Concept, Structural section, Evidence stack, and Relationship path.
- Retain a collapsed Technical details disclosure for raw payload fields useful in audit/debugging.
- Preserve `trustedEvidenceHref()` and the same safe text-rendering model; never use `innerHTML`.
- Implement single-click inspection, Enter to focus, Escape to close/collapse inspector, and a keyboard-reachable mode switcher with selected state announced.

### 7. Validate behaviour, performance boundaries, and accessibility

**Files:** `plugins/strategy-intelligence/tests/test_evidence_graph_read_model.py`, `plugins/strategy-intelligence/tests/test_evidence_graph_server.py`, `plugins/strategy-intelligence/tests/test_evidence_graph_ui.py`, new focused fixtures if necessary

- Extend deterministic read-model tests for the overview payload’s counts, excerpt anchors, cross-source state, and no-object state.
- Extend server tests for the new source-view route/validation, preserving source-path safety and no database writes.
- Replace brittle string-only UI assertions where appropriate with DOM-level tests if the local test setup allows it; otherwise add focused static assertions for modes, controls, labels, and accessibility semantics.
- Run the targeted test modules, then `plugins/strategy-intelligence/tests/run_regression.py`. Capture screenshots manually or with the available local visual tooling at desktop and 900px breakpoint for the acceptance states.

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Semantic clusters become a second, unauditable interpretation layer. | Derive them only from canonical objects, evidence, and registered relationships; show evidence count and deep links for each cluster. |
| One-source Overview has little content. | Treat the low-density state as a first-class screen with precise next actions, never as an empty graph. |
| Existing coverage/audit users lose visibility. | Preserve the coverage response and make Structure mode directly addressable. |
| New UI logic duplicates SQL/business rules. | Put summary construction in `evidence_graph.py`; browser code only renders the returned contract. |
| Graph readability degrades with growth. | Keep overview/card aggregation as default and honour the 500-visible-node cap in graph modes. |
| Relationship curves become decorative or imply unsupported synthesis. | Render only direct evidence-backed curves by default; label derived paths; use curves only for supported source, object, or retrieval relationships. |
| Accessibility regresses as modes are introduced. | Test button/tab semantics, selected states, inspector announcements, keyboard actions, focus visibility, and reduced motion. |

## Verification steps

1. Run:

   ```bash
   python3 -m unittest \
     plugins/strategy-intelligence/tests/test_evidence_graph_read_model.py \
     plugins/strategy-intelligence/tests/test_evidence_graph_server.py \
     plugins/strategy-intelligence/tests/test_evidence_graph_ui.py
   ```

2. Run the full deterministic regression command from `plugins/strategy-intelligence/tests/run_regression.py`.
3. Start the local observer with a one-source library and verify all four Source modes plus the Library low-density state. Repeat against the multi-source fixture.
4. Keyboard check: Tab through mode controls and visible items; Enter focuses; Space inspects; Escape closes inspector; focus remains visible at every step.
5. Inspect one direct relationship, one derived relationship, and one excerpt. Confirm provenance, rule ID where applicable, and correct local source fragment link.
6. Test at desktop width and <=900px: controls remain usable, inspector stacks/drawers correctly, and labels do not fall back to unreadable fragments.
7. Visual graph check: verify direct, derived, qualifying, and cross-source (when fixture data supports it) curves; confirm the 12-curve limit, `+N more relationships` control, no curves through labels/nodes, and accessible curve descriptions.

## Stop condition

The refactor is complete when the eight acceptance criteria pass, all targeted and full regression tests pass, and desktop/tablet screenshots demonstrate that one source reads as a clear, honest, useful starting library rather than an empty canvas or a sea of structural blocks.
