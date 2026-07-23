from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from strategy_library import (  # noqa: E402
    StrategyLibraryError,
    initialize,
    query_contract_response,
    validate_query_request,
    validate_query_response,
)


class StrategyQueryTests(unittest.TestCase):
    def test_authoritative_schema_carries_every_boundary(self) -> None:
        schemas = sorted(
            (PLUGIN_ROOT / "schemas").glob("strategy-query*.schema.json")
        )
        self.assertIn(
            "strategy-query.schema.json",
            {path.name for path in schemas},
        )
        schema = json.loads(
            (
                PLUGIN_ROOT / "schemas" / "strategy-query.schema.json"
            ).read_text(encoding="utf-8")
        )
        request = schema["$defs"]["request"]
        response = schema["$defs"]["response"]
        evidence = schema["$defs"]["evidence"]
        self.assertEqual(
            request["properties"]["contract_version"]["const"], "5.0"
        )
        self.assertIn("graph_query", request["properties"])
        for field in (
            "status",
            "execution_kind",
            "hybrid_retrieval_used",
            "library_snapshot",
            "retrieval_trace",
            "query_route",
            "graph_result",
            "validation",
            "abstention",
        ):
            self.assertIn(field, response["required"])
        for field in (
            "evidence_id",
            "source_revision_id",
            "structural_node_id",
            "anchor_id",
            "exact_excerpt",
            "start_char",
            "end_char",
            "element_locator",
            "portable_href",
            "speaker",
            "timestamp_start",
            "timestamp_end",
        ):
            self.assertIn(field, evidence["required"])
        self.assertEqual(
            schema["$defs"]["graph_filters"],
            {"$ref": "#/$defs/graph_constraints"},
        )

    def test_request_accepts_closed_explicit_graph_query(self) -> None:
        normalized = validate_query_request(
            {
                "contract_version": "5.0",
                "operation": "query",
                "query": "How are these related?",
                "graph_query": {
                    "intent": "relationship_path",
                    "node_ids": ["ver_a", "ver_b"],
                    "graph_policy": {"mode": "bounded_homogeneous_path"},
                },
            }
        )
        self.assertEqual(
            normalized["graph_query"]["intent"], "relationship_path"
        )
        with self.assertRaises(StrategyLibraryError):
            validate_query_request(
                {
                    "contract_version": "5.0",
                    "operation": "query",
                    "query": "unsafe",
                    "graph_query": {
                        "intent": "relationship_path",
                        "node_ids": ["ver_a"],
                        "unsafe_sql": "SELECT canonical_document FROM source_revisions",
                    },
                }
            )
        with self.assertRaises(StrategyLibraryError):
            validate_query_request(
                {
                    "contract_version": "3.0",
                    "operation": "query",
                    "query": "legacy",
                }
            )
        for invalid_as_of in (
            {"valid_at": "not-a-date"},
            {
                "valid_at": "2026-01-01T00:00:00Z",
                "recorded_at": "2026-01-01",
            },
            {"valid_at": "2026-01-01T00:00:00"},
        ):
            with self.assertRaises(StrategyLibraryError):
                validate_query_request(
                    {
                        "contract_version": "5.0",
                        "operation": "query",
                        "query": "temporal",
                        "as_of": invalid_as_of,
                    }
                )

    def test_hybrid_and_explicit_graph_boundaries_do_not_blur(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(root)
            hybrid = query_contract_response(
                root,
                {
                    "contract_version": "5.0",
                    "operation": "query",
                    "query": "unindexed concept",
                },
            )
            self.assertEqual(hybrid["execution_kind"], "hybrid_retrieval")
            self.assertTrue(hybrid["hybrid_retrieval_used"])
            self.assertIsNone(hybrid["graph_result"])

            explicit = query_contract_response(
                root,
                {
                    "contract_version": "5.0",
                    "operation": "query",
                    "query": "Trace the relationship",
                    "graph_query": {
                        "intent": "relationship_path",
                        "node_ids": ["invented_a", "invented_b"],
                    },
                },
            )
            self.assertEqual(explicit["status"], "abstained")
            self.assertEqual(explicit["execution_kind"], "graph_plan")
            self.assertFalse(explicit["hybrid_retrieval_used"])
            self.assertEqual(explicit["results"], [])
            self.assertIsNotNone(explicit["graph_result"])

    def test_response_validator_rejects_cross_field_and_locator_conflicts(
        self,
    ) -> None:
        response = {
            "status": "ok",
            "execution_kind": "hybrid_retrieval",
            "hybrid_retrieval_used": True,
            "result_count": 1,
            "results": [
                {
                    "evidence": [
                        {
                            "element_locator": {
                                "start_element_id": "p1",
                                "start_element_offset": 5,
                                "end_element_id": "p1",
                                "end_element_offset": 4,
                            },
                            "timestamp_start": 5.0,
                            "timestamp_end": 5.0,
                            "portable_href": "/private/book.html#p1",
                            "portable_href_unavailable_reason": None,
                        }
                    ]
                }
            ],
            "ranking": [],
            "graph_result": None,
        }
        with self.assertRaises(StrategyLibraryError):
            validate_query_response(response)

    def test_response_validator_rejects_contract_and_raw_source_mutations(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(root)
            valid = query_contract_response(
                root,
                {
                    "contract_version": "5.0",
                    "operation": "query",
                    "query": "unindexed concept",
                },
            )
        mutations = []
        missing_contract = copy.deepcopy(valid)
        del missing_contract["contract_version"]
        mutations.append(missing_contract)
        legacy = copy.deepcopy(valid)
        legacy["contract_version"] = "3.0"
        mutations.append(legacy)
        wrong_operation = copy.deepcopy(valid)
        wrong_operation["operation"] = "delete"
        mutations.append(wrong_operation)
        missing_snapshot = copy.deepcopy(valid)
        del missing_snapshot["library_snapshot"]
        mutations.append(missing_snapshot)
        for field in ("raw_html", "source_payload", "source_text", "full_text"):
            leaked = copy.deepcopy(valid)
            leaked["retrieval_trace"]["signals"] = [
                {
                    "version_id": "ver_x",
                    "signal_type": "test",
                    "raw_score": 1.0,
                    "rank": 1,
                    "normalized_contribution": 1.0,
                    "details": {field: "secret"},
                }
            ]
            mutations.append(leaked)
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                with self.assertRaises(StrategyLibraryError):
                    validate_query_response(mutation)

    def test_response_validator_decodes_href_and_binds_fragment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(root)
            valid = query_contract_response(
                root,
                {
                    "contract_version": "5.0",
                    "operation": "query",
                    "query": "unindexed concept",
                },
            )
        evidence = {
            "evidence_id": "evi_x",
            "anchor_id": "anc_x",
            "source_revision_id": "rev_x",
            "source_id": "src_x",
            "source_title": "Source",
            "structural_node_id": "node_x",
            "exact_excerpt": "Evidence.",
            "start_char": 0,
            "end_char": 9,
            "element_locator": {
                "start_element_id": "constraint",
                "start_element_offset": 0,
                "end_element_id": "constraint",
                "end_element_offset": 9,
            },
            "portable_href": "sources/book.html#constraint",
            "portable_href_unavailable_reason": None,
            "speaker": None,
            "timestamp_start": None,
            "timestamp_end": None,
            "published_at": None,
            "source_event_at": None,
            "evidence_role": "support",
            "confidence": 1.0,
            "note": "",
        }
        card = {
            "version_id": "ver_x",
            "object_id": "obj_x",
            "version_number": 1,
            "object_type": "framework",
            "canonical_key": "x",
            "claim_type": "statement",
            "title": "X",
            "principle": "X",
            "mechanism": "",
            "applicability": "",
            "contraindications": "",
            "summary": "",
            "confidence": 1.0,
            "recorded_at": "2026-01-01T00:00:00Z",
            "evidence": [evidence],
        }
        valid["results"] = [card]
        valid["ranking"] = [
            {
                "version_id": "ver_x",
                "mmr_score": 1.0,
                "relevance_score": 1.0,
                "max_similarity": 0.0,
            }
        ]
        valid["result_count"] = 1
        validate_query_response(valid)
        invalid_values = []
        invalid_version = copy.deepcopy(valid)
        invalid_version["results"][0]["version_number"] = 0
        invalid_values.append(invalid_version)
        invalid_card_confidence = copy.deepcopy(valid)
        invalid_card_confidence["results"][0]["confidence"] = 2.0
        invalid_values.append(invalid_card_confidence)
        invalid_start = copy.deepcopy(valid)
        invalid_start["results"][0]["evidence"][0]["start_char"] = -1
        invalid_values.append(invalid_start)
        invalid_end = copy.deepcopy(valid)
        invalid_end["results"][0]["evidence"][0]["end_char"] = 0
        invalid_values.append(invalid_end)
        invalid_evidence_confidence = copy.deepcopy(valid)
        invalid_evidence_confidence["results"][0]["evidence"][0][
            "confidence"
        ] = 2.0
        invalid_values.append(invalid_evidence_confidence)
        invalid_generated_at = copy.deepcopy(valid)
        invalid_generated_at["library_snapshot"]["generated_at"] = "not-a-date"
        invalid_values.append(invalid_generated_at)
        invalid_rank_id = copy.deepcopy(valid)
        invalid_rank_id["ranking"][0]["version_id"] = "ver_other"
        invalid_values.append(invalid_rank_id)
        invalid_nan = copy.deepcopy(valid)
        invalid_nan["ranking"][0]["mmr_score"] = float("nan")
        invalid_values.append(invalid_nan)
        for mutation in invalid_values:
            with self.assertRaises(StrategyLibraryError):
                validate_query_response(mutation)
        for unsafe_href in (
            "sources/%2e%2e/secret.html#constraint",
            "sources/%2Fprivate/book.html#constraint",
            "sources/book.html#wrong",
        ):
            hostile = copy.deepcopy(valid)
            hostile["results"][0]["evidence"][0][
                "portable_href"
            ] = unsafe_href
            with self.subTest(href=unsafe_href):
                with self.assertRaises(StrategyLibraryError):
                    validate_query_response(hostile)


if __name__ == "__main__":
    unittest.main()
