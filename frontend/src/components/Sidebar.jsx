import { MessageSquare, Plus, Search, Trash2 } from "lucide-react";

function Sidebar({
  conversations,
  currentThreadId,
  onSelectConversation,
  onNewChat,
  onDeleteConversation,
  searchQuery,
  onSearchChange,
}) {
  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <h1>devdocs.</h1>
      </div>

      <div className="sidebar-content">
        <p className="sidebar-label">YOUR LEARNING WORKSPACE</p>

        <button className="new-chat-button" onClick={onNewChat}>
          <Plus size={18} />
          <span>New conversation</span>
        </button>

        <div className="search-container">
          <Search size={16} />
          <input
            type="text"
            placeholder="Search conversations"
            value={searchQuery || ""}
            onChange={(e) => onSearchChange(e.target.value)}
          />
        </div>

        <div className="recent-chats">
          <p className="sidebar-label">RECENT CHATS</p>

          {(conversations || [])
            .filter((conversation) =>
              String(conversation.title || "No document was provided.")
                .toLowerCase()
                .includes(String(searchQuery || "").toLowerCase())
            )
            .map((conversation) => (
              <div
                className="dd-history-row"
                key={conversation.thread_id}
              >
                <button
                  className={`dd-history-item ${
                    currentThreadId === conversation.thread_id
                      ? "active"
                      : ""
                  }`}
                  onClick={() =>
                    onSelectConversation(conversation.thread_id)
                  }
                  title={conversation.title || "No document was provided."}
                >
                  <MessageSquare size={17} className="dd-history-icon" />

                  <span>
                    {conversation.title || "No document was provided."}
                  </span>
                </button>

                <button
                  className="dd-history-delete"
                  title="Delete conversation"
                  aria-label="Delete conversation"
                  onClick={(e) => {
                    e.stopPropagation();

                    if (
                      window.confirm(
                        "Are you sure you want to delete this conversation?"
                      )
                    ) {
                      onDeleteConversation(conversation.thread_id);
                    }
                  }}
                >
                  <Trash2 size={16} />
                </button>
              </div>
            ))}
        </div>
      </div>
    </aside>
  );
}

export default Sidebar;