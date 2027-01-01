# Stage 9 — Platform builds and installability

**State:** `PLANNED / PARTIAL`  
**Inspection date:** 2027-01-01

## Existing frontend delivery surface

- Vite build, TypeScript build, Vitest, ESLint, typecheck and bundle-secret check scripts are declared in `frontend/package.json`.
- `frontend/public/manifest.webmanifest` existed with an empty `icons` array.
- `frontend/public/sw.js` already provided an offline shell and intentionally did not cache API responses. This is important for a trading terminal: offline account data must not be presented as fresh.
- `frontend/index.html` had duplicate theme metadata and generic Deriv4 title/description.

## Implemented in this increment

- Added `frontend/public/icons/mwasa-ai.svg`.
- Updated the manifest with stable app identity, scope, standalone display and the scalable icon.
- Updated document title, description, theme metadata, favicon and Apple touch icon.
- Bumped the service-worker shell cache and included the manifest/icon in the offline shell cache. API responses remain excluded.

## Still open

- Browser installability and Lighthouse/PWA audit on a built deployment.
- Confirm Apple touch icon compatibility and provide raster 180/192/512 variants if required by target browsers/stores.
- Android/iOS packaging route, signing keys, reproducible artifacts, store metadata and physical-device installation.
- Windows/macOS desktop packaging, signing and install tests.
- CI build/test/lint/typecheck/bundle-secret results on the exact current head.

**Acceptance:** PWA metadata changes are IMPLEMENTED, not yet VERIFIED as installable. Android, iOS and desktop builds remain PLANNED until reproducible signed artifacts and device evidence exist. No APK/IPA/desktop package is claimed.
