/*
 * PWA runtime: one module owns service-worker registration, update state and the install prompt, so the UI can
 * render what the browser actually offers instead of guessing.
 *
 * Feature detection only. `navigator.userAgent` is used for nothing but picking the wording of manual
 * instructions on browsers that have no programmatic install path (iOS Safari), which is a documentation
 * concern, not a capability claim.
 */

export type PwaPlatform = "android" | "ios" | "windows" | "macos" | "linux" | "unknown";
export type InstallState = "INSTALLED" | "PROMPTABLE" | "MANUAL_ONLY" | "UNSUPPORTED";

export interface InstallEnvironment {
  platform: PwaPlatform;
  state: InstallState;
  browser: string;
  secureContext: boolean;
  serviceWorker: boolean;
  serviceWorkerActive: boolean;
  serviceWorkerVersion: string | null;
  standalone: boolean;
  offlineCapable: boolean;
  updateReady: boolean;
  instructions: string[];
  limitations: string[];
}

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

type Listener = (environment: InstallEnvironment) => void;

const listeners = new Set<Listener>();
let deferredPrompt: BeforeInstallPromptEvent | null = null;
let registration: ServiceWorkerRegistration | null = null;
let standalone = false;
let updateReady = false;
let swVersion: string | null = null;
let installedThisSession = false;

function detectPlatform(): PwaPlatform {
  const ua = navigator.userAgent;
  const uaData = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData;
  const platform = (uaData?.platform ?? navigator.platform ?? "").toLowerCase();
  if (/android/i.test(ua)) return "android";
  if (/iphone|ipod/i.test(ua)) return "ios";
  if (/ipad/i.test(ua) || (platform === "macintel" && (navigator.maxTouchPoints ?? 0) > 1)) return "ios";
  if (/win/i.test(platform)) return "windows";
  if (/mac/i.test(platform)) return "macos";
  if (/linux|x11/i.test(platform)) return "linux";
  return "unknown";
}

function detectBrowser(): string {
  const brands = (navigator as Navigator & { userAgentData?: { brands?: { brand: string }[] } }).userAgentData?.brands;
  const label = brands?.map((item) => item.brand).find((brand) => !/Not.?A.?Brand/i.test(brand));
  if (label) return label;
  const ua = navigator.userAgent;
  if (/firefox/i.test(ua)) return "Firefox";
  if (/edg/i.test(ua)) return "Edge";
  if (/chrome|crios/i.test(ua)) return "Chrome";
  if (/safari/i.test(ua)) return "Safari";
  return "Unknown";
}

const isStandalone = () =>
  window.matchMedia("(display-mode: standalone)").matches ||
  window.matchMedia("(display-mode: window-controls-overlay)").matches ||
  (navigator as Navigator & { standalone?: boolean }).standalone === true;

function instructionsFor(platform: PwaPlatform, browser: string, state: InstallState): string[] {
  if (state === "INSTALLED") return ["Already running as an installed application."];
  if (state === "PROMPTABLE") return ['Use the "Install" button below, or the install icon in the address bar.'];
  if (platform === "ios") {
    return [
      "Safari on iPhone/iPad: tap Share, then Add to Home Screen.",
      "Chrome/Firefox on iOS cannot install PWAs; open this page in Safari.",
      "iOS adds the icon to the Home Screen but keeps using Safari's engine; there is no install prompt API.",
    ];
  }
  if (browser === "Firefox") {
    return [
      "Firefox on Android: menu → Install (if the entry is missing, Android 12+ needs the site added from Chrome).",
      "Firefox on desktop does not install PWAs; use Chrome or Edge for the desktop app, or the Tauri build.",
    ];
  }
  if (platform === "macos" && browser === "Safari") {
    return [
      "Safari 17+: File → Add to Dock creates a standalone web app.",
      "Older Safari has no install path; Chrome or Edge can be used instead.",
    ];
  }
  return ["This browser offers no install path here. Chrome or Edge supports installation on desktop and Android."];
}

