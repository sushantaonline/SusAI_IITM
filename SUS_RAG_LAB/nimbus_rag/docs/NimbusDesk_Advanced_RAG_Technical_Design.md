# NimbusDesk Advanced RAG
## Technical Architecture, Implementation Record, Operational Runbook and Evaluation Notes

**Document status:** Submission draft — final 50-question benchmark and live Streamlit capture are pending  
**Engineering record date:** 27 November 2026  
**Project root (WSL):** `/home/susanta/projects/SusAI_IITM/SUS_RAG_LAB/nimbus_rag`  
**Primary database:** PostgreSQL 17 / `nimbusdesk` schema  
**Vector database:** Qdrant / `nimbusdesk_chunks` collection

---

## 1. Executive summary

NimbusDesk is an advanced retrieval-augmented generation (RAG) engineering project built around a governed synthetic IT-support corpus. The solution ingests approved source material, enriches it with retrieval metadata, creates logical parent sections and structure-aware child passages, stores canonical relational records in PostgreSQL, and maintains dense and sparse retrieval vectors in Qdrant.

The current retrieval path uses source-family metadata prefilters, dense semantic retrieval, BM25 sparse retrieval, Qdrant Reciprocal Rank Fusion (RRF), logical-parent context expansion from PostgreSQL, and a BGE Cross-Encoder reranker. The evaluation harness measures strict child evidence and expanded parent-context evidence separately.

The ingestion and storage layers have passed their reported validations. The hybrid RRF Q50 test shows 100% candidate-pool parent-context recall (3/3 expected evidence items), but only 33.33% final Top-5 parent-context recall (1/3). This is important: retrieval is finding all three relevant evidence items in the wider pool, but the reranked final list is not yet preserving all of them. The team elected to stop making more retrieval changes and proceed with the full benchmark to record the measured result honestly.

A Streamlit control room is included in this pack. It provides a live retrieval workbench, benchmark runner/report viewer, read-only PostgreSQL and Qdrant inspection tabs, and a downloadable infrastructure snapshot. The present Stage 09 implementation is an evidence-retrieval pipeline; an LLM answer-generation layer is not included in the verified implementation and is not represented as implemented by the dashboard.

## 2. Goals and scope

### 2.1 Goals

- Establish a repeatable, locally runnable advanced RAG pipeline for heterogeneous enterprise support documents.
- Preserve source fidelity, scope, product/version applicability, page locations, and trust status.
- Support both semantic similarity and exact terminology/error-code matching.
- Support composite questions that require multiple independent source families.
- Keep PostgreSQL as the canonical relational store and Qdrant as the derived retrieval index.
- Evaluate retrieval with a versioned question set and explicit reference evidence.
- Provide an observable interface that proves PostgreSQL and Qdrant are actively connected.

### 2.2 In scope

- Source preflight and approved/quarantined corpus handling.
- Parsing and metadata enrichment.
- Hierarchical parent/child chunking.
- Dense and sparse vector generation and storage.
- Metadata filtering, hybrid retrieval, RRF fusion, parent expansion, reranking, and evidence evaluation.
- Streamlit engineering console and infrastructure snapshot.
- Architecture, operational documentation, and Git handover instructions.

### 2.3 Not yet implemented / not claimed

- LLM answer generation or conversational synthesis after retrieval.
- Production authentication/authorization for a multi-user web deployment.
- Production deployment, autoscaling, HA, backup/restore drills, and monitoring integration.
- A fully tuned reranker or a passing final Top-5 score for every test question.
- The final aggregate metrics for all 50 questions until the complete Stage 09 run finishes.

## 3. Verified project environment

| Component | Verified project setting |
|---|---|
| OS/runtime | WSL 2 / Ubuntu 24.04 |
| Python | 3.12.x in project virtual environment |
| Virtual environment | `.venv` under project root |
| Container runtime | Docker Desktop with WSL integration |
| PostgreSQL | 17.x; NimbusDesk exposed on port `5433` |
| Qdrant | v1.20.2; `nimbusdesk_chunks`; local endpoint on port `6335` |
| Dense embedding | `sentence-transformers/paraphrase-MiniLM-L6-v2` |
| Dense vector | 384 dimensions; Cosine; CPU / float32 |
| Sparse embedding | FastEmbed `Qdrant/bm25` |
| Sparse vector name | `bm25`; Qdrant IDF modifier |
| Reranker | `BAAI/bge-reranker-base`; CPU |
| Hardware inference | CPU-only PyTorch/runtime; GPU not available in the current local test environment |
| Relational schema | `nimbusdesk` |

