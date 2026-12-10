"""Application-section rows shared by the PDF, DOCX and PPTX reports so all three print identical App Framework facts."""
from __future__ import annotations

from typing import Any

HEADER = ["Application", "App ID", "Version", "Status", "Host", "Memory", "Health"]
_STATUS = {"running": "Running", "completed": "Running", "stopped": "Stopped", "error": "Error", "degraded": "Task pending", "installing": "Installing", "unknown": "Unknown"}
_RANK = {"critical": 0, "warning": 1, "healthy": 2}
NOT_REPORTED = "Not reported"


def mem_text(i: dict[str, Any]) -> str:
    if i.get("memory_mb") is not None:
        return f"{int(i['memory_mb']):,} MB"
    return i.get("memory") or NOT_REPORTED


def rows(items: list[dict[str, Any]], limit: int | None = None) -> list[list[str]]:
    ordered = sorted(items, key=lambda i: (_RANK.get(str(i.get("health")), 3), i.get("name") or ""))
    out = [[i["name"], str(i.get("app_id") or NOT_REPORTED), i.get("version") or NOT_REPORTED, _STATUS.get(str(i.get("status")).lower(), str(i.get("status")).capitalize()),
            i.get("host") or NOT_REPORTED, mem_text(i), str(i.get("health") or "healthy").capitalize()] for i in ordered]
    return out[:limit] if limit else out


def summary_lines(ap: dict[str, Any]) -> list[str]:
    m = ap.get("memory") or {}
    lines: list[str] = []
    if m.get("total_mb") is not None:
        big = m.get("largest")
        lines.append(f"Total application memory {m['total_mb']:,} MB | Average {m.get('average_mb', 0):,} MB" + (f" | Largest {big['name']} ({big['memory_mb']:,} MB)" if big else ""))
    dist = ap.get("host_distribution") or []
    if dist:
        lines.append("Hosts: " + ", ".join(f"{d['host']}{' (' + d['role'] + ')' if d.get('role') else ''}: {d['count']}" for d in dist))
    return lines
