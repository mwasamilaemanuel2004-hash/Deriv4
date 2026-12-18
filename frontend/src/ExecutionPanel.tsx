import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, ArrowLeftRight, RefreshCw } from "lucide-react";
import {
  ApiError,
  getExecutionOrders,
  getExecutionVenues,
  type ExecutionOrder,
  type ExecutionVenues,
} from "./api";

const EVIDENCE_LABELS: Record<string, string> = {
  champion: "proof gate passed",
  not_champion: "another strategy holds the proof gate",
  no_champion: "no proven champion",
};

const QUOTE_LABELS: Record<string, string> = {
  fresh: "quote fresh",
  stale: "quote stale",
  undated: "quote undated",
  future_dated: "quote future-dated",
};

function badgeClass(state: string) {
  if (state === "fresh" || state === "champion" || state === "allow" || state === "filled") return "ok";
  if (state === "notional_cap" || state === "undated" || state === "reduce") return "warn";
  if (state === "stale" || state === "future_dated" || state === "not_champion") return "warn";
  if (state === "rejected" || state === "block" || state === "emergency_stop") return "bad";
  return "neutral";
}

function when(value: string | null): string {
  if (!value) return "—";
  return new Date(value).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

export function ExecutionPanel() {
  const [data, setData] = useState<ExecutionVenues | null>(null);
  const [orders, setOrders] = useState<ExecutionOrder[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);

  const load = useCallback(async (active: () => boolean) => {
    try {
      const [venues, history] = await Promise.all([getExecutionVenues(), getExecutionOrders()]);
      if (!active()) return;
      setData(venues);
      setOrders(history.orders);
      setError("");
      setRestricted(false);
    } catch (reason: unknown) {
      if (!active()) return;
      if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
        setRestricted(true);
        return;
      }
      setError(reason instanceof Error ? reason.message : "Execution data could not be loaded.");
    } finally {
      if (active()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    void load(() => active);
    return () => {
      active = false;
    };
  }, [load]);

  return (
    <section className="panel system-panel" id="execution">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">EXECUTION</div>
          <h2>Gateway, venues and order evidence</h2>
          <p>
            What each venue has actually demonstrated, and what the gateway saw before it let an order
            through. Sizing is either derived from a risk budget and a venue contract specification, or
            capped by the risk-approved notional and labelled as such. This view is read-only: strategies
            submit intents through the API, never through this screen.
          </p>
        </div>
        <div className="panel-icon"><ArrowLeftRight size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading execution state…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read execution data. Ask for trade.read.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && !error && data && (
        <>
          <div className="system-summary">
            <span className={`system-badge ${data.system.live_trading_enabled ? "bad" : "ok"}`}>
              Live trading {data.system.live_trading_enabled ? "enabled" : "locked"}
            </span>
            <span className={`system-badge ${data.system.kill_switch ? "bad" : "ok"}`}>
              Kill switch {data.system.kill_switch ? "engaged" : "clear"}
            </span>
            <span className="system-badge neutral">Gateway {data.system.gateway.replace(/_/g, " ")}</span>
            <button type="button" className="button" onClick={() => void load(() => true)}>
              <RefreshCw size={15} /> Reload
            </button>
          </div>

          <div className="system-state">{data.system.strict_mode_policy}</div>

          <h3 className="system-subtitle">Registered venues</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Venue</th>
                  <th>Connection</th>
                  <th>Capability claimed</th>
                  <th>Routable for</th>
                  <th>Divisions</th>
                </tr>
              </thead>
              <tbody>
                {data.venues.map((venue) => {
                  const claims = Object.entries(venue.capabilities);
                  return (
                    <tr key={venue.provider}>
                      <td>
                        <strong>{venue.provider}</strong>
                        <br />
                        <small>{venue.health_reason}</small>
                      </td>
                      <td>
                        <span className={`system-badge ${venue.connected ? "ok" : "neutral"}`}>
                          {venue.connected ? "connected" : "disconnected"}
                        </span>
                      </td>
                      <td>
                        {claims.length === 0 ? (
                          "none declared"
                        ) : (
                          claims.map(([capability, evidence]) => (
                            <div key={capability}>
                              <span className={`system-badge ${badgeClass(capability)}`}>{capability}</span>
                              <br />
                              <small>{evidence}</small>
                            </div>
                          ))
                        )}
                      </td>
                      <td>{venue.routable_for.length === 0 ? "—" : venue.routable_for.join(", ")}</td>
                      <td>{venue.divisions.join(", ")}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <h3 className="system-subtitle">Recent orders</h3>
          {orders.length === 0 ? (
            <div className="system-state">No order has been submitted through the gateway yet.</div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>State</th>
                    <th>Mode</th>
                    <th>Sized</th>
                    <th>Evidence</th>
                    <th>Requested</th>
                  </tr>
                </thead>
                <tbody>
                  {orders.map((order) => (
                    <tr key={order.id}>
                      <td>
                        <strong>
                          {order.symbol} {order.side}
                        </strong>
                        <br />
                        <small>
                          #{order.id} · {order.strategy_key ?? "no strategy"} · {order.provider}
                        </small>
                      </td>
                      <td>
                        <span className={`system-badge ${badgeClass(order.state ?? order.status)}`}>
                          {order.state ?? order.status}
                        </span>
                        {order.rejection_reason && (
                          <>
                            <br />
                            <small>{order.rejection_reason}</small>
                          </>
                        )}
                      </td>
                      <td>{order.execution_mode ?? "—"}</td>
                      <td>
                        {order.quantity} {order.sizing?.units ?? "units"}
                        <br />
                        <span className={`system-badge ${badgeClass(order.sizing_method ?? "")}`}>
                          {order.sizing_method ?? "not recorded"}
                        </span>
                        <br />
                        <small>
                          {order.sizing
                            ? `${order.sizing.verification === "venue_spec" ? "venue spec" : "notional cap"} · decided by ${order.sizing.binding.replace(/_/g, " ")} · risk ${order.sizing.estimated_risk ?? "unknown"}`
                            : "no sizing record"}
                        </small>
                      </td>
                      <td>
                        {order.evidence ? (
                          <>
                            <span
                              className={`system-badge ${badgeClass(
                                order.evidence.strategy_proof.status,
                              )}`}
                            >
                              {EVIDENCE_LABELS[order.evidence.strategy_proof.status] ??
                                order.evidence.strategy_proof.status}
                            </span>
                            <br />
                            <span className={`system-badge ${badgeClass(order.evidence.quote.status)}`}>
                              {QUOTE_LABELS[order.evidence.quote.status] ?? order.evidence.quote.status}
                            </span>
                            <br />
                            <small>{order.evidence.enforced ? "enforced" : "recorded, not enforced"}</small>
                          </>
                        ) : (
                          "not recorded"
                        )}
                      </td>
                      <td>{when(order.requested_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
