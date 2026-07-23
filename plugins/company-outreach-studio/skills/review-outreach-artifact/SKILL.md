---
name: review-outreach-artifact
description: Independently review a rendered company outreach deck or two-pager for evidence integrity, company specificity, strategic coherence, role credibility, and visual defects. Use before final delivery or to audit an existing outreach artifact.
---

# Review Outreach Artifact

Review the rendered artifact independently from the author. Read `<plugin-root>/references/research-and-quality.md`.

## Audit

Check every material claim against the case's immutable company snapshot:

- facts have linked evidence and usable provenance;
- assumptions, hypotheses, and unknowns are visibly honest;
- citations resolve to the claimed source and locator;
- no retrieved strategy object is presented as a company fact;
- no metric, quote, execution result, or confidence score is fabricated.

Then test:

- company specificity with the nearest-competitor kill test;
- causal coherence from tension to mechanism to plan;
- feasibility, ownership, reversibility, and falsifiers;
- title-only narrative;
- rendered legibility, clipping, overlap, contrast, and citation size.

Record defects in the case-scoped `qa_findings` register. Keep review state in
the root workspace database; do not produce a verbose user-facing review log.

Fix defects within the approved story spine. If a fix changes the selected opportunity or story spine materially, record the relevant existing gate as `revision_requested`; do not invent a fourth gate.

## Gate 3: rendered montage

Create a `rendered_montage` payload with artifact path, montage path, page count, and remaining blocking findings. A gate may be approved only when blocking findings equal zero. Record it as `presented`, show the montage, and pause for the final decision.

On approval, record `approved` and report the artifact paths plus concise verification evidence. Do not send the outreach, write to a CRM, or collect telemetry.
