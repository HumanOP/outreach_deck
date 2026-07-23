from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import strategy_cli  # noqa: E402
from semantic_html import HtmlNode, build_semantic_document, text_node  # noqa: E402
from strategy_library import connect, ingest_source  # noqa: E402


class StrategyCliTests(unittest.TestCase):
    def test_pipeline_and_prompt_defaults_are_explicit(self) -> None:
        parser = strategy_cli.build_parser()
        start = parser.parse_args(
            [
                "start-run",
                "--library-root",
                "library",
                "--revision-id",
                "rev_1",
            ]
        )
        rebuild = parser.parse_args(
            [
                "rebuild",
                "--library-root",
                "library",
                "--output",
                "rebuilt",
            ]
        )
        self.assertEqual(start.pipeline_version, "5.0")
        self.assertEqual(start.prompt_version, "strategy-extraction")
        self.assertEqual(rebuild.pipeline_version, "5.0")
        self.assertEqual(rebuild.prompt_version, "strategy-extraction")
        self.assertIn("Strategy Intelligence", parser.description)

    def test_stage_command_passes_the_complete_batch_without_shape_inference(
        self,
    ) -> None:
        batch = {
            "proposal_schema_version": "5.0",
            "processing_unit_id": "unit_1",
            "section_assessment": {
                "status": "no_relevant_object",
                "assessment_summary": "Nothing durable was present.",
            },
            "proposals": [],
        }

        class ConnectionContext:
            def __enter__(self):
                return object()

            def __exit__(self, *_args):
                return False

        with tempfile.TemporaryDirectory() as temporary:
            input_path = Path(temporary) / "batch.json"
            input_path.write_text(json.dumps(batch), encoding="utf-8")
            output = io.StringIO()
            with patch.object(
                strategy_cli,
                "connect",
                return_value=ConnectionContext(),
            ), patch.object(
                strategy_cli,
                "stage_proposal_batch",
                return_value={
                    "proposal_batch_id": "pbat_1",
                    "state": "validated",
                },
            ) as stage, contextlib.redirect_stdout(output):
                result = strategy_cli.main(
                    [
                        "stage-proposals",
                        "--library-root",
                        "library",
                        "--unit-id",
                        "unit_1",
                        "--model-id",
                        "model",
                        "--prompt-version",
                        "strategy-extraction",
                        "--input",
                        str(input_path),
                    ]
                )
        self.assertEqual(result, 0)
        self.assertEqual(stage.call_args.kwargs["batch"], batch)
        self.assertEqual(
            stage.call_args.kwargs["expected_processing_unit_id"], "unit_1"
        )
        self.assertNotIn("proposals=", str(stage.call_args))

    def test_lease_unit_returns_real_bounded_payload(self) -> None:
        document = build_semantic_document(
            "CLI Lease",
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
                        {"id": "evidence"},
                        (text_node("Use exact evidence before acting."),),
                    ),
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "library"
            ingested = ingest_source(
                root,
                document=document,
                title="CLI Lease",
                source_kind="notes",
                converter_kind="test",
                converter_version="5.0",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = strategy_cli.main(
                    [
                        "lease-unit",
                        "--library-root",
                        str(root),
                        "--run-id",
                        ingested["run_id"],
                        "--lease-owner",
                        "cli-test",
                    ]
                )
        self.assertEqual(result, 0)
        payload = json.loads(output.getvalue())
        serialized = json.dumps(payload)
        self.assertEqual(payload["source"]["canonical_format"], "semantic_html")
        self.assertTrue(payload["anchors"])
        self.assertTrue(payload["heading_path"])
        self.assertTrue(payload["anchors"][0]["start_element_id"])
        self.assertNotIn("canonical_document", serialized)
        self.assertNotIn("<!doctype html>", serialized)

    def test_ingest_auto_persists_converter_provenance(self) -> None:
        document = build_semantic_document(
            "Founder interview",
            HtmlNode(
                "p",
                {"id": "transcript"},
                (text_node("Durable transcript."),),
            ),
            metadata={
                "source_kind": "youtube",
                "converter_kind": "extract-youtube-transcript",
                "converter_version": "5.0.0",
            },
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "founder-interview.html"
            library = root / "library"
            source.write_text(document.canonical_document, encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = strategy_cli.main(
                    [
                        "ingest-auto",
                        "--library-root",
                        str(library),
                        "--input",
                        str(source),
                    ]
                )
            self.assertEqual(result, 0)
            revision_id = json.loads(output.getvalue())["revision_id"]
            with connect(library) as connection:
                revision = connection.execute(
                    """
                    SELECT source_kind, converter_kind, converter_version
                    FROM source_revisions
                    WHERE revision_id = ?
                    """,
                    (revision_id,),
                ).fetchone()

        self.assertEqual(revision["source_kind"], "youtube")
        self.assertEqual(
            revision["converter_kind"], "extract-youtube-transcript"
        )
        self.assertEqual(revision["converter_version"], "5.0.0")

    def test_manual_ingest_persists_converter_provenance(self) -> None:
        document = build_semantic_document(
            "Founder interview",
            HtmlNode(
                "p",
                {"id": "transcript"},
                (text_node("Durable transcript."),),
            ),
            metadata={
                "source_kind": "youtube",
                "converter_kind": "extract-youtube-transcript",
                "converter_version": "5.0.0",
            },
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "founder-interview.html"
            library = root / "library"
            source.write_text(document.canonical_document, encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = strategy_cli.main(
                    [
                        "ingest",
                        "--library-root",
                        str(library),
                        "--input",
                        str(source),
                        "--title",
                        "Founder interview",
                    ]
                )
            self.assertEqual(result, 0)
            revision_id = json.loads(output.getvalue())["revision_id"]
            with connect(library) as connection:
                revision = connection.execute(
                    """
                    SELECT source_kind, converter_kind, converter_version
                    FROM source_revisions
                    WHERE revision_id = ?
                    """,
                    (revision_id,),
                ).fetchone()

        self.assertEqual(revision["source_kind"], "youtube")
        self.assertEqual(
            revision["converter_kind"], "extract-youtube-transcript"
        )
        self.assertEqual(revision["converter_version"], "5.0.0")

    def test_generic_semantic_html_uses_deterministic_provenance_fallback(
        self,
    ) -> None:
        document = build_semantic_document(
            "Generic document",
            HtmlNode(
                "p",
                {"id": "body"},
                (text_node("Approved semantic HTML."),),
            ),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "generic.html"
            library = root / "library"
            source.write_text(document.canonical_document, encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = strategy_cli.main(
                    [
                        "ingest-auto",
                        "--library-root",
                        str(library),
                        "--input",
                        str(source),
                    ]
                )
            self.assertEqual(result, 0)
            revision_id = json.loads(output.getvalue())["revision_id"]
            with connect(library) as connection:
                revision = connection.execute(
                    """
                    SELECT source_kind, converter_kind, converter_version
                    FROM source_revisions
                    WHERE revision_id = ?
                    """,
                    (revision_id,),
                ).fetchone()

        self.assertEqual(revision["source_kind"], "semantic-html")
        self.assertEqual(revision["converter_kind"], "semantic-html")
        self.assertEqual(revision["converter_version"], "1")


if __name__ == "__main__":
    unittest.main()
