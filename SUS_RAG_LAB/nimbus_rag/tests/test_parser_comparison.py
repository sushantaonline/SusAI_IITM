"""Unit tests for parser-comparison metrics; no API key or network required."""

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from nimbus_rag.ingestion.parser_comparison import (  # noqa: E402
    ParsedPage,
    _marker_counts,
    _page_metrics,
    _reference_overlap,
)


def test_reference_overlap_is_full_for_identical_text() -> None:
    text = "P1 response target is 30 minutes, not a resolution guarantee."
    assert _reference_overlap(text, text) == 1.0


def test_reference_overlap_handles_empty_reference() -> None:
    assert _reference_overlap("any text", "") is None


def test_marker_counts_preserve_important_identifiers_and_negations() -> None:
    sample = "NOT eligible; cannot reset; E03; ORG-000184; 99.95%; Version 2.1"
    counts = _marker_counts(sample)
    assert counts["negation_terms"] == 2
    assert counts["error_codes"] == 1
    assert counts["organization_or_job_ids"] == 1
    assert counts["percentages"] == 1
    assert counts["version_strings"] >= 1


def test_page_metrics_aligns_on_one_based_page_number() -> None:
    pages = [ParsedPage(1, "one"), ParsedPage(3, "three")]
    refs = {1: "one", 2: "two", 3: "three"}
    result = _page_metrics(pages, refs)
    assert [row["page_present"] for row in result] == [True, False, True]
    assert result[0]["reference_token_recall"] == 1.0
    assert result[1]["reference_token_recall"] == 0.0


def test_marker_counts_finds_markdown_table_rows() -> None:
    table = "| Metric | Target |\n|---|---|\n| P1 | 30 min |"
    assert _marker_counts(table)["table_like_rows"] == 3
