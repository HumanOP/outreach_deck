from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from strategy_graph_query import (  # noqa: E402
    GRAPH_OPERATION_NAMES,
    execute_graph_plan,
    validate_graph_plan,
)
from strategy_query_router import (  # noqa: E402
    canonical_query_route_json,
    route_strategy_query,
)
from strategy_ontology import add_relationship, add_term, seed_ontology  # noqa: E402
from strategy_schema import create_schema  # noqa: E402


def operation_names(response):
    plan = response.get("plan") or response.get("rejected_plan") or {}
    return [operation["op"] for operation in plan.get("operations", ())]


def evidence_connection(roles):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    create_schema(connection)
    for object_id, version_id in (("obj_a", "ver_a"), ("obj_b", "ver_b")):
        connection.execute(
            """
            INSERT INTO knowledge_objects(
                object_id, object_type, canonical_key, current_version_id
            ) VALUES (?, 'framework', ?, ?)
            """,
            (object_id, object_id, version_id),
        )
        connection.execute(
            """
            INSERT INTO object_versions(
                version_id, object_id, version_number, claim_type, title,
                principle, confidence, material_sha256, recorded_at
            ) VALUES (?, ?, 1, 'statement', ?, 'Principle', 0.9, ?, ?)
            """,
            (
                version_id,
                object_id,
                object_id,
                f"material-{object_id}",
                "2026-01-01T00:00:00Z",
            ),
        )
    connection.execute(
        """
        INSERT INTO object_relationships(
            relationship_id, source_version_id, target_version_id,
            relationship_type, claim_type, summary, confidence, recorded_at
        ) VALUES (
            'rel_ab', 'ver_a', 'ver_b', 'related_to', 'statement',
            'A relates to B.', 0.8, '2026-01-01T00:00:00Z'
        )
        """
    )
    digest = hashlib.sha256(b"evidence").hexdigest()
    connection.execute("INSERT INTO sources(source_id) VALUES ('src_router')")
    connection.execute(
        """
        INSERT INTO source_revisions(
            revision_id, source_id, revision_number, title, source_kind,
            canonical_document, canonical_text, canonical_format,
            document_sha256, text_sha256, revision_sha256, stored_path,
            converter_kind, converter_version, serializer_version,
            parser_version
        ) VALUES (
            'rev_router', 'src_router', 1, 'Router evidence', 'notes',
            '<!doctype html><html><body><article id="doc"><p id="proof">Evidence.</p></article></body></html>',
            'Evidence.', 'semantic_html', ?, ?, ?,
            'sources/router.html', 'test', '5.0', 'semantic_html',
            'semantic_html'
        )
        """,
        (digest, digest, digest),
    )
    connection.execute(
        """
        INSERT INTO structural_nodes(
            node_id, source_revision_id, node_kind, tag_name, element_id,
            dom_path, title, reading_order, start_char, end_char
        ) VALUES (
            'node_router', 'rev_router', 'document', 'article', 'doc',
            '/html[1]/body[1]/article[1]', 'Router evidence', 0, 0, 9
        )
        """
    )
    for index, role in enumerate(roles):
        anchor_id = f"anchor_{role}"
        connection.execute(
            """
            INSERT INTO anchors(
                anchor_id, source_revision_id, structural_node_id, anchor_kind,
                exact_text, start_char, end_char, start_element_id,
                end_element_id, start_element_offset, end_element_offset
            ) VALUES (?, 'rev_router', 'node_router', 'paragraph',
                      ?, ?, ?, 'proof', 'proof', ?, ?)
            """,
            (
                anchor_id,
                f"{role} evidence",
                index,
                index + 1,
                index,
                index + 1,
            ),
        )
        connection.execute(
            """
            INSERT INTO relationship_evidence(
                evidence_id, relationship_id, anchor_id, evidence_role,
                exact_excerpt, confidence
            ) VALUES (?, 'rel_ab', ?, ?, ?, 1.0)
            """,
            (
                f"evidence_{index}",
                anchor_id,
                role,
                f"{role} evidence",
            ),
        )
    connection.commit()
    return connection


