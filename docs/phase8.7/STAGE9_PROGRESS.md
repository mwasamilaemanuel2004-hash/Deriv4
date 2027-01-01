# Stage 9 — Platform builds and installability

**State:** `PWA_CONTRACT_TESTED / FRONTEND_BUILD_AND_TESTS_PASSED / NATIVE_BUILDS_DATA_REQUIRED / PARTIAL`  
**Inspection date:** 2027-01-01

## Existing frontend delivery surface

- Vite build, TypeScript build, Vitest, ESLint, typecheck and bundle-secret check scripts.
- PWA manifest, scalable SVG icon, app metadata and offline shell.
- Service worker intentionally excludes API responses to avoid presenting stale account/trading data as fresh.

## Implemented in this increment

- Added `frontend/scripts/check-pwa.mjs`, a deterministic contract check for product identity, root scope/start URL, standalone display, icon declarations/assets, HTML manifest/icon links, offline shell inclusion and the API-cache exclusion.
- Added `npm run check:pwa` and wired it into the frontend CI job after the bundle-secret scan.
- No dependency was added and no signing key, binary package or platform artifact was fabricated.

## Remaining acceptance gates

- The exact-head frontend CI passed lint, typecheck/build, bundle-secret scan, the PWA contract check and frontend tests. A browser installability audit against a deployed HTTPS origin is still required.
- Verify platform-specific icon requirements; add raster 180/192/512 assets if required by target browser/store packaging.
- Produce reproducible signed Android, iOS, Windows and macOS artifacts using the approved signing infrastructure.
- Install and test on physical devices. Source code and a successful web build are not proof of APK/IPA/desktop installation.

**Acceptance:** PWA contract validation is implemented and pending CI; native packaging and physical-device validation remain PLANNED / DATA_REQUIRED.
