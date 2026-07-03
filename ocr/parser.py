"""
Interpretação (parsing) do texto extraído por OCR / camada de texto do PDF.

Utiliza expressões regulares para localizar campos comuns em documentos
brasileiros em geral, e especificamente em MTRs (Manifesto de Transporte
de Resíduos) do SINIR, sem se limitar a este tipo de documento — o parser
é escrito de forma genérica para poder ser reaproveitado com outros
tipos de documento no futuro (ver `DocumentParser`, projetado para
permitir extensão).

Diferente de uma versão "achatada" (que guarda só o primeiro CNPJ, o
primeiro telefone etc. encontrados no documento inteiro), este parser
reconhece que um MTR tem até três entidades distintas — Gerador,
Transportador e Destinador — cada uma com seu próprio CNPJ/CPF, telefone,
endereço etc. Por isso o texto é primeiro dividido em seções (com base
nos rótulos "Identificação do Gerador/Transportador/Destinador/Resíduos")
e cada seção é interpretada separadamente. Além disso, listas com
*todas* as ocorrências de cada padrão no documento inteiro (`cnpjs`,
`telefones`, `emails` etc.) continuam disponíveis para auditoria/fallback.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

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
_MTR_NUMERO_RE = re.compile(r"\bMTR\s*n?[°ºo]?\.?\s*[:\-]?\s*(\d{4,})\b", re.IGNORECASE)

# Linha de item da tabela "Identificação dos Resíduos", no formato visto nos
# MTRs do SINIR/CETESB, por exemplo:
#   1  200102-Vidro  SÓLIDO  CLASSE IIB  CAÇAMBA ABERTA  11,7400  TON  Reciclagem
_RESIDUO_LINHA_RE = re.compile(
    r"^\s*(?P<item>\d{1,3})\s+"
    r"(?P<codigo>\d{6})\s*-\s*(?P<denominacao>.+?)\s+"
    r"(?P<estado_fisico>S[OÓ]LIDOS?|SEMI\s?-?\s?S[OÓ]LIDOS?|L[IÍ]QUIDOS?|GASOSOS?)\s+"
    r"(?P<classe>CLASSE\s*[IVX]+\s*[A-Z]?)\s+"
    r"(?P<acondicionamento>.+?)\s+"
    r"(?P<quantidade>\d{1,3}(?:[.,]\d+)*)\s+"
    r"(?P<unidade>KG|KGS|TON|TONS?|L|M3|UN|UND)\s+"
    r"(?P<tratamento>.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_OBSERVACAO_RESIDUO_RE = re.compile(
    r"Observa[çc][ãa]o\s+Res[íi]duo\s*:?\s*([\d\s]+)", re.IGNORECASE
)

# Rótulos usados para localizar campos "livres" (texto após dois pontos,
# hífen, ou símbolo de grau/número — ex.: "MTR n° 12345"). Os rótulos já
# estão sem acentuação e em minúsculas, pois a busca ocorre sobre uma
# versão normalizada do texto (ver `_search_label`).
_LABELS = {
    "razao_social": ["razao social"],
    "nome_fantasia": ["nome fantasia"],
    "endereco": ["endereco", "logradouro"],
    "cep": ["cep"],
    "municipio": ["municipio", "cidade"],
    "estado": ["estado", "uf"],
    "telefone": ["telefone", "tel"],
    "fax": ["fax/tel", "fax"],
    "numero_documento": [
        "numero do mtr", "numero mtr", "mtr no", "mtr n",
        "numero do documento", "documento no", "documento n",
        "manifesto no", "manifesto n", "no do documento",
    ],
    "data_emissao": ["data da emissao", "data emissao"],
    "data_transporte": ["data do transporte", "data transporte"],
    "data_recebimento": ["data do recebimento", "data recebimento"],
    "codigo": ["codigo", "cod"],
    "quantidade": ["quantidade"],
    "unidade": ["unidade"],
    "observacoes": ["observacoes", "observacao", "obs"],
}

# Cabeçalhos que dividem o texto do MTR em seções. A ordem não importa aqui;
# a posição de cada ocorrência no texto é o que determina o corte.
_SECTION_HEADERS: List[Tuple[str, str]] = [
    ("gerador", r"identificacao do gerador"),
    ("observacoes_gerador", r"observacoes do gerador"),
    ("transportador", r"identificacao do transportador"),
    ("destinador", r"identificacao do destinador"),
    ("residuos", r"identificacao dos residuos"),
]


# ---------------------------------------------------------------------------
# Estruturas de dados
# ---------------------------------------------------------------------------

@dataclass
class Entidade:
    """Uma das partes envolvidas no MTR: Gerador, Transportador ou Destinador."""

    tipo: str  # "gerador" | "transportador" | "destinador"
    razao_social: Optional[str] = None
    nome_fantasia: Optional[str] = None
    cnpj: Optional[str] = None
    cpf: Optional[str] = None
    endereco: Optional[str] = None
    municipio: Optional[str] = None
    estado: Optional[str] = None
    cep: Optional[str] = None
    telefone: Optional[str] = None
    fax: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


@dataclass
class ResiduoItem:
    """Uma linha da tabela "Identificação dos Resíduos"."""

    item: Optional[str] = None
    codigo_ibama: Optional[str] = None
    denominacao: Optional[str] = None
    estado_fisico: Optional[str] = None
    classe: Optional[str] = None
    acondicionamento: Optional[str] = None
    quantidade: Optional[str] = None
    unidade: Optional[str] = None
    tratamento: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


@dataclass
class ExtractedFields:
    """Conjunto completo de campos estruturados identificados no documento."""

    # --- Cabeçalho / dados do documento ------------------------------------
    numero_documento: Optional[str] = None
    data_emissao: Optional[str] = None
    data_transporte: Optional[str] = None
    data_recebimento: Optional[str] = None

    # --- As três entidades do MTR -------------------------------------------
    gerador: Entidade = field(default_factory=lambda: Entidade(tipo="gerador"))
    transportador: Entidade = field(default_factory=lambda: Entidade(tipo="transportador"))
    destinador: Entidade = field(default_factory=lambda: Entidade(tipo="destinador"))
    observacoes_gerador: Optional[str] = None

    # --- Tabela de resíduos ---------------------------------------------------
    residuos: List[ResiduoItem] = field(default_factory=list)
    observacoes_residuo: Optional[str] = None
    # Texto bruto da seção de resíduos, guardado sempre — assim, se a linha da
    # tabela vier num formato que a regex não reconheça, nada se perde: dá
    # pra revisar manualmente o que ficou no `residuos` vs no texto bruto.
    residuos_texto_bruto: Optional[str] = None

    # --- Ocorrências agregadas no documento inteiro (auditoria / fallback) ---
    # Úteis quando o documento não é um MTR (não tem as seções acima) ou
    # quando se quer conferir se algum valor "escapou" da seção esperada.
    cnpjs: List[str] = field(default_factory=list)
    cpfs: List[str] = field(default_factory=list)
    ceps: List[str] = field(default_factory=list)
    emails: List[str] = field(default_factory=list)
    telefones: List[str] = field(default_factory=list)
    datas: List[str] = field(default_factory=list)
    horarios: List[str] = field(default_factory=list)
    valores: List[str] = field(default_factory=list)
    pesos: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "numero_documento": self.numero_documento,
            "data_emissao": self.data_emissao,
            "data_transporte": self.data_transporte,
            "data_recebimento": self.data_recebimento,
            "gerador": self.gerador.to_dict(),
            "transportador": self.transportador.to_dict(),
            "destinador": self.destinador.to_dict(),
            "observacoes_gerador": self.observacoes_gerador,
            "residuos": [item.to_dict() for item in self.residuos],
            "observacoes_residuo": self.observacoes_residuo,
            "residuos_texto_bruto": self.residuos_texto_bruto,
            "cnpjs": self.cnpjs,
            "cpfs": self.cpfs,
            "ceps": self.ceps,
            "emails": self.emails,
            "telefones": self.telefones,
            "datas": self.datas,
            "horarios": self.horarios,
            "valores": self.valores,
            "pesos": self.pesos,
        }


# ---------------------------------------------------------------------------
# Funções auxiliares
# ---------------------------------------------------------------------------

def _unique_preserve_order(values: List[str]) -> List[str]:
    seen = set()
    result = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _search_label(text: str, normalized: str, labels: List[str]) -> Optional[str]:
    """Procura por um dos rótulos (`labels`) e captura o valor após ':', '-'
    ou símbolos como '°'/'º' (comuns em "MTR n° 12345"), até o fim da linha.

    A busca é feita sobre `normalized` (minúsculo, sem acentos) mas o valor
    é extraído de `text` (original), usando os mesmos índices — válido pois
    `normalized` preserva o comprimento/posição de `text`.
    """
    for label in labels:
        pattern = re.compile(
            rf"\b{re.escape(label)}\b[\s:°º\-]*([^\n]+)", re.IGNORECASE
        )
        match = pattern.search(normalized)
        if match:
            start, end = match.span(1)
            value = text[start:end].strip(" \t.,;")
            if value:
                return value
    return None


def _extract_cnpj_and_cpf(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Extrai CNPJ e CPF, evitando que um CPF seja "encontrado" dentro de
    um CNPJ já identificado (ambos usam sequências de dígitos)."""
    cnpj_matches = list(_CNPJ_RE.finditer(text))
    cnpj = cnpj_matches[0].group(0) if cnpj_matches else None

    occupied_spans = [m.span() for m in cnpj_matches]

    def overlaps_cnpj(span: Tuple[int, int]) -> bool:
        return any(span[0] < end and span[1] > start for start, end in occupied_spans)

    cpf = None
    for match in _CPF_RE.finditer(text):
        if not overlaps_cnpj(match.span()):
            cpf = match.group(0)
            break

    return cnpj, cpf


