import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"], ["json", { outputFile: "e2e-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:4173",
    trace: "off",
    screenshot: "off",
    serviceWorkers: "allow",
  },
  webServer: {
    command: "npx vite preview --port 4173 --host 127.0.0.1 --strictPort",
    url: "http://127.0.0.1:4173/manifest.webmanifest",
    reuseExistingServer: true,
    timeout: 60_000,
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "chromium-mobile", use: { ...devices["Pixel 7"] } },
    { name: "firefox", use: { ...devices["Desktop Firefox"] } },
    // WebKit needs extra system libraries; CI installs them with --with-deps, this sandbox cannot.
    ...(process.env.PW_WEBKIT
      ? [
          { name: "webkit", use: { ...devices["Desktop Safari"] } },
          // iPhone profile on the Safari engine: viewport and touch behaviour, not a real device.
          { name: "webkit-mobile", use: { ...devices["iPhone 14"] } },
        ]
      : []),
    // A real Edge binary (not Chromium wearing an Edge user agent). Opt-in because it is an extra download.
    ...(process.env.PW_EDGE ? [{ name: "edge", use: { ...devices["Desktop Edge"], channel: "msedge" } }] : []),
  ],
});
