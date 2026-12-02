"""
The notes pipeline as a LangGraph SUBGRAPH.

    START
      |
    prepare            clean transcript, chunk it (by TOKENS), sanitise custom instructions
      |
      +--(long transcript)--> digest_chunk x N   (parallel, via Send)
      |                            |
      +--(short transcript)--------+
                                   |
                              plan_outline       decide sections + which chunks feed each
                                   |
                             write_section x S   (parallel, via Send)
                                   |
                             write_closing       takeaways, revision sheet, questions
                                   |
                            assemble_notes       validate + order everything into `notes`
                                   |
                  +----(format == pdf)----+----(format == json)----> END
                  |
              render_pdf  ->  END

Token budget
------------
Providers limit tokens per minute (Groq on-demand: 8,000 for gpt-oss-120b), and
reject any single request whose prompt + reserved output is too large. So:

* chunks are sized so that ONE chunk fits ONE section-writing request,
* the outline step only sees the whole transcript when it fits its budget;
  otherwise it sees per-chunk digests, shrunk to fit,
* a section whose chunks would not fit one request is split into parts
  ("Title (part 2)") instead of being truncated, so nothing is lost,
* llm.py paces all calls with a rolling-window limiter (budget.py).
See budget.py for the numbers.

Design notes
------------
* The state holds only plain dicts / strings (no Pydantic objects, no bytes), so
  it stays serialisable by a checkpointer when nested in a parent graph.
* Parallel branches write to list channels with an `operator.add` reducer and
  carry an index so order can be restored.
* Failure isolation: if the model cannot produce valid output for ONE section
  (NotesGenerationError), that section becomes a placeholder and a warning is
  recorded. Infrastructure errors (bad key, network, rate limit) are NOT swallowed.
* Node names must differ from state keys (LangGraph rule).
"""

import logging
import math
import operator
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import llm as llm_module
from .budget import CHUNK_TOKENS, estimate_tokens, source_budget, truncate_to_tokens
from .llm import NotesGenerationError
from .options import get_option
from .preprocess import (
    clean_custom_instructions,
    clean_transcript,
    chunk_transcript,
    validate_transcript,
)
from .prompts import (
    CLOSING_PROMPT,
    CODE_RULES,
    DIAGRAM_RULES,
    DIGEST_PROMPT,
    OUTLINE_PROMPT,
    SECTION_PROMPT,
    callout_rule,
    custom_text,
)
from .renderer import render_notes_pdf
from .schemas import ChunkDigest, Closing, Notes, Outline, Section

logger = logging.getLogger("devdocs.notes.graph")

MIN_SECTIONS, MAX_SECTIONS = 2, 30

GENERATED_DIR = Path(
    os.getenv("NOTES_OUTPUT_DIR")
    or Path(__file__).resolve().parents[2] / "generated_notes"
)


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

class NotesState(TypedDict, total=False):
    # inputs
    transcript: str
    preference: str
    custom_instructions: str
    output_format: str                      # "pdf" | "json"

    # working data
    chunks: list[str]
    digests: Annotated[list[dict], operator.add]
    outline: dict
    sections: Annotated[list[dict], operator.add]
    closing: dict
    warnings: Annotated[list[str], operator.add]

    # outputs
    notes: dict
    pdf_path: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _total_tokens(chunks: list[str]) -> int:
    return sum(estimate_tokens(c) for c in chunks)


def _outline_fits_directly(chunks: list[str]) -> bool:
    """Can the outline step read the full transcript in a single request?"""
    return _total_tokens(chunks) + 12 * len(chunks) <= source_budget("outline")


def _target_sections(total_tokens: int) -> int:
    return max(MIN_SECTIONS, min(MAX_SECTIONS, math.ceil(total_tokens / CHUNK_TOKENS)))


def _fallback_outline(chunks: list[str]) -> dict:
    """Used only if the model cannot produce a valid outline: one section per chunk."""
    return {
        "title": "Lecture Notes",
        "sections": [
            {
                "title": f"Part {i + 1}",
                "focus": "Cover all the important ideas taught in this part of the lecture.",
                "chunk_ids": [i],
            }
            for i in range(len(chunks))
        ],
    }


