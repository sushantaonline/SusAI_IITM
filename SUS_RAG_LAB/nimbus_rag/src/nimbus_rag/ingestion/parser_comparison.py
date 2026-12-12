"""Compare the local PDF text parser with LlamaParse on one manifest-selected PDF.

This module deliberately stops before chunking, enrichment, embeddings or storage.
The parser outputs and review report are written to the local extracted-data folder.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from dotenv import load_dotenv

LOGGER = logging.getLogger(__name__)


class ParserComparisonError(RuntimeError):
    """Raised when the parser comparison cannot be completed safely."""


@dataclass(frozen=True)
class ParsedPage:
    """Normalized page output shared by the local and cloud parser adapters."""

    page_number: int
    text: str
    success: bool = True
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return asdict(self)


def _sha256_file(path: Path) -> str:
    """Calculate the source PDF hash in bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as file_handle:
        for block in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    """Write JSON with stable encoding and create parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


def _load_json(path: Path) -> Any:
    """Load JSON and raise a project-specific error on invalid or missing input."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ParserComparisonError(f"Required input file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ParserComparisonError(
            f"Invalid JSON in {path} at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc


def _resolve_path(root: Path, value: str) -> Path:
    """Resolve a manifest path relative to the NimbusDesk project root."""
    candidate = Path(value)
    return candidate if candidate.is_absolute() else (root / candidate).resolve()


def _find_inventory_record(inventory_path: Path, source_path: str) -> dict[str, str]:
    """Find the source row using the CSV's actual path column."""
    try:
        with inventory_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.DictReader(csv_file)
            fields = set(reader.fieldnames or [])
            path_field = "path" if "path" in fields else "source_path"
            if path_field not in fields:
                raise ParserComparisonError(
                    "document_inventory.csv must contain a 'path' or 'source_path' column."
                )
            for row in reader:
                if (row.get(path_field) or "").strip().replace("\\", "/") == source_path:
                    return {key: (value or "").strip() for key, value in row.items() if key}
    except OSError as exc:
        raise ParserComparisonError(f"Unable to read document inventory {inventory_path}: {exc}") from exc

    raise ParserComparisonError(
        f"Source '{source_path}' is missing from document inventory: {inventory_path}"
    )


def _verify_source_is_approved(
    root: Path,
    source_path: str,
    pdf_path: Path,
    expected_sha256: str,
) -> dict[str, Any]:
    """Require both a matching inventory hash and approved preflight status."""
    inventory_path = root / "data" / "source_reference" / "document_inventory.csv"
    inventory_record = _find_inventory_record(inventory_path, source_path)

    csv_hash = inventory_record.get("sha256", "").lower()
    actual_hash = _sha256_file(pdf_path)
    if not csv_hash or actual_hash != csv_hash:
        raise ParserComparisonError(
            f"SHA-256 mismatch for {source_path}: inventory={csv_hash or '<missing>'}, "
            f"actual={actual_hash}. Do not parse this source until reconciled."
        )
    if expected_sha256 and actual_hash != expected_sha256.lower():
        raise ParserComparisonError(
            f"Manifest/inventory SHA-256 mismatch for {source_path}."
        )

    trust_review_path = root / "data" / "processed" / "trust_review.json"
    trust_review = _load_json(trust_review_path)
    records = trust_review.get("documents", [])
    review_record = next(
        (item for item in records if item.get("source_path") == source_path), None
    )
    if review_record is None:
        raise ParserComparisonError(
            f"No source-review entry found for {source_path}; rerun source preflight."
        )
    if review_record.get("trust_status") != "approved":
        raise ParserComparisonError(
            f"Parser comparison blocked: {source_path} has trust_status="
            f"{review_record.get('trust_status')!r}, not 'approved'."
        )

    if inventory_record.get("status", "").strip().lower() not in {
        "approved", "published", "active", "current"
    }:
        raise ParserComparisonError(
            f"Inventory status for {source_path} is not an approved status: "
            f"{inventory_record.get('status')!r}."
        )

    return {
        "source_path": source_path,
        "doc_id": inventory_record.get("doc_id"),
        "title": inventory_record.get("title"),
        "source_status": inventory_record.get("status"),
        "sha256": actual_hash,
        "trust_status": review_record.get("trust_status"),
        "inventory_version": inventory_record.get("version"),
        "inventory_year": inventory_record.get("year"),
        "inventory_region": inventory_record.get("region"),
        "inventory_plan": inventory_record.get("plan"),
    }


def parse_with_pypdf(pdf_path: Path) -> tuple[list[ParsedPage], float]:
    """Extract text from each PDF page with the pypdf baseline parser."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise ParserComparisonError(
            "pypdf is not installed in the active .venv. Install project requirements first."
        ) from exc

    started = time.perf_counter()
    try:
        reader = PdfReader(str(pdf_path), strict=False)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001 - different PDF encryption backends
                raise ParserComparisonError(f"PDF is encrypted and cannot be opened: {pdf_path}") from exc

        pages: list[ParsedPage] = []
        for page_number, page in enumerate(reader.pages, start=1):
            try:
                extracted_text = page.extract_text(extraction_mode="layout") or ""
            except TypeError:
                # Compatibility fallback for pypdf versions without layout extraction.
                extracted_text = page.extract_text() or ""
            pages.append(ParsedPage(page_number, extracted_text.strip()))
    except ParserComparisonError:
        raise
    except Exception as exc:  # noqa: BLE001 - convert PDF parser exceptions consistently
        raise ParserComparisonError(f"pypdf could not parse {pdf_path}: {exc}") from exc

    return pages, round(time.perf_counter() - started, 3)


def _model_to_dict(model: Any) -> Any:
    """Convert SDK response models into JSON-compatible dictionaries."""
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="json")
    if hasattr(model, "to_dict"):
        return model.to_dict()
    if isinstance(model, dict):
        return model
    if isinstance(model, list):
        return [_model_to_dict(item) for item in model]
    if hasattr(model, "__dict__"):
        return {key: _model_to_dict(value) for key, value in vars(model).items() if not key.startswith("_")}
    return model


def _member(value: Any, name: str, default: Any = None) -> Any:
    """Read an attribute from either an SDK model or a dictionary."""
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def parse_with_llamaparse(
    pdf_path: Path,
    api_key: str,
    tier: str = "agentic",
) -> tuple[list[ParsedPage], dict[str, Any], float]:
    """Upload and parse a PDF through the official LlamaCloud Python SDK v2."""
    try:
        from llama_cloud import LlamaCloud
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise ParserComparisonError(
            "llama-cloud is not installed. Install project requirements before parsing."
        ) from exc

    started = time.perf_counter()
    client = None
    try:
        client = LlamaCloud(api_key=api_key)
        uploaded_file = client.files.create(file=str(pdf_path), purpose="parse")
        if not getattr(uploaded_file, "id", None):
            raise ParserComparisonError("LlamaCloud file upload did not return a file ID.")

        # Request per-page Markdown and Markdown table formatting for side-by-side review.
        result = client.parsing.parse(
            file_id=uploaded_file.id,
            tier=tier,
            version="latest",
            expand=["markdown"],
            output_options={
                "markdown": {
                    "tables": {"output_tables_as_markdown": True}
                }
            },
        )
        raw_result = _model_to_dict(result)
        markdown_result = _member(result, "markdown")
        markdown_pages = _member(markdown_result, "pages", []) or []

        pages: list[ParsedPage] = []
        for index, page in enumerate(markdown_pages, start=1):
            page_number = int(_member(page, "page_number", index) or index)
            success = bool(_member(page, "success", True))
            text_value = _member(page, "markdown", "") or ""
            error_value = _member(page, "error")
            pages.append(
                ParsedPage(
                    page_number=page_number,
                    text=str(text_value).strip(),
                    success=success,
                    error=str(error_value) if error_value else None,
                )
            )

        if not pages:
            raise ParserComparisonError(
                "LlamaParse completed but returned no markdown pages. "
                "Check the SDK response expansion and LlamaCloud job status."
            )
        return pages, raw_result, round(time.perf_counter() - started, 3)
    except ParserComparisonError:
        raise
    except Exception as exc:  # noqa: BLE001 - include SDK/API errors in the report
        raise ParserComparisonError(f"LlamaParse request failed: {exc}") from exc
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - cleanup must not hide parse result/errors
                LOGGER.debug("Could not close LlamaCloud client cleanly.", exc_info=True)


def _load_reference_pages(reference_path: Path, source_path: str) -> dict[int, str]:
    """Load page-level authoring originals for comparison only, never ingestion."""
    payload = _load_json(reference_path)
    if payload.get("not_an_ingestion_input") is not True:
        raise ParserComparisonError(
            "reference_originals.json must explicitly declare not_an_ingestion_input=true."
        )
    document = next(
        (item for item in payload.get("documents", []) if item.get("source_file") == source_path),
        None,
    )
    if document is None:
        raise ParserComparisonError(
            f"No reference-original pages found for comparison document {source_path}."
        )
    return {
        int(page["page"]): str(page.get("original_text", ""))
        for page in document.get("pages", [])
    }


def _tokens(text: str) -> set[str]:
    """Create a conservative lowercase token set for advisory overlap scoring."""
    return set(re.findall(r"[a-z0-9]+(?:[.'_%/-][a-z0-9]+)*", text.lower()))


def _reference_overlap(parsed_text: str, reference_text: str) -> float | None:
    """Return reference-token recall; this is advisory, not an accuracy probability."""
    reference_tokens = _tokens(reference_text)
    if not reference_tokens:
        return None
    return round(len(reference_tokens & _tokens(parsed_text)) / len(reference_tokens), 4)


def _marker_counts(text: str) -> dict[str, int]:
    """Count important RAG fidelity markers without interpreting their meaning."""
    patterns = {
        "negation_terms": r"\b(?:not|never|cannot|can't|no)\b",
        "percentages": r"\b\d+(?:\.\d+)?\s*%",
        "currency_amounts": r"(?:\$|USD\s*)\s?\d[\d,]*(?:\.\d{1,2})?",
        "version_strings": r"\b(?:v(?:ersion)?\s*)?\d+(?:\.\d+)+(?:[a-z0-9.-]*)\b",
        "error_codes": r"\bE\d{2}\b",
        "organization_or_job_ids": r"\b(?:ORG|JOB|APR)-\d{6}\b",
        "table_like_rows": r"(?m)^\s*\|.+\|\s*$",
    }
    return {name: len(re.findall(pattern, text, flags=re.IGNORECASE)) for name, pattern in patterns.items()}


def _page_metrics(
    parser_pages: Iterable[ParsedPage],
    reference_pages: dict[int, str],
) -> list[dict[str, Any]]:
    """Build per-page metrics aligned to the 1-based reference-original page map."""
    page_map = {page.page_number: page for page in parser_pages}
    results: list[dict[str, Any]] = []
    for page_number in sorted(reference_pages):
        parsed_page = page_map.get(page_number)
        parsed_text = parsed_page.text if parsed_page else ""
        reference_text = reference_pages[page_number]
        results.append({
            "page": page_number,
            "page_present": parsed_page is not None,
            "parse_success": parsed_page.success if parsed_page else False,
            "characters": len(parsed_text),
            "reference_characters": len(reference_text),
            "reference_token_recall": _reference_overlap(parsed_text, reference_text),
            "markers": _marker_counts(parsed_text),
        })
    return results


def _build_markdown_report(report: dict[str, Any]) -> str:
    """Render the comparison result as a short human-review report."""
    lines = [
        "# NimbusDesk Parser Comparison",
        "",
        f"- Source: `{report['source']['source_path']}`",
        f"- SHA-256 verified: `{report['source']['sha256']}`",
        f"- LlamaParse tier: `{report['llamaparse']['tier']}`",
        f"- Generated UTC: `{report['generated_at_utc']}`",
        "",
        "## Parser summary",
        "",
        "| Metric | pypdf | LlamaParse | Reference originals |",
        "|---|---:|---:|---:|",
        f"| Pages | {report['pypdf']['page_count']} | {report['llamaparse']['page_count']} | {report['reference']['page_count']} |",
        f"| Non-empty pages | {report['pypdf']['non_empty_pages']} | {report['llamaparse']['non_empty_pages']} | {report['reference']['non_empty_pages']} |",
        f"| Total characters | {report['pypdf']['total_characters']} | {report['llamaparse']['total_characters']} | {report['reference']['total_characters']} |",
        f"| Elapsed seconds | {report['pypdf']['elapsed_seconds']} | {report['llamaparse']['elapsed_seconds']} | n/a |",
        "",
        "## Page-level reference overlap",
        "",
        "Reference-token recall is a rough text-overlap diagnostic, not a quality score or correctness probability. "
        "Formatting and authoring-original differences can affect the values.",
        "",
        "| Page | pypdf recall | LlamaParse recall |",
        "|---:|---:|---:|",
    ]
    pypdf_map = {item["page"]: item for item in report["pypdf"]["page_metrics"]}
    llama_map = {item["page"]: item for item in report["llamaparse"]["page_metrics"]}
    for page in sorted(report["reference"]["pages"]):
        p = pypdf_map.get(page, {}).get("reference_token_recall")
        l = llama_map.get(page, {}).get("reference_token_recall")
        lines.append(f"| {page} | {p if p is not None else 'n/a'} | {l if l is not None else 'n/a'} |")

    lines.extend([
        "",
        "## Review checklist",
        "",
        "- [ ] Table header-to-value associations are correct.",
        "- [ ] Table row and column order is preserved.",
        "- [ ] Negations and exclusions are preserved (NOT, cannot, can't, not eligible, etc.).",
        "- [ ] Section headings and numbering are preserved.",
        "- [ ] Page boundaries and cross-page continuations are preserved.",
        "- [ ] Exact identifiers, versions, amounts, percentages and commands are preserved.",
        "- [ ] No content is invented or silently omitted.",
        "",
        "## Decision",
        "",
        "**Parser selection: PENDING HUMAN REVIEW.** Do not automatically choose a parser from token-overlap or timing metrics. "
        "Inspect the saved parser outputs and complete the checklist before processing the remaining approved documents.",
        "",
        "## Saved artifacts",
        "",
    ])
    for name, path in report["artifacts"].items():
        lines.append(f"- `{name}`: `{path}`")
    lines.append("")
    return "\n".join(lines)


def run_parser_comparison(project_root: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    """Run the manifest-selected pypdf vs LlamaParse comparison and save all outputs."""
    root = project_root.resolve()
    manifest_file = manifest_path or (root / "processing_manifest.json")
    if not manifest_file.is_absolute():
        manifest_file = root / manifest_file
    manifest = _load_json(manifest_file)

    comparison_config = manifest.get("parsing", {}).get("comparison", {})
    if not comparison_config.get("enabled", False):
        raise ParserComparisonError("Parser comparison is disabled in processing_manifest.json.")

    # The supplied manifest selects pypdf + llamaparse. Keep the implementation aligned.
    parser_names = comparison_config.get("compare_parsers", [])
    if set(parser_names) != {"pypdf", "llamaparse"}:
        raise ParserComparisonError(
            f"This comparison runner expects manifest parsers ['pypdf', 'llamaparse']; got {parser_names}."
        )

    source_path = comparison_config.get("comparison_document")
    if not source_path:
        raise ParserComparisonError("Manifest comparison_document is missing.")
    source_path = str(source_path).replace("\\", "/")
    pdf_path = _resolve_path(root / manifest["paths"]["input_root"], source_path)
    if not pdf_path.is_file():
        raise ParserComparisonError(f"Comparison PDF not found: {pdf_path}")

    source_metadata = _verify_source_is_approved(
        root,
        source_path,
        pdf_path,
        expected_sha256="",
    )

    reference_path = root / "data" / "source_reference" / "reference_originals.json"
    reference_pages = _load_reference_pages(reference_path, source_path)

    # pypdf is the local baseline named by the supplied manifest.
    pypdf_pages, pypdf_elapsed = parse_with_pypdf(pdf_path)
    if not any(page.text.strip() for page in pypdf_pages):
        raise ParserComparisonError("pypdf returned no text for any page; stop for manual inspection.")

    # Load .env only for this process; never print or persist the API key.
    load_dotenv(root / ".env", override=False)
    api_key_name = manifest.get("parsing", {}).get("llamaparse", {}).get(
        "api_key_env", "LLAMA_CLOUD_API_KEY"
    )
    api_key = os.getenv(api_key_name)
    if not api_key:
        raise ParserComparisonError(
            f"{api_key_name} is not set. Add it to the project .env file; do not paste it into source code."
        )
    tier = manifest.get("parsing", {}).get("llamaparse", {}).get("tier", "agentic")
    llamaparse_pages, raw_llamaparse, llamaparse_elapsed = parse_with_llamaparse(
        pdf_path, api_key=api_key, tier=tier
    )

    output_root = root / "data" / "extracted" / "parser_comparison" / pdf_path.stem
    output_root.mkdir(parents=True, exist_ok=True)
    pypdf_path = output_root / "pypdf_pages.json"
    llamaparse_path = output_root / "llamaparse_pages.json"
    raw_path = output_root / "llamaparse_raw.json"
    report_json_path = output_root / "comparison_report.json"
    report_md_path = output_root / "comparison_report.md"

    _write_json(pypdf_path, {
        "parser": "pypdf",
        "source_path": source_path,
        "sha256": source_metadata["sha256"],
        "pages": [page.to_dict() for page in pypdf_pages],
    })
    _write_json(llamaparse_path, {
        "parser": "llamaparse",
        "source_path": source_path,
        "sha256": source_metadata["sha256"],
        "tier": tier,
        "pages": [page.to_dict() for page in llamaparse_pages],
    })
    _write_json(raw_path, raw_llamaparse)

    def parser_summary(pages: list[ParsedPage], elapsed: float) -> dict[str, Any]:
        combined = "\n\n".join(page.text for page in pages)
        return {
            "page_count": len(pages),
            "non_empty_pages": sum(bool(page.text.strip()) for page in pages),
            "failed_pages": [page.page_number for page in pages if not page.success],
            "total_characters": len(combined),
            "elapsed_seconds": elapsed,
            "marker_counts": _marker_counts(combined),
            "page_metrics": _page_metrics(pages, reference_pages),
        }

    reference_combined = "\n\n".join(reference_pages[key] for key in sorted(reference_pages))
    report: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": source_metadata,
        "llamaparse": {
            **parser_summary(llamaparse_pages, llamaparse_elapsed),
            "tier": tier,
        },
        "pypdf": parser_summary(pypdf_pages, pypdf_elapsed),
        "reference": {
            "page_count": len(reference_pages),
            "non_empty_pages": sum(bool(text.strip()) for text in reference_pages.values()),
            "total_characters": len(reference_combined),
            "pages": sorted(reference_pages),
        },
        "review_checks": comparison_config.get("review_checks", []),
        "decision": "pending_human_review",
        "artifacts": {
            "pypdf_pages": str(pypdf_path.relative_to(root)),
            "llamaparse_pages": str(llamaparse_path.relative_to(root)),
            "llamaparse_raw": str(raw_path.relative_to(root)),
            "comparison_report_json": str(report_json_path.relative_to(root)),
            "comparison_report_markdown": str(report_md_path.relative_to(root)),
        },
    }
    _write_json(report_json_path, report)
    report_md_path.write_text(_build_markdown_report(report), encoding="utf-8")

    LOGGER.info(
        "Parser comparison complete: source=%s pages(pypdf=%d, llamaparse=%d, reference=%d). "
        "Decision remains pending human review.",
        source_path, len(pypdf_pages), len(llamaparse_pages), len(reference_pages),
    )
    LOGGER.info("Comparison artifacts: %s", output_root)
    return report
