from app.analysis import logsources as L
from app.parsers import domain
from app.reports import app_rows


def _apps():
    apps = [{"id": "1401", "name": "Threat Intelligence", "manifest": '{"version":"2.6.0"}'}, {"id": "1053", "name": "IBM QRadar Hub", "image_repo": "qapp/1053:3.9.0-1"},
            {"id": "1057", "name": "Investigation Assistant", "manifest": '{"version":"1.4.0"}'}, {"id": "1052", "name": "pulse.full_name", "manifest": '{"version":"2.2.14"}'}]
    inst = [{"id": i, "name": n, "installed_application_id": i, "status": st, "task_status": "COMPLETED", "memory": m}
            for i, n, st, m in (("1401", "Threat Intelligence", "RUNNING", "800"), ("1053", "IBM QRadar Hub", "RUNNING", "600"),
                                ("1057", "Investigation Assistant", "ERROR", "800"), ("1052", "pulse.full_name", "RUNNING", "350"))]
    hosts = [{"id": "53", "ip": "1.1.1.1", "hostname": "con", "isconsole": "t", "status": "Active"},
             {"id": "59", "ip": "1.1.1.2", "hostname": "v1-8392554", "isconsole": "f", "status": "Active", "appliancetype": "4000"}]
    return domain.parse_applications(apps, inst, None, hosts, [{"ip": "1.1.1.1", "containers": [], "volumes": []}])


def test_analysis_keeps_version_memory_and_host_end_to_end():
    r = L.analyse_applications(_apps(), host_roles={"v1-8392554": "App Host"})
    by = {i["name"]: i for i in r["items"]}
    for name, ver, mem in (("Threat Intelligence", "2.6.0", 800), ("IBM QRadar Hub", "3.9.0", 600), ("QRadar Pulse", "2.2.14", 350)):
        assert by[name]["version"] == ver and by[name]["memory_mb"] == mem and by[name]["memory"] == f"{mem} MB" and by[name]["host"] == "v1-8392554"
    assert by["Investigation Assistant"]["health"] == "critical" and by["Threat Intelligence"]["health"] == "healthy"
    assert r["memory"]["total_mb"] == 2550 and r["memory"]["largest"] == {"name": "Threat Intelligence", "memory_mb": 800} or r["memory"]["largest"]["memory_mb"] == 800
    assert r["host_distribution"][0]["host"] == "v1-8392554" and r["host_distribution"][0]["role"] == "App Host" and r["by_role"] == {"App Host": 4}
    assert any("Highest memory allocation" in ln for ln in r["assessment"]) and any("v1-8392554" in ln for ln in r["assessment"])


def test_report_rows_never_print_dash_or_zero_when_data_exists():
    r = L.analyse_applications(_apps())
    rows = app_rows.rows(r["items"])
    assert app_rows.HEADER == ["Application", "App ID", "Version", "Status", "Host", "Memory", "Health"]
    flat = [c for row in rows for c in row]
    assert "-" not in flat and "0 MB" not in flat and "Not reported" not in flat
    ti = next(x for x in rows if x[0] == "Threat Intelligence")
    assert ti == ["Threat Intelligence", "1401", "2.6.0", "Running", "v1-8392554", "800 MB", "Healthy"]
    # genuinely missing data is labelled, not faked
    assert app_rows.rows([{"name": "X", "status": "unknown", "health": "warning"}])[0][1:6] == ["Not reported", "Not reported", "Unknown", "Not reported", "Not reported"]
