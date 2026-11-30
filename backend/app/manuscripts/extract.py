"""
Text extraction for manuscripts (plan section 3.1).

Inputs are untrusted, so every limit is enforced here before a parser sees
the data: total size, the type (by magic bytes, never the file name), PDF
page count, and the uncompressed size of a DOCX archive. Parser failures
become an ExtractionError with an HTTP status the router passes through;
nothing from the file is ever executed or rendered as HTML.

The original bytes are not kept anywhere. Callers get the cleaned text plus
best-effort title / abstract guesses and notices describing what was done.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import dataclass, field

from app.manuscripts import ocr

log = logging.getLogger("researchgraph.manuscripts")

MAX_BYTES = 10 * 1024 * 1024          # per upload
MAX_PAGES = 60                        # PDF pages read
MAX_CHARS = 200_000                   # text kept (paste or extracted)
MAX_DOCX_UNCOMPRESSED = 50 * 1024 * 1024
MIN_WORDS = 30                        # below this there is nothing to analyse
MIN_PAGE_CHARS = 20                   # a PDF page with less text than this is treated as an image

PDF, DOCX, TEXT = "pdf", "docx", "text"


class ExtractionError(Exception):
    """A user-facing failure: `status` is the HTTP code to answer with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Extracted:
    kind: str
    text: str
    title: str | None = None
    abstract: str | None = None
    pages: int | None = None
    ocr_pages: int = 0
    notices: list[str] = field(default_factory=list)


# ---- type detection ---------------------------------------------------------

def sniff(data: bytes) -> str:
    """'pdf' or 'docx' from the content itself; 415 otherwise."""
    if data[:5] == b"%PDF-":
        return PDF
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "word/document.xml" in zf.namelist():
                    return DOCX
        except zipfile.BadZipFile:
            pass
    raise ExtractionError(415, "Unsupported file type: upload a PDF or a Word (.docx) document")


# ---- parsers ----------------------------------------------------------------

def _from_pdf(data: bytes) -> tuple[str, str | None, int, list[str], int]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    notices: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError(422, "The PDF is password-protected")
        total = len(reader.pages)
        parts = []
        for page in reader.pages[:MAX_PAGES]:
            parts.append(page.extract_text() or "")
        meta_title = (reader.metadata.title if reader.metadata else None) or None
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError, RecursionError) as exc:
        log.info("PDF parse failed: %s", exc)
        raise ExtractionError(422, "Could not read the PDF (it may be damaged)") from exc
    if total > MAX_PAGES:
        notices.append(f"Only the first {MAX_PAGES} of {total} pages were read.")

    blank = [i for i, p in enumerate(parts) if len("".join(p.split())) < MIN_PAGE_CHARS]
    ocr_count = 0
    if blank and ocr.available():
        recognised = ocr.ocr_pages(data, blank)
        for i, text in recognised.items():
            if len("".join(text.split())) >= MIN_PAGE_CHARS:
                parts[i] = text
                ocr_count += 1
        if ocr_count:
            notices.append(
                f"{ocr_count} {'page was' if ocr_count == 1 else 'pages were'} read with OCR (text recognition "
                "from the page image), so some words may be misread."
            )
        if len(blank) > ocr.MAX_PAGES:
            notices.append(f"OCR is limited to {ocr.MAX_PAGES} pages; later image-only pages were skipped.")
    text_pages = sum(1 for p in parts if len("".join(p.split())) >= MIN_PAGE_CHARS)
    if text_pages == 0:
        if ocr.available():
            raise ExtractionError(422, "No readable text was found in the PDF, even with OCR")
        raise ExtractionError(422, "The PDF has no text layer (scanned image?) and OCR is not available")
    if text_pages < len(parts):
        notices.append(f"{len(parts) - text_pages} of {len(parts)} pages had no extractable text.")
    return "\n".join(parts), str(meta_title) if meta_title else None, total, notices, ocr_count


