"""Load and cross-check the instructor-supplied document inventory and references.

The CSV is treated as source qualification metadata, not as content to ingest.
The reference-originals JSON is used only to validate page coverage and later
parser fidelity; its text is never fed into the RAG index.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any


class SourceRegistryError(ValueError):
    """Raised when source registry or reference-only assets are invalid."""


REQUIRED_COLUMNS = {
    "path", "title", "doc_id", "type", "version", "year", "region", "plan",
    "product", "product_version", "status", "pages", "word_count", "sha256",
}
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)


def normalize_source_path(value: str) -> str:
    """Normalize relative paths to the POSIX form used by the manifest."""
    return value.strip().replace("\\", "/")


def load_document_inventory(path: Path) -> dict[str, dict[str, Any]]:
    """Load the CSV inventory, validating required fields and unique paths."""
    if not path.is_file():
        raise SourceRegistryError(
            f"Document inventory CSV not found: {path}. "
            "Place it at data/source_reference/document_inventory.csv."
        )

    records: dict[str, dict[str, Any]] = {}
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.DictReader(csv_file)
            columns = set(reader.fieldnames or [])
            missing = sorted(REQUIRED_COLUMNS - columns)
            if missing:
                raise SourceRegistryError(
                    "document_inventory.csv is missing columns: " + ", ".join(missing)
                )

            for line_number, raw in enumerate(reader, start=2):
                source_path = normalize_source_path(raw.get("path", ""))
                if not source_path:
                    raise SourceRegistryError(f"Blank source path at CSV line {line_number}.")
                path_parts = Path(source_path).parts
                if Path(source_path).is_absolute() or ".." in path_parts or not source_path.lower().endswith(".pdf"):
                    raise SourceRegistryError(
                        f"Unsafe or non-PDF source path at CSV line {line_number}: {source_path}"
                    )
                if source_path in records:
                    raise SourceRegistryError(f"Duplicate source path in CSV: {source_path}")

                sha256 = str(raw.get("sha256", "")).strip().lower()
                if not SHA256_PATTERN.fullmatch(sha256):
                    raise SourceRegistryError(
                        f"Invalid SHA-256 value for {source_path} at CSV line {line_number}."
                    )

                try:
                    pages = int(str(raw.get("pages", "")).strip())
                    year = int(str(raw.get("year", "")).strip())
                    word_count = int(str(raw.get("word_count", "")).strip())
                except ValueError as exc:
                    raise SourceRegistryError(
                        f"Invalid numeric metadata for {source_path} at CSV line {line_number}."
                    ) from exc

                title = str(raw.get("title", "")).strip()
                doc_id = str(raw.get("doc_id", "")).strip()
                document_type = str(raw.get("type", "")).strip()
                source_status = str(raw.get("status", "")).strip()
                if not title or not doc_id or not document_type or not source_status:
                    raise SourceRegistryError(
                        f"Missing title, doc_id, type or status for {source_path} "
                        f"at CSV line {line_number}."
                    )
                records[source_path] = {
                    "source_path": source_path,
                    "title": title,
                    "doc_id": doc_id,
                    "document_type": document_type,
                    "document_version": str(raw.get("version", "")).strip(),
                    "effective_year": year,
                    "region": str(raw.get("region", "")).strip() or None,
                    "plan": str(raw.get("plan", "")).strip() or None,
                    "product": str(raw.get("product", "")).strip() or None,
                    "product_version": str(raw.get("product_version", "")).strip() or None,
                    "source_status": source_status,
                    "expected_pages": pages,
                    "word_count": word_count,
                    "sha256": sha256,
                    "inventory_file": path.name,
                }
    except OSError as exc:
        raise SourceRegistryError(f"Unable to read document inventory {path}: {exc}") from exc

    return records


def validate_document_inventory(
    discovered_sources: list[Any], inventory_records: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Require exact path and SHA-256 agreement between PDFs and the CSV."""
    discovered = {item.source_path: item for item in discovered_sources}
    missing_from_csv = sorted(set(discovered) - set(inventory_records))
    missing_from_input = sorted(set(inventory_records) - set(discovered))
    hash_mismatches = sorted(
        source_path
        for source_path in set(discovered) & set(inventory_records)
        if discovered[source_path].sha256 != inventory_records[source_path]["sha256"]
    )
    type_mismatches = sorted(
        source_path
        for source_path in set(discovered) & set(inventory_records)
        if discovered[source_path].document_type != inventory_records[source_path]["document_type"]
    )
    errors: list[str] = []
    if missing_from_csv:
        errors.append("PDFs missing from CSV: " + ", ".join(missing_from_csv))
    if missing_from_input:
        errors.append("CSV entries missing from input: " + ", ".join(missing_from_input))
    if hash_mismatches:
        errors.append("SHA-256 mismatch: " + ", ".join(hash_mismatches))
    if type_mismatches:
        errors.append("Document-type mismatch: " + ", ".join(type_mismatches))

    return {
        "valid": not errors,
        "csv_document_count": len(inventory_records),
        "pdf_document_count": len(discovered_sources),
        "missing_from_csv": missing_from_csv,
        "missing_from_input": missing_from_input,
        "hash_mismatches": hash_mismatches,
        "type_mismatches": type_mismatches,
        "errors": errors,
    }


