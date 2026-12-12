#!/usr/bin/env python3
"""NimbusDesk Stage 09: metadata-prefiltered dense + BM25 hybrid retrieval with RRF.

Pipeline:
  source-family metadata prefilter -> dense and BM25 prefetch -> Qdrant RRF
  -> source-family candidate allocation -> parent expansion -> BGE reranker
  -> source-diverse final Top-5 -> child and parent-context evidence evaluation.

This script is read-only against PostgreSQL and Qdrant. Stage 02 adds the BM25
vector schema and Stage 08 populates it before this stage can run.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "processing_manifest.json"
QUESTIONS_PATH = ROOT / "data/evaluation/sample_questions.json"
KEY_PATH = ROOT / "data/evaluation/reference/instructor_answer_key.json"
REPORT_DIR = ROOT / "data/evaluation/retrieval"
LOG_DIR = ROOT / "logs"

DENSE_MODEL_NAME = "sentence-transformers/paraphrase-MiniLM-L6-v2"
SPARSE_MODEL_NAME = "Qdrant/bm25"
RERANKER_NAME = "BAAI/bge-reranker-base"
DENSE_VECTOR_NAME = "dense"
SPARSE_VECTOR_NAME = "bm25"
VECTOR_DIMENSION = 384
COLLECTION = "nimbusdesk_chunks"
PG_SCHEMA = "nimbusdesk"

# Retrieve a broad dense/sparse candidate list for each source family, then rerank
# ten candidates per family. This is needed for exact procedural evidence that can
# rank below broad context passages in the technical-guide branch.
PREFETCH_K = 25
RRF_BRANCH_TOP_K = 15
CANDIDATES_PER_BRANCH = 10
RERANK_POOL_SIZE = 30
FINAL_TOP_K = 5
PARENT_CONTEXT_CHARS = 1000
RERANK_MAX_LENGTH = 384
RERANK_BATCH_SIZE = 8

BRANCH_QUERY_HINTS = {
    "access_policy": (
        "Find the applicable human account access and recovery policy evidence: "
        "identity verification, unverified administrator, reset eligibility, admin approval, "
        "waiting period and mandatory security controls."
    ),
    "sla": (
        "Find the applicable service level agreement evidence: P1 priority, first human response "
        "target, coverage, business hours, response clock and resolution guarantee."
    ),
    "support_guide": (
        "Find the exact product troubleshooting evidence: product and version, error code, cause, "
        "admin prerequisite or reauthorization, ordered diagnostic steps and exact command."
    ),
    "combined": "Find the most authoritative source passage that directly answers the question.",
}


def setup_logging() -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / "stage09_retrieval_baseline.log"
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    if not logger.handlers:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(formatter)
        logger.addHandler(stream)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    return log_path


def load_json(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"Required file missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env", override=False)
    except ImportError:
        logging.warning("python-dotenv not installed; using exported environment variables")


def pg_url(manifest: dict[str, Any]) -> str:
    from sqlalchemy import URL

    cfg = manifest.get("postgresql", {})
    host = os.getenv("NIMBUS_PG_HOST", cfg.get("host", "127.0.0.1"))
    port = int(os.getenv("NIMBUS_PG_PORT", str(cfg.get("port", 5433))))
    database = os.getenv("NIMBUS_PG_DB")
    username = os.getenv("NIMBUS_PG_USER")
    password = os.getenv("NIMBUS_PG_PASSWORD")
    missing = [name for name, value in (
        ("NIMBUS_PG_DB", database), ("NIMBUS_PG_USER", username),
        ("NIMBUS_PG_PASSWORD", password),
    ) if not value]
    if missing:
        raise RuntimeError("Missing .env settings: " + ", ".join(missing))
    if port == 5432:
        raise RuntimeError("Safety stop: Nimbus PostgreSQL must use port 5433, never FleetPlatform port 5432.")
    return URL.create(
        "postgresql+psycopg", username=username, password=password,
        host=host, port=port, database=database,
    ).render_as_string(hide_password=False)


def qdrant_client(manifest: dict[str, Any]):
    from qdrant_client import QdrantClient

    cfg = manifest.get("qdrant", {})
    url = os.getenv("NIMBUS_QDRANT_URL") or os.getenv("QDRANT_URL") or cfg.get("url", "http://127.0.0.1:6335")
    key = os.getenv("NIMBUS_QDRANT_API_KEY") or os.getenv("QDRANT_API_KEY") or None
    client = QdrantClient(url=url, api_key=key, timeout=60)
    info = client.get_collection(COLLECTION)
    dense_cfg = info.config.params.vectors
    dense = dense_cfg.get(DENSE_VECTOR_NAME) if isinstance(dense_cfg, dict) else None
    if dense is None or int(dense.size) != VECTOR_DIMENSION:
        client.close()
        raise RuntimeError(f"Qdrant dense vector {DENSE_VECTOR_NAME!r} must be {VECTOR_DIMENSION}-D; found {dense_cfg!r}")
    sparse_cfg = getattr(info.config.params, "sparse_vectors", None) or {}
    sparse = sparse_cfg.get(SPARSE_VECTOR_NAME) if isinstance(sparse_cfg, dict) else None
    modifier = str(getattr(sparse, "modifier", "")).split(".")[-1].lower() if sparse else ""
    if sparse is None or modifier != "idf":
        client.close()
        raise RuntimeError(
            f"Qdrant sparse vector {SPARSE_VECTOR_NAME!r} with IDF modifier is missing. "
            "Run Stage 02, then Stage 08, then Stage 03."
        )
    return client


def make_filter(context: dict[str, Any], year_override: int | None = None):
    """Build a conjunctive metadata prefilter for one compatible source family."""
    from qdrant_client.models import FieldCondition, Filter, MatchValue

    conditions = []
    for key in ("region", "plan", "product", "product_version", "document_type", "error_code"):
        value = context.get(key)
        if value is not None:
            conditions.append(FieldCondition(key=key, match=MatchValue(value=value)))
    # Every retrieval branch is explicitly restricted to approved indexed sources.
    conditions.append(FieldCondition(key="trust_status", match=MatchValue(value="approved")))
    year = year_override if year_override is not None else context.get("effective_year")
    if year is not None:
        conditions.append(FieldCondition(key="effective_year", match=MatchValue(value=int(year))))
    return Filter(must=conditions) if conditions else None


def retrieval_branch_contexts(context: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Split composite subscription+technical scope into policy, SLA and guide filters."""
    subscription_scope = any(context.get(key) is not None for key in ("region", "plan"))
    technical_scope = any(context.get(key) is not None for key in ("product", "product_version", "error_code"))
    if not (subscription_scope and technical_scope) or context.get("document_type") is not None:
        return [("combined", dict(context))]

    year = context.get("effective_year")
    subscription = {key: context[key] for key in ("region", "plan") if context.get(key) is not None}
    if year is not None:
        subscription["effective_year"] = year

    branches: list[tuple[str, dict[str, Any]]] = []
    if subscription:
        branches.extend([
            ("access_policy", {**subscription, "document_type": "access_policy"}),
            ("sla", {**subscription, "document_type": "sla"}),
        ])

    technical = {
        key: context[key]
        for key in ("product", "product_version", "error_code")
        if context.get(key) is not None
    }
    if year is not None:
        technical["effective_year"] = year
    technical["document_type"] = "support_guide"
    branches.append(("support_guide", technical))
    return branches


