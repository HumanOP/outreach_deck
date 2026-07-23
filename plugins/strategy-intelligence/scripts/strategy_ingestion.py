"""Deterministic ingestion ledger, bounded work units, and leasing."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

from semantic_html import is_safe_url


PIPELINE_VERSION = "5.0"
DEFAULT_MAX_UNIT_CHARS = 16_000
TERMINAL_SUCCESS_ASSESSMENTS = {
    "objects_found",
    "no_relevant_object",
    "skipped_by_policy",
}
ASSESSMENT_STATUSES = TERMINAL_SUCCESS_ASSESSMENTS | {"ambiguous", "failed"}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    payload = "\0".join(str(part) for part in parts)
    return f"{prefix}_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:length]}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _utcnow()).isoformat()


def deterministic_structure_sha256(
    connection: sqlite3.Connection,
    source_revision_id: str,
) -> str:
    """Hash the complete ordered DOM structure and exact anchor projection."""

    nodes = [
        dict(row)
        for row in connection.execute(
            """
            SELECT node_id, parent_node_id, node_kind, tag_name, element_id,
                   dom_path, title, reading_order, start_char, end_char
            FROM structural_nodes
            WHERE source_revision_id = ?
            ORDER BY reading_order, node_id
            """,
            (source_revision_id,),
        )
    ]
    anchors = [
        dict(row)
        for row in connection.execute(
            """
            SELECT anchor_id, structural_node_id, anchor_kind, exact_text,
                   start_char, end_char, start_element_id, end_element_id,
                   start_element_offset, end_element_offset, speaker,
                   timestamp_start, timestamp_end
            FROM anchors
            WHERE source_revision_id = ?
            ORDER BY start_char, end_char, anchor_id
            """,
            (source_revision_id,),
        )
    ]
    if not nodes or not anchors:
        raise ValueError(
            f"revision has incomplete DOM structure: {source_revision_id}"
        )
    return hashlib.sha256(
        _canonical_json({"nodes": nodes, "anchors": anchors}).encode("utf-8")
    ).hexdigest()


def _processing_boundaries(
    connection: sqlite3.Connection,
    source_revision_id: str,
) -> list[tuple[sqlite3.Row, list[sqlite3.Row]]]:
    nodes = connection.execute(
        """
        SELECT * FROM structural_nodes
        WHERE source_revision_id = ?
        ORDER BY reading_order, node_id
        """,
        (source_revision_id,),
    ).fetchall()
    candidates = {
        row["node_id"]: row
        for row in nodes
        if row["node_kind"] in {"document", "section", "aside"}
    }
    if not candidates:
        return []
    parent_by_id = {
        row["node_id"]: row["parent_node_id"]
        for row in nodes
    }
    anchors = connection.execute(
        """
        SELECT * FROM anchors
        WHERE source_revision_id = ?
        ORDER BY start_char, end_char, anchor_id
        """,
        (source_revision_id,),
    ).fetchall()
    boundaries: list[tuple[sqlite3.Row, list[sqlite3.Row]]] = []
    for anchor in anchors:
        node_id: str | None = anchor["structural_node_id"]
        while node_id is not None and node_id not in candidates:
            node_id = parent_by_id.get(node_id)
        if node_id is None:
            raise ValueError(
                "evidence anchor has no document/section/aside boundary: "
                f"{anchor['anchor_id']}"
            )
        if boundaries and boundaries[-1][0]["node_id"] == node_id:
            boundaries[-1][1].append(anchor)
        else:
            boundaries.append((candidates[node_id], [anchor]))
    return boundaries


def _anchor_chunks(
    anchors: list[sqlite3.Row],
    *,
    max_unit_chars: int,
) -> list[list[sqlite3.Row]]:
    chunks: list[list[sqlite3.Row]] = []
    current: list[sqlite3.Row] = []
    current_chars = 0
    for anchor in anchors:
        length = len(anchor["exact_text"])
        if length > max_unit_chars:
            raise ValueError(
                "one evidence anchor exceeds max_unit_chars: "
                f"{anchor['anchor_id']} ({length} > {max_unit_chars})"
            )
        added = length + (2 if current else 0)
        if current and current_chars + added > max_unit_chars:
            chunks.append(current)
            current = []
            current_chars = 0
            added = length
        current.append(anchor)
        current_chars += added
    if current:
        chunks.append(current)
    return chunks


def schedule_ingestion_run(
    connection: sqlite3.Connection,
    revision_id: str,
    *,
    pipeline_version: str = PIPELINE_VERSION,
    configuration: dict[str, Any] | None = None,
    prompt_version: str = "none",
    started_at: str | None = None,
) -> dict[str, Any]:
    """Create or return a deterministic one-revision processing schedule."""

    if pipeline_version != PIPELINE_VERSION:
        raise ValueError(f"pipeline_version must be {PIPELINE_VERSION}")
    if not isinstance(prompt_version, str) or not prompt_version.strip():
        raise ValueError("prompt_version must be a non-empty string")
    prompt_version = prompt_version.strip()
    configuration = dict(configuration or {})
    max_unit_chars = int(
        configuration.get("max_unit_chars", DEFAULT_MAX_UNIT_CHARS)
    )
    if not 1_000 <= max_unit_chars <= 100_000:
        raise ValueError("max_unit_chars must be between 1000 and 100000")
    configuration["max_unit_chars"] = max_unit_chars
    configuration_sha256 = hashlib.sha256(
        _canonical_json(configuration).encode("utf-8")
    ).hexdigest()
    revision = connection.execute(
        """
        SELECT document_sha256, text_sha256, converter_version,
               parser_version, revision_sha256
        FROM source_revisions WHERE revision_id = ?
        """,
        (revision_id,),
    ).fetchone()
    if revision is None:
        raise ValueError(f"unknown revision_id: {revision_id}")
    run_id = _stable_id(
        "run",
        revision_id,
        pipeline_version,
        prompt_version,
        configuration_sha256,
    )
    existing = connection.execute(
        "SELECT 1 FROM ingestion_runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if existing is not None:
        return ingestion_run_status(connection, run_id)

    structure_sha256 = deterministic_structure_sha256(connection, revision_id)
    boundaries = _processing_boundaries(connection, revision_id)
    if not boundaries:
        raise ValueError(f"revision has no processing boundaries: {revision_id}")

    connection.execute(
        """
        INSERT INTO ingestion_runs(
            run_id, revision_id, pipeline_version, prompt_version,
            configuration_sha256, started_at, status
        ) VALUES (?, ?, ?, ?, ?, ?, 'queued')
        """,
        (
            run_id,
            revision_id,
            pipeline_version,
            prompt_version,
            configuration_sha256,
            started_at or _iso(),
        ),
    )
    ordinal = 0
    for node, anchors in boundaries:
        for chunk in _anchor_chunks(
            anchors,
            max_unit_chars=max_unit_chars,
        ):
            cache_key = hashlib.sha256(
                "\0".join(
                    (
                        revision["document_sha256"],
                        revision["text_sha256"],
                        structure_sha256,
                        revision["converter_version"],
                        revision["parser_version"],
                        node["node_id"],
                        chunk[0]["anchor_id"],
                        chunk[-1]["anchor_id"],
                        pipeline_version,
                        prompt_version,
                        configuration_sha256,
                    )
                ).encode("utf-8")
            ).hexdigest()
            unit_id = _stable_id(
                "unit",
                run_id,
                node["node_id"],
                chunk[0]["anchor_id"],
                chunk[-1]["anchor_id"],
            )
            connection.execute(
                """
                INSERT INTO processing_units(
                    unit_id, run_id, structural_node_id, start_anchor_id,
                    end_anchor_id, ordinal, cache_key, state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    unit_id,
                    run_id,
                    node["node_id"],
                    chunk[0]["anchor_id"],
                    chunk[-1]["anchor_id"],
                    ordinal,
                    cache_key,
                ),
            )
            ordinal += 1
    return ingestion_run_status(connection, run_id)


