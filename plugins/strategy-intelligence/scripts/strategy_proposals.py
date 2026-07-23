"""Strict proposal-envelope staging and atomic canonical application."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping

from strategy_contracts import (
    CLAIM_TYPES,
    EVIDENCE_ROLES,
    PROPOSAL_KINDS,
    PROPOSAL_SCHEMA_VERSION,
    build_proposal_schemas,
)
from strategy_library import (
    StrategyLibraryError,
    canonical_json,
    normalize_identity,
    stable_id,
    validate_confidence,
)
from strategy_ontology import map_object
from strategy_relation_semantics import (
    OBJECT_FAMILY,
    OBJECT_MAPPING_TYPES,
    OBJECT_RELATIONSHIP_TYPES,
    normalize_relation_endpoints,
)
from strategy_retrieval import rebuild_search_document
from strategy_temporal import validate_assertion
from strategy_validation import (
    StrategyValidationError,
    ValidationReport,
    validate_canonical_relation,
    validate_proposal_batch,
)

try:
    from strategy_embeddings import (
        compute_embedding,
        cosine_similarity,
        embeddings_available,
        load_single_vector,
        store_object_embedding,
    )
except ImportError:  # pragma: no cover
    embeddings_available = lambda: False  # noqa: E731
    compute_embedding = None  # type: ignore[assignment]
    cosine_similarity = None  # type: ignore[assignment]
    load_single_vector = None  # type: ignore[assignment]
    store_object_embedding = None  # type: ignore[assignment]


POSITION_STANCES = {
    "supports",
    "rejects",
    "qualifies",
    "uses",
    "warns_against",
}
_PROPOSAL_SCHEMAS = build_proposal_schemas(
    object_relationship_types=OBJECT_RELATIONSHIP_TYPES,
    object_mapping_types=OBJECT_MAPPING_TYPES,
)
EVOLUTION_TYPES = {
    "reinforces",
    "refines",
    "narrows",
    "broadens",
    "reverses",
    "abandons",
    "context_shift",
    "apparently_conflicts",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any, field: str, *, optional: bool = False) -> str:
    if value is None and optional:
        return ""
    if not isinstance(value, str) or not value.strip():
        raise StrategyLibraryError(f"{field} must be a non-empty string")
    return value.strip()


def _raise_validation(
    code: str,
    *,
    path: str,
    value: Any,
    message: str,
    processing_unit_id: str = "",
    evidence_anchor_ids: tuple[str, ...] = (),
) -> None:
    report = ValidationReport()
    report.add(
        code,
        entity_kind="proposal_batch",
        entity_id=processing_unit_id,
        path=path,
        value=value,
        rule_id="proposal.runtime",
        message=message,
        evidence_anchor_ids=evidence_anchor_ids,
    )
    raise StrategyValidationError(report)


def _evidence(
    connection: sqlite3.Connection,
    items: Any,
    *,
    revision_id: str,
    start_char: int,
    end_char: int,
    field: str,
    processing_unit_id: str,
) -> list[dict[str, Any]]:
    if not isinstance(items, list) or not items:
        raise StrategyLibraryError(f"{field} must be a non-empty array")
    validated: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        label = f"{field}[{index}]"
        if not isinstance(item, dict):
            raise StrategyLibraryError(f"{label} must be an object")
        anchor_id = _text(item.get("anchor_id"), f"{label}.anchor_id")
        anchor = connection.execute(
            """
            SELECT source_revision_id, start_char, end_char, exact_text
            FROM anchors WHERE anchor_id = ?
            """,
            (anchor_id,),
        ).fetchone()
        if anchor is None:
            _raise_validation(
                "EVIDENCE_RANGE_INVALID",
                path=f"{label}.anchor_id",
                value=anchor_id,
                message="Evidence anchor is unknown.",
                processing_unit_id=processing_unit_id,
                evidence_anchor_ids=(anchor_id,),
            )
        if (
            anchor["source_revision_id"] != revision_id
            or anchor["start_char"] < start_char
            or anchor["end_char"] > end_char
        ):
            _raise_validation(
                "EVIDENCE_RANGE_INVALID",
                path=f"{label}.anchor_id",
                value=anchor_id,
                message="Evidence anchor is outside the processing unit.",
                processing_unit_id=processing_unit_id,
                evidence_anchor_ids=(anchor_id,),
            )
        excerpt = _text(
            item.get("exact_excerpt", anchor["exact_text"]),
            f"{label}.exact_excerpt",
        )
        if excerpt not in anchor["exact_text"]:
            _raise_validation(
                "EVIDENCE_RANGE_INVALID",
                path=f"{label}.exact_excerpt",
                value=excerpt,
                message="Evidence excerpt is not verbatim readable anchor text.",
                processing_unit_id=processing_unit_id,
                evidence_anchor_ids=(anchor_id,),
            )
        role = _text(
            item.get("evidence_role", item.get("support_type", "support")),
            f"{label}.evidence_role",
        )
        if role not in EVIDENCE_ROLES:
            raise StrategyLibraryError(f"{label}.evidence_role is invalid")
        validated.append(
            {
                "anchor_id": anchor_id,
                "evidence_role": role,
                "exact_excerpt": excerpt,
                "confidence": validate_confidence(
                    item.get("confidence", 1.0), f"{label}.confidence"
                ),
                "note": str(item.get("note") or "").strip(),
            }
        )
    return validated


def _unit_context(
    connection: sqlite3.Connection, processing_unit_id: str
) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT u.*, n.source_revision_id AS revision_id,
               sa.start_char, ea.end_char
        FROM processing_units u
        JOIN structural_nodes n ON n.node_id = u.structural_node_id
        JOIN anchors sa ON sa.anchor_id = u.start_anchor_id
        JOIN anchors ea ON ea.anchor_id = u.end_anchor_id
        WHERE u.unit_id = ?
        """,
        (processing_unit_id,),
    ).fetchone()
    if row is None:
        raise StrategyLibraryError(f"unknown processing_unit_id: {processing_unit_id}")
    if row["state"] not in {"leased", "completed"}:
        raise StrategyLibraryError("processing unit must be leased before proposing")
    return dict(row)


