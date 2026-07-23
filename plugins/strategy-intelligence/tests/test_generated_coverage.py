from __future__ import annotations

import hashlib
import random
import re
import sys
import unittest
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path
from typing import Any


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import (  # noqa: E402
    ALLOWED_ATTRIBUTES,
    ALLOWED_TAGS,
    HtmlNode,
    build_semantic_document,
    parse_semantic_html,
    resolve_evidence,
    text_node,
)
from strategy_query_router import INTENTS, route_strategy_query  # noqa: E402


FIXED_SEED = 20260719
OBJECT_A = "obj_" + "a" * 20
OBJECT_B = "obj_" + "b" * 20
OBJECT_C = "obj_" + "c" * 20
TERM_A = "otv_" + "d" * 20
THINKER_A = "thk_" + "e" * 20
REVISION_A = "rev_" + "f" * 20

SUBJECT_FAMILIES = (
    "free_text",
    "canonical_objects",
    "ontology_terms",
    "thinkers",
    "source_revisions",
    "mixed",
)
CONSTRAINT_FAMILIES = (
    "object_types",
    "claim_types",
    "relation_allow_deny",
    "ontology_release",
    "thinker_source_filters",
    "minimum_confidence",
    "evidence_roles",
    "version_policy",
    "temporal_as_of",
)
EVIDENCE_POLICIES = (
    "direct_source_only",
    "direct_plus_synthesis",
    "inference_allowed_labeled",
    "counterevidence_required",
    "qualifications_required",
    "citation_excerpt_required",
)
GRAPH_POLICIES = (
    "automatic",
    "no_graph",
    "direct_edges_only",
    "inverse_symmetric_views",
    "bounded_homogeneous_path",
    "bounded_mixed_path",
    "ontology_expansion",
    "comparison_intersection",
)
OUTPUT_FORMS = (
    "ranked_object_cards",
    "evidence_excerpts",
    "relationship_paths",
    "comparison_matrix",
    "timeline_evolution",
    "limitations_abstention",
)
QUERY_DIMENSIONS = {
    "intent": tuple(sorted(INTENTS)),
    "subject_family": SUBJECT_FAMILIES,
    "constraint_family": CONSTRAINT_FAMILIES,
    "evidence_policy": EVIDENCE_POLICIES,
    "graph_policy": GRAPH_POLICIES,
    "output_form": OUTPUT_FORMS,
}


def pairwise_cases(
    dimensions: dict[str, tuple[str, ...]],
    *,
    seed: int = FIXED_SEED,
) -> list[dict[str, str]]:
    """Return a deterministic covering array without external dependencies."""

    names = tuple(dimensions)
    defaults = {name: dimensions[name][0] for name in names}
    rows: dict[tuple[str, ...], dict[str, str]] = {}
    for left_name, right_name in combinations(names, 2):
        for left_value in dimensions[left_name]:
            for right_value in dimensions[right_name]:
                row = {
                    **defaults,
                    left_name: left_value,
                    right_name: right_value,
                }
                rows[tuple(row[name] for name in names)] = row
    ordered = list(rows.values())
    random.Random(seed).shuffle(ordered)
    return ordered


def covered_pairs(
    rows: list[dict[str, str]],
    dimensions: dict[str, tuple[str, ...]],
) -> set[tuple[str, str, str, str]]:
    names = tuple(dimensions)
    return {
        (left_name, row[left_name], right_name, row[right_name])
        for row in rows
        for left_name, right_name in combinations(names, 2)
    }


def expected_pairs(
    dimensions: dict[str, tuple[str, ...]],
) -> set[tuple[str, str, str, str]]:
    return {
        (left_name, left_value, right_name, right_value)
        for left_name, right_name in combinations(tuple(dimensions), 2)
        for left_value in dimensions[left_name]
        for right_value in dimensions[right_name]
    }


def _apply_subject(request: dict[str, Any], value: str) -> None:
    if value == "free_text":
        request["subjects"] = {"free_text": ["constraint"]}
    elif value == "canonical_objects":
        request["object_ids"] = [OBJECT_A, OBJECT_B]
    elif value == "ontology_terms":
        request["ontology_term_ids"] = [TERM_A]
    elif value == "thinkers":
        request["thinker_ids"] = [THINKER_A]
    elif value == "source_revisions":
        request["revision_ids"] = [REVISION_A]
    elif value == "mixed":
        request["object_ids"] = [OBJECT_A, OBJECT_B]
        request["ontology_term_ids"] = [TERM_A]
        request["thinker_ids"] = [THINKER_A]
    else:  # pragma: no cover - closed test vocabulary
        raise AssertionError(value)


