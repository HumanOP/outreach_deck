"""Regression tests for the Contract and Provenance Hardening workstreams B-F.

Covers:
  1. Atomic lane batch ingestion (Workstream B)
  2. Opportunity and operator-plan persistence (Workstream C)
  3. Immutable gate events and readiness evaluation (Workstream D)
  4. Strategy application records (Workstream E)
  5. Artifact integrity hardening (Workstream E)
  6. Enhanced case status and inspection (Workstream F)

All tests are deterministic, local, fixture-based, zero LLM, zero network.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_STORE = PLUGIN_ROOT / "scripts" / "workspace_store.py"


def _lane_batch_fixture(company_id: str, lane: str = "company-founder") -> dict:
    """Minimal valid lane batch for testing."""
    return {
        "schema_version": "lane-batch",
        "company_id": company_id,
        "lane": lane,
        "lane_status": "complete",
        "summary": "Test lane summary.",
        "sources": [
            {
                "source_id": "src_batch_01",
                "title": "Batch source",
                "source_type": "first-party",
                "locator": "https://example.com/batch",
            }
        ],
        "revisions": [
            {
                "revision_id": "rev_batch_01",
                "source_id": "src_batch_01",
                "accessed_at": "2026-07-18T01:00:00Z",
                "content_sha256": "c" * 64,
            }
        ],
        "evidence": [
            {
                "evidence_id": "evi_batch_01",
                "revision_id": "rev_batch_01",
                "locator": "paragraph 1",
                "excerpt": "Key evidence excerpt.",
                "observation": "Key observation.",
                "observed_at": "2026-07-18T01:00:00Z",
            }
        ],
        "claims": [
            {
                "claim_id": "clm_batch_01",
                "kind": "fact",
                "statement": "A factual claim from batch.",
                "confidence": "high",
            }
        ],
        "claim_evidence_links": [
            {"claim_id": "clm_batch_01", "evidence_id": "evi_batch_01"}
        ],
    }


def _opportunity_fixture(case_id: str, evidence_id: str, opp_id: str = "opp_01") -> dict:
    """Minimal valid opportunity record."""
    return {
        "schema_version": "opportunity",
        "opportunity_id": opp_id,
        "case_id": case_id,
        "title": "Test opportunity",
        "category": "growth",
        "tension": "Growth vs retention tension.",
        "leverage_mechanism": "Leverage the founder priority.",
        "why_now": "Timing is right due to market shift.",
        "expected_impact": "High impact on retention.",
        "difficulty": "medium",
        "founder_alignment": "Aligned with stated priorities.",
        "novelty": "Novel approach in this space.",
        "demonstrability": "Can be demonstrated with existing data.",
        "trade_off": "Trades short-term speed for long-term value.",
        "evidence_strength": "strong",
        "biggest_uncertainty": "Whether the team can execute.",
        "specificity_reasoning": "Specific to this company's context.",
        "nearest_alternative": "Generic growth playbook.",
        "kill_test_result": "Passes kill test.",
        "kill_test_rationale": "Evidence supports viability.",
        "disposition": "candidate",
        "evidence_ids": [evidence_id],
        "strongest_evidence_id": evidence_id,
    }


def _operator_plan_fixture(case_id: str, opp_id: str, snapshot_id: str, plan_id: str = "plan_01") -> dict:
    """Minimal valid operator-plan record."""
    return {
        "schema_version": "operator-plan",
        "plan_id": plan_id,
        "case_id": case_id,
        "opportunity_id": opp_id,
        "snapshot_id": snapshot_id,
        "intended_outcome": "Increase repeat usage by 20%.",
        "leading_indicators": ["Weekly active usage rate"],
        "lagging_indicators": ["Monthly retention rate"],
        "decisions": [
            {"decision_id": "dec_01", "description": "Focus on repeat-use loop."}
        ],
        "phases": [
            {"phase_id": "ph_01", "name": "Discovery", "objectives": ["Map current usage"]}
        ],
        "experiments": [
            {
                "experiment_id": "exp_01",
                "hypothesis": "Reminders increase repeat usage.",
                "method": "A/B test with email reminders.",
                "success_metric": "10% lift in repeat usage.",
            }
        ],
        "success_criteria": ["20% increase in repeat usage"],
        "stop_conditions": ["No lift after 4 weeks"],
        "risks": [
            {"risk_id": "risk_01", "description": "User fatigue.", "mitigation": "Limit frequency."}
        ],
        "status": "active",
    }


def _strategy_application_fixture(case_id: str, app_id: str = "sapp_01") -> dict:
    """Minimal valid strategy-application record."""
    return {
        "schema_version": "strategy-application",
        "application_id": app_id,
        "case_id": case_id,
        "request_id": "req_01",
        "object_id": "obj_a1",
        "version_id": "ver_a1",
        "rank": 1,
        "confidence": 0.85,
        "disposition": "used",
        "rationale": "Directly applicable to the repeat-use challenge.",
        "statement_classification": "supported_synthesis",
    }


class HardeningTestBase(unittest.TestCase):
    """Base class with workspace setup and CLI helpers."""

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tempdir.name) / "workspace"
        self.run_cli("init-workspace", "--workspace", str(self.workspace))
        init_result = self.run_cli(
            "init-company",
            "--workspace", str(self.workspace),
            "--company-name", "Test Corp",
            "--company-slug", "test-corp",
            "--at", "2026-07-18T00:00:00Z",
        )
        self.company_id = init_result["company_id"]

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def run_cli(self, *args: str, succeeds: bool = True) -> dict:
        result = subprocess.run(
            [sys.executable, str(WORKSPACE_STORE), *args],
            check=False, capture_output=True, text=True,
        )
        if succeeds and result.returncode != 0:
            self.fail(f"command failed: {result.stderr}\n{result.stdout}")
        if not succeeds and result.returncode == 0:
            self.fail(f"command unexpectedly succeeded: {result.stdout}")
        return json.loads(result.stdout) if result.stdout else {"error": result.stderr}

    @property
    def db(self) -> Path:
        return self.workspace / "company-workspace.sqlite3"

    def add_baseline(self) -> tuple[str, str, str]:
        """Add source → revision → evidence → claim and return IDs."""
        source = self.run_cli(
            "add-source", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--lane", "company-founder",
            "--title", "Founder interview", "--source-type", "first-party",
            "--locator", "https://example.com/founder",
            "--at", "2026-07-18T00:00:30Z",
        )
        revision = self.run_cli(
            "add-source-revision", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--source-id", source["source_id"],
            "--accessed-at", "2026-07-18T00:01:00Z",
            "--content-sha256", "a" * 64,
            "--at", "2026-07-18T00:01:00Z",
        )
        evidence = self.run_cli(
            "add-evidence", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--revision-id", revision["revision_id"],
            "--locator", "paragraph 4",
            "--excerpt", "Repeat usage is the current priority.",
            "--observation", "The founder names repeat usage as a priority.",
            "--at", "2026-07-18T00:01:00Z",
        )
        claim = self.run_cli(
            "add-claim", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--lane", "company-founder",
            "--kind", "fact", "--statement", "Repeat usage is a stated priority.",
            "--confidence", "high", "--evidence-id", evidence["evidence_id"],
            "--at", "2026-07-18T00:01:00Z",
        )
        return source["source_id"], evidence["evidence_id"], claim["claim_id"]

    def make_snapshot(self) -> dict:
        return self.run_cli(
            "create-company-snapshot", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--at", "2026-07-18T00:04:00Z",
        )

    def make_case(self, case_id: str = "case_01", snapshot_id: str | None = None) -> str:
        if snapshot_id is None:
            snapshot_id = self.make_snapshot()["snapshot_id"]
        self.run_cli(
            "init-case", "--workspace", str(self.workspace),
            "--case-id", case_id, "--company-slug", "test-corp",
            "--snapshot-id", snapshot_id, "--target-role", "Founder's Office",
            "--format", "deck", "--at", "2026-07-18T00:05:00Z",
        )
        return snapshot_id

    def write_json(self, data: dict, name: str = "input.json") -> str:
        path = Path(self.tempdir.name) / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)


# ===========================================================================
# Workstream B: Atomic lane batch ingestion
# ===========================================================================


class TestAtomicLaneBatch(HardeningTestBase):
    """Tests for submit-lane-batch: atomicity, validation, idempotent replay."""

    def test_valid_lane_batch_commits_all_records(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        path = self.write_json(batch)
        result = self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            "--at", "2026-07-18T02:00:00Z",
        )
        self.assertEqual(result["lane"], "company-founder")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["sources"], 1)
        self.assertEqual(result["revisions"], 1)
        self.assertEqual(result["evidence"], 1)
        self.assertEqual(result["claims"], 1)
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM evidence_items").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM claim_evidence").fetchone()[0], 1)
            lane = conn.execute(
                "SELECT status FROM company_intelligence_lanes WHERE lane = 'company-founder'"
            ).fetchone()
            self.assertEqual(lane["status"], "complete")

    def test_idempotent_replay_does_not_duplicate(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
        )
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
        )
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 1)

    def test_dangling_revision_reference_rejected(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["revisions"][0]["source_id"] = "src_nonexistent"
        path = self.write_json(batch)
        result = self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )
        self.assertIn("error", result)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 0)

    def test_dangling_evidence_reference_rejected(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["evidence"][0]["revision_id"] = "rev_nonexistent"
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 0)

    def test_fact_claim_without_evidence_rejected(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["claim_evidence_links"] = []
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )

    def test_duplicate_source_ids_rejected(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["sources"].append(dict(batch["sources"][0]))
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )

    def test_wrong_company_id_rejected(self) -> None:
        batch = _lane_batch_fixture("wrong_company_id")
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )

    def test_blocked_lane_requires_reason(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["lane_status"] = "blocked"
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )
        batch["blocked_reason"] = "Source unavailable."
        path = self.write_json(batch, "blocked.json")
        result = self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
        )
        self.assertEqual(result["status"], "blocked")

    def test_assumption_claim_requires_validation_plan(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["claims"] = [{
            "claim_id": "clm_asm_01",
            "kind": "assumption",
            "statement": "Assumption without plan.",
            "confidence": "medium",
        }]
        batch["claim_evidence_links"] = []
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )


# ===========================================================================
# Workstream C: Opportunity and operator-plan persistence
# ===========================================================================


class TestOpportunityAndPlan(HardeningTestBase):
    """Tests for add-opportunity, add-operator-plan, get/supersede plan."""

    def _setup_case_with_evidence(self) -> tuple[str, str, str]:
        _, evidence_id, _ = self.add_baseline()
        snapshot_id = self.make_case("case_opp")
        return evidence_id, snapshot_id, "case_opp"

    def test_full_opportunity_round_trip(self) -> None:
        evidence_id, snapshot_id, case_id = self._setup_case_with_evidence()
        opp = _opportunity_fixture(case_id, evidence_id)
        path = self.write_json(opp)
        result = self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", path,
        )
        self.assertEqual(result["opportunity_id"], "opp_01")
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM opportunities WHERE opportunity_id = 'opp_01'").fetchone()
            self.assertEqual(row["category"], "growth")
            self.assertEqual(row["tension"], "Growth vs retention tension.")
            self.assertEqual(row["version"], 1)
            evi_link = conn.execute(
                "SELECT * FROM opportunity_evidence WHERE opportunity_id = 'opp_01'"
            ).fetchone()
            self.assertEqual(evi_link["evidence_id"], evidence_id)
            self.assertEqual(evi_link["is_strongest"], 1)

    def test_opportunity_evidence_must_be_in_snapshot(self) -> None:
        _, snapshot_id, case_id = self._setup_case_with_evidence()
        opp = _opportunity_fixture(case_id, "evi_not_in_snapshot")
        path = self.write_json(opp)
        self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", path,
            succeeds=False,
        )

    def test_operator_plan_requires_selected_opportunity(self) -> None:
        evidence_id, snapshot_id, case_id = self._setup_case_with_evidence()
        opp = _opportunity_fixture(case_id, evidence_id)
        self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", self.write_json(opp),
        )
        plan = _operator_plan_fixture(case_id, "opp_01", snapshot_id)
        path = self.write_json(plan, "plan.json")
        self.run_cli(
            "add-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", path,
            succeeds=False,
        )

    def test_operator_plan_full_round_trip(self) -> None:
        evidence_id, snapshot_id, case_id = self._setup_case_with_evidence()
        opp = _opportunity_fixture(case_id, evidence_id)
        self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", self.write_json(opp),
        )
        # Select the opportunity via legacy gate flow
        self._approve_opportunity_gate(case_id, "opp_01")
        self.run_cli(
            "choose-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--opportunity-id", "opp_01",
        )
        plan = _operator_plan_fixture(case_id, "opp_01", snapshot_id)
        path = self.write_json(plan, "plan.json")
        result = self.run_cli(
            "add-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", path,
        )
        self.assertEqual(result["plan_id"], "plan_01")
        self.assertEqual(result["status"], "active")
        # Get plan back
        fetched = self.run_cli(
            "get-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--plan-id", "plan_01",
        )
        self.assertEqual(fetched["intended_outcome"], "Increase repeat usage by 20%.")
        self.assertEqual(fetched["leading_indicators"], ["Weekly active usage rate"])
        self.assertEqual(fetched["decisions"][0]["decision_id"], "dec_01")

    def test_supersede_operator_plan(self) -> None:
        evidence_id, snapshot_id, case_id = self._setup_case_with_evidence()
        opp = _opportunity_fixture(case_id, evidence_id)
        self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", self.write_json(opp),
        )
        self._approve_opportunity_gate(case_id, "opp_01")
        self.run_cli(
            "choose-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--opportunity-id", "opp_01",
        )
        plan = _operator_plan_fixture(case_id, "opp_01", snapshot_id)
        self.run_cli(
            "add-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", self.write_json(plan, "plan.json"),
        )
        result = self.run_cli(
            "supersede-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--plan-id", "plan_01", "--new-plan-id", "plan_02",
        )
        self.assertEqual(result["status"], "superseded")
        # Cannot supersede again
        self.run_cli(
            "supersede-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--plan-id", "plan_01", "--new-plan-id", "plan_03",
            succeeds=False,
        )

    def test_plan_snapshot_mismatch_rejected(self) -> None:
        evidence_id, snapshot_id, case_id = self._setup_case_with_evidence()
        opp = _opportunity_fixture(case_id, evidence_id)
        self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", self.write_json(opp),
        )
        self._approve_opportunity_gate(case_id, "opp_01")
        self.run_cli(
            "choose-opportunity", "--workspace", str(self.workspace),
            "--case-id", case_id, "--opportunity-id", "opp_01",
        )
        plan = _operator_plan_fixture(case_id, "opp_01", "wrong_snapshot_id")
        path = self.write_json(plan, "plan_bad.json")
        self.run_cli(
            "add-operator-plan", "--workspace", str(self.workspace),
            "--case-id", case_id, "--input", path,
            succeeds=False,
        )

    def _approve_opportunity_gate(self, case_id: str, opp_id: str) -> None:
        """Helper: present and approve opportunity_cards gate via legacy record-gate."""
        gate_payload = {
            "gate_type": "opportunity_cards",
            "case_id": case_id,
            "cards": [
                {"opportunity_id": opp_id, "title": "Test", "leverage_mechanism": "Mech",
                 "evidence_strength": "strong", "strongest_evidence": "Key evidence",
                 "biggest_uncertainty": "Execution risk"},
                {"opportunity_id": "opp_dummy_2", "title": "Dummy 2", "leverage_mechanism": "Mech2",
                 "evidence_strength": "mixed", "strongest_evidence": "Some evidence",
                 "biggest_uncertainty": "Market risk"},
                {"opportunity_id": "opp_dummy_3", "title": "Dummy 3", "leverage_mechanism": "Mech3",
                 "evidence_strength": "thin", "strongest_evidence": "Thin evidence",
                 "biggest_uncertainty": "Timing risk"},
            ],
            "recommended_opportunity_id": opp_id,
        }
        # Need all 3 opportunities in DB for the gate check
        with sqlite3.connect(self.db) as conn:
            for oid in ("opp_dummy_2", "opp_dummy_3"):
                conn.execute(
                    """INSERT OR IGNORE INTO opportunities(
                        opportunity_id, case_id, title, leverage_mechanism,
                        evidence_strength, strongest_evidence_id, biggest_uncertainty,
                        disposition, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (oid, case_id, f"Dummy {oid}", "Mech", "mixed", "evi_x", "Unc", "candidate", "2026-01-01T00:00:00Z"),
                )
        gate_path = self.write_json(gate_payload, f"gate_{case_id}.json")
        self.run_cli(
            "record-gate", "--workspace", str(self.workspace),
            "--case-id", case_id, "--payload", gate_path, "--status", "approved",
        )


