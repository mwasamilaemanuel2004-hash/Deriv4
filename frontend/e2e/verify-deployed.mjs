/*
 * Verifies the deployed HTTPS origin with a real browser: Chrome's own installability verdict, the manifest the
 * browser parsed, service worker control and CSP violations. Run: node e2e/verify-deployed.mjs <url>
 */
import { chromium } from "@playwright/test";
import { writeFileSync } from "node:fs";

const url = process.argv[2];
if (!url) {
  console.error("usage: node e2e/verify-deployed.mjs <https-url>");
  process.exit(2);
}

const browser = await chromium.launch();
const context = await browser.newContext();
const page = await context.newPage();
const consoleErrors = [];
const cspViolations = [];
page.on("console", (message) => {
  const text = message.text();
  if (message.type() === "error") consoleErrors.push(text.slice(0, 300));
  if (/Content Security Policy/i.test(text)) cspViolations.push(text.slice(0, 300));
});

const session = await context.newCDPSession(page);
await page.goto(url, { waitUntil: "load", timeout: 60_000 });

const manifest = await session.send("Page.getAppManifest");
const installability = await session.send("Page.getInstallabilityErrors");
const manifestIcons = await session.send("Page.getManifestIcons").catch(() => ({ primaryIcon: null }));

const origin = new URL(url).origin;
// Poll inside the page: an outer waitForFunction raced with activation and reported "no worker" while one was live.
let worker = { supported: false };
try {
  worker = await page.evaluate(async () => {
    if (!("serviceWorker" in navigator)) return { supported: false };
    const deadline = Date.now() + 30_000;
    let registration = await navigator.serviceWorker.getRegistration();
    while (Date.now() < deadline) {
      registration = await navigator.serviceWorker.getRegistration();
      if (registration?.active?.state === "activated") break;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    return {
      supported: true,
      scope: registration?.scope ?? null,
      state: registration?.active?.state ?? null,
      controller: navigator.serviceWorker.controller?.state ?? null,
      script: registration?.active?.scriptURL ?? null,
      caches: await caches.keys(),
    };
  });
} catch (error) {
  worker = { supported: false, error: String(error).slice(0, 200) };
}

const rendered = await page.evaluate(() => ({
  rootChildren: document.getElementById("root")?.childElementCount ?? 0,
  authVisible: Boolean(document.querySelector(".auth-card")),
  fontsLoaded: document.fonts ? document.fonts.status : "unsupported",
}));

// Real offline launch on the deployed origin: network down, navigation served by the worker's cached shell.
await context.setOffline(true);
let offlineShell = { ok: false };
try {
  await page.goto(origin + "/", { waitUntil: "domcontentloaded", timeout: 30_000 });
  offlineShell = await page.evaluate(() => ({
    ok: (document.getElementById("root")?.childElementCount ?? 0) > 0,
    title: document.title,
  }));
} catch (error) {
  offlineShell = { ok: false, error: String(error).slice(0, 200) };
} finally {
  await context.setOffline(false);
}

const parsed = manifest.data ? JSON.parse(manifest.data) : {};
// The white-screen defect, checked against the deployment itself: a 2xx with an unusable body must produce a
// recovery notice, never a blank page and never a guessed balance.
const resilience = { checked: false, ok: false, detail: "" };
try {
  const broken = await context.newPage();
  await broken.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/auth/me") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ id: 1, email: "probe@example.com" }),
      });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "ok" }) });
  });
  await broken.goto(origin + "/", { waitUntil: "load", timeout: 60_000 });
  await broken.waitForSelector("text=Some data could not be verified", { timeout: 30_000 });
  const balance = await broken.locator(".balance-card .stat-value").innerText();
  const root = await broken.evaluate(() => document.getElementById("root")?.childElementCount ?? 0);
  resilience.checked = true;
  resilience.ok = root > 0 && balance.trim() === "—";
  resilience.detail = `root children=${root}, balance cell="${balance.trim()}"`;
  await broken.close();
} catch (error) {
  resilience.detail = String(error).split("\n")[0].slice(0, 200);
}

const report = {
  verified_at: new Date().toISOString(),
  url,
  origin,
  https: origin.startsWith("https:"),
  secure_context: await page.evaluate(() => window.isSecureContext),
  manifest_url: manifest.url ?? null,
  manifest_errors: manifest.errors ?? [],
  manifest_id: parsed.id ?? null,
  manifest_display: parsed.display ?? null,
  manifest_icons: (parsed.icons ?? []).map((icon) => `${icon.sizes} ${icon.type} ${icon.purpose ?? "any"}`),
  manifest_primary_icon_rendered: Boolean(manifestIcons.primaryIcon),
  installability_errors: installability.installabilityErrors ?? [],
  installable: (installability.installabilityErrors ?? []).length === 0,
  service_worker: worker,
  rendered,
  offline_launch: offlineShell,
  malformed_api_recovery: resilience,
  csp_violations: cspViolations,
  console_errors: consoleErrors.filter((line) => !/favicon|manifest/i.test(line)),
};

const payload = JSON.stringify(report, null, 2) + "\n";
writeFileSync(new URL("../../docs/pwa-live-verification.json", import.meta.url), payload);
writeFileSync(new URL("../public/pwa-live.json", import.meta.url), payload);
console.log(JSON.stringify(report, null, 2));
await browser.close();
