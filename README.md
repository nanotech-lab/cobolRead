# cobolRead

Dashboard Flask para inventariar arquivos COBOL/CTA, importar registros para SQLite e navegar por cobertura, catalogo, perfis, entidades e relacionamentos.

## Estado Atual

- Banco principal: `dados.db`
- Inventario: `inventory.json`
- App local: `server.py`
- Artefatos gerados: `profiles/`, `entities/`, `relationships/`
- Compose da aplicacao: `compose.app.yml`
- O `compose.yml` existente pertence ao RustDesk e foi mantido separado.

## Execucao Local

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python3 server.py
```

A aplicacao sobe em `http://0.0.0.0:8000`.

## Execucao Com Docker

```bash
docker compose -f compose.app.yml up --build
```

O compose monta `dados.db`, `inventory.json`, `entities/`, `profiles/` e `relationships/` como volumes locais. Esses arquivos nao entram na imagem Docker.

## Fluxo De Dados

```bash
python3 inventory_scan.py
python3 cobol_schema_scanner.py
python3 importer.py
python3 backfill_missing_ctas.py --dry-run
python3 profile_fields.py
python3 relationship_engine.py
python3 entety_engine.py
```

Use o `--dry-run` do backfill antes de importar CTAs faltantes. Arquivos grandes, como `INDN00.CTA`, precisam de espaco livre suficiente antes da importacao.

Para investigar um CTA grande sem gravar no SQLite:

```bash
python3 backfill_missing_ctas.py --prefix INDN00 --sample-only --sample-records 5000
```

O modo de amostra grava arquivos em `temp/samples/`, incluindo exemplos, perfil textual preliminar e perfil binario por offset. Use `--record-size N` se precisar testar um tamanho de registro especifico.

Para o `INDN00.CTA`, que mistura blocos vazios/binarios com XML de NFe, use o profiler especifico:

```bash
python3 indn00_binary_parser.py --windows 96 --records-per-window 64 --max-text-samples 60
```

Ele nao grava no SQLite. Os relatorios saem em `temp/indn00/`:

- `INDN00.binary_report.json`
- `INDN00.text_samples.json`
- `INDN00.nfe_samples.json`

Depois de validar o perfil, importe as NFes de forma incremental com o importador streaming:

```bash
python3 indn00_nfe_importer.py --reset --max-docs 200 --max-mb 1024 --chunk-mb 8
```

O importador cria as tabelas `nfe_headers` e `nfe_items`, sem gravar o XML bruto no banco. O limite padrao e de 200 documentos para evitar uma varredura completa acidental do arquivo de 13GB.

Para continuar em lotes, use a retomada pelo maior `start_offset` ja salvo no banco:

```bash
python3 indn00_nfe_importer.py --resume-from-db --max-docs 1000 --max-mb 256 --chunk-mb 16 --commit-every 250
```

O `--resume-from-db` volta 1MB por padrao para cobrir XMLs cortados na borda; duplicatas sao ignoradas por chave. Para carga completa, use `--max-docs 0` somente depois de confirmar espaco livre e estrategia de backup.

Com as tabelas criadas, a aplicacao expõe consulta estruturada de NFes:

- UI: `http://0.0.0.0:8000/nfes`
- API lista: `http://0.0.0.0:8000/api/nfes?produto=TUBAINA`
- API detalhe: `http://0.0.0.0:8000/api/nfes/<chave>`

## Verificacoes Rapidas

```bash
python3 -m py_compile *.py
python3 - <<'PY'
import server
client = server.app.test_client()
print(client.get('/api/summary').status_code)
PY
```

## Observacoes

Os bancos SQLite, indices e artefatos gerados ficam fora do Git por serem grandes e reproduziveis. Para reconstruir o estado navegavel, gere novamente os perfis, relacionamentos e entidades depois de qualquer importacao nova.
