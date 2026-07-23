#!/usr/bin/env python3
"""Route supported inputs into one typed ``semantic_html`` document."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from urllib.parse import unquote, urlsplit, urlparse

from semantic_html import (
    SemanticDocument,
    normalize_markdown,
    normalize_plain_text,
    parse_semantic_html,
)
from strategy_validation import StrategyValidationError


class SourceRoutingError(RuntimeError):
    """Raised when no deterministic, lossless route can prepare the source."""


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
EPUB_EXTRACTOR = (
    PLUGIN_ROOT
    / "skills"
    / "extract-epub-hierarchy"
    / "scripts"
    / "epub_hierarchy.py"
)
YOUTUBE_EXTRACTOR = (
    PLUGIN_ROOT
    / "skills"
    / "extract-youtube-transcript"
    / "scripts"
    / "extract_youtube.py"
)
MARKDOWN_SUFFIXES = {".md", ".markdown"}
PLAIN_TEXT_SUFFIXES = {".txt", ".text", ".transcript"}
HTML_SUFFIXES = {".html", ".htm"}
SUPPORTED_FILE_SUFFIXES = (
    MARKDOWN_SUFFIXES | PLAIN_TEXT_SUFFIXES | HTML_SUFFIXES | {".epub"}
)
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
}
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
_HEADING_RE = re.compile(r"(?m)^#\s+(.+?)\s*$")
_METADATA_LINE_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9_.-]{0,63}):[ \t]*(.*?)$")


@dataclass(frozen=True)
class PreparedAsset:
    """One verified local dependency ready for transactional library copying."""

    relative_path: str
    source_path: Path
    sha256: str
    media_type: str
    byte_size: int


@dataclass(frozen=True)
class PreparedSource:
    """A canonical source plus noncanonical observation and cleanup context."""

    document: SemanticDocument
    title: str
    creator: str
    source_kind: str
    converter_kind: str
    converter_version: str
    locator: str
    published_at: str | None
    metadata: Mapping[str, Any]
    asset_registry: Mapping[str, PreparedAsset]
    observed_path: str
    deletable_source_path: Path | None
    converted: bool


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def is_youtube_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and parsed.netloc.lower() in YOUTUBE_HOSTS


def file_observation(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "observed_path": str(path),
        "file_name": path.name,
        "file_size": stat.st_size,
        "modified_at": datetime.fromtimestamp(
            stat.st_mtime, tz=timezone.utc
        ).isoformat(),
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def _frontmatter(text: str) -> dict[str, str]:
    match = _FRONTMATTER_RE.match(text.replace("\r\n", "\n").replace("\r", "\n"))
    if not match:
        return {}
    result: dict[str, str] = {}
    for line in match.group(1).splitlines():
        field = _METADATA_LINE_RE.match(line)
        if not field:
            continue
        key, raw = field.groups()
        value = raw.strip()
        try:
            decoded = json.loads(value)
            if isinstance(decoded, (str, int, float, bool)):
                value = str(decoded)
        except (TypeError, ValueError):
            value = value.strip("\"'")
        result[key.lower()] = value
    return result


def _without_frontmatter(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    match = _FRONTMATTER_RE.match(normalized)
    return normalized[match.end() :] if match else normalized


def _markdown_identity(text: str, fallback: str) -> tuple[str, str, dict[str, str]]:
    metadata = _frontmatter(text)
    title_match = _HEADING_RE.search(text)
    title = metadata.get("title") or (
        title_match.group(1).strip() if title_match else fallback
    )
    creator = metadata.get("creator") or metadata.get("author") or ""
    return title, creator, metadata


class _LocalReferenceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: set[str] = set()

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        values = {name.lower(): value or "" for name, value in attrs}
        if tag.lower() == "img" and values.get("src"):
            self.references.add(values["src"])
        if tag.lower() == "a" and values.get("href"):
            href = values["href"]
            split = urlsplit(href)
            if not split.scheme and not split.netloc and split.path:
                self.references.add(href)


def _portable_reference(value: str) -> str:
    split = urlsplit(value)
    decoded = unquote(split.path).replace("\\", "/")
    path = PurePosixPath(decoded)
    if (
        not decoded
        or decoded.startswith("/")
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise SourceRoutingError(f"unsafe local asset reference: {value}")
    return path.as_posix()


def _asset_registry(html_path: Path) -> dict[str, PreparedAsset]:
    parser = _LocalReferenceParser()
    parser.feed(html_path.read_text(encoding="utf-8"))
    registry: dict[str, PreparedAsset] = {}
    for raw_reference in sorted(parser.references):
        relative_path = _portable_reference(raw_reference)
        source_path = (html_path.parent / relative_path).resolve()
        try:
            source_path.relative_to(html_path.parent.resolve())
        except ValueError as error:
            raise SourceRoutingError(
                f"asset escapes the canonical document bundle: {raw_reference}"
            ) from error
        if not source_path.is_file():
            raise SourceRoutingError(
                f"canonical document references a missing local asset: {raw_reference}"
            )
        registry[relative_path] = PreparedAsset(
            relative_path=relative_path,
            source_path=source_path,
            sha256=file_sha256(source_path),
            media_type=(
                mimetypes.guess_type(source_path.name)[0]
                or "application/octet-stream"
            ),
            byte_size=source_path.stat().st_size,
        )
    return registry


def _parse_html_bundle(html_path: Path) -> tuple[SemanticDocument, dict[str, PreparedAsset]]:
    try:
        registry = _asset_registry(html_path)
        hashes = {key: value.sha256 for key, value in registry.items()}
        document = parse_semantic_html(
            html_path.read_text(encoding="utf-8"),
            registered_assets=hashes,
            asset_hashes=hashes,
        )
    except (OSError, UnicodeError, StrategyValidationError) as error:
        raise SourceRoutingError(
            f"HTML is not valid semantic_html: {html_path}"
        ) from error
    return document, registry


def _run_converter(arguments: list[str], label: str) -> str:
    completed = subprocess.run(
        arguments,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise SourceRoutingError(f"{label} conversion failed: {detail}")
    return completed.stdout.strip()


def _single_html(workspace: Path, label: str) -> Path:
    documents = sorted(
        path
        for path in workspace.rglob("*")
        if path.is_file()
        and path.suffix.lower() in HTML_SUFFIXES
        and not any(parent.name.endswith(".assets") for parent in path.parents)
    )
    if len(documents) != 1:
        raise SourceRoutingError(
            f"{label} converter produced {len(documents)} canonical HTML files"
        )
    return documents[0]


def _metadata_values(document: SemanticDocument) -> dict[str, str]:
    return {
        str(key): str(value)
        for key, value in document.metadata.items()
        if key not in {"title", "lang"}
    }


def _prepared_from_html(
    html_path: Path,
    *,
    source_kind: str,
    observation: Mapping[str, Any],
    locator: str = "",
    deletable_source_path: Path | None,
    converted: bool,
) -> PreparedSource:
    document, assets = _parse_html_bundle(html_path)
    durable_metadata = _metadata_values(document)
    creator = durable_metadata.get("creator") or durable_metadata.get("channel") or ""
    published_at = durable_metadata.get("published_at") or None
    return PreparedSource(
        document=document,
        title=document.metadata["title"],
        creator=creator,
        source_kind=durable_metadata.get("source_kind") or source_kind,
        converter_kind=(
            durable_metadata.get("converter_kind")
            or durable_metadata.get("conversion")
            or source_kind
        ),
        converter_version=durable_metadata.get("converter_version") or "1",
        locator=locator or durable_metadata.get("canonical_url", ""),
        published_at=published_at,
        metadata={
            **durable_metadata,
            **dict(observation),
            "canonical_format": document.format_version,
        },
        asset_registry=assets,
        observed_path=str(observation.get("observed_path") or ""),
        deletable_source_path=deletable_source_path,
        converted=converted,
    )


def prepare_source(input_path: str | Path, working_dir: str | Path) -> PreparedSource:
    """Prepare a supported input without mutating or deleting the input."""

    input_value = str(input_path)
    workspace = Path(working_dir).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)

    if is_youtube_url(input_value):
        conversion = workspace / "youtube"
        conversion.mkdir(parents=True, exist_ok=True)
        _run_converter(
            [
                sys.executable,
                str(YOUTUBE_EXTRACTOR),
                input_value,
                "--output-root",
                str(conversion),
            ],
            "YouTube",
        )
        return _prepared_from_html(
            _single_html(conversion, "YouTube"),
            source_kind="youtube",
            observation={},
            locator=input_value,
            deletable_source_path=None,
            converted=True,
        )

    source = Path(input_value).expanduser().resolve()
    if not source.is_file():
        raise SourceRoutingError(f"source file does not exist: {source}")
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_FILE_SUFFIXES:
        raise SourceRoutingError(
            f"no deterministic converter is registered for {suffix or 'this file'}"
        )
    observation = file_observation(source)

    if suffix == ".epub":
        conversion = workspace / "epub"
        conversion.mkdir(parents=True, exist_ok=True)
        _run_converter(
            [
                sys.executable,
                str(EPUB_EXTRACTOR),
                "extract",
                str(source),
                "--output-dir",
                str(conversion),
            ],
            "EPUB",
        )
        return _prepared_from_html(
            _single_html(conversion, "EPUB"),
            source_kind="epub-book",
            observation={
                **observation,
                "original_format": "epub",
                "original_sha256": file_sha256(source),
            },
            deletable_source_path=source,
            converted=True,
        )

    if suffix in HTML_SUFFIXES:
        return _prepared_from_html(
            source,
            source_kind="semantic-html",
            observation={**observation, "original_format": suffix.lstrip(".")},
            deletable_source_path=source,
            converted=False,
        )

    try:
        source_text = source.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise SourceRoutingError(f"source is not valid UTF-8 text: {source}") from error

    if suffix in MARKDOWN_SUFFIXES:
        title, creator, frontmatter = _markdown_identity(source_text, source.stem)
        durable_metadata = {
            key: value
            for key, value in frontmatter.items()
            if key not in {"title", "lang"}
        }
        if creator:
            durable_metadata["creator"] = creator
        document = normalize_markdown(
            _without_frontmatter(source_text),
            title=title,
            lang=frontmatter.get("lang", "en"),
            metadata=durable_metadata,
        )
        source_kind = "markdown"
    else:
        document = normalize_plain_text(
            source_text,
            title=source.stem,
            metadata={"source_kind": "transcript" if suffix == ".transcript" else "text"},
        )
        creator = ""
        source_kind = "transcript" if suffix == ".transcript" else "text"

    return PreparedSource(
        document=document,
        title=document.metadata["title"],
        creator=creator,
        source_kind=source_kind,
        converter_kind=str(
            document.metadata.get("converter_kind")
            or document.metadata.get("conversion")
            or source_kind
        ),
        converter_version=str(document.metadata.get("converter_version") or "1"),
        locator="",
        published_at=document.metadata.get("published_at") or None,
        metadata={
            **_metadata_values(document),
            **observation,
            "original_format": suffix.lstrip("."),
            "canonical_format": document.format_version,
        },
        asset_registry={},
        observed_path=str(source),
        deletable_source_path=source,
        converted=True,
    )


__all__ = [
    "PreparedAsset",
    "PreparedSource",
    "SourceRoutingError",
    "SUPPORTED_FILE_SUFFIXES",
    "file_sha256",
    "is_youtube_url",
    "prepare_source",
]
