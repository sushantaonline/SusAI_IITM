"""Extract page-addressed text from PDFs for preliminary source review."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf


class PreliminaryExtractionError(RuntimeError):
    """Raised when a PDF cannot be opened or read by the local text extractor."""


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    """Text and one-based source page number extracted from a PDF."""

    page: int
    text: str

    def to_dict(self) -> dict[str, int | str]:
        """Return a JSON-serializable representation."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PreliminaryDocumentText:
    """Full preliminary text extraction used for source qualification."""

    page_count: int
    pages: tuple[ExtractedPage, ...]
    full_text: str
    empty_text_pages: tuple[int, ...]


def extract_preliminary_text(pdf_path: Path) -> PreliminaryDocumentText:
    """Extract the PDF text layer locally; this function does not perform OCR."""
    pages: list[ExtractedPage] = []
    empty_pages: list[int] = []

    try:
        with pymupdf.open(pdf_path) as document:
            for page_number, page in enumerate(document, start=1):
                page_text = page.get_text("text", sort=True) or ""
                pages.append(ExtractedPage(page=page_number, text=page_text))
                if not page_text.strip():
                    empty_pages.append(page_number)
    except (pymupdf.FileDataError, pymupdf.EmptyFileError, OSError, RuntimeError) as exc:
        raise PreliminaryExtractionError(
            f"Could not extract preliminary text from {pdf_path}: {exc}"
        ) from exc

    return PreliminaryDocumentText(
        page_count=len(pages),
        pages=tuple(pages),
        full_text="\n\n".join(page.text for page in pages),
        empty_text_pages=tuple(empty_pages),
    )
