"""
Manuscript upload and comparison (docs/plans/manuscript-compare.md).

A signed-in viewer submits a PDF, a DOCX or pasted text. It is extracted,
compared against the corpus (app/manuscripts/analyse.py) and kept in the
caller's private history. Nothing is written to PAPER or any analysis
table.

State-changing calls (POST, DELETE) are CSRF-guarded like /auth/login.
Someone else's id answers 404, never 403, so ids are never confirmed to
other users. Sync endpoints: FastAPI runs them in its threadpool, so PDF
parsing and TF-IDF never block the event loop.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from sqlalchemy.engine import Connection

from app import auth
from app.db import get_conn
from app.manuscripts import analyse, corpus_model, extract, store
from app.schemas import ManuscriptReport, ManuscriptSummary, Page
from app.sqlutil import PageParams, page_params

router = APIRouter(prefix="/manuscripts", tags=["manuscripts"])

Viewer = Annotated[auth.User, Depends(auth.require_role("viewer"))]
Conn = Annotated[Connection, Depends(get_conn)]
_ID = re.compile(r"^[0-9a-f]{32}$")
_MULTIPART_OVERHEAD = 64 * 1024


class AnalysisLimiter:
    """Analyses per user per hour (sliding window). In-process, matching the
    single uvicorn worker, like auth.LoginLimiter."""

    def __init__(self, limit: int = 20, window_s: int = 3600):
        self.limit, self.window_s = limit, window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, user: str, now: float | None = None) -> int:
        """Records one analysis; returns 0, or the seconds to wait if over the limit."""
        now = time.time() if now is None else now
        with self._lock:
            q = self._hits.setdefault(user, deque())
            while q and q[0] <= now - self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return int(q[0] + self.window_s - now) + 1
            q.append(now)
            return 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = AnalysisLimiter()


def _throttle(user: auth.User) -> None:
    wait = limiter.take(user.username)
    if wait:
        raise HTTPException(429, "Too many analyses; try again later", headers={"Retry-After": str(wait)})


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _safe_filename(name: str | None) -> str | None:
    if not name:
        return None
    base = re.split(r"[\\/]", name)[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
    return base[:200] or None


def _current_corpus(conn: Connection) -> tuple[int, int]:
    return corpus_model.corpus_key(conn)


def _report_out(doc: dict, current: tuple[int, int]) -> dict:
    r = doc["report"]
    corpus = r["corpus"]
    return {
        "id": doc["_id"], "title": doc.get("title"), "created_at": _utc(doc["created_at"]),
        "analysed_at": _utc(r["analysed_at"]), "source": doc["source"], "abstract": doc.get("abstract"),
        "notices": list(doc.get("extraction_notices") or []) + list(r.get("notices") or []),
        "keywords": r["keywords"], "similar": r["similar"], "topics": r["topics"], "novelty": r["novelty"],
        # absent from reports analysed before people & venues existed
        "communities": r.get("communities", []), "authors": r.get("authors", []), "venues": r.get("venues", []),
        "method": r["method"], "corpus": corpus,
        "stale": (corpus["papers"], corpus["max_paper_id"]) != current,
    }


def _get_owned(user: auth.User, mid: str) -> dict:
    doc = store.get(user.username, mid) if _ID.match(mid) else None
    if doc is None:
        raise HTTPException(404, "Manuscript not found")
    return doc


@router.post("", status_code=201, response_model=ManuscriptReport, dependencies=[Depends(auth.check_csrf)])
def create_manuscript(
    request: Request,
    user: Viewer,
    conn: Conn,
    file: Annotated[UploadFile | None, File(description="PDF or Word (.docx), at most 10 MB")] = None,
    text: Annotated[str | None, Form(description="Pasted text, instead of a file")] = None,
    title: Annotated[str | None, Form(max_length=300)] = None,
):
    """Extracts, analyses and stores a manuscript; returns its report.
    413 too large, 415 not a PDF/DOCX, 422 unreadable or too little text,
    409 history full, 429 too many analyses. Image-only PDF pages are read
    with OCR (up to 15), which can take several seconds per page."""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > extract.MAX_BYTES + _MULTIPART_OVERHEAD:
        raise HTTPException(413, f"The upload is larger than {extract.MAX_BYTES // (1024 * 1024)} MB")
    if text is not None and not text.strip():
        text = None
    if (file is None) == (text is None):
        raise HTTPException(422, "Send either a file or text")
    if store.count(user.username) >= store.MAX_PER_USER:
        raise HTTPException(409, f"You have {store.MAX_PER_USER} saved analyses; delete some first")
    _throttle(user)

    data = file.file.read(extract.MAX_BYTES + 1) if file is not None else None
    try:
        ex = extract.extract(data=data, text=text, title=title)
    except extract.ExtractionError as exc:
        raise HTTPException(exc.status, exc.message) from exc

    model = corpus_model.get_model(conn)
    report = analyse.analyse(conn, ex.text, model, title=ex.title, abstract=ex.abstract)
    source = {
        "kind": ex.kind, "filename": _safe_filename(file.filename) if file is not None else None,
        "bytes": len(data) if data is not None else None, "pages": ex.pages, "chars": len(ex.text),
        "ocr_pages": ex.ocr_pages,
    }
    mid = store.create(user.username, {
        "title": ex.title, "source": source, "text": ex.text, "abstract": ex.abstract,
        "extraction_notices": ex.notices, "report": report,
    })
    return _report_out(store.get(user.username, mid), _current_corpus(conn))


@router.get("", response_model=Page[ManuscriptSummary])
def list_manuscripts(user: Viewer, p: Annotated[PageParams, Depends(page_params)]):
    """The caller's analyses, newest first."""
    docs, total = store.list_for(user.username, p.limit, p.offset)
    items = [
        {
            "id": d["_id"], "title": d.get("title"), "created_at": _utc(d["created_at"]),
            "analysed_at": _utc(d["report"]["analysed_at"]), "source_kind": d["source"]["kind"],
            "top_keywords": [k["term"] for k in d["report"]["keywords"]][:5],
        }
        for d in docs
    ]
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.get("/{manuscript_id}", response_model=ManuscriptReport)
def get_manuscript(manuscript_id: str, user: Viewer, conn: Conn):
    """One stored report. `stale` is true when the corpus changed since it was analysed."""
    return _report_out(_get_owned(user, manuscript_id), _current_corpus(conn))


@router.post("/{manuscript_id}/reanalyse", response_model=ManuscriptReport, dependencies=[Depends(auth.check_csrf)])
def reanalyse_manuscript(manuscript_id: str, user: Viewer, conn: Conn):
    """Re-runs the comparison against the current corpus, from the stored text."""
    doc = _get_owned(user, manuscript_id)
    _throttle(user)
    report = analyse.analyse(conn, doc["text"], corpus_model.get_model(conn),
                             title=doc.get("title"), abstract=doc.get("abstract"))
    store.replace_report(user.username, manuscript_id, report)
    return _report_out(store.get(user.username, manuscript_id), _current_corpus(conn))


@router.delete("/{manuscript_id}", status_code=204, dependencies=[Depends(auth.check_csrf)])
def delete_manuscript(manuscript_id: str, user: Viewer):
    """Deletes one of the caller's analyses, including its stored text."""
    if not (_ID.match(manuscript_id) and store.delete(user.username, manuscript_id)):
        raise HTTPException(404, "Manuscript not found")
    return Response(status_code=204)