**Port isolation:** NimbusDesk PostgreSQL uses port **5433**. Port **5432** belongs to the separate FleetPlatform PostgreSQL service and must not be modified or reused by this project. Qdrant is exposed on port **6335** for the current NimbusDesk deployment.

### 3.1 Configuration and secrets

The local `.env` file supplies connection values. The code uses the following variable names (values are intentionally not documented or committed):

- `NIMBUS_PG_HOST`, `NIMBUS_PG_PORT`, `NIMBUS_PG_DB`, `NIMBUS_PG_USER`, `NIMBUS_PG_PASSWORD`
- `NIMBUS_QDRANT_URL` or `QDRANT_URL`
- `NIMBUS_QDRANT_API_KEY` or `QDRANT_API_KEY`, when required

The `.env` file, API keys, database passwords, `.venv`, model caches and runtime logs must remain outside Git. The Streamlit app does not display or export credentials.

### 3.2 Development workspace and containers

The repository was migrated from the Windows working tree to the Linux filesystem under `/home/susanta/projects/.../nimbus_rag`; VS Code is used as the editor against the WSL workspace. The runtime services are containerized through the project's Docker Compose configuration. Dedicated NimbusDesk volumes are `nimbus_pg_data` and `nimbus_qdr`; the separate FleetPlatform PostgreSQL volume is not shared or modified. Keeping the working repository and persistent database/vector storage in the Linux/Docker-managed environment avoids relying on a Windows bind-mounted database storage directory.

The current verified retrieval design uses Qdrant for dense and sparse vector search. This project record does not claim that PostgreSQL `pgvector` or PostGIS extensions are enabled in the NimbusDesk schema; they are not required by the verified Stage 09 path. PostgreSQL remains the relational store and Qdrant is the vector index. LangChain packages may exist in the broader Python environment, but Stage 09 invokes the sentence-transformers, FastEmbed, Qdrant and SQLAlchemy APIs directly; LangChain is not a required component of this measured retrieval path.

## 4. Source corpus and governance

The processed training corpus contains **30 source documents**: **27 approved** documents and **3 quarantined** documents. The quarantined items are excluded from parsing/indexing and retrieval. The processed approved corpus contains **121 pages**.

The source families are:

| Document family | Approved documents | Pages | Typical applicability |
|---|---:|---:|---|
| Access policy | 8 | 32 | Region, plan, effective year, identity/security controls |
| Internal memo | 3 | 9 | Contextual/internal material; trust status remains explicit |
| Service-level agreement | 8 | 40 | Region, plan, priority, response/coverage and credit conditions |
| Product support guide | 8 | 40 | Product, product version, error code, technical procedure |
| **Total** | **27** | **121** | Approved sources only |

Trust status is treated as a retrieval control, not merely a descriptive label. Stage 09 filters for approved content. The ingest guard and storage checks also report zero quarantined documents indexed.

## 5. Processing pipeline and module responsibilities

The project is organized as staged scripts. The execution order is deliberately explicit so each stage can be validated before the next one proceeds.

| Stage | Script | Responsibility | Operational outcome |
|---|---|---|---|
| 01 | `scripts/01_corpus_preflight.py` | Validate source inventory, manifest alignment, trust/quarantine scope and input readiness | Approved-source boundary established |
| 02 | `scripts/02_create_qdrant_collection.py` | Ensure named dense vector and metadata payload indexes; current hybrid update adds the `bm25` sparse-vector schema | Non-destructive collection/schema setup |
| 03 | `scripts/03_verify_storage.py` | Verify PostgreSQL, Alembic revision, Qdrant collection, vectors and point count | Storage gate before/after indexing |
| 04 | `scripts/04_compare_parsers.py` | Compare parsing approaches on selected document samples | Parser evaluation record |
| 05 | `scripts/05_parse_approved_corpus.py` | Parse the approved corpus into normalized extracted records | Extracted source content |
| 06 | `scripts/06_enrich_metadata.py` | Enrich source-level metadata used for scope, filtering and retrieval | `document_metadata.json` and metadata report |
| 07 | `scripts/07_build_chunks.py` | Build logical parent sections and structure-aware child chunks | `parents.json`, `children.json`, chunking report |
| 08 | `scripts/08_embed_and_load.py` | Generate/reuse dense embeddings, generate BM25 vectors, upsert PostgreSQL and Qdrant, reconcile points | Relational and vector indexes synchronized |
| 09 | `scripts/09_retrieval_baseline.py` | Run metadata-prefiltered Dense + BM25 retrieval, Qdrant RRF, parent expansion, BGE reranking and evidence evaluation | JSON/Markdown retrieval report |

