"""
Structured notes -> PDF, using ReportLab (pure Python, `pip install` only).

The renderer is deterministic: the LLM never writes layout code, it only fills
the content blocks defined in schemas.py. That is what makes every student's
PDF look the same, polished and safe (no LLM-generated code is ever executed).

It accepts either a `Notes` model or the plain dict produced by
`Notes.model_dump()`, and works on dicts internally.

Every block is built inside a try/except: if one block cannot be rendered it
degrades to plain text instead of failing the whole document.
"""

import logging
import re
from datetime import datetime
from html import escape
from pathlib import Path

from pygments import lex
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.styles import get_style_by_name
from pygments.util import ClassNotFound
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Frame,
    HRFlowable,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    XPreformatted,
)

from .diagram import plan_diagram
from .fonts import FontSet, load_fonts

logger = logging.getLogger("devdocs.notes.renderer")

# --- palette (taken from the sample notes) ----------------------------------
INK = colors.HexColor("#3B302C")
ACCENT = colors.HexColor("#D95F43")
ACCENT_DARK = colors.HexColor("#A33B2E")
GOLD = "#E8A33D"
MUTED = colors.HexColor("#8A7F78")
TINT = colors.HexColor("#FFF8F1")
LINE = colors.HexColor("#E7D9CC")
CODE_BG = colors.HexColor("#272822")
CODE_TEXT = "#F8F8F2"
CODE_LABEL = colors.HexColor("#A6A28C")

CALLOUTS = {
    # kind: (label, background, bar, label colour)
    "important":      ("IMPORTANT",         "#FBE5DD", "#D95F43", "#A33B2E"),
    "best_practice":  ("BEST PRACTICE",     "#E4F2E7", "#3F8F5A", "#2E6B43"),
    "common_mistake": ("COMMON MISTAKE",    "#FBE0E0", "#C0392B", "#922B21"),
    "real_world":     ("REAL WORLD INSIGHT", "#E3EEF8", "#3A7CB8", "#2A5F8F"),
    "interview_tip":  ("INTERVIEW TIP",     "#F1E8F7", "#8E5BB5", "#6C3F8F"),
    "recap":          ("RECAP",             "#FFF1C9", "#D9A43A", "#9A6B10"),
}

PAGE_W, PAGE_H = A4
MARGIN_X = 18 * mm
MARGIN_TOP = 18 * mm
MARGIN_BOTTOM = 20 * mm
FRAME_W = PAGE_W - 2 * MARGIN_X

CODE_FONT_SIZE = 8.2
CODE_LEADING = 11.0
CODE_PAD_X = 10


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![*\w])")
_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")


def _plain(text: str, fonts: FontSet, role: str = "serif") -> str:
    """Escaped plain text (no Markdown) that is safe inside a Paragraph."""
    return escape(fonts.clean(str(text or ""), role).replace("\n", " "), quote=False)


def _inline(text: str, fonts: FontSet) -> str:
    """Mini-Markdown (**bold**, *italic*, `code`) -> ReportLab paragraph markup."""
    text = fonts.clean(str(text or ""), "serif").replace("\x00", "")

    spans: list[str] = []

    def stash(match):
        spans.append(match.group(1))
        return f"\x00{len(spans) - 1}\x00"

    text = _CODE_SPAN.sub(stash, text)
    text = escape(text, quote=False)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)

    def restore(match):
        code = escape(fonts.clean(spans[int(match.group(1))], "mono"), quote=False)
        return (
            f'<font face="{fonts.mono}" color="#A33B2E" backColor="#F3E7DF">'
            f"&nbsp;{code}&nbsp;</font>"
        )

    return _PLACEHOLDER.sub(restore, text)


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

