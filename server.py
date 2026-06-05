#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import json
import math
import re
import sqlite3
from difflib import SequenceMatcher
from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import urlencode
from collections import defaultdict

from flask import Flask, jsonify, render_template_string, request, url_for

BASE_DIR = Path("/srv/cobolRead")
DB_PATH = BASE_DIR / "dados.db"
INVENTORY_FILE = BASE_DIR / "inventory.json"
AUTO_REPORT_FILE = BASE_DIR / "entities" / "auto_report.json"
ENTITIES_DIR = BASE_DIR / "entities"
PROFILES_DIR = BASE_DIR / "profiles"
REL_DIR = BASE_DIR / "relationships"

app = Flask(__name__)


# =====================================================
# LOAD SMALL JSONS
# =====================================================

@lru_cache(maxsize=256)
def _load_json_cached(path_str: str):

    path = Path(path_str)

    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_json(path: Path, default):

    if not path.exists():
        return default

    try:
        return _load_json_cached(str(path))
    except Exception:
        return default


INVENTORY = load_json(INVENTORY_FILE, {"files": []})
AUTO_REPORT = load_json(AUTO_REPORT_FILE, {})


# =====================================================
# DATABASE
# =====================================================

def get_connection():

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_indexes():

    conn = get_connection()

    try:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_registros_arquivo_numero "
            "ON registros(arquivo, numero)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_arquivos_nome "
            "ON arquivos(nome)"
        )
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        conn.close()


# =====================================================
# HELPERS
# =====================================================

def qint(value, default, minimum=None, maximum=None):

    try:
        number = int(value)
    except Exception:
        number = default

    if minimum is not None:
        number = max(minimum, number)

    if maximum is not None:
        number = min(maximum, number)

    return number


def inventory_ctas():

    out = {}

    for item in INVENTORY.get("files", []):

        if item.get("ext", "").upper() != ".CTA":
            continue

        out[item["name"].upper()] = item

    return out


def inventory_files():

    out = {}

    for item in INVENTORY.get("files", []):
        out[item["name"].upper()] = item

    return out


def db_file_names():

    conn = get_connection()

    try:
        rows = conn.execute(
            "SELECT nome, tamanho, record_size, status, registros FROM arquivos"
        ).fetchall()

        return {row["nome"].upper(): dict(row) for row in rows}
    finally:
        conn.close()


def load_entity_tables():

    tables = []

    for path in sorted(ENTITIES_DIR.glob("*.entities.json")):
        tables.append(path.stem.replace(".entities", ""))

    return tables


def load_relationship_count():

    data = load_json(REL_DIR / "relationships.json", [])

    return len(data) if isinstance(data, list) else 0


def load_primary_key_count():

    data = load_json(REL_DIR / "primary_keys.json", {})

    return len(data) if isinstance(data, dict) else 0


def load_module_count():

    data = load_json(REL_DIR / "modules.json", {})

    return len(data) if isinstance(data, dict) else 0


def profile_path_for_arquivo(nome):

    return PROFILES_DIR / f"{Path(nome).stem}.profile.json"


def entity_path_for_arquivo(nome):

    return ENTITIES_DIR / f"{Path(nome).stem}.entities.json"


def load_profile_fields(nome):

    profile_path = profile_path_for_arquivo(nome)
    data = load_json(profile_path, [])

    return data if isinstance(data, list) else []


def load_entity_records(nome):

    entity_path = entity_path_for_arquivo(nome)
    data = load_json(entity_path, {})

    return data if isinstance(data, dict) else {}


def short_value(value, limit=80):

    txt = "" if value is None else str(value)

    txt = txt.replace("\x00", " ").strip()

    if len(txt) > limit:
        txt = txt[: limit - 1] + "…"

    return txt


def format_decimal(value):

    if value in ("", None):
        return ""

    try:
        number = float(str(value).replace(",", "."))
    except Exception:
        return str(value)

    return f"{number:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def normalize_text(text):

    if text is None:
        return ""

    return re.sub(r"[^A-Z0-9]+", " ", str(text).upper()).strip()


def sample_entity_text(entity_records, limit=200):

    parts = []

    for _, payload in list(entity_records.items())[:limit]:
        if not isinstance(payload, dict):
            continue

        for value in payload.values():
            if not isinstance(value, str):
                continue

            value = value.strip()
            if value:
                parts.append(value)

    return " ".join(parts)


def keyword_hits(text, keywords):

    normalized = normalize_text(text)
    hits = []

    for keyword in keywords:
        key = normalize_text(keyword)
        if not key:
            continue
        if key in normalized:
            hits.append(keyword)

    return hits


def tokenize_search(text):

    normalized = normalize_text(text)

    if not normalized:
        return []

    return [token for token in normalized.split() if token]


def fuzzy_match_score(text, query):

    text_norm = normalize_text(text)
    query_norm = normalize_text(query)

    if not text_norm or not query_norm:
        return 0

    if query_norm in text_norm:
        return 100

    text_tokens = tokenize_search(text_norm)
    query_tokens = tokenize_search(query_norm)

    if not text_tokens or not query_tokens:
        return 0

    matched = 0

    for qtok in query_tokens:
        best = 0.0

        for ttok in text_tokens:
            if ttok.startswith(qtok) or qtok.startswith(ttok):
                best = 1.0
                break

            ratio = SequenceMatcher(None, qtok, ttok).ratio()
            if ratio > best:
                best = ratio

        if best >= 0.72:
            matched += 1

    token_score = int((matched / len(query_tokens)) * 80) if query_tokens else 0
    ratio_score = int(SequenceMatcher(None, query_norm, text_norm).ratio() * 20)

    return token_score + ratio_score


def best_fuzzy_hit(texts, query):

    best_score = 0
    best_text = ""

    for text in texts:
        score = fuzzy_match_score(text, query)
        if score > best_score:
            best_score = score
            best_text = text

    return best_score, best_text


def extract_profile_value(ascii_text, field):

    offset = int(field.get("offset", 0) or 0)
    size = int(field.get("size", 0) or 0)
    field_type = (field.get("type") or "").upper()

    if offset >= len(ascii_text):
        return ""

    raw = ascii_text[offset : offset + size]
    raw = raw.strip()

    if field_type == "INTEGER":
        return "".join(ch for ch in raw if ch.isdigit())

    return raw


def unique_profile_labels(fields):

    counts = defaultdict(int)
    labels = []

    for field in fields:
        base = field.get("field_name") or "CAMPO"
        offset = int(field.get("offset", 0) or 0)

        counts[base] += 1

        if counts[base] == 1:
            labels.append(base)
        else:
            labels.append(f"{base}@{offset}")

    return labels


def build_profile_preview(rows, fields, limit=5):

    if not rows or not fields:
        return [], []

    headers = unique_profile_labels(fields)

    preview = []

    for row in rows[:limit]:
        ascii_text = row["ascii"] or ""
        values = [short_value(extract_profile_value(ascii_text, field), 60) for field in fields]
        preview.append({
            "numero": row["numero"],
            "values": values,
        })

    return headers, preview


def build_entity_preview(entity_records, limit=10):

    if not entity_records:
        return [], []

    items = list(entity_records.items())[:limit]
    keys = []
    seen = set()

    for _, payload in items:
        if not isinstance(payload, dict):
            continue
        for key in payload.keys():
            if key not in seen:
                seen.add(key)
                keys.append(key)

    preview = []

    for entity_id, payload in items:
        if not isinstance(payload, dict):
            continue
        preview.append({
            "id": entity_id,
            "values": [short_value(payload.get(key, ""), 80) for key in keys],
        })

    return keys, preview


CATEGORY_RULES = [
    {
        "categoria": "cadastro de clientes",
        "achado": "nome, endereço, cidade/UF",
        "keywords": [
            "CLIENTE",
            "NOME",
            "ENDERECO",
            "ENDEREÇO",
            "CIDADE",
            "CIDADE UF",
            "BAIRRO",
            "CEP",
            "CPF",
            "CNPJ",
            "FANTASIA",
            "RAZAO",
            "RAZAO SOCIAL",
            "TELEFONE",
        ],
        "priority": 90,
    },
    {
        "categoria": "fiscal",
        "achado": "notas, tributos, dados fiscais",
        "keywords": [
            "NFE",
            "NFE",
            "DANFE",
            "TRIBUTOS",
            "TRIBUTO",
            "PIS",
            "COFINS",
            "IBPT",
            "ICMS",
            "CHAVE",
            "EMITENTE",
            "DESTINATARIO",
            "DESTINATÁRIO",
            "FISCAL",
            "BASE",
            "TOTAL",
        ],
        "priority": 100,
    },
    {
        "categoria": "faturamento / pedidos",
        "achado": "pedido, item, quantidade, total",
        "keywords": [
            "PEDIDO",
            "PEDIDOS",
            "ITEM",
            "QTDE",
            "QUANTIDADE",
            "TOTAL",
            "VALOR",
            "VENDA",
            "FATURA",
            "FATURAMENTO",
            "DEVOL",
            "REMESSA",
            "CLIENTE",
        ],
        "priority": 80,
    },
    {
        "categoria": "estoque / produtos",
        "achado": "produto, descrição, unidade",
        "keywords": [
            "PRODUTO",
            "PROD",
            "DESCRICAO",
            "DESCRIÇÃO",
            "UNIDADE",
            "ESTOQUE",
            "ALMOX",
            "LOTE",
            "EMBALAGEM",
            "SKU",
        ],
        "priority": 70,
    },
    {
        "categoria": "financeiro",
        "achado": "títulos, boletos, contas",
        "keywords": [
            "TITULO",
            "TITULOS",
            "TÍTULO",
            "TÍTULOS",
            "BOLETO",
            "BOLETOS",
            "PAGAR",
            "RECEBER",
            "BANCO",
            "CAIXA",
            "DUPLICATA",
            "CONTAS",
            "SALDO",
            "CREDITO",
            "CRÉDITO",
            "DEBITO",
            "DÉBITO",
        ],
        "priority": 75,
    },
    {
        "categoria": "vendedores / representantes",
        "achado": "vendedor, representante, supervisão",
        "keywords": [
            "VENDEDOR",
            "REPRESENTANTE",
            "SUPERVISOR",
            "COMISSAO",
            "COMISSÃO",
            "GERENTE",
        ],
        "priority": 65,
    },
    {
        "categoria": "tabela técnica / códigos",
        "achado": "códigos, parâmetros, rotina técnica",
        "keywords": [
            "CODIGO",
            "CÓDIGO",
            "NUMERO",
            "NÚMERO",
            "SEQUENCIA",
            "SEQUÊNCIA",
            "PARAM",
            "PARAMETRO",
            "PARÂMETRO",
            "CONFIG",
            "TABELA",
            "TIPO",
            "STATUS",
            "GRUPO",
            "SITUACAO",
            "SITUAÇÃO",
        ],
        "priority": 30,
    },
]