def _from_docx(data: bytes) -> tuple[str, str | None]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if sum(i.file_size for i in zf.infolist()) > MAX_DOCX_UNCOMPRESSED:
                raise ExtractionError(413, "The Word document is too large once uncompressed")
    except zipfile.BadZipFile as exc:
        raise ExtractionError(422, "Could not read the Word document (it may be damaged)") from exc

    import docx

    try:
        document = docx.Document(io.BytesIO(data))
        lines = [p.text for p in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                lines.append(" ".join(cell.text for cell in row.cells))
        title = document.core_properties.title or None
    except ExtractionError:
        raise
    except Exception as exc:              # noqa: BLE001 -- python-docx raises many types on bad input
        log.info("DOCX parse failed: %s", exc)
        raise ExtractionError(422, "Could not read the Word document (it may be damaged)") from exc
    return "\n".join(lines), title


# ---- clean-up and structure -------------------------------------------------

_HYPHEN_BREAK = re.compile(r"(\w)-\n(?=[a-z])")
_SPACES = re.compile(r"[ \t\f\v ]+")
_REFERENCES = re.compile(r"^\s*(?:\d+\.?|[IVX]+\.)?\s*(references|bibliography|works cited|literature cited)\s*:?\s*$", re.I | re.M)
_ABSTRACT = re.compile(r"^\s*abstract\b[\s:.\-—–]*", re.I | re.M)
_ABSTRACT_END = re.compile(
    r"^\s*(?:(?:\d+|[IVX]+)\.?\s*)?(introduction|keywords|key words|index terms|background)\b", re.I | re.M
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean(raw: str) -> str:
    text = _CONTROL.sub(" ", raw.replace("\r\n", "\n").replace("\r", "\n"))
    text = _HYPHEN_BREAK.sub(r"\1", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:                    # collapse runs of blank lines
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def strip_references(text: str) -> tuple[str, bool]:
    """Cut the reference list so cited titles don't become keywords. Only a
    heading in the last 70% of the text counts, so a table of contents line
    near the top never truncates the paper."""
    floor = int(len(text) * 0.3)
    hits = [m for m in _REFERENCES.finditer(text) if m.start() >= floor]
    if not hits:
        return text, False
    return text[: hits[-1].start()].rstrip(), True


def find_abstract(text: str) -> str | None:
    m = _ABSTRACT.search(text[:20_000])
    if not m:
        return None
    rest = text[m.end():]
    end = _ABSTRACT_END.search(rest)
    abstract = rest[: end.start()] if end else rest[:3000]
    abstract = " ".join(abstract.split())[:3000]
    return abstract if len(abstract.split()) >= 15 else None


_BAD_META_TITLE = re.compile(r"^(microsoft word|untitled|document\d*$)|\.(docx?|pdf|tex)$", re.I)


def guess_title(text: str, meta_title: str | None) -> str | None:
    if meta_title:
        t = " ".join(meta_title.split())
        if 3 <= len(t.split()) <= 40 and not _BAD_META_TITLE.search(t):
            return t[:300]
    for line in text.split("\n")[:15]:
        words = line.split()
        if 3 <= len(words) <= 30 and not _ABSTRACT.match(line) and not re.search(r"@|https?://|arxiv", line, re.I):
            return line[:300]
    return None


# ---- entry point ------------------------------------------------------------

def extract(*, data: bytes | None = None, text: str | None = None, title: str | None = None) -> Extracted:
    """Exactly one of `data` (file bytes) or `text` (pasted)."""
    if (data is None) == (text is None):
        raise ExtractionError(422, "Send either a file or text, not both")
    meta_title = None
    notices: list[str] = []
    pages = None
    ocr_count = 0
    if data is not None:
        if len(data) > MAX_BYTES:
            raise ExtractionError(413, f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB")
        kind = sniff(data)
        if kind == PDF:
            raw, meta_title, pages, notices, ocr_count = _from_pdf(data)
        else:
            raw, meta_title = _from_docx(data)
    else:
        kind, raw = TEXT, text or ""
        if len(raw) > MAX_CHARS * 2:
            raise ExtractionError(413, f"The text is longer than {MAX_CHARS:,} characters")

    body = clean(raw)
    body, cut = strip_references(body)
    if cut:
        notices.append("The references section was left out of the analysis.")
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS]
        notices.append(f"Only the first {MAX_CHARS:,} characters were analysed.")
    if len(body.split()) < MIN_WORDS:
        raise ExtractionError(422, f"Too little text to analyse: at least {MIN_WORDS} words are needed")

    abstract = find_abstract(body)
    if abstract is None and kind != TEXT:
        notices.append("No abstract heading was found; the whole text is used.")
    final_title = " ".join(title.split())[:300] if title and title.strip() else guess_title(body, meta_title)
    return Extracted(kind=kind, text=body, title=final_title, abstract=abstract, pages=pages, ocr_pages=ocr_count,
                     notices=notices)
