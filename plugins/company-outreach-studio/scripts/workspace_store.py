#!/usr/bin/env python3
"""Own Company Outreach Studio workspace state."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from contracts import (
    CONFIDENCE,
    GATE_ORDER,
    GATE_STATUSES,
    LANES,
    CASE_STAGES,
    CASE_STAGE_SET,
    ContractError,
    ValidationReport,
    canonical_json,
    load_json,
    sha256_json,
    stable_id,
    validate_gate_payload,
    validate_lane_batch,
    validate_opportunity,
    validate_operator_plan,
    validate_gate_event,
    validate_strategy_application,
    validate_artifact_registration,
    validate_strategy_query,
    validate_strategy_response,
)


SCHEMA_VERSION = 3
WORKSPACE_TYPE = "company-outreach-studio"
DATABASE_NAME = "company-workspace.sqlite3"
MARKER_NAME = "workspace.json"
RESEARCH_LANES = (
    "company-founder",
    "market-competition",
    "product-user",
    "growth-gtm",
    "operations",
)

DDL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS companies (
    company_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_intelligence_lanes (
    company_id TEXT NOT NULL,
    lane TEXT NOT NULL CHECK (
        lane IN (
            'company-founder', 'market-competition', 'product-user', 'growth-gtm', 'operations'
        )
    ),
    status TEXT NOT NULL CHECK (status IN ('pending', 'in_progress', 'complete', 'blocked')),
    summary TEXT,
    refreshed_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (company_id, lane),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    lane TEXT NOT NULL,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    locator TEXT NOT NULL,
    publisher TEXT,
    published_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (company_id, locator),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS source_revisions (
    revision_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    accessed_at TEXT NOT NULL,
    content_sha256 TEXT,
    snapshot_path TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (company_id, source_id, accessed_at, content_sha256),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE,
    FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS evidence_items (
    evidence_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    locator TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    observation TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    UNIQUE (company_id, revision_id, locator, excerpt),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE,
    FOREIGN KEY (revision_id) REFERENCES source_revisions(revision_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    lane TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('fact', 'assumption', 'hypothesis', 'unknown')),
    statement TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low', 'unrated')),
    validation_plan TEXT,
    falsifier TEXT,
    resolution_path TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (company_id, lane, kind, statement),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS claim_evidence (
    claim_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    PRIMARY KEY (claim_id, evidence_id),
    FOREIGN KEY (claim_id) REFERENCES claims(claim_id) ON DELETE CASCADE,
    FOREIGN KEY (evidence_id) REFERENCES evidence_items(evidence_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS freshness_records (
    freshness_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('fresh', 'stale', 'unknown')),
    checked_at TEXT NOT NULL,
    expires_at TEXT,
    note TEXT,
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS verification_records (
    verification_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('verified', 'disputed', 'unverified')),
    method TEXT NOT NULL,
    verified_at TEXT NOT NULL,
    note TEXT,
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS company_inputs (
    input_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    case_id TEXT,
    scope TEXT NOT NULL CHECK (scope IN ('company', 'case')),
    original_path TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    UNIQUE (company_id, case_id, stored_path),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS company_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    label TEXT,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (snapshot_id, company_id),
    FOREIGN KEY (company_id) REFERENCES companies(company_id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS company_snapshots_no_update
BEFORE UPDATE ON company_snapshots BEGIN
    SELECT RAISE(ABORT, 'company snapshots are immutable');
END;
CREATE TRIGGER IF NOT EXISTS company_snapshots_no_delete
BEFORE DELETE ON company_snapshots BEGIN
    SELECT RAISE(ABORT, 'company snapshots are immutable');
END;
CREATE TABLE IF NOT EXISTS snapshot_sources (
    snapshot_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, source_id),
    FOREIGN KEY (snapshot_id) REFERENCES company_snapshots(snapshot_id),
    FOREIGN KEY (source_id) REFERENCES sources(source_id)
);
CREATE TABLE IF NOT EXISTS snapshot_revisions (
    snapshot_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, revision_id),
    FOREIGN KEY (snapshot_id) REFERENCES company_snapshots(snapshot_id),
    FOREIGN KEY (revision_id) REFERENCES source_revisions(revision_id)
);
CREATE TABLE IF NOT EXISTS snapshot_evidence (
    snapshot_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, evidence_id),
    FOREIGN KEY (snapshot_id) REFERENCES company_snapshots(snapshot_id),
    FOREIGN KEY (evidence_id) REFERENCES evidence_items(evidence_id)
);
CREATE TABLE IF NOT EXISTS snapshot_claims (
    snapshot_id TEXT NOT NULL,
    claim_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, claim_id),
    FOREIGN KEY (snapshot_id) REFERENCES company_snapshots(snapshot_id),
    FOREIGN KEY (claim_id) REFERENCES claims(claim_id)
);
CREATE TABLE IF NOT EXISTS snapshot_claim_evidence (
    snapshot_id TEXT NOT NULL,
    claim_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, claim_id, evidence_id),
    FOREIGN KEY (snapshot_id) REFERENCES company_snapshots(snapshot_id),
    FOREIGN KEY (claim_id, evidence_id)
        REFERENCES claim_evidence(claim_id, evidence_id)
);
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    target_role TEXT NOT NULL,
    artifact_format TEXT NOT NULL CHECK (artifact_format IN ('deck', 'two-pager')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    selected_opportunity_id TEXT,
    FOREIGN KEY (company_id) REFERENCES companies(company_id),
    FOREIGN KEY (snapshot_id, company_id) REFERENCES company_snapshots(snapshot_id, company_id)
);
CREATE TABLE IF NOT EXISTS opportunities (
    opportunity_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    title TEXT NOT NULL,
    leverage_mechanism TEXT NOT NULL,
    evidence_strength TEXT NOT NULL CHECK (evidence_strength IN ('strong', 'mixed', 'thin')),
    strongest_evidence_id TEXT NOT NULL,
    biggest_uncertainty TEXT NOT NULL,
    disposition TEXT NOT NULL CHECK (disposition IN ('candidate', 'rejected', 'finalist')),
    created_at TEXT NOT NULL,
    UNIQUE (case_id, title),
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS gates (
    case_id TEXT NOT NULL,
    gate_type TEXT NOT NULL CHECK (
        gate_type IN ('opportunity_cards', 'story_spine', 'rendered_montage')
    ),
    status TEXT NOT NULL CHECK (status IN ('presented', 'approved', 'revision_requested')),
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (case_id, gate_type),
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    artifact_type TEXT NOT NULL CHECK (artifact_type IN ('deck', 'two-pager', 'montage')),
    path TEXT NOT NULL,
    sha256 TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (case_id, artifact_type, path),
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS qa_findings (
    finding_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    artifact_id TEXT,
    location TEXT NOT NULL,
    blocking INTEGER NOT NULL CHECK (blocking IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('open', 'repaired', 'accepted')),
    repair_direction TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE,
    FOREIGN KEY (artifact_id) REFERENCES artifacts(artifact_id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS opportunity_evidence (
    opportunity_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    is_strongest INTEGER NOT NULL DEFAULT 0 CHECK (is_strongest IN (0, 1)),
    PRIMARY KEY (opportunity_id, evidence_id),
    FOREIGN KEY (opportunity_id) REFERENCES opportunities(opportunity_id) ON DELETE CASCADE,
    FOREIGN KEY (evidence_id) REFERENCES evidence_items(evidence_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS operator_plans (
    plan_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    opportunity_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    intended_outcome TEXT NOT NULL,
    leading_indicators TEXT NOT NULL,
    lagging_indicators TEXT NOT NULL,
    decisions_json TEXT NOT NULL,
    phases_json TEXT NOT NULL,
    experiments_json TEXT NOT NULL,
    success_criteria TEXT NOT NULL,
    stop_conditions TEXT NOT NULL,
    risks_json TEXT NOT NULL,
    dependencies_json TEXT,
    ownership_json TEXT,
    evidence_links_json TEXT,
    strategy_application_links_json TEXT,
    inference_labels_json TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'superseded')),
    superseded_by TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE,
    FOREIGN KEY (opportunity_id) REFERENCES opportunities(opportunity_id),
    FOREIGN KEY (snapshot_id) REFERENCES company_snapshots(snapshot_id)
);
CREATE TABLE IF NOT EXISTS gate_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL CHECK (event_type IN ('presentation', 'revision_request', 'decision')),
    gate_type TEXT NOT NULL CHECK (gate_type IN ('opportunity_cards', 'story_spine', 'rendered_montage')),
    case_id TEXT NOT NULL,
    payload_json TEXT,
    payload_sha256 TEXT,
    referenced_ids_json TEXT,
    decision TEXT CHECK (decision IN ('approved', 'rejected')),
    presentation_event_id TEXT,
    reason TEXT,
    timestamp TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE,
    FOREIGN KEY (presentation_event_id) REFERENCES gate_events(event_id)
);
CREATE TABLE IF NOT EXISTS strategy_applications (
    application_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    rank INTEGER NOT NULL,
    confidence REAL NOT NULL,
    disposition TEXT NOT NULL CHECK (disposition IN ('used', 'rejected')),
    rationale TEXT NOT NULL,
    statement_classification TEXT NOT NULL CHECK (
        statement_classification IN ('supported_synthesis', 'inference', 'hypothesis')
    ),
    applicability_assessment TEXT,
    contraindication_assessment TEXT,
    relationship_assessment TEXT,
    linked_opportunity_ids_json TEXT,
    linked_plan_ids_json TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if not slug:
        raise ContractError("company slug cannot be empty")
    return slug


def marker_payload() -> dict[str, Any]:
    return {
        "workspace_type": WORKSPACE_TYPE,
        "schema_version": SCHEMA_VERSION,
        "database": DATABASE_NAME,
        "companies_directory": "companies",
    }


def workspace_paths(root: str | Path) -> tuple[Path, Path]:
    workspace = Path(root).expanduser().resolve()
    return workspace, workspace / DATABASE_NAME


def connect_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript(DDL)
    _migrate(connection)
    connection.execute(
        "INSERT OR REPLACE INTO metadata(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    connection.commit()
    return connection


def _migrate(connection: sqlite3.Connection) -> None:
    """Add columns introduced after schema without breaking existing databases."""
    existing_case_cols = {
        row[1] for row in connection.execute("PRAGMA table_info(cases)")
    }
    if "case_stage" not in existing_case_cols:
        connection.execute(
            "ALTER TABLE cases ADD COLUMN case_stage TEXT NOT NULL DEFAULT 'research'"
        )
    existing_opp_cols = {
        row[1] for row in connection.execute("PRAGMA table_info(opportunities)")
    }
    opp_migrations = {
        "category": "TEXT DEFAULT 'strategic'",
        "tension": "TEXT DEFAULT ''",
        "why_now": "TEXT DEFAULT ''",
        "expected_impact": "TEXT DEFAULT ''",
        "difficulty": "TEXT DEFAULT 'medium'",
        "founder_alignment": "TEXT DEFAULT ''",
        "novelty": "TEXT DEFAULT ''",
        "demonstrability": "TEXT DEFAULT ''",
        "trade_off": "TEXT DEFAULT ''",
        "specificity_reasoning": "TEXT DEFAULT ''",
        "nearest_alternative": "TEXT DEFAULT ''",
        "kill_test_result": "TEXT DEFAULT ''",
        "kill_test_rationale": "TEXT DEFAULT ''",
        "rejection_reason": "TEXT",
        "version": "INTEGER DEFAULT 1",
    }
    for col, col_type in opp_migrations.items():
        if col not in existing_opp_cols:
            connection.execute(f"ALTER TABLE opportunities ADD COLUMN {col} {col_type}")


def connect_workspace(root: str | Path, *, create: bool = False) -> tuple[Path, sqlite3.Connection]:
    workspace, db = workspace_paths(root)
    marker = workspace / MARKER_NAME
    if create:
        workspace.mkdir(parents=True, exist_ok=True)
        expected = marker_payload()
        if marker.exists():
            actual = json.loads(marker.read_text(encoding="utf-8"))
            if actual != expected:
                raise ContractError("workspace.json does not match Company Workspace")
        else:
            marker.write_text(
                json.dumps(expected, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
    elif not marker.exists():
        raise ContractError(f"missing Company Workspace marker: {marker}")
    return workspace, connect_db(db)


def output(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def require_company(connection: sqlite3.Connection, company_id: str) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,)).fetchone()
    if row is None:
        raise ContractError(f"company {company_id!r} does not exist")
    return row


def company_by_slug(connection: sqlite3.Connection, slug: str) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM companies WHERE slug = ?", (slugify(slug),)).fetchone()
    if row is None:
        raise ContractError(f"company slug {slug!r} does not exist")
    return row


def require_case(connection: sqlite3.Connection, case_id: str) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    if row is None:
        raise ContractError(f"case {case_id!r} does not exist")
    return row


def company_dirs(workspace: Path, slug: str) -> tuple[Path, Path]:
    root = workspace / "companies" / slug
    inputs = root / "inputs"
    outputs = root / "outputs"
    inputs.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    return inputs, outputs


def rows(connection: sqlite3.Connection, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    return [dict(row) for row in connection.execute(query, params)]


def cmd_init_workspace(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace, create=True)
    connection.close()
    output({"workspace": str(workspace), "database": str(workspace / DATABASE_NAME), "status": "ready"})


def cmd_init_company(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace)
    slug = slugify(args.company_slug or args.company_name)
    company_id = args.company_id or stable_id("co", {"slug": slug})
    timestamp = args.at or utc_now()
    with connection:
        existing = connection.execute("SELECT * FROM companies WHERE slug = ?", (slug,)).fetchone()
        if existing:
            if existing["name"] != args.company_name.strip():
                raise ContractError("company slug already exists with a different name")
            company_id = existing["company_id"]
        else:
            connection.execute(
                "INSERT INTO companies(company_id, slug, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (company_id, slug, args.company_name.strip(), timestamp, timestamp),
            )
            connection.executemany(
                """INSERT INTO company_intelligence_lanes(
                    company_id, lane, status, updated_at
                ) VALUES (?, ?, 'pending', ?)""",
                [(company_id, lane, timestamp) for lane in RESEARCH_LANES],
            )
    company_dirs(workspace, slug)
    output({"company_id": company_id, "slug": slug, "status": "ready"})


def cmd_set_lane(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    timestamp = args.at or utc_now()
    refreshed_at = timestamp if args.status in ("complete", "blocked") else None
    with connection:
        cursor = connection.execute(
            """UPDATE company_intelligence_lanes
               SET status = ?, summary = ?, refreshed_at = COALESCE(?, refreshed_at), updated_at = ?
               WHERE company_id = ? AND lane = ?""",
            (args.status, args.summary, refreshed_at, timestamp, company["company_id"], args.lane),
        )
        if cursor.rowcount != 1:
            raise ContractError("unknown company intelligence lane")
    output({"company_id": company["company_id"], "lane": args.lane, "status": args.status})


def cmd_add_source(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    timestamp = args.at or utc_now()
    source_id = args.source_id or stable_id(
        "src", {"company_id": company["company_id"], "lane": args.lane, "locator": args.locator.strip()}
    )
    with connection:
        connection.execute(
            """INSERT INTO sources(
                source_id, company_id, lane, title, source_type, locator, publisher,
                published_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                source_id, company["company_id"], args.lane, args.title.strip(),
                args.source_type.strip(), args.locator.strip(), args.publisher,
                args.published_at, timestamp,
            ),
        )
    output({"company_id": company["company_id"], "source_id": source_id})


