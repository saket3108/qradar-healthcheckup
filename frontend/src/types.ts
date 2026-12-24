export type Severity = "critical" | "high" | "medium" | "low" | "info";
export type Role = "administrator" | "consultant" | "manager" | "read_only";

export interface User { id: string; email: string; full_name: string | null; role: Role; is_active: boolean; last_login?: string | null; created_at?: string }

export interface StageInfo { name: string; label: string; order: number; status: "pending" | "running" | "done" | "failed" | "skipped" | string; progress: number; attempts: number; message?: string | null; warnings?: string[] | null; started_at?: string | null; finished_at?: string | null }
export interface CategoryScore { key: string; label: string; score: number | null; grade: string; findings: Record<"critical" | "high" | "medium" | "low", number>; weight: number; data_available: boolean; assessment_status?: "ASSESSED" | "PARTIAL" | "NOT_ASSESSED" }
export interface OverallScore { score: number; grade: string; risk_score: number; risk_level: string; maturity_level: string; maturity_index: number; severity_totals: Record<"critical" | "high" | "medium" | "low", number>; coverage?: { assessed: number; total: number; not_assessed: string[]; partial?: string[] } }
export interface Scores { categories: Record<string, CategoryScore>; overall: OverallScore; available?: Record<string, boolean> }

export interface Assessment {
  id: string; name: string; customer_name: string | null; consultant_name: string | null; source_filename: string; source_size: number
  status: "queued" | "processing" | "completed" | "partial" | "failed" | "unsupported"; progress: number; current_stage: string | null; error: string | null
  qradar_version: string | null; overall_score: number | null; created_at: string; updated_at: string
  summary?: { overall?: OverallScore; categories?: Record<string, CategoryScore> } | null
  stages?: StageInfo[]
}

export interface ArchiveDiagnostics {
  supported?: boolean; layout?: "standard" | "partial" | "unsupported"; message?: string | null; source_filename?: string; archive_type?: string
  detected_kind?: string; identifier?: string | null; total_members?: number; total_bytes?: number; security_events?: number
  root_folders?: { name: string; files: number }[]; top_level_files?: string[]; categories?: Record<string, number>; extensions?: Record<string, number>
  nested_archives?: string[]; indicators?: Record<string, string[]>; largest_files?: { path: string; size: number }[]; sample_files?: string[]; guidance?: string[]
}

export type ValidationStatus = "validated" | "unvalidated" | "unavailable"
export interface ValidatedField {
  key: string; label: string; value: string | number | null; display: string; source: string | null; record: string | null; confidence: number
  status: ValidationStatus; reason: string | null; detail: Record<string, unknown>
  /** Field-level evidence state: Validated / Conflicting Evidence / Not Available / Insufficient Evidence. */
  state?: EvidenceState
}
export type EvidenceState = "Validated" | "Conflicting Evidence" | "Not Available" | "Insufficient Evidence"
export interface IdentityEntry { value: string; source: string; section: string; record: string; collected: string | null }
export interface HostValidation {
  detected: number; console: number; app_hosts: number; managed: number | null; result: "PASS" | "WARN" | "FAIL"; reasons: string[]; corrections: string[]
  sources: { source: string; hosts: number; consoles: string[]; partial?: boolean }[]; confidence: number
  console_hostname: string | null; console_ip: string | null; console_id: string | null; excluded: string[]
}
export interface AuditRow { key: string; label: string; ok: boolean; display: string; confidence: number; source: string | null; reason: string | null }
export type VirtValidation = "Confirmed" | "Inferred" | "Insufficient Evidence" | "Conflicting Evidence"
export interface VirtEvidence { method: string; source: string | null; record: string; indicates: string }
export interface HostVirtualization {
  hostname: string | null; ip: string | null; role: string | null; host_id: string | number | null; platform: string; hypervisor: string; validation: VirtValidation
  reason: string | null; note: string | null; conflicts: string[]; source: string | null; method: string | null; record: string | null; evidence: VirtEvidence[]
  virtualization_technology?: string | null; hardware_class?: string | null; cpu_topology?: CpuTopology | null; hw_sources?: Record<string, HwSource>
  /** Per-host install type / appliance type / HA identity read from that host's own log_qradar_info. */
  identity?: Record<string, IdentityEntry>; identity_conflicts?: Record<string, IdentityEntry[]>
}
export interface CpuTopology { cpus?: number; model?: string; sockets?: number; cores_per_socket?: number; threads_per_core?: number }
export interface HwSource { source: string; section: string; record: string }
export interface Virtualization {
  hosts: HostVirtualization[]; unassigned: string[]
  summary: { platform: string; hypervisor: string; validation: VirtValidation; hosts_total: number; hosts_determined: number; mixed: boolean; distinct: string[]
    source: string | null; record: string | null; reason: string | null; conflicts: string[] }
}
export interface OverviewValidation { fields: Record<string, ValidatedField>; hosts: HostValidation; audit: AuditRow[]; all_validated: boolean; rule: string; virtualization?: Virtualization }
export interface Environment {
  version: string | null; fix_pack: string | null; build: string | null; os?: string | null; deployment_type: string | null; install_type: string | null; platform: string | null; hypervisor?: string | null; virtualization_technology?: string | null; hardware_class?: string | null
  hosts: number | null; console: string | null; console_count?: number | null; managed_hosts?: number | null; app_hosts?: number | null; detected_hosts?: number | null
  source_files?: number; supported_line?: boolean
  version_source?: string | null; version_consistent?: boolean | null; version_candidates?: { version: string; source: string; host: string | null }[]
  validation?: OverviewValidation
}

