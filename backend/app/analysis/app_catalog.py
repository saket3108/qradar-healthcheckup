"""Configurable catalog for the QRadar application and content recommendation engine.

Everything product-specific lives here so the catalog can be edited without touching the engine.  Version / requirement statements were taken
from the IBM QRadar documentation; where the documentation could not be checked for an item the minimum is ``None`` and the engine reports
"Compatibility Review Required" (or a documented qualifier) instead of guessing.  Names are matched through :func:`app.parsers.content_ext.normalise`
(exact match on the normalised key, never substring) so that e.g. "Threat Intelligence" can never be mistaken for "Threat Monitoring".
"""
from __future__ import annotations

from typing import Any

# scoring model (configurable): relevance, SOC impact, ease of effort, compatibility, dependency readiness, business value; each factor is rated 0-5
WEIGHTS: dict[str, float] = {"impact": 0.28, "relevance": 0.24, "effort": 0.08, "compat": 0.14, "deps": 0.12, "value": 0.14}
HIGH_AT, MEDIUM_AT = 72.0, 52.0       # score thresholds; a missing item is never Critical

PHASES = {1: "Foundation", 2: "Detection content", 3: "Behavioural and network analytics", 4: "Analyst productivity"}

STATUSES = ["Already Installed", "Installed - Needs Attention", "Recommended", "Optional", "Not Applicable", "Compatibility Review Required", "Installation Status Unknown"]

DOC_LIB = "IBM QRadar documentation"

