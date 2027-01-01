import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { KeyRound, Link2, PlugZap, ShieldAlert, Trash2 } from "lucide-react";
import { api } from "./api";

/**
 * Universal Trading Connections Center.
 *
 * The provider list, the credential fields and the permission options all come from the
 * server catalogue, so a venue appears here only when the backend can actually reach it.
 * A venue without an adapter is shown with the method it needs and what blocks it, and
 * has no form: asking for an API key we cannot use would be a lie.
 */

interface CredentialField {
  name: string;
  label: string;
  secret: boolean;
  hint: string;
}

interface ConnectionMethodInfo {
  status: "IMPLEMENTED" | "NOT_IMPLEMENTED" | "UNAVAILABLE" | string;
  detail: string;
}

interface Provider {
  venue: string;
  title: string;
  category: string;
  division: string;
  environments: string[];
  implemented: boolean;
  supports_orders: boolean;
  execution_adapter: boolean;
  supports_position_close: boolean;
  keyless_market_data: boolean;
  credential_mode: string | null;
  credential_mode_description: string;
  credential_fields: CredentialField[];
  permission_modes: string[];
  required_method: string;
  blocker: string;
  documentation: string;
  notes: string;
  connection_methods: Record<string, ConnectionMethodInfo>;
}

interface LiveReadiness {
  state: string;
  blocking_gates: string[];
  activation: { active: boolean };
}

interface Connection {
  connection_id: number;
  label: string;
  venue: string;
  title: string;
  category: string;
  environment: string;
  status: string;
  credential_hint: string;
  account_id: string | null;
  trading_account_id: number | null;
  currency: string | null;
  balances: { asset: string; free: string; locked: string }[];
  account_details?: Record<string, string | number | boolean>;
  can_trade: boolean;
  can_withdraw: boolean;
  permission: string;
  supports_orders: boolean;
  implemented: boolean;
  blocker: string;
  last_verified_at: string | null;
  last_error: string | null;
  notes: string;
}

const CATEGORY_ORDER = ["crypto", "forex", "terminal", "derivative", "other"];
const CATEGORY_LABEL: Record<string, string> = {
  crypto: "Crypto exchanges",
  forex: "Forex brokers",
  terminal: "Trading terminals",
  derivative: "Derivatives platforms",
  other: "Other",
};

const ACCOUNT_DETAIL_LABEL: Record<string, string> = {
  balance: "Balance",
  equity: "Equity",
  margin: "Used margin",
  free_margin: "Free margin",
};

const PERMISSION_LABEL: Record<string, string> = {
  READ_ONLY: "Read only — balances and market data",
  READ_TRADE: "Read + trading — open, close and cancel orders",
  FULL_TRADING: "Full trading — also manage strategies and bots",
};

const STATUS_LABEL: Record<string, string> = {
  connected: "Verified",
  configured: "Stored, not verified",
  unverified: "Unverified",
  stale: "Stale",
  degraded: "Degraded",
  revoked: "Credential rejected",
  disconnected: "Disconnected",
};

function statusTone(status: string) {
  if (status === "connected") return "positive";
  if (status === "revoked" || status === "degraded") return "negative";
  if (status === "stale") return "warning";
  return "muted";
}

