import logging

from .vector_store import vector_store

logger = logging.getLogger("devdocs.retrieval")

TOP_K = 6


def retrieve(query: str, k: int = TOP_K) -> list[dict]:
    """
    Semantic search over the stored chunks.

    Returns a list of {"content", "source"} dicts, de-duplicated.
    """
    docs = vector_store.similarity_search(query, k=k)

    results: list[dict] = []
    seen: set[str] = set()

    for doc in docs:
        text = (doc.page_content or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)

        metadata = doc.metadata or {}
        results.append({
            "content": text,
            "source": metadata.get("source"),
        })

    logger.info(
        "Retrieved %d chunk(s) for query %r from sources %s",
        len(results),
        query,
        sorted({r["source"] or "unknown" for r in results}),
    )

    return results


def format_context(chunks: list[dict]) -> str:
    """Render retrieved chunks as numbered excerpts for the prompt."""
    blocks = []
    for index, chunk in enumerate(chunks, start=1):
        source = chunk.get("source") or "unknown"
        blocks.append(f"[Excerpt {index} | {source}]\n{chunk['content']}")
    return "\n\n".join(blocks)


def unique_sources(chunks: list[dict]) -> list[str]:
    """Source file names in order of first appearance."""
    sources: list[str] = []
    for chunk in chunks:
        source = chunk.get("source")
        if source and source not in sources:
            sources.append(source)
    return sources
