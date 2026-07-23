#!/usr/bin/env python3
"""Relationship-driven EPUB to hierarchical JSON and semantic HTML.

The extractor does not trust conventional member filenames. It discovers OCF
containers, package documents, navigation documents, and reading order from
their structure and references, then extracts publication content
deterministically.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import html.entities
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
import unicodedata
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator, Mapping, Sequence
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET


PLUGIN_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(PLUGIN_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PLUGIN_SCRIPTS))

from semantic_html import (  # noqa: E402
    HtmlNode,
    build_semantic_document,
    is_safe_url,
    parse_semantic_html,
    text_node,
)


FORMAT_VERSION = 2
EXTRACTOR_VERSION = "5.0.0"
EPUB_NS = "http://www.idpf.org/2007/ops"
XML_NS = "http://www.w3.org/XML/1998/namespace"
XLINK_NS = "http://www.w3.org/1999/xlink"
SVG_NS = "http://www.w3.org/2000/svg"
MAX_ARCHIVE_MEMBERS = 100_000
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_XML_SCAN_BYTES = 8 * 1024 * 1024
MAX_COMPRESSION_RATIO = 2_000
MAX_XML_ELEMENTS = 500_000
MAX_XML_DEPTH = 256
CONTENT_MEDIA_TYPES = {
    "application/xhtml+xml",
    "text/html",
    "image/svg+xml",
}
IGNORED_TAGS = {
    "head",
    "script",
    "style",
    "template",
    "noscript",
    "audio",
    "video",
    "source",
    "track",
}
ATOMIC_BLOCK_TAGS = {
    "p",
    "ul",
    "ol",
    "blockquote",
    "table",
    "figure",
    "pre",
    "dl",
    "hr",
    "img",
    "image",
}
NOTE_ROLES = {
    "footnote",
    "endnote",
    "rearnote",
    "doc-footnote",
    "doc-endnote",
}
HEADING_RE = re.compile(r"^h([1-6])$")
SPACE_RE = re.compile(r"\s+")


class EpubError(RuntimeError):
    """Expected validation or extraction failure."""


class LayoutAmbiguity(EpubError):
    """Layout needs a structural selection before extraction."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def stable_id(prefix: str, *parts: object) -> str:
    value = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}_{hashlib.sha256(value).hexdigest()[:16]}"


def local_name(value: str) -> str:
    return value.rsplit("}", 1)[-1].split(":")[-1].lower()


def namespace(value: str) -> str:
    return value[1:].split("}", 1)[0] if value.startswith("{") else ""


def clean_text(value: str | None) -> str:
    return SPACE_RE.sub(" ", value or "").strip()


def element_text(element: ET.Element) -> str:
    return clean_text("".join(element.itertext()))


def token_set(value: str | None) -> set[str]:
    return {token.strip().lower() for token in (value or "").split() if token.strip()}


def epub_type(element: ET.Element) -> set[str]:
    value = (
        element.get(f"{{{EPUB_NS}}}type")
        or element.get("epub:type")
        or element.get("type")
        or ""
    )
    return token_set(value)


def canonical_archive_path(value: str) -> str:
    decoded = unquote(value.replace("\\", "/"))
    if decoded.startswith("/"):
        raise EpubError(f"absolute archive path is not allowed: {value}")
    normalized = posixpath.normpath(decoded)
    if normalized in {"", "."} or normalized == ".." or normalized.startswith("../"):
        raise EpubError(f"unsafe archive path: {value}")
    return str(PurePosixPath(normalized))


def resolve_href(base_member: str, href: str) -> tuple[str | None, str | None, str]:
    parsed = urlsplit(href)
    fragment = unquote(parsed.fragment) if parsed.fragment else None
    if parsed.scheme or parsed.netloc:
        return None, fragment, href
    raw_path = parsed.path
    if not raw_path:
        target = canonical_archive_path(base_member)
    else:
        target = canonical_archive_path(
            posixpath.join(posixpath.dirname(base_member), raw_path)
        )
    return target, fragment, href


class LimitedTreeBuilder:
    """Build an ElementTree while enforcing limits before full allocation."""

    def __init__(self, member: str):
        self.member = member
        self.builder = ET.TreeBuilder()
        self.count = 0
        self.depth = 0

    def start(self, tag: str, attributes: dict[str, str]) -> ET.Element:
        self.count += 1
        self.depth += 1
        if self.count > MAX_XML_ELEMENTS:
            raise EpubError(f"XML element limit exceeded: {self.member}")
        if self.depth > MAX_XML_DEPTH:
            raise EpubError(f"XML nesting depth limit exceeded: {self.member}")
        return self.builder.start(tag, attributes)

    def end(self, tag: str) -> ET.Element:
        element = self.builder.end(tag)
        self.depth -= 1
        return element

    def data(self, data: str) -> None:
        self.builder.data(data)

    def close(self) -> ET.Element:
        return self.builder.close()


def _bounded_xml_parse(data: bytes, member: str) -> ET.Element:
    target = LimitedTreeBuilder(member)
    parser = ET.XMLParser(target=target)
    for offset in range(0, len(data), 64 * 1024):
        parser.feed(data[offset : offset + 64 * 1024])
    return parser.close()


def xml_parse(data: bytes, member: str) -> ET.Element:
    if len(data) > MAX_MEMBER_BYTES:
        raise EpubError(f"XML member exceeds size limit: {member}")
    try:
        root = _bounded_xml_parse(data, member)
    except ET.ParseError as first_error:
        # Some legacy EPUBs incorrectly use named HTML entities in XHTML.
        # Replace only known HTML entities, then parse again deterministically.
        try:
            decoded = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise EpubError(f"invalid XML in {member}: {first_error}") from first_error

        def replace_entity(match: re.Match[str]) -> str:
            name = match.group(1)
            if name in {"amp", "lt", "gt", "apos", "quot"}:
                return match.group(0)
            codepoint = html.entities.name2codepoint.get(name)
            return f"&#{codepoint};" if codepoint is not None else match.group(0)

        repaired = re.sub(r"&([A-Za-z][A-Za-z0-9]+);", replace_entity, decoded)
        if repaired == decoded:
            raise EpubError(f"invalid XML in {member}: {first_error}") from first_error
        try:
            root = _bounded_xml_parse(repaired.encode("utf-8"), member)
        except ET.ParseError as error:
            raise EpubError(f"invalid XML in {member}: {error}") from error
    return root


def validate_xml_complexity(root: ET.Element, member: str) -> None:
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > MAX_XML_ELEMENTS:
            raise EpubError(f"XML element limit exceeded: {member}")
        if depth > MAX_XML_DEPTH:
            raise EpubError(f"XML nesting depth limit exceeded: {member}")
        stack.extend((child, depth + 1) for child in list(element))


def serialize_element(element: ET.Element) -> bytes:
    return ET.tostring(element, encoding="utf-8", method="xml")


@dataclass
class ArchiveMember:
    path: str
    size: int
    compressed_size: int
    crc: int


class EpubArchive:
    def __init__(self, path: Path):
        self.path = path.resolve()
        if not self.path.is_file():
            raise EpubError(f"EPUB does not exist: {self.path}")
        try:
            self._zip = zipfile.ZipFile(self.path)
        except zipfile.BadZipFile as error:
            raise EpubError(f"not a valid ZIP/EPUB container: {self.path}") from error
        self.members: dict[str, ArchiveMember] = {}
        self._fingerprints: dict[str, str] = {}
        self._validate()
        self.epub_sha256 = file_sha256(self.path)

    def _validate(self) -> None:
        infos = self._zip.infolist()
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            raise EpubError("archive contains too many members")
        total = 0
        for info in infos:
            if info.is_dir():
                continue
            path = canonical_archive_path(info.filename)
            if path in self.members:
                raise EpubError(f"duplicate normalized archive member: {path}")
            if info.flag_bits & 0x1:
                raise EpubError(f"encrypted ZIP member is unsupported: {path}")
            if info.file_size > MAX_MEMBER_BYTES:
                raise EpubError(f"archive member exceeds size limit: {path}")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise EpubError("archive expansion exceeds total size limit")
            ratio = info.file_size / max(1, info.compress_size)
            if ratio > MAX_COMPRESSION_RATIO:
                raise EpubError(f"suspicious compression ratio for member: {path}")
            self.members[path] = ArchiveMember(
                path=path,
                size=info.file_size,
                compressed_size=info.compress_size,
                crc=info.CRC,
            )

    def close(self) -> None:
        self._zip.close()

    def __enter__(self) -> "EpubArchive":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def exists(self, member: str) -> bool:
        try:
            return canonical_archive_path(member) in self.members
        except EpubError:
            return False

    def read(self, member: str) -> bytes:
        path = canonical_archive_path(member)
        if path not in self.members:
            raise EpubError(f"archive member does not exist: {path}")
        with self._zip.open(path) as handle:
            data = handle.read(MAX_MEMBER_BYTES + 1)
        if len(data) > MAX_MEMBER_BYTES:
            raise EpubError(f"archive member exceeds read limit: {path}")
        return data

    def fingerprint(self, member: str) -> str:
        path = canonical_archive_path(member)
        if path not in self._fingerprints:
            self._fingerprints[path] = sha256(self.read(path))
        return self._fingerprints[path]

    def structural_xml_roots(self) -> Iterator[tuple[str, ET.Element]]:
        for member in sorted(self.members):
            info = self.members[member]
            if info.size == 0 or info.size > MAX_XML_SCAN_BYTES:
                continue
            data = self.read(member)
            prefix = data.lstrip()[:256].lower()
            if not (
                prefix.startswith(b"<")
                or prefix.startswith(b"\xef\xbb\xbf<")
                or prefix.startswith(b"\xff\xfe")
                or prefix.startswith(b"\xfe\xff")
            ):
                continue
            try:
                root = xml_parse(data, member)
            except EpubError:
                continue
            yield member, root


@dataclass
class ManifestItem:
    id: str
    href: str
    path: str | None
    fragment: str | None
    media_type: str
    properties: set[str]
    fallback: str | None
    media_overlay: str | None
    source_element_path: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "href": self.href,
            "path": self.path,
            "fragment": self.fragment,
            "media_type": self.media_type,
            "properties": sorted(self.properties),
            "fallback": self.fallback,
            "media_overlay": self.media_overlay,
            "source_element_path": self.source_element_path,
        }


