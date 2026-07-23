from __future__ import annotations

import hashlib
import sqlite3
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from strategy_graph_query import (  # noqa: E402
    GRAPH_OPERATION_NAMES,
    GRAPH_OPERATION_SCHEMAS,
    canonical_graph_query_json,
    execute_graph_plan,
    validate_graph_plan,
)
from strategy_ontology import add_relationship, add_term, map_object, seed_ontology  # noqa: E402
from strategy_schema import create_schema  # noqa: E402


class StrategyGraphQueryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)
        self._seed_source()
        self._seed_objects()
        self.release_id = seed_ontology(self.connection)
        self._seed_ontology()
        self._seed_temporal()

    def tearDown(self) -> None:
        self.connection.close()

    def _seed_source(self) -> None:
        digest = hashlib.sha256(b"fixture").hexdigest()
        self.connection.execute("INSERT INTO sources(source_id) VALUES ('src_graph')")
        self.connection.execute(
            """
            INSERT INTO source_revisions(
                revision_id, source_id, revision_number, title, source_kind,
                canonical_document, canonical_text, canonical_format,
                document_sha256, text_sha256, revision_sha256, stored_path,
                converter_kind, converter_version, serializer_version,
                parser_version
            ) VALUES (
                'rev_graph', 'src_graph', 1, 'Graph source', 'notes',
                '<!doctype html><html><body><article id="doc"><p id="proof">Canonical evidence.</p></article></body></html>',
                'Canonical evidence.', 'semantic_html', ?, ?, ?,
                'sources/graph.html', 'test', '5.0', 'semantic_html',
                'semantic_html'
            )
            """,
            (digest, digest, digest),
        )
        self.connection.execute(
            """
            INSERT INTO structural_nodes(
                node_id, source_revision_id, node_kind, tag_name, element_id,
                dom_path, title, reading_order, start_char, end_char
            ) VALUES (
                'node_graph', 'rev_graph', 'document', 'article', 'doc',
                '/html[1]/body[1]/article[1]', 'Graph source', 0, 0, 19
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
                'anc_graph', 'rev_graph', 'node_graph', 'paragraph',
                'Canonical evidence.', 0, 19, 'proof', 'proof', 0, 19
            )
            """
        )

    def _seed_objects(self) -> None:
        for suffix in ("a", "b", "c"):
            self.connection.execute(
                """
                INSERT INTO knowledge_objects(
                    object_id, object_type, canonical_key, current_version_id
                ) VALUES (?, 'framework', ?, ?)
                """,
                (f"obj_{suffix}", f"object-{suffix}", f"ver_{suffix}"),
            )
            self.connection.execute(
                """
                INSERT INTO object_versions(
                    version_id, object_id, version_number, claim_type, title,
                    principle, confidence, material_sha256, recorded_at
                ) VALUES (?, ?, 1, 'statement', ?, ?, 0.9, ?, ?)
                """,
                (
                    f"ver_{suffix}",
                    f"obj_{suffix}",
                    f"Object {suffix.upper()}",
                    f"Principle {suffix}.",
                    f"material-{suffix}",
                    f"2024-0{1 + ord(suffix) - ord('a')}-01T00:00:00Z",
                ),
            )
        for relationship_id, source, target, confidence in (
            ("rel_ab", "ver_a", "ver_b", 0.9),
            ("rel_bc", "ver_b", "ver_c", 0.7),
        ):
            self.connection.execute(
                """
                INSERT INTO object_relationships(
                    relationship_id, source_version_id, target_version_id,
                    relationship_type, claim_type, summary, confidence,
                    recorded_at
                ) VALUES (?, ?, ?, 'supersedes', 'statement', ?, ?, ?)
                """,
                (
                    relationship_id,
                    source,
                    target,
                    f"{source} precedes {target}",
                    confidence,
                    "2024-03-01T00:00:00Z",
                ),
            )
            self.connection.execute(
                """
                INSERT INTO relationship_evidence(
                    evidence_id, relationship_id, anchor_id, evidence_role,
                    exact_excerpt, confidence
                ) VALUES (?, ?, 'anc_graph', 'support',
                          'Canonical evidence.', 1.0)
                """,
                (f"evi_{relationship_id}", relationship_id),
            )
        self.connection.execute(
            """
            INSERT INTO object_evidence(
                evidence_id, version_id, anchor_id, evidence_role,
                exact_excerpt, confidence
            ) VALUES (
                'evi_object_a', 'ver_a', 'anc_graph', 'support',
                'Canonical evidence.', 1.0
            )
            """
        )

    def _seed_ontology(self) -> None:
        self.terms = {}
        for key in ("broad", "middle", "narrow"):
            self.terms[key] = add_term(
                self.connection,
                ontology_release_id=self.release_id,
                type_key="mechanism",
                canonical_key=key,
                label=key.title(),
                definition=f"Definition for {key}.",
            )
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=self.terms["broad"]["term_version_id"],
            target_term_version_id=self.terms["middle"]["term_version_id"],
            relationship_type="broader_than",
            confidence=0.8,
            claim_type="statement",
        )
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=self.terms["middle"]["term_version_id"],
            target_term_version_id=self.terms["narrow"]["term_version_id"],
            relationship_type="broader_than",
            confidence=0.6,
            claim_type="statement",
        )
        map_object(
            self.connection,
            object_version_id="ver_a",
            term_version_id=self.terms["broad"]["term_version_id"],
            mapping_type="uses_mechanism",
            confidence=0.85,
            claim_type="inference",
            evidence_anchor_id="anc_graph",
        )

    def _seed_temporal(self) -> None:
        self.connection.execute(
            """
            INSERT INTO thinkers(
                thinker_id, thinker_name, normalized_name
            ) VALUES ('thinker_graph', 'Graph Thinker', 'graph-thinker')
            """
        )
        self.connection.execute(
            """
            INSERT INTO thinker_position_assertions(
                position_assertion_id, thinker_id, object_version_id, stance,
                position_summary, confidence, valid_from, valid_to,
                valid_time_precision, recorded_at
            ) VALUES (
                'position_graph', 'thinker_graph', 'ver_a', 'supports',
                'Supports object A.', 0.8, '2023-01-01T00:00:00Z',
                '2026-01-01T00:00:00Z', 'exact',
                '2024-01-01T00:00:00Z'
            )
            """
        )
        self.connection.execute(
            """
            INSERT INTO thinker_position_evidence(
                evidence_id, position_assertion_id, anchor_id, support_type,
                exact_excerpt, confidence
            ) VALUES (
                'evi_position', 'position_graph', 'anc_graph', 'support',
                'Canonical evidence.', 1.0
            )
            """
        )
        self.connection.execute(
            """
            INSERT INTO assertions(
                assertion_id, subject_version_id, predicate, object_ref_kind,
                object_ref_id, confidence, valid_from, valid_to,
                valid_time_precision, recorded_at
            ) VALUES (
                'assertion_graph', 'ver_a', 'works_with',
                'object_version', 'ver_b', 0.75,
                '2023-01-01T00:00:00Z', '2026-01-01T00:00:00Z',
                'exact', '2024-01-02T00:00:00Z'
            )
            """
        )
        self.connection.execute(
            """
            INSERT INTO assertion_evidence(
                evidence_id, assertion_id, anchor_id, support_type,
                exact_excerpt
            ) VALUES (
                'evi_assertion', 'assertion_graph', 'anc_graph', 'support',
                'Canonical evidence.'
            )
            """
        )

    def constraints(self, **overrides):
        value = {
            "node_families": [
                "object_version",
                "ontology_term_version",
                "thinker",
            ],
            "relation_families": [
                "object",
                "ontology",
                "object_ontology_mapping",
            ],
            "direction": "forward",
            "ontology_release_id": self.release_id,
            "object_version_policy": "current",
            "min_confidence": 0.0,
            "require_direct_seed": True,
            "max_hops": 4,
            "max_nodes": 100,
            "max_edges_per_node": 20,
            "max_paths": 100,
            "cycle_policy": "skip",
            "duplicate_path_policy": "deduplicate",
            "require_evidence": False,
        }
        value.update(overrides)
        return value

    def plan(self, operations, *, seed=None, constraints=None):
        return {
            "plan_version": "5.0",
            "seed": {
                "node_ids": seed or ["ver_a"],
                "origin": "direct_lookup",
            },
            "constraints": constraints or self.constraints(),
            "operations": operations,
        }

    def test_closed_operation_contract_and_preflight_abstention(self) -> None:
        self.assertEqual(len(GRAPH_OPERATION_NAMES), 14)
        self.assertEqual(set(GRAPH_OPERATION_NAMES), set(GRAPH_OPERATION_SCHEMAS))
        unsafe = self.plan(
            [
                {
                    "id": "nodes",
                    "op": "lookup_nodes",
                    "node_ids": ["invented_node"],
                    "unsafe_sql": "DROP TABLE sources",
                },
                {
                    "id": "edges",
                    "op": "get_direct_edges",
                    "input": "nodes",
                    "relations": ["object.invented_relation"],
                },
            ],
            seed=["invented_node"],
        )
        report = validate_graph_plan(unsafe, self.connection)
        self.assertFalse(report.valid)
        self.assertEqual(
            {
                "CONTRACT_FIELD_UNKNOWN",
                "CONTRACT_VALUE_INVALID",
                "RELATION_ENDPOINT_DOMAIN_INVALID",
            },
            {issue.code for issue in report.issues},
        )
        before = self.connection.total_changes
        result = execute_graph_plan(self.connection, unsafe)
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["operation_results"], [])
        self.assertEqual(self.connection.total_changes, before)

    def test_malformed_json_values_accumulate_without_validator_exception(self) -> None:
        malformed = {
            "plan_version": "3.0",
            "seed": {"node_ids": "ver_a", "origin": ["unsafe"]},
            "constraints": {
                "node_families": "object_version",
                "relation_families": ["invented"],
                "direction": ["forward"],
                "object_version_policy": {"mode": "current"},
                "min_confidence": {"value": 1},
                "max_hops": "many",
                "cycle_policy": [],
                "duplicate_path_policy": {},
            },
            "operations": [
                {
                    "id": [],
                    "op": [],
                    "input": {},
                }
            ],
        }
        report = validate_graph_plan(malformed, self.connection)
        self.assertFalse(report.valid)
        self.assertGreaterEqual(len(report.issues), 8)
        result = execute_graph_plan(self.connection, malformed)
        self.assertEqual(result["status"], "abstained")

    def test_all_fourteen_operations_execute_deterministically(self) -> None:
        seed = [
            "ver_a",
            "ver_b",
            self.terms["broad"]["term_version_id"],
            "thinker_graph",
        ]
        operations = [
            {"id": "nodes", "op": "lookup_nodes"},
            {"id": "direct", "op": "get_direct_edges", "input": "nodes"},
            {"id": "inverse", "op": "get_inverse_view", "input": "nodes"},
            {"id": "paths", "op": "expand_path", "input": "nodes", "max_hops": 2},
            {"id": "ontology", "op": "expand_ontology", "input": "nodes", "max_hops": 3},
            {"id": "mappings", "op": "get_object_mappings", "input": "nodes"},
            {"id": "positions", "op": "get_thinker_positions", "input": "nodes"},
            {"id": "assertions", "op": "get_temporal_assertions", "input": "nodes"},
            {"id": "evidence", "op": "get_evidence", "input": "direct"},
            {"id": "compare", "op": "compare_subgraphs", "left": "direct", "right": "paths"},
            {"id": "intersection", "op": "intersect_results", "inputs": ["direct", "paths"]},
            {"id": "union", "op": "union_results", "inputs": ["direct", "inverse"]},
            {"id": "exclude", "op": "exclude_results", "left": "paths", "right": "direct"},
            {"id": "ranked", "op": "rank_and_limit", "input": "union", "limit": 3},
        ]
        plan = self.plan(operations, seed=seed)
        before = self.connection.total_changes
        first = execute_graph_plan(self.connection, plan)
        second = execute_graph_plan(self.connection, plan)
        self.assertEqual(
            [item["operation"] for item in first["operation_results"]],
            [item["op"] for item in operations],
        )
        counts = {
            item["operation"]: item["item_count"]
            for item in first["operation_results"]
        }
        for operation in GRAPH_OPERATION_NAMES:
            self.assertGreaterEqual(counts[operation], 0)
        self.assertGreater(counts["get_direct_edges"], 0)
        self.assertGreater(counts["expand_ontology"], 0)
        self.assertGreater(counts["get_thinker_positions"], 0)
        self.assertGreater(counts["get_temporal_assertions"], 0)
        self.assertGreater(counts["get_evidence"], 0)
        self.assertEqual(
            canonical_graph_query_json(first),
            canonical_graph_query_json(second),
        )
        self.assertEqual(self.connection.total_changes, before)

    def test_paths_are_canonical_attributable_and_evidence_resolved(self) -> None:
        plan = self.plan(
            [
                {"id": "nodes", "op": "lookup_nodes"},
                {
                    "id": "paths",
                    "op": "expand_path",
                    "input": "nodes",
                    "relations": ["object.supersedes"],
                    "max_hops": 2,
                },
            ]
        )
        before_count = self.connection.execute(
            "SELECT COUNT(*) FROM object_relationships"
        ).fetchone()[0]
        result = execute_graph_plan(self.connection, plan)
        path = next(
            item
            for item in result["final_result"]
            if item["target_id"] == "ver_c" and item["path_length"] == 2
        )
        self.assertTrue(path["system_derived"])
        self.assertEqual(path["path_relationship_ids"], ["rel_ab", "rel_bc"])
        self.assertEqual(path["confidence"], 0.7)
        evidence = path["evidence_path"]["evidence"][0]
        self.assertEqual(evidence["anchor_id"], "anc_graph")
        self.assertEqual(evidence["exact_excerpt"], "Canonical evidence.")
        self.assertEqual(evidence["start_element_id"], "proof")
        self.assertEqual(
            evidence["portable_href"], "sources/graph.html#proof"
        )
        after_count = self.connection.execute(
            "SELECT COUNT(*) FROM object_relationships"
        ).fetchone()[0]
        self.assertEqual(after_count, before_count)

    def test_reverse_direct_edges_remain_canonical_and_inverse_is_attributed(self) -> None:
        plan = self.plan(
            [
                {
                    "id": "nodes",
                    "op": "lookup_nodes",
                    "node_ids": ["ver_b"],
                },
                {
                    "id": "direct",
                    "op": "get_direct_edges",
                    "input": "nodes",
                    "relations": ["object.supersedes"],
                    "direction": "reverse",
                },
                {
                    "id": "inverse",
                    "op": "get_inverse_view",
                    "input": "nodes",
                    "relations": ["object.supersedes"],
                },
            ],
            seed=["ver_b"],
        )
        result = execute_graph_plan(self.connection, plan)
        direct = result["operation_results"][1]["items"][0]
        inverse = result["operation_results"][2]["items"][0]
        self.assertEqual(
            (direct["source_id"], direct["target_id"], direct["relation"]),
            ("ver_a", "ver_b", "supersedes"),
        )
        self.assertEqual(
            (inverse["source_id"], inverse["target_id"], inverse["relation"]),
            ("ver_b", "ver_a", "superseded_by"),
        )
        self.assertEqual(inverse["rule_id"], "object.supersedes.inverse")

    def test_release_version_temporal_evidence_and_projection_constraints(self) -> None:
        constraints = self.constraints(
            valid_at="2024-06-01T00:00:00Z",
            recorded_at_or_before="2024-12-31T00:00:00Z",
            claim_types=["statement"],
            evidence_roles=["support"],
            require_evidence=True,
            projection=["position_assertion_id", "confidence", "evidence_path"],
        )
        result = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "positions",
                        "op": "get_thinker_positions",
                        "input": "nodes",
                    },
                ],
                constraints=constraints,
            ),
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            set(result["final_result"][0]),
            {"position_assertion_id", "confidence", "evidence_path"},
        )

        invalid = self.plan(
            [{"id": "nodes", "op": "lookup_nodes"}],
            constraints=self.constraints(
                ontology_release_id="release_invented",
                object_version_policy="pinned",
                version_ids=["ver_invented"],
            ),
        )
        invalid_result = execute_graph_plan(self.connection, invalid)
        self.assertEqual(invalid_result["status"], "abstained")
        self.assertEqual(
            {"RELATION_ENDPOINT_DOMAIN_INVALID", "RELATION_RELEASE_INVALID"},
            {
                issue["code"]
                for issue in invalid_result["validation"]["issues"]
            },
        )

        pinned = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "ontology",
                        "op": "expand_ontology",
                        "input": "nodes",
                        "max_hops": 3,
                    },
                ],
                constraints=self.constraints(
                    object_version_policy="pinned",
                    version_ids=["ver_a"],
                ),
            ),
        )
        self.assertTrue(
            any(
                item["relation_family"] == "object_ontology_mapping"
                for item in pinned["final_result"]
            )
        )

    def test_evidence_and_edge_budgets_abstain_or_mark_partial(self) -> None:
        no_permitted_evidence = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                    },
                ],
                constraints=self.constraints(
                    evidence_roles=["counterevidence"],
                    require_evidence=True,
                ),
            ),
        )
        self.assertEqual(no_permitted_evidence["status"], "abstained")
        self.assertEqual(
            no_permitted_evidence["abstention"]["code"],
            "no_permitted_graph_result",
        )

        bounded = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "direction": "both",
                    },
                ],
                constraints=self.constraints(max_edges_per_node=1),
            ),
        )
        self.assertEqual(bounded["status"], "partial")
        self.assertTrue(bounded["budgets"]["result_truncated"])

    def test_object_seed_resolution_retirement_and_global_path_budget(self) -> None:
        object_seed = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ],
                seed=["obj_a"],
                constraints=self.constraints(
                    node_families=["object", "object_version"]
                ),
            ),
        )
        self.assertEqual(
            object_seed["operation_results"][0]["items"][0]["node_id"],
            "ver_a",
        )
        self.assertEqual(
            object_seed["final_result"][0]["source_id"], "ver_a"
        )

        globally_bounded = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                        "direction": "reverse",
                    },
                    {
                        "id": "inverse",
                        "op": "get_inverse_view",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ],
                seed=["ver_b"],
                constraints=self.constraints(max_paths=1),
            ),
        )
        returned_paths = sum(
            1
            for operation in globally_bounded["operation_results"]
            for item in operation["items"]
            if "path_relationship_ids" in item
        )
        self.assertLessEqual(returned_paths, 1)
        self.assertEqual(globally_bounded["status"], "abstained")
        self.assertEqual(
            globally_bounded["abstention"]["code"], "budget_exhausted"
        )

        self.connection.execute(
            """
            UPDATE object_versions SET retired_at = '2025-01-01T00:00:00Z'
            WHERE version_id = 'ver_b'
            """
        )
        retired_edge = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ]
            ),
        )
        self.assertEqual(retired_edge["status"], "abstained")
        retired_object = execute_graph_plan(
            self.connection,
            self.plan(
                [{"id": "nodes", "op": "lookup_nodes"}],
                seed=["obj_b"],
                constraints=self.constraints(
                    node_families=["object", "object_version"],
                    object_version_policy="all_active",
                ),
            ),
        )
        self.assertEqual(retired_object["status"], "abstained")
        self.assertIn(
            "RELATION_RETIRED_ENDPOINT",
            {
                issue["code"]
                for issue in retired_object["validation"]["issues"]
            },
        )

    def test_canonical_ontology_term_seed_resolves_selected_release_version(
        self,
    ) -> None:
        term_id = self.terms["broad"]["term_id"]
        term_version_id = self.terms["broad"]["term_version_id"]
        result = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "path",
                        "op": "expand_path",
                        "input": "nodes",
                        "relations": ["ontology.broader_than"],
                        "max_hops": 2,
                    },
                ],
                seed=[term_id],
                constraints=self.constraints(
                    node_families=[
                        "ontology_term",
                        "ontology_term_version",
                    ]
                ),
            ),
        )
        self.assertEqual(
            result["operation_results"][0]["items"][0]["node_id"],
            term_version_id,
        )
        self.assertEqual(result["status"], "ok")
        self.assertTrue(
            any(
                item["source_id"] == term_version_id
                and item["target_id"]
                == self.terms["narrow"]["term_version_id"]
                for item in result["final_result"]
            )
        )

    def test_offset_timestamps_are_normalized_to_utc_instants(self) -> None:
        direct = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ],
                constraints=self.constraints(
                    recorded_at_or_before="2024-02-29T19:00:00-05:00"
                ),
            ),
        )
        self.assertGreater(len(direct["final_result"]), 0)
        position = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "position",
                        "op": "get_thinker_positions",
                        "input": "nodes",
                    },
                ],
                constraints=self.constraints(
                    valid_at="2023-12-31T19:00:00-05:00"
                ),
            ),
        )
        self.assertEqual(
            position["final_result"][0]["position_assertion_id"],
            "position_graph",
        )

    def test_every_operation_output_is_sanitized_and_unsafe_href_fails_closed(
        self,
    ) -> None:
        source = execute_graph_plan(
            self.connection,
            self.plan(
                [{"id": "nodes", "op": "lookup_nodes"}],
                seed=["rev_graph"],
                constraints=self.constraints(node_families=["source_revision"]),
            ),
        )
        forbidden = {"canonical_document", "canonical_text", "stored_path"}
        self.assertFalse(
            forbidden & set(source["operation_results"][0]["items"][0])
        )
        invalid_projection = self.plan(
            [{"id": "nodes", "op": "lookup_nodes"}],
            constraints=self.constraints(projection=["canonical_document"]),
        )
        self.assertFalse(
            validate_graph_plan(invalid_projection, self.connection).valid
        )

        self.connection.execute(
            """
            UPDATE source_revisions SET stored_path = '/tmp/secret.html'
            WHERE revision_id = 'rev_graph'
            """
        )
        relation = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ]
            ),
        )
        evidence = relation["final_result"][0]["evidence_path"]["evidence"][0]
        self.assertIsNone(evidence["portable_href"])
        self.assertTrue(evidence["portable_href_unavailable_reason"])

    def test_distinct_evidence_records_can_share_one_anchor(self) -> None:
        self.connection.execute(
            """
            INSERT INTO relationship_evidence(
                evidence_id, relationship_id, anchor_id, evidence_role,
                exact_excerpt, confidence
            ) VALUES (
                'evi_rel_ab_counter', 'rel_ab', 'anc_graph',
                'counterevidence', 'Counter reading.', 0.8
            )
            """
        )
        result = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ]
            ),
        )
        evidence = result["final_result"][0]["evidence_path"]["evidence"]
        self.assertEqual(
            {item["evidence_id"] for item in evidence},
            {"evi_rel_ab", "evi_rel_ab_counter"},
        )
        self.assertEqual(
            {item["anchor_id"] for item in evidence}, {"anc_graph"}
        )
        self.assertEqual(
            {
                (item["evidence_role"], item["exact_excerpt"])
                for item in evidence
            },
            {
                ("support", "Canonical evidence."),
                ("counterevidence", "Counter reading."),
            },
        )

    def test_required_evidence_roles_are_all_of_per_supporting_edge(
        self,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO relationship_evidence(
                evidence_id, relationship_id, anchor_id, evidence_role,
                exact_excerpt, confidence
            ) VALUES (
                'evi_rel_ab_counter', 'rel_ab', 'anc_graph',
                'counterevidence', 'Counter reading.', 0.8
            )
            """
        )
        constraints = self.constraints(
            evidence_roles=["support", "counterevidence"],
            required_evidence_roles=["support", "counterevidence"],
        )
        single_edge = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                    },
                ],
                constraints=constraints,
            ),
        )
        self.assertEqual(single_edge["status"], "ok")
        self.assertEqual(
            single_edge["final_result"][0]["path_relationship_ids"],
            ["rel_ab"],
        )

        multi_edge = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "paths",
                        "op": "expand_path",
                        "input": "nodes",
                        "relations": ["object.supersedes"],
                        "max_hops": 2,
                    },
                ],
                constraints=constraints,
            ),
        )
        self.assertFalse(
            any(
                item["path_relationship_ids"] == ["rel_ab", "rel_bc"]
                for item in multi_edge["final_result"]
            )
        )

        missing_qualification = execute_graph_plan(
            self.connection,
            self.plan(
                [
                    {"id": "nodes", "op": "lookup_nodes"},
                    {
                        "id": "direct",
                        "op": "get_direct_edges",
                        "input": "nodes",
                    },
                ],
                constraints=self.constraints(
                    required_evidence_roles=[
                        "counterevidence",
                        "qualification",
                    ]
                ),
            ),
        )
        self.assertEqual(missing_qualification["status"], "abstained")

        invalid_allowlist = self.plan(
            [{"id": "nodes", "op": "lookup_nodes"}],
            constraints=self.constraints(
                evidence_roles=["support"],
                required_evidence_roles=["counterevidence"],
            ),
        )
        self.assertFalse(
            validate_graph_plan(invalid_allowlist, self.connection).valid
        )

    def test_mixed_result_shapes_fail_before_execution(self) -> None:
        mixed = self.plan(
            [
                {"id": "nodes", "op": "lookup_nodes"},
                {"id": "evidence", "op": "get_evidence", "input": "nodes"},
                {
                    "id": "mixed",
                    "op": "union_results",
                    "inputs": ["nodes", "evidence"],
                },
            ]
        )
        report = validate_graph_plan(mixed, self.connection)
        self.assertFalse(report.valid)
        self.assertIn(
            "CONTRACT_VALUE_INVALID",
            {issue.code for issue in report.issues},
        )
        result = execute_graph_plan(self.connection, mixed)
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["operation_results"], [])


if __name__ == "__main__":
    unittest.main()
