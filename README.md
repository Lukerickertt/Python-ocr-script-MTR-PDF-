# OCR de PDFs (MTR / SINIR)

Ferramenta de linha de comando, em Python, para extrair texto e campos
estruturados de arquivos PDF — usando a camada de texto do PDF quando
disponível, ou OCR (Tesseract) quando necessário.

Projetada para ser chamada por outro processo (ex.: uma aplicação Laravel
via `shell_exec()`), recebendo o caminho de um PDF e devolvendo **apenas**
um JSON em stdout.

## Requisitos de sistema

Além das dependências Python (`requirements.txt`), é necessário instalar
no sistema operacional:

- **Tesseract OCR**, com o pacote de idioma português (`por`).
  - Ubuntu/Debian: `sudo apt install tesseract-ocr tesseract-ocr-por`
  - macOS (Homebrew): `brew install tesseract tesseract-lang`
- **Poppler** (necessário para o `pdf2image` rasterizar páginas do PDF).
  - Ubuntu/Debian: `sudo apt install poppler-utils`
  - macOS (Homebrew): `brew install poppler`

## Instalação

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Uso

```bash
python ocr.py caminho/para/documento.pdf
```

A saída é **exclusivamente** um JSON, por exemplo:

```json
{
  "success": true,
  "pages": 2,
  "text": "...texto completo extraído...",
  "fields": {
    "cnpj": "12.345.678/0001-99",
    "cpf": null,
    "razao_social": "Empresa Exemplo LTDA",
    "nome_fantasia": null,
    "endereco": "Rua Exemplo, 123",
    "municipio": "São Paulo",
    "estado": "SP",
    "cep": "01000-000",
    "telefone": "(11) 4002-8922",
    "telefones": ["(11) 4002-8922"],
    "email": "contato@exemplo.com.br",
    "emails": ["contato@exemplo.com.br"],
    "data": "03/07/2026",
    "datas": ["03/07/2026"],
    "hora": "14:30",
    "horarios": ["14:30"],
    "numero_documento": "00012345",
    "codigo": "160121",
    "peso": "150 kg",
    "quantidade": "3",
    "unidade": "UN",
    "valores": [],
    "observacoes": "Nenhuma"
  }
}
```

Em caso de falha:

```json
{ "success": false, "error": "descrição do erro" }
```

## Estrutura do projeto

```
project/
├── ocr.py                  # ponto de entrada (CLI)
├── requirements.txt
└── ocr/
    ├── __init__.py
    ├── pdf_reader.py        # leitura do PDF: texto direto ou rasterização
    ├── image_processor.py   # pré-processamento de imagem para OCR
    ├── text_extractor.py    # execução do Tesseract OCR
    ├── parser.py            # extração de campos via regex
    └── utils.py             # helpers (erros, JSON, normalização de texto)
```

## Como funciona

1. **Validação**: confere se o arquivo existe, é um `.pdf` e não está vazio.
2. **Detecção de texto**: tenta extrair texto de todas as páginas com
   `pdfplumber`. Se todas as páginas tiverem texto suficiente, esse texto é
   usado diretamente (sem OCR).
3. **Rasterização + pré-processamento**: caso contrário, cada página é
   convertida em imagem (`pdf2image`) e passa por um pipeline de melhoria
   (escala de cinza, remoção de ruído, aumento de contraste via CLAHE,
   correção de inclinação/deskew, binarização adaptativa e upscale quando
   necessário).
4. **OCR**: `pytesseract` executa o Tesseract em português (`por`) sobre
   cada imagem pré-processada.
5. **Parsing**: o texto completo (de todas as páginas) é varrido com
   expressões regulares e busca por rótulos (labels) para identificar
   CNPJ, CPF, razão social, endereço, município, estado, CEP, telefones,
   e-mails, datas, horários, número de documento, código, peso,
   quantidade, unidade, valores monetários e observações. Campos não
   encontrados retornam `null` (ou lista vazia, quando plural).

## Integração com Laravel (PHP)

Este script não expõe API nem servidor — ele é pensado para ser chamado
como um processo externo:

```php
$pdfPath = escapeshellarg('/caminho/para/documento.pdf');
$output = shell_exec("python3 /caminho/para/ocr.py {$pdfPath}");
$data = json_decode($output, true);

if ($data['success']) {
    // usar $data['fields'], $data['text'], etc.
} else {
    // tratar $data['error']
}
```

## Extensão futura

O pacote foi organizado para permitir suporte a outros tipos de documento
além do MTR:

- Novos campos podem ser adicionados em `ocr/parser.py`, seguindo o mesmo
  padrão (`ExtractedFields` + regex/labels).
- O pipeline de imagem (`image_processor.py`) e o OCR (`text_extractor.py`)
  são genéricos e não dependem do tipo de documento.
- Para suportar tipos de documento diferentes com campos muito distintos,
  o ideal é criar múltiplas estratégias de parsing (ex.:
  `parse_fields_mtr`, `parse_fields_nota_fiscal`) e selecioná-las por
  parâmetro, mantendo `parse_fields` como um "parser genérico" padrão.
