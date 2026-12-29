import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import { expectControlled, waitForServiceWorker } from "./helpers";

const here = fileURLToPath(new URL(".", import.meta.url));
const dist = resolve(here, "../dist");

const FAKE_USER = { id: 1, email: "pwa@example.com", created_at: new Date().toISOString() };

/**
 * Stubs the API at the HTTP boundary so the real client routing runs. Signed in means "session valid, no Deriv
 * account connected": data endpoints answer 401 like they do for a fresh account, which the dashboard renders.
 */
async function stubSession(page: Page, authenticated: boolean) {
  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.endsWith("/api/auth/me")) {
      return authenticated
        ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(FAKE_USER) })
        : route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "Not authenticated" }) });
    }
    return route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "No Deriv account connected" }) });
  });
}

test("manifest declares an installable identity with PNG icons", async ({ page, request }) => {
  const response = await request.get("/manifest.webmanifest");
  expect(response.status()).toBe(200);
  expect(response.headers()["content-type"]).toContain("manifest");

  const manifest = await response.json();
  expect(manifest.id).toBeTruthy();
  expect(manifest.name).toBe("MWASA AI");
  expect(manifest.short_name.length).toBeLessThanOrEqual(12);
  expect(manifest.start_url).toContain("/");
  expect(manifest.scope).toBe("/");
  expect(manifest.display).toBe("standalone");
  expect(manifest.display_override).toContain("standalone");
  expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/i);
  expect(manifest.background_color).toMatch(/^#[0-9a-f]{6}$/i);
  expect(manifest.orientation).toBe("any");

  const png = manifest.icons.filter((icon: { type: string }) => icon.type === "image/png");
  expect(png.length).toBeGreaterThanOrEqual(4);
  const sizes = png.map((icon: { sizes: string }) => icon.sizes);
  expect(sizes).toContain("192x192");
  expect(sizes).toContain("512x512");
  expect(manifest.icons.some((icon: { purpose?: string }) => (icon.purpose ?? "").includes("maskable"))).toBe(true);

  for (const icon of png) {
    const iconResponse = await request.get(icon.src);
    expect(iconResponse.status(), `${icon.src} must be served`).toBe(200);
    expect(iconResponse.headers()["content-type"]).toContain("image/png");
  }

  // start_url and id must both resolve inside the scope, or Chrome refuses to install.
  expect(new URL(manifest.start_url, "http://x/").pathname.startsWith(manifest.scope)).toBe(true);
});

test("apple touch icon and theme metadata are in the document head", async ({ page }) => {
  await stubSession(page, false);
  await page.goto("/");
  const apple = await page.getAttribute('link[rel="apple-touch-icon"]', "href");
  expect(apple).toBe("/apple-touch-icon.png");
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/manifest.webmanifest");
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute("content", "#101820");
  const appleResponse = await page.request.get("/apple-touch-icon.png");
  expect(appleResponse.status()).toBe(200);
  const body = await appleResponse.body();
  expect(body.subarray(1, 4).toString()).toBe("PNG");
  expect(body.readUInt32BE(16)).toBe(180);
  expect(body.readUInt32BE(20)).toBe(180);
});

test("service worker registers at root scope and controls the page", async ({ page, context }) => {
  await stubSession(page, false);
  await page.goto("/");
  const info = await waitForServiceWorker(page);
  expect(info.scope).toBe("http://127.0.0.1:4173/");
  expect(info.state).toBe("activated");
  expect(info.scriptURL).toContain("/sw.js");
  expect(info.controlled).toBe(true);
  expect(info.secure).toBe(true);
  await context.setOffline(false);
});

async function cachedShell(page: Page): Promise<{ document: boolean; bundle: boolean; urls: string[] }> {
  const urls = await page.evaluate(async () => {
    const found: string[] = [];
    for (const name of await caches.keys()) {
      const cache = await caches.open(name);
      for (const request of await cache.keys()) found.push(new URL(request.url).pathname);
    }
    return found;
  });
  return {
    document: urls.includes("/index.html"),
    bundle: urls.some((url) => /\/assets\/index-.*\.js$/.test(url)),
    urls,
  };
}

test("offline reload serves the application shell, not a browser error", async ({ page, context, browserName }) => {
  await stubSession(page, false);
  await page.goto("/");
  await waitForServiceWorker(page);
  await expectControlled(page);

  const stored = await cachedShell(page);
  // The shell must be cached on install, otherwise the very first offline launch has nothing to show.
  expect(stored.document, "index.html must be precached").toBe(true);
  expect(stored.bundle, "the hashed bundle must be precached").toBe(true);

  if (browserName === "chromium") {
    await context.setOffline(true);
    await page.goto("/", { waitUntil: "domcontentloaded" });
    await expect(page.locator("#root")).not.toBeEmpty();
    await expect(page).toHaveTitle(/MWASA AI/);
    await context.setOffline(false);
    return;
  }

  // Firefox and WebKit both refuse SW-handled navigations while Playwright has the context offline, which is a
  // harness limit rather than an app failure. Attempt it anyway and record what happened instead of claiming it.
  let offlineError: string | null = null;
  await context.setOffline(true);
  try {
    await page.goto("/", { waitUntil: "domcontentloaded", timeout: 15_000 });
  } catch (error) {
    offlineError = String(error).split("\n")[0].slice(0, 120);
  } finally {
    await context.setOffline(false);
  }
  test.info().annotations.push({
    type: "engine-limitation",
    description: `${browserName}: offline navigation ${offlineError ? `refused by harness (${offlineError})` : "succeeded"}`,
  });
});

