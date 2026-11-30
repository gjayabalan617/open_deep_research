"""Parse an inbox file (YAML front matter + idea or draft body) into an ArticleSpec."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

FRONT_MATTER = re.compile(r"^﻿?\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)

VALID_DEPTHS = ("quick", "standard", "deep")
VALID_MODES = ("idea", "draft")
DRAFT_WORD_THRESHOLD = 300


class SpecError(ValueError):
    """Raised when an inbox file cannot be understood."""


@dataclass
class ArticleSpec:
    body: str
    source_file: Path
    title: str | None = None
    audience: str = "an informed general reader"
    tone: str = "clear, engaging and authoritative"
    length_words: int = 1500
    mode: str = "idea"
    links: list[str] = field(default_factory=list)
    web_search: bool = True
    depth: str = "standard"
    instructions: str = ""
    language: str | None = None

    @property
    def is_draft(self) -> bool:
        return self.mode == "draft"

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "audience": self.audience,
            "tone": self.tone,
            "length_words": self.length_words,
            "mode": self.mode,
            "links": list(self.links),
            "web_search": self.web_search,
            "depth": self.depth,
            "instructions": self.instructions,
            "language": self.language,
            "body": self.body,
            "source_file": str(self.source_file),
        }


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "yes", "on", "1"}:
        return True
    if isinstance(value, str) and value.strip().lower() in {"false", "no", "off", "0"}:
        return False
    raise SpecError(f"'{name}' must be true or false, got {value!r}")


def _as_links(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise SpecError("'links' must be a list of URLs (one per line, each starting with '- ')")
    links: list[str] = []
    for item in value:
        if isinstance(item, dict):  # allow "- url: https://..." style
            item = item.get("url") or next(iter(item.values()), None)
        if item is None:
            continue
        text = str(item).strip()
        if text and text not in links:
            links.append(text)
    return links


def parse_spec(text: str, source_file: Path) -> ArticleSpec:
    """Parse an inbox file's text into an ArticleSpec."""
    meta: dict[str, Any] = {}
    body = text
    match = FRONT_MATTER.match(text)
    if match:
        try:
            loaded = yaml.safe_load(match.group(1)) or {}
        except yaml.YAMLError as exc:
            raise SpecError(f"The header between the --- lines is not valid YAML: {exc}") from exc
        if not isinstance(loaded, dict):
            raise SpecError("The header between the --- lines must be 'key: value' lines")
        meta = {str(k).strip().lower(): v for k, v in loaded.items()}
        body = text[match.end():]
    body = body.strip()

    links = _as_links(meta.get("links") or meta.get("sources"))
    if not body and not links and not meta.get("title"):
        raise SpecError("The file is empty: write an idea or a draft below the header")

    length = meta.get("length", meta.get("length_words", 1500))
    try:
        length_words = int(str(length).lower().replace("words", "").replace(",", "").strip())
    except ValueError as exc:
        raise SpecError(f"'length' must be a number of words, got {length!r}") from exc
    if not 150 <= length_words <= 8000:
        raise SpecError("'length' must be between 150 and 8000 words")

    word_count = len(body.split())
    mode = str(meta.get("mode") or "").strip().lower()
    if not mode or mode == "auto":
        mode = "draft" if word_count >= DRAFT_WORD_THRESHOLD else "idea"
    if mode not in VALID_MODES:
        raise SpecError(f"'mode' must be one of {', '.join(VALID_MODES)} or auto")

    depth = str(meta.get("depth") or "standard").strip().lower()
    if depth not in VALID_DEPTHS:
        raise SpecError(f"'depth' must be one of {', '.join(VALID_DEPTHS)}")

    title = meta.get("title")
    return ArticleSpec(
        body=body,
        source_file=source_file,
        title=str(title).strip() if title else None,
        audience=str(meta.get("audience") or ArticleSpec.audience),
        tone=str(meta.get("tone") or ArticleSpec.tone),
        length_words=length_words,
        mode=mode,
        links=links,
        web_search=_as_bool(meta.get("web_search", True), "web_search"),
        depth=depth,
        instructions=str(meta.get("instructions") or meta.get("notes") or "").strip(),
        language=str(meta["language"]).strip() if meta.get("language") else None,
    )


def load_spec(path: Path) -> ArticleSpec:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_spec(text, path)
