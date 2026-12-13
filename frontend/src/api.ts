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