SEARCH_INTENTS = {
    "all": {
        "label": "Tudo",
        "categories": [],
        "types": [],
        "examples": ["marc", "ast", "prod", "ped", "100"],
        "hint": "Busca geral em arquivos, entidades e registros.",
    },
    "nome": {
        "label": "Nome",
        "categories": ["cadastro de clientes", "cadastro / pedidos"],
        "types": ["CLIENTES"],
        "examples": ["marc", "joao", "maria"],
        "hint": "Procura nomes, cliente, razão social e fantasia.",
    },
    "cidade": {
        "label": "Cidade",
        "categories": ["cadastro de clientes", "cadastro / pedidos"],
        "types": ["CLIENTES"],
        "examples": ["ast", "maring", "curit"],
        "hint": "Procura cidade, UF e bairro.",
    },
    "produto": {
        "label": "Produto",
        "categories": ["estoque / produtos"],
        "types": ["ESTOQUE"],
        "examples": ["prod", "desc", "unid"],
        "hint": "Procura produto, descrição e unidade.",
    },
    "pedido": {
        "label": "Pedido",
        "categories": ["faturamento / pedidos", "cadastro / pedidos"],
        "types": ["FATURAMENTO"],
        "examples": ["ped", "item", "qtde"],
        "hint": "Procura pedido, item, quantidade e total.",
    },
    "valor": {
        "label": "Valor",
        "categories": ["financeiro", "fiscal", "faturamento / pedidos"],
        "types": ["FINANCEIRO", "FISCAL"],
        "examples": ["100", "12,34", "saldo"],
        "hint": "Procura valores, saldo, boleto e tributos.",
    },
}


def intent_config(intent_name):

    return SEARCH_INTENTS.get(intent_name, SEARCH_INTENTS["all"])


def classify_file(nome, report, profile_fields, entity_records):

    profile_names = [str(field.get("field_name", "")).upper() for field in profile_fields]
    profile_text = " ".join(profile_names)
    profile_text_norm = normalize_text(profile_text)

    entity_keys = []
    if entity_records:
        first_key = next(iter(entity_records))
        first_payload = entity_records.get(first_key, {})
        if isinstance(first_payload, dict):
            entity_keys = [str(key).upper() for key in first_payload.keys()]

    entity_text = " ".join(entity_keys)
    entity_sample_text = sample_entity_text(entity_records, limit=200).upper()
    tipo = str(report.get("tipo", "")).upper()

    signals = " ".join(
        [
            tipo,
            profile_text,
            entity_text,
            entity_sample_text,
            nome,
        ]
    )

    numeric_heavy = False
    if entity_sample_text:
        digits = len(re.findall(r"\d", entity_sample_text))
        letters = len(re.findall(r"[A-ZÀ-Ü]", entity_sample_text.upper()))
        numeric_heavy = digits > letters * 2 and digits > 30

    best = {
        "score": -1,
        "categoria": "análise pendente",
        "achado": "texto bruto / sem perfil útil",
        "evidencias": [],
    }

    for rule in CATEGORY_RULES:
        hits = keyword_hits(signals, rule["keywords"])

        score = len(hits) * 10 + rule["priority"]

        if hits and score > best["score"]:
            best = {
                "score": score,
                "categoria": rule["categoria"],
                "achado": rule["achado"],
                "evidencias": hits,
            }

    if {"NOME", "ENDERECO", "CIDADE_UF"}.issubset(set(entity_keys)):
        best = {
            "score": 999,
            "categoria": "cadastro de clientes",
            "achado": "nome, endereço, cidade/UF",
            "evidencias": ["NOME", "ENDERECO", "CIDADE_UF"],
        }

    if tipo == "CLIENTES" and best["categoria"] == "análise pendente":
        best = {
            "score": 950,
            "categoria": "cadastro de clientes",
            "achado": "nome, endereço, cidade/UF",
            "evidencias": ["CLIENTES"],
        }

    if tipo == "FISCAL" and best["categoria"] not in {"fiscal", "cadastro de clientes"}:
        best = {
            "score": max(best["score"], 940),
            "categoria": "fiscal",
            "achado": "notas, tributos, dados fiscais",
            "evidencias": ["FISCAL"],
        }

    if tipo == "FINANCEIRO" and best["categoria"] == "análise pendente":
        best = {
            "score": 930,
            "categoria": "financeiro",
            "achado": "títulos, boletos, contas",
            "evidencias": ["FINANCEIRO"],
        }

    if tipo == "FATURAMENTO" and best["categoria"] == "análise pendente":
        best = {
            "score": 920,
            "categoria": "faturamento / pedidos",
            "achado": "pedido, item, quantidade, total",
            "evidencias": ["FATURAMENTO"],
        }

    if tipo == "ESTOQUE" and best["categoria"] == "análise pendente":
        best = {
            "score": 910,
            "categoria": "estoque / produtos",
            "achado": "produto, descrição, unidade",
            "evidencias": ["ESTOQUE"],
        }

    if not best["evidencias"] and numeric_heavy:
        best = {
            "score": 50,
            "categoria": "tabela técnica / códigos",
            "achado": "códigos, parâmetros, rotina técnica",
            "evidencias": ["numérico predominante"],
        }

    if not best["evidencias"] and entity_records:
        sample_norm = normalize_text(entity_sample_text)
        if any(word in sample_norm for word in ["CLIENTE", "PEDIDO", "PEDIDOS", "NOME", "ENDERECO", "ENDEREÇO", "CIDADE"]):
            best = {
                "score": 60,
                "categoria": "cadastro / pedidos",
                "achado": "cadastro e controle operacional",
                "evidencias": ["texto com termos de cadastro/pedidos"],
            }
        elif any(word in sample_norm for word in ["PIS", "COFINS", "IBPT", "DANFE", "NFE", "TRIBUT", "ICMS"]):
            best = {
                "score": 60,
                "categoria": "fiscal",
                "achado": "notas, tributos, dados fiscais",
                "evidencias": ["texto fiscal"],
            }
        elif any(word in sample_norm for word in ["BOLETO", "BANCO", "PAGAR", "RECEBER", "TITULO", "TITULOS"]):
            best = {
                "score": 60,
                "categoria": "financeiro",
                "achado": "títulos, boletos, contas",
                "evidencias": ["texto financeiro"],
            }

    if best["categoria"] == "análise pendente":
        if entity_records and entity_keys == ["TEXTO"]:
            best = {
                "score": 10,
                "categoria": "estrutura indefinida",
                "achado": "texto bruto / ainda sem colunas claras",
                "evidencias": ["apenas texto"],
            }
        else:
            best = {
                "score": 0,
                "categoria": "análise pendente",
                "achado": "texto bruto / sem perfil útil",
                "evidencias": [],
            }

    return {
        "arquivo": nome,
        "tipo": tipo or "DESCONHECIDO",
        "achado": best["achado"],
        "categoria": best["categoria"],
        "descricao": f"{best['achado']} / {best['categoria']}",
        "evidencias": ", ".join(best["evidencias"][:5]),
        "registros": int(report.get("registros", 0) or 0),
        "entities": int(report.get("entities", 0) or 0),
        "status": "",
        "profile_fields": len(profile_fields),
        "entity_fields": len(entity_keys),
    }


def summarize_file(nome):

    report = AUTO_REPORT.get(nome, {})
    profile_fields = load_profile_fields(nome)
    entity_records = load_entity_records(nome)

    return classify_file(nome, report, profile_fields, entity_records)


