# Research and quality rules

## Parallel lanes

Run five independent lanes when tools and source access permit:

1. `company-founder`: mission, stage, economics, product portfolio, founder beliefs, repeated priorities, hiring signals.
2. `market-competition`: market shifts, buyer behavior, direct and indirect alternatives, pricing, positioning, strategic whitespace.
3. `product-user`: product workflows, onboarding, activation, retention friction, user pain, switching reasons, unexpected use.
4. `growth-gtm`: acquisition, activation, retention, expansion, pricing, sales motion, partnerships and distribution.
5. `operations`: support, organization, internal workflow, tooling, dependencies and automation leverage.

Each lane produces company-scoped sources, revisions, evidence, typed claims,
freshness, and verification records. The leader serializes validated batches
into the root workspace database. Merge only after every lane is complete or
explicitly marked blocked with a reason.

Choose the lane's actual source mix from `source-routing.md` and its one
lane-specific guide. The routing table is a decision aid, not a checklist:
prioritize sources that can change the case thesis, opportunity, or operating
plan.

## Evidence bar

- Prefer primary sources and direct product observation.
- Reuse a cited company source when its freshness and verification still cover
  the current decision; otherwise add a new source revision.
- Date facts by the underlying observation, not only the webpage date.
- Preserve disagreements and incentives.
- Search for the strongest counterevidence before finalizing the thesis.
- Use confidence labels that reflect the evidence; do not smooth thin evidence into fluent certainty.
- Record the observation date and distinguish current state from historical
  claims, launch-period positioning, and stale directory profiles.

## Company-specific kill test

Apply this to every major claim, opportunity, story title, and recommendation:

> Could this appear unchanged in a deck for the nearest competitor?

If yes, add company-specific evidence, name the actual mechanism, or remove it.

Before the three-card gate, create an immutable company snapshot and bind the
role case to it. Assess every candidate only against evidence present in that
snapshot. Record an explicit reason for every rejected candidate. Do not convert
these judgments into synthetic numeric scores.

## Artifact quality

- One audience-facing claim per slide or section.
- Takeaway titles carry the story when read alone.
- Charts answer a named question and use traceable data.
- Never fabricate quotes, metrics, logos, testimonials, screenshots, or outcomes.
- Render the final artifact, inspect every page at full size, and repair overlap, clipping, wrapping, placeholder, citation, and data defects before the montage gate.

Review findings remain case-scoped in the workspace database as compact QA
records, not a separate pass-log document. The rendered montage's blocking count
must match unresolved blocking QA findings.

## Method sources

The rubric-first review, evidence attachment, distinct-candidate, and company-substitution patterns are adapted from the MIT-licensed [Frontier](https://github.com/apoorvjain25/frontier) methodology. Experiment/readback and structured marketing-analysis ideas were informed by the MIT-licensed [AI Marketing Skills](https://github.com/ericosiu/ai-marketing-skills) library. This plugin supplies its own storage, contracts, orchestration, and tests.
