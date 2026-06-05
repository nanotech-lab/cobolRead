#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import re
import json
import sqlite3
import statistics

from pathlib import Path
from collections import defaultdict

# =====================================================
# CONFIG
# =====================================================

DB_PATH = Path(
    "/srv/cobolRead/dados.db"
)

OUTPUT_DIR = Path(
    "/srv/cobolRead/profiles"
)

OUTPUT_DIR.mkdir(
    parents=True,
    exist_ok=True
)

# =====================================================
# SQLITE
# =====================================================

def db():

    conn = sqlite3.connect(DB_PATH)

    conn.row_factory = sqlite3.Row

    return conn

# =====================================================
# TYPE INFERENCE
# =====================================================

def infer_type(values):

    if not values:
        return "UNKNOWN"

    # =============================================
    # DATE
    # =============================================

    date_count = 0

    for v in values:

        if re.fullmatch(
            r"\d{2}/\d{2}/\d{2}",
            v
        ):

            date_count += 1

    if date_count > len(values) * 0.7:

        return "DATE"

    # =============================================
    # TIME
    # =============================================

    time_count = 0

    for v in values:

        if re.fullmatch(
            r"\d{2}\.\d{2}",
            v
        ):

            time_count += 1

    if time_count > len(values) * 0.7:

        return "TIME"

    # =============================================
    # INTEGER
    # =============================================

    int_count = 0

    for v in values:

        if re.fullmatch(
            r"\d+",
            v
        ):

            int_count += 1

    if int_count > len(values) * 0.8:

        return "INTEGER"

    # =============================================
    # TEXT
    # =============================================

    return "TEXT"

# =====================================================
# TOKENIZER
# =====================================================

def tokenize(txt):

    tokens = []

    # =============================================
    # DATE
    # =============================================

    for m in re.finditer(

        r"\d{2}/\d{2}/\d{2}",

        txt
    ):

        tokens.append({

            "start": m.start(),

            "end": m.end(),

            "value": m.group(),

            "type": "DATE"
        })

    # =============================================
    # TIME
    # =============================================

    for m in re.finditer(

        r"\d{2}\.\d{2}",

        txt
    ):

        tokens.append({

            "start": m.start(),

            "end": m.end(),

            "value": m.group(),

            "type": "TIME"
        })

    # =============================================
    # INTEGER
    # =============================================

    for m in re.finditer(

        r"\b\d+\b",

        txt
    ):

        if len(m.group()) < 3:
            continue

        tokens.append({

            "start": m.start(),

            "end": m.end(),

            "value": m.group(),

            "type": "INTEGER"
        })

    # =============================================
    # TEXT
    # =============================================

    for m in re.finditer(

        r"[A-Z][A-Z\s\-\.\&]{4,}",

        txt
    ):

        value = m.group().strip()

        if len(value) < 5:
            continue

        tokens.append({

            "start": m.start(),

            "end": m.end(),

            "value": value,

            "type": "TEXT"
        })

    tokens = sorted(

        tokens,

        key=lambda x: x["start"]
    )

    return tokens

# =====================================================
# PROFILE SINGLE FILE
# =====================================================

