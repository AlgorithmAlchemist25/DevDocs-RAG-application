"""
Transcript preprocessing: cleaning, validation and chunking.

Lecture transcripts arrive in many shapes: raw text pasted from a video page,
YouTube auto-captions (every line repeated, timestamps everywhere), or SRT / VTT
files. Cleaning them first saves tokens and gives the LLM a much cleaner signal.

Only `chunk_transcript` needs LangChain; the import is lazy so the pure-text
helpers stay importable (and testable) on their own.
"""

import re

from .budget import CHUNK_TOKENS, estimate_tokens

# Chunks are sized in (estimated) TOKENS, not characters: Devanagari text needs
# roughly twice as many tokens per character as English. See budget.py.
CHUNK_OVERLAP_TOKENS = 40

MIN_TRANSCRIPT_CHARS = 200
MAX_CUSTOM_INSTRUCTION_CHARS = 1000

# --- patterns -------------------------------------------------------------

# "00:00:01.000 --> 00:00:03.500 align:start" (VTT) or "...,000 -->" (SRT).
# The trailing \n? removes the whole line, not just its text.
_CUE_TIMING = re.compile(
    r"^[ \t]*(?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3}[ \t]*-->.*$\n?", re.M
)
_VTT_HEADER = re.compile(r"^[ \t]*(?:WEBVTT.*|Kind:.*|Language:.*|NOTE\b.*)$\n?", re.M)
_CUE_INDEX = re.compile(r"^[ \t]*\d+[ \t]*$\n?", re.M)
_INLINE_CUE_TAGS = re.compile(r"<\d{1,2}:\d{2}:\d{2}[.,]\d{3}>|</?c(?:\.[\w.-]+)?>")
_SOUND_TAGS = re.compile(
    r"\[(?:music|applause|laughter|silence|noise|inaudible)\]"
    r"|\((?:music|applause|laughter)\)",
    re.I,
)

# A line that is nothing but a timestamp: "0:03", "[12:45]", "(1:02:33)"
_TIMESTAMP_ONLY_LINE = re.compile(
    r"^[ \t]*[\[(]?\d{1,2}:\d{2}(?::\d{2})?[\])]?[ \t]*$\n?", re.M
)
# A timestamp at the start of a line, followed by text: "12:45 - so today..."
_TIMESTAMP_PREFIX = re.compile(
    r"^[ \t]*[\[(]?\d{1,2}:\d{2}(?::\d{2})?[\])]?[ \t]*[-\u2013\u2014:]?[ \t]+", re.M
)

# Copy-pasted video transcripts often look like "0:055 seconds<text>" or
# "1:061 minute, 6 seconds<text>": an m:ss stamp with the spoken duration glued
# to it and the text glued after that.
_DURATION_STAMP = re.compile(
    r"^[ \t]*\d{1,2}:\d{2}(?::\d{2})?\d{1,2} (?:hours?|minutes?|seconds?)"
    r"(?:,? \d{1,2} (?:hours?|minutes?|seconds?))*[ \t]*",
    re.M,
)

_FILLERS = re.compile(r"\b(?:um+|uh+|erm|hmm+)\b[,.]?[ \t]*", re.I)
# Video chapter markers ("Chapter 3: Installing ..."): kept as their own paragraph
_HEADING = re.compile(r"^(?:chapter|section|part)\s+\d+\s*:", re.I)
_ZERO_WIDTH = re.compile(r"[\u200b\ufeff]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_transcript(raw: str) -> str:
    """Remove timestamps, caption markup, filler words and repeated lines."""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _ZERO_WIDTH.sub("", text)
    text = _CONTROL.sub("", text)

    caption_mode = False

    if text.lstrip().upper().startswith("WEBVTT"):
        text = _VTT_HEADER.sub("", text)
        caption_mode = True

    if _CUE_TIMING.search(text):
        text = _CUE_TIMING.sub("", text)
        text = _CUE_INDEX.sub("", text)
        caption_mode = True

    text = _INLINE_CUE_TAGS.sub("", text)
    text = _SOUND_TAGS.sub("", text)
    text = _DURATION_STAMP.sub("", text)

    if _TIMESTAMP_ONLY_LINE.search(text):
        text = _TIMESTAMP_ONLY_LINE.sub("", text)
        caption_mode = True
    text = _TIMESTAMP_PREFIX.sub("", text)

    text = _FILLERS.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)

    lines = [line.strip() for line in text.split("\n")]

    # Auto-captions repeat the previous line while scrolling: drop exact repeats.
    deduped: list[str] = []
    for line in lines:
        if line and deduped and deduped[-1] == line:
            continue
        deduped.append(line)

    non_empty = [line for line in deduped if line]
    if not non_empty:
        return ""

    average_length = sum(len(line) for line in non_empty) / len(non_empty)

    if caption_mode or average_length < 60:
        # Caption-style text: lines are sentence fragments, so flow them together,
        # but keep chapter headings on their own so chunks can follow chapters.
        paragraphs: list[str] = []
        current: list[str] = []
        for line in non_empty:
            if _HEADING.match(line):
                if current:
                    paragraphs.append(" ".join(current))
                    current = []
                paragraphs.append(line)
            else:
                current.append(line)
        if current:
            paragraphs.append(" ".join(current))
        text = "\n\n".join(paragraphs)
    else:
        text = "\n".join(deduped)

    text = re.sub(r"\n{3,}", "\n\n", text)

    # The prompts wrap lecture text in <lecture_...> tags; stop pasted text from
    # closing or faking those tags.
    text = re.sub(r"<(/?)\s*lecture_", r"< \1lecture_", text, flags=re.I)

    return text.strip()


def validate_transcript(cleaned: str) -> None:
    """Raise ValueError (shown to the user as a 422) if there is too little text."""
    if len(cleaned) < MIN_TRANSCRIPT_CHARS:
        raise ValueError(
            "The transcript is too short to build notes from "
            f"({len(cleaned)} characters after cleaning; at least "
            f"{MIN_TRANSCRIPT_CHARS} are needed). Paste more of the lecture."
        )


def chunk_transcript(text: str, chunk_tokens: int = CHUNK_TOKENS) -> list[str]:
    """
    Split a cleaned transcript into chunks of at most `chunk_tokens` estimated
    tokens, preferring paragraph, then sentence (including the Hindi danda), then
    word boundaries.
    """
    if estimate_tokens(text) <= chunk_tokens:
        return [text]

    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_tokens,
        chunk_overlap=CHUNK_OVERLAP_TOKENS,
        length_function=estimate_tokens,
        separators=["\n\n", "\n", ". ", "? ", "! ", "\u0964 ", " ", ""],
    )
    return [chunk.strip() for chunk in splitter.split_text(text) if chunk.strip()]


def clean_custom_instructions(text: str | None) -> str:
    """Single line, no control characters, no angle brackets, length-capped."""
    if not text:
        return ""
    text = _CONTROL.sub("", text)
    text = text.replace("<", " ").replace(">", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_CUSTOM_INSTRUCTION_CHARS]
