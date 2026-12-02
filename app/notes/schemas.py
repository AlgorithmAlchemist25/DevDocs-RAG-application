"""
Pydantic models for the notes feature.

Design principle: be LIBERAL in what we accept from the LLM and STRICT in what
we render. Small, harmless deviations (an unknown callout kind, a diagram edge
that mentions a node missing from `nodes`, a table row with too few cells) are
repaired silently here, because every validation failure costs another LLM
call. Truly unusable output (an empty paragraph, a diagram with one node)
raises, which triggers the retry-with-feedback loop in llm.py.
"""

import re
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    field_validator,
    model_validator,
)

# API limits
MIN_TRANSCRIPT_CHARS_API = 50
MAX_TRANSCRIPT_CHARS = 400_000
MAX_CUSTOM_INSTRUCTIONS = 1000

# Rendering limits (keep unsplittable boxes small enough to always fit a page)
MAX_CALLOUT_CHARS = 700
MAX_PARAGRAPH_CHARS = 3500
MAX_BULLET_CHARS = 400
MAX_BULLETS = 12
MAX_TABLE_COLUMNS = 6
MAX_TABLE_ROWS = 14
MAX_DIAGRAM_NODES = 14


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_str(value) -> str:
    """LLMs sometimes emit numbers or null where text is expected."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


Text = Annotated[str, BeforeValidator(_to_str)]


def _clip(text: str, limit: int) -> str:
    """Trim to `limit` characters, preferring a sentence or word boundary."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence_end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if sentence_end >= limit * 0.6:
        return cut[: sentence_end + 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else cut).rstrip(",;: ") + "..."


_FENCE = re.compile(r"^\s*```[\w+-]*\s*\n|\n?\s*```\s*$")


def _strip_fences(code: str) -> str:
    """Remove accidental Markdown fences around code."""
    return _FENCE.sub("", code.strip("\n")).rstrip()


# ---------------------------------------------------------------------------
# Content blocks
# ---------------------------------------------------------------------------

BlockType = Literal[
    "subheading", "paragraph", "bullets", "callout", "code", "table", "diagram"
]
CalloutKind = Literal[
    "important", "best_practice", "common_mistake", "real_world", "interview_tip", "recap"
]

_BLOCK_ALIASES = {
    "heading": "subheading",
    "subtitle": "subheading",
    "text": "paragraph",
    "list": "bullets",
    "bullet_list": "bullets",
    "bulleted_list": "bullets",
    "note": "callout",
    "box": "callout",
    "code_block": "code",
    "flowchart": "diagram",
    "flow": "diagram",
}

_KINDS = {
    "important", "best_practice", "common_mistake", "real_world", "interview_tip", "recap",
}
_KIND_ALIASES = {
    "tip": "best_practice",
    "best practice": "best_practice",
    "bestpractice": "best_practice",
    "warning": "common_mistake",
    "mistake": "common_mistake",
    "pitfall": "common_mistake",
    "common mistake": "common_mistake",
    "note": "important",
    "definition": "important",
    "key": "important",
    "insight": "real_world",
    "real world": "real_world",
    "real world insight": "real_world",
    "example": "real_world",
    "interview": "interview_tip",
    "interview tip": "interview_tip",
    "exam tip": "interview_tip",
    "summary": "recap",
}


class DiagramEdge(BaseModel):
    source: Text = Field(description="Label of the node the arrow starts at. Must be one of `nodes`.")
    target: Text = Field(description="Label of the node the arrow points to. Must be one of `nodes`.")
    label: Text | None = Field(default=None, description="Optional 1-3 word label on the arrow.")