def _extract_municipio_estado(text: str) -> Tuple[Optional[str], Optional[str]]:
    match = _MUNICIPIO_UF_RE.search(text)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return None, None


def _first_or_none(values: List[str]) -> Optional[str]:
    return values[0] if values else None


def _normalize_estado(value: Optional[str]) -> Optional[str]:
    """Garante que o campo `estado` seja uma sigla de UF válida (2 letras)."""
    if not value:
        return None
    candidate = value.strip().upper()[:2]
    return candidate if candidate in UF_CODES else None


def _split_sections(text: str, normalized: str) -> Dict[str, str]:
    """Divide o texto do documento em seções, usando os cabeçalhos definidos
    em `_SECTION_HEADERS` como pontos de corte. Cada seção contém o texto
    original desde o fim do cabeçalho até o início do próximo cabeçalho
    encontrado (ou até o fim do documento, para a última seção)."""
    matches = []
    for name, pattern in _SECTION_HEADERS:
        for m in re.finditer(pattern, normalized):
            matches.append((m.start(), m.end(), name))
    matches.sort(key=lambda t: t[0])

    sections: Dict[str, str] = {}
    for i, (_, end, name) in enumerate(matches):
        content_end = matches[i + 1][0] if i + 1 < len(matches) else len(text)
        sections[name] = text[end:content_end].strip()
    return sections


