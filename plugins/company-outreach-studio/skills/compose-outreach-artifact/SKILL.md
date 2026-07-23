---
name: compose-outreach-artifact
description: Compose an evidence-backed hiring deck or two-pager from an approved opportunity and operator plan, including story spine, citations, and rendered output. Use when the strategic content is ready for presentation.
---

# Compose Outreach Artifact

Read `<plugin-root>/references/research-and-quality.md` and `gates-and-integration.md`. Use the appropriate presentation or document-generation skill for the requested file type and follow its render-and-verify workflow.

## Gate 2: story-spine titles

Draft only the page or slide titles first. They must form a complete argument when read alone:

1. company-specific observation;
2. decision-relevant tension;
3. selected opportunity and mechanism;
4. operator plan and early proof path;
5. role fit and close.

Write a `story_spine` gate payload with titles and unresolved evidence gaps, record it as `presented`, show it compactly, and pause. Record the user's result. Continue only after approval.

## Compose

Build the artifact with these constraints:

- one claim-led idea per page or slide;
- citations adjacent to material external claims;
- facts visually distinct from assumptions, hypotheses, and unknowns;
- diagrams only when they clarify mechanism, sequence, or ownership;
- no generic company praise, invented numbers, fake customer quotes, or unverifiable proof;
- enough company specificity to pass the nearest-competitor kill test.

Keep detail in speaker notes or a compact appendix only when essential. Record the produced deck or two-pager with `add-artifact`.

## Render

Render every page, inspect the output, and create a montage. Fix obvious layout defects before handing off to review. Do not pause for copy or visual micro-decisions.

Write the deck or two-pager and its rendered montage only under
`companies/<company-slug>/outputs/`. Record each artifact against the role case;
do not place outputs beside the workspace database or under a per-case directory.
