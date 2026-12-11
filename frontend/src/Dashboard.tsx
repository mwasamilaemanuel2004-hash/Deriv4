import { useCallback, useEffect, useState } from "react";
import {
  Activity, ArrowDownToLine, ArrowUpRight, CircleHelp, LogOut, RefreshCw, Shield,
  ShieldAlert, Trash2, TrendingUp, Wallet,
} from "lucide-react";
import { api, ApiError, type Account, type Trade, type User } from "./api";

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
              <button className="button primary" disabled={busy || !token}>{busy ? "Connecting..." : "Connect account"} <ArrowUpRight size={16} /></button>
            </form>
            <div className="inline-help"><CircleHelp size={15} /> Tokens are encrypted in the database, never returned to the browser, and can be removed here at any time.</div>
          </section>
        ) : (
          <section className="panel trade-panel">
            <div className="panel-heading"><div><div className="eyebrow">NEW CONTRACT</div><h2>Place a trade</h2><p>Choose the contract settings and review them before submitting.</p></div><button className="button subtle small" onClick={() => void disconnectAccount()}><Trash2 size={15} /> Disconnect</button></div>
            {account.account_type === "live" && <div className="live-banner"><ShieldAlert size={17} /><span><strong>Live account.</strong> Trades use real funds and can lose the full stake.</span></div>}
            <form className="trade-form" onSubmit={placeTrade}>
              <label>Market symbol<input value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} pattern="[A-Z0-9_]{2,32}" required /></label>
              <label>Contract<select value={contractType} onChange={(e) => setContractType(e.target.value as "CALL" | "PUT")}><option value="CALL">Rise (CALL)</option><option value="PUT">Fall (PUT)</option></select></label>
              <label>Stake ({account.currency})<input type="number" min="0.01" step="0.01" value={stake} onChange={(e) => setStake(e.target.value)} required /></label>
              <label>Duration<input type="number" min="1" max="365" value={duration} onChange={(e) => setDuration(e.target.value)} required /></label>
              <label>Unit<select value={durationUnit} onChange={(e) => setDurationUnit(e.target.value)}><option value="t">Ticks</option><option value="s">Seconds</option><option value="m">Minutes</option><option value="h">Hours</option><option value="d">Days</option></select></label>
              <button className="button primary trade-submit" disabled={busy}>{busy ? "Submitting..." : account.account_type === "live" ? "Review & place live trade" : "Place demo trade"} <ArrowUpRight size={16} /></button>
            </form>
            <div className="inline-help"><Shield size={15} /> Maximum stake is enforced by the server in the account currency.</div>
          </section>
        )}

        <section className="panel history-panel" id="history">
          <div className="panel-heading history-heading"><div><div className="eyebrow">ACTIVITY</div><h2>Recent contracts</h2></div><span className="history-count">{trades.length} / 50</span></div>
          {trades.length === 0 ? <div className="empty-state"><div className="empty-icon"><ArrowDownToLine size={20} /></div><strong>No contracts yet</strong><span>Your recent Deriv contracts will appear here.</span></div> : (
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
