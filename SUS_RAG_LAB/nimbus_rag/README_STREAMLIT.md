# NimbusDesk Advanced RAG Control Room

A local Streamlit dashboard for the existing NimbusDesk hybrid retrieval system. It connects to the existing Stage 09 implementation rather than reimplementing retrieval.

## What it provides

- Overview of approved corpus, parent/child chunk counts, and live PostgreSQL/Qdrant status.
- Free-text retrieval workbench calling the existing Stage 09 `run_query()` path (Dense + BM25 + Qdrant RRF + PostgreSQL parent expansion + BGE reranking).
- Per-question and full 50-question benchmark execution using the Stage 09 CLI.
- Evaluation report viewer with child and parent-context recall shown separately.
- Read-only PostgreSQL tab with schema table counts and small row samples.
- Qdrant tab with live collection point count, dense/sparse vector configuration, payload indexes, and sample payloads.
- Downloadable infrastructure snapshot JSON. It excludes credentials and exports connection/configuration proof rather than secrets.
- Architecture overview. Full DFD/CFD and technical decisions are in `docs/NimbusDesk_Advanced_RAG_Technical_Design.docx` and `.md`.

## Prerequisites

Run this from the NimbusDesk project root in WSL Ubuntu. The project must already contain:

- `.venv/` with the NimbusDesk dependencies, including Streamlit, SQLAlchemy/psycopg, qdrant-client, sentence-transformers, fastembed, and python-dotenv.
- `scripts/09_retrieval_baseline.py` (the current hybrid RRF version).
- `processing_manifest.json`, `.env`, and `data/evaluation/sample_questions.json`.
- PostgreSQL on the NimbusDesk port **5433** and Qdrant on **6335**.

The app deliberately refuses the FleetPlatform PostgreSQL port 5432 by using the Stage 09 connection builder and its safety check.

## Install and launch

```bash
.venv/bin/python -m pip install -r requirements-dashboard.txt
.venv/bin/python -m py_compile app.py
.venv/bin/streamlit run app.py
```

Open the local URL printed by Streamlit (normally `http://localhost:8501`).

## `.env` variables used

The dashboard reuses Stage 09 configuration and does not print secret values:

- `NIMBUS_PG_HOST`
- `NIMBUS_PG_PORT` (must be `5433`)
- `NIMBUS_PG_DB`
- `NIMBUS_PG_USER`
- `NIMBUS_PG_PASSWORD`
- `NIMBUS_QDRANT_URL` or `QDRANT_URL`
- `NIMBUS_QDRANT_API_KEY` or `QDRANT_API_KEY` (only when required)

## Important scope note

The current Stage 09 capability is retrieval and evidence ranking. This dashboard shows retrieved passages and parent context. It does **not** claim to provide an LLM answer-generation step because that step is not present in the verified Stage 09 pipeline.

## Evidence snapshots

Use the bottom **Export live infrastructure snapshot** expander to capture a JSON record containing PostgreSQL server/schema/table counts, Qdrant collection/vector configuration, sparse vector name/modifier, and exact collection point count. Credentials are intentionally excluded. Take UI screenshots separately after the app is running in the target WSL environment; no simulated screenshots are included.
