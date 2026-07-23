# Company Workspace model

Use one plugin-owned SQLite database at
`<workspace-root>/company-workspace.sqlite3`. A sibling `workspace.json` marker
identifies the workspace and database contract. Company directories contain only
`companies/<slug>/inputs/` and `outputs/`.

## Scope boundary

Baseline intelligence is reusable company state:

- five research-lane summaries;
- sources and immutable source revisions;
- evidence, typed claims, and their preserved claim-to-evidence links;
- freshness and verification records;
- captured company inputs.

Role cases are decision state:

- one target role and artifact format;
- one immutable company snapshot;
- a case-stage progression (research → synthesis → snapshot → case_init →
  strategy_retrieval → opportunity_generation → opportunity_presentation →
  operator_plan → story_spine → artifact_composition → qa_review → final_approval);
- opportunities with full scoring fields and evidence links;
- operator plans with decisions, phases, experiments, risks, and version history;
- immutable gate events (presentation, decision) with payload hashes;
- strategy application records linking retrieved objects to case decisions;
- rendered artifacts with computed digests and QA findings;
- optional case-scoped captured inputs.

Never attach baseline evidence or claims directly to a role case. Refresh the
company record, create a new immutable snapshot, and link new cases to that
snapshot. Existing cases keep their original snapshot.

## Evidence and claim types

- **Evidence** is a directly inspectable excerpt, observation, metric,
  screenshot locator, or product interaction attached to one source revision.
- **Fact** is externally verifiable and requires linked evidence.
- **Assumption** stores the cheapest validation plan.
- **Hypothesis** stores an observation that would falsify it.
- **Unknown** stores the next resolution path.
- **Freshness** states whether a source, evidence item, or claim is still current.
- **Verification** records how and when a subject was checked and whether it was
  verified, disputed, or remains unverified.

Never use evidence as a synonym for conclusion. Never upgrade an assumption or
hypothesis to fact without linking new evidence.

## Provenance and revisions

For each source capture its canonical locator, title, source type, publisher, and
publication date when known. For every retrieval or supplied snapshot, add a
source revision with access time, content hash when available, durable snapshot
path when available, and a short note.

Evidence points to an exact revision and the finest useful locator: page,
heading, timestamp, line, UI state, query, or screenshot.

## Inputs and outputs

Capture named or attached files with `workspace_store.py capture-input`. The
command copies bytes into the company `inputs/` directory, stores the original
and copied paths, hash, size, timestamp, and company/case scope, and leaves the
original unchanged.

All produced deck, two-pager, and montage files belong under the company's
`outputs/` directory. Artifact records remain case-scoped.

## Local boundary

Company Outreach Studio owns the workspace database. Optional strategy material
enters only through the versioned JSON response contract. Never open another
plugin's database.
