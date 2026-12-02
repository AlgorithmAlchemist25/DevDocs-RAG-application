import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Download, FileText, Loader2, Upload } from "lucide-react";
import { generateNotesPdf, getNotesOptions } from "../services/api";
import "./NotesPage.css";

// Must match the limits enforced by the backend (app/notes/preprocess.py, schemas.py)
const MIN_CHARS = 200;
const MAX_CHARS = 400000;
const MAX_CUSTOM_CHARS = 1000;

function NotesPage({ onBack }) {
  const [options, setOptions] = useState([]);
  const [preference, setPreference] = useState("");
  const [transcript, setTranscript] = useState("");
  const [customInstructions, setCustomInstructions] = useState("");

  const [loading, setLoading] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null); // { url, filename, title, warnings }

  const fileInput = useRef(null);

  // Dropdown values come from the backend, so new presets need no frontend change.
  useEffect(() => {
    let cancelled = false;

    getNotesOptions()
      .then((data) => {
        if (cancelled) return;
        setOptions(data.options);
        setPreference(data.default);
      })
      .catch(() => {
        if (!cancelled) {
          setError("Could not load the note styles. Is the backend running?");
        }
      });

    return () => {
      cancelled = true;
    };
  }, []);

  // Elapsed-time counter while generating
  useEffect(() => {
    if (!loading) return undefined;
    const started = Date.now();
    const id = setInterval(() => {
      setElapsed(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => clearInterval(id);
  }, [loading]);

  // Free the PDF blob when it is replaced or the page closes
  useEffect(() => {
    return () => {
      if (result?.url) URL.revokeObjectURL(result.url);
    };
  }, [result]);

  const selected = options.find((option) => option.id === preference);
  const length = transcript.trim().length;
  const canGenerate = !loading && Boolean(preference) && length >= MIN_CHARS;

  async function handleFile(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setTranscript(text.slice(0, MAX_CHARS));
    event.target.value = "";
  }

  async function handleGenerate() {
    setError("");
    setResult(null);
    setElapsed(0);
    setLoading(true);

    try {
      const data = await generateNotesPdf({
        transcript,
        preference,
        customInstructions: customInstructions.trim(),
      });

      setResult({
        url: URL.createObjectURL(data.blob),
        filename: data.filename,
        title: data.title,
        warnings: data.warnings,
      });
    } catch (err) {
      setError(
        err instanceof TypeError
          ? "Could not reach the server. Is the backend running?"
          : err.message || "Something went wrong.",
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="notes-page">
      <header className="notes-header">
        <button className="notes-back" onClick={onBack} disabled={loading}>
          <ArrowLeft size={18} />
          Back to chat
        </button>
        <h1>
          <FileText size={22} />
          Lecture notes to PDF
        </h1>
      </header>

      <main className="notes-main">
        <section className="notes-card">
          <label className="notes-label" htmlFor="notes-preference">
            Note style
          </label>
          <select
            id="notes-preference"
            value={preference}
            onChange={(event) => setPreference(event.target.value)}
            disabled={loading || options.length === 0}
          >
            {options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
          {selected && <p className="notes-hint">{selected.description}</p>}

          <div className="notes-label-row">
            <label className="notes-label" htmlFor="notes-transcript">
              Lecture transcript
            </label>
            <button
              type="button"
              className="notes-link-button"
              onClick={() => fileInput.current?.click()}
              disabled={loading}
            >
              <Upload size={14} />
              Load .txt / .srt / .vtt
            </button>
            <input
              ref={fileInput}
              type="file"
              accept=".txt,.srt,.vtt,text/plain"
              onChange={handleFile}
              hidden
            />
          </div>
          <textarea
            id="notes-transcript"
            className="notes-transcript"
            placeholder="Paste the transcript of the lecture here..."
            value={transcript}
            onChange={(event) => setTranscript(event.target.value)}
            maxLength={MAX_CHARS}
            disabled={loading}
          />
          <p className="notes-hint">
            {length.toLocaleString()} characters
            {length < MIN_CHARS && ` (at least ${MIN_CHARS} needed)`}
          </p>

          <label className="notes-label" htmlFor="notes-custom">
            Custom instructions <span>(optional)</span>
          </label>
          <textarea
            id="notes-custom"
            className="notes-custom"
            placeholder="e.g. Focus on the exam, keep it short, explain with analogies..."
            value={customInstructions}
            onChange={(event) => setCustomInstructions(event.target.value)}
            maxLength={MAX_CUSTOM_CHARS}
            disabled={loading}
          />
          <p className="notes-hint">
            {customInstructions.length}/{MAX_CUSTOM_CHARS}
          </p>

          <button
            className="notes-generate"
            onClick={handleGenerate}
            disabled={!canGenerate}
          >
            {loading ? (
              <>
                <Loader2 size={18} className="notes-spin" />
                Generating... {elapsed}s
              </>
            ) : (
              <>
                <FileText size={18} />
                Generate PDF notes
              </>
            )}
          </button>

          {loading && (
            <p className="notes-hint">
              Long lectures can take several minutes, especially on plans with a
              low tokens-per-minute limit: the notes are written section by
              section. Keep this tab open.
            </p>
          )}
          {error && <p className="notes-error">{error}</p>}
        </section>

        {result && (
          <section className="notes-card notes-result">
            <div className="notes-result-bar">
              <div>
                <strong>{result.title}</strong>
                {result.warnings > 0 && (
                  <p className="notes-warning">
                    {result.warnings} part(s) were simplified. Details are on
                    the last page of the PDF.
                  </p>
                )}
              </div>
              <a
                className="notes-download"
                href={result.url}
                download={result.filename}
              >
                <Download size={16} />
                Download PDF
              </a>
            </div>
            <iframe
              className="notes-preview"
              src={result.url}
              title="Notes preview"
            />
          </section>
        )}
      </main>
    </div>
  );
}

export default NotesPage;
