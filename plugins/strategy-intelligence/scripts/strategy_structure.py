"""Deterministic DOM hierarchy and evidence-anchor construction."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Iterable, Mapping

from semantic_html import (
    SemanticDocument,
    parse_semantic_html,
)


VOID_TAGS = frozenset({"meta", "img", "hr", "br"})
HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
STRUCTURAL_TAGS = frozenset(
    {
        "article",
        "main",
        "header",
        "nav",
        "section",
        "aside",
        "ol",
        "ul",
        "dl",
        "table",
        "figure",
        "blockquote",
        "pre",
    }
)
ANCHOR_KINDS: Mapping[str, str] = {
    "h1": "heading",
    "h2": "heading",
    "h3": "heading",
    "h4": "heading",
    "h5": "heading",
    "h6": "heading",
    "p": "paragraph",
    "blockquote": "quote",
    "li": "list_item",
    "dt": "term",
    "dd": "definition",
    "caption": "table_caption",
    "th": "table_header",
    "td": "table_cell",
    "figcaption": "figure_caption",
    "pre": "code",
}


def _stable_id(prefix: str, *parts: Any, length: int = 20) -> str:
    payload = "\0".join(str(part) for part in parts)
    return f"{prefix}_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:length]}"


@dataclass
class _DomNode:
    tag: str
    attrs: dict[str, str]
    parent: "_DomNode | None" = None
    dom_path: str = ""
    children: list["_DomNode"] = field(default_factory=list)
    child_tag_counts: dict[str, int] = field(default_factory=dict)


class _CanonicalDomParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DomNode("#document", {})
        self.stack = [self.root]

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        parent = self.stack[-1]
        tag = tag.lower()
        parent.child_tag_counts[tag] = parent.child_tag_counts.get(tag, 0) + 1
        node = _DomNode(
            tag=tag,
            attrs={name.lower(): value or "" for name, value in attrs},
            parent=parent,
            dom_path=(
                f"{parent.dom_path}/{tag}[{parent.child_tag_counts[tag]}]"
            ),
        )
        parent.children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if len(self.stack) > 1 and self.stack[-1].tag == tag.lower():
            self.stack.pop()


def _walk(node: _DomNode) -> Iterable[_DomNode]:
    yield node
    for child in node.children:
        yield from _walk(child)


def _node_kind(tag: str) -> str:
    return {
        "article": "document",
        "main": "main",
        "section": "section",
        "aside": "aside",
        "header": "header",
        "nav": "navigation",
        "ol": "list",
        "ul": "list",
        "dl": "description_list",
        "table": "table",
        "figure": "figure",
        "blockquote": "quote",
        "pre": "code",
    }.get(tag, "block")


def _optional_timestamp(value: str | None, field_name: str) -> float | None:
    if value in {None, ""}:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be numeric seconds") from error
    if result < 0:
        raise ValueError(f"{field_name} must be non-negative")
    return result


def _timing_node(node: _DomNode) -> _DomNode:
    if node.attrs.get("data-start") or node.attrs.get("data-end"):
        return node
    return next(
        (
            descendant
            for descendant in _walk(node)
            if descendant.tag == "time"
            and (
                descendant.attrs.get("data-start")
                or descendant.attrs.get("data-end")
            )
        ),
        node,
    )


def _first_heading_title(
    node: _DomNode,
    text_by_path: Mapping[str, Any],
) -> str | None:
    for descendant in _walk(node):
        if descendant.tag in HEADING_TAGS:
            element = text_by_path.get(descendant.dom_path)
            if element is not None:
                return element.text
    return None


def _semantic_document(
    canonical_document: str | SemanticDocument,
    *,
    registered_assets: Iterable[str] | Mapping[str, str],
    asset_hashes: Mapping[str, str] | None,
) -> SemanticDocument:
    if isinstance(canonical_document, SemanticDocument):
        return canonical_document
    document = parse_semantic_html(
        canonical_document,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )
    if document.canonical_document != canonical_document:
        raise ValueError("strategy structure requires canonical semantic HTML")
    return document


def derive_structure(
    canonical_document: str | SemanticDocument,
    source_revision_id: str,
    *,
    registered_assets: Iterable[str] | Mapping[str, str] = (),
    asset_hashes: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Project canonical semantic HTML into DOM nodes and exact anchors."""

    if not source_revision_id:
        raise ValueError("source_revision_id is required")
    document = _semantic_document(
        canonical_document,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )
    parser = _CanonicalDomParser()
    parser.feed(document.canonical_document)
    parser.close()
    article = next(
        (node for node in _walk(parser.root) if node.tag == "article"),
        None,
    )
    if article is None:
        raise ValueError("canonical semantic HTML has no article root")

    text_by_path = {element.dom_path: element for element in document.elements}
    dom_by_path = {node.dom_path: node for node in _walk(article)}
    if set(text_by_path) - set(dom_by_path):
        raise ValueError("semantic text projection does not match the DOM")

    nodes: list[dict[str, Any]] = []
    anchors: list[dict[str, Any]] = []
    node_by_id: dict[str, dict[str, Any]] = {}
    parent_by_id: dict[str, str | None] = {}
    ranges: dict[str, list[int]] = {}
    reading_order = 0

    def append_node(node: _DomNode, parent_node_id: str | None) -> str:
        nonlocal reading_order
        element_id = node.attrs.get("id", "")
        if not element_id:
            raise ValueError(
                f"addressable structural element lacks an ID: {node.dom_path}"
            )
        kind = _node_kind(node.tag)
        node_id = _stable_id(
            "node",
            source_revision_id,
            kind,
            element_id,
            node.dom_path,
        )
        row = {
            "node_id": node_id,
            "source_revision_id": source_revision_id,
            "parent_node_id": parent_node_id,
            "node_kind": kind,
            "tag_name": node.tag,
            "element_id": element_id,
            "dom_path": node.dom_path,
            "title": _first_heading_title(node, text_by_path),
            "reading_order": reading_order,
            "start_char": 0,
            "end_char": 0,
        }
        reading_order += 1
        nodes.append(row)
        node_by_id[node_id] = row
        parent_by_id[node_id] = parent_node_id
        return node_id

    def add_range(node_id: str, start: int, end: int) -> None:
        current: str | None = node_id
        while current is not None:
            if current not in ranges:
                ranges[current] = [start, end]
            else:
                ranges[current][0] = min(ranges[current][0], start)
                ranges[current][1] = max(ranges[current][1], end)
            current = parent_by_id[current]

    def visit(node: _DomNode, parent_node_id: str | None) -> None:
        is_text_element = node.dom_path in text_by_path
        create_node = (
            node is article
            or is_text_element
            or (node.tag in STRUCTURAL_TAGS and bool(node.attrs.get("id")))
        )
        current_node_id = parent_node_id
        if create_node:
            current_node_id = append_node(node, parent_node_id)

        if is_text_element:
            assert current_node_id is not None
            element = text_by_path[node.dom_path]
            if node.attrs.get("id") != element.element_id:
                raise ValueError(
                    f"projection element ID mismatch at {node.dom_path}"
                )
            timing = _timing_node(node)
            timestamp_start = _optional_timestamp(
                timing.attrs.get("data-start"), "timestamp_start"
            )
            timestamp_end = _optional_timestamp(
                timing.attrs.get("data-end"), "timestamp_end"
            )
            if (
                timestamp_start is not None
                and timestamp_end is not None
                and timestamp_end < timestamp_start
            ):
                raise ValueError("timestamp_end precedes timestamp_start")
            anchor_kind = ANCHOR_KINDS.get(node.tag, "text")
            anchor_id = _stable_id(
                "anc",
                source_revision_id,
                anchor_kind,
                element.element_id,
                element.global_start,
                element.global_end,
                hashlib.sha256(element.text.encode("utf-8")).hexdigest(),
            )
            anchors.append(
                {
                    "anchor_id": anchor_id,
                    "source_revision_id": source_revision_id,
                    "structural_node_id": current_node_id,
                    "anchor_kind": anchor_kind,
                    "exact_text": element.text,
                    "start_char": element.global_start,
                    "end_char": element.global_end,
                    "start_element_id": element.element_id,
                    "end_element_id": element.element_id,
                    "start_element_offset": 0,
                    "end_element_offset": len(element.text),
                    "speaker": (
                        node.attrs.get("data-speaker")
                        or timing.attrs.get("data-speaker")
                        or None
                    ),
                    "timestamp_start": timestamp_start,
                    "timestamp_end": timestamp_end,
                }
            )
            add_range(
                current_node_id,
                element.global_start,
                element.global_end,
            )

        for child in node.children:
            visit(child, current_node_id)

    visit(article, None)
    cursor = 0
    for row in reversed(nodes):
        extent = ranges.get(row["node_id"])
        if extent is not None:
            row["start_char"], row["end_char"] = extent
            cursor = row["start_char"]
        else:
            row["start_char"] = cursor
            row["end_char"] = cursor

    anchors.sort(
        key=lambda row: (
            row["start_char"],
            row["end_char"],
            row["anchor_id"],
        )
    )
    if "".join(
        (
            ("\n\n" if index else "") + anchor["exact_text"]
            for index, anchor in enumerate(anchors)
        )
    ) != document.canonical_text:
        raise ValueError("derived anchors do not reproduce canonical_text exactly")
    return nodes, anchors


def processing_boundary_nodes(
    nodes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return leaf document/section/aside nodes requiring assessment."""

    candidates = {"document", "section", "aside"}
    parent_ids = {
        node["parent_node_id"]
        for node in nodes
        if node["node_kind"] in candidates and node["parent_node_id"] is not None
    }
    return sorted(
        (
            node
            for node in nodes
            if node["node_kind"] in candidates and node["node_id"] not in parent_ids
        ),
        key=lambda row: row["reading_order"],
    )
