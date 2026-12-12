"""Tests for document-inventory and reference-originals validation."""

import csv
import json
from pathlib import Path

from nimbus_rag.ingestion.source_registry import (
    load_document_inventory,
    validate_document_inventory,
    validate_reference_originals,
)
from nimbus_rag.ingestion.source_scanner import SourceDocument


def test_inventory_loader_and_hash_validation(tmp_path: Path) -> None:
    csv_path = tmp_path / "document_inventory.csv"
    row = {
        "path": "access_policies/a.pdf",
        "title": "A",
        "doc_id": "DOC-A",
        "type": "access_policy",
        "version": "2026.1",
        "year": "2026",
        "region": "APAC",
        "plan": "Standard",
        "product": "",
        "product_version": "",
        "status": "Approved",
        "pages": "1",
        "word_count": "10",
        "sha256": "a" * 64,
    }
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)

    records = load_document_inventory(csv_path)
    source = SourceDocument(
        source_path="access_policies/a.pdf",
        absolute_path="/tmp/a.pdf",
        group_id="access_policies",
        document_type="access_policy",
        file_size_bytes=10,
        sha256="a" * 64,
    )
    assert validate_document_inventory([source], records)["valid"] is True

    wrong_type = SourceDocument(
        source_path="access_policies/a.pdf",
        absolute_path="/tmp/a.pdf",
        group_id="access_policies",
        document_type="memo",
        file_size_bytes=10,
        sha256="a" * 64,
    )
    mismatch = validate_document_inventory([wrong_type], records)
    assert mismatch["valid"] is False
    assert mismatch["type_mismatches"] == ["access_policies/a.pdf"]


def test_reference_originals_must_be_marked_not_ingestion_input(tmp_path: Path) -> None:
    reference_path = tmp_path / "reference_originals.json"
    reference_path.write_text(
        json.dumps({"not_an_ingestion_input": True, "documents": [
            {"source_file": "a.pdf", "pages": [{"page": 1, "original_text": "Text"}]}
        ]}),
        encoding="utf-8",
    )
    inventory = {
        "a.pdf": {"expected_pages": 1}
    }
    result = validate_reference_originals(reference_path, inventory)
    assert result["valid"] is True
    assert result["total_reference_pages"] == 1


def test_supplied_reference_assets_cover_expected_corpus() -> None:
    """Keep the instructor reference assets aligned with the 30-PDF corpus."""
    from collections import Counter

    project_root = Path(__file__).resolve().parents[1]
    reference_root = project_root / "data" / "source_reference"
    inventory_path = reference_root / "document_inventory.csv"
    originals_path = reference_root / "reference_originals.json"

    records = load_document_inventory(inventory_path)
    status_counts = Counter(record["source_status"] for record in records.values())
    validation = validate_reference_originals(originals_path, records)

    assert len(records) == 30
    assert status_counts == {
        "Approved": 27,
        "Draft - not approved": 1,
        "Unverified - not approved": 2,
    }
    assert validation["valid"] is True
    assert validation["document_count"] == 30
    assert validation["total_reference_pages"] == 130


def test_preflight_prefers_source_reference_directory(tmp_path: Path) -> None:
    from nimbus_rag.ingestion.preflight import _resolve_reference_asset

    source_reference = tmp_path / "data" / "source_reference"
    legacy_reference = tmp_path / "data" / "reference"
    source_reference.mkdir(parents=True)
    legacy_reference.mkdir(parents=True)
    (source_reference / "document_inventory.csv").write_text("canonical", encoding="utf-8")
    (legacy_reference / "document_inventory.csv").write_text("legacy", encoding="utf-8")

    resolved = _resolve_reference_asset(tmp_path, None, "document_inventory.csv")
    assert resolved == source_reference / "document_inventory.csv"
