"""End-to-end tests for source qualification and trust review."""

import csv
import json
from pathlib import Path

import pymupdf

from nimbus_rag.ingestion.preflight import run_preflight
from nimbus_rag.ingestion.source_scanner import calculate_sha256


def _create_pdf(path: Path, status_line: str) -> None:
    """Create a one-page PDF for an isolated workflow test."""
    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), f"Document type: sample | Status: {status_line}\\nSample policy evidence.")
    document.save(path)
    document.close()


def test_preflight_uses_hash_verified_inventory_and_reference_assets(tmp_path: Path) -> None:
    groups = [
        ("access_policies", "access_policy", 2),
        ("service_agreements", "sla", 1),
    ]
    group_config = []
    documents = []
    for folder, document_type, count in groups:
        group_config.append({
            "group_id": folder,
            "folder": folder,
            "document_type": document_type,
            "expected_pdf_count": count,
        })
        for index in range(count):
            status = "Approved" if len(documents) < 2 else "Draft - not approved"
            name = f"doc-{index + 1:02d}.pdf"
            pdf_path = tmp_path / "data/input" / folder / name
            _create_pdf(pdf_path, status)
            source_path = f"{folder}/{name}"
            documents.append((source_path, pdf_path, status))

    reference_dir = tmp_path / "data/source_reference"
    reference_dir.mkdir(parents=True)
    csv_path = reference_dir / "document_inventory.csv"
    fields = [
        "path", "title", "doc_id", "type", "version", "year", "region", "plan",
        "product", "product_version", "status", "pages", "word_count", "sha256",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index, (source_path, pdf_path, status) in enumerate(documents, start=1):
            source_group = source_path.split("/", 1)[0]
            source_type = next(item[1] for item in groups if item[0] == source_group)
            writer.writerow({
                "path": source_path, "title": f"Doc {index}", "doc_id": f"DOC-{index}",
                "type": source_type, "version": "2026.1", "year": "2026", "region": "Global",
                "plan": "All plans", "product": "", "product_version": "", "status": status,
                "pages": "1", "word_count": "5", "sha256": calculate_sha256(pdf_path),
            })

    reference_payload = {
        "not_an_ingestion_input": True,
        "description": "Reference text only.",
        "documents": [
            {"source_file": source_path, "pages": [{"page": 1, "original_text": "Reference text"}]}
            for source_path, _, _ in documents
        ],
    }
    (reference_dir / "reference_originals.json").write_text(
        json.dumps(reference_payload), encoding="utf-8"
    )

    manifest = {
        "project": {"name": "NimbusDesk test"},
        "paths": {
            "input_root": "data/input",
            "processed_root": "data/processed",
            "quarantine_file": "data/processed/quarantine.json",
        },
        "discovery": {
            "inventory_expectations": {
                "expected_total_pdfs": 3,
                "expected_pdfs_by_group": {"access_policies": 2, "service_agreements": 1},
                "on_count_mismatch": "stop_and_report_inventory_difference",
            }
        },
        "groups": group_config,
        "trust": {},
    }
    (tmp_path / "processing_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    (tmp_path / "manifests").mkdir()
    (tmp_path / "manifests/trust_decisions.json").write_text(
        json.dumps({"version": 1, "decisions": []}), encoding="utf-8"
    )

    summary = run_preflight(tmp_path)

    assert summary["discovered_pdfs"] == 3
    assert summary["approved"] == 2
    assert summary["quarantined"] == 1
    assert summary["pending_review"] == 0
    assert summary["source_inventory_valid"] is True
    assert summary["reference_originals_valid"] is True
    assert summary["safe_to_continue_to_enrichment"] is True

    review = json.loads((tmp_path / "data/processed/trust_review.json").read_text())
    quarantine = json.loads((tmp_path / "data/processed/quarantine.json").read_text())
    assert len(review["documents"]) == 3
    assert len(quarantine["documents"]) == 1
    assert (tmp_path / "data/processed/source_review.csv").is_file()
    assert (tmp_path / "data/processed/source_review_summary.md").is_file()
    fidelity_path = tmp_path / "data/processed/parser_fidelity.json"
    assert fidelity_path.is_file()
    fidelity = json.loads(fidelity_path.read_text())
    assert fidelity["not_used_for_trust_decisions"] is True
    assert fidelity["pages_compared"] == 3


def test_supplied_corpus_routes_27_approved_and_3_quarantined(
    tmp_path: Path, monkeypatch
) -> None:
    """Exercise the real instructor registry while stubbing access to local PDFs.

    The actual PDFs reside in the user's WSL workspace and are not bundled in
    this package. This test uses their registered hashes and authoring page text
    to verify the decision logic end to end without pretending to hash PDFs.
    """
    import shutil

    from nimbus_rag.ingestion import preflight as preflight_module
    from nimbus_rag.ingestion.preliminary_extractor import (
        ExtractedPage,
        PreliminaryDocumentText,
    )
    from nimbus_rag.ingestion.source_registry import (
        load_document_inventory,
        load_reference_originals,
    )
    from nimbus_rag.ingestion.source_scanner import SourceDocument

    package_root = Path(__file__).resolve().parents[1]
    package_reference = package_root / "data" / "source_reference"
    test_reference = tmp_path / "data" / "source_reference"
    test_reference.mkdir(parents=True)
    shutil.copy2(package_reference / "document_inventory.csv", test_reference)
    shutil.copy2(package_reference / "reference_originals.json", test_reference)

    # A minimal project manifest; scan_pdf_sources is stubbed below because the
    # actual 30 PDF files are intentionally not shipped inside the code bundle.
    manifest = {
        "project": {"name": "NimbusDesk test"},
        "paths": {
            "input_root": "data/input",
            "processed_root": "data/processed",
            "quarantine_file": "data/processed/quarantine.json",
        },
        "discovery": {},
        "groups": [
            {"group_id": group, "folder": group, "document_type": document_type}
            for group, document_type in (
                ("access_policies", "access_policy"),
                ("service_agreements", "sla"),
                ("support_guides", "support_guide"),
                ("internal_memos", "memo"),
            )
        ],
        "trust": {},
    }
    (tmp_path / "processing_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    (tmp_path / "manifests").mkdir()
    (tmp_path / "manifests" / "trust_decisions.json").write_text(
        json.dumps({"version": 1, "decisions": []}), encoding="utf-8"
    )

    inventory_records = load_document_inventory(
        test_reference / "document_inventory.csv"
    )
    reference_by_path = load_reference_originals(
        test_reference / "reference_originals.json"
    )
    sources = []
    group_counts: dict[str, int] = {
        "access_policies": 0,
        "service_agreements": 0,
        "support_guides": 0,
        "internal_memos": 0,
    }
    for source_path, metadata in inventory_records.items():
        group_id = source_path.split("/", 1)[0]
        group_counts[group_id] += 1
        sources.append(
            SourceDocument(
                source_path=source_path,
                absolute_path=str(tmp_path / "data" / "input" / source_path),
                group_id=group_id,
                document_type=metadata["document_type"],
                file_size_bytes=1,
                sha256=metadata["sha256"],
            )
        )

    def fake_scan(_root: Path, _manifest: dict):
        return sources, {
            "input_root": str(tmp_path / "data" / "input"),
            "expected_total_pdfs": 30,
            "actual_total_pdfs": 30,
            "group_counts": group_counts,
            "duplicate_count": 0,
            "unknown_group_files": [],
            "mismatches": [],
            "inventory_valid": True,
        }

    def fake_extract(pdf_path: Path) -> PreliminaryDocumentText:
        source_path = pdf_path.relative_to(tmp_path / "data" / "input").as_posix()
        pages = reference_by_path[source_path]["pages"]
        extracted_pages = tuple(
            ExtractedPage(page=int(item["page"]), text=str(item["original_text"]))
            for item in pages
        )
        all_text = "\n\n".join(item.text for item in extracted_pages)
        return PreliminaryDocumentText(
            page_count=len(extracted_pages),
            pages=extracted_pages,
            full_text=all_text,
            empty_text_pages=(),
        )

    monkeypatch.setattr(preflight_module, "scan_pdf_sources", fake_scan)
    monkeypatch.setattr(preflight_module, "extract_preliminary_text", fake_extract)

    summary = run_preflight(tmp_path)

    assert summary["discovered_pdfs"] == 30
    assert summary["approved"] == 27
    assert summary["quarantined"] == 3
    assert summary["pending_review"] == 0
    assert summary["source_inventory_valid"] is True
    assert summary["reference_originals_valid"] is True
    assert summary["parser_fidelity_pages_compared"] == 130
    assert summary["safe_to_continue_to_enrichment"] is True

    review = json.loads((tmp_path / "data/processed/trust_review.json").read_text())
    quarantine = json.loads((tmp_path / "data/processed/quarantine.json").read_text())
    fidelity = json.loads((tmp_path / "data/processed/parser_fidelity.json").read_text())
    assert len(review["documents"]) == 30
    assert len(quarantine["documents"]) == 3
    assert fidelity["reference_originals_are_not_ingestion_input"] is True