def load_reference_originals(path: Path) -> dict[str, dict[str, Any]]:
    """Load the authoring-originals file as a reference-only lookup.

    The returned text is used only for parser-fidelity comparison. Callers must
    never pass this content to chunking, embeddings, PostgreSQL or Qdrant.
    """
    if not path.is_file():
        raise SourceRegistryError(
            f"Reference originals JSON not found: {path}. "
            "Place it at data/source_reference/reference_originals.json."
        )

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SourceRegistryError(f"Unable to load reference originals {path}: {exc}") from exc

    if not isinstance(data, dict) or data.get("not_an_ingestion_input") is not True:
        raise SourceRegistryError(
            "reference_originals.json must explicitly declare not_an_ingestion_input=true."
        )

    documents = data.get("documents")
    if not isinstance(documents, list):
        raise SourceRegistryError("reference_originals.json must contain a documents list.")

    reference_by_path: dict[str, dict[str, Any]] = {}
    for document in documents:
        if not isinstance(document, dict) or not document.get("source_file"):
            raise SourceRegistryError("A reference-originals record is missing source_file.")
        source_path = normalize_source_path(str(document["source_file"]))
        if source_path in reference_by_path:
            raise SourceRegistryError(f"Duplicate reference-originals path: {source_path}")
        pages = document.get("pages")
        if not isinstance(pages, list):
            raise SourceRegistryError(f"Reference pages are not a list for {source_path}.")
        reference_by_path[source_path] = {
            "source_file": source_path,
            "pages": pages,
        }
    return reference_by_path


