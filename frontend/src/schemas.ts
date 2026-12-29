/*
 * Validators for the payloads the dashboard actually consumes. They mirror backend/schemas.py; when the two
 * drift, the client refuses to render the affected section instead of inventing values.
 */
import { arrayOfStrings, optionalNullable, v, type Validator } from "./validate";

const accountType = v.oneOf(["demo", "live"] as const);

export const userSchema: Validator<{ id: number; email: string }> = v.object({
  id: v.integer(),
  email: v.nonEmptyString(),
});

export const accountSchema = v.object({
  account_type: accountType,
  login_id: v.nonEmptyString(),
  currency: v.nonEmptyString(),
  balance: v.decimal(),
});

export const accountSummarySchema = v.object({
  id: v.integer(),
  account_type: accountType,
  login_id: v.nonEmptyString(),
  currency: v.nonEmptyString(),
  is_active: v.boolean(),
});

export const marketSchema = v.object({
  symbol: v.nonEmptyString(),
  display_name: v.string(),
  market: v.string(),
  market_name: v.string(),
  submarket: v.string(),
  submarket_name: v.string(),
  exchange_is_open: v.boolean(),
});

export const tradeSchema = v.object({
  id: v.integer(),
  symbol: v.nonEmptyString(),
  contract_type: v.string(),
  stake: v.decimal(),
  currency: v.nonEmptyString(),
  duration: v.number(),
  duration_unit: v.string(),
  contract_id: optionalNullable(v.string()),
  buy_price: optionalNullable(v.decimal()),
  payout: optionalNullable(v.decimal()),
  profit: optionalNullable(v.decimal()),
  status: v.nonEmptyString(),
  created_at: v.nonEmptyString(),
});

export const auditEntrySchema = v.object({
  id: v.integer(),
  trade_id: optionalNullable(v.integer()),
  source: v.string(),
  account_type: v.string(),
  symbol: v.string(),
  contract_type: v.string(),
  stake: v.decimal(),
  currency: v.string(),
  outcome: v.string(),
  reason: optionalNullable(v.string()),
  created_at: v.nonEmptyString(),
});

export const agentSettingsSchema = v.object({
  daily_profit_target: optionalNullable(v.decimal()),
  daily_loss_limit: optionalNullable(v.decimal()),
  demo_automation_enabled: v.boolean(),
  live_execution_enabled: v.boolean(),
});

export const readinessCheckSchema = v.object({
  id: v.string(),
  label: v.string(),
  status: v.oneOf(["pass", "warn", "block"] as const),
  detail: v.string(),
});

export const liveReadinessSchema = v.object({
  ready: v.boolean(),
  checks: v.array(readinessCheckSchema),
});

export const horizonSchema = v.object({
  duration: v.number(),
  duration_unit: v.string(),
  probability: v.decimal(),
  ev: v.decimal(),
  sample_size: v.number(),
  wins: v.number(),
  confidence: v.number(),
});

export const tradeAnalysisSchema = v.object({
  symbol: v.string(),
  market_name: v.string(),
  exchange_is_open: v.boolean(),
  balance: v.decimal(),
  contract_type: v.oneOf(["CALL", "PUT"] as const),
  probability: v.decimal(),
  ev: v.decimal(),
  confidence: v.number(),
  sample_size: v.number(),
  volatility_regime: v.oneOf(["calm", "normal", "volatile"] as const),
  realized_volatility: v.decimal(),
  last_tick: optionalNullable(v.string()),
  payout: v.decimal(),
  recommendation: v.oneOf(["enter", "wait"] as const),
  duration: v.number(),
  duration_unit: v.string(),
  horizon_scan: v.array(horizonSchema),
  selected_horizon: optionalNullable(horizonSchema),
  auto_horizon: v.boolean(),
  prior_wins: v.number(),
  prior_losses: v.number(),
});

export const agentReportSchema = v.object({
  name: v.string(),
  role: v.string(),
  status: v.oneOf(["pass", "block", "signal"] as const),
  summary: v.string(),
});

export const agentRunSchema = v.object({
  id: v.integer(),
  symbol: v.string(),
  decision: v.oneOf(["enter", "signal", "wait"] as const),
  account_type: accountType,
  executed: v.boolean(),
  trade_id: optionalNullable(v.integer()),
  agents: v.array(agentReportSchema),
  analysis: tradeAnalysisSchema,
  created_at: v.nonEmptyString(),
});

