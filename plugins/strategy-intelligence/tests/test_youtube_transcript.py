from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = PLUGIN_ROOT / "skills" / "extract-youtube-transcript"
SCRIPT = SKILL_ROOT / "scripts" / "extract_youtube.py"
sys.path.insert(0, str(SCRIPT.parent))

from extract_youtube import (  # noqa: E402
    Cue,
    EXTRACTOR_VERSION,
    assign_cues,
    resolve_chapters,
    select_subtitle_track,
)
from semantic_html import parse_semantic_html, read_metadata  # noqa: E402


VIDEO_URL = "https://www.youtube.com/watch?v=abc123"
METADATA = {
    "id": "abc123",
    "title": "Startup Secrets: Founders",
    "channel": "Example Channel",
    "webpage_url": VIDEO_URL,
    "duration": 120,
    "upload_date": "20260101",
    "description": "",
    "subtitles": {"en": [{"ext": "vtt"}]},
    "automatic_captions": {"en": [{"ext": "vtt"}]},
    "chapters": [
        {"title": "Introduction", "start_time": 0, "end_time": 60},
        {"title": "Product Market Fit", "start_time": 60, "end_time": 120},
    ],
}
VTT = """WEBVTT

00:00.000 --> 00:05.000
Welcome to startup secrets.

00:05.000 --> 00:10.000
Welcome to startup secrets. We begin with customers.

01:01.000 --> 01:06.000
Product market fit starts with repeated demand.
"""


