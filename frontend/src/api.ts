export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  const token = localStorage.getItem("deriv4_token");
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(`/api${path}`, { ...init, headers });
  if (response.status === 204) return undefined as T;

  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message =
      typeof result.detail === "string" ? result.detail : "The request could not be completed.";
    throw new ApiError(message, response.status);
  }
  return result as T;
}

export interface User {
  id: number;
  email: string;
}

export interface Account {
  account_type: "demo" | "live";
  login_id: string;
  currency: string;
  balance: string;
}

export interface Market {
  symbol: string;
  display_name: string;
  market: string;
  market_name: string;
  submarket: string;
  submarket_name: string;
  exchange_is_open: boolean;
}

export interface Trade {
  id: number;
  symbol: string;
  contract_type: string;
  stake: string;
  currency: string;
  duration: number;
  duration_unit: string;
  contract_id: string | null;
  buy_price: string | null;
  payout: string | null;
  profit: string | null;
  status: string;
  created_at: string;
}

export interface TradeAnalysis {
  symbol: string;
  market_name: string;
  exchange_is_open: boolean;
  balance: string;
  contract_type: "CALL" | "PUT";
  probability: string;
  ev: string;
  confidence: number;
  sample_size: number;
  last_tick: string | null;
  payout: string;
  recommendation: "enter" | "wait";
}

export interface AgentReport {
  name: string;
  role: string;
  status: "pass" | "block" | "signal";
  summary: string;
}

export interface AgentSettings {
  daily_profit_target: string | null;
  daily_loss_limit: string | null;
  demo_automation_enabled: boolean;
}

export interface AgentRun {
  id: number;
  symbol: string;
  decision: "enter" | "signal" | "wait";
  account_type: "demo" | "live";
  executed: boolean;
  trade_id: number | null;
  agents: AgentReport[];
  analysis: TradeAnalysis;
  created_at: string;
}

export type CapabilityState =
  | "implemented"
  | "tested"
  | "verified"
  | "experimental"
  | "unverified"
  | "stale"
  | "disconnected"
  | "unavailable";

export interface ComponentHealth {
  name: string;
  status: "ok" | "degraded" | "down" | "unavailable";
  detail: string;
}

export interface SystemHealth {
  status: "ok" | "degraded" | "down";
  version: string;
  phase: string;
  environment: string;
  schema_revision: string | null;
  checked_at: string;
  components: ComponentHealth[];
  execution: {
    live_trading_enabled: boolean;
    mother_brain_routes_orders: boolean;
    agents_live_execution: boolean;
    [key: string]: unknown;
  };
}

export interface IntegrationDescriptor {
  provider: string;
  display_name: string;
  kind: string;
  divisions: string[];
  docs_url: string;
  credential_requirements: string[];
  capabilities: Record<string, CapabilityState>;
  probe_supported: boolean;
  notes: string;
}

export interface DivisionDescriptor {
  division: string;
  title: string;
  scope: string;
  state: CapabilityState;
  providers: string[];
  registered: boolean;
  execution_available: boolean;
  notes: string;
}

export interface ArchitectureReport {
  phase: string;
  pipeline: string[];
  decision_commands: string[];
  risk_scopes: string[];
  risk_verdicts: string[];
  divisions: DivisionDescriptor[];
  execution_policy: Record<string, unknown>;
  limitations: string[];
}

export const getSystemHealth = () => api<SystemHealth>("/system/health");
export const getIntegrations = () => api<IntegrationDescriptor[]>("/system/integrations");
export const getArchitecture = () => api<ArchitectureReport>("/system/architecture");

export interface NewsSourceStatus {
  key: string;
  display_name: string;
  tier: string;
  state: "connected" | "unavailable" | "credentials_missing" | string;
  kind: string;
  docs_url: string;
  credentials: string[];
  notes: string;
  connected: boolean;
  last_attempt_at?: string | null;
  last_success_at?: string | null;
  last_error?: string | null;
  freshness?: "fresh" | "stale" | "unverified" | string;
}

export interface NewsSourcesResponse {
  sources: NewsSourceStatus[];
  summary: { total: number; connected: number; note: string };
}

export const getNewsSources = () => api<NewsSourcesResponse>("/news/sources");

export interface MotherBrainTrace {
  correlation_id: string;
  actor_user_id: number;
  symbol: string | null;
  outcome: string;
  decision: {
    command?: string;
    verdict?: string;
    context_source?: string;
    risk_authority?: string;
    advisory_only?: boolean;
  };
  created_at: string;
}

export const getMotherBrainTrace = (correlationId: string) =>
  api<MotherBrainTrace>(`/system/mother-brain/traces/${encodeURIComponent(correlationId)}`);

