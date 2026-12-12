#!/usr/bin/env python3
"""
NimbusDesk metadata extraction and enrichment.

Inputs:
  data/extracted/<group>/<document>.json
  data/extracted/parse_batch_report.json
  data/input/<group>/<document>.pdf
  processing_manifest.json

Outputs:
  data/processed/metadata/<document>.json
  data/processed/document_metadata.json
  data/processed/metadata_enrichment_report.md
  data/processed/metadata_enrichment_report.json

The script NEVER reparses PDFs. It uses deterministic extraction for source
metadata and LlamaExtract Cost-effective for title/summary/keywords/questions.
LlamaExtract receives Markdown made from the already-parsed page text.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = PROJECT_ROOT / "processing_manifest.json"
BATCH_REPORT_PATH = PROJECT_ROOT / "data/extracted/parse_batch_report.json"
INPUT_ROOT = PROJECT_ROOT / "data/input"
EXTRACTED_ROOT = PROJECT_ROOT / "data/extracted"
OUTPUT_ROOT = PROJECT_ROOT / "data/processed"
PER_DOC_OUTPUT = OUTPUT_ROOT / "metadata"
AGGREGATE_PATH = OUTPUT_ROOT / "document_metadata.json"
REPORT_JSON_PATH = OUTPUT_ROOT / "metadata_enrichment_report.json"
REPORT_MD_PATH = OUTPUT_ROOT / "metadata_enrichment_report.md"
LOG_DIR = PROJECT_ROOT / "logs"
LOG_PATH = LOG_DIR / "stage06_metadata_enrichment.log"
INVENTORY_PATH = PROJECT_ROOT / "data/source_reference/document_inventory.csv"




ERROR_CODE_RE = re.compile(r"\b(?:E\d{2,3}|[A-Z]{2,8}-\d{2,5})\b", re.IGNORECASE)


def extract_primary_error_code(document_type: str | None, title: str | None, first_page: str) -> str | None:
    """Extract a document's primary support/error code from its title/header only."""
    if document_type != "support_guide":
        return None
    candidate = " ".join(part for part in (title or "", first_page[:1800]) if part)
    matches = [m.group(0).upper() for m in ERROR_CODE_RE.finditer(candidate)]
    # Prefer the first code in the title; otherwise the first explicit code in page-one text.
    if not matches:
        return None
    return matches[0]


class EnrichmentResult(BaseModel):
    """LlamaExtract response schema. Source facts are independently verified."""
    document_version: Optional[str] = Field(
        default=None, description="Document/policy version explicitly printed in source."
    )
    effective_year: Optional[int] = Field(
        default=None, description="Effective year explicitly printed in source."
    )
    document_type: Optional[str] = Field(
        default=None, description="Document type supported by source content."
    )
    region: Optional[str] = Field(
        default=None, description="Region explicitly printed in source; otherwise null."
    )
    plan: Optional[str] = Field(
        default=None, description="Subscription plan explicitly printed in source; otherwise null."
    )
    product: Optional[str] = Field(
        default=None, description="Product name explicitly printed in source; otherwise null."
    )
    product_version: Optional[str] = Field(
        default=None, description="Product/firmware version explicitly printed in source; otherwise null."
    )
    approval_status: Optional[str] = Field(
        default=None, description="Publication/approval label explicitly printed in source; otherwise null."
    )
    title: Optional[str] = Field(
        default=None, description="Concise document title grounded in the source."
    )
    summary: Optional[str] = Field(
        default=None, description="Factual summary. Preserve important conditions and exclusions."
    )
    keywords: list[str] = Field(
        default_factory=list, description="Search keywords supported by the source."
    )
    questions: list[str] = Field(
        default_factory=list, description="Questions answerable from this document."
    )