def install_fake_yt_dlp(
    folder: Path,
    *,
    metadata: dict[str, object] | None = None,
    vtt: str = VTT,
) -> Path:
    selected_metadata = METADATA if metadata is None else metadata
    executable = folder / "yt-dlp"
    executable.write_text(
        """#!/usr/bin/env python3
import json
import pathlib
import sys

metadata = """
        + repr(selected_metadata)
        + """
args = sys.argv[1:]
if "--dump-single-json" in args:
    print(json.dumps(metadata))
    raise SystemExit(0)
template = args[args.index("-o") + 1]
base = (template.replace("%(title)s", metadata["title"])
                .replace("%(id)s", metadata["id"]))
pathlib.Path(base.replace("%(ext)s", "vtt")).write_text("""
        + repr(vtt)
        + """, encoding="utf-8")
pathlib.Path(base.replace(".%(ext)s", ".info.json")).write_text(
    json.dumps(metadata), encoding="utf-8"
)
""",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable


class YouTubeTranscriptTests(unittest.TestCase):
    def test_manual_english_captions_outrank_automatic(self) -> None:
        selected = select_subtitle_track(METADATA)
        self.assertEqual(selected, {"source": "manual", "language": "en"})

        automatic_only = {**METADATA, "subtitles": {}}
        self.assertEqual(
            select_subtitle_track(automatic_only),
            {"source": "automatic", "language": "en"},
        )

    def test_chapters_preserve_order_and_assign_every_cue(self) -> None:
        cues = [
            Cue(1, 2, "Introduction"),
            Cue(61, 62, "Product market fit"),
        ]
        chapters = resolve_chapters(METADATA, cues)
        groups = assign_cues(cues, chapters)
        self.assertEqual(
            [chapter["title"] for chapter in groups],
            ["Introduction", "Product Market Fit"],
        )
        self.assertEqual(sum(len(group["cues"]) for group in groups), len(cues))

    def test_description_chapters_precede_full_transcript_fallback(self) -> None:
        cues = [Cue(1, 2, "Opening"), Cue(61, 62, "Growth")]
        from_description = resolve_chapters(
            {
                **METADATA,
                "chapters": [],
                "description": "00:00 Introduction\n01:00 Growth",
            },
            cues,
        )
        self.assertEqual(
            [(item["title"], item["source"]) for item in from_description],
            [("Introduction", "description"), ("Growth", "description")],
        )
        fallback = resolve_chapters(
            {**METADATA, "chapters": [], "description": ""},
            cues,
        )
        self.assertEqual(
            [(item["title"], item["source"]) for item in fallback],
            [("Full transcript", "fallback")],
        )

    def test_standalone_cli_leaves_exactly_one_title_named_semantic_html(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            bin_dir = folder / "bin"
            output = folder / "output"
            bin_dir.mkdir()
            install_fake_yt_dlp(bin_dir)
            environment = {
                **os.environ,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "PYTHONPYCACHEPREFIX": str(folder / "pycache"),
            }
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    VIDEO_URL,
                    "--output-root",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
                env=environment,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            files = [path for path in output.rglob("*") if path.is_file()]
            self.assertEqual(
                [path.name for path in files],
                ["Startup Secrets- Founders.html"],
            )
            canonical_html = files[0].read_text(encoding="utf-8")
            document = parse_semantic_html(canonical_html)
            metadata = read_metadata(document)
            self.assertEqual(document.metadata["title"], METADATA["title"])
            self.assertEqual(metadata["channel"], METADATA["channel"])
            self.assertEqual(metadata["video_id"], METADATA["id"])
            self.assertEqual(metadata["published_at"], "2026-01-01")
            self.assertEqual(metadata["caption_source"], "creator")
            self.assertEqual(metadata["caption_language"], "en")
            self.assertEqual(metadata["canonical_url"], VIDEO_URL)
            self.assertEqual(metadata["source_kind"], "youtube")
            self.assertEqual(
                metadata["converter_kind"], "extract-youtube-transcript"
            )
            self.assertEqual(metadata["converter_version"], EXTRACTOR_VERSION)
            self.assertIn(
                '<nav id="chapter-contents" title="Chapter contents">',
                canonical_html,
            )
            self.assertIn('href="#chapter-002"', canonical_html)
            self.assertIn('<section id="chapter-002">', canonical_html)
            self.assertIn('data-start="61.000"', canonical_html)
            self.assertIn(
                "https://www.youtube.com/watch?v=abc123&amp;t=61s",
                canonical_html,
            )
            self.assertIn("<time", canonical_html)
            self.assertIn("01:01 Product market fit", document.canonical_text)
            self.assertNotIn(".vtt", canonical_html)
            self.assertFalse(any(path.suffix == ".json" for path in output.rglob("*")))

            repeated = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    VIDEO_URL,
                    "--output-root",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
                env=environment,
            )
            self.assertEqual(repeated.returncode, 0, repeated.stderr)
            self.assertEqual(
                [path.name for path in output.iterdir() if path.is_file()],
                ["Startup Secrets- Founders.html"],
            )

    def test_caption_unavailable_fails_without_output_or_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            bin_dir = folder / "bin"
            output = folder / "output"
            bin_dir.mkdir()
            install_fake_yt_dlp(
                bin_dir,
                metadata={
                    **METADATA,
                    "subtitles": {},
                    "automatic_captions": {},
                },
            )
            environment = {
                **os.environ,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "PYTHONPYCACHEPREFIX": str(folder / "pycache"),
            }
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    VIDEO_URL,
                    "--output-root",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
                env=environment,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("no usable English", completed.stderr)
            self.assertFalse(output.exists())

    def test_title_change_reuses_existing_video_id_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            bin_dir = folder / "bin"
            output = folder / "output"
            bin_dir.mkdir()
            install_fake_yt_dlp(bin_dir)
            environment = {
                **os.environ,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "PYTHONPYCACHEPREFIX": str(folder / "pycache"),
            }
            command = [
                sys.executable,
                str(SCRIPT),
                VIDEO_URL,
                "--output-root",
                str(output),
            ]
            first = subprocess.run(
                command,
                text=True,
                capture_output=True,
                check=False,
                env=environment,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            original_path = output / "Startup Secrets- Founders.html"
            self.assertTrue(original_path.is_file())

            changed = {**METADATA, "title": "Renamed Founder Conversation"}
            install_fake_yt_dlp(bin_dir, metadata=changed)
            second = subprocess.run(
                command,
                text=True,
                capture_output=True,
                check=False,
                env=environment,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(
                [path.name for path in output.glob("*.html")],
                ["Startup Secrets- Founders.html"],
            )
            updated = parse_semantic_html(
                original_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                updated.metadata["title"], "Renamed Founder Conversation"
            )


if __name__ == "__main__":
    unittest.main()
