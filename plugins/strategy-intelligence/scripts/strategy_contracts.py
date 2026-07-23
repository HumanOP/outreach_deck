"""Canonical executable contracts for Strategy Intelligence.

This module is deliberately dependency-light.  It owns contract versions,
proposal-envelope semantics, and non-relational enumerations.  Relationship
names and behavior remain owned by ``strategy_relation_semantics`` and are
passed into :func:`build_proposal_schemas` by the schema generator.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Collection, Mapping


PROPOSAL_SCHEMA_VERSION = "5.0"
STRATEGY_QUERY_CONTRACT_VERSION = "5.0"
QUERY_PLAN_CONTRACT_VERSION = "1.0"
CANONICAL_DOCUMENT_FORMAT = "semantic_html"
VALIDATION_REPORT_VERSION = "1.0"

VERSION_MATRIX: Mapping[str, str] = {
    "canonical_document_format": CANONICAL_DOCUMENT_FORMAT,
    "proposal_batch_contract": PROPOSAL_SCHEMA_VERSION,
    "query_plan_contract": QUERY_PLAN_CONTRACT_VERSION,
    "strategy_query_contract": STRATEGY_QUERY_CONTRACT_VERSION,
    "validation_report_contract": VALIDATION_REPORT_VERSION,
}

PROPOSAL_KINDS = (
    "object",
    "relationship",
    "position",
    "mapping",
    "assertion",
    "evolution",
)
ASSESSMENT_STATES = (
    "objects_found",
    "no_relevant_object",
    "ambiguous",
    "failed",
    "skipped_by_policy",
)
CLAIM_TYPES = ("statement", "synthesis", "inference")
EVIDENCE_ROLES = ("support", "counterevidence", "qualification", "context")
POSITION_STANCES = (
    "supports",
    "rejects",
    "qualifies",
    "uses",
    "warns_against",
)
EVOLUTION_TYPES = (
    "reinforces",
    "refines",
    "narrows",
    "broadens",
    "reverses",
    "abandons",
    "context_shift",
    "apparently_conflicts",
)
TIME_PRECISIONS = ("exact", "day", "month", "year", "approximate", "unknown")
OBJECT_REF_KINDS = (
    "object_version",
    "ontology_term_version",
    "thinker",
    "literal",
)
REVIEW_STATES = ("unreviewed", "accepted", "disputed", "rejected")

VALIDATION_SEVERITIES = ("error", "warning", "info")
VALIDATION_ISSUE_CODES = frozenset(
    {
        "CHECK_SKIPPED_PREREQUISITE",
        "CONTRACT_FIELD_REQUIRED",
        "CONTRACT_FIELD_TYPE_INVALID",
        "CONTRACT_FIELD_UNKNOWN",
        "CONTRACT_ONE_OF_INVALID",
        "CONTRACT_VALUE_INVALID",
        "PROPOSAL_ASSESSMENT_INCONSISTENT",
        "PROPOSAL_CONTENT_DUPLICATE",
        "PROPOSAL_IDENTITY_DUPLICATE",
        "PROPOSAL_KIND_PAYLOAD_MISMATCH",
        "PROPOSAL_KIND_UNSUPPORTED",
        "PROPOSAL_PROCESSING_UNIT_MISMATCH",
        "PROPOSAL_SCHEMA_VERSION_UNSUPPORTED",
        "RELATION_DIRECTION_INVALID",
        "RELATION_CLAIM_TYPE_INVALID",
        "RELATION_CONFLICT_INVALID",
        "RELATION_EVIDENCE_REQUIRED",
        "RELATION_EVIDENCE_INVALID",
        "RELATION_ENDPOINT_DOMAIN_INVALID",
        "RELATION_HIERARCHY_CYCLE",
        "RELATION_TYPE_UNSUPPORTED",
        "EVIDENCE_RANGE_INVALID",
        "SEMANTIC_HTML_ASSET_UNREGISTERED",
        "SEMANTIC_HTML_ASSET_INTEGRITY_INVALID",
        "SEMANTIC_HTML_ATTRIBUTE_FORBIDDEN",
        "SEMANTIC_HTML_EVIDENCE_ID_REQUIRED",
        "SEMANTIC_HTML_FRAGMENT_TARGET_INVALID",
        "SEMANTIC_HTML_METADATA_INVALID",
        "SEMANTIC_HTML_DOCUMENT_INVALID",
        "SEMANTIC_HTML_ELEMENT_FORBIDDEN",
        "SEMANTIC_HTML_ID_DUPLICATE",
        "SEMANTIC_HTML_MALFORMED",
        "SEMANTIC_HTML_SHELL_INVALID",
        "SEMANTIC_HTML_URL_UNSAFE",
        "RELATION_PAIR_INCOMPATIBLE",
        "RELATION_RELEASE_INVALID",
        "RELATION_RETIRED_ENDPOINT",
        "RELATION_SELF_LINK_FORBIDDEN",
    }
)

PROPOSAL_SCHEMA_FILENAMES: Mapping[str, str] = {
    "object": "knowledge-object.schema.json",
    "relationship": "relationship.schema.json",
    "position": "thinker-position.schema.json",
    "mapping": "ontology-mapping.schema.json",
    "assertion": "temporal-assertion.schema.json",
    "evolution": "thinker-evolution.schema.json",
}


def _string(*, nullable: bool = False, min_length: int = 1) -> dict[str, Any]:
    result: dict[str, Any] = {
        "type": ["string", "null"] if nullable else "string"
    }
    if min_length:
        result["minLength"] = min_length
    return result


def _confidence(*, nullable: bool = False) -> dict[str, Any]:
    return {
        "type": ["number", "null"] if nullable else "number",
        "minimum": 0,
        "maximum": 1,
    }


def _object_reference(prefix: str = "") -> dict[str, Any]:
    version_field = f"{prefix}object_version_id"
    canonical_key_field = f"{prefix}object_canonical_key"
    return {
        "oneOf": [
            {"required": [version_field]},
            {"required": [canonical_key_field]},
        ]
    }


def _evidence_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "evidence.schema.json",
        "title": "Strategy Intelligence Evidence Item",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "anchor_id",
            "evidence_role",
            "exact_excerpt",
            "confidence",
        ],
        "properties": {
            "anchor_id": _string(),
            "evidence_role": {"enum": list(EVIDENCE_ROLES)},
            "exact_excerpt": _string(),
            "confidence": _confidence(),
            "note": {"type": "string"},
        },
    }


def _evidence_array() -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": {"$ref": "evidence.schema.json"},
    }


def _temporal_properties() -> dict[str, Any]:
    return {
        "observed_at": _string(nullable=True, min_length=0),
        "observed_at_precision": {"enum": list(TIME_PRECISIONS)},
        "observed_at_source": {"type": "string"},
        "valid_from": _string(nullable=True, min_length=0),
        "valid_to": _string(nullable=True, min_length=0),
        "valid_time_precision": {"enum": list(TIME_PRECISIONS)},
        "valid_time_confidence": _confidence(nullable=True),
        "review_state": {"enum": list(REVIEW_STATES)},
    }


def _proposal_wrapper(
    *,
    kind: str,
    title: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": PROPOSAL_SCHEMA_FILENAMES[kind],
        "title": title,
        "type": "object",
        "additionalProperties": False,
        "required": ["kind", "payload"],
        "properties": {
            "kind": {"const": kind},
            "payload": deepcopy(dict(payload)),
        },
    }


def _payload(
    *,
    required: Collection[str],
    properties: Mapping[str, Any],
    all_of: Collection[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": list(required),
        "properties": deepcopy(dict(properties)),
    }
    if all_of:
        result["allOf"] = deepcopy(list(all_of))
    return result


def build_proposal_schemas(
    *,
    object_relationship_types: Collection[str],
    object_mapping_types: Collection[str],
) -> dict[str, dict[str, Any]]:
    """Build every proposal schema from one canonical definition.

    Relation-name collections are explicit parameters because their semantic
    authority belongs to ``strategy_relation_semantics``.
    """

    relationship_names = sorted(set(object_relationship_types))
    mapping_names = sorted(set(object_mapping_types))
    if not relationship_names:
        raise ValueError("object_relationship_types must not be empty")
    if not mapping_names:
        raise ValueError("object_mapping_types must not be empty")

    common_reference_properties = {
        "object_version_id": _string(),
        "object_canonical_key": _string(),
    }
    evidence = _evidence_schema()

    object_schema = _proposal_wrapper(
        kind="object",
        title="Strategy Intelligence Knowledge Object Proposal",
        payload=_payload(
            required=(
                "object_type",
                "canonical_key",
                "claim_type",
                "title",
                "principle",
                "confidence",
                "evidence",
            ),
            properties={
                "object_type": _string(),
                "canonical_key": _string(),
                "claim_type": {"enum": list(CLAIM_TYPES)},
                "title": _string(),
                "principle": _string(),
                "mechanism": {"type": "string"},
                "applicability": {"type": "string"},
                "contraindications": {"type": "string"},
                "summary": {"type": "string"},
                "confidence": _confidence(),
                "aliases": {
                    "type": "array",
                    "uniqueItems": True,
                    "items": _string(),
                },
                "attributes": {"type": "object"},
                "evidence": _evidence_array(),
            },
        ),
    )

    relationship_schema = _proposal_wrapper(
        kind="relationship",
        title="Strategy Intelligence Object Relationship Proposal",
        payload=_payload(
            required=(
                "relationship_type",
                "claim_type",
                "summary",
                "confidence",
                "evidence",
            ),
            properties={
                "source_object_version_id": _string(),
                "source_object_canonical_key": _string(),
                "target_object_version_id": _string(),
                "target_object_canonical_key": _string(),
                "relationship_type": {"enum": relationship_names},
                "claim_type": {"enum": list(CLAIM_TYPES)},
                "summary": _string(),
                "confidence": _confidence(),
                "evidence": _evidence_array(),
            },
            all_of=(
                _object_reference("source_"),
                _object_reference("target_"),
            ),
        ),
    )

    position_schema = _proposal_wrapper(
        kind="position",
        title="Strategy Intelligence Thinker Position Proposal",
        payload=_payload(
            required=(
                "thinker_name",
                "stance",
                "position_summary",
                "confidence",
                "evidence",
            ),
            properties={
                **common_reference_properties,
                "thinker_id": _string(nullable=True, min_length=0),
                "thinker_name": _string(),
                "stance": {"enum": list(POSITION_STANCES)},
                "position_summary": _string(),
                "context_qualifiers": {"type": "object"},
                "confidence": _confidence(),
                **_temporal_properties(),
                "evidence": _evidence_array(),
            },
            all_of=(_object_reference(),),
        ),
    )

    mapping_schema = _proposal_wrapper(
        kind="mapping",
        title="Strategy Intelligence Ontology Mapping Proposal",
        payload=_payload(
            required=(
                "term_version_id",
                "mapping_type",
                "claim_type",
                "confidence",
                "evidence",
            ),
            properties={
                **common_reference_properties,
                "term_version_id": _string(),
                "mapping_type": {"enum": mapping_names},
                "claim_type": {"enum": list(CLAIM_TYPES)},
                "confidence": _confidence(),
                "evidence": _evidence_array(),
            },
            all_of=(_object_reference(),),
        ),
    )

    assertion_schema = _proposal_wrapper(
        kind="assertion",
        title="Strategy Intelligence Temporal Assertion Proposal",
        payload=_payload(
            required=(
                "subject_version_id",
                "predicate",
                "object_ref_kind",
                "object_ref_id",
                "confidence",
                "evidence",
            ),
            properties={
                "assertion_id": _string(),
                "subject_version_id": _string(),
                "predicate": _string(),
                "object_ref_kind": {"enum": list(OBJECT_REF_KINDS)},
                "object_ref_id": _string(),
                "qualifiers": {"type": "object"},
                "confidence": _confidence(),
                "valid_from": _string(nullable=True, min_length=0),
                "valid_to": _string(nullable=True, min_length=0),
                "valid_time_precision": {"enum": list(TIME_PRECISIONS)},
                "valid_time_confidence": _confidence(nullable=True),
                "recorded_at": _string(nullable=True, min_length=0),
                "retired_at": _string(nullable=True, min_length=0),
                "retirement_reason": {"type": "string"},
                "review_state": {"enum": list(REVIEW_STATES)},
                "evidence": _evidence_array(),
            },
        ),
    )

    evolution_schema = _proposal_wrapper(
        kind="evolution",
        title="Strategy Intelligence Thinker Evolution Proposal",
        payload=_payload(
            required=(
                "earlier_position_assertion_id",
                "later_position_assertion_id",
                "relation_type",
                "summary",
                "confidence",
                "evidence",
            ),
            properties={
                "earlier_position_assertion_id": _string(),
                "later_position_assertion_id": _string(),
                "relation_type": {"enum": list(EVOLUTION_TYPES)},
                "summary": _string(),
                "confidence": _confidence(),
                "evidence": _evidence_array(),
            },
        ),
    )

    batch_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "proposal-batch.schema.json",
        "title": "Strategy Intelligence Semantic Proposal Batch",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "proposal_schema_version",
            "processing_unit_id",
            "section_assessment",
            "proposals",
        ],
        "properties": {
            "proposal_schema_version": {"const": PROPOSAL_SCHEMA_VERSION},
            "processing_unit_id": _string(),
            "section_assessment": {
                "type": "object",
                "additionalProperties": False,
                "required": ["status", "assessment_summary"],
                "properties": {
                    "status": {"enum": list(ASSESSMENT_STATES)},
                    "assessment_summary": _string(),
                },
            },
            "proposals": {
                "type": "array",
                "items": {
                    "oneOf": [
                        {"$ref": PROPOSAL_SCHEMA_FILENAMES[kind]}
                        for kind in PROPOSAL_KINDS
                    ]
                },
            },
        },
    }

    return {
        "evidence.schema.json": evidence,
        PROPOSAL_SCHEMA_FILENAMES["object"]: object_schema,
        PROPOSAL_SCHEMA_FILENAMES["relationship"]: relationship_schema,
        PROPOSAL_SCHEMA_FILENAMES["position"]: position_schema,
        PROPOSAL_SCHEMA_FILENAMES["mapping"]: mapping_schema,
        PROPOSAL_SCHEMA_FILENAMES["assertion"]: assertion_schema,
        PROPOSAL_SCHEMA_FILENAMES["evolution"]: evolution_schema,
        "proposal-batch.schema.json": batch_schema,
    }


def proposal_payload_schema(
    schemas: Mapping[str, Mapping[str, Any]], kind: str
) -> Mapping[str, Any]:
    """Return the canonical payload schema for one supported proposal kind."""

    if kind not in PROPOSAL_SCHEMA_FILENAMES:
        raise KeyError(kind)
    return schemas[PROPOSAL_SCHEMA_FILENAMES[kind]]["properties"]["payload"]