def build_catalog_rows():

    inventory = inventory_ctas()
    db_files = db_file_names()

    rows = []

    for nome, info in db_files.items():
        summary = summarize_file(nome)
        summary["status"] = info.get("status", "")
        summary["tamanho"] = int(info.get("tamanho", 0) or 0)
        summary["record_size"] = info.get("record_size", "")
        summary["caminho"] = info.get("caminho", "")
        rows.append(summary)

    rows.sort(key=lambda item: (item["registros"], item["entities"], item["arquivo"]), reverse=True)

    missing = []
    for nome, item in inventory.items():
        if nome in db_files:
            continue
        missing.append({
            "arquivo": nome,
            "tipo": "N/A",
            "achado": "ainda não carregado no SQLite",
            "categoria": "pendente",
            "registros": 0,
            "entities": 0,
            "status": "faltando",
            "profile_fields": 0,
            "entity_fields": 0,
            "tamanho": int(item.get("size", 0) or 0),
            "record_size": "",
            "caminho": item.get("path", ""),
        })

    return rows, missing


def query_rows(sql, params=()):

    conn = get_connection()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def fetch_one(sql, params=()):

    rows = query_rows(sql, params)
    return rows[0] if rows else None


def digits_only(value):

    return re.sub(r"\D", "", str(value or ""))


def table_exists(table_name):

    row = fetch_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    )

    return row is not None


def nfe_tables_available():

    return table_exists("nfe_headers") and table_exists("nfe_items")


def build_nfe_summary():

    empty = {
        "available": False,
        "headers_total": 0,
        "items_total": 0,
        "emitentes_total": 0,
        "destinatarios_total": 0,
        "valor_total": 0.0,
        "primeira_emissao": "",
        "ultima_emissao": "",
    }

    if not nfe_tables_available():
        return empty

    row = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM nfe_headers) AS headers_total,
            (SELECT COUNT(*) FROM nfe_items) AS items_total,
            (
                SELECT COUNT(DISTINCT emit_cnpj)
                FROM nfe_headers
                WHERE emit_cnpj IS NOT NULL AND emit_cnpj != ''
            ) AS emitentes_total,
            (
                SELECT COUNT(DISTINCT dest_cnpj)
                FROM nfe_headers
                WHERE dest_cnpj IS NOT NULL AND dest_cnpj != ''
            ) AS destinatarios_total,
            (
                SELECT COALESCE(SUM(CAST(REPLACE(valor_nf, ',', '.') AS REAL)), 0)
                FROM nfe_headers
                WHERE valor_nf IS NOT NULL AND valor_nf != ''
            ) AS valor_total,
            MIN(emissao) AS primeira_emissao,
            MAX(emissao) AS ultima_emissao
        FROM nfe_headers
        """
    )

    if not row:
        return empty

    data = dict(row)
    data["available"] = True
    data["valor_total"] = float(data.get("valor_total") or 0)
    data["primeira_emissao"] = data.get("primeira_emissao") or ""
    data["ultima_emissao"] = data.get("ultima_emissao") or ""

    return data


def nfe_filter_params(args):

    return {
        "q": args.get("q", "").strip(),
        "chave": args.get("chave", "").strip(),
        "numero": args.get("numero", "").strip(),
        "cnpj": args.get("cnpj", "").strip(),
        "produto": args.get("produto", "").strip(),
        "ncm": args.get("ncm", "").strip(),
    }


def build_nfe_where(filters):

    where = []
    params = []

    q = filters.get("q", "")
    if q:
        like = f"%{q}%"
        q_digits = digits_only(q)

        q_where = [
            "h.chave LIKE ?",
            "h.numero_nf LIKE ?",
            "h.serie LIKE ?",
            "h.emit_nome LIKE ?",
            "h.dest_nome LIKE ?",
            "EXISTS ("
            "SELECT 1 FROM nfe_items i "
            "WHERE i.chave = h.chave "
            "AND (i.c_prod LIKE ? OR i.x_prod LIKE ? OR i.ncm LIKE ?)"
            ")",
        ]
        params.extend([like, like, like, like, like, like, like, like])

        if q_digits:
            digits_like = f"%{q_digits}%"
            q_where.extend([
                "h.emit_cnpj LIKE ?",
                "h.dest_cnpj LIKE ?",
                "h.chave LIKE ?",
            ])
            params.extend([digits_like, digits_like, digits_like])

        where.append("(" + " OR ".join(q_where) + ")")

    chave = filters.get("chave", "")
    if chave:
        key = digits_only(chave) or chave
        where.append("h.chave LIKE ?")
        params.append(f"%{key}%")

    numero = filters.get("numero", "")
    if numero:
        where.append("h.numero_nf LIKE ?")
        params.append(f"%{numero}%")

    cnpj = filters.get("cnpj", "")
    if cnpj:
        cnpj_digits = digits_only(cnpj) or cnpj
        where.append("(h.emit_cnpj LIKE ? OR h.dest_cnpj LIKE ?)")
        params.extend([f"%{cnpj_digits}%", f"%{cnpj_digits}%"])

    produto = filters.get("produto", "")
    if produto:
        like = f"%{produto}%"
        where.append(
            "EXISTS ("
            "SELECT 1 FROM nfe_items i "
            "WHERE i.chave = h.chave "
            "AND (i.c_prod LIKE ? OR i.x_prod LIKE ?)"
            ")"
        )
        params.extend([like, like])

    ncm = filters.get("ncm", "")
    if ncm:
        ncm_value = digits_only(ncm) or ncm
        where.append(
            "EXISTS ("
            "SELECT 1 FROM nfe_items i "
            "WHERE i.chave = h.chave AND i.ncm LIKE ?"
            ")"
        )
        params.append(f"%{ncm_value}%")

    where_sql = "WHERE " + " AND ".join(where) if where else ""

    return where_sql, params


def query_nfes(filters, page, per_page):

    if not nfe_tables_available():
        return 0, []

    where_sql, params = build_nfe_where(filters)

    total_row = fetch_one(
        f"SELECT COUNT(*) AS total FROM nfe_headers h {where_sql}",
        params,
    ) or {"total": 0}

    total = int(total_row["total"])

    rows = query_rows(
        f"""
        SELECT
            h.chave,
            h.numero_nf,
            h.serie,
            h.emissao,
            h.natureza,
            h.emit_cnpj,
            h.emit_nome,
            h.dest_cnpj,
            h.dest_nome,
            h.valor_nf,
            h.start_record,
            h.xml_chars,
            (
                SELECT COUNT(*)
                FROM nfe_items i
                WHERE i.chave = h.chave
            ) AS item_count
        FROM nfe_headers h
        {where_sql}
        ORDER BY h.emissao DESC, CAST(h.numero_nf AS INTEGER) DESC, h.id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    )

    return total, rows


def get_nfe_detail(chave):

    key = digits_only(chave) or chave

    header = fetch_one(
        """
        SELECT *
        FROM nfe_headers
        WHERE chave = ?
        """,
        (key,),
    )

    if not header:
        return None, []

    items = query_rows(
        """
        SELECT
            n_item,
            c_prod,
            x_prod,
            ncm,
            cfop,
            q_com,
            u_com,
            v_un_com,
            v_prod
        FROM nfe_items
        WHERE chave = ?
        ORDER BY n_item
        """,
        (key,),
    )

    return header, items


def build_summary():

    inventory = inventory_ctas()
    inventory_all = inventory_files()
    db_files = db_file_names()
    nfe_summary = build_nfe_summary()

    total_inventory = len(inventory)
    total_db_files = len(db_files)
    total_loaded = sum(1 for row in db_files.values() if row["status"] == "carregado")
    total_loading = sum(1 for row in db_files.values() if row["status"] == "carregando")
    total_zero_size = sum(1 for row in inventory.values() if int(row.get("size", 0)) == 0)

    missing = sorted(set(inventory) - set(db_files))

    db_stats = fetch_one(
        "SELECT COUNT(*) AS total_records, COUNT(DISTINCT arquivo) AS distinct_files FROM registros"
    ) or {"total_records": 0, "distinct_files": 0}

    top_files = query_rows(
        """
        SELECT nome, registros, tamanho, record_size, status
        FROM arquivos
        ORDER BY registros DESC, tamanho DESC
        LIMIT 10
        """
    )

    return {
        "inventory_total": total_inventory,
        "inventory_zero_size": total_zero_size,
        "db_files_total": total_db_files,
        "db_loaded": total_loaded,
        "db_loading": total_loading,
        "cta_missing": len(missing),
        "cta_missing_sample": missing[:50],
        "records_total": int(db_stats["total_records"]),
        "records_files": int(db_stats["distinct_files"]),
        "profiles_total": len(list(PROFILES_DIR.glob("*.profile.json"))),
        "entities_total": len(list(ENTITIES_DIR.glob("*.entities.json"))),
        "entity_tables_total": len(load_entity_tables()),
        "relationships_total": load_relationship_count(),
        "primary_keys_total": load_primary_key_count(),
        "modules_total": load_module_count(),
        "top_files": [dict(row) for row in top_files],
        "db_files": db_files,
        "inventory": inventory,
        "inventory_all": inventory_all,
        "nfe": nfe_summary,
        "external_db_hint": "Npgsql.dll presente nos schemas; sem string de conexão local encontrada",
    }


