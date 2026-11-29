import io
import sqlite3

from docx import Document
from docx.shared import Inches
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

import ats_store
from sothema_ui import candidate_avatar
from utils.photo_extractor import extract_portrait


def _png(size, colour):
    image = Image.new("RGB", size, colour)
    ImageDraw.Draw(image).ellipse((size[0] // 4, size[1] // 6, 3 * size[0] // 4, size[1] // 2), fill="white")
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def _pdf(images):
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4)
    page.drawString(200, 780, "Salma Bennani — Responsable Assurance Qualité")
    for png, (x, y, w, h) in images:
        page.drawImage(ImageReader(png), x, y, w, h)
    page.save()
    return buffer.getvalue()


def test_pdf_portrait_in_header_becomes_a_thumbnail():
    width, height = A4
    content = _pdf([(_png((300, 380), "navy"), (40, height - 170, 100, 125)),   # portrait, top left
                    (_png((600, 120), "red"), (300, 40, 240, 48))])               # wide logo in the footer
    photo = extract_portrait("cv.pdf", content)
    assert photo and photo.startswith("data:image/jpeg;base64,")
    thumb = Image.open(io.BytesIO(__import__("base64").b64decode(photo.split(",", 1)[1])))
    assert thumb.size == (120, 150)
    r, g, b = thumb.convert("RGB").getpixel((5, 140))
    assert b > r  # cropped from the navy portrait, not the red logo


def test_pdf_without_portrait_returns_none():
    width, height = A4
    assert extract_portrait("cv.pdf", _pdf([(_png((600, 120), "red"), (300, height - 100, 240, 48))])) is None
    assert extract_portrait("cv.pdf", _pdf([])) is None


def test_docx_portrait_is_found_and_logo_ignored():
    document = Document()
    document.add_picture(_png((600, 100), "red"), width=Inches(3))
    document.add_picture(_png((240, 300), "navy"), width=Inches(1.2))
    document.add_paragraph("Youssef El Amrani")
    buffer = io.BytesIO()
    document.save(buffer)
    assert extract_portrait("cv.docx", buffer.getvalue())


def test_broken_or_unsupported_files_never_raise():
    assert extract_portrait("cv.pdf", b"%PDF-1.4 broken") is None
    assert extract_portrait("cv.png", b"\x89PNG") is None
    assert extract_portrait("cv.docx", b"PK not a zip") is None


def test_avatar_uses_photo_or_falls_back_to_initials():
    photo = extract_portrait("cv.pdf", _pdf([(_png((300, 380), "navy"), (40, A4[1] - 170, 100, 125))]))
    assert '<img class="so-photo md"' in candidate_avatar({"name": "Salma Bennani", "photo": photo}, "md")
    assert ">SB<" in candidate_avatar({"name": "Salma Bennani", "photo": ""}, "md")
    assert ">SB<" in candidate_avatar({"name": "Salma Bennani", "photo": 'data:image/jpeg;base64,"><script>'}, "md")


def test_set_photo_updates_only_the_analysis_json(tmp_path, monkeypatch):
    monkeypatch.delenv("SOTHEMA_SUPABASE_URL", raising=False)
    monkeypatch.delenv("SOTHEMA_SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(ats_store, "DB_PATH", tmp_path / "t.db")
    ats_store.init_ats_db()
    cid = ats_store.save_candidate("cv.pdf", b"%PDF-1", "Jane Doe", {"name": "Jane Doe", "skills": ["GMP"]},
                                   full_name="Jane Doe", score=50, confidence=0.9)
    assert ats_store.set_photo(cid, "data:image/jpeg;base64,AAAA") is True
    with sqlite3.connect(tmp_path / "t.db") as connection:
        stored = connection.execute("SELECT local_analysis_json, score FROM ats_candidates WHERE id=?", (cid,)).fetchone()
    assert '"photo": "data:image/jpeg;base64,AAAA"' in stored[0] and '"skills": ["GMP"]' in stored[0]
    assert stored[1] == 50
    assert ats_store.set_photo(999, "x") is False
