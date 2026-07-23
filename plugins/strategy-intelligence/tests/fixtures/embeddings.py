"""Pattern A test fixtures: hardcoded 3D vectors with known cosine relationships.

These vectors are deterministic, zero-dependency, and hand-calculable.
Used by test_embeddings.py and integration tests across all V5 phases.
"""

from __future__ import annotations

import math

# ---------------------------------------------------------------------------
# Fixture vectors — 3D orthogonal-ish with known cosine values
# ---------------------------------------------------------------------------

FIXTURE_VECTORS: dict[str, list[float]] = {
    "query_disruption": [1.0, 0.0, 0.0],
    "obj_high_match": [0.95, 0.31, 0.0],  # cos ≈ 0.95
    "obj_partial_match": [0.7, 0.7, 0.0],  # cos ≈ 0.71
    "obj_no_match": [0.0, 0.0, 1.0],  # cos = 0.0
}

# Pre-computed expected cosine similarities (hand-calculated)
EXPECTED_COSINE: dict[str, float] = {
    "obj_high_match": 0.95 / math.sqrt(0.95**2 + 0.31**2),  # ≈ 0.9507
    "obj_partial_match": 0.7 / math.sqrt(0.7**2 + 0.7**2),  # ≈ 0.7071
    "obj_no_match": 0.0,
}

# Version IDs for DB-backed tests
FIXTURE_VERSION_IDS: dict[str, str] = {
    "obj_high_match": "ver-high-001",
    "obj_partial_match": "ver-partial-002",
    "obj_no_match": "ver-nomatch-003",
}

# Term version IDs for ontology embedding tests
FIXTURE_TERM_IDS: dict[str, str] = {
    "term_disruption": "tv-disruption-001",
    "term_innovation": "tv-innovation-002",
    "term_unrelated": "tv-unrelated-003",
}

FIXTURE_TERM_VECTORS: dict[str, list[float]] = {
    "term_disruption": [0.9, 0.44, 0.0],  # cos with query ≈ 0.90
    "term_innovation": [0.8, 0.6, 0.0],  # cos with query ≈ 0.80
    "term_unrelated": [0.0, 0.0, 1.0],  # cos with query = 0.0
}
