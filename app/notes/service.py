"""
Synchronous entry point used by the API.

Wraps the subgraph call, applies the concurrency limit, reads the generated PDF
from disk and deletes the temporary file.
"""

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .options import get_option
from .subgraph import notes_subgraph

logger = logging.getLogger("devdocs.notes.service")

# How many LLM calls may run at the same time (digests / sections). Lower this
# if your Groq plan rate-limits you (HTTP 429).
MAX_CONCURRENCY = int(os.getenv("NOTES_MAX_CONCURRENCY", "3"))


@dataclass
class NotesResult:
    title: str
    notes: dict
    pdf_bytes: bytes | None = None
    warnings: list[str] = field(default_factory=list)


def safe_filename(title: str) -> str:
    """ASCII-only file name stem for the Content-Disposition header."""
    stem = re.sub(r"[^A-Za-z0-9]+", "_", title or "").strip("_")
    return (stem[:60] or "lecture_notes")


def generate_notes(
    transcript: str,
    preference: str = "balanced",
    custom_instructions: str | None = None,
    output_format: str = "pdf",
) -> NotesResult:
    """
    Run the whole pipeline. Blocking: call it from a worker thread
    (the router uses run_in_threadpool).

    Raises ValueError for bad input (unknown preference, transcript too short).
    """
    get_option(preference)

    final_state = notes_subgraph.invoke(
        {
            "transcript": transcript,
            "preference": preference,
            "custom_instructions": custom_instructions or "",
            "output_format": output_format,
        },
        config={"max_concurrency": MAX_CONCURRENCY},
    )

    notes = final_state["notes"]
    pdf_bytes = None

    pdf_path = final_state.get("pdf_path")
    if pdf_path:
        path = Path(pdf_path)
        try:
            pdf_bytes = path.read_bytes()
        finally:
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                logger.warning("Could not delete temporary file %s", path)

    return NotesResult(
        title=notes["title"],
        notes=notes,
        pdf_bytes=pdf_bytes,
        warnings=notes.get("warnings", []),
    )
