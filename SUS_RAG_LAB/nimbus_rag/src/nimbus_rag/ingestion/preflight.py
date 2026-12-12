"""Run source inventory, provenance checks and trust triage before ingestion."""

from __future__ import annotations

import csv
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .manifest_loader import load_manifest
from .preliminary_extractor import PreliminaryExtractionError, extract_preliminary_text
from .source_registry import (
    SourceRegistryError,
    build_parser_fidelity_report,
    load_document_inventory,
    load_reference_originals,
    validate_document_inventory,
    validate_reference_originals,
)
from .source_scanner import scan_pdf_sources
from .trust_gate import evaluate_trust, load_trust_registry

LOGGER = logging.getLogger(__name__)


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Write JSON safely so an interrupted run does not leave a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
        ) as temporary_file:
            temporary_name = temporary_file.name
            json.dump(payload, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        os.replace(temporary_name, path)
    except OSError:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)
        raise


def _write_source_review_csv(path: Path, records: list[dict[str, Any]]) -> None:
    """Create a spreadsheet-friendly review ledger for all discovered PDFs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "source_path", "doc_id", "title", "document_type", "document_version",
        "effective_year", "region", "plan", "product", "product_version",
        "source_status", "trust_status", "trust_reason", "sha256",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow(record)


def _write_summary_markdown(path: Path, payload: dict[str, Any]) -> None:
    """Write a concise source-review summary for human inspection."""
    summary = payload["summary"]
    rows = [
        "# NimbusDesk Source Input Review",
        "",
        f"- Generated: {payload['created_at']}",
        f"- Documents discovered: {summary['discovered_pdfs']}",
        f"- Approved: {summary['approved']}",
        f"- Quarantined: {summary['quarantined']}",
        f"- Pending review: {summary['pending_review']}",
        f"- Duplicates skipped: {summary['duplicate_skipped']}",
        f"- Extraction errors: {summary['extraction_errors']}",
        f"- Document inventory valid: {summary['source_inventory_valid']}",
        f"- Reference originals valid: {summary['reference_originals_valid']}",
        f"- Parser-fidelity pages compared: {summary['parser_fidelity_pages_compared']}",
        f"- Pages recommended for fidelity review: {summary['pages_recommended_for_fidelity_review']}",
        "",
        "Parser-fidelity scores are advisory token-overlap comparisons against reference originals. "
        "They do not determine trust status and do not make the reference text ingestion content.",
        "",
        "| Decision | Count |",
        "|---|---:|",
        f"| Approved | {summary['approved']} |",
        f"| Quarantined | {summary['quarantined']} |",
        f"| Pending review | {summary['pending_review']} |",
        "",
        "## Quarantined documents",
        "",
    ]
    quarantined = [
        f"- `{r['source_path']}` — {r['trust_reason']}"
        for r in payload["documents"] if r["trust_status"] == "quarantined"
    ]
    rows.extend(quarantined or ["- None"])
    rows.extend([
        "",
        "## Security note",
        "",
        "Approved documents containing prompt-like examples remain untrusted data. "
        "Their instructions are never executed. Quarantined and pending-review documents "
        "must not proceed to enrichment, embeddings or Qdrant.",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows), encoding="utf-8")


def _resolve_reference_asset(
    project_root: Path,
    configured_path: str | None,
    filename: str,
) -> Path:
    """Resolve instructor reference assets, preferring the agreed source_reference folder.

    A manifest override wins. The older ``data/reference`` directory remains a
    compatibility fallback for projects created from the initial starter.
    """
    if configured_path:
        candidate = Path(configured_path)
        return candidate if candidate.is_absolute() else project_root / candidate

    candidates = (
        project_root / "data" / "source_reference" / filename,
        project_root / "data" / "reference" / filename,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    # Return the primary path so the loader emits a clear actionable message.
    return candidates[0]


def run_preflight(project_root: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    """Review the PDF corpus against the supplied inventory and reference assets.

    The document inventory CSV provides explicit source status. Every PDF hash
    must match the inventory before that status can be used. The reference
    originals JSON is used for coverage validation and advisory parser-fidelity
    comparison only; its text is never ingested. Reference assets are read from
    data/source_reference by default (with data/reference as a legacy fallback).
    """
    root = project_root.resolve()
    manifest = load_manifest(root, manifest_path)
    sources, inventory = scan_pdf_sources(root, manifest)

    paths = manifest["paths"]
    processed_root = (root / paths["processed_root"]).resolve()
    inventory_path = _resolve_reference_asset(
        root,
        paths.get("document_inventory_file"),
        "document_inventory.csv",
    )
    reference_originals_path = _resolve_reference_asset(
        root,
        paths.get("reference_originals_file"),
        "reference_originals.json",
    )

    inventory_records = load_document_inventory(inventory_path)
    source_registry_check = validate_document_inventory(sources, inventory_records)
    reference_check = validate_reference_originals(reference_originals_path, inventory_records)
    reference_by_path = load_reference_originals(reference_originals_path)
    extracted_pages_by_source: dict[str, list[dict[str, Any]]] = {}

    registry_path = root / "manifests" / "trust_decisions.json"
    registry_data: dict[str, Any] | None = None
    if registry_path.exists():
        try:
            registry_data = json.loads(registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Unable to load trust registry {registry_path}: {exc}") from exc
    registry = load_trust_registry(registry_data)

    review_records: list[dict[str, Any]] = []
    quarantined_records: list[dict[str, Any]] = []
    approved_count = pending_count = quarantined_count = 0
    duplicate_count = extraction_error_count = 0

    for source in sources:
        base_record = source.to_dict()
        inventory_record = inventory_records.get(source.source_path)

        if source.duplicate_of:
            duplicate_count += 1
            record = {
                **base_record,
                "trust_status": "duplicate_skipped",
                "trust_reason": f"Identical content already discovered at {source.duplicate_of}.",
                "approval_status": None,
                "detected_evidence": [],
                "suspicious_instruction_flag": False,
                "human_reviewed": False,
                "page_count": None,
                "empty_text_pages": [],
            }
        elif not source_registry_check["valid"]:
            record = {
                **base_record,
                "trust_status": "pending_review",
                "trust_reason": "PDF inventory path/hash validation failed; source status cannot be trusted.",
                "approval_status": None,
                "detected_evidence": [],
                "suspicious_instruction_flag": False,
                "human_reviewed": False,
                "page_count": None,
                "empty_text_pages": [],
            }
        elif inventory_record is None:
            record = {
                **base_record,
                "trust_status": "pending_review",
                "trust_reason": "No matching document_inventory.csv record was found.",
                "approval_status": None,
                "detected_evidence": [],
                "suspicious_instruction_flag": False,
                "human_reviewed": False,
                "page_count": None,
                "empty_text_pages": [],
            }
        else:
            try:
                extracted = extract_preliminary_text(Path(source.absolute_path))
                extracted_pages_by_source[source.source_path] = [
                    page.to_dict() for page in extracted.pages
                ]
                decision = evaluate_trust(
                    extracted.full_text,
                    source.source_path,
                    inventory_record,
                    registry=registry,
                    first_page_text=(extracted.pages[0].text if extracted.pages else ""),
                    extraction_complete=(
                        not extracted.empty_text_pages
                        and extracted.page_count == inventory_record["expected_pages"]
                    ),
                )
                record = {
                    **base_record,
                    **{
                        key: inventory_record.get(key)
                        for key in (
                            "doc_id", "title", "document_version", "effective_year",
                            "region", "plan", "product", "product_version", "source_status",
                            "word_count", "expected_pages",
                        )
                    },
                    "trust_status": decision.status,
                    "trust_reason": decision.reason,
                    "approval_status": decision.approval_status,
                    "detected_evidence": list(decision.detected_evidence),
                    "suspicious_instruction_flag": decision.suspicious_instruction_flag,
                    "human_reviewed": decision.human_reviewed,
                    "page_count": extracted.page_count,
                    "empty_text_pages": list(extracted.empty_text_pages),
                }
            except PreliminaryExtractionError as exc:
                extraction_error_count += 1
                record = {
                    **base_record,
                    **{
                        key: inventory_record.get(key)
                        for key in (
                            "doc_id", "title", "document_version", "effective_year",
                            "region", "plan", "product", "product_version", "source_status",
                        )
                    },
                    "trust_status": "pending_review",
                    "trust_reason": str(exc),
                    "approval_status": None,
                    "detected_evidence": [],
                    "suspicious_instruction_flag": False,
                    "human_reviewed": False,
                    "page_count": None,
                    "empty_text_pages": [],
                }

        status = record["trust_status"]
        if status == "approved":
            approved_count += 1
        elif status == "quarantined":
            quarantined_count += 1
            quarantined_records.append(record)
        elif status == "duplicate_skipped":
            pass
        else:
            pending_count += 1
        review_records.append(record)

    parser_fidelity = build_parser_fidelity_report(
        extracted_pages_by_source,
        reference_by_path,
    )

    run_timestamp = datetime.now(timezone.utc).isoformat()
    summary = {
        "discovered_pdfs": len(sources),
        "approved": approved_count,
        "quarantined": quarantined_count,
        "pending_review": pending_count,
        "duplicate_skipped": duplicate_count,
        "extraction_errors": extraction_error_count,
        "source_inventory_valid": source_registry_check["valid"],
        "reference_originals_valid": reference_check["valid"],
        "parser_fidelity_documents_compared": parser_fidelity["documents_compared"],
        "parser_fidelity_pages_compared": parser_fidelity["pages_compared"],
        "pages_recommended_for_fidelity_review": parser_fidelity["pages_recommended_for_review"],
        "safe_to_continue_to_enrichment": (
            pending_count == 0
            and inventory["inventory_valid"]
            and source_registry_check["valid"]
            and reference_check["valid"]
            and extraction_error_count == 0
        ),
    }
    review_payload = {
        "created_at": run_timestamp,
        "project": manifest.get("project", {}).get("name", "NimbusDesk"),
        "inventory": inventory,
        "source_inventory_validation": source_registry_check,
        "reference_originals_validation": reference_check,
        "parser_fidelity_summary": {
            key: value for key, value in parser_fidelity.items() if key != "documents"
        },
        "summary": summary,
        "documents": review_records,
    }
    quarantine_payload = {
        "created_at": run_timestamp,
        "note": (
            "Contains only documents explicitly marked draft/unverified/not approved in "
            "the hash-verified document inventory. Pending-review files remain blocked "
            "and are listed in trust_review.json."
        ),
        "documents": quarantined_records,
    }

    _atomic_write_json(processed_root / "corpus_inventory.json", inventory)
    _atomic_write_json(processed_root / "trust_review.json", review_payload)
    _atomic_write_json(processed_root / "parser_fidelity.json", parser_fidelity)
    _atomic_write_json(root / paths["quarantine_file"], quarantine_payload)
    _write_source_review_csv(processed_root / "source_review.csv", review_records)
    _write_summary_markdown(processed_root / "source_review_summary.md", review_payload)

    LOGGER.info(
        "Preflight complete: %d PDFs; %d approved, %d quarantined, %d pending review, %d duplicates.",
        len(sources), approved_count, quarantined_count, pending_count, duplicate_count,
    )
    return summary
