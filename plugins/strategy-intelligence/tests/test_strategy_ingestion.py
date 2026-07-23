from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from semantic_html import HtmlNode, build_semantic_document, text_node  # noqa: E402
from strategy_ingestion import (  # noqa: E402
    complete_processing_unit,
    deterministic_structure_sha256,
    fail_processing_unit,
    lease_next_processing_unit,
    processing_unit_payload,
    resume_ingestion_run,
    schedule_ingestion_run,
)
from strategy_schema import create_schema  # noqa: E402
from strategy_structure import derive_structure  # noqa: E402


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class StrategyIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)
        self.document = build_semantic_document(
            "Decision System",
            (
                HtmlNode(
                    "header",
                    {"id": "header"},
                    (
                        HtmlNode(
                            "h1",
                            {"id": "title"},
                            (text_node("Decision System"),),
                        ),
                    ),
                ),
                HtmlNode(
                    "section",
                    {"id": "mechanism"},
                    (
                        HtmlNode(
                            "h2",
                            {"id": "mechanism-heading"},
                            (text_node("Mechanism"),),
                        ),
                        HtmlNode(
                            "p",
                            {
                                "id": "evidence",
                                "data-speaker": "Ada",
                                "data-start": "5.000",
                                "data-end": "9.000",
                            },
                            (
                                text_node("Use the "),
                                HtmlNode(
                                    "a",
                                    {"href": "#failure"},
                                    (text_node("failure condition"),),
                                ),
                                text_node(" before acting."),
                            ),
                        ),
                        HtmlNode(
                            "aside",
                            {"id": "failure", "title": "Failure condition"},
                            (
                                HtmlNode(
                                    "p",
                                    {"id": "failure-text"},
                                    (text_node("Stop when evidence is stale."),),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )
        self._insert_revision("rev_1")

    def tearDown(self) -> None:
        self.connection.close()

    def _insert_revision(
        self,
        revision_id: str,
        *,
        document=None,
        source_id: str = "src_1",
    ) -> None:
        document = document or self.document
        self.connection.execute(
            "INSERT OR IGNORE INTO sources(source_id) VALUES (?)",
            (source_id,),
        )
        self.connection.execute(
            """
            INSERT INTO source_revisions(
                revision_id, source_id, revision_number, title, creator,
                source_kind, canonical_document, canonical_text,
                canonical_format, document_sha256, text_sha256,
                revision_sha256, stored_path, converter_kind,
                converter_version, serializer_version, parser_version,
                source_metadata_json
            ) VALUES (?, ?, 1, 'Decision System', 'Ada', 'podcast',
                      ?, ?, 'semantic_html', ?, ?, ?,
                      ?, 'test-converter', '4.2',
                      'semantic_html', 'semantic_html', ?)
            """,
            (
                revision_id,
                source_id,
                document.canonical_document,
                document.canonical_text,
                document.document_sha256,
                document.text_sha256,
                sha256("revision-with-assets"),
                f"sources/{revision_id}.html",
                json.dumps({"channel": "Example"}),
            ),
        )
        nodes, anchors = derive_structure(document, revision_id)
        for node in nodes:
            self.connection.execute(
                """
                INSERT INTO structural_nodes(
                    node_id, source_revision_id, parent_node_id, node_kind,
                    tag_name, element_id, dom_path, title, reading_order,
                    start_char, end_char
                ) VALUES (
                    :node_id, :source_revision_id, :parent_node_id, :node_kind,
                    :tag_name, :element_id, :dom_path, :title, :reading_order,
                    :start_char, :end_char
                )
                """,
                node,
            )
        for anchor in anchors:
            self.connection.execute(
                """
                INSERT INTO anchors(
                    anchor_id, source_revision_id, structural_node_id,
                    anchor_kind, exact_text, start_char, end_char,
                    start_element_id, end_element_id, start_element_offset,
                    end_element_offset, speaker, timestamp_start, timestamp_end
                ) VALUES (
                    :anchor_id, :source_revision_id, :structural_node_id,
                    :anchor_kind, :exact_text, :start_char, :end_char,
                    :start_element_id, :end_element_id, :start_element_offset,
                    :end_element_offset, :speaker, :timestamp_start,
                    :timestamp_end
                )
                """,
                anchor,
            )

    def test_nested_boundaries_partition_every_anchor_exactly_once(self) -> None:
        nested_document = build_semantic_document(
            "Nested Decision System",
            (
                HtmlNode(
                    "section",
                    {"id": "parent"},
                    (
                        HtmlNode(
                            "h2",
                            {"id": "parent-heading"},
                            (text_node("Parent"),),
                        ),
                        HtmlNode(
                            "p",
                            {"id": "parent-intro"},
                            (text_node("Parent introduction."),),
                        ),
                        HtmlNode(
                            "section",
                            {"id": "child"},
                            (
                                HtmlNode(
                                    "h3",
                                    {"id": "child-heading"},
                                    (text_node("Child"),),
                                ),
                                HtmlNode(
                                    "p",
                                    {"id": "child-body"},
                                    (text_node("Child evidence."),),
                                ),
                            ),
                        ),
                        HtmlNode(
                            "p",
                            {"id": "parent-outro"},
                            (text_node("Parent conclusion."),),
                        ),
                    ),
                ),
            ),
        )
        self._insert_revision(
            "rev_nested",
            document=nested_document,
            source_id="src_nested",
        )
        run = schedule_ingestion_run(self.connection, "rev_nested")
        expected_anchor_ids = [
            row["anchor_id"]
            for row in self.connection.execute(
                """
                SELECT anchor_id FROM anchors
                WHERE source_revision_id = 'rev_nested'
                ORDER BY start_char, end_char, anchor_id
                """
            )
        ]

        scheduled_anchor_ids: list[str] = []
        structural_element_ids: list[str] = []
        while True:
            leased = lease_next_processing_unit(
                self.connection,
                run["run_id"],
                lease_owner="coverage-worker",
            )
            if leased is None:
                break
            payload = processing_unit_payload(self.connection, leased)
            scheduled_anchor_ids.extend(
                anchor["anchor_id"] for anchor in payload["anchors"]
            )
            structural_element_ids.append(
                payload["structural_node"]["element_id"]
            )

        self.assertEqual(scheduled_anchor_ids, expected_anchor_ids)
        self.assertEqual(
            len(scheduled_anchor_ids),
            len(set(scheduled_anchor_ids)),
        )
        self.assertEqual(structural_element_ids, ["parent", "child", "parent"])

    def test_schedule_uses_identity_and_dom_boundaries(self) -> None:
        scheduled = schedule_ingestion_run(
            self.connection,
            "rev_1",
            prompt_version="prompt",
        )
        self.assertEqual(scheduled["pipeline_version"], "5.0")
        self.assertEqual(scheduled["prompt_version"], "prompt")
        self.assertGreaterEqual(scheduled["unit_count"], 1)
        units = self.connection.execute(
            """
            SELECT u.*, n.source_revision_id, n.reading_order
            FROM processing_units u
            JOIN structural_nodes n ON n.node_id = u.structural_node_id
            ORDER BY u.ordinal
            """
        ).fetchall()
        self.assertTrue(all(row["source_revision_id"] == "rev_1" for row in units))
        self.assertEqual(
            [row["ordinal"] for row in units],
            list(range(len(units))),
        )
        first_keys = [row["cache_key"] for row in units]
        repeated = schedule_ingestion_run(
            self.connection,
            "rev_1",
            prompt_version="prompt",
        )
        self.assertEqual(repeated["run_id"], scheduled["run_id"])
        self.assertEqual(
            first_keys,
            [
                row["cache_key"]
                for row in self.connection.execute(
                    """
                    SELECT cache_key FROM processing_units
                    WHERE run_id = ?
                    ORDER BY ordinal
                    """,
                    (scheduled["run_id"],),
                )
            ],
        )
        changed_prompt = schedule_ingestion_run(
            self.connection,
            "rev_1",
            prompt_version="prompt-revised",
        )
        self.assertNotEqual(changed_prompt["run_id"], scheduled["run_id"])
        self.assertEqual(changed_prompt["prompt_version"], "prompt-revised")
        changed_prompt_keys = [
            row["cache_key"]
            for row in self.connection.execute(
                """
                SELECT cache_key FROM processing_units
                WHERE run_id = ?
                ORDER BY ordinal
                """,
                (changed_prompt["run_id"],),
            )
        ]
        self.assertEqual(len(changed_prompt_keys), len(first_keys))
        self.assertTrue(
            all(
                original != changed
                for original, changed in zip(first_keys, changed_prompt_keys)
            )
        )
        changed_configuration = schedule_ingestion_run(
            self.connection,
            "rev_1",
            prompt_version="prompt",
            configuration={"max_unit_chars": 4_000},
        )
        self.assertNotEqual(
            changed_configuration["run_id"], scheduled["run_id"]
        )
        with self.assertRaisesRegex(ValueError, "pipeline_version must be 5.0"):
            schedule_ingestion_run(
                self.connection,
                "rev_1",
                pipeline_version="3.0",
            )
        with self.assertRaisesRegex(ValueError, "prompt_version"):
            schedule_ingestion_run(
                self.connection,
                "rev_1",
                prompt_version=" ",
            )
        self.assertEqual(
            len(deterministic_structure_sha256(self.connection, "rev_1")),
            64,
        )

    def test_payload_is_bounded_readable_and_contains_dom_provenance(self) -> None:
        run = schedule_ingestion_run(self.connection, "rev_1")
        leased = lease_next_processing_unit(
            self.connection,
            run["run_id"],
            lease_owner="worker-a",
        )
        assert leased is not None
        payload = processing_unit_payload(self.connection, leased)
        serialized = json.dumps(payload)
        self.assertNotIn("canonical_document", serialized)
        self.assertNotIn("<!doctype html>", serialized)
        self.assertLessEqual(payload["readable_char_count"], 16_000)
        self.assertTrue(payload["heading_path"])
        self.assertTrue(payload["anchors"])
        for anchor in payload["anchors"]:
            self.assertTrue(anchor["start_element_id"])
            self.assertTrue(anchor["end_element_id"])
            self.assertEqual(
                self.document.canonical_text[
                    anchor["start_char"] : anchor["end_char"]
                ],
                anchor["exact_text"],
            )
        if any(
            anchor["start_element_id"] == "evidence"
            for anchor in payload["anchors"]
        ):
            self.assertEqual(payload["links"][0]["href"], "#failure")
            self.assertEqual(
                payload["links"][0]["target_element_id"],
                "failure",
            )

    def test_leasing_expiry_failure_resume_and_completion_are_deterministic(self) -> None:
        run = schedule_ingestion_run(self.connection, "rev_1")
        instant = datetime(2026, 1, 1, tzinfo=timezone.utc)
        first = lease_next_processing_unit(
            self.connection,
            run["run_id"],
            lease_owner="worker-a",
            lease_seconds=5,
            now=instant,
        )
        assert first is not None
        expired = lease_next_processing_unit(
            self.connection,
            run["run_id"],
            lease_owner="worker-b",
            lease_seconds=5,
            now=instant + timedelta(seconds=6),
        )
        assert expired is not None
        self.assertEqual(expired["unit_id"], first["unit_id"])
        self.assertEqual(expired["attempt_count"], 2)
        failed = fail_processing_unit(
            self.connection,
            expired["unit_id"],
            error="retry",
        )
        self.assertIn(failed["status"], {"failed", "partial"})
        resumed = resume_ingestion_run(self.connection, run["run_id"])
        self.assertEqual(resumed["status"], "queued")
        leased = lease_next_processing_unit(
            self.connection,
            run["run_id"],
            lease_owner="worker-c",
        )
        assert leased is not None
        completed = complete_processing_unit(
            self.connection,
            leased["unit_id"],
            assessment_status="no_relevant_object",
        )
        self.assertIn(completed["status"], {"running", "completed"})


if __name__ == "__main__":
    unittest.main()
