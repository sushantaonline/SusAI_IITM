# NimbusDesk Advanced RAG — Final Stage 09 Benchmark Analysis

**Source report:** `Final_stage09_hybrid_rrf_20261127_205102.json`  
**Generated locally:** 2026-11-27T20:51:02.920244+05:30 (Asia/Kolkata)  
**Dataset:** 50 questions · 86 expected evidence references  
**Status:** Final benchmark analysed; results are evidence-retrieval metrics, not answer-generation accuracy.

## 1. Executive result

The complete Stage 09 run used metadata-prefiltered hybrid retrieval (MiniLM dense + FastEmbed BM25), Qdrant Reciprocal Rank Fusion (RRF), PostgreSQL logical-parent expansion, and the BGE Cross-Encoder reranker.

The hybrid candidate pool recovered **71/86 (82.56%)** expected evidence references when expanded parent context is considered. After reranking and the final Top-5 cut-off, **52/86 (60.47%)** references remained available in final child-plus-parent context.

This means retrieval candidate generation was materially stronger than final ranking. The reranker/final Top-5 stage did not preserve every relevant item found earlier. That is a valid engineering finding, not a reason to present the benchmark as a perfect result.

## 2. Headline metrics

| Measure | Evidence hits | Recall |
|---|---:|---:|
| Hybrid child Recall@pool | 68/86 | **79.07%** |
| Hybrid parent-context Recall@pool | 71/86 | **82.56%** |
| Final child Recall@5 | 44/86 | **51.16%** |
| Final parent-context Recall@5 | 52/86 | **60.47%** |

**Interpretation:** Parent-context expansion adds 3 evidence hits at the candidate stage and 8 additional hits in the final Top-5. It is therefore important to report child-only and parent-context metrics separately.

The parent-context candidate pool contained 19 more gold references than the final Top-5. This is the measured candidate-to-final ranking loss.

## 3. Question-level coverage

There were 48 questions with at least one explicit evidence reference. The other 2 had no evidence references and are not included in evidence-recall denominators.

| Coverage state | Hybrid parent-context pool | Final parent-context Top-5 |
|---|---:|---:|
| All references found | 37/48 (77.1%) | 24/48 (50.0%) |
| Some, but not all references found | 3/48 (6.2%) | 8/48 (16.7%) |
| No references found | 8/48 (16.7%) | 16/48 (33.3%) |

The test set's expected-behaviour labels are: `clarify`: 1, `insufficient_evidence`: 4, `partial_evidence`: 1, `retrieve`: 44. The report does not calculate a separate abstention precision/recall or classification accuracy, so no abstention score is claimed.

## 4. Recall by source family

| Source family | Evidence refs | Hybrid child | Hybrid context | Final child | Final context |
|---|---:|---:|---:|---:|---:|
| Access policy | 17 | 11/17 (64.7%) | 11/17 (64.7%) | 5/17 (29.4%) | 5/17 (29.4%) |
| SLA | 32 | 30/32 (93.8%) | 31/32 (96.9%) | 22/32 (68.8%) | 28/32 (87.5%) |
| Support guide | 26 | 22/26 (84.6%) | 23/26 (88.5%) | 13/26 (50.0%) | 15/26 (57.7%) |
| Internal memo | 11 | 5/11 (45.5%) | 6/11 (54.5%) | 4/11 (36.4%) | 4/11 (36.4%) |

The SLA evidence has the strongest final parent-context recall in this run. Access-policy evidence has the largest relative gap between candidate retrieval and final Top-5 coverage. These are observations from this dataset and configuration, not universal claims about the techniques.

## 5. Latency and compute profile

| Latency measure | Result |
|---|---:|
| Mean total per question | 17.07 s |
| Median total per question | 15.68 s |
| P95 total per question (report method) | 34.57 s |
| Maximum total per question | 49.84 s |
| Mean retrieval stage | 0.248 s |
| Mean reranking stage | 16.82 s |
| Sum of reported per-question total latency | 14.22 minutes |
| Reranking share of mean total latency | 98.5% |

The BGE Cross-Encoder on CPU dominates the measured latency (approximately 98.5% of mean total time). Dense/BM25 prefetch and RRF retrieval are comparatively fast. The benchmark therefore makes ranking quality and CPU cost visible together.

## 6. Techniques used and what each contributes

1. **Metadata prefiltering:** applies applicability constraints (document type, region, plan, year, product, version, error code, approved trust status) before vector ranking. Composite questions are separated into compatible source families rather than AND-ing mutually incompatible metadata onto one document.
2. **Dense semantic retrieval:** `sentence-transformers/paraphrase-MiniLM-L6-v2` produces 384-dimensional embeddings, which retrieve conceptually related passages even where the wording differs.
3. **Sparse BM25 retrieval:** FastEmbed `Qdrant/bm25` adds lexical matching for exact terms, identifiers, error codes and command tokens.
4. **Reciprocal Rank Fusion:** Qdrant fuses the dense and sparse result rankings. RRF combines ranks instead of directly comparing the two retrievers' differently scaled raw scores.
5. **Parent-context expansion:** a child result is connected to its logical parent from PostgreSQL. This recovers context that may sit next to the precise child passage, including the table meaning or related conditions.
6. **Cross-Encoder reranking:** `BAAI/bge-reranker-base` scores question/candidate pairs after retrieval. The final Top-5 is a constrained output, so evidence can be present in the larger pool and still be excluded at this stage.
7. **Evidence-based evaluation:** 86 source/page/quote references are checked at both child and parent-context levels. This keeps strict passage evidence distinct from context-supported evidence.

## 7. Learning and engineering conclusions

- A successful storage test proves that data and vectors are present; it does not prove retrieval quality.
- Dense retrieval alone is not a sufficient test for exact identifiers and operational tokens. Hybrid lexical + semantic retrieval was implemented and measured.
- Composite metadata scope requires source-family-aware filtering. Region/plan filters belong to access policy and SLA records, while product/version/error-code filters belong to the matching support guide.
- RRF improved the retrieval architecture by combining dense and BM25 rankings, but a high candidate-pool recall does not guarantee a high final Top-5 recall.
- Parent context improved evidence coverage and must remain visible in both evaluation and user interfaces.
- Reranker latency is a first-class engineering trade-off on CPU. The benchmark shows why retrieval latency alone would be misleading.
- Honest reporting includes the misses, runtime cost and known limitations. The 60.47% final parent-context Recall@5 is the measured result for this corpus, question set, model configuration and Top-5 policy; it is not generalized beyond that scope.

## 8. Reproducibility and artifact record

- Dataset: `data/evaluation/sample_questions.json` (50 questions).
- Exact result: `data/evaluation/retrieval/Final_stage09_hybrid_rrf_20261127_205102.json`.
- Per-question table: `data/evaluation/retrieval/stage09_question_metrics_20261127.csv`.
- Dense model: `sentence-transformers/paraphrase-MiniLM-L6-v2`.
- Sparse model: `Qdrant/bm25`.
- Fusion: `Qdrant RRF`.
- Reranker: `BAAI/bge-reranker-base`.
- Prefetch per retriever: 25.
- RRF branch Top-K: 15.
- Rerank pool: 30.
- Final Top-K: 5.

This report does not claim answer-generation accuracy, end-user acceptance, production throughput, multi-user concurrency, or an abstention classification score. The current measured application is the retrieval/evidence layer.
