from __future__ import annotations

import re
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
ARCHITECTURE = PLUGIN_ROOT / "architecture"
REQUIRED_ADR_HEADINGS = {
    "## Status and date",
    "## Context",
    "## Decision and protected invariants",
    "## Alternatives considered",
    "## Consequences and accepted trade-offs",
    "## Affected surfaces",
    "## Measurement and revisit triggers",
    "## Supersession",
}


class ArchitectureArchiveTests(unittest.TestCase):
    def test_archive_is_indexed_and_adrs_have_required_sections(self) -> None:
        index = (ARCHITECTURE / "README.md").read_text(encoding="utf-8")
        decisions = sorted((ARCHITECTURE / "decisions").glob("ADR-*.md"))
        self.assertGreaterEqual(len(decisions), 7)
        identifiers: list[str] = []
        for decision in decisions:
            match = re.match(r"(ADR-\d{4})-", decision.name)
            self.assertIsNotNone(match)
            identifier = match.group(1)
            identifiers.append(identifier)
            self.assertIn(f"({decision.relative_to(ARCHITECTURE)})", index)
            text = decision.read_text(encoding="utf-8")
            for heading in REQUIRED_ADR_HEADINGS:
                self.assertIn(heading, text)
            self.assertIn("- supersedes:", text)
            self.assertIn("- superseded_by:", text)
        self.assertEqual(len(identifiers), len(set(identifiers)))

    def test_decisions_lock_html_and_executable_semantics(self) -> None:
        index = (ARCHITECTURE / "README.md").read_text(encoding="utf-8")
        html_decision = (
            ARCHITECTURE
            / "decisions"
            / "ADR-0006-canonical-semantic-html.md"
        ).read_text(encoding="utf-8")
        semantic_decision = (
            ARCHITECTURE
            / "decisions"
            / "ADR-0007-executable-semantic-contracts.md"
        ).read_text(encoding="utf-8")

        self.assertIn("semantic_html", index)
        self.assertIn("ordered relation pair", index)
        self.assertIn("semantic_html", html_decision)
        self.assertIn("deterministic reading-order text projection", html_decision)
        self.assertIn(
            "- supersedes: ADR-0001 canonical-serialization portion only",
            html_decision,
        )
        self.assertIn("scripts/strategy_relation_semantics.py", semantic_decision)
        for outcome in ("`derive`", "`path_only`", "`incompatible`", "`unsupported`"):
            self.assertIn(outcome, semantic_decision)
        self.assertIn("make no model, embedding, API, or network calls", semantic_decision)

    def test_runtime_skills_do_not_load_the_archive(self) -> None:
        for skill in (PLUGIN_ROOT / "skills").glob("*/SKILL.md"):
            text = skill.read_text(encoding="utf-8").lower()
            self.assertNotIn("architecture/", text)
            self.assertNotIn("adr-000", text)

    def test_runtime_invariants_are_explicit(self) -> None:
        index = (ARCHITECTURE / "README.md").read_text(encoding="utf-8")
        for marker in (
            "Markdown and plain-text inputs normalize deterministically",
            "models receive only",
            "Proposal and Strategy Query contracts",
            "registry-governed",
            "exact local HTML-fragment navigation",
            "noncommitted derived paths",
            "zero-model/network required tests",
        ):
            self.assertIn(marker, index)

    def test_plugin_does_not_ship_project_instruction_files(self) -> None:
        instruction_files = [
            path
            for path in PLUGIN_ROOT.rglob("*")
            if path.is_file() and path.name in {"AGENTS.md", "AGENTS.override.md"}
        ]
        self.assertEqual(instruction_files, [])


if __name__ == "__main__":
    unittest.main()
