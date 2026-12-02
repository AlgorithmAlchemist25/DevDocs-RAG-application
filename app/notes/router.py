"""
FastAPI router for the notes feature. Included from app/main.py:

    GET  /notes/options    dropdown values for the frontend
    POST /notes/generate   transcript + preference (+ custom text) -> PDF
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from .options import DEFAULT_PREFERENCE, get_option, list_options
from .schemas import NotesRequest
from .service import generate_notes, safe_filename

logger = logging.getLogger("devdocs.notes.router")

router = APIRouter(prefix="/notes", tags=["notes"])

# Headers the browser is allowed to read (also listed in CORS expose_headers).
EXPOSED_HEADERS = ["Content-Disposition", "X-Notes-Title", "X-Notes-Warnings"]


@router.get("/options")
def notes_options():
    return {"default": DEFAULT_PREFERENCE, "options": list_options()}


@router.post("/generate")
async def notes_generate(request: NotesRequest):
    try:
        get_option(request.preference)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))

    try:
        result = await run_in_threadpool(
            generate_notes,
            request.transcript,
            request.preference,
            request.custom_instructions,
            request.output_format,
        )
    except ValueError as error:
        # bad input detected inside the pipeline (e.g. transcript too short)
        raise HTTPException(status_code=422, detail=str(error))
    except Exception as error:
        status = getattr(error, "status_code", None)
        if type(error).__name__ == "RateLimitError" or status in (413, 429):
            logger.warning("Rate limited by the LLM provider: %s", error)
            raise HTTPException(
                status_code=429,
                detail="The AI provider's token limit was hit. Wait a minute and try again. "
                       "If this keeps happening, set NOTES_TPM_LIMIT to your plan's "
                       "tokens-per-minute limit or lower NOTES_MAX_CONCURRENCY.",
            )
        logger.exception("Notes generation failed")
        raise HTTPException(status_code=500, detail="Notes generation failed. Check the server logs.")

    if request.output_format == "json":
        return {"title": result.title, "warnings": result.warnings, "notes": result.notes}

    headers = {
        "Content-Disposition": f'attachment; filename="{safe_filename(result.title)}.pdf"',
        "X-Notes-Title": quote(result.title),
        "X-Notes-Warnings": str(len(result.warnings)),
        "Access-Control-Expose-Headers": ", ".join(EXPOSED_HEADERS),
    }
    return Response(content=result.pdf_bytes, media_type="application/pdf", headers=headers)