export type QuantumProviderKind = "simulator" | "hardware";
export type QuantumProviderState = "connected" | "disconnected" | "unavailable";

export interface QuantumProvider {
  provider: string;
  display_name: string;
  kind: QuantumProviderKind;
  vendor: string;
  library: string;
  requires_credentials: boolean;
  max_qubits: number;
  state: QuantumProviderState;
  simulator: "verified" | "unavailable";
  hardware: "verified" | "unknown";
  notes: string;
  supported_kinds: string[];
}

export interface QuantumVerification {
  provider: "connected" | "unavailable";
  hardware: "verified" | "unknown";
  simulator: "verified" | "unavailable";
  qml_models: "tested" | "unverified";
  optimization: "benchmarked" | "unverified";
  research_results: "validated" | "experimental";
  evidence: Record<string, unknown>;
}

export interface ResearchLab {
  division: string;
  lab: string;
  families: Record<string, string[]>;
  data_available: boolean;
  note: string;
}

export interface ResearchCenter {
  labs: ResearchLab[];
  experiments: number;
  runs: number;
  validated_hypotheses: number;
  open_hypotheses: number;
  note: string;
}

export interface QuantumBenchmark {
  id: number;
  problem: string;
  size: number;
  classical_objective: number;
  quantum_objective: number;
  classical_seconds: number;
  quantum_seconds: number;
  winner: "quantum" | "classical" | "tie";
  quantum_matched_optimum: boolean;
  provider: string;
  is_hardware: boolean;
  created_at: string;
}

export const getQuantumProviders = () => api<QuantumProvider[]>("/quantum/providers");
export const getQuantumVerification = () => api<QuantumVerification>("/quantum/verification");
export const getResearchCenter = () => api<ResearchCenter>("/quantum/research-center");
export const getQuantumBenchmarks = () => api<QuantumBenchmark[]>("/quantum/benchmarks");

export type ProofStatus = "insufficient_data" | "rejected" | "tested" | "validated";

export interface StrategyDescriptor {
  key: string;
  family: string;
  params: Record<string, number>;
  fingerprint: string;
}

export interface BacktestReport {
  id: number;
  symbol: string;
  timeframe: string;
  status: ProofStatus;
  report: Record<string, unknown>;
  created_at: string;
}

export interface BehaviourProfile {
  division: string;
  symbol: string;
  regime: string;
  volatility: number | null;
  trend_strength: number | null;
  version: number;
  sample_size: number;
  confidence: string;
  risk_profile: string;
  strategy_compatibility: Record<string, number>;
  session_behaviour: Record<string, number>;
  pattern_frequency: Record<string, number>;
  valid_from: string;
  note: string;
}

export interface LabJob {
  name: string;
  division: string;
  symbol: string;
  cadence_minutes: number;
  status: string;
  last_run_at: string | null;
  next_run_at: string | null;
  last_outcome: Record<string, unknown> | null;
}

export const getResearchStrategies = () => api<StrategyDescriptor[]>("/research/strategies");
export const getResearchBacktests = () => api<BacktestReport[]>("/research/backtests");
export const getResearchProfiles = () => api<BehaviourProfile[]>("/research/profiles");
export const getResearchLabs = () => api<LabJob[]>("/research/labs");

export interface WorkerHealth {
  worker_id: string;
  state: "absent" | "stale" | "idle" | "busy" | "stopping" | "error";
  age_seconds: number | null;
  jobs_completed?: number;
  jobs_failed?: number;
  last_error?: string | null;
  detail?: string;
}

export interface QueueSnapshot {
  jobs: number;
  due: number;
  by_status: Record<string, number>;
}

