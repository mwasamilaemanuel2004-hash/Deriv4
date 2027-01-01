import { fireEvent, render, screen } from "@testing-library/react";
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
    // Real deriv shape: detailed keys, no summary keys.
    capabilities: {
      websocket_connection: "implemented" as const,
      tick_history: "implemented" as const,
      contract_execution: "tested" as const,
    },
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
  {
    provider: "coinbase",
    display_name: "Coinbase",
    kind: "market_data",
    divisions: ["crypto"],
    docs_url: "",
    credential_requirements: [],
    // Real coinbase shape: a summary connection plus detailed market-data keys.
    capabilities: { connection: "tested" as const, public_market_data: "implemented" as const },
    probe_supported: true,
    notes: "public market data only",
  },
  {
    provider: "ultron_mcp",
    display_name: "51Ultron MCP",
    kind: "automation",
    divisions: [],
    docs_url: "",
    credential_requirements: ["ULTRON_MCP_TOKEN"],
    capabilities: { job_scheduling: "unverified" as const },
    probe_supported: false,
    notes: "automation endpoint, not a market connection",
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
const getMotherBrainTrace = vi.fn();
const getNewsSources = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getSystemHealth: () => getSystemHealth(),
    getIntegrations: () => getIntegrations(),
    getArchitecture: () => getArchitecture(),
    getMotherBrainTrace: (correlationId: string) => getMotherBrainTrace(correlationId),
    getNewsSources: () => getNewsSources(),
  };
});

describe("SystemPanel", () => {
  beforeEach(() => {
    getSystemHealth.mockReset();
    getIntegrations.mockReset();
    getArchitecture.mockReset();
    getMotherBrainTrace.mockReset();
    getNewsSources.mockReset();
    getNewsSources.mockResolvedValue({
      sources: [{
        key: "company_disclosures", display_name: "Company regulatory disclosures", tier: "official",
        state: "unavailable", kind: "filings", docs_url: "https://www.sec.gov/", credentials: [],
        notes: "Awaiting deployment fetch.", connected: false, freshness: "unverified",
        last_attempt_at: null, last_success_at: null, last_error: "SEC_NETWORK_ERROR",
      }],
      summary: { total: 5, connected: 0, note: "Only successful recent fetches are connected." },
    });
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
    // A real adapter's detailed keys must resolve, not render as blank cells.
    expect(screen.getAllByText("Implemented").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("Tested").length).toBeGreaterThanOrEqual(1);
    // A provider with no connection-style capability says so instead of going blank.
    expect(screen.getAllByText("Not declared").length).toBeGreaterThanOrEqual(1);
    // A registered execution adapter is not a verified order path.
    expect(screen.getByText("adapter present")).toBeInTheDocument();
    expect(screen.getByText("no adapter")).toBeInTheDocument();
    expect(screen.getByText("Forex divisions have no provider adapters yet.")).toBeInTheDocument();
  });

  it("shows news provider state and freshness without inventing a connection", async () => {
    getSystemHealth.mockResolvedValue(health);
    getIntegrations.mockResolvedValue(integrations);
    getArchitecture.mockResolvedValue(architecture);

    render(<SystemPanel />);

    expect(await screen.findByText("News intelligence sources")).toBeInTheDocument();
    expect(screen.getByText("Company regulatory disclosures")).toBeInTheDocument();
    expect(screen.getByText("unverified")).toBeInTheDocument();
    expect(screen.getByText("SEC_NETWORK_ERROR")).toBeInTheDocument();
  });

  it("loads an owner-scoped Mother Brain trace and displays its advisory authority", async () => {
    getSystemHealth.mockResolvedValue(health);
    getIntegrations.mockResolvedValue(integrations);
    getArchitecture.mockResolvedValue(architecture);
    getMotherBrainTrace.mockResolvedValue({
      correlation_id: "b".repeat(32),
      actor_user_id: 7,
      symbol: "R_100",
      outcome: "success",
      decision: {
        command: "WAIT",
        verdict: "allow",
        context_source: "caller_supplied_advisory",
        risk_authority: "mother_brain_process_singleton",
        advisory_only: true,
      },
      created_at: "2027-01-01T00:00:00Z",
    });

    render(<SystemPanel />);
    await screen.findByText("System status");
    fireEvent.change(screen.getByLabelText("Correlation ID"), {
      target: { value: "b".repeat(32) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Load decision trace" }));

    const trace = await screen.findByTestId("mother-brain-trace");
    expect(trace).toHaveTextContent("R_100");
    expect(trace).toHaveTextContent("WAIT");
    expect(trace).toHaveTextContent("caller_supplied_advisory");
    expect(trace).toHaveTextContent("yes");
    expect(getMotherBrainTrace).toHaveBeenCalledWith("b".repeat(32));
  });

  it("rejects malformed Mother Brain trace IDs before making a request", async () => {
    getSystemHealth.mockResolvedValue(health);
    getIntegrations.mockResolvedValue(integrations);
    getArchitecture.mockResolvedValue(architecture);

    render(<SystemPanel />);
    await screen.findByText("System status");
    fireEvent.change(screen.getByLabelText("Correlation ID"), {
      target: { value: "not-a-trace" },
    });
    // Submit the form directly to exercise validation even if the button is disabled.
    fireEvent.submit(screen.getByLabelText("Correlation ID").closest("form")!);

    expect(await screen.findByRole("alert")).toHaveTextContent("32-character correlation ID");
    expect(getMotherBrainTrace).not.toHaveBeenCalled();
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
