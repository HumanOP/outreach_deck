from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
UI_ROOT = PLUGIN_ROOT / "ui" / "evidence-graph"


class EvidenceGraphUITests(unittest.TestCase):
    def test_offline_ui_has_exact_self_contained_assets(self) -> None:
        files = {path.name for path in UI_ROOT.iterdir() if path.is_file()}
        self.assertEqual(
            files,
            {"index.html", "styles.css", "app.js", "renderers.js"},
        )
        combined = "\n".join(
            (UI_ROOT / name).read_text(encoding="utf-8") for name in sorted(files)
        )
        combined_without_svg_namespace = combined.replace(
            "http://www.w3.org/2000/svg", ""
        )
        self.assertNotIn("https://", combined)
        self.assertNotIn("http://", combined_without_svg_namespace)
        self.assertNotIn("cdn", combined.lower())
        self.assertNotIn("analytics", combined.lower())

    def test_workspace_is_visual_first_and_accessible(self) -> None:
        html = (UI_ROOT / "index.html").read_text(encoding="utf-8")
        css = (UI_ROOT / "styles.css").read_text(encoding="utf-8")
        renderers = (UI_ROOT / "renderers.js").read_text(encoding="utf-8")
        self.assertIn('role="search"', html)
        self.assertIn('aria-label="Interactive visual evidence canvas"', html)
        self.assertIn('aria-label="Evidence inspector"', html)
        self.assertIn('aria-label="Status and time rail"', html)
        self.assertNotIn("<p", html)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn(":focus-visible", css)
        self.assertIn('data-state="failed"', css)
        self.assertIn("stroke-dasharray", css)
        self.assertIn('setAttribute("aria-label"', renderers)
        self.assertIn('setAttribute("role", "button")', renderers)
        self.assertIn("renderCoverage", renderers)
        self.assertIn("renderTimeline", renderers)
        self.assertIn("renderGraph", renderers)
        self.assertIn("graph-query-strip", css)
        self.assertIn("edge-hitbox", css)
        self.assertIn("path-facts", css)

    def test_ui_uses_safe_text_and_persists_layout_identity(self) -> None:
        app = (UI_ROOT / "app.js").read_text(encoding="utf-8")
        renderers = (UI_ROOT / "renderers.js").read_text(encoding="utf-8")
        combined = app + renderers
        self.assertNotIn("innerHTML", combined)
        self.assertIn("textContent", combined)
        self.assertIn("localStorage.setItem", app)
        self.assertIn("layout_key", app)
        self.assertIn('fetch(url', app)
        self.assertIn('"/api/query"', app)
        self.assertIn('action.kind !== "open_source_evidence"', app)
        self.assertIn('action.label !== "Open source evidence"', app)
        self.assertIn('link.target = "_blank"', app)
        self.assertIn('link.rel = "noopener"', app)
        self.assertIn("evidence.slice(0, 8)", app)
        self.assertIn("final_result.slice(0, 8)", renderers)
        self.assertIn('node.kind === "graph_path"', app)
        self.assertIn("derivation_rule_ids", renderers)
        self.assertIn("supporting_relationship_ids", renderers)
        self.assertIn("path_relationship_ids", renderers)
        self.assertIn("temporal", renderers)
        self.assertIn("truncated", renderers)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_exact_source_href_rejects_remote_and_ambiguous_paths(self) -> None:
        module_uri = (UI_ROOT / "renderers.js").as_uri()
        cases = {
            "/source/rev_a1/#p1": "/source/rev_a1/#p1",
            "/source/rev_a1/#text=0,10": "/source/rev_a1/#text=0,10",
            "/source/rev_a1#p1": "/source/rev_a1#p1",
            "https://evil.test/source/rev_a1#p1": None,
            "//evil.test/source/rev_a1#p1": None,
            "/source/rev_a1": None,
            "/source/rev_a1?next=x#p1": None,
            "/source/rev_a1/asset/image.png#p1": None,
            "/source/rev_a1/assets/image.png#p1": None,
            "/source/%2e%2e#p1": None,
            "/source/rev_a1%2f..%2fsecret#p1": None,
            "/source/not-revision#p1": None,
            "/api/source/rev_a1#p1": None,
            "/source/rev_a1#": None,
            "/source/rev_a1#p1\nscript": None,
        }
        script = f"""
import {{ trustedEvidenceHref }} from {json.dumps(module_uri)};
const cases = {json.dumps(cases)};
const actual = Object.fromEntries(
  Object.keys(cases).map((value) => [value, trustedEvidenceHref(value)]),
);
if (JSON.stringify(actual) !== JSON.stringify(cases)) {{
  throw new Error(JSON.stringify({{ expected: cases, actual }}));
}}
"""
        subprocess.run(
            ["node", "--input-type=module", "--eval", script],
            check=True,
            capture_output=True,
            text=True,
        )

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_javascript_is_syntax_valid(self) -> None:
        for name in ("app.js", "renderers.js"):
            with self.subTest(name=name):
                subprocess.run(
                    ["node", "--check", str(UI_ROOT / name)],
                    check=True,
                    capture_output=True,
                    text=True,
                )


if __name__ == "__main__":
    unittest.main()