### 5.1 Stage 06 execution note

The recorded Stage 06 invocation used `--local-only --force`, but the console summary reported `Local-only: 0` while LlamaExtract jobs completed. The same run reported 27 enriched records, zero failures, and a passing scope-metadata validation with zero scope issues. Therefore, the successful metadata result is verified, but the run should not be described as proven local-only execution; its reported execution mode is an operational caveat.

### 5.2 Core processing outputs

- `data/processed/document_metadata.json`
- `data/processed/parents.json`
- `data/processed/children.json`
- `data/processed/chunking_report.md`
- `data/processed/embedding_storage_report.json` and/or Markdown report
- `data/evaluation/sample_questions.json`
- `data/evaluation/reference/instructor_answer_key.json`
- `data/evaluation/retrieval/stage09_hybrid_rrf_*.json`
- `data/evaluation/retrieval/stage09_hybrid_rrf_*.md`
- `logs/` stage execution logs

The corrected Stage 07 output has 661 children. Compared with the earlier 700-child index, 39 metadata/header-only fragments were removed after review; the intended substantive Q03 SLA table evidence and Q09 E03 procedural/cause evidence were retained in the processed corpus. The later Stage 08 synchronization reconciled the Qdrant point set to the current 661 chunk IDs.

## 6. Hierarchical chunking strategy

The validated chunking configuration contains **319 parent sections** and **661 child chunks**.

| Layer | Target | Role |
|---|---:|---|
| Parent | 512 tokens | Logical section context, allowing continuation across page boundaries |
| Child | 128 tokens | Precise retrieval passage |
| Child overlap | 20 tokens | Preserve local continuity across child boundaries |

The implementation follows logical section headings. A section can continue across pages until a new heading or parent-size boundary is reached. Child `page` and `page_end` values derive from the actual blocks included in that child, not simply copied from the parent.

Tables, fenced command/code blocks, and numbered procedures are kept intact where possible, even when they exceed the nominal child target. The aim is to preserve relationships among table headers/rows/units and keep procedural steps and executable-looking command strings together.

Two text representations are maintained:

- `original_text`: preserved source passage used for evidence display and verification.
- `search_text`: retrieval-friendly text with repeated document furniture removed, source/section context added where useful, and tables expressed in natural language where appropriate.

No automatic abbreviation expansion is applied. Only verified expansions should be introduced. Documents are not merged with one another.

### 6.1 Chunk QA results

- Duplicate child IDs: none.
- Children without a parent: none.
- Non-approved parent sources: none.
- Quarantined sources in parent set: none.
- Invalid child page spans: none.
- Children missing required fields: none.
- Chunking QA: PASS.

## 7. Persistence architecture

### 7.1 PostgreSQL — canonical relational store

PostgreSQL 17 stores canonical document and hierarchical chunk records in the `nimbusdesk` schema. The Stage 08 upsert report explicitly validates four primary record groups:

| Table | Rows processed in the successful Stage 08 run |
|---|---:|
| `documents` | 27 |
| `document_metadata` | 27 |
| `parents` | 319 |
| `children` | 661 |

Stage 03 verified 9/9 NimbusDesk tables and Alembic revision `0001_nimbusdesk_schema`. The exact DDL for all nine tables should be captured from the live database for an appendix if a column-by-column schema specification is required; this report does not invent names or columns for the five remaining tables.

PostgreSQL is also used at retrieval time to expand a child result through its `parent_id` to the parent section text and page span. This supports parent-context retrieval without duplicating the canonical parent record in Qdrant.