def process_file(
    arquivo,
    rows
):

    print("=" * 60)

    print(
        f"[+] PROCESSANDO "
        f"{arquivo}"
    )

    print(
        f"[+] REGISTROS: "
        f"{len(rows)}"
    )

    # =================================================
    # OFFSET MAP
    # =================================================

    offset_map = defaultdict(list)

    for r in rows:

        txt = r["ascii"]

        tokens = tokenize(txt)

        for t in tokens:

            key = (
                t["start"],
                t["end"] - t["start"]
            )

            offset_map[key].append({

                "value": t["value"],

                "type": t["type"]
            })

    # =================================================
    # PROFILE
    # =================================================

    profile = []

    for key, values in offset_map.items():

        offset = key[0]

        size = key[1]

        raw_values = [
            x["value"]
            for x in values
        ]

        inferred = infer_type(
            raw_values
        )

        # =============================================
        # STABILITY
        # =============================================

        stability = len(values) / len(rows)

        if stability < 0.10:
            continue

        # =============================================
        # EXAMPLES
        # =============================================

        examples = raw_values[:10]

        # =============================================
        # FIELD NAME
        # =============================================

        field_name = f"{inferred}_{offset}"

        if inferred == "DATE":

            field_name = "DATA"

        elif inferred == "TIME":

            field_name = "HORA"

        elif inferred == "INTEGER":

            avg_size = statistics.mean(
                len(v)
                for v in raw_values
            )

            if avg_size <= 4:

                field_name = "CODIGO"

            else:

                field_name = "NUMERO"

        elif inferred == "TEXT":

            sample = " ".join(
                examples
            ).upper()

            if "VENDEDOR" in sample:

                field_name = "VENDEDOR"

            elif "RUA" in sample:

                field_name = "ENDERECO"

            elif "TRANSPORTE" in sample:

                field_name = "TRANSPORTADORA"

            elif "PEDIDO" in sample:

                field_name = "PEDIDO_DESC"

            else:

                field_name = "DESCRICAO"

        profile.append({

            "offset": offset,

            "size": size,

            "type": inferred,

            "field_name": field_name,

            "stability": round(
                stability,
                4
            ),

            "examples": examples
        })

    # =================================================
    # SORT
    # =================================================

    profile = sorted(

        profile,

        key=lambda x: x["offset"]
    )

    # =================================================
    # SAVE JSON
    # =================================================

    json_name = arquivo.replace(
        ".CTA",
        ".profile.json"
    )

    output_json = OUTPUT_DIR / json_name

    with open(
        output_json,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(

            profile,

            f,

            indent=4,

            ensure_ascii=False
        )

    # =================================================
    # GENERATE COPYBOOK
    # =================================================

    copybook = []

    copybook.append(
        "01 REGISTRO."
    )

    for p in profile:

        size = p["size"]

        typ = p["type"]

        field_name = p["field_name"]

        if typ == "INTEGER":

            pic = f"PIC 9({size})."

        else:

            pic = f"PIC X({size})."

        line = (

            f"   05 {field_name:<25} "
            f"{pic}"
        )

        copybook.append(line)

    cob_name = arquivo.replace(
        ".CTA",
        ".cpy"
    )

    output_cob = OUTPUT_DIR / cob_name

    with open(
        output_cob,
        "w",
        encoding="utf-8"
    ) as f:

        f.write(
            "\n".join(copybook)
        )

    # =================================================
    # PRINT SUMMARY
    # =================================================

    print(
        f"[+] JSON: "
        f"{output_json.name}"
    )

    print(
        f"[+] COPYBOOK: "
        f"{output_cob.name}"
    )

    print(
        f"[+] CAMPOS: "
        f"{len(profile)}"
    )

    print("-" * 60)

    for p in profile[:20]:

        print(

            f"{p['offset']:>5} | "
            f"{p['size']:>3} | "
            f"{p['type']:<10} | "
            f"{p['field_name']:<20} | "
            f"{p['examples'][:2]}"
        )

# =====================================================
# MAIN
# =====================================================

def main():

    conn = db()

    arquivos = conn.execute("""

    SELECT
        nome AS arquivo,
        registros AS total

    FROM arquivos

    WHERE status = 'carregado'

    ORDER BY tamanho DESC, registros DESC

    """).fetchall()

    if not arquivos:

        print(
            "[!] NENHUM ARQUIVO INDEXADO"
        )

        return

    print(
        f"[+] ARQUIVOS: "
        f"{len(arquivos)}"
    )

    for item in arquivos:

        arquivo = item["arquivo"]

        total = item["total"]

        print("=" * 60)

        print(
            f"[+] LENDO "
            f"{arquivo} "
            f"({total} registros)"
        )

        rows = conn.execute("""

        SELECT
            numero,
            ascii

        FROM registros

        WHERE arquivo=?

        LIMIT 5000

        """, (

            arquivo,
        )).fetchall()

        if not rows:

            print(
                "[!] SEM REGISTROS"
            )

            continue

        process_file(
            arquivo,
            rows
        )

    conn.close()

    print("=" * 60)

    print(
        "[+] FINALIZADO"
    )

    print(
        f"[+] OUTPUT: "
        f"{OUTPUT_DIR}"
    )

# =====================================================
# START
# =====================================================

if __name__ == "__main__":

    main()
