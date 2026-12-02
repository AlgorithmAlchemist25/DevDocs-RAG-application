import logging
import time
from pathlib import Path

from langchain_pymupdf4llm import PyMuPDF4LLMLoader
from langchain_text_splitters import (
    MarkdownHeaderTextSplitter,
    RecursiveCharacterTextSplitter,
)

from .config import embedding_model
from .vector_store import supabase

logger = logging.getLogger("devdocs.ingestion")


# --------------------------------------------------
# Configuration
# --------------------------------------------------

HEADER_KEYS = ["Main_Topic", "Sub_Section", "Nested_Topic"]

headers_to_split_on = [
    ("#", HEADER_KEYS[0]),
    ("##", HEADER_KEYS[1]),
    ("###", HEADER_KEYS[2]),
]

markdown_splitter = MarkdownHeaderTextSplitter(
    headers_to_split_on=headers_to_split_on
)

size_text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=1000,
    chunk_overlap=150,
)

MIN_CHUNK_CHARS = 30      # ignore page-number / whitespace-only fragments
EMBED_BATCH_SIZE = 64     # chunks per embedding request
INSERT_BATCH_SIZE = 100   # rows per Supabase insert request


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def _build_chunks(markdown_document: str, filename: str) -> list[dict]:
    """
    Split markdown into chunks. Every chunk is prefixed with its heading path
    (e.g. "[Transformers > Attention]") so the topic name is part of the
    embedded text, and carries the source filename in its metadata.
    """
    structural_chunks = markdown_splitter.split_text(markdown_document)
    pieces = size_text_splitter.split_documents(structural_chunks)

    chunks = []
    for piece in pieces:
        text = piece.page_content.strip()
        if len(text) < MIN_CHUNK_CHARS:
            continue

        section = " > ".join(
            piece.metadata[key] for key in HEADER_KEYS if piece.metadata.get(key)
        )

        chunks.append({
            "content": f"[{section}]\n{text}" if section else text,
            "metadata": {
                **piece.metadata,
                "source": filename,
                "section": section,
            },
        })

    return chunks


def _embed_with_retry(texts: list[str], attempts: int = 3) -> list[list[float]]:
    for attempt in range(1, attempts + 1):
        try:
            return embedding_model.embed_documents(texts)
        except Exception:
            if attempt == attempts:
                raise
            wait = 2 ** attempt
            logger.warning("Embedding batch failed (attempt %d); retrying in %ds", attempt, wait)
            time.sleep(wait)


def _embed_all(texts: list[str]) -> list[list[float]]:
    embeddings: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        embeddings.extend(_embed_with_retry(texts[start:start + EMBED_BATCH_SIZE]))
    return embeddings


# --------------------------------------------------
# Ingest a single PDF (given its path on disk)
# --------------------------------------------------

def ingest_document(file_path: Path, original_filename: str) -> dict:
    """
    Load, chunk, embed and store one PDF document.

    Order matters for atomicity: everything that can fail without touching the
    database (parsing, chunking, embedding) happens first. The document row is
    only created once all embeddings exist, and is removed again if inserting
    the chunks fails, so there are never orphan documents.

    Re-uploading a file with the same name replaces the old copy.

    Returns a dict with document_id and chunk_count.
    Raises ValueError for PDFs without extractable text; other exceptions
    propagate to the caller.
    """

    # 1. Load document -> markdown
    loader = PyMuPDF4LLMLoader(file_path=str(file_path), mode="single")
    documents = loader.load()
    markdown_document = documents[0].page_content if documents else ""

    if not markdown_document.strip():
        raise ValueError(
            "No extractable text found. The PDF may be scanned images; run OCR first."
        )

    # 2. Split into chunks
    chunks = _build_chunks(markdown_document, original_filename)
    if not chunks:
        raise ValueError("The document produced no usable text chunks.")

    # 3. Embed everything before touching the database
    embeddings = _embed_all([chunk["content"] for chunk in chunks])

    # 4. Create the document record
    document_response = (
        supabase
        .table("documents")
        .insert({"filename": original_filename})
        .execute()
    )
    document_id = document_response.data[0]["id"]

    # 5. Insert chunks in batches; roll back the document on any failure
    rows = [
        {
            "document_id": document_id,
            "content": chunk["content"],
            "metadata": chunk["metadata"],
            "embedding": embedding,
        }
        for chunk, embedding in zip(chunks, embeddings)
    ]

    try:
        for start in range(0, len(rows), INSERT_BATCH_SIZE):
            supabase.table("document_chunks").insert(
                rows[start:start + INSERT_BATCH_SIZE]
            ).execute()
    except Exception:
        logger.exception("Chunk insert failed; rolling back document %s", document_id)
        try:
            delete_document(document_id)
        except Exception:
            logger.exception("Rollback of document %s failed", document_id)
        raise

    # 6. Replace any earlier upload of the same file (best effort)
    try:
        previous = (
            supabase.table("documents")
            .select("id")
            .eq("filename", original_filename)
            .neq("id", document_id)
            .execute()
        )
        for row in previous.data:
            delete_document(row["id"])
    except Exception:
        logger.exception("Could not remove older copies of %s", original_filename)

    return {"document_id": document_id, "chunk_count": len(rows)}


# --------------------------------------------------
# Delete a document and all its chunks
# --------------------------------------------------

def delete_document(document_id: int) -> bool:
    """
    Remove a document record and its chunks from Supabase.
    Chunks are deleted explicitly first, so this works with or without
    ON DELETE CASCADE on the foreign key.
    """
    supabase.table("document_chunks").delete().eq("document_id", document_id).execute()

    response = (
        supabase.table("documents")
        .delete()
        .eq("id", document_id)
        .execute()
    )

    return len(response.data) > 0


# --------------------------------------------------
# List all ingested documents
# --------------------------------------------------

def list_documents() -> list:
    response = (
        supabase.table("documents")
        .select("id, filename, created_at")
        .order("created_at", desc=True)
        .execute()
    )
    return response.data