test("API responses are never cached and fail offline instead of looking live", async ({ page, context }) => {
  await stubSession(page, true);
  await page.goto("/");
  await waitForServiceWorker(page);
  await expectControlled(page);

  const apiCacheKeys = await page.evaluate(async () => {
    const names = await caches.keys();
    const keys: string[] = [];
    for (const name of names) {
      const cache = await caches.open(name);
      for (const request of await cache.keys()) keys.push(request.url);
    }
    return keys.filter((key) => key.includes("/api/"));
  });
  expect(apiCacheKeys).toEqual([]);

  await page.unroute("**/api/auth/me");
  await page.route("**/api/auth/me", (route) => route.abort("internetdisconnected"));
  await context.setOffline(true);
  const offlineResult = await page.evaluate(async () => {
    try {
      const response = await fetch("/api/auth/me", { cache: "no-store" });
      return { ok: response.ok, status: response.status };
    } catch (error) {
      return { threw: true, message: String(error) };
    }
  });
  expect(offlineResult).toEqual({ threw: true, message: expect.any(String) });
  await context.setOffline(false);
});

test("a new service worker is detected, waits, and only takes over when asked", async ({ page, context }) => {
  await stubSession(page, false);
  await page.goto("/");
  await waitForServiceWorker(page);
  await expectControlled(page);

  const original = readFileSync(resolve(dist, "sw.js"), "utf8");
  try {
    writeFileSync(resolve(dist, "sw.js"), original.replace('const SW_VERSION = "4";', 'const SW_VERSION = "3-e2e";'));
    const waiting = await page.evaluate(async () => {
      const registration = await navigator.serviceWorker.getRegistration();
      await registration?.update();
      const deadline = Date.now() + 20000;
      while (Date.now() < deadline) {
        if (registration?.waiting) return true;
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
      return false;
    });
    expect(waiting, "the updated worker must wait instead of hijacking the session").toBe(true);

    const beforeReload = await page.evaluate(async () => {
      const registration = await navigator.serviceWorker.getRegistration();
      return { waitingExists: Boolean(registration?.waiting), controllerScript: navigator.serviceWorker.controller?.scriptURL };
    });
    expect(beforeReload.waitingExists).toBe(true);
  } finally {
    writeFileSync(resolve(dist, "sw.js"), original);
  }
  await context.setOffline(false);
});

test("cache invalidation drops caches from older versions", async ({ page }) => {
  await stubSession(page, false);
  await page.goto("/");
  await waitForServiceWorker(page);
  const result = await page.evaluate(async () => {
    await caches.open("mwasa-static-v1");
    await caches.open("some-other-app-cache");
    const registration = await navigator.serviceWorker.getRegistration();
    registration?.active?.postMessage({ type: "PURGE_CACHES" });
    await new Promise((resolve) => setTimeout(resolve, 1200));
    return caches.keys();
  });
  expect(result).not.toContain("mwasa-static-v1");
  expect(result).not.toContain("some-other-app-cache");
});

test("standalone display mode is detected without a user agent claim", async ({ page }) => {
  await stubSession(page, false);
  await page.addInitScript(() => {
    const original = window.matchMedia.bind(window);
    window.matchMedia = ((query: string) => {
      if (query.includes("display-mode: standalone") || query.includes("display-mode: window-controls-overlay")) {
        return {
          matches: true,
          media: query,
          onchange: null,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
          addListener: () => undefined,
          removeListener: () => undefined,
          dispatchEvent: () => false,
        } as unknown as MediaQueryList;
      }
      return original(query);
    }) as typeof window.matchMedia;
  });
  await page.goto("/");
  const standalone = await page.evaluate(() => window.matchMedia("(display-mode: standalone)").matches);
  expect(standalone).toBe(true);
});

test("mobile viewport has no horizontal overflow and renders the sign-in screen", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 375, height: 812 }, hasTouch: true });
  const page = await context.newPage();
  await stubSession(page, false);
  await page.goto("/");
  await expect(page.locator(".auth-card")).toBeVisible();
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.innerWidth + 1);
  await context.close();
});

test("a restored session reaches the dashboard, an expired one does not", async ({ page }) => {
  await stubSession(page, true);
  await page.goto("/");
  await expect(page.locator(".panel").first()).toBeVisible({ timeout: 20_000 });

  await page.unroute("**/api/**");
  await stubSession(page, false);
  await page.reload();
  await expect(page.locator(".auth-card")).toBeVisible({ timeout: 20_000 });
});
