import { useState } from "react";
import {
  ACCEPTED_FILES,
  MAX_TEXT_CHARS,
  MAX_UPLOAD_BYTES,
  createManuscript,
  errorMessage,
  type ManuscriptReport,
} from "../../api/manuscripts";

type Mode = "file" | "text";
const MIN_WORDS = 30;

/** Checks the backend would also make, so an obvious mistake fails at once
 * instead of after an upload. Returns an error message, or null. */
export function checkFile(file: File | null): string | null {
  if (!file) return "Choose a PDF or Word (.docx) file.";
  if (!/\.(pdf|docx)$/i.test(file.name)) return "Only PDF and Word (.docx) files are supported.";
  if (file.size > MAX_UPLOAD_BYTES) return `The file is larger than ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB.`;
  return null;
}

export function checkText(text: string): string | null {
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  if (words < MIN_WORDS) return `Paste at least ${MIN_WORDS} words (you have ${words}).`;
  if (text.length > MAX_TEXT_CHARS) return `The text is longer than ${MAX_TEXT_CHARS.toLocaleString()} characters.`;
  return null;
}

/** File or pasted text in, a stored report out (onDone gets it). */
export default function UploadForm({ onDone }: { onDone: (r: ManuscriptReport) => void }) {
  const [mode, setMode] = useState<Mode>("file");
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const problem = mode === "file" ? checkFile(file) : checkText(text);
    if (problem) {
      setError(problem);
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const report = await createManuscript(mode === "file" ? { file: file!, title } : { text, title });
      onDone(report);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const tab = (m: Mode, label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={mode === m}
      onClick={() => {
        setMode(m);
        setError(null);
      }}
      className={`-mb-px border-b-2 px-3 py-2 text-sm ${mode === m ? "border-accent font-medium text-accent" : "border-transparent text-muted hover:text-ink"}`}
    >
      {label}
    </button>
  );

  return (
    <form onSubmit={submit} className="mt-5 max-w-3xl" aria-label="Analyse a manuscript">
      <div role="tablist" aria-label="Input" className="flex gap-1 border-b border-rule">
        {tab("file", "Upload a file")}
        {tab("text", "Paste text")}
      </div>

      <div role="tabpanel" className="mt-4 space-y-4">
        {mode === "file" ? (
          <label className="flex flex-col text-sm">
            PDF or Word (.docx), up to {MAX_UPLOAD_BYTES / (1024 * 1024)} MB. Scanned pages are read with OCR, which takes longer.
            <input
              type="file"
              accept={ACCEPTED_FILES}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="mt-1 text-sm file:mr-3 file:rounded-sm file:border file:border-rule-strong file:bg-sheet file:px-3 file:py-1.5"
            />
          </label>
        ) : (
          <label className="flex flex-col text-sm">
            Abstract or full text
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={10}
              className="mt-1 rounded-sm border border-rule-strong bg-sheet px-2.5 py-1.5 font-serif text-[15px] leading-relaxed"
            />
          </label>
        )}
        <label className="flex flex-col text-sm">
          Title (optional, otherwise taken from the document)
          <input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} className="mt-1 rounded-sm border border-rule-strong bg-sheet px-2.5 py-1.5" />
        </label>
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm text-warn">
          {error}
        </p>
      )}

      <button type="submit" disabled={busy} className="mt-4 rounded-sm bg-accent px-4 py-1.5 font-medium text-white hover:bg-ink disabled:opacity-60">
        {busy ? "Analysing…" : "Analyse"}
      </button>
      <p className="mt-2 text-xs text-muted">
        Only you can see your manuscripts. The extracted text is stored so you can re-run the comparison; the original file is not kept, and
        nothing is added to the research corpus.
      </p>
    </form>
  );
}
