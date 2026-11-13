#!/usr/bin/env python3
"""Generate a realistic *synthetic* QRadar get_logs bundle for demos, QA and automated tests.

The content is fabricated (no customer data) but mirrors the layout the platform parses:
  * <console>/deployment.xml
  * per-host directories with df / free / top / ps / lscpu / sar outputs
  * PostgreSQL table exports (COPY format) – notification_view, managedhost, sensordevice, wincollect, applications, licences, usage history
  * auto_update logs and version files

Usage:  python tools/make_sample_getlogs.py out.tar.gz [--profile healthy|troubled] [--seed N]
"""
from __future__ import annotations

import argparse
import io
import random
import tarfile
from datetime import datetime, timedelta, timezone

HOSTS = [  # (id, hostname, ip, role/type, cpus, ram_gb, disk_gb)
    (53, "qr-console01", "10.10.1.10", "Console", 32, 128, 8000),
    (55, "qr-ep01", "10.10.1.21", "EventProcessor", 24, 64, 12000),
    (56, "qr-ec01", "10.10.1.22", "EventCollector", 16, 32, 2000),
    (57, "qr-fp01", "10.10.1.23", "FlowProcessor", 16, 64, 4000),
    (58, "qr-apphost01", "10.10.1.30", "AppHost", 16, 64, 2000),
    (59, "qr-dn01", "10.10.1.40", "DataNode", 24, 64, 20000),
]


