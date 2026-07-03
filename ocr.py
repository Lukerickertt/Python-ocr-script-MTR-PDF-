#!/usr/bin/env python3
"""
Ponto de entrada do projeto de OCR.

Uso:
    python ocr.py caminho/para/documento.pdf

Saída:
    Um único JSON impresso em stdout, e nada mais. Em caso de erro, o JSON
    de saída terá `"success": false` e um campo `"error"` com a descrição.

Este script foi desenhado para ser chamado de forma independente por um
processo externo (ex.: `shell_exec()` em uma aplicação Laravel/PHP),
portanto não deve produzir nenhuma saída além do JSON final.
"""

from __future__ import annotations

import sys

from ocr.parser import parse_fields
from ocr.pdf_reader import load_pdf
from ocr.text_extractor import extract_document_text
from ocr.utils import OCRError, build_error_payload, print_json_and_exit


def run(pdf_path: str) -> dict:
    """Executa o pipeline completo e retorna o payload de sucesso.

    Levanta `OCRError` (ou deixa propagar exceções inesperadas) em caso de
    falha; o chamador (`main`) é responsável por convertê-las em JSON.
    """
    document = load_pdf(pdf_path)

    page_texts = extract_document_text(document)
    full_text = "\n\n".join(t for t in page_texts if t).strip()

    fields = parse_fields(full_text)

    return {
        "success": True,
        "pages": document.page_count,
        "text": full_text,
        "fields": fields.to_dict(),
    }


def main() -> None:
    if len(sys.argv) != 2:
        print_json_and_exit(
            build_error_payload(
                "Uso incorreto. Esperado: python ocr.py <caminho_do_pdf>"
            ),
            success=False,
        )
        return

    pdf_path = sys.argv[1]

    try:
        payload = run(pdf_path)
        print_json_and_exit(payload, success=True)
    except OCRError as exc:
        print_json_and_exit(build_error_payload(str(exc)), success=False)
    except Exception as exc:  # último recurso: nunca deixar exceção "vazar"
        print_json_and_exit(
            build_error_payload(f"Erro inesperado: {exc}"), success=False
        )


if __name__ == "__main__":
    main()