def _extract_entidade(section_text: str, tipo: str) -> Entidade:
    """Extrai os campos de uma entidade (Gerador/Transportador/Destinador) a
    partir do texto da sua própria seção — assim o CNPJ, telefone etc. de
    uma entidade nunca se misturam com os de outra."""
    ent = Entidade(tipo=tipo)
    if not section_text:
        return ent

    normalized = strip_accents(section_text).lower()

    ent.razao_social = _search_label(section_text, normalized, _LABELS["razao_social"])
    ent.nome_fantasia = _search_label(section_text, normalized, _LABELS["nome_fantasia"])
    ent.cnpj, ent.cpf = _extract_cnpj_and_cpf(section_text)
    ent.endereco = _search_label(section_text, normalized, _LABELS["endereco"])

    municipio_label = _search_label(section_text, normalized, _LABELS["municipio"])
    municipio_pair, estado_pair = _extract_municipio_estado(section_text)
    ent.municipio = municipio_label or municipio_pair

    estado_label = _search_label(section_text, normalized, _LABELS["estado"])
    ent.estado = _normalize_estado(estado_label or estado_pair)

    cep_label = _search_label(section_text, normalized, _LABELS["cep"])
    cep_match = _CEP_RE.search(cep_label) if cep_label else None
    ent.cep = cep_match.group(0) if cep_match else _first_or_none(
        _CEP_STRICT_RE.findall(section_text)
    )

    ent.telefone = _search_label(section_text, normalized, _LABELS["telefone"])
    ent.fax = _search_label(section_text, normalized, _LABELS["fax"])

    return ent