### 7.2 Qdrant — vector retrieval index

| Property | Verified value |
|---|---|
| Collection | `nimbusdesk_chunks` |
| Dense vector | `dense` |
| Dense dimensions | 384 |
| Dense distance | Cosine |
| Sparse vector | `bm25` |
| Sparse modifier | IDF |
| Point count | 661 |
| Payload | Child metadata, source identity, text and scope fields |

Filterable fields include document type, effective year, region, plan, product, product version and trust status. Error-code filtering is also supported in the retrieval payload/index configuration used by the hybrid pipeline.

Qdrant stores derived vectors and retrieval payloads. PostgreSQL remains the canonical relational store. Stage 08 verifies deterministic Qdrant point IDs derived from child IDs, complete point retrieval, vector validity, sparse-vector non-emptiness, payload scope and parent linkage.

### 7.3 Successful hybrid Stage 08 validation

The most recent reported Stage 08 run confirms:

- Approved documents: 27; parents: 319; children: 661.
- Dense model: MiniLM, 384-D, CPU/float32.
- Dense cache reused: `True` (the existing 661 dense vectors were reused).
- Sparse model/vector: `Qdrant/bm25` / `bm25`.
- Sparse embedding cache reused: `False` (BM25 vectors were newly generated).
- PostgreSQL upserts processed 27 / 27 / 319 / 661 rows for the four core tables.
- Qdrant point count after reconciliation: 661.
- Obsolete points removed in this run: 0 (no obsolete points remained).
- All 661 sparse vectors were non-empty and verified in Qdrant.
- Quarantined documents indexed: 0.

Stage 03 subsequently passed against PostgreSQL 17.12 and Qdrant: 9/9 tables, Alembic `0001_nimbusdesk_schema`, 384-D cosine dense vector, BM25 sparse vector with IDF modifier, 661 points.

## 8. Runtime retrieval architecture

### 8.1 Composite source-family filtering

Some questions combine subscription/legal applicability with a product-specific technical error. Those metadata fields do not belong on one document type. For example, an APAC Standard SLA has subscription scope, while a global SyncBridge support guide has product/version/error-code scope. Applying all fields as one AND filter would incorrectly exclude valid sources.

The composite retrieval path splits these constraints into compatible source families:

1. Access policy: region + plan + effective year + `document_type=access_policy`.
2. SLA: region + plan + effective year + `document_type=sla`.
3. Support guide: product + product version + error code + effective year + `document_type=support_guide`.

The approved trust-status condition is included in retrieval. Each family uses a family-specific query focus, in addition to the user question and applicable metadata scope.

### 8.2 Dense and sparse query generation

- Dense query vector: MiniLM sentence-transformer, 384 dimensions.
- Sparse query vector: FastEmbed `Qdrant/bm25`; Stage 09 uses the model's query-side `query_embed()` method for BM25 query terms.
- Dense and sparse prefetches both receive the source-family metadata filter.
- Prefetch limit per retriever: 25.

### 8.3 Qdrant RRF fusion

Qdrant Query API fuses the dense and sparse ranked lists using `Fusion.RRF`. The hybrid result list is limited to 15 per branch. This provides rank-based fusion of semantically relevant and exact-term relevant candidates without assuming that dense and sparse raw scores are directly comparable.

### 8.4 Candidate allocation, parent expansion and reranking

Current Stage 09 parameters:

| Parameter | Value |
|---|---:|
| Dense prefetch | 25 |
| BM25 prefetch | 25 |
| RRF branch Top-K | 15 |
| Rerank candidates per source family | 10 |
| Composite three-family rerank pool | 30 |
| Parent context bound | 1,000 characters |
| Cross-Encoder max sequence length | 384 |
| Cross-Encoder batch size | 8 |
| Final result count | 5 |

The reranker uses the source-family query focus so that policy passages are judged against the policy retrieval focus, SLA passages against the SLA focus, and support-guide passages against the technical support focus. The final source-diverse selection reserves one result from each available branch, then fills remaining slots using a rank-based combination of family-local reranker rank and branch-local RRF rank. This is designed to avoid directly comparing raw Cross-Encoder scores from different query formulations.

### 8.5 Evidence evaluation

