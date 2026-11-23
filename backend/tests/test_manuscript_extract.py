"""Manuscript text extraction (app/manuscripts/extract.py). Pure: no database."""
from __future__ import annotations

import io
import zipfile

import pytest

from app.manuscripts import extract
from app.manuscripts.extract import ExtractionError
from tests.manuscript_fixtures import HEALTHCARE_LINES, HEALTHCARE_TEXT, make_docx, make_pdf


def test_sniff_by_content_not_name():
    assert extract.sniff(make_pdf(["hello world"])) == extract.PDF
    assert extract.sniff(make_docx(["hello"])) == extract.DOCX
    for bad in (b"plain text", b"PK\x03\x04 not really a zip", b"", b"\x89PNG\r\n"):
        with pytest.raises(ExtractionError) as e:
            extract.sniff(bad)
        assert e.value.status == 415


def test_a_zip_that_is_not_a_word_document_is_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "hi")
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=buf.getvalue())
    assert e.value.status == 415


def test_pdf_text_title_abstract_and_references_cut():
    ex = extract.extract(data=make_pdf([HEALTHCARE_TEXT]))
    assert ex.kind == "pdf" and ex.pages == 1
    assert ex.title == "Federated Learning Across Hospitals for Medical Imaging"
    assert ex.abstract and ex.abstract.startswith("We apply federated learning")
    assert "Introduction" not in ex.abstract
    assert "Byzantine" not in ex.text
    assert "The references section was left out of the analysis." in ex.notices


def test_pdf_pages_without_text_are_reported():
    ex = extract.extract(data=make_pdf([HEALTHCARE_TEXT, ""]))
    assert ex.pages == 2
    assert any("1 of 2 pages had no extractable text" in n for n in ex.notices)


def test_scanned_pdf_is_a_clean_422():
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=make_pdf(["", ""]))
    assert e.value.status == 422 and "OCR" in e.value.message


def test_damaged_pdf_is_a_clean_422():
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=b"%PDF-1.4\n" + b"\x00garbage" * 50)
    assert e.value.status == 422


def test_pdf_page_cap(monkeypatch):
    monkeypatch.setattr(extract, "MAX_PAGES", 1)
    ex = extract.extract(data=make_pdf([HEALTHCARE_TEXT, "Second page text"]))
    assert "Second page" not in ex.text
    assert "Only the first 1 of 2 pages were read." in ex.notices


def test_docx_paragraphs_and_metadata_title():
    ex = extract.extract(data=make_docx(HEALTHCARE_LINES, title="A Draft On Federated Hospitals"))
    assert ex.kind == "docx" and ex.pages is None
    assert ex.title == "A Draft On Federated Hospitals"
    assert "knowledge distillation" in ex.text and "Byzantine" not in ex.text


def test_docx_placeholder_metadata_title_is_ignored():
    ex = extract.extract(data=make_docx(HEALTHCARE_LINES, title="Microsoft Word - draft.docx"))
    assert ex.title == HEALTHCARE_LINES[0]


def test_docx_zip_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(extract, "MAX_DOCX_UNCOMPRESSED", 1024 * 1024)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"<w:document/>")
        zf.writestr("word/media/huge.bin", b"\x00" * (2 * 1024 * 1024))
    assert len(buf.getvalue()) < 64 * 1024
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=buf.getvalue())
    assert e.value.status == 413


def test_pasted_text_and_explicit_title_win():
    ex = extract.extract(text=HEALTHCARE_TEXT, title="  My   Own Title ")
    assert ex.kind == "text" and ex.title == "My Own Title"


def test_pasted_abstract_only_has_no_missing_abstract_notice():
    words = " ".join(["federated learning on clinical data across hospitals"] * 6)
    ex = extract.extract(text=words)
    assert ex.abstract is None and ex.notices == []


@pytest.mark.parametrize("kwargs", [{}, {"data": b"%PDF-", "text": "x"}])
def test_exactly_one_input(kwargs):
    with pytest.raises(ExtractionError) as e:
        extract.extract(**kwargs)
    assert e.value.status == 422


def test_too_little_text():
    with pytest.raises(ExtractionError) as e:
        extract.extract(text="only a handful of words here")
    assert e.value.status == 422


def test_size_limits(monkeypatch):
    monkeypatch.setattr(extract, "MAX_BYTES", 100)
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=make_pdf([HEALTHCARE_TEXT]))
    assert e.value.status == 413

    monkeypatch.setattr(extract, "MAX_CHARS", 300)
    with pytest.raises(ExtractionError) as e:
        extract.extract(text="word " * 200)
    assert e.value.status == 413
    ex = extract.extract(text="word " * 100)
    assert len(ex.text) <= 300 and any("first 300 characters" in n for n in ex.notices)


def test_clean_rejoins_hyphenation_and_strips_control_characters():
    assert extract.clean("feder-\nated   learn\x00ing\r\n\r\n\r\nnext") == "federated learn ing\n\nnext"


def test_references_heading_near_the_top_is_not_a_cut():
    text = "References\n" + "body text " * 200
    assert extract.strip_references(text) == (text, False)


# ============================================================
# OCR (image-only PDF pages)
# ============================================================

from app.manuscripts import ocr  # noqa: E402
from tests.manuscript_fixtures import SCANNED_TEXT, make_image_pdf  # noqa: E402

needs_ocr = pytest.mark.skipif(not ocr.available(), reason="tesseract / pypdfium2 not installed")


@needs_ocr
def test_scanned_pdf_is_read_with_ocr():
    ex = extract.extract(data=make_image_pdf(SCANNED_TEXT))
    assert ex.ocr_pages == 1
    low = ex.text.lower()
    for word in ("federated", "hospitals", "knowledge", "distillation", "imaging"):
        assert word in low, (word, ex.text)
    assert any("read with OCR" in n for n in ex.notices)


@needs_ocr
def test_ocr_only_fills_pages_without_text(monkeypatch):
    # page 1 has a text layer, page 2 is an image
    text_pdf = make_pdf([HEALTHCARE_TEXT])
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for src in (text_pdf, make_image_pdf(SCANNED_TEXT)):
        writer.add_page(PdfReader(io.BytesIO(src)).pages[0])
    buf = io.BytesIO()
    writer.write(buf)
    ex = extract.extract(data=buf.getvalue())
    assert ex.pages == 2 and ex.ocr_pages == 1
    assert "Federated Learning Across Hospitals" in ex.text and "averaging" in ex.text.lower()


@needs_ocr
def test_ocr_page_cap(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PAGES", 1)
    ex = extract.extract(data=make_image_pdf(SCANNED_TEXT, pages=2))
    assert ex.ocr_pages == 1
    assert any("OCR is limited to 1 pages" in n for n in ex.notices)


@needs_ocr
def test_blank_scan_is_422_even_with_ocr():
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=make_pdf(["", ""]))
    assert e.value.status == 422 and "even with OCR" in e.value.message


def test_without_ocr_a_scan_is_refused(monkeypatch):
    monkeypatch.setattr(ocr, "available", lambda: False)
    with pytest.raises(ExtractionError) as e:
        extract.extract(data=make_pdf(["", ""]))
    assert e.value.status == 422 and "OCR is not available" in e.value.message


def test_ocr_survives_a_pdf_pdfium_rejects():
    if not ocr.available():
        pytest.skip("pypdfium2 not installed")
    assert ocr.ocr_pages(b"%PDF-1.4 not really", [0]) == {}
