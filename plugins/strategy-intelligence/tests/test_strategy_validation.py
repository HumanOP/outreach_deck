from __future__ import annotations

import json
import math
import sys
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from strategy_contracts import build_proposal_schemas  # noqa: E402
from strategy_relation_semantics import (  # noqa: E402
    OBJECT_MAPPING_TYPES,
    OBJECT_RELATIONSHIP_TYPES,
)
from strategy_validation import (  # noqa: E402
    StrategyValidationError,
    ValidationIssue,
    ValidationReport,
    validate_proposal_batch,
)


def evidence(anchor_id: str = "anchor_1") -> dict[str, object]:
    return {
        "anchor_id": anchor_id,
        "evidence_role": "support",
        "exact_excerpt": "Exact source language.",
        "confidence": 0.9,
    }


def object_proposal(
    canonical_key: str = "focus-on-the-constraint",
) -> dict[str, object]:
    return {
        "kind": "object",
        "payload": {
            "object_type": "principle",
            "canonical_key": canonical_key,
            "claim_type": "statement",
            "title": "Focus on the constraint",
            "principle": "Improve the binding constraint first.",
            "confidence": 0.9,
            "evidence": [evidence()],
        },
    }


class StrategyValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schemas = build_proposal_schemas(
            object_relationship_types=OBJECT_RELATIONSHIP_TYPES,
            object_mapping_types=OBJECT_MAPPING_TYPES,
        )

    def test_valid_batch_passes_complete_envelope_validation(self) -> None:
        batch = {
            "proposal_schema_version": "5.0",
            "processing_unit_id": "unit_1",
            "section_assessment": {
                "status": "objects_found",
                "assessment_summary": "One durable principle was found.",
            },
            "proposals": [object_proposal()],
        }
        report = validate_proposal_batch(
            batch,
            schemas=self.schemas,
            expected_processing_unit_id="unit_1",
        )
        self.assertTrue(report.valid)
        self.assertEqual(report.to_dict()["issues"], [])

    def test_independent_batch_violations_accumulate_in_stable_order(self) -> None:
        batch = {
            "unexpected": "not permitted",
            "proposals": [
                {
                    "kind": "invented",
                    "payload": {"api_token": "must-not-leak"},
                    "unexpected": True,
                }
            ],
            "section_assessment": {
                "assessment_summary": "",
                "status": "objects_found",
                "unexpected": True,
            },
            "processing_unit_id": "unit_wrong",
            "proposal_schema_version": "3.0",
        }
        report = validate_proposal_batch(
            batch,
            schemas=self.schemas,
            expected_processing_unit_id="unit_expected",
        )
        codes = [issue.code for issue in report.issues]
        self.assertIn("PROPOSAL_SCHEMA_VERSION_UNSUPPORTED", codes)
        self.assertIn("PROPOSAL_PROCESSING_UNIT_MISMATCH", codes)
        self.assertIn("CONTRACT_FIELD_UNKNOWN", codes)
        self.assertIn("CONTRACT_VALUE_INVALID", codes)
        self.assertIn("PROPOSAL_KIND_UNSUPPORTED", codes)
        self.assertIn("CHECK_SKIPPED_PREREQUISITE", codes)
        self.assertFalse(report.valid)

        reordered = {
            "proposal_schema_version": "3.0",
            "processing_unit_id": "unit_wrong",
            "section_assessment": {
                "unexpected": True,
                "status": "objects_found",
                "assessment_summary": "",
            },
            "proposals": [
                {
                    "unexpected": True,
                    "payload": {"api_token": "must-not-leak"},
                    "kind": "invented",
                }
            ],
            "unexpected": "not permitted",
        }
        reordered_report = validate_proposal_batch(
            reordered,
            schemas=self.schemas,
            expected_processing_unit_id="unit_expected",
        )
        self.assertEqual(report.to_dict(), reordered_report.to_dict())

    def test_explicit_null_assessment_is_a_type_error(self) -> None:
        report = validate_proposal_batch(
            {
                "proposal_schema_version": "5.0",
                "processing_unit_id": "unit_1",
                "section_assessment": None,
                "proposals": [],
            },
            schemas=self.schemas,
        )
        self.assertIn(
            ("CONTRACT_FIELD_TYPE_INVALID", "section_assessment"),
            {(issue.code, issue.path) for issue in report.issues},
        )

    def test_reference_forms_are_mutually_exclusive(self) -> None:
        proposal = {
            "kind": "position",
            "payload": {
                "object_version_id": "objver_1",
                "object_canonical_key": "focus-on-the-constraint",
                "thinker_name": "Thinker",
                "stance": "supports",
                "position_summary": "A supported position.",
                "confidence": 0.8,
                "evidence": [evidence()],
            },
        }
        report = validate_proposal_batch(
            {
                "proposal_schema_version": "5.0",
                "processing_unit_id": "unit_1",
                "section_assessment": {
                    "status": "objects_found",
                    "assessment_summary": "A position was found.",
                },
                "proposals": [proposal],
            },
            schemas=self.schemas,
        )
        self.assertIn(
            "CONTRACT_ONE_OF_INVALID",
            {issue.code for issue in report.issues},
        )

    def test_duplicate_content_and_canonical_identity_are_reported(self) -> None:
        first = object_proposal()
        duplicate = json.loads(json.dumps(first))
        same_identity = object_proposal("FOCUS-ON-THE-CONSTRAINT")
        same_identity["payload"]["title"] = "A distinct rendering"
        report = validate_proposal_batch(
            {
                "proposal_schema_version": "5.0",
                "processing_unit_id": "unit_1",
                "section_assessment": {
                    "status": "objects_found",
                    "assessment_summary": "Repeated candidates.",
                },
                "proposals": [first, duplicate, same_identity],
            },
            schemas=self.schemas,
        )
        codes = [issue.code for issue in report.issues]
        self.assertIn("PROPOSAL_CONTENT_DUPLICATE", codes)
        self.assertEqual(codes.count("PROPOSAL_IDENTITY_DUPLICATE"), 2)

    def test_issue_values_are_redacted_truncated_and_json_safe(self) -> None:
        secret = ValidationIssue(
            code="CONTRACT_VALUE_INVALID",
            path="credentials.access_token",
            value="sensitive",
        )
        oversized = ValidationIssue(
            code="CONTRACT_VALUE_INVALID",
            path="payload",
            value="x" * 400,
        )
        non_json = ValidationIssue(
            code="CONTRACT_VALUE_INVALID",
            path="payload.value",
            value={1, 2},
        )
        self.assertEqual(secret.value, "[REDACTED]")
        self.assertLessEqual(len(oversized.value), 240)
        self.assertIsInstance(non_json.value, str)
        json.dumps(
            ValidationReport([secret, oversized, non_json]).to_dict(),
            sort_keys=True,
            allow_nan=False,
        )

    def test_arbitrary_non_json_payload_returns_deterministic_report(self) -> None:
        batch = {
            "proposal_schema_version": "5.0",
            "processing_unit_id": "unit_1",
            "section_assessment": {
                "status": "objects_found",
                "assessment_summary": "Malformed payload.",
            },
            "proposals": [
                {
                    "kind": "object",
                    "payload": {
                        "object_type": "principle",
                        "canonical_key": "malformed",
                        "claim_type": "statement",
                        "title": "Malformed",
                        "principle": {"unexpected", "set"},
                        "confidence": 0.9,
                        "evidence": [evidence()],
                    },
                }
            ],
        }
        first = validate_proposal_batch(batch, schemas=self.schemas).to_dict()
        second = validate_proposal_batch(batch, schemas=self.schemas).to_dict()
        self.assertEqual(first, second)
        self.assertFalse(first["valid"])
        self.assertIn(
            "CONTRACT_FIELD_TYPE_INVALID",
            {issue["code"] for issue in first["issues"]},
        )
        self.assertIn(
            ("CONTRACT_VALUE_INVALID", "proposals[0].payload"),
            {(issue["code"], issue["path"]) for issue in first["issues"]},
        )
        json.dumps(first, sort_keys=True, allow_nan=False)

    def test_non_finite_numbers_are_invalid(self) -> None:
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                proposal = object_proposal()
                proposal["payload"]["confidence"] = value
                report = validate_proposal_batch(
                    {
                        "proposal_schema_version": "5.0",
                        "processing_unit_id": "unit_1",
                        "section_assessment": {
                            "status": "objects_found",
                            "assessment_summary": "Non-finite confidence.",
                        },
                        "proposals": [proposal],
                    },
                    schemas=self.schemas,
                )
                self.assertIn(
                    (
                        "CONTRACT_VALUE_INVALID",
                        "proposals[0].payload.confidence",
                    ),
                    {(issue.code, issue.path) for issue in report.issues},
                )
                json.dumps(report.to_dict(), sort_keys=True, allow_nan=False)

    def test_mutation_boundary_exception_preserves_report(self) -> None:
        report = ValidationReport(
            [ValidationIssue(code="CONTRACT_FIELD_REQUIRED", path="required")]
        )
        with self.assertRaises(StrategyValidationError) as caught:
            report.raise_for_errors()
        self.assertIs(caught.exception.report, report)
        self.assertEqual(json.loads(str(caught.exception)), report.to_dict())


if __name__ == "__main__":
    unittest.main()
