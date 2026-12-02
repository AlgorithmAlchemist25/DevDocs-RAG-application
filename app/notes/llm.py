"""
LLM access for the notes pipeline.

Same model as the rest of the app (Groq `openai/gpt-oss-120b`), but with its
own settings, tuned for plans with a tokens-per-minute (TPM) limit:

* Every role (digest / outline / section / closing) reserves only as many
  OUTPUT tokens as it needs (budget.MAX_OUTPUT). Groq counts prompt tokens
  PLUS this reserve against the limit, so a huge max_tokens wastes budget.
* A TokenLimiter paces the requests so that parallel calls never exceed the
  per-minute budget: they wait instead of failing with HTTP 429.
* The prompt carries a compact format hint instead of the full JSON schema
  (the schema alone cost well over a thousand tokens per call).

Structured output strategy
--------------------------
Every call does:   prompt -> model -> PydanticOutputParser -> validate
and, if parsing/validation fails, sends the error back to the model and asks
for a corrected answer (up to MAX_ATTEMPTS). This works with any chat model
and is easy to unit-test with a fake model.
"""

import logging
import os
from functools import lru_cache
from typing import TypeVar

from dotenv import load_dotenv
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel

from .budget import MAX_OUTPUT, estimate_tokens, make_limiter
from .prompts import FORMAT_HINTS

load_dotenv()

logger = logging.getLogger("devdocs.notes.llm")

NOTES_MODEL = os.getenv("NOTES_MODEL", "openai/gpt-oss-120b")
MAX_ATTEMPTS = 3

# Shared by all threads. Tests set this to None to skip waiting.
_limiter = make_limiter()

T = TypeVar("T", bound=BaseModel)


class NotesGenerationError(RuntimeError):
    """The model could not produce valid output after all attempts."""


@lru_cache(maxsize=None)
def get_llm(role: str = "section"):
    """
    role: "digest" | "outline" | "section" | "closing"

    Imported lazily so that importing this module never requires an API key.
    Reasoning tokens count as output, so reasoning is kept low by default
    (raise NOTES_WRITER_REASONING if you have the token budget for it).
    """
    from langchain_groq import ChatGroq

    is_writer = role == "section"
    return ChatGroq(
        model=NOTES_MODEL,
        temperature=0.2 if is_writer else 0,
        max_tokens=MAX_OUTPUT[role],
        reasoning_effort=os.getenv("NOTES_WRITER_REASONING", "low") if is_writer else "low",
        max_retries=4,
    )


def as_text(content) -> str:
    """Message content can be a string or a list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return str(content or "")


def _feedback(error: Exception, truncated: bool) -> str:
    if truncated:
        return (
            "Your previous answer was cut off because it was too long. "
            "Return the complete JSON object again, but SHORTER: fewer blocks, "
            "shorter text, no optional content. No Markdown fences."
        )
    return (
        "Your previous answer could not be used:\n"
        f"{str(error)[:1200]}\n\n"
        "Return ONLY the corrected JSON object. No explanations and no Markdown fences."
    )


def _estimate_messages(messages) -> int:
    return sum(estimate_tokens(as_text(m.content)) + 4 for m in messages)


def _actual_tokens(response, fallback: int) -> int:
    usage = getattr(response, "usage_metadata", None) or {}
    return int(usage.get("total_tokens") or fallback)


def _was_truncated(response) -> bool:
    metadata = getattr(response, "response_metadata", None) or {}
    return metadata.get("finish_reason") == "length"


def invoke_structured(
    prompt: ChatPromptTemplate,
    variables: dict,
    schema: type[T],
    *,
    role: str = "section",
    attempts: int = MAX_ATTEMPTS,
) -> T:
    """
    Fill `prompt` with `variables`, call the model and return a validated
    `schema` instance. `{format_instructions}` is supplied automatically.

    Raises NotesGenerationError when the output stays invalid after `attempts`
    tries, or when a request would be too large for the token limit.
    Infrastructure errors (network, auth, provider rate limits) are NOT caught
    here: they propagate so the caller can fail fast instead of producing a
    document full of placeholders.
    """
    parser = PydanticOutputParser(pydantic_object=schema)
    format_hint = FORMAT_HINTS.get(schema.__name__) or parser.get_format_instructions()
    messages = prompt.format_messages(**variables, format_instructions=format_hint)

    model = get_llm(role)
    reserve = MAX_OUTPUT.get(role, 2000)
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        reservation = None
        estimate = _estimate_messages(messages) + reserve

        if _limiter is not None:
            if estimate > _limiter.limit:
                raise NotesGenerationError(
                    f"A {schema.__name__} request would need about {estimate} tokens, "
                    f"more than the per-minute limit ({_limiter.limit}). "
                    "Raise NOTES_TPM_LIMIT if your plan allows more."
                )
            reservation = _limiter.acquire(estimate)

        response = model.invoke(messages)

        if _limiter is not None:
            _limiter.settle(reservation, _actual_tokens(response, estimate))

        text = as_text(response.content)
        try:
            return parser.parse(text)
        except OutputParserException as error:
            last_error = error
            truncated = _was_truncated(response)
            logger.warning(
                "%s output invalid (attempt %d/%d%s): %s",
                schema.__name__, attempt, attempts,
                ", cut off" if truncated else "", str(error)[:300],
            )
            messages = [
                *messages,
                AIMessage(content=text[:3000] or "(empty answer)"),
                HumanMessage(content=_feedback(error, truncated)),
            ]

    raise NotesGenerationError(
        f"The model returned invalid {schema.__name__} output after {attempts} attempts: "
        f"{str(last_error)[:300]}"
    )
