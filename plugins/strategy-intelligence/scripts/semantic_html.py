"""Deterministic ``semantic_html`` documents and evidence projection.

The implementation intentionally accepts a constrained generated-document
profile, not arbitrary webpage HTML.  It uses only the Python standard library
and never fetches a URL or reads an asset.
"""

from __future__ import annotations

import hashlib
import html
import posixpath
import json
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import unquote, urlsplit

from strategy_validation import ValidationReport


SEMANTIC_HTML_VERSION = "semantic_html"

ALLOWED_TAGS = frozenset(
    {
        "html",
        "head",
        "meta",
        "title",
        "body",
        "article",
        "header",
        "main",
        "nav",
        "section",
        "aside",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "hr",
        "br",
        "blockquote",
        "ol",
        "ul",
        "li",
        "dl",
        "dt",
        "dd",
        "table",
        "caption",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "figure",
        "figcaption",
        "img",
        "pre",
        "code",
        "strong",
        "em",
        "sup",
        "sub",
        "a",
        "time",
    }
)
VOID_TAGS = frozenset({"meta", "img", "hr", "br"})
ALLOWED_ATTRIBUTES = frozenset(
    {
        "id",
        "href",
        "src",
        "alt",
        "title",
        "cite",
        "lang",
        "datetime",
        "scope",
        "rowspan",
        "colspan",
        "start",
        "charset",
        "name",
        "content",
        "data-start",
        "data-end",
        "data-speaker",
    }
)
URL_ATTRIBUTES = frozenset({"href", "src", "cite"})
FORBIDDEN_ATTRIBUTES = frozenset({"style", "class", "hidden", "aria-hidden"})
TEXT_BLOCK_TAGS = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "blockquote",
        "li",
        "dt",
        "dd",
        "caption",
        "th",
        "td",
        "figcaption",
        "pre",
    }
)
STRUCTURAL_CONTAINER_TAGS = frozenset(
    {
        "html",
        "head",
        "body",
        "article",
        "header",
        "main",
        "nav",
        "section",
        "aside",
        "ol",
        "ul",
        "dl",
        "table",
        "thead",
        "tbody",
        "tr",
        "figure",
    }
)
_CHILD_BLOCK_TAGS = TEXT_BLOCK_TAGS | frozenset(
    {"section", "article", "header", "main", "nav", "aside", "figure", "table"}
)
_UNSAFE_SCHEMES = frozenset(
    {"data", "file", "javascript", "vbscript", "blob", "about"}
)
_HREF_SCHEMES = frozenset({"http", "https", "mailto"})
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
_BULLET_RE = re.compile(r"^[ \t]*[-*+][ \t]+(.+?)\s*$")
_ORDERED_RE = re.compile(r"^[ \t]*(\d+)[.)][ \t]+(.+?)\s*$")
_TABLE_DIVIDER_RE = re.compile(
    r"^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*$"
)
_METADATA_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_SPACE_RE = re.compile(r"\s+")
_SLUG_RE = re.compile(r"[^a-z0-9]+")

GLOBAL_CONTENT_ATTRIBUTES = frozenset({"id", "title", "lang"})
TAG_ATTRIBUTES: Mapping[str, frozenset[str]] = {
    "html": frozenset({"lang"}),
    "head": frozenset(),
    "meta": frozenset({"charset", "name", "content"}),
    "title": frozenset(),
    "body": frozenset(),
    "article": GLOBAL_CONTENT_ATTRIBUTES,
    "header": GLOBAL_CONTENT_ATTRIBUTES,
    "main": GLOBAL_CONTENT_ATTRIBUTES,
    "nav": GLOBAL_CONTENT_ATTRIBUTES,
    "section": GLOBAL_CONTENT_ATTRIBUTES,
    "aside": GLOBAL_CONTENT_ATTRIBUTES,
    "h1": GLOBAL_CONTENT_ATTRIBUTES,
    "h2": GLOBAL_CONTENT_ATTRIBUTES,
    "h3": GLOBAL_CONTENT_ATTRIBUTES,
    "h4": GLOBAL_CONTENT_ATTRIBUTES,
    "h5": GLOBAL_CONTENT_ATTRIBUTES,
    "h6": GLOBAL_CONTENT_ATTRIBUTES,
    "p": GLOBAL_CONTENT_ATTRIBUTES
    | frozenset({"data-start", "data-end", "data-speaker"}),
    "hr": frozenset({"id"}),
    "br": frozenset(),
    "blockquote": GLOBAL_CONTENT_ATTRIBUTES | frozenset({"cite"}),
    "ol": GLOBAL_CONTENT_ATTRIBUTES | frozenset({"start"}),
    "ul": GLOBAL_CONTENT_ATTRIBUTES,
    "li": GLOBAL_CONTENT_ATTRIBUTES,
    "dl": GLOBAL_CONTENT_ATTRIBUTES,
    "dt": GLOBAL_CONTENT_ATTRIBUTES,
    "dd": GLOBAL_CONTENT_ATTRIBUTES,
    "table": GLOBAL_CONTENT_ATTRIBUTES,
    "caption": GLOBAL_CONTENT_ATTRIBUTES,
    "thead": GLOBAL_CONTENT_ATTRIBUTES,
    "tbody": GLOBAL_CONTENT_ATTRIBUTES,
    "tr": GLOBAL_CONTENT_ATTRIBUTES,
    "th": GLOBAL_CONTENT_ATTRIBUTES | frozenset({"scope", "rowspan", "colspan"}),
    "td": GLOBAL_CONTENT_ATTRIBUTES | frozenset({"rowspan", "colspan"}),
    "figure": GLOBAL_CONTENT_ATTRIBUTES,
    "figcaption": GLOBAL_CONTENT_ATTRIBUTES,
    "img": frozenset({"id", "src", "alt", "title", "lang"}),
    "pre": GLOBAL_CONTENT_ATTRIBUTES,
    "code": GLOBAL_CONTENT_ATTRIBUTES,
    "strong": GLOBAL_CONTENT_ATTRIBUTES,
    "em": GLOBAL_CONTENT_ATTRIBUTES,
    "sup": GLOBAL_CONTENT_ATTRIBUTES,
    "sub": GLOBAL_CONTENT_ATTRIBUTES,
    "a": GLOBAL_CONTENT_ATTRIBUTES | frozenset({"href"}),
    "time": GLOBAL_CONTENT_ATTRIBUTES
    | frozenset({"datetime", "data-start", "data-end", "data-speaker"}),
}
TAG_ALLOWED_ATTRIBUTES = TAG_ATTRIBUTES
REQUIRED_ID_TAGS = TEXT_BLOCK_TAGS | frozenset(
    {
        "article",
        "header",
        "main",
        "nav",
        "section",
        "aside",
        "table",
        "tr",
        "figure",
        "img",
    }
)


