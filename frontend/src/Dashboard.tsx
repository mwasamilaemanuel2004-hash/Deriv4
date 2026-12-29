import { useCallback, useEffect, useState } from "react";
import {
  Activity, ArrowDownToLine, ArrowUpRight, CircleHelp, LogOut, RefreshCw, Shield,
  ShieldAlert, Target, Trash2, TrendingUp, Wallet,
} from "lucide-react";
import {
  api, ApiError, apiValidated, type Account, type AccountSummary, type AgentRun,
  type BacktestResult, type CalibrationRow, type LiveReadiness, type Market,
  type OrderAuditEntry, type ProviderCatalogue, type Trade, type TradeAnalysis, type User, type Venue,
} from "./api";
import { logError } from "./errorLog";
import {
  accountSchema, accountSummarySchema, agentRunSchema, agentSettingsSchema, auditEntrySchema, backtestSchema,
  calibrationSchema, liveReadinessSchema, marketSchema, providerCatalogueSchema, tradeSchema, venueSchema,
} from "./schemas";
import { v } from "./validate";
import { ConnectionsPanel } from "./ConnectionsPanel";
import { PlatformPanel } from "./PlatformPanel";
import { InstallManager } from "./InstallManager";
import { groupMarkets } from "./markets";

function formatMoney(value: string | number | null, currency: string) {
  if (value === null) return "—";
  return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(Number(value));
}

function durationLabel(value: number, unit: string) {
  const names: Record<string, string> = { t: "ticks", s: "seconds", m: "minutes", h: "hours", d: "days" };
  return `${value} ${names[unit] ?? unit}`;
}

