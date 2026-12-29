# Platform status

One backend, one Mother Brain, several clients. Every row states what this repository can prove today, and each
`VERIFIED` row links to a file that was downloaded anonymously and hashed after upload.

Release: <https://github.com/mwasamilaemanuel2004-hash/Deriv4/releases/tag/v0.1.0-phase6> (pre-release, unsigned).
Build: `.github/workflows/build-apps.yml`, run 52539511679, branch `feature/provider-catalogue-permissions`.

| Platform | Status | Artifact | Size | SHA-256 |
| --- | --- | --- | --- | --- |
| Web application | AVAILABLE | served by nginx in this deployment | — | — |
| Installable web app (PWA) | INSTALLABLE | `manifest.webmanifest` + `sw.js` + icons | — | — |
| Windows 10/11 x64 | VERIFIED | `MWASA-AI_0.1.0_windows-x64-setup.exe` (NSIS) | 1,186,229 B | `adc40810eefc49dc6fed374d14368a0cae8294d47c1efcdc731a4798e820c3cc` |
| Windows 10/11 x64 | VERIFIED | `MWASA-AI_0.1.0_windows-x64-portable.exe` | 3,168,256 B | `1d00d6e1d4dc0d4fec7ef66f05e81c121fb9d91836a7460ea7ce4eb0793aa6de` |
| Linux amd64 | VERIFIED | `MWASA-AI_0.1.0_linux-amd64.deb` | 1,596,100 B | `e56ccb8d80ef3f369e1b86fd812bbcfed5604ef333b1ff3679f9719fb544277e` |
| Linux amd64 | VERIFIED | `MWASA-AI_0.1.0_linux-amd64.AppImage` | 85,228,024 B | `863815a3b50dcc69bd54ed52b6e64b87de2bfcd5bb20eb47ef6479fda179a096` |
| Android | VERIFIED | `MWASA-AI_0.1.0_android-debug.apk` | 3,843,666 B | `aa16ff19e206c1e775e1cefc416b08b06b9e2a6d4f7f72a0adcc91f2b14d1643` |
| Android (Play upload) | VERIFIED | `MWASA-AI_0.1.0_android-release.aab` (unsigned) | 2,849,229 B | `9f37bc28d5407ed5f8d97c2a4df4a13791b48f600f2a60632d5b80d8ff801f11` |
| iOS / iPadOS | SIGNING_REQUIRED | no IPA; Safari → Add to Home Screen works | — | — |
| macOS desktop | BUILD_REQUIRED | Tauri can build it; must run on macOS | — | — |

`frontend/public/artifacts.json` holds the same data, and the dashboard Installation Centre renders it. A
download button appears only for a `VERIFIED` row that also has a URL.

## What was verified, and how

- **Anonymous round-trip**: each asset was downloaded over HTTPS with no token, then hashed locally; the six
  hashes matched the ones CI computed. The files are therefore public and intact.
- **Windows setup**: starts with `MZ` (PE) and contains the `Nullsoft` installer marker.
- **Windows portable**: PE executable.
- **.deb**: `!<arch>` with `debian-binary 2.0` and `control.tar.gz` — a valid Debian 2.0 package.
- **AppImage**: ELF executable.
- **APK**: zip, 497 entries, contains `AndroidManifest.xml`, `classes.dex` and the bundled web client under
  `assets/public/`; the string `ai.mwasa.mobile` is present.
- **AAB**: zip, 498 entries, `base/manifest/AndroidManifest.xml` plus `base/assets/public/...`.

Not verified: nobody executed an installer on a physical Windows, Android, iOS or Linux desktop in this
environment. The environment is a headless Linux container with no display, no Android device and no signing
certificates. Treat "install and launch" as owner-side verification.

## Installation

```bash
# Windows
run MWASA-AI_0.1.0_windows-x64-setup.exe        # per-user, no admin; SmartScreen warns (unsigned)
# Linux
sudo dpkg -i MWASA-AI_0.1.0_linux-amd64.deb
chmod +x MWASA-AI_0.1.0_linux-amd64.AppImage && ./MWASA-AI_0.1.0_linux-amd64.AppImage
# Android
adb install MWASA-AI_0.1.0_android-debug.apk     # or open the file with unknown sources enabled
# iPhone / iPad
Safari → this deployment → Share → Add to Home Screen
```

## Pointing a client at your backend

The shells are thin clients of the existing app, so they need one URL:

```bash
MWASA_APP_URL=https://your-mwasa-host.example npm --prefix desktop run build:windows
```

Without it, the bundled copy of the frontend is shown and needs `VITE_API_BASE` at build time. With it, the
window loads that deployment and the httpOnly session cookie stays same-origin. The shells never store broker
credentials; those stay encrypted in `venue_connections` on the server.

## Build pipeline

`.github/workflows/build-apps.yml` runs four jobs on every push to this branch: `pwa-check` (asserts manifest,
service worker and icons are shipped and that the manifest is standalone), `desktop-windows` (NSIS + portable,
SHA-256 metadata), `desktop-linux` (.deb + AppImage), `android` (`cap add android`, then
`assembleDebug bundleRelease`). Signing is not configured: no keystore, no certificate and no Apple account exist,
so the AAB is unsigned and the Windows binaries are unsigned. Those are the real blockers behind
`SIGNING_REQUIRED`.

## Reproducibility

Not proven. Two runs of the same workflow produced different hashes because the frontend content changed between
them and because embedded build timestamps differ. Each release records the hash of the file it actually shipped;
that is the contract users verify.
