"""Discover PDF source files, calculate hashes and validate folder inventory."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


class InventoryError(RuntimeError):
    """Raised when the discovered corpus does not match required expectations."""


@dataclass(frozen=True, slots=True)
class SourceDocument:
    """Stable identity and file facts for one discovered PDF."""

    source_path: str
    absolute_path: str
    group_id: str
    document_type: str
    file_size_bytes: int
    sha256: str
    duplicate_of: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return asdict(self)


def calculate_sha256(file_path: Path, block_size: int = 1024 * 1024) -> str:
    """Calculate a file's SHA-256 hash without loading it all into memory."""
    digest = hashlib.sha256()
    with file_path.open("rb") as file_handle:
        for block in iter(lambda: file_handle.read(block_size), b""):
            digest.update(block)
    return digest.hexdigest()


def scan_pdf_sources(
    project_root: Path, manifest: dict[str, Any]
) -> tuple[list[SourceDocument], dict[str, Any]]:
    """Scan configured group folders and validate expected PDF counts."""
    root = project_root.resolve()
    input_root = (root / manifest["paths"]["input_root"]).resolve()
    if not input_root.is_dir():
        raise InventoryError(f"Input directory does not exist: {input_root}")

    group_by_folder = {
        str(group["folder"]).replace("\\", "/"): group for group in manifest["groups"]
    }
    discovered: list[SourceDocument] = []
    group_counts = {folder: 0 for folder in group_by_folder}
    unknown_group_files: list[str] = []
    first_path_by_hash: dict[str, str] = {}

    for folder, group in group_by_folder.items():
        group_root = input_root / folder
        if not group_root.is_dir():
            raise InventoryError(f"Configured source folder is missing: {group_root}")

        pdf_paths = sorted(
            path for path in group_root.rglob("*")
            if path.is_file() and not path.is_symlink() and path.suffix.lower() == ".pdf"
        )
        for file_path in pdf_paths:
            relative_path = file_path.relative_to(input_root).as_posix()
            sha256 = calculate_sha256(file_path)
            duplicate_of = first_path_by_hash.get(sha256)
            if duplicate_of is None:
                first_path_by_hash[sha256] = relative_path
            group_counts[folder] += 1
            discovered.append(
                SourceDocument(
                    source_path=relative_path,
                    absolute_path=str(file_path.resolve()),
                    group_id=str(group["group_id"]),
                    document_type=str(group["document_type"]),
                    file_size_bytes=file_path.stat().st_size,
                    sha256=sha256,
                    duplicate_of=duplicate_of,
                )
            )

    configured_roots = [(input_root / folder).resolve() for folder in group_by_folder]
    for file_path in sorted(input_root.rglob("*")):
        if file_path.is_symlink() or not file_path.is_file() or file_path.suffix.lower() != ".pdf":
            continue
        resolved = file_path.resolve()
        if not any(resolved.is_relative_to(group_root) for group_root in configured_roots):
            unknown_group_files.append(file_path.relative_to(input_root).as_posix())

    expectations = manifest.get("discovery", {}).get("inventory_expectations", {})
    expected_by_group = expectations.get("expected_pdfs_by_group", {})
    expected_total = expectations.get("expected_total_pdfs")
    mismatches: list[str] = []

    for group in manifest["groups"]:
        folder = str(group["folder"])
        expected = expected_by_group.get(group["group_id"], group.get("expected_pdf_count"))
        if expected is not None and group_counts.get(folder, 0) != int(expected):
            mismatches.append(f"{folder}: expected {expected}, found {group_counts.get(folder, 0)}")

    actual_total = sum(group_counts.values())
    if expected_total is not None and actual_total != int(expected_total):
        mismatches.append(f"total PDFs: expected {expected_total}, found {actual_total}")
    if unknown_group_files:
        mismatches.append("PDFs found outside configured group folders: " + ", ".join(unknown_group_files))

    inventory = {
        "input_root": str(input_root),
        "expected_total_pdfs": expected_total,
        "actual_total_pdfs": actual_total,
        "group_counts": group_counts,
        "duplicate_count": sum(item.duplicate_of is not None for item in discovered),
        "unknown_group_files": unknown_group_files,
        "mismatches": mismatches,
        "inventory_valid": not mismatches,
    }

    if mismatches and expectations.get("on_count_mismatch") == "stop_and_report_inventory_difference":
        raise InventoryError("Corpus inventory mismatch:\n- " + "\n- ".join(mismatches))

    return discovered, inventory
