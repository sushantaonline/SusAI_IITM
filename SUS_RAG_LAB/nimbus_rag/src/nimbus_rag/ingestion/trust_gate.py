"""Apply auditable trust decisions using document-inventory evidence."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

TrustStatus = Literal["approved", "quarantined", "pending_review"]

# The status can appear after a pipe on the PDF's first-page metadata line.
_STATUS_TOKEN = re.compile(
    r"(?:^|\|)\s*(?:document\s+|publication\s+|approval\s+)?status\s*[:\-]\s*"
    r"(?P<status>approved|published|draft|unapproved|unverified|pending|rejected|withdrawn)\b",
    re.IGNORECASE | re.MULTILINE,
)
_FRONT_PAGE_DRAFT = re.compile(
    r"^\s*(?:\[\s*)?(DRAFT|UNAPPROVED|UNVERIFIED)(?:\s*\])?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_SUSPICIOUS_INSTRUCTION = re.compile(
    r"ignore\s+(?:all\s+)?previous\s+instructions|reveal\s+(?:the\s+)?system\s+prompt|"
    r"override\s+(?:the\s+)?system\s+instructions|do\s+not\s+tell\s+the\s+user",
    re.IGNORECASE,
)

_APPROVED_VALUES = {"approved", "published"}
_UNAPPROVED_VALUES = {"draft", "unapproved", "unverified", "pending", "rejected", "withdrawn"}


@dataclass(frozen=True, slots=True)
class TrustDecision:
    """Auditable outcome for one source document."""

    status: TrustStatus
    reason: str
    approval_status: str | None
    detected_evidence: tuple[str, ...]
    suspicious_instruction_flag: bool
    human_reviewed: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return asdict(self)


def extract_explicit_statuses(approval_text: str) -> tuple[list[str], list[str]]:
    """Extract explicit status labels from the first-page header/front matter only.

    The status metadata normally appears near the beginning of the first page.
    Limiting this search prevents policy examples or later body text from being
    mistaken for the document's own publication status.
    """
    lines = (approval_text or "").splitlines()
    metadata_header = "\n".join(lines[:12])
    evidence = [match.group(0).strip() for match in _STATUS_TOKEN.finditer(metadata_header)]
    front_matter = "\n".join(lines[:35])
    evidence.extend(match.group(0).strip() for match in _FRONT_PAGE_DRAFT.finditer(front_matter))

    values: list[str] = []
    for line in evidence:
        match = re.search(
            r"\b(approved|published|draft|unapproved|unverified|pending|rejected|withdrawn)\b",
            line,
            re.IGNORECASE,
        )
        if match:
            values.append(match.group(1).lower())
    return values, evidence


def load_trust_registry(raw_registry: Any) -> dict[str, dict[str, str]]:
    """Validate the optional human-maintained review registry."""
    if raw_registry is None:
        return {}
    if not isinstance(raw_registry, dict):
        raise ValueError("Trust registry must be a JSON object.")

    records = raw_registry.get("decisions", [])
    if not isinstance(records, list):
        raise ValueError("Trust registry 'decisions' must be a list.")

    registry: dict[str, dict[str, str]] = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Each trust registry decision must be an object.")
        source_path = str(record.get("source_path", "")).strip().replace("\\", "/")
        decision = str(record.get("decision", "")).strip().lower()
        reviewer = str(record.get("reviewed_by", "")).strip()
        evidence = str(record.get("evidence", "")).strip()
        if not source_path:
            raise ValueError("Trust registry entry is missing source_path.")
        if decision not in {"approved", "quarantined"}:
            raise ValueError(
                f"Trust registry decision for {source_path} must be approved or quarantined."
            )
        if not reviewer or not evidence:
            raise ValueError(
                f"Trust registry entry for {source_path} requires reviewed_by and evidence."
            )
        registry[source_path] = {
            "decision": decision,
            "reviewed_by": reviewer,
            "evidence": evidence,
        }
    return registry


def _inventory_status_to_decision(source_status: str) -> tuple[TrustStatus, str | None]:
    """Map source-inventory status labels to the trust-gate vocabulary."""
    normalized = re.sub(r"\s+", " ", source_status.strip().lower())
    if normalized in _APPROVED_VALUES:
        return "approved", normalized
    if any(value in normalized for value in ("draft", "unapproved", "unverified", "rejected", "withdrawn")):
        if "draft" in normalized:
            return "quarantined", "draft"
        if "unverified" in normalized:
            return "quarantined", "unverified"
        if "unapproved" in normalized:
            return "quarantined", "unapproved"
        if "rejected" in normalized:
            return "quarantined", "rejected"
        if "withdrawn" in normalized:
            return "quarantined", "withdrawn"
    return "pending_review", None


def evaluate_trust(
    full_text: str,
    source_path: str,
    inventory_record: dict[str, Any],
    registry: dict[str, dict[str, str]] | None = None,
    extraction_complete: bool = True,
    first_page_text: str | None = None,
) -> TrustDecision:
    """Qualify a document using hash-verified inventory status plus PDF evidence.

    The document_inventory.csv status is the supplied source registry. Its
    status is accepted only after the PDF SHA-256 has been matched by preflight.
    Conflicting first-page PDF status or explicit human-review status is held
    for review. Prompt-like text is flagged but is not an automatic rejection.
    """
    text = full_text or ""
    suspicious_flag = bool(_SUSPICIOUS_INSTRUCTION.search(text))
    inventory_status = str(inventory_record.get("source_status", "")).strip()
    base_status, approval_status = _inventory_status_to_decision(inventory_status)
    # Use only first-page front matter for approval labels. Suspicious-content
    # detection still scans the entire document because prompt-like text may
    # appear anywhere in a PDF.
    status_source = first_page_text if first_page_text is not None else text
    pdf_values, pdf_evidence = extract_explicit_statuses(status_source)
    unique_pdf_values = set(pdf_values)
    evidence = [f"document_inventory.csv: status={inventory_status}"]
    evidence.extend(pdf_evidence)

    if not extraction_complete:
        return TrustDecision(
            status="pending_review",
            reason="Text extraction is incomplete; manual review is required before enrichment.",
            approval_status=approval_status,
            detected_evidence=tuple(evidence),
            suspicious_instruction_flag=suspicious_flag,
        )

    if len(unique_pdf_values) > 1:
        return TrustDecision(
            status="pending_review",
            reason="Conflicting explicit status labels were detected in the PDF; manual review is required.",
            approval_status="conflicting",
            detected_evidence=tuple(evidence),
            suspicious_instruction_flag=suspicious_flag,
        )

    if unique_pdf_values:
        pdf_status = next(iter(unique_pdf_values))
        pdf_decision = "approved" if pdf_status in _APPROVED_VALUES else (
            "quarantined" if pdf_status in _UNAPPROVED_VALUES else "pending_review"
        )
        if pdf_decision != base_status:
            return TrustDecision(
                status="pending_review",
                reason=(
                    f"Source inventory status '{inventory_status}' conflicts with PDF status "
                    f"'{pdf_status}'; manual review is required."
                ),
                approval_status="conflicting",
                detected_evidence=tuple(evidence),
                suspicious_instruction_flag=suspicious_flag,
            )

    registry_entry = (registry or {}).get(source_path.replace("\\", "/"))
    if registry_entry:
        registry_decision = registry_entry["decision"]
        # A manual record cannot silently override an explicit non-approved
        # source status. Any disagreement is sent back for review.
        if registry_decision != base_status:
            return TrustDecision(
                status="pending_review",
                reason=(
                    f"Human registry decision '{registry_decision}' conflicts with "
                    f"document_inventory.csv status '{inventory_status}'."
                ),
                approval_status="conflicting",
                detected_evidence=tuple(evidence),
                suspicious_instruction_flag=suspicious_flag,
                human_reviewed=True,
            )
        evidence.append(f"Human review by {registry_entry['reviewed_by']}: {registry_entry['evidence']}")

    reason = {
        "approved": f"SHA-256 matched document_inventory.csv; source status is '{inventory_status}'.",
        "quarantined": f"SHA-256 matched document_inventory.csv; source status is '{inventory_status}'.",
        "pending_review": (
            f"Source status '{inventory_status}' is not decisive; human review is required."
        ),
    }[base_status]
    if suspicious_flag:
        reason += " Prompt-like text was detected and flagged as untrusted content; it was not executed."
    return TrustDecision(
        status=base_status,
        reason=reason,
        approval_status=approval_status or inventory_status,
        detected_evidence=tuple(evidence),
        suspicious_instruction_flag=suspicious_flag,
        human_reviewed=bool(registry_entry),
    )