export function ConnectionsPanel() {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedConnectionId, setSelectedConnectionId] = useState<number | null>(null);
  const [label, setLabel] = useState("primary");
  const [liveReadiness, setLiveReadiness] = useState<LiveReadiness | null>(null);
  const [liveConfirm, setLiveConfirm] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [environment, setEnvironment] = useState("demo");
  const [permission, setPermission] = useState("READ_ONLY");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const load = useCallback(async () => {
    const [catalogue, stored] = await Promise.all([
      api<Provider[]>("/connections/catalogue"),
      api<Connection[]>("/connections"),
    ]);
    setProviders(catalogue);
    setConnections(stored);
  }, []);

  useEffect(() => {
    load().catch(() => setNotice({ tone: "error", text: "The connection catalogue could not be loaded." }));
  }, [load]);

  const grouped = useMemo(() => {
    const byCategory = new Map<string, Provider[]>();
    for (const provider of providers) {
      const list = byCategory.get(provider.category) ?? [];
      list.push(provider);
      byCategory.set(provider.category, list);
    }
    return CATEGORY_ORDER.filter((category) => byCategory.has(category)).map((category) => ({
      category,
      label: CATEGORY_LABEL[category] ?? category,
      providers: byCategory.get(category) ?? [],
    }));
  }, [providers]);

  const active = providers.find((provider) => provider.venue === selected) ?? null;
  const storedConnections = connections.filter(
    (connection) => connection.venue === selected && connection.environment === environment,
  );
  const stored =
    storedConnections.find((connection) => connection.connection_id === selectedConnectionId) ??
    storedConnections[0] ??
    null;

  useEffect(() => {
    setLiveConfirm("");
    if (!active || !stored) {
      setLiveReadiness(null);
      return;
    }
    let current = true;
    api<LiveReadiness>(
      `/connections/${active.venue}/${environment}/live-readiness?connection_id=${stored.connection_id}`,
    )
      .then((result) => {
        if (current) {
          setLiveReadiness(
            result && typeof result.state === "string" && result.activation ? result : null,
          );
        }
      })
      .catch(() => {
        if (current) setLiveReadiness(null);
      });
    return () => {
      current = false;
    };
  }, [active?.venue, environment, stored?.connection_id]);

  function choose(provider: Provider) {
    setSelected(provider.venue);
    setValues({});
    const nextEnvironment = provider.environments.includes("demo") ? "demo" : provider.environments[0];
    setEnvironment(nextEnvironment);
    const existing = connections.find(
      (connection) => connection.venue === provider.venue && connection.environment === nextEnvironment,
    );
    setSelectedConnectionId(existing?.connection_id ?? null);
    setLabel(existing?.label ?? "primary");
    setPermission("READ_ONLY");
    setNotice(null);
  }

  async function connect() {
    if (!active) return;
    setBusy(true);
    setNotice(null);
    try {
      const created = await api<Connection>(`/connections`, {
        method: "POST",
        body: JSON.stringify({
          venue: active.venue,
          environment,
          label: label.trim(),
          permission,
          credentials: values,
        }),
      });
      setSelectedConnectionId(created.connection_id ?? null);
      setLabel(created.label ?? label.trim());
      setValues({});
      await load();
      setNotice({
        tone: "success",
        text: `${active.title} credentials are stored encrypted. Verify to confirm the venue accepts them.`,
      });
    } catch (reason) {
      setNotice({ tone: "error", text: reason instanceof Error ? reason.message : "The credentials were not stored." });
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    if (!active) return;
    setBusy(true);
    setNotice(null);
    try {
      if (!stored) return;
      const view = await api<Connection>(
        `/connections/${active.venue}/${environment}/verify?label=${encodeURIComponent(stored.label)}`,
        { method: "POST" },
      );
      await load();
      setNotice({
        tone: view.status === "connected" ? "success" : "error",
        text:
          view.status === "connected"
            ? `${active.title} answered with ${view.balances.length} balance line(s).`
            : `${active.title} did not verify: ${view.last_error ?? view.status}.`,
      });
    } catch (reason) {
      setNotice({ tone: "error", text: reason instanceof Error ? reason.message : "Verification could not run." });
    } finally {
      setBusy(false);
    }
  }

  async function checkHealth() {
    if (!stored) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await api<{ status: string }>(
        `/connections/${active?.venue}/${environment}/health/check?connection_id=${stored.connection_id}`,
        { method: "POST" },
      );
      await load();
      const readiness = await api<LiveReadiness>(
        `/connections/${active?.venue}/${environment}/live-readiness?connection_id=${stored.connection_id}`,
      );
      setLiveReadiness(
        readiness && typeof readiness.state === "string" && readiness.activation ? readiness : null,
      );
      setNotice({
        tone: result.status === "CONNECTED" ? "success" : "error",
        text: `Connection #${stored.connection_id} health: ${result.status}.`,
      });
    } catch (reason) {
      setNotice({
        tone: "error",
        text: reason instanceof Error ? reason.message : "Connection health check could not run.",
      });
    } finally {
      setBusy(false);
    }
  }

  async function activateLive() {
    if (!active || !stored) return;
    const expected = `LIVE:${active.venue}:${environment}`;
    if (liveConfirm !== expected) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await api<LiveReadiness>(
        `/connections/${active.venue}/${environment}/live-activation?connection_id=${stored.connection_id}`,
        {
          method: "POST",
          body: JSON.stringify({
            active: true,
            confirm: liveConfirm,
            note: "owner activated this exact connection from Connections Centre",
          }),
        },
      );
      setLiveReadiness(result);
      setLiveConfirm("");
      setNotice({ tone: "success", text: `Live activation enabled for connection #${stored.connection_id}.` });
    } catch (reason) {
      setNotice({
        tone: "error",
        text: reason instanceof Error ? reason.message : "Live activation was refused.",
      });
    } finally {
      setBusy(false);
    }
  }

  async function pauseLive() {
    if (!active || !stored) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await api<LiveReadiness>(
        `/connections/${active.venue}/${environment}/live-activation?connection_id=${stored.connection_id}`,
        {
          method: "POST",
          body: JSON.stringify({
            active: false,
            note: "owner paused this exact connection from Connections Centre",
          }),
        },
      );
      setLiveReadiness(result);
      setLiveConfirm("");
      setNotice({ tone: "success", text: `Live activation paused for connection #${stored.connection_id}.` });
    } catch (reason) {
      setNotice({
        tone: "error",
        text: reason instanceof Error ? reason.message : "Live activation could not be paused.",
      });
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    if (!active) return;
    setBusy(true);
    setNotice(null);
    try {
      if (!stored) return;
      await api(
        `/connections/${active.venue}/${environment}?label=${encodeURIComponent(stored.label)}`,
        { method: "DELETE" },
      );
      setSelectedConnectionId(null);
      await load();
      setNotice({ tone: "success", text: `${active.title} credentials were deleted.` });
    } catch (reason) {
      setNotice({ tone: "error", text: reason instanceof Error ? reason.message : "The credentials were not deleted." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" id="connections" aria-labelledby="connections-heading">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">TRADING CONNECTIONS</span>
          <h2 id="connections-heading">Universal connections centre</h2>
          <p>
            One place for every venue you trade: crypto exchanges, forex brokers, terminals and
            derivatives. Credentials are encrypted before storage, never returned to the browser,
            and a connection is only marked verified after the venue itself answers.
          </p>
        </div>
        <div className="panel-icon" aria-hidden="true">
          <Link2 size={18} />
        </div>
      </div>

      {notice && (
        <div className={`notice ${notice.tone}`} role="status">
          {notice.text}
          <button className="notice-close" onClick={() => setNotice(null)} aria-label="Dismiss message">
            ×
          </button>
        </div>
      )}

      <div className="connections-grid">
        {grouped.map((group) => (
          <div key={group.category} className="connections-group">
            <div className="sidebar-label">{group.label.toUpperCase()}</div>
            <div className="connections-providers">
              {group.providers.map((provider) => {
                const connection = connections.find((entry) => entry.venue === provider.venue);
                return (
                  <button
                    key={provider.venue}
                    type="button"
                    className={`provider-chip ${selected === provider.venue ? "selected" : ""} ${
                      provider.implemented ? "" : "unavailable"
                    }`}
                    onClick={() => choose(provider)}
                    aria-pressed={selected === provider.venue}
                  >
                    <span className="provider-name">{provider.title}</span>
                    <span className={`provider-state ${statusTone(connection?.status ?? "")}`}>
                      {provider.implemented
                        ? STATUS_LABEL[connection?.status ?? "disconnected"] ?? connection?.status
                        : "Not available"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {active && (
        <div className="connection-detail">
          <div className="connection-detail-head">
            <div>
              <h3>{active.title}</h3>
              <p className="muted">
                {active.implemented
                  ? active.credential_mode_description
                  : `${active.required_method}. ${active.blocker}`}
              </p>
              {active.implemented && active.blocker && <p className="muted">{active.blocker}</p>}
              <div className="connection-method-evidence">
                <strong>Connection methods</strong>
                <ul>
                  {Object.entries(active.connection_methods ?? {}).map(([method, evidence]) => (
                    <li key={method}>
                      <span>{method}</span>
                      <span>{evidence.status}</span>
                    </li>
                  ))}
                </ul>
              </div>
              {active.implemented && (
                <p className="muted">
                  {active.execution_adapter
                    ? "Execution adapter code is present; verified order submission is still required before live trading."
                    : "No provider-specific execution adapter is implemented."}
                </p>
              )}
            </div>
            {active.documentation && (
              <a className="text-button" href={active.documentation} target="_blank" rel="noreferrer noopener">
                Provider documentation
              </a>
            )}
          </div>

          {!active.implemented ? (
            <div className="live-banner">
              <ShieldAlert size={15} />
              <span>
                This venue is catalogued but cannot be connected yet. No credentials are requested and no
                connection is simulated.
              </span>
            </div>
          ) : (
            <>
              <div className="connection-form">
                <label>
                  Environment
                  <select
                    value={environment}
                    onChange={(event) => {
                      const nextEnvironment = event.target.value;
                      setEnvironment(nextEnvironment);
                      const existing = connections.find(
                        (connection) =>
                          connection.venue === active.venue && connection.environment === nextEnvironment,
                      );
                      setSelectedConnectionId(existing?.connection_id ?? null);
                      setLabel(existing?.label ?? "primary");
                    }}
                  >
                    {active.environments.map((option) => (
                      <option key={option} value={option}>
                        {option === "demo" ? "Demo / testnet" : "Live"}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Connection label
                  <input
                    type="text"
                    maxLength={32}
                    autoComplete="off"
                    value={label}
                    onChange={(event) => setLabel(event.target.value)}
                    placeholder="e.g. primary, scalping, long-term"
                  />
                </label>
                {active.credential_fields.map((field) => (
                  <label key={field.name}>
                    {field.label}
                    <input
                      type={field.secret ? "password" : "text"}
                      autoComplete="off"
                      spellCheck={false}
                      value={values[field.name] ?? ""}
                      placeholder={field.hint || field.label}
                      onChange={(event) => setValues({ ...values, [field.name]: event.target.value })}
                    />
                  </label>
                ))}
                <label>
                  Permission
                  <select value={permission} onChange={(event) => setPermission(event.target.value)}>
                    {active.permission_modes.map((mode) => (
                      <option key={mode} value={mode}>
                        {PERMISSION_LABEL[mode] ?? mode}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="connection-actions">
                <button
                  className="button primary"
                  aria-busy={busy}
                  disabled={
                    busy ||
                    !label.trim() ||
                    active.credential_fields.some((field) => !(values[field.name] ?? "").trim())
                  }
                  onClick={connect}
                >
                  <KeyRound size={15} /> Store credentials
                </button>
                <button className="button subtle" aria-busy={busy} disabled={busy || !stored} onClick={verify}>
                  <PlugZap size={15} /> Verify with venue
                </button>
                <button className="button subtle" aria-busy={busy} disabled={busy || !stored} onClick={checkHealth}>
                  <PlugZap size={15} /> Check connection health
                </button>
                <button className="button danger" aria-busy={busy} disabled={busy || !stored} onClick={disconnect}>
                  <Trash2 size={15} /> Disconnect
                </button>
              </div>

              <p className="inline-help">
                <ShieldAlert size={14} /> Withdrawal and fund-transfer permissions are never requested or granted.
                Trading still passes the risk gate on every order.
              </p>

              {storedConnections.length > 1 && (
                <label className="connection-account-select">
                  Stored account
                  <select
                    value={stored?.connection_id ?? ""}
                    onChange={(event) => {
                      const nextId = Number(event.target.value);
                      const next = storedConnections.find((connection) => connection.connection_id === nextId);
                      setSelectedConnectionId(next?.connection_id ?? null);
                      setLabel(next?.label ?? "primary");
                    }}
                  >
                    {storedConnections.map((connection) => (
                      <option key={connection.connection_id} value={connection.connection_id}>
                        {connection.label} · #{connection.connection_id}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {stored && (
                <div className="connection-status">
                  <div className="kv">
                    <dt>Status</dt>
                    <dd className={statusTone(stored.status)}>{STATUS_LABEL[stored.status] ?? stored.status}</dd>
                    <dt>Credential</dt>
                    <dd>{stored.credential_hint || "stored"}</dd>
                    <dt>Permission</dt>
                    <dd>{stored.permission}</dd>
                    <dt>Account</dt>
                    <dd>{stored.account_id ?? "not reported"}</dd>
                    <dt>Trading account</dt>
                    <dd>{stored.trading_account_id ? `#${stored.trading_account_id}` : "verify connection to create"}</dd>
                    <dt>Trade permission</dt>
                    <dd>{stored.can_trade ? "reported by the venue" : "not reported"}</dd>
                    <dt>Execution adapter</dt>
                    <dd>
                      {active.execution_adapter
                        ? "Code implemented; verified order submission still required"
                        : "Not implemented"}
                    </dd>
                    {Object.entries(stored.account_details ?? {}).map(([key, value]) =>
                      ACCOUNT_DETAIL_LABEL[key] && typeof value === "string" ? (
                        <Fragment key={key}>
                          <dt>{ACCOUNT_DETAIL_LABEL[key]}</dt>
                          <dd>{value}</dd>
                        </Fragment>
                      ) : null,
                    )}
                    <dt>Last verified</dt>
                    <dd>{stored.last_verified_at ?? "never"}</dd>
                    {stored.last_error && (
                      <>
                        <dt>Last error</dt>
                        <dd className="negative">{stored.last_error}</dd>
                      </>
                    )}
                  </div>
                  <div className="live-readiness">
                    <h4>Live trading readiness</h4>
                    <p className="muted">
                      {liveReadiness
                        ? `${liveReadiness.state} · connection #${stored.connection_id}`
                        : "Readiness has not been resolved for this connection yet."}
                    </p>
                    {liveReadiness?.blocking_gates?.length ? (
                      <ul className="muted">
                        {liveReadiness.blocking_gates.map((gate) => (
                          <li key={gate}>{gate}</li>
                        ))}
                      </ul>
                    ) : null}
                    {liveReadiness?.activation?.active ? (
                      <button className="button danger" disabled={busy} onClick={pauseLive}>
                        Pause live trading for this account
                      </button>
                    ) : (
                      <>
                        <label>
                          Type LIVE:{active.venue}:{environment} to activate this account
                          <input
                            value={liveConfirm}
                            onChange={(event) => setLiveConfirm(event.target.value)}
                            autoComplete="off"
                            spellCheck={false}
                          />
                        </label>
                        <button
                          className="button primary"
                          disabled={
                            busy ||
                            liveReadiness?.state !== "LIVE_READY" ||
                            liveConfirm !== `LIVE:${active.venue}:${environment}`
                          }
                          onClick={activateLive}
                        >
                          Activate live trading for this account
                        </button>
                      </>
                    )}
                  </div>
                  {stored.balances.length > 0 ? (
                    <div className="table-scroll">
                      <table>
                        <caption className="visually-hidden">Balances reported by {stored.title}</caption>
                        <thead>
                          <tr>
                            <th scope="col">Asset</th>
                            <th scope="col">Free</th>
                            <th scope="col">Locked</th>
                          </tr>
                        </thead>
                        <tbody>
                          {stored.balances.map((balance) => (
                            <tr key={balance.asset}>
                              <td>{balance.asset}</td>
                              <td>{balance.free}</td>
                              <td>{balance.locked}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="muted">No balances have been reported yet. Verify the connection to read them.</p>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
