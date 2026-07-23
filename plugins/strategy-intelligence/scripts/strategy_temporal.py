"""Selective bi-temporal helpers for Strategy Intelligence.

Valid time answers "when was this claim true in the represented world?".
System time answers "when did this library know or retain the claim?".  The
helpers keep those axes separate and use half-open intervals: ``[from, to)``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, datetime, timezone
from typing import Any, Mapping, Sequence


TIME_PRECISIONS = {
    "exact",
    "day",
    "month",
    "year",
    "approximate",
    "unknown",
}
OBJECT_REF_KINDS = {
    "object_version",
    "ontology_term_version",
    "thinker",
    "literal",
}
REVIEW_STATES = {"unreviewed", "accepted", "disputed", "rejected"}
SUPPORT_TYPES = {"support", "counterevidence", "qualification", "context"}


class TemporalError(ValueError):
    """Raised when a temporal assertion violates the contract."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    payload = "\0".join(str(part) for part in parts)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TemporalError(f"{field} must be a non-empty string")
    return value.strip()


def _confidence(value: Any, field: str = "confidence") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TemporalError(f"{field} must be a number between 0 and 1")
    result = float(value)
    if not 0.0 <= result <= 1.0:
        raise TemporalError(f"{field} must be a number between 0 and 1")
    return result


def parse_time(value: str | None, field: str) -> datetime | None:
    """Parse an ISO date/datetime for validation without changing stored text."""

    if value is None:
        return None
    value = _text(value, field)
    try:
        if len(value) == 10:
            parsed_date = date.fromisoformat(value)
            return datetime(
                parsed_date.year,
                parsed_date.month,
                parsed_date.day,
                tzinfo=timezone.utc,
            )
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TemporalError(f"{field} must be an ISO-8601 date or datetime") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _canonical_time(value: str | None, field: str) -> str | None:
    parsed = parse_time(value, field)
    if parsed is None:
        return None
    return parsed.isoformat().replace("+00:00", "Z")


def validate_interval(
    *,
    valid_from: str | None,
    valid_to: str | None,
    precision: str = "unknown",
    confidence: float | None = None,
) -> dict[str, Any]:
    """Validate a half-open valid-time interval and its uncertainty metadata."""

    if precision not in TIME_PRECISIONS:
        raise TemporalError(f"unsupported valid_time_precision: {precision}")
    start = parse_time(valid_from, "valid_from")
    end = parse_time(valid_to, "valid_to")
    if end is not None and start is None:
        raise TemporalError("valid_to requires valid_from")
    if start is not None and end is not None and end <= start:
        raise TemporalError("valid_to must be later than valid_from")
    parsed_confidence = (
        None
        if confidence is None
        else _confidence(confidence, "valid_time_confidence")
    )
    return {
        "valid_from": _canonical_time(valid_from, "valid_from"),
        "valid_to": _canonical_time(valid_to, "valid_to"),
        "valid_time_precision": precision,
        "valid_time_confidence": parsed_confidence,
    }


