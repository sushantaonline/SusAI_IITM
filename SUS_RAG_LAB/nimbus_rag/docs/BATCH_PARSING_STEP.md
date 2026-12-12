# NimbusDesk — Batch Parsing Step

## Purpose

Process only the trust-approved source PDFs into canonical, page-level extraction JSON. The parser selection comes from `processing_manifest.json`:

| Document group | Primary parser | Fallback |
|---|---|---|
| Access policies | pypdf | LlamaParse |
| Service agreements | LlamaParse (Agentic) | pypdf |
| Support guides | LlamaParse (Agentic) | pypdf |
| Internal memos | pypdf | LlamaParse |

The reviewed SLA comparison supports the LlamaParse-first decision for table-bearing service agreements. The existing evaluation set already covers the SyncBridge guide: Q09 (E03 procedure), Q10 (unsupported E30), Q11 (unsupported v2.0), Q31 (v2.2-specific procedure), and Q50 (multi-document policy interaction). No extra parser comparison or new evaluation questions are required for this step.

## Run

Run from the NimbusDesk project root with the project virtual environment activated. This exposes the `src/nimbus_rag` package to the script.

```bash
export PYTHONPATH="$PWD/src:$PYTHONPATH"
```

Run the resumable batch parser. It validates PDF counts, inventory hashes and trust status before parsing; matching successful outputs are skipped on subsequent runs.

```bash
python scripts/05_parse_approved_corpus.py
```

To deliberately reparse every approved document, use `--force`:

```bash
python scripts/05_parse_approved_corpus.py --force
```

LlamaParse calls use the existing `LLAMA_CLOUD_API_KEY` from `.env`; no API key is written into source code or logs. The manifest currently routes the 8 service agreements and 8 support guides through LlamaParse first. This consumes LlamaCloud parsing allowance. pypdf-first groups remain local unless fallback is required.

## Outputs

- `data/extracted/<group>/<document-stem>.json` — canonical page-level text, source hash, selected parser, attempt history and QA result.
- `data/extracted/_raw_llamaparse/<group>/<document-stem>.json` — raw LlamaParse response for documents that used LlamaParse.
- `data/extracted/parse_batch_report.json` and `.md` — batch result and per-document status.
- `logs/05_parse_approved_corpus.log` — runtime log written automatically by the script.

## Safety and stage boundary

- Only `trust_status=approved` PDFs are parsed. Quarantined PDFs are never submitted to either parser.
- Any pending or unknown trust status stops the batch before parsing.
- Source PDFs are read-only and are not modified.
- `reference_originals.json` is used only for extraction QA and is never sent to LlamaParse or indexed.
- QA checks page sequence, parse success, empty pages and reference-token overlap. Low-fidelity outputs are retried with the manifest fallback; unresolved documents are marked `needs_review` and are blocked from downstream processing.
- Reference-token overlap is an extraction diagnostic, not a RAG answer-accuracy percentage.
- This script does not perform metadata enrichment, chunking, embedding, PostgreSQL writes or Qdrant upserts.
