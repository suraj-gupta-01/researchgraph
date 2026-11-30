"""/manuscripts: upload, history, report, reanalyse, delete, and the limits
and access rules around them (app/routers/manuscripts.py)."""
from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from app import auth, config
from app.manuscripts import corpus_model, extract, store
from app.routers import manuscripts as router_mod
from app.manuscripts import ocr
from tests.manuscript_fixtures import HEALTHCARE_LINES, HEALTHCARE_TEXT, SCANNED_TEXT, make_docx, make_image_pdf, make_pdf

CSRF = {auth.CSRF_HEADER: auth.CSRF_VALUE}
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture(scope="module", autouse=True)
def _pipeline(seeded, mongo):
    """Topics, trends, communities and influence exist, as after a real pipeline run."""
    from graph.build_graph import build_and_summarize
    from graph.communities import detect_and_store as detect_communities
    from graph.influence import detect_and_store as detect_influence
    from graph.trends import detect_and_store
    from ingestion.extract_topics import extract_topics

    extract_topics()
    build_and_summarize()
    detect_communities()
    detect_and_store()
    detect_influence()


@pytest.fixture(autouse=True)
def _clean(mongo):
    router_mod.limiter.reset()
    corpus_model.invalidate()
    mongo[store.COLLECTION].delete_many({})
    yield
    router_mod.limiter.reset()
    mongo[store.COLLECTION].delete_many({})


def _post_text(client, text=HEALTHCARE_TEXT, headers=CSRF, **extra):
    return client.post("/manuscripts", data={"text": text, **extra}, headers=headers)


def _post_file(client, name, content, mime, headers=CSRF):
    return client.post("/manuscripts", files={"file": (name, content, mime)}, headers=headers)


# ============================================================
# Happy paths (AUTH_ENABLED=false: the owner is "anonymous")
# ============================================================

def test_paste_text_creates_a_report(client):
    r = _post_text(client, title="My draft")
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(body["id"]) == 32 and body["title"] == "My draft"
    assert body["source"] == {"kind": "text", "filename": None, "bytes": None, "pages": None,
                              "chars": body["source"]["chars"], "ocr_pages": 0}
    assert body["keywords"] and body["similar"] and body["topics"]
    assert body["stale"] is False
    assert "The references section was left out of the analysis." in body["notices"]


def test_pdf_upload(client):
    r = _post_file(client, "draft.pdf", make_pdf([HEALTHCARE_TEXT]), "application/pdf")
    assert r.status_code == 201, r.text
    src = r.json()["source"]
    assert src["kind"] == "pdf" and src["pages"] == 1 and src["filename"] == "draft.pdf" and src["bytes"] > 0
    assert r.json()["title"] == HEALTHCARE_LINES[0]


def test_docx_upload_keeps_only_the_base_file_name(client):
    r = _post_file(client, "..\\..\\secret/draft.docx", make_docx(HEALTHCARE_LINES), DOCX_MIME)
    assert r.status_code == 201, r.text
    assert r.json()["source"]["kind"] == "docx"
    assert r.json()["source"]["filename"] == "draft.docx"


def test_safe_filename():
    assert router_mod._safe_filename("a/b\\c\x07d.pdf") == "cd.pdf"
    assert router_mod._safe_filename("x" * 300) == "x" * 200
    assert router_mod._safe_filename("") is None and router_mod._safe_filename("dir/") is None


def test_the_original_file_is_not_stored(client, mongo):
    _post_file(client, "draft.pdf", make_pdf([HEALTHCARE_TEXT]), "application/pdf")
    doc = mongo[store.COLLECTION].find_one({})
    assert isinstance(doc["text"], str)
    assert not any(isinstance(v, bytes) for v in doc.values())


def test_list_get_reanalyse_delete(client):
    first = _post_text(client, title="first").json()
    second = _post_text(client, title="second").json()

    listing = client.get("/manuscripts").json()
    assert listing["total"] == 2
    assert [i["title"] for i in listing["items"]] == ["second", "first"]          # newest first
    assert listing["items"][0]["top_keywords"] == [k["term"] for k in second["keywords"]][:5]
    assert client.get("/manuscripts", params={"limit": 1, "offset": 1}).json()["items"][0]["id"] == first["id"]

    got = client.get(f"/manuscripts/{first['id']}")
    assert got.status_code == 200 and got.json()["keywords"] == first["keywords"]

    again = client.post(f"/manuscripts/{first['id']}/reanalyse", headers=CSRF)
    assert again.status_code == 200
    assert again.json()["analysed_at"] >= first["analysed_at"]
    assert again.json()["created_at"] == first["created_at"]

    assert client.delete(f"/manuscripts/{first['id']}", headers=CSRF).status_code == 204
    assert client.get(f"/manuscripts/{first['id']}").status_code == 404
    assert client.delete(f"/manuscripts/{first['id']}", headers=CSRF).status_code == 404
    assert client.get("/manuscripts").json()["total"] == 1


def test_report_is_stale_once_the_corpus_changes(client, monkeypatch):
    mid = _post_text(client).json()["id"]
    real = corpus_model.corpus_key
    monkeypatch.setattr(corpus_model, "corpus_key", lambda c: (real(c)[0] + 1, real(c)[1]))
    assert client.get(f"/manuscripts/{mid}").json()["stale"] is True


@pytest.mark.parametrize("bad_id", ["nope", "0" * 31, "Z" * 32, "../" + "0" * 29])
def test_malformed_ids_are_404(client, bad_id):
    assert client.get(f"/manuscripts/{bad_id}").status_code == 404
    assert client.delete(f"/manuscripts/{bad_id}", headers=CSRF).status_code == 404


