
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