def cmd_add_revision(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    source = connection.execute(
        "SELECT * FROM sources WHERE source_id = ? AND company_id = ?",
        (args.source_id, company["company_id"]),
    ).fetchone()
    if source is None:
        raise ContractError("source does not belong to company")
    timestamp = args.at or utc_now()
    accessed_at = args.accessed_at or timestamp
    revision_id = args.revision_id or stable_id(
        "rev",
        {
            "company_id": company["company_id"],
            "source_id": args.source_id,
            "accessed_at": accessed_at,
            "content_sha256": args.content_sha256,
        },
    )
    with connection:
        connection.execute(
            """INSERT INTO source_revisions(
                revision_id, company_id, source_id, accessed_at, content_sha256,
                snapshot_path, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                revision_id, company["company_id"], args.source_id, accessed_at,
                args.content_sha256, args.snapshot_path, args.note, timestamp,
            ),
        )
    output({"company_id": company["company_id"], "revision_id": revision_id})


def cmd_add_evidence(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    revision = connection.execute(
        "SELECT * FROM source_revisions WHERE revision_id = ? AND company_id = ?",
        (args.revision_id, company["company_id"]),
    ).fetchone()
    if revision is None:
        raise ContractError("revision does not belong to company")
    timestamp = args.at or utc_now()
    evidence_id = args.evidence_id or stable_id(
        "ev",
        {
            "company_id": company["company_id"], "revision_id": args.revision_id,
            "locator": args.locator.strip(), "excerpt": args.excerpt.strip(),
        },
    )
    with connection:
        connection.execute(
            """INSERT INTO evidence_items(
                evidence_id, company_id, revision_id, locator, excerpt, observation,
                observed_at, captured_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                evidence_id, company["company_id"], args.revision_id, args.locator.strip(),
                args.excerpt.strip(), args.observation.strip(), args.observed_at or timestamp,
                timestamp,
            ),
        )
    output({"company_id": company["company_id"], "evidence_id": evidence_id})


def cmd_add_claim(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    evidence_ids = list(dict.fromkeys(args.evidence_id or []))
    if args.kind == "fact" and not evidence_ids:
        raise ContractError("fact claims require at least one evidence_id")
    support = {
        "assumption": ("validation_plan", args.validation_plan),
        "hypothesis": ("falsifier", args.falsifier),
        "unknown": ("resolution_path", args.resolution_path),
    }.get(args.kind)
    if support and not support[1]:
        raise ContractError(f"{args.kind} claims require --{support[0].replace('_', '-')}")
    if evidence_ids:
        placeholders = ",".join("?" for _ in evidence_ids)
        found = connection.execute(
            f"SELECT COUNT(*) FROM evidence_items WHERE company_id = ? AND evidence_id IN ({placeholders})",
            (company["company_id"], *evidence_ids),
        ).fetchone()[0]
        if found != len(evidence_ids):
            raise ContractError("one or more evidence items do not belong to company")
    timestamp = args.at or utc_now()
    claim_id = args.claim_id or stable_id(
        "clm",
        {
            "company_id": company["company_id"], "lane": args.lane,
            "kind": args.kind, "statement": args.statement.strip(),
        },
    )
    with connection:
        connection.execute(
            """INSERT INTO claims(
                claim_id, company_id, lane, kind, statement, confidence,
                validation_plan, falsifier, resolution_path, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                claim_id, company["company_id"], args.lane, args.kind,
                args.statement.strip(), args.confidence, args.validation_plan,
                args.falsifier, args.resolution_path, timestamp,
            ),
        )
        connection.executemany(
            "INSERT INTO claim_evidence(claim_id, evidence_id) VALUES (?, ?)",
            [(claim_id, evidence_id) for evidence_id in evidence_ids],
        )
    output({"company_id": company["company_id"], "claim_id": claim_id, "kind": args.kind})


def cmd_set_freshness(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    timestamp = args.at or utc_now()
    freshness_id = stable_id(
        "fresh",
        {
            "company_id": company["company_id"], "subject_type": args.subject_type,
            "subject_id": args.subject_id, "checked_at": timestamp,
        },
    )
    with connection:
        connection.execute(
            """INSERT INTO freshness_records(
                freshness_id, company_id, subject_type, subject_id, status,
                checked_at, expires_at, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                freshness_id, company["company_id"], args.subject_type, args.subject_id,
                args.status, timestamp, args.expires_at, args.note,
            ),
        )
    output({"freshness_id": freshness_id, "company_id": company["company_id"]})


def cmd_add_verification(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    timestamp = args.at or utc_now()
    verification_id = stable_id(
        "verify",
        {
            "company_id": company["company_id"], "subject_type": args.subject_type,
            "subject_id": args.subject_id, "verified_at": timestamp, "method": args.method,
        },
    )
    with connection:
        connection.execute(
            """INSERT INTO verification_records(
                verification_id, company_id, subject_type, subject_id, status,
                method, verified_at, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                verification_id, company["company_id"], args.subject_type, args.subject_id,
                args.status, args.method, timestamp, args.note,
            ),
        )
    output({"verification_id": verification_id, "company_id": company["company_id"]})


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def capture_input_file(
    workspace: Path,
    connection: sqlite3.Connection,
    company: sqlite3.Row,
    source: Path,
    *,
    case_id: str | None = None,
    at: str | None = None,
) -> dict[str, Any]:
    source = source.expanduser().resolve()
    if not source.is_file():
        raise ContractError(f"input file does not exist: {source}")
    if case_id:
        case = require_case(connection, case_id)
        if case["company_id"] != company["company_id"]:
            raise ContractError("case does not belong to company")
    digest = file_sha256(source)
    inputs, _ = company_dirs(workspace, company["slug"])
    destination = inputs / source.name
    if destination.exists() and file_sha256(destination) != digest:
        destination = inputs / f"{source.stem}-{digest[:12]}{source.suffix}"
    if not destination.exists():
        shutil.copy2(source, destination)
    timestamp = at or utc_now()
    input_id = stable_id(
        "input",
        {
            "company_id": company["company_id"], "case_id": case_id,
            "stored_path": str(destination), "sha256": digest,
        },
    )
    with connection:
        connection.execute(
            """INSERT OR IGNORE INTO company_inputs(
                input_id, company_id, case_id, scope, original_path, stored_path,
                filename, sha256, size_bytes, captured_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                input_id, company["company_id"], case_id,
                "case" if case_id else "company", str(source), str(destination),
                source.name, digest, source.stat().st_size, timestamp,
            ),
        )
    return {
        "input_id": input_id,
        "scope": "case" if case_id else "company",
        "original_path": str(source),
        "stored_path": str(destination),
        "sha256": digest,
    }


def cmd_capture_input(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    output(
        capture_input_file(
            workspace,
            connection,
            company,
            Path(args.input),
            case_id=args.case_id,
            at=args.at,
        )
    )


def cmd_make_strategy_query(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company = require_company(connection, case["company_id"])
    filters: dict[str, Any] = {
        "object_types": list(dict.fromkeys(args.object_type or [])),
        "claim_types": list(dict.fromkeys(args.claim_type or [])),
        "thinker_ids": list(dict.fromkeys(args.thinker_id or [])),
        "ontology_term_version_ids": list(
            dict.fromkeys(args.ontology_term_version_id or [])
        ),
        "min_confidence": args.min_confidence,
    }
    context = {
        key: value
        for key, value in {
            "company": {
                "company_id": company["company_id"],
                "company_name": company["name"],
            },
            "case": {
                "case_id": args.case_id,
                "target_role": case["target_role"],
            },
            "brief": args.context or "",
            "business_stage": args.business_stage or "",
            "desired_lenses": list(dict.fromkeys(args.desired_lens or [])),
        }.items()
        if value not in ("", [])
    }
    graph_query = load_json(args.graph_query) if args.graph_query else None
    if graph_query is not None and not isinstance(graph_query, dict):
        raise ContractError("graph query input must contain a JSON object")
    request = {
        "contract_version": "5.0",
        "operation": "query",
        "request_id": args.request_id
        or stable_id(
            "strategy_request",
            {
                "case_id": args.case_id,
                "query": args.query.strip(),
                "context": context,
                "filters": filters,
                "graph_query": graph_query,
            },
        ),
        "query": args.query.strip(),
        "context": context,
        "limit": args.limit,
        "candidate_limit": args.candidate_limit,
        "trace_mode": args.trace_mode,
        "filters": filters,
        **({"graph_query": graph_query} if graph_query is not None else {}),
    }
    validate_strategy_query(request)
    digest = sha256_json(request)
    inputs, _ = company_dirs(workspace, company["slug"])
    destination = (
        Path(args.output).expanduser().resolve()
        if args.output
        else inputs / f"strategy-query-{slugify(args.case_id)}-{digest[:12]}.json"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(request, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    captured = capture_input_file(
        workspace,
        connection,
        company,
        destination,
        case_id=args.case_id,
        at=args.at,
    )
    output({"request": request, "capture": captured})


def cmd_capture_strategy_response(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company = require_company(connection, case["company_id"])
    request_source = Path(args.request).expanduser().resolve()
    request = validate_strategy_query(load_json(request_source))
    captured_request = connection.execute(
        """
        SELECT 1 FROM company_inputs
        WHERE company_id = ? AND case_id = ? AND stored_path = ? AND sha256 = ?
        """,
        (
            company["company_id"],
            args.case_id,
            str(request_source),
            file_sha256(request_source),
        ),
    ).fetchone()
    if not captured_request:
        raise ContractError(
            "strategy request must be the captured request file for this case"
        )
    source = Path(args.input).expanduser().resolve()
    response = validate_strategy_response(load_json(source))
    if response.get("request_id") != request["request_id"]:
        raise ContractError("strategy response request_id does not match its request")
    if response["query"] != request["query"]:
        raise ContractError("strategy response query does not match its request")
    captured = capture_input_file(
        workspace,
        connection,
        company,
        source,
        case_id=args.case_id,
        at=args.at,
    )
    output(
        {
            **captured,
            "contract_version": response["contract_version"],
            "status": response["status"],
            "execution_kind": response["execution_kind"],
            "hybrid_retrieval_used": response["hybrid_retrieval_used"],
            "request_id": response.get("request_id"),
            "result_count": response["result_count"],
            "strategy_version_ids": [
                item["version_id"] for item in response["results"]
            ],
            "library_snapshot_sha256": response["library_snapshot"][
                "snapshot_sha256"
            ],
            "validation": response["validation"],
            "abstention": response["abstention"],
        }
    )


def snapshot_payload(connection: sqlite3.Connection, company_id: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "company": dict(require_company(connection, company_id)),
        "lanes": rows(
            connection,
            "SELECT * FROM company_intelligence_lanes WHERE company_id = ? ORDER BY lane",
            (company_id,),
        ),
        "sources": rows(connection, "SELECT * FROM sources WHERE company_id = ? ORDER BY source_id", (company_id,)),
        "revisions": rows(
            connection, "SELECT * FROM source_revisions WHERE company_id = ? ORDER BY revision_id", (company_id,)
        ),
        "evidence": rows(
            connection, "SELECT * FROM evidence_items WHERE company_id = ? ORDER BY evidence_id", (company_id,)
        ),
        "claims": rows(connection, "SELECT * FROM claims WHERE company_id = ? ORDER BY claim_id", (company_id,)),
        "claim_evidence": rows(
            connection,
            """SELECT ce.claim_id, ce.evidence_id
               FROM claim_evidence ce
               JOIN claims c ON c.claim_id = ce.claim_id
               WHERE c.company_id = ?
               ORDER BY ce.claim_id, ce.evidence_id""",
            (company_id,),
        ),
        "freshness": rows(
            connection, "SELECT * FROM freshness_records WHERE company_id = ? ORDER BY freshness_id", (company_id,)
        ),
        "verification": rows(
            connection,
            "SELECT * FROM verification_records WHERE company_id = ? ORDER BY verification_id",
            (company_id,),
        ),
        "company_inputs": rows(
            connection,
            "SELECT * FROM company_inputs WHERE company_id = ? AND scope = 'company' ORDER BY input_id",
            (company_id,),
        ),
    }


def cmd_create_snapshot(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    payload = snapshot_payload(connection, company["company_id"])
    payload_hash = sha256_json(payload)
    snapshot_id = args.snapshot_id or stable_id(
        "company_snapshot", {"company_id": company["company_id"], "payload_sha256": payload_hash}
    )
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            """INSERT OR IGNORE INTO company_snapshots(
                snapshot_id, company_id, label, payload_json, payload_sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)""",
            (
                snapshot_id, company["company_id"], args.label,
                canonical_json(payload), payload_hash, timestamp,
            ),
        )
        for table, key, values in (
            ("snapshot_sources", "source_id", payload["sources"]),
            ("snapshot_revisions", "revision_id", payload["revisions"]),
            ("snapshot_evidence", "evidence_id", payload["evidence"]),
            ("snapshot_claims", "claim_id", payload["claims"]),
        ):
            connection.executemany(
                f"INSERT OR IGNORE INTO {table}(snapshot_id, {key}) VALUES (?, ?)",
                [(snapshot_id, value[key]) for value in values],
            )
        connection.executemany(
            """INSERT OR IGNORE INTO snapshot_claim_evidence(
                snapshot_id, claim_id, evidence_id
            ) VALUES (?, ?, ?)""",
            [
                (snapshot_id, value["claim_id"], value["evidence_id"])
                for value in payload["claim_evidence"]
            ],
        )
    output(
        {
            "snapshot_id": snapshot_id, "company_id": company["company_id"],
            "payload_sha256": payload_hash,
            "counts": {
                key: len(payload[key])
                for key in (
                    "sources",
                    "revisions",
                    "evidence",
                    "claims",
                    "claim_evidence",
                )
            },
        }
    )


def cmd_init_case(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    snapshot = connection.execute(
        "SELECT * FROM company_snapshots WHERE snapshot_id = ? AND company_id = ?",
        (args.snapshot_id, company["company_id"]),
    ).fetchone()
    if snapshot is None:
        raise ContractError("snapshot does not belong to company")
    timestamp = args.at or utc_now()
    with connection:
        existing = connection.execute("SELECT * FROM cases WHERE case_id = ?", (args.case_id,)).fetchone()
        if existing:
            expected = (
                company["company_id"], args.snapshot_id,
                args.target_role.strip(), args.format,
            )
            actual = (
                existing["company_id"], existing["snapshot_id"],
                existing["target_role"], existing["artifact_format"],
            )
            if actual != expected:
                raise ContractError("case_id already exists with different case parameters")
        else:
            connection.execute(
                """INSERT INTO cases(
                    case_id, company_id, snapshot_id, target_role, artifact_format,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    args.case_id, company["company_id"], args.snapshot_id,
                    args.target_role.strip(), args.format, timestamp, timestamp,
                ),
            )
    output(
        {
            "case_id": args.case_id, "company_id": company["company_id"],
            "snapshot_id": args.snapshot_id, "status": "ready",
        }
    )


def cmd_add_opportunity(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    in_snapshot = connection.execute(
        "SELECT 1 FROM snapshot_evidence WHERE snapshot_id = ? AND evidence_id = ?",
        (case["snapshot_id"], args.strongest_evidence_id),
    ).fetchone()
    if in_snapshot is None:
        raise ContractError("opportunity evidence is not present in the case snapshot")
    timestamp = args.at or utc_now()
    opportunity_id = args.opportunity_id or stable_id(
        "opp", {"case_id": args.case_id, "title": args.title.strip(), "mechanism": args.leverage_mechanism.strip()}
    )
    with connection:
        connection.execute(
            """INSERT INTO opportunities(
                opportunity_id, case_id, title, leverage_mechanism, evidence_strength,
                strongest_evidence_id, biggest_uncertainty, disposition, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                opportunity_id, args.case_id, args.title.strip(),
                args.leverage_mechanism.strip(), args.evidence_strength,
                args.strongest_evidence_id, args.biggest_uncertainty.strip(),
                args.disposition, timestamp,
            ),
        )
    output({"opportunity_id": opportunity_id, "case_id": args.case_id})


def cmd_record_gate(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    payload = validate_gate_payload(load_json(args.payload))
    if payload["case_id"] != args.case_id:
        raise ContractError("gate payload case_id does not match --case-id")
    gate_type = payload["gate_type"]
    gate_index = GATE_ORDER.index(gate_type)
    if gate_index:
        previous = GATE_ORDER[gate_index - 1]
        row = connection.execute(
            "SELECT status FROM gates WHERE case_id = ? AND gate_type = ?",
            (args.case_id, previous),
        ).fetchone()
        if row is None or row["status"] != "approved":
            raise ContractError(f"{previous} must be approved before {gate_type}")
    if gate_type == "opportunity_cards":
        ids = [card["opportunity_id"] for card in payload["cards"]]
        placeholders = ",".join("?" for _ in ids)
        count = connection.execute(
            f"SELECT COUNT(*) FROM opportunities WHERE case_id = ? AND opportunity_id IN ({placeholders})",
            (args.case_id, *ids),
        ).fetchone()[0]
        if count != 3:
            raise ContractError("all opportunity cards must belong to this case")
    if gate_type == "rendered_montage":
        open_blocking = connection.execute(
            """SELECT COUNT(*) FROM qa_findings
               WHERE case_id = ? AND blocking = 1 AND status != 'repaired'""",
            (args.case_id,),
        ).fetchone()[0]
        if payload["blocking_findings"] != open_blocking:
            raise ContractError(
                "rendered montage blocking_findings must equal unresolved blocking QA findings"
            )
        if args.status == "approved" and open_blocking:
            raise ContractError("rendered montage cannot be approved while blockers remain")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            """INSERT INTO gates(
                case_id, gate_type, status, payload_json, payload_sha256, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(case_id, gate_type) DO UPDATE SET
                status = excluded.status, payload_json = excluded.payload_json,
                payload_sha256 = excluded.payload_sha256, updated_at = excluded.updated_at""",
            (
                args.case_id, gate_type, args.status, canonical_json(payload),
                sha256_json(payload), timestamp,
            ),
        )
    output({"case_id": args.case_id, "gate_type": gate_type, "status": args.status})


def cmd_choose_opportunity(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    opportunity = connection.execute(
        "SELECT * FROM opportunities WHERE opportunity_id = ? AND case_id = ?",
        (args.opportunity_id, args.case_id),
    ).fetchone()
    if opportunity is None:
        raise ContractError("opportunity does not belong to this case")
    gate = connection.execute(
        "SELECT * FROM gates WHERE case_id = ? AND gate_type = 'opportunity_cards'",
        (args.case_id,),
    ).fetchone()
    if gate is None or gate["status"] != "approved":
        raise ContractError("opportunity_cards must be approved first")
    payload = json.loads(gate["payload_json"])
    if args.opportunity_id not in {card["opportunity_id"] for card in payload["cards"]}:
        raise ContractError("chosen opportunity was not in the approved cards")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            "UPDATE cases SET selected_opportunity_id = ?, updated_at = ? WHERE case_id = ?",
            (args.opportunity_id, timestamp, args.case_id),
        )
    output({"case_id": args.case_id, "selected_opportunity_id": args.opportunity_id})


def cmd_add_artifact(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company = require_company(connection, case["company_id"])
    _, outputs = company_dirs(workspace, company["slug"])
    path = Path(args.path).expanduser().resolve()
    try:
        path.relative_to(outputs.resolve())
    except ValueError as exc:
        raise ContractError(f"artifact path must be inside {outputs}") from exc
    timestamp = args.at or utc_now()
    artifact_id = args.artifact_id or stable_id(
        "artifact", {"case_id": args.case_id, "artifact_type": args.artifact_type, "path": str(path)}
    )
    with connection:
        connection.execute(
            """INSERT INTO artifacts(
                artifact_id, case_id, artifact_type, path, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)""",
            (artifact_id, args.case_id, args.artifact_type, str(path), args.sha256, timestamp),
        )
    output({"artifact_id": artifact_id, "case_id": args.case_id, "path": str(path)})


def cmd_add_qa_finding(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    if args.artifact_id:
        artifact = connection.execute(
            "SELECT 1 FROM artifacts WHERE artifact_id = ? AND case_id = ?",
            (args.artifact_id, args.case_id),
        ).fetchone()
        if artifact is None:
            raise ContractError("artifact does not belong to this case")
    timestamp = args.at or utc_now()
    finding_id = args.finding_id or stable_id(
        "qa",
        {
            "case_id": args.case_id, "artifact_id": args.artifact_id,
            "location": args.location, "repair_direction": args.repair_direction,
        },
    )
    with connection:
        connection.execute(
            """INSERT INTO qa_findings(
                finding_id, case_id, artifact_id, location, blocking, status,
                repair_direction, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?)""",
            (
                finding_id, args.case_id, args.artifact_id, args.location.strip(),
                1 if args.blocking else 0, args.repair_direction.strip(), timestamp, timestamp,
            ),
        )
    output({"finding_id": finding_id, "case_id": args.case_id, "status": "open"})


def cmd_set_qa_status(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    timestamp = args.at or utc_now()
    with connection:
        cursor = connection.execute(
            """UPDATE qa_findings SET status = ?, updated_at = ?
               WHERE finding_id = ? AND case_id = ?""",
            (args.status, timestamp, args.finding_id, args.case_id),
        )
        if cursor.rowcount != 1:
            raise ContractError("QA finding does not belong to this case")
    output({"finding_id": args.finding_id, "case_id": args.case_id, "status": args.status})


def cmd_status(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company = require_company(connection, case["company_id"])
    company_counts = {
        table: connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE company_id = ?", (company["company_id"],)
        ).fetchone()[0]
        for table in (
            "sources", "source_revisions", "evidence_items", "claims",
            "freshness_records", "verification_records", "company_snapshots",
        )
    }
    case_counts = {
        table: connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE case_id = ?", (args.case_id,)
        ).fetchone()[0]
        for table in ("opportunities", "gates", "artifacts", "qa_findings")
    }
    output(
        {
            "case": dict(case), "company": dict(company),
            "company_intelligence": company_counts, "case_state": case_counts,
        }
    )


# ---------------------------------------------------------------------------
# Workstream B: Atomic lane batch ingestion
# ---------------------------------------------------------------------------


def cmd_submit_lane_batch(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    company = company_by_slug(connection, args.company_slug)
    company_id = company["company_id"]
    batch = validate_lane_batch(load_json(args.input))
    if batch["company_id"] != company_id:
        raise ContractError("lane batch company_id does not match --company-slug")
    lane = batch["lane"]
    timestamp = args.at or utc_now()
    try:
        with connection:
            for src in batch["sources"]:
                connection.execute(
                    """INSERT OR IGNORE INTO sources(
                        source_id, company_id, lane, title, source_type, locator,
                        publisher, published_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        src["source_id"], company_id, lane, src["title"],
                        src["source_type"], src["locator"],
                        src.get("publisher"), src.get("published_at"), timestamp,
                    ),
                )
            for rev in batch["revisions"]:
                connection.execute(
                    """INSERT OR IGNORE INTO source_revisions(
                        revision_id, company_id, source_id, accessed_at,
                        content_sha256, snapshot_path, note, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        rev["revision_id"], company_id, rev["source_id"],
                        rev["accessed_at"], rev.get("content_sha256"),
                        rev.get("snapshot_path"), rev.get("note"), timestamp,
                    ),
                )
            for evi in batch["evidence"]:
                connection.execute(
                    """INSERT OR IGNORE INTO evidence_items(
                        evidence_id, company_id, revision_id, locator, excerpt,
                        observation, observed_at, captured_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        evi["evidence_id"], company_id, evi["revision_id"],
                        evi["locator"], evi["excerpt"], evi["observation"],
                        evi["observed_at"], timestamp,
                    ),
                )
            for claim in batch["claims"]:
                connection.execute(
                    """INSERT OR IGNORE INTO claims(
                        claim_id, company_id, lane, kind, statement, confidence,
                        validation_plan, falsifier, resolution_path, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        claim["claim_id"], company_id, lane, claim["kind"],
                        claim["statement"], claim["confidence"],
                        claim.get("validation_plan"), claim.get("falsifier"),
                        claim.get("resolution_path"), timestamp,
                    ),
                )
            for link in batch["claim_evidence_links"]:
                connection.execute(
                    "INSERT OR IGNORE INTO claim_evidence(claim_id, evidence_id) VALUES (?, ?)",
                    (link["claim_id"], link["evidence_id"]),
                )
            for rec in batch.get("freshness_records", []):
                connection.execute(
                    """INSERT OR IGNORE INTO freshness_records(
                        freshness_id, company_id, subject_type, subject_id,
                        status, checked_at, expires_at, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        rec["freshness_id"], company_id, rec["subject_type"],
                        rec["subject_id"], rec["status"], rec["checked_at"],
                        rec.get("expires_at"), rec.get("note"),
                    ),
                )
            for rec in batch.get("verification_records", []):
                connection.execute(
                    """INSERT OR IGNORE INTO verification_records(
                        verification_id, company_id, subject_type, subject_id,
                        status, method, verified_at, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        rec["verification_id"], company_id, rec["subject_type"],
                        rec["subject_id"], rec["status"], rec["method"],
                        rec["verified_at"], rec.get("note"),
                    ),
                )
            connection.execute(
                """INSERT INTO company_intelligence_lanes(
                    company_id, lane, status, summary, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(company_id, lane) DO UPDATE SET
                    status = excluded.status, summary = excluded.summary,
                    updated_at = excluded.updated_at""",
                (
                    company_id, lane, batch["lane_status"],
                    batch.get("summary"), timestamp,
                ),
            )
    except Exception:
        raise
    output({
        "company_id": company_id,
        "lane": lane,
        "status": batch["lane_status"],
        "sources": len(batch["sources"]),
        "revisions": len(batch["revisions"]),
        "evidence": len(batch["evidence"]),
        "claims": len(batch["claims"]),
    })


# ---------------------------------------------------------------------------
# Workstream C: Full opportunity and operator-plan persistence
# ---------------------------------------------------------------------------


def cmd_submit_opportunity(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    opp = validate_opportunity(load_json(args.input))
    if opp["case_id"] != args.case_id:
        raise ContractError("opportunity case_id does not match --case-id")
    for eid in opp["evidence_ids"]:
        in_snapshot = connection.execute(
            "SELECT 1 FROM snapshot_evidence WHERE snapshot_id = ? AND evidence_id = ?",
            (case["snapshot_id"], eid),
        ).fetchone()
        if in_snapshot is None:
            raise ContractError(f"evidence {eid} is not in the case snapshot")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            """INSERT INTO opportunities(
                opportunity_id, case_id, title, leverage_mechanism, evidence_strength,
                strongest_evidence_id, biggest_uncertainty, disposition, created_at,
                category, tension, why_now, expected_impact, difficulty,
                founder_alignment, novelty, demonstrability, trade_off,
                specificity_reasoning, nearest_alternative, kill_test_result,
                kill_test_rationale, rejection_reason, version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                opp["opportunity_id"], args.case_id, opp["title"],
                opp["leverage_mechanism"], opp["evidence_strength"],
                opp.get("strongest_evidence_id", opp["evidence_ids"][0]),
                opp["biggest_uncertainty"], opp["disposition"], timestamp,
                opp["category"], opp["tension"], opp["why_now"],
                opp["expected_impact"], opp["difficulty"],
                opp["founder_alignment"], opp["novelty"],
                opp["demonstrability"], opp["trade_off"],
                opp["specificity_reasoning"], opp["nearest_alternative"],
                opp["kill_test_result"], opp["kill_test_rationale"],
                opp.get("rejection_reason"), opp.get("version", 1),
            ),
        )
        for eid in opp["evidence_ids"]:
            is_strongest = 1 if eid == opp.get("strongest_evidence_id") else 0
            connection.execute(
                "INSERT OR IGNORE INTO opportunity_evidence(opportunity_id, evidence_id, is_strongest) VALUES (?, ?, ?)",
                (opp["opportunity_id"], eid, is_strongest),
            )
    output({"opportunity_id": opp["opportunity_id"], "case_id": args.case_id})


def cmd_add_operator_plan(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    plan = validate_operator_plan(load_json(args.input))
    if plan["case_id"] != args.case_id:
        raise ContractError("operator plan case_id does not match --case-id")
    if case["selected_opportunity_id"] is None:
        raise ContractError("case has no selected opportunity")
    if plan["opportunity_id"] != case["selected_opportunity_id"]:
        raise ContractError("operator plan opportunity_id does not match selected opportunity")
    if plan["snapshot_id"] != case["snapshot_id"]:
        raise ContractError("operator plan snapshot_id does not match case snapshot")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            """INSERT INTO operator_plans(
                plan_id, case_id, opportunity_id, snapshot_id, intended_outcome,
                leading_indicators, lagging_indicators, decisions_json, phases_json,
                experiments_json, success_criteria, stop_conditions, risks_json,
                dependencies_json, ownership_json, evidence_links_json,
                strategy_application_links_json, inference_labels_json,
                version, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                plan["plan_id"], args.case_id, plan["opportunity_id"],
                plan["snapshot_id"], plan["intended_outcome"],
                json.dumps(plan["leading_indicators"]),
                json.dumps(plan["lagging_indicators"]),
                json.dumps(plan["decisions"]),
                json.dumps(plan["phases"]),
                json.dumps(plan["experiments"]),
                json.dumps(plan["success_criteria"]),
                json.dumps(plan["stop_conditions"]),
                json.dumps(plan["risks"]),
                json.dumps(plan.get("dependencies")) if plan.get("dependencies") else None,
                json.dumps(plan.get("ownership")) if plan.get("ownership") else None,
                json.dumps(plan.get("evidence_links")) if plan.get("evidence_links") else None,
                json.dumps(plan.get("strategy_application_links")) if plan.get("strategy_application_links") else None,
                json.dumps(plan.get("inference_labels")) if plan.get("inference_labels") else None,
                plan.get("version", 1), plan["status"], timestamp,
            ),
        )
    output({"plan_id": plan["plan_id"], "case_id": args.case_id, "status": plan["status"]})


def cmd_get_operator_plan(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    row = connection.execute(
        "SELECT * FROM operator_plans WHERE plan_id = ? AND case_id = ?",
        (args.plan_id, args.case_id),
    ).fetchone()
    if row is None:
        raise ContractError("operator plan not found in this case")
    result = dict(row)
    for field in ("leading_indicators", "lagging_indicators", "success_criteria", "stop_conditions"):
        result[field] = json.loads(result[field])
    for field in ("decisions_json", "phases_json", "experiments_json", "risks_json",
                  "dependencies_json", "ownership_json", "evidence_links_json",
                  "strategy_application_links_json", "inference_labels_json"):
        if result.get(field):
            result[field.replace("_json", "")] = json.loads(result[field])
        del result[field]
    output(result)


def cmd_supersede_operator_plan(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    existing = connection.execute(
        "SELECT * FROM operator_plans WHERE plan_id = ? AND case_id = ?",
        (args.plan_id, args.case_id),
    ).fetchone()
    if existing is None:
        raise ContractError("operator plan not found in this case")
    if existing["status"] == "superseded":
        raise ContractError("plan is already superseded")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            "UPDATE operator_plans SET status = 'superseded', superseded_by = ? WHERE plan_id = ?",
            (args.new_plan_id, args.plan_id),
        )
    output({"plan_id": args.plan_id, "status": "superseded", "superseded_by": args.new_plan_id})


# ---------------------------------------------------------------------------
# Workstream D: Immutable gate events and readiness evaluation
# ---------------------------------------------------------------------------


def cmd_present_gate_event(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    payload = load_json(args.payload)
    gate_payload = validate_gate_payload(payload)
    if gate_payload["case_id"] != args.case_id:
        raise ContractError("gate payload case_id does not match --case-id")
    gate_type = gate_payload["gate_type"]
    gate_index = GATE_ORDER.index(gate_type)
    if gate_index:
        previous = GATE_ORDER[gate_index - 1]
        approved = connection.execute(
            """SELECT 1 FROM gate_events
               WHERE case_id = ? AND gate_type = ? AND event_type = 'decision' AND decision = 'approved'
               ORDER BY timestamp DESC LIMIT 1""",
            (args.case_id, previous),
        ).fetchone()
        if approved is None:
            raise ContractError(f"{previous} must be approved before presenting {gate_type}")
    timestamp = args.at or utc_now()
    event_id = args.event_id or stable_id(
        "ge", {"case_id": args.case_id, "gate_type": gate_type, "ts": timestamp, "payload": payload}
    )
    referenced = None
    if gate_type == "opportunity_cards":
        referenced = json.dumps([c["opportunity_id"] for c in gate_payload["cards"]])
    with connection:
        connection.execute(
            """INSERT INTO gate_events(
                event_id, event_type, gate_type, case_id, payload_json,
                payload_sha256, referenced_ids_json, timestamp
            ) VALUES (?, 'presentation', ?, ?, ?, ?, ?, ?)""",
            (
                event_id, gate_type, args.case_id, canonical_json(gate_payload),
                sha256_json(gate_payload), referenced, timestamp,
            ),
        )
    output({"event_id": event_id, "gate_type": gate_type, "event_type": "presentation"})


def cmd_decide_gate_event(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    presentation = connection.execute(
        "SELECT * FROM gate_events WHERE event_id = ? AND case_id = ? AND event_type = 'presentation'",
        (args.presentation_event_id, args.case_id),
    ).fetchone()
    if presentation is None:
        raise ContractError("presentation event not found")
    already_decided = connection.execute(
        """SELECT 1 FROM gate_events
           WHERE presentation_event_id = ? AND event_type = 'decision'""",
        (args.presentation_event_id,),
    ).fetchone()
    if already_decided:
        raise ContractError("this presentation already has a decision")
    if args.decision == "approved" and presentation["gate_type"] == "rendered_montage":
        open_blocking = connection.execute(
            "SELECT COUNT(*) FROM qa_findings WHERE case_id = ? AND blocking = 1 AND status = 'open'",
            (args.case_id,),
        ).fetchone()[0]
        if open_blocking:
            raise ContractError("cannot approve rendered_montage with open blocking QA findings")
    timestamp = args.at or utc_now()
    event_id = args.event_id or stable_id(
        "ge", {"presentation": args.presentation_event_id, "decision": args.decision, "ts": timestamp}
    )
    with connection:
        connection.execute(
            """INSERT INTO gate_events(
                event_id, event_type, gate_type, case_id, decision,
                presentation_event_id, timestamp
            ) VALUES (?, 'decision', ?, ?, ?, ?, ?)""",
            (
                event_id, presentation["gate_type"], args.case_id,
                args.decision, args.presentation_event_id, timestamp,
            ),
        )
    output({"event_id": event_id, "decision": args.decision, "gate_type": presentation["gate_type"]})


def cmd_evaluate_readiness(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company_id = case["company_id"]
    stage = case["case_stage"] if "case_stage" in case.keys() else "research"
    lanes = rows(connection,
        "SELECT lane, status FROM company_intelligence_lanes WHERE company_id = ?",
        (company_id,))
    lane_map = {r["lane"]: r["status"] for r in lanes}
    required_lanes = ["company-founder", "market-competition", "product-user", "growth-gtm", "operations"]
    lanes_done = all(lane_map.get(l) in ("complete", "blocked") for l in required_lanes)
    snapshot_exists = case["snapshot_id"] is not None
    opp_count = connection.execute(
        "SELECT COUNT(*) FROM opportunities WHERE case_id = ?", (args.case_id,)
    ).fetchone()[0]
    selected_opp = case["selected_opportunity_id"]
    plan = connection.execute(
        "SELECT plan_id, status FROM operator_plans WHERE case_id = ? AND status = 'active' ORDER BY version DESC LIMIT 1",
        (args.case_id,),
    ).fetchone()
    gate_decisions = rows(connection,
        """SELECT gate_type, decision FROM gate_events
           WHERE case_id = ? AND event_type = 'decision' ORDER BY timestamp""",
        (args.case_id,))
    approved_gates = {g["gate_type"] for g in gate_decisions if g["decision"] == "approved"}
    artifacts = connection.execute(
        "SELECT COUNT(*) FROM artifacts WHERE case_id = ?", (args.case_id,)
    ).fetchone()[0]
    open_blockers = connection.execute(
        "SELECT COUNT(*) FROM qa_findings WHERE case_id = ? AND blocking = 1 AND status = 'open'",
        (args.case_id,),
    ).fetchone()[0]

    next_actions: list[str] = []
    blockers: list[str] = []
    if not lanes_done:
        blockers.append("research lanes incomplete")
        next_actions.append("submit-lane-batch")
    elif not snapshot_exists:
        next_actions.append("create-company-snapshot")
    elif selected_opp is None:
        if opp_count == 0:
            next_actions.append("add-opportunity")
        if "opportunity_cards" not in approved_gates:
            next_actions.append("present-gate-event")
            next_actions.append("decide-gate-event")
        else:
            next_actions.append("choose-opportunity")
    elif plan is None:
        next_actions.append("add-operator-plan")
    elif "story_spine" not in approved_gates:
        next_actions.append("present-gate-event")
    elif artifacts == 0:
        next_actions.append("add-artifact")
    elif "rendered_montage" not in approved_gates:
        if open_blockers:
            blockers.append(f"{open_blockers} open blocking QA findings")
            next_actions.append("set-qa-finding-status")
        else:
            next_actions.append("present-gate-event")
            next_actions.append("decide-gate-event")
    else:
        next_actions.append("final-approval")

    output({
        "case_id": args.case_id,
        "current_stage": stage,
        "lanes": lane_map,
        "lanes_complete": lanes_done,
        "snapshot_id": case["snapshot_id"],
        "opportunity_count": opp_count,
        "selected_opportunity_id": selected_opp,
        "active_plan_id": plan["plan_id"] if plan else None,
        "approved_gates": sorted(approved_gates),
        "artifact_count": artifacts,
        "open_blockers": open_blockers,
        "next_actions": next_actions,
        "blockers": blockers,
    })


# ---------------------------------------------------------------------------
# Workstream E: Strategy application records
# ---------------------------------------------------------------------------


def cmd_record_strategy_application(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    app = validate_strategy_application(load_json(args.input))
    if app["case_id"] != args.case_id:
        raise ContractError("strategy application case_id does not match --case-id")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            """INSERT INTO strategy_applications(
                application_id, case_id, request_id, object_id, version_id,
                rank, confidence, disposition, rationale, statement_classification,
                applicability_assessment, contraindication_assessment,
                relationship_assessment, linked_opportunity_ids_json,
                linked_plan_ids_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                app["application_id"], args.case_id, app["request_id"],
                app["object_id"], app["version_id"], app["rank"],
                app["confidence"], app["disposition"], app["rationale"],
                app["statement_classification"],
                app.get("applicability_assessment"),
                app.get("contraindication_assessment"),
                app.get("relationship_assessment"),
                json.dumps(app.get("linked_opportunity_ids")) if app.get("linked_opportunity_ids") else None,
                json.dumps(app.get("linked_plan_ids")) if app.get("linked_plan_ids") else None,
                timestamp,
            ),
        )
    output({"application_id": app["application_id"], "case_id": args.case_id, "disposition": app["disposition"]})


def cmd_register_artifact(args: argparse.Namespace) -> None:
    workspace, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company = require_company(connection, case["company_id"])
    _, outputs = company_dirs(workspace, company["slug"])
    path = Path(args.path).expanduser().resolve()
    try:
        path.relative_to(outputs.resolve())
    except ValueError as exc:
        raise ContractError(f"artifact path must be inside {outputs}") from exc
    if not path.exists():
        raise ContractError(f"artifact file does not exist: {path}")
    content = path.read_bytes()
    computed_sha = hashlib.sha256(content).hexdigest()
    if args.sha256 and args.sha256 != computed_sha:
        raise ContractError(
            f"caller-supplied sha256 {args.sha256} does not match computed {computed_sha}"
        )
    timestamp = args.at or utc_now()
    artifact_id = args.artifact_id or stable_id(
        "artifact", {"case_id": args.case_id, "artifact_type": args.artifact_type, "path": str(path)}
    )
    with connection:
        connection.execute(
            """INSERT INTO artifacts(
                artifact_id, case_id, artifact_type, path, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)""",
            (artifact_id, args.case_id, args.artifact_type, str(path), computed_sha, timestamp),
        )
    output({
        "artifact_id": artifact_id, "case_id": args.case_id,
        "path": str(path), "sha256": computed_sha, "size_bytes": len(content),
    })


# ---------------------------------------------------------------------------
# Workstream F: Enhanced case status and inspection
# ---------------------------------------------------------------------------


def cmd_case_status(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    case = require_case(connection, args.case_id)
    company = require_company(connection, case["company_id"])
    lanes = rows(connection,
        "SELECT lane, status, summary FROM company_intelligence_lanes WHERE company_id = ?",
        (company["company_id"],))
    stale_claims = connection.execute(
        """SELECT COUNT(*) FROM freshness_records
           WHERE company_id = ? AND status = 'stale'""",
        (company["company_id"],),
    ).fetchone()[0]
    disputed = connection.execute(
        """SELECT COUNT(*) FROM verification_records
           WHERE company_id = ? AND status = 'disputed'""",
        (company["company_id"],),
    ).fetchone()[0]
    opp_by_disp = rows(connection,
        "SELECT disposition, COUNT(*) as cnt FROM opportunities WHERE case_id = ? GROUP BY disposition",
        (args.case_id,))
    strategy_apps = connection.execute(
        "SELECT COUNT(*) FROM strategy_applications WHERE case_id = ?", (args.case_id,)
    ).fetchone()[0]
    gate_events_summary = rows(connection,
        """SELECT gate_type, event_type, decision, timestamp FROM gate_events
           WHERE case_id = ? ORDER BY timestamp""",
        (args.case_id,))
    plan = connection.execute(
        "SELECT plan_id, version, status FROM operator_plans WHERE case_id = ? ORDER BY version DESC LIMIT 1",
        (args.case_id,),
    ).fetchone()
    artifacts = rows(connection,
        "SELECT artifact_id, artifact_type, path, sha256 FROM artifacts WHERE case_id = ?",
        (args.case_id,))
    qa_open = connection.execute(
        "SELECT COUNT(*) FROM qa_findings WHERE case_id = ? AND status = 'open'", (args.case_id,)
    ).fetchone()[0]
    qa_blocking = connection.execute(
        "SELECT COUNT(*) FROM qa_findings WHERE case_id = ? AND blocking = 1 AND status = 'open'",
        (args.case_id,),
    ).fetchone()[0]
    output({
        "case_id": args.case_id,
        "current_stage": case["case_stage"] if "case_stage" in case.keys() else "research",
        "company": {"company_id": company["company_id"], "slug": company["slug"], "name": company["name"]},
        "lanes": lanes,
        "stale_claims": stale_claims,
        "disputed_claims": disputed,
        "snapshot_id": case["snapshot_id"],
        "strategy_applications": strategy_apps,
        "opportunities": {r["disposition"]: r["cnt"] for r in opp_by_disp},
        "selected_opportunity_id": case["selected_opportunity_id"],
        "gate_events": gate_events_summary,
        "operator_plan": dict(plan) if plan else None,
        "artifacts": artifacts,
        "qa_open": qa_open,
        "qa_blocking": qa_blocking,
        "approval_ready": qa_blocking == 0 and len(artifacts) > 0,
    })


def cmd_get_gate_history(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    events = rows(connection,
        "SELECT * FROM gate_events WHERE case_id = ? AND gate_type = ? ORDER BY timestamp",
        (args.case_id, args.gate_type))
    output({"case_id": args.case_id, "gate_type": args.gate_type, "events": events})


def cmd_advance_stage(args: argparse.Namespace) -> None:
    _, connection = connect_workspace(args.workspace)
    require_case(connection, args.case_id)
    if args.stage not in CASE_STAGE_SET:
        raise ContractError(f"stage must be one of {list(CASE_STAGES)}")
    timestamp = args.at or utc_now()
    with connection:
        connection.execute(
            "UPDATE cases SET case_stage = ?, updated_at = ? WHERE case_id = ?",
            (args.stage, timestamp, args.case_id),
        )
    output({"case_id": args.case_id, "case_stage": args.stage})


def add_workspace_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace", required=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    command = sub.add_parser("init-workspace")
    add_workspace_arg(command)
    command.set_defaults(func=cmd_init_workspace)

    command = sub.add_parser("init-company")
    add_workspace_arg(command)
    command.add_argument("--company-name", required=True)
    command.add_argument("--company-slug")
    command.add_argument("--company-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_init_company)

    command = sub.add_parser("set-company-lane")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--lane", choices=RESEARCH_LANES, required=True)
    command.add_argument("--status", choices=("pending", "in_progress", "complete", "blocked"), required=True)
    command.add_argument("--summary")
    command.add_argument("--at")
    command.set_defaults(func=cmd_set_lane)

    command = sub.add_parser("add-source")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--lane", choices=RESEARCH_LANES, required=True)
    command.add_argument("--title", required=True)
    command.add_argument("--source-type", required=True)
    command.add_argument("--locator", required=True)
    command.add_argument("--publisher")
    command.add_argument("--published-at")
    command.add_argument("--source-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_source)

    command = sub.add_parser("add-source-revision")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--source-id", required=True)
    command.add_argument("--accessed-at")
    command.add_argument("--content-sha256")
    command.add_argument("--snapshot-path")
    command.add_argument("--note")
    command.add_argument("--revision-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_revision)

    command = sub.add_parser("add-evidence")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--revision-id", required=True)
    command.add_argument("--locator", required=True)
    command.add_argument("--excerpt", required=True)
    command.add_argument("--observation", required=True)
    command.add_argument("--observed-at")
    command.add_argument("--evidence-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_evidence)

    command = sub.add_parser("add-claim")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--lane", choices=sorted(LANES), required=True)
    command.add_argument("--kind", choices=("fact", "assumption", "hypothesis", "unknown"), required=True)
    command.add_argument("--statement", required=True)
    command.add_argument("--confidence", choices=sorted(CONFIDENCE), required=True)
    command.add_argument("--evidence-id", action="append")
    command.add_argument("--validation-plan")
    command.add_argument("--falsifier")
    command.add_argument("--resolution-path")
    command.add_argument("--claim-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_claim)

    command = sub.add_parser("set-freshness")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--subject-type", required=True)
    command.add_argument("--subject-id", required=True)
    command.add_argument("--status", choices=("fresh", "stale", "unknown"), required=True)
    command.add_argument("--expires-at")
    command.add_argument("--note")
    command.add_argument("--at")
    command.set_defaults(func=cmd_set_freshness)

    command = sub.add_parser("add-verification")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--subject-type", required=True)
    command.add_argument("--subject-id", required=True)
    command.add_argument("--status", choices=("verified", "disputed", "unverified"), required=True)
    command.add_argument("--method", required=True)
    command.add_argument("--note")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_verification)

    command = sub.add_parser("capture-input")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--case-id")
    command.add_argument("--input", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_capture_input)

    command = sub.add_parser(
        "make-strategy-query",
        help="Create and capture a case-scoped Strategy Query request",
    )
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--query", required=True)
    command.add_argument("--context")
    command.add_argument("--business-stage")
    command.add_argument("--desired-lens", action="append")
    command.add_argument("--object-type", action="append")
    command.add_argument(
        "--claim-type",
        action="append",
        choices=("statement", "synthesis", "inference"),
    )
    command.add_argument("--thinker-id", action="append")
    command.add_argument("--ontology-term-version-id", action="append")
    command.add_argument("--min-confidence", type=float, default=0.6)
    command.add_argument("--limit", type=int, default=5)
    command.add_argument("--candidate-limit", type=int, default=50)
    command.add_argument(
        "--trace-mode",
        choices=("ephemeral", "debug", "bookmark"),
        default="ephemeral",
    )
    command.add_argument("--request-id")
    command.add_argument(
        "--graph-query",
        help="Optional JSON file containing a closed Strategy Query graph_query object",
    )
    command.add_argument("--output")
    command.add_argument("--at")
    command.set_defaults(func=cmd_make_strategy_query)

    command = sub.add_parser(
        "capture-strategy-response",
        help="Validate and capture a case-scoped Strategy Query response",
    )
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument(
        "--request",
        required=True,
        help="Captured Strategy Query request file for this case",
    )
    command.add_argument("--input", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_capture_strategy_response)

    command = sub.add_parser("create-company-snapshot")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--snapshot-id")
    command.add_argument("--label")
    command.add_argument("--at")
    command.set_defaults(func=cmd_create_snapshot)

    command = sub.add_parser("init-case")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--snapshot-id", required=True)
    command.add_argument("--target-role", required=True)
    command.add_argument("--format", choices=("deck", "two-pager"), default="deck")
    command.add_argument("--at")
    command.set_defaults(func=cmd_init_case)

    command = sub.add_parser("add-opportunity")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--title", required=True)
    command.add_argument("--leverage-mechanism", required=True)
    command.add_argument("--evidence-strength", choices=("strong", "mixed", "thin"), required=True)
    command.add_argument("--strongest-evidence-id", required=True)
    command.add_argument("--biggest-uncertainty", required=True)
    command.add_argument("--disposition", choices=("candidate", "rejected", "finalist"), default="candidate")
    command.add_argument("--opportunity-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_opportunity)

    command = sub.add_parser("record-gate")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--payload", required=True)
    command.add_argument("--status", choices=sorted(GATE_STATUSES), required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_record_gate)

    command = sub.add_parser("choose-opportunity")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--opportunity-id", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_choose_opportunity)

    command = sub.add_parser("add-artifact")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--artifact-type", choices=("deck", "two-pager", "montage"), required=True)
    command.add_argument("--path", required=True)
    command.add_argument("--sha256")
    command.add_argument("--artifact-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_artifact)

    command = sub.add_parser("add-qa-finding")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--artifact-id")
    command.add_argument("--location", required=True)
    command.add_argument("--blocking", action="store_true")
    command.add_argument("--repair-direction", required=True)
    command.add_argument("--finding-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_qa_finding)

    command = sub.add_parser("set-qa-finding-status")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--finding-id", required=True)
    command.add_argument("--status", choices=("open", "repaired", "accepted"), required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_set_qa_status)

    command = sub.add_parser("status")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.set_defaults(func=cmd_status)

    # --- Workstream B: atomic lane batch ---
    command = sub.add_parser("submit-lane-batch")
    add_workspace_arg(command)
    command.add_argument("--company-slug", required=True)
    command.add_argument("--input", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_submit_lane_batch)

    # --- Workstream C: full opportunity + operator plan ---
    command = sub.add_parser("submit-opportunity")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--input", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_submit_opportunity)

    command = sub.add_parser("add-operator-plan")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--input", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_add_operator_plan)

    command = sub.add_parser("get-operator-plan")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--plan-id", required=True)
    command.set_defaults(func=cmd_get_operator_plan)

    command = sub.add_parser("supersede-operator-plan")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--plan-id", required=True)
    command.add_argument("--new-plan-id", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_supersede_operator_plan)

    # --- Workstream D: immutable gate events + readiness ---
    command = sub.add_parser("present-gate-event")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--payload", required=True)
    command.add_argument("--event-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_present_gate_event)

    command = sub.add_parser("decide-gate-event")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--presentation-event-id", required=True)
    command.add_argument("--decision", choices=("approved", "rejected"), required=True)
    command.add_argument("--event-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_decide_gate_event)

    command = sub.add_parser("evaluate-readiness")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.set_defaults(func=cmd_evaluate_readiness)

    command = sub.add_parser("advance-stage")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--stage", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_advance_stage)

    # --- Workstream E: strategy applications + hardened artifacts ---
    command = sub.add_parser("record-strategy-application")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--input", required=True)
    command.add_argument("--at")
    command.set_defaults(func=cmd_record_strategy_application)

    command = sub.add_parser("register-artifact")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--artifact-type", choices=("deck", "two-pager", "montage"), required=True)
    command.add_argument("--path", required=True)
    command.add_argument("--sha256")
    command.add_argument("--artifact-id")
    command.add_argument("--at")
    command.set_defaults(func=cmd_register_artifact)

    # --- Workstream F: enhanced status + inspection ---
    command = sub.add_parser("case-status")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.set_defaults(func=cmd_case_status)

    command = sub.add_parser("get-gate-history")
    add_workspace_arg(command)
    command.add_argument("--case-id", required=True)
    command.add_argument("--gate-type", choices=list(GATE_ORDER), required=True)
    command.set_defaults(func=cmd_get_gate_history)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except (ContractError, sqlite3.IntegrityError, OSError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
