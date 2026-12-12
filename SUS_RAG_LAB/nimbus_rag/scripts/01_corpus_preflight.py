"""CLI entry point for NimbusDesk source inventory and trust preflight."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from nimbus_rag.ingestion.preflight import run_preflight  # noqa: E402


def main() -> int:
    """Parse CLI arguments and run source preflight."""
    parser = argparse.ArgumentParser(
        description="Validate NimbusDesk source files, status registry and reference assets."
    )
    parser.add_argument(
        "--project-root", type=Path, default=PROJECT_ROOT,
        help="NimbusDesk project root (defaults to this script's parent project).",
    )
    parser.add_argument(
        "--manifest", type=Path, default=Path("processing_manifest.json"),
        help="Manifest path, absolute or relative to the project root.",
    )
    parser.add_argument(
        "--log-level", default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    try:
        summary = run_preflight(args.project_root, args.manifest)
    except Exception as exc:
        logging.exception("NimbusDesk source preflight failed: %s", exc)
        return 1

    print("\nNimbusDesk Source Input Review")
    for key, value in summary.items():
        print(f"{key}: {value}")
    return 0 if summary["source_inventory_valid"] and summary["reference_originals_valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
