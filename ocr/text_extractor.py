"""
Execução do OCR propriamente dito, utilizando Tesseract (via pytesseract).
"""

from __future__ import annotations

from typing import List

import pytesseract
from PIL import Image

from .image_processor import preprocess_for_ocr
from .pdf_reader import PageContent, PDFDocument
from .utils import OCRError, normalize_whitespace

# Idioma configurado para o Tesseract (português).
# Requer o pacote de idioma "por" instalado (tesseract-ocr-por).
TESSERACT_LANGUAGE = "por"

# --psm 6: assume um bloco único e uniforme de texto — bom padrão para
# documentos/formulários digitalizados como o MTR.
# --oem 3: usa o motor padrão (LSTM), mais preciso.
TESSERACT_CONFIG = "--oem 3 --psm 6"


def _ocr_image(image: Image.Image) -> str:
    try:
        text = pytesseract.image_to_string(
            image,
            lang=TESSERACT_LANGUAGE,
            config=TESSERACT_CONFIG,
        )
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRError(
            "Tesseract OCR não está instalado ou não foi encontrado no PATH."
        ) from exc
    except Exception as exc:
        raise OCRError(f"Falha ao executar OCR: {exc}") from exc

    return normalize_whitespace(text)


def extract_page_text(page: PageContent) -> str:
    """Retorna o texto de uma página, usando texto direto ou OCR."""
    if page.has_text:
        return page.text or ""

    if page.image is None:
        return ""

    preprocessed = preprocess_for_ocr(page.image)
    return _ocr_image(preprocessed)


def extract_document_text(document: PDFDocument) -> List[str]:
    """Extrai o texto de todas as páginas do documento, na ordem original."""
    texts: List[str] = []
    for page in document.pages:
        page_text = extract_page_text(page)
        texts.append(page_text)
    return texts
