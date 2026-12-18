import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

interface Policy {
  agent_id: string;
  role: string;
  supervisor: string | null;
  allowed_tools: string[];
  allowed_datasets: string[];
  token_budget: number;
  timeout_seconds: number;
  retry_limit: number;
  max_proposal_notional: string;
  requires_human_approval: boolean;
  execution_allowed: boolean;
}

interface StepRecord {
  index: number;
  tool: string;
  symbol: string;
  outcome: "proposed" | "refused" | "error" | "skipped";
  reason: string;
  code: string | null;
  attempts: number;
}

interface TaskRecord {
  task_key: string;
  agent_id: string;
  objective: string;
  status: string;
  step_count: number;
  steps: StepRecord[];
  error: string | null;
  note: string;
  started_at: string | null;
  finished_at: string | null;
}

interface TaskReport extends TaskRecord {
  pending_approvals: number;
  executed: boolean;
  duration_ms: number;
}

const STATUS_LABEL: Record<string, string> = {
  running: "running",
  completed: "completed",
  awaiting_approval: "awaiting approval",
  refused: "refused",
  timed_out: "timed out",
  cancelled: "cancelled",
  failed: "failed",
  rejected: "rejected",
};

export function AgentsPanel() {
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [tasks, setTasks] = useState<TaskRecord[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<TaskReport | null>(null);

  const [agentId, setAgentId] = useState("market_expert");
  const [tool, setTool] = useState("propose_strategy");
  const [symbol, setSymbol] = useState("R_100");
  const [rationale, setRationale] = useState("");

  const load = useCallback(async () => {
    try {
      const [catalogue, history] = await Promise.all([
        api<{ policies: Policy[] }>("/agents/policies"),
        api<TaskRecord[]>("/agents/tasks"),
      ]);
      setPolicies(catalogue.policies);
      setTasks(history);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not read the agent state.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    setReport(null);
    try {
      const result = await api<TaskReport>("/agents/tasks", {
        method: "POST",
        body: JSON.stringify({
          agent_id: agentId,
          objective: rationale || `Review ${symbol}`,
          steps: [{ tool, symbol, rationale }],
        }),
      });
      setReport(result);
      setNotice(
        result.executed
          ? "The runtime reported an execution. That should be impossible; investigate."
          : result.note,
      );
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The task did not run.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-labelledby="agents-heading">
      <header className="panel-head">
        <div>
          <h2 id="agents-heading">Agent runtime</h2>
          <p className="muted">
            An agent proposes; the policy decides. Every step is judged before it runs, and the
            most it can become is a proposal that waits for a person.
          </p>
        </div>
        {tasks && <span className="system-badge">{tasks.length} recent tasks</span>}
      </header>

      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}
      {notice && <div className="notice success">{notice}</div>}

      <form className="stack" onSubmit={run}>
        <label>
          Agent
          <select value={agentId} onChange={(event) => setAgentId(event.target.value)}>
            {policies.map((policy) => (
              <option key={policy.agent_id} value={policy.agent_id}>
                {policy.agent_id} ({policy.role})
              </option>
            ))}
          </select>
        </label>
        <label>
          Tool
          <select value={tool} onChange={(event) => setTool(event.target.value)}>
            {(policies.find((policy) => policy.agent_id === agentId)?.allowed_tools ?? []).map(
              (name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ),
            )}
            <option value="propose_order">propose_order (usually refused)</option>
          </select>
        </label>
        <label>
          Symbol
          <input value={symbol} onChange={(event) => setSymbol(event.target.value.toUpperCase())} />
        </label>
        <label>
          Rationale
          <input
            value={rationale}
            onChange={(event) => setRationale(event.target.value)}
            placeholder="Why this step is justified"
          />
        </label>
        <button className="button primary" disabled={busy || !rationale.trim()}>
          {busy ? "Running..." : "Run task"}
        </button>
        <p className="muted">
          A proposal with no rationale is refused, and no policy grants execution.
        </p>
      </form>

      {report && (
        <div className="stack" data-testid="task-report">
          <dl className="kv">
            <dt>Status</dt>
            <dd>{STATUS_LABEL[report.status] ?? report.status}</dd>
            <dt>Pending approvals</dt>
            <dd>{report.pending_approvals}</dd>
            <dt>Executed</dt>
            <dd>{report.executed ? "yes" : "no"}</dd>
            <dt>Duration</dt>
            <dd>{report.duration_ms} ms</dd>
          </dl>
          <ul className="role-list">
            {report.steps.map((step) => (
              <li key={`${step.index}-${step.tool}`}>
                <strong>{step.tool}</strong> on {step.symbol}: {step.outcome}
                {step.code ? ` (${step.code})` : ""} — {step.reason}
              </li>
            ))}
          </ul>
        </div>
      )}

      <h3>Recent tasks</h3>
      {tasks === null && <p className="muted">Reading task history...</p>}
      {tasks !== null && tasks.length === 0 && (
        <p className="muted">No task has run yet. Nothing here is simulated.</p>
      )}
      {tasks !== null && tasks.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Started</th>
                <th scope="col">Agent</th>
                <th scope="col">Objective</th>
                <th scope="col">Status</th>
                <th scope="col">Steps</th>
              </tr>
            </thead>
            <tbody>
              {tasks.map((task) => (
                <tr key={task.task_key}>
                  <td>{task.started_at ? new Date(task.started_at).toLocaleString() : "—"}</td>
                  <td>{task.agent_id}</td>
                  <td>{task.objective}</td>
                  <td>{STATUS_LABEL[task.status] ?? task.status}</td>
                  <td>{task.step_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {policies.length > 0 && (
        <details className="stack">
          <summary>What each agent may do</summary>
          <ul className="role-list">
            {policies.map((policy) => (
              <li key={policy.agent_id}>
                <strong>{policy.agent_id}</strong> — {policy.role}, supervisor{" "}
                {policy.supervisor ?? "none"}, {policy.timeout_seconds}s, {policy.retry_limit}{" "}
                retries, execution {policy.execution_allowed ? "allowed" : "never"}
                <div className="muted">{policy.allowed_tools.join(", ")}</div>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
