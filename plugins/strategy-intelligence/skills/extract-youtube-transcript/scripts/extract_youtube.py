#!/usr/bin/env python3
"""Convert YouTube captions and chapters into one canonical semantic HTML file."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import parse_qs, urlparse


PLUGIN_ROOT = Path(__file__).resolve().parents[3]
SHARED_SCRIPTS = PLUGIN_ROOT / "scripts"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

from semantic_html import (  # noqa: E402
    HtmlNode,
    SemanticDocument,
    build_semantic_document,
    parse_semantic_html,
    read_metadata,
    text_node,
)
from strategy_validation import StrategyValidationError  # noqa: E402


EXTRACTOR_VERSION = "5.0.0"


class YouTubeTranscriptError(RuntimeError):
    pass


@dataclass
class Cue:
    start: float
    end: float
    text: str


TIMING_RE = re.compile(
    r"^(?P<start>(?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{3})\s+-->\s+"
    r"(?P<end>(?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{3})(?:\s+.*)?$"
)
DESCRIPTION_CHAPTER_RE = re.compile(
    r"(?m)^\s*(?P<timestamp>(?:\d{1,2}:)?\d{1,2}:\d{2})"
    r"\s*(?:[-–—|:]\s*)?(?P<title>.+?)\s*$"
)
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


def is_youtube_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and parsed.netloc.lower() in YOUTUBE_HOSTS


def video_id_from_url(url: str) -> str | None:
    parsed = urlparse(url)
    if parsed.netloc.lower().endswith("youtu.be"):
        return parsed.path.strip("/").split("/", 1)[0] or None
    return parse_qs(parsed.query).get("v", [None])[0]


def sanitize_filename(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", value)
    value = re.sub(r"\s+", " ", value).strip(" .-")
    return value[:180] or "youtube-transcript"


def seconds_to_timestamp(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return (
        f"{hours:02d}:{minutes:02d}:{secs:02d}"
        if hours
        else f"{minutes:02d}:{secs:02d}"
    )


def timestamp_to_seconds(timestamp: str) -> float:
    parts = timestamp.replace(",", ".").split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise YouTubeTranscriptError(f"unsupported timestamp: {timestamp}")


def run_yt_dlp(arguments: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    if shutil.which("yt-dlp") is None:
        raise YouTubeTranscriptError(
            "yt-dlp is required but was not found on PATH"
        )
    try:
        return subprocess.run(
            ["yt-dlp", *arguments],
            check=True,
            text=True,
            capture_output=capture,
        )
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or str(error)).strip()
        raise YouTubeTranscriptError(f"yt-dlp failed: {detail}") from error


def fetch_metadata(url: str) -> dict[str, Any]:
    completed = run_yt_dlp(
        ["--skip-download", "--dump-single-json", "--no-warnings", url],
        capture=True,
    )
    try:
        metadata = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise YouTubeTranscriptError("yt-dlp returned invalid metadata JSON") from error
    if not isinstance(metadata, dict) or not metadata.get("id"):
        raise YouTubeTranscriptError("yt-dlp metadata did not identify a video")
    return metadata


def english_language_rank(language: str) -> tuple[int, str]:
    normalized = language.lower().replace("_", "-")
    order = {
        "en": 0,
        "en-orig": 1,
        "en-original": 1,
        "en-us": 2,
        "en-gb": 3,
    }
    return order.get(normalized, 4 if normalized.startswith("en-") else 100), normalized


def select_subtitle_track(metadata: dict[str, Any]) -> dict[str, str]:
    candidates: list[dict[str, str | int]] = []
    for source_rank, (source, field) in enumerate(
        (("manual", "subtitles"), ("automatic", "automatic_captions"))
    ):
        tracks = metadata.get(field) or {}
        if not isinstance(tracks, dict):
            continue
        for language, formats in tracks.items():
            language_rank, normalized = english_language_rank(str(language))
            if language_rank >= 100:
                continue
            extensions = {
                str(item.get("ext", "")).lower()
                for item in formats
                if isinstance(item, dict)
            }
            candidates.append(
                {
                    "source": source,
                    "source_rank": source_rank,
                    "language": str(language),
                    "language_rank": language_rank,
                    "format_rank": 0 if "vtt" in extensions else 1,
                    "normalized": normalized,
                }
            )
    if not candidates:
        raise YouTubeTranscriptError(
            "the video exposes no usable English manual or automatic captions"
        )
    candidates.sort(
        key=lambda item: (
            item["source_rank"],
            item["language_rank"],
            item["format_rank"],
            item["normalized"],
        )
    )
    selected = candidates[0]
    return {
        "source": str(selected["source"]),
        "language": str(selected["language"]),
    }


def download_temporary_files(
    url: str,
    metadata: dict[str, Any],
    track: dict[str, str],
    workspace: Path,
) -> tuple[Path, dict[str, Any]]:
    output_template = str(workspace / "%(title)s [%(id)s].%(ext)s")
    subtitle_flag = (
        "--write-subs" if track["source"] == "manual" else "--write-auto-subs"
    )
    run_yt_dlp(
        [
            "--skip-download",
            subtitle_flag,
            "--sub-langs",
            track["language"],
            "--sub-format",
            "vtt",
            "--write-info-json",
            "--no-warnings",
            "-o",
            output_template,
            url,
        ]
    )
    vtt_files = sorted(workspace.glob("*.vtt"))
    info_files = sorted(workspace.glob("*.info.json"))
    if len(vtt_files) != 1:
        raise YouTubeTranscriptError(
            f"expected one selected VTT file, found {len(vtt_files)}"
        )
    if len(info_files) != 1:
        raise YouTubeTranscriptError(
            f"expected one info JSON file, found {len(info_files)}"
        )
    try:
        downloaded_metadata = json.loads(info_files[0].read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise YouTubeTranscriptError("downloaded info JSON is invalid") from error
    if downloaded_metadata.get("id") != metadata.get("id"):
        raise YouTubeTranscriptError("downloaded metadata identifies another video")
    return vtt_files[0], downloaded_metadata


def clean_caption_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"<\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}>", " ", text)
    text = re.sub(r"</?[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def remove_rolling_overlap(previous: str, current: str) -> str:
    previous_words = previous.split()
    current_words = current.split()
    for size in range(min(len(previous_words), len(current_words), 60), 0, -1):
        if [word.casefold() for word in previous_words[-size:]] == [
            word.casefold() for word in current_words[:size]
        ]:
            return " ".join(current_words[size:]).strip()
    return current


def parse_vtt(path: Path) -> list[Cue]:
    text = path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\r?\n\s*\r?\n", text)
    cues: list[Cue] = []
    previous_full_text = ""
    for block in blocks:
        lines = [line.strip() for line in block.splitlines()]
        if not lines or lines[0].upper().startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        timing_index = next(
            (index for index, line in enumerate(lines) if TIMING_RE.match(line)),
            None,
        )
        if timing_index is None:
            continue
        match = TIMING_RE.match(lines[timing_index])
        assert match is not None
        full_text = clean_caption_text(" ".join(lines[timing_index + 1 :]))
        if not full_text:
            continue
        new_text = remove_rolling_overlap(previous_full_text, full_text)
        previous_full_text = full_text
        if not new_text:
            continue
        start = timestamp_to_seconds(match.group("start"))
        end = timestamp_to_seconds(match.group("end"))
        if end < start:
            raise YouTubeTranscriptError("VTT cue ends before it starts")
        if cues and new_text.casefold() == cues[-1].text.casefold():
            cues[-1].end = max(cues[-1].end, end)
        else:
            cues.append(Cue(start=start, end=end, text=new_text))
    if not cues:
        raise YouTubeTranscriptError("the selected VTT contains no usable text")
    return cues


def description_chapters(description: str, duration: float) -> list[dict[str, Any]]:
    starts: dict[float, str] = {}
    for match in DESCRIPTION_CHAPTER_RE.finditer(description or ""):
        try:
            start = timestamp_to_seconds(match.group("timestamp"))
        except YouTubeTranscriptError:
            continue
        title = match.group("title").strip()
        if 0 <= start <= duration and title:
            starts.setdefault(start, title)
    if len(starts) < 2:
        return []
    return [
        {"title": title, "start": start, "source": "description"}
        for start, title in sorted(starts.items())
    ]


def resolve_chapters(
    metadata: dict[str, Any], cues: list[Cue]
) -> list[dict[str, Any]]:
    duration = float(metadata.get("duration") or max(cue.end for cue in cues))
    raw = metadata.get("chapters") or []
    chapters = [
        {
            "title": chapter.get("title") or f"Chapter {index + 1}",
            "start": float(chapter.get("start_time") or 0),
            "source": "youtube",
        }
        for index, chapter in enumerate(raw)
        if isinstance(chapter, dict)
    ]
    if not chapters:
        chapters = description_chapters(metadata.get("description", ""), duration)
    chapters.sort(key=lambda chapter: chapter["start"])
    if not chapters:
        chapters = [{"title": "Full transcript", "start": 0.0, "source": "fallback"}]
    elif chapters[0]["start"] > 0:
        chapters.insert(
            0, {"title": "Introduction", "start": 0.0, "source": "inferred"}
        )
    normalized: list[dict[str, Any]] = []
    for index, chapter in enumerate(chapters):
        start = max(0.0, min(float(chapter["start"]), duration))
        end = (
            max(start, min(float(chapters[index + 1]["start"]), duration))
            if index + 1 < len(chapters)
            else duration
        )
        if end > start or index == len(chapters) - 1:
            normalized.append({**chapter, "start": start, "end": end})
    return normalized


def assign_cues(
    cues: list[Cue], chapters: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    groups = [{**chapter, "cues": []} for chapter in chapters]
    for cue in cues:
        midpoint = (cue.start + cue.end) / 2
        index = next(
            (
                position
                for position, chapter in enumerate(groups)
                if chapter["start"] <= midpoint < chapter["end"]
            ),
            len(groups) - 1,
        )
        groups[index]["cues"].append(cue)
    if sum(len(group["cues"]) for group in groups) != len(cues):
        raise YouTubeTranscriptError("not every subtitle cue was assigned to a chapter")
    return groups


def cues_to_paragraphs(
    cues: Iterable[Cue],
    *,
    target_words: int = 100,
    maximum_words: int = 160,
    paragraph_pause: float = 2.5,
) -> list[dict[str, Any]]:
    paragraphs: list[dict[str, Any]] = []
    selected: list[Cue] = []

    def flush() -> None:
        if not selected:
            return
        value = " ".join(cue.text for cue in selected)
        value = re.sub(r"\s+([,.;:!?])", r"\1", value)
        paragraphs.append(
            {
                "start": selected[0].start,
                "end": selected[-1].end,
                "text": re.sub(r"\s+", " ", value).strip(),
            }
        )
        selected.clear()

    previous_end: float | None = None
    for cue in cues:
        if selected and previous_end is not None and cue.start - previous_end >= paragraph_pause:
            flush()
        selected.append(cue)
        previous_end = cue.end
        text = " ".join(item.text for item in selected)
        words = len(text.split())
        if words >= maximum_words or (
            words >= target_words and re.search(r'[.!?]["\']?$', text.strip())
        ):
            flush()
    flush()
    return paragraphs


def canonical_video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def timestamp_url(video_id: str, seconds: float) -> str:
    return f"{canonical_video_url(video_id)}&t={max(0, int(seconds))}s"


def duration_value(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    whole_seconds, millis = divmod(milliseconds, 1000)
    return f"PT{whole_seconds}.{millis:03d}S"


def offset_value(seconds: float) -> str:
    return f"{max(0.0, float(seconds)):.3f}"


def publication_date(metadata: Mapping[str, Any]) -> str:
    raw = str(metadata.get("upload_date") or "").strip()
    if re.fullmatch(r"\d{8}", raw):
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw
    return ""


def caption_source(track: Mapping[str, str]) -> str:
    return "creator" if track.get("source") == "manual" else "automatic"


def transcript_metadata(
    metadata: dict[str, Any],
    track: dict[str, str],
    chapter_groups: list[dict[str, Any]],
) -> dict[str, str]:
    channel = str(metadata.get("channel") or metadata.get("uploader") or "")
    video_id = str(metadata.get("id") or "")
    duration = float(metadata.get("duration") or 0)
    chapter_sources = ",".join(
        dict.fromkeys(str(group.get("source") or "") for group in chapter_groups)
    )
    return {
        "caption_language": str(track["language"]),
        "caption_source": caption_source(track),
        "canonical_url": canonical_video_url(video_id),
        "channel": channel,
        "chapter_source": chapter_sources,
        "converter_kind": "extract-youtube-transcript",
        "converter_version": EXTRACTOR_VERSION,
        "duration_seconds": str(int(duration)),
        "published_at": publication_date(metadata),
        "source_kind": "youtube",
        "video_id": video_id,
    }


def render_html(
    metadata: dict[str, Any],
    track: dict[str, str],
    chapter_groups: list[dict[str, Any]],
) -> SemanticDocument:
    title = str(metadata.get("title") or "YouTube transcript")
    video_id = str(metadata.get("id") or "")
    if not video_id:
        raise YouTubeTranscriptError("metadata does not identify a YouTube video")

    chapter_ids = [
        f"chapter-{index:03d}"
        for index in range(1, len(chapter_groups) + 1)
    ]
    contents_items: list[HtmlNode] = []
    chapter_sections: list[HtmlNode] = []
    for chapter_index, (chapter, chapter_id) in enumerate(
        zip(chapter_groups, chapter_ids), start=1
    ):
        chapter_title = str(chapter.get("title") or f"Chapter {chapter_index}")
        contents_items.append(
            HtmlNode(
                "li",
                {"id": f"contents-item-{chapter_index:03d}"},
                (
                    HtmlNode(
                        "a",
                        {"href": f"#{chapter_id}"},
                        (
                            text_node(
                                f"{seconds_to_timestamp(float(chapter['start']))} "
                                f"{chapter_title}"
                            ),
                        ),
                    ),
                ),
            )
        )

        paragraph_nodes: list[HtmlNode] = []
        for paragraph_index, paragraph in enumerate(
            cues_to_paragraphs(chapter["cues"]), start=1
        ):
            start = float(paragraph["start"])
            end = float(paragraph["end"])
            paragraph_nodes.append(
                HtmlNode(
                    "p",
                    {
                        "id": (
                            f"transcript-{chapter_index:03d}-"
                            f"{paragraph_index:04d}-{int(round(start * 1000)):012d}"
                        ),
                        "data-start": offset_value(start),
                        "data-end": offset_value(end),
                    },
                    (
                        HtmlNode(
                            "a",
                            {"href": timestamp_url(video_id, start)},
                            (
                                HtmlNode(
                                    "time",
                                    {
                                        "datetime": duration_value(start),
                                        "data-start": offset_value(start),
                                        "data-end": offset_value(end),
                                    },
                                    (text_node(seconds_to_timestamp(start)),),
                                ),
                            ),
                        ),
                        text_node(" "),
                        text_node(str(paragraph["text"])),
                    ),
                )
            )
        chapter_sections.append(
            HtmlNode(
                "section",
                {"id": chapter_id},
                (
                    HtmlNode(
                        "h2",
                        {"id": f"{chapter_id}-heading"},
                        (text_node(f"{chapter_index}. {chapter_title}"),),
                    ),
                    *paragraph_nodes,
                ),
            )
        )

    content = (
        HtmlNode(
            "header",
            {"id": "video-header"},
            (HtmlNode("h1", {"id": "video-title"}, (text_node(title),)),),
        ),
        HtmlNode(
            "nav",
            {"id": "chapter-contents", "title": "Chapter contents"},
            (
                HtmlNode("h2", {"id": "contents-heading"}, (text_node("Contents"),)),
                HtmlNode("ol", {"id": "contents-list"}, tuple(contents_items)),
            ),
        ),
        *chapter_sections,
    )
    return build_semantic_document(
        title,
        content,
        lang=str(track["language"]).replace("_", "-"),
        metadata=transcript_metadata(metadata, track, chapter_groups),
    )


def existing_youtube_id(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return read_metadata(path.read_text(encoding="utf-8")).get("video_id")
    except (OSError, UnicodeError, StrategyValidationError):
        return None


def existing_output_for_video(output_root: Path, video_id: str) -> Path | None:
    if not output_root.is_dir():
        return None
    for candidate in sorted(
        output_root.glob("*.html"),
        key=lambda path: (path.name.casefold(), path.name),
    ):
        if existing_youtube_id(candidate) == video_id:
            return candidate
    return None


def output_path(output_root: Path, title: str, video_id: str) -> Path:
    existing = existing_output_for_video(output_root, video_id)
    if existing is not None:
        return existing
    candidate = output_root / f"{sanitize_filename(title)}.html"
    current_id = existing_youtube_id(candidate)
    if not candidate.exists() or current_id == video_id:
        return candidate
    stem = f"{sanitize_filename(title)} [{video_id}]"
    candidate = output_root / f"{stem}.html"
    counter = 2
    while candidate.exists() and existing_youtube_id(candidate) != video_id:
        candidate = output_root / f"{stem}-{counter}.html"
        counter += 1
    return candidate


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent), text=True
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path = Path(temporary)
        persisted = temporary_path.read_text(encoding="utf-8")
        if persisted != text:
            raise YouTubeTranscriptError("temporary HTML verification failed")
        verified = parse_semantic_html(persisted)
        if verified.canonical_document != text:
            raise YouTubeTranscriptError("temporary HTML is not canonical")
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def extract_youtube(url: str, output_root: Path) -> Path:
    if not is_youtube_url(url):
        raise YouTubeTranscriptError("input is not a supported YouTube URL")
    metadata = fetch_metadata(url)
    expected_id = video_id_from_url(url)
    if expected_id and metadata.get("id") != expected_id:
        raise YouTubeTranscriptError("metadata video ID does not match the URL")
    track = select_subtitle_track(metadata)
    with tempfile.TemporaryDirectory(prefix="youtube-transcript-") as temporary:
        vtt_path, downloaded_metadata = download_temporary_files(
            url, metadata, track, Path(temporary)
        )
        cues = parse_vtt(vtt_path)
        chapters = resolve_chapters(downloaded_metadata, cues)
        groups = assign_cues(cues, chapters)
        document = render_html(downloaded_metadata, track, groups)
        if not document.canonical_text.strip() or not any(
            cue.text in document.canonical_text for cue in cues
        ):
            raise YouTubeTranscriptError("semantic HTML transcript validation failed")
        destination = output_path(
            output_root.resolve(),
            str(downloaded_metadata.get("title") or metadata["id"]),
            str(metadata["id"]),
        )
        atomic_write(destination, document.canonical_document)
    return destination


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Convert YouTube captions and chapters into one canonical semantic "
            "HTML file."
        )
    )
    parser.add_argument("url", help="YouTube video URL")
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("youtube_documents"),
        help="Directory that receives the title-named semantic HTML file",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        destination = extract_youtube(args.url, args.output_root)
        print(destination.resolve())
        return 0
    except (OSError, StrategyValidationError, YouTubeTranscriptError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