PAGE_TEMPLATE = """
<!doctype html>
<html lang="pt-br">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ title }}</title>
  <style>
    :root {
      --bg: #0f172a;
      --panel: #111827;
      --panel-2: #1f2937;
      --text: #e5e7eb;
      --muted: #9ca3af;
      --line: #334155;
      --accent: #38bdf8;
      --good: #22c55e;
      --warn: #f59e0b;
      --bad: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: linear-gradient(180deg, #020617 0%, #0f172a 100%);
      color: var(--text);
    }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .wrap { max-width: 1400px; margin: 0 auto; padding: 24px; }
    .nav {
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      align-items: center;
      margin-bottom: 20px;
      padding: 14px 16px;
      background: rgba(17, 24, 39, 0.85);
      border: 1px solid var(--line);
      border-radius: 16px;
      backdrop-filter: blur(6px);
    }
    .nav strong { margin-right: 8px; }
    .nav .spacer { flex: 1; }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 6px 10px;
      border-radius: 999px;
      background: #0b1220;
      border: 1px solid var(--line);
      color: var(--text);
      font-size: 13px;
    }
    .title {
      margin: 0 0 6px 0;
      font-size: 30px;
    }
    .subtitle {
      margin: 0 0 18px 0;
      color: var(--muted);
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 14px;
      margin-bottom: 20px;
    }
    .card, .panel {
      background: rgba(17, 24, 39, 0.85);
      border: 1px solid var(--line);
      border-radius: 16px;
      padding: 16px;
    }
    .card .k { color: var(--muted); font-size: 13px; margin-bottom: 8px; }
    .card .v { font-size: 30px; font-weight: 700; }
    .card .s { color: var(--muted); font-size: 12px; margin-top: 6px; }
    .section { margin-top: 18px; }
    .section h2 { margin: 0 0 10px 0; font-size: 20px; }
    table { width: 100%; border-collapse: collapse; }
    th, td {
      padding: 10px 12px;
      border-bottom: 1px solid var(--line);
      text-align: left;
      vertical-align: top;
      font-size: 14px;
    }
    th { color: #cbd5e1; font-weight: 600; background: rgba(15, 23, 42, 0.6); }
    tr:hover td { background: rgba(59, 130, 246, 0.06); }
    .muted { color: var(--muted); }
    .status-ok { color: var(--good); }
    .status-warn { color: var(--warn); }
    .status-bad { color: var(--bad); }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
    .actions { display: flex; gap: 10px; flex-wrap: wrap; margin: 10px 0 0; }
    .actions a {
      padding: 8px 12px;
      border-radius: 10px;
      background: #0b1220;
      border: 1px solid var(--line);
    }
    .pager { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
    pre {
      margin: 0;
      padding: 12px;
      white-space: pre-wrap;
      background: #0b1220;
      border: 1px solid var(--line);
      border-radius: 12px;
      overflow: auto;
    }
    .small { font-size: 13px; }
    .searchbox {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      margin: 10px 0 0;
    }
    input, select {
      background: #0b1220;
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 10px;
      padding: 10px 12px;
      min-width: 220px;
    }
    button {
      background: var(--accent);
      color: #00111f;
      border: 0;
      border-radius: 10px;
      padding: 10px 14px;
      font-weight: 700;
      cursor: pointer;
    }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="nav">
      <strong>COBOL Read</strong>
      <a href="{{ url_for('home') }}">Dashboard</a>
      <a href="{{ url_for('cobertura') }}">Cobertura CTA</a>
      <a href="{{ url_for('catalogo') }}">Achados</a>
      <a href="{{ url_for('arquivos') }}">Arquivos</a>
      <a href="{{ url_for('nfes') }}">NFes</a>
      <a href="{{ url_for('entidades') }}">Entidades</a>
      <a href="{{ url_for('search') }}">Busca</a>
      <span class="spacer"></span>
      <span class="pill">SQLite: {{ db_path }}</span>
    </div>
    {{ body|safe }}
  </div>
</body>
</html>
"""


def render_page(title: str, body: str):

    return render_template_string(
        PAGE_TEMPLATE,
        title=title,
        body=body,
        db_path=str(DB_PATH.name),
    )


def card(k, v, s=""):

    return (
        f'<div class="card">'
        f'<div class="k">{escape(k)}</div>'
        f'<div class="v">{escape(str(v))}</div>'
        f'<div class="s">{escape(s)}</div>'
        f'</div>'
    )


def table(headers, rows):

    head = "".join(f"<th>{escape(h)}</th>" for h in headers)

    body = []
    for row in rows:
        cols = "".join(f"<td>{cell}</td>" for cell in row)
        body.append(f"<tr>{cols}</tr>")

    return (
        '<table>'
        f'<thead><tr>{head}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody>'
        '</table>'
    )


def status_class(status):

    status = (status or "").lower()
    if status == "carregado":
        return "status-ok"
    if status == "carregando":
        return "status-warn"
    return "status-bad"


def pagination_links(base_url, page, per_page, total, extra_params=None):

    extra_params = extra_params or {}
    total_pages = max(1, math.ceil(total / per_page))
    prev_page = max(1, page - 1)
    next_page = min(total_pages, page + 1)

    def link(label, p, disabled=False):
        params = {**extra_params, "page": p, "per_page": per_page}
        href = f"{base_url}?" + urlencode(
            {k: v for k, v in params.items() if v not in ("", None)}
        )
        if disabled:
            return f'<span class="pill">{escape(label)}</span>'
        return f'<a class="pill" href="{href}">{escape(label)}</a>'

    return (
        '<div class="pager">'
        f'{link("Anterior", prev_page, page <= 1)}'
        f'<span class="pill">Página {page}/{total_pages}</span>'
        f'{link("Próxima", next_page, page >= total_pages)}'
        '</div>'
    )


# =====================================================
# ROUTES
# =====================================================

@app.route("/")
def home():

    s = build_summary()
    missing_list = s["cta_missing_sample"]

    body = []
    body.append(f"<h1 class='title'>Painel de engenharia COBOL</h1>")
    body.append(
        "<p class='subtitle'>"
        "Visão geral do acervo, cobertura dos `.CTA`, entidades derivadas e navegação dos registros."
        "</p>"
    )

    body.append(
        '<div class="grid">'
        + card("CTA no inventário", s["inventory_total"], f"{s['inventory_zero_size']} com tamanho 0")
        + card("CTA carregados", s["db_loaded"], f"{s['db_loading']} em carregamento")
        + card("CTA faltando", s["cta_missing"], "Inventário sem entrada no SQLite")
        + card("Registros", f"{s['records_total']:,}".replace(",", "."), f"{s['records_files']} arquivos com dados")
        + card(
            "NFes",
            f"{int(s['nfe']['headers_total']):,}".replace(",", "."),
            f"{int(s['nfe']['items_total']):,} itens".replace(",", ".")
            if s["nfe"]["available"] else "importador ainda não executado",
        )
        + card("Profiles / Entidades", f"{s['profiles_total']} / {s['entities_total']}", f"{s['relationships_total']} relações")
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Próximos atalhos</h2>"
        '<div class="actions">'
        f'<a href="{url_for("cobertura")}">Ver cobertura CTA</a>'
        f'<a href="{url_for("arquivos")}">Explorar arquivos</a>'
        f'<a href="{url_for("nfes")}">Consultar NFes</a>'
        f'<a href="{url_for("entidades")}">Explorar entidades</a>'
        f'<a href="{url_for("search")}">Buscar</a>'
        '</div>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Leitura rápida do estado</h2>"
        f'<p class="small muted">{escape(s["external_db_hint"])}</p>'
        '<p class="small muted">'
        'O servidor agora carrega só os resumos pequenos; o índice gigante de busca não entra mais na memória na inicialização.'
        '</p>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Top arquivos carregados</h2>"
        + table(
            ["Arquivo", "Registros", "Tamanho", "Record size", "Status"],
            [
                [
                    f'<a href="{url_for("arquivo_detail", nome=row["nome"])}">{escape(row["nome"])}</a>',
                    f'{int(row["registros"]):,}'.replace(",", "."),
                    f'{int(row["tamanho"]):,}'.replace(",", "."),
                    escape(str(row["record_size"])),
                    f'<span class="{status_class(row["status"])}">{escape(row["status"])}</span>',
                ]
                for row in s["top_files"]
            ],
        )
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Faltando no SQLite</h2>"
        + (
            "<p class='small muted'>Todos os itens abaixo existem no inventário, mas ainda não aparecem em `arquivos`.</p>"
            if missing_list
            else "<p class='small muted'>Nenhum CTA faltando.</p>"
        )
        + table(
            ["CTA"],
            [[f"<span class='mono'>{escape(name)}</span>"] for name in missing_list[:30]],
        )
        + "</div>"
    )

    return render_page("Dashboard", "".join(body))


