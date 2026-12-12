# NimbusDesk parser comparison — implementation step

## What this adds

- `src/nimbus_rag/ingestion/parser_comparison.py`: verified source preconditions, pypdf extraction, LlamaParse SDK v2 parsing, per-page comparison metrics and report generation.
- `scripts/04_compare_parsers.py`: CLI entry point.
- `tests/test_parser_comparison.py`: offline unit tests for comparison metrics.

## Important parser choice

The current `processing_manifest.json` explicitly selects `pypdf` and `llamaparse` in `parsing.comparison.compare_parsers`. This code follows that manifest. PyMuPDF (`pymupdf`) is not silently substituted for `pypdf`; change the manifest and comparison code deliberately if the project chooses PyMuPDF instead.

## Safety gates

The comparison runs only if:
1. The sample PDF exists under `data/input/`.
2. Its SHA-256 matches `data/source_reference/document_inventory.csv`.
3. `data/processed/trust_review.json` marks the same source as `approved`.
4. The inventory status is approved/current/published/active.

`reference_originals.json` must declare `not_an_ingestion_input: true`. It is used only for page-level parser-fidelity diagnostics and is never sent to LlamaParse, chunked, embedded or indexed.

## Run

From the `nimbus_rag` project root, with `.venv` activated:

```bash
export PYTHONPATH="$PWD/src:$PYTHONPATH"
python -m pytest tests/test_parser_comparison.py -q
python scripts/04_compare_parsers.py
```

The parser comparison uses the existing `LLAMA_CLOUD_API_KEY` from `.env`. It uploads only the one approved sample PDF to the LlamaCloud Parse API using the `agentic` tier. This consumes the account's LlamaCloud parsing allowance/credits. Do not paste the key into a command or source file.

## Output files

Saved under:

`data/extracted/parser_comparison/standard-sla-apac-2026/`

- `pypdf_pages.json` — local parser output, page by page.
- `llamaparse_pages.json` — normalized LlamaParse markdown output, page by page.
- `llamaparse_raw.json` — full SDK response for audit/debugging.
- `comparison_report.json` — machine-readable metrics.
- `comparison_report.md` — human review checklist and comparison summary.

The parser decision intentionally remains `pending_human_review`. Token overlap and elapsed time are diagnostic metrics, not automatic parser selection criteria. Review table associations, row/column ordering, negations/exclusions, heading structure, page continuations and exact identifiers/amounts before selecting the batch parser.

No PostgreSQL or Qdrant writes occur in this step.
