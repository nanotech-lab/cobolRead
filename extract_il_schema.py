#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import re
import json
import subprocess

from pathlib import Path

# =====================================================
# CONFIG
# =====================================================

DLL_DIR = Path(
    "/home/renan/.gvfs/"
    "smb-share:server=192.168.200.121,share=d/INDPRG"
)

OUTPUT_DIR = Path(
    "/srv/cobolRead/schemas"
)

OUTPUT_DIR.mkdir(
    parents=True,
    exist_ok=True
)

# =====================================================
# REGEX
# =====================================================

LOAD32_RE = re.compile(

    r"ldc\.i4\s+(\d+).*?"
    r"ldc\.i4(?:\.s)?\s+([0-9xa-fA-F]+).*?"
    r"Load32bitU",

    re.DOTALL
)

CPBLK_RE = re.compile(

    r"ldc\.i4\s+(\d+).*?"
    r"ldelema unsigned int8.*?"
    r"ldsfld unsigned int8\[\].*?"
    r"ldc\.i4\s+(\d+).*?"
    r"ldelema unsigned int8.*?"
    r"ldc\.i4(?:\.s)?\s+([0-9xa-fA-F]+).*?"
    r"cpblk",

    re.DOTALL
)

BYTE_RE = re.compile(

    r"ldc\.i4\s+(\d+).*?"
    r"ldelem\.u1",

    re.DOTALL
)

# =====================================================
# HELPERS
# =====================================================

def parse_number(v):

    v = v.strip()

    if v.startswith("0x"):

        return int(v, 16)

    return int(v)


# =====================================================
# PARSE IL
# =====================================================

def parse_il(content):

    result = []

    # =================================================
    # INTEGER
    # =================================================

    for m in LOAD32_RE.finditer(content):

        try:

            offset = parse_number(
                m.group(1)
            )

            size = parse_number(
                m.group(2)
            )

            result.append({

                "offset": offset,

                "size": size,

                "type": "INTEGER"
            })

        except Exception:
            pass

    # =================================================
    # BYTE
    # =================================================

    for m in BYTE_RE.finditer(content):

        try:

            offset = parse_number(
                m.group(1)
            )

            result.append({

                "offset": offset,

                "size": 1,

                "type": "BYTE"
            })

        except Exception:
            pass

    # =================================================
    # TEXT
    # =================================================

    for m in CPBLK_RE.finditer(content):

        try:

            offset = parse_number(
                m.group(1)
            )

            size = parse_number(
                m.group(3)
            )

            result.append({

                "offset": offset,

                "size": size,

                "type": "TEXT"
            })

        except Exception:
            pass

    # =================================================
    # SORT
    # =================================================

    result = sorted(
        result,
        key=lambda x: x["offset"]
    )

    # =================================================
    # REMOVE DUPLICADOS
    # =================================================

    cleaned = []

    used = set()

    for r in result:

        key = (
            r["offset"],
            r["size"],
            r["type"]
        )

        if key in used:
            continue

        used.add(key)

        cleaned.append(r)

    return cleaned

# =====================================================
# PROCESS DLL
# =====================================================

def process_dll(dll_path):

    print("=" * 60)
    print(f"[+] PROCESSANDO {dll_path.name}")

    try:

        proc = subprocess.run(

            [
                "monodis",
                str(dll_path)
            ],

            capture_output=True,
            text=True,
            timeout=300
        )

        il = proc.stdout

        if not il.strip():

            print("[!] IL vazio")

            return

        schema = parse_il(il)

        output_file = OUTPUT_DIR / (
            dll_path.stem + ".json"
        )

        with open(
            output_file,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(

                schema,

                f,

                indent=4,

                ensure_ascii=False
            )

        print(
            f"[+] SCHEMA: "
            f"{output_file}"
        )

        print(
            f"[+] CAMPOS: "
            f"{len(schema)}"
        )

    except subprocess.TimeoutExpired:

        print(
            "[!] TIMEOUT"
        )

    except Exception as e:

        print(
            f"[!] ERRO: {e}"
        )

# =====================================================
# MAIN
# =====================================================

def main():

    dlls = list(
        DLL_DIR.rglob("IND*.dll")
    )

    print(
        f"[+] DLLS: {len(dlls)}"
    )

    for dll in dlls:

        process_dll(dll)

# =====================================================
# START
# =====================================================

if __name__ == "__main__":

    main()