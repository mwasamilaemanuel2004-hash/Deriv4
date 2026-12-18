import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { ExecutionPanel } from "./ExecutionPanel";

const venues = {
  venues: [
    {
      provider: "simulated",
      divisions: ["crypto", "forex"],
      capabilities: { simulation_only: "in-process simulator; fills are generated, never sent anywhere" },
      connected: true,
      health_reason: "in-process simulator",
      routable_for: ["paper"],
    },
  ],
  system: {
    live_trading_enabled: false,
    kill_switch: false,
    gateway: "simulated_only",
    strict_modes: ["sandbox", "live"],
    strict_mode_policy: "sandbox and live refuse an order without a proven champion and a fresh quote",
  },
  note: "only the simulator is registered",
};

const orders = {
  orders: [
    {
      id: 7,
      state: "filled",
      status: "filled",
      provider: "simulated",
      symbol: "BTC-USD",
      side: "buy",
      quantity: "0.01000000",
      notional: "640",
      execution_mode: "paper",
      strategy_key: "crypto.trend",
      risk_verdict: "allow",
      rejection_reason: null,
      sizing_method: "risk_budget",
      sizing: {
        method: "risk_budget",
        binding: "risk_budget",
        quantity: "0.01",
        units: "base units",
        formula: "floor(budget / (|entry - stop| * multiplier), quantity_step)",
        verification: "venue_spec",
        estimated_risk: "10",
        rounding: "floor to quantity step 0.00000001",
        notes: [],
        inputs: {},
      },
      evidence: {
        mode: "paper",
        enforced: false,
        kill_switch: { engaged: false, reason: "" },
        strategy_proof: {
          status: "no_champion",
          satisfied: false,
          champion_strategy: null,
          enforced: false,
        },
        quote: { status: "undated", age_seconds: null, fresh: false, max_age_seconds: 60 },
      },
      requested_at: "2026-01-01T12:00:00Z",
    },
  ],
};

const getExecutionVenues = vi.fn();
const getExecutionOrders = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getExecutionVenues: () => getExecutionVenues(),
    getExecutionOrders: () => getExecutionOrders(),
  };
});

describe("ExecutionPanel", () => {
  beforeEach(() => {
    getExecutionVenues.mockReset();
    getExecutionOrders.mockReset();
  });

  it("shows the live lock, the kill switch and the capability claim", async () => {
    getExecutionVenues.mockResolvedValue(venues);
    getExecutionOrders.mockResolvedValue(orders);

    render(<ExecutionPanel />);

    expect(await screen.findByText("Live trading locked")).toBeTruthy();
    expect(screen.getByText("Kill switch clear")).toBeTruthy();
    expect(screen.getByText("Gateway simulated only")).toBeTruthy();
    expect(screen.getByText("simulation_only")).toBeTruthy();
    expect(screen.getByText(/fills are generated/)).toBeTruthy();
    expect(screen.getAllByText("paper").length).toBeGreaterThan(0);
  });

  it("labels a sizing record by how it was produced", async () => {
    getExecutionVenues.mockResolvedValue(venues);
    getExecutionOrders.mockResolvedValue(orders);

    render(<ExecutionPanel />);

    expect(await screen.findByText("risk_budget")).toBeTruthy();
    expect(screen.getByText(/venue spec · decided by risk budget · risk 10/)).toBeTruthy();
    expect(screen.getByText("no proven champion")).toBeTruthy();
    expect(screen.getByText("quote undated")).toBeTruthy();
    expect(screen.getByText("recorded, not enforced")).toBeTruthy();
  });

  it("says when the quantity was only capped by notional", async () => {
    getExecutionVenues.mockResolvedValue({
      ...venues,
      system: { ...venues.system, kill_switch: true },
    });
    getExecutionOrders.mockResolvedValue({
      orders: [
        {
          ...orders.orders[0],
          sizing_method: "notional_cap",
          sizing: {
            ...orders.orders[0].sizing,
            method: "notional_cap",
            binding: "notional_cap",
            verification: "notional_cap",
            estimated_risk: null,
          },
          state: "rejected",
          rejection_reason: "risk_blocked: Emergency stop is engaged",
        },
      ],
    });

    render(<ExecutionPanel />);

    expect(await screen.findByText("Kill switch engaged")).toBeTruthy();
    expect(screen.getByText("notional_cap")).toBeTruthy();
    expect(screen.getByText(/notional cap · decided by notional cap · risk unknown/)).toBeTruthy();
    expect(screen.getByText(/Emergency stop is engaged/)).toBeTruthy();
  });

  it("shows an empty state instead of a fabricated order", async () => {
    getExecutionVenues.mockResolvedValue(venues);
    getExecutionOrders.mockResolvedValue({ orders: [] });

    render(<ExecutionPanel />);

    expect(await screen.findByText(/No order has been submitted/)).toBeTruthy();
  });

  it("reports a restricted role and a failed load", async () => {
    getExecutionVenues.mockRejectedValue(new ApiError("forbidden", 403));
    getExecutionOrders.mockResolvedValue({ orders: [] });

    const { unmount } = render(<ExecutionPanel />);
    expect(await screen.findByText(/Ask for trade.read/)).toBeTruthy();
    unmount();

    getExecutionVenues.mockRejectedValue(new Error("upstream unavailable"));
    render(<ExecutionPanel />);
    expect(await screen.findByText(/upstream unavailable/)).toBeTruthy();
  });
});
