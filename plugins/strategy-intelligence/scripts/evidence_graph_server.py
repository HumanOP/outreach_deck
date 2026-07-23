"""Loopback-only HTTP server for the Strategy Intelligence Evidence Graph."""

from __future__ import annotations

import json
import ipaddress
import mimetypes
import re
import sqlite3
import threading
import webbrowser
from collections import OrderedDict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, quote, unquote, urlsplit

from evidence_graph import (
    CONTRACT_VERSION,
    EvidenceGraphError,
    EvidenceGraphNotFound,
    compare_nodes,
    focus_projection,
    hybrid_query_projection,
    node_inspector,
    object_focus,
    query_preview,
    resolve_source_resource,
    retrieval_focus,
    source_concepts,
    source_coverage,
    source_evidence,
    source_overview,
    thinker_timeline,
)


MAX_REQUEST_BODY = 64 * 1024
MAX_EPHEMERAL_TRACES = 32
LOOPBACK_HOST = "127.0.0.1"
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/styles.css": "styles.css",
    "/app.js": "app.js",
    "/renderers.js": "renderers.js",
}
NODE_ROUTE = re.compile(r"^/api/node/([^/]+)$")
NEIGHBOR_ROUTE = re.compile(r"^/api/neighbors/([^/]+)$")
SOURCE_ROUTE = re.compile(r"^/api/source/([^/]+)/coverage$")
THINKER_ROUTE = re.compile(r"^/api/thinker/([^/]+)/timeline$")
RETRIEVAL_ROUTE = re.compile(r"^/api/retrieval/([^/]+)$")
SOURCE_DOCUMENT_ROUTE = re.compile(r"^/source/([^/]+)/$")
SOURCE_DOCUMENT_REDIRECT = re.compile(r"^/source/([^/]+)$")
SOURCE_ASSET_ROUTE = re.compile(r"^/source/([^/]+)/(.+)$")
LOOPBACK_AUTHORITY = re.compile(
    r"^(?:(localhost|127\.0\.0\.1)(?::([0-9]{1,5}))?"
    r"|\[::1\](?::([0-9]{1,5}))?)$",
    re.IGNORECASE,
)