function environment(): InstallEnvironment {
  const platform = detectPlatform();
  const browser = detectBrowser();
  const secure = window.isSecureContext;
  const hasSw = "serviceWorker" in navigator;
  const active = Boolean(navigator.serviceWorker?.controller);
  let state: InstallState;
  if (standalone || installedThisSession) state = "INSTALLED";
  else if (deferredPrompt) state = "PROMPTABLE";
  else if (platform === "ios" || (platform === "macos" && browser === "Safari")) state = "MANUAL_ONLY";
  else state = "UNSUPPORTED";

  const limitations: string[] = [];
  if (!secure) limitations.push("Not a secure context: service worker and install are blocked. HTTPS is required.");
  if (!hasSw) limitations.push("This browser has no service worker support, so there is no offline shell.");
  if (platform === "ios") limitations.push("iOS never fires beforeinstallprompt; installation is manual only.");
  if (browser === "Firefox") limitations.push("Firefox does not implement the PWA install prompt.");

  return {
    platform,
    state,
    browser,
    secureContext: secure,
    serviceWorker: hasSw,
    serviceWorkerActive: active,
    serviceWorkerVersion: swVersion,
    standalone,
    offlineCapable: hasSw && active,
    updateReady,
    instructions: instructionsFor(platform, browser, state),
    limitations,
  };
}

function emit() {
  const snapshot = environment();
  listeners.forEach((listener) => listener(snapshot));
}

export function subscribePwa(listener: Listener): () => void {
  listeners.add(listener);
  listener(environment());
  return () => listeners.delete(listener);
}

export async function promptInstall(): Promise<boolean> {
  if (!deferredPrompt) return false;
  const event = deferredPrompt;
  deferredPrompt = null;
  emit();
  await event.prompt();
  const choice = await event.userChoice;
  return choice.outcome === "accepted";
}

export function applyUpdate(): void {
  const waiting = registration?.waiting;
  if (!waiting) {
    window.location.reload();
    return;
  }
  navigator.serviceWorker.addEventListener(
    "controllerchange",
    () => window.location.reload(),
    { once: true },
  );
  waiting.postMessage({ type: "SKIP_WAITING" });
}

export async function purgeCaches(): Promise<void> {
  const controller = navigator.serviceWorker?.controller;
  controller?.postMessage({ type: "PURGE_CACHES" });
  if ("caches" in window) {
    const names = await caches.keys();
    await Promise.all(names.map((name) => caches.delete(name)));
  }
}

export function initPwa(): void {
  if (typeof window === "undefined") return;
  standalone = isStandalone();
  window.matchMedia("(display-mode: standalone)").addEventListener("change", () => {
    standalone = isStandalone();
    emit();
  });

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event as BeforeInstallPromptEvent;
    emit();
  });
  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    installedThisSession = true;
    emit();
  });

  if (!("serviceWorker" in navigator)) {
    emit();
    return;
  }

  const register = async () => {
    try {
      registration = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
      await registration.update();
      if (registration.waiting && navigator.serviceWorker.controller) {
        updateReady = true;
      }
      registration.addEventListener("updatefound", () => {
        const installing = registration?.installing;
        installing?.addEventListener("statechange", () => {
          if (installing.state === "installed" && navigator.serviceWorker.controller) {
            updateReady = true;
            emit();
          }
        });
      });
      navigator.serviceWorker.addEventListener("controllerchange", () => emit());
      const channel = new MessageChannel();
      channel.port1.onmessage = (event) => {
        if (event.data?.type === "VERSION") {
          swVersion = String(event.data.version);
          emit();
        }
      };
      navigator.serviceWorker.ready.then((ready) => {
        ready.active?.postMessage({ type: "VERSION" }, [channel.port2]);
      });
    } catch {
      /* no worker means no offline shell; the app itself still works */
    }
    emit();
  };

  if (document.readyState === "complete") void register();
  else window.addEventListener("load", () => void register(), { once: true });

  window.setInterval(() => {
    if (!registration) return;
    registration.update().catch(() => undefined);
  }, 30 * 60 * 1000);

  emit();
}
