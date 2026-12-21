"""Per-host data availability for the Licensing host selector.

For every active managed host of the deployment: was the host's OWN get_logs package part of this assessment, is there EPS history for it,
and is licence-pool allocation data available.  The three facts are independent.

* A deployment inventory entry (deployment.xml / managedhost table) is never proof that a package was uploaded.  A package is a host tree of
  the assessment (``host_logs`` / ``host_perf`` roots, the same trees the Performance tab uses) that is tied to a node by a validated
  identifier - never by a file name alone.
* Identity order (the one the Performance tab uses): the performance mapping already stored on the node (``perf_key``), managed-host id,
  the Console flag, IP address, host name.  IP and host name only count when they select exactly one node.
* When a package cannot be attributed with certainty (duplicate host names, or a package whose identity cannot be resolved), the status is
  ``UNKNOWN`` rather than a claim that the package is absent.  A package whose identity fits no active host (a removed host) does not
  make any active host unknown.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

REVISION = 1

TYPE_LABEL = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "DN": "Data Node",
              "App Host": "App Host", "Extension": "Extension", "Unknown": "Unknown"}
COMPLETE, PARTIAL, DEPLOYMENT_ONLY, UNKNOWN = "COMPLETE", "PARTIAL", "DEPLOYMENT_ONLY", "UNKNOWN"
INDICATOR = {COMPLETE: "green", PARTIAL: "amber", DEPLOYMENT_ONLY: "gray", UNKNOWN: "unknown"}
NO_PACKAGE_TEXT = "Host-specific get_logs were not uploaded for this assessment."


def _n(v: Any) -> str:
    return str(v or "").strip().lower()


def _short(v: Any) -> str:
    return _n(v).split(".")[0]


def _packages(host_logs: dict[str, Any] | None, host_perf: dict[str, Any] | None) -> list[dict[str, Any]]:
    """One record per host tree that contributed logs or performance data, with the identity the analysis resolved for it."""
    out: dict[str, dict[str, Any]] = {}
    for src, rows in (("logs", host_logs or {}), ("performance", host_perf or {})):
        for key, rec in rows.items():
            if not isinstance(rec, dict):
                continue
            p = out.setdefault(str(key), {"key": str(key), "identity": {}, "sources": []})
            p["sources"].append(src)
            for k, v in (rec.get("identity") or {}).items():
                if v not in (None, "") and not p["identity"].get(k):
                    p["identity"][k] = v
    return list(out.values())


def _match(pkg: dict[str, Any], nodes: list[dict[str, Any]]) -> tuple[str, str | None, str | None, set[str] | None]:
    """-> (state, host_id, validated_by, candidates).

    ``matched``    tied to exactly one node by a validated identifier.
    ``ambiguous``  the identifier fits several nodes (``candidates`` lists them) - the package cannot be attributed.
    ``foreign``    carries an identity that fits no active node (e.g. a removed host) - it says nothing about any active host.
    ``unresolved`` no usable identity at all - it could belong to any host (``candidates`` is None).
    """
    ident, key = pkg["identity"], pkg["key"]
    for n in nodes:                                                       # the Performance tab's own mapping
        if n.get("perf_key") and n["perf_key"] == key:
            return "matched", str(n["id"]), "performance mapping", None
    mh = ident.get("managed_host_id")
    if mh not in (None, ""):
        hit = [n for n in nodes if str(n["id"]) == str(mh)]
        if len(hit) == 1:
            return "matched", str(hit[0]["id"]), "managed host id", None
    if ident.get("console"):
        con = [n for n in nodes if n.get("role") == "Console"]
        if len(con) == 1:
            return "matched", str(con[0]["id"]), "console bundle root", None
    cands: set[str] = set()
    seen_identity = False
    for label, field, norm in (("ip address", "ip", _n), ("host name", "hostname", _short)):
        v = norm(ident.get(field))
        if not v:
            continue
        seen_identity = True
        hit = [n for n in nodes if norm(n.get(field)) == v]
        if len(hit) == 1 and not cands:
            return "matched", str(hit[0]["id"]), label, None
        cands |= {str(n["id"]) for n in hit}
    if cands:
        return "ambiguous", None, None, cands
    return ("foreign" if seen_identity else "unresolved"), None, None, (set() if seen_identity else None)


def _pool_row(node: dict[str, Any], pool: list[dict[str, Any]], dup: bool) -> dict[str, Any] | None:
    hit = [p for p in pool if p.get("managed_host_id") not in (None, "") and str(p["managed_host_id"]) == str(node["id"])]
    if not hit and not dup:
        hit = [p for p in pool if _n(p.get("hostname")) and _n(p.get("hostname")) == _n(node.get("hostname"))]
    return hit[0] if len(hit) == 1 else None


def build(nodes: list[dict[str, Any]] | None, host_logs: dict[str, Any] | None, host_perf: dict[str, Any] | None,
          eps_history: dict[str, Any] | None, licensing: dict[str, Any] | None, topology: dict[str, Any] | None = None) -> dict[str, Any]:
    """The data-availability model of every active managed host (one entry per stable managed-host id)."""
    from app.analysis.licensing_hosts import eligible_nodes            # the same current-host list the Licensing page offers (no deleted / unresolved hosts)
    nodes = eligible_nodes({"nodes": nodes or [], "unknown": (topology or {}).get("unknown", []), "excluded": (topology or {}).get("excluded", [])})
    names = Counter(_short(n.get("hostname")) for n in nodes if n.get("hostname"))
    pool = (licensing or {}).get("pool") or []
    all_views = [v for v in (eps_history or {}).get("views") or [] if v.get("key") not in (None, "environment")]
    by_id = {str(v["host_id"]): v for v in all_views if v.get("host_id") not in (None, "")}      # a view tied to a managed-host id is exact
    views = {v.get("key"): v for v in all_views if v.get("host_id") in (None, "")}                # older views are only known by host name
    views_by_hn = {str(v.get("host") or "").lower(): v for v in all_views}
    views_by_short = {_short(v.get("host")): v for v in all_views if v.get("host")}

    matched: dict[str, list[dict[str, Any]]] = {}
    packages: list[dict[str, Any]] = []
    uncertain: list[set[str] | None] = []                                  # packages that may belong to a host: its candidate ids (None = any host)
    for pkg in _packages(host_logs, host_perf):
        state, hid, by, cands = _match(pkg, nodes)
        ident = pkg["identity"]
        packages.append({"key": pkg["key"], "hostname": ident.get("hostname"), "ip": ident.get("ip"), "state": state, "host_id": hid, "validated_by": by, "sources": pkg["sources"]})
        if hid is not None:
            matched.setdefault(hid, []).append(packages[-1])
        elif state in ("ambiguous", "unresolved"):
            uncertain.append(cands)

    hosts: list[dict[str, Any]] = []
    for n in nodes:
        hid, hn = str(n["id"]), n.get("hostname")
        vkey = hn or hid                                                  # eps_history keys its views by host name (id when unnamed)
        dup = bool(hn) and names[_short(hn)] > 1
        pk = matched.get(hid, [])
        view_match = by_id.get(hid) or views.get(vkey) or (views_by_hn.get(str(hn).lower()) if hn else None) or (views_by_short.get(_short(hn)) if hn else None)
        has_view = view_match is not None
        v_matched_key = view_match["key"] if view_match else vkey
        row = _pool_row(n, pool, dup)
        reason: str | None = None
        eps_ok: bool | None
        if dup and has_view and hid not in by_id:                                            # the EPS file names a host, and several hosts carry that name
            uploaded, eps_ok = (True if pk else None), None
            reason = "Several managed hosts share this host name, so the EPS history cannot be attributed to this host."
        else:
            eps_ok = has_view
            if pk or has_view:
                uploaded = True
            elif (maybe := sum(1 for c in uncertain if c is None or hid in c)):
                uploaded = None
                reason = f"{maybe} uploaded package(s) could not be attributed to a single managed host, so this host's package cannot be ruled out."
            else:
                uploaded, reason = False, NO_PACKAGE_TEXT
        if uploaded is None:
            status = UNKNOWN
        elif not uploaded:
            status = DEPLOYMENT_ONLY
        else:
            status = COMPLETE if eps_ok else PARTIAL
        if status == PARTIAL and reason is None:
            reason = "This host's get_logs were uploaded but contain no usable pipeline EPS history."
        hosts.append({
            "host_id": hid, "hostname": hn, "ip": n.get("ip"), "host_type": TYPE_LABEL.get(n.get("role") or "Unknown", n.get("role") or "Unknown"), "role": n.get("role"),
            "get_logs_uploaded": uploaded, "eps_history_available": eps_ok, "eps_view_key": (v_matched_key if eps_ok else None),
            "license_data_available": bool(row and (row.get("allocated_eps") is not None or row.get("allocated_fpm") is not None)),
            "allocated_eps": row.get("allocated_eps") if row else None, "allocated_fpm": row.get("allocated_fpm") if row else None,
            "data_status": status, "indicator": INDICATOR[status], "reason": reason,
            "package": ({"validated_by": pk[0]["validated_by"], "sources": pk[0]["sources"]} if pk else None),
        })
    hosts.sort(key=lambda h: (h["role"] != "Console", TYPE_LABEL.get(h["role"] or "", "~"), _n(h["hostname"]), h["host_id"]))
    counts = Counter(h["data_status"] for h in hosts)
    return {"revision": REVISION, "hosts": hosts, "packages": packages, "unassigned_packages": len(uncertain),
            "summary": {"total": len(hosts), "complete": counts[COMPLETE], "partial": counts[PARTIAL], "deployment_only": counts[DEPLOYMENT_ONLY], "unknown": counts[UNKNOWN]}}


def outdated(stored: Any) -> bool:
    return not isinstance(stored, dict) or stored.get("revision") != REVISION
