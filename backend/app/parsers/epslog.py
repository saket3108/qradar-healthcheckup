"""EPS samples from ``qradar.log`` and its rotations (``qradar.old/``).

Two QRadar monitors print the incoming event rate, both with a syslog timestamp that carries no year:

* ``EPMonitor`` (``ecs-ep``)      ``Incoming Event Rate (60s: x eps), (300s: x eps), (900s: x eps).  Max Seen x eps.``
* ``SourceMonitor`` (``ecs-ec`` / ``ecs-ec-ingress``)
                                   ``Incoming raw event rate (5s: x eps), ... (60s: x eps), ... Peak in the last 60s: x eps. Max Seen x eps. ...
                                   EC Throttles ... Appliance Threshold: x`` (older releases print ``License Threshold``)

Flow lines (``Incoming flow rate [5s: (0.00):(0.00) fps]``) never match: only ``eps`` rates are read.
A record is one printed line; nothing is averaged or merged here.  ``Max Seen`` is kept as printed - it is a monitor-lifetime maximum whose
period the log does not state.
"""
from __future__ import annotations

import gzip
import posixpath
import re
from pathlib import Path
from typing import Any, Iterator

STAGE_OF = {"ecs-ep": "ep", "ecs-ec": "ec", "ecs-ec-ingress": "ec_ingress"}

_HEAD = re.compile(r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<time>\d\d:\d\d:\d\d)\s+\S+\s+\[(?P<comp>[A-Za-z0-9_\-]+)(?:\.[A-Za-z0-9_.\-]+)?\]")
_IP = re.compile(r"\[((?:\d{1,3}\.){3}\d{1,3})/")
_WIN = re.compile(r"\((\d+)s:\s*(\d+(?:\.\d+)?)\s*eps\)")
_EP = re.compile(r"Incoming Event Rate\s*((?:\(\d+s:\s*[\d.]+\s*eps\),?\s*)+)\.?\s*Max Seen\s+(?P<ms>\d+(?:\.\d+)?)\s*eps", re.I)
_SM = re.compile(r"Incoming raw event rate\s*((?:\(\d+s:\s*[\d.]+\s*eps\),?\s*)+)\.?\s*Peak in the last 60s:\s*(?P<pk>\d+(?:\.\d+)?)\s*eps\.?\s*Max Seen\s+(?P<ms>\d+(?:\.\d+)?)\s*eps\.?(?P<tail>.*)$", re.I)
_THR = re.compile(r"(?:Appliance|License)\s+Threshold:\s*(\d+(?:\.\d+)?)", re.I)
_THROT = re.compile(r"Total EC Throttles in the last 60s:\s*(\d+)", re.I)
_THROT_ALL = re.compile(r"Total EC Throttles:\s*(\d+)", re.I)

_QLOG_PATH = re.compile(r"(^|/)var/log/qradar\.log[^/]*$|(^|/)qradar\.old/[^/]*qradar\.log[^/]*$|(^|/)var/log/qradar\.old/[^/]*qradar\.log[^/]*$")
_PLAIN_OR_GZ = re.compile(r"^qradar\.log([.\-]\w+)*(\.gz)?$")
_DIGEST = re.compile(r"^epsdigest_[A-Za-z0-9_]*qradar_log[A-Za-z0-9_]*\.txt$")


def is_eps_line(line: bytes | str) -> bool:
    """Cheap pre-filter: a line that may carry an events-per-second rate of the EP / EC monitors."""
    if isinstance(line, bytes):
        return b"ncoming Event Rate (60s" in line or b"ncoming raw event rate (" in line
    return "ncoming Event Rate (60s" in line or "ncoming raw event rate (" in line


def is_qradar_log_path(rel: str) -> bool:
    """A ``qradar.log`` or one of its rotations (any file name inside ``qradar.old``), not the error log."""
    return bool(_QLOG_PATH.search(rel.replace("\\", "/"))) and not posixpath.basename(rel).startswith(("epsdigest_", "qradar.error"))


def is_eps_source(path: str) -> bool:
    """Files the EPS history reads: the current / rotated ``qradar.log`` as extracted, and the digests written for compressed rotations."""
    base = posixpath.basename(path)
    p = path.replace("\\", "/")
    if _DIGEST.match(base):
        return True
    return bool(_PLAIN_OR_GZ.match(base)) and bool(re.search(r"(^|/)(var/log|qradar\.old)/", p))


def parse_line(line: str, clock: Any) -> dict[str, Any] | None:
    """One record or None.  ``clock.at(mon, day, hms)`` supplies the year (syslog timestamps have none)."""
    if not is_eps_line(line):
        return None
    h = _HEAD.match(line)
    if not h:
        return None
    stage = STAGE_OF.get(h["comp"])
    if stage is None:
        return None
    ep = stage == "ep"
    m = (_EP if ep else _SM).search(line)
    if not m:
        return None
    dt = clock.at(h["mon"], h["day"], h["time"])
    if dt is None:
        return None
    win = {int(w): float(v) for w, v in _WIN.findall(m.group(1))}
    if 60 not in win:
        return None
    ip = _IP.search(line, h.end())
    rec: dict[str, Any] = {"stage": stage, "dt": dt, "ip": ip.group(1) if ip else None, "windows": win, "r60": win[60], "max_seen": float(m["ms"]), "peak60": None,
                           "threshold": None, "throttles_60s": None, "throttles_total": None}
    if not ep:
        tail = m["tail"] or ""
        rec["peak60"] = float(m["pk"])
        t = _THR.search(tail)
        rec["threshold"] = float(t.group(1)) if t else None
        t60, tall = _THROT.search(tail), _THROT_ALL.search(tail)
        rec["throttles_60s"] = int(t60.group(1)) if t60 else None
        rec["throttles_total"] = int(tall.group(1)) if tall else None
    return rec


def read_records(path: Path, clock: Any) -> Iterator[dict[str, Any]]:
    """Every EPS record of one file (plain, ``.gz`` or digest).  An unreadable / truncated file yields what could be read."""
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8", errors="replace") as fh:       # type: ignore[operator]
            for line in fh:
                rec = parse_line(line, clock)
                if rec is not None:
                    yield rec
    except (OSError, EOFError):
        return


def as_row(rec: dict[str, Any], source: str) -> dict[str, Any]:
    """The record in the shape the pipeline-CSV rows have (``raw`` keyed by the CSV column names) so one set of calculations serves both sources."""
    ep = rec["stage"] == "ep"
    raw: dict[str, Any] = {"60sEventRate" if ep else "60sRawEventRate": rec["r60"], "MaxSeen": rec["max_seen"]}
    if not ep:
        raw["60sPeak"] = rec["peak60"]
        if rec["threshold"] is not None:
            raw["LicenseThreshold"] = rec["threshold"]
    return {"ts": None, "dt": rec["dt"], "raw": raw, "source": source, "ip": rec["ip"], "from": "log"}