class _LinkAnnotationParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.owner_stack: list[str] = [""]
        self.tag_stack: list[str] = []
        self.active_links: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag = tag.lower()
        attributes = {name.lower(): value or "" for name, value in attrs}
        owner = attributes.get("id") or self.owner_stack[-1]
        if tag == "a":
            href = attributes.get("href", "")
            self.active_links.append(
                {
                    "source_element_id": self.owner_stack[-1] or owner,
                    "href": href,
                    "text_parts": [],
                }
            )
        if tag not in {"meta", "img", "hr", "br"}:
            self.tag_stack.append(tag)
            self.owner_stack.append(owner)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "a" and self.active_links:
            link = self.active_links.pop()
            href = link["href"]
            if is_safe_url(href, attribute="href"):
                self.links.append(
                    {
                        "source_element_id": link["source_element_id"],
                        "href": href,
                        "target_element_id": (
                            href[1:] if href.startswith("#") else None
                        ),
                        "text": " ".join(
                            "".join(link["text_parts"]).split()
                        ),
                    }
                )
        if self.tag_stack and self.tag_stack[-1] == tag:
            self.tag_stack.pop()
            self.owner_stack.pop()

    def handle_data(self, data: str) -> None:
        if self.active_links:
            self.active_links[-1]["text_parts"].append(data)


