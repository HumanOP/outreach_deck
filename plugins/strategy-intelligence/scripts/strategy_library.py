"""Strategy Intelligence: rebuildable semantic-HTML intelligence library."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

from strategy_contracts import CLAIM_TYPES, EVIDENCE_ROLES
from strategy_ingestion import (
    PIPELINE_VERSION,
    complete_processing_unit as _complete_processing_unit,
    fail_processing_unit as _fail_processing_unit,
    ingestion_run_status as _ingestion_run_status,
    lease_next_processing_unit as _lease_next_processing_unit,
    resume_ingestion_run as _resume_ingestion_run,
    schedule_ingestion_run as _schedule_ingestion_run,
)
from strategy_ontology import active_release_id, seed_ontology
from strategy_query_router import route_strategy_query
from strategy_retrieval import rebuild_search_document, retrieve
from semantic_html import (
    SemanticDocument,
    parse_semantic_html,
    resolve_evidence,
)
from source_router import PreparedAsset, SUPPORTED_FILE_SUFFIXES
from strategy_schema import (
    CONTRACT_VERSION,
    DB_SCHEMA_VERSION,
    SQLITE_APPLICATION_ID,
    create_schema,
    verify_schema,
)
from strategy_structure import derive_structure
from strategy_relation_semantics import (
    OBJECT_FAMILY,
    OBJECT_RELATIONSHIP_TYPES,
    normalize_relation_endpoints,
)
from strategy_validation import (
    StrategyValidationError,
    ValidationReport,
    validate_canonical_relation,
)

TOKEN_RE = re.compile(r"[a-z0-9]+")
OBJECT_ID_RE = re.compile(r"^obj_[a-f0-9]+$")
ID_PATTERNS = {
    "source_id": re.compile(r"^src_[a-f0-9]+$"),
    "revision_id": re.compile(r"^rev_[a-f0-9]+$"),
    "anchor_id": re.compile(r"^anc_[a-f0-9]+$"),
    "object_id": OBJECT_ID_RE,
    "version_id": re.compile(r"^ver_[a-f0-9]+$"),
    "thinker_id": re.compile(r"^thk_[a-f0-9]+$"),
    "position_id": re.compile(r"^pos_[a-f0-9]+$"),
    "relationship_id": re.compile(r"^rel_[a-f0-9]+$"),
    "run_id": re.compile(r"^run_[a-f0-9]+$"),
    "unit_id": re.compile(r"^unit_[a-f0-9]+$"),
}


class StrategyLibraryError(ValueError):
    """Raised when input violates the Strategy Intelligence contract."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def dump_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)


def read_json(path: str | Path) -> Any:
    if str(path) == "-":
        import sys

        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    payload = "\0".join(str(part) for part in parts)
    return f"{prefix}_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:length]}"


def normalize_text(text: str) -> str:
    return " ".join(text.split())


def normalize_identity(text: str) -> str:
    return " ".join(TOKEN_RE.findall(normalize_text(text).lower()))


def require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StrategyLibraryError(f"{field} must be a non-empty string")
    return value.strip()