def make_branch_query(question: str, branch_name: str, branch_context: dict[str, Any]) -> str:
    """Add a restrained source-family focus without inventing question facts."""
    scope = ", ".join(f"{key}={value}" for key, value in sorted(branch_context.items()))
    hint = BRANCH_QUERY_HINTS.get(branch_name, BRANCH_QUERY_HINTS["combined"])
    return f"{question}\n\nRetrieval focus: {hint}\nApplicable metadata scope: {scope}."


def sparse_query_components(sparse_model: Any, query_text: str) -> tuple[list[int], list[float]]:
    """Build a true BM25 query vector, not a document/passage BM25 vector.

    FastEmbed's Qdrant/bm25 model exposes query_embed() for query terms
    (unit weights) and embed() for document-side BM25 term-frequency weights.
    """
    query_embed = getattr(sparse_model, "query_embed", None)
    if not callable(query_embed):
        raise RuntimeError(
            "The configured FastEmbed sparse model does not expose query_embed(); "
            "use a FastEmbed version supporting asymmetric Qdrant BM25 queries."
        )
    sparse_results = list(query_embed(query_text))
    if len(sparse_results) != 1:
        raise RuntimeError(
            f"Expected one BM25 query vector for one query string; received {len(sparse_results)}."
        )
    sparse = sparse_results[0]
    raw_indices = getattr(sparse, "indices", None)
    raw_values = getattr(sparse, "values", None)
    if raw_indices is None or raw_values is None:
        raise RuntimeError("FastEmbed BM25 query_embed returned an invalid sparse vector.")
    indices = [int(value) for value in raw_indices.tolist()]
    values = [float(value) for value in raw_values.tolist()]
    if not indices or len(indices) != len(values):
        raise RuntimeError("FastEmbed BM25 query vector is empty or has mismatched indices/values.")
    if len(set(indices)) != len(indices):
        raise RuntimeError("FastEmbed BM25 query vector contains duplicate indices.")
    return indices, values


def normalize_source(value: Any) -> str:
    return str(value or "").replace("\\", "/").strip().lower()


def normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def evidence_match(hit: dict[str, Any], evidence: dict[str, Any], include_parent: bool = False) -> bool:
    source = normalize_source(hit.get("source_file"))
    expected = normalize_source(evidence.get("source_file"))
    if source != expected and not source.endswith(expected) and not expected.endswith(source):
        return False

    pages = evidence.get("pages", [])
    quote = normalize_text(evidence.get("quote"))
    child_start = int(hit.get("page") or 0)
    child_end = int(hit.get("page_end") or child_start)
    child_page_match = not pages or any(child_start <= int(page) <= child_end for page in pages)
    if child_page_match and (not quote or quote in normalize_text(hit.get("original_text"))):
        return True
    if not include_parent:
        return False

    parent_text = normalize_text(hit.get("parent_text"))
    if not parent_text or (quote and quote not in parent_text):
        return False
    parent_start = int(hit.get("parent_page") or child_start)
    parent_end = int(hit.get("parent_page_end") or hit.get("parent_page") or child_end)
    return not pages or any(parent_start <= int(page) <= parent_end for page in pages)


def evidence_match_context(hit: dict[str, Any], evidence: dict[str, Any]) -> bool:
    return evidence_match(hit, evidence, include_parent=True)


def expand_parent(engine: Any, parent_table: Any, hit: dict[str, Any]) -> str | None:
    """Load the parent text and page span from the canonical PostgreSQL parent table."""
    if engine is None or parent_table is None:
        return None
    from sqlalchemy import select

    columns = {column.name: column for column in parent_table.columns}
    id_col = columns.get("parent_id")
    if id_col is None:
        id_col = columns.get("id")
    text_col = next((columns[name] for name in ("original_text", "content", "text", "body") if name in columns), None)
    if id_col is None or text_col is None or hit.get("parent_id") is None:
        return None
    raw_id = str(hit["parent_id"])
    if id_col.type.__class__.__name__.lower() == "uuid":
        try:
            parent_id: Any = uuid.UUID(raw_id)
        except (ValueError, TypeError):
            parent_id = uuid.uuid5(uuid.NAMESPACE_URL, f"nimbusdesk:{raw_id}")
    else:
        parent_id = raw_id

    selected = [text_col]
    page_col = columns.get("page")
    page_end_col = columns.get("page_end")
    if page_col is not None:
        selected.append(page_col)
    if page_end_col is not None:
        selected.append(page_end_col)
    with engine.connect() as connection:
        row = connection.execute(select(*selected).where(id_col == parent_id).limit(1)).first()
    if row is None or row[0] is None:
        return None

    offset = 1
    if page_col is not None:
        hit["parent_page"] = int(row[offset]) if row[offset] is not None else None
        offset += 1
    if page_end_col is not None:
        hit["parent_page_end"] = int(row[offset]) if row[offset] is not None else None
    return str(row[0])