def _normalize_outline(outline: Outline, n_chunks: int) -> dict:
    """
    Make the model's outline safe to use: valid chunk ids only, every section
    has a source, and EVERY chunk is covered (so no part of the lecture is lost).
    """
    sections = []
    for item in outline.sections:
        ids = sorted({i for i in item.chunk_ids if 0 <= i < n_chunks})
        sections.append({"title": item.title, "focus": item.focus, "chunk_ids": ids})

    count = len(sections)
    for position, section in enumerate(sections):
        if not section["chunk_ids"]:
            guess = round(position * (n_chunks - 1) / (count - 1)) if count > 1 else 0
            section["chunk_ids"] = [min(max(guess, 0), n_chunks - 1)]

    covered = {i for section in sections for i in section["chunk_ids"]}
    for chunk_id in range(n_chunks):
        if chunk_id in covered:
            continue
        nearest = min(
            sections,
            key=lambda s: min(abs(chunk_id - i) for i in s["chunk_ids"]),
        )
        nearest["chunk_ids"] = sorted(set(nearest["chunk_ids"]) | {chunk_id})

    return {"title": outline.title, "sections": sections}


def _enforce_source_budget(outline: dict, chunks: list[str]) -> dict:
    """
    Split any section whose chunks would not fit one writing request into
    consecutive parts, so the source text is never truncated.
    """
    budget = source_budget("section")
    sizes = [estimate_tokens(c) for c in chunks]

    result = []
    for section in outline["sections"]:
        parts: list[list[int]] = []
        current: list[int] = []
        used = 0
        for chunk_id in section["chunk_ids"]:
            if current and used + sizes[chunk_id] > budget:
                parts.append(current)
                current, used = [], 0
            current.append(chunk_id)
            used += sizes[chunk_id]
        if current:
            parts.append(current)

        for k, ids in enumerate(parts):
            title = section["title"] if k == 0 else f"{section['title']} (part {k + 1})"
            result.append({"title": title, "focus": section["focus"], "chunk_ids": ids})

    return {"title": outline["title"], "sections": result}


