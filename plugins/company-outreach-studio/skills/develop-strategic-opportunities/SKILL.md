---
name: develop-strategic-opportunities
description: Generate and select three evidence-backed, company-specific strategic opportunities for a founder-office or product-strategy outreach artifact. Use after a company thesis exists and before operator planning.
---

# Develop Strategic Opportunities

Read `<plugin-root>/references/research-and-quality.md` and `gates-and-integration.md`.

## Generate candidates

Create several candidates privately, then retain exactly three that differ in leverage mechanism. Each must include:

- category;
- a specific business or user tension;
- a causal leverage mechanism;
- why it matters and why now;
- an evidence-bounded impact case;
- difficulty, founder alignment, novelty, and execution demonstrability as short qualitative narratives;
- the main tradeoff;
- supporting evidence IDs;
- evidence strength as `strong`, `mixed`, or `thin`;
- the biggest uncertainty;
- the nearest competitor and why the idea is specific to this company.

Apply the kill test: **Could this appear unchanged in a deck for the nearest competitor?** Reject or rewrite any candidate that could. Record broad candidates with `add-opportunity`; rejected candidates require an explicit rejection reason, while the three retained candidates use the `finalist` disposition. Pass `--kill-test-passed` only when the written specificity answer is convincing. Never use invented numeric scores.

Before generating candidates, use the case-scoped Strategy Query response
when the orchestrator captured one and its status, validation, and abstention
permit use. Its canonical objects may suggest a
mechanism, sequence, tradeoff, example, anti-example, or contraindication. They
never establish a company condition. Link every company-specific premise to
evidence present in the case's immutable company snapshot, label new application
logic as a hypothesis or inference, and reject a strategy object whose
applicability, contraindications, relationships, or sourced evidence do not fit
the case. Preserve exact local HTML-fragment actions for strategy citations.
Treat registry-governed derived paths as labeled noncommitted context; require
their derivation rules, supporting canonical relationship IDs, evidence, and
truncation state.

## Gate 1: three opportunity cards

Create a JSON payload conforming to `schemas/user-gates.schema.json` with exactly three cards and one recommendation. Record it as `presented`, show the cards compactly, and pause.

On the user's decision, record `approved` or `revision_requested`. If approved, run `choose-opportunity` for the selected card. Do not add another selection gate.

## Stop condition

Finish when one kill-tested opportunity from the approved three cards is stored as selected. Hand off the selected mechanism, evidence, and uncertainty to `design-operator-plan`.
