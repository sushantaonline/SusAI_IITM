# NimbusDesk Stage 09 — Dense Retrieval Baseline

## Objective

Measure the baseline retrieval quality of the existing NimbusDesk index before introducing hybrid search, reranking, MQE, or other optimizations.

## Architecture used

- Embedding model: `sentence-transformers/paraphrase-MiniLM-L6-v2`
- Embedding dimension: 384
- Vector collection: `nimbusdesk_chunks`
- Named vector: `dense`
- Retrieval: dense vector search with context filters applied before search
- Default Top-K: 5
- Parent expansion: retrieve parent context from PostgreSQL
- Data stores: read-only during this stage

## Install/check dependencies

From the project root with `.venv` activated:

```bash
python -m pip install sentence-transformers sqlalchemy 'psycopg[binary]' qdrant-client python-dotenv
```

## Copy script

Place `09_retrieval_baseline.py` in:

```text
scripts/09_retrieval_baseline.py
```

## Execution sequence

### 1. Offline self-test

```bash
python scripts/09_retrieval_baseline.py --self-test
```

Expected: `Stage-09 self-test: PASS`.

### 2. Live preflight (no model load, no embedding, no writes)

```bash
python scripts/09_retrieval_baseline.py --preflight-only
```

### 3. Single-question smoke test

```bash
python scripts/09_retrieval_baseline.py --question Q01
```

### 4. Full question-set baseline

```bash
python scripts/09_retrieval_baseline.py
```

Optional limited run:

```bash
python scripts/09_retrieval_baseline.py --limit 5
```

Optional Top-K override:

```bash
python scripts/09_retrieval_baseline.py --top-k 10
```

## Outputs

- Log: `logs/stage09_retrieval_baseline.log`
- JSON report: `data/evaluation/retrieval/stage09_baseline_<timestamp>.json`
- Markdown summary: `data/evaluation/retrieval/stage09_baseline_<timestamp>.md`

The JSON report contains ranked chunks, scores, source/page provenance, filters, parent context, evidence checks, and per-question latency.

## Metrics

The current baseline reports:

- Evidence Recall@K (source and page evidence matching)
- Mean latency
- P95 latency
- Per-question evidence checks

Similarity score is **not** treated as a probability of correctness.

## Safety

- No PostgreSQL writes.
- No Qdrant writes.
- No schema migrations.
- Quarantined documents remain excluded from the indexed corpus.
- The instructor answer key is evaluation-only; it is not retrieval input.

## Next stage after baseline

Review failure cases first. Then decide which targeted improvements are justified: hybrid sparse+dense retrieval, reranking, query expansion/MQE, parent-context and continuation expansion, or filter-policy improvements. Avoid changing several variables at once so baseline comparisons remain meaningful.
