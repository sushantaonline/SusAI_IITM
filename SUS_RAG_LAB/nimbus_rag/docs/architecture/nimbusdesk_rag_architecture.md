# NimbusDesk Advanced RAG — architecture views

Status: **conceptual baseline** for the local implementation. The PostgreSQL DDL and
Alembic migration have not yet been applied; the data model below is conceptual and
must be aligned with the final migration before implementation of persistence.

## 1. Data Flow Diagram (DFD — Level 1)

```mermaid
flowchart TD
    U[User / Support Agent]
    SRC[(Source PDFs)]
    INV[(data/source_reference/document_inventory.csv)]
    REF[(data/source_reference/reference_originals.json)]
    PREF[1. Source qualification and trust review]
    PARSE[2. PDF parsing and page preservation]
    META[3. Metadata extraction and validation]
    CHUNK[4. Parent-child chunking]
    EMB[5. Local embedding model<br/>MiniLM-L6-v2, 384 dimensions]
    PG[(PostgreSQL<br/>documents, text, metadata, chunks, audit)]
    QD[(Qdrant<br/>vectors and filter payloads)]
    QRY[6. Query and applicability filtering]
    CTX[7. Evidence and parent-context assembly]
    LLM[8. Answer generation<br/>OpenRouter: GPT-4o mini]
    ANS[Evidence-grounded answer<br/>with source/page citations]
    EVAL[Evaluation runner]
    KEY[(Instructor answer key<br/>evaluation only)]

    SRC --> PREF
    INV --> PREF
    REF -. parser-fidelity comparison only .-> PREF
    PREF -->|approved only| PARSE
    PREF -->|draft / unverified| HOLD[Quarantine / pending review]
    PARSE --> META --> CHUNK --> EMB
    PARSE --> PG
    META --> PG
    CHUNK --> PG
    EMB --> QD
    PG --> QRY
    QD --> QRY
    U --> QRY --> CTX --> LLM --> ANS
    ANS --> EVAL
    KEY -. expected outcomes; never indexed .-> EVAL
```

## 2. Control Flow Diagram (CFD)

```mermaid
flowchart TD
    A([Start]) --> B[Read processing_manifest.json]
    B --> C[Discover PDFs and calculate SHA-256]
    C --> D[Validate paths, counts, types and hashes against CSV]
    D --> E{Inventory matches?}
    E -->|No| H[Hold all affected sources; report mismatch]
    E -->|Yes| F[Extract preliminary PDF text locally]
    F --> G[Compare first-page status with inventory status]
    G --> I{Status conflict or extraction incomplete?}
    I -->|Yes| H
    I -->|No| J{Inventory says Approved?}
    J -->|Yes| K[Approved candidate]
    J -->|Draft / Unverified| L[Quarantine]
    K --> M[Flag prompt-like content for review; do not execute]
    M --> N[Write inventory, review and fidelity reports]
    L --> N
    H --> N
    N --> O{Any pending review or validation failure?}
    O -->|Yes| P([Stop before enrichment / embedding])
    O -->|No| Q[Only approved records may enter later ingestion stages]
    Q --> R([End preflight])
    P --> R
```

## 3. Conceptual data model

```mermaid
erDiagram
    INGESTION_RUN ||--o{ DOCUMENT : discovers
    DOCUMENT ||--o{ PARENT_CHUNK : groups
    PARENT_CHUNK ||--o{ CHILD_CHUNK : contains
    DOCUMENT ||--o{ QUARANTINE_RECORD : may_create
    INGESTION_RUN ||--o{ QUARANTINE_RECORD : records
    EVALUATION_RUN ||--o{ EVALUATION_RESULT : contains

    INGESTION_RUN {
      uuid ingestion_run_id PK
      string status
      datetime started_at
      datetime completed_at
    }
    DOCUMENT {
      uuid document_id PK
      string source_path
      string sha256
      string document_type
      string document_version
      int effective_year
      string region
      string plan
      string trust_status
    }
    PARENT_CHUNK {
      uuid parent_id PK
      uuid document_id FK
      int page_start
      int page_end
      text original_text
    }
    CHILD_CHUNK {
      uuid chunk_id PK
      uuid parent_id FK
      uuid document_id FK
      int page_start
      int page_end
      text original_text
      text search_text
    }
    QUARANTINE_RECORD {
      uuid quarantine_id PK
      uuid document_id FK
      string reason
      json evidence
    }
    EVALUATION_RUN {
      uuid evaluation_run_id PK
      string dataset_name
      datetime started_at
    }
    EVALUATION_RESULT {
      uuid evaluation_result_id PK
      uuid evaluation_run_id FK
      string question_id
      string outcome
      float latency_ms
    }
```

### Storage responsibilities

- **PostgreSQL:** canonical document identity, source hashes, metadata, text, parent-child
  relationships, trust decisions, ingestion audit and evaluation records.
- **Qdrant:** 384-dimensional child-chunk vectors plus filterable applicability metadata;
  `chunk_id` is the stable Qdrant point ID.
- **Reference originals:** comparison-only source material. It is not copied to PostgreSQL
  as RAG content, embedded, or upserted to Qdrant.
- **Instructor answer key:** evaluation-only. It is not a source document and is never indexed.

## 4. Key runtime model settings

- Answer model: `openai/gpt-4o-mini` via OpenRouter.
- Embedding model: `sentence-transformers/paraphrase-MiniLM-L6-v2` locally on CPU.
- Vector size: 384; Qdrant distance: Cosine; collection: `nimbusdesk_chunks`.
- Baseline retrieval: top-k 5, with applicability filters applied before vector search.

## 5. Current implementation boundary

The source-input preflight performs inventory/hash validation, preliminary PDF text extraction,
trust triage and advisory text comparison against the authoring originals. It does not parse
with LlamaParse, enrich metadata, create chunks, generate embeddings, execute SQL migrations,
create the Qdrant collection, or write to either database.
