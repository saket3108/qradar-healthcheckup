"""Shared performance content for the PDF / DOCX / PPTX exporters.

Every chart is rendered from the parsed samples; a chart whose source data does not exist is *omitted* and replaced by an explicit
"not available in this bundle" line - exports never contain an empty placeholder or an invented "healthy" verdict.
"""
from __future__ import annotations

from typing import Any

from app.analysis.performance import UNAVAILABLE_MESSAGE
from app.reports import charts

ORANGE, RED, YELLOW = "#ff832b", "#da1e28", "#f1c21b"


def _has(rows: list[dict[str, Any]] | None, *keys: str) -> bool:
    return bool(rows) and any(r.get(k) is not None for r in rows for k in keys)


def pick_host(model: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The host used for single-host slides: the Global/fleet aggregate is never used - the host with the most CPU samples is."""
    hosts = {n: h for n, h in (model.get("performance_hosts") or {}).items() if (h.get("verdict") or {}).get("state") != "unavailable"}
    if not hosts:
        return None
    n = max(hosts, key=lambda k: (hosts[k].get("samples") or {}).get("cpu", 0))
    return n, hosts[n]


def host_charts(h: dict[str, Any], size: tuple[float, float] = (6.8, 2.8)) -> dict[str, bytes]:
    """name -> PNG for every chart whose data exists: cpu, memory, swap, disk_io, disk_lat, network, errors, load, httpd."""
    ser = h.get("series") or {}
    out: dict[str, bytes] = {}
    if _has(ser.get("cpu"), "user", "system", "iowait"):
        out["cpu"] = charts.line(ser["cpu"], [("user", "User %", charts.BLUE), ("system", "System %", charts.PURPLE), ("iowait", "I/O wait %", ORANGE)],
                                 "CPU utilisation (user / system / I/O wait)", "%", (0, 100), size, hline=85)
    if _has(ser.get("memory"), "used_pct"):
        out["memory"] = charts.line(ser["memory"], [("used_pct", "Used % (excl. cache)", charts.TEAL), ("cache_pct", "Page cache %", charts.BLUE)],
                                    "Memory utilisation and pressure", "%", (0, 100), size, hline=85)
    if _has(ser.get("swap"), "used_pct"):
        out["swap"] = charts.line(ser["swap"], [("used_pct", "Swap used %", YELLOW)], "Swap usage", "%", None, size)
    dsk = ser.get("disk")
    if _has(dsk, "read_kBps", "write_kBps"):
        out["disk_io"] = charts.line(dsk, [("read_kBps", "Read kB/s", charts.BLUE), ("write_kBps", "Write kB/s", charts.PURPLE)], "Disk throughput", "kB/s", None, size)
    if _has(dsk, "await", "util"):
        out["disk_lat"] = charts.line(dsk, [("await", "await ms", ORANGE), ("r_await", "r_await ms", charts.BLUE), ("w_await", "w_await ms", charts.PURPLE), ("util", "%util", charts.TEAL)],
                                      "Disk latency and utilisation", "", None, size)
    net = ser.get("network")
    if _has(net, "rx_kBps", "tx_kBps"):
        out["network"] = charts.line(net, [("rx_kBps", "RX kB/s", charts.TEAL), ("tx_kBps", "TX kB/s", charts.BLUE)], "Network traffic", "kB/s", None, size)
    if _has(net, "rx_err", "tx_err", "rx_drop", "tx_drop"):
        out["errors"] = charts.line(net, [("rx_err", "RX errors", ORANGE), ("tx_err", "TX errors", YELLOW), ("rx_drop", "RX drops", RED), ("tx_drop", "TX drops", charts.PURPLE)],
                                    "Network errors and drops", "pkts/s", None, size)
    if _has(ser.get("load"), "l1"):
        out["load"] = charts.line(ser["load"], [("l1", "1 min", charts.BLUE), ("l5", "5 min", charts.PURPLE), ("l15", "15 min", charts.TEAL)], "System load average", "", None, size)
    if _has(ser.get("httpd"), "count"):
        out["httpd"] = charts.line(ser["httpd"], [("count", "httpd", ORANGE), ("count_max", "peak", RED)], "httpd process count", "", None, size)
    return out


def missing_notes(h: dict[str, Any], rendered: dict[str, bytes]) -> list[str]:
    """One line per metric family that has no chart because its source data is not in the bundle."""
    notes = []
    for key, label, src in (("cpu", "CPU", "sar / dstat / vmstat / mpstat"), ("memory", "Memory", "sar / dstat / vmstat / free"),
                            ("disk_io", "Disk I/O", "iostat / sar -d / dstat"), ("network", "Network", "sar -n / dstat / ifconfig")):
        if key not in rendered:
            notes.append(f"{label} trend not available - no {src} samples were found in the bundle.")
    if "errors" not in rendered and "network" in rendered:
        notes.append("Network error/drop counters are not present in the bundle (dstat does not record them).")
    return notes


def summary_rows(h: dict[str, Any]) -> list[list[str]]:
    """Statistics table: metric, average, p95, peak, samples, source."""
    s = h.get("sar_summary") or {}
    rows: list[list[str]] = []

    def f(v: Any, d: int = 1, u: str = "") -> str:
        return "n/a" if v is None else f"{v:.{d}f}{u}"

    c = s.get("cpu")
    if c:
        rows.append(["CPU used", f(c["avg"], 1, "%"), f(c.get("p95"), 1, "%"), f(c["max"], 1, "%"), str(c["count"]), c.get("source", "")])
        rows.append(["CPU I/O wait", f(c.get("iowait_avg"), 2, "%"), f(c.get("iowait_p95"), 2, "%"), f(c.get("iowait_max"), 1, "%"), str(c["count"]), c.get("source", "")])
    m = s.get("memory")
    if m:
        rows.append(["Memory used", f(m["avg"], 1, "%"), f(m.get("p95"), 1, "%"), f(m["max"], 1, "%"), str(m["count"]), m.get("source", "")])
    sw = s.get("swap")
    if sw:
        rows.append(["Swap used", f(sw["avg"], 2, "%"), "n/a", f(sw["max"], 2, "%"), str(sw["count"]), sw.get("source", "")])
    ld = s.get("load")
    if ld:
        rows.append(["Load 1 / 5 / 15 min", f"{ld['avg1']:.2f} / {ld['avg5']:.2f} / {ld['avg15']:.2f}", "n/a", f(ld["max1"], 1), str(ld["count"]), ld.get("source", "")])
    d = s.get("disk")
    if d:
        rows.append([f"Disk await ({d.get('worst_device')})", f(d.get("await_avg"), 2, " ms"), "n/a", f(d.get("await_max"), 0, " ms"), "", d.get("source", "")])
    n = s.get("network")
    if n:
        rows.append(["Network RX / TX", f"{(n.get('rx_kBps_avg') or 0):.0f} / {(n.get('tx_kBps_avg') or 0):.0f} kB/s", "n/a",
                     f"{(n.get('rx_kBps_max') or 0):.0f} / {(n.get('tx_kBps_max') or 0):.0f} kB/s", "", n.get("source", "")])
    hd = s.get("httpd")
    if hd:
        rows.append(["httpd processes", f(hd["avg"], 0), f(hd.get("p95"), 0), f(hd["max"], 0), str(hd["count"]), "httpd_count"])
    return rows


def proc_rows(procs: list[dict[str, Any]], n: int = 10) -> list[list[str]]:
    return [[str(i + 1), p.get("name") or p.get("command") or "?", str(p.get("pid") or "-"), f"{p.get('cpu', 0):.1f}", f"{p.get('mem', 0):.1f}"] for i, p in enumerate(procs[:n])]


def disk_rows(h: dict[str, Any], n: int = 10) -> list[list[str]]:
    def gb(b: Any) -> str:
        return f"{b / 1024**3:.1f} GB" if b else "n/a"
    return [[f["mount"], gb(f.get("size_bytes")), gb(f.get("used_bytes")), gb(f.get("avail_bytes")), f"{f['use_pct']:.0f}%", f.get("level", "")] for f in (h.get("top_disks") or [])[:n]]


def findings(model: dict[str, Any], limit: int = 40) -> list[dict[str, Any]]:
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    items = [x for x in model.get("performance_assessments") or [] if x["severity"] not in ("ok", "info")]
    return sorted(items, key=lambda x: order.get(x["severity"], 9))[:limit]


def verdict_text(h: dict[str, Any]) -> str:
    v = h.get("verdict") or {}
    if v.get("state") == "unavailable":
        return UNAVAILABLE_MESSAGE
    return f"{v.get('label', 'n/a')}: {v.get('message', '')}"


def no_findings_text(model: dict[str, Any]) -> str:
    """What to print when there are no issues: never 'healthy' unless every measured host actually was."""
    hosts = model.get("performance_hosts") or {}
    states = {(h.get("verdict") or {}).get("state") for h in hosts.values()}
    if not hosts or states <= {"unavailable"}:
        return UNAVAILABLE_MESSAGE
    if "partial" in states or "unavailable" in states:
        return "No performance issues were found in the data that exists, but CPU or memory could not be measured on every host, so health cannot be confirmed."
    return "No performance issues were identified: all measured metrics are within thresholds."
