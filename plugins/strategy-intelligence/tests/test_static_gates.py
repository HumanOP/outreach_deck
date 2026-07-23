from __future__ import annotations

import ast
import hashlib
import json
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_ROOT.parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import (  # noqa: E402
    ALLOWED_ATTRIBUTES,
    ALLOWED_TAGS,
    TAG_ALLOWED_ATTRIBUTES,
)
from strategy_contracts import (  # noqa: E402
    CLAIM_TYPES,
    EVIDENCE_ROLES,
    VALIDATION_ISSUE_CODES,
)
from strategy_graph_query import (  # noqa: E402
    GRAPH_OPERATION_NAMES,
    GRAPH_OPERATION_SCHEMAS,
)
from strategy_query_router import INTENTS  # noqa: E402
from strategy_relation_semantics import (  # noqa: E402
    ORDERED_RELATION_PAIR_MATRIX,
    RELATION_REGISTRY,
)


EXPECTED_INTENTS = {
    "lookup_definition",
    "discovery_recommendation",
    "evidence_quotation",
    "explanation_mechanism",
    "applicability_context",
    "limitation_failure_condition",
    "example_anti_example",
    "comparison",
    "agreement_disagreement_contradiction",
    "hierarchy_concept_navigation",
    "prerequisite_dependency",
    "relationship_path",
    "temporal_version_evolution",
    "source_thinker_position",
    "cross_source_synthesis",
    "verification_review",
    "unknown",
}
EXPECTED_GRAPH_POLICIES = {
    "automatic",
    "no_graph",
    "direct_edges_only",
    "inverse_symmetric_views",
    "bounded_homogeneous_path",
    "bounded_mixed_path",
    "ontology_expansion",
    "comparison_intersection",
}
EXPECTED_OUTPUT_FORMS = {
    "ranked_object_cards",
    "evidence_excerpts",
    "relationship_paths",
    "comparison_matrix",
    "timeline_evolution",
    "limitations_abstention",
}


def _schema() -> dict:
    return json.loads(
        (
            PLUGIN_ROOT / "schemas" / "strategy-query.schema.json"
        ).read_text(encoding="utf-8")
    )


def _assigned_string_literals(path: Path, name: str) -> list[str]:
    module = ast.parse(path.read_text(encoding="utf-8"))
    for statement in module.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        targets = (
            statement.targets
            if isinstance(statement, ast.Assign)
            else [statement.target]
        )
        if not any(
            isinstance(target, ast.Name) and target.id == name
            for target in targets
        ):
            continue
        value = statement.value
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "frozenset"
            and value.args
        ):
            value = value.args[0]
        if not isinstance(value, (ast.Set, ast.List, ast.Tuple)):
            raise AssertionError(f"{name} is not a literal collection")
        return [
            element.value
            for element in value.elts
            if isinstance(element, ast.Constant)
            and isinstance(element.value, str)
        ]
    raise AssertionError(f"assignment not found: {name}")


def _executor_operation_names() -> set[str]:
    path = SCRIPTS / "strategy_graph_query.py"
    module = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "execute_graph_plan"
    )
    handled: set[str] = set()
    for node in ast.walk(function):
        if not isinstance(node, ast.Compare):
            continue
        if not (
            isinstance(node.left, ast.Name)
            and node.left.id == "op"
            and len(node.ops) == 1
            and len(node.comparators) == 1
        ):
            continue
        comparator = node.comparators[0]
        if isinstance(node.ops[0], ast.Eq) and isinstance(
            comparator, ast.Constant
        ):
            if isinstance(comparator.value, str):
                handled.add(comparator.value)
        elif isinstance(node.ops[0], ast.In) and isinstance(
            comparator, (ast.Set, ast.Tuple, ast.List)
        ):
            handled.update(
                element.value
                for element in comparator.elts
                if isinstance(element, ast.Constant)
                and isinstance(element.value, str)
            )
    return handled


class TierZeroStaticGates(unittest.TestCase):
    def test_html_allowlist_registry_has_no_unowned_or_unknown_entry(self) -> None:
        self.assertEqual(set(TAG_ALLOWED_ATTRIBUTES), set(ALLOWED_TAGS))
        attributed = set().union(*map(set, TAG_ALLOWED_ATTRIBUTES.values()))
        self.assertEqual(attributed, set(ALLOWED_ATTRIBUTES))
        self.assertFalse(
            {
                attribute
                for attribute in attributed
                if attribute.lower().startswith("on")
            }
        )

    def test_issue_code_literal_has_no_duplicate_hidden_by_frozenset(self) -> None:
        literals = _assigned_string_literals(
            SCRIPTS / "strategy_contracts.py",
            "VALIDATION_ISSUE_CODES",
        )
        self.assertEqual(len(literals), len(set(literals)))
        self.assertEqual(set(literals), set(VALIDATION_ISSUE_CODES))

    def test_router_and_query_schema_share_closed_dimension_vocabularies(self) -> None:
        schema = _schema()
        graph_query = schema["$defs"]["graph_query"]["properties"]
        evidence = graph_query["evidence_policy"]["oneOf"][0]["enum"]
        graph = graph_query["graph_policy"]["oneOf"][0]["enum"]
        output = graph_query["output"]["oneOf"][0]["enum"]
        self.assertEqual(set(INTENTS), EXPECTED_INTENTS)
        self.assertEqual(
            set(evidence),
            {
                "direct_source_only",
                "direct_plus_synthesis",
                "inference_allowed_labeled",
            },
        )
        self.assertEqual(set(graph), EXPECTED_GRAPH_POLICIES)
        self.assertEqual(set(output), EXPECTED_OUTPUT_FORMS)
        self.assertEqual(
            set(schema["$defs"]["claim_types"]["items"]["enum"]),
            set(CLAIM_TYPES),
        )
        self.assertEqual(
            set(schema["$defs"]["evidence_roles"]["items"]["enum"]),
            set(EVIDENCE_ROLES),
        )

    def test_every_declared_graph_operation_has_an_executor_branch(self) -> None:
        self.assertEqual(
            set(GRAPH_OPERATION_NAMES),
            set(GRAPH_OPERATION_SCHEMAS),
        )
        self.assertEqual(_executor_operation_names(), set(GRAPH_OPERATION_NAMES))

    def test_relation_registry_and_ordered_matrix_are_exhaustive(self) -> None:
        expected = {
            (left, right)
            for left in RELATION_REGISTRY
            for right in RELATION_REGISTRY
        }
        self.assertEqual(set(ORDERED_RELATION_PAIR_MATRIX), expected)
        self.assertEqual(
            len(ORDERED_RELATION_PAIR_MATRIX),
            len(RELATION_REGISTRY) ** 2,
        )

    def test_strategy_and_company_query_schemas_are_byte_identical(self) -> None:
        strategy = (
            PLUGIN_ROOT / "schemas" / "strategy-query.schema.json"
        ).read_bytes()
        company = (
            REPO_ROOT
            / "plugins"
            / "company-outreach-studio"
            / "schemas"
            / "strategy-query.schema.json"
        ).read_bytes()
        self.assertEqual(strategy, company)
        self.assertEqual(
            hashlib.sha256(strategy).hexdigest(),
            hashlib.sha256(company).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
