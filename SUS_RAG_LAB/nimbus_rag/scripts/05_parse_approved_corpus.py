"""Parse approved NimbusDesk PDFs using the parser strategy in processing_manifest.json.

This stage stops at canonical page-level extraction. It does not perform metadata
 enrichment, chunking, embedding, PostgreSQL writes, or Qdrant upserts.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from dotenv import load_dotenv  # noqa: E402
from nimbus_rag.ingestion.parser_comparison import (  # noqa: E402
    ParsedPage,
    parse_with_llamaparse,
    parse_with_pypdf,
)

LOGGER = logging.getLogger("nimbusdesk.batch_parser")
APPROVED_STATUSES = {"approved", "published", "active", "current"}


class BatchParseError(RuntimeError):
    """Raised when corpus-level safety preconditions are not satisfied."""


def read_json(path: Path) -> Any:
    """Read UTF-8 JSON and include the path in parse errors."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BatchParseError(f"Required file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise BatchParseError(
            f"Invalid JSON in {path} at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc


def write_json(path: Path, payload: Any) -> None:
    """Write stable, readable JSON and create parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


def sha256_file(path: Path) -> str:
    """Calculate SHA-256 without reading the full PDF into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalise_source_path(value: str) -> str:
    return value.strip().replace("\\", "/").lstrip("./")


def load_inventory(path: Path) -> dict[str, dict[str, str]]:
    """Load the instructor-supplied source inventory keyed by relative PDF path."""
    if not path.is_file():
        raise BatchParseError(f"Source inventory not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise BatchParseError(f"Source inventory has no CSV header: {path}")
        path_field = "path" if "path" in reader.fieldnames else "source_path"
        if path_field not in reader.fieldnames or "sha256" not in reader.fieldnames:
            raise BatchParseError(
                "document_inventory.csv must contain path/source_path and sha256 columns."
            )
        return {
            normalise_source_path(row.get(path_field, "")): {
                key: (value or "").strip() for key, value in row.items() if key
            }
            for row in reader
            if row.get(path_field)
        }


def load_reference_pages(path: Path) -> dict[str, dict[int, str]]:
    """Load reference originals strictly for extraction QA, never as ingestion text."""
    if not path.is_file():
        LOGGER.warning("Reference originals unavailable; QA will use PDF page count only.")
        return {}
    payload = read_json(path)
    if payload.get("not_an_ingestion_input") is not True:
        raise BatchParseError(
            "reference_originals.json must declare not_an_ingestion_input=true."
        )
    result: dict[str, dict[int, str]] = {}
    for document in payload.get("documents", []):
        source_path = normalise_source_path(document.get("source_file", ""))
        result[source_path] = {
            int(page["page"]): str(page.get("original_text", ""))
            for page in document.get("pages", [])
        }
    return result


def token_recall(parsed_text: str, reference_text: str) -> float | None:
    """Advisory reference-token recall; not an answer-accuracy score."""
    tokens = lambda value: set(re.findall(r"[a-z0-9]+(?:[.'_%/-][a-z0-9]+)*", value.lower()))
    reference_tokens = tokens(reference_text)
    if not reference_tokens:
        return None
    return round(len(reference_tokens & tokens(parsed_text)) / len(reference_tokens), 4)


def validate_pages(
    pages: list[ParsedPage],
    expected_page_count: int,
    reference_pages: dict[int, str] | None,
) -> dict[str, Any]:
    """Run inexpensive structural and text-fidelity checks before accepting output."""
    reasons: list[str] = []
    page_numbers = [page.page_number for page in pages]
    expected_numbers = list(range(1, expected_page_count + 1))
    if page_numbers != expected_numbers:
        reasons.append(
            f"Page sequence mismatch: expected {expected_numbers}, received {page_numbers}."
        )
    failed_pages = [page.page_number for page in pages if not page.success]
    if failed_pages:
        reasons.append(f"Parser reported errors on pages: {failed_pages}.")

    page_map = {page.page_number: page for page in pages}
    empty_pages = [
        number for number in expected_numbers
        if not (page_map.get(number) and page_map[number].text.strip())
    ]
    if empty_pages:
        reasons.append(f"No extracted text on PDF pages: {empty_pages}.")

    recalls: list[float] = []
    low_recall_pages: list[dict[str, Any]] = []
    if reference_pages:
        if sorted(reference_pages) != expected_numbers:
            reasons.append(
                "Reference-original page count does not match the PDF page count."
            )
        for number, reference_text in sorted(reference_pages.items()):
            parsed_text = page_map.get(number).text if page_map.get(number) else ""
            score = token_recall(parsed_text, reference_text)
            if score is not None:
                recalls.append(score)
                if score < 0.75:
                    low_recall_pages.append({"page": number, "recall": score})
        if low_recall_pages:
            reasons.append(
                "Reference-token recall is below 0.75 on one or more pages: "
                f"{low_recall_pages}."
            )

    mean_recall = round(sum(recalls) / len(recalls), 4) if recalls else None
    if mean_recall is not None and mean_recall < 0.90:
        reasons.append(
            f"Mean reference-token recall {mean_recall:.4f} is below the 0.90 QA threshold."
        )

    return {
        "passed": not reasons,
        "expected_page_count": expected_page_count,
        "extracted_page_count": len(pages),
        "empty_pages": empty_pages,
        "failed_pages": failed_pages,
        "mean_reference_token_recall": mean_recall,
        "minimum_page_reference_token_recall": min(recalls) if recalls else None,
        "low_recall_pages": low_recall_pages,
        "reasons": reasons,
        "reference_originals_used_for_qa_only": bool(reference_pages),
    }


def run_one_parser(
    parser_name: str,
    pdf_path: Path,
    api_key: str | None,
    tier: str,
) -> tuple[list[ParsedPage], float, dict[str, Any] | None]:
    """Invoke one configured parser and return normalized pages plus optional raw output."""
    if parser_name == "pypdf":
        pages, elapsed = parse_with_pypdf(pdf_path)
        return pages, elapsed, None
    if parser_name == "llamaparse":
        if not api_key:
            raise RuntimeError("LLAMA_CLOUD_API_KEY is not configured in .env.")
        pages, raw, elapsed = parse_with_llamaparse(pdf_path, api_key=api_key, tier=tier)
        return pages, elapsed, raw
    raise RuntimeError(f"Unsupported parser in processing_manifest.json: {parser_name!r}")


def save_raw_llamaparse(
    output_root: Path, group_id: str, stem: str, raw: dict[str, Any]
) -> str:
    path = output_root / "_raw_llamaparse" / group_id / f"{stem}.json"
    write_json(path, raw)
    return str(path)


def build_corpus_plan(
    root: Path,
    manifest: dict[str, Any],
    inventory: dict[str, dict[str, str]],
    trust_review: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Validate corpus counts and return only approved PDFs for parser execution."""
    input_root = root / manifest["paths"]["input_root"]
    if not input_root.is_dir():
        raise BatchParseError(f"PDF input folder not found: {input_root}")

    pdf_files = sorted(input_root.rglob("*.pdf"))
    expectations = manifest.get("discovery", {}).get("inventory_expectations", {})
    expected_total = int(expectations.get("expected_total_pdfs", len(pdf_files)))
    if len(pdf_files) != expected_total:
        raise BatchParseError(
            f"Expected {expected_total} PDFs from manifest; discovered {len(pdf_files)}."
        )

    expected_by_group = expectations.get("expected_pdfs_by_group", {})
    actual_by_group: dict[str, int] = {}
    for pdf_path in pdf_files:
        relative = pdf_path.relative_to(input_root).as_posix()
        group_id = relative.split("/", 1)[0]
        actual_by_group[group_id] = actual_by_group.get(group_id, 0) + 1
    if expected_by_group and actual_by_group != expected_by_group:
        raise BatchParseError(
            f"PDF counts by group do not match manifest. Expected {expected_by_group}; "
            f"discovered {actual_by_group}."
        )

    groups = {item["group_id"]: item for item in manifest.get("groups", [])}
    trust_records = {
        normalise_source_path(item.get("source_path", "")): item
        for item in trust_review.get("documents", [])
        if item.get("source_path")
    }
    approved: list[dict[str, Any]] = []
    counts = {"approved": 0, "quarantined": 0, "pending_review": 0, "other": 0}

    for pdf_path in pdf_files:
        source_path = pdf_path.relative_to(input_root).as_posix()
        group_id = source_path.split("/", 1)[0]
        group_config = groups.get(group_id)
        if not group_config:
            raise BatchParseError(f"No manifest group configuration for {source_path}.")

        trust_record = trust_records.get(source_path)
        if not trust_record:
            raise BatchParseError(f"No trust-review record for {source_path}; rerun preflight.")
        trust_status = str(trust_record.get("trust_status", "other")).lower()
        if trust_status not in counts:
            counts["other"] += 1
            continue
        counts[trust_status] += 1

        if trust_status != "approved":
            continue

        inventory_record = inventory.get(source_path)
        if not inventory_record:
            raise BatchParseError(f"Source missing from document_inventory.csv: {source_path}.")
        inventory_status = inventory_record.get("status", "").lower()
        if inventory_status not in APPROVED_STATUSES:
            raise BatchParseError(
                f"Inventory status for approved trust record is not approved: "
                f"{source_path} has {inventory_record.get('status')!r}."
            )
        actual_hash = sha256_file(pdf_path)
        inventory_hash = inventory_record.get("sha256", "").lower()
        trust_hash = str(trust_record.get("sha256", "")).lower()
        if not inventory_hash or actual_hash != inventory_hash:
            raise BatchParseError(
                f"SHA-256 mismatch for {source_path}; source file changed or inventory mismatch."
            )
        if trust_hash and actual_hash != trust_hash:
            raise BatchParseError(
                f"SHA-256 differs from trust-review record for {source_path}."
            )

        parsing = group_config.get("parsing", {})
        primary = parsing.get("primary_parser")
        fallback = parsing.get("fallback_parser")
        if primary not in {"pypdf", "llamaparse"} or fallback not in {"pypdf", "llamaparse"}:
            raise BatchParseError(f"Invalid parser strategy for group {group_id}.")
        if primary == fallback:
            raise BatchParseError(f"Primary and fallback parser are identical for {group_id}.")

        approved.append({
            "source_path": source_path,
            "pdf_path": pdf_path,
            "sha256": actual_hash,
            "group_id": group_id,
            "document_type": group_config.get("document_type"),
            "primary_parser": primary,
            "fallback_parser": fallback,
            "llamaparse_tier": parsing.get("llamaparse_tier", "agentic"),
            "inventory": inventory_record,
            "trust": trust_record,
        })

    expected_trust = manifest.get("trust", {}).get("expected_counts_for_evaluation_only", {})
    expected_approved = expected_trust.get("accepted")
    expected_quarantined = expected_trust.get("quarantined")
    if expected_approved is not None and counts["approved"] != int(expected_approved):
        raise BatchParseError(
            f"Trust gate approved {counts['approved']} documents; expected {expected_approved}."
        )
    if expected_quarantined is not None and counts["quarantined"] != int(expected_quarantined):
        raise BatchParseError(
            f"Trust gate quarantined {counts['quarantined']} documents; "
            f"expected {expected_quarantined}."
        )
    if counts["pending_review"] or counts["other"]:
        raise BatchParseError(
            "Trust review is not final: pending/other documents exist. "
            f"Counts: {counts}. Resolve them before batch parsing."
        )
    return approved, counts


def parse_document(
    item: dict[str, Any],
    output_root: Path,
    reference_pages_by_source: dict[str, dict[int, str]],
    api_key: str | None,
) -> dict[str, Any]:
    """Run primary parser; use the configured fallback only after an error or failed QA."""
    source_path = item["source_path"]
    pdf_path: Path = item["pdf_path"]
    group_id = item["group_id"]
    reference_pages = reference_pages_by_source.get(source_path)

    # Use pypdf only to establish the physical PDF page count; parsing is still strategy-driven.
    try:
        from pypdf import PdfReader
        expected_page_count = len(PdfReader(str(pdf_path), strict=False).pages)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Cannot read PDF page count for {source_path}: {exc}") from exc

    attempts: list[dict[str, Any]] = []
    selected_pages: list[ParsedPage] | None = None
    selected_parser: str | None = None
    selected_quality: dict[str, Any] | None = None
    selected_elapsed: float | None = None
    raw_paths: list[str] = []
    last_usable: tuple[list[ParsedPage], str, dict[str, Any], float] | None = None

    for parser_name in (item["primary_parser"], item["fallback_parser"]):
        try:
            pages, elapsed, raw = run_one_parser(
                parser_name,
                pdf_path,
                api_key,
                item["llamaparse_tier"],
            )
            quality = validate_pages(pages, expected_page_count, reference_pages)
            last_usable = (pages, parser_name, quality, elapsed)
            attempt = {
                "parser": parser_name,
                "elapsed_seconds": elapsed,
                "quality_check": quality,
                "error": None,
            }
            if raw is not None:
                raw_path = save_raw_llamaparse(
                    output_root, group_id, pdf_path.stem, raw
                )
                raw_paths.append(raw_path)
                attempt["raw_output_path"] = raw_path
            attempts.append(attempt)
            if quality["passed"]:
                selected_pages = pages
                selected_parser = parser_name
                selected_quality = quality
                selected_elapsed = elapsed
                break
            LOGGER.warning(
                "%s failed QA with %s; trying configured fallback parser.",
                source_path,
                parser_name,
            )
        except Exception as exc:  # noqa: BLE001 - preserve failure and try manifest fallback
            attempts.append({
                "parser": parser_name,
                "elapsed_seconds": None,
                "quality_check": None,
                "error": f"{type(exc).__name__}: {exc}",
            })
            LOGGER.warning("%s parser %s failed: %s", source_path, parser_name, exc)

    status = "parsed" if selected_pages is not None else "needs_review"
    if selected_pages is None and last_usable is not None:
        # Preserve the last usable extraction for inspection without spending another API call.
        selected_pages, selected_parser, selected_quality, selected_elapsed = last_usable

    canonical = {
        "schema_version": "1.0",
        "status": status,
        "source": {
            "source_path": source_path,
            "source_file": pdf_path.name,
            "sha256": item["sha256"],
            "doc_id": item["inventory"].get("doc_id"),
            "document_type": item["document_type"],
            "group_id": group_id,
            "inventory_version": item["inventory"].get("version"),
            "effective_year": item["inventory"].get("year"),
            "region": item["inventory"].get("region"),
            "plan": item["inventory"].get("plan"),
            "product": item["inventory"].get("product"),
            "product_version": item["inventory"].get("product_version"),
            "trust_status": "approved",
        },
        "parser": {
            "selected": selected_parser,
            "primary": item["primary_parser"],
            "fallback": item["fallback_parser"],
            "elapsed_seconds": selected_elapsed,
            "attempts": attempts,
            "raw_llamaparse_outputs": raw_paths,
        },
        "quality_check": selected_quality,
        "parsed_at_utc": datetime.now(timezone.utc).isoformat(),
        "page_count": expected_page_count,
        "pages": [page.to_dict() for page in selected_pages] if selected_pages else [],
        "downstream_allowed": bool(status == "parsed" and selected_quality and selected_quality["passed"]),
    }

    output_path = output_root / group_id / f"{pdf_path.stem}.json"
    write_json(output_path, canonical)
    canonical["output_path"] = str(output_path)
    return canonical


def markdown_report(report: dict[str, Any]) -> str:
    lines = [
        "# NimbusDesk Batch Parsing Report",
        "",
        f"- Generated UTC: `{report['generated_at_utc']}`",
        f"- Discovered PDFs: **{report['corpus']['discovered_pdfs']}**",
        f"- Approved for parsing: **{report['corpus']['approved']}**",
        f"- Quarantined (not parsed): **{report['corpus']['quarantined']}**",
        f"- Pending review: **{report['corpus']['pending_review']}**",
        f"- Parsed successfully: **{report['summary']['parsed']}**",
        f"- Already parsed and skipped: **{report['summary']['skipped']}**",
        f"- Needs review: **{report['summary']['needs_review']}**",
        "",
        "## Per-document results",
        "",
        "| Source | Parser | Status | Mean reference-token recall | Output |",
        "|---|---|---|---:|---|",
    ]
    for item in report["documents"]:
        quality = item.get("quality_check") or {}
        recall = quality.get("mean_reference_token_recall")
        lines.append(
            f"| `{item['source_path']}` | {item.get('parser_selected') or 'n/a'} "
            f"| {item['status']} | {recall if recall is not None else 'n/a'} "
            f"| `{item.get('output_path', '')}` |"
        )
    lines.extend([
        "",
        "## Safety and scope",
        "",
        "- Only documents marked `approved` by the completed trust review were parsed.",
        "- Quarantined documents were not sent to either parser.",
        "- Reference originals were used only for extraction QA; they were not parser inputs or ingestion documents.",
        "- No metadata enrichment, chunking, embeddings, PostgreSQL writes or Qdrant upserts were performed.",
        "- Reference-token recall is an extraction-overlap diagnostic, not RAG answer accuracy.",
        "- Documents marked `needs_review` must not proceed downstream.",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Parse only trust-approved NimbusDesk PDFs using manifest parser strategies."
    )
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--manifest", type=Path, default=Path("processing_manifest.json"))
    parser.add_argument("--force", action="store_true", help="Reparse outputs even when source hashes match.")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO")
    args = parser.parse_args()

    root = args.project_root.resolve()
    logs_root = root / "logs"
    logs_root.mkdir(parents=True, exist_ok=True)
    log_file = logs_root / "05_parse_approved_corpus.log"
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
        force=True,
    )

    manifest_path = args.manifest if args.manifest.is_absolute() else (root / args.manifest)
    try:
        manifest = read_json(manifest_path)
        paths = manifest["paths"]
        input_root = root / paths["input_root"]
        output_root = root / paths["extracted_root"]
        processed_root = root / paths["processed_root"]
        inventory = load_inventory(root / "data" / "source_reference" / "document_inventory.csv")
        trust_review = read_json(processed_root / "trust_review.json")
        references = load_reference_pages(
            root / "data" / "source_reference" / "reference_originals.json"
        )
        approved_items, counts = build_corpus_plan(root, manifest, inventory, trust_review)

        load_dotenv(root / ".env", override=False)
        api_key_name = manifest.get("parsing", {}).get("llamaparse", {}).get(
            "api_key_env", "LLAMA_CLOUD_API_KEY"
        )
        api_key = os.getenv(api_key_name)

        LOGGER.info(
            "Preflight passed: %d PDFs; %d approved, %d quarantined, %d pending.",
            sum(counts.values()), counts["approved"], counts["quarantined"], counts["pending_review"],
        )

        report_documents: list[dict[str, Any]] = []
        parsed_count = skipped_count = review_count = 0
        for index, item in enumerate(approved_items, start=1):
            source_path = item["source_path"]
            target_path = output_root / item["group_id"] / f"{item['pdf_path'].stem}.json"
            if target_path.is_file() and not args.force:
                try:
                    existing = read_json(target_path)
                    if (
                        existing.get("status") == "parsed"
                        and existing.get("downstream_allowed") is True
                        and existing.get("source", {}).get("sha256") == item["sha256"]
                    ):
                        skipped_count += 1
                        report_documents.append({
                            "source_path": source_path,
                            "status": "skipped_existing",
                            "parser_selected": existing.get("parser", {}).get("selected"),
                            "quality_check": existing.get("quality_check"),
                            "output_path": str(target_path),
                        })
                        LOGGER.info("[%d/%d] SKIP %s (hash unchanged).", index, len(approved_items), source_path)
                        continue
                except Exception:
                    LOGGER.warning("Existing output is invalid; reparsing %s.", source_path)

            LOGGER.info(
                "[%d/%d] Parsing %s (primary=%s, fallback=%s).",
                index, len(approved_items), source_path,
                item["primary_parser"], item["fallback_parser"],
            )
            try:
                result = parse_document(item, output_root, references, api_key)
                status = result["status"]
                if status == "parsed":
                    parsed_count += 1
                else:
                    review_count += 1
                report_documents.append({
                    "source_path": source_path,
                    "status": status,
                    "parser_selected": result["parser"].get("selected"),
                    "quality_check": result.get("quality_check"),
                    "output_path": result.get("output_path"),
                })
                LOGGER.info("[%d/%d] %s %s", index, len(approved_items), status.upper(), source_path)
            except Exception as exc:  # noqa: BLE001 - isolate a document failure, continue batch
                review_count += 1
                LOGGER.exception("Document parsing failed for %s: %s", source_path, exc)
                report_documents.append({
                    "source_path": source_path,
                    "status": "needs_review",
                    "parser_selected": None,
                    "quality_check": None,
                    "error": f"{type(exc).__name__}: {exc}",
                    "output_path": None,
                })

        report = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "corpus": {
                "discovered_pdfs": sum(counts.values()),
                "approved": counts["approved"],
                "quarantined": counts["quarantined"],
                "pending_review": counts["pending_review"],
                "trust_counts": counts,
            },
            "summary": {
                "parsed": parsed_count,
                "skipped": skipped_count,
                "needs_review": review_count,
            },
            "documents": report_documents,
        }
        json_report = output_root / "parse_batch_report.json"
        md_report = output_root / "parse_batch_report.md"
        write_json(json_report, report)
        md_report.parent.mkdir(parents=True, exist_ok=True)
        md_report.write_text(markdown_report(report), encoding="utf-8")

        print("\nNimbusDesk Batch Parsing")
        print(f"Approved documents: {counts['approved']}")
        print(f"Quarantined (not parsed): {counts['quarantined']}")
        print(f"Parsed successfully: {parsed_count}")
        print(f"Skipped existing: {skipped_count}")
        print(f"Needs review: {review_count}")
        print(f"Report: {md_report}")
        return 0 if review_count == 0 else 2

    except BatchParseError as exc:
        LOGGER.error("Batch parsing stopped by safety precondition: %s", exc)
        return 1
    except Exception:
        LOGGER.exception("Unexpected batch parsing failure.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
