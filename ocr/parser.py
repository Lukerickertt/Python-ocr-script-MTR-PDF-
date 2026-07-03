"""
Interpretação (parsing) do texto extraído por OCR / camada de texto do PDF.

Utiliza expressões regulares para localizar campos comuns em documentos
brasileiros em geral, e especificamente em MTRs (Manifesto de Transporte
de Resíduos) do SINIR, sem se limitar a este tipo de documento — o parser
é escrito de forma genérica para poder ser reaproveitado com outros
tipos de documento no futuro (ver `DocumentParser`, projetado para
permitir extensão).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

from .utils import strip_accents

UF_CODES = {
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
}

# ---------------------------------------------------------------------------
# Padrões de expressão regular
# ---------------------------------------------------------------------------

_CNPJ_RE = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}\/?\d{4}-?\d{2}\b")
_CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_CEP_RE = re.compile(r"\b\d{5}-?\d{3}\b")
# Usado apenas como fallback (sem rótulo "CEP" por perto): exige o hífen
# para reduzir falsos positivos com outras sequências de 8 dígitos
# (ex.: números de documento).
_CEP_STRICT_RE = re.compile(r"\b\d{5}-\d{3}\b")
_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9.-]+\b")
_TELEFONE_RE = re.compile(r"\(?\d{2}\)?\s?9?\d{4}-?\d{4}\b")
_DATA_RE = re.compile(r"\b\d{2}[\/\-]\d{2}[\/\-]\d{4}\b")
_HORA_RE = re.compile(r"\b\d{2}:\d{2}(?::\d{2})?\b")
_PESO_RE = re.compile(
    r"\b\d{1,3}(?:[.,]\d{1,3})*\s?(?:kg|kgs|quilos?|ton(?:elada)?s?|t)\b",
    re.IGNORECASE,
)
_VALOR_RE = re.compile(r"R\$\s?\d{1,3}(?:\.\d{3})*,\d{2}")
_MUNICIPIO_UF_RE = re.compile(
    r"\b([A-ZÀ-Ú][a-zà-ú]+(?:\s[A-ZÀ-Ú][a-zà-ú]+)*)\s*\/\s*(" + "|".join(UF_CODES) + r")\b"
)

# Rótulos usados para localizar campos "livres" (texto após dois pontos ou
# hífen). Os rótulos já estão sem acentuação e em minúsculas, pois a busca
# ocorre sobre uma versão normalizada do texto (ver `_search_label`).
_LABELS = {
    "razao_social": ["razao social"],
    "nome_fantasia": ["nome fantasia"],
    "endereco": ["endereco", "logradouro"],
    "cep": ["cep"],
    "municipio": ["municipio", "cidade"],
    "estado": ["estado", "uf"],
    "numero_documento": [
        "numero do mtr", "numero mtr", "mtr no", "mtr n",
        "numero do documento", "documento no", "documento n",
        "manifesto no", "manifesto n", "no do documento",
    ],
    "codigo": ["codigo", "cod"],
    "quantidade": ["quantidade"],
    "unidade": ["unidade"],
    "observacoes": ["observacoes", "observacao", "obs"],
}


@dataclass
class ExtractedFields:
    """Conjunto de campos estruturados identificados no documento."""

    cnpj: Optional[str] = None
    cpf: Optional[str] = None
    razao_social: Optional[str] = None
    nome_fantasia: Optional[str] = None
    endereco: Optional[str] = None
    municipio: Optional[str] = None
    estado: Optional[str] = None
    cep: Optional[str] = None
    telefone: Optional[str] = None
    telefones: List[str] = field(default_factory=list)
    email: Optional[str] = None
    emails: List[str] = field(default_factory=list)
    data: Optional[str] = None
    datas: List[str] = field(default_factory=list)
    hora: Optional[str] = None
    horarios: List[str] = field(default_factory=list)
    numero_documento: Optional[str] = None
    codigo: Optional[str] = None
    peso: Optional[str] = None
    quantidade: Optional[str] = None
    unidade: Optional[str] = None
    valores: List[str] = field(default_factory=list)
    observacoes: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def _unique_preserve_order(values: List[str]) -> List[str]:
    seen = set()
    result = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _search_label(text: str, normalized: str, labels: List[str]) -> Optional[str]:
    """Procura por um dos rótulos (`labels`) e captura o valor após ':' ou '-'.

    A busca é feita sobre `normalized` (minúsculo, sem acentos) mas o valor
    é extraído de `text` (original), usando os mesmos índices — válido pois
    `normalized` preserva o comprimento/posição de `text`.
    """
    for label in labels:
        pattern = re.compile(
            rf"\b{re.escape(label)}\b\s*[:\-]\s*([^\n]+)", re.IGNORECASE
        )
        match = pattern.search(normalized)
        if match:
            start, end = match.span(1)
            value = text[start:end].strip(" \t.,;")
            if value:
                return value
    return None


def _extract_cnpj_and_cpf(text: str) -> tuple[Optional[str], Optional[str]]:
    """Extrai CNPJ e CPF, evitando que um CPF seja "encontrado" dentro de
    um CNPJ já identificado (ambos usam sequências de dígitos)."""
    cnpj_matches = list(_CNPJ_RE.finditer(text))
    cnpj = cnpj_matches[0].group(0) if cnpj_matches else None

    occupied_spans = [m.span() for m in cnpj_matches]

    def overlaps_cnpj(span: tuple[int, int]) -> bool:
        return any(span[0] < end and span[1] > start for start, end in occupied_spans)

    cpf = None
    for match in _CPF_RE.finditer(text):
        if not overlaps_cnpj(match.span()):
            cpf = match.group(0)
            break

    return cnpj, cpf


def _extract_municipio_estado(text: str) -> tuple[Optional[str], Optional[str]]:
    match = _MUNICIPIO_UF_RE.search(text)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return None, None


def parse_fields(text: str) -> ExtractedFields:
    """Ponto de entrada principal: recebe o texto completo do documento e
    retorna todos os campos estruturados encontrados."""
    normalized = strip_accents(text).lower()

    fields = ExtractedFields()

    fields.cnpj, fields.cpf = _extract_cnpj_and_cpf(text)

    cep_label = _search_label(text, normalized, _LABELS["cep"])
    cep_from_label = _CEP_RE.search(cep_label).group(0) if cep_label and _CEP_RE.search(cep_label) else None
    fields.cep = cep_from_label or _first_or_none(_CEP_STRICT_RE.findall(text))

    fields.emails = _unique_preserve_order(_EMAIL_RE.findall(text))
    fields.email = fields.emails[0] if fields.emails else None

    fields.telefones = _unique_preserve_order(_TELEFONE_RE.findall(text))
    fields.telefone = fields.telefones[0] if fields.telefones else None

    fields.datas = _unique_preserve_order(_DATA_RE.findall(text))
    fields.data = fields.datas[0] if fields.datas else None

    fields.horarios = _unique_preserve_order(_HORA_RE.findall(text))
    fields.hora = fields.horarios[0] if fields.horarios else None

    fields.valores = _unique_preserve_order(_VALOR_RE.findall(text))

    peso_match = _PESO_RE.search(text)
    fields.peso = peso_match.group(0).strip() if peso_match else None

    fields.razao_social = _search_label(text, normalized, _LABELS["razao_social"])
    fields.nome_fantasia = _search_label(text, normalized, _LABELS["nome_fantasia"])
    fields.endereco = _search_label(text, normalized, _LABELS["endereco"])
    fields.numero_documento = _search_label(text, normalized, _LABELS["numero_documento"])
    fields.codigo = _search_label(text, normalized, _LABELS["codigo"])
    fields.quantidade = _search_label(text, normalized, _LABELS["quantidade"])
    fields.unidade = _search_label(text, normalized, _LABELS["unidade"])
    fields.observacoes = _search_label(text, normalized, _LABELS["observacoes"])

    municipio_label = _search_label(text, normalized, _LABELS["municipio"])
    estado_label = _search_label(text, normalized, _LABELS["estado"])
    municipio_pair, estado_pair = _extract_municipio_estado(text)

    fields.municipio = municipio_label or municipio_pair
    estado_candidate = estado_label or estado_pair
    fields.estado = _normalize_estado(estado_candidate)

    return fields


def _first_or_none(values: List[str]) -> Optional[str]:
    return values[0] if values else None


def _normalize_estado(value: Optional[str]) -> Optional[str]:
    """Garante que o campo `estado` seja uma sigla de UF válida (2 letras)."""
    if not value:
        return None
    candidate = value.strip().upper()[:2]
    return candidate if candidate in UF_CODES else None
