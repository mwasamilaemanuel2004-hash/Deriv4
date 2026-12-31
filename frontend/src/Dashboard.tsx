import { useCallback, useEffect, useState } from "react";
import { Activity, ArrowDownToLine, ArrowUpRight, CircleHelp, Gauge, Link2, LogOut, RefreshCw, Shield, ShieldAlert, Trash2, TrendingUp, Wallet, Building2 } from "lucide-react";
import {
  api, ApiError, type Account, type AgentRun, type AgentSettings, type Market, type Trade, type TradeAnalysis,
  type User,
} from "./api";
import { IntelligencePanel } from "./IntelligencePanel";
import { OperationsPanel } from "./OperationsPanel";
import { ResearchPanel } from "./ResearchPanel";
import { ExecutionPanel } from "./ExecutionPanel";
import { SuperAgentPanel } from "./SuperAgentPanel";
import { SystemPanel } from "./SystemPanel";
import { AppearancePanel } from "./AppearancePanel";
import { AdminPanel } from "./AdminPanel";
import { AgentsPanel } from "./AgentsPanel";
import { SecurityPanel } from "./SecurityPanel";
import { CapitalPanel } from "./CapitalPanel";
import { ValidationPanel } from "./ValidationPanel";
import { ConnectionsPanel } from "./ConnectionsPanel";
import { RiskPanel } from "./RiskPanel";
import { StocksPanel } from "./StocksPanel";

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

  const refresh = useCallback(async (quiet = false) => {
    if (!quiet) setRefreshing(true);
    try {
      const [nextAccount, nextTrades] = await Promise.all([
        api<Account>("/account").catch((reason: unknown) => {
          if (reason instanceof ApiError && reason.status === 404) return null;
          throw reason;
        }),
        api<Trade[]>("/trades"),
      ]);
      setAccount(nextAccount);
      setTrades(nextTrades);
      setError("");
    } catch (reason) {
      if (!quiet) setError(reason instanceof Error ? reason.message : "Could not refresh data.");
    } finally {
      if (!quiet) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(true), 20_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    api<Market[]>("/markets")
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
        setError(reason instanceof Error ? reason.message : "Could not load available markets.");
      })
      .finally(() => setMarketsLoading(false));
  }, []);

  useEffect(() => {
    api<AgentSettings>("/agents/settings")
      .then((settings) => {
        setProfitTarget(settings.daily_profit_target ?? "1");
        setDailyLossLimit(settings.daily_loss_limit ?? "1");
        setDemoAgentsEnabled(settings.demo_automation_enabled);
      })
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : "Could not load agent settings.");
      });
  }, []);

  const marketGroups = markets.reduce<Map<string, Map<string, Market[]>>>((groups, market) => {
    if (!groups.has(market.market_name)) groups.set(market.market_name, new Map());
    const submarkets = groups.get(market.market_name)!;
    if (!submarkets.has(market.submarket_name)) submarkets.set(market.submarket_name, []);
    submarkets.get(market.submarket_name)!.push(market);
    return groups;
  }, new Map());

  async function connectAccount(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const connected = await api<Account>("/account", {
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
      const nextRun = await api<AgentRun>("/agents/scan", {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          stake: Number(stake),
          duration: Number(duration),
          duration_unit: durationUnit,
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
      const nextRun = await api<AgentRun>("/agents/demo-cycle", {
        method: "POST",
        body: JSON.stringify({
          symbol,
          contract_type: contractType,
          stake,
          duration: Number(duration),
          duration_unit: durationUnit,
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

  async function saveAgentSettings(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const saved = await api<AgentSettings>("/agents/settings", {
        method: "PUT",
        body: JSON.stringify({
          daily_profit_target: profitTarget,
          daily_loss_limit: dailyLossLimit,
          demo_automation_enabled: demoAgentsEnabled,
        }),
      });
      setProfitTarget(saved.daily_profit_target ?? profitTarget);
      setDailyLossLimit(saved.daily_loss_limit ?? dailyLossLimit);
      setDemoAgentsEnabled(saved.demo_automation_enabled);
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
      await api<Trade>("/trades", {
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
        <a className="nav-item" href="#connections"><Link2 size={17} /> Connections</a>
        <a className="nav-item" href="#stocks"><Building2 size={17} /> Stocks</a>
        <a className="nav-item" href="#history"><TrendingUp size={17} /> Trade history</a>
        <a className="nav-item" href="#operations"><Gauge size={17} /> Operations</a>
        <a className="nav-item" href="#system"><Activity size={17} /> System status</a>
        <a className="nav-item" href="#agents"><Activity size={17} /> Agent runtime</a>
        <a className="nav-item" href="#security"><Activity size={17} /> Security</a>
        <a className="nav-item" href="#appearance"><Activity size={17} /> Appearance</a>
        <div className="sidebar-bottom">
          <div className="sidebar-safety"><ShieldCheckIcon /><span>Account tokens are encrypted at rest.</span></div>
          <div className="user-row"><div className="avatar">{user.email.slice(0, 1).toUpperCase()}</div><div className="user-meta"><strong>{user.email}</strong><span>Deriv4 member</span></div><button className="icon-button" title="Sign out" onClick={onLogout}><LogOut size={17} /></button></div>
        </div>
      </aside>

      <main className="main-content" id="overview">
        <header className="topbar">
          <div><div className="eyebrow">TRADING WORKSPACE</div><h1>Overview</h1></div>
          <div className="topbar-actions"><span className={`connection-pill ${account ? "connected" : ""}`}><span className="status-dot" />{account ? `${account.account_type.toUpperCase()} · ${account.login_id}` : "No account connected"}</span><button className="icon-button refresh-btn" title="Refresh" disabled={refreshing} onClick={() => void refresh()}><RefreshCw size={17} className={refreshing ? "spin" : ""} /></button></div>
        </header>

        {error && <div className="notice error"><ShieldAlert size={18} />{error}<button className="notice-close" onClick={() => setError("")}>×</button></div>}
        {notice && <div className="notice success">{notice}<button className="notice-close" onClick={() => setNotice("")}>×</button></div>}

        <section className="stats-grid">
          <article className="stat-card balance-card"><div className="stat-heading"><span>ACCOUNT BALANCE</span><Wallet size={17} /></div><div className="stat-value">{account ? formatMoney(account.balance, account.currency) : "—"}</div><div className="stat-foot">{account ? `${account.account_type === "demo" ? "Demo" : "Live"} account · ${account.currency}` : "Connect an account to see balance"}</div></article>
          <article className="stat-card"><div className="stat-heading"><span>OPEN CONTRACTS</span><Activity size={17} /></div><div className="stat-value">{openCount.toString().padStart(2, "0")}</div><div className="stat-foot">Contracts currently in progress</div></article>
          <article className="stat-card"><div className="stat-heading"><span>SETTLED P/L</span><ArrowUpRight size={17} /></div><div className={`stat-value ${totalProfit > 0 ? "positive" : totalProfit < 0 ? "negative" : ""}`}>{formatMoney(totalProfit, account?.currency ?? "USD")}</div><div className="stat-foot">From settled contracts in recent history</div></article>
        </section>

        {!account ? (
          <section className="panel connect-panel">
            <div className="panel-heading"><div><div className="eyebrow">GET STARTED</div><h2>Connect your Deriv account</h2><p>Paste a Deriv API token. Create one in Deriv account settings with the permissions you need.</p></div><div className="panel-icon"><Shield size={22} /></div></div>
            <form className="connect-form" onSubmit={connectAccount}>
              <label>Account mode<select value={accountType} onChange={(e) => setAccountType(e.target.value as "demo" | "live")}><option value="demo">Demo account — virtual funds</option><option value="live">Live account — real funds</option></select></label>
              <label>Deriv API token<input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="Paste your API token" required /></label>
              <button className="button primary" aria-busy={busy} disabled={busy || !token}>{busy ? "Connecting..." : "Connect account"} <ArrowUpRight size={16} /></button>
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
                <div className="agent-live-policy"><ShieldAlert size={15} /> Live agents analyze and signal only; orders stay manual.</div>
              )}
              <button className="button subtle" aria-busy={busy} disabled={busy}>{busy ? "Saving..." : "Save agent limits"}</button>
            </form>
            <div className="analysis-actions">
              <button type="button" className="button subtle" disabled={busy || marketsLoading} onClick={() => void runAnalysis()}>
                <TrendingUp size={15} /> Run agent team scan
              </button>
              {account.account_type === "demo" && (
                <button type="button" className="button primary" disabled={busy || marketsLoading || !demoAgentsEnabled} onClick={() => void runDemoAutomation()}>
                  <Shield size={15} /> Run demo agent cycle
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
            {account.account_type === "live" && <div className="live-banner"><ShieldAlert size={17} /><span><strong>Live account.</strong> Trades use real funds and can lose the full stake. The agent team cannot submit live orders.</span></div>}
            {analysis && (
              <div className={`analysis-card ${analysis.recommendation}`}>
                <div><span>PROBABILITY</span><strong>{(Number(analysis.probability) * 100).toFixed(1)}%</strong></div>
                <div><span>EXPECTED VALUE</span><strong>{formatMoney(analysis.ev, account.currency)}</strong></div>
                <div><span>CONFIDENCE</span><strong>{analysis.confidence}%</strong></div>
                <div><span>PAYOUT</span><strong>{formatMoney(analysis.payout, account.currency)}</strong></div>
                <div><span>SAMPLE</span><strong>{analysis.sample_size} ticks</strong></div>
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
                  {!marketsLoading && Array.from(marketGroups.entries()).map(([marketName, submarkets]) =>
                    <optgroup key={marketName} label={marketName}>
                      {Array.from(submarkets.entries()).map(([submarketName, items]) =>
                        items.map((market) =>
                          <option key={market.symbol} value={market.symbol}>
                            {submarketName === marketName ? market.display_name : `${submarketName} · ${market.display_name}`}
                            {market.exchange_is_open ? "" : " — Closed"}
                          </option>
                        )
                      )}
                    </optgroup>
                  )}
                </select>
              </label>
              <label>Contract<select value={contractType} onChange={(e) => setContractType(e.target.value as "CALL" | "PUT")}><option value="CALL">Rise (CALL)</option><option value="PUT">Fall (PUT)</option></select></label>
              <label>Stake ({account.currency})<input type="number" min={minimumStake} step="0.01" value={stake} onChange={(e) => setStake(e.target.value)} required /></label>
              <label>Duration<input type="number" min="1" max="365" value={duration} onChange={(e) => setDuration(e.target.value)} required /></label>
              <label>Unit<select value={durationUnit} onChange={(e) => setDurationUnit(e.target.value)}><option value="t">Ticks</option><option value="s">Seconds</option><option value="m">Minutes</option><option value="h">Hours</option><option value="d">Days</option></select></label>
              <button className="button primary trade-submit" aria-busy={busy} disabled={busy}>{busy ? "Submitting..." : account.account_type === "live" ? "Review & place live trade" : "Place demo trade"} <ArrowUpRight size={16} /></button>
            </form>
            <div className="inline-help"><Shield size={15} /> Maximum stake is enforced by the server in the account currency.</div>
          </section>
          </>
        )}

        <section className="panel history-panel" id="history">
          <div className="panel-heading history-heading"><div><div className="eyebrow">ACTIVITY</div><h2>Recent contracts</h2></div><span className="history-count">{trades.length} / 50</span></div>
          {trades.length === 0 ? <div className="empty-state"><div className="empty-icon"><ArrowDownToLine size={20} /></div><strong>No contracts yet</strong><span>Your recent Deriv contracts will appear here.</span></div> : (
            <div className="table-wrap"><table><thead><tr><th>Market</th><th>Contract</th><th>Stake</th><th>Duration</th><th>Status</th><th>Profit / loss</th><th>Placed</th></tr></thead><tbody>
              {trades.map((trade) => <tr key={trade.id}><td><strong>{trade.symbol}</strong><small>#{trade.contract_id ?? "—"}</small></td><td>{trade.contract_type === "CALL" ? "Rise" : "Fall"}</td><td>{formatMoney(trade.stake, trade.currency)}</td><td>{durationLabel(trade.duration, trade.duration_unit)}</td><td><span className={`trade-status ${trade.status}`}>{trade.status}</span></td><td className={Number(trade.profit) > 0 ? "positive" : Number(trade.profit) < 0 ? "negative" : ""}>{formatMoney(trade.profit, trade.currency)}</td><td>{new Date(trade.created_at).toLocaleString()}</td></tr>)}
            </tbody></table></div>
          )}
        </section>
        <ConnectionsPanel />
        <div id="risk"><RiskPanel /></div>
        <StocksPanel />
        <ResearchPanel />
        <ValidationPanel />
        <OperationsPanel />
        <IntelligencePanel />
        <SuperAgentPanel />
        <ExecutionPanel />
        <CapitalPanel />
        <SystemPanel />
        <div id="agents"><AgentsPanel /></div>
        <div id="security"><SecurityPanel /></div>
        <AdminWorkspace />
        <div id="appearance"><AppearancePanel /></div>
        <footer className="page-footer"><span>DERIV4 · BUILD WITH RISK AWARENESS</span><span>Trading carries risk. Past performance does not predict future results.</span></footer>
      </main>
    </div>
  );
}

function ShieldCheckIcon() {
  return <Shield size={15} />;
}

/**
 * Administration is rendered only for an account that holds ``admin.users``.
 * The server enforces the permission; this only keeps the workspace out of the
 * way of everyone else.
 */
function AdminWorkspace() {
  const [allowed, setAllowed] = useState<boolean | null>(null);

  useEffect(() => {
    api<{ permissions: string[] }>("/auth/access")
      .then((access) => setAllowed(access.permissions.includes("admin.users")))
      .catch(() => setAllowed(false));
  }, []);

  if (!allowed) return null;
  return (
    <div id="admin">
      <AdminPanel />
    </div>
  );
}
