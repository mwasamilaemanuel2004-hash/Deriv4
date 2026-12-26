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