# ===========================================================================
# Workstream D: Immutable gate events and readiness
# ===========================================================================


class TestImmutableGateEvents(HardeningTestBase):
    """Tests for present-gate-event, decide-gate-event, evaluate-readiness."""

    def _setup_case(self) -> tuple[str, str]:
        _, evidence_id, _ = self.add_baseline()
        snapshot_id = self.make_case("case_gate")
        return evidence_id, snapshot_id

    def _present_opportunity_gate(self, case_id: str, opp_id: str) -> str:
        gate_payload = {
            "gate_type": "opportunity_cards",
            "case_id": case_id,
            "cards": [
                {"opportunity_id": opp_id, "title": "Test", "leverage_mechanism": "Mech",
                 "evidence_strength": "strong", "strongest_evidence": "Key evidence",
                 "biggest_uncertainty": "Execution risk"},
                {"opportunity_id": "opp_d2", "title": "D2", "leverage_mechanism": "Mech2",
                 "evidence_strength": "mixed", "strongest_evidence": "Some evidence",
                 "biggest_uncertainty": "Market risk"},
                {"opportunity_id": "opp_d3", "title": "D3", "leverage_mechanism": "Mech3",
                 "evidence_strength": "thin", "strongest_evidence": "Thin evidence",
                 "biggest_uncertainty": "Timing risk"},
            ],
            "recommended_opportunity_id": opp_id,
        }
        path = self.write_json(gate_payload, "gate_present.json")
        result = self.run_cli(
            "present-gate-event", "--workspace", str(self.workspace),
            "--case-id", case_id, "--payload", path,
            "--at", "2026-07-18T03:00:00Z",
        )
        return result["event_id"]

    def test_present_then_decide_creates_immutable_events(self) -> None:
        evidence_id, snapshot_id = self._setup_case()
        event_id = self._present_opportunity_gate("case_gate", "opp_01")
        self.assertTrue(event_id.startswith("ge_"))
        result = self.run_cli(
            "decide-gate-event", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--presentation-event-id", event_id,
            "--decision", "approved", "--at", "2026-07-18T03:01:00Z",
        )
        self.assertEqual(result["decision"], "approved")
        self.assertEqual(result["gate_type"], "opportunity_cards")
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            events = conn.execute(
                "SELECT * FROM gate_events WHERE case_id = 'case_gate' ORDER BY timestamp"
            ).fetchall()
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0]["event_type"], "presentation")
            self.assertEqual(events[1]["event_type"], "decision")
            self.assertIsNotNone(events[0]["payload_sha256"])

    def test_cannot_decide_without_presentation(self) -> None:
        self._setup_case()
        self.run_cli(
            "decide-gate-event", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--presentation-event-id", "ge_nonexistent",
            "--decision", "approved",
            succeeds=False,
        )

    def test_cannot_decide_twice(self) -> None:
        self._setup_case()
        event_id = self._present_opportunity_gate("case_gate", "opp_01")
        self.run_cli(
            "decide-gate-event", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--presentation-event-id", event_id,
            "--decision", "approved",
        )
        self.run_cli(
            "decide-gate-event", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--presentation-event-id", event_id,
            "--decision", "rejected",
            succeeds=False,
        )

    def test_story_spine_requires_opportunity_approval(self) -> None:
        self._setup_case()
        gate_payload = {
            "gate_type": "story_spine",
            "case_id": "case_gate",
            "format": "deck",
            "titles": ["Opening", "Tension", "Resolution"],
            "evidence_gaps": [],
        }
        path = self.write_json(gate_payload, "spine.json")
        self.run_cli(
            "present-gate-event", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--payload", path,
            succeeds=False,
        )

    def test_gate_history_command(self) -> None:
        self._setup_case()
        event_id = self._present_opportunity_gate("case_gate", "opp_01")
        self.run_cli(
            "decide-gate-event", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--presentation-event-id", event_id,
            "--decision", "approved",
        )
        history = self.run_cli(
            "get-gate-history", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--gate-type", "opportunity_cards",
        )
        self.assertEqual(len(history["events"]), 2)

    def test_evaluate_readiness_shows_blockers(self) -> None:
        self._setup_case()
        result = self.run_cli(
            "evaluate-readiness", "--workspace", str(self.workspace),
            "--case-id", "case_gate",
        )
        self.assertEqual(result["case_id"], "case_gate")
        self.assertFalse(result["lanes_complete"])
        self.assertIn("research lanes incomplete", result["blockers"])

    def test_advance_stage(self) -> None:
        self._setup_case()
        result = self.run_cli(
            "advance-stage", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--stage", "synthesis",
        )
        self.assertEqual(result["case_stage"], "synthesis")
        # Invalid stage rejected
        self.run_cli(
            "advance-stage", "--workspace", str(self.workspace),
            "--case-id", "case_gate", "--stage", "invalid_stage",
            succeeds=False,
        )


