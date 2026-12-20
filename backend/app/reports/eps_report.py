"""Historical EPS vs licence threshold for the PDF, DOCX and PPTX: one shared data model (the stored ``eps_history`` analysis), three renderers."""
from __future__ import annotations

import io
from datetime import datetime
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

PDF_TITLE = "EPS Licensing and Capacity Assessment"
DOCX_TITLE = "EPS Capacity Assessment"
PPTX_TITLE = "EPS Licensing & Capacity Utilization"
NA = "Not available"
PURPLE, CYAN, BLUE, GREY, NAVY = "#8a3ffc", "#009d9a", "#4589ff", "#6f7782", "#0f2a4a"


def of(model: dict[str, Any]) -> dict[str, Any]:
    return model.get("eps_history") or {}


def has_data(h: dict[str, Any] | None) -> bool:
    return bool(h and h.get("available") and h.get("views"))


def view(h: dict[str, Any]) -> dict[str, Any]:
    return next((v for v in h["views"] if v["key"] == h.get("default")), h["views"][0])


def n(v: Any, nd: int = 0, unit: str = " EPS") -> str:
    return NA if v is None else f"{v:,.{nd}f}{unit}"


def p(v: Any) -> str:
    return NA if v is None else f"{v:.1f}%"


def unavailable_text(h: dict[str, Any]) -> str:
    return "Overall Average EPS: Not Available. " + (h.get("unavailable") or "No historical EPS samples were found in the bundle.")


def kpi_rows(h: dict[str, Any], v: dict[str, Any]) -> list[list[Any]]:
    a, thr = v["assessment"], v["threshold"]["value"]
    peak = a.get("peak_used") if a.get("peak_used") is not None else v.get("peak_60s")
    return [["Metric", "Value", "Basis"],
            ["Allocated EPS (pool)", n(v.get("allocated") if v.get("host_id") else h.get("allocated_total")), "License Pool Management allocation of " + (v["host"] if v.get("host_id") else "the deployment") + " - the utilisation basis"],
            ["Total entitlement", n(h.get("licensed")), "licences that feed the pool (when validated)"],
            ["Applicable capacity", n(thr), (v["threshold"]["basis"] or NA) + (f" ({v['threshold']['source']})" if thr else "")],
            ["Current EPS", n(v["current"], 1), "latest validated sample"],
            ["Overall Average EPS", n(v["average"], 1), f"all available history: {v['observation']['label']} ({v['observation']['span_text']}, {v['samples']} samples)"],
            ["Peak EPS", n(peak, 1), "highest validated observation"],
            ["Current Utilization", p(round(v["current"] / thr * 100, 1) if thr else None), "current EPS / applicable capacity"],
            ["Average Utilization", p(a.get("average_pct")), "Overall Average EPS / applicable capacity"],
            ["Peak Utilization", p(a.get("peak_pct")), "peak EPS / applicable capacity"]]


def host_rows(h: dict[str, Any]) -> list[list[Any]]:
    out = [["Host", "Basis", "Overall average", "Peak", "Samples", "Period"]]
    for v in h["views"]:
        pk = v["assessment"].get("peak_used") if v["assessment"].get("peak_used") is not None else v.get("peak_60s")
        out.append([v["host"], v["basis"].split(" (")[0], n(v["average"], 1), n(pk, 1), v["samples"], v["observation"]["span_text"]])
    return out


def assessment_rows(v: dict[str, Any]) -> list[list[str]]:
    a = v["assessment"]
    return [["Observation", a["observation"]], ["Risk", f"{a['risk']}" + (f" (Scenario {a['scenario']})" if a.get("scenario") else "")],
            ["Impact", a["impact"]], ["Recommendation", a["recommendation"]]]


def notes(h: dict[str, Any], v: dict[str, Any]) -> list[str]:
    out = [f"Overall Average EPS is calculated across all historical samples available in get_logs ({v['observation']['label']}), not across the customer's lifetime. "
           f"It is time-weighted; the chart's {v['interval']['label']} show the {v['interval']['rate_window_seconds']}-second average and peak rates.",
           v["method"]]
    if v["threshold"].get("note"):
        out.append(v["threshold"]["note"])
    out += list(h.get("notes") or [])
    return out


def evidence(v: dict[str, Any]) -> list[str]:
    return list(v["assessment"].get("evidence") or [])


def chart_png(v: dict[str, Any], size: tuple[float, float] = (7.2, 3.2)) -> bytes:
    """EPS Utilization vs License Threshold: purple threshold, cyan average, blue peak (only where the source has them)."""
    fig, ax = plt.subplots(figsize=size)
    xs = [datetime.fromisoformat(s["t"]) for s in v["series"]]
    thr = v["threshold"]["value"]
    if thr:
        ax.plot(xs, [thr] * len(xs), color=PURPLE, linewidth=2, label=f"License Threshold ({v['threshold']['basis']}: {thr:,.0f})")
    ax.plot(xs, [s["avg"] for s in v["series"]], color=CYAN, linewidth=1.8, label=v["interval"]["avg_label"], marker="o" if len(xs) < 40 else None, markersize=3)
    if any(s["peak"] is not None for s in v["series"]):
        ax.plot(xs, [s["peak"] if s["peak"] is not None else float("nan") for s in v["series"]], color=BLUE, linewidth=1.4, label=v["interval"]["peak_label"] or "Peak EPS")
    top = max([thr or 0] + [s["avg"] for s in v["series"]] + [s["peak"] or 0 for s in v["series"]])
    ax.set_ylim(0, top * 1.1 if top else 1)
    ax.set_ylabel("Events per second (EPS)", fontsize=8, color=GREY)
    ax.set_xlabel(f"Date and time  (source: {v['basis']}; {v['interval']['label']})", fontsize=7.5, color=GREY)
    ax.set_title(f"EPS Utilization vs License Threshold - {v['host']}", fontsize=10, color=NAVY, loc="left", fontweight="bold")
    span = v["observation"]["span_seconds"]
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S" if span <= 1800 else "%H:%M" if span <= 2 * 86400 else "%b %d"))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=7))
    ax.legend(fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=3)
    ax.grid(color="#eceff1")
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(colors=GREY, labelsize=8)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def pptx_payload(h: dict[str, Any]) -> dict[str, Any]:
    v = view(h)
    a = v["assessment"]
    peak = a.get("peak_used") if a.get("peak_used") is not None else v.get("peak_60s")
    return {"has_data": True, "host": v["host"], "kpi": [["Allocated EPS", n(h.get("allocated_total"))], ["Overall Average EPS", n(v["average"], 1)], ["Peak EPS", n(peak, 1)], ["Peak Utilization", p(a.get("peak_pct"))]],
            "period": f"All available history: {v['observation']['label']} ({v['observation']['span_text']})", "interval": v["interval"]["label"],
            "risk": a["risk"], "scenario": a.get("scenario") or "", "recommendation": a["recommendation"], "observation": a["observation"],
            "threshold_note": f"{v['threshold']['basis']}: {n(v['threshold']['value'])}" if v["threshold"]["value"] else "No threshold available"}
