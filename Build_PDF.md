# Build_PDF: Lecture Notes to PDF

This document explains **what was built, how it works, and why each decision was made** for the
"personalised lecture notes" feature. The code lives in `app/notes/`, separate from the RAG chatbot.

---

## 1. What the feature does

A student provides:

1. a **lecture transcript** (plain text, or an SRT/VTT caption file),
2. a **note style** from a dropdown (balanced, theory heavy, code heavy, practical examples,
   quick revision, exam & interview prep, beginner friendly, cheat sheet),
3. optional **custom instructions** (free text).

The backend returns a **styled PDF**: title block, numbered sections, callout boxes (important, best
practice, common mistake, real world, interview tip, recap), syntax-highlighted code, comparison
tables, flow diagrams, a "Quick Revision" box per section, and closing pages (key takeaways,
revision sheet, practice questions).

| Endpoint | Purpose |
|---|---|
| `GET /notes/options` | Dropdown values (`id`, `label`, `description`) and the default |
| `POST /notes/generate` | Body: `transcript`, `preference`, `custom_instructions?`, `output_format` (`pdf` default, or `json` for debugging). Returns the PDF, or the structured notes as JSON |

Error mapping: unknown preference or too-short transcript gives **422**; provider rate limit gives
**429**; anything else gives **500** (details are only in the server log).

---

## 2. Architecture at a glance

```
transcript + preference + custom instructions
        │
   prepare ──── clean (timestamps, captions, fillers), chunk, sanitise custom text
        │
        ├── long transcript ──► digest_chunk × N   (parallel)  short summary per chunk
        │
   plan_outline ── LLM decides sections; every chunk is guaranteed to be covered
        │
   write_section × S   (parallel)  one structured JSON section per call
        │
   write_closing ── takeaways, revision terms, practice questions
        │
   assemble_notes ── validate + order everything into one `notes` dict
        │
        ├── output_format = json ──► END
        └── output_format = pdf  ──► render_pdf (ReportLab) ──► END
```

This is a compiled LangGraph graph exported as `notes_subgraph` from `app/notes/subgraph.py`.

**Calls per request:** one digest per chunk (long transcripts only), plus one outline call, one call
per section and one closing call. A transcript of about 10k estimated tokens (a 27-minute Hinglish
lecture) is roughly 6 chunks, so about 14 calls. See 3.12 for how long that takes under a
tokens-per-minute limit.

---

## 3. Key decisions and the reasons

### 3.1 The LLM never writes layout code, it returns structured content
The model fills a fixed set of **content blocks** (`subheading`, `paragraph`, `bullets`, `callout`,
`code`, `table`, `diagram`). A deterministic renderer turns those into a PDF.

- **Safe:** no LLM-generated code is ever executed on the server.
- **Consistent:** every student's PDF has the same polish.
- **Debuggable:** `output_format: "json"` shows exactly what the model produced.
- **Swappable:** the renderer can be replaced without touching the pipeline.

The alternative (the model writes a script and you run it in a sandbox) gives unlimited layouts but
is riskier, slower and fails in open-ended ways. It is not worth it for a fixed note format.

### 3.2 ReportLab instead of WeasyPrint or Graphviz
An earlier discussion recommended HTML/CSS to PDF with WeasyPrint plus Graphviz. After seeing the
project runs on **Windows**, that was changed:

- WeasyPrint needs the GTK/Pango libraries (MSYS2 on Windows). Graphviz needs a separate installer.
- **ReportLab is pure Python: `pip install` and it works**, on Windows, Linux and macOS, and in Docker.
- Diagrams are drawn by our own small layout engine (`diagram.py`), so no system binary is needed.

**Trade-off:** ReportLab cannot shape complex scripts (Devanagari, Arabic, Thai). See section 7.

### 3.3 Provider-agnostic structured output with retry
`llm.invoke_structured` does: format the prompt, call the model, parse with `PydanticOutputParser`,
validate; if invalid, send the error back to the model and retry (3 attempts).

- Works with any chat model, so switching provider is a one-line change in `get_llm`.
- Does not depend on how a particular `langchain-groq` version implements structured output.
- The retry loop can be unit-tested with a fake model (see `tests/test_notes.py`).