def validate_reference_originals(
    path: Path, inventory_records: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Validate page-level reference coverage without treating it as input."""
    reference_by_path = load_reference_originals(path)

    missing_reference = sorted(set(inventory_records) - set(reference_by_path))
    extra_reference = sorted(set(reference_by_path) - set(inventory_records))
    page_mismatches: list[str] = []
    empty_reference_pages: list[str] = []
    total_pages = 0

    for source_path in sorted(set(inventory_records) & set(reference_by_path)):
        record = reference_by_path[source_path]
        pages = record.get("pages")
        if not isinstance(pages, list):
            page_mismatches.append(source_path)
            continue

        expected_count = int(inventory_records[source_path]["expected_pages"])
        page_numbers = [page.get("page") for page in pages if isinstance(page, dict)]
        if len(pages) != expected_count or page_numbers != list(range(1, expected_count + 1)):
            page_mismatches.append(source_path)

        total_pages += len(pages)
        for page in pages:
            if not isinstance(page, dict) or not str(page.get("original_text", "")).strip():
                page_number = page.get("page") if isinstance(page, dict) else "unknown"
                empty_reference_pages.append(f"{source_path}#page={page_number}")

    valid = not (missing_reference or extra_reference or page_mismatches or empty_reference_pages)
    return {
        "valid": valid,
        "file": path.name,
        "not_an_ingestion_input": True,
        "description": "Authoring originals are used only for parsing-fidelity comparison.",
        "document_count": len(reference_by_path),
        "total_reference_pages": total_pages,
        "missing_reference": missing_reference,
        "extra_reference": extra_reference,
        "page_mismatches": page_mismatches,
        "empty_reference_pages": empty_reference_pages,
    }


def _normalized_tokens(text: str) -> list[str]:
    """Tokenize text conservatively for an advisory page comparison."""
    return re.findall(r"[\w]+(?:[-./][\w]+)*", (text or "").casefold(), flags=re.UNICODE)


def compare_page_text(extracted_text: str, reference_text: str) -> dict[str, Any]:
    """Compare extracted text with its authoring reference using token overlap.

    This is a triage metric, not a semantic correctness score. Formatting,
    headers/footers and known authoring-vs-PDF differences can lower the score.
    """
    from collections import Counter

    extracted_tokens = _normalized_tokens(extracted_text)
    reference_tokens = _normalized_tokens(reference_text)
    extracted_count = len(extracted_tokens)
    reference_count = len(reference_tokens)
    overlap = sum((Counter(extracted_tokens) & Counter(reference_tokens)).values())
    precision = overlap / extracted_count if extracted_count else 0.0
    recall = overlap / reference_count if reference_count else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "extracted_tokens": extracted_count,
        "reference_tokens": reference_count,
        "overlapping_tokens": overlap,
        "token_precision": round(precision, 4),
        "token_recall": round(recall, 4),
        "token_f1": round(f1, 4),
        "interpretation": "advisory_token_overlap_not_semantic_validation",
    }


def build_parser_fidelity_report(
    extracted_pages_by_source: dict[str, list[dict[str, Any]]],
    reference_by_source: dict[str, dict[str, Any]],
    threshold: float = 0.85,
) -> dict[str, Any]:
    """Create a page-by-page advisory fidelity report for local PDF extraction."""
    documents: list[dict[str, Any]] = []
    total_pages = 0
    low_similarity_pages = 0

    for source_path in sorted(extracted_pages_by_source):
        extracted_pages = extracted_pages_by_source[source_path]
        reference_record = reference_by_source.get(source_path, {})
        reference_pages = reference_record.get("pages", [])
        reference_by_number = {
            int(page["page"]): str(page.get("original_text", ""))
            for page in reference_pages
            if isinstance(page, dict) and str(page.get("page", "")).isdigit()
        }
        page_results: list[dict[str, Any]] = []
        all_extracted_tokens = 0
        all_reference_tokens = 0
        all_overlap = 0

        for page in extracted_pages:
            page_number = int(page["page"])
            metrics = compare_page_text(
                str(page.get("text", "")), reference_by_number.get(page_number, "")
            )
            status = "review_recommended" if metrics["token_f1"] < threshold else "similarity_ok"
            if metrics["reference_tokens"] == 0:
                status = "missing_reference_page"
            if metrics["extracted_tokens"] == 0:
                status = "empty_extracted_page"
            page_results.append({"page": page_number, **metrics, "status": status})
            all_extracted_tokens += metrics["extracted_tokens"]
            all_reference_tokens += metrics["reference_tokens"]
            all_overlap += metrics["overlapping_tokens"]
            total_pages += 1
            if status in {"review_recommended", "empty_extracted_page", "missing_reference_page"}:
                low_similarity_pages += 1

        precision = all_overlap / all_extracted_tokens if all_extracted_tokens else 0.0
        recall = all_overlap / all_reference_tokens if all_reference_tokens else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        documents.append({
            "source_path": source_path,
            "page_count": len(page_results),
            "aggregate_token_precision": round(precision, 4),
            "aggregate_token_recall": round(recall, 4),
            "aggregate_token_f1": round(f1, 4),
            "pages_recommended_for_review": [
                item["page"] for item in page_results
                if item["status"] in {"review_recommended", "empty_extracted_page", "missing_reference_page"}
            ],
            "pages": page_results,
        })

    return {
        "metric": "multiset_token_overlap_f1",
        "threshold_for_review_recommendation": threshold,
        "is_advisory_only": True,
        "not_used_for_trust_decisions": True,
        "reference_originals_are_not_ingestion_input": True,
        "documents_compared": len(documents),
        "pages_compared": total_pages,
        "pages_recommended_for_review": low_similarity_pages,
        "documents": documents,
    }
