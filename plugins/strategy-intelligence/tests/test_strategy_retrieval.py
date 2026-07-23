from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from strategy_ontology import add_term, map_object, seed_ontology  # noqa: E402
from strategy_retrieval import (  # noqa: E402
    GRAPH_RELATION_WEIGHTS,
    RetrievalError,
    bounded_graph_rerank,
    calibrated_fusion,
    exact_alias_candidates,
    lexical_candidates,
    mmr_select,
    pack_context,
    persist_retrieval_trace,
    prune_retrieval_traces,
    reciprocal_rank_fusion,
    rebuild_search_index,
    retrieve,
)
from strategy_relation_semantics import RELATION_REGISTRY  # noqa: E402
from strategy_schema import create_schema  # noqa: E402


FIXTURE = json.loads(
    (PLUGIN_ROOT / "tests" / "fixtures" / "retrieval_golden.json").read_text(
        encoding="utf-8"
    )
)


def seed_retrieval_fixture(connection: sqlite3.Connection) -> str:
    digest = "0" * 64
    connection.execute("INSERT INTO sources(source_id) VALUES ('src_golden')")
    connection.execute(
        """
        INSERT INTO source_revisions(
            revision_id, source_id, revision_number, title, source_kind,
            canonical_document, canonical_text, canonical_format,
            document_sha256, text_sha256, revision_sha256, stored_path,
            converter_kind, converter_version, serializer_version,
            parser_version
        ) VALUES (
            'rev_golden', 'src_golden', 1, 'Golden source', 'notes',
            '<!doctype html><html><body><article id="doc"><p id="proof">Golden evidence.</p></article></body></html>',
            'Golden evidence.', 'semantic_html', ?, ?, ?,
            'sources/golden.html', 'test', '5.0', 'semantic_html',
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
            'node_golden', 'rev_golden', 'document', 'article', 'doc',
            '/html[1]/body[1]/article[1]', 'Golden source', 0, 0, 16
        )
        """
    )
    connection.execute(
        """
        INSERT INTO anchors(
            anchor_id, source_revision_id, structural_node_id, anchor_kind,
            exact_text, start_char, end_char, start_element_id,
            end_element_id, start_element_offset, end_element_offset
        ) VALUES (
            'anc_golden', 'rev_golden', 'node_golden', 'paragraph',
            'Golden evidence.', 0, 16, 'proof', 'proof', 0, 16
        )
        """
    )
    for object_row in FIXTURE["objects"]:
        connection.execute(
            """
            INSERT INTO knowledge_objects(object_id, object_type, canonical_key)
            VALUES (?, ?, ?)
            """,
            (
                object_row["object_id"],
                object_row["object_type"],
                object_row["canonical_key"],
            ),
        )
        connection.execute(
            """
            INSERT INTO object_versions(
                version_id, object_id, version_number, claim_type, title,
                principle, mechanism, applicability, contraindications, summary,
                confidence, material_sha256
            ) VALUES (?, ?, 1, 'statement', ?, ?, ?, ?, ?, '', 0.9, ?)
            """,
            (
                object_row["version_id"],
                object_row["object_id"],
                object_row["title"],
                object_row["principle"],
                object_row["mechanism"],
                object_row["applicability"],
                object_row["contraindications"],
                f"material-{object_row['version_id']}",
            ),
        )
        connection.execute(
            """
            UPDATE knowledge_objects
            SET current_version_id = ?
            WHERE object_id = ?
            """,
            (object_row["version_id"], object_row["object_id"]),
        )
        for alias in object_row["aliases"]:
            connection.execute(
                """
                INSERT INTO object_aliases(object_type, alias_key, object_id)
                VALUES (?, ?, ?)
                """,
                (object_row["object_type"], alias, object_row["object_id"]),
            )
        connection.execute(
            """
            INSERT INTO object_evidence(
                evidence_id, version_id, anchor_id, evidence_role,
                exact_excerpt, confidence
            ) VALUES (?, ?, 'anc_golden', 'support', ?, 0.9)
            """,
            (
                f"evi_{object_row['version_id']}",
                object_row["version_id"],
                object_row["evidence"],
            ),
        )
    for relationship in FIXTURE["relationships"]:
        connection.execute(
            """
            INSERT INTO object_relationships(
                relationship_id, source_version_id, target_version_id,
                relationship_type, claim_type, summary, confidence
            ) VALUES (?, ?, ?, ?, 'synthesis', 'Golden relationship', ?)
            """,
            (
                relationship["relationship_id"],
                relationship["source_version_id"],
                relationship["target_version_id"],
                relationship["relationship_type"],
                relationship["confidence"],
            ),
        )
    release_id = seed_ontology(connection)
    term = add_term(
        connection,
        ontology_release_id=release_id,
        type_key="mechanism",
        canonical_key="constraint-relief",
        label="Constraint relief",
        definition="Relieve the bottleneck that limits throughput.",
        aliases=["bottleneck", "throughput constraint"],
    )
    map_object(
        connection,
        object_version_id="ver_constraint",
        term_version_id=term["term_version_id"],
        mapping_type="uses_mechanism",
        confidence=0.95,
        claim_type="statement",
        evidence_anchor_id="anc_golden",
    )
    rebuild_search_index(connection)
    return release_id


class StrategyRetrievalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)
        self.release_id = seed_retrieval_fixture(self.connection)

    def tearDown(self) -> None:
        self.connection.close()

    def test_fts5_bm25_and_exact_alias_candidates(self) -> None:
        lexical = lexical_candidates(self.connection, FIXTURE["query"])
        self.assertEqual(lexical[0]["version_id"], FIXTURE["expected_first"])
        exact = exact_alias_candidates(self.connection, "theory of constraints")
        self.assertEqual(exact[0]["version_id"], "ver_constraint")

    def test_rrf_uses_reciprocal_rank_not_average_rank(self) -> None:
        result = reciprocal_rank_fusion(
            {
                "a": ["ver_one", "ver_two"],
                "b": ["ver_two", "ver_three"],
            },
            k=10,
        )
        scores = {item["version_id"]: item["score"] for item in result}
        self.assertAlmostEqual(scores["ver_two"], 1 / 12 + 1 / 11)
        self.assertGreater(scores["ver_two"], scores["ver_one"])

    def test_calibrated_fusion_caps_graph_influence(self) -> None:
        result = calibrated_fusion(
            {
                "lexical": {"ver_a": 0.7, "ver_b": 0.6},
                "graph": {"ver_a": 1.0, "ver_b": 0.0},
            },
            graph_weight_cap=0.1,
        )
        by_id = {item["version_id"]: item for item in result}
        self.assertAlmostEqual(by_id["ver_a"]["score"], 0.8)
        self.assertAlmostEqual(by_id["ver_a"]["graph_boost"], 0.1)

    def test_graph_only_reranks_direct_candidates_and_penalizes_hubs(self) -> None:
        self.assertLessEqual(set(GRAPH_RELATION_WEIGHTS), set(RELATION_REGISTRY))
        reranked, paths = bounded_graph_rerank(
            self.connection,
            {"ver_constraint": 0.8, "ver_activity": 0.7},
            seed_ids=["ver_constraint"],
            max_hops=2,
        )
        self.assertEqual(set(reranked), {"ver_constraint", "ver_activity"})
        self.assertNotIn("ver_growth", reranked)
        self.assertTrue(any(path["object_version_id"] == "ver_activity" for path in paths))

    def test_evidence_cards_include_exact_range_and_portable_href(self) -> None:
        card = pack_context(self.connection, ["ver_constraint"])["cards"][0]
        evidence = card["evidence"][0]
        self.assertEqual(evidence["evidence_id"], "evi_ver_constraint")
        self.assertEqual(evidence["source_revision_id"], "rev_golden")
        self.assertEqual(
            evidence["element_locator"],
            {
                "start_element_id": "proof",
                "start_element_offset": 0,
                "end_element_id": "proof",
                "end_element_offset": 16,
            },
        )
        self.assertEqual(
            evidence["portable_href"], "sources/golden.html#proof"
        )
        self.assertIsNone(evidence["portable_href_unavailable_reason"])

    def test_explicit_graph_plan_delegates_without_hybrid_fallback(self) -> None:
        constraints = {
            "node_families": ["object_version"],
            "relation_families": ["object"],
            "relations": ["object.related_to"],
            "direction": "forward",
            "ontology_release_id": self.release_id,
            "object_version_policy": "current",
            "claim_types": [],
            "evidence_roles": [],
            "required_evidence_roles": [],
            "min_confidence": 0.0,
            "require_direct_seed": True,
            "max_hops": 1,
            "max_nodes": 20,
            "max_edges_per_node": 10,
            "max_paths": 10,
            "cycle_policy": "skip",
            "duplicate_path_policy": "deduplicate",
            "require_evidence": False,
        }
        graph_plan = {
            "plan_version": "5.0",
            "seed": {
                "node_ids": ["ver_constraint"],
                "origin": "direct_lookup",
            },
            "constraints": constraints,
            "operations": [
                {"id": "nodes", "op": "lookup_nodes"},
                {
                    "id": "path",
                    "op": "get_direct_edges",
                    "input": "nodes",
                    "relations": ["object.related_to"],
                },
            ],
        }
        result = retrieve(
            self.connection,
            "path from constraint",
            graph_plan=graph_plan,
        )
        self.assertEqual(result["execution_kind"], "graph_plan")
        self.assertFalse(result["hybrid_retrieval_used"])
        self.assertEqual(result["results"], [])
        self.assertEqual(
            result["graph_result"]["final_result"][0][
                "path_relationship_ids"
            ],
            ["rel_constraint_related_growth"],
        )

        graph_plan["operations"][1]["relations"] = ["object.invented"]
        rejected = retrieve(
            self.connection,
            "invalid path",
            graph_plan=graph_plan,
        )
        self.assertEqual(rejected["status"], "abstained")
        self.assertFalse(rejected["hybrid_retrieval_used"])
        self.assertEqual(rejected["results"], [])

    def test_mmr_deduplicates_without_introducing_candidates(self) -> None:
        result = mmr_select(
            {"a": 1.0, "b": 0.95, "c": 0.8},
            similarity={("a", "b"): 1.0, ("a", "c"): 0.0},
            limit=2,
            lambda_relevance=0.6,
        )
        self.assertEqual([item["version_id"] for item in result], ["a", "c"])

    def test_traces_are_ephemeral_by_default_and_bounded_when_persisted(self) -> None:
        trace = {
            "query_text": "constraint",
            "library_snapshot_sha256": "snapshot",
            "started_at": "2026-01-01T00:00:00Z",
            "candidates": [],
            "signals": [],
            "paths": [],
        }
        ephemeral = persist_retrieval_trace(self.connection, trace)
        self.assertFalse(ephemeral["persisted"])
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM retrieval_runs").fetchone()[0],
            0,
        )
        for index in range(3):
            persist_retrieval_trace(
                self.connection,
                {
                    **trace,
                    "started_at": f"2026-01-0{index + 1}T00:00:00Z",
                    "retrieval_run_id": f"ret_{index}",
                },
                persist=True,
                max_persisted_runs=2,
            )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM retrieval_runs").fetchone()[0],
            2,
        )

    def test_trace_pruning_rejects_malformed_context_without_deleting_rows(
        self,
    ) -> None:
        trace = {
            "query_text": "constraint",
            "library_snapshot_sha256": "snapshot",
            "started_at": "2026-01-01T00:00:00Z",
            "candidates": [],
            "signals": [],
            "paths": [],
        }
        for index in range(2):
            persist_retrieval_trace(
                self.connection,
                {
                    **trace,
                    "retrieval_run_id": f"ret_corrupt_{index}",
                },
                persist=True,
                max_persisted_runs=10,
            )
        self.connection.execute(
            """
            UPDATE retrieval_runs
            SET context_json = '{malformed'
            WHERE retrieval_run_id = 'ret_corrupt_0'
            """
        )
        before = self.connection.execute(
            "SELECT COUNT(*) FROM retrieval_runs"
        ).fetchone()[0]
        with self.assertRaisesRegex(
            RetrievalError, "malformed retrieval context"
        ):
            prune_retrieval_traces(self.connection, max_runs=1)
        after = self.connection.execute(
            "SELECT COUNT(*) FROM retrieval_runs"
        ).fetchone()[0]
        self.assertEqual(after, before)

    def test_golden_retrieval_is_deterministic_and_explained(self) -> None:
        first = retrieve(
            self.connection,
            FIXTURE["query"],
            ontology_release_id=self.release_id,
            persist_trace=False,
        )
        second = retrieve(
            self.connection,
            FIXTURE["query"],
            ontology_release_id=self.release_id,
            persist_trace=False,
        )
        self.assertEqual(first["results"][0]["version_id"], FIXTURE["expected_first"])
        self.assertEqual(first["ranking"], second["ranking"])
        self.assertTrue(first["trace"]["signals"])
        self.assertFalse(first["trace"]["persisted"])


if __name__ == "__main__":
    unittest.main()
