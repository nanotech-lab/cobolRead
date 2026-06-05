#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sqlite3
import json
import re
from pathlib import Path
from collections import Counter

DB = "/srv/cobolRead/dados.db"

ENTITIES_DIR = Path(
    "/srv/cobolRead/entities"
)

TOP_TABLES = 30

# =====================================================
# UTILS
# =====================================================

def clean(txt):

    if not txt:
        return ""

    txt = str(txt)

    txt = txt.replace("\x00", " ")

    txt = re.sub(
        r"\s+",
        " ",
        txt
    )

    return txt.strip()

# =====================================================
# BIGGEST TABLES
# =====================================================

def get_biggest_tables(conn):

    sql = """
    SELECT
        a.nome,
        a.registros
    FROM arquivos a
    WHERE a.status = 'carregado'
    ORDER BY a.tamanho DESC, a.registros DESC
    LIMIT ?
    """

    return conn.execute(
        sql,
        (TOP_TABLES,)
    ).fetchall()

# =====================================================
# SAMPLE
# =====================================================

def get_sample(conn, arquivo):

    sql = """
    SELECT ascii
    FROM registros
    WHERE arquivo=?
    LIMIT 500
    """

    rows = conn.execute(
        sql,
        (arquivo,)
    ).fetchall()

    return [
        clean(r[0])
        for r in rows
    ]

# =====================================================
# DETECT TYPE
# =====================================================

def detect_type(samples):

    joined = "\n".join(samples)

    # =================================
    # CLIENTES
    # =================================

    if "RUA " in joined:

        if re.search(
            r'B;',
            joined
        ):
            return "CLIENTES"

    # =================================
    # NFE
    # =================================

    if re.search(
        r'\b\d{44}\b',
        joined
    ):
        return "NFE"

    # =================================
    # FISCAL
    # =================================

    fiscal_words = [

        "COFINS",
        "PIS",
        "IBPT",
        "TRIBUTOS",
        "ICMS",
        "NFE",
        "NF-E"
    ]

    for w in fiscal_words:

        if w in joined.upper():

            return "FISCAL"

    # =================================
    # EMPRESAS
    # =================================

    if "LTDA" in joined:

        return "EMPRESAS"

    return "DESCONHECIDO"

# =====================================================
# HEADER PARSER
# =====================================================

def parse_header(header):

    header = clean(header)

    result = {

        "codigo": "",
        "nome": ""
    }

    m = re.search(
        r'N([A-Z0-9 .&/\-]{5,})$',
        header
    )

    if m:

        result["nome"] = clean(
            m.group(1)
        )

    m2 = re.search(
        r'B;(.*?)N[A-Z]',
        header
    )

    if m2:

        result["codigo"] = clean(
            m2.group(1)
        )

    return result

# =====================================================
# REBUILD CLIENTES
# =====================================================

def rebuild_clientes(conn, arquivo):

    print()
    print(f"[+] REBUILD CLIENTES {arquivo}")

    rows = conn.execute("""

        SELECT
            numero,
            offset,
            ascii
        FROM registros
        WHERE arquivo=?
        ORDER BY numero

    """, (arquivo,)).fetchall()

    entities = {}

    total = 0

    for idx, row in enumerate(rows):

        numero = row[0]
        offset = row[1]

        txt = clean(
            row[2]
        )

        if not txt.startswith("B;"):
            continue

        hdr = parse_header(txt)

        nome = hdr["nome"]
        codigo = hdr["codigo"]

        endereco = ""
        cidade = ""

        if idx + 1 < len(rows):

            endereco = clean(
                rows[idx + 1][2]
            )

        if idx + 2 < len(rows):

            cidade = clean(
                rows[idx + 2][2]
            )

        entities[str(numero)] = {

            "codigo": codigo,

            "nome": nome,

            "endereco": endereco,

            "cidade_uf": cidade,

            "header": txt
        }

        total += 1

    outfile = ENTITIES_DIR / (
        arquivo.replace(
            ".CTA",
            ""
        ) + ".entities.json"
    )

    with open(
        outfile,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            entities,
            f,
            indent=4,
            ensure_ascii=False
        )

    print(
        f"[+] entidades: {total}"
    )

    return total

# =====================================================
# REBUILD GENERIC
# =====================================================

def rebuild_generic(conn, arquivo):

    print()
    print(
        f"[+] GENERIC {arquivo}"
    )

    rows = conn.execute("""

        SELECT
            numero,
            ascii
        FROM registros
        WHERE arquivo=?
        ORDER BY numero
        LIMIT 50000

    """, (arquivo,)).fetchall()

    entities = {}

    for numero, txt in rows:

        txt = clean(txt)

        if len(txt) < 10:
            continue

        entities[str(numero)] = {

            "texto": txt
        }

    outfile = ENTITIES_DIR / (

        arquivo.replace(
            ".CTA",
            ""
        ) + ".entities.json"
    )

    with open(
        outfile,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            entities,
            f,
            indent=4,
            ensure_ascii=False
        )

    return len(entities)

# =====================================================
# MAIN
# =====================================================

def main():

    ENTITIES_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    conn = sqlite3.connect(DB)

    report = {}

    tables = get_biggest_tables(
        conn
    )

    print("=" * 70)
    print("AUTO REBUILD")
    print("=" * 70)

    for arquivo, qtd in tables:

        print()
        print(
            f"[+] {arquivo}"
        )

        print(
            f"    registros={qtd}"
        )

        samples = get_sample(
            conn,
            arquivo
        )

        tipo = detect_type(
            samples
        )

        print(
            f"    tipo={tipo}"
        )

        total = 0

        try:

            if tipo == "CLIENTES":

                total = rebuild_clientes(
                    conn,
                    arquivo
                )

            else:

                total = rebuild_generic(
                    conn,
                    arquivo
                )

        except Exception as e:

            print(
                f"[ERRO] {e}"
            )

        report[arquivo] = {

            "registros": qtd,

            "tipo": tipo,

            "entities": total
        }

    with open(

        ENTITIES_DIR /
        "auto_report.json",

        "w",
        encoding="utf-8"

    ) as f:

        json.dump(
            report,
            f,
            indent=4,
            ensure_ascii=False
        )

    print()
    print("=" * 70)
    print("FINALIZADO")
    print("=" * 70)

if __name__ == "__main__":
    main()
