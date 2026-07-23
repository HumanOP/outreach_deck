"""Deterministic hybrid retrieval primitives for Strategy Intelligence.

The module deliberately separates candidate generation from reranking:
exact/alias, FTS5/BM25, and ontology mappings may introduce candidates; graph
signals may only rerank that direct candidate set.  This prevents graph growth
from turning broad hubs into accidental answers.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import PurePosixPath
from time import perf_counter
from typing import Any, Callable, Iterable, Mapping, Sequence

from strategy_relation_semantics import (
    OBJECT_FAMILY,
    RELATION_REGISTRY,
    qualify_relation,
)

try:
    from strategy_embeddings import (
        compute_embedding,
        cosine_topk,
        embeddings_available,
        load_object_vectors,
    )
except ImportError:  # pragma: no cover - packaging edge case
    embeddings_available = lambda: False  # noqa: E731
    compute_embedding = None  # type: ignore[assignment]
    cosine_topk = None  # type: ignore[assignment]
    load_object_vectors = None  # type: ignore[assignment]

SCORING_CONFIG_VERSION = "rrf-1"
RERANKER_CONFIG_VERSION = "bounded-graph-1"
CONTEXT_PACKER_VERSION = "object-card-1"
TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)
GRAPH_RELATION_WEIGHTS = {
    qualify_relation(OBJECT_FAMILY, "example_of"): 0.65,
    qualify_relation(OBJECT_FAMILY, "qualifies"): 0.55,
    qualify_relation(OBJECT_FAMILY, "related_to"): 0.35,
    qualify_relation(OBJECT_FAMILY, "supersedes"): 0.2,
    qualify_relation(OBJECT_FAMILY, "anti_example_of"): -0.35,
    qualify_relation(OBJECT_FAMILY, "fails_when"): -0.30,
    qualify_relation(OBJECT_FAMILY, "contradicts"): -0.45,
}
if not set(GRAPH_RELATION_WEIGHTS) <= set(RELATION_REGISTRY):
    raise RuntimeError("retrieval graph weights drifted from relation registry")


class RetrievalError(ValueError):
    """Raised when retrieval configuration or persisted traces are invalid."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    return f"{prefix}_{sha256_text(chr(0).join(str(part) for part in parts))[:length]}"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _portable_source_href(
    stored_path: Any, start_element_id: Any
) -> tuple[str | None, str | None]:
    if not isinstance(stored_path, str) or not stored_path:
        return None, "Canonical source path is unavailable."
    path = PurePosixPath(stored_path)
    if (
        path.is_absolute()
        or ".." in path.parts
        or path.suffix.casefold() != ".html"
        or "\\" in stored_path
        or ":" in stored_path
        or "?" in stored_path
        or "#" in stored_path
    ):
        return None, "Canonical source path is not a trusted relative HTML path."
    if not isinstance(start_element_id, str) or not start_element_id:
        return None, "Evidence element ID is unavailable."
    return f"{path.as_posix()}#{start_element_id}", None


