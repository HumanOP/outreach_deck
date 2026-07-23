"""Deterministic exports and clean semantic-HTML source rebuilds.

The canonical source bundle is the durable compatibility boundary. Derived
objects are intentionally excluded from rebuilds and can be regenerated from
verified semantic HTML, exact structure, anchors, and registered assets.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any, Iterable

from semantic_html import SemanticDocument, parse_semantic_html
from strategy_ingestion import schedule_ingestion_run
from strategy_library import (
    StrategyLibraryError,
    canonical_json,
    connect,
    dump_json,
    initialize,
    stable_id,
    validate_library,
)
from strategy_structure import derive_structure
from strategy_validation import StrategyValidationError


SOURCE_BUNDLE_FORMAT = "strategy-intelligence-source-bundle"
SOURCE_BUNDLE_SCHEMA_VERSION = 4
NEO4J_EXPORT_FORMAT = "strategy-intelligence-neo4j-projection"

STRUCTURE_FIELDS = (
    "node_id",
    "source_revision_id",
    "parent_node_id",
    "node_kind",
    "tag_name",
    "element_id",
    "dom_path",
    "title",
    "reading_order",
    "start_char",
    "end_char",
)
ANCHOR_FIELDS = (
    "anchor_id",
    "source_revision_id",
    "structural_node_id",
    "anchor_kind",
    "exact_text",
    "start_char",
    "end_char",
    "start_element_id",
    "end_element_id",
    "start_element_offset",
    "end_element_offset",
    "speaker",
    "timestamp_start",
    "timestamp_end",
)
ASSET_FIELDS = (
    "source_revision_id",
    "relative_path",
    "sha256",
    "media_type",
    "byte_size",
)
REVISION_DB_FIELDS = (
    "revision_id",
    "source_id",
    "revision_number",
    "title",
    "creator",
    "source_kind",
    "locator",
    "published_at",
    "published_at_precision",
    "published_at_confidence",
    "source_event_at",
    "source_event_at_precision",
    "source_event_at_confidence",
    "event_uses_publication_fallback",
    "date_metadata_source",
    "canonical_document",
    "canonical_text",
    "canonical_format",
    "document_sha256",
    "text_sha256",
    "revision_sha256",
    "stored_path",
    "converter_kind",
    "converter_version",
    "serializer_version",
    "parser_version",
    "source_metadata_json",
    "created_at",
)


def _empty_output(path: str | Path) -> Path:
    output = Path(path).expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise StrategyLibraryError(f"output directory must be empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    return output


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(dump_json(payload) + "\n", encoding="utf-8")


def _rows(connection: sqlite3.Connection, query: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in connection.execute(query, tuple(params))]


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_json(value: Any) -> str:
    return _sha256_bytes(canonical_json(value).encode("utf-8"))


def _safe_relative_path(value: Any, *, label: str, suffix: str | None = None) -> str:
    if not isinstance(value, str) or not value:
        raise StrategyLibraryError(f"{label} must be a non-empty relative path")
    if "\\" in value:
        raise StrategyLibraryError(f"unsafe {label}: {value}")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or any(part in {"", ".", ".."} for part in path.parts)
        or ":" in value
        or "?" in value
        or "#" in value
    ):
        raise StrategyLibraryError(f"unsafe {label}: {value}")
    if suffix is not None and path.suffix.lower() != suffix:
        raise StrategyLibraryError(f"{label} must end in {suffix}: {value}")
    return value


def _path_under(root: Path, relative_path: str, *, label: str) -> Path:
    relative_path = _safe_relative_path(relative_path, label=label)
    candidate = root.joinpath(*PurePosixPath(relative_path).parts)
    root_resolved = root.resolve()
    try:
        candidate.resolve().relative_to(root_resolved)
    except ValueError as error:
        raise StrategyLibraryError(f"{label} escapes its bundle root") from error
    current = root
    for part in PurePosixPath(relative_path).parts:
        current = current / part
        if current.is_symlink():
            raise StrategyLibraryError(f"{label} must not traverse a symlink")
    return candidate


def _ordered_projection(
    rows: Iterable[dict[str, Any]], fields: tuple[str, ...]
) -> list[dict[str, Any]]:
    return [{field: row[field] for field in fields} for row in rows]


def _structure_sha256(nodes: Iterable[dict[str, Any]]) -> str:
    return _sha256_json(_ordered_projection(nodes, STRUCTURE_FIELDS))


def _anchor_sha256(anchors: Iterable[dict[str, Any]]) -> str:
    return _sha256_json(_ordered_projection(anchors, ANCHOR_FIELDS))


def _asset_manifest_sha256(assets: Iterable[dict[str, Any]]) -> str:
    return _sha256_json(_ordered_projection(assets, ASSET_FIELDS))


def _revision_material_sha256(
    revision: dict[str, Any], assets: list[dict[str, Any]]
) -> str:
    try:
        metadata = json.loads(revision["source_metadata_json"])
    except (KeyError, json.JSONDecodeError, TypeError) as error:
        raise StrategyLibraryError(
            f"invalid source metadata for revision {revision.get('revision_id')}"
        ) from error
    material = {
        "document_sha256": revision["document_sha256"],
        "text_sha256": revision["text_sha256"],
        "title": revision["title"],
        "creator": revision["creator"],
        "source_kind": revision["source_kind"],
        "locator": revision["locator"],
        "published_at": revision["published_at"],
        "published_at_precision": revision["published_at_precision"],
        "published_at_confidence": revision["published_at_confidence"],
        "source_event_at": revision["source_event_at"],
        "source_event_at_precision": revision["source_event_at_precision"],
        "source_event_at_confidence": revision["source_event_at_confidence"],
        "event_uses_publication_fallback": bool(
            revision["event_uses_publication_fallback"]
        ),
        "date_metadata_source": revision["date_metadata_source"],
        "canonical_format": revision["canonical_format"],
        "converter_kind": revision["converter_kind"],
        "converter_version": revision["converter_version"],
        "serializer_version": revision["serializer_version"],
        "parser_version": revision["parser_version"],
        "assets": [
            {
                "relative_path": asset["relative_path"],
                "sha256": asset["sha256"],
                "media_type": asset["media_type"],
                "byte_size": asset["byte_size"],
            }
            for asset in assets
        ],
        "metadata": metadata,
    }
    return _sha256_json(material)


def _database_fingerprint(
    connection: sqlite3.Connection,
    revision: dict[str, Any],
    assets: list[dict[str, Any]],
) -> dict[str, Any]:
    revision_id = revision["revision_id"]
    nodes = _rows(
        connection,
        """
        SELECT node_id, source_revision_id, parent_node_id, node_kind,
               tag_name, element_id, dom_path, title, reading_order,
               start_char, end_char
        FROM structural_nodes
        WHERE source_revision_id = ?
        ORDER BY reading_order, node_id
        """,
        (revision_id,),
    )
    anchors = _rows(
        connection,
        """
        SELECT anchor_id, source_revision_id, structural_node_id, anchor_kind,
               exact_text, start_char, end_char, start_element_id,
               end_element_id, start_element_offset, end_element_offset,
               speaker, timestamp_start, timestamp_end
        FROM anchors
        WHERE source_revision_id = ?
        ORDER BY start_char, end_char, anchor_id
        """,
        (revision_id,),
    )
    if not nodes or not anchors:
        raise StrategyLibraryError(
            f"revision has incomplete deterministic structure: {revision_id}"
        )
    return {
        "document_sha256": revision["document_sha256"],
        "text_sha256": revision["text_sha256"],
        "revision_sha256": revision["revision_sha256"],
        "structure_sha256": _structure_sha256(nodes),
        "anchor_sha256": _anchor_sha256(anchors),
        "asset_manifest_sha256": _asset_manifest_sha256(assets),
        "structural_node_count": len(nodes),
        "anchor_count": len(anchors),
        "asset_count": len(assets),
    }


def _assert_revision_identity(
    revision: dict[str, Any], assets: list[dict[str, Any]]
) -> None:
    computed_revision_sha256 = _revision_material_sha256(revision, assets)
    if computed_revision_sha256 != revision["revision_sha256"]:
        raise StrategyLibraryError(
            f"revision metadata hash mismatch: {revision['revision_id']}"
        )
    expected_revision_id = stable_id(
        "rev",
        revision["source_id"],
        revision["revision_number"],
        revision["revision_sha256"],
    )
    if expected_revision_id != revision["revision_id"]:
        raise StrategyLibraryError(
            f"revision ID is not deterministic: {revision['revision_id']}"
        )


def _copy_verified(
    source: Path,
    destination: Path,
    expected_sha256: str,
    *,
    expected_size: int | None = None,
) -> None:
    if source.is_symlink() or not source.is_file():
        raise StrategyLibraryError(f"source bundle member is not a regular file: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    actual = _sha256_bytes(destination.read_bytes())
    if actual != expected_sha256:
        destination.unlink(missing_ok=True)
        raise StrategyLibraryError(f"copied file hash mismatch: {source}")
    if expected_size is not None and destination.stat().st_size != expected_size:
        destination.unlink(missing_ok=True)
        raise StrategyLibraryError(f"copied file size mismatch: {source}")


def export_source_bundle(library_root: str | Path, output_dir: str | Path) -> dict[str, Any]:
    """Export a portable, independently verifiable semantic-HTML corpus."""

    validation = validate_library(library_root)
    output = _empty_output(output_dir)
    root = Path(validation["root"])
    with connect(library_root) as connection:
        sources = _rows(
            connection,
            "SELECT * FROM sources ORDER BY source_id",
        )
        identifiers = _rows(
            connection,
            "SELECT * FROM source_identifiers ORDER BY scheme, value",
        )
        observations = _rows(
            connection,
            """
            SELECT * FROM source_observations
            ORDER BY source_id, observed_path, content_sha256
            """,
        )
        revisions = _rows(
            connection,
            """
            SELECT revision_id, source_id, revision_number, title, creator,
                   source_kind, locator, published_at, published_at_precision,
                   published_at_confidence, source_event_at,
                   source_event_at_precision, source_event_at_confidence,
                   event_uses_publication_fallback, date_metadata_source,
                   canonical_format, document_sha256, text_sha256,
                   revision_sha256,
                   stored_path, converter_kind, converter_version,
                   serializer_version, parser_version,
                   source_metadata_json, created_at
            FROM source_revisions
            ORDER BY source_id, revision_number
            """,
        )
        assets = _rows(
            connection,
            """
            SELECT source_revision_id, relative_path, sha256,
                   media_type, byte_size
            FROM source_revision_assets
            ORDER BY source_revision_id, relative_path
            """,
        )
        curated = {
            "identity_decisions": _rows(
                connection,
                "SELECT * FROM identity_decisions ORDER BY decided_at, decision_id",
            ),
            "source_identity_decisions": _rows(
                connection,
                """
                SELECT * FROM source_identity_decisions
                ORDER BY decided_at, decision_id
                """,
            ),
            "ontology_releases": _rows(
                connection,
                "SELECT * FROM ontology_releases ORDER BY created_at, ontology_release_id",
            ),
        }
        assets_by_revision = {
            revision["revision_id"]: [
                asset
                for asset in assets
                if asset["source_revision_id"] == revision["revision_id"]
            ]
            for revision in revisions
        }
        exported_revisions: list[dict[str, Any]] = []
        exported_assets: list[dict[str, Any]] = []
        for revision in revisions:
            stored_path = _safe_relative_path(
                revision["stored_path"],
                label="revision stored_path",
                suffix=".html",
            )
            if not stored_path.startswith("sources/"):
                raise StrategyLibraryError(
                    f"revision stored_path must be below sources/: {stored_path}"
                )
            revision_assets = assets_by_revision[revision["revision_id"]]
            _assert_revision_identity(revision, revision_assets)
            fingerprint = _database_fingerprint(
                connection, revision, revision_assets
            )
            source_path = _path_under(
                root, stored_path, label="revision stored_path"
            )
            destination = _path_under(
                output, stored_path, label="revision bundle_path"
            )
            _copy_verified(
                source_path, destination, revision["document_sha256"]
            )
            asset_hashes = {
                asset["relative_path"]: asset["sha256"]
                for asset in revision_assets
            }
            try:
                document = parse_semantic_html(
                    destination.read_text(encoding="utf-8"),
                    registered_assets=asset_hashes,
                    asset_hashes=asset_hashes,
                )
            except (
                OSError,
                UnicodeError,
                StrategyValidationError,
            ) as error:
                raise StrategyLibraryError(
                    f"exported source is not canonical semantic HTML: {stored_path}"
                ) from error
            if (
                document.document_sha256 != revision["document_sha256"]
                or document.text_sha256 != revision["text_sha256"]
            ):
                raise StrategyLibraryError(
                    f"exported source hash mismatch: {stored_path}"
                )
            derived_nodes, derived_anchors = derive_structure(
                document, revision["revision_id"]
            )
            if (
                _structure_sha256(derived_nodes)
                != fingerprint["structure_sha256"]
                or _anchor_sha256(derived_anchors)
                != fingerprint["anchor_sha256"]
            ):
                raise StrategyLibraryError(
                    f"source structure is not deterministically reproducible: "
                    f"{revision['revision_id']}"
                )
            exported_revisions.append({**revision, **fingerprint})
            for asset in revision_assets:
                relative_path = _safe_relative_path(
                    asset["relative_path"], label="asset relative_path"
                )
                bundle_path = (
                    PurePosixPath(stored_path).parent / relative_path
                ).as_posix()
                asset_path = _path_under(
                    source_path.parent,
                    relative_path,
                    label="asset relative_path",
                )
                asset_destination = _path_under(
                    output, bundle_path, label="asset bundle_path"
                )
                _copy_verified(
                    asset_path,
                    asset_destination,
                    asset["sha256"],
                    expected_size=asset["byte_size"],
                )
                exported_assets.append({**asset, "bundle_path": bundle_path})

    manifest = {
        "format": SOURCE_BUNDLE_FORMAT,
        "schema_version": SOURCE_BUNDLE_SCHEMA_VERSION,
        "canonical_format": "semantic_html",
        "source_count": len(sources),
        "revision_count": len(revisions),
        "asset_count": len(assets),
        "sources": sources,
        "source_identifiers": identifiers,
        "source_observations": observations,
        "source_revisions": exported_revisions,
        "source_revision_assets": exported_assets,
        "reviewed_curation": curated,
    }
    manifest["corpus_sha256"] = _sha256_json(
        [
            {
                "revision_id": revision["revision_id"],
                "document_sha256": revision["document_sha256"],
                "text_sha256": revision["text_sha256"],
                "revision_sha256": revision["revision_sha256"],
                "structure_sha256": revision["structure_sha256"],
                "anchor_sha256": revision["anchor_sha256"],
                "asset_manifest_sha256": revision["asset_manifest_sha256"],
            }
            for revision in exported_revisions
        ]
    )
    manifest["manifest_sha256"] = _sha256_json(manifest)
    _write_json(output / "manifest.json", manifest)
    return {
        "output": str(output),
        "manifest": str(output / "manifest.json"),
        "source_count": len(sources),
        "revision_count": len(revisions),
        "asset_count": len(assets),
        "corpus_sha256": manifest["corpus_sha256"],
        "manifest_sha256": manifest["manifest_sha256"],
    }


def _safe_name(value: str, fallback: str) -> str:
    slug = "".join(character.lower() if character.isalnum() else "-" for character in value)
    slug = "-".join(part for part in slug.split("-") if part)
    return (slug[:80] or fallback).strip("-")


def export_markdown(library_root: str | Path, output_dir: str | Path) -> dict[str, Any]:
    """Export one human-readable, Obsidian-compatible page per object."""

    validate_library(library_root)
    output = _empty_output(output_dir)
    with connect(library_root) as connection:
        objects = _rows(
            connection,
            """
            SELECT o.object_id, o.object_type, o.canonical_key,
                   v.version_id, v.version_number, v.claim_type, v.title,
                   v.principle, v.mechanism, v.applicability,
                   v.contraindications, v.summary, v.confidence,
                   v.recorded_at, v.retired_at
            FROM knowledge_objects o
            JOIN object_versions v ON v.version_id = o.current_version_id
            ORDER BY v.title, o.object_id
            """,
        )
        for obj in objects:
            evidence = _rows(
                connection,
                """
                SELECT e.evidence_role, e.exact_excerpt, e.confidence,
                       r.title AS source_title, r.revision_id, a.anchor_id
                FROM object_evidence e
                JOIN anchors a ON a.anchor_id = e.anchor_id
                JOIN source_revisions r
                  ON r.revision_id = a.source_revision_id
                WHERE e.version_id = ?
                ORDER BY r.source_id, r.revision_number,
                         a.start_char, a.end_char, a.anchor_id
                """,
                (obj["version_id"],),
            )
            relationships = _rows(
                connection,
                """
                SELECT relationship_type, source_version_id, target_version_id,
                       summary, confidence
                FROM object_relationships
                WHERE source_version_id = ? OR target_version_id = ?
                ORDER BY relationship_type, relationship_id
                """,
                (obj["version_id"], obj["version_id"]),
            )
            ontology = _rows(
                connection,
                """
                SELECT m.mapping_type, tv.label, t.type_key, m.confidence
                FROM object_ontology_mappings m
                JOIN ontology_term_versions tv
                  ON tv.term_version_id = m.term_version_id
                JOIN ontology_terms t ON t.term_id = tv.term_id
                WHERE m.object_version_id = ?
                ORDER BY t.type_key, tv.label
                """,
                (obj["version_id"],),
            )
            lines = [
                f"# {obj['title']}",
                "",
                f"- Object: `{obj['object_id']}`",
                f"- Version: `{obj['version_id']}`",
                f"- Type: {obj['object_type']}",
                f"- Claim: {obj['claim_type']}",
                f"- Confidence: {obj['confidence']:.2f}",
                "",
                "## Principle",
                "",
                obj["principle"],
            ]
            for heading, field in (
                ("Mechanism", "mechanism"),
                ("Applicability", "applicability"),
                ("Contraindications", "contraindications"),
                ("Summary", "summary"),
            ):
                if obj[field]:
                    lines.extend(["", f"## {heading}", "", obj[field]])
            if ontology:
                lines.extend(["", "## Ontology", ""])
                lines.extend(
                    f"- {item['type_key']} / {item['mapping_type']}: "
                    f"{item['label']} ({item['confidence']:.2f})"
                    for item in ontology
                )
            if relationships:
                lines.extend(["", "## Relationships", ""])
                lines.extend(
                    f"- {item['relationship_type']}: "
                    f"`{item['source_version_id']}` → `{item['target_version_id']}`"
                    + (f" — {item['summary']}" if item["summary"] else "")
                    for item in relationships
                )
            lines.extend(["", "## Evidence", ""])
            for item in evidence:
                lines.extend(
                    [
                        f"### {item['source_title']}",
                        "",
                        f"> {item['exact_excerpt']}",
                        "",
                        f"`{item['revision_id']}` · `{item['anchor_id']}` · "
                        f"{item['evidence_role']} · {item['confidence']:.2f}",
                        "",
                    ]
                )
            filename = f"{_safe_name(obj['title'], obj['object_id'])}--{obj['object_id']}.md"
            (output / filename).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {"output": str(output), "object_count": len(objects)}


def export_graphml(library_root: str | Path, output_file: str | Path) -> dict[str, Any]:
    """Export the bounded semantic graph with canonical IDs."""

    validate_library(library_root)
    destination = Path(output_file).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    graphml = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    ET.SubElement(
        graphml,
        "key",
        id="kind",
        **{"for": "all", "attr.name": "kind", "attr.type": "string"},
    )
    ET.SubElement(
        graphml,
        "key",
        id="label",
        **{"for": "node", "attr.name": "label", "attr.type": "string"},
    )
    graph = ET.SubElement(graphml, "graph", edgedefault="directed")
    node_count = 0
    edge_count = 0
    with connect(library_root) as connection:
        for row in connection.execute(
            """
            SELECT v.version_id AS id, 'knowledge_object' AS kind,
                   v.title AS label
            FROM object_versions v
            UNION ALL
            SELECT thinker_id, 'thinker', thinker_name FROM thinkers
            UNION ALL
            SELECT tv.term_version_id, 'ontology_term', tv.label
            FROM ontology_term_versions tv
            ORDER BY id
            """
        ):
            node = ET.SubElement(graph, "node", id=row["id"])
            ET.SubElement(node, "data", key="kind").text = row["kind"]
            ET.SubElement(node, "data", key="label").text = row["label"]
            node_count += 1
        edge_queries = (
            (
                """
                SELECT relationship_id AS id, source_version_id AS source,
                       target_version_id AS target, relationship_type AS kind
                FROM object_relationships
                """,
                (),
            ),
            (
                """
                SELECT position_assertion_id AS id, thinker_id AS source,
                       object_version_id AS target, 'position_on:' || stance AS kind
                FROM thinker_position_assertions
                """,
                (),
            ),
            (
                """
                SELECT mapping_id AS id, object_version_id AS source,
                       term_version_id AS target, 'ontology:' || mapping_type AS kind
                FROM object_ontology_mappings
                """,
                (),
            ),
        )
        for query, params in edge_queries:
            for row in connection.execute(query, params):
                edge = ET.SubElement(
                    graph,
                    "edge",
                    id=row["id"],
                    source=row["source"],
                    target=row["target"],
                )
                ET.SubElement(edge, "data", key="kind").text = row["kind"]
                edge_count += 1
    ET.indent(graphml, space="  ")
    ET.ElementTree(graphml).write(destination, encoding="utf-8", xml_declaration=True)
    return {"output": str(destination), "node_count": node_count, "edge_count": edge_count}


def export_neo4j(library_root: str | Path, output_dir: str | Path) -> dict[str, Any]:
    """Export a one-way Neo4j projection; it never becomes a writer."""

    validate_library(library_root)
    output = _empty_output(output_dir)
    with connect(library_root) as connection:
        nodes = _rows(
            connection,
            """
            SELECT v.version_id AS external_id, 'KnowledgeObject' AS label,
                   v.title AS name
            FROM object_versions v
            UNION ALL
            SELECT thinker_id, 'Thinker', thinker_name FROM thinkers
            UNION ALL
            SELECT tv.term_version_id, 'OntologyTerm', tv.label
            FROM ontology_term_versions tv
            ORDER BY external_id
            """,
        )
        relationships = _rows(
            connection,
            """
            SELECT relationship_id AS external_id,
                   source_version_id AS start_id,
                   target_version_id AS end_id,
                   relationship_type AS type
            FROM object_relationships
            UNION ALL
            SELECT position_assertion_id, thinker_id, object_version_id,
                   'POSITION_ON_' || upper(stance)
            FROM thinker_position_assertions
            UNION ALL
            SELECT mapping_id, object_version_id, term_version_id,
                   'ONTOLOGY_' || upper(mapping_type)
            FROM object_ontology_mappings
            ORDER BY external_id
            """,
        )
    with (output / "nodes.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["external_id", "label", "name"])
        writer.writeheader()
        writer.writerows(nodes)
    with (output / "relationships.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["external_id", "start_id", "end_id", "type"]
        )
        writer.writeheader()
        writer.writerows(relationships)
    manifest = {
        "format": NEO4J_EXPORT_FORMAT,
        "nodes": "nodes.csv",
        "relationships": "relationships.csv",
        "node_count": len(nodes),
        "relationship_count": len(relationships),
    }
    _write_json(output / "manifest.json", manifest)
    return {"output": str(output), **manifest}


def _insert_structure(
    connection: sqlite3.Connection,
    nodes: list[dict[str, Any]],
    anchors: list[dict[str, Any]],
) -> None:
    for node in nodes:
        connection.execute(
            """
            INSERT INTO structural_nodes(
                node_id, source_revision_id, parent_node_id, node_kind,
                tag_name, element_id, dom_path, title, reading_order,
                start_char, end_char
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuple(node[field] for field in STRUCTURE_FIELDS),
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
            tuple(anchor[field] for field in ANCHOR_FIELDS),
        )