@dataclass(frozen=True)
class HtmlNode:
    """One safe semantic element accepted by the public serializer."""

    tag: str
    attrs: Mapping[str, str] = field(default_factory=dict)
    children: tuple["HtmlNode | str", ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "tag", self.tag.lower())
        object.__setattr__(
            self,
            "attrs",
            {str(key).lower(): _nfc(str(value)) for key, value in self.attrs.items()},
        )
        object.__setattr__(self, "children", tuple(self.children))


def text_node(value: Any) -> str:
    """Return a normalized text child for :class:`HtmlNode`."""

    return _nfc(str(value))


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    parent: "_Node | None" = None
    children: list["_Node | str"] = field(default_factory=list)
    dom_path: str = ""


@dataclass(frozen=True)
class TextElement:
    element_id: str
    dom_path: str
    global_start: int
    global_end: int
    text: str


@dataclass(frozen=True)
class SemanticDocument:
    canonical_document: str
    canonical_text: str
    document_sha256: str
    text_sha256: str
    elements: tuple[TextElement, ...]
    metadata: Mapping[str, str]
    format_version: str = SEMANTIC_HTML_VERSION


@dataclass(frozen=True)
class EvidenceSegment:
    element_id: str
    dom_path: str
    local_start: int
    local_end: int
    global_start: int
    global_end: int


@dataclass(frozen=True)
class EvidenceLocator:
    element_id: str
    dom_path: str
    local_start: int
    local_end: int
    global_start: int
    global_end: int
    exact_excerpt: str
    segments: tuple[EvidenceSegment, ...] = field(default_factory=tuple)
    end_element_id: str = ""
    end_dom_path: str = ""


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))


def _decode_path(value: str) -> str:
    decoded = value
    for _ in range(3):
        expanded = unquote(decoded)
        if expanded == decoded:
            break
        decoded = expanded
    return decoded


def _safe_relative_path(value: str) -> str | None:
    decoded = _decode_path(value).strip()
    if not decoded or "\\" in decoded or "\x00" in decoded:
        return None
    split = urlsplit(decoded)
    if split.scheme or split.netloc or split.path.startswith("/"):
        return None
    path = split.path
    if not path:
        return "" if split.fragment else None
    parts = PurePosixPath(path).parts
    if any(part in {"", ".", ".."} for part in parts):
        return None
    normalized = posixpath.normpath(path)
    if normalized == ".." or normalized.startswith("../"):
        return None
    return normalized


def is_safe_url(
    value: str,
    *,
    attribute: str,
    registered_assets: Iterable[str] = (),
) -> bool:
    """Return whether a functional URL is safe for the given attribute."""

    if not isinstance(value, str):
        return False
    candidate = _decode_path(value).strip()
    if not candidate or any(ord(char) < 32 for char in candidate):
        return False
    attribute = attribute.lower()
    split = urlsplit(candidate)
    scheme = split.scheme.lower()
    if scheme in _UNSAFE_SCHEMES:
        return False

    if attribute == "src":
        if scheme or split.netloc:
            return False
        path = _safe_relative_path(candidate)
        if not path:
            return False
        registered = {
            normalized
            for item in registered_assets
            if (normalized := _safe_relative_path(str(item)))
        }
        return path in registered

    if attribute not in {"href", "cite"}:
        return False
    if scheme:
        return scheme in _HREF_SCHEMES and bool(split.netloc or scheme == "mailto")
    return _safe_relative_path(candidate) is not None


def _asset_registry(
    registered_assets: Iterable[str] | Mapping[str, str],
) -> tuple[frozenset[str], dict[str, str]]:
    if isinstance(registered_assets, Mapping):
        items = registered_assets.items()
    else:
        items = ((item, "") for item in registered_assets)
    paths: set[str] = set()
    hashes: dict[str, str] = {}
    for raw_path, raw_digest in items:
        path = _safe_relative_path(str(raw_path))
        if not path:
            continue
        paths.add(path)
        digest = str(raw_digest).strip().lower()
        if digest:
            hashes[path] = digest
    return frozenset(paths), hashes


