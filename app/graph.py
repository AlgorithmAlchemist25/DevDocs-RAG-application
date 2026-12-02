import logging
import os
from typing import Annotated, TypedDict

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .generation import condense_query, generate, with_sources_footer
from .retrieval import format_context, retrieve, unique_sources

load_dotenv()

logger = logging.getLogger("devdocs.graph")


class QueryState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    standalone_query: str
    context: str
    sources: list[str]


def _text(message: BaseMessage) -> str:
    content = message.content
    return content if isinstance(content, str) else str(content)


# 1. Rewrite follow-up questions so retrieval works on their own
def rewrite_query(state: QueryState):
    question = _text(state["messages"][-1])
    history = state["messages"][:-1]

    standalone = condense_query(question, history)
    logger.info("Query %r rewritten as %r", question, standalone)

    return {"standalone_query": standalone}


# 2. Retrieve relevant chunks
def retrieve_chunks(state: QueryState):
    query = state.get("standalone_query") or _text(state["messages"][-1])
    chunks = retrieve(query)

    return {
        "context": format_context(chunks),
        "sources": unique_sources(chunks),
    }


# 3. Generate the grounded answer
def generate_response(state: QueryState):
    question = _text(state["messages"][-1])
    history = state["messages"][:-1]

    stream = generate(
        question=question,
        standalone_query=state.get("standalone_query") or question,
        history=history,
        context=state.get("context", ""),
    )

    full_chunk = None
    for chunk in stream:
        full_chunk = chunk if full_chunk is None else full_chunk + chunk

    if full_chunk is None:
        raise RuntimeError("The model returned no output.")

    answer = with_sources_footer(_text(full_chunk), state.get("sources", []))

    # Preserve the id from the streamed chunks. This stops add_messages
    # from treating the final result as a NEW message.
    return {"messages": [AIMessage(content=answer, id=full_chunk.id)]}


graph = StateGraph(QueryState)

graph.add_node("rewrite", rewrite_query)
graph.add_node("retrieve", retrieve_chunks)
graph.add_node("generate", generate_response)

graph.add_edge(START, "rewrite")
graph.add_edge("rewrite", "retrieve")
graph.add_edge("retrieve", "generate")
graph.add_edge("generate", END)


# ----------------------------------------
# Postgres checkpointer (chat history) using a connection pool
# ----------------------------------------
# A single long-lived connection dies after Supabase's idle timeout.
# The pool validates connections before use and recycles old ones.
# prepare_threshold=None is required for Supabase's transaction pooler (port 6543).

DB_URI = os.getenv("DATABASE_URL")

if not DB_URI:
    raise ValueError("DATABASE_URL is missing.")

pool = ConnectionPool(
    conninfo=DB_URI,
    min_size=1,
    max_size=10,
    max_idle=300,
    max_lifetime=1800,
    timeout=30,
    kwargs={
        "autocommit": True,
        "prepare_threshold": None,
        "row_factory": dict_row,
    },
    check=ConnectionPool.check_connection,
    open=True,
)

checkpointer = PostgresSaver(pool)
checkpointer.setup()

chatbot = graph.compile(checkpointer=checkpointer)