The evaluation harness checks every reference evidence item in two ways:

- **Child evidence:** source, page span and expected quote must be present in the returned child passage.
- **Parent-context evidence:** the source/page/quote may be present in the expanded logical parent context associated with a returned child.

These measures are reported separately. Parent-context recall should not be silently presented as strict child-only recall. For the project's support use case, parent context is useful, but the final output should retain the exact child passage and the source/page citation.

## 9. Current Q50 result — 27 November 2026

The latest uploaded Q50 report was generated at `2026-11-27T20:38:56+05:30` (Asia/Kolkata). It confirms that the current live path is metadata-prefiltered Dense + BM25 + Qdrant RRF.

| Metric | Q50 result |
|---|---:|
| Expected evidence items | 3 |
| Hybrid child evidence in candidate pool | **3/3 (100%)** |
| Hybrid parent-context evidence in candidate pool | **3/3 (100%)** |
| Final Top-5 child evidence | **0/3 (0%)** |
| Final Top-5 parent-context evidence | **1/3 (33.33%)** |
| Retrieval latency | 2,128.43 ms |
| Reranking latency | 39,979.69 ms |
| Total latency | 42,109.72 ms |
| Rerank pool | 30 candidates |
| Final Top-K | 5 |

Interpretation: hybrid retrieval successfully found all three required source passages/contexts before final reranking. The final Top-5 parent-context list retained only the SLA evidence. The policy and SyncBridge E03 items were not present in the final list. The test is therefore a candidate-pool retrieval success but not a final evidence-ranking pass.

This result is from **one targeted question only**. It must not be represented as a 50-question accuracy score. The full benchmark command is:

```bash
.venv/bin/python scripts/09_retrieval_baseline.py
```

The command runs the complete question dataset (expected 50 questions) and writes a timestamped JSON and Markdown report under `data/evaluation/retrieval/`. Preserve the exact report used for any submitted performance percentage. Report at least hybrid candidate-pool recall, final child Recall@5, final parent-context Recall@5, mean latency and P95 latency.

## 10. Streamlit engineering control room

The supplied `app.py` is designed to sit in the repository root and call the current `scripts/09_retrieval_baseline.py` implementation. It does not fork a separate retrieval implementation.

### 10.1 Tabs

1. **Overview** — source/parent/child counts, live PostgreSQL and Qdrant health, last benchmark summary and pipeline flow.
2. **Ask & Retrieve** — free-text query, optional metadata filters, calls the existing Stage 09 `run_query()` function and displays final ranked evidence and expanded parent context.
3. **Evaluation** — run one reference question, run the complete 50-question benchmark, inspect question-level recall and latency, download the latest JSON report.
4. **PostgreSQL** — live read-only connection, server version, schema table list/counts, and a bounded sample of table rows.
5. **Qdrant** — live collection exact point count, dense/sparse vector configuration, payload index names and a small sample of indexed payloads.
6. **Architecture** — DFD and CFD overview.

### 10.2 Infrastructure proof snapshot

The dashboard includes an export control that captures:

- Timestamp and project/collection identity.
- PostgreSQL connection success, server version, Nimbus schema, table list and table row counts.
- Qdrant connection success, collection name, exact point count, dense vector size/distance, sparse vector names/modifiers and payload indexes.

The snapshot intentionally excludes passwords, API keys and credentials. It is a machine-readable evidence artifact. Take genuine screenshots from the live Streamlit UI after launching it in the target WSL environment; screenshots are not fabricated or included in this source pack.

### 10.3 Launch

From the repository root:

```bash
.venv/bin/python -m pip install -r requirements-dashboard.txt
.venv/bin/python -m py_compile app.py
.venv/bin/streamlit run app.py
```

Open the local URL printed by Streamlit (normally `http://localhost:8501`). The Streamlit process must use the project `.venv` so that it can import the Stage 09 dependencies and local project configuration.

### 10.4 Application boundary

The dashboard supports live retrieval and evidence inspection. It does not currently call an LLM to formulate a natural-language answer. Any future answer-generation module should cite retrieved child IDs, source files, pages and trust status, and should abstain where retrieved evidence is insufficient.

## 11. Data Flow Diagram (DFD)

