#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path("/srv/cobolRead")
DB_PATH = BASE_DIR / "dados.db"
INVENTORY_PATH = BASE_DIR / "inventory.json"
ENTITIES_DIR = BASE_DIR / "entities"
PROFILES_DIR = BASE_DIR / "profiles"


def load_inventory_ctas():

    try:
        with open(INVENTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []

    files = {}
    for item in data.get("files", []):
        if item.get("ext", "").upper() != ".CTA":
            continue
        key = item["name"].upper()
        current = files.get(key)
        if current is None or int(item.get("size", 0) or 0) > int(current.get("size", 0) or 0):
            files[key] = item

    return sorted(
        files.values(),
        key=lambda item: (int(item.get("size", 0) or 0), item.get("name", "")),
        reverse=True,
    )


def get_connection():

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_tables(conn):

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS arquivos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT,
            caminho TEXT,
            tamanho INTEGER,
            record_size INTEGER,
            status TEXT,
            registros INTEGER DEFAULT 0
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS registros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            arquivo TEXT,
            numero INTEGER,
            offset INTEGER,
            ascii TEXT,
            hex TEXT
        )
        """
    )

    conn.commit()


def detect_record_size(header):

    candidates = [
        int.from_bytes(header[56:58], "big"),
        int.from_bytes(header[56:58], "little"),
        int.from_bytes(header[58:60], "big"),
        int.from_bytes(header[58:60], "little"),
    ]

    for candidate in candidates:
        if 50 <= candidate <= 4096:
            return candidate

    return 403


def clean_ascii(raw):

    out = []

    for byte in raw:
        if 32 <= byte <= 126:
            out.append(chr(byte))
        else:
            out.append(" ")

    return "".join(out).strip()


def load_loaded_names(conn):

    rows = conn.execute(
        "SELECT nome FROM arquivos"
    ).fetchall()

    return {row["nome"].upper() for row in rows}


def split_accessible_items(items):

    available = []
    unavailable = []

    for item in items:
        path = Path(item.get("path", ""))

        try:
            accessible = path.exists()
        except OSError:
            accessible = False

        if accessible:
            available.append(item)
        else:
            unavailable.append(item)

    return available, unavailable


def import_cta(conn, item):

    nome = item["name"]
    path = Path(item["path"])
    tamanho = int(item.get("size", 0) or 0)

    try:
        exists = path.exists()
    except OSError:
        exists = False

    if not exists:
        return False, "arquivo ausente"

    conn.execute("DELETE FROM registros WHERE arquivo = ?", (nome,))
    conn.execute("DELETE FROM arquivos WHERE nome = ?", (nome,))
    conn.commit()

    rows_preview = []

    with open(path, "rb") as f:
        header = f.read(128)
        record_size = detect_record_size(header)
        if record_size > tamanho and tamanho > 0:
            record_size = tamanho
        f.seek(0)

        total = 0
        offset = 0
        batch = []
        batch_size = 1000

        while True:
            chunk = f.read(record_size)
            if not chunk:
                break

            batch.append((
                nome,
                total,
                offset,
                clean_ascii(chunk),
                chunk.hex().upper(),
            ))

            if len(rows_preview) < 50:
                rows_preview.append(clean_ascii(chunk))

            total += 1
            offset += record_size

            if len(batch) >= batch_size:
                conn.executemany(
                    """
                    INSERT INTO registros (
                        arquivo,
                        numero,
                        offset,
                        ascii,
                        hex
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    batch,
                )
                conn.commit()
                batch.clear()

        if batch:
            conn.executemany(
                """
                INSERT INTO registros (
                    arquivo,
                    numero,
                    offset,
                    ascii,
                    hex
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                batch,
            )

    conn.execute(
        """
        INSERT INTO arquivos (
            nome,
            caminho,
            tamanho,
            record_size,
            status,
            registros
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            nome,
            item.get("path", ""),
            tamanho,
            record_size,
            "carregado",
            total,
        ),
    )

    conn.commit()

    stem = path.stem
    ENTITIES_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)

    entity_payload = {
        str(index): {
            "texto": value,
        }
        for index, value in enumerate(rows_preview)
        if value
    }

    with open(ENTITIES_DIR / f"{stem}.entities.json", "w", encoding="utf-8") as f:
        json.dump(entity_payload, f, indent=4, ensure_ascii=False)

    profile_payload = [
        {
            "offset": 0,
            "size": record_size,
            "type": "TEXT",
            "field_name": "TEXTO",
            "stability": 1.0,
            "examples": rows_preview[:10],
        }
    ]

    with open(PROFILES_DIR / f"{stem}.profile.json", "w", encoding="utf-8") as f:
        json.dump(profile_payload, f, indent=4, ensure_ascii=False)

    return True, f"{total} registros"


def main():

    parser = argparse.ArgumentParser(
        description="Backfill genérico de CTAs faltantes, em ordem de tamanho."
    )
    parser.add_argument(
        "--prefix",
        default="",
        help="Limita o processamento a um prefixo, ex: BEBF",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Mostra o plano sem gravar no banco.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limita a quantidade de CTAs processadas.",
    )
    parser.add_argument(
        "--max-size",
        type=int,
        default=0,
        help="Ignora CTAs acima desse tamanho em bytes.",
    )
    args = parser.parse_args()

    inventory = load_inventory_ctas()

    if args.prefix:
        prefix = args.prefix.upper().strip()
        inventory = [
            item for item in inventory
            if item["name"].upper().startswith(prefix)
        ]

    conn = get_connection()

    try:
        ensure_tables(conn)
        loaded = load_loaded_names(conn)

        targets = [
            item for item in inventory
            if int(item.get("size", 0) or 0) > 0 and item["name"].upper() not in loaded
        ]

        if args.max_size and args.max_size > 0:
            targets = [
                item for item in targets
                if int(item.get("size", 0) or 0) <= args.max_size
            ]

        targets.sort(
            key=lambda item: (int(item.get("size", 0) or 0), item["name"]),
            reverse=True,
        )

        if args.limit and args.limit > 0:
            targets = targets[:args.limit]

        available_targets, unavailable_targets = split_accessible_items(targets)

        print("=" * 70)
        print("[+] CTA faltantes por tamanho")
        print("=" * 70)
        print(f"[+] candidatos: {len(targets)}")
        print(f"[+] acessiveis agora: {len(available_targets)}")
        print(f"[+] indisponiveis agora: {len(unavailable_targets)}")

        for item in available_targets:
            print(f"[+] {item['name']:<16} {int(item.get('size', 0) or 0):>8}")

        if unavailable_targets:
            print()
            print("[!] fontes indisponiveis no momento:")
            for item in unavailable_targets[:20]:
                print(f"[!] {item['name']:<16} {item.get('path', '')}")
            if len(unavailable_targets) > 20:
                print(f"[!] ... e mais {len(unavailable_targets) - 20} item(ns)")

        if args.dry_run:
            return

        if not available_targets:
            print()
            print("[!] nenhum CTA acessivel para importar.")
            print("[!] verifique se a share usada no inventory.json esta montada.")
            return

        print()
        print("[+] importando...")

        for item in available_targets:
            try:
                ok, msg = import_cta(conn, item)
            except OSError as exc:
                ok, msg = False, f"falha de leitura: {exc}"
            except Exception as exc:
                ok, msg = False, f"erro inesperado: {exc}"

            status = "OK" if ok else "SKIP"
            print(f"[{status}] {item['name']}: {msg}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