@app.route("/cobertura")
def cobertura():

    s = build_summary()
    inventory = s["inventory"]
    inventory_all = s["inventory_all"]
    db_files = s["db_files"]

    status_filter = request.args.get("status", "").lower().strip()
    q = request.args.get("q", "").upper().strip()
    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 50), 50, 10, 200)

    rows = []

    for name, item in sorted(inventory.items()):
        db_item = db_files.get(name)
        size = int(item.get("size", 0))

        if db_item:
            status = db_item["status"]
            reason = db_item["status"]
        elif size == 0:
            status = "vazio"
            reason = "arquivo vazio"
        else:
            status = "faltando"
            base = Path(name).stem.upper()
            has_dll = f"{base}.DLL" in inventory_all
            has_idx = f"{base}.IDX" in inventory_all
            if not has_dll and has_idx:
                reason = "sem DLL irmã; scanner não gera schema para importar"
            elif not has_dll:
                reason = "sem DLL associada; sem schema para importar"
            else:
                reason = "sem schema/ctas associado no importador"

        if status_filter and status != status_filter:
            continue

        if q and q not in name:
            continue

        rows.append({
            "name": name,
            "size": size,
            "status": status,
            "reason": reason,
            "records": db_item["registros"] if db_item else 0,
            "record_size": db_item["record_size"] if db_item else "",
        })

    total = len(rows)
    start = (page - 1) * per_page
    end = start + per_page
    page_rows = rows[start:end]

    body = []
    body.append("<h1 class='title'>Cobertura dos `.CTA`</h1>")
    body.append(
        "<p class='subtitle'>"
        "Aqui a gente enxerga o que já entrou no SQLite, o que ficou faltando e o que ainda está vazio."
        "</p>"
    )
    body.append(
        '<div class="grid">'
        + card("Total inventário", s["inventory_total"], "CTA únicos no inventário")
        + card("Carregados", s["db_loaded"], "Presentes em `arquivos`")
        + card("Faltando", s["cta_missing"], "Ainda não processados")
        + card("Vazios", s["inventory_zero_size"], "Arquivos com tamanho 0")
        + "</div>"
    )

    params = {
        "status": status_filter,
        "q": q,
        "per_page": per_page,
    }

    body.append(
        '<div class="panel section">'
        "<h2>Filtro</h2>"
        f'<form class="searchbox" method="get">'
        f'<input name="q" value="{escape(q)}" placeholder="Filtrar por nome da CTA">'
        '<select name="status">'
        f'<option value="">Todos</option>'
        f'<option value="carregado" {"selected" if status_filter == "carregado" else ""}>carregado</option>'
        f'<option value="carregando" {"selected" if status_filter == "carregando" else ""}>carregando</option>'
        f'<option value="faltando" {"selected" if status_filter == "faltando" else ""}>faltando</option>'
        f'<option value="vazio" {"selected" if status_filter == "vazio" else ""}>vazio</option>'
        '</select>'
        f'<input name="per_page" value="{per_page}" type="number" min="10" max="200" style="min-width:120px">'
        '<button type="submit">Aplicar</button>'
        '</form>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Resultados</h2>"
        + pagination_links(url_for("cobertura"), page, per_page, total, params)
        + table(
            ["CTA", "Status", "Motivo", "Tamanho", "Registros", "Record size"],
            [
                [
                    f'<a href="{url_for("arquivo_detail", nome=row["name"])}"><span class="mono">{escape(row["name"])}</span></a>',
                    f'<span class="{status_class(row["status"])}">{escape(row["status"])}</span>',
                    escape(row["reason"]),
                    f'{row["size"]:,}'.replace(",", "."),
                    f'{int(row["records"]):,}'.replace(",", "."),
                    escape(str(row["record_size"])),
                ]
                for row in page_rows
            ],
        )
        + "</div>"
    )

    return render_page("Cobertura CTA", "".join(body))


@app.route("/catalogo")
def catalogo():

    rows, missing = build_catalog_rows()

    q = request.args.get("q", "").upper().strip()
    categoria = request.args.get("categoria", "").strip().lower()
    status = request.args.get("status", "").strip().lower()
    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 50), 50, 10, 200)

    filtered = []

    for row in rows:
        if q and q not in row["arquivo"].upper() and q not in row["achado"].upper() and q not in row["categoria"].upper():
            continue
        if categoria and categoria not in row["categoria"].lower():
            continue
        if status and row["status"].lower() != status:
            continue
        filtered.append(row)

    total = len(filtered)
    start = (page - 1) * per_page
    end = start + per_page
    page_rows = filtered[start:end]

    cats = sorted({row["categoria"] for row in rows if row["categoria"]})

    body = []
    body.append("<h1 class='title'>Catálogo de achados</h1>")
    body.append(
        "<p class='subtitle'>"
        "Uma lista prática para bater o olho e entender o que cada arquivo parece guardar."
        "</p>"
    )

    body.append(
        '<div class="grid">'
        + card("Arquivos carregados", len(rows), "Com resumo disponível")
        + card("Pendentes", len(missing), "Ainda fora do SQLite")
        + card("Categorias", len(cats), "Agrupamentos encontrados")
        + card("Página", page, f"{per_page} por página")
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Filtro</h2>"
        f'<form class="searchbox" method="get">'
        f'<input name="q" value="{escape(request.args.get("q", ""))}" placeholder="Buscar por arquivo, achado ou categoria">'
        '<select name="categoria">'
        f'<option value="">Todas as categorias</option>'
        + "".join(
            f'<option value="{escape(cat)}" {"selected" if categoria == cat.lower() else ""}>{escape(cat)}</option>'
            for cat in cats
        )
        + '</select>'
        '<select name="status">'
        f'<option value="">Todos os status</option>'
        f'<option value="carregado" {"selected" if status == "carregado" else ""}>carregado</option>'
        f'<option value="carregando" {"selected" if status == "carregando" else ""}>carregando</option>'
        f'<option value="faltando" {"selected" if status == "faltando" else ""}>faltando</option>'
        '</select>'
        f'<input name="per_page" value="{per_page}" type="number" min="10" max="200" style="min-width:120px">'
        '<button type="submit">Aplicar</button>'
        '</form>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Resumo por arquivo</h2>"
        + pagination_links(
            url_for("catalogo"),
            page,
            per_page,
            total,
            {"q": q, "categoria": categoria, "status": status},
        )
        + table(
            ["Arquivo", "Achado", "Descrição curta", "Evidências", "Categoria", "Registros", "Entidades", "Status", "Abrir"],
            [
                [
                    f"<span class='mono'>{escape(row['arquivo'])}</span>",
                    escape(row["achado"]),
                    escape(row["descricao"]),
                    f"<span class='muted'>{escape(row['evidencias'])}</span>",
                    escape(row["categoria"]),
                    f"{int(row['registros']):,}".replace(",", "."),
                    f"{int(row['entities']):,}".replace(",", "."),
                    f"<span class='{status_class(row['status'])}'>{escape(row['status'])}</span>",
                    f'<a href="{url_for("arquivo_detail", nome=row["arquivo"])}">ver</a>',
                ]
                for row in page_rows
            ],
        )
        + "</div>"
    )

    if missing:
        body.append(
            '<div class="panel section">'
            "<h2>Ainda não carregados</h2>"
            "<p class='small muted'>"
            "Esses arquivos existem no inventário, mas ainda não aparecem em `arquivos`."
            "</p>"
            + table(
                ["Arquivo", "Tamanho", "Caminho"],
                [
                    [
                        f"<span class='mono'>{escape(row['arquivo'])}</span>",
                        f"{int(row['tamanho']):,}".replace(",", "."),
                        f"<span class='mono'>{escape(row['caminho'])}</span>",
                    ]
                    for row in missing[:40]
                ],
            )
            + "</div>"
        )

    return render_page("Achados", "".join(body))


