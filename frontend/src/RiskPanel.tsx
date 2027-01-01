import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, ShieldAlert, ShieldQuestion } from "lucide-react";
import { api } from "./api";

/**
 * Risk Management.
 *
 * The numbers come from the server: the hard limits, the effective profile and the versions that produced it, the
 * decisions Risk Guardian actually made, and one explicit state per account. A state is never upgraded by this panel —
 * "UNVERIFIED" and "DATA_REQUIRED" are shown as they arrive, because a simulated balance is not a verified one.
 */

export type RiskState = "ACTIVE" | "BLOCKED" | "DEGRADED" | "DATA_REQUIRED" | "UNVERIFIED";

interface HardLimitsResponse {
  hard_limits: Record<string, string | boolean | null>;
  editable: boolean;
}

interface ProfileSummary {
  id: number;
  scope: string;
  version: number;
  enabled: boolean;
  parameters: Record<string, unknown>;
  account_id: number | null;
  strategy_key: string | null;
  environment: string | null;
  change_reason: string;
  created_at: string;
}

interface EffectiveResponse {
  parameters: Record<string, string>;
  versions: Record<string, number>;
  sources: string[];
  limits: Record<string, string | boolean | null>;
  precedence: string[];
  explanation: string;
}

interface Decision {
  id: number;
  verdict: string;
  reason_codes: string[];
  account_id: number | null;
  strategy_key: string;
  symbol: string;
  consumed: boolean;
  decided_at: string;
}

interface StatusResponse {
  state: RiskState;
  states?: RiskState[];
  reasons: string[];
  snapshot_age_seconds?: number;
  snapshot_ttl_seconds?: number;
}

const STATE_STYLE: Record<RiskState, { className: string; icon: typeof CheckCircle2 }> = {
  ACTIVE: { className: "pill good", icon: CheckCircle2 },
  BLOCKED: { className: "pill bad", icon: ShieldAlert },
  DEGRADED: { className: "pill warn", icon: AlertTriangle },
  DATA_REQUIRED: { className: "pill warn", icon: ShieldQuestion },
  UNVERIFIED: { className: "pill warn", icon: ShieldQuestion },
};