The DFD image is embedded in the DOCX. Mermaid source is provided below for version control and future diagram editing.

```mermaid
flowchart TD
    SRC[Approved source corpus] --> PRE[01 Corpus preflight and quarantine]
    PRE --> PARSE[04/05 Parse and extract]
    PARSE --> META[06 Metadata enrichment]
    META --> CHUNK[07 Parent and child chunking]
    CHUNK --> PG[(PostgreSQL 17 - canonical records)]
    CHUNK --> EMB[Dense MiniLM + sparse BM25 embeddings]
    EMB --> QD[(Qdrant - dense and bm25 vectors)]

    ASK[Question + metadata scope] --> FILTER[Source-family prefilters]
    FILTER --> RETR[Dense prefetch + BM25 prefetch]
    RETR --> QD
    QD --> RRF[Qdrant Reciprocal Rank Fusion]
    RRF --> PARENT[Parent expansion from PostgreSQL]
    PG --> PARENT
    PARENT --> RERANK[BGE Cross-Encoder]
    RERANK --> TOP[Source-diverse Top-5 evidence]
```

## 12. Control Flow Diagram (CFD)

```mermaid
flowchart TD
    START([Start]) --> S01[01 Corpus preflight]
    S01 --> S02[02 Qdrant schema and payload indexes]
    S02 --> S03A[03 Storage verification]
    S03A --> S04[04 Parser comparison]
    S04 --> S05[05 Parse approved corpus]
    S05 --> S06[06 Enrich metadata]
    S06 --> S07[07 Build parent/child chunks]
    S07 --> S08[08 Dense and BM25 embedding + upsert]
    S08 --> S03B[03 Verify PostgreSQL and Qdrant]
    S03B --> GATE{Storage validation passes?}
    GATE -- No --> STOP([Stop and inspect])
    GATE -- Yes --> S09[09 Hybrid retrieval benchmark]
    S09 --> UI[Streamlit control room]
    UI --> EVID[Evidence review and snapshot]
    EVID --> END([End / commit])
```

## 13. Operational runbook

### 13.1 Services

Check that the NimbusDesk PostgreSQL container and Qdrant container are running and healthy. Keep NimbusDesk PostgreSQL on port 5433 and Qdrant on port 6335. Do not restart or modify FleetPlatform's PostgreSQL service/volume.

### 13.2 Verify storage

```bash
.venv/bin/python scripts/03_verify_storage.py
```

Expected current state: PostgreSQL 17.x, 9/9 NimbusDesk tables, Alembic `0001_nimbusdesk_schema`, Qdrant `nimbusdesk_chunks`, dense 384-D cosine, sparse `bm25` with IDF, 661 points.

### 13.3 Run complete benchmark

```bash
.venv/bin/python scripts/09_retrieval_baseline.py
```

Do not pass `--question` or `--limit` when a complete 50-question benchmark is required. Retain both JSON and Markdown reports.

### 13.4 Launch dashboard

```bash
.venv/bin/streamlit run app.py
```

Capture screenshots of the Overview, PostgreSQL and Qdrant tabs after both connections show success. Export the infrastructure snapshot JSON. Store screenshots and snapshot in a `docs/evidence/` or `evidence/` directory after reviewing that no sensitive fields are visible.

### 13.5 Git review and commit

Check the exact changes first:

```bash
git status --short
```

Review the `.env` and secret exclusions before staging. Stage only intended deliverables (example):

```bash
git add app.py requirements-dashboard.txt README_STREAMLIT.md docs/NimbusDesk_Advanced_RAG_Technical_Design.md docs/NimbusDesk_Advanced_RAG_Technical_Design.docx architecture/
git status --short
git diff --cached --stat
git commit -m "Add NimbusDesk advanced RAG dashboard and technical design"
```

Push only after reviewing the staged diff and confirming no `.env`, keys, local data dumps, vector caches, model caches or unrelated project files were staged:

```bash
git push
```

## 14. Design decisions and trade-offs

