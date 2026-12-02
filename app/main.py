import logging
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.messages import HumanMessage, AIMessageChunk
from starlette.concurrency import run_in_threadpool

from .schemas import (
    QueryRequest, TitleRequest, TitleResponse,
    ConversationRequest, ConversationUpdateRequest,
    DocumentResponse, DeleteDocumentResponse,
)
from .graph import chatbot, checkpointer
from .generation import generate_chat_title, split_footer
from .conversations import (
    get_conversations,
    create_conversation,
    get_single_conversation,
    update_conversation,
    touch_conversation,
    conversation_exists,
    delete_conversation,
)
from .ingestion import ingest_document, delete_document, list_documents
from .notes.router import router as notes_router, EXPOSED_HEADERS as NOTES_EXPOSED_HEADERS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("devdocs.api")

ERROR_MESSAGE = (
    "\n\n⚠️ Something went wrong while generating the answer. Please try again."
)


app = FastAPI(
    title="DevDocs RAG API",
    description="RAG API for querying DevDocs knowledge base",
    version="0.2.0"
)


# CORS configuration
allowed_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=NOTES_EXPOSED_HEADERS,
)


# Lecture-notes -> PDF feature (isolated package: app/notes)
app.include_router(notes_router)


# Health check
@app.get("/health")
def check_health():
    return {'status': 'healthy'}


# Send a query to the LLM for getting RAG based response
@app.post("/query")
async def send_query(request: QueryRequest):

    # Create the conversation in database and generate the name
    if not conversation_exists(request.thread_id):
        title = await generate_chat_title(request.query)

        create_conversation(
            request.thread_id,
            title
        )

    config = {'configurable': {'thread_id': request.thread_id}}

    def generate_response():
        try:
            for message_chunk, metadata in chatbot.stream(
                {'messages': [HumanMessage(content=request.query)]},
                config=config,
                stream_mode='messages'
            ):
                if (
                    metadata.get('langgraph_node') == 'generate'
                    and isinstance(message_chunk, AIMessageChunk)
                    and message_chunk.content
                ):
                    yield message_chunk.content

            # Stream the "Sources" footer that the graph stored with the answer
            state = chatbot.get_state(config=config)
            messages = state.values.get('messages', [])
            if messages:
                content = messages[-1].content
                if isinstance(content, str):
                    footer = split_footer(content)[1]
                    if footer:
                        yield footer

        except Exception:
            # The HTTP 200 has already been sent, so surface the failure in the stream
            logger.exception("Streaming failed for thread %s", request.thread_id)
            yield ERROR_MESSAGE

        finally:
            try:
                touch_conversation(request.thread_id)
            except Exception:
                logger.exception("Could not update conversation timestamp")

    return StreamingResponse(
        generate_response(),
        media_type='text/plain'
    )


# Load the current conversations from langgraph state
@app.get("/conversation/{thread_id}")
def get_conversation(thread_id: str):
    state = chatbot.get_state(
        config={'configurable': {'thread_id': thread_id}}
    )

    messages = (state.values or {}).get('messages', [])

    return {'messages': [
            {'type': message.type,
             'content': message.content}

            for message in messages
            ]
        }


# Generate a title for the current conversation based on the very first prompt given
@app.post("/conversation/title", response_model=TitleResponse)
async def generate_conversation_title(request: TitleRequest):
    title = await generate_chat_title(request.query)

    return {'title': title}


# Create a new conversation in Supabase database
@app.post("/conversation")
def create_conversation_endpoint(request: ConversationRequest):

    result = create_conversation(
        request.thread_id,
        request.title
    )

    return {'conversation': result}


# Load all the conversations from supabase database for toggling through sidebar
@app.get("/conversations")
def get_conversations_endpoint():
    conversations = get_conversations()

    return {'conversations': conversations}


# Load a single conversation from supabase database
@app.get("/conversation/{thread_id}/metadata")
def get_conversation_endpoint(thread_id: str):

    conversation = get_single_conversation(thread_id)

    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    return {'conversation': conversation}


# Update a conversation name
@app.patch("/conversation/{thread_id}")
def update_conversation_endpoint(thread_id: str, request: ConversationUpdateRequest):
    conversation = update_conversation(
        thread_id,
        request.title
    )

    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    return {'conversation': conversation}


# Delete a conversation (metadata row and its saved chat history)
@app.delete("/conversation/{thread_id}")
def delete_conversation_endpoint(thread_id: str):
    success = delete_conversation(thread_id)

    try:
        checkpointer.delete_thread(thread_id)
    except Exception:
        logger.exception("Could not delete checkpoints for thread %s", thread_id)

    if not success:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found."
        )

    return {
        "success": True,
        "message": "Conversation deleted successfully."
    }


# ----------------------------------------
# Document Upload & Management
# ----------------------------------------

@app.post("/documents/upload", response_model=DocumentResponse)
async def upload_document(file: UploadFile = File(...)):
    """
    Upload a PDF document, chunk it, embed it, and store it in the vector store.
    Accepts only PDF files.
    """
    filename = file.filename or ""

    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    # Save the uploaded file to a temp location so PyMuPDF can read it.
    # mkstemp lets us close the handle before PyMuPDF opens it (needed on Windows).
    fd, tmp_name = tempfile.mkstemp(suffix=".pdf")
    tmp_path = Path(tmp_name)

    try:
        contents = await file.read()
        with os.fdopen(fd, "wb") as f:
            f.write(contents)

        # Ingestion is blocking (PDF parsing, embeddings, DB writes), so run it
        # in a worker thread to keep /query and the rest of the API responsive.
        result = await run_in_threadpool(ingest_document, tmp_path, filename)

    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Ingestion failed for %s", filename)
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {str(e)}")
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except PermissionError:
            pass  # Windows lock; the OS cleans up the temp dir later

    return DocumentResponse(
        document_id=result["document_id"],
        filename=filename,
        chunk_count=result["chunk_count"],
        message=f"Document '{filename}' ingested successfully with {result['chunk_count']} chunks.",
    )


@app.get("/documents")
def get_documents():
    """List all uploaded documents."""
    docs = list_documents()
    return {"documents": docs}


@app.delete("/documents/{document_id}", response_model=DeleteDocumentResponse)
def remove_document(document_id: int):
    """Delete a document and all its vector embeddings."""
    success = delete_document(document_id)

    if not success:
        raise HTTPException(status_code=404, detail="Document not found.")

    return DeleteDocumentResponse(
        success=True,
        message=f"Document {document_id} deleted successfully."
    )
