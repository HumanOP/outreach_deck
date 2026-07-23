---
name: research-company-evidence
description: Research a target company across founder, market, product, user, growth, SEO/AEO, financial, community, and operating signals while preserving source provenance. Use for the evidence-gathering stage of a company outreach deck or two-pager, with automatic source routing across official sites, social channels, podcasts, filings, product communities, review platforms, search, directories, and relevant forums.
---

# Research Company Evidence

Read `<plugin-root>/references/case-model.md`,
`research-and-quality.md`, and `source-routing.md`, where `<plugin-root>` is two
levels above this file. Each lane must then read only its matching guide:
`source-company-founder.md`, `source-market-competition.md`,
`source-product-user.md`, `source-growth-gtm.md`, or `source-operations.md`.
Do not load every lane guide into every agent and do not search every platform
mechanically.

## Work in parallel

Run five independent lanes:

- `company-founder`: mission, founder language, hiring signals, chronology, constraints.
- `market-competition`: category structure, substitutes, competitors, timing.
- `product-user`: product surface, user journey, complaints, unmet jobs.
- `growth-gtm`: acquisition loops, channels, distribution, partnerships, pricing, monetization.
- `operations`: organization, processes, tooling, dependencies, and execution bottlenecks.

Mark each company intelligence lane `in_progress` before retrieval and
`complete` or `blocked` after it. Each lane owns only its finding batch; the
leader owns workspace-database writes.

When independent agents are available, dispatch these lanes automatically. The
leader supplies the company identity, relevant local files, routing index, and
one lane guide. Each agent returns a compact structured finding batch with
source provenance, evidence, typed claims, and material unknowns. The leader
commits those batches to the root Company Workspace SQLite database serially to
avoid write contention; agents do not write concurrently.

Prefer `submit-lane-batch` for atomic whole-lane commits: it validates all
records and cross-references before writing, rejects dangling or duplicate IDs,
and commits sources, revisions, evidence, claims, links, freshness, and
verification in one transaction. Use individual commands (`add-source`,
`add-source-revision`, etc.) only for targeted repairs.

## Capture evidence

For every usable source:

1. Add the company-scoped source with title, type, locator, and publisher/date.
2. Add an immutable source revision for each retrieval or supplied snapshot.
3. Add company-scoped evidence items against a specific revision.
4. Add company-scoped typed claims:
   - `fact` only with evidence IDs;
   - `assumption` with a validation plan;
   - `hypothesis` with a falsifier;
   - `unknown` with a resolution path.

Use `python3 <plugin-root>/scripts/workspace_store.py <command> --help` for exact
arguments. Record freshness and verification separately from the claim itself.
Evidence is not itself a claim. Do not turn inference into fact or manufacture
a score.

## Source discipline

Start with official and first-party material, then choose the highest-yield
product, community, financial, search, or directory surfaces from
`source-routing.md`. Use community and visibility surfaces as signals to
investigate, not automatic proof. Trace AEO answers, search snippets, and
aggregator claims back to their underlying sources before storing facts.

Preserve disagreements instead of averaging them away. For transcripts supplied
by the user, cite the file and line, timestamp, or speaker turn. Search for
counterevidence and stop when the lane's decision-relevant questions are
supported, contradicted, or explicitly stored as unknowns.

Do not pause for approval. End with compact company-level lane summaries,
freshness and verification records, and a concise list of material unknowns.
