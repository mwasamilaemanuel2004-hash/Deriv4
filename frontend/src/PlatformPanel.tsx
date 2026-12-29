import { useEffect, useState } from "react";

type PlatformStatus = "AVAILABLE" | "INSTALLABLE" | "BUILD_REQUIRED" | "SIGNING_REQUIRED";

interface Platform {
  name: string;
  status: PlatformStatus;
  detail: string;
  action?: { label: string; href: string };
}

/*
 * Only what this build can prove. An APK, an IPA and a Windows installer are not produced here (no Android
 * SDK, no macOS/Xcode, no Tauri/Electron project), so they are labelled BUILD_REQUIRED instead of showing a
 * download button that would 404.
 */
const platforms: Platform[] = [
  {
    name: "Web application",
    status: "AVAILABLE",
    detail: "This build, served by the existing nginx container. Nothing to install.",
  },
  {
    name: "Installable web app (PWA)",
    status: "INSTALLABLE",
    detail:
      "manifest.webmanifest + service worker + icons ship with the frontend. Android/desktop: browser menu → Install. iOS Safari: Share → Add to Home Screen.",
  },
  {
    name: "Android app (APK / AAB)",
    status: "BUILD_REQUIRED",
    detail:
      "No Android project exists yet. Needs a Capacitor wrapper around this frontend plus an Android SDK and a signing key.",
  },
  {
    name: "iOS app",
    status: "SIGNING_REQUIRED",
    detail:
      "Needs macOS + Xcode + an Apple developer account. Until then iOS installs through Safari → Add to Home Screen.",
  },
  {
    name: "Windows desktop app",
    status: "BUILD_REQUIRED",
    detail:
      "No Tauri/Electron project exists yet. A Tauri wrapper plus a Windows runner in CI would produce the installer.",
  },
];

const classes: Record<PlatformStatus, string> = {
  AVAILABLE: "tested",
  INSTALLABLE: "tested",
  BUILD_REQUIRED: "data_required",
  SIGNING_REQUIRED: "blocked",
};

export function PlatformPanel() {
  const [installable, setInstallable] = useState<boolean | null>(null);

  useEffect(() => {
    // The manifest being served is the only installability signal the page can verify itself.
    fetch("/manifest.webmanifest", { method: "HEAD" })
      .then((response) => setInstallable(response.ok))
      .catch(() => setInstallable(false));
  }, []);

  return (
    <section className="panel" id="apps">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">WHERE TO RUN IT</div>
          <h2>Applications</h2>
          <p>
            One backend, one Mother Brain. This table lists what is actually built, not what is planned:
            install buttons appear only when an artifact exists.
          </p>
        </div>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Platform</th>
              <th>Status</th>
              <th>Notes</th>
            </tr>
          </thead>
          <tbody>
            {platforms.map((platform) => (
              <tr key={platform.name}>
                <td>
                  <strong>{platform.name}</strong>
                </td>
                <td>
                  <span className={`provider-status ${classes[platform.status]}`}>{platform.status}</span>
                </td>
                <td>
                  <small>{platform.detail}</small>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="venue-footnote">
        {installable === null
          ? "Checking the web manifest…"
          : installable
            ? "Web manifest served: browsers can install this app."
            : "Web manifest not served by this deployment; installability is not confirmed."}
      </p>
    </section>
  );
}
