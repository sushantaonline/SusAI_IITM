# NimbusDesk Stage 08 — Embeddings and Storage

Place `08_embed_and_load.py` at:

`nimbus_rag/scripts/08_embed_and_load.py`

Run from the NimbusDesk project root in Ubuntu/WSL2.

## 1. Activate the project environment

This activates the existing project virtual environment before installing or running packages.

```bash
cd /home/susanta/projects/SusAI_IITM/SUS_RAG_LAB/nimbus_rag
source .venv/bin/activate
```

## 2. Install the Stage-08 dependencies

This installs the local embedding runtime, PostgreSQL driver, Qdrant client, and environment loader.

```bash
python -m pip install numpy sentence-transformers sqlalchemy 'psycopg[binary]' qdrant-client python-dotenv
```

## 3. Run the offline helper test

This validates stable IDs, PostgreSQL/Qdrant identity alignment, payload null handling, and the approved-only guard without connecting to either store.

```bash
python scripts/08_embed_and_load.py --self-test
```

## 4. Run the no-write preflight

This validates the Stage-06/07 artifacts, the 27-approved/3-quarantined corpus boundary, PostgreSQL table mappings, and the existing Qdrant collection without generating embeddings or writing data.

```bash
python scripts/08_embed_and_load.py --preflight-only
```

Do not proceed unless both checks pass. The script reads database settings from `.env`; do not paste or share the secret values.

## 5. Embed and ingest

This generates/reuses 384-dimensional CPU embeddings, commits PostgreSQL upserts, then upserts and verifies Qdrant points.

```bash
python scripts/08_embed_and_load.py
```

## Design and safety

- Embedding model: `sentence-transformers/paraphrase-MiniLM-L6-v2`, CPU, float32, 384 dimensions, `normalize_embeddings=False`, batch size 32.
- Embeddings are generated from child `search_text`; `original_text` is preserved separately.
- PostgreSQL is the canonical relational store. The script reflects the existing `nimbusdesk` schema and writes only to `documents`, `document_metadata`, `parents`, and `children`.
- PostgreSQL uses deterministic UUID5 IDs derived from document/parent/chunk identifiers. Child UUIDs match the stable Qdrant point IDs.
- Upserts use declared primary keys. A natural-key conflict caused by a changed document identity is allowed to fail and roll back, rather than silently changing a referenced primary key.
- Rows with different optional-field shapes are batched separately. Existing `created_at` values are preserved on reruns.
- Qdrant uses the existing `nimbusdesk_chunks` collection and named `dense` vector. The payload follows the fields declared in `processing_manifest.json`; null fields are omitted.
- The approved-only gate rejects unapproved, quarantined, missing-parent, empty-text, and invalid-page records.
- No tables are created, altered, dropped, or truncated. The script refuses PostgreSQL port 5432 and uses the dedicated NimbusDesk port 5433.
- PostgreSQL commits before Qdrant upsert. If Qdrant fails after the PostgreSQL commit, rerun the same command; deterministic upserts complete the vector index without duplicating records.

## Outputs

- `data/processed/embeddings/children_embeddings.npz`
- `data/processed/embedding_storage_report.json`
- `data/processed/embedding_storage_report.md`