# ===========================================================================
# Workstream E: Strategy applications + artifact integrity
# ===========================================================================


class TestStrategyApplication(HardeningTestBase):
    """Tests for record-strategy-application."""

    def test_record_strategy_application_round_trip(self) -> None:
        self.add_baseline()
        self.make_case("case_strat")
        app = _strategy_application_fixture("case_strat")
        path = self.write_json(app)
        result = self.run_cli(
            "record-strategy-application", "--workspace", str(self.workspace),
            "--case-id", "case_strat", "--input", path,
        )
        self.assertEqual(result["application_id"], "sapp_01")
        self.assertEqual(result["disposition"], "used")
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM strategy_applications WHERE application_id = 'sapp_01'"
            ).fetchone()
            self.assertEqual(row["object_id"], "obj_a1")
            self.assertEqual(row["confidence"], 0.85)
            self.assertEqual(row["statement_classification"], "supported_synthesis")

    def test_strategy_application_case_mismatch_rejected(self) -> None:
        self.add_baseline()
        self.make_case("case_strat")
        app = _strategy_application_fixture("wrong_case")
        path = self.write_json(app)
        self.run_cli(
            "record-strategy-application", "--workspace", str(self.workspace),
            "--case-id", "case_strat", "--input", path,
            succeeds=False,
        )

    def test_strategy_application_invalid_disposition_rejected(self) -> None:
        self.add_baseline()
        self.make_case("case_strat")
        app = _strategy_application_fixture("case_strat")
        app["disposition"] = "invalid"
        path = self.write_json(app)
        self.run_cli(
            "record-strategy-application", "--workspace", str(self.workspace),
            "--case-id", "case_strat", "--input", path,
            succeeds=False,
        )


