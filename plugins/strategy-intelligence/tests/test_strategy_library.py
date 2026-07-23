from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import HtmlNode, build_semantic_document  # noqa: E402
from source_router import prepare_source  # noqa: E402
from strategy_library import (  # noqa: E402
    StrategyLibraryError,
    connect,
    discover_source_files,
    ingest_source,
    initialize,
    start_ingestion_run,
    validate_library,
)


def _asset_document(root: Path) -> tuple[Path, Path]:
    asset_dir = root / "book.assets"
    asset_dir.mkdir(parents=True)
    image = asset_dir / "diagram.png"
    image.write_bytes(b"\x89PNG\r\nstrategy-intelligence-fixture")
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    document = build_semantic_document(
        "Decision Book",
        (
            HtmlNode("h1", {}, ("Chapter One",)),
            HtmlNode("p", {}, ("Start with the system constraint.",)),
            HtmlNode(
                "figure",
                {},
                (
                    HtmlNode(
                        "img",
                        {"src": "book.assets/diagram.png", "alt": "Diagram"},
                    ),
                    HtmlNode("figcaption", {}, ("Constraint map",)),
                ),
            ),
        ),
        metadata={"creator": "Ada", "source_kind": "book"},
        registered_assets={"book.assets/diagram.png": digest},
        asset_hashes={"book.assets/diagram.png": digest},
    )
    html = root / "book.html"
    html.write_text(document.canonical_document, encoding="utf-8")
    return html, image


class StrategyLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.library = self.root / "library"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_layout_is_current_and_has_no_data_folder(self) -> None:
        layout = initialize(self.library)
        marker = json.loads(Path(layout["marker"]).read_text(encoding="utf-8"))
        self.assertEqual(marker["schema_version"], 5)
        self.assertEqual(marker["contract_version"], "5.0")
        self.assertTrue((self.library / "sources").is_dir())
        self.assertFalse((self.library / "data").exists())

    def test_html_asset_ingest_tamper_detection_and_atomic_rollback(self) -> None:
        html, original_asset = _asset_document(self.root / "input")
        prepared = prepare_source(html, self.root / "working")

        result = ingest_source(
            self.library,
            document=prepared.document,
            title=prepared.title,
            creator=prepared.creator,
            source_kind=prepared.source_kind,
            locator=prepared.locator,
            metadata=dict(prepared.metadata),
            observed_path=prepared.observed_path,
            asset_registry=dict(prepared.asset_registry),
        )

        stored_html = self.library / result["stored_path"]
        stored_asset = stored_html.parent / "book.assets" / "diagram.png"
        self.assertEqual(stored_html.suffix, ".html")
        self.assertEqual(stored_asset.read_bytes(), original_asset.read_bytes())
        validation = validate_library(self.library)
        self.assertEqual(validation["source_revision_checks"], 1)
        self.assertEqual(validation["source_asset_checks"], 1)
        with connect(self.library) as connection:
            revision = connection.execute(
                """
                SELECT canonical_format, document_sha256, text_sha256,
                       canonical_document, canonical_text
                FROM source_revisions WHERE revision_id = ?
                """,
                (result["revision_id"],),
            ).fetchone()
            asset = connection.execute(
                """
                SELECT relative_path, sha256, media_type, byte_size
                FROM source_revision_assets WHERE source_revision_id = ?
                """,
                (result["revision_id"],),
            ).fetchone()
        self.assertEqual(revision["canonical_format"], "semantic_html")
        self.assertEqual(revision["document_sha256"], prepared.document.document_sha256)
        self.assertEqual(revision["text_sha256"], prepared.document.text_sha256)
        self.assertEqual(asset["relative_path"], "book.assets/diagram.png")

        stored_asset.write_bytes(b"tampered")
        with self.assertRaisesRegex(StrategyLibraryError, "asset mismatch"):
            validate_library(self.library)

        rollback_library = self.root / "rollback-library"
        with patch(
            "strategy_library.shutil.copyfile",
            side_effect=OSError("simulated copy failure"),
        ):
            with self.assertRaisesRegex(OSError, "simulated copy failure"):
                ingest_source(
                    rollback_library,
                    document=prepared.document,
                    title=prepared.title,
                    source_kind=prepared.source_kind,
                    asset_registry=dict(prepared.asset_registry),
                )
        with connect(rollback_library) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM source_revision_assets"
                ).fetchone()[0],
                0,
            )
        tangible_entries = list((rollback_library / "sources").rglob("*"))
        self.assertFalse(any(item.is_file() for item in tangible_entries))
        self.assertFalse(any(".staging" in item.name for item in tangible_entries))

    def test_asset_descendants_and_unsupported_files_are_not_discovered(self) -> None:
        html, _ = _asset_document(self.root / "discovery")
        (self.root / "discovery" / "ignore.pdf").write_bytes(b"pdf")
        discovered = discover_source_files(self.root / "discovery")
        self.assertEqual([item["path"] for item in discovered], [str(html.resolve())])

    def test_identical_html_with_changed_asset_creates_new_revision(self) -> None:
        html, image = _asset_document(self.root / "revisions")
        first_prepared = prepare_source(html, self.root / "work-first")
        first = ingest_source(
            self.library,
            document=first_prepared.document,
            title=first_prepared.title,
            locator="book:decision",
            asset_registry=dict(first_prepared.asset_registry),
        )
        image.write_bytes(b"\x89PNG\r\nchanged-fixture")
        second_prepared = prepare_source(html, self.root / "work-second")
        second = ingest_source(
            self.library,
            document=second_prepared.document,
            title=second_prepared.title,
            locator="book:decision",
            asset_registry=dict(second_prepared.asset_registry),
        )
        self.assertEqual(first["source_id"], second["source_id"])
        self.assertEqual(second["revision_number"], 2)
        self.assertEqual(second["status"], "revised")

    def test_validation_requires_exact_regular_file_bundle_membership(self) -> None:
        html, _ = _asset_document(self.root / "bundle")
        prepared = prepare_source(html, self.root / "bundle-work")
        result = ingest_source(
            self.library,
            document=prepared.document,
            title=prepared.title,
            asset_registry=dict(prepared.asset_registry),
        )
        stored_html = self.library / result["stored_path"]
        stored_asset = stored_html.parent / "book.assets" / "diagram.png"
        asset_bytes = stored_asset.read_bytes()

        unexpected_file = stored_html.parent / "unexpected.bin"
        unexpected_file.write_bytes(b"unexpected")
        with self.assertRaisesRegex(StrategyLibraryError, "file set mismatch"):
            validate_library(self.library)
        unexpected_file.unlink()

        unexpected_directory = stored_html.parent / "unexpected-directory"
        unexpected_directory.mkdir()
        with self.assertRaisesRegex(StrategyLibraryError, "directory set mismatch"):
            validate_library(self.library)
        unexpected_directory.rmdir()

        stored_asset.unlink()
        with self.assertRaisesRegex(StrategyLibraryError, "missing immutable revision asset"):
            validate_library(self.library)
        stored_asset.write_bytes(asset_bytes)

        backing = self.root / "asset-backing.png"
        backing.write_bytes(asset_bytes)
        stored_asset.unlink()
        stored_asset.symlink_to(backing)
        with self.assertRaisesRegex(StrategyLibraryError, "must not be a symlink"):
            validate_library(self.library)
        stored_asset.unlink()
        stored_asset.write_bytes(asset_bytes)

        self.assertEqual(validate_library(self.library)["source_asset_checks"], 1)

    def test_manual_ingestion_run_is_current_only(self) -> None:
        html, _ = _asset_document(self.root / "pipeline")
        prepared = prepare_source(html, self.root / "pipeline-work")
        result = ingest_source(
            self.library,
            document=prepared.document,
            title=prepared.title,
            asset_registry=dict(prepared.asset_registry),
        )

        run = start_ingestion_run(self.library, result["revision_id"])
        self.assertEqual(run["pipeline_version"], "5.0")
        with self.assertRaisesRegex(StrategyLibraryError, "pipeline_version must be 5.0"):
            start_ingestion_run(
                self.library,
                result["revision_id"],
                pipeline_version="3.0",
            )

    def test_ingest_does_not_relabel_programmer_errors_as_source_errors(
        self,
    ) -> None:
        html, _ = _asset_document(self.root / "programmer-error-input")
        prepared = prepare_source(html, self.root / "programmer-error-working")
        with patch(
            "strategy_library.parse_semantic_html",
            side_effect=RuntimeError("programmer defect"),
        ):
            with self.assertRaisesRegex(RuntimeError, "programmer defect"):
                ingest_source(
                    self.library,
                    document=prepared.document,
                    title=prepared.title,
                    source_kind=prepared.source_kind,
                    asset_registry=dict(prepared.asset_registry),
                )


if __name__ == "__main__":
    unittest.main()