CATALOG: list[dict[str, Any]] = [
    {"id": "ueba_ml", "name": "UEBA + Machine Learning Analytics", "type": "Application", "phase": 3, "relevance": "user_activity", "when_relevant": "Recommended",
     "components": [
         {"label": "User Entity Behavior Analytics (UEBA)", "aliases": ["user entity analytics", "user entity behavior analytics", "ueba", "uba", "user behavior analytics"], "app_ids": [1101]},
         {"label": "Machine Learning Analytics", "aliases": ["machine learning analytics", "ml analytics", "ml"], "app_ids": [1102]}],
     "min_version": (7, 4, 3), "min_text": "QRadar 7.4.3 Fix Pack 6 or later for Machine Learning Analytics; the UEBA app must be installed and configured first", "compat_basis": "version",
     "impact": 4, "effort": 2, "value": 4,
     "benefit_business": "Earlier detection of compromised accounts and insider threats using user risk profiling and predictive models.",
     "benefit_technical": "Adds user risk scores, peer-group and machine-learning models on top of existing authentication and activity events.",
     "prereq": ["UEBA needs 1 GB and Machine Learning Analytics at least 2 GB (5 GB recommended) of free memory in the application pool", "User-activity log sources reporting into QRadar",
                "Sense DSM installed and UEBA configured with a populated dashboard before Machine Learning Analytics is enabled"],
     "ref": "IBM QRadar documentation: Installing the User Entity Behavior Analytics app; Prerequisites for installing the Machine Learning Analytics app"},
    {"id": "investigation_assistant", "name": "Investigation Assistant", "type": "Application", "phase": 4, "relevance": "always", "when_relevant": "Optional",
     "aliases": ["investigation assistant"], "app_ids": [1057], "min_version": None, "compat_basis": "dependency",
     "min_text": "No QRadar minimum was retrieved from the reviewed documentation; the app needs 500 MB of free application-pool memory and bidirectional internet access on port 443",
     "impact": 3, "effort": 3, "value": 3,
     "benefit_business": "Shorter investigation time per offense through guided, AI-assisted analysis.",
     "benefit_technical": "Summarises offenses and suggests investigation steps inside the QRadar console.",
     "prereq": ["500 MB of free memory in the application pool", "Bidirectional internet access on port 443 (data leaves the environment: review with the security owner)"],
     "ref": "IBM QRadar documentation: Installing the Investigation Assistant app; Upgrading the Investigation Assistant app"},
    {"id": "analyst_workflow", "name": "Analyst Workflow", "type": "Application", "phase": 4, "relevance": "always", "when_relevant": "Compatibility Review Required",
     "aliases": ["analyst workflow", "qradar analyst workflow"], "app_ids": [], "min_version": (7, 4, 3), "compat_basis": "review",
     "min_text": "The UBI app version is installed through Extensions Management on QRadar 7.4.3 Fix Pack 1 or later; availability and support for the installed QRadar release must be confirmed on the IBM Security App Exchange",
     "impact": 2, "effort": 3, "value": 2,
     "benefit_business": "A faster analyst experience for offense triage and searching.",
     "benefit_technical": "Offense overview, visual query builder and event pages as an alternative analyst interface.",
     "prereq": ["Any stand-alone Analyst Workflow installation must be removed first", "Confirm availability and support for the running QRadar release"],
     "ref": "IBM QRadar documentation: QRadar Analyst Workflow; Installing the UBI app version"},
    {"id": "hub", "name": "IBM QRadar Hub", "type": "Application", "phase": 1, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["hub", "qradar hub", "ibm qradar hub", "qradar assistant"], "app_ids": [1053], "min_version": None, "compat_basis": "dependency",
     "min_text": "No QRadar minimum was retrieved from the reviewed documentation; confirm in the Extensions Management preview",
     "impact": 3, "effort": 4, "value": 3,
     "benefit_business": "Central, supported route to find, install and update apps and content.",
     "benefit_technical": "Manages the app and content inventory and surfaces extension recommendations and updates.",
     "prereq": ["Console connectivity to the IBM Security App Exchange, or an offline extension workflow"],
     "ref": "IBM QRadar documentation: IBM QRadar Hub app (QRadar Assistant)"},
    {"id": "dns_analyzer", "name": "DNS Analyzer", "type": "Application", "phase": 3, "relevance": "dns", "when_relevant": "Recommended", "when_weak": "Optional", "when_none": "Optional",
     "aliases": ["dns analyzer", "qradar dns analyzer"], "app_ids": [], "min_version": (7, 5, 0), "compat_basis": "version",
     "min_text": "QRadar 7.5.0 Update Package 3 or later for DNS Analyzer 2.0.0 and later",
     "impact": 3, "effort": 3, "value": 3,
     "benefit_business": "Visibility of DNS-based threats such as tunnelling, DGA domains and command-and-control lookups.",
     "benefit_technical": "Analyses DNS events (and QRadar Network Insights flows) and enriches them with X-Force Exchange data.",
     "prereq": ["DNS telemetry: BIND, Infoblox, Microsoft DNS, BlueCat or a supported proxy / gateway log source, and/or a QRadar Network Insights flow source",
                "4 GB of memory and 48 GB of storage from the application pool", "Outbound HTTPS (443) to X-Force Exchange", "dns_event_flag / dns_flow_flag indexes enabled"],
     "ref": "IBM QRadar documentation: DNS Analyzer app (requirements and supported log sources)"},
    {"id": "threat_monitoring", "name": "Threat Monitoring", "type": "Content extension", "phase": 2, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["threat monitoring", "security threat monitoring", "threat monitoring content"], "app_ids": [], "min_version": None, "compat_basis": "dependency",
     "min_text": "No QRadar minimum is stated; the extension requires the QRadar Threat Intelligence app and current DSMs",
     "impact": 4, "effort": 4, "value": 4, "needs_content_inventory": True,
     "deps": ["threat intelligence"],
     "benefit_business": "A broader out-of-the-box threat detection rule set with less custom rule engineering.",
     "benefit_technical": "Adds rules, building blocks and Pulse dashboards that focus on threat events; review and tune after install.",
     "prereq": ["QRadar Threat Intelligence app installed", "DSMs for the reporting log sources kept current through automatic updates", "Rule review and tuning after installation to limit false positives"],
     "ref": "IBM QRadar documentation: Threat Monitoring content extension"},
    {"id": "pulse", "name": "QRadar Pulse", "type": "Application", "phase": 1, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["pulse", "qradar pulse"], "app_ids": [1052], "min_version": None, "compat_basis": "dependency",
     "min_text": "No QRadar minimum was retrieved from the reviewed documentation; confirm in the Extensions Management preview",
     "impact": 3, "effort": 4, "value": 3,
     "benefit_business": "Executive and SOC dashboards without extra tooling.",
     "benefit_technical": "Hosts the dashboards shipped with many content extensions (for example Threat Monitoring).",
     "prereq": ["Application-pool memory for the app"],
     "ref": "IBM QRadar documentation: QRadar Pulse app"},
    {"id": "use_case_manager", "name": "Use Case Manager", "type": "Application", "phase": 1, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["use case manager", "qradar use case manager"], "app_ids": [], "min_version": (7, 5, 0), "compat_basis": "version",
     "min_text": "QRadar 7.5.0 or later (Use Case Manager 3.10.0 needs 7.5.0 Update Package 8 or later)",
     "impact": 4, "effort": 3, "value": 4,
     "benefit_business": "Measurable detection coverage against MITRE ATT&CK and a controlled rule-tuning process.",
     "benefit_technical": "Maps rules to log source types, QIDs and DSM events and highlights coverage gaps and rule performance.",
     "prereq": ["Authorized service token for the app", "Permissions for non-admin users via user roles", "QID records and DSM event mapping for the reporting log sources"],
     "ref": "IBM QRadar documentation: QRadar Use Case Manager app (supported versions and installation)"},
    {"id": "sigma_yara", "name": "Sigma / YARA rule content", "type": "Community / custom content", "phase": 2, "relevance": "always", "when_relevant": "Optional",
     "aliases": ["manager for yara and sigma rules", "yara and sigma rules", "sigma", "yara"], "app_ids": [], "min_version": (7, 5, 0), "compat_basis": "version",
     "min_text": "The IBM-documented rule manager app is supported on QRadar 7.4.3 patch 9 and 7.5.0 patch 5 and later (checked against the release only); third-party rule sets are not covered by IBM",
     "qualifiers": ["Community Content", "Requires Validation"], "impact": 2, "effort": 2, "value": 2,
     "benefit_business": "Faster use of public detection research.",
     "benefit_technical": "Imports Sigma rules as QRadar rules / AQL searches and applies YARA rules to payloads, events and flows.",
     "prereq": ["Verify the origin, licence and maintenance of every rule set", "Decide the import method and review owner", "Test in a non-production tenant or rule group first"],
     "ref": "IBM QRadar documentation: IBM Security QRadar Manager for YARA and Sigma Rules app (rule sets themselves are community content)"},
    {"id": "baseline", "name": "Baseline Maintenance content", "type": "Content extension", "phase": 2, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["baseline maintenance", "baseline maintenance content", "baseline maintenance content extension"], "app_ids": [], "min_version": None, "compat_basis": "dependency",
     "min_text": "Use the build that matches the QRadar release (the package list shows the v7.5.0 GA+ build)",
     "impact": 3, "effort": 4, "value": 3, "needs_content_inventory": True,
     "benefit_business": "Keeps the base rule set current without manual work.",
     "benefit_technical": "Maintains default building blocks, rules and reference data.",
     "prereq": ["Content inventory access in Extensions Management"],
     "ref": "IBM QRadar documentation: IBM QRadar Baseline Maintenance content extension"},
    {"id": "genai_content", "name": "Generative AI usage content", "type": "Content extension", "phase": 2, "relevance": "proxy", "when_relevant": "Optional", "when_none": "Not Applicable",
     "aliases": ["generative ai", "generative ai content"], "prefixes": ["generative ai"], "app_ids": [], "min_version": None, "compat_basis": "review",
     "min_text": "Availability for the installed QRadar release must be validated on the IBM Security App Exchange",
     "qualifiers": ["Availability Requires Validation"], "impact": 2, "effort": 4, "value": 2, "needs_content_inventory": True,
     "benefit_business": "Visibility of employee use of generative AI tools (data-leakage and policy monitoring).",
     "benefit_technical": "Dashboards on the Generative AI Tools Activity data aligned to hosts, users and IPs; relies on proxy custom properties and a reference map.",
     "prereq": ["Web proxy or gateway log sources (Blue Coat, Squid, Cisco IronPort, Microsoft ISA)", "Matching custom-property content extensions and Reference Data Management"],
     "ref": "IBM QRadar documentation: Generative AI content extension"},
    {"id": "custom_properties", "name": "Custom property content", "type": "Content extension", "phase": 2, "relevance": "need", "when_relevant": "Optional", "when_none": "Not Applicable",
     "aliases": ["custom properties"], "prefixes": ["custom properties"], "app_ids": [], "min_version": None, "compat_basis": "review",
     "min_text": "Depends on the specific extension; validate per package", "qualifiers": ["Availability Requires Validation"], "impact": 2, "effort": 3, "value": 2, "needs_content_inventory": True,
     "benefit_business": "Searchable fields that support specific detections and reports.",
     "benefit_technical": "Extracts additional fields from payloads for rules and searches.",
     "prereq": ["A concrete detection or search requirement for the extra field"],
     "ref": "IBM QRadar documentation: QRadar content extensions (custom properties)"},
    {"id": "nta", "name": "Network Traffic Analysis", "type": "Capability", "phase": 3, "relevance": "flow", "when_relevant": "Optional", "when_weak": "Optional", "when_none": "Not Applicable",
     "aliases": ["network threat analytics", "network traffic analysis", "nta"], "app_ids": [], "min_version": (7, 4, 2), "compat_basis": "version",
     "min_text": "QRadar 7.4.2 or later with Network Threat Analytics 1.1 or later (multitenancy needs 7.6.0 and NTA 2.0.0)",
     "impact": 3, "effort": 2, "value": 3,
     "benefit_business": "Detects suspicious network behaviour that is not visible in log data.",
     "benefit_technical": "Analyses flow records for anomalous network activity. It is a capability that depends on flow collection, not one universal app.",
     "prereq": ["At least one week of continuous flow data", "4 GB of free application memory (all apps together may use at most 10 percent of console memory)",
                "Network hierarchy defined and an authorized service token with admin permissions"],
     "ref": "IBM QRadar documentation: QRadar Network Threat Analytics app (minimum system requirements)"},
]

BY_ID = {c["id"]: c for c in CATALOG}

# free application-pool memory the product needs (MB), from the same IBM documentation; used for the dependency-readiness check
MEM_MB = {"ueba_ml": 3072, "investigation_assistant": 500, "dns_analyzer": 4096, "nta": 4096}

TROUBLESHOOT = {
    "investigation_assistant": [
        "Check application runtime dependencies: 500 MB of free application-pool memory and bidirectional internet access on port 443 from the App Host.",
        "Review the app configuration (Admin > Apps > Investigation Assistant settings) and the application logs on the App Host ('docker logs' for the app container) for the failing health check.",
        "If a recent upgrade was attempted (see the extension history), correct the cause shown in the upgrade error and retry the upgrade through Extensions Management with 'Replace existing items' selected.",
    ],
}
