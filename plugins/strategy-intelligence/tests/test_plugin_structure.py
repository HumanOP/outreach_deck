from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_SKILLS = {
    "apply-strategy-patterns",
    "build-strategy-library",
    "compare-strategy-lenses",
    "extract-epub-hierarchy",
    "extract-youtube-transcript",
    "retrieve-strategy-patterns",
    "review-strategy-application",
}
CLI_COMMANDS = {
    "add-object",
    "add-relationship",
    "add-thinker-position",
    "discover",
    "export-graphml",
    "export-markdown",
    "export-neo4j",
    "export-source-bundle",
    "fail-unit",
    "get-object",
    "get-thinker-view",
    "ingest",
    "ingest-auto",
    "init",
    "list-anchors",
    "lease-unit",
    "observe",
    "apply-proposals",
    "query",
    "read-context",
    "rebuild",
    "rebuild-search",
    "resume-run",
    "run-status",
    "stage-proposals",
    "start-run",
    "status",
    "complete-unit",
    "validate",
}


def load_cli_module():
    path = PLUGIN_ROOT / "scripts" / "strategy_cli.py"
    spec = importlib.util.spec_from_file_location("strategy_cli", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    scripts_path = str(path.parent)
    sys.path.insert(0, scripts_path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(scripts_path)
    return module


class PluginStructureTests(unittest.TestCase):
    def test_manifest_and_exact_public_skill_surface(self) -> None:
        manifest = json.loads(
            (PLUGIN_ROOT / ".codex-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(manifest["name"], "strategy-intelligence")
        self.assertTrue(manifest["version"].startswith("5.0.0"))
        self.assertLessEqual(len(manifest["interface"]["defaultPrompt"]), 3)
        self.assertTrue(
            all(
                len(prompt) <= 128
                for prompt in manifest["interface"]["defaultPrompt"]
            )
        )
        skills = sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual({skill.parent.name for skill in skills}, PUBLIC_SKILLS)
        for skill in skills:
            text = skill.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\nname: "))
            self.assertIn("\ndescription: ", text)
            self.assertNotIn("TODO", text)
            self.assertTrue((skill.parent / "agents" / "openai.yaml").is_file())

    def test_runtime_docs_and_metadata_are_current_only(self) -> None:
        manifest = (
            PLUGIN_ROOT / ".codex-plugin" / "plugin.json"
        ).read_text(encoding="utf-8")
        evidence_policy = (
            PLUGIN_ROOT / "references" / "evidence-policy.md"
        ).read_text(encoding="utf-8")
        skills = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))
        )
        agent_metadata = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted(
                (PLUGIN_ROOT / "skills").glob("*/agents/openai.yaml")
            )
        )
        runtime = "\n".join((manifest, evidence_policy, skills, agent_metadata))
        normalized_runtime = " ".join(runtime.split()).lower()
        for stale in (
            "strategy-query-v3",
            "canonical V3",
            "Strategy Intelligence V3",
            "hierarchical Markdown",
        ):
            self.assertNotIn(stale, runtime)
        for marker in (
            "semantic HTML",
            "Strategy Query",
            "exact local",
            "registry-governed",
            "derived paths",
            "no model",
            "network calls",
        ):
            self.assertIn(marker.lower(), normalized_runtime)
        normalized_skills = " ".join(skills.split()).lower()
        self.assertIn(
            "never send the raw canonical html document to the model",
            normalized_skills,
        )
        for metadata in sorted(
            (PLUGIN_ROOT / "skills").glob("*/agents/openai.yaml")
        ):
            text = metadata.read_text(encoding="utf-8")
            self.assertIn(f"${metadata.parents[1].name}", text)

    def test_builder_owns_full_normal_workflow(self) -> None:
        builder = (
            PLUGIN_ROOT / "skills" / "build-strategy-library" / "SKILL.md"
        ).read_text(encoding="utf-8")
        for marker in (
            "minimum request is",
            "Automatic workflow",
            "semantically once",
            "stage-proposals",
            "apply-proposals",
            "canonical identity",
            "run-status",
            "strategy-library.sqlite3",
            "library.json",
            "sources/",
        ):
            self.assertIn(marker, builder)
        self.assertIn("one internal", builder)
        self.assertIn("not make the user name the stages", builder)
        self.assertIn("Use one root", builder)
        self.assertIn("STRATEGY_INTELLIGENCE_ROOT", builder)

    def test_query_is_the_only_public_strategy_contract(self) -> None:
        schemas = sorted((PLUGIN_ROOT / "schemas").glob("strategy-query*.schema.json"))
        self.assertEqual([schema.name for schema in schemas], ["strategy-query.schema.json"])
        schema = json.loads(schemas[0].read_text(encoding="utf-8"))
        self.assertEqual(
            schema["$defs"]["request"]["properties"]["contract_version"]["const"],
            "5.0",
        )
        self.assertIn("retrieval_trace", schema["$defs"]["response"]["required"])
        self.assertIn("ranking", schema["$defs"]["response"]["required"])
        retrieve = (
            PLUGIN_ROOT / "skills" / "retrieve-strategy-patterns" / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("strategy-query", retrieve)
        self.assertNotIn("strategy-query-v3", retrieve)

    def test_exact_modern_cli_surface(self) -> None:
        module = load_cli_module()
        parser = module.build_parser()
        subparsers_action = next(
            action for action in parser._actions if getattr(action, "choices", None)
        )
        self.assertEqual(set(subparsers_action.choices), CLI_COMMANDS)

        for command_name, command_parser in subparsers_action.choices.items():
            options = {
                option
                for action in command_parser._actions
                for option in action.option_strings
            }
            if command_name == "discover":
                self.assertNotIn("--library-root", options)
            else:
                self.assertIn("--library-root", options)

        thinker_options = {
            option
            for action in subparsers_action.choices["get-thinker-view"]._actions
            for option in action.option_strings
        }
        self.assertIn("--thinker-id", thinker_options)

    def test_library_root_language_is_consistent(self) -> None:
        paths = [
            PLUGIN_ROOT / "skills" / "build-strategy-library" / "SKILL.md",
            PLUGIN_ROOT / "skills" / "retrieve-strategy-patterns" / "SKILL.md",
            PLUGIN_ROOT / "references" / "evidence-policy.md",
        ]
        for path in paths:
            text = path.read_text(encoding="utf-8")
            self.assertIn("STRATEGY_INTELLIGENCE_ROOT", text)
            self.assertIn("--library-root", text)


if __name__ == "__main__":
    unittest.main()
