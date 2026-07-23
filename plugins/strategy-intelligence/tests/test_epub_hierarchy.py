from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = PLUGIN_ROOT / "skills" / "extract-epub-hierarchy"
SCRIPT = SKILL_ROOT / "scripts" / "epub_hierarchy.py"
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from epub_hierarchy import (  # noqa: E402
    EpubError,
    LayoutAmbiguity,
    EpubArchive,
    extract_epub,
    inspect_epub,
)
from semantic_html import parse_semantic_html, read_metadata  # noqa: E402


def write_epub(path: Path, members: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return path


def epub3_members() -> dict[str, str | bytes]:
    return {
        "signals/registry.any": """<?xml version="1.0"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="publication/model.data"
      media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        "publication/model.data": """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0"
  unique-identifier="book-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="book-id">urn:test:relationship-book</dc:identifier>
    <dc:title>Relationship Book</dc:title>
    <dc:creator>Ada Example</dc:creator>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <manifest>
    <item id="guide" href="../maps/guide.any"
      media-type="application/xhtml+xml" properties="nav"/>
    <item id="late-name" href="../text/zeta.any"
      media-type="application/xhtml+xml"/>
    <item id="early-name" href="../text/alpha.any"
      media-type="application/xhtml+xml"/>
    <item id="art" href="../assets/diagram.bin" media-type="image/png"/>
  </manifest>
  <spine>
    <itemref idref="late-name"/>
    <itemref idref="early-name"/>
  </spine>
</package>""",
        "maps/guide.any": """<?xml version="1.0"?>
<html xmlns="http://www.w3.org/1999/xhtml"
 xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>Contents</title></head>
  <body>
    <nav epub:type="toc">
      <ol>
        <li><a href="../text/zeta.any#chapter-one">Chapter One</a>
          <ol><li><a href="../text/zeta.any#mechanism">Mechanism</a></li></ol>
        </li>
        <li><a href="../text/alpha.any#chapter-two">Chapter Two</a></li>
      </ol>
    </nav>
  </body>
</html>""",
        "text/zeta.any": """<?xml version="1.0"?>
<html xmlns="http://www.w3.org/1999/xhtml">
 <head><title>Chapter One</title></head>
 <body>
  <section id="chapter-one">
   <h1>Chapter One</h1>
   <p>Opening <em>principle</em> with a <a href="alpha.any#chapter-two">link</a>
    and an <a href="https://example.com/reference">external reference</a>.</p>
   <section id="mechanism">
    <h2>Mechanism</h2>
    <ul><li>First item</li><li>Second item<ol><li>Nested item</li></ol></li></ul>
    <blockquote cite="urn:test:evidence"><p>A sourced quotation.</p></blockquote>
    <table><caption>Outcomes</caption><tr><th>Case</th><th>Result</th></tr>
      <tr><td>A</td><td>Works</td></tr></table>
    <figure><img src="../assets/diagram.bin" alt="System diagram"/>
      <figcaption>The mechanism</figcaption></figure>
   </section>
  </section>
 </body>
</html>""",
        "text/alpha.any": """<?xml version="1.0"?>
<html xmlns="http://www.w3.org/1999/xhtml"
 xmlns:epub="http://www.idpf.org/2007/ops">
 <head><title>Chapter Two</title></head>
 <body><article id="chapter-two"><h1>Chapter Two</h1>
  <p>Closing&nbsp;paragraph.</p></article>
  <aside epub:type="appendix" aria-label="Practical Appendix">
   <p>Appendix text.</p>
   <img src="../assets/diagram.bin" alt="Standalone diagram"/>
  </aside>
 </body>
</html>""",
        "assets/diagram.bin": b"\x89PNG\r\n\x1a\n",
    }


def epub2_members() -> dict[str, str]:
    return {
        "control/locator.xmlish": """<container>
 <rootfiles><rootfile full-path="book/package.payload"/></rootfiles>
</container>""",
        "book/package.payload": """<package xmlns="http://www.idpf.org/2007/opf"
 version="2.0" unique-identifier="id">
 <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:identifier id="id">urn:test:legacy</dc:identifier>
  <dc:title>Legacy Structure</dc:title><dc:language>en</dc:language>
 </metadata>
 <manifest>
  <item id="legacy-map" href="../navigation/tree.payload"
   media-type="application/x-dtbncx+xml"/>
  <item id="content" href="../pages/content.payload"
   media-type="application/xhtml+xml"/>
 </manifest>
 <spine toc="legacy-map"><itemref idref="content"/></spine>
</package>""",
        "navigation/tree.payload": """<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/">
 <navMap>
  <navPoint id="n1"><navLabel><text>Legacy Chapter</text></navLabel>
   <content src="../pages/content.payload#legacy"/>
   <navPoint id="n2"><navLabel><text>Detail</text></navLabel>
    <content src="../pages/content.payload#detail"/></navPoint>
  </navPoint>
 </navMap>
</ncx>""",
        "pages/content.payload": """<html xmlns="http://www.w3.org/1999/xhtml">
 <head><title>Legacy Chapter</title></head>
 <body><h1 id="legacy">Legacy Chapter</h1><p>Legacy paragraph.</p>
  <h2 id="detail">Detail</h2><p>Detailed paragraph.</p></body>
</html>""",
    }


class EpubHierarchyTests(unittest.TestCase):
    def test_epub3_discovers_roles_without_conventional_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(Path(temporary) / "book.epub", epub3_members())
            report = inspect_epub(epub)
            self.assertFalse(report["requires_layout_resolution"])
            self.assertEqual(report["selected_package_path"], "publication/model.data")
            self.assertEqual(report["selected_navigation_path"], "maps/guide.any")
            self.assertEqual(report["selected_navigation_kind"], "epub3-nav")
            serialized = json.dumps(report)
            self.assertNotIn("Opening principle", serialized)
            self.assertNotIn("Closing paragraph", serialized)

    def test_spine_not_zip_or_alphabetical_order_controls_reading_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(Path(temporary) / "book.epub", epub3_members())
            book = extract_epub(epub)
            documents = book["content"]["children"]
            self.assertEqual(
                [document["source"]["archive_path"] for document in documents],
                ["text/zeta.any", "text/alpha.any"],
            )

    def test_typed_content_and_nested_sections_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(Path(temporary) / "book.epub", epub3_members())
            book = extract_epub(epub)
            chapter = book["content"]["children"][0]["children"][0]
            self.assertEqual(chapter["type"], "section")
            self.assertEqual(chapter["title"], "Chapter One")
            mechanism = next(
                child for child in chapter["children"] if child.get("type") == "section"
            )
            self.assertEqual(mechanism["title"], "Mechanism")
            kinds = [child["type"] for child in mechanism["children"]]
            self.assertEqual(kinds, ["list", "quote", "table", "figure"])
            nested = mechanism["children"][0]["items"][1]["children"][0]
            self.assertTrue(nested["ordered"])
            self.assertEqual(nested["items"][0]["text"], "Nested item")

    def test_metadata_toc_links_and_element_provenance_are_canonical(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(Path(temporary) / "book.epub", epub3_members())
            book = extract_epub(epub)
            self.assertEqual(book["publication"]["title"], "Relationship Book")
            self.assertEqual(book["publication"]["creators"], ["Ada Example"])
            toc = book["table_of_contents"]["entries"]
            self.assertEqual(toc[0]["target_path"], "text/zeta.any")
            self.assertEqual(toc[0]["children"][0]["fragment"], "mechanism")
            paragraph = book["content"]["children"][0]["children"][0]["children"][0]
            self.assertEqual(paragraph["type"], "paragraph")
            self.assertIn(
                f"epub://{book['source']['epub_sha256']}/"
                "text/alpha.any#chapter-two",
                paragraph["links"][0]["resolved"],
            )
            self.assertNotIn("epub://", paragraph["markdown"])
            source = paragraph["source"]
            self.assertEqual(source["archive_path"], "text/zeta.any")
            self.assertTrue(source["element_path"].endswith("/p[1]"))
            self.assertEqual(len(source["element_sha256"]), 64)

    def test_epub2_ncx_relationship_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(Path(temporary) / "legacy.epub", epub2_members())
            report = inspect_epub(epub)
            self.assertEqual(report["selected_navigation_kind"], "ncx")
            book = extract_epub(epub)
            toc = book["table_of_contents"]["entries"]
            self.assertEqual(toc[0]["label"], "Legacy Chapter")
            self.assertEqual(toc[0]["children"][0]["label"], "Detail")
            sections = book["content"]["children"][0]["children"]
            self.assertEqual([section["title"] for section in sections], ["Legacy Chapter"])
            self.assertEqual(sections[0]["children"][1]["title"], "Detail")

    def test_semantic_section_and_standalone_image_survive_without_heading(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(Path(temporary) / "book.epub", epub3_members())
            book = extract_epub(epub)
            second_document = book["content"]["children"][1]
            self.assertEqual(
                [child["title"] for child in second_document["children"]],
                ["Chapter Two", "Practical Appendix"],
            )
            appendix = second_document["children"][1]
            self.assertEqual(appendix["detection_reason"], "semantic_container_without_heading")
            self.assertIn("appendix", appendix["semantic_roles"])
            self.assertEqual(
                [child["type"] for child in appendix["children"]],
                ["paragraph", "image"],
            )
            self.assertEqual(appendix["children"][1]["alt"], "Standalone diagram")
            chapter_paragraph = second_document["children"][0]["children"][0]
            self.assertEqual(chapter_paragraph["text"], "Closing paragraph.")

    def test_equal_unreferenced_packages_require_layout_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            members = {
                "one.pkg": """<package><metadata><title>One</title></metadata>
                 <manifest><item id="a" href="one.xhtml"
                 media-type="application/xhtml+xml"/></manifest>
                 <spine><itemref idref="a"/></spine></package>""",
                "two.pkg": """<package><metadata><title>Two</title></metadata>
                 <manifest><item id="b" href="two.xhtml"
                 media-type="application/xhtml+xml"/></manifest>
                 <spine><itemref idref="b"/></spine></package>""",
                "one.xhtml": "<html><body><p>One text.</p></body></html>",
                "two.xhtml": "<html><body><p>Two text.</p></body></html>",
            }
            epub = write_epub(folder / "ambiguous.epub", members)
            report = inspect_epub(epub)
            self.assertTrue(report["requires_layout_resolution"])
            self.assertEqual(
                set(report["ambiguities"][0]["candidates"]),
                {"one.pkg", "two.pkg"},
            )
            with self.assertRaises(LayoutAmbiguity):
                extract_epub(epub)
            selected = extract_epub(epub, {"package_path": "two.pkg"})
            self.assertEqual(selected["publication"]["title"], "Two")
            self.assertEqual(
                selected["content"]["children"][0]["children"][0]["text"],
                "Two text.",
            )

    def test_unequal_unreferenced_packages_are_not_guessed_by_size(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "ambiguous.epub",
                {
                    "small.pkg": """<package><metadata><title>Small</title></metadata>
                     <manifest><item id="a" href="a.xhtml"
                     media-type="application/xhtml+xml"/></manifest>
                     <spine><itemref idref="a"/></spine></package>""",
                    "large.pkg": """<package><metadata><title>Large</title>
                     <creator>A</creator><language>en</language></metadata>
                     <manifest><item id="b" href="b.xhtml"
                     media-type="application/xhtml+xml"/>
                     <item id="image" href="image.bin" media-type="image/png"/>
                     </manifest><spine><itemref idref="b"/></spine></package>""",
                    "a.xhtml": "<html><body><p>A.</p></body></html>",
                    "b.xhtml": "<html><body><p>B.</p></body></html>",
                    "image.bin": b"image",
                },
            )
            report = inspect_epub(epub)
            self.assertTrue(report["requires_layout_resolution"])
            self.assertEqual(
                set(report["ambiguities"][0]["candidates"]),
                {"small.pkg", "large.pkg"},
            )

    def test_invalid_first_rootfile_falls_through_to_valid_relationship(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "fallback-root.epub",
                {
                    "locator.xmlish": """<container><rootfiles>
                     <rootfile full-path="not-package.xml"/>
                     <rootfile full-path="real.package"/>
                     </rootfiles></container>""",
                    "not-package.xml": "<html><body>Not a package.</body></html>",
                    "real.package": """<package><metadata><title>Valid</title></metadata>
                     <manifest><item id="c" href="content.xhtml"
                     media-type="application/xhtml+xml"/></manifest>
                     <spine><itemref idref="c"/></spine></package>""",
                    "content.xhtml": "<html><body><p>Content.</p></body></html>",
                },
            )
            report = inspect_epub(epub)
            self.assertFalse(report["requires_layout_resolution"])
            self.assertEqual(report["selected_package_path"], "real.package")

    def test_mixed_container_text_and_tails_are_not_lost(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "mixed.epub",
                {
                    "locator": "<container><rootfiles><rootfile "
                    'full-path="package"/></rootfiles></container>',
                    "package": """<package><metadata><title>Mixed</title></metadata>
                     <manifest><item id="c" href="content"
                     media-type="application/xhtml+xml"/></manifest>
                     <spine><itemref idref="c"/></spine></package>""",
                    "content": """<html><body><div>lead text
                     <p>middle paragraph</p>tail text</div></body></html>""",
                },
            )
            book = extract_epub(epub)
            children = book["content"]["children"][0]["children"]
            self.assertEqual(
                [child["type"] for child in children],
                ["fallback_text", "paragraph", "fallback_text"],
            )
            self.assertEqual(
                [child["text"] for child in children],
                ["lead text", "middle paragraph", "tail text"],
            )
            self.assertEqual(children[0]["source"]["text_slot"], "text")
            self.assertTrue(children[2]["source"]["text_slot"].startswith("tail-after:"))

    def test_fragmentless_toc_target_shapes_first_heading(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "fragmentless.epub",
                {
                    "locator": "<container><rootfiles><rootfile "
                    'full-path="package"/></rootfiles></container>',
                    "package": """<package><metadata><title>Book</title></metadata>
                     <manifest>
                      <item id="nav" href="map" media-type="application/xhtml+xml"
                       properties="nav"/>
                      <item id="c" href="chapter" media-type="application/xhtml+xml"/>
                     </manifest><spine><itemref idref="c"/></spine></package>""",
                    "map": """<html xmlns:epub="http://www.idpf.org/2007/ops">
                     <body><nav epub:type="toc"><ol>
                      <li><a href="chapter">TOC Chapter Name</a></li>
                     </ol></nav></body></html>""",
                    "chapter": "<html><head><title>File Title</title></head>"
                    "<body><h3>Visible Heading</h3><p>Text.</p></body></html>",
                },
            )
            book = extract_epub(epub)
            document = book["content"]["children"][0]
            section = document["children"][0]
            self.assertEqual(document["title"], "TOC Chapter Name")
            self.assertEqual(section["title"], "Visible Heading")
            self.assertEqual(section["level"], 1)
            self.assertEqual(section["detection_reason"], "toc_linked_heading")

    def test_spine_override_rejects_non_manifest_member(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "override.epub",
                {
                    "locator": "<container><rootfiles><rootfile "
                    'full-path="package"/></rootfiles></container>',
                    "package": """<package><metadata><title>Book</title></metadata>
                     <manifest><item id="c" href="chapter"
                     media-type="application/xhtml+xml"/></manifest>
                     <spine><itemref idref="c"/></spine></package>""",
                    "chapter": "<html><body><p>Book text.</p></body></html>",
                    "unrelated.xml": "<html><body><p>Unrelated.</p></body></html>",
                },
            )
            with self.assertRaisesRegex(EpubError, "not declared"):
                extract_epub(epub, {"spine_paths": ["unrelated.xml"]})

    def test_multi_hop_manifest_fallback_is_followed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "fallback.epub",
                {
                    "locator": "<container><rootfiles><rootfile "
                    'full-path="package"/></rootfiles></container>',
                    "package": """<package><metadata><title>Fallback</title></metadata>
                     <manifest>
                      <item id="foreign" href="data.bin"
                       media-type="application/custom" fallback="middle"/>
                      <item id="middle" href="other.bin"
                       media-type="application/other" fallback="content"/>
                      <item id="content" href="content.xhtml"
                       media-type="application/xhtml+xml"/>
                     </manifest><spine><itemref idref="foreign"/></spine></package>""",
                    "data.bin": b"foreign",
                    "other.bin": b"other",
                    "content.xhtml": "<html><body><p>Fallback text.</p></body></html>",
                },
            )
            book = extract_epub(epub)
            self.assertEqual(
                book["content"]["children"][0]["children"][0]["text"],
                "Fallback text.",
            )
            self.assertTrue(
                any(
                    "foreign -> middle -> content" in warning
                    for warning in book["warnings"]
                )
            )
            self.assertEqual(book["extraction_status"]["state"], "complete")

    def test_missing_spine_content_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "missing.epub",
                {
                    "locator": "<container><rootfiles><rootfile "
                    'full-path="package"/></rootfiles></container>',
                    "package": """<package><metadata><title>Missing</title></metadata>
                     <manifest><item id="c" href="absent.xhtml"
                     media-type="application/xhtml+xml"/></manifest>
                     <spine><itemref idref="c"/></spine></package>""",
                },
            )
            with self.assertRaisesRegex(EpubError, "missing"):
                extract_epub(epub)

    def test_node_ids_survive_harmless_zip_repackaging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            members = epub3_members()
            first = write_epub(folder / "first.epub", members)
            second = write_epub(
                folder / "second.epub",
                dict(reversed(list(members.items()))),
            )
            first_book = extract_epub(first)
            second_book = extract_epub(second)
            self.assertNotEqual(
                first_book["source"]["epub_sha256"],
                second_book["source"]["epub_sha256"],
            )
            first_ids = [
                first_book["table_of_contents"]["entries"][0]["id"],
                first_book["content"]["children"][0]["id"],
                first_book["content"]["children"][0]["children"][0]["id"],
            ]
            second_ids = [
                second_book["table_of_contents"]["entries"][0]["id"],
                second_book["content"]["children"][0]["id"],
                second_book["content"]["children"][0]["children"][0]["id"],
            ]
            self.assertEqual(first_ids, second_ids)

    def test_encrypted_spine_resource_is_reported_and_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            members = epub3_members()
            members["security-map"] = """<encryption
             xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
             xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
              <enc:EncryptedData><enc:EncryptionMethod Algorithm="urn:test:cipher"/>
               <enc:CipherData><enc:CipherReference URI="text/zeta.any"/>
               </enc:CipherData></enc:EncryptedData>
             </encryption>"""
            epub = write_epub(Path(temporary) / "encrypted.epub", members)
            report = inspect_epub(epub)
            self.assertEqual(
                report["encryption_documents"][0]["resources"][0]["path"],
                "text/zeta.any",
            )
            with self.assertRaisesRegex(EpubError, "encrypted spine"):
                extract_epub(epub)

    def test_excessive_xml_depth_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            nested = "<div>" * 260 + "text" + "</div>" * 260
            epub = write_epub(
                Path(temporary) / "deep.epub",
                {
                    "locator": "<container><rootfiles><rootfile "
                    'full-path="package"/></rootfiles></container>',
                    "package": """<package><metadata><title>Deep</title></metadata>
                     <manifest><item id="c" href="content"
                     media-type="application/xhtml+xml"/></manifest>
                     <spine><itemref idref="c"/></spine></package>""",
                    "content": f"<html><body>{nested}</body></html>",
                },
            )
            with self.assertRaisesRegex(EpubError, "nesting depth"):
                extract_epub(epub)

    def test_html_is_semantic_and_has_no_epub_provenance_links(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            epub = write_epub(folder / "book.epub", epub3_members())
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "extract", str(epub)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            html_path = folder / "Relationship Book.html"
            html_text = html_path.read_text(encoding="utf-8")
            assets = {
                f"Relationship Book.assets/{path.name}": hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
                for path in (folder / "Relationship Book.assets").iterdir()
            }
            parsed = parse_semantic_html(
                html_text,
                registered_assets=assets,
                asset_hashes=assets,
            )
            self.assertEqual(parsed.canonical_document, html_text)
            self.assertIn("<nav", html_text)
            self.assertIn("<section", html_text)
            self.assertIn("<table", html_text)
            self.assertIn("<blockquote", html_text)
            self.assertRegex(html_text, r'<img [^>]*id="img-[^"]+"')
            self.assertIn('src="Relationship Book.assets/', html_text)
            internal = re.search(r'<a href="#([^"]+)">link</a>', html_text)
            self.assertIsNotNone(internal)
            assert internal is not None
            self.assertIn(f'id="{internal.group(1)}"', html_text)
            self.assertIn(
                '<a href="https://example.com/reference">external reference</a>',
                html_text,
            )
            self.assertNotIn('href="alpha.any#chapter-two"', html_text)
            self.assertNotIn("epub://", html_text)
            self.assertNotIn("archive_path", html_text)
            self.assertNotIn("xpath=", html_text)
            self.assertEqual(read_metadata(parsed)["source_kind"], "epub")

    def test_percent_encoded_fragment_resolves_to_decoded_stable_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            members = epub3_members()
            members["maps/guide.any"] = str(members["maps/guide.any"]).replace(
                "#chapter-two", "#chapter%2Dtwo"
            )
            epub = write_epub(folder / "encoded-fragment.epub", members)
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "extract", str(epub)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            html_text = (folder / "Relationship Book.html").read_text(
                encoding="utf-8"
            )
            linked = re.search(
                r'<a href="#([^"]+)">Chapter Two</a>',
                html_text,
            )
            self.assertIsNotNone(linked)
            assert linked is not None
            self.assertIn(f'id="{linked.group(1)}"', html_text)
            self.assertNotIn("%2D", html_text)

    def test_duplicate_source_ids_fail_closed_without_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            members = epub3_members()
            members["text/zeta.any"] = str(members["text/zeta.any"]).replace(
                "<h1>Chapter One</h1>",
                '<h1>Chapter One</h1><p id="chapter-one">Duplicate ID.</p>',
            )
            epub = write_epub(folder / "duplicate-id.epub", members)
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "extract", str(epub)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("duplicate", completed.stderr.lower())
            self.assertTrue(epub.exists())
            self.assertFalse((folder / "Relationship Book.html").exists())
            self.assertFalse((folder / "Relationship Book.assets").exists())
            self.assertFalse((folder / "Relationship Book.hierarchy.json").exists())
            self.assertFalse(
                any(
                    path.name.startswith(".Relationship Book.")
                    or path.suffix in {".tmp", ".bak"}
                    for path in folder.rglob("*")
                )
            )

    def test_typed_footnote_aside_and_links_survive_canonical_rendering(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            members = epub3_members()
            chapter = str(members["text/zeta.any"]).replace(
                '<html xmlns="http://www.w3.org/1999/xhtml">',
                (
                    '<html xmlns="http://www.w3.org/1999/xhtml" '
                    'xmlns:epub="http://www.idpf.org/2007/ops">'
                ),
            )
            chapter = chapter.replace(
                "</section>\n  </section>",
                (
                    '<p>Decision evidence<a epub:type="noteref" '
                    'href="#note-1">1</a>.</p>'
                    '<aside epub:type="footnote" id="note-1">'
                    '<p>Footnote evidence.</p>'
                    '<a href="#chapter-one">Return to chapter</a>'
                    "</aside></section>\n  </section>"
                ),
                1,
            )
            members["text/zeta.any"] = chapter
            epub = write_epub(folder / "footnote.epub", members)
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "extract", str(epub)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            html_text = (folder / "Relationship Book.html").read_text(
                encoding="utf-8"
            )
            aside = re.search(
                r'<aside id="([^"]+)"[^>]*>.*?Footnote evidence\..*?</aside>',
                html_text,
                flags=re.DOTALL,
            )
            self.assertIsNotNone(aside)
            assert aside is not None
            self.assertIn(f'id="{aside.group(1)}"', html_text)
            note_link = re.search(
                r'Decision evidence<a href="#([^"]+)">1</a>',
                html_text,
            )
            self.assertIsNotNone(note_link)
            assert note_link is not None
            self.assertEqual(note_link.group(1), aside.group(1))
            back_link = re.search(
                r'<a href="#([^"]+)">Return to chapter</a>',
                html_text,
            )
            self.assertIsNotNone(back_link)
            assert back_link is not None
            self.assertIn(f'id="{back_link.group(1)}"', html_text)

    def test_cli_writes_html_only_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            epub = write_epub(folder / "book.epub", epub3_members())
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "extract", str(epub)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            json_path = folder / "Relationship Book.hierarchy.json"
            html_path = folder / "Relationship Book.html"
            self.assertFalse(json_path.exists())
            self.assertTrue(html_path.is_file())
            self.assertFalse((folder / "book.md").exists())
            self.assertTrue((folder / "Relationship Book.assets").is_dir())
            outputs = {
                path.relative_to(folder).as_posix()
                for path in folder.rglob("*")
                if path.is_file() and path != epub
            }
            self.assertEqual(
                {path for path in outputs if path.endswith(".html")},
                {"Relationship Book.html"},
            )
            self.assertEqual(
                {
                    path
                    for path in outputs
                    if path.startswith("Relationship Book.assets/")
                },
                {"Relationship Book.assets/4c4b6a3be1-diagram.bin"},
            )
            self.assertFalse(
                any(
                    path.endswith((".json", ".md", ".vtt", ".tmp"))
                    for path in outputs
                )
            )

    def test_cli_can_retain_structural_json_for_debugging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            epub = write_epub(folder / "book.epub", epub3_members())
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "extract",
                    str(epub),
                    "--keep-json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            json_path = folder / "Relationship Book.hierarchy.json"
            self.assertTrue(json_path.is_file())
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["format"], "epub-hierarchical-document")

    def test_navigation_override_must_be_declared_by_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            members = epub3_members()
            members["rogue/navigation.xml"] = """<html xmlns="http://www.w3.org/1999/xhtml"
             xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc">
             <ol><li><a href="../text/zeta.any#chapter-one">Rogue</a></li></ol>
             </nav></body></html>"""
            epub = write_epub(Path(temporary) / "book.epub", members)
            with self.assertRaisesRegex(EpubError, "declared by the selected package"):
                extract_epub(epub, {"navigation_path": "rogue/navigation.xml"})
            with self.assertRaisesRegex(EpubError, "requires navigation_path"):
                extract_epub(epub, {"navigation_kind": "epub3-nav"})

    def test_missing_toc_fragment_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            members = epub3_members()
            members["maps/guide.any"] = members["maps/guide.any"].replace(
                "#mechanism", "#absent"
            )
            epub = write_epub(Path(temporary) / "book.epub", members)
            with self.assertRaisesRegex(EpubError, "fragment does not exist"):
                extract_epub(epub)

    def test_unresolvable_encryption_declaration_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            members = epub3_members()
            members["security/claims.xml"] = """<encryption>
              <EncryptedData><CipherData><CipherReference URI="../chapter"/>
              </CipherData></EncryptedData></encryption>"""
            epub = write_epub(Path(temporary) / "book.epub", members)
            with self.assertRaisesRegex(EpubError, "cannot safely resolve"):
                extract_epub(epub)

    def test_inline_svg_image_is_extracted_as_an_asset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            members = epub3_members()
            members["text/alpha.any"] = members["text/alpha.any"].replace(
                "</article>",
                """<svg xmlns="http://www.w3.org/2000/svg">
                <image href="../assets/diagram.bin"/></svg></article>""",
            )
            epub = write_epub(folder / "book.epub", members)
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "extract", str(epub)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            html_text = (folder / "Relationship Book.html").read_text(
                encoding="utf-8"
            )
            self.assertNotIn("epub://", html_text)
            self.assertGreaterEqual(
                html_text.count('src="Relationship Book.assets/'), 3
            )

    def test_cli_deletes_source_only_after_validated_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            epub = write_epub(folder / "book.epub", epub3_members())
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "extract",
                    str(epub),
                    "--delete-source-after-extract",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertFalse(epub.exists())
            self.assertTrue((folder / "Relationship Book.html").is_file())

    def test_failed_extraction_rolls_back_without_outputs_or_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            epub = write_epub(
                folder / "broken.epub",
                {
                    "locator": (
                        "<container><rootfiles><rootfile full-path=\"package\"/>"
                        "</rootfiles></container>"
                    ),
                    "package": (
                        "<package><metadata><title>Broken Book</title></metadata>"
                        "<manifest><item id=\"missing\" href=\"absent.xhtml\" "
                        "media-type=\"application/xhtml+xml\"/></manifest>"
                        "<spine><itemref idref=\"missing\"/></spine></package>"
                    ),
                },
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "extract",
                    str(epub),
                    "--delete-source-after-extract",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertTrue(epub.exists())
            self.assertFalse((folder / "Broken Book.html").exists())
            self.assertFalse((folder / "Broken Book.assets").exists())
            self.assertFalse((folder / "Broken Book.hierarchy.json").exists())
            self.assertFalse(
                any(
                    path.name.startswith(".epub-extract-")
                    or path.suffix in {".tmp", ".bak"}
                    for path in folder.rglob("*")
                )
            )

    def test_unsafe_archive_paths_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            epub = write_epub(
                Path(temporary) / "unsafe.epub",
                {
                    "../outside.xml": "<package><metadata/><manifest/><spine/></package>",
                },
            )
            with self.assertRaisesRegex(EpubError, "unsafe archive path"):
                with EpubArchive(epub):
                    pass


if __name__ == "__main__":
    unittest.main()
