import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ROOT / "plugins"
OUTREACH = Path(
    os.environ.get("OUTREACH_PLUGIN_ROOT", PLUGINS / "company-outreach-studio")
)
STRATEGY = Path(
    os.environ.get("STRATEGY_PLUGIN_ROOT", PLUGINS / "strategy-intelligence")
)


class BundleIndependenceTests(unittest.TestCase):
    def test_manifests_match_plugin_directories(self):
        for plugin, expected_name in (
            (OUTREACH, "company-outreach-studio"),
            (STRATEGY, "strategy-intelligence"),
        ):
            manifest = json.loads(
                (plugin / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8")
            )
            self.assertEqual(expected_name, manifest["name"])
            self.assertEqual("./skills/", manifest["skills"])

    def test_expected_skill_surfaces_exist(self):
        expected = {
            OUTREACH: {
                "run-company-outreach-case",
                "research-company-evidence",
                "synthesize-company-thesis",
                "develop-strategic-opportunities",
                "design-operator-plan",
                "compose-outreach-artifact",
                "review-outreach-artifact",
            },
            STRATEGY: {
                "build-strategy-library",
                "extract-epub-hierarchy",
                "extract-youtube-transcript",
                "retrieve-strategy-patterns",
                "compare-strategy-lenses",
                "apply-strategy-patterns",
                "review-strategy-application",
            },
        }
        for plugin, names in expected.items():
            actual = {
                path.parent.name for path in (plugin / "skills").glob("*/SKILL.md")
            }
            self.assertEqual(names, actual)

    def test_skill_files_are_finished(self):
        for skill_file in PLUGINS.glob("*/skills/*/SKILL.md"):
            text = skill_file.read_text(encoding="utf-8")
            self.assertNotIn("TODO", text, skill_file.as_posix())
            self.assertRegex(text, r"\A---\nname: [a-z0-9-]+\ndescription: .+\n---")
            self.assertLessEqual(len(text.splitlines()), 500)

    def test_no_telemetry_or_external_write_automation(self):
        forbidden = (
            "telemetry",
            "segment.com",
            "mixpanel",
            "hubspot",
            "instantly",
            "salesforce",
            "auto-enroll",
            "automatic sending",
        )
        for path in PLUGINS.glob("*/scripts/*.py"):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            for term in forbidden:
                self.assertNotIn(term, text, f"{term!r} found in {path}")

    def test_strategy_plugin_is_artifact_agnostic(self):
        forbidden = re.compile(r"\b(deck|slide|two-pager|outreach artifact)\b", re.I)
        for path in list(STRATEGY.glob("scripts/*.py")) + list(
            STRATEGY.glob("skills/*/SKILL.md")
        ):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            self.assertIsNone(forbidden.search(text), path.as_posix())

    def test_plugins_do_not_read_each_others_databases(self):
        forbidden_by_plugin = {
            OUTREACH: ("strategy.sqlite", "strategy-intelligence/strategy"),
            STRATEGY: ("case.sqlite", "company-cases/", "company-outreach-studio/"),
        }
        for plugin, forbidden in forbidden_by_plugin.items():
            for path in plugin.glob("scripts/*.py"):
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                for term in forbidden:
                    self.assertNotIn(term, text, f"{term!r} found in {path}")

    def test_strategy_query_contract_is_identical(self):
        paths = [
            OUTREACH / "schemas" / "strategy-query.schema.json",
            STRATEGY / "schemas" / "strategy-query.schema.json",
        ]
        self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())
        contract = json.loads(paths[0].read_text(encoding="utf-8"))
        self.assertEqual(
            contract["$defs"]["request"]["properties"]["contract_version"]["const"],
            "5.0",
        )
        for plugin in (OUTREACH, STRATEGY):
            self.assertFalse(
                (plugin / "schemas" / "strategy-query-v3.schema.json").exists()
            )

    def test_connector_captures_files_without_shared_database_access(self):
        strategy_cli = STRATEGY / "scripts" / "strategy_cli.py"
        workspace_cli = OUTREACH / "scripts" / "workspace_store.py"
        transcript = STRATEGY / "tests" / "fixtures" / "strategy-transcript.txt"
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            strategy_root = temp / "strategy-library"
            workspace = temp / "company-workspace"
            object_file = temp / "object.json"
            response_file = temp / "strategy-response.json"

            ingest = self._run_json(
                strategy_cli,
                "ingest",
                "--library-root",
                strategy_root,
                "--input",
                transcript,
                "--title",
                "Bottleneck conversation",
                "--creator",
                "Test thinker",
                "--source-kind",
                "transcript",
                "--locator",
                "fixture:strategy-transcript",
            )
            anchors = self._run_json(
                strategy_cli,
                "list-anchors",
                "--library-root",
                strategy_root,
                "--revision-id",
                ingest["revision_id"],
            )["anchors"]
            object_file.write_text(
                json.dumps(
                    {
                        "object_type": "framework",
                        "canonical_key": "constraint-first",
                        "claim_type": "statement",
                        "title": "Constraint first",
                        "principle": "Start with the system bottleneck.",
                        "mechanism": "Relieving the constraint increases throughput.",
                        "applicability": "Use when one observable constraint limits outcomes.",
                        "contraindications": "Observe first when the constraint is unclear.",
                        "confidence": 0.9,
                        "evidence": [
                            {
                                "anchor_id": anchors[0]["anchor_id"],
                                "exact_excerpt": anchors[0]["exact_text"],
                                "confidence": 0.95,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            self._run_json(
                strategy_cli,
                "add-object",
                "--library-root",
                strategy_root,
                "--input",
                object_file,
            )

            self._run_json(
                workspace_cli, "init-workspace", "--workspace", workspace
            )
            self._run_json(
                workspace_cli,
                "init-company",
                "--workspace",
                workspace,
                "--company-name",
                "Fixture Co",
                "--company-slug",
                "fixture-co",
            )
            snapshot = self._run_json(
                workspace_cli,
                "create-company-snapshot",
                "--workspace",
                workspace,
                "--company-slug",
                "fixture-co",
            )
            self._run_json(
                workspace_cli,
                "init-case",
                "--workspace",
                workspace,
                "--case-id",
                "case_fixture",
                "--company-slug",
                "fixture-co",
                "--snapshot-id",
                snapshot["snapshot_id"],
                "--target-role",
                "Founder Office",
                "--format",
                "deck",
            )
            query_result = self._run_json(
                workspace_cli,
                "make-strategy-query",
                "--workspace",
                workspace,
                "--case-id",
                "case_fixture",
                "--query",
                "bottleneck throughput",
                "--context",
                "Choose the first reversible move.",
                "--desired-lens",
                "sequencing",
            )
            response = self._run_json(
                strategy_cli,
                "query",
                "--library-root",
                strategy_root,
                "--request",
                query_result["capture"]["stored_path"],
            )
            response_file.write_text(json.dumps(response), encoding="utf-8")
            captured = self._run_json(
                workspace_cli,
                "capture-strategy-response",
                "--workspace",
                workspace,
                "--case-id",
                "case_fixture",
                "--request",
                query_result["capture"]["stored_path"],
                "--input",
                response_file,
            )
            self.assertEqual(response["contract_version"], "5.0")
            self.assertEqual(response["result_count"], 1)
            self.assertEqual(captured["scope"], "case")
            self.assertEqual(captured["result_count"], 1)
            self.assertEqual(
                captured["library_snapshot_sha256"],
                response["library_snapshot"]["snapshot_sha256"],
            )
            inputs = workspace / "companies" / "fixture-co" / "inputs"
            self.assertEqual(len(list(inputs.glob("*.json"))), 2)

    @staticmethod
    def _run_json(script, *args):
        completed = subprocess.run(
            [sys.executable, str(script), *(str(arg) for arg in args)],
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(completed.stdout)


if __name__ == "__main__":
    unittest.main()
