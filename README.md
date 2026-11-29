DevDocs — Knowledge, Connected.
Your documents. Your syllabus. Your AI.

DevDocs is an AI-powered personalized learning application that uses Retrieval-Augmented Generation (RAG) to provide answers grounded in uploaded study materials, academic notes and documentation.

Unlike general-purpose AI chatbots, DevDocs retrieves relevant information from its document knowledge base before generating a response. It is designed to acknowledge when the available information is insufficient instead of relying on outside knowledge.
Features
- Document-grounded AI conversations with real-time streaming responses.
- PDF upload directly from the chat composer, with automatic document ingestion and processing feedback.
- Context-aware follow-up questions and persistent conversation history.
- Automatic conversation titles, searchable chat history and new chat functionality.
- Modern React interface with a collapsible sidebar, animated welcome screen, custom typography and a forest-green, warm-ivory and champagne-gold color palette.
- Responsive, single-screen chat layout with a fixed composer and scrollable conversation area.
- Markdown-formatted responses, including tables and code blocks.
- Backend APIs for listing and deleting documents and renaming conversations.
- Summaries and revision notes through the existing grounded chat interface.
Technology Stack
Layer	Technology
Frontend	React.js, Vite, JavaScript, JSX, CSS
UI and formatting	Lucide React, React Markdown, Remark GFM
Backend	Python, FastAPI, Uvicorn
RAG orchestration	LangChain, LangGraph
PDF processing	PyMuPDF4LLMLoader
Chunking	MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
Embeddings	Voyage AI voyage-4-large
Vector storage	Supabase / PostgreSQL with pgvector
Response and title generation	Groq openai/gpt-oss-120b
Conversation persistence	LangGraph PostgreSQL checkpointer


Application Architecture
```mermaid
flowchart TD
    A[React + Vite Frontend] --> B[FastAPI Backend]
    B --> C[PDF Ingestion]
    C --> D[Markdown Conversion and Hybrid Chunking]
    D --> E[Voyage AI Embeddings]
    E --> F[(Supabase Vector Store)]
    B --> G[LangGraph RAG Pipeline]
    G --> H[Semantic Retrieval]
    H --> F
    F --> I[Retrieved Context]
    I --> J[Groq LLM]
    G --> K[(PostgreSQL Conversation Memory)]
    K --> J
    J --> L[Streaming Response]
    L --> A
```
Development Progress
Phase 1 — Environment Setup and Component Testing
The Python environment, dependency management and project structure were established. Individual LLM APIs, PDF loaders, text splitters and embedding models were evaluated. A local Qwen3-Embedding-4B model was previously tested before moving to the cloud-based Voyage AI embedding model.
Phase 2 — Document Ingestion Pipeline
The ingestion pipeline processes uploaded PDFs as follows:

PDF → Markdown conversion → Structural chunking → Size-based chunking → Embeddings → Vector storage
1. PyMuPDF4LLMLoader converts PDFs into structured Markdown, helping preserve headings, text, tables and code where supported by the extraction process.
2. MarkdownHeaderTextSplitter splits content using heading levels and retains heading metadata.
3. RecursiveCharacterTextSplitter further divides sections using a chunk size of 600 characters and an overlap of 75 characters.
4. Voyage AI voyage-4-large generates document embeddings.
5. Supabase stores document records in documents and chunk content, metadata and embeddings in document_chunks.
Pinecone was used in the initial prototype with a 1024-dimensional cosine-similarity index. The active implementation now uses Supabase for vector storage and document management.
Phase 3 — Retrieval and Response Generation
User query → Semantic retrieval → Retrieved context and conversation history → LLM → Streamed answer

The query is embedded using the same Voyage AI model used during ingestion. The retriever requests the four most relevant chunks using the Supabase match_document_chunks function. LangGraph coordinates retrieval and generation, and Groq generates the response using openai/gpt-oss-120b.

The system prompt prioritizes retrieved context, then relevant conversation history. If neither contains the complete answer, the model is instructed to respond with I don't know. This is a grounding safeguard, not a guarantee against hallucinations.

The initial generation pipeline used NVIDIA's hosted gpt-oss-20b model before transitioning to Groq. The original prototype was tested with relevant and out-of-domain questions, including How to make pizza?, which returned an insufficient-context response.
Phase 4 — FastAPI and Conversation Persistence
FastAPI exposes the RAG pipeline through HTTP endpoints. LangGraph uses a PostgreSQL checkpointer to store conversation state by thread ID. Conversation metadata is maintained in Supabase, and titles are generated automatically from the first question in a new conversation.

Document upload, listing and deletion are supported by the backend. Uploaded PDFs are processed into chunks and embeddings; the original uploaded file is handled temporarily during ingestion.
Phase 5 — React Frontend Migration
The original Streamlit prototype has been redesigned using React and Vite. The new frontend communicates with FastAPI directly and preserves the existing RAG pipeline and database.