export interface TopoNode {
  id: string; hostname: string; ip: string | null; role: string; status_raw: string | null; version: string | null; components: string[]
  ha_role: string | null; ha_peer: string | null; ha_status: string | null; eps: number | null; fpm: number | null; token: boolean | null
  cpu_cores: number | null; memory_bytes: number | null; disk_bytes: number | null; last_seen: string | null; perf_key?: string | null; os: string | null
  virtualization?: { platform: string; hypervisor: string; validation: VirtValidation; virtualization_technology?: string | null; hardware_class?: string | null } | null
  notifications: number; status: "healthy" | "warning" | "critical" | "unknown" | string; health: number
  role_confidence?: number; role_sources?: string[]; conflicts?: string[]; capabilities?: string[]
  evidence?: { source: string; role: string | null; weight: number; detail: string }[]
  parent?: string | null; parents?: string[]; children?: string[]; upstream?: string[]; downstream?: string[]; level?: number | null; linked?: boolean
}
export interface TopoEdge {
  source: string; target: string; kind: "hierarchy" | "ha" | string; label?: string | null; count?: number; id?: string
  relationship?: string; relationships?: string[]; evidence_source?: string; evidence?: string[]; confidence?: number; confidence_pct?: number; ok?: boolean
}
export interface HierarchyDiagnostic {
  id: string; host_id?: string | null; managed_host_id: string; hostname: string | null; ip: string | null; role: string; level: number | null; state: "root" | "linked" | "unlinked"
  parent: string | null; parent_id: string | null; children: (string | null)[]; children_ids: string[]; upstream: (string | null)[]; downstream: (string | null)[]
  source: string; confidence: number; deployment_references: string[]; internal_routing: string[]
}
export interface RelationshipCheck {
  id: string; parent: string | null; child: string | null; parent_role: string | null; child_role: string; status: "valid" | "invalid" | "unlinked"
  rule: string; detail: string; evidence: string | null; confidence: number
}
export interface IntegrityCheck { id: string; name: string; status: "PASS" | "WARNING" | "CRITICAL"; detail: string }
export interface Hierarchy {
  levels: Record<string, number>; roots: string[]; unlinked: string[]; diagnostics: HierarchyDiagnostic[]; relationship_checks: RelationshipCheck[]
  rejected: { source: string; target: string; reason?: string }[]; internal_connections: number
  unresolved_connections: { type: string; source_component: string; target_component: string; reason: string }[]
  integrity: { status: "PASS" | "WARNING" | "CRITICAL"; passed: boolean; checks: IntegrityCheck[] }
}
export interface RoleValidationRow { id: string; hostname: string; ip: string | null; role: string; confidence: number; detection_source: string; evidence: string[]; conflicts: string[] }
export interface UnknownHost { id: string; hostname: string; reason: string; searched: string[]; missing: string[] }
export interface ExcludedHost { id: string; hostname: string | null; ip: string | null; status: string | null; reason: string; sources: string[] }
export interface HaHost { id: string; hostname: string; role: string }
export interface HaAssessment {
  status: "configured" | "partial" | "not_configured" | "unknown"; status_label: string; pairs: number
  protected_hosts: HaHost[]; unprotected_hosts: HaHost[]; protected_text: string
  risk: "Low" | "Medium" | "High" | "Not Determined"; risk_label: string; headline: string; summary: string[]; recommendation: string; check_status: "PASS" | "WARNING" | "CRITICAL"
}
export interface HaEvidence { source: string; checked: string; result: string; configured: boolean }
export interface Topology {
  nodes: TopoNode[]; edges: TopoEdge[]; hierarchy?: Hierarchy
  ha: { pairs: { primary: string; secondary: string; status: string | null; sync?: string | null; failover_ready?: boolean }[]; protected_hosts: string[]; unprotected: { id: string; hostname: string; role: string }[]; configured: boolean
    evidence?: HaEvidence[]; conclusion?: "configured" | "not_configured" | "unknown" }
  role_counts: Record<string, number>
  role_validation?: RoleValidationRow[]; unknown?: UnknownHost[]; excluded?: ExcludedHost[]
  version?: { value: string | null; source: string | null; consistent: boolean | null; candidates: { version: string; source: string; host: string | null }[] }
}
/** Normalized, evidence-backed deployment graph served by GET /deployment/topology (built only from deployment.xml and the HA engine). */
export type RelKey = "management" | "event_forwarding" | "flow_processing" | "data_node_attachment" | "component_association" | "ha_pairing"
export type HostState = "active" | "historical" | "unresolved"
export type IssueCategory = "confirmed_problem" | "unresolved" | "insufficient_data" | "valid_independent"
export interface TgHa { configured: boolean; mode: "host_pair" | "appliance_pair"; partner: string | null; role?: "primary" | "secondary"; status?: string | null; sync?: string | null; vip?: string | null
  failover_readiness?: string | null; basis: string[]; primary_appliance?: { id: string; hostname: string | null; ip: string | null; status?: string | null } | null; secondary_appliance?: { id: string; hostname: string | null; ip: string | null; status?: string | null } | null }
export interface TgNode {
  id: string; hostname: string; ip: string | null; type: string; role: string; status: HostState; status_reason: string | null; status_raw: string | null; version: string | null; host_id: string | null
  components: string[]; appliance_ips: string[]; declared_in_deployment_xml: boolean; role_confidence: number | null; role_sources: string[]; ha: TgHa | null
  unresolved_refs: { kind: string | null; reason: string | null; other_component: string | null }[]; level: number | null; unlinked: boolean; upstream: string[]; downstream: string[]
  unavailable_parents: string[]; issues: string[]
}
export interface TgEvidence { element: string; text: string; type?: string | null; name?: string | null; port?: string | null }
export interface TgEdge {
  id: string; source: string; target: string; relationship: RelKey; relationship_label: string; kinds: string[]; flows: "target_to_source" | "both" | "none"; structural: boolean
  evidence: TgEvidence[]; evidence_total: number; validation: { status: "validated" | "unresolved" | "review"; detail: string }
}
export interface TgIssue { id: string; category: IssueCategory; code: string; title: string; detail: string; hosts: string[]; count: number }
export interface TopologyGraph {
  nodes: TgNode[]; edges: TgEdge[]
  validation: { issues: TgIssue[]; counts: Record<IssueCategory, number>; status: "OK" | "REVIEW" | "PROBLEM" }
  relationship_report?: { edge: string; source: string; target: string; source_host: string | null; target_host: string | null; relationship: string; xml_element: string | null; xml_attribute: string; xml_reference: string; evidence: string | null; status: string }[]
  summary: { total_hosts: number; total_components?: number; validated_relationships?: number; unresolved_references?: number; ha_pairs?: number; active_hosts: number; unresolved_hosts: number; historical_hosts: number; unlinked_hosts: number; edges: number; unresolved_relationships: number
    ha: { configured: boolean; pairs: number; protected_hosts: number; conclusion?: string | null }
    deployment_configuration: { file: string | null; valid_xml: boolean | null; version: string | null; hosts: number; components: number; connections: number; tunnels: number } }
  relationship_types: { key: RelKey; label: string; count: number; structural: number }[]
  sources: { deployment_xml: string | null; candidates: { file: string; hosts: number }[]; notes: string[] }
}
export type ArchItem =
  | { t: "rect"; x: number; y: number; w: number; h: number; fill: string; stroke: string; sw: number; rx: number; ref?: { host?: string; group?: string }; tip?: string; g?: string }
  | { t: "text"; x: number; y: number; s: string; size: number; fill: string; bold: boolean; anchor: "start" | "middle" | "end"; g?: string }
  | { t: "circle"; cx: number; cy: number; r: number; fill: string; g?: string }
  | { t: "path"; pts: [number, number][]; stroke: string; sw: number; edge?: string; dash?: string; g?: string }
  | { t: "poly"; pts: [number, number][]; fill: string; edge?: string; g?: string }
export interface ArchGroup { key: string; role: string; title: string; count: number; collapsed: boolean; unlinked: boolean; x: number; y: number; w: number; h: number; toggle: boolean; members?: string[] }
export interface ArchHostRel { parent: string; child: string; id?: string | null; relationships?: string[]; evidence?: string[]; evidence_total?: number; status?: string | null }
export interface ArchEdge {
  id?: string; source: string; target: string; count: number; relationships: string[]; hosts: ArchHostRel[]; points: [number, number][]
  kind?: string; label?: string; aggregated?: boolean; source_kind?: "host" | "group"; target_kind?: "host" | "group"; approx?: boolean
}
export interface ArchScene {
  width: number; height: number; items: ArchItem[]; groups: ArchGroup[]; cards: { id: string; hostname: string | null; x: number; y: number; w: number; h: number; group: string }[]
  edges: ArchEdge[]; ha_links?: { id: string; source: string; target: string; hosts: { a: string; b: string; status?: string | null }[]; points: [number, number][] }[]
  relationships?: { hosts: number; host_level: number; connectors: number; inside_collapsed_groups: number; ha_pairs: number; merged_into_counts: number }
  summary: { counts: Record<string, number>; lines: string[] }; font: string
}
export interface DeploymentCheck { id: string; name: string; status: "PASS" | "WARNING" | "CRITICAL"; detail: string; recommendation: string }