def _apply_constraint(request: dict[str, Any], value: str) -> None:
    constraints: dict[str, Any] = request.setdefault("constraints", {})
    if value == "object_types":
        constraints["node_families"] = ["object", "object_version"]
    elif value == "claim_types":
        constraints["claim_types"] = ["statement"]
    elif value == "relation_allow_deny":
        constraints["relations"] = ["object.related_to"]
        constraints["relation_denylist"] = ["object.qualifies"]
    elif value == "ontology_release":
        constraints["ontology_release_id"] = "ontrel_" + "1" * 20
    elif value == "thinker_source_filters":
        constraints["thinkers"] = [THINKER_A]
        constraints["sources"] = ["src_" + "2" * 20]
    elif value == "minimum_confidence":
        constraints["min_confidence"] = 0.75
    elif value == "evidence_roles":
        constraints["evidence_roles"] = ["support", "qualification"]
    elif value == "version_policy":
        constraints["object_version_policy"] = "current"
    elif value == "temporal_as_of":
        constraints["valid_at"] = "2025-01-01T00:00:00+00:00"
    else:  # pragma: no cover - closed test vocabulary
        raise AssertionError(value)


def _apply_evidence_policy(request: dict[str, Any], value: str) -> None:
    if value in {
        "direct_source_only",
        "direct_plus_synthesis",
        "inference_allowed_labeled",
    }:
        request["evidence_policy"] = value
    else:
        request["evidence_policy"] = {
            "mode": "direct_plus_synthesis",
            value: True,
        }


def request_for_case(case: dict[str, str]) -> dict[str, Any]:
    request: dict[str, Any] = {"intent": case["intent"]}
    _apply_subject(request, case["subject_family"])
    _apply_constraint(request, case["constraint_family"])
    _apply_evidence_policy(request, case["evidence_policy"])
    request["graph_policy"] = case["graph_policy"]
    request["output"] = case["output_form"]
    return request


class _TagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: set[str] = set()
        self.attributes: set[str] = set()

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.tags.add(tag)
        self.attributes.update(name for name, _ in attrs)

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)


