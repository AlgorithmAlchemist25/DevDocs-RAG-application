
import { useState, useRef } from "react";

import {
  ArrowUp,
  Paperclip,
  FileText,
  LoaderCircle,
  CheckCircle2,
  AlertCircle,
  X,
} from "lucide-react";

import { uploadDocument } from "../services/api";

function ChatInput({ onSend, loading }) {
  const [input, setInput] = useState("");
  const [uploading, setUploading] = useState(false);
  const [documentName, setDocumentName] = useState("");
  const [uploadStatus, setUploadStatus] = useState("");
  const [uploadMessage, setUploadMessage] = useState("");

  const fileInputRef = useRef(null);

  const busy = loading || uploading;

  // Send a question
  function handleSubmit(event) {
    event.preventDefault();

    const question = input.trim();

    if (!question || busy) return;

    onSend(question);
    setInput("");
  }

  // Open the file selection window
  function openFilePicker() {
    if (busy) return;

    fileInputRef.current?.click();
  }

  // Upload PDF to FastAPI
  async function handleFileUpload(event) {
    const file = event.target.files?.[0];

    if (!file || busy) return;

    event.target.value = "";

    setDocumentName(file.name);
    setUploadMessage("");

    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setUploadStatus("error");
      setUploadMessage("Please select a PDF document.");
      return;
    }

    setUploading(true);
    setUploadStatus("processing");

    try {
      const result = await uploadDocument(file);

      setUploadStatus("success");

      setUploadMessage(
        `Document ready. ${result.chunk_count} chunks processed.`
      );
    } catch (error) {
      setUploadStatus("error");
      setUploadMessage(
        error.message || "Document upload failed."
      );
    } finally {
      setUploading(false);
    }
  }

  // Dismiss upload notification
  function clearUploadStatus() {
    setDocumentName("");
    setUploadStatus("");
    setUploadMessage("");
  }

  return (
    <div className="composer-wrapper">

      {/* Document Upload Status */}

      {uploadStatus && (
        <div className={`upload-card ${uploadStatus}`}>

          <div className="upload-file-icon">
            <FileText size={23} strokeWidth={1.7} />
          </div>

          <div className="upload-details">

            <strong>{documentName}</strong>

            <span>
              {uploading
                ? "Processing your study material..."
                : uploadMessage}
            </span>

            {uploading && (
              <div className="upload-progress">
                <div />
              </div>
            )}

          </div>

          {uploading && (
            <LoaderCircle
              size={22}
              className="upload-spinner"
            />
          )}

          {uploadStatus === "success" && (
            <CheckCircle2 size={22} />
          )}

          {uploadStatus === "error" && (
            <AlertCircle size={22} />
          )}

          {!uploading && (
            <button
              type="button"
              className="upload-dismiss"
              onClick={clearUploadStatus}
              aria-label="Dismiss upload notification"
            >
              <X size={17} />
            </button>
          )}

        </div>
      )}

      {/* Chat Input */}

      <form
        className="chat-input"
        onSubmit={handleSubmit}
      >

        {/* Hidden PDF File Input */}

        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,application/pdf"
          onChange={handleFileUpload}
          hidden
          disabled={busy}
        />

        {/* Question Input */}

        <input
          type="text"
          value={input}
          onChange={(event) =>
            setInput(event.target.value)
          }
          placeholder="What would you like to understand today?"
          aria-label="Your question"
          autoComplete="off"
          disabled={busy}
        />

        {/* Dynamic Upload / Send Button */}

        {input.trim() ? (
          <button
            type="submit"
            className="composer-action"
            aria-label="Send question"
            title="Send question"
            disabled={busy}
          >
            <ArrowUp size={23} strokeWidth={2} />
          </button>
        ) : (
          <button
            type="button"
            className="composer-action"
            aria-label="Upload PDF"
            title="Upload study material"
            onClick={openFilePicker}
            disabled={busy}
          >
            {uploading ? (
              <LoaderCircle
                size={23}
                className="upload-spinner"
              />
            ) : (
              <Paperclip
                size={23}
                strokeWidth={1.8}
              />
            )}
          </button>
        )}

      </form>

    </div>
  );
}

export default ChatInput;