export type LsSeverity = "critical" | "high" | "medium" | "low" | "healthy"
export interface LogSourceRow {
  id: string; name: string; identifier: string | null; sending_ip: string | null; target_host: string | null; type: string; type_name: string | null; category: string | null
  protocol: string; protocol_group: string; protocol_id: string | null; protocol_method: string; protocol_table: string | null; protocol_source_file: string | null; protocol_confidence: number
  status: string; enabled: boolean | null; eps: number; peak_eps: number | null; last_event: string | null; host: string | null
  severity: LsSeverity; health: "healthy" | "warning" | "critical"; flags: string[]; issue: string; impact: string; recommendation: string; internal: boolean; wincollect: boolean; autodiscovered: boolean | null
  coalescing_enabled?: boolean | null; coalescing_status?: CoalescingStatus; coalescing_risk?: string
}
export type CoalescingStatus = "Enabled" | "Disabled" | "Not Available"
export interface CoalescingRisk { id: string | null; name: string; type: string | null; protocol: string | null; eps: number; coalescing_enabled: boolean | null; coalescing_status: CoalescingStatus; risk: string; severity: string; recommendation: string }
export interface CoalescingSummary {
  available: boolean; source: string; total: number; enabled: number; disabled: number; not_available: number; assessed: number; disabled_active: number
  high_eps_disabled: number; medium_eps_disabled: number; low_eps_disabled: number; high_eps_threshold: number; low_eps_threshold: number
  severity: string; store_pct: number | null; storage_pressure: boolean; disabled_eps_share_pct: number; top_risk: CoalescingRisk[]; ai_findings: string[]
  storage_correlation: string | null; retention_correlation: string | null; storage_optimization_score: number | null; recommendations: string[]; executive_summary: string | null
}
export interface LsGroup { key: string; kind: string; protocol: string; count: number; severity: LsSeverity; title: string; action: string; recommendation: string; pct: number; sources: string[] }
export interface LogSourceSummary {
  total: number; enabled: number; disabled: number; error: number; unknown: number; total_eps: number; average_eps: number
  healthy?: number; warning?: number; critical?: number
  by_severity?: Record<LsSeverity, number>
  counts?: { healthy: number; warning: number; critical: number; disabled: number; no_events: number; parsing_error: number; unknown_status: number; high_eps: number; status_error: number; unknown_protocol: number }
  health_score?: { score: number | null; label: string; basis: string; critical_pct?: number; warning_pct?: number }
  top_eps: { name: string; type: string; eps: number; protocol: string }[]
  protocols: { name: string; count: number; eps: number; critical?: number; warning?: number }[]; types: { name: string; count: number; eps: number }[]
  protocol_catalog?: { protocol: string; family: string; count: number; source_table: string | null; source_file: string | null; confidence: number; protocol_id: string | null; method: string }[]
  unknown_protocols?: { count: number; reasons: { reason: string; count: number }[] }
  problematic: { id: string; name: string; type: string; protocol: string; status: string; eps: number; last_event: string | null; reasons: string[]; severity: Severity; impact?: string; recommendation?: string; flags?: string[] }[]
  groups?: LsGroup[]; sources?: LogSourceRow[]; sources_truncated?: boolean; coalescing?: CoalescingSummary
  silent_count: number; unparsed_types: number
}
export interface WcAgent { id: string; name: string; ip: string | null; version: string | null; managed?: boolean; mode: string; status: string; destination?: string | null; last_checkin: string | null; os?: string | null; config_error?: string | null; reason?: string | null; log_sources?: number | null; hostname?: string | null; status_label?: string; mode_label?: string; health?: string; linked_log_sources?: { id: string; name: string; status: string }[] }
export interface WcLogSource { id: string; name: string; role: string; role_label: string; protocol: string | null; dsm: string | null; status: string | null; enabled: boolean | null; last_event: string | null; eps: number | null; collector: string | null; issue: string | null }
export interface WinCollectSummary {
  total: number; managed: number; standalone: number; unmanaged: number; disconnected: number; error: number; outdated: number; connected: number; latest_seen: string | null
  versions: { version: string; count: number }[]; old_versions: WcAgent[]; communication_problems: WcAgent[]; config_issues: WcAgent[]; deployment_problems: WcAgent[]; agents: WcAgent[]
  wincollect_log_sources?: number; wincollect_agents?: number; unknown?: number; coverage?: "assessed" | "partial" | "not_assessed"; coverage_label?: string; coverage_reason?: string | null; log_sources?: WcLogSource[]
}
export interface AppIssue { code: string; observation: string; severity: Severity }
export interface AppItem {
  id: string; name: string; app_id?: string | null; instance_id?: string | null; version: string | null; version_source?: string | null; latest_version?: string | null
  host: string | null; host_ip?: string | null; host_source?: string | null; status: string; status_raw?: string | null; task_status?: string | null
  memory: string | null; memory_mb: number | null; memory_source?: string | null; memory_pct?: number | null; installed_on?: string | null; installed_by?: string | null
  last_error: string | null; issues: AppIssue[]; observation: string; impact: string; recommendation: string[]; priority: string; best_practice: string; health: string; comment?: string
}
export interface AppHostDist { host: string; role?: string | null; count: number; memory_mb?: number; running?: number; unhealthy?: number }
export interface AppSummary {
  items: AppItem[]; total: number; running: number; stopped: number; degraded: number; error: number; unknown: number; high_risk?: number
  by_host: Record<string, number>; by_role?: Record<string, number>; host_distribution?: AppHostDist[]; with_issues: number; restart_loops?: number; outdated?: number
  ai_summary?: string; assessment?: string[]; health_score?: { score: number; label: string }; healthy?: number; warning?: number; critical?: number
  memory?: { total_mb: number | null; average_mb: number | null; with_memory: number; largest: { name: string; memory_mb: number } | null; source: string }
  reco?: AppReco | null
}
export type AppRecoStatus = "Already Installed" | "Installed - Needs Attention" | "Recommended" | "Optional" | "Not Applicable" | "Compatibility Review Required" | "Installation Status Unknown"
export interface AppRecoItem {
  id: string; name: string; official_name?: string | null; publisher?: string | null; app_exchange_url?: string | null; type: string; purpose?: string; catalog_revision?: string;
  catalog_id?: string | null; verification_status?: "VERIFIED" | "UNVERIFIED"; listing_title?: string | null; listing_version?: string | null; available_version?: string | null
  supported_qradar?: string | null; catalog_source?: string; last_verified?: string | null; technical_details?: string[]
  status: AppRecoStatus; category: "fix_existing" | "recommended_apps" | "recommended_content" | "unverified" | "installed" | "not_applicable" | "unknown"
  priority: string; score?: number; phase: number; phase_name: string; qualifiers: string[]; observation: string; current_status: string; why: string; recommendation: string[]
  prerequisites?: string[]; evidence: string[]; ibm_reference: string; business_benefit: string; technical_benefit: string; installed_version: string | null
  compatibility: { state: string; text: string }; dependencies: { name: string; state: string }[]; detected: { label: string; state: string; version: string | null; source: string | null }[]
  history: { version: string; status: string; uninstalled_on?: string | null }[]
}
export interface AppRecoPlan { phase: number; name: string; items: { name: string; action: string; status: string }[]; note: string }
export interface AppReco {
  available: boolean; qradar_version: string
  summary: { already_installed: number; needs_attention: number; recommended: number; optional: number; compatibility_review: number; not_applicable: number; unknown: number; total: number }
  items: AppRecoItem[]; plan: AppRecoPlan[]; privacy: string; method: string
  content_inventory: { available: boolean; status: string; installed_count: number; removed_count: number
    installed: { name: string; version: string | null; status: string; installed_on: string | null; authored_by: string | null }[]; failed: { name: string; version: string; status: string; on: string | null }[] }
}

