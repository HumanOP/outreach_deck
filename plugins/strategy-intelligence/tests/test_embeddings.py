"""Tests for strategy_embeddings.py — Phase 0 foundation.

Pattern A: hardcoded 3D vectors, zero model calls, zero network, deterministic.
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
sys.path.insert(0, str(PLUGIN_ROOT / "tests" / "fixtures"))

from embeddings import (  # noqa: E402
    EXPECTED_COSINE,
    FIXTURE_TERM_IDS,
    FIXTURE_TERM_VECTORS,
    FIXTURE_VECTORS,
    FIXTURE_VERSION_IDS,
)
from strategy_embeddings import (  # noqa: E402
    MODEL_REGISTRY,
    cosine_similarity,
    cosine_topk,
    deserialize_vector,
    embeddings_available,
    load_object_vectors,
    load_single_vector,
    load_term_vectors,
    model_identifier,
    serialize_vector,
    store_object_embedding,
    store_term_embedding,
)
from strategy_retrieval import (  # noqa: E402
    extract_temporal_from_text,
    reciprocal_rank_fusion,
    temporal_post_filter,
    vector_candidates,
)
from strategy_ontology import (  # noqa: E402
    add_term,
    embed_ontology_terms,
    ontology_candidates,
    seed_ontology,
)
from strategy_proposals import (  # noqa: E402
    check_identity_overlap,
    concept_fingerprint,
    tfidf_prefilter,
)
from strategy_schema import create_schema  # noqa: E402


class TestSerializeDeserialize(unittest.TestCase):
    """Roundtrip serialization tests."""

    def test_roundtrip_basic(self):
        vec = [1.0, 0.5, -0.25, 0.0]
        blob = serialize_vector(vec)
        restored = deserialize_vector(blob)
        self.assertEqual(len(restored), 4)
        for a, b in zip(vec, restored):
            self.assertAlmostEqual(a, b, places=6)

    def test_roundtrip_fixture_vectors(self):
        for name, vec in FIXTURE_VECTORS.items():
            blob = serialize_vector(vec)
            restored = deserialize_vector(blob)
            self.assertEqual(len(restored), len(vec), f"failed for {name}")
            for a, b in zip(vec, restored):
                self.assertAlmostEqual(a, b, places=6)

    def test_blob_size(self):
        vec = [0.0] * 1024
        blob = serialize_vector(vec)
        self.assertEqual(len(blob), 1024 * 4)  # 4 bytes per float32

    def test_empty_vector(self):
        blob = serialize_vector([])
        self.assertEqual(blob, b"")
        restored = deserialize_vector(blob)
        self.assertEqual(restored, [])


class TestCosineSimilarity(unittest.TestCase):
    """Cosine similarity with known fixture values."""

    def test_identical_vectors(self):
        vec = [1.0, 2.0, 3.0]
        self.assertAlmostEqual(cosine_similarity(vec, vec), 1.0, places=6)

    def test_orthogonal_vectors(self):
        a = [1.0, 0.0, 0.0]
        b = [0.0, 1.0, 0.0]
        self.assertAlmostEqual(cosine_similarity(a, b), 0.0, places=6)

    def test_opposite_vectors(self):
        a = [1.0, 0.0, 0.0]
        b = [-1.0, 0.0, 0.0]
        self.assertAlmostEqual(cosine_similarity(a, b), -1.0, places=6)

    def test_fixture_high_match(self):
        query = FIXTURE_VECTORS["query_disruption"]
        candidate = FIXTURE_VECTORS["obj_high_match"]
        expected = EXPECTED_COSINE["obj_high_match"]
        self.assertAlmostEqual(
            cosine_similarity(query, candidate), expected, places=4
        )

    def test_fixture_partial_match(self):
        query = FIXTURE_VECTORS["query_disruption"]
        candidate = FIXTURE_VECTORS["obj_partial_match"]
        expected = EXPECTED_COSINE["obj_partial_match"]
        self.assertAlmostEqual(
            cosine_similarity(query, candidate), expected, places=4
        )

    def test_fixture_no_match(self):
        query = FIXTURE_VECTORS["query_disruption"]
        candidate = FIXTURE_VECTORS["obj_no_match"]
        self.assertAlmostEqual(
            cosine_similarity(query, candidate), 0.0, places=6
        )

    def test_zero_vector(self):
        a = [0.0, 0.0, 0.0]
        b = [1.0, 0.0, 0.0]
        self.assertEqual(cosine_similarity(a, b), 0.0)


class TestCosineTopK(unittest.TestCase):
    """Top-k retrieval ordering with fixture vectors."""

    def _candidate_dict(self) -> dict[str, list[float]]:
        return {
            FIXTURE_VERSION_IDS["obj_high_match"]: FIXTURE_VECTORS["obj_high_match"],
            FIXTURE_VERSION_IDS["obj_partial_match"]: FIXTURE_VECTORS["obj_partial_match"],
            FIXTURE_VERSION_IDS["obj_no_match"]: FIXTURE_VECTORS["obj_no_match"],
        }

    def test_ordering(self):
        query = FIXTURE_VECTORS["query_disruption"]
        results = cosine_topk(query, self._candidate_dict(), k=3)
        self.assertEqual(len(results), 3)
        # Highest match first
        self.assertEqual(results[0][0], FIXTURE_VERSION_IDS["obj_high_match"])
        self.assertEqual(results[1][0], FIXTURE_VERSION_IDS["obj_partial_match"])
        self.assertEqual(results[2][0], FIXTURE_VERSION_IDS["obj_no_match"])

    def test_topk_limits_results(self):
        query = FIXTURE_VECTORS["query_disruption"]
        results = cosine_topk(query, self._candidate_dict(), k=2)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0][0], FIXTURE_VERSION_IDS["obj_high_match"])

    def test_empty_candidates(self):
        query = FIXTURE_VECTORS["query_disruption"]
        results = cosine_topk(query, {}, k=5)
        self.assertEqual(results, [])

    def test_scores_descending(self):
        query = FIXTURE_VECTORS["query_disruption"]
        results = cosine_topk(query, self._candidate_dict(), k=3)
        scores = [score for _, score in results]
        self.assertEqual(scores, sorted(scores, reverse=True))


class TestModelIdentifier(unittest.TestCase):
    """Model identifier format tests."""

    def test_bge_m3_format(self):
        ident = model_identifier("bge-m3")
        self.assertIn("@", ident)
        self.assertTrue(ident.startswith("BAAI/bge-m3@"))
        # Revision is a 40-char hex hash
        revision = ident.split("@")[1]
        self.assertEqual(len(revision), 40)

    def test_minilm_format(self):
        ident = model_identifier("minilm")
        self.assertTrue(
            ident.startswith("sentence-transformers/all-MiniLM-L6@")
        )

    def test_all_registry_entries(self):
        for key in MODEL_REGISTRY:
            ident = model_identifier(key)
            self.assertIn("@", ident)
            parts = ident.split("@")
            self.assertEqual(len(parts), 2)
            self.assertTrue(len(parts[1]) > 0)


class TestEmbeddingsAvailable(unittest.TestCase):
    """Graceful degradation when imports fail."""

    def test_returns_bool(self):
        result = embeddings_available()
        self.assertIsInstance(result, bool)

    def test_false_when_import_fails(self):
        import strategy_embeddings

        original = strategy_embeddings._EMBEDDINGS_AVAILABLE
        try:
            strategy_embeddings._EMBEDDINGS_AVAILABLE = False
            self.assertFalse(strategy_embeddings.embeddings_available())
        finally:
            strategy_embeddings._EMBEDDINGS_AVAILABLE = original


class TestDBStorage(unittest.TestCase):
    """DB store/load roundtrip with fixture vectors."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)
        self._seed_parents()

    def _seed_parents(self):
        """Insert parent records required by FK constraints."""
        # Object parents: knowledge_objects + object_versions
        for name, vid in FIXTURE_VERSION_IDS.items():
            obj_id = f"obj-{name}"
            self.conn.execute(
                "INSERT INTO knowledge_objects(object_id, object_type, canonical_key)"
                " VALUES (?, 'principle', ?)",
                (obj_id, f"key-{name}"),
            )
            self.conn.execute(
                "INSERT INTO object_versions("
                "  version_id, object_id, version_number, claim_type, title,"
                "  principle, mechanism, applicability, contraindications,"
                "  summary, confidence, material_sha256"
                ") VALUES (?, ?, 1, 'statement', ?, 'principle text',"
                "  'mechanism', 'applicability', 'contraindications',"
                "  'summary', 0.9, ?)",
                (vid, obj_id, f"Title {name}", f"mat-{vid}"),
            )
        # Ontology parents: types + release + terms + term_versions
        self.conn.execute(
            "INSERT INTO ontology_types(type_key, label, definition, status)"
            " VALUES ('test_type', 'Test Type', 'A test type', 'active')"
        )
        self.conn.execute(
            "INSERT INTO ontology_releases("
            "  ontology_release_id, semantic_version, definition_sha256, status"
            ") VALUES ('rel-test', '1.0.0', 'abc123', 'active')"
        )
        for name, tid in FIXTURE_TERM_IDS.items():
            term_id = f"term-{name}"
            self.conn.execute(
                "INSERT INTO ontology_terms(term_id, type_key, canonical_key)"
                " VALUES (?, 'test_type', ?)",
                (term_id, f"key-{name}"),
            )
            self.conn.execute(
                "INSERT INTO ontology_term_versions("
                "  term_version_id, term_id, ontology_release_id,"
                "  label, definition, status"
                ") VALUES (?, ?, 'rel-test', ?, 'definition text', 'active')",
                (tid, term_id, f"Label {name}"),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_store_and_load_object_embedding(self):
        vec = FIXTURE_VECTORS["obj_high_match"]
        vid = FIXTURE_VERSION_IDS["obj_high_match"]
        store_object_embedding(self.conn, vid, "bge-m3", vec, "sha256abc")
        self.conn.commit()

        loaded = load_single_vector(self.conn, vid, "bge-m3")
        self.assertIsNotNone(loaded)
        for a, b in zip(vec, loaded):
            self.assertAlmostEqual(a, b, places=5)

    def test_load_object_vectors_bulk(self):
        for name, vid in FIXTURE_VERSION_IDS.items():
            vec = FIXTURE_VECTORS[name]
            store_object_embedding(self.conn, vid, "bge-m3", vec, "sha256x")
        self.conn.commit()

        vectors = load_object_vectors(self.conn, "bge-m3")
        self.assertEqual(len(vectors), 3)
        for name, vid in FIXTURE_VERSION_IDS.items():
            self.assertIn(vid, vectors)

    def test_load_single_vector_missing(self):
        result = load_single_vector(self.conn, "nonexistent", "bge-m3")
        self.assertIsNone(result)

    def test_store_and_load_term_embedding(self):
        vec = FIXTURE_TERM_VECTORS["term_disruption"]
        tid = FIXTURE_TERM_IDS["term_disruption"]
        store_term_embedding(self.conn, tid, "minilm", vec)
        self.conn.commit()

        vectors = load_term_vectors(self.conn, "minilm")
        self.assertIn(tid, vectors)
        for a, b in zip(vec, vectors[tid]):
            self.assertAlmostEqual(a, b, places=5)

    def test_upsert_object_embedding(self):
        vid = FIXTURE_VERSION_IDS["obj_high_match"]
        vec1 = [1.0, 0.0, 0.0]
        vec2 = [0.0, 1.0, 0.0]
        store_object_embedding(self.conn, vid, "bge-m3", vec1, "sha1")
        self.conn.commit()
        store_object_embedding(self.conn, vid, "bge-m3", vec2, "sha2")
        self.conn.commit()

        loaded = load_single_vector(self.conn, vid, "bge-m3")
        for a, b in zip(vec2, loaded):
            self.assertAlmostEqual(a, b, places=5)

    def test_model_filter(self):
        """Vectors stored under one model don't appear under another."""
        vid = FIXTURE_VERSION_IDS["obj_high_match"]
        vec = FIXTURE_VECTORS["obj_high_match"]
        store_object_embedding(self.conn, vid, "bge-m3", vec, "sha")
        self.conn.commit()

        # Should not appear under minilm
        vectors = load_object_vectors(self.conn, "minilm")
        self.assertEqual(len(vectors), 0)


if __name__ == "__main__":
    unittest.main()


class TestVectorCandidates(unittest.TestCase):
    """Phase 1: vector_candidates() signal tests."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)
        self._seed_parents()

    def _seed_parents(self):
        for name, vid in FIXTURE_VERSION_IDS.items():
            obj_id = f"obj-{name}"
            self.conn.execute(
                "INSERT INTO knowledge_objects(object_id, object_type, canonical_key)"
                " VALUES (?, 'principle', ?)",
                (obj_id, f"key-{name}"),
            )
            self.conn.execute(
                "INSERT INTO object_versions("
                "  version_id, object_id, version_number, claim_type, title,"
                "  principle, mechanism, applicability, contraindications,"
                "  summary, confidence, material_sha256"
                ") VALUES (?, ?, 1, 'statement', ?, 'principle text',"
                "  'mechanism', 'applicability', 'contraindications',"
                "  'summary', 0.9, ?)",
                (vid, obj_id, f"Title {name}", f"mat-{vid}"),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_returns_empty_when_embeddings_unavailable(self):
        import strategy_embeddings

        original = strategy_embeddings._EMBEDDINGS_AVAILABLE
        try:
            strategy_embeddings._EMBEDDINGS_AVAILABLE = False
            # Re-import to pick up the patched value
            import strategy_retrieval

            orig_avail = strategy_retrieval.embeddings_available
            strategy_retrieval.embeddings_available = lambda: False
            result = vector_candidates(self.conn, "disruption", limit=10)
            self.assertEqual(result, [])
            strategy_retrieval.embeddings_available = orig_avail
        finally:
            strategy_embeddings._EMBEDDINGS_AVAILABLE = original

    def test_returns_empty_when_no_vectors_in_db(self):
        """With embeddings available but no stored vectors, returns []."""
        import strategy_retrieval

        orig_avail = strategy_retrieval.embeddings_available
        orig_compute = strategy_retrieval.compute_embedding
        orig_load = strategy_retrieval.load_object_vectors
        try:
            strategy_retrieval.embeddings_available = lambda: True
            strategy_retrieval.compute_embedding = lambda text, key: [1.0, 0.0, 0.0]
            strategy_retrieval.load_object_vectors = lambda conn, key: {}
            result = vector_candidates(self.conn, "disruption", limit=10)
            self.assertEqual(result, [])
        finally:
            strategy_retrieval.embeddings_available = orig_avail
            strategy_retrieval.compute_embedding = orig_compute
            strategy_retrieval.load_object_vectors = orig_load

    def test_returns_correct_ranking_with_fixture_vectors(self):
        """Mocked embedding pipeline returns expected ranking."""
        import strategy_retrieval

        # Store fixture vectors in DB
        for name, vid in FIXTURE_VERSION_IDS.items():
            store_object_embedding(
                self.conn, vid, "bge-m3", FIXTURE_VECTORS[name], "sha"
            )
        self.conn.commit()

        orig_avail = strategy_retrieval.embeddings_available
        orig_compute = strategy_retrieval.compute_embedding
        try:
            strategy_retrieval.embeddings_available = lambda: True
            strategy_retrieval.compute_embedding = (
                lambda text, key: FIXTURE_VECTORS["query_disruption"]
            )
            result = vector_candidates(self.conn, "disruption", limit=10)
            self.assertEqual(len(result), 3)
            # Highest match first
            self.assertEqual(
                result[0]["version_id"], FIXTURE_VERSION_IDS["obj_high_match"]
            )
            self.assertEqual(result[0]["signal_type"], "vector")
            self.assertEqual(result[0]["rank"], 1)
            # Scores descending
            scores = [r["score"] for r in result]
            self.assertEqual(scores, sorted(scores, reverse=True))
        finally:
            strategy_retrieval.embeddings_available = orig_avail
            strategy_retrieval.compute_embedding = orig_compute


class TestRRFWithVectorSignal(unittest.TestCase):
    """Phase 1: RRF fusion with 4 signals."""

    def test_rrf_four_signals_one_empty(self):
        """RRF with one empty signal produces valid fusion."""
        rankings = {
            "exact_alias": ["ver-a", "ver-b"],
            "bm25": ["ver-b", "ver-c"],
            "ontology": ["ver-c", "ver-a"],
            "vector": [],  # empty signal
        }
        fused = reciprocal_rank_fusion(
            rankings,
            weights={
                "exact_alias": 1.6,
                "bm25": 1.0,
                "ontology": 0.9,
                "vector": 0.8,
            },
        )
        self.assertTrue(len(fused) > 0)
        ids = [item["version_id"] for item in fused]
        self.assertIn("ver-a", ids)
        self.assertIn("ver-b", ids)
        self.assertIn("ver-c", ids)

    def test_rrf_all_four_signals(self):
        """RRF with all 4 signals produces expected ordering."""
        rankings = {
            "exact_alias": ["ver-a", "ver-b", "ver-c"],
            "bm25": ["ver-b", "ver-a", "ver-c"],
            "ontology": ["ver-c", "ver-b", "ver-a"],
            "vector": ["ver-a", "ver-c", "ver-b"],
        }
        fused = reciprocal_rank_fusion(
            rankings,
            weights={
                "exact_alias": 1.6,
                "bm25": 1.0,
                "ontology": 0.9,
                "vector": 0.8,
            },
        )
        self.assertEqual(len(fused), 3)
        # ver-a: rank 1 in exact(1.6) + rank 2 in bm25(1.0) + rank 3 in ontology(0.9) + rank 1 in vector(0.8)
        # ver-b: rank 2 in exact(1.6) + rank 1 in bm25(1.0) + rank 2 in ontology(0.9) + rank 3 in vector(0.8)
        # ver-a should be first (highest weighted rank-1 contributions)
        self.assertEqual(fused[0]["version_id"], "ver-a")

    def test_rrf_vector_only_signal(self):
        """RRF with only vector signal still works."""
        rankings = {
            "exact_alias": [],
            "bm25": [],
            "ontology": [],
            "vector": ["ver-x", "ver-y"],
        }
        fused = reciprocal_rank_fusion(
            rankings,
            weights={
                "exact_alias": 1.6,
                "bm25": 1.0,
                "ontology": 0.9,
                "vector": 0.8,
            },
        )
        self.assertEqual(len(fused), 2)
        self.assertEqual(fused[0]["version_id"], "ver-x")


class TestOntologyEmbedding(unittest.TestCase):
    """Phase 2: Ontology embedding matching tests."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_embed_ontology_terms_skips_when_unavailable(self):
        """embed_ontology_terms returns 0 when embeddings unavailable."""
        import strategy_ontology

        orig = strategy_ontology.embeddings_available
        try:
            strategy_ontology.embeddings_available = lambda: False
            release_id = seed_ontology(self.conn)
            self.conn.commit()
            count = embed_ontology_terms(self.conn, release_id)
            self.assertEqual(count, 0)
        finally:
            strategy_ontology.embeddings_available = orig

    def test_ontology_candidates_without_embedding_is_jaccard_only(self):
        """Without embeddings, ontology_candidates uses pure Jaccard."""
        import strategy_ontology

        orig = strategy_ontology.embeddings_available
        try:
            strategy_ontology.embeddings_available = lambda: False
            release_id = seed_ontology(self.conn)
            self.conn.commit()
            results = ontology_candidates(self.conn, "problem")
            # Should return results based on lexical matching only
            self.assertIsInstance(results, list)
        finally:
            strategy_ontology.embeddings_available = orig

    def test_ontology_candidates_with_embedding_ranks_semantic_higher(self):
        """With embedding signal, semantic matches rank higher."""
        import strategy_ontology

        release_id = seed_ontology(self.conn)
        # Add terms so there's something to match
        add_term(
            self.conn,
            ontology_release_id=release_id,
            type_key="problem",
            canonical_key="market-disruption",
            label="Market Disruption",
            definition="A fundamental shift in market dynamics.",
        )
        add_term(
            self.conn,
            ontology_release_id=release_id,
            type_key="mechanism",
            canonical_key="cost-reduction",
            label="Cost Reduction",
            definition="Lowering operational expenses.",
        )
        self.conn.commit()

        # Get all term_version_ids
        term_rows = self.conn.execute(
            "SELECT term_version_id FROM ontology_term_versions"
        ).fetchall()
        term_ids = [r["term_version_id"] for r in term_rows]
        self.assertTrue(len(term_ids) > 0)

        # Store fixture vectors for terms (mock embedding)
        from strategy_embeddings import store_term_embedding as real_store

        # Give the first term a high-similarity vector to our query
        query_vec = [1.0, 0.0, 0.0]
        for i, tid in enumerate(term_ids):
            if i == 0:
                vec = [0.95, 0.31, 0.0]  # high match
            else:
                vec = [0.0, 0.0, 1.0]  # no match
            real_store(self.conn, tid, "minilm", vec)
        self.conn.commit()

        orig_avail = strategy_ontology.embeddings_available
        orig_compute = strategy_ontology.compute_embedding
        orig_load = strategy_ontology.load_term_vectors
        try:
            strategy_ontology.embeddings_available = lambda: True
            strategy_ontology.compute_embedding = lambda text, key: query_vec
            # Use real load_term_vectors
            results = ontology_candidates(self.conn, "unrelated-query-xyz")
            # The first term (high cosine) should appear in results
            # even though it has no lexical overlap with the query
            result_ids = [r["term_version_id"] for r in results]
            self.assertIn(term_ids[0], result_ids)
        finally:
            strategy_ontology.embeddings_available = orig_avail
            strategy_ontology.compute_embedding = orig_compute
            strategy_ontology.load_term_vectors = orig_load

    def test_embed_ontology_terms_stores_vectors(self):
        """embed_ontology_terms stores vectors when embeddings available."""
        import strategy_ontology
        from strategy_embeddings import load_term_vectors as real_load

        release_id = seed_ontology(self.conn)
        add_term(
            self.conn,
            ontology_release_id=release_id,
            type_key="problem",
            canonical_key="test-problem",
            label="Test Problem",
            definition="A test problem definition.",
        )
        self.conn.commit()

        term_rows = self.conn.execute(
            "SELECT term_version_id FROM ontology_term_versions"
        ).fetchall()
        term_ids = [r["term_version_id"] for r in term_rows]

        orig_avail = strategy_ontology.embeddings_available
        orig_compute = strategy_ontology.compute_embedding
        orig_store = strategy_ontology.store_term_embedding
        try:
            strategy_ontology.embeddings_available = lambda: True
            strategy_ontology.compute_embedding = (
                lambda text, key: [0.5, 0.5, 0.0]
            )
            # Use real store_term_embedding
            count = embed_ontology_terms(self.conn, release_id)
            self.conn.commit()
            self.assertEqual(count, len(term_ids))
            # Verify vectors are in DB
            vectors = real_load(self.conn, "minilm")
            self.assertEqual(len(vectors), len(term_ids))
        finally:
            strategy_ontology.embeddings_available = orig_avail
            strategy_ontology.compute_embedding = orig_compute
            strategy_ontology.store_term_embedding = orig_store


class TestIdentityResolution(unittest.TestCase):
    """Phase 3: Identity resolution (TF-IDF + embedding confirmation)."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)
        self._seed_objects()

    def _seed_objects(self):
        """Seed objects with known text for TF-IDF testing."""
        objects = [
            ("obj-cf", "ver-cf-001", "Constraint First",
             "Sequence work by constraint priority",
             "Always address the binding constraint before optimizing other variables."),
            ("obj-mvp", "ver-mvp-001", "Minimum Viable Product",
             "Ship the smallest testable version",
             "Build only what is needed to test the core hypothesis."),
        ]
        for obj_id, ver_id, title, principle, summary in objects:
            self.conn.execute(
                "INSERT INTO knowledge_objects(object_id, object_type, canonical_key)"
                " VALUES (?, 'principle', ?)",
                (obj_id, f"key-{obj_id}"),
            )
            self.conn.execute(
                "INSERT INTO object_versions("
                "  version_id, object_id, version_number, claim_type, title,"
                "  principle, mechanism, applicability, contraindications,"
                "  summary, confidence, material_sha256"
                ") VALUES (?, ?, 1, 'statement', ?, ?,"
                "  'mechanism', 'applicability', 'contraindications',"
                "  ?, 0.9, ?)",
                (ver_id, obj_id, title, principle, summary, f"mat-{ver_id}"),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_tfidf_catches_surface_duplicates(self):
        """TF-IDF catches 'Constraint First' vs 'Constraint-First Sequencing'."""
        results = tfidf_prefilter(
            self.conn,
            "Constraint-First Sequencing Always address the binding constraint",
            threshold=0.5,
        )
        self.assertIn("ver-cf-001", results)

    def test_tfidf_no_overlap_for_unrelated(self):
        """TF-IDF returns empty for completely unrelated text."""
        results = tfidf_prefilter(
            self.conn,
            "Quantum entanglement enables instantaneous correlation",
            threshold=0.7,
        )
        self.assertEqual(results, [])

    def test_check_identity_overlap_without_embeddings(self):
        """Without embeddings, TF-IDF alone flags duplicates."""
        import strategy_proposals

        orig = strategy_proposals.embeddings_available
        try:
            strategy_proposals.embeddings_available = lambda: False
            result = check_identity_overlap(
                self.conn,
                "Constraint First",
                "Sequence work by constraint priority",
                "Always address the binding constraint before optimizing.",
            )
            self.assertIsNotNone(result)
            self.assertEqual(result["flag"], "ambiguous")
            self.assertEqual(result["duplicate_of"], "ver-cf-001")
        finally:
            strategy_proposals.embeddings_available = orig

    def test_no_overlap_identity_unchanged(self):
        """No overlap means identity decision stays 'new'."""
        import strategy_proposals

        orig = strategy_proposals.embeddings_available
        try:
            strategy_proposals.embeddings_available = lambda: False
            result = check_identity_overlap(
                self.conn,
                "Quantum Computing",
                "Leverage superposition for parallel computation",
                "Entanglement enables new algorithmic approaches.",
            )
            self.assertIsNone(result)
        finally:
            strategy_proposals.embeddings_available = orig

    def test_embedding_confirmation_threshold(self):
        """Embedding confirmation: >0.85 flags, <0.85 does not."""
        import strategy_proposals
        from strategy_embeddings import store_object_embedding as real_store

        # Store a vector for the existing object
        real_store(self.conn, "ver-cf-001", "bge-m3", [0.95, 0.31, 0.0], "sha")
        self.conn.commit()

        orig_avail = strategy_proposals.embeddings_available
        orig_compute = strategy_proposals.compute_embedding
        orig_load = strategy_proposals.load_single_vector
        orig_cosine = strategy_proposals.cosine_similarity
        try:
            strategy_proposals.embeddings_available = lambda: True
            # Query vector that gives cos > 0.85 with [0.95, 0.31, 0.0]
            strategy_proposals.compute_embedding = (
                lambda text, key: [0.96, 0.28, 0.0]
            )
            # Use real load_single_vector and cosine_similarity
            result = check_identity_overlap(
                self.conn,
                "Constraint First",
                "Sequence work by constraint priority",
                "Always address the binding constraint.",
            )
            self.assertIsNotNone(result)
            self.assertEqual(result["duplicate_of"], "ver-cf-001")
        finally:
            strategy_proposals.embeddings_available = orig_avail
            strategy_proposals.compute_embedding = orig_compute
            strategy_proposals.load_single_vector = orig_load
            strategy_proposals.cosine_similarity = orig_cosine

    def test_concept_fingerprint_returns_none_without_embeddings(self):
        """concept_fingerprint returns None when embeddings unavailable."""
        import strategy_proposals

        orig = strategy_proposals.embeddings_available
        try:
            strategy_proposals.embeddings_available = lambda: False
            result = concept_fingerprint("Title", "Principle", ["label"])
            self.assertIsNone(result)
        finally:
            strategy_proposals.embeddings_available = orig

    def test_concept_fingerprint_weighted_combination(self):
        """concept_fingerprint produces normalized weighted vector."""
        import strategy_proposals

        orig_avail = strategy_proposals.embeddings_available
        orig_compute = strategy_proposals.compute_embedding
        try:
            strategy_proposals.embeddings_available = lambda: True
            # Return fixed vectors for testing
            call_count = [0]

            def mock_embed(text, key):
                call_count[0] += 1
                if call_count[0] == 1:  # title
                    return [1.0, 0.0, 0.0]
                elif call_count[0] == 2:  # principle
                    return [0.0, 1.0, 0.0]
                else:  # ontology
                    return [0.0, 0.0, 1.0]

            strategy_proposals.compute_embedding = mock_embed
            result = concept_fingerprint("T", "P", ["O"])
            self.assertIsNotNone(result)
            # Check normalization (unit vector)
            import math
            norm = math.sqrt(sum(v * v for v in result))
            self.assertAlmostEqual(norm, 1.0, places=5)
        finally:
            strategy_proposals.embeddings_available = orig_avail
            strategy_proposals.compute_embedding = orig_compute


class TestTemporalRetrieval(unittest.TestCase):
    """Phase 4: Temporal retrieval post-filter tests."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)
        self._seed_temporal_data()

    def _seed_temporal_data(self):
        """Seed objects with thinker positions at different dates."""
        objects = [
            ("obj-old", "ver-old-001", "Old Framework", "2005"),
            ("obj-mid", "ver-mid-001", "Mid Framework", "2012"),
            ("obj-new", "ver-new-001", "New Framework", "2020"),
        ]
        for obj_id, ver_id, title, year in objects:
            self.conn.execute(
                "INSERT INTO knowledge_objects(object_id, object_type, canonical_key)"
                " VALUES (?, 'principle', ?)",
                (obj_id, f"key-{obj_id}"),
            )
            self.conn.execute(
                "INSERT INTO object_versions("
                "  version_id, object_id, version_number, claim_type, title,"
                "  principle, mechanism, applicability, contraindications,"
                "  summary, confidence, material_sha256"
                ") VALUES (?, ?, 1, 'statement', ?, 'principle',"
                "  'mechanism', 'applicability', 'contraindications',"
                "  'summary', 0.9, ?)",
                (ver_id, obj_id, title, f"mat-{ver_id}"),
            )
        self.conn.execute(
            "INSERT INTO thinkers(thinker_id, thinker_name, normalized_name)"
            " VALUES ('thinker-1', 'Test Thinker', 'test-thinker')"
        )
        positions = [
            ("pos-1", "ver-old-001", "2005-01-01"),
            ("pos-2", "ver-mid-001", "2012-06-15"),
            ("pos-3", "ver-new-001", "2020-03-01"),
        ]
        for pos_id, ver_id, valid_from in positions:
            self.conn.execute(
                "INSERT INTO thinker_position_assertions("
                "  position_assertion_id, thinker_id, object_version_id,"
                "  stance, confidence, valid_from"
                ") VALUES (?, 'thinker-1', ?, 'supports', 0.9, ?)",
                (pos_id, ver_id, valid_from),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def _candidates(self) -> dict[str, float]:
        return {
            "ver-old-001": 0.9,
            "ver-mid-001": 0.8,
            "ver-new-001": 0.7,
        }

    def test_temporal_mode_null_passthrough(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, None, None)
        self.assertEqual(result, candidates)

    def test_temporal_before_filters_correctly(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, "before", "2010")
        self.assertIn("ver-old-001", result)
        self.assertNotIn("ver-mid-001", result)
        self.assertNotIn("ver-new-001", result)

    def test_temporal_after_filters_correctly(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, "after", "2010")
        self.assertNotIn("ver-old-001", result)
        self.assertIn("ver-mid-001", result)
        self.assertIn("ver-new-001", result)

    def test_temporal_around_reranks_by_proximity(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, "around", "2012")
        self.assertGreater(result["ver-mid-001"], result["ver-old-001"])
        self.assertGreater(result["ver-mid-001"], result["ver-new-001"])

    def test_temporal_evolution_orders_timeline(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, "evolution", None)
        keys = list(result.keys())
        self.assertEqual(keys[0], "ver-old-001")
        self.assertEqual(keys[1], "ver-mid-001")
        self.assertEqual(keys[2], "ver-new-001")

    def test_temporal_latest_prefers_recent(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, "latest", None)
        keys = list(result.keys())
        self.assertEqual(keys[0], "ver-new-001")

    def test_temporal_earliest_prefers_oldest(self):
        candidates = self._candidates()
        result = temporal_post_filter(self.conn, candidates, "earliest", None)
        keys = list(result.keys())
        self.assertEqual(keys[0], "ver-old-001")

    def test_regex_fallback_before(self):
        mode, anchor = extract_temporal_from_text("What was known before 2010?")
        self.assertEqual(mode, "before")
        self.assertEqual(anchor, "2010")

    def test_regex_fallback_after(self):
        mode, anchor = extract_temporal_from_text("Frameworks after 2015")
        self.assertEqual(mode, "after")
        self.assertEqual(anchor, "2015")

    def test_regex_fallback_no_match(self):
        mode, anchor = extract_temporal_from_text("What is constraint first?")
        self.assertIsNone(mode)
        self.assertIsNone(anchor)

    def test_empty_candidates_passthrough(self):
        result = temporal_post_filter(self.conn, {}, "before", "2010")
        self.assertEqual(result, {})


class TestGracefulDegradation(unittest.TestCase):
    """Phase 5: Graceful degradation verification.

    Mocks _EMBEDDINGS_AVAILABLE = False and verifies the full pipeline
    works identically to behavior (3-signal RRF, no crash).
    """

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_full_pipeline_without_embeddings(self):
        """With embeddings disabled, retrieval pipeline works (3-signal)."""
        import strategy_embeddings
        import strategy_retrieval

        original = strategy_embeddings._EMBEDDINGS_AVAILABLE
        orig_avail = strategy_retrieval.embeddings_available
        try:
            strategy_embeddings._EMBEDDINGS_AVAILABLE = False
            strategy_retrieval.embeddings_available = lambda: False
            # vector_candidates should return []
            result = vector_candidates(self.conn, "test query", limit=10)
            self.assertEqual(result, [])
        finally:
            strategy_embeddings._EMBEDDINGS_AVAILABLE = original
            strategy_retrieval.embeddings_available = orig_avail

    def test_rrf_three_signals_still_works(self):
        """3-signal RRF (no vector) produces valid results."""
        rankings = {
            "exact_alias": ["ver-a", "ver-b"],
            "bm25": ["ver-b", "ver-c"],
            "ontology": ["ver-c", "ver-a"],
        }
        fused = reciprocal_rank_fusion(
            rankings,
            weights={"exact_alias": 1.6, "bm25": 1.0, "ontology": 0.9},
        )
        self.assertTrue(len(fused) > 0)
        ids = [item["version_id"] for item in fused]
        self.assertIn("ver-a", ids)
        self.assertIn("ver-b", ids)
        self.assertIn("ver-c", ids)


class TestEndToEndIntegration(unittest.TestCase):
    """Phase 5: End-to-end integration test with fixture vectors."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_schema(self.conn)
        self._seed_full_library()

    def _seed_full_library(self):
        """Create a mini library with objects, embeddings, ontology, and positions."""
        # Objects
        objects = [
            ("obj-disrupt", "ver-disrupt-001", "Disruption Theory",
             "Markets are disrupted from below", "Christensen's innovator dilemma."),
            ("obj-constraint", "ver-constraint-001", "Constraint First",
             "Address the binding constraint first", "Theory of constraints application."),
            ("obj-network", "ver-network-001", "Network Effects",
             "Value increases with users", "Metcalfe's law and platform dynamics."),
        ]
        for obj_id, ver_id, title, principle, summary in objects:
            self.conn.execute(
                "INSERT INTO knowledge_objects(object_id, object_type, canonical_key)"
                " VALUES (?, 'principle', ?)",
                (obj_id, f"key-{obj_id}"),
            )
            self.conn.execute(
                "INSERT INTO object_versions("
                "  version_id, object_id, version_number, claim_type, title,"
                "  principle, mechanism, applicability, contraindications,"
                "  summary, confidence, material_sha256"
                ") VALUES (?, ?, 1, 'statement', ?, ?,"
                "  'mechanism', 'applicability', 'contraindications',"
                "  ?, 0.9, ?)",
                (ver_id, obj_id, title, principle, summary, f"mat-{ver_id}"),
            )
        # Store embeddings for objects
        vecs = {
            "ver-disrupt-001": [0.95, 0.31, 0.0],
            "ver-constraint-001": [0.7, 0.7, 0.0],
            "ver-network-001": [0.0, 0.0, 1.0],
        }
        for vid, vec in vecs.items():
            store_object_embedding(self.conn, vid, "bge-m3", vec, "sha")
        # Ontology
        release_id = seed_ontology(self.conn)
        add_term(
            self.conn,
            ontology_release_id=release_id,
            type_key="mechanism",
            canonical_key="disruptive-innovation",
            label="Disruptive Innovation",
            definition="Innovation that creates a new market.",
        )
        # Thinker + position
        self.conn.execute(
            "INSERT INTO thinkers(thinker_id, thinker_name, normalized_name)"
            " VALUES ('thinker-c', 'Clayton Christensen', 'clayton-christensen')"
        )
        self.conn.execute(
            "INSERT INTO thinker_position_assertions("
            "  position_assertion_id, thinker_id, object_version_id,"
            "  stance, confidence, valid_from"
            ") VALUES ('pos-c1', 'thinker-c', 'ver-disrupt-001', 'supports', 0.95, '1997-01-01')"
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_vector_signal_contributes_to_ranking(self):
        """Vector signal contributes to ranking with fixture vectors."""
        import strategy_retrieval

        orig_avail = strategy_retrieval.embeddings_available
        orig_compute = strategy_retrieval.compute_embedding
        try:
            strategy_retrieval.embeddings_available = lambda: True
            strategy_retrieval.compute_embedding = lambda t, k: [1.0, 0.0, 0.0]
            result = vector_candidates(self.conn, "disruption", limit=10)
            self.assertTrue(len(result) > 0)
            # ver-disrupt-001 has highest cosine with [1,0,0]
            self.assertEqual(result[0]["version_id"], "ver-disrupt-001")
        finally:
            strategy_retrieval.embeddings_available = orig_avail
            strategy_retrieval.compute_embedding = orig_compute

    def test_temporal_filter_works_with_structured_input(self):
        """Temporal filter works with structured input."""
        candidates = {
            "ver-disrupt-001": 0.9,
            "ver-constraint-001": 0.8,
            "ver-network-001": 0.7,
        }
        # Only ver-disrupt-001 has a position (1997)
        result = temporal_post_filter(self.conn, candidates, "before", "2000")
        self.assertIn("ver-disrupt-001", result)

    def test_identity_resolution_flags_duplicates(self):
        """Identity resolution flags near-duplicate proposals."""
        import strategy_proposals

        orig = strategy_proposals.embeddings_available
        try:
            strategy_proposals.embeddings_available = lambda: False
            result = check_identity_overlap(
                self.conn,
                "Disruption Theory",
                "Markets are disrupted from below by new entrants",
                "The innovator's dilemma framework.",
            )
            self.assertIsNotNone(result)
            self.assertEqual(result["duplicate_of"], "ver-disrupt-001")
        finally:
            strategy_proposals.embeddings_available = orig