def _digest_text(digests: list[dict], budget: int) -> str:
    """Per-chunk digests, each shrunk so that all of them fit the outline budget."""
    allowance = max(40, budget // max(1, len(digests)) - 10)
    parts = []
    for d in digests:
        body = f"Topics: {'; '.join(d['topics']) or 'n/a'}\n{d['summary']}"
        parts.append(f"[Chunk {d['index']}]\n{truncate_to_tokens(body, allowance)}")
    return "\n\n".join(parts)


def _source_text(chunk_ids: list[int], chunks: list[str]) -> str:
    text = "\n\n".join(chunks[i] for i in chunk_ids)
    limit = source_budget("section")
    if estimate_tokens(text) > limit:          # only if the outline step was bypassed
        logger.warning("Section source truncated to ~%d tokens", limit)
        text = truncate_to_tokens(text, limit)
    return text


def _overview(sections: list[dict], with_points: bool) -> str:
    lines = []
    for number, section in enumerate(sections, start=1):
        lines.append(f"{number}. {section['heading']}")
        if with_points:
            lines.extend(f"   - {point}" for point in section.get("quick_revision") or [])
    return "\n".join(lines)


def _prefs(task: dict):
    option = get_option(task.get("preference"))
    return option, option.style_instructions, custom_text(task.get("custom_instructions"))


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

def prepare(state: NotesState):
    get_option(state.get("preference"))          # fail fast on an unknown preset

    cleaned = clean_transcript(state["transcript"])
    validate_transcript(cleaned)
    chunks = chunk_transcript(cleaned)

    logger.info(
        "Transcript cleaned: %d chars (~%d tokens) -> %d chunk(s)",
        len(cleaned), _total_tokens(chunks), len(chunks),
    )
    return {
        "chunks": chunks,
        "custom_instructions": clean_custom_instructions(state.get("custom_instructions")),
    }


def route_after_prepare(state: NotesState):
    chunks = state["chunks"]
    if _outline_fits_directly(chunks):
        return "plan_outline"

    return [
        Send("digest_chunk", {"index": i, "total": len(chunks), "text": text})
        for i, text in enumerate(chunks)
    ]


def digest_chunk(task: dict):
    """Summarise one chunk (only runs for long transcripts)."""
    try:
        digest = llm_module.invoke_structured(
            DIGEST_PROMPT,
            {
                "chunk_number": task["index"] + 1,
                "total_chunks": task["total"],
                "chunk_text": task["text"],
            },
            ChunkDigest,
            role="digest",
        )
        result = {"index": task["index"], "topics": digest.topics, "summary": digest.summary}
        return {"digests": [result]}
    except NotesGenerationError as error:
        logger.warning("Digest %d failed, using an excerpt instead: %s", task["index"], error)
        return {
            "digests": [{
                "index": task["index"],
                "topics": [],
                "summary": truncate_to_tokens(task["text"], 150),
            }],
            "warnings": [f"Part {task['index'] + 1} of the transcript was only roughly summarised."],
        }


def plan_outline(state: NotesState):
    chunks = state["chunks"]
    n_chunks = len(chunks)
    option, preference_instructions, custom = _prefs(state)
    target = _target_sections(_total_tokens(chunks))
    budget = source_budget("outline")

    digests = sorted(state.get("digests") or [], key=lambda d: d["index"])
    if digests:
        source_label = "short summaries of the numbered chunks of a long lecture"
        source_text = _digest_text(digests, budget)
    else:
        source_label = "the full transcript, split into numbered chunks"
        source_text = "\n\n".join(f"[Chunk {i}]\n{text}" for i, text in enumerate(chunks))

    max_chunks = max(1, source_budget("section") // CHUNK_TOKENS)

    warnings: list[str] = []
    try:
        outline = llm_module.invoke_structured(
            OUTLINE_PROMPT,
            {
                "preference_label": option.label,
                "preference_instructions": preference_instructions,
                "custom_instructions": custom,
                "target_sections": target,
                "last_chunk": n_chunks - 1,
                "max_chunks": max_chunks,
                "source_label": source_label,
                "source_text": source_text,
            },
            Outline,
            role="outline",
        )
        result = _normalize_outline(outline, n_chunks)
    except NotesGenerationError as error:
        logger.warning("Outline failed, using one section per chunk: %s", error)
        result = _fallback_outline(chunks)
        warnings.append("The section structure was created automatically (plain split).")

    result = _enforce_source_budget(result, chunks)

    logger.info("Outline: %r with %d section(s)", result["title"], len(result["sections"]))
    update = {"outline": result}
    if warnings:
        update["warnings"] = warnings
    return update


def route_sections(state: NotesState):
    outline = state["outline"]
    chunks = state["chunks"]
    sections = outline["sections"]
    titles = [s["title"] for s in sections]

    sends = []
    for i, section in enumerate(sections):
        # with very many sections, list only the neighbours to keep the prompt small
        near = [t for j, t in enumerate(titles) if j != i and abs(j - i) <= 3]
        sends.append(Send("write_section", {
            "index": i,
            "total": len(sections),
            "title": section["title"],
            "focus": section["focus"],
            "other_titles": "; ".join(near) or "none",
            "notes_title": outline["title"],
            "source_text": _source_text(section["chunk_ids"], chunks),
            "preference": state.get("preference"),
            "custom_instructions": state.get("custom_instructions", ""),
        }))
    return sends


def write_section(task: dict):
    option, preference_instructions, custom = _prefs(task)

    try:
        section = llm_module.invoke_structured(
            SECTION_PROMPT,
            {
                "preference_label": option.label,
                "preference_instructions": preference_instructions,
                "custom_instructions": custom,
                "notes_title": task["notes_title"],
                "section_number": task["index"] + 1,
                "total_sections": task["total"],
                "section_title": task["title"],
                "section_focus": task["focus"],
                "other_sections": task["other_titles"],
                "section_length": option.section_length,
                "code_rule": CODE_RULES[option.code_policy],
                "diagram_rule": DIAGRAM_RULES[option.diagram_policy],
                "callout_rule": callout_rule(option.max_callouts),
                "source_text": task["source_text"],
            },
            Section,
            role="section",
        )
        logger.info("Section %d/%d written: %r", task["index"] + 1, task["total"], section.heading)
        return {"sections": [{"index": task["index"], "section": section.model_dump()}]}

    except NotesGenerationError as error:
        logger.warning("Section %d failed, inserting a placeholder: %s", task["index"], error)
        placeholder = Section(
            heading=task["title"],
            blocks=[{
                "type": "callout",
                "kind": "important",
                "text": "This section could not be generated automatically. "
                        "Please try generating the notes again.",
            }],
        )
        return {
            "sections": [{"index": task["index"], "section": placeholder.model_dump()}],
            "warnings": [f"Section \"{task['title']}\" could not be generated."],
        }


def _ordered_sections(state: NotesState) -> list[dict]:
    return [item["section"] for item in sorted(state["sections"], key=lambda s: s["index"])]


def write_closing(state: NotesState):
    option, preference_instructions, custom = _prefs(state)
    sections = _ordered_sections(state)

    budget = source_budget("closing")
    overview = _overview(sections, with_points=True)
    if estimate_tokens(overview) > budget:        # very long lectures: headings only
        overview = _overview(sections, with_points=False)
    overview = truncate_to_tokens(overview, budget)

    try:
        closing = llm_module.invoke_structured(
            CLOSING_PROMPT,
            {
                "preference_label": option.label,
                "preference_instructions": preference_instructions,
                "custom_instructions": custom,
                "notes_title": state["outline"]["title"],
                "n_takeaways": option.n_takeaways,
                "n_terms": option.n_terms,
                "n_questions": option.n_questions,
                "sections_overview": overview,
            },
            Closing,
            role="closing",
        )
        return {"closing": closing.model_dump()}

    except NotesGenerationError as error:
        logger.warning("Closing pages failed, building them from the sections: %s", error)
        takeaways = [
            section["quick_revision"][0]
            for section in sections
            if section.get("quick_revision")
        ][: option.n_takeaways]
        return {
            "closing": Closing(key_takeaways=takeaways).model_dump(),
            "warnings": ["The closing pages were simplified (takeaways only)."],
        }


def assemble_notes(state: NotesState):
    option = get_option(state.get("preference"))
    closing = Closing.model_validate(state.get("closing") or {})

    notes = Notes(
        title=state["outline"]["title"] or "Lecture Notes",
        preference_id=option.id,
        preference_label=option.label,
        sections=[Section.model_validate(s) for s in _ordered_sections(state)],
        key_takeaways=closing.key_takeaways,
        revision_terms=closing.revision_terms,
        interview_questions=closing.interview_questions,
        warnings=state.get("warnings") or [],
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    return {"notes": notes.model_dump()}


def route_output(state: NotesState):
    return "render_pdf" if state.get("output_format", "pdf") == "pdf" else END


def render_pdf(state: NotesState):
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=".pdf", prefix="notes_", dir=GENERATED_DIR)
    os.close(fd)                      # Windows: release the handle before writing

    render_notes_pdf(state["notes"], name)
    logger.info("PDF rendered: %s", name)
    return {"pdf_path": name}


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------

def build_notes_subgraph():
    """
    Compile the notes graph. No checkpointer is attached on purpose: when this
    graph is nested in a parent, the parent's checkpointer is inherited.
    """
    graph = StateGraph(NotesState)

    graph.add_node("prepare", prepare)
    graph.add_node("digest_chunk", digest_chunk)
    graph.add_node("plan_outline", plan_outline)
    graph.add_node("write_section", write_section)
    graph.add_node("write_closing", write_closing)
    graph.add_node("assemble_notes", assemble_notes)
    graph.add_node("render_pdf", render_pdf)

    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", route_after_prepare, ["digest_chunk", "plan_outline"])
    graph.add_edge("digest_chunk", "plan_outline")
    graph.add_conditional_edges("plan_outline", route_sections, ["write_section"])
    graph.add_edge("write_section", "write_closing")
    graph.add_edge("write_closing", "assemble_notes")
    graph.add_conditional_edges("assemble_notes", route_output, ["render_pdf", END])
    graph.add_edge("render_pdf", END)

    return graph.compile()


notes_subgraph = build_notes_subgraph()