def _styles(f: FontSet) -> dict[str, ParagraphStyle]:
    return {
        "eyebrow": ParagraphStyle(
            "eyebrow", fontName=f.sans_bold, fontSize=8.5, leading=11,
            textColor=ACCENT, spaceAfter=6,
        ),
        "title": ParagraphStyle(
            "title", fontName=f.sans_bold, fontSize=25, leading=30,
            textColor=INK, spaceAfter=2,
        ),
        "meta": ParagraphStyle(
            "meta", fontName=f.sans, fontSize=8.5, leading=12, textColor=MUTED,
        ),
        "banner": ParagraphStyle(
            "banner", fontName=f.sans_bold, fontSize=14, leading=18, textColor=colors.white,
        ),
        "subheading": ParagraphStyle(
            "subheading", fontName=f.sans_bold, fontSize=11.5, leading=15, textColor=ACCENT_DARK,
        ),
        "body": ParagraphStyle(
            "body", fontName=f.serif, fontSize=10.5, leading=15.5, textColor=INK,
            alignment=TA_JUSTIFY, spaceAfter=7,
        ),
        "bullet": ParagraphStyle(
            "bullet", fontName=f.serif, fontSize=10.5, leading=15, textColor=INK,
            alignment=TA_LEFT, leftIndent=16, bulletIndent=3, spaceAfter=3,
            bulletFontName=f.serif,
        ),
        "callout_label": ParagraphStyle(
            "callout_label", fontName=f.sans_bold, fontSize=8, leading=10,
        ),
        "callout_body": ParagraphStyle(
            "callout_body", fontName=f.serif, fontSize=10, leading=14.5, textColor=INK,
            alignment=TA_LEFT,
        ),
        "cell": ParagraphStyle(
            "cell", fontName=f.serif, fontSize=9.2, leading=12.5, textColor=INK, alignment=TA_LEFT,
        ),
        "cell_head": ParagraphStyle(
            "cell_head", fontName=f.sans_bold, fontSize=8.8, leading=12, textColor=colors.white,
        ),
        "caption": ParagraphStyle(
            "caption", fontName=f.serif_italic, fontSize=8.8, leading=12, textColor=MUTED,
            alignment=TA_CENTER, spaceBefore=4, spaceAfter=8,
        ),
        "rev_title": ParagraphStyle(
            "rev_title", fontName=f.sans_bold, fontSize=10, leading=13, textColor=INK,
        ),
        "rev_bullet": ParagraphStyle(
            "rev_bullet", fontName=f.serif, fontSize=9.8, leading=13.5, textColor=INK,
            leftIndent=12, bulletIndent=0, spaceAfter=1.5, bulletFontName=f.serif,
        ),
        "question": ParagraphStyle(
            "question", fontName=f.serif, fontSize=10.5, leading=15, textColor=INK,
            leftIndent=26, bulletIndent=0, spaceAfter=5, bulletFontName=f.sans_bold,
        ),
        "code_label": ParagraphStyle(
            "code_label", fontName=f.sans_bold, fontSize=7, leading=9, textColor=CODE_LABEL,
        ),
        "code": ParagraphStyle(
            "code", fontName=f.mono, fontSize=CODE_FONT_SIZE, leading=CODE_LEADING,
            textColor=colors.HexColor(CODE_TEXT),
        ),
    }


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

def _gap(height: float = 6) -> Spacer:
    return Spacer(1, height)


def _banner(label: str, title: str, st, f: FontSet) -> Table:
    text = f'<font color="{GOLD}">{escape(label)}</font>&nbsp;&nbsp;{_plain(title, f, "sans")}'
    table = Table([[Paragraph(text, st["banner"])]], colWidths=[FRAME_W])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), INK),
        ("ROUNDEDCORNERS", [4, 4, 4, 4]),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
    ]))
    table.keepWithNext = True
    return table


def _subheading(text: str, st, f: FontSet) -> Table:
    table = Table(
        [["", Paragraph(_plain(text, f, "sans"), st["subheading"])]],
        colWidths=[4, FRAME_W - 4],
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), ACCENT),
        ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 0),
        ("LEFTPADDING", (1, 0), (1, 0), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    table.keepWithNext = True
    return table


def _bullets(items, st, f: FontSet, style_name: str = "bullet") -> list:
    return [
        Paragraph(_inline(item, f), st[style_name], bulletText="\u2022")
        for item in items
    ]


def _callout(kind: str, text: str, st, f: FontSet) -> Table:
    label, background, bar, label_color = CALLOUTS.get(kind, CALLOUTS["important"])
    label_style = ParagraphStyle("cl", parent=st["callout_label"], textColor=colors.HexColor(label_color))

    table = Table(
        [[[Paragraph(label, label_style), Spacer(1, 3), Paragraph(_inline(text, f), st["callout_body"])]]],
        colWidths=[FRAME_W],
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(background)),
        ("LINEBEFORE", (0, 0), (0, -1), 4, colors.HexColor(bar)),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))
    return table