def copy_block(table: str, cols: list[str], rows: list[list]) -> str:
    out = [f"COPY public.{table} ({', '.join(cols)}) FROM stdin;"]
    for r in rows:
        out.append("\t".join("\\N" if v is None else str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ") for v in r))
    out.append("\\.\n")
    return "\n".join(out)


def deployment_xml(profile: str) -> str:
    hosts = []
    for hid, name, ip, role, *_ in HOSTS:
        ha = ""
        if profile == "healthy" and name == "qr-console01":
            ha = ' ha_peer="qr-console02" ha_role="primary" ha_status="Synchronized"'
        hosts.append(f'  <host id="{hid}" hostname="{name}" ip="{ip}" type="{role}" status="{"error" if profile == "troubled" and name == "qr-ec01" else "active"}" version="7.5.0" token="tok-{hid}"{ha}>\n'
                     f'    <component type="{role}" name="{role.lower()}-{hid}" id="{1000 + hid}"/>\n'
                     + (f'    <sshTunnel remoteHostIp="10.10.1.10" remotePort="22" name="host_{hid}_tunnel" reverseSource="false"/>\n' if role == "AppHost" else "") + '  </host>')
    if profile == "healthy":
        hosts.append('  <host id="54" hostname="qr-console02" ip="10.10.1.11" type="Console" status="active" version="7.5.0" token="tok-54" ha_peer="qr-console01" ha_role="secondary" ha_status="Synchronized"/>')
    comp = '  <component type="Ecs" host="999" name="orphan-ecs"/>\n' if profile == "troubled" else ""
    # routing declared by deployment.xml: EC -> EP -> Console and DN -> FP -> Console (the connection target is the upstream side)
    cx = "".join(f'  <connection type="{t}"><source id="{1000 + a}"/><target id="{1000 + b}"/></connection>\n'
                 for t, a, b in (("eventCxn", 56, 55), ("eventCxn", 55, 53), ("flowCxn", 57, 53), ("dnCxn", 59, 57)))
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<deployment version="7.5.0">\n' + "\n".join(hosts) + f"\n{comp}{cx}</deployment>\n"


def sar_text(host_name: str, cpus: int, profile: str, rnd: random.Random, day: datetime) -> str:
    lines = [f"Linux 4.18.0-513.el8.x86_64 ({host_name})\t{day:%m/%d/%Y}\t_x86_64_\t({cpus} CPU)\n"]
    stress = profile == "troubled" and host_name in ("qr-ep01", "qr-console01")
    times = [day.replace(hour=0, minute=0, second=0) + timedelta(minutes=10 * i) for i in range(144)]

    def hdr(t, cols):
        return f"{t:%I:%M:%S %p}     {cols}"

    out = [lines[0]]
    out.append(hdr(times[0], "CPU     %user     %nice   %system   %iowait    %steal     %idle"))
    for t in times:
        busy = 55 + 30 * (0.5 + 0.5 * __import__("math").sin(t.hour / 24 * 6.28)) if stress else 22 + 12 * (0.5 + 0.5 * __import__("math").sin(t.hour / 24 * 6.28))
        iow = rnd.uniform(14, 28) if stress else rnd.uniform(0.2, 2.0)
        user = max(busy - 8, 3) + rnd.uniform(-3, 3)
        sysc = 6 + rnd.uniform(-1, 1)
        idle = max(0.0, 100 - user - sysc - iow - 0.2)
        out.append(f"{t:%I:%M:%S %p}     all     {user:6.2f}      0.00     {sysc:6.2f}     {iow:6.2f}      0.20     {idle:6.2f}")
    out.append("")
    out.append(hdr(times[0], "kbmemfree   kbavail kbmemused  %memused kbbuffers  kbcached  kbcommit   %commit  kbactive   kbinact   kbdirty"))
    total = 64 * 1024 * 1024
    for t in times:
        used_pct = rnd.uniform(90, 96) if stress else rnd.uniform(48, 62)
        used = int(total * used_pct / 100)
        out.append(f"{t:%I:%M:%S %p}   {total - used:9d} {int((total - used) * 1.2):9d} {used:9d}     {used_pct:5.2f}    120000   9000000  30000000     40.00  20000000   5000000       200")
    out.append("")
    out.append(hdr(times[0], "kbswpfree kbswpused  %swpused  kbswpcad   %swpcad"))
    for t in times:
        sw = rnd.uniform(18, 35) if stress else 0.0
        out.append(f"{t:%I:%M:%S %p}   {int(8e6 * (1 - sw / 100)):9d} {int(8e6 * sw / 100):9d}     {sw:5.2f}         0      0.00")
    out.append("")
    out.append(hdr(times[0], "runq-sz  plist-sz   ldavg-1   ldavg-5  ldavg-15   blocked"))
    for t in times:
        l1 = rnd.uniform(cpus * 1.1, cpus * 2.2) if stress else rnd.uniform(1, cpus * 0.3)
        out.append(f"{t:%I:%M:%S %p}       {int(l1)}       812     {l1:5.2f}     {l1 * 0.95:5.2f}     {l1 * 0.9:5.2f}         0")
    out.append("")
    out.append(hdr(times[0], "DEV       tps     rkB/s     wkB/s   areq-sz    aqu-sz     await     svctm     %util"))
    for t in times:
        aw = rnd.uniform(22, 70) if stress else rnd.uniform(1.0, 6.0)
        out.append(f"{t:%I:%M:%S %p}     dev8-0   {rnd.uniform(80, 400):7.2f}  {rnd.uniform(500, 6000):8.2f}  {rnd.uniform(1000, 25000):8.2f}     38.10     {aw / 8:5.2f}   {aw:7.2f}      1.10     {min(100, aw * 1.3):5.1f}")
    out.append("")
    out.append(hdr(times[0], "IFACE   rxpck/s   txpck/s    rxkB/s    txkB/s   rxcmp/s   txcmp/s  rxmcst/s   %ifutil"))
    for t in times:
        out.append(f"{t:%I:%M:%S %p}     eth0  {rnd.uniform(2000, 9000):8.2f}  {rnd.uniform(1500, 6000):8.2f}  {rnd.uniform(800, 4000):9.2f}  {rnd.uniform(600, 3000):9.2f}      0.00      0.00      0.10      3.20")
    out.append("")
    out.append(hdr(times[0], "IFACE   rxerr/s   txerr/s    coll/s  rxdrop/s  txdrop/s  txcarr/s  rxfram/s  rxfifo/s  txfifo/s"))
    for t in times:
        d = rnd.uniform(0, 12) if profile == "troubled" and host_name == "qr-ec01" else 0.0
        out.append(f"{t:%I:%M:%S %p}     eth0      0.00      0.00      0.00 {d:9.2f}      0.00      0.00      0.00      0.00      0.00")
    return "\n".join(out) + "\n"


def top_text(stress: bool, rnd: random.Random) -> str:
    procs = [("ecs-ep", 85 if stress else 24), ("postgres", 48 if stress else 11), ("java", 40 if stress else 14), ("ariel_proxy_server", 22 if stress else 6), ("httpd", 6), ("tomcat", 12), ("docker", 8)]
    out = ["top - 10:15:01 up 94 days,  3:21,  1 user,  load average: 21.30, 19.80, 18.11", "Tasks: 612 total,   4 running", "%Cpu(s): 62.0 us,  9.0 sy,  0.0 ni, 14.0 id, 14.5 wa,  0.0 hi,  0.5 si,  0.0 st" if stress else "%Cpu(s): 18.0 us,  5.0 sy,  0.0 ni, 76.0 id,  0.8 wa,  0.0 hi,  0.2 si,  0.0 st", "", "  PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND"]
    for i, (n, c) in enumerate(procs):
        out.append(f"{1000 + i:5d} root      20   0 8123456 {rnd.randint(300, 9000)}m  12000 S {c:5.1f}  {rnd.uniform(1, 18):4.1f}  120:00.00 {n}")
    return "\n".join(out) + "\n"


def df_text(profile: str, name: str) -> str:
    full = profile == "troubled" and name in ("qr-ep01", "qr-dn01")
    rows = [("/dev/mapper/rhel-root", 100, 41), ("/dev/sda1", 1, 28), ("/dev/mapper/storerhel-store", 8000, 93 if full else 54), ("/dev/mapper/storerhel-transient", 400, 31),
            ("/dev/mapper/rhel-var_log", 50, 96 if full else 38), ("/dev/mapper/storerhel-storetmp", 30, 22)]
    mounts = ["/", "/boot", "/store", "/transient", "/var/log", "/storetmp"]
    out = ["Filesystem                          Size  Used Avail Use% Mounted on"]
    for (dev, gb, pct), m in zip(rows, mounts):
        used = gb * pct / 100
        out.append(f"{dev:35s} {gb:4d}G {used:4.0f}G {gb - used:4.0f}G  {pct}% {m}")
    return "\n".join(out) + "\n"


def tables(profile: str, rnd: random.Random) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    t: dict[str, str] = {}
    mh = [[h[0], h[1], h[2], h[3], "active" if not (profile == "troubled" and h[1] == "qr-ec01") else "error", "7.5.0", h[4], h[5] * 1024**3, h[6] * 1024**3] for h in HOSTS]
    t["managedhost"] = copy_block("managedhost", ["id", "hostname", "ip", "appliance_type", "status", "version", "cpu", "memory", "disk"], mh)
    notif = [
        [1, "error" if profile == "troubled" else "warning", "Disk usage on /store has exceeded 93% on qr-ep01", "qr-ep01", 0, (now - timedelta(hours=3)).isoformat()],
        [2, "critical", "License EPS threshold exceeded: current 28,400 EPS exceeds licensed 25,000 EPS", "qr-console01", 0, (now - timedelta(days=1)).isoformat()],
        [3, "warning", "Auto update failed: unable to connect to the update server public.dhe.ibm.com", "qr-console01", 0, (now - timedelta(days=2)).isoformat()],
        [4, "error", "Events were not parsed: Unknown log source type for 14 sources", "qr-ec01", 0, (now - timedelta(hours=9)).isoformat()],
        [5, "warning", "Backup failed: unable to write to /store/backup", "qr-console01", 0, (now - timedelta(days=3)).isoformat()],
        [6, "error", "WinCollect agents disconnected: 12 agents have not checked in", "qr-ec01", 0, (now - timedelta(hours=20)).isoformat()],
        [7, "warning", "Application ThreatIntel container restarted unexpectedly", "qr-apphost01", 0, (now - timedelta(hours=5)).isoformat()],
        [8, "warning", "HA cluster qr-console01 is not synchronized (DRBD Inconsistent)", "qr-console01", 0, (now - timedelta(hours=2)).isoformat()],
        [9, "info", "Scheduled report generation completed", "qr-console01", 1, (now - timedelta(days=4)).isoformat()],
        [10, "warning", "Ariel searches are slow: 17 searches queued", "qr-ep01", 0, (now - timedelta(hours=1)).isoformat()],
        [11, "error", "Managed host qr-ec01 is not responding (hostcontext down)", "qr-ec01", 0, (now - timedelta(hours=6)).isoformat()],
        [12, "warning", "Events dropped: event pipeline queue overflow on qr-ep01", "qr-ep01", 0, (now - timedelta(minutes=50)).isoformat()],
        # repeats of the same condition (deduplicated by impacted object) and look-alikes that must stay separate
        [13, "warning", "Disk usage on /store has exceeded 91% on qr-ep01", "qr-ep01", 0, (now - timedelta(days=1, hours=3)).isoformat()],
        [14, "error", "Disk usage on /store has exceeded 95% on qr-ep01", "qr-ep01", 0, (now - timedelta(days=2)).isoformat()],
        [15, "warning", "Disk usage on /store has exceeded 90% on qr-console01", "qr-console01", 0, (now - timedelta(days=1)).isoformat()],
        [16, "warning", "Auto update failed: unable to connect to the update server public.dhe.ibm.com", "qr-console01", 0, (now - timedelta(days=3)).isoformat()],
        [17, "warning", "Auto update failed: unable to connect to the update server public.dhe.ibm.com", "qr-console01", 0, (now - timedelta(days=4)).isoformat()],
        [18, "warning", "Auto update failed: unable to connect to the update server public.dhe.ibm.com", "qr-console01", 0, (now - timedelta(days=5)).isoformat()],
    ] if profile == "troubled" else [
        [1, "info", "Scheduled report generation completed", "qr-console01", 1, (now - timedelta(days=4)).isoformat()],
        [2, "warning", "Auto update failed: unable to connect to the update server", "qr-console01", 0, (now - timedelta(days=9)).isoformat()],
        [3, "warning", "Disk usage on /store reached 81%", "qr-ep01", 0, (now - timedelta(days=1)).isoformat()],
    ]
    t["notification_view"] = copy_block("notification_view", ["id", "severity", "message", "host", "closed", "create_time"], notif)
    # --- log sources in the real get_logs layout: sensordevice has no protocol/status text; the protocol is reached through
    #     spconfig -> sensorprotocolconfig -> sensorprotocol, and the DSM through devicetypeid -> sensordevicetype.
    protocols = {0: ("Syslog", "Syslog"), 22: ("TLSSyslog", "TLS Syslog"), 8: ("JDBC", "JDBC"), 11: ("SNMPv1", "SNMPv1"), 1: ("SNMPv2", "SNMPv2"), 2: ("LEA", "OPSEC/LEA"),
                 15: ("LogFileProtocol", "Log File"), 39: ("WinCollect", "WinCollect"), 62: ("AmazonAWSRESTAPI", "Amazon AWS S3 REST API"),
                 70: ("Office365RESTAPI", "Office 365 REST API"), 32: ("SmbTailProtocol", "SMB Tail"), 12: ("Forwarded", None), 19: ("CiscoFirepowerEstreamer", "Cisco Firepower eStreamer")}
    t["sensorprotocol"] = copy_block("sensorprotocol", ["id", "protocolname", "autodiscoveryport", "transmissionprotocol", "protocoldescription"],
                                     [[k, v[0], 0, "UDP,TCP" if k == 0 else None, v[1]] for k, v in protocols.items()])
    # (id, devicetypename, description, category id, default_protocol)
    types = {1: ("WindowsAuthServer", "Microsoft Windows Security Event Log", 3, 0), 2: ("LinuxServer", "Linux OS", 3, 0), 3: ("PaSeries", "Palo Alto PA Series", 2, 0),
             4: ("ASA", "Cisco Adaptive Security Appliance (ASA)", 2, 0), 5: ("UniversalDSM", "Universal DSM", 5, None), 6: ("AmazonAWSCloudTrail", "Amazon AWS CloudTrail", 5, 62),
             7: ("Office365", "Microsoft Office 365", 5, 70), 8: ("OracleDBListener", "Oracle Database Listener", 5, 8), 9: ("CheckPoint", "Check Point FireWall-1", 2, 2),
             10: ("GenericLogDSM", "SIM Generic Log DSM", 4, 0), 11: ("FortiGate", "Fortinet FortiGate Security Gateway", 2, 0),
             12: ("WinCollectAgent", "Microsoft Windows Security Event Log (WinCollect)", 3, None), 13: ("SIMAudit", "SIM Audit", 4, None)}
    t["sensordevicetype"] = copy_block("sensordevicetype", ["id", "devicetypename", "devicetypedescription", "devicecategoryid", "default_protocol"],
                                       [[k, v[0], v[1], v[2], v[3]] for k, v in types.items()])
    t["sensordevicecategory"] = copy_block("sensordevicecategory", ["id", "categoryname", "categorydescription"],
                                           [[2, "Firewall/Router", ""], [3, "Authentication/Authorization", ""], [4, "SEM/SIM", ""], [5, "SW/Integration", ""]])
    # protocol configurations (config 0 is QRadar's built-in 'default syslog')
    configs = {0: 0, 1: 22, 2: 8, 3: 11, 4: 2, 5: 15, 6: 39, 7: 62, 8: 70, 9: 32}
    t["sensorprotocolconfig"] = copy_block("sensorprotocolconfig", ["id", "spid", "configname", "defaultconfig", "status_record"],
                                           [[k, v, "default syslog" if k == 0 else f"cfg-{k}", "t" if k == 0 else "f", None] for k, v in configs.items()])
    t["sensorprotocolconfigparameters"] = copy_block("sensorprotocolconfigparameters", ["name", "sensorprotocolconfigid", "value", "id", "paramtype"],
                                                     [["serviceType", 5, "SFTP", 1, "OPTION"]])
    t["sensordeviceprotocols"] = copy_block("sensordeviceprotocols", ["sensordevicetypeid", "sensorprotocolid", "id", "documented"],
                                            [[5, 0, 1, "t"], [5, 22, 2, "t"], [5, 12, 3, "t"], [12, 39, 4, "t"]])
    t["deployed_component"] = copy_block("deployed_component", ["id", "name", "managed_host_id", "component_id", "changed"], [[7, "eventcollector0", 56, 113, "f"]])
    n_ls = 140 if profile == "troubled" else 60
    ls_rows = []
    # type -> spconfig (None means: resolved through the DSM default / documented protocol)
    spcfg = {1: 0, 2: 0, 3: 1, 4: 0, 5: None, 6: 7, 7: 8, 8: 2, 9: 4, 10: 5, 11: 0, 12: 6}
    ms = lambda dt: int(dt.timestamp() * 1000)
    names = {11: "Fortigate"}
    for i in range(n_ls):
        tid = rnd.choice([k for k in types if k != 13])
        r = rnd.random()
        status = "error" if profile == "troubled" and r < 0.08 else "disabled" if r < 0.14 else "enabled"
        silent = profile == "troubled" and 0.08 <= r < 0.2
        last = now - (timedelta(days=rnd.randint(3, 40)) if silent else timedelta(minutes=rnd.randint(1, 50)))
        eps = round(rnd.expovariate(1 / 120) if status == "enabled" and not silent else 0)
        nm = names.get(tid) or types[tid][0]
        ls_rows.append([i + 1, f"10.20.{i // 250}.{i % 250 + 1}", f"{nm} @ 10.20.{i // 250}.{i % 250 + 1}", "", "7", "t" if status != "disabled" else "f", "t", "t", tid,
                        spcfg[tid], ms(last), ms(now - timedelta(days=200)), eps, eps * 2, f"10.20.{i // 250}.{i % 250 + 1}", "f"])
    # QRadar's own components (category SEM/SIM) live in the same table
    ls_rows.append([9001, "127.0.0.1", "SIM Audit-2 :: qr-console01", "", "7", "t", "f", "t", 13, None, ms(now), ms(now - timedelta(days=300)), 3, 40, None, "f"])
    t["sensordevice"] = copy_block("sensordevice", ["id", "hostname", "devicename", "devicedescription", "eccomponentid", "deviceenabled", "autodiscovered", "deployed", "devicetypeid",
                                                    "spconfig", "timestamp_last_seen", "creationdate", "eps60s", "peakeps60s", "sending_ip", "gateway"], ls_rows)
    n_agents = 95
    wc = []
    for i in range(n_agents):
        ver = rnd.choices(["10.1.8", "10.1.5", "7.3.1", "7.2.9"], weights=[50, 25, 15, 10] if profile == "troubled" else [80, 15, 4, 1])[0]
        disc = profile == "troubled" and rnd.random() < 0.13
        managed = rnd.random() > (0.2 if profile == "troubled" else 0.04)
        wc.append([i + 1, f"WIN-SRV{i + 1:03d}", f"10.30.{i // 250}.{i % 250 + 1}", ver, "t" if managed else "f", "disconnected" if disc else "connected", "qr-ec01" if managed else None,
                   (now - (timedelta(days=5) if disc else timedelta(minutes=rnd.randint(1, 30)))).isoformat(), "Certificate verification failed" if disc and rnd.random() < 0.3 else None])
    t["wincollect_agent"] = copy_block("wincollect_agent", ["id", "name", "ip", "version", "managed", "status", "destination", "last_checkin", "config_error"], wc)
    apps = [[1, "Log Source Management", "7.0.3", "7.0.5"], [2, "Pulse", "2.2.1", None], [3, "ThreatIntel", "3.1.0", "3.2.0"], [4, "User Behavior Analytics", "4.1.2", None], [5, "QRadar Assistant", "3.0.4", None], [6, "Use Case Manager", "3.9.0", "3.10.0"]]
    t["installed_application"] = copy_block("installed_application", ["id", "name", "version", "latest_version"], apps)
    inst = []
    for a in apps:
        bad = profile == "troubled" and a[1] in ("ThreatIntel", "User Behavior Analytics", "Pulse")
        status = "running" if not bad else {"ThreatIntel": "degraded", "User Behavior Analytics": "error", "Pulse": "running"}[a[1]]
        inst.append([a[0], a[0], "qr-apphost01", status, round(rnd.uniform(1, 40), 1), 96.0 if a[1] == "Pulse" and profile == "troubled" else round(rnd.uniform(20, 70), 1),
                     14 if a[1] == "ThreatIntel" and profile == "troubled" else 0, "Container exited with code 137 (OOMKilled)" if a[1] == "User Behavior Analytics" and profile == "troubled" else None])
    t["installed_application_instance"] = copy_block("installed_application_instance", ["id", "installed_application_id", "managed_host", "status", "cpu_usage", "memory_percent", "restart_count", "error"], inst)
    t["license"] = copy_block("license", ["type", "value", "expiry"], [["eps", 25000, (now + timedelta(days=(45 if profile == "troubled" else 400))).isoformat()], ["fpm", 1200000, None], ["apps", 10, None]])
    # real get_logs licence layout: serverhost ids differ from managedhost ids, licence text is a key=value blob
    exp = (now + timedelta(days=(45 if profile == "troubled" else 400))).strftime("%Y%m%d%H:%M:%S")
    sh = [[100 + h[0], h[0], h[1], h[2]] for h in HOSTS]
    t["serverhost"] = copy_block("serverhost", ["id", "managed_host_id", "hostname", "ip"], sh)
    blob = lambda ident, ev, fl, e: f"identity={ident}\\nconsoleEventLimit={ev}\\nflowLimit={fl}\\nlicenseExpiration={e}\\nlicenseType=Software"
    t["license_key"] = copy_block("license_key", ["license_id", "host_id", "deployed", "license_deployed", "license_identity"],
                                  [[1, 153, "t", blob("QRadar Console", 25000, 1200000, exp), "QRadar Console"], [2, 158, "t", blob("QRadar App Host", 1000, 0, "9999010100:00:00"), "QRadar App Host"]])
    eps_hist, fpm_hist = [], []
    for d in range(120, 0, -1):
        base = (17000 + (120 - d) * 85) if profile == "troubled" else (9000 + (120 - d) * 12)
        v = base + rnd.uniform(-1200, 1200)
        eps_hist.append([(now - timedelta(days=d)).date().isoformat(), round(v), round(v * 1.3)])
        fpm_hist.append([(now - timedelta(days=d)).date().isoformat(), round(v * 22), round(v * 28)])
    t["eps_history"] = copy_block("eps_history", ["day", "eps", "peak"], eps_hist)
    t["fpm_history"] = copy_block("fpm_history", ["day", "fpm", "peak"], fpm_hist)
    t["auto_update_history"] = copy_block("auto_update_history", ["time", "type", "status", "version", "message"],
                                          [[(now - timedelta(days=3)).isoformat(), "DSM", "failed" if profile == "troubled" else "success", "2024.10", "unable to connect to update server" if profile == "troubled" else None],
                                           [(now - timedelta(days=10)).isoformat(), "Protocol", "success", "2024.09", None]])
    return t


def build(path: str, profile: str, seed: int) -> None:
    rnd = random.Random(seed)
    day = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    files: dict[str, bytes] = {}
    root = "get_logs_qr-console01"
    files[f"{root}/qr-console01/store/configservices/staging/globalconfig/deployment.xml"] = deployment_xml(profile).encode()
    files[f"{root}/qr-console01/VERSION"] = b"QRadar 7.5.0 UP8 Build 20240101123456\nIBM Security QRadar SIEM\n"
    files[f"{root}/qr-console01/system_info/dmidecode.txt"] = b"System Information\n\tManufacturer: VMware, Inc.\n\tProduct Name: VMware Virtual Platform\n"
    files[f"{root}/qr-console01/opt/qradar/conf/nva.conf"] = (b"BUILD_VERSION=2024_1_0_20240101123456\nEXTRA_VERSION=Internal build version: 2024.1.0.20240101123456.<br>OS is Red Hat Enterprise Linux release 8.10 (Ootpa)<br>"
                                                              b"Kernel is Linux qr-console01 4.18.0-553.el8_10.x86_64<br>\n")
    files[f"{root}/qr-console01/var/log/hotfix_patcher.log"] = b"No hotfix history available.\n"
    csv_dir = f"{root}/qr-console01/pipelinePerformanceCsvFiles"
    files[f"{csv_dir}/pipeline_performance_ecs_ep.csv"] = ("Month,Day,Hour,60sEventRate,300sEventRate,900sEventRate,MaxSeen\n" + "".join(
        f"Nov,4,04:{m:02d}:55,{(40 + m) * 100:.2f},{(38 + m) * 100:.2f},{(36 + m) * 100:.2f},8000.00\n" for m in range(0, 30))).encode()
    files[f"{csv_dir}/pipeline_performance_incoming_flows.csv"] = ("Month,Day,Time,60s_raw,60s,peak_in_last_60s_raw,peak_in_last_60s,max_seen_raw,max_seen,license_threshold\n" + "".join(
        f"Nov,4,04:{m:02d}:09,0.00,0.00,0.00,0.00,0.00,0.00,20000.00\n" for m in range(0, 30))).encode()
    files[f"{root}/qr-console01/opt/qradar/conf/masterlist"] = ("\n".join(h[2] for h in HOSTS)).encode()
    for hid, name, ip, role, cpus, ram, disk in HOSTS:
        d = f"{root}/{name}_{ip}"
        files[f"{d}/hostname"] = f"{name}.corp.example\n".encode()
        files[f"{d}/df"] = df_text(profile, name).encode()
        files[f"{d}/free"] = (f"              total        used        free      shared  buff/cache   available\nMem:       {ram * 1024 * 1024}    {int(ram * 1024 * 1024 * 0.55)}      {int(ram * 1024 * 1024 * 0.1)}      1024      {int(ram * 1024 * 1024 * 0.3)}     {int(ram * 1024 * 1024 * 0.4)}\nSwap:      8388604           0     8388604\n").encode()
        files[f"{d}/lscpu"] = f"CPU(s):                {cpus}\nModel name:            Intel(R) Xeon(R) Gold 6248\nSocket(s): 2\n".encode()
        files[f"{d}/top"] = top_text(profile == "troubled" and name in ("qr-ep01", "qr-console01"), rnd).encode()
        files[f"{d}/ps"] = ("USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND\n" + "\n".join(f"apache {2000 + i} 0.1 0.4 400000 90000 ? S 01:00 0:10 /usr/sbin/httpd -DFOREGROUND" for i in range(65 if profile == "troubled" and name == "qr-console01" else 12)) + "\n").encode()
        files[f"{d}/sar/sar_{day:%d}"] = sar_text(name, cpus, profile, rnd, day).encode()
        files[f"{d}/var/log/qradar.error"] = (f"Oct 12 03:11:22 {name} [hostcontext] autossh tunnel to 10.10.1.21 failed: connection refused\n" * (3 if profile == "troubled" and name == "qr-ec01" else 0)).encode()
    for tname, content in tables(profile, rnd).items():
        files[f"{root}/qr-console01/postgres/{tname}.sql"] = content.encode()
    files[f"{root}/qr-console01/var/log/autoupdate.log"] = (b"Could not resolve host: public.dhe.ibm.com\nFailed to download update package\n" if profile == "troubled" else b"Connection OK. Up to date.\n")
    with tarfile.open(path, "w:gz") as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = int(datetime.now().timestamp())
            tf.addfile(ti, io.BytesIO(data))
    print(f"wrote {path}  ({len(files)} files, profile={profile})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--profile", choices=["healthy", "troubled"], default="troubled")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    build(a.out, a.profile, a.seed)