@dataclass
class SpineItem:
    index: int
    idref: str
    path: str | None
    linear: bool
    properties: set[str]
    media_type: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "idref": self.idref,
            "path": self.path,
            "linear": self.linear,
            "properties": sorted(self.properties),
            "media_type": self.media_type,
        }


@dataclass
class PackageModel:
    path: str
    version: str | None
    unique_identifier_ref: str | None
    metadata: dict[str, list[dict[str, Any]]]
    manifest: dict[str, ManifestItem]
    spine: list[SpineItem]
    spine_toc_id: str | None
    guide: list[dict[str, Any]]
    root: ET.Element = field(repr=False)


@dataclass
class TocEntry:
    id: str
    label: str
    href: str | None
    target_path: str | None
    fragment: str | None
    depth: int
    source: dict[str, Any]
    children: list["TocEntry"] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "href": self.href,
            "target_path": self.target_path,
            "fragment": self.fragment,
            "depth": self.depth,
            "source": self.source,
            "children": [child.as_dict() for child in self.children],
        }


def element_paths(root: ET.Element) -> dict[int, str]:
    paths: dict[int, str] = {}

    def walk(element: ET.Element, path: str) -> None:
        paths[id(element)] = path
        counts: Counter[str] = Counter()
        for child in list(element):
            tag = local_name(child.tag)
            counts[tag] += 1
            walk(child, f"{path}/{tag}[{counts[tag]}]")

    root_tag = local_name(root.tag)
    walk(root, f"/{root_tag}[1]")
    return paths


def descendants_named(element: ET.Element, name: str) -> list[ET.Element]:
    return [item for item in element.iter() if local_name(item.tag) == name]


def child_named(element: ET.Element, name: str) -> ET.Element | None:
    return next((item for item in list(element) if local_name(item.tag) == name), None)


def is_container_root(root: ET.Element) -> bool:
    if local_name(root.tag) != "container":
        return False
    return any(
        local_name(item.tag) == "rootfile" and item.get("full-path")
        for item in root.iter()
    )


def is_package_root(root: ET.Element) -> bool:
    if local_name(root.tag) != "package":
        return False
    children = {local_name(item.tag) for item in list(root)}
    return {"metadata", "manifest", "spine"}.issubset(children)


def is_ncx_root(root: ET.Element) -> bool:
    return local_name(root.tag) == "ncx" and bool(descendants_named(root, "navmap"))


def is_encryption_root(root: ET.Element) -> bool:
    return local_name(root.tag) == "encryption" and any(
        local_name(element.tag) in {"encrypteddata", "cipherreference"}
        for element in root.iter()
    )


def encryption_resources(root: ET.Element) -> list[dict[str, Any]]:
    resources: list[dict[str, Any]] = []
    for encrypted in root.iter():
        if local_name(encrypted.tag) != "encrypteddata":
            continue
        algorithm = None
        uri = None
        for descendant in encrypted.iter():
            tag = local_name(descendant.tag)
            if tag == "encryptionmethod":
                algorithm = descendant.get("Algorithm") or descendant.get("algorithm")
            elif tag == "cipherreference":
                uri = descendant.get("URI") or descendant.get("uri")
        if uri:
            parsed = urlsplit(uri)
            if not parsed.scheme and not parsed.netloc:
                try:
                    path = canonical_archive_path(parsed.path)
                    resolution_error = None
                except EpubError as error:
                    path = None
                    resolution_error = str(error)
            else:
                path = None
                resolution_error = "external encryption URI is not an EPUB member"
            resources.append(
                {
                    "uri": uri,
                    "path": path,
                    "algorithm": algorithm,
                    "resolution_error": resolution_error,
                }
            )
    return resources


def container_rootfiles(root: ET.Element) -> list[str]:
    paths: list[str] = []
    for element in root.iter():
        if local_name(element.tag) != "rootfile" or not element.get("full-path"):
            continue
        try:
            paths.append(canonical_archive_path(element.get("full-path", "")))
        except EpubError:
            continue
    return paths


def package_score(root: ET.Element) -> int:
    if not is_package_root(root):
        return 0
    manifest = child_named(root, "manifest")
    spine = child_named(root, "spine")
    metadata = child_named(root, "metadata")
    return (
        10
        + len(list(manifest or []))
        + 2 * len(list(spine or []))
        + min(10, len(list(metadata or [])))
    )


def discover_layout(
    archive: EpubArchive, override: dict[str, Any] | None = None
) -> tuple[dict[str, Any], str]:
    override = override or {}
    root_by_path: dict[str, ET.Element] = {}
    containers: list[dict[str, Any]] = []
    packages: list[dict[str, Any]] = []
    encryption_documents: list[dict[str, Any]] = []
    for path, root in archive.structural_xml_roots():
        if is_container_root(root):
            containers.append(
                {
                    "path": path,
                    "rootfiles": container_rootfiles(root),
                }
            )
        if is_package_root(root):
            root_by_path[path] = root
            packages.append(
                {
                    "path": path,
                    "score": package_score(root),
                    "version": root.get("version"),
                }
            )
        if is_encryption_root(root):
            encryption_documents.append(
                {
                    "path": path,
                    "resources": encryption_resources(root),
                }
            )
    packages.sort(key=lambda item: (-item["score"], item["path"]))
    referenced_by_container: list[dict[str, Any]] = []
    for container in containers:
        valid = [
            path
            for path in container["rootfiles"]
            if path in root_by_path and is_package_root(root_by_path[path])
        ]
        container["valid_package_paths"] = valid
        if valid:
            referenced_by_container.append(
                {
                    "container_path": container["path"],
                    "package_path": valid[0],
                }
            )
    referenced_paths = sorted(
        {item["package_path"] for item in referenced_by_container}
    )

    ambiguity: list[dict[str, Any]] = []
    if len(referenced_paths) > 1 and not override.get("package_path"):
        ambiguity.append(
            {
                "kind": "package_selection",
                "message": (
                    "Multiple semantic container documents select different package "
                    "documents."
                ),
                "candidates": referenced_by_container,
                "allowed_override_field": "package_path",
            }
        )

    reasons: list[str] = []
    package_path = override.get("package_path")
    if package_path:
        package_path = canonical_archive_path(str(package_path))
        root = root_by_path.get(package_path)
        if root is None or not is_package_root(root):
            raise EpubError("override package_path is not a structural package document")
        reasons.append("package selected by validated override")
    elif len(referenced_paths) == 1:
        package_path = referenced_paths[0]
        root = root_by_path.get(package_path)
        if root is None:
            raise EpubError("container relationship lost its package document")
        reasons.append("package selected from the unique valid container relationship")
    elif len(packages) == 1:
        package_path = packages[0]["path"]
        reasons.append("package selected as unique structural package document")
    else:
        package_path = ""

    if not package_path and not ambiguity:
        ambiguity.append(
            {
                "kind": "package_selection",
                "message": "No unique package document can be selected deterministically.",
                "candidates": [item["path"] for item in packages],
                "allowed_override_field": "package_path",
            }
        )

    report = {
        "format": "epub-layout-report",
        "format_version": FORMAT_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        "source": {
            "epub_path": str(archive.path),
            "epub_sha256": archive.epub_sha256,
            "member_count": len(archive.members),
        },
        "container_candidates": containers,
        "container_package_relationships": referenced_by_container,
        "package_candidates": packages,
        "encryption_documents": encryption_documents,
        "selected_package_path": package_path or None,
        "selection_reasons": reasons,
        "ambiguities": ambiguity,
        "requires_layout_resolution": bool(ambiguity),
    }
    return report, package_path


def provenance(
    archive: EpubArchive,
    member: str,
    element: ET.Element | None = None,
    path_map: dict[int, str] | None = None,
    fragment_override: str | None = None,
) -> dict[str, Any]:
    fragment = (
        fragment_override
        if fragment_override is not None
        else element.get("id")
        if element is not None
        else None
    )
    locator = f"epub://{archive.epub_sha256}/{member}"
    if fragment:
        locator += f"#{fragment}"
    return {
        "epub_sha256": archive.epub_sha256,
        "archive_path": member,
        "archive_member_sha256": archive.fingerprint(member),
        "element_path": (
            path_map.get(id(element)) if element is not None and path_map else None
        ),
        "fragment_id": fragment,
        "element_sha256": (
            sha256(serialize_element(element)) if element is not None else None
        ),
        "locator": locator,
    }


def parse_package(archive: EpubArchive, package_path: str) -> PackageModel:
    root = xml_parse(archive.read(package_path), package_path)
    if not is_package_root(root):
        raise EpubError(f"selected package is structurally invalid: {package_path}")
    paths = element_paths(root)
    metadata_element = child_named(root, "metadata")
    manifest_element = child_named(root, "manifest")
    spine_element = child_named(root, "spine")
    if metadata_element is None or manifest_element is None or spine_element is None:
        raise EpubError("package is missing metadata, manifest, or spine")

    metadata: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for element in list(metadata_element):
        name = local_name(element.tag)
        if name == "link":
            value = element.get("href", "")
        elif name == "meta" and element.get("content"):
            value = element.get("content", "")
        else:
            value = element_text(element)
        record = {
            "value": value,
            "id": element.get("id"),
            "language": element.get(f"{{{XML_NS}}}lang") or element.get("lang"),
            "attributes": {
                local_name(key): value
                for key, value in sorted(element.attrib.items())
                if local_name(key) not in {"id", "lang"}
            },
            "source_element_path": paths[id(element)],
        }
        key = element.get("property") or element.get("name") or name
        metadata[key].append(record)

    manifest: dict[str, ManifestItem] = {}
    for element in list(manifest_element):
        if local_name(element.tag) != "item":
            continue
        item_id = element.get("id", "").strip()
        href = element.get("href", "").strip()
        if not item_id or not href:
            continue
        path, fragment, _ = resolve_href(package_path, href)
        manifest[item_id] = ManifestItem(
            id=item_id,
            href=href,
            path=path,
            fragment=fragment,
            media_type=element.get("media-type", "").strip().lower(),
            properties=token_set(element.get("properties")),
            fallback=element.get("fallback"),
            media_overlay=element.get("media-overlay"),
            source_element_path=paths[id(element)],
        )

    spine: list[SpineItem] = []
    for element in list(spine_element):
        if local_name(element.tag) != "itemref":
            continue
        idref = element.get("idref", "").strip()
        item = manifest.get(idref)
        spine.append(
            SpineItem(
                index=len(spine),
                idref=idref,
                path=item.path if item else None,
                linear=element.get("linear", "yes").strip().lower() != "no",
                properties=token_set(element.get("properties")),
                media_type=item.media_type if item else None,
            )
        )

    guide: list[dict[str, Any]] = []
    guide_element = child_named(root, "guide")
    if guide_element is not None:
        for element in list(guide_element):
            if local_name(element.tag) != "reference":
                continue
            href = element.get("href", "")
            target, fragment, _ = resolve_href(package_path, href)
            guide.append(
                {
                    "type": element.get("type"),
                    "title": element.get("title"),
                    "href": href,
                    "target_path": target,
                    "fragment": fragment,
                }
            )
    return PackageModel(
        path=package_path,
        version=root.get("version"),
        unique_identifier_ref=root.get("unique-identifier"),
        metadata=dict(sorted(metadata.items())),
        manifest=manifest,
        spine=spine,
        spine_toc_id=spine_element.get("toc"),
        guide=guide,
        root=root,
    )


