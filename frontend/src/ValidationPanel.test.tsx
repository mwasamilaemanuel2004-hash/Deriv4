import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { ValidationPanel } from "./ValidationPanel";

const labs = [
  {
    name: "deriv-lab-R_100",
    division: "deriv",
    symbol: "R_100",
    cadence_minutes: 60,
    status: "pending",
    last_run_at: null,
    next_run_at: null,
    last_outcome: null,
  },
  {
    name: "deriv-lab-BOOM1000",
    division: "deriv",
    symbol: "BOOM1000",
    cadence_minutes: 60,
    status: "skipped",
    last_run_at: "2026-01-01T10:00:00Z",
    next_run_at: "2026-01-01T11:00:00Z",
    last_outcome: { status: "skipped_no_data" },
  },
];

const backtests = [
  {
    id: 1,
    symbol: "R_100",
    timeframe: "ticks",
    status: "tested" as const,
    report: { net_profit: 12.5, profit_factor: 1.2, max_drawdown_pct: 4.1 },
    created_at: "2026-01-01T10:00:00Z",
  },
];

const profiles = [
  {
    division: "deriv",
    symbol: "R_100",
    regime: "trend_up",
    volatility: 0.0012,
    trend_strength: 0.93,
    version: 2,
    sample_size: 500,
    confidence: "medium",
    risk_profile: "contained",
    strategy_compatibility: { trend: 0.9, mean_reversion: 0.2 },
    session_behaviour: {},
    pattern_frequency: {},
    valid_from: "2026-01-01T10:00:00Z",
    note: "Measured from the instrument's own bars.",
  },
];

const strategies = [
  {
    key: "trend.sma_cross",
    family: "trend",
    params: { fast: 8, slow: 24 },
    fingerprint: "abc123",
  },
];

const getResearchLabs = vi.fn();
const getResearchBacktests = vi.fn();
const getResearchProfiles = vi.fn();
const getResearchStrategies = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getResearchLabs: () => getResearchLabs(),
    getResearchBacktests: () => getResearchBacktests(),
    getResearchProfiles: () => getResearchProfiles(),
    getResearchStrategies: () => getResearchStrategies(),
  };
});

function resolveAll() {
  getResearchLabs.mockResolvedValue(labs);
  getResearchBacktests.mockResolvedValue(backtests);
  getResearchProfiles.mockResolvedValue(profiles);
  getResearchStrategies.mockResolvedValue(strategies);
}

describe("ValidationPanel", () => {
  beforeEach(() => {
    getResearchLabs.mockReset();
    getResearchBacktests.mockReset();
    getResearchProfiles.mockReset();
    getResearchStrategies.mockReset();
  });

  it("shows a loading state before data arrives", () => {
    getResearchLabs.mockReturnValue(new Promise(() => {}));
    getResearchBacktests.mockReturnValue(new Promise(() => {}));
    getResearchProfiles.mockReturnValue(new Promise(() => {}));
    getResearchStrategies.mockReturnValue(new Promise(() => {}));

    render(<ValidationPanel />);

    expect(screen.getByText(/Loading validation status/)).toBeInTheDocument();
  });

  it("renders labs, backtests and profiles from recorded data", async () => {
    resolveAll();

    render(<ValidationPanel />);

    expect(await screen.findByText("deriv-lab-R_100")).toBeInTheDocument();
    expect(screen.getAllByText("never").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("skipped")).toBeInTheDocument();
    expect(screen.getByText("tested")).toBeInTheDocument();
    expect(screen.getByText("12.50")).toBeInTheDocument();
    expect(screen.getByText("trend_up · 500 bars · v2")).toBeInTheDocument();
    expect(screen.getByText("trend.sma_cross (trend)")).toBeInTheDocument();
  });

  it("never invents a run for a lab that has not run", async () => {
    resolveAll();

    render(<ValidationPanel />);

    expect(await screen.findByText("deriv-lab-R_100")).toBeInTheDocument();
    expect(screen.getAllByText("never").length).toBeGreaterThanOrEqual(2);
  });

  it("shows empty states instead of placeholder statistics", async () => {
    getResearchLabs.mockResolvedValue([]);
    getResearchBacktests.mockResolvedValue([]);
    getResearchProfiles.mockResolvedValue([]);
    getResearchStrategies.mockResolvedValue([]);

    render(<ValidationPanel />);

    expect(await screen.findByText("No lab jobs are declared.")).toBeInTheDocument();
    expect(screen.getByText("No backtest has been recorded yet.")).toBeInTheDocument();
    expect(
      screen.getByText(/No behaviour profile has been measured yet/),
    ).toBeInTheDocument();
  });

  it("explains when the role cannot read research", async () => {
    const forbidden = new ApiError("Forbidden.", 403);
    getResearchLabs.mockRejectedValue(forbidden);
    getResearchBacktests.mockRejectedValue(forbidden);
    getResearchProfiles.mockRejectedValue(forbidden);
    getResearchStrategies.mockRejectedValue(forbidden);

    render(<ValidationPanel />);

    expect(await screen.findByText(/cannot read research/)).toBeInTheDocument();
  });

  it("shows the backend error message instead of fake data", async () => {
    const failure = new Error("Validation unavailable.");
    getResearchLabs.mockRejectedValue(failure);
    getResearchBacktests.mockRejectedValue(failure);
    getResearchProfiles.mockRejectedValue(failure);
    getResearchStrategies.mockRejectedValue(failure);

    render(<ValidationPanel />);

    expect(await screen.findByText("Validation unavailable.")).toBeInTheDocument();
  });
});
