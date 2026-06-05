#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
IMPORTER ESTRUTURAL COBOL
------------------------------------------------

Usa schemas JSON gerados pelo scanner
para importar CTAs usando offsets reais.

Fluxo:

DLL
 ↓
cobol_schema_scanner.py
 ↓
schemas/*.json
 ↓
importer.py
 ↓
SQLite
 ↓
Flask

"""

import json
import sqlite3
from pathlib import Path

# =========================================================
# DLL
# =========================================================

BASE_DLL = Path(
    "/home/renan/.gvfs/"
    "smb-share:server=192.168.200.121,share=d/INDPRG"
)

# =========================================================
# CTA
# =========================================================

BASE_CTA = Path(
    "/home/renan/.gvfs/"
    "smb-share:server=192.168.200.121,share=d/INDB"
)

# =========================================================
# SCHEMAS
# =========================================================

SCHEMA_DIR = Path(
    "/srv/cobolRead/schemas"
)

# =========================================================
# PROJETO
# =========================================================

BASE_PROJECT = Path(
    "/srv/cobolRead"
)

DB_PATH = BASE_PROJECT / "dados.db"

PRINTABLE = bytes(range(32, 127))

# =========================================================
# SQLITE
# =========================================================

def get_connection():

    conn = sqlite3.connect(DB_PATH)

    return conn


def create_tables(conn):

    conn.execute("""
    CREATE TABLE IF NOT EXISTS layouts (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        arquivo TEXT,
        campo TEXT,
        offset INTEGER,
        tamanho INTEGER,
        tipo TEXT,
        origem_dll TEXT
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS registros (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        arquivo TEXT,
        offset INTEGER,

        campo1 TEXT,
        campo2 TEXT,
        campo3 TEXT,
        campo4 TEXT,
        campo5 TEXT,
        campo6 TEXT,
        campo7 TEXT,
        campo8 TEXT,
        campo9 TEXT,
        campo10 TEXT,

        ascii TEXT
    )
    """)

    conn.commit()

# =========================================================
# ASCII
# =========================================================

def clean_ascii(raw):

    out = []

    for b in raw:

        if b in PRINTABLE:
            out.append(chr(b))
        else:
            out.append(" ")

    txt = "".join(out)

    return txt.strip()

# =========================================================
# RECORD SIZE
# =========================================================

def detect_record_size(header):

    candidates = [

        int.from_bytes(header[56:58], "big"),
        int.from_bytes(header[56:58], "little"),

        int.from_bytes(header[58:60], "big"),
        int.from_bytes(header[58:60], "little"),
    ]

    for c in candidates:

        if 50 <= c <= 4096:
            return c

    return 403

# =========================================================
# LOAD SCHEMA
# =========================================================

def load_schema(schema_file):

    try:

        with open(schema_file, "r", encoding="utf-8") as f:

            return json.load(f)

    except Exception as e:

        print(f"[!] erro schema {schema_file}: {e}")

        return None

# =========================================================
# SAVE LAYOUT
# =========================================================

def save_layout(conn, arquivo, schema):

    conn.execute(
        "DELETE FROM layouts WHERE arquivo=?",
        (arquivo,)
    )

    all_fields = []

    for item in schema.get("int_fields", []):

        all_fields.append(item)

    for item in schema.get("string_fields", []):

        all_fields.append(item)

    idx = 1

    for item in all_fields[:50]:

        campo = f"CAMPO_{idx}"

        conn.execute("""
        INSERT INTO layouts (

            arquivo,
            campo,
            offset,
            tamanho,
            tipo,
            origem_dll

        )
        VALUES (?, ?, ?, ?, ?, ?)
        """, (

            arquivo,
            campo,
            item.get("offset"),
            item.get("size"),
            item.get("tipo"),
            schema.get("dll")
        ))

        idx += 1

    conn.commit()

# =========================================================
# EXTRAI VALOR
# =========================================================

def extract_value(chunk, offset, size, tipo):

    try:

        if offset >= len(chunk):
            return ""

        end = offset + size

        raw = chunk[offset:end]

        if tipo == "int":

            txt = clean_ascii(raw)

            txt = "".join([
                c for c in txt
                if c.isdigit()
            ])

            return txt

        txt = clean_ascii(raw)

        return txt

    except Exception:

        return ""

# =========================================================
# INSERT
# =========================================================

def insert_record(
    conn,
    arquivo,
    offset,
    values,
    ascii_text
):

    while len(values) < 10:
        values.append("")

    conn.execute("""
    INSERT INTO registros (

        arquivo,
        offset,

        campo1,
        campo2,
        campo3,
        campo4,
        campo5,
        campo6,
        campo7,
        campo8,
        campo9,
        campo10,

        ascii

    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (

        arquivo,
        offset,

        values[0],
        values[1],
        values[2],
        values[3],
        values[4],
        values[5],
        values[6],
        values[7],
        values[8],
        values[9],

        ascii_text
    ))

# =========================================================
# PROCESS CTA
# =========================================================

def process_cta(cta_path, schema):

    conn = get_connection()

    create_tables(conn)

    print("=" * 70)
    print(f"[+] IMPORTANDO: {cta_path.name}")

    conn.execute(
        "DELETE FROM registros WHERE arquivo=?",
        (cta_path.name,)
    )

    conn.commit()

    save_layout(
        conn,
        cta_path.name,
        schema
    )

    try:

        size_mb = (
            cta_path.stat().st_size
            / 1024 / 1024
        )

        print(f"[+] tamanho: {size_mb:.2f} MB")

        if size_mb > 500:

            print(f"[!] ignorando gigante")

            return

    except Exception:
        pass

    with open(cta_path, "rb") as f:

        header = f.read(128)

        record_size = detect_record_size(header)

        print(f"[+] record size: {record_size}")

        f.seek(0)

        offset_reg = 0

        total = 0

        all_fields = []

        for item in schema.get("int_fields", []):

            all_fields.append(item)

        for item in schema.get("string_fields", []):

            all_fields.append(item)

        while True:

            chunk = f.read(record_size)

            if not chunk:
                break

            values = []

            for field in all_fields[:10]:

                value = extract_value(

                    chunk,

                    field.get("offset", 0),

                    field.get("size", 0),

                    field.get("tipo", "string")
                )

                values.append(value)

            ascii_text = clean_ascii(chunk)

            insert_record(

                conn,

                cta_path.name,

                offset_reg,

                values,

                ascii_text
            )

            total += 1

            if total % 1000 == 0:

                conn.commit()

                print(f"[+] {total} registros")

            offset_reg += record_size

    conn.commit()

    conn.close()

    print(f"[+] FINALIZADO: {total}")

# =========================================================
# MAIN
# =========================================================

def main():

    schemas = list(
        SCHEMA_DIR.glob("*.json")
    )

    print("=" * 70)
    print(f"[+] schemas encontrados: {len(schemas)}")
    print("=" * 70)

    processed = []

    for schema_file in schemas:

        print(f"[+] schema: {schema_file.name}")

        schema = load_schema(schema_file)

        if not schema:
            continue

        ctas = schema.get("ctas", [])

        if not ctas:
            continue

        for cta_name in ctas:

            matches = list(
                BASE_CTA.rglob(cta_name)
            )

            if not matches:

                print(f"[!] CTA nao encontrado: {cta_name}")

                continue

            cta_path = matches[0]

            key = str(cta_path)

            if key in processed:
                continue

            try:

                process_cta(
                    cta_path,
                    schema
                )

                processed.append(key)

            except Exception as e:

                print(
                    f"[!] erro processando "
                    f"{cta_name}: {e}"
                )

    print("=" * 70)
    print("[+] IMPORTACAO FINALIZADA")
    print("=" * 70)

# =========================================================
# START
# =========================================================

if __name__ == "__main__":
    main()