class TestArtifactIntegrity(HardeningTestBase):
    """Tests for register-artifact: file existence, path escape, digest."""

    def _setup_case_with_output_dir(self) -> Path:
        self.add_baseline()
        self.make_case("case_art")
        outputs = self.workspace / "companies" / "test-corp" / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        return outputs

    def test_register_artifact_computes_digest(self) -> None:
        outputs = self._setup_case_with_output_dir()
        artifact_file = outputs / "deck.pdf"
        artifact_file.write_bytes(b"fake pdf content")
        expected_sha = hashlib.sha256(b"fake pdf content").hexdigest()
        result = self.run_cli(
            "register-artifact", "--workspace", str(self.workspace),
            "--case-id", "case_art", "--artifact-type", "deck",
            "--path", str(artifact_file),
        )
        self.assertEqual(result["sha256"], expected_sha)
        self.assertEqual(result["size_bytes"], len(b"fake pdf content"))

    def test_register_artifact_missing_file_rejected(self) -> None:
        outputs = self._setup_case_with_output_dir()
        self.run_cli(
            "register-artifact", "--workspace", str(self.workspace),
            "--case-id", "case_art", "--artifact-type", "deck",
            "--path", str(outputs / "nonexistent.pdf"),
            succeeds=False,
        )

    def test_register_artifact_path_escape_rejected(self) -> None:
        self._setup_case_with_output_dir()
        outside_file = Path(self.tempdir.name) / "outside.pdf"
        outside_file.write_bytes(b"outside")
        self.run_cli(
            "register-artifact", "--workspace", str(self.workspace),
            "--case-id", "case_art", "--artifact-type", "deck",
            "--path", str(outside_file),
            succeeds=False,
        )

    def test_register_artifact_digest_mismatch_rejected(self) -> None:
        outputs = self._setup_case_with_output_dir()
        artifact_file = outputs / "deck.pdf"
        artifact_file.write_bytes(b"real content")
        self.run_cli(
            "register-artifact", "--workspace", str(self.workspace),
            "--case-id", "case_art", "--artifact-type", "deck",
            "--path", str(artifact_file), "--sha256", "f" * 64,
            succeeds=False,
        )

    def test_register_artifact_correct_caller_digest_accepted(self) -> None:
        outputs = self._setup_case_with_output_dir()
        content = b"verified content"
        artifact_file = outputs / "two-pager.pdf"
        artifact_file.write_bytes(content)
        correct_sha = hashlib.sha256(content).hexdigest()
        result = self.run_cli(
            "register-artifact", "--workspace", str(self.workspace),
            "--case-id", "case_art", "--artifact-type", "two-pager",
            "--path", str(artifact_file), "--sha256", correct_sha,
        )
        self.assertEqual(result["sha256"], correct_sha)


