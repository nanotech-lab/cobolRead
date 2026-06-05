#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sqlite3
import json
import re
from pathlib import Path

DB = "/srv/cobolRead/dados.db"

OUTPUT = (
    "/srv/cobolRead/entities/"
    "INDI10.entities.json"
)

# =====================================================
# CLEAN
# =====================================================

def clean(txt):

    if not txt:
        return ""

    txt = txt.replace("\x00", " ")

    txt = re.sub(
        r"\s+",
        " ",
        txt
    )

    return txt.strip()

# =====================================================
# EXTRACT NAME
# =====================================================

def extract_header(header):

    header = clean(header)

    result = {
        "codigo": "",
        "nome": ""
    }

    m = re.search(
        r'([A-Z])([A-Z0-9 .&/\-]{5,})$',
        header
    )

    if m:

        result["nome"] = clean(
            m.group(2)
        )

    m2 = re.search(
        r'B;(.*?)[' + 'A-Z' + r'](?:[A-Z0-9 .&/\-]{5,})$',
        header
    )

    if m2:

        result["codigo"] = clean(
            m2.group(1)
        )

    return result

# =====================================================
# MAIN
# =====================================================

def main():

    print("=" * 60)
    print("REBUILD INDI10")
    print("=" * 60)

    conn = sqlite3.connect(DB)

    rows = conn.execute("""
        SELECT
            numero,
            offset,
            ascii
        FROM registros
        WHERE arquivo='INDI10.CTA'
        ORDER BY numero
    """).fetchall()

    print(
        f"[+] blocos lidos: "
        f"{len(rows)}"
    )

    entities = {}

    total = 0

    for idx, row in enumerate(rows):

        numero = row[0]
        offset = row[1]
        ascii_txt = row[2] or ""

        ascii_txt = clean(
            ascii_txt
        )

        if not ascii_txt.startswith("B;"):
            continue

        nome = ""
        endereco = ""
        cidade_uf = ""

        try:

            hdr = extract_header( ascii_txt)

            codigo = hdr["codigo"]

            nome = hdr["nome"]

            if idx + 1 < len(rows):

                endereco = clean(
                    rows[idx + 1][2]
                )

            if idx + 2 < len(rows):

                cidade_uf = clean(
                    rows[idx + 2][2]
                )

        except Exception:
            pass

        entity = {

            "numero": numero,

            "offset": offset,

            "nome": nome,

            "endereco": endereco,

            "cidade_uf": cidade_uf,

            "header": ascii_txt,

            "codigo": codigo,
        }

        entities[str(numero)] = entity

        total += 1

        if total % 1000 == 0:

            print(
                f"[+] entidades: "
                f"{total}"
            )

    Path(
        OUTPUT
    ).parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        OUTPUT,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            entities,
            f,
            indent=4,
            ensure_ascii=False
        )

    print()
    print("=" * 60)

    print(
        f"[+] entidades geradas: "
        f"{total}"
    )

    print(
        f"[+] arquivo: "
        f"{OUTPUT}"
    )

    print("=" * 60)

    conn.close()

# =====================================================
# START
# =====================================================

if __name__ == "__main__":
    main()