#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path

BASE_DIR = Path("/srv/cobolRead")
DB_PATH = BASE_DIR / "dados.db"
INVENTORY_PATH = BASE_DIR / "inventory.json"
ENTITIES_DIR = BASE_DIR / "entities"
PROFILES_DIR = BASE_DIR / "profiles"
SAMPLES_DIR = BASE_DIR / "temp" / "samples"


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


def record_size_candidates(file_size):

    preferred = [
        64,
        80,
        95,
        128,
        160,
        191,
        256,
        320,
        403,
        512,
        640,
        1024,
        1280,
        2048,
        2560,
        4096,
    ]

    candidates = [
        candidate for candidate in preferred
        if file_size > 0 and file_size % candidate == 0
    ]

    if candidates:
        return candidates

    return [
        candidate for candidate in preferred
        if 50 <= candidate <= max(file_size, 50)
    ]


def choose_record_size(header, file_size, override=0):

    if override:
        return override

    header_size = detect_record_size(header)

    if header_size != 403:
        return header_size

    candidates = record_size_candidates(file_size)

    if 512 in candidates:
        return 512

    if candidates:
        return candidates[0]

    return header_size


def clean_ascii(raw):

    out = []

    for byte in raw:
        if 32 <= byte <= 126:
            out.append(chr(byte))
        else:
            out.append(" ")

    return "".join(out).strip()


def tokenize(txt):

    tokens = []

    for match in re.finditer(r"\d{2}/\d{2}/\d{2}", txt):
        tokens.append({
            "start": match.start(),
            "end": match.end(),
            "value": match.group(),
            "type": "DATE",
        })

    for match in re.finditer(r"\d{2}\.\d{2}", txt):
        tokens.append({
            "start": match.start(),
            "end": match.end(),
            "value": match.group(),
            "type": "TIME",
        })

    for match in re.finditer(r"\b\d+\b", txt):
        if len(match.group()) < 3:
            continue
        tokens.append({
            "start": match.start(),
            "end": match.end(),
            "value": match.group(),
            "type": "INTEGER",
        })

    for match in re.finditer(r"[A-Z][A-Z\s\-.&]{4,}", txt):
        value = match.group().strip()
        if len(value) < 5:
            continue
        tokens.append({
            "start": match.start(),
            "end": match.end(),
            "value": value,
            "type": "TEXT",
        })

    return sorted(tokens, key=lambda item: item["start"])


def infer_type(values):

    if not values:
        return "UNKNOWN"

    if sum(1 for value in values if re.fullmatch(r"\d{2}/\d{2}/\d{2}", value)) > len(values) * 0.7:
        return "DATE"

    if sum(1 for value in values if re.fullmatch(r"\d{2}\.\d{2}", value)) > len(values) * 0.7:
        return "TIME"

    if sum(1 for value in values if re.fullmatch(r"\d+", value)) > len(values) * 0.8:
        return "INTEGER"

    return "TEXT"


def field_name_for(inferred, examples):

    if inferred == "DATE":
        return "DATA"

    if inferred == "TIME":
        return "HORA"

    if inferred == "INTEGER":
        average_size = statistics.mean(len(value) for value in examples)
        return "CODIGO" if average_size <= 4 else "NUMERO"

    sample = " ".join(examples).upper()

    if "VENDEDOR" in sample:
        return "VENDEDOR"

    if "RUA" in sample:
        return "ENDERECO"

    if "TRANSPORTE" in sample:
        return "TRANSPORTADORA"

    if "PEDIDO" in sample:
        return "PEDIDO_DESC"

    return "DESCRICAO"


def build_sample_profile(rows):

    offset_map = defaultdict(list)

    for text in rows:
        for token in tokenize(text):
            key = (token["start"], token["end"] - token["start"])
            offset_map[key].append({
                "value": token["value"],
                "type": token["type"],
            })

    profile = []

    for (offset, size), values in offset_map.items():
        raw_values = [item["value"] for item in values]
        stability = len(values) / len(rows) if rows else 0

        if stability < 0.10:
            continue

        examples = raw_values[:10]
        inferred = infer_type(raw_values)

        profile.append({
            "offset": offset,
            "size": size,
            "type": inferred,
            "field_name": field_name_for(inferred, examples),
            "stability": round(stability, 4),
            "examples": examples,
        })

    return sorted(profile, key=lambda item: item["offset"])


def write_sample_copybook(path, profile):

    lines = ["01 REGISTRO-AMOSTRA."]

    for index, field in enumerate(profile, start=1):
        field_name = f"{field['field_name']}_{index:02d}"
        size = field["size"]
        pic = f"PIC 9({size})." if field["type"] == "INTEGER" else f"PIC X({size})."
        lines.append(f"   05 {field_name:<25} {pic}")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def init_byte_stats(record_size):

    return [
        {
            "nonzero": 0,
            "counts": Counter(),
        }
        for _offset in range(record_size)
    ]