export interface LicMetric {
  name: string; unit: string; licensed: number | null; current: number | null; average: number | null; peak: number | null; consumption_pct: number | null; peak_pct: number | null
  trend: { slope_per_day: number; growth_pct_per_month: number; direction: string } | null; forecast: { months: number; value: number; pct: number | null }[]
  risk: string; series: { ts: string; value: number; peak?: number }[]; days_to_limit: number | null
  allocated?: number | null; unallocated?: number | null; reconciliation?: LicReconciliation
  /** The denominator of every utilisation figure: the validated licence-pool allocation (null when none exists - never the entitlement). */
  capacity?: number | null; capacity_basis?: string | null; deployed_capacity?: number | null; entitlement_status?: LicReconciliation["status"]
  usage?: { status: "validated" | "not_available" | "invalid" | "exceeds_licence" | "unvalidated"; reason: string | null; meter: boolean; source: string | null; basis: string | null; scope: string | null
    text: string | null; peak_text: string | null; current_text: string | null }
}
export interface LicReconciliation { licensed: number | null; allocated: number | null; unallocated: number | null; lower_bound: number | null; status: "consistent" | "unconfirmed" | "conflict" | "not_validated"; note: string | null }
export interface LicCalculation {
  records_read: number; records_counted: number; records_excluded: number; rule: string; removed_serverhost_note?: string | null
  excluded: { id: string; identity: string | null; host: string | null; reason: string; eps: number; fpm: number }[]
  excluded_summary: { expired_or_undeployed_or_removed: number; app_host_licences_not_in_pool?: number; add_on_licences_without_eps_fpm: number; history_rows_not_counted: number }
  app_host_records?: { records: number; eps: number; fpm: number; ids: string[] }
  deployed_capacity?: { eps: number | null; fpm: number | null; records: number }
  console_licences: number; non_console_licences: number; role_unknown_licences: number; managed_hosts_with_multiple_licences: number; temporary_counted: number
  on_removed_serverhost: { records: number; eps: number; fpm: number }
  template_value_records: { records: number; eps: number; fpm: number; lower_bound_eps: number | null; lower_bound_fpm: number | null }
  eps: LicReconciliation; fpm: LicReconciliation
}
export interface LicenseRecord {
  id: string; source: string; hostname: string | null; host_status: string | null; identity: string | null; category: string | null; kind: string
  console_event_limit: number | null; non_console_event_limit: number | null; event_limit?: number | null; event_limit_basis?: string; is_console?: boolean | null; flow_limit: number | null; expiration: string | null; perpetual: boolean
  status: "Deployed" | "Pending" | "Expired" | "Disabled" | "Unknown" | string; current: boolean; notes: string[]; file?: string; corroborated?: boolean
  is_app_host?: boolean; pool_contribution?: { counted: boolean; reason: string | null }; managed_host_id?: string | null; serverhost_id?: string | null
}
export interface LicEvidence {
  metric: string; component: string; source_file: string | null; source_table: string; record_id: string | null; host: string | null
  extracted: string; normalised: number | null; method: string; status: string
}
export interface LicDiscovery {
  files_scanned: number; files_with_references: number; terms_searched: string[]; term_totals: Record<string, number>; selected_method: string | null; parser_confidence: number
  references: { file: string; category: string | null; terms: Record<string, number>; hits: number; sample: string | null }[]
  methods: { method: string; records: number; usable: number; confidence: number; detail: string }[]
  values_found: { name: string; value: number; licence: string | null; host: string | null; file?: string | null; source: string; status: string | null }[]
  tables: Record<string, number>; skipped: { file: string; reason: string }[]
}
export interface AppFramework {
  licensed: number | null; app_hosts?: number; installed_apps?: number; running_apps?: number; allocated_memory_mb?: number | null; total_memory_mb?: number | null
  available_memory_mb?: number | null; default_app_memory_mb?: number | null
  hosts?: { id: string; hostname: string; licensed: boolean; licence: string | null; status: string; cpu_cores: number | null; memory_mb: number | null }[]
}
/** One current managed host's own licensing (backend app/analysis/licensing_hosts.py): never a deployment total, never another host's figures. */
export interface LicHostUsage { current: number | null; average?: number | null; peak: number | null; current_pct: number | null; average_pct?: number | null; peak_pct: number | null }
export interface LicHost {
  host_id: string; hostname: string | null; ip: string | null; role: string | null; role_label: string; serverhost_ids: string[]
  allocation: { eps: number | null; fpm: number | null; status: "validated" | "not_available"; source: string | null; pool_record_ids: (string | null)[]; calculated_at: string | null }
  entitlement: { eps: number | null; fpm: number | null; records: (string | null)[]; expiry: string | null; perpetual: boolean; types: string[]; status: string | null }
  usage: { eps: LicHostUsage; fpm: LicHostUsage; basis: string }
  eps: LicMetric; fpm: LicMetric
  eps_history: { available: boolean; reason?: string; stage?: string; current?: number | null; average?: number | null; peak?: number | null; threshold?: number | null; average_pct?: number | null; peak_pct?: number | null; current_pct?: number | null; scenario?: string | null; samples?: number | null; span_text?: string | null; latest_at?: string | null; peak_at?: string | null; peak_burst?: number | null; max_reported?: number | null; coverage?: EpsCoverageLabel | null; coverage_text?: string | null; period?: string | null; exceedance_seconds?: number | null }
  risk: string; coverage: { licence_data: string; allocation: string; eps_history: string }; notes: string[]
  license_status: string | null; license_type: string | null; expiry: string | null; perpetual: boolean
}
export interface LicHosts {
  hosts: LicHost[]; default: string | null
  skipped: { host_id: string; hostname: string | null; allocated_eps: number | null; allocated_fpm: number | null; reason: string }[]
  excluded_hosts: { host_id: string; hostname: string | null; reason: string | null }[]; unresolved_hosts: { host_id: string; hostname: string | null; reason: string | null }[]
  deployment: { hosts: number; hosts_with_allocation: number; allocated_eps: number | null; allocated_fpm: number | null; worst_risk: string; label: string }; policy: string
}
export interface Licensing {
  hosts?: LicHosts
  eps: LicMetric; fpm: LicMetric; app_framework: AppFramework; expiry: string | null; expiry_days: number | null; license_type: string | null; utilisation_risk: string; has_data: boolean; licensed_validated?: boolean; entitlement_confirmed?: boolean; usage_validated?: boolean
  expiration_label?: string | null; perpetual?: boolean; license_status?: string | null; capacity_basis?: string | null; calculation?: LicCalculation; licenses?: LicenseRecord[]; discovery?: LicDiscovery
  evidence?: LicEvidence[]
  /** The single normalised licensing figures: allocation comes only from license_pool_allocation rows. */
  allocation?: { allocated_eps: number | null; allocated_fpm: number | null; total_entitlement_eps: number | null; total_entitlement_fpm: number | null; allocation_source: string | null; allocation_status: "validated" | "not_available"; per_host: { hostname: string | null; allocated_eps: number | null; allocated_fpm: number | null }[] }
  analysis_revision?: number
  pool_totals?: { allocated_eps: number | null; allocated_fpm: number | null; average_eps: number | null; average_fpm: number | null; peak_eps: number | null; peak_fpm: number | null; calculated_at: string | null }
  assumptions?: string[]; as_of?: string | null
}
export interface AutoUpdate { current_version: string | null; latest_version: string | null; pending_updates: number; repo_reachable: boolean; last_run: string | null; last_status: string | null; history: { ts: string; type: string; status: string; version: string; message: string }[]; errors: unknown[] }

/** Data Retention Overview (backend app/analysis/retention.py). Configured and observed retention are always separate. */
export type RetentionStatus = "ok" | "warning" | "critical" | "unknown"
export interface KeyValue { label: string; value: string }
export interface RetentionCard {
  key: "event" | "flow" | "backup" | "offense"; title: string
  configured_days: number | null; configured_text: string; configured_source: string | null
  observed: { available: boolean; text: string; days: number | null; details: KeyValue[]; missing: string | null }
  storage: KeyValue[]; policy: KeyValue[]; summary?: string | null; status: RetentionStatus; status_label: string; findings: string[]; warnings: string[]; missing: string[]
}
export interface Retention { cards: RetentionCard[]; available: boolean; note: string }

