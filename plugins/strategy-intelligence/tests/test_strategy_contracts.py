from __future__ import annotations

import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from strategy_contracts import (  # noqa: E402
    ASSESSMENT_STATES,
    CANONICAL_DOCUMENT_FORMAT,
    PROPOSAL_KINDS,
    PROPOSAL_SCHEMA_FILENAMES,
    PROPOSAL_SCHEMA_VERSION,
    QUERY_PLAN_CONTRACT_VERSION,
    STRATEGY_QUERY_CONTRACT_VERSION,
    VALIDATION_REPORT_VERSION,
    VERSION_MATRIX,
    build_proposal_schemas,
    proposal_payload_schema,
)
from strategy_relation_semantics import (  # noqa: E402
    OBJECT_MAPPING_TYPES,
    OBJECT_RELATIONSHIP_TYPES,
)


class StrategyContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schemas = build_proposal_schemas(
            object_relationship_types=OBJECT_RELATIONSHIP_TYPES,
            object_mapping_types=OBJECT_MAPPING_TYPES,
        )

    def test_version_matrix_is_canonical_and_complete(self) -> None:
        self.assertEqual(PROPOSAL_SCHEMA_VERSION, "5.0")
        self.assertEqual(STRATEGY_QUERY_CONTRACT_VERSION, "5.0")
        self.assertEqual(QUERY_PLAN_CONTRACT_VERSION, "1.0")
        self.assertEqual(CANONICAL_DOCUMENT_FORMAT, "semantic_html")
        self.assertEqual(VALIDATION_REPORT_VERSION, "1.0")
        self.assertEqual(
            dict(VERSION_MATRIX),
            {
                "canonical_document_format": "semantic_html",
                "proposal_batch_contract": "5.0",
                "query_plan_contract": "1.0",
                "strategy_query_contract": "5.0",
                "validation_report_contract": "1.0",
            },
        )

    def test_batch_schema_owns_the_envelope(self) -> None:
        batch = self.schemas["proposal-batch.schema.json"]
        self.assertFalse(batch["additionalProperties"])
        self.assertEqual(
            set(batch["required"]),
            {
                "proposal_schema_version",
                "processing_unit_id",
                "section_assessment",
                "proposals",
            },
        )
        self.assertEqual(
            batch["properties"]["proposal_schema_version"]["const"],
            PROPOSAL_SCHEMA_VERSION,
        )
        self.assertEqual(
            batch["properties"]["section_assessment"]["properties"]["status"]["enum"],
            list(ASSESSMENT_STATES),
        )
        proposal_refs = batch["properties"]["proposals"]["items"]["oneOf"]
        self.assertEqual(
            proposal_refs,
            [
                {"$ref": PROPOSAL_SCHEMA_FILENAMES[kind]}
                for kind in PROPOSAL_KINDS
            ],
        )

    def test_every_proposal_kind_uses_one_strict_wrapper(self) -> None:
        self.assertEqual(set(PROPOSAL_SCHEMA_FILENAMES), set(PROPOSAL_KINDS))
        for kind in PROPOSAL_KINDS:
            with self.subTest(kind=kind):
                schema = self.schemas[PROPOSAL_SCHEMA_FILENAMES[kind]]
                self.assertFalse(schema["additionalProperties"])
                self.assertEqual(schema["required"], ["kind", "payload"])
                self.assertEqual(schema["properties"]["kind"], {"const": kind})
                payload = proposal_payload_schema(self.schemas, kind)
                self.assertIs(payload, schema["properties"]["payload"])
                self.assertFalse(payload["additionalProperties"])

    def test_relation_enumerations_come_from_the_relation_registry(self) -> None:
        relationship_payload = proposal_payload_schema(
            self.schemas, "relationship"
        )
        mapping_payload = proposal_payload_schema(self.schemas, "mapping")
        self.assertEqual(
            relationship_payload["properties"]["relationship_type"]["enum"],
            sorted(OBJECT_RELATIONSHIP_TYPES),
        )
        self.assertEqual(
            mapping_payload["properties"]["mapping_type"]["enum"],
            sorted(OBJECT_MAPPING_TYPES),
        )

    def test_intra_batch_object_references_use_canonical_keys_only(self) -> None:
        relationship = proposal_payload_schema(self.schemas, "relationship")
        position = proposal_payload_schema(self.schemas, "position")
        self.assertIn(
            "source_object_canonical_key", relationship["properties"]
        )
        self.assertIn(
            "target_object_canonical_key", relationship["properties"]
        )
        self.assertIn("object_canonical_key", position["properties"])
        serialized = str(self.schemas)
        self.assertNotIn("object_proposal_id", serialized)

    def test_contract_builder_rejects_missing_relation_authorities(self) -> None:
        with self.assertRaisesRegex(ValueError, "object_relationship_types"):
            build_proposal_schemas(
                object_relationship_types=(),
                object_mapping_types=OBJECT_MAPPING_TYPES,
            )
        with self.assertRaisesRegex(ValueError, "object_mapping_types"):
            build_proposal_schemas(
                object_relationship_types=OBJECT_RELATIONSHIP_TYPES,
                object_mapping_types=(),
            )


if __name__ == "__main__":
    unittest.main()