The React workspace includes a premium visual theme, animated branding, a collapsible history sidebar, an adaptive upload/send button, live document-processing feedback, and progressively rendered AI responses. Streamlit is no longer required for the React-based application.
Project Structure
DevDocs-RAG-application/
├── app/
│   ├── config.py
│   ├── conversations.py
│   ├── generation.py
│   ├── graph.py
│   ├── ingestion.py
│   ├── main.py
│   ├── retrieval.py
│   ├── schemas.py
│   └── vector_store.py
├── documents/
├── frontend/
│   ├── public/
│   ├── src/
│   │   ├── components/
│   │   │   ├── ChatInput.jsx
│   │   │   ├── ChatMessage.jsx
│   │   │   └── Sidebar.jsx
│   │   ├── hooks/
│   │   │   └── useChat.js
│   │   ├── pages/
│   │   │   └── ChatPage.jsx
│   │   ├── services/
│   │   │   └── api.js
│   │   ├── App.jsx
│   │   ├── index.css
│   │   └── main.jsx
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   ├── package-lock.json
│   └── vite.config.js
├── .gitignore
├── requirements.txt
└── README.md
The tree shows the main application files; additional development and migration files may also be present.
Installation and Local Setup
Prerequisites
- Git
- Python 3.13 (the version specified in the original repository)
- Node.js LTS compatible with the project's Vite version, and npm
- Groq and Voyage AI API credentials
- Access to the configured Supabase project and its PostgreSQL database
1. Clone the Repository
git clone <repository-url>
cd DevDocs-RAG-application
Replace <repository-url> with the actual GitHub repository URL. Skip this step if the repository is already cloned.
2. Set Up the Python Backend
From the project root, using Windows PowerShell:
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
3. Configure Backend Environment Variables
Create a .env file in the project root:
GROQ_API_KEY=your_groq_api_key
VOYAGE_API_KEY=your_voyage_api_key
SUPABASE_URL=your_supabase_project_url
SUPABASE_KEY=your_supabase_key
DATABASE_URL=your_postgresql_connection_string
Use the existing DevDocs Supabase database or configure an equivalent database with the required tables, vector dimensions, permissions and match_document_chunks function. LangGraph initializes its checkpoint tables on startup when the connection has sufficient permissions. Never commit real credentials to GitHub.
4. Start the FastAPI Backend
In the project root:
python -m uvicorn app.main:app --reload --port 8000 --env-file .env
- Backend: http://127.0.0.1:8000
- Health check: http://127.0.0.1:8000/health
- Interactive API documentation: http://127.0.0.1:8000/docs
The backend must allow the React development origin through CORS.
5. Set Up and Start the React Frontend
Open a second terminal from the project root:
cd frontend
npm ci
Copy-Item .env.example .env
npm run dev
If .env.example is not available, create frontend/.env manually:
VITE_API_URL=http://127.0.0.1:8000
Open http://localhost:5173 (or the URL shown by Vite). Keep both terminals running. Only the public backend URL belongs in the frontend environment file; VITE_ variables are exposed to the browser.
6. Frontend Production Build
From the frontend directory:
npm run lint
npm run build
The production build is generated in frontend/dist/. Configure the deployed API URL and corresponding FastAPI CORS origins before deploying.
API Endpoints
Method	Endpoint	Description
GET	/health	Backend health check
POST	/query	Generate a plain-text streaming RAG response
GET	/conversations	List saved conversations
GET	/conversation/{thread_id}	Retrieve message history
POST	/conversation/title	Generate a conversation title
POST	/conversation	Create conversation metadata
GET	/conversation/{thread_id}/metadata	Retrieve conversation metadata
PATCH	/conversation/{thread_id}	Rename a conversation
POST	/documents/upload	Upload and ingest a PDF
GET	/documents	List ingested documents
DELETE	/documents/{document_id}	Delete a document and its chunks


Example request to POST /query:
{
  "query": "What is Retrieval-Augmented Generation?",
  "thread_id": "unique-conversation-uuid"
}
Testing and Validation
Before merging or deploying changes, verify that the backend health endpoint works, the React application builds, PDF ingestion succeeds, relevant queries return grounded responses, follow-up questions retain context, saved conversations can be restored and the composer remains visible on smaller screens. Test unsupported questions and invalid uploads as well. Delete only disposable test documents from the shared knowledge base.
Current Limitations and Future Scope
The current prototype supports PDF-based ingestion and a shared knowledge base. User authentication and per-user document isolation have not yet been implemented, so the application should not be publicly deployed with sensitive documents or credentials.

Future improvements include dedicated personalized notes generation, user accounts and isolated workspaces, an enhanced document library, source citations, additional file formats and further accessibility and performance improvements.