@app.route("/arquivos")
def arquivos():

    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip().lower()
    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 50), 50, 10, 200)

    where = []
    params = []

    if q:
        where.append("nome LIKE ?")
        params.append(f"%{q}%")

    if status:
        where.append("status = ?")
        params.append(status)

    where_sql = "WHERE " + " AND ".join(where) if where else ""

    total_row = fetch_one(
        f"SELECT COUNT(*) AS total FROM arquivos {where_sql}",
        params,
    ) or {"total": 0}

    total = int(total_row["total"])

    rows = query_rows(
        f"""
        SELECT nome, caminho, tamanho, record_size, status, registros
        FROM arquivos
        {where_sql}
        ORDER BY registros DESC, tamanho DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    )

    body = []
    body.append("<h1 class='title'>Arquivos carregados</h1>")
    body.append(
        "<p class='subtitle'>"
        "Lista vinda do SQLite com paginação e filtros para navegar sem pesar a memória."
        "</p>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Filtro</h2>"
        f'<form class="searchbox" method="get">'
        f'<input name="q" value="{escape(q)}" placeholder="Nome da CTA">'
        '<select name="status">'
        f'<option value="">Todos</option>'
        f'<option value="carregado" {"selected" if status == "carregado" else ""}>carregado</option>'
        f'<option value="carregando" {"selected" if status == "carregando" else ""}>carregando</option>'
        '</select>'
        f'<input name="per_page" value="{per_page}" type="number" min="10" max="200" style="min-width:120px">'
        '<button type="submit">Filtrar</button>'
        '</form>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Resultados</h2>"
        + pagination_links(url_for("arquivos"), page, per_page, total, {"q": q, "status": status})
        + table(
            ["Arquivo", "Registros", "Tamanho", "Record size", "Status"],
            [
                [
                    f'<a href="{url_for("arquivo_detail", nome=row["nome"])}"><span class="mono">{escape(row["nome"])}</span></a>',
                    f'{int(row["registros"]):,}'.replace(",", "."),
                    f'{int(row["tamanho"]):,}'.replace(",", "."),
                    escape(str(row["record_size"])),
                    f'<span class="{status_class(row["status"])}">{escape(row["status"])}</span>',
                ]
                for row in rows
            ],
        )
        + "</div>"
    )

    return render_page("Arquivos", "".join(body))


@app.route("/arquivo/<path:nome>")
def arquivo_detail(nome):

    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 100), 100, 10, 200)
    q = request.args.get("q", "").strip()

    info = fetch_one(
        "SELECT nome, caminho, tamanho, record_size, status, registros FROM arquivos WHERE nome = ?",
        (nome,),
    )

    if not info:
        return render_page(
            "Arquivo não encontrado",
            f"<h1 class='title'>Arquivo não encontrado</h1><p class='subtitle mono'>{escape(nome)}</p>",
        ), 404

    where = ["arquivo = ?"]
    params = [nome]
    if q:
        where.append("ascii LIKE ?")
        params.append(f"%{q}%")

    where_sql = " AND ".join(where)

    total_row = fetch_one(
        f"SELECT COUNT(*) AS total FROM registros WHERE {where_sql}",
        params,
    ) or {"total": 0}

    total = int(total_row["total"])

    profile_fields = load_profile_fields(nome)
    entity_records = load_entity_records(nome)

    preview_rows = query_rows(
        f"""
        SELECT numero, offset, ascii, hex
        FROM registros
        WHERE {where_sql}
        ORDER BY numero
        LIMIT 5
        """,
        params,
    )

    registros = query_rows(
        f"""
        SELECT numero, offset, ascii, hex
        FROM registros
        WHERE {where_sql}
        ORDER BY numero
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    )

    body = []
    body.append(f"<h1 class='title'>{escape(info['nome'])}</h1>")
    body.append(
        f"<p class='subtitle'>"
        f"Path: <span class='mono'>{escape(info['caminho'])}</span>"
        "</p>"
    )

    body.append(
        '<div class="grid">'
        + card("Status", info["status"])
        + card("Registros", f"{int(info['registros']):,}".replace(",", "."))
        + card("Tamanho", f"{int(info['tamanho']):,}".replace(",", "."))
        + card("Record size", info["record_size"])
        + card("Campos profile", len(profile_fields), "Colunas inferidas")
        + card("Entidades prontas", len(entity_records), "JSON derivado")
        + "</div>"
    )

    if entity_records:
        entity_headers, entity_preview = build_entity_preview(entity_records, limit=10)

        body.append(
            '<div class="panel section">'
            "<h2>Dados prontos</h2>"
            "<p class='small muted'>"
            "Aqui aparecem os dados já estruturados em JSON, com nomes de campo legíveis."
            "</p>"
            + table(
                ["ID"] + entity_headers,
                [
                    [
                        f"<span class='mono'>{escape(str(item['id']))}</span>"
                    ]
                    + [
                        f"<span class='mono'>{escape(value)}</span>"
                        for value in item["values"]
                    ]
                    for item in entity_preview
                ],
            )
            + "</div>"
        )

    if profile_fields:
        profile_headers = unique_profile_labels(profile_fields)
        profile_preview_headers, profile_preview = build_profile_preview(
            preview_rows,
            profile_fields,
            limit=5,
        )

        body.append(
            '<div class="panel section">'
            "<h2>Campos do profile</h2>"
            "<p class='small muted'>"
            "Esses nomes vêm do profile gerado. Quando o nome está genérico, o offset ajuda a identificar a coluna."
            "</p>"
            + table(
                ["Offset", "Size", "Tipo", "Campo", "Stability", "Exemplos"],
                [
                    [
                        escape(str(field.get("offset", ""))),
                        escape(str(field.get("size", ""))),
                        escape(str(field.get("type", ""))),
                        f"<span class='mono'>{escape(label)}</span>",
                        escape(str(field.get("stability", ""))),
                        f"<span class='muted'>{escape(', '.join(field.get('examples', [])[:3]))}</span>",
                    ]
                    for field, label in zip(profile_fields, profile_headers)
                ],
            )
            + "</div>"
        )

        body.append(
            '<div class="panel section">'
            "<h2>Prévia por colunas</h2>"
            "<p class='small muted'>"
            "Esta tabela mostra a linha já fatiada pelas colunas inferidas."
            "</p>"
            + table(
                ["Registro"] + profile_preview_headers,
                [
                    [
                        f"<span class='mono'>{escape(str(item['numero']))}</span>"
                    ]
                    + [
                        f"<span class='mono'>{escape(value)}</span>"
                        for value in item["values"]
                    ]
                    for item in profile_preview
                ],
            )
            + "</div>"
        )

    body.append(
        '<details class="panel section">'
        "<summary style='cursor:pointer;font-weight:700'>Dados brutos</summary>"
        "<p class='small muted'>Fallback útil quando ainda não há profile/entidade suficiente.</p>"
        f'<div class="panel section" style="margin-top:12px">'
        "<h2>Filtro de conteúdo</h2>"
        f'<form class="searchbox" method="get">'
        f'<input name="q" value="{escape(q)}" placeholder="Filtrar texto do arquivo">'
        f'<input name="per_page" value="{per_page}" type="number" min="10" max="200" style="min-width:120px">'
        '<button type="submit">Buscar</button>'
        '</form>'
        "</div>"
        '<div class="panel section" style="margin-top:12px">'
        "<h2>Registros brutos</h2>"
        + pagination_links(url_for("arquivo_detail", nome=nome), page, per_page, total, {"q": q})
        + table(
            ["Número", "Offset", "ASCII", "HEX"],
            [
                [
                    escape(str(r["numero"])),
                    escape(str(r["offset"])),
                    f"<pre class='mono'>{escape((r['ascii'] or '')[:220])}</pre>",
                    f"<pre class='mono'>{escape((r['hex'] or '')[:220])}</pre>",
                ]
                for r in registros
            ],
        )
        + "</div>"
        + "</details>"
    )

    return render_page(info["nome"], "".join(body))


@app.route("/nfes")
def nfes():

    summary = build_nfe_summary()

    if not summary["available"]:
        body = []
        body.append("<h1 class='title'>NFes</h1>")
        body.append(
            "<p class='subtitle'>"
            "As tabelas `nfe_headers` e `nfe_items` ainda não existem no SQLite."
            "</p>"
        )
        body.append(
            '<div class="panel section">'
            "<h2>Importação</h2>"
            "<pre class='mono'>python3 indn00_nfe_importer.py --reset --max-docs 200 --max-mb 1024 --chunk-mb 8</pre>"
            "</div>"
        )

        return render_page("NFes", "".join(body))

    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 50), 50, 10, 200)
    filters = nfe_filter_params(request.args)
    total, rows = query_nfes(filters, page, per_page)

    body = []
    body.append("<h1 class='title'>NFes</h1>")
    body.append(
        "<p class='subtitle'>"
        "Consulta estruturada das notas extraídas do `INDN00.CTA`."
        "</p>"
    )

    body.append(
        '<div class="grid">'
        + card("Notas", f"{int(summary['headers_total']):,}".replace(",", "."))
        + card("Itens", f"{int(summary['items_total']):,}".replace(",", "."))
        + card("Emitentes", f"{int(summary['emitentes_total']):,}".replace(",", "."))
        + card("Destinatários", f"{int(summary['destinatarios_total']):,}".replace(",", "."))
        + card("Valor total", format_decimal(summary["valor_total"]))
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Filtro</h2>"
        f'<form class="searchbox" method="get">'
        f'<input name="q" value="{escape(filters["q"])}" placeholder="Busca geral">'
        f'<input name="chave" value="{escape(filters["chave"])}" placeholder="Chave">'
        f'<input name="numero" value="{escape(filters["numero"])}" placeholder="Número NF">'
        f'<input name="cnpj" value="{escape(filters["cnpj"])}" placeholder="CNPJ">'
        f'<input name="produto" value="{escape(filters["produto"])}" placeholder="Produto">'
        f'<input name="ncm" value="{escape(filters["ncm"])}" placeholder="NCM">'
        f'<input name="per_page" value="{per_page}" type="number" min="10" max="200" style="min-width:120px">'
        '<button type="submit">Filtrar</button>'
        '</form>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Resultados</h2>"
        + pagination_links(
            url_for("nfes"),
            page,
            per_page,
            total,
            {**filters, "per_page": per_page},
        )
        + table(
            ["Chave", "NF", "Emissão", "Emitente", "Destinatário", "Valor", "Itens"],
            [
                [
                    f'<a class="mono" href="{url_for("nfe_detail", chave=row["chave"])}">{escape(row["chave"])}</a>',
                    f'{escape(str(row["numero_nf"] or ""))}/{escape(str(row["serie"] or ""))}',
                    escape(short_value(row["emissao"], 24)),
                    (
                        f'<span class="mono">{escape(short_value(row["emit_cnpj"], 24))}</span>'
                        f'<br><span class="muted">{escape(short_value(row["emit_nome"], 60))}</span>'
                    ),
                    (
                        f'<span class="mono">{escape(short_value(row["dest_cnpj"], 24))}</span>'
                        f'<br><span class="muted">{escape(short_value(row["dest_nome"], 60))}</span>'
                    ),
                    escape(format_decimal(row["valor_nf"])),
                    escape(str(row["item_count"])),
                ]
                for row in rows
            ],
        )
        + "</div>"
    )

    return render_page("NFes", "".join(body))


