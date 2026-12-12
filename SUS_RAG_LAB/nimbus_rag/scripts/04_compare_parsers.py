"""Run the required pypdf versus LlamaParse comparison for the manifest sample PDF."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from nimbus_rag.ingestion.parser_comparison import (  # noqa: E402
    ParserComparisonError,
    run_parser_comparison,
)


def main() -> int:
    """Parse CLI options, run the comparison and print its saved report path."""
    parser = argparse.ArgumentParser(
        description="Compare the manifest-selected local PDF parser with LlamaParse."
    )
    parser.add_argument(
        "--project-root", type=Path, default=PROJECT_ROOT,
        help="NimbusDesk project root; defaults to this script's parent directory.",
    )
    parser.add_argument(
        "--manifest", type=Path, default=Path("processing_manifest.json"),
        help="Manifest path, absolute or relative to the project root.",
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR")
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        report = run_parser_comparison(args.project_root, args.manifest)
    except ParserComparisonError as exc:
        logging.error("Parser comparison stopped: %s", exc)
        return 1
    except Exception:
        logging.exception("Unexpected parser comparison failure.")
        return 1

    print("\nNimbusDesk Parser Comparison")
    print(f"Source: {report['source']['source_path']}")
    print(f"pypdf pages: {report['pypdf']['page_count']}")
    print(f"LlamaParse pages: {report['llamaparse']['page_count']}")
    print(f"Reference pages: {report['reference']['page_count']}")
    print("Decision: pending human review")
    print(f"Report: {report['artifacts']['comparison_report_markdown']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
