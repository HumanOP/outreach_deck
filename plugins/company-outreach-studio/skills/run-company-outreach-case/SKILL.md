---
name: run-company-outreach-case
description: Orchestrate an evidence-backed company hiring deck or two-pager from a minimal company-and-role request through automatically routed research, optional strategy retrieval, opportunity selection, operator planning, artifact production, and review. Use when the user wants the complete Company Outreach Studio workflow rather than one stage; do not require them to specify sources, output paths, delegation, or internal skills.
---

# Run Company Outreach Case

Treat the directory two levels above this file as `<plugin-root>`. Keep all
working state in one Company Workspace database. Do not create a trail of
narrative process documents.

## User contract

The minimum usable request is a company and target role. Do not require the user
to name research lanes, delegation, Strategy Intelligence, a source folder, or an
output folder.

- Infer `deck` or `two-pager` from the request; default to `deck`.
- Default to public research. Treat attached or named local files as optional,
  additional evidence and inspect them without asking for a source folder.
- Default the Company Workspace to `<workspace-root>/`, with
  `<workspace-root>/company-workspace.sqlite3` and
  `<workspace-root>/workspace.json`.
- Keep company files only in
  `<workspace-root>/companies/<company-slug>/inputs/` and `outputs/`.
  Ask about destination only when no writable workspace can be identified or the
  user explicitly wants another location.
- Infer low-risk details. Ask only when the company identity, target role, or a
  consequential scope choice remains genuinely ambiguous.

## Start

1. Initialize or validate the workspace with `workspace_store.py init-workspace`,
   then initialize the company with `init-company`.
2. Capture supplied files with `capture-input`. This copies them into the
   company's `inputs/` directory, records provenance and company/case scope, and
   never moves or alters the original.
3. Inspect company-level lane state, freshness, and verification. Reuse current
   baseline intelligence; refresh only stale, missing, disputed, or
   decision-critical material.
4. Read `<plugin-root>/references/case-model.md`,
   `research-and-quality.md`, and `gates-and-integration.md`.

## Run the pipeline

Execute the stages in this order:

1. `research-company-evidence`
2. `synthesize-company-thesis`
3. Create an immutable company snapshot, then initialize the role case against
   exactly that snapshot.
4. Route an optional Strategy Query exchange when the case has a
   decision-relevant strategy question.
5. `develop-strategic-opportunities`
6. `design-operator-plan`
7. `compose-outreach-artifact`
8. `review-outreach-artifact`

Research and the company thesis are reusable company intelligence. Strategy
retrieval, opportunities, plans, artifacts, and QA are case-specific. A later
case may reuse a still-current company snapshot; a refresh creates a new
snapshot without changing any earlier case.

Automatically delegate the five research lanes to independent agents when that
capability is available; the user never needs to request delegation. Give every
agent a bounded lane, the shared workspace path, and exclusive ownership of its
lane. The leader integrates database writes, resolves overlap, and owns
verification.
Without independent agents, execute the same lanes with parallel retrieval calls
where safe, then sequentially where necessary.

## Interaction boundary

Pause only at the three gates defined in `schemas/user-gates.schema.json`:

1. exactly three opportunity cards;
2. story-spine titles;
3. rendered montage.

Record every presentation or decision with `record-gate`. Do not add discovery, research, copy, styling, or final-send approval gates. Continue automatically between gates.

## Optional strategy input

Strategy Intelligence is an optional enhancement, not a required user choice.
After the company thesis exists, automatically use `retrieve-strategy-patterns`
only when that skill is available, its library resolves, and the case contains a
mechanism, sequencing, positioning, or tradeoff question that would benefit from
documented strategy patterns. Skip it for fact retrieval, an empty library, or
weak relevance. Do not ask the user to repeat “use Strategy Intelligence.”

Create the request with `workspace_store.py make-strategy-query`; it formats and
captures the case-scoped JSON automatically. Exchange only JSON files conforming
to `<plugin-root>/schemas/strategy-query.schema.json`. Validate and capture
the response with `capture-strategy-response`, inspect its status, execution
kind, validation, and abstention, then use returned canonical knowledge objects
only as case context. For an explicit relationship, contradiction, evolution,
or evidence-path question, pass a closed graph-query JSON file through
`make-strategy-query --graph-query`; do not construct SQL. Never read another
plugin's database and never make Strategy Intelligence a prerequisite for
completing the case.

Preserve each strategy evidence item's exact local canonical HTML-fragment
action. Keep direct canonical edges distinct from labeled, noncommitted derived
paths. Use a graph result only when its derivation rule, supporting relationship
IDs, evidence, traversal budget, and truncation state are present and valid.
Never promote a derived strategy path into company evidence.

## Stop condition

Finish when the artifact is rendered, the montage has zero blocking findings,
the final gate is approved, and `workspace_store.py status` confirms the
case-scoped state. Do not send outreach, update a CRM, collect telemetry, or
fabricate missing metrics.
