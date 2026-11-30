"""Fetch the user's own research links (web pages, PDFs, YouTube videos, local files)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup
from markdownify import markdownify

log = logging.getLogger("article_pipeline")

MAX_CHARS_PER_SOURCE = 25_000
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
STRIP_TAGS = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "iframe"]


@dataclass
class SeedSource:
    ref: str              # URL or local path exactly as the user wrote it
    kind: str = "web"     # web | pdf | youtube | file
    title: str = ""
    text: str = ""
    error: str | None = None
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.text.strip())


def _clip(source: SeedSource, limit: int) -> SeedSource:
    if len(source.text) > limit:
        source.text = source.text[:limit].rstrip() + "\n\n[... truncated ...]"
        source.truncated = True
    return source


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def youtube_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        return parsed.path.lstrip("/").split("/")[0] or None
    if host in {"youtube.com", "music.youtube.com", "youtube-nocookie.com"}:
        if parsed.path == "/watch":
            return (parse_qs(parsed.query).get("v") or [None])[0]
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed", "v"}:
            return parts[1]
    return None


def _fmt_ts(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _youtube_transcript(video_id: str) -> str:
    from youtube_transcript_api import YouTubeTranscriptApi

    api = YouTubeTranscriptApi()
    try:
        fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB"])
    except Exception:
        # No English transcript: take whatever transcript exists.
        transcripts = list(api.list(video_id))
        if not transcripts:
            raise
        fetched = transcripts[0].fetch()

    lines: list[str] = []
    bucket: list[str] = []
    bucket_start = None
    for snippet in fetched:
        if bucket_start is None:
            bucket_start = snippet.start
        bucket.append(snippet.text.replace("\n", " ").strip())
        if snippet.start - bucket_start >= 60:  # one timestamped paragraph per ~minute
            lines.append(f"[{_fmt_ts(bucket_start)}] " + " ".join(bucket))
            bucket, bucket_start = [], None
    if bucket:
        lines.append(f"[{_fmt_ts(bucket_start or 0)}] " + " ".join(bucket))
    return "\n\n".join(lines)


async def _fetch_youtube(url: str, video_id: str, client: httpx.AsyncClient) -> SeedSource:
    source = SeedSource(ref=url, kind="youtube")
    try:
        resp = await client.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"})
        if resp.status_code == 200:
            data = resp.json()
            source.title = f"{data.get('title', '')} ({data.get('author_name', 'YouTube')})".strip()
    except (httpx.HTTPError, json.JSONDecodeError):
        pass
    try:
        source.text = await asyncio.to_thread(_youtube_transcript, video_id)
    except Exception as exc:  # library raises many specific error types
        source.error = f"No transcript available ({type(exc).__name__})"
    source.title = source.title or f"YouTube video {video_id}"
    return source


def _pdf_text(data: bytes) -> tuple[str, str]:
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        title = (doc.metadata or {}).get("title") or ""
        text = "\n\n".join(page.get_text() for page in doc)
    return title, text


def _html_text(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = og["content"]
    elif soup.title and soup.title.string:
        title = soup.title.string
    for tag in soup(STRIP_TAGS):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = markdownify(str(main), heading_style="ATX", strip=["img", "a"])
    return title.strip(), _tidy(text)


async def _fetch_web(url: str, client: httpx.AsyncClient) -> SeedSource:
    source = SeedSource(ref=url)
    try:
        resp = await client.get(url)
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        source.error = f"HTTP {exc.response.status_code}"
        return source
    except httpx.HTTPError as exc:
        source.error = f"Could not download ({type(exc).__name__})"
        return source

    ctype = resp.headers.get("content-type", "").lower()
    if "pdf" in ctype or urlparse(url).path.lower().endswith(".pdf"):
        source.kind = "pdf"
        try:
            source.title, source.text = await asyncio.to_thread(_pdf_text, resp.content)
        except Exception as exc:
            source.error = f"Could not read PDF ({type(exc).__name__})"
    elif "html" in ctype or "<html" in resp.text[:500].lower():
        source.title, source.text = _html_text(resp.text)
    else:
        source.text = _tidy(resp.text)
    source.title = source.title or urlparse(url).netloc
    if not source.error and len(source.text.strip()) < 200:
        source.error = "Page had almost no readable text (it may need a login or JavaScript)"
    return source


def _read_local(ref: str, base_dir: Path) -> SeedSource:
    path = Path(ref.removeprefix("file://")).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    source = SeedSource(ref=ref, kind="file", title=path.name)
    if not path.is_file():
        source.error = f"File not found: {path}"
        return source
    try:
        if path.suffix.lower() == ".pdf":
            title, text = _pdf_text(path.read_bytes())
            source.title, source.text = title or path.name, text
        elif path.suffix.lower() in {".html", ".htm"}:
            title, text = _html_text(path.read_text(encoding="utf-8", errors="replace"))
            source.title, source.text = title or path.name, text
        else:
            source.text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        source.error = f"Could not read file ({type(exc).__name__})"
    return source


async def fetch_one(ref: str, client: httpx.AsyncClient, base_dir: Path) -> SeedSource:
    if not re.match(r"^https?://", ref, re.I):
        source = await asyncio.to_thread(_read_local, ref, base_dir)
    elif vid := youtube_id(ref):
        source = await _fetch_youtube(ref, vid, client)
    else:
        source = await _fetch_web(ref, client)
    source.text = _tidy(source.text)
    return _clip(source, MAX_CHARS_PER_SOURCE)


async def fetch_sources(refs: list[str], base_dir: Path, client: httpx.AsyncClient | None = None) -> list[SeedSource]:
    """Fetch every link concurrently. Failures are recorded on the SeedSource, never raised."""
    if not refs:
        return []
    own_client = client is None
    client = client or httpx.AsyncClient(
        follow_redirects=True, timeout=httpx.Timeout(30.0), headers={"User-Agent": USER_AGENT}
    )
    try:
        results = await asyncio.gather(*(fetch_one(r, client, base_dir) for r in refs))
    finally:
        if own_client:
            await client.aclose()
    for s in results:
        if s.ok:
            log.info("  fetched %-7s %s (%s chars%s)", s.kind, s.ref, f"{len(s.text):,}", ", truncated" if s.truncated else "")
        else:
            log.warning("  FAILED  %-7s %s: %s", s.kind, s.ref, s.error)
    return list(results)


def format_sources_for_prompt(sources: list[SeedSource], char_budget: int | None = None) -> str:
    """Render fetched sources as numbered blocks (S1, S2...) for model prompts."""
    usable = [s for s in sources if s.ok]
    if not usable:
        return "(The author supplied no readable sources.)"
    per_source = None
    total = sum(len(s.text) for s in usable)
    if char_budget and total > char_budget:
        per_source = max(2_000, char_budget // len(usable))
    blocks = []
    for i, s in enumerate(usable, 1):
        text = s.text if per_source is None else s.text[:per_source] + "\n[... shortened ...]"
        blocks.append(f'<source id="S{i}" kind="{s.kind}" title="{s.title}" ref="{s.ref}">\n{text}\n</source>')
    return "\n\n".join(blocks)