export function Dashboard({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [account, setAccount] = useState<Account | null>(null);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [audit, setAudit] = useState<OrderAuditEntry[]>([]);
  const [backtest, setBacktest] = useState<BacktestResult | null>(null);
  const [switching, setSwitching] = useState(false);
  const [autoHorizon, setAutoHorizon] = useState(false);
  const [calibration, setCalibration] = useState<CalibrationRow[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [markets, setMarkets] = useState<Market[]>([]);
  const [marketsLoading, setMarketsLoading] = useState(true);
  const [token, setToken] = useState("");
  const [accountType, setAccountType] = useState<"demo" | "live">("demo");
  const [symbol, setSymbol] = useState("R_100");
  const [contractType, setContractType] = useState<"CALL" | "PUT">("CALL");
  const [stake, setStake] = useState("1");
  const [duration, setDuration] = useState("5");
  const [durationUnit, setDurationUnit] = useState("t");
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [analysis, setAnalysis] = useState<TradeAnalysis | null>(null);
  const [agentRun, setAgentRun] = useState<AgentRun | null>(null);
  const [profitTarget, setProfitTarget] = useState("1");
  const [dailyLossLimit, setDailyLossLimit] = useState("1");
  const [demoAgentsEnabled, setDemoAgentsEnabled] = useState(false);
  const [liveAgentsEnabled, setLiveAgentsEnabled] = useState(false);
  const [readiness, setReadiness] = useState<LiveReadiness | null>(null);
  const [venues, setVenues] = useState<Venue[] | null>(null);
  const [venuesBusy, setVenuesBusy] = useState(false);
  const [catalogue, setCatalogue] = useState<ProviderCatalogue | null>(null);
  // Which sections currently hold no trustworthy data. Anything listed here must render as unavailable, never
  // as a zero, an empty list or a stale value.
  const [integrity, setIntegrity] = useState<Record<string, string[]>>({});
  const [online, setOnline] = useState(() => navigator.onLine);
  const [categoryFilter, setCategoryFilter] = useState<string>("all");

  const refresh = useCallback(async (quiet = false) => {
    if (!quiet) setRefreshing(true);
    const failures: Record<string, string[]> = {};

    const loadSection = async <T,>(section: string, load: () => Promise<T>, fallback: T): Promise<T> => {
      try {
        return await load();
      } catch (reason) {
        failures[section] = [reason instanceof Error ? reason.message : "The request failed."];
        return fallback;
      }
    };

    const loadAccount = async (): Promise<Account | null> => {
      try {
        return await apiValidated("/account", accountSchema);
      } catch (reason) {
        if (reason instanceof ApiError && reason.status === 404) return null;
        failures.account = [reason instanceof Error ? reason.message : "The account could not be loaded."];
        return null;
      }
    };

    const [nextAccount, nextTrades, nextAccounts, nextAudit] = await Promise.all([
      loadAccount(),
      loadSection("trades", () => apiValidated("/trades", v.array(tradeSchema)), [] as Trade[]),
      loadSection("accounts", () => apiValidated("/accounts", v.array(accountSummarySchema)), [] as AccountSummary[]),
      loadSection("audit", () => apiValidated("/audit/orders?limit=10", v.array(auditEntrySchema)), [] as OrderAuditEntry[]),
    ]);

    setAccount(nextAccount);
    setTrades(nextTrades);
    setAccounts(nextAccounts);
    setAudit(nextAudit);
    setIntegrity((previous) => {
      const next: Record<string, string[]> = {};
      for (const [key, value] of Object.entries(previous)) {
        if (!(key in failures) && key !== "trades" && key !== "accounts" && key !== "audit" && key !== "account") {
          next[key] = value;
        }
      }
      return { ...next, ...failures };
    });
    if (!quiet) setError("");
    setRefreshing(false);
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(true), 20_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    const goOnline = () => setOnline(true);
    const goOffline = () => {
      setOnline(false);
      logError({ kind: "offline", source: "window", message: "The browser went offline." });
    };
    window.addEventListener("online", goOnline);
    window.addEventListener("offline", goOffline);
    return () => {
      window.removeEventListener("online", goOnline);
      window.removeEventListener("offline", goOffline);
    };
  }, []);

  useEffect(() => {
    apiValidated("/markets", v.array(marketSchema))
      .then((nextMarkets) => {
        setMarkets(nextMarkets);
        setSymbol((current) =>
          nextMarkets.some((market) => market.symbol === current)
            ? current
            : nextMarkets.find((market) => market.exchange_is_open)?.symbol
              ?? nextMarkets[0]?.symbol
              ?? "R_100"
        );
      })
      .catch((reason: unknown) => {
        setMarkets([]);
        setIntegrity((previous) => ({
          ...previous,
          markets: [reason instanceof Error ? reason.message : "Markets could not be loaded."],
        }));
      })
      .finally(() => setMarketsLoading(false));
  }, []);

  useEffect(() => {
    apiValidated("/agents/settings", agentSettingsSchema)
      .then((settings) => {
        setProfitTarget(settings.daily_profit_target ?? "1");
        setDailyLossLimit(settings.daily_loss_limit ?? "1");
        setDemoAgentsEnabled(settings.demo_automation_enabled);
        setLiveAgentsEnabled(settings.live_execution_enabled);
      })
      .catch((reason: unknown) => {
        setIntegrity((previous) => ({
          ...previous,
          settings: [reason instanceof Error ? reason.message : "Agent settings could not be loaded."],
        }));
      });
  }, []);

  const marketGroups = groupMarkets(markets);

  async function connectAccount(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const connected = await apiValidated("/account", accountSchema, {
        method: "POST",
        body: JSON.stringify({ token, account_type: accountType }),
      });
      setAccount(connected);
      setToken("");
      setNotice(`${connected.account_type === "demo" ? "Demo" : "Live"} account ${connected.login_id} connected.`);
      await refresh(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not connect account.");
    } finally {
      setBusy(false);
    }
  }

  async function switchAccount(accountId: number) {
    setSwitching(true);
    setError("");
    try {
      await apiValidated(`/accounts/${accountId}/activate`, accountSummarySchema, { method: "POST" });
      setAnalysis(null);
      setBacktest(null);
      await refresh(true);
      setNotice("Active account switched.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not switch account.");
    } finally {
      setSwitching(false);
    }
  }

  async function runBacktest() {
    setBusy(true);
    setError("");
    try {
      const result = await apiValidated("/quant/backtest", backtestSchema, {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          duration: Number(duration),
          duration_unit: durationUnit,
          folds: 4,
        }),
      });
      setBacktest(result);
      setNotice(`Backtest scored ${result.out_of_sample_trades} out-of-sample trades on stored ticks.`);
    } catch (reason) {
      setBacktest(null);
      setError(reason instanceof Error ? reason.message : "Backtest failed.");
    } finally {
      setBusy(false);
    }
  }

  async function loadCalibration() {
    setError("");
    try {
      setCalibration(await apiValidated("/quant/calibration?limit=25", v.array(calibrationSchema)));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load the calibration table.");
    }
  }

  async function disconnectAccount() {
    if (!window.confirm("Disconnect this Deriv account? Saved trade history will remain.")) return;
    setError("");
    try {
      await api<void>("/account", { method: "DELETE" });
      setAccount(null);
      setNotice("Deriv account disconnected.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not disconnect account.");
    }
  }

  async function runAnalysis() {
    if (!account) return;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const nextRun = await apiValidated("/agents/scan", agentRunSchema, {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          stake: Number(stake),
          duration: Number(duration),
          duration_unit: durationUnit,
          auto_horizon: autoHorizon,
        }),
      });
      setAgentRun(nextRun);
      setAnalysis(nextRun.analysis);
      setNotice(
        nextRun.decision === "signal"
          ? "Agent team produced a live signal. Live orders are never placed by agents."
          : nextRun.decision === "enter"
            ? "Agent team approved a demo entry. Run the demo cycle to execute it."
            : "Agent team held the trade; review the blockers below.",
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Analysis could not be completed.");
    } finally {
      setBusy(false);
    }
  }

  async function runDemoAutomation() {
    if (!account) return;
    if (account.account_type !== "demo") {
      setError("Demo automation is available only for demo accounts.");
      return;
    }
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const nextRun = await apiValidated("/agents/demo-cycle", agentRunSchema, {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          stake,
          duration: Number(duration),
          duration_unit: durationUnit,
          auto_horizon: autoHorizon,
          acknowledge_live_risk: false,
        }),
      });
      setAgentRun(nextRun);
      setAnalysis(nextRun.analysis);
      setNotice(
        nextRun.executed
          ? `Demo agent team entered contract #${nextRun.trade_id}.`
          : "Agent team held the demo trade; review its report below.",
      );
      await refresh(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Demo automation was held.");
    } finally {
      setBusy(false);
    }
  }

  const loadReadiness = useCallback(async () => {
    try {
      setReadiness(await apiValidated("/system/live-readiness", liveReadinessSchema));
    } catch {
      setReadiness(null);
    }
  }, []);

  useEffect(() => {
    if (account?.account_type === "live") void loadReadiness();
  }, [account, loadReadiness]);

  const loadCatalogue = useCallback(async () => {
    try {
      setCatalogue(await apiValidated("/providers", providerCatalogueSchema));
    } catch {
      setCatalogue(null);
    }
  }, []);

  const loadVenues = useCallback(async (probe: boolean) => {
    setVenuesBusy(true);
    try {
      setVenues(await apiValidated(`/venues?probe=${probe ? "true" : "false"}`, v.array(venueSchema)));
    } catch {
      setVenues(null);
    } finally {
      setVenuesBusy(false);
    }
  }, []);

  useEffect(() => {
    void loadVenues(false);
    void loadCatalogue();
  }, [loadVenues]);

  async function runLiveAutomation() {
    if (!account || account.account_type !== "live") return;
    const confirmed = window.confirm(
      `Run the LIVE agent cycle on ${symbol} with ${formatMoney(stake, account.currency)} of real funds? Every risk gate must pass, and the trade can lose the full stake.`,
    );
    if (!confirmed) return;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const nextRun = await apiValidated("/agents/live-cycle", agentRunSchema, {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          stake,
          duration: Number(duration),
          duration_unit: durationUnit,
          auto_horizon: autoHorizon,
        }),
      });
      setAgentRun(nextRun);
      setAnalysis(nextRun.analysis);
      setNotice(
        nextRun.executed
          ? `Live agent team entered contract #${nextRun.trade_id} with real funds.`
          : "Live agent team signalled but did not enter; review its report below.",
      );
      await refresh(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Live agent cycle was held.");
    } finally {
      setBusy(false);
    }
  }

  async function saveAgentSettings(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const saved = await apiValidated("/agents/settings", agentSettingsSchema, {
        method: "PUT",
        body: JSON.stringify({
          daily_profit_target: profitTarget,
          daily_loss_limit: dailyLossLimit,
          demo_automation_enabled: demoAgentsEnabled,
          live_execution_enabled: liveAgentsEnabled,
        }),
      });
      setProfitTarget(saved.daily_profit_target ?? profitTarget);
      setDailyLossLimit(saved.daily_loss_limit ?? dailyLossLimit);
      setDemoAgentsEnabled(saved.demo_automation_enabled);
      setLiveAgentsEnabled(saved.live_execution_enabled);
      setNotice("Agent team limits saved. Profit targets are goals, not guaranteed returns.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Agent settings could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  async function placeTrade(event: React.FormEvent) {
    event.preventDefault();
    if (!account) return;
    const acknowledged = account.account_type !== "live" || window.confirm(
      `Place a LIVE ${contractType} trade on ${symbol} for ${formatMoney(stake, account.currency)}? This can lose the full stake.`,
    );
    if (!acknowledged) return;

    setError("");
    setNotice("");
    setBusy(true);
    try {
      await apiValidated("/trades", tradeSchema, {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          stake,
          duration: Number(duration),
          duration_unit: durationUnit,
          acknowledge_live_risk: acknowledged,
        }),
      });
      setNotice("Trade submitted to Deriv.");
      await refresh(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Trade could not be placed.");
    } finally {
      setBusy(false);
    }
  }

  const integrityEntries = Object.entries(integrity);
  const tradesKnown = !integrity.trades;
  const tradingBlocked = !online || !account || Boolean(integrity.account) || Boolean(integrity.markets);
  const openCount = trades.filter((trade) => trade.status === "open" || trade.status === "submitting").length;
  const settled = trades.filter((trade) => trade.profit !== null);
  const totalProfit = settled.reduce((sum, trade) => sum + Number(trade.profit), 0);
  const selectedMarket = markets.find((market) => market.symbol === symbol);
  const minimumStake = selectedMarket?.market.toLowerCase().includes("crypto") ? "5" : "0.35";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a className="brand" href="#"><span className="brand-mark"><Activity size={20} /></span> DERIV<span>4</span></a>
        <div className="sidebar-label">WORKSPACE</div>
        <a className="nav-item active" href="#overview"><Activity size={17} /> Overview</a>
        <a className="nav-item" href="#history"><TrendingUp size={17} /> Trade history</a>
        <div className="sidebar-bottom">
          <div className="sidebar-safety"><ShieldCheckIcon /><span>Account tokens are encrypted at rest.</span></div>
          <div className="user-row"><div className="avatar">{user.email.slice(0, 1).toUpperCase()}</div><div className="user-meta"><strong>{user.email}</strong><span>Deriv4 member</span></div><button className="icon-button" title="Sign out" onClick={onLogout}><LogOut size={17} /></button></div>
        </div>
      </aside>

      <main className="main-content" id="overview">
        <header className="topbar">
          <div><div className="eyebrow">TRADING WORKSPACE</div><h1>Overview</h1></div>
          <div className="topbar-actions">{accounts.length > 1 && <select className="account-switcher" value={account?.login_id ?? ""} disabled={switching} onChange={(e) => { const target = accounts.find((item) => item.login_id === e.target.value); if (target) void switchAccount(target.id); }}>{accounts.map((item) => <option key={item.id} value={item.login_id}>{`${item.account_type.toUpperCase()} · ${item.login_id}`}</option>)}</select>}<span className={`connection-pill ${account ? "connected" : ""}`}><span className="status-dot" />{account ? `${account.account_type.toUpperCase()} · ${account.login_id}` : "No account connected"}</span><button className="icon-button refresh-btn" title="Refresh" disabled={refreshing} onClick={() => void refresh()}><RefreshCw size={17} className={refreshing ? "spin" : ""} /></button></div>
        </header>

        {!online && <div className="notice warning" role="status"><ShieldAlert size={18} /><span><strong>Offline.</strong> The app shell still opens, but balances, contracts and trading need a live connection. Nothing on screen is being refreshed.</span></div>}
        {integrityEntries.length > 0 && (
          <div className="notice error" role="alert">
            <ShieldAlert size={18} />
            <div className="integrity-body">
              <strong>Some data could not be verified and is left blank rather than guessed.</strong>
              <ul>
                {integrityEntries.map(([section, problems]) => (
                  <li key={section}><span>{section}</span>{problems[0]}</li>
                ))}
              </ul>
            </div>
            <button className="button subtle small" onClick={() => void refresh()}>Retry</button>
          </div>
        )}
        {error && <div className="notice error"><ShieldAlert size={18} />{error}<button className="notice-close" onClick={() => setError("")}>×</button></div>}
        {notice && <div className="notice success">{notice}<button className="notice-close" onClick={() => setNotice("")}>×</button></div>}

        <section className="stats-grid">
          <article className="stat-card balance-card"><div className="stat-heading"><span>ACCOUNT BALANCE</span><Wallet size={17} /></div><div className="stat-value">{account ? formatMoney(account.balance, account.currency) : "—"}</div><div className="stat-foot">{account ? `${account.account_type === "demo" ? "Demo" : "Live"} account · ${account.currency}` : "Connect an account to see balance"}</div></article>
          <article className="stat-card"><div className="stat-heading"><span>OPEN CONTRACTS</span><Activity size={17} /></div><div className="stat-value">{tradesKnown ? openCount.toString().padStart(2, "0") : "—"}</div><div className="stat-foot">{tradesKnown ? "Contracts currently in progress" : "Contract list unavailable"}</div></article>
          <article className="stat-card"><div className="stat-heading"><span>SETTLED P/L</span><ArrowUpRight size={17} /></div><div className={`stat-value ${tradesKnown ? (totalProfit > 0 ? "positive" : totalProfit < 0 ? "negative" : "") : ""}`}>{tradesKnown ? formatMoney(totalProfit, account?.currency ?? "USD") : "—"}</div><div className="stat-foot">{tradesKnown ? "From settled contracts in recent history" : "Settled contracts unavailable"}</div></article>
        </section>

        {!account ? (
          <section className="panel connect-panel">
            <div className="panel-heading"><div><div className="eyebrow">GET STARTED</div><h2>Connect your Deriv account</h2><p>Paste a Deriv API token. Create one in Deriv account settings with the permissions you need.</p></div><div className="panel-icon"><Shield size={22} /></div></div>
            <form className="connect-form" onSubmit={connectAccount}>
              <label>Account mode<select value={accountType} onChange={(e) => setAccountType(e.target.value as "demo" | "live")}><option value="demo">Demo account — virtual funds</option><option value="live">Live account — real funds</option></select></label>
              <label>Deriv API token<input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="Paste your API token" required /></label>
              <button className="button primary" disabled={busy || !token}>{busy ? "Connecting..." : "Connect account"} <ArrowUpRight size={16} /></button>
            </form>
            <div className="inline-help"><CircleHelp size={15} /> Tokens are encrypted in the database, never returned to the browser, and can be removed here at any time.</div>
          </section>
        ) : (
          <>
          <section className="panel agent-panel">
            <div className="panel-heading">
              <div><div className="eyebrow">EMPLOYEE AGENTS</div><h2>Trading desk team</h2><p>Five specialist rule agents review market availability, historical statistics, risk limits, daily goals and execution policy. They do not promise returns.</p></div>
              <div className="panel-icon"><Activity size={21} /></div>
            </div>
            <form className="agent-settings" onSubmit={saveAgentSettings}>
              <label>Settled profit target UTC ({account.currency})<input type="number" min="0.01" step="0.01" value={profitTarget} onChange={(event) => setProfitTarget(event.target.value)} required /></label>
              <label>Settled loss stop UTC ({account.currency})<input type="number" min="0.01" step="0.01" value={dailyLossLimit} onChange={(event) => setDailyLossLimit(event.target.value)} required /></label>
              {account.account_type === "demo" ? (
                <label className="agent-toggle"><input type="checkbox" checked={demoAgentsEnabled} onChange={(event) => setDemoAgentsEnabled(event.target.checked)} /> Allow demo agent entries</label>
              ) : (
                <>
                  <label className="agent-toggle"><input type="checkbox" checked={liveAgentsEnabled} onChange={(event) => setLiveAgentsEnabled(event.target.checked)} /> Allow live agent entries with real funds</label>
                  <div className="agent-live-policy"><ShieldAlert size={15} /> Live entries use the connected account balance. Every gate must pass, the profit target and loss stop must be set, and each cycle asks for confirmation. Turn this off to return to signal-only mode.</div>
                </>
              )}
              <button className="button subtle" disabled={busy}>{busy ? "Saving..." : "Save agent limits"}</button>
            </form>
            {account.account_type === "live" && readiness && (
              <div className={`readiness-card ${readiness.ready ? "ready" : "blocked"}`}>
                <div className="readiness-heading">
                  <strong>
                    {readiness.ready
                      ? "Live trading setup is complete"
                      : "Live trading is not ready yet"}
                  </strong>
                  <button type="button" className="button subtle small" disabled={busy} onClick={() => void loadReadiness()}>
                    Re-check
                  </button>
                </div>
                <ul>
                  {readiness.checks.map((check) => (
                    <li key={check.id} className={check.status}>
                      <span className="readiness-dot" aria-hidden="true" />
                      <div>
                        <strong>{check.label}</strong>
                        <span>{check.detail}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="analysis-actions">
              <button type="button" className="button subtle" disabled={busy || marketsLoading || !online} onClick={() => void runAnalysis()}>
                <TrendingUp size={15} /> Run agent team scan
              </button>
              {account.account_type === "demo" && (
                <button type="button" className="button primary" disabled={busy || marketsLoading || !demoAgentsEnabled || !online} onClick={() => void runDemoAutomation()}>
                  <Shield size={15} /> Run demo agent cycle
                </button>
              )}
              {account.account_type === "live" && (
                <button type="button" className="button primary" disabled={busy || marketsLoading || !liveAgentsEnabled || !profitTarget || !dailyLossLimit || !online} onClick={() => void runLiveAutomation()}>
                  <Shield size={15} /> Run live agent cycle
                </button>
              )}
            </div>
            {agentRun && (
              <div className="agent-reports">
                <div className="agent-run-heading"><strong>Run #{agentRun.id} · {agentRun.decision.toUpperCase()}</strong><span>{new Date(agentRun.created_at).toLocaleString()}</span></div>
                {agentRun.agents.map((agent) => (
                  <article className="agent-report" key={agent.name}>
                    <div><strong>{agent.name}</strong><span>{agent.role}</span></div>
                    <span className={`agent-status ${agent.status}`}>{agent.status}</span>
                    <p>{agent.summary}</p>
                  </article>
                ))}
              </div>
            )}
          </section>
          <section className="panel trade-panel">
            <div className="panel-heading"><div><div className="eyebrow">NEW CONTRACT</div><h2>Place a trade</h2><p>Choose the contract settings and review them before submitting.</p></div><button className="button subtle small" onClick={() => void disconnectAccount()}><Trash2 size={15} /> Disconnect</button></div>
            {account.account_type === "live" && <div className="live-banner"><ShieldAlert size={17} /><span><strong>Live account.</strong> Trades use real funds and can lose the full stake. The agent team only trades live when you enable live execution on the agent desk.</span></div>}
            {analysis && (
              <div className={`analysis-card ${analysis.recommendation}`}>
                <div><span>PROBABILITY</span><strong>{(Number(analysis.probability) * 100).toFixed(1)}%</strong></div>
                <div><span>EXPECTED VALUE</span><strong>{formatMoney(analysis.ev, account.currency)}</strong></div>
                <div><span>CONFIDENCE</span><strong>{analysis.confidence}%</strong></div>
                <div><span>PAYOUT</span><strong>{formatMoney(analysis.payout, account.currency)}</strong></div>
                <div><span>SAMPLE</span><strong>{analysis.sample_size} ticks</strong></div>
                <div><span>REGIME</span><strong>{analysis.volatility_regime}</strong></div>
                <div>
                  <span>HORIZON</span>
                  <strong>
                    {analysis.duration} {analysis.duration_unit}
                    {analysis.selected_horizon ? " (auto)" : ""}
                  </strong>
                </div>
                <div>
                  <span>SYMBOL PRIOR</span>
                  <strong>{analysis.prior_wins}W / {analysis.prior_losses}L</strong>
                </div>
              </div>
            )}
            {analysis && analysis.horizon_scan.length > 0 && (
              <div className="horizon-scan">
                <span>EXPECTED VALUE PER TICK HORIZON</span>
                <table>
                  <thead>
                    <tr>
                      <th>Horizon</th>
                      <th>Probability</th>
                      <th>EV / stake</th>
                      <th>Sample</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analysis.horizon_scan.map((option) => (
                      <tr
                        key={option.duration}
                        className={option.duration === analysis.duration ? "selected" : undefined}
                      >
                        <td>{option.duration} ticks</td>
                        <td>{(Number(option.probability) * 100).toFixed(1)}%</td>
                        <td>{Number(option.ev).toFixed(4)}</td>
                        <td>{option.sample_size}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <form className="trade-form" onSubmit={placeTrade}>
              <label>
                Market
                <select
                  value={symbol}
                  onChange={(event) => setSymbol(event.target.value)}
                  disabled={marketsLoading || markets.length === 0}
                  required
                >
                  {marketsLoading && <option value="">Loading live markets...</option>}
                  {!marketsLoading && markets.length === 0 && <option value="">No markets available</option>}
                  {!marketsLoading && marketGroups.map((group) => (
                    <optgroup key={group.name} label={group.name}>
                      {group.submarkets.flatMap((submarket) =>
                        submarket.markets.map((market) => (
                          <option key={market.symbol} value={market.symbol}>
                            {submarket.name === group.name
                              ? market.display_name
                              : `${submarket.name} · ${market.display_name}`}
                            {market.exchange_is_open ? "" : " — Closed"}
                          </option>
                        )),
                      )}
                    </optgroup>
                  ))}
                </select>
              </label>
              <label>Contract<select value={contractType} onChange={(e) => setContractType(e.target.value as "CALL" | "PUT")}><option value="CALL">Rise (CALL)</option><option value="PUT">Fall (PUT)</option></select></label>
              <label>Stake ({account.currency})<input type="number" min={minimumStake} step="0.01" value={stake} onChange={(e) => setStake(e.target.value)} required /></label>
              <label>Duration<input type="number" min="1" max="365" value={duration} onChange={(e) => setDuration(e.target.value)} required /></label>
              <label className="auto-horizon">
                <span>Horizon</span>
                <span className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={autoHorizon && durationUnit === "t"}
                    disabled={durationUnit !== "t"}
                    onChange={(e) => setAutoHorizon(e.target.checked)}
                  />
                  Pick the best tick horizon
                </span>
              </label>
              <label>Unit<select value={durationUnit} onChange={(e) => setDurationUnit(e.target.value)}><option value="t">Ticks</option><option value="s">Seconds</option><option value="m">Minutes</option><option value="h">Hours</option><option value="d">Days</option></select></label>
              <button
                className="button primary trade-submit"
                disabled={busy || tradingBlocked}
                title={tradingBlocked ? "Trading needs a live connection and verified account data." : undefined}
              >
                {busy ? "Submitting..." : !online ? "Offline — trading disabled" : tradingBlocked ? "Trading disabled" : account.account_type === "live" ? "Review & place live trade" : "Place demo trade"} <ArrowUpRight size={16} />
              </button>
            </form>
            <div className="inline-help"><Shield size={15} /> Maximum stake is enforced by the server in the account currency.</div>
            <div className="quant-tools">
              <button className="button subtle small" disabled={busy} onClick={() => void runBacktest()}>
                <Activity size={15} /> Walk-forward backtest
              </button>
              <button className="button subtle small" disabled={busy} onClick={() => void loadCalibration()}>
                <Target size={15} /> Symbol calibration
              </button>
              {calibration.length > 0 && (
                <div className="backtest-card calibration">
                  <span>CALIBRATION · {calibration.length} symbols with settled trades</span>
                  <table>
                    <thead>
                      <tr>
                        <th>Symbol</th>
                        <th>W / L</th>
                        <th>Prior mean</th>
                      </tr>
                    </thead>
                    <tbody>
                      {calibration.map((row) => (
                        <tr key={row.symbol}>
                          <td>{row.symbol}</td>
                          <td>{row.wins} / {row.losses}</td>
                          <td>{(row.mean * 100).toFixed(1)}%</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {backtest && (
                <div className="backtest-card">
                  <span>OUT-OF-SAMPLE · {backtest.ticks} stored ticks</span>
                  <strong>{(Number(backtest.out_of_sample_win_rate) * 100).toFixed(1)}% win rate</strong>
                  <small>
                    {backtest.out_of_sample_trades} trades · ROI/trade {backtest.out_of_sample_roi} · max drawdown {backtest.max_drawdown}
                  </small>
                </div>
              )}
            </div>
          </section>
          </>
        )}

        <section className="panel audit-panel" id="audit">
          <div className="panel-heading"><div><div className="eyebrow">SAFETY</div><h2>Order audit trail</h2><p>Every attempt is recorded, including the ones the gates refused.</p></div><span className="history-count">{audit.length}</span></div>
          {audit.length === 0 ? <div className="empty-state"><div className="empty-icon"><Shield size={20} /></div><strong>No attempts yet</strong><span>Order attempts, rejections and blocked cycles appear here.</span></div> : (
            <div className="table-wrap"><table><thead><tr><th>Time</th><th>Source</th><th>Market</th><th>Stake</th><th>Outcome</th><th>Reason</th></tr></thead><tbody>
              {audit.map((entry) => <tr key={entry.id}><td>{new Date(entry.created_at).toLocaleTimeString()}</td><td>{entry.source}</td><td><strong>{entry.symbol}</strong><small>{entry.account_type}</small></td><td>{formatMoney(entry.stake, entry.currency)}</td><td><span className={`trade-status ${entry.outcome}`}>{entry.outcome}</span></td><td>{entry.reason ?? "—"}</td></tr>)}
            </tbody></table></div>
          )}
        </section>

        <section className="panel venues-panel" id="venues">
          <div className="panel-heading">
            <div>
              <div className="eyebrow">CONNECTIVITY</div>
              <h2>Venues: demo and live</h2>
              <p>Every venue is registered twice. Deriv, Binance and OANDA can place demo orders today; live needs the venue allowlisted by the operator.</p>
            </div>
            <button type="button" className="button subtle" disabled={venuesBusy} onClick={() => void loadVenues(true)}>
              {venuesBusy ? "Probing..." : "Probe egress"}
            </button>
          </div>
          {venues && (
            <div className="table-wrap"><table><thead><tr><th>Venue</th><th>Env</th><th>Host</th><th>Orders</th><th>Credentials</th><th>Egress</th></tr></thead><tbody>
              {venues.map((venue) =>
                venue.environments.map((env, index) => (
                  <tr key={`${venue.id}-${env.mode}`} className={env.mode === "live" ? "venue-row live" : "venue-row"}>
                    <td>{index === 0 ? <><strong>{venue.name}</strong><small>{venue.asset_classes.join(", ")}</small></> : null}</td>
                    <td><span className={`env-badge ${env.mode}`}>{env.mode}</span></td>
                    <td><small>{env.host}</small></td>
                    <td>
                      {env.orders_allowed && env.order_ready ? (
                        <span className="trade-status submitted">enabled</span>
                      ) : env.order_ready ? (
                        <span className="trade-status rejected" title={env.notes}>off</span>
                      ) : (
                        <small>not wired</small>
                      )}
                    </td>
                    <td><small>{env.credentials_present ? "loaded" : env.credentials.join(", ")}</small></td>
                    <td>
                      {env.probe ? (
                        <span className={`venue-probe ${env.probe.reachability}`} title={env.probe.detail}>
                          {env.probe.reachability.replace("_", " ")}
                          <small>{env.probe.http_status ?? "—"} · {env.probe.latency_ms}ms</small>
                        </span>
                      ) : (
                        <small>not probed</small>
                      )}
                    </td>
                  </tr>
                )),
              )}
            </tbody></table></div>
          )}
          {!venues && <div className="empty-state"><strong>Venue list unavailable</strong><span>Sign in again or reload the page.</span></div>}
          <p className="venue-footnote">
            Demo orders need <code>VENUE_ORDERS_ENABLED=true</code>; live orders additionally need the venue in
            <code>VENUE_LIVE_ENABLED</code>. A 451 or 403 means the request reached the venue and your datacentre range was refused.
            Run <code>scripts/check_egress.sh</code> on the API host for the same view from the shell.
          </p>
        </section>

        <ConnectionsPanel venues={venues} />

        <PlatformPanel />
        <InstallManager />

        <section className="panel catalogue-panel" id="providers">
          <div className="panel-heading">
            <div>
              <div className="eyebrow">CONNECTIONS</div>
              <h2>Provider catalogue</h2>
              <p>
                What each provider offers, what Deriv4 can actually do with it today, and what is missing.
                A catalogued provider is not a working connection — the status column says which it is.
              </p>
            </div>
            <select value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)}>
              <option value="all">All categories</option>
              <option value="exchange">Exchanges</option>
              <option value="broker">Brokers</option>
              <option value="terminal">Terminals</option>
              <option value="market">Other markets</option>
            </select>
          </div>
          {catalogue ? (
            <div className="table-wrap"><table><thead><tr><th>Provider</th><th>Methods</th><th>Enabled here</th><th>Status</th><th>Links</th></tr></thead><tbody>
              {catalogue.providers
                .filter((row) => categoryFilter === "all" || row.category === categoryFilter)
                .map((row) => (
                  <tr key={row.id}>
                    <td><strong>{row.name}</strong><small>{row.category}{row.country ? ` · ${row.country}` : ""}</small></td>
                    <td><small>{row.methods.join(", ")}</small></td>
                    <td><small>{row.enabled_modes.join(", ") || "—"}</small></td>
                    <td><span className={`provider-status ${row.status.toLowerCase()}`}>{row.status}</span></td>
                    <td>
                      <a href={row.official_url} target="_blank" rel="noreferrer noopener">site</a>
                      {row.api_docs && <a href={row.api_docs} target="_blank" rel="noreferrer noopener">docs</a>}
                    </td>
                  </tr>
                ))}
            </tbody></table></div>
          ) : (
            <div className="empty-state"><strong>Catalogue unavailable</strong><span>Sign in again or reload the page.</span></div>
          )}
          <p className="venue-footnote">
            {catalogue
              ? `${catalogue.providers.length} providers: ` +
                Object.entries(catalogue.categories).map(([k, v]) => `${v} ${k}`).join(", ") +
                ". Trading modes are only enabled where an adapter ships; everything else is MANUAL_ONLY."
              : "No catalogue loaded."}
          </p>
        </section>

        <section className="panel history-panel" id="history">
          <div className="panel-heading history-heading"><div><div className="eyebrow">ACTIVITY</div><h2>Recent contracts</h2></div><span className="history-count">{tradesKnown ? `${trades.length} / 50` : "unavailable"}</span></div>
          {!tradesKnown ? (
            <div className="empty-state" role="status"><div className="empty-icon"><ShieldAlert size={20} /></div><strong>Contract history unavailable</strong><span>{integrity.trades?.[0] ?? "The list could not be verified."}</span></div>
          ) : trades.length === 0 ? <div className="empty-state"><div className="empty-icon"><ArrowDownToLine size={20} /></div><strong>No contracts yet</strong><span>Your recent Deriv contracts will appear here.</span></div> : (
            <div className="table-wrap"><table><thead><tr><th>Market</th><th>Contract</th><th>Stake</th><th>Duration</th><th>Status</th><th>Profit / loss</th><th>Placed</th></tr></thead><tbody>
              {trades.map((trade) => <tr key={trade.id}><td><strong>{trade.symbol}</strong><small>#{trade.contract_id ?? "—"}</small></td><td>{trade.contract_type === "CALL" ? "Rise" : "Fall"}</td><td>{formatMoney(trade.stake, trade.currency)}</td><td>{durationLabel(trade.duration, trade.duration_unit)}</td><td><span className={`trade-status ${trade.status}`}>{trade.status}</span></td><td className={Number(trade.profit) > 0 ? "positive" : Number(trade.profit) < 0 ? "negative" : ""}>{formatMoney(trade.profit, trade.currency)}</td><td>{new Date(trade.created_at).toLocaleString()}</td></tr>)}
            </tbody></table></div>
          )}
        </section>
        <footer className="page-footer"><span>DERIV4 · BUILD WITH RISK AWARENESS</span><span>Trading carries risk. Past performance does not predict future results.</span></footer>
      </main>
    </div>
  );
}

function ShieldCheckIcon() {
  return <Shield size={15} />;
}
