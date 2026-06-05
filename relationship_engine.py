#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import statistics

from pathlib import Path
from collections import defaultdict

# =====================================================
# CONFIG
# =====================================================

PROFILE_DIR = Path(
    "/srv/cobolRead/profiles"
)

OUTPUT_DIR = Path(
    "/srv/cobolRead/relationships"
)

OUTPUT_DIR.mkdir(
    parents=True,
    exist_ok=True
)

# =====================================================
# LOAD PROFILES
# =====================================================

def load_profiles():

    profiles = {}

    for f in PROFILE_DIR.glob("*.profile.json"):

        try:

            with open(
                f,
                "r",
                encoding="utf-8"
            ) as fp:

                data = json.load(fp)

            profiles[f.stem.replace(
                ".profile",
                ""
            )] = data

        except Exception as e:

            print(e)

    return profiles

# =====================================================
# NORMALIZE FIELD NAME
# =====================================================

def normalize(name):

    name = name.upper()

    replacements = {

        "CODIGO": "ID",
        "CLIENTE": "CLIENTE_ID",
        "VENDEDOR": "VENDEDOR_ID",
        "PRODUTO": "PRODUTO_ID",
        "FORNECEDOR": "FORNECEDOR_ID",
        "TRANSPORTADORA": "TRANSPORTADORA_ID",
    }

    for k, v in replacements.items():

        if k in name:

            return v

    return name

# =====================================================
# DETECT PRIMARY KEYS
# =====================================================

def detect_primary_keys(
    profiles
):

    primary_keys = {}

    for arquivo, fields in profiles.items():

        candidates = []

        for f in fields:

            typ = f.get("type")

            size = f.get("size")

            name = f.get(
                "field_name",
                ""
            ).upper()

            stability = f.get(
                "stability",
                0
            )

            if typ != "INTEGER":
                continue

            if size > 12:
                continue

            if stability < 0.5:
                continue

            score = 0

            if "CODIGO" in name:
                score += 10

            if "ID" in name:
                score += 8

            if size <= 6:
                score += 5

            candidates.append({

                "field": f,
                "score": score
            })

        candidates = sorted(

            candidates,

            key=lambda x: x["score"],

            reverse=True
        )

        if candidates:

            primary_keys[arquivo] = \
                candidates[0]["field"]

    return primary_keys

# =====================================================
# FIELD SIMILARITY
# =====================================================

def similarity(a, b):

    score = 0

    if a["type"] == b["type"]:

        score += 5

    if abs(
        a["size"] - b["size"]
    ) <= 2:

        score += 5

    an = normalize(
        a["field_name"]
    )

    bn = normalize(
        b["field_name"]
    )

    if an == bn:

        score += 20

    elif an in bn:

        score += 10

    elif bn in an:

        score += 10

    return score

# =====================================================
# DETECT RELATIONSHIPS
# =====================================================

def detect_relationships(
    profiles,
    primary_keys
):

    relationships = []

    for src_table, src_fields in profiles.items():

        for dst_table, pk_field in primary_keys.items():

            if src_table == dst_table:
                continue

            for f in src_fields:

                score = similarity(
                    f,
                    pk_field
                )

                if score < 20:
                    continue

                relationships.append({

                    "source_table":
                        src_table,

                    "source_field":
                        f["field_name"],

                    "target_table":
                        dst_table,

                    "target_field":
                        pk_field["field_name"],

                    "score":
                        score,

                    "source_type":
                        f["type"],

                    "target_type":
                        pk_field["type"]
                })

    return relationships

# =====================================================
# GROUP MODULES
# =====================================================

def detect_modules(profiles):

    modules = defaultdict(list)

    keywords = {

        "FINANCEIRO": [

            "PAGAR",
            "RECEBER",
            "FINAN",
            "BANCO",
            "CAIXA",
            "TITULO",
            "BOLETO"
        ],

        "ESTOQUE": [

            "ESTOQUE",
            "PRODUTO",
            "ITEM",
            "ALMOX"
        ],

        "FATURAMENTO": [

            "NOTA",
            "PEDIDO",
            "VENDA",
            "FATURA"
        ],

        "CLIENTES": [

            "CLIENTE",
            "FORNECEDOR",
            "VENDEDOR"
        ],

        "LOGISTICA": [

            "TRANSP",
            "FRETE",
            "VIAGEM"
        ]
    }

    for arquivo, fields in profiles.items():

        text = json.dumps(
            fields
        ).upper()

        for module, words in keywords.items():

            for w in words:

                if w in text:

                    modules[module].append(
                        arquivo
                    )

                    break

    return modules

