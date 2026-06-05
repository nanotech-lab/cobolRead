#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

BASE_DIR = Path("/srv/cobolRead")
INVENTORY_PATH = BASE_DIR / "inventory.json"
OUTPUT_DIR = BASE_DIR / "temp" / "indn00"

DEFAULT_NAME = "INDN00.CTA"
DEFAULT_RECORD_SIZE = 512

PRINTABLE = set(range(32, 127)) | {9, 10, 13}

FIELD_PATTERNS = {
    "nfe_id": re.compile(r'<infNFe[^>]*\bId="NFe([^"]+)"', re.I),
    "ch_nfe": re.compile(r"<chNFe>([^<]+)</chNFe>", re.I),
    "natureza": re.compile(r"<natOp>([^<]+)</natOp>", re.I),
    "numero_nf": re.compile(r"<nNF>([^<]+)</nNF>", re.I),
    "serie": re.compile(r"<serie>([^<]+)</serie>", re.I),
    "emissao": re.compile(r"<dhEmi>([^<]+)</dhEmi>|<dEmi>([^<]+)</dEmi>", re.I),
    "emit_cnpj": re.compile(r"<emit>.*?<CNPJ>([^<]+)</CNPJ>", re.I | re.S),
    "emit_nome": re.compile(r"<emit>.*?<xNome>([^<]+)</xNome>", re.I | re.S),
    "dest_cnpj": re.compile(r"<dest>.*?<CNPJ>([^<]+)</CNPJ>", re.I | re.S),
    "dest_nome": re.compile(r"<dest>.*?<xNome>([^<]+)</xNome>", re.I | re.S),
    "valor_nf": re.compile(r"<vNF>([^<]+)</vNF>", re.I),
}

NFE_DOC_RE = re.compile(r"<NFe\b.*?</NFe>", re.I | re.S)

PRODUCT_RE = re.compile(
    r'<det[^>]*\bnItem="([^"]+)".*?'
    r"<cProd>([^<]*)</cProd>.*?"
    r"<xProd>([^<]*)</xProd>.*?"
    r"<NCM>([^<]*)</NCM>.*?"
    r"<vProd>([^<]*)</vProd>",
    re.I | re.S,
)


