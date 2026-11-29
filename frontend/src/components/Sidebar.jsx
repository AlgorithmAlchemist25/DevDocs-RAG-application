
import { useState } from "react";
import {
  BookOpen,
  Plus,
  Search,
  MessageSquare,
  PanelLeftClose,
} from "lucide-react";

function Sidebar({
  conversations,
  threadId,
  loading,
  onNewChat,
  onOpenConversation,
  onClose,
}) {
  const [search, setSearch] = useState("");

  const filteredConversations = conversations.filter(
    (conversation) =>
      (conversation.title || "Untitled Chat")
        .toLowerCase()
        .includes(search.toLowerCase())
  );

  return (
    <aside className="sidebar" id="workspace-sidebar">

      {/* Branding */}
      <div className="sidebar-brand">
        <BookOpen size={25} strokeWidth={1.6} />
        <h2>devdocs.</h2>

        <button
          className="icon-button sidebar-close"
          onClick={onClose}
          aria-label="Close sidebar"
        >
          <PanelLeftClose size={19} />
        </button>
      </div>

      <p className="sidebar-tagline">
        YOUR LEARNING WORKSPACE
      </p>

      {/* New Chat */}
      <button
        className="sidebar-primary-button"
        onClick={onNewChat}
        disabled={loading}
      >
        <Plus size={19} />
        New conversation
      </button>

      {/* Search */}
      <div className="sidebar-search">
        <Search size={16} />

        <input
          type="search"
          placeholder="Search conversations"
          aria-label="Search conversations"
          value={search}
          onChange={(event) =>
            setSearch(event.target.value)
          }
        />
      </div>

      {/* Conversation History */}
      <section className="sidebar-section">
        <h3>Recent Chats</h3>

        {filteredConversations.length === 0 && (
          <p className="sidebar-muted">
            {search
              ? "No matching conversations."
              : "Your conversations will appear here."}
          </p>
        )}

        {filteredConversations.map((conversation) => (
          <button
            key={conversation.thread_id}
            className={`history-item ${
              conversation.thread_id === threadId
                ? "active"
                : ""
            }`}
            onClick={() =>
              onOpenConversation(conversation.thread_id)
            }
            disabled={loading}
            title={conversation.title}
          >
            <MessageSquare size={16} />

            <span>
              {conversation.title || "Untitled Chat"}
            </span>
          </button>
        ))}
      </section>

      {/* Footer */}
      <div className="sidebar-footer">
        <h4>Knowledge, connected.</h4>
        <p>Your documents. Your AI.</p>
        <span>DEV DOCS • LEARNING WORKSPACE</span>
      </div>

    </aside>
  );
}

export default Sidebar;
