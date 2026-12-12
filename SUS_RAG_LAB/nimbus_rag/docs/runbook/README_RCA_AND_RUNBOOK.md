# NimbusDesk Q50 RCA and Hybrid RRF Fix

## Diagnosis from the Q50 report

The previous Q50 run did **not** fail at the metadata prefilters: each branch returned 10 results (`access_policy=10`, `sla=10`, `support_guide=10`). The failure occurred after those results were returned. The previous Stage 09 code selected only the first three candidates from each branch, merged those into a ten-item reranker pool, and discarded the remaining branch candidates before reranking.

The old report confirms:

- Q50 had three distinct evidence requirements: APAC Standard access policy, APAC Standard SLA, and the Global SyncBridge v2.1 E03 guide.
- All three source-family queries returned candidates.
- Access-policy evidence was found in parent context, but the SLA and E03 guide evidence were not present in the selected pool/final results.
- The report did not preserve the discarded branch candidates, so it cannot prove the exact rank of the omitted SLA/E03 evidence in each raw Top-10. It does prove that a three-candidate-per-family selection was too restrictive for a multi-source question.

## What this fix changes

Only four scripts are replaced: Stage 02, Stage 03, Stage 08 and Stage 09. Stages 06 and 07 and the current 661 parent/child artifacts remain unchanged.

1. **Stage 02** safely adds a named `bm25` sparse vector to the existing `nimbusdesk_chunks` collection, configured with Qdrant IDF. It does not recreate the collection or delete existing points.
2. **Stage 08** generates BM25 sparse vectors from each child's existing `search_text`, caches them separately, and upserts `dense` + `bm25` vectors using the existing stable point IDs. PostgreSQL writes remain idempotent. It verifies that both named vectors exist on all 661 points and reconciles obsolete point IDs as before.
3. **Stage 03** verifies the 384-D dense vector, the BM25 sparse vector with IDF, payload indexes, PostgreSQL tables and Alembic revision.
4. **Stage 09** applies the approved-only metadata prefilter separately to each compatible source family. Within each family it runs dense and BM25 prefetches and fuses them using Qdrant RRF. It allocates up to five candidates per family (15 total) to the Cross-Encoder, then preserves one best result from each available family in the final Top-5 before filling remaining slots by reranker score. It reports child evidence and parent-context evidence separately.

The existing dense vector model is unchanged. The current dense embedding cache should be reused by Stage 08; only the additional sparse vectors need generation on the first hybrid run. No PostgreSQL schema migration is required.

## Before replacing files

From the NimbusDesk project root:

```bash
mkdir -p backup_before_hybrid_rrf_20261127
cp scripts/02_create_qdrant_collection.py scripts/03_verify_storage.py scripts/08_embed_and_load.py scripts/09_retrieval_baseline.py backup_before_hybrid_rrf_20261127/
```

Copy the four replacement scripts from this package into `scripts/`, preserving the filenames. Do not replace `children.json`, `parents.json`, `document_metadata.json`, or `chunking_report.md`.

## Sequential execution

Run these commands from:

`/home/susanta/projects/SusAI_IITM/SUS_RAG_LAB/nimbus_rag`

### Step 1 — add sparse-vector schema

```bash
.venv/bin/python scripts/02_create_qdrant_collection.py
```

Expected: the existing collection is verified; `bm25` sparse vector schema is added with IDF; existing dense vector remains 384-D Cosine. This step does not populate BM25 vectors yet.

### Step 2 — populate BM25 vectors and synchronize

```bash
.venv/bin/python scripts/08_embed_and_load.py
```

Expected:
- Existing dense embedding cache reused (same 661 children and dense model).
- BM25 sparse vectors generated from the same `search_text` and cached at `data/processed/embeddings/children_bm25_sparse.npz`.
- PostgreSQL upsert counts remain documents=27, document_metadata=27, parents=319, children=661.
- Qdrant has exactly 661 points with both `dense` and `bm25` vectors, and payload verification passes.

If Stage 08 fails, stop. Do not proceed to Stage 09.

### Step 3 — verify both stores

```bash
.venv/bin/python scripts/03_verify_storage.py
```

Expected: PostgreSQL PASS, dense vector PASS, BM25 sparse vector with IDF PASS, and all payload indexes PASS.

### Step 4 — offline Stage 09 checks

```bash
.venv/bin/python scripts/09_retrieval_baseline.py --self-test
```

Expected: Stage-09 self-test PASS.

### Step 5 — preflight only

```bash
.venv/bin/python scripts/09_retrieval_baseline.py --preflight-only
```

Expected: PostgreSQL and Qdrant schema PASS. No retrieval queries or writes occur.

### Step 6 — targeted Q50 test

```bash
.venv/bin/python scripts/09_retrieval_baseline.py --question Q50
```

Upload the newly generated `stage09_hybrid_rrf_*.json` report. Inspect:
- `retrieval_strategy = metadata_prefiltered_dense_bm25_rrf`
- three branch names and nonzero RRF result counts
- Q50 `hybrid_parent_context_recall_at_pool` and `reranked_parent_context_recall_at_5`
- final Top-5 includes candidates from access_policy, sla and support_guide
- exact evidence checks for the policy, SLA and E03 guide

Do not launch the full 50-question benchmark until Q50 has passed this targeted inspection.

### Step 7 — full benchmark

Only after Q50 is validated:

```bash
.venv/bin/python scripts/09_retrieval_baseline.py
```

The new hybrid report uses these metrics: hybrid child recall at the candidate pool, hybrid parent-context recall at the candidate pool, reranked child recall@5, and reranked parent-context recall@5. These should not be compared as if they were the old dense-only Recall@10 metric; compare like-for-like definitions.

## Safety notes

- Do not run Stage 06 or Stage 07 again; the current metadata and 661 chunks are already accepted.
- Do not recreate `nimbusdesk_chunks`.
- Stage 02 changes collection schema only. Stage 08 populates the new sparse vector values.
- Stage 08 uses the existing PostgreSQL port 5433 safety stop and does not touch FleetPlatform PostgreSQL on port 5432.
- BM25 sparse generation uses the project's existing `fastembed` dependency and `Qdrant/bm25`; first use may download its small model assets.
- Stage 09 is read-only against PostgreSQL and Qdrant.

## Validation performed on this package

- All four replacement files passed Python syntax compilation.
- Stage 08 offline self-test passed.
- Stage 09 offline self-test passed, including a check that BM25 query vectors use `query_embed()` rather than document-side `embed()`.
- Mocked Stage 09 orchestration passed: three compatible source-family branches, dense+sparse prefetch per branch, RRF result handling, 15-candidate pool, and source-diverse final Top-5.
- This environment does not have the user's live Qdrant/PostgreSQL services or project virtual environment, so live database integration has not been executed here. Stage 08 and Q50 must be validated in the user's WSL environment before the full benchmark.