def load_environment() -> None:
    """Load .env without printing or exposing secrets."""
    try:
        from dotenv import load_dotenv
        load_dotenv(PROJECT_ROOT / ".env", override=False)
    except ImportError:
        # Environment variables may already be exported by the shell.
        pass


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
    tmp.replace(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_path(value: str) -> str:
    return str(value).replace("\\", "/").lstrip("./")


def load_inventory() -> dict[str, dict[str, Any]]:
    """Load publication status from the source inventory, when available."""
    result: dict[str, dict[str, Any]] = {}
    if not INVENTORY_PATH.exists():
        return result
    with INVENTORY_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            source_path = row.get("source_path") or row.get("relative_path") or row.get("path")
            if source_path:
                result[normalize_path(source_path)] = row
    return result


def extract_page_text(page: dict[str, Any]) -> str:
    for key in ("original_text", "text", "markdown", "content", "md"):
        value = page.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def load_parsed_document(output_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    parsed = read_json(output_path)
    if not isinstance(parsed, dict):
        raise ValueError(f"Parsed output is not a JSON object: {output_path}")
    pages = parsed.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError(f"No pages[] found in parsed output: {output_path}")

    normalized_pages: list[dict[str, Any]] = []
    for index, page in enumerate(pages, start=1):
        if not isinstance(page, dict):
            continue
        page_number = page.get("page_number", page.get("page", index))
        try:
            page_number = int(page_number)
        except (TypeError, ValueError):
            page_number = index
        text = extract_page_text(page)
        normalized_pages.append({"page": page_number, "text": text})

    normalized_pages.sort(key=lambda item: item["page"])
    if not normalized_pages or not any(item["text"] for item in normalized_pages):
        raise ValueError(f"Parsed output contains no usable page text: {output_path}")

    full_text = "\n\n".join(
        f"[PAGE {item['page']}]\n{item['text']}" for item in normalized_pages
    )
    return parsed, normalized_pages, full_text


def unique_match(pattern: str, text: str, flags: int = re.IGNORECASE) -> tuple[Optional[str], bool]:
    matches = [m.group(1).strip() for m in re.finditer(pattern, text, flags)]
    # Preserve order while removing repeated identical page headers.
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0], False
    if len(unique) > 1:
        return None, True
    return None, False


def setup_logging() -> None:
    """Write stage logs to both the terminal and a persistent project log."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("nimbusdesk.stage06")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    file_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(stream)
    logger.addHandler(file_handler)


def extract_product_scope(text: str) -> tuple[Optional[str], Optional[str], bool]:
    """Extract product/version only from an explicit applicability statement.

    The source guides state, for example, that a procedure "applies only to
    SyncBridge v2.1". This is source-grounded metadata, unlike filename guesses.
    """
    pattern = (
        r"\bapplies\s+only\s+to\s+"
        r"([A-Za-z][A-Za-z0-9_-]*)\s+v?([0-9]+(?:\.[0-9]+)+)\b"
    )
    pairs = [
        (match.group(1).strip(), "v" + match.group(2).lstrip("vV"))
        for match in re.finditer(pattern, text, re.IGNORECASE)
    ]
    unique = list(dict.fromkeys(pairs))
    if len(unique) == 1:
        return unique[0][0], unique[0][1], False
    if len(unique) > 1:
        return None, None, True
    return None, None, False


def normalize_region(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    canonical = {"apac": "APAC", "emea": "EMEA", "americas": "Americas", "global": "Global"}
    return canonical.get(value.strip().lower())


def normalize_plan(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    normalized = re.sub(r"\s+", " ", value.strip()).lower()
    canonical = {"standard": "Standard", "enterprise": "Enterprise", "all plans": "All plans"}
    return canonical.get(normalized)


def preserve_existing_enrichment(
    metadata: dict[str, Any],
    old_record: Optional[dict[str, Any]],
    *,
    preserve_all: bool = False,
) -> list[str]:
    """Preserve prior LlamaExtract fields while deterministic scope metadata is repaired.

    In local-only repair mode, retain the existing enriched title even when the
    deterministic extractor also found a title. Scope fields are recalculated
    from source text; only descriptive LlamaExtract fields are preserved.
    """
    if not old_record:
        return []
    old_metadata = old_record.get("metadata") or {}
    preserved: list[str] = []
    for field in ("title", "summary", "keywords", "questions"):
        old_value = old_metadata.get(field)
        has_old_value = old_value not in (None, "", [], {})
        if has_old_value and (preserve_all or metadata.get(field) in (None, "", [], {})):
            metadata[field] = old_value
            preserved.append(field)
    old_provenance = old_metadata.get("metadata_provenance") or {}
    provenance = metadata.setdefault("metadata_provenance", {})
    for field in ("title", "summary", "keywords", "questions", "llamaextract_comparison"):
        if old_provenance.get(field) and field in preserved:
            provenance[field] = old_provenance[field]
    if old_metadata.get("enrichment_tier"):
        metadata["enrichment_tier"] = old_metadata["enrichment_tier"]
    if preserved and old_provenance.get("enrichment_fields"):
        provenance["enrichment_fields"] = old_provenance["enrichment_fields"]
    return preserved


def validate_scope_metadata(records: list[dict[str, Any]]) -> list[str]:
    """Fail closed when explicit routing metadata needed by retrieval is absent."""
    issues: list[str] = []
    for record in records:
        source = record.get("source_path") or "<unknown source>"
        metadata = record.get("metadata") or {}
        doc_type = metadata.get("document_type")
        required = ["document_type", "effective_year", "region", "plan"]
        if doc_type == "support_guide":
            required.extend(["product", "product_version", "error_code"])
        missing = [field for field in required if metadata.get(field) in (None, "")]
        if missing:
            issues.append(f"{source}: missing required routing metadata {missing}")
            continue
        if str(metadata.get("region")) not in {"APAC", "EMEA", "Americas", "Global"}:
            issues.append(f"{source}: invalid/non-canonical region {metadata.get('region')!r}")
        if str(metadata.get("plan")) not in {"Standard", "Enterprise", "All plans"}:
            issues.append(f"{source}: invalid/non-canonical plan {metadata.get('plan')!r}")
        try:
            if int(metadata.get("effective_year")) < 2000:
                raise ValueError
        except (TypeError, ValueError):
            issues.append(f"{source}: invalid effective_year {metadata.get('effective_year')!r}")
    return issues


def infer_title_from_front_matter(first_page: str) -> Optional[str]:
    """Use a likely title line from page 1, not the filename."""
    skip_patterns = [
        r"^NIMBUSDESK\b",
        r"^SOURCE DOCUMENT\b",
        r"^Version\b",
        r"^Effective year\b",
        r"^Region\s*:",
        r"^Plan\s*:",
        r"^Document type\s*:",
        r"^Status\s*:",
        r"^Approval status\s*:",
        r"^Owner\s*:",
        r"^Page\s+\d+",
        r"^\d+(?:\.\d+)*\s+",
    ]
    for raw_line in first_page.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip(" #\t")
        if not line or len(line) < 5:
            continue
        if any(re.search(pattern, line, re.IGNORECASE) for pattern in skip_patterns):
            continue
        if re.match(r"^(?:Product|Firmware version|Document ID)\s*:", line, re.IGNORECASE):
            continue
        if len(line) <= 130:
            return line
    return None


def deterministic_metadata(
    source_path: str,
    pdf_path: Path,
    pages: list[dict[str, Any]],
    full_text: str,
    manifest: dict[str, Any],
    inventory_record: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    review_notes: list[str] = []
    first_page = pages[0]["text"] if pages else ""

    folder = Path(source_path).parts[0] if Path(source_path).parts else ""
    group_config = next(
        (item for item in manifest.get("groups", []) if item.get("folder") == folder),
        None,
    )
    document_type = group_config.get("document_type") if group_config else None
    if not document_type:
        review_notes.append("Document type could not be mapped from processing_manifest.json.")

    # Scope labels in this corpus are pipe-delimited on the same header line
    # (for example: "Version 2026.2 | Effective year 2026 | Region: APAC | Plan: Standard").
    # A line-start-only regex silently returned null for Region and Plan.
    document_version, version_ambiguous = unique_match(
        r"\bVersion\s+([0-9]+(?:\.[A-Za-z0-9]+)*)\b", first_page
    )
    effective_year_raw, year_ambiguous = unique_match(
        r"\bEffective\s+year\s*[:|]?\s*(\d{4})\b", first_page
    )
    region, region_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Region[\t ]*:[\t ]*"
        r"(APAC|EMEA|Americas|Global)[\t ]*(?=[|\r\n]|$)",
        first_page,
        re.IGNORECASE | re.MULTILINE,
    )
    plan, plan_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Plan[\t ]*:[\t ]*"
        r"(Standard|Enterprise|All[\t ]+plans)[\t ]*(?=[|\r\n]|$)",
        first_page,
        re.IGNORECASE | re.MULTILINE,
    )
    product, product_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Product[\t ]*:[\t ]*"
        r"([A-Za-z][A-Za-z0-9 _-]{1,60}?)[\t ]*(?=[|\r\n]|$)",
        first_page,
        re.IGNORECASE | re.MULTILINE,
    )
    product_version, product_version_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*(?:Firmware|Product|Connector|Software)"
        r"[\t ]+version[\t ]*:[\t ]*"
        r"([vV]?\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.]+)?)[\t ]*(?=[|\r\n]|$)",
        full_text,
        re.IGNORECASE | re.MULTILINE,
    )
    scope_product, scope_product_version, scope_pair_ambiguous = extract_product_scope(full_text)
    if document_type == "support_guide":
        if product is None and not product_ambiguous:
            product = scope_product
        elif scope_product and product and scope_product.casefold() != product.casefold():
            product = None
            product_ambiguous = True
        if product_version is None and not product_version_ambiguous:
            product_version = scope_product_version
        elif scope_product_version and product_version:
            if product_version.casefold().lstrip("v") != scope_product_version.casefold().lstrip("v"):
                product_version = None
                product_version_ambiguous = True
        if scope_pair_ambiguous:
            product_ambiguous = True
            product_version_ambiguous = True

    approval_status, approval_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*(?:Publication\s+status|Approval\s+status|Status)"
        r"[\t ]*:[\t ]*(Approved|Published|Draft|Unverified|Rejected)\b"
        r"[^\r\n|]*(?=[|\r\n]|$)",
        first_page,
        re.IGNORECASE | re.MULTILINE,
    )
    effective_date, effective_date_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Effective[\t ]+date[\t ]*:[\t ]*([^\r\n|]+)",
        first_page,
        re.IGNORECASE | re.MULTILINE,
    )
    expiry_date, expiry_date_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*(?:Expiry|Expiration)[\t ]+date[\t ]*:[\t ]*([^\r\n|]+)",
        first_page,
        re.IGNORECASE | re.MULTILINE,
    )
    if product_version and product_version[0:1].lower() != "v":
        product_version = "v" + product_version

    ambiguous = {
        "document_version": version_ambiguous,
        "effective_year": year_ambiguous,
        "region": region_ambiguous,
        "plan": plan_ambiguous,
        "product": product_ambiguous,
        "product_version": product_version_ambiguous,
        "approval_status": approval_ambiguous,
        "effective_date": effective_date_ambiguous,
        "expiry_date": expiry_date_ambiguous,
    }
    for field, is_ambiguous in ambiguous.items():
        if is_ambiguous:
            review_notes.append(f"Conflicting explicit values found for {field}; kept null.")

    if not region:
        review_notes.append("Region is missing or ambiguous; it was not defaulted.")
    if not plan:
        review_notes.append("Plan is missing or ambiguous; it was not defaulted.")
    if not product_version and document_type == "support_guide":
        review_notes.append("Product version is missing or ambiguous; verify applicability.")

    try:
        effective_year = int(effective_year_raw) if effective_year_raw else None
    except ValueError:
        effective_year = None

    pdf_hash = sha256_file(pdf_path)
    document_id = hashlib.sha256(
        f"{source_path}|{pdf_hash}".encode("utf-8")
    ).hexdigest()

    # Trust status is taken from the completed parser/trust workflow, never from
    # a model-generated field or the filename.
    inventory_status = (
        inventory_record.get("source_status")
        or inventory_record.get("status")
        or None
    )

    title = infer_title_from_front_matter(first_page)
    error_code = extract_primary_error_code(document_type, title, first_page)

    metadata = {
        "document_id": document_id,
        "source_file": Path(source_path).name,
        "source_path": source_path,
        "source_sha256": pdf_hash,
        "document_type": document_type,
        "document_version": document_version,
        "effective_date": effective_date,
        "effective_year": effective_year,
        "expiry_date": expiry_date,
        "region": normalize_region(region),
        "plan": normalize_plan(plan),
        "product": product.strip() if product else None,
        "product_version": product_version,
        "error_code": error_code,
        "approval_status": approval_status.lower() if approval_status else (
            inventory_status.lower() if inventory_status else None
        ),
        "trust_status": "approved",
        "title": title,
        "summary": None,
        "keywords": [],
        "questions": [],
        "metadata_provenance": {
            "document_id": "source_path + SHA-256 of original PDF",
            "document_type": "processing_manifest.json group configuration",
            "trust_status": "parse_batch_report.json approved-only gate",
            "source_fields": "deterministic extraction from parsed source text, including pipe-delimited scope labels, explicit guide applicability statements, and primary support error code from the title/header",
            "enrichment_fields": "pending LlamaExtract",
        },
        "review_notes": review_notes,
        "page_count": len(pages),
    }
    return metadata, review_notes


def extract_markdown_from_pages(source_path: str, pages: list[dict[str, Any]]) -> str:
    sections = [f"# Source document: {source_path}", ""]
    for page in pages:
        sections.extend([f"## Page {page['page']}", "", page["text"], ""])
    return "\n".join(sections)


def to_plain_dict(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "dict") and callable(value.dict):
        return value.dict()
    return value


def find_result_payload(raw: Any) -> dict[str, Any]:
    raw = to_plain_dict(raw)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("LlamaExtract returned non-JSON text.") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Unexpected LlamaExtract result type: {type(raw).__name__}")

    target_keys = set(EnrichmentResult.model_fields.keys()) if hasattr(EnrichmentResult, "model_fields") else set(EnrichmentResult.__fields__.keys())

    candidates = [raw]
    for key in ("data", "result", "extracted_data", "extraction", "output"):
        nested = raw.get(key)
        if isinstance(nested, dict):
            candidates.insert(0, nested)
    for candidate in candidates:
        if target_keys.intersection(candidate.keys()):
            return candidate
    raise ValueError(
        "Could not locate schema fields in LlamaExtract response. "
        f"Returned keys: {list(raw.keys())[:20]}"
    )


def poll_extract_job(client: Any, job: Any, poll_seconds: float, timeout_seconds: int) -> Any:
    terminal = {"COMPLETED", "FAILED", "CANCELLED", "ERROR"}
    started = time.monotonic()
    while True:
        status = getattr(job, "status", None)
        status_value = getattr(status, "value", status)
        status_text = str(status_value).split(".")[-1].upper()
        if status_text in terminal:
            return job
        if time.monotonic() - started > timeout_seconds:
            raise TimeoutError(f"LlamaExtract job {getattr(job, 'id', '?')} timed out.")
        time.sleep(poll_seconds)
        job = client.extract.get(job.id)


def run_llama_extract(
    pages: list[dict[str, Any]],
    source_path: str,
    api_key: str,
    tier: str,
    poll_seconds: float,
    timeout_seconds: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Upload already-parsed Markdown, not the original PDF."""
    try:
        from llama_cloud import LlamaCloud
    except ImportError as exc:
        raise RuntimeError(
            "llama-cloud SDK is missing. Install it using: pip install llama-cloud"
        ) from exc

    client = LlamaCloud(api_key=api_key)
    markdown_text = extract_markdown_from_pages(source_path, pages)

    with tempfile.TemporaryDirectory(prefix="nimbus_extract_") as temp_dir:
        markdown_path = Path(temp_dir) / "parsed_document.md"
        markdown_path.write_text(markdown_text, encoding="utf-8")
        uploaded = client.files.create(file=str(markdown_path), purpose="extract")
        job = client.extract.create(
            file_input=uploaded.id,
            configuration={
                "data_schema": EnrichmentResult.model_json_schema(),
                "extraction_target": "per_doc",
                "tier": tier,
            },
        )
        job = poll_extract_job(client, job, poll_seconds, timeout_seconds)
        status = getattr(job, "status", None)
        status_value = getattr(status, "value", status)
        status_text = str(status_value).split(".")[-1].upper()
        if status_text != "COMPLETED":
            raise RuntimeError(
                f"LlamaExtract job {getattr(job, 'id', '?')} ended with status {status_text}."
            )

        raw_result = to_plain_dict(getattr(job, "extract_result", None))
        payload = find_result_payload(raw_result)
        validated = EnrichmentResult.model_validate(payload)

        usage = to_plain_dict(getattr(job, "usage", None))
        if not usage:
            metadata = to_plain_dict(getattr(job, "metadata", None))
            if isinstance(metadata, dict):
                usage = metadata.get("usage")

        job_info = {
            "job_id": str(getattr(job, "id", "")),
            "status": status_text.lower(),
            "tier": tier,
            "usage": usage if isinstance(usage, (dict, list, str, int, float)) else None,
            "input_kind": "locally parsed Markdown; original PDF was not re-parsed",
        }
        return validated.model_dump(), job_info


def merge_enrichment(
    deterministic: dict[str, Any],
    llama_data: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    merged = dict(deterministic)
    notes = list(deterministic.get("review_notes", []))

    compare_fields = (
        "document_version", "effective_year", "document_type",
        "region", "plan", "product", "product_version", "approval_status"
    )
    for field in compare_fields:
        llm_value = llama_data.get(field)
        deterministic_value = deterministic.get(field)
        if llm_value is not None and deterministic_value is not None:
            left = str(llm_value).strip().lower()
            right = str(deterministic_value).strip().lower()
            if left != right:
                notes.append(
                    f"LlamaExtract disagreed with deterministic {field}; "
                    "deterministic source extraction retained."
                )

    # The model may improve a missing title, but never overwrites a title
    # already extracted from page-one source text.
    if not merged.get("title") and llama_data.get("title"):
        merged["title"] = llama_data["title"].strip()

    merged["summary"] = llama_data.get("summary")
    merged["keywords"] = list(dict.fromkeys(
        str(item).strip() for item in llama_data.get("keywords", []) if str(item).strip()
    ))
    merged["questions"] = list(dict.fromkeys(
        str(item).strip() for item in llama_data.get("questions", []) if str(item).strip()
    ))
    merged["metadata_provenance"] = {
        **merged.get("metadata_provenance", {}),
        "title": "deterministic source text" if deterministic.get("title") else "LlamaExtract",
        "summary": "LlamaExtract",
        "keywords": "LlamaExtract",
        "questions": "LlamaExtract",
        "llamaextract_comparison": "compared; deterministic source fields retained on disagreement",
    }
    merged["review_notes"] = list(dict.fromkeys(notes))
    return merged, notes


def write_markdown_report(report: dict[str, Any]) -> None:
    lines = [
        "# NimbusDesk Metadata Enrichment Report",
        "",
        f"- Generated UTC: `{report['generated_at_utc']}`",
        f"- Approved parsed documents: **{report['input_documents']}**",
        f"- Enriched successfully: **{report['enriched']}**",
        f"- Local-only / LlamaExtract disabled: **{report['local_only']}**",
        f"- Failed: **{report['failed']}**",
        f"- LlamaExtract tier: **{report['llamaextract_tier']}**",
        "",
        "| Source | Status | Product | Version | Region | Plan | Review notes |",
        "|---|---|---|---|---|---|---:|",
    ]
    for item in report["documents"]:
        meta = item.get("metadata", {})
        lines.append(
            "| `{}` | {} | {} | {} | {} | {} | {} |".format(
                item.get("source_path", ""),
                item.get("status", ""),
                meta.get("product") or "—",
                meta.get("product_version") or "—",
                meta.get("region") or "—",
                meta.get("plan") or "—",
                len(meta.get("review_notes", [])),
            )
        )
    lines.extend([
        "",
        "## Safeguards",
        "",
        "- Only documents listed as `parsed` with a passing quality check in `parse_batch_report.json` were processed.",
        "- Quarantined documents were not enriched.",
        "- Original PDFs and parsed extraction JSON files were not modified.",
        "- Deterministic source metadata was retained when LlamaExtract disagreed.",
        "- Missing region, plan, version and dates remain null; no filename defaults were applied.",
        "- LlamaExtract received Markdown generated from saved parsed text, not the original PDFs.",
        "",
    ])
    REPORT_MD_PATH.write_text("\n".join(lines), encoding="utf-8")


def self_test() -> int:
    """Test the exact source-header format used by NimbusDesk documents."""
    header = (
        "Version 2026.2 | Effective year 2026 | Region: APAC | Plan: Standard\n"
        "Document type: access_policy | Status: Approved | Owner: Identity Operations"
    )
    region, region_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Region[\t ]*:[\t ]*"
        r"(APAC|EMEA|Americas|Global)[\t ]*(?=[|\r\n]|$)",
        header, re.IGNORECASE | re.MULTILINE,
    )
    plan, plan_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Plan[\t ]*:[\t ]*"
        r"(Standard|Enterprise|All[\t ]+plans)[\t ]*(?=[|\r\n]|$)",
        header, re.IGNORECASE | re.MULTILINE,
    )
    assert region == "APAC" and not region_ambiguous
    assert plan == "Standard" and not plan_ambiguous
    assert normalize_region(region) == "APAC"
    assert normalize_plan(plan) == "Standard"
    product, version, ambiguous = extract_product_scope(
        "This approved procedure applies only to SyncBridge v2.1 reporting the exact code E03."
    )
    assert (product, version, ambiguous) == ("SyncBridge", "v2.1", False)
    assert extract_primary_error_code(
        "support_guide", "SyncBridge E03 - Expired Authorization",
        "Error E03. Error E30 is outside this procedure."
    ) == "E03"
    assert extract_primary_error_code(
        "support_guide", "SecureLogin SAML-104 - Certificate Failure",
        "SAML-104"
    ) == "SAML-104"
    assert extract_primary_error_code("sla", "APAC SLA", "No error code") is None
    conflict, conflict_ambiguous = unique_match(
        r"(?:^|[|\r\n])[\t ]*Region[\t ]*:[\t ]*"
        r"(APAC|EMEA|Americas|Global)[\t ]*(?=[|\r\n]|$)",
        "Region: APAC\nRegion: EMEA", re.IGNORECASE | re.MULTILINE,
    )
    assert conflict is None and conflict_ambiguous
    print("Stage-06 self-test: PASS (scope parsing, guide applicability, primary error-code extraction)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Enrich metadata from existing NimbusDesk parsed JSON; does not reparse PDFs."
    )
    parser.add_argument("--self-test", action="store_true", help="Run offline metadata parsing tests and exit.")
    parser.add_argument("--local-only", action="store_true",
                        help="Run deterministic metadata extraction only; no LlamaCloud calls.")
    parser.add_argument("--tier", choices=("cost_effective", "agentic"),
                        default="cost_effective",
                        help="LlamaExtract tier. Cost-effective is the credit-saving default.")
    parser.add_argument("--force", action="store_true",
                        help="Re-run already completed documents. This can consume additional credits.")
    parser.add_argument("--limit", type=int, default=0,
                        help="Optional document limit for a partial run; 0 means all.")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--timeout-seconds", type=int, default=900)
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    setup_logging()
    logger = logging.getLogger("nimbusdesk.stage06")

    load_environment()
    logger.info(
        "Stage 06 metadata enrichment starting | mode=%s | force=%s",
        "local-only" if args.local_only else f"LlamaExtract:{args.tier}",
        args.force,
    )
    if not MANIFEST_PATH.exists():
        print(f"[ERROR] Missing manifest: {MANIFEST_PATH}")
        return 2
    if not BATCH_REPORT_PATH.exists():
        print(f"[ERROR] Missing parser batch report: {BATCH_REPORT_PATH}")
        print("Expected data/extracted/parse_batch_report.json.")
        return 2

    manifest = read_json(MANIFEST_PATH)
    batch_report = read_json(BATCH_REPORT_PATH)
    corpus = batch_report.get("corpus", {})
    summary = batch_report.get("summary", {})
    if int(corpus.get("approved", 0)) != 27 or int(corpus.get("quarantined", 0)) != 3:
        print("[ERROR] Trust-gate counts do not match the completed 27-approved/3-quarantined run.")
        print(f"Observed corpus summary: {corpus}")
        return 2

    eligible = [
        item for item in batch_report.get("documents", [])
        if item.get("status") == "parsed"
        and item.get("quality_check", {}).get("passed") is True
    ]
    if len(eligible) != 27 or int(summary.get("parsed", 0)) != 27:
        print(f"[ERROR] Expected exactly 27 parsed documents with passing quality checks; found {len(eligible)}.")
        return 2

    api_key = os.getenv("LLAMA_CLOUD_API_KEY")
    if not args.local_only and not api_key:
        print("[ERROR] LLAMA_CLOUD_API_KEY is not available in environment/.env.")
        print("Add it to .env (never paste it into chat), or use --local-only.")
        return 2

    inventory = load_inventory()
    PER_DOC_OUTPUT.mkdir(parents=True, exist_ok=True)
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

    existing = {}
    if AGGREGATE_PATH.exists():
        try:
            old_data = read_json(AGGREGATE_PATH)
            for record in old_data.get("documents", []):
                existing[record.get("source_path")] = record
        except Exception:
            existing = {}

    results: list[dict[str, Any]] = []
    success = 0
    local_only_count = 0
    failed = 0
    processed = 0

    if args.limit > 0:
        eligible = eligible[:args.limit]

    print("NimbusDesk Metadata Enrichment")
    print(f"Approved parsed documents available: {len(eligible)}")
    print(f"Mode: {'deterministic local-only' if args.local_only else f'LlamaExtract {args.tier}'}")
    print("PDF parsing: NOT RUN")
    print("Quarantined documents: EXCLUDED")
    print("-" * 64)

    for index, item in enumerate(eligible, start=1):
        source_path = normalize_path(item["source_path"])
        input_pdf = INPUT_ROOT / source_path
        output_path_text = item.get("output_path")
        parsed_path = Path(output_path_text) if output_path_text else (
            EXTRACTED_ROOT / Path(source_path).with_suffix(".json")
        )
        if not parsed_path.is_absolute():
            parsed_path = PROJECT_ROOT / parsed_path

        if not input_pdf.exists():
            print(f"[FAIL] {source_path}: source PDF missing: {input_pdf}")
            failed += 1
            results.append({"source_path": source_path, "status": "failed", "error": "source PDF missing"})
            continue
        if not parsed_path.exists():
            print(f"[FAIL] {source_path}: parsed JSON missing: {parsed_path}")
            failed += 1
            results.append({"source_path": source_path, "status": "failed", "error": "parsed JSON missing"})
            continue

        current_hash = sha256_file(input_pdf)
        old = existing.get(source_path)
        old_file = PER_DOC_OUTPUT / f"{Path(source_path).stem}.json"
        if not args.force and old and old.get("source_sha256") == current_hash and old.get("status") in ("enriched", "local_only"):
            print(f"[{index:02d}/{len(eligible):02d}] SKIP {source_path} (already enriched; no duplicate cloud call)")
            results.append(old)
            processed += 1
            if old.get("status") == "enriched":
                success += 1
            else:
                local_only_count += 1
            continue

        try:
            parsed, pages, full_text = load_parsed_document(parsed_path)
            metadata, _ = deterministic_metadata(
                source_path,
                input_pdf,
                pages,
                full_text,
                manifest,
                inventory.get(source_path, {}),
            )
            old_metadata = (old or {}).get("metadata") or {}
            preserved_fields = preserve_existing_enrichment(
                metadata, old, preserve_all=args.local_only
            )
            if preserved_fields:
                logger.info(
                    "%s: preserved existing enrichment fields %s",
                    source_path,
                    preserved_fields,
                )
            metadata["parser"] = item.get("parser_selected") or parsed.get("parser")
            metadata["extraction_quality"] = item.get("quality_check", {})
            metadata["enrichment_tier"] = (
                old_metadata.get("enrichment_tier") if args.local_only
                else args.tier
            )

            if args.local_only:
                if "title" not in preserved_fields:
                    metadata["metadata_provenance"]["title"] = (
                        "deterministic source text" if metadata.get("title") else "not found"
                    )
                if "summary" not in preserved_fields:
                    metadata["metadata_provenance"]["summary"] = (
                        "not generated (local-only mode)"
                    )
                old_llama_fields = any(
                    old_metadata.get(field)
                    for field in ("title", "summary", "keywords", "questions")
                )
                status = "enriched" if (old or {}).get("status") == "enriched" and old_llama_fields else "local_only"
                record = {
                    "source_path": source_path,
                    "source_sha256": current_hash,
                    "status": status,
                    "metadata": metadata,
                    "llamaextract": (old or {}).get("llamaextract") if status == "enriched" else None,
                }
                if status == "enriched":
                    success += 1
                else:
                    local_only_count += 1
            else:
                enriched, job_info = run_llama_extract(
                    pages=pages,
                    source_path=source_path,
                    api_key=api_key,
                    tier=args.tier,
                    poll_seconds=args.poll_seconds,
                    timeout_seconds=args.timeout_seconds,
                )
                metadata, notes = merge_enrichment(metadata, enriched)
                record = {
                    "source_path": source_path,
                    "source_sha256": current_hash,
                    "status": "enriched",
                    "metadata": metadata,
                    "llamaextract": job_info,
                }
                success += 1

            per_doc_path = PER_DOC_OUTPUT / f"{Path(source_path).stem}.json"
            write_json_atomic(per_doc_path, record)
            existing[source_path] = record
            processed += 1
            message = (
                f"[{index:02d}/{len(eligible):02d}] OK {source_path} "
                f"({len(pages)} pages; {record['status']}; review notes={len(metadata.get('review_notes', []))})"
            )
            print(message)
            logger.info(message)

        except Exception as exc:
            failed += 1
            record = {
                "source_path": source_path,
                "source_sha256": current_hash,
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
                "metadata": (existing.get(source_path) or {}).get("metadata") or {},
            }
            print(f"[{index:02d}/{len(eligible):02d}] FAIL {source_path}: {exc}")
            logger.exception("Metadata enrichment failed for %s", source_path)

        results.append(record)
        aggregate = {
            "project": "NimbusDesk Advanced RAG",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_batch_report": "data/extracted/parse_batch_report.json",
            "documents": list(existing.values()),
        }
        write_json_atomic(AGGREGATE_PATH, aggregate)

    # Keep original previously completed records in the aggregate, including
    # records skipped due to resumability.
    aggregate = {
        "project": "NimbusDesk Advanced RAG",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_batch_report": "data/extracted/parse_batch_report.json",
        "documents": list(existing.values()),
    }
    write_json_atomic(AGGREGATE_PATH, aggregate)

    eligible_paths = {normalize_path(item["source_path"]) for item in eligible}
    final_records = [record for path, record in existing.items() if normalize_path(path) in eligible_paths]
    scope_issues = validate_scope_metadata(final_records)
    if scope_issues:
        for issue in scope_issues:
            print(f"[SCOPE ERROR] {issue}")
            logger.error("SCOPE ERROR: %s", issue)
    else:
        print("Scope metadata validation: PASS (required routing fields populated)")
        logger.info("Scope metadata validation: PASS")

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_documents": len(eligible),
        "enriched": success,
        "local_only": local_only_count,
        "failed": failed,
        "scope_metadata_validation": {"passed": not scope_issues, "issues": scope_issues},
        "llamaextract_tier": None if args.local_only else args.tier,
        "documents": results,
        "outputs": {
            "aggregate": str(AGGREGATE_PATH.relative_to(PROJECT_ROOT)),
            "per_document_folder": str(PER_DOC_OUTPUT.relative_to(PROJECT_ROOT)),
            "report_json": str(REPORT_JSON_PATH.relative_to(PROJECT_ROOT)),
            "report_markdown": str(REPORT_MD_PATH.relative_to(PROJECT_ROOT)),
        },
    }
    write_json_atomic(REPORT_JSON_PATH, report)
    write_markdown_report(report)

    print("-" * 64)
    print("Metadata enrichment complete")
    print(f"Enriched: {success}")
    print(f"Local-only: {local_only_count}")
    print(f"Failed: {failed}")
    print(f"Aggregate: {AGGREGATE_PATH}")
    print(f"Report: {REPORT_MD_PATH}")
    print(f"Log: {LOG_PATH}")
    logger.info("Stage 06 completed | enriched=%d | local_only=%d | failed=%d | scope_issues=%d", success, local_only_count, failed, len(scope_issues))
    if failed:
        print("Review failures in metadata_enrichment_report.json before proceeding.")
        return 1
    if scope_issues:
        print("Required scope metadata is incomplete. Do NOT run Stage 07 or Stage 08.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
