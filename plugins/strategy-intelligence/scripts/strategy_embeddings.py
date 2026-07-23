"""Shared embedding infrastructure for Strategy Intelligence.

Optional dependency: sentence-transformers + torch + numpy.
Without these, all functions return None/[] and callers degrade gracefully.
The core plugin remains zero-dependency; embedding support is additive.
"""

from __future__ import annotations

import math
import sqlite3
import struct
from typing import Any

# ---------------------------------------------------------------------------
# Optional dependency detection
# ---------------------------------------------------------------------------

_EMBEDDINGS_AVAILABLE = False
try:
    from sentence_transformers import SentenceTransformer  # noqa: F401
    import numpy as np  # noqa: F401

    _EMBEDDINGS_AVAILABLE = True
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Model registry — pinned to HuggingFace commit hashes via revision
# ---------------------------------------------------------------------------

MODEL_REGISTRY: dict[str, dict[str, Any]] = {
    "bge-m3": {
        "hf_id": "BAAI/bge-m3",
        "revision": "5617a9f61b028005a4858fdac845db406aefb181",
        "dimensions": 1024,
    },
    "minilm": {
        "hf_id": "sentence-transformers/all-MiniLM-L6",
        "revision": "e4ce9877abf3edfe10b0d82785e83bdcb973e22e",
        "dimensions": 384,
    },
}

_model_cache: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def embeddings_available() -> bool:
    """Return True if sentence-transformers + numpy are importable."""
    return _EMBEDDINGS_AVAILABLE


def model_identifier(model_key: str) -> str:
    """Return 'hf_id@revision' string for DB embedding_model field."""
    entry = MODEL_REGISTRY[model_key]
    return f"{entry['hf_id']}@{entry['revision']}"


def compute_embedding(text: str, model_key: str) -> list[float] | None:
    """Compute a single embedding vector. Returns None if unavailable."""
    if not _EMBEDDINGS_AVAILABLE:
        return None
    model = _get_model(model_key)
    vec = model.encode(text, normalize_embeddings=True)
    return vec.tolist()


def compute_embeddings_batch(
    texts: list[str], model_key: str
) -> list[list[float]] | None:
    """Compute embeddings for multiple texts. Returns None if unavailable."""
    if not _EMBEDDINGS_AVAILABLE:
        return None
    model = _get_model(model_key)
    vecs = model.encode(texts, normalize_embeddings=True)
    return [v.tolist() for v in vecs]


def serialize_vector(vec: list[float]) -> bytes:
    """Serialize a float vector to a compact binary blob (little-endian f32)."""
    return struct.pack(f"<{len(vec)}f", *vec)


