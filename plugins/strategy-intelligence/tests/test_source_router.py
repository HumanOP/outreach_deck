from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import HtmlNode, build_semantic_document  # noqa: E402
from source_router import (  # noqa: E402
    PreparedSource,
    SourceRoutingError,
    prepare_source,
)


class SourceRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.work = self.root / "work"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_markdown_is_normalized_to_semantic_html_without_frontmatter_body(self) -> None:
        source = self.root / "notes.md"
        source.write_text(
            "---\ntitle: \"Durable title\"\ncreator: \"Ada\"\nsource_kind: notes\n---\n"
            "# Principle\n\nStart with the constraint.\n",
            encoding="utf-8",
        )

        prepared = prepare_source(source, self.work)

        self.assertIsInstance(prepared, PreparedSource)
        self.assertEqual(prepared.document.format_version, "semantic_html")
        self.assertEqual(prepared.title, "Durable title")
        self.assertEqual(prepared.creator, "Ada")
        self.assertNotIn("creator: Ada", prepared.document.canonical_text)
        self.assertIn("Start with the constraint.", prepared.document.canonical_text)
        self.assertFalse(hasattr(prepared, "raw_text"))
        self.assertTrue(source.is_file())

    def test_plain_text_is_normalized_deterministically(self) -> None:
        source = self.root / "talk.transcript"
        source.write_text("Ada: First point.\n\nAda: Second point.\n", encoding="utf-8")

        first = prepare_source(source, self.root / "work-a")
        second = prepare_source(source, self.root / "work-b")

        self.assertEqual(first.source_kind, "transcript")
        self.assertEqual(
            first.document.canonical_document,
            second.document.canonical_document,
        )
        self.assertEqual(
            first.document.document_sha256,
            second.document.document_sha256,
        )

    def test_semantic_html_registers_local_assets_with_verified_hashes(self) -> None:
        assets = self.root / "book.assets"
        assets.mkdir()
        image = assets / "diagram.png"
        image.write_bytes(b"\x89PNG\r\nfixture")
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        document = build_semantic_document(
            "Book",
            (
                HtmlNode("h1", {}, ("Chapter",)),
                HtmlNode(
                    "figure",
                    {},
                    (
                        HtmlNode(
                            "img",
                            {"src": "book.assets/diagram.png", "alt": "Diagram"},
                        ),
                        HtmlNode("figcaption", {}, ("A diagram",)),
                    ),
                ),
            ),
            registered_assets={"book.assets/diagram.png": digest},
            asset_hashes={"book.assets/diagram.png": digest},
        )
        source = self.root / "book.html"
        source.write_text(document.canonical_document, encoding="utf-8")

        prepared = prepare_source(source, self.work)

        asset = prepared.asset_registry["book.assets/diagram.png"]
        self.assertEqual(asset.sha256, digest)
        self.assertEqual(asset.byte_size, len(image.read_bytes()))
        self.assertEqual(asset.source_path, image.resolve())

    def test_semantic_html_preserves_converter_provenance(self) -> None:
        document = build_semantic_document(
            "Founder interview",
            HtmlNode("p", {"id": "transcript"}, ("Durable transcript.",)),
            metadata={
                "source_kind": "youtube",
                "converter_kind": "extract-youtube-transcript",
                "converter_version": "5.0.0",
            },
        )
        source = self.root / "founder-interview.html"
        source.write_text(document.canonical_document, encoding="utf-8")

        prepared = prepare_source(source, self.work)

        self.assertEqual(prepared.source_kind, "youtube")
        self.assertEqual(
            prepared.converter_kind, "extract-youtube-transcript"
        )
        self.assertEqual(prepared.converter_version, "5.0.0")
        self.assertEqual(
            prepared.metadata["converter_kind"], "extract-youtube-transcript"
        )
        self.assertEqual(prepared.metadata["converter_version"], "5.0.0")

    def test_invalid_or_missing_html_asset_is_rejected(self) -> None:
        missing_digest = "0" * 64
        document = build_semantic_document(
            "Broken",
            HtmlNode(
                "figure",
                {},
                (
                    HtmlNode(
                        "img",
                        {"src": "missing.assets/image.png", "alt": "Missing"},
                    ),
                ),
            ),
            registered_assets={"missing.assets/image.png": missing_digest},
            asset_hashes={"missing.assets/image.png": missing_digest},
        )
        source = self.root / "broken.html"
        source.write_text(document.canonical_document, encoding="utf-8")
        with self.assertRaises(SourceRoutingError):
            prepare_source(source, self.work)

    def test_input_is_never_deleted_by_preparation(self) -> None:
        source = self.root / "notes.txt"
        source.write_text("Durable source.", encoding="utf-8")

        prepared = prepare_source(source, self.work)

        self.assertEqual(prepared.deletable_source_path, source.resolve())
        self.assertTrue(source.exists())


if __name__ == "__main__":
    unittest.main()
