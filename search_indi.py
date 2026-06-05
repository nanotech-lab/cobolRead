#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import sys

ARQ = "/srv/cobolRead/entities/INDI10.entities.json"

if len(sys.argv) < 2:
    print("uso:")
    print("python3 search_indi10.py MARCELO")
    exit()

termo = " ".join(sys.argv[1:]).upper()

with open(ARQ, encoding="utf-8") as f:
    dados = json.load(f)

encontrados = 0

for _, item in dados.items():

    nome = item.get("nome", "").upper()

    if termo in nome:

        encontrados += 1

        print("=" * 60)
        print("CODIGO   :", item.get("codigo"))
        print("NOME     :", item.get("nome"))
        print("ENDERECO :", item.get("endereco"))
        print("CIDADE   :", item.get("cidade_uf"))

print()
print("TOTAL:", encontrados)