def require_string(value: Any, field: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise StrategyLibraryError(f"{field} must be a string")
    return value.strip()


def require_integer(
    value: Any,
    field: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StrategyLibraryError(f"{field} must be an integer")
    if minimum is not None and value < minimum:
        raise StrategyLibraryError(f"{field} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise StrategyLibraryError(f"{field} must be at most {maximum}")
    return value


def require_id(value: Any, field: str) -> str:
    identifier = require_text(value, field)
    key = field.split(".")[-1]
    for suffix in ("source_id", "revision_id", "anchor_id", "object_id", "version_id"):
        if key.endswith(suffix):
            key = suffix
            break
    pattern = ID_PATTERNS.get(key)
    if pattern is not None and pattern.fullmatch(identifier) is None:
        raise StrategyLibraryError(f"{field} has an invalid identifier format")
    return identifier


def require_only_keys(payload: dict[str, Any], allowed: set[str], label: str) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise StrategyLibraryError(
            f"{label} has unsupported fields: {', '.join(unexpected)}"
        )


def validate_confidence(value: Any, field: str = "confidence") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StrategyLibraryError(f"{field} must be a number between 0 and 1")
    result = float(value)
    if not 0 <= result <= 1:
        raise StrategyLibraryError(f"{field} must be between 0 and 1")
    return result


def _layout(path: str | Path) -> tuple[Path, Path, Path, Path]:
    root = Path(path).expanduser()
    db_path = root / "strategy-library.sqlite3"
    return root, db_path, root / "library.json", root / "sources"


def _open_connection(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def connect(path: str | Path) -> sqlite3.Connection:
    _, db_path, _, _ = _layout(path)
    if not db_path.is_file():
        raise StrategyLibraryError(f"library is not initialized: {db_path.parent}")
    return _open_connection(db_path)


def _library_meta(connection: sqlite3.Connection) -> dict[str, str]:
    return {
        row["key"]: row["value"]
        for row in connection.execute("SELECT key, value FROM library_meta")
    }


def _marker_payload(
    *,
    db_path: Path,
    library_id: str,
    created_at: str,
) -> dict[str, Any]:
    return {
        "product": "strategy-intelligence",
        "contract_version": CONTRACT_VERSION,
        "schema_version": DB_SCHEMA_VERSION,
        "library_id": library_id,
        "created_at": created_at,
        "database": db_path.name,
        "sources": "sources",
    }


def _write_marker(marker_path: Path, marker: dict[str, Any]) -> None:
    temporary = marker_path.with_name(f".{marker_path.name}.tmp")
    temporary.write_text(dump_json(marker) + "\n", encoding="utf-8")
    temporary.replace(marker_path)


def initialize(path: str | Path) -> dict[str, Any]:
    root, db_path, marker_path, sources_path = _layout(path)
    root.mkdir(parents=True, exist_ok=True)
    sources_path.mkdir(parents=True, exist_ok=True)
    is_new = not db_path.exists()
    with _open_connection(db_path) as connection:
        if is_new:
            create_schema(connection)
            library_id = f"lib_{uuid4().hex}"
            created_at = datetime.now(timezone.utc).isoformat()
            connection.executemany(
                "INSERT INTO library_meta(key, value) VALUES (?, ?)",
                (
                    ("schema_version", str(DB_SCHEMA_VERSION)),
                    ("contract_version", CONTRACT_VERSION),
                    ("library_id", library_id),
                    ("created_at", created_at),
                ),
            )
            seed_ontology(connection)
        else:
            missing = verify_schema(connection)
            if missing:
                raise StrategyLibraryError(
                    "existing library is not a clean Strategy Intelligence "
                    "library; missing tables: "
                    + ", ".join(missing)
                )
            application_id = connection.execute("PRAGMA application_id").fetchone()[0]
            user_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if application_id != SQLITE_APPLICATION_ID:
                raise StrategyLibraryError(
                    "existing database is not a Strategy Intelligence library"
                )
            if user_version != DB_SCHEMA_VERSION:
                raise StrategyLibraryError(
                    f"library schema {user_version} is incompatible with required "
                    f"schema {DB_SCHEMA_VERSION}; rebuild from canonical sources"
                )
            metadata = _library_meta(connection)
            if metadata.get("schema_version") != str(DB_SCHEMA_VERSION):
                raise StrategyLibraryError("library metadata schema_version is inconsistent")
            if metadata.get("contract_version") != CONTRACT_VERSION:
                raise StrategyLibraryError("library metadata contract_version is inconsistent")
            library_id = require_text(metadata.get("library_id"), "library_id")
            created_at = require_text(metadata.get("created_at"), "created_at")

    marker = _marker_payload(
        db_path=db_path,
        library_id=library_id,
        created_at=created_at,
    )
    marker_matches = False
    if marker_path.exists():
        try:
            marker_matches = (
                json.loads(marker_path.read_text(encoding="utf-8")) == marker
            )
        except (OSError, json.JSONDecodeError):
            marker_matches = False
    if not marker_matches:
        _write_marker(marker_path, marker)
    return {
        "root": str(root),
        "db": str(db_path),
        "marker": str(marker_path),
        "sources": str(sources_path),
        "library_id": library_id,
        "schema_version": DB_SCHEMA_VERSION,
        "contract_version": CONTRACT_VERSION,
    }


def validate_library(path: str | Path) -> dict[str, Any]:
    layout = initialize(path)
    source_checks = 0
    asset_checks = 0
    with connect(path) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise StrategyLibraryError(f"SQLite integrity check failed: {integrity}")
        foreign_key_violations = [
            dict(row) for row in connection.execute("PRAGMA foreign_key_check")
        ]
        if foreign_key_violations:
            raise StrategyLibraryError("SQLite foreign key check failed")
        for revision in connection.execute(
            """
            SELECT revision_id, stored_path, canonical_document, canonical_text,
                   canonical_format, document_sha256, text_sha256
            FROM source_revisions
            """
        ):
            if revision["canonical_format"] != "semantic_html":
                raise StrategyLibraryError("unsupported canonical source format")
            stored_file = Path(layout["root"]) / revision["stored_path"]
            bundle_dir = stored_file.parent
            if (
                stored_file.suffix.lower() != ".html"
                or stored_file.is_symlink()
                or bundle_dir.is_symlink()
                or not stored_file.is_file()
                or not bundle_dir.is_dir()
            ):
                raise StrategyLibraryError(
                    f"missing immutable revision file: {revision['stored_path']}"
                )
            asset_rows = connection.execute(
                """
                SELECT relative_path, sha256, media_type, byte_size
                FROM source_revision_assets
                WHERE source_revision_id = ?
                ORDER BY relative_path
                """,
                (revision["revision_id"],),
            ).fetchall()
            asset_hashes: dict[str, str] = {}
            expected_files = {stored_file.name}
            expected_directories: set[str] = set()
            for asset in asset_rows:
                relative_path = _safe_asset_relative_path(asset["relative_path"])
                if relative_path == stored_file.name:
                    raise StrategyLibraryError(
                        "revision asset path collides with canonical HTML"
                    )
                expected_files.add(relative_path)
                parent = PurePosixPath(relative_path).parent
                while parent != PurePosixPath("."):
                    expected_directories.add(parent.as_posix())
                    parent = parent.parent
                tangible = stored_file.parent / relative_path
                if tangible.is_symlink():
                    raise StrategyLibraryError(
                        f"revision asset must not be a symlink: {relative_path}"
                    )
                if not tangible.is_file():
                    raise StrategyLibraryError(
                        f"missing immutable revision asset: {relative_path}"
                    )
                actual_size = tangible.stat().st_size
                actual_hash = _file_sha256(tangible)
                if actual_size != asset["byte_size"] or actual_hash != asset["sha256"]:
                    raise StrategyLibraryError(
                        f"revision asset mismatch: {relative_path}"
                    )
                asset_hashes[relative_path] = actual_hash
                asset_checks += 1
            actual_files: set[str] = set()
            actual_directories: set[str] = set()
            for tangible in bundle_dir.rglob("*"):
                relative_path = tangible.relative_to(bundle_dir).as_posix()
                if tangible.is_symlink():
                    raise StrategyLibraryError(
                        f"revision bundle contains a symlink: {relative_path}"
                    )
                if tangible.is_dir():
                    actual_directories.add(relative_path)
                elif tangible.is_file():
                    actual_files.add(relative_path)
                else:
                    raise StrategyLibraryError(
                        f"revision bundle contains an unsupported filesystem object: "
                        f"{relative_path}"
                    )
            if actual_files != expected_files:
                missing = sorted(expected_files - actual_files)
                unexpected = sorted(actual_files - expected_files)
                raise StrategyLibraryError(
                    "revision bundle file set mismatch: "
                    f"missing={missing}, unexpected={unexpected}"
                )
            if actual_directories != expected_directories:
                missing = sorted(expected_directories - actual_directories)
                unexpected = sorted(actual_directories - expected_directories)
                raise StrategyLibraryError(
                    "revision bundle directory set mismatch: "
                    f"missing={missing}, unexpected={unexpected}"
                )
            try:
                stored_document = stored_file.read_text(encoding="utf-8")
                parsed = parse_semantic_html(
                    stored_document,
                    registered_assets=asset_hashes,
                    asset_hashes=asset_hashes,
                )
            except (
                OSError,
                UnicodeError,
                StrategyValidationError,
            ) as error:
                raise StrategyLibraryError(
                    f"invalid immutable revision document: {revision['stored_path']}"
                ) from error
            if (
                stored_document != revision["canonical_document"]
                or parsed.canonical_document != revision["canonical_document"]
                or parsed.canonical_text != revision["canonical_text"]
                or parsed.document_sha256 != revision["document_sha256"]
                or parsed.text_sha256 != revision["text_sha256"]
            ):
                raise StrategyLibraryError(
                    f"revision content mismatch: {revision['stored_path']}"
                )
            for anchor in connection.execute(
                """
                SELECT exact_text, start_char, end_char, start_element_id,
                       end_element_id, start_element_offset, end_element_offset
                FROM anchors
                WHERE source_revision_id = ?
                ORDER BY start_char, end_char, anchor_id
                """,
                (revision["revision_id"],),
            ):
                start = anchor["start_char"]
                end = anchor["end_char"]
                if parsed.canonical_text[start:end] != anchor["exact_text"]:
                    raise StrategyLibraryError(
                        f"revision anchor excerpt mismatch: {revision['revision_id']}"
                    )
                locator = resolve_evidence(parsed, start, end)
                if (
                    locator.element_id != anchor["start_element_id"]
                    or locator.end_element_id != anchor["end_element_id"]
                    or locator.local_start != anchor["start_element_offset"]
                    or locator.local_end != anchor["end_element_offset"]
                ):
                    raise StrategyLibraryError(
                        f"revision anchor locator mismatch: {revision['revision_id']}"
                    )
            source_checks += 1
    return {
        **layout,
        "integrity": "ok",
        "source_revision_checks": source_checks,
        "source_asset_checks": asset_checks,
    }


def discover_source_files(input_path: str | Path, max_files: int = 1000) -> list[dict]:
    path = Path(input_path).expanduser()
    if not path.exists():
        raise StrategyLibraryError(f"input does not exist: {path}")
    managed_root = (
        path
        if path.is_dir()
        and (path / "library.json").is_file()
        and (path / "strategy-library.sqlite3").is_file()
        else None
    )
    candidates = [path] if path.is_file() else sorted(
        item
        for item in path.rglob("*")
        if item.is_file()
        and item.suffix.lower() in SUPPORTED_FILE_SUFFIXES
        and not any(part.startswith(".") for part in item.parts)
        and not any(part.endswith(".assets") for part in item.parts)
        and not (
            managed_root
            and (
                item in {
                    managed_root / "library.json",
                    managed_root / "strategy-library.sqlite3",
                    managed_root / "strategy-library.sqlite3-shm",
                    managed_root / "strategy-library.sqlite3-wal",
                }
                or managed_root / "sources" in item.parents
            )
        )
    )
    discovered: list[dict[str, Any]] = []
    for item in candidates[:max_files]:
        suffix = item.suffix.lower().lstrip(".")
        discovered.append(
            {
                "path": str(item.resolve()),
                "source_kind": suffix or "file",
                "title": item.stem.replace("-", " ").replace("_", " ").strip(),
            }
        )
    return discovered


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_asset_relative_path(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise StrategyLibraryError("asset relative_path must be non-empty")
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        normalized.startswith("/")
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.as_posix() != normalized
    ):
        raise StrategyLibraryError(f"unsafe asset relative_path: {value}")
    return normalized


def _validate_prepared_assets(
    assets: dict[str, PreparedAsset],
) -> dict[str, PreparedAsset]:
    checked: dict[str, PreparedAsset] = {}
    for key, asset in sorted(assets.items()):
        relative_path = _safe_asset_relative_path(key)
        if not isinstance(asset, PreparedAsset):
            raise StrategyLibraryError(
                f"asset_registry[{relative_path}] must be a PreparedAsset"
            )
        if asset.relative_path != relative_path:
            raise StrategyLibraryError("asset registry key/path mismatch")
        if not asset.source_path.is_file():
            raise StrategyLibraryError(f"asset is missing: {relative_path}")
        actual_hash = _file_sha256(asset.source_path)
        actual_size = asset.source_path.stat().st_size
        if actual_hash != asset.sha256 or actual_size != asset.byte_size:
            raise StrategyLibraryError(
                f"asset changed after source preparation: {relative_path}"
            )
        checked[relative_path] = asset
    return checked


def _validate_structure_rows(
    document: SemanticDocument,
    nodes: list[dict[str, Any]],
    anchors: list[dict[str, Any]],
) -> None:
    node_ids = {node["node_id"] for node in nodes}
    for node in nodes:
        if node["start_char"] < 0 or node["end_char"] < node["start_char"]:
            raise StrategyLibraryError("structural node has invalid text range")
        if node["end_char"] > len(document.canonical_text):
            raise StrategyLibraryError("structural node exceeds canonical text")
        if not node["element_id"] or not str(node["dom_path"]).startswith("/"):
            raise StrategyLibraryError("structural node lacks a portable DOM locator")
    for anchor in anchors:
        start = anchor["start_char"]
        end = anchor["end_char"]
        if anchor["structural_node_id"] not in node_ids:
            raise StrategyLibraryError("anchor references an unknown structural node")
        if document.canonical_text[start:end] != anchor["exact_text"]:
            raise StrategyLibraryError("anchor excerpt does not match canonical text")
        locator = resolve_evidence(document, start, end)
        if (
            anchor["start_element_id"] != locator.element_id
            or anchor["end_element_id"] != locator.end_element_id
            or anchor["start_element_offset"] != locator.local_start
            or anchor["end_element_offset"] != locator.local_end
        ):
            raise StrategyLibraryError(
                "anchor DOM locator does not match canonical text coordinates"
            )


def ingest_source(
    path: str | Path,
    *,
    document: SemanticDocument,
    title: str | None = None,
    creator: str = "",
    source_kind: str | None = None,
    locator: str = "",
    published_at: str | None = None,
    metadata: dict[str, Any] | None = None,
    source_id: str | None = None,
    converter_kind: str | None = None,
    converter_version: str = "1",
    serializer_version: str = "semantic_html",
    parser_version: str = "semantic_html",
    observed_path: str | None = None,
    asset_registry: dict[str, PreparedAsset] | None = None,
) -> dict[str, Any]:
    layout = initialize(path)
    if not isinstance(document, SemanticDocument):
        raise StrategyLibraryError("document must be a SemanticDocument")
    assets = _validate_prepared_assets(asset_registry or {})
    asset_hashes = {key: asset.sha256 for key, asset in assets.items()}
    try:
        canonical = parse_semantic_html(
            document.canonical_document,
            registered_assets=asset_hashes,
            asset_hashes=asset_hashes,
        )
    except StrategyValidationError as error:
        raise StrategyLibraryError("document is not valid semantic_html") from error
    if (
        canonical.canonical_document != document.canonical_document
        or canonical.canonical_text != document.canonical_text
        or canonical.document_sha256 != document.document_sha256
        or canonical.text_sha256 != document.text_sha256
    ):
        raise StrategyLibraryError("SemanticDocument fields are internally inconsistent")
    title = require_text(title or canonical.metadata.get("title"), "title")
    source_kind = require_text(source_kind or "document", "source_kind")
    creator = require_string(creator, "creator")
    locator = require_string(locator, "locator")
    if published_at is not None:
        published_at = require_text(published_at, "published_at")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise StrategyLibraryError("metadata must be an object")
    metadata = {
        **{
            str(key): str(value)
            for key, value in canonical.metadata.items()
            if key not in {"title", "lang"}
        },
        **metadata,
    }
    converter_kind = require_text(
        converter_kind
        or str(
            metadata.get("converter_kind")
            or metadata.get("conversion")
            or source_kind
        ),
        "converter_kind",
    )
    converter_version = require_text(
        str(metadata.get("converter_version") or converter_version),
        "converter_version",
    )
    serializer_version = require_text(serializer_version, "serializer_version")
    parser_version = require_text(parser_version, "parser_version")
    observed_path = require_string(
        observed_path
        or metadata.get("observed_path")
        or metadata.get("source_path"),
        "observed_path",
    )
    document_sha256 = canonical.document_sha256
    text_sha256 = canonical.text_sha256
    identifiers: list[tuple[str, str, float]] = []
    for scheme in ("youtube_id", "isbn", "doi", "canonical_url", "user_key"):
        value = metadata.get(scheme)
        if isinstance(value, str) and value.strip():
            identifiers.append((scheme, value.strip(), 1.0))
    if locator and not identifiers:
        scheme = "canonical_url" if re.match(r"^https?://", locator) else "user_key"
        identifiers.append((scheme, locator, 1.0))

    published_precision = str(
        metadata.get("published_at_precision")
        or ("exact" if published_at else "unknown")
    )
    published_confidence = metadata.get("published_at_confidence")
    if published_at and published_confidence is None:
        published_confidence = 1.0
    source_event_at = metadata.get("source_event_at")
    source_event_precision = str(
        metadata.get("source_event_at_precision")
        or ("exact" if source_event_at else "unknown")
    )
    source_event_confidence = metadata.get("source_event_at_confidence")
    event_uses_publication_fallback = bool(
        metadata.get("event_uses_publication_fallback", False)
    )
    date_metadata_source = require_string(
        metadata.get("date_metadata_source"), "date_metadata_source"
    )
    # Observation-only fields describe where/when a source was seen.  They must
    # not create a new semantic revision when identical canonical content is
    # copied or moved.
    revision_metadata = {
        key: value
        for key, value in metadata.items()
        if key
        not in {
            "observed_path",
            "source_path",
            "file_name",
            "file_size",
            "modified_at",
            "observed_at",
        }
    }
    revision_material = {
        "document_sha256": document_sha256,
        "text_sha256": text_sha256,
        "title": title,
        "creator": creator,
        "source_kind": source_kind,
        "locator": locator,
        "published_at": published_at,
        "published_at_precision": published_precision,
        "published_at_confidence": published_confidence,
        "source_event_at": source_event_at,
        "source_event_at_precision": source_event_precision,
        "source_event_at_confidence": source_event_confidence,
        "event_uses_publication_fallback": event_uses_publication_fallback,
        "date_metadata_source": date_metadata_source,
        "canonical_format": canonical.format_version,
        "converter_kind": converter_kind,
        "converter_version": converter_version,
        "serializer_version": serializer_version,
        "parser_version": parser_version,
        "assets": [
            {
                "relative_path": asset.relative_path,
                "sha256": asset.sha256,
                "media_type": asset.media_type,
                "byte_size": asset.byte_size,
            }
            for asset in assets.values()
        ],
        "metadata": revision_metadata,
    }
    revision_sha256 = hashlib.sha256(
        canonical_json(revision_material).encode("utf-8")
    ).hexdigest()

    connection = connect(path)
    staged_file: Path | None = None
    stored_file: Path | None = None
    try:
        connection.execute("BEGIN IMMEDIATE")
        if source_id is not None:
            source_id = require_id(source_id, "source_id")
        else:
            resolved_ids = {
                row["source_id"]
                for scheme, value, _ in identifiers
                for row in connection.execute(
                    """
                    SELECT source_id FROM source_identifiers
                    WHERE scheme = ? AND value = ?
                    """,
                    (scheme, value),
                )
            }
            if len(resolved_ids) > 1:
                raise StrategyLibraryError(
                    "stable identifiers resolve to multiple sources"
                )
            source_id = next(iter(resolved_ids), None)
            if source_id is None:
                exact = connection.execute(
                    """
                    SELECT source_id FROM source_revisions
                    WHERE document_sha256 = ?
                    ORDER BY created_at, source_id LIMIT 1
                    """,
                    (document_sha256,),
                ).fetchone()
                source_id = exact["source_id"] if exact else None
            if source_id is None and observed_path:
                observation = connection.execute(
                    """
                    SELECT source_id FROM source_observations
                    WHERE observed_path = ?
                    ORDER BY observed_at DESC LIMIT 1
                    """,
                    (observed_path,),
                ).fetchone()
                source_id = observation["source_id"] if observation else None
            if source_id is None:
                identity_material = (
                    f"{identifiers[0][0]}:{identifiers[0][1]}"
                    if identifiers
                    else (
                        f"path:{observed_path}"
                        if observed_path
                        else f"content:{document_sha256}"
                    )
                )
                source_id = stable_id("src", identity_material)

        source = connection.execute(
            "SELECT * FROM sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        existing = connection.execute(
            """
            SELECT revision_id, revision_number FROM source_revisions
            WHERE source_id = ? AND revision_sha256 = ?
            """,
            (source_id, revision_sha256),
        ).fetchone()
        if existing:
            stored = connection.execute(
                """
                SELECT stored_path,
                       (SELECT COUNT(*) FROM anchors
                        WHERE source_revision_id = source_revisions.revision_id) AS anchor_count
                FROM source_revisions WHERE revision_id = ?
                """,
                (existing["revision_id"],),
            ).fetchone()
            for scheme, value, confidence in identifiers:
                identifier_id = stable_id("sid", scheme, value)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO source_identifiers(
                        identifier_id, source_id, scheme, value, confidence
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (identifier_id, source_id, scheme, value, confidence),
                )
            _record_source_observation(
                connection,
                source_id=source_id,
                observed_path=observed_path,
                content_sha256=document_sha256,
                metadata=metadata,
            )
            connection.commit()
            return {
                "source_id": source_id,
                "revision_id": existing["revision_id"],
                "revision_number": existing["revision_number"],
                "anchor_count": stored["anchor_count"],
                "stored_path": stored["stored_path"],
                "status": "unchanged",
                "run_id": _latest_run_id(connection, existing["revision_id"]),
            }
        if not source:
            connection.execute(
                "INSERT INTO sources(source_id) VALUES (?)",
                (source_id,),
            )
            revision_number = 1
            status = "created"
        else:
            revision_number = connection.execute(
                "SELECT COALESCE(MAX(revision_number), 0) + 1 FROM source_revisions "
                "WHERE source_id = ?",
                (source_id,),
            ).fetchone()[0]
            status = "revised"
        for scheme, value, confidence in identifiers:
            conflict = connection.execute(
                """
                SELECT source_id FROM source_identifiers
                WHERE scheme = ? AND value = ?
                """,
                (scheme, value),
            ).fetchone()
            if conflict and conflict["source_id"] != source_id:
                raise StrategyLibraryError(
                    f"identifier {scheme}:{value} belongs to another source"
                )
            identifier_id = stable_id("sid", scheme, value)
            connection.execute(
                """
                INSERT OR IGNORE INTO source_identifiers(
                    identifier_id, source_id, scheme, value, confidence
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (identifier_id, source_id, scheme, value, confidence),
            )
        revision_id = stable_id(
            "rev", source_id, revision_number, revision_sha256
        )
        source_dir = Path(layout["sources"]) / source_id
        source_dir.mkdir(parents=True, exist_ok=True)
        revision_dir = source_dir / revision_id
        staged_dir = source_dir / f".{revision_id}.{uuid4().hex}.staging"
        staged_dir.mkdir(parents=True, exist_ok=False)
        stored_file = revision_dir / f"{revision_id}.html"
        staged_file = staged_dir / f"{revision_id}.html"
        staged_file.write_text(canonical.canonical_document, encoding="utf-8")
        for relative_path, asset in assets.items():
            destination = staged_dir / relative_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(asset.source_path, destination)
            if (
                destination.stat().st_size != asset.byte_size
                or _file_sha256(destination) != asset.sha256
            ):
                raise StrategyLibraryError(
                    f"staged asset verification failed: {relative_path}"
                )
        stored_path = str(stored_file.relative_to(Path(layout["root"])))
        connection.execute(
            """
            INSERT INTO source_revisions(
                revision_id, source_id, revision_number, title, creator,
                source_kind, locator, published_at, published_at_precision,
                published_at_confidence, source_event_at,
                source_event_at_precision, source_event_at_confidence,
                event_uses_publication_fallback, date_metadata_source,
                canonical_document, canonical_text, canonical_format,
                document_sha256, text_sha256,
                revision_sha256, stored_path, converter_kind,
                converter_version, serializer_version, parser_version,
                source_metadata_json
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?
            )
            """,
            (
                revision_id,
                source_id,
                revision_number,
                title,
                creator,
                source_kind,
                locator,
                published_at,
                published_precision,
                published_confidence,
                source_event_at,
                source_event_precision,
                source_event_confidence,
                int(event_uses_publication_fallback),
                date_metadata_source,
                canonical.canonical_document,
                canonical.canonical_text,
                canonical.format_version,
                document_sha256,
                text_sha256,
                revision_sha256,
                stored_path,
                converter_kind,
                converter_version,
                serializer_version,
                parser_version,
                canonical_json(revision_metadata),
            ),
        )
        nodes, anchors = derive_structure(canonical, revision_id)
        _validate_structure_rows(canonical, nodes, anchors)
        for node in nodes:
            connection.execute(
                """
                INSERT INTO structural_nodes(
                    node_id, source_revision_id, parent_node_id, node_kind,
                    tag_name, element_id, dom_path, title, reading_order,
                    start_char, end_char
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node["node_id"],
                    node["source_revision_id"],
                    node["parent_node_id"],
                    node["node_kind"],
                    node["tag_name"],
                    node["element_id"],
                    node["dom_path"],
                    node["title"],
                    node["reading_order"],
                    node["start_char"],
                    node["end_char"],
                ),
            )
        for anchor in anchors:
            connection.execute(
                """
                INSERT INTO anchors(
                    anchor_id, source_revision_id, structural_node_id, anchor_kind,
                    exact_text, start_char, end_char, start_element_id,
                    end_element_id, start_element_offset, end_element_offset,
                    speaker, timestamp_start, timestamp_end
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    anchor["anchor_id"],
                    anchor["source_revision_id"],
                    anchor["structural_node_id"],
                    anchor["anchor_kind"],
                    anchor["exact_text"],
                    anchor["start_char"],
                    anchor["end_char"],
                    anchor["start_element_id"],
                    anchor["end_element_id"],
                    anchor["start_element_offset"],
                    anchor["end_element_offset"],
                    anchor["speaker"],
                    anchor["timestamp_start"],
                    anchor["timestamp_end"],
                ),
            )
        for relative_path, asset in assets.items():
            connection.execute(
                """
                INSERT INTO source_revision_assets(
                    source_revision_id, relative_path, sha256, media_type, byte_size
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    revision_id,
                    relative_path,
                    asset.sha256,
                    asset.media_type,
                    asset.byte_size,
                ),
            )
        connection.execute(
            "UPDATE sources SET current_revision_id = ? WHERE source_id = ?",
            (revision_id, source_id),
        )
        _record_source_observation(
            connection,
            source_id=source_id,
            observed_path=observed_path,
            content_sha256=document_sha256,
            metadata=metadata,
        )
        run = _schedule_ingestion_run(
            connection,
            revision_id,
            pipeline_version="5.0",
            configuration={"source_kind": source_kind},
            prompt_version="none",
        )
        reparsed_stage = parse_semantic_html(
            staged_file.read_text(encoding="utf-8"),
            registered_assets=asset_hashes,
            asset_hashes=asset_hashes,
        )
        if reparsed_stage.document_sha256 != document_sha256:
            raise StrategyLibraryError("staged document verification failed")
        staged_dir.replace(revision_dir)
        staged_file = None
        connection.commit()
    except Exception:
        connection.rollback()
        if "staged_dir" in locals() and staged_dir.exists():
            shutil.rmtree(staged_dir)
        if "revision_dir" in locals() and revision_dir.exists():
            known = connection.execute(
                "SELECT 1 FROM source_revisions WHERE revision_id = ?",
                (revision_id,),
            ).fetchone()
            if not known:
                shutil.rmtree(revision_dir)
        raise
    finally:
        connection.close()
    return {
        "source_id": source_id,
        "revision_id": revision_id,
        "revision_number": revision_number,
        "anchor_count": len(anchors),
        "structural_node_count": len(nodes),
        "stored_path": stored_path,
        "status": status,
        "run_id": run["run_id"],
    }


def _latest_run_id(
    connection: sqlite3.Connection, revision_id: str
) -> str | None:
    row = connection.execute(
        """
        SELECT run_id FROM ingestion_runs
        WHERE revision_id = ?
        ORDER BY started_at DESC, run_id DESC LIMIT 1
        """,
        (revision_id,),
    ).fetchone()
    return row["run_id"] if row else None


def _record_source_observation(
    connection: sqlite3.Connection,
    *,
    source_id: str,
    observed_path: str,
    content_sha256: str,
    metadata: dict[str, Any],
) -> None:
    if not observed_path:
        return
    file_name = str(metadata.get("file_name") or Path(observed_path).name)
    file_size = metadata.get("file_size")
    if isinstance(file_size, bool) or (
        file_size is not None and not isinstance(file_size, int)
    ):
        file_size = None
    modified_at = metadata.get("modified_at")
    observed_at = str(
        metadata.get("observed_at") or datetime.now(timezone.utc).isoformat()
    )
    observation_id = stable_id(
        "obs", source_id, observed_path, content_sha256
    )
    connection.execute(
        """
        INSERT OR IGNORE INTO source_observations(
            observation_id, source_id, observed_path, file_name, file_size,
            modified_at, content_sha256, observed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            observation_id,
            source_id,
            observed_path,
            file_name,
            file_size,
            modified_at,
            content_sha256,
            observed_at,
        ),
    )


def _anchor_row(connection: sqlite3.Connection, anchor_id: str) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT a.*, r.source_id, r.revision_number, r.title AS source_title,
               r.creator, r.source_kind, r.locator, r.published_at,
               a.source_revision_id AS revision_id
        FROM anchors a
        JOIN source_revisions r ON r.revision_id = a.source_revision_id
        WHERE a.anchor_id = ?
        """,
        (anchor_id,),
    ).fetchone()
    if not row:
        raise StrategyLibraryError(f"unknown anchor_id: {anchor_id}")
    return row


def _anchor_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def list_anchors(
    path: str | Path,
    *,
    source_id: str | None = None,
    revision_id: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    initialize(path)
    limit = require_integer(limit, "limit", minimum=1, maximum=2000)
    if source_id is not None:
        source_id = require_id(source_id, "source_id")
    if revision_id is not None:
        revision_id = require_id(revision_id, "revision_id")
    with connect(path) as connection:
        if revision_id is None:
            if source_id is None:
                raise StrategyLibraryError("source_id or revision_id is required")
            row = connection.execute(
                "SELECT current_revision_id FROM sources WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            if not row:
                raise StrategyLibraryError(f"unknown source_id: {source_id}")
            revision_id = row["current_revision_id"]
        rows = connection.execute(
            """
            SELECT a.*, r.source_id, r.revision_number, r.title AS source_title,
                   r.creator, r.source_kind, r.locator, r.published_at,
                   a.source_revision_id AS revision_id
            FROM anchors a
            JOIN source_revisions r ON r.revision_id = a.source_revision_id
            WHERE a.source_revision_id = ?
            ORDER BY a.start_char, a.end_char, a.anchor_id
            LIMIT ?
            """,
            (revision_id, limit),
        ).fetchall()
    return [_anchor_dict(row) for row in rows]


def add_anchor(path: str | Path, payload: dict[str, Any]) -> dict[str, Any]:
    del path, payload
    raise StrategyLibraryError(
        "anchors are immutable DOM-derived evidence locators; "
        "rebuild the canonical semantic HTML document to change them"
    )


def read_context(
    path: str | Path,
    anchor_id: str,
    *,
    before: int = 1,
    after: int = 1,
    include_parent: bool = True,
) -> dict[str, Any]:
    initialize(path)
    anchor_id = require_id(anchor_id, "anchor_id")
    before = require_integer(before, "before", minimum=0, maximum=20)
    after = require_integer(after, "after", minimum=0, maximum=20)
    with connect(path) as connection:
        focus = _anchor_row(connection, anchor_id)
        all_rows = connection.execute(
            """
            SELECT a.*, r.source_id, r.revision_number, r.title AS source_title,
                   r.creator, r.source_kind, r.locator, r.published_at,
                   a.source_revision_id AS revision_id
            FROM anchors a
            JOIN source_revisions r ON r.revision_id = a.source_revision_id
            WHERE a.source_revision_id = ?
            ORDER BY a.start_char, a.end_char, a.anchor_id
            """,
            (focus["revision_id"],),
        ).fetchall()
        focus_index = next(
            index
            for index, row in enumerate(all_rows)
            if row["anchor_id"] == anchor_id
        )
        rows = all_rows[
            max(0, focus_index - before) : focus_index + after + 1
        ]
        parent = None
    return {
        "focus": _anchor_dict(focus),
        "parent": parent,
        "envelope": [_anchor_dict(row) for row in rows],
    }


def _canonical_key(payload: dict[str, Any]) -> str:
    explicit = payload.get("canonical_key")
    if isinstance(explicit, str) and explicit.strip():
        return normalize_identity(explicit)
    basis = payload.get("principle") or payload.get("title") or payload.get("summary")
    return normalize_identity(require_text(basis, "canonical_key or principle"))


def _alias_keys(payload: dict[str, Any], canonical_key: str) -> list[str]:
    aliases = payload.get("aliases", [])
    if not isinstance(aliases, list):
        raise StrategyLibraryError("aliases must be an array")
    normalized: list[str] = []
    for index, alias in enumerate(aliases):
        value = normalize_identity(require_text(alias, f"aliases[{index}]"))
        if value != canonical_key and value not in normalized:
            normalized.append(value)
    return normalized


def _material_payload(payload: dict[str, Any]) -> dict[str, Any]:
    claim_type = payload.get("claim_type", "statement")
    if claim_type not in CLAIM_TYPES:
        raise StrategyLibraryError(f"claim_type must be one of {sorted(CLAIM_TYPES)}")
    principle = require_text(
        payload.get("principle") or payload.get("title"), "principle"
    )
    title = str(payload.get("title") or principle).strip()
    attributes = payload.get("attributes", {})
    if not isinstance(attributes, dict):
        raise StrategyLibraryError("attributes must be an object")
    return {
        "claim_type": claim_type,
        "title": require_text(title, "title"),
        "principle": principle,
        "mechanism": require_string(payload.get("mechanism"), "mechanism"),
        "applicability": require_string(
            payload.get("applicability"), "applicability"
        ),
        "contraindications": require_string(
            payload.get("contraindications"), "contraindications"
        ),
        "summary": require_string(payload.get("summary"), "summary"),
        "confidence": validate_confidence(payload.get("confidence", 0.8)),
        "attributes": attributes,
    }


def _validate_evidence(
    connection: sqlite3.Connection, evidence: Any
) -> list[dict[str, Any]]:
    if evidence is None:
        return []
    if not isinstance(evidence, list):
        raise StrategyLibraryError("evidence must be an array")
    validated: list[dict[str, Any]] = []
    for item in evidence:
        if not isinstance(item, dict):
            raise StrategyLibraryError("each evidence item must be an object")
        require_only_keys(
            item,
            {
                "anchor_id",
                "evidence_role",
                "exact_excerpt",
                "confidence",
                "note",
            },
            "evidence item",
        )
        anchor_id = require_id(item.get("anchor_id"), "evidence.anchor_id")
        anchor = _anchor_row(connection, anchor_id)
        excerpt = require_text(
            item.get("exact_excerpt", anchor["exact_text"]),
            "evidence.exact_excerpt",
        )
        if excerpt not in anchor["exact_text"]:
            raise StrategyLibraryError(
                f"exact_excerpt is not a verbatim substring of anchor {anchor_id}"
            )
        evidence_role = require_text(
            item.get("evidence_role", "support"), "evidence.evidence_role"
        )
        if evidence_role not in EVIDENCE_ROLES:
            raise StrategyLibraryError(
                f"evidence.evidence_role must be one of {sorted(EVIDENCE_ROLES)}"
            )
        validated.append(
            {
                "anchor_id": anchor_id,
                "evidence_role": evidence_role,
                "exact_excerpt": excerpt,
                "confidence": validate_confidence(
                    item.get("confidence", 1.0), "evidence.confidence"
                ),
                "note": require_string(item.get("note"), "evidence.note"),
            }
        )
    return validated


def add_knowledge_object(path: str | Path, payload: dict[str, Any]) -> dict[str, Any]:
    initialize(path)
    if not isinstance(payload, dict):
        raise StrategyLibraryError("object input must be an object")
    require_only_keys(
        payload,
        {
            "object_type",
            "canonical_key",
            "aliases",
            "claim_type",
            "title",
            "principle",
            "mechanism",
            "applicability",
            "contraindications",
            "summary",
            "confidence",
            "attributes",
            "evidence",
            "carry_forward_evidence_ids",
        },
        "knowledge object",
    )
    object_type = require_text(payload.get("object_type", "framework"), "object_type")
    canonical_key = _canonical_key(payload)
    alias_keys = _alias_keys(payload, canonical_key)
    material = _material_payload(payload)
    material_sha = hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()
    with connect(path) as connection:
        identity_keys = [canonical_key, *alias_keys]
        placeholders = ",".join("?" for _ in identity_keys)
        matches = connection.execute(
            f"""
            SELECT DISTINCT o.*
            FROM knowledge_objects o
            LEFT JOIN object_aliases a ON a.object_id = o.object_id
            WHERE o.object_type = ?
              AND (o.canonical_key IN ({placeholders})
                   OR a.alias_key IN ({placeholders}))
            """,
            (object_type, *identity_keys, *identity_keys),
        ).fetchall()
        if len(matches) > 1:
            raise StrategyLibraryError(
                "canonical key and aliases resolve to multiple objects; "
                "resolve the identity conflict before writing"
            )
        existing = matches[0] if matches else None
        if existing:
            object_id = existing["object_id"]
            current = connection.execute(
                "SELECT * FROM object_versions WHERE version_id = ?",
                (existing["current_version_id"],),
            ).fetchone()
            if current["material_sha256"] == material_sha:
                version_id = current["version_id"]
                version_number = current["version_number"]
                status = "evidence_added"
                version_created = False
            else:
                version_number = current["version_number"] + 1
                version_id = stable_id(
                    "ver", object_id, version_number, material_sha
                )
                status = "version_created"
                version_created = True
        else:
            object_id = stable_id("obj", object_type, canonical_key)
            connection.execute(
                """
                INSERT INTO knowledge_objects(object_id, object_type, canonical_key)
                VALUES (?, ?, ?)
                """,
                (object_id, object_type, canonical_key),
            )
            version_number = 1
            version_id = stable_id("ver", object_id, version_number, material_sha)
            status = "created"
            version_created = True

        for alias_key in {
            canonical_key,
            *alias_keys,
        } - {existing["canonical_key"] if existing else canonical_key}:
            conflict = connection.execute(
                """
                SELECT o.object_id
                FROM knowledge_objects o
                LEFT JOIN object_aliases a ON a.object_id = o.object_id
                WHERE o.object_type = ?
                  AND (o.canonical_key = ? OR a.alias_key = ?)
                """,
                (object_type, alias_key, alias_key),
            ).fetchone()
            if conflict and conflict["object_id"] != object_id:
                raise StrategyLibraryError(
                    f"alias {alias_key!r} already belongs to another object"
                )
            connection.execute(
                """
                INSERT OR IGNORE INTO object_aliases(object_type, alias_key, object_id)
                VALUES (?, ?, ?)
                """,
                (object_type, alias_key, object_id),
            )

        if version_created:
            recorded_at = datetime.now(timezone.utc).isoformat()
            supersedes_version_id = (
                existing["current_version_id"] if existing else None
            )
            connection.execute(
                """
                INSERT INTO object_versions(
                    version_id, object_id, version_number, claim_type, title,
                    principle, mechanism, applicability, contraindications,
                    summary, confidence, attributes_json, material_sha256,
                    recorded_at, supersedes_version_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    object_id,
                    version_number,
                    material["claim_type"],
                    material["title"],
                    material["principle"],
                    material["mechanism"],
                    material["applicability"],
                    material["contraindications"],
                    material["summary"],
                    material["confidence"],
                    canonical_json(material["attributes"]),
                    material_sha,
                    recorded_at,
                    supersedes_version_id,
                ),
            )
            if supersedes_version_id:
                connection.execute(
                    """
                    UPDATE object_versions SET retired_at = ?
                    WHERE version_id = ? AND retired_at IS NULL
                    """,
                    (recorded_at, supersedes_version_id),
                )
            connection.execute(
                "UPDATE knowledge_objects SET current_version_id = ? "
                "WHERE object_id = ?",
                (version_id, object_id),
            )

        evidence = _validate_evidence(connection, payload.get("evidence", []))
        carry_ids = payload.get("carry_forward_evidence_ids", [])
        if not isinstance(carry_ids, list) or any(
            not isinstance(item, str) or not item.strip() for item in carry_ids
        ):
            raise StrategyLibraryError(
                "carry_forward_evidence_ids must be an array of identifiers"
            )
        if len(carry_ids) != len(set(carry_ids)):
            raise StrategyLibraryError(
                "carry_forward_evidence_ids must contain unique values"
            )
        carried: list[dict[str, Any]] = []
        if carry_ids:
            if not existing or not version_created:
                raise StrategyLibraryError(
                    "carry_forward_evidence_ids requires a new version of an existing object"
                )
            placeholders = ",".join("?" for _ in carry_ids)
            carried = [
                dict(row)
                for row in connection.execute(
                    f"""
                    SELECT anchor_id, evidence_role, exact_excerpt, confidence, note
                    FROM object_evidence
                    WHERE version_id = ? AND evidence_id IN ({placeholders})
                    """,
                    (existing["current_version_id"], *carry_ids),
                )
            ]
            if len(carried) != len(carry_ids):
                raise StrategyLibraryError(
                    "every carry_forward_evidence_id must belong to the prior current version"
                )
        combined_evidence = [*carried, *evidence]
        if not combined_evidence:
            raise StrategyLibraryError(
                "evidence must contain at least one anchor for a knowledge object"
            )
        added = 0
        for item in combined_evidence:
            evidence_id = stable_id(
                "evi",
                version_id,
                item["anchor_id"],
                item["evidence_role"],
                item["exact_excerpt"],
            )
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO object_evidence(
                    evidence_id, version_id, anchor_id,
                    evidence_role, exact_excerpt, confidence, note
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
            added += cursor.rowcount
        if status == "evidence_added" and added == 0:
            status = "unchanged"
        rebuild_search_document(connection, version_id)
    result = get_knowledge_object(path, object_id)
    result["write_status"] = status
    result["evidence_added"] = added
    return result


def _evidence_records(
    connection: sqlite3.Connection,
    *,
    table: str,
    parent_field: str,
    parent_id: str,
    role_field: str = "evidence_role",
) -> list[dict[str, Any]]:
    rows = connection.execute(
        f"""
        SELECT e.evidence_id, e.{role_field} AS evidence_role, e.exact_excerpt,
               e.confidence, e.note, a.anchor_id, a.anchor_kind,
               a.start_char, a.end_char, a.start_element_id, a.end_element_id,
               a.start_element_offset, a.end_element_offset, a.speaker,
               a.timestamp_start, a.timestamp_end,
               r.revision_id, r.revision_number, r.source_id,
               r.title AS source_title,
               r.creator, r.source_kind, r.locator, r.published_at
        FROM {table} e
        JOIN anchors a ON a.anchor_id = e.anchor_id
        JOIN source_revisions r ON r.revision_id = a.source_revision_id
        WHERE e.{parent_field} = ?
        ORDER BY r.source_id, r.revision_number, a.start_char, e.evidence_id
        """,
        (parent_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _evidence_for_version(
    connection: sqlite3.Connection, version_id: str
) -> list[dict[str, Any]]:
    return _evidence_records(
        connection,
        table="object_evidence",
        parent_field="version_id",
        parent_id=version_id,
    )


def _relationships_for_version(
    connection: sqlite3.Connection, version_id: str
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT r.relationship_id, source.object_id AS source_object_id,
               r.source_version_id, target.object_id AS target_object_id,
               r.target_version_id, r.relationship_type, r.claim_type,
               r.summary, r.confidence, r.recorded_at AS created_at,
               r.recorded_at, r.retired_at
        FROM object_relationships r
        JOIN object_versions source ON source.version_id = r.source_version_id
        JOIN object_versions target ON target.version_id = r.target_version_id
        WHERE r.source_version_id = ? OR r.target_version_id = ?
        ORDER BY relationship_type, relationship_id
        """,
        (version_id, version_id),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        result = dict(row)
        result["evidence"] = _evidence_records(
            connection,
            table="relationship_evidence",
            parent_field="relationship_id",
            parent_id=row["relationship_id"],
        )
        results.append(result)
    return results


def _positions_for_version(
    connection: sqlite3.Connection, version_id: str
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT p.position_assertion_id AS position_id,
               p.position_assertion_id, p.thinker_id, t.thinker_name,
               v.object_id, p.object_version_id AS version_id, p.stance,
               p.position_summary AS summary, p.context_qualifiers_json,
               p.confidence, p.observed_at, p.observed_at_precision,
               p.valid_from, p.valid_to, p.recorded_at AS created_at,
               p.recorded_at, p.retired_at, p.review_state
        FROM thinker_position_assertions p
        JOIN thinkers t ON t.thinker_id = p.thinker_id
        JOIN object_versions v ON v.version_id = p.object_version_id
        WHERE p.object_version_id = ?
        ORDER BY t.thinker_name, p.stance
        """,
        (version_id,),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        result = dict(row)
        result["evidence"] = _evidence_records(
            connection,
            table="thinker_position_evidence",
            parent_field="position_assertion_id",
            parent_id=row["position_assertion_id"],
            role_field="support_type",
        )
        results.append(result)
    return results


def get_knowledge_object(
    path: str | Path, object_id: str, version_id: str | None = None
) -> dict[str, Any]:
    initialize(path)
    object_id = require_id(object_id, "object_id")
    if version_id is not None:
        version_id = require_id(version_id, "version_id")
    with connect(path) as connection:
        obj = connection.execute(
            "SELECT * FROM knowledge_objects WHERE object_id = ?", (object_id,)
        ).fetchone()
        if not obj:
            raise StrategyLibraryError(f"unknown object_id: {object_id}")
        version_id = version_id or obj["current_version_id"]
        version = connection.execute(
            "SELECT * FROM object_versions WHERE version_id = ? AND object_id = ?",
            (version_id, object_id),
        ).fetchone()
        if not version:
            raise StrategyLibraryError(f"unknown version_id: {version_id}")
        history = connection.execute(
            """
            SELECT version_id, version_number, material_sha256,
                   recorded_at AS created_at, recorded_at, retired_at,
                   supersedes_version_id
            FROM object_versions WHERE object_id = ? ORDER BY version_number
            """,
            (object_id,),
        ).fetchall()
        result = {
            "object_id": obj["object_id"],
            "object_type": obj["object_type"],
            "canonical_key": obj["canonical_key"],
            "aliases": [
                row["alias_key"]
                for row in connection.execute(
                    """
                    SELECT alias_key FROM object_aliases
                    WHERE object_id = ? ORDER BY alias_key
                    """,
                    (object_id,),
                )
            ],
            "current_version_id": obj["current_version_id"],
            "version": {
                **dict(version),
                "created_at": version["recorded_at"],
                "attributes": json.loads(version["attributes_json"]),
            },
            "version_history": [dict(row) for row in history],
            "evidence": _evidence_for_version(connection, version_id),
            "relationships": _relationships_for_version(connection, version_id),
            "thinker_positions": _positions_for_version(connection, version_id),
        }
        result["version"].pop("attributes_json", None)
        return result


def add_relationship(path: str | Path, payload: dict[str, Any]) -> dict[str, Any]:
    initialize(path)
    if not isinstance(payload, dict):
        raise StrategyLibraryError("relationship input must be an object")
    require_only_keys(
        payload,
        {
            "source_object_id",
            "source_version_id",
            "target_object_id",
            "target_version_id",
            "relationship_type",
            "claim_type",
            "summary",
            "confidence",
            "evidence",
            "direction",
        },
        "relationship",
    )
    source_object_id = require_id(
        payload.get("source_object_id"), "source_object_id"
    )
    target_object_id = require_id(
        payload.get("target_object_id"), "target_object_id"
    )
    relationship_type = require_text(
        payload.get("relationship_type"), "relationship_type"
    )
    claim_type = require_text(payload.get("claim_type"), "claim_type")
    direction = require_text(payload.get("direction", "forward"), "direction")
    summary = require_text(payload.get("summary"), "summary")
    confidence = validate_confidence(payload.get("confidence", 0.8))
    with connect(path) as connection:
        report = ValidationReport()
        current_versions: dict[str, str | None] = {}
        for object_id, field in (
            (source_object_id, "source_object_id"),
            (target_object_id, "target_object_id"),
        ):
            row = connection.execute(
                "SELECT current_version_id FROM knowledge_objects WHERE object_id = ?",
                (object_id,),
            ).fetchone()
            if row is None or row["current_version_id"] is None:
                report.add(
                    "RELATION_ENDPOINT_DOMAIN_INVALID",
                    entity_kind="object_relationship",
                    path=field,
                    value=object_id,
                    rule_id="object.relationship.endpoint",
                    message="Relationship object or its current version does not exist.",
                )
                current_versions[object_id] = None
            else:
                current_versions[object_id] = str(row["current_version_id"])
        if not report.valid:
            report.add(
                "CHECK_SKIPPED_PREREQUISITE",
                entity_kind="object_relationship",
                path="endpoints",
                value=[source_object_id, target_object_id],
                rule_id="object.relationship.endpoint.prerequisite",
                message="Version, lifecycle, and evidence checks were skipped.",
            )
            report.raise_for_errors()
        source_version_id = (
            require_id(payload["source_version_id"], "source_version_id")
            if payload.get("source_version_id") is not None
            else str(current_versions[source_object_id])
        )
        target_version_id = (
            require_id(payload["target_version_id"], "target_version_id")
            if payload.get("target_version_id") is not None
            else str(current_versions[target_object_id])
        )
        endpoint_rows: dict[str, sqlite3.Row] = {}
        for object_id, version_id, field in (
            (source_object_id, source_version_id, "source_version_id"),
            (target_object_id, target_version_id, "target_version_id"),
        ):
            version = connection.execute(
                """SELECT version_id, object_id, retired_at FROM object_versions
                   WHERE object_id = ? AND version_id = ?""",
                (object_id, version_id),
            ).fetchone()
            if version is None:
                report.add(
                    "RELATION_ENDPOINT_DOMAIN_INVALID",
                    entity_kind="object_relationship",
                    path=field,
                    value=version_id,
                    rule_id="object.relationship.version",
                    message="Version does not belong to its relationship object.",
                )
            else:
                endpoint_rows[field] = version
        if relationship_type in OBJECT_RELATIONSHIP_TYPES:
            source_version_id, target_version_id = normalize_relation_endpoints(
                OBJECT_FAMILY,
                relationship_type,
                source_version_id,
                target_version_id,
            )
        relationship_id = stable_id(
            "rel",
            source_version_id,
            target_version_id,
            relationship_type,
            claim_type,
            summary,
        )
        if len(endpoint_rows) != 2:
            report.add(
                "CHECK_SKIPPED_PREREQUISITE",
                entity_kind="object_relationship",
                entity_id=relationship_id,
                path="endpoints",
                value=[source_version_id, target_version_id],
                rule_id="object.relationship.version.prerequisite",
                message="Registry lifecycle validation was skipped.",
            )
            report.raise_for_errors()
        try:
            evidence = _validate_evidence(connection, payload.get("evidence", []))
        except StrategyLibraryError as error:
            evidence = []
            report.add(
                "RELATION_EVIDENCE_INVALID",
                entity_kind="object_relationship",
                entity_id=relationship_id,
                path="evidence",
                value=payload.get("evidence"),
                rule_id="object.relationship.evidence",
                message=str(error),
            )
        evidence_anchor_ids = tuple(item["anchor_id"] for item in evidence)
        report.extend(
            validate_canonical_relation(
                family=OBJECT_FAMILY,
                relation_name=relationship_type,
                source_domain="object_version",
                target_domain="object_version",
                source_id=source_version_id,
                target_id=target_version_id,
                claim_type=claim_type,
                direction=direction,
                source_retired=endpoint_rows["source_version_id"]["retired_at"]
                is not None,
                target_retired=endpoint_rows["target_version_id"]["retired_at"]
                is not None,
                evidence_anchor_ids=evidence_anchor_ids,
                entity_kind="object_relationship",
                entity_id=relationship_id,
            ).issues
        )
        report.raise_for_errors()
        connection.execute(
            """
            INSERT OR IGNORE INTO object_relationships(
                relationship_id, source_version_id, target_version_id,
                relationship_type, claim_type, summary, confidence
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                relationship_id,
                source_version_id,
                target_version_id,
                relationship_type,
                claim_type,
                summary,
                confidence,
            ),
        )
        for item in evidence:
            evidence_id = stable_id(
                "evi",
                relationship_id,
                item["anchor_id"],
                item["evidence_role"],
                item["exact_excerpt"],
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO relationship_evidence(
                    evidence_id, relationship_id, anchor_id, evidence_role,
                    exact_excerpt, confidence, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    relationship_id,
                    item["anchor_id"],
                    item["evidence_role"],
                    item["exact_excerpt"],
                    item["confidence"],
                    item["note"],
                ),
            )
        return next(
            item
            for item in _relationships_for_version(connection, source_version_id)
            if item["relationship_id"] == relationship_id
        )


def add_thinker_position(path: str | Path, payload: dict[str, Any]) -> dict[str, Any]:
    initialize(path)
    if not isinstance(payload, dict):
        raise StrategyLibraryError("thinker position input must be an object")
    require_only_keys(
        payload,
        {
            "thinker_name",
            "object_id",
            "version_id",
            "stance",
            "summary",
            "confidence",
            "evidence",
            "context_qualifiers",
            "observed_at",
            "observed_at_precision",
            "observed_at_source",
            "valid_from",
            "valid_to",
            "valid_time_precision",
            "valid_time_confidence",
            "review_state",
        },
        "thinker position",
    )
    thinker_name = require_text(payload.get("thinker_name"), "thinker_name")
    normalized_name = normalize_text(thinker_name).lower()
    object_id = require_id(payload.get("object_id"), "object_id")
    stance = require_text(payload.get("stance", "endorses"), "stance")
    summary = require_text(payload.get("summary"), "summary")
    confidence = validate_confidence(payload.get("confidence", 0.8))
    context_qualifiers = payload.get("context_qualifiers", {})
    if not isinstance(context_qualifiers, dict):
        raise StrategyLibraryError("context_qualifiers must be an object")
    with connect(path) as connection:
        obj = connection.execute(
            "SELECT current_version_id FROM knowledge_objects WHERE object_id = ?",
            (object_id,),
        ).fetchone()
        if not obj:
            raise StrategyLibraryError(f"unknown object_id: {object_id}")
        version_id = (
            require_id(payload["version_id"], "version_id")
            if payload.get("version_id") is not None
            else obj["current_version_id"]
        )
        if not connection.execute(
            """
            SELECT 1 FROM object_versions
            WHERE object_id = ? AND version_id = ?
            """,
            (object_id, version_id),
        ).fetchone():
            raise StrategyLibraryError("version_id does not belong to object_id")
        thinker = connection.execute(
            "SELECT thinker_id FROM thinkers WHERE normalized_name = ?",
            (normalized_name,),
        ).fetchone()
        thinker_id = (
            thinker["thinker_id"]
            if thinker
            else stable_id("thk", normalized_name)
        )
        if not thinker:
            connection.execute(
                """
                INSERT INTO thinkers(thinker_id, thinker_name, normalized_name)
                VALUES (?, ?, ?)
                """,
                (thinker_id, thinker_name, normalized_name),
            )
        position_id = stable_id("pos", thinker_id, version_id, stance, summary)
        evidence = _validate_evidence(connection, payload.get("evidence", []))
        if not evidence:
            raise StrategyLibraryError(
                "evidence must contain at least one anchor for a thinker position"
            )
        observed_at = payload.get("observed_at")
        observed_at_precision = payload.get("observed_at_precision")
        observed_at_source = require_string(
            payload.get("observed_at_source"), "observed_at_source"
        )
        if observed_at is None:
            dated_source = connection.execute(
                """
                SELECT r.source_event_at, r.source_event_at_precision,
                       r.published_at, r.published_at_precision
                FROM anchors a
                JOIN source_revisions r ON r.revision_id = a.source_revision_id
                WHERE a.anchor_id = ?
                """,
                (evidence[0]["anchor_id"],),
            ).fetchone()
            if dated_source["source_event_at"]:
                observed_at = dated_source["source_event_at"]
                observed_at_precision = dated_source["source_event_at_precision"]
                observed_at_source = observed_at_source or "source_event_at"
            elif dated_source["published_at"]:
                observed_at = dated_source["published_at"]
                observed_at_precision = dated_source["published_at_precision"]
                observed_at_source = observed_at_source or "published_at"
        if observed_at is not None:
            observed_at = require_text(observed_at, "observed_at")
        observed_at_precision = require_string(
            observed_at_precision, "observed_at_precision", "unknown"
        ) or "unknown"
        valid_from = payload.get("valid_from")
        valid_to = payload.get("valid_to")
        if valid_from is not None:
            valid_from = require_text(valid_from, "valid_from")
        if valid_to is not None:
            valid_to = require_text(valid_to, "valid_to")
        valid_time_precision = require_string(
            payload.get("valid_time_precision"),
            "valid_time_precision",
            "unknown",
        ) or "unknown"
        valid_time_confidence = payload.get("valid_time_confidence")
        if valid_time_confidence is not None:
            valid_time_confidence = validate_confidence(
                valid_time_confidence, "valid_time_confidence"
            )
        review_state = require_string(
            payload.get("review_state"), "review_state", "unreviewed"
        ) or "unreviewed"
        connection.execute(
            """
            INSERT OR IGNORE INTO thinker_position_assertions(
                position_assertion_id, thinker_id, object_version_id, stance,
                position_summary, context_qualifiers_json, confidence,
                observed_at, observed_at_precision, observed_at_source,
                valid_from, valid_to, valid_time_precision,
                valid_time_confidence, review_state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                position_id,
                thinker_id,
                version_id,
                stance,
                summary,
                canonical_json(context_qualifiers),
                confidence,
                observed_at,
                observed_at_precision,
                observed_at_source,
                valid_from,
                valid_to,
                valid_time_precision,
                valid_time_confidence,
                review_state,
            ),
        )
        for item in evidence:
            evidence_id = stable_id(
                "evi",
                position_id,
                item["anchor_id"],
                item["evidence_role"],
                item["exact_excerpt"],
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO thinker_position_evidence(
                    evidence_id, position_assertion_id, anchor_id, support_type,
                    exact_excerpt, confidence, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    position_id,
                    item["anchor_id"],
                    item["evidence_role"],
                    item["exact_excerpt"],
                    item["confidence"],
                    item["note"],
                ),
            )
        return next(
            item
            for item in _positions_for_version(connection, version_id)
            if item["position_id"] == position_id
        )


def get_thinker_view(path: str | Path, thinker_id: str) -> dict[str, Any]:
    """Generate a thinker view from normalized positions and current objects."""
    initialize(path)
    thinker_lookup = require_text(thinker_id, "thinker_id")
    with connect(path) as connection:
        thinker = connection.execute(
            """
            SELECT * FROM thinkers
            WHERE thinker_id = ? OR normalized_name = ?
            """,
            (thinker_lookup, normalize_text(thinker_lookup).lower()),
        ).fetchone()
        if not thinker:
            raise StrategyLibraryError(f"unknown thinker: {thinker_lookup}")
        rows = connection.execute(
            """
            SELECT p.position_assertion_id AS position_id,
                   p.position_assertion_id, v.object_id,
                   p.object_version_id AS version_id, p.stance,
                   p.position_summary AS summary, p.confidence,
                   p.observed_at, p.observed_at_precision,
                   p.valid_from, p.valid_to, p.recorded_at AS created_at,
                   p.recorded_at, p.retired_at, p.review_state
            FROM thinker_position_assertions p
            JOIN object_versions v ON v.version_id = p.object_version_id
            WHERE p.thinker_id = ?
            ORDER BY COALESCE(p.observed_at, p.recorded_at),
                     p.confidence DESC, v.object_id, p.position_assertion_id
            """,
            (thinker["thinker_id"],),
        ).fetchall()
        sourced_positions = []
        for row in rows:
            position = dict(row)
            position["evidence"] = _evidence_records(
                connection,
                table="thinker_position_evidence",
                parent_field="position_assertion_id",
                parent_id=row["position_assertion_id"],
                role_field="support_type",
            )
            sourced_positions.append(position)
    positions = [
        {
            **position,
            "object": get_knowledge_object(
                path, position["object_id"], version_id=position["version_id"]
            ),
        }
        for position in sourced_positions
    ]
    return {
        "thinker_id": thinker["thinker_id"],
        "thinker_name": thinker["thinker_name"],
        "generated": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "position_count": len(positions),
        "positions": positions,
        "object_types": sorted(
            {position["object"]["object_type"] for position in positions}
        ),
        "relationship_types": sorted(
            {
                relation["relationship_type"]
                for position in positions
                for relation in position["object"]["relationships"]
            }
        ),
    }


def validate_query_request(request: Any) -> dict[str, Any]:
    if not isinstance(request, dict):
        raise StrategyLibraryError("query request must be a JSON object")
    require_only_keys(
        request,
        {
            "contract_version",
            "operation",
            "request_id",
            "query",
            "context",
            "limit",
            "candidate_limit",
            "trace_mode",
            "as_of",
            "filters",
            "graph_query",
        },
        "query request",
    )
    version = request.get("contract_version")
    if version != CONTRACT_VERSION:
        raise StrategyLibraryError(
            f"contract_version must be {CONTRACT_VERSION!r}"
        )
    if request.get("operation") != "query":
        raise StrategyLibraryError("operation must be 'query'")
    query = require_text(request.get("query"), "query")
    raw_limit = request.get("limit", 5)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        raise StrategyLibraryError("limit must be an integer")
    limit = raw_limit
    if not 1 <= limit <= 20:
        raise StrategyLibraryError("limit must be between 1 and 20")
    request_id = request.get("request_id")
    if request_id is not None:
        request_id = require_text(request_id, "request_id")
    context = request.get("context", {})
    if not isinstance(context, dict):
        raise StrategyLibraryError("context must be an object")
    candidate_limit = require_integer(
        request.get("candidate_limit", 50),
        "candidate_limit",
        minimum=limit,
        maximum=500,
    )
    trace_mode = request.get("trace_mode", "ephemeral")
    if trace_mode not in {"ephemeral", "debug", "bookmark"}:
        raise StrategyLibraryError(
            "trace_mode must be ephemeral, debug, or bookmark"
        )
    as_of = request.get("as_of")
    if as_of is not None:
        if not isinstance(as_of, dict):
            raise StrategyLibraryError("as_of must be an object")
        require_only_keys(as_of, {"valid_at", "recorded_at"}, "as_of")
        valid_at = require_text(as_of.get("valid_at"), "as_of.valid_at")
        try:
            parsed_valid_at = datetime.fromisoformat(
                valid_at[:-1] + "+00:00"
                if valid_at.endswith("Z")
                else valid_at
            )
        except ValueError as exc:
            raise StrategyLibraryError(
                "as_of.valid_at must be an ISO-8601 date-time"
            ) from exc
        if parsed_valid_at.tzinfo is None:
            raise StrategyLibraryError(
                "as_of.valid_at must include a timezone"
            )
        if as_of.get("recorded_at") is not None:
            recorded_at = require_text(
                as_of["recorded_at"], "as_of.recorded_at"
            )
            try:
                parsed_recorded_at = datetime.fromisoformat(
                    recorded_at[:-1] + "+00:00"
                    if recorded_at.endswith("Z")
                    else recorded_at
                )
            except ValueError as exc:
                raise StrategyLibraryError(
                    "as_of.recorded_at must be an ISO-8601 date-time"
                ) from exc
            if parsed_recorded_at.tzinfo is None:
                raise StrategyLibraryError(
                    "as_of.recorded_at must include a timezone"
                )
    filters = request.get("filters", {})
    if not isinstance(filters, dict):
        raise StrategyLibraryError("filters must be an object")
    require_only_keys(
        filters,
        {
            "object_types",
            "claim_types",
            "thinker_ids",
            "ontology_term_version_ids",
            "min_confidence",
        },
        "filters",
    )
    object_types = filters.get("object_types", [])
    claim_types = filters.get("claim_types", [])
    thinker_ids = filters.get("thinker_ids", [])
    ontology_term_version_ids = filters.get("ontology_term_version_ids", [])
    for field, values in (
        ("filters.object_types", object_types),
        ("filters.thinker_ids", thinker_ids),
        ("filters.ontology_term_version_ids", ontology_term_version_ids),
    ):
        if not isinstance(values, list) or any(
            not isinstance(item, str) or not item.strip() for item in values
        ):
            raise StrategyLibraryError(
                f"{field} must be an array of non-empty strings"
            )
        if len(values) != len(set(values)):
            raise StrategyLibraryError(f"{field} must contain unique values")
    if not isinstance(claim_types, list) or any(
        item not in CLAIM_TYPES for item in claim_types
    ):
        raise StrategyLibraryError(
            f"filters.claim_types must contain only {sorted(CLAIM_TYPES)}"
        )
    if len(claim_types) != len(set(claim_types)):
        raise StrategyLibraryError("filters.claim_types must contain unique values")
    for index, thinker_id in enumerate(thinker_ids):
        require_id(thinker_id, f"filters.thinker_ids[{index}].thinker_id")
    validate_confidence(
        filters.get("min_confidence", 0.0), "filters.min_confidence"
    )
    graph_query = request.get("graph_query")
    if graph_query is not None and not isinstance(graph_query, dict):
        raise StrategyLibraryError("graph_query must be an object")
    if graph_query is not None:
        route_probe = route_strategy_query({"query": query, **graph_query})
        if not route_probe["validation"]["valid"]:
            raise StrategyLibraryError(
                "graph_query violates the closed routing contract"
            )
    return {
        "contract_version": version,
        "operation": "query",
        "request_id": request_id,
        "query": query,
        "context": context,
        "limit": limit,
        "candidate_limit": candidate_limit,
        "trace_mode": trace_mode,
        "as_of": as_of,
        "graph_query": dict(graph_query) if graph_query is not None else None,
        "filters": {
            **filters,
            "object_types": object_types,
            "claim_types": claim_types,
            "thinker_ids": thinker_ids,
            "ontology_term_version_ids": ontology_term_version_ids,
        },
    }


def validate_query_response(response: Any) -> dict[str, Any]:
    """Validate response invariants that JSON Schema cannot compare."""

    if not isinstance(response, dict):
        raise StrategyLibraryError("query response must be a JSON object")
    allowed_response_keys = {
        "contract_version",
        "operation",
        "request_id",
        "status",
        "execution_kind",
        "hybrid_retrieval_used",
        "query",
        "result_count",
        "results",
        "ranking",
        "library_snapshot",
        "retrieval_trace",
        "query_route",
        "graph_result",
        "validation",
        "abstention",
        "limitations",
    }
    required_response_keys = allowed_response_keys - {"request_id"}
    if (
        set(response) - allowed_response_keys
        or not required_response_keys <= set(response)
    ):
        raise StrategyLibraryError(
            "query response contains unknown or missing fields"
        )
    if response["contract_version"] != CONTRACT_VERSION:
        raise StrategyLibraryError("query response contract_version is invalid")
    if response["operation"] != "query":
        raise StrategyLibraryError("query response operation is invalid")
    if not isinstance(response["query"], str) or not response["query"].strip():
        raise StrategyLibraryError("query response query is invalid")
    forbidden_fields = {
        "canonical_document",
        "canonical_text",
        "stored_path",
        "raw_html",
        "raw_text",
        "source_payload",
        "source_text",
        "full_text",
        "full_document",
        "document_html",
        "document_text",
        "source_metadata_json",
        "attributes_json",
        "qualifiers_json",
        "context_qualifiers_json",
    }

    def reject_forbidden(value: Any) -> None:
        if isinstance(value, dict):
            if forbidden_fields & set(value):
                raise StrategyLibraryError(
                    "query response exposes forbidden raw-source fields"
                )
            for item in value.values():
                reject_forbidden(item)
        elif isinstance(value, list):
            for item in value:
                reject_forbidden(item)

    reject_forbidden(response)
    snapshot = response["library_snapshot"]
    if not isinstance(snapshot, dict) or set(snapshot) != {
        "library_id",
        "storage_schema_version",
        "ontology_release_id",
        "snapshot_sha256",
        "generated_at",
    }:
        raise StrategyLibraryError("library snapshot shape is invalid")
    if snapshot["storage_schema_version"] != DB_SCHEMA_VERSION:
        raise StrategyLibraryError("library snapshot schema version is invalid")
    if not isinstance(snapshot["library_id"], str) or not snapshot["library_id"]:
        raise StrategyLibraryError("library snapshot library_id is invalid")
    if (
        not isinstance(snapshot["snapshot_sha256"], str)
        or re.fullmatch(r"[a-f0-9]{64}", snapshot["snapshot_sha256"]) is None
    ):
        raise StrategyLibraryError("library snapshot identity is invalid")
    try:
        generated_at = datetime.fromisoformat(
            snapshot["generated_at"].replace("Z", "+00:00")
        )
    except (AttributeError, ValueError) as exc:
        raise StrategyLibraryError(
            "library snapshot generated_at is invalid"
        ) from exc
    if generated_at.tzinfo is None:
        raise StrategyLibraryError(
            "library snapshot generated_at must include a timezone"
        )
    execution_kind = response.get("execution_kind")
    status = response.get("status")
    results = response.get("results")
    ranking = response.get("ranking")
    graph_result = response.get("graph_result")
    result_count = response.get("result_count")
    if not isinstance(results, list) or not isinstance(ranking, list):
        raise StrategyLibraryError("query response results and ranking must be arrays")
    if isinstance(result_count, bool) or not isinstance(result_count, int):
        raise StrategyLibraryError("query response result_count must be an integer")
    if execution_kind == "hybrid_retrieval":
        if not response.get("hybrid_retrieval_used") or graph_result is not None:
            raise StrategyLibraryError("hybrid response execution fields conflict")
        if status not in {"ok", "fallback"} or result_count != len(results):
            raise StrategyLibraryError("hybrid response count or status is inconsistent")
    elif execution_kind == "graph_plan":
        if response.get("hybrid_retrieval_used") or not isinstance(
            graph_result, dict
        ):
            raise StrategyLibraryError("graph response execution fields conflict")
        final_result = graph_result.get("final_result")
        if not isinstance(final_result, list) or result_count != len(final_result):
            raise StrategyLibraryError("graph response result_count is inconsistent")
        if status != graph_result.get("status") or results or ranking:
            raise StrategyLibraryError("graph response status or ranking is inconsistent")
    elif execution_kind == "none":
        if (
            response.get("hybrid_retrieval_used")
            or graph_result is not None
            or result_count != 0
            or results
            or ranking
            or status not in {"abstained", "clarification"}
        ):
            raise StrategyLibraryError("non-executed response fields conflict")
    else:
        raise StrategyLibraryError("query response execution_kind is invalid")

    for card in results:
        if not isinstance(card, dict):
            raise StrategyLibraryError("query response object cards must be objects")
        card_keys = {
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
            "evidence",
        }
        if set(card) != card_keys:
            raise StrategyLibraryError("query response object card shape is invalid")
        if (
            isinstance(card["version_number"], bool)
            or not isinstance(card["version_number"], int)
            or card["version_number"] < 1
            or isinstance(card["confidence"], bool)
            or not isinstance(card["confidence"], (int, float))
            or not math.isfinite(float(card["confidence"]))
            or not 0.0 <= float(card["confidence"]) <= 1.0
        ):
            raise StrategyLibraryError(
                "query response object version or confidence is invalid"
            )
        for evidence in card.get("evidence", ()):
            if not isinstance(evidence, dict):
                raise StrategyLibraryError("query evidence must be an object")
            evidence_keys = {
                "evidence_id",
                "anchor_id",
                "source_revision_id",
                "source_id",
                "source_title",
                "structural_node_id",
                "exact_excerpt",
                "start_char",
                "end_char",
                "element_locator",
                "portable_href",
                "portable_href_unavailable_reason",
                "speaker",
                "timestamp_start",
                "timestamp_end",
                "published_at",
                "source_event_at",
                "evidence_role",
                "confidence",
                "note",
            }
            if set(evidence) != evidence_keys:
                raise StrategyLibraryError("query evidence shape is invalid")
            start_char = evidence["start_char"]
            end_char = evidence["end_char"]
            evidence_confidence = evidence["confidence"]
            if (
                isinstance(start_char, bool)
                or isinstance(end_char, bool)
                or not isinstance(start_char, int)
                or not isinstance(end_char, int)
                or start_char < 0
                or end_char <= start_char
                or isinstance(evidence_confidence, bool)
                or not isinstance(evidence_confidence, (int, float))
                or not math.isfinite(float(evidence_confidence))
                or not 0.0 <= float(evidence_confidence) <= 1.0
            ):
                raise StrategyLibraryError(
                    "query evidence offsets or confidence are invalid"
                )
            locator = evidence.get("element_locator")
            if not isinstance(locator, dict):
                raise StrategyLibraryError("query evidence locator is required")
            start_offset = locator.get("start_element_offset")
            end_offset = locator.get("end_element_offset")
            if (
                isinstance(start_offset, bool)
                or isinstance(end_offset, bool)
                or not isinstance(start_offset, int)
                or not isinstance(end_offset, int)
                or start_offset < 0
                or end_offset < 0
                or (
                    locator.get("start_element_id")
                    == locator.get("end_element_id")
                    and end_offset < start_offset
                )
            ):
                raise StrategyLibraryError("query evidence element range is invalid")
            timestamp_start = evidence.get("timestamp_start")
            timestamp_end = evidence.get("timestamp_end")
            for timestamp in (timestamp_start, timestamp_end):
                if timestamp is not None and (
                    isinstance(timestamp, bool)
                    or not isinstance(timestamp, (int, float))
                    or not math.isfinite(float(timestamp))
                    or float(timestamp) < 0.0
                ):
                    raise StrategyLibraryError(
                        "query evidence timestamp is invalid"
                    )
            if (
                timestamp_start is not None
                and timestamp_end is not None
                and float(timestamp_end) < float(timestamp_start)
            ):
                raise StrategyLibraryError("query evidence timestamp range is invalid")
            href = evidence.get("portable_href")
            href_reason = evidence.get("portable_href_unavailable_reason")
            if href is None:
                if not isinstance(href_reason, str) or not href_reason:
                    raise StrategyLibraryError(
                        "unavailable portable href requires a reason"
                    )
            else:
                if not isinstance(href, str) or href.count("#") != 1:
                    raise StrategyLibraryError(
                        "portable href is unsafe or inconsistent"
                    )
                href_path, fragment = href.split("#", 1)
                decoded_path = unquote(href_path)
                if (
                    href.startswith("/")
                    or decoded_path.startswith("/")
                    or "%" in href_path
                    or "\\" in decoded_path
                    or ":" in decoded_path
                    or "?" in decoded_path
                    or ".." in PurePosixPath(decoded_path).parts
                    or PurePosixPath(decoded_path).suffix.casefold() != ".html"
                    or not fragment
                    or fragment != locator.get("start_element_id")
                    or href_reason is not None
                ):
                    raise StrategyLibraryError(
                        "portable href is unsafe or inconsistent"
                    )
    ranking_ids: list[str] = []
    for entry in ranking:
        if not isinstance(entry, dict) or set(entry) != {
            "version_id",
            "mmr_score",
            "relevance_score",
            "max_similarity",
        }:
            raise StrategyLibraryError("query ranking entry shape is invalid")
        scores = (
            entry["mmr_score"],
            entry["relevance_score"],
            entry["max_similarity"],
        )
        if any(
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not math.isfinite(float(score))
            for score in scores
        ) or not 0.0 <= float(entry["max_similarity"]) <= 1.0:
            raise StrategyLibraryError("query ranking score is invalid")
        ranking_ids.append(str(entry["version_id"]))
    result_ids = [str(card["version_id"]) for card in results]
    if (
        len(ranking_ids) != len(set(ranking_ids))
        or set(ranking_ids) != set(result_ids)
    ):
        raise StrategyLibraryError(
            "query ranking does not match returned object versions"
        )
    trace = response.get("retrieval_trace")
    if not isinstance(trace, dict) or set(trace) != {
        "retrieval_run_id",
        "persisted",
        "candidates",
        "signals",
        "paths",
    }:
        raise StrategyLibraryError("retrieval trace shape is invalid")
    for candidate in trace["candidates"]:
        if not isinstance(candidate, dict) or set(candidate) != {
            "version_id",
            "final_rank",
            "final_score",
            "selected",
            "exclusion_reason",
        }:
            raise StrategyLibraryError("retrieval candidate shape is invalid")
        if (
            isinstance(candidate["final_rank"], bool)
            or not isinstance(candidate["final_rank"], int)
            or candidate["final_rank"] < 1
            or isinstance(candidate["final_score"], bool)
            or not isinstance(candidate["final_score"], (int, float))
            or not math.isfinite(float(candidate["final_score"]))
            or not isinstance(candidate["selected"], bool)
        ):
            raise StrategyLibraryError("retrieval candidate values are invalid")
    for signal in trace["signals"]:
        if not isinstance(signal, dict) or set(signal) != {
            "version_id",
            "signal_type",
            "raw_score",
            "rank",
            "normalized_contribution",
            "details",
        }:
            raise StrategyLibraryError("retrieval signal shape is invalid")
        for score in (
            signal["raw_score"],
            signal["normalized_contribution"],
        ):
            if score is not None and (
                isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(float(score))
            ):
                raise StrategyLibraryError("retrieval signal score is invalid")
        if signal["rank"] is not None and (
            isinstance(signal["rank"], bool)
            or not isinstance(signal["rank"], int)
            or signal["rank"] < 1
        ):
            raise StrategyLibraryError("retrieval signal rank is invalid")
    for path in trace["paths"]:
        if not isinstance(path, dict) or set(path) != {
            "object_version_id",
            "path",
            "relationships",
            "hops",
            "contribution",
            "hub_penalty",
        }:
            raise StrategyLibraryError("retrieval path shape is invalid")
        if (
            isinstance(path["hops"], bool)
            or not isinstance(path["hops"], int)
            or path["hops"] < 1
            or any(
                isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(float(score))
                for score in (path["contribution"], path["hub_penalty"])
            )
            or float(path["hub_penalty"]) < 0.0
        ):
            raise StrategyLibraryError("retrieval path values are invalid")
    query_route = response.get("query_route")
    if query_route is not None:
        route_keys = {
            "router_version",
            "query_plan_contract_version",
            "status",
            "route",
            "classifier_calls",
            "intents",
            "subjects",
            "unresolved_subjects",
            "entity_filters",
            "evidence_policy",
            "graph_policy",
            "output",
            "subplans",
            "combination",
            "final_operation_id",
            "plan",
            "rejected_plan",
            "fallback",
            "clarification",
            "executor_validation",
            "validation",
        }
        if not isinstance(query_route, dict) or set(query_route) - route_keys:
            raise StrategyLibraryError("query route shape is invalid")
    if isinstance(graph_result, dict):
        graph_result_keys = {
            "contract_version",
            "status",
            "execution_kind",
            "hybrid_retrieval_used",
            "ontology_release_id",
            "operation_results",
            "final_result",
            "budgets",
            "diagnostics",
            "abstention",
            "validation",
        }
        if set(graph_result) != graph_result_keys:
            raise StrategyLibraryError("graph result shape is invalid")
        for operation in graph_result["operation_results"]:
            if not isinstance(operation, dict) or set(operation) != {
                "operation_id",
                "operation",
                "item_count",
                "truncated",
                "items",
            }:
                raise StrategyLibraryError("graph operation result shape is invalid")
        for item in graph_result.get("final_result", ()):
            if not isinstance(item, dict):
                raise StrategyLibraryError("graph result items must be objects")
            for edge in item.get("evidence_path", {}).get("edges", ()):
                if (
                    isinstance(edge, dict)
                    and edge.get("direct") is True
                    and edge.get("derived") is True
                ):
                    raise StrategyLibraryError(
                        "graph edge cannot be both direct and derived"
                    )
    return response


def query_contract_response(
    path: str | Path, request: dict[str, Any]
) -> dict[str, Any]:
    layout = initialize(path)
    normalized = validate_query_request(request)
    with connect(path) as connection:
        ontology_release_id = active_release_id(connection)
        snapshot_material = {
            "library_id": layout["library_id"],
            "schema_version": DB_SCHEMA_VERSION,
            "ontology_release_id": ontology_release_id,
            "revisions": [
                tuple(row)
                for row in connection.execute(
                    """
                    SELECT revision_id, revision_sha256
                    FROM source_revisions ORDER BY revision_id
                    """
                )
            ],
            "object_versions": [
                row[0]
                for row in connection.execute(
                    """
                    SELECT current_version_id FROM knowledge_objects
                    WHERE current_version_id IS NOT NULL
                    ORDER BY current_version_id
                    """
                )
            ],
        }
        snapshot_sha256 = hashlib.sha256(
            canonical_json(snapshot_material).encode("utf-8")
        ).hexdigest()
        retrieval_context = {
            **normalized["context"],
            "trace_mode": normalized["trace_mode"],
        }
        if normalized["as_of"] is not None:
            retrieval_context["as_of"] = normalized["as_of"]
        query_route = None
        graph_plan = None
        should_retrieve = True
        if normalized["graph_query"] is not None:
            query_route = route_strategy_query(
                {
                    "query": normalized["query"],
                    **normalized["graph_query"],
                }
            )
            if query_route["status"] == "planned":
                graph_plan = query_route["plan"]
            elif query_route["status"] != "fallback":
                should_retrieve = False
        if should_retrieve:
            result = retrieve(
                connection,
                normalized["query"],
                limit=normalized["limit"],
                candidate_limit=normalized["candidate_limit"],
                ontology_release_id=ontology_release_id,
                context=retrieval_context,
                filters=normalized["filters"],
                persist_trace=normalized["trace_mode"] != "ephemeral",
                library_snapshot_sha256=snapshot_sha256,
                graph_plan=graph_plan,
            )
        else:
            route_status = str(query_route["status"])
            result = {
                "status": route_status,
                "execution_kind": "none",
                "hybrid_retrieval_used": False,
                "result_count": 0,
                "results": [],
                "ranking": [],
                "trace": {
                    "retrieval_run_id": None,
                    "persisted": False,
                    "candidates": [],
                    "signals": [],
                    "paths": [],
                },
                "graph_result": None,
                "validation": query_route["validation"],
                "abstention": {
                    "code": (
                        "query_clarification_required"
                        if route_status == "clarification"
                        else "query_route_abstained"
                    ),
                    "reason": (
                        query_route.get("clarification")
                        or "The query router rejected the explicit graph request."
                    ),
                },
            }
        response_status = result["status"]
        if query_route is not None and query_route["status"] == "fallback":
            response_status = "fallback"
    response = {
        "contract_version": CONTRACT_VERSION,
        "operation": "query",
        "status": response_status,
        "execution_kind": result["execution_kind"],
        "hybrid_retrieval_used": result["hybrid_retrieval_used"],
        "query": normalized["query"],
        "result_count": result["result_count"],
        "results": result["results"],
        "ranking": result["ranking"],
        "library_snapshot": {
            "library_id": layout["library_id"],
            "storage_schema_version": DB_SCHEMA_VERSION,
            "ontology_release_id": ontology_release_id,
            "snapshot_sha256": snapshot_sha256,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "retrieval_trace": result["trace"],
        "query_route": query_route,
        "graph_result": result["graph_result"],
        "validation": result["validation"],
        "abstention": result["abstention"],
        "limitations": [
            "retrieval uses exact, BM25, ontology, bounded graph, and diversity signals.",
            "Dense embeddings and learned reranking remain metric-gated.",
            "Confidence describes evidentiary support, not predicted outcomes.",
        ],
    }
    if normalized["request_id"] is not None:
        response["request_id"] = normalized["request_id"]
    return validate_query_response(response)


def library_status(path: str | Path) -> dict[str, Any]:
    layout = initialize(path)
    with connect(path) as connection:
        tables = {
            "sources": "sources",
            "source_revisions": "source_revisions",
            "source_identifiers": "source_identifiers",
            "source_observations": "source_observations",
            "source_revision_assets": "source_revision_assets",
            "structural_nodes": "structural_nodes",
            "anchors": "anchors",
            "ingestion_runs": "ingestion_runs",
            "processing_units": "processing_units",
            "section_assessments": "section_assessments",
            "knowledge_objects": "knowledge_objects",
            "object_aliases": "object_aliases",
            "object_versions": "object_versions",
            "object_evidence_links": "object_evidence",
            "thinkers": "thinkers",
            "thinker_positions": "thinker_position_assertions",
            "thinker_evidence_links": "thinker_position_evidence",
            "relationships": "object_relationships",
            "relationship_evidence_links": "relationship_evidence",
        }
        counts = {
            name: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for name, table in tables.items()
        }
    return {
        "root": layout["root"],
        "db": layout["db"],
        "marker": layout["marker"],
        "library_id": layout["library_id"],
        "contract_version": CONTRACT_VERSION,
        "storage_schema_version": DB_SCHEMA_VERSION,
        "counts": counts,
    }


def start_ingestion_run(
    path: str | Path,
    revision_id: str,
    *,
    pipeline_version: str = PIPELINE_VERSION,
    configuration: dict[str, Any] | None = None,
    prompt_version: str = "none",
) -> dict[str, Any]:
    initialize(path)
    revision_id = require_id(revision_id, "revision_id")
    if configuration is not None and not isinstance(configuration, dict):
        raise StrategyLibraryError("configuration must be an object")
    pipeline_version = require_text(pipeline_version, "pipeline_version")
    if pipeline_version != PIPELINE_VERSION:
        raise StrategyLibraryError(
            f"pipeline_version must be {PIPELINE_VERSION}"
        )
    with connect(path) as connection:
        try:
            return _schedule_ingestion_run(
                connection,
                revision_id,
                pipeline_version=pipeline_version,
                configuration=configuration,
                prompt_version=require_text(prompt_version, "prompt_version"),
            )
        except ValueError as exc:
            raise StrategyLibraryError(str(exc)) from exc


def lease_processing_unit(
    path: str | Path,
    run_id: str,
    *,
    lease_owner: str,
    lease_seconds: int = 300,
) -> dict[str, Any] | None:
    initialize(path)
    run_id = require_id(run_id, "run_id")
    lease_seconds = require_integer(
        lease_seconds, "lease_seconds", minimum=1, maximum=86400
    )
    with connect(path) as connection:
        try:
            return _lease_next_processing_unit(
                connection,
                run_id,
                lease_owner=require_text(lease_owner, "lease_owner"),
                lease_seconds=lease_seconds,
            )
        except ValueError as exc:
            raise StrategyLibraryError(str(exc)) from exc


def complete_processing_unit(
    path: str | Path,
    unit_id: str,
    *,
    assessment_status: str,
    proposal_count: int = 0,
    assessment_summary: str = "",
    reviewer_state: str = "unreviewed",
) -> dict[str, Any]:
    initialize(path)
    unit_id = require_id(unit_id, "unit_id")
    proposal_count = require_integer(
        proposal_count, "proposal_count", minimum=0
    )
    with connect(path) as connection:
        try:
            return _complete_processing_unit(
                connection,
                unit_id,
                assessment_status=require_text(
                    assessment_status, "assessment_status"
                ),
                proposal_count=proposal_count,
                assessment_summary=require_string(
                    assessment_summary, "assessment_summary"
                ),
                reviewer_state=require_text(reviewer_state, "reviewer_state"),
            )
        except ValueError as exc:
            raise StrategyLibraryError(str(exc)) from exc


def fail_processing_unit(
    path: str | Path,
    unit_id: str,
    *,
    error: str,
    ambiguous: bool = False,
) -> dict[str, Any]:
    initialize(path)
    unit_id = require_id(unit_id, "unit_id")
    if not isinstance(ambiguous, bool):
        raise StrategyLibraryError("ambiguous must be boolean")
    with connect(path) as connection:
        try:
            return _fail_processing_unit(
                connection,
                unit_id,
                error=require_text(error, "error"),
                ambiguous=ambiguous,
            )
        except ValueError as exc:
            raise StrategyLibraryError(str(exc)) from exc


def resume_ingestion_run(
    path: str | Path,
    run_id: str,
    *,
    include_ambiguous: bool = False,
) -> dict[str, Any]:
    initialize(path)
    run_id = require_id(run_id, "run_id")
    if not isinstance(include_ambiguous, bool):
        raise StrategyLibraryError("include_ambiguous must be boolean")
    with connect(path) as connection:
        try:
            return _resume_ingestion_run(
                connection,
                run_id,
                include_ambiguous=include_ambiguous,
            )
        except ValueError as exc:
            raise StrategyLibraryError(str(exc)) from exc


def get_ingestion_run(path: str | Path, run_id: str) -> dict[str, Any]:
    initialize(path)
    run_id = require_id(run_id, "run_id")
    with connect(path) as connection:
        try:
            return _ingestion_run_status(connection, run_id)
        except ValueError as exc:
            raise StrategyLibraryError(str(exc)) from exc
