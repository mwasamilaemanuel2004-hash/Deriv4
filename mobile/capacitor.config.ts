import type { CapacitorConfig } from "@capacitor/cli";

/*
 * Two supported modes, chosen at sync time:
 *  - MWASA_APP_URL set  -> the WebView loads that deployment, so the session cookie stays same-origin.
 *  - unset              -> the bundled copy of the web client is used; it needs VITE_API_BASE baked into the
 *                          frontend build to reach a backend.
 * No credentials are stored by the wrapper itself; the WebView keeps the same httpOnly cookie the website uses.
 */
const appUrl = (process.env.MWASA_APP_URL ?? "").trim();

const config: CapacitorConfig = {
  appId: "ai.mwasa.mobile",
  appName: "MWASA AI",
  webDir: "../frontend/dist",
  backgroundColor: "#101820",
  android: {
    allowMixedContent: false,
    captureInput: true,
  },
  ...(appUrl ? { server: { url: appUrl, cleartext: false, androidScheme: "https" } } : {}),
};

export default config;
