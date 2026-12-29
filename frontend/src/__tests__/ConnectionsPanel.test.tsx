import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectionsPanel } from "../ConnectionsPanel";

const connection = {
  id: 7,
  provider_id: "okx",
  account_name: "desk demo",
  account_label: "1250.5",
  environment: "demo",
  permission_mode: "READ_TRADE",
  credential_fields: ["okx_demo_api_key", "okx_demo_api_secret", "okx_demo_passphrase"],
  funding_permissions: [],
  connection_status: "connected",
  validation_status: "valid",
  orders_allowed: true,
  last_balance: null,
  last_connected_at: "2026-12-29T10:00:00Z",
  last_sync_at: "2026-12-29T10:00:00Z",
  last_error: null,
  revoked_at: null,
  created_at: "2026-12-29T09:00:00Z",
  updated_at: "2026-12-29T10:00:00Z",
};

const health = {
  connections: [
    {
      id: 7,
      provider_id: "okx",
      account_name: "desk demo",
      environment: "demo",
      permission_mode: "READ_TRADE",
      connection_status: "connected",
      validation_status: "valid",
      health: "healthy",
      detail: "Last provider call succeeded 12s ago.",
      orders_allowed: true,
      last_sync_at: "2026-12-29T10:00:00Z",
      last_sync_age_seconds: 12,
      last_error: null,
    },
  ],
  summary: { healthy: 1 },
  total: 1,
};

const funding = {
  providers: [
    {
      provider_id: "okx",
      status: "NOT_IMPLEMENTED",
      api_supported: false,
      deposit: false,
      withdrawal: false,
      transfer: false,
      handoff_url: "https://www.okx.com/balance/deposit",
      reason: "OKX funding endpoints are not implemented here; use the OKX app or website.",
      docs: "https://www.okx.com/docs-v5/en/",
    },
  ],
  permissions: ["ACCOUNT_READ", "TRADING", "DEPOSIT", "WITHDRAWAL", "TRANSFER"],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubFetch(options: { healthStatus?: number; fundingStatus?: number } = {}) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/connections/health")) {
        return options.healthStatus ? json({ detail: "no" }, options.healthStatus) : json(health);
      }
      if (url.includes("/api/funding")) {
        return options.fundingStatus ? json({ detail: "no" }, options.fundingStatus) : json(funding);
      }
      if (url.includes("/api/connections")) return json([connection]);
      return json([]);
    }),
  );
}

describe("ConnectionsPanel", () => {
  beforeEach(() => vi.stubGlobal("fetch", vi.fn(async () => json([]))));
  afterEach(() => vi.unstubAllGlobals());

  it("shows the health verdict, not just the stored status", async () => {
    stubFetch();
    render(<ConnectionsPanel venues={null} />);
    await waitFor(() => expect(screen.getByText("desk demo")).toBeInTheDocument());
    expect(screen.getByText("healthy")).toBeInTheDocument();
    expect(screen.getByText(/provider call succeeded recently/)).toBeInTheDocument();
  });

  it("states that funding is not available here and links the provider's own page", async () => {
    stubFetch();
    render(<ConnectionsPanel venues={null} />);
    await waitFor(() => expect(screen.getByText("desk demo")).toBeInTheDocument());
    const link = screen.getByRole("link", { name: /use the provider's page/i });
    expect(link).toHaveAttribute("href", "https://www.okx.com/balance/deposit");
    expect(screen.getByText(/funding endpoints are not implemented/i)).toBeInTheDocument();
  });

  it("still lists the connection when health and funding cannot be read", async () => {
    stubFetch({ healthStatus: 401, fundingStatus: 401 });
    render(<ConnectionsPanel venues={null} />);
    await waitFor(() => expect(screen.getByText("desk demo")).toBeInTheDocument());
    expect(screen.getByText("desk demo")).toBeInTheDocument();
    expect(screen.getAllByText("READ_TRADE").length).toBeGreaterThan(0);
    expect(screen.getByText("unknown")).toBeInTheDocument();
  });
});
