from __future__ import annotations

import importlib.util
import io
import socket
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = PLUGIN_ROOT / "tests"
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from strategy_query_router import route_strategy_query  # noqa: E402


OBJECT_ID = "obj_" + "a" * 20


def _load_runner():
    path = TEST_ROOT / "run_regression.py"
    spec = importlib.util.spec_from_file_location("_runner_for_tests", path)
    if spec is None or spec.loader is None:
        raise AssertionError("regression runner cannot be imported")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ZeroModelNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.runner = _load_runner()

    def test_explicit_and_lexical_routes_make_zero_classifier_calls(self) -> None:
        def forbidden_classifier(_payload):
            raise AssertionError("classifier must not be called")

        explicit = route_strategy_query(
            {"intent": "lookup_definition", "object_ids": [OBJECT_ID]},
            classifier=forbidden_classifier,
        )
        lexical = route_strategy_query(
            {
                "text": "Define this concept.",
                "object_ids": [OBJECT_ID],
            },
            classifier=forbidden_classifier,
        )
        for result in (explicit, lexical):
            self.assertEqual(result["status"], "planned")
            self.assertEqual(result["classifier_calls"], 0)

    def test_classifier_is_single_call_and_cannot_inject_a_plan(self) -> None:
        calls = []

        def classifier(payload):
            calls.append(payload)
            return {
                "intents": ["relationship_path"],
                "confidence": 1.0,
                "operations": [{"op": "expand_path"}],
                "node_ids": ["invented"],
            }

        result = route_strategy_query(
            {
                "text": "Tell me useful things.",
                "object_ids": [OBJECT_ID],
            },
            classifier=classifier,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["classifier_calls"], 1)
        self.assertEqual(result["status"], "abstained")
        self.assertIsNone(result["plan"])

    def test_offline_guard_rejects_external_network_and_model_commands(self) -> None:
        with self.runner.offline_guard():
            with self.assertRaisesRegex(
                AssertionError, "external network disabled"
            ):
                socket.create_connection(("203.0.113.1", 443))
            with self.assertRaisesRegex(
                AssertionError, "external DNS disabled"
            ):
                socket.getaddrinfo("example.com", 443)
            with self.assertRaisesRegex(
                AssertionError, "forbidden external command"
            ):
                subprocess.run(
                    ["openai", "responses", "create"],
                    check=False,
                )

    def test_offline_guard_allows_loopback_address_class(self) -> None:
        self.assertTrue(self.runner._address_is_local(("127.0.0.1", 1)))
        self.assertTrue(self.runner._address_is_local(("::1", 1, 0, 0)))
        self.assertTrue(self.runner._address_is_local("/tmp/local.sock"))
        self.assertFalse(self.runner._address_is_local(("192.0.2.1", 1)))

    def test_tier_zero_runner_is_one_terse_line(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            status = self.runner.run_tier(0)
        lines = output.getvalue().splitlines()
        self.assertEqual(status, 0)
        self.assertEqual(len(lines), 1)
        self.assertRegex(
            lines[0],
            r"^tier=0 tests=\d+ elapsed=\d+\.\d{3}s skips=\d+$",
        )
        self.assertLessEqual(len(output.getvalue().encode("utf-8")), 128)

    def test_failure_payload_is_bounded_to_one_test_and_trace_tail(self) -> None:
        class FailingCase(unittest.TestCase):
            def runTest(self) -> None:
                self.fail("minimal fixture state")

        result = unittest.TestResult()
        FailingCase().run(result)
        payload = self.runner._minimal_failure(result)
        self.assertIn("failure=", payload)
        self.assertIn("minimal fixture state", payload)
        self.assertLessEqual(len(payload.splitlines()), 9)


if __name__ == "__main__":
    unittest.main()