class Block(BaseModel):
    """
    One piece of content. Set `type`, then fill ONLY the fields that type uses:

    subheading -> text | paragraph -> text | bullets -> items
    callout -> kind, text | code -> language, code
    table -> columns, rows | diagram -> caption, nodes, edges, direction
    """

    type: BlockType = Field(
        description="subheading | paragraph | bullets | callout | code | table | diagram"
    )
    text: Text | None = Field(default=None, description="For subheading, paragraph and callout.")
    items: list[Text] | None = Field(default=None, description="For bullets: one string per bullet.")
    kind: CalloutKind | None = Field(
        default=None,
        description="For callout: important | best_practice | common_mistake | real_world | interview_tip | recap",
    )
    language: Text | None = Field(default=None, description="For code: python, javascript, sql, bash, ...")
    code: str | None = Field(default=None, description="For code: raw source code, no Markdown fences.")
    columns: list[Text] | None = Field(default=None, description="For table: column headers (2-6).")
    rows: list[list[Text]] | None = Field(default=None, description="For table: rows of short cell texts.")
    caption: Text | None = Field(default=None, description="For diagram: one-line figure caption.")
    nodes: list[Text] | None = Field(default=None, description="For diagram: node labels, max 4 words each.")
    edges: list[DiagramEdge] | None = Field(default=None, description="For diagram: arrows between nodes.")
    direction: Literal["LR", "TB"] | None = Field(
        default=None, description="For diagram: LR (left to right) or TB (top to bottom)."
    )

    @field_validator("type", mode="before")
    @classmethod
    def _normalise_type(cls, value):
        key = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
        return _BLOCK_ALIASES.get(key, key)

    @field_validator("kind", mode="before")
    @classmethod
    def _normalise_kind(cls, value):
        if value is None or str(value).strip() == "":
            return None
        key = str(value).strip().lower().replace("-", "_")
        if key in _KINDS:
            return key
        spaced = key.replace("_", " ")
        return _KIND_ALIASES.get(spaced, _KIND_ALIASES.get(key, "important"))

    @field_validator("direction", mode="before")
    @classmethod
    def _normalise_direction(cls, value):
        if value is None:
            return None
        key = str(value).strip().upper()
        mapping = {
            "LR": "LR", "RL": "LR", "HORIZONTAL": "LR", "LEFT-TO-RIGHT": "LR",
            "TB": "TB", "TD": "TB", "BT": "TB", "VERTICAL": "TB", "TOP-TO-BOTTOM": "TB",
        }
        return mapping.get(key)

    @field_validator("code", mode="before")
    @classmethod
    def _code_from_lines(cls, value):
        if isinstance(value, list):
            return "\n".join(str(line) for line in value)
        return value

    @model_validator(mode="after")
    def _check_and_repair(self):
        kind = self.type

        if kind in ("subheading", "paragraph", "callout"):
            limit = {
                "subheading": 120,
                "paragraph": MAX_PARAGRAPH_CHARS,
                "callout": MAX_CALLOUT_CHARS,
            }[kind]
            self.text = _clip((self.text or "").replace("\r", ""), limit)
            if not self.text:
                raise ValueError(f"A '{kind}' block needs a non-empty 'text'.")
            if kind == "callout" and self.kind is None:
                self.kind = "important"

        elif kind == "bullets":
            items = [item.strip() for item in (self.items or []) if item and item.strip()]
            if not items:
                raise ValueError("A 'bullets' block needs a non-empty 'items' list.")
            self.items = [_clip(item, MAX_BULLET_CHARS) for item in items][:MAX_BULLETS]

        elif kind == "code":
            code = _strip_fences(self.code or "")
            if not code.strip():
                raise ValueError("A 'code' block needs non-empty 'code'.")
            self.code = code
            self.language = (self.language or "text").strip().lower() or "text"

        elif kind == "table":
            columns = [c.strip() for c in (self.columns or []) if c and c.strip()]
            if len(columns) < 2:
                raise ValueError("A 'table' block needs at least 2 'columns'.")
            if len(columns) > MAX_TABLE_COLUMNS:
                raise ValueError(f"A 'table' block may have at most {MAX_TABLE_COLUMNS} columns.")
            rows = []
            for row in self.rows or []:
                cells = [_clip(cell, 220) for cell in row][: len(columns)]
                cells += [""] * (len(columns) - len(cells))
                if any(cell for cell in cells):
                    rows.append(cells)
            if not rows:
                raise ValueError("A 'table' block needs at least 1 row in 'rows'.")
            self.columns = columns
            self.rows = rows[:MAX_TABLE_ROWS]
            self.caption = (self.caption or "").strip() or None

        elif kind == "diagram":
            nodes: list[str] = []
            canon: dict[str, str] = {}   # lower-case label -> canonical label

            def register(label: str) -> str | None:
                label = _clip(label.replace("\n", " "), 40)
                if not label:
                    return None
                key = label.lower()
                if key not in canon:
                    canon[key] = label
                    nodes.append(label)
                return canon[key]

            for node in self.nodes or []:
                register(node)

            edges: list[DiagramEdge] = []
            seen: set[tuple[str, str]] = set()
            for edge in self.edges or []:
                source = register(edge.source)
                target = register(edge.target)
                if not source or not target or source == target or (source, target) in seen:
                    continue
                seen.add((source, target))
                label = _clip(edge.label or "", 24) or None
                edges.append(DiagramEdge(source=source, target=target, label=label))

            if len(nodes) < 2 or not edges:
                raise ValueError("A 'diagram' block needs at least 2 nodes and 1 edge.")
            if len(nodes) > MAX_DIAGRAM_NODES:
                raise ValueError(
                    f"A 'diagram' may have at most {MAX_DIAGRAM_NODES} nodes; "
                    "simplify it or split it into two diagrams."
                )

            self.nodes = nodes
            self.edges = edges
            self.direction = self.direction or "TB"
            self.caption = _clip(self.caption or "", 120) or "Diagram"

        return self


