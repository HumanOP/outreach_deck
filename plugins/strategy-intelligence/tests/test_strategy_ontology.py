from __future__ import annotations

import hashlib
import sqlite3
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from strategy_ontology import (  # noqa: E402
    OntologyError,
    add_relationship,
    add_term,
    map_object,
    ontology_candidates,
    seed_ontology,
    validate_mapping_decision,
)
from strategy_relation_semantics import (  # noqa: E402
    OBJECT_MAPPING_TYPES,
    ONTOLOGY_RELATIONSHIP_TYPES,
)
from strategy_schema import create_schema  # noqa: E402
from strategy_validation import StrategyValidationError  # noqa: E402


def seed_object_graph(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO sources(source_id) VALUES ('src_test')"
    )
    connection.execute(
        """
        INSERT INTO source_revisions(
            revision_id, source_id, revision_number, title, source_kind,
            canonical_document, canonical_text, canonical_format,
            document_sha256, text_sha256, revision_sha256,
            stored_path, converter_kind, converter_version,
            serializer_version, parser_version
        ) VALUES (
            'rev_test', 'src_test', 1, 'Test source', 'notes',
            '<!doctype html><html><head><meta charset="utf-8"><title>Test source</title></head><body><article id="doc"><p id="evidence">Evidence.</p></article></body></html>',
            'Evidence.', 'semantic_html', ?, ?, ?, 'source.html',
            'test', '5.0', 'semantic_html', 'semantic_html'
        )
        """,
        (
            hashlib.sha256(b"document").hexdigest(),
            hashlib.sha256(b"Evidence.").hexdigest(),
            hashlib.sha256(b"revision").hexdigest(),
        ),
    )
    connection.execute(
        """
        INSERT INTO structural_nodes(
            node_id, source_revision_id, parent_node_id, node_kind, tag_name,
            element_id, dom_path, title, reading_order, start_char, end_char
        ) VALUES (
            'node_test', 'rev_test', NULL, 'document', 'article', 'doc',
            '/html[1]/body[1]/article[1]', 'Test source', 0, 0, 9
        )
        """
    )
    connection.execute(
        """
        INSERT INTO anchors(
            anchor_id, source_revision_id, structural_node_id, anchor_kind,
            exact_text, start_char, end_char, start_element_id,
            end_element_id, start_element_offset, end_element_offset
        ) VALUES (
            'anc_test', 'rev_test', 'node_test', 'paragraph', 'Evidence.',
            0, 9, 'evidence', 'evidence', 0, 9
        )
        """
    )
    connection.execute(
        """
        INSERT INTO knowledge_objects(
            object_id, object_type, canonical_key
        ) VALUES ('obj_test', 'framework', 'constraint-first')
        """
    )
    connection.execute(
        """
        INSERT INTO object_versions(
            version_id, object_id, version_number, claim_type, title, principle,
            confidence, material_sha256
        ) VALUES (
            'ver_test', 'obj_test', 1, 'statement', 'Constraint first',
            'Start with the constraint.', 0.9, 'material'
        )
        """
    )
    connection.execute(
        "UPDATE knowledge_objects SET current_version_id = 'ver_test'"
    )


class StrategyOntologyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        create_schema(self.connection)
        seed_object_graph(self.connection)
        self.release_id = seed_ontology(self.connection)

    def tearDown(self) -> None:
        self.connection.close()

    def _term(self, key: str, *, type_key: str = "mechanism") -> dict:
        return add_term(
            self.connection,
            ontology_release_id=self.release_id,
            type_key=type_key,
            canonical_key=key,
            label=key.replace("-", " ").title(),
            definition=f"Definition for {key}.",
            aliases=[key.replace("-", " ")],
        )

    def test_seed_is_idempotent_and_contains_small_upper_ontology(self) -> None:
        self.assertEqual(seed_ontology(self.connection), self.release_id)
        count = self.connection.execute(
            "SELECT COUNT(*) FROM ontology_types"
        ).fetchone()[0]
        self.assertEqual(count, 8)

    def test_alias_and_definition_generate_candidates_without_forcing_match(self) -> None:
        term = self._term("constraint-relief")
        candidates = ontology_candidates(self.connection, "constraint relief")
        self.assertEqual(candidates[0]["term_version_id"], term["term_version_id"])
        self.assertTrue(candidates[0]["exact"])
        self.assertEqual(ontology_candidates(self.connection, "unrelatedxyz"), [])

    def test_hierarchy_rejects_cycles(self) -> None:
        broad = self._term("systems")
        narrow = self._term("queues")
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=broad["term_version_id"],
            target_term_version_id=narrow["term_version_id"],
            relationship_type="broader_than",
            confidence=0.8,
            claim_type="synthesis",
            evidence_anchor_id="anc_test",
        )
        with self.assertRaises(StrategyValidationError) as caught:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=narrow["term_version_id"],
                target_term_version_id=broad["term_version_id"],
                relationship_type="broader_than",
                confidence=0.8,
                claim_type="synthesis",
                evidence_anchor_id="anc_test",
            )
        self.assertIn(
            "RELATION_HIERARCHY_CYCLE",
            {issue.code for issue in caught.exception.report.issues},
        )

    def test_exact_mapping_decision_requires_evidence_and_review(self) -> None:
        with self.assertRaises(OntologyError):
            validate_mapping_decision(
                {
                    "decision": "exact_match",
                    "confidence": 0.9,
                    "evidence_anchor_ids": ["anc_test"],
                    "reviewed": False,
                }
            )
        result = validate_mapping_decision(
            {
                "decision": "exact_match",
                "confidence": 0.9,
                "evidence_anchor_ids": ["anc_test"],
                "reviewed": True,
            }
        )
        self.assertEqual(result["decision"], "exact_match")

    def test_object_mapping_is_evidence_backed_and_budgeted(self) -> None:
        first = self._term("bottleneck")
        mapping_id = map_object(
            self.connection,
            object_version_id="ver_test",
            term_version_id=first["term_version_id"],
            mapping_type="uses_mechanism",
            confidence=0.9,
            claim_type="statement",
            evidence_anchor_id="anc_test",
            max_mappings_per_axis=1,
        )
        self.assertTrue(mapping_id.startswith("ontmap_"))
        second = self._term("queueing")
        with self.assertRaises(OntologyError):
            map_object(
                self.connection,
                object_version_id="ver_test",
                term_version_id=second["term_version_id"],
                mapping_type="uses_mechanism",
                confidence=0.8,
                claim_type="synthesis",
                evidence_anchor_id="anc_test",
                max_mappings_per_axis=1,
            )

    def test_every_registry_ontology_relation_and_mapping_writes(self) -> None:
        for index, relationship_type in enumerate(
            sorted(ONTOLOGY_RELATIONSHIP_TYPES)
        ):
            source = self._term(f"source-{index}")
            target = self._term(f"target-{index}")
            relation_id = add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=source["term_version_id"],
                target_term_version_id=target["term_version_id"],
                relationship_type=relationship_type,
                confidence=0.8,
                claim_type="statement",
            )
            self.assertTrue(relation_id.startswith("ontrelship_"))

        for index, mapping_type in enumerate(sorted(OBJECT_MAPPING_TYPES)):
            target = self._term(f"mapping-target-{index}")
            mapping_id = map_object(
                self.connection,
                object_version_id="ver_test",
                term_version_id=target["term_version_id"],
                mapping_type=mapping_type,
                confidence=0.8,
                claim_type="inference",
            )
            self.assertTrue(mapping_id.startswith("ontmap_"))

    def test_registry_direction_retirement_and_evidence_validation(self) -> None:
        source = self._term("direction-source")
        target = self._term("direction-target")
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=source["term_version_id"],
            target_term_version_id=target["term_version_id"],
            relationship_type="related_to",
            confidence=0.8,
            claim_type="statement",
            direction="reverse",
        )
        with self.assertRaises(StrategyValidationError) as reverse:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=source["term_version_id"],
                target_term_version_id=target["term_version_id"],
                relationship_type="prerequisite_for",
                confidence=0.8,
                claim_type="invented",
                evidence_anchor_id="anc_missing",
                direction="reverse",
            )
        self.assertEqual(
            {
                "RELATION_CLAIM_TYPE_INVALID",
                "RELATION_DIRECTION_INVALID",
                "RELATION_EVIDENCE_INVALID",
            },
            {issue.code for issue in reverse.exception.report.issues},
        )

        retired = self._term("retired-target")
        self.connection.execute(
            """
            UPDATE ontology_term_versions SET status = 'retired'
            WHERE term_version_id = ?
            """,
            (retired["term_version_id"],),
        )
        with self.assertRaises(StrategyValidationError) as lifecycle:
            map_object(
                self.connection,
                object_version_id="ver_test",
                term_version_id=retired["term_version_id"],
                mapping_type="about",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertIn(
            "RELATION_RETIRED_ENDPOINT",
            {issue.code for issue in lifecycle.exception.report.issues},
        )

    def test_relationship_rejects_missing_endpoint_and_release_mismatch(self) -> None:
        source = self._term("release-source")
        with self.assertRaises(StrategyValidationError) as missing:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=source["term_version_id"],
                target_term_version_id="termver_missing",
                relationship_type="broader_than",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertEqual(
            {
                "CHECK_SKIPPED_PREREQUISITE",
                "RELATION_ENDPOINT_DOMAIN_INVALID",
            },
            {issue.code for issue in missing.exception.report.issues},
        )

        second_release = seed_ontology(
            self.connection,
            semantic_version="5",
            parent_release_id=self.release_id,
            status="draft",
        )
        target = add_term(
            self.connection,
            ontology_release_id=second_release,
            type_key="mechanism",
            canonical_key="release-target",
            label="Release Target",
            definition="Definition for release target.",
        )
        with self.assertRaises(StrategyValidationError) as mismatch:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=source["term_version_id"],
                target_term_version_id=target["term_version_id"],
                relationship_type="broader_than",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertIn(
            "RELATION_RELEASE_INVALID",
            {issue.code for issue in mismatch.exception.report.issues},
        )

    def test_hierarchy_conflicts_in_both_orders_and_indirect_paths(self) -> None:
        first = self._term("first")
        second = self._term("second")
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=first["term_version_id"],
            target_term_version_id=second["term_version_id"],
            relationship_type="broader_than",
            confidence=0.8,
            claim_type="statement",
        )
        with self.assertRaises(StrategyValidationError) as hierarchy_first:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=first["term_version_id"],
                target_term_version_id=second["term_version_id"],
                relationship_type="related_to",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertIn(
            "RELATION_CONFLICT_INVALID",
            {issue.code for issue in hierarchy_first.exception.report.issues},
        )

        third = self._term("third")
        fourth = self._term("fourth")
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=third["term_version_id"],
            target_term_version_id=fourth["term_version_id"],
            relationship_type="related_to",
            confidence=0.8,
            claim_type="statement",
        )
        with self.assertRaises(StrategyValidationError) as related_first:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=third["term_version_id"],
                target_term_version_id=fourth["term_version_id"],
                relationship_type="narrower_than",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertIn(
            "RELATION_CONFLICT_INVALID",
            {issue.code for issue in related_first.exception.report.issues},
        )

        broad = self._term("indirect-broad")
        middle = self._term("indirect-middle")
        narrow = self._term("indirect-narrow")
        for source, target in ((broad, middle), (middle, narrow)):
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=source["term_version_id"],
                target_term_version_id=target["term_version_id"],
                relationship_type="broader_than",
                confidence=0.8,
                claim_type="statement",
            )
        with self.assertRaises(StrategyValidationError) as indirect:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=broad["term_version_id"],
                target_term_version_id=narrow["term_version_id"],
                relationship_type="related_to",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertIn(
            "RELATION_CONFLICT_INVALID",
            {issue.code for issue in indirect.exception.report.issues},
        )

        related_source = self._term("related-before-indirect-source")
        related_middle = self._term("related-before-indirect-middle")
        related_target = self._term("related-before-indirect-target")
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=related_source["term_version_id"],
            target_term_version_id=related_target["term_version_id"],
            relationship_type="related_to",
            confidence=0.8,
            claim_type="statement",
        )
        add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=related_source["term_version_id"],
            target_term_version_id=related_middle["term_version_id"],
            relationship_type="broader_than",
            confidence=0.8,
            claim_type="statement",
        )
        with self.assertRaises(StrategyValidationError) as reverse_indirect:
            add_relationship(
                self.connection,
                ontology_release_id=self.release_id,
                source_term_version_id=related_middle["term_version_id"],
                target_term_version_id=related_target["term_version_id"],
                relationship_type="broader_than",
                confidence=0.8,
                claim_type="statement",
            )
        self.assertIn(
            "RELATION_CONFLICT_INVALID",
            {issue.code for issue in reverse_indirect.exception.report.issues},
        )

    def test_symmetric_relationship_uses_one_canonical_endpoint_order(self) -> None:
        first = self._term("symmetric-first")
        second = self._term("symmetric-second")
        first_id = add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=first["term_version_id"],
            target_term_version_id=second["term_version_id"],
            relationship_type="related_to",
            confidence=0.8,
            claim_type="statement",
        )
        second_id = add_relationship(
            self.connection,
            ontology_release_id=self.release_id,
            source_term_version_id=second["term_version_id"],
            target_term_version_id=first["term_version_id"],
            relationship_type="related_to",
            confidence=0.8,
            claim_type="statement",
            direction="reverse",
        )
        self.assertEqual(first_id, second_id)
        count = self.connection.execute(
            """
            SELECT COUNT(*) FROM ontology_relationships
            WHERE relationship_type = 'related_to'
              AND relationship_id = ?
            """,
            (first_id,),
        ).fetchone()[0]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
