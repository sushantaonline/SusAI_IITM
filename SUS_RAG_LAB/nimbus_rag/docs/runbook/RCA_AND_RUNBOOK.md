# NimbusDesk Advanced RAG — RCA remediation package

## Confirmed RCA

### Q03: APAC Standard P1 SLA target
The answer-bearing table was preserved in `children.json`, but indexed as raw Markdown. The Dense Top-10 also contained document-title and repeated scope-header chunks, including three metadata-only header chunks. These consume candidate slots and reduce retrieval coverage.

**Fix:** Stage 07 now preserves `original_text`, removes explicit/repeated page-furniture from `search_text`, drops metadata-only retrieval chunks, converts table rows to labelled natural-language text, and prefixes concise document/section context.

The source PDF page 1 contains the P1 row: **4 business hours / Business hours only**.

### Q09: SyncBridge E03
The question context includes `error_code=E03`, but the previous pipeline did not extract, store, index, or filter by error code. Therefore E12 guide chunks competed with E03. The previous Top-10 contained multiple E12 distractors and omitted the E03 cause passage.

**Fix:** Stage 06 deterministically extracts the primary code from approved support-guide titles/headers; Stage 02 creates a Qdrant keyword index; Stage 08 stores the code in the payload; Stage 09 applies an exact error-code filter.

The source guide states on page 1: **E03 indicates an expired authorization token; it is not a network timeout.** The ordered procedure continues on page 2.

### Q01 contributing factor
Stage 09 previously reranked only child text even though parent context was expanded. Parent context is now included in bounded reranker input (child text first, then up to 800 characters of parent context).

### Other confirmed defects addressed
- Embedding cache reuse now checks the model name and model/dimension are included in the cache fingerprint.
- Stage 08 reconciles Qdrant points against the current canonical child IDs and removes obsolete points only after confirming existing points have `chunk_id` payloads. It then requires collection count to equal current child count.
- Stage 03 verifies the new `error_code` payload index.
- Stage 09 now reports Dense Recall@5 in addition to Dense Recall@10 and Reranked Recall@5, enabling a fair Top-5 comparison.
- P95 uses nearest-rank calculation.

### Not changed in this controlled fix
The existing whole-atom overlap behavior can fail to provide a true 20-token overlap at some boundaries. This was identified as a separate chunking defect, but it was not demonstrated as the cause of Q03/Q09. It is intentionally not changed in this controlled remediation.

## Files

The package includes all stage scripts (01–09) plus `verify_rechunk_stability.py`.
Modified: Stage 02, 03, 06, 07, 08, 09.
Unmodified: Stage 01, 04, 05 and stability verification script.

## Replace

Extract the package and replace the corresponding files in your project `scripts/` folder. Do not copy the README into `scripts/`.

## Sequential rerun

Run from the NimbusDesk Linux project root:

```bash
# 1. Recompute deterministic metadata locally; preserve existing LlamaExtract fields and avoid cloud calls.
.venv/bin/python scripts/06_enrich_metadata.py --local-only --force

# 2. Rebuild parents and children with cleaned retrieval text and table-aware search text.
.venv/bin/python scripts/07_build_chunks.py

# 3. Ensure the Qdrant collection and payload indexes, including error_code, are present.
.venv/bin/python scripts/02_create_qdrant_collection.py

# 4. Re-embed changed search_text, upsert current payloads, and remove obsolete Qdrant points safely.
.venv/bin/python scripts/08_embed_and_load.py

# 5. Verify PostgreSQL and Qdrant storage, including the error_code index.
.venv/bin/python scripts/03_verify_storage.py

# 6. Run the full 50-question Dense Top-10 + reranked Top-5 benchmark.
.venv/bin/python scripts/09_retrieval_baseline.py
```

**Do not rerun Stage 05 parsing** for this remediation. The source parsing and source evidence have already been checked; Stage 06 consumes those parsed files.

## Expected validation checkpoints

- Stage 06: 27 approved documents, 0 failed, scope metadata PASS; support guides have primary error codes.
- Stage 07: validation PASS; no metadata-only chunks in children; table search_text includes labelled values.
- Stage 02: `error_code` keyword index created or already present.
- Stage 08: embedding cache should be regenerated if search_text changed; Qdrant total count must equal current child count; stale point removals reported.
- Stage 03: PostgreSQL PASS and Qdrant PASS with `error_code` index.
- Stage 09: report includes Dense Recall@10, Dense Recall@5, Reranked Recall@5, latency and P95.

## Safety

The scripts retain the Nimbus PostgreSQL port-5433 safety guard. Qdrant reconciliation is restricted to the `nimbusdesk_chunks` collection and uses current Stage 07 child IDs. It aborts rather than deleting if an existing point lacks `chunk_id` payload.