class StrategyQueryRouterTests(unittest.TestCase):
    def assert_closed_valid_plan(self, response):
        self.assertEqual(response["status"], "planned", response)
        plan = response["plan"]
        self.assertTrue(validate_graph_plan(plan).valid)
        self.assertTrue(
            all(operation["op"] in GRAPH_OPERATION_NAMES for operation in plan["operations"])
        )

    def test_explicit_ids_filters_and_intent_take_precedence_without_classifier(self):
        calls = []

        def classifier(_payload):
            calls.append(True)
            return {"intents": ["unknown"], "confidence": 1.0}

        response = route_strategy_query(
            {
                "text": "vague prose that would otherwise be unresolved",
                "intent": "relationship_path",
                "object_ids": ["object_a", "object_b"],
                "filters": {
                    "relation_allowlist": ["object.related_to"],
                    "minimum_confidence": 0.7,
                    "as_of": "2026-07-01T00:00:00+00:00",
                },
            },
            classifier=classifier,
        )

        self.assert_closed_valid_plan(response)
        self.assertEqual(calls, [])
        self.assertEqual(response["classifier_calls"], 0)
        self.assertEqual(response["route"], "explicit")
        self.assertEqual(
            response["plan"]["seed"]["node_ids"], ["object_a", "object_b"]
        )
        self.assertEqual(
            response["plan"]["constraints"]["relations"], ["object.related_to"]
        )
        self.assertEqual(response["plan"]["constraints"]["min_confidence"], 0.7)
        self.assertIn("expand_path", operation_names(response))

    def test_lexical_multi_intent_comparison_disagreement_and_evidence_is_lossless(self):
        response = route_strategy_query(
            {
                "text": "Compare whether these disagree and quote exact evidence.",
                "node_ids": ["object_a", "object_b"],
                "evidence_policy": {
                    "counterevidence_required": True,
                    "citation_excerpt_required": True,
                },
                "output": "comparison_matrix",
            }
        )

        self.assert_closed_valid_plan(response)
        self.assertEqual(
            response["intents"],
            [
                "evidence_quotation",
                "comparison",
                "agreement_disagreement_contradiction",
            ],
        )
        self.assertEqual(response["classifier_calls"], 0)
        self.assertEqual(
            {subplan["intent"] for subplan in response["subplans"]},
            set(response["intents"]),
        )
        names = operation_names(response)
        self.assertIn("get_evidence", names)
        self.assertEqual(names.count("compare_subgraphs"), 2)
        self.assertIn("get_thinker_positions", names)
        self.assertEqual(
            response["combination"]["kind"], "ordered_presentation"
        )
        self.assertTrue(response["plan"]["constraints"]["require_evidence"])
        self.assertIn(
            "counterevidence",
            response["plan"]["constraints"]["required_evidence_roles"],
        )

    def test_high_confidence_lexical_route_never_calls_classifier(self):
        def classifier(_payload):
            raise AssertionError("classifier must not be called")

        response = route_strategy_query(
            {
                "text": "Explain the mechanism and failure condition.",
                "node_ids": ["object"],
            },
            classifier=classifier,
        )

        self.assert_closed_valid_plan(response)
        self.assertEqual(response["classifier_calls"], 0)
        self.assertEqual(
            response["intents"],
            ["explanation_mechanism", "limitation_failure_condition"],
        )

    def test_classifier_is_called_at_most_once_and_only_classifies(self):
        calls = []

        def classifier(payload):
            calls.append(payload)
            return {"intents": ["lookup_definition"], "confidence": 0.96}

        response = route_strategy_query(
            {"text": "Tell me useful things", "node_ids": ["object"]},
            classifier=classifier,
        )

        self.assert_closed_valid_plan(response)
        self.assertEqual(len(calls), 1)
        self.assertEqual(response["classifier_calls"], 1)
        self.assertEqual(response["route"], "classifier")
        self.assertNotIn("expand_path", operation_names(response))

    def test_classifier_failure_is_explicit_and_never_expands_graph(self):
        def failing_classifier(_payload):
            raise RuntimeError("classifier unavailable")

        response = route_strategy_query(
            {"text": "Tell me useful things", "node_ids": ["object"]},
            classifier=failing_classifier,
        )
        self.assertEqual(response["classifier_calls"], 1)
        self.assertEqual(response["status"], "clarification")
        self.assertIsNone(response["plan"])
        self.assertTrue(
            any(
                issue["rule_id"] == "query.router.classifier.failure"
                and issue["value"] == "RuntimeError"
                for issue in response["validation"]["issues"]
            )
        )

    def test_untrusted_classifier_cannot_inject_operations_or_ids(self):
        response = route_strategy_query(
            {"text": "Tell me useful things", "node_ids": ["object"]},
            classifier=lambda _payload: {
                "intents": ["relationship_path"],
                "confidence": 1.0,
                "operations": [{"op": "expand_path"}],
                "node_ids": ["invented"],
            },
        )

        self.assertEqual(response["classifier_calls"], 1)
        self.assertEqual(response["status"], "abstained")
        self.assertIsNone(response["plan"])
        self.assertTrue(
            any(
                issue["code"] == "CONTRACT_FIELD_UNKNOWN"
                for issue in response["validation"]["issues"]
            )
        )
        boolean_confidence = route_strategy_query(
            {"text": "Tell me useful things", "node_ids": ["object"]},
            classifier=lambda _payload: {
                "intents": ["lookup_definition"],
                "confidence": True,
            },
        )
        self.assertEqual(boolean_confidence["status"], "clarification")
        self.assertIsNone(boolean_confidence["plan"])

    def test_classifier_resolved_path_still_cannot_enable_expansion(self):
        response = route_strategy_query(
            {"text": "Tell me useful things", "node_ids": ["a", "b"]},
            classifier=lambda _payload: {
                "intents": ["relationship_path"],
                "confidence": 0.99,
            },
        )

        self.assertEqual(response["status"], "clarification")
        self.assertIsNone(response["plan"])
        self.assertEqual(response["classifier_calls"], 1)

    def test_unknown_and_unresolved_requests_never_expand_graph(self):
        unknown = route_strategy_query(
            {"text": "strategy thoughts", "node_ids": ["object"]}
        )
        self.assertEqual(unknown["status"], "clarification")
        self.assertEqual(unknown["intents"], ["unknown"])
        self.assertIsNone(unknown["plan"])

        unresolved = route_strategy_query(
            "Compare pricing power versus network effects and quote evidence."
        )
        self.assertEqual(unresolved["status"], "fallback")
        self.assertFalse(unresolved["fallback"]["graph_expansion"])
        self.assertIsNone(unresolved["plan"])

    def test_explicit_unknown_cannot_be_overridden_by_text_or_classifier(self):
        calls = []
        response = route_strategy_query(
            {
                "text": "Trace the path between these nodes.",
                "intent": "unknown",
                "node_ids": ["a", "b"],
            },
            classifier=lambda payload: calls.append(payload) or {
                "intents": ["relationship_path"],
                "confidence": 1.0,
            },
        )
        self.assertEqual(response["status"], "clarification")
        self.assertEqual(response["intents"], ["unknown"])
        self.assertEqual(response["classifier_calls"], 0)
        self.assertEqual(calls, [])
        self.assertIsNone(response["plan"])

    def test_partially_unresolved_subjects_are_reported_not_traversed(self):
        response = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": ["resolved"],
                "subjects": {"free_text": ["unresolved concept"]},
            }
        )
        self.assert_closed_valid_plan(response)
        self.assertEqual(response["unresolved_subjects"], ["unresolved concept"])
        self.assertEqual(
            response["plan"]["seed"]["node_ids"], ["resolved"]
        )
        self.assertTrue(
            any(
                issue["rule_id"] == "query.router.subject.unresolved"
                for issue in response["validation"]["issues"]
            )
        )

    def test_temporal_version_thinker_and_source_filters_compose(self):
        response = route_strategy_query(
            {
                "intent": "temporal_version_evolution",
                "object_ids": ["object_v7"],
                "filters": {
                    "thinker_ids": ["thinker_kunal"],
                    "source_ids": ["source_podcast"],
                    "object_version_policy": "pinned",
                    "version_ids": ["object_v7"],
                    "ontology_release_id": "release_4",
                    "valid_at": "2024-01-01T00:00:00+00:00",
                    "recorded_at_or_before": "2026-01-01T00:00:00+00:00",
                    "claim_types": ["statement", "synthesis"],
                },
            }
        )

        self.assertEqual(response["status"], "fallback")
        self.assertIsNone(response["plan"])
        self.assertFalse(response["fallback"]["graph_expansion"])
        self.assertEqual(
            response["fallback"]["filters"],
            {
                "source_ids": ["source_podcast"],
                "thinker_ids": ["thinker_kunal"],
            },
        )

    def test_supported_thinker_filter_maps_to_position_primitive(self):
        response = route_strategy_query(
            {
                "intent": "source_thinker_position",
                "object_ids": ["object_v7"],
                "filters": {"thinker_ids": ["thinker_kunal"]},
            }
        )
        self.assert_closed_valid_plan(response)
        positions = response["plan"]["operations"][-1]
        self.assertEqual(positions["op"], "get_thinker_positions")
        self.assertEqual(positions["thinker_ids"], ["thinker_kunal"])

    def test_ontology_expansion_then_object_mapping_is_explicit_and_bounded(self):
        response = route_strategy_query(
            {
                "text": "Navigate the hierarchy and map ontology to strategy objects.",
                "ontology_term_ids": ["term"],
                "graph_policy": {
                    "mode": "ontology_expansion",
                    "max_hops": 3,
                    "direction": "both",
                },
            }
        )

        self.assert_closed_valid_plan(response)
        self.assertEqual(
            operation_names(response),
            [
                "lookup_nodes",
                "expand_ontology",
                "get_object_mappings",
                "union_results",
            ],
        )
        expand = response["plan"]["operations"][1]
        self.assertEqual(expand["max_hops"], 3)
        self.assertEqual(
            expand["ontology_relations"], ["broader_than", "narrower_than"]
        )

    def test_direct_source_graph_path_applies_evidence_and_hop_constraints(self):
        response = route_strategy_query(
            {
                "intent": "relationship_path",
                "node_ids": ["a", "b"],
                "evidence_policy": "direct_source_only",
                "graph_policy": {
                    "mode": "bounded_mixed_path",
                    "max_hops": 3,
                },
            }
        )

        self.assert_closed_valid_plan(response)
        constraints = response["plan"]["constraints"]
        self.assertEqual(constraints["claim_types"], ["statement"])
        self.assertTrue(constraints["require_evidence"])
        self.assertEqual(constraints["max_hops"], 3)

    def test_explicit_relationship_path_with_direct_policy_uses_direct_edges(self):
        response = route_strategy_query(
            {
                "intent": "relationship_path",
                "node_ids": ["a", "b"],
                "graph_policy": "direct_edges_only",
            }
        )
        self.assert_closed_valid_plan(response)
        self.assertEqual(
            operation_names(response), ["lookup_nodes", "get_direct_edges"]
        )

    def test_required_evidence_roles_are_all_of_end_to_end(self):
        routed = route_strategy_query(
            {
                "intent": "relationship_path",
                "object_ids": ["obj_a"],
                "constraints": {"relations": ["object.related_to"]},
                "graph_policy": "direct_edges_only",
                "evidence_policy": {
                    "counterevidence_required": True,
                    "qualifications_required": True,
                },
            }
        )
        self.assert_closed_valid_plan(routed)
        self.assertEqual(
            routed["plan"]["constraints"]["required_evidence_roles"],
            ["counterevidence", "qualification"],
        )
        self.assertEqual(
            routed["plan"]["constraints"]["evidence_roles"], []
        )

        missing = evidence_connection(("counterevidence",))
        missing_result = execute_graph_plan(missing, routed["plan"])
        self.assertEqual(missing_result["status"], "abstained", missing_result)
        self.assertEqual(missing_result["final_result"], [])
        missing.close()

        complete = evidence_connection(("counterevidence", "qualification"))
        complete_result = execute_graph_plan(complete, routed["plan"])
        self.assertEqual(complete_result["status"], "ok", complete_result)
        self.assertTrue(
            any(
                item.get("relationship_id") == "rel_ab"
                for item in complete_result["final_result"]
            ),
            complete_result,
        )
        complete.close()

    def test_inverse_policy_uses_executor_inverse_view_primitive(self):
        response = route_strategy_query(
            {
                "intent": "example_anti_example",
                "node_ids": ["framework"],
                "graph_policy": "inverse_symmetric_views",
            }
        )
        self.assert_closed_valid_plan(response)
        self.assertEqual(
            operation_names(response), ["lookup_nodes", "get_inverse_view"]
        )

    def test_canonical_object_id_seed_executes_against_current_version(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        create_schema(connection)
        for object_id, version_id in (("obj_a", "ver_a"), ("obj_b", "ver_b")):
            connection.execute(
                """
                INSERT INTO knowledge_objects(
                    object_id, object_type, canonical_key, current_version_id
                ) VALUES (?, 'framework', ?, ?)
                """,
                (object_id, object_id, version_id),
            )
            connection.execute(
                """
                INSERT INTO object_versions(
                    version_id, object_id, version_number, claim_type, title,
                    principle, confidence, material_sha256, recorded_at
                ) VALUES (?, ?, 1, 'statement', ?, 'Principle', 0.9, ?, ?)
                """,
                (
                    version_id,
                    object_id,
                    object_id,
                    f"material-{object_id}",
                    "2026-01-01T00:00:00Z",
                ),
            )
        connection.execute(
            """
            INSERT INTO object_relationships(
                relationship_id, source_version_id, target_version_id,
                relationship_type, claim_type, summary, confidence, recorded_at
            ) VALUES (
                'rel_ab', 'ver_a', 'ver_b', 'related_to', 'statement',
                'A relates to B.', 0.8, '2026-01-01T00:00:00Z'
            )
            """
        )
        connection.commit()

        routed = route_strategy_query(
            {
                "intent": "lookup_definition",
                "object_ids": ["obj_a"],
                "constraints": {"relations": ["object.related_to"]},
            }
        )
        self.assert_closed_valid_plan(routed)
        executed = execute_graph_plan(connection, routed["plan"])
        self.assertEqual(executed["status"], "ok", executed)
        self.assertTrue(
            any(
                item.get("relationship_id") == "rel_ab"
                for item in executed["final_result"]
            ),
            executed,
        )
        connection.close()

    def test_canonical_ontology_term_seed_resolves_requested_release_version(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        create_schema(connection)
        release_id = seed_ontology(connection)
        broad = add_term(
            connection,
            ontology_release_id=release_id,
            type_key="mechanism",
            canonical_key="broad",
            label="Broad",
            definition="Broad mechanism.",
        )
        narrow = add_term(
            connection,
            ontology_release_id=release_id,
            type_key="mechanism",
            canonical_key="narrow",
            label="Narrow",
            definition="Narrow mechanism.",
        )
        add_relationship(
            connection,
            ontology_release_id=release_id,
            source_term_version_id=broad["term_version_id"],
            target_term_version_id=narrow["term_version_id"],
            relationship_type="broader_than",
            confidence=0.9,
            claim_type="statement",
        )
        connection.commit()

        routed = route_strategy_query(
            {
                "intent": "hierarchy_concept_navigation",
                "ontology_term_ids": [broad["term_id"]],
                "constraints": {"ontology_release_id": release_id},
                "graph_policy": {
                    "mode": "ontology_expansion",
                    "max_hops": 2,
                },
            }
        )
        self.assert_closed_valid_plan(routed)
        executed = execute_graph_plan(connection, routed["plan"])
        self.assertEqual(executed["status"], "ok", executed)
        self.assertTrue(
            any(
                item.get("relation") == "broader_than"
                and item.get("source_id") == broad["term_version_id"]
                for item in executed["final_result"]
            ),
            executed,
        )
        connection.close()

    def test_raw_source_payload_fields_can_never_be_projected(self):
        for forbidden in ("canonical_document", "canonical_text", "stored_path"):
            with self.subTest(forbidden=forbidden):
                response = route_strategy_query(
                    {
                        "intent": "lookup_definition",
                        "object_ids": ["obj_a"],
                        "constraints": {"projection": ["node_id", forbidden]},
                    }
                )
                self.assertEqual(response["status"], "abstained")
                self.assertIsNone(response["plan"])
                self.assertTrue(
                    any(
                        issue["code"] == "CONTRACT_VALUE_INVALID"
                        for issue in response["executor_validation"]["issues"]
                    )
                )

    def test_positive_negative_filters_and_explicit_exclusion_compose(self):
        response = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": ["object"],
                "exclude_node_ids": ["object_v9"],
                "filters": {
                    "relation_denylist": ["object.contradicts"],
                    "claim_types": ["statement"],
                },
            }
        )

        self.assert_closed_valid_plan(response)
        self.assertNotIn(
            "object.contradicts", response["plan"]["constraints"]["relations"]
        )
        self.assertEqual(
            operation_names(response),
            [
                "lookup_nodes",
                "lookup_nodes",
                "exclude_results",
                "get_direct_edges",
            ],
        )

    def test_conflicting_constraints_and_unregistered_relations_abstain(self):
        conflicting = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": ["object"],
                "filters": {
                    "relation_allowlist": ["object.related_to"],
                    "relation_denylist": ["object.related_to"],
                },
            }
        )
        self.assertEqual(conflicting["status"], "abstained")
        self.assertIsNone(conflicting["plan"])

        unknown = route_strategy_query(
            {
                "intent": "relationship_path",
                "node_ids": ["a", "b"],
                "filters": {"relation_allowlist": ["object.imaginary"]},
            }
        )
        self.assertEqual(unknown["status"], "abstained")
        self.assertTrue(
            any(
                issue["code"] == "RELATION_TYPE_UNSUPPORTED"
                for issue in unknown["validation"]["issues"]
            )
        )

        alias_conflict = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": ["object"],
                "filters": {"as_of": "2024-01-01T00:00:00+00:00"},
                "constraints": {"valid_at": "2025-01-01T00:00:00+00:00"},
            }
        )
        self.assertEqual(alias_conflict["status"], "abstained")
        self.assertTrue(
            any(
                issue["rule_id"] == "query.router.constraints.conflict"
                for issue in alias_conflict["validation"]["issues"]
            )
        )

    def test_subject_exclusion_conflict_and_complexity_overflow_abstain(self):
        conflict = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": ["same"],
                "exclude_node_ids": ["same"],
            }
        )
        self.assertEqual(conflict["status"], "abstained")

        overflow = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": [f"node_{index:02d}" for index in range(17)],
            }
        )
        self.assertEqual(overflow["status"], "abstained")
        self.assertIsNone(overflow["plan"])

    def test_no_graph_policy_returns_explicit_non_expanding_fallback(self):
        response = route_strategy_query(
            {
                "intent": "relationship_path",
                "node_ids": ["a", "b"],
                "graph_policy": "no_graph",
            }
        )
        self.assertEqual(response["status"], "fallback")
        self.assertFalse(response["fallback"]["graph_expansion"])
        self.assertIsNone(response["plan"])

    def test_output_is_byte_stable_across_hash_seeds(self):
        request = {
            "text": "Compare these and quote evidence.",
            "node_ids": ["b", "a"],
        }
        first = route_strategy_query(request)
        self.assertEqual(json.loads(canonical_query_route_json(first)), first)
        program = (
            "import json;"
            "from strategy_query_router import route_strategy_query,canonical_query_route_json;"
            f"request=json.loads({json.dumps(json.dumps(request))});"
            "print(canonical_query_route_json(route_strategy_query(request)))"
        )
        outputs = []
        for seed in ("1", "918273"):
            completed = subprocess.run(
                [sys.executable, "-c", program],
                check=False,
                capture_output=True,
                text=True,
                env={
                    **os.environ,
                    "PYTHONHASHSEED": seed,
                    "PYTHONPATH": str(SCRIPTS),
                    "PYTHONPYCACHEPREFIX": "/tmp/strategy-router-pyc",
                },
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            outputs.append(completed.stdout)
        self.assertEqual(outputs[0], outputs[1])

        non_finite = route_strategy_query(
            {
                "intent": "lookup_definition",
                "node_ids": ["object"],
                "constraints": {"min_confidence": float("nan")},
            }
        )
        self.assertEqual(non_finite["status"], "abstained")
        canonical_query_route_json(non_finite)


if __name__ == "__main__":
    unittest.main()
