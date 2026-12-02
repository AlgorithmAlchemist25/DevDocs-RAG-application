
const API_URL = (
  import.meta.env.VITE_API_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

async function request(path, options = {}) {
  const response = await fetch(`${API_URL}${path}`, options);

  if (!response.ok) {
    const error = await response.text();
    throw new Error(error || `HTTP Error ${response.status}`);
  }

  return response;
}

// Check backend status
export async function checkHealth() {
  const response = await request("/health");
  return response.json();
}

// Get all conversations
export async function getConversations() {
  const response = await request("/conversations");
  const data = await response.json();
  return data.conversations;
}

// Get previous chat messages
export async function getConversation(threadId) {
  const response = await request(`/conversation/${threadId}`);
  const data = await response.json();
  return data.messages;
}
// Delete a conversation
export async function deleteConversation(threadId) {
  const response = await request(`/conversation/${threadId}`, {
    method: "DELETE",
  });

  return response.json();
}

// Get uploaded documents
export async function getDocuments() {
  const response = await request("/documents");
  const data = await response.json();
  return data.documents;
}

// Upload PDF document
export async function uploadDocument(file) {
  const formData = new FormData();
  formData.append("file", file);

  const response = await request("/documents/upload", {
    method: "POST",
    body: formData,
  });

  return response.json();
}

// Delete document
export async function deleteDocument(documentId) {
  const response = await request(`/documents/${documentId}`, {
    method: "DELETE",
  });

  return response.json();
}

// Send a question and receive streamed AI response
export async function streamQuery(query, threadId, onChunk) {
  const response = await request("/query", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      query: query,
      thread_id: threadId,
    }),
  });

  if (!response.body) {
    throw new Error("Streaming is unavailable");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");

  try {
    while (true) {
      const { done, value } = await reader.read();

      if (done) break;

      const chunk = decoder.decode(value, { stream: true });
      onChunk(chunk);
    }

    onChunk(decoder.decode());
  } finally {
    reader.releaseLock();
  }
}

// ---------------------------------------------------------------------------
// Lecture notes -> PDF
// ---------------------------------------------------------------------------

// Dropdown values: { default, options: [{ id, label, description }] }
export async function getNotesOptions() {
  const response = await request("/notes/options");
  return response.json();
}

// Turn FastAPI's {"detail": ...} error body into a readable message
async function readError(response) {
  const text = await response.text();
  try {
    const detail = JSON.parse(text).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => item.msg).join("; ");
    }
  } catch {
    // not JSON, fall through
  }
  return text || `HTTP Error ${response.status}`;
}

// Generate the notes PDF. Resolves to { blob, filename, title, warnings }.
// This can take a minute or more for long transcripts.
export async function generateNotesPdf({
  transcript,
  preference,
  customInstructions,
}) {
  const response = await fetch(`${API_URL}/notes/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      transcript,
      preference,
      custom_instructions: customInstructions || null,
      output_format: "pdf",
    }),
  });

  if (!response.ok) {
    throw new Error(await readError(response));
  }

  const disposition = response.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const rawTitle = response.headers.get("X-Notes-Title");

  return {
    blob: await response.blob(),
    filename: match ? match[1] : "lecture_notes.pdf",
    title: rawTitle ? decodeURIComponent(rawTitle) : "Lecture notes",
    warnings: Number(response.headers.get("X-Notes-Warnings") || 0),
  };
}
