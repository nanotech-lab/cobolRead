#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import json
import sqlite3
from collections import Counter

DB = "cobol.db"

TOP_FILES = 20

KEYWORDS = {
    "CLIENTES": [
        "CLIENTE",
        "CODIGO CLIENTE",
        "CODCLI",
        "CPF",
        "CNPJ",
        "ENDERECO",
        "BAIRRO"
    ],

    "VENDEDORES": [
        "VENDEDOR",
        "SUPERVISOR",
        "REPRESENTANTE"
    ],

    "PRODUTOS": [
        "PRODUTO",
        "CODPROD",
        "DESCRICAO",
        "EMBALAGEM",
        "UNIDADE"
    ],

    "PEDIDOS": [
        "PEDIDO",
        "ITEM",
        "QTDE",
        "QUANTIDADE",
        "TOTAL"
    ],

    "CARGAS": [
        "CARGA",
        "MAPA",
        "ROMANEIO"
    ],

    "VIAGENS": [
        "VIAGEM",
        "ROTA",
        "MOTORISTA",
        "VEICULO"
    ],

    "NFE": [
        "NFE",
        "CHAVE",
        "DANFE",
        "EMITENTE",
        "DESTINATARIO"
    ]
}


def get_connection():
    return sqlite3.connect(DB)


def get_biggest_files():

    conn = get_connection()

    sql = """
    SELECT
        nome AS arquivo,
        registros
    FROM arquivos
    WHERE status = 'carregado'
    ORDER BY tamanho DESC, registros DESC
    LIMIT ?
    """

    rows = conn.execute(sql, (TOP_FILES,)).fetchall()

    conn.close()

    return [r[0] for r in rows]


def get_sample_text(arquivo):

    conn = get_connection()

    sql = """
    SELECT ascii
    FROM registros
    WHERE arquivo = ?
    LIMIT 1000
    """

    rows = conn.execute(sql, (arquivo,)).fetchall()

    conn.close()

    return "\n".join(
        r[0] or ""
        for r in rows
    )


def tokenize(text):

    words = re.findall(
        r"[A-ZÀ-Ü0-9]{3,}",
        text.upper()
    )

    return words


def classify(text):

    result = {}

    txt = text.upper()

    for category, patterns in KEYWORDS.items():

        score = 0

        for p in patterns:

            score += txt.count(p)

        result[category] = score

    return sorted(
        result.items(),
        key=lambda x: x[1],
        reverse=True
    )


def top_words(text):

    words = tokenize(text)

    freq = Counter(words)

    return freq.most_common(50)


def analyze_file(arquivo):

    print("=" * 80)
    print(arquivo)
    print("=" * 80)

    text = get_sample_text(arquivo)

    if not text.strip():

        print("SEM DADOS")
        return

    classes = classify(text)

    print()
    print("CLASSIFICACAO:")
    print()

    for name, score in classes[:5]:

        print(f"{name:20} {score}")

    print()
    print("TOP PALAVRAS:")
    print()

    for word, count in top_words(text):

        print(f"{word:25} {count}")

    print()


def main():

    print()
    print("=" * 80)
    print("COBOL TABLE PROFILER")
    print("=" * 80)

    arquivos = get_biggest_files()

    print()
    print(f"ARQUIVOS ANALISADOS: {len(arquivos)}")
    print()

    for arquivo in arquivos:

        analyze_file(arquivo)

    print()
    print("=" * 80)
    print("FINALIZADO")
    print("=" * 80)


if __name__ == "__main__":
    main()