def direct_children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(element) if local_name(child.tag) == name]


def first_descendant(element: ET.Element, names: set[str]) -> ET.Element | None:
    return next(
        (item for item in element.iter() if local_name(item.tag) in names),
        None,
    )


def navigation_type(element: ET.Element) -> set[str]:
    roles = epub_type(element)
    role = element.get("role", "")
    if role:
        roles.update(token_set(role))
    return roles


def has_toc_nav(root: ET.Element) -> bool:
    return any(
        local_name(element.tag) == "nav"
        and bool(navigation_type(element) & {"toc", "doc-toc"})
        for element in root.iter()
    )


def parse_nav_list(
    archive: EpubArchive,
    nav_path: str,
    list_element: ET.Element,
    path_map: dict[int, str],
    depth: int = 1,
) -> list[TocEntry]:
    entries: list[TocEntry] = []
    for li in direct_children(list_element, "li"):
        label_element = next(
            (
                child
                for child in list(li)
                if local_name(child.tag) in {"a", "span"}
            ),
            None,
        )
        nested = next(
            (child for child in list(li) if local_name(child.tag) == "ol"),
            None,
        )
        label = element_text(label_element) if label_element is not None else ""
        href = label_element.get("href") if label_element is not None else None
        target: str | None = None
        fragment: str | None = None
        if href:
            target, fragment, _ = resolve_href(nav_path, href)
        source_element = label_element if label_element is not None else li
        entry = TocEntry(
            id=stable_id(
                "toc",
                archive.fingerprint(nav_path),
                nav_path,
                path_map[id(source_element)],
                href or "",
                label,
            ),
            label=label,
            href=href,
            target_path=target,
            fragment=fragment,
            depth=depth,
            source=provenance(archive, nav_path, source_element, path_map),
            children=[],
        )
        if nested is not None:
            entry.children = parse_nav_list(
                archive, nav_path, nested, path_map, depth + 1
            )
        entries.append(entry)
    return entries


def parse_epub3_navigation(
    archive: EpubArchive, nav_path: str
) -> tuple[list[TocEntry], dict[str, Any]]:
    root = xml_parse(archive.read(nav_path), nav_path)
    path_map = element_paths(root)
    nav = next(
        (
            element
            for element in root.iter()
            if local_name(element.tag) == "nav"
            and bool(navigation_type(element) & {"toc", "doc-toc"})
        ),
        None,
    )
    if nav is None:
        raise EpubError(f"navigation resource has no structural TOC nav: {nav_path}")
    ordered_list = first_descendant(nav, {"ol"})
    if ordered_list is None:
        raise EpubError(f"TOC nav has no ordered list: {nav_path}")
    return (
        parse_nav_list(archive, nav_path, ordered_list, path_map),
        provenance(archive, nav_path, nav, path_map),
    )


def parse_ncx_points(
    archive: EpubArchive,
    ncx_path: str,
    parent: ET.Element,
    path_map: dict[int, str],
    depth: int = 1,
) -> list[TocEntry]:
    entries: list[TocEntry] = []
    for point in direct_children(parent, "navpoint"):
        label_container = child_named(point, "navlabel")
        label_element = (
            first_descendant(label_container, {"text"})
            if label_container is not None
            else None
        )
        content = child_named(point, "content")
        href = content.get("src") if content is not None else None
        target: str | None = None
        fragment: str | None = None
        if href:
            target, fragment, _ = resolve_href(ncx_path, href)
        label = element_text(label_element) if label_element is not None else ""
        entry = TocEntry(
            id=stable_id(
                "toc",
                archive.fingerprint(ncx_path),
                ncx_path,
                path_map[id(point)],
                href or "",
                label,
            ),
            label=label,
            href=href,
            target_path=target,
            fragment=fragment,
            depth=depth,
            source=provenance(archive, ncx_path, point, path_map),
        )
        entry.children = parse_ncx_points(
            archive, ncx_path, point, path_map, depth + 1
        )
        entries.append(entry)
    return entries


def parse_ncx_navigation(
    archive: EpubArchive, ncx_path: str
) -> tuple[list[TocEntry], dict[str, Any]]:
    root = xml_parse(archive.read(ncx_path), ncx_path)
    if not is_ncx_root(root):
        raise EpubError(f"selected navigation resource is not NCX: {ncx_path}")
    path_map = element_paths(root)
    nav_map = first_descendant(root, {"navmap"})
    if nav_map is None:
        raise EpubError(f"NCX has no navMap: {ncx_path}")
    return (
        parse_ncx_points(archive, ncx_path, nav_map, path_map),
        provenance(archive, ncx_path, nav_map, path_map),
    )


def select_navigation(
    archive: EpubArchive,
    package: PackageModel,
    layout_report: dict[str, Any],
    override: dict[str, Any] | None,
) -> tuple[str | None, str | None, list[TocEntry], dict[str, Any] | None]:
    override = override or {}
    candidates: list[dict[str, Any]] = []
    for item in package.manifest.values():
        if not item.path or not archive.exists(item.path):
            continue
        if "nav" in item.properties:
            candidates.append(
                {"path": item.path, "kind": "epub3-nav", "reason": "manifest_property_nav"}
            )
    if package.spine_toc_id and package.spine_toc_id in package.manifest:
        item = package.manifest[package.spine_toc_id]
        if item.path and archive.exists(item.path):
            candidates.append(
                {"path": item.path, "kind": "ncx", "reason": "spine_toc_idref"}
            )
    for item in package.manifest.values():
        if (
            item.path
            and archive.exists(item.path)
            and item.media_type == "application/x-dtbncx+xml"
        ):
            candidates.append(
                {"path": item.path, "kind": "ncx", "reason": "manifest_ncx_media_type"}
            )

    invalid_candidates: list[dict[str, Any]] = []
    valid_candidates: list[dict[str, Any]] = []
    for candidate in candidates:
        try:
            root = xml_parse(archive.read(candidate["path"]), candidate["path"])
            valid = (
                is_ncx_root(root)
                if candidate["kind"] == "ncx"
                else has_toc_nav(root)
            )
        except EpubError:
            valid = False
        if valid:
            valid_candidates.append(candidate)
        else:
            invalid_candidates.append(candidate)
    candidates = valid_candidates

    if not candidates:
        known: set[tuple[str, str]] = set()
        for item in package.manifest.values():
            if (
                not item.path
                or not archive.exists(item.path)
                or item.media_type not in {"application/xhtml+xml", "text/html"}
            ):
                continue
            try:
                root = xml_parse(archive.read(item.path), item.path)
            except EpubError:
                continue
            if has_toc_nav(root) and (item.path, "epub3-nav") not in known:
                candidates.append(
                    {
                        "path": item.path,
                        "kind": "epub3-nav",
                        "reason": "structural_toc_nav",
                    }
                )
                known.add((item.path, "epub3-nav"))

    priority = {
        "manifest_property_nav": 0,
        "spine_toc_idref": 1,
        "manifest_ncx_media_type": 2,
        "structural_toc_nav": 3,
    }
    candidates.sort(key=lambda item: (priority[item["reason"]], item["path"]))
    layout_report["navigation_candidates"] = candidates
    layout_report["invalid_navigation_candidates"] = invalid_candidates
    selected_path = override.get("navigation_path")
    selected_kind = override.get("navigation_kind")
    if selected_kind and not selected_path:
        raise EpubError("override navigation_kind requires navigation_path")
    if selected_path:
        selected_path = canonical_archive_path(str(selected_path))
        if not archive.exists(selected_path):
            raise EpubError("override navigation_path does not exist")
        if selected_kind not in {None, "epub3-nav", "ncx"}:
            raise EpubError("override navigation_kind must be epub3-nav or ncx")
        matching = [
            item
            for item in candidates
            if item["path"] == selected_path
            and (selected_kind is None or item["kind"] == selected_kind)
        ]
        if not matching:
            raise EpubError(
                "override navigation_path must be a navigation candidate "
                "declared by the selected package"
            )
        if selected_kind is None:
            kinds = {item["kind"] for item in matching}
            if len(kinds) != 1:
                raise EpubError(
                    "override navigation_kind is required for this navigation_path"
                )
            selected_kind = next(iter(kinds))
    elif candidates:
        best_priority = priority[candidates[0]["reason"]]
        best = [item for item in candidates if priority[item["reason"]] == best_priority]
        if len({item["path"] for item in best}) > 1:
            layout_report["ambiguities"].append(
                {
                    "kind": "navigation_selection",
                    "message": "Multiple equally authoritative navigation resources exist.",
                    "candidates": best,
                    "allowed_override_fields": [
                        "navigation_path",
                        "navigation_kind",
                    ],
                }
            )
            layout_report["requires_layout_resolution"] = True
            return None, None, [], None
        selected_path = candidates[0]["path"]
        selected_kind = candidates[0]["kind"]
    else:
        layout_report["warnings"] = [
            "No navigation resource was found; hierarchy will use spine and content headings."
        ]
        return None, None, [], None

    if selected_kind == "ncx":
        entries, source = parse_ncx_navigation(archive, selected_path)
    else:
        entries, source = parse_epub3_navigation(archive, selected_path)
    layout_report["selected_navigation_path"] = selected_path
    layout_report["selected_navigation_kind"] = selected_kind
    return selected_path, selected_kind, entries, source


def flatten_toc(entries: Iterable[TocEntry]) -> Iterator[TocEntry]:
    for entry in entries:
        yield entry
        yield from flatten_toc(entry.children)


