from __future__ import annotations

import json
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = PLUGIN_ROOT.parents[1]


class PluginStructureTests(unittest.TestCase):
    def test_manifest_and_exactly_seven_finished_skills(self) -> None:
        manifest = json.loads(
            (PLUGIN_ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["name"], "company-outreach-studio")
        self.assertTrue(manifest["version"].startswith("2.1.0"))
        self.assertIn(
            "Strategy Query", manifest["interface"]["longDescription"]
        )
        skills = sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(len(skills), 7)
        for skill in skills:
            text = skill.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\nname: "))
            self.assertIn("\ndescription: ", text)
            self.assertNotIn("TODO", text)

    def test_strategy_runtime_integration_language(self) -> None:
        paths = (
            PLUGIN_ROOT / "references" / "gates-and-integration.md",
            PLUGIN_ROOT
            / "skills"
            / "run-company-outreach-case"
            / "SKILL.md",
            PLUGIN_ROOT
            / "skills"
            / "develop-strategic-opportunities"
            / "SKILL.md",
        )
        text = "\n".join(path.read_text(encoding="utf-8") for path in paths)
        for marker in (
            "Strategy Query",
            "exact local canonical HTML-fragment",
            "derived paths",
            "registry-governed",
            "budget-bounded",
            "supporting relationship IDs",
        ):
            self.assertIn(marker, text)
        gates = paths[0].read_text(encoding="utf-8")
        self.assertIn("no model, embedding, API, or network calls", gates)

    def test_strategy_contracts_are_byte_identical(self) -> None:
        local = PLUGIN_ROOT / "schemas" / "strategy-query.schema.json"
        sibling = (
            WORKSPACE_ROOT
            / "plugins"
            / "strategy-intelligence"
            / "schemas"
            / "strategy-query.schema.json"
        )
        schema = json.loads(local.read_text(encoding="utf-8"))
        self.assertEqual(
            schema["$defs"]["request"]["properties"]["contract_version"]["const"],
            "5.0",
        )
        self.assertTrue(sibling.is_file())
        self.assertEqual(local.read_bytes(), sibling.read_bytes())
        self.assertFalse(
            (PLUGIN_ROOT / "schemas" / "strategy-query-v3.schema.json").exists()
        )

    def test_no_forbidden_operational_surfaces(self) -> None:
        code = (PLUGIN_ROOT / "scripts" / "workspace_store.py").read_text(
            encoding="utf-8"
        )
        lowered = code.lower()
        for forbidden in ("crm", "telemetry", "send_email", "send-outreach"):
            self.assertNotIn(forbidden, lowered)
        opportunity_ddl = code.split(
            "CREATE TABLE IF NOT EXISTS opportunities", maxsplit=1
        )[1].split("CREATE TABLE IF NOT EXISTS opportunity_evidence", maxsplit=1)[0]
        self.assertNotIn(" score", opportunity_ddl.lower())

    def test_company_workspace_surfaces_exist(self) -> None:
        store = (PLUGIN_ROOT / "scripts" / "workspace_store.py").read_text(
            encoding="utf-8"
        )
        for marker in (
            "company-workspace.sqlite3",
            "workspace.json",
            "company_intelligence_lanes",
            "source_revisions",
            "freshness_records",
            "verification_records",
            "company_snapshots",
            "make-strategy-query",
            "capture-strategy-response",
        ):
            self.assertIn(marker, store)
        self.assertTrue((PLUGIN_ROOT / "schemas" / "workspace-marker.schema.json").is_file())
        self.assertTrue((PLUGIN_ROOT / "schemas" / "company-snapshot.schema.json").is_file())

    def test_top_level_workflow_owns_defaults_and_delegation(self) -> None:
        workflow = (
            PLUGIN_ROOT
            / "skills"
            / "run-company-outreach-case"
            / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("minimum usable request is a company and target role", workflow)
        self.assertIn("Default to public research", workflow)
        self.assertIn("Default the Company Workspace to", workflow)
        self.assertIn("Automatically delegate the five research lanes", workflow)
        self.assertIn("automatically use `retrieve-strategy-patterns`", workflow)
        self.assertIn("never make", workflow)
        self.assertIn("prerequisite", workflow)

    def test_research_router_uses_progressive_lane_guides(self) -> None:
        router = (PLUGIN_ROOT / "references" / "source-routing.md").read_text(
            encoding="utf-8"
        )
        lane_files = {
            "company-founder": ("LinkedIn", "X", "YouTube", "podcast"),
            "market-competition": ("Product Hunt", "Hacker News", "regulator"),
            "product-user": ("Reddit", "G2", "App Store", "GitHub"),
            "growth-gtm": ("SEO", "AEO", "Similarweb", "Perplexity"),
            "operations": ("status", "incident", "careers", "GitHub"),
        }
        for lane, required_markers in lane_files.items():
            filename = f"source-{lane}.md"
            self.assertIn(filename, router)
            guide = (PLUGIN_ROOT / "references" / filename).read_text(
                encoding="utf-8"
            )
            for marker in required_markers:
                self.assertIn(marker, guide, f"{marker!r} missing from {filename}")
            self.assertIn("## Counterevidence and traps", guide)
            self.assertIn("## Stop condition", guide)

        research_skill = (
            PLUGIN_ROOT
            / "skills"
            / "research-company-evidence"
            / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("read only its matching guide", research_skill)
        self.assertIn("commits those batches to the root Company Workspace", research_skill)


if __name__ == "__main__":
    unittest.main()
