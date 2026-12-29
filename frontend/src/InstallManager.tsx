import { useEffect, useState } from "react";
import { CheckCircle2, Download, RefreshCw, Smartphone, TriangleAlert } from "lucide-react";
import { applyUpdate, purgeCaches, promptInstall, subscribePwa, type InstallEnvironment } from "./pwa";

interface VerificationRow {
  browser: string;
  version: string;
  engine: string;
  result: string;
  checks: { name: string; passed: boolean; detail?: string }[];
}

interface LiveVerification {
  verified_at?: string;
  origin?: string;
  installable?: boolean;
  installability_errors?: string[];
  manifest_errors?: string[];
  offline_launch?: { ok?: boolean };
  csp_violations?: string[];
}

interface Verification {
  generated_at?: string;
  sw_version?: string;
  manifest_id?: string;
  browsers?: VerificationRow[];
  real_device: string[];
}

const stateLabel: Record<InstallEnvironment["state"], string> = {
  INSTALLED: "INSTALLED",
  PROMPTABLE: "INSTALLABLE",
  MANUAL_ONLY: "MANUAL ONLY",
  UNSUPPORTED: "NOT SUPPORTED",
};

const stateClass: Record<InstallEnvironment["state"], string> = {
  INSTALLED: "tested",
  PROMPTABLE: "tested",
  MANUAL_ONLY: "data_required",
  UNSUPPORTED: "blocked",
};

export function InstallManager() {
  const [env, setEnv] = useState<InstallEnvironment | null>(null);
  const [verification, setVerification] = useState<Verification | null>(null);
  const [live, setLive] = useState<LiveVerification | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => subscribePwa(setEnv), []);
  useEffect(() => {
    fetch("/pwa-status.json", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: Verification | null) => setVerification(data))
      .catch(() => setVerification(null));
    fetch("/pwa-live.json", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: LiveVerification | null) => setLive(data))
      .catch(() => setLive(null));
  }, []);

  if (!env) return null;

  async function install() {
    setBusy(true);
    setMessage("");
    try {
      const accepted = await promptInstall();
      setMessage(accepted ? "Install accepted. The app appears in your launcher shortly." : "Install dismissed.");
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "The install prompt failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" id="install">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">INSTALLATION ENGINE</div>
          <h2>This browser</h2>
          <p>
            Detected at runtime with feature detection: {env.browser} on {env.platform}.
          </p>
        </div>
        <span className={`provider-status ${stateClass[env.state]}`}>{stateLabel[env.state]}</span>
      </div>

      <div className="pwa-grid">
        <div className="pwa-fact">
          <span className="stat-label">Secure context</span>
          <strong>{env.secureContext ? "yes (HTTPS)" : "no"}</strong>
        </div>
        <div className="pwa-fact">
          <span className="stat-label">Service worker</span>
          <strong>{env.serviceWorker ? (env.serviceWorkerActive ? "controlling" : "registered") : "absent"}</strong>
          <small>version {env.serviceWorkerVersion ?? "—"}</small>
        </div>
        <div className="pwa-fact">
          <span className="stat-label">Display mode</span>
          <strong>{env.standalone ? "standalone" : "browser tab"}</strong>
        </div>
        <div className="pwa-fact">
          <span className="stat-label">Offline shell</span>
          <strong>{env.offlineCapable ? "available" : "unavailable"}</strong>
        </div>
      </div>

      {env.updateReady ? (
        <div className="notice warn">
          <RefreshCw size={15} /> A new version is ready.{" "}
          <button className="text-button" onClick={() => applyUpdate()}>
            Reload into it
          </button>
        </div>
      ) : null}

      {env.state === "PROMPTABLE" ? (
        <button className="button primary" onClick={() => void install()} disabled={busy}>
          <Download size={16} /> {busy ? "Waiting for the browser..." : "Install MWASA AI"}
        </button>
      ) : null}

      {message ? <div className="notice">{message}</div> : null}

      <ul className="pwa-instructions">
        {env.instructions.map((line) => (
          <li key={line}>
            {env.state === "INSTALLED" ? <CheckCircle2 size={14} /> : <Smartphone size={14} />} {line}
          </li>
        ))}
      </ul>

      {env.limitations.length ? (
        <ul className="pwa-limits">
          {env.limitations.map((line) => (
            <li key={line}>
              <TriangleAlert size={13} /> {line}
            </li>
          ))}
        </ul>
      ) : null}

      <div className="pwa-tools">
        <button className="button subtle small" onClick={() => void purgeCaches().then(() => setMessage("Caches cleared."))}>
          Clear offline caches
        </button>
        <button className="button subtle small" onClick={() => window.location.reload()}>
          Reload
        </button>
      </div>

      <div className="pwa-verification">
        <div className="eyebrow">LIVE INSTALLABILITY (CHROME VERDICT)</div>
        {live ? (
          <ul className="pwa-instructions">
            <li>
              {live.installable ? <CheckCircle2 size={14} /> : <TriangleAlert size={14} />} installability API:{" "}
              {live.installable ? "installable, 0 errors" : `${(live.installability_errors ?? []).length} error(s)`}
            </li>
            <li>
              {live.offline_launch?.ok ? <CheckCircle2 size={14} /> : <TriangleAlert size={14} />} offline launch on{" "}
              {live.origin ?? "this origin"}: {live.offline_launch?.ok ? "shell rendered" : "failed"}
            </li>
            <li>
              {(live.csp_violations ?? []).length === 0 ? <CheckCircle2 size={14} /> : <TriangleAlert size={14} />}{" "}
              CSP violations: {(live.csp_violations ?? []).length}
            </li>
          </ul>
        ) : (
          <p className="muted">No live verification file in this build; installability stays unclaimed here.</p>
        )}
        <div className="eyebrow">AUTOMATED BROWSER EVIDENCE</div>
        {verification ? (
          <>
            <p className="muted">
              Generated {verification.generated_at ?? "unknown"} · manifest id {verification.manifest_id ?? "—"} ·
              service worker v{verification.sw_version ?? "—"}
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Browser</th>
                    <th>Engine</th>
                    <th>Result</th>
                    <th>Checks</th>
                  </tr>
                </thead>
                <tbody>
                  {(verification.browsers ?? []).map((row) => {
                    const passed = row.checks.filter((check) => check.passed).length;
                    return (
                      <tr key={`${row.browser}-${row.version}`}>
                        <td>
                          <strong>{row.browser}</strong>
                          <br />
                          <small>{row.version}</small>
                        </td>
                        <td>{row.engine}</td>
                        <td>
                          <span className={`provider-status ${row.result === "PASS" ? "tested" : "blocked"}`}>
                            {row.result}
                          </span>
                        </td>
                        <td>
                          <small>
                            {passed}/{row.checks.length} passed
                          </small>
                          {row.checks
                            .filter((check) => !check.passed)
                            .slice(0, 2)
                            .map((check) => (
                              <small key={check.name} className="fail-line">
                                {check.name}: {check.detail ?? "failed"}
                              </small>
                            ))}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="venue-footnote">
              These are headless engine runs (Playwright), not physical devices.{" "}
              {(verification.real_device ?? []).join(" ")}
            </p>
          </>
        ) : (
          <p className="muted">
            No automated evidence file is published in this build, so browser compatibility stays unclaimed.
          </p>
        )}
      </div>
    </section>
  );
}
