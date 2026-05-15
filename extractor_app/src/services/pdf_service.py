"""Estrazione testo da PDF + conversione a immagini come fallback per vision."""

import base64

import fitz  # PyMuPDF
import pdfplumber
from loguru import logger


# Soglia: PDF con meno di TEXT_QUALITY_THRESHOLD caratteri per pagina = vision fallback
TEXT_QUALITY_THRESHOLD = 100


class PDFService:
    @staticmethod
    def extract_text(pdf_path: str) -> tuple[str, bool]:
        """Estrae testo da PDF nativo.

        Returns:
            (full_text, has_good_text) — has_good_text=False se sembra un PDF
            scansionato o se l'estrazione è troppo scarsa per inferire dati.
        """
        text_parts: list[str] = []
        try:
            with pdfplumber.open(pdf_path) as pdf:
                for page in pdf.pages:
                    page_text = page.extract_text() or ""
                    text_parts.append(page_text)
        except Exception as e:
            logger.warning(f"pdfplumber extract failed for {pdf_path}: {e}")
            return "", False

        full = "\n\n".join(text_parts).strip()
        n_pages = max(1, len(text_parts))
        avg_chars_per_page = len(full) / n_pages
        has_good = avg_chars_per_page >= TEXT_QUALITY_THRESHOLD
        logger.debug(
            f"PDF text: {len(full)} chars su {n_pages} pagine "
            f"({avg_chars_per_page:.0f} c/p) — good={has_good}"
        )
        return full, has_good

    @staticmethod
    def convert_to_images(pdf_path: str, max_pages: int = 3, dpi: int = 150) -> list[str]:
        """Converte le prime `max_pages` pagine in PNG base64 (per vision API)."""
        images_b64: list[str] = []
        try:
            doc = fitz.open(pdf_path)
            try:
                for i, page in enumerate(doc):
                    if i >= max_pages:
                        break
                    pix = page.get_pixmap(dpi=dpi)
                    png_bytes = pix.tobytes("png")
                    images_b64.append(base64.b64encode(png_bytes).decode("ascii"))
            finally:
                doc.close()
        except Exception as e:
            logger.error(f"PyMuPDF convert failed for {pdf_path}: {e}")
            raise
        logger.debug(f"PDF→PNG: convertite {len(images_b64)} pagine a {dpi} DPI")
        return images_b64
