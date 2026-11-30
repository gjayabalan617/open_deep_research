"""Offline tests for the article pipeline (no API keys or network needed).

Run with:  uv run pytest tests/test_article_pipeline.py -q
"""

import asyncio
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage

from article_pipeline import graph as graph_mod
from article_pipeline import run as run_mod
from article_pipeline.output import render_html, slugify, write_outputs
from article_pipeline.prompts import EDITOR_NOTES_MARKER
from article_pipeline.sources import (
    SeedSource,
    fetch_sources,
    format_sources_for_prompt,
    youtube_id,
)
from article_pipeline.spec import SpecError, parse_spec

FAKE_ARTICLE = f"""# Small Models, Big Wins

Enterprises are quietly swapping giant models for small ones [1].

## Why it matters

Costs fall sharply [2].

## Sources

1. [1] Example page - https://example.com/a (author's source)
2. [2] Report - https://example.com/r.pdf

{EDITOR_NOTES_MARKER}
- Tightened the opening.
- Could not verify the 40% figure; removed it.
"""


# ---------- spec ----------

def test_parse_spec_idea_with_header():
    text = "---\ntitle: Hello\nlength: 900 words\ndepth: quick\nlinks:\n  - https://a.com\n  - https://a.com\n---\nShort idea."
    spec = parse_spec(text, Path("x.md"))
    assert spec.title == "Hello" and spec.length_words == 900 and spec.depth == "quick"
    assert spec.links == ["https://a.com"]  # de-duplicated
    assert spec.mode == "idea" and spec.web_search is True


def test_parse_spec_auto_draft_and_no_header():
    spec = parse_spec("word " * 400, Path("d.md"))
    assert spec.mode == "draft" and spec.length_words == 1500


def test_template_parses():
    template = Path(run_mod.__file__).with_name("template.md").read_text(encoding="utf-8")
    spec = parse_spec(template, Path("_TEMPLATE.md"))
    assert spec.length_words == 1500 and len(spec.links) == 3 and spec.instructions


@pytest.mark.parametrize("text,msg", [
    ("---\nlength: lots\n---\nx", "length"),
    ("---\ndepth: extreme\n---\nx", "depth"),
    ("---\nweb_search: maybe\n---\nx", "web_search"),
    ("---\ntitle:\n---\n", "empty"),
])
def test_parse_spec_errors(text, msg):
    with pytest.raises(SpecError, match=msg):
        parse_spec(text, Path("bad.md"))


# ---------- sources ----------

@pytest.mark.parametrize("url,vid", [
    ("https://www.youtube.com/watch?v=abc123&t=5", "abc123"),
    ("https://youtu.be/xyz789?si=1", "xyz789"),
    ("https://youtube.com/shorts/sh0rt", "sh0rt"),
    ("https://example.com/watch?v=no", None),
])
def test_youtube_id(url, vid):
    assert youtube_id(url) == vid


def test_fetch_sources_web_local_and_failures(tmp_path):
    page = "<html><head><title>T</title></head><body><nav>menu</nav><article><h1>Big</h1>" + "<p>Useful text. </p>" * 50 + "</article><script>x()</script></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok":
            return httpx.Response(200, html=page)
        return httpx.Response(404)

    (tmp_path / "notes.txt").write_text("my interview notes " * 30, encoding="utf-8")
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    refs = ["https://site.test/ok", "https://site.test/missing", "notes.txt", "nope.txt"]
    results = asyncio.run(fetch_sources(refs, tmp_path, client=client))
    ok, missing, local, absent = results
    assert ok.ok and ok.title == "T" and "Useful text" in ok.text and "menu" not in ok.text and "x()" not in ok.text
    assert missing.error == "HTTP 404"
    assert local.ok and local.kind == "file"
    assert absent.error.startswith("File not found")
    prompt = format_sources_for_prompt(results)
    assert 'id="S1"' in prompt and 'id="S2"' in prompt and "missing" not in prompt


# ---------- output ----------

def test_split_and_write_outputs(tmp_path):
    article, notes = graph_mod.split_editor_notes(FAKE_ARTICLE)
    assert article.endswith("r.pdf") and "40%" in notes
    spec = parse_spec("---\ntitle: X\n---\nidea", tmp_path / "x.md").to_dict()
    sources = [SeedSource(ref="https://example.com/a", title="Example", text="t"), SeedSource(ref="https://bad", error="HTTP 403")]
    folder = write_outputs(tmp_path, article, notes, spec, sources, "brief", ["finding one"])
    assert folder.name.endswith("small-models-big-wins")
    html = (folder / "article.html").read_text(encoding="utf-8")
    assert "<h1>Small Models, Big Wins</h1>" in html and 'class="meta"' in html and 'id="sources"' in html
    assert "FAILED - HTTP 403" in (folder / "editor_notes.md").read_text(encoding="utf-8")
    assert {p.name for p in folder.iterdir()} == {"article.md", "article.html", "editor_notes.md", "research.md"}
    # a second article with the same title must not overwrite the first
    assert write_outputs(tmp_path, article, notes, spec, [], None, []) != folder