def normalize_markdown_space(value: str) -> str:
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r" *\n *", "\n", value)
    return value.strip()


def inline_content(
    archive: EpubArchive,
    element: ET.Element,
    document_path: str,
    links: list[dict[str, Any]],
    images: list[dict[str, Any]],
) -> str:
    def render(node: ET.Element) -> str:
        tag = local_name(node.tag)
        text = node.text or ""
        rendered_children = ""
        for child in list(node):
            rendered_children += render(child)
            rendered_children += child.tail or ""
        body = text + rendered_children
        if tag in {"strong", "b"}:
            return f"**{body.strip()}**"
        if tag in {"em", "i"}:
            return f"*{body.strip()}*"
        if tag == "code":
            ticks = "``" if "`" in body else "`"
            return f"{ticks}{body.strip()}{ticks}"
        if tag == "br":
            return "  \n"
        if tag == "a":
            href = node.get("href") or node.get(f"{{{XLINK_NS}}}href")
            if href:
                target, fragment, original = resolve_href(document_path, href)
                resolved = (
                    original
                    if target is None
                    else f"epub://{archive.epub_sha256}/{target}"
                    + (f"#{fragment}" if fragment else "")
                )
                links.append(
                    {
                        "text": clean_text(body),
                        "href": original,
                        "target_path": target,
                        "fragment": fragment,
                        "resolved": resolved,
                    }
                )
                return (
                    f"[{body.strip()}]({resolved})"
                    if target is None
                    else body.strip()
                )
        if tag in {"img", "image"}:
            src = (
                node.get("src")
                or node.get("href")
                or node.get(f"{{{XLINK_NS}}}href")
                or ""
            )
            alt = node.get("alt") or node.get("title") or ""
            if src:
                target, fragment, original = resolve_href(document_path, src)
                resolved = (
                    original
                    if target is None
                    else f"epub://{archive.epub_sha256}/{target}"
                    + (f"#{fragment}" if fragment else "")
                )
                images.append(
                    {
                        "src": original,
                        "target_path": target,
                        "fragment": fragment,
                        "alt": alt,
                        "resolved": resolved,
                    }
                )
                return f"![{alt}]({resolved})"
        if tag == "sup":
            return f"^{body.strip()}^"
        if tag == "sub":
            return f"~{body.strip()}~"
        return body

    return normalize_markdown_space(render(element))


def inline_tree(
    element: ET.Element,
    document_path: str,
) -> list[str | dict[str, Any]]:
    """Preserve safe inline semantics and unresolved EPUB link relationships."""

    def children(node: ET.Element) -> list[str | dict[str, Any]]:
        output: list[str | dict[str, Any]] = []
        if node.text:
            output.append(node.text)
        for child in list(node):
            rendered = render(child)
            if isinstance(rendered, list):
                output.extend(rendered)
            elif rendered is not None:
                output.append(rendered)
            if child.tail:
                output.append(child.tail)
        return output

    def render(node: ET.Element) -> str | dict[str, Any] | list[str | dict[str, Any]] | None:
        tag = local_name(node.tag)
        nested = children(node)
        if tag in {"strong", "b"}:
            return {"type": "strong", "children": nested}
        if tag in {"em", "i"}:
            return {"type": "em", "children": nested}
        if tag == "code":
            return {"type": "code", "children": nested}
        if tag == "sup":
            return {"type": "sup", "children": nested}
        if tag == "sub":
            return {"type": "sub", "children": nested}
        if tag == "br":
            return {"type": "br", "children": []}
        if tag == "a":
            href = node.get("href") or node.get(f"{{{XLINK_NS}}}href")
            if not href:
                return nested
            target, fragment, original = resolve_href(document_path, href)
            link = {
                "type": "link",
                "href": original,
                "target_path": target,
                "fragment": fragment,
                "children": nested,
            }
            if node.get("id"):
                link["source_fragment"] = node.get("id")
                link["id"] = stable_id("link", document_path, node.get("id"))
            return link
        if tag in {"img", "image"}:
            src = (
                node.get("src")
                or node.get("href")
                or node.get(f"{{{XLINK_NS}}}href")
                or ""
            )
            if not src:
                return None
            target, fragment, original = resolve_href(document_path, src)
            return {
                "type": "image",
                "src": original,
                "target_path": target,
                "fragment": fragment,
                "alt": node.get("alt") or node.get("title") or "",
                "title": node.get("title"),
                "children": [],
            }
        return nested

    return children(element)


def make_source(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
) -> dict[str, Any]:
    return provenance(archive, member, element, path_map)


def block_base(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
    kind: str,
) -> dict[str, Any]:
    source = make_source(archive, member, element, path_map)
    return {
        "id": stable_id(
            "node",
            archive.fingerprint(member),
            member,
            source["element_path"],
            kind,
        ),
        "type": kind,
        "source": source,
    }


def extract_list(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
) -> dict[str, Any]:
    block = block_base(archive, member, element, path_map, "list")
    block["ordered"] = local_name(element.tag) == "ol"
    block["start"] = element.get("start")
    items: list[dict[str, Any]] = []
    for li in direct_children(element, "li"):
        nested_lists = [
            child for child in list(li) if local_name(child.tag) in {"ul", "ol"}
        ]
        clone = ET.fromstring(serialize_element(li))
        for child in list(clone):
            if local_name(child.tag) in {"ul", "ol"}:
                clone.remove(child)
        links: list[dict[str, Any]] = []
        images: list[dict[str, Any]] = []
        item = {
            "text": element_text(clone),
            "markdown": inline_content(
                archive, clone, member, links, images
            ),
            "inline": inline_tree(clone, member),
            "links": links,
            "images": images,
            "source": make_source(archive, member, li, path_map),
            "children": [
                extract_list(archive, member, nested, path_map)
                for nested in nested_lists
            ],
        }
        items.append(item)
    block["items"] = items
    return block


def extract_table(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
) -> dict[str, Any]:
    block = block_base(archive, member, element, path_map, "table")
    caption = child_named(element, "caption")
    block["caption"] = element_text(caption) if caption is not None else None
    rows: list[list[dict[str, Any]]] = []
    for row in descendants_named(element, "tr"):
        cells: list[dict[str, Any]] = []
        for cell in list(row):
            tag = local_name(cell.tag)
            if tag not in {"th", "td"}:
                continue
            links: list[dict[str, Any]] = []
            images: list[dict[str, Any]] = []
            def positive_int(value: str | None) -> int:
                try:
                    parsed = int(value or "1")
                except ValueError:
                    return 1
                return max(1, parsed)

            cells.append(
                {
                    "type": "header" if tag == "th" else "data",
                    "text": element_text(cell),
                    "markdown": inline_content(
                        archive, cell, member, links, images
                    ),
                    "inline": inline_tree(cell, member),
                    "rowspan": positive_int(cell.get("rowspan")),
                    "colspan": positive_int(cell.get("colspan")),
                    "scope": cell.get("scope"),
                    "links": links,
                    "images": images,
                    "source": make_source(archive, member, cell, path_map),
                }
            )
        if cells:
            rows.append(cells)
    block["rows"] = rows
    return block


def extract_figure(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
) -> dict[str, Any]:
    block = block_base(archive, member, element, path_map, "figure")
    caption = first_descendant(element, {"figcaption"})
    block["caption"] = element_text(caption) if caption is not None else None
    block["text"] = element_text(element)
    images: list[dict[str, Any]] = []
    for image in element.iter():
        if local_name(image.tag) not in {"img", "image"}:
            continue
        src = (
            image.get("src")
            or image.get("href")
            or image.get(f"{{{XLINK_NS}}}href")
            or ""
        )
        if not src:
            continue
        target, fragment, original = resolve_href(member, src)
        images.append(
            {
                "src": original,
                "target_path": target,
                "fragment": fragment,
                "alt": image.get("alt") or "",
                "title": image.get("title"),
                "resolved": (
                    original
                    if target is None
                    else f"epub://{archive.epub_sha256}/{target}"
                    + (f"#{fragment}" if fragment else "")
                ),
                "source": make_source(archive, member, image, path_map),
            }
        )
    block["images"] = images
    return block


def extract_description_list(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
) -> dict[str, Any]:
    block = block_base(archive, member, element, path_map, "description_list")
    entries: list[dict[str, Any]] = []
    current_terms: list[str] = []
    for child in list(element):
        tag = local_name(child.tag)
        if tag == "dt":
            current_terms.append(element_text(child))
        elif tag == "dd":
            entries.append(
                {
                    "terms": current_terms or [""],
                    "definition": element_text(child),
                    "source": make_source(archive, member, child, path_map),
                }
            )
            current_terms = []
    block["entries"] = entries
    return block


def extract_block(
    archive: EpubArchive,
    member: str,
    element: ET.Element,
    path_map: dict[int, str],
) -> dict[str, Any] | None:
    tag = local_name(element.tag)
    if tag in {"ul", "ol"}:
        return extract_list(archive, member, element, path_map)
    if tag == "table":
        return extract_table(archive, member, element, path_map)
    if tag == "figure":
        return extract_figure(archive, member, element, path_map)
    if tag == "dl":
        return extract_description_list(archive, member, element, path_map)
    if tag == "hr":
        return block_base(archive, member, element, path_map, "thematic_break")
    if tag == "img" or (tag == "image" and namespace(element.tag) == SVG_NS):
        src = (
            element.get("src")
            or element.get("href")
            or element.get(f"{{{XLINK_NS}}}href")
            or ""
        )
        if not src:
            return None
        target, fragment, original = resolve_href(member, src)
        block = block_base(archive, member, element, path_map, "image")
        block.update(
            {
                "src": original,
                "target_path": target,
                "fragment": fragment,
                "alt": element.get("alt") or "",
                "title": element.get("title"),
                "resolved": (
                    original
                    if target is None
                    else f"epub://{archive.epub_sha256}/{target}"
                    + (f"#{fragment}" if fragment else "")
                ),
            }
        )
        return block
    if tag == "pre":
        block = block_base(archive, member, element, path_map, "code")
        block["text"] = "".join(element.itertext()).strip("\n")
        block["language"] = None
        return block
    if tag == "blockquote":
        block = block_base(archive, member, element, path_map, "quote")
        block["text"] = element_text(element)
        links: list[dict[str, Any]] = []
        images: list[dict[str, Any]] = []
        block["markdown"] = inline_content(
            archive, element, member, links, images
        )
        block["inline"] = inline_tree(element, member)
        block["links"] = links
        block["images"] = images
        block["citation"] = element.get("cite")
        return block
    if tag == "p":
        text = element_text(element)
        if not text and not descendants_named(element, "img"):
            return None
        block = block_base(archive, member, element, path_map, "paragraph")
        links: list[dict[str, Any]] = []
        images: list[dict[str, Any]] = []
        block["text"] = text
        block["markdown"] = inline_content(
            archive, element, member, links, images
        )
        block["inline"] = inline_tree(element, member)
        block["links"] = links
        block["images"] = images
        return block
    return None