# --- code ---------------------------------------------------------------

_style_cache = {}


def _token_color(token_type) -> str:
    if "monokai" not in _style_cache:
        _style_cache["monokai"] = get_style_by_name("monokai")
    style = _style_cache["monokai"]
    color = style.style_for_token(token_type).get("color")
    return f"#{color}" if color else CODE_TEXT


def _highlight_lines(code: str, language: str) -> list[list[tuple[str, str]]]:
    """Code -> list of lines, each a list of (text, colour) segments."""
    try:
        lexer = get_lexer_by_name(language or "text", stripnl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False)

    lines: list[list[tuple[str, str]]] = [[]]
    for token_type, value in lex(code, lexer):
        color = _token_color(token_type)
        for i, part in enumerate(value.split("\n")):
            if i > 0:
                lines.append([])
            if part:
                lines[-1].append((part, color))

    while len(lines) > 1 and not lines[-1]:
        lines.pop()
    return lines


def _wrap_code_line(segments, width: int) -> list[list[tuple[str, str]]]:
    """Hard-wrap one highlighted line at `width` characters, keeping colours."""
    chars = [(ch, color) for text, color in segments for ch in text]
    if len(chars) <= width:
        return [segments]

    lead = 0
    for ch, _ in chars:
        if ch != " ":
            break
        lead += 1
    continuation = min(lead + 2, width // 2)

    def regroup(pairs):
        grouped: list[tuple[str, str]] = []
        for ch, color in pairs:
            if grouped and grouped[-1][1] == color:
                grouped[-1] = (grouped[-1][0] + ch, color)
            else:
                grouped.append((ch, color))
        return grouped

    result, start, first = [], 0, True
    while start < len(chars):
        room = width if first else width - continuation
        piece = chars[start:start + room]
        start += room
        if not first:
            piece = [(" ", CODE_TEXT)] * continuation + piece
        result.append(regroup(piece))
        first = False
    return result


def _code_block(code: str, language: str, st, f: FontSet) -> Table:
    code = f.clean(code.replace("\t", "    "), "mono")
    width_chars = max(30, int((FRAME_W - 2 * CODE_PAD_X) / f.char_width("mono", CODE_FONT_SIZE)))

    rows = []
    label = (language or "").upper()
    if label and label != "TEXT":
        rows.append([Paragraph(escape(label), st["code_label"])])

    for segments in _highlight_lines(code, language):
        for physical in _wrap_code_line(segments, width_chars):
            if not any(text.strip() for text, _ in physical):
                # blank line: XPreformatted would collapse it to zero height
                rows.append([Spacer(1, CODE_LEADING)])
                continue
            markup = "".join(
                f'<font color="{color}">{escape(text, quote=False)}</font>' for text, color in physical
            )
            rows.append([XPreformatted(markup, st["code"])])

    table = Table(rows, colWidths=[FRAME_W])
    last = len(rows) - 1
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
        ("ROUNDEDCORNERS", [5, 5, 5, 5]),
        ("LEFTPADDING", (0, 0), (-1, -1), CODE_PAD_X),
        ("RIGHTPADDING", (0, 0), (-1, -1), CODE_PAD_X),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, 0), 7),
        ("BOTTOMPADDING", (0, last), (-1, last), 8),
    ]))
    return table


# --- table --------------------------------------------------------------

