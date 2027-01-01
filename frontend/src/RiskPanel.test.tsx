import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { RiskPanel } from "./RiskPanel";

vi.mock("./api", () => ({ api: vi.fn() }));
const mocked = vi.mocked(api);

const profile = {
  id: 4,
  scope: "ACCOUNT",
  version: 3,
  enabled: true,
  parameters: { max_notional: "250" },
  account_id: 9,
  strategy_key: "breakout",
  environment: "live",
  change_reason: "tightened after drawdown",
  created_at: "2026-01-01T00:00:00Z",
};

function respond(overrides: Record<string, unknown> = {}) {
  mocked.mockImplementation(async (path: string) => {
    if (path === "/risk/limits") {
      return { hard_limits: { max_position_size_pct: "5", max_notional: null }, editable: false };
    }
    if (path === "/risk/profiles") return { profiles: [profile] };
    if (path === "/risk/decisions?limit=25") {
      return {
        decisions: [
          {
            id: 1,
            verdict: "block",
            reason_codes: ["reconciliation_degraded"],
            account_id: 9,
            strategy_key: "breakout",
            symbol: "BTCUSDT",
            consumed: false,
            decided_at: "2026-01-01T00:00:00Z",
          },
        ],
      };
    }
    if (path.startsWith("/risk/effective")) {
      return {
        parameters: { max_notional: "250" },
        versions: { ACCOUNT: 3 },
        sources: ["ACCOUNT:v3"],
        limits: { max_position_size_pct: "5", max_notional: "250" },
        precedence: ["GLOBAL hard limits", "USER default", "ACCOUNT"],
        explanation: "Each layer can only tighten.",
        ...(overrides.effective as object),
      };
    }
    if (path.startsWith("/risk/status")) {
      return { state: "DEGRADED", states: ["DEGRADED", "UNVERIFIED"], reasons: ["snapshot provenance is not a provider"], ...(overrides.status as object) };
    }
    return {};
  });
}

describe("RiskPanel", () => {
  beforeEach(() => {
    mocked.mockReset();
    respond();
  });

  it("shows the global hard limits as read-only", async () => {
    render(<RiskPanel />);
    expect(await screen.findByText("Global hard limits")).toBeTruthy();
    expect(screen.getByText(/not editable through this API/i)).toBeTruthy();
    expect(screen.getByText("max_position_size_pct")).toBeTruthy();
  });

  it("lists profile versions with their scope and version number", async () => {
    render(<RiskPanel />);
    expect(await screen.findByText("v3")).toBeTruthy();
    expect(screen.getByText("tightened after drawdown")).toBeTruthy();
  });

  it("shows the effective profile and the versions it came from", async () => {
    render(<RiskPanel />);
    const inspect = await screen.findByRole("button", { name: /Inspect/ });
    inspect.click();
    expect(await screen.findByText("Effective profile")).toBeTruthy();
    expect(await screen.findByText("Each layer can only tighten.")).toBeTruthy();
    const rows = screen.getAllByText("250");
    expect(rows.length).toBeGreaterThan(0);
  });

  it("renders DEGRADED and UNVERIFIED exactly as the server reports them", async () => {
    render(<RiskPanel />);
    (await screen.findByRole("button", { name: /Inspect/ })).click();
    expect(await screen.findByText("DEGRADED")).toBeTruthy();
    expect(screen.getByText("UNVERIFIED")).toBeTruthy();
    expect(screen.getByText(/snapshot provenance is not a provider/)).toBeTruthy();
  });

  it("never claims a verified state when the server says DATA_REQUIRED", async () => {
    respond({ status: { state: "DATA_REQUIRED", states: ["DATA_REQUIRED"], reasons: ["no portfolio snapshot"] } });
    render(<RiskPanel />);
    (await screen.findByRole("button", { name: /Inspect/ })).click();
    await waitFor(() => expect(screen.getByText("DATA_REQUIRED")).toBeTruthy());
    expect(screen.queryByText("ACTIVE")).toBeNull();
  });

  it("lists risk decisions with their reason codes", async () => {
    render(<RiskPanel />);
    const decision = await screen.findByText(
      (_, element) =>
        element?.tagName === "LI" && (element.textContent ?? "").includes("reconciliation_degraded"),
    );
    expect(decision.textContent).toContain("BLOCK");
  });
});
