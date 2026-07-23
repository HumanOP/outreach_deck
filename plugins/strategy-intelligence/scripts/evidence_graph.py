"""Read-only Evidence Graph projections for Strategy Intelligence.

This module deliberately owns no canonical writes.  It reads a Strategy
Intelligence SQLite database through a read-only URI and returns bounded,
source-linked JSON projections for the local visualizer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, Mapping, Sequence
from urllib.parse import quote


CONTRACT_VERSION = "evidence-graph/1"
LAYOUT_VERSION = "evidence-graph-layout/1"
DEFAULT_NODE_LIMIT = 80
MAX_NODE_LIMIT = 500
MAX_EVIDENCE_ITEMS = 24
MAX_EXCERPT_CHARS = 600
PROCESSING_PRECEDENCE = {
    "complete": 0,
    "changed": 1,
    "unprocessed": 2,
    "running": 3,
    "ambiguous": 4,
    "failed": 5,
}
TERMINAL_ASSESSMENTS = {
    "objects_found",
    "no_relevant_object",
    "skipped_by_policy",
}
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,255}$")
TOKEN_RE = re.compile(r"[a-z0-9]+")
SNAPSHOT_TABLES = (
    "sources",
    "source_revisions",
    "structural_nodes",
    "ingestion_runs",
    "processing_units",
    "section_assessments",
    "knowledge_objects",
    "object_versions",
    "object_evidence",
    "object_relationships",
    "thinkers",
    "thinker_position_assertions",
    "thinker_position_relations",
    "retrieval_runs",
    "retrieval_candidates",
    "retrieval_signals",
    "retrieval_paths",
)
SAFE_SOURCE_ASSET_MEDIA_TYPES = frozenset(
    {
        "image/avif",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
    }
)
PUBLIC_PAYLOAD_DENY_FIELDS = frozenset(
    {
        "canonical_document",
        "canonical_text",
        "stored_path",
        "source_metadata_json",
    }
)


class EvidenceGraphError(ValueError):
    """Raised when a visualizer request violates the read-model contract."""


class EvidenceGraphNotFound(EvidenceGraphError):
    """Raised when a requested focus entity does not exist."""


class _SourceSafetyParser(HTMLParser):
    FORBIDDEN_TAGS = frozenset({"script", "iframe", "object", "embed"})

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag.lower() in self.FORBIDDEN_TAGS:
            raise EvidenceGraphError("canonical source contains executable markup")
        for name, value in attrs:
            lowered = name.lower()
            if lowered.startswith("on"):
                raise EvidenceGraphError("canonical source contains an event handler")
            if tag.lower() == "link" and lowered == "rel" and value:
                tokens = {item.lower() for item in value.split()}
                if tokens & {"stylesheet", "modulepreload", "preload"}:
                    raise EvidenceGraphError(
                        "canonical source references an executable resource"
                    )


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    material = "\0".join(str(part) for part in parts)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}:{digest}"


def _safe_id(value: str | None, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvidenceGraphError(f"{field} must be a non-empty identifier")
    result = value.strip()
    if ID_RE.fullmatch(result) is None:
        raise EvidenceGraphError(f"{field} has an invalid identifier")
    return result


def _node_limit(value: int | str | None) -> int:
    if value is None:
        return DEFAULT_NODE_LIMIT
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise EvidenceGraphError("limit must be an integer") from exc
    if not 1 <= result <= MAX_NODE_LIMIT:
        raise EvidenceGraphError(f"limit must be between 1 and {MAX_NODE_LIMIT}")
    return result


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _json_value(value: Any, default: Any, *, field: str) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise EvidenceGraphError(f"{field} is malformed JSON") from exc


def _safe_float(
    value: Any, default: float = 0.0, *, field: str
) -> float:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise EvidenceGraphError(f"{field} must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise EvidenceGraphError(
            f"{field} must be a finite number"
        ) from exc
    if not math.isfinite(result):
        raise EvidenceGraphError(f"{field} must be a finite number")
    return result


def _bounded_public_value(value: Any, depth: int = 0) -> Any:
    if depth >= 6:
        return None
    if isinstance(value, Mapping):
        return {
            str(key): _bounded_public_value(item, depth + 1)
            for key, item in list(value.items())[:100]
            if str(key) not in PUBLIC_PAYLOAD_DENY_FIELDS
        }
    if isinstance(value, (list, tuple)):
        return [_bounded_public_value(item, depth + 1) for item in value[:100]]
    if isinstance(value, str):
        return (
            value
            if len(value) <= 2_000
            else value[:1_999].rstrip() + "…"
        )
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:2_000]


def _tokens(text: str) -> list[str]:
    return list(dict.fromkeys(TOKEN_RE.findall(text.lower())))


def _label(value: Any, fallback: str, maximum: int = 72) -> str:
    text = " ".join(str(value or fallback).split())
    return text if len(text) <= maximum else text[: maximum - 1].rstrip() + "…"


def database_path(library_root: str | Path) -> Path:
    root = Path(library_root).expanduser().resolve()
    path = root / "strategy-library.sqlite3"
    if not path.is_file():
        raise EvidenceGraphError(f"library is not initialized: {root}")
    return path


def _trusted_relative_path(value: str, field: str) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise EvidenceGraphError(f"{field} is unavailable")
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or path.as_posix() != normalized
        or any(part in {"", ".", ".."} for part in path.parts)
        or ":" in normalized
    ):
        raise EvidenceGraphError(f"unsafe {field}")
    return path


def _trusted_file(root: Path, relative: PurePosixPath) -> Path:
    candidate = root / relative.as_posix()
    for part in (candidate, *candidate.parents):
        if part == root.parent:
            break
        if part.is_symlink():
            raise EvidenceGraphError("source resource must not be a symlink")
        if part == root:
            break
    path = candidate.resolve()
    if root != path and root not in path.parents:
        raise EvidenceGraphError("source path escapes library root")
    if not path.is_file() or path.is_symlink():
        raise EvidenceGraphNotFound("source resource not found")
    return path


def resolve_source_resource(
    library_root: str | Path,
    revision_id: str,
    asset_path: str | None = None,
) -> dict[str, Any]:
    """Resolve and verify one immutable source document or registered asset."""

    revision_id = _safe_id(revision_id, "revision_id")
    root = Path(library_root).expanduser().resolve()
    with connect_readonly(root) as connection:
        revision = _row(
            connection.execute(
                """
                SELECT revision_id, stored_path, document_sha256
                FROM source_revisions WHERE revision_id = ?
                """,
                (revision_id,),
            ).fetchone()
        )
        if revision is None:
            raise EvidenceGraphNotFound(f"unknown revision: {revision_id}")
        document_relative = _trusted_relative_path(
            revision["stored_path"], "stored_path"
        )
        document_path = _trusted_file(root, document_relative)
        if asset_path is None:
            if document_path.suffix.lower() != ".html":
                raise EvidenceGraphError("canonical source is not semantic HTML")
            body = document_path.read_bytes()
            if hashlib.sha256(body).hexdigest() != revision["document_sha256"]:
                raise EvidenceGraphError("canonical source digest mismatch")
            try:
                html = body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise EvidenceGraphError("canonical source is not UTF-8") from exc
            parser = _SourceSafetyParser(convert_charrefs=True)
            parser.feed(html)
            parser.close()
            return {
                "body": body,
                "media_type": "text/html; charset=utf-8",
                "sha256": revision["document_sha256"],
                "revision_id": revision_id,
                "asset": False,
            }
        relative_asset = _trusted_relative_path(asset_path, "asset path")
        asset = _row(
            connection.execute(
                """
                SELECT relative_path, sha256, media_type, byte_size
                FROM source_revision_assets
                WHERE source_revision_id = ? AND relative_path = ?
                """,
                (revision_id, relative_asset.as_posix()),
            ).fetchone()
        )
        if asset is None:
            raise EvidenceGraphNotFound("unknown source asset")
        media_type = str(asset["media_type"]).lower()
        if media_type not in SAFE_SOURCE_ASSET_MEDIA_TYPES:
            raise EvidenceGraphError("source asset media type is not allowed")
        asset_file = _trusted_file(document_path.parent, relative_asset)
        body = asset_file.read_bytes()
        if len(body) != int(asset["byte_size"]):
            raise EvidenceGraphError("source asset size mismatch")
        if hashlib.sha256(body).hexdigest() != asset["sha256"]:
            raise EvidenceGraphError("source asset digest mismatch")
        return {
            "body": body,
            "media_type": media_type,
            "sha256": asset["sha256"],
            "revision_id": revision_id,
            "asset": True,
        }


@contextmanager
def connect_readonly(library_root: str | Path) -> Iterator[sqlite3.Connection]:
    """Open the canonical database without creating files or changing pragmas."""

    path = database_path(library_root)
    connection = sqlite3.connect(
        f"{path.as_uri()}?mode=ro",
        uri=True,
        timeout=5.0,
        check_same_thread=False,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    try:
        yield connection
    finally:
        connection.close()


_schema_cache: dict[int, tuple[set[str], dict[str, set[str]]]] = {}


def _tables(connection: sqlite3.Connection) -> set[str]:
    conn_id = id(connection)
    cached = _schema_cache.get(conn_id)
    if cached is not None:
        return cached[0]
    result = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    _schema_cache[conn_id] = (result, {})
    return result


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    conn_id = id(connection)
    cached = _schema_cache.get(conn_id)
    if cached is None:
        tables = _tables(connection)
        cached = _schema_cache.get(conn_id, (tables, {}))
    tables, col_cache = cached
    if table in col_cache:
        return col_cache[table]
    if table not in tables:
        col_cache[table] = set()
        return col_cache[table]
    result = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
    col_cache[table] = result
    return result


def _has_columns(
    connection: sqlite3.Connection, table: str, required: Sequence[str]
) -> bool:
    return set(required).issubset(_columns(connection, table))


def _library_meta(connection: sqlite3.Connection) -> dict[str, str]:
    if not _has_columns(connection, "library_meta", ("key", "value")):
        return {}
    return {
        row["key"]: row["value"]
        for row in connection.execute("SELECT key, value FROM library_meta")
    }


def library_snapshot(
    connection: sqlite3.Connection, library_root: str | Path
) -> dict[str, Any]:
    """Return a deterministic snapshot fingerprint over observable tables."""

    tables = _tables(connection)
    table_facts: list[dict[str, Any]] = []
    for table in SNAPSHOT_TABLES:
        if table not in tables:
            continue
        columns = _columns(connection, table)
        fact: dict[str, Any] = {
            "table": table,
            "count": connection.execute(
                f"SELECT COUNT(*) AS count FROM {table}"
            ).fetchone()["count"],
        }
        for candidate in (
            "updated_at",
            "completed_at",
            "assessed_at",
            "recorded_at",
            "created_at",
        ):
            if candidate in columns:
                fact["latest"] = connection.execute(
                    f"SELECT MAX({candidate}) AS latest FROM {table}"
                ).fetchone()["latest"]
                break
        table_facts.append(fact)
    metadata = _library_meta(connection)
    payload = {
        "library_id": metadata.get("library_id", "unknown"),
        "schema_version": metadata.get(
            "schema_version", str(connection.execute("PRAGMA user_version").fetchone()[0])
        ),
        "tables": table_facts,
    }
    return {
        "library_id": payload["library_id"],
        "schema_version": payload["schema_version"],
        "snapshot_sha256": hashlib.sha256(
            _canonical_json(payload).encode("utf-8")
        ).hexdigest(),
        "library_root": str(Path(library_root).expanduser().resolve()),
    }


def _response(
    connection: sqlite3.Connection,
    library_root: str | Path,
    *,
    focus: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    rail: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
    groups: list[dict[str, Any]] | None = None,
    limit: int = DEFAULT_NODE_LIMIT,
) -> dict[str, Any]:
    snapshot = library_snapshot(connection, library_root)
    truncated_count = max(0, len(nodes) - limit)
    visible_nodes = nodes[:limit]
    visible_ids = {item["id"] for item in visible_nodes}
    visible_edges = [
        edge
        for edge in edges
        if edge["source"] in visible_ids and edge["target"] in visible_ids
    ]
    layout_key = hashlib.sha256(
        _canonical_json(
            {
                "snapshot": snapshot["snapshot_sha256"],
                "focus": focus,
                "layout_version": LAYOUT_VERSION,
                "nodes": [item["id"] for item in visible_nodes],
                "edges": [item["id"] for item in visible_edges],
            }
        ).encode("utf-8")
    ).hexdigest()
    return {
        "contract_version": CONTRACT_VERSION,
        "library_snapshot": snapshot,
        "focus": focus,
        "projection": {
            "nodes": visible_nodes,
            "edges": visible_edges,
            "groups": groups or [],
            "visible_node_count": len(visible_nodes),
            "visible_edge_count": len(visible_edges),
            "truncated": truncated_count > 0,
            "truncated_node_count": truncated_count,
            "node_limit": limit,
            "layout_version": LAYOUT_VERSION,
            "layout_key": layout_key,
        },
        "rail": rail or {"mode": "status", "items": []},
        "metrics": metrics or {},
    }


def _source_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    if not _has_columns(
        connection, "sources", ("source_id", "current_revision_id")
    ) or not _has_columns(
        connection,
        "source_revisions",
        ("revision_id", "source_id", "canonical_text", "text_sha256"),
    ):
        return []
    revisions = _columns(connection, "source_revisions")
    select = [
        "s.source_id",
        "s.current_revision_id AS revision_id",
        "r.title" if "title" in revisions else "s.source_id AS title",
        "r.creator" if "creator" in revisions else "'' AS creator",
        "r.source_kind" if "source_kind" in revisions else "'source' AS source_kind",
        "r.canonical_text",
        "r.text_sha256",
        "r.published_at" if "published_at" in revisions else "NULL AS published_at",
        "r.created_at" if "created_at" in revisions else "NULL AS created_at",
    ]
    rows = connection.execute(
        f"""
        SELECT {", ".join(select)}
        FROM sources s
        LEFT JOIN source_revisions r ON r.revision_id = s.current_revision_id
        ORDER BY COALESCE(r.title, s.source_id), s.source_id
        """
    ).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        item["canonical_text"] = item.get("canonical_text") or ""
        results.append(item)
    return results


def _structural_rows(
    connection: sqlite3.Connection, revision_id: str
) -> list[dict[str, Any]]:
    if not _has_columns(
        connection,
        "structural_nodes",
        (
            "node_id",
            "source_revision_id",
            "parent_node_id",
            "reading_order",
            "start_char",
            "end_char",
        ),
    ):
        return []
    columns = _columns(connection, "structural_nodes")
    select = [
        "node_id",
        "source_revision_id AS revision_id",
        "parent_node_id",
        "node_kind",
        "tag_name",
        "element_id",
        "dom_path",
        "reading_order AS ordinal",
        "CAST(reading_order AS TEXT) AS ordinal_path",
        "title",
        "start_char",
        "end_char",
    ]
    rows = connection.execute(
        f"""
        SELECT {", ".join(select)}
        FROM structural_nodes
        WHERE source_revision_id = ?
        ORDER BY reading_order, node_id
        """,
        (revision_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _latest_run(
    connection: sqlite3.Connection, revision_id: str
) -> dict[str, Any] | None:
    if not _has_columns(
        connection, "ingestion_runs", ("run_id", "revision_id", "status")
    ):
        return None
    columns = _columns(connection, "ingestion_runs")
    ordering = (
        "COALESCE(completed_at, started_at) DESC"
        if {"completed_at", "started_at"}.issubset(columns)
        else "rowid DESC"
    )
    return _row(
        connection.execute(
            f"SELECT * FROM ingestion_runs WHERE revision_id = ? ORDER BY {ordering} LIMIT 1",
            (revision_id,),
        ).fetchone()
    )


def _has_completed_prior_revision(
    connection: sqlite3.Connection, source_id: str, current_revision_id: str
) -> bool:
    if not _has_columns(
        connection, "ingestion_runs", ("revision_id", "status")
    ) or not _has_columns(
        connection, "source_revisions", ("revision_id", "source_id")
    ):
        return False
    return (
        connection.execute(
            """
            SELECT 1
            FROM ingestion_runs ir
            JOIN source_revisions sr ON sr.revision_id = ir.revision_id
            WHERE sr.source_id = ?
              AND ir.revision_id <> ?
              AND ir.status = 'completed'
            LIMIT 1
            """,
            (source_id, current_revision_id),
        ).fetchone()
        is not None
    )


def _assessment_map(
    connection: sqlite3.Connection, run_id: str
) -> dict[str, dict[str, Any]]:
    if not _has_columns(
        connection,
        "section_assessments",
        ("run_id", "structural_node_id", "status"),
    ):
        return {}
    columns = _columns(connection, "section_assessments")
    ordering = "assessed_at DESC" if "assessed_at" in columns else "rowid DESC"
    rows = connection.execute(
        f"""
        SELECT * FROM section_assessments
        WHERE run_id = ?
        ORDER BY {ordering}
        """,
        (run_id,),
    ).fetchall()
    results: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = dict(row)
        results.setdefault(item["structural_node_id"], item)
    return results


def _unit_map(
    connection: sqlite3.Connection, run_id: str
) -> dict[str, list[dict[str, Any]]]:
    if not _has_columns(
        connection,
        "processing_units",
        ("run_id", "structural_node_id", "state"),
    ):
        return {}
    results: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in connection.execute(
        "SELECT * FROM processing_units WHERE run_id = ? ORDER BY ordinal, unit_id",
        (run_id,),
    ):
        results[row["structural_node_id"]].append(dict(row))
    return dict(results)


def _resolve_assessment_upwards(
    node_id: str,
    assessments: Mapping[str, Mapping[str, Any]],
    units: Mapping[str, Sequence[Mapping[str, Any]]],
    by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[Mapping[str, Any] | None, Sequence[Mapping[str, Any]]]:
    current = node_id
    visited: set[str] = set()
    while current and current not in visited:
        visited.add(current)
        if current in assessments:
            return assessments[current], units.get(current, [])
        if current in units:
            return None, units[current]
        parent_id = by_id.get(current, {}).get("parent_node_id")
        if not parent_id or parent_id == current or parent_id not in by_id:
            break
        current = parent_id
    return None, []


def _leaf_state(
    *,
    assessment: Mapping[str, Any] | None,
    units: Sequence[Mapping[str, Any]],
    run_status: str,
) -> tuple[str, str]:
    assessment_status = str((assessment or {}).get("status") or "")
    unit_states = {str(item.get("state") or "") for item in units}
    if assessment_status == "failed" or "failed" in unit_states or run_status == "failed":
        return "failed", assessment_status or "failed"
    if assessment_status == "ambiguous" or "ambiguous" in unit_states:
        return "ambiguous", assessment_status or "ambiguous"
    if "leased" in unit_states or run_status in {"running", "queued"}:
        return "running", assessment_status or "running"
    if assessment_status in TERMINAL_ASSESSMENTS:
        return "complete", assessment_status
    if "completed" in unit_states and not assessment_status:
        return "unprocessed", "missing_assessment"
    return "unprocessed", assessment_status or "unprocessed"


def _dominant_state(states: Sequence[str]) -> str:
    return max(states or ["unprocessed"], key=lambda item: PROCESSING_PRECEDENCE.get(item, 2))


def source_coverage(
    library_root: str | Path,
    revision_id: str,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    revision_id = _safe_id(revision_id, "revision_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        return _source_coverage(connection, library_root, revision_id, node_limit)


def _source_coverage(
    connection: sqlite3.Connection,
    library_root: str | Path,
    revision_id: str,
    limit: int,
) -> dict[str, Any]:
    source = next(
        (item for item in _source_rows(connection) if item["revision_id"] == revision_id),
        None,
    )
    if source is None:
        raise EvidenceGraphNotFound(f"unknown revision: {revision_id}")
    rows = _structural_rows(connection, revision_id)
    run = _latest_run(connection, revision_id)
    run_id = str((run or {}).get("run_id") or "")
    assessments = _assessment_map(connection, run_id) if run_id else {}
    units = _unit_map(connection, run_id) if run_id else {}
    run_status = str((run or {}).get("status") or "")
    if not rows:
        state = "unprocessed"
        if _has_completed_prior_revision(connection, source["source_id"], revision_id):
            state = "changed"
        weight = max(len(source.get("canonical_text") or ""), 1)
        node = {
            "id": revision_id,
            "kind": "revision",
            "label": _label(source.get("title"), revision_id),
            "state": state,
            "semantic_state": "unprocessed",
            "weight": weight,
            "fraction": 1.0,
            "depth": 0,
            "ordinal_path": "0",
            "parent_id": None,
            "badges": [state],
            "aria_label": f"{source.get('title') or revision_id}: {state}",
        }
        return _response(
            connection,
            library_root,
            focus={
                "kind": "source",
                "id": revision_id,
                "label": _label(source.get("title"), revision_id),
                "state": state,
            },
            nodes=[node],
            edges=[],
            rail={"mode": "coverage", "items": [{"state": state, "weight": weight}]},
            metrics={
                "completion_ratio": 0.0,
                "weighted_text_length": weight,
                "structural_node_count": 0,
                "assessment_counts": {},
            },
            limit=limit,
        )

    children: dict[str | None, list[str]] = defaultdict(list)
    by_id = {item["node_id"]: item for item in rows}
    for item in rows:
        children[item.get("parent_node_id")].append(item["node_id"])
    leaves = [item for item in rows if not children.get(item["node_id"])]
    leaf_data: dict[str, dict[str, Any]] = {}
    for leaf in leaves:
        resolved_assessment, resolved_units = _resolve_assessment_upwards(
            leaf["node_id"], assessments, units, by_id
        )
        state, semantic_state = _leaf_state(
            assessment=resolved_assessment,
            units=resolved_units,
            run_status=run_status,
        )
        leaf_data[leaf["node_id"]] = {
            "state": state,
            "semantic_state": semantic_state,
            "weight": max(int(leaf["end_char"]) - int(leaf["start_char"]), 1),
        }

    descendants_cache: dict[str, list[str]] = {}

    def descendant_leaves(node_id: str) -> list[str]:
        if node_id in descendants_cache:
            return descendants_cache[node_id]
        if node_id in leaf_data:
            result = [node_id]
        else:
            result = [
                leaf_id
                for child_id in children.get(node_id, [])
                for leaf_id in descendant_leaves(child_id)
            ]
        descendants_cache[node_id] = result
        return result

    depths: dict[str, int] = {}

    def depth(node_id: str) -> int:
        if node_id in depths:
            return depths[node_id]
        parent_id = by_id[node_id].get("parent_node_id")
        depths[node_id] = 0 if not parent_id or parent_id not in by_id else depth(parent_id) + 1
        return depths[node_id]

    total_weight = sum(item["weight"] for item in leaf_data.values()) or 1
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for item in rows:
        descendant_ids = descendant_leaves(item["node_id"])
        aggregate = [leaf_data[leaf_id] for leaf_id in descendant_ids]
        state = _dominant_state([leaf["state"] for leaf in aggregate])
        semantic_counts = Counter(leaf["semantic_state"] for leaf in aggregate)
        weight = sum(leaf["weight"] for leaf in aggregate) or max(
            int(item["end_char"]) - int(item["start_char"]), 1
        )
        label = _label(item.get("title"), item["node_kind"])
        nodes.append(
            {
                "id": item["node_id"],
                "kind": item["node_kind"],
                "label": label,
                "state": state,
                "semantic_state": (
                    next(iter(semantic_counts))
                    if len(semantic_counts) == 1
                    else "mixed"
                ),
                "semantic_counts": dict(sorted(semantic_counts.items())),
                "weight": weight,
                "fraction": weight / total_weight,
                "depth": depth(item["node_id"]),
                "ordinal_path": str(item.get("ordinal_path") or item.get("ordinal") or ""),
                "parent_id": item.get("parent_node_id"),
                "badges": [state, *sorted(semantic_counts)],
                "aria_label": f"{label}: {state}",
            }
        )
        parent_id = item.get("parent_node_id")
        if parent_id and parent_id in by_id:
            edges.append(
                {
                    "id": _stable_id("edge", parent_id, item["node_id"], "contains"),
                    "source": parent_id,
                    "target": item["node_id"],
                    "kind": "contains",
                    "polarity": "structural",
                    "directed": True,
                    "confidence": 1.0,
                    "evidence_count": 0,
                }
            )
    leaf_states = [item["state"] for item in leaf_data.values()]
    overall_state = _dominant_state(leaf_states)
    if overall_state == "unprocessed" and _has_completed_prior_revision(
        connection, source["source_id"], revision_id
    ):
        overall_state = "changed"
    state_weights = Counter()
    semantic_counts = Counter()
    for item in leaf_data.values():
        state_weights[item["state"]] += item["weight"]
        semantic_counts[item["semantic_state"]] += 1
    complete_weight = state_weights["complete"]
    return _response(
        connection,
        library_root,
        focus={
            "kind": "source",
            "id": revision_id,
            "label": _label(source.get("title"), revision_id),
            "state": overall_state,
            "source_id": source["source_id"],
            "run_id": run_id or None,
        },
        nodes=nodes,
        edges=edges,
        rail={
            "mode": "coverage",
            "items": [
                {
                    "state": state,
                    "weight": state_weights[state],
                    "fraction": state_weights[state] / total_weight,
                }
                for state in (
                    "complete",
                    "changed",
                    "running",
                    "ambiguous",
                    "failed",
                    "unprocessed",
                )
                if state_weights[state]
            ],
        },
        metrics={
            "completion_ratio": complete_weight / total_weight,
            "weighted_text_length": total_weight,
            "structural_node_count": len(rows),
            "required_leaf_count": len(leaves),
            "assessment_counts": dict(sorted(semantic_counts.items())),
        },
        limit=limit,
    )


def source_overview(
    library_root: str | Path,
    revision_id: str,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Semantic overview projection for a source revision.

    Returns source metadata, ingestion coverage, semantic yield, clusters,
    representative evidence, and cross-source availability state.
    """

    revision_id = _safe_id(revision_id, "revision_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        return _source_overview(connection, library_root, revision_id, node_limit)


def _source_overview(
    connection: sqlite3.Connection,
    library_root: str | Path,
    revision_id: str,
    limit: int,
) -> dict[str, Any]:
    source = next(
        (item for item in _source_rows(connection) if item["revision_id"] == revision_id),
        None,
    )
    if source is None:
        raise EvidenceGraphNotFound(f"unknown revision: {revision_id}")

    # Ingestion coverage (reuse weighted-leaf logic).
    rows = _structural_rows(connection, revision_id)
    run = _latest_run(connection, revision_id)
    run_id = str((run or {}).get("run_id") or "")
    assessments = _assessment_map(connection, run_id) if run_id else {}
    units = _unit_map(connection, run_id) if run_id else {}
    run_status = str((run or {}).get("status") or "")
    ingestion_coverage = 0.0
    unresolved_count = 0
    if rows:
        children: dict[str | None, list[str]] = defaultdict(list)
        by_id = {item["node_id"]: item for item in rows}
        for item in rows:
            children[item.get("parent_node_id")].append(item["node_id"])
        leaves = [item for item in rows if not children.get(item["node_id"])]
        total_weight = 0
        complete_weight = 0
        for leaf in leaves:
            resolved_assessment, resolved_units = _resolve_assessment_upwards(
                leaf["node_id"], assessments, units, by_id
            )
            state, _semantic = _leaf_state(
                assessment=resolved_assessment,
                units=resolved_units,
                run_status=run_status,
            )
            weight = max(int(leaf["end_char"]) - int(leaf["start_char"]), 1)
            total_weight += weight
            if state == "complete":
                complete_weight += weight
            if state in ("ambiguous", "failed", "unprocessed"):
                unresolved_count += 1
        ingestion_coverage = complete_weight / max(total_weight, 1)

    # Semantic yield: objects with evidence from this source revision.
    concept_count = 0
    claim_count = 0
    clusters: list[dict[str, Any]] = []
    if _has_columns(
        connection, "object_evidence", ("version_id", "anchor_id")
    ) and _has_columns(
        connection, "anchors", ("anchor_id", "source_revision_id")
    ):
        object_rows = connection.execute(
            """
            SELECT DISTINCT ko.object_id, ko.object_type, ko.canonical_key,
                   ov.version_id, ov.title, ov.principle, ov.summary,
                   ov.confidence, ov.claim_type
            FROM object_evidence oe
            JOIN anchors a ON a.anchor_id = oe.anchor_id
            JOIN object_versions ov ON ov.version_id = oe.version_id
            JOIN knowledge_objects ko ON ko.object_id = ov.object_id
            WHERE a.source_revision_id = ?
              AND ko.current_version_id = ov.version_id
            ORDER BY ko.object_type, ov.title
            """,
            (revision_id,),
        ).fetchall()
        concept_count = len(object_rows)
        claim_count = sum(
            1 for row in object_rows
            if (dict(row) if isinstance(row, sqlite3.Row) else {}).get("claim_type")
            not in (None, "", "statement")
        )
        # Build clusters grouped by object_type.
        type_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in object_rows:
            item = dict(row) if isinstance(row, sqlite3.Row) else dict(zip(
                ["object_id", "object_type", "canonical_key", "version_id",
                 "title", "principle", "summary", "confidence", "claim_type"],
                row,
            ))
            type_groups[item.get("object_type") or "object"].append(item)
        for obj_type, items in sorted(
            type_groups.items(), key=lambda kv: (-len(kv[1]), kv[0])
        )[:8]:
            representative = items[0]
            representative_excerpt = ""
            evidence_items = _bounded_evidence(
                connection, "object_evidence", "version_id",
                str(representative.get("version_id") or ""),
                role_column="evidence_role",
            )
            if evidence_items:
                representative_excerpt = str(evidence_items[0].get("exact_excerpt") or "")
            # Strongest relationships for this cluster's objects.
            strongest_relationships: list[dict[str, Any]] = []
            cluster_version_ids = [
                str(item.get("version_id") or "") for item in items[:10]
            ]
            if cluster_version_ids and _has_columns(
                connection,
                "object_relationships",
                ("relationship_id", "source_version_id", "target_version_id", "relationship_type"),
            ):
                placeholders = ",".join("?" * len(cluster_version_ids))
                rel_rows = connection.execute(
                    f"""
                    SELECT r.relationship_type, r.source_version_id, r.target_version_id,
                           ov.title AS target_title
                    FROM object_relationships r
                    LEFT JOIN object_versions ov ON ov.version_id = r.target_version_id
                    WHERE r.source_version_id IN ({placeholders})
                    ORDER BY r.relationship_type
                    LIMIT 6
                    """,
                    cluster_version_ids,
                ).fetchall()
                for rel_row in rel_rows[:2]:
                    rel_item = dict(rel_row)
                    strongest_relationships.append({
                        "relation": rel_item.get("relationship_type") or "related_to",
                        "target_label": rel_item.get("target_title") or "",
                    })
            clusters.append({
                "label": obj_type.replace("_", " ").title(),
                "object_count": len(items),
                "object_type": obj_type,
                "representative_title": str(representative.get("title") or ""),
                "representative_object_id": str(representative.get("object_id") or ""),
                "representative_excerpt": representative_excerpt[:MAX_EXCERPT_CHARS],
                "strongest_relationships": strongest_relationships,
            })

    # Cross-source state.
    source_count_row = connection.execute(
        "SELECT COUNT(DISTINCT source_id) AS cnt FROM sources"
    ).fetchone()
    source_count = int(dict(source_count_row).get("cnt") or 0) if source_count_row else 0
    if source_count <= 1:
        cross_source_state = "unavailable_one_source"
    else:
        # Check for actual evidence-backed overlap: canonical objects with evidence
        # from distinct source revisions.
        overlap = False
        if _has_columns(
            connection, "object_evidence", ("version_id", "anchor_id")
        ) and _has_columns(
            connection, "anchors", ("anchor_id", "source_revision_id")
        ):
            overlap_row = connection.execute(
                """
                SELECT oe.version_id, COUNT(DISTINCT a.source_revision_id) AS rev_count
                FROM object_evidence oe
                JOIN anchors a ON a.anchor_id = oe.anchor_id
                GROUP BY oe.version_id
                HAVING rev_count > 1
                LIMIT 1
                """
            ).fetchone()
            overlap = overlap_row is not None
        cross_source_state = "available" if overlap else "no_evidence_backed_overlap"

    return _response(
        connection,
        library_root,
        focus={
            "kind": "source",
            "id": revision_id,
            "label": _label(source.get("title"), revision_id),
            "state": "overview",
            "source_id": source["source_id"],
            "view": "overview",
        },
        nodes=[],
        edges=[],
        rail={
            "mode": "overview",
            "items": [
                {"state": "concepts", "count": concept_count},
                {"state": "claims", "count": claim_count},
                {"state": "unresolved", "count": unresolved_count},
            ],
        },
        metrics={
            "completion_ratio": ingestion_coverage,
            "concept_count": concept_count,
            "claim_count": claim_count,
            "unresolved_sections": unresolved_count,
            "cross_source_state": cross_source_state,
            "clusters": clusters,
        },
        limit=limit,
    )


def source_concepts(
    library_root: str | Path,
    revision_id: str,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Graph projection of canonical concepts anchored to a source revision.

    Returns nodes (objects) and edges (relationships between them) bounded
    to the node limit.
    """

    revision_id = _safe_id(revision_id, "revision_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        return _source_concepts(connection, library_root, revision_id, node_limit)


def _source_concepts(
    connection: sqlite3.Connection,
    library_root: str | Path,
    revision_id: str,
    limit: int,
) -> dict[str, Any]:
    source = next(
        (item for item in _source_rows(connection) if item["revision_id"] == revision_id),
        None,
    )
    if source is None:
        raise EvidenceGraphNotFound(f"unknown revision: {revision_id}")

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    node_ids: set[str] = set()

    if _has_columns(
        connection, "object_evidence", ("version_id", "anchor_id")
    ) and _has_columns(
        connection, "anchors", ("anchor_id", "source_revision_id")
    ):
        object_rows = connection.execute(
            """
            SELECT DISTINCT ko.object_id, ko.object_type, ko.canonical_key,
                   ov.version_id, ov.title, ov.summary, ov.confidence
            FROM object_evidence oe
            JOIN anchors a ON a.anchor_id = oe.anchor_id
            JOIN object_versions ov ON ov.version_id = oe.version_id
            JOIN knowledge_objects ko ON ko.object_id = ov.object_id
            WHERE a.source_revision_id = ?
              AND ko.current_version_id = ov.version_id
            ORDER BY ko.object_type, ov.title
            LIMIT ?
            """,
            (revision_id, limit),
        ).fetchall()
        version_to_object: dict[str, str] = {}
        for row in object_rows:
            item = dict(row)
            obj_id = item["object_id"]
            if obj_id in node_ids:
                continue
            node_ids.add(obj_id)
            version_to_object[str(item.get("version_id") or "")] = obj_id
            nodes.append({
                "id": obj_id,
                "kind": item.get("object_type") or "concept",
                "label": _label(item.get("title"), item.get("canonical_key")),
                "state": "current",
                "object_id": obj_id,
                "confidence": _safe_float(item.get("confidence"), field="confidence"),
                "badges": [item.get("object_type") or "concept"],
                "aria_label": f"{_label(item.get('title'), item.get('canonical_key'))}: {item.get('object_type') or 'concept'}",
            })
        # Relationships between these objects.
        if len(version_to_object) >= 2 and _has_columns(
            connection,
            "object_relationships",
            ("relationship_id", "source_version_id", "target_version_id", "relationship_type"),
        ):
            version_ids = list(version_to_object.keys())
            placeholders = ",".join("?" * len(version_ids))
            rel_rows = connection.execute(
                f"""
                SELECT relationship_id, source_version_id, target_version_id,
                       relationship_type
                FROM object_relationships
                WHERE source_version_id IN ({placeholders})
                  AND target_version_id IN ({placeholders})
                ORDER BY relationship_type
                LIMIT ?
                """,
                (*version_ids, *version_ids, limit * 2),
            ).fetchall()
            for rel_row in rel_rows:
                rel = dict(rel_row)
                src_obj = version_to_object.get(str(rel["source_version_id"]))
                tgt_obj = version_to_object.get(str(rel["target_version_id"]))
                if src_obj and tgt_obj and src_obj != tgt_obj:
                    edges.append({
                        "id": rel["relationship_id"],
                        "source": src_obj,
                        "target": tgt_obj,
                        "kind": rel.get("relationship_type") or "related_to",
                        "directed": True,
                        "derived": False,
                        "polarity": "supportive",
                    })

    return _response(
        connection,
        library_root,
        focus={
            "kind": "source",
            "id": revision_id,
            "label": _label(source.get("title"), revision_id),
            "state": "concepts",
            "source_id": source["source_id"],
            "view": "concepts",
        },
        nodes=nodes,
        edges=edges,
        rail={
            "mode": "concepts",
            "items": [{"state": "concepts", "count": len(nodes)}],
        },
        metrics={
            "concept_count": len(nodes),
            "relationship_count": len(edges),
        },
        limit=limit,
    )


def source_evidence(
    library_root: str | Path,
    revision_id: str,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Evidence excerpt projection grouped by structural section.

    Returns evidence items anchored to this source revision with exact
    excerpts, roles, object labels, and source deep-links.
    """

    revision_id = _safe_id(revision_id, "revision_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        return _source_evidence(connection, library_root, revision_id, node_limit)


def _source_evidence(
    connection: sqlite3.Connection,
    library_root: str | Path,
    revision_id: str,
    limit: int,
) -> dict[str, Any]:
    source = next(
        (item for item in _source_rows(connection) if item["revision_id"] == revision_id),
        None,
    )
    if source is None:
        raise EvidenceGraphNotFound(f"unknown revision: {revision_id}")

    nodes: list[dict[str, Any]] = []
    if _has_columns(
        connection, "object_evidence", ("version_id", "anchor_id", "evidence_role", "exact_excerpt")
    ) and _has_columns(
        connection, "anchors", ("anchor_id", "source_revision_id", "structural_node_id", "start_char", "end_char")
    ):
        evidence_rows = connection.execute(
            """
            SELECT e.evidence_id, e.evidence_role, e.exact_excerpt,
                   ov.title AS object_title, ov.version_id,
                   ko.object_id, ko.object_type,
                   a.structural_node_id, a.start_char, a.end_char,
                   sn.title AS section_title, sn.depth AS section_depth
            FROM object_evidence e
            JOIN anchors a ON a.anchor_id = e.anchor_id
            JOIN object_versions ov ON ov.version_id = e.version_id
            JOIN knowledge_objects ko ON ko.object_id = ov.object_id
            LEFT JOIN structural_nodes sn ON sn.node_id = a.structural_node_id
            WHERE a.source_revision_id = ?
            ORDER BY COALESCE(sn.depth, 0), COALESCE(sn.title, ''), a.start_char
            LIMIT ?
            """,
            (revision_id, min(limit * 3, 150)),
        ).fetchall()
        for row in evidence_rows:
            item = dict(row)
            excerpt = str(item.get("exact_excerpt") or "")
            if len(excerpt) > MAX_EXCERPT_CHARS:
                excerpt = excerpt[:MAX_EXCERPT_CHARS - 1].rstrip() + "\u2026"
            section_label = item.get("section_title") or f"Section {(item.get('section_depth') or 0) + 1}"
            action = _source_action(
                revision_id,
                item.get("structural_node_id"),
                start_char=item.get("start_char"),
                end_char=item.get("end_char"),
            )
            nodes.append({
                "id": item.get("evidence_id") or f"ev:{item.get('version_id')}:{len(nodes)}",
                "kind": "evidence_excerpt",
                "label": item.get("object_title") or item.get("object_id") or "Evidence",
                "state": "current",
                "section_label": section_label,
                "depth": item.get("section_depth") or 0,
                "exact_excerpt": excerpt,
                "evidence_role": item.get("evidence_role") or "",
                "object_label": item.get("object_title") or "",
                "object_id": item.get("object_id") or "",
                "actions": [action] if action else [],
                "aria_label": f"Evidence for {item.get('object_title') or 'object'}: {excerpt[:60]}",
            })

    return _response(
        connection,
        library_root,
        focus={
            "kind": "source",
            "id": revision_id,
            "label": _label(source.get("title"), revision_id),
            "state": "evidence",
            "source_id": source["source_id"],
            "view": "evidence",
        },
        nodes=nodes,
        edges=[],
        rail={
            "mode": "evidence",
            "items": [{"state": "excerpts", "count": len(nodes)}],
        },
        metrics={
            "evidence_count": len(nodes),
        },
        limit=limit,
    )


def library_overview(
    library_root: str | Path, *, limit: int | None = None
) -> dict[str, Any]:
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        sources = _source_rows(connection)
        nodes: list[dict[str, Any]] = []
        segments = Counter()
        total_weight = 0
        complete_weight = 0
        for source in sources:
            revision_id = source.get("revision_id")
            if not revision_id:
                continue
            coverage = _source_coverage(
                connection, library_root, revision_id, MAX_NODE_LIMIT
            )
            state = coverage["focus"]["state"]
            weight = max(int(coverage["metrics"].get("weighted_text_length", 1)), 1)
            ratio = float(coverage["metrics"].get("completion_ratio", 0.0))
            segments[state] += weight
            total_weight += weight
            complete_weight += round(weight * ratio)
            label = _label(source.get("title"), source["source_id"])
            # Semantic yield counts for this source.
            src_concept_count = 0
            src_claim_count = 0
            if _has_columns(
                connection, "object_evidence", ("version_id", "anchor_id")
            ) and _has_columns(
                connection, "anchors", ("anchor_id", "source_revision_id")
            ):
                yield_row = connection.execute(
                    """
                    SELECT COUNT(DISTINCT ov.version_id) AS concept_count,
                           SUM(CASE WHEN ov.claim_type IS NOT NULL
                                     AND ov.claim_type != '' AND ov.claim_type != 'statement'
                                    THEN 1 ELSE 0 END) AS claim_count
                    FROM object_evidence oe
                    JOIN anchors a ON a.anchor_id = oe.anchor_id
                    JOIN object_versions ov ON ov.version_id = oe.version_id
                    JOIN knowledge_objects ko ON ko.object_id = ov.object_id
                    WHERE a.source_revision_id = ?
                      AND ko.current_version_id = ov.version_id
                    """,
                    (revision_id,),
                ).fetchone()
                if yield_row:
                    src_concept_count = int(dict(yield_row).get("concept_count") or 0)
                    src_claim_count = int(dict(yield_row).get("claim_count") or 0)
            word_count = len((source.get("canonical_text") or "").split())
            nodes.append(
                {
                    "id": source["source_id"],
                    "kind": "source",
                    "label": label,
                    "state": state,
                    "weight": weight,
                    "completion_ratio": ratio,
                    "revision_id": revision_id,
                    "creator": source.get("creator") or "",
                    "source_kind": source.get("source_kind") or "source",
                    "word_count": word_count,
                    "concept_count": src_concept_count,
                    "claim_count": src_claim_count,
                    "unresolved_count": int(
                        coverage["metrics"].get("required_leaf_count", 0)
                    ) - int(
                        coverage["metrics"].get("required_leaf_count", 0) * ratio
                    ),
                    "badges": [state, source.get("source_kind") or "source"],
                    "aria_label": f"{label}: {state}, {ratio:.0%} complete",
                }
            )
        return _response(
            connection,
            library_root,
            focus={
                "kind": "library",
                "id": _library_meta(connection).get("library_id", "library"),
                "label": "Strategy library",
                "state": _dominant_state([node["state"] for node in nodes]),
            },
            nodes=nodes,
            edges=[],
            rail={
                "mode": "coverage",
                "items": [
                    {
                        "state": state,
                        "weight": weight,
                        "fraction": weight / max(total_weight, 1),
                    }
                    for state, weight in sorted(
                        segments.items(),
                        key=lambda item: PROCESSING_PRECEDENCE.get(item[0], 2),
                    )
                ],
            },
            metrics={
                "source_count": len(nodes),
                "weighted_text_length": total_weight,
                "completion_ratio": complete_weight / max(total_weight, 1),
            },
            limit=node_limit,
        )


def _object_base(
    connection: sqlite3.Connection, object_id: str
) -> dict[str, Any] | None:
    if not _has_columns(
        connection,
        "knowledge_objects",
        ("object_id", "object_type", "current_version_id"),
    ):
        return None
    obj = _row(
        connection.execute(
            "SELECT * FROM knowledge_objects WHERE object_id = ?", (object_id,)
        ).fetchone()
    )
    if obj is None:
        return None
    version = None
    if _has_columns(
        connection, "object_versions", ("version_id", "object_id")
    ) and obj.get("current_version_id"):
        version = _row(
            connection.execute(
                "SELECT * FROM object_versions WHERE version_id = ?",
                (obj["current_version_id"],),
            ).fetchone()
        )
    material = version or {}
    return {
        **obj,
        "version": material,
        "label": _label(
            material.get("title")
            or material.get("summary")
            or obj.get("canonical_key"),
            object_id,
        ),
        "summary": _label(
            material.get("summary")
            or material.get("principle")
            or material.get("mechanism"),
            "",
            140,
        ),
        "confidence": float(material.get("confidence") or 0.0),
    }


def _source_action(
    revision_id: str,
    element_id: str | None,
    *,
    start_char: int | None = None,
    end_char: int | None = None,
) -> dict[str, str]:
    href = f"/source/{quote(revision_id, safe='')}/"
    if element_id:
        href += f"#{quote(element_id, safe='')}"
    elif start_char is not None and end_char is not None:
        href += f"#text={start_char},{end_char}"
    return {
        "kind": "open_source_evidence",
        "label": "Open source evidence",
        "href": href,
    }


def _bounded_evidence(
    connection: sqlite3.Connection,
    table: str,
    owner_column: str,
    owner_id: str,
    *,
    role_column: str,
    limit: int = MAX_EVIDENCE_ITEMS,
) -> list[dict[str, Any]]:
    if not _has_columns(
        connection,
        table,
        ("evidence_id", owner_column, "anchor_id", role_column, "exact_excerpt"),
    ) or not _has_columns(
        connection,
        "anchors",
        (
            "anchor_id",
            "source_revision_id",
            "start_element_id",
            "end_element_id",
            "start_char",
            "end_char",
        ),
    ):
        return []
    columns = _columns(connection, table)
    rows = connection.execute(
        f"""
        SELECT e.evidence_id, e.{role_column} AS role, e.exact_excerpt,
               {"e.confidence" if "confidence" in columns else "1.0 AS confidence"},
               a.anchor_id, a.source_revision_id, a.structural_node_id,
               a.start_element_id, a.end_element_id, a.start_char, a.end_char,
               sr.source_id, sr.title
        FROM {table} e
        JOIN anchors a ON a.anchor_id = e.anchor_id
        JOIN source_revisions sr ON sr.revision_id = a.source_revision_id
        WHERE e.{owner_column} = ?
        ORDER BY a.source_revision_id, a.start_char, e.evidence_id
        LIMIT ?
        """,
        (owner_id, limit),
    ).fetchall()
    evidence: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        excerpt = str(item.get("exact_excerpt") or "")
        excerpt_truncated = len(excerpt) > MAX_EXCERPT_CHARS
        excerpt = (
            excerpt
            if not excerpt_truncated
            else excerpt[: MAX_EXCERPT_CHARS - 1].rstrip() + "…"
        )
        action = _source_action(
            item["source_revision_id"],
            item.get("start_element_id"),
            start_char=item.get("start_char"),
            end_char=item.get("end_char"),
        )
        evidence.append(
            {
                "evidence_id": item["evidence_id"],
                "role": item.get("role") or "",
                "exact_excerpt": excerpt,
                "excerpt_truncated": excerpt_truncated,
                "confidence": _safe_float(
                    item.get("confidence"),
                    field="object_evidence.confidence",
                ),
                "anchor_id": item["anchor_id"],
                "source_id": item["source_id"],
                "source_revision_id": item["source_revision_id"],
                "title": item.get("title") or item["source_id"],
                "element_id": item.get("start_element_id"),
                "start_element_id": item.get("start_element_id"),
                "end_element_id": item.get("end_element_id"),
                "start_char": item.get("start_char"),
                "end_char": item.get("end_char"),
                "portable_href": action["href"],
                "action": action,
            }
        )
    return evidence


def _evidence_stacks(
    connection: sqlite3.Connection, version_id: str
) -> list[dict[str, Any]]:
    if not _has_columns(
        connection, "object_evidence", ("version_id", "anchor_id")
    ) or not _has_columns(
        connection, "anchors", ("anchor_id", "source_revision_id", "start_char")
    ):
        return []
    evidence_columns = _columns(connection, "object_evidence")
    revision_columns = _columns(connection, "source_revisions")
    rows = connection.execute(
        f"""
        SELECT a.source_revision_id AS revision_id,
               sr.source_id,
               {"sr.title" if "title" in revision_columns else "sr.revision_id AS title"},
               COUNT(*) AS evidence_count,
               {"AVG(oe.confidence)" if "confidence" in evidence_columns else "1.0 AS confidence"},
               MIN(a.start_char) AS first_ordinal
        FROM object_evidence oe
        JOIN anchors a ON a.anchor_id = oe.anchor_id
        JOIN source_revisions sr ON sr.revision_id = a.source_revision_id
        WHERE oe.version_id = ?
        GROUP BY a.source_revision_id, sr.source_id, title
        ORDER BY title, a.source_revision_id
        """,
        (version_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def object_focus(
    library_root: str | Path, object_id: str, *, limit: int | None = None
) -> dict[str, Any]:
    object_id = _safe_id(object_id, "object_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        return _object_focus(connection, library_root, object_id, node_limit)


def _object_focus(
    connection: sqlite3.Connection,
    library_root: str | Path,
    object_id: str,
    limit: int,
) -> dict[str, Any]:
    center = _object_base(connection, object_id)
    if center is None:
        raise EvidenceGraphNotFound(f"unknown object: {object_id}")
    nodes: dict[str, dict[str, Any]] = {
        object_id: {
            "id": object_id,
            "kind": center.get("object_type") or "knowledge_object",
            "label": center["label"],
            "summary": center["summary"],
            "state": "current",
            "confidence": center["confidence"],
            "weight": 1,
            "badges": ["focus", center.get("object_type") or "object"],
            "aria_label": f"Focused knowledge object: {center['label']}",
            "evidence": _bounded_evidence(
                connection,
                "object_evidence",
                "version_id",
                str(center.get("current_version_id") or ""),
                role_column="evidence_role",
            ),
        }
    }
    edges: list[dict[str, Any]] = []
    version_id = center.get("current_version_id")
    relationship_count = 0
    if version_id and _has_columns(
        connection,
        "object_relationships",
        ("relationship_id", "source_version_id", "target_version_id", "relationship_type"),
    ):
        rows = connection.execute(
            """
            SELECT * FROM object_relationships
            WHERE source_version_id = ? OR target_version_id = ?
            ORDER BY relationship_type, relationship_id
            """,
            (version_id, version_id),
        ).fetchall()
        for row in rows:
            relation = dict(row)
            other_version = (
                relation["target_version_id"]
                if relation["source_version_id"] == version_id
                else relation["source_version_id"]
            )
            other_row = connection.execute(
                "SELECT object_id FROM object_versions WHERE version_id = ?",
                (other_version,),
            ).fetchone()
            if not other_row:
                continue
            other = _object_base(connection, other_row["object_id"])
            if other is None:
                continue
            nodes.setdefault(
                other["object_id"],
                {
                    "id": other["object_id"],
                    "kind": other.get("object_type") or "knowledge_object",
                    "label": other["label"],
                    "summary": other["summary"],
                    "state": "related",
                    "confidence": other["confidence"],
                    "weight": 1,
                    "badges": [relation["relationship_type"]],
                    "aria_label": f"{other['label']}: {relation['relationship_type']}",
                },
            )
            relation_evidence = _bounded_evidence(
                connection,
                "relationship_evidence",
                "relationship_id",
                relation["relationship_id"],
                role_column="evidence_role",
            )
            evidence_count = len(relation_evidence)
            direction = (
                "forward"
                if relation["source_version_id"] == version_id
                else "reverse"
            )
            source_object = (
                object_id
                if relation["source_version_id"] == version_id
                else other["object_id"]
            )
            target_object = (
                other["object_id"]
                if relation["target_version_id"] == other_version
                else object_id
            )
            edges.append(
                {
                    "id": relation["relationship_id"],
                    "source": source_object,
                    "target": target_object,
                    "kind": relation["relationship_type"],
                    "polarity": (
                        "contradictory"
                        if relation["relationship_type"]
                        in {"contradicts", "anti_example_of", "fails_when"}
                        else "qualifying"
                        if relation["relationship_type"] == "qualifies"
                        else "supportive"
                    ),
                    "directed": True,
                    "direction": direction,
                    "direct": True,
                    "derived": False,
                    "system_derived": False,
                    "rule_id": None,
                    "derivation_rule_ids": [],
                    "confidence": float(relation.get("confidence") or 0.0),
                    "evidence_count": evidence_count,
                    "evidence": relation_evidence,
                    "temporal": {
                        "valid_from": None,
                        "valid_to": relation.get("retired_at"),
                        "recorded_at": relation.get("recorded_at"),
                    },
                    "truncated": False,
                }
            )
            relationship_count += 1
    for stack in _evidence_stacks(connection, str(version_id or "")):
        stack_evidence = [
            item
            for item in _bounded_evidence(
                connection,
                "object_evidence",
                "version_id",
                str(version_id or ""),
                role_column="evidence_role",
            )
            if item["source_revision_id"] == stack["revision_id"]
        ]
        stack_id = f"evidence-stack:{object_id}:{stack['revision_id']}"
        label = _label(stack.get("title"), stack["revision_id"])
        nodes[stack_id] = {
            "id": stack_id,
            "kind": "evidence_stack",
            "label": label,
            "state": "sourced",
            "confidence": float(stack.get("confidence") or 0.0),
            "weight": int(stack["evidence_count"]),
            "revision_id": stack["revision_id"],
            "source_id": stack["source_id"],
            "evidence": stack_evidence,
            "actions": (
                [stack_evidence[0]["action"]]
                if stack_evidence
                else [_source_action(stack["revision_id"], None)]
            ),
            "badges": [f"{stack['evidence_count']} evidence"],
            "aria_label": f"{stack['evidence_count']} evidence items from {label}",
        }
        edges.append(
            {
                "id": _stable_id("edge", stack_id, object_id, "evidence_for"),
                "source": stack_id,
                "target": object_id,
                "kind": "evidence_for",
                "polarity": "supportive",
                "directed": True,
                "confidence": float(stack.get("confidence") or 0.0),
                "evidence_count": int(stack["evidence_count"]),
            }
        )
    return _response(
        connection,
        library_root,
        focus={
            "kind": "object",
            "id": object_id,
            "label": center["label"],
            "state": "current",
            "version_id": version_id,
        },
        nodes=list(nodes.values()),
        edges=edges,
        rail={
            "mode": "relationships",
            "items": [
                {"kind": kind, "count": count}
                for kind, count in sorted(
                    Counter(edge["kind"] for edge in edges).items()
                )
            ],
        },
        metrics={
            "relationship_count": relationship_count,
            "evidence_source_count": sum(
                1 for item in nodes.values() if item["kind"] == "evidence_stack"
            ),
        },
        limit=limit,
    )


def _thinker(
    connection: sqlite3.Connection, thinker_id: str
) -> dict[str, Any] | None:
    if not _has_columns(connection, "thinkers", ("thinker_id",)):
        return None
    columns = _columns(connection, "thinkers")
    name_expr = "thinker_name" if "thinker_name" in columns else "thinker_id"
    return _row(
        connection.execute(
            f"""
            SELECT *, {name_expr} AS display_name
            FROM thinkers
            WHERE thinker_id = ?
            """,
            (thinker_id,),
        ).fetchone()
    )


def _position_rows(
    connection: sqlite3.Connection, thinker_id: str
) -> tuple[list[dict[str, Any]], str]:
    if _has_columns(
        connection,
        "thinker_position_assertions",
        ("position_assertion_id", "thinker_id", "object_version_id"),
    ):
        columns = _columns(connection, "thinker_position_assertions")
        select = [
            "p.position_assertion_id AS position_id",
            "p.thinker_id",
            "p.object_version_id AS version_id",
            "p.stance" if "stance" in columns else "'uses' AS stance",
            (
                "p.position_summary AS summary"
                if "position_summary" in columns
                else "'' AS summary"
            ),
            "p.confidence" if "confidence" in columns else "1.0 AS confidence",
            "p.observed_at" if "observed_at" in columns else "NULL AS observed_at",
            (
                "p.observed_at_precision"
                if "observed_at_precision" in columns
                else "'unknown' AS observed_at_precision"
            ),
            "p.valid_from" if "valid_from" in columns else "NULL AS valid_from",
            "p.valid_to" if "valid_to" in columns else "NULL AS valid_to",
            "p.recorded_at" if "recorded_at" in columns else "NULL AS recorded_at",
            "p.review_state" if "review_state" in columns else "'unreviewed' AS review_state",
            "v.object_id",
        ]
        rows = connection.execute(
            f"""
            SELECT {", ".join(select)}
            FROM thinker_position_assertions p
            JOIN object_versions v ON v.version_id = p.object_version_id
            WHERE p.thinker_id = ?
            ORDER BY p.observed_at IS NULL, p.observed_at, p.position_assertion_id
            """,
            (thinker_id,),
        ).fetchall()
        return [dict(row) for row in rows], "thinker_position_assertions"
    if _has_columns(
        connection,
        "thinker_positions",
        ("position_id", "thinker_id", "version_id"),
    ):
        columns = _columns(connection, "thinker_positions")
        rows = connection.execute(
            f"""
            SELECT p.position_id, p.thinker_id, p.version_id,
                   p.stance,
                   p.summary,
                   p.confidence,
                   NULL AS observed_at,
                   'unknown' AS observed_at_precision,
                   NULL AS valid_from,
                   NULL AS valid_to,
                   {"p.created_at" if "created_at" in columns else "NULL"} AS recorded_at,
                   'unreviewed' AS review_state,
                   v.object_id
            FROM thinker_positions p
            JOIN object_versions v ON v.version_id = p.version_id
            WHERE p.thinker_id = ?
            ORDER BY p.position_id
            """,
            (thinker_id,),
        ).fetchall()
        return [dict(row) for row in rows], "thinker_positions"
    return [], ""


def thinker_timeline(
    library_root: str | Path, thinker_id: str, *, limit: int | None = None
) -> dict[str, Any]:
    thinker_id = _safe_id(thinker_id, "thinker_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        thinker = _thinker(connection, thinker_id)
        if thinker is None:
            raise EvidenceGraphNotFound(f"unknown thinker: {thinker_id}")
        positions, position_table = _position_rows(connection, thinker_id)
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        threads: dict[str, int] = {}
        for position in positions:
            obj = _object_base(connection, position["object_id"]) or {
                "label": position["object_id"],
                "object_type": "knowledge_object",
            }
            thread = position["object_id"]
            threads.setdefault(thread, len(threads))
            observed_at = position.get("observed_at")
            nodes.append(
                {
                    "id": position["position_id"],
                    "kind": "thinker_position",
                    "label": _label(obj.get("label"), position["position_id"]),
                    "summary": _label(position.get("summary"), "", 140),
                    "state": position.get("review_state") or "unreviewed",
                    "stance": position.get("stance") or "uses",
                    "confidence": float(position.get("confidence") or 0.0),
                    "object_id": position["object_id"],
                    "thread": thread,
                    "thread_index": threads[thread],
                    "observed_at": observed_at,
                    "observed_at_precision": position.get("observed_at_precision")
                    or "unknown",
                    "recorded_at": position.get("recorded_at"),
                    "valid_from": position.get("valid_from"),
                    "valid_to": position.get("valid_to"),
                    "time_lane": "observed" if observed_at else "unknown",
                    "badges": [
                        position.get("stance") or "uses",
                        position.get("observed_at_precision") or "unknown",
                    ],
                    "aria_label": (
                        f"{obj.get('label')}: {position.get('stance') or 'uses'}, "
                        f"{observed_at or 'date unknown'}"
                    ),
                }
            )
        if _has_columns(
            connection,
            "thinker_position_relations",
            (
                "evolution_id",
                "earlier_position_assertion_id",
                "later_position_assertion_id",
                "relation_type",
            ),
        ):
            evolution_columns = _columns(connection, "thinker_position_relations")
            for row in connection.execute(
                """
                SELECT r.*
                FROM thinker_position_relations r
                JOIN thinker_position_assertions earlier
                  ON earlier.position_assertion_id =
                     r.earlier_position_assertion_id
                JOIN thinker_position_assertions later
                  ON later.position_assertion_id =
                     r.later_position_assertion_id
                WHERE earlier.thinker_id = ? AND later.thinker_id = ?
                ORDER BY evolution_id
                """,
                (thinker_id, thinker_id),
            ):
                evolution = dict(row)
                evidence_count = 0
                if _has_columns(
                    connection,
                    "thinker_position_relation_evidence",
                    ("evolution_id",),
                ):
                    evidence_count = connection.execute(
                        """
                        SELECT COUNT(*) AS count
                        FROM thinker_position_relation_evidence
                        WHERE evolution_id = ?
                        """,
                        (evolution["evolution_id"],),
                    ).fetchone()["count"]
                edges.append(
                    {
                        "id": evolution["evolution_id"],
                        "source": evolution["earlier_position_assertion_id"],
                        "target": evolution["later_position_assertion_id"],
                        "kind": evolution["relation_type"],
                        "polarity": (
                            "contradictory"
                            if evolution["relation_type"]
                            in {"reverses", "abandons", "apparently_conflicts"}
                            else "temporal"
                        ),
                        "directed": True,
                        "confidence": float(evolution.get("confidence") or 0.0)
                        if "confidence" in evolution_columns
                        else 1.0,
                        "evidence_count": evidence_count,
                    }
                )
        dates = [item["observed_at"] for item in nodes if item["observed_at"]]
        return _response(
            connection,
            library_root,
            focus={
                "kind": "thinker",
                "id": thinker_id,
                "label": _label(thinker.get("display_name"), thinker_id),
                "state": "observed" if dates else "dates_unknown",
            },
            nodes=nodes,
            edges=edges,
            rail={
                "mode": "timeline",
                "items": [
                    {
                        "position_id": item["id"],
                        "observed_at": item["observed_at"],
                        "recorded_at": item["recorded_at"],
                        "thread": item["thread"],
                    }
                    for item in nodes
                ],
            },
            metrics={
                "position_count": len(nodes),
                "evolution_count": len(edges),
                "concept_thread_count": len(threads),
                "dated_position_count": len(dates),
                "unknown_date_count": len(nodes) - len(dates),
                "position_table": position_table or None,
            },
            limit=node_limit,
        )


def _retrieval_from_database(
    connection: sqlite3.Connection, run_id: str
) -> dict[str, Any] | None:
    if not _has_columns(
        connection, "retrieval_runs", ("retrieval_run_id",)
    ):
        return None
    run = _row(
        connection.execute(
            "SELECT * FROM retrieval_runs WHERE retrieval_run_id = ?", (run_id,)
        ).fetchone()
    )
    if run is None:
        return None
    candidates = []
    if _has_columns(
        connection,
        "retrieval_candidates",
        ("retrieval_run_id", "object_version_id"),
    ):
        candidates = [
            dict(row)
            for row in connection.execute(
                """
                SELECT * FROM retrieval_candidates
                WHERE retrieval_run_id = ?
                ORDER BY selected DESC, final_rank, object_version_id
                """,
                (run_id,),
            )
        ]
    signals = []
    if _has_columns(
        connection,
        "retrieval_signals",
        ("retrieval_run_id", "object_version_id", "signal_type"),
    ):
        signals = [
            dict(row)
            for row in connection.execute(
                """
                SELECT * FROM retrieval_signals
                WHERE retrieval_run_id = ?
                ORDER BY object_version_id, signal_type
                """,
                (run_id,),
            )
        ]
    paths = []
    if _has_columns(
        connection,
        "retrieval_paths",
        ("retrieval_run_id", "object_version_id", "path_json"),
    ):
        paths = [
            {
                **dict(row),
                "path": _json_value(
                    row["path_json"],
                    [],
                    field="retrieval_paths.path_json",
                ),
            }
            for row in connection.execute(
                """
                SELECT * FROM retrieval_paths
                WHERE retrieval_run_id = ?
                ORDER BY object_version_id, contribution DESC
                """,
                (run_id,),
            )
        ]
    return {"run": run, "candidates": candidates, "signals": signals, "paths": paths}


def retrieval_focus(
    library_root: str | Path,
    run_id: str,
    *,
    limit: int | None = None,
    ephemeral_trace: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    run_id = _safe_id(run_id, "run_id")
    node_limit = _node_limit(limit)
    with connect_readonly(library_root) as connection:
        trace = dict(ephemeral_trace) if ephemeral_trace is not None else _retrieval_from_database(
            connection, run_id
        )
        if trace is None:
            raise EvidenceGraphNotFound(f"unknown retrieval run: {run_id}")
        return _retrieval_projection(
            connection, library_root, run_id, trace, node_limit
        )


def _graph_evidence_item(item: Mapping[str, Any]) -> dict[str, Any]:
    revision_id = str(
        item.get("source_revision_id") or item.get("revision_id") or ""
    )
    element_id = str(
        item.get("start_element_id") or item.get("element_id") or ""
    )
    excerpt = str(item.get("exact_excerpt") or "")
    excerpt_truncated = len(excerpt) > MAX_EXCERPT_CHARS
    if excerpt_truncated:
        excerpt = excerpt[: MAX_EXCERPT_CHARS - 1].rstrip() + "…"
    action = (
        _source_action(
            revision_id,
            element_id or None,
            start_char=item.get("start_char"),
            end_char=item.get("end_char"),
        )
        if revision_id
        else None
    )
    return {
        "evidence_id": item.get("evidence_id"),
        "role": item.get("evidence_role") or item.get("role") or "",
        "exact_excerpt": excerpt,
        "excerpt_truncated": excerpt_truncated,
        "confidence": _safe_float(
            item.get("confidence"),
            field="evidence.confidence",
        ),
        "anchor_id": item.get("anchor_id"),
        "source_id": item.get("source_id"),
        "source_revision_id": revision_id or None,
        "title": item.get("title") or "",
        "element_id": element_id or None,
        "start_element_id": item.get("start_element_id"),
        "end_element_id": item.get("end_element_id"),
        "start_char": item.get("start_char"),
        "end_char": item.get("end_char"),
        "portable_href": action["href"] if action else None,
        "action": action,
    }


def _normalize_graph_item(item: Mapping[str, Any]) -> dict[str, Any]:
    evidence_path = (
        dict(item.get("evidence_path") or {})
        if isinstance(item.get("evidence_path"), Mapping)
        else {}
    )
    raw_edges = evidence_path.get("edges")
    if not isinstance(raw_edges, list):
        raw_edges = []
    path_edges = [
        dict(edge)
        for edge in raw_edges
        if isinstance(edge, Mapping)
    ]
    directions = {
        str(edge.get("traversal_direction"))
        for edge in path_edges
        if edge.get("traversal_direction") in {"forward", "reverse"}
    }
    direction = (
        next(iter(directions))
        if len(directions) == 1
        else "both"
        if len(directions) > 1
        else item.get("direction")
    )
    result_kind = str(item.get("result_kind") or "")
    direct = bool(item.get("direct", result_kind == "direct"))
    derived = bool(item.get("derived", result_kind == "derived"))
    rule_candidates = [
        *(
            item.get("composition_rule_ids")
            if isinstance(item.get("composition_rule_ids"), list)
            else []
        ),
        *(
            evidence_path.get("derivation_rule_ids")
            if isinstance(evidence_path.get("derivation_rule_ids"), list)
            else []
        ),
        *([item["rule_id"]] if item.get("rule_id") else []),
    ]
    rule_ids = list(
        dict.fromkeys(
            rule
            for rule in rule_candidates
            if isinstance(rule, str) and rule
        )
    )
    raw_evidence = evidence_path.get("evidence")
    if not isinstance(raw_evidence, list):
        raw_evidence = []
    evidence = [
        _graph_evidence_item(entry)
        for entry in raw_evidence[:MAX_EVIDENCE_ITEMS]
        if isinstance(entry, Mapping)
    ]
    supporting_relationship_ids = item.get("supporting_relationship_ids")
    if not isinstance(supporting_relationship_ids, list):
        supporting_relationship_ids = []
    path_relationship_ids = item.get("path_relationship_ids")
    if not isinstance(path_relationship_ids, list):
        path_relationship_ids = []
    safe: dict[str, Any] = {
        key: item.get(key)
        for key in (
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
            "confidence",
            "path_length",
            "path_node_ids",
        )
        if key in item
    }
    safe.update(
        {
            "direction": direction,
            "directed": bool(item.get("source_id") and item.get("target_id")),
            "direct": direct,
            "derived": derived,
            "system_derived": bool(item.get("system_derived", derived)),
            "rule_id": item.get("rule_id"),
            "derivation_rule_ids": rule_ids,
            "supporting_relationship_ids": list(supporting_relationship_ids),
            "path_relationship_ids": list(path_relationship_ids),
            "evidence": evidence,
            "temporal": {
                "valid_from": item.get("valid_from"),
                "valid_to": item.get("valid_to"),
                "recorded_at": item.get("recorded_at"),
            },
            "truncated": bool(evidence_path.get("truncated")),
        }
    )
    return safe


def _graph_query_inspection(trace: Mapping[str, Any]) -> dict[str, Any] | None:
    graph_result = trace.get("graph_result")
    if not isinstance(graph_result, Mapping):
        return None
    operations: list[dict[str, Any]] = []
    for operation in graph_result.get("operation_results", ()):
        if not isinstance(operation, Mapping):
            continue
        operation_items = operation.get("items")
        if not isinstance(operation_items, list):
            operation_items = []
        raw_items = [
            item
            for item in operation_items
            if isinstance(item, Mapping)
        ]
        reported_count = operation.get("item_count")
        if (
            isinstance(reported_count, bool)
            or not isinstance(reported_count, int)
            or reported_count < 0
        ):
            reported_count = len(raw_items)
        operations.append(
            {
                "operation_id": operation.get("operation_id"),
                "operation": operation.get("operation"),
                "item_count": reported_count,
                "truncated": bool(operation.get("truncated")),
                "items": [
                    _normalize_graph_item(item) for item in raw_items[:MAX_NODE_LIMIT]
                ],
            }
        )
    final_items = [
        item
        for item in graph_result.get("final_result", ())
        if isinstance(item, Mapping)
    ]
    budgets = graph_result.get("budgets")
    if not isinstance(budgets, Mapping):
        budgets = {}
    diagnostics = graph_result.get("diagnostics")
    if not isinstance(diagnostics, list):
        diagnostics = []
    return {
        "status": graph_result.get("status"),
        "ontology_release_id": graph_result.get("ontology_release_id"),
        "operations": operations,
        "final_result": [
            _normalize_graph_item(item) for item in final_items[:MAX_NODE_LIMIT]
        ],
        "budgets": _bounded_public_value(budgets),
        "diagnostics": [
            _bounded_public_value(item)
            for item in diagnostics
            if isinstance(item, Mapping)
        ],
        "abstention": (
            _bounded_public_value(graph_result["abstention"])
            if isinstance(graph_result.get("abstention"), Mapping)
            else None
        ),
        "truncated": bool(
            len(final_items) > MAX_NODE_LIMIT
            or any(operation["truncated"] for operation in operations)
        ),
    }


def _retrieval_projection(
    connection: sqlite3.Connection,
    library_root: str | Path,
    run_id: str,
    trace: Mapping[str, Any],
    limit: int,
) -> dict[str, Any]:
    run = dict(trace.get("run") or {})
    candidates = [dict(item) for item in trace.get("candidates") or []]
    signals = [dict(item) for item in trace.get("signals") or []]
    paths = [dict(item) for item in trace.get("paths") or []]
    signals_by_version: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for signal in signals:
        signals_by_version[str(signal.get("object_version_id") or "")].append(signal)
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    selected_count = 0
    excluded_count = 0
    for candidate in candidates:
        selected = bool(candidate.get("selected"))
        if not selected:
            excluded_count += 1
            continue
        version_id = str(candidate.get("object_version_id") or "")
        version = connection.execute(
            "SELECT object_id FROM object_versions WHERE version_id = ?",
            (version_id,),
        ).fetchone() if _has_columns(
            connection, "object_versions", ("version_id", "object_id")
        ) else None
        object_id = version["object_id"] if version else version_id
        obj = _object_base(connection, object_id) if version else None
        label = _label((obj or {}).get("label"), object_id)
        signal_items = signals_by_version.get(version_id, [])
        nodes[object_id] = {
            "id": object_id,
            "kind": (obj or {}).get("object_type") or "knowledge_object",
            "label": label,
            "state": "selected",
            "confidence": float((obj or {}).get("confidence") or 0.0),
            "score": float(candidate.get("final_score") or 0.0),
            "rank": candidate.get("final_rank"),
            "version_id": version_id,
            "signals": [
                {
                    "type": item.get("signal_type"),
                    "rank": item.get("rank"),
                    "contribution": item.get("normalized_contribution"),
                }
                for item in signal_items
            ],
            "badges": [
                f"rank {candidate.get('final_rank')}",
                *[
                    str(item.get("signal_type"))
                    for item in signal_items[:3]
                    if item.get("signal_type")
                ],
            ],
            "aria_label": f"Retrieved rank {candidate.get('final_rank')}: {label}",
        }
        selected_count += 1
    for path_record in paths:
        version_id = str(path_record.get("object_version_id") or "")
        path = path_record.get("path")
        if path is None:
            path = _json_value(
                path_record.get("path_json"),
                [],
                field="retrieval_paths.path_json",
            )
        if not isinstance(path, list):
            continue
        normalized_path: list[str] = []
        for step in path:
            if isinstance(step, str):
                normalized_path.append(step)
            elif isinstance(step, Mapping):
                identifier = (
                    step.get("id")
                    or step.get("object_id")
                    or step.get("node_id")
                )
                if isinstance(identifier, str):
                    normalized_path.append(identifier)
        for index, identifier in enumerate(normalized_path):
            nodes.setdefault(
                identifier,
                {
                    "id": identifier,
                    "kind": "path_node",
                    "label": _label(identifier, "path"),
                    "state": "path",
                    "confidence": 0.0,
                    "badges": ["retrieval path"],
                    "aria_label": f"Retrieval path node {identifier}",
                },
            )
            if index:
                prior = normalized_path[index - 1]
                edges.append(
                    {
                        "id": _stable_id("edge", run_id, prior, identifier, index),
                        "source": prior,
                        "target": identifier,
                        "kind": "retrieval_path",
                        "polarity": "retrieval",
                        "directed": True,
                        "confidence": float(path_record.get("contribution") or 0.0),
                        "evidence_count": 0,
                    }
                )
    query_text = run.get("query_text") or run.get("query") or ""
    graph_query = _graph_query_inspection(trace)
    return _response(
        connection,
        library_root,
        focus={
            "kind": "retrieval",
            "id": run_id,
            "label": _label(query_text, "Retrieval trace"),
            "state": "complete" if run.get("completed_at") else "running",
        },
        nodes=list(nodes.values()),
        edges=edges,
        rail={
            "mode": "retrieval",
            "items": [
                {
                    "signal_type": signal_type,
                    "candidate_count": count,
                }
                for signal_type, count in sorted(
                    Counter(
                        str(item.get("signal_type") or "unknown")
                        for item in signals
                    ).items()
                )
            ],
        },
        metrics={
            "selected_count": selected_count,
            "excluded_count": excluded_count,
            "candidate_count": len(candidates),
            "signal_count": len(signals),
            "path_count": len(paths),
            "trace": {
                "run": run,
                "candidates": candidates,
                "signals": signals,
                "paths": paths,
            },
            "graph_query": graph_query,
        },
        limit=limit,
    )


def query_preview(
    library_root: str | Path,
    request: Mapping[str, Any],
    *,
    limit: int | None = None,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Run a bounded lexical preview without persisting a retrieval trace."""

    if not isinstance(request, Mapping):
        raise EvidenceGraphError("query request must be a JSON object")
    query = request.get("query")
    if not isinstance(query, str) or not query.strip():
        raise EvidenceGraphError("query must be a non-empty string")
    requested_limit = request.get("limit", limit or 10)
    result_limit = min(_node_limit(requested_limit), 20)
    graph_result = request.get("graph_result")
    if graph_result is not None:
        if not isinstance(graph_result, Mapping):
            raise EvidenceGraphError("graph_result must be a JSON object")
        if graph_result.get("contract_version") != "5.0":
            raise EvidenceGraphError("graph_result must use contract version 5.0")
        if not isinstance(graph_result.get("operation_results"), list) or not isinstance(
            graph_result.get("final_result"), list
        ):
            raise EvidenceGraphError(
                "graph_result operation_results and final_result must be arrays"
            )
    with connect_readonly(library_root) as connection:
        snapshot = library_snapshot(connection, library_root)
        terms = _tokens(query)
        candidates: list[dict[str, Any]] = []
        signals: list[dict[str, Any]] = []
        if _has_columns(
            connection,
            "knowledge_objects",
            ("object_id", "current_version_id"),
        ) and _has_columns(
            connection, "object_versions", ("version_id", "object_id")
        ):
            version_columns = _columns(connection, "object_versions")
            rows = connection.execute(
                """
                SELECT o.object_id, o.object_type, o.canonical_key,
                       v.*
                FROM knowledge_objects o
                JOIN object_versions v ON v.version_id = o.current_version_id
                ORDER BY o.object_id
                """
            ).fetchall()
            scored: list[tuple[float, float, str, str]] = []
            for row in rows:
                item = dict(row)
                searchable = " ".join(
                    str(item.get(field) or "")
                    for field in (
                        "canonical_key",
                        "title",
                        "principle",
                        "mechanism",
                        "applicability",
                        "contraindications",
                        "summary",
                    )
                    if field in item
                )
                haystack = set(_tokens(searchable))
                overlap = sum(1 for term in terms if term in haystack)
                if terms and overlap == 0:
                    continue
                score = overlap / max(len(terms), 1)
                confidence = (
                    float(item.get("confidence") or 0.0)
                    if "confidence" in version_columns
                    else 0.0
                )
                scored.append(
                    (score, confidence, item["object_id"], item["version_id"])
                )
            scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
            for rank, (score, _confidence, _object_id, version_id) in enumerate(
                scored, start=1
            ):
                selected = rank <= result_limit
                candidates.append(
                    {
                        "retrieval_run_id": "",
                        "object_version_id": version_id,
                        "final_rank": rank,
                        "final_score": score,
                        "selected": selected,
                        "exclusion_reason": None
                        if selected
                        else "outside_result_limit",
                    }
                )
                signals.append(
                    {
                        "retrieval_run_id": "",
                        "object_version_id": version_id,
                        "signal_type": "lexical_preview",
                        "raw_score": score,
                        "rank": rank,
                        "normalized_contribution": score,
                        "details_json": _canonical_json({"matched_terms": terms}),
                    }
                )
        run_id = _stable_id(
            "retrieval",
            query.strip(),
            snapshot["snapshot_sha256"],
            result_limit,
        )
        now = datetime.now(timezone.utc).isoformat()
        for collection in (candidates, signals):
            for item in collection:
                item["retrieval_run_id"] = run_id
        trace = {
            "run": {
                "retrieval_run_id": run_id,
                "query_text": query.strip(),
                "query_sha256": hashlib.sha256(
                    query.strip().encode("utf-8")
                ).hexdigest(),
                "scoring_config_version": "lexical-preview/1",
                "library_snapshot_sha256": snapshot["snapshot_sha256"],
                "started_at": now,
                "completed_at": now,
                "ephemeral": True,
            },
            "candidates": candidates,
            "signals": signals,
            "paths": [],
        }
        if graph_result is not None:
            trace["graph_result"] = dict(graph_result)
        projection = _retrieval_projection(
            connection, library_root, run_id, trace, result_limit
        )
        return run_id, trace, projection


def hybrid_query_projection(
    library_root: str | Path,
    request: Mapping[str, Any],
    *,
    limit: int | None = None,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Run the full hybrid retrieval pipeline and return an Evidence Graph projection.

    Bridges strategy_retrieval.retrieve (9-stage hybrid retrieval) into the
    projection format expected by the Evidence Graph frontend.  Uses a read-only
    connection to preserve the no-mutation contract.  Falls back to query_preview
    when the production pipeline is unavailable.
    """

    if not isinstance(request, Mapping):
        raise EvidenceGraphError("query request must be a JSON object")
    query = request.get("query")
    if not isinstance(query, str) or not query.strip():
        raise EvidenceGraphError("query must be a non-empty string")
    requested_limit = request.get("limit", limit or 10)
    result_limit = min(_node_limit(requested_limit), 20)

    try:
        from strategy_retrieval import retrieve
    except ImportError:
        return query_preview(library_root, request, limit=limit)

    try:
        with connect_readonly(library_root) as connection:
            # Resolve active ontology release for ontology-aware retrieval.
            ontology_release_id: str | None = None
            try:
                from strategy_ontology import active_release_id
                ontology_release_id = active_release_id(connection)
            except Exception:
                pass

            result = retrieve(
                connection,
                query.strip(),
                limit=min(int(result_limit), 20),
                candidate_limit=50,
                ontology_release_id=ontology_release_id,
                context={"trace_mode": "ephemeral"},
                persist_trace=False,
            )
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "hybrid_query_projection: retrieve() failed, falling back to "
            "lexical preview: %s: %s",
            type(exc).__name__,
            exc,
        )
        run_id, trace, payload = query_preview(library_root, request, limit=limit)
        trace["fallback"] = "lexical_preview"
        trace["fallback_reason"] = f"{type(exc).__name__}: {exc}"
        return run_id, trace, payload

    retrieval_trace = result.get("trace") or {}
    run_id = str(retrieval_trace.get("retrieval_run_id") or "")
    if not run_id:
        run_id = _stable_id("retrieval", query.strip(), "hybrid", result_limit)

    # Map the retrieve() trace format to _retrieval_projection's expected shape.
    mapped_candidates = [
        {
            "object_version_id": str(item.get("version_id") or ""),
            "final_rank": item.get("final_rank"),
            "final_score": item.get("final_score"),
            "selected": item.get("selected", False),
            "exclusion_reason": item.get("exclusion_reason"),
        }
        for item in retrieval_trace.get("candidates") or []
    ]
    mapped_signals = [
        {
            "object_version_id": str(item.get("version_id") or ""),
            "signal_type": item.get("signal_type"),
            "raw_score": item.get("raw_score"),
            "rank": item.get("rank"),
            "normalized_contribution": item.get("normalized_contribution"),
        }
        for item in retrieval_trace.get("signals") or []
    ]
    mapped_paths = list(retrieval_trace.get("paths") or [])

    projection_trace: dict[str, Any] = {
        "run": {
            "retrieval_run_id": run_id,
            "query_text": query.strip(),
            "query_sha256": hashlib.sha256(
                query.strip().encode("utf-8")
            ).hexdigest(),
            "scoring_config_version": "hybrid-retrieval/1",
            "library_snapshot_sha256": str(
                retrieval_trace.get("library_snapshot_sha256") or ""
            ),
            "started_at": str(retrieval_trace.get("started_at") or ""),
            "completed_at": str(retrieval_trace.get("completed_at") or ""),
            "ephemeral": True,
        },
        "candidates": mapped_candidates,
        "signals": mapped_signals,
        "paths": mapped_paths,
    }
    graph_result = result.get("graph_result")
    if graph_result is not None:
        projection_trace["graph_result"] = graph_result
    # Preserve client-supplied graph_result (same contract as query_preview).
    request_graph_result = request.get("graph_result")
    if request_graph_result is not None and isinstance(request_graph_result, Mapping):
        projection_trace["graph_result"] = dict(request_graph_result)

    with connect_readonly(library_root) as connection:
        projection = _retrieval_projection(
            connection, library_root, run_id, projection_trace, result_limit
        )
    return run_id, projection_trace, projection


def node_inspector(
    library_root: str | Path, node_id: str
) -> dict[str, Any]:
    node_id = _safe_id(node_id, "node_id")
    with connect_readonly(library_root) as connection:
        result = _node_inspector(connection, node_id)
        if result is None:
            raise EvidenceGraphNotFound(f"unknown node: {node_id}")
        return {
            "contract_version": CONTRACT_VERSION,
            "library_snapshot": library_snapshot(connection, library_root),
            "node": result,
        }


def _node_inspector(
    connection: sqlite3.Connection, node_id: str
) -> dict[str, Any] | None:
    if node_id.startswith("evidence-stack:"):
        parts = node_id.split(":", 2)
        if len(parts) == 3:
            object_id, revision_id = parts[1], parts[2]
            obj = _object_base(connection, object_id)
            version_id = str((obj or {}).get("current_version_id") or "")
            evidence = [
                item
                for item in _bounded_evidence(
                    connection,
                    "object_evidence",
                    "version_id",
                    version_id,
                    role_column="evidence_role",
                )
                if item["source_revision_id"] == revision_id
            ]
            return {
                "id": node_id,
                "kind": "evidence_stack",
                "details": {
                    "object_id": object_id,
                    "revision_id": revision_id,
                    "summary": "Evidence grouped by immutable source revision.",
                },
                "evidence": evidence,
                "actions": (
                    [evidence[0]["action"]]
                    if evidence
                    else [_source_action(revision_id, None)]
                ),
            }
    if _has_columns(
        connection, "sources", ("source_id", "current_revision_id")
    ):
        source = _row(
            connection.execute(
                "SELECT source_id, current_revision_id FROM sources WHERE source_id = ?",
                (node_id,),
            ).fetchone()
        )
        if source is not None:
            revision = _row(
                connection.execute(
                    """
                    SELECT revision_id, title, creator, source_kind, locator,
                           published_at, source_event_at, canonical_format,
                           document_sha256, text_sha256, revision_sha256,
                           converter_kind, converter_version, serializer_version,
                           parser_version, created_at
                    FROM source_revisions WHERE revision_id = ?
                    """,
                    (source["current_revision_id"],),
                ).fetchone()
            ) or {}
            action = _source_action(source["current_revision_id"], None)
            return {
                "id": node_id,
                "kind": "source",
                "details": {**source, **revision},
                "evidence": [],
                "actions": [action],
            }
    if _has_columns(connection, "source_revisions", ("revision_id",)):
        revision = _row(
            connection.execute(
                """
                SELECT revision_id, source_id, revision_number, title, creator,
                       source_kind, locator, published_at, source_event_at,
                       canonical_format, document_sha256, text_sha256,
                       revision_sha256, converter_kind, converter_version,
                       serializer_version, parser_version, created_at
                FROM source_revisions WHERE revision_id = ?
                """,
                (node_id,),
            ).fetchone()
        )
        if revision is not None:
            return {
                "id": node_id,
                "kind": "revision",
                "details": revision,
                "evidence": [],
                "actions": [_source_action(node_id, None)],
            }
    if _has_columns(
        connection,
        "structural_nodes",
        ("node_id", "source_revision_id", "element_id"),
    ):
        structural = _row(
            connection.execute(
                """
                SELECT node_id, source_revision_id, parent_node_id, node_kind,
                       tag_name, element_id, dom_path, title, reading_order,
                       start_char, end_char
                FROM structural_nodes WHERE node_id = ?
                """,
                (node_id,),
            ).fetchone()
        )
        if structural is not None:
            return {
                "id": node_id,
                "kind": "structural_node",
                "details": structural,
                "evidence": [],
                "actions": [
                    _source_action(
                        structural["source_revision_id"],
                        structural["element_id"],
                        start_char=structural["start_char"],
                        end_char=structural["end_char"],
                    )
                ],
            }
    obj = _object_base(connection, node_id)
    if obj is not None:
        version_id = str(obj.get("current_version_id") or "")
        details = {
            key: value
            for key, value in obj.items()
            if key not in {"version", "attributes_json"}
        }
        evidence = _bounded_evidence(
            connection,
            "object_evidence",
            "version_id",
            version_id,
            role_column="evidence_role",
        )
        return {
            "id": node_id,
            "kind": "knowledge_object",
            "details": details,
            "evidence": evidence,
            "actions": [item["action"] for item in evidence[:1]],
        }
    if _has_columns(connection, "object_versions", ("version_id",)):
        version = _row(
            connection.execute(
                """
                SELECT version_id, object_id, version_number, claim_type, title,
                       principle, mechanism, applicability, contraindications,
                       summary, confidence, material_sha256, recorded_at,
                       retired_at, supersedes_version_id
                FROM object_versions WHERE version_id = ?
                """,
                (node_id,),
            ).fetchone()
        )
        if version is not None:
            evidence = _bounded_evidence(
                connection,
                "object_evidence",
                "version_id",
                node_id,
                role_column="evidence_role",
            )
            return {
                "id": node_id,
                "kind": "object_version",
                "details": version,
                "evidence": evidence,
                "actions": [item["action"] for item in evidence[:1]],
            }
    evidence_lookups = (
        (
            "thinker_position_assertions",
            "position_assertion_id",
            "thinker_position",
            "thinker_position_evidence",
            "position_assertion_id",
            "support_type",
        ),
        (
            "thinker_position_relations",
            "evolution_id",
            "thinker_evolution",
            "thinker_position_relation_evidence",
            "evolution_id",
            "support_type",
        ),
    )
    for (
        table,
        id_column,
        kind,
        evidence_table,
        evidence_owner,
        evidence_role,
    ) in evidence_lookups:
        if not _has_columns(connection, table, (id_column,)):
            continue
        item = _row(
            connection.execute(
                f"SELECT * FROM {table} WHERE {id_column} = ?", (node_id,)
            ).fetchone()
        )
        if item is not None:
            item.pop("context_qualifiers_json", None)
            evidence = _bounded_evidence(
                connection,
                evidence_table,
                evidence_owner,
                node_id,
                role_column=evidence_role,
            )
            return {
                "id": node_id,
                "kind": kind,
                "details": item,
                "evidence": evidence,
                "actions": [entry["action"] for entry in evidence[:1]],
            }
    lookups = (
        ("thinkers", "thinker_id", "thinker"),
        ("retrieval_runs", "retrieval_run_id", "retrieval_run"),
    )
    for table, id_column, kind in lookups:
        if not _has_columns(connection, table, (id_column,)):
            continue
        item = _row(
            connection.execute(
                f"SELECT * FROM {table} WHERE {id_column} = ?", (node_id,)
            ).fetchone()
        )
        if item is not None:
            item.pop("context_json", None)
            return {
                "id": node_id,
                "kind": kind,
                "details": item,
                "evidence": [],
                "actions": [],
            }
    return None


def compare_nodes(
    library_root: str | Path, left_id: str, right_id: str
) -> dict[str, Any]:
    left_id = _safe_id(left_id, "left")
    right_id = _safe_id(right_id, "right")
    with connect_readonly(library_root) as connection:
        left = _node_inspector(connection, left_id)
        right = _node_inspector(connection, right_id)
        if left is None or right is None:
            missing = left_id if left is None else right_id
            raise EvidenceGraphNotFound(f"unknown node: {missing}")
        return {
            "contract_version": CONTRACT_VERSION,
            "library_snapshot": library_snapshot(connection, library_root),
            "comparison": {"left": left, "right": right},
        }


def focus_projection(
    library_root: str | Path,
    kind: str = "library",
    identifier: str | None = None,
    *,
    limit: int | None = None,
    ephemeral_trace: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_kind = (kind or "library").strip().lower()
    if normalized_kind == "library":
        return library_overview(library_root, limit=limit)
    if identifier is None:
        raise EvidenceGraphError(f"{normalized_kind} focus requires id")
    if normalized_kind in {"source", "revision"}:
        return source_coverage(library_root, identifier, limit=limit)
    if normalized_kind in {"object", "knowledge_object"}:
        return object_focus(library_root, identifier, limit=limit)
    if normalized_kind == "thinker":
        return thinker_timeline(library_root, identifier, limit=limit)
    if normalized_kind in {"retrieval", "trace"}:
        return retrieval_focus(
            library_root,
            identifier,
            limit=limit,
            ephemeral_trace=ephemeral_trace,
        )
    raise EvidenceGraphError(f"unsupported focus kind: {normalized_kind}")
