# Supplied source-reference assets

These files are retained as reference inputs for source qualification and parser validation.
They are not RAG ingestion documents.

- `document_inventory.csv`: expected source paths, identifiers, classification, version/scope,
  declared approval status, page counts, word counts and SHA-256 hashes. The preflight may use
  a status only after the PDF hash and path match this inventory.
- `reference_originals.json`: authoring text grouped by source PDF and page. It is used only for
  page coverage validation and an advisory text-fidelity comparison against preliminary PDF
  extraction. It must never be chunked, embedded or upserted to Qdrant.

Keep both files unchanged. If the instructor supplies a revised reference pack, preserve the
old copy and review the differences before replacing these assets.
