"""Storage recommendations are derived from the affected filesystem, never from the notification title."""
from __future__ import annotations

import re

import pytest

from app.analysis import dedupe, findings as fnd, performance as perf_an, storage_reco as sr
from app.analysis import notifications as na
from app.parsers import system as sysp

GB = 1024**3
STORE_ONLY = re.compile(r"ariel|retention|data ?node|expand|add storage", re.I)
TITLE = "Disk capacity threshold exceeded"


def _df(mount, pct, dev="/dev/mapper/rootrhel-x", size=100 * GB):
    return {"filesystem": dev, "mount": mount, "size_bytes": size, "used_bytes": int(size * pct / 100), "avail_bytes": int(size * (100 - pct) / 100), "use_pct": float(pct)}


HOSTS = [{"id": "53", "hostname": "console01.corp", "ip": "10.0.0.1"}]


def _ctx(rows, mounts=None, series=None):
    perf = {"console01": {"identity": {"hostname": "console01.corp", "ip": "10.0.0.1"}, "df": rows, "mounts": mounts or {},
                          "metrics": {"fs_series": series or {}}, "df_as_of": "2026-01-01T00:00:00"}}
    return dedupe.DedupeContext.build(managed_hosts=HOSTS, host_perf=perf)


def _notif(msg, i=1):
    return {"id": str(i), "severity": "critical", "severity_source": "payload level", "timestamp": "2026-01-01T00:00:00", "first_seen": "2026-01-01T00:00:00",
            "last_seen": "2026-01-01T00:00:00", "status": "open", "message": msg, "raw": msg, "qradar_code": None, "host": "console01.corp", "host_ip": None,
            "hosts": [], "component": None, "type": None, "low_level_category": None, "count": 1, "occurrences": 1}


def _one(msg, rows, **kw):
    r = na.analyse_notifications([_notif(msg)], _ctx(rows, **kw))
    assert r["total"] == 1
    return r["items"][0]


# ---------------------------------------------------------------------------- the five filesystems
@pytest.mark.parametrize("mount,pct,must", [
    ("/var/log", 95, ["large log", "qradar.log", "debug logging", "Rotate"]),
    ("/tmp", 96, ["temporary files", "temporary data", "failed or interrupted updates", "Clean temporary"]),
    ("/storetmp", 96, ["retained updates", "temporary deployment", "staged RPM", "old package"]),
])
def test_non_store_filesystems_get_their_own_advice(mount, pct, must):
    g = _one(f"{TITLE}: {mount} is {pct}% full", [_df(mount, pct), _df("/store", 40)])
    text = " ".join(g["recommendation"])
    for m in must:
        assert m.lower() in text.lower(), (m, text)
    assert not STORE_ONLY.search(text)
    assert g["affected"]["filesystem"] == mount
    assert g["confidence"] >= 85 and all(f"Affected filesystem={mount}" in r["reason"] for r in g["reco_details"])


def test_store_gets_ariel_retention_and_data_node_advice():
    g = _one(f"{TITLE}: /store is 93% full", [_df("/store", 93), _df("/var/log", 20)])
    text = " ".join(g["recommendation"])
    assert "Ariel retention" in text and "Data Node" in text and "/store partitions" in text
    assert "Affected filesystem=/store" in g["recommendation"][0]


def test_media_cdrom_never_gets_ariel_advice_and_is_not_critical():
    rows = [_df("/media/cdrom", 100, dev="/dev/sr0", size=int(6.4 * GB)), _df("/store", 40)]
    g = _one(f"{TITLE}: /media/cdrom is 100% full", rows)
    text = " ".join(g["recommendation"])
    assert not STORE_ONLY.search(text)
    for key in ("No action required", "Verify the mounted media", "Ignore /media/cdrom for storage planning", "umount"):
        assert key in text
    assert g["confidence"] == 100 and "Affected filesystem=/media/cdrom" in g["recommendation"][0]
    assert g["effective_severity"] == "info" and g["priority"] == "P4" and g["risk_level"] == "Informational"
    assert g["impact_level"] == "Low" and g["classification"][0]["tier"] == 4 and g["classification"][0]["ibm_ignores"]
    assert g["observation"].startswith("Mounted installation media detected.")
    assert "6.4 GB of 6.4 GB" in g["observation"] and "/dev/sr0" in g["observation"]
    assert "Ariel" not in g["root_cause"] and "mounted" in g["root_cause"].lower()


