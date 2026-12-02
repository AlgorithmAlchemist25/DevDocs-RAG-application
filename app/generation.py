import logging
import re

from langchain_groq import ChatGroq
from dotenv import load_dotenv
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)

load_dotenv()

logger = logging.getLogger("devdocs.generation")

# How many previous messages (human + AI) are shown to the LLM.
MAX_HISTORY_MESSAGES = 8

# Appended to answers that were grounded in the student's documents.
SOURCES_MARKER = "\n\n---\n**Sources:** "
NOT_FOUND_PREFIX = "i couldn't find this in your uploaded notes"


# ----------------------------
# Helpers
# ----------------------------

def _as_text(content) -> str:
    """Message content can be a plain string or a list of content blocks."""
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


def split_footer(text: str) -> tuple[str, str]:
    """Split an answer into (body, sources_footer). Footer is '' if absent."""
    body, marker, rest = text.partition(SOURCES_MARKER)
    return (body, marker + rest) if marker else (text, "")


def with_sources_footer(answer: str, sources: list[str]) -> str:
    """Append the list of source documents, unless the answer says nothing was found."""
    normalized = answer.strip().lower().replace("\u2019", "'")
    if not sources or normalized.startswith(NOT_FOUND_PREFIX):
        return answer
    return answer + SOURCES_MARKER + ", ".join(sources)


def prepare_history(messages: list[BaseMessage]) -> list[BaseMessage]:
    """
    Keep only the last few human/AI turns and strip the sources footer so the
    model never learns to imitate it.
    """
    cleaned: list[BaseMessage] = []
    for message in messages:
        text = _as_text(message.content).strip()
        if not text:
            continue
        if message.type == "human":
            cleaned.append(HumanMessage(content=text))
        elif message.type == "ai":
            cleaned.append(AIMessage(content=split_footer(text)[0].strip()))
    return cleaned[-MAX_HISTORY_MESSAGES:]


# ----------------------------
# 1. Follow-up question rewriting
# ----------------------------

condense_model = ChatGroq(
    model="openai/gpt-oss-120b",
    temperature=0,
    max_tokens=512,
    reasoning_effort="low",
)

condense_prompt = ChatPromptTemplate.from_messages([
    (
        "system",
        """You rewrite a student's latest message into a standalone search query for a document search engine.

Rules:
- Resolve pronouns and references ("it", "that", "the second point", "explain more", "give an example") using the conversation so the query makes sense on its own.
- Keep technical terms, names and acronyms exactly as written.
- If the message is already standalone, return it unchanged.
- Do NOT answer the question. Do NOT add information that is not in the conversation.
- Output only the rewritten query on a single line."""
    ),
    MessagesPlaceholder(variable_name="history"),
    ("human", "Latest message: {question}\n\nStandalone query:"),
])

condense_chain = condense_prompt | condense_model


def condense_query(question: str, history: list[BaseMessage]) -> str:
    """Turn a follow-up into a standalone query. Falls back to the raw question."""
    history = prepare_history(history)
    if not history:
        return question

    try:
        raw = _as_text(
            condense_chain.invoke({"question": question, "history": history}).content
        ).strip()
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        rewritten = lines[0].strip("\"'` ") if lines else ""
        return rewritten or question
    except Exception:
        logger.exception("Query rewriting failed; using the raw question.")
        return question


# ----------------------------
# 2. Response Generation
# ----------------------------

model1 = ChatGroq(
    model="openai/gpt-oss-120b",
    temperature=0.1,
    max_tokens=2048,
    reasoning_effort="low",
)

prompt = ChatPromptTemplate.from_messages([
    (
        "system",
        """You are DevDocs, a study assistant for students. You answer using the student's own uploaded notes and textbooks, which are provided as numbered excerpts under [RETRIEVED CONTEXT].

How to answer:
1. Ground every factual statement in the retrieved excerpts. Combine excerpts when needed and explain in your own words; do not copy them verbatim unless asked.
2. The earlier conversation is for understanding what the student is referring to ("it", "that example", "the previous point") and for requests about the conversation itself (summarise, simplify, give an example, continue, translate). Facts you already stated earlier in this conversation may be reused.
3. If the excerpts cover only part of the question, answer that part and clearly say which part is not in the student's notes.
4. If neither the excerpts nor the conversation contain the answer, reply starting with: "I couldn't find this in your uploaded notes." You may then suggest how to rephrase the question or what material to upload. Never invent facts and never use outside knowledge to fill gaps.
5. For greetings, thanks and small talk, reply briefly and naturally without referring to the excerpts.

Style: clear, student-friendly and concise. Use Markdown: short paragraphs, bullet lists, **bold** for key terms, code blocks for code, tables for comparisons. Do not mention "excerpts" or retrieval and do not write a sources list; it is added automatically. Reply in the language of the student's question."""
    ),

    MessagesPlaceholder(variable_name="history"),

    (
        "human",
        """[RETRIEVED CONTEXT]
{context}

[STUDENT QUESTION]
{question}

[QUESTION UNDERSTOOD AS]
{standalone_query}"""
    ),
])

chain = prompt | model1


def generate(
    question: str,
    standalone_query: str,
    history: list[BaseMessage],
    context: str,
):
    """Streams the response as LangChain AIMessageChunk objects."""

    return chain.stream({
        "question": question,
        "standalone_query": standalone_query,
        "history": prepare_history(history),
        "context": context or "(no relevant excerpts were found)",
    })


# ----------------------------
# 3. Chat Title Generation
# ----------------------------

model2 = ChatGroq(
    model="openai/gpt-oss-120b",
    temperature=0,
    max_tokens=256,
    reasoning_effort="low",
)

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_TITLE_STRIP = " \"'`*#.:-\u201c\u201d"


def _fallback_title(query: str) -> str:
    words = query.split()[:5]
    return " ".join(words)[:60] or "New conversation"


def _clean_title(raw: str, query: str) -> str:
    lines = [line.strip() for line in _as_text(raw).splitlines() if line.strip()]
    title = lines[0] if lines else ""

    # The model sometimes appends a translation in another script.
    # Only keep CJK characters if the student actually wrote in CJK.
    if not _CJK.search(query):
        title = _CJK.sub("", title)

    title = re.sub(r"\s+", " ", title).strip(_TITLE_STRIP)
    title = " ".join(title.split()[:5])

    return title[:60] or _fallback_title(query)


async def generate_chat_title(query: str) -> str:
    """Never raises: a failed title must not block the answer."""

    messages = [
        SystemMessage(
            content=(
                "Write a SHORT title (2 to 5 words) for a chat that starts with "
                "the user's message. Focus on the key topic words. "
                "Write the title in the same language as the user's message. "
                "If the message is in English, the title must be entirely in "
                "English: no translations and no other languages or scripts. "
                "Output only the title, with no quotes or punctuation."
            )
        ),
        HumanMessage(content=query),
    ]

    try:
        response = await model2.ainvoke(messages)
        return _clean_title(response.content, query)
    except Exception:
        logger.exception("Title generation failed; using fallback.")
        return _fallback_title(query)
