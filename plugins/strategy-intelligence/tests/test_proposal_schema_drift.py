from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from generate_proposal_schemas import (  # noqa: E402
    SCHEMA_DIR,
    expected_schema_files,
    schema_drift,
    write_schemas,
)


class ProposalSchemaDriftTests(unittest.TestCase):
    def test_checked_in_schemas_match_canonical_contracts(self) -> None:
        self.assertEqual(schema_drift(), [])

    def test_generated_schema_text_is_byte_stable_and_json_valid(self) -> None:
        first = expected_schema_files()
        second = expected_schema_files()
        self.assertEqual(first, second)
        for filename, content in first.items():
            with self.subTest(filename=filename):
                self.assertTrue(content.endswith("\n"))
                self.assertEqual(
                    json.dumps(
                        json.loads(content),
                        sort_keys=True,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    + "\n",
                    content,
                )

    def test_drift_reports_missing_changed_and_unexpected_files(self) -> None:
        expected = expected_schema_files()
        names = sorted(expected)
        with tempfile.TemporaryDirectory() as raw_directory:
            directory = Path(raw_directory)
            write_schemas(directory)
            (directory / names[0]).unlink()
            (directory / names[1]).write_text("{}\n", encoding="utf-8")
            (directory / "legacy.schema.json").write_text("{}\n", encoding="utf-8")
            self.assertEqual(
                schema_drift(directory),
                [
                    "unexpected:legacy.schema.json",
                    f"missing:{names[0]}",
                    f"changed:{names[1]}",
                ],
            )

    def test_schema_directory_is_the_checked_in_proposal_folder(self) -> None:
        self.assertEqual(SCHEMA_DIR, PLUGIN_ROOT / "schemas" / "proposals")


if __name__ == "__main__":
    unittest.main()
