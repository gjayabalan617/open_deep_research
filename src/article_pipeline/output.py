"""Write a finished article to disk as Markdown + styled HTML + supporting files."""

from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path

from markdown_it import MarkdownIt

from article_pipeline.sources import SeedSource

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; --fg:#1d1d1f; --muted:#6b6b70; --bg:#fdfdfc; --rule:#e4e4e2; --link:#1a5fb4; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --fg:#ececec; --muted:#a0a0a6; --bg:#18181a; --rule:#333; --link:#8ab4f8; }} }}
  body {{ background:var(--bg); color:var(--fg); margin:0; font:18px/1.7 Georgia, "Times New Roman", serif; }}
  main {{ max-width: 42rem; margin: 0 auto; padding: 3rem 1.25rem 5rem; }}
  h1 {{ font: 700 2.3rem/1.2 system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0 0 .5rem; }}
  h2 {{ font: 650 1.45rem/1.3 system-ui, -apple-system, "Segoe UI", sans-serif; margin: 2.5rem 0 .75rem; }}
  h3 {{ font: 650 1.15rem/1.3 system-ui, -apple-system, "Segoe UI", sans-serif; margin: 2rem 0 .5rem; }}
  .meta {{ color: var(--muted); font: 14px/1.4 system-ui, sans-serif; margin-bottom: 2rem; }}
  a {{ color: var(--link); }}
  blockquote {{ border-left: 3px solid var(--rule); margin: 1.5rem 0; padding: .1rem 1.2rem; color: var(--muted); }}
  table {{ border-collapse: collapse; width: 100%; font: 15px/1.5 system-ui, sans-serif; margin: 1.5rem 0; }}
  th, td {{ border-bottom: 1px solid var(--rule); padding: .5rem .6rem; text-align: left; vertical-align: top; }}
  code {{ font-size: .9em; }}
  hr {{ border: 0; border-top: 1px solid var(--rule); margin: 2.5rem 0; }}
  h2#sources ~ ol, h2#sources ~ ul, h2#sources ~ p {{ font: 14px/1.6 system-ui, sans-serif; color: var(--muted); word-break: break-word; }}
</style>
</head>
<body><main>
{body}
</main></body>
</html>
"""


def slugify(text: str, max_len: int = 60) -> str:
    text = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
    text = re.sub(r"[\s_-]+", "-", text).strip("-")
    return text[:max_len].rstrip("-") or "article"


def article_title(article_md: str, fallback: str) -> str:
    match = re.search(r"^#\s+(.+)$", article_md, re.M)
    return match.group(1).strip() if match else fallback


def render_html(article_md: str, title: str, meta_line: str) -> str:
    md = MarkdownIt("commonmark", {"linkify": False, "typographer": True}).enable(["table", "strikethrough"])
    body = md.render(article_md)
    # id on the Sources heading so its list can be styled smaller
    body = re.sub(r"<h2>Sources</h2>", '<h2 id="sources">Sources</h2>', body, count=1)
    # place the meta line right after the title
    meta = f'<p class="meta">{html.escape(meta_line)}</p>'
    body = body.replace("</h1>", "</h1>\n" + meta, 1) if "</h1>" in body else meta + body
    return HTML_TEMPLATE.format(title=html.escape(title), body=body)


def unique_folder(parent: Path, name: str) -> Path:
    folder = parent / name
    n = 2
    while folder.exists():
        folder = parent / f"{name}-{n}"
        n += 1
    return folder


def write_outputs(
    published_dir: Path,
    article_md: str,
    editor_notes: str,
    spec: dict,
    sources: list[SeedSource],
    research_brief: str | None,
    research_notes: list[str],
) -> Path:
    """Create published/<date>-<slug>/ with every output file and return the folder."""
    title = article_title(article_md, spec.get("title") or Path(spec["source_file"]).stem)
    now = datetime.now()
    folder = unique_folder(published_dir, f"{now:%Y-%m-%d}-{slugify(title)}")
    folder.mkdir(parents=True)

    words = len(re.split(r"^##\s+Sources\s*$", article_md, flags=re.M)[0].split())
    meta_line = f"{now:%B %d, %Y}  ·  {words:,} words  ·  about {max(1, round(words / 230))} min read"

    (folder / "article.md").write_text(article_md + "\n", encoding="utf-8")
    (folder / "article.html").write_text(render_html(article_md, title, meta_line), encoding="utf-8")

    notes_md = ["# Editor notes", "", editor_notes or "_No notes._", "", "## Your sources", ""]
    for s in sources:
        status = "used" if s.ok else f"FAILED - {s.error}"
        extra = " (truncated to fit)" if s.truncated else ""
        notes_md.append(f"- **{s.title or s.ref}** ({s.kind}): {s.ref} - {status}{extra}")
    if not sources:
        notes_md.append("_None supplied._")
    notes_md += ["", "## Run settings", "", f"- Mode: {spec.get('mode')}", f"- Depth: {spec.get('depth')}",
                 f"- Web research: {'on' if spec.get('web_search', True) else 'off'}", f"- Target length: {spec.get('length_words')} words",
                 f"- Actual length: {words} words"]
    (folder / "editor_notes.md").write_text("\n".join(notes_md) + "\n", encoding="utf-8")

    research = ["# Research brief", "", research_brief or "_No web research for this article._", ""]
    if research_notes:
        research += ["# Research findings", ""] + [n.strip() + "\n\n---\n" for n in research_notes]
    (folder / "research.md").write_text("\n".join(research) + "\n", encoding="utf-8")
    return folder