def deserialize_vector(blob: bytes) -> list[float]:
    """Deserialize a binary blob back to a float vector."""
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob))


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two vectors.

    Uses numpy when available, pure Python fallback otherwise.
    """
    if _EMBEDDINGS_AVAILABLE:
        a = np.asarray(vec_a, dtype=np.float32)
        b = np.asarray(vec_b, dtype=np.float32)
        norm_a = float(np.linalg.norm(a))
        norm_b = float(np.linalg.norm(b))
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return float(np.dot(a, b) / (norm_a * norm_b))
    # Pure Python fallback
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def cosine_topk(
    query_vec: list[float],
    candidates: dict[str, list[float]],
    k: int,
) -> list[tuple[str, float]]:
    """Return top-k (version_id, score) pairs by cosine similarity.

    Uses numpy dot product when available, pure Python fallback otherwise.
    Results sorted descending by score.
    """
    if not candidates:
        return []
    if _EMBEDDINGS_AVAILABLE:
        q = np.asarray(query_vec, dtype=np.float32)
        norm_q = float(np.linalg.norm(q))
        if norm_q == 0.0:
            return []
        scored: list[tuple[str, float]] = []
        for vid, vec in candidates.items():
            c = np.asarray(vec, dtype=np.float32)
            norm_c = float(np.linalg.norm(c))
            if norm_c == 0.0:
                continue
            score = float(np.dot(q, c) / (norm_q * norm_c))
            scored.append((vid, score))
    else:
        scored = []
        for vid, vec in candidates.items():
            score = cosine_similarity(query_vec, vec)
            if score != 0.0 or any(v != 0.0 for v in vec):
                scored.append((vid, score))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:k]


def load_object_vectors(
    connection: sqlite3.Connection, model_key: str
) -> dict[str, list[float]]:
    """Load all object embedding vectors for a given model from the DB.

    Returns {version_id: vector} dict. Empty dict if no vectors stored.
    """
    identifier = model_identifier(model_key)
    rows = connection.execute(
        "SELECT version_id, vector_blob FROM object_embeddings "
        "WHERE embedding_model = ?",
        (identifier,),
    ).fetchall()
    result: dict[str, list[float]] = {}
    for row in rows:
        vid = row["version_id"] if isinstance(row, sqlite3.Row) else row[0]
        blob = row["vector_blob"] if isinstance(row, sqlite3.Row) else row[1]
        result[vid] = deserialize_vector(blob)
    return result


def load_term_vectors(
    connection: sqlite3.Connection, model_key: str
) -> dict[str, list[float]]:
    """Load all ontology term embedding vectors for a given model.

    Returns {term_version_id: vector} dict. Empty dict if no vectors stored.
    """
    identifier = model_identifier(model_key)
    rows = connection.execute(
        "SELECT term_version_id, vector_blob FROM ontology_term_embeddings "
        "WHERE embedding_model = ?",
        (identifier,),
    ).fetchall()
    result: dict[str, list[float]] = {}
    for row in rows:
        tid = (
            row["term_version_id"] if isinstance(row, sqlite3.Row) else row[0]
        )
        blob = row["vector_blob"] if isinstance(row, sqlite3.Row) else row[1]
        result[tid] = deserialize_vector(blob)
    return result


def load_single_vector(
    connection: sqlite3.Connection, version_id: str, model_key: str
) -> list[float] | None:
    """Load a single object embedding vector by version_id.

    Returns None if not found.
    """
    identifier = model_identifier(model_key)
    row = connection.execute(
        "SELECT vector_blob FROM object_embeddings "
        "WHERE version_id = ? AND embedding_model = ?",
        (version_id, identifier),
    ).fetchone()
    if row is None:
        return None
    blob = row["vector_blob"] if isinstance(row, sqlite3.Row) else row[0]
    return deserialize_vector(blob)


def store_object_embedding(
    connection: sqlite3.Connection,
    version_id: str,
    model_key: str,
    vec: list[float],
    document_sha256: str,
) -> None:
    """Store (upsert) an object embedding vector in the DB."""
    identifier = model_identifier(model_key)
    dimensions = len(vec)
    blob = serialize_vector(vec)
    connection.execute(
        """
        INSERT INTO object_embeddings
            (version_id, embedding_model, dimensions, document_sha256, vector_blob)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(version_id, embedding_model)
        DO UPDATE SET
            dimensions = excluded.dimensions,
            document_sha256 = excluded.document_sha256,
            vector_blob = excluded.vector_blob,
            created_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """,
        (version_id, identifier, dimensions, document_sha256, blob),
    )


def store_term_embedding(
    connection: sqlite3.Connection,
    term_version_id: str,
    model_key: str,
    vec: list[float],
) -> None:
    """Store (upsert) an ontology term embedding vector in the DB."""
    identifier = model_identifier(model_key)
    dimensions = len(vec)
    blob = serialize_vector(vec)
    connection.execute(
        """
        INSERT INTO ontology_term_embeddings
            (term_version_id, embedding_model, dimensions, vector_blob)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(term_version_id, embedding_model)
        DO UPDATE SET
            dimensions = excluded.dimensions,
            vector_blob = excluded.vector_blob,
            created_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """,
        (term_version_id, identifier, dimensions, blob),
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _get_model(model_key: str) -> Any:
    """Lazily load and cache a SentenceTransformer model."""
    if model_key in _model_cache:
        return _model_cache[model_key]
    entry = MODEL_REGISTRY[model_key]
    model = SentenceTransformer(
        entry["hf_id"],
        revision=entry["revision"],
    )
    _model_cache[model_key] = model
    return model
