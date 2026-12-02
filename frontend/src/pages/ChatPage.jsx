
import { useEffect, useRef, useState } from "react";

import {
  BookOpen,
  FileText,
  Plus,
  PanelLeftOpen,
  PanelLeftClose,
} from "lucide-react";

import ChatMessage from "../components/ChatMessage";
import ChatInput from "../components/ChatInput";
import Sidebar from "../components/Sidebar";

import useChat from "../hooks/useChat";
import {
  getConversations,
  deleteConversation,
} from "../services/api";

function ChatPage({ onOpenNotes }) {
  const {
    threadId,
    messages,
    loading,
    error,
    sendMessage,
    newChat,
    openConversation,
  } = useChat();

  const [sidebarOpen, setSidebarOpen] = useState(
    () => window.innerWidth > 768
  );

  const [conversations, setConversations] = useState([]);
  const [historyError, setHistoryError] = useState("");
  const [searchQuery, setSearchQuery] = useState("");

  const bottomRef = useRef(null);

  // Load and refresh conversation history
  useEffect(() => {
    if (loading) return;

    let active = true;

    getConversations()
      .then((data) => {
        if (active) {
          setConversations(data);
          setHistoryError("");
        }
      })
      .catch(() => {
        if (active) {
          setHistoryError(
            "Could not load conversation history."
          );
        }
      });

    return () => {
      active = false;
    };
  }, [loading]);

  // Scroll to latest message
  useEffect(() => {
    if (messages.length > 0) {
      bottomRef.current?.scrollIntoView({
        block: "end",
      });
    }
  }, [messages]);

  function closeOnMobile() {
    if (window.innerWidth <= 768) {
      setSidebarOpen(false);
    }
  }

  function handleNewChat() {
    newChat();
    closeOnMobile();
  }

  function handleOpenConversation(id) {
    openConversation(id);
    closeOnMobile();
  }

  // Delete conversation after confirmation in Sidebar
  async function handleDeleteConversation(id) {
    try {
      setHistoryError("");

      await deleteConversation(id);

      // Remove deleted conversation from sidebar
      setConversations((previous) =>
        previous.filter(
          (conversation) => conversation.thread_id !== id
        )
      );

      // Reset workspace if the deleted chat is currently open
      if (threadId === id) {
        newChat();
      }
    } catch (err) {
      setHistoryError(
        "Could not delete conversation. Please try again."
      );
    }
  }

  return (
    <div className="app-layout">

      {/* Mobile overlay */}
      {sidebarOpen && (
        <button
          className="sidebar-backdrop"
          onClick={() => setSidebarOpen(false)}
          aria-label="Close sidebar"
        />
      )}

      {/* Sidebar */}
      {sidebarOpen && (
        <Sidebar
          conversations={conversations}
          currentThreadId={threadId}
          onSelectConversation={handleOpenConversation}
          onNewChat={handleNewChat}
          onDeleteConversation={handleDeleteConversation}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
        />
      )}

      {/* Main Workspace */}
      <div className="chat-page">

        {/* Header */}
        <header className="chat-header">
          <div className="brand">

            <button
              className="icon-button sidebar-toggle"
              onClick={() =>
                setSidebarOpen((previous) => !previous)
              }
              aria-label="Toggle sidebar"
              aria-expanded={sidebarOpen}
              aria-controls="workspace-sidebar"
            >
              {sidebarOpen ? (
                <PanelLeftClose size={22} />
              ) : (
                <PanelLeftOpen size={22} />
              )}
            </button>

            <BookOpen size={26} strokeWidth={1.7} />
            <h2>devdocs.</h2>

          </div>

          <div
            className="header-actions"
            style={{ display: "flex", gap: "0.6rem", alignItems: "center" }}
          >
            {onOpenNotes && (
              <button
                className="new-chat-button"
                onClick={onOpenNotes}
                disabled={loading}
              >
                <FileText size={18} />
                Notes PDF
              </button>
            )}

            <button
              className="new-chat-button"
              onClick={handleNewChat}
              disabled={loading}
            >
              <Plus size={18} />
              New Chat
            </button>
          </div>
        </header>

        {/* Main Chat Area */}
        <main className="chat-messages">

          {/* Welcome Screen */}
          {messages.length === 0 && (
            <div className="welcome">

              <div className="welcome-emblem">
                <div className="welcome-icon">
                  <BookOpen
                    size={36}
                    strokeWidth={1.5}
                  />
                </div>

                <span
                  className="welcome-spark one"
                  aria-hidden="true"
                >
                  ✦
                </span>

                <span
                  className="welcome-spark two"
                  aria-hidden="true"
                >
                  ✧
                </span>
              </div>

              <p className="eyebrow">
                Your personal learning space
              </p>

              <h1>
                Knowledge, <em>connected.</em>
              </h1>

              <p>
                Your documents. Your syllabus. Your AI.
              </p>

              <p>
                Explore complex concepts, ask meaningful
                questions and discover a smarter way to learn.
              </p>

              <div className="welcome-pill">
                Powered by your study materials
              </div>

            </div>
          )}

          {/* Messages */}
          {messages.map((message, index) => (
            <ChatMessage
              key={index}
              role={message.role}
              content={
                message.content ||
                (loading
                  ? "Thinking..."
                  : "No response received.")
              }
            />
          ))}

          <div ref={bottomRef} />

        </main>

        {/* Chat Input */}
        <footer className="chat-footer">

          {loading && (
            <p className="loading" role="status">
              DevDocs is processing your request...
            </p>
          )}

          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}

          {historyError && (
            <p className="error" role="alert">
              {historyError}
            </p>
          )}

          <ChatInput
            onSend={sendMessage}
            loading={loading}
          />

          <p className="disclaimer">
            Grounded in your documents. Always verify
            important information.
          </p>

        </footer>

      </div>
    </div>
  );
}

export default ChatPage;