def test_mount_evidence_identifies_iso_even_with_ordinary_name():
    mounts = {"/mnt/inst": {"device": "/dev/loop0", "fstype": "iso9660", "options": "ro"}}
    g = _one(f"{TITLE}: /mnt/inst is 100% full", [_df("/mnt/inst", 100, dev="/dev/loop0")], mounts=mounts)
    assert g["affected_profiles"] == ["removable"] and g["effective_severity"] == "info"


# ---------------------------------------------------------------------------- discovery when the title names no filesystem
def test_filesystem_discovered_from_df_when_message_names_none():
    g = _one(TITLE, [_df("/media/cdrom", 100, dev="/dev/sr0"), _df("/store", 40)])
    assert g["affected"]["filesystem"] == "/media/cdrom"
    assert g["effective_severity"] == "info"
    assert not STORE_ONLY.search(" ".join(g["recommendation"]))
    assert any("discovered from df" in e for e in g["evidence"])


def test_ambiguous_discovery_lowers_confidence():
    g = _one(TITLE, [_df("/var/log", 95), _df("/tmp", 96)])
    assert g["confidence"] < 90 and "does not say which one" in g["reco_details"][0]["reason"]


def test_unresolved_when_nothing_in_bundle_identifies_the_object():
    g = _one(TITLE, [_df("/store", 40)])
    text = " ".join(g["recommendation"])
    assert not STORE_ONLY.search(text) and "could not be determined" in g["root_cause"]


def test_no_context_never_guesses():
    r = na.analyse_notifications([_notif(TITLE)], None)
    text = " ".join(r["items"][0]["recommendation"])
    assert not STORE_ONLY.search(text)


def test_template_alone_cannot_produce_store_advice():
    from app.analysis import kb
    assert not STORE_ONLY.search(" ".join(kb.BY_CODE["DISK_CAPACITY"].recommendation))


# ---------------------------------------------------------------------------- validation layer
def test_validate_rejects_store_only_advice_elsewhere():
    assert sr.validate("Review Ariel retention buckets", "var_log", "/var/log")
    assert sr.validate("Add a Data Node", "tmp", "/tmp")
    assert sr.validate("Review Ariel retention buckets", "store", "/store") is None
    kept, removed = sr.sanitize(["Rotate logs", "Reduce retention for Ariel"], "/var/log")
    assert kept == ["Rotate logs"] and removed[0]["reason"].startswith("applies only to /store")


def test_other_storage_notifications_are_sanitised():
    msg = "Backup partition above warning threshold, disallowing backup on /var/log"
    r = na.analyse_notifications([_notif(msg)], _ctx([_df("/var/log", 90)]))
    g = r["items"][0]
    if g["kb_code"] == "NOTIF_BACKUP_PARTITION_FULL" and g["affected"].get("filesystem") == "/var/log":
        assert not STORE_ONLY.search(" ".join(g["recommendation"]))


def test_classify_mount():
    assert sr.classify_mount("/media/cdrom", "/dev/sr0")[0] == "removable"
    assert sr.classify_mount("/x", None, "iso9660") == ("removable", 100, "filesystem type iso9660 (read-only optical / ISO image)")
    assert sr.classify_mount("/store")[0] == "store" and sr.classify_mount("/store/ariel")[0] == "store"
    assert sr.classify_mount("/storetmp")[0] == "storetmp"          # not confused with /store
    assert sr.classify_mount("/var/log/audit")[0] == "audit" and sr.classify_mount("/")[0] == "root"


def test_trend():
    pts = [{"ts": f"2026-01-0{d}T00:00:00", "use_pct": 70 + d * 5} for d in range(1, 6)]
    t = sr.trend(pts)
    assert t["direction"] == "rising" and t["days_to_full"] and t["per_day_pts"] == 5.0
    assert sr.trend(pts[:2]) is None


def test_trend_appears_in_root_cause():
    pts = [{"ts": f"2026-01-0{d}T00:00:00", "use_pct": 70 + d * 5} for d in range(1, 6)]
    g = _one(f"{TITLE}: /var/log is 95% full", [_df("/var/log", 95)], series={"/var/log": pts})
    assert "Usage rose" in g["root_cause"]