def _extract_residuos(section_text: str) -> Tuple[List[ResiduoItem], Optional[str]]:
    """Extrai os itens da tabela de resíduos e a "Observação Resíduo" (os
    códigos numéricos de identificação de resíduo do IBAMA/SINIR)."""
    itens: List[ResiduoItem] = []
    if not section_text:
        return itens, None

    for m in _RESIDUO_LINHA_RE.finditer(section_text):
        itens.append(
            ResiduoItem(
                item=m.group("item"),
                codigo_ibama=m.group("codigo"),
                denominacao=re.sub(r"\s+", " ", m.group("denominacao")).strip(),
                estado_fisico=re.sub(r"\s+", " ", m.group("estado_fisico")).upper().strip(),
                classe=re.sub(r"\s+", " ", m.group("classe")).upper().strip(),
                acondicionamento=re.sub(r"\s+", " ", m.group("acondicionamento")).strip(),
                quantidade=m.group("quantidade"),
                unidade=m.group("unidade").upper(),
                tratamento=re.sub(r"\s+", " ", m.group("tratamento")).strip(),
            )
        )

    obs_match = _OBSERVACAO_RESIDUO_RE.search(section_text)
    observacao = re.sub(r"\s+", " ", obs_match.group(1)).strip() if obs_match else None

    return itens, observacao


def _extract_numero_documento(text: str) -> Optional[str]:
    match = _MTR_NUMERO_RE.search(text)
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# Ponto de entrada
# ---------------------------------------------------------------------------

def parse_fields(text: str) -> ExtractedFields:
    """Ponto de entrada principal: recebe o texto completo do documento e
    retorna todos os campos estruturados encontrados — para cada uma das
    entidades do MTR (Gerador, Transportador, Destinador), além das listas
    agregadas com todas as ocorrências de CNPJ, telefone, e-mail etc. no
    documento inteiro."""
    normalized = strip_accents(text).lower()

    fields = ExtractedFields()

    # Cabeçalho do documento
    fields.numero_documento = (
        _extract_numero_documento(text)
        or _search_label(text, normalized, _LABELS["numero_documento"])
    )
    fields.data_emissao = _search_label(text, normalized, _LABELS["data_emissao"])
    fields.data_transporte = _search_label(text, normalized, _LABELS["data_transporte"])
    fields.data_recebimento = _search_label(text, normalized, _LABELS["data_recebimento"])

    # Seções por entidade — cada uma interpretada isoladamente, então nada
    # de um CNPJ/telefone do Transportador "vazar" para o Gerador.
    sections = _split_sections(text, normalized)
    fields.gerador = _extract_entidade(sections.get("gerador", ""), "gerador")
    fields.transportador = _extract_entidade(sections.get("transportador", ""), "transportador")
    fields.destinador = _extract_entidade(sections.get("destinador", ""), "destinador")
    fields.observacoes_gerador = sections.get("observacoes_gerador") or None

    # Tabela de resíduos
    residuos_texto = sections.get("residuos", "")
    fields.residuos, fields.observacoes_residuo = _extract_residuos(residuos_texto)
    fields.residuos_texto_bruto = residuos_texto or None

    # Agregados no documento inteiro (todas as ocorrências, não só a primeira)
    fields.cnpjs = _unique_preserve_order(_CNPJ_RE.findall(text))
    fields.cpfs = _unique_preserve_order(_CPF_RE.findall(text))
    fields.ceps = _unique_preserve_order(_CEP_STRICT_RE.findall(text))
    fields.emails = _unique_preserve_order(_EMAIL_RE.findall(text))
    fields.telefones = _unique_preserve_order(_TELEFONE_RE.findall(text))
    fields.datas = _unique_preserve_order(_DATA_RE.findall(text))
    fields.horarios = _unique_preserve_order(_HORA_RE.findall(text))
    fields.valores = _unique_preserve_order(_VALOR_RE.findall(text))
    fields.pesos = _unique_preserve_order(_PESO_RE.findall(text))

    return fields