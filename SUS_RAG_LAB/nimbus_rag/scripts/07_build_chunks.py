#!/usr/bin/env python3
"""Build section-level parents and structure-aware child chunks for NimbusDesk.

Inputs
------
- processing_manifest.json
- data/extracted/parse_batch_report.json
- data/processed/document_metadata.json (created by 06_enrich_metadata.py)
- data/extracted/<source group>/<source PDF stem>.json

Outputs
-------
- data/processed/parents.json
- data/processed/children.json
- data/processed/chunking_report.json
- data/processed/chunking_report.md

This script does not call cloud services and does not write PostgreSQL/Qdrant.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "processing_manifest.json"
BATCH_REPORT_PATH = ROOT / "data/extracted/parse_batch_report.json"
METADATA_PATH = ROOT / "data/processed/document_metadata.json"
EXTRACTED_ROOT = ROOT / "data/extracted"
OUTPUT_ROOT = ROOT / "data/processed"
PARENTS_PATH = OUTPUT_ROOT / "parents.json"
CHILDREN_PATH = OUTPUT_ROOT / "children.json"
REPORT_JSON_PATH = OUTPUT_ROOT / "chunking_report.json"
REPORT_MD_PATH = OUTPUT_ROOT / "chunking_report.md"

TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[._/:-][A-Za-z0-9]+)*|[^\w\s]", re.UNICODE)
MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
NUMBERED_HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+)+)\s+(.{2,120})\s*$")
LIST_RE = re.compile(r"^\s*(?:[-*•+]\s+|\d+[.)]\s+|[a-zA-Z][.)]\s+)")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
TABLE_RE = re.compile(r"^\s*\|.*\|\s*$")


@dataclass
class Block:
    text: str
    page: int
    page_end: int
    kind: str = "prose"  # prose, heading, table, list, code
    heading: str | None = None


@dataclass
class Atom:
    text: str
    page: int
    page_end: int
    protected: bool = False


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def token_count(text: str) -> int:
    return len(TOKEN_RE.findall(text or ""))


def clean_line(line: str) -> str:
    return line.rstrip("\r\n")


def extract_page_text(page: dict[str, Any]) -> str:
    for key in ("original_text", "text", "markdown", "content", "md"):
        value = page.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def heading_value(text: str) -> str | None:
    stripped = text.strip()
    match = MD_HEADING_RE.match(stripped)
    if match:
        return match.group(1).strip()
    match = NUMBERED_HEADING_RE.match(stripped)
    if match:
        return f"{match.group(1)} {match.group(2).strip()}"
    # Short all-caps section headings; avoid treating identifiers/sentences as headings.
    letters = re.sub(r"[^A-Za-z]", "", stripped)
    if 4 <= len(stripped) <= 90 and len(letters) >= 4:
        alpha = [c for c in letters if c.isalpha()]
        if alpha and sum(c.isupper() for c in alpha) / len(alpha) >= 0.92 and not stripped.endswith((".", ";", ",")):
            return stripped
    return None


def page_to_blocks(page_no: int, text: str) -> list[Block]:
    """Split a page into coherent blocks while retaining its source page."""
    lines = [clean_line(x) for x in text.splitlines()]
    blocks: list[Block] = []
    buf: list[str] = []
    kind = "prose"
    in_code = False
    fence = None

    def flush() -> None:
        nonlocal buf, kind
        if buf:
            value = "\n".join(buf).strip("\n")
            if value.strip():
                heading = heading_value(value) if kind == "heading" else None
                blocks.append(Block(value, page_no, page_no, kind, heading))
        buf = []
        kind = "prose"

    for line in lines:
        if not line.strip():
            if in_code:
                buf.append(line)
            else:
                flush()
            continue

        fence_match = FENCE_RE.match(line)
        if fence_match:
            if not in_code:
                flush()
                in_code = True
                fence = fence_match.group(1)
                kind = "code"
            buf.append(line)
            if in_code and line.count(fence) >= 2 and line.strip() != fence:
                # Single-line fenced code block.
                flush()
                in_code = False
                fence = None
            elif in_code and line.strip().startswith(fence) and len(buf) > 1:
                flush()
                in_code = False
                fence = None
            continue
        if in_code:
            buf.append(line)
            continue

        heading = heading_value(line)
        if heading:
            flush()
            blocks.append(Block(line, page_no, page_no, "heading", heading))
            continue

        line_kind = "table" if TABLE_RE.match(line) else ("list" if LIST_RE.match(line) else "prose")
        if buf:
            # Keep contiguous table rows and list/procedure steps together.
            if kind == "table" and line_kind != "table":
                flush()
            elif kind == "list" and line_kind not in ("list", "prose"):
                flush()
            elif kind == "prose" and line_kind in ("table", "list"):
                flush()
        if not buf:
            kind = line_kind
        buf.append(line)

    flush()
    return blocks


def load_parsed_pages(source_path: str) -> list[dict[str, Any]]:
    parsed_path = EXTRACTED_ROOT / Path(source_path).with_suffix(".json")
    if not parsed_path.exists():
        raise FileNotFoundError(f"Parsed JSON missing for {source_path}: {parsed_path}")
    parsed = read_json(parsed_path)
    pages_data = parsed.get("pages") if isinstance(parsed, dict) else None
    if not isinstance(pages_data, list) or not pages_data:
        raise ValueError(f"No pages[] in parsed JSON for {source_path}")
    pages: list[dict[str, Any]] = []
    for idx, page in enumerate(pages_data, start=1):
        if not isinstance(page, dict):
            continue
        number = page.get("page_number", page.get("page", idx))
        try:
            number = int(number)
        except (TypeError, ValueError):
            number = idx
        text = extract_page_text(page)
        if text.strip():
            pages.append({"page": number, "text": text})
    pages.sort(key=lambda x: x["page"])
    if not pages:
        raise ValueError(f"Parsed JSON has no usable page text for {source_path}")
    return pages


def repeated_furniture_lines(pages: list[dict[str, Any]]) -> set[str]:
    """Identify repeated page furniture, including version/scope header lines."""
    counts: Counter[str] = Counter()
    for page in pages:
        seen = set()
        for raw in page["text"].splitlines():
            line = re.sub(r"\s+", " ", raw).strip()
            if line and len(line) <= 180 and line not in seen:
                counts[line] += 1
                seen.add(line)
    threshold = max(2, math.ceil(len(pages) * 0.5))
    candidates = set()
    header_pattern = re.compile(
        r"\b(?:Version\s+|Effective\s+year|Region\s*:|Plan\s*:|"
        r"Document\s+type\s*:|Status\s*:|Owner\s*:|Product\s*:|"
        r"Product\s+version\s*:)",
        re.I,
    )
    for line, count in counts.items():
        if count < threshold:
            continue
        # Repeated explicit page headers are furniture even when they contain a year,
        # version, percentage, or identifier. Other substantive lines remain protected.
        if heading_value(line):
            continue
        if header_pattern.search(line):
            candidates.add(line)
            continue
        if re.search(r"\b(E\d{2,3}|ORG-\d+|JOB-\d+|\d{4}|\$|%|NOT|CANNOT|CAN'T)\b", line, re.I):
            continue
        candidates.add(line)
    return candidates


def make_search_text(original_text: str, furniture: set[str]) -> str:
    kept = []
    explicit_header = re.compile(
        r"\bVersion\s+[^|]+\|\s*Effective\s+year\s+\d{4}\s*\|"
        r".*(?:Region\s*:|Plan\s*:)",
        re.I,
    )
    for raw in original_text.splitlines():
        normalized = re.sub(r"\s+", " ", raw).strip()
        if normalized and (normalized in furniture or explicit_header.search(normalized)):
            continue
        kept.append(raw)
    # Normalize excessive blank lines only. Do not rewrite negations, identifiers, commands or amounts.
    text = "\n".join(kept)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def table_to_natural_language(markdown_table: str) -> str:
    """Convert Markdown table rows into header-labelled sentences for embedding."""
    rows: list[list[str]] = []
    for line in markdown_table.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not cells or all(not cell for cell in cells):
            continue
        if all(re.fullmatch(r":?-{2,}:?", cell.replace(" ", "")) for cell in cells):
            continue
        rows.append(cells)
    if len(rows) < 2:
        return markdown_table
    headers = rows[0]
    sentences = []
    for row in rows[1:]:
        fields = [
            f"{headers[idx]}: {value}"
            for idx, value in enumerate(row)
            if value and idx < len(headers) and headers[idx]
        ]
        if fields:
            sentences.append(". ".join(fields) + ".")
    return "\n".join(sentences) if sentences else markdown_table


def build_search_text(original_text: str, furniture: set[str],
                       section: str | None, metadata: dict[str, Any]) -> str:
    """Build contextual, structure-aware retrieval text while preserving original_text."""
    base = make_search_text(original_text, furniture)
    if not base:
        return ""
    if base.lstrip().startswith("|"):
        base = table_to_natural_language(base)
    context_parts = []
    title = metadata.get("title")
    if title:
        context_parts.append(f"Document: {title}")
    if section and section.strip() and section.strip() not in base:
        context_parts.append(f"Section: {section.strip()}")
    if metadata.get("product") and metadata.get("product_version"):
        context_parts.append(f"Product: {metadata['product']} version {metadata['product_version']}")
    if metadata.get("error_code"):
        context_parts.append(f"Primary error code: {metadata['error_code']}")
    return "\n".join(context_parts + [base]).strip()


def split_long_prose(text: str, page: int, page_end: int, max_tokens: int) -> list[Atom]:
    """Sentence-aware fallback for a very long prose paragraph."""
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", text.strip())
    if len(sentences) <= 1:
        words = text.split()
        parts = []
        step = max(1, max_tokens - 20)
        for start in range(0, len(words), step):
            parts.append(" ".join(words[start:start + max_tokens]))
        return [Atom(part, page, page_end, False) for part in parts if part.strip()]
    atoms: list[Atom] = []
    current: list[str] = []
    current_count = 0
    for sentence in sentences:
        n = token_count(sentence)
        if current and current_count + n > max_tokens:
            atoms.append(Atom(" ".join(current), page, page_end, False))
            current, current_count = [], 0
        if n > max_tokens:
            # Split only an oversized prose sentence; keep table/list/code blocks intact.
            words = sentence.split()
            for start in range(0, len(words), max_tokens - 20):
                piece = " ".join(words[start:start + max_tokens])
                atoms.append(Atom(piece, page, page_end, False))
        else:
            current.append(sentence)
            current_count += n
    if current:
        atoms.append(Atom(" ".join(current), page, page_end, False))
    return atoms


def blocks_to_atoms(blocks: list[dict[str, Any]], max_tokens: int) -> list[Atom]:
    atoms: list[Atom] = []
    for block in blocks:
        text = block["text"].strip()
        if not text:
            continue
        kind = block.get("kind", "prose")
        page = int(block["page"])
        page_end = int(block.get("page_end", page))
        # Table rows, commands, and numbered procedures are indivisible structure units.
        if kind in ("table", "code", "list", "heading"):
            atoms.append(Atom(text, page, page_end, kind in ("table", "code", "list")))
        elif token_count(text) > max_tokens:
            atoms.extend(split_long_prose(text, page, page_end, max_tokens))
        else:
            atoms.append(Atom(text, page, page_end, False))
    return atoms


def build_parents(document: dict[str, Any], pages: list[dict[str, Any]], parent_target: int) -> list[dict[str, Any]]:
    source_path = document["source_path"]
    metadata = document["metadata"]
    all_blocks: list[Block] = []
    for page in pages:
        all_blocks.extend(page_to_blocks(page["page"], page["text"]))
    if not all_blocks:
        raise ValueError(f"No structural blocks created for {source_path}")

    parent_groups: list[tuple[str | None, list[Block]]] = []
    current: list[Block] = []
    current_section: str | None = None
    current_tokens = 0

    def flush_group() -> None:
        nonlocal current, current_tokens
        if current:
            parent_groups.append((current_section, current))
        current = []
        current_tokens = 0

    for block in all_blocks:
        if block.kind == "heading" and current:
            flush_group()
            current_section = block.heading or block.text.strip()
        elif block.kind == "heading" and not current:
            current_section = block.heading or block.text.strip()

        block_tokens = token_count(block.text)
        if current and current_tokens + block_tokens > parent_target:
            # Break only at a structural block boundary; table/list/code block remains intact.
            flush_group()
        current.append(block)
        current_tokens += block_tokens
    flush_group()

    parents: list[dict[str, Any]] = []
    doc_id = metadata["document_id"]
    for idx, (section, group) in enumerate(parent_groups, start=1):
        text = "\n\n".join(b.text for b in group).strip()
        pno = group[0].page
        pend = group[-1].page_end
        parent_id = f"{doc_id[:12]}_p{idx:04d}"
        parents.append({
            "parent_id": parent_id,
            "document_id": doc_id,
            "source_file": metadata.get("source_file") or Path(source_path).name,
            "source_path": source_path,
            "source_address": f"{source_path}#page={pno}" if pno == pend else f"{source_path}#page={pno}-{pend}",
            "page": pno,
            "page_end": pend,
            "section": section or "Unsectioned content",
            "token_count_estimate": token_count(text),
            "original_text": text,
            "blocks": [
                {"text": b.text, "page": b.page, "page_end": b.page_end, "kind": b.kind}
                for b in group
            ],
            "metadata": metadata,
        })
    return parents


def build_children(parents: list[dict[str, Any]], child_target: int, overlap_tokens: int, furniture_by_source: dict[str, set[str]]) -> list[dict[str, Any]]:
    children: list[dict[str, Any]] = []
    for parent in parents:
        atoms = blocks_to_atoms(parent.get("blocks", []), child_target)
        if not atoms:
            continue

        # A heading at a parent start is retained with the first evidence chunk.
        chunks: list[list[Atom]] = []
        current: list[Atom] = []
        current_count = 0
        i = 0
        while i < len(atoms):
            atom = atoms[i]
            n = token_count(atom.text)
            if current and current_count + n > child_target:
                chunks.append(current)
                # Carry whole trailing non-protected atoms up to overlap_tokens.
                overlap: list[Atom] = []
                overlap_count = 0
                for previous in reversed(current):
                    pn = token_count(previous.text)
                    if previous.protected or overlap_count + pn > overlap_tokens:
                        break
                    overlap.insert(0, previous)
                    overlap_count += pn
                current = overlap
                current_count = overlap_count
                # A protected/oversized next atom must be allowed to start alone;
                # otherwise overlap + atom could repeatedly trigger this branch.
                if current_count + n > child_target:
                    current = []
                    current_count = 0
                continue
            current.append(atom)
            current_count += n
            i += 1
        if current:
            chunks.append(current)

        for child_no, chunk_atoms in enumerate(chunks, start=1):
            text = "\n\n".join(a.text for a in chunk_atoms).strip()
            if not text:
                continue
            page = min(a.page for a in chunk_atoms)
            page_end = max(a.page_end for a in chunk_atoms)
            source_path = parent["source_path"]
            metadata = parent["metadata"]
            # Stable ID: source document identity + parent + ordinal + exact chunk content.
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
            chunk_id = f"{parent['parent_id']}_c{child_no:03d}_{digest}"
            search_text = build_search_text(
                text, furniture_by_source.get(source_path, set()),
                parent.get("section"), metadata,
            )
            # Repeated page furniture may remain in original_text for provenance,
            # but must not create searchable vector points.
            if not search_text.strip():
                continue
            children.append({
                "chunk_id": chunk_id,
                "parent_id": parent["parent_id"],
                "document_id": parent["document_id"],
                "source_file": parent["source_file"],
                "source_path": source_path,
                "source_address": f"{source_path}#page={page}" if page == page_end else f"{source_path}#page={page}-{page_end}",
                "page": page,
                "page_end": page_end,
                "section": parent.get("section"),
                "token_count_estimate": token_count(text),
                "original_text": text,
                "search_text": search_text,
                "metadata": metadata,
            })
    return children


def validate_outputs(parents: list[dict[str, Any]], children: list[dict[str, Any]], approved_paths: set[str], quarantined_paths: set[str]) -> dict[str, Any]:
    parent_ids = {p["parent_id"] for p in parents}
    child_ids = [c["chunk_id"] for c in children]
    missing_parent = [c["chunk_id"] for c in children if c["parent_id"] not in parent_ids]
    non_approved = sorted({p["source_path"] for p in parents} - approved_paths)
    quarantined_included = sorted({p["source_path"] for p in parents} & quarantined_paths)
    bad_spans = [c["chunk_id"] for c in children if c["page"] < 1 or c["page_end"] < c["page"]]
    missing_required = [
        c["chunk_id"] for c in children
        if any(c.get(k) is None for k in ("chunk_id", "parent_id", "source_file", "source_path", "page", "page_end", "section", "original_text", "search_text"))
    ]
    duplicate_ids = sorted(k for k, v in Counter(child_ids).items() if v > 1)
    return {
        "parent_id_count": len(parent_ids),
        "child_count": len(children),
        "duplicate_child_ids": duplicate_ids,
        "children_without_parent": missing_parent,
        "non_approved_parent_sources": non_approved,
        "quarantined_sources_in_parents": quarantined_included,
        "invalid_child_page_spans": bad_spans,
        "children_missing_required_fields": missing_required,
        "passed": not any((duplicate_ids, missing_parent, non_approved, quarantined_included, bad_spans, missing_required)),
    }


def write_markdown_report(report: dict[str, Any]) -> None:
    lines = [
        "# NimbusDesk Parent–Child Chunking Report",
        "",
        f"- Generated UTC: `{report['generated_at_utc']}`",
        f"- Approved source documents: **{report['documents_processed']}**",
        f"- Quarantined documents excluded: **{report['quarantined_documents']}**",
        f"- Pages processed: **{report['pages_processed']}**",
        f"- Parent sections: **{report['parent_count']}**",
        f"- Child chunks: **{report['child_count']}**",
        f"- Parent target: **{report['parent_target_tokens']} tokens**",
        f"- Child target / overlap: **{report['child_target_tokens']} / {report['child_overlap_tokens']} tokens**",
        f"- QA: **{'PASS' if report['validation']['passed'] else 'FAIL'}**",
        "",
        "| Document type | Documents | Pages | Parents | Children |",
        "|---|---:|---:|---:|---:|",
    ]
    for dtype, stats in sorted(report["by_document_type"].items()):
        lines.append(f"| {dtype} | {stats['documents']} | {stats['pages']} | {stats['parents']} | {stats['children']} |")
    lines.extend(["", "## QA details", ""])
    for key, value in report["validation"].items():
        if key != "passed":
            lines.append(f"- {key}: `{json.dumps(value, ensure_ascii=False)}`")
    lines.extend([
        "",
        "## Chunking decisions",
        "",
        "- Parents follow logical section headings; a section continues across page boundaries until a new heading or parent-size boundary.",
        "- Table blocks, fenced command/code blocks, and numbered procedures are kept intact where possible, even when they exceed the target.",
        "- Child page/page_end values are calculated from the blocks actually present in that child, not copied from the parent.",
        "- original_text is retained separately from search_text; search_text removes repeated document furniture, labels table rows in natural language, and adds concise source/section context.",
        "- No abbreviation expansions were applied automatically; only verified expansions should be added later.",
        "- No cloud calls, database writes, embeddings or Qdrant upserts were performed.",
        "",
    ])
    REPORT_MD_PATH.write_text("\n".join(lines), encoding="utf-8")



def validate_required_scope_fields(metadata_by_path: dict[str, dict[str, Any]]) -> list[str]:
    """Refuse to chunk documents with missing hard-filter routing metadata."""
    issues: list[str] = []
    for source_path, metadata in sorted(metadata_by_path.items()):
        required = ["document_type", "effective_year", "region", "plan"]
        if metadata.get("document_type") == "support_guide":
            required.extend(["product", "product_version", "error_code"])
        missing = [field for field in required if metadata.get(field) in (None, "")]
        if missing:
            issues.append(f"{source_path}: missing {missing}")
            continue
        if str(metadata.get("region")) not in {"APAC", "EMEA", "Americas", "Global"}:
            issues.append(f"{source_path}: invalid/non-canonical region {metadata.get('region')!r}")
        if str(metadata.get("plan")) not in {"Standard", "Enterprise", "All plans"}:
            issues.append(f"{source_path}: invalid/non-canonical plan {metadata.get('plan')!r}")
        try:
            if int(metadata.get("effective_year")) < 2000:
                raise ValueError
        except (TypeError, ValueError):
            issues.append(f"{source_path}: invalid effective_year {metadata.get('effective_year')!r}")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Build NimbusDesk logical-section parents and child chunks.")
    parser.add_argument("--parent-target", type=int, default=0, help="Override manifest parent token target.")
    parser.add_argument("--child-target", type=int, default=0, help="Override manifest child token target.")
    parser.add_argument("--overlap", type=int, default=-1, help="Override manifest child overlap.")
    parser.add_argument("--self-test", action="store_true", help="Run isolated structure-preservation checks and exit.")
    args = parser.parse_args()

    if args.self_test:
        sample = "## Recovery procedure\n\nUse command E03.\n\n| Code | Meaning |\n|---|---|\n| E03 | Retry after verification |\n\n1. Verify the user.\n2. Run `nimbusctl auth refresh`.\n3. Retry once."
        blocks = page_to_blocks(1, sample)
        assert any(b.kind == "heading" for b in blocks)
        assert any(b.kind == "table" for b in blocks)
        assert any(b.kind == "list" for b in blocks)
        assert "E03" in "\n".join(b.text for b in blocks)
        table_text = "| Priority | Target | Coverage |" + chr(10) + "|---|---|---|" + chr(10) + "| P1 | 4 business hours | Business hours only |"
        natural = table_to_natural_language(table_text)
        assert "Priority: P1" in natural and "Target: 4 business hours" in natural and "Coverage: Business hours only" in natural
        repeated_header = "Version 2026.1 | Effective year 2026 | Region: APAC | Plan: Standard"
        header_pages = [{"page": page_no, "text": repeated_header} for page_no in range(1, 6)]
        furniture = repeated_furniture_lines(header_pages)
        assert repeated_header in furniture
        assert make_search_text(repeated_header, set()) == ""
        assert validate_required_scope_fields({"access_policies/policy.pdf": {
            "document_type": "access_policy", "effective_year": 2026,
            "region": "APAC", "plan": "Standard",
        }}) == []
        assert validate_required_scope_fields({"access_policies/policy.pdf": {
            "document_type": "access_policy", "effective_year": 2026,
            "region": None, "plan": "Standard",
        }})
        atoms = blocks_to_atoms([{"text": " ".join(["protected"] * 160), "page": 1, "page_end": 1, "kind": "table"}, {"text": "tail sentence.", "page": 1, "page_end": 1, "kind": "prose"}], 128)
        test_parent = {"parent_id": "test_parent", "document_id": "test_doc", "source_file": "test.pdf", "source_path": "test.pdf", "page": 1, "page_end": 1, "section": "Test", "metadata": {"document_id": "test_doc"}, "blocks": [{"text": a.text, "page": a.page, "page_end": a.page_end, "kind": "table" if a.protected else "prose"} for a in atoms]}
        test_children = build_children([test_parent], 128, 20, {})
        assert test_children and all(c["original_text"] for c in test_children)
        print("Chunking self-test: PASS (structure preservation, table text, repeated-header suppression, scope validation)")
        return 0

    for required in (MANIFEST_PATH, BATCH_REPORT_PATH, METADATA_PATH):
        if not required.exists():
            print(f"[ERROR] Required input is missing: {required}")
            return 2

    manifest = read_json(MANIFEST_PATH)
    batch = read_json(BATCH_REPORT_PATH)
    metadata_bundle = read_json(METADATA_PATH)
    chunk_cfg = manifest.get("chunking", {})
    parent_target = args.parent_target or int(chunk_cfg.get("parent_target_tokens", 512))
    child_target = args.child_target or int(chunk_cfg.get("child_target_tokens", 128))
    overlap = args.overlap if args.overlap >= 0 else int(chunk_cfg.get("child_overlap_tokens", 20))
    if parent_target < 64 or child_target < 32 or overlap >= child_target:
        print("[ERROR] Invalid chunk sizes: require parent>=64, child>=32 and 0<=overlap<child.")
        return 2

    corpus = batch.get("corpus", {})
    summary = batch.get("summary", {})
    if int(corpus.get("approved", 0)) != 27 or int(corpus.get("quarantined", 0)) != 3:
        print(f"[ERROR] Trust-gate counts do not match 27 approved / 3 quarantined: {corpus}")
        return 2
    batch_approved = {
        str(x.get("source_path", "")).replace("\\", "/").lstrip("./")
        for x in batch.get("documents", [])
        if x.get("status") == "parsed" and x.get("quality_check", {}).get("passed") is True
    }
    if len(batch_approved) != 27 or int(summary.get("parsed", 0)) != 27:
        print(f"[ERROR] Expected 27 parsed, QC-passed docs; found {len(batch_approved)}")
        return 2

    records = metadata_bundle.get("documents", [])
    metadata_by_path: dict[str, dict[str, Any]] = {}
    for rec in records:
        path = str(rec.get("source_path", "")).replace("\\", "/").lstrip("./")
        meta = rec.get("metadata") or {}
        if path and rec.get("status") in ("enriched", "local_only") and meta.get("trust_status") == "approved":
            metadata_by_path[path] = {"record": rec, "metadata": meta}
    missing_metadata = sorted(batch_approved - set(metadata_by_path))
    extra_metadata = sorted(set(metadata_by_path) - batch_approved)
    if missing_metadata or extra_metadata or len(metadata_by_path) != 27:
        print("[ERROR] Metadata aggregate is not complete/consistent with approved parsed corpus.")
        print(f"Missing metadata for: {missing_metadata[:10]}")
        print(f"Unexpected metadata for: {extra_metadata[:10]}")
        print(f"Valid metadata records: {len(metadata_by_path)}")
        return 2

    scope_issues = validate_required_scope_fields(
        {path: item["metadata"] for path, item in metadata_by_path.items()}
    )
    if scope_issues:
        print("[ERROR] Required routing metadata is incomplete; refusing to build chunks:")
        for issue in scope_issues:
            print(f"  - {issue}")
        return 2
    print("Scope metadata validation: PASS (effective_year/region/plan; product/version for guides)")

    quarantined_paths = {
        str(x.get("source_path", "")).replace("\\", "/").lstrip("./")
        for x in batch.get("documents", []) if x.get("status") in ("quarantined", "rejected", "pending_review")
    }
    # Parser reports may contain only approved docs in documents[]; the expected count is still carried in corpus.
    print("NimbusDesk Parent–Child Chunking")
    print(f"Approved metadata records: {len(metadata_by_path)}")
    print(f"Quarantined documents: {int(corpus.get('quarantined', 0))} (excluded by approved-only allowlist)")
    print(f"Parent target: {parent_target} tokens | Child target: {child_target} | Overlap: {overlap}")
    print("Cloud calls: NONE | PostgreSQL writes: NONE | Qdrant upserts: NONE")
    print("-" * 68)

    all_parents: list[dict[str, Any]] = []
    all_children: list[dict[str, Any]] = []
    furniture_by_source: dict[str, set[str]] = {}
    pages_total = 0
    by_type: dict[str, dict[str, int]] = {}

    for idx, source_path in enumerate(sorted(batch_approved), start=1):
        info = metadata_by_path[source_path]
        metadata = info["metadata"]
        pages = load_parsed_pages(source_path)
        pages_total += len(pages)
        furniture_by_source[source_path] = repeated_furniture_lines(pages)
        doc_record = {"source_path": source_path, "metadata": metadata}
        parents = build_parents(doc_record, pages, parent_target)
        children = build_children(parents, child_target, overlap, furniture_by_source)
        all_parents.extend(parents)
        all_children.extend(children)
        dtype = metadata.get("document_type") or "unknown"
        stats = by_type.setdefault(dtype, {"documents": 0, "pages": 0, "parents": 0, "children": 0})
        stats["documents"] += 1
        stats["pages"] += len(pages)
        stats["parents"] += len(parents)
        stats["children"] += len(children)
        print(f"[{idx:02d}/27] {source_path}: {len(pages)} pages, {len(parents)} parents, {len(children)} children")

    validation = validate_outputs(all_parents, all_children, batch_approved, quarantined_paths)
    report = {
        "project": "NimbusDesk Advanced RAG",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "documents_processed": len(metadata_by_path),
        "quarantined_documents": int(corpus.get("quarantined", 0)),
        "pages_processed": pages_total,
        "parent_target_tokens": parent_target,
        "child_target_tokens": child_target,
        "child_overlap_tokens": overlap,
        "parent_count": len(all_parents),
        "child_count": len(all_children),
        "by_document_type": by_type,
        "validation": validation,
        "outputs": {
            "parents": str(PARENTS_PATH.relative_to(ROOT)),
            "children": str(CHILDREN_PATH.relative_to(ROOT)),
            "report_json": str(REPORT_JSON_PATH.relative_to(ROOT)),
            "report_markdown": str(REPORT_MD_PATH.relative_to(ROOT)),
        },
    }
    write_json(PARENTS_PATH, all_parents)
    write_json(CHILDREN_PATH, all_children)
    write_json(REPORT_JSON_PATH, report)
    write_markdown_report(report)

    print("-" * 68)
    print(f"Parents: {len(all_parents)} | Children: {len(all_children)} | Pages: {pages_total}")
    print(f"QA: {'PASS' if validation['passed'] else 'FAIL'}")
    print(f"Saved: {PARENTS_PATH.relative_to(ROOT)}")
    print(f"Saved: {CHILDREN_PATH.relative_to(ROOT)}")
    print(f"Report: {REPORT_MD_PATH.relative_to(ROOT)}")
    return 0 if validation["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