class GeneratedCoverageTests(unittest.TestCase):
    def test_fixed_seed_covering_array_has_every_value_and_pair(self) -> None:
        first = pairwise_cases(QUERY_DIMENSIONS)
        second = pairwise_cases(QUERY_DIMENSIONS)
        self.assertEqual(first, second)
        self.assertLess(len(first), 2_000)
        for name, values in QUERY_DIMENSIONS.items():
            self.assertEqual({row[name] for row in first}, set(values))
        self.assertEqual(
            covered_pairs(first, QUERY_DIMENSIONS),
            expected_pairs(QUERY_DIMENSIONS),
        )

    def test_every_pairwise_query_case_routes_deterministically(self) -> None:
        allowed_status = {
            "planned",
            "fallback",
            "abstained",
            "clarification",
        }
        for index, case in enumerate(pairwise_cases(QUERY_DIMENSIONS)):
            request = request_for_case(case)
            first = route_strategy_query(request)
            second = route_strategy_query(request)
            with self.subTest(index=index, case=case):
                self.assertEqual(first, second)
                self.assertIn(first["status"], allowed_status)
                self.assertEqual(first["classifier_calls"], 0)

    def test_high_risk_comparison_temporal_thinker(self) -> None:
        request = {
            "intents": [
                "comparison",
                "temporal_version_evolution",
                "source_thinker_position",
            ],
            "object_ids": [OBJECT_A, OBJECT_B],
            "thinker_ids": [THINKER_A],
            "constraints": {"valid_at": "2025-01-01T00:00:00+00:00"},
        }
        routed = route_strategy_query(request)
        self.assertEqual(routed["status"], "planned")
        self.assertEqual(set(routed["intents"]), set(request["intents"]))
        self.assertEqual(
            routed["plan"]["constraints"]["valid_at"],
            "2025-01-01T00:00:00+00:00",
        )

    def test_high_risk_graph_path_direct_evidence_ontology_expansion(self) -> None:
        request = {
            "intents": [
                "relationship_path",
                "evidence_quotation",
                "hierarchy_concept_navigation",
            ],
            "node_ids": [TERM_A],
            "evidence_policy": {
                "mode": "direct_source_only",
                "citation_excerpt_required": True,
            },
            "graph_policy": {"mode": "ontology_expansion", "max_hops": 2},
            "constraints": {
                "relations": ["ontology.broader_than"],
                "require_evidence": True,
            },
        }
        routed = route_strategy_query(request)
        self.assertEqual(routed["status"], "planned")
        self.assertTrue(routed["plan"]["constraints"]["require_evidence"])
        operations = {
            operation["op"] for operation in routed["plan"]["operations"]
        }
        self.assertTrue({"expand_path", "expand_ontology", "get_evidence"} <= operations)

    def test_high_risk_applicability_failure_condition_confidence(self) -> None:
        routed = route_strategy_query(
            {
                "intents": [
                    "applicability_context",
                    "limitation_failure_condition",
                ],
                "object_ids": [OBJECT_A],
                "constraints": {"min_confidence": 0.8},
            }
        )
        self.assertEqual(routed["status"], "planned")
        self.assertEqual(routed["plan"]["constraints"]["min_confidence"], 0.8)
        self.assertEqual(
            set(routed["intents"]),
            {"applicability_context", "limitation_failure_condition"},
        )

    def test_high_risk_multi_intent_subjects_exclusion(self) -> None:
        routed = route_strategy_query(
            {
                "intents": [
                    "evidence_quotation",
                    "limitation_failure_condition",
                ],
                "object_ids": [OBJECT_A, OBJECT_B],
                "exclude_node_ids": [OBJECT_C],
            }
        )
        self.assertEqual(routed["status"], "planned")
        operations = routed["plan"]["operations"]
        exclusions = [
            operation
            for operation in operations
            if operation["op"] == "exclude_results"
        ]
        self.assertEqual(len(exclusions), 2)

    def test_high_risk_dom_inline_formatting_exact_excerpt_source_fragment(self) -> None:
        document = build_semantic_document(
            "Inline evidence",
            HtmlNode(
                "p",
                {"id": "decision"},
                (
                    text_node("Start "),
                    HtmlNode("strong", {}, (text_node("with evidence"),)),
                    text_node(" before "),
                    HtmlNode("em", {}, (text_node("scaling"),)),
                    text_node("."),
                ),
            ),
        )
        excerpt = "with evidence before scaling"
        start = document.canonical_text.index(excerpt)
        locator = resolve_evidence(document, start, start + len(excerpt))
        self.assertEqual(locator.exact_excerpt, excerpt)
        self.assertEqual(
            document.canonical_text[locator.global_start : locator.global_end],
            excerpt,
        )
        self.assertEqual(locator.element_id, "decision")
        self.assertEqual(locator.end_element_id, "decision")
        self.assertIn(
            f"#{locator.element_id}",
            f"sources/revision.html#{locator.element_id}",
        )

    def test_generated_semantic_document_exercises_every_allowed_tag_and_attribute(
        self,
    ) -> None:
        asset_bytes = b"\x89PNG\r\ncoverage"
        asset_sha256 = hashlib.sha256(asset_bytes).hexdigest()
        inline = HtmlNode(
            "p",
            {
                "id": "inline",
                "title": "Inline",
                "lang": "en",
                "data-start": "1",
                "data-end": "2",
                "data-speaker": "Ada",
            },
            (
                text_node("Text "),
                HtmlNode("strong", {"id": "strong"}, (text_node("strong"),)),
                HtmlNode("em", {"id": "em"}, (text_node("em"),)),
                HtmlNode("sup", {"id": "sup"}, (text_node("sup"),)),
                HtmlNode("sub", {"id": "sub"}, (text_node("sub"),)),
                HtmlNode(
                    "a",
                    {
                        "id": "link",
                        "href": "https://example.com/reference",
                        "title": "Reference",
                    },
                    (text_node("link"),),
                ),
                HtmlNode(
                    "time",
                    {
                        "id": "time",
                        "datetime": "2025-01-01",
                        "data-start": "1",
                        "data-end": "2",
                        "data-speaker": "Ada",
                    },
                    (text_node("time"),),
                ),
                HtmlNode("code", {"id": "inline-code"}, (text_node("code"),)),
                HtmlNode("br", {}, ()),
                text_node("tail"),
            ),
        )
        document = build_semantic_document(
            "Generated coverage",
            (
                HtmlNode(
                    "header",
                    {"id": "header"},
                    (HtmlNode("h1", {"id": "h1"}, (text_node("H1"),)),),
                ),
                HtmlNode(
                    "main",
                    {"id": "main"},
                    (
                        HtmlNode(
                            "section",
                            {"id": "section"},
                            (
                                HtmlNode("h2", {"id": "h2"}, (text_node("H2"),)),
                                HtmlNode("h3", {"id": "h3"}, (text_node("H3"),)),
                                HtmlNode("h4", {"id": "h4"}, (text_node("H4"),)),
                                HtmlNode("h5", {"id": "h5"}, (text_node("H5"),)),
                                HtmlNode("h6", {"id": "h6"}, (text_node("H6"),)),
                                inline,
                                HtmlNode("hr", {"id": "rule"}, ()),
                                HtmlNode(
                                    "blockquote",
                                    {
                                        "id": "quote",
                                        "cite": "https://example.com/source",
                                    },
                                    (text_node("Quote"),),
                                ),
                                HtmlNode(
                                    "ol",
                                    {"id": "ordered", "start": "3"},
                                    (
                                        HtmlNode(
                                            "li",
                                            {"id": "ordered-item"},
                                            (text_node("Ordered"),),
                                        ),
                                    ),
                                ),
                                HtmlNode(
                                    "dl",
                                    {"id": "definitions"},
                                    (
                                        HtmlNode(
                                            "dt",
                                            {"id": "term"},
                                            (text_node("Term"),),
                                        ),
                                        HtmlNode(
                                            "dd",
                                            {"id": "definition"},
                                            (text_node("Definition"),),
                                        ),
                                    ),
                                ),
                                HtmlNode(
                                    "table",
                                    {"id": "table"},
                                    (
                                        HtmlNode(
                                            "caption",
                                            {"id": "caption"},
                                            (text_node("Table"),),
                                        ),
                                        HtmlNode(
                                            "thead",
                                            {"id": "thead"},
                                            (
                                                HtmlNode(
                                                    "tr",
                                                    {"id": "head-row"},
                                                    (
                                                        HtmlNode(
                                                            "th",
                                                            {
                                                                "id": "head-cell",
                                                                "scope": "col",
                                                                "rowspan": "1",
                                                                "colspan": "1",
                                                            },
                                                            (text_node("Head"),),
                                                        ),
                                                    ),
                                                ),
                                            ),
                                        ),
                                        HtmlNode(
                                            "tbody",
                                            {"id": "tbody"},
                                            (
                                                HtmlNode(
                                                    "tr",
                                                    {"id": "body-row"},
                                                    (
                                                        HtmlNode(
                                                            "td",
                                                            {
                                                                "id": "body-cell",
                                                                "rowspan": "1",
                                                                "colspan": "1",
                                                            },
                                                            (text_node("Cell"),),
                                                        ),
                                                    ),
                                                ),
                                            ),
                                        ),
                                    ),
                                ),
                                HtmlNode(
                                    "figure",
                                    {"id": "figure"},
                                    (
                                        HtmlNode(
                                            "img",
                                            {
                                                "id": "image",
                                                "src": "assets/map.png",
                                                "alt": "Map",
                                                "title": "Map title",
                                            },
                                            (),
                                        ),
                                        HtmlNode(
                                            "figcaption",
                                            {"id": "figure-caption"},
                                            (text_node("Figure"),),
                                        ),
                                    ),
                                ),
                                HtmlNode(
                                    "pre",
                                    {"id": "pre"},
                                    (
                                        HtmlNode(
                                            "code",
                                            {"id": "block-code"},
                                            (text_node("code block"),),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
                HtmlNode(
                    "nav",
                    {"id": "nav"},
                    (
                        HtmlNode(
                            "ul",
                            {"id": "unordered"},
                            (
                                HtmlNode(
                                    "li",
                                    {"id": "unordered-item"},
                                    (text_node("Navigation"),),
                                ),
                            ),
                        ),
                    ),
                ),
                HtmlNode(
                    "aside",
                    {"id": "aside"},
                    (HtmlNode("p", {"id": "aside-text"}, (text_node("Aside"),)),),
                ),
            ),
            metadata={"creator": "Ada"},
            registered_assets={"assets/map.png": asset_sha256},
            asset_hashes={"assets/map.png": asset_sha256},
        )
        parsed = parse_semantic_html(
            document.canonical_document,
            registered_assets={"assets/map.png": asset_sha256},
            asset_hashes={"assets/map.png": asset_sha256},
        )
        self.assertEqual(parsed.canonical_document, document.canonical_document)
        collector = _TagCollector()
        collector.feed(document.canonical_document)
        collector.close()
        self.assertEqual(collector.tags, set(ALLOWED_TAGS))
        self.assertEqual(collector.attributes, set(ALLOWED_ATTRIBUTES))
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", document.canonical_document, re.I))


if __name__ == "__main__":
    unittest.main()