def _row_dicts(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    columns = [item[0] for item in cursor.description or ()]
    return [
        dict(row) if isinstance(row, sqlite3.Row) else dict(zip(columns, row))
        for row in cursor.fetchall()
    ]


def _bounded_int(value: Any, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RetrievalError(f"{field} must be an integer")
    if not minimum <= value <= maximum:
        raise RetrievalError(f"{field} must be between {minimum} and {maximum}")
    return value


def _score(value: Any, field: str = "score") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RetrievalError(f"{field} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise RetrievalError(f"{field} must be finite")
    return result


def _normalize_key(value: str) -> str:
    return " ".join(TOKEN_RE.findall(value.casefold()))


def _fts_query(query: str) -> str:
    tokens = TOKEN_RE.findall(query.casefold())
    if not tokens:
        raise RetrievalError("query must contain searchable text")
    # Quoted tokens make arbitrary user punctuation inert while OR preserves recall.
    return " OR ".join(f'"{token.replace(chr(34), chr(34) * 2)}"' for token in tokens)


def upsert_search_document(
    connection: sqlite3.Connection,
    *,
    version_id: str,
    title_text: str,
    principle_text: str,
    mechanism_text: str = "",
    applicability_text: str = "",
    limitation_text: str = "",
    aliases_text: str = "",
    evidence_text: str = "",
    ontology_text: str = "",
) -> str:
    """Write the deterministic search projection and synchronize its FTS row."""

    fields = {
        "title_text": title_text,
        "principle_text": principle_text,
        "mechanism_text": mechanism_text,
        "applicability_text": applicability_text,
        "limitation_text": limitation_text,
        "aliases_text": aliases_text,
        "evidence_text": evidence_text,
        "ontology_text": ontology_text,
    }
    if not isinstance(version_id, str) or not version_id.strip():
        raise RetrievalError("version_id must be a non-empty string")
    if any(not isinstance(value, str) for value in fields.values()):
        raise RetrievalError("search document fields must be strings")
    document_sha256 = sha256_text(canonical_json(fields))
    search_text = "\n".join(value for value in fields.values() if value)
    connection.execute(
        """
        INSERT INTO object_search_documents(
            version_id, document_sha256, title_text, principle_text,
            mechanism_text, applicability_text, limitation_text,
            aliases_text, evidence_text, ontology_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(version_id) DO UPDATE SET
            document_sha256 = excluded.document_sha256,
            title_text = excluded.title_text,
            principle_text = excluded.principle_text,
            mechanism_text = excluded.mechanism_text,
            applicability_text = excluded.applicability_text,
            limitation_text = excluded.limitation_text,
            aliases_text = excluded.aliases_text,
            evidence_text = excluded.evidence_text,
            ontology_text = excluded.ontology_text
        """,
        (
            version_id,
            document_sha256,
            fields["title_text"],
            fields["principle_text"],
            fields["mechanism_text"],
            fields["applicability_text"],
            fields["limitation_text"],
            fields["aliases_text"],
            fields["evidence_text"],
            fields["ontology_text"],
        ),
    )
    connection.execute(
        "DELETE FROM object_search_fts WHERE version_id = ?", (version_id,)
    )
    connection.execute(
        "INSERT INTO object_search_fts(version_id, search_text) VALUES (?, ?)",
        (version_id, search_text),
    )
    return document_sha256


def rebuild_search_document(
    connection: sqlite3.Connection, version_id: str
) -> str:
    """Rebuild one search document from normalized canonical tables."""

    row = connection.execute(
        """
        SELECT ov.version_id, ov.title, ov.principle, ov.mechanism,
               ov.applicability, ov.contraindications,
               COALESCE((
                   SELECT GROUP_CONCAT(oa.alias_key, ' ')
                   FROM object_aliases oa
                   JOIN knowledge_objects ko2 ON ko2.object_id = oa.object_id
                   WHERE ko2.object_id = ov.object_id
               ), '') AS aliases_text,
               COALESCE((
                   SELECT GROUP_CONCAT(oe.exact_excerpt, ' ')
                   FROM object_evidence oe
                   WHERE oe.version_id = ov.version_id
               ), '') AS evidence_text,
               COALESCE((
                   SELECT GROUP_CONCAT(
                       otv.label || ' ' || otv.definition || ' ' || ot.canonical_key,
                       ' '
                   )
                   FROM object_ontology_mappings oom
                   JOIN ontology_term_versions otv
                     ON otv.term_version_id = oom.term_version_id
                   JOIN ontology_terms ot ON ot.term_id = otv.term_id
                   WHERE oom.object_version_id = ov.version_id
               ), '') AS ontology_text
        FROM object_versions ov
        WHERE ov.version_id = ?
        """,
        (version_id,),
    ).fetchone()
    if not row:
        raise RetrievalError(f"unknown object version: {version_id}")
    columns = [
        item[0]
        for item in connection.execute(
            """
            SELECT ov.version_id, ov.title, ov.principle, ov.mechanism,
                   ov.applicability, ov.contraindications, '' AS aliases_text,
                   '' AS evidence_text, '' AS ontology_text
            FROM object_versions ov LIMIT 0
            """
        ).description
    ]
    record = dict(row) if isinstance(row, sqlite3.Row) else dict(zip(columns, row))
    return upsert_search_document(
        connection,
        version_id=str(record["version_id"]),
        title_text=str(record["title"]),
        principle_text=str(record["principle"]),
        mechanism_text=str(record["mechanism"]),
        applicability_text=str(record["applicability"]),
        limitation_text=str(record["contraindications"]),
        aliases_text=str(record["aliases_text"]),
        evidence_text=str(record["evidence_text"]),
        ontology_text=str(record["ontology_text"]),
    )


def rebuild_search_index(
    connection: sqlite3.Connection, *, current_only: bool = True
) -> int:
    """Refresh search projections deterministically; return indexed row count."""

    if current_only:
        rows = connection.execute(
            """
            SELECT current_version_id
            FROM knowledge_objects
            WHERE current_version_id IS NOT NULL
            ORDER BY current_version_id
            """
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT version_id FROM object_versions ORDER BY version_id"
        ).fetchall()
    for row in rows:
        rebuild_search_document(connection, str(row[0]))
    return len(rows)


def exact_alias_candidates(
    connection: sqlite3.Connection, query: str, *, limit: int = 50
) -> list[dict[str, Any]]:
    """Generate only exact normalized title, key, or alias candidates."""

    _bounded_int(limit, "limit", 1, 500)
    normalized = _normalize_key(query)
    if not normalized:
        return []
    rows = _row_dicts(
        connection.execute(
            """
            SELECT ov.version_id,
                   MAX(
                       CASE
                         WHEN lower(ov.title) = lower(?) THEN 1.0
                         WHEN replace(lower(ko.canonical_key), '-', ' ') = ? THEN 0.98
                         WHEN replace(lower(oa.alias_key), '-', ' ') = ? THEN 0.96
                         ELSE 0.0
                       END
                   ) AS raw_score
            FROM object_versions ov
            JOIN knowledge_objects ko ON ko.object_id = ov.object_id
            LEFT JOIN object_aliases oa ON oa.object_id = ko.object_id
            WHERE ko.current_version_id = ov.version_id
              AND (
                  lower(ov.title) = lower(?)
                  OR replace(lower(ko.canonical_key), '-', ' ') = ?
                  OR replace(lower(oa.alias_key), '-', ' ') = ?
              )
            GROUP BY ov.version_id
            ORDER BY raw_score DESC, ov.version_id
            LIMIT ?
            """,
            (query.strip(), normalized, normalized, query.strip(), normalized, normalized, limit),
        )
    )
    for rank, row in enumerate(rows, 1):
        row["rank"] = rank
        row["signal_type"] = "exact_alias"
    return rows


def lexical_candidates(
    connection: sqlite3.Connection, query: str, *, limit: int = 50
) -> list[dict[str, Any]]:
    """Generate FTS5 candidates ranked by SQLite BM25."""

    _bounded_int(limit, "limit", 1, 500)
    rows = _row_dicts(
        connection.execute(
            """
            SELECT version_id, bm25(object_search_fts) AS bm25_score
            FROM object_search_fts
            WHERE object_search_fts MATCH ?
            ORDER BY bm25_score, version_id
            LIMIT ?
            """,
            (_fts_query(query), limit),
        )
    )
    for rank, row in enumerate(rows, 1):
        bm25_score = float(row["bm25_score"])
        # FTS5 returns smaller values for better matches. Rank, not magnitude,
        # is the cross-signal contract; raw_score remains useful in traces.
        row["raw_score"] = -bm25_score
        row["rank"] = rank
        row["signal_type"] = "bm25"
    return rows


def vector_candidates(
    connection: sqlite3.Connection,
    query: str,
    *,
    model_key: str = "bge-m3",
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Generate candidates via embedding cosine similarity (signal).

    Returns [] gracefully when embeddings are unavailable or no vectors
    are stored.  Each result dict carries version_id, score, rank, and
    signal_type for downstream RRF fusion.
    """

    if not embeddings_available():
        return []
    query_vec = compute_embedding(query, model_key)
    if query_vec is None:
        return []
    stored = load_object_vectors(connection, model_key)
    if not stored:
        return []
    topk = cosine_topk(query_vec, stored, limit)
    rows: list[dict[str, Any]] = []
    for rank, (version_id, score) in enumerate(topk, 1):
        rows.append(
            {
                "version_id": version_id,
                "score": score,
                "raw_score": score,
                "rank": rank,
                "signal_type": "vector",
            }
        )
    return rows


def ontology_mapping_candidates(
    connection: sqlite3.Connection,
    query: str,
    *,
    ontology_release_id: str | None = None,
    term_limit: int = 20,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Generate object candidates through explicit versioned ontology mappings."""

    try:
        from strategy_ontology import ontology_candidates
    except ImportError as exc:  # pragma: no cover - packaging misconfiguration
        raise RetrievalError("strategy_ontology is unavailable") from exc
    try:
        terms = ontology_candidates(
            connection,
            query,
            ontology_release_id=ontology_release_id,
            limit=term_limit,
        )
    except Exception:
        # Graceful degradation: no ontology release or schema unavailable.
        return []
    if not terms:
        return []
    term_scores = {
        str(term["term_version_id"]): (
            1.0 if term["exact"] else float(term["lexical_overlap"])
        )
        for term in terms
    }
    placeholders = ",".join("?" for _ in term_scores)
    rows = _row_dicts(
        connection.execute(
            f"""
            SELECT oom.object_version_id AS version_id, oom.term_version_id,
                   oom.mapping_type, oom.confidence
            FROM object_ontology_mappings oom
            JOIN knowledge_objects ko
              ON ko.current_version_id = oom.object_version_id
            WHERE oom.term_version_id IN ({placeholders})
            ORDER BY oom.object_version_id, oom.term_version_id
            """,
            tuple(sorted(term_scores)),
        )
    )
    aggregated: dict[str, dict[str, Any]] = {}
    for row in rows:
        version_id = str(row["version_id"])
        contribution = term_scores[str(row["term_version_id"])] * float(
            row["confidence"]
        )
        target = aggregated.setdefault(
            version_id,
            {"version_id": version_id, "raw_score": 0.0, "matched_terms": []},
        )
        target["raw_score"] = max(float(target["raw_score"]), contribution)
        target["matched_terms"].append(str(row["term_version_id"]))
    ranked = sorted(
        aggregated.values(), key=lambda item: (-item["raw_score"], item["version_id"])
    )[:limit]
    for rank, row in enumerate(ranked, 1):
        row["rank"] = rank
        row["signal_type"] = "ontology"
        row["matched_terms"] = sorted(set(row["matched_terms"]))
    return ranked


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[str | Mapping[str, Any]]],
    *,
    weights: Mapping[str, float] | None = None,
    k: int = 60,
) -> list[dict[str, Any]]:
    """Fuse independent rankings with weighted reciprocal rank fusion.

    RRF is not an average rank. Each list contributes ``weight / (k + rank)``;
    missing candidates contribute zero and score magnitudes are intentionally
    ignored because different retrievers are not naturally calibrated.
    """

    _bounded_int(k, "k", 1, 10_000)
    configured_weights = dict(weights or {})
    totals: dict[str, float] = defaultdict(float)
    details: dict[str, dict[str, Any]] = defaultdict(dict)
    for signal_name in sorted(rankings):
        weight = _score(configured_weights.get(signal_name, 1.0), "weight")
        if weight < 0:
            raise RetrievalError("RRF weights cannot be negative")
        seen: set[str] = set()
        for position, item in enumerate(rankings[signal_name], 1):
            version_id = (
                str(item["version_id"]) if isinstance(item, Mapping) else str(item)
            )
            if not version_id or version_id in seen:
                continue
            seen.add(version_id)
            contribution = weight / (k + position)
            totals[version_id] += contribution
            details[version_id][signal_name] = {
                "rank": position,
                "weight": weight,
                "contribution": contribution,
            }
    ranked = sorted(totals, key=lambda item: (-totals[item], item))
    return [
        {
            "version_id": version_id,
            "score": totals[version_id],
            "rank": rank,
            "signals": details[version_id],
        }
        for rank, version_id in enumerate(ranked, 1)
    ]


def calibrated_fusion(
    signal_scores: Mapping[str, Mapping[str, float]],
    *,
    weights: Mapping[str, float] | None = None,
    graph_signal_names: Iterable[str] = ("graph",),
    graph_weight_cap: float = 0.20,
) -> list[dict[str, Any]]:
    """Fuse already calibrated 0..1 signals with a hard graph contribution cap."""

    if not 0.0 <= graph_weight_cap <= 1.0:
        raise RetrievalError("graph_weight_cap must be between 0 and 1")
    graph_names = set(graph_signal_names)
    weights = dict(weights or {})
    candidates = sorted(
        {candidate for values in signal_scores.values() for candidate in values}
    )
    results = []
    for candidate in candidates:
        positive_weight = 0.0
        weighted_total = 0.0
        graph_total = 0.0
        details = {}
        for signal_name in sorted(signal_scores):
            if candidate not in signal_scores[signal_name]:
                continue
            value = _score(signal_scores[signal_name][candidate])
            if not 0.0 <= value <= 1.0:
                raise RetrievalError("calibrated signal scores must be between 0 and 1")
            weight = _score(weights.get(signal_name, 1.0), "weight")
            if weight < 0:
                raise RetrievalError("fusion weights cannot be negative")
            contribution = value * weight
            if signal_name in graph_names:
                graph_total += contribution
            else:
                weighted_total += contribution
                positive_weight += weight
            details[signal_name] = {"score": value, "weight": weight}
        base = weighted_total / positive_weight if positive_weight else 0.0
        graph_boost = min(graph_total, graph_weight_cap)
        final = min(1.0, base + graph_boost)
        results.append(
            {
                "version_id": candidate,
                "score": final,
                "base_score": base,
                "graph_boost": graph_boost,
                "signals": details,
            }
        )
    results.sort(key=lambda item: (-item["score"], item["version_id"]))
    for rank, item in enumerate(results, 1):
        item["rank"] = rank
    return results


def bounded_graph_rerank(
    connection: sqlite3.Connection,
    direct_scores: Mapping[str, float],
    *,
    seed_ids: Sequence[str] | None = None,
    max_hops: int = 2,
    neighbor_cap: int = 12,
    hub_degree: int = 50,
    graph_weight_cap: float = 0.15,
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Rerank direct candidates with a bounded, query-induced graph projection."""

    _bounded_int(max_hops, "max_hops", 1, 2)
    _bounded_int(neighbor_cap, "neighbor_cap", 1, 100)
    _bounded_int(hub_degree, "hub_degree", 2, 100_000)
    if not 0.0 <= graph_weight_cap <= 1.0:
        raise RetrievalError("graph_weight_cap must be between 0 and 1")
    candidates = {str(key): _score(value) for key, value in direct_scores.items()}
    if not candidates:
        return {}, []
    seeds = [item for item in (seed_ids or ()) if item in candidates]
    if not seeds:
        seeds = [
            item[0]
            for item in sorted(candidates.items(), key=lambda pair: (-pair[1], pair[0]))[
                : min(5, len(candidates))
            ]
        ]
    placeholders = ",".join("?" for _ in candidates)
    rows = _row_dicts(
        connection.execute(
            f"""
            SELECT source_version_id, target_version_id, relationship_type,
                   confidence
            FROM object_relationships
            WHERE retired_at IS NULL
              AND source_version_id IN ({placeholders})
              AND target_version_id IN ({placeholders})
            ORDER BY relationship_type, source_version_id, target_version_id
            """,
            tuple(sorted(candidates)) * 2,
        )
    )
    adjacency: dict[str, list[tuple[str, str, float]]] = defaultdict(list)
    for row in rows:
        source = str(row["source_version_id"])
        target = str(row["target_version_id"])
        relation = str(row["relationship_type"])
        confidence = float(row["confidence"])
        adjacency[source].append((target, relation, confidence))
        adjacency[target].append((source, relation, confidence))
    for node in adjacency:
        adjacency[node].sort(key=lambda edge: (-edge[2], edge[1], edge[0]))

    contributions: dict[str, float] = defaultdict(float)
    paths: list[dict[str, Any]] = []
    for seed in sorted(seeds):
        queue = deque([(seed, 0, [seed], 1.0)])
        best_hop = {seed: 0}
        while queue:
            node, hops, path_nodes, path_strength = queue.popleft()
            if hops >= max_hops:
                continue
            degree = len(adjacency.get(node, ()))
            hub_penalty = 1.0 / math.log2(degree + 2)
            if degree >= hub_degree:
                hub_penalty *= hub_degree / degree
            for neighbor, relation, confidence in adjacency.get(node, ())[:neighbor_cap]:
                next_hop = hops + 1
                if neighbor in path_nodes:
                    continue
                qualified_relation = qualify_relation(
                    OBJECT_FAMILY, relation
                )
                if qualified_relation not in RELATION_REGISTRY:
                    continue
                relation_weight = GRAPH_RELATION_WEIGHTS.get(
                    qualified_relation, 0.0
                )
                strength = (
                    path_strength
                    * confidence
                    * relation_weight
                    * hub_penalty
                    * (0.65 ** (next_hop - 1))
                )
                if neighbor != seed:
                    contributions[neighbor] += strength
                    paths.append(
                        {
                            "object_version_id": neighbor,
                            "path": path_nodes + [neighbor],
                            "relationships": [relation],
                            "hops": next_hop,
                            "contribution": strength,
                            "hub_penalty": hub_penalty,
                        }
                    )
                if next_hop < max_hops and best_hop.get(neighbor, max_hops + 1) > next_hop:
                    best_hop[neighbor] = next_hop
                    queue.append(
                        (
                            neighbor,
                            next_hop,
                            path_nodes + [neighbor],
                            abs(strength),
                        )
                    )
    max_positive = max((value for value in contributions.values() if value > 0), default=0)
    reranked = dict(candidates)
    for candidate in candidates:
        contribution = contributions.get(candidate, 0.0)
        if contribution > 0 and max_positive:
            boost = min(graph_weight_cap, graph_weight_cap * contribution / max_positive)
        else:
            boost = max(-graph_weight_cap, contribution * graph_weight_cap)
        reranked[candidate] = candidates[candidate] + boost
    paths.sort(
        key=lambda item: (
            -abs(item["contribution"]),
            item["object_version_id"],
            item["path"],
        )
    )
    return reranked, paths


def mmr_select(
    relevance_scores: Mapping[str, float],
    *,
    similarity: Mapping[tuple[str, str], float]
    | Callable[[str, str], float]
    | None = None,
    limit: int = 5,
    lambda_relevance: float = 0.75,
) -> list[dict[str, Any]]:
    """Select a relevant but non-redundant result set with deterministic MMR."""

    _bounded_int(limit, "limit", 1, 100)
    if not 0.0 <= lambda_relevance <= 1.0:
        raise RetrievalError("lambda_relevance must be between 0 and 1")

    def similarity_value(left: str, right: str) -> float:
        if similarity is None:
            return 0.0
        if callable(similarity):
            value = similarity(left, right)
        else:
            value = similarity.get(
                (left, right), similarity.get((right, left), 0.0)
            )
        return max(0.0, min(1.0, _score(value, "similarity")))

    remaining = {str(key): _score(value) for key, value in relevance_scores.items()}
    selected: list[dict[str, Any]] = []
    while remaining and len(selected) < limit:
        choices = []
        for candidate, relevance in remaining.items():
            redundancy = max(
                (
                    similarity_value(candidate, item["version_id"])
                    for item in selected
                ),
                default=0.0,
            )
            mmr_score = (
                lambda_relevance * relevance
                - (1.0 - lambda_relevance) * redundancy
            )
            choices.append((mmr_score, relevance, candidate, redundancy))
        mmr_score, relevance, candidate, redundancy = max(
            choices, key=lambda item: (item[0], item[1], item[2])
        )
        selected.append(
            {
                "version_id": candidate,
                "mmr_score": mmr_score,
                "relevance_score": relevance,
                "max_similarity": redundancy,
            }
        )
        del remaining[candidate]
    return selected


def ontology_similarity(
    connection: sqlite3.Connection, version_ids: Sequence[str]
) -> dict[tuple[str, str], float]:
    """Compute sparse Jaccard similarity from explicit ontology mappings."""

    if not version_ids:
        return {}
    placeholders = ",".join("?" for _ in version_ids)
    rows = connection.execute(
        f"""
        SELECT object_version_id, term_version_id
        FROM object_ontology_mappings
        WHERE object_version_id IN ({placeholders})
        ORDER BY object_version_id, term_version_id
        """,
        tuple(version_ids),
    )
    terms: dict[str, set[str]] = defaultdict(set)
    for version_id, term_version_id in rows:
        terms[str(version_id)].add(str(term_version_id))
    result: dict[tuple[str, str], float] = {}
    ordered = sorted(set(version_ids))
    for index, left in enumerate(ordered):
        for right in ordered[index + 1 :]:
            union = terms[left] | terms[right]
            result[(left, right)] = (
                len(terms[left] & terms[right]) / len(union) if union else 0.0
            )
    return result


def pack_context(
    connection: sqlite3.Connection,
    ranked_version_ids: Sequence[str],
    *,
    max_characters: int = 12_000,
    evidence_per_object: int = 3,
) -> dict[str, Any]:
    """Pack compact object cards with exact evidence locators."""

    _bounded_int(max_characters, "max_characters", 500, 1_000_000)
    _bounded_int(evidence_per_object, "evidence_per_object", 0, 20)
    cards: list[dict[str, Any]] = []
    used = 0
    excluded: list[dict[str, str]] = []
    for version_id in ranked_version_ids:
        row = connection.execute(
            """
            SELECT ov.version_id, ov.object_id, ov.version_number,
                   ko.object_type, ko.canonical_key, ov.claim_type,
                   ov.title, ov.principle, ov.mechanism,
                   ov.applicability, ov.contraindications, ov.summary,
                   ov.confidence, ov.recorded_at
            FROM object_versions ov
            JOIN knowledge_objects ko ON ko.object_id = ov.object_id
            WHERE ov.version_id = ?
            """,
            (version_id,),
        ).fetchone()
        if not row:
            excluded.append(
                {"version_id": version_id, "reason": "missing_object_version"}
            )
            continue
        columns = [
            "version_id",
            "object_id",
            "version_number",
            "object_type",
            "canonical_key",
            "claim_type",
            "title",
            "principle",
            "mechanism",
            "applicability",
            "contraindications",
            "summary",
            "confidence",
            "recorded_at",
        ]
        card = dict(row) if isinstance(row, sqlite3.Row) else dict(zip(columns, row))
        evidence = _row_dicts(
            connection.execute(
                """
                SELECT oe.evidence_id, oe.anchor_id, oe.evidence_role,
                       oe.exact_excerpt,
                       oe.confidence, oe.note,
                       a.source_revision_id AS revision_id,
                       a.structural_node_id, a.start_char, a.end_char,
                       a.start_element_id, a.end_element_id,
                       a.start_element_offset, a.end_element_offset,
                       a.speaker, a.timestamp_start, a.timestamp_end,
                       r.source_id, r.title AS source_title,
                       r.published_at, r.source_event_at, r.stored_path
                FROM object_evidence oe
                JOIN anchors a ON a.anchor_id = oe.anchor_id
                JOIN source_revisions r
                  ON r.revision_id = a.source_revision_id
                WHERE oe.version_id = ?
                ORDER BY oe.confidence DESC, oe.evidence_id
                LIMIT ?
                """,
                (version_id, evidence_per_object),
            )
        )
        for item in evidence:
            href, unavailable_reason = _portable_source_href(
                item.pop("stored_path", None), item["start_element_id"]
            )
            item["element_locator"] = {
                "start_element_id": item.pop("start_element_id"),
                "start_element_offset": item.pop(
                    "start_element_offset"
                ),
                "end_element_id": item.pop("end_element_id"),
                "end_element_offset": item.pop("end_element_offset"),
            }
            item["portable_href"] = href
            item["portable_href_unavailable_reason"] = unavailable_reason
            item["source_revision_id"] = item.pop("revision_id")
        card["evidence"] = evidence
        encoded = canonical_json(card)
        if used + len(encoded) > max_characters:
            excluded.append({"version_id": version_id, "reason": "context_budget"})
            continue
        cards.append(card)
        used += len(encoded)
    return {
        "cards": cards,
        "used_characters": used,
        "max_characters": max_characters,
        "excluded": excluded,
    }


def persist_retrieval_trace(
    connection: sqlite3.Connection,
    trace: Mapping[str, Any],
    *,
    persist: bool = False,
    max_persisted_runs: int = 200,
) -> dict[str, Any]:
    """Persist a bounded trace only when debugging or bookmarking is requested."""

    query_text = str(trace.get("query_text", "")).strip()
    if not query_text:
        raise RetrievalError("trace query_text is required")
    started_at = str(trace.get("started_at") or utc_now())
    run_id = str(
        trace.get("retrieval_run_id")
        or stable_id("ret", query_text, started_at, trace.get("library_snapshot_sha256", ""))
    )
    if not persist:
        return {"retrieval_run_id": run_id, "persisted": False}
    _bounded_int(max_persisted_runs, "max_persisted_runs", 1, 100_000)
    context = trace.get("context", {})
    if not isinstance(context, Mapping):
        raise RetrievalError("trace context must be an object")
    with connection:
        connection.execute(
            """
            INSERT INTO retrieval_runs(
                retrieval_run_id, query_text, query_sha256, context_json,
                scoring_config_version, ontology_release_id,
                reranker_config_version, context_packer_version,
                library_snapshot_sha256, started_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                query_text,
                sha256_text(query_text),
                canonical_json(dict(context)),
                str(trace.get("scoring_config_version") or SCORING_CONFIG_VERSION),
                trace.get("ontology_release_id"),
                str(trace.get("reranker_config_version") or RERANKER_CONFIG_VERSION),
                str(trace.get("context_packer_version") or CONTEXT_PACKER_VERSION),
                str(trace.get("library_snapshot_sha256") or sha256_text("")),
                started_at,
                str(trace.get("completed_at") or utc_now()),
            ),
        )
        for candidate in trace.get("candidates", ()):
            connection.execute(
                """
                INSERT INTO retrieval_candidates(
                    retrieval_run_id, object_version_id, final_rank, final_score,
                    selected, exclusion_reason
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    candidate["version_id"],
                    candidate.get("final_rank"),
                    candidate.get("final_score"),
                    int(bool(candidate.get("selected", False))),
                    str(candidate.get("exclusion_reason", "")),
                ),
            )
        for signal in trace.get("signals", ()):
            connection.execute(
                """
                INSERT INTO retrieval_signals(
                    retrieval_run_id, object_version_id, signal_type, raw_score,
                    rank, normalized_contribution, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    signal["version_id"],
                    signal["signal_type"],
                    signal.get("raw_score"),
                    signal.get("rank"),
                    float(signal.get("normalized_contribution", 0.0)),
                    canonical_json(signal.get("details", {})),
                ),
            )
        for path in trace.get("paths", ()):
            connection.execute(
                """
                INSERT INTO retrieval_paths(
                    retrieval_run_id, object_version_id, path_json, contribution
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    run_id,
                    path["object_version_id"],
                    canonical_json(path),
                    float(path.get("contribution", 0.0)),
                ),
            )
        prune_retrieval_traces(connection, max_runs=max_persisted_runs)
    return {"retrieval_run_id": run_id, "persisted": True}


def prune_retrieval_traces(
    connection: sqlite3.Connection, *, max_runs: int = 200
) -> int:
    """Delete oldest non-bookmarked traces, cascading bounded trace detail."""

    _bounded_int(max_runs, "max_runs", 1, 100_000)
    rows = connection.execute(
        """
        SELECT retrieval_run_id, context_json
        FROM retrieval_runs
        ORDER BY started_at DESC, retrieval_run_id DESC
        """
    ).fetchall()
    retained_non_bookmarks = 0
    delete_ids = []
    for run_id, context_json in rows:
        try:
            context = json.loads(context_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise RetrievalError(
                f"malformed retrieval context for run {run_id}"
            ) from exc
        if context.get("trace_mode") == "bookmark":
            continue
        retained_non_bookmarks += 1
        if retained_non_bookmarks > max_runs:
            delete_ids.append(str(run_id))
    connection.executemany(
        "DELETE FROM retrieval_runs WHERE retrieval_run_id = ?",
        [(run_id,) for run_id in delete_ids],
    )
    return len(delete_ids)


# ---------------------------------------------------------------------------
# Temporal retrieval post-filter
# ---------------------------------------------------------------------------

TEMPORAL_PATTERNS = [
    (re.compile(r"before (\d{4})"), "before"),
    (re.compile(r"after (\d{4})"), "after"),
    (re.compile(r"around (\d{4})"), "around"),
]


def extract_temporal_from_text(query: str) -> tuple[str | None, str | None]:
    """Regex fallback: extract temporal intent from raw query text.

    Only used when temporal_mode is not provided in structured query.
    Returns (mode, anchor) or (None, None).
    """
    for pattern, mode in TEMPORAL_PATTERNS:
        match = pattern.search(query.lower())
        if match:
            return mode, match.group(1)
    return None, None


def temporal_post_filter(
    connection: sqlite3.Connection,
    candidates: dict[str, float],
    temporal_mode: str | None,
    temporal_anchor: str | None,
) -> dict[str, float]:
    """Apply temporal post-filtering to reranked candidate scores.

    Modes:
    - None: no temporal logic (passthrough)
    - before: keep positions with valid_from < anchor
    - after: keep positions with valid_from >= anchor
    - around: re-rank by temporal proximity score
    - evolution: order by valid_from ASC (timeline)
    - latest: prefer most recent (valid_from DESC)
    - earliest: prefer oldest (valid_from ASC)

    Returns modified scores dict.
    """
    if temporal_mode is None or not candidates:
        return candidates

    version_ids = list(candidates.keys())
    if not version_ids:
        return candidates

    placeholders = ",".join("?" for _ in version_ids)
    rows = connection.execute(
        f"""
        SELECT tpa.object_version_id AS version_id, tpa.valid_from
        FROM thinker_position_assertions tpa
        WHERE tpa.object_version_id IN ({placeholders})
          AND tpa.valid_from IS NOT NULL
        ORDER BY tpa.valid_from
        """,
        version_ids,
    ).fetchall()

    # Build version_id -> earliest valid_from mapping
    temporal_map: dict[str, str] = {}
    for row in rows:
        vid = row["version_id"] if isinstance(row, sqlite3.Row) else row[0]
        vf = row["valid_from"] if isinstance(row, sqlite3.Row) else row[1]
        if vid not in temporal_map:  # keep earliest
            temporal_map[vid] = vf

    if temporal_mode == "before" and temporal_anchor:
        return {
            vid: score
            for vid, score in candidates.items()
            if vid not in temporal_map or temporal_map[vid] < temporal_anchor
        }
    elif temporal_mode == "after" and temporal_anchor:
        return {
            vid: score
            for vid, score in candidates.items()
            if vid not in temporal_map or temporal_map[vid] >= temporal_anchor
        }
    elif temporal_mode == "around" and temporal_anchor:
        anchor_year = int(temporal_anchor[:4])
        result = {}
        for vid, score in candidates.items():
            if vid in temporal_map:
                pos_year = int(temporal_map[vid][:4])
                temporal_score = 1.0 / (1.0 + abs(anchor_year - pos_year))
                result[vid] = score * temporal_score
            else:
                result[vid] = score * 0.5  # penalize undated
        return result
    elif temporal_mode == "evolution":
        # Order by valid_from ASC, boost earlier positions
        dated = [
            (vid, score, temporal_map.get(vid, "9999"))
            for vid, score in candidates.items()
        ]
        dated.sort(key=lambda x: x[2])
        return {vid: score for vid, score, _ in dated}
    elif temporal_mode == "latest":
        # Boost most recent
        dated = [
            (vid, score, temporal_map.get(vid, "0000"))
            for vid, score in candidates.items()
        ]
        dated.sort(key=lambda x: x[2], reverse=True)
        return {vid: score for vid, score, _ in dated}
    elif temporal_mode == "earliest":
        # Boost oldest
        dated = [
            (vid, score, temporal_map.get(vid, "9999"))
            for vid, score in candidates.items()
        ]
        dated.sort(key=lambda x: x[2])
        return {vid: score for vid, score, _ in dated}

    return candidates


def retrieve(
    connection: sqlite3.Connection,
    query: str,
    *,
    limit: int = 5,
    candidate_limit: int = 50,
    ontology_release_id: str | None = None,
    context: Mapping[str, Any] | None = None,
    filters: Mapping[str, Any] | None = None,
    persist_trace: bool = False,
    library_snapshot_sha256: str = "",
    graph_plan: Mapping[str, Any] | None = None,
    temporal_mode: str | None = None,
    temporal_anchor: str | None = None,
) -> dict[str, Any]:
    """Run hybrid retrieval or one explicit constrained graph plan.

    Explicit graph requests never fall through to broader hybrid retrieval.
    Ordinary text retrieval retains the established exact/BM25/ontology/vector,
    RRF/MMR, and bounded graph-reranking pipeline.
    """

    _bounded_int(limit, "limit", 1, 20)
    _bounded_int(candidate_limit, "candidate_limit", limit, 500)
    if graph_plan is not None:
        if not isinstance(graph_plan, Mapping):
            raise RetrievalError("graph_plan must be an object")
        try:
            from strategy_graph_query import execute_graph_plan
        except ImportError as exc:  # pragma: no cover - packaging failure
            raise RetrievalError("strategy_graph_query is unavailable") from exc
        graph_result = execute_graph_plan(connection, graph_plan)
        graph_result.setdefault(
            "ontology_release_id", ontology_release_id
        )
        graph_result.setdefault("diagnostics", [])
        return {
            "query": query,
            "status": graph_result["status"],
            "execution_kind": "graph_plan",
            "hybrid_retrieval_used": False,
            "result_count": len(graph_result["final_result"]),
            "results": [],
            "ranking": [],
            "context_pack": {
                "cards": [],
                "used_characters": 0,
                "max_characters": 0,
                "excluded": [],
            },
            "trace": {
                "retrieval_run_id": None,
                "persisted": False,
                "candidates": [],
                "signals": [],
                "paths": [],
            },
            "graph_result": graph_result,
            "validation": graph_result["validation"],
            "abstention": graph_result["abstention"],
        }
    started_at = utc_now()
    _debug = (context or {}).get("trace_mode") == "debug"
    _timings: dict[str, float] = {}
    _t0 = perf_counter()
    exact = exact_alias_candidates(connection, query, limit=candidate_limit)
    if _debug:
        _timings["exact_alias_ms"] = (perf_counter() - _t0) * 1000
    _t0 = perf_counter()
    lexical = lexical_candidates(connection, query, limit=candidate_limit)
    if _debug:
        _timings["bm25_ms"] = (perf_counter() - _t0) * 1000
    _t0 = perf_counter()
    ontology = ontology_mapping_candidates(
        connection,
        query,
        ontology_release_id=ontology_release_id,
        limit=candidate_limit,
    )
    if _debug:
        _timings["ontology_ms"] = (perf_counter() - _t0) * 1000
    rankings = {"exact_alias": exact, "bm25": lexical, "ontology": ontology}
    _t0 = perf_counter()
    vector = vector_candidates(
        connection, query, model_key="bge-m3", limit=candidate_limit
    )
    if _debug:
        _timings["vector_ms"] = (perf_counter() - _t0) * 1000
    if vector:
        rankings["vector"] = vector
    _t0 = perf_counter()
    fused = reciprocal_rank_fusion(
        rankings,
        weights={"exact_alias": 1.6, "bm25": 1.0, "ontology": 0.9, "vector": 0.8},
    )
    if _debug:
        _timings["rrf_ms"] = (perf_counter() - _t0) * 1000
    filters = dict(filters or {})
    if filters:
        allowed: list[dict[str, Any]] = []
        for item in fused:
            version_id = str(item["version_id"])
            row = connection.execute(
                """
                SELECT ko.object_type, ov.claim_type, ov.confidence
                FROM object_versions ov
                JOIN knowledge_objects ko ON ko.object_id = ov.object_id
                WHERE ov.version_id = ?
                """,
                (version_id,),
            ).fetchone()
            if row is None:
                continue
            object_type, claim_type, confidence = (
                (row["object_type"], row["claim_type"], row["confidence"])
                if isinstance(row, sqlite3.Row)
                else row
            )
            if filters.get("object_types") and object_type not in filters["object_types"]:
                continue
            if filters.get("claim_types") and claim_type not in filters["claim_types"]:
                continue
            if float(confidence) < float(filters.get("min_confidence", 0.0)):
                continue
            thinker_ids = filters.get("thinker_ids") or []
            if thinker_ids:
                placeholders = ",".join("?" for _ in thinker_ids)
                if connection.execute(
                    f"""
                    SELECT 1 FROM thinker_position_assertions
                    WHERE object_version_id = ? AND thinker_id IN ({placeholders})
                    LIMIT 1
                    """,
                    (version_id, *thinker_ids),
                ).fetchone() is None:
                    continue
            term_ids = filters.get("ontology_term_version_ids") or []
            if term_ids:
                placeholders = ",".join("?" for _ in term_ids)
                if connection.execute(
                    f"""
                    SELECT 1 FROM object_ontology_mappings
                    WHERE object_version_id = ?
                      AND term_version_id IN ({placeholders})
                    LIMIT 1
                    """,
                    (version_id, *term_ids),
                ).fetchone() is None:
                    continue
            allowed.append(item)
        fused = allowed
    max_fused_score = max((item["score"] for item in fused), default=1.0)
    direct_scores = {
        item["version_id"]: item["score"] / max_fused_score for item in fused
    }
    reranked_scores, paths = bounded_graph_rerank(connection, direct_scores)
    if _debug:
        _timings["graph_rerank_ms"] = (perf_counter() - _t0) * 1000
    # temporal post-filter (after graph rerank, before MMR)
    _t0 = perf_counter()
    effective_temporal_mode = temporal_mode
    effective_temporal_anchor = temporal_anchor
    if effective_temporal_mode is None:
        # Regex fallback for direct API calls without structured temporal input
        effective_temporal_mode, effective_temporal_anchor = (
            extract_temporal_from_text(query)
        )
    reranked_scores = temporal_post_filter(
        connection, reranked_scores, effective_temporal_mode, effective_temporal_anchor
    )
    if _debug:
        _timings["temporal_ms"] = (perf_counter() - _t0) * 1000
    similarities = ontology_similarity(connection, list(reranked_scores))
    selected = mmr_select(
        reranked_scores,
        similarity=similarities,
        limit=limit,
    )
    selected_ids = [item["version_id"] for item in selected]
    packed = pack_context(connection, selected_ids)
    packed_ids = {
        str(card["version_id"]) for card in packed["cards"]
    }
    response_ranking = [
        item for item in selected if item["version_id"] in packed_ids
    ]
    final_order = sorted(
        reranked_scores, key=lambda item: (-reranked_scores[item], item)
    )
    final_rank = {version_id: rank for rank, version_id in enumerate(final_order, 1)}
    selected_set = set(selected_ids)
    candidates = [
        {
            "version_id": version_id,
            "final_rank": final_rank[version_id],
            "final_score": reranked_scores[version_id],
            "selected": version_id in selected_set,
            "exclusion_reason": "" if version_id in selected_set else "not_selected_by_mmr",
        }
        for version_id in final_order
    ]
    fused_by_id = {item["version_id"]: item for item in fused}
    signals = []
    for signal_name, ranking in rankings.items():
        for item in ranking:
            version_id = str(item["version_id"])
            contribution = (
                fused_by_id.get(version_id, {})
                .get("signals", {})
                .get(signal_name, {})
                .get("contribution", 0.0)
            )
            signals.append(
                {
                    "version_id": version_id,
                    "signal_type": signal_name,
                    "raw_score": item.get("raw_score"),
                    "rank": item.get("rank"),
                    "normalized_contribution": contribution,
                    "details": {
                        key: value
                        for key, value in item.items()
                        if key not in {"version_id", "raw_score", "rank", "signal_type"}
                    },
                }
            )
    trace = {
        "query_text": query,
        "context": dict(context or {}),
        "ontology_release_id": ontology_release_id,
        "library_snapshot_sha256": library_snapshot_sha256 or sha256_text(""),
        "started_at": started_at,
        "completed_at": utc_now(),
        "candidates": candidates,
        "signals": signals,
        "paths": paths,
    }
    if _debug and _timings:
        trace["timings"] = _timings
    trace_state = persist_retrieval_trace(
        connection, trace, persist=persist_trace
    )
    return {
        "query": query,
        "status": "ok",
        "execution_kind": "hybrid_retrieval",
        "hybrid_retrieval_used": True,
        "result_count": len(packed["cards"]),
        "results": packed["cards"],
        "ranking": response_ranking,
        "context_pack": packed,
        "trace": {
            **trace_state,
            "candidates": candidates,
            "signals": signals,
            "paths": paths,
        },
        "graph_result": None,
        "validation": None,
        "abstention": None,
    }


__all__ = [
    "CONTEXT_PACKER_VERSION",
    "RERANKER_CONFIG_VERSION",
    "SCORING_CONFIG_VERSION",
    "RetrievalError",
    "bounded_graph_rerank",
    "calibrated_fusion",
    "exact_alias_candidates",
    "extract_temporal_from_text",
    "lexical_candidates",
    "mmr_select",
    "ontology_mapping_candidates",
    "ontology_similarity",
    "pack_context",
    "persist_retrieval_trace",
    "prune_retrieval_traces",
    "rebuild_search_document",
    "rebuild_search_index",
    "reciprocal_rank_fusion",
    "retrieve",
    "sha256_text",
    "stable_id",
    "temporal_post_filter",
    "upsert_search_document",
    "vector_candidates",
]
