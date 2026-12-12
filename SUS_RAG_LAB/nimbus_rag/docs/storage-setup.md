# NimbusDesk storage bootstrap

## Selected layout

- PostgreSQL database: `nimbus_pg`, host port `5433`, application schema `nimbusdesk`.
- Qdrant: `http://127.0.0.1:6335`, collection `nimbusdesk_chunks`.
- Vector configuration: named vector `dense`, 384 dimensions, Cosine distance.
- PostgreSQL is canonical for source records, metadata, text and chunk relationships. Qdrant stores vectors and retrieval payloads. A child UUID is reused as its Qdrant point ID.

## PostgreSQL tables

`ingestion_runs`, `documents`, `document_metadata`, `parents`, `children`, `quarantine_records`, `evaluation_runs`, `evaluation_results`, and `retrieval_events` are created in schema `nimbusdesk`.

The previous hand-written SQL draft used an earlier table naming proposal. Do not execute that older `001_initial_schema.sql` alongside this migration. This Alembic revision is the canonical schema definition; the updated `scripts/sql/002_verify_schema.sql` is read-only verification only.

## Safe execution order

From the `nimbus_rag` project root, with `.venv` active:

1. Run unit tests: `python -m pytest -q`.
2. Check migration plan: `alembic history` and `alembic current`.
3. Apply the initial schema: `alembic upgrade head`.
4. Create the Qdrant collection and missing payload indexes: `python scripts/02_create_qdrant_collection.py`.
5. Verify both stores: `python scripts/03_verify_storage.py`.

The Alembic connection is loaded from `get_settings().postgres_url` and therefore uses the NimbusDesk-only `.env` settings on port 5433. It does not connect to or modify FleetPlatform on port 5432. The Qdrant initializer connects only to the configured NimbusDesk URL on port 6335; it does not touch the older `rag-qdrant` service on port 6333.

## Non-destructive behaviour

- Alembic creates only the `nimbusdesk` schema and its eight tables.
- Qdrant setup creates the collection only if it is absent. If present, it checks the named vector size/distance and adds missing payload indexes. It never deletes or recreates an existing collection; incompatible existing configuration causes a clear stop.
- Do not run `alembic downgrade` as a troubleshooting step. The initial migration's downgrade removes the NimbusDesk schema and its tables.
- No documents, embeddings or application records are loaded by these setup scripts.

## Qdrant payload indexes

| Field | Qdrant type |
|---|---|
| `document_type` | keyword |
| `effective_year` | integer |
| `region` | keyword |
| `plan` | keyword |
| `product` | keyword |
| `product_version` | keyword |
| `trust_status` | keyword |

These fields support hard metadata filtering before vector similarity search.
