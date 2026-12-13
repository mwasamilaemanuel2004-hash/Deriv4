import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Gauge, Play, RefreshCw, Square } from "lucide-react";
import {
  ApiError,
  cancelValidationJob,
  getValidationSummary,
  runValidation,
  type ValidationCentreSummary,
  type ValidationKind,
} from "./api";

function statusClass(state: string) {
  if (state === "passed" || state === "verified" || state === "succeeded" || state === "idle") return "ok";
  if (state === "partial" || state === "stale" || state === "partially_implemented" || state === "busy") {
    return "warn";
  }
  if (
    state === "absent" ||
    state === "never_run" ||
    state === "no_adapter" ||
    state === "no_data_source" ||
    state === "unavailable" ||
    state === "skipped"
  ) {
    return "neutral";
  }
  return "bad";
}

function when(value: string | null): string {
  if (!value) return "never";
  return new Date(value).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

const RUN_ACTIONS: Array<{ kind: ValidationKind; label: string }> = [
  { kind: "risk_scenarios", label: "Risk scenarios" },
  { kind: "security", label: "Security checks" },
  { kind: "replay", label: "Replay" },
  { kind: "quantum_scaling", label: "Quantum scaling" },
  { kind: "report", label: "Operations report" },
];

const VALIDATION_LABELS: Record<string, string> = {
  risk_scenarios: "Risk scenarios",
  security: "Security checks",
  replay: "Deterministic replay",
  quantum_scaling: "Quantum scaling",
  ops_report: "Operations report",
};

export function OperationsPanel() {
  const [summary, setSummary] = useState<ValidationCentreSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);
  const [busy, setBusy] = useState<ValidationKind | null>(null);
  const [notice, setNotice] = useState("");

  const load = useCallback(async (active: () => boolean) => {
    try {
      const next = await getValidationSummary();
      if (!active()) return;
      setSummary(next);
      setError("");
      setRestricted(false);
    } catch (reason: unknown) {
      if (!active()) return;
      if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
        setRestricted(true);
        return;
      }
      setError(reason instanceof Error ? reason.message : "The validation centre could not be loaded.");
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

  async function trigger(kind: ValidationKind) {
    setBusy(kind);
    setNotice("");
    try {
      const result = await runValidation(kind);
      setNotice(`${result.job} queued. The worker records the result; reload to see it.`);
      await load(() => true);
    } catch (reason: unknown) {
      if (reason instanceof ApiError && reason.status === 403) {
        setNotice("Your role cannot queue validation jobs. Ask an administrator for system.operate.");
      } else {
        setNotice(reason instanceof Error ? reason.message : "The job could not be queued.");
      }
    } finally {
      setBusy(null);
    }
  }

  async function cancel(name: string) {
    setNotice("");
    try {
      await cancelValidationJob(name);
      setNotice(`${name} cancelled. A run already inside a handler finishes and is recorded.`);
      await load(() => true);
    } catch (reason: unknown) {
      setNotice(reason instanceof Error ? reason.message : "The job could not be cancelled.");
    }
  }

  return (
    <section className="panel system-panel" id="operations">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">OPERATIONS</div>
          <h2>Institutional validation centre</h2>
          <p>
            Worker, queue, datasets and validation runs as the backend recorded them. A check that has
            never run says so; a blocked scenario stays blocked until the component it needs exists.
          </p>
        </div>
        <div className="panel-icon"><Gauge size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading the validation centre…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read operations data. Ask an administrator for the
          system.read permission.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && !error && summary && (
        <>
          <div className="system-summary">
            <span className={`system-badge ${statusClass(summary.worker.state)}`}>
              Worker {summary.worker.state}
            </span>
            <span className="system-badge neutral">Queue {summary.queue.jobs} jobs</span>
            <span className={`system-badge ${summary.queue.due > 0 ? "warn" : "neutral"}`}>
              Due {summary.queue.due}
            </span>
            <span className={`system-badge ${statusClass(summary.hardware.quantum)}`}>
              Quantum hardware {summary.hardware.quantum}
            </span>
            <span className="system-badge neutral">
              {summary.counts.validation_runs} recorded run(s)
            </span>
          </div>

          {summary.worker.state === "absent" && (
            <div className="system-state">
              <AlertTriangle size={15} /> No worker heartbeat has been recorded. Start the worker
              process; queued jobs will not run until it is alive.
            </div>
          )}

          <h3 className="system-subtitle">Queue a validation job</h3>
          <div className="system-summary">
            {RUN_ACTIONS.map((action) => (
              <button
                key={action.kind}
                type="button"
                className="button"
                disabled={busy !== null}
                onClick={() => void trigger(action.kind)}
              >
                <Play size={15} /> {busy === action.kind ? "Queueing…" : action.label}
              </button>
            ))}
          </div>
          {notice && <div className="system-state">{notice}</div>}

          <h3 className="system-subtitle">Recorded validation</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Check</th>
                  <th>Status</th>
                  <th>Passed</th>
                  <th>Failed</th>
                  <th>Run at</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(summary.validation).map(([key, run]) => (
                  <tr key={key}>
                    <td><strong>{VALIDATION_LABELS[key] ?? key}</strong></td>
                    <td>
                      <span className={`system-badge ${statusClass(run ? run.status : "never_run")}`}>
                        {run ? run.status : "never run"}
                      </span>
                    </td>
                    <td>{run ? run.passed : "—"}</td>
                    <td>{run ? run.failed : "—"}</td>
                    <td>{run ? when(run.started_at) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3 className="system-subtitle">Market divisions</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Division</th>
                  <th>Status</th>
                  <th>Adapter</th>
                  <th>Data</th>
                  <th>Execution</th>
                  <th>Instruments</th>
                </tr>
              </thead>
              <tbody>
                {summary.divisions.divisions.map((division) => (
                  <tr key={division.division}>
                    <td>
                      <strong>{division.title}</strong>
                      <small>{division.technical_debt}</small>
                    </td>
                    <td>
                      <span className={`system-badge ${statusClass(division.status)}`}>
                        {division.status.replace(/_/g, " ")}
                      </span>
                    </td>
                    <td>{division.adapter_state}</td>
                    <td>{division.data_state.replace(/_/g, " ")}</td>
                    <td>{division.execution_available ? "adapter present" : "unavailable"}</td>
                    <td>{division.instruments.length > 0 ? division.instruments.join(", ") : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3 className="system-subtitle">Research datasets</h3>
          {summary.datasets.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Instrument</th>
                    <th>Versions</th>
                    <th>Bars</th>
                    <th>Latest</th>
                    <th>Retrieved</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.datasets.map((dataset) => {
                    const stale = summary.stale_datasets.some(
                      (row) => row.division === dataset.division && row.symbol === dataset.symbol,
                    );
                    return (
                      <tr key={`${dataset.division}:${dataset.symbol}`}>
                        <td>
                          <strong>{dataset.symbol}</strong>
                          <small>{dataset.division}</small>
                        </td>
                        <td>{dataset.versions}</td>
                        <td>{dataset.bars}</td>
                        <td>
                          <span
                            className={`system-badge ${stale ? "warn" : statusClass(dataset.latest_status ?? "unknown")}`}
                          >
                            {stale ? "stale" : (dataset.latest_status ?? "unknown")}
                          </span>
                        </td>
                        <td>{when(dataset.last_retrieved_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No dataset version has been stored yet.</div>
          )}

          <h3 className="system-subtitle">Scheduled jobs</h3>
          {summary.jobs.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Kind</th>
                    <th>Status</th>
                    <th>Last run</th>
                    <th>Next run</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.jobs.map((job) => (
                    <tr key={job.name}>
                      <td><strong>{job.name}</strong></td>
                      <td>{job.kind}</td>
                      <td>
                        <span className={`system-badge ${statusClass(job.status)}`}>{job.status}</span>
                      </td>
                      <td>{when(job.last_run_at)}</td>
                      <td>{when(job.next_run_at)}</td>
                      <td>
                        <button
                          type="button"
                          className="button"
                          disabled={!job.enabled}
                          onClick={() => void cancel(job.name)}
                        >
                          <Square size={14} /> Cancel
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No job has been declared yet. Start the worker with --seed.</div>
          )}

          <h3 className="system-subtitle">Recent runs</h3>
          {summary.recent_runs.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Status</th>
                    <th>Attempt</th>
                    <th>Started</th>
                    <th>Error</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.recent_runs.map((run) => (
                    <tr key={run.id}>
                      <td><strong>{run.job}</strong></td>
                      <td>
                        <span className={`system-badge ${statusClass(run.status)}`}>{run.status}</span>
                      </td>
                      <td>{run.attempt}</td>
                      <td>{when(run.started_at)}</td>
                      <td>{run.error ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No run has been recorded yet.</div>
          )}

          <h3 className="system-subtitle">Known blockers</h3>
          <ul className="system-list">
            {summary.blockers.map((blocker) => (
              <li key={blocker}>{blocker}</li>
            ))}
          </ul>

          <div className="system-state">
            <RefreshCw size={15} /> Snapshot generated {when(summary.generated_at)}.
          </div>
        </>
      )}
    </section>
  );
}
