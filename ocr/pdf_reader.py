"""
Leitura de arquivos PDF.

Responsável por:
    - validar a existência/legibilidade do arquivo;
    - detectar se o PDF já possui uma camada de texto selecionável;
    - extrair esse texto diretamente (via `pdfplumber`), quando existir;
    - converter páginas em imagens (via `pdf2image`) quando for necessário
      recorrer a OCR.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional

import pdfplumber
from pdf2image import convert_from_path
from PIL import Image

from .utils import OCRError, normalize_whitespace

# Quantidade mínima de caracteres "úteis" por página para considerarmos que
# o PDF possui texto selecionável de verdade (e não apenas metadados/lixo).
MIN_CHARS_PER_PAGE_FOR_TEXT_LAYER = 20

# DPI utilizado na rasterização das páginas para OCR. Valores maiores
# melhoram a qualidade do reconhecimento, mas custam mais tempo/memória.
DEFAULT_OCR_DPI = 300


@dataclass
class PageContent:
    """Representa o conteúdo bruto de uma página do PDF."""

    index: int
    text: Optional[str] = None
    image: Optional[Image.Image] = None

    @property
    def has_text(self) -> bool:
        return bool(self.text and self.text.strip())


@dataclass
class PDFDocument:
    """Representa o documento PDF já carregado, pronto para processamento."""

    path: str
    pages: List[PageContent] = field(default_factory=list)
    uses_text_layer: bool = False

    @property
    def page_count(self) -> int:
        return len(self.pages)


def validate_pdf_path(pdf_path: str) -> str:
    """Valida se o caminho existe, é um arquivo e tem extensão .pdf."""
    if not pdf_path:
        raise OCRError("Nenhum caminho de PDF foi informado.")

    if not os.path.exists(pdf_path):
        raise OCRError(f"Arquivo não encontrado: {pdf_path}")

    if not os.path.isfile(pdf_path):
        raise OCRError(f"O caminho informado não é um arquivo: {pdf_path}")

    if not pdf_path.lower().endswith(".pdf"):
        raise OCRError("O arquivo informado não possui extensão .pdf")

    if os.path.getsize(pdf_path) == 0:
        raise OCRError("O arquivo PDF está vazio.")

    return pdf_path


def _extract_text_layer(pdf_path: str) -> List[Optional[str]]:
    """Tenta extrair o texto selecionável de cada página via pdfplumber.

    Retorna uma lista com uma entrada por página (`None` quando a página
    não possui texto extraível).
    """
    try:
        with pdfplumber.open(pdf_path) as pdf:
            texts: List[Optional[str]] = []
            for page in pdf.pages:
                raw = page.extract_text() or ""
                raw = normalize_whitespace(raw)
                texts.append(raw if raw else None)
            return texts
    except Exception as exc:  # pdfplumber pode falhar em PDFs corrompidos
        raise OCRError(f"Falha ao ler o PDF com pdfplumber: {exc}") from exc


def _page_has_enough_text(text: Optional[str]) -> bool:
    return bool(text) and len(text.strip()) >= MIN_CHARS_PER_PAGE_FOR_TEXT_LAYER


def _convert_pages_to_images(pdf_path: str, dpi: int = DEFAULT_OCR_DPI) -> List[Image.Image]:
    """Converte todas as páginas do PDF em imagens PIL, para uso em OCR."""
    try:
        images = convert_from_path(pdf_path, dpi=dpi)
    except Exception as exc:
        raise OCRError(f"Falha ao converter o PDF em imagens: {exc}") from exc

    if not images:
        raise OCRError("Não foi possível gerar imagens a partir do PDF.")

    return images


def load_pdf(pdf_path: str) -> PDFDocument:
    """Carrega o PDF, decidindo por página se será usado texto direto ou OCR.

    Estratégia:
        1. Tenta extrair o texto selecionável de cada página com pdfplumber.
        2. Se TODAS as páginas tiverem texto suficiente, usamos apenas texto
           direto (mais rápido e preciso, sem necessidade de OCR).
        3. Caso contrário, convertemos TODAS as páginas em imagens e
           deixamos o OCR cuidar da extração (mantém a página consistente
           e evita misturar fontes de extração de forma parcial).
    """
    validate_pdf_path(pdf_path)

    text_layers = _extract_text_layer(pdf_path)
    all_pages_have_text = bool(text_layers) and all(
        _page_has_enough_text(t) for t in text_layers
    )

    document = PDFDocument(path=pdf_path)

    if all_pages_have_text:
        document.uses_text_layer = True
        document.pages = [
            PageContent(index=i, text=text) for i, text in enumerate(text_layers)
        ]
        return document

    # Ao menos uma página não possui texto suficiente: recorre a OCR
    # em todas as páginas, para manter o pipeline de pré-processamento
    # de imagem consistente.
    images = _convert_pages_to_images(pdf_path)
    document.uses_text_layer = False
    document.pages = [
        PageContent(index=i, image=image) for i, image in enumerate(images)
    ]
    return document
