import { useEffect, useState } from "react";
import { api, ApiError } from "./api";

interface MfaStatus {
  enrolled: boolean;
  verified: boolean;
  verification_available: boolean;
  supported_methods: string[];
  pending_enrolment: boolean;
  recovery_codes_remaining: number;
  locked_until: string | null;
  step_up_required: boolean;
  step_up_expires_at: string | null;
}

interface Enrolment {
  secret: string;
  provisioning_uri: string;
  note: string;
}

interface StepUp {
  verified_at: string;
  expires_at: string;
  method: string;
  note: string;
}

interface RecoveryCodes {
  recovery_codes: string[];
  note: string;
}

const CODE_LENGTH = 6;

function when(value: string | null): string {
  if (!value) return "";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

export function SecurityPanel() {
  const [status, setStatus] = useState<MfaStatus | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const [enrolment, setEnrolment] = useState<Enrolment | null>(null);
  const [confirmCode, setConfirmCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);

  const [stepUpCode, setStepUpCode] = useState("");
  const [rotateCode, setRotateCode] = useState("");
  const [password, setPassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [showDisable, setShowDisable] = useState(false);

  async function load() {
    try {
      setStatus(await api<MfaStatus>("/auth/mfa/status"));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not read the security state.");
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (reason) {
      setError(
        reason instanceof ApiError
          ? reason.message
          : reason instanceof Error
            ? reason.message
            : "The request failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  const startEnrolment = () =>
    run(async () => {
      setEnrolment(await api<Enrolment>("/auth/mfa/enroll", { method: "POST" }));
      setCodes(null);
    });

  const confirmEnrolment = () =>
    run(async () => {
      const result = await api<RecoveryCodes>("/auth/mfa/confirm", {
        method: "POST",
        body: JSON.stringify({ code: confirmCode }),
      });
      setCodes(result.recovery_codes);
      setEnrolment(null);
      setConfirmCode("");
      setNotice("Two-factor authentication is on. Store the recovery codes now.");
      await load();
    });

  const rotateCodes = () =>
    run(async () => {
      const result = await api<RecoveryCodes>("/auth/mfa/recovery-codes", {
        method: "POST",
        body: JSON.stringify({ code: rotateCode }),
      });
      setCodes(result.recovery_codes);
      setRotateCode("");
      setNotice("New recovery codes issued. The previous set no longer works.");
      await load();
    });

  const proveAgain = () =>
    run(async () => {
      const result = await api<StepUp>("/auth/mfa/step-up", {
        method: "POST",
        body: JSON.stringify({ code: stepUpCode }),
      });
      setStepUpCode("");
      setNotice(`Second factor proven. Sensitive actions are open until ${when(result.expires_at)}.`);
      await load();
    });

  const disable = () =>
    run(async () => {
      await api<MfaStatus>("/auth/mfa/disable", {
        method: "POST",
        body: JSON.stringify({ password, code: disableCode }),
      });
      setPassword("");
      setDisableCode("");
      setShowDisable(false);
      setCodes(null);
      setNotice("Two-factor authentication is off. Your password alone signs you in again.");
      await load();
    });

  return (
    <section className="panel" aria-labelledby="security-heading">
      <header className="panel-head">
        <div>
          <h2 id="security-heading">Security</h2>
          <p className="muted">
            A second factor is a code from an authenticator app. Without it, a password alone opens
            this account.
          </p>
        </div>
        {status && (
          <span className={status.verified ? "system-badge ok" : "system-badge warn"} data-testid="mfa-state">
            {status.verified ? "two-factor on" : "password only"}
          </span>
        )}
      </header>

      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}
      {notice && <div className="notice success">{notice}</div>}

      {!status && !error && <p className="muted">Reading the security state...</p>}

      {status && (
        <>
          <dl className="kv">
            <dt>Enrolment</dt>
            <dd>
              {status.verified
                ? "confirmed"
                : status.pending_enrolment
                  ? "started, waiting for a code"
                  : "none"}
            </dd>
            <dt>Verification</dt>
            <dd>{status.verification_available ? "available" : "unavailable in this build"}</dd>
            <dt>Recovery codes left</dt>
            <dd>{status.recovery_codes_remaining}</dd>
            {status.verified && (
              <>
                <dt>Sensitive actions</dt>
                <dd data-testid="step-up-state">
                  {status.step_up_required
                    ? "blocked until you prove the factor again"
                    : status.step_up_expires_at
                      ? `open until ${when(status.step_up_expires_at)}`
                      : "no proof recorded"}
                </dd>
              </>
            )}
            {status.locked_until && (
              <>
                <dt>Locked until</dt>
                <dd>{when(status.locked_until)}</dd>
              </>
            )}
          </dl>

          {!status.verified && (
            <div className="stack">
              <button className="button primary" onClick={startEnrolment} disabled={busy}>
                {status.pending_enrolment ? "Restart enrolment" : "Enable two-factor"}
              </button>
              <p className="muted">
                The secret is shown once. Add it to your authenticator before confirming.
              </p>
            </div>
          )}

          {enrolment && (
            <div className="stack" data-testid="enrolment">
              <p>
                Add this account to your authenticator. If it accepts a setup URI, paste the link;
                otherwise type the secret.
              </p>
              <label>
                Secret
                <input readOnly value={enrolment.secret} aria-label="TOTP secret" />
              </label>
              <label>
                Setup URI
                <input readOnly value={enrolment.provisioning_uri} aria-label="Setup URI" />
              </label>
              <label>
                Code from the app
                <input
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={CODE_LENGTH}
                  value={confirmCode}
                  onChange={(event) => setConfirmCode(event.target.value.replace(/\D/g, ""))}
                  placeholder="123456"
                />
              </label>
              <button
                className="button primary"
                onClick={confirmEnrolment}
                disabled={busy || confirmCode.length !== CODE_LENGTH}
              >
                Confirm and turn on
              </button>
              <p className="muted">{enrolment.note}</p>
            </div>
          )}

          {codes && (
            <div className="stack" data-testid="recovery-codes">
              <p>
                Recovery codes. Each works once, and this is the only time they are shown. Store
                them offline.
              </p>
              <ul className="code-list">
                {codes.map((code) => (
                  <li key={code}>
                    <code>{code}</code>
                  </li>
                ))}
              </ul>
              <button className="button" onClick={() => setCodes(null)}>
                I have stored them
              </button>
            </div>
          )}

          {status.verified && status.step_up_required && (
            <div className="stack" data-testid="step-up-form">
              <p className="muted">
                A live order or a role change needs a code proven in the last five minutes. Your
                session stays open.
              </p>
              <label>
                Code to unlock sensitive actions
                <input
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={CODE_LENGTH}
                  value={stepUpCode}
                  onChange={(event) => setStepUpCode(event.target.value.replace(/\D/g, ""))}
                  placeholder="123456"
                />
              </label>
              <button
                className="button primary"
                onClick={proveAgain}
                disabled={busy || stepUpCode.length !== CODE_LENGTH}
              >
                Prove the factor again
              </button>
            </div>
          )}

          {status.verified && (
            <div className="stack">
              <label>
                Regenerate recovery codes with a current code
                <input
                  inputMode="numeric"
                  maxLength={CODE_LENGTH}
                  value={rotateCode}
                  onChange={(event) => setRotateCode(event.target.value.replace(/\D/g, ""))}
                  placeholder="123456"
                />
              </label>
              <button
                className="button"
                onClick={rotateCodes}
                disabled={busy || rotateCode.length !== CODE_LENGTH}
              >
                Issue new recovery codes
              </button>

              {!showDisable ? (
                <button className="button danger" onClick={() => setShowDisable(true)}>
                  Turn off two-factor
                </button>
              ) : (
                <div className="stack" data-testid="disable-form">
                  <p className="muted">
                    Turning this off needs your password and a current code, so a borrowed session
                    cannot do it.
                  </p>
                  <label>
                    Password
                    <input
                      type="password"
                      autoComplete="current-password"
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                    />
                  </label>
                  <label>
                    Code
                    <input
                      inputMode="numeric"
                      maxLength={CODE_LENGTH}
                      value={disableCode}
                      onChange={(event) => setDisableCode(event.target.value.replace(/\D/g, ""))}
                    />
                  </label>
                  <button
                    className="button danger"
                    onClick={disable}
                    disabled={busy || !password || disableCode.length !== CODE_LENGTH}
                  >
                    Confirm turn off
                  </button>
                  <button className="button" onClick={() => setShowDisable(false)}>
                    Cancel
                  </button>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