/** Offense Overview (backend app/analysis/offenses.py). Counts are never estimated: they come from the consultant or stay null. */
export type OffenseLevel = "ok" | "warning" | "high" | "critical" | "unknown"
export interface OffensePanel { key: "active" | "total"; title: string; count: number | null; limit: number; utilization_pct: number | null; remaining: number | null; status: OffenseLevel; status_label: string; notes: string[]; lower_bound?: number; lower_bound_pct?: number; upper_remaining?: number }
export interface OffenseCounts { total: number | null; active: number | null; inactive: number | null; dormant: number | null }
export interface Offenses {
  available: boolean; stats: OffenseCounts; thresholds: { active: OffensePanel; total: OffensePanel }
  /** "database" = PostgreSQL offense table snapshot of the bundle (current inventory); "consultant" = entered by a user;
   *  "magistrate_log" = active / dormant offenses observed in the Console Magistrate log (var/log/qradar.log, historical). */
  counts_source: { type: "database" | "consultant" | "magistrate_log"; table?: string; snapshot_date?: string | null; nested_only?: boolean; unknown_codes?: { code: string; count: number }[]; max_offense_id?: number | null; entered_by?: string | null; entered_at?: string | null; note?: string | null
    file?: string | null; sampled_at?: string | null; first_seen?: string | null; samples?: number | null; peak_active?: number | null; peak_dormant?: number | null } | null
  /** "Source: PostgreSQL offense table" | "Source: Magistrate log observations" | "Source: Consultant-entered counts" | "Offense Inventory: Not Available" */
  source_label?: string
  /** Magistrate log samples - historical trend, never the inventory. */
  historical?: { first_seen?: string | null; last_seen?: string | null; samples?: number | null; active?: number | null; dormant?: number | null; peak_active?: number | null; peak_dormant?: number | null; max_offense_id?: number | null; files: string[]; note: string } | null
  activity?: { made_dormant: number; set_inactive: number } | null
  purge?: { runs: number; purged: number; retention_seconds: number; last_run: string } | null
  reconciliation: { checked: boolean; ok: boolean | null; difference: number | null }; warnings: string[]
  limit_notifications: { metric: string; occurrences: number; last_seen: string | null }[]
  recommendations: { level: string; title: string; text: string }[]; lifecycle: string[]; limits_note: string; missing: string[]
}

export interface Overview { environment: Environment; topology: Topology; logsources: LogSourceSummary; wincollect: WinCollectSummary; applications: AppSummary; licensing: Licensing; autoupdate: AutoUpdate; scores: Scores; sizing?: Sizing; hosts?: Hosts; retention?: Retention | null; offenses?: Offenses | null }

export interface Notification {
  id: string; severity: string; severity_raw?: string | null; timestamp: string | null; status: string; message: string; host: string | null; effective_severity: Severity; priority: string; title: string; domain: string; category: string
  kb_code: string | null; matched: boolean; technical_explanation: string; root_cause: string; business_impact: string; impact: string; risk: string; recommendation: string[]; best_practice: string; comment: string; count: number
  /** Deduplication (grouped by impacted object, see backend app/analysis/dedupe.py) */
  dedupe_key?: string; dedupe_kind?: string; occurrence_count?: number; first_seen?: string | null; last_seen?: string | null; is_grouped?: boolean; parent_notification_id?: string | null
  group_id?: string; affected?: Record<string, string>; affected_object?: string; hosts?: string[]; member_count?: number
  members?: { id: string; timestamp: string | null; status: string | null; host: string | null; message: string }[]
  validation?: { basis: string; host_source: string; validated_against_bundle: boolean; unresolved: string[]; log_corroborated: boolean; log_occurrences: number }
  /** Evidence-driven storage assessment (backend app/analysis/storage_reco.py); absent for notifications not assessed against an affected object. */
  observation?: string; impact_level?: string; confidence?: number; evidence?: string[]
  observed?: { host?: string; filesystem?: string; usage_pct?: number; device?: string; fstype?: string; size?: string; used?: string; available?: string; as_of?: string }
  reco_details?: { text: string; confidence: number; reason: string }[]
  rejected_recommendations?: { text: string; reason: string }[]
  classification?: { profile: string; tier: number; tier_label: string; role: string; expected_when_full: boolean; read_only: boolean; temporary: boolean; ibm_ignores: boolean; can_impact_qradar: boolean }[]
}
export type NotificationView = "grouped" | "unique" | "repeated" | "all"
export interface NotificationsResp {
  items: Notification[]; total: number; open: number; by_severity: Record<string, number>; by_domain: Record<string, number>; unmapped: number
  /** Counters are always computed on unique (deduplicated) notifications. */
  raw_total?: number; hidden_duplicates?: number; repeated_groups?: number; unique_only?: number; occurrence_total?: number; view?: NotificationView; shown?: number
}

export interface Finding {
  id: string; code: string; category: string; source: string; severity: Severity; priority: string; title: string; observation: string; description: string; root_cause: string
  impact: string; business_impact: string; risk: string; recommendation: string[]; best_practice: string; hosts: string[]; evidence: Record<string, unknown>; status: string; comment: string
}
export interface TopRecommendation { code: string; title: string; category: string; severity: Severity; priority: string; count: number; recommendation: string[]; best_practice: string; impact: string; business_impact: string; observations: string[] }
export interface ExecSummary { headline: string; paragraphs: string[]; highlights: string[]; critical_findings?: string[] }
export interface HealthResp { scores: Scores; summary: ExecSummary; top_recommendations: TopRecommendation[] }

