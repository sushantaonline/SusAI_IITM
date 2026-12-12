# NimbusDesk database and vector storage setup

This patch adds the initial Alembic migration, SQLAlchemy models, an idempotent Qdrant initializer, and read-only verification.

**Merge the contents** of this ZIP into the existing `nimbus_rag` project root. It adds `alembic/`, `alembic.ini`, `src/nimbus_rag/storage/models.py`, two scripts, the verification SQL, two new tests and one guide. Preserve your existing `tests/conftest.py` and all existing test files. Keep your existing `.env`, `settings.py`, `database.py`, Docker files, source input and processing manifest.

## Commands (run from the nimbus_rag root)

```bash
source .venv/bin/activate
python -m pytest -q
alembic history
alembic current
alembic upgrade head
python scripts/02_create_qdrant_collection.py
python scripts/03_verify_storage.py
```

`alembic upgrade head` creates only the `nimbusdesk` PostgreSQL schema on port 5433. The Qdrant script connects to port 6335 and does not touch the older Qdrant instance on 6333. It will not delete an existing collection.

Do not execute the older `001_initial_schema.sql` draft as well as Alembic. The new Alembic revision is the canonical migration. The refreshed `002_verify_schema.sql` is read-only.

The scripts create empty storage structures only. They do not parse documents, insert records, embed text or upsert vectors.
