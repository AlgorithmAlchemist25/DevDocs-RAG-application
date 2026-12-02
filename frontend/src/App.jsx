import { useState } from "react";

import ChatPage from "./pages/ChatPage";
import NotesPage from "./pages/NotesPage";

function App() {
  const [view, setView] = useState("chat"); // "chat" | "notes"

  // Both pages stay mounted and only one is shown, so switching views does not
  // lose the open conversation or a transcript that is half pasted.
  return (
    <>
      <div style={{ display: view === "chat" ? "contents" : "none" }}>
        <ChatPage onOpenNotes={() => setView("notes")} />
      </div>

      <div style={{ display: view === "notes" ? "contents" : "none" }}>
        <NotesPage onBack={() => setView("chat")} />
      </div>
    </>
  );
}

export default App;