def validate_assertion(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Return a normalized assertion only after deterministic validation."""

    if not isinstance(payload, Mapping):
        raise TemporalError("assertion must be an object")
    object_ref_kind = _text(payload.get("object_ref_kind"), "object_ref_kind")
    if object_ref_kind not in OBJECT_REF_KINDS:
        raise TemporalError(f"unsupported object_ref_kind: {object_ref_kind}")
    qualifiers = payload.get("qualifiers", {})
    if not isinstance(qualifiers, Mapping):
        raise TemporalError("qualifiers must be an object")
    review_state = payload.get("review_state", "unreviewed")
    if review_state not in REVIEW_STATES:
        raise TemporalError(f"unsupported review_state: {review_state}")
    interval = validate_interval(
        valid_from=payload.get("valid_from"),
        valid_to=payload.get("valid_to"),
        precision=payload.get("valid_time_precision", "unknown"),
        confidence=payload.get("valid_time_confidence"),
    )
    recorded_at = _canonical_time(
        payload.get("recorded_at") or utc_now(), "recorded_at"
    )
    retired_at = _canonical_time(payload.get("retired_at"), "retired_at")
    recorded = parse_time(recorded_at, "recorded_at")
    retired = parse_time(retired_at, "retired_at")
    if retired is not None and retired <= recorded:
        raise TemporalError("retired_at must be later than recorded_at")
    retirement_reason = payload.get("retirement_reason", "")
    if not isinstance(retirement_reason, str):
        raise TemporalError("retirement_reason must be a string")
    if retired_at and not retirement_reason.strip():
        raise TemporalError("retired assertions require a retirement_reason")
    normalized = {
        "subject_version_id": _text(
            payload.get("subject_version_id"), "subject_version_id"
        ),
        "predicate": _text(payload.get("predicate"), "predicate"),
        "object_ref_kind": object_ref_kind,
        "object_ref_id": _text(payload.get("object_ref_id"), "object_ref_id"),
        "qualifiers": dict(qualifiers),
        "confidence": _confidence(payload.get("confidence")),
        **interval,
        "recorded_at": recorded_at,
        "retired_at": retired_at,
        "retirement_reason": retirement_reason.strip(),
        "review_state": review_state,
    }
    normalized["assertion_id"] = payload.get("assertion_id") or stable_id(
        "ast",
        normalized["subject_version_id"],
        normalized["predicate"],
        normalized["object_ref_kind"],
        normalized["object_ref_id"],
        canonical_json(normalized["qualifiers"]),
        normalized["valid_from"],
        normalized["valid_to"],
        normalized["recorded_at"],
    )
    return normalized


def add_assertion(
    connection: sqlite3.Connection,
    payload: Mapping[str, Any],
    *,
    evidence: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Commit one validated assertion and its exact evidence atomically."""

    assertion = validate_assertion(payload)
    evidence_rows: list[dict[str, Any]] = []
    for item in evidence:
        if not isinstance(item, Mapping):
            raise TemporalError("assertion evidence items must be objects")
        support_type = _text(item.get("support_type"), "support_type")
        if support_type not in SUPPORT_TYPES:
            raise TemporalError(f"unsupported support_type: {support_type}")
        row = {
            "anchor_id": _text(item.get("anchor_id"), "anchor_id"),
            "support_type": support_type,
            "exact_excerpt": _text(item.get("exact_excerpt"), "exact_excerpt"),
        }
        row["evidence_id"] = item.get("evidence_id") or stable_id(
            "astevi",
            assertion["assertion_id"],
            row["anchor_id"],
            row["support_type"],
            row["exact_excerpt"],
        )
        evidence_rows.append(row)
    with connection:
        connection.execute(
            """
            INSERT INTO assertions(
                assertion_id, subject_version_id, predicate, object_ref_kind,
                object_ref_id, qualifiers_json, confidence, valid_from, valid_to,
                valid_time_precision, valid_time_confidence, recorded_at,
                retired_at, retirement_reason, review_state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                assertion["assertion_id"],
                assertion["subject_version_id"],
                assertion["predicate"],
                assertion["object_ref_kind"],
                assertion["object_ref_id"],
                canonical_json(assertion["qualifiers"]),
                assertion["confidence"],
                assertion["valid_from"],
                assertion["valid_to"],
                assertion["valid_time_precision"],
                assertion["valid_time_confidence"],
                assertion["recorded_at"],
                assertion["retired_at"],
                assertion["retirement_reason"],
                assertion["review_state"],
            ),
        )
        for row in evidence_rows:
            connection.execute(
                """
                INSERT INTO assertion_evidence(
                    evidence_id, assertion_id, anchor_id, support_type,
                    exact_excerpt
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    row["evidence_id"],
                    assertion["assertion_id"],
                    row["anchor_id"],
                    row["support_type"],
                    row["exact_excerpt"],
                ),
            )
    return str(assertion["assertion_id"])


def as_of_predicate(
    *,
    alias: str = "a",
    valid_at_parameter: str = ":valid_at",
    recorded_at_parameter: str = ":recorded_at",
) -> str:
    """Return the canonical SQL predicate for a bi-temporal point-in-time view."""

    if not alias.replace("_", "").isalnum():
        raise TemporalError("alias must contain only letters, digits, or underscores")
    return (
        f"({alias}.valid_from IS NULL OR {alias}.valid_from <= {valid_at_parameter}) "
        f"AND ({alias}.valid_to IS NULL OR {alias}.valid_to > {valid_at_parameter}) "
        f"AND {alias}.recorded_at <= {recorded_at_parameter} "
        f"AND ({alias}.retired_at IS NULL OR {alias}.retired_at > {recorded_at_parameter})"
    )


def assertions_as_of(
    connection: sqlite3.Connection,
    *,
    valid_at: str,
    recorded_at: str | None = None,
    subject_version_id: str | None = None,
) -> list[dict[str, Any]]:
    """Read assertions visible at both the requested valid and system times."""

    valid_at = _canonical_time(valid_at, "valid_at")
    recorded_at = _canonical_time(recorded_at or utc_now(), "recorded_at")
    clauses = [as_of_predicate(alias="a")]
    parameters: dict[str, Any] = {
        "valid_at": valid_at,
        "recorded_at": recorded_at,
    }
    if subject_version_id is not None:
        clauses.append("a.subject_version_id = :subject_version_id")
        parameters["subject_version_id"] = _text(
            subject_version_id, "subject_version_id"
        )
    rows = connection.execute(
        f"""
        SELECT a.*
        FROM assertions a
        WHERE {' AND '.join(clauses)}
        ORDER BY a.subject_version_id, a.predicate, a.assertion_id
        """,
        parameters,
    ).fetchall()
    columns = [item[0] for item in connection.execute("SELECT * FROM assertions LIMIT 0").description]
    result = []
    for row in rows:
        record = dict(row) if isinstance(row, sqlite3.Row) else dict(zip(columns, row))
        record["qualifiers"] = json.loads(record.pop("qualifiers_json"))
        result.append(record)
    return result


__all__ = [
    "OBJECT_REF_KINDS",
    "REVIEW_STATES",
    "SUPPORT_TYPES",
    "TIME_PRECISIONS",
    "TemporalError",
    "add_assertion",
    "as_of_predicate",
    "assertions_as_of",
    "canonical_json",
    "parse_time",
    "stable_id",
    "utc_now",
    "validate_assertion",
    "validate_interval",
]
