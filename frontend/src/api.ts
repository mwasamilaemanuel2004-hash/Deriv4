export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

// The session lives in httpOnly cookies, so this client never sees the access token. State-changing
// calls echo the CSRF cookie in a header, and a 401 triggers one refresh attempt before giving up.
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

// Empty for the web build (same origin). A desktop/Android bundle sets VITE_API_BASE at build time so the
// wrapper can talk to the deployment the operator names, without hard-coding a host in source.
const API_BASE = ((import.meta.env?.VITE_API_BASE as string | undefined) ?? "").replace(/\/$/, "");

function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}

function csrfToken(): string | null {
  const match = document.cookie.match(/(?:^|; )deriv4_csrf=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : null;
}

let refreshing: Promise<boolean> | null = null;

async function refreshSession(): Promise<boolean> {
  refreshing ??= (async () => {
    const csrf = csrfToken();
    const response = await fetch(apiUrl("/api/auth/refresh"), {
      method: "POST",
      credentials: "same-origin",
      headers: csrf ? { "X-CSRF-Token": csrf } : {},
    }).catch(() => null);
    return Boolean(response?.ok);
  })().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

export async function logout(): Promise<void> {
  const csrf = csrfToken();
  await fetch(apiUrl("/api/auth/logout"), {
    method: "POST",
    credentials: "same-origin",
    headers: csrf ? { "X-CSRF-Token": csrf } : {},
  }).catch(() => undefined);
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();

  async function send(): Promise<Response> {
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    const csrf = csrfToken();
    if (csrf && UNSAFE.has(method)) headers.set("X-CSRF-Token", csrf);
    return fetch(apiUrl(`/api${path}`), { ...init, headers, credentials: "same-origin" });
  }

  let response = await send();
  if (response.status === 401 && !path.startsWith("/auth/") && (await refreshSession())) {
    response = await send();
  }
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

export interface ReadinessCheck {
  id: string;
  label: string;
  status: "pass" | "warn" | "block";
  detail: string;
}

export interface LiveReadiness {
  ready: boolean;
  checks: ReadinessCheck[];
}

export type Reachability =
  | "reachable"
  | "auth_required"
  | "denied"
  | "region_blocked"
  | "edge_blocked"
  | "unreachable";

export interface VenueProbe {
  venue: string;
  reachability: Reachability;
  http_status: number | null;
  latency_ms: number;
  detail: string;
  probe_url: string;
}

export interface VenueEnv {
  mode: "demo" | "live";
  host: string;
  probe_url: string;
  credentials: string[];
  credentials_present: boolean;
  order_ready: boolean;
  orders_allowed: boolean;
  notes: string;
  probe: VenueProbe | null;
}

export interface Venue {
  id: string;
  name: string;
  asset_classes: string[];
  market_data: string;
  trading: string;
  auth: string;
  docs: string;
  notes: string;
  read_only_ready: boolean;
  trade_path: string;
  environments: VenueEnv[];
}

export interface Provider {
  id: string;
  name: string;
  category: "exchange" | "broker" | "terminal" | "market";
  official_url: string;
  api_docs: string;
  methods: string[];
  oauth: boolean;
  environments: string[];
  permission_modes: string[];
  enabled_modes: string[];
  status: string;
  notes: string;
  venue_id: string | null;
  country: string;
  order_ready: boolean;
  adapters: string[];
}

export interface ProviderCatalogue {
  providers: Provider[];
  categories: Record<string, number>;
  statuses: Record<string, number>;
  permission_modes: string[];
  methods: string[];
}

export interface VenueConnection {
  id: number;
  provider_id: string;
  account_name: string;
  account_label: string | null;
  environment: "demo" | "live";
  permission_mode: "READ_ONLY" | "READ_TRADE" | "LIVE_TRADING";
  credential_fields: string[];
  connection_status: string;
  validation_status: string;
  orders_allowed: boolean;
  last_balance: Record<string, unknown> | null;
  last_connected_at: string | null;
  last_sync_at: string | null;
  last_error: string | null;
  revoked_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface VenueOrder {
  venue: string;
  mode: "demo" | "live";
  accepted: boolean;
  stake: string;
  currency: string;
  order: Record<string, unknown>;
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

export interface HorizonOption {
  duration: number;
  duration_unit: string;
  probability: string;
  ev: string;
  sample_size: number;
  wins: number;
  confidence: number;
}

export interface CalibrationRow {
  symbol: string;
  wins: number;
  losses: number;
  trials: number;
  alpha: number;
  beta: number;
  mean: number;
  updated_at: string;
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
  volatility_regime: "calm" | "normal" | "volatile";
  realized_volatility: string;
  last_tick: string | null;
  payout: string;
  recommendation: "enter" | "wait";
  duration: number;
  duration_unit: string;
  horizon_scan: HorizonOption[];
  selected_horizon: HorizonOption | null;
  auto_horizon: boolean;
  prior_wins: number;
  prior_losses: number;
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
  live_execution_enabled: boolean;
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

export interface AccountSummary {
  id: number;
  account_type: "demo" | "live";
  login_id: string;
  currency: string;
  is_active: boolean;
}

export interface OrderAuditEntry {
  id: number;
  trade_id: number | null;
  source: string;
  account_type: string;
  symbol: string;
  contract_type: string;
  stake: string;
  currency: string;
  outcome: string;
  reason: string | null;
  created_at: string;
}

export interface BacktestResult {
  symbol: string;
  contract_type: string;
  ticks: number;
  folds: Array<{
    fold: number;
    threshold: string;
    in_sample_win_rate: string;
    out_of_sample_trades: number;
    out_of_sample_win_rate: string;
    out_of_sample_roi: string;
  }>;
  out_of_sample_trades: number;
  out_of_sample_win_rate: string;
  out_of_sample_roi: string;
  max_drawdown: string;
}
