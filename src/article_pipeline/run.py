r"""Process one inbox file end to end.

Usage (one-off, without the watcher):
    uv run python -m article_pipeline.run path\to\my-idea.md
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import sys
import time
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage

REPO_ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("article_pipeline")


@dataclass
class Folders:
    root: Path

    @property
    def inbox(self) -> Path: return self.root / "inbox"
    @property
    def processing(self) -> Path: return self.root / "processing"
    @property
    def published(self) -> Path: return self.root / "published"
    @property
    def failed(self) -> Path: return self.root / "failed"

    def create(self) -> None:
        for p in (self.inbox, self.processing, self.published, self.failed):
            p.mkdir(parents=True, exist_ok=True)
        template = self.root / "_TEMPLATE.md"
        if not template.exists():
            shutil.copyfile(Path(__file__).with_name("template.md"), template)


def default_articles_dir() -> Path:
    return Path(os.getenv("ARTICLES_DIR") or Path.home() / "Projects" / "Articles").expanduser()


def setup_env_and_logging() -> None:
    load_dotenv(REPO_ROOT / ".env")
    load_dotenv()  # also allow a .env in the current folder
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
    for noisy in ("httpx", "httpcore", "anthropic", "langchain", "langgraph"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def check_keys(model_names: list[str]) -> None:
    needed = {m.split(":", 1)[0] for m in model_names}
    missing = [f"{p.upper()}_API_KEY" for p in needed if p in {"anthropic", "openai", "google"} and not os.getenv(f"{p.upper()}_API_KEY")]
    if missing:
        raise SystemExit(
            f"Missing {', '.join(missing)}. Open {REPO_ROOT / '.env'} in a text editor, paste your key after the = sign, save, and start again."
        )


def build_request(spec_dict: dict, sources_text: str) -> str:
    from article_pipeline.prompts import MODE_DESCRIPTIONS, research_request_template

    is_draft = spec_dict["mode"] == "draft"
    return research_request_template.format(
        title=spec_dict.get("title") or "(not decided yet)",
        audience=spec_dict["audience"],
        length_words=spec_dict["length_words"],
        mode_description=MODE_DESCRIPTIONS[spec_dict["mode"]],
        instructions=spec_dict.get("instructions") or "(none)",
        body_label="draft" if is_draft else "idea",
        body=spec_dict.get("body") or "(see title and sources)",
        sources=sources_text,
    )


async def generate(input_path: Path, folders: Folders) -> Path:
    """Run the full pipeline for one file already moved into processing/. Returns the output folder."""
    from article_pipeline.graph import article_graph, build_run_config
    from article_pipeline.output import write_outputs
    from article_pipeline.sources import fetch_sources, format_sources_for_prompt
    from article_pipeline.spec import load_spec

    spec = load_spec(input_path)
    spec_dict = spec.to_dict()
    log.info("Spec: mode=%s, depth=%s, ~%s words, %d link(s), web research %s",
             spec.mode, spec.depth, spec.length_words, len(spec.links), "on" if spec.web_search else "off")

    config = build_run_config(spec.depth)
    cfg = config["configurable"]
    check_keys([cfg["research_model"], cfg["final_report_model"], cfg["compression_model"]])

    # Relative file links are resolved against the inbox (where the user wrote them).
    sources = await fetch_sources(spec.links, base_dir=folders.inbox)
    if spec.links and not any(s.ok for s in sources) and not spec.body:
        raise RuntimeError("None of your links could be read and there is no idea or draft text to work from.")

    started = time.monotonic()
    log.info("Researching and writing with %s (this usually takes 3-15 minutes)...", cfg["final_report_model"])
    result = await article_graph.ainvoke(
        {
            "messages": [HumanMessage(content=build_request(spec_dict, format_sources_for_prompt(sources, 120_000)))],
            "spec": spec_dict,
            "seed_sources": format_sources_for_prompt(sources, 300_000),
        },
        config,
    )
    article = (result.get("article") or "").strip()
    if not article:
        raise RuntimeError("The writer returned an empty article.")

    out = write_outputs(
        folders.published, article, result.get("editor_notes") or "", spec_dict, sources,
        result.get("research_brief"), result.get("notes") or [],
    )
    log.info("Done in %.1f min -> %s", (time.monotonic() - started) / 60, out)
    return out


async def process_file(path: Path, folders: Folders) -> Path | None:
    """Move an inbox file through processing/ into published/ (or failed/). Never raises."""
    folders.create()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    working = folders.processing / path.name
    if working.exists():
        working = folders.processing / f"{path.stem}-{stamp}{path.suffix}"
    shutil.move(str(path), working)

    file_log = logging.FileHandler(working.with_suffix(".log"), encoding="utf-8")
    file_log.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s"))
    log.addHandler(file_log)
    log.info("=== %s ===", path.name)
    try:
        out = await generate(working, folders)
        log.removeHandler(file_log)
        file_log.close()
        shutil.move(str(working), out / f"input{working.suffix}")
        shutil.move(str(working.with_suffix(".log")), out / "run.log")
        return out
    except BaseException as exc:  # includes SystemExit from check_keys and Ctrl+C
        log.error("FAILED: %s", exc)
        log.debug(traceback.format_exc())
        log.removeHandler(file_log)
        file_log.close()
        target = folders.failed / f"{working.stem}-{stamp}"
        target.mkdir(parents=True, exist_ok=True)
        shutil.move(str(working), target / working.name)
        log_path = working.with_suffix(".log")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write("\n" + "".join(traceback.format_exception(exc)))
        shutil.move(str(log_path), target / "error.log")
        log.info("Moved to %s - fix the problem and drop the file back into inbox.", target)
        if isinstance(exc, KeyboardInterrupt):
            raise
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Turn one idea/draft file into a researched article.")
    parser.add_argument("file", type=Path, help="Markdown file (same format as _TEMPLATE.md)")
    parser.add_argument("--articles-dir", type=Path, default=None, help="Articles folder (default: ARTICLES_DIR or ~/Projects/Articles)")
    args = parser.parse_args()
    setup_env_and_logging()
    folders = Folders(args.articles_dir or default_articles_dir())
    folders.create()
    src = args.file.resolve()
    if src.parent != folders.inbox.resolve():  # copy outside files into the inbox first so nothing of yours is moved
        dest = folders.inbox / src.name
        shutil.copyfile(src, dest)
        src = dest
    out = asyncio.run(process_file(src, folders))
    sys.exit(0 if out else 1)


if __name__ == "__main__":
    main()
