---
name: extract-youtube-transcript
description: Deterministically convert a YouTube video URL into one title-named canonical semantic HTML transcript using the best available English captions and YouTube or description chapters. Use when a YouTube transcript must become durable strategy input without retaining VTT, info JSON, transcript JSON, chapter files, video, or audio.
---

# Extract YouTube Transcript

Use `scripts/extract_youtube.py`. Do not download video or audio and do not ask
the model to parse, rewrite, summarize, or segment caption text.

## Standalone conversion

```bash
python3 scripts/extract_youtube.py "YOUTUBE_URL" \
  --output-root /path/to/youtube_documents
```

The command writes one `<video title>.html`. It downloads the selected VTT and
info JSON into an isolated temporary directory, constructs canonical
`semantic_html` in memory, validates it, writes atomically, and removes the
temporary directory.

Caption text and canonical HTML construction remain deterministic. Never send
VTT, provider metadata, or raw canonical HTML to a model.

## Rules

- Prefer creator-uploaded English captions over automatic English captions.
- Resolve chapters from YouTube metadata, then timestamped description lines,
  then one full-transcript fallback chapter.
- Preserve chapter order, caption order, readable paragraphs, and paragraph
  start timestamps.
- Keep title, channel, video ID, canonical URL, duration, caption language,
  caption source, and publication date in deterministic semantic metadata.
- Mark every result with `source_kind=youtube`,
  `converter_kind=extract-youtube-transcript`, and the script's explicit
  `converter_version`.
- Emit a linked chapter navigation, stable chapter sections, and timestamped
  transcript paragraphs whose linked `time` elements open the exact video time.
- Never retain VTT, info JSON, transcript JSON, per-chapter files, video, or
  audio.
- If captions are unavailable or validation fails, report the failure and leave
  no partial HTML or sidecars.
- When the Strategy Intelligence builder receives a YouTube URL, let its
  deterministic router invoke this converter automatically.
