"""Canonical SQLite schema for Strategy Intelligence.

The schema is initialized directly. There is deliberately no migration
path: durable source documents are the rebuild boundary.
``ontology_term_embeddings`` for precomputed ontology term vectors used by
the embedding-based ontology matching signal.
"""

from __future__ import annotations

import sqlite3

from strategy_relation_semantics import (
    OBJECT_MAPPING_TYPES,
    OBJECT_RELATIONSHIP_TYPES,
    ONTOLOGY_RELATIONSHIP_TYPES,
)

DB_SCHEMA_VERSION = 5
CONTRACT_VERSION = "5.0"
SQLITE_APPLICATION_ID = 0x53545234  # "STR4"


def _sql_enum(values: frozenset[str]) -> str:
    return ", ".join(f"'{value}'" for value in sorted(values))


_SCHEMA_TEMPLATE = """
PRAGMA foreign_keys = ON;

CREATE TABLE library_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE sources (
    source_id TEXT PRIMARY KEY,
    current_revision_id TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE source_identifiers (
    identifier_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE RESTRICT,
    scheme TEXT NOT NULL,
    value TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(scheme, value)
);

CREATE TABLE source_observations (
    observation_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE RESTRICT,
    observed_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    file_size INTEGER CHECK (file_size IS NULL OR file_size >= 0),
    modified_at TEXT,
    content_sha256 TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    UNIQUE(source_id, observed_path, content_sha256)
);

CREATE TABLE source_identity_candidates (
    candidate_id TEXT PRIMARY KEY,
    observed_path TEXT,
    file_name TEXT NOT NULL DEFAULT '',
    content_sha256 TEXT NOT NULL,
    candidate_source_id TEXT NOT NULL
        REFERENCES sources(source_id) ON DELETE RESTRICT,
    candidate_score_json TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL CHECK (
        state IN ('pending', 'resolved', 'rejected', 'superseded')
    ),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    resolved_at TEXT
);

CREATE TABLE source_identity_decisions (
    decision_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL
        REFERENCES source_identity_candidates(candidate_id) ON DELETE RESTRICT,
    decision TEXT NOT NULL CHECK (
        decision IN ('reuse', 'new', 'ambiguous', 'reject')
    ),
    resolved_source_id TEXT REFERENCES sources(source_id) ON DELETE RESTRICT,
    reason_summary TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL,
    UNIQUE(candidate_id)
);

CREATE TABLE source_revisions (
    revision_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE RESTRICT,
    revision_number INTEGER NOT NULL CHECK (revision_number >= 1),
    title TEXT NOT NULL,
    creator TEXT NOT NULL DEFAULT '',
    source_kind TEXT NOT NULL,
    locator TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    published_at_precision TEXT NOT NULL DEFAULT 'unknown' CHECK (
        published_at_precision IN (
            'exact', 'day', 'month', 'year', 'approximate', 'unknown'
        )
    ),
    published_at_confidence REAL CHECK (
        published_at_confidence IS NULL OR
        (published_at_confidence >= 0.0 AND published_at_confidence <= 1.0)
    ),
    source_event_at TEXT,
    source_event_at_precision TEXT NOT NULL DEFAULT 'unknown' CHECK (
        source_event_at_precision IN (
            'exact', 'day', 'month', 'year', 'approximate', 'unknown'
        )
    ),
    source_event_at_confidence REAL CHECK (
        source_event_at_confidence IS NULL OR
        (source_event_at_confidence >= 0.0 AND source_event_at_confidence <= 1.0)
    ),
    event_uses_publication_fallback INTEGER NOT NULL DEFAULT 0 CHECK (
        event_uses_publication_fallback IN (0, 1)
    ),
    date_metadata_source TEXT NOT NULL DEFAULT '',
    canonical_document TEXT NOT NULL CHECK (length(canonical_document) > 0),
    canonical_text TEXT NOT NULL,
    canonical_format TEXT NOT NULL DEFAULT 'semantic_html'
        CHECK (canonical_format = 'semantic_html'),
    document_sha256 TEXT NOT NULL CHECK (
        length(document_sha256) = 64 AND
        document_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    text_sha256 TEXT NOT NULL CHECK (
        length(text_sha256) = 64 AND
        text_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    revision_sha256 TEXT NOT NULL CHECK (
        length(revision_sha256) = 64 AND
        revision_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    stored_path TEXT NOT NULL CHECK (lower(substr(stored_path, -5)) = '.html'),
    converter_kind TEXT NOT NULL,
    converter_version TEXT NOT NULL,
    serializer_version TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    source_metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(source_id, revision_number),
    UNIQUE(source_id, revision_sha256)
);

CREATE TABLE source_revision_assets (
    source_revision_id TEXT NOT NULL
        REFERENCES source_revisions(revision_id) ON DELETE RESTRICT,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (
        length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    media_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
    PRIMARY KEY(source_revision_id, relative_path),
    CHECK (
        length(relative_path) > 0 AND
        substr(relative_path, 1, 1) <> '/' AND
        instr(relative_path, char(92)) = 0 AND
        relative_path NOT LIKE '../%' AND
        relative_path NOT LIKE '%/../%' AND
        relative_path NOT LIKE '%/..' AND
        relative_path NOT LIKE './%' AND
        relative_path NOT LIKE '%/./%' AND
        relative_path NOT LIKE '%/.' AND
        instr(relative_path, '//') = 0 AND
        instr(relative_path, ':') = 0 AND
        instr(relative_path, '?') = 0 AND
        instr(relative_path, '#') = 0
    )
);

CREATE TABLE structural_nodes (
    node_id TEXT PRIMARY KEY,
    source_revision_id TEXT NOT NULL
        REFERENCES source_revisions(revision_id) ON DELETE RESTRICT,
    parent_node_id TEXT REFERENCES structural_nodes(node_id) ON DELETE RESTRICT,
    node_kind TEXT NOT NULL CHECK (
        node_kind IN (
            'document', 'main', 'section', 'aside', 'header', 'navigation',
            'list', 'description_list', 'table', 'figure', 'quote',
            'code', 'block'
        )
    ),
    tag_name TEXT NOT NULL,
    element_id TEXT NOT NULL,
    dom_path TEXT NOT NULL CHECK (substr(dom_path, 1, 1) = '/'),
    title TEXT,
    reading_order INTEGER NOT NULL CHECK (reading_order >= 0),
    start_char INTEGER NOT NULL CHECK (start_char >= 0),
    end_char INTEGER NOT NULL CHECK (end_char >= start_char),
    UNIQUE(source_revision_id, dom_path),
    UNIQUE(source_revision_id, element_id),
    UNIQUE(source_revision_id, reading_order)
);

CREATE TABLE anchors (
    anchor_id TEXT PRIMARY KEY,
    source_revision_id TEXT NOT NULL
        REFERENCES source_revisions(revision_id) ON DELETE RESTRICT,
    structural_node_id TEXT NOT NULL
        REFERENCES structural_nodes(node_id) ON DELETE RESTRICT,
    anchor_kind TEXT NOT NULL,
    exact_text TEXT NOT NULL CHECK (length(exact_text) > 0),
    start_char INTEGER NOT NULL CHECK (start_char >= 0),
    end_char INTEGER NOT NULL CHECK (end_char > start_char),
    start_element_id TEXT NOT NULL,
    end_element_id TEXT NOT NULL,
    start_element_offset INTEGER NOT NULL CHECK (start_element_offset >= 0),
    end_element_offset INTEGER NOT NULL CHECK (
        end_element_offset >= 0 AND (
            end_element_id <> start_element_id OR
            end_element_offset >= start_element_offset
        )
    ),
    speaker TEXT,
    timestamp_start REAL CHECK (timestamp_start IS NULL OR timestamp_start >= 0),
    timestamp_end REAL CHECK (
        timestamp_end IS NULL OR
        (timestamp_end >= 0 AND
         (timestamp_start IS NULL OR timestamp_end >= timestamp_start))
    ),
    UNIQUE(source_revision_id, anchor_kind, start_char, end_char),
    UNIQUE(
        source_revision_id,
        start_element_id,
        start_element_offset,
        end_element_id,
        end_element_offset
    )
);

CREATE TABLE ingestion_runs (
    run_id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL
        REFERENCES source_revisions(revision_id) ON DELETE RESTRICT,
    pipeline_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    configuration_sha256 TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('queued', 'running', 'completed', 'partial', 'failed')
    ),
    error_summary TEXT NOT NULL DEFAULT '',
    UNIQUE(
        revision_id, pipeline_version, prompt_version, configuration_sha256
    )
);

CREATE TABLE processing_units (
    unit_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ingestion_runs(run_id) ON DELETE CASCADE,
    structural_node_id TEXT NOT NULL
        REFERENCES structural_nodes(node_id) ON DELETE RESTRICT,
    start_anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    end_anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    cache_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK (
        state IN ('pending', 'leased', 'completed', 'ambiguous', 'failed')
    ),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    last_error TEXT NOT NULL DEFAULT '',
    lease_owner TEXT,
    lease_expires_at TEXT,
    UNIQUE(run_id, ordinal),
    UNIQUE(run_id, structural_node_id, start_anchor_id, end_anchor_id)
);

CREATE TABLE section_assessments (
    assessment_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ingestion_runs(run_id) ON DELETE CASCADE,
    structural_node_id TEXT NOT NULL
        REFERENCES structural_nodes(node_id) ON DELETE RESTRICT,
    status TEXT NOT NULL CHECK (
        status IN (
            'objects_found', 'no_relevant_object', 'ambiguous', 'failed',
            'skipped_by_policy'
        )
    ),
    proposal_count INTEGER NOT NULL DEFAULT 0 CHECK (proposal_count >= 0),
    assessment_summary TEXT NOT NULL DEFAULT '',
    assessed_at TEXT NOT NULL,
    reviewer_state TEXT NOT NULL DEFAULT 'unreviewed' CHECK (
        reviewer_state IN ('unreviewed', 'accepted', 'disputed')
    ),
    UNIQUE(run_id, structural_node_id)
);

CREATE TABLE processing_cache (
    cache_key TEXT PRIMARY KEY,
    revision_sha256 TEXT NOT NULL,
    structural_node_sha256 TEXT NOT NULL,
    pipeline_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    proposal_batch_id TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE proposal_batches (
    proposal_batch_id TEXT PRIMARY KEY,
    processing_unit_id TEXT NOT NULL
        REFERENCES processing_units(unit_id) ON DELETE CASCADE,
    proposal_schema_version TEXT NOT NULL,
    model_id TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    state TEXT NOT NULL CHECK (
        state IN ('proposed', 'validated', 'applied', 'rejected', 'superseded')
    ),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    applied_at TEXT,
    application_tx_id TEXT
);

CREATE TABLE proposal_items (
    proposal_id TEXT PRIMARY KEY,
    proposal_batch_id TEXT NOT NULL
        REFERENCES proposal_batches(proposal_batch_id) ON DELETE CASCADE,
    proposal_kind TEXT NOT NULL CHECK (
        proposal_kind IN (
            'object', 'evidence', 'relationship', 'position', 'mapping',
            'assertion', 'evolution'
        )
    ),
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (
        state IN (
            'proposed', 'validated', 'accepted', 'rejected', 'superseded'
        )
    ),
    resolver_decision TEXT,
    resolved_target_id TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    applied_at TEXT,
    application_tx_id TEXT,
    UNIQUE(proposal_batch_id, payload_sha256)
);

CREATE TABLE proposal_applications (
    application_id TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL
        REFERENCES proposal_items(proposal_id) ON DELETE RESTRICT,
    entity_kind TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    application_tx_id TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    UNIQUE(proposal_id, entity_kind, entity_id)
);

CREATE TABLE knowledge_objects (
    object_id TEXT PRIMARY KEY,
    object_type TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    current_version_id TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(object_type, canonical_key)
);

CREATE TABLE object_aliases (
    object_type TEXT NOT NULL,
    alias_key TEXT NOT NULL,
    object_id TEXT NOT NULL
        REFERENCES knowledge_objects(object_id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY(object_type, alias_key)
);

CREATE TABLE object_versions (
    version_id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL
        REFERENCES knowledge_objects(object_id) ON DELETE RESTRICT,
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    claim_type TEXT NOT NULL CHECK (
        claim_type IN ('statement', 'synthesis', 'inference')
    ),
    title TEXT NOT NULL,
    principle TEXT NOT NULL,
    mechanism TEXT NOT NULL DEFAULT '',
    applicability TEXT NOT NULL DEFAULT '',
    contraindications TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    attributes_json TEXT NOT NULL DEFAULT '{}',
    material_sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    retired_at TEXT,
    supersedes_version_id TEXT REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    UNIQUE(object_id, version_number),
    UNIQUE(object_id, version_id)
);

CREATE TABLE object_evidence (
    evidence_id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    evidence_role TEXT NOT NULL CHECK (
        evidence_role IN ('support', 'counterevidence', 'qualification', 'context')
    ),
    exact_excerpt TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    note TEXT NOT NULL DEFAULT '',
    UNIQUE(version_id, anchor_id, evidence_role, exact_excerpt)
);

CREATE TABLE identity_decisions (
    decision_id TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL REFERENCES proposal_items(proposal_id)
        ON DELETE RESTRICT,
    candidate_object_id TEXT REFERENCES knowledge_objects(object_id)
        ON DELETE RESTRICT,
    candidate_score_json TEXT NOT NULL DEFAULT '{}',
    decision TEXT NOT NULL CHECK (
        decision IN ('reuse', 'new', 'version', 'ambiguous', 'reject')
    ),
    reason_summary TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL
);

CREATE TABLE object_redirects (
    source_object_id TEXT PRIMARY KEY
        REFERENCES knowledge_objects(object_id) ON DELETE RESTRICT,
    target_object_id TEXT NOT NULL
        REFERENCES knowledge_objects(object_id) ON DELETE RESTRICT,
    reason_summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK(source_object_id <> target_object_id)
);

CREATE TABLE thinkers (
    thinker_id TEXT PRIMARY KEY,
    thinker_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE thinker_position_assertions (
    position_assertion_id TEXT PRIMARY KEY,
    thinker_id TEXT NOT NULL REFERENCES thinkers(thinker_id) ON DELETE RESTRICT,
    object_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    stance TEXT NOT NULL,
    position_summary TEXT NOT NULL DEFAULT '',
    context_qualifiers_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    observed_at TEXT,
    observed_at_precision TEXT NOT NULL DEFAULT 'unknown' CHECK (
        observed_at_precision IN (
            'exact', 'day', 'month', 'year', 'approximate', 'unknown'
        )
    ),
    observed_at_source TEXT NOT NULL DEFAULT '',
    valid_from TEXT,
    valid_to TEXT,
    valid_time_precision TEXT NOT NULL DEFAULT 'unknown' CHECK (
        valid_time_precision IN (
            'exact', 'day', 'month', 'year', 'approximate', 'unknown'
        )
    ),
    valid_time_confidence REAL CHECK (
        valid_time_confidence IS NULL OR
        (valid_time_confidence >= 0.0 AND valid_time_confidence <= 1.0)
    ),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    retired_at TEXT,
    retirement_reason TEXT NOT NULL DEFAULT '',
    review_state TEXT NOT NULL DEFAULT 'unreviewed' CHECK (
        review_state IN ('unreviewed', 'accepted', 'disputed', 'rejected')
    ),
    CHECK(valid_to IS NULL OR valid_from IS NOT NULL),
    CHECK(valid_to IS NULL OR valid_to > valid_from)
);

CREATE TABLE thinker_position_evidence (
    evidence_id TEXT PRIMARY KEY,
    position_assertion_id TEXT NOT NULL
        REFERENCES thinker_position_assertions(position_assertion_id)
        ON DELETE CASCADE,
    anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    support_type TEXT NOT NULL CHECK (
        support_type IN ('support', 'counterevidence', 'qualification', 'context')
    ),
    exact_excerpt TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    note TEXT NOT NULL DEFAULT '',
    UNIQUE(position_assertion_id, anchor_id, support_type, exact_excerpt)
);

CREATE TABLE thinker_position_relations (
    evolution_id TEXT PRIMARY KEY,
    earlier_position_assertion_id TEXT NOT NULL
        REFERENCES thinker_position_assertions(position_assertion_id)
        ON DELETE RESTRICT,
    later_position_assertion_id TEXT NOT NULL
        REFERENCES thinker_position_assertions(position_assertion_id)
        ON DELETE RESTRICT,
    relation_type TEXT NOT NULL CHECK (
        relation_type IN (
            'reinforces', 'refines', 'narrows', 'broadens', 'reverses',
            'abandons', 'context_shift', 'apparently_conflicts'
        )
    ),
    summary TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    review_state TEXT NOT NULL DEFAULT 'unreviewed' CHECK (
        review_state IN ('unreviewed', 'accepted', 'disputed', 'rejected')
    ),
    CHECK(earlier_position_assertion_id <> later_position_assertion_id),
    UNIQUE(
        earlier_position_assertion_id, later_position_assertion_id,
        relation_type
    )
);

CREATE TABLE thinker_position_relation_evidence (
    evidence_id TEXT PRIMARY KEY,
    evolution_id TEXT NOT NULL
        REFERENCES thinker_position_relations(evolution_id) ON DELETE CASCADE,
    anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    support_type TEXT NOT NULL,
    exact_excerpt TEXT NOT NULL,
    UNIQUE(evolution_id, anchor_id, support_type, exact_excerpt)
);

CREATE TABLE object_relationships (
    relationship_id TEXT PRIMARY KEY,
    source_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    target_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    relationship_type TEXT NOT NULL CHECK (
        relationship_type IN (__OBJECT_RELATIONSHIP_TYPES__)
    ),
    claim_type TEXT NOT NULL CHECK (
        claim_type IN ('statement', 'synthesis', 'inference')
    ),
    summary TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    retired_at TEXT,
    UNIQUE(source_version_id, target_version_id, relationship_type, claim_type, summary)
);

CREATE TABLE relationship_evidence (
    evidence_id TEXT PRIMARY KEY,
    relationship_id TEXT NOT NULL REFERENCES object_relationships(relationship_id)
        ON DELETE CASCADE,
    anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    evidence_role TEXT NOT NULL CHECK (
        evidence_role IN ('support', 'counterevidence', 'qualification', 'context')
    ),
    exact_excerpt TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    note TEXT NOT NULL DEFAULT '',
    UNIQUE(relationship_id, anchor_id, evidence_role, exact_excerpt)
);

CREATE TABLE assertions (
    assertion_id TEXT PRIMARY KEY,
    subject_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    predicate TEXT NOT NULL,
    object_ref_kind TEXT NOT NULL CHECK (
        object_ref_kind IN (
            'object_version', 'ontology_term_version', 'thinker', 'literal'
        )
    ),
    object_ref_id TEXT NOT NULL,
    qualifiers_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    valid_from TEXT,
    valid_to TEXT,
    valid_time_precision TEXT NOT NULL DEFAULT 'unknown' CHECK (
        valid_time_precision IN (
            'exact', 'day', 'month', 'year', 'approximate', 'unknown'
        )
    ),
    valid_time_confidence REAL CHECK (
        valid_time_confidence IS NULL OR
        (valid_time_confidence >= 0.0 AND valid_time_confidence <= 1.0)
    ),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    retired_at TEXT,
    retirement_reason TEXT NOT NULL DEFAULT '',
    review_state TEXT NOT NULL DEFAULT 'unreviewed' CHECK (
        review_state IN ('unreviewed', 'accepted', 'disputed', 'rejected')
    ),
    CHECK(valid_to IS NULL OR valid_from IS NOT NULL),
    CHECK(valid_to IS NULL OR valid_to > valid_from)
);

CREATE TABLE assertion_evidence (
    evidence_id TEXT PRIMARY KEY,
    assertion_id TEXT NOT NULL REFERENCES assertions(assertion_id)
        ON DELETE CASCADE,
    anchor_id TEXT NOT NULL REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    support_type TEXT NOT NULL,
    exact_excerpt TEXT NOT NULL,
    UNIQUE(assertion_id, anchor_id, support_type, exact_excerpt)
);

CREATE TABLE ontology_types (
    type_key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    definition TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'retired'))
);

CREATE TABLE ontology_releases (
    ontology_release_id TEXT PRIMARY KEY,
    parent_release_id TEXT REFERENCES ontology_releases(ontology_release_id)
        ON DELETE RESTRICT,
    semantic_version TEXT NOT NULL UNIQUE,
    definition_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'retired')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE ontology_terms (
    term_id TEXT PRIMARY KEY,
    type_key TEXT NOT NULL REFERENCES ontology_types(type_key) ON DELETE RESTRICT,
    canonical_key TEXT NOT NULL,
    UNIQUE(type_key, canonical_key)
);

CREATE TABLE ontology_term_versions (
    term_version_id TEXT PRIMARY KEY,
    term_id TEXT NOT NULL REFERENCES ontology_terms(term_id) ON DELETE RESTRICT,
    ontology_release_id TEXT NOT NULL
        REFERENCES ontology_releases(ontology_release_id) ON DELETE RESTRICT,
    label TEXT NOT NULL,
    definition TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('candidate', 'draft', 'active', 'deprecated', 'retired')
    ),
    attributes_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(term_id, ontology_release_id)
);

CREATE TABLE ontology_aliases (
    alias_key TEXT NOT NULL,
    term_version_id TEXT NOT NULL
        REFERENCES ontology_term_versions(term_version_id) ON DELETE RESTRICT,
    PRIMARY KEY(alias_key, term_version_id)
);

CREATE TABLE ontology_relationships (
    relationship_id TEXT PRIMARY KEY,
    ontology_release_id TEXT NOT NULL
        REFERENCES ontology_releases(ontology_release_id) ON DELETE RESTRICT,
    source_term_version_id TEXT NOT NULL
        REFERENCES ontology_term_versions(term_version_id) ON DELETE RESTRICT,
    target_term_version_id TEXT NOT NULL
        REFERENCES ontology_term_versions(term_version_id) ON DELETE RESTRICT,
    relationship_type TEXT NOT NULL CHECK (
        relationship_type IN (__ONTOLOGY_RELATIONSHIP_TYPES__)
    ),
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    claim_type TEXT NOT NULL CHECK (
        claim_type IN ('statement', 'synthesis', 'inference')
    ),
    evidence_anchor_id TEXT REFERENCES anchors(anchor_id) ON DELETE RESTRICT
);

CREATE TABLE object_ontology_mappings (
    mapping_id TEXT PRIMARY KEY,
    object_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    term_version_id TEXT NOT NULL
        REFERENCES ontology_term_versions(term_version_id) ON DELETE RESTRICT,
    mapping_type TEXT NOT NULL CHECK (
        mapping_type IN (__OBJECT_MAPPING_TYPES__)
    ),
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    claim_type TEXT NOT NULL CHECK (
        claim_type IN ('statement', 'synthesis', 'inference')
    ),
    evidence_anchor_id TEXT REFERENCES anchors(anchor_id) ON DELETE RESTRICT,
    UNIQUE(object_version_id, term_version_id, mapping_type)
);

CREATE TABLE object_search_documents (
    version_id TEXT PRIMARY KEY REFERENCES object_versions(version_id)
        ON DELETE CASCADE,
    document_sha256 TEXT NOT NULL,
    title_text TEXT NOT NULL,
    principle_text TEXT NOT NULL,
    mechanism_text TEXT NOT NULL,
    applicability_text TEXT NOT NULL,
    limitation_text TEXT NOT NULL,
    aliases_text TEXT NOT NULL,
    evidence_text TEXT NOT NULL,
    ontology_text TEXT NOT NULL
);

CREATE VIRTUAL TABLE object_search_fts USING fts5(
    version_id UNINDEXED,
    search_text,
    tokenize = 'unicode61'
);

CREATE TABLE object_embeddings (
    version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE CASCADE,
    embedding_model TEXT NOT NULL,
    dimensions INTEGER NOT NULL CHECK (dimensions > 0),
    document_sha256 TEXT NOT NULL,
    vector_blob BLOB NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY(version_id, embedding_model)
);

CREATE TABLE ontology_term_embeddings (
    term_version_id TEXT NOT NULL REFERENCES ontology_term_versions(term_version_id)
        ON DELETE CASCADE,
    embedding_model TEXT NOT NULL,
    dimensions INTEGER NOT NULL CHECK (dimensions > 0),
    vector_blob BLOB NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY(term_version_id, embedding_model)
);

CREATE TABLE retrieval_runs (
    retrieval_run_id TEXT PRIMARY KEY,
    query_text TEXT NOT NULL,
    query_sha256 TEXT NOT NULL,
    context_json TEXT NOT NULL DEFAULT '{}',
    scoring_config_version TEXT NOT NULL,
    ontology_release_id TEXT REFERENCES ontology_releases(ontology_release_id)
        ON DELETE RESTRICT,
    reranker_config_version TEXT,
    context_packer_version TEXT,
    library_snapshot_sha256 TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE retrieval_candidates (
    retrieval_run_id TEXT NOT NULL
        REFERENCES retrieval_runs(retrieval_run_id) ON DELETE CASCADE,
    object_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    final_rank INTEGER CHECK (final_rank IS NULL OR final_rank >= 1),
    final_score REAL,
    selected INTEGER NOT NULL DEFAULT 0 CHECK (selected IN (0, 1)),
    exclusion_reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(retrieval_run_id, object_version_id)
);

CREATE TABLE retrieval_signals (
    retrieval_run_id TEXT NOT NULL
        REFERENCES retrieval_runs(retrieval_run_id) ON DELETE CASCADE,
    object_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    signal_type TEXT NOT NULL,
    raw_score REAL,
    rank INTEGER CHECK (rank IS NULL OR rank >= 1),
    normalized_contribution REAL NOT NULL DEFAULT 0.0,
    details_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(retrieval_run_id, object_version_id, signal_type)
);

CREATE TABLE retrieval_paths (
    retrieval_run_id TEXT NOT NULL
        REFERENCES retrieval_runs(retrieval_run_id) ON DELETE CASCADE,
    object_version_id TEXT NOT NULL REFERENCES object_versions(version_id)
        ON DELETE RESTRICT,
    path_json TEXT NOT NULL,
    contribution REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY(retrieval_run_id, object_version_id, path_json)
);

CREATE INDEX idx_revisions_source
    ON source_revisions(source_id, revision_number);
CREATE INDEX idx_revisions_document_hash
    ON source_revisions(document_sha256);
CREATE INDEX idx_revisions_text_hash
    ON source_revisions(text_sha256);
CREATE INDEX idx_source_observations_path
    ON source_observations(observed_path, observed_at);
CREATE INDEX idx_structural_nodes_revision
    ON structural_nodes(source_revision_id, reading_order);
CREATE INDEX idx_structural_nodes_parent
    ON structural_nodes(source_revision_id, parent_node_id, reading_order);
CREATE INDEX idx_anchors_revision
    ON anchors(source_revision_id, start_char, end_char);
CREATE INDEX idx_anchors_node
    ON anchors(structural_node_id, start_char, end_char);
CREATE INDEX idx_assets_revision
    ON source_revision_assets(source_revision_id, relative_path);
CREATE INDEX idx_units_run_state
    ON processing_units(run_id, state, ordinal);
CREATE INDEX idx_assessments_run_status
    ON section_assessments(run_id, status);
CREATE INDEX idx_versions_object
    ON object_versions(object_id, version_number);
CREATE INDEX idx_evidence_version
    ON object_evidence(version_id, anchor_id);
CREATE INDEX idx_positions_thinker_observed
    ON thinker_position_assertions(thinker_id, observed_at);
CREATE INDEX idx_relationship_source
    ON object_relationships(source_version_id, relationship_type);
CREATE INDEX idx_relationship_target
    ON object_relationships(target_version_id, relationship_type);
CREATE INDEX idx_assertions_subject
    ON assertions(subject_version_id, predicate, recorded_at);
"""

