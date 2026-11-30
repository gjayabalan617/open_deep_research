"""LangGraph workflow: (research brief -> deep research) -> article writer.

Reuses the research brief and supervisor/researcher subgraph from open_deep_research
unchanged, and swaps the final report step for an article writer that also sees the
author's own sources and draft.
"""

from __future__ import annotations

import os
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from article_pipeline.prompts import (
    EDITOR_NOTES_MARKER,
    MODE_INSTRUCTIONS,
    article_writer_prompt,
)
from open_deep_research.configuration import Configuration
from open_deep_research.deep_researcher import (
    configurable_model,
    supervisor_subgraph,
    write_research_brief,
)
from open_deep_research.state import AgentState
from open_deep_research.utils import (
    get_api_key_for_model,
    get_model_token_limit,
    get_today_str,
    is_token_limit_exceeded,
)

DEFAULT_MODEL = "anthropic:claude-sonnet-5-5"
DEFAULT_FAST_MODEL = "anthropic:claude-haiku-5-5"

# Research effort per depth setting. Higher = more web searches, more cost, better coverage.
DEPTH_SETTINGS = {
    "quick": {"max_concurrent_research_units": 2, "max_researcher_iterations": 2, "max_react_tool_calls": 4},
    "standard": {"max_concurrent_research_units": 3, "max_researcher_iterations": 4, "max_react_tool_calls": 6},
    "deep": {"max_concurrent_research_units": 5, "max_researcher_iterations": 6, "max_react_tool_calls": 10},
}


class ArticleState(AgentState):
    """AgentState plus the article spec, the author's sources and the finished article."""

    spec: dict
    seed_sources: str
    article: str | None
    editor_notes: str | None


def build_run_config(depth: str, search_api: str = "anthropic") -> RunnableConfig:
    """Configuration for one article run. Models can be changed in .env (ARTICLE_* variables)."""
    research_model = os.getenv("ARTICLE_RESEARCH_MODEL", DEFAULT_MODEL)
    return {
        "configurable": {
            "allow_clarification": False,  # unattended runs must never stop to ask a question
            "search_api": os.getenv("ARTICLE_SEARCH_API", search_api),
            "research_model": research_model,
            "research_model_max_tokens": 10_000,
            "compression_model": os.getenv("ARTICLE_COMPRESSION_MODEL", research_model),
            "compression_model_max_tokens": 8_192,
            "summarization_model": os.getenv("ARTICLE_FAST_MODEL", DEFAULT_FAST_MODEL),
            "final_report_model": os.getenv("ARTICLE_WRITER_MODEL", DEFAULT_MODEL),
            "final_report_model_max_tokens": int(os.getenv("ARTICLE_WRITER_MAX_TOKENS", "16000")),
            **DEPTH_SETTINGS[depth],
        },
        "recursion_limit": 100,
    }


def route_start(state: ArticleState) -> Literal["write_research_brief", "article_writer"]:
    """Skip web research entirely when the author set web_search: false."""
    return "write_research_brief" if state["spec"].get("web_search", True) else "article_writer"


def split_editor_notes(text: str) -> tuple[str, str]:
    if EDITOR_NOTES_MARKER in text:
        article, notes = text.split(EDITOR_NOTES_MARKER, 1)
        return article.strip(), notes.strip()
    return text.strip(), ""


def _content_text(message) -> str:
    content = message.content
    if isinstance(content, list):  # Anthropic can return content blocks
        return "".join(block.get("text", "") for block in content if isinstance(block, dict))
    return str(content)


async def article_writer(state: ArticleState, config: RunnableConfig):
    """Write the article from the author's text, the author's sources and the research notes."""
    spec = state["spec"]
    configurable = Configuration.from_runnable_config(config)
    writer_config = {
        "model": configurable.final_report_model,
        "max_tokens": configurable.final_report_model_max_tokens,
        "api_key": get_api_key_for_model(configurable.final_report_model, config),
        "tags": ["langsmith:nostream"],
    }

    findings = "\n\n".join(state.get("notes", [])) or "(No additional web research was done for this article.)"
    sources = state.get("seed_sources") or "(The author supplied no sources.)"
    is_draft = spec.get("mode") == "draft"

    last_error: Exception | None = None
    for attempt in range(4):
        prompt = article_writer_prompt.format(
            date=get_today_str(),
            title=spec.get("title") or "(choose a strong title)",
            audience=spec.get("audience"),
            tone=spec.get("tone"),
            length_words=spec.get("length_words"),
            language=spec.get("language") or "the same language as the author's text",
            instructions=spec.get("instructions") or "(none)",
            mode_instructions=MODE_INSTRUCTIONS["draft" if is_draft else "idea"],
            body_label="draft" if is_draft else "idea",
            body=spec.get("body") or "(no text - work from the title and sources)",
            research_brief=state.get("research_brief") or "(none)",
            sources=sources,
            findings=findings,
            editor_marker=EDITOR_NOTES_MARKER,
        )
        try:
            response = await configurable_model.with_config(writer_config).ainvoke([HumanMessage(content=prompt)])
            article, notes = split_editor_notes(_content_text(response))
            return {"article": article, "editor_notes": notes, "messages": [AIMessage(content=article)]}
        except Exception as exc:  # shrink the inputs and retry only on context-length errors
            last_error = exc
            if not is_token_limit_exceeded(exc, configurable.final_report_model):
                raise
            limit_chars = (get_model_token_limit(configurable.final_report_model) or 200_000) * 3
            keep = int(limit_chars * (0.8 ** (attempt + 1)))
            findings = findings[: keep // 2]
            sources = sources[: keep // 2]
    raise RuntimeError(f"Article too large for the writer model even after shortening: {last_error}")


builder = StateGraph(ArticleState)
builder.add_node("write_research_brief", write_research_brief)  # goes to research_supervisor via Command
builder.add_node("research_supervisor", supervisor_subgraph)
builder.add_node("article_writer", article_writer)
builder.add_conditional_edges(START, route_start, ["write_research_brief", "article_writer"])
builder.add_edge("research_supervisor", "article_writer")
builder.add_edge("article_writer", END)

article_graph = builder.compile()
