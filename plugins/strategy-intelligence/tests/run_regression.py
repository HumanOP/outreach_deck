#!/usr/bin/env python3
"""Run deterministic regression tiers with terse, reproducible output."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import os
import socket
import subprocess
import sys
import time
import traceback
import unittest
from pathlib import Path
from typing import Any, Iterable


TEST_ROOT = Path(__file__).resolve().parent
STRATEGY_ROOT = TEST_ROOT.parent
REPO_ROOT = STRATEGY_ROOT.parents[1]
COMPANY_TEST_ROOT = (
    REPO_ROOT / "plugins" / "company-outreach-studio" / "tests"
)
REPO_TEST_ROOT = REPO_ROOT / "tests"

TIER_ZERO = (
    TEST_ROOT / "test_proposal_schema_drift.py",
    TEST_ROOT / "test_strategy_contracts.py",
    TEST_ROOT / "test_strategy_relation_semantics.py",
    TEST_ROOT / "test_plugin_structure.py",
    TEST_ROOT / "test_static_gates.py",
)
TIER_ONE = (
    TEST_ROOT / "test_semantic_html_security.py",
    TEST_ROOT / "test_strategy_validation.py",
    TEST_ROOT / "test_strategy_relation_derivation.py",
    TEST_ROOT / "test_strategy_graph_query.py",
    TEST_ROOT / "test_strategy_query_router.py",
    TEST_ROOT / "test_strategy_query.py",
    TEST_ROOT / "test_strategy_retrieval.py",
    TEST_ROOT / "test_generated_coverage.py",
    TEST_ROOT / "test_zero_model_network.py",
)
TIER_TWO = (
    TEST_ROOT / "test_epub_hierarchy.py",
    TEST_ROOT / "test_youtube_transcript.py",
    TEST_ROOT / "test_source_router.py",
    TEST_ROOT / "test_semantic_html_security.py",
    TEST_ROOT / "test_strategy_ingestion.py",
    TEST_ROOT / "test_strategy_proposals.py",
    TEST_ROOT / "test_strategy_validation.py",
    TEST_ROOT / "test_strategy_relation_semantics.py",
    TEST_ROOT / "test_strategy_relation_derivation.py",
    TEST_ROOT / "test_strategy_relation_writes.py",
    TEST_ROOT / "test_strategy_graph_query.py",
    TEST_ROOT / "test_strategy_query_router.py",
    TEST_ROOT / "test_strategy_query.py",
    TEST_ROOT / "test_strategy_retrieval.py",
    TEST_ROOT / "test_strategy_library.py",
    TEST_ROOT / "test_strategy_exports.py",
)

FORBIDDEN_EXECUTABLES = frozenset(
    {
        "anthropic",
        "claude",
        "codex",
        "curl",
        "gemini",
        "openai",
        "wget",
    }
)


def _test_files(root: Path) -> tuple[Path, ...]:
    return tuple(sorted(root.glob("test_*.py")))


def files_for_tier(tier: int) -> tuple[Path, ...]:
    if tier == 0:
        return TIER_ZERO
    if tier == 1:
        return TIER_ONE
    if tier == 2:
        return TIER_TWO
    if tier == 3:
        return (
            *_test_files(TEST_ROOT),
            *_test_files(COMPANY_TEST_ROOT),
            *_test_files(REPO_TEST_ROOT),
        )
    raise ValueError(f"unknown tier: {tier}")


def _loopback_host(host: Any) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="ignore")
    if not isinstance(host, str):
        return False
    normalized = host.strip("[]").lower()
    if normalized == "localhost":
        return True
    try:
        return bool(__import__("ipaddress").ip_address(normalized).is_loopback)
    except ValueError:
        return False


def _address_is_local(address: Any) -> bool:
    if isinstance(address, str):
        return True
    return (
        isinstance(address, tuple)
        and bool(address)
        and _loopback_host(address[0])
    )


def _command_executable(command: Any) -> str:
    if isinstance(command, (str, bytes)):
        raw = command.decode() if isinstance(command, bytes) else command
        return Path(raw.split()[0]).name.lower() if raw.split() else ""
    if isinstance(command, (list, tuple)) and command:
        return Path(os.fspath(command[0])).name.lower()
    return ""


@contextlib.contextmanager
def offline_guard() -> Iterable[None]:
    """Reject external sockets and common model/network command clients."""

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_create_connection = socket.create_connection
    original_getaddrinfo = socket.getaddrinfo
    original_popen = subprocess.Popen

    def guarded_connect(instance: socket.socket, address: Any) -> Any:
        if not _address_is_local(address):
            raise AssertionError(f"external network disabled: {address!r}")
        return original_connect(instance, address)

    def guarded_connect_ex(instance: socket.socket, address: Any) -> int:
        if not _address_is_local(address):
            raise AssertionError(f"external network disabled: {address!r}")
        return original_connect_ex(instance, address)

    def guarded_create_connection(
        address: Any, *args: Any, **kwargs: Any
    ) -> socket.socket:
        if not _address_is_local(address):
            raise AssertionError(f"external network disabled: {address!r}")
        return original_create_connection(address, *args, **kwargs)

    def guarded_getaddrinfo(
        host: Any, *args: Any, **kwargs: Any
    ) -> list[tuple[Any, ...]]:
        if host is not None and not _loopback_host(host):
            raise AssertionError(f"external DNS disabled: {host!r}")
        return original_getaddrinfo(host, *args, **kwargs)

    def guarded_popen(command: Any, *args: Any, **kwargs: Any) -> Any:
        executable = _command_executable(command)
        if executable in FORBIDDEN_EXECUTABLES:
            raise AssertionError(f"forbidden external command: {executable}")
        return original_popen(command, *args, **kwargs)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.create_connection = guarded_create_connection
    socket.getaddrinfo = guarded_getaddrinfo
    subprocess.Popen = guarded_popen
    try:
        yield
    finally:
        socket.socket.connect = original_connect
        socket.socket.connect_ex = original_connect_ex
        socket.create_connection = original_create_connection
        socket.getaddrinfo = original_getaddrinfo
        subprocess.Popen = original_popen


def _load_suite(paths: Iterable[Path]) -> unittest.TestSuite:
    suite = unittest.TestSuite()
    loader = unittest.defaultTestLoader
    for index, path in enumerate(paths):
        if not path.is_file():
            raise FileNotFoundError(path)
        module_name = (
            f"_regression_{index}_{path.parent.parent.name}_"
            f"{path.stem}"
        )
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load test module: {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        suite.addTests(loader.loadTestsFromModule(module))
    return suite


def _minimal_failure(result: unittest.TestResult) -> str:
    failed = [*result.failures, *result.errors]
    if not failed:
        return "failure=unknown"
    test, details = failed[0]
    lines = [line for line in details.rstrip().splitlines() if line.strip()]
    tail = lines[-8:]
    return "\n".join([f"failure={test.id()}", *tail])


def run_tier(tier: int) -> int:
    for root in (TEST_ROOT, COMPANY_TEST_ROOT, REPO_TEST_ROOT):
        sys.path.insert(0, str(root))
    os.environ["STRATEGY_TEST_OFFLINE"] = "1"
    started = time.perf_counter()
    captured = io.StringIO()
    with offline_guard(), contextlib.redirect_stdout(
        captured
    ), contextlib.redirect_stderr(captured):
        suite = _load_suite(files_for_tier(tier))
        result = unittest.TextTestRunner(
            stream=captured,
            verbosity=0,
        ).run(suite)
    elapsed = time.perf_counter() - started
    if result.wasSuccessful():
        print(
            f"tier={tier} tests={result.testsRun} "
            f"elapsed={elapsed:.3f}s skips={len(result.skipped)}"
        )
        return 0
    print(
        f"tier={tier} tests={result.testsRun} "
        f"elapsed={elapsed:.3f}s skips={len(result.skipped)}"
    )
    print(_minimal_failure(result))
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", type=int, choices=(0, 1, 2, 3), required=True)
    arguments = parser.parse_args()
    return run_tier(arguments.tier)


if __name__ == "__main__":
    raise SystemExit(main())
