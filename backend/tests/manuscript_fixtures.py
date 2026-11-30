"""Builders for manuscript test inputs: real PDF and DOCX bytes made in
memory, so no binary fixtures live in the repo."""
from __future__ import annotations

import io


def make_pdf(pages: list[str]) -> bytes:
    """A minimal valid PDF, one text page per entry (an empty string gives a
    page with no text layer, like a scan)."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    kids: list[int] = []
    next_id = 4
    for text in pages:
        page_id, content_id = next_id, next_id + 1
        next_id += 2
        kids.append(page_id)
        ops = ["BT", "/F1 10 Tf", "12 TL", "40 800 Td"]
        for line in text.split("\n"):
            esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1") if text else b""
        objects[content_id] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        objects[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode()
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for i in range(1, next_id):
        offsets[i] = len(out)
        out += f"{i} 0 obj\n".encode() + objects[i] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {next_id}\n0000000000 65535 f \n".encode()
    for i in range(1, next_id):
        out += f"{offsets[i]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {next_id} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_docx(paragraphs: list[str], title: str | None = None) -> bytes:
    import docx

    document = docx.Document()
    if title:
        document.core_properties.title = title
    for p in paragraphs:
        document.add_paragraph(p)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


# A long (> 150 words) manuscript in the seed corpus's healthcare cluster,
# with an invented phrase used twice and one used once, and a reference
# list that must not leak into the keywords.
HEALTHCARE_LINES = [
    "Federated Learning Across Hospitals for Medical Imaging",
    "Abstract",
    "We apply federated learning to healthcare data spread across hospitals. Clinical data from medical imaging",
    "studies stays on site, and we evaluate knowledge distillation for clinical prediction tasks. Medical imaging",
    "models trained with federated learning match centralised baselines on clinical prediction.",
    "We also introduce quantum hedgehog routing, a scheduling idea, and show that quantum hedgehog routing",
    "reduces communication between hospitals.",
    "1 Introduction",
    "Hospitals hold clinical data that cannot leave the site. Medical imaging and clinical prediction benefit from",
    "more data, yet privacy rules keep clinical data inside each hospital. Federated learning trains one model",
    "across hospitals without moving clinical data. We study medical imaging tasks where each hospital holds a",
    "small cohort, and evaluate knowledge distillation as a way to share what each local model learns.",
    "2 Method",
    "Each hospital trains a local model on its medical imaging data. A server aggregates the models using",
    "knowledge distillation on public data. We compare against federated averaging on the same clinical",
    "prediction tasks, and report accuracy per hospital and overall. A glimmerwing estimator appears once.",
    "3 Results",
    "Knowledge distillation improves clinical prediction at small hospitals and matches federated averaging",
    "at large ones. Medical imaging accuracy is within one point of a centralised model trained on pooled data.",
    "References",
    "[1] Secure Aggregation Protocols for Differential Privacy in Byzantine Networks. 2020.",
    "[2] Homomorphic Encryption for Byzantine Gradient Sketching. 2021.",
]
HEALTHCARE_TEXT = "\n".join(HEALTHCARE_LINES)


def make_image_pdf(text: str, pages: int = 1) -> bytes:
    """A PDF whose pages are images of `text` (no text layer), like a scan:
    A4 at 200 dpi, rendered with Pillow's built-in font."""
    import textwrap

    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=34)
    images = []
    for _ in range(pages):
        img = Image.new("L", (1654, 2339), 255)
        draw = ImageDraw.Draw(img)
        y = 140
        for line in textwrap.wrap(text, 64):
            draw.text((120, y), line, fill=0, font=font)
            y += 52
        images.append(img)
    buf = io.BytesIO()
    images[0].save(buf, "PDF", resolution=200, save_all=True, append_images=images[1:])
    return buf.getvalue()


SCANNED_TEXT = (
    "Federated learning across hospitals lets clinical data stay on site. We evaluate knowledge "
    "distillation for medical imaging and clinical prediction tasks, and compare it with federated "
    "averaging at small and large hospitals."
)
