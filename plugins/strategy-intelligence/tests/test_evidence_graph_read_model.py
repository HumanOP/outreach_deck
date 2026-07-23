from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from evidence_graph import (  # noqa: E402
    EvidenceGraphError,
    connect_readonly,
    library_overview,
    node_inspector,
    object_focus,
    query_preview,
    retrieval_focus,
    source_coverage,
    thinker_timeline,
)
from strategy_schema import SCHEMA_SQL  # noqa: E402


def build_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    db_path = root / "strategy-library.sqlite3"
    connection = sqlite3.connect(db_path)
    connection.executescript(SCHEMA_SQL)
    connection.executemany(
        "INSERT INTO library_meta(key, value) VALUES (?, ?)",
        (
            ("schema_version", "5"),
            ("contract_version", "5.0"),
            ("library_id", "lib_test"),
            ("created_at", "2026-01-01T00:00:00Z"),
        ),
    )
    connection.executemany(
        "INSERT INTO sources(source_id, current_revision_id) VALUES (?, ?)",
        (
            ("src_mixed", "rev_mixed"),
            ("src_new", "rev_new"),
            ("src_changed", "rev_changed"),
        ),
    )
    revisions = (
        (
            "rev_mixed",
            "src_mixed",
            1,
            "Mixed source",
            "Ada",
            "book",
            "mixed",
            "2024-01-01",
            "A" * 30 + "B" * 20 + "C" * 25 + "D" * 25,
        ),
        (
            "rev_new",
            "src_new",
            1,
            "Unprocessed source",
            "Bea",
            "notes",
            "new",
            None,
            "N" * 30,
        ),
        (
            "rev_changed_old",
            "src_changed",
            1,
            "Changed source",
            "Cy",
            "podcast",
            "changed",
            "2020-01-01",
            "O" * 20,
        ),
        (
            "rev_changed",
            "src_changed",
            2,
            "Changed source",
            "Cy",
            "podcast",
            "changed",
            "2025-01-01",
            "Z" * 40,
        ),
    )
    for (
        revision_id,
        source_id,
        revision_number,
        title,
        creator,
        source_kind,
        locator,
        published_at,
        text,
    ) in revisions:
        sections = (
            (
                '<section id="s1"><h2>Objects</h2><p>'
                + text[:30]
                + "</p></section>"
                '<section id="s2"><h2>No object</h2><p>'
                + text[30:50]
                + "</p></section>"
                '<section id="s3"><h2>Ambiguous</h2><p>'
                + text[50:75]
                + "</p></section>"
                '<section id="s4"><h2>Failed</h2><p>'
                + text[75:100]
                + "</p></section>"
                if revision_id == "rev_mixed"
                else f'<section id="body"><h2>Body</h2><p>{text}</p></section>'
            )
        )
        document = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f"<title>{title}</title></head><body><main id=\"main\">"
            f"<h1>{title}</h1>{sections}"
            '<figure id="figure"><img src="assets/figure.png" alt="Figure"></figure>'
            "</main></body></html>"
        )
        document_hash = hashlib.sha256(document.encode("utf-8")).hexdigest()
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        revision_hash = hashlib.sha256(
            f"{document_hash}:{text_hash}:{revision_number}".encode("utf-8")
        ).hexdigest()
        stored_path = f"sources/{source_id}/{revision_id}.html"
        stored_file = root / stored_path
        stored_file.parent.mkdir(parents=True, exist_ok=True)
        stored_file.write_text(document, encoding="utf-8")
        connection.execute(
            """
            INSERT INTO source_revisions(
                revision_id, source_id, revision_number, title, creator,
                source_kind, locator, published_at, canonical_document,
                canonical_text, canonical_format, document_sha256, text_sha256,
                revision_sha256, stored_path, converter_kind, converter_version,
                serializer_version, parser_version
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'semantic_html',
                ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                revision_id,
                source_id,
                revision_number,
                title,
                creator,
                source_kind,
                locator,
                published_at,
                document,
                text,
                document_hash,
                text_hash,
                revision_hash,
                stored_path,
                "semantic_html",
                "test",
                "test",
                "test",
            ),
        )
    asset = b"\x89PNG\r\n\x1a\nfixture"
    asset_path = root / "sources/src_mixed/assets/figure.png"
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    asset_path.write_bytes(asset)
    connection.execute(
        """
        INSERT INTO source_revision_assets(
            source_revision_id, relative_path, sha256, media_type, byte_size
        ) VALUES ('rev_mixed', 'assets/figure.png', ?, 'image/png', ?)
        """,
        (hashlib.sha256(asset).hexdigest(), len(asset)),
    )
    nodes = (
        ("node_doc", None, "document", "html", "doc", "Mixed source", 0, 100),
        ("node_main", "node_doc", "main", "main", "main", "Main", 0, 100),
        ("node_s1", "node_main", "section", "section", "s1", "Objects", 0, 30),
        ("node_s2", "node_main", "section", "section", "s2", "No object", 30, 50),
        ("node_s3", "node_main", "section", "section", "s3", "Ambiguous", 50, 75),
        ("node_s4", "node_main", "section", "section", "s4", "Failed", 75, 100),
    )
    for ordinal, (
        node_id,
        parent_id,
        kind,
        tag,
        element_id,
        title,
        start,
        end,
    ) in enumerate(nodes):
        connection.execute(
            """
            INSERT INTO structural_nodes(
                node_id, source_revision_id, parent_node_id, node_kind,
                tag_name, element_id, dom_path, title, reading_order,
                start_char, end_char
            ) VALUES (?, 'rev_mixed', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node_id,
                parent_id,
                kind,
                tag,
                element_id,
                f"/html/body/main/{tag}[{ordinal + 1}]",
                title,
                ordinal,
                start,
                end,
            ),
        )
    for ordinal, node_id in enumerate(("node_s1", "node_s2", "node_s3", "node_s4")):
        start = (0, 30, 50, 75)[ordinal]
        end = (30, 50, 75, 100)[ordinal]
        connection.execute(
            """
            INSERT INTO anchors(
                anchor_id, source_revision_id, structural_node_id, anchor_kind,
                exact_text, start_char, end_char, start_element_id,
                end_element_id, start_element_offset, end_element_offset
            ) VALUES (
                ?, 'rev_mixed', ?, 'paragraph', ?, ?, ?, ?, ?, 0, ?
            )
            """,
            (
                f"anc_{ordinal + 1}",
                node_id,
                f"Evidence {ordinal + 1}",
                start,
                end,
                f"s{ordinal + 1}",
                f"s{ordinal + 1}",
                end - start,
            ),
        )
    connection.execute(
        """
        INSERT INTO ingestion_runs(
            run_id, revision_id, pipeline_version, prompt_version,
            configuration_sha256, started_at, completed_at, status
        ) VALUES (
            'run_mixed', 'rev_mixed', 'test', 'fixture-prompt', 'config',
            '2026-01-01T00:00:00Z', NULL, 'partial'
        )
        """
    )
    unit_states = ("completed", "completed", "ambiguous", "failed")
    assessment_states = (
        "objects_found",
        "no_relevant_object",
        "ambiguous",
        "failed",
    )
    for ordinal, (node_id, unit_state, assessment_state) in enumerate(
        zip(("node_s1", "node_s2", "node_s3", "node_s4"), unit_states, assessment_states)
    ):
        connection.execute(
            """
            INSERT INTO processing_units(
                unit_id, run_id, structural_node_id, start_anchor_id,
                end_anchor_id, ordinal, cache_key, state
            ) VALUES (?, 'run_mixed', ?, ?, ?, ?, ?, ?)
            """,
            (
                f"unit_{ordinal}",
                node_id,
                f"anc_{ordinal + 1}",
                f"anc_{ordinal + 1}",
                ordinal,
                f"cache_{ordinal}",
                unit_state,
            ),
        )
        connection.execute(
            """
            INSERT INTO section_assessments(
                assessment_id, run_id, structural_node_id, status,
                proposal_count, assessed_at
            ) VALUES (?, 'run_mixed', ?, ?, ?, '2026-01-01T01:00:00Z')
            """,
            (
                f"assessment_{ordinal}",
                node_id,
                assessment_state,
                1 if ordinal == 0 else 0,
            ),
        )
    connection.execute(
        """
        INSERT INTO ingestion_runs(
            run_id, revision_id, pipeline_version, prompt_version,
            configuration_sha256, started_at, completed_at, status
        ) VALUES (
            'run_old', 'rev_changed_old', 'test', 'fixture-prompt',
            'old-config',
            '2020-01-01T00:00:00Z', '2020-01-01T01:00:00Z', 'completed'
        )
        """
    )
    connection.executemany(
        """
        INSERT INTO knowledge_objects(
            object_id, object_type, canonical_key, current_version_id
        ) VALUES (?, ?, ?, ?)
        """,
        (
            ("obj_focus", "framework", "constraint-first", "ver_focus"),
            ("obj_other", "failure", "proxy-constraint", "ver_other"),
        ),
    )
    connection.executemany(
        """
        INSERT INTO object_versions(
            version_id, object_id, version_number, claim_type, title,
            principle, summary, confidence, material_sha256
        ) VALUES (?, ?, 1, 'statement', ?, ?, ?, ?, ?)
        """,
        (
            (
                "ver_focus",
                "obj_focus",
                "Constraint first",
                "Start with the binding constraint.",
                "A constraint-first framework.",
                0.95,
                "hash-focus",
            ),
            (
                "ver_other",
                "obj_other",
                "Proxy constraint",
                "A proxy can hide the binding constraint.",
                "A failure condition.",
                0.82,
                "hash-other",
            ),
        ),
    )
    connection.executemany(
        """
        INSERT INTO object_evidence(
            evidence_id, version_id, anchor_id, evidence_role,
            exact_excerpt, confidence
        ) VALUES (?, ?, ?, 'support', ?, ?)
        """,
        (
            ("ev_focus_1", "ver_focus", "anc_1", "Evidence 1", 0.95),
            ("ev_focus_2", "ver_focus", "anc_2", "Evidence 2", 0.9),
            ("ev_other", "ver_other", "anc_3", "Evidence 3", 0.8),
        ),
    )
    connection.execute(
        """
        INSERT INTO object_relationships(
            relationship_id, source_version_id, target_version_id,
            relationship_type, claim_type, summary, confidence
        ) VALUES (
            'rel_qualifies', 'ver_focus', 'ver_other', 'qualifies',
            'synthesis', 'Proxy constraints qualify direct application.', 0.84
        )
        """
    )
    connection.execute(
        """
        INSERT INTO relationship_evidence(
            evidence_id, relationship_id, anchor_id, evidence_role,
            exact_excerpt, confidence
        ) VALUES (
            'ev_relation', 'rel_qualifies', 'anc_3', 'qualification',
            'Evidence 3', 0.8
        )
        """
    )
    connection.execute(
        """
        INSERT INTO thinkers(thinker_id, thinker_name, normalized_name)
        VALUES ('thk_ada', 'Ada Thinker', 'ada thinker')
        """
    )
    positions = (
        ("pos_early", "ver_focus", "supports", "Early position", "2015-01-01", "year"),
        ("pos_recent", "ver_focus", "qualifies", "Recent refinement", "2025-01-01", "year"),
        ("pos_unknown", "ver_other", "warns_against", "Undated warning", None, "unknown"),
    )
    for position_id, version_id, stance, summary, observed_at, precision in positions:
        connection.execute(
            """
            INSERT INTO thinker_position_assertions(
                position_assertion_id, thinker_id, object_version_id, stance,
                position_summary, confidence, observed_at,
                observed_at_precision, recorded_at
            ) VALUES (?, 'thk_ada', ?, ?, ?, 0.9, ?, ?, '2026-01-01T00:00:00Z')
            """,
            (position_id, version_id, stance, summary, observed_at, precision),
        )
    connection.execute(
        """
        INSERT INTO thinker_position_evidence(
            evidence_id, position_assertion_id, anchor_id, support_type,
            exact_excerpt, confidence
        ) VALUES ('ev_position', 'pos_early', 'anc_1', 'support', 'Evidence 1', 0.9)
        """
    )
    connection.execute(
        """
        INSERT INTO thinker_position_relations(
            evolution_id, earlier_position_assertion_id,
            later_position_assertion_id, relation_type, summary, confidence
        ) VALUES (
            'evo_refines', 'pos_early', 'pos_recent', 'refines',
            'The later position refines the earlier one.', 0.88
        )
        """
    )
    connection.execute(
        """
        INSERT INTO thinker_position_relation_evidence(
            evidence_id, evolution_id, anchor_id, support_type, exact_excerpt
        ) VALUES ('ev_evolution', 'evo_refines', 'anc_2', 'support', 'Evidence 2')
        """
    )
    connection.execute(
        """
        INSERT INTO retrieval_runs(
            retrieval_run_id, query_text, query_sha256, scoring_config_version,
            library_snapshot_sha256, started_at, completed_at
        ) VALUES (
            'ret_saved', 'find constraints', 'query-hash', 'test-config',
            'snapshot', '2026-01-01T00:00:00Z', '2026-01-01T00:00:01Z'
        )
        """
    )
    connection.executemany(
        """
        INSERT INTO retrieval_candidates(
            retrieval_run_id, object_version_id, final_rank, final_score,
            selected, exclusion_reason
        ) VALUES ('ret_saved', ?, ?, ?, ?, ?)
        """,
        (
            ("ver_focus", 1, 0.91, 1, ""),
            ("ver_other", 2, 0.3, 0, "diversified"),
        ),
    )
    connection.execute(
        """
        INSERT INTO retrieval_signals(
            retrieval_run_id, object_version_id, signal_type, raw_score,
            rank, normalized_contribution
        ) VALUES ('ret_saved', 'ver_focus', 'bm25', 4.2, 1, 0.7)
        """
    )
    connection.execute(
        """
        INSERT INTO retrieval_paths(
            retrieval_run_id, object_version_id, path_json, contribution
        ) VALUES (
            'ret_saved', 'ver_focus',
            '["obj_focus", "obj_other"]', 0.2
        )
        """
    )
    connection.commit()
    connection.close()
    return db_path


class EvidenceGraphReadModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "library"
        self.db_path = build_fixture(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_read_only_connection_and_deterministic_library_snapshot(self) -> None:
        before = self.db_path.read_bytes()
        with connect_readonly(self.root) as connection:
            self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute(
                    "INSERT INTO library_meta(key, value) VALUES ('bad', 'write')"
                )
        first = library_overview(self.root)
        second = library_overview(self.root)
        self.assertEqual(
            first["library_snapshot"]["snapshot_sha256"],
            second["library_snapshot"]["snapshot_sha256"],
        )
        self.assertEqual(
            first["projection"]["layout_key"],
            second["projection"]["layout_key"],
        )
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_library_states_and_weighted_source_coverage(self) -> None:
        overview = library_overview(self.root)
        states = {node["id"]: node["state"] for node in overview["projection"]["nodes"]}
        self.assertEqual(states["src_mixed"], "failed")
        self.assertEqual(states["src_new"], "unprocessed")
        self.assertEqual(states["src_changed"], "changed")

        coverage = source_coverage(self.root, "rev_mixed")
        self.assertEqual(coverage["focus"]["state"], "failed")
        self.assertAlmostEqual(coverage["metrics"]["completion_ratio"], 0.5)
        self.assertEqual(coverage["metrics"]["weighted_text_length"], 100)
        with sqlite3.connect(self.db_path) as connection:
            document_length, text_length = connection.execute(
                """
                SELECT length(canonical_document), length(canonical_text)
                FROM source_revisions WHERE revision_id = 'rev_mixed'
                """
            ).fetchone()
        self.assertGreater(document_length, text_length)
        self.assertEqual(
            coverage["metrics"]["assessment_counts"],
            {
                "ambiguous": 1,
                "failed": 1,
                "no_relevant_object": 1,
                "objects_found": 1,
            },
        )
        sections = {
            node["id"]: node
            for node in coverage["projection"]["nodes"]
            if node["kind"] == "section"
        }
        self.assertEqual(sections["node_s1"]["weight"], 30)
        self.assertEqual(sections["node_s4"]["state"], "failed")

    def test_object_focus_is_one_hop_and_collapses_evidence_by_source(self) -> None:
        projection = object_focus(self.root, "obj_focus")
        ids = {node["id"] for node in projection["projection"]["nodes"]}
        self.assertIn("obj_focus", ids)
        self.assertIn("obj_other", ids)
        stacks = [
            node
            for node in projection["projection"]["nodes"]
            if node["kind"] == "evidence_stack"
        ]
        self.assertEqual(len(stacks), 1)
        self.assertEqual(stacks[0]["weight"], 2)
        relation = next(
            edge
            for edge in projection["projection"]["edges"]
            if edge["id"] == "rel_qualifies"
        )
        self.assertEqual(relation["polarity"], "qualifying")
        self.assertEqual(relation["evidence_count"], 1)

    def test_thinker_timeline_preserves_observation_and_unknown_lanes(self) -> None:
        timeline = thinker_timeline(self.root, "thk_ada")
        by_id = {node["id"]: node for node in timeline["projection"]["nodes"]}
        self.assertEqual(by_id["pos_early"]["time_lane"], "observed")
        self.assertEqual(by_id["pos_recent"]["observed_at"], "2025-01-01")
        self.assertEqual(by_id["pos_unknown"]["time_lane"], "unknown")
        self.assertEqual(timeline["metrics"]["dated_position_count"], 2)
        self.assertEqual(timeline["metrics"]["unknown_date_count"], 1)
        self.assertEqual(timeline["projection"]["edges"][0]["kind"], "refines")
        self.assertEqual(timeline["projection"]["edges"][0]["evidence_count"], 1)

    def test_saved_and_ephemeral_retrieval_traces_are_bounded_and_read_only(self) -> None:
        saved = retrieval_focus(self.root, "ret_saved")
        self.assertEqual(saved["metrics"]["selected_count"], 1)
        self.assertEqual(saved["metrics"]["excluded_count"], 1)
        self.assertEqual(saved["metrics"]["signal_count"], 1)
        self.assertEqual(
            {
                node["id"] for node in saved["projection"]["nodes"]
            },
            {"obj_focus", "obj_other"},
        )

        before_count = sqlite3.connect(self.db_path).execute(
            "SELECT COUNT(*) FROM retrieval_runs"
        ).fetchone()[0]
        run_id, trace, preview = query_preview(
            self.root, {"query": "binding constraint", "limit": 1}
        )
        after_count = sqlite3.connect(self.db_path).execute(
            "SELECT COUNT(*) FROM retrieval_runs"
        ).fetchone()[0]
        self.assertEqual(before_count, after_count)
        self.assertTrue(trace["run"]["ephemeral"])
        self.assertEqual(preview["focus"]["id"], run_id)
        self.assertLessEqual(preview["projection"]["visible_node_count"], 1)

    def test_malformed_stored_graph_values_fail_closed(self) -> None:
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("PRAGMA ignore_check_constraints = ON")
            connection.execute(
                """
                UPDATE retrieval_paths
                SET path_json = '{malformed'
                WHERE retrieval_run_id = 'ret_saved'
                """
            )
            connection.commit()
        with self.assertRaisesRegex(
            EvidenceGraphError, "retrieval_paths.path_json"
        ):
            retrieval_focus(self.root, "ret_saved")

        with sqlite3.connect(self.db_path) as connection:
            connection.execute("PRAGMA ignore_check_constraints = ON")
            connection.execute(
                """
                UPDATE retrieval_paths
                SET path_json = '[]'
                WHERE retrieval_run_id = 'ret_saved'
                """
            )
            connection.execute(
                """
                UPDATE object_evidence
                SET confidence = 'not-a-number'
                WHERE evidence_id = 'ev_focus_1'
                """
            )
            connection.commit()
        with self.assertRaisesRegex(
            EvidenceGraphError, "object_evidence.confidence"
        ):
            node_inspector(self.root, "obj_focus")

    def test_inspectors_expose_bounded_evidence_without_canonical_payloads(self) -> None:
        revision = node_inspector(self.root, "rev_mixed")
        serialized = json.dumps(revision)
        for forbidden in ("canonical_document", "canonical_text", "stored_path"):
            self.assertNotIn(forbidden, serialized)
        obj = node_inspector(self.root, "obj_focus")["node"]
        self.assertEqual(obj["evidence"][0]["exact_excerpt"], "Evidence 1")
        self.assertEqual(
            obj["evidence"][0]["action"]["href"], "/source/rev_mixed/#s1"
        )
        self.assertEqual(
            obj["actions"][0]["kind"], "open_source_evidence"
        )

    def test_graph_query_trace_preserves_explainability_fields(self) -> None:
        trace = {
            "run": {
                "query_text": "show derived constraints",
                "completed_at": "2026-01-01T00:00:00Z",
                "ephemeral": True,
            },
            "candidates": [],
            "signals": [],
            "paths": [],
            "graph_result": {
                "status": "partial",
                "ontology_release_id": "ontology_1",
                "operation_results": [
                    {
                        "operation_id": "expand",
                        "operation": "expand_path",
                        "item_count": 1,
                        "truncated": True,
                        "items": [
                            {
                                "result_kind": "derived",
                                "source_id": "ver_focus",
                                "target_id": "ver_other",
                                "relation": "qualifies",
                                "system_derived": True,
                                "rule_id": "object.qualifies.path",
                                "composition_rule_ids": ["compose.qualifies"],
                                "path_relationship_ids": ["rel_qualifies"],
                                "supporting_relationship_ids": ["rel_qualifies"],
                                "valid_from": "2024-01-01",
                                "valid_to": None,
                                "recorded_at": "2026-01-01T00:00:00Z",
                                "evidence_path": {
                                    "edges": [
                                        {"traversal_direction": "reverse"}
                                    ],
                                    "evidence": [
                                        {
                                            "evidence_id": "ev_relation",
                                            "evidence_role": "qualification",
                                            "exact_excerpt": "Evidence 3",
                                            "anchor_id": "anc_3",
                                            "source_id": "src_mixed",
                                            "source_revision_id": "rev_mixed",
                                            "start_element_id": "s3",
                                            "end_element_id": "s3",
                                            "start_char": 50,
                                            "end_char": 75,
                                            "confidence": 0.8,
                                        }
                                    ],
                                    "derivation_rule_ids": [
                                        "derive.qualifies"
                                    ],
                                    "truncated": True,
                                },
                            }
                        ],
                    }
                ],
                "final_result": [],
                "budgets": {"max_hops": 2},
                "diagnostics": [],
                "abstention": None,
            },
        }
        result = retrieval_focus(
            self.root, "ret_graph", ephemeral_trace=trace
        )
        inspection = result["metrics"]["graph_query"]
        item = inspection["operations"][0]["items"][0]
        self.assertEqual(item["direction"], "reverse")
        self.assertFalse(item["direct"])
        self.assertTrue(item["derived"])
        self.assertTrue(item["system_derived"])
        self.assertIn("derive.qualifies", item["derivation_rule_ids"])
        self.assertEqual(
            item["evidence"][0]["portable_href"], "/source/rev_mixed/#s3"
        )
        self.assertEqual(item["temporal"]["valid_from"], "2024-01-01")
        self.assertTrue(item["truncated"])
        self.assertTrue(inspection["truncated"])

    def test_node_limit_fails_closed(self) -> None:
        with self.assertRaises(EvidenceGraphError):
            object_focus(self.root, "obj_focus", limit=501)

    def test_source_overview_returns_semantic_yield_and_clusters(self) -> None:
        from evidence_graph import source_overview

        payload = source_overview(self.root, "rev_mixed")
        self.assertEqual(payload["focus"]["kind"], "source")
        self.assertEqual(payload["focus"]["view"], "overview")
        metrics = payload["metrics"]
        # Fixture has 2 objects with evidence from rev_mixed
        self.assertEqual(metrics["concept_count"], 2)
        self.assertIsInstance(metrics["completion_ratio"], float)
        self.assertGreater(metrics["completion_ratio"], 0.0)
        self.assertIn(metrics["cross_source_state"], (
            "unavailable_one_source", "available", "no_evidence_backed_overlap"
        ))
        # Multi-source fixture: 3 distinct source_ids but no shared evidence
        self.assertEqual(metrics["cross_source_state"], "no_evidence_backed_overlap")
        # Clusters are present and bounded
        clusters = metrics["clusters"]
        self.assertIsInstance(clusters, list)
        self.assertLessEqual(len(clusters), 8)
        if clusters:
            self.assertIn("label", clusters[0])
            self.assertIn("object_count", clusters[0])

    def test_source_overview_unprocessed_source_has_zero_yield(self) -> None:
        from evidence_graph import source_overview

        payload = source_overview(self.root, "rev_new")
        metrics = payload["metrics"]
        self.assertEqual(metrics["concept_count"], 0)
        self.assertEqual(metrics["claim_count"], 0)
        self.assertEqual(metrics["clusters"], [])
        self.assertEqual(metrics["completion_ratio"], 0.0)


if __name__ == "__main__":
    unittest.main()