def _table_block(columns, rows, st, f: FontSet) -> Table:
    weights = []
    for j, head in enumerate(columns):
        longest = max([len(str(head))] + [len(str(row[j])) for row in rows])
        weights.append(min(max(longest, 8), 45))
    total = sum(weights)
    widths = [max(52.0, FRAME_W * w / total) for w in weights]
    scale = FRAME_W / sum(widths)
    widths = [w * scale for w in widths]

    data = [[Paragraph(_plain(c, f, "sans"), st["cell_head"]) for c in columns]]
    for row in rows:
        data.append([Paragraph(_inline(cell, f), st["cell"]) for cell in row])

    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, TINT]),
        ("GRID", (0, 0), (-1, -1), 0.5, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


# --- quick revision / overview boxes ------------------------------------

def _box(title: str, bullets: list, st, f: FontSet, background=TINT, border=LINE,
         title_style="rev_title", bullet_style="rev_bullet") -> Table:
    rows = [[Paragraph(title, st[title_style])]]
    rows += [[p] for p in bullets]

    table = Table(rows, colWidths=[FRAME_W])
    last = len(rows) - 1
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), background),
        ("BOX", (0, 0), (-1, -1), 0.8, border),
        ("ROUNDEDCORNERS", [6, 6, 6, 6]),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("TOPPADDING", (0, 0), (-1, 0), 10),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("BOTTOMPADDING", (0, last), (-1, last), 10),
    ]))
    return table


# ---------------------------------------------------------------------------
# One content block
# ---------------------------------------------------------------------------

def _diagram_as_list(block, st, f: FontSet) -> list:
    """Readable fallback when a diagram cannot be drawn."""
    items = []
    for edge in block.get("edges") or []:
        label = f" ({edge['label']})" if edge.get("label") else ""
        items.append(f"{edge['source']} -> {edge['target']}{label}")
    return [Paragraph(f"<b>{_plain(block.get('caption') or 'Flow', f)}</b>", st["body"])] + _bullets(items, st, f)


def _block_flowables(block: dict, ctx: dict) -> list:
    st, f = ctx["styles"], ctx["fonts"]
    kind = block.get("type")

    if kind == "subheading":
        return [_gap(4), _subheading(block["text"], st, f), _gap(5)]

    if kind == "paragraph":
        return [Paragraph(_inline(block["text"], f), st["body"])]

    if kind == "bullets":
        return _bullets(block["items"], st, f) + [_gap(4)]

    if kind == "callout":
        return [_gap(2), _callout(block.get("kind") or "important", block["text"], st, f), _gap(9)]

    if kind == "code":
        return [_gap(2), _code_block(block["code"], block.get("language") or "text", st, f), _gap(9)]

    if kind == "table":
        flowables = [_gap(2), _table_block(block["columns"], block["rows"], st, f), _gap(9)]
        return flowables

    if kind == "diagram":
        nodes = [f.clean(n, "sans").replace("\n", " ").strip() or "?" for n in block["nodes"]]
        mapping = dict(zip(block["nodes"], nodes))
        edges = [
            (
                mapping.get(e["source"], e["source"]),
                mapping.get(e["target"], e["target"]),
                f.clean(e.get("label") or "", "sans") or None,
            )
            for e in block["edges"]
        ]
        drawing = plan_diagram(
            nodes, edges, block.get("direction") or "TB", FRAME_W, f.sans_bold, f.sans
        )
        ctx["figure"] += 1
        caption_text = _plain(block.get("caption") or "Diagram", f)
        if drawing is None:
            return [_gap(2)] + _diagram_as_list(block, st, f) + [_gap(6)]
        caption = Paragraph(f"Figure {ctx['section']}.{ctx['figure']} \u2014 {caption_text}", st["caption"])
        return [_gap(2), KeepTogether([drawing, caption])]

    raise ValueError(f"Unknown block type: {kind!r}")


def _safe_block(block: dict, ctx: dict) -> list:
    try:
        return _block_flowables(block, ctx)
    except Exception:
        logger.exception("Could not render a %r block; falling back to plain text.", block.get("type"))
        f, st = ctx["fonts"], ctx["styles"]
        text = block.get("text") or block.get("code") or " ; ".join(block.get("items") or []) or ""
        return [Paragraph(_plain(text, f), st["body"])] if text else []


# ---------------------------------------------------------------------------
# Whole document
# ---------------------------------------------------------------------------

