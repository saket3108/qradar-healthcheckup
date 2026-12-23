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


def peak_of(v: dict[str, Any]) -> float | None:
    """Peak EPS: the highest validated 60-second-window rate (a result stored before that definition falls back to the peak the analysis used)."""
    if v.get("peak_observed") is not None:
        return v["peak_observed"]
    a = v.get("assessment") or {}
    return a.get("peak_used") if a.get("peak_used") is not None else v.get("peak_60s")


def _at(ts: str | None) -> str:
    return ts.replace("T", " ")[:16] if ts else ""


def coverage_text(v: dict[str, Any]) -> str:
    c = v.get("coverage") or {}
    return f"{c['label'].capitalize()} - {c['text']}" if c.get("label") else NA


def source_text(v: dict[str, Any]) -> str:
    pv = v.get("provenance") or {}
    if not pv:
        return v.get("basis") or NA
    q = pv.get("quality") or {}
    return (f"{pv.get('source_kind')} ({pv.get('source_file_count')} file(s)); {pv.get('metric_type')}; {pv.get('sampling')}; "
            f"{q.get('samples', 0):,} valid samples, {q.get('duplicates_removed', 0):,} duplicate record(s) removed, {_secs(q.get('missing_seconds'))} of missing intervals excluded")


def _secs(s: Any) -> str:
    return "no" if not s else (f"{s / 3600:.1f} h" if s >= 5400 else f"{s / 60:.0f} min")


def kpi_rows(h: dict[str, Any], v: dict[str, Any]) -> list[list[Any]]:
    a, thr = v["assessment"], v["threshold"]["value"]
    peak = peak_of(v)
    rows = [["Metric", "Value", "Basis"],
            ["Allocated EPS (pool)", n(v.get("allocated") if v.get("host_id") else h.get("allocated_total")), "License Pool Management allocation of " + (v["host"] if v.get("host_id") else "the deployment") + " - the utilisation basis"],
            ["Total entitlement", n(h.get("licensed")), "licences that feed the pool (when validated)"],
            ["Applicable capacity", n(thr), (v["threshold"]["basis"] or NA) + (f" ({v['threshold']['source']})" if thr else "")],
            ["Latest Observed EPS", n(v["current"], 1), "latest validated 60-second rate" + (f" at {_at(v.get('current_at'))}" if v.get("current_at") else "")],
            ["Overall Average EPS", n(v["average"], 1), f"time-weighted over {v['observation']['label']} ({v['observation']['span_text']}, {v['samples']} samples)"],
            ["Peak EPS", n(peak, 1), "highest validated 60-second-window rate" + (f" at {_at(v.get('peak_observed_at'))}" if v.get("peak_observed_at") else "")]]
    if (v.get("peak_burst") or {}).get("value") is not None:
        rows.append(["Peak in last 60s (burst)", n(v["peak_burst"]["value"], 1), "highest rate inside a single 60-second window; a burst, not a sustained rate"])
    if (v.get("max_reported") or {}).get("value") is not None:
        rows.append(["Max Seen (monitor)", n(v["max_reported"]["value"], 1), "maximum reported by the monitor; its period is not stated, so it is not the peak of this period"])
    rows += [["Latest utilization", p(round(v["current"] / thr * 100, 1) if thr else None), "latest EPS / applicable capacity"],
             ["Average Utilization", p(a.get("average_pct")), "Overall Average EPS / applicable capacity"],
             ["Peak Utilization", p(a.get("peak_pct")), "peak EPS / applicable capacity"]]
    if thr:
        rows.append(["Threshold exceedances", f"{v['above']['runs']} period(s)", "unconfirmed against historical entitlement: measured against the current allocation"])
    if v.get("coverage"):
        rows.append(["Data coverage", (v["coverage"]["label"]).capitalize(), v["coverage"]["text"]])
    if v.get("provenance"):
        rows.append(["Data source", v["provenance"]["source_kind"], source_text(v)])
    return rows


def host_rows(h: dict[str, Any]) -> list[list[Any]]:
    out = [["Host", "Basis", "Allocated", "Latest", "Average", "Peak", "Peak util.", "Period", "Coverage"]]
    for v in h["views"]:
        out.append([v["host"], v["basis"].split(" (")[0], n(v.get("allocated"), 0, ""), n(v["current"], 1, ""), n(v["average"], 1, ""), n(peak_of(v), 1, ""),
                    p(v["assessment"].get("peak_pct")), v["observation"]["span_text"], ((v.get("coverage") or {}).get("label") or "n/a").capitalize()])
    return out


def host_charts(h: dict[str, Any], limit: int = 4) -> list[tuple[str, bytes]]:
    """Graphs of the other hosts (never the one already shown) whose history is long enough to draw; a view with insufficient coverage gets no graph."""
    d = view(h)["key"]
    return [(v["host"], chart_png(v)) for v in h["views"] if v["key"] not in (d, "environment") and (v.get("coverage") or {}).get("label") in ("high", "limited")][:limit]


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
    if v["threshold"].get("mismatch"):
        out.append(v["threshold"]["mismatch"])
    if v.get("coverage"):
        out.append("Data coverage - " + coverage_text(v))
    if (v.get("reconciliation") or {}).get("text"):
        out.append("Source reconciliation: " + v["reconciliation"]["text"])
    for sp in v.get("supplementary") or []:
        out.append(f"Reported separately (different measurement, never added or averaged in): {sp['basis']} - average {sp['average']:,.1f} EPS, peak {sp['peak_observed']:,.1f} EPS over {sp['span_text']}.")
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
    gap_at = [i for i, s in enumerate(v["series"]) if s.get("gap") and i > 0]          # missing intervals are drawn as breaks, never as zeros
    avg = [s["avg"] for s in v["series"]]
    for i in reversed(gap_at):
        xs.insert(i, xs[i - 1] + (xs[i] - xs[i - 1]) / 2)
        avg.insert(i, float("nan"))
    peaks_y = [s["peak"] if s["peak"] is not None else float("nan") for s in v["series"]]
    for i in reversed(gap_at):
        peaks_y.insert(i, float("nan"))
    ax.plot(xs, avg, color=CYAN, linewidth=1.8, label=v["interval"]["avg_label"], marker="o" if len(xs) < 40 else None, markersize=3)
    if any(s["peak"] is not None for s in v["series"]):
        ax.plot(xs, peaks_y, color=BLUE, linewidth=1.4, label=v["interval"]["peak_label"] or "Peak EPS")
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
    peak = peak_of(v)
    return {"has_data": True, "host": v["host"], "kpi": [["Allocated EPS", n(v.get("allocated") if v.get("host_id") else h.get("allocated_total"))], ["Latest Observed EPS", n(v["current"], 1)],
                                                         ["Overall Average EPS", n(v["average"], 1)], ["Peak EPS", n(peak, 1)], ["Peak Utilization", p(a.get("peak_pct"))]],
            "coverage": coverage_text(v), "source": source_text(v),
            "period": f"All available history: {v['observation']['label']} ({v['observation']['span_text']})", "interval": v["interval"]["label"],
            "risk": a["risk"], "scenario": a.get("scenario") or "", "recommendation": a["recommendation"], "observation": a["observation"],
            "threshold_note": f"{v['threshold']['basis']}: {n(v['threshold']['value'])}" if v["threshold"]["value"] else "No threshold available"}
