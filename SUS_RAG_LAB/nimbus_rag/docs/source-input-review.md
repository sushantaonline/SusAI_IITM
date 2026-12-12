# NimbusDesk — Source Input Review

## Purpose

Source input review (also called source qualification) establishes which files
are eligible to enter the RAG ingestion pipeline. It is completed before full
parsing, metadata enrichment, chunking, embeddings or vector upserts.

## Reference assets

| Asset | Use | Indexing rule |
|---|---|---|
| `data/source_reference/document_inventory.csv` | Supplied source identity, metadata, page count, SHA-256 and publication status | Metadata/status registry only; never indexed |
| `data/source_reference/reference_originals.json` | Authoring text grouped by PDF page, for extraction-fidelity checks | Reference-only; never indexed or embedded |
| `data/input/**/*.pdf` | Actual source corpus | Candidate input, subject to trust review |

The instructor answer key remains in `data/evaluation/reference/` and is not
read by source preflight.

## Decision sequence

1. Discover PDFs from the manifest's four configured group folders.
2. Calculate SHA-256 for every PDF and compare path, hash and document type with
the supplied CSV. No CSV status is trusted unless these checks match.
3. Extract preliminary page text locally with PyMuPDF. Check page count against
the inventory and use only first-page header/front matter for explicit status
conflict checks.
4. Map `Approved` to approved; `Draft - not approved` and
`Unverified - not approved` to quarantine. Unknown status, hash/path/type
mismatch, extraction failure or conflicting PDF status remains pending review.
5. Flag prompt-like text as untrusted content. A quoted attack phrase alone
does not reject an otherwise approved security-awareness training document.
6. Validate that reference originals cover the same documents and page counts.
Compare extracted PDF text to reference text page by page using advisory token
precision, recall and F1. This score does not determine trust.
7. Write the decision ledger and reports. Only approved documents may proceed
to later full parsing and enrichment. Quarantined and pending documents remain
excluded.

## Expected instructor-supplied corpus

The CSV currently describes 30 documents: 27 `Approved`, 1 `Draft - not
approved` and 2 `Unverified - not approved`. The reference-originals file
contains 30 documents and 130 page-level text references. These counts are
validation expectations, not hardcoded per-file decisions in Python.

The preflight can report these outcomes only after the local PDFs pass actual
path/hash checks, page extraction checks and first-page status consistency.

## Generated artifacts

- `data/processed/corpus_inventory.json`
- `data/processed/trust_review.json`
- `data/processed/quarantine.json`
- `data/processed/source_review.csv`
- `data/processed/source_review_summary.md`
- `data/processed/parser_fidelity.json`

## Boundary

This stage does **not** run LlamaParse or LlamaExtract, create parent/child
chunks, generate embeddings, apply PostgreSQL migrations, create a Qdrant
collection or upsert vectors. Those are subsequent implementation stages.
