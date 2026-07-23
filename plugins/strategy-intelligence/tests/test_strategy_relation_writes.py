from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from semantic_html import HtmlNode, build_semantic_document  # noqa: E402
from strategy_library import (  # noqa: E402
    add_knowledge_object,
    add_relationship,
    connect,
    ingest_source,
    list_anchors,
)
from strategy_relation_semantics import OBJECT_RELATIONSHIP_TYPES  # noqa: E402
from strategy_validation import StrategyValidationError  # noqa: E402


class ObjectRelationWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.library = Path(self.temporary.name) / "library"
        document = build_semantic_document(
            "Relation evidence",
            (
                HtmlNode("h1", {}, ("Evidence",)),
                HtmlNode("p", {}, ("Exact evidence for every relation.",)),
            ),
        )
        ingested = ingest_source(
            self.library, document=document, title="Relation evidence"
        )
        self.anchor = list_anchors(
            self.library, revision_id=ingested["revision_id"], limit=1
        )[0]
        self.objects = [
            add_knowledge_object(
                self.library,
                {
                    "object_type": "principle",
                    "canonical_key": f"object-{index}",
                    "claim_type": "statement",
                    "title": f"Object {index}",
                    "principle": f"Principle {index}.",
                    "confidence": 0.9,
                    "evidence": [self.evidence()],
                },
            )
            for index in range(2)
        ]

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def evidence(self) -> dict[str, object]:
        return {
            "anchor_id": self.anchor["anchor_id"],
            "evidence_role": "support",
            "exact_excerpt": self.anchor["exact_text"],
            "confidence": 1.0,
        }

    def payload(self, relation: str) -> dict[str, object]:
        return {
            "source_object_id": self.objects[0]["object_id"],
            "target_object_id": self.objects[1]["object_id"],
            "relationship_type": relation,
            "claim_type": "statement",
            "summary": f"Validated {relation}.",
            "confidence": 0.8,
            "evidence": [self.evidence()],
        }

    def test_every_registry_object_relation_writes(self) -> None:
        for relation in sorted(OBJECT_RELATIONSHIP_TYPES):
            with self.subTest(relation=relation):
                result = add_relationship(self.library, self.payload(relation))
                self.assertEqual(result["relationship_type"], relation)
        with connect(self.library) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM object_relationships"
                ).fetchone()[0],
                len(OBJECT_RELATIONSHIP_TYPES),
            )

    def test_symmetric_reverse_is_accepted_and_directional_reverse_is_rejected(
        self,
    ) -> None:
        symmetric = self.payload("related_to")
        symmetric["direction"] = "reverse"
        add_relationship(self.library, symmetric)

        directional = self.payload("example_of")
        directional["direction"] = "reverse"
        with self.assertRaises(StrategyValidationError) as caught:
            add_relationship(self.library, directional)
        self.assertIn(
            "RELATION_DIRECTION_INVALID",
            {issue.code for issue in caught.exception.report.issues},
        )

    def test_symmetric_inverse_write_is_canonicalized_and_deduplicated(
        self,
    ) -> None:
        payload = self.payload("related_to")
        first = add_relationship(self.library, payload)
        inverse = dict(payload)
        inverse["source_object_id"] = self.objects[1]["object_id"]
        inverse["target_object_id"] = self.objects[0]["object_id"]
        inverse["direction"] = "reverse"
        second = add_relationship(self.library, inverse)
        self.assertEqual(first["relationship_id"], second["relationship_id"])
        with connect(self.library) as connection:
            self.assertEqual(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM object_relationships
                    WHERE relationship_type = 'related_to'
                    """
                ).fetchone()[0],
                1,
            )

    def test_independent_relation_violations_accumulate_without_mutation(
        self,
    ) -> None:
        version_id = self.objects[0]["version"]["version_id"]
        with connect(self.library) as connection:
            connection.execute(
                "UPDATE object_versions SET retired_at = ? WHERE version_id = ?",
                ("2026-01-01T00:00:00Z", version_id),
            )
        payload = {
            "source_object_id": self.objects[0]["object_id"],
            "target_object_id": self.objects[0]["object_id"],
            "relationship_type": "example_of",
            "claim_type": "invented",
            "summary": "Invalid relation.",
            "confidence": 0.8,
            "evidence": [],
            "direction": "reverse",
        }
        with self.assertRaises(StrategyValidationError) as caught:
            add_relationship(self.library, payload)
        self.assertEqual(
            {
                "RELATION_CLAIM_TYPE_INVALID",
                "RELATION_DIRECTION_INVALID",
                "RELATION_EVIDENCE_REQUIRED",
                "RELATION_RETIRED_ENDPOINT",
                "RELATION_SELF_LINK_FORBIDDEN",
            },
            {issue.code for issue in caught.exception.report.issues},
        )
        with connect(self.library) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM object_relationships"
                ).fetchone()[0],
                0,
            )


if __name__ == "__main__":
    unittest.main()
