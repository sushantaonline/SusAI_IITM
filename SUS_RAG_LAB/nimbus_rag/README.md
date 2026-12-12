# NimbusDesk ingestion preflight

This starter implements the first executable ingestion slice: PDF discovery, inventory validation, preliminary local text extraction, duplicate detection and the trust gate. It deliberately stops before metadata enrichment, chunking, embeddings, PostgreSQL writes or Qdrant upserts.

## Files to copy

Copy the contents of this bundle into the existing `nimbus_rag` project root, preserving the directory structure. Do not replace the existing `config/settings.py`, `storage/database.py`, Docker Compose files, SQL scripts or `.env`.

## Run

From the NimbusDesk project root in the Ubuntu WSL terminal:

```bash
python scripts/01_corpus_preflight.py
```

The script expects `processing_manifest.json` at the project root and PDFs under the manifest's `data/input` directory.

## Outputs

- `data/processed/corpus_inventory.json`: counts, file hashes and duplicate relationships.
- `data/processed/trust_review.json`: per-file approval status and evidence.
- `data/processed/quarantine.json`: files with explicit unapproved/unverified status.

A file marked `pending_review` is also blocked from enrichment, embeddings and indexing. Review it and add a human decision to `manifests/trust_decisions.json` using `manifests/trust_decisions.template.json` as the shape. Human decisions require both a reviewer and source evidence.

The instructor answer key is not read by any module in this bundle. Its expected counts and filenames are evaluation-only and are not per-file ingestion overrides.

## Tests

```bash
pytest -q tests/test_trust_gate.py
```

PyMuPDF is already listed in the project's requirements. This preflight uses its local text layer; it does not perform OCR or call LlamaCloud.
