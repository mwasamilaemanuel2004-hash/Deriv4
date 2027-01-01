import { useEffect, useState } from "react";
import { Activity, AlertTriangle, ServerCog } from "lucide-react";
import {
  ApiError,
  getArchitecture,
  getIntegrations,
  getMotherBrainTrace,
  getNewsSources,
  getSystemHealth,
  type ArchitectureReport,
  type CapabilityState,
  type IntegrationDescriptor,
  type MotherBrainTrace,
  type NewsSourceStatus,
  type SystemHealth,
} from "./api";

const STATE_LABELS: Record<CapabilityState, string> = {
  implemented: "Implemented",
  tested: "Tested",
  verified: "Verified",
  experimental: "Experimental",
  unverified: "Unverified",
  stale: "Stale",
  disconnected: "Disconnected",
  unavailable: "Unavailable",
};

// The descriptor publishes detailed capability keys; the summary keys are only
// present on the placeholder providers. Resolve the detailed ones so a real
// adapter is never rendered as a blank cell.
const ADAPTER_CAPABILITIES = ["connection", "websocket_connection"] as const;
const MARKET_DATA_CAPABILITIES = ["market_data", "public_market_data", "tick_history"] as const;

function capabilityState(capabilities: Record<string, CapabilityState>, keys: readonly string[]) {
  for (const key of keys) {
    const value = capabilities[key];
    if (value) return value;
  }
  return null;
}

function stateClass(state: string) {
  if (state === "verified" || state === "implemented" || state === "ok") return "ok";
  if (state === "tested") return "info";
  if (state === "experimental" || state === "unverified" || state === "stale" || state === "degraded") {
    return "warn";
  }
  if (state === "unavailable" || state === "disconnected") return "neutral";
  return "bad";
}