# ============================================================
# Validation and limits
# ============================================================

def test_csrf_header_is_required_on_every_write(client):
    assert _post_text(client, headers={}).status_code == 403
    mid = _post_text(client).json()["id"]
    assert client.post(f"/manuscripts/{mid}/reanalyse").status_code == 403
    assert client.delete(f"/manuscripts/{mid}").status_code == 403
    assert _post_text(client, headers={**CSRF, "Origin": "https://evil.example"}).status_code == 403


def test_neither_or_both_inputs(client):
    assert client.post("/manuscripts", headers=CSRF).status_code == 422
    assert _post_text(client, text="   ").status_code == 422
    r = client.post("/manuscripts", data={"text": HEALTHCARE_TEXT},
                    files={"file": ("a.pdf", make_pdf([HEALTHCARE_TEXT]), "application/pdf")}, headers=CSRF)
    assert r.status_code == 422


def test_wrong_type_is_415_whatever_the_name(client):
    r = _post_file(client, "looks-like.pdf", b"just some text pretending", "application/pdf")
    assert r.status_code == 415


@pytest.mark.skipif(not ocr.available(), reason="tesseract not installed")
def test_scanned_pdf_upload_is_read_with_ocr(client):
    r = _post_file(client, "scan.pdf", make_image_pdf(SCANNED_TEXT + " " + SCANNED_TEXT), "application/pdf")
    assert r.status_code == 201, r.text
    assert r.json()["source"]["ocr_pages"] == 1
    assert any("read with OCR" in n for n in r.json()["notices"])


def test_report_has_people_and_venues(client):
    body = _post_text(client).json()
    assert body["communities"] and body["authors"] and body["venues"]


def test_old_reports_without_people_and_venues_still_load(client, mongo):
    mid = _post_text(client).json()["id"]
    mongo[store.COLLECTION].update_one({"_id": mid}, {"$unset": {"report.communities": "", "report.authors": "", "report.venues": ""}})
    r = client.get(f"/manuscripts/{mid}")
    assert r.status_code == 200 and r.json()["communities"] == [] and r.json()["venues"] == []


def test_scanned_pdf_is_422(client):
    r = _post_file(client, "scan.pdf", make_pdf(["", ""]), "application/pdf")
    assert r.status_code == 422 and "OCR" in r.json()["detail"]


def test_too_little_text_is_422(client):
    assert _post_text(client, text="far too short").status_code == 422


def test_oversized_upload_is_413(client, monkeypatch):
    monkeypatch.setattr(extract, "MAX_BYTES", 1000)
    monkeypatch.setattr(router_mod, "_MULTIPART_OVERHEAD", 0)
    r = _post_file(client, "big.pdf", make_pdf([HEALTHCARE_TEXT] * 3), "application/pdf")
    assert r.status_code == 413


def test_rate_limit_is_429_with_retry_after(client, monkeypatch):
    monkeypatch.setattr(router_mod, "limiter", router_mod.AnalysisLimiter(limit=2))
    assert _post_text(client).status_code == 201
    mid = _post_text(client).json()["id"]
    r = _post_text(client)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert client.post(f"/manuscripts/{mid}/reanalyse", headers=CSRF).status_code == 429


def test_history_cap_is_409(client, monkeypatch):
    monkeypatch.setattr(store, "MAX_PER_USER", 1)
    assert _post_text(client).status_code == 201
    assert _post_text(client).status_code == 409


def test_limiter_window_slides():
    lim = router_mod.AnalysisLimiter(limit=1, window_s=10)
    assert lim.take("u", now=0) == 0
    assert lim.take("u", now=5) == 6
    assert lim.take("other", now=5) == 0
    assert lim.take("u", now=10.5) == 0


# ============================================================
# Sign-in and ownership (AUTH_ENABLED=true)
# ============================================================

USERS = "vera:viewer-pw:viewer,ana:analyst-pw:analyst"


@pytest.fixture
def secured(monkeypatch, seeded):
    monkeypatch.setattr(
        config, "settings",
        dataclasses.replace(config.settings, auth_enabled=True, auth_users=USERS, session_secret="test-secret"),
    )
    auth.limiter.reset()
    yield
    auth.limiter.reset()


def _signed_in(username, password):
    from app.main import app

    web = TestClient(app)
    assert web.post("/auth/login", json={"username": username, "password": password}, headers=CSRF).status_code == 200
    return web


def test_sign_in_is_required(secured):
    from app.main import app

    anon = TestClient(app)
    assert anon.get("/manuscripts").status_code == 401
    assert _post_text(anon).status_code == 401


def test_records_are_private_to_their_owner(secured):
    vera, ana = _signed_in("vera", "viewer-pw"), _signed_in("ana", "analyst-pw")
    mid = _post_text(vera).json()["id"]

    assert ana.get(f"/manuscripts/{mid}").status_code == 404            # 404, not 403
    assert ana.post(f"/manuscripts/{mid}/reanalyse", headers=CSRF).status_code == 404
    assert ana.delete(f"/manuscripts/{mid}", headers=CSRF).status_code == 404
    assert ana.get("/manuscripts").json()["total"] == 0

    assert vera.get(f"/manuscripts/{mid}").status_code == 200
    assert vera.get("/manuscripts").json()["total"] == 1


def test_rate_limit_is_per_user(secured, monkeypatch):
    monkeypatch.setattr(router_mod, "limiter", router_mod.AnalysisLimiter(limit=1))
    vera, ana = _signed_in("vera", "viewer-pw"), _signed_in("ana", "analyst-pw")
    assert _post_text(vera).status_code == 201
    assert _post_text(vera).status_code == 429
    assert _post_text(ana).status_code == 201