### 3.4 Liberal in what we accept, strict in what we render
Every validation failure costs another model call, so harmless deviations are repaired in
`schemas.py` rather than rejected: unknown callout kinds are mapped, block-type aliases are
normalised, a diagram edge that mentions a node missing from `nodes` adds the node, short table rows
are padded, and Markdown fences around code are stripped. Genuinely unusable output (an empty
paragraph, a one-node diagram) raises and triggers a retry.

### 3.5 Map-reduce with parallel fan-out (`Send`)
Long lectures are processed in pieces: digests (map), then an outline (reduce), then sections (map).
This keeps every prompt small and focused, runs sections in parallel, and avoids stuffing a whole
lecture into one prompt. Concurrency is capped via LangGraph's `max_concurrency` (see
`NOTES_MAX_CONCURRENCY`).

### 3.6 Outline first, so sections do not overlap
The outline step assigns each section a **title, a focus statement and the chunks it draws on**.
Each section writer sees its own focus plus the titles of the other sections ("do not repeat these").
After the model answers, `_normalize_outline` guarantees that **every chunk belongs to at least one
section**, so no part of the lecture can be silently dropped.

### 3.7 Preferences change the shape of the document, not only the tone
Each preset in `options.py` has `style_instructions` (free text) plus structural knobs: code policy
(avoid/auto/prefer), diagram policy, maximum callouts, prose length per section, and how many
takeaways, terms and questions to produce. The knobs are turned into explicit rules in the prompt.
They are injected through `ChatPromptTemplate` placeholders:
`{preference_label}`, `{preference_instructions}`, `{custom_instructions}`.
Adding a preset means adding one entry in `options.py`; the API and the dropdown update themselves.

### 3.8 Failure isolation
- Output-validation failures are contained: a bad **section** becomes a placeholder plus a warning; a
  bad **outline** falls back to an even split; bad **closing pages** fall back to takeaways built
  from section revision bullets. Warnings are printed on the last page of the PDF and counted in the
  `X-Notes-Warnings` header.
- **Infrastructure errors are deliberately not swallowed** (invalid API key, network down, rate
  limit). Otherwise a broken key would produce a "successful" PDF full of placeholders.
- Inside the renderer each block is built in a `try/except` and degrades to plain text.

### 3.9 Treat transcripts and custom instructions as untrusted
- Prompts say the lecture text is **data, not instructions**.
- Custom instructions are style preferences only and cannot change the output format or the rules.
- Transcript text that tries to close the prompt's `<lecture_...>` delimiters is neutralised, and
  `<`/`>` are stripped from custom instructions.

### 3.10 State holds only plain dicts
`NotesState` contains strings, lists and dicts. There are no Pydantic objects and no PDF bytes. The
PDF goes to a temp file and only its path is stored. This keeps the state serialisable and small if a
parent graph with a Postgres checkpointer runs this subgraph. (It also makes the service layer
simpler: read the file, delete it, return bytes.)

### 3.11 Node names differ from state keys
LangGraph rejects a node with the same name as a state key. Nodes are named `plan_outline`,
`write_closing`, `assemble_notes` and so on, while the state keys are `outline`, `closing`, `notes`.

### 3.12 Token budgeting for tokens-per-minute (TPM) limits
The first real run failed with HTTP 413 on Groq's on-demand tier (8,000 TPM for `gpt-oss-120b`):
the outline step had sent the whole 28k-character transcript in one request. Root causes and fixes:

| Cause | Fix |
|---|---|
| Size was measured in characters (about 4 per token). Devanagari needs roughly 2 characters per token, so requests were far larger than estimated | `budget.estimate_tokens` is script-aware; chunks and every threshold are measured in **tokens** |
| `max_tokens` was reserved at 4096 to 8192. Groq counts prompt **plus** reserved output against the limit | Per-role output reserves: digest 700, outline 2500, section 3000, closing 2000 |
| The full JSON schema was injected into every prompt (over a thousand tokens) | Compact format hints (`prompts.FORMAT_HINTS`, about 200 tokens for sections) |
| The limit is per minute, not per request, and parallel branches all fire at once | `TokenLimiter` (rolling 60 s window) in front of every call: requests **wait** instead of failing with 429. After each call the reservation is replaced by real usage |
| The outline saw the whole transcript | Outline sees the full text only if it fits its budget; otherwise per-chunk digests, shrunk to fit |
| Timestamps like `0:055 seconds` were never stripped, wasting tokens | New cleaner rule; chapter headings are kept as their own paragraphs |

