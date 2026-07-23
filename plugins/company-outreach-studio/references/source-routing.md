# Company research source router

Use this compact router for every lane, then load only that lane's source guide.
Route by company type and decision need; do not visit every surface.

## Research sequence

1. Resolve the canonical domain, legal entity, geography, product names,
   founders, and similarly named companies.
2. Build the official spine from the website, product, pricing, docs,
   changelog, newsroom, careers, trust/security, and founder-owned channels.
3. Select the relevant company-type route below.
4. Triangulate material tensions with product observation, user/community voice,
   financial evidence, or credible independent analysis.
5. Search for counterevidence, reversals, failed launches, user objections,
   regulatory constraints, and competitor advantages.
6. Stop by decision value and store unresolved questions as `unknown`.

## Company-type router

| Company shape | Prioritize |
| --- | --- |
| Developer tool or infrastructure | Docs, APIs, GitHub, issues, releases, Hacker News, Stack Overflow, status, integrations |
| B2B SaaS | Pricing, tours, G2, Capterra, integrations, case studies, partners, jobs, SEO footprint |
| Consumer mobile | App stores, Reddit, video demonstrations, social replies, help center, privacy disclosures |
| Marketplace | Buyer and supplier journeys, both-side reviews, geography, category pages, liquidity and take-rate signals |
| Public company | Annual and quarterly reports, investor decks, earnings, exchange filings, segment and risk disclosures |
| Regulated or fintech | Regulator registers, licenses, enforcement, policy consultations, complaints, trust/security, filings |
| Ecommerce or DTC | Catalog, reviews, ad libraries, creator content, marketplaces, search demand, subscription mechanics |
| Media, creator, or community | YouTube/podcasts, newsletters, social distribution, comments, sponsorships, relative content outliers |
| AI-native product | Provider/model docs, eval provenance, limits, privacy, launch threads, prompt communities, AEO visibility |

Use several routes when the company spans models.

## Global query patterns

- `site:{domain} pricing OR plans OR enterprise`
- `site:{domain} docs OR api OR changelog OR release`
- `site:{domain} careers OR jobs "{capability}"`
- `"{company}" founder interview OR podcast OR keynote`
- `"{company}" launch site:producthunt.com OR site:news.ycombinator.com`
- `"{company}" review OR alternative site:reddit.com`
- `"{company}" annual report OR investor presentation OR earnings`
- `"{company}" filetype:pdf revenue OR users OR customers OR risk`
- `"{company}" vs OR alternative OR migration`
- `site:{competitor-domain} {job-or-keyword}`

## Evidence treatment

- First-party material is strongest for what a company says, ships, prices, or
  files, but not automatically for superiority or causal impact.
- Direct product observation requires plan, geography, device, and observation
  date.
- Community voice supports language, use cases, friction, and hypotheses, not
  prevalence without a defensible sample.
- Directories and data vendors are discovery and directional sources; name the
  provider/date and corroborate material facts.
- Search, social, and AEO outputs are visibility and narrative observations, not
  proof of market share, sentiment, or truth.
- Open every source used for a material claim. Preserve exact locator,
  publication/access dates, incentives, and contradictions.

## Efficiency and stop rule

Build a question queue first. Search lanes in parallel, deduplicate URLs, and
reuse official evidence through the case store. Prefer one strong primary source
plus independent corroboration or counterevidence over many derivative links.
Do not pay for or sign up to a source unless the user already has access or
authorizes it. Finish a lane when its key claims have provenance, its central
tension has counterevidence, and remaining uncertainty has a resolution path.

Load exactly one next guide:

- `source-company-founder.md`
- `source-market-competition.md`
- `source-product-user.md`
- `source-growth-gtm.md`
- `source-operations.md`
