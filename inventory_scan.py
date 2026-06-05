#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
from pathlib import Path
from collections import defaultdict

ROOT = "/home/renan/.gvfs/smb-share:server=192.168.200.121,share=d"

OUT_JSON = "inventory.json"

EXTS = {
    ".CTA",
    ".IDX",
    ".DLL",
    ".EXE",
    ".FDB",
    ".GDB",
    ".INI",
    ".CFG"
}


def human(size):

    units = ["B", "KB", "MB", "GB", "TB"]

    n = float(size)

    for u in units:

        if n < 1024:
            return f"{n:.1f} {u}"

        n /= 1024

    return f"{n:.1f} PB"


def scan():

    files = []
    groups = defaultdict(dict)

    total = 0

    print("=" * 70)
    print("[+] SCANNING")
    print(ROOT)
    print("=" * 70)

    for root, dirs, filenames in os.walk(ROOT):

        for name in filenames:

            ext = Path(name).suffix.upper()

            if ext not in EXTS:
                continue

            path = os.path.join(root, name)

            try:

                st = os.stat(path)

            except Exception:
                continue

            size = st.st_size

            total += 1

            item = {
                "name": name,
                "path": path,
                "ext": ext,
                "size": size
            }

            files.append(item)

            base = Path(name).stem.upper()

            groups[base][ext] = {
                "path": path,
                "size": size
            }

            if total % 1000 == 0:
                print(f"[+] {total} arquivos")

    print()
    print(f"[+] TOTAL: {total}")
    print()

    return files, groups


def ranking(files):

    print("=" * 70)
    print("TOP 50 MAIORES ARQUIVOS")
    print("=" * 70)

    top = sorted(
        files,
        key=lambda x: x["size"],
        reverse=True
    )[:50]

    for i, item in enumerate(top, start=1):

        print(
            f"{i:02d} "
            f"{human(item['size']):>10} "
            f"{item['name']}"
        )

    return top


def rank_cta(files):

    ctas = [
        f for f in files
        if f["ext"] == ".CTA"
    ]

    top = sorted(
        ctas,
        key=lambda x: x["size"],
        reverse=True
    )

    print()
    print("=" * 70)
    print("TOP 30 CTA")
    print("=" * 70)

    for i, item in enumerate(top[:30], start=1):

        print(
            f"{i:02d} "
            f"{human(item['size']):>10} "
            f"{item['name']}"
        )

    return top


def rank_idx(files):

    idxs = [
        f for f in files
        if f["ext"] == ".IDX"
    ]

    top = sorted(
        idxs,
        key=lambda x: x["size"],
        reverse=True
    )

    print()
    print("=" * 70)
    print("TOP 30 IDX")
    print("=" * 70)

    for i, item in enumerate(top[:30], start=1):

        print(
            f"{i:02d} "
            f"{human(item['size']):>10} "
            f"{item['name']}"
        )

    return top


def correlation(groups):

    print()
    print("=" * 70)
    print("CTA / IDX / DLL")
    print("=" * 70)

    out = []

    for base in sorted(groups.keys()):

        g = groups[base]

        if ".CTA" not in g:
            continue

        item = {
            "base": base,
            "cta": g.get(".CTA"),
            "idx": g.get(".IDX"),
            "dll": g.get(".DLL")
        }

        out.append(item)

        cta = "Y" if item["cta"] else "-"
        idx = "Y" if item["idx"] else "-"
        dll = "Y" if item["dll"] else "-"

        print(
            f"{base:20} "
            f"CTA:{cta} "
            f"IDX:{idx} "
            f"DLL:{dll}"
        )

    return out


def save(files, groups):

    data = {
        "files": files,
        "groups": {}
    }

    for k, v in groups.items():

        data["groups"][k] = v

    with open(
        OUT_JSON,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            data,
            f,
            indent=4,
            ensure_ascii=False
        )

    print()
    print(f"[+] JSON: {OUT_JSON}")


def main():

    files, groups = scan()

    ranking(files)

    rank_cta(files)

    rank_idx(files)

    correlation(groups)

    save(files, groups)

    print()
    print("=" * 70)
    print("FINALIZADO")
    print("=" * 70)


if __name__ == "__main__":
    main()