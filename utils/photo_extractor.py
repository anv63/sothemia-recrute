"""Find the candidate's portrait in a CV and turn it into a small thumbnail.

PDF: images placed on the first page are located with pdfplumber; the chosen one is decoded
directly with pypdf, or cropped from a Poppler rendering of the page when pypdf cannot decode it.
DOCX: images embedded in the document are read directly. Scanned/image CVs are skipped:
the whole file is a picture and finding a face in it would need face detection.

The photo is display-only: it is never scored, searched or sent to an AI provider.
"""
from __future__ import annotations

import base64
import io
import posixpath
import re
import zipfile
from pathlib import Path
from typing import Optional

from PIL import Image

THUMB_SIZE = (120, 150)  # 4:5 portrait
_MAX_SOURCE_PIXELS = 40_000_000
_MIN_PIXELS = 64  # each side, in the source image
_ASPECT_RANGE = (0.75, 1.8)  # height / width: square to tall portrait


def _plausible(width: float, height: float) -> bool:
    if width <= 0 or height <= 0:
        return False
    return _ASPECT_RANGE[0] <= height / width <= _ASPECT_RANGE[1]


def thumbnail_data_uri(image: Image.Image) -> str:
    """Centre-crop to 4:5 (biased to the top, where faces are) and encode as a small JPEG."""
    image = image.convert("RGB")
    width, height = image.size
    target = THUMB_SIZE[0] / THUMB_SIZE[1]
    if width / height > target:
        new_width = int(height * target)
        left = (width - new_width) // 2
        image = image.crop((left, 0, left + new_width, height))
    else:
        new_height = int(width / target)
        top = int((height - new_height) * 0.25)
        image = image.crop((0, top, width, top + new_height))
    image = image.resize(THUMB_SIZE, Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=72, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _from_pdf(content: bytes) -> Optional[Image.Image]:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(content)) as pdf:
        if not pdf.pages:
            return None
        page = pdf.pages[0]
        page_area = float(page.width) * float(page.height)
        candidates = []
        for img in page.images:
            x0, top, x1, bottom = (float(img.get(k, 0)) for k in ("x0", "top", "x1", "bottom"))
            width, height = x1 - x0, bottom - top
            src_w, src_h = (img.get("srcsize") or (0, 0))[:2]
            if width < 40 or height < 40 or min(src_w or 0, src_h or 0) < _MIN_PIXELS:
                continue
            if not _plausible(width, height) or width * height > 0.2 * page_area:
                continue
            if top > 0.55 * float(page.height):  # portraits sit in the header or the top of a sidebar
                continue
            candidates.append((width * height, (x0, top, x1, bottom), (int(src_w), int(src_h))))
        if not candidates:
            return None
        _, (x0, top, x1, bottom), srcsize = max(candidates, key=lambda c: c[0])
        page_width, page_height = float(page.width), float(page.height)
    direct = _decoded_pdf_image(content, srcsize)
    if direct is not None:
        return direct
    from pdf2image import convert_from_bytes
    rendered = convert_from_bytes(content, dpi=150, first_page=1, last_page=1)[0]
    scale_x, scale_y = rendered.width / page_width, rendered.height / page_height
    return rendered.crop((int(x0 * scale_x), int(top * scale_y), int(x1 * scale_x), int(bottom * scale_y)))


def _decoded_pdf_image(content: bytes, srcsize) -> Optional[Image.Image]:
    """The chosen image decoded straight from the PDF (matched by pixel size); no Poppler needed."""
    try:
        from pypdf import PdfReader
        for image_file in PdfReader(io.BytesIO(content)).pages[0].images:
            image = image_file.image
            if image is not None and tuple(image.size) == tuple(srcsize):
                image.load()
                return image
    except Exception as exc:
        print(f"[Photo] direct PDF image decode failed: {type(exc).__name__}")
    return None


def _docx_media_order(archive: zipfile.ZipFile) -> list[str]:
    """Media files in the order the document body references them, then any others."""
    names = [n for n in archive.namelist() if n.startswith("word/media/")]
    try:
        rels = archive.read("word/_rels/document.xml.rels").decode("utf-8", "ignore")
        body = archive.read("word/document.xml").decode("utf-8", "ignore")
    except KeyError:
        return names
    targets = dict(re.findall(r'Id="([^"]+)"[^>]*Target="([^"]+)"', rels))
    ordered = []
    for rel_id in re.findall(r'r:embed="([^"]+)"', body):
        target = targets.get(rel_id)
        if target:
            name = posixpath.normpath(posixpath.join("word", target))
            if name in names and name not in ordered:
                ordered.append(name)
    return ordered + [n for n in names if n not in ordered]


def _from_docx(content: bytes) -> Optional[Image.Image]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        for name in _docx_media_order(archive)[:12]:
            info = archive.getinfo(name)
            if info.file_size > 15 * 1024 * 1024:
                continue
            try:
                image = Image.open(io.BytesIO(archive.read(name)))
                width, height = image.size
                if width * height > _MAX_SOURCE_PIXELS or min(width, height) < _MIN_PIXELS:
                    continue
                if _plausible(width, height):
                    image.load()
                    return image
            except Exception:
                continue
    return None


def extract_portrait(filename: str, content: bytes) -> Optional[str]:
    """Thumbnail data URI of the candidate photo, or None when the CV has none (never raises)."""
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".pdf":
            image = _from_pdf(content)
        elif suffix == ".docx":
            image = _from_docx(content)
        else:
            return None
        return thumbnail_data_uri(image) if image is not None else None
    except Exception as exc:  # a missing photo must never block an import
        print(f"[Photo] extraction skipped for {suffix}: {type(exc).__name__}")
        return None