SCHEMA_SQL = (
    _SCHEMA_TEMPLATE.replace(
        "__OBJECT_RELATIONSHIP_TYPES__",
        _sql_enum(OBJECT_RELATIONSHIP_TYPES),
    )
    .replace(
        "__ONTOLOGY_RELATIONSHIP_TYPES__",
        _sql_enum(ONTOLOGY_RELATIONSHIP_TYPES),
    )
    .replace(
        "__OBJECT_MAPPING_TYPES__",
        _sql_enum(OBJECT_MAPPING_TYPES),
    )
)


REQUIRED_TABLES = {
    "library_meta",
    "sources",
    "source_identifiers",
    "source_observations",
    "source_identity_candidates",
    "source_identity_decisions",
    "source_revisions",
    "source_revision_assets",
    "structural_nodes",
    "anchors",
    "ingestion_runs",
    "processing_units",
    "section_assessments",
    "processing_cache",
    "proposal_batches",
    "proposal_items",
    "proposal_applications",
    "knowledge_objects",
    "object_aliases",
    "object_versions",
    "object_evidence",
    "identity_decisions",
    "object_redirects",
    "thinkers",
    "thinker_position_assertions",
    "thinker_position_evidence",
    "thinker_position_relations",
    "thinker_position_relation_evidence",
    "object_relationships",
    "relationship_evidence",
    "assertions",
    "assertion_evidence",
    "ontology_types",
    "ontology_releases",
    "ontology_terms",
    "ontology_term_versions",
    "ontology_aliases",
    "ontology_relationships",
    "object_ontology_mappings",
    "object_search_documents",
    "object_search_fts",
    "object_embeddings",
    "ontology_term_embeddings",
    "retrieval_runs",
    "retrieval_candidates",
    "retrieval_signals",
    "retrieval_paths",
}


def create_schema(connection: sqlite3.Connection) -> None:
    """Create a clean schema in an empty SQLite database."""

    connection.executescript(SCHEMA_SQL)
    connection.execute(f"PRAGMA application_id = {SQLITE_APPLICATION_ID}")
    connection.execute(f"PRAGMA user_version = {DB_SCHEMA_VERSION}")


def schema_tables(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def verify_schema(connection: sqlite3.Connection) -> list[str]:
    """Return missing required tables without attempting migration."""

    return sorted(REQUIRED_TABLES - schema_tables(connection))