def processing_unit_payload(
    connection: sqlite3.Connection,
    unit: str | Mapping[str, Any],
    *,
    max_chars: int = DEFAULT_MAX_UNIT_CHARS,
) -> dict[str, Any]:
    """Return one bounded readable unit without canonical HTML."""

    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    unit_id = unit if isinstance(unit, str) else str(unit["unit_id"])
    unit_row = connection.execute(
        "SELECT * FROM processing_units WHERE unit_id = ?",
        (unit_id,),
    ).fetchone()
    if unit_row is None:
        raise ValueError(f"unknown unit_id: {unit_id}")
    node = connection.execute(
        "SELECT * FROM structural_nodes WHERE node_id = ?",
        (unit_row["structural_node_id"],),
    ).fetchone()
    if node is None:
        raise ValueError(f"processing unit has no structural node: {unit_id}")
    endpoint_rows = connection.execute(
        """
        SELECT * FROM anchors
        WHERE anchor_id IN (?, ?)
        ORDER BY start_char, end_char, anchor_id
        """,
        (unit_row["start_anchor_id"], unit_row["end_anchor_id"]),
    ).fetchall()
    if not endpoint_rows:
        raise ValueError(f"processing unit has no anchor endpoints: {unit_id}")
    start_char = endpoint_rows[0]["start_char"]
    end_char = endpoint_rows[-1]["end_char"]
    anchors = [
        dict(row)
        for row in connection.execute(
            """
            SELECT anchor_id, anchor_kind, exact_text, start_char, end_char,
                   start_element_id, end_element_id, start_element_offset,
                   end_element_offset, speaker, timestamp_start, timestamp_end
            FROM anchors
            WHERE source_revision_id = ?
              AND start_char >= ? AND end_char <= ?
            ORDER BY start_char, end_char, anchor_id
            """,
            (node["source_revision_id"], start_char, end_char),
        )
    ]
    readable_chars = sum(len(anchor["exact_text"]) for anchor in anchors)
    readable_chars += max(0, len(anchors) - 1) * 2
    if readable_chars > max_chars:
        raise ValueError(
            f"processing unit exceeds max_chars: {readable_chars} > {max_chars}"
        )

    ancestors: list[dict[str, Any]] = []
    parent_id = node["parent_node_id"]
    while parent_id:
        parent = connection.execute(
            "SELECT * FROM structural_nodes WHERE node_id = ?",
            (parent_id,),
        ).fetchone()
        if parent is None:
            raise ValueError(f"broken structural parent chain at {parent_id}")
        if parent["title"]:
            ancestors.append(
                {
                    "node_id": parent["node_id"],
                    "node_kind": parent["node_kind"],
                    "element_id": parent["element_id"],
                    "title": parent["title"],
                }
            )
        parent_id = parent["parent_node_id"]
    heading_path = list(reversed(ancestors))
    if node["title"]:
        heading_path.append(
            {
                "node_id": node["node_id"],
                "node_kind": node["node_kind"],
                "element_id": node["element_id"],
                "title": node["title"],
            }
        )

    revision = connection.execute(
        """
        SELECT revision_id, source_id, revision_number, title, creator,
               source_kind, locator, published_at, source_event_at,
               canonical_format, document_sha256, text_sha256,
               converter_kind, converter_version, serializer_version,
               parser_version, source_metadata_json, canonical_document
        FROM source_revisions WHERE revision_id = ?
        """,
        (node["source_revision_id"],),
    ).fetchone()
    if revision is None:
        raise ValueError(f"unknown source revision: {node['source_revision_id']}")
    link_parser = _LinkAnnotationParser()
    link_parser.feed(revision["canonical_document"])
    link_parser.close()
    element_ids = {
        element_id
        for anchor in anchors
        for element_id in (
            anchor["start_element_id"],
            anchor["end_element_id"],
        )
    }
    links = [
        link
        for link in link_parser.links
        if link["source_element_id"] in element_ids
    ]
    source = {
        key: revision[key]
        for key in (
            "revision_id",
            "source_id",
            "revision_number",
            "title",
            "creator",
            "source_kind",
            "locator",
            "published_at",
            "source_event_at",
            "canonical_format",
            "document_sha256",
            "text_sha256",
            "converter_kind",
            "converter_version",
            "serializer_version",
            "parser_version",
        )
    }
    source["metadata"] = json.loads(revision["source_metadata_json"])
    return {
        **dict(unit_row),
        "source": source,
        "structural_node": {
            key: node[key]
            for key in (
                "node_id",
                "node_kind",
                "tag_name",
                "element_id",
                "dom_path",
                "title",
                "reading_order",
                "start_char",
                "end_char",
            )
        },
        "heading_path": heading_path,
        "anchors": anchors,
        "links": links,
        "readable_char_count": readable_chars,
    }