export function SystemPanel() {
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [integrations, setIntegrations] = useState<IntegrationDescriptor[]>([]);
  const [architecture, setArchitecture] = useState<ArchitectureReport | null>(null);
  const [newsSources, setNewsSources] = useState<NewsSourceStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);
  const [traceId, setTraceId] = useState("");
  const [trace, setTrace] = useState<MotherBrainTrace | null>(null);
  const [traceError, setTraceError] = useState("");
  const [traceBusy, setTraceBusy] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([getSystemHealth(), getIntegrations(), getArchitecture(), getNewsSources()])
      .then(([nextHealth, nextIntegrations, nextArchitecture, nextNews]) => {
        if (!active) return;
        setHealth(nextHealth);
        setIntegrations(nextIntegrations);
        setArchitecture(nextArchitecture);
        setNewsSources(nextNews.sources);
        setError("");
      })
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
          setRestricted(true);
          return;
        }
        setError(reason instanceof Error ? reason.message : "System status could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  async function loadMotherBrainTrace(event: React.FormEvent) {
    event.preventDefault();
    const value = traceId.trim().toLowerCase();
    if (!/^[0-9a-f]{32}$/.test(value)) {
      setTraceError("Enter the 32-character correlation ID returned by Mother Brain.");
      setTrace(null);
      return;
    }
    setTraceBusy(true);
    setTraceError("");
    setTrace(null);
    try {
      setTrace(await getMotherBrainTrace(value));
    } catch (reason) {
      setTraceError(reason instanceof Error ? reason.message : "Decision trace could not be loaded.");
    } finally {
      setTraceBusy(false);
    }
  }

  return (
    <section className="panel system-panel" id="system">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">OPERATIONS</div>
          <h2>System status</h2>
          <p>
            Reported by the backend. Anything not proven working is labelled unavailable or
            unverified instead of being shown as connected.
          </p>
        </div>
        <div className="panel-icon"><ServerCog size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading system status…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read system status. Ask an administrator for the
          system.read permission.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && !error && health && (
        <>
          <div className="system-summary">
            <span className={`system-badge ${stateClass(health.status)}`}>{health.status.toUpperCase()}</span>
            <span className="system-meta">Phase {health.phase}</span>
            <span className="system-meta">Schema {health.schema_revision ?? "unknown"}</span>
            <span className="system-meta">{health.environment}</span>
          </div>
          <div className="system-flags">
            <span className={`system-badge ${health.execution.live_trading_enabled ? "warn" : "ok"}`}>
              Live trading {health.execution.live_trading_enabled ? "enabled" : "disabled"}
            </span>
            <span className={`system-badge ${health.execution.mother_brain_routes_orders ? "bad" : "ok"}`}>
              Mother Brain {health.execution.mother_brain_routes_orders ? "routes orders" : "advisory only"}
            </span>
            <span className={`system-badge ${health.execution.agents_live_execution ? "bad" : "ok"}`}>
              Agents {health.execution.agents_live_execution ? "trade live" : "never trade live"}
            </span>
          </div>

          <div className="system-grid">
            {health.components.map((component) => (
              <article className="system-card" key={component.name}>
                <div className="system-card-head">
                  <strong>{component.name}</strong>
                  <span className={`system-badge ${stateClass(component.status)}`}>{component.status}</span>
                </div>
                <p>{component.detail || "No detail reported."}</p>
              </article>
            ))}
          </div>

          <h3 className="system-subtitle">Market divisions</h3>
          {architecture && architecture.divisions.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Division</th><th>State</th><th>Providers</th><th>Execution</th></tr>
                </thead>
                <tbody>
                  {architecture.divisions.map((division) => (
                    <tr key={division.division}>
                      <td><strong>{division.title}</strong><small>{division.scope}</small></td>
                      <td>
                        <span className={`system-badge ${stateClass(division.state)}`}>
                          {STATE_LABELS[division.state] ?? division.state}
                        </span>
                      </td>
                      <td>{division.providers.length > 0 ? division.providers.join(", ") : "None declared"}</td>
                      <td>{division.execution_available ? "adapter present" : "no adapter"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No division contracts are registered.</div>
          )}

          <h3 className="system-subtitle">Integration registry</h3>
          {integrations.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Provider</th><th>Adapter</th><th>Market data</th><th>Probe</th></tr>
                </thead>
                <tbody>
                  {integrations.map((integration) => {
                    const adapter = capabilityState(integration.capabilities, ADAPTER_CAPABILITIES);
                    const marketData = capabilityState(integration.capabilities, MARKET_DATA_CAPABILITIES);
                    return (
                      <tr key={integration.provider}>
                        <td><strong>{integration.display_name}</strong><small>{integration.provider}</small></td>
                        <td>
                          {adapter ? (
                            <span className={`system-badge ${stateClass(adapter)}`}>
                              {STATE_LABELS[adapter] ?? adapter}
                            </span>
                          ) : (
                            <span className="system-badge neutral">Not declared</span>
                          )}
                        </td>
                        <td>{marketData ? STATE_LABELS[marketData] ?? marketData : "Not declared"}</td>
                        <td>{integration.probe_supported ? "Supported" : "Not available"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No integrations are registered.</div>
          )}
          <p className="inline-help">
            Adapter and market-data states come from the provider descriptor. Live connectivity is only
            known from a probe.
          </p>

          <h3 className="system-subtitle">News intelligence sources</h3>
          {newsSources.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Source</th><th>State</th><th>Freshness</th><th>Last success / issue</th></tr>
                </thead>
                <tbody>
                  {newsSources.map((source) => (
                    <tr key={source.key}>
                      <td><strong>{source.display_name}</strong><small>{source.key}</small></td>
                      <td>
                        <span className={"system-badge " + stateClass(source.state)}>
                          {source.state.replaceAll("_", " ")}
                        </span>
                      </td>
                      <td>{source.freshness ?? "unverified"}</td>
                      <td>
                        {source.last_success_at
                          ? new Date(source.last_success_at).toLocaleString()
                          : source.last_error ?? "No successful fetch recorded"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No news sources are declared.</div>
          )}

          <h3 className="system-subtitle">Mother Brain decision trace</h3>
          <form className="stack" onSubmit={loadMotherBrainTrace}>
            <label>
              Correlation ID
              <input
                value={traceId}
                onChange={(event) => setTraceId(event.target.value)}
                minLength={32}
                maxLength={32}
                pattern="[0-9a-fA-F]{32}"
                placeholder="Paste the decision correlation ID"
                required
              />
            </label>
            <button className="button secondary" disabled={traceBusy || traceId.trim().length !== 32}>
              {traceBusy ? "Loading trace…" : "Load decision trace"}
            </button>
          </form>
          {traceError && <div className="system-state bad" role="alert">{traceError}</div>}
          {trace && (
            <dl className="kv" data-testid="mother-brain-trace">
              <dt>Symbol</dt><dd>{trace.symbol ?? "unknown"}</dd>
              <dt>Command</dt><dd>{trace.decision.command ?? "unknown"}</dd>
              <dt>Risk verdict</dt><dd>{trace.decision.verdict ?? "unknown"}</dd>
              <dt>Context</dt><dd>{trace.decision.context_source ?? "unknown"}</dd>
              <dt>Authority</dt><dd>{trace.decision.risk_authority ?? "unknown"}</dd>
              <dt>Advisory only</dt><dd>{trace.decision.advisory_only ? "yes" : "not reported"}</dd>
              <dt>Recorded</dt><dd>{new Date(trace.created_at).toLocaleString()}</dd>
            </dl>
          )}

          {architecture && architecture.limitations.length > 0 && (
            <>
              <h3 className="system-subtitle">Known limitations</h3>
              <ul className="system-limitations">
                {architecture.limitations.map((limitation) => (
                  <li key={limitation}>{limitation}</li>
                ))}
              </ul>
            </>
          )}

          <div className="inline-help">
            <Activity size={14} /> Checked {new Date(health.checked_at).toLocaleString()}
          </div>
        </>
      )}
    </section>
  );
}
