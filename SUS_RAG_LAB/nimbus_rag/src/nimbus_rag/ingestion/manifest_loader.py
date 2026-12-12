"""Load and structurally validate the NimbusDesk processing manifest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ManifestError(ValueError):
    """Raised when the processing manifest is missing or structurally invalid."""


def load_manifest(project_root: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    """Load the JSON manifest and validate settings used by source preflight."""
    root = project_root.resolve()
    path = manifest_path or Path("processing_manifest.json")
    if not path.is_absolute():
        path = root / path

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ManifestError(f"Processing manifest not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(
            f"Invalid JSON in processing manifest {path} at line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}"
        ) from exc
    except OSError as exc:
        raise ManifestError(f"Unable to read processing manifest {path}: {exc}") from exc

    required_sections = ("paths", "discovery", "groups", "trust")
    missing = [section for section in required_sections if section not in data]
    if missing:
        raise ManifestError(f"Manifest is missing required sections: {', '.join(missing)}")

    if not isinstance(data["groups"], list) or not data["groups"]:
        raise ManifestError("Manifest 'groups' must be a non-empty list.")
    for group in data["groups"]:
        if not isinstance(group, dict) or not all(
            key in group for key in ("group_id", "folder", "document_type")
        ):
            raise ManifestError("Each manifest group must define group_id, folder and document_type.")

    for key in ("input_root", "processed_root", "quarantine_file"):
        if key not in data["paths"]:
            raise ManifestError(f"Manifest paths section is missing '{key}'.")

    return data