export type Num = number | null
export interface DiskPoint { ts: string; read_kBps: Num; write_kBps: Num; r_iops: Num; w_iops: Num; tps: Num; await: Num; r_await: Num; w_await: Num; avgrq: Num; avgqu: Num; svctm: Num; util: Num; queue?: Num }
export interface DiskStat {
  tps_avg: Num; r_iops_avg: Num; w_iops_avg: Num; read_kBps_avg: Num; write_kBps_avg: Num; read_kBps_max: Num; write_kBps_max: Num
  avgrq_sz: Num; avgqu_sz: Num; await_avg: Num; await_max: Num; await_p95: Num; r_await_avg: Num; w_await_avg: Num; svctm_avg: Num; util_avg: Num; util_max: Num; util_p95: Num
  count: number; source: string; series: DiskPoint[]
}
export interface NetPoint { ts: string; rx_kBps: Num; tx_kBps: Num; rx_pps: Num; tx_pps: Num; rx_err: Num; tx_err: Num; rx_drop: Num; tx_drop: Num }
export interface IfaceStat {
  rx_kBps_avg: Num; rx_kBps_max: Num; tx_kBps_avg: Num; tx_kBps_max: Num; rx_pps_avg: Num; tx_pps_avg: Num
  rx_err_max: Num; tx_err_max: Num; rx_drop_max: Num; tx_drop_max: Num; error_counters: boolean; count: number; source: string; series: NetPoint[]
}
export interface PerfProc { name: string; command: string; pid: number | null; unit?: string; user?: string; cpu: number; mem: number; cpu_peak?: number; mem_peak?: number; rss_kb: number; count: number; full_command?: string; host?: string }
export interface PerfFs { filesystem: string; mount: string; size_bytes: number; used_bytes: number; avail_bytes: number; use_pct: number; inode_use_pct?: number | null; level?: string; host?: string }
export interface CpuSummary { avg: number; min: number; max: number; p95: number; count: number; iowait_avg: number | null; iowait_max: number | null; iowait_p95: number | null; user_avg: number | null; system_avg: number | null; steal_avg: number | null; nice_avg: number | null; idle_avg: number | null; saturation_pct: number; nice_reported: boolean; source: string }
export interface MemSummary { avg: number; min: number; max: number; p95: number; count: number; source: string; total_kb: number | null; total_derived?: boolean; total_source?: string; used_kb_avg: number | null; free_kb_avg: number | null; cache_kb_avg: number | null; buff_kb_avg: number | null; cache_pct_avg: number | null; avail_pct_min: number | null }
export interface PerfSummary {
  cpu?: CpuSummary; memory?: MemSummary; swap?: { avg: number; max: number; count: number; total_kb: number | null; used_kb_max: number | null; si_max: Num; so_max: Num; source: string }
  load?: { avg1: number; max1: number; avg5: number; max5: number; avg15: number; max15: number; max_runq: Num; count: number; source: string }
  network?: { rx_kBps_avg: Num; tx_kBps_avg: Num; rx_kBps_max: Num; tx_kBps_max: Num; errors_max: Num; drops_max: Num; error_counters: boolean; primary_iface: string; source: string }
  disk?: { worst_device: string; await_avg: Num; await_max: Num; util_max: Num; devices: number; read_kBps_avg: Num; write_kBps_avg: Num; has_latency: boolean; source: string }
  httpd?: { avg: number; max: number; min: number; p95: number; latest: number; count: number }
  services?: { httpd_avg: number; tomcat_avg: number; qradar_avg: number; count: number; note?: string }
}
export interface PerfSeries {
  cpu?: { ts: string; user: Num; system: Num; iowait: Num; idle: Num; steal: Num; nice: Num; used: Num }[]
  memory?: { ts: string; used_pct: Num; cache_pct: Num; free_pct: Num; avail_pct: Num }[]
  swap?: { ts: string; used_pct: Num; used_kb: Num; si: Num; so: Num }[]
  load?: { ts: string; l1: Num; l5: Num; l15: Num; runq: Num }[]
  network?: NetPoint[]; disk?: DiskPoint[]
  httpd?: { ts: string; count: Num; count_max: Num }[]
  services?: { ts: string; httpd: Num; tomcat: Num; qradar: Num }[]
}
export interface CoverageEntry { available: boolean; samples: number; source?: string | null; snapshot_only?: boolean; latency?: boolean; error_counters?: boolean }
export type PerfState = "unavailable" | "partial" | "healthy" | "warning" | "high" | "critical"
export interface PerfVerdict { state: PerfState; label: string; message: string; issues: number; missing: string[] }
export interface PerfHost {
  key: string; role?: string | null; hosts?: string[]
  identity: { hostname: string; ip: string | null; console?: boolean }
  hardware: { cpus?: number; model?: string; sockets?: number; memory_bytes?: number; memory_derived?: string; disk_bytes?: number; swap_bytes?: number }
  df: PerfFs[]
  memory: { total?: number; used?: number; free?: number; available?: number; swap_total?: number; swap_used?: number; derived?: string } | null
  sar_summary: PerfSummary; series: PerfSeries
  disks: Record<string, DiskStat>; interfaces: Record<string, IfaceStat>; fs_series: Record<string, { ts: string; use_pct: number }[]>
  top_cpu: PerfProc[]; top_mem: PerfProc[]; top_disks: PerfFs[]
  load: PerfSummary["load"] | null; httpd_count: number | null; services?: PerfSummary["services"] | null
  samples: Record<string, number>; span?: { start: string; end: string; days: number } | null; tz?: { labels: string[]; assumed_utc: boolean } | null
  sources: Record<string, string>; files: Record<string, number>; net_counters: Record<string, Record<string, number>>
  coverage: Record<string, CoverageEntry>; verdict: PerfVerdict; assessment: PerfAssessment[]
}
export interface PerfAssessment {
  key: string; host: string; metric: string; label: string; value: number | null; unit: string; severity: Severity | "ok" | "info"; status: string; level: string
  code: string | null; finding: string; risk: string; impact: string; root_cause: string; recommendation: string[]; priority: string; threshold: string; best_practice: string
  evidence?: Record<string, unknown>
}
export interface PerfInventoryRow { host: string; kind: string; source: string; files: number; parsed_files: number; found: number; parsed: number; rejected: number }
export interface PerfDiagnostics {
  performance_files_found: number; sar_files_found: number; sar_files_parsed: number; sar_binary_unparsed: number
  cpu_records: number; memory_records: number; disk_records: number; network_records: number; process_records: number
  records_found: number; records_parsed: number; records_rejected: number; hosts_with_data: number
  locations: { location: string; files: number; present: boolean }[]; inventory: PerfInventoryRow[]; parser_errors: string[]
  files_by_kind: Record<string, number>; parsed_by_kind: Record<string, number>
}
export interface PerformanceResp { hosts: Record<string, PerfHost>; assessments: PerfAssessment[]; fleet: PerfHost | null; diagnostics: PerfDiagnostics | null }

export interface ChatMsg { id?: number; role: "user" | "assistant"; content: string; meta?: { intent?: string; references?: unknown[] } | null; created_at?: string }
export interface ReportConfig { customer_name: string | null; consultant_name: string | null; title: string; sections: string[]; notes: string; classification: string; next_steps: string[]; comments: Record<string, string>; full_log_source_inventory?: boolean
  coalescing_summary?: boolean; coalescing_high_risk?: boolean; coalescing_recommendations?: boolean; include_legal?: boolean }
export interface LegalTemplate { id: string; name: string; title: string; template_version: string; year: number; approved: boolean; approval_status: string; approved_by: string | null; approval_label: string; paragraphs: string[] }
export interface ReportConfigResp { config: ReportConfig; has_logo: boolean; available_sections: { key: string; label: string }[]; protected_sections?: Record<string, number>; legal?: LegalTemplate }
export interface ExportRow { id: string; format: "pdf" | "docx" | "pptx"; report_type?: "executive" | "detailed" | null; size: number; created_at: string; created_by: string | null; download: string }
export interface AuditRow { id: number; ts: string; user: string | null; action: string; assessment_id: string | null; target: string | null; detail: unknown; ip: string | null }
export interface CommentRow { target_type: string; target_key: string; text: string; updated_by: string | null; updated_at: string }

/** IBM infrastructure sizing & hardware compliance (backend app/analysis/sizing.py). */
export type SizingStatus = "compliant" | "below_recommendation" | "below_minimum" | "unknown";
export interface SizingMetric { status: SizingStatus; actual: number | null; min: number; rec: number; label: string; icon: string; detail?: string }
export interface SizingFinding {
  metric: "cpu" | "ram" | "storage"; status: SizingStatus; severity: string; observation: string; impact: string; recommendation: string[]
  correlation: string | null; evidence: string | null; measured: string | null
}
export interface SizingHost {
  hostname: string; ip: string | null; role: string; role_name: string; model: string; model_source: string; appliance_type: string | null
  platform: string | null; hypervisor?: string | null; virtualization_technology?: string | null; hardware_class?: string | null; virtual: boolean | null; platform_label: string; version: string | null
  tier: { label: string; basis: string; eps: number | null; fpm: number | null; ambiguous: boolean }
  actual: { cpu: number | null; ram_gb: number | null; disk_gb: number | null }
  store: { size_gb: number; use_pct: number | null; free_gb: number | null } | null
  utilisation: { cpu_avg: number | null; cpu_p95: number | null; mem_avg: number | null; cpu_measured: boolean; mem_measured: boolean }
  cpu: SizingMetric; ram: SizingMetric; storage: SizingMetric
  status: SizingStatus; status_label: string; status_icon: string; score: number | null
  correlations: { metric: string; text: string; evidence: string }[]; findings: SizingFinding[]
}
export interface SizingSummary {
  hosts_total: number; hosts_assessed: number; compliant: number; below_recommendation: number; below_minimum: number; non_compliant_hosts: string[]
  cpu_pct: number | null; ram_pct: number | null; storage_pct: number | null; cpu_min_pct: number | null; ram_min_pct: number | null; storage_min_pct: number | null
  correlations: number; health_score: number | null; grade: string | null
}
export interface Sizing {
  available: boolean; version: { detected: string | null; ibm_table: string | null; note: string | null }; platform: string | null; virtual: boolean | null
  source?: string; sources?: string[]; hosts: SizingHost[]; correlations: { host: string; metric: string; text: string; evidence: string }[]
  notes: string[]; assumptions: string[]; summary: SizingSummary
}

