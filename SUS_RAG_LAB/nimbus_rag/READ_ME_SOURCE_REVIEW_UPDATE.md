# NimbusDesk source-review code update

This update integrates the two newly supplied reference assets into the first
source qualification stage.

## What is included

- Updated Python preflight modules under `src/nimbus_rag/ingestion/`.
- Updated CLI at `scripts/01_corpus_preflight.py`.
- Automated tests and `pytest.ini`.
- `data/source_reference/document_inventory.csv`.
- `data/source_reference/reference_originals.json`.
- Source-review procedure and architecture diagrams under `docs/`.

## Apply to the existing project

Extract/merge this package into the existing `nimbus_rag` project root. Replace
only the included ingestion Python files, preflight script and tests. Do not
replace `.env`, `processing_manifest.json`, Docker Compose files, SQL scripts,
`manifests/trust_decisions.json`, existing configuration or database data.

The source-reference files are the instructor-supplied copies. Your existing
copies should be identical; the updated code reads them from
`data/source_reference/` by default.

## Run

```bash
source .venv/bin/activate
python -m pytest -q
python scripts/01_corpus_preflight.py
```

The preflight writes inventory, trust, quarantine, source-review and parser-
fidelity reports to `data/processed/`. It does not create chunks, embeddings,
PostgreSQL tables, Qdrant collections or vector points.