def find_body(root: ET.Element) -> ET.Element:
    return next(
        (element for element in root.iter() if local_name(element.tag) == "body"),
        root,
    )


def element_parent_map(root: ET.Element) -> dict[int, ET.Element]:
    return {id(child): parent for parent in root.iter() for child in list(parent)}


def validated_source_ids(root: ET.Element, member: str) -> list[str]:
    source_ids = [
        element.get("id")
        for element in root.iter()
        if element.get("id")
    ]
    duplicate_ids = sorted(
        source_id
        for source_id, count in Counter(source_ids).items()
        if count > 1
    )
    if duplicate_ids:
        raise EpubError(
            f"duplicate source ID(s) in addressable document {member}: "
            + ", ".join(duplicate_ids)
        )
    return source_ids


def nearest_id(
    element: ET.Element, parents: dict[int, ET.Element]
) -> str | None:
    current: ET.Element | None = element
    while current is not None:
        if current.get("id"):
            return current.get("id")
        current = parents.get(id(current))
    return None


def document_title(root: ET.Element, fallback: str) -> str:
    title = first_descendant(root, {"title"})
    if title is not None and element_text(title):
        return element_text(title)
    heading = next(
        (
            element
            for element in root.iter()
            if HEADING_RE.match(local_name(element.tag)) and element_text(element)
        ),
        None,
    )
    return element_text(heading) if heading is not None else fallback


def toc_targets_for(
    entries: Iterable[TocEntry], member: str
) -> dict[str, TocEntry]:
    result: dict[str, TocEntry] = {}
    for entry in flatten_toc(entries):
        if entry.target_path == member:
            result.setdefault(entry.fragment or "", entry)
    return result


def extract_xhtml_document(
    archive: EpubArchive,
    spine_item: SpineItem,
    toc_entries: list[TocEntry],
) -> dict[str, Any]:
    member = spine_item.path
    if not member:
        raise EpubError(f"spine item has no resolved path: {spine_item.idref}")
    root = xml_parse(archive.read(member), member)
    path_map = element_paths(root)
    parents = element_parent_map(root)
    body = find_body(root)
    validated_source_ids(root, member)
    target_map = toc_targets_for(toc_entries, member)
    document_toc_entry = target_map.get("")
    heading_by_fragment: dict[str, TocEntry] = {}

    for element in body.iter():
        match = HEADING_RE.match(local_name(element.tag))
        if not match:
            continue
        anchor = nearest_id(element, parents)
        if anchor and anchor in target_map:
            heading_by_fragment[anchor] = target_map[anchor]
    for fragment, entry in target_map.items():
        if not fragment:
            continue
        if fragment in heading_by_fragment:
            continue
        target = next(
            (element for element in body.iter() if element.get("id") == fragment),
            None,
        )
        if target is None:
            raise EpubError(
                f"navigation target fragment does not exist: {member}#{fragment}"
            )
        heading = next(
            (
                element
                for element in target.iter()
                if HEADING_RE.match(local_name(element.tag))
            ),
            None,
        )
        if heading is not None:
            heading_by_fragment[fragment] = entry

    document = {
        "id": stable_id(
            "doc", archive.fingerprint(member), member, spine_item.index
        ),
        "type": "document",
        "title": (
            document_toc_entry.label
            if document_toc_entry and document_toc_entry.label
            else document_title(root, PurePosixPath(member).stem)
        ),
        "spine_index": spine_item.index,
        "linear": spine_item.linear,
        "media_type": spine_item.media_type,
        "properties": sorted(spine_item.properties),
        "source": provenance(archive, member, body, path_map),
        "children": [],
    }
    section_stack: list[dict[str, Any]] = []
    synthetic_fragments: set[str] = set()
    document_toc_consumed = False

    def destination() -> list[dict[str, Any]]:
        return section_stack[-1]["children"] if section_stack else document["children"]

    def open_section(
        title: str,
        level: int,
        element: ET.Element,
        reason: str,
        semantic_roles: Iterable[str] = (),
        fragment_override: str | None = None,
    ) -> None:
        while (
            section_stack
            and section_stack[-1].get("type") == "section"
            and int(section_stack[-1]["level"]) >= level
        ):
            section_stack.pop()
        source = provenance(
            archive,
            member,
            element,
            path_map,
            fragment_override=fragment_override,
        )
        section = {
            "id": stable_id(
                "section",
                archive.fingerprint(member),
                member,
                source["element_path"],
                title,
                level,
            ),
            "type": "section",
            "title": title,
            "level": level,
            "detection_reason": reason,
            "semantic_roles": sorted(set(semantic_roles)),
            "source": source,
            "children": [],
        }
        destination().append(section)
        section_stack.append(section)

    def open_note_aside(
        element: ET.Element,
        roles: Iterable[str],
        title: str,
    ) -> None:
        source = provenance(archive, member, element, path_map)
        level = (
            int(section_stack[-1].get("level", 0)) + 1
            if section_stack
            else 1
        )
        note = {
            "id": stable_id(
                "aside",
                archive.fingerprint(member),
                member,
                source["element_path"],
                ",".join(sorted(set(roles))),
            ),
            "type": "aside",
            "title": clean_text(title),
            "level": level,
            "semantic_roles": sorted(set(roles)),
            "source": source,
            "children": [],
        }
        destination().append(note)
        section_stack.append(note)

    def inherited_semantic_roles(element: ET.Element) -> set[str]:
        roles: set[str] = set()
        current: ET.Element | None = element
        while current is not None and current is not body:
            roles.update(epub_type(current))
            role = current.get("role")
            if role:
                roles.update(token_set(role))
            current = parents.get(id(current))
        return roles

    def has_structural_descendant(element: ET.Element) -> bool:
        for descendant in element.iter():
            if descendant is element:
                continue
            tag = local_name(descendant.tag)
            if tag in ATOMIC_BLOCK_TAGS or HEADING_RE.match(tag):
                return True
        return False

    def emit_loose_text(
        owner: ET.Element, raw_text: str | None, slot: str
    ) -> None:
        value = clean_text(raw_text)
        if not value:
            return
        source = make_source(archive, member, owner, path_map)
        source["text_slot"] = slot
        block = {
            "id": stable_id(
                "node",
                archive.fingerprint(member),
                member,
                source["element_path"],
                "fallback_text",
                slot,
            ),
            "type": "fallback_text",
            "text": value,
            "markdown": value,
            "original_tag": local_name(owner.tag),
            "source": source,
        }
        destination().append(block)

    def visit_children(element: ET.Element) -> None:
        emit_loose_text(element, element.text, "text")
        for child in list(element):
            visit(child, inside_atomic=False)
            emit_loose_text(
                child,
                child.tail,
                f"tail-after:{path_map[id(child)]}",
            )

    def visit(element: ET.Element, inside_atomic: bool = False) -> None:
        nonlocal document_toc_consumed
        tag = local_name(element.tag)
        if tag in IGNORED_TAGS:
            return
        if element.get("hidden") is not None or element.get("aria-hidden") == "true":
            return
        fragment = element.get("id")
        if (
            fragment
            and fragment in target_map
            and fragment not in heading_by_fragment
            and fragment not in synthetic_fragments
        ):
            entry = target_map[fragment]
            open_section(
                entry.label or fragment,
                max(1, entry.depth),
                element,
                "toc_target_without_heading",
                epub_type(element),
            )
            synthetic_fragments.add(fragment)

        heading_match = HEADING_RE.match(tag)
        if heading_match:
            raw_level = int(heading_match.group(1))
            anchor = nearest_id(element, parents)
            entry = target_map.get(anchor or "")
            if entry is None and document_toc_entry and not document_toc_consumed:
                entry = document_toc_entry
                document_toc_consumed = True
            level = max(1, entry.depth) if entry else raw_level
            title = element_text(element) or (entry.label if entry else "Untitled section")
            open_section(
                title,
                level,
                element,
                "toc_linked_heading" if entry else "xhtml_heading",
                inherited_semantic_roles(element),
                fragment_override=anchor if entry and anchor else None,
            )
            return

        if tag in ATOMIC_BLOCK_TAGS and not inside_atomic:
            block = extract_block(archive, member, element, path_map)
            if block:
                destination().append(block)
            return

        if tag in {"section", "article", "aside"}:
            roles = inherited_semantic_roles(element)
            direct_heading = next(
                (
                    child
                    for child in list(element)
                    if HEADING_RE.match(local_name(child.tag))
                ),
                None,
            )
            label = (
                element.get("aria-label")
                or element.get("title")
                or (" ".join(sorted(roles)) if roles else "")
            )
            saved_stack = list(section_stack)
            if tag == "aside" and roles & NOTE_ROLES:
                open_note_aside(element, roles, label)
                visit_children(element)
                section_stack[:] = saved_stack
                return
            if direct_heading is None and label:
                open_section(
                    clean_text(label),
                    int(section_stack[-1]["level"]) + 1 if section_stack else 1,
                    element,
                    "semantic_container_without_heading",
                    roles,
                )
            visit_children(element)
            section_stack[:] = saved_stack
            return

        if (
            tag not in {"body", "html", "main"}
            and element_text(element)
            and not has_structural_descendant(element)
        ):
            block = block_base(archive, member, element, path_map, "fallback_text")
            block["text"] = element_text(element)
            links: list[dict[str, Any]] = []
            images: list[dict[str, Any]] = []
            block["markdown"] = inline_content(
                archive, element, member, links, images
            )
            if tag == "a":
                href = element.get("href") or element.get(f"{{{XLINK_NS}}}href")
                if href:
                    target, fragment, original = resolve_href(member, href)
                    inline_link: dict[str, Any] = {
                        "type": "link",
                        "href": original,
                        "target_path": target,
                        "fragment": fragment,
                        "children": [element_text(element)],
                    }
                    if element.get("id"):
                        inline_link["source_fragment"] = element.get("id")
                        inline_link["id"] = stable_id(
                            "link", member, element.get("id")
                        )
                    block["inline"] = [inline_link]
                else:
                    block["inline"] = inline_tree(element, member)
            else:
                block["inline"] = inline_tree(element, member)
            block["links"] = links
            block["images"] = images
            block["original_tag"] = tag
            destination().append(block)
            return

        children = list(element)
        if not children and tag not in {"body", "html", "main"}:
            loose = element_text(element)
            if loose:
                block = block_base(
                    archive, member, element, path_map, "fallback_text"
                )
                block["text"] = loose
                block["markdown"] = loose
                block["original_tag"] = tag
                destination().append(block)
            return
        visit_children(element)

    if document_toc_entry and not any(
        HEADING_RE.match(local_name(element.tag)) for element in body.iter()
    ):
        open_section(
            document_toc_entry.label or document["title"],
            max(1, document_toc_entry.depth),
            body,
            "document_toc_target_without_heading",
        )
        document_toc_consumed = True
    visit(body)

    addressable: list[tuple[str, str]] = []

    def collect_addressable(value: Any) -> None:
        if isinstance(value, dict):
            source = value.get("source")
            if value.get("id") and isinstance(source, dict):
                source_path = source.get("element_path")
                if source_path:
                    addressable.append((source_path, value["id"]))
            for child in value.values():
                if child is not source:
                    collect_addressable(child)
        elif isinstance(value, list):
            for child in value:
                collect_addressable(child)

    collect_addressable(document)
    inline_fragment_targets: dict[str, str] = {}

    def collect_inline_targets(value: Any) -> None:
        if isinstance(value, dict):
            source_fragment = value.get("source_fragment")
            element_id = value.get("id")
            if source_fragment and element_id:
                inline_fragment_targets[source_fragment] = element_id
            for child in value.values():
                collect_inline_targets(child)
        elif isinstance(value, list):
            for child in value:
                collect_inline_targets(child)

    collect_inline_targets(document)
    fragment_targets: dict[str, str] = {}
    for element in body.iter():
        fragment = element.get("id")
        element_path = path_map.get(id(element))
        if not fragment or not element_path:
            continue
        if fragment in inline_fragment_targets:
            fragment_targets[fragment] = inline_fragment_targets[fragment]
            continue
        ancestors = [
            (candidate_path, candidate_id)
            for candidate_path, candidate_id in addressable
            if element_path == candidate_path
            or element_path.startswith(f"{candidate_path}/")
        ]
        if ancestors:
            fragment_targets[fragment] = max(ancestors, key=lambda item: len(item[0]))[1]
            continue
        descendants = [
            (candidate_path, candidate_id)
            for candidate_path, candidate_id in addressable
            if candidate_path.startswith(f"{element_path}/")
        ]
        fragment_targets[fragment] = (
            min(descendants, key=lambda item: len(item[0]))[1]
            if descendants
            else document["id"]
        )
    document["fragment_targets"] = dict(sorted(fragment_targets.items()))
    return document


