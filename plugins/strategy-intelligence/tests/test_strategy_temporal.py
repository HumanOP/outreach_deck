from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
sys.path.insert(0, str(PLUGIN_ROOT / "tests"))

from strategy_schema import create_schema  # noqa: E402
from strategy_temporal import (  # noqa: E402
    TemporalError,
    add_assertion,
    assertions_as_of,
    validate_assertion,
    validate_interval,
)
from test_strategy_ontology import seed_object_graph  # noqa: E402


class StrategyTemporalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)
        seed_object_graph(self.connection)

    def tearDown(self) -> None:
        self.connection.close()

    def test_interval_is_half_open_and_requires_start(self) -> None:
        with self.assertRaises(TemporalError):
            validate_interval(
                valid_from=None,
                valid_to="2025-01-01T00:00:00Z",
            )
        with self.assertRaises(TemporalError):
            validate_interval(
                valid_from="2025-01-01T00:00:00Z",
                valid_to="2025-01-01T00:00:00Z",
            )

    def test_assertion_validation_keeps_valid_and_system_time_separate(self) -> None:
        result = validate_assertion(
            {
                "subject_version_id": "ver_test",
                "predicate": "works_in",
                "object_ref_kind": "literal",
                "object_ref_id": "early-stage teams",
                "qualifiers": {"market": "uncertain"},
                "confidence": 0.8,
                "valid_from": "2020-01-01T00:00:00Z",
                "valid_to": "2030-01-01T00:00:00Z",
                "recorded_at": "2024-01-01T00:00:00Z",
            }
        )
        self.assertEqual(result["valid_from"], "2020-01-01T00:00:00Z")
        self.assertEqual(result["recorded_at"], "2024-01-01T00:00:00Z")

    def test_as_of_queries_apply_both_time_axes(self) -> None:
        assertion_id = add_assertion(
            self.connection,
            {
                "subject_version_id": "ver_test",
                "predicate": "works_in",
                "object_ref_kind": "literal",
                "object_ref_id": "queues",
                "confidence": 0.8,
                "valid_from": "2020-01-01T00:00:00Z",
                "valid_to": "2030-01-01T00:00:00Z",
                "recorded_at": "2024-01-01T00:00:00Z",
                "retired_at": "2025-01-01T00:00:00Z",
                "retirement_reason": "Superseded by better evidence.",
            },
            evidence=[
                {
                    "anchor_id": "anc_test",
                    "support_type": "support",
                    "exact_excerpt": "Evidence.",
                }
            ],
        )
        visible = assertions_as_of(
            self.connection,
            valid_at="2024-06-01T00:00:00Z",
            recorded_at="2024-06-01T00:00:00Z",
        )
        self.assertEqual([row["assertion_id"] for row in visible], [assertion_id])
        retired = assertions_as_of(
            self.connection,
            valid_at="2024-06-01T00:00:00Z",
            recorded_at="2026-01-01T00:00:00Z",
        )
        self.assertEqual(retired, [])
        outside_valid_time = assertions_as_of(
            self.connection,
            valid_at="2031-01-01T00:00:00Z",
            recorded_at="2024-06-01T00:00:00Z",
        )
        self.assertEqual(outside_valid_time, [])


if __name__ == "__main__":
    unittest.main()
