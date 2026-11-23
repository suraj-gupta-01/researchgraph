"""
OCR for PDF pages with no text layer (scans, photographed pages), plan
section 7. Pages are rendered with pdfium and read by Tesseract (English),
both inside the container.

Bounded, because OCR is slow and the input is untrusted: at most
MAX_PAGES pages, each rendered at DPI but never above MAX_PIXELS, and each
given PAGE_TIMEOUT_S seconds. A page that fails or times out is skipped,
never fatal. available() is false when pytesseract, pypdfium2 or the
tesseract binary is missing (e.g. a host venv), and extraction then
reports a scanned PDF as unreadable, as before.
"""
from __future__ import annotations

import logging
import shutil
from functools import lru_cache

log = logging.getLogger("researchgraph.manuscripts")

MAX_PAGES = 15
DPI = 200
MAX_PIXELS = 12_000_000          # about A4 at 300 dpi; guards giant page boxes
PAGE_TIMEOUT_S = 30
LANG = "eng"


@lru_cache(maxsize=1)
def available() -> bool:
    try:
        import pypdfium2  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def ocr_pages(data: bytes, page_indexes: list[int]) -> dict[int, str]:
    """page index -> recognised text, for up to MAX_PAGES of the given pages."""
    import pypdfium2 as pdfium
    import pytesseract

    out: dict[int, str] = {}
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception:                    # noqa: BLE001 -- pdfium rejects what pypdf accepted
        log.info("pdfium could not open the PDF for OCR", exc_info=True)
        return out
    try:
        for idx in page_indexes[:MAX_PAGES]:
            try:
                page = pdf[idx]
                w, h = page.get_size()                     # points
                scale = DPI / 72
                if w * h * scale * scale > MAX_PIXELS:
                    scale = (MAX_PIXELS / (w * h)) ** 0.5
                image = page.render(scale=scale, grayscale=True).to_pil()
                out[idx] = pytesseract.image_to_string(image, lang=LANG, timeout=PAGE_TIMEOUT_S)
            except RuntimeError as exc:                    # pytesseract's timeout
                log.info("OCR timed out on page %d: %s", idx, exc)
            except Exception:                              # noqa: BLE001
                log.info("OCR failed on page %d", idx, exc_info=True)
    finally:
        pdf.close()
    return out