/** Managed-host-aware health assessment (backend app/analysis/hosts.py). */
export type HostStatus = "healthy" | "warning" | "critical" | "unknown";
export type HostDimensionKey = "cpu" | "memory" | "storage" | "deployment" | "notifications" | "applications" | "ha" | "license" | "services";
export interface HostDimension { score: number | null; status: string; summary: string; details: string[] }
export interface HostFinding { title: string; detail: string; dimension: string }
export interface HostRecommendation { host: string; issue: string; recommendation: string; reason: string; severity: string; dimension: string }
export interface HostStorageRow { mount: string; size_gb: number; used_gb: number; free_gb: number; use_pct: number; status: string; level: number; key: boolean }
export interface HostServiceRow { service: string; expected: boolean; state: string; status: string; restarts: number; errors: number; last_seen: string | null; reason: string | null }
export interface HostLogFinding { category: string; label: string; count: number; severity: string; dimension: string; first: string | null; last: string | null; observation: string }
export interface HostEps { average: number | null; peak: number | null; current: number | null; source: string; throttles?: number }
export interface HostTimelineEvent { ts: string; event: string; severity: string; kind: string }
export interface HostCorrelation { severity: string; conclusion: string; evidence: string }
export interface HostRecord {
  hostname: string; ip: string | null; role: string | null; role_name: string | null; host_id: number | string | null; managed_host_id: number | string | null
  version: string | null; appliance_type: string | null; components: string[]; console: boolean; ha_role: string | null; ha_peer: string | null; ha_status: string | null
  platform: string | null; hypervisor?: string | null; virtualization_technology?: string | null; hardware_class?: string | null; cpu_topology?: CpuTopology | null; virtualization?: Omit<HostVirtualization, "hostname" | "ip" | "role" | "host_id" | "evidence"> | null
  bundle: "collected" | "not_collected"; hardware: { cpu: number | null; ram_gb: number | null; disk_gb: number | null }
  dimensions: Record<HostDimensionKey, HostDimension>; score: number | null; status: HostStatus; weakest: HostDimensionKey | null
  cpu_data: { measured: boolean; avg?: number; peak?: number; p95?: number | null; saturation_pct?: number; cores?: number | null }
  memory_data: { measured: boolean; avg?: number; peak?: number; used_gb?: number | null; available_gb?: number | null; total_gb?: number | null; swap_pct?: number | null; pressure?: boolean }
  storage_rows: HostStorageRow[]; service_rows: HostServiceRow[]; log_findings: HostLogFinding[]; eps: HostEps | null
  notifications: { id: number; severity: string; message: string; count: number }[]; applications: { name: string; status: string | null }[]
  correlations: HostCorrelation[]; recommendations: HostRecommendation[]; timeline: HostTimelineEvent[]
  critical_findings: HostFinding[]; warnings: HostFinding[]; reasons: string[]
}
export interface HostsSummary {
  total: number; healthy: number; warning: number; critical: number; unknown: number; collected: number; average_score: number | null; lowest_score: number | null
  top_problematic: { hostname: string; role: string | null; score: number | null; status: HostStatus; critical_findings: number; warnings: number; reasons: string[] }[]
}
export interface Hosts {
  available: boolean; hosts: HostRecord[]; summary: HostsSummary; correlations: ({ host: string } & HostCorrelation)[]
  dimensions: { key: HostDimensionKey; label: string; weight: number }[]; notes: string[]
}


export interface RefSetItem {
  id: number | string; name: string; current_count: number; has_ttl: boolean; ttl_display: string; risk: "Low" | "Warning" | "High" | "Critical"; status: string; action: string;
  very_large: boolean; expensive: boolean; observation: string; risk_text: string; ttl_review: string; recommendation: string; recommendation_list: string[];
  element_type: string; collection_type: string; creation_time: string; last_modified_time: string;
}
export interface RefSetSummary {
  available: boolean; total_reference_sets: number; total_elements: number; over_100k_count: number; over_500k_count: number; over_1m_count: number; warning_count: number;
  without_ttl_count: number; with_ttl_count: number; large_without_ttl_count: number; ttl_coverage_pct: number;
  largest_set: { name: string; count: number; ttl: string; risk: string } | null;
  risk_distribution: { healthy: number; warning: number; high: number; critical: number };
  items: RefSetItem[]; top_10_largest: RefSetItem[]; report_sets: RefSetItem[]; expensive_sets: RefSetItem[]; consultant_attention: string[];
  executive_summary: string[]; key_findings: string[]; recommendations: string[]; narrative: string[];
  tomcat_correlation: { detected: boolean; message: string | null; evidence: string[]; large_sets_present: boolean };
  ibm_guidance: { title: string; reference_url: string; summary: string };
}

export interface DbTable { table: string; schema: string; qualified: string; mb: number; size_text: string; pct_of_db: number; large: boolean }
export interface DbBloatRow {
  table: string; qualified: string; schema: string; live: number; dead: number; total: number; updates: number; bloat_pct: number; dead_ratio: number;
  class: "Healthy" | "Moderate" | "High" | "Critical"; rating: "Healthy" | "Moderate" | "High" | "Critical"; material: boolean; mb: number;
  last_autovacuum: string | null; last_autoanalyze: string | null; autovacuum_age_days: number | null; never_autovacuumed: boolean;
  vacuum_trigger: number; av_status: "recent" | "no_dead_tuples" | "below_trigger" | "review" | "unknown"; av_label: string; av_reason: string;
  no_recent_autovacuum: boolean; vacuum_review: boolean; stats_missing: boolean;
  dead_ratio_flag: boolean; reindex: boolean; vacuum: boolean; system: boolean;
}
export interface DbFinding { code: string; severity: "critical" | "high" | "medium" | "low" | "info"; title: string; observation: string; recommendation: string[]; evidence: string[] }
export interface DbStats {
  available: boolean; missing: string[];
  database: { name: string; mb: number | null; text: string | null; severity: string | null; basis: string; all_databases: { database: string; mb: number | null }[] } | null;
  summary: { db_mb: number | null; db_size_text: string | null; db_severity: string | null; total_tables: number; large_tables: number; large_share_pct: number; top10_share_pct: number;
    bloated_tables: number; tables_analysed_for_bloat: number; over_20: number; over_30: number; moderate: number; dead_ratio_flagged: number;
    no_recent_autovacuum: number; vacuum_review: number; autovacuum_unknown: number; autovacuum_model: number;
    never_autovacuumed: number; reindex: number; vacuum: number; ignored_small_tables: number };
  thresholds?: { autovacuum_window_days?: number };
  tables: DbTable[]; bloat: DbBloatRow[]; top_tables: DbTable[]; top_bloated: DbBloatRow[]; findings: DbFinding[];
  recommendations: { priority: "Critical" | "High" | "Medium" | "Low" | "Informational"; text: string; finding: string }[];
  actions: { kind: string; table: string; statement: string; reason: string }[]; executive_summary: string[];
}