def _object_material(payload: Mapping[str, Any]) -> dict[str, Any]:
    principle = _text(payload.get("principle") or payload.get("title"), "principle")
    claim_type = str(payload.get("claim_type") or "statement")
    if claim_type not in CLAIM_TYPES:
        raise StrategyLibraryError("object.claim_type is invalid")
    attributes = payload.get("attributes", {})
    if not isinstance(attributes, dict):
        raise StrategyLibraryError("object.attributes must be an object")
    return {
        "claim_type": claim_type,
        "title": _text(payload.get("title") or principle, "title"),
        "principle": principle,
        "mechanism": str(payload.get("mechanism") or "").strip(),
        "applicability": str(payload.get("applicability") or "").strip(),
        "contraindications": str(payload.get("contraindications") or "").strip(),
        "summary": str(payload.get("summary") or "").strip(),
        "confidence": validate_confidence(payload.get("confidence", 0.8)),
        "attributes": attributes,
    }


def _normalize_proposal(
    connection: sqlite3.Connection,
    kind: str,
    payload: Mapping[str, Any],
    unit: Mapping[str, Any],
) -> dict[str, Any]:
    if kind not in PROPOSAL_KINDS:
        raise StrategyLibraryError(f"unsupported proposal kind: {kind}")
    if not isinstance(payload, Mapping):
        raise StrategyLibraryError(f"{kind} proposal payload must be an object")
    result = dict(payload)
    if kind == "object":
        object_type = _text(payload.get("object_type", "framework"), "object_type")
        material = _object_material(payload)
        canonical_key = normalize_identity(
            _text(
                payload.get("canonical_key")
                or material["principle"]
                or material["title"],
                "canonical_key",
            )
        )
        aliases = payload.get("aliases", [])
        if not isinstance(aliases, list):
            raise StrategyLibraryError("object.aliases must be an array")
        result = {
            "object_type": object_type,
            "canonical_key": canonical_key,
            "aliases": sorted(
                {
                    normalize_identity(_text(alias, "object.alias"))
                    for alias in aliases
                    if normalize_identity(_text(alias, "object.alias"))
                    != canonical_key
                }
            ),
            **material,
            "evidence": _evidence(
                connection,
                payload.get("evidence"),
                revision_id=unit["revision_id"],
                start_char=unit["start_char"],
                end_char=unit["end_char"],
                field="object.evidence",
                processing_unit_id=unit["unit_id"],
            ),
        }
    elif kind == "relationship":
        relationship_type = _text(
            payload.get("relationship_type"), "relationship_type"
        )
        claim_type = _text(payload.get("claim_type", "statement"), "claim_type")
        if (
            relationship_type not in OBJECT_RELATIONSHIP_TYPES
            or claim_type not in CLAIM_TYPES
        ):
            raise StrategyLibraryError("relationship type or claim type is invalid")
        result.update(
            {
                "relationship_type": relationship_type,
                "claim_type": claim_type,
                "summary": _text(payload.get("summary"), "relationship.summary"),
                "confidence": validate_confidence(payload.get("confidence", 0.8)),
                "evidence": _evidence(
                    connection,
                    payload.get("evidence"),
                    revision_id=unit["revision_id"],
                    start_char=unit["start_char"],
                    end_char=unit["end_char"],
                    field="relationship.evidence",
                    processing_unit_id=unit["unit_id"],
                ),
            }
        )
    elif kind == "position":
        stance = _text(payload.get("stance"), "position.stance")
        if stance not in POSITION_STANCES:
            raise StrategyLibraryError("position.stance is invalid")
        result.update(
            {
                "thinker_name": _text(payload.get("thinker_name"), "thinker_name"),
                "stance": stance,
                "position_summary": _text(
                    payload.get("position_summary") or payload.get("summary"),
                    "position_summary",
                ),
                "confidence": validate_confidence(payload.get("confidence", 0.8)),
                "context_qualifiers": payload.get("context_qualifiers", {}),
                "evidence": _evidence(
                    connection,
                    payload.get("evidence"),
                    revision_id=unit["revision_id"],
                    start_char=unit["start_char"],
                    end_char=unit["end_char"],
                    field="position.evidence",
                    processing_unit_id=unit["unit_id"],
                ),
            }
        )
        if not isinstance(result["context_qualifiers"], dict):
            raise StrategyLibraryError("position.context_qualifiers must be an object")
    elif kind == "mapping":
        mapping_type = _text(payload.get("mapping_type"), "mapping_type")
        if mapping_type not in OBJECT_MAPPING_TYPES:
            raise StrategyLibraryError("mapping.mapping_type is invalid")
        evidence = _evidence(
            connection,
            payload.get("evidence"),
            revision_id=unit["revision_id"],
            start_char=unit["start_char"],
            end_char=unit["end_char"],
            field="mapping.evidence",
            processing_unit_id=unit["unit_id"],
        )
        result.update(
            {
                "mapping_type": mapping_type,
                "confidence": validate_confidence(payload.get("confidence", 0.8)),
                "claim_type": _text(payload.get("claim_type", "inference"), "claim_type"),
                "evidence": evidence,
                "evidence_anchor_id": evidence[0]["anchor_id"],
                "exact_excerpt": evidence[0]["exact_excerpt"],
            }
        )
    elif kind == "assertion":
        evidence = _evidence(
            connection,
            payload.get("evidence"),
            revision_id=unit["revision_id"],
            start_char=unit["start_char"],
            end_char=unit["end_char"],
            field="assertion.evidence",
            processing_unit_id=unit["unit_id"],
        )
        assertion = validate_assertion(payload)
        result = {**assertion, "evidence": evidence}
    elif kind == "evolution":
        relation_type = _text(payload.get("relation_type"), "evolution.relation_type")
        if relation_type not in EVOLUTION_TYPES:
            raise StrategyLibraryError("evolution.relation_type is invalid")
        result.update(
            {
                "relation_type": relation_type,
                "summary": str(payload.get("summary") or "").strip(),
                "confidence": validate_confidence(payload.get("confidence", 0.8)),
                "evidence": _evidence(
                    connection,
                    payload.get("evidence"),
                    revision_id=unit["revision_id"],
                    start_char=unit["start_char"],
                    end_char=unit["end_char"],
                    field="evolution.evidence",
                    processing_unit_id=unit["unit_id"],
                ),
            }
        )
    for field in (
        "object_canonical_key",
        "source_object_canonical_key",
        "target_object_canonical_key",
    ):
        if field in result:
            result[field] = normalize_identity(_text(result[field], field))
    return result