# =====================================================
# GENERATE SQL
# =====================================================

def generate_sql(
    profiles,
    relationships,
    primary_keys
):

    sql = []

    for table, fields in profiles.items():

        sql.append(
            f"CREATE TABLE {table.lower()} ("
        )

        cols = []

        pk = primary_keys.get(table)

        for f in fields:

            name = f["field_name"] \
                .lower()

            typ = f["type"]

            if typ == "INTEGER":

                sql_type = "INTEGER"

            elif typ in [

                "DATE",
                "TIME"
            ]:

                sql_type = "TEXT"

            else:

                sql_type = "TEXT"

            line = f"    {name} {sql_type}"

            if pk and \
               pk["field_name"] == \
               f["field_name"]:

                line += " PRIMARY KEY"

            cols.append(line)

        # =========================================
        # FOREIGN KEYS
        # =========================================

        for rel in relationships:

            if rel["source_table"] != table:
                continue

            cols.append(

                f"    FOREIGN KEY("
                f"{rel['source_field'].lower()}"
                f") REFERENCES "
                f"{rel['target_table'].lower()}"
                f"("
                f"{rel['target_field'].lower()}"
                f")"
            )

        sql.append(
            ",\n".join(cols)
        )

        sql.append(");\n")

    return "\n".join(sql)

# =====================================================
# SAVE JSON
# =====================================================

def save_json(
    filename,
    data
):

    path = OUTPUT_DIR / filename

    with open(
        path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(

            data,

            f,

            indent=4,

            ensure_ascii=False
        )

# =====================================================
# MAIN
# =====================================================

def main():

    print("=" * 60)
    print("[+] LOADING PROFILES")

    profiles = load_profiles()

    print(
        f"[+] PROFILES: "
        f"{len(profiles)}"
    )

    if not profiles:

        print(
            "[!] NENHUM PROFILE"
        )

        return

    # =================================================
    # PRIMARY KEYS
    # =================================================

    print("=" * 60)
    print("[+] DETECTING PRIMARY KEYS")

    primary_keys = detect_primary_keys(
        profiles
    )

    for table, pk in primary_keys.items():

        print(

            f"{table:<20} -> "
            f"{pk['field_name']}"
        )

    # =================================================
    # RELATIONSHIPS
    # =================================================

    print("=" * 60)
    print("[+] DETECTING RELATIONSHIPS")

    relationships = detect_relationships(

        profiles,

        primary_keys
    )

    for rel in relationships[:50]:

        print(

            f"{rel['source_table']}."
            f"{rel['source_field']}"

            f" -> "

            f"{rel['target_table']}."
            f"{rel['target_field']}"

            f" ({rel['score']})"
        )

    # =================================================
    # MODULES
    # =================================================

    print("=" * 60)
    print("[+] DETECTING ERP MODULES")

    modules = detect_modules(
        profiles
    )

    for mod, files in modules.items():

        print()

        print(f"[{mod}]")

        for f in files[:20]:

            print(
                f"  - {f}"
            )

    # =================================================
    # SAVE JSON
    # =================================================

    save_json(

        "relationships.json",

        relationships
    )

    save_json(

        "primary_keys.json",

        primary_keys
    )

    save_json(

        "modules.json",

        modules
    )

    # =================================================
    # GENERATE SQL
    # =================================================

    sql = generate_sql(

        profiles,

        relationships,

        primary_keys
    )

    sql_file = OUTPUT_DIR / "schema.sql"

    with open(
        sql_file,
        "w",
        encoding="utf-8"
    ) as f:

        f.write(sql)

    # =================================================
    # FINAL
    # =================================================

    print("=" * 60)

    print("[+] FINALIZADO")

    print()

    print(
        f"[+] OUTPUT: "
        f"{OUTPUT_DIR}"
    )

    print()

    print("[+] FILES:")

    print(
        "relationships.json"
    )

    print(
        "primary_keys.json"
    )

    print(
        "modules.json"
    )

    print(
        "schema.sql"
    )

# =====================================================
# START
# =====================================================

if __name__ == "__main__":

    main()