export interface ValidationJob {
  name: string;
  kind: string;
  enabled: boolean;
  status: string;
  schedule: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface ValidationRunSummary {
  id: number;
  kind: string;
  status: string;
  total: number;
  passed: number;
  failed: number;
  started_at: string;
  finished_at: string | null;
}

export interface DatasetSummary {
  division: string;
  symbol: string;
  timeframe: string;
  provider: string;
  versions: number;
  latest_version: number | null;
  latest_status: string | null;
  bars: number;
  last_retrieved_at: string | null;
  content_hash: string | null;
}

export interface DivisionReadiness {
  division: string;
  title: string;
  scope: string;
  status: string;
  adapter_state: string;
  data_state: string;
  providers: string[];
  instruments: string[];
  last_update: string | null;
  data_quality: Record<string, unknown>;
  execution_available: boolean;
  notes: string;
  technical_debt: string;
}

export interface ValidationCentreSummary {
  generated_at: string;
  worker: WorkerHealth;
  queue: QueueSnapshot;
  jobs: ValidationJob[];
  datasets: DatasetSummary[];
  stale_datasets: DatasetSummary[];
  divisions: { divisions: DivisionReadiness[]; by_status: Record<string, number>; usable: string[] };
  validation: Record<string, ValidationRunSummary | null>;
  counts: {
    validation_runs: number;
    failed_runs: number;
    quantum_benchmarks: number;
    hardware_benchmarks: number;
  };
  recent_runs: Array<{
    id: number;
    job: string;
    kind: string;
    status: string;
    attempt: number;
    started_at: string;
    finished_at: string | null;
    error: string | null;
  }>;
  blockers: string[];
  hardware: { quantum: string; note: string };
}

export type ValidationKind = "risk_scenarios" | "security" | "replay" | "quantum_scaling" | "report";

export const getValidationSummary = () => api<ValidationCentreSummary>("/validation/summary");
export const getValidationRuns = (kind?: string) =>
  api<ValidationRunSummary[]>(`/validation/runs${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`);
export const runValidation = (kind: ValidationKind) =>
  api<{ job: string; kind: string; status: string; note: string }>("/validation/run", {
    method: "POST",
    body: JSON.stringify({ kind }),
  });
export const cancelValidationJob = (name: string) =>
  api<{ job: string; status: string; note: string }>(`/validation/jobs/${encodeURIComponent(name)}/cancel`, {
    method: "POST",
  });

export interface ResearchTaskSummary {
  key: string;
  kind: string;
  division: string;
  symbol: string;
  strategy: string;
  status: string;
  priority: number;
  reason: string;
  updated_at: string;
}

export interface ChampionSummary {
  id: number;
  division: string;
  symbol: string;
  strategy_key: string;
  status: string;
  out_of_sample_return: number | null;
  promoted_at: string;
  live_eligible: false;
}

export interface DriftSummary {
  division: string;
  symbol: string;
  strategy_key: string;
  baseline: number | null;
  observed: number | null;
  verdict: string;
  created_at: string;
}

export interface ChampionEvent {
  id: number;
  champion_id: number;
  division: string;
  symbol: string;
  strategy_key: string;
  action: "promoted" | "replaced" | "reinstated" | "demoted" | string;
  actor: string;
  reason: string;
  evidence: Record<string, unknown>;
  created_at: string;
}

export interface ProviderConnectivity {
  provider: string;
  state: string;
  error: string | null;
  observed_at: string | null;
  retry_allowed: boolean;
}

export interface DataIntegrity {
  datasets: number;
  dataset_versions: number;
  behaviour_profiles: number;
  evaluations: number;
  champions: number;
  drift_observations: number;
  champion_events: number;
  providers: ProviderConnectivity[];
}

export interface IntelligenceSummary {
  as_of: string;
  tasks: {
    total: number;
    by_status: Record<string, number>;
    by_kind: Record<string, number>;
    open: ResearchTaskSummary[];
  };
  champions: ChampionSummary[];
  drift: DriftSummary[];
  data_integrity: DataIntegrity;
  live_eligible_champions: 0;
  note: string;
}

export interface GovernanceState {
  as_of: string;
  execution_mode: "research" | "backtest" | "paper" | "sandbox" | "live";
  live_trading_enabled: boolean;
  emergency_stop: boolean;
  incidents: {
    total: number;
    by_status: Record<string, number>;
    open_by_severity: Record<string, number>;
    open: Array<{
      id: number;
      key: string;
      source: string;
      severity: string;
      status: string;
      title: string;
      opened_at: string;
    }>;
  };
  mode_events: Array<{
    id: number;
    mode: string;
    previous_mode: string | null;
    actor: string;
    allowed: boolean;
    reason: string;
    created_at: string;
  }>;
  note: string;
}

export const getIntelligenceSummary = () => api<IntelligenceSummary>("/intelligence/summary");
export const surveyResearch = () =>
  api<{ dispatched: number; tasks: string[] }>("/intelligence/survey", { method: "POST" });
export const getGovernanceState = () => api<GovernanceState>("/governance/state");
export const getChampionHistory = (division: string, symbol: string) =>
  api<{ events: ChampionEvent[] }>(
    `/intelligence/champions/${encodeURIComponent(division)}/${encodeURIComponent(symbol)}/history`,
  );

export interface ExecutionVenue {
  provider: string;
  divisions: string[];
  capabilities: Record<string, string>;
  connected: boolean;
  health_reason: string;
  routable_for: string[];
}

export interface ExecutionSystem {
  live_trading_enabled: boolean;
  kill_switch: boolean;
  gateway: string;
  strict_modes: string[];
  strict_mode_policy: string;
}

export interface ExecutionVenues {
  venues: ExecutionVenue[];
  system: ExecutionSystem;
  note: string;
}

export interface ExecutionSizing {
  method: string;
  binding: string;
  quantity: string;
  units: string;
  formula: string;
  verification: string;
  estimated_risk: string | null;
  rounding: string;
  notes: string[];
  inputs: Record<string, string>;
}

export interface ExecutionEvidence {
  mode: string;
  enforced: boolean;
  kill_switch: { engaged: boolean; reason: string };
  strategy_proof: {
    status: string;
    satisfied: boolean;
    champion_strategy: string | null;
    enforced: boolean;
  };
  quote: { status: string; age_seconds: number | null; fresh: boolean; max_age_seconds: number };
}

export interface ExecutionOrder {
  id: number;
  state: string | null;
  status: string;
  provider: string;
  symbol: string;
  side: string;
  quantity: string;
  notional: string | null;
  execution_mode: string | null;
  strategy_key: string | null;
  risk_verdict: string | null;
  rejection_reason: string | null;
  sizing_method: string | null;
  sizing: ExecutionSizing | null;
  evidence: ExecutionEvidence | null;
  requested_at: string | null;
}

export const getExecutionVenues = () => api<ExecutionVenues>("/execution/venues");
export const getExecutionOrders = (limit = 25) =>
  api<{ orders: ExecutionOrder[] }>(`/execution/orders?limit=${limit}`);

export interface SuperAgentCapability {
  key: string;
  label: string;
  status: string;
  state: string;
  detail: string;
  touches_execution: boolean;
}

export interface SuperAgentMode {
  mode: string;
  label: string;
  description: string;
  state: string;
  entitled: boolean;
  opt_in_required: boolean;
  capabilities: SuperAgentCapability[];
}

export interface SuperAgentEntitlement {
  id: number;
  token_level: number;
  modes: string[];
  limits: { objectives_per_day: number; bot_reviews_per_hour: number };
  expires_at: string | null;
}

export interface BuddyDomainSkill {
  domain: string;
  label: string;
  status: string;
  state: string;
  route_enabled: boolean;
  requires_approval: boolean;
  permissions: string[];
  execution_mode: string;
  dependencies: string[];
  input_contract: string[];
  output_contract: string[];
  data_scope: string[];
  approval_policy: string;
  audit_required: boolean;
  failure_policy: string;
  probe_passed: boolean | null;
  probe_state: string;
  version: string;
  detail: string;
}

export interface SuperAgentCatalog {
  token_level: number | null;
  entitlement: SuperAgentEntitlement | null;
  financial_permissions: string[];
  financial_note: string;
  skills: BuddyDomainSkill[];
  modes: SuperAgentMode[];
}

export interface SuperAgentPlanTask {
  key: string;
  title: string;
  owner: string;
  depends_on: string[];
  requires_approval: boolean;
  budget_units: number;
  success_criteria: string;
  produces: string;
  state: string;
}

export interface SuperAgentFeasibility {
  capital: string;
  target: string;
  months: number;
  required_growth_pct: string;
  required_monthly_return_pct: string;
  required_annual_return_pct: string;
  required_gross_monthly_return_pct: string;
  verdict: string;
  reasons: string[];
  drawdown_months_to_breach: number | null;
  risk_of_ruin: string | null;
  ruin_method: string | null;
  assumptions: Record<string, string>;
}

export interface SuperAgentObjective {
  id: number;
  user_id: number;
  mode: string;
  kind: string;
  goal: string;
  status: string;
  financial_target: Record<string, string | number | null>;
  plan: {
    kind: string;
    tasks: SuperAgentPlanTask[];
    milestones: string[];
    stop_conditions: string[];
    approvals_required: string[];
    total_budget: number;
    notes: string[];
  };
  feasibility: Partial<SuperAgentFeasibility>;
  evidence: { executor: string; executor_note: string };
  approval_required: boolean;
  approved_by: number | null;
  approved_at: string | null;
  cancelled_at: string | null;
  created_at: string;
}

export const getSuperAgentCatalog = () => api<SuperAgentCatalog>("/super-agent/catalog");
export const getSuperAgentObjectives = () =>
  api<{ objectives: SuperAgentObjective[] }>("/super-agent/objectives");
export const cancelSuperAgentObjective = (id: number) =>
  api<SuperAgentObjective>(`/super-agent/objectives/${id}/cancel`, { method: "POST" });
export const getCryptoInventory = () =>
  api<{
    entries: Array<{
      key: string;
      purpose: string;
      algorithm: string;
      location: string;
      rotation: string;
      quantum_status: string;
      risk: string;
      migration: string;
      note: string;
    }>;
    summary: { entries: number; by_status: Record<string, number>; quantum_safe: boolean; statement: string };
    standard_note: string;
  }>("/security/crypto-inventory");
