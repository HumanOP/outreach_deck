from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from strategy_relation_derivation import (  # noqa: E402
    canonical_derivation_json,
    derive_relation_views,
)
from strategy_relation_semantics import (  # noqa: E402
    ORDERED_RELATION_PAIR_MATRIX,
    PAIR_DERIVE,
    PAIR_PATH_ONLY,
    RELATION_REGISTRY,
)


def edge(
    relationship_id: str,
    stored_name: str,
    source_id: str,
    target_id: str,
    *,
    family: str = "ontology",
    confidence: float = 0.9,
    release_id: str = "release_1",
    evidence: bool = True,
    **overrides,
):
    domains = {
        "ontology": ("ontology_term_version", "ontology_term_version"),
        "object": ("object_version", "object_version"),
        "object_ontology_mapping": (
            "object_version",
            "ontology_term_version",
        ),
    }
    source_domain, target_domain = domains[family]
    value = {
        "relationship_id": relationship_id,
        "family": family,
        "stored_name": stored_name,
        "source_id": source_id,
        "target_id": target_id,
        "source_domain": source_domain,
        "target_domain": target_domain,
        "confidence": confidence,
        "evidence_ids": [f"evidence_{relationship_id}"] if evidence else [],
    }
    if family == "ontology":
        value["source_release_id"] = release_id
        value["target_release_id"] = release_id
    elif family == "object_ontology_mapping":
        value["target_release_id"] = release_id
    value.update(overrides)
    return value


def results_of(response, kind=None, derivation_kind=None):
    return [
        result
        for result in response["results"]
        if (kind is None or result["result_kind"] == kind)
        and (
            derivation_kind is None
            or result["derivation_kind"] == derivation_kind
        )
    ]


def issues_of(response):
    return response["validation"]["issues"]