class EvidenceGraphHTTPServer(ThreadingHTTPServer):
    """Threaded server carrying immutable runtime configuration."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        library_root: str | Path,
        *,
        port: int = 0,
        static_root: str | Path | None = None,
    ) -> None:
        self.library_root = Path(library_root).expanduser().resolve()
        self.static_root = (
            Path(static_root).expanduser().resolve()
            if static_root is not None
            else Path(__file__).resolve().parents[1] / "ui" / "evidence-graph"
        )
        self.ephemeral_traces: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.trace_lock = threading.Lock()
        super().__init__((LOOPBACK_HOST, port), EvidenceGraphRequestHandler)

    def remember_trace(self, run_id: str, trace: Mapping[str, Any]) -> None:
        with self.trace_lock:
            self.ephemeral_traces[run_id] = dict(trace)
            self.ephemeral_traces.move_to_end(run_id)
            while len(self.ephemeral_traces) > MAX_EPHEMERAL_TRACES:
                self.ephemeral_traces.popitem(last=False)

    def trace(self, run_id: str) -> dict[str, Any] | None:
        with self.trace_lock:
            trace = self.ephemeral_traces.get(run_id)
            if trace is not None:
                self.ephemeral_traces.move_to_end(run_id)
                return dict(trace)
            return None


class EvidenceGraphRequestHandler(BaseHTTPRequestHandler):
    """Strict same-origin handler with an explicit API and asset allowlist."""

    server: EvidenceGraphHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _security_headers(self, *, api: bool, source: bool = False) -> None:
        active_source = "'none'" if source else "'self'"
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; "
            f"script-src {active_source}; "
            f"style-src {active_source}; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        self.send_header("Cache-Control", "no-store" if api else "no-cache")

    def _allowed_host(self) -> bool:
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            return False
        authority = hosts[0].strip()
        try:
            peer_is_loopback = ipaddress.ip_address(
                self.client_address[0]
            ).is_loopback
        except ValueError:
            peer_is_loopback = False
        match = LOOPBACK_AUTHORITY.fullmatch(authority)
        if not peer_is_loopback or match is None:
            return False
        port = match.group(2) or match.group(3)
        return port is None or 1 <= int(port) <= 65535

    def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
        body = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers(api=True)
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send_json(
            status,
            {
                "contract_version": CONTRACT_VERSION,
                "error": {"status": status, "message": message},
            },
        )

    def _serve_static(self, request_path: str) -> bool:
        relative = STATIC_FILES.get(request_path)
        if relative is None:
            return False
        path = (self.server.static_root / relative).resolve()
        if self.server.static_root not in path.parents or not path.is_file():
            self._error(HTTPStatus.NOT_FOUND, "static asset not found")
            return True
        body = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers(api=False)
        self.end_headers()
        self.wfile.write(body)
        return True

    def _serve_source(self, request_path: str) -> bool:
        asset_path: str | None = None
        if match := SOURCE_DOCUMENT_REDIRECT.fullmatch(request_path):
            revision_id = unquote(match.group(1))
            try:
                resolve_source_resource(self.server.library_root, revision_id)
            except EvidenceGraphNotFound as exc:
                self._error(HTTPStatus.NOT_FOUND, str(exc))
                return True
            except EvidenceGraphError as exc:
                self._error(HTTPStatus.BAD_REQUEST, str(exc))
                return True
            self.send_response(HTTPStatus.PERMANENT_REDIRECT)
            self.send_header(
                "Location", f"/source/{quote(revision_id, safe='')}/"
            )
            self.send_header("Content-Length", "0")
            self._security_headers(api=False, source=True)
            self.end_headers()
            return True
        if match := SOURCE_DOCUMENT_ROUTE.fullmatch(request_path):
            revision_id = unquote(match.group(1))
        elif match := SOURCE_ASSET_ROUTE.fullmatch(request_path):
            revision_id = unquote(match.group(1))
            asset_path = unquote(match.group(2))
        else:
            return False
        try:
            resource = resolve_source_resource(
                self.server.library_root, revision_id, asset_path
            )
        except EvidenceGraphNotFound as exc:
            self._error(HTTPStatus.NOT_FOUND, str(exc))
            return True
        except EvidenceGraphError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return True
        body = resource["body"]
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", resource["media_type"])
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", f'"sha256:{resource["sha256"]}"')
        self._security_headers(api=False, source=True)
        self.end_headers()
        self.wfile.write(body)
        return True

    @staticmethod
    def _one(query: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
        values = query.get(key)
        return values[-1] if values else default

    def do_GET(self) -> None:
        if not self._allowed_host():
            self._error(HTTPStatus.BAD_REQUEST, "invalid host")
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        if self._serve_static(path):
            return
        if self._serve_source(path):
            return
        query = parse_qs(parsed.query, keep_blank_values=False)
        try:
            if path == "/api/focus":
                kind = self._one(query, "kind", "library") or "library"
                identifier = self._one(query, "id")
                limit = self._one(query, "limit")
                ephemeral = (
                    self.server.trace(identifier)
                    if identifier and kind in {"retrieval", "trace"}
                    else None
                )
                payload = focus_projection(
                    self.server.library_root,
                    kind,
                    identifier,
                    limit=limit,
                    ephemeral_trace=ephemeral,
                )
            elif path == "/api/compare":
                left = self._one(query, "left")
                right = self._one(query, "right")
                if left is None or right is None:
                    raise EvidenceGraphError("compare requires left and right")
                payload = compare_nodes(self.server.library_root, left, right)
            elif match := NODE_ROUTE.fullmatch(path):
                payload = node_inspector(self.server.library_root, match.group(1))
            elif match := NEIGHBOR_ROUTE.fullmatch(path):
                payload = object_focus(
                    self.server.library_root,
                    match.group(1),
                    limit=self._one(query, "limit"),
                )
            elif match := SOURCE_ROUTE.fullmatch(path):
                view = self._one(query, "view", "structure") or "structure"
                if view == "overview":
                    payload = source_overview(
                        self.server.library_root,
                        match.group(1),
                        limit=self._one(query, "limit"),
                    )
                elif view == "concepts":
                    payload = source_concepts(
                        self.server.library_root,
                        match.group(1),
                        limit=self._one(query, "limit"),
                    )
                elif view == "evidence":
                    payload = source_evidence(
                        self.server.library_root,
                        match.group(1),
                        limit=self._one(query, "limit"),
                    )
                elif view == "structure":
                    payload = source_coverage(
                        self.server.library_root,
                        match.group(1),
                        limit=self._one(query, "limit"),
                    )
                else:
                    raise EvidenceGraphError(
                        f"unsupported source view: {view}"
                    )
            elif match := THINKER_ROUTE.fullmatch(path):
                payload = thinker_timeline(
                    self.server.library_root,
                    match.group(1),
                    limit=self._one(query, "limit"),
                )
            elif match := RETRIEVAL_ROUTE.fullmatch(path):
                run_id = match.group(1)
                payload = retrieval_focus(
                    self.server.library_root,
                    run_id,
                    limit=self._one(query, "limit"),
                    ephemeral_trace=self.server.trace(run_id),
                )
            else:
                self._error(HTTPStatus.NOT_FOUND, "route not found")
                return
        except EvidenceGraphNotFound as exc:
            self._error(HTTPStatus.NOT_FOUND, str(exc))
            return
        except EvidenceGraphError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except (OSError, sqlite3.Error):
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "local library read failed")
            return
        self._send_json(HTTPStatus.OK, payload)

    def do_POST(self) -> None:
        if not self._allowed_host():
            self._error(HTTPStatus.BAD_REQUEST, "invalid host")
            return
        path = urlsplit(self.path).path
        if path != "/api/query":
            self._error(HTTPStatus.NOT_FOUND, "route not found")
            return
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length or "0")
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "invalid content length")
            return
        if length <= 0:
            self._error(HTTPStatus.BAD_REQUEST, "request body is required")
            return
        if length > MAX_REQUEST_BODY:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body is too large")
            return
        if "application/json" not in self.headers.get("Content-Type", "").lower():
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "content type must be application/json")
            return
        try:
            request = json.loads(self.rfile.read(length).decode("utf-8"))
            run_id, trace, payload = hybrid_query_projection(
                self.server.library_root, request
            )
            self.server.remember_trace(run_id, trace)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(HTTPStatus.BAD_REQUEST, "request body must be valid JSON")
            return
        except EvidenceGraphError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._send_json(HTTPStatus.OK, payload)

    def do_PUT(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def do_PATCH(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def do_DELETE(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def do_HEAD(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def do_OPTIONS(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def do_TRACE(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def do_CONNECT(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")


def create_server(
    library_root: str | Path,
    *,
    port: int = 0,
    static_root: str | Path | None = None,
) -> EvidenceGraphHTTPServer:
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise EvidenceGraphError("port must be an integer between 0 and 65535")
    return EvidenceGraphHTTPServer(
        library_root,
        port=port,
        static_root=static_root,
    )


def serve(
    library_root: str | Path,
    *,
    port: int = 0,
    open_browser: bool = True,
) -> None:
    """Serve until interrupted; intended as the strategy_cli observe hook."""

    server = create_server(library_root, port=port)
    url = f"http://{LOOPBACK_HOST}:{server.server_port}/"
    print(
        json.dumps(
            {
                "status": "serving",
                "url": url,
                "library_root": str(server.library_root),
                "read_only": True,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
