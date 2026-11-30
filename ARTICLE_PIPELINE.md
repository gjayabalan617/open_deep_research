# Article pipeline: idea or draft → researched article in a folder

Drop a Markdown file with your idea (or a full draft) and your research links into an **inbox** folder.
A watcher picks it up, reads your links, researches the gaps on the web with Claude, writes the article, and saves
a ready-to-read **HTML** page plus **Markdown** in a **published** folder.

```
C:\Users\<you>\Projects\Articles\
  _TEMPLATE.md     copy this to start a new article
  inbox\           drop your .md file here
  processing\      the file sits here while it is being worked on
  published\
     2026-11-30-why-small-models-win\
        article.html     open this to read the article
        article.md       same article as Markdown (for editing or posting)
        editor_notes.md  what was changed, claims that could not be verified, links that failed
        research.md      the research brief and raw findings
        input.md         your original file
        run.log          what happened during the run
  failed\          a file that could not be processed, with error.log explaining why
```

## How it works

1. **Your links first.** Web pages, PDFs, YouTube videos (via their transcripts) and files you put next to your
   inbox file are downloaded and treated as primary sources.
2. **Research the gaps** (unless `web_search: false`). The Open Deep Research supervisor and researchers
   (unchanged upstream code) use Claude's built-in web search to verify claims, fill gaps and find counterpoints.
3. **Write the article.** A writer step (replacing upstream's "final report") writes for your audience, tone and length,
   cites sources inline as [1], [2], marks your own sources in the Sources list, and keeps your voice in draft mode.

Code: `src/article_pipeline/` (graph, sources, spec, output, run, watch). Upstream files are untouched apart from one
line in `utils.py` that tells the token-limit helper about newer Claude models.

## One-time setup (Windows)

1. Get the code and install it (from `C:\Users\<you>\Projects\open_deep_research` in PowerShell):
   ```powershell
   git fetch origin
   git checkout article-pipeline
   uv sync
   ```
2. Put your Anthropic key in `.env` (create it with `copy .env.example .env` if missing):
   `ANTHROPIC_API_KEY=sk-ant-...`
3. Web search must be enabled for your organization in the Anthropic Console (it is an admin setting).
   Without it, set `web_search: false` in your files, or set `ARTICLE_SEARCH_API=tavily` and add a `TAVILY_API_KEY`.

## Daily use

- Double-click **`article-watcher.bat`** in the repo folder. Leave the window open.
- Copy `Articles\_TEMPLATE.md`, fill it in, save it into `Articles\inbox\`.
- A few minutes later, open `Articles\published\<date>-<title>\article.html`.

One-off run without the watcher: `uv run python -m article_pipeline.run C:\path\to\my-idea.md`

## The input file

```markdown
---
title: Why small language models are winning in the enterprise
audience: CTOs at mid-size companies
tone: practical, no hype
length: 1500          # words
mode: auto            # idea | draft | auto (draft if the text below is 300+ words)
depth: standard       # quick | standard | deep
web_search: true      # false = only use your links
instructions: Include one cost comparison. End with three takeaways.
links:
  - https://example.com/article
  - https://www.youtube.com/watch?v=VIDEO_ID
  - notes/interview.txt
---

Your idea or your full draft goes here.
```

Only the text below the header is required. Files starting with `_` or `.` in the inbox are ignored.

## Cost and time

Each run makes many Claude calls. `depth` controls how much web research happens:

| depth    | parallel researchers | supervisor rounds | searches per researcher step |
|----------|---------------------|-------------------|-----------------------------|
| quick    | 2                   | 2                 | up to 4                     |
| standard | 3                   | 4                 | up to 6                     |
| deep     | 5                   | 6                 | up to 10                    |

Start with `quick` to see the cost on your Anthropic usage page, then move up. `web_search: false` is cheapest.

## Settings (`.env`, all optional)

| Variable | Default |
|---|---|
| `ARTICLES_DIR` | `C:\Users\<you>\Projects\Articles` |
| `ARTICLE_RESEARCH_MODEL` | `anthropic:claude-sonnet-5-5` |
| `ARTICLE_WRITER_MODEL` | `anthropic:claude-sonnet-5-5` |
| `ARTICLE_FAST_MODEL` | `anthropic:claude-haiku-5-5` |
| `ARTICLE_SEARCH_API` | `anthropic` (`tavily`, `openai`, `none` also work) |
| `ARTICLE_WRITER_MAX_TOKENS` | `16000` |

## Tests

`uv run pytest tests/test_article_pipeline.py -q` runs offline with fake models (no keys, no network).
