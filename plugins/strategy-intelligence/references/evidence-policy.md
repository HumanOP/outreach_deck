# Strategy Intelligence evidence policy

## Durable versus derived

The durable compatibility boundary is the normalized, self-contained canonical
semantic HTML plus approved assets, source identity/date metadata, hashes, and
human-reviewed curation. Structural nodes, proposals, canonical objects,
ontology mappings, graph edges, search projections, and retrieval traces are
versioned interpretations that can be rebuilt.

Every source revision is immutable and stored both in SQLite and under
`sources/<source-id>/<revision-id>/<revision-id>.html` with the same document
SHA-256. Registered assets live inside that revision directory with their own
SHA-256 and byte size. A deterministic reading-order text projection has a
separate text SHA-256. Temporary EPUB, VTT, and provider sidecars are not
durable after verified conversion.

Portable source-bundle manifests record and verify document, text, revision,
structure, anchor, and asset-manifest hashes. A clean rebuild derives structure
and anchors again from canonical HTML and must reproduce their IDs and hashes;
it never trusts exported derived rows.

## Provenance units

- A **structural node** preserves document → chapter → section → subsection →
  block hierarchy and reading order.
- An **anchor** is an exact structural or semantic span inside one immutable
  revision. Scheduling ranges are bounded for processing but are never
  canonical knowledge.
- A **knowledge object** is one reusable framework, principle, mechanism,
  tactic, example, anti-example, limitation, qualification, or position
  context.
- Repeated evidence attaches to an existing object. Create a new object version
  only for a material change; preserve genuine contradiction instead of
  averaging it away.

## Semantic boundary

The LLM proposes; deterministic code validates and commits. Each ordinary
structural work unit receives one primary semantic read. Proposal validation
must verify:

- proposal schema and allowed types;
- referenced processing unit, revision, structural node, and anchor;
- verbatim evidence excerpt;
- object/version/relationship endpoints;
- thinker attribution;
- temporal precision and evidence;
- ontology mapping constraints;
- deterministic payload hash.

Canonical application is one SQLite transaction. Ambiguous identity,
contradiction, or ontology placement remains unresolved for review; it is never
silently forced.

Models receive bounded readable text and trusted locators, never the canonical
HTML document or arbitrary raw publisher markup.
Markdown and plain-text inputs are normalized deterministically before
ingestion. Arbitrary supplied HTML is not accepted as trusted canonical input.
The proposal envelope is the only semantic write proposal contract.

## Claim and confidence rules

Every retained claim is one of:

- `statement`: directly stated by the source;
- `synthesis`: combines compatible sourced statements;
- `inference`: useful reasoning not directly stated.

Confidence measures evidentiary support, not relevance or predicted outcome.
Every object, relationship, position, mapping, and temporal assertion must
retain exact evidence or be explicitly system-derived where the schema permits.

## Ontology and graph rules

Ontology is many-to-many, versioned, open-world, and optional. Missing mapping
means unknown, not false. Embedding or semantic similarity never auto-merges
objects or ontology terms. Do not create nodes for every noun phrase, mention,
paragraph, tag, or inferred triple. Repeated mentions are evidence; aliases are
index entries.

Only registry-approved typed relationships enter the active graph. Do not
materialize transitive closure or all-pairs similarity. Traversal follows the
registry's direction and derivation rules, stays within the validated query
plan's budgets and hard hop cap, and starts from a direct retrieval signal or
explicit canonical seed. Direct edges and mechanically derived paths are
labeled separately. Derived paths name their rule and supporting relationship
IDs and are never silently committed as canonical facts.

## Time rules

Keep publication time, source event time, valid time, and recorded time
separate. Filesystem modification time is only an observation. A dated source
proves a thinker expressed a position then; it does not establish when the
position began or ended.

Use half-open valid intervals `[valid_from, valid_to)` only when evidence
supports duration. Never infer an exact date from a vague cue, infer abandonment
from silence, or invalidate a framework merely because a later qualification
exists.

## Retrieval and review

`strategy-query` combines exact/alias, FTS5/BM25, ontology, bounded graph,
and diversity signals. Returned object cards remain unique by canonical object
version. A trace explains selection; it does not prove truth. Dense embeddings,
learned reranking, and additional graph boosts remain disabled until labeled
evaluation demonstrates unique improvement without harming exact-term
precision.

Every returned evidence item resolves to an exact local canonical HTML fragment
through trusted revision and element identity. A result without permitted,
resolvable evidence is rejected or explicitly abstains. Strategy Query is
the only public query contract.

## Library isolation

Use one library root with:

- `strategy-library.sqlite3`
- recoverable `library.json`
- `sources/`

Do not create `data/` or another database. Resolve an explicit root first,
then `STRATEGY_INTELLIGENCE_ROOT`. The local Evidence Graph is
read-only and loopback-only. External graph exports never write back.
Every stateful CLI command receives the chosen root through `--library-root`.

Required regression verification uses deterministic local fixtures, makes no
model, embedding, API, or network calls, and is safe to rerun.
