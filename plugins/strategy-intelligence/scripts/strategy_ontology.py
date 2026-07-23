"""Dependency-light ontology governance for Strategy Intelligence.

The module deliberately keeps ontology inference conservative.  It provides
deterministic identifiers, versioned terms and mappings, mechanical constraints,
and candidate generation.  Semantic extraction may propose ontology changes,
but only these validators write accepted records.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from strategy_contracts import CLAIM_TYPES
from strategy_relation_semantics import (
    OBJECT_MAPPING_TYPES,
    OBJECT_ONTOLOGY_MAPPING_FAMILY,
    ONTOLOGY_FAMILY,
    ONTOLOGY_HIERARCHY_TYPES,
    ONTOLOGY_RELATIONSHIP_TYPES,
    normalize_relation_endpoints,
    predicates_conflict,
)
from strategy_validation import (
    StrategyValidationError,
    ValidationReport,
    validate_canonical_relation,
)

try:
    from strategy_embeddings import (
        compute_embedding,
        cosine_topk,
        embeddings_available,
        load_term_vectors,
        store_term_embedding,
    )
except ImportError:  # pragma: no cover
    embeddings_available = lambda: False  # noqa: E731
    compute_embedding = None  # type: ignore[assignment]
    cosine_topk = None  # type: ignore[assignment]
    load_term_vectors = None  # type: ignore[assignment]
    store_term_embedding = None  # type: ignore[assignment]

ONTOLOGY_TYPE_KEYS = (
    "problem",
    "mechanism",
    "context",
    "outcome",
    "constraint",
    "business_stage",
    "audience",
    "channel",
)
ONTOLOGY_RELEASE_STATES = {"draft", "active", "retired"}
ONTOLOGY_TERM_STATES = {"candidate", "draft", "active", "deprecated", "retired"}
MAPPING_DECISIONS = {
    "exact_match",
    "close_match",
    "broader",
    "narrower",
    "related",
    "new_concept",
    "leave_unmapped",
    "ambiguous",
}
KEY_RE = re.compile(r"[^a-z0-9]+")


ONTOLOGY_TABLES = {
    "ontology_types",
    "ontology_releases",
    "ontology_terms",
    "ontology_term_versions",
    "ontology_aliases",
    "ontology_relationships",
    "object_ontology_mappings",
}


class OntologyError(ValueError):
    """Raised when non-relation ontology data violates the contract."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    payload = "\0".join(str(part) for part in parts)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_key(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OntologyError("ontology key must be a non-empty string")
    return KEY_RE.sub("-", value.strip().lower()).strip("-")


