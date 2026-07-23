# EPUB hierarchy extraction reference

## Contents

1. Semantic discovery order
2. Layout ambiguity contract
3. Canonical representation
4. Deterministic boundaries
5. Standards basis

## 1. Semantic discovery order

Use relationships, not names:

1. Find XML documents whose root and descendants form an OCF container
   (`container` → `rootfiles` → `rootfile@full-path`).
2. Resolve referenced package documents. If those references are absent or
   invalid, find documents structurally containing `package`, `metadata`,
   `manifest`, and `spine`.
3. Resolve manifest `item` resources relative to the selected package.
4. Resolve default reading order from spine `itemref@idref`, including each
   item's `linear` value and complete fallback relationship chain.
5. Prefer an EPUB 3 navigation resource identified by manifest property `nav`
   and a `nav` element with `epub:type="toc"` or equivalent role.
6. Otherwise use the NCX referenced by `spine@toc`, then an NCX media type
   relationship, then a structurally discovered TOC navigation document.
7. If no navigation graph exists, preserve spine order and derive section
   nesting only from deterministic XHTML heading and structural semantics.

## 2. Layout ambiguity contract

The `inspect` command sets `requires_layout_resolution` only when deterministic
relationships cannot select a unique layout. The LLM may choose among paths
listed in that report, but must not inspect or extract chapter prose.

Minimal override:

```json
{
  "package_path": "path/from/archive/root/package.file",
  "navigation_path": "optional/path/to/navigation.file",
  "navigation_kind": "optional: epub3-nav or ncx",
  "spine_paths": [
    "optional/explicit/reading-order-1.xhtml",
    "optional/explicit/reading-order-2.xhtml"
  ]
}
```

Only include fields needed to resolve the reported ambiguity. Paths must name
existing archive members. The extractor revalidates their semantic structure.

## 3. Canonical representation

The optional debug JSON contains:

- publication metadata, including repeated values and package-level refinements;
- the navigation tree with resolved archive targets and fragments;
- package, manifest, and spine relationship records;
- spine-ordered document nodes;
- nested section nodes derived from TOC targets, headings, and structural
  semantics;
- typed blocks for paragraphs, lists, quotes, tables, figures/images, code,
  thematic breaks, descriptions, and deterministic fallback text;
- internal and external links;
- per-node provenance with EPUB fingerprint, archive path, DOM-style element
  path, fragment ID, element fingerprint, and `epub://` locator;
- warnings and the exact deterministic layout decision.
- an extraction-completeness record comparing expected spine items with
  extracted documents and listing any omissions.

The canonical HTML follows that reading order while omitting archive paths,
DOM paths, fingerprints, and provenance comments. It uses the shared
`semantic_html` serializer, deterministic element IDs, and a linked local
table of contents. Cross-file EPUB links resolve to stable fragments; safe
outbound links remain outbound. Local images are content-hashed, copied into a
sibling `<book title>.assets/` folder, registered with their hashes, and
referenced relatively.

Extraction stages HTML, assets, and optional debug JSON together. It publishes
only after canonical HTML and asset hashes validate, restores any previous
bundle on failure, and removes staging files. Source deletion is an explicit
post-validation action.

## 4. Deterministic boundaries

- XML parsing and tree traversal perform all content extraction.
- Element paths locate nodes because XML parsers do not preserve portable byte
  offsets after entity and character-reference decoding.
- Heading levels establish local hierarchy. TOC depth disambiguates linked
  heading targets when available.
- A TOC target without an associated heading becomes a sourced synthetic
  section; it does not invent content.
- A fragmentless TOC target shapes the document's first sourced heading or a
  sourced synthetic section when no heading exists.
- Mixed container text and child-element tails are emitted in DOM reading order
  as deterministic fallback text instead of being discarded.
- Script, style, hidden navigation, and package-control markup are excluded
  from publication prose.
- Encrypted resources are reported and not decrypted. An encrypted, missing,
  unsupported, or unresolved spine item makes canonical extraction fail closed.
- Archive path traversal, unsafe ZIP members, and excessive expansion are
  rejected before parsing.

## 5. Standards basis

The extractor follows the relationship model defined by the W3C EPUB 3.3
Recommendation:

- Package document: metadata, manifest, and spine.
- Spine: default reading order.
- Navigation document: machine-readable table of contents.
- OCF container: references to package documents.
- XHTML content documents: XML-syntax publication content.

Primary specification: https://www.w3.org/TR/epub-33/