def rerank_hits(
    question: str,
    hits: list[dict[str, Any]],
    reranker: Any,
    branch_queries: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Rerank each source-family candidate against that family's retrieval focus.

    Cross-Encoder scores from different query formulations are not assumed to be
    calibrated against one another. Final selection therefore uses within-branch
    ranks plus the original branch-local RRF rank (see choose_final_hits).
    """
    if not hits:
        return []
    branch_queries = branch_queries or {}
    pairs = []
    for hit in hits:
        child_text = str(hit.get("search_text") or hit.get("original_text") or "")
        parent_text = str(hit.get("parent_text") or "")[:PARENT_CONTEXT_CHARS]
        candidate_text = child_text
        if parent_text.strip() and parent_text.strip() != child_text.strip():
            candidate_text += "\n\nLogical parent context:\n" + parent_text
            hit["rerank_context_used"] = True
        else:
            hit["rerank_context_used"] = False
        branch_name = str(hit.get("retrieval_branch") or "combined")
        rerank_query = branch_queries.get(branch_name, question)
        hit["rerank_query_focus"] = BRANCH_QUERY_HINTS.get(branch_name, BRANCH_QUERY_HINTS["combined"])
        pairs.append((rerank_query, candidate_text))

    scores = reranker.predict(pairs, batch_size=RERANK_BATCH_SIZE, show_progress_bar=False)
    for hit, score in zip(hits, scores, strict=True):
        hit["rerank_score"] = float(score)
    return list(hits)


def choose_final_hits(reranked_hits: list[dict[str, Any]], branch_names: list[str]) -> list[dict[str, Any]]:
    """Select source-diverse Top-5 using branch-local reranker and RRF ranks.

    Each composite source family gets one guaranteed slot. Additional slots are
    filled with a second rank-fusion over (a) within-family Cross-Encoder rank and
    (b) within-family Qdrant RRF rank. This avoids comparing raw Cross-Encoder
    scores generated from different family-specific queries.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for hit in reranked_hits:
        branch = str(hit.get("retrieval_branch") or "combined")
        grouped.setdefault(branch, []).append(hit)

    ranked: list[dict[str, Any]] = []
    for branch in branch_names or list(grouped):
        family_hits = sorted(
            grouped.get(branch, []),
            key=lambda item: item.get("rerank_score", float("-inf")),
            reverse=True,
        )
        for rerank_rank, hit in enumerate(family_hits, start=1):
            rrf_rank = max(1, int(hit.get("rrf_rank") or RRF_BRANCH_TOP_K))
            hit["branch_rerank_rank"] = rerank_rank
            # Equal-weight RRF of the original hybrid rank and family-local rerank rank.
            hit["final_selection_score"] = (1.0 / (60 + rerank_rank)) + (1.0 / (60 + rrf_rank))
            ranked.append(hit)

    selected: list[dict[str, Any]] = []
    selected_ids: set[str] = set()
    # Guarantee one result from every requested source family before filling remaining slots.
    for branch in branch_names:
        family = [hit for hit in ranked if hit.get("retrieval_branch") == branch]
        if family and len(selected) < FINAL_TOP_K:
            best = max(family, key=lambda item: item["final_selection_score"])
            chunk_id = str(best.get("chunk_id"))
            if chunk_id not in selected_ids:
                selected.append(best)
                selected_ids.add(chunk_id)

    remaining = sorted(ranked, key=lambda item: item["final_selection_score"], reverse=True)
    for hit in remaining:
        chunk_id = str(hit.get("chunk_id"))
        if chunk_id not in selected_ids:
            selected.append(hit)
            selected_ids.add(chunk_id)
        if len(selected) >= FINAL_TOP_K:
            break
    return sorted(selected[:FINAL_TOP_K], key=lambda item: item["final_selection_score"], reverse=True)


def _payload_to_hit(point: Any, branch_name: str, rrf_rank: int) -> dict[str, Any]:
    payload = point.payload or {}
    hit = {key: payload.get(key) for key in (
        "chunk_id", "parent_id", "source_file", "source_path", "page", "page_end",
        "section", "document_type", "document_version", "effective_year", "region",
        "plan", "product", "product_version", "error_code", "trust_status",
        "original_text", "search_text",
    )}
    hit["rrf_score"] = float(point.score)
    hit["rrf_rank"] = rrf_rank
    hit["retrieval_branch"] = branch_name
    return hit


def run_query(
    question: str,
    context: dict[str, Any],
    years: list[int] | None,
    dense_model: Any,
    sparse_model: Any,
    reranker: Any,
    client: Any,
    engine: Any,
    parent_table: Any,
) -> list[dict[str, Any]]:
    """Run branch-prefiltered Dense + BM25 retrieval, RRF fusion and BGE reranking."""
    from qdrant_client import models

    runs = []
    years_to_run = years or [None]
    for year in years_to_run:
        branch_specs = retrieval_branch_contexts(context)
        branch_results: list[dict[str, Any]] = []
        branch_queries: dict[str, str] = {}
        all_candidates: list[dict[str, Any]] = []
        overflow_candidates: list[dict[str, Any]] = []
        retrieval_started = time.perf_counter()
        embedding_ms = 0.0
        qdrant_ms = 0.0

        for branch_name, branch_context in branch_specs:
            query_text = make_branch_query(question, branch_name, branch_context)
            branch_queries[branch_name] = query_text
            started = time.perf_counter()
            dense_query = dense_model.encode(
                [query_text], convert_to_numpy=True, show_progress_bar=False
            )[0].tolist()
            sparse_indices, sparse_values = sparse_query_components(sparse_model, query_text)
            embedding_ms += (time.perf_counter() - started) * 1000
            sparse_query = models.SparseVector(indices=sparse_indices, values=sparse_values)
            branch_filter = make_filter(branch_context, year)
            prefetches = [
                models.Prefetch(
                    query=dense_query,
                    using=DENSE_VECTOR_NAME,
                    filter=branch_filter,
                    limit=PREFETCH_K,
                ),
                models.Prefetch(
                    query=sparse_query,
                    using=SPARSE_VECTOR_NAME,
                    filter=branch_filter,
                    limit=PREFETCH_K,
                ),
            ]
            qdrant_started = time.perf_counter()
            response = client.query_points(
                collection_name=COLLECTION,
                prefetch=prefetches,
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                limit=RRF_BRANCH_TOP_K,
                with_payload=True,
                with_vectors=False,
            )
            qdrant_ms += (time.perf_counter() - qdrant_started) * 1000

            branch_hits = [
                _payload_to_hit(point, branch_name, rank)
                for rank, point in enumerate(response.points, start=1)
            ]
            branch_target = RERANK_POOL_SIZE if len(branch_specs) == 1 else CANDIDATES_PER_BRANCH
            selected_branch_hits = branch_hits[:branch_target]
            overflow_candidates.extend(branch_hits[branch_target:])
            branch_results.append({
                "name": branch_name,
                "query_focus": BRANCH_QUERY_HINTS.get(branch_name, BRANCH_QUERY_HINTS["combined"]),
                "prefetch_k_per_retriever": PREFETCH_K,
                "rrf_result_count": len(branch_hits),
                "rerank_candidate_count": len(selected_branch_hits),
                "candidate_preview": [
                    {
                        "rank": hit["rrf_rank"],
                        "chunk_id": hit.get("chunk_id"),
                        "source_file": hit.get("source_file"),
                        "page": hit.get("page"),
                        "section": hit.get("section"),
                        "rrf_score": hit["rrf_score"],
                    }
                    for hit in branch_hits
                ],
            })
            all_candidates.extend(selected_branch_hits)

        # If a source family yields fewer than its allocation, fill from remaining
        # branch candidates. Each branch has its own prefilter and RRF list; overflow
        # candidates only fill unoccupied slots and never replace a family's reserved hits.
        if len(all_candidates) < RERANK_POOL_SIZE and overflow_candidates:
            for candidate in overflow_candidates:
                all_candidates.append(candidate)
                if len(all_candidates) >= RERANK_POOL_SIZE:
                    break

        # Composite queries reserve ten candidates per source family (30 total).
        # This keeps lower-ranked exact procedural evidence in the reranker pool.
        deduped: dict[str, dict[str, Any]] = {}
        for candidate in all_candidates:
            deduped[str(candidate.get("chunk_id"))] = candidate
        candidate_pool = list(deduped.values())[:RERANK_POOL_SIZE]

        for hit in candidate_pool:
            hit["parent_text"] = expand_parent(engine, parent_table, hit)
        retrieval_latency_ms = (time.perf_counter() - retrieval_started) * 1000

        rerank_started = time.perf_counter()
        reranked = rerank_hits(question, candidate_pool, reranker, branch_queries)
        rerank_ms = (time.perf_counter() - rerank_started) * 1000
        branch_names = [name for name, _ in branch_specs]
        final_hits = choose_final_hits(reranked, branch_names)

        runs.append({
            "year_filter": year,
            "retrieval_strategy": "metadata_prefiltered_dense_bm25_rrf",
            "fusion": "Qdrant RRF",
            "sparse_model": SPARSE_MODEL_NAME,
            "branch_count": len(branch_specs),
            "retrieval_latency_ms": round(retrieval_latency_ms, 2),
            "query_embedding_latency_ms": round(embedding_ms, 2),
            "qdrant_prefetch_fusion_latency_ms": round(qdrant_ms, 2),
            "rerank_latency_ms": round(rerank_ms, 2),
            "rerank_candidate_pool_count": len(candidate_pool),
            "rerank_pool_target": RERANK_POOL_SIZE,
            "final_top_k": FINAL_TOP_K,
            "retrieval_branches": branch_results,
            "hybrid_hits": candidate_pool,
            "reranked_hits": reranked,
            "hits": final_hits,
        })
    return runs


def self_test() -> None:
    assert normalize_source("access_policies\\access-policy-2026.pdf") == "access_policies/access-policy-2026.pdf"
    assert evidence_match(
        {"source_file": "access_policies/access-policy-2026.pdf", "page": 1, "page_end": 2,
         "original_text": "The recovery waiting period is 4 hours after identity verification."},
        {"source_file": "access_policies/access-policy-2026.pdf", "pages": [2],
         "quote": "The recovery waiting period is 4 hours after identity verification."},
    )
    assert not evidence_match(
        {"source_file": "access_policies/access-policy-2026.pdf", "page": 1, "page_end": 1,
         "original_text": "Unrelated content."},
        {"source_file": "access_policies/access-policy-2026.pdf", "pages": [1], "quote": "Missing quote"},
    )
    context = {
        "effective_year": 2026, "region": "APAC", "plan": "Standard",
        "product": "SyncBridge", "product_version": "v2.1", "error_code": "E03",
    }
    branches = retrieval_branch_contexts(context)
    assert [name for name, _ in branches] == ["access_policy", "sla", "support_guide"]
    assert "region" not in branches[2][1] and branches[2][1]["error_code"] == "E03"
    assert branches[0][1]["document_type"] == "access_policy"
    assert branches[1][1]["document_type"] == "sla"
    assert "first human response target" in BRANCH_QUERY_HINTS["sla"]

    sample = [
        {"chunk_id": "a", "retrieval_branch": "access_policy", "rerank_score": 0.1},
        {"chunk_id": "b", "retrieval_branch": "sla", "rerank_score": 0.9},
        {"chunk_id": "c", "retrieval_branch": "support_guide", "rerank_score": 0.2},
        {"chunk_id": "d", "retrieval_branch": "sla", "rerank_score": 0.8},
    ]
    selected = choose_final_hits(sample, ["access_policy", "sla", "support_guide"])
    assert len(selected) == 4
    assert {hit["retrieval_branch"] for hit in selected} == {"access_policy", "sla", "support_guide"}
    assert all("final_selection_score" in hit for hit in selected)

    class DummyReranker:
        def __init__(self):
            self.pairs = None
        def predict(self, pairs, **_kwargs):
            self.pairs = pairs
            return [0.5] * len(pairs)

    dummy = DummyReranker()
    rerank_hits(
        "composite user question",
        [
            {"retrieval_branch": "access_policy", "search_text": "policy passage"},
            {"retrieval_branch": "sla", "search_text": "SLA passage"},
        ],
        dummy,
        {"access_policy": "policy-focused question", "sla": "SLA-focused question"},
    )
    assert dummy.pairs[0][0] == "policy-focused question"
    assert dummy.pairs[1][0] == "SLA-focused question"

    context_hit = {
        "source_file": "service_agreements/standard-sla-apac-2026.pdf",
        "page": 1, "page_end": 1, "original_text": "P1 target is 4 business hours.",
        "parent_page": 1, "parent_page_end": 1,
        "parent_text": "Business hours are Monday-Friday, 09:00-18:00 Singapore time.",
    }
    context_evidence = {
        "source_file": "service_agreements/standard-sla-apac-2026.pdf",
        "pages": [1], "quote": "Business hours are Monday-Friday",
    }
    assert not evidence_match(context_hit, context_evidence)
    assert evidence_match_context(context_hit, context_evidence)

    class DummySparseQueryModel:
        def query_embed(self, query_text):
            assert query_text == "E03 expired authorization"
            import numpy as np
            from types import SimpleNamespace
            return iter([SimpleNamespace(indices=np.asarray([11, 22]), values=np.asarray([1, 1]))])

        def embed(self, *_args, **_kwargs):
            raise AssertionError("BM25 query path must use query_embed(), not document embed().")

    sparse_indices, sparse_values = sparse_query_components(
        DummySparseQueryModel(), "E03 expired authorization"
    )
    assert sparse_indices == [11, 22] and sparse_values == [1.0, 1.0]
    print("Stage-09 self-test: PASS (source-family prefilters, asymmetric BM25 query embedding, RRF, branch-focused reranking, branch-local rank fusion, parent-context evidence)")


def preflight(manifest: dict[str, Any], questions: list[dict[str, Any]], answer_key: dict[str, Any]) -> None:
    from sqlalchemy import MetaData, create_engine, inspect

    client = qdrant_client(manifest)
    engine = create_engine(pg_url(manifest), pool_pre_ping=True)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names(schema=PG_SCHEMA))
        missing = {"parents", "children"} - tables
        if missing:
            raise RuntimeError(f"Missing {PG_SCHEMA} tables: {sorted(missing)}")
        metadata = MetaData(schema=PG_SCHEMA)
        metadata.reflect(bind=engine, schema=PG_SCHEMA, only=["parents"])
        if metadata.tables.get(f"{PG_SCHEMA}.parents") is None:
            raise RuntimeError("Could not reflect nimbusdesk.parents")
        question_ids = {item.get("id") for item in questions}
        answer_ids = {item.get("id") for item in answer_key.get("answers", [])}
        if not question_ids <= answer_ids:
            raise RuntimeError(f"Question IDs missing answer-key entries: {sorted(question_ids-answer_ids)}")
        print(f"PostgreSQL preflight: PASS ({PG_SCHEMA}.parents reflected)")
        print(f"Qdrant preflight: PASS ({COLLECTION}; dense={DENSE_VECTOR_NAME}/{VECTOR_DIMENSION}-D; sparse={SPARSE_VECTOR_NAME}/IDF)")
        print(f"Evaluation files: PASS ({len(questions)} questions; answer-key entries matched)")
        print("Preflight only: no embeddings, reranking, or database/vector writes.")
    finally:
        engine.dispose()
        client.close()


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", help="Run one question by ID, e.g. Q50")
    parser.add_argument("--preflight-only", action="store_true", help="Verify files, databases and vector schema only")
    parser.add_argument("--self-test", action="store_true", help="Run offline tests and exit")
    parser.add_argument("--limit", type=int, help="Run first N questions")
    args = parser.parse_args()
    log_path = setup_logging()
    if args.self_test:
        self_test()
        return 0

    logging.info("Stage 09 metadata-prefiltered Dense + BM25 RRF retrieval starting")
    manifest = load_json(MANIFEST_PATH)
    questions = load_json(QUESTIONS_PATH)["questions"]
    key = load_json(KEY_PATH)
    key_by_id = {item["id"]: item for item in key.get("answers", [])}
    if args.question:
        questions = [item for item in questions if item.get("id") == args.question]
        if not questions:
            raise ValueError(f"Unknown question ID: {args.question}")
    if args.limit:
        if args.limit < 1:
            parser.error("--limit must be >= 1")
        questions = questions[:args.limit]
    if not questions:
        raise RuntimeError("No evaluation questions selected.")
    if args.preflight_only:
        preflight(manifest, questions, key)
        return 0

    from sentence_transformers import CrossEncoder, SentenceTransformer
    from fastembed import SparseTextEmbedding
    from sqlalchemy import MetaData, create_engine

    logging.info("Loading dense query model: %s", DENSE_MODEL_NAME)
    dense_model = SentenceTransformer(DENSE_MODEL_NAME, device="cpu")
    if dense_model.get_sentence_embedding_dimension() != VECTOR_DIMENSION:
        raise RuntimeError(f"Dense query model dimension must be {VECTOR_DIMENSION}.")
    logging.info("Loading sparse query model: %s", SPARSE_MODEL_NAME)
    sparse_model = SparseTextEmbedding(model_name=SPARSE_MODEL_NAME)
    logging.info("Loading reranker: %s", RERANKER_NAME)
    reranker = CrossEncoder(RERANKER_NAME, device="cpu")
    # Bound the Cross-Encoder sequence length to keep CPU latency predictable.
    reranker.max_length = RERANK_MAX_LENGTH

    client = qdrant_client(manifest)
    engine = create_engine(pg_url(manifest), pool_pre_ping=True)
    metadata = MetaData(schema=PG_SCHEMA)
    metadata.reflect(bind=engine, schema=PG_SCHEMA, only=["parents"])
    parent_table = metadata.tables.get(f"{PG_SCHEMA}.parents")

    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(ZoneInfo("Asia/Kolkata"))
    report: dict[str, Any] = {
        "generated_at_utc": now_utc.isoformat(),
        "generated_at_local": now_local.isoformat(),
        "timezone": "Asia/Kolkata",
        "dense_model": DENSE_MODEL_NAME,
        "sparse_model": SPARSE_MODEL_NAME,
        "reranker": RERANKER_NAME,
        "reranker_max_length": RERANK_MAX_LENGTH,
        "fusion": "Qdrant RRF",
        "prefilter_strategy": "source-family-specific metadata filters applied to both dense and sparse prefetches",
        "prefetch_k_per_retriever": PREFETCH_K,
        "rrf_branch_top_k": RRF_BRANCH_TOP_K,
        "rerank_pool_size": RERANK_POOL_SIZE,
        "final_top_k": FINAL_TOP_K,
        "questions": [],
    }

    total_evidence = 0
    hybrid_child_hits = 0
    hybrid_context_hits = 0
    reranked_child_hits = 0
    reranked_context_hits = 0
    total_latencies: list[float] = []
    retrieval_latencies: list[float] = []
    rerank_latencies: list[float] = []

    try:
        for question_item in questions:
            question_id = question_item["id"]
            context = question_item.get("context", {})
            compare_years = context.get("compare_years")
            question_started = time.perf_counter()
            runs = run_query(
                question_item["question"], context, compare_years,
                dense_model, sparse_model, reranker, client, engine, parent_table,
            )
            elapsed_ms = (time.perf_counter() - question_started) * 1000
            total_latencies.append(elapsed_ms)
            retrieval_ms = sum(run["retrieval_latency_ms"] for run in runs)
            rerank_ms = sum(run["rerank_latency_ms"] for run in runs)
            retrieval_latencies.append(retrieval_ms)
            rerank_latencies.append(rerank_ms)

            expected = key_by_id.get(question_id, {})
            evidence_list = expected.get("evidence", [])
            candidate_hits = [hit for run in runs for hit in run["hybrid_hits"]]
            final_hits = [hit for run in runs for hit in run["hits"]]
            checks = []
            for evidence in evidence_list:
                candidate_child = any(evidence_match(hit, evidence) for hit in candidate_hits)
                candidate_context = any(evidence_match_context(hit, evidence) for hit in candidate_hits)
                final_child = any(evidence_match(hit, evidence) for hit in final_hits)
                final_context = any(evidence_match_context(hit, evidence) for hit in final_hits)
                total_evidence += 1
                hybrid_child_hits += int(candidate_child)
                hybrid_context_hits += int(candidate_context)
                reranked_child_hits += int(final_child)
                reranked_context_hits += int(final_context)
                checks.append({
                    "source_file": evidence.get("source_file"),
                    "pages": evidence.get("pages"),
                    "quote": evidence.get("quote"),
                    "hybrid_child_recall_at_pool": candidate_child,
                    "hybrid_parent_context_recall_at_pool": candidate_context,
                    "reranked_child_recall_at_5": final_child,
                    "reranked_parent_context_recall_at_5": final_context,
                })

            report["questions"].append({
                "id": question_id,
                "question": question_item["question"],
                "context": context,
                "expected_behavior": expected.get("expected_behavior"),
                "total_latency_ms": round(elapsed_ms, 2),
                "retrieval_latency_ms": round(retrieval_ms, 2),
                "rerank_latency_ms": round(rerank_ms, 2),
                "evidence_checks": checks,
                "runs": runs,
            })
            logging.info(
                "%s | total=%.1f ms | retrieve=%.1f ms | rerank=%.1f ms | hybrid child/context=%d/%d | final child/context=%d/%d",
                question_id, elapsed_ms, retrieval_ms, rerank_ms,
                sum(item["hybrid_child_recall_at_pool"] for item in checks),
                sum(item["hybrid_parent_context_recall_at_pool"] for item in checks),
                sum(item["reranked_child_recall_at_5"] for item in checks),
                sum(item["reranked_parent_context_recall_at_5"] for item in checks),
            )

        summary = {
            "question_count": len(questions),
            "evidence_total": total_evidence,
            "hybrid_child_recall_at_pool": round(hybrid_child_hits / total_evidence, 4) if total_evidence else None,
            "hybrid_child_evidence_hits": hybrid_child_hits,
            "hybrid_parent_context_recall_at_pool": round(hybrid_context_hits / total_evidence, 4) if total_evidence else None,
            "hybrid_parent_context_evidence_hits": hybrid_context_hits,
            "reranked_child_recall_at_5": round(reranked_child_hits / total_evidence, 4) if total_evidence else None,
            "reranked_child_evidence_hits": reranked_child_hits,
            "reranked_parent_context_recall_at_5": round(reranked_context_hits / total_evidence, 4) if total_evidence else None,
            "reranked_parent_context_evidence_hits": reranked_context_hits,
            "mean_total_latency_ms": round(sum(total_latencies) / len(total_latencies), 2),
            "mean_retrieval_latency_ms": round(sum(retrieval_latencies) / len(retrieval_latencies), 2),
            "mean_rerank_latency_ms": round(sum(rerank_latencies) / len(rerank_latencies), 2),
            "p95_total_latency_ms": round(sorted(total_latencies)[max(0, math.ceil(0.95 * len(total_latencies)) - 1)], 2),
            "prefetch_k_per_retriever": PREFETCH_K,
            "rrf_branch_top_k": RRF_BRANCH_TOP_K,
            "rerank_pool_size": RERANK_POOL_SIZE,
            "final_top_k": FINAL_TOP_K,
            "fusion": "Qdrant RRF",
        }
        report["summary"] = summary
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = now_local.strftime("%Y%m%d_%H%M%S")
        json_path = REPORT_DIR / f"stage09_hybrid_rrf_{stamp}.json"
        markdown_path = REPORT_DIR / f"stage09_hybrid_rrf_{stamp}.md"
        json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        markdown = [
            "# NimbusDesk Stage 09 — Metadata-Prefiltered Dense + BM25 + RRF", "",
            f"- Generated IST: `{report['generated_at_local']}`",
            f"- Dense model: `{DENSE_MODEL_NAME}`",
            f"- Sparse model: `{SPARSE_MODEL_NAME}`",
            f"- Reranker: `{RERANKER_NAME}` (max length {RERANK_MAX_LENGTH})",
            f"- Fusion: **Qdrant RRF**",
            f"- Questions: **{len(questions)}**",
            f"- Hybrid child Recall@pool: **{summary['hybrid_child_recall_at_pool']:.1%}** ({hybrid_child_hits}/{total_evidence})",
            f"- Hybrid parent-context Recall@pool: **{summary['hybrid_parent_context_recall_at_pool']:.1%}** ({hybrid_context_hits}/{total_evidence})",
            f"- Reranked child Recall@5: **{summary['reranked_child_recall_at_5']:.1%}** ({reranked_child_hits}/{total_evidence})",
            f"- Reranked parent-context Recall@5: **{summary['reranked_parent_context_recall_at_5']:.1%}** ({reranked_context_hits}/{total_evidence})",
            f"- Mean retrieval latency: **{summary['mean_retrieval_latency_ms']} ms**",
            f"- Mean reranking latency: **{summary['mean_rerank_latency_ms']} ms**",
            f"- Mean total latency: **{summary['mean_total_latency_ms']} ms**",
            f"- P95 total latency: **{summary['p95_total_latency_ms']} ms**", "",
            "## Per-question evidence results", "",
            "| ID | Hybrid child/pool | Hybrid context/pool | Final child/5 | Final context/5 | Retrieval ms | Rerank ms |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for item in report["questions"]:
            checks = item["evidence_checks"]
            denom = len(checks)
            markdown.append(
                f"| {item['id']} | {sum(x['hybrid_child_recall_at_pool'] for x in checks)}/{denom} "
                f"| {sum(x['hybrid_parent_context_recall_at_pool'] for x in checks)}/{denom} "
                f"| {sum(x['reranked_child_recall_at_5'] for x in checks)}/{denom} "
                f"| {sum(x['reranked_parent_context_recall_at_5'] for x in checks)}/{denom} "
                f"| {item['retrieval_latency_ms']} | {item['rerank_latency_ms']} |"
            )
        markdown.extend([
            "", "## Retrieval design", "",
            "Each compatible source-family filter is applied to both dense and BM25 prefetches before fusion. "
            "Qdrant RRF merges the dense and sparse ranked lists. Composite subscription + technical questions "
            "allocate reranker candidates per family and preserve one final result from each available family. "
            "Parent-context evidence is measured separately from strict child-passage evidence.", "",
        ])
        markdown_path.write_text("\n".join(markdown), encoding="utf-8")
        logging.info(
            "Stage 09 hybrid RRF completed | child pool recall=%s (%d/%d) | final context recall=%s (%d/%d) | mean total=%.1f ms",
            summary["hybrid_child_recall_at_pool"], hybrid_child_hits, total_evidence,
            summary["reranked_parent_context_recall_at_5"], reranked_context_hits, total_evidence,
            summary["mean_total_latency_ms"],
        )
        logging.info("JSON report: %s", json_path)
        logging.info("Markdown report: %s", markdown_path)
        logging.info("Log: %s", log_path)
    finally:
        engine.dispose()
        client.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        logging.exception("Stage 09 hybrid RRF retrieval failed")
        raise SystemExit(1)