export const calibrationSchema = v.object({
  symbol: v.string(),
  wins: v.number(),
  losses: v.number(),
  trials: v.number(),
  alpha: v.number(),
  beta: v.number(),
  mean: v.number(),
  updated_at: v.string(),
});

export const backtestSchema = v.object({
  symbol: v.string(),
  contract_type: v.string(),
  ticks: v.number(),
  folds: v.array(
    v.object({
      fold: v.number(),
      threshold: v.decimal(),
      in_sample_win_rate: v.decimal(),
      out_of_sample_trades: v.number(),
      out_of_sample_win_rate: v.decimal(),
      out_of_sample_roi: v.decimal(),
    }),
  ),
  out_of_sample_trades: v.number(),
  out_of_sample_win_rate: v.decimal(),
  out_of_sample_roi: v.decimal(),
  max_drawdown: v.decimal(),
});

export const venueEnvSchema = v.object({
  mode: accountType,
  host: v.string(),
  probe_url: v.string(),
  credentials: arrayOfStrings(),
  credentials_present: v.boolean(),
  order_ready: v.boolean(),
  orders_allowed: v.boolean(),
  notes: v.string(),
  probe: optionalNullable(
    v.object({
      venue: v.string(),
      reachability: v.oneOf([
        "reachable",
        "auth_required",
        "denied",
        "region_blocked",
        "edge_blocked",
        "unreachable",
      ] as const),
      http_status: optionalNullable(v.integer()),
      latency_ms: v.number(),
      detail: v.string(),
      probe_url: v.string(),
    }),
  ),
});

export const venueSchema = v.object({
  id: v.string(),
  name: v.string(),
  asset_classes: arrayOfStrings(),
  market_data: v.string(),
  trading: v.string(),
  auth: v.string(),
  docs: v.string(),
  notes: v.string(),
  read_only_ready: v.boolean(),
  trade_path: v.string(),
  environments: v.array(venueEnvSchema),
});

export const providerSchema = v.object({
  id: v.string(),
  name: v.string(),
  category: v.oneOf(["exchange", "broker", "terminal", "market"] as const),
  official_url: v.string(),
  api_docs: v.string(),
  methods: arrayOfStrings(),
  oauth: v.boolean(),
  environments: arrayOfStrings(),
  permission_modes: arrayOfStrings(),
  enabled_modes: arrayOfStrings(),
  status: v.string(),
  notes: v.string(),
  venue_id: optionalNullable(v.string()),
  country: v.string(),
  order_ready: v.boolean(),
  adapters: arrayOfStrings(),
});

export const providerCatalogueSchema = v.object({
  providers: v.array(providerSchema),
  categories: v.record(v.number()),
  statuses: v.record(v.number()),
  permission_modes: arrayOfStrings(),
  methods: arrayOfStrings(),
});

export const venueConnectionSchema = v.object({
  id: v.integer(),
  provider_id: v.string(),
  account_name: v.string(),
  account_label: optionalNullable(v.string()),
  environment: accountType,
  permission_mode: v.oneOf(["READ_ONLY", "READ_TRADE", "LIVE_TRADING"] as const),
  credential_fields: arrayOfStrings(),
  connection_status: v.string(),
  validation_status: v.string(),
  orders_allowed: v.boolean(),
  last_balance: optionalNullable(v.record(v.string())),
  last_connected_at: optionalNullable(v.string()),
  last_sync_at: optionalNullable(v.string()),
  last_error: optionalNullable(v.string()),
  revoked_at: optionalNullable(v.string()),
  created_at: v.string(),
  updated_at: v.string(),
});

export const connectionHealthSchema = v.object({
  id: v.integer(),
  provider_id: v.string(),
  account_name: v.string(),
  environment: v.string(),
  permission_mode: v.string(),
  connection_status: v.string(),
  validation_status: v.string(),
  health: v.string(),
  detail: v.string(),
  orders_allowed: v.boolean(),
  last_sync_at: optionalNullable(v.string()),
  last_sync_age_seconds: optionalNullable(v.number()),
  last_error: optionalNullable(v.string()),
});

export const fundingCapabilitySchema = v.object({
  provider_id: v.string(),
  status: v.string(),
  api_supported: v.boolean(),
  deposit: v.boolean(),
  withdrawal: v.boolean(),
  transfer: v.boolean(),
  handoff_url: v.string(),
  reason: v.string(),
  docs: v.string(),
});
