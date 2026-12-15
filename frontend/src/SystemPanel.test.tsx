import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { SystemPanel } from "./SystemPanel";

const health = {
  status: "ok" as const,
  version: "0.1.0",
  phase: "phase-1",
  environment: "test",
  schema_revision: "0002",
  checked_at: "2026-01-01T00:00:00Z",
  components: [{ name: "database", status: "ok" as const, detail: "reachable" }],
  execution: {
    live_trading_enabled: false,
    mother_brain_routes_orders: false,
    agents_live_execution: false,
  },
};

const integrations = [
  {
    provider: "deriv",
    display_name: "Deriv",
    kind: "broker",
    divisions: ["deriv"],
    docs_url: "https://developers.deriv.com/",
    credential_requirements: ["API token"],
    capabilities: { connection: "implemented" as const, market_data: "implemented" as const },
    probe_supported: true,
    notes: "existing integration",
  },
  {
    provider: "binance",
    display_name: "Binance",
    kind: "exchange",
    divisions: ["crypto"],
    docs_url: "",
    credential_requirements: ["API key"],
    capabilities: { connection: "unavailable" as const, market_data: "unavailable" as const },
    probe_supported: false,
    notes: "adapter not implemented",
  },
];

const architecture = {
  phase: "phase-1",
  pipeline: ["data", "intelligence", "strategy", "hard_risk", "execution"],
  decision_commands: ["TRADE"],
  risk_scopes: ["account"],
  risk_verdicts: ["allow"],
  divisions: [
    {
      division: "deriv",
      title: "Deriv Intelligence",
      scope: "deriv contracts",
      state: "implemented" as const,
      providers: ["deriv"],
      registered: true,
      execution_available: true,
      notes: "",
    },
    {
      division: "forex",
      title: "Forex Intelligence",
      scope: "spot fx",
      state: "unavailable" as const,
      providers: [],
      registered: false,
      execution_available: false,
      notes: "",
    },
  ],
  execution_policy: {},
  limitations: ["Forex divisions have no provider adapters yet."],
};

const getSystemHealth = vi.fn();
const getIntegrations = vi.fn();
const getArchitecture = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getSystemHealth: () => getSystemHealth(),
    getIntegrations: () => getIntegrations(),
    getArchitecture: () => getArchitecture(),
  };
});

describe("SystemPanel", () => {
  beforeEach(() => {
    getSystemHealth.mockReset();
    getIntegrations.mockReset();
    getArchitecture.mockReset();
  });

  it("shows a loading state before data arrives", () => {
    getSystemHealth.mockReturnValue(new Promise(() => {}));
    getIntegrations.mockReturnValue(new Promise(() => {}));
    getArchitecture.mockReturnValue(new Promise(() => {}));

    render(<SystemPanel />);

    expect(screen.getByText(/Loading system status/)).toBeInTheDocument();
  });

  it("renders honest capability states from the backend", async () => {
    getSystemHealth.mockResolvedValue(health);
    getIntegrations.mockResolvedValue(integrations);
    getArchitecture.mockResolvedValue(architecture);

    render(<SystemPanel />);

    expect(await screen.findByText("Deriv Intelligence")).toBeInTheDocument();
    expect(screen.getByText("Forex Intelligence")).toBeInTheDocument();
    expect(screen.getByText("Live trading disabled")).toBeInTheDocument();
    expect(screen.getByText("Mother Brain advisory only")).toBeInTheDocument();
    expect(screen.getByText("Agents never trade live")).toBeInTheDocument();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
    // A registered execution adapter is not a verified order path.
    expect(screen.getByText("adapter present")).toBeInTheDocument();
    expect(screen.getByText("no adapter")).toBeInTheDocument();
    expect(screen.getByText("Forex divisions have no provider adapters yet.")).toBeInTheDocument();
  });

  it("explains when the role cannot read system status", async () => {
    const forbidden = new ApiError("Forbidden.", 403);
    getSystemHealth.mockRejectedValue(forbidden);
    getIntegrations.mockRejectedValue(forbidden);
    getArchitecture.mockRejectedValue(forbidden);

    render(<SystemPanel />);

    expect(await screen.findByText(/cannot read system status/)).toBeInTheDocument();
  });

  it("shows the backend error message instead of fake data", async () => {
    getSystemHealth.mockRejectedValue(new Error("System status unavailable."));
    getIntegrations.mockRejectedValue(new Error("System status unavailable."));
    getArchitecture.mockRejectedValue(new Error("System status unavailable."));

    render(<SystemPanel />);

    expect(await screen.findByText("System status unavailable.")).toBeInTheDocument();
  });
});