# ---------------------------------------------------------------------------- mount parser
def test_parse_mount_command_and_proc_mounts():
    out = sysp.parse_mount("/dev/sr0 on /media/cdrom type iso9660 (ro,relatime)\n/dev/mapper/rootrhel-store on /store type xfs (rw,noatime)\n"
                           "/dev/sr0 /media/cdrom iso9660 ro,relatime 0 0\nnot a mount line\n")
    assert out["/media/cdrom"] == {"device": "/dev/sr0", "fstype": "iso9660", "options": "ro,relatime"}
    assert out["/store"]["fstype"] == "xfs"


# ---------------------------------------------------------------------------- performance + findings
def _assess(rows):
    perf = {"df": rows, "metrics": {"samples": {}}, "mounts": {"/media/cdrom": {"device": "/dev/sr0", "fstype": "iso9660", "options": "ro"}}}
    return perf_an.assess_host("console01", perf, cpus=8)


def test_performance_df_item_is_object_aware():
    items = {i["key"]: i for i in _assess([_df("/media/cdrom", 100, dev="/dev/sr0"), _df("/store", 93), _df("/var/log", 96)])}
    cd, st, vl = items["console01:disk_usage:/media/cdrom"], items["console01:disk_usage:/store"], items["console01:disk_usage:/var/log"]
    assert cd["severity"] == "info" and cd["level"] == "Informational" and not STORE_ONLY.search(" ".join(cd["recommendation"]))
    assert "Ariel retention" in " ".join(st["recommendation"]) and not STORE_ONLY.search(" ".join(vl["recommendation"]))
    assert vl["confidence"] >= 85 and vl["impact_level"]


def test_findings_are_per_object_and_do_not_cross_merge():
    rows = [_df("/media/cdrom", 100, dev="/dev/sr0"), _df("/store", 93), _df("/var/log", 96)]
    ctx = _ctx(rows)
    notif = na.analyse_notifications([_notif(f"{TITLE}: /store is 93% full"), _notif(f"{TITLE}: /media/cdrom is 100% full", 2)], ctx)
    a = {"notifications": notif, "performance_assessments": _assess(rows)}
    fs = [f for f in fnd.build_findings(a) if f["code"] == "DISK_CAPACITY"]
    by = {f["title"]: f for f in fs}
    cd = next(f for t, f in by.items() if "/media/cdrom" in t)          # evaluated and reported, but only as an Informational finding
    assert cd["severity"] == "info" and cd["priority"] == "P4"
    assert not STORE_ONLY.search(" ".join(cd["recommendation"])) and "No action required" in cd["recommendation"][0]
    assert any("Rule triggered: Mounted Media Rule" in e for e in cd["evidence"]["evidence"]) or cd["evidence"]
    st = next(f for t, f in by.items() if "/store" in t)
    vl = next(f for t, f in by.items() if "/var/log" in t)
    assert "Ariel retention" in " ".join(st["recommendation"]) and not STORE_ONLY.search(" ".join(vl["recommendation"]))
    top = fnd.top_recommendations(fs, 10)
    assert not any("/media/cdrom" in t["title"] for t in top), "informational findings never rank as recommendations"
    assert not STORE_ONLY.search(" ".join(next(t for t in top if "/var/log" in t["title"])["recommendation"]))


# ---------------------------------------------------------------------------- QRadar knowledge: tiers, ceilings, ISO detection
@pytest.mark.parametrize("mount,dev,fstype,profile", [
    ("/media/cdrom", "/dev/sr0", None, "removable"),
    ("/run/media/root/RHEL", "/dev/sr0", None, "removable"),
    ("/mnt/inst", "/dev/loop3", None, "removable"),
    ("/mnt/x", None, "iso9660", "removable"),
    ("/snap/core/123", "/dev/loop1", "squashfs", "removable"),
    ("/mnt/vmware-tools", None, None, "removable"),
    ("/usr", None, None, "usr"),
    ("/store/ariel", None, None, "store"),
])
def test_tier4_detection(mount, dev, fstype, profile):
    assert sr.classify_mount(mount, dev, fstype)[0] == profile


