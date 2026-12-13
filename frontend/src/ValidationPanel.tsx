import { useEffect, useState } from "react";
import { AlertTriangle, FlaskConical } from "lucide-react";
import {
  ApiError,
  getResearchBacktests,
  getResearchLabs,
  getResearchProfiles,
  getResearchStrategies,
  type BacktestReport,
  type BehaviourProfile,
  type LabJob,
  type StrategyDescriptor,
} from "./api";

function statusClass(status: string) {
  if (status === "validated" || status === "succeeded") return "ok";
  if (status === "tested" || status === "pending") return "warn";
  if (status === "insufficient_data" || status === "skipped") return "neutral";
  if (status === "rejected" || status === "failed") return "bad";
  return "neutral";
}

function metric(report: Record<string, unknown>, key: string): string {
  const value = report[key];
  if (typeof value === "number") return value.toFixed(2);
  return "—";
}

function when(value: string | null): string {
  if (!value) return "never";
  return new Date(value).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

export function ValidationPanel() {
  const [labs, setLabs] = useState<LabJob[]>([]);
  const [backtests, setBacktests] = useState<BacktestReport[]>([]);
  const [profiles, setProfiles] = useState<BehaviourProfile[]>([]);
  const [strategies, setStrategies] = useState<StrategyDescriptor[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      getResearchLabs(),
      getResearchBacktests(),
      getResearchProfiles(),
      getResearchStrategies(),
    ])
      .then(([nextLabs, nextBacktests, nextProfiles, nextStrategies]) => {
        if (!active) return;
        setLabs(nextLabs);
        setBacktests(nextBacktests);
        setProfiles(nextProfiles);
        setStrategies(nextStrategies);
        setError("");
      })
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
          setRestricted(true);
          return;
        }
        setError(
          reason instanceof Error ? reason.message : "Validation status could not be loaded.",
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <section className="panel system-panel" id="validation">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">VALIDATION</div>
          <h2>Research labs and proof centre</h2>
          <p>
            Every figure below comes from a recorded run on a real series. A backtest can reach
            validated only after in-sample, out-of-sample, walk-forward, Monte Carlo, cost stress
            and sensitivity checks all pass. A lab that has never fetched data shows no data.
          </p>
        </div>
        <div className="panel-icon"><FlaskConical size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading validation status…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read research. Ask an administrator for the
          research.read permission.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && !error && (
        <>
          <h3 className="system-subtitle">Lab schedule</h3>
          {labs.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Lab</th>
                    <th>Symbol</th>
                    <th>Cadence</th>
                    <th>Status</th>
                    <th>Last run</th>
                    <th>Next run</th>
                  </tr>
                </thead>
                <tbody>
                  {labs.map((lab) => (
                    <tr key={lab.name}>
                      <td>
                        <strong>{lab.name}</strong>
                        <small>{lab.division}</small>
                      </td>
                      <td>{lab.symbol}</td>
                      <td>{lab.cadence_minutes} min</td>
                      <td>
                        <span className={`system-badge ${statusClass(lab.status)}`}>
                          {lab.status}
                        </span>
                      </td>
                      <td>{when(lab.last_run_at)}</td>
                      <td>{when(lab.next_run_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No lab jobs are declared.</div>
          )}

          <h3 className="system-subtitle">Recorded backtests</h3>
          {backtests.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Timeframe</th>
                    <th>Status</th>
                    <th>Net profit</th>
                    <th>Profit factor</th>
                    <th>Max drawdown</th>
                    <th>Recorded</th>
                  </tr>
                </thead>
                <tbody>
                  {backtests.map((record) => (
                    <tr key={record.id}>
                      <td><strong>{record.symbol}</strong></td>
                      <td>{record.timeframe}</td>
                      <td>
                        <span className={`system-badge ${statusClass(record.status)}`}>
                          {record.status}
                        </span>
                      </td>
                      <td>{metric(record.report, "net_profit")}</td>
                      <td>{metric(record.report, "profit_factor")}</td>
                      <td>{metric(record.report, "max_drawdown_pct")}%</td>
                      <td>{when(record.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No backtest has been recorded yet.</div>
          )}

          <h3 className="system-subtitle">Behaviour profiles</h3>
          {profiles.length > 0 ? (
            <div className="system-grid">
              {profiles.map((profile) => (
                <article className="system-card" key={`${profile.symbol}-${profile.version}`}>
                  <div className="system-card-head">
                    <strong>{profile.symbol}</strong>
                    <span className={`system-badge ${profile.confidence === "high" ? "ok" : "warn"}`}>
                      {profile.confidence} confidence
                    </span>
                  </div>
                  <p>
                    {profile.regime} · {profile.sample_size} bars · v{profile.version}
                  </p>
                  <p>
                    {Object.entries(profile.strategy_compatibility)
                      .map(([family, score]) => `${family} ${(score * 100).toFixed(0)}%`)
                      .join(" · ")}
                  </p>
                </article>
              ))}
            </div>
          ) : (
            <div className="system-state">
              No behaviour profile has been measured yet. Run a lab cycle to record one.
            </div>
          )}

          <h3 className="system-subtitle">Reference strategies</h3>
          {strategies.length > 0 ? (
            <div className="inline-help">
              {strategies.map((strategy) => `${strategy.key} (${strategy.family})`).join(" · ")}
            </div>
          ) : (
            <div className="system-state">No strategy specification is registered.</div>
          )}
        </>
      )}
    </section>
  );
}