# ---------------------------------------------------------------------------
# Identity overlap detection (TF-IDF + embedding confirmation)
# ---------------------------------------------------------------------------

import math as _math
import re as _re

_TOKENIZE_RE = _re.compile(r"[\w]+", _re.UNICODE)


def _tokenize(text: str) -> list[str]:
    """Simple whitespace + punctuation tokenizer, lowercased."""
    return _TOKENIZE_RE.findall(text.lower())


def tfidf_prefilter(
    connection: sqlite3.Connection, text: str, threshold: float = 0.7
) -> list[str]:
    """Classical TF-IDF cosine over title+principle+summary of existing objects.

    Returns version_ids with similarity > threshold.
    Pure Python: tokenize → term frequency → inverse document frequency → cosine.
    Deterministic, no model required.
    """
    rows = connection.execute(
        "SELECT version_id, title, principle, summary FROM object_versions"
    ).fetchall()
    if not rows:
        return []

    # Build document corpus
    docs: list[tuple[str, list[str]]] = []
    for row in rows:
        if isinstance(row, sqlite3.Row):
            vid = row["version_id"]
            doc_text = f"{row['title']} {row['principle']} {row['summary'] or ''}"
        else:
            vid = row[0]
            doc_text = f"{row[1]} {row[2]} {row[3] or ''}"
        docs.append((vid, _tokenize(doc_text)))

    # Compute IDF
    n_docs = len(docs)
    df: dict[str, int] = {}
    for _, tokens in docs:
        for token in set(tokens):
            df[token] = df.get(token, 0) + 1
    idf: dict[str, float] = {
        term: _math.log((n_docs + 1) / (freq + 1)) + 1.0
        for term, freq in df.items()
    }

    # Compute query TF-IDF vector
    query_tokens = _tokenize(text)
    if not query_tokens:
        return []
    query_tf: dict[str, float] = {}
    for t in query_tokens:
        query_tf[t] = query_tf.get(t, 0) + 1.0
    query_vec: dict[str, float] = {
        t: (count / len(query_tokens)) * idf.get(t, 1.0)
        for t, count in query_tf.items()
    }
    query_norm = _math.sqrt(sum(v * v for v in query_vec.values()))
    if query_norm == 0:
        return []

    # Compare against each document
    results: list[str] = []
    for vid, tokens in docs:
        if not tokens:
            continue
        doc_tf: dict[str, float] = {}
        for t in tokens:
            doc_tf[t] = doc_tf.get(t, 0) + 1.0
        doc_vec: dict[str, float] = {
            t: (count / len(tokens)) * idf.get(t, 1.0)
            for t, count in doc_tf.items()
        }
        doc_norm = _math.sqrt(sum(v * v for v in doc_vec.values()))
        if doc_norm == 0:
            continue
        # Cosine similarity
        dot = sum(
            query_vec.get(t, 0.0) * doc_vec.get(t, 0.0)
            for t in set(query_vec) | set(doc_vec)
        )
        similarity = dot / (query_norm * doc_norm)
        if similarity > threshold:
            results.append(vid)
    return results


def concept_fingerprint(
    title: str,
    principle: str,
    ontology_labels: list[str],
    model_key: str = "bge-m3",
) -> list[float] | None:
    """Compute a weighted concept fingerprint vector.

    Weights: 1.0×title + 0.5×principle + 0.3×ontology.
    Returns normalized unit vector, or None if embeddings unavailable.
    """
    if not embeddings_available():
        return None
    t_vec = compute_embedding(title, model_key)
    if t_vec is None:
        return None
    p_vec = compute_embedding(principle, model_key)
    o_vec = (
        compute_embedding(" ".join(ontology_labels), model_key)
        if ontology_labels
        else None
    )
    # Weighted combination
    dim = len(t_vec)
    combined = [t_vec[i] * 1.0 for i in range(dim)]
    if p_vec:
        for i in range(dim):
            combined[i] += p_vec[i] * 0.5
    if o_vec:
        for i in range(dim):
            combined[i] += o_vec[i] * 0.3
    # Normalize to unit vector
    norm = _math.sqrt(sum(v * v for v in combined))
    if norm == 0:
        return None
    return [v / norm for v in combined]


def check_identity_overlap(
    connection: sqlite3.Connection,
    proposed_title: str,
    proposed_principle: str,
    proposed_summary: str,
) -> dict[str, Any] | None:
    """Two-stage identity overlap check.

    Stage 1: TF-IDF pre-filter (deterministic, no model).
    Stage 2: Embedding confirmation (only if model available).

    Returns {"flag": "ambiguous", "duplicate_of": version_id} if overlap
    detected, None otherwise.
    """
    proposed_text = f"{proposed_title} {proposed_principle} {proposed_summary}"
    tfidf_candidates = tfidf_prefilter(connection, proposed_text, threshold=0.7)
    if not tfidf_candidates:
        return None  # No overlap detected

    # Stage 2: Embedding confirmation (only if model available)
    if not embeddings_available():
        # Return TF-IDF matches as-is (weaker signal)
        return {"flag": "ambiguous", "duplicate_of": tfidf_candidates[0]}

    proposed_vec = compute_embedding(proposed_text, "bge-m3")
    if proposed_vec is None:
        return {"flag": "ambiguous", "duplicate_of": tfidf_candidates[0]}

    for candidate_id in tfidf_candidates:
        existing_vec = load_single_vector(connection, candidate_id, "bge-m3")
        if existing_vec and cosine_similarity(proposed_vec, existing_vec) > 0.85:
            return {"flag": "ambiguous", "duplicate_of": candidate_id}
    return None