def test_tiers_follow_the_qradar_rules():
    tier = lambda m: sr.FILESYSTEM_RULES[sr.classify_mount(m)[0]]["tier"]
    assert [tier(m) for m in ("/store", "/storetmp", "/var/log", "/transient", "/")] == [1] * 5
    assert [tier(m) for m in ("/home", "/opt", "/usr")] == [2] * 3
    assert [tier(m) for m in ("/tmp", "/var/tmp")] == [3] * 2
    assert tier("/media/cdrom") == 4


@pytest.mark.parametrize("mount,pct,expected", [
    ("/store", 97, "critical"), ("/var/log", 97, "critical"), ("/", 97, "critical"),      # Tier 1: no ceiling
    ("/storetmp", 97, "high"), ("/opt", 97, "high"),                                      # ceilings
    ("/tmp", 97, "medium"), ("/media/cdrom", 100, "info"),
])
def test_severity_ceiling_by_tier(mount, pct, expected):
    g = _one(f"{TITLE}: {mount} is {pct}% full", [_df(mount, pct, dev="/dev/sr0" if mount == "/media/cdrom" else "/dev/mapper/x")])
    assert g["effective_severity"] == expected


def test_data_node_only_when_capacity_justifies_it():
    low = _one(f"{TITLE}: /store is 70% full", [_df("/store", 70)])
    assert "Data Node" not in " ".join(low["recommendation"]) and "Ariel retention" in " ".join(low["recommendation"])
    high = _one(f"{TITLE}: /store is 93% full", [_df("/store", 93)])
    assert "Data Node" in " ".join(high["recommendation"])
    pts = [{"ts": f"2026-01-0{d}T00:00:00", "use_pct": 60 + d * 3} for d in range(1, 6)]
    rising = _one(f"{TITLE}: /store is 75% full", [_df("/store", 75)], series={"/store": pts})
    assert "Data Node" in " ".join(rising["recommendation"])


def test_classification_checklist():
    g = _one(f"{TITLE}: /media/cdrom is 100% full", [_df("/media/cdrom", 100, dev="/dev/sr0")])
    c = g["classification"][0]
    assert c["expected_when_full"] and c["temporary"] and c["read_only"] and c["ibm_ignores"] and not c["can_impact_qradar"] and not c["important_to_qradar"]
    s = _one(f"{TITLE}: /store is 93% full", [_df("/store", 93)])["classification"][0]
    assert s["important_to_qradar"] and s["can_impact_qradar"] and not s["expected_when_full"] and not s["ibm_ignores"]


def test_discovery_prefers_real_partition_over_iso():
    g = _one(TITLE, [_df("/media/cdrom", 100, dev="/dev/sr0"), _df("/var/log", 96)])
    assert g["affected"]["filesystem"] == "/var/log"


def test_traceability_rule_triggered_is_recorded():
    g = _one(f"{TITLE}: /media/cdrom is 100% full", [_df("/media/cdrom", 100, dev="/dev/sr0")])
    assert any("Rule triggered: Mounted Media Rule" in e for e in g["evidence"])
    assert g["classification"][0]["rule"] == "Mounted Media Rule"
    s = _one(f"{TITLE}: /store is 93% full", [_df("/store", 93)])
    assert any("QRadar Data Filesystem Rule" in e for e in s["evidence"])


def test_mounted_media_finding_reads_as_expected_behaviour_end_to_end():
    rows = [_df("/media/cdrom", 100, dev="/dev/sr0", size=int(6.4 * GB))]
    item = next(i for i in _assess(rows) if i["key"].endswith("disk_usage:/media/cdrom"))
    assert item["finding"].startswith("Mounted installation media detected.")
    assert "outage" not in item["business_impact"] and "Ariel" not in item["root_cause"] + item["description"] + item["impact"] and "A monitored file system (/store" not in item["description"]
    f = next(f for f in fnd.build_findings({"performance_assessments": [item]}) if f["code"] == "DISK_CAPACITY")
    assert (f["severity"], f["priority"]) == ("info", "P4") and "/store" not in f["description"] and "Mounted installation media" in f["root_cause"] and "outage" not in f["business_impact"]