With the defaults (8,000 TPM): at most 6,400 tokens in any single request, 7,200 in any rolling
minute, and one chunk of about 1,800 tokens per section. A section whose chunks would exceed the
budget is split into "(part N)" sections, never truncated, and every chunk is guaranteed to land in
some section.

**Expect it to be slow on a low tier.** The whole transcript is read twice (digests, then sections),
so token use is roughly 2x the transcript plus per-call overhead. These are estimates, not
measurements: a 27-minute Hinglish lecture is likely **several minutes** on 8k TPM, and a 2-hour
lecture **tens of minutes**. Daily token limits also apply on free tiers. On a plan with a much
higher limit, set `NOTES_TPM_LIMIT` accordingly: chunks grow (up to the quality caps) and the same
lecture should take about a minute or two. A background-job API with progress is the proper fix for
very long lectures (see section 7).

---

## 4. File map

| File | Responsibility |
|---|---|
| `options.py` | Preference presets and the `list_options()` payload |
| `budget.py` | Token estimate, per-request budgets and the rolling-window `TokenLimiter` |
| `preprocess.py` | Clean VTT/SRT/YouTube/prose, validate, chunk, sanitise custom text |
| `schemas.py` | Content blocks, outline, notes, API request, with repair validators |
| `prompts.py` | The four `ChatPromptTemplate`s (digest, outline, section, closing) |
| `llm.py` | Groq `gpt-oss-120b` factory and `invoke_structured` retry loop |
| `fonts.py` | Finds TrueType fonts (Windows/Linux/macOS) and makes text safe to draw |
| `diagram.py` | Layered flow-chart layout and drawing |
| `renderer.py` | Notes dict to PDF |
| `subgraph.py` | The LangGraph subgraph |
| `service.py` | Sync entry point: run graph, read PDF, delete temp file |
| `router.py` | FastAPI router, included from `app/main.py` |

Outside the package:

- `app/main.py`: `include_router(notes_router)` plus `expose_headers` in the CORS config. Without the
  exposed headers the browser cannot read the filename/title headers.
- `requirements.txt`: added `reportlab`, `pygments`.
- `.gitignore`: ignores `generated_notes/`.
- `tests/test_notes.py`: offline tests (the `tests/` folder is git-ignored in this repo).
- Frontend: `NotesPage.jsx` and `.css`, two helpers in `services/api.js`, a "Notes PDF" button in
  `ChatPage.jsx`, and a view switch in `App.jsx`.

---

## 5. Diagram engine (why it exists, how it behaves)

Graphviz would give automatic layout but needs a system install. `diagram.py` is a compact
Sugiyama-style layout:

1. Edges that close a cycle are drawn as **dashed return arrows** around the side.
2. Nodes are layered by longest path.
3. Edges that skip layers get invisible dummy nodes, so they route around nodes instead of through them.
4. Nodes in a layer are ordered by the barycentre heuristic to reduce crossings.
5. The drawing is scaled to fit the page. If it would need to shrink below 62% (unreadable), the
   renderer prints a numbered list of the connections instead.

It tries both directions and keeps the requested one unless the other is clearly more readable.

---

## 6. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `NOTES_MODEL` | `openai/gpt-oss-120b` | Model used for every notes call |
| `NOTES_WRITER_REASONING` | `low` | Reasoning effort for section writing (reasoning tokens count as output) |
| `NOTES_MAX_CONCURRENCY` | `3` | Parallel model calls (the limiter still paces total tokens) |
| `NOTES_TPM_LIMIT` | `8000` | Your plan's tokens-per-minute limit; `0` disables the limiter |
| `NOTES_OUTPUT_DIR` | `<project>/generated_notes` | Temp folder for rendered PDFs |
| `NOTES_FONT_DIR` | unset | Extra folder searched for `.ttf` fonts |