def extract_svg_document(
    archive: EpubArchive, spine_item: SpineItem
) -> dict[str, Any]:
    member = spine_item.path
    if not member:
        raise EpubError(f"spine item has no resolved path: {spine_item.idref}")
    root = xml_parse(archive.read(member), member)
    source_ids = validated_source_ids(root, member)
    path_map = element_paths(root)
    title = first_descendant(root, {"title"})
    description = first_descendant(root, {"desc"})
    document_id = stable_id(
        "doc", archive.fingerprint(member), member, spine_item.index
    )
    return {
        "id": document_id,
        "type": "document",
        "title": element_text(title) if title is not None else PurePosixPath(member).stem,
        "spine_index": spine_item.index,
        "linear": spine_item.linear,
        "media_type": spine_item.media_type,
        "properties": sorted(spine_item.properties),
        "source": provenance(archive, member, root, path_map),
        "fragment_targets": {
            source_id: document_id for source_id in sorted(source_ids)
        },
        "children": [
            {
                **block_base(archive, member, root, path_map, "image"),
                "src": member,
                "target_path": member,
                "alt": element_text(description) if description is not None else "",
                "resolved": f"epub://{archive.epub_sha256}/{member}",
            }
        ],
    }


def apply_spine_override(
    archive: EpubArchive,
    package: PackageModel,
    override: dict[str, Any] | None,
) -> list[SpineItem]:
    if not override or "spine_paths" not in override:
        return package.spine
    raw_paths = override["spine_paths"]
    if not isinstance(raw_paths, list) or not raw_paths:
        raise EpubError("override spine_paths must be a non-empty array")
    manifest_by_path = {
        item.path: item for item in package.manifest.values() if item.path
    }
    spine: list[SpineItem] = []
    seen: set[str] = set()
    for index, value in enumerate(raw_paths):
        path = canonical_archive_path(str(value))
        if not archive.exists(path):
            raise EpubError(f"override spine member does not exist: {path}")
        manifest = manifest_by_path.get(path)
        if manifest is None:
            raise EpubError(
                f"override spine member is not declared in the selected manifest: {path}"
            )
        resolve_content_manifest_item(package, manifest.id)
        if path in seen:
            raise EpubError(f"override spine_paths contains a duplicate: {path}")
        seen.add(path)
        spine.append(
            SpineItem(
                index=index,
                idref=manifest.id,
                path=path,
                linear=True,
                properties=set(),
                media_type=manifest.media_type,
            )
        )
    return spine


def resolve_content_manifest_item(
    package: PackageModel, item_id: str
) -> tuple[ManifestItem, list[str]]:
    seen: set[str] = set()
    chain: list[str] = []
    current_id = item_id
    while current_id:
        if current_id in seen:
            raise EpubError(
                f"manifest fallback cycle for spine item {item_id}: {chain}"
            )
        seen.add(current_id)
        chain.append(current_id)
        item = package.manifest.get(current_id)
        if item is None:
            raise EpubError(
                f"manifest fallback references unknown item {current_id}"
            )
        if item.media_type in CONTENT_MEDIA_TYPES:
            return item, chain
        current_id = item.fallback or ""
    original = package.manifest.get(item_id)
    media_type = original.media_type if original else "unknown"
    raise EpubError(
        f"spine item {item_id} has unsupported media type {media_type} "
        "and no EPUB content-document fallback"
    )


def primary_metadata_values(
    metadata: dict[str, list[dict[str, Any]]], names: Sequence[str]
) -> list[str]:
    values: list[str] = []
    for name in names:
        for key, records in metadata.items():
            if local_name(key) != name:
                continue
            values.extend(record["value"] for record in records if record["value"])
    return values


def build_book(
    archive: EpubArchive,
    package: PackageModel,
    layout_report: dict[str, Any],
    toc_entries: list[TocEntry],
    toc_path: str | None,
    toc_kind: str | None,
    toc_source: dict[str, Any] | None,
    override: dict[str, Any] | None,
) -> dict[str, Any]:
    spine = apply_spine_override(archive, package, override)
    if not spine:
        raise EpubError("selected package has an empty spine")
    documents: list[dict[str, Any]] = []
    warnings = list(layout_report.get("warnings", []))
    unresolved_encryption = [
        resource
        for document in layout_report.get("encryption_documents", [])
        for resource in document.get("resources", [])
        if not resource.get("path")
    ]
    if unresolved_encryption:
        raise EpubError(
            "cannot safely resolve encrypted resource declaration(s): "
            + ", ".join(resource.get("uri", "") for resource in unresolved_encryption)
        )
    encrypted_paths = {
        resource["path"]
        for document in layout_report.get("encryption_documents", [])
        for resource in document.get("resources", [])
        if resource.get("path")
    }
    for item in spine:
        manifest, fallback_chain = resolve_content_manifest_item(package, item.idref)
        if not manifest.path:
            raise EpubError(f"spine manifest item has no resolved path: {manifest.id}")
        if not archive.exists(manifest.path):
            raise EpubError(f"spine content member is missing: {manifest.path}")
        if manifest.path in encrypted_paths:
            raise EpubError(
                f"encrypted spine content cannot be extracted: {manifest.path}"
            )
        replacement = SpineItem(
            index=item.index,
            idref=manifest.id,
            path=manifest.path,
            linear=item.linear,
            properties=item.properties,
            media_type=manifest.media_type,
        )
        if len(fallback_chain) > 1:
            warnings.append(
                f"Used manifest fallback chain {' -> '.join(fallback_chain)} "
                f"for spine item {item.idref}."
            )
        if replacement.media_type == "image/svg+xml":
            documents.append(extract_svg_document(archive, replacement))
        else:
            documents.append(
                extract_xhtml_document(archive, replacement, toc_entries)
            )

    seen_targets: dict[tuple[str, str], str] = {}
    for document in documents:
        member = document["source"]["archive_path"]
        for fragment in ("", *document.get("fragment_targets", {}).keys()):
            key = (member, fragment)
            if key in seen_targets:
                suffix = f"#{fragment}" if fragment else ""
                raise EpubError(
                    "duplicate source target across addressable EPUB documents: "
                    f"{member}{suffix}"
                )
            seen_targets[key] = document["id"]

    for encrypted_path in sorted(encrypted_paths):
        if encrypted_path not in {
            document["source"]["archive_path"] for document in documents
        }:
            warnings.append(
                f"Encrypted non-spine resource was not decrypted: {encrypted_path}"
            )

    titles = primary_metadata_values(package.metadata, ["title"])
    creators = primary_metadata_values(package.metadata, ["creator"])
    languages = primary_metadata_values(package.metadata, ["language"])
    identifiers = primary_metadata_values(package.metadata, ["identifier"])
    return {
        "format": "epub-hierarchical-document",
        "format_version": FORMAT_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        "generated_at": utc_now(),
        "source": {
            "epub_path": str(archive.path),
            "epub_sha256": archive.epub_sha256,
            "member_count": len(archive.members),
        },
        "publication": {
            "title": titles[0] if titles else archive.path.stem,
            "creators": creators,
            "languages": languages,
            "identifiers": identifiers,
            "package_version": package.version,
            "unique_identifier_ref": package.unique_identifier_ref,
            "metadata": package.metadata,
            "package_source": provenance(archive, package.path, package.root, element_paths(package.root)),
        },
        "table_of_contents": {
            "kind": toc_kind,
            "source_path": toc_path,
            "source": toc_source,
            "entries": [entry.as_dict() for entry in toc_entries],
        },
        "relationships": {
            "package_path": package.path,
            "manifest": [
                item.as_dict()
                for item in sorted(package.manifest.values(), key=lambda value: value.id)
            ],
            "spine": [item.as_dict() for item in spine],
            "guide": package.guide,
        },
        "content": {
            "type": "book",
            "children": documents,
        },
        "extraction_status": {
            "state": "complete",
            "expected_spine_items": len(spine),
            "extracted_documents": len(documents),
            "omitted_spine_items": [],
        },
        "layout_decision": layout_report,
        "warnings": warnings,
    }


