from __future__ import annotations

import http.client
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
TESTS = PLUGIN_ROOT / "tests"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS))

from evidence_graph_server import MAX_REQUEST_BODY, create_server  # noqa: E402
from test_evidence_graph_read_model import build_fixture  # noqa: E402


class EvidenceGraphServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "library"
        self.db_path = build_fixture(self.root)
        self.server = create_server(self.root, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary.cleanup()

    def get_json(self, path: str) -> tuple[int, dict, object]:
        response = urlopen(f"{self.base}{path}", timeout=3)
        return response.status, json.load(response), response.headers

    def test_loopback_static_workspace_and_security_headers(self) -> None:
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        response = urlopen(f"{self.base}/", timeout=3)
        html = response.read().decode("utf-8")
        self.assertIn("Evidence Graph", html)
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))

    def test_all_observer_focus_routes_return_contract(self) -> None:
        routes = (
            "/api/focus?kind=library",
            "/api/source/rev_mixed/coverage",
            "/api/focus?kind=object&id=obj_focus",
            "/api/neighbors/obj_focus",
            "/api/thinker/thk_ada/timeline",
            "/api/retrieval/ret_saved",
            "/api/node/obj_focus",
            "/api/compare?left=pos_early&right=pos_recent",
        )
        for route in routes:
            with self.subTest(route=route):
                status, payload, headers = self.get_json(route)
                self.assertEqual(status, 200)
                self.assertEqual(payload["contract_version"], "evidence-graph/1")
                self.assertEqual(headers["Cache-Control"], "no-store")

    def test_query_trace_is_ephemeral_and_does_not_change_database(self) -> None:
        before = self.db_path.read_bytes()
        request = Request(
            f"{self.base}/api/query",
            data=json.dumps({"query": "binding constraint", "limit": 2}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        response = urlopen(request, timeout=3)
        payload = json.load(response)
        run_id = payload["focus"]["id"]
        self.assertEqual(self.db_path.read_bytes(), before)
        status, replay, _ = self.get_json(f"/api/retrieval/{run_id}")
        self.assertEqual(status, 200)
        self.assertEqual(replay["focus"]["id"], run_id)
        self.assertTrue(replay["metrics"]["trace"]["run"]["ephemeral"])

        graph_request = Request(
            f"{self.base}/api/query",
            data=json.dumps(
                {
                    "query": "derived path",
                    "limit": 2,
                    "graph_result": {
                        "contract_version": "5.0",
                        "status": "partial",
                        "ontology_release_id": None,
                        "operation_results": [
                            {
                                "operation_id": "path",
                                "operation": "expand_path",
                                "item_count": 1,
                                "truncated": True,
                                "items": [
                                    {
                                        "result_kind": "derived",
                                        "source_id": "ver_focus",
                                        "target_id": "ver_other",
                                        "rule_id": "derive.test",
                                        "evidence_path": {
                                            "edges": [
                                                {
                                                    "traversal_direction": "forward"
                                                }
                                            ],
                                            "evidence": [],
                                            "truncated": True,
                                        },
                                    }
                                ],
                            }
                        ],
                        "final_result": [],
                        "budgets": {},
                        "diagnostics": [],
                        "abstention": None,
                    },
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        graph_payload = json.load(urlopen(graph_request, timeout=3))
        graph = graph_payload["metrics"]["graph_query"]
        self.assertTrue(graph["truncated"])
        self.assertEqual(
            graph["operations"][0]["items"][0]["direction"], "forward"
        )
        self.assertTrue(graph["operations"][0]["items"][0]["derived"])

    def test_source_document_and_registered_asset_are_served_by_revision(self) -> None:
        response = urlopen(f"{self.base}/source/rev_mixed/#s1", timeout=3)
        body = response.read()
        with sqlite3.connect(self.db_path) as connection:
            expected = connection.execute(
                """
                SELECT canonical_document FROM source_revisions
                WHERE revision_id = 'rev_mixed'
                """
            ).fetchone()[0].encode("utf-8")
        self.assertEqual(body, expected)
        self.assertEqual(response.headers.get_content_type(), "text/html")
        self.assertIn(
            "script-src 'none'", response.headers["Content-Security-Policy"]
        )

        image_match = re.search(rb'<img[^>]+src="([^"]+)"', body)
        self.assertIsNotNone(image_match)
        image_href = image_match.group(1).decode("utf-8")
        asset_url = urljoin(response.geturl(), image_href)
        self.assertEqual(
            asset_url,
            f"{self.base}/source/rev_mixed/assets/figure.png",
        )
        asset = urlopen(asset_url, timeout=3)
        self.assertEqual(asset.read(), b"\x89PNG\r\n\x1a\nfixture")
        self.assertEqual(asset.headers.get_content_type(), "image/png")

    def test_source_routes_reject_unknown_traversal_and_executable_content(self) -> None:
        for path, expected in (
            ("/source/rev_mixed/assets/missing.png", 404),
            ("/source/rev_mixed/%2e%2e/rev_mixed.html", 400),
        ):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as caught:
                    urlopen(f"{self.base}{path}", timeout=3)
                self.assertEqual(caught.exception.code, expected)

        script = b"alert(1)"
        script_path = self.root / "sources/src_mixed/assets/payload.js"
        script_path.write_bytes(script)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO source_revision_assets(
                    source_revision_id, relative_path, sha256, media_type, byte_size
                ) VALUES (
                    'rev_mixed', 'assets/payload.js', ?,
                    'application/javascript', ?
                )
                """,
                (hashlib.sha256(script).hexdigest(), len(script)),
            )
            unsafe = (
                '<!doctype html><html><body><script src="https://bad.invalid/x.js">'
                "</script></body></html>"
            ).encode("utf-8")
            path = self.root / "sources/src_new/rev_new.html"
            path.write_bytes(unsafe)
            connection.execute(
                """
                UPDATE source_revisions
                SET canonical_document = ?, document_sha256 = ?
                WHERE revision_id = 'rev_new'
                """,
                (unsafe.decode("utf-8"), hashlib.sha256(unsafe).hexdigest()),
            )
            connection.commit()
        for path in (
            "/source/rev_mixed/assets/payload.js",
            "/source/rev_new/",
        ):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as caught:
                    urlopen(f"{self.base}{path}", timeout=3)
                self.assertEqual(caught.exception.code, 400)

    def test_route_allowlist_body_cap_and_method_restrictions(self) -> None:
        for path, expected in (
            ("/../strategy-library.sqlite3", 404),
            ("/api/not-real", 404),
        ):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as caught:
                    urlopen(f"{self.base}{path}", timeout=3)
                self.assertEqual(caught.exception.code, expected)

        oversized = Request(
            f"{self.base}/api/query",
            data=b"x" * (MAX_REQUEST_BODY + 1),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as caught:
            urlopen(oversized, timeout=3)
        self.assertEqual(caught.exception.code, 413)

        delete = Request(f"{self.base}/api/focus", method="DELETE")
        with self.assertRaises(HTTPError) as caught:
            urlopen(delete, timeout=3)
        self.assertEqual(caught.exception.code, 405)
        for method in ("HEAD", "OPTIONS"):
            with self.subTest(method=method):
                request = Request(f"{self.base}/source/rev_mixed/", method=method)
                with self.assertRaises(HTTPError) as caught:
                    urlopen(request, timeout=3)
                self.assertEqual(caught.exception.code, 405)

    def test_invalid_host_is_rejected(self) -> None:
        for host in (
            "attacker.invalid",
            "127.0.0.1.attacker",
            "[::1].attacker",
            "localhost:evil",
            "127.0.0.1:evil",
            "localhost:0",
            "127.0.0.1:65536",
        ):
            with self.subTest(host=host):
                connection = http.client.HTTPConnection(
                    "127.0.0.1", self.server.server_port, timeout=3
                )
                connection.request("GET", "/api/focus", headers={"Host": host})
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(response.status, 400)
                self.assertEqual(payload["error"]["message"], "invalid host")

        for host in (
            "localhost",
            "127.0.0.1",
            "[::1]",
            f"localhost:{self.server.server_port}",
            f"127.0.0.1:{self.server.server_port}",
            f"[::1]:{self.server.server_port}",
        ):
            with self.subTest(host=host):
                connection = http.client.HTTPConnection(
                    "127.0.0.1", self.server.server_port, timeout=3
                )
                connection.request("GET", "/api/focus", headers={"Host": host})
                response = connection.getresponse()
                response.read()
                connection.close()
                self.assertEqual(response.status, 200)

        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=3
        )
        connection.putrequest("GET", "/api/focus", skip_host=True)
        connection.putheader("Host", "127.0.0.1")
        connection.putheader("Host", "attacker.invalid")
        connection.endheaders()
        response = connection.getresponse()
        response.read()
        connection.close()
        self.assertEqual(response.status, 400)


    def test_hybrid_query_returns_retrieval_projection_with_signal_diversity(self) -> None:
        """POST /api/query uses the hybrid pipeline and returns proper projection."""
        request = Request(
            f"{self.base}/api/query",
            data=json.dumps({"query": "Constraint first", "limit": 5}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        response = urlopen(request, timeout=5)
        payload = json.load(response)
        # Projection structure is correct
        self.assertEqual(payload["focus"]["kind"], "retrieval")
        self.assertIn("nodes", payload["projection"])
        self.assertIn("edges", payload["projection"])
        self.assertIn("rail", payload)
        self.assertIn("metrics", payload)
        # Exact title match should find the object via hybrid pipeline
        nodes = payload["projection"]["nodes"]
        self.assertGreaterEqual(len(nodes), 1)
        labels = [node["label"] for node in nodes]
        self.assertIn("Constraint first", labels)
        # Signal types should come from the hybrid pipeline, not just lexical_preview
        rail_items = payload["rail"]["items"]
        signal_types = {item["signal_type"] for item in rail_items}
        self.assertNotEqual(signal_types, {"lexical_preview"})
        self.assertIn("exact_alias", signal_types)

    def test_hybrid_query_noise_returns_fewer_than_all_objects(self) -> None:
        """A noise-only query does not return every object in the library."""
        request = Request(
            f"{self.base}/api/query",
            data=json.dumps({"query": "xyzzy plugh", "limit": 10}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        response = urlopen(request, timeout=5)
        payload = json.load(response)
        nodes = payload["projection"]["nodes"]
        # The fixture has 2 objects; noise query should not return both
        self.assertLess(len(nodes), 2)

    def test_hybrid_query_does_not_mutate_database(self) -> None:
        """The hybrid retrieval path preserves the read-only contract."""
        before = self.db_path.read_bytes()
        request = Request(
            f"{self.base}/api/query",
            data=json.dumps({"query": "Constraint first", "limit": 5}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urlopen(request, timeout=5)
        self.assertEqual(self.db_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