class _SemanticParser(HTMLParser):
    def __init__(
        self,
        report: ValidationReport,
        registered_assets: Iterable[str] | Mapping[str, str],
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.report = report
        self.registered_assets, self.expected_asset_hashes = _asset_registry(
            registered_assets
        )
        self.root = _Node("#document", {})
        self.stack: list[_Node] = [self.root]
        self.doctype_count = 0
        self.ids: set[str] = set()
        self.malformed = False

    @property
    def current(self) -> _Node:
        return self.stack[-1]

    def _issue(
        self,
        code: str,
        *,
        path: str,
        value: Any,
        message: str,
    ) -> None:
        self.report.add(
            code,
            entity_kind="semantic_html",
            path=path,
            value=value,
            rule_id=f"{SEMANTIC_HTML_VERSION}.security",
            message=message,
        )

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower() != "doctype html":
            self._issue(
                "SEMANTIC_HTML_SHELL_INVALID",
                path="doctype",
                value=decl,
                message="Only the HTML5 doctype is permitted.",
            )
        self.doctype_count += 1

    def handle_comment(self, data: str) -> None:
        self._issue(
            "SEMANTIC_HTML_DOCUMENT_INVALID",
            path="comment",
            value=data,
            message="Comments are not part of the canonical profile.",
        )

    def handle_entityref(self, name: str) -> None:  # pragma: no cover
        self.handle_data(html.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:  # pragma: no cover
        self.handle_data(html.unescape(f"&#{name};"))

    def handle_data(self, data: str) -> None:
        if data:
            if data.strip() and self.current.tag in STRUCTURAL_CONTAINER_TAGS:
                self._issue(
                    "SEMANTIC_HTML_DOCUMENT_INVALID",
                    path=f"element.{self.current.tag}.text",
                    value=data,
                    message=(
                        "Visible text in structural containers must be wrapped "
                        "in an addressable evidence-bearing element."
                    ),
                )
            self.current.children.append(_nfc(data))

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag = tag.lower()
        if tag not in ALLOWED_TAGS:
            self._issue(
                "SEMANTIC_HTML_ELEMENT_FORBIDDEN",
                path=f"element.{tag}",
                value=tag,
                message="Element is outside the semantic HTML allowlist.",
            )
        normalized_attrs: dict[str, str] = {}
        for raw_name, raw_value in attrs:
            name = raw_name.lower()
            value = "" if raw_value is None else _nfc(raw_value)
            if (
                name.startswith("on")
                or name in FORBIDDEN_ATTRIBUTES
                or name not in ALLOWED_ATTRIBUTES
                or name not in TAG_ATTRIBUTES.get(tag, frozenset())
            ):
                self._issue(
                    "SEMANTIC_HTML_ATTRIBUTE_FORBIDDEN",
                    path=f"element.{tag}.attribute.{name}",
                    value=value,
                    message="Attribute is outside the functional allowlist.",
                )
                continue
            if name in URL_ATTRIBUTES and not is_safe_url(
                value,
                attribute=name,
                registered_assets=self.registered_assets,
            ):
                code = (
                    "SEMANTIC_HTML_ASSET_UNREGISTERED"
                    if name == "src"
                    else "SEMANTIC_HTML_URL_UNSAFE"
                )
                self._issue(
                    code,
                    path=f"element.{tag}.attribute.{name}",
                    value=value,
                    message="URL is unsafe or does not resolve to a registered asset.",
                )
            if name == "id":
                if not value or value in self.ids:
                    self._issue(
                        "SEMANTIC_HTML_ID_DUPLICATE",
                        path=f"element.{tag}.attribute.id",
                        value=value,
                        message="Element IDs must be non-empty and unique.",
                    )
                self.ids.add(value)
            normalized_attrs[name] = value

        if tag in REQUIRED_ID_TAGS and not normalized_attrs.get("id"):
            self._issue(
                "SEMANTIC_HTML_EVIDENCE_ID_REQUIRED",
                path=f"element.{tag}.attribute.id",
                value=None,
                message="Evidence-bearing elements require stable IDs.",
            )
        if tag == "meta":
            charset = normalized_attrs.get("charset")
            name = normalized_attrs.get("name")
            content = normalized_attrs.get("content")
            valid_charset = (
                charset is not None
                and charset.lower() == "utf-8"
                and name is None
                and content is None
            )
            valid_metadata = (
                charset is None
                and isinstance(name, str)
                and name.startswith("strategy:")
                and bool(_METADATA_KEY_RE.fullmatch(name.removeprefix("strategy:")))
                and content is not None
            )
            if not (valid_charset or valid_metadata):
                self._issue(
                    "SEMANTIC_HTML_METADATA_INVALID",
                    path="element.meta",
                    value=normalized_attrs,
                    message="Meta must be UTF-8 charset or constrained strategy metadata.",
                )

        node = _Node(tag, normalized_attrs, parent=self.current)
        self.current.children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in VOID_TAGS:
            self._issue(
                "SEMANTIC_HTML_MALFORMED",
                path=f"element.{tag}",
                value=tag,
                message="Void element must not have an end tag.",
            )
            self.malformed = True
            return
        if len(self.stack) == 1 or self.current.tag != tag:
            self._issue(
                "SEMANTIC_HTML_MALFORMED",
                path=f"element.{tag}",
                value=tag,
                message="End tag does not match the open-element stack.",
            )
            self.malformed = True
            return
        self.stack.pop()

    def close(self) -> None:
        super().close()
        if len(self.stack) != 1:
            self._issue(
                "SEMANTIC_HTML_MALFORMED",
                path="document",
                value=[node.tag for node in self.stack[1:]],
                message="Document contains unclosed elements.",
            )
            self.malformed = True


def _element_children(node: _Node, tag: str | None = None) -> list[_Node]:
    return [
        child
        for child in node.children
        if isinstance(child, _Node) and (tag is None or child.tag == tag)
    ]


def _descendants(node: _Node, tag: str) -> list[_Node]:
    result: list[_Node] = []
    for child in node.children:
        if isinstance(child, _Node):
            if child.tag == tag:
                result.append(child)
            result.extend(_descendants(child, tag))
    return result


def _node_text(node: _Node) -> str:
    chunks: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            chunks.append(child)
        elif child.tag == "br":
            chunks.append("\n")
        elif child.tag != "img":
            chunks.append(_node_text(child))
    raw = "".join(chunks)
    if node.tag == "pre":
        return _nfc(raw).strip("\n")
    return _SPACE_RE.sub(" ", _nfc(raw)).strip()


def _assign_dom_paths(node: _Node, path: str = "") -> None:
    counts: dict[str, int] = {}
    for child in node.children:
        if not isinstance(child, _Node):
            continue
        counts[child.tag] = counts.get(child.tag, 0) + 1
        child.dom_path = f"{path}/{child.tag}[{counts[child.tag]}]"
        _assign_dom_paths(child, child.dom_path)


def _has_descendant_text_block(node: _Node) -> bool:
    return any(
        isinstance(child, _Node)
        and (
            child.tag in _CHILD_BLOCK_TAGS
            or _has_descendant_text_block(child)
        )
        for child in node.children
    )


def _projection(root: _Node) -> tuple[str, tuple[TextElement, ...]]:
    _assign_dom_paths(root)
    blocks: list[tuple[_Node, str]] = []

    def visit(node: _Node) -> None:
        if node.tag in TEXT_BLOCK_TAGS and not _has_descendant_text_block(node):
            text = _node_text(node)
            if text:
                blocks.append((node, text))
            return
        for child in node.children:
            if isinstance(child, _Node):
                visit(child)

    for html_node in _element_children(root, "html"):
        for body in _element_children(html_node, "body"):
            for article in _element_children(body, "article"):
                visit(article)

    parts: list[str] = []
    elements: list[TextElement] = []
    cursor = 0
    for node, text in blocks:
        if parts:
            parts.append("\n\n")
            cursor += 2
        start = cursor
        parts.append(text)
        cursor += len(text)
        element_id = node.attrs.get("id", "")
        elements.append(
            TextElement(
                element_id=element_id,
                dom_path=node.dom_path,
                global_start=start,
                global_end=cursor,
                text=text,
            )
        )
    return "".join(parts), tuple(elements)


def _metadata_pairs(metadata: Mapping[str, Any] | None) -> tuple[tuple[str, str], ...]:
    if not metadata:
        return ()
    pairs: list[tuple[str, str]] = []
    for raw_key, raw_value in metadata.items():
        key = str(raw_key).strip().lower()
        if not _METADATA_KEY_RE.fullmatch(key):
            report = ValidationReport()
            report.add(
                "SEMANTIC_HTML_METADATA_INVALID",
                entity_kind="semantic_html",
                path=f"metadata.{key}",
                value=raw_value,
                rule_id=f"{SEMANTIC_HTML_VERSION}.metadata",
                message="Metadata key is outside the constrained profile.",
            )
            report.raise_for_errors()
        if raw_value is None:
            continue
        if isinstance(raw_value, bool):
            value = "true" if raw_value else "false"
        elif isinstance(raw_value, (str, int, float)):
            value = _nfc(str(raw_value))
        else:
            report = ValidationReport()
            report.add(
                "SEMANTIC_HTML_METADATA_INVALID",
                entity_kind="semantic_html",
                path=f"metadata.{key}",
                value=raw_value,
                rule_id=f"{SEMANTIC_HTML_VERSION}.metadata",
                message="Metadata values must be scalar.",
            )
            report.raise_for_errors()
        pairs.append((key, value))
    return tuple(sorted(pairs))


def _node_plain_text(node: HtmlNode) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        elif child.tag != "img":
            parts.append(_node_plain_text(child))
    return _SPACE_RE.sub(" ", "".join(parts)).strip()


def _with_stable_ids(content: Sequence[HtmlNode]) -> tuple[HtmlNode, ...]:
    ordinal = 0
    heading_slugs: dict[str, int] = {}

    def visit(node: HtmlNode) -> HtmlNode:
        nonlocal ordinal
        children = tuple(
            visit(child) if isinstance(child, HtmlNode) else _nfc(child)
            for child in node.children
        )
        attrs = dict(node.attrs)
        if node.tag in REQUIRED_ID_TAGS and not attrs.get("id"):
            ordinal += 1
            text = _node_plain_text(HtmlNode(node.tag, attrs, children))
            if node.tag.startswith("h") and len(node.tag) == 2:
                base = _slug(text)
                heading_slugs[base] = heading_slugs.get(base, 0) + 1
                attrs["id"] = (
                    base
                    if heading_slugs[base] == 1
                    else f"{base}-{heading_slugs[base]}"
                )
            elif node.tag == "section":
                attrs["id"] = _stable_block_id("section", ordinal, text)
            else:
                attrs["id"] = _stable_block_id(node.tag, ordinal, text)
        return HtmlNode(node.tag, attrs, children)

    return tuple(visit(node) for node in content)


def _serialize_node(node: HtmlNode) -> str:
    if node.tag not in ALLOWED_TAGS or node.tag in {"html", "head", "body", "article"}:
        report = ValidationReport()
        report.add(
            "SEMANTIC_HTML_ELEMENT_FORBIDDEN",
            entity_kind="semantic_html",
            path=f"builder.{node.tag}",
            value=node.tag,
            rule_id=f"{SEMANTIC_HTML_VERSION}.builder",
            message="Builder content must use an allowed article-content tag.",
        )
        report.raise_for_errors()
    attributes = "".join(
        f' {name}="{html.escape(str(value), quote=True)}"'
        for name, value in sorted(node.attrs.items())
    )
    if node.tag in VOID_TAGS:
        if node.children:
            report = ValidationReport()
            report.add(
                "SEMANTIC_HTML_DOCUMENT_INVALID",
                entity_kind="semantic_html",
                path=f"builder.{node.tag}.children",
                value=len(node.children),
                rule_id=f"{SEMANTIC_HTML_VERSION}.builder",
                message="Void elements cannot contain children.",
            )
            report.raise_for_errors()
        return f"<{node.tag}{attributes}>"
    children = "".join(
        _serialize_node(child)
        if isinstance(child, HtmlNode)
        else html.escape(_nfc(child), quote=False)
        for child in node.children
    )
    return f"<{node.tag}{attributes}>{children}</{node.tag}>"


def _serialize_shell(
    *,
    title: str,
    content: Sequence[HtmlNode],
    lang: str,
    metadata: Mapping[str, Any] | None,
    article_id: str = "document",
) -> str:
    safe_title = html.escape(_nfc(title).strip(), quote=False)
    safe_lang = html.escape(_nfc(lang).strip() or "en", quote=True)
    metadata_lines = [
        '<meta content="'
        + html.escape(value, quote=True)
        + '" name="strategy:'
        + html.escape(key, quote=True)
        + '">'
        for key, value in _metadata_pairs(metadata)
    ]
    body = "\n".join(_serialize_node(node) for node in content)
    head_lines = [
        '<meta charset="utf-8">',
        *metadata_lines,
        f"<title>{safe_title}</title>",
    ]
    return (
        "<!doctype html>\n"
        f'<html lang="{safe_lang}">\n'
        "<head>\n"
        + "\n".join(head_lines)
        + "\n</head>\n"
        "<body>\n"
        f'<article id="{html.escape(article_id, quote=True)}">\n'
        f"{body}\n"
        "</article>\n"
        "</body>\n"
        "</html>\n"
    )


def serialize_semantic_html(
    title: str,
    content: HtmlNode | Sequence[HtmlNode],
    *,
    lang: str = "en",
    metadata: Mapping[str, Any] | None = None,
    registered_assets: Iterable[str] | Mapping[str, str] = (),
    asset_hashes: Mapping[str, str] | None = None,
) -> str:
    """Serialize builder nodes into canonical, validated HTML text."""

    nodes = (content,) if isinstance(content, HtmlNode) else tuple(content)
    if not all(isinstance(node, HtmlNode) for node in nodes):
        raise TypeError("content must contain only HtmlNode values")
    nodes = _with_stable_ids(nodes)
    result = _serialize_shell(
        title=title,
        content=nodes,
        lang=lang,
        metadata=metadata,
        article_id="document",
    )
    report = validate_semantic_html(
        result,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )
    report.raise_for_errors()
    return result


def build_semantic_document(
    title: str,
    content: HtmlNode | Sequence[HtmlNode],
    *,
    lang: str = "en",
    metadata: Mapping[str, Any] | None = None,
    registered_assets: Iterable[str] | Mapping[str, str] = (),
    asset_hashes: Mapping[str, str] | None = None,
) -> SemanticDocument:
    """Build, validate, hash, and project one canonical semantic document."""

    serialized = serialize_semantic_html(
        title,
        content,
        lang=lang,
        metadata=metadata,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )
    return parse_semantic_html(
        serialized,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )


def _public_node(node: _Node) -> HtmlNode:
    return HtmlNode(
        node.tag,
        dict(node.attrs),
        tuple(
            _public_node(child)
            if isinstance(child, _Node)
            else child
            for child in node.children
            if not (
                isinstance(child, str)
                and not child.strip()
                and node.tag in STRUCTURAL_CONTAINER_TAGS
            )
        ),
    )


def _read_parser_metadata(parser: _SemanticParser) -> dict[str, str]:
    html_node = _element_children(parser.root, "html")[0]
    head = _element_children(html_node, "head")[0]
    result: dict[str, str] = {}
    for meta in _element_children(head, "meta"):
        name = meta.attrs.get("name", "")
        if name.startswith("strategy:"):
            result[name.removeprefix("strategy:")] = meta.attrs.get("content", "")
    return dict(sorted(result.items()))


def read_metadata(document: SemanticDocument | str) -> dict[str, str]:
    """Read constrained portable metadata from a canonical document."""

    if isinstance(document, SemanticDocument):
        return {
            key: value
            for key, value in sorted(document.metadata.items())
            if key not in {"title", "lang"}
        }
    html_text = document
    report = validate_semantic_html(html_text)
    report.raise_for_errors()
    parser = _SemanticParser(ValidationReport(), ())
    parser.feed(_nfc(html_text))
    parser.close()
    return _read_parser_metadata(parser)


def _canonical_from_parser(parser: _SemanticParser) -> str:
    html_node = _element_children(parser.root, "html")[0]
    head = _element_children(html_node, "head")[0]
    body = _element_children(html_node, "body")[0]
    article = _element_children(body, "article")[0]
    title = _node_text(_element_children(head, "title")[0])
    return _serialize_shell(
        title=title,
        content=tuple(
            _public_node(child)
            for child in article.children
            if isinstance(child, _Node)
        ),
        lang=html_node.attrs["lang"],
        metadata=_read_parser_metadata(parser),
        article_id=article.attrs.get("id", "document"),
    )


def validate_semantic_html(
    html_text: str,
    *,
    registered_assets: Iterable[str] | Mapping[str, str] = (),
    asset_hashes: Mapping[str, str] | None = None,
) -> ValidationReport:
    """Validate a complete document against ``semantic_html``."""

    report = ValidationReport()
    if not isinstance(html_text, str):
        report.add(
            "SEMANTIC_HTML_DOCUMENT_INVALID",
            entity_kind="semantic_html",
            path="document",
            value=html_text,
            rule_id=f"{SEMANTIC_HTML_VERSION}.document",
            message="Canonical document must be Unicode text.",
        )
        return report
    parser = _SemanticParser(report, registered_assets)
    try:
        parser.feed(_nfc(html_text))
        parser.close()
    except (UnicodeError, ValueError) as exc:
        report.add(
            "SEMANTIC_HTML_MALFORMED",
            entity_kind="semantic_html",
            path="document",
            value=str(exc),
            rule_id=f"{SEMANTIC_HTML_VERSION}.parse",
            message="Document could not be parsed deterministically.",
        )
        return report

    html_nodes = _element_children(parser.root, "html")
    if parser.doctype_count != 1 or len(html_nodes) != 1:
        report.add(
            "SEMANTIC_HTML_SHELL_INVALID",
            entity_kind="semantic_html",
            path="document.shell",
            value={"doctype_count": parser.doctype_count, "html_count": len(html_nodes)},
            rule_id=f"{SEMANTIC_HTML_VERSION}.shell",
            message="Document requires one HTML5 doctype and one html root.",
        )
        return report

    html_node = html_nodes[0]
    heads = _element_children(html_node, "head")
    bodies = _element_children(html_node, "body")
    extra_root = [
        node.tag
        for node in _element_children(html_node)
        if node.tag not in {"head", "body"}
    ]
    shell_valid = (
        len(heads) == 1
        and len(bodies) == 1
        and not extra_root
        and bool(html_node.attrs.get("lang"))
    )
    if shell_valid:
        head = heads[0]
        titles = _element_children(head, "title")
        metas = _element_children(head, "meta")
        articles = _element_children(bodies[0], "article")
        body_extras = [
            node.tag
            for node in _element_children(bodies[0])
            if node.tag != "article"
        ]
        shell_valid = (
            len(titles) == 1
            and bool(_node_text(titles[0]))
            and any(meta.attrs.get("charset", "").lower() == "utf-8" for meta in metas)
            and len(articles) == 1
            and not body_extras
        )
    if not shell_valid:
        report.add(
            "SEMANTIC_HTML_SHELL_INVALID",
            entity_kind="semantic_html",
            path="document.shell",
            value=None,
            rule_id=f"{SEMANTIC_HTML_VERSION}.shell",
            message="Document does not match the required canonical shell.",
        )

    local_fragments: list[str] = []
    for anchor in _descendants(html_node, "a"):
        target = anchor.attrs.get("href", "")
        if target.startswith("#"):
            local_fragments.append(target[1:])
    for target in sorted(local_fragments):
        if not target or target not in parser.ids:
            report.add(
                "SEMANTIC_HTML_FRAGMENT_TARGET_INVALID",
                entity_kind="semantic_html",
                path="element.a.attribute.href",
                value=f"#{target}",
                rule_id=f"{SEMANTIC_HTML_VERSION}.fragment",
                message="Local fragment does not resolve to a document element ID.",
            )

    registered_paths, expected_hashes = _asset_registry(registered_assets)
    if asset_hashes is not None:
        observed: dict[str, str] = {}
        for raw_path, raw_digest in asset_hashes.items():
            path = _safe_relative_path(str(raw_path))
            digest = str(raw_digest).strip().lower()
            if not path or not _HASH_RE.fullmatch(digest):
                report.add(
                    "SEMANTIC_HTML_ASSET_INTEGRITY_INVALID",
                    entity_kind="semantic_html",
                    path=f"assets.{raw_path}",
                    value=raw_digest,
                    rule_id=f"{SEMANTIC_HTML_VERSION}.asset_integrity",
                    message="Observed asset digest must be a portable SHA-256 mapping.",
                )
                continue
            observed[path] = digest
        for path, expected in sorted(expected_hashes.items()):
            if (
                not _HASH_RE.fullmatch(expected)
                or observed.get(path) != expected
            ):
                report.add(
                    "SEMANTIC_HTML_ASSET_INTEGRITY_INVALID",
                    entity_kind="semantic_html",
                    path=f"assets.{path}",
                    value={"expected": expected, "observed": observed.get(path)},
                    rule_id=f"{SEMANTIC_HTML_VERSION}.asset_integrity",
                    message="Registered asset digest does not match the observed digest.",
                )
        for path in sorted(observed):
            if path not in registered_paths:
                report.add(
                    "SEMANTIC_HTML_ASSET_UNREGISTERED",
                    entity_kind="semantic_html",
                    path=f"assets.{path}",
                    value=observed[path],
                    rule_id=f"{SEMANTIC_HTML_VERSION}.asset_registry",
                    message="Observed asset is absent from the registered asset bundle.",
                )
    return report


def parse_semantic_html(
    html_text: str,
    *,
    registered_assets: Iterable[str] | Mapping[str, str] = (),
    asset_hashes: Mapping[str, str] | None = None,
) -> SemanticDocument:
    """Parse a validated semantic HTML document and project readable text."""

    normalized = _nfc(html_text)
    report = validate_semantic_html(
        normalized,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )
    report.raise_for_errors()
    parser = _SemanticParser(ValidationReport(), registered_assets)
    parser.feed(normalized)
    parser.close()
    canonical_document = _canonical_from_parser(parser)
    canonical_parser = _SemanticParser(ValidationReport(), registered_assets)
    canonical_parser.feed(canonical_document)
    canonical_parser.close()
    canonical_text, elements = _projection(canonical_parser.root)
    html_node = _element_children(parser.root, "html")[0]
    title = _node_text(_element_children(_element_children(html_node, "head")[0], "title")[0])
    portable_metadata = _read_parser_metadata(parser)
    return SemanticDocument(
        canonical_document=canonical_document,
        canonical_text=canonical_text,
        document_sha256=hashlib.sha256(canonical_document.encode("utf-8")).hexdigest(),
        text_sha256=hashlib.sha256(canonical_text.encode("utf-8")).hexdigest(),
        elements=elements,
        metadata={
            "title": title,
            "lang": html_node.attrs["lang"],
            **portable_metadata,
        },
    )


def project_canonical_text(
    html_text: str,
    *,
    registered_assets: Iterable[str] | Mapping[str, str] = (),
    asset_hashes: Mapping[str, str] | None = None,
) -> SemanticDocument:
    """Validate a canonical document and return its deterministic projection."""

    return parse_semantic_html(
        html_text,
        registered_assets=registered_assets,
        asset_hashes=asset_hashes,
    )


def _slug(text: str) -> str:
    value = _SLUG_RE.sub("-", _nfc(text).lower()).strip("-")
    return value[:64] or "section"


def _stable_block_id(kind: str, ordinal: int, text: str) -> str:
    digest = hashlib.sha256(
        f"{SEMANTIC_HTML_VERSION}\0{kind}\0{ordinal}\0{_nfc(text)}".encode("utf-8")
    ).hexdigest()[:12]
    return f"{kind}-{digest}"


_INLINE_RE = re.compile(
    r"(\[[^\]\n]+\]\([^)]+\)|`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|"
    r"\*[^*\n]+\*|_[^_\n]+_)"
)


def _inline_nodes(value: str) -> tuple[HtmlNode | str, ...]:
    normalized = _nfc(value)
    result: list[HtmlNode | str] = []
    cursor = 0
    for match in _INLINE_RE.finditer(normalized):
        if match.start() > cursor:
            result.append(text_node(normalized[cursor : match.start()]))
        token = match.group(0)
        link = _MARKDOWN_LINK_RE.fullmatch(token)
        if link:
            label, target = link.groups()
            if not is_safe_url(target, attribute="href"):
                report = ValidationReport()
                report.add(
                    "SEMANTIC_HTML_URL_UNSAFE",
                    entity_kind="semantic_html",
                    path="markdown.link.href",
                    value=target,
                    rule_id=f"{SEMANTIC_HTML_VERSION}.url",
                    message="Markdown link target is unsafe.",
                )
                report.raise_for_errors()
            result.append(HtmlNode("a", {"href": target}, (text_node(label),)))
        elif token.startswith("`"):
            result.append(HtmlNode("code", {}, (text_node(token[1:-1]),)))
        elif token.startswith(("**", "__")):
            result.append(HtmlNode("strong", {}, (text_node(token[2:-2]),)))
        else:
            result.append(HtmlNode("em", {}, (text_node(token[1:-1]),)))
        cursor = match.end()
    if cursor < len(normalized):
        result.append(text_node(normalized[cursor:]))
    return tuple(result)


def _table_cells(line: str) -> list[str]:
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    return [cell.strip() for cell in value.split("|")]


def normalize_plain_text(
    text: str,
    *,
    title: str,
    metadata: Mapping[str, Any] | None = None,
    lang: str = "en",
) -> SemanticDocument:
    """Convert plain text to byte-stable canonical semantic HTML."""

    normalized = _nfc(text).strip()
    paragraphs = [
        _SPACE_RE.sub(" ", chunk).strip()
        for chunk in re.split(r"\n[ \t]*\n+", normalized)
        if chunk.strip()
    ]
    blocks = tuple(
        HtmlNode(
            "p",
            {"id": _stable_block_id("p", index, paragraph)},
            (text_node(paragraph),),
        )
        for index, paragraph in enumerate(paragraphs, start=1)
    )
    return build_semantic_document(
        title,
        blocks,
        lang=lang,
        metadata=metadata,
    )


def normalize_markdown(
    markdown_text: str,
    *,
    title: str,
    metadata: Mapping[str, Any] | None = None,
    lang: str = "en",
) -> SemanticDocument:
    """Convert a deterministic, bounded Markdown subset to semantic HTML."""

    lines = _nfc(markdown_text).split("\n")
    flat: list[tuple[int | None, HtmlNode]] = []
    headings: dict[str, int] = {}
    paragraph: list[str] = []

    def append(node: HtmlNode) -> None:
        flat.append((None, node))

    def flush_paragraph() -> None:
        if paragraph:
            value = " ".join(part.strip() for part in paragraph).strip()
            paragraph.clear()
            if value:
                append(HtmlNode("p", {}, _inline_nodes(value)))

    index = 0
    while index < len(lines):
        line = lines[index]
        heading = _HEADING_RE.match(line)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            value = heading.group(2).strip()
            base = _slug(value)
            headings[base] = headings.get(base, 0) + 1
            element_id = (
                base if headings[base] == 1 else f"{base}-{headings[base]}"
            )
            flat.append(
                (
                    level,
                    HtmlNode(
                        f"h{level}",
                        {"id": element_id},
                        _inline_nodes(value),
                    ),
                )
            )
            index += 1
            continue
        if line.strip().startswith("```"):
            flush_paragraph()
            fence = line.strip()
            language = fence[3:].strip()
            code_lines: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            code_attrs = {"lang": language} if language else {}
            append(
                HtmlNode(
                    "pre",
                    {},
                    (
                        HtmlNode(
                            "code",
                            code_attrs,
                            (text_node("\n".join(code_lines)),),
                        ),
                    ),
                )
            )
            continue
        if (
            "|" in line
            and index + 1 < len(lines)
            and _TABLE_DIVIDER_RE.fullmatch(lines[index + 1])
        ):
            flush_paragraph()
            headers = _table_cells(line)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append(_table_cells(lines[index]))
                index += 1
            header_row = HtmlNode(
                "tr",
                {},
                tuple(
                    HtmlNode("th", {"scope": "col"}, _inline_nodes(cell))
                    for cell in headers
                ),
            )
            body_rows = tuple(
                HtmlNode(
                    "tr",
                    {},
                    tuple(HtmlNode("td", {}, _inline_nodes(cell)) for cell in row),
                )
                for row in rows
            )
            append(
                HtmlNode(
                    "table",
                    {},
                    (
                        HtmlNode("thead", {}, (header_row,)),
                        HtmlNode("tbody", {}, body_rows),
                    ),
                )
            )
            continue
        bullet = _BULLET_RE.match(line)
        ordered = _ORDERED_RE.match(line)
        if bullet or ordered:
            flush_paragraph()
            list_tag = "ol" if ordered else "ul"
            start_value = ordered.group(1) if ordered else ""
            items: list[HtmlNode] = []
            while index < len(lines):
                match = (
                    _ORDERED_RE.match(lines[index])
                    if list_tag == "ol"
                    else _BULLET_RE.match(lines[index])
                )
                if not match:
                    break
                value = match.group(2 if list_tag == "ol" else 1).strip()
                items.append(HtmlNode("li", {}, _inline_nodes(value)))
                index += 1
            attrs = {"start": start_value} if list_tag == "ol" and start_value != "1" else {}
            append(HtmlNode(list_tag, attrs, tuple(items)))
            continue
        if line.lstrip().startswith(">"):
            flush_paragraph()
            quote_lines: list[str] = []
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                quote_lines.append(lines[index].lstrip()[1:].lstrip())
                index += 1
            quote = " ".join(quote_lines).strip()
            append(
                HtmlNode(
                    "blockquote",
                    {},
                    (HtmlNode("p", {}, _inline_nodes(quote)),),
                )
            )
            continue
        if not line.strip():
            flush_paragraph()
        else:
            paragraph.append(line)
        index += 1
    flush_paragraph()

    root: list[HtmlNode] = []
    stack: list[tuple[int, str, list[HtmlNode]]] = []

    def close_section() -> None:
        level, section_id, children = stack.pop()
        del level
        section = HtmlNode("section", {"id": section_id}, tuple(children))
        if stack:
            stack[-1][2].append(section)
        else:
            root.append(section)

    for level, node in flat:
        if level is not None:
            while stack and stack[-1][0] >= level:
                close_section()
            stack.append((level, f"section-{node.attrs['id']}", [node]))
        elif stack:
            stack[-1][2].append(node)
        else:
            root.append(node)
    while stack:
        close_section()
    return build_semantic_document(
        title,
        tuple(root),
        lang=lang,
        metadata=metadata,
    )


def resolve_evidence(
    document: SemanticDocument,
    global_start: int,
    global_end: int,
) -> EvidenceLocator:
    """Resolve one exact canonical-text range to a browser-addressable element."""

    if (
        isinstance(global_start, bool)
        or isinstance(global_end, bool)
        or not isinstance(global_start, int)
        or not isinstance(global_end, int)
        or global_start < 0
        or global_end <= global_start
        or global_end > len(document.canonical_text)
    ):
        report = ValidationReport()
        report.add(
            "EVIDENCE_RANGE_INVALID",
            entity_kind="evidence_locator",
            path="canonical_text",
            value={"start": global_start, "end": global_end},
            rule_id=f"{SEMANTIC_HTML_VERSION}.evidence_range",
            message="Evidence range is outside canonical text.",
        )
        report.raise_for_errors()
    segments: list[EvidenceSegment] = []
    for element in document.elements:
        overlap_start = max(global_start, element.global_start)
        overlap_end = min(global_end, element.global_end)
        if (
            element.element_id
            and overlap_start < overlap_end
        ):
            segments.append(
                EvidenceSegment(
                    element_id=element.element_id,
                    dom_path=element.dom_path,
                    local_start=overlap_start - element.global_start,
                    local_end=overlap_end - element.global_start,
                    global_start=overlap_start,
                    global_end=overlap_end,
                )
            )
    if segments:
        first = segments[0]
        last = segments[-1]
        return EvidenceLocator(
            element_id=first.element_id,
            dom_path=first.dom_path,
            local_start=first.local_start,
            local_end=(
                first.local_end if len(segments) == 1 else last.local_end
            ),
            global_start=global_start,
            global_end=global_end,
            exact_excerpt=document.canonical_text[global_start:global_end],
            segments=tuple(segments),
            end_element_id=last.element_id,
            end_dom_path=last.dom_path,
        )
    report = ValidationReport()
    report.add(
        "EVIDENCE_RANGE_INVALID",
        entity_kind="evidence_locator",
        path="canonical_text",
        value={"start": global_start, "end": global_end},
        rule_id=f"{SEMANTIC_HTML_VERSION}.evidence_element",
        message="Evidence range does not fit one addressable semantic element.",
    )
    report.raise_for_errors()
    raise AssertionError("unreachable")


__all__ = [
    "ALLOWED_TAGS",
    "EvidenceSegment",
    "EvidenceLocator",
    "HtmlNode",
    "REQUIRED_ID_TAGS",
    "SEMANTIC_HTML_VERSION",
    "SemanticDocument",
    "TAG_ALLOWED_ATTRIBUTES",
    "TextElement",
    "build_semantic_document",
    "is_safe_url",
    "normalize_markdown",
    "normalize_plain_text",
    "parse_semantic_html",
    "project_canonical_text",
    "read_metadata",
    "resolve_evidence",
    "serialize_semantic_html",
    "text_node",
    "validate_semantic_html",
]
