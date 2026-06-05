#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
COBOL DLL SCHEMA SCANNER
---------------------------------

Objetivo:
- varrer DLLs COBOL Micro Focus
- detectar runtime COBOL
- localizar _MF_WSBLOCK
- localizar Load32bitU
- localizar LoadString
- extrair offsets
- extrair tamanhos
- gerar schemas JSON

Saída:
schemas/*.json

Autor:
ChatGPT
"""

import re
import json
import subprocess
from pathlib import Path

from cta_map import (
    discover_mapped_ctas,
    load_dll_cta_index,
    load_inventory_cta_names,
)

# =========================================================
# CONFIG
# =========================================================

BASE_DLL = Path(
    "/home/renan/.gvfs/"
    "smb-share:server=192.168.200.121,share=d/INDPRG"
)

OUTPUT_DIR = Path("/srv/cobolRead/schemas")

OUTPUT_DIR.mkdir(
    parents=True,
    exist_ok=True
)
BASE_DATA = Path(
    "/home/renan/.gvfs/"
    "smb-share:server=192.168.200.121,share=d"
)

MAX_DLLS_PER_CTA = 1
DLL_TO_CTAS, CTA_TO_DLLS = load_dll_cta_index()
INVENTORY_CTA_NAMES = load_inventory_cta_names()
# =========================================================
# HELPERS
# =========================================================

def run_monodis(dll_path):

    try:

        result = subprocess.run(
            ["monodis", str(dll_path)],
            capture_output=True,
            text=True,
            timeout=60
        )

        return result.stdout

    except Exception as e:

        print(f"[!] monodis erro: {dll_path.name}: {e}")

        return ""


def score_dll(il):

    score = 0

    if "_MF_WSBLOCK" in il:
        score += 50

    if "Load32bitU" in il:
        score += 20

    if "LoadString" in il:
        score += 40

    if "FieldOffset" in il:
        score += 30

    if "BlockCopy" in il:
        score += 20

    if "Store32bitUU" in il:
        score += 10

    return score


# =========================================================
# CTA
# =========================================================
def discover_ctas_by_name(dll_name):

    dll_base = Path(
        dll_name
    ).stem.upper()

    refs = set()

    print(
        f"[+] procurando CTA para {dll_base}"
    )

    try:

        for cta in BASE_DATA.rglob("*.CTA"):

            try:

                cta_base = cta.stem.upper()

                if cta_base == dll_base:

                    refs.add(str(cta.name).upper())

            except Exception:
                pass

    except Exception as e:

        print(
            f"[!] erro buscando CTA: {e}"
        )

    refs.update(
        discover_mapped_ctas(
            dll_name,
            DLL_TO_CTAS,
            CTA_TO_DLLS,
            inventory_ctas=INVENTORY_CTA_NAMES,
            max_dlls_per_cta=MAX_DLLS_PER_CTA,
        )
    )

    refs = sorted(refs)

    print(
        f"[+] encontrados: {len(refs)}"
    )

    return refs
# =========================================================
# CAMPOS
# =========================================================

def extract_fields(il):

    fields = []

    patterns = [

        r'W\-([A-Z0-9\-_]+)',
        r'G\-([A-Z0-9\-_]+)',
        r'i\-([A-Z0-9\-_]+)',
    ]

    for p in patterns:

        found = re.findall(
            p,
            il,
            re.IGNORECASE
        )

        for item in found:

            item = item.strip()

            if len(item) < 2:
                continue

            if item not in fields:
                fields.append(item)

    return fields


# =========================================================
# OFFSETS
# =========================================================

def extract_offsets(il):

    lines = il.splitlines()

    results = []

    for idx, line in enumerate(lines):

        if "Load32bitU" not in line:
            continue

        try:

            prev1 = lines[idx - 1]
            prev2 = lines[idx - 2]

            size = None
            offset = None

            m1 = re.search(
                r'ldc\.i4(?:\.s)?\s+([0-9]+)',
                prev1
            )

            if m1:
                size = int(m1.group(1))

            m2 = re.search(
                r'ldc\.i4(?:\.s)?\s+([0-9]+)',
                prev2
            )

            if m2:
                offset = int(m2.group(1))

            if offset is None:
                continue

            if size is None:
                continue

            # filtra lixo absurdo
            if offset > 1000000:
                continue

            if size > 500:
                continue

            results.append({

                "offset": offset,
                "size": size,
                "tipo": "int"

            })

        except Exception:
            pass

    return results


# =========================================================
# LOAD STRING
# =========================================================

def extract_strings(il):

    lines = il.splitlines()

    results = []

    for idx, line in enumerate(lines):

        if "LoadString" not in line:
            continue

        try:

            prev1 = lines[idx - 1]
            prev2 = lines[idx - 2]

            size = None
            offset = None

            m1 = re.search(
                r'ldc\.i4(?:\.s)?\s+([0-9]+)',
                prev1
            )

            if m1:
                size = int(m1.group(1))

            m2 = re.search(
                r'ldc\.i4(?:\.s)?\s+([0-9]+)',
                prev2
            )

            if m2:
                offset = int(m2.group(1))

            if offset is None:
                continue

            if size is None:
                continue

            if offset > 1000000:
                continue

            if size > 1000:
                continue

            results.append({

                "offset": offset,
                "size": size,
                "tipo": "string"

            })

        except Exception:
            pass

    return results


# =========================================================
# SALVA JSON
# =========================================================

def save_schema(dll_name, schema):

    out = OUTPUT_DIR / f"{dll_name}.json"

    with open(out, "w", encoding="utf-8") as f:

        json.dump(
            schema,
            f,
            indent=4,
            ensure_ascii=False
        )

    print(f"[+] schema salvo: {out}")


# =========================================================
# MAIN
# =========================================================

def main():

    dlls = list(
        BASE_DLL.rglob("*.dll")
    )

    print("=" * 70)
    print(f"[+] DLLs encontradas: {len(dlls)}")
    print("=" * 70)

    for dll in dlls:

        print(f"[+] analisando: {dll.name}")

        il = run_monodis(dll)

        if not il:
            continue

        score = score_dll(il)

        if score < 50:
            continue

        print(f"[+] score: {score}")

        ctas = discover_ctas_by_name(dll.name)

        campos = extract_fields(il)

        ints = extract_offsets(il)

        strings = extract_strings(il)

        schema = {

            "dll": dll.name,

            "score": score,

            "ctas": ctas,

            "campos": campos[:100],

            "int_fields": ints,

            "string_fields": strings,

            "has_wsblock": "_MF_WSBLOCK" in il,

            "has_load32": "Load32bitU" in il,

            "has_loadstring": "LoadString" in il,

            "has_blockcopy": "BlockCopy" in il,
        }

        save_schema(
            dll.stem,
            schema
        )

    print("=" * 70)
    print("[+] FINALIZADO")
    print("=" * 70)


# =========================================================
# START
# =========================================================

if __name__ == "__main__":
    main()
