
import { useState } from "react";
import {
  streamQuery,
  getConversation,
} from "../services/api";

function toText(content) {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((block) =>
        typeof block === "string" ? block : block?.text || ""
      )
      .join("");
  }
  return String(content ?? "");
}

function useChat() {
  const [threadId, setThreadId] = useState(
    () => crypto.randomUUID()
  );

  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Send question
  async function sendMessage(question) {
    if (!question.trim() || loading) return;

    setLoading(true);
    setError("");

    setMessages((previous) => [
      ...previous,
      {
        role: "user",
        content: question,
      },
      {
        role: "assistant",
        content: "",
      },
    ]);

    try {
      await streamQuery(question, threadId, (chunk) => {
        setMessages((previous) => {
          const updated = [...previous];
          const lastIndex = updated.length - 1;

          updated[lastIndex] = {
            ...updated[lastIndex],
            content: updated[lastIndex].content + chunk,
          };

          return updated;
        });
      });
    } catch (err) {
      setError(err.message);

      setMessages((previous) =>
        previous.filter(
          (message) =>
            message.role !== "assistant" ||
            message.content
        )
      );
    } finally {
      setLoading(false);
    }
  }

  // Start a new conversation
  function newChat() {
    if (loading) return;

    setThreadId(crypto.randomUUID());
    setMessages([]);
    setError("");
  }

  // Restore a saved conversation
  async function openConversation(id) {
    if (loading) return;

    setLoading(true);
    setError("");

    try {
      const history = await getConversation(id);

      const formattedMessages = history
        .filter(
          (message) =>
            message.type === "human" ||
            message.type === "ai"
        )
        .map((message) => ({
          role:
            message.type === "human"
              ? "user"
              : "assistant",
          content: toText(message.content),
        }));

      setThreadId(id);
      setMessages(formattedMessages);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return {
    threadId,
    messages,
    loading,
    error,
    sendMessage,
    newChat,
    openConversation,
  };
}

export default useChat;