def _confidence(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OntologyError("confidence must be a number between 0 and 1")
    result = float(value)
    if not 0.0 <= result <= 1.0:
        raise OntologyError("confidence must be a number between 0 and 1")
    return result


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OntologyError(f"{field} must be a non-empty string")
    return value.strip()


def ensure_ontology_schema(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = ON")
    existing = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if ONTOLOGY_TABLES <= existing:
        return
    if existing:
        missing = ", ".join(sorted(ONTOLOGY_TABLES - existing))
        raise OntologyError(
            f"incomplete database; initialize strategy_schema first (missing: {missing})"
        )
    try:
        from strategy_schema import create_schema
    except ImportError as exc:  # pragma: no cover - packaging misconfiguration
        raise OntologyError("strategy_schema is unavailable") from exc
    create_schema(connection)


def seed_ontology(
    connection: sqlite3.Connection,
    *,
    semantic_version: str = "5.0.0",
    parent_release_id: str | None = None,
    status: str = "active",
) -> str:
    """Create the small upper ontology and return its release identifier."""

    ensure_ontology_schema(connection)
    if status not in ONTOLOGY_RELEASE_STATES:
        raise OntologyError(f"unsupported ontology release status: {status}")
    type_rows = [
        {
            "type_key": key,
            "label": key.replace("_", " ").title(),
            "definition": f"Governed Strategy Intelligence {key.replace('_', ' ')} concept.",
            "status": "active",
        }
        for key in ONTOLOGY_TYPE_KEYS
    ]
    definition_sha256 = hashlib.sha256(
        canonical_json(type_rows).encode("utf-8")
    ).hexdigest()
    release_id = stable_id("ontrel", semantic_version, definition_sha256)
    for row in type_rows:
        connection.execute(
            """
            INSERT INTO ontology_types(type_key, label, definition, status)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(type_key) DO UPDATE SET
                label = excluded.label,
                definition = excluded.definition,
                status = excluded.status
            """,
            (
                row["type_key"],
                row["label"],
                row["definition"],
                row["status"],
            ),
        )
    existing = connection.execute(
        "SELECT ontology_release_id FROM ontology_releases WHERE semantic_version = ?",
        (semantic_version,),
    ).fetchone()
    if existing:
        return str(existing[0])
    if parent_release_id and not connection.execute(
        "SELECT 1 FROM ontology_releases WHERE ontology_release_id = ?",
        (parent_release_id,),
    ).fetchone():
        raise OntologyError("parent ontology release does not exist")
    if status == "active":
        connection.execute(
            "UPDATE ontology_releases SET status = 'retired' WHERE status = 'active'"
        )
    connection.execute(
        """
        INSERT INTO ontology_releases(
            ontology_release_id, parent_release_id, semantic_version,
            definition_sha256, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            release_id,
            parent_release_id,
            semantic_version,
            definition_sha256,
            status,
            utc_now(),
        ),
    )
    # compute term embeddings for the new release (graceful skip if unavailable)
    embed_ontology_terms(connection, release_id)
    return release_id


def active_release_id(connection: sqlite3.Connection) -> str:
    ensure_ontology_schema(connection)
    row = connection.execute(
        """
        SELECT ontology_release_id
        FROM ontology_releases
        WHERE status = 'active'
        ORDER BY created_at DESC, ontology_release_id DESC
        LIMIT 1
        """
    ).fetchone()
    if not row:
        raise OntologyError("no active ontology release")
    return str(row[0])


def add_term(
    connection: sqlite3.Connection,
    *,
    ontology_release_id: str,
    type_key: str,
    canonical_key: str,
    label: str,
    definition: str,
    status: str = "active",
    attributes: Mapping[str, Any] | None = None,
    aliases: Iterable[str] = (),
) -> dict[str, Any]:
    ensure_ontology_schema(connection)
    type_key = normalize_key(type_key).replace("-", "_")
    if not connection.execute(
        "SELECT 1 FROM ontology_types WHERE type_key = ?", (type_key,)
    ).fetchone():
        raise OntologyError(f"unknown ontology type: {type_key}")
    if not connection.execute(
        "SELECT 1 FROM ontology_releases WHERE ontology_release_id = ?",
        (ontology_release_id,),
    ).fetchone():
        raise OntologyError("ontology release does not exist")
    if status not in ONTOLOGY_TERM_STATES:
        raise OntologyError(f"unsupported ontology term status: {status}")
    canonical_key = normalize_key(canonical_key)
    label = _text(label, "label")
    definition = _text(definition, "definition")
    term_id = stable_id("term", type_key, canonical_key)
    term_version_id = stable_id(
        "termver",
        term_id,
        ontology_release_id,
        label,
        definition,
        canonical_json(attributes or {}),
    )
    existing_version = connection.execute(
        """
        SELECT tv.term_version_id, tv.label, tv.definition, tv.status,
               tv.attributes_json
        FROM ontology_term_versions tv
        WHERE tv.term_id = ? AND tv.ontology_release_id = ?
        """,
        (term_id, ontology_release_id),
    ).fetchone()
    expected_attributes = canonical_json(dict(attributes or {}))
    if existing_version:
        if (
            str(existing_version[1]) != label
            or str(existing_version[2]) != definition
            or str(existing_version[3]) != status
            or str(existing_version[4]) != expected_attributes
        ):
            raise OntologyError(
                "changing a term definition requires a new ontology release"
            )
        term_version_id = str(existing_version[0])
    connection.execute(
        """
        INSERT OR IGNORE INTO ontology_terms(term_id, type_key, canonical_key)
        VALUES (?, ?, ?)
        """,
        (term_id, type_key, canonical_key),
    )
    connection.execute(
        """
        INSERT OR IGNORE INTO ontology_term_versions(
            term_version_id, term_id, ontology_release_id, label, definition,
            status, attributes_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            term_version_id,
            term_id,
            ontology_release_id,
            label,
            definition,
            status,
            expected_attributes,
            utc_now(),
        ),
    )
    normalized_aliases = sorted(
        {normalize_key(alias) for alias in aliases if isinstance(alias, str) and alias.strip()}
    )
    for alias in normalized_aliases:
        connection.execute(
            """
            INSERT OR IGNORE INTO ontology_aliases(alias_key, term_version_id)
            VALUES (?, ?)
            """,
            (alias, term_version_id),
        )
    return {
        "term_id": term_id,
        "term_version_id": term_version_id,
        "ontology_release_id": ontology_release_id,
        "type_key": type_key,
        "canonical_key": canonical_key,
        "label": label,
        "definition": definition,
        "status": status,
        "aliases": normalized_aliases,
    }


def validate_mapping_decision(payload: Mapping[str, Any]) -> dict[str, Any]:
    decision = _text(payload.get("decision"), "decision")
    if decision not in MAPPING_DECISIONS:
        raise OntologyError(f"unsupported ontology mapping decision: {decision}")
    confidence = _confidence(payload.get("confidence", 0.0))
    evidence_anchor_ids = payload.get("evidence_anchor_ids", [])
    if not isinstance(evidence_anchor_ids, list) or any(
        not isinstance(item, str) or not item.strip() for item in evidence_anchor_ids
    ):
        raise OntologyError("evidence_anchor_ids must be an array of non-empty strings")
    if decision in {"exact_match", "broader", "narrower", "related"} and not evidence_anchor_ids:
        raise OntologyError(f"{decision} requires evidence")
    reviewed = payload.get("reviewed", False)
    if not isinstance(reviewed, bool):
        raise OntologyError("reviewed must be a boolean")
    if decision == "exact_match" and not reviewed:
        raise OntologyError("exact_match requires explicit review")
    return {
        "decision": decision,
        "confidence": confidence,
        "evidence_anchor_ids": list(dict.fromkeys(evidence_anchor_ids)),
        "reviewed": reviewed,
    }


def _hierarchy_edges(
    connection: sqlite3.Connection,
    ontology_release_id: str,
    pending: tuple[str, str, str] | None = None,
) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    hierarchy_types = tuple(sorted(ONTOLOGY_HIERARCHY_TYPES))
    placeholders = ", ".join("?" for _ in hierarchy_types)
    cursor = connection.execute(
        f"""
        SELECT source_term_version_id, target_term_version_id, relationship_type
        FROM ontology_relationships
        WHERE ontology_release_id = ?
          AND relationship_type IN ({placeholders})
        """,
        (ontology_release_id, *hierarchy_types),
    )
    records = [(str(row[0]), str(row[1]), str(row[2])) for row in cursor]
    if pending:
        records.append(pending)
    for source, target, relationship_type in records:
        broader, narrower = (
            (source, target)
            if relationship_type == "broader_than"
            else (target, source)
        )
        graph.setdefault(broader, set()).add(narrower)
    return graph


def _assert_acyclic(graph: Mapping[str, set[str]]) -> None:
    temporary: set[str] = set()
    permanent: set[str] = set()

    def visit(node: str) -> None:
        if node in permanent:
            return
        if node in temporary:
            raise OntologyError("ontology hierarchy relationship would create a cycle")
        temporary.add(node)
        for child in graph.get(node, set()):
            visit(child)
        temporary.remove(node)
        permanent.add(node)

    for node in graph:
        visit(node)


def _path_exists(graph: Mapping[str, set[str]], source: str, target: str) -> bool:
    pending = [source]
    visited: set[str] = set()
    while pending:
        node = pending.pop()
        if node == target:
            return True
        if node in visited:
            continue
        visited.add(node)
        pending.extend(sorted(graph.get(node, ()), reverse=True))
    return False


def _term_endpoint(
    connection: sqlite3.Connection, term_version_id: str
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT tv.term_version_id, tv.ontology_release_id, tv.status,
               release.status AS release_status
        FROM ontology_term_versions tv
        JOIN ontology_releases release
          ON release.ontology_release_id = tv.ontology_release_id
        WHERE tv.term_version_id = ?
        """,
        (term_version_id,),
    ).fetchone()


def _object_endpoint(
    connection: sqlite3.Connection, version_id: str
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT version_id, retired_at
        FROM object_versions WHERE version_id = ?
        """,
        (version_id,),
    ).fetchone()


def _missing_anchor_ids(
    connection: sqlite3.Connection, anchor_ids: Iterable[str]
) -> tuple[str, ...]:
    unique = tuple(sorted(set(anchor_ids)))
    return tuple(
        anchor_id
        for anchor_id in unique
        if connection.execute(
            "SELECT 1 FROM anchors WHERE anchor_id = ?", (anchor_id,)
        ).fetchone()
        is None
    )


def _ontology_conflict_rules(
    connection: sqlite3.Connection,
    *,
    ontology_release_id: str,
    source_term_version_id: str,
    target_term_version_id: str,
    relationship_type: str,
) -> tuple[str, ...]:
    rules: set[str] = set()
    for row in connection.execute(
        """
        SELECT relationship_type
        FROM ontology_relationships
        WHERE ontology_release_id = ?
          AND (
            (source_term_version_id = ? AND target_term_version_id = ?)
            OR
            (source_term_version_id = ? AND target_term_version_id = ?)
          )
        """,
        (
            ontology_release_id,
            source_term_version_id,
            target_term_version_id,
            target_term_version_id,
            source_term_version_id,
        ),
    ):
        existing_type = str(row["relationship_type"])
        if predicates_conflict(
            ONTOLOGY_FAMILY,
            relationship_type,
            ONTOLOGY_FAMILY,
            existing_type,
        ):
            rules.add(
                f"ontology.{relationship_type}.{existing_type}.conflict"
            )
    pending = (
        (
            source_term_version_id,
            target_term_version_id,
            relationship_type,
        )
        if relationship_type in ONTOLOGY_HIERARCHY_TYPES
        else None
    )
    graph = _hierarchy_edges(connection, ontology_release_id, pending)
    for row in connection.execute(
        """
        SELECT source_term_version_id, target_term_version_id, relationship_type
        FROM ontology_relationships
        WHERE ontology_release_id = ?
        """,
        (ontology_release_id,),
    ):
        existing_type = str(row["relationship_type"])
        if not predicates_conflict(
            ONTOLOGY_FAMILY,
            relationship_type,
            ONTOLOGY_FAMILY,
            existing_type,
        ):
            continue
        if (
            relationship_type in ONTOLOGY_HIERARCHY_TYPES
            and existing_type not in ONTOLOGY_HIERARCHY_TYPES
        ):
            path_source = str(row["source_term_version_id"])
            path_target = str(row["target_term_version_id"])
        elif (
            existing_type in ONTOLOGY_HIERARCHY_TYPES
            and relationship_type not in ONTOLOGY_HIERARCHY_TYPES
        ):
            path_source = source_term_version_id
            path_target = target_term_version_id
        else:
            continue
        if (
            _path_exists(graph, path_source, path_target)
            or _path_exists(graph, path_target, path_source)
        ):
            rules.add(
                f"ontology.{relationship_type}.{existing_type}.hierarchy_path.conflict"
            )
    return tuple(sorted(rules))


def _endpoint_prerequisite_report(
    *,
    entity_kind: str,
    entity_id: str,
    missing: Mapping[str, str],
) -> ValidationReport:
    report = ValidationReport()
    for path, value in sorted(missing.items()):
        report.add(
            "RELATION_ENDPOINT_DOMAIN_INVALID",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path=path,
            value=value,
            rule_id="relation.endpoint.exists",
            message="Canonical relation endpoint does not exist.",
        )
    if missing:
        report.add(
            "CHECK_SKIPPED_PREREQUISITE",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="endpoints",
            value=sorted(missing),
            rule_id="relation.endpoint.prerequisite",
            message="Lifecycle, release, evidence, and conflict checks were skipped.",
        )
    return report


def add_relationship(
    connection: sqlite3.Connection,
    *,
    ontology_release_id: str,
    source_term_version_id: str,
    target_term_version_id: str,
    relationship_type: str,
    confidence: float,
    claim_type: str,
    evidence_anchor_id: str | None = None,
    direction: str = "forward",
) -> str:
    ensure_ontology_schema(connection)
    if relationship_type in ONTOLOGY_RELATIONSHIP_TYPES:
        source_term_version_id, target_term_version_id = (
            normalize_relation_endpoints(
                ONTOLOGY_FAMILY,
                relationship_type,
                source_term_version_id,
                target_term_version_id,
            )
        )
    relationship_id = stable_id(
        "ontrelship",
        ontology_release_id,
        source_term_version_id,
        target_term_version_id,
        relationship_type,
    )
    source = _term_endpoint(connection, source_term_version_id)
    target = _term_endpoint(connection, target_term_version_id)
    missing = {}
    if source is None:
        missing["source_term_version_id"] = source_term_version_id
    if target is None:
        missing["target_term_version_id"] = target_term_version_id
    prerequisite_report = _endpoint_prerequisite_report(
        entity_kind="ontology_relationship",
        entity_id=relationship_id,
        missing=missing,
    )
    prerequisite_report.raise_for_errors()

    evidence_ids = (
        (evidence_anchor_id.strip(),)
        if isinstance(evidence_anchor_id, str) and evidence_anchor_id.strip()
        else ()
    )
    hierarchy_cycle = False
    if relationship_type in ONTOLOGY_HIERARCHY_TYPES:
        try:
            _assert_acyclic(
                _hierarchy_edges(
                    connection,
                    ontology_release_id,
                    (
                        source_term_version_id,
                        target_term_version_id,
                        relationship_type,
                    ),
                )
            )
        except OntologyError:
            hierarchy_cycle = True
    conflicts = (
        _ontology_conflict_rules(
            connection,
            ontology_release_id=ontology_release_id,
            source_term_version_id=source_term_version_id,
            target_term_version_id=target_term_version_id,
            relationship_type=relationship_type,
        )
        if relationship_type in ONTOLOGY_RELATIONSHIP_TYPES
        else ()
    )
    report = validate_canonical_relation(
        family=ONTOLOGY_FAMILY,
        relation_name=relationship_type,
        source_domain="ontology_term_version",
        target_domain="ontology_term_version",
        source_id=source_term_version_id,
        target_id=target_term_version_id,
        claim_type=claim_type,
        direction=direction,
        source_release_id=str(source["ontology_release_id"]),
        target_release_id=str(target["ontology_release_id"]),
        source_retired=(
            source["status"] in {"deprecated", "retired"}
            or source["release_status"] == "retired"
        ),
        target_retired=(
            target["status"] in {"deprecated", "retired"}
            or target["release_status"] == "retired"
        ),
        evidence_anchor_ids=evidence_ids,
        missing_evidence_anchor_ids=_missing_anchor_ids(connection, evidence_ids),
        conflict_rule_ids=conflicts,
        hierarchy_cycle=hierarchy_cycle,
        entity_kind="ontology_relationship",
        entity_id=relationship_id,
    )
    if (
        source["ontology_release_id"] != ontology_release_id
        or target["ontology_release_id"] != ontology_release_id
    ):
        report.add(
            "RELATION_RELEASE_INVALID",
            entity_kind="ontology_relationship",
            entity_id=relationship_id,
            path="ontology_release_id",
            value=ontology_release_id,
            rule_id="ontology.relationship.release",
            message="Relationship release must match both endpoint versions.",
            evidence_anchor_ids=evidence_ids,
        )
    report.raise_for_errors()
    connection.execute(
        """
        INSERT OR IGNORE INTO ontology_relationships(
            relationship_id, ontology_release_id, source_term_version_id,
            target_term_version_id, relationship_type, confidence, claim_type,
            evidence_anchor_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            relationship_id,
            ontology_release_id,
            source_term_version_id,
            target_term_version_id,
            relationship_type,
            _confidence(confidence),
            claim_type,
            evidence_anchor_id,
        ),
    )
    return relationship_id


def map_object(
    connection: sqlite3.Connection,
    *,
    object_version_id: str,
    term_version_id: str,
    mapping_type: str,
    confidence: float,
    claim_type: str,
    evidence_anchor_id: str | None = None,
    max_mappings_per_axis: int = 8,
    direction: str = "forward",
) -> str:
    ensure_ontology_schema(connection)
    if isinstance(max_mappings_per_axis, bool) or max_mappings_per_axis < 1:
        raise OntologyError("max_mappings_per_axis must be a positive integer")
    object_endpoint = _object_endpoint(connection, object_version_id)
    term_endpoint = _term_endpoint(connection, term_version_id)
    mapping_id = stable_id(
        "ontmap", object_version_id, term_version_id, mapping_type
    )
    missing = {}
    if object_endpoint is None:
        missing["object_version_id"] = object_version_id
    if term_endpoint is None:
        missing["term_version_id"] = term_version_id
    prerequisite_report = _endpoint_prerequisite_report(
        entity_kind="object_ontology_mapping",
        entity_id=mapping_id,
        missing=missing,
    )
    prerequisite_report.raise_for_errors()
    evidence_ids = (
        (evidence_anchor_id.strip(),)
        if isinstance(evidence_anchor_id, str) and evidence_anchor_id.strip()
        else ()
    )
    validate_canonical_relation(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        relation_name=mapping_type,
        source_domain="object_version",
        target_domain="ontology_term_version",
        source_id=object_version_id,
        target_id=term_version_id,
        claim_type=claim_type,
        direction=direction,
        target_release_id=str(term_endpoint["ontology_release_id"]),
        source_retired=object_endpoint["retired_at"] is not None,
        target_retired=(
            term_endpoint["status"] in {"deprecated", "retired"}
            or term_endpoint["release_status"] == "retired"
        ),
        evidence_anchor_ids=evidence_ids,
        missing_evidence_anchor_ids=_missing_anchor_ids(connection, evidence_ids),
        entity_kind="object_ontology_mapping",
        entity_id=mapping_id,
    ).raise_for_errors()
    existing_count = connection.execute(
        """
        SELECT COUNT(*)
        FROM object_ontology_mappings
        WHERE object_version_id = ? AND mapping_type = ?
        """,
        (object_version_id, mapping_type),
    ).fetchone()[0]
    existing = connection.execute(
        """
        SELECT mapping_id
        FROM object_ontology_mappings
        WHERE object_version_id = ? AND term_version_id = ? AND mapping_type = ?
        """,
        (object_version_id, term_version_id, mapping_type),
    ).fetchone()
    if existing:
        return str(existing[0])
    if existing_count >= max_mappings_per_axis:
        raise OntologyError(
            f"object ontology mapping budget exceeded for axis {mapping_type}"
        )
    connection.execute(
        """
        INSERT INTO object_ontology_mappings(
            mapping_id, object_version_id, term_version_id, mapping_type,
            confidence, claim_type, evidence_anchor_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            mapping_id,
            object_version_id,
            term_version_id,
            mapping_type,
            _confidence(confidence),
            claim_type,
            evidence_anchor_id,
        ),
    )
    return mapping_id


def ontology_candidates(
    connection: sqlite3.Connection,
    query: str,
    *,
    ontology_release_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return deterministic ontology candidates without forcing a match."""

    ensure_ontology_schema(connection)
    query_key = normalize_key(query)
    query_tokens = set(query_key.split("-"))
    release_id = ontology_release_id or active_release_id(connection)
    cursor = connection.execute(
        """
        SELECT tv.term_version_id, tv.term_id, tv.label, tv.definition, tv.status,
               t.type_key, t.canonical_key,
               COALESCE(GROUP_CONCAT(a.alias_key, ' '), '') AS aliases
        FROM ontology_term_versions tv
        JOIN ontology_terms t ON t.term_id = tv.term_id
        LEFT JOIN ontology_aliases a ON a.term_version_id = tv.term_version_id
        WHERE tv.ontology_release_id = ?
          AND tv.status IN ('candidate', 'active')
        GROUP BY tv.term_version_id
        """,
        (release_id,),
    )
    columns = [item[0] for item in cursor.description or ()]
    rows = [
        dict(row) if isinstance(row, sqlite3.Row) else dict(zip(columns, row))
        for row in cursor.fetchall()
    ]
    ranked: list[tuple[int, float, str, dict[str, Any]]] = []
    for row in rows:
        keys = {
            normalize_key(str(row["canonical_key"])),
            normalize_key(str(row["label"])),
            *[
                normalize_key(alias)
                for alias in str(row["aliases"]).split()
                if alias.strip()
            ],
        }
        exact = int(query_key in keys)
        text = " ".join(
            [
                str(row["canonical_key"]),
                str(row["label"]),
                str(row["definition"]),
                str(row["aliases"]),
            ]
        )
        candidate_tokens = set(normalize_key(text).split("-"))
        overlap = len(query_tokens & candidate_tokens) / max(len(query_tokens), 1)
        if not exact and overlap == 0:
            continue
        record = dict(row)
        record["exact"] = bool(exact)
        record["lexical_overlap"] = overlap
        ranked.append((exact, overlap, str(row["term_version_id"]), record))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
    lexical_results = [record for _, _, _, record in ranked[:limit]]

    # RRF fusion of lexical + embedding when embeddings available
    if not embeddings_available():
        return lexical_results

    query_vec = compute_embedding(query, "minilm")
    if query_vec is None:
        return lexical_results
    term_vecs = load_term_vectors(connection, "minilm")
    if not term_vecs:
        return lexical_results

    # Build lexical ranking as (term_version_id, rank) pairs
    lexical_ranking = [
        (str(r["term_version_id"]), idx)
        for idx, r in enumerate(lexical_results, 1)
    ]
    # Embedding ranking via cosine top-k
    embedding_topk = cosine_topk(query_vec, term_vecs, len(term_vecs))
    embedding_ranking = [
        (tid, idx) for idx, (tid, _score) in enumerate(embedding_topk, 1)
    ]

    # RRF fusion: weight lexical 1.0, embedding 1.2
    k_rrf = 60
    totals: dict[str, float] = {}
    for tid, rank in lexical_ranking:
        totals[tid] = totals.get(tid, 0.0) + 1.0 / (k_rrf + rank)
    for tid, rank in embedding_ranking:
        totals[tid] = totals.get(tid, 0.0) + 1.2 / (k_rrf + rank)

    # Sort fused scores descending, build result records
    fused_order = sorted(totals, key=lambda t: (-totals[t], t))
    # Build a lookup of term records by term_version_id
    all_records: dict[str, dict[str, Any]] = {}
    for _, _, _, record in ranked:
        all_records[str(record["term_version_id"])] = record
    # For embedding-only hits not in lexical, create minimal records
    for tid in fused_order:
        if tid not in all_records and tid in term_vecs:
            # Fetch term info from DB
            row = connection.execute(
                "SELECT tv.term_version_id, tv.term_id, tv.label, tv.definition,"
                " tv.status, t.type_key, t.canonical_key"
                " FROM ontology_term_versions tv"
                " JOIN ontology_terms t ON t.term_id = tv.term_id"
                " WHERE tv.term_version_id = ?",
                (tid,),
            ).fetchone()
            if row is not None:
                rec = dict(row) if isinstance(row, sqlite3.Row) else dict(
                    zip(
                        ["term_version_id", "term_id", "label", "definition",
                         "status", "type_key", "canonical_key"],
                        row,
                    )
                )
                rec["exact"] = False
                rec["lexical_overlap"] = 0.0
                rec["aliases"] = ""
                all_records[tid] = rec

    results = []
    for tid in fused_order[:limit]:
        if tid in all_records:
            results.append(all_records[tid])
    return results


def embed_ontology_terms(
    connection: sqlite3.Connection,
    release_id: str,
    model_key: str = "minilm",
) -> int:
    """Compute and store embeddings for all terms in a release.

    Gracefully skips when embeddings are unavailable.
    Returns the number of terms embedded.
    """
    if not embeddings_available():
        return 0
    rows = connection.execute(
        """
        SELECT tv.term_version_id, tv.label, tv.definition,
               COALESCE(GROUP_CONCAT(a.alias_key, ', '), '') AS aliases
        FROM ontology_term_versions tv
        LEFT JOIN ontology_aliases a ON a.term_version_id = tv.term_version_id
        WHERE tv.ontology_release_id = ?
        GROUP BY tv.term_version_id
        """,
        (release_id,),
    ).fetchall()
    count = 0
    for row in rows:
        if isinstance(row, sqlite3.Row):
            tid, label, definition, aliases = (
                row["term_version_id"],
                row["label"],
                row["definition"],
                row["aliases"],
            )
        else:
            tid, label, definition, aliases = row
        text = f"{label} \u2014 {definition} | aliases: {aliases}"
        vec = compute_embedding(text, model_key)
        if vec:
            store_term_embedding(connection, tid, model_key, vec)
            count += 1
    return count


__all__ = [
    "MAPPING_DECISIONS",
    "ONTOLOGY_TABLES",
    "ONTOLOGY_TYPE_KEYS",
    "OntologyError",
    "active_release_id",
    "add_relationship",
    "add_term",
    "canonical_json",
    "embed_ontology_terms",
    "ensure_ontology_schema",
    "map_object",
    "normalize_key",
    "ontology_candidates",
    "seed_ontology",
    "stable_id",
    "validate_mapping_decision",
]
