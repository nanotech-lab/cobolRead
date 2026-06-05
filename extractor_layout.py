#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import re
import sqlite3
from pathlib import Path

BASE_DLL = Path('/home/renan/Documentos')
DB_PATH = '/srv/cobolRead/dados.db'

PATTERNS = {
    'offset': r'Display\\.Load(?:32bitU|16bitU|8bitU)?\\(mF_WSBLOCK,\\s*(\\d+),\\s*(\\d+)\\)',
    'field': r'(?:W\\-|G\\-|i\\-)([A-Z0-9\\-_]+)',
}


def create_table(conn):

    conn.execute('''
    CREATE TABLE IF NOT EXISTS field_offsets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dll TEXT,
        campo TEXT,
        offset INTEGER,
        tamanho INTEGER,
        tipo TEXT
    )
    ''')

    conn.commit()


def clean_text(data):

    out = []

    for b in data:

        if 32 <= b <= 126:
            out.append(chr(b))
        else:
            out.append(' ')

    txt = ''.join(out)

    txt = re.sub(r'\\s+', ' ', txt)

    return txt


def extract_from_dll(dll_path):

    print(f'[+] Extraindo: {dll_path.name}')

    with open(dll_path, 'rb') as f:
        raw = f.read()

    text = clean_text(raw)

    offsets = re.findall(PATTERNS['offset'], text)

    fields = re.findall(PATTERNS['field'], text)

    unique_fields = []

    for f in fields:

        f = f.strip('-_ ')

        if len(f) < 2:
            continue

        if f not in unique_fields:
            unique_fields.append(f)

    rows = []

    for i, off in enumerate(offsets):

        try:
            offset = int(off[0])
            size = int(off[1])
        except:
            continue

        campo = f'CAMPO_{i+1}'

        if i < len(unique_fields):
            campo = unique_fields[i]

        rows.append({
            'campo': campo,
            'offset': offset,
            'tamanho': size,
            'tipo': 'display'
        })

    return rows


def save_layout(conn, dll_name, rows):

    conn.execute(
        'DELETE FROM field_offsets WHERE dll=?',
        (dll_name,)
    )

    for row in rows:

        conn.execute('''
        INSERT INTO field_offsets (
            dll,
            campo,
            offset,
            tamanho,
            tipo
        )
        VALUES (?, ?, ?, ?, ?)
        ''', (
            dll_name,
            row['campo'],
            row['offset'],
            row['tamanho'],
            row['tipo']
        ))

    conn.commit()


def main():

    conn = sqlite3.connect(DB_PATH)

    create_table(conn)

    dlls = list(BASE_DLL.rglob('*.dll'))

    print(f'[+] DLLs encontradas: {len(dlls)}')

    for dll in dlls:

        try:

            rows = extract_from_dll(dll)

            if rows:

                save_layout(conn, dll.name, rows)

                print(f'[+] {dll.name}: {len(rows)} campos encontrados')

        except Exception as e:

            print(f'[!] Erro em {dll.name}: {e}')

    conn.close()

    print('[+] Finalizado')


if __name__ == '__main__':
    main()
