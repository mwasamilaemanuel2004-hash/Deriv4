# PWA compatibility and installation

Statuses are separate on purpose and never collapse into "works": **SOURCE_IMPLEMENTED** (code exists),
**BUILD_SUCCESS** (the build produced the artifact), **AUTOMATED_TESTED** (an automated check ran),
**BROWSER_VERIFIED** (that browser engine itself agreed), **INSTALLATION_VERIFIED** (an install flow ran and the
result was observed), **PHYSICAL_DEVICE_VERIFIED** (real hardware), **OFFLINE_VERIFIED**, **UPDATE_VERIFIED**.

Evidence files: `docs/pwa-verification.json` (headless engines), `docs/pwa-live-verification.json` (deployed
origin), `docs/artifacts-verification.json` (download links and SHA-256 of every published binary). The dashboard
reads `frontend/public/pwa-status.json`, `frontend/public/pwa-live.json` and `frontend/public/artifacts.json`.

## Phase 6.10 acceptance matrix

`CI` = the `PWA compatibility` workflow, run `52562068707` (Phase 6.10): 49 unit tests, a header/MIME check
against the real nginx image, and 132 browser tests across six profiles, all PASS. `local` = this sandbox,
Linux x86_64, 88 browser tests on four binaries.

| Platform / browser | Version | SOURCE | BUILD | AUTOMATED | BROWSER | INSTALL | PHYSICAL | OFFLINE | UPDATE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Chrome desktop (Linux) | Chromium 131.0.6778.33 | yes | yes | 22/22 local | yes (CDP installability: 0 errors) | via `Page.getInstallabilityErrors` only | no | yes (real offline navigation) | yes (worker swap test) |
| Chrome mobile emulation (Pixel 7) | Chromium 131.0.6778.33 | yes | yes | 22/22 local | yes (viewport + touch emulation) | not a device | no | yes | yes |
| Microsoft Edge (Linux build) | Edge 159.0.4402.72 | yes | yes | 22/22 local + 22/22 CI | yes (real Edge binary) | not run | no | yes | yes |
| Firefox (Linux) | Firefox 132.0 | yes | yes | 22/22 local | yes (engine APIs, not install prompts) | not supported by Firefox | no | cache proven, navigation refused by harness | yes |
| Safari engine (Linux CI) | WebKit 18.2 | yes | yes | 22/22 CI | engine only | not run | no | cache proven, navigation refused by harness | yes |
| iPhone 14 profile (WebKit, emulated) | WebKit 18.2 | yes | yes | 22/22 CI | emulation only | not run | no | as above | yes |
| Safari macOS | unknown | yes | n/a | not run | no | no | no | no | no |
| iPadOS Safari | unknown | yes | n/a | not run | no | no | no | no | no |
| Android (real device, Chrome) | unknown | yes | APK/AAB built | no | no | no | no | no | no |
| Windows (Chrome or Edge) | unknown | yes | NSIS built | no | no | no | no | no | no |

What is deliberately not claimed: WebKit on Linux is not macOS Safari; Chromium is not Edge on Windows; an
emulated Pixel 7 is not an Android device; a green CI run is not an installation on hardware.

## Why installation was failing before this phase

These were real defects, not missing files:

1. **No PNG icon at all in the manifest.** Installability requires a PNG of at least 144 px; the manifest listed
   only SVG, so Chrome treated the app as not installable even though every URL returned 200.
2. **No maskable PNG.** Only an SVG maskable entry; Android launchers require a raster maskable icon.
3. **`apple-touch-icon` pointed at an SVG.** iOS ignores SVG here, so the Home Screen tile was blank.
4. **No `id`.** Install identity fell back to `start_url`, so changing the start URL would have created a second
   installed app instead of updating the first.
5. **The service worker cached `/index.html` cache-first.** After a deploy the old HTML kept pointing at hashed
   bundles that no longer existed: a blank app until the cache was cleared by hand.
6. **`skipWaiting()` on install.** A new worker hijacked live sessions, which is exactly what a mid-trade reload
   must not do; there was also no update UI and no way to apply an update.
7. **No shell precache.** The worker cached assets only as they were requested, so the *first* offline launch
   after a fresh install had no document to serve.
8. **No security headers.** No CSP, no `nosniff`, no `Referrer-Policy`, no `Permissions-Policy`.
9. **`sw.js` caching.** The worker's own script was cached without `Service-Worker-Allowed` or `no-cache`, so
   browser update checks were unreliable.
10. **`/api/` detection only covered the path prefix**, and non-GET/range/cross-origin requests were not excluded
    explicitly.

## What the current build does

