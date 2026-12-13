import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { IntelligencePanel } from "./IntelligencePanel";

const intelligence = {
  as_of: "2026-01-01T12:00:00Z",
  tasks: {
    total: 5,
    by_status: { queued: 5 },
    by_kind: { "data.gap": 5 },
    open: [
      {
        key: "data.gap:deriv:R_100",
        kind: "data.gap",
        division: "deriv",
        symbol: "R_100",
        strategy: "",
        status: "queued",
        priority: 10,
        reason: "no dataset version has been stored for this symbol",
        updated_at: "2026-01-01T12:00:00Z",
      },
    ],
  },
  champions: [
    {
      id: 1,
      division: "deriv",
      symbol: "R_100",
      strategy_key: "trend.sma_cross",
      status: "champion",
      out_of_sample_return: 0.08,
      promoted_at: "2026-01-01T11:00:00Z",
      live_eligible: false as const,
    },
  ],
  drift: [
    {
      division: "deriv",
      symbol: "R_100",
      strategy_key: "trend.sma_cross",
      baseline: 0.08,
      observed: 0.07,
      verdict: "stable",
      created_at: "2026-01-01T11:30:00Z",
    },
  ],
  live_eligible_champions: 0 as const,
  note: "champions are research designations",
};

const governance = {
  as_of: "2026-01-01T12:00:00Z",
  execution_mode: "research" as const,
  live_trading_enabled: false,
  emergency_stop: false,
  incidents: {
    total: 0,
    by_status: {},
    open_by_severity: {},
    open: [],
  },
  mode_events: [],
  note: "a mode change is not an execution authorization",
};

const getIntelligenceSummary = vi.fn();
const getGovernanceState = vi.fn();
const surveyResearch = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getIntelligenceSummary: () => getIntelligenceSummary(),
    getGovernanceState: () => getGovernanceState(),
    surveyResearch: () => surveyResearch(),
  };
});

describe("IntelligencePanel", () => {
  beforeEach(() => {
    getIntelligenceSummary.mockReset();
    getGovernanceState.mockReset();
    surveyResearch.mockReset();
  });

  it("shows the live lock, tasks, champions and drift", async () => {
    getIntelligenceSummary.mockResolvedValue(intelligence);
    getGovernanceState.mockResolvedValue(governance);

    render(<IntelligencePanel />);

    expect(await screen.findByText("Live trading locked")).toBeTruthy();
    expect(screen.getByText("Mode research")).toBeTruthy();
    expect(screen.getByText("data.gap")).toBeTruthy();
    expect(screen.getAllByText("trend.sma_cross").length).toBeGreaterThan(0);
    expect(screen.getByText("stable")).toBeTruthy();
    expect(screen.getByText("not eligible")).toBeTruthy();
  });

  it("states that no champion exists instead of inventing one", async () => {
    getIntelligenceSummary.mockResolvedValue({
      ...intelligence,
      champions: [],
      drift: [],
      tasks: { ...intelligence.tasks, open: [] },
    });
    getGovernanceState.mockResolvedValue(governance);

    render(<IntelligencePanel />);

    expect(await screen.findByText(/No champion has been promoted/)).toBeTruthy();
    expect(screen.getByText(/No open research task/)).toBeTruthy();
    expect(screen.getByText(/No drift observation/)).toBeTruthy();
  });

  it("explains a missing permission instead of showing empty data", async () => {
    getIntelligenceSummary.mockRejectedValue(new ApiError("forbidden", 403));
    getGovernanceState.mockResolvedValue(governance);

    render(<IntelligencePanel />);

    expect(await screen.findByText(/cannot read intelligence data/)).toBeTruthy();
  });

  it("reports an open incident", async () => {
    getIntelligenceSummary.mockResolvedValue(intelligence);
    getGovernanceState.mockResolvedValue({
      ...governance,
      emergency_stop: true,
      incidents: {
        total: 1,
        by_status: { open: 1 },
        open_by_severity: { critical: 1 },
        open: [
          {
            id: 4,
            key: "emergency_stop:engaged",
            source: "governance",
            severity: "critical",
            status: "open",
            title: "Emergency stop engaged",
            opened_at: "2026-01-01T11:59:00Z",
          },
        ],
      },
    });

    render(<IntelligencePanel />);

    expect(await screen.findByText(/1 open incident/)).toBeTruthy();
    expect(screen.getByText("Emergency stop engaged")).toBeTruthy();
  });

  it("queues a survey and reloads the panel", async () => {
    getIntelligenceSummary.mockResolvedValue(intelligence);
    getGovernanceState.mockResolvedValue(governance);
    surveyResearch.mockResolvedValue({ dispatched: 5, tasks: ["data.gap:deriv:R_100"] });

    render(<IntelligencePanel />);
    const button = await screen.findByRole("button", { name: /Run a research survey/ });
    button.click();

    await waitFor(() => {
      expect(screen.getByText(/5 research task\(s\) queued/)).toBeTruthy();
    });
    expect(getIntelligenceSummary).toHaveBeenCalledTimes(2);
  });
});