# ===========================================================================
# Workstream F: Enhanced case status and inspection
# ===========================================================================


class TestCaseStatus(HardeningTestBase):
    """Tests for case-status and get-gate-history commands."""

    def test_case_status_returns_structured_report(self) -> None:
        self.add_baseline()
        self.make_case("case_status")
        result = self.run_cli(
            "case-status", "--workspace", str(self.workspace),
            "--case-id", "case_status",
        )
        self.assertEqual(result["case_id"], "case_status")
        self.assertIn("current_stage", result)
        self.assertIn("lanes", result)
        self.assertIn("opportunities", result)
        self.assertIn("gate_events", result)
        self.assertIn("qa_open", result)
        self.assertIn("qa_blocking", result)
        self.assertIn("approval_ready", result)
        self.assertEqual(result["company"]["slug"], "test-corp")

    def test_case_status_reflects_artifacts_and_qa(self) -> None:
        self.add_baseline()
        snapshot_id = self.make_case("case_qa")
        outputs = self.workspace / "companies" / "test-corp" / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        artifact_file = outputs / "montage.pdf"
        artifact_file.write_bytes(b"montage content")
        self.run_cli(
            "register-artifact", "--workspace", str(self.workspace),
            "--case-id", "case_qa", "--artifact-type", "montage",
            "--path", str(artifact_file),
        )
        result = self.run_cli(
            "case-status", "--workspace", str(self.workspace),
            "--case-id", "case_qa",
        )
        self.assertEqual(len(result["artifacts"]), 1)
        self.assertTrue(result["approval_ready"])
        # Add a blocking QA finding
        self.run_cli(
            "add-qa-finding", "--workspace", str(self.workspace),
            "--case-id", "case_qa", "--location", "page 1",
            "--blocking", "--repair-direction", "Fix the layout.",
        )
        result = self.run_cli(
            "case-status", "--workspace", str(self.workspace),
            "--case-id", "case_qa",
        )
        self.assertEqual(result["qa_blocking"], 1)
        self.assertFalse(result["approval_ready"])


