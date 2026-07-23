from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_STORE = PLUGIN_ROOT / "scripts" / "workspace_store.py"


class WorkspaceStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tempdir.name) / "workspace"
        self.run_cli("init-workspace", "--workspace", str(self.workspace))
        self.run_cli(
            "init-company",
            "--workspace",
            str(self.workspace),
            "--company-name",
            "Example Co",
            "--company-slug",
            "example-co",
            "--at",
            "2026-07-18T00:00:00Z",
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def run_cli(self, *args: str, succeeds: bool = True) -> dict:
        result = subprocess.run(
            [sys.executable, str(WORKSPACE_STORE), *args],
            check=False,
            capture_output=True,
            text=True,
        )
        if succeeds and result.returncode != 0:
            self.fail(f"command failed: {result.stderr}\n{result.stdout}")
        if not succeeds and result.returncode == 0:
            self.fail(f"command unexpectedly succeeded: {result.stdout}")
        return json.loads(result.stdout) if result.stdout else {"error": result.stderr}

    @property
    def db(self) -> Path:
        return self.workspace / "company-workspace.sqlite3"

    def add_baseline(self, *, revision_at: str = "2026-07-18T00:01:00Z") -> tuple[str, str, str]:
        source = self.run_cli(
            "add-source",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--lane",
            "company-founder",
            "--title",
            "Founder interview",
            "--source-type",
            "first-party",
            "--locator",
            "https://example.com/founder",
            "--at",
            "2026-07-18T00:00:30Z",
        )
        revision = self.run_cli(
            "add-source-revision",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--source-id",
            source["source_id"],
            "--accessed-at",
            revision_at,
            "--content-sha256",
            "a" * 64,
            "--at",
            revision_at,
        )
        evidence = self.run_cli(
            "add-evidence",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--revision-id",
            revision["revision_id"],
            "--locator",
            "paragraph 4",
            "--excerpt",
            "Repeat usage is the current priority.",
            "--observation",
            "The founder names repeat usage as a priority.",
            "--at",
            revision_at,
        )
        claim = self.run_cli(
            "add-claim",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--lane",
            "company-founder",
            "--kind",
            "fact",
            "--statement",
            "Repeat usage is a stated company priority.",
            "--confidence",
            "high",
            "--evidence-id",
            evidence["evidence_id"],
            "--at",
            revision_at,
        )
        return source["source_id"], evidence["evidence_id"], claim["claim_id"]

    def make_snapshot(self, at: str) -> dict:
        return self.run_cli(
            "create-company-snapshot",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--at",
            at,
        )

    def make_case(self, case_id: str, role: str, snapshot_id: str) -> None:
        self.run_cli(
            "init-case",
            "--workspace",
            str(self.workspace),
            "--case-id",
            case_id,
            "--company-slug",
            "example-co",
            "--snapshot-id",
            snapshot_id,
            "--target-role",
            role,
            "--format",
            "deck",
            "--at",
            "2026-07-18T00:05:00Z",
        )

    def test_workspace_marker_and_company_directories_are_minimal(self) -> None:
        marker = json.loads((self.workspace / "workspace.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["schema_version"], 3)
        self.assertEqual(marker["database"], "company-workspace.sqlite3")
        company_root = self.workspace / "companies" / "example-co"
        self.assertEqual(
            {path.name for path in company_root.iterdir()},
            {"inputs", "outputs"},
        )

    def test_two_cases_reuse_company_snapshot_and_keep_case_state_isolated(self) -> None:
        _, evidence_id, _ = self.add_baseline()
        snapshot = self.make_snapshot("2026-07-18T00:04:00Z")
        self.make_case("case_founder", "Founder’s Office", snapshot["snapshot_id"])
        self.make_case("case_growth", "Growth Lead", snapshot["snapshot_id"])

        self.run_cli(
            "add-opportunity",
            "--workspace",
            str(self.workspace),
            "--case-id",
            "case_founder",
            "--title",
            "Reinforce the repeat-use loop",
            "--leverage-mechanism",
            "Turn the founder priority into a measured operating cadence.",
            "--evidence-strength",
            "strong",
            "--strongest-evidence-id",
            evidence_id,
            "--biggest-uncertainty",
            "Whether the cadence changes behavior.",
            "--disposition",
            "finalist",
        )

        founder = self.run_cli(
            "status", "--workspace", str(self.workspace), "--case-id", "case_founder"
        )
        growth = self.run_cli(
            "status", "--workspace", str(self.workspace), "--case-id", "case_growth"
        )
        self.assertEqual(founder["case"]["snapshot_id"], growth["case"]["snapshot_id"])
        self.assertEqual(founder["company_intelligence"]["claims"], 1)
        self.assertEqual(growth["company_intelligence"]["claims"], 1)
        self.assertEqual(founder["case_state"]["opportunities"], 1)
        self.assertEqual(growth["case_state"]["opportunities"], 0)

    def test_refresh_creates_new_snapshot_without_mutating_existing_case(self) -> None:
        source_id, _, _ = self.add_baseline()
        first = self.make_snapshot("2026-07-18T00:04:00Z")
        self.make_case("case_old", "Founder’s Office", first["snapshot_id"])

        revision = self.run_cli(
            "add-source-revision",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--source-id",
            source_id,
            "--accessed-at",
            "2026-07-19T00:00:00Z",
            "--content-sha256",
            "b" * 64,
            "--note",
            "Refresh after company announcement.",
        )
        self.run_cli(
            "add-evidence",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--revision-id",
            revision["revision_id"],
            "--locator",
            "paragraph 6",
            "--excerpt",
            "The priority now includes expansion.",
            "--observation",
            "The refreshed source adds an expansion priority.",
        )
        second = self.make_snapshot("2026-07-19T00:05:00Z")
        self.make_case("case_new", "Expansion Lead", second["snapshot_id"])

        self.assertNotEqual(first["snapshot_id"], second["snapshot_id"])
        self.assertNotEqual(first["payload_sha256"], second["payload_sha256"])
        with sqlite3.connect(self.db) as connection:
            old_case_snapshot = connection.execute(
                "SELECT snapshot_id FROM cases WHERE case_id = 'case_old'"
            ).fetchone()[0]
            pinned_links = connection.execute(
                """SELECT claim_id, evidence_id
                   FROM snapshot_claim_evidence
                   WHERE snapshot_id = ?""",
                (first["snapshot_id"],),
            ).fetchall()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE company_snapshots SET label = 'changed' WHERE snapshot_id = ?",
                    (first["snapshot_id"],),
                )
        self.assertEqual(old_case_snapshot, first["snapshot_id"])
        self.assertEqual(len(pinned_links), 1)

    def test_capture_input_preserves_original_and_records_scope(self) -> None:
        source = Path(self.tempdir.name) / "brief.txt"
        source.write_text("Original brief\n", encoding="utf-8")
        captured = self.run_cli(
            "capture-input",
            "--workspace",
            str(self.workspace),
            "--company-slug",
            "example-co",
            "--input",
            str(source),
        )
        self.assertTrue(source.exists())
        stored = Path(captured["stored_path"])
        self.assertEqual(source.read_bytes(), stored.read_bytes())
        with sqlite3.connect(self.db) as connection:
            row = connection.execute(
                "SELECT scope, original_path, stored_path FROM company_inputs WHERE input_id = ?",
                (captured["input_id"],),
            ).fetchone()
        self.assertEqual(row, ("company", str(source.resolve()), str(stored)))

    def test_strategy_query_is_formatted_and_captured_automatically(self) -> None:
        self.add_baseline()
        snapshot = self.make_snapshot("2026-07-18T00:04:00Z")
        self.make_case("case_strategy", "Founder’s Office", snapshot["snapshot_id"])
        result = self.run_cli(
            "make-strategy-query",
            "--workspace",
            str(self.workspace),
            "--case-id",
            "case_strategy",
            "--query",
            "How should the team sequence a repeat-use experiment?",
            "--context",
            "The company has made repeat usage a stated priority.",
            "--desired-lens",
            "sequencing",
            "--object-type",
            "framework",
            "--claim-type",
            "statement",
            "--min-confidence",
            "0.7",
        )
        request = result["request"]
        self.assertEqual(request["contract_version"], "5.0")
        self.assertEqual(
            request["context"]["brief"],
            "The company has made repeat usage a stated priority.",
        )
        self.assertEqual(request["context"]["desired_lenses"], ["sequencing"])
        self.assertEqual(request["filters"]["object_types"], ["framework"])
        self.assertEqual(request["candidate_limit"], 50)
        self.assertEqual(request["trace_mode"], "ephemeral")
        stored = Path(result["capture"]["stored_path"])
        self.assertEqual(stored.parent.name, "inputs")
        self.assertEqual(json.loads(stored.read_text(encoding="utf-8")), request)
        with sqlite3.connect(self.db) as connection:
            row = connection.execute(
                "SELECT scope, case_id FROM company_inputs WHERE input_id = ?",
                (result["capture"]["input_id"],),
            ).fetchone()
        self.assertEqual(row, ("case", "case_strategy"))

    def test_strategy_query_can_include_a_closed_graph_query_file(self) -> None:
        self.add_baseline()
        snapshot = self.make_snapshot("2026-07-18T00:04:00Z")
        self.make_case("case_graph", "Founder’s Office", snapshot["snapshot_id"])
        graph_query = Path(self.tempdir.name) / "graph-query.json"
        graph_query.write_text(
            json.dumps(
                {
                    "intent": "relationship_path",
                    "subjects": {"object_ids": ["obj_a1"]},
                    "constraints": {"max_hops": 2, "require_evidence": True},
                }
            ),
            encoding="utf-8",
        )
        result = self.run_cli(
            "make-strategy-query",
            "--workspace",
            str(self.workspace),
            "--case-id",
            "case_graph",
            "--query",
            "Show the evidence-backed relationship path.",
            "--graph-query",
            str(graph_query),
        )
        self.assertEqual(
            result["request"]["graph_query"]["intent"], "relationship_path"
        )
        self.assertEqual(
            result["request"]["graph_query"]["constraints"]["max_hops"], 2
        )

    def test_strategy_response_is_validated_and_captured(self) -> None:
        self.add_baseline()
        snapshot = self.make_snapshot("2026-07-18T00:04:00Z")
        self.make_case("case_strategy", "Founder’s Office", snapshot["snapshot_id"])
        query_result = self.run_cli(
            "make-strategy-query",
            "--workspace",
            str(self.workspace),
            "--case-id",
            "case_strategy",
            "--query",
            "How should the team sequence a repeat-use experiment?",
        )
        request = query_result["request"]
        response = {
            "contract_version": "5.0",
            "operation": "query",
            "status": "ok",
            "execution_kind": "hybrid_retrieval",
            "hybrid_retrieval_used": True,
            "request_id": request["request_id"],
            "query": request["query"],
            "result_count": 1,
            "results": [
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
                    "contraindications": "",
                    "summary": "",
                    "confidence": 0.9,
                    "recorded_at": "2026-07-18T00:00:00+00:00",
                    "evidence": [
                        {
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
                    ],
                }
            ],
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
                "candidates": [],
                "signals": [],
                "paths": [],
            },
            "query_route": None,
            "graph_result": None,
            "validation": None,
            "abstention": None,
            "limitations": [],
        }
        response_path = Path(self.tempdir.name) / "strategy-response.json"
        response_path.write_text(json.dumps(response), encoding="utf-8")
        captured = self.run_cli(
            "capture-strategy-response",
            "--workspace",
            str(self.workspace),
            "--case-id",
            "case_strategy",
            "--request",
            query_result["capture"]["stored_path"],
            "--input",
            str(response_path),
        )
        self.assertEqual(captured["contract_version"], "5.0")
        self.assertEqual(captured["status"], "ok")
        self.assertEqual(captured["execution_kind"], "hybrid_retrieval")
        self.assertTrue(captured["hybrid_retrieval_used"])
        self.assertIsNone(captured["validation"])
        self.assertIsNone(captured["abstention"])
        self.assertEqual(captured["strategy_version_ids"], ["ver_a1"])
        self.assertEqual(captured["library_snapshot_sha256"], "a" * 64)


if __name__ == "__main__":
    unittest.main()
