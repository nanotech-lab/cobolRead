#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import sqlite3
import re

from pathlib import Path
from collections import defaultdict

# =====================================================
# CONFIG
# =====================================================

DB_PATH = Path(
    "/srv/cobolRead/dados.db"
)

PROFILE_DIR = Path(
    "/srv/cobolRead/profiles"
)

REL_DIR = Path(
    "/srv/cobolRead/relationships"
)

ENTITY_DIR = Path(
    "/srv/cobolRead/entities"
)

ENTITY_DIR.mkdir(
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
# LOAD JSON
# =====================================================

def load_json(path):

    if not path.exists():
        return None

    try:

        with open(
            path,
            "r",
            encoding="utf-8"
        ) as f:

            return json.load(f)

    except Exception as e:

        print(e)

        return None

# =====================================================
# LOAD PROFILES
# =====================================================

def load_profiles():

    profiles = {}

    for f in PROFILE_DIR.glob(
        "*.profile.json"
    ):

        try:

            with open(
                f,
                "r",
                encoding="utf-8"
            ) as fp:

                data = json.load(fp)

            table = f.stem.replace(
                ".profile",
                ""
            )

            profiles[table] = data

        except Exception as e:

            print(e)

    return profiles

# =====================================================
# PRIMARY KEYS
# =====================================================

def load_primary_keys():

    path = REL_DIR / \
        "primary_keys.json"

    data = load_json(path)

    if not data:
        return {}

    return data

# =====================================================
# RELATIONSHIPS
# =====================================================

def load_relationships():

    path = REL_DIR / \
        "relationships.json"

    data = load_json(path)

    if not data:
        return []

    return data

# =====================================================
# ARQUIVO RESOLUTION
# =====================================================

def resolve_arquivo_name(conn, table):

    candidates = [
        table,
    ]

    if not table.upper().endswith(".CTA"):
        candidates.append(
            f"{table}.CTA"
        )

    for candidate in candidates:

        row = conn.execute("""

        SELECT nome
        FROM arquivos
        WHERE UPPER(nome)=UPPER(?)
        LIMIT 1

        """, (

            candidate,
        )).fetchone()

        if row:
            return row["nome"]

    return table

# =====================================================
# FIELD EXTRACTION
# =====================================================

def extract_fields(
    ascii_text,
    profile
):

    result = {}

    for field in profile:

        offset = field.get(
            "offset",
            0
        )

        size = field.get(
            "size",
            0
        )

        field_name = field.get(
            "field_name",
            "FIELD"
        )

        field_type = field.get(
            "type",
            "TEXT"
        )

        if offset >= len(ascii_text):
            continue

        value = ascii_text[
            offset:
            offset + size
        ].strip()

        if not value:
            continue

        # =============================================
        # NORMALIZE
        # =============================================

        if field_type == "INTEGER":

            digits = re.sub(
                r"\D",
                "",
                value
            )

            value = digits

        result[field_name] = value

    return result

# =====================================================
# BUILD ENTITIES
# =====================================================

def build_entities():

    conn = db()

    profiles = load_profiles()

    primary_keys = load_primary_keys()

    relationships = load_relationships()

    print("=" * 60)
    print("[+] BUILDING ENTITIES")

    # =================================================
    # ENTITY INDEX
    # =================================================

    entity_index = {}

    # =================================================
    # PROCESS TABLES
    # =================================================

    for table, profile in profiles.items():

        print("=" * 60)

        print(
            f"[+] TABLE: {table}"
        )

        arquivo_name = resolve_arquivo_name(
            conn,
            table
        )

        rows = conn.execute("""

        SELECT
            numero,
            ascii

        FROM registros

        WHERE arquivo=?

        LIMIT 5000

        """, (

            arquivo_name,
        )).fetchall()

        if not rows:

            print(
                "[!] NO ROWS"
            )

            continue

        pk_info = primary_keys.get(
            table
        )

        if not pk_info:

            print(
                "[!] NO PRIMARY KEY"
            )

            continue

        pk_name = pk_info[
            "field_name"
        ]

        entities = {}

        total = 0

        for r in rows:

            parsed = extract_fields(

                r["ascii"],

                profile
            )

            if not parsed:
                continue

            pk_value = parsed.get(
                pk_name
            )

            if not pk_value:
                continue

            entities[
                str(pk_value)
            ] = {

                "table": table,

                "primary_key": pk_name,

                "primary_value":
                    pk_value,

                "fields": parsed,

                "relations": []
            }

            total += 1

        # =============================================
        # SAVE TABLE ENTITIES
        # =============================================

        out = ENTITY_DIR / (

            table +
            ".entities.json"
        )

        with open(
            out,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(

                entities,

                f,

                indent=4,

                ensure_ascii=False
            )

        entity_index[
            table
        ] = entities

        print(
            f"[+] ENTITIES: {total}"
        )

    conn.close()

    # =================================================
    # LINK RELATIONSHIPS
    # =================================================

    print("=" * 60)
    print("[+] LINKING RELATIONSHIPS")

    for rel in relationships:

        src_table = rel[
            "source_table"
        ]

        src_field = rel[
            "source_field"
        ]

        dst_table = rel[
            "target_table"
        ]

        dst_field = rel[
            "target_field"
        ]

        src_entities = entity_index.get(
            src_table,
            {}
        )

        dst_entities = entity_index.get(
            dst_table,
            {}
        )

        if not src_entities:
            continue

        if not dst_entities:
            continue

        links = 0

        for entity_id, entity \
            in src_entities.items():

            fields = entity[
                "fields"
            ]

            value = fields.get(
                src_field
            )

            if not value:
                continue

            target = dst_entities.get(
                str(value)
            )

            if not target:
                continue

            entity[
                "relations"
            ].append({

                "target_table":
                    dst_table,

                "target_id":
                    value,

                "target_field":
                    dst_field
            })

            links += 1

        print(

            f"{src_table} -> "
            f"{dst_table} "
            f"({links} links)"
        )

    # =================================================
    # SAVE GLOBAL INDEX
    # =================================================

    global_index = {}

    for table, entities \
        in entity_index.items():

        global_index[
            table
        ] = list(
            entities.keys()
        )[:500]

    out = ENTITY_DIR / \
        "entity_index.json"

    with open(
        out,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(

            global_index,

            f,

            indent=4,

            ensure_ascii=False
        )

    # =================================================
    # ENTITY GRAPH
    # =================================================

    graph = []

    for table, entities \
        in entity_index.items():

        for entity_id, entity \
            in entities.items():

            for rel in entity[
                "relations"
            ]:

                graph.append({

                    "source_table":
                        table,

                    "source_id":
                        entity_id,

                    "target_table":
                        rel[
                            "target_table"
                        ],

                    "target_id":
                        rel[
                            "target_id"
                        ]
                })

    out = ENTITY_DIR / \
        "entity_graph.json"

    with open(
        out,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(

            graph,

            f,

            indent=4,

            ensure_ascii=False
        )

    # =================================================
    # SUMMARY
    # =================================================

    print("=" * 60)

    print("[+] FINALIZADO")

    print()

    print(
        f"[+] OUTPUT: "
        f"{ENTITY_DIR}"
    )

    print()

    print("[+] FILES:")

    print(
        "entity_index.json"
    )

    print(
        "entity_graph.json"
    )

    print(
        "*.entities.json"
    )

# =====================================================
# START
# =====================================================

if __name__ == "__main__":

    build_entities()
