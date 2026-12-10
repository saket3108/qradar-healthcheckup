"""PostgreSQL health assessment of the QRadar database from the get_logs ``DB_Text/q_db_size``, ``q_table_size`` and ``q_table_bloat`` exports.

Nothing here executes SQL.  VACUUM / REINDEX statements are produced as text for a consultant to review and are never run.

Rules
-----
* Database size:   <20 GB Info | 20-100 GB Medium | >100 GB Critical.
* Table bloat:     <10% Healthy | 10-20% Moderate | 20-30% High | >30% Critical.
* Dead tuples:     dead / total > 15%  (flagged)
* Autovacuum:      last autovacuum older than 7 days before the bundle was collected.
* REINDEX:         table > 500 MB AND bloat > 25%.
* VACUUM ANALYZE:  dead tuples > 10,000 OR bloat > 15%.

A table with a handful of rows can show 40% bloat without being a problem, so a table is only *rated* above Moderate when it is big enough
for the dead space to matter (``MIN_ROWS`` rows or ``MIN_MB`` MB).  Smaller tables are still counted, listed and sortable, never hidden.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

GB = 1024.0
DB_MEDIUM_MB, DB_CRITICAL_MB = 20 * GB, 100 * GB
LARGE_TABLE_MB = 500.0
BLOAT_MODERATE, BLOAT_HIGH, BLOAT_CRITICAL = 10.0, 20.0, 30.0
DEAD_RATIO_FLAG = 15.0
REINDEX_MB, REINDEX_BLOAT = 500.0, 25.0
VACUUM_DEAD, VACUUM_BLOAT = 10_000, 15.0
AUTOVAC_STALE_DAYS = 7
MIN_ROWS, MIN_MB = 1_000, 1.0
DB_NAME = "qradar"
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "info": 3}

_TS = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?\s*([+-]\d{2})?(?::?(\d{2}))?")


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "").strip()) if v not in (None, "") else None
    except ValueError:
        return None


def _parse_ts(v: Any) -> datetime | None:
    """Naive UTC datetime from a psql timestamptz ('2026-11-27 08:08:20.23+05:30'); None when empty."""
    m = _TS.search(str(v or ""))
    if not m:
        return None
    dt = datetime.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M:%S")
    if m[3]:
        sign = -1 if m[3].startswith("-") else 1
        dt -= sign * timedelta(hours=abs(int(m[3])), minutes=int(m[4] or 0))
    return dt


def _size_text(mb: float) -> str:
    return f"{mb / GB:,.1f} GB" if mb >= GB else f"{mb:,.1f} MB"


def _bloat_class(pct: float) -> str:
    return "Critical" if pct > BLOAT_CRITICAL else "High" if pct > BLOAT_HIGH else "Moderate" if pct >= BLOAT_MODERATE else "Healthy"


_RESERVED = {"user", "table", "order", "group", "select", "default", "check", "column", "constraint", "desc", "end", "grant", "index", "limit", "primary", "references", "session", "to", "union", "unique", "when", "where", "all", "analyse", "analyze", "and", "as", "asc", "case", "create", "current_user", "from", "in", "into", "not", "null", "offset", "on", "or", "some", "then", "using", "with"}


def _ident(n: str) -> str:
    """PostgreSQL identifier safe to paste into psql: quoted unless it is a plain lower-case name that is not a reserved word."""
    return n if re.fullmatch(r"[a-z_][a-z0-9_]*", n) and n not in _RESERVED else '"' + n.replace('"', '""') + '"'


def _qualified(schema: str, name: str) -> str:
    return f"{_ident(schema or 'public')}.{_ident(name)}"


def analyse_dbstats(db_size: list[dict] | None, table_sizes: list[dict] | None, table_bloat: list[dict] | None, *, as_of: datetime | None = None) -> dict[str, Any]:
    """as_of is the bundle collection time; autovacuum age is judged against it, not against today."""
    db_size, table_sizes, table_bloat = db_size or [], table_sizes or [], table_bloat or []
    if not (db_size or table_sizes or table_bloat):
        return {"available": False, "database": None, "tables": [], "bloat": [], "findings": [], "recommendations": [], "actions": [], "executive_summary": [],
                "top_tables": [], "top_bloated": [], "summary": {}, "missing": ["q_db_size", "q_table_size", "q_table_bloat"]}
    ref = as_of.replace(tzinfo=None) if as_of and as_of.tzinfo is None else (as_of.astimezone(timezone.utc).replace(tzinfo=None) if as_of else None)
    # The newest autovacuum / autoanalyze stamp is a tighter measure of when the snapshot was taken than the bundle's date stamp (which has no time of day).
    stamps = [t for r in table_bloat for t in (_parse_ts(r.get("last_autovacuum")), _parse_ts(r.get("last_autoanalyze"))) if t]
    if stamps and (ref is None or max(stamps) <= ref):
        ref = max(stamps)

    # ---- database size ------------------------------------------------------------------------------
    own = next((r for r in db_size if str(r.get("database", "")).strip().lower() == DB_NAME), None)
    db_mb = _num(own.get("mb")) if own else None
    table_total_mb = sum(_num(r.get("mb")) or 0.0 for r in table_sizes)
    db_basis = "q_db_size" if db_mb is not None else "q_table_size (sum of tables)"
    if db_mb is None and table_sizes:
        db_mb = table_total_mb
    db_sev = None if db_mb is None else "critical" if db_mb > DB_CRITICAL_MB else "medium" if db_mb >= DB_MEDIUM_MB else "info"

    # ---- tables: aggregate repeated name/schema pairs so nothing is counted twice -----------------------
    agg: dict[tuple[str, str], float] = {}
    for r in table_sizes:
        name = str(r.get("tablename") or "").strip()
        if name:
            k = (str(r.get("schemaname") or "public").strip(), name)
            agg[k] = agg.get(k, 0.0) + (_num(r.get("mb")) or 0.0)
    basis_mb = db_mb or table_total_mb or 1.0
    tables = sorted(({"table": n, "schema": s, "qualified": _qualified(s, n), "mb": round(mb, 3), "size_text": _size_text(mb), "pct_of_db": round(mb / basis_mb * 100, 2),
                      "large": mb > LARGE_TABLE_MB} for (s, n), mb in agg.items()), key=lambda x: (-x["mb"], x["qualified"]))
    size_by_name: dict[str, float] = {}
    for t in tables:
        size_by_name[t["table"]] = max(size_by_name.get(t["table"], 0.0), t["mb"])
    top10 = tables[:10]
    large = [t for t in tables if t["large"]]
    top_share = round(sum(t["mb"] for t in top10) / basis_mb * 100, 1) if top10 else 0.0
    large_share = round(sum(t["mb"] for t in large) / basis_mb * 100, 1) if large else 0.0

    # ---- bloat / dead tuples / autovacuum -------------------------------------------------------------
    rows: list[dict[str, Any]] = []
    for r in table_bloat:
        name = str(r.get("relname") or "").strip()
        if not name:
            continue
        live, dead, total = _num(r.get("n_live_tup")) or 0, _num(r.get("n_dead_tup")) or 0, _num(r.get("total"))
        total = total if total is not None else live + dead
        pct = _num(r.get("bloat_pct"))
        pct = pct if pct is not None else (dead / total * 100 if total else 0.0)
        mb = size_by_name.get(name, 0.0)
        av, an = _parse_ts(r.get("last_autovacuum")), _parse_ts(r.get("last_autoanalyze"))
        raw_age = None if av is None or ref is None else (ref - av).total_seconds() / 86400
        age = None if raw_age is None else round(raw_age, 1)
        material = total >= MIN_ROWS or mb >= MIN_MB
        dead_ratio = round(dead / total * 100, 2) if total else 0.0
        cls = _bloat_class(pct)
        rated = cls if material else ("Moderate" if cls in ("Moderate", "High", "Critical") else "Healthy")
        stale = (raw_age is not None and raw_age > AUTOVAC_STALE_DAYS) or (av is None and (_num(r.get("n_tup_upd")) or 0) > 0 and material)
        found = next((t["schema"] for t in tables if t["table"] == name), None)
        schema = found or ("pg_toast" if name.startswith("pg_toast_") else "pg_catalog" if name.startswith(("pg_", "sql_")) else "public")
        q = _qualified(schema, name)
        system = schema in ("pg_catalog", "pg_toast", "information_schema")
        rows.append({"table": name, "qualified": q, "live": int(live), "dead": int(dead), "total": int(total), "updates": int(_num(r.get("n_tup_upd")) or 0),
                     "bloat_pct": round(pct, 2), "dead_ratio": dead_ratio, "class": cls, "rating": rated, "material": material, "mb": mb,
                     "last_autovacuum": av.strftime("%Y-%m-%d %H:%M") if av else None, "last_autoanalyze": an.strftime("%Y-%m-%d %H:%M") if an else None,
                     "autovacuum_age_days": age, "never_autovacuumed": av is None,
                     "autovacuum_stale": bool(stale and (dead > 0 or av is None)),
                     "dead_ratio_flag": bool(material and dead_ratio > DEAD_RATIO_FLAG),
                     "schema": schema, "system": system,
                     "reindex": bool(mb > REINDEX_MB and pct > REINDEX_BLOAT and not system),
                     "vacuum": bool((dead > VACUUM_DEAD or (pct > VACUUM_BLOAT and material)) and schema != "pg_toast")})
    rows.sort(key=lambda x: (-x["bloat_pct"], -x["total"], x["table"]))
    measurable = [r for r in rows if r["bloat_pct"] > 0]
    over20 = [r for r in rows if r["material"] and r["bloat_pct"] > BLOAT_HIGH]
    over30 = [r for r in rows if r["material"] and r["bloat_pct"] > BLOAT_CRITICAL]
    flagged_dead = [r for r in rows if r["dead_ratio_flag"]]
    stale_av = sorted((r for r in rows if r["autovacuum_stale"] and r["material"]), key=lambda x: -(x["autovacuum_age_days"] or 9999))
    top_bloated = sorted((r for r in rows if r["material"]), key=lambda x: (-x["bloat_pct"], -x["total"]))[:15]
    vacuum_rows = [r for r in rows if r["vacuum"]]

    # ---- recommended statements (text only) -----------------------------------------------------------
    actions: list[dict[str, str]] = []
    for r in sorted((x for x in rows if x["reindex"]), key=lambda x: -x["mb"])[:10]:
        actions.append({"kind": "REINDEX", "table": r["qualified"], "statement": f"REINDEX TABLE {r['qualified']};",
                        "reason": f"{r['qualified']} is {_size_text(r['mb'])} with {r['bloat_pct']:.1f}% bloat (over {REINDEX_MB:.0f} MB and {REINDEX_BLOAT:.0f}%)."})
    for r in sorted(vacuum_rows, key=lambda x: (-x["dead"], -x["bloat_pct"]))[:10]:
        why = f"{r['dead']:,} dead tuples" if r["dead"] > VACUUM_DEAD else f"{r['bloat_pct']:.1f}% bloat on {r['total']:,} rows"
        actions.append({"kind": "VACUUM ANALYZE", "table": r["qualified"], "statement": f"VACUUM ANALYZE {r['qualified']};", "reason": why + "."})

    # ---- findings ---------------------------------------------------------------------------------
    F: list[dict[str, Any]] = []

    def add(code: str, sev: str, title: str, obs: str, rec: list[str], evidence: list[str] | None = None) -> None:
        F.append({"code": code, "severity": sev, "title": title, "observation": obs, "recommendation": rec, "evidence": evidence or []})

    if db_mb is not None:
        txt = _size_text(db_mb)
        if db_sev == "critical":
            add("PSQL_DB_SIZE_CRITICAL", "critical", "QRadar PostgreSQL database is significantly large",
                f"The QRadar PostgreSQL database is {txt}, above the 100 GB threshold.",
                ["Database is significantly large. Review data retention policies.", "Consider cleanup and archival strategies.", "Investigate oversized tables."])
        elif db_sev == "medium":
            add("PSQL_DB_SIZE_WARNING", "medium", "QRadar PostgreSQL database is growing large", f"The QRadar PostgreSQL database is {txt} (20-100 GB range).",
                ["Review table growth trends and archive old data where possible."])
        else:
            add("PSQL_DB_SIZE_OK", "info", "QRadar PostgreSQL database size is healthy", f"The QRadar PostgreSQL database is {txt}, below the 20 GB threshold.", [])
    for t in top10[:5]:
        if t["pct_of_db"] >= 5.0:
            tip = "Review reference data retention and stale entries." if t["table"].startswith("reference_data") else \
                  "Review what populates this table and whether its retention matches the business requirement."
            add("PSQL_LARGE_TABLE", "medium" if t["mb"] > LARGE_TABLE_MB else "info", f"Large table: {t['qualified']}",
                f"{t['table']} consumes {t['pct_of_db']:.1f}% of database size ({_size_text(t['mb'])}).",
                [f"Table {t['table']} is one of the largest consumers of database storage. {tip}"])
    if over30:
        add("PSQL_BLOAT_CRITICAL", "critical", f"Tables above 30% bloat ({len(over30)})",
            f"{len(over30)} table(s) with at least {MIN_ROWS:,} rows or {MIN_MB:g} MB exceed 30% bloat.",
            ["Consider VACUUM FULL or REINDEX.", "Review update/delete workload."], [f"{r['table']}: {r['bloat_pct']:.1f}% ({r['dead']:,} dead of {r['total']:,})" for r in over30[:10]])
    high = [r for r in over20 if r not in over30]
    if high:
        add("PSQL_BLOAT_HIGH", "high", f"Tables with 20-30% bloat ({len(high)})", f"{len(high)} table(s) exceed 20% bloat.",
            ["Run manual VACUUM ANALYZE during a maintenance window."], [f"{r['table']}: {r['bloat_pct']:.1f}%" for r in high[:10]])
    moderate = [r for r in rows if r["material"] and BLOAT_MODERATE <= r["bloat_pct"] <= BLOAT_HIGH]
    if moderate:
        add("PSQL_BLOAT_MODERATE", "info", f"Tables with 10-20% bloat ({len(moderate)})", f"{len(moderate)} table(s) show moderate bloat.",
            ["Monitor autovacuum activity."], [f"{r['table']}: {r['bloat_pct']:.1f}%" for r in moderate[:10]])
    if flagged_dead:
        add("PSQL_DEAD_TUPLES", "high", f"High dead tuple ratio ({len(flagged_dead)})", f"{len(flagged_dead)} table(s) have more than {DEAD_RATIO_FLAG:.0f}% dead tuples.",
            ["Autovacuum may be insufficient. Review vacuum thresholds."], [f"{r['table']}: {r['dead_ratio']:.1f}% dead" for r in flagged_dead[:10]])
    if stale_av:
        add("PSQL_AUTOVACUUM_DELAYED", "medium", f"Delayed autovacuum ({len(stale_av)})",
            f"{len(stale_av)} table(s) with dead tuples have had no autovacuum for more than {AUTOVAC_STALE_DAYS} days before collection.",
            ["Investigate autovacuum configuration.", "Run VACUUM ANALYZE."],
            [f"{r['table']}: last autovacuum {r['last_autovacuum'] or 'never'}" + (f" ({r['autovacuum_age_days']:.0f} days)" if r["autovacuum_age_days"] is not None else "") for r in stale_av[:10]])
    if any(a["kind"] == "REINDEX" for a in actions):
        r = [a for a in actions if a["kind"] == "REINDEX"]
        add("PSQL_REINDEX", "high", f"REINDEX recommended ({len(r)})", "Large tables with more than 25% bloat were found.",
            ["Schedule REINDEX during a maintenance window. Statements are suggestions only and are not executed."], [a["statement"] for a in r])
    F.sort(key=lambda f: (SEV_ORDER[f["severity"]], f["code"]))

    # ---- executive summary + recommendations -------------------------------------------------------------
    S: list[str] = []
    if db_mb is not None:
        S.append(f"The QRadar PostgreSQL database size is {_size_text(db_mb)}.")
    if large:
        S.append(f"Analysis identified {len(large)} large table{'s' if len(large) != 1 else ''} (over {LARGE_TABLE_MB:.0f} MB) consuming {large_share:.0f}% of the total database size.")
    elif top10:
        S.append(f"No table exceeds {LARGE_TABLE_MB:.0f} MB. The 10 largest tables account for {top_share:.0f}% of the database.")
    if top10:
        S.append(f"The largest table is {top10[0]['table']} ({_size_text(top10[0]['mb'])}, {top10[0]['pct_of_db']:.1f}% of the database).")
    if rows:
        S.append(f"{len(measurable)} of {len(rows)} tables exhibit measurable bloat. Of these, {len(over20)} {'table exceeds' if len(over20) == 1 else 'tables exceed'} "
                 f"the recommended threshold of 20% bloat and should be reviewed" + (f" ({len(over30)} above 30%)." if over30 else "."))
        S.append("Autovacuum activity appears healthy across most tables." if len(stale_av) <= max(2, len(rows) // 50)
                 else f"Autovacuum shows delayed maintenance on {len(stale_av)} tables with dead tuples.")
        if stale_av and len(stale_av) <= max(2, len(rows) // 50):
            S[-1] += f" However, {len(stale_av)} table{'s show' if len(stale_av) != 1 else ' shows'} delayed maintenance and should be investigated."
    recs: list[dict[str, str]] = []
    seen_r: set[str] = set()
    for f in F:
        if f["severity"] == "info" and not f["recommendation"]:
            continue
        for r_ in f["recommendation"]:
            if r_ not in seen_r:
                seen_r.add(r_)
                recs.append({"priority": {"critical": "Critical", "high": "High", "medium": "Medium", "info": "Informational"}[f["severity"]], "text": r_, "finding": f["title"]})
    if not recs:
        recs.append({"priority": "Informational", "text": "No PostgreSQL maintenance action is needed. Keep reviewing database growth at each health check.", "finding": "PostgreSQL health"})

    summary = {"db_mb": db_mb, "db_size_text": _size_text(db_mb) if db_mb is not None else None, "db_size_basis": db_basis, "db_severity": db_sev, "total_tables": len(tables),
               "large_tables": len(large), "large_share_pct": large_share, "top10_share_pct": top_share, "bloated_tables": len(measurable), "tables_analysed_for_bloat": len(rows),
               "over_20": len(over20), "over_30": len(over30), "moderate": len(moderate), "dead_ratio_flagged": len(flagged_dead), "autovacuum_stale": len(stale_av),
               "never_autovacuumed": sum(1 for r in rows if r["never_autovacuumed"] and r["material"]), "reindex": sum(a["kind"] == "REINDEX" for a in actions),
               "vacuum": len(vacuum_rows), "ignored_small_tables": sum(1 for r in rows if not r["material"] and r["bloat_pct"] > BLOAT_HIGH), "as_of": ref.isoformat() if ref else None}
    return {"available": True, "database": {"name": DB_NAME, "mb": db_mb, "text": summary["db_size_text"], "severity": db_sev, "basis": db_basis,
                                          "all_databases": [{"database": str(r.get("database", "")).strip(), "mb": _num(r.get("mb"))} for r in db_size]},
            "summary": summary, "tables": tables, "bloat": rows, "top_tables": top10, "top_bloated": top_bloated, "findings": F, "recommendations": recs, "actions": actions,
            "executive_summary": S, "thresholds": {"min_rows": MIN_ROWS, "min_mb": MIN_MB, "stale_days": AUTOVAC_STALE_DAYS},
            "missing": [n for n, d in (("q_db_size", db_size), ("q_table_size", table_sizes), ("q_table_bloat", table_bloat)) if not d]}
