import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AppearancePanel } from "./AppearancePanel";
import { applyTheme, clearTheme, motionMode, resolveMode } from "./theme";

const darkMinimal = {
  style: "minimal" as const,
  mode: "dark" as const,
  tokens: {
    primary: "#d8e3ec",
    accent: "#c8f169",
    background: "#0f1216",
    surface: "#151a20",
    text_primary: "#f2f5f7",
    text_secondary: "#a6b3bd",
    border: "#2b343d",
    profit: "#5ce1a0",
    loss: "#ff8080",
  },
  surface_treatment: "flat surfaces",
  motion: "0-120ms opacity only",
  description: "Information first.",
};

const lightSpatial = {
  ...darkMinimal,
  style: "spatial" as const,
  mode: "light" as const,
  tokens: { ...darkMinimal.tokens, background: "#eef3f9", surface: "#f7fafd", text_primary: "#0f1a26" },
  surface_treatment: "stacked z-layers",
};

const choice = {
  style: "minimal" as const,
  mode: "dark" as const,
  density: "comfortable" as const,
  contrast: "normal" as const,
  motion_enabled: true,
  motion_intensity: "subtle" as const,
  reduced_motion: false,
  colors: {},
};

function stub(handler: (url: string, init?: RequestInit) => unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = handler(url, init);
      if (body === undefined) {
        return { ok: false, status: 500, json: async () => ({ detail: "Appearance service unavailable." }) } as Response;
      }
      return { ok: true, status: 200, json: async () => body } as Response;
    }),
  );
}

describe("AppearancePanel", () => {
  it("applies the chosen style to the document as a live preview", async () => {
    stub((url) => {
      if (url.includes("/appearance/styles")) {
        return {
          styles: [
            { ...darkMinimal, contrast: { passes: true, failures: [] } },
            { ...lightSpatial, contrast: { passes: true, failures: [] } },
          ],
        };
      }
      return { choice, theme: darkMinimal, source: "default", contrast: { passes: true, failures: [] }, note: "" };
    });

    render(<AppearancePanel />);
    await waitFor(() => expect(document.documentElement.dataset.style).toBe("minimal"));

    fireEvent.change(screen.getByLabelText("Style"), { target: { value: "spatial" } });
    await waitFor(() => expect(document.documentElement.dataset.style).toBe("spatial"));
    expect(document.documentElement.style.getPropertyValue("--color-background")).toBe("#eef3f9");
    clearTheme();
  });

  it("turns motion off in the document when reduced motion is chosen", async () => {
    stub((url) => {
      if (url.includes("/appearance/styles")) {
        return { styles: [{ ...darkMinimal, contrast: { passes: true, failures: [] } }] };
      }
      return { choice, theme: darkMinimal, source: "default", contrast: { passes: true, failures: [] }, note: "" };
    });

    render(<AppearancePanel />);
    fireEvent.click(await screen.findByLabelText("Reduced motion"));
    await waitFor(() => expect(document.documentElement.dataset.motion).toBe("reduced"));
    clearTheme();
  });

  it("saves the choice and reports that it is stored", async () => {
    const put = vi.fn();
    stub((url, init) => {
      if (url.includes("/appearance/styles")) {
        return { styles: [{ ...darkMinimal, contrast: { passes: true, failures: [] } }] };
      }
      if (init?.method === "PUT") {
        put(JSON.parse(String(init.body)));
        return { choice: { ...choice, style: "minimal" }, theme: darkMinimal, source: "stored", contrast: { passes: true, failures: [] }, note: "" };
      }
      return { choice, theme: darkMinimal, source: "default", contrast: { passes: true, failures: [] }, note: "" };
    });

    render(<AppearancePanel />);
    fireEvent.click(await screen.findByRole("button", { name: /save appearance/i }));

    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][0]).toMatchObject({ style: "minimal", mode: "dark" });
    expect(await screen.findByText("Appearance saved to your account.")).toBeInTheDocument();
    clearTheme();
  });

  it("shows the contrast reason the server refused, instead of pretending it saved", async () => {
    stub((url, init) => {
      if (url.includes("/appearance/styles")) {
        return { styles: [{ ...darkMinimal, contrast: { passes: true, failures: [] } }] };
      }
      if (init?.method === "PUT") return undefined;
      return { choice, theme: darkMinimal, source: "default", contrast: { passes: true, failures: [] }, note: "" };
    });

    render(<AppearancePanel />);
    fireEvent.click(await screen.findByRole("button", { name: /save appearance/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Appearance service unavailable.");
    clearTheme();
  });

  it("restores defaults through the API", async () => {
    const remove = vi.fn();
    stub((url, init) => {
      if (url.includes("/appearance/styles")) {
        return { styles: [{ ...darkMinimal, contrast: { passes: true, failures: [] } }] };
      }
      if (init?.method === "DELETE") {
        remove();
        return { choice, theme: darkMinimal, source: "default", contrast: { passes: true, failures: [] }, note: "" };
      }
      return { choice: { ...choice, style: "spatial" }, theme: lightSpatial, source: "stored", contrast: { passes: true, failures: [] }, note: "" };
    });

    render(<AppearancePanel />);
    fireEvent.click(await screen.findByRole("button", { name: /restore defaults/i }));

    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/defaults restored/i)).toBeInTheDocument();
    clearTheme();
  });
});

describe("theme helpers", () => {
  it("resolves system mode from the operating-system preference", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    expect(resolveMode("system")).toBe("dark");
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    expect(resolveMode("system")).toBe("light");
    vi.unstubAllGlobals();
  });

  it("lets an operating-system reduced-motion preference win over the stored setting", () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduced-motion"), media: query }));
    expect(motionMode({ ...choice, motion_enabled: true, motion_intensity: "full" })).toBe("reduced");
    vi.unstubAllGlobals();
  });

  it("writes tokens and the legacy aliases the stylesheet still reads", () => {
    applyTheme(darkMinimal, choice);
    expect(document.documentElement.style.getPropertyValue("--color-accent")).toBe("#c8f169");
    expect(document.documentElement.style.getPropertyValue("--lime")).toBe("#c8f169");
    expect(document.documentElement.dataset.density).toBe("comfortable");
    clearTheme();
    expect(document.documentElement.dataset.style).toBeUndefined();
  });
});
