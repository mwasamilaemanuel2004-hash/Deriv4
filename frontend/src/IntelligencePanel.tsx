import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Brain, RefreshCw, ShieldAlert } from "lucide-react";
import {
  ApiError,
  getChampionHistory,
  getGovernanceState,
  getIntelligenceSummary,
  surveyResearch,
  type ChampionEvent,
  type GovernanceState,
  type IntelligenceSummary,
} from "./api";

function statusClass(state: string) {
  if (state === "stable" || state === "champion" || state === "done" || state === "ok") return "ok";
  if (state === "degrading" || state === "queued" || state === "warning" || state === "partial") {
    return "warn";
  }
  if (state === "proposed" || state === "insufficient" || state === "info") return "neutral";
  return "bad";
}

function when(value: string): string {
  return new Date(value).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

function percent(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(2)}%`;
}

export function IntelligencePanel() {
  const [summary, setSummary] = useState<IntelligenceSummary | null>(null);
  const [governance, setGovernance] = useState<GovernanceState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);
  const [notice, setNotice] = useState("");
  const [history, setHistory] = useState<{ scope: string; events: ChampionEvent[] } | null>(null);
  const [historyError, setHistoryError] = useState("");

  const load = useCallback(async (active: () => boolean) => {
    try {
      const [nextSummary, nextGovernance] = await Promise.all([
        getIntelligenceSummary(),
        getGovernanceState(),
      ]);
      if (!active()) return;
      setSummary(nextSummary);
      setGovernance(nextGovernance);
      setError("");
      setRestricted(false);
    } catch (reason: unknown) {
      if (!active()) return;
      if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
        setRestricted(true);
        return;
      }
      setError(reason instanceof Error ? reason.message : "Intelligence data could not be loaded.");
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

  async function survey() {
    setNotice("");
    try {
      const result = await surveyResearch();
      setNotice(`${result.dispatched} research task(s) queued. The worker runs them; nothing is executed.`);
      await load(() => true);
    } catch (reason: unknown) {
      if (reason instanceof ApiError && reason.status === 403) {
        setNotice("Your role cannot run a survey. Ask for intelligence.operate.");
      } else {
        setNotice(reason instanceof Error ? reason.message : "The survey could not be queued.");
      }
    }
  }

  async function showHistory(division: string, symbol: string) {
    const scope = `${division}/${symbol}`;
    setHistoryError("");
    try {
      const result = await getChampionHistory(division, symbol);
      setHistory({ scope, events: result.events });
    } catch (reason: unknown) {
      setHistory(null);
      setHistoryError(
        reason instanceof ApiError && reason.status === 403
          ? "Your role cannot read the decision history."
          : reason instanceof Error
            ? reason.message
            : "The decision history could not be loaded.",
      );
    }
  }

  return (
    <section className="panel system-panel" id="intelligence">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">INTELLIGENCE</div>
          <h2>Autonomous research and governance</h2>
          <p>
            Research tasks, champions, drift and incidents as the worker recorded them. A champion is a
            research designation; live execution stays locked until the operator flag, an authorization and
            the Risk Guardian all agree.
          </p>
        </div>
        <div className="panel-icon"><Brain size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading intelligence data…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read intelligence data. Ask for intelligence.read.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && !error && summary && governance && (
        <>
          <div className="system-summary">
            <span className={`system-badge ${governance.emergency_stop ? "bad" : "ok"}`}>
              Emergency stop {governance.emergency_stop ? "engaged" : "clear"}
            </span>
            <span className={`system-badge ${governance.execution_mode === "live" ? "bad" : "neutral"}`}>
              Mode {governance.execution_mode}
            </span>
            <span className={`system-badge ${governance.live_trading_enabled ? "bad" : "ok"}`}>
              Live trading {governance.live_trading_enabled ? "enabled" : "locked"}
            </span>
            <span className="system-badge neutral">{summary.tasks.total} research task(s)</span>
            <span className="system-badge neutral">{summary.champions.length} champion(s)</span>
          </div>

          {governance.incidents.open.length > 0 && (
            <div className="system-state">
              <ShieldAlert size={15} /> {governance.incidents.open.length} open incident(s):{" "}
              {governance.incidents.open.map((incident) => incident.title).join("; ")}
            </div>
          )}

          <div className="system-summary">
            <button type="button" className="button" onClick={() => void survey()}>
              <RefreshCw size={15} /> Run a research survey
            </button>
            <button type="button" className="button" onClick={() => void load(() => true)}>
              <RefreshCw size={15} /> Reload
            </button>
          </div>
          {notice && <div className="system-state">{notice}</div>}

          <h3 className="system-subtitle">Open research tasks</h3>
          {summary.tasks.open.length === 0 ? (
            <div className="system-state">No open research task has been recorded.</div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Kind</th>
                    <th>Symbol</th>
                    <th>Status</th>
                    <th>Priority</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.tasks.open.map((task) => (
                    <tr key={task.key}>
                      <td><strong>{task.strategy || task.key}</strong><br /><small>{task.reason}</small></td>
                      <td>{task.kind}</td>
                      <td>{task.division}/{task.symbol}</td>
                      <td><span className={`system-badge ${statusClass(task.status)}`}>{task.status}</span></td>
                      <td>{task.priority}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h3 className="system-subtitle">Data integrity</h3>
          <div className="system-summary">
            <span className="system-badge neutral">{summary.data_integrity.datasets} dataset(s)</span>
            <span className="system-badge neutral">
              {summary.data_integrity.behaviour_profiles} behaviour profile(s)
            </span>
            <span className="system-badge neutral">{summary.data_integrity.evaluations} evaluation(s)</span>
            {summary.data_integrity.providers.map((provider) => (
              <span
                key={provider.provider}
                className={`system-badge ${provider.retry_allowed ? "ok" : statusClass(provider.state)}`}
                title={provider.error ?? undefined}
              >
                {provider.provider}: {provider.state}
              </span>
            ))}
          </div>
          {summary.data_integrity.providers.some((provider) => provider.error) && (
            <div className="system-state bad">
              <AlertTriangle size={15} />{" "}
              {summary.data_integrity.providers
                .filter((provider) => provider.error)
                .map((provider) => `${provider.provider}: ${provider.error}`)
                .join("; ")}
            </div>
          )}
          {summary.data_integrity.datasets === 0 && (
            <div className="system-state">
              No market data has been stored, so nothing can be evaluated yet. Counts are row counts, not a
              health claim.
            </div>
          )}

          <h3 className="system-subtitle">Champions and drift</h3>
          {summary.champions.length === 0 ? (
            <div className="system-state">
              No champion has been promoted. A strategy becomes a champion only after the proof, the
              leakage check and the overfitting check all pass.
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Scope</th>
                    <th>Strategy</th>
                    <th>Out-of-sample</th>
                    <th>Status</th>
                    <th>Live</th>
                    <th>Decisions</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.champions.map((champion) => (
                    <tr key={champion.id}>
                      <td>{champion.division}/{champion.symbol}</td>
                      <td><strong>{champion.strategy_key}</strong></td>
                      <td>{percent(champion.out_of_sample_return)}</td>
                      <td><span className={`system-badge ${statusClass(champion.status)}`}>{champion.status}</span></td>
                      <td><span className="system-badge neutral">not eligible</span></td>
                      <td>
                        <button
                          type="button"
                          className="button"
                          onClick={() => void showHistory(champion.division, champion.symbol)}
                        >
                          History
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {historyError && (
            <div className="system-state bad">
              <AlertTriangle size={15} /> {historyError}
            </div>
          )}
          {history && (
            <>
              <h3 className="system-subtitle">Champion decisions for {history.scope}</h3>
              {history.events.length === 0 ? (
                <div className="system-state">No decision has been recorded for this scope.</div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Action</th>
                        <th>Strategy</th>
                        <th>Actor</th>
                        <th>Reason</th>
                        <th>Recorded</th>
                      </tr>
                    </thead>
                    <tbody>
                      {history.events.map((event) => (
                        <tr key={event.id}>
                          <td>
                            <span className={`system-badge ${statusClass(event.action)}`}>{event.action}</span>
                          </td>
                          <td>{event.strategy_key}</td>
                          <td>{event.actor}</td>
                          <td>{event.reason}</td>
                          <td>{when(event.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}

          <h3 className="system-subtitle">Drift observations</h3>
          {summary.drift.length === 0 ? (
            <div className="system-state">No drift observation has been recorded.</div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Scope</th>
                    <th>Strategy</th>
                    <th>Baseline</th>
                    <th>Observed</th>
                    <th>Verdict</th>
                    <th>Recorded</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.drift.map((observation) => (
                    <tr key={`${observation.division}-${observation.symbol}-${observation.created_at}`}>
                      <td>{observation.division}/{observation.symbol}</td>
                      <td>{observation.strategy_key}</td>
                      <td>{percent(observation.baseline)}</td>
                      <td>{percent(observation.observed)}</td>
                      <td><span className={`system-badge ${statusClass(observation.verdict)}`}>{observation.verdict}</span></td>
                      <td>{when(observation.created_at)}</td>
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
