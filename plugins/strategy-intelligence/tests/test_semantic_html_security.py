from __future__ import annotations

import hashlib
import re
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import (  # noqa: E402
    ALLOWED_ATTRIBUTES,
    ALLOWED_TAGS,
    HtmlNode,
    REQUIRED_ID_TAGS,
    TAG_ATTRIBUTES,
    build_semantic_document,
    is_safe_url,
    normalize_markdown,
    normalize_plain_text,
    parse_semantic_html,
    project_canonical_text,
    read_metadata,
    resolve_evidence,
    serialize_semantic_html,
    text_node,
    validate_semantic_html,
)
from strategy_validation import StrategyValidationError  # noqa: E402


def standalone(body: str, *, title: str = "Security Fixture") -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{title}</title>\n"
        "</head>\n"
        "<body>\n"
        f'<article id="document">{body}</article>\n'
        "</body>\n"
        "</html>\n"
    )


class SemanticHtmlSecurityTests(unittest.TestCase):
    def assert_rejected(self, html_text: str) -> None:
        report = validate_semantic_html(html_text)
        self.assertFalse(report.valid, report.to_dict())
        with self.assertRaises(StrategyValidationError):
            parse_semantic_html(html_text)

    def test_forbidden_elements_fail_closed(self) -> None:
        fixtures = {
            "script": "<script>alert(1)</script>",
            "style": "<style>p{display:none}</style>",
            "iframe": '<iframe src="https://example.com"></iframe>',
            "form": "<form><p>Captured value</p></form>",
            "object": '<object data="https://example.com/payload"></object>',
            "embed": '<embed src="https://example.com/payload">',
            "stylesheet": '<link rel="stylesheet" href="https://example.com/x.css">',
            "layout_div": "<div><div><p>Layout tree</p></div></div>",
        }
        for label, payload in fixtures.items():
            with self.subTest(label=label):
                self.assert_rejected(standalone(payload))

    def test_html_profile_registry_exhaustively_matches_the_contract(
        self,
    ) -> None:
        self.assertEqual(
            ALLOWED_TAGS,
            {
                "html",
                "head",
                "meta",
                "title",
                "body",
                "article",
                "header",
                "main",
                "nav",
                "section",
                "aside",
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
                "p",
                "hr",
                "br",
                "blockquote",
                "ol",
                "ul",
                "li",
                "dl",
                "dt",
                "dd",
                "table",
                "caption",
                "thead",
                "tbody",
                "tr",
                "th",
                "td",
                "figure",
                "figcaption",
                "img",
                "pre",
                "code",
                "strong",
                "em",
                "sup",
                "sub",
                "a",
                "time",
            },
        )
        self.assertEqual(
            ALLOWED_ATTRIBUTES,
            {
                "id",
                "href",
                "src",
                "alt",
                "title",
                "cite",
                "lang",
                "datetime",
                "scope",
                "rowspan",
                "colspan",
                "start",
                "charset",
                "name",
                "content",
                "data-start",
                "data-end",
                "data-speaker",
            },
        )
        self.assertEqual(TAG_ATTRIBUTES["html"], {"lang"})
        self.assertEqual(
            TAG_ATTRIBUTES["meta"], {"charset", "name", "content"}
        )
        self.assertTrue(
            {"id", "src", "alt", "title"}.issubset(TAG_ATTRIBUTES["img"])
        )
        self.assertTrue(
            {"id", "href", "title"}.issubset(TAG_ATTRIBUTES["a"])
        )
        self.assertTrue(
            {"id", "scope", "rowspan", "colspan", "title"}.issubset(
                TAG_ATTRIBUTES["th"]
            )
        )
        self.assertTrue(
            {
                "id",
                "datetime",
                "data-start",
                "data-end",
                "data-speaker",
                "title",
            }.issubset(TAG_ATTRIBUTES["time"])
        )
        for tag, attributes in TAG_ATTRIBUTES.items():
            with self.subTest(tag=tag):
                self.assertTrue(set(attributes).issubset(ALLOWED_ATTRIBUTES))
        required_addressable = {
            "article",
            "header",
            "main",
            "nav",
            "section",
            "aside",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "p",
            "blockquote",
            "li",
            "dt",
            "dd",
            "table",
            "caption",
            "tr",
            "th",
            "td",
            "figure",
            "figcaption",
            "img",
            "pre",
        }
        self.assertTrue(required_addressable.issubset(REQUIRED_ID_TAGS))

    def test_presentation_event_and_hidden_attributes_fail_closed(self) -> None:
        fixtures = {
            "event_handler": '<p onclick="steal()">Visible</p>',
            "event_case_variant": '<p oNlOaD="steal()">Visible</p>',
            "inline_css": '<p style="display:none">Hidden</p>',
            "presentation_class": '<p class="callout">Styled</p>',
            "hidden": "<p hidden>Secret indexing text</p>",
            "aria_hidden": '<p aria-hidden="true">Secret indexing text</p>',
        }
        for label, payload in fixtures.items():
            with self.subTest(label=label):
                self.assert_rejected(standalone(payload))

    def test_unsafe_urls_traversal_and_tracking_images_fail_closed(self) -> None:
        fixtures = {
            "javascript_href": '<p><a href="javascript:alert(1)">Run</a></p>',
            "javascript_mixed_case": '<p><a href="JaVaScRiPt:alert(1)">Run</a></p>',
            "data_href": '<p><a href="data:text/html,attack">Run</a></p>',
            "file_href": '<p><a href="file:///etc/passwd">Read</a></p>',
            "absolute_asset": '<figure><img src="/etc/passwd" alt="x"></figure>',
            "parent_traversal": (
                '<figure><img src="../outside/pixel.png" alt="x"></figure>'
            ),
            "encoded_traversal": (
                '<figure><img src="%2e%2e/outside/pixel.png" alt="x"></figure>'
            ),
            "remote_tracking_pixel": (
                '<figure><img src="https://tracker.example/pixel.gif" alt=""></figure>'
            ),
        }
        for label, payload in fixtures.items():
            with self.subTest(label=label):
                self.assert_rejected(standalone(payload))

    def test_url_policy_preserves_links_but_restricts_assets(self) -> None:
        safe_hrefs = (
            "#local-section",
            "chapter.html#local-section",
            "https://example.com/reference?q=1",
            "http://example.com/reference",
            "mailto:reader@example.com",
        )
        for value in safe_hrefs:
            with self.subTest(value=value):
                self.assertTrue(is_safe_url(value, attribute="href"))

        unsafe_values = (
            "javascript:alert(1)",
            "data:text/html,attack",
            "file:///etc/passwd",
            "../outside/file.html",
            "%2e%2e/outside/file.html",
            "/absolute/machine/path",
        )
        for value in unsafe_values:
            with self.subTest(value=value):
                self.assertFalse(is_safe_url(value, attribute="href"))

        self.assertFalse(
            is_safe_url("https://tracker.example/pixel.gif", attribute="src")
        )
        self.assertFalse(is_safe_url("assets/cover.png", attribute="src"))
        self.assertTrue(
            is_safe_url(
                "assets/cover.png",
                attribute="src",
                registered_assets={"assets/cover.png"},
            )
        )

    def test_arbitrary_or_malformed_webpage_html_fails_closed(self) -> None:
        fixtures = {
            "fragment": "<p>Only a fragment</p>",
            "ordinary_webpage": (
                "<!doctype html><html><head><title>Page</title></head>"
                "<body><main><p>Not canonical</p></main></body></html>"
            ),
            "missing_title": (
                '<!doctype html><html lang="en"><head>'
                '<meta charset="utf-8"></head><body><article>'
                "<p>Text</p></article></body></html>"
            ),
            "malformed": (
                '<!doctype html><html lang="en"><head>'
                '<meta charset="utf-8"><title>Bad</title></head>'
                "<body><article><p>Unclosed</article></body></html>"
            ),
        }
        for label, payload in fixtures.items():
            with self.subTest(label=label):
                self.assert_rejected(payload)

    def test_unicode_entities_and_escaping_have_one_visible_projection(self) -> None:
        document = normalize_plain_text(
            "Cafe\u0301 & <truth> \u2014 \U0001f642",
            title="Unicode & entities",
        )
        self.assertIn("Café &amp; &lt;truth&gt; — 🙂", document.canonical_document)
        self.assertIn("Café & <truth> — 🙂", document.canonical_text)
        self.assertNotIn("&amp;", document.canonical_text)
        self.assertEqual(
            project_canonical_text(document.canonical_document).canonical_text,
            document.canonical_text,
        )

    def test_adjacent_inline_whitespace_survives_canonical_projection(self) -> None:
        document = build_semantic_document(
            "Inline whitespace",
            HtmlNode(
                "p",
                children=(
                    text_node("Alpha"),
                    HtmlNode("strong", children=(text_node("one"),)),
                    text_node(" "),
                    HtmlNode("em", children=(text_node("two"),)),
                    text_node(" Omega"),
                ),
            ),
        )
        self.assertEqual(document.canonical_text, "Alphaone two Omega")
        reparsed = parse_semantic_html(document.canonical_document)
        self.assertEqual(reparsed.canonical_text, "Alphaone two Omega")
        self.assertIn("</strong> <em>", reparsed.canonical_document)

    def test_direct_structural_text_is_rejected_or_preserved_never_dropped(
        self,
    ) -> None:
        source = standalone(
            'Article lead.<section id="section"><h2 id="heading">Heading</h2>'
            'Section lead.<p id="paragraph">Paragraph.</p>Section tail.'
            "</section>Article tail."
        )
        report = validate_semantic_html(source)
        if not report.valid:
            with self.assertRaises(StrategyValidationError):
                parse_semantic_html(source)
            return
        document = parse_semantic_html(source)
        for visible_text in (
            "Article lead.",
            "Section lead.",
            "Section tail.",
            "Article tail.",
        ):
            self.assertIn(visible_text, document.canonical_text)

    def test_normalization_is_byte_stable_and_ids_ignore_machine_paths(self) -> None:
        source = "# Principle\n\nEvidence belongs to the immutable revision.\n"
        first = normalize_markdown(
            source,
            title="Portable",
            metadata={"source_key": "notes/portable"},
        )
        second = normalize_markdown(
            source,
            title="Portable",
            metadata={"source_key": "notes/portable"},
        )
        other_machine = normalize_markdown(
            source,
            title="Portable",
            metadata={"source_key": "notes/portable"},
        )
        self.assertEqual(first.canonical_document, second.canonical_document)
        self.assertEqual(first.document_sha256, second.document_sha256)
        self.assertEqual(first.text_sha256, second.text_sha256)
        self.assertEqual(first.canonical_document, other_machine.canonical_document)
        self.assertNotIn(str(Path.home()), first.canonical_document)

    def test_safe_markdown_links_survive_normalization(self) -> None:
        document = normalize_markdown(
            "# Part\n\n"
            "[Internal](#part) and "
            "[external](https://example.com/reference).\n",
            title="Links",
        )
        self.assertIn('href="#part"', document.canonical_document)
        self.assertIn(
            'href="https://example.com/reference"',
            document.canonical_document,
        )
        parsed = parse_semantic_html(document.canonical_document)
        self.assertEqual(parsed.canonical_document, document.canonical_document)

    def test_evidence_locator_reproduces_exact_excerpt_and_offsets(self) -> None:
        document = normalize_plain_text(
            "First paragraph.\n\nEvidence crosses no hidden markup.\n",
            title="Evidence",
        )
        excerpt = "Evidence crosses no hidden markup."
        start = document.canonical_text.index(excerpt)
        end = start + len(excerpt)
        locator = resolve_evidence(document, start, end)

        self.assertEqual(locator.exact_excerpt, excerpt)
        self.assertEqual(locator.global_start, start)
        self.assertEqual(locator.global_end, end)
        self.assertTrue(locator.element_id)
        self.assertTrue(locator.dom_path)
        self.assertGreaterEqual(locator.local_start, 0)
        self.assertEqual(locator.local_end - locator.local_start, len(excerpt))
        self.assertIn(f'id="{locator.element_id}"', document.canonical_document)
        self.assertEqual(
            document.canonical_text[locator.global_start : locator.global_end],
            locator.exact_excerpt,
        )

    def test_public_builder_serializes_semantic_nodes_without_private_helpers(
        self,
    ) -> None:
        content = HtmlNode(
            "section",
            attrs={"title": "Decision section"},
            children=(
                HtmlNode("h2", children=(text_node("Decision"),)),
                HtmlNode(
                    "p",
                    children=(
                        text_node("Prefer "),
                        HtmlNode("strong", children=(text_node("evidence"),)),
                        text_node(" over assertion."),
                    ),
                ),
            ),
        )
        serialized = serialize_semantic_html(
            "Builder",
            content,
            lang="en",
            metadata={"creator": "Ada Example"},
        )
        document = build_semantic_document(
            "Builder",
            content,
            lang="en",
            metadata={"creator": "Ada Example"},
        )
        self.assertEqual(serialized, document.canonical_document)
        self.assertTrue(validate_semantic_html(document.canonical_document).valid)
        self.assertIn("<section", document.canonical_document)
        self.assertIn("<strong>evidence</strong>", document.canonical_document)
        self.assertIn("Decision", document.canonical_text)
        self.assertIn("Prefer evidence over assertion.", document.canonical_text)
        reparsed = parse_semantic_html(document.canonical_document)
        self.assertEqual(reparsed.canonical_document, document.canonical_document)

    def test_metadata_round_trip_is_portable_and_order_independent(self) -> None:
        first = normalize_plain_text(
            "Portable evidence.",
            title="Metadata",
            metadata={
                "published_at": "2024-01-02",
                "creator": "Ada Example",
                "source_kind": "notes",
            },
        )
        second = normalize_plain_text(
            "Portable evidence.",
            title="Metadata",
            metadata={
                "source_kind": "notes",
                "creator": "Ada Example",
                "published_at": "2024-01-02",
            },
        )
        self.assertEqual(first.canonical_document, second.canonical_document)
        self.assertEqual(
            read_metadata(first.canonical_document),
            {
                "creator": "Ada Example",
                "published_at": "2024-01-02",
                "source_kind": "notes",
            },
        )
        self.assertEqual(first.metadata["creator"], "Ada Example")
        self.assertNotIn(str(Path.home()), first.canonical_document)

    def test_equivalent_valid_input_canonicalizes_to_identical_bytes(self) -> None:
        generated = normalize_plain_text(
            "Canonical bytes.",
            title="Canonical",
            metadata={"creator": "Ada"},
        )
        alternate = generated.canonical_document.replace(
            '<html lang="en">', '<html   lang="en" >'
        ).replace(
            '<meta content="Ada" name="strategy:creator">',
            '<meta name="strategy:creator" content="Ada">',
        )
        self.assertNotEqual(alternate, generated.canonical_document)
        alternate_document = parse_semantic_html(alternate)
        self.assertEqual(
            alternate_document.canonical_document, generated.canonical_document
        )
        self.assertEqual(
            parse_semantic_html(
                alternate_document.canonical_document
            ).canonical_document,
            generated.canonical_document,
        )
        self.assertEqual(
            alternate_document.document_sha256,
            hashlib.sha256(
                alternate_document.canonical_document.encode("utf-8")
            ).hexdigest(),
        )

    def test_attributes_are_validated_for_their_specific_elements(self) -> None:
        correct = standalone(
            '<section id="s"><h2 id="h">Heading</h2>'
            '<p id="p" title="note" data-start="1.0" data-end="2.0" '
            'data-speaker="Ada"><a href="#h" title="jump">Link</a> '
            '<time datetime="2024-01-02">January</time></p>'
            '<blockquote id="q" cite="https://example.com/source">'
            '<p id="qp">Quote</p></blockquote>'
            '<ol id="ol" start="3"><li id="li">Third</li></ol>'
            '<table id="t"><caption id="cap">Table</caption><thead><tr id="tr">'
            '<th id="th" scope="col" rowspan="1" colspan="1">Head</th>'
            '</tr></thead><tbody><tr id="tr2"><td id="td" rowspan="1" '
            'colspan="1">Cell</td></tr></tbody></table></section>'
        )
        self.assertTrue(validate_semantic_html(correct).valid)

        invalid_pairs = (
            ("p", "charset", "utf-8"),
            ("p", "href", "#document"),
            ("a", "src", "assets/item.png"),
            ("p", "alt", "text"),
            ("time", "rowspan", "2"),
            ("img", "datetime", "2024-01-01"),
        )
        for tag, attribute, value in invalid_pairs:
            with self.subTest(tag=tag, attribute=attribute):
                payload = f'<{tag} id="bad" {attribute}="{value}">Text</{tag}>'
                if tag == "img":
                    payload = (
                        f'<img id="bad" alt="Text" {attribute}="{value}" '
                        'src="assets/item.png">'
                    )
                    report = validate_semantic_html(
                        standalone(payload),
                        registered_assets={"assets/item.png"},
                        asset_hashes={
                            "assets/item.png": hashlib.sha256(b"asset").hexdigest()
                        },
                    )
                    self.assertFalse(report.valid, report.to_dict())
                else:
                    self.assert_rejected(standalone(payload))

    def test_every_evidence_bearing_block_requires_a_stable_id(self) -> None:
        fixtures = (
            "<section><h2 id=\"h\">Section</h2></section>",
            '<h2>Heading</h2>',
            "<p>Paragraph</p>",
            "<blockquote><p id=\"inside\">Quote</p></blockquote>",
            "<ul><li>Item</li></ul>",
            "<table><caption>Caption</caption></table>",
            "<figure><figcaption>Figure</figcaption></figure>",
            "<pre>Code</pre>",
        )
        for payload in fixtures:
            with self.subTest(payload=payload):
                self.assert_rejected(standalone(payload))

    def test_local_fragments_must_resolve_to_an_existing_stable_id(self) -> None:
        valid = standalone(
            '<section id="target"><h2 id="heading">Target</h2>'
            '<p id="link"><a href="#target">Jump</a></p></section>'
        )
        self.assertTrue(validate_semantic_html(valid).valid)
        self.assert_rejected(
            standalone(
                '<section id="target"><h2 id="heading">Target</h2>'
                '<p id="link"><a href="#missing">Broken</a></p></section>'
            )
        )

    def test_registered_asset_hash_is_verified(self) -> None:
        asset_bytes = b"\x89PNG\r\n\x1a\nfixture"
        digest = hashlib.sha256(asset_bytes).hexdigest()
        document = build_semantic_document(
            "Asset",
            HtmlNode(
                "figure",
                children=(
                    HtmlNode(
                        "img",
                        attrs={"src": "assets/cover.png", "alt": "Cover"},
                    ),
                    HtmlNode(
                        "figcaption",
                        children=(text_node("A verified cover"),),
                    ),
                ),
            ),
            metadata={"creator": "Ada Example"},
            registered_assets={"assets/cover.png": digest},
            asset_hashes={"assets/cover.png": digest},
        )
        self.assertEqual(read_metadata(document), {"creator": "Ada Example"})
        self.assertTrue(
            validate_semantic_html(
                document.canonical_document,
                registered_assets={"assets/cover.png": digest},
                asset_hashes={"assets/cover.png": digest},
            ).valid
        )
        self.assertFalse(
            validate_semantic_html(
                document.canonical_document,
                registered_assets={"assets/cover.png": digest},
                asset_hashes={"assets/cover.png": "0" * 64},
            ).valid
        )
        self.assertFalse(
            validate_semantic_html(
                document.canonical_document,
                registered_assets={},
            ).valid
        )

    def test_markdown_structures_remain_semantic_not_flat_paragraphs(self) -> None:
        document = normalize_markdown(
            "# Chapter\n\n"
            "## Decision\n\n"
            "3. Third\n"
            "4. Fourth\n\n"
            "> Quoted **principle**.\n\n"
            "Use `inline code`, **strong**, and *emphasis*.\n\n"
            "| Signal | Meaning |\n"
            "| --- | --- |\n"
            "| A | Works |\n\n"
            "```python\n"
            "print('deterministic')\n"
            "```\n",
            title="Markdown",
        )
        canonical = document.canonical_document
        self.assertIn("<section", canonical)
        self.assertIn("<h1", canonical)
        self.assertIn("<h2", canonical)
        self.assertIn('<ol start="3"', canonical)
        self.assertIn("<blockquote", canonical)
        self.assertIn("<strong>principle</strong>", canonical)
        self.assertIn("<code>inline code</code>", canonical)
        self.assertIn("<em>emphasis</em>", canonical)
        self.assertIn("<table", canonical)
        self.assertIn("<thead>", canonical)
        self.assertIn("<tbody>", canonical)
        self.assertIn("<pre", canonical)
        self.assertRegex(
            canonical,
            re.escape("<code")
            + r'(?: lang="python")?>'
            + re.escape("print('deterministic')</code>"),
        )

    def test_multi_block_evidence_has_exact_navigable_start_and_end(self) -> None:
        document = normalize_plain_text(
            "First block.\n\nSecond block.\n\nThird block.",
            title="Range",
        )
        start = document.canonical_text.index("block.")
        end = document.canonical_text.index("Third") - 2
        locator = resolve_evidence(document, start, end)
        excerpt = document.canonical_text[start:end]

        self.assertEqual(locator.exact_excerpt, excerpt)
        self.assertEqual(locator.global_start, start)
        self.assertEqual(locator.global_end, end)
        self.assertGreaterEqual(len(locator.segments), 2)
        first = locator.segments[0]
        last = locator.segments[-1]
        self.assertTrue(first.element_id)
        self.assertTrue(last.element_id)
        self.assertTrue(first.dom_path)
        self.assertTrue(last.dom_path)
        self.assertGreaterEqual(first.local_start, 0)
        self.assertGreater(last.local_end, 0)
        self.assertIn(
            f'id="{first.element_id}"', document.canonical_document
        )
        self.assertIn(
            f'id="{last.element_id}"', document.canonical_document
        )
        self.assertEqual(
            document.canonical_text[locator.global_start : locator.global_end],
            locator.exact_excerpt,
        )


if __name__ == "__main__":
    unittest.main()
