# Platform status

One backend, one Mother Brain, several front ends. Every row below states what this repository can prove today.

| Platform | Status | Evidence / dependency |
| --- | --- | --- |
| Web application | AVAILABLE | `frontend/` built with Vite, served by `frontend/nginx.conf`; `/` answers 200 on the running stack |
| Installable web app (PWA) | INSTALLABLE | `frontend/public/manifest.webmanifest`, `sw.js`, three icons; both are copied into `dist/` and served |
| Android APK / AAB | BUILD_REQUIRED | no Android project, no Android SDK in this environment, signing key absent |
| iOS app | SIGNING_REQUIRED | requires macOS + Xcode + Apple developer account; iOS installs via Safari → Add to Home Screen meanwhile |
| Windows installer | BUILD_REQUIRED | no Tauri/Electron project yet; a Windows CI runner would be needed for the artifact |
| Electron/Tauri shell | NOT_IMPLEMENTED | deliberately deferred: the PWA already covers install-on-desktop for Chromium browsers |

The dashboard "Applications" panel renders exactly this table and only shows an install path that exists.

## What a real wrapper needs (dependency order)

1. `capacitor.config.ts` pointing at the built `dist/`, plus `@capacitor/*` platforms added.
2. A deep-link scheme (`mwasa://`) registered with the backend allow-list before any OAuth callback is used.
3. Android signing keystore as a CI secret (`ANDROID_KEYSTORE_BASE64`, alias, passwords) — never committed.
4. iOS: Xcode project, bundle id, provisioning profile, `Info.plist` keychain sharing; all on a macOS runner.
5. Tauri: `src-tauri/` with a Windows target, plus the updater public key.

None of those steps is faked in this repository. When they land, `PlatformPanel.tsx` gets the real status and
download link in the same commit as the artifact.

## Real-time transport

WebSocket is **not** implemented. The dashboard polls (`/api/venues`, `/api/connections`, `/api/markets`) and
the polling intervals are visible in `Dashboard.tsx`. A shared `/api/stream` endpoint is the next step and is
registered as an open item in `docs/connector-inventory.md`.
