"""OCR por página con PyMuPDF + Tesseract (sin Poppler/pdf2image)."""

from __future__ import annotations

import io
import logging
from typing import Optional, Tuple

from src.config import Config

logger = logging.getLogger(__name__)


def _configure_tesseract() -> None:
    if Config.TESSERACT_CMD:
        try:
            import pytesseract

            pytesseract.pytesseract.tesseract_cmd = Config.TESSERACT_CMD
        except Exception as exc:
            logger.warning("No se pudo configurar TESSERACT_CMD: %s", exc)


def ocr_pixmap_png(png_bytes: bytes, lang: Optional[str] = None) -> Tuple[str, Optional[float]]:
    """
    Ejecuta OCR sobre una imagen PNG renderizada por PyMuPDF.
    Retorna (texto, confianza_media_0_100).
    """
    from PIL import Image
    import pytesseract

    _configure_tesseract()
    lang = lang or Config.OCR_LANG

    image = Image.open(io.BytesIO(png_bytes))
    try:
        data = pytesseract.image_to_data(
            image,
            lang=lang,
            output_type=pytesseract.Output.DICT,
            timeout=Config.OCR_TIMEOUT_SECONDS,
        )
        textos = []
        confs = []
        for txt, conf in zip(data.get("text", []), data.get("conf", [])):
            t = (txt or "").strip()
            if not t:
                continue
            textos.append(t)
            try:
                c = float(conf)
                if c >= 0:
                    confs.append(c)
            except Exception:
                pass
        texto = " ".join(textos).strip()
        if not texto:
            # Fallback simple
            texto = pytesseract.image_to_string(
                image,
                lang=lang,
                timeout=Config.OCR_TIMEOUT_SECONDS,
            ).strip()
        confidence = (sum(confs) / len(confs)) if confs else None
        return texto, confidence
    finally:
        image.close()


def render_page_png(page, dpi: Optional[int] = None) -> bytes:
    """Renderiza una página de PyMuPDF a PNG en memoria."""
    dpi = dpi or Config.OCR_DPI
    zoom = dpi / 72.0
    mat = __import__("fitz").Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    return pix.tobytes("png")