export function RiskPanel() {
  const [hard, setHard] = useState<HardLimitsResponse | null>(null);
  const [profiles, setProfiles] = useState<ProfileSummary[]>([]);
  const [effective, setEffective] = useState<EffectiveResponse | null>(null);
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [error, setError] = useState("");
  const [scope, setScope] = useState("USER");
  const [maxNotional, setMaxNotional] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError("");
    try {
      const [limits, listed, decided] = await Promise.all([
        api<HardLimitsResponse>("/risk/limits"),
        api<{ profiles: ProfileSummary[] }>("/risk/profiles"),
        api<{ decisions: Decision[] }>("/risk/decisions?limit=25"),
      ]);
      setHard(limits);
      setProfiles(listed.profiles);
      setDecisions(decided.decisions);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Risk data could not be loaded.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function inspect(profile: ProfileSummary) {
    if (profile.account_id === null || profile.strategy_key === null) return;
    setBusy(true);
    try {
      const [result, accountStatus] = await Promise.all([
        api<EffectiveResponse>(
          `/risk/effective?account_id=${profile.account_id}&strategy_key=${encodeURIComponent(
            profile.strategy_key,
          )}&venue=binance&environment=${profile.environment ?? "live"}`,
        ),
        api<StatusResponse>(`/risk/status?account_id=${profile.account_id}&venue=binance`),
      ]);
      setEffective(result);
      setStatus(accountStatus);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The effective profile could not be read.");
    } finally {
      setBusy(false);
    }
  }

  async function createVersion(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api<ProfileSummary>("/risk/profiles", {
        method: "POST",
        body: JSON.stringify({
          scope,
          parameters: maxNotional ? { max_notional: maxNotional } : {},
          reason,
          environment: "live",
        }),
      });
      setMaxNotional("");
      setReason("");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The profile version was refused.");
    } finally {
      setBusy(false);
    }
  }

  const states = useMemo(() => {
    if (!status) return [] as RiskState[];
    return status.states && status.states.length > 0 ? status.states : [status.state];
  }, [status]);

  return (
    <section className="panel" aria-label="Risk management">
      <header className="panel-header">
        <div>
          <h2>Risk management</h2>
          <p className="muted">
            Persisted, versioned limits. Each layer can only tighten the one above it, so no profile can relax a global
            hard limit.
          </p>
        </div>
      </header>

      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}

      <div className="grid two">
        <div>
          <h3>Global hard limits</h3>
          {hard === null ? (
            <p className="muted">Loading…</p>
          ) : (
            <>
              <p className="muted">Read-only: not editable through this API.</p>
              <dl className="kv">
                {Object.entries(hard.hard_limits).map(([name, value]) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd>{value === null ? "not configured" : String(value)}</dd>
                  </div>
                ))}
              </dl>
            </>
          )}
        </div>

        <div>
          <h3>Account risk status</h3>
          {status === null ? (
            <p className="muted">Inspect a profile to load the state for its account.</p>
          ) : (
            <>
              <div className="row">
                {states.map((state) => {
                  const style = STATE_STYLE[state] ?? STATE_STYLE.UNVERIFIED;
                  const Icon = style.icon;
                  return (
                    <span key={state} className={style.className}>
                      <Icon size={14} /> {state}
                    </span>
                  );
                })}
              </div>
              {status.reasons.length > 0 ? (
                <ul className="muted">
                  {status.reasons.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              ) : (
                <p className="muted">No restriction reported by the server.</p>
              )}
            </>
          )}
        </div>
      </div>

      <h3>Profiles</h3>
      {profiles.length === 0 ? (
        <p className="muted">No profile versions yet.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Scope</th>
              <th>Version</th>
              <th>Enabled</th>
              <th>Account</th>
              <th>Strategy</th>
              <th>Reason</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {profiles.map((profile) => (
              <tr key={profile.id}>
                <td>{profile.scope}</td>
                <td>v{profile.version}</td>
                <td>{profile.enabled ? "yes" : "no"}</td>
                <td>{profile.account_id ?? "—"}</td>
                <td>{profile.strategy_key ?? "—"}</td>
                <td>{profile.change_reason || "—"}</td>
                <td>
                  <button type="button" className="text-button" onClick={() => void inspect(profile)} disabled={busy}>
                    Inspect
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {effective ? (
        <div>
          <h3>Effective profile</h3>
          <p className="muted">{effective.explanation}</p>
          <p className="muted">
            From:{" "}
            {effective.sources.length === 0
              ? "no profile — hard limits only"
              : effective.sources.map((source) => source.replace(":", " v")).join(", ")}
          </p>
          <dl className="kv">
            {Object.entries(effective.parameters).map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}

      <form className="stack" onSubmit={createVersion}>
        <h3>New version</h3>
        <label>
          Scope
          <select value={scope} onChange={(event) => setScope(event.target.value)}>
            <option value="USER">USER</option>
            <option value="ACCOUNT">ACCOUNT</option>
            <option value="STRATEGY">STRATEGY</option>
            <option value="ACCOUNT_STRATEGY">ACCOUNT_STRATEGY</option>
          </select>
        </label>
        <label>
          Max notional
          <input
            inputMode="decimal"
            value={maxNotional}
            onChange={(event) => setMaxNotional(event.target.value)}
            placeholder="e.g. 250"
          />
        </label>
        <label>
          Reason
          <input value={reason} onChange={(event) => setReason(event.target.value)} placeholder="why this change" />
        </label>
        <button type="submit" className="button primary" disabled={busy}>
          Append version
        </button>
      </form>

      <h3>Recent risk decisions</h3>
      {decisions.length === 0 ? (
        <p className="muted">No decisions recorded.</p>
      ) : (
        <ul>
          {decisions.map((decision) => (
            <li key={decision.id}>
              <strong>{decision.verdict.toUpperCase()}</strong> {decision.symbol} · {decision.strategy_key} ·{" "}
              {decision.reason_codes.join(", ")} {decision.consumed ? "· used" : "· unused"}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
