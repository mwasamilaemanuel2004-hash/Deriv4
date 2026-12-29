# MWASA AI desktop shell

Tauri v2 wrapper around the existing web client. It adds no trading logic: one backend, one Mother Brain.

```bash
cd frontend && npm ci && npm run build      # produces frontend/dist, which the shell bundles
cd ../desktop && npm ci
npm run dev                                  # local window
npm run build:windows                        # NSIS installer (run on Windows)
npm run build:linux                          # .deb + AppImage (run on Linux)
```

## Pointing it at your deployment

```bash
MWASA_APP_URL=https://your-mwasa-host.example npm run build:windows
```

Without `MWASA_APP_URL` the bundled frontend is shown and needs `VITE_API_BASE` at build time
(`VITE_API_BASE=https://your-host npm --prefix ../frontend run build`). With it, the window navigates to that
URL and the session cookie stays same-origin — the safer mode.

## What is verified

The installer is produced by `.github/workflows/build-apps.yml` on `windows-latest`; checksums land in
`docs/artifacts.json`. Nothing is signed: Windows SmartScreen will warn until a code-signing certificate is
configured (`TAURI_SIGNING_PRIVATE_KEY` + certificate in CI secrets).
