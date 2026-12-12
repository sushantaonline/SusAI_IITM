# NimbusDesk RAG — Parser Selection Decision

**Decision:** Use **LlamaParse (Agentic tier) as the primary parser for table-heavy service agreements**; retain **pypdf as the fallback parser** when LlamaParse fails or the extraction quality checks do not pass.

**Decision date:** 26 November 2026  
**Evidence document:** `service_agreements/standard-sla-apac-2026.pdf`  
**Source SHA-256:** `3adb368a25edd29e21df3f86dfbaff6d259251919e54134ee0588684ad258f09`

## 1. Why this decision was made

The purpose of parsing in NimbusDesk is not simply to extract as many characters as possible. The parsed content must preserve the meaning and relationships in the source so that downstream chunking, retrieval and answer generation can use the correct evidence.

The tested SLA contains important tables: response-time targets, downtime eligibility and exclusions, credit treatment, and timestamp definitions. In the comparison:

- **LlamaParse retained the tables as Markdown tables**, keeping headers, rows and values explicitly associated.
- **pypdf extracted the same general content but flattened tables into aligned text and whitespace**, making some column-to-value relationships less explicit.
- Both parsers preserved the tested key values, exclusions, negations and the section 4.2 continuation across pages. No substantive value mismatch was identified in the manual page-by-page review.

For a retrieval-augmented generation system, preserving structure is important. A response-time value detached from its priority label, or an exclusion detached from the event it applies to, can lead to incorrect retrieval or interpretation even when the individual words are present. LlamaParse's structured output gives the later chunking and retrieval stages a clearer representation of these relationships.

**We therefore accept the additional parsing time for this document type in exchange for better-preserved document structure.** The priority is reliable source interpretation and well-grounded answers, not maximum parsing speed.

## 2. Measured comparison

| Metric | pypdf | LlamaParse (Agentic) | Authoring reference |
|---|---:|---:|---:|
| Pages | 5 | 5 | 5 |
| Non-empty pages | 5 | 5 | 5 |
| Extracted characters | 15,651 | 13,849 | 12,767 |
| Elapsed time | 0.181 s | 7.551 s | — |

LlamaParse took approximately **41.7 times longer** than pypdf in this single-document test. This is an accepted trade-off for the tested table-heavy SLA layout, not a claim that LlamaParse should be used for every PDF regardless of its structure.

### Benchmark graph

The graph below compares elapsed parsing time and mean reference-token recall for this five-page test. It visualizes the speed trade-off and the equal measured recall; it does not represent RAG answer accuracy.

![NimbusDesk parser benchmark: elapsed time and mean reference-token recall](assets/parser_benchmark.svg)

### Reference-token recall

The comparison script calculated the following page-level reference-token recall values:

| Page | pypdf | LlamaParse |
|---:|---:|---:|
| 1 | 100.00% | 100.00% |
| 2 | 99.57% | 99.57% |
| 3 | 99.45% | 99.45% |
| 4 | 99.50% | 99.50% |
| 5 | 99.58% | 99.58% |
| **Mean of the five page values** | **99.62%** | **99.62%** |

**Important interpretation:** The measured mean reference-token recall is approximately **99.62% for both parsers**. It is a text-overlap diagnostic against the supplied authoring originals; it is not a semantic quality score, an end-user answer correctness score, or a probability that an answer will be correct. The matching recall values show that the decision is not based on LlamaParse extracting more reference words. The deciding advantage in this test is its clearer preservation of table structure and relationships.

## 3. What this result does—and does not—prove

This test supports the following conclusions for the tested SLA:

1. Both parsers extracted all five pages and achieved the same reported reference-token recall.
2. The manual review found no substantive mismatch in the key numeric values, exclusions, negations or cross-page continuation checked.
3. LlamaParse represented the tested tables more clearly, with explicit Markdown headers, rows and columns.
4. pypdf was substantially faster, so it remains a useful fallback and may be suitable for simpler documents.

This is one representative service-agreement document. It does **not** prove that LlamaParse will be better for every PDF family, nor does it establish a percentage for correct RAG answers. Support guides and other document layouts should be monitored through their own extraction-quality checks.

## 4. How much answer correctness can we claim?

**Current measured RAG answer correctness: not yet established.** The parser comparison does not contain a question-and-answer evaluation, so it would be misleading to say that NimbusDesk will answer 99.62% of questions correctly.

The defensible percentage from this experiment is:

> **99.62% mean reference-token recall for the five-page test document, for both pypdf and LlamaParse. This is extraction overlap—not answer accuracy.**

Actual answer correctness must be measured after ingestion and retrieval are implemented, using the project evaluation questions and their trusted reference answers. That evaluation should check factual correctness, evidence/citation support, applicability (such as region, plan and version), and whether the system correctly abstains when the corpus does not contain enough evidence. The measured result from that evaluation—not parser recall—will be the answer-accuracy percentage reported for NimbusDesk.

## 5. Operational decision and safeguards

- **Primary:** LlamaParse Agentic for the configured table-heavy service-agreement path.
- **Fallback:** pypdf when LlamaParse fails or when automated extraction-quality checks identify a problem requiring fallback.
- **Quality checks:** Check page coverage, empty pages, table structure, headings and numbering, exact identifiers and numeric values, negations/exclusions, and cross-page section continuity.
- **Do not run both parsers on every document by default.** Process each approved document with its configured primary parser; invoke the fallback only when required by failure or quality checks.
- **Do not let parser output bypass source trust controls.** Only approved source documents may proceed to enrichment, chunking, embedding and indexing. Quarantined or unverified material must remain excluded.
- **Keep the source PDF and extraction provenance.** Record the parser, parser tier, source hash, elapsed time and quality-check outcome so results can be traced and reproduced.

The current processing manifest already routes service agreements to LlamaParse first and pypdf as fallback. This comparison provides direct supporting evidence for that service-agreement choice. The configured support-guide route should continue to be validated against representative support-guide layouts as those documents are processed.

## 6. Evidence and project artifacts

The comparison was run for `service_agreements/standard-sla-apac-2026.pdf` using the same source SHA-256 for both parser outputs. The generated artifacts are stored under:

```text
data/extracted/parser_comparison/standard-sla-apac-2026/
├── pypdf_pages.json
├── llamaparse_pages.json
├── llamaparse_raw.json
├── comparison_report.json
└── comparison_report.md
```

The manual review described above was completed after inspecting the page outputs. It supersedes the provisional **“PENDING HUMAN REVIEW”** status in the automatically generated comparison report.

---

**Final decision:** For table-heavy NimbusDesk service agreements, choose LlamaParse as the primary parser because it preserves document structure more clearly for downstream retrieval and evidence-grounded answering. Accept the measured latency cost, retain pypdf as a quality-controlled fallback, and report answer correctness only after the RAG evaluation has been run.
