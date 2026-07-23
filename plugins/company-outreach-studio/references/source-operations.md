# Operations source guide

## Questions

- Which queues, handoffs, dependencies, and repeat failure modes constrain work?
- What capability is the company investing in or missing?
- Which problems can the target role credibly own versus coordinate?
- What is the smallest reversible operating intervention and its falsifier?

## Source route

Use careers and job descriptions, engineering blogs, architecture talks, GitHub
activity, public roadmaps, integration patterns, API limits, trust/security,
status pages, incident reports, SLAs, support docs, help-center structure,
community response, supplier/partner pages, implementation and certification
material, and regional expansion pages. Employee commentary is a noisy lead that
requires corroboration.

Search:

- `site:{domain} careers OR jobs "{capability}"`
- `site:{domain} engineering OR architecture OR security OR status`
- `"{company}" incident OR outage OR postmortem`
- `"{company}" implementation OR integration OR partner`
- `"{company}" support OR SLA OR migration`

## Extraction and provenance

Capture process stage, owner/interface, queue or delay, repeated failure,
dependency, missing instrumentation, affected segment, observation date, and
evidence locator. Job listings show intended capability investment, not exact
organization structure or headcount.

## Counterevidence and traps

Look for repaired incidents, new automation, partner-owned responsibilities,
regional differences, and documentation that shows a constraint is intentional.
Do not infer internal process from one employee review, treat support volume as
known without data, or promise ownership beyond the target role's authority.

## Stop condition

Finish when the main bottleneck has at least two independent signals or is
clearly labeled a hypothesis, ownership boundaries are explicit, the first move
is reversible, and its falsifier is recorded.
