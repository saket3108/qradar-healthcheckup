"""Recommendation rules for the QRadar application and content recommendation engine.

This module holds *selection and wording* rules only.  It deliberately contains **no official product names, types, publishers or URLs**: each
entry points at its IBM Application Exchange listing through ``catalog_id`` and the engine takes the identity and the compatibility statement from
:mod:`app.analysis.verified_catalog` (``verified_catalog.json``, refreshed with ``tools/refresh_verified_catalog.py``).  An entry without a
``catalog_id`` is an *unverified capability suggestion*: it is shown as such, never links to the Application Exchange and is never offered as installable.
``aliases`` are only used to recognise what is already installed (exact match through :func:`app.parsers.content_ext.normalise`, never substring), so
e.g. "Threat Intelligence" can never be mistaken for the Security Threat Monitoring content extension.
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
    {"id": "investigation_assistant", "catalog_ids": ["53ef188132188ec5682759efdcf23e9a"], "phase": 4, "relevance": "always", "when_relevant": "Optional",
     "aliases": ["investigation assistant", "ibm qradar investigation assistant"], "app_ids": [1057],
     "impact": 3, "effort": 3, "value": 3,
     "benefit_business": "Shorter investigation time per offense through guided, AI-assisted triage and analysis.",
     "benefit_technical": "Summarises offenses, maps observables to MITRE ATT&CK, and suggests investigation steps inside the QRadar console.",
     "prereq": ["500 MB of free memory in the application pool", "Bidirectional internet access on port 443 (review data egress with the security owner)"]},
    {"id": "threat_monitoring", "catalog_ids": ["IBMQRadar:IBMContentPackageInternalThreat"], "phase": 2, "relevance": "always", "when_relevant": "Optional",
     "aliases": ["ibm qradar security threat monitoring content extension", "ibm content package internal threat", "security threat monitoring"],
     "app_ids": [], "impact": 4, "effort": 4, "value": 4, "needs_content_inventory": True,
     "benefit_business": "Provides additional out-of-the-box detection content for suspicious activity if the organization needs broader monitoring of the supported threat scenarios.",
     "benefit_technical": "Provides additional detection rules, building blocks and a Pulse dashboard for identifying suspicious activity such as suspicious DNS queries, communication with hostile hosts and exploit activity.",
     "action": "Review the extension's supported QRadar versions and existing detection coverage before installing it; tune the rules after installation to limit false positives.",
     "prereq": ["Rule review and tuning after installation to limit false positives", "Pulse app (optional) to use the bundled Pulse dashboard"]},
    {"id": "use_case_manager", "catalog_ids": ["039fe57f1c7192be9355112c5f86f846", "511b125b505e515f4da5c553a7504b55"], "phase": 1, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["use case manager", "qradar use case manager", "ibm qradar use case manager"], "app_ids": [],
     "impact": 4, "effort": 3, "value": 4,
     "benefit_business": "Measurable detection coverage against MITRE ATT&CK framework and guided rule tuning to reduce alert fatigue.",
     "benefit_technical": "Maps rules to log source types, QIDs, and DSM events, highlighting coverage gaps, rule performance, and tuning opportunities.",
     "prereq": ["Authorized service token for the application", "Permissions for non-admin users via user roles", "QID records and DSM event mapping for reporting log sources"]},
    {"id": "pulse", "catalog_ids": ["93fa6bbdd6380f752c17fe1ecfb8257b", "f4a537a424977e155105d8aa9f5283c3"], "phase": 1, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["pulse", "qradar pulse", "ibm qradar pulse"], "app_ids": [1052],
     "impact": 3, "effort": 4, "value": 3,
     "benefit_business": "Executive and SOC dashboards with real-time geographic and metric visualisations without extra tooling.",
     "benefit_technical": "Hosts visual dashboards shipped with threat monitoring and compliance content extensions with granular AQL-driven widgets.",
     "prereq": ["Application-pool memory allocated for the app"]},
    {"id": "hub", "catalog_ids": ["b7959316396ed9ecd7f970167214ff65"], "phase": 1, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["hub", "qradar hub", "ibm qradar hub", "qradar assistant", "ibm qradar assistant"], "app_ids": [1053],
     "impact": 3, "effort": 4, "value": 3,
     "benefit_business": "Central, supported route to discover, install, and update apps and content extensions directly from IBM App Exchange.",
     "benefit_technical": "Manages app inventory and surfaces extension update notifications and compatibility alerts.",
     "prereq": ["Console connectivity to the IBM Security App Exchange, or an offline extension workflow"]},
    {"id": "ueba_ml", "catalog_ids": ["6f5cc6de1e5e2dad38bfa755c3f2b80b"], "phase": 3, "relevance": "user_activity", "when_relevant": "Recommended",
     "components": [
         {"label": "User Behavior Analytics (UBA)", "aliases": ["user entity analytics", "user entity behavior analytics", "ueba", "uba", "user behavior analytics", "ibm qradar user behavior analytics"], "app_ids": [1101]},
         {"label": "Machine Learning Analytics", "aliases": ["machine learning analytics", "ml analytics", "ml", "ibm qradar machine learning analytics"], "app_ids": [1102]}],
     "impact": 4, "effort": 2, "value": 4,
     "benefit_business": "Earlier detection of compromised credentials, privilege misuse, and insider threats using risk profiling.",
     "benefit_technical": "Adds user risk scores, peer-group baselines, and predictive machine learning models on top of existing authentication logs.",
     "prereq": ["UBA requires 1 GB and Machine Learning Analytics at least 2 GB (5 GB recommended) of free memory in the application pool",
                "User authentication log sources reporting into QRadar (AD, Okta, VPN, SSO)",
                "Sense DSM installed and UBA configured with a populated dashboard before Machine Learning is enabled"]},
    {"id": "analyst_workflow", "catalog_ids": ["ec3471adfdbb0b7bb3fbcf60f0ba5837"], "phase": 4, "relevance": "always", "when_relevant": "Compatibility Review Required",
     "aliases": ["analyst workflow", "qradar analyst workflow", "ibm qradar analyst workflow", "ibm security qradar analyst workflow"], "app_ids": [],
     "impact": 2, "effort": 3, "value": 2,
     "benefit_business": "Faster analyst experience for offense triage, searching, and incident investigation.",
     "benefit_technical": "Provides updated offense overview, visual query builder, and relationship graphs as an alternative analyst UI.",
     "prereq": ["Any stand-alone Analyst Workflow installation must be removed first", "Confirm availability and compatibility for the running QRadar release"]},
    {"id": "dns_analyzer", "catalog_ids": ["1f7cb5a4d9798f150fc199317fef22d0"], "phase": 3, "relevance": "dns", "when_relevant": "Recommended", "when_weak": "Optional", "when_none": "Optional",
     "aliases": ["dns analyzer", "qradar dns analyzer", "ibm qradar dns analyzer"], "app_ids": [],
     "impact": 3, "effort": 3, "value": 3,
     "benefit_business": "Detection of DNS-based attacks such as tunnelling, algorithmically generated domains (DGA), and C2 lookups.",
     "benefit_technical": "Analyzes DNS events and QRadar Network Insights flows and enriches domain lookups with X-Force Exchange threat data.",
     "prereq": ["DNS telemetry: BIND, Infoblox, Microsoft DNS, BlueCat, or supported proxy/gateway log sources, or QNI flow sources",
                "4 GB of memory and 48 GB of storage from the application pool", "Outbound HTTPS (443) access to X-Force Exchange", "dns_event_flag / dns_flow_flag indexes enabled"]},
    {"id": "baseline", "catalog_ids": ["c9a245e3b2cbc1455015e51f8903dbfc", "IBMQRadar:IBMContentPackageInternalBaseMaint"], "phase": 2, "relevance": "always", "when_relevant": "Recommended",
     "aliases": ["baseline maintenance", "baseline maintenance content", "baseline maintenance content extension", "ibm qradar baseline maintenance content extension"],
     "app_ids": [], "impact": 3, "effort": 4, "value": 3, "needs_content_inventory": True,
     "benefit_business": "Maintains default building blocks and baseline rule references without manual administrative effort.",
     "benefit_technical": "Updates default QRadar building blocks, standard rules, and reference data to keep detection definitions aligned with current threats.",
     "prereq": ["Content inventory access in Extensions Management"]},
    {"id": "sigma_yara", "catalog_ids": ["842b6080803f3be8a484398dd5bdf8a7", "ed6f1d2fbd20ceae15479e1d49ad32b0"], "phase": 2, "relevance": "always", "when_relevant": "Optional",
     "aliases": ["manager for yara and sigma rules", "yara and sigma rules", "sigma", "yara", "ibm security qradar manager for yara and sigma rules"],
     "app_ids": [], "qualifiers": ["Requires Validation"], "impact": 2, "effort": 2, "value": 2,
     "benefit_business": "Accelerates adoption of public threat research by importing community Sigma and YARA rules directly into QRadar.",
     "benefit_technical": "Converts Sigma rules into QRadar rules and AQL searches and applies YARA patterns across event and flow payloads.",
     "prereq": ["Verify origin, licensing, and update cadence of rule sets", "Establish rule review ownership", "Validate rules in a test group before production deployment"]},
    {"id": "genai_content", "catalog_ids": ["d48d4a6e7d926d2a1ea530aa4a41a22d"], "phase": 2, "relevance": "proxy", "when_relevant": "Optional", "when_none": "Not Applicable",
     "aliases": ["generative ai", "generative ai content", "ibm qradar generative ai content extension", "ibm security qradar generative ai content extension"], "prefixes": ["generative ai"], "app_ids": [],
     "impact": 2, "effort": 4, "value": 2, "needs_content_inventory": True,
     "benefit_business": "Monitors employee usage of public generative AI services to identify potential data-leakage and policy violations.",
     "benefit_technical": "Provides dashboards and detection rules for generative AI service interactions based on proxy URL custom properties.",
     "prereq": ["Web proxy or gateway log sources reporting URL telemetry", "Matching custom property content extensions and Reference Data Management"]},
    {"id": "custom_properties", "catalog_ids": ["73f46b27280d30a4b8ec4685da391b1c"], "phase": 2, "relevance": "need", "when_relevant": "Optional", "when_none": "Not Applicable",
     "aliases": ["custom properties dictionary", "ibm qradar custom properties dictionary", "custom properties", "custom property content"], "prefixes": ["custom properties"], "app_ids": [],
     "impact": 2, "effort": 3, "value": 2, "needs_content_inventory": True,
     "benefit_business": "Extracts specialized fields from log payloads to support compliance reporting and specific detection rules.",
     "benefit_technical": "Provides a dictionary of reusable custom property definitions that can be adapted to a log source or environment.",
     "prereq": ["Documented detection or reporting requirement for additional payload fields"]},
    {"id": "nta", "catalog_ids": ["744fd082be8feffe979618598cf8224f"], "phase": 3, "relevance": "flow", "when_relevant": "Optional", "when_weak": "Optional", "when_none": "Not Applicable",
     "aliases": ["network threat analytics", "network traffic analysis", "nta", "ibm qradar network threat analytics", "ibm security qradar network threat analytics"], "app_ids": [],
     "impact": 3, "effort": 2, "value": 3,
     "benefit_business": "Detects anomalous network communication and lateral movement that is not captured in log records.",
     "benefit_technical": "Analyzes NetFlow/IPFIX/QNI records for outlier network traffic patterns. It is an optional capability requiring active flow collection.",
     "prereq": ["Active flow collection with at least one week of baseline data", "4 GB of free application-pool memory",
                "Defined network hierarchy and an authorized service token"]},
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
