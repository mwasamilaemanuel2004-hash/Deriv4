import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = process.cwd();
const manifestPath = resolve(root, "public/manifest.webmanifest");
const htmlPath = resolve(root, "index.html");
const workerPath = resolve(root, "public/sw.js");
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const html = readFileSync(htmlPath, "utf8");
const worker = readFileSync(workerPath, "utf8");

assert.equal(manifest.name, "MWASA AI / ESMH.TRADE", "manifest must use the product identity");
assert.equal(manifest.start_url, "/", "installed app must start at the application root");
assert.equal(manifest.scope, "/", "installed app scope must cover the application root");
assert.equal(manifest.display, "standalone", "manifest must request standalone display");
assert.ok(Array.isArray(manifest.icons) && manifest.icons.length > 0, "manifest must declare an icon");

for (const icon of manifest.icons) {
  assert.ok(icon.src.startsWith("/") && !icon.src.includes(".."), "icon path must stay inside the app root");
  assert.ok(existsSync(resolve(root, "public", icon.src.replace(/^\//, ""))), `manifest icon is missing: ${icon.src}`);
  assert.ok(icon.sizes === "any" || /^(\d+x\d+)(\s+\d+x\d+)*$/.test(icon.sizes), "icon sizes must be explicit or scalable");
}

assert.match(html, /rel="manifest"\s+href="\/manifest\.webmanifest"/, "HTML must link the manifest");
assert.match(html, /rel="icon"[^>]+href="\/icons\/mwasa-ai\.svg"/, "HTML must link the app icon");
assert.match(worker, /\/manifest\.webmanifest/, "offline shell must cache the manifest");
assert.match(worker, /\/icons\/mwasa-ai\.svg/, "offline shell must cache the app icon");
assert.match(worker, /pathname\.startsWith\("\/api"\)/, "service worker must bypass API responses");
assert.doesNotMatch(worker, /cache\.put\([^\n]*\/api/, "API responses must never be cached");

process.stdout.write("PWA contract: manifest, icon assets, document links and API cache boundary passed.\n");