def load_inventory_item(name: str):

    with open(INVENTORY_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    name_upper = name.upper()
    matches = [
        item for item in data.get("files", [])
        if item.get("name", "").upper() == name_upper
    ]

    if not matches:
        raise RuntimeError(f"{name} nao encontrado em {INVENTORY_PATH}")

    return max(matches, key=lambda item: int(item.get("size", 0) or 0))


def clean_text(raw: bytes) -> str:

    text = raw.replace(b"\x00", b" ").decode("latin-1", errors="replace")
    text = "".join(
        char if char == "\n" or char == "\t" or ord(char) >= 32 else " "
        for char in text
    )
    text = re.sub(r"[ \t]+", " ", text)

    return text.strip()


def classify_block(chunk: bytes) -> tuple[str, dict]:

    size = len(chunk)

    if size == 0:
        return "empty", {
            "printable_ratio": 0,
            "nonzero_ratio": 0,
        }

    nonzero = sum(1 for byte in chunk if byte)
    printable = sum(1 for byte in chunk if byte in PRINTABLE)
    printable_ratio = printable / size
    nonzero_ratio = nonzero / size
    xmlish = b"<" in chunk and (b">" in chunk or b"</" in chunk)

    if nonzero == 0:
        label = "zero"
    elif printable_ratio >= 0.75:
        label = "xml_text" if xmlish else "text"
    elif xmlish and printable_ratio >= 0.20:
        label = "sparse_xml"
    else:
        label = "binary"

    return label, {
        "printable_ratio": printable_ratio,
        "nonzero_ratio": nonzero_ratio,
    }


def window_starts(total_records: int, windows: int, records_per_window: int):

    if total_records <= 0:
        return []

    if total_records <= records_per_window:
        return [0]

    if windows <= 1:
        return [0]

    max_start = total_records - records_per_window
    starts = []

    for index in range(windows):
        start = round(index * max_start / (windows - 1))
        starts.append(start)

    return sorted(set(starts))


def extract_xml_fields(text: str):

    fields = {}

    for name, pattern in FIELD_PATTERNS.items():
        match = pattern.search(text)
        if not match:
            continue

        values = [value for value in match.groups() if value]
        if values:
            value = values[0].strip()

            if name in {"nfe_id", "ch_nfe"}:
                digits = re.sub(r"\D", "", value)
                if len(digits) != 44:
                    continue
                value = digits

            fields[name] = value

    products = []

    for match in PRODUCT_RE.finditer(text):
        products.append({
            "n_item": match.group(1).strip(),
            "c_prod": match.group(2).strip(),
            "x_prod": match.group(3).strip(),
            "ncm": match.group(4).strip(),
            "v_prod": match.group(5).strip(),
        })

    return fields, products


def extract_nfe_documents(text: str, start_record: int, max_docs: int):

    docs = []

    for match in NFE_DOC_RE.finditer(text):
        if len(docs) >= max_docs:
            break

        doc_text = match.group()
        fields, products = extract_xml_fields(doc_text)

        if not fields and not products:
            continue

        docs.append({
            "start_record": start_record,
            "chars": len(doc_text),
            "fields": fields,
            "products": products[:30],
        })

    return docs


def add_text_sample(
    samples,
    nfe_samples,
    raw: bytes,
    start_record: int,
    max_samples: int,
    max_nfe_samples: int,
    record_size: int,
):

    if len(samples) >= max_samples:
        return

    text = clean_text(raw)

    if not text:
        return

    fields, products = extract_xml_fields(text)
    docs = extract_nfe_documents(
        text,
        start_record,
        max(0, max_nfe_samples - len(nfe_samples)),
    )
    nfe_samples.extend(docs)

    samples.append({
        "start_record": start_record,
        "blocks": math.ceil(len(raw) / record_size),
        "chars": len(text),
        "fields": fields,
        "products": products[:10],
        "nfe_docs": len(docs),
        "preview": text[:1200],
    })


def parse_indn00(
    name: str,
    record_size: int,
    windows: int,
    records_per_window: int,
    max_text_samples: int,
):

    item = load_inventory_item(name)
    path = Path(item["path"])

    if not path.exists():
        raise RuntimeError(f"arquivo nao acessivel: {path}")

    file_size = path.stat().st_size
    total_records = file_size // record_size
    remainder = file_size % record_size
    starts = window_starts(total_records, windows, records_per_window)

    class_counts = Counter()
    xml_field_counts = Counter()
    product_count = 0
    sampled_records = 0
    printable_sum = 0.0
    nonzero_sum = 0.0
    text_samples = []
    nfe_samples = []
    text_run_lengths = []

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    with path.open("rb") as f:
        for window_index, start_record in enumerate(starts):
            f.seek(start_record * record_size)
            raw_window = f.read(records_per_window * record_size)
            blocks = [
                raw_window[offset: offset + record_size]
                for offset in range(0, len(raw_window), record_size)
            ]

            current_run = bytearray()
            current_run_start = None

            for block_index, chunk in enumerate(blocks):
                if not chunk:
                    continue

                label, stats = classify_block(chunk)
                record_number = start_record + block_index

                class_counts[label] += 1
                sampled_records += 1
                printable_sum += stats["printable_ratio"]
                nonzero_sum += stats["nonzero_ratio"]

                if label in {"text", "xml_text", "sparse_xml"}:
                    if current_run_start is None:
                        current_run_start = record_number
                    current_run.extend(chunk)
                    continue

                if current_run:
                    text_run_lengths.append(len(current_run) // record_size)
                    add_text_sample(
                        text_samples,
                        nfe_samples,
                        bytes(current_run),
                        current_run_start,
                        max_text_samples,
                        max_text_samples,
                        record_size,
                    )
                    current_run = bytearray()
                    current_run_start = None

            if current_run:
                text_run_lengths.append(len(current_run) // record_size)
                add_text_sample(
                    text_samples,
                    nfe_samples,
                    bytes(current_run),
                    current_run_start,
                    max_text_samples,
                    max_text_samples,
                    record_size,
                )

            print(
                f"[+] window {window_index + 1:>3}/{len(starts):<3} "
                f"start_record={start_record}"
            )

    for sample in text_samples:
        for key in sample["fields"]:
            xml_field_counts[key] += 1
        product_count += len(sample["products"])

    nfe_product_count = sum(
        len(sample["products"])
        for sample in nfe_samples
    )

    avg_printable = printable_sum / sampled_records if sampled_records else 0
    avg_nonzero = nonzero_sum / sampled_records if sampled_records else 0

    report = {
        "name": item["name"],
        "path": str(path),
        "file_size": file_size,
        "record_size": record_size,
        "total_records": total_records,
        "remainder": remainder,
        "sample_windows": len(starts),
        "records_per_window": records_per_window,
        "sampled_records": sampled_records,
        "class_counts": dict(class_counts),
        "average_printable_ratio": round(avg_printable, 6),
        "average_nonzero_ratio": round(avg_nonzero, 6),
        "text_run_count": len(text_run_lengths),
        "text_run_max_blocks": max(text_run_lengths) if text_run_lengths else 0,
        "text_run_average_blocks": round(
            sum(text_run_lengths) / len(text_run_lengths),
            2,
        ) if text_run_lengths else 0,
        "xml_field_counts": dict(xml_field_counts),
        "product_samples": product_count,
        "nfe_sample_count": len(nfe_samples),
        "nfe_product_samples": nfe_product_count,
        "outputs": {
            "report": str(OUTPUT_DIR / "INDN00.binary_report.json"),
            "text_samples": str(OUTPUT_DIR / "INDN00.text_samples.json"),
            "nfe_samples": str(OUTPUT_DIR / "INDN00.nfe_samples.json"),
        },
    }

    with open(OUTPUT_DIR / "INDN00.binary_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=4, ensure_ascii=False)

    with open(OUTPUT_DIR / "INDN00.text_samples.json", "w", encoding="utf-8") as f:
        json.dump(text_samples, f, indent=4, ensure_ascii=False)

    with open(OUTPUT_DIR / "INDN00.nfe_samples.json", "w", encoding="utf-8") as f:
        json.dump(nfe_samples, f, indent=4, ensure_ascii=False)

    return report


def main():

    parser = argparse.ArgumentParser(
        description="Profiler binario/textual seguro para INDN00.CTA."
    )
    parser.add_argument("--name", default=DEFAULT_NAME)
    parser.add_argument("--record-size", type=int, default=DEFAULT_RECORD_SIZE)
    parser.add_argument("--windows", type=int, default=96)
    parser.add_argument("--records-per-window", type=int, default=64)
    parser.add_argument("--max-text-samples", type=int, default=40)
    args = parser.parse_args()

    report = parse_indn00(
        name=args.name,
        record_size=args.record_size,
        windows=max(args.windows, 1),
        records_per_window=max(args.records_per_window, 1),
        max_text_samples=max(args.max_text_samples, 0),
    )

    print("=" * 70)
    print("[+] INDN00 PROFILER FINALIZADO")
    print(f"[+] sampled_records: {report['sampled_records']}")
    print(f"[+] class_counts: {report['class_counts']}")
    print(f"[+] average_printable_ratio: {report['average_printable_ratio']}")
    print(f"[+] text_run_count: {report['text_run_count']}")
    print(f"[+] xml_field_counts: {report['xml_field_counts']}")
    print(f"[+] output: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