/** EPS & capacity planning (backend app/analysis/capacity.py). */
export interface CapMetric { name: string; value: number | null; unit: string; host: string | null; window: string | null; collected_at: string | null; source: string | null; validation: string; note?: string | null }
export interface CapStage { stage: string; samples: number; window_hours: number; window_start: string; window_end: string; average: number; peak: number; current: number; p95: number | null; p95_reason: string | null; source: string; total_throttles?: number | null; license_threshold?: number | null }
export interface CapSeriesPoint { t: string; iso: string | null; v: number }
export interface CapHostEps {
  allocated: number | null; average: number | null; peak: number | null; p95: number | null; p95_reason: string | null; current: number | null; average_util_pct: number | null; peak_util_pct: number | null
  stages: Record<string, CapStage | null>; throttles: number | null; license_threshold: number | null; metrics: CapMetric[]; series: Record<string, CapSeriesPoint[]>
}
export interface CapCompute { available: boolean; cpu?: number; ram_gb?: number; cpu_avg?: number | null; cpu_p95?: number | null; mem_avg?: number | null; hot?: boolean; cpu_status?: string; ram_status?: string; ibm_cpu_rec?: number | null; ibm_ram_rec?: number | null; platform?: string | null; hardware_class?: string | null }
export interface CapDrops { log_drop_entries: number; first: string | null; last: string | null; forward_destinations: Record<string, number>; licence_related: boolean; confirmed: boolean; statement: string }
export interface CapHost { hostname: string; ip: string | null; role: string; role_name: string; roles: Record<string, boolean>; eps: CapHostEps; compute: CapCompute; drops: CapDrops; log_sources: number; source_eps: number }
export interface CapFinding {
  code: string; severity: "critical" | "high" | "medium" | "low"; priority: string; host: string | null; title: string; observation: string; evidence: string[]; impact: string
  root_cause_state: string; root_cause: string; recommendation: string[]; recommendation_type: string; opportunity: string; business_opportunity: string; source: string; class: string | null
}
export interface CapDecision { class: string; scenario: string | null; reason: string; recommend_licence_review: boolean; allocated?: number; average_pct?: number | null; peak_pct?: number | null; calculation?: string | null }
export interface CapScenarioCell { retention_days: number; required_gib: number; low_gib: number; high_gib: number; shortfall_gib: number; status: "fits" | "tight" | "short" }
export interface CapForecast {
  available: boolean; reason?: string; units: string; limit_pct: number; method?: string; matrix_note?: string
  assumptions: Record<string, { value: number; unit: string; label: string; note: string; source: string }>
  store?: { size_gib: number; used_gib: number | null; avail_gib: number | null; use_pct: number | null; other_consumers_gib: number | null; usable_for_ariel_gib: number | null; limit_gib: number }
  measured_growth?: { gib_per_day: number; pts_per_day: number; window_days: number; days_to_limit: number | null; note: string } | null
  configured?: { retention_days: number | null; required_gib: number; required_low_gib: number; required_high_gib: number; available_gib: number; shortfall_gib: number; sustainable_days: number | null; sustainable_days_low: number | null; sustainable_days_high: number | null }
  matrix?: { growth_pct: number; eps: number | null; cells: CapScenarioCell[] }[]
  confidence?: { level: string; note: string; inputs: { label: string; available: boolean }[] }
}
export interface CapStorage {
  host: string; use_pct: number | null; pressure: boolean; forecast: CapForecast; consumers: { name: string; gib: number; basis: string }[]
  lvm: { available: boolean; reason?: string; state?: string; supported?: boolean; lv?: string; vg?: string; fstype?: string; notes?: string[] }
  data_node: { recommended: boolean; existing: string[]; reasons?: string[]; note?: string }
  coalescing: { review: boolean; wording: string | null }
}
export interface CapCollector { hostname: string; event_processor: string | null; topology_basis: string; log_sources: number; average_eps: number | null; peak_eps: number | null; throttles: number | null; cpu_p95: number | null; peak_util_pct: number | null; overloaded: boolean; has_capacity: boolean }
export interface CapProcessor { hostname: string; allocated_eps: number | null; average_eps: number | null; peak_eps: number | null; peak_util_pct: number | null; average_util_pct: number | null; cpu_p95: number | null; store_pct: number | null; status: string; causes: { cause: string; state: string; detail: string }[]; decision: CapDecision }
export interface Capacity {
  available: boolean; notes: string[]; units: string; hosts: CapHost[]; findings: CapFinding[]; collectors: CapCollector[]; processors: CapProcessor[]; storage: CapStorage[]
  environment: { licensed: number | null; allocated: number | null; unallocated: number | null; average: number | null; peak: number | null; max_observed: number | null; p95: number | null; p95_reason: string | null; average_util_pct: number | null; peak_util_pct: number | null; calculated_at: string | null; metrics: CapMetric[] }
  redistribution: { status: string; reason: string; candidates: { log_source: string; protocol: string; average_eps: number; current_collector: string; target_collector: string | null; validate_first: string[] }[] }
  decision_matrix: { key: string; label: string; triggered: boolean; evidence: string; action: string }[]
  recommendations: Record<string, CapFinding[]>
  kpi: { top_contributors: { name: string; eps: number; protocol: string | null }[]; processor_util_pct: number | null; collector_util_pct: number | null; store_pct: number | null; storage_required_gib: number | null }
  risks: { area: string; level: string; reason: string }[]; decisions: Record<string, CapDecision>
  bursts: Record<string, { available: boolean; samples?: number; window_hours?: number; pattern?: string; recurring_note?: string | null }>
  assumptions: CapForecast["assumptions"]
}
export interface CapForecastResp { host: string; forecast: CapForecast }

export interface EpsPeriod { key: string; label: string; seconds: number | null; enabled: boolean; reason: string | null }
export interface EpsAssessment {
  scenario: "A" | "B" | "C" | "D" | null; level: string; severity: string; observation: string; evidence: string[]; risk: string; impact: string; recommendation: string
  recommend_licence_review: boolean; decision?: string; average_pct: number | null; peak_pct: number | null; peak_used?: number | null; recurring: boolean; pool_unallocated?: number | null
}
export type EpsCoverageLabel = "high" | "limited" | "insufficient"
export interface EpsCoverage { label: EpsCoverageLabel; text: string; span_seconds: number; valid_seconds: number; valid_fraction: number; samples: number }
export interface EpsProvenance {
  host: string; source_kind: string; source_files: string[]; source_file_count: number; metric_type: string; latest_at: string | null; peak_at: string | null
  period: { start: string; end: string; text: string }; sampling: string
  quality: { samples: number; excluded: Record<string, number>; duplicates_removed: number; valid_seconds: number; missing_seconds: number; valid_fraction: number }
}
export interface EpsSourceUsed { kind: string; label: string; samples: number; span_text: string; valid_seconds: number; average: number | null; peak_observed: number | null; used: boolean }
export interface EpsReconciliation { status: string; csv_average?: number | null; log_average?: number | null; difference_pct?: number | null; text: string }
export interface EpsHistoryView {
  key: string; host: string; host_id?: string | null; role: string | null; stage: string; basis: string; source: string | null
  average: number; total_events: number; valid_seconds: number; missing_seconds: number; samples: number; excluded: Record<string, number>
  current: number; peak_60s: number | null; peak_sampled_average: number; max_seen: number | null
  current_at?: string | null; peak_observed?: number | null; peak_observed_at?: string | null
  peak_burst?: { value: number; at: string | null; meaning: string } | null; max_reported?: { value: number; meaning: string } | null
  source_kind?: string; coverage?: EpsCoverage; provenance?: EpsProvenance; sources?: EpsSourceUsed[]; reconciliation?: EpsReconciliation | null
  observation: { start: string; end: string; span_seconds: number; span_text: string; label: string }
  interval: { seconds: number; label: string; bucket: number; rate_window_seconds: number; avg_label: string; peak_label: string | null }
  threshold: { value: number | null; basis: string | null; source: string | null; historical: boolean; note: string | null; collector_threshold: number | null; mismatch?: string | null }
  above: { runs: number; seconds: number; longest_seconds: number; peak: number | null; confirmed?: boolean; note?: string | null }
  series: { t: string; avg: number; peak: number | null; gap?: boolean }[]; periods: EpsPeriod[]; method: string; assessment: EpsAssessment
}
/** Per-host data availability of the Licensing host selector (backend app/analysis/host_data.py). */
export type HostDataStatus = "COMPLETE" | "PARTIAL" | "DEPLOYMENT_ONLY" | "UNKNOWN"
export interface HostDataEntry {
  host_id: string; hostname: string | null; ip: string | null; host_type: string; role: string | null
  /** true / false, or null when the package association is uncertain (never reported as "absent"). */
  get_logs_uploaded: boolean | null; eps_history_available: boolean | null; eps_view_key: string | null
  license_data_available: boolean; allocated_eps: number | null; allocated_fpm: number | null
  data_status: HostDataStatus; indicator: "green" | "amber" | "gray" | "unknown"; reason: string | null
  package: { validated_by: string | null; sources: string[] } | null
}
export interface HostData { revision: number; hosts: HostDataEntry[]; packages: { key: string; hostname: string | null; ip: string | null; state: string; host_id: string | null; validated_by: string | null; sources: string[] }[]; unassigned_packages: number; summary: { total: number; complete: number; partial: number; deployment_only: number; unknown: number } }
export interface EpsHistory { available: boolean; views: EpsHistoryView[]; default: string | null; notes: string[]; unavailable: string | null; licensed: number | null; allocated_total?: number | null; pool_unallocated?: number | null }
