"""Validated, bounded graph-plan execution over Strategy Intelligence.

This module is deliberately a graph executor, not a retrieval system. A plan
must begin from explicit database-backed seed IDs. It reads canonical rows,
delegates inverse/path semantics to the relation registry and derivation
engine, resolves evidence, and never writes derived facts.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

from strategy_contracts import CLAIM_TYPES, EVIDENCE_ROLES
from strategy_relation_derivation import derive_relation_views
from strategy_relation_semantics import (
    OBJECT_FAMILY,
    OBJECT_MAPPING_TYPES,
    OBJECT_ONTOLOGY_MAPPING_FAMILY,
    OBJECT_RELATIONSHIP_TYPES,
    ONTOLOGY_FAMILY,
    ONTOLOGY_RELATIONSHIP_TYPES,
    RELATION_FAMILIES,
    RELATION_REGISTRY,
    qualify_relation,
)
from strategy_validation import ValidationReport


GRAPH_PLAN_VERSION = "5.0"

GRAPH_OPERATION_SCHEMAS = MappingProxyType(
    {
        "lookup_nodes": {
            "required": frozenset({"id", "op"}),
            "optional": frozenset({"node_ids"}),
        },
        "get_direct_edges": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"relations", "direction"}),
        },
        "get_inverse_view": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"relations"}),
        },
        "expand_path": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"relations", "direction", "max_hops"}),
        },
        "expand_ontology": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset(
                {"mapping_types", "ontology_relations", "direction", "max_hops"}
            ),
        },
        "get_object_mappings": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"mapping_types", "direction"}),
        },
        "get_thinker_positions": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"thinker_ids"}),
        },
        "get_temporal_assertions": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"predicates"}),
        },
        "get_evidence": {
            "required": frozenset({"id", "op", "input"}),
            "optional": frozenset({"evidence_roles"}),
        },
        "compare_subgraphs": {
            "required": frozenset({"id", "op", "left", "right"}),
            "optional": frozenset(),
        },
        "intersect_results": {
            "required": frozenset({"id", "op", "inputs"}),
            "optional": frozenset(),
        },
        "union_results": {
            "required": frozenset({"id", "op", "inputs"}),
            "optional": frozenset(),
        },
        "exclude_results": {
            "required": frozenset({"id", "op", "left", "right"}),
            "optional": frozenset(),
        },
        "rank_and_limit": {
            "required": frozenset({"id", "op", "input", "limit"}),
            "optional": frozenset({"score_field"}),
        },
    }
)
GRAPH_OPERATION_NAMES = frozenset(GRAPH_OPERATION_SCHEMAS)

NODE_FAMILIES = frozenset(
    {
        "source",
        "source_revision",
        "anchor",
        "object",
        "object_version",
        "ontology_term",
        "ontology_term_version",
        "thinker",
        "thinker_position",
        "temporal_assertion",
    }
)
_DIRECTIONS = frozenset({"forward", "reverse", "both"})
_VERSION_POLICIES = frozenset({"current", "pinned", "all_active"})
_CYCLE_POLICIES = frozenset({"skip", "abstain"})
_DUPLICATE_POLICIES = frozenset({"deduplicate", "preserve"})
_SEED_ORIGINS = frozenset({"direct_lookup", "retrieval_result"})
_PROJECTION_FIELDS = frozenset(
    {
        "node_id",
        "node_type",
        "object_id",
        "version_id",
        "term_id",
        "term_version_id",
        "thinker_id",
        "position_assertion_id",
        "assertion_id",
        "anchor_id",
        "source_id",
        "source_revision_id",
        "title",
        "label",
        "canonical_key",
        "object_type",
        "type_key",
        "relation_family",
        "relation",
        "source_id",
        "target_id",
        "relationship_id",
        "result_kind",
        "derivation_kind",
        "rule_id",
        "confidence",
        "path_length",
        "path_node_ids",
        "path_relationship_ids",
        "evidence_path",
        "exact_excerpt",
        "portable_href",
        "valid_from",
        "valid_to",
        "recorded_at",
        "items",
        "comparison",
    }
)
_CONSTRAINT_KEYS = frozenset(
    {
        "node_families",
        "relation_families",
        "relations",
        "direction",
        "ontology_release_id",
        "object_version_policy",
        "version_ids",
        "valid_at",
        "recorded_at_or_before",
        "claim_types",
        "evidence_roles",
        "required_evidence_roles",
        "min_confidence",
        "require_direct_seed",
        "max_hops",
        "max_nodes",
        "max_edges_per_node",
        "max_paths",
        "cycle_policy",
        "duplicate_path_policy",
        "require_evidence",
        "projection",
    }
)
_PLAN_KEYS = frozenset({"plan_version", "seed", "constraints", "operations"})
_SEED_KEYS = frozenset({"node_ids", "origin"})
_LIMITS = {
    "max_hops": (1, 8, 4),
    "max_nodes": (1, 5_000, 500),
    "max_edges_per_node": (1, 500, 50),
    "max_paths": (1, 5_000, 250),
}
_OUTPUT_DENY_FIELDS = frozenset(
    {
        "canonical_document",
        "canonical_text",
        "stored_path",
        "source_metadata_json",
        "attributes_json",
        "qualifiers_json",
        "context_qualifiers_json",
    }
)
_NODE_INPUT_OPERATIONS = frozenset(
    {
        "get_direct_edges",
        "get_inverse_view",
        "expand_path",
        "expand_ontology",
        "get_object_mappings",
        "get_thinker_positions",
        "get_temporal_assertions",
    }
)


def _issue(
    report: ValidationReport,
    code: str,
    path: str,
    message: str,
    *,
    value: Any = None,
    severity: str = "error",
    entity_id: str = "",
    rule_id: str = "graph.plan",
) -> None:
    report.add(
        code,
        severity=severity,
        entity_kind="graph_plan",
        entity_id=entity_id,
        path=path,
        value=value,
        rule_id=rule_id,
        message=message,
    )


def _rows(
    connection: sqlite3.Connection, sql: str, params: Sequence[Any] = ()
) -> list[dict[str, Any]]:
    cursor = connection.execute(sql, params)
    names = [item[0] for item in cursor.description or ()]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _one(
    connection: sqlite3.Connection, sql: str, params: Sequence[Any] = ()
) -> dict[str, Any] | None:
    rows = _rows(connection, sql, params)
    return rows[0] if rows else None


def _string_list(
    report: ValidationReport,
    value: Any,
    path: str,
    *,
    allowed: frozenset[str] | None = None,
    allow_empty: bool = True,
) -> tuple[str, ...] | None:
    if not isinstance(value, list):
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", path, "Expected an array.", value=value)
        return None
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            _issue(
                report,
                "CONTRACT_FIELD_TYPE_INVALID",
                f"{path}[{index}]",
                "Expected a non-empty string.",
                value=item,
            )
            continue
        item = item.strip()
        if allowed is not None and item not in allowed:
            _issue(
                report,
                "CONTRACT_VALUE_INVALID",
                f"{path}[{index}]",
                "Value is outside the closed allowlist.",
                value=item,
            )
            continue
        if item not in result:
            result.append(item)
    if not allow_empty and not result:
        _issue(report, "CONTRACT_VALUE_INVALID", path, "Array cannot be empty.", value=value)
    return tuple(result)


def _timestamp(
    report: ValidationReport, value: Any, path: str
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", path, "Expected an ISO timestamp.", value=value)
        return None
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _issue(report, "CONTRACT_VALUE_INVALID", path, "Timestamp is not ISO-8601.", value=value)
        return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return (
        instant.astimezone(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _public_relations() -> frozenset[str]:
    values = set(RELATION_REGISTRY)
    for relation in RELATION_REGISTRY.values():
        if relation.inverse_view_name:
            values.add(qualify_relation(relation.family, relation.inverse_view_name))
    return frozenset(values)


def _normalize_constraints(
    constraints: Mapping[str, Any],
    report: ValidationReport,
) -> dict[str, Any]:
    unknown = sorted(set(constraints) - _CONSTRAINT_KEYS)
    for field in unknown:
        _issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            f"constraints.{field}",
            "Unknown graph constraint.",
            value=field,
        )
    normalized: dict[str, Any] = {}
    normalized["node_families"] = _string_list(
        report,
        constraints.get("node_families", sorted(NODE_FAMILIES)),
        "constraints.node_families",
        allowed=NODE_FAMILIES,
        allow_empty=False,
    ) or ()
    normalized["relation_families"] = _string_list(
        report,
        constraints.get("relation_families", sorted(RELATION_FAMILIES)),
        "constraints.relation_families",
        allowed=RELATION_FAMILIES,
        allow_empty=False,
    ) or ()
    relations = constraints.get("relations")
    normalized["relations"] = (
        _string_list(
            report,
            relations,
            "constraints.relations",
            allowed=_public_relations(),
            allow_empty=False,
        )
        if relations is not None
        else None
    )
    if normalized["relations"] is not None:
        allowed_families = set(normalized["relation_families"])
        for index, qualified in enumerate(normalized["relations"]):
            family = qualified.split(".", 1)[0]
            if family not in allowed_families:
                _issue(
                    report,
                    "CONTRACT_VALUE_INVALID",
                    f"constraints.relations[{index}]",
                    "Relation is outside relation_families.",
                    value=qualified,
                )
    direction = constraints.get("direction", "forward")
    if not isinstance(direction, str) or direction not in _DIRECTIONS:
        _issue(report, "CONTRACT_VALUE_INVALID", "constraints.direction", "Unsupported traversal direction.", value=direction)
    normalized["direction"] = direction
    policy = constraints.get("object_version_policy", "current")
    if not isinstance(policy, str) or policy not in _VERSION_POLICIES:
        _issue(report, "CONTRACT_VALUE_INVALID", "constraints.object_version_policy", "Unsupported object version policy.", value=policy)
    normalized["object_version_policy"] = policy
    version_ids = constraints.get("version_ids", [])
    normalized["version_ids"] = _string_list(
        report, version_ids, "constraints.version_ids"
    ) or ()
    if policy == "pinned" and not normalized["version_ids"]:
        _issue(report, "CONTRACT_FIELD_REQUIRED", "constraints.version_ids", "Pinned version policy requires version_ids.")
    normalized["ontology_release_id"] = constraints.get("ontology_release_id")
    if normalized["ontology_release_id"] is not None and (
        not isinstance(normalized["ontology_release_id"], str)
        or not normalized["ontology_release_id"].strip()
    ):
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", "constraints.ontology_release_id", "Expected a non-empty release ID.", value=normalized["ontology_release_id"])
    normalized["valid_at"] = _timestamp(
        report, constraints.get("valid_at"), "constraints.valid_at"
    )
    normalized["recorded_at_or_before"] = _timestamp(
        report,
        constraints.get("recorded_at_or_before"),
        "constraints.recorded_at_or_before",
    )
    normalized["claim_types"] = _string_list(
        report,
        constraints.get("claim_types", []),
        "constraints.claim_types",
        allowed=frozenset(CLAIM_TYPES),
    ) or ()
    normalized["evidence_roles"] = _string_list(
        report,
        constraints.get("evidence_roles", []),
        "constraints.evidence_roles",
        allowed=frozenset(EVIDENCE_ROLES),
    ) or ()
    normalized["required_evidence_roles"] = _string_list(
        report,
        constraints.get("required_evidence_roles", []),
        "constraints.required_evidence_roles",
        allowed=frozenset(EVIDENCE_ROLES),
    ) or ()
    if (
        normalized["evidence_roles"]
        and not set(normalized["required_evidence_roles"])
        <= set(normalized["evidence_roles"])
    ):
        _issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "constraints.required_evidence_roles",
            "Required evidence roles must be included by evidence_roles.",
            value=normalized["required_evidence_roles"],
            rule_id="graph.evidence.roles",
        )
    minimum = constraints.get("min_confidence", 0.0)
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, (int, float))
        or not math.isfinite(float(minimum))
        or not 0.0 <= float(minimum) <= 1.0
    ):
        _issue(report, "CONTRACT_VALUE_INVALID", "constraints.min_confidence", "Confidence must be between 0 and 1.", value=minimum)
        minimum = 0.0
    normalized["min_confidence"] = float(minimum)
    for name in ("require_direct_seed", "require_evidence"):
        value = constraints.get(name, name == "require_direct_seed")
        if not isinstance(value, bool):
            _issue(report, "CONTRACT_FIELD_TYPE_INVALID", f"constraints.{name}", "Expected a boolean.", value=value)
        normalized[name] = value
    for name, (lower, upper, default) in _LIMITS.items():
        value = constraints.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or not lower <= value <= upper:
            _issue(report, "CONTRACT_VALUE_INVALID", f"constraints.{name}", f"Must be an integer between {lower} and {upper}.", value=value)
            value = default
        normalized[name] = value
    cycle = constraints.get("cycle_policy", "skip")
    if not isinstance(cycle, str) or cycle not in _CYCLE_POLICIES:
        _issue(report, "CONTRACT_VALUE_INVALID", "constraints.cycle_policy", "Unsupported cycle policy.", value=cycle)
    normalized["cycle_policy"] = cycle
    duplicate = constraints.get("duplicate_path_policy", "deduplicate")
    if not isinstance(duplicate, str) or duplicate not in _DUPLICATE_POLICIES:
        _issue(report, "CONTRACT_VALUE_INVALID", "constraints.duplicate_path_policy", "Unsupported duplicate-path policy.", value=duplicate)
    normalized["duplicate_path_policy"] = duplicate
    projection = constraints.get("projection")
    normalized["projection"] = (
        _string_list(
            report,
            projection,
            "constraints.projection",
            allowed=_PROJECTION_FIELDS,
            allow_empty=False,
        )
        if projection is not None
        else None
    )
    return normalized


def _node_record(
    connection: sqlite3.Connection, node_id: str
) -> dict[str, Any] | None:
    specifications = (
        (
            "object_version",
            """
            SELECT v.version_id AS node_id, 'object_version' AS node_type,
                   v.*, o.object_type, o.canonical_key,
                   o.current_version_id,
                   CASE WHEN o.current_version_id = v.version_id THEN 1 ELSE 0 END
                       AS is_current
            FROM object_versions v JOIN knowledge_objects o USING(object_id)
            WHERE v.version_id = ?
            """,
        ),
        (
            "object",
            """
            SELECT object_id AS node_id, 'object' AS node_type, *
            FROM knowledge_objects WHERE object_id = ?
            """,
        ),
        (
            "ontology_term_version",
            """
            SELECT tv.term_version_id AS node_id,
                   'ontology_term_version' AS node_type, tv.*, t.type_key,
                   t.canonical_key, r.status AS release_status
            FROM ontology_term_versions tv
            JOIN ontology_terms t USING(term_id)
            JOIN ontology_releases r USING(ontology_release_id)
            WHERE tv.term_version_id = ?
            """,
        ),
        (
            "ontology_term",
            """
            SELECT term_id AS node_id, 'ontology_term' AS node_type, *
            FROM ontology_terms WHERE term_id = ?
            """,
        ),
        (
            "thinker",
            """
            SELECT thinker_id AS node_id, 'thinker' AS node_type, *
            FROM thinkers WHERE thinker_id = ?
            """,
        ),
        (
            "thinker_position",
            """
            SELECT position_assertion_id AS node_id,
                   'thinker_position' AS node_type, *
            FROM thinker_position_assertions WHERE position_assertion_id = ?
            """,
        ),
        (
            "temporal_assertion",
            """
            SELECT assertion_id AS node_id, 'temporal_assertion' AS node_type, *
            FROM assertions WHERE assertion_id = ?
            """,
        ),
        (
            "anchor",
            """
            SELECT anchor_id AS node_id, 'anchor' AS node_type, *
            FROM anchors WHERE anchor_id = ?
            """,
        ),
        (
            "source_revision",
            """
            SELECT revision_id AS node_id, 'source_revision' AS node_type, *
            FROM source_revisions WHERE revision_id = ?
            """,
        ),
        (
            "source",
            """
            SELECT source_id AS node_id, 'source' AS node_type, *
            FROM sources WHERE source_id = ?
            """,
        ),
    )
    for _family, sql in specifications:
        row = _one(connection, sql, (node_id,))
        if row is not None:
            return row
    return None


def _validate_seed_against_database(
    connection: sqlite3.Connection,
    seed_ids: Sequence[str],
    constraints: Mapping[str, Any],
    report: ValidationReport,
) -> None:
    allowed_families = set(constraints["node_families"])
    pinned = set(constraints["version_ids"])
    for index, node_id in enumerate(seed_ids):
        row = _node_record(connection, node_id)
        path = f"seed.node_ids[{index}]"
        if row is None:
            _issue(report, "RELATION_ENDPOINT_DOMAIN_INVALID", path, "Seed node does not exist in the database.", value=node_id, rule_id="graph.seed.exists")
            continue
        if row["node_type"] not in allowed_families:
            _issue(report, "RELATION_ENDPOINT_DOMAIN_INVALID", path, "Seed node family is outside the plan allowlist.", value={"node_id": node_id, "node_type": row["node_type"]}, rule_id="graph.seed.family")
        if row["node_type"] == "object_version":
            policy = constraints["object_version_policy"]
            if policy == "current" and not row["is_current"]:
                _issue(report, "RELATION_RETIRED_ENDPOINT", path, "Seed object version is not current.", value=node_id, rule_id="graph.seed.version.current")
            if policy == "pinned" and node_id not in pinned:
                _issue(report, "RELATION_ENDPOINT_DOMAIN_INVALID", path, "Seed object version is outside version_ids.", value=node_id, rule_id="graph.seed.version.pinned")
            if row["retired_at"] is not None:
                _issue(report, "RELATION_RETIRED_ENDPOINT", path, "Seed object version is retired.", value=node_id, rule_id="graph.seed.version.active")
        if row["node_type"] == "object":
            policy = constraints["object_version_policy"]
            if policy == "current":
                version = _one(
                    connection,
                    """
                    SELECT version_id, retired_at FROM object_versions
                    WHERE version_id = ?
                    """,
                    (row["current_version_id"],),
                )
                if version is None or version["retired_at"] is not None:
                    _issue(
                        report,
                        "RELATION_RETIRED_ENDPOINT",
                        path,
                        "Canonical object has no active current version.",
                        value=node_id,
                        rule_id="graph.seed.object.current",
                    )
            elif policy == "pinned":
                matching = _one(
                    connection,
                    f"""
                    SELECT version_id FROM object_versions
                    WHERE object_id = ? AND retired_at IS NULL
                      AND version_id IN ({
                          ", ".join("?" for _ in pinned)
                      })
                    LIMIT 1
                    """,
                    (node_id, *sorted(pinned)),
                ) if pinned else None
                if matching is None:
                    _issue(
                        report,
                        "RELATION_ENDPOINT_DOMAIN_INVALID",
                        path,
                        "Canonical object has no active pinned version.",
                        value=node_id,
                        rule_id="graph.seed.object.pinned",
                    )
            elif policy == "all_active" and _one(
                connection,
                """
                SELECT version_id FROM object_versions
                WHERE object_id = ? AND retired_at IS NULL LIMIT 1
                """,
                (node_id,),
            ) is None:
                _issue(
                    report,
                    "RELATION_RETIRED_ENDPOINT",
                    path,
                    "Canonical object has no active version.",
                    value=node_id,
                    rule_id="graph.seed.object.active",
                )
        if row["node_type"] == "ontology_term_version":
            release_id = _effective_release_id(
                connection, constraints["ontology_release_id"]
            )
            if release_id and row["ontology_release_id"] != release_id:
                _issue(report, "RELATION_RELEASE_INVALID", path, "Seed ontology version belongs to a different release.", value=node_id, rule_id="graph.seed.release")
            if row["status"] in {"deprecated", "retired"} or row["release_status"] == "retired":
                _issue(report, "RELATION_RETIRED_ENDPOINT", path, "Seed ontology version is retired.", value=node_id, rule_id="graph.seed.ontology.active")
        if row["node_type"] == "ontology_term":
            release_id = _effective_release_id(
                connection, constraints["ontology_release_id"]
            )
            version = _one(
                connection,
                """
                SELECT tv.term_version_id, tv.status,
                       release.status AS release_status
                FROM ontology_term_versions tv
                JOIN ontology_releases release USING(ontology_release_id)
                WHERE tv.term_id = ? AND tv.ontology_release_id = ?
                """,
                (node_id, release_id),
            ) if release_id else None
            if version is None:
                _issue(
                    report,
                    "RELATION_RELEASE_INVALID",
                    path,
                    "Canonical ontology term has no version in the selected release.",
                    value={"term_id": node_id, "ontology_release_id": release_id},
                    rule_id="graph.seed.term.release",
                )
            elif (
                version["status"] in {"deprecated", "retired"}
                or version["release_status"] == "retired"
            ):
                _issue(
                    report,
                    "RELATION_RETIRED_ENDPOINT",
                    path,
                    "Canonical ontology term has no active version in the selected release.",
                    value=node_id,
                    rule_id="graph.seed.term.active",
                )


def validate_graph_plan(
    plan: Mapping[str, Any],
    connection: sqlite3.Connection | None = None,
) -> ValidationReport:
    """Validate the complete plan before any graph snapshot or traversal."""

    report = ValidationReport()
    if not isinstance(plan, Mapping):
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", "", "Graph plan must be an object.", value=plan)
        return report
    for field in sorted(set(plan) - _PLAN_KEYS):
        _issue(report, "CONTRACT_FIELD_UNKNOWN", field, "Unknown graph-plan field.", value=field)
    for field in sorted(_PLAN_KEYS - set(plan)):
        _issue(report, "CONTRACT_FIELD_REQUIRED", field, "Required graph-plan field is missing.")
    if plan.get("plan_version") != GRAPH_PLAN_VERSION:
        _issue(report, "CONTRACT_VALUE_INVALID", "plan_version", "Only clean graph plans are supported.", value=plan.get("plan_version"))

    seed = plan.get("seed")
    seed_ids: tuple[str, ...] = ()
    if not isinstance(seed, Mapping):
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", "seed", "Seed must be an object.", value=seed)
    else:
        for field in sorted(set(seed) - _SEED_KEYS):
            _issue(report, "CONTRACT_FIELD_UNKNOWN", f"seed.{field}", "Unknown seed field.", value=field)
        for field in sorted(_SEED_KEYS - set(seed)):
            _issue(report, "CONTRACT_FIELD_REQUIRED", f"seed.{field}", "Required seed field is missing.")
        seed_ids = _string_list(
            report, seed.get("node_ids"), "seed.node_ids", allow_empty=False
        ) or ()
        if (
            not isinstance(seed.get("origin"), str)
            or seed.get("origin") not in _SEED_ORIGINS
        ):
            _issue(report, "CONTRACT_VALUE_INVALID", "seed.origin", "Unsupported seed origin.", value=seed.get("origin"))

    raw_constraints = plan.get("constraints")
    if not isinstance(raw_constraints, Mapping):
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", "constraints", "Constraints must be an object.", value=raw_constraints)
        constraints = _normalize_constraints({}, report)
    else:
        constraints = _normalize_constraints(raw_constraints, report)
    if constraints["require_direct_seed"] and not seed_ids:
        _issue(report, "CONTRACT_FIELD_REQUIRED", "seed.node_ids", "A direct database-backed seed is required.")

    operations = plan.get("operations")
    if not isinstance(operations, list) or not operations:
        _issue(report, "CONTRACT_FIELD_TYPE_INVALID", "operations", "Operations must be a non-empty array.", value=operations)
        operations = []
    prior_ids: set[str] = set()
    result_kinds: dict[str, str] = {}
    for index, operation in enumerate(operations):
        base = f"operations[{index}]"
        if not isinstance(operation, Mapping):
            _issue(report, "CONTRACT_FIELD_TYPE_INVALID", base, "Operation must be an object.", value=operation)
            continue
        op = operation.get("op")
        schema = (
            GRAPH_OPERATION_SCHEMAS.get(op)
            if isinstance(op, str)
            else None
        )
        if schema is None:
            _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.op", "Operation is outside the closed graph operation set.", value=op)
            continue
        allowed = schema["required"] | schema["optional"]
        for field in sorted(set(operation) - allowed):
            _issue(report, "CONTRACT_FIELD_UNKNOWN", f"{base}.{field}", "Unknown field for this operation.", value=field)
        for field in sorted(schema["required"] - set(operation)):
            _issue(report, "CONTRACT_FIELD_REQUIRED", f"{base}.{field}", "Required operation field is missing.")
        available_references = set(prior_ids)
        step_id = operation.get("id")
        if not isinstance(step_id, str) or not step_id.strip():
            _issue(report, "CONTRACT_FIELD_TYPE_INVALID", f"{base}.id", "Operation id must be a non-empty string.", value=step_id)
        elif step_id in prior_ids:
            _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.id", "Operation ids must be unique.", value=step_id)
        else:
            prior_ids.add(step_id)
        references: list[tuple[str, Any]] = []
        for field in ("input", "left", "right"):
            if field in operation:
                references.append((field, operation[field]))
        if "inputs" in operation:
            inputs = _string_list(report, operation["inputs"], f"{base}.inputs", allow_empty=False) or ()
            references.extend(("inputs", item) for item in inputs)
        for field, reference in references:
            if (
                not isinstance(reference, str)
                or reference not in available_references
            ):
                _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.{field}", "Operation reference must name an earlier step.", value=reference)
        if "node_ids" in operation:
            node_ids = _string_list(report, operation["node_ids"], f"{base}.node_ids", allow_empty=False) or ()
            invented = sorted(set(node_ids) - set(seed_ids))
            if invented:
                _issue(report, "RELATION_ENDPOINT_DOMAIN_INVALID", f"{base}.node_ids", "lookup_nodes cannot introduce IDs outside the direct seed.", value=invented, rule_id="graph.lookup.seed_boundary")
        for field, allowed_names, qualify_family in (
            ("relations", _public_relations(), None),
            ("mapping_types", OBJECT_MAPPING_TYPES, OBJECT_ONTOLOGY_MAPPING_FAMILY),
            ("ontology_relations", ONTOLOGY_RELATIONSHIP_TYPES, ONTOLOGY_FAMILY),
            ("evidence_roles", frozenset(EVIDENCE_ROLES), None),
        ):
            if field in operation:
                _string_list(report, operation[field], f"{base}.{field}", allowed=allowed_names, allow_empty=False)
        for field in ("thinker_ids", "predicates"):
            if field in operation:
                _string_list(
                    report,
                    operation[field],
                    f"{base}.{field}",
                    allow_empty=False,
                )
        if "direction" in operation and (
            not isinstance(operation["direction"], str)
            or operation["direction"] not in _DIRECTIONS
        ):
            _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.direction", "Unsupported traversal direction.", value=operation["direction"])
        if "max_hops" in operation:
            value = operation["max_hops"]
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= constraints["max_hops"]:
                _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.max_hops", "Operation max_hops must fit the global cap.", value=value)
        if op == "rank_and_limit":
            limit = operation.get("limit")
            if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= constraints["max_nodes"]:
                _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.limit", "Rank limit must fit max_nodes.", value=limit)
            score_field = operation.get("score_field", "confidence")
            if (
                not isinstance(score_field, str)
                or score_field not in {"confidence", "path_length"}
            ):
                _issue(report, "CONTRACT_VALUE_INVALID", f"{base}.score_field", "Unsupported deterministic score field.", value=operation.get("score_field"))

        output_kind: str | None = None
        if op == "lookup_nodes":
            output_kind = "node"
        elif op in {
            "get_direct_edges",
            "get_inverse_view",
            "expand_path",
            "expand_ontology",
            "get_object_mappings",
        }:
            output_kind = "relation"
        elif op == "get_thinker_positions":
            output_kind = "thinker_position"
        elif op == "get_temporal_assertions":
            output_kind = "temporal_assertion"
        elif op == "get_evidence":
            output_kind = "evidence"
        elif op == "compare_subgraphs":
            output_kind = "comparison"

        if op in _NODE_INPUT_OPERATIONS:
            reference = operation.get("input")
            if (
                isinstance(reference, str)
                and reference in result_kinds
                and result_kinds[reference] != "node"
            ):
                _issue(
                    report,
                    "CONTRACT_VALUE_INVALID",
                    f"{base}.input",
                    "Operation requires node-shaped input.",
                    value={
                        "operation": op,
                        "result_kind": result_kinds[reference],
                    },
                    rule_id="graph.operation.result_kind",
                )
        elif op == "get_evidence":
            reference = operation.get("input")
            if (
                isinstance(reference, str)
                and reference in result_kinds
                and result_kinds[reference]
                not in {
                    "node",
                    "relation",
                    "thinker_position",
                    "temporal_assertion",
                    "evidence",
                }
            ):
                _issue(
                    report,
                    "CONTRACT_VALUE_INVALID",
                    f"{base}.input",
                    "Evidence lookup cannot consume this result shape.",
                    value=result_kinds[reference],
                    rule_id="graph.operation.result_kind",
                )
        elif op in {
            "compare_subgraphs",
            "exclude_results",
            "intersect_results",
            "union_results",
        }:
            references = (
                [operation.get("left"), operation.get("right")]
                if op in {"compare_subgraphs", "exclude_results"}
                else operation.get("inputs", [])
            )
            kinds = {
                result_kinds[reference]
                for reference in references
                if isinstance(reference, str) and reference in result_kinds
            }
            if len(kinds) > 1:
                _issue(
                    report,
                    "CONTRACT_VALUE_INVALID",
                    f"{base}.inputs",
                    "Set and comparison operations require compatible result shapes.",
                    value=sorted(kinds),
                    rule_id="graph.operation.result_kind",
                )
            if op != "compare_subgraphs" and len(kinds) == 1:
                output_kind = next(iter(kinds))
        elif op == "rank_and_limit":
            reference = operation.get("input")
            if isinstance(reference, str) and reference in result_kinds:
                output_kind = result_kinds[reference]

        if (
            isinstance(step_id, str)
            and step_id.strip()
            and step_id not in result_kinds
            and output_kind is not None
        ):
            result_kinds[step_id] = output_kind

    if connection is not None:
        release_id = constraints["ontology_release_id"]
        if isinstance(release_id, str) and release_id:
            release = _one(
                connection,
                """
                SELECT ontology_release_id, status FROM ontology_releases
                WHERE ontology_release_id = ?
                """,
                (release_id,),
            )
            if release is None:
                _issue(report, "RELATION_RELEASE_INVALID", "constraints.ontology_release_id", "Ontology release does not exist.", value=release_id, rule_id="graph.release.exists")
            elif release["status"] == "retired":
                _issue(report, "RELATION_RETIRED_ENDPOINT", "constraints.ontology_release_id", "Ontology release is retired.", value=release_id, rule_id="graph.release.active")
        for index, version_id in enumerate(constraints["version_ids"]):
            if _one(connection, "SELECT version_id FROM object_versions WHERE version_id = ?", (version_id,)) is None:
                _issue(report, "RELATION_ENDPOINT_DOMAIN_INVALID", f"constraints.version_ids[{index}]", "Pinned object version does not exist.", value=version_id, rule_id="graph.version.exists")
        _validate_seed_against_database(connection, seed_ids, constraints, report)
    return report


def _effective_release_id(
    connection: sqlite3.Connection, requested: str | None
) -> str | None:
    if requested:
        return requested
    row = _one(
        connection,
        """
        SELECT ontology_release_id FROM ontology_releases
        WHERE status = 'active'
        ORDER BY created_at DESC, ontology_release_id DESC LIMIT 1
        """,
    )
    return str(row["ontology_release_id"]) if row else None


def _portable_href(
    stored_path: str,
    element_id: str,
) -> tuple[str | None, str | None]:
    path = PurePosixPath(stored_path)
    unsafe = (
        not stored_path
        or stored_path.startswith("/")
        or "\\" in stored_path
        or ":" in stored_path
        or "?" in stored_path
        or "#" in stored_path
        or "//" in stored_path
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.suffix.lower() != ".html"
        or not element_id
    )
    if unsafe:
        return None, "Source path is not a trusted relative semantic-HTML path."
    return (
        f"{quote(stored_path, safe='/')}#{quote(element_id, safe='')}",
        None,
    )


def _lookup_seed_rows(
    connection: sqlite3.Connection,
    node_ids: Sequence[str],
    constraints: Mapping[str, Any],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for node_id in sorted(set(node_ids)):
        row = _node_record(connection, node_id)
        if row is None:
            continue
        if row["node_type"] != "object":
            if row["node_type"] == "ontology_term":
                release_id = _effective_release_id(
                    connection, constraints["ontology_release_id"]
                )
                version = _one(
                    connection,
                    """
                    SELECT term_version_id FROM ontology_term_versions
                    WHERE term_id = ? AND ontology_release_id = ?
                      AND status NOT IN ('deprecated', 'retired')
                    """,
                    (node_id, release_id),
                ) if release_id else None
                if version is not None:
                    resolved = _node_record(
                        connection, str(version["term_version_id"])
                    )
                    if (
                        resolved is not None
                        and resolved["release_status"] != "retired"
                    ):
                        result.append(resolved)
            else:
                result.append(row)
            continue
        policy = constraints["object_version_policy"]
        if policy == "current":
            version_ids = (
                [row["current_version_id"]] if row["current_version_id"] else []
            )
        elif policy == "pinned":
            version_ids = [
                item["version_id"]
                for item in _rows(
                    connection,
                    f"""
                    SELECT version_id FROM object_versions
                    WHERE object_id = ? AND retired_at IS NULL
                      AND version_id IN ({
                          ", ".join("?" for _ in constraints["version_ids"])
                      })
                    ORDER BY version_number, version_id
                    """,
                    (node_id, *constraints["version_ids"]),
                )
            ]
        else:
            version_ids = [
                item["version_id"]
                for item in _rows(
                    connection,
                    """
                    SELECT version_id FROM object_versions
                    WHERE object_id = ? AND retired_at IS NULL
                    ORDER BY version_number, version_id
                    """,
                    (node_id,),
                )
            ]
        for version_id in version_ids:
            version = _node_record(connection, str(version_id))
            if version is not None and version["retired_at"] is None:
                result.append(version)
    return _deduplicate(result)


def _evidence_rows(
    connection: sqlite3.Connection,
    evidence_records: Iterable[Mapping[str, Any] | str],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    normalized: list[dict[str, str | None]] = []
    for value in evidence_records:
        if isinstance(value, str):
            normalized.append(
                {
                    "evidence_id": value,
                    "anchor_id": value,
                    "evidence_role": None,
                    "exact_excerpt": None,
                }
            )
        else:
            anchor_id = value.get("anchor_id")
            if not isinstance(anchor_id, str) or not anchor_id:
                continue
            evidence_id = value.get("evidence_id")
            normalized.append(
                {
                    "evidence_id": (
                        str(evidence_id)
                        if isinstance(evidence_id, str) and evidence_id
                        else anchor_id
                    ),
                    "anchor_id": anchor_id,
                    "evidence_role": (
                        str(value["evidence_role"])
                        if value.get("evidence_role") is not None
                        else None
                    ),
                    "exact_excerpt": (
                        str(value["exact_excerpt"])
                        if value.get("exact_excerpt") is not None
                        else None
                    ),
                }
            )
    unique = {
        json.dumps(
            item,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ): item
        for item in normalized
    }
    for fingerprint in sorted(unique):
        evidence = unique[fingerprint]
        anchor_id = str(evidence["anchor_id"])
        row = _one(
            connection,
            """
            SELECT a.*, r.revision_id, r.source_id, r.title AS source_title,
                   r.stored_path, r.revision_number, r.revision_sha256
            FROM anchors a
            JOIN source_revisions r ON r.revision_id = a.source_revision_id
            WHERE a.anchor_id = ?
            """,
            (anchor_id,),
        )
        if row is None:
            continue
        element_id = str(row["start_element_id"])
        stored_path = str(row["stored_path"])
        portable_href, unavailable_reason = _portable_href(
            stored_path, element_id
        )
        result.append(
            {
                "evidence_id": evidence["evidence_id"],
                "anchor_id": anchor_id,
                "source_revision_id": row["revision_id"],
                "source_id": row["source_id"],
                "source_title": row["source_title"],
                "revision_number": row["revision_number"],
                "revision_sha256": row["revision_sha256"],
                "exact_excerpt": (
                    evidence["exact_excerpt"] or row["exact_text"]
                ),
                "anchor_exact_text": row["exact_text"],
                "evidence_role": evidence["evidence_role"],
                "start_element_id": element_id,
                "end_element_id": row["end_element_id"],
                "portable_href": portable_href,
                "portable_href_unavailable_reason": unavailable_reason,
                "timestamp_start": row["timestamp_start"],
                "timestamp_end": row["timestamp_end"],
            }
        )
    return result


def _relation_evidence(
    connection: sqlite3.Connection,
    relationship_id: str,
    allowed_roles: frozenset[str],
) -> tuple[dict[str, str], ...]:
    rows = _rows(
        connection,
        """
        SELECT evidence_id, anchor_id, evidence_role, exact_excerpt
        FROM relationship_evidence
        WHERE relationship_id = ?
        ORDER BY anchor_id, evidence_role, evidence_id
        """,
        (relationship_id,),
    )
    if allowed_roles:
        rows = [row for row in rows if row["evidence_role"] in allowed_roles]
    return tuple(
        {
            "evidence_id": str(row["evidence_id"]),
            "anchor_id": str(row["anchor_id"]),
            "evidence_role": str(row["evidence_role"]),
            "exact_excerpt": str(row["exact_excerpt"]),
        }
        for row in rows
    )


def _edge_is_allowed(
    edge: Mapping[str, Any],
    constraints: Mapping[str, Any],
) -> bool:
    if edge.get("source_retired") or edge.get("target_retired") or edge.get("retired"):
        return False
    if edge["family"] not in constraints["relation_families"]:
        return False
    if float(edge["confidence"]) < constraints["min_confidence"]:
        return False
    if constraints["claim_types"] and edge["claim_type"] not in constraints["claim_types"]:
        return False
    cutoff = constraints["recorded_at_or_before"]
    if cutoff and edge.get("recorded_at"):
        recorded = _instant(edge["recorded_at"])
        cutoff_instant = _instant(cutoff)
        if (
            recorded is None
            or cutoff_instant is None
            or recorded > cutoff_instant
        ):
            return False
    policy = constraints["object_version_policy"]
    if edge["family"] in {OBJECT_FAMILY, OBJECT_ONTOLOGY_MAPPING_FAMILY}:
        object_ids = (
            (edge["source_id"], edge["target_id"])
            if edge["family"] == OBJECT_FAMILY
            else (edge["source_id"],)
        )
        if policy == "pinned" and any(
            item not in constraints["version_ids"] for item in object_ids
        ):
            return False
        if policy == "current" and not all(edge.get("object_current_flags", ())):
            return False
    return True


def _read_edge_snapshot(
    connection: sqlite3.Connection,
    constraints: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], bool]:
    """Read a deterministic, globally bounded canonical edge snapshot."""

    release_id = _effective_release_id(
        connection, constraints["ontology_release_id"]
    )
    allowed_roles = frozenset(constraints["evidence_roles"])
    required_roles = frozenset(constraints["required_evidence_roles"])
    edges: list[dict[str, Any]] = []

    for row in _rows(
        connection,
        """
        SELECT rel.*, source_object.current_version_id AS source_current,
               target_object.current_version_id AS target_current,
               source_version.retired_at AS source_retired_at,
               target_version.retired_at AS target_retired_at
        FROM object_relationships rel
        JOIN object_versions source_version
          ON source_version.version_id = rel.source_version_id
        JOIN knowledge_objects source_object
          ON source_object.object_id = source_version.object_id
        JOIN object_versions target_version
          ON target_version.version_id = rel.target_version_id
        JOIN knowledge_objects target_object
          ON target_object.object_id = target_version.object_id
        WHERE rel.retired_at IS NULL
        ORDER BY rel.relationship_id
        """,
    ):
        evidence_records = _relation_evidence(
            connection, str(row["relationship_id"]), allowed_roles
        )
        evidence_ids = tuple(
            item["evidence_id"] for item in evidence_records
        )
        edge = {
            "relationship_id": str(row["relationship_id"]),
            "family": OBJECT_FAMILY,
            "stored_name": str(row["relationship_type"]),
            "source_id": str(row["source_version_id"]),
            "target_id": str(row["target_version_id"]),
            "source_domain": "object_version",
            "target_domain": "object_version",
            "confidence": float(row["confidence"]),
            "claim_type": str(row["claim_type"]),
            "recorded_at": row["recorded_at"],
            "valid_from": None,
            "valid_to": None,
            "source_retired": row["source_retired_at"] is not None,
            "target_retired": row["target_retired_at"] is not None,
            "evidence_ids": list(evidence_ids),
            "object_current_flags": (
                row["source_current"] == row["source_version_id"],
                row["target_current"] == row["target_version_id"],
            ),
            "_evidence_records": list(evidence_records),
        }
        if _edge_is_allowed(edge, constraints) and (
            (not allowed_roles or evidence_records)
            and (not constraints["require_evidence"] or evidence_records)
            and required_roles
            <= {
                record["evidence_role"] for record in evidence_records
            }
        ):
            edges.append(edge)

    if release_id:
        ontology_rows = _rows(
            connection,
            """
            SELECT rel.*, release.created_at AS recorded_at,
                   source.status AS source_status,
                   target.status AS target_status,
                   release.status AS release_status
            FROM ontology_relationships rel
            JOIN ontology_releases release USING(ontology_release_id)
            JOIN ontology_term_versions source
              ON source.term_version_id = rel.source_term_version_id
            JOIN ontology_term_versions target
              ON target.term_version_id = rel.target_term_version_id
            WHERE rel.ontology_release_id = ?
            ORDER BY rel.relationship_id
            """,
            (release_id,),
        )
        for row in ontology_rows:
            evidence_records = (
                (
                    {
                        "evidence_id": (
                            f"{row['relationship_id']}:"
                            f"evidence:{row['evidence_anchor_id']}"
                        ),
                        "anchor_id": str(row["evidence_anchor_id"]),
                        "evidence_role": "support",
                        "exact_excerpt": None,
                    },
                )
                if row["evidence_anchor_id"]
                and (not allowed_roles or "support" in allowed_roles)
                else ()
            )
            edge = {
                "relationship_id": str(row["relationship_id"]),
                "family": ONTOLOGY_FAMILY,
                "stored_name": str(row["relationship_type"]),
                "source_id": str(row["source_term_version_id"]),
                "target_id": str(row["target_term_version_id"]),
                "source_domain": "ontology_term_version",
                "target_domain": "ontology_term_version",
                "source_release_id": release_id,
                "target_release_id": release_id,
                "confidence": float(row["confidence"]),
                "claim_type": str(row["claim_type"]),
                "recorded_at": row["recorded_at"],
                "valid_from": None,
                "valid_to": None,
                "source_retired": (
                    row["source_status"] in {"deprecated", "retired"}
                    or row["release_status"] == "retired"
                ),
                "target_retired": (
                    row["target_status"] in {"deprecated", "retired"}
                    or row["release_status"] == "retired"
                ),
                "evidence_ids": [
                    record["evidence_id"] for record in evidence_records
                ],
                "system_derived_source_ids": (
                    []
                    if evidence_records
                    else [f"ontology_release:{release_id}"]
                ),
                "_evidence_records": list(evidence_records),
            }
            if _edge_is_allowed(edge, constraints) and (
                (not allowed_roles or evidence_records)
                and (
                    not constraints["require_evidence"]
                    or evidence_records
                )
                and required_roles
                <= {
                    record["evidence_role"]
                    for record in evidence_records
                }
            ):
                edges.append(edge)

        mapping_rows = _rows(
            connection,
            """
            SELECT mapping.*, term.ontology_release_id,
                   term.created_at AS recorded_at, term.status AS target_status,
                   release.status AS release_status,
                   object_version.retired_at AS source_retired_at,
                   object_row.current_version_id AS source_current
            FROM object_ontology_mappings mapping
            JOIN ontology_term_versions term USING(term_version_id)
            JOIN ontology_releases release USING(ontology_release_id)
            JOIN object_versions object_version USING(version_id)
            JOIN knowledge_objects object_row USING(object_id)
            WHERE term.ontology_release_id = ?
            ORDER BY mapping.mapping_id
            """.replace(
                "JOIN object_versions object_version USING(version_id)",
                "JOIN object_versions object_version"
                " ON object_version.version_id = mapping.object_version_id",
            ),
            (release_id,),
        )
        for row in mapping_rows:
            evidence_records = (
                (
                    {
                        "evidence_id": (
                            f"{row['mapping_id']}:"
                            f"evidence:{row['evidence_anchor_id']}"
                        ),
                        "anchor_id": str(row["evidence_anchor_id"]),
                        "evidence_role": "support",
                        "exact_excerpt": None,
                    },
                )
                if row["evidence_anchor_id"]
                and (not allowed_roles or "support" in allowed_roles)
                else ()
            )
            edge = {
                "relationship_id": str(row["mapping_id"]),
                "family": OBJECT_ONTOLOGY_MAPPING_FAMILY,
                "stored_name": str(row["mapping_type"]),
                "source_id": str(row["object_version_id"]),
                "target_id": str(row["term_version_id"]),
                "source_domain": "object_version",
                "target_domain": "ontology_term_version",
                "target_release_id": release_id,
                "confidence": float(row["confidence"]),
                "claim_type": str(row["claim_type"]),
                "recorded_at": row["recorded_at"],
                "valid_from": None,
                "valid_to": None,
                "source_retired": row["source_retired_at"] is not None,
                "target_retired": (
                    row["target_status"] in {"deprecated", "retired"}
                    or row["release_status"] == "retired"
                ),
                "evidence_ids": [
                    record["evidence_id"] for record in evidence_records
                ],
                "system_derived_source_ids": (
                    []
                    if evidence_records
                    else [f"ontology_release:{release_id}"]
                ),
                "object_current_flags": (
                    row["source_current"] == row["object_version_id"],
                ),
                "_evidence_records": list(evidence_records),
            }
            if _edge_is_allowed(edge, constraints) and (
                (not allowed_roles or evidence_records)
                and (
                    not constraints["require_evidence"]
                    or evidence_records
                )
                and required_roles
                <= {
                    record["evidence_role"]
                    for record in evidence_records
                }
            ):
                edges.append(edge)

    edges.sort(
        key=lambda edge: (
            edge["family"],
            edge["stored_name"],
            edge["source_id"],
            edge["target_id"],
            edge["relationship_id"],
        )
    )
    cap = constraints["max_nodes"] * constraints["max_edges_per_node"]
    truncated = len(edges) > cap
    edges = edges[:cap]
    return edges, {edge["relationship_id"]: edge for edge in edges}, truncated


def _directions(value: str) -> tuple[str, ...]:
    if value == "both":
        return ("forward", "reverse")
    return (value,)


def _input_node_ids(items: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    values: set[str] = set()
    for item in items:
        for field in (
            "node_id",
            "version_id",
            "current_version_id",
            "term_version_id",
            "thinker_id",
            "position_assertion_id",
            "assertion_id",
            "source_id",
            "target_id",
        ):
            value = item.get(field)
            if isinstance(value, str) and value:
                values.add(value)
    return tuple(sorted(values))


def _relation_allowlist(
    values: Sequence[str] | None,
    fallback: Sequence[str] | None,
) -> tuple[str, ...] | None:
    selected = values if values is not None else fallback
    return tuple(selected) if selected is not None else None


def _traversal_allowlist(
    relations: Sequence[str] | None,
    direction: str,
) -> tuple[str, ...] | None:
    if relations is None or direction == "forward":
        return tuple(relations) if relations is not None else None
    reverse: set[str] = set()
    for qualified in relations:
        relation = RELATION_REGISTRY.get(qualified)
        if relation is not None and relation.inverse_view_name:
            reverse.add(
                qualify_relation(relation.family, relation.inverse_view_name)
            )
        else:
            reverse.add(qualified)
    if direction == "both":
        reverse.update(relations)
    return tuple(sorted(reverse))


def _edge_matches_relation(
    edge: Mapping[str, Any],
    allowlist: Sequence[str] | None,
) -> bool:
    if allowlist is None:
        return True
    relation = RELATION_REGISTRY[
        qualify_relation(edge["family"], edge["stored_name"])
    ]
    public = {relation.qualified_name}
    if relation.inverse_view_name:
        public.add(qualify_relation(relation.family, relation.inverse_view_name))
    return bool(public & set(allowlist))


def _node_type(connection: sqlite3.Connection, node_id: str) -> str:
    row = _node_record(connection, node_id)
    return str(row["node_type"]) if row else "unresolved"


def _enrich_relation_result(
    connection: sqlite3.Connection,
    result: Mapping[str, Any],
    edge_by_id: Mapping[str, Mapping[str, Any]],
    *,
    snapshot_truncated: bool,
) -> dict[str, Any]:
    item = dict(result)
    path_nodes = list(item.get("path_node_ids", ()))
    relationship_ids = list(item.get("path_relationship_ids", ()))
    path_edges: list[dict[str, Any]] = []
    canonical_edges: list[dict[str, Any]] = []
    all_evidence: list[dict[str, Any]] = []
    for index, relationship_id in enumerate(relationship_ids):
        edge = edge_by_id[relationship_id]
        traversal_source = path_nodes[index]
        traversal_target = path_nodes[index + 1]
        direction = (
            "forward"
            if (
                traversal_source == edge["source_id"]
                and traversal_target == edge["target_id"]
            )
            else "reverse"
        )
        evidence_records = edge.get("_evidence_records", ())
        evidence = _evidence_rows(connection, evidence_records)
        all_evidence.extend(evidence)
        path_edges.append(
            {
                "relationship_id": relationship_id,
                "family": edge["family"],
                "stored_relation": edge["stored_name"],
                "traversal_direction": direction,
                "direct": True,
                "derived": False,
                "confidence": edge["confidence"],
                "claim_type": edge["claim_type"],
                "recorded_at": edge.get("recorded_at"),
                "valid_from": edge.get("valid_from"),
                "valid_to": edge.get("valid_to"),
                "ontology_release_id": (
                    edge.get("source_release_id")
                    or edge.get("target_release_id")
                ),
                "evidence_ids": [
                    record["evidence_id"] for record in evidence_records
                ],
                "evidence_anchor_ids": sorted(
                    {
                        record["anchor_id"]
                        for record in evidence_records
                        if record.get("anchor_id")
                    }
                ),
                "system_source_ids": list(
                    edge.get("system_derived_source_ids", ())
                ),
            }
        )
        canonical_edges.append(
            {
                "relationship_id": relationship_id,
                "family": edge["family"],
                "stored_relation": edge["stored_name"],
                "source_id": edge["source_id"],
                "target_id": edge["target_id"],
                "claim_type": edge["claim_type"],
                "confidence": edge["confidence"],
                "recorded_at": edge.get("recorded_at"),
                "ontology_release_id": (
                    edge.get("source_release_id")
                    or edge.get("target_release_id")
                ),
            }
        )
    evidence_by_identity = {
        json.dumps(
            {
                "evidence_id": row.get("evidence_id"),
                "anchor_id": row.get("anchor_id"),
                "evidence_role": row.get("evidence_role"),
                "exact_excerpt": row.get("exact_excerpt"),
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ): row
        for row in all_evidence
    }
    item["evidence_path"] = {
        "node_ids": path_nodes,
        "node_types": [
            _node_type(connection, node_id) for node_id in path_nodes
        ],
        "edges": path_edges,
        "object_version_ids": [
            node_id
            for node_id in path_nodes
            if _node_type(connection, node_id) == "object_version"
        ],
        "ontology_term_version_ids": [
            node_id
            for node_id in path_nodes
            if _node_type(connection, node_id) == "ontology_term_version"
        ],
        "derivation_rule_ids": list(
            dict.fromkeys(
                [
                    item.get("rule_id"),
                    *item.get("composition_rule_ids", ()),
                ]
            )
        ),
        "confidence_policy": item.get("confidence_policy"),
        "evidence": [
            evidence_by_identity[key]
            for key in sorted(evidence_by_identity)
        ],
        "evidence_unavailable_reason": (
            None
            if evidence_by_identity
            else "Canonical supporting edges have no anchor evidence."
        ),
        "truncated": snapshot_truncated,
    }
    item["canonical_edges"] = canonical_edges
    return item


def _derive(
    connection: sqlite3.Connection,
    snapshot: Sequence[Mapping[str, Any]],
    edge_by_id: Mapping[str, Mapping[str, Any]],
    source_ids: Sequence[str],
    constraints: Mapping[str, Any],
    *,
    relations: Sequence[str] | None,
    direction: str,
    max_hops: int,
    snapshot_truncated: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    response = derive_relation_views(
        snapshot,
        source_ids=source_ids,
        relation_allowlist=relations,
        directions=_directions(direction),
        release_id=_effective_release_id(
            connection, constraints["ontology_release_id"]
        ),
        version_allowlist=None,
        max_hops=max_hops,
        max_nodes=constraints["max_nodes"],
        max_neighbors=constraints["max_edges_per_node"],
        max_paths=constraints["max_paths"],
    )
    if (
        constraints["cycle_policy"] == "abstain"
        and any(
            issue["code"] == "RELATION_HIERARCHY_CYCLE"
            for issue in response["validation"]["issues"]
        )
    ):
        return [], response
    items = [
        _enrich_relation_result(
            connection,
            result,
            edge_by_id,
            snapshot_truncated=snapshot_truncated,
        )
        for result in response["results"]
    ]
    if constraints["duplicate_path_policy"] == "deduplicate":
        items = _deduplicate(items)
    return items, response


def _item_key(item: Mapping[str, Any]) -> str:
    if item.get("path_relationship_ids") is not None:
        identity = {
            "result_kind": item.get("result_kind"),
            "derivation_kind": item.get("derivation_kind"),
            "relation_family": item.get("relation_family"),
            "relation": item.get("relation"),
            "source_id": item.get("source_id"),
            "target_id": item.get("target_id"),
            "path_relationship_ids": item.get("path_relationship_ids"),
        }
    else:
        identity = {
            key: item.get(key)
            for key in (
                "node_type",
                "node_id",
                "relationship_id",
                "position_assertion_id",
                "assertion_id",
                "anchor_id",
                "comparison",
            )
            if item.get(key) is not None
        }
        if not identity:
            identity = dict(item)
    return json.dumps(
        identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _deduplicate(
    items: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for item in items:
        rendered = dict(item)
        unique.setdefault(_item_key(rendered), rendered)
    return [unique[key] for key in sorted(unique)]


def _bounded(
    items: Iterable[Mapping[str, Any]],
    limit: int,
    *,
    deduplicate: bool,
) -> tuple[list[dict[str, Any]], bool]:
    values = [dict(item) for item in items]
    ordered = (
        _deduplicate(values)
        if deduplicate
        else sorted(
            values,
            key=lambda item: (
                _item_key(item),
                json.dumps(
                    item,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
            ),
        )
    )
    return ordered[:limit], len(ordered) > limit


def _canonical_direct_items(
    connection: sqlite3.Connection,
    snapshot: Sequence[Mapping[str, Any]],
    edge_by_id: Mapping[str, Mapping[str, Any]],
    input_ids: Sequence[str],
    *,
    direction: str,
    relations: Sequence[str] | None,
    max_edges_per_node: int,
    snapshot_truncated: bool,
) -> tuple[list[dict[str, Any]], bool]:
    seeds = set(input_ids)
    per_seed: dict[str, int] = {}
    results: list[dict[str, Any]] = []
    truncated = snapshot_truncated
    for edge in snapshot:
        if not _edge_matches_relation(edge, relations):
            continue
        matches: list[str] = []
        if direction in {"forward", "both"} and edge["source_id"] in seeds:
            matches.append(str(edge["source_id"]))
        if direction in {"reverse", "both"} and edge["target_id"] in seeds:
            matches.append(str(edge["target_id"]))
        if not matches:
            continue
        if all(per_seed.get(seed, 0) >= max_edges_per_node for seed in matches):
            truncated = True
            continue
        for seed in matches:
            per_seed[seed] = per_seed.get(seed, 0) + 1
        result = {
            "result_kind": "direct",
            "derivation_kind": "direct",
            "relation_family": edge["family"],
            "relation": edge["stored_name"],
            "source_id": edge["source_id"],
            "target_id": edge["target_id"],
            "relationship_id": edge["relationship_id"],
            "rule_id": "canonical.direct",
            "composition_rule_ids": [],
            "supporting_relationship_ids": [edge["relationship_id"]],
            "supporting_evidence_ids": list(edge.get("evidence_ids", ())),
            "path_node_ids": [edge["source_id"], edge["target_id"]],
            "path_relationship_ids": [edge["relationship_id"]],
            "path_length": 1,
            "claim_status": "direct-sourced",
            "system_derived": False,
            "confidence_policy": "canonical_edge",
            "confidence": edge["confidence"],
            "matched_seed_ids": sorted(set(matches)),
        }
        results.append(
            _enrich_relation_result(
                connection,
                result,
                edge_by_id,
                snapshot_truncated=truncated,
            )
        )
    return _deduplicate(results), truncated


def _temporal_match(
    row: Mapping[str, Any],
    constraints: Mapping[str, Any],
) -> bool:
    valid_at = constraints["valid_at"]
    if valid_at:
        instant = _instant(valid_at)
        valid_from = _instant(row.get("valid_from"))
        valid_to = _instant(row.get("valid_to"))
        if row.get("valid_from") and (
            instant is None or valid_from is None or valid_from > instant
        ):
            return False
        if row.get("valid_to") and (
            instant is None or valid_to is None or valid_to <= instant
        ):
            return False
    cutoff = constraints["recorded_at_or_before"]
    if cutoff and row.get("recorded_at"):
        recorded = _instant(row["recorded_at"])
        cutoff_instant = _instant(cutoff)
        if (
            recorded is None
            or cutoff_instant is None
            or recorded > cutoff_instant
        ):
            return False
    if row.get("retired_at") is not None:
        return False
    return float(row.get("confidence", 1.0)) >= constraints["min_confidence"]


def _position_items(
    connection: sqlite3.Connection,
    input_ids: Sequence[str],
    constraints: Mapping[str, Any],
    thinker_ids: Sequence[str],
) -> list[dict[str, Any]]:
    inputs = set(input_ids)
    thinker_filter = set(thinker_ids)
    rows = _rows(
        connection,
        """
        SELECT position.*, thinker.thinker_name
        FROM thinker_position_assertions position
        JOIN thinkers thinker USING(thinker_id)
        ORDER BY position.position_assertion_id
        """,
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        if not (
            row["object_version_id"] in inputs
            or row["thinker_id"] in inputs
            or row["position_assertion_id"] in inputs
        ):
            continue
        if thinker_filter and row["thinker_id"] not in thinker_filter:
            continue
        if not _temporal_match(row, constraints):
            continue
        evidence_rows = _rows(
            connection,
            """
            SELECT evidence_id, anchor_id, support_type, exact_excerpt
            FROM thinker_position_evidence
            WHERE position_assertion_id = ?
            ORDER BY anchor_id, support_type, evidence_id
            """,
            (row["position_assertion_id"],),
        )
        if constraints["evidence_roles"]:
            evidence_rows = [
                evidence
                for evidence in evidence_rows
                if evidence["support_type"] in constraints["evidence_roles"]
            ]
        evidence = _evidence_rows(
            connection,
            (
                {
                    "evidence_id": item["evidence_id"],
                    "anchor_id": item["anchor_id"],
                    "evidence_role": item["support_type"],
                    "exact_excerpt": item["exact_excerpt"],
                }
                for item in evidence_rows
            ),
        )
        if constraints["require_evidence"] and not evidence:
            continue
        result.append(
            {
                **row,
                "node_id": row["position_assertion_id"],
                "node_type": "thinker_position",
                "evidence_path": {
                    "evidence": evidence,
                    "evidence_unavailable_reason": (
                        None if evidence else "Position has no permitted evidence."
                    ),
                    "temporal": {
                        "valid_from": row["valid_from"],
                        "valid_to": row["valid_to"],
                        "recorded_at": row["recorded_at"],
                        "observed_at": row["observed_at"],
                    },
                    "truncated": False,
                },
            }
        )
    return _deduplicate(result)


def _assertion_items(
    connection: sqlite3.Connection,
    input_ids: Sequence[str],
    constraints: Mapping[str, Any],
    predicates: Sequence[str],
) -> list[dict[str, Any]]:
    inputs = set(input_ids)
    predicate_filter = set(predicates)
    result: list[dict[str, Any]] = []
    for row in _rows(
        connection,
        "SELECT * FROM assertions ORDER BY assertion_id",
    ):
        if not (
            row["subject_version_id"] in inputs
            or row["object_ref_id"] in inputs
            or row["assertion_id"] in inputs
        ):
            continue
        if predicate_filter and row["predicate"] not in predicate_filter:
            continue
        if not _temporal_match(row, constraints):
            continue
        evidence_rows = _rows(
            connection,
            """
            SELECT evidence_id, anchor_id, support_type, exact_excerpt
            FROM assertion_evidence WHERE assertion_id = ?
            ORDER BY anchor_id, support_type, evidence_id
            """,
            (row["assertion_id"],),
        )
        if constraints["evidence_roles"]:
            evidence_rows = [
                evidence
                for evidence in evidence_rows
                if evidence["support_type"] in constraints["evidence_roles"]
            ]
        evidence = _evidence_rows(
            connection,
            (
                {
                    "evidence_id": item["evidence_id"],
                    "anchor_id": item["anchor_id"],
                    "evidence_role": item["support_type"],
                    "exact_excerpt": item["exact_excerpt"],
                }
                for item in evidence_rows
            ),
        )
        if constraints["require_evidence"] and not evidence:
            continue
        result.append(
            {
                **row,
                "node_id": row["assertion_id"],
                "node_type": "temporal_assertion",
                "evidence_path": {
                    "evidence": evidence,
                    "evidence_unavailable_reason": (
                        None if evidence else "Assertion has no permitted evidence."
                    ),
                    "temporal": {
                        "valid_from": row["valid_from"],
                        "valid_to": row["valid_to"],
                        "recorded_at": row["recorded_at"],
                    },
                    "truncated": False,
                },
            }
        )
    return _deduplicate(result)


def _evidence_items(
    connection: sqlite3.Connection,
    items: Sequence[Mapping[str, Any]],
    constraints: Mapping[str, Any],
    operation_roles: Sequence[str],
) -> list[dict[str, Any]]:
    roles = frozenset(operation_roles or constraints["evidence_roles"])
    evidence_records: list[dict[str, Any]] = []
    for item in items:
        path = item.get("evidence_path")
        if isinstance(path, Mapping):
            for evidence in path.get("evidence", ()):
                if (
                    isinstance(evidence, Mapping)
                    and isinstance(evidence.get("anchor_id"), str)
                    and (not roles or evidence.get("evidence_role") in roles)
                ):
                    evidence_records.append(
                        {
                            "evidence_id": evidence.get("evidence_id"),
                            "anchor_id": evidence["anchor_id"],
                            "evidence_role": evidence.get("evidence_role"),
                            "exact_excerpt": evidence.get("exact_excerpt"),
                        }
                    )
        for field in ("anchor_id",):
            anchor_id = item.get(field)
            if isinstance(anchor_id, str):
                evidence_records.append(
                    {
                        "evidence_id": item.get("evidence_id") or anchor_id,
                        "anchor_id": anchor_id,
                        "evidence_role": item.get("evidence_role"),
                        "exact_excerpt": item.get("exact_excerpt"),
                    }
                )
        version_id = item.get("version_id") or (
            item.get("node_id") if item.get("node_type") == "object_version" else None
        )
        if isinstance(version_id, str):
            for evidence in _rows(
                connection,
                """
                SELECT evidence_id, anchor_id, evidence_role, exact_excerpt
                FROM object_evidence WHERE version_id = ?
                ORDER BY anchor_id, evidence_role, evidence_id
                """,
                (version_id,),
            ):
                if not roles or evidence["evidence_role"] in roles:
                    evidence_records.append(
                        {
                            "evidence_id": evidence["evidence_id"],
                            "anchor_id": evidence["anchor_id"],
                            "evidence_role": evidence["evidence_role"],
                            "exact_excerpt": evidence["exact_excerpt"],
                        }
                    )
    return _evidence_rows(connection, evidence_records)


def _item_evidence_roles(item: Mapping[str, Any]) -> frozenset[str]:
    roles: set[str] = set()
    path = item.get("evidence_path")
    if isinstance(path, Mapping):
        for evidence in path.get("evidence", ()):
            if isinstance(evidence, Mapping):
                role = evidence.get("evidence_role")
                if isinstance(role, str):
                    roles.add(role)
    role = item.get("evidence_role")
    if isinstance(role, str):
        roles.add(role)
    return frozenset(roles)


def _enforce_required_evidence_roles(
    items: Sequence[Mapping[str, Any]],
    operation_name: str,
    constraints: Mapping[str, Any],
) -> list[dict[str, Any]]:
    required = frozenset(constraints["required_evidence_roles"])
    if not required:
        return [dict(item) for item in items]
    if operation_name == "get_evidence":
        available = frozenset(
            role
            for item in items
            for role in _item_evidence_roles(item)
        )
        return [dict(item) for item in items] if required <= available else []
    if operation_name not in {
        "get_direct_edges",
        "get_inverse_view",
        "expand_path",
        "expand_ontology",
        "get_object_mappings",
        "get_thinker_positions",
        "get_temporal_assertions",
    }:
        return [dict(item) for item in items]
    return [
        dict(item)
        for item in items
        if required <= _item_evidence_roles(item)
    ]


def _project(
    items: Sequence[Mapping[str, Any]],
    projection: Sequence[str] | None,
) -> list[dict[str, Any]]:
    fields = set(projection) if projection is not None else None

    def sanitize(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                key: sanitize(item)
                for key, item in sorted(value.items())
                if key not in _OUTPUT_DENY_FIELDS
            }
        if isinstance(value, (list, tuple)):
            return [sanitize(item) for item in value]
        return value

    result: list[dict[str, Any]] = []
    for item in items:
        selected = {
            key: value
            for key, value in item.items()
            if key not in _OUTPUT_DENY_FIELDS
            and (fields is None or key in fields)
        }
        result.append(sanitize(selected))
    return result


def _runtime_item_kind(item: Mapping[str, Any]) -> str:
    if item.get("comparison") is not None:
        return "comparison"
    if item.get("path_relationship_ids") is not None:
        return "relation"
    if item.get("position_assertion_id") is not None:
        return "thinker_position"
    if item.get("assertion_id") is not None:
        return "temporal_assertion"
    if item.get("anchor_id") is not None:
        return "evidence"
    if item.get("node_id") is not None:
        return "node"
    return "unknown"


def _expected_runtime_kind(
    operation: Mapping[str, Any],
    prior_kinds: Mapping[str, str],
) -> str:
    op = operation["op"]
    if op == "lookup_nodes":
        return "node"
    if op in {
        "get_direct_edges",
        "get_inverse_view",
        "expand_path",
        "expand_ontology",
        "get_object_mappings",
    }:
        return "relation"
    if op == "get_thinker_positions":
        return "thinker_position"
    if op == "get_temporal_assertions":
        return "temporal_assertion"
    if op == "get_evidence":
        return "evidence"
    if op == "compare_subgraphs":
        return "comparison"
    reference = (
        operation.get("input")
        or operation.get("left")
        or next(iter(operation.get("inputs", ())), None)
    )
    return prior_kinds.get(reference, "unknown")


def execute_graph_plan(
    connection: sqlite3.Connection,
    plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate and execute one closed graph plan without canonical writes."""

    report = validate_graph_plan(plan, connection)
    if not report.valid:
        return {
            "contract_version": GRAPH_PLAN_VERSION,
            "status": "abstained",
            "execution_kind": "graph_plan",
            "hybrid_retrieval_used": False,
            "operation_results": [],
            "final_result": [],
            "budgets": {},
            "abstention": {
                "code": "invalid_graph_plan",
                "reason": "Plan validation failed before graph traversal.",
            },
            "validation": report.to_dict(),
        }

    constraints = _normalize_constraints(plan["constraints"], ValidationReport())
    seed_ids = tuple(sorted(set(plan["seed"]["node_ids"])))
    snapshot, edge_by_id, snapshot_truncated = _read_edge_snapshot(
        connection, constraints
    )
    results_by_id: dict[str, list[dict[str, Any]]] = {}
    operation_results: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    any_truncated = snapshot_truncated
    remaining_paths = constraints["max_paths"]
    runtime_kinds: dict[str, str] = {}
    runtime_invalid = False

    for operation in plan["operations"]:
        op = operation["op"]
        operation_id = operation["id"]
        truncated = False
        diagnostic: dict[str, Any] | None = None
        if op == "lookup_nodes":
            selected = operation.get("node_ids", seed_ids)
            items = _lookup_seed_rows(connection, selected, constraints)
        elif op == "get_direct_edges":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            relations = _relation_allowlist(
                operation.get("relations"), constraints["relations"]
            )
            items, truncated = _canonical_direct_items(
                connection,
                snapshot,
                edge_by_id,
                input_ids,
                direction=operation.get("direction", constraints["direction"]),
                relations=relations,
                max_edges_per_node=constraints["max_edges_per_node"],
                snapshot_truncated=snapshot_truncated,
            )
        elif op == "get_inverse_view":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            relations = _relation_allowlist(
                operation.get("relations"), constraints["relations"]
            )
            relations = _traversal_allowlist(relations, "reverse")
            items, diagnostic = _derive(
                connection,
                snapshot,
                edge_by_id,
                input_ids,
                constraints,
                relations=relations,
                direction="reverse",
                max_hops=1,
                snapshot_truncated=snapshot_truncated,
            )
            items = [
                item
                for item in items
                if item["path_length"] == 1 and item["result_kind"] == "derived"
            ]
        elif op == "expand_path":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            relations = _relation_allowlist(
                operation.get("relations"), constraints["relations"]
            )
            traversal_direction = operation.get(
                "direction", constraints["direction"]
            )
            relations = _traversal_allowlist(
                relations, traversal_direction
            )
            items, diagnostic = _derive(
                connection,
                snapshot,
                edge_by_id,
                input_ids,
                constraints,
                relations=relations,
                direction=traversal_direction,
                max_hops=operation.get("max_hops", constraints["max_hops"]),
                snapshot_truncated=snapshot_truncated,
            )
        elif op == "expand_ontology":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            mapping_types = operation.get(
                "mapping_types", sorted(OBJECT_MAPPING_TYPES)
            )
            ontology_types = operation.get(
                "ontology_relations", sorted(ONTOLOGY_RELATIONSHIP_TYPES)
            )
            relations = tuple(
                [
                    qualify_relation(OBJECT_ONTOLOGY_MAPPING_FAMILY, item)
                    for item in mapping_types
                ]
                + [
                    qualify_relation(ONTOLOGY_FAMILY, item)
                    for item in ontology_types
                ]
            )
            traversal_direction = operation.get(
                "direction", constraints["direction"]
            )
            relations = _traversal_allowlist(
                relations, traversal_direction
            )
            ontology_snapshot = [
                edge
                for edge in snapshot
                if edge["family"]
                in {OBJECT_ONTOLOGY_MAPPING_FAMILY, ONTOLOGY_FAMILY}
            ]
            items, diagnostic = _derive(
                connection,
                ontology_snapshot,
                edge_by_id,
                input_ids,
                constraints,
                relations=relations,
                direction=traversal_direction,
                max_hops=operation.get("max_hops", constraints["max_hops"]),
                snapshot_truncated=snapshot_truncated,
            )
        elif op == "get_object_mappings":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            mapping_types = operation.get(
                "mapping_types", sorted(OBJECT_MAPPING_TYPES)
            )
            relations = tuple(
                qualify_relation(OBJECT_ONTOLOGY_MAPPING_FAMILY, item)
                for item in mapping_types
            )
            traversal_direction = operation.get(
                "direction", constraints["direction"]
            )
            relations = _traversal_allowlist(
                relations, traversal_direction
            )
            mapping_snapshot = [
                edge
                for edge in snapshot
                if edge["family"] == OBJECT_ONTOLOGY_MAPPING_FAMILY
            ]
            items, diagnostic = _derive(
                connection,
                mapping_snapshot,
                edge_by_id,
                input_ids,
                constraints,
                relations=relations,
                direction=traversal_direction,
                max_hops=1,
                snapshot_truncated=snapshot_truncated,
            )
        elif op == "get_thinker_positions":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            items = _position_items(
                connection,
                input_ids,
                constraints,
                operation.get("thinker_ids", ()),
            )
        elif op == "get_temporal_assertions":
            input_ids = _input_node_ids(results_by_id[operation["input"]])
            items = _assertion_items(
                connection,
                input_ids,
                constraints,
                operation.get("predicates", ()),
            )
        elif op == "get_evidence":
            items = _evidence_items(
                connection,
                results_by_id[operation["input"]],
                constraints,
                operation.get("evidence_roles", ()),
            )
        elif op in {"compare_subgraphs", "exclude_results"}:
            left = results_by_id[operation["left"]]
            right = results_by_id[operation["right"]]
            left_map = {_item_key(item): item for item in left}
            right_map = {_item_key(item): item for item in right}
            if op == "exclude_results":
                items = [
                    left_map[key] for key in sorted(set(left_map) - set(right_map))
                ]
            else:
                items = [
                    {
                        "comparison": (
                            "shared"
                            if key in left_map and key in right_map
                            else "left_only"
                            if key in left_map
                            else "right_only"
                        ),
                        "items": [
                            value
                            for value in (
                                left_map.get(key),
                                right_map.get(key),
                            )
                            if value is not None
                        ],
                    }
                    for key in sorted(set(left_map) | set(right_map))
                ]
        elif op in {"intersect_results", "union_results"}:
            maps = [
                {_item_key(item): item for item in results_by_id[reference]}
                for reference in operation["inputs"]
            ]
            keys = (
                set.intersection(*(set(item) for item in maps))
                if op == "intersect_results"
                else set.union(*(set(item) for item in maps))
            )
            items = [
                next(mapping[key] for mapping in maps if key in mapping)
                for key in sorted(keys)
            ]
        elif op == "rank_and_limit":
            score_field = operation.get("score_field", "confidence")
            source_items = results_by_id[operation["input"]]
            direction = -1.0 if score_field == "confidence" else 1.0
            items = sorted(
                (dict(item) for item in source_items),
                key=lambda item: (
                    direction * float(item.get(score_field, 0.0) or 0.0),
                    _item_key(item),
                ),
            )
            truncated = len(items) > operation["limit"]
            items = items[: operation["limit"]]
        else:  # pragma: no cover - guarded by validate_graph_plan
            items = []

        items = _enforce_required_evidence_roles(
            items, op, constraints
        )
        items, cap_truncated = _bounded(
            items,
            constraints["max_nodes"],
            deduplicate=(
                constraints["duplicate_path_policy"] == "deduplicate"
            ),
        )
        truncated = truncated or cap_truncated
        path_items = [
            item
            for item in items
            if isinstance(item.get("path_relationship_ids"), list)
        ]
        if len(path_items) > remaining_paths:
            kept: list[dict[str, Any]] = []
            kept_paths = 0
            for item in items:
                if isinstance(item.get("path_relationship_ids"), list):
                    if kept_paths >= remaining_paths:
                        continue
                    kept_paths += 1
                kept.append(item)
            items = kept
            truncated = True
            remaining_paths = 0
        else:
            remaining_paths -= len(path_items)

        expected_kind = _expected_runtime_kind(operation, runtime_kinds)
        observed_kinds = {
            (
                "node"
                if op == "lookup_nodes"
                else _runtime_item_kind(item)
            )
            for item in items
        }
        if observed_kinds and observed_kinds != {expected_kind}:
            _issue(
                report,
                "CONTRACT_VALUE_INVALID",
                f"operations.{operation_id}.result_kind",
                "Runtime result shape violated the validated operation contract.",
                value={
                    "expected": expected_kind,
                    "observed": sorted(observed_kinds),
                },
                rule_id="graph.operation.result_kind.runtime",
            )
            items = []
            runtime_invalid = True
        runtime_kinds[operation_id] = expected_kind
        any_truncated = any_truncated or truncated
        results_by_id[operation_id] = items
        if diagnostic is not None:
            diagnostics.append(
                {
                    "operation_id": operation_id,
                    "status": diagnostic["status"],
                    "validation": diagnostic["validation"],
                }
            )
        operation_results.append(
            {
                "operation_id": operation_id,
                "operation": op,
                "item_count": len(items),
                "truncated": truncated,
                "items": _project(items, constraints["projection"]),
            }
        )
        if runtime_invalid:
            break

    final_items = (
        results_by_id.get(plan["operations"][-1]["id"], [])
        if plan["operations"]
        else []
    )
    final_items = _project(final_items, constraints["projection"])
    derivation_problem = any(
        item["status"] in {"partial", "abstained"} for item in diagnostics
    )
    status = (
        "abstained"
        if runtime_invalid or not final_items
        else "partial"
        if any_truncated or derivation_problem
        else "ok"
    )
    abstention = None
    if status == "abstained":
        abstention = {
            "code": (
                "invalid_result_shape"
                if runtime_invalid
                else
                "budget_exhausted"
                if any_truncated
                else "no_permitted_graph_result"
            ),
            "reason": (
                "Runtime result shape violated the validated graph plan."
                if runtime_invalid
                else
                "Traversal budget was exhausted before a supported result."
                if any_truncated
                else "No validated canonical or attributable path satisfied the plan."
            ),
        }
    return {
        "contract_version": GRAPH_PLAN_VERSION,
        "status": status,
        "execution_kind": "graph_plan",
        "hybrid_retrieval_used": False,
        "ontology_release_id": _effective_release_id(
            connection, constraints["ontology_release_id"]
        ),
        "operation_results": operation_results,
        "final_result": final_items,
        "budgets": {
            "max_hops": constraints["max_hops"],
            "max_nodes": constraints["max_nodes"],
            "max_edges_per_node": constraints["max_edges_per_node"],
            "max_paths": constraints["max_paths"],
            "remaining_paths": remaining_paths,
            "snapshot_edge_count": len(snapshot),
            "snapshot_truncated": snapshot_truncated,
            "result_truncated": any_truncated,
        },
        "diagnostics": diagnostics,
        "abstention": abstention,
        "validation": report.to_dict(),
    }


def canonical_graph_query_json(result: Mapping[str, Any]) -> str:
    """Serialize a graph-query result byte-stably."""

    return json.dumps(
        result,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


__all__ = [
    "GRAPH_OPERATION_NAMES",
    "GRAPH_OPERATION_SCHEMAS",
    "GRAPH_PLAN_VERSION",
    "canonical_graph_query_json",
    "execute_graph_plan",
    "validate_graph_plan",
]
