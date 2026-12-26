import { useEffect, useState } from "react";
import { AlertTriangle, Clock3, Gauge, ShieldCheck } from "lucide-react";
import { api, ApiError } from "./api";

type SessionState = "open" | "preferred" | "closed" | "always_open" | "off_hours";

interface MarketSession {
  division: string;
  label: string;
  state: SessionState;
  preferred_windows_utc: string[];
  preferred_windows_eat: string[];
  always_open: boolean;
  note: string;
}

interface SessionsResponse {
  at: string;
  timezone_note: string;
  markets: MarketSession[];
}

interface ScheduleResponse {
  phase: string;
  next_phase: string;
  next_transition: string;
  policy: { timezone: string; shutdown: string; restart: string };
}

interface PlanResponse {
  amount: string;
  currency: string;
  tier: string;
  tier_label: string;
  focus: string[];
  caution: string;
  growth: {
    verdict: string;
    required_annual_rate?: string;
    required_total_return?: string;
    reasons?: string[];
    note?: string;
  };
}

const STATE_LABEL: Record<SessionState, string> = {
  preferred: "Preferred",
  open: "Open",
  closed: "Closed",
  always_open: "Always open",
  off_hours: "Off hours",
};

function stateClass(state: SessionState) {
  if (state === "preferred") return "ok";
  if (state === "open" || state === "always_open") return "info";
  return "neutral";
}

function requiredRate(fraction: string) {
  const percent = Number(fraction) * 100;
  if (!Number.isFinite(percent)) return "—";
  if (percent >= 1000) return `${Math.round(percent).toLocaleString()}%`;
  return `${percent.toFixed(1)}%`;
}

const VERDICT_LABEL: Record<string, string> = {
  feasible: "Feasible",
  aggressive: "Aggressive",
  not_feasible: "Not feasible",
  invalid: "Invalid",
  not_requested: "No target given",
};

export function CapitalPanel() {
  const [schedule, setSchedule] = useState<ScheduleResponse | null>(null);
  const [scheduleUnavailable, setScheduleUnavailable] = useState(false);
  const [sessions, setSessions] = useState<SessionsResponse | null>(null);
  const [sessionsError, setSessionsError] = useState("");
  const [amount, setAmount] = useState("10");
  const [target, setTarget] = useState("20");
  const [days, setDays] = useState("30");
  const [plan, setPlan] = useState<PlanResponse | null>(null);
  const [planError, setPlanError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api<ScheduleResponse>("/schedule")
      .then((body) => {
        if (!cancelled) setSchedule(body);
      })
      .catch(() => {
        if (!cancelled) setScheduleUnavailable(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    api<SessionsResponse>("/capital/sessions")
      .then((body) => {
        if (!cancelled) setSessions(body);
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setSessionsError(
            reason instanceof ApiError ? reason.message : "Session windows could not be loaded.",
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function evaluate(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setPlanError("");
    try {
      const params = new URLSearchParams({ amount });
      if (target && days) {
        params.set("target", target);
        params.set("days", days);
      }
      setPlan(await api<PlanResponse>(`/capital/plan?${params.toString()}`));
    } catch (reason) {
      setPlan(null);
      setPlanError(reason instanceof ApiError ? reason.message : "The plan could not be evaluated.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-labelledby="capital-heading">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">CAPITAL AND TIME</span>
          <h2 id="capital-heading">Sessions and objectives</h2>
          <p>
            What the current hour allows, and what a target actually demands. The arithmetic is
            shown; no return is promised.
          </p>
          {schedule ? (
            <p className="cycle-line">
              Week phase: <strong>{schedule.phase}</strong> · shutdown {schedule.policy.shutdown} · restart{" "}
              {schedule.policy.restart} ({schedule.policy.timezone})
            </p>
          ) : scheduleUnavailable ? (
            <p className="cycle-line cycle-line--unavailable">Week phase: unavailable</p>
          ) : null}
        </div>
        <div className="panel-icon" aria-hidden="true">
          <Gauge size={18} />
        </div>
      </div>

      <div className="capital-grid">
        <div>
          <h3 className="capital-subhead">
            <Clock3 size={13} aria-hidden="true" /> Market sessions
          </h3>
          {sessionsError ? (
            <p className="notice error" role="alert">
              <AlertTriangle size={14} aria-hidden="true" /> {sessionsError}
            </p>
          ) : !sessions ? (
            <p className="muted" aria-busy="true">
              Loading session windows…
            </p>
          ) : (
            <>
              <ul className="session-list">
                {sessions.markets.map((market) => (
                  <li key={market.division}>
                    <div className="session-row">
                      <strong>{market.label}</strong>
                      <span className={`chip ${stateClass(market.state)}`}>
                        {STATE_LABEL[market.state] ?? market.state}
                      </span>
                    </div>
                    <span className="session-window">
                      {market.preferred_windows_eat.join(", ") || "no preferred window"}
                    </span>
                    <p className="session-note">{market.note}</p>
                  </li>
                ))}
              </ul>
              <p className="inline-help">{sessions.timezone_note}</p>
            </>
          )}
        </div>

        <div>
          <h3 className="capital-subhead">
            <ShieldCheck size={13} aria-hidden="true" /> Objective check
          </h3>
          <form className="plan-form" onSubmit={evaluate}>
            <label>
              Capital
              <input
                inputMode="decimal"
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
                aria-label="Capital amount"
              />
            </label>
            <label>
              Target
              <input
                inputMode="decimal"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
                aria-label="Target amount"
              />
            </label>
            <label>
              Days
              <input
                inputMode="numeric"
                value={days}
                onChange={(event) => setDays(event.target.value)}
                aria-label="Days to target"
              />
            </label>
            <button className="button primary" type="submit" disabled={busy || !amount}>
              {busy ? "Evaluating…" : "Evaluate"}
            </button>
          </form>

          {planError ? (
            <p className="notice error" role="alert">
              <AlertTriangle size={14} aria-hidden="true" /> {planError}
            </p>
          ) : null}

          {plan ? (
            <div className="plan-result">
              <div className="session-row">
                <strong>{plan.tier_label}</strong>
                <span className={`chip ${plan.growth.verdict === "feasible" ? "ok" : "warn"}`}>
                  {VERDICT_LABEL[plan.growth.verdict] ?? plan.growth.verdict}
                </span>
              </div>
              {plan.growth.required_annual_rate ? (
                <p className="plan-figure">{requiredRate(plan.growth.required_annual_rate)} a year required</p>
              ) : null}
              <ul className="plan-reasons">
                {(plan.growth.reasons ?? []).map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
              {plan.growth.note ? <p className="session-note">{plan.growth.note}</p> : null}
              <p className="session-note">{plan.caution}</p>
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
