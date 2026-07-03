"""
Funções utilitárias compartilhadas entre os módulos do pacote `ocr`.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from typing import Any, Dict


class OCRError(Exception):
    """Erro genérico e controlado do pipeline de OCR.

    Qualquer erro esperado (arquivo não encontrado, PDF corrompido,
    falha do Tesseract etc.) deve ser convertido para esta exceção,
    de forma que a camada principal (`ocr.py`) consiga capturá-la e
    transformá-la em uma resposta JSON padronizada.
    """


def normalize_whitespace(text: str) -> str:
    """Remove espaços/quebras de linha redundantes, preservando parágrafos."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Colapsa espaços e tabs múltiplos (mas não quebras de linha).
    text = re.sub(r"[ \t]+", " ", text)
    # Colapsa 3+ quebras de linha em no máximo 2 (separação de parágrafo).
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def strip_accents(text: str) -> str:
    """Remove acentuação, útil para comparações de rótulos (labels)."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def print_json_and_exit(payload: Dict[str, Any], *, success: bool) -> None:
    """Imprime SOMENTE o JSON final na saída padrão e encerra o processo.

    Garante saída estritamente em JSON (sem prints de debug, sem logs),
    conforme exigido para integração via `shell_exec()` no Laravel.
    """
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()
    sys.exit(0 if success else 1)


def build_error_payload(message: str) -> Dict[str, Any]:
    """Monta o payload padrão de erro."""
    return {"success": False, "error": message}