def test_slugify_and_html_escaping():
    assert slugify("Hello, World! AI & You") == "hello-world-ai-you"
    assert "&lt;script&gt;" in render_html("# A\n\nx", "<script>", "meta")


# ---------- end to end (fake model, no web research) ----------

class FakeModel:
    def __init__(self):
        self.prompts = []

    def with_config(self, _config):
        return self

    async def ainvoke(self, messages):
        self.prompts.append(messages[0].content)
        return AIMessage(content=FAKE_ARTICLE)


def test_process_file_end_to_end(tmp_path, monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(graph_mod, "configurable_model", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    folders = run_mod.Folders(tmp_path / "Articles")
    folders.create()
    assert (folders.root / "_TEMPLATE.md").exists()

    inbox_file = folders.inbox / "my-idea.md"
    inbox_file.write_text("---\ntitle: Small models\nweb_search: false\nlinks:\n  - notes.txt\n---\nMy angle: cheaper and faster.", encoding="utf-8")
    (folders.inbox / "notes.txt").write_text("Interview: costs dropped a lot. " * 20, encoding="utf-8")

    out = asyncio.run(run_mod.process_file(inbox_file, folders))
    assert out is not None and out.parent == folders.published
    assert {p.name for p in out.iterdir()} >= {"article.md", "article.html", "editor_notes.md", "research.md", "input.md", "run.log"}
    assert not inbox_file.exists() and not any(folders.processing.iterdir())
    prompt = fake.prompts[0]
    assert "Interview: costs dropped" in prompt and "My angle: cheaper and faster." in prompt and "Small models" in prompt


def test_process_file_failure_goes_to_failed(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(run_mod, "REPO_ROOT", tmp_path)
    folders = run_mod.Folders(tmp_path / "Articles")
    folders.create()
    f = folders.inbox / "no-key.md"
    f.write_text("an idea", encoding="utf-8")
    assert asyncio.run(run_mod.process_file(f, folders)) is None
    failed = list(folders.failed.iterdir())
    assert len(failed) == 1 and (failed[0] / "no-key.md").exists()
    assert "ANTHROPIC_API_KEY" in (failed[0] / "error.log").read_text(encoding="utf-8")


def test_web_research_route_and_config():
    assert graph_mod.route_start({"spec": {"web_search": True}}) == "write_research_brief"
    assert graph_mod.route_start({"spec": {"web_search": False}}) == "article_writer"
    cfg = graph_mod.build_run_config("deep")["configurable"]
    assert cfg["allow_clarification"] is False and cfg["search_api"] == "anthropic"
    assert cfg["max_concurrent_research_units"] == 5
    from open_deep_research.utils import get_model_token_limit
    assert get_model_token_limit(cfg["final_report_model"]) == 200000


# ---------- web-research path (scripted fake model) ----------

class ScriptedResearchModel:
    """Stands in for Claude inside the upstream research graph: one research task, then done."""

    def __init__(self, mode=None):
        self.mode = mode

    def with_structured_output(self, schema):
        return ScriptedResearchModel("structured")

    def bind_tools(self, tools):
        names = {getattr(t, "name", None) or getattr(t, "__name__", None) for t in tools}
        return ScriptedResearchModel("supervisor" if "ConductResearch" in names else "researcher")

    def with_retry(self, **kwargs):
        return self

    def with_config(self, config):
        return self

    async def ainvoke(self, messages):
        from open_deep_research.state import ResearchQuestion

        if self.mode == "structured":
            return ResearchQuestion(research_brief="BRIEF: small models")
        if self.mode == "supervisor":
            if not any(getattr(m, "type", "") == "tool" for m in messages):
                return AIMessage(content="", tool_calls=[{"name": "ConductResearch", "args": {"research_topic": "costs"}, "id": "c1"}])
            return AIMessage(content="", tool_calls=[{"name": "ResearchComplete", "args": {}, "id": "c2"}])
        if self.mode == "researcher":
            return AIMessage(content="done searching")
        return AIMessage(content="FINDING: costs fell 5x (https://example.com/x)")


def test_research_path_reaches_writer(monkeypatch):
    import open_deep_research.deep_researcher as dr

    writer = FakeModel()
    monkeypatch.setattr(dr, "configurable_model", ScriptedResearchModel())
    monkeypatch.setattr(graph_mod, "configurable_model", writer)
    state = {
        "messages": [("user", "write about small models")],
        "spec": {"web_search": True, "mode": "idea", "length_words": 800},
        "seed_sources": '<source id="S1">AUTHOR SOURCE</source>',
    }
    result = asyncio.run(graph_mod.article_graph.ainvoke(state, graph_mod.build_run_config("quick")))
    prompt = writer.prompts[0]
    assert "FINDING: costs fell 5x" in prompt and "BRIEF: small models" in prompt and "AUTHOR SOURCE" in prompt
    assert result["article"].startswith("# Small Models")
