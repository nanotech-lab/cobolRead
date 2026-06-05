#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cta_map import discover_mapped_ctas, load_dll_cta_index, load_inventory_cta_names


BASE_DIR = Path("/srv/cobolRead")
SCHEMA_DIR = BASE_DIR / "schemas"


def load_schema(path: Path):

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None

    if not isinstance(data, dict):
        return None

    return data


def save_schema(path: Path, data: dict) -> None:

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
        f.write("\n")


def main():

    parser = argparse.ArgumentParser(
        description="Enriquece schemas com CTAs vindos do mapa DLL/CTA."
    )
    parser.add_argument(
        "--max-dlls-per-cta",
        type=int,
        default=1,
        help="Aceita apenas CTAs com ate esse numero de DLLs mapeadas. Use 0 para liberar tudo.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Mostra o que seria alterado sem gravar.",
    )
    args = parser.parse_args()

    dll_to_ctas, cta_to_dlls = load_dll_cta_index()
    inventory_ctas = load_inventory_cta_names()

    updated = 0
    added_total = 0

    for schema_path in sorted(SCHEMA_DIR.glob("*.json")):
        schema = load_schema(schema_path)
        if not schema:
            continue

        dll_name = str(schema.get("dll") or schema_path.stem).strip()
        existing = {
            str(cta).upper().strip()
            for cta in schema.get("ctas", [])
            if str(cta).strip()
        }

        mapped = discover_mapped_ctas(
            dll_name,
            dll_to_ctas,
            cta_to_dlls,
            inventory_ctas=inventory_ctas,
            max_dlls_per_cta=args.max_dlls_per_cta,
        )

        new_ctas = [cta for cta in mapped if cta not in existing]
        if not new_ctas:
            continue

        merged = sorted(existing | set(new_ctas))

        print(f"[+] {schema_path.name}: +{len(new_ctas)} CTA(s)")
        for cta in new_ctas:
            print(f"    - {cta}")

        updated += 1
        added_total += len(new_ctas)

        if args.dry_run:
            continue

        schema["ctas"] = merged
        save_schema(schema_path, schema)

    print("=" * 70)
    print(f"[+] schemas atualizados: {updated}")
    print(f"[+] CTAs adicionados: {added_total}")
    print("=" * 70)


if __name__ == "__main__":
    main()
