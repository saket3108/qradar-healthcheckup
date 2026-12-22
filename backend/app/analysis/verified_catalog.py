"""Verified IBM Application Exchange identity records - the single source of truth for official application / content-extension names.

``verified_catalog.json`` is produced by ``tools/refresh_verified_catalog.py`` from the public Application Exchange listing API
(``https://apps.xforce.ibmcloud.com/api/hub/extensions/<catalog_id>``).  Every consumer (recommendation engine, GUI, AI assistant, PDF / DOCX / PPTX
reports) takes the name, type, publisher and URL from here, keyed by catalog identifier, never from free text or substring matching.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

PATH = Path(__file__).with_name("verified_catalog.json")
SITE = "https://apps.xforce.ibmcloud.com/"


@lru_cache(maxsize=1)
def _doc() -> dict[str, Any]:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"entries": {}}


def reload() -> None:
    _doc.cache_clear()
    revision.cache_clear()


def entries() -> dict[str, dict[str, Any]]:
    return _doc().get("entries", {})


def get(catalog_id: str | None) -> dict[str, Any] | None:
    """The verified record for a catalog identifier, or ``None`` - an unknown identifier is never given an invented name."""
    rec = entries().get(str(catalog_id)) if catalog_id else None
    return rec if rec and rec.get("verification_status") == "VERIFIED" else None


def official_names() -> set[str]:
    return {e["official_name"] for e in entries().values() if e.get("verification_status") == "VERIFIED"}


def refreshed_on() -> str | None:
    return _doc().get("refreshed_on")


@lru_cache(maxsize=1)
def revision() -> str:
    """Changes whenever the verified records change; stored recommendations carry it so stale ones are detected and regenerated."""
    try:
        return hashlib.sha1(PATH.read_bytes()).hexdigest()[:10]
    except OSError:
        return "none"
