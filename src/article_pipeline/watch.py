"""Watch the inbox folder and turn every new idea/draft file into a published article.

Start it with  article-watcher.bat  (double-click), or:
    uv run python -m article_pipeline.watch
Stop it with Ctrl+C or by closing the window.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from watchfiles import Change, awatch

from article_pipeline.run import (
    Folders,
    check_keys,
    default_articles_dir,
    log,
    process_file,
    setup_env_and_logging,
)

ACCEPTED_SUFFIXES = {".md", ".txt", ".markdown"}


def is_candidate(path: Path) -> bool:
    return (
        path.is_file()
        and path.suffix.lower() in ACCEPTED_SUFFIXES
        and not path.name.startswith(("_", ".", "~"))
    )


async def wait_until_stable(path: Path, quiet_seconds: float = 2.0, timeout: float = 60.0) -> bool:
    """Wait until the file stops changing (editors and sync tools write in several steps)."""
    last = None
    waited = 0.0
    while waited < timeout:
        if not path.exists():
            return False
        stat = path.stat()
        current = (stat.st_size, stat.st_mtime_ns)
        if current == last and stat.st_size > 0:
            return True
        last = current
        await asyncio.sleep(quiet_seconds)
        waited += quiet_seconds
    return path.exists()


async def worker(queue: asyncio.Queue[Path], folders: Folders) -> None:
    while True:
        path = await queue.get()
        try:
            if path.exists() and await wait_until_stable(path):
                await process_file(path, folders)
                log.info("Waiting for the next file in %s", folders.inbox)
        finally:
            queue.task_done()


async def watch(folders: Folders) -> None:
    folders.create()
    queue: asyncio.Queue[Path] = asyncio.Queue()
    queued: set[Path] = set()

    def enqueue(path: Path) -> None:
        key = path.resolve()
        if key not in queued:
            queued.add(key)
            queue.put_nowait(path)

    for existing in sorted(folders.inbox.iterdir()):  # files dropped while the watcher was off
        if is_candidate(existing):
            enqueue(existing)

    task = asyncio.create_task(worker(queue, folders))
    log.info("Watching %s  (drop a .md file there; see _TEMPLATE.md in %s)", folders.inbox, folders.root)
    try:
        async for changes in awatch(folders.inbox, recursive=False, debounce=1500):
            for change, raw in changes:
                path = Path(raw)
                if change in (Change.added, Change.modified) and is_candidate(path):
                    enqueue(path)
            queued.intersection_update({p.resolve() for p in folders.inbox.iterdir()})
    finally:
        task.cancel()


def main() -> None:
    parser = argparse.ArgumentParser(description="Watch the inbox folder and write articles automatically.")
    parser.add_argument("--articles-dir", type=Path, default=None, help="Articles folder (default: ARTICLES_DIR or ~/Projects/Articles)")
    args = parser.parse_args()
    setup_env_and_logging()

    from article_pipeline.graph import build_run_config

    cfg = build_run_config("standard")["configurable"]
    check_keys([cfg["research_model"], cfg["final_report_model"], cfg["compression_model"]])
    folders = Folders(args.articles_dir or default_articles_dir())
    try:
        asyncio.run(watch(folders))
    except KeyboardInterrupt:
        log.info("Stopped.")


if __name__ == "__main__":
    main()
