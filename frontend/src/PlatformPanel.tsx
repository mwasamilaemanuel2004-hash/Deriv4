import { useEffect, useState } from "react";

type PlatformStatus =
  | "AVAILABLE"
  | "INSTALLABLE"
  | "BUILD_REQUIRED"
  | "BUILDING"
  | "TESTING"
  | "VERIFIED"
  | "FAILED"
  | "BLOCKED"
  | "SIGNING_REQUIRED"
  | "UNAVAILABLE";

interface Artifact {
  platform: string;
  name: string;
  status: PlatformStatus;
  version?: string;
  build?: string;
  arch?: string;
  size_bytes?: number;
  sha256?: string;
  url?: string;
  instructions?: string;
  verified_at?: string;
  detail?: string;
  compatibility?: string;
  limitations?: string;
  verification?: {
    link_status?: number;
    size_matches?: boolean;
    sha256_matches?: boolean;
    checked_at?: string;
  };
}

interface ArtifactCatalogue {
  version?: string;
  built_from_commit?: string;
  checksums_verified_at?: string;
  generated_at?: string;
  artifacts: Artifact[];
}

const classes: Record<PlatformStatus, string> = {
  AVAILABLE: "tested",
  INSTALLABLE: "tested",
  VERIFIED: "tested",
  BUILDING: "data_required",
  TESTING: "data_required",
  BUILD_REQUIRED: "data_required",
  SIGNING_REQUIRED: "blocked",
  BLOCKED: "blocked",
  FAILED: "blocked",
  UNAVAILABLE: "blocked",
};

function humanSize(bytes?: number): string {
  if (!bytes) return "—";
  const mb = bytes / (1024 * 1024);
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(bytes / 1024).toFixed(0)} KB`;
}

/*
 * Everything here comes from artifacts.json, which is written only after a build produced a file and its
 * SHA-256 was computed. A row with status VERIFIED and no `url` is a bug, not a fallback: the panel refuses to
 * render a download button without both.
 */
const fallback: Artifact[] = [
  { platform: "web", name: "Web application", status: "AVAILABLE", detail: "Served by nginx from this deployment." },
  {
    platform: "pwa",
    name: "Installable web app (PWA)",
    status: "INSTALLABLE",
    detail:
      "Android/desktop: browser menu → Install. iOS Safari: Share → Add to Home Screen. Requires HTTPS.",
  },
  {
    platform: "android",
    name: "Android APK / AAB",
    status: "BUILD_REQUIRED",
    detail: "No verified artifact in artifacts.json yet; the CI job builds it on every push to this branch.",
  },
  {
    platform: "windows",
    name: "Windows desktop (x64)",
    status: "BUILD_REQUIRED",
    detail: "NSIS installer is built by CI on windows-latest; nothing is signed yet.",
  },
  {
    platform: "ios",
    name: "iOS / iPadOS",
    status: "SIGNING_REQUIRED",
    detail: "Native IPA needs macOS + Xcode + an Apple account. Safari Add to Home Screen works today.",
  },
];

export function PlatformPanel() {
  const [catalogue, setCatalogue] = useState<ArtifactCatalogue | null>(null);
  const [manifestOk, setManifestOk] = useState<boolean | null>(null);

  useEffect(() => {
    fetch("/manifest.webmanifest", { method: "HEAD" })
      .then((response) => setManifestOk(response.ok))
      .catch(() => setManifestOk(false));
    fetch("/artifacts.json", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: ArtifactCatalogue | null) => setCatalogue(data))
      .catch(() => setCatalogue(null));
  }, []);

  const artifacts = catalogue?.artifacts?.length ? catalogue.artifacts : fallback;

  return (
    <section className="panel" id="apps">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">INSTALLATION CENTRE</div>
          <h2>Applications</h2>
          <p>
            One backend, one Mother Brain, several clients. A download appears only when CI produced the file and
            its SHA-256 was recorded in <code>artifacts.json</code>.
          </p>
        </div>
        {catalogue?.version ? (
          <div className="stat">
            <span className="stat-label">Build</span>
            <strong>{catalogue.version}</strong>
            <small>{(catalogue.built_from_commit ?? "").slice(0, 7)}</small>
          </div>
        ) : null}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Platform</th>
              <th>Version</th>
              <th>Status</th>
              <th>Compatibility and limits</th>
              <th>Download</th>
            </tr>
          </thead>
          <tbody>
            {artifacts.map((artifact) => (
              <tr key={`${artifact.platform}-${artifact.name}`}>
                <td>
                  <strong>{artifact.name}</strong>
                  <br />
                  <small>{artifact.arch ?? artifact.platform}</small>
                </td>
                <td>{artifact.version ?? "—"}</td>
                <td>
                  <span className={`provider-status ${classes[artifact.status]}`}>{artifact.status}</span>
                </td>
                <td>
                  <small>{artifact.compatibility ?? artifact.detail ?? artifact.instructions ?? ""}</small>
                  {artifact.limitations ? (
                    <>
                      <br />
                      <small>Limits: {artifact.limitations}</small>
                    </>
                  ) : null}
                  {artifact.sha256 ? (
                    <>
                      <br />
                      <small title={artifact.sha256}>
                        SHA-256 {artifact.sha256.slice(0, 16)}… · {humanSize(artifact.size_bytes)}
                        {artifact.verification?.sha256_matches
                          ? ` · re-verified ${artifact.verification.checked_at}`
                          : " · not re-verified"}
                      </small>
                    </>
                  ) : null}
                </td>
                <td>
                  {artifact.url && artifact.status === "VERIFIED" ? (
                    <a className="link-button" href={artifact.url} rel="noreferrer">
                      Download
                    </a>
                  ) : (
                    <small>not published</small>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="venue-footnote">
        {manifestOk === null
          ? "Checking the web manifest…"
          : manifestOk
            ? "Web manifest served: this deployment is installable as a PWA."
            : "Web manifest not served; PWA installability is not confirmed."}
        {catalogue?.generated_at ? ` Artifact list generated ${catalogue.generated_at}.` : ""}
        {catalogue?.checksums_verified_at ? ` Checksums re-verified ${catalogue.checksums_verified_at}.` : ""}
      </p>
    </section>
  );
}