| Concern | Implementation |
| --- | --- |
| Manifest | `id`, `name`, `short_name`, `lang`, `dir`, `start_url=?source=pwa`, `scope=/`, `display=standalone`, `display_override=[window-controls-overlay, standalone, minimal-ui]`, `theme_color`, `background_color`, `orientation`, `categories`, two shortcuts |
| Icons | PNG 192/512 (`any`), PNG 192/512 maskable with a 10% safe-zone pad, `apple-touch-icon.png` 180×180, plus an SVG fallback |
| Service worker | `SW_VERSION`-keyed caches, precached document + hashed bundle, network-first navigation, cache-first `/assets/*`, stale-while-revalidate for other same-origin GETs, `PURGE_CACHES`, `SKIP_WAITING` on request only, old-cache eviction on activate |
| Trading data | `/api/*` is never intercepted, never cached, and never served from cache; an offline API call fails instead of showing a stale balance |
| Updates | Page-owned `SKIP_WAITING`, `controllerchange` → reload, in-app banner, hourly `registration.update()` |
| Install UX | `beforeinstallprompt` captured and deferred, `appinstalled` handled, `display-mode` detection, per-browser instructions, no invented buttons |
| Security | CSP (`script-src 'self'`, fonts limited to Google Fonts, `frame-ancestors 'none'`), `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy` |

## Matrix

| Platform / browser | IMPLEMENTED | TESTED | BROWSER_VERIFIED | DEVICE_VERIFIED | INSTALLABLE | BLOCKED |
| --- | --- | --- | --- | --- | --- | --- |
| Chrome desktop (Chromium 131) | yes | 10/10 | yes (CDP `getInstallabilityErrors` = 0) | no | **yes** | — |
| Edge desktop | yes (same engine) | via Chromium | partial | no | expected | no Edge binary here |
| Chrome Android | yes | Pixel 7 emulation 10/10 | partial | **no** | expected | no physical device |
| Edge Android | yes (same engine) | no | no | no | unknown | no device |
| Firefox desktop 132 | yes | 10/10 | yes (scope/SW/update) | no | **no by design** (no prompt API) | Firefox has no install UI |
| Firefox Android | yes | no | no | no | manual menu entry | no device |
| Safari engine (WebKit 18.2, CI headless) | yes | 10/10 (`pwa-e2e` run 52550047148) | yes (scope/SW/update/offline caches) | no | Add to Dock on macOS 17+ | real macOS Safari and iOS not exercised |
| iPhone Safari | yes (manual instructions) | **no** | no | **no** | Add to Home Screen | no device or simulator |
| iPad Safari | yes (iPadOS detection) | **no** | no | **no** | Add to Home Screen | no device or simulator |

`installable: true` in `docs/pwa-live-verification.json` is Chrome's own verdict for
`https://work-1-cyzcoymhahblvhvy.prod-runtime.all-hands.dev`, with `installability_errors: []`. It is not a
substitute for installing on hardware.

## Automated evidence

`frontend/e2e/pwa.spec.ts`, run by `npm run test:pwa`:

| Check | Chromium | Chromium mobile | Firefox |
| --- | --- | --- | --- |
| manifest identity + PNG icons served | pass | pass | pass |
| apple-touch-icon 180×180 PNG | pass | pass | pass |
| worker registers at `/` and controls the page | pass | pass | pass |
| offline launch serves the shell | pass | pass | cache-content check (see below) |
| `/api/*` absent from caches, offline call fails | pass | pass | pass |
| new worker waits, then takes over on request | pass | pass | pass |
| older caches evicted | pass | pass | pass |
| standalone display detection | pass | pass | pass |
| 375 px layout without horizontal overflow | pass | pass | pass |
| session restore vs expiry routing | pass | pass | pass |

Known harness limitation: Playwright's Firefox offline emulation refuses service-worker-handled navigations
(`NS_ERROR_OFFLINE`), so Firefox proves the shell through cache contents instead. Chromium runs the real offline
navigation, both locally and against the deployed HTTPS origin.

CI: `.github/workflows/pwa-e2e.yml` runs the same suite on `ubuntu-22.04` with
`npx playwright install --with-deps chromium firefox webkit`, which is where WebKit/Safari-engine evidence comes
from. It fails the job if any browser profile is not `PASS`.

## Installation instructions by browser

| Where | How |
| --- | --- |
| Chrome / Edge desktop | Address-bar install icon, or the Install button in the Installation Centre |
| Chrome Android | Menu → Add to Home screen / Install app |
| Firefox desktop | No PWA install; use Chrome/Edge or the Tauri build |
| Firefox Android | Menu → Install (may be absent on Android 12+) |
| Safari macOS 17+ | File → Add to Dock |
| iPhone / iPad Safari | Share → Add to Home Screen (never an automatic prompt) |

## Remaining blockers

1. **WebKit/iOS/Safari evidence** needs a macOS runner or a device; this container cannot run WebKit.
2. **Installation on hardware** — no Windows/Android/iOS device is attached, so install-and-launch is owner-side.
3. **WebKit rows come from Linux CI**, not macOS Safari; the engine is the same but the shell is not.
4. **Signed distribution** — unchanged from Phase 6: no certificate or keystore exists for store installs.
5. **Edge-specific behaviour** — Chromium-based, but not exercised in an Edge binary here.
