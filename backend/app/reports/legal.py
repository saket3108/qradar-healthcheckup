"""Single source of the Legal Notes and Disclaimer page used by the PDF, DOCX and PPTX exports and by the Report Builder preview.

The wording lives only in ``legal_template.json`` (reviewable, versioned).  This module never rewrites it: the only substitution is the
``{year}`` placeholder in the copyright paragraph, filled with the report year.  The template is shown as approved only when the JSON
file says so (``approval_status`` = ``approved`` with ``approved_by``); otherwise every export prints a visible approval-required note.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).with_name("legal_template.json")
PENDING_NOTE = "Template {version}: IBM Legal approval is required before customer distribution. The wording above is the supplied reference text and has not been confirmed as approved IBM legal text."


@lru_cache(maxsize=1)
def _template() -> dict[str, Any]:
    return json.loads(TEMPLATE.read_text(encoding="utf-8"))


def report_year(generated: str | None = None) -> int:
    """Year of the report (the 'generated' date, e.g. '15 December 2026'); the current year when it cannot be read."""
    m = re.search(r"\b(19|20)\d{2}\b", generated or "")
    return int(m.group(0)) if m else datetime.now(timezone.utc).year


def render(generated: str | None = None) -> dict[str, Any]:
    t = _template()
    year = report_year(generated)
    approved = t.get("approval_status") == "approved" and bool(t.get("approved_by"))
    return {"id": t["id"], "name": t["name"], "title": t["title"], "template_version": t["template_version"], "year": year,
            "approved": approved, "approval_status": "approved" if approved else "pending_approval", "approved_by": t.get("approved_by") if approved else None,
            "approval_label": "Approved" if approved else "Approval required",
            "status_note": None if approved else PENDING_NOTE.format(version=t["template_version"]),
            "paragraphs": [p["text"].replace("{year}", str(year)) for p in t["paragraphs"]], "source": t.get("source")}


def of(model: dict[str, Any]) -> dict[str, Any] | None:
    """The disclaimer for a report model, or None when the report excludes it.  All three exporters call this one function."""
    if model.get("config", {}).get("include_legal", True) is False:
        return None
    return model.get("legal") or render((model.get("assessment") or {}).get("generated"))