@app.route("/nfes/<chave>")
def nfe_detail(chave):

    header, items = get_nfe_detail(chave)

    if not header:
        return render_page(
            "NFe não encontrada",
            f"<h1 class='title'>NFe não encontrada</h1><p class='subtitle mono'>{escape(chave)}</p>",
        ), 404

    body = []
    body.append(f"<h1 class='title'>NFe {escape(header['numero_nf'] or '')}</h1>")
    body.append(
        f"<p class='subtitle mono'>{escape(header['chave'])}</p>"
    )

    body.append(
        '<div class="grid">'
        + card("Série", header["serie"] or "")
        + card("Emissão", short_value(header["emissao"], 32))
        + card("Valor", format_decimal(header["valor_nf"]))
        + card("Itens", len(items))
        + card("Registro", header["start_record"] or "")
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Cabeçalho</h2>"
        + table(
            ["Campo", "Valor"],
            [
                ["Natureza", escape(header["natureza"] or "")],
                ["Emitente CNPJ", f'<span class="mono">{escape(header["emit_cnpj"] or "")}</span>'],
                ["Emitente", escape(header["emit_nome"] or "")],
                ["Destinatário CNPJ", f'<span class="mono">{escape(header["dest_cnpj"] or "")}</span>'],
                ["Destinatário", escape(header["dest_nome"] or "")],
                ["Arquivo", f'<span class="mono">{escape(header["source_file"] or "")}</span>'],
                ["Offset", f'<span class="mono">{escape(str(header["start_offset"] or ""))}</span>'],
                ["XML chars", f'<span class="mono">{escape(str(header["xml_chars"] or ""))}</span>'],
            ],
        )
        + '<div class="actions">'
        f'<a href="{url_for("nfes", cnpj=header["emit_cnpj"] or "")}">NFes do emitente</a>'
        f'<a href="{url_for("nfes", cnpj=header["dest_cnpj"] or "")}">NFes do destinatário</a>'
        '</div>'
        "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Itens</h2>"
        + table(
            ["Item", "Código", "Produto", "NCM", "CFOP", "Qtd", "Un", "Vl. unit", "Vl. prod"],
            [
                [
                    escape(str(item["n_item"] or "")),
                    f'<span class="mono">{escape(item["c_prod"] or "")}</span>',
                    escape(item["x_prod"] or ""),
                    (
                        f'<a class="mono" href="{url_for("nfes", ncm=item["ncm"] or "")}">'
                        f'{escape(item["ncm"] or "")}</a>'
                    ),
                    escape(item["cfop"] or ""),
                    escape(item["q_com"] or ""),
                    escape(item["u_com"] or ""),
                    escape(format_decimal(item["v_un_com"])),
                    escape(format_decimal(item["v_prod"])),
                ]
                for item in items
            ],
        )
        + "</div>"
    )

    return render_page(f"NFe {header['chave']}", "".join(body))


@app.route("/entidades")
def entidades():

    tables = []

    for path in sorted(ENTITIES_DIR.glob("*.entities.json")):
        size = path.stat().st_size
        tables.append((path.stem.replace(".entities", ""), size, path))

    report = []

    for arquivo, data in sorted(AUTO_REPORT.items()):
        report.append({
            "arquivo": arquivo,
            "registros": data.get("registros", 0),
            "tipo": data.get("tipo", ""),
            "entities": data.get("entities", 0),
        })

    body = []
    body.append("<h1 class='title'>Entidades derivadas</h1>")
    body.append(
        "<p class='subtitle'>"
        "Essas páginas mostram o resultado do rebuild automático e ajudam a validar a engenharia do conteúdo."
        "</p>"
    )

    body.append(
        '<div class="grid">'
        + card("Tables de entidades", len(tables), "Arquivos `.entities.json`")
        + card("Auto report", len(report), "Top arquivos reconstruídos")
        + card("Relationships", load_relationship_count(), "Vínculos detectados")
        + card("Primary keys", load_primary_key_count(), "Chaves inferidas")
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Arquivos de entidades</h2>"
        + table(
            ["Tabela", "Tamanho", "Abrir"],
            [
                [
                    f"<span class='mono'>{escape(table_name)}</span>",
                    f'{size:,}'.replace(",", "."),
                    f'<a href="{url_for("entidade_detail", table_name=table_name)}">ver</a>',
                ]
                for table_name, size, _ in tables
            ],
        )
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Auto report</h2>"
        + table(
            ["Arquivo", "Registros", "Tipo", "Entidades"],
            [
                [
                    f"<span class='mono'>{escape(item['arquivo'])}</span>",
                    f"{int(item['registros']):,}".replace(",", "."),
                    escape(item["tipo"]),
                    escape(str(item["entities"])),
                ]
                for item in report[:30]
            ],
        )
        + "</div>"
    )

    return render_page("Entidades", "".join(body))


@app.route("/entidades/<table_name>")
def entidade_detail(table_name):

    path = ENTITIES_DIR / f"{table_name}.entities.json"

    data = load_json(path, {})

    if not isinstance(data, dict):
        return render_page(
            "Entidade não encontrada",
            f"<h1 class='title'>Entidade não encontrada</h1><p class='subtitle mono'>{escape(table_name)}</p>",
        ), 404

    items = list(data.items())
    total = len(items)

    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 25), 25, 5, 100)
    start = (page - 1) * per_page
    end = start + per_page
    page_items = items[start:end]

    body = []
    body.append(f"<h1 class='title'>{escape(table_name)}</h1>")
    body.append(
        "<p class='subtitle'>"
        f"Arquivo: <span class='mono'>{escape(path.name)}</span>"
        "</p>"
    )
    body.append(
        '<div class="grid">'
        + card("Entidades", total, "Registros derivados")
        + card("Arquivo", path.name, f"{path.stat().st_size:,} bytes".replace(",", "."))
        + card("Página", page, f"{per_page} por página")
        + card("Origem", "entities/", "JSON derivado")
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Conteúdo</h2>"
        + pagination_links(url_for("entidade_detail", table_name=table_name), page, per_page, total)
        + table(
            ["ID", "Conteúdo"],
            [
                [
                    f"<span class='mono'>{escape(str(entity_id))}</span>",
                    f"<pre class='mono'>{escape(json.dumps(payload, ensure_ascii=False, indent=2)[:2500])}</pre>",
                ]
                for entity_id, payload in page_items
            ],
        )
        + "</div>"
    )

    return render_page(table_name, "".join(body))