def _expire_leases(
    connection: sqlite3.Connection, run_id: str, *, now: str
) -> int:
    cursor = connection.execute(
        """
        UPDATE processing_units
        SET state = 'pending', lease_owner = NULL, lease_expires_at = NULL,
            last_error = CASE
                WHEN last_error = '' THEN 'lease expired'
                ELSE last_error
            END
        WHERE run_id = ? AND state = 'leased'
          AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?
        """,
        (run_id, now),
    )
    return cursor.rowcount


def lease_next_processing_unit(
    connection: sqlite3.Connection,
    run_id: str,
    *,
    lease_owner: str,
    lease_seconds: int = 300,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Conditionally lease the next pending unit in reading order."""

    if not lease_owner.strip():
        raise ValueError("lease_owner must be non-empty")
    if lease_seconds < 1:
        raise ValueError("lease_seconds must be positive")
    instant = now or _utcnow()
    now_text = _iso(instant)
    expires_at = _iso(instant + timedelta(seconds=lease_seconds))
    _expire_leases(connection, run_id, now=now_text)
    row = connection.execute(
        """
        SELECT unit_id FROM processing_units
        WHERE run_id = ? AND state = 'pending'
        ORDER BY ordinal LIMIT 1
        """,
        (run_id,),
    ).fetchone()
    if row is None:
        _refresh_run_state(connection, run_id)
        return None
    cursor = connection.execute(
        """
        UPDATE processing_units
        SET state = 'leased', attempt_count = attempt_count + 1,
            lease_owner = ?, lease_expires_at = ?, last_error = ''
        WHERE unit_id = ? AND state = 'pending'
        """,
        (lease_owner, expires_at, row["unit_id"]),
    )
    if cursor.rowcount != 1:
        return lease_next_processing_unit(
            connection,
            run_id,
            lease_owner=lease_owner,
            lease_seconds=lease_seconds,
            now=instant,
        )
    connection.execute(
        "UPDATE ingestion_runs SET status = 'running', error_summary = '' "
        "WHERE run_id = ? AND status <> 'completed'",
        (run_id,),
    )
    leased = connection.execute(
        "SELECT * FROM processing_units WHERE unit_id = ?", (row["unit_id"],)
    ).fetchone()
    return dict(leased)


def complete_processing_unit(
    connection: sqlite3.Connection,
    unit_id: str,
    *,
    assessment_status: str,
    proposal_count: int = 0,
    assessment_summary: str = "",
    reviewer_state: str = "unreviewed",
    assessed_at: str | None = None,
) -> dict[str, Any]:
    """Commit a terminal successful assessment for one leased unit."""

    if assessment_status not in TERMINAL_SUCCESS_ASSESSMENTS:
        raise ValueError(
            "successful processing requires objects_found, "
            "no_relevant_object, or skipped_by_policy"
        )
    if proposal_count < 0:
        raise ValueError("proposal_count must be non-negative")
    if assessment_status == "objects_found" and proposal_count < 1:
        raise ValueError("objects_found requires at least one proposal")
    if reviewer_state not in {"unreviewed", "accepted", "disputed"}:
        raise ValueError("invalid reviewer_state")
    unit = connection.execute(
        "SELECT * FROM processing_units WHERE unit_id = ?", (unit_id,)
    ).fetchone()
    if unit is None:
        raise ValueError(f"unknown unit_id: {unit_id}")
    if unit["state"] not in {"leased", "completed"}:
        raise ValueError("only a leased unit can be completed")
    assessment_id = _stable_id(
        "asm", unit["run_id"], unit["structural_node_id"]
    )
    connection.execute(
        """
        INSERT INTO section_assessments(
            assessment_id, run_id, structural_node_id, status,
            proposal_count, assessment_summary, assessed_at, reviewer_state
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(run_id, structural_node_id) DO UPDATE SET
            status = excluded.status,
            proposal_count = excluded.proposal_count,
            assessment_summary = excluded.assessment_summary,
            assessed_at = excluded.assessed_at,
            reviewer_state = excluded.reviewer_state
        """,
        (
            assessment_id,
            unit["run_id"],
            unit["structural_node_id"],
            assessment_status,
            proposal_count,
            assessment_summary,
            assessed_at or _iso(),
            reviewer_state,
        ),
    )
    connection.execute(
        """
        UPDATE processing_units
        SET state = 'completed', lease_owner = NULL, lease_expires_at = NULL,
            last_error = ''
        WHERE unit_id = ?
        """,
        (unit_id,),
    )
    _refresh_run_state(connection, unit["run_id"])
    return ingestion_run_status(connection, unit["run_id"])


def fail_processing_unit(
    connection: sqlite3.Connection,
    unit_id: str,
    *,
    error: str,
    ambiguous: bool = False,
    assessed_at: str | None = None,
) -> dict[str, Any]:
    """Record a failed or ambiguous unit without losing retry state."""

    if not error.strip():
        raise ValueError("error must be non-empty")
    unit = connection.execute(
        "SELECT * FROM processing_units WHERE unit_id = ?", (unit_id,)
    ).fetchone()
    if unit is None:
        raise ValueError(f"unknown unit_id: {unit_id}")
    state = "ambiguous" if ambiguous else "failed"
    connection.execute(
        """
        UPDATE processing_units
        SET state = ?, last_error = ?, lease_owner = NULL,
            lease_expires_at = NULL
        WHERE unit_id = ?
        """,
        (state, error.strip(), unit_id),
    )
    assessment_id = _stable_id(
        "asm", unit["run_id"], unit["structural_node_id"]
    )
    connection.execute(
        """
        INSERT INTO section_assessments(
            assessment_id, run_id, structural_node_id, status,
            proposal_count, assessment_summary, assessed_at, reviewer_state
        ) VALUES (?, ?, ?, ?, 0, ?, ?, 'unreviewed')
        ON CONFLICT(run_id, structural_node_id) DO UPDATE SET
            status = excluded.status,
            proposal_count = 0,
            assessment_summary = excluded.assessment_summary,
            assessed_at = excluded.assessed_at,
            reviewer_state = 'unreviewed'
        """,
        (
            assessment_id,
            unit["run_id"],
            unit["structural_node_id"],
            state,
            error.strip(),
            assessed_at or _iso(),
        ),
    )
    _refresh_run_state(connection, unit["run_id"])
    return ingestion_run_status(connection, unit["run_id"])


def resume_ingestion_run(
    connection: sqlite3.Connection,
    run_id: str,
    *,
    include_ambiguous: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reset retryable units while preserving attempt counters and audit rows."""

    if connection.execute(
        "SELECT 1 FROM ingestion_runs WHERE run_id = ?", (run_id,)
    ).fetchone() is None:
        raise ValueError(f"unknown run_id: {run_id}")
    _expire_leases(connection, run_id, now=_iso(now or _utcnow()))
    states = ["failed"]
    if include_ambiguous:
        states.append("ambiguous")
    placeholders = ",".join("?" for _ in states)
    retry_units = connection.execute(
        f"""
        SELECT unit_id, structural_node_id FROM processing_units
        WHERE run_id = ? AND state IN ({placeholders})
        """,
        (run_id, *states),
    ).fetchall()
    for unit in retry_units:
        connection.execute(
            """
            UPDATE processing_units
            SET state = 'pending', lease_owner = NULL, lease_expires_at = NULL
            WHERE unit_id = ?
            """,
            (unit["unit_id"],),
        )
        connection.execute(
            """
            DELETE FROM section_assessments
            WHERE run_id = ? AND structural_node_id = ?
            """,
            (run_id, unit["structural_node_id"]),
        )
    connection.execute(
        """
        UPDATE ingestion_runs
        SET status = 'queued', completed_at = NULL, error_summary = ''
        WHERE run_id = ?
        """,
        (run_id,),
    )
    return ingestion_run_status(connection, run_id)


def record_processing_cache(
    connection: sqlite3.Connection,
    *,
    cache_key: str,
    revision_sha256: str,
    structural_node_sha256: str,
    pipeline_version: str,
    prompt_version: str,
    proposal_batch_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO processing_cache(
            cache_key, revision_sha256, structural_node_sha256,
            pipeline_version, prompt_version, proposal_batch_id
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(cache_key) DO UPDATE SET
            proposal_batch_id = COALESCE(
                excluded.proposal_batch_id, processing_cache.proposal_batch_id
            )
        """,
        (
            cache_key,
            revision_sha256,
            structural_node_sha256,
            pipeline_version,
            prompt_version,
            proposal_batch_id,
        ),
    )


def _unapplied_accepted_proposals(
    connection: sqlite3.Connection, run_id: str
) -> int:
    return connection.execute(
        """
        SELECT COUNT(*)
        FROM proposal_items item
        JOIN proposal_batches batch
          ON batch.proposal_batch_id = item.proposal_batch_id
        JOIN processing_units unit
          ON unit.unit_id = batch.processing_unit_id
        WHERE unit.run_id = ? AND item.state = 'accepted'
          AND item.applied_at IS NULL
        """,
        (run_id,),
    ).fetchone()[0]


def _refresh_run_state(connection: sqlite3.Connection, run_id: str) -> str:
    rows = connection.execute(
        "SELECT state, COUNT(*) AS count FROM processing_units "
        "WHERE run_id = ? GROUP BY state",
        (run_id,),
    ).fetchall()
    counts = {row["state"]: row["count"] for row in rows}
    total = sum(counts.values())
    required_sections = connection.execute(
        """
        SELECT COUNT(DISTINCT structural_node_id)
        FROM processing_units WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()[0]
    successful_assessments = connection.execute(
        """
        SELECT COUNT(*) FROM section_assessments
        WHERE run_id = ? AND status IN (
            'objects_found', 'no_relevant_object', 'skipped_by_policy'
        )
        """,
        (run_id,),
    ).fetchone()[0]
    unapplied = _unapplied_accepted_proposals(connection, run_id)
    if (
        total > 0
        and counts.get("completed", 0) == total
        and successful_assessments == required_sections
        and unapplied == 0
    ):
        status = "completed"
        completed_at = _iso()
        error_summary = ""
    elif counts.get("failed", 0) and counts.get("completed", 0) == 0:
        status = "failed"
        completed_at = None
        error_summary = "one or more processing units failed"
    elif counts.get("failed", 0) or counts.get("ambiguous", 0):
        status = "partial"
        completed_at = None
        error_summary = "processing contains unresolved units"
    elif counts.get("leased", 0) or counts.get("completed", 0):
        status = "running"
        completed_at = None
        error_summary = ""
    else:
        status = "queued"
        completed_at = None
        error_summary = ""
    connection.execute(
        """
        UPDATE ingestion_runs
        SET status = ?, completed_at = ?, error_summary = ?
        WHERE run_id = ?
        """,
        (status, completed_at, error_summary, run_id),
    )
    return status


def ingestion_run_status(
    connection: sqlite3.Connection, run_id: str
) -> dict[str, Any]:
    if connection.execute(
        "SELECT 1 FROM ingestion_runs WHERE run_id = ?", (run_id,)
    ).fetchone() is None:
        raise ValueError(f"unknown run_id: {run_id}")
    _refresh_run_state(connection, run_id)
    run = connection.execute(
        "SELECT * FROM ingestion_runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    unit_rows = connection.execute(
        "SELECT state, COUNT(*) AS count FROM processing_units "
        "WHERE run_id = ? GROUP BY state",
        (run_id,),
    ).fetchall()
    assessment_rows = connection.execute(
        "SELECT status, COUNT(*) AS count FROM section_assessments "
        "WHERE run_id = ? GROUP BY status",
        (run_id,),
    ).fetchall()
    unit_counts = {row["state"]: row["count"] for row in unit_rows}
    assessment_counts = {row["status"]: row["count"] for row in assessment_rows}
    total = sum(unit_counts.values())
    completed = unit_counts.get("completed", 0)
    return {
        **dict(run),
        "unit_counts": unit_counts,
        "assessment_counts": assessment_counts,
        "unit_count": total,
        "completion_percentage": (
            round(completed * 100.0 / total, 2) if total else 0.0
        ),
        "unapplied_accepted_proposals": _unapplied_accepted_proposals(
            connection, run_id
        ),
    }