# ===========================================================================
# Contract parity: validator rejects what schema would reject
# ===========================================================================


class TestContractParity(HardeningTestBase):
    """Ensure CLI commands enforce the same rules as the validators."""

    def test_lane_batch_schema_version_enforced(self) -> None:
        batch = _lane_batch_fixture(self.company_id)
        batch["schema_version"] = "wrong-version"
        path = self.write_json(batch)
        self.run_cli(
            "submit-lane-batch", "--workspace", str(self.workspace),
            "--company-slug", "test-corp", "--input", path,
            succeeds=False,
        )

    def test_opportunity_schema_version_enforced(self) -> None:
        self.add_baseline()
        self.make_case("case_parity")
        opp = _opportunity_fixture("case_parity", "evi_x")
        opp["schema_version"] = "opportunity"
        path = self.write_json(opp)
        self.run_cli(
            "submit-opportunity", "--workspace", str(self.workspace),
            "--case-id", "case_parity", "--input", path,
            succeeds=False,
        )

    def test_operator_plan_schema_version_enforced(self) -> None:
        self.add_baseline()
        self.make_case("case_parity2")
        plan = _operator_plan_fixture("case_parity2", "opp_x", "snap_x")
        plan["schema_version"] = "operator-plan"
        path = self.write_json(plan)
        self.run_cli(
            "add-operator-plan", "--workspace", str(self.workspace),
            "--case-id", "case_parity2", "--input", path,
            succeeds=False,
        )

    def test_strategy_application_schema_version_enforced(self) -> None:
        self.add_baseline()
        self.make_case("case_parity3")
        app = _strategy_application_fixture("case_parity3")
        app["schema_version"] = "wrong-version"
        path = self.write_json(app)
        self.run_cli(
            "record-strategy-application", "--workspace", str(self.workspace),
            "--case-id", "case_parity3", "--input", path,
            succeeds=False,
        )


if __name__ == "__main__":
    unittest.main()