class Section(BaseModel):
    heading: Text = Field(description="Section title, 3-8 words, without a number.")
    blocks: list[Block] = Field(description="Ordered content blocks of this section.")
    quick_revision: list[Text] = Field(
        default_factory=list,
        description="3-6 short revision bullets (max 25 words each).",
    )

    @model_validator(mode="after")
    def _check(self):
        self.heading = _clip(self.heading.replace("\n", " "), 90)
        if not self.heading:
            raise ValueError("'heading' must not be empty.")
        if not self.blocks:
            raise ValueError("'blocks' must contain at least one block.")
        self.quick_revision = [
            _clip(item, 300) for item in self.quick_revision if item and item.strip()
        ][:6]
        return self


# ---------------------------------------------------------------------------
# Planning models (intermediate pipeline results)
# ---------------------------------------------------------------------------

class ChunkDigest(BaseModel):
    topics: list[Text] = Field(description="Distinct topics taught in this part, in order (max 8).")
    summary: Text = Field(description="2-4 sentences: key ideas, definitions, examples, code, tools.")

    @model_validator(mode="after")
    def _check(self):
        self.topics = [_clip(t, 80) for t in self.topics if t and t.strip()][:8]
        self.summary = _clip(self.summary, 900)
        if not self.summary:
            raise ValueError("'summary' must not be empty.")
        return self


class OutlineSection(BaseModel):
    title: Text = Field(description="Section title, 3-8 words, Title Case.")
    focus: Text = Field(description="1-2 sentences: exactly what this section must cover.")
    chunk_ids: list[int] = Field(description="Numbers of the source chunks this section is based on.")

    @model_validator(mode="after")
    def _check(self):
        self.title = _clip(self.title.replace("\n", " "), 90)
        self.focus = _clip(self.focus, 400)
        if not self.title:
            raise ValueError("Every outline section needs a 'title'.")
        return self


class Outline(BaseModel):
    title: Text = Field(description="Title of the whole notes document, max 10 words.")
    sections: list[OutlineSection] = Field(
        min_length=1, max_length=30, description="Sections in the order they are taught."
    )

    @model_validator(mode="after")
    def _check(self):
        self.title = _clip(self.title.replace("\n", " "), 100) or "Lecture Notes"
        return self


class RevisionTerm(BaseModel):
    term: Text
    meaning: Text

    @model_validator(mode="after")
    def _check(self):
        self.term = _clip(self.term, 80)
        self.meaning = _clip(self.meaning, 260)
        if not self.term or not self.meaning:
            raise ValueError("Each revision term needs both 'term' and 'meaning'.")
        return self


class Closing(BaseModel):
    key_takeaways: list[Text] = Field(default_factory=list, description="Most important points of the whole lecture.")
    revision_terms: list[RevisionTerm] = Field(default_factory=list, description="Key terms with short meanings.")
    interview_questions: list[Text] = Field(default_factory=list, description="Practice / interview questions.")

    @model_validator(mode="after")
    def _check(self):
        self.key_takeaways = [_clip(t, 300) for t in self.key_takeaways if t and t.strip()][:12]
        self.interview_questions = [
            _clip(q, 300) for q in self.interview_questions if q and q.strip()
        ][:15]
        self.revision_terms = self.revision_terms[:20]
        return self


# ---------------------------------------------------------------------------
# Final document
# ---------------------------------------------------------------------------

class Notes(BaseModel):
    title: str
    preference_id: str
    preference_label: str
    sections: list[Section]
    key_takeaways: list[str] = Field(default_factory=list)
    revision_terms: list[RevisionTerm] = Field(default_factory=list)
    interview_questions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    generated_at: str = ""


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------

class NotesRequest(BaseModel):
    transcript: str = Field(
        min_length=MIN_TRANSCRIPT_CHARS_API,
        max_length=MAX_TRANSCRIPT_CHARS,
        description="Raw lecture transcript (plain text, SRT or VTT).",
    )
    preference: str = Field(default="balanced", description="One of the ids from GET /notes/options.")
    custom_instructions: str | None = Field(
        default=None,
        max_length=MAX_CUSTOM_INSTRUCTIONS,
        description="Optional extra wishes from the student.",
    )
    output_format: Literal["pdf", "json"] = Field(
        default="pdf", description="'json' returns the structured notes (handy for debugging)."
    )