| Decision | Rationale | Trade-off / operational note |
|---|---|---|
| PostgreSQL as canonical store | Relational integrity, metadata, parent records and auditable source linkage | Requires SQL operational care and schema migration discipline |
| Qdrant as retrieval index | Open-source vector database with named dense/sparse vectors, filters and fusion | Keep vector payload consistent with relational source of truth |
| MiniLM 384-D dense embeddings | Compact and CPU-capable for local lab hardware | Smaller embedding model may miss exact terminology or specialized phrases |
| FastEmbed BM25 sparse vector | Lexical matching for codes, product terms, commands and exact phrases | Sparse index generation and model compatibility must be validated |
| Qdrant RRF | Rank fusion of dense and BM25 candidates without direct raw-score comparison | Candidate quality still depends on prefilters, query formulation and candidate limits |
| Parent/child chunking | Precise child retrieval with larger logical context | Parent expansion adds database reads and rerank input length |
| BGE Cross-Encoder | More precise pairwise relevance ranking after retrieval | CPU reranking is currently expensive; Q50 measured about 40 seconds for a 30-item pool |
| Source-family branch filters | Prevent incompatible metadata dimensions from excluding correct sources | Adds query branches and multiple retrieval operations |
| Read-only Streamlit storage views | Makes the architecture visible and provides reproducible infrastructure evidence | Not a production admin console; no write controls are exposed |

Open-source components are prioritized. Exact library versions should be frozen in the project's primary `requirements.txt` and container image tags before formal submission. The separate dashboard requirements file adds Streamlit dependencies only.

## 15. Known limitations and risks

1. **Final ranking gap:** Q50 demonstrates full hybrid candidate-pool recall but only one of three parent-context evidence items in final Top-5.
2. **Reranker latency:** Q50's CPU reranking component took about 40 seconds for 30 candidates. This must be visible in benchmark reporting and not hidden by retrieval-only latency.
3. **No LLM response layer:** the current pipeline retrieves evidence; it does not generate a final natural-language response.
4. **Aggregate benchmark pending:** Q50 is a targeted test only. Overall percentages must come from the complete 50-question report.
5. **Schema appendix:** Stage 03 confirms nine tables, and Stage 08 processes four named core tables. Full DDL and column-level constraints should be exported from the live database if a complete schema appendix is required.
6. **Dashboard integration:** app source is syntax-checked in the build environment, but live connection and end-to-end retrieval validation must be performed in the user's WSL project environment.
7. **Screenshots:** evidence screenshots must be captured from the actual running app; the project pack intentionally does not include mock screenshots.

## 16. Completion checklist

- [x] Approved corpus preflight and quarantine boundary established.
- [x] Metadata enrichment completed for 27 approved documents; metadata scope validation passed.
- [x] Chunking QA passed: 319 parents, 661 children, 121 pages.
- [x] Dense and BM25 vectors generated/stored and verified.
- [x] PostgreSQL 17 and Qdrant storage verification passed.
- [x] Q50 hybrid candidate pool contains all three expected evidence items.
- [ ] Complete 50-question Stage 09 benchmark report captured.
- [ ] Final benchmark percentages and latency statistics inserted into this document.
- [ ] Streamlit launched in WSL and tested against live PostgreSQL/Qdrant.
- [ ] Genuine Overview/PostgreSQL/Qdrant screenshots captured.
- [ ] Infrastructure snapshot JSON exported and reviewed.
- [ ] Live DB DDL/schema appendix captured if required for submission.
- [ ] Git staged diff reviewed; commit created and pushed.

## 17. References within the project

- `processing_manifest.json` — source inventory, storage endpoints and pipeline settings.
- `data/processed/chunking_report.md` — chunk totals, QA and chunking decisions.
- `data/processed/embedding_storage_report.json` / Markdown — vector generation and storage validation.
- `data/processed/parents.json` and `children.json` — processed hierarchy and retrieval passages.
- `data/evaluation/sample_questions.json` — evaluation question set.
- `data/evaluation/reference/instructor_answer_key.json` — expected evidence references.
- `data/evaluation/retrieval/` — timestamped Stage 09 reports.
- `scripts/01_corpus_preflight.py` through `scripts/09_retrieval_baseline.py` — staged implementation.
- `app.py` — Streamlit engineering control room.

---

**Submission note:** This report is a technical implementation record, not a claim that all retrieval-quality targets have passed. Replace the pending benchmark fields after the complete 50-question evaluation and append the genuine runtime screenshots and snapshot artifact before final submission.
