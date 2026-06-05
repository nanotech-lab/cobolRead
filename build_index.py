#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import re
from pathlib import Path
from collections import defaultdict

# =====================================================
# CONFIG
# =====================================================

ENTITY_DIR = Path(
    "/srv/cobolRead/entities"
)

OUTPUT = Path(
    "/srv/cobolRead/search_index.json"
)

# =====================================================
# NORMALIZE
# =====================================================

def normalize(txt):

    if txt is None:
        return ""

    txt = str(txt)

    txt = txt.upper()

    txt = re.sub(
        r"[^A-Z0-9]+",
        " ",
        txt
    )

    return txt.strip()

# =====================================================
# TOKENIZE
# =====================================================

def tokenize(txt):

    txt = normalize(txt)

    out = []

    for token in txt.split():

        token = token.strip()

        if len(token) < 2:
            continue

        out.append(token)

    return out

# =====================================================
# LOAD JSON
# =====================================================

def load_json(path):

    try:

        with open(
            path,
            "r",
            encoding="utf-8"
        ) as f:

            return json.load(f)

    except Exception as e:

        print(
            f"[ERRO] {path.name}: {e}"
        )

        return {}

# =====================================================
# EXTRACT VALUES
# =====================================================

def extract_values(entity):

    values = []

    if isinstance(entity, dict):

        for k, v in entity.items():

            values.append(str(k))

            if isinstance(v, dict):

                for k2, v2 in v.items():

                    values.append(str(k2))
                    values.append(str(v2))

            else:

                values.append(str(v))

    else:

        values.append(str(entity))

    return values

# =====================================================
# BUILD INDEX
# =====================================================

def build_index():

    print("=" * 70)
    print("REALTIME SEARCH INDEX")
    print("=" * 70)

    files = sorted(
        ENTITY_DIR.glob(
            "*.entities.json"
        )
    )

    print()
    print(
        f"[+] ENTITY FILES: {len(files)}"
    )

    index = defaultdict(list)

    total_entities = 0

    for file in files:

        table = file.stem.replace(
            ".entities",
            ""
        )

        print()
        print(
            f"[+] PROCESSANDO {table}"
        )

        entities = load_json(file)

        print(
            f"    entidades: {len(entities)}"
        )

        for entity_id, entity in entities.items():

            total_entities += 1

            values = extract_values(
                entity
            )

            values.append(entity_id)
            values.append(table)

            tokens_found = set()

            for value in values:

                for token in tokenize(value):

                    tokens_found.add(
                        token
                    )

            for token in tokens_found:

                index[token].append({

                    "table": table,

                    "id": entity_id,

                    "entity": entity

                })

    print()
    print("[+] SALVANDO INDEX")

    with open(
        OUTPUT,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            dict(index),
            f,
            indent=4,
            ensure_ascii=False
        )

    print()
    print("=" * 70)
    print("[+] FINALIZADO")
    print("=" * 70)

    print()

    print(
        f"[+] ENTITIES: {total_entities}"
    )

    print(
        f"[+] TOKENS: {len(index)}"
    )

    print(
        f"[+] OUTPUT: {OUTPUT}"
    )

# =====================================================
# START
# =====================================================

if __name__ == "__main__":

    build_index()