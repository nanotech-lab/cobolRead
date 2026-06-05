#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path("/srv/cobolRead")
INVENTORY_PATH = BASE_DIR / "inventory.json"
DB_PATH = BASE_DIR / "dados.db"

DEFAULT_NAME = "INDN00.CTA"
DEFAULT_RECORD_SIZE = 512
DEFAULT_CHUNK_MB = 16
DEFAULT_TAIL_MB = 8
DEFAULT_MAX_DOCS = 200

NFE_CLOSE = "</nfe>"
DET_RE = re.compile(r"<det\b([^>]*)>(.*?)</det>", re.I | re.S)
INF_NFE_ID_RE = re.compile(r'<infNFe[^>]*\bId\s*=\s*"NFe([^"]+)"', re.I)
NITEM_RE = re.compile(r'\bnItem\s*=\s*"([^"]+)"', re.I)


@dataclass
class ImportStats:
    bytes_read: int = 0
    docs_seen: int = 0
    docs_with_key: int = 0
    docs_skipped: int = 0
    headers_inserted: int = 0
    headers_duplicated: int = 0
    items_inserted: int = 0
    items_duplicated: int = 0


def load_inventory_item(name: str, inventory_path: Path) -> dict:
    with inventory_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    name_upper = name.upper()
    matches = [
        item for item in data.get("files", [])
        if item.get("name", "").upper() == name_upper
    ]

    if not matches:
        raise RuntimeError(f"{name} nao encontrado em {inventory_path}")

    return max(matches, key=lambda item: int(item.get("size", 0) or 0))


def clean_chunk(raw: bytes) -> str:
    text = raw.replace(b"\x00", b" ").decode("latin-1", errors="replace")

    return "".join(
        char if char in "\n\r\t" or ord(char) >= 32 else " "
        for char in text
    )


def clean_value(value: str | None) -> str | None:
    if value is None:
        return None

    value = re.sub(r"\s+", " ", value).strip()

    if not value:
        return None

    return html.unescape(value)


def only_digits(value: str | None) -> str | None:
    if not value:
        return None

    digits = re.sub(r"\D", "", value)

    return digits or None


def tag_value(text: str, tag: str) -> str | None:
    match = re.search(
        rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>",
        text,
        re.I | re.S,
    )

    if not match:
        return None

    return clean_value(match.group(1))


def section_value(text: str, section: str, tag: str) -> str | None:
    match = re.search(
        rf"<{re.escape(section)}\b[^>]*>(.*?)</{re.escape(section)}>",
        text,
        re.I | re.S,
    )

    if not match:
        return None

    return tag_value(match.group(1), tag)


def section_document_value(text: str, section: str) -> str | None:
    section_text = re.search(
        rf"<{re.escape(section)}\b[^>]*>(.*?)</{re.escape(section)}>",
        text,
        re.I | re.S,
    )

    if not section_text:
        return None

    body = section_text.group(1)

    return only_digits(tag_value(body, "CNPJ")) or only_digits(tag_value(body, "CPF"))


def normalize_chave(text: str) -> str | None:
    match = INF_NFE_ID_RE.search(text)

    if match:
        digits = only_digits(match.group(1))
        if digits and len(digits) == 44:
            return digits

    digits = only_digits(tag_value(text, "chNFe"))

    if digits and len(digits) == 44:
        return digits

    return None


def to_int(value: str | None) -> int | None:
    if value is None:
        return None

    value = value.strip()

    if not value.isdigit():
        return None

    return int(value)


def extract_header(doc_text: str, start_offset: int, record_size: int) -> dict | None:
    chave = normalize_chave(doc_text)

    if not chave:
        return None

    return {
        "chave": chave,
        "numero_nf": tag_value(doc_text, "nNF"),
        "serie": tag_value(doc_text, "serie"),
        "emissao": tag_value(doc_text, "dhEmi") or tag_value(doc_text, "dEmi"),
        "natureza": tag_value(doc_text, "natOp"),
        "emit_cnpj": section_document_value(doc_text, "emit"),
        "emit_nome": section_value(doc_text, "emit", "xNome"),
        "dest_cnpj": section_document_value(doc_text, "dest"),
        "dest_nome": section_value(doc_text, "dest", "xNome"),
        "valor_nf": tag_value(doc_text, "vNF"),
        "start_offset": start_offset,
        "start_record": start_offset // record_size,
        "xml_chars": len(doc_text),
    }


def extract_items(doc_text: str) -> list[dict]:
    items = []

    for attrs, body in DET_RE.findall(doc_text):
        item_match = NITEM_RE.search(attrs)
        product_body = re.search(r"<prod\b[^>]*>(.*?)</prod>", body, re.I | re.S)

        if not product_body:
            continue

        product_text = product_body.group(1)

        items.append({
            "n_item": to_int(item_match.group(1)) if item_match else None,
            "c_prod": tag_value(product_text, "cProd"),
            "x_prod": tag_value(product_text, "xProd"),
            "ncm": tag_value(product_text, "NCM"),
            "cfop": tag_value(product_text, "CFOP"),
            "q_com": tag_value(product_text, "qCom"),
            "u_com": tag_value(product_text, "uCom"),
            "v_un_com": tag_value(product_text, "vUnCom"),
            "v_prod": tag_value(product_text, "vProd"),
        })

    return items


def create_tables(conn: sqlite3.Connection, reset: bool) -> None:
    if reset:
        conn.execute("DROP TABLE IF EXISTS nfe_items")
        conn.execute("DROP TABLE IF EXISTS nfe_headers")

    conn.execute("""
    CREATE TABLE IF NOT EXISTS nfe_headers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chave TEXT NOT NULL UNIQUE,
        numero_nf TEXT,
        serie TEXT,
        emissao TEXT,
        natureza TEXT,
        emit_cnpj TEXT,
        emit_nome TEXT,
        dest_cnpj TEXT,
        dest_nome TEXT,
        valor_nf TEXT,
        start_offset INTEGER,
        start_record INTEGER,
        xml_chars INTEGER,
        source_file TEXT,
        imported_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS nfe_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chave TEXT NOT NULL,
        n_item INTEGER,
        c_prod TEXT,
        x_prod TEXT,
        ncm TEXT,
        cfop TEXT,
        q_com TEXT,
        u_com TEXT,
        v_un_com TEXT,
        v_prod TEXT,
        source_file TEXT,
        imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(chave, n_item)
    )
    """)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_nfe_headers_numero ON nfe_headers(numero_nf)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_nfe_headers_emit ON nfe_headers(emit_cnpj)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_nfe_headers_dest ON nfe_headers(dest_cnpj)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_nfe_items_chave ON nfe_items(chave)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_nfe_items_produto ON nfe_items(c_prod)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_nfe_items_ncm ON nfe_items(ncm)"
    )
    conn.commit()


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()

    return row is not None


def resolve_resume_offset(
    db_path: Path,
    source_file: str,
    overlap_bytes: int,
    record_size: int,
) -> int:
    if not db_path.exists():
        return 0

    conn = sqlite3.connect(db_path)

    try:
        if not table_exists(conn, "nfe_headers"):
            return 0

        row = conn.execute(
            """
            SELECT MAX(start_offset)
            FROM nfe_headers
            WHERE source_file = ?
            """,
            (source_file,),
        ).fetchone()
    finally:
        conn.close()

    if not row or row[0] is None:
        return 0

    start_offset = max(0, int(row[0]) - overlap_bytes)

    if record_size > 0:
        start_offset = (start_offset // record_size) * record_size

    return start_offset


def insert_document(
    conn: sqlite3.Connection,
    header: dict,
    items: list[dict],
    source_file: str,
    stats: ImportStats,
) -> None:
    cursor = conn.execute("""
    INSERT OR IGNORE INTO nfe_headers (
        chave,
        numero_nf,
        serie,
        emissao,
        natureza,
        emit_cnpj,
        emit_nome,
        dest_cnpj,
        dest_nome,
        valor_nf,
        start_offset,
        start_record,
        xml_chars,
        source_file
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        header["chave"],
        header["numero_nf"],
        header["serie"],
        header["emissao"],
        header["natureza"],
        header["emit_cnpj"],
        header["emit_nome"],
        header["dest_cnpj"],
        header["dest_nome"],
        header["valor_nf"],
        header["start_offset"],
        header["start_record"],
        header["xml_chars"],
        source_file,
    ))

    if cursor.rowcount:
        stats.headers_inserted += 1
    else:
        stats.headers_duplicated += 1

    for item in items:
        cursor = conn.execute("""
        INSERT OR IGNORE INTO nfe_items (
            chave,
            n_item,
            c_prod,
            x_prod,
            ncm,
            cfop,
            q_com,
            u_com,
            v_un_com,
            v_prod,
            source_file
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            header["chave"],
            item["n_item"],
            item["c_prod"],
            item["x_prod"],
            item["ncm"],
            item["cfop"],
            item["q_com"],
            item["u_com"],
            item["v_un_com"],
            item["v_prod"],
            source_file,
        ))

        if cursor.rowcount:
            stats.items_inserted += 1
        else:
            stats.items_duplicated += 1


def trim_buffer(buffer: str, buffer_offset: int, tail_limit: int) -> tuple[str, int]:
    lower_buffer = buffer.lower()
    start = lower_buffer.rfind("<nfe")

    if start >= 0:
        if start == 0:
            return buffer, buffer_offset

        return buffer[start:], buffer_offset + start

    if len(buffer) <= tail_limit:
        return buffer, buffer_offset

    drop = len(buffer) - tail_limit

    return buffer[drop:], buffer_offset + drop


def iter_nfe_documents(
    source_path: Path,
    chunk_size: int,
    tail_limit: int,
    max_docs: int,
    max_bytes: int,
    start_offset: int,
    stats: ImportStats,
):
    buffer = ""
    buffer_offset = start_offset

    with source_path.open("rb") as f:
        if start_offset:
            f.seek(start_offset)

        while True:
            if max_bytes and stats.bytes_read >= max_bytes:
                break

            read_size = chunk_size

            if max_bytes:
                read_size = min(read_size, max_bytes - stats.bytes_read)

            raw = f.read(read_size)

            if not raw:
                break

            stats.bytes_read += len(raw)
            buffer += clean_chunk(raw)

            while True:
                lower_buffer = buffer.lower()
                start = lower_buffer.find("<nfe")

                if start < 0:
                    buffer, buffer_offset = trim_buffer(
                        buffer,
                        buffer_offset,
                        tail_limit,
                    )
                    break

                end = lower_buffer.find(NFE_CLOSE, start)

                if end < 0:
                    if start > 0:
                        buffer = buffer[start:]
                        buffer_offset += start
                    break

                end += len(NFE_CLOSE)
                doc_text = buffer[start:end]
                start_offset = buffer_offset + start

                stats.docs_seen += 1
                yield start_offset, doc_text

                buffer_offset += end
                buffer = buffer[end:]

                if max_docs and stats.docs_seen >= max_docs:
                    return


def import_nfes(
    source_path: Path,
    db_path: Path,
    record_size: int,
    chunk_size: int,
    tail_limit: int,
    max_docs: int,
    max_bytes: int,
    start_offset: int,
    commit_every: int,
    reset: bool,
    dry_run: bool,
) -> ImportStats:
    stats = ImportStats()
    conn = None

    if not dry_run:
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA busy_timeout = 5000")
        create_tables(conn, reset=reset)

    try:
        for start_offset, doc_text in iter_nfe_documents(
            source_path,
            chunk_size,
            tail_limit,
            max_docs,
            max_bytes,
            start_offset,
            stats,
        ):
            header = extract_header(doc_text, start_offset, record_size)

            if not header:
                stats.docs_skipped += 1
                continue

            stats.docs_with_key += 1
            items = extract_items(doc_text)

            if conn is not None:
                insert_document(
                    conn,
                    header,
                    items,
                    source_path.name,
                    stats,
                )

                if stats.docs_with_key % commit_every == 0:
                    conn.commit()
                    print(
                        "[+] progresso "
                        f"docs={stats.docs_seen} "
                        f"headers={stats.headers_inserted} "
                        f"items={stats.items_inserted} "
                        f"lidos_mb={stats.bytes_read / 1024 / 1024:.1f}",
                        flush=True,
                    )

    finally:
        if conn is not None:
            conn.commit()
            conn.close()

    return stats


def resolve_source_path(args: argparse.Namespace) -> Path:
    if args.source_path:
        return Path(args.source_path)

    item = load_inventory_item(args.name, Path(args.inventory_path))

    return Path(item["path"])


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Importador streaming de XML NFe a partir do INDN00.CTA."
    )
    parser.add_argument("--name", default=DEFAULT_NAME)
    parser.add_argument("--source-path")
    parser.add_argument("--inventory-path", default=str(INVENTORY_PATH))
    parser.add_argument("--db-path", default=str(DB_PATH))
    parser.add_argument("--record-size", type=int, default=DEFAULT_RECORD_SIZE)
    parser.add_argument("--chunk-mb", type=int, default=DEFAULT_CHUNK_MB)
    parser.add_argument("--tail-mb", type=int, default=DEFAULT_TAIL_MB)
    parser.add_argument("--start-offset", type=int, default=0)
    parser.add_argument("--start-mb", type=int, default=0)
    parser.add_argument("--resume-from-db", action="store_true")
    parser.add_argument("--overlap-mb", type=int, default=1)
    parser.add_argument(
        "--max-docs",
        type=int,
        default=DEFAULT_MAX_DOCS,
        help="Limite de documentos importados/lidos. Use 0 para varrer tudo.",
    )
    parser.add_argument(
        "--max-mb",
        type=int,
        default=0,
        help="Limite de MB lidos do arquivo fonte. Use 0 para sem limite.",
    )
    parser.add_argument("--commit-every", type=int, default=100)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    source_path = resolve_source_path(args)
    db_path = Path(args.db_path)

    if not source_path.exists():
        raise RuntimeError(f"arquivo nao acessivel: {source_path}")

    chunk_size = max(args.chunk_mb, 1) * 1024 * 1024
    tail_limit = max(args.tail_mb, 1) * 1024 * 1024
    max_docs = max(args.max_docs, 0)
    max_bytes = max(args.max_mb, 0) * 1024 * 1024
    commit_every = max(args.commit_every, 1)
    overlap_bytes = max(args.overlap_mb, 0) * 1024 * 1024

    if args.resume_from_db:
        start_offset = resolve_resume_offset(
            db_path,
            source_path.name,
            overlap_bytes,
            args.record_size,
        )
    else:
        start_offset = max(
            max(args.start_offset, 0),
            max(args.start_mb, 0) * 1024 * 1024,
        )

    print("[+] INDN00 NFe importer", flush=True)
    print(f"[+] fonte: {source_path}", flush=True)
    print(f"[+] banco: {db_path}", flush=True)
    print(f"[+] record_size: {args.record_size}", flush=True)
    print(f"[+] start_offset: {start_offset}", flush=True)
    print(f"[+] max_docs: {max_docs or 'sem limite'}", flush=True)
    print(f"[+] max_mb: {args.max_mb or 'sem limite'}", flush=True)
    print(f"[+] dry_run: {args.dry_run}", flush=True)

    stats = import_nfes(
        source_path=source_path,
        db_path=db_path,
        record_size=args.record_size,
        chunk_size=chunk_size,
        tail_limit=tail_limit,
        max_docs=max_docs,
        max_bytes=max_bytes,
        start_offset=start_offset,
        commit_every=commit_every,
        reset=args.reset,
        dry_run=args.dry_run,
    )

    print("=" * 70, flush=True)
    print("[+] IMPORTACAO FINALIZADA", flush=True)
    print(f"[+] bytes_lidos: {stats.bytes_read}", flush=True)
    print(f"[+] docs_encontrados: {stats.docs_seen}", flush=True)
    print(f"[+] docs_com_chave: {stats.docs_with_key}", flush=True)
    print(f"[+] docs_ignorados_sem_chave: {stats.docs_skipped}", flush=True)
    print(f"[+] headers_inseridos: {stats.headers_inserted}", flush=True)
    print(f"[+] headers_duplicados: {stats.headers_duplicated}", flush=True)
    print(f"[+] itens_inseridos: {stats.items_inserted}", flush=True)
    print(f"[+] itens_duplicados: {stats.items_duplicated}", flush=True)


if __name__ == "__main__":
    main()
