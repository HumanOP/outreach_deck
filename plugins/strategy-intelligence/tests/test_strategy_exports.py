from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import HtmlNode, build_semantic_document, text_node  # noqa: E402
from source_router import prepare_source  # noqa: E402
from strategy_exports import (  # noqa: E402
    export_graphml,
    export_markdown,
    export_neo4j,
    export_source_bundle,
    rebuild_library,
)
from strategy_library import (  # noqa: E402
    StrategyLibraryError,
    add_knowledge_object,
    canonical_json,
    connect,
    ingest_source,
    list_anchors,
    validate_library,
)


def _sha256_json(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _rewrite_manifest(bundle: Path, mutate) -> dict:
    path = bundle / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    mutate(manifest)
    manifest.pop("manifest_sha256", None)
    manifest["manifest_sha256"] = _sha256_json(manifest)
    path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != "strategy-library.sqlite3"
    }


class StrategyExportsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        input_root = self.root / "input"
        asset_dir = input_root / "field-guide.assets"
        asset_dir.mkdir(parents=True)
        asset = asset_dir / "map.png"
        asset.write_bytes(b"\x89PNG\r\nexport-fixture")
        asset_sha256 = hashlib.sha256(asset.read_bytes()).hexdigest()
        document = build_semantic_document(
            "Field Guide",
            HtmlNode(
                "section",
                {"id": "decision"},
                (
                    HtmlNode(
                        "h1",
                        {"id": "decision-heading"},
                        (text_node("Decision"),),
                    ),
                    HtmlNode(
                        "p",
                        {"id": "decision-evidence"},
                        (text_node("Prefer reversible tests before scale."),),
                    ),
                    HtmlNode(
                        "figure",
                        {"id": "decision-map"},
                        (
                            HtmlNode(
                                "img",
                                {
                                    "src": "field-guide.assets/map.png",
                                    "alt": "Decision map",
                                },
                            ),
                            HtmlNode(
                                "figcaption",
                                {"id": "decision-caption"},
                                (text_node("A reversible decision map."),),
                            ),
                        ),
                    ),
                ),
            ),
            metadata={
                "creator": "Ada",
                "source_kind": "book",
                "converter_kind": "test-fixture",
                "converter_version": "5.0",
            },
            registered_assets={
                "field-guide.assets/map.png": asset_sha256
            },
            asset_hashes={"field-guide.assets/map.png": asset_sha256},
        )
        source = input_root / "field-guide.html"
        source.write_text(document.canonical_document, encoding="utf-8")
        prepared = prepare_source(source, self.root / "prepared")
        self.library = self.root / "library"
        self.ingested = ingest_source(
            self.library,
            document=prepared.document,
            title=prepared.title,
            creator=prepared.creator,
            source_kind=prepared.source_kind,
            locator="book:field-guide",
            metadata=dict(prepared.metadata),
            observed_path=prepared.observed_path,
            asset_registry=dict(prepared.asset_registry),
        )
        anchor = list_anchors(
            self.library,
            revision_id=self.ingested["revision_id"],
            limit=1,
        )[0]
        self.knowledge_object = add_knowledge_object(
            self.library,
            {
                "object_type": "principle",
                "canonical_key": "prefer-reversible-tests",
                "claim_type": "statement",
                "title": "Prefer reversible tests",
                "principle": "Prefer reversible tests before scale.",
                "confidence": 0.95,
                "evidence": [
                    {
                        "anchor_id": anchor["anchor_id"],
                        "evidence_role": "support",
                        "exact_excerpt": anchor["exact_text"],
                        "confidence": 1.0,
                    }
                ],
            },
        )
        self.bundle = self.root / "bundle"
        export_source_bundle(self.library, self.bundle)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_manifest_is_semantic_html_and_carries_all_hashes(self) -> None:
        manifest = json.loads(
            (self.bundle / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            manifest["format"], "strategy-intelligence-source-bundle"
        )
        self.assertEqual(manifest["schema_version"], 4)
        self.assertEqual(manifest["canonical_format"], "semantic_html")
        self.assertEqual(manifest["source_count"], 1)
        self.assertEqual(manifest["revision_count"], 1)
        self.assertEqual(manifest["asset_count"], 1)
        revision = manifest["source_revisions"][0]
        for field in (
            "document_sha256",
            "text_sha256",
            "revision_sha256",
            "structure_sha256",
            "anchor_sha256",
            "asset_manifest_sha256",
        ):
            self.assertRegex(revision[field], r"^[0-9a-f]{64}$")
        self.assertNotIn("canonical_document", revision)
        self.assertNotIn("canonical_text", revision)
        html = self.bundle / revision["stored_path"]
        self.assertEqual(html.suffix, ".html")
        asset = manifest["source_revision_assets"][0]
        self.assertEqual(
            asset["bundle_path"],
            str(Path(revision["stored_path"]).parent / asset["relative_path"]),
        )
        self.assertTrue((self.bundle / asset["bundle_path"]).is_file())

    def test_clean_bundle_rebuilds_reproduce_ids_hashes_and_files(self) -> None:
        first_root = self.root / "rebuilt-first"
        second_root = self.root / "rebuilt-second"
        first = rebuild_library(self.bundle, first_root)
        second = rebuild_library(self.bundle, second_root)
        self.assertEqual(first["corpus_sha256"], second["corpus_sha256"])
        self.assertEqual(
            first["deterministic_fingerprints"],
            second["deterministic_fingerprints"],
        )
        self.assertEqual(
            _tree_hashes(first_root / "sources"),
            _tree_hashes(second_root / "sources"),
        )
        with connect(first_root) as first_db, connect(second_root) as second_db:
            for table, id_column in (
                ("source_revisions", "revision_id"),
                ("structural_nodes", "node_id"),
                ("anchors", "anchor_id"),
                ("ingestion_runs", "run_id"),
                ("processing_units", "unit_id"),
            ):
                first_ids = [
                    row[0]
                    for row in first_db.execute(
                        f"SELECT {id_column} FROM {table} ORDER BY {id_column}"
                    )
                ]
                second_ids = [
                    row[0]
                    for row in second_db.execute(
                        f"SELECT {id_column} FROM {table} ORDER BY {id_column}"
                    )
                ]
                self.assertEqual(first_ids, second_ids, table)
        self.assertEqual(validate_library(first_root)["source_asset_checks"], 1)
        self.assertEqual(validate_library(second_root)["source_asset_checks"], 1)

    def test_direct_library_rebuild_uses_the_same_verified_boundary(self) -> None:
        rebuilt = self.root / "rebuilt-direct"
        result = rebuild_library(self.library, rebuilt)
        self.assertEqual(result["source_library"], str(self.library.resolve()))
        self.assertNotIn("source_bundle", result)
        self.assertEqual(result["source_revision_checks"], 1)
        self.assertEqual(result["source_asset_checks"], 1)

    def test_rebuild_rejects_tampered_html_and_asset(self) -> None:
        html_bundle = self.root / "tampered-html"
        shutil.copytree(self.bundle, html_bundle)
        manifest = json.loads(
            (html_bundle / "manifest.json").read_text(encoding="utf-8")
        )
        html = html_bundle / manifest["source_revisions"][0]["stored_path"]
        html.write_text(
            html.read_text(encoding="utf-8").replace(
                "reversible tests", "irreversible guesses"
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            StrategyLibraryError, "document/text hash mismatch"
        ):
            rebuild_library(html_bundle, self.root / "bad-html-output")

        asset_bundle = self.root / "tampered-asset"
        shutil.copytree(self.bundle, asset_bundle)
        asset_manifest = json.loads(
            (asset_bundle / "manifest.json").read_text(encoding="utf-8")
        )
        asset = (
            asset_bundle
            / asset_manifest["source_revision_assets"][0]["bundle_path"]
        )
        asset.write_bytes(b"tampered")
        with self.assertRaisesRegex(StrategyLibraryError, "asset hash mismatch"):
            rebuild_library(asset_bundle, self.root / "bad-asset-output")

    def test_rebuild_rejects_missing_asset_and_unregistered_extra_file(self) -> None:
        missing_bundle = self.root / "missing-asset"
        shutil.copytree(self.bundle, missing_bundle)
        manifest = json.loads(
            (missing_bundle / "manifest.json").read_text(encoding="utf-8")
        )
        (
            missing_bundle
            / manifest["source_revision_assets"][0]["bundle_path"]
        ).unlink()
        with self.assertRaisesRegex(StrategyLibraryError, "asset is missing"):
            rebuild_library(missing_bundle, self.root / "missing-output")

        extra_bundle = self.root / "extra-file"
        shutil.copytree(self.bundle, extra_bundle)
        extra_manifest = json.loads(
            (extra_bundle / "manifest.json").read_text(encoding="utf-8")
        )
        html = (
            extra_bundle / extra_manifest["source_revisions"][0]["stored_path"]
        )
        (html.parent / "unregistered.bin").write_bytes(b"unexpected")
        with self.assertRaisesRegex(StrategyLibraryError, "file set mismatch"):
            rebuild_library(extra_bundle, self.root / "extra-output")

    def test_high_risk_asset_link_source_rebuild_path_safety(self) -> None:
        unsafe_bundle = self.root / "unsafe-path"
        shutil.copytree(self.bundle, unsafe_bundle)
        _rewrite_manifest(
            unsafe_bundle,
            lambda manifest: manifest["source_revisions"][0].update(
                {"stored_path": "../escape.html"}
            ),
        )
        with self.assertRaisesRegex(StrategyLibraryError, "unsafe revision stored_path"):
            rebuild_library(unsafe_bundle, self.root / "unsafe-output")

        structure_bundle = self.root / "laundered-structure"
        shutil.copytree(self.bundle, structure_bundle)

        def tamper_structure(manifest: dict) -> None:
            revision = manifest["source_revisions"][0]
            revision["structure_sha256"] = "0" * 64
            manifest["corpus_sha256"] = _sha256_json(
                [
                    {
                        "revision_id": item["revision_id"],
                        "document_sha256": item["document_sha256"],
                        "text_sha256": item["text_sha256"],
                        "revision_sha256": item["revision_sha256"],
                        "structure_sha256": item["structure_sha256"],
                        "anchor_sha256": item["anchor_sha256"],
                        "asset_manifest_sha256": item[
                            "asset_manifest_sha256"
                        ],
                    }
                    for item in manifest["source_revisions"]
                ]
            )

        _rewrite_manifest(structure_bundle, tamper_structure)
        with self.assertRaisesRegex(StrategyLibraryError, "structure hash mismatch"):
            rebuild_library(structure_bundle, self.root / "structure-output")

    def test_object_markdown_graphml_and_neo4j_exports_remain_available(self) -> None:
        markdown = export_markdown(self.library, self.root / "markdown")
        graphml = export_graphml(self.library, self.root / "graph.graphml")
        neo4j = export_neo4j(self.library, self.root / "neo4j")
        self.assertEqual(markdown["object_count"], 1)
        markdown_files = list((self.root / "markdown").glob("*.md"))
        self.assertEqual(len(markdown_files), 1)
        self.assertIn(
            self.knowledge_object["object_id"],
            markdown_files[0].read_text(encoding="utf-8"),
        )
        self.assertTrue(Path(graphml["output"]).is_file())
        self.assertGreaterEqual(graphml["node_count"], 1)
        self.assertEqual(
            neo4j["format"], "strategy-intelligence-neo4j-projection"
        )
        self.assertGreaterEqual(neo4j["node_count"], 1)
        self.assertTrue((self.root / "neo4j" / "nodes.csv").is_file())
        self.assertTrue(
            (self.root / "neo4j" / "relationships.csv").is_file()
        )

    def test_export_does_not_relabel_programmer_errors_as_source_errors(
        self,
    ) -> None:
        with patch(
            "strategy_exports.parse_semantic_html",
            side_effect=RuntimeError("programmer defect"),
        ):
            with self.assertRaisesRegex(RuntimeError, "programmer defect"):
                export_source_bundle(
                    self.library,
                    self.root / "programmer-error-bundle",
                )


if __name__ == "__main__":
    unittest.main()