def source_target_map(book: dict[str, Any]) -> dict[tuple[str, str], str]:
    """Build the complete EPUB member/fragment to canonical element-ID map."""

    targets: dict[tuple[str, str], str] = {}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            source = value.get("source")
            element_id = value.get("id")
            if isinstance(source, dict) and element_id:
                member = source.get("archive_path")
                fragment = source.get("fragment_id") or ""
                if member:
                    targets.setdefault((member, fragment), element_id)
            for child in value.values():
                if child is not source:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for document in book["content"]["children"]:
        source = document.get("source", {})
        member = source.get("archive_path")
        if member:
            targets[(member, "")] = document["id"]
            for fragment, element_id in document.get("fragment_targets", {}).items():
                targets[(member, fragment)] = element_id
        visit(document)
    return targets


def inline_html_nodes(
    values: Iterable[str | dict[str, Any]],
    target_map: dict[tuple[str, str], str],
) -> tuple[HtmlNode | str, ...]:
    output: list[HtmlNode | str] = []
    for value in values:
        if isinstance(value, str):
            output.append(text_node(value))
            continue
        kind = value.get("type")
        children = inline_html_nodes(value.get("children", []), target_map)
        if kind in {"strong", "em", "code", "sup", "sub"}:
            output.append(HtmlNode(kind, children=children))
        elif kind == "br":
            output.append(HtmlNode("br"))
        elif kind == "link":
            target_path = value.get("target_path")
            attrs: dict[str, str] = {}
            if value.get("id"):
                attrs["id"] = value["id"]
            if target_path is None:
                href = value.get("href", "")
                if is_safe_url(href, attribute="href"):
                    attrs["href"] = href
                    output.append(HtmlNode("a", attrs, children))
                else:
                    output.extend(children)
            else:
                key = (target_path, value.get("fragment") or "")
                target_id = target_map.get(key)
                if not target_id:
                    raise EpubError(
                        "internal publication link target cannot be resolved: "
                        f"{target_path}#{value.get('fragment') or ''}"
                    )
                attrs["href"] = f"#{target_id}"
                output.append(HtmlNode("a", attrs, children))
        elif kind == "image":
            resolved = value.get("resolved")
            if not resolved:
                raise EpubError("inline image was not materialized")
            attrs = {"src": resolved, "alt": value.get("alt", "")}
            if value.get("title"):
                attrs["title"] = value["title"]
            output.append(HtmlNode("img", attrs))
        else:
            output.extend(children)
    return tuple(output)


def render_list(
    block: dict[str, Any], target_map: dict[tuple[str, str], str]
) -> HtmlNode:
    items: list[HtmlNode] = []
    for item in block.get("items", []):
        children: list[HtmlNode | str] = list(
            inline_html_nodes(item.get("inline", [item.get("text", "")]), target_map)
        )
        children.extend(render_list(child, target_map) for child in item.get("children", []))
        items.append(HtmlNode("li", children=tuple(children)))
    attrs: dict[str, str] = {"id": block["id"]}
    if block.get("ordered") and block.get("start"):
        attrs["start"] = str(block["start"])
    return HtmlNode("ol" if block.get("ordered") else "ul", attrs, tuple(items))


def render_block(
    node: dict[str, Any],
    target_map: dict[tuple[str, str], str],
    heading_level: int,
) -> HtmlNode:
    node_type = node.get("type")
    element_id = node.get("id") or stable_id("html", node_type, node.get("text", ""))
    if node_type == "section":
        level = min(6, max(1, heading_level))
        return HtmlNode(
            "section",
            {"id": element_id},
            (
                HtmlNode(
                    f"h{level}",
                    {"id": f"{element_id}-heading"},
                    (text_node(node.get("title") or "Untitled section"),),
                ),
                *(
                    render_block(child, target_map, min(6, level + 1))
                    for child in node.get("children", [])
                ),
            ),
        )
    if node_type == "aside":
        attrs = {"id": element_id}
        if node.get("title"):
            attrs["title"] = node["title"]
        return HtmlNode(
            "aside",
            attrs,
            tuple(
                render_block(child, target_map, heading_level)
                for child in node.get("children", [])
            ),
        )
    if node_type in {"paragraph", "fallback_text"}:
        inline = node.get("inline", [node.get("text", "")])
        return HtmlNode(
            "p",
            {"id": element_id},
            inline_html_nodes(inline, target_map),
        )
    if node_type == "list":
        return render_list(node, target_map)
    if node_type == "quote":
        attrs = {"id": element_id}
        citation = node.get("citation")
        if citation and is_safe_url(citation, attribute="cite"):
            attrs["cite"] = citation
        return HtmlNode(
            "blockquote",
            attrs,
            inline_html_nodes(
                node.get("inline", [node.get("text", "")]), target_map
            ),
        )
    if node_type == "table":
        children: list[HtmlNode] = []
        if node.get("caption"):
            children.append(
                HtmlNode(
                    "caption",
                    {"id": f"{element_id}-caption"},
                    (text_node(node["caption"]),),
                )
            )
        rows: list[HtmlNode] = []
        for row_index, row in enumerate(node.get("rows", []), start=1):
            cells: list[HtmlNode] = []
            for cell_index, cell in enumerate(row, start=1):
                tag = "th" if cell.get("type") == "header" else "td"
                attrs = {
                    "id": f"{element_id}-r{row_index}-c{cell_index}",
                }
                for span in ("rowspan", "colspan"):
                    if int(cell.get(span, 1)) > 1:
                        attrs[span] = str(cell[span])
                if tag == "th" and cell.get("scope"):
                    attrs["scope"] = str(cell["scope"])
                cells.append(
                    HtmlNode(
                        tag,
                        attrs,
                        inline_html_nodes(
                            cell.get("inline", [cell.get("text", "")]), target_map
                        ),
                    )
                )
            rows.append(
                HtmlNode(
                    "tr",
                    {"id": f"{element_id}-row-{row_index}"},
                    tuple(cells),
                )
            )
        children.append(HtmlNode("tbody", children=tuple(rows)))
        return HtmlNode("table", {"id": element_id}, tuple(children))
    if node_type in {"figure", "image"}:
        images = node.get("images", [node])
        children = []
        for image in images:
            resolved = image.get("resolved")
            if not resolved:
                raise EpubError("image asset was not materialized")
            attrs = {"src": resolved, "alt": image.get("alt", "")}
            if image.get("title"):
                attrs["title"] = image["title"]
            children.append(HtmlNode("img", attrs))
        if node.get("caption"):
            children.append(
                HtmlNode(
                    "figcaption",
                    {"id": f"{element_id}-caption"},
                    (text_node(node["caption"]),),
                )
            )
        return HtmlNode("figure", {"id": element_id}, tuple(children))
    if node_type == "code":
        return HtmlNode(
            "pre",
            {"id": element_id},
            (HtmlNode("code", children=(text_node(node.get("text", "")),)),),
        )
    if node_type == "description_list":
        entries: list[HtmlNode] = []
        for entry_index, entry in enumerate(node.get("entries", []), start=1):
            for term_index, term in enumerate(entry.get("terms", []), start=1):
                entries.append(
                    HtmlNode(
                        "dt",
                        {"id": f"{element_id}-term-{entry_index}-{term_index}"},
                        (text_node(term),),
                    )
                )
            entries.append(
                HtmlNode(
                    "dd",
                    {"id": f"{element_id}-definition-{entry_index}"},
                    (text_node(entry.get("definition", "")),),
                )
            )
        return HtmlNode("dl", {"id": element_id}, tuple(entries))
    if node_type == "thematic_break":
        return HtmlNode("hr", {"id": element_id})
    raise EpubError(f"unsupported extracted block type: {node_type}")


def render_toc(
    entries: Iterable[dict[str, Any]],
    target_map: dict[tuple[str, str], str],
) -> HtmlNode:
    items: list[HtmlNode] = []
    for entry in entries:
        key = (entry.get("target_path") or "", entry.get("fragment") or "")
        target = target_map.get(key)
        if not target:
            raise EpubError(
                "table-of-contents target cannot be resolved: "
                f"{key[0]}#{key[1]}"
            )
        children: list[HtmlNode | str] = [
            HtmlNode(
                "a",
                {"href": f"#{target}"},
                (text_node(entry.get("label") or "Untitled"),),
            )
        ]
        nested = entry.get("children", [])
        if nested:
            children.append(render_toc(nested, target_map))
        items.append(HtmlNode("li", children=tuple(children)))
    return HtmlNode("ol", children=tuple(items))


def render_semantic_html(
    book: dict[str, Any],
    *,
    registered_assets: Mapping[str, str],
) -> str:
    publication = book["publication"]
    target_map = source_target_map(book)
    header_children: list[HtmlNode] = [
        HtmlNode(
            "h1",
            {"id": "publication-title"},
            (text_node(publication["title"]),),
        )
    ]
    if publication.get("creators"):
        header_children.append(
            HtmlNode(
                "p",
                {"id": "publication-creators"},
                (text_node(", ".join(publication["creators"])),),
            )
        )
    content: list[HtmlNode] = [
        HtmlNode("header", {"id": "publication-header"}, tuple(header_children))
    ]
    toc_entries = book["table_of_contents"]["entries"]
    if toc_entries:
        content.append(
            HtmlNode(
                "nav",
                {"id": "table-of-contents", "title": "Table of contents"},
                (
                    HtmlNode(
                        "h2",
                        {"id": "table-of-contents-heading"},
                        (text_node("Table of contents"),),
                    ),
                    render_toc(toc_entries, target_map),
                ),
            )
        )
    for document in book["content"]["children"]:
        document_id = document["id"]
        content.append(
            HtmlNode(
                "section",
                {"id": document_id},
                (
                    HtmlNode(
                        "h2",
                        {"id": f"{document_id}-heading"},
                        (text_node(document.get("title") or "Untitled document"),),
                    ),
                    *(
                        render_block(child, target_map, 3)
                        for child in document.get("children", [])
                    ),
                ),
            )
        )
    metadata: dict[str, Any] = {
        "source_kind": "epub",
        "source_sha256": book["source"]["epub_sha256"],
        "converter_kind": "extract-epub-hierarchy",
        "converter_version": EXTRACTOR_VERSION,
    }
    if publication.get("creators"):
        metadata["creator"] = ", ".join(publication["creators"])
    if publication.get("identifiers"):
        metadata["identifier"] = ", ".join(publication["identifiers"])
    language = publication.get("languages", ["en"])[0] if publication.get("languages") else "en"
    document = build_semantic_document(
        publication["title"],
        tuple(content),
        lang=language,
        metadata=metadata,
        registered_assets=registered_assets,
        asset_hashes=registered_assets,
    )
    return document.canonical_document


