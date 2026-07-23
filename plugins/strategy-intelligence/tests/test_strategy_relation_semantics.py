from __future__ import annotations

import re
import sys
import unittest
from dataclasses import fields
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from strategy_contracts import CLAIM_TYPES, VALIDATION_ISSUE_CODES  # noqa: E402
from strategy_library import (  # noqa: E402
    OBJECT_RELATIONSHIP_TYPES as LIBRARY_OBJECT_RELATIONSHIP_TYPES,
)
from strategy_ontology import (  # noqa: E402
    OBJECT_MAPPING_TYPES as ONTOLOGY_OBJECT_MAPPING_TYPES,
    ONTOLOGY_RELATIONSHIP_TYPES as RUNTIME_ONTOLOGY_RELATIONSHIP_TYPES,
)
from strategy_proposals import (  # noqa: E402
    OBJECT_MAPPING_TYPES as PROPOSAL_OBJECT_MAPPING_TYPES,
    OBJECT_RELATIONSHIP_TYPES as PROPOSAL_OBJECT_RELATIONSHIP_TYPES,
)
from strategy_schema import SCHEMA_SQL  # noqa: E402
from strategy_relation_semantics import (  # noqa: E402
    HOMOGENEOUS_DERIVATION,
    OBJECT_FAMILY,
    OBJECT_MAPPING_TYPES,
    OBJECT_ONTOLOGY_MAPPING_FAMILY,
    OBJECT_RELATIONSHIP_TYPES,
    ONTOLOGY_FAMILY,
    ONTOLOGY_RELATIONSHIP_TYPES,
    ORDERED_RELATION_PAIR_MATRIX,
    PAIR_DERIVE,
    PAIR_INCOMPATIBLE,
    PAIR_OUTCOMES,
    PAIR_PATH_ONLY,
    PAIR_UNSUPPORTED,
    RELATION_FAMILIES,
    RELATION_REGISTRY,
    RelationSemantics,
    get_pair_outcome,
    get_relation,
    predicates_conflict,
    qualify_relation,
    validate_stored_relation_assertion,
)


EXPECTED_FIELDS = {
    "family",
    "stored_name",
    "human_definition",
    "source_domain",
    "target_domain",
    "canonical_direction",
    "inverse_view_name",
    "symmetric",
    "logical_transitive",
    "query_reachable",
    "self_link_policy",
    "same_release_policy",
    "evidence_required",
    "allowed_claim_types",
    "conflicts",
    "composition_policy",
    "retirement_version_policy",
}


def schema_check_values(table: str, column: str) -> set[str]:
    table_match = re.search(
        rf"CREATE TABLE {re.escape(table)} \(.*?\n\);",
        SCHEMA_SQL,
        flags=re.DOTALL,
    )
    if table_match is None:
        raise AssertionError(f"schema table not found: {table}")
    check_match = re.search(
        rf"{re.escape(column)} TEXT NOT NULL CHECK \(\s*"
        rf"{re.escape(column)} IN \((.*?)\)\s*\)",
        table_match.group(0),
        flags=re.DOTALL,
    )
    if check_match is None:
        raise AssertionError(f"schema check not found: {table}.{column}")
    return set(re.findall(r"'([^']+)'", check_match.group(1)))