@app.route("/search")
def search():

    q = request.args.get("q", "").strip()
    arquivo = request.args.get("arquivo", "").strip()
    intent_name = request.args.get("intent", "all").strip().lower()
    intent = intent_config(intent_name)

    body = []
    body.append("<h1 class='title'>Busca</h1>")
    body.append(
        "<p class='subtitle'>"
        "Busca leve sobre nomes de arquivo, tabelas de entidades e registros. "
        "Você pode guiar a busca por intenção para acertar nomes, cidades, produtos, pedidos ou valores."
        "</p>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Pesquisar</h2>"
        f'<form class="searchbox" method="get">'
        f'<input name="q" value="{escape(q)}" placeholder="{escape(intent["examples"][0] if intent["examples"] else "Termo de busca")}">'
        f'<input name="arquivo" value="{escape(arquivo)}" placeholder="Arquivo opcional">'
        '<select name="intent">'
        + "".join(
            f'<option value="{escape(key)}" {"selected" if intent_name == key else ""}>{escape(spec["label"])}</option>'
            for key, spec in SEARCH_INTENTS.items()
        )
        + '</select>'
        '<button type="submit">Buscar</button>'
        '</form>'
        '<div class="actions" style="margin-top:12px">'
        + "".join(
            f'<a href="{url_for("search", intent=key, q=spec["examples"][0])}">{escape(spec["label"])}: {escape(spec["examples"][0])}</a>'
            for key, spec in SEARCH_INTENTS.items()
            if key != "all" and spec["examples"]
        )
        + "</div>"
        f"<p class='small muted' style='margin-top:10px'>{escape(intent['hint'])}</p>"
        "</div>"
    )

    if not q:
        catalog_rows, _missing = build_catalog_rows()
        intent_rows = []
        for row in catalog_rows:
            if intent_name != "all":
                if row["categoria"].lower() not in intent["categories"] and row["tipo"].upper() not in intent["types"]:
                    continue
            if row["status"] == "faltando":
                continue
            intent_rows.append(row)

        intent_rows = intent_rows[:12]

        body.append(
            '<div class="panel section">'
            "<p class='muted'>Digite um termo para buscar, ou escolha uma intenção acima para abrir os arquivos mais prováveis.</p>"
            "</div>"
        )

        body.append(
            '<div class="panel section">'
            "<h2>Arquivos sugeridos</h2>"
            + table(
                ["Arquivo", "Categoria", "Achado", "Abrir"],
                [
                    [
                        f"<span class='mono'>{escape(row['arquivo'])}</span>",
                        escape(row["categoria"]),
                        escape(row["descricao"]),
                        f'<a href="{url_for("arquivo_detail", nome=row["arquivo"])}">ver</a>',
                    ]
                    for row in intent_rows
                ],
            )
            + "</div>"
        )
        return render_page("Busca", "".join(body))

    term = q.strip()

    catalog_rows, _missing = build_catalog_rows()

    candidate_rows = catalog_rows
    if intent_name != "all":
        candidate_rows = [
            row for row in catalog_rows
            if row["categoria"].lower() in intent["categories"]
            or row["tipo"].upper() in intent["types"]
        ]

        if not candidate_rows:
            candidate_rows = catalog_rows

    file_hits = []
    for row in candidate_rows:
        score = max(
            fuzzy_match_score(row["arquivo"], term),
            fuzzy_match_score(row["achado"], term),
            fuzzy_match_score(row["descricao"], term),
            fuzzy_match_score(row["categoria"], term),
            fuzzy_match_score(row["evidencias"], term),
        )

        if intent_name != "all":
            if row["categoria"].lower() in intent["categories"] or row["tipo"].upper() in intent["types"]:
                score += 20

        if score < 35:
            continue

        row = dict(row)
        row["score"] = score
        file_hits.append(row)

    file_hits = sorted(
        file_hits,
        key=lambda item: (item["score"], item["registros"], item["entities"]),
        reverse=True,
    )[:50]

    entity_hits = []
    search_files = [
        row["arquivo"] for row in candidate_rows
        if row["status"] != "faltando"
    ]

    if arquivo:
        search_files = [arquivo]

    for arquivo_nome in search_files:
        entity_records = load_entity_records(arquivo_nome)

        if not entity_records:
            continue

        for idx, (entity_id, payload) in enumerate(entity_records.items()):

            if idx >= 5000:
                break

            if not isinstance(payload, dict):
                continue

            best_field = ""
            best_value = ""
            best_score = 0

            for key, value in payload.items():
                value_text = str(value)
                score = max(
                    fuzzy_match_score(key, term),
                    fuzzy_match_score(value_text, term),
                )

                if intent_name != "all" and intent_name in {"nome", "cidade", "produto", "pedido", "valor"}:
                    key_norm = normalize_text(key)
                    if any(token in key_norm for token in normalize_text(" ".join(intent["categories"])).split()):
                        score += 10

                if score > best_score:
                    best_score = score
                    best_field = str(key)
                    best_value = short_value(value_text, 80)

            if best_score < 60:
                continue

            entity_hits.append({
                "arquivo": arquivo_nome,
                "entity_id": entity_id,
                "campo": best_field or "texto",
                "valor": best_value or "",
                "score": best_score,
            })

            if len(entity_hits) >= 50:
                break

        if len(entity_hits) >= 50:
            break

    entity_hits = sorted(
        entity_hits,
        key=lambda item: (item["score"], item["arquivo"]),
        reverse=True,
    )[:50]

    record_hits = []
    if arquivo or intent_name != "all":
        record_files = [arquivo] if arquivo else search_files

        for arquivo_nome in record_files:
            records = query_rows(
                """
                SELECT numero, offset, ascii, hex
                FROM registros
                WHERE arquivo = ?
                ORDER BY numero
                LIMIT 5000
                """,
                (arquivo_nome,),
            )

            for row in records:
                score = fuzzy_match_score(row["ascii"] or "", term)
                if intent_name != "all" and intent_name == "valor":
                    score += len(re.findall(r"\d", row["ascii"] or "")) // 50

                if score < 50:
                    continue

                record_hits.append({
                    "arquivo": arquivo_nome,
                    "numero": row["numero"],
                    "offset": row["offset"],
                    "ascii": row["ascii"],
                    "hex": row["hex"],
                    "score": score,
                })

                if len(record_hits) >= 120:
                    break

            if len(record_hits) >= 120:
                break

        record_hits = sorted(
            record_hits,
            key=lambda item: (item["score"], item["arquivo"], item["numero"]),
            reverse=True,
        )[:50]

    body.append(
        '<div class="grid">'
        + card("Termo", q)
        + card("Intenção", intent["label"])
        + card("Hits em arquivos", len(file_hits))
        + card("Hits em entidades", len(entity_hits))
        + card("Hits em registros", len(record_hits))
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Arquivos</h2>"
        + table(
            ["Arquivo", "Score", "Achado", "Categoria", "Registros", "Status"],
            [
                [
                    f'<a href="{url_for("arquivo_detail", nome=row["arquivo"])}"><span class="mono">{escape(row["arquivo"])}</span></a>',
                    escape(str(row["score"])),
                    escape(row["achado"]),
                    escape(row["categoria"]),
                    f'{int(row["registros"]):,}'.replace(",", "."),
                    f'<span class="{status_class(row["status"])}">{escape(row["status"])}</span>',
                ]
                for row in file_hits
            ],
        )
        + "</div>"
    )

    body.append(
        '<div class="panel section">'
        "<h2>Entidades</h2>"
        + table(
            ["Arquivo", "Entity", "Campo", "Valor", "Score"],
            [
                [
                    f"<span class='mono'>{escape(row['arquivo'])}</span>",
                    f"<span class='mono'>{escape(str(row['entity_id']))}</span>",
                    f"<span class='mono'>{escape(row['campo'])}</span>",
                    f"<span class='mono'>{escape(row['valor'])}</span>",
                    escape(str(row["score"])),
                ]
                for row in entity_hits
            ],
        )
        + "</div>"
    )

    if arquivo:
        body.append(
            '<div class="panel section">'
            f"<h2>Registros encontrados{(' em ' + escape(arquivo)) if arquivo else ''}</h2>"
            "<p class='small muted'>"
            "Os registros abaixo usam busca aproximada; tente prefixos como `marc` para chegar em `MARCELO`."
            "</p>"
            + table(
                ["Arquivo", "Score", "Número", "Offset", "ASCII"],
                [
                    [
                        f"<span class='mono'>{escape(row['arquivo'])}</span>",
                        escape(str(row["score"])),
                        escape(str(row["numero"])),
                        escape(str(row["offset"])),
                        f"<pre class='mono'>{escape((row['ascii'] or '')[:220])}</pre>",
                    ]
                    for row in record_hits
                ],
            )
            + "</div>"
        )

    return render_page("Busca", "".join(body))


# =====================================================
# API
# =====================================================

@app.route("/api/summary")
def api_summary():

    s = build_summary()

    payload = {
        "inventory_total": s["inventory_total"],
        "db_loaded": s["db_loaded"],
        "db_loading": s["db_loading"],
        "cta_missing": s["cta_missing"],
        "records_total": s["records_total"],
        "records_files": s["records_files"],
        "profiles_total": s["profiles_total"],
        "entities_total": s["entities_total"],
        "relationships_total": s["relationships_total"],
        "primary_keys_total": s["primary_keys_total"],
        "modules_total": s["modules_total"],
        "nfe": s["nfe"],
        "external_db_hint": s["external_db_hint"],
    }

    return jsonify(payload)


@app.route("/api/nfes")
def api_nfes():

    summary = build_nfe_summary()

    if not summary["available"]:
        return jsonify({
            "available": False,
            "total": 0,
            "page": 1,
            "per_page": 0,
            "rows": [],
        })

    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 50), 50, 10, 200)
    filters = nfe_filter_params(request.args)
    total, rows = query_nfes(filters, page, per_page)

    return jsonify({
        "available": True,
        "summary": summary,
        "filters": filters,
        "total": total,
        "page": page,
        "per_page": per_page,
        "rows": [dict(row) for row in rows],
    })


@app.route("/api/nfes/<chave>")
def api_nfe_detail(chave):

    header, items = get_nfe_detail(chave)

    if not header:
        return jsonify({"error": "NFe nao encontrada", "chave": chave}), 404

    return jsonify({
        "header": dict(header),
        "items": [dict(item) for item in items],
    })


@app.route("/api/arquivo/<path:nome>/registros")
def api_arquivo_registros(nome):

    page = qint(request.args.get("page", 1), 1, 1)
    per_page = qint(request.args.get("per_page", 100), 100, 10, 200)

    rows = query_rows(
        """
        SELECT numero, offset, ascii, hex
        FROM registros
        WHERE arquivo = ?
        ORDER BY numero
        LIMIT ? OFFSET ?
        """,
        (nome, per_page, (page - 1) * per_page),
    )

    return jsonify([dict(row) for row in rows])


@app.route("/api/cobertura")
def api_cobertura():

    s = build_summary()

    inventory = s["inventory"]
    inventory_all = s["inventory_all"]
    db_files = s["db_files"]

    rows = []
    for name, item in sorted(inventory.items()):
        db_item = db_files.get(name)
        if db_item:
            status = db_item["status"]
            records = db_item["registros"]
            reason = db_item["status"]
        elif int(item.get("size", 0)) == 0:
            status = "vazio"
            records = 0
            reason = "arquivo vazio"
        else:
            status = "faltando"
            records = 0
            base = Path(name).stem.upper()
            has_dll = f"{base}.DLL" in inventory_all
            has_idx = f"{base}.IDX" in inventory_all
            if not has_dll and has_idx:
                reason = "sem DLL irmã; scanner não gera schema para importar"
            elif not has_dll:
                reason = "sem DLL associada; sem schema para importar"
            else:
                reason = "sem schema/ctas associado no importador"

        rows.append({
            "name": name,
            "status": status,
            "reason": reason,
            "size": int(item.get("size", 0)),
            "records": records,
        })

    return jsonify(rows)


# =====================================================
# START
# =====================================================

if __name__ == "__main__":

    print("=" * 60)
    print("[+] CARREGANDO DASHBOARD COBOL")
    print(f"[+] DB: {DB_PATH}")
    print(f"[+] INVENTORY: {INVENTORY_FILE}")
    print(f"[+] ENTITIES: {ENTITIES_DIR}")
    print(f"[+] PROFILES: {PROFILES_DIR}")
    print()
    print("[+] SERVER: http://0.0.0.0:8080")

    app.run(
        host="0.0.0.0",
        port=8000,
        threaded=True,
    )
