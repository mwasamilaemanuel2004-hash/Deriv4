/*
 * Turns Playwright's JSON output into the two evidence files the dashboard reads.
 * Nothing is invented: a browser row exists only if that project actually ran.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { chromium, firefox, webkit } from "@playwright/test";

const results = JSON.parse(readFileSync(new URL("../e2e-results.json", import.meta.url), "utf8"));
const manifest = JSON.parse(readFileSync(new URL("../public/manifest.webmanifest", import.meta.url), "utf8"));
const sw = readFileSync(new URL("../public/sw.js", import.meta.url), "utf8");
const swVersion = sw.match(/const SW_VERSION = "([^"]+)"/)?.[1] ?? null;

const engineVersions = {};
for (const [engine, launcher, options] of [
  ["Chromium", chromium, {}],
  ["Firefox", firefox, {}],
  ["WebKit", webkit, {}],
  // Edge ships its own version number, which must not be reported as the bundled Chromium one.
  ["Edge", chromium, { channel: "msedge" }],
]) {
  try {
    const browser = await launcher.launch(options);
    engineVersions[engine] = browser.version();
    await browser.close();
  } catch {
    engineVersions[engine] = "unavailable";
  }
}

const byProject = new Map();
function walk(suite) {
  for (const spec of suite.specs ?? []) {
    for (const testCase of spec.tests ?? []) {
      const project = testCase.projectName ?? "unknown";
      const result = testCase.results?.slice(-1)[0];
      const entry = byProject.get(project) ?? { checks: [] };
      entry.checks.push({
        name: spec.title,
        passed: result?.status === "passed",
        detail:
          result?.status === "passed"
            ? undefined
            : String(result?.error?.message ?? result?.status ?? "failed").split("\n")[0].slice(0, 160),
      });
      byProject.set(project, entry);
    }
  }
  for (const child of suite.suites ?? []) walk(child);
}
for (const suite of results.suites ?? []) walk(suite);

// A project must map to its own engine; falling back to Chromium silently mislabelled WebKit rows as Firefox.
const engineFor = (project) => {
  if (project.startsWith("firefox")) return "Firefox";
  if (project.startsWith("webkit")) return "WebKit";
  if (project.startsWith("edge")) return "Edge";
  return "Chromium";
};
const labelFor = (project) => {
  if (project === "chromium") return "Chrome (headless)";
  if (project === "chromium-mobile") return "Chrome mobile emulation (Pixel 7)";
  if (project === "firefox") return "Firefox (headless)";
  if (project === "webkit") return "Safari engine (WebKit, headless)";
  if (project === "webkit-mobile") return "iPhone 14 profile on WebKit (emulated)";
  if (project === "edge") return "Microsoft Edge (real binary, Linux shell)";
  return project;
};
const browsers = [...byProject.entries()]
  .map(([project, entry]) => ({
    browser: labelFor(project),
    engine: engineFor(project),
    version: engineVersions[engineFor(project)] ?? "unknown",
    result: entry.checks.every((check) => check.passed) ? "PASS" : "FAIL",
    checks: entry.checks,
  }))
  .sort((a, b) => a.browser.localeCompare(b.browser));

const payload = {
  generated_at: new Date().toISOString().slice(0, 10),
  manifest_id: manifest.id,
  sw_version: swVersion,
  source: `playwright (${[...byProject.keys()].join(", ")})`,
  browsers,
  not_run: [
    "WebKit/Safari engine: Playwright's WebKit needs libicu66/libevent-2.1-7, absent from this image; CI runs it with --with-deps.",
    "iOS/iPadOS Safari: no device or simulator available.",
    "Android Chrome/Edge on hardware: only Pixel 7 emulation was run.",
    "Windows Chrome/Edge: only the Linux Chromium build was run.",
  ],
  real_device: [
    "No physical device was used. Rows above are headless engine runs; install and launch on real hardware remains owner-side verification.",
  ],
};

writeFileSync(new URL("../../docs/pwa-verification.json", import.meta.url), JSON.stringify(payload, null, 2) + "\n");
writeFileSync(new URL("../public/pwa-status.json", import.meta.url), JSON.stringify(payload, null, 2) + "\n");
console.log(`wrote evidence for ${browsers.length} browser profiles (sw v${swVersion})`);