class StrategyRelationDerivationTests(unittest.TestCase):
    def test_every_registered_relation_has_declared_forward_and_reverse_views(
        self,
    ) -> None:
        for index, relation in enumerate(RELATION_REGISTRY.values()):
            with self.subTest(relation=relation.qualified_name):
                source_id = f"source_{index}"
                target_id = f"target_{index}"
                snapshot = [
                    edge(
                        f"edge_{index}",
                        relation.stored_name,
                        source_id,
                        target_id,
                        family=relation.family,
                    )
                ]
                forward = derive_relation_views(
                    snapshot,
                    directions=("forward",),
                    source_ids=(source_id,),
                    max_hops=1,
                )
                self.assertEqual(len(forward["results"]), 1)
                direct = forward["results"][0]
                self.assertEqual(direct["result_kind"], "direct")
                self.assertEqual(direct["derivation_kind"], "direct")
                self.assertEqual(direct["relation_family"], relation.family)
                self.assertEqual(direct["relation"], relation.stored_name)
                self.assertEqual(
                    (direct["source_id"], direct["target_id"]),
                    (source_id, target_id),
                )

                reverse = derive_relation_views(
                    snapshot,
                    directions=("reverse",),
                    source_ids=(target_id,),
                    max_hops=1,
                )
                if relation.inverse_view_name is None:
                    self.assertEqual(reverse["results"], [])
                    continue
                self.assertEqual(len(reverse["results"]), 1)
                inverse = reverse["results"][0]
                self.assertEqual(inverse["result_kind"], "derived")
                self.assertEqual(
                    inverse["derivation_kind"],
                    "symmetric" if relation.symmetric else "inverse",
                )
                self.assertEqual(inverse["relation_family"], relation.family)
                self.assertEqual(inverse["relation"], relation.inverse_view_name)
                self.assertEqual(
                    (inverse["source_id"], inverse["target_id"]),
                    (target_id, source_id),
                )

    def test_inverse_symmetric_and_direct_views_remain_distinct(self) -> None:
        response = derive_relation_views(
            [
                edge("edge_broad", "broader_than", "term_a", "term_b"),
                edge(
                    "edge_conflict",
                    "contradicts",
                    "obj_a",
                    "obj_b",
                    family="object",
                ),
            ],
            max_hops=1,
        )
        direct = results_of(response, "direct")
        derived = results_of(response, "derived")
        self.assertEqual(len(direct), 2)
        inverse = next(
            result for result in derived if result["derivation_kind"] == "inverse"
        )
        self.assertEqual(
            (inverse["source_id"], inverse["target_id"], inverse["relation"]),
            ("term_b", "term_a", "narrower_than"),
        )
        symmetric = next(
            result for result in derived if result["derivation_kind"] == "symmetric"
        )
        self.assertEqual(
            (symmetric["source_id"], symmetric["target_id"]),
            ("obj_b", "obj_a"),
        )
        for result in response["results"]:
            self.assertTrue(result["rule_id"])
            self.assertTrue(result["supporting_relationship_ids"])
            self.assertEqual(result["path_length"], 1)
            self.assertEqual(
                result["confidence_policy"], "minimum_supporting_edge"
            )

    def test_two_and_max_hop_hierarchy_paths_use_minimum_confidence(self) -> None:
        snapshot = [
            edge("edge_ab", "broader_than", "a", "b", confidence=0.9),
            edge("edge_bc", "broader_than", "b", "c", confidence=0.7),
            edge("edge_cd", "broader_than", "c", "d", confidence=0.8),
        ]
        response = derive_relation_views(
            snapshot,
            directions=("forward",),
            source_ids=("a",),
            max_hops=3,
        )
        paths = results_of(response, "derived", "hierarchy_path")
        by_target = {result["target_id"]: result for result in paths}
        self.assertEqual(by_target["c"]["path_length"], 2)
        self.assertEqual(by_target["c"]["confidence"], 0.7)
        self.assertEqual(by_target["d"]["path_length"], 3)
        self.assertEqual(
            by_target["d"]["supporting_relationship_ids"],
            ["edge_ab", "edge_bc", "edge_cd"],
        )
        bounded = derive_relation_views(
            snapshot,
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
        )
        self.assertNotIn(
            "d",
            {
                result["target_id"]
                for result in results_of(
                    bounded, "derived", "hierarchy_path"
                )
            },
        )

    def test_diamond_polyhierarchy_preserves_unique_paths_and_deduplicates_input(self) -> None:
        edge_ab = edge("edge_ab", "broader_than", "a", "b")
        snapshot = [
            edge_ab,
            dict(edge_ab),
            edge("edge_ac", "broader_than", "a", "c"),
            edge("edge_bd", "broader_than", "b", "d"),
            edge("edge_cd", "broader_than", "c", "d"),
        ]
        response = derive_relation_views(
            snapshot,
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
        )
        routes = [
            result["path_relationship_ids"]
            for result in results_of(response, "derived", "hierarchy_path")
            if result["target_id"] == "d"
        ]
        self.assertEqual(routes, [["edge_ab", "edge_bd"], ["edge_ac", "edge_cd"]])
        self.assertEqual(response["eligible_edge_count"], 4)

    def test_direct_and_derived_routes_to_same_target_both_survive(self) -> None:
        response = derive_relation_views(
            [
                edge("edge_ac", "broader_than", "a", "c"),
                edge("edge_ab", "broader_than", "a", "b"),
                edge("edge_bc", "broader_than", "b", "c"),
            ],
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
        )
        same_pair = [
            result
            for result in response["results"]
            if result["source_id"] == "a" and result["target_id"] == "c"
        ]
        self.assertEqual(
            [result["result_kind"] for result in same_pair],
            ["direct", "derived"],
        )
        self.assertEqual(
            [result["path_length"] for result in same_pair],
            [1, 2],
        )

    def test_cycles_are_bounded_by_per_path_visited_protection(self) -> None:
        response = derive_relation_views(
            [
                edge("edge_ab", "broader_than", "a", "b"),
                edge("edge_bc", "broader_than", "b", "c"),
                edge("edge_ca", "broader_than", "c", "a"),
            ],
            directions=("forward",),
            source_ids=("a",),
            max_hops=8,
        )
        self.assertTrue(
            any(
                issue["code"] == "RELATION_HIERARCHY_CYCLE"
                for issue in issues_of(response)
            )
        )
        self.assertTrue(
            all(len(result["path_node_ids"]) == len(set(result["path_node_ids"]))
                for result in response["results"])
        )
        self.assertTrue(
            all(result["path_length"] <= 8 for result in response["results"])
        )

    def test_release_retirement_version_and_evidence_boundaries_fail_closed(self) -> None:
        response = derive_relation_views(
            [
                edge(
                    "edge_release",
                    "broader_than",
                    "a",
                    "b",
                    target_release_id="release_2",
                ),
                edge(
                    "edge_retired",
                    "broader_than",
                    "b",
                    "c",
                    retired_at="2026-01-01T00:00:00Z",
                ),
                edge(
                    "edge_missing_evidence",
                    "broader_than",
                    "c",
                    "d",
                    evidence=False,
                ),
                edge("edge_outside", "broader_than", "d", "e"),
            ],
            release_id="release_1",
            version_allowlist=("a", "b", "c", "d"),
        )
        codes = {issue["code"] for issue in issues_of(response)}
        self.assertIn("RELATION_RELEASE_INVALID", codes)
        self.assertIn("RELATION_RETIRED_ENDPOINT", codes)
        self.assertIn("RELATION_EVIDENCE_INVALID", codes)
        self.assertIn("CONTRACT_VALUE_INVALID", codes)
        self.assertEqual(response["eligible_edge_count"], 0)
        self.assertEqual(response["status"], "abstained")
        system_supported = derive_relation_views(
            [
                edge(
                    "edge_system",
                    "broader_than",
                    "a",
                    "b",
                    evidence=False,
                    system_derived_source_ids=["rule_seed_1"],
                )
            ],
            directions=("forward",),
            max_hops=1,
        )
        self.assertEqual(system_supported["eligible_edge_count"], 1)
        self.assertEqual(
            system_supported["results"][0][
                "supporting_system_derived_source_ids"
            ],
            ["rule_seed_1"],
        )

    def test_neighbor_node_and_path_caps_use_stable_tie_order(self) -> None:
        snapshot = [
            edge("edge_ad", "broader_than", "a", "d"),
            edge("edge_ab", "broader_than", "a", "b"),
            edge("edge_ac", "broader_than", "a", "c"),
            edge("edge_bz", "broader_than", "b", "z"),
            edge("edge_cz", "broader_than", "c", "z"),
        ]
        response = derive_relation_views(
            snapshot,
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
            max_nodes=4,
            max_neighbors=2,
            max_paths=1,
        )
        rules = {issue["rule_id"] for issue in issues_of(response)}
        self.assertIn("relation.derivation.neighbor_cap", rules)
        self.assertIn("relation.derivation.path_cap", rules)
        first_path = results_of(response, "derived", "hierarchy_path")[0]
        self.assertEqual(first_path["path_relationship_ids"], ["edge_ab", "edge_bz"])
        node_bounded = derive_relation_views(
            snapshot,
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
            max_nodes=3,
            max_neighbors=3,
        )
        self.assertTrue(
            any(
                issue["rule_id"] == "relation.derivation.node_cap"
                for issue in issues_of(node_bounded)
            )
        )

    def test_neighbor_node_and_path_caps_cover_below_at_and_above_boundaries(
        self,
    ) -> None:
        neighbor_snapshot = [
            edge("edge_ab", "broader_than", "a", "b"),
            edge("edge_ac", "broader_than", "a", "c"),
            edge("edge_ad", "broader_than", "a", "d"),
            edge("edge_bx", "broader_than", "b", "x"),
            edge("edge_cy", "broader_than", "c", "y"),
            edge("edge_dz", "broader_than", "d", "z"),
        ]
        neighbor_results = {}
        for label, limit, expect_cap in (
            ("below", 4, False),
            ("at", 3, False),
            ("above", 2, True),
        ):
            with self.subTest(boundary="max_neighbors", case=label):
                response = derive_relation_views(
                    neighbor_snapshot,
                    directions=("forward",),
                    source_ids=("a",),
                    max_hops=2,
                    max_nodes=20,
                    max_neighbors=limit,
                    max_paths=20,
                )
                rules = {issue["rule_id"] for issue in issues_of(response)}
                self.assertEqual(
                    "relation.derivation.neighbor_cap" in rules,
                    expect_cap,
                )
                neighbor_results[label] = [
                    result["path_relationship_ids"]
                    for result in results_of(response, "derived", "hierarchy_path")
                ]
        self.assertEqual(neighbor_results["below"], neighbor_results["at"])
        self.assertEqual(
            neighbor_results["above"],
            [["edge_ab", "edge_bx"], ["edge_ac", "edge_cy"]],
        )

        node_snapshot = [
            edge("edge_ab", "broader_than", "a", "b"),
            edge("edge_bc", "broader_than", "b", "c"),
        ]
        node_results = {}
        for label, limit, expect_cap in (
            ("below", 4, False),
            ("at", 3, False),
            ("above", 2, True),
        ):
            with self.subTest(boundary="max_nodes", case=label):
                response = derive_relation_views(
                    node_snapshot,
                    directions=("forward",),
                    source_ids=("a",),
                    max_hops=2,
                    max_nodes=limit,
                    max_neighbors=4,
                    max_paths=4,
                )
                rules = {issue["rule_id"] for issue in issues_of(response)}
                self.assertEqual(
                    "relation.derivation.node_cap" in rules,
                    expect_cap,
                )
                node_results[label] = [
                    result["path_relationship_ids"]
                    for result in results_of(response, "derived", "hierarchy_path")
                ]
        self.assertEqual(node_results["below"], node_results["at"])
        self.assertEqual(node_results["above"], [])

        path_snapshot = [
            edge("edge_ab", "broader_than", "a", "b"),
            edge("edge_ac", "broader_than", "a", "c"),
            edge("edge_ad", "broader_than", "a", "d"),
            edge("edge_bz", "broader_than", "b", "z"),
            edge("edge_cz", "broader_than", "c", "z"),
            edge("edge_dz", "broader_than", "d", "z"),
        ]
        path_results = {}
        for label, limit, expect_cap in (
            ("below", 4, False),
            ("at", 3, False),
            ("above", 2, True),
        ):
            with self.subTest(boundary="max_paths", case=label):
                response = derive_relation_views(
                    path_snapshot,
                    directions=("forward",),
                    source_ids=("a",),
                    max_hops=2,
                    max_nodes=20,
                    max_neighbors=10,
                    max_paths=limit,
                )
                rules = {issue["rule_id"] for issue in issues_of(response)}
                self.assertEqual(
                    "relation.derivation.path_cap" in rules,
                    expect_cap,
                )
                path_results[label] = [
                    result["path_relationship_ids"]
                    for result in results_of(response, "derived", "hierarchy_path")
                ]
        self.assertEqual(path_results["below"], path_results["at"])
        self.assertEqual(
            path_results["above"],
            [["edge_ab", "edge_bz"], ["edge_ac", "edge_cz"]],
        )

    def test_homogeneous_and_mixed_path_only_rules_never_invent_predicates(self) -> None:
        homogeneous = derive_relation_views(
            [
                edge(
                    "edge_ab",
                    "prerequisite_for",
                    "a",
                    "b",
                ),
                edge(
                    "edge_bc",
                    "prerequisite_for",
                    "b",
                    "c",
                ),
            ],
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
        )
        path = results_of(homogeneous, "path_only")[0]
        self.assertIsNone(path["relation"])
        self.assertIsNone(path["derived_relation"])
        self.assertEqual(path["derivation_kind"], "reachability")

        mixed = derive_relation_views(
            [
                edge(
                    "edge_map",
                    "solves",
                    "object",
                    "term_b",
                    family="object_ontology_mapping",
                ),
                edge("edge_bc", "broader_than", "term_b", "term_c"),
            ],
            directions=("forward",),
            source_ids=("object",),
            max_hops=2,
        )
        expanded = results_of(mixed, "path_only")[0]
        self.assertEqual(
            expanded["path_relationship_ids"], ["edge_map", "edge_bc"]
        )
        self.assertIsNone(expanded["derived_relation"])
        self.assertIn("bounded_expansion", expanded["rule_id"])

    def test_unsupported_composition_abstains_without_invented_path(self) -> None:
        response = derive_relation_views(
            [
                edge("edge_ab", "broader_than", "a", "b"),
                edge("edge_bc", "related_to", "b", "c"),
            ],
            directions=("forward",),
            source_ids=("a",),
            max_hops=2,
        )
        self.assertFalse(results_of(response, "path_only"))
        self.assertFalse(results_of(response, "derived", "hierarchy_path"))
        self.assertTrue(
            any(
                issue["code"] == "RELATION_TYPE_UNSUPPORTED"
                for issue in issues_of(response)
            )
        )

    def test_allowlists_and_directions_are_enforced(self) -> None:
        response = derive_relation_views(
            [edge("edge_ab", "broader_than", "a", "b")],
            directions=("reverse",),
            relation_allowlist=("ontology.narrower_than",),
            max_hops=1,
        )
        self.assertEqual(len(response["results"]), 1)
        result = response["results"][0]
        self.assertEqual(result["derivation_kind"], "inverse")
        self.assertEqual(result["relation"], "narrower_than")
        self.assertEqual((result["source_id"], result["target_id"]), ("b", "a"))
        public_inverse = derive_relation_views(
            [
                edge(
                    "edge_example",
                    "example_of",
                    "example",
                    "framework",
                    family="object",
                )
            ],
            directions=("reverse",),
            relation_allowlist=("object.has_example",),
            max_hops=1,
        )
        self.assertEqual(len(public_inverse["results"]), 1)
        self.assertEqual(public_inverse["results"][0]["relation"], "has_example")

    def test_reverse_public_inverse_paths_reuse_canonical_pair_semantics(self) -> None:
        cases = (
            (
                "object",
                "supersedes",
                "object.superseded_by",
                "object.supersedes.reachability",
            ),
            (
                "ontology",
                "prerequisite_for",
                "ontology.has_prerequisite",
                "ontology.prerequisite_for.reachability",
            ),
        )
        for family, stored_name, public_inverse, expected_rule_id in cases:
            with self.subTest(public_inverse=public_inverse):
                response = derive_relation_views(
                    [
                        edge(
                            "edge_ab",
                            stored_name,
                            "a",
                            "b",
                            family=family,
                        ),
                        edge(
                            "edge_bc",
                            stored_name,
                            "b",
                            "c",
                            family=family,
                        ),
                    ],
                    directions=("reverse",),
                    relation_allowlist=(public_inverse,),
                    source_ids=("c",),
                    max_hops=2,
                )
                paths = results_of(response, "path_only")
                self.assertEqual(len(paths), 1)
                path = paths[0]
                self.assertEqual((path["source_id"], path["target_id"]), ("c", "a"))
                self.assertEqual(
                    path["path_relationship_ids"],
                    ["edge_bc", "edge_ab"],
                )
                self.assertEqual(path["rule_id"], expected_rule_id)
                self.assertIsNone(path["relation"])
                self.assertIsNone(path["derived_relation"])

    def test_invalid_constraints_return_structured_abstention(self) -> None:
        response = derive_relation_views([], max_hops=0)
        self.assertEqual(response["status"], "abstained")
        self.assertEqual(response["results"], [])
        self.assertEqual(
            issues_of(response)[0]["code"],
            "CONTRACT_VALUE_INVALID",
        )
        unknown = derive_relation_views(
            [],
            relation_allowlist=("ontology.imaginary",),
        )
        self.assertEqual(unknown["status"], "abstained")

    def test_output_is_byte_stable_under_input_permutation(self) -> None:
        first_edge = edge("edge_ab", "broader_than", "a", "b")
        second_edge = edge("edge_bc", "broader_than", "b", "c")
        first = derive_relation_views(
            [first_edge, second_edge],
            source_ids=("a",),
            max_hops=2,
        )
        second = derive_relation_views(
            [second_edge, first_edge],
            source_ids=("a",),
            max_hops=2,
        )
        self.assertEqual(
            canonical_derivation_json(first),
            canonical_derivation_json(second),
        )
        self.assertEqual(
            json.loads(canonical_derivation_json(first)),
            first,
        )

    def test_derivation_is_read_only_against_an_unrelated_database(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE canonical_relationships(id TEXT PRIMARY KEY, value TEXT)"
        )
        connection.execute(
            "INSERT INTO canonical_relationships VALUES ('edge_1', 'unchanged')"
        )
        connection.commit()
        before_dump = "\n".join(connection.iterdump())
        before_changes = connection.total_changes

        derive_relation_views(
            [edge("edge_ab", "broader_than", "a", "b")],
            max_hops=1,
        )

        self.assertEqual("\n".join(connection.iterdump()), before_dump)
        self.assertEqual(connection.total_changes, before_changes)
        connection.close()

    def test_every_ordered_registry_pair_executes_without_fallback(self) -> None:
        def registered_edge(identifier, relation, source_id, target_id):
            value = {
                "relationship_id": identifier,
                "family": relation.family,
                "stored_name": relation.stored_name,
                "source_id": source_id,
                "target_id": target_id,
                "source_domain": relation.source_domain,
                "target_domain": relation.target_domain,
                "confidence": 0.8,
                "evidence_ids": [f"evidence_{identifier}"],
            }
            if relation.source_domain == "ontology_term_version":
                value["source_release_id"] = "release_1"
            if relation.target_domain == "ontology_term_version":
                value["target_release_id"] = "release_1"
            return value

        executed = 0
        for (left_key, right_key), outcome in ORDERED_RELATION_PAIR_MATRIX.items():
            left = RELATION_REGISTRY[left_key]
            right = RELATION_REGISTRY[right_key]
            response = derive_relation_views(
                [
                    registered_edge("edge_left", left, "node_0", "node_1"),
                    registered_edge("edge_right", right, "node_1", "node_2"),
                ],
                directions=("forward",),
                source_ids=("node_0",),
                max_hops=2,
            )
            two_hop = [
                result
                for result in response["results"]
                if result["path_length"] == 2
            ]
            if outcome.outcome == PAIR_DERIVE:
                self.assertTrue(
                    any(result["result_kind"] == "derived" for result in two_hop),
                    (left_key, right_key),
                )
            elif outcome.outcome == PAIR_PATH_ONLY:
                self.assertTrue(
                    any(result["result_kind"] == "path_only" for result in two_hop),
                    (left_key, right_key),
                )
            else:
                self.assertEqual(two_hop, [], (left_key, right_key))
            canonical_derivation_json(response)
            executed += 1
        self.assertEqual(executed, len(RELATION_REGISTRY) ** 2)
        self.assertEqual(executed, 361)

    def test_canonical_json_is_stable_across_python_hash_seeds(self) -> None:
        snapshot = [
            edge("edge_ab", "broader_than", "a", "b"),
            edge("edge_ac", "broader_than", "a", "c"),
            edge("edge_bd", "broader_than", "b", "d"),
            edge("edge_cd", "broader_than", "c", "d"),
        ]
        program = (
            "import json;"
            "from strategy_relation_derivation import "
            "derive_relation_views,canonical_derivation_json;"
            f"snapshot=json.loads({json.dumps(json.dumps(snapshot))});"
            "print(canonical_derivation_json("
            "derive_relation_views(snapshot,source_ids=('a',),max_hops=2)))"
        )
        outputs = []
        for seed in ("1", "987654"):
            completed = subprocess.run(
                [sys.executable, "-c", program],
                text=True,
                capture_output=True,
                check=False,
                env={
                    **os.environ,
                    "PYTHONHASHSEED": seed,
                    "PYTHONPATH": str(PLUGIN_ROOT / "scripts"),
                    "PYTHONPYCACHEPREFIX": "/tmp/strategy-pyc",
                },
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            outputs.append(completed.stdout)
        self.assertEqual(outputs[0], outputs[1])


if __name__ == "__main__":
    unittest.main()
