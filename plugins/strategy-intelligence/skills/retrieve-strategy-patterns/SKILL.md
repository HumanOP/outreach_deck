---
name: retrieve-strategy-patterns
description: Retrieve canonical Strategy Intelligence object versions or execute an explicit constrained graph query with exact evidence locators, portable source links, and reproducible traces.
---

# Retrieve Strategy Patterns

Resolve the library root from the request or `STRATEGY_INTELLIGENCE_ROOT`. Use
only `strategy_cli.py query --library-root <library-root>`; do not issue ad hoc
SQL.

Create a `strategy-query` request:

```json
{
  "contract_version": "5.0",
  "operation": "query",
  "query": "mechanism, decision context, and constraint",
  "context": {
    "decision": "what must be decided",
    "company_stage": "optional"
  },
  "limit": 5,
  "candidate_limit": 50,
  "trace_mode": "ephemeral",
  "filters": {
    "object_types": [],
    "claim_types": [],
    "thinker_ids": [],
    "ontology_term_version_ids": [],
    "min_confidence": 0.0
  },
  "temporal_mode": null,
  "temporal_anchor": null
}
```

For an explicit relationship, comparison, ontology, or evolution request, add
one closed `graph_query` object with resolved IDs, intent, constraints, evidence
policy, graph policy, and output policy. The query router must produce the
validated plan; never send ad hoc SQL or an unvalidated traversal. An explicit
graph request must return its constrained result or structured abstention and
must not silently broaden into hybrid retrieval. Ordinary text requests keep
the hybrid retrieval fallback.

All traversal is registry-governed and bounded by validated hop, node, edge,
path, temporal, version, and evidence constraints. Keep direct canonical edges
distinct from labeled inverse, symmetric, or path-derived views. Every derived
item names its rule and supporting canonical relationship IDs; it is a
read-time result and must never be silently committed.

Use `trace_mode: debug` only when the caller needs a persisted explanation and
`bookmark` only for a durable reviewed trace. Optional `as_of.valid_at` and
`as_of.recorded_at` apply to time-aware questions; never imply a framework had
a validity interval unless evidence supports it.

For time-aware queries, set `temporal_mode` and `temporal_anchor` from the
user's natural language temporal intent. Valid modes: `before`, `after`,
`around`, `evolution`, `latest`, `earliest`. The anchor is a year or date
string (e.g. `"2010"` or `"2010-06"`).

Return the contract response unchanged. Object cards carry source, revision,
structural-node, anchor, exact excerpt, text offsets, element range, portable
local HTML-fragment href, and speaker/timestamp provenance. Graph results carry
direct or
derived path status, supporting edge IDs, derivation rules, temporal and budget
qualifiers, validation, and structured abstention. Relevance is not evidentiary
confidence.