def _manifest_without_hash(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in manifest.items()
        if key != "manifest_sha256"
    }


def _load_manifest(bundle_root: Path) -> dict[str, Any]:
    manifest_path = bundle_root / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise StrategyLibraryError(
            f"source bundle manifest is missing: {manifest_path}"
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise StrategyLibraryError("source bundle manifest is invalid JSON") from error
    if not isinstance(manifest, dict):
        raise StrategyLibraryError("source bundle manifest must be an object")
    if manifest.get("format") != SOURCE_BUNDLE_FORMAT:
        raise StrategyLibraryError(
            f"source bundle format must be {SOURCE_BUNDLE_FORMAT}"
        )
    if manifest.get("schema_version") != SOURCE_BUNDLE_SCHEMA_VERSION:
        raise StrategyLibraryError(
            f"source bundle schema_version must be {SOURCE_BUNDLE_SCHEMA_VERSION}"
        )
    if manifest.get("canonical_format") != "semantic_html":
        raise StrategyLibraryError(
            "source bundle canonical_format must be semantic_html"
        )
    manifest_sha256 = manifest.get("manifest_sha256")
    if (
        not isinstance(manifest_sha256, str)
        or _sha256_json(_manifest_without_hash(manifest)) != manifest_sha256
    ):
        raise StrategyLibraryError("source bundle manifest hash mismatch")
    for field in (
        "sources",
        "source_identifiers",
        "source_observations",
        "source_revisions",
        "source_revision_assets",
    ):
        if not isinstance(manifest.get(field), list):
            raise StrategyLibraryError(f"source bundle {field} must be an array")
    if manifest.get("source_count") != len(manifest["sources"]):
        raise StrategyLibraryError("source bundle source_count mismatch")
    if manifest.get("revision_count") != len(manifest["source_revisions"]):
        raise StrategyLibraryError("source bundle revision_count mismatch")
    if manifest.get("asset_count") != len(manifest["source_revision_assets"]):
        raise StrategyLibraryError("source bundle asset_count mismatch")
    return manifest


def _bundle_revision_assets(
    manifest: dict[str, Any], revision_id: str
) -> list[dict[str, Any]]:
    return sorted(
        (
            {
                field: asset[field]
                for field in ASSET_FIELDS
            }
            for asset in manifest["source_revision_assets"]
            if asset.get("source_revision_id") == revision_id
        ),
        key=lambda asset: asset["relative_path"],
    )


def _verify_bundle_revision(
    bundle_root: Path,
    revision: dict[str, Any],
    manifest_assets: list[dict[str, Any]],
) -> tuple[SemanticDocument, list[dict[str, Any]], list[dict[str, Any]]]:
    required_revision_fields = set(REVISION_DB_FIELDS) - {
        "canonical_document",
        "canonical_text",
    }
    required_revision_fields.update(
        {
            "structure_sha256",
            "anchor_sha256",
            "asset_manifest_sha256",
            "structural_node_count",
            "anchor_count",
            "asset_count",
        }
    )
    missing_fields = sorted(required_revision_fields - set(revision))
    if missing_fields:
        raise StrategyLibraryError(
            f"source bundle revision is missing fields: {missing_fields}"
        )
    if revision["canonical_format"] != "semantic_html":
        raise StrategyLibraryError("source bundle revision is not semantic_html")
    stored_path = _safe_relative_path(
        revision["stored_path"],
        label="revision stored_path",
        suffix=".html",
    )
    if not stored_path.startswith("sources/"):
        raise StrategyLibraryError(
            f"revision stored_path must be below sources/: {stored_path}"
        )
    source_path = _path_under(
        bundle_root, stored_path, label="revision stored_path"
    )
    if source_path.is_symlink() or not source_path.is_file():
        raise StrategyLibraryError(
            f"source bundle HTML is missing: {stored_path}"
        )
    asset_hashes: dict[str, str] = {}
    expected_files = {source_path.name}
    expected_directories: set[str] = set()
    for asset in manifest_assets:
        relative_path = _safe_relative_path(
            asset["relative_path"], label="asset relative_path"
        )
        expected_bundle_path = (
            PurePosixPath(stored_path).parent / relative_path
        ).as_posix()
        matching_manifest_rows = [
            row
            for row in manifest_assets
            if row["relative_path"] == relative_path
        ]
        if len(matching_manifest_rows) != 1:
            raise StrategyLibraryError(
                f"duplicate asset relative_path for {revision['revision_id']}: "
                f"{relative_path}"
            )
        raw_asset = next(
            row
            for row in revision["_manifest_asset_rows"]
            if row.get("relative_path") == relative_path
        )
        if raw_asset.get("bundle_path") != expected_bundle_path:
            raise StrategyLibraryError(
                f"asset bundle_path mismatch: {relative_path}"
            )
        asset_path = _path_under(
            bundle_root, expected_bundle_path, label="asset bundle_path"
        )
        if asset_path.is_symlink() or not asset_path.is_file():
            raise StrategyLibraryError(
                f"source bundle asset is missing: {expected_bundle_path}"
            )
        if (
            asset_path.stat().st_size != asset["byte_size"]
            or _sha256_bytes(asset_path.read_bytes()) != asset["sha256"]
        ):
            raise StrategyLibraryError(
                f"source bundle asset hash mismatch: {expected_bundle_path}"
            )
        asset_hashes[relative_path] = asset["sha256"]
        expected_files.add(relative_path)
        parent = PurePosixPath(relative_path).parent
        while parent != PurePosixPath("."):
            expected_directories.add(parent.as_posix())
            parent = parent.parent
    actual_files: set[str] = set()
    actual_directories: set[str] = set()
    for tangible in source_path.parent.rglob("*"):
        relative = tangible.relative_to(source_path.parent).as_posix()
        if tangible.is_symlink():
            raise StrategyLibraryError(
                f"source bundle contains a symlink: {relative}"
            )
        if tangible.is_dir():
            actual_directories.add(relative)
        elif tangible.is_file():
            actual_files.add(relative)
        else:
            raise StrategyLibraryError(
                f"source bundle contains an unsupported member: {relative}"
            )
    if actual_files != expected_files:
        raise StrategyLibraryError(
            "source bundle revision file set mismatch: "
            f"missing={sorted(expected_files - actual_files)}, "
            f"unexpected={sorted(actual_files - expected_files)}"
        )
    if actual_directories != expected_directories:
        raise StrategyLibraryError(
            "source bundle revision directory set mismatch: "
            f"missing={sorted(expected_directories - actual_directories)}, "
            f"unexpected={sorted(actual_directories - expected_directories)}"
        )
    try:
        document = parse_semantic_html(
            source_path.read_text(encoding="utf-8"),
            registered_assets=asset_hashes,
            asset_hashes=asset_hashes,
        )
    except (
        OSError,
        UnicodeError,
        StrategyValidationError,
    ) as error:
        raise StrategyLibraryError(
            f"source bundle HTML is invalid: {stored_path}"
        ) from error
    if (
        document.document_sha256 != revision["document_sha256"]
        or document.text_sha256 != revision["text_sha256"]
    ):
        raise StrategyLibraryError(
            f"source bundle document/text hash mismatch: {revision['revision_id']}"
        )
    _assert_revision_identity(revision, manifest_assets)
    nodes, anchors = derive_structure(document, revision["revision_id"])
    if _structure_sha256(nodes) != revision["structure_sha256"]:
        raise StrategyLibraryError(
            f"source bundle structure hash mismatch: {revision['revision_id']}"
        )
    if _anchor_sha256(anchors) != revision["anchor_sha256"]:
        raise StrategyLibraryError(
            f"source bundle anchor hash mismatch: {revision['revision_id']}"
        )
    if _asset_manifest_sha256(manifest_assets) != revision["asset_manifest_sha256"]:
        raise StrategyLibraryError(
            f"source bundle asset manifest hash mismatch: {revision['revision_id']}"
        )
    if (
        len(nodes) != revision["structural_node_count"]
        or len(anchors) != revision["anchor_count"]
        or len(manifest_assets) != revision["asset_count"]
    ):
        raise StrategyLibraryError(
            f"source bundle revision counts mismatch: {revision['revision_id']}"
        )
    return document, nodes, anchors


def _verified_source_bundle(
    bundle_root: str | Path,
) -> tuple[Path, dict[str, Any], dict[str, tuple[SemanticDocument, list[dict[str, Any]], list[dict[str, Any]]]]]:
    root = Path(bundle_root).expanduser().resolve()
    manifest = _load_manifest(root)
    revisions_by_id: dict[str, dict[str, Any]] = {}
    raw_assets_by_revision: dict[str, list[dict[str, Any]]] = {}
    for raw_asset in manifest["source_revision_assets"]:
        revision_id = raw_asset.get("source_revision_id")
        if not isinstance(revision_id, str):
            raise StrategyLibraryError("source bundle asset lacks source_revision_id")
        raw_assets_by_revision.setdefault(revision_id, []).append(raw_asset)
    verified: dict[
        str,
        tuple[
            SemanticDocument,
            list[dict[str, Any]],
            list[dict[str, Any]],
        ],
    ] = {}
    for raw_revision in manifest["source_revisions"]:
        if not isinstance(raw_revision, dict):
            raise StrategyLibraryError("source bundle revision must be an object")
        revision_id = raw_revision.get("revision_id")
        if not isinstance(revision_id, str) or revision_id in revisions_by_id:
            raise StrategyLibraryError(
                f"duplicate or invalid revision_id: {revision_id}"
            )
        revisions_by_id[revision_id] = raw_revision
        revision = {
            **raw_revision,
            "_manifest_asset_rows": raw_assets_by_revision.get(revision_id, []),
        }
        assets = _bundle_revision_assets(manifest, revision_id)
        verified[revision_id] = _verify_bundle_revision(
            root, revision, assets
        )
    orphan_revisions = sorted(set(raw_assets_by_revision) - set(revisions_by_id))
    if orphan_revisions:
        raise StrategyLibraryError(
            f"source bundle assets reference unknown revisions: {orphan_revisions}"
        )
    corpus_sha256 = _sha256_json(
        [
            {
                "revision_id": revision["revision_id"],
                "document_sha256": revision["document_sha256"],
                "text_sha256": revision["text_sha256"],
                "revision_sha256": revision["revision_sha256"],
                "structure_sha256": revision["structure_sha256"],
                "anchor_sha256": revision["anchor_sha256"],
                "asset_manifest_sha256": revision["asset_manifest_sha256"],
            }
            for revision in manifest["source_revisions"]
        ]
    )
    if corpus_sha256 != manifest.get("corpus_sha256"):
        raise StrategyLibraryError("source bundle corpus hash mismatch")
    return root, manifest, verified


def _insert_rows(
    connection: sqlite3.Connection,
    table: str,
    rows: Iterable[dict[str, Any]],
    fields: tuple[str, ...],
) -> None:
    rows = list(rows)
    if not rows:
        return
    placeholders = ",".join("?" for _ in fields)
    connection.executemany(
        f"INSERT INTO {table}({','.join(fields)}) VALUES ({placeholders})",
        (tuple(row[field] for field in fields) for row in rows),
    )


def _rebuild_from_source_bundle(
    bundle_root: str | Path,
    destination_root: str | Path,
    *,
    pipeline_version: str,
    prompt_version: str,
) -> dict[str, Any]:
    source_root, manifest, verified = _verified_source_bundle(bundle_root)
    destination = _empty_output(destination_root)
    initialize(destination)
    connection = connect(destination)
    try:
        connection.execute("BEGIN IMMEDIATE")
        source_rows = [
            {**source, "current_revision_id": None}
            for source in manifest["sources"]
        ]
        _insert_rows(
            connection,
            "sources",
            source_rows,
            ("source_id", "current_revision_id", "created_at"),
        )
        _insert_rows(
            connection,
            "source_identifiers",
            manifest["source_identifiers"],
            (
                "identifier_id",
                "source_id",
                "scheme",
                "value",
                "confidence",
                "created_at",
            ),
        )
        _insert_rows(
            connection,
            "source_observations",
            manifest["source_observations"],
            (
                "observation_id",
                "source_id",
                "observed_path",
                "file_name",
                "file_size",
                "modified_at",
                "content_sha256",
                "observed_at",
            ),
        )
        for revision in manifest["source_revisions"]:
            revision_id = revision["revision_id"]
            document, nodes, anchors = verified[revision_id]
            stored_path = revision["stored_path"]
            source_file = _path_under(
                source_root, stored_path, label="revision stored_path"
            )
            destination_file = _path_under(
                destination, stored_path, label="revision stored_path"
            )
            _copy_verified(
                source_file,
                destination_file,
                revision["document_sha256"],
            )
            assets = _bundle_revision_assets(manifest, revision_id)
            for asset in assets:
                bundle_path = (
                    PurePosixPath(stored_path).parent
                    / asset["relative_path"]
                ).as_posix()
                _copy_verified(
                    _path_under(
                        source_root, bundle_path, label="asset bundle_path"
                    ),
                    _path_under(
                        destination, bundle_path, label="asset bundle_path"
                    ),
                    asset["sha256"],
                    expected_size=asset["byte_size"],
                )
            revision_row = {
                field: revision[field]
                for field in REVISION_DB_FIELDS
                if field not in {"canonical_document", "canonical_text"}
            }
            revision_row["canonical_document"] = document.canonical_document
            revision_row["canonical_text"] = document.canonical_text
            _insert_rows(
                connection,
                "source_revisions",
                [revision_row],
                REVISION_DB_FIELDS,
            )
            _insert_structure(connection, nodes, anchors)
            _insert_rows(
                connection,
                "source_revision_assets",
                assets,
                ASSET_FIELDS,
            )
            schedule_ingestion_run(
                connection,
                revision_id,
                pipeline_version=pipeline_version,
                configuration={"rebuild": True},
                prompt_version=prompt_version,
            )
        for source in manifest["sources"]:
            current_revision_id = source.get("current_revision_id")
            if current_revision_id is not None:
                connection.execute(
                    """
                    UPDATE sources SET current_revision_id = ?
                    WHERE source_id = ?
                    """,
                    (current_revision_id, source["source_id"]),
                )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    validation = validate_library(destination)
    with connect(destination) as rebuilt:
        rebuilt_fingerprints: list[dict[str, Any]] = []
        for revision in manifest["source_revisions"]:
            revision_id = revision["revision_id"]
            assets = _rows(
                rebuilt,
                """
                SELECT source_revision_id, relative_path, sha256,
                       media_type, byte_size
                FROM source_revision_assets
                WHERE source_revision_id = ?
                ORDER BY relative_path
                """,
                (revision_id,),
            )
            stored_revision = dict(
                rebuilt.execute(
                    "SELECT * FROM source_revisions WHERE revision_id = ?",
                    (revision_id,),
                ).fetchone()
            )
            fingerprint = _database_fingerprint(
                rebuilt, stored_revision, assets
            )
            for field in (
                "document_sha256",
                "text_sha256",
                "revision_sha256",
                "structure_sha256",
                "anchor_sha256",
                "asset_manifest_sha256",
                "structural_node_count",
                "anchor_count",
                "asset_count",
            ):
                if fingerprint[field] != revision[field]:
                    raise StrategyLibraryError(
                        f"clean rebuild changed {field}: {revision_id}"
                    )
            rebuilt_fingerprints.append(
                {"revision_id": revision_id, **fingerprint}
            )
    return {
        "source_bundle": str(source_root),
        "rebuilt_library": str(destination),
        "source_count": manifest["source_count"],
        "revision_count": manifest["revision_count"],
        "asset_count": manifest["asset_count"],
        "source_revision_checks": validation["source_revision_checks"],
        "source_asset_checks": validation["source_asset_checks"],
        "corpus_sha256": manifest["corpus_sha256"],
        "deterministic_fingerprints": rebuilt_fingerprints,
        "semantic_reprocessing_required": True,
    }


def rebuild_library(
    library_root: str | Path,
    destination_root: str | Path,
    *,
    pipeline_version: str = "5.0",
    prompt_version: str = "strategy-extraction",
) -> dict[str, Any]:
    """Rebuild deterministic state from a library or exported source bundle.

    Semantic objects are intentionally not copied.  Every rebuilt revision is
    scheduled for semantic reassessment under the requested pipeline.
    """
    source = Path(library_root).expanduser().resolve()
    if (source / "manifest.json").is_file():
        return _rebuild_from_source_bundle(
            source,
            destination_root,
            pipeline_version=pipeline_version,
            prompt_version=prompt_version,
        )
    validate_library(source)
    with tempfile.TemporaryDirectory(
        prefix="strategy-source-bundle-"
    ) as temporary:
        bundle = Path(temporary) / "bundle"
        export_source_bundle(source, bundle)
        result = _rebuild_from_source_bundle(
            bundle,
            destination_root,
            pipeline_version=pipeline_version,
            prompt_version=prompt_version,
        )
        result.pop("source_bundle", None)
        result["source_library"] = str(source)
        return result