def _object_decision(
    connection: sqlite3.Connection, proposal_id: str, payload: Mapping[str, Any]
) -> tuple[str, str | None]:
    keys = [payload["canonical_key"], *payload["aliases"]]
    placeholders = ",".join("?" for _ in keys)
    matches = connection.execute(
        f"""
        SELECT DISTINCT o.object_id, o.current_version_id
        FROM knowledge_objects o
        LEFT JOIN object_aliases a ON a.object_id = o.object_id
        WHERE o.object_type = ?
          AND (o.canonical_key IN ({placeholders})
               OR a.alias_key IN ({placeholders}))
        """,
        (payload["object_type"], *keys, *keys),
    ).fetchall()
    material_sha = hashlib.sha256(
        canonical_json(
            {
                key: payload[key]
                for key in (
                    "claim_type",
                    "title",
                    "principle",
                    "mechanism",
                    "applicability",
                    "contraindications",
                    "summary",
                    "confidence",
                    "attributes",
                )
            }
        ).encode("utf-8")
    ).hexdigest()
    if len(matches) > 1:
        decision, target = "ambiguous", None
    elif not matches:
        decision, target = "new", None
        # identity overlap check before committing to "new"
        overlap = check_identity_overlap(
            connection,
            payload["title"],
            payload["principle"],
            payload.get("summary") or "",
        )
        if overlap is not None:
            decision = "ambiguous"
            target = overlap.get("duplicate_of")
    else:
        target = matches[0]["object_id"]
        current = connection.execute(
            "SELECT material_sha256 FROM object_versions WHERE version_id = ?",
            (matches[0]["current_version_id"],),
        ).fetchone()
        decision = "reuse" if current["material_sha256"] == material_sha else "version"
    decision_id = stable_id("idec", proposal_id, decision, target or "")
    reason = "Deterministic exact canonical-key and alias resolution."
    method = "exact_key_or_alias"
    if decision == "ambiguous" and target and not matches:
        reason = "PROPOSAL_IDENTITY_DUPLICATE: overlap detected via TF-IDF/embedding."
        method = "identity_overlap_check"
    connection.execute(
        """
        INSERT INTO identity_decisions(
            decision_id, proposal_id, candidate_object_id,
            candidate_score_json, decision, reason_summary, decided_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            decision_id,
            proposal_id,
            target,
            canonical_json({"method": method}),
            decision,
            reason,
            _now(),
        ),
    )
    return decision, target


def stage_proposal_batch(
    connection: sqlite3.Connection,
    *,
    batch: Mapping[str, Any],
    expected_processing_unit_id: str,
    model_id: str,
    prompt_version: str,
) -> dict[str, Any]:
    """Validate one complete envelope before any staging write."""

    report = validate_proposal_batch(
        batch,
        schemas=_PROPOSAL_SCHEMAS,
        expected_processing_unit_id=expected_processing_unit_id,
    )
    report.raise_for_errors()
    processing_unit_id = str(batch["processing_unit_id"])
    unit = _unit_context(connection, processing_unit_id)
    proposals = batch["proposals"]

    object_key_counts = Counter(
        proposal["payload"]["canonical_key"]
        for proposal in proposals
        if proposal["kind"] == "object"
    )
    reference_fields = {
        "relationship": (
            "source_object_canonical_key",
            "target_object_canonical_key",
        ),
        "position": ("object_canonical_key",),
        "mapping": ("object_canonical_key",),
    }
    runtime_report = ValidationReport()
    for index, proposal in enumerate(proposals):
        kind = proposal["kind"]
        payload = proposal["payload"]
        for field in reference_fields.get(kind, ()):
            if field in payload and object_key_counts.get(payload[field], 0) != 1:
                runtime_report.add(
                    "CONTRACT_VALUE_INVALID",
                    entity_kind="proposal_batch",
                    entity_id=processing_unit_id,
                    path=f"proposals[{index}].payload.{field}",
                    value=payload[field],
                    rule_id="proposal.canonical_reference",
                    message=(
                        "Intra-batch canonical key must match exactly one "
                        "object proposal in this complete batch."
                    ),
                )
        version_fields = {
            "relationship": (
                "source_object_version_id",
                "target_object_version_id",
            ),
            "position": ("object_version_id",),
            "mapping": ("object_version_id",),
            "assertion": ("subject_version_id",),
        }.get(kind, ())
        for field in version_fields:
            version_id = payload.get(field)
            if version_id and connection.execute(
                "SELECT 1 FROM object_versions WHERE version_id = ?",
                (version_id,),
            ).fetchone() is None:
                runtime_report.add(
                    "CONTRACT_VALUE_INVALID",
                    entity_kind="proposal_batch",
                    entity_id=processing_unit_id,
                    path=f"proposals[{index}].payload.{field}",
                    value=version_id,
                    rule_id="proposal.canonical_id",
                    message="Referenced canonical object version does not exist.",
                )
        if kind == "mapping" and connection.execute(
            "SELECT 1 FROM ontology_term_versions WHERE term_version_id = ?",
            (payload["term_version_id"],),
        ).fetchone() is None:
            runtime_report.add(
                "CONTRACT_VALUE_INVALID",
                entity_kind="proposal_batch",
                entity_id=processing_unit_id,
                path=f"proposals[{index}].payload.term_version_id",
                value=payload["term_version_id"],
                rule_id="proposal.canonical_id",
                message="Referenced ontology term version does not exist.",
            )
    runtime_report.raise_for_errors()

    normalized_items: list[tuple[str, dict[str, Any]]] = []
    object_keys: set[str] = set()
    for index, proposal in enumerate(proposals):
        kind = str(proposal["kind"])
        payload = _normalize_proposal(
            connection, kind, proposal["payload"], unit
        )
        if kind == "object":
            key = payload["canonical_key"]
            if key in object_keys:
                raise StrategyLibraryError(
                    "one proposal batch cannot repeat an object canonical key"
                )
            object_keys.add(key)
        normalized_items.append((kind, payload))
    normalized_envelope = {
        "proposal_schema_version": PROPOSAL_SCHEMA_VERSION,
        "processing_unit_id": processing_unit_id,
        "section_assessment": dict(batch["section_assessment"]),
        "proposals": [
            {"kind": kind, "payload": payload}
            for kind, payload in normalized_items
        ],
    }
    batch_hash = hashlib.sha256(
        canonical_json(normalized_envelope).encode("utf-8")
    ).hexdigest()
    batch_id = stable_id(
        "pbat",
        processing_unit_id,
        PROPOSAL_SCHEMA_VERSION,
        model_id,
        prompt_version,
        batch_hash,
    )
    with connection:
        connection.execute(
            """
            INSERT INTO proposal_batches(
                proposal_batch_id, processing_unit_id, proposal_schema_version,
                model_id, prompt_version, state
            ) VALUES (?, ?, ?, ?, ?, 'validated')
            """,
            (
                batch_id,
                processing_unit_id,
                PROPOSAL_SCHEMA_VERSION,
                _text(model_id, "model_id"),
                _text(prompt_version, "prompt_version"),
            ),
        )
        assessment = batch["section_assessment"]
        connection.execute(
            """
            INSERT INTO section_assessments(
                assessment_id, run_id, structural_node_id, status,
                proposal_count, assessment_summary, assessed_at, reviewer_state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'unreviewed')
            ON CONFLICT(run_id, structural_node_id) DO UPDATE SET
                status = excluded.status,
                proposal_count = excluded.proposal_count,
                assessment_summary = excluded.assessment_summary,
                assessed_at = excluded.assessed_at,
                reviewer_state = 'unreviewed'
            """,
            (
                stable_id("asm", unit["run_id"], unit["structural_node_id"]),
                unit["run_id"],
                unit["structural_node_id"],
                assessment["status"],
                len(normalized_items),
                assessment["assessment_summary"],
                _now(),
            ),
        )
        staged = []
        for ordinal, (kind, payload) in enumerate(normalized_items):
            payload_sha = hashlib.sha256(
                canonical_json(payload).encode("utf-8")
            ).hexdigest()
            proposal_id = stable_id("prop", batch_id, ordinal, kind, payload_sha)
            resolver_decision = None
            resolved_target_id = None
            connection.execute(
                """
                INSERT INTO proposal_items(
                    proposal_id, proposal_batch_id, proposal_kind, payload_json,
                    payload_sha256, state
                ) VALUES (?, ?, ?, ?, ?, 'validated')
                """,
                (
                    proposal_id,
                    batch_id,
                    kind,
                    canonical_json(payload),
                    payload_sha,
                ),
            )
            if kind == "object":
                resolver_decision, resolved_target_id = _object_decision(
                    connection, proposal_id, payload
                )
                connection.execute(
                    """
                    UPDATE proposal_items
                    SET resolver_decision = ?, resolved_target_id = ?
                    WHERE proposal_id = ?
                    """,
                    (resolver_decision, resolved_target_id, proposal_id),
                )
            staged.append(
                {
                    "proposal_id": proposal_id,
                    "kind": kind,
                    "resolver_decision": resolver_decision,
                    "resolved_target_id": resolved_target_id,
                }
            )
    return {
        "proposal_batch_id": batch_id,
        "processing_unit_id": processing_unit_id,
        "state": "validated",
        "proposal_schema_version": PROPOSAL_SCHEMA_VERSION,
        "section_assessment": dict(batch["section_assessment"]),
        "proposal_count": len(staged),
        "proposals": staged,
        "has_ambiguity": any(
            item["resolver_decision"] == "ambiguous" for item in staged
        ),
    }


def _resolve_version(
    connection: sqlite3.Connection,
    payload: Mapping[str, Any],
    applied_by_canonical_key: Mapping[str, Mapping[str, str]],
    *,
    prefix: str = "",
) -> str:
    direct = payload.get(f"{prefix}object_version_id")
    if direct:
        version_id = _text(direct, f"{prefix}object_version_id")
    else:
        canonical_key = normalize_identity(
            _text(
                payload.get(f"{prefix}object_canonical_key"),
                f"{prefix}object_canonical_key",
            )
        )
        if canonical_key not in applied_by_canonical_key:
            raise StrategyLibraryError(
                f"{prefix}object_canonical_key has not been applied"
            )
        version_id = applied_by_canonical_key[canonical_key]["version_id"]
    if connection.execute(
        "SELECT 1 FROM object_versions WHERE version_id = ?", (version_id,)
    ).fetchone() is None:
        raise StrategyLibraryError(f"unknown object version: {version_id}")
    return version_id


def _apply_object(
    connection: sqlite3.Connection,
    proposal_id: str,
    payload: Mapping[str, Any],
    decision: str,
    target: str | None,
) -> dict[str, str]:
    material = {
        key: payload[key]
        for key in (
            "claim_type",
            "title",
            "principle",
            "mechanism",
            "applicability",
            "contraindications",
            "summary",
            "confidence",
            "attributes",
        )
    }
    material_sha = hashlib.sha256(
        canonical_json(material).encode("utf-8")
    ).hexdigest()
    if decision == "ambiguous":
        raise StrategyLibraryError(
            f"proposal {proposal_id} requires reviewed identity resolution"
        )
    if decision == "new":
        object_id = stable_id(
            "obj", payload["object_type"], payload["canonical_key"]
        )
        version_number = 1
        connection.execute(
            """
            INSERT INTO knowledge_objects(object_id, object_type, canonical_key)
            VALUES (?, ?, ?)
            """,
            (object_id, payload["object_type"], payload["canonical_key"]),
        )
    else:
        object_id = _text(target, "resolved_target_id")
        current = connection.execute(
            "SELECT current_version_id FROM knowledge_objects WHERE object_id = ?",
            (object_id,),
        ).fetchone()
        if current is None:
            raise StrategyLibraryError("resolved object no longer exists")
        current_version = connection.execute(
            "SELECT version_number FROM object_versions WHERE version_id = ?",
            (current["current_version_id"],),
        ).fetchone()
        version_number = (
            current_version["version_number"]
            if decision == "reuse"
            else current_version["version_number"] + 1
        )
    if decision == "reuse":
        version_id = connection.execute(
            "SELECT current_version_id FROM knowledge_objects WHERE object_id = ?",
            (object_id,),
        ).fetchone()["current_version_id"]
    else:
        version_id = stable_id("ver", object_id, version_number, material_sha)
        connection.execute(
            """
            INSERT INTO object_versions(
                version_id, object_id, version_number, claim_type, title,
                principle, mechanism, applicability, contraindications,
                summary, confidence, attributes_json, material_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                object_id,
                version_number,
                payload["claim_type"],
                payload["title"],
                payload["principle"],
                payload["mechanism"],
                payload["applicability"],
                payload["contraindications"],
                payload["summary"],
                payload["confidence"],
                canonical_json(payload["attributes"]),
                material_sha,
            ),
        )
        connection.execute(
            "UPDATE knowledge_objects SET current_version_id = ? WHERE object_id = ?",
            (version_id, object_id),
        )
    for alias in payload["aliases"]:
        conflict = connection.execute(
            """
            SELECT object_id FROM object_aliases
            WHERE object_type = ? AND alias_key = ?
            """,
            (payload["object_type"], alias),
        ).fetchone()
        if conflict and conflict["object_id"] != object_id:
            raise StrategyLibraryError(f"alias {alias!r} belongs to another object")
        connection.execute(
            """
            INSERT OR IGNORE INTO object_aliases(object_type, alias_key, object_id)
            VALUES (?, ?, ?)
            """,
            (payload["object_type"], alias, object_id),
        )
    for item in payload["evidence"]:
        evidence_id = stable_id(
            "evi",
            version_id,
            item["anchor_id"],
            item["evidence_role"],
            item["exact_excerpt"],
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO object_evidence(
                evidence_id, version_id, anchor_id, evidence_role,
                exact_excerpt, confidence, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evidence_id,
                version_id,
                item["anchor_id"],
                item["evidence_role"],
                item["exact_excerpt"],
                item["confidence"],
                item["note"],
            ),
        )
    _compute_object_embedding(connection, version_id, payload, material_sha)
    return {"object_id": object_id, "version_id": version_id}


