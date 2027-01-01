import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, BrainCircuit, RefreshCw, ShieldCheck } from "lucide-react";
import {
  ApiError,
  cancelSuperAgentObjective,
  getCryptoInventory,
  getSuperAgentCatalog,
  getSuperAgentObjectives,
  type SuperAgentCatalog,
  type SuperAgentObjective,
} from "./api";

const STATE_LABELS: Record<string, string> = {
  active: "active",
  available: "available",
  degraded: "degraded",
  blocked: "blocked",
  unavailable: "unavailable",
  not_implemented: "not implemented",
};

const STATUS_LABELS: Record<string, string> = {
  tested: "tested",
  implemented: "implemented",
  partial: "partial",
  not_implemented: "not implemented",
};

function stateClass(state: string) {
  if (state === "active" || state === "available") return "ok";
  if (state === "degraded") return "warn";
  if (state === "blocked") return "neutral";
  return "bad";
}

function when(value: string | null): string {
  if (!value) return "—";
  return new Date(value).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

export function SuperAgentPanel() {
  const [catalog, setCatalog] = useState<SuperAgentCatalog | null>(null);
  const [objectives, setObjectives] = useState<SuperAgentObjective[]>([]);
  const [selected, setSelected] = useState("standard");
  const [inventory, setInventory] = useState<Awaited<ReturnType<typeof getCryptoInventory>> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);

  const load = useCallback(async (active: () => boolean) => {
    try {
      const [nextCatalog, nextObjectives] = await Promise.all([
        getSuperAgentCatalog(),
        getSuperAgentObjectives(),
      ]);
      if (!active()) return;
      setCatalog(nextCatalog);
      setObjectives(nextObjectives.objectives);
      setError("");
      setRestricted(false);
      try {
        const nextInventory = await getCryptoInventory();
        if (active()) setInventory(nextInventory);
      } catch {
        // The inventory needs system.read; a member without it still sees modes.
        if (active()) setInventory(null);
      }
    } catch (reason: unknown) {
      if (!active()) return;
      if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
        setRestricted(true);
        return;
      }
      setError(reason instanceof Error ? reason.message : "Super Agent state could not be loaded.");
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

  const mode = catalog?.modes.find((item) => item.mode === selected) ?? null;

  return (
    <section className="panel system-panel" id="super-agent">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">SUPER AGENT</div>
          <h2>Operating mode and objectives</h2>
          <p>
            A mode bundles intelligence capabilities; it never changes a financial permission. Every state
            below is derived from the code that provides the capability and from your token entitlement, so
            a mode cannot look available when its services are missing. Objectives are plans with named
            owners and approval gates — nothing here executes a trade.
          </p>
        </div>
        <div className="panel-icon"><BrainCircuit size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading Super Agent state…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read Super Agent state. Ask for super_agent.read.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && catalog && (
        <>
          <div className="system-summary">
            <span className={`system-badge ${catalog.token_level ? "ok" : "neutral"}`}>
              {catalog.token_level ? `Token level ${catalog.token_level}` : "No entitlement"}
            </span>
            {catalog.entitlement && (
              <span className="system-badge neutral">
                {catalog.entitlement.limits.objectives_per_day} objectives/day ·{" "}
                {catalog.entitlement.limits.bot_reviews_per_hour} reviews/hour
              </span>
            )}
            <span className="system-badge neutral">
              Expires {when(catalog.entitlement?.expires_at ?? null)}
            </span>
            <button type="button" className="button" onClick={() => void load(() => true)}>
              <RefreshCw size={15} /> Reload
            </button>
          </div>

          <div className="system-state">{catalog.financial_note}</div>

          <h3 className="system-subtitle">Buddy domain skills</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Domain</th>
                  <th>Implementation</th>
                  <th>Route</th>
                  <th>Execution contract</th>
                  <th>Permission boundary</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {catalog.skills.map((skill) => (
                  <tr key={skill.domain}>
                    <td><strong>{skill.label}</strong></td>
                    <td>{STATUS_LABELS[skill.status] ?? skill.status}</td>
                    <td>
                      <span className={`system-badge ${stateClass(skill.state)}`}>
                        {STATE_LABELS[skill.state] ?? skill.state}
                      </span>
                    </td>
                    <td>
                      <strong>{skill.execution_mode.replaceAll("_", " ")}</strong>
                      <br />
                      <small>Version {skill.version}; probe {skill.probe_passed ? "passed" : "failed"}</small>
                      <br />
                      <small>Dependencies: {skill.dependencies.length ? skill.dependencies.join(", ") : "none registered"}</small>
                      <br />
                      <small>Input: {skill.input_contract.join(", ") || "none declared"}</small>
                      <br />
                      <small>Output: {skill.output_contract.join(", ") || "none declared"}</small>
                      <br />
                      <small>Data: {skill.data_scope.length ? skill.data_scope.join(", ") : "no external data scope"}</small>
                      <br />
                      <small>Failure: {skill.failure_policy}; audit: {skill.audit_required ? "required" : "not required"}</small>
                    </td>
                    <td>
                      {skill.requires_approval ? "explicit approval required" : "no external action granted"}
                      <br />
                      <small>{skill.approval_policy}</small>
                    </td>
                    <td>{skill.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3 className="system-subtitle">Modes</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Mode</th>
                  <th>State</th>
                  <th>Entitlement</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
                {catalog.modes.map((item) => (
                  <tr key={item.mode}>
                    <td>
                      <button type="button" className="button" onClick={() => setSelected(item.mode)}>
                        {item.label}
                      </button>
                    </td>
                    <td>
                      <span className={`system-badge ${stateClass(item.state)}`}>
                        {STATE_LABELS[item.state] ?? item.state}
                      </span>
                    </td>
                    <td>
                      {item.entitled ? "granted" : "not granted"}
                      {item.opt_in_required && (
                        <>
                          <br />
                          <small>needs an explicit opt-in</small>
                        </>
                      )}
                    </td>
                    <td>{item.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {mode && (
            <>
              <h3 className="system-subtitle">Capabilities in {mode.label}</h3>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Capability</th>
                      <th>Implementation</th>
                      <th>State</th>
                      <th>What it does</th>
                    </tr>
                  </thead>
                  <tbody>
                    {mode.capabilities.map((capability) => (
                      <tr key={capability.key}>
                        <td>
                          <strong>{capability.label}</strong>
                          {capability.touches_execution && (
                            <>
                              <br />
                              <small>reviews execution; cannot submit</small>
                            </>
                          )}
                        </td>
                        <td>{STATUS_LABELS[capability.status] ?? capability.status}</td>
                        <td>
                          <span className={`system-badge ${stateClass(capability.state)}`}>
                            {STATE_LABELS[capability.state] ?? capability.state}
                          </span>
                        </td>
                        <td>{capability.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          <h3 className="system-subtitle">Objectives</h3>
          {objectives.length === 0 ? (
            <div className="system-state">
              No objective has been recorded. An objective is created through the API by a token that
              includes the Super Agent mode.
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Objective</th>
                    <th>Status</th>
                    <th>Feasibility</th>
                    <th>Tasks</th>
                    <th>Created</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {objectives.map((objective) => (
                    <tr key={objective.id}>
                      <td>
                        <strong>{objective.goal}</strong>
                        <br />
                        <small>
                          #{objective.id} · {objective.kind.replace(/_/g, " ")} · {objective.mode}
                        </small>
                      </td>
                      <td>
                        <span className={`system-badge ${objective.status === "cancelled" ? "bad" : "neutral"}`}>
                          {objective.status.replace(/_/g, " ")}
                        </span>
                      </td>
                      <td>
                        {objective.feasibility.verdict ? (
                          <>
                            <span className="system-badge warn">
                              {String(objective.feasibility.verdict).replace(/_/g, " ")}
                            </span>
                            <br />
                            <small>
                              {objective.feasibility.required_annual_return_pct
                                ? `${objective.feasibility.required_annual_return_pct}% a year required`
                                : ""}
                            </small>
                          </>
                        ) : (
                          "no financial target"
                        )}
                      </td>
                      <td>
                        {objective.plan.tasks.length} task(s)
                        {objective.plan.approvals_required.length > 0 && (
                          <>
                            <br />
                            <small>{objective.plan.approvals_required.length} need approval</small>
                          </>
                        )}
                      </td>
                      <td>{when(objective.created_at)}</td>
                      <td>
                        {objective.status !== "cancelled" && (
                          <button
                            type="button"
                            className="button"
                            onClick={async () => {
                              await cancelSuperAgentObjective(objective.id);
                              await load(() => true);
                            }}
                          >
                            Cancel
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="system-state">
            {objectives[0]?.evidence.executor_note ??
              "No autonomous executor runs an objective in this release; a task records agreed work."}
          </div>

          {inventory && (
            <>
              <h3 className="system-subtitle">
                <ShieldCheck size={15} /> Cryptographic inventory
              </h3>
              <div className={`system-state ${inventory.summary.quantum_safe ? "ok" : "warn"}`}>
                {inventory.summary.statement}
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Purpose</th>
                      <th>Algorithm</th>
                      <th>Post-quantum status</th>
                      <th>Risk</th>
                      <th>Migration</th>
                    </tr>
                  </thead>
                  <tbody>
                    {inventory.entries.map((entry) => (
                      <tr key={entry.key}>
                        <td>
                          <strong>{entry.purpose}</strong>
                          <br />
                          <small>{entry.location}</small>
                        </td>
                        <td>{entry.algorithm}</td>
                        <td>
                          <span
                            className={`system-badge ${entry.quantum_status === "pqc_verified" ? "ok" : "warn"}`}
                          >
                            {entry.quantum_status.replace(/_/g, " ")}
                          </span>
                        </td>
                        <td>
                          <span className={`system-badge ${entry.risk === "high" ? "bad" : "neutral"}`}>
                            {entry.risk}
                          </span>
                        </td>
                        <td>{entry.migration}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="system-state">{inventory.standard_note}</div>
            </>
          )}
        </>
      )}
    </section>
  );
}
