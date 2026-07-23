# Gates and strategy integration

## The only three user gates

1. **Opportunity cards:** show exactly three cards. Each contains a title, leverage mechanism, evidence strength, strongest evidence, and biggest uncertainty. Recommend one. Do not show an internal research report or invented score.
2. **Story spine:** show only the proposed slide or page titles, plus concise evidence-gap flags. Do not render the artifact before approval.
3. **Rendered montage:** show the montage after full-size QA. Ask for comments by slide or page number.

All other reviews are internal. Routine progress updates are not approval gates.

Record gate payloads with the immutable gate-event commands (preferred):

```bash
python3 scripts/workspace_store.py present-gate-event \
  --workspace <workspace-root> \
  --case-id <case-id> \
  --payload <gate.json>
```

Record the user's decision against the presentation event:

```bash
python3 scripts/workspace_store.py decide-gate-event \
  --workspace <workspace-root> \
  --case-id <case-id> \
  --presentation-event-id <event-id> \
  --decision approved
```

Gate events are immutable: each presentation and decision is an append-only record
with a payload hash. A presentation can receive at most one decision. Inspect the
full audit trail with `get-gate-history`.

The legacy `record-gate` command remains available for backward compatibility but
new workflows should use the immutable event model.

Gate order is enforced: opportunity cards, then story spine, then rendered montage.

## Optional strategy snapshot

The two plugins share a duplicated, versioned file contract at
`schemas/strategy-query.schema.json`. They do not share storage; Strategy
Query is their only exchange contract.

This integration is routed internally. The user does not need to name the
strategy skill or library on each case.

1. Finish reusable company research and thesis synthesis, create an immutable
   company snapshot, and initialize the role case against it.
2. Identify one concrete mechanism, sequencing, positioning, or tradeoff
   question that matters to that case.
3. If `retrieve-strategy-patterns` is available and its normal library path
   resolves, create and capture the request automatically:

```bash
python3 scripts/workspace_store.py make-strategy-query \
  --workspace <workspace-root> \
  --case-id <case-id> \
  --query "<concrete decision question>" \
  --context "<case context>" \
  --desired-lens <lens>
```

4. Request three to five canonical knowledge objects through the public
   retrieval skill. For an explicit relationship, contradiction, evolution, or
   evidence-path question, pass a closed `graph_query` object through
   `make-strategy-query --graph-query <graph-query.json>`; do not construct SQL
   or read Strategy storage.
5. Receive an `operation: "query"` response and validate and capture it:

```bash
python3 scripts/workspace_store.py capture-strategy-response \
  --workspace <workspace-root> \
  --case-id <case-id> \
  --request <captured-strategy-query.json> \
  --input <strategy-response.json>
```

The Strategy Intelligence exchange remains file-only and does not change the
company snapshot. Import or record strategy material as case-specific supporting
context; never promote it into company facts.

Read the captured JSON file directly after validating it against the shared
schema. Check `status`, `execution_kind`, `validation`, and `abstention` before
using any result. Evidence must retain its exact local canonical HTML-fragment
action. Treat direct canonical edges separately from labeled read-time derived
paths; a derived path must name its rule and supporting relationship IDs and
must never become a company fact. Accept graph results only when their traversal
is registry-governed, budget-bounded, evidence-resolving, and explicit about
truncation. Do not use ad hoc SQL or another plugin's database to consume
strategy material.

Skip the integration without a user-facing approval gate when the capability is
unavailable, the library is empty, or no retrieved object clears applicability,
contraindication, relationship, and evidence checks. Company Outreach Studio
must remain fully functional by itself.

Required contract and integration regression tests are deterministic and make
no model, embedding, API, or network calls.
