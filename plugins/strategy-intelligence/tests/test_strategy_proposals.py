from __future__ import annotations

import hashlib
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from strategy_proposals import (  # noqa: E402
    apply_proposal_batch,
    stage_proposal_batch,
)
from strategy_schema import create_schema  # noqa: E402
from strategy_validation import StrategyValidationError  # noqa: E402


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class StrategyProposalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)
        text = "Evidence one.\nEvidence two."
        self.connection.execute("INSERT INTO sources(source_id) VALUES ('src_1')")
        self.connection.execute(
            """
            INSERT INTO source_revisions(
                revision_id, source_id, revision_number, title, creator,
                source_kind, canonical_document, canonical_text,
                document_sha256, text_sha256, revision_sha256, stored_path,
                converter_kind, converter_version, serializer_version,
                parser_version
            ) VALUES (
                'rev_1', 'src_1', 1, 'Source', 'Author', 'notes',
                '<!doctype html>', ?, ?, ?, ?, 'rev_1.html',
                'text', '5.0', 'semantic-html-1', 'dom-parser-1'
            )
            """,
            (text, _digest("document"), _digest(text), _digest("revision")),
        )
        self.connection.execute(
            """
            INSERT INTO structural_nodes(
                node_id, source_revision_id, parent_node_id, node_kind,
                tag_name, element_id, dom_path, title, reading_order,
                start_char, end_char
            ) VALUES (
                'node_1', 'rev_1', NULL, 'block', 'p', 'evidence',
                '/html[1]/body[1]/article[1]/p[1]', 'Evidence', 0, 0, 29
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
                'anc_1', 'rev_1', 'node_1', 'paragraph', 'Evidence one.',
                0, 13, 'evidence', 'evidence', 0, 13
            )
            """
        )
        self.connection.execute(
            """
            INSERT INTO ingestion_runs(
                run_id, revision_id, pipeline_version, prompt_version,
                configuration_sha256, started_at, status
            ) VALUES (
                'run_1', 'rev_1', '5.0', 'strategy-extraction', ?,
                '2026-01-01T00:00:00Z', 'running'
            )
            """,
            ("a" * 64,),
        )
        self.connection.execute(
            """
            INSERT INTO processing_units(
                unit_id, run_id, structural_node_id, start_anchor_id,
                end_anchor_id, ordinal, cache_key, state, lease_owner
            ) VALUES (
                'unit_1', 'run_1', 'node_1', 'anc_1', 'anc_1', 0, ?,
                'leased', 'test'
            )
            """,
            ("b" * 64,),
        )
        self.connection.commit()

    def tearDown(self) -> None:
        self.connection.close()

    @staticmethod
    def evidence() -> list[dict[str, object]]:
        return [
            {
                "anchor_id": "anc_1",
                "evidence_role": "support",
                "exact_excerpt": "Evidence one.",
                "confidence": 1.0,
            }
        ]

    def object_proposal(self, key: str, title: str) -> dict[str, object]:
        return {
            "kind": "object",
            "payload": {
                "object_type": "principle",
                "canonical_key": key,
                "claim_type": "statement",
                "title": title,
                "principle": title,
                "confidence": 0.9,
                "evidence": self.evidence(),
            },
        }

    def batch(self, proposals: list[dict[str, object]]) -> dict[str, object]:
        return {
            "proposal_schema_version": "5.0",
            "processing_unit_id": "unit_1",
            "section_assessment": {
                "status": "objects_found" if proposals else "no_relevant_object",
                "assessment_summary": "Deterministic assessment.",
            },
            "proposals": proposals,
        }

    def stage(self, batch: dict[str, object]) -> dict[str, object]:
        return stage_proposal_batch(
            self.connection,
            batch=batch,
            expected_processing_unit_id="unit_1",
            model_id="test-model",
            prompt_version="strategy-extraction",
        )

    def test_complete_batch_resolves_canonical_key_refs_and_applies(self) -> None:
        batch = self.batch(
            [
                self.object_proposal("first-principle", "First principle"),
                self.object_proposal("second-principle", "Second principle"),
                {
                    "kind": "relationship",
                    "payload": {
                        "source_object_canonical_key": "first-principle",
                        "target_object_canonical_key": "second-principle",
                        "relationship_type": "related_to",
                        "claim_type": "inference",
                        "summary": "The principles reinforce one decision.",
                        "confidence": 0.8,
                        "evidence": self.evidence(),
                    },
                },
            ]
        )
        staged = self.stage(batch)
        applied = apply_proposal_batch(
            self.connection, staged["proposal_batch_id"]
        )
        self.assertEqual(staged["proposal_schema_version"], "5.0")
        self.assertEqual(applied["state"], "applied")
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM knowledge_objects"
            ).fetchone()[0],
            2,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM object_relationships"
            ).fetchone()[0],
            1,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT state FROM processing_units WHERE unit_id = 'unit_1'"
            ).fetchone()[0],
            "completed",
        )

    def test_invalid_complete_envelopes_never_reach_staging(self) -> None:
        cases = []
        wrong_version = self.batch([self.object_proposal("one", "One")])
        wrong_version["proposal_schema_version"] = "3.0"
        cases.append(wrong_version)
        unknown = self.batch([self.object_proposal("one", "One")])
        unknown["legacy"] = True
        cases.append(unknown)
        mismatch = self.batch([self.object_proposal("one", "One")])
        mismatch["processing_unit_id"] = "unit_other"
        cases.append(mismatch)
        unresolved = self.batch(
            [
                {
                    "kind": "position",
                    "payload": {
                        "object_canonical_key": "missing",
                        "thinker_name": "Thinker",
                        "stance": "supports",
                        "position_summary": "Position",
                        "confidence": 0.8,
                        "evidence": self.evidence(),
                    },
                }
            ]
        )
        cases.append(unresolved)

        for batch in cases:
            with self.subTest(batch=batch), self.assertRaises(
                StrategyValidationError
            ):
                self.stage(batch)
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM proposal_batches"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM section_assessments"
            ).fetchone()[0],
            0,
        )

    def test_apply_failure_rolls_back_every_canonical_write(self) -> None:
        staged = self.stage(
            self.batch([self.object_proposal("atomic", "Atomic principle")])
        )
        with patch(
            "strategy_proposals.rebuild_search_document",
            side_effect=RuntimeError("injected apply failure"),
        ), self.assertRaisesRegex(RuntimeError, "injected"):
            apply_proposal_batch(self.connection, staged["proposal_batch_id"])
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM knowledge_objects"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM proposal_applications"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT state FROM proposal_batches"
            ).fetchone()[0],
            "validated",
        )

    def test_apply_uses_registry_validation_and_rolls_back_self_link(self) -> None:
        staged = self.stage(
            self.batch(
                [
                    self.object_proposal("self-linked", "Self linked"),
                    {
                        "kind": "relationship",
                        "payload": {
                            "source_object_canonical_key": "self-linked",
                            "target_object_canonical_key": "self-linked",
                            "relationship_type": "example_of",
                            "claim_type": "statement",
                            "summary": "Invalid self relation.",
                            "confidence": 0.8,
                            "evidence": self.evidence(),
                        },
                    },
                ]
            )
        )
        with self.assertRaises(StrategyValidationError) as caught:
            apply_proposal_batch(self.connection, staged["proposal_batch_id"])
        self.assertIn(
            "RELATION_SELF_LINK_FORBIDDEN",
            {issue.code for issue in caught.exception.report.issues},
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM knowledge_objects"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM object_relationships"
            ).fetchone()[0],
            0,
        )


if __name__ == "__main__":
    unittest.main()