class RelationRegistryTests(unittest.TestCase):
    def test_registry_covers_all_three_families_and_current_names(self) -> None:
        self.assertEqual(
            RELATION_FAMILIES,
            {OBJECT_FAMILY, ONTOLOGY_FAMILY, OBJECT_ONTOLOGY_MAPPING_FAMILY},
        )
        self.assertEqual(len(RELATION_REGISTRY), 19)
        by_family = {
            family: {
                entry.stored_name
                for entry in RELATION_REGISTRY.values()
                if entry.family == family
            }
            for family in RELATION_FAMILIES
        }
        self.assertEqual(
            {family: len(names) for family, names in by_family.items()},
            {
                OBJECT_FAMILY: 7,
                ONTOLOGY_FAMILY: 5,
                OBJECT_ONTOLOGY_MAPPING_FAMILY: 7,
            },
        )
        self.assertEqual(by_family[OBJECT_FAMILY], set(OBJECT_RELATIONSHIP_TYPES))
        self.assertEqual(by_family[ONTOLOGY_FAMILY], set(ONTOLOGY_RELATIONSHIP_TYPES))
        self.assertEqual(
            by_family[OBJECT_ONTOLOGY_MAPPING_FAMILY],
            set(OBJECT_MAPPING_TYPES),
        )

    def test_every_behavioral_field_is_present_and_explicit(self) -> None:
        self.assertEqual({field.name for field in fields(RelationSemantics)}, EXPECTED_FIELDS)
        for key, entry in RELATION_REGISTRY.items():
            with self.subTest(relation=key):
                self.assertEqual(key, qualify_relation(entry.family, entry.stored_name))
                self.assertTrue(entry.human_definition)
                self.assertTrue(entry.source_domain)
                self.assertTrue(entry.target_domain)
                self.assertTrue(entry.canonical_direction)
                self.assertTrue(entry.self_link_policy)
                self.assertTrue(entry.same_release_policy)
                self.assertEqual(entry.allowed_claim_types, frozenset(CLAIM_TYPES))
                self.assertTrue(entry.composition_policy)
                self.assertTrue(entry.retirement_version_policy)
                self.assertIsInstance(entry.symmetric, bool)
                self.assertIsInstance(entry.logical_transitive, bool)
                self.assertIsInstance(entry.query_reachable, bool)
                self.assertIsInstance(entry.evidence_required, bool)
                if entry.symmetric:
                    self.assertEqual(entry.inverse_view_name, entry.stored_name)

    def test_inverse_self_link_endpoint_release_and_evidence_policies(self) -> None:
        broader = get_relation(ONTOLOGY_FAMILY, "broader_than")
        narrower = get_relation(ONTOLOGY_FAMILY, "narrower_than")
        self.assertEqual(broader.inverse_view_name, narrower.stored_name)
        self.assertEqual(narrower.inverse_view_name, broader.stored_name)
        self.assertEqual(broader.composition_policy, HOMOGENEOUS_DERIVATION)

        for entry in RELATION_REGISTRY.values():
            with self.subTest(relation=entry.qualified_name):
                if entry.family == OBJECT_ONTOLOGY_MAPPING_FAMILY:
                    self.assertNotEqual(entry.source_domain, entry.target_domain)
                    self.assertEqual(entry.self_link_policy, "not_applicable_cross_domain")
                    self.assertEqual(
                        entry.same_release_policy,
                        "target_ontology_release_required",
                    )
                    self.assertFalse(entry.evidence_required)
                elif entry.family == ONTOLOGY_FAMILY:
                    self.assertEqual(entry.source_domain, entry.target_domain)
                    self.assertEqual(entry.self_link_policy, "forbidden")
                    self.assertEqual(
                        entry.same_release_policy,
                        "same_ontology_release_required",
                    )
                    self.assertFalse(entry.evidence_required)
                else:
                    self.assertEqual(entry.source_domain, entry.target_domain)
                    self.assertEqual(entry.self_link_policy, "forbidden")
                    self.assertEqual(entry.same_release_policy, "not_applicable")
                    self.assertTrue(entry.evidence_required)

    def test_complete_ordered_pair_matrix_has_one_valid_outcome_per_cell(self) -> None:
        relation_count = len(RELATION_REGISTRY)
        self.assertEqual(
            len(ORDERED_RELATION_PAIR_MATRIX),
            relation_count * relation_count,
        )
        expected_keys = {
            (left, right)
            for left in RELATION_REGISTRY
            for right in RELATION_REGISTRY
        }
        self.assertEqual(set(ORDERED_RELATION_PAIR_MATRIX), expected_keys)
        for pair, outcome in ORDERED_RELATION_PAIR_MATRIX.items():
            with self.subTest(pair=pair):
                self.assertIn(outcome.outcome, PAIR_OUTCOMES)
                self.assertTrue(outcome.reason)
                if outcome.outcome == PAIR_DERIVE:
                    self.assertTrue(outcome.rule_id)
                    self.assertIn(outcome.derived_relation, RELATION_REGISTRY)
                else:
                    self.assertIsNone(outcome.derived_relation)
                if outcome.outcome == PAIR_INCOMPATIBLE:
                    self.assertEqual(
                        outcome.issue_code,
                        "RELATION_PAIR_INCOMPATIBLE",
                    )

    def test_semantically_significant_ordered_pairs_are_conservative(self) -> None:
        self.assertEqual(
            get_pair_outcome(
                ONTOLOGY_FAMILY,
                "broader_than",
                ONTOLOGY_FAMILY,
                "broader_than",
            ).outcome,
            PAIR_DERIVE,
        )
        self.assertEqual(
            get_pair_outcome(
                OBJECT_FAMILY,
                "supersedes",
                OBJECT_FAMILY,
                "supersedes",
            ).outcome,
            PAIR_PATH_ONLY,
        )
        self.assertEqual(
            get_pair_outcome(
                OBJECT_ONTOLOGY_MAPPING_FAMILY,
                "applies_in",
                ONTOLOGY_FAMILY,
                "broader_than",
            ).outcome,
            PAIR_PATH_ONLY,
        )
        self.assertEqual(
            get_pair_outcome(
                ONTOLOGY_FAMILY,
                "related_to",
                ONTOLOGY_FAMILY,
                "narrower_than",
            ).outcome,
            PAIR_UNSUPPORTED,
        )
        self.assertTrue(
            predicates_conflict(
                ONTOLOGY_FAMILY,
                "related_to",
                ONTOLOGY_FAMILY,
                "narrower_than",
            )
        )
        self.assertEqual(
            get_pair_outcome(
                OBJECT_FAMILY,
                "example_of",
                OBJECT_FAMILY,
                "qualifies",
            ).outcome,
            PAIR_UNSUPPORTED,
        )
        with self.assertRaisesRegex(KeyError, "unregistered relation"):
            get_pair_outcome(
                OBJECT_FAMILY,
                "invented",
                OBJECT_FAMILY,
                "related_to",
            )

    def test_every_relation_executes_write_time_registry_policies(self) -> None:
        for entry in RELATION_REGISTRY.values():
            with self.subTest(relation=entry.qualified_name):
                source_release = (
                    "release_1"
                    if entry.same_release_policy
                    == "same_ontology_release_required"
                    else None
                )
                target_release = (
                    "release_1"
                    if entry.same_release_policy
                    in {
                        "same_ontology_release_required",
                        "target_ontology_release_required",
                    }
                    else None
                )
                evidence_ids = ("anchor_1",) if entry.evidence_required else ()
                valid = validate_stored_relation_assertion(
                    entry.family,
                    entry.stored_name,
                    source_domain=entry.source_domain,
                    target_domain=entry.target_domain,
                    source_id="source_1",
                    target_id="target_1",
                    source_release_id=source_release,
                    target_release_id=target_release,
                    evidence_anchor_ids=evidence_ids,
                )
                self.assertEqual(valid, ())

                reverse = validate_stored_relation_assertion(
                    entry.family,
                    entry.stored_name,
                    source_domain=entry.source_domain,
                    target_domain=entry.target_domain,
                    source_id="source_1",
                    target_id="target_1",
                    direction="reverse",
                    source_release_id=source_release,
                    target_release_id=target_release,
                    evidence_anchor_ids=evidence_ids,
                )
                reverse_codes = {violation.code for violation in reverse}
                self.assertEqual(
                    "RELATION_DIRECTION_INVALID" in reverse_codes,
                    not entry.symmetric,
                )

                invalid_endpoints = validate_stored_relation_assertion(
                    entry.family,
                    entry.stored_name,
                    source_domain="wrong_source",
                    target_domain="wrong_target",
                    source_id="source_1",
                    target_id="target_1",
                    source_release_id=source_release,
                    target_release_id=target_release,
                    evidence_anchor_ids=evidence_ids,
                )
                self.assertIn(
                    "RELATION_ENDPOINT_DOMAIN_INVALID",
                    {violation.code for violation in invalid_endpoints},
                )

                retired = validate_stored_relation_assertion(
                    entry.family,
                    entry.stored_name,
                    source_domain=entry.source_domain,
                    target_domain=entry.target_domain,
                    source_id="source_1",
                    target_id="target_1",
                    source_release_id=source_release,
                    target_release_id=target_release,
                    source_retired=True,
                    evidence_anchor_ids=evidence_ids,
                )
                self.assertIn(
                    "RELATION_RETIRED_ENDPOINT",
                    {violation.code for violation in retired},
                )

                if entry.self_link_policy == "forbidden":
                    self_link = validate_stored_relation_assertion(
                        entry.family,
                        entry.stored_name,
                        source_domain=entry.source_domain,
                        target_domain=entry.target_domain,
                        source_id="same",
                        target_id="same",
                        source_release_id=source_release,
                        target_release_id=target_release,
                        evidence_anchor_ids=evidence_ids,
                    )
                    self.assertIn(
                        "RELATION_SELF_LINK_FORBIDDEN",
                        {violation.code for violation in self_link},
                    )

                if entry.evidence_required:
                    missing_evidence = validate_stored_relation_assertion(
                        entry.family,
                        entry.stored_name,
                        source_domain=entry.source_domain,
                        target_domain=entry.target_domain,
                        source_id="source_1",
                        target_id="target_1",
                        evidence_anchor_ids=(),
                    )
                    self.assertIn(
                        "RELATION_EVIDENCE_REQUIRED",
                        {violation.code for violation in missing_evidence},
                    )

                if entry.same_release_policy != "not_applicable":
                    release_violation = validate_stored_relation_assertion(
                        entry.family,
                        entry.stored_name,
                        source_domain=entry.source_domain,
                        target_domain=entry.target_domain,
                        source_id="source_1",
                        target_id="target_1",
                        source_release_id="release_1",
                        target_release_id=None,
                        evidence_anchor_ids=evidence_ids,
                    )
                    self.assertIn(
                        "RELATION_RELEASE_INVALID",
                        {violation.code for violation in release_violation},
                    )

        exercised_codes = {
            "RELATION_DIRECTION_INVALID",
            "RELATION_EVIDENCE_REQUIRED",
            "RELATION_ENDPOINT_DOMAIN_INVALID",
            "RELATION_PAIR_INCOMPATIBLE",
            "RELATION_RELEASE_INVALID",
            "RELATION_RETIRED_ENDPOINT",
            "RELATION_SELF_LINK_FORBIDDEN",
        }
        self.assertTrue(exercised_codes <= VALIDATION_ISSUE_CODES)

    def test_runtime_and_sql_enumerations_cannot_drift_from_registry(self) -> None:
        self.assertIs(
            LIBRARY_OBJECT_RELATIONSHIP_TYPES,
            OBJECT_RELATIONSHIP_TYPES,
        )
        self.assertIs(
            RUNTIME_ONTOLOGY_RELATIONSHIP_TYPES,
            ONTOLOGY_RELATIONSHIP_TYPES,
        )
        self.assertIs(
            ONTOLOGY_OBJECT_MAPPING_TYPES,
            OBJECT_MAPPING_TYPES,
        )
        self.assertIs(
            PROPOSAL_OBJECT_RELATIONSHIP_TYPES,
            OBJECT_RELATIONSHIP_TYPES,
        )
        self.assertIs(
            PROPOSAL_OBJECT_MAPPING_TYPES,
            OBJECT_MAPPING_TYPES,
        )
        self.assertEqual(
            schema_check_values("object_relationships", "relationship_type"),
            set(OBJECT_RELATIONSHIP_TYPES),
        )
        self.assertEqual(
            schema_check_values("ontology_relationships", "relationship_type"),
            set(ONTOLOGY_RELATIONSHIP_TYPES),
        )
        self.assertEqual(
            schema_check_values("object_ontology_mappings", "mapping_type"),
            set(OBJECT_MAPPING_TYPES),
        )


if __name__ == "__main__":
    unittest.main()
