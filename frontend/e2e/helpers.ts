import { expect, type Page } from "@playwright/test";

export interface WorkerInfo {
  scope: string;
  state: string;
  scriptURL: string;
  controlled: boolean;
  secure: boolean;
}

/** Resolves once a worker is activated, so tests never read `registration.active` mid-install. */
export async function waitForServiceWorker(page: Page): Promise<WorkerInfo> {
  await page.waitForFunction(async () => {
    if (!("serviceWorker" in navigator)) return false;
    const registration = await navigator.serviceWorker.getRegistration();
    return Boolean(
      registration?.active?.state === "activated" && navigator.serviceWorker.controller,
    );
  }, undefined, { timeout: 30_000 });

  return page.evaluate(async () => {
    const registration = await navigator.serviceWorker.ready;
    const worker = registration.active;
    const deadline = Date.now() + 10_000;
    while (worker && worker.state !== "activated" && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    return {
      scope: registration.scope,
      state: registration.active?.state ?? "unknown",
      scriptURL: registration.active?.scriptURL ?? "",
      controlled: Boolean(navigator.serviceWorker.controller),
      secure: window.isSecureContext,
    };
  });
}

export async function expectControlled(page: Page): Promise<void> {
  await expect
    .poll(async () => page.evaluate(() => Boolean(navigator.serviceWorker.controller)), { timeout: 20_000 })
    .toBe(true);
}
