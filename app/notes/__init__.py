"""
Personalised lecture-notes feature (transcript -> structured notes -> PDF).

This package is deliberately isolated from the RAG chatbot and the document
ingestion code: it has its own state, prompts, LLM wrapper and renderer, and it
never touches the vector store or the chat checkpointer.

The whole pipeline is a compiled LangGraph graph that is designed to be used as
a SUBGRAPH of a larger router graph:

    from app.notes.subgraph import notes_subgraph

Module map
----------
options.py      preference presets offered in the UI dropdown
preprocess.py   transcript cleaning + chunking, custom-instruction sanitising
schemas.py      Pydantic models: content blocks, outline, notes, API request
prompts.py      ChatPromptTemplates (placeholders filled via input_variables)
llm.py          Groq model factory + structured-output call with retry
fonts.py        font discovery for the PDF (Windows / Linux / macOS)
diagram.py      small layered flow-chart drawer (no Graphviz needed)
renderer.py     structured notes -> PDF with ReportLab
subgraph.py     the LangGraph subgraph that ties everything together
service.py      thin synchronous entry point used by the API
router.py       FastAPI router (included from app/main.py)
"""