def update_byte_stats(stats, chunk):

    for offset, byte in enumerate(chunk):
        item = stats[offset]

        if byte:
            item["nonzero"] += 1

        item["counts"][byte] += 1


def build_byte_profile(stats, total_rows):

    profile = []

    if not stats or total_rows <= 0:
        return profile

    for offset, item in enumerate(stats):
        counts = item["counts"]

        if not counts:
            continue

        common_byte, common_count = counts.most_common(1)[0]

        profile.append({
            "offset": offset,
            "nonzero_ratio": round(item["nonzero"] / total_rows, 6),
            "unique_values": len(counts),
            "most_common_hex": f"{common_byte:02X}",
            "most_common_ratio": round(common_count / total_rows, 6),
        })

    return profile


def sample_cta(item, sample_records, record_size_override=0):

    nome = item["name"]
    path = Path(item["path"])
    tamanho = int(item.get("size", 0) or 0)

    try:
        exists = path.exists()
    except OSError:
        exists = False

    if not exists:
        return False, "arquivo ausente"

    rows = []
    hex_rows = []
    printable_bytes = 0
    total_bytes = 0
    byte_stats = []

    with open(path, "rb") as f:
        header = f.read(128)
        record_size = choose_record_size(header, tamanho, record_size_override)
        if record_size > tamanho and tamanho > 0:
            record_size = tamanho
        f.seek(0)
        byte_stats = init_byte_stats(record_size)

        for _index in range(sample_records):
            chunk = f.read(record_size)
            if not chunk:
                break

            update_byte_stats(byte_stats, chunk)
            printable_bytes += sum(1 for byte in chunk if 32 <= byte <= 126)
            total_bytes += len(chunk)
            rows.append(clean_ascii(chunk))

            if len(hex_rows) < 20:
                hex_rows.append(chunk[:160].hex().upper())

    profile = build_sample_profile(rows)
    byte_profile = build_byte_profile(byte_stats, len(rows))
    estimated_records = math_ceil(tamanho, record_size) if record_size else 0

    payload = {
        "name": nome,
        "path": item.get("path", ""),
        "file_size": tamanho,
        "sample_records": len(rows),
        "record_size": record_size,
        "record_size_candidates": record_size_candidates(tamanho),
        "estimated_records": estimated_records,
        "printable_ratio": round(printable_bytes / total_bytes, 6) if total_bytes else 0,
        "non_empty_rows": sum(1 for row in rows if row),
        "average_clean_length": round(statistics.mean(len(row) for row in rows), 2) if rows else 0,
        "examples": [row[:240] for row in rows[:20]],
        "hex_examples": hex_rows,
        "byte_profile_fields": len(byte_profile),
    }

    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    stem = path.stem

    sample_path = SAMPLES_DIR / f"{stem}.sample.json"
    profile_path = SAMPLES_DIR / f"{stem}.sample.profile.json"
    byte_profile_path = SAMPLES_DIR / f"{stem}.sample.byte_profile.json"
    copybook_path = SAMPLES_DIR / f"{stem}.sample.cpy"

    with open(sample_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=4, ensure_ascii=False)

    with open(profile_path, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=4, ensure_ascii=False)

    with open(byte_profile_path, "w", encoding="utf-8") as f:
        json.dump(byte_profile, f, indent=4, ensure_ascii=False)

    write_sample_copybook(copybook_path, profile)

    return True, (
        f"{len(rows)} amostras, record_size={record_size}, "
        f"printable_ratio={payload['printable_ratio']}, "
        f"profile_fields={len(profile)}, byte_fields={len(byte_profile)}"
    )


def math_ceil(value, divisor):

    if divisor <= 0:
        return 0

    return (value + divisor - 1) // divisor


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
        record_size = choose_record_size(header, tamanho)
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
    parser.add_argument(
        "--sample-only",
        action="store_true",
        help="Gera amostra em temp/samples sem gravar no SQLite.",
    )
    parser.add_argument(
        "--sample-records",
        type=int,
        default=5000,
        help="Quantidade maxima de registros para o modo --sample-only.",
    )
    parser.add_argument(
        "--record-size",
        type=int,
        default=0,
        help="Forca um tamanho de registro no modo --sample-only.",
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

        if args.sample_only:
            print()
            print("[+] gerando amostras seguras...")

            for item in available_targets:
                try:
                    ok, msg = sample_cta(
                        item,
                        max(args.sample_records, 1),
                        args.record_size,
                    )
                except OSError as exc:
                    ok, msg = False, f"falha de leitura: {exc}"
                except Exception as exc:
                    ok, msg = False, f"erro inesperado: {exc}"

                status = "OK" if ok else "SKIP"
                print(f"[{status}] {item['name']}: {msg}")

            print(f"[+] output: {SAMPLES_DIR}")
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
