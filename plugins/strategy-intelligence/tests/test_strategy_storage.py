from __future__ import annotations

import hashlib
import sqlite3
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from semantic_html import HtmlNode, build_semantic_document, text_node  # noqa: E402
from strategy_schema import (  # noqa: E402
    CONTRACT_VERSION,
    DB_SCHEMA_VERSION,
    SQLITE_APPLICATION_ID,
    create_schema,
    verify_schema,
)
from strategy_structure import derive_structure  # noqa: E402


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def semantic_fixture():
    return build_semantic_document(
        "Structure",
        (
            HtmlNode(
                "header",
                {"id": "document-header"},
                (
                    HtmlNode(
                        "h1",
                        {"id": "document-title"},
                        (text_node("Structure"),),
                    ),
                ),
            ),
            HtmlNode(
                "section",
                {"id": "chapter-one"},
                (
                    HtmlNode(
                        "h2",
                        {"id": "chapter-one-heading"},
                        (text_node("Mechanism"),),
                    ),
                    HtmlNode(
                        "p",
                        {
                            "id": "utterance-one",
                            "data-speaker": "Ada",
                            "data-start": "1.250",
                            "data-end": "3.500",
                        },
                        (
                            text_node("Café & "),
                            HtmlNode("strong", children=(text_node("<truth>"),)),
                            text_node(" stays intact."),
                        ),
                    ),
                    HtmlNode(
                        "ul",
                        {"id": "mechanism-list"},
                        (
                            HtmlNode("li", children=(text_node("First step"),)),
                        ),
                    ),
                    HtmlNode(
                        "blockquote",
                        {"id": "evidence-quote"},
                        (text_node("Quoted evidence."),),
                    ),
                    HtmlNode(
                        "pre",
                        {"id": "example-code"},
                        (
                            HtmlNode(
                                "code",
                                children=(text_node("if signal: decide()"),),
                            ),
                        ),
                    ),
                    HtmlNode(
                        "table",
                        {"id": "outcomes"},
                        (
                            HtmlNode(
                                "caption",
                                {"id": "outcomes-caption"},
                                (text_node("Outcomes"),),
                            ),
                            HtmlNode(
                                "tbody",
                                children=(
                                    HtmlNode(
                                        "tr",
                                        {"id": "outcomes-row"},
                                        (
                                            HtmlNode(
                                                "th",
                                                {"id": "outcomes-case"},
                                                (text_node("Case"),),
                                            ),
                                            HtmlNode(
                                                "td",
                                                {"id": "outcomes-result"},
                                                (text_node("Works"),),
                                            ),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                    HtmlNode(
                        "figure",
                        {"id": "mechanism-figure"},
                        (
                            HtmlNode(
                                "figcaption",
                                {"id": "mechanism-caption"},
                                (text_node("The mechanism"),),
                            ),
                        ),
                    ),
                    HtmlNode(
                        "aside",
                        {"id": "footnote-one", "title": "footnote"},
                        (
                            HtmlNode(
                                "p",
                                {"id": "footnote-text"},
                                (text_node("Footnote evidence."),),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    )


class StrategyStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)

    def tearDown(self) -> None:
        self.connection.close()

    def columns(self, table: str) -> list[str]:
        return [
            row["name"]
            for row in self.connection.execute(f"PRAGMA table_info({table})")
        ]

    def test_clean_schema_has_exact_source_dom_and_asset_contract(self) -> None:
        self.assertEqual(DB_SCHEMA_VERSION, 5)
        self.assertEqual(CONTRACT_VERSION, "5.0")
        self.assertEqual(
            self.connection.execute("PRAGMA user_version").fetchone()[0],
            5,
        )
        self.assertEqual(
            self.connection.execute("PRAGMA application_id").fetchone()[0],
            SQLITE_APPLICATION_ID,
        )
        self.assertEqual(verify_schema(self.connection), [])
        self.assertEqual(
            self.columns("source_revision_assets"),
            [
                "source_revision_id",
                "relative_path",
                "sha256",
                "media_type",
                "byte_size",
            ],
        )
        self.assertEqual(
            self.columns("structural_nodes"),
            [
                "node_id",
                "source_revision_id",
                "parent_node_id",
                "node_kind",
                "tag_name",
                "element_id",
                "dom_path",
                "title",
                "reading_order",
                "start_char",
                "end_char",
            ],
        )
        self.assertEqual(
            self.columns("anchors"),
            [
                "anchor_id",
                "source_revision_id",
                "structural_node_id",
                "anchor_kind",
                "exact_text",
                "start_char",
                "end_char",
                "start_element_id",
                "end_element_id",
                "start_element_offset",
                "end_element_offset",
                "speaker",
                "timestamp_start",
                "timestamp_end",
            ],
        )
        revision_columns = set(self.columns("source_revisions"))
        self.assertTrue(
            {
                "canonical_document",
                "canonical_text",
                "canonical_format",
                "document_sha256",
                "text_sha256",
                "stored_path",
                "converter_kind",
                "converter_version",
                "serializer_version",
                "parser_version",
            }.issubset(revision_columns)
        )
        self.assertNotIn("content_sha256", revision_columns)
        self.assertIn("prompt_version", self.columns("ingestion_runs"))

    def test_schema_rejects_non_html_revision_and_unsafe_asset_path(self) -> None:
        document = semantic_fixture()
        self.connection.execute("INSERT INTO sources(source_id) VALUES ('src_1')")
        values = (
            "rev_1",
            "src_1",
            1,
            "Structure",
            "book",
            document.canonical_document,
            document.canonical_text,
            "semantic_html",
            document.document_sha256,
            document.text_sha256,
            sha256("revision"),
            "sources/rev_1.html",
        )
        self.connection.execute(
            """
            INSERT INTO source_revisions(
                revision_id, source_id, revision_number, title, source_kind,
                canonical_document, canonical_text, canonical_format,
                document_sha256, text_sha256, revision_sha256, stored_path,
                converter_kind, converter_version, serializer_version,
                parser_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'test', '4',
                      'semantic_html', 'semantic_html')
            """,
            values,
        )
        for unsafe_path in ("../escape.png", "./asset.png", "a//b.png"):
            with self.subTest(unsafe_path=unsafe_path):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.connection.execute(
                        """
                        INSERT INTO source_revision_assets(
                            source_revision_id, relative_path, sha256,
                            media_type, byte_size
                        ) VALUES ('rev_1', ?, ?, 'image/png', 4)
                        """,
                        (unsafe_path, sha256("asset")),
                    )

        self.connection.execute(
            """
            INSERT INTO structural_nodes(
                node_id, source_revision_id, node_kind, tag_name, element_id,
                dom_path, reading_order, start_char, end_char
            ) VALUES (
                'node_1', 'rev_1', 'document', 'article', 'document',
                '/html[1]/body[1]/article[1]', 0, 0, 20
            )
            """
        )
        self.connection.execute(
            """
            INSERT INTO anchors(
                anchor_id, source_revision_id, structural_node_id, anchor_kind,
                exact_text, start_char, end_char, start_element_id,
                end_element_id, start_element_offset, end_element_offset
            ) VALUES (
                'anchor_span', 'rev_1', 'node_1', 'semantic_span', 'span',
                0, 4, 'first', 'second', 8, 3
            )
            """
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                INSERT INTO anchors(
                    anchor_id, source_revision_id, structural_node_id,
                    anchor_kind, exact_text, start_char, end_char,
                    start_element_id, end_element_id, start_element_offset,
                    end_element_offset
                ) VALUES (
                    'anchor_invalid', 'rev_1', 'node_1', 'semantic_span',
                    'invalid', 5, 12, 'same', 'same', 8, 3
                )
                """
            )

    def test_dom_structure_and_exact_anchors_reproduce_projection(self) -> None:
        document = semantic_fixture()
        nodes, anchors = derive_structure(document, "rev_structure")
        self.assertEqual(
            "\n\n".join(anchor["exact_text"] for anchor in anchors),
            document.canonical_text,
        )
        self.assertEqual(
            [node["reading_order"] for node in nodes],
            list(range(len(nodes))),
        )
        chapter = next(node for node in nodes if node["element_id"] == "chapter-one")
        footnote = next(node for node in nodes if node["element_id"] == "footnote-one")
        self.assertEqual(chapter["node_kind"], "section")
        self.assertEqual(chapter["title"], "Mechanism")
        self.assertEqual(footnote["node_kind"], "aside")
        self.assertEqual(footnote["parent_node_id"], chapter["node_id"])
        kinds = {anchor["anchor_kind"] for anchor in anchors}
        self.assertTrue(
            {
                "heading",
                "paragraph",
                "list_item",
                "quote",
                "code",
                "table_caption",
                "table_header",
                "table_cell",
                "figure_caption",
            }.issubset(kinds)
        )
        utterance = next(
            anchor
            for anchor in anchors
            if anchor["start_element_id"] == "utterance-one"
        )
        self.assertEqual(
            utterance["exact_text"],
            "Café & <truth> stays intact.",
        )
        self.assertEqual(utterance["speaker"], "Ada")
        self.assertEqual(utterance["timestamp_start"], 1.25)
        self.assertEqual(utterance["timestamp_end"], 3.5)
        self.assertEqual(utterance["start_element_offset"], 0)
        self.assertEqual(
            utterance["end_element_offset"],
            len(utterance["exact_text"]),
        )
        self.assertEqual(
            document.canonical_text[
                utterance["start_char"] : utterance["end_char"]
            ],
            utterance["exact_text"],
        )

    def test_structure_rejects_noncanonical_semantic_html(self) -> None:
        document = semantic_fixture()
        noncanonical = document.canonical_document.replace(
            '<section id="chapter-one">',
            '<section title="chapter" id="chapter-one">',
        )
        with self.assertRaisesRegex(ValueError, "canonical semantic HTML"):
            derive_structure(noncanonical, "rev_noncanonical")

    def test_main_hierarchy_and_nested_time_speaker_are_preserved(self) -> None:
        document = build_semantic_document(
            "Timed",
            (
                HtmlNode(
                    "main",
                    {"id": "main-content"},
                    (
                        HtmlNode(
                            "p",
                            {"id": "timed-paragraph"},
                            (
                                HtmlNode(
                                    "time",
                                    {
                                        "datetime": "PT1.000S",
                                        "data-start": "1.000",
                                        "data-end": "2.500",
                                        "data-speaker": "Grace",
                                    },
                                    (text_node("00:01"),),
                                ),
                                text_node(" Nested timing."),
                            ),
                        ),
                    ),
                ),
            ),
        )
        nodes, anchors = derive_structure(document, "rev_main")
        main = next(node for node in nodes if node["element_id"] == "main-content")
        timed = next(
            anchor
            for anchor in anchors
            if anchor["start_element_id"] == "timed-paragraph"
        )
        self.assertEqual(main["node_kind"], "main")
        self.assertEqual(timed["speaker"], "Grace")
        self.assertEqual(timed["timestamp_start"], 1.0)
        self.assertEqual(timed["timestamp_end"], 2.5)


if __name__ == "__main__":
    unittest.main()