def load_override(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise EpubError(f"invalid layout override: {error}") from error
    if not isinstance(value, dict):
        raise EpubError("layout override must be a JSON object")
    unknown = set(value) - {
        "package_path",
        "navigation_path",
        "navigation_kind",
        "spine_paths",
    }
    if unknown:
        raise EpubError(f"unknown layout override field(s): {sorted(unknown)}")
    return value


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=str(path.parent), text=True
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def image_records(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        if value.get("target_path") and ("src" in value or value.get("type") == "image"):
            yield value
        for child in value.values():
            yield from image_records(child)
    elif isinstance(value, list):
        for child in value:
            yield from image_records(child)


def replace_strings(value: Any, replacements: dict[str, str]) -> Any:
    if isinstance(value, dict):
        for key, child in list(value.items()):
            value[key] = replace_strings(child, replacements)
        return value
    if isinstance(value, list):
        for index, child in enumerate(value):
            value[index] = replace_strings(child, replacements)
        return value
    if isinstance(value, str):
        for original, replacement in replacements.items():
            value = value.replace(original, replacement)
    return value


def materialize_assets(
    epub: Path,
    book: dict[str, Any],
    html_path: Path,
) -> dict[str, str]:
    """Copy referenced publication images and return relative-path SHA-256s."""

    records = list(image_records(book["content"]))
    if not records:
        return {}
    encrypted = {
        resource["path"]
        for document in book["layout_decision"].get("encryption_documents", [])
        for resource in document.get("resources", [])
        if resource.get("path")
    }
    assets_dir = html_path.parent / f"{html_path.stem}.assets"
    copied: dict[str, str] = {}
    hashes: dict[str, str] = {}
    replacements: dict[str, str] = {}
    with EpubArchive(epub) as archive:
        for record in records:
            target = record.get("target_path")
            if not target:
                continue
            if target in encrypted:
                raise EpubError(f"encrypted image asset cannot be extracted: {target}")
            if not archive.exists(target):
                raise EpubError(f"referenced image asset is missing: {target}")
            if target not in copied:
                original_name = PurePosixPath(target).name or "image"
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", original_name).strip("-")
                fingerprint = archive.fingerprint(target)[:10]
                output_name = f"{fingerprint}-{safe_name or 'image'}"
                content = archive.read(target)
                output_path = assets_dir / output_name
                atomic_write_bytes(output_path, content)
                expected_hash = hashlib.sha256(content).hexdigest()
                if file_sha256(output_path) != expected_hash:
                    raise EpubError(
                        f"materialized image asset failed hash verification: {target}"
                    )
                copied[target] = f"{assets_dir.name}/{output_name}"
                hashes[copied[target]] = expected_hash
            if record.get("resolved"):
                replacements[record["resolved"]] = copied[target]
            record["resolved"] = copied[target]
    replace_strings(book["content"], replacements)
    return dict(sorted(hashes.items()))


def safe_output_stem(title: str, fallback: str) -> str:
    """Create a portable title-based filename without discarding Unicode."""

    value = unicodedata.normalize("NFC", clean_text(title))
    value = re.sub(r'[/\\:*?"<>|\x00-\x1f]+', "-", value)
    value = value.strip(" .-")
    if not value:
        value = fallback
    return value[:160].rstrip(" .-") or fallback


def default_output_paths(
    epub: Path,
    output_dir: Path | None,
    title: str | None = None,
) -> tuple[Path, Path]:
    folder = output_dir.resolve() if output_dir else epub.resolve().parent
    base = safe_output_stem(title or epub.stem, epub.stem)
    return folder / f"{base}.hierarchy.json", folder / f"{base}.html"


def validate_output_bundle(
    html_path: Path,
    registered_assets: Mapping[str, str],
) -> None:
    """Validate canonical HTML plus every materialized asset."""

    html_text = html_path.read_text(encoding="utf-8")
    document = parse_semantic_html(
        html_text,
        registered_assets=registered_assets,
        asset_hashes=registered_assets,
    )
    if document.canonical_document != html_text:
        raise EpubError("semantic HTML output is not canonical")
    for relative_path, expected_hash in registered_assets.items():
        asset = html_path.parent / relative_path
        if not asset.is_file() or file_sha256(asset) != expected_hash:
            raise EpubError(f"output asset failed verification: {relative_path}")


def extract_to_html(
    epub: Path,
    *,
    output_dir: Path | None = None,
    override: dict[str, Any] | None = None,
    keep_json: bool = False,
    delete_source_after_extract: bool = False,
) -> tuple[Path, Path | None]:
    """Extract, validate, and atomically publish a semantic HTML bundle."""

    epub = epub.resolve()
    book = extract_epub(epub, override)
    json_path, html_path = default_output_paths(
        epub, output_dir, book["publication"]["title"]
    )
    html_path.parent.mkdir(parents=True, exist_ok=True)
    staging_root = Path(
        tempfile.mkdtemp(prefix=f".{html_path.stem}.staging-", dir=html_path.parent)
    )
    staged_html = staging_root / html_path.name
    staged_json = staging_root / json_path.name
    staged_assets = staging_root / f"{html_path.stem}.assets"
    final_assets = html_path.parent / staged_assets.name
    backup_root = Path(
        tempfile.mkdtemp(prefix=f".{html_path.stem}.backup-", dir=html_path.parent)
    )
    backed_up: list[tuple[Path, Path]] = []
    promoted: list[Path] = []

    try:
        asset_hashes = materialize_assets(epub, book, staged_html)
        atomic_write(
            staged_html,
            render_semantic_html(book, registered_assets=asset_hashes),
        )
        validate_output_bundle(staged_html, asset_hashes)
        if keep_json:
            atomic_write(
                staged_json,
                json.dumps(book, ensure_ascii=False, indent=2) + "\n",
            )

        destinations = [html_path, final_assets, json_path]
        for destination in destinations:
            if destination.exists():
                backup = backup_root / destination.name
                os.replace(destination, backup)
                backed_up.append((destination, backup))

        if staged_assets.exists():
            os.replace(staged_assets, final_assets)
            promoted.append(final_assets)
        os.replace(staged_html, html_path)
        promoted.append(html_path)
        if keep_json:
            os.replace(staged_json, json_path)
            promoted.append(json_path)

        validate_output_bundle(html_path, asset_hashes)
        if delete_source_after_extract:
            epub.unlink()
        return html_path, json_path if keep_json else None
    except Exception:
        for path in reversed(promoted):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        for destination, backup in reversed(backed_up):
            if backup.exists():
                os.replace(backup, destination)
        raise
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
        shutil.rmtree(backup_root, ignore_errors=True)


def inspect_epub(epub: Path, override: dict[str, Any] | None = None) -> dict[str, Any]:
    with EpubArchive(epub) as archive:
        report, package_path = discover_layout(archive, override)
        if package_path:
            package = parse_package(archive, package_path)
            select_navigation(archive, package, report, override)
            report["spine"] = [item.as_dict() for item in package.spine]
            report["manifest_count"] = len(package.manifest)
            report["metadata_fields"] = sorted(package.metadata)
            report["requires_layout_resolution"] = bool(report["ambiguities"])
        return report


def extract_epub(
    epub: Path,
    override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with EpubArchive(epub) as archive:
        report, package_path = discover_layout(archive, override)
        if not package_path:
            raise LayoutAmbiguity(
                "package layout is ambiguous; run inspect and provide a layout override"
            )
        package = parse_package(archive, package_path)
        nav_path, nav_kind, toc, toc_source = select_navigation(
            archive, package, report, override
        )
        if report["requires_layout_resolution"]:
            raise LayoutAmbiguity(
                "navigation layout is ambiguous; run inspect and provide a layout override"
            )
        report["spine"] = [item.as_dict() for item in package.spine]
        report["manifest_count"] = len(package.manifest)
        report["metadata_fields"] = sorted(package.metadata)
        return build_book(
            archive,
            package,
            report,
            toc,
            nav_path,
            nav_kind,
            toc_source,
            override,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministically reconstruct EPUB hierarchy and provenance."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_command = subparsers.add_parser(
        "inspect", help="Inspect structural relationships without extracting book prose."
    )
    inspect_command.add_argument("epub", type=Path)
    inspect_command.add_argument("--output", type=Path)
    inspect_command.add_argument("--layout-override", type=Path)

    extract_command = subparsers.add_parser(
        "extract", help="Write one canonical, self-contained semantic HTML document."
    )
    extract_command.add_argument("epub", type=Path)
    extract_command.add_argument("--output-dir", type=Path)
    extract_command.add_argument("--layout-override", type=Path)
    extract_command.add_argument(
        "--keep-json",
        action="store_true",
        help="Also retain the structural JSON as a debugging sidecar.",
    )
    extract_command.add_argument(
        "--delete-source-after-extract",
        action="store_true",
        help="Delete the EPUB only after the HTML and assets pass validation.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        override = load_override(args.layout_override)
        if args.command == "inspect":
            report = inspect_epub(args.epub, override)
            serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
            if args.output:
                atomic_write(args.output.resolve(), serialized)
                print(args.output.resolve())
            else:
                print(serialized, end="")
            return 3 if report["requires_layout_resolution"] else 0

        html_path, json_path = extract_to_html(
            args.epub,
            output_dir=args.output_dir,
            override=override,
            keep_json=args.keep_json,
            delete_source_after_extract=args.delete_source_after_extract,
        )
        if json_path is not None:
            print(json_path)
        print(html_path)
        return 0
    except LayoutAmbiguity as error:
        print(f"layout ambiguity: {error}", file=sys.stderr)
        return 3
    except (EpubError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
