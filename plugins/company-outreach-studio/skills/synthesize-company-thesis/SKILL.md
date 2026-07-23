---
name: synthesize-company-thesis
description: Convert researched evidence into a concise company thesis, tensions, and decision-relevant unknowns without overstating certainty. Use after the five company research lanes are complete.
---

# Synthesize Company Thesis

Read `<plugin-root>/references/case-model.md` and inspect company intelligence
status. Do not synthesize until all five company-level research lanes are
`complete` or explicitly `blocked`.

## Build the thesis

1. Reconcile duplicate and conflicting evidence across lanes.
2. Express the company thesis as:
   - what the company appears to be optimizing for;
   - what has changed or created urgency;
   - the central product, growth, or operating tension;
   - why the target role could create leverage now.
3. Store each sentence as a company-scoped claim in the `synthesis` lane with
   the correct kind. A polished sentence does not become a fact unless evidence
   supports it.
4. Preserve the strongest counter-evidence and the few unknowns that could reverse the thesis.

Create an immutable company snapshot after synthesis and before initializing a
role case. Do not retrieve strategy objects in this company-level stage; strategy
retrieval is case-specific and is routed by the orchestrator after the role case
exists.

## Output

Return a compact thesis, tension map, and reversal conditions. Do not generate opportunities yet and do not ask the user for approval at this stage.