def _compute_object_embedding(
    connection: sqlite3.Connection,
    version_id: str,
    payload: dict[str, Any],
    material_sha: str,
) -> None:
    """compute and store embedding for vector retrieval signal.

    Gracefully skips when embeddings are unavailable.
    """
    if not embeddings_available():
        return
    embedding_text = (
        f"{payload['title']}. {payload['principle']}."
        f" {payload.get('summary') or ''}"
    )
    vec = compute_embedding(embedding_text, "bge-m3")
    if vec is not None:
        store_object_embedding(connection, version_id, "bge-m3", vec, material_sha)


def _record_application(
    connection: sqlite3.Connection,
    *,
    proposal_id: str,
    entity_kind: str,
    entity_id: str,
    transaction_id: str,
    applied_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO proposal_applications(
            application_id, proposal_id, entity_kind, entity_id,
            application_tx_id, applied_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            stable_id("papp", proposal_id, entity_kind, entity_id),
            proposal_id,
            entity_kind,
            entity_id,
            transaction_id,
            applied_at,
        ),
    )


def apply_proposal_batch(
    connection: sqlite3.Connection, proposal_batch_id: str
) -> dict[str, Any]:
    """Apply an accepted change set in one SQLite transaction."""

    batch = connection.execute(
        "SELECT * FROM proposal_batches WHERE proposal_batch_id = ?",
        (proposal_batch_id,),
    ).fetchone()
    if batch is None:
        raise StrategyLibraryError(f"unknown proposal batch: {proposal_batch_id}")
    if batch["proposal_schema_version"] != PROPOSAL_SCHEMA_VERSION:
        _raise_validation(
            "PROPOSAL_SCHEMA_VERSION_UNSUPPORTED",
            path="proposal_schema_version",
            value=batch["proposal_schema_version"],
            message=f"Only proposal contract {PROPOSAL_SCHEMA_VERSION} is supported.",
            processing_unit_id=batch["processing_unit_id"],
        )
    if batch["state"] == "applied":
        applications = _rows_for_batch(connection, proposal_batch_id)
        return {
            "proposal_batch_id": proposal_batch_id,
            "state": "applied",
            "applications": applications,
        }
    items = connection.execute(
        """
        SELECT * FROM proposal_items WHERE proposal_batch_id = ?
        ORDER BY CASE proposal_kind
          WHEN 'object' THEN 0 WHEN 'relationship' THEN 1
          WHEN 'position' THEN 2 WHEN 'mapping' THEN 3
          WHEN 'assertion' THEN 4 ELSE 5 END,
          created_at, proposal_id
        """,
        (proposal_batch_id,),
    ).fetchall()
    if any(item["state"] != "validated" for item in items):
        raise StrategyLibraryError("every proposal must be validated before apply")
    if any(item["resolver_decision"] == "ambiguous" for item in items):
        raise StrategyLibraryError("ambiguous identity proposals require review")
    assessment = connection.execute(
        """
        SELECT assessment.*
        FROM section_assessments assessment
        JOIN processing_units unit
          ON unit.run_id = assessment.run_id
         AND unit.structural_node_id = assessment.structural_node_id
        WHERE unit.unit_id = ?
        """,
        (batch["processing_unit_id"],),
    ).fetchone()
    if assessment is None:
        raise StrategyLibraryError("proposal batch has no validated section assessment")
    if assessment["status"] in {"ambiguous", "failed"}:
        raise StrategyLibraryError(
            f"cannot apply a {assessment['status']} section assessment"
        )
    transaction_id = stable_id("tx", proposal_batch_id, _now())
    applied_at = _now()
    applied: dict[str, dict[str, str]] = {}
    applied_by_canonical_key: dict[str, dict[str, str]] = {}
    connection.execute("BEGIN IMMEDIATE")
    try:
        for item in items:
            payload = json.loads(item["payload_json"])
            kind = item["proposal_kind"]
            if kind == "object":
                result = _apply_object(
                    connection,
                    item["proposal_id"],
                    payload,
                    item["resolver_decision"],
                    item["resolved_target_id"],
                )
                entity_id = result["version_id"]
                applied[item["proposal_id"]] = result
                applied_by_canonical_key[payload["canonical_key"]] = result
                rebuild_search_document(connection, entity_id)
            elif kind == "relationship":
                source = _resolve_version(
                    connection,
                    payload,
                    applied_by_canonical_key,
                    prefix="source_",
                )
                target = _resolve_version(
                    connection,
                    payload,
                    applied_by_canonical_key,
                    prefix="target_",
                )
                source, target = normalize_relation_endpoints(
                    OBJECT_FAMILY,
                    payload["relationship_type"],
                    source,
                    target,
                )
                entity_id = stable_id(
                    "rel",
                    source,
                    target,
                    payload["relationship_type"],
                    payload["claim_type"],
                    payload["summary"],
                )
                endpoint_rows = {
                    row["version_id"]: row
                    for row in connection.execute(
                        """
                        SELECT version_id, retired_at FROM object_versions
                        WHERE version_id IN (?, ?)
                        """,
                        (source, target),
                    )
                }
                if source not in endpoint_rows or target not in endpoint_rows:
                    report = ValidationReport()
                    report.add(
                        "RELATION_ENDPOINT_DOMAIN_INVALID",
                        entity_kind="object_relationship",
                        entity_id=entity_id,
                        path="endpoints",
                        value={"source_version_id": source, "target_version_id": target},
                        rule_id="object.relationship.endpoint",
                        message="A canonical object-version endpoint is missing.",
                    )
                    report.raise_for_errors()
                validate_canonical_relation(
                    family=OBJECT_FAMILY,
                    relation_name=payload["relationship_type"],
                    source_domain="object_version",
                    target_domain="object_version",
                    source_id=source,
                    target_id=target,
                    claim_type=payload["claim_type"],
                    source_retired=endpoint_rows[source]["retired_at"] is not None,
                    target_retired=endpoint_rows[target]["retired_at"] is not None,
                    evidence_anchor_ids=tuple(
                        evidence["anchor_id"] for evidence in payload["evidence"]
                    ),
                    entity_kind="object_relationship",
                    entity_id=entity_id,
                ).raise_for_errors()
                connection.execute(
                    """
                    INSERT OR IGNORE INTO object_relationships(
                        relationship_id, source_version_id, target_version_id,
                        relationship_type, claim_type, summary, confidence
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        source,
                        target,
                        payload["relationship_type"],
                        payload["claim_type"],
                        payload["summary"],
                        payload["confidence"],
                    ),
                )
                for evidence in payload["evidence"]:
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO relationship_evidence(
                            evidence_id, relationship_id, anchor_id, evidence_role,
                            exact_excerpt, confidence, note
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            stable_id(
                                "revi",
                                entity_id,
                                evidence["anchor_id"],
                                evidence["evidence_role"],
                                evidence["exact_excerpt"],
                            ),
                            entity_id,
                            evidence["anchor_id"],
                            evidence["evidence_role"],
                            evidence["exact_excerpt"],
                            evidence["confidence"],
                            evidence["note"],
                        ),
                    )
            elif kind == "position":
                version_id = _resolve_version(
                    connection, payload, applied_by_canonical_key
                )
                normalized_name = normalize_identity(payload["thinker_name"])
                thinker = connection.execute(
                    "SELECT thinker_id FROM thinkers WHERE normalized_name = ?",
                    (normalized_name,),
                ).fetchone()
                thinker_id = thinker["thinker_id"] if thinker else stable_id(
                    "thk", normalized_name
                )
                if thinker is None:
                    connection.execute(
                        """
                        INSERT INTO thinkers(thinker_id, thinker_name, normalized_name)
                        VALUES (?, ?, ?)
                        """,
                        (thinker_id, payload["thinker_name"], normalized_name),
                    )
                entity_id = stable_id(
                    "pos",
                    thinker_id,
                    version_id,
                    payload["stance"],
                    payload["position_summary"],
                    payload.get("observed_at") or "",
                )
                connection.execute(
                    """
                    INSERT INTO thinker_position_assertions(
                        position_assertion_id, thinker_id, object_version_id,
                        stance, position_summary, context_qualifiers_json,
                        confidence, observed_at, observed_at_precision,
                        observed_at_source, valid_from, valid_to,
                        valid_time_precision, valid_time_confidence, review_state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unreviewed')
                    """,
                    (
                        entity_id,
                        thinker_id,
                        version_id,
                        payload["stance"],
                        payload["position_summary"],
                        canonical_json(payload["context_qualifiers"]),
                        payload["confidence"],
                        payload.get("observed_at"),
                        payload.get("observed_at_precision", "unknown"),
                        payload.get("observed_at_source", ""),
                        payload.get("valid_from"),
                        payload.get("valid_to"),
                        payload.get("valid_time_precision", "unknown"),
                        payload.get("valid_time_confidence"),
                    ),
                )
                for evidence in payload["evidence"]:
                    connection.execute(
                        """
                        INSERT INTO thinker_position_evidence(
                            evidence_id, position_assertion_id, anchor_id,
                            support_type, exact_excerpt, confidence, note
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            stable_id(
                                "pevi",
                                entity_id,
                                evidence["anchor_id"],
                                evidence["evidence_role"],
                                evidence["exact_excerpt"],
                            ),
                            entity_id,
                            evidence["anchor_id"],
                            evidence["evidence_role"],
                            evidence["exact_excerpt"],
                            evidence["confidence"],
                            evidence["note"],
                        ),
                    )
            elif kind == "mapping":
                version_id = _resolve_version(
                    connection, payload, applied_by_canonical_key
                )
                entity_id = map_object(
                    connection,
                    object_version_id=version_id,
                    term_version_id=_text(
                        payload.get("term_version_id"), "term_version_id"
                    ),
                    mapping_type=payload["mapping_type"],
                    confidence=payload["confidence"],
                    claim_type=payload["claim_type"],
                    evidence_anchor_id=payload["evidence_anchor_id"],
                )
            elif kind == "assertion":
                entity_id = payload["assertion_id"]
                connection.execute(
                    """
                    INSERT INTO assertions(
                        assertion_id, subject_version_id, predicate,
                        object_ref_kind, object_ref_id, qualifiers_json,
                        confidence, valid_from, valid_to, valid_time_precision,
                        valid_time_confidence, recorded_at, retired_at,
                        retirement_reason, review_state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        payload["subject_version_id"],
                        payload["predicate"],
                        payload["object_ref_kind"],
                        payload["object_ref_id"],
                        canonical_json(payload["qualifiers"]),
                        payload["confidence"],
                        payload["valid_from"],
                        payload["valid_to"],
                        payload["valid_time_precision"],
                        payload["valid_time_confidence"],
                        payload["recorded_at"],
                        payload["retired_at"],
                        payload["retirement_reason"],
                        payload["review_state"],
                    ),
                )
                for evidence in payload["evidence"]:
                    connection.execute(
                        """
                        INSERT INTO assertion_evidence(
                            evidence_id, assertion_id, anchor_id,
                            support_type, exact_excerpt
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            stable_id(
                                "aevi",
                                entity_id,
                                evidence["anchor_id"],
                                evidence["evidence_role"],
                                evidence["exact_excerpt"],
                            ),
                            entity_id,
                            evidence["anchor_id"],
                            evidence["evidence_role"],
                            evidence["exact_excerpt"],
                        ),
                    )
            else:
                earlier = _text(
                    payload.get("earlier_position_assertion_id"),
                    "earlier_position_assertion_id",
                )
                later = _text(
                    payload.get("later_position_assertion_id"),
                    "later_position_assertion_id",
                )
                earlier_row = connection.execute(
                    """
                    SELECT thinker_id, observed_at FROM thinker_position_assertions
                    WHERE position_assertion_id = ?
                    """,
                    (earlier,),
                ).fetchone()
                later_row = connection.execute(
                    """
                    SELECT thinker_id, observed_at FROM thinker_position_assertions
                    WHERE position_assertion_id = ?
                    """,
                    (later,),
                ).fetchone()
                if not earlier_row or not later_row or earlier_row["thinker_id"] != later_row["thinker_id"]:
                    raise StrategyLibraryError(
                        "evolution positions must exist and belong to one thinker"
                    )
                if (
                    earlier_row["observed_at"]
                    and later_row["observed_at"]
                    and earlier_row["observed_at"] > later_row["observed_at"]
                ):
                    raise StrategyLibraryError("evolution position order is invalid")
                entity_id = stable_id(
                    "evo", earlier, later, payload["relation_type"]
                )
                connection.execute(
                    """
                    INSERT INTO thinker_position_relations(
                        evolution_id, earlier_position_assertion_id,
                        later_position_assertion_id, relation_type, summary,
                        confidence
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        earlier,
                        later,
                        payload["relation_type"],
                        payload["summary"],
                        payload["confidence"],
                    ),
                )
                for evidence in payload["evidence"]:
                    connection.execute(
                        """
                        INSERT INTO thinker_position_relation_evidence(
                            evidence_id, evolution_id, anchor_id,
                            support_type, exact_excerpt
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            stable_id(
                                "eevi",
                                entity_id,
                                evidence["anchor_id"],
                                evidence["evidence_role"],
                                evidence["exact_excerpt"],
                            ),
                            entity_id,
                            evidence["anchor_id"],
                            evidence["evidence_role"],
                            evidence["exact_excerpt"],
                        ),
                    )
            _record_application(
                connection,
                proposal_id=item["proposal_id"],
                entity_kind=kind,
                entity_id=entity_id,
                transaction_id=transaction_id,
                applied_at=applied_at,
            )
            connection.execute(
                """
                UPDATE proposal_items
                SET state = 'accepted', applied_at = ?, application_tx_id = ?,
                    resolved_target_id = COALESCE(resolved_target_id, ?)
                WHERE proposal_id = ?
                """,
                (applied_at, transaction_id, entity_id, item["proposal_id"]),
            )
        connection.execute(
            """
            UPDATE proposal_batches
            SET state = 'applied', applied_at = ?, application_tx_id = ?
            WHERE proposal_batch_id = ?
            """,
            (applied_at, transaction_id, proposal_batch_id),
        )
        connection.execute(
            """
            UPDATE processing_units
            SET state = 'completed', lease_owner = NULL,
                lease_expires_at = NULL, last_error = ''
            WHERE unit_id = ? AND state = 'leased'
            """,
            (batch["processing_unit_id"],),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {
        "proposal_batch_id": proposal_batch_id,
        "state": "applied",
        "application_tx_id": transaction_id,
        "applications": _rows_for_batch(connection, proposal_batch_id),
    }


def _rows_for_batch(
    connection: sqlite3.Connection, proposal_batch_id: str
) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in connection.execute(
            """
            SELECT a.* FROM proposal_applications a
            JOIN proposal_items i ON i.proposal_id = a.proposal_id
            WHERE i.proposal_batch_id = ?
            ORDER BY a.applied_at, a.application_id
            """,
            (proposal_batch_id,),
        )
    ]
