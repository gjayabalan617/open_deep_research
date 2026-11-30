"""Prompts for the article pipeline (the research prompts are reused from open_deep_research)."""

EDITOR_NOTES_MARKER = "<!-- EDITOR NOTES -->"

research_request_template = """I am writing an article and need research support.

<Article>
Working title: {title}
Audience: {audience}
Target length: about {length_words} words
Mode: {mode_description}
Extra instructions from the author: {instructions}
</Article>

<Author's {body_label}>
{body}
</Author's {body_label}>

I have already gathered the sources below. Treat them as the primary sources: do NOT re-research what they already cover well.
<Author's sources>
{sources}
</Author's sources>

Research what the article still needs: verify the key factual claims (especially numbers, dates and quotes), fill gaps the sources leave open,
find recent developments, strong data points and credible counter-arguments, and note where sources disagree."""

MODE_DESCRIPTIONS = {
    "idea": "IDEA - turn the idea below into a complete article.",
    "draft": "DRAFT - strengthen the author's existing draft below: fact-check it, fill gaps and improve it while keeping the author's voice.",
}

article_writer_prompt = """You are a senior editor and writer. Write a publication-ready article in Markdown. Today's date is {date}.

<Article spec>
Working title: {title}
Audience: {audience}
Tone: {tone}
Target length: about {length_words} words (stay within +/-15%, excluding the Sources list)
Language: {language}
Extra instructions from the author: {instructions}
</Article spec>

{mode_instructions}

<Author's {body_label}>
{body}
</Author's {body_label}>

<Research brief>
{research_brief}
</Research brief>

<Author's sources> (primary sources the author chose; prefer them)
{sources}
</Author's sources>

<Additional research findings> (from web research; each finding carries its own source URLs)
{findings}
</Additional research findings>

Writing rules:
- Start with a single "# " title line, then an engaging opening paragraph (no "Introduction" heading).
- Use "## " section headings that tell the reader something; short paragraphs; bullet lists or a table only where they genuinely help.
- Use only facts found in the author's text, the author's sources or the research findings. Never invent statistics, quotes, names or dates.
  If something important could not be verified, leave it out of the article and mention it in the editor notes.
- Cite facts inline with numbered markers like [1], [2]. Each unique source gets one number, numbered in order of first use.
- For YouTube sources, cite the timestamp where it helps, e.g. [3, 12:40].
- Do not refer to yourself, the research process or "the sources provided". Write directly to the reader.
- End the article with a "## Sources" section listing every cited source as "[n] Title - URL", one per line as a numbered Markdown list
  in the same order, and add " (author's source)" after each source that came from the author's sources.

After the Sources section, output the line {editor_marker} and then brief editor notes for the author (not for publication), as bullets:
what you changed or added and why, any claims you could not verify, any author sources that conflicted with other evidence,
and any author source you could not use.
"""

MODE_INSTRUCTIONS = {
    "idea": "The author has given you an idea, not a draft. Build the full article around the author's angle.",
    "draft": (
        "The author has given you a DRAFT. Keep the author's thesis, angle and voice, and keep their structure unless it clearly hurts the reader. "
        "Tighten weak passages, correct anything the evidence contradicts, add evidence and citations, and fill the gaps the research found. "
        "This is an edit of their piece, not a rewrite from scratch."
    ),
}
