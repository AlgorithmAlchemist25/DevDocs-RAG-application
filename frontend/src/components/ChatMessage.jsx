
import { Bot, User } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

function ChatMessage({ role, content }) {
  return (
    <div className={`message ${role}`}>
      <div className="message-avatar">
        {role === "user" ? <User size={20} /> : <Bot size={20} />}
      </div>

      <div className="message-content">
        <strong>
          {role === "user" ? "You" : "DevDocs"}
        </strong>

        <ReactMarkdown remarkPlugins={[remarkGfm]}>
          {content || "Thinking..."}
        </ReactMarkdown>
      </div>
    </div>
  );
}

export default ChatMessage;
