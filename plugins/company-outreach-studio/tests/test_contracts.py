from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from contracts import (  # noqa: E402
    ContractError,
    validate_claim_record,
    validate_gate_payload,
    validate_strategy_query,
    validate_strategy_response
)


class ContractTests(unittest.TestCase):
    @staticmethod
    def _strategy_evidence() -> dict:
        return {
            "evidence_id": "evi_a1",
            "anchor_id": "anc_a1",
            "source_revision_id": "rev_a1",
            "source_id": "src_a1",
            "source_title": "Constraint Talk",
            "structural_node_id": "node_a1",
            "start_char": 0,
            "end_char": 34,
            "element_locator": {
                "start_element_id": "constraint",
                "start_element_offset": 0,
                "end_element_id": "constraint",
                "end_element_offset": 34,
            },
            "portable_href": "sources/constraint-talk.html#constraint",
            "portable_href_unavailable_reason": None,
            "speaker": "Test thinker",
            "timestamp_start": 10.0,
            "timestamp_end": 15.0,
            "published_at": "2025-01-01",
            "source_event_at": None,
            "evidence_role": "support",
            "exact_excerpt": "Start with the binding constraint.",
            "confidence": 0.95,
            "note": "",
        }

    @classmethod
    def _strategy_response(cls) -> dict:
        results = [
            {
                "version_id": "ver_a1",
                "object_id": "obj_a1",
                "version_number": 1,
                "object_type": "framework",
                "canonical_key": "constraint-first",
                "claim_type": "statement",
                "title": "Constraint first",
                "principle": "Start with the binding constraint.",
                "mechanism": "Relieving it increases system throughput.",
                "applicability": "Use when one constraint limits outcomes.",
                "contraindications": "Observe first when the constraint is unclear.",
                "summary": "",
                "confidence": 0.9,
                "recorded_at": "2026-07-18T00:00:00+00:00",
                "evidence": [cls._strategy_evidence()],
            }
        ]
        return {
            "contract_version": "5.0",
            "operation": "query",
            "status": "ok",
            "execution_kind": "hybrid_retrieval",
            "hybrid_retrieval_used": True,
            "request_id": "req_a1",
            "query": "constraint",
            "result_count": 1,
            "results": results,
            "ranking": [
                {
                    "version_id": "ver_a1",
                    "mmr_score": 0.91,
                    "relevance_score": 0.92,
                    "max_similarity": 0.1,
                }
            ],
            "library_snapshot": {
                "library_id": "lib_a1",
                "storage_schema_version": 5,
                "ontology_release_id": None,
                "snapshot_sha256": "a" * 64,
                "generated_at": "2026-07-18T00:00:00+00:00",
            },
            "retrieval_trace": {
                "retrieval_run_id": "ret_a1",
                "persisted": False,
                "candidates": [
                    {
                        "version_id": "ver_a1",
                        "final_rank": 1,
                        "final_score": 0.92,
                        "selected": True,
                        "exclusion_reason": "",
                    }
                ],
                "signals": [
                    {
                        "version_id": "ver_a1",
                        "signal_type": "bm25",
                        "raw_score": 2.1,
                        "rank": 1,
                        "normalized_contribution": 0.92,
                        "details": {},
                    }
                ],
                "paths": [],
            },
            "query_route": None,
            "graph_result": None,
            "validation": None,
            "abstention": None,
            "limitations": [
                "Confidence describes evidence support, not predicted outcomes."
            ],
        }

    def test_claim_kinds_require_their_semantic_support(self) -> None:
        base = {
            "claim_id": "clm_1",
            "case_id": "case_1",
            "lane": "operations",
            "statement": "The workflow is constrained.",
            "confidence": "medium",
            "evidence_ids": [],
        }
        with self.assertRaisesRegex(ContractError, "fact claims require"):
            validate_claim_record({**base, "kind": "fact"})
        with self.assertRaisesRegex(ContractError, "validation_plan"):
            validate_claim_record({**base, "kind": "assumption"})
        with self.assertRaisesRegex(ContractError, "falsifier"):
            validate_claim_record({**base, "kind": "hypothesis"})
        with self.assertRaisesRegex(ContractError, "resolution_path"):
            validate_claim_record({**base, "kind": "unknown"})

        validate_claim_record(
            {
                **base,
                "kind": "assumption",
                "validation_plan": "Ask the operator and inspect cycle-time data.",
            }
        )

    def test_opportunity_gate_is_exactly_three_and_has_no_score_field(self) -> None:
        card = {
            "opportunity_id": "opp_1",
            "title": "A specific wedge",
            "leverage_mechanism": "Reinforces the core loop",
            "evidence_strength": "mixed",
            "strongest_evidence": "ev_1",
            "biggest_uncertainty": "Adoption frequency",
        }
        payload = {
            "gate_type": "opportunity_cards",
            "case_id": "case_1",
            "cards": [
                card,
                {**card, "opportunity_id": "opp_2"},
                {**card, "opportunity_id": "opp_3"},
            ],
            "recommended_opportunity_id": "opp_1",
        }
        validate_gate_payload(payload)
        with self.assertRaisesRegex(ContractError, "exactly three"):
            validate_gate_payload({**payload, "cards": payload["cards"][:2]})
        scored = copy.deepcopy(payload)
        scored["cards"][0]["score"] = 9.4
        with self.assertRaisesRegex(ContractError, "unsupported fields"):
            validate_gate_payload(scored)

    def test_strategy_result_count_and_ranking_are_checked(self) -> None:
        response = self._strategy_response()
        validate_strategy_response(response)

        response["result_count"] = 2
        with self.assertRaisesRegex(ContractError, "results length"):
            validate_strategy_response(response)

        response = self._strategy_response()
        response["ranking"][0]["version_id"] = "ver_b1"
        with self.assertRaisesRegex(ContractError, "contain returned versions"):
            validate_strategy_response(response)

        response = self._strategy_response()
        response["ranking"].append(
            {
                "version_id": "ver_b1",
                "mmr_score": 0.4,
                "relevance_score": 0.5,
                "max_similarity": 0.2,
            }
        )
        validate_strategy_response(response)

    def test_strategy_accepts_compact_sourced_object_cards(self) -> None:
        validate_strategy_response(self._strategy_response())

    def test_strategy_rejects_unknown_nested_fields_and_weak_evidence(self) -> None:
        cases: list[tuple[str, callable]] = [
            (
                "unsupported fields",
                lambda value: value["results"][0]["evidence"][0].__setitem__(
                    "unexpected", "value"
                ),
            ),
            (
                "evidence_role is invalid",
                lambda value: value["results"][0]["evidence"][0].__setitem__(
                    "evidence_role", "citation"
                ),
            ),
            (
                "invalid anchor identifier",
                lambda value: value["results"][0]["evidence"][0].__setitem__(
                    "anchor_id", "anchor-1"
                ),
            ),
            (
                "confidence must be between",
                lambda value: value["results"][0]["evidence"][0].__setitem__(
                    "confidence", 1.1
                ),
            ),
        ]
        for message, mutate in cases:
            response = self._strategy_response()
            mutate(response)
            with self.subTest(message=message):
                with self.assertRaisesRegex(ContractError, message):
                    validate_strategy_response(response)

    def test_strategy_requires_trace_and_snapshot(self) -> None:
        response = self._strategy_response()
        response["retrieval_trace"]["persisted"] = "no"
        with self.assertRaisesRegex(ContractError, "must be a boolean"):
            validate_strategy_response(response)

        response = self._strategy_response()
        response["library_snapshot"]["storage_schema_version"] = 2
        with self.assertRaisesRegex(ContractError, "must be 5"):
            validate_strategy_response(response)

        response = self._strategy_response()
        response["library_snapshot"]["snapshot_sha256"] = "not-a-digest"
        with self.assertRaisesRegex(ContractError, "64 lowercase hex"):
            validate_strategy_response(response)

    def test_strategy_rejects_legacy_identity_wrong_operation_and_missing_snapshot(self) -> None:
        cases: list[tuple[str, callable]] = [
            (
                "contract_version",
                lambda value: value.__setitem__("contract_version", "3.0"),
            ),
            (
                "operation",
                lambda value: value.__setitem__("operation", "export"),
            ),
            (
                "library_snapshot",
                lambda value: value.pop("library_snapshot"),
            ),
        ]
        for message, mutate in cases:
            response = self._strategy_response()
            mutate(response)
            with self.subTest(message=message):
                with self.assertRaisesRegex(ContractError, message):
                    validate_strategy_response(response)

    def test_strategy_accepts_closed_graph_query_and_structured_outcomes(self) -> None:
        validate_strategy_query(
            {
                "contract_version": "5.0",
                "operation": "query",
                "query": "Show the evidence-backed constraint path.",
                "graph_query": {
                    "intents": ["relationship_path", "counterevidence"],
                    "subjects": {"object_ids": ["obj_a1"], "free_text": ["constraint"]},
                    "constraints": {
                        "max_hops": 2,
                        "required_evidence_roles": ["support", "counterevidence"],
                        "require_evidence": True,
                    },
                    "evidence_policy": {
                        "mode": "source_required",
                        "counterevidence_required": True,
                    },
                    "combine": "intersection",
                },
            }
        )
        response = self._strategy_response()
        response["status"] = "partial"
        response["execution_kind"] = "graph_plan"
        response["hybrid_retrieval_used"] = False
        report = {
            "contract_version": "1.0",
            "valid": True,
            "summary": {"error_count": 0, "warning_count": 0, "info_count": 0},
            "issues": [],
        }
        response["query_route"] = {
            "router_version": "5.0",
            "query_plan_contract_version": "1.0",
            "status": "planned",
            "route": "explicit",
            "classifier_calls": 0,
            "intents": ["relationship_path"],
            "subjects": {"object_ids": ["obj_a1"]},
            "unresolved_subjects": [],
            "entity_filters": {},
            "evidence_policy": {},
            "graph_policy": {},
            "output": {},
            "plan": {"operations": []},
            "fallback": None,
            "clarification": None,
            "validation": report,
        }
        response["graph_result"] = {
            "contract_version": "5.0",
            "status": "partial",
            "execution_kind": "graph_plan",
            "hybrid_retrieval_used": False,
            "ontology_release_id": None,
            "operation_results": [],
            "final_result": [
                {
                    "direct": False,
                    "derived": True,
                    "system_derived": True,
                    "portable_href": "sources/constraint-talk.html#constraint",
                    "portable_href_unavailable_reason": None,
                    "start_element_id": "constraint",
                }
            ],
            "budgets": {"max_hops": 2},
            "diagnostics": [],
            "abstention": None,
            "validation": report,
        }
        response["validation"] = report
        validate_strategy_response(response)

    def test_strategy_rejects_unsafe_or_mismatched_portable_hrefs(self) -> None:
        for href in (
            "../private/book.html#constraint",
            "/absolute/book.html#constraint",
            "https://example.com/book.html#constraint",
            "sources/book.html?raw=1#constraint",
            "sources/book.txt#constraint",
            "sources/book.html#other",
        ):
            response = self._strategy_response()
            response["results"][0]["evidence"][0]["portable_href"] = href
            with self.subTest(href=href):
                with self.assertRaisesRegex(ContractError, "portable_href"):
                    validate_strategy_response(response)

        response = self._strategy_response()
        evidence = response["results"][0]["evidence"][0]
        evidence["portable_href"] = None
        evidence["portable_href_unavailable_reason"] = ""
        with self.assertRaisesRegex(ContractError, "non-empty string"):
            validate_strategy_response(response)

    def test_strategy_rejects_hidden_source_payloads_in_open_trace_and_graph_fields(self) -> None:
        for branch, mutate in (
            (
                "trace",
                lambda value: value["retrieval_trace"]["signals"][0]["details"].__setitem__(
                    "stored_path", "sources/private.html"
                ),
            ),
            (
                "validation",
                lambda value: value.__setitem__(
                    "validation",
                    {
                        "contract_version": "1.0",
                        "valid": False,
                        "summary": {
                            "error_count": 1,
                            "warning_count": 0,
                            "info_count": 0,
                        },
                        "issues": [{"canonical_text": "entire private source"}],
                    },
                ),
            ),
        ):
            response = self._strategy_response()
            mutate(response)
            with self.subTest(branch=branch):
                with self.assertRaisesRegex(ContractError, "forbidden source payload"):
                    validate_strategy_response(response)

if __name__ == "__main__":
    unittest.main()