def _header(data: dict, st, f: FontSet) -> list:
    sections = data.get("sections") or []
    label = (data.get("preference_label") or "").upper()
    eyebrow = "LECTURE NOTES" + (f"  /  {label}" if label else "")

    generated = data.get("generated_at") or datetime.now().strftime("%d %b %Y")
    try:
        generated = datetime.fromisoformat(generated).strftime("%d %b %Y")
    except ValueError:
        pass

    story = [
        Paragraph(_plain(eyebrow, f, "sans"), st["eyebrow"]),
        Paragraph(_plain(data.get("title") or "Lecture Notes", f, "sans"), st["title"]),
        HRFlowable(width="100%", thickness=2, color=INK, spaceBefore=6, spaceAfter=6),
        Paragraph(f"{len(sections)} sections  \u00b7  generated {generated}  \u00b7  DevDocs", st["meta"]),
        _gap(12),
    ]

    if sections:
        items = [
            Paragraph(f"<b>{i}.</b>&nbsp; {_plain(s['heading'], f)}", st["rev_bullet"])
            for i, s in enumerate(sections, start=1)
        ]
        story += [
            _box("What this lecture covers", items, st, f,
                 background=colors.HexColor("#FFF1C9"), border=colors.HexColor("#D9A43A")),
            _gap(14),
        ]
    return story


def _closing(data: dict, st, f: FontSet) -> list:
    story: list = []

    takeaways = data.get("key_takeaways") or []
    if takeaways:
        story += [CondPageBreak(120), _gap(8), _banner("K.", "Key Takeaways", st, f), _gap(8)]
        story += _bullets(takeaways, st, f)

    terms = data.get("revision_terms") or []
    if terms:
        story += [CondPageBreak(140), _gap(10), _banner("R.", "Revision Sheet", st, f), _gap(8)]
        story.append(_table_block(
            ["Term", "Meaning"], [[t["term"], t["meaning"]] for t in terms], st, f
        ))

    questions = data.get("interview_questions") or []
    if questions:
        story += [CondPageBreak(120), _gap(12), _banner("Q.", "Practice & Interview Questions", st, f), _gap(8)]
        for number, question in enumerate(questions, start=1):
            story.append(Paragraph(_inline(question, f), st["question"], bulletText=f"Q{number}."))

    warnings = data.get("warnings") or []
    if warnings:
        story += [_gap(14), _box(
            "Generation notes",
            [Paragraph(_plain(w, f), st["rev_bullet"]) for w in warnings[:8]],
            st, f, background=colors.HexColor("#F6F1EC"), border=LINE,
        )]
    return story


def build_story(data: dict, fonts: FontSet) -> list:
    st = _styles(fonts)
    story = _header(data, st, fonts)

    for number, section in enumerate(data.get("sections") or [], start=1):
        ctx = {"styles": st, "fonts": fonts, "section": number, "figure": 0}

        story += [CondPageBreak(110), _banner(f"{number}.", section["heading"], st, fonts), _gap(8)]

        for block in section.get("blocks") or []:
            story += _safe_block(block, ctx)

        revision = section.get("quick_revision") or []
        if revision:
            title = f"Quick Revision \u2014 {_plain(section['heading'], fonts, 'sans')}"
            box = _box(title, _bullets(revision, st, fonts, "rev_bullet"), st, fonts)
            story += [_gap(6), KeepTogether([box]), _gap(14)]
        else:
            story.append(_gap(10))

    story += _closing(data, st, fonts)
    return story


def render_notes_pdf(notes, out_path) -> Path:
    """Render `notes` (a Notes model or its dict) to a PDF at `out_path`."""
    data = notes.model_dump() if hasattr(notes, "model_dump") else dict(notes)
    fonts = load_fonts()
    story = build_story(data, fonts)

    footer_title = fonts.clean(str(data.get("title") or "Lecture Notes"), "sans")[:70]

    def draw_footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(fonts.sans, 8.5)
        canvas.setFillColor(MUTED)
        canvas.drawCentredString(PAGE_W / 2, 11 * mm, f"{footer_title}  \u00b7  {doc.page}")
        canvas.restoreState()

    out_path = Path(out_path)
    doc = BaseDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=MARGIN_X,
        rightMargin=MARGIN_X,
        topMargin=MARGIN_TOP,
        bottomMargin=MARGIN_BOTTOM,
        title=footer_title,
        author="DevDocs",
        subject="Personalised lecture notes",
    )
    frame = Frame(
        doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="body",
    )
    doc.addPageTemplates([PageTemplate(id="notes", frames=[frame], onPage=draw_footer)])
    doc.build(story)
    return out_path
