#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path


BASE_PROJECT = Path("/srv/cobolRead")
MAP_FILE = BASE_PROJECT / "mapa_dll_cta.txt"
INVENTORY_FILE = BASE_PROJECT / "inventory.json"


def load_inventory_cta_names(inventory_path: Path = INVENTORY_FILE) -> set[str]:

    try:
        with open(inventory_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return set()

    names = set()

    for item in data.get("files", []):
        if str(item.get("ext", "")).upper() != ".CTA":
            continue
        name = str(item.get("name", "")).upper().strip()
        if name:
            names.add(name)

    return names


def load_dll_cta_index(map_path: Path = MAP_FILE) -> tuple[dict[str, set[str]], dict[str, set[str]]]:

    dll_to_ctas: dict[str, set[str]] = defaultdict(set)
    cta_to_dlls: dict[str, set[str]] = defaultdict(set)

    try:
        raw_lines = map_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return {}, {}

    for raw_line in raw_lines:
        line = raw_line.strip()

        if not line or ";" not in line:
            continue

        dll_raw, cta_raw = line.split(";", 1)

        dll_name = Path(dll_raw).stem.upper().strip()
        cta_name = Path(cta_raw).name.upper().strip()

        if not dll_name or not cta_name:
            continue

        dll_to_ctas[dll_name].add(cta_name)
        cta_to_dlls[cta_name].add(dll_name)

    return dict(dll_to_ctas), dict(cta_to_dlls)


def discover_mapped_ctas(
    dll_name: str,
    dll_to_ctas: dict[str, set[str]],
    cta_to_dlls: dict[str, set[str]],
    inventory_ctas: set[str] | None = None,
    max_dlls_per_cta: int = 1,
) -> list[str]:

    dll_base = Path(dll_name).stem.upper().strip()
    if not dll_base:
        return []

    refs = []

    for cta_name in sorted(dll_to_ctas.get(dll_base, set())):
        owners = cta_to_dlls.get(cta_name, set())

        if max_dlls_per_cta > 0 and len(owners) > max_dlls_per_cta:
            continue

        if inventory_ctas and cta_name not in inventory_ctas:
            continue

        refs.append(cta_name)

    return refs