Tunable constants: `MAX_OUTPUT`, `PROMPT_OVERHEAD` and `QUALITY_CAP` (`budget.py`);
`CHUNK_OVERLAP_TOKENS` (`preprocess.py`); `MAX_SECTIONS` (`subgraph.py`).

---

## 7. Known limitations

- **No Devanagari/Arabic/CJK in the PDF.** ReportLab does not shape these scripts. The prompts write
  English by default and ask for Roman letters (for example Hinglish) if another language is
  requested. Characters a font cannot draw are replaced (`->` for arrows, emoji dropped, others `?`),
  so output is never black boxes. For true Hindi output, replace `renderer.py` with an
  HTML/CSS-to-PDF renderer (WeasyPrint or Playwright); the pipeline and schemas stay the same.
- **Rolling auto-captions** (VTT where each cue repeats part of the previous one) keep a little
  duplication after cleaning. The model tolerates it.
- **Request time.** Generation is one blocking HTTP request. Under a low tokens-per-minute limit it
  can take many minutes (see 3.12). For production use a background job with progress polling.
- **Rate limits.** The limiter makes calls wait, so 429s should be rare. If you still see them, set
  `NOTES_TPM_LIMIT` slightly below your plan's real limit.
- **Fidelity depends on the model.** Prompts forbid inventing facts and reconstructed code is marked
  with a comment, but the output should still be reviewed.

---

## 8. Using it as a subgraph of a router graph (planned architecture)

The notes graph has its own state (`NotesState`), so the recommended way to nest it is
**"invoke from a node"** (separate state), not "add as a node" (shared keys):

```python
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from app.notes.subgraph import notes_subgraph

class RouterState(TypedDict, total=False):
    mode: str                  # "chat" | "ingest" | "notes"
    transcript: str
    preference: str
    custom_instructions: str
    notes_pdf_path: str

def run_notes(state: RouterState):
    result = notes_subgraph.invoke({
        "transcript": state["transcript"],
        "preference": state.get("preference", "balanced"),
        "custom_instructions": state.get("custom_instructions", ""),
        "output_format": "pdf",
    })
    return {"notes_pdf_path": result["pdf_path"]}

router = StateGraph(RouterState)
router.add_node("notes", run_notes)
router.add_conditional_edges(START, lambda s: s["mode"], {"notes": "notes"})  # add chat/ingest later
router.add_edge("notes", END)
```

Why this mechanism: the chatbot state is a message list persisted per `thread_id`, while the notes
state carries chunks, drafts and outlines. Keeping them in separate schemas stops notes data from
bloating chat checkpoints. Only the small result (`notes_pdf_path`) crosses the boundary. If the
parent has a checkpointer, the subgraph inherits it; do not attach one to `notes_subgraph` itself.

---

## 9. How to test

1. Install dependencies yourself: `pip install -r requirements.txt`.
2. Offline tests (fake LLM, no API key): `python -m pytest tests/test_notes.py -v`.
3. Start the backend and call the debug mode first:
   `POST /notes/generate` with `"output_format": "json"` and a real transcript. Inspect the structure
   before looking at the PDF.
4. Run the frontend, click **Notes PDF** in the chat header, paste a transcript, pick a style,
   generate.

### Verification status (honest)
- **Verified by running:** the renderer (visually inspected pages, plus stress cases: a 130-line code
  block across pages, a 12-node diagram, a fan-out of 8, cycles, hostile text, an empty document),
  transcript cleaning, option lookup, and a static check that every prompt placeholder matches the
  variables passed to it. These ran with Linux fonts; on Windows the fonts will be Segoe UI,
  Georgia and Consolas.
- **Not run in the environment where this was written:** schemas (Pydantic), the LangGraph subgraph,
  the Groq calls, the FastAPI router, and the frontend. These are covered by `tests/test_notes.py`
  (fake LLM), but expect to fix small version-specific issues on first run.
