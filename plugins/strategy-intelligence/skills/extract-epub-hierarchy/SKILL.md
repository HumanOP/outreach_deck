---
name: extract-epub-hierarchy
description: Deterministically convert an EPUB publication into canonical semantic HTML with metadata, linked table of contents, nested sections, typed blocks, and hashed local assets. Use when an EPUB must become durable Strategy Intelligence input without filename assumptions, LLM text extraction, or dependency on the original EPUB.
---

# Extract EPUB Hierarchy

Use the bundled `scripts/epub_hierarchy.py`. Do not unzip or parse the book
manually.

## Workflow

1. Extract directly:

   ```bash
   python3 scripts/epub_hierarchy.py extract BOOK.epub
   ```

2. If extraction reports layout ambiguity, inspect structure:

   ```bash
   python3 scripts/epub_hierarchy.py inspect BOOK.epub --output BOOK.layout.json
   ```

   Read only that relationship report, resolve the reported package,
   navigation, or spine ambiguity with the smallest override described in
   `references/epub-structure.md`, then rerun:

   ```bash
   python3 scripts/epub_hierarchy.py extract BOOK.epub \
     --layout-override BOOK.layout-override.json
   ```

3. Keep the validated `<book title>.html` and any
   `<book title>.assets/` directory. Use `--keep-json` only while debugging
   structural decisions.

4. Use `--delete-source-after-extract` only when the EPUB should be removed.
   The script deletes it after the HTML and every registered asset pass
   verification.

## Non-negotiable boundaries

- Infer roles from XML/HTML structure, manifest properties, spine IDREFs,
  media types, container references, and internal links. Never infer a role
  from a conventional filename alone.
- Preserve package spine order. Do not use ZIP member order or alphabetical
  order as reading order.
- Fail closed if a spine resource is missing, encrypted, unsupported, or cannot
  be resolved through its declared manifest fallback chain. Never label a
  partial book as a canonical extraction.
- Use the model only for unresolved layout selection. Never ask the model to
  parse, transcribe, summarize, segment, or extract publication text.
- Keep all text extraction deterministic. Do not rewrite, improve, translate,
  or semantically chunk the text.
- Produce canonical HTML only through the deterministic serializer. Never pass
  EPUB markup or the resulting raw canonical HTML to a model.
- Keep detailed EPUB provenance in debug JSON only. Never emit archive paths,
  `epub://` locators, DOM paths, or source-EPUB links into canonical HTML.
- Keep lists, quotes, tables, figures, images, code blocks, and section nesting
  typed. Do not collapse them into paragraphs.
- Rewrite internal publication links to stable HTML fragments. Preserve safe
  outbound links without turning them into graph edges.
- Extract referenced local images into `<book title>.assets/`, hash them, and
  use registered relative links so the bundle survives EPUB deletion.
- Treat `semantic_html` as the sole durable source output. JSON is an
  optional debugging sidecar, never a second canonical format.
- Publish atomically. On extraction or validation failure, preserve the EPUB
  and any previous valid bundle; leave no partial HTML, assets, JSON, or
  temporary sidecars.
- Accept a result as complete only when `extraction_status.state` is
  `complete` and `omitted_spine_items` is empty.

Read `references/epub-structure.md` only when resolving ambiguity or changing
the extractor.
