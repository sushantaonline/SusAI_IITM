#!/usr/bin/env python3
"""Verify that a metadata-only Stage 07 rebuild preserved parent/child IDs and content.

This is a read-only guard. It does not modify project data, PostgreSQL, or Qdrant.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def load_records(path: Path, id_key: str) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"Expected a JSON array in {path}")
    records: dict[str, dict[str, Any]] = {}
    for row in payload:
        if not isinstance(row, dict) or not row.get(id_key):
            raise ValueError(f"A record in {path} is missing required ID field {id_key!r}")
        key = str(row[id_key])
        if key in records:
            raise ValueError(f"Duplicate {id_key}={key!r} in {path}")
        records[key] = row
    return records


def stable_fields(record: dict[str, Any], fields: tuple[str, ...]) -> tuple[Any, ...]:
    return tuple(record.get(field) for field in fields)


def compare(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]],
            fields: tuple[str, ...], label: str) -> bool:
    before_ids, after_ids = set(before), set(after)
    removed = sorted(before_ids - after_ids)
    added = sorted(after_ids - before_ids)
    changed = sorted(
        key for key in before_ids & after_ids
        if stable_fields(before[key], fields) != stable_fields(after[key], fields)
    )
    print(f"{label}: before={len(before)} after={len(after)}")
    print(f"  IDs added={len(added)} removed={len(removed)} stable-content-changed={len(changed)}")
    if added:
        print(f"  First added IDs: {added[:5]}")
    if removed:
        print(f"  First removed IDs: {removed[:5]}")
    if changed:
        print(f"  First changed IDs: {changed[:5]}")
    return not (added or removed or changed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-children", type=Path, required=True)
    parser.add_argument("--after-children", type=Path, required=True)
    parser.add_argument("--before-parents", type=Path, required=True)
    parser.add_argument("--after-parents", type=Path, required=True)
    args = parser.parse_args()

    before_children = load_records(args.before_children, "chunk_id")
    after_children = load_records(args.after_children, "chunk_id")
    before_parents = load_records(args.before_parents, "parent_id")
    after_parents = load_records(args.after_parents, "parent_id")

    children_ok = compare(
        before_children, after_children,
        ("parent_id", "document_id", "source_path", "page", "page_end", "section", "original_text", "search_text"),
        "Child identity/content",
    )
    parents_ok = compare(
        before_parents, after_parents,
        ("document_id", "source_path", "page", "page_end", "section", "original_text"),
        "Parent identity/content",
    )
    expected_counts_ok = len(after_parents) == 319 and len(after_children) == 700
    print(f"Expected original counts (319 parents / 700 children): {'PASS' if expected_counts_ok else 'FAIL'}")
    if children_ok and parents_ok and expected_counts_ok:
        print("Rebuild stability: PASS — metadata-only rebuild preserved all chunk and parent identities/content.")
        return 0
    print("Rebuild stability: FAIL — STOP. Do not run Stage 08 until the differences are understood.")
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
