#!/usr/bin/env python3
"""Generate or verify Strategy Intelligence proposal JSON Schemas."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

from strategy_contracts import build_proposal_schemas
from strategy_relation_semantics import (
    OBJECT_MAPPING_TYPES,
    OBJECT_RELATIONSHIP_TYPES,
)


SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas" / "proposals"


def canonical_schema_text(schema: Mapping[str, Any]) -> str:
    return json.dumps(
        schema,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ) + "\n"


def expected_schema_files() -> dict[str, str]:
    schemas = build_proposal_schemas(
        object_relationship_types=OBJECT_RELATIONSHIP_TYPES,
        object_mapping_types=OBJECT_MAPPING_TYPES,
    )
    return {
        filename: canonical_schema_text(schema)
        for filename, schema in sorted(schemas.items())
    }


def schema_drift(schema_dir: Path = SCHEMA_DIR) -> list[str]:
    expected = expected_schema_files()
    actual_names = {
        path.name for path in schema_dir.glob("*.schema.json") if path.is_file()
    }
    issues: list[str] = []
    for extra in sorted(actual_names - set(expected)):
        issues.append(f"unexpected:{extra}")
    for filename, content in expected.items():
        path = schema_dir / filename
        if not path.is_file():
            issues.append(f"missing:{filename}")
        elif path.read_text(encoding="utf-8") != content:
            issues.append(f"changed:{filename}")
    return issues


def write_schemas(schema_dir: Path = SCHEMA_DIR) -> None:
    schema_dir.mkdir(parents=True, exist_ok=True)
    expected = expected_schema_files()
    for path in schema_dir.glob("*.schema.json"):
        if path.name not in expected:
            path.unlink()
    for filename, content in expected.items():
        (schema_dir / filename).write_text(content, encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail when checked-in schemas differ from the canonical contract.",
    )
    parser.add_argument(
        "--schema-dir",
        type=Path,
        default=SCHEMA_DIR,
        help="Schema directory (defaults to the plugin proposal schema folder).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        drift = schema_drift(args.schema_dir)
        if drift:
            for item in drift:
                print(item)
            return 1
        return 0
    write_schemas(args.schema_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
