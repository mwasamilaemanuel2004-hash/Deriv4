import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectionsPanel } from "./ConnectionsPanel";

const provider = (overrides: Record<string, unknown>) => ({
  venue: "binance",
  title: "Binance",
  category: "crypto",
  division: "crypto",
  environments: ["demo", "live"],
  implemented: true,
  supports_orders: true,
  execution_adapter: true,
  supports_position_close: false,
  keyless_market_data: true,
  credential_mode: "key_and_secret",
  credential_mode_description: "an API key and an API secret, both required",
  credential_fields: [
    { name: "api_key", label: "API key", secret: false, hint: "" },
    { name: "api_secret", label: "API secret", secret: true, hint: "" },
  ],
  permission_modes: ["READ_ONLY", "READ_TRADE", "FULL_TRADING"],
  required_method: "",
  blocker: "",
  documentation: "https://example.test",
  notes: "",
  connection_methods: {
    API: { status: "IMPLEMENTED", detail: "REST client" },
    WEBSOCKET: { status: "UNAVAILABLE", detail: "not declared" },
    STREAM: { status: "UNAVAILABLE", detail: "not declared" },
    TERMINAL: { status: "UNAVAILABLE", detail: "not declared" },
    NO_API: { status: "UNAVAILABLE", detail: "not declared" },
    FIX: { status: "UNAVAILABLE", detail: "not declared" },
    OAUTH2: { status: "UNAVAILABLE", detail: "not declared" },
    SDK: { status: "UNAVAILABLE", detail: "not declared" },
    MCP: { status: "NOT_IMPLEMENTED", detail: "MCP client not implemented" },
    MANUAL: { status: "UNAVAILABLE", detail: "not declared" },
  },
  ...overrides,
});

const catalogue = [
  provider({}),
  provider({
    venue: "okx",
    title: "OKX",
    execution_adapter: false,
    credential_mode: "key_secret_passphrase",
    credential_fields: [
      { name: "api_key", label: "API key", secret: false, hint: "" },
      { name: "api_secret", label: "API secret", secret: true, hint: "" },
      { name: "passphrase", label: "Passphrase", secret: true, hint: "" },
    ],
  }),
  provider({
    venue: "mt5",
    title: "MetaTrader 5",
    category: "terminal",
    implemented: true,
    supports_orders: true,
    execution_adapter: true,
    credential_mode: "mt5_login_password_server",
    credential_mode_description: "a numeric MT5 login, trading password and exact broker server",
    credential_fields: [
      { name: "login", label: "MT5 login", secret: false, hint: "Numeric account login" },
      { name: "password", label: "Trading password", secret: true, hint: "Never use an investor password for trading" },
      { name: "server", label: "Broker server", secret: false, hint: "Exact server name shown in MT5" },
    ],
    required_method: "Signed MT5 Windows terminal bridge",
    blocker: "A Windows terminal host and broker demo verification are still required.",
    connection_methods: {
      API: { status: "UNAVAILABLE", detail: "not declared" },
      WEBSOCKET: { status: "UNAVAILABLE", detail: "not declared" },
      STREAM: { status: "UNAVAILABLE", detail: "not declared" },
      TERMINAL: { status: "IMPLEMENTED", detail: "signed MT5 bridge" },
      NO_API: { status: "IMPLEMENTED", detail: "broker-approved terminal route" },
      FIX: { status: "UNAVAILABLE", detail: "not declared" },
      OAUTH2: { status: "UNAVAILABLE", detail: "not declared" },
      SDK: { status: "UNAVAILABLE", detail: "not declared" },
      MCP: { status: "NOT_IMPLEMENTED", detail: "MCP client not implemented" },
      MANUAL: { status: "UNAVAILABLE", detail: "not declared" },
      STREAM: { status: "UNAVAILABLE", detail: "not declared" },
    },
  }),
  provider({
    venue: "kucoin",
    title: "KuCoin",
    category: "crypto",
    implemented: false,
    supports_orders: true,
    execution_adapter: false,
    credential_mode: null,
    credential_mode_description: "",
    credential_fields: [],
    required_method: "Official REST/WebSocket API",
    blocker: "No provider-specific adapter is implemented.",
  }),
];

const connected = {
  connection_id: 1,
  trading_account_id: 2,
  venue: "binance",
  title: "Binance",
  category: "crypto",
  environment: "demo",
  status: "connected",
  credential_hint: "…1234",
  account_id: "binance:1234",
  currency: null,
  balances: [{ asset: "BTC", free: "0.5", locked: "0" }],
  account_details: { balance: "1250.25", equity: "1260.50", margin: "20", free_margin: "1240.50" },
  can_trade: true,
  can_withdraw: false,
  permission: "READ_TRADE",
  supports_orders: true,
  implemented: true,
  blocker: "",
  last_verified_at: "2026-12-22T10:00:00Z",
  last_error: null,
  notes: "",
};

const api = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return { ...actual, api: (...args: unknown[]) => api(...args) };
});

describe("ConnectionsPanel", () => {
  beforeEach(() => {
    api.mockReset();
    api.mockImplementation(async (path: string) => {
      if (path === "/connections/catalogue") return catalogue;
      if (path === "/connections") return [];
      return {};
    });
  });

  it("groups providers into categories that come from the catalogue", async () => {
    render(<ConnectionsPanel />);
    expect(await screen.findByText(/crypto exchanges/i)).toBeTruthy();
    expect(screen.getByText(/trading terminals/i)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Binance/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /MetaTrader 5/ })).toBeTruthy();
  });

  it("does not ask for credentials for a venue that has no adapter", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /KuCoin/ }));
    expect(await screen.findByText(/cannot be connected yet/)).toBeTruthy();
    expect(screen.getByText(/no connection is simulated/)).toBeTruthy();
    expect(screen.queryByLabelText("API key")).toBeNull();
    expect(screen.getByText("Not available")).toBeTruthy();
  });

  it("shows MT5 terminal and no-API methods without advertising a fake REST route", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /MetaTrader 5/ }));
    expect(await screen.findByText("TERMINAL")).toBeTruthy();
    expect(screen.getByText("NO_API")).toBeTruthy();
    expect(screen.getAllByText("IMPLEMENTED").length).toBeGreaterThan(0);
    expect(screen.getByText("MCP")).toBeTruthy();
    expect(screen.getByText("NOT_IMPLEMENTED")).toBeTruthy();
  });

  it("allows MT5 account setup without claiming that live execution is verified", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /MetaTrader 5/ }));
    expect(await screen.findByLabelText("MT5 login")).toBeTruthy();
    expect(screen.getByLabelText("Trading password")).toBeTruthy();
    expect(screen.getByLabelText("Broker server")).toBeTruthy();
    expect(screen.getByText(/A Windows terminal host and broker demo verification are still required/i)).toBeTruthy();
  });

  it("builds the form from the provider's own credential fields", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /OKX/ }));
    expect(await screen.findByLabelText("API key")).toBeTruthy();
    expect(screen.getByLabelText("API secret")).toBeTruthy();
    expect(screen.getByLabelText("Passphrase")).toBeTruthy();
  });

  it("keeps store disabled until every credential field has a value", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    const store = await screen.findByRole("button", { name: /Store credentials/ });
    expect((store as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "key" } });
    expect((store as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("API secret"), { target: { value: "secret" } });
    expect((store as HTMLButtonElement).disabled).toBe(false);
  });

  it("sends the chosen permission and environment when storing", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    fireEvent.change(await screen.findByLabelText("API key"), { target: { value: "key" } });
    fireEvent.change(screen.getByLabelText("API secret"), { target: { value: "secret" } });
    fireEvent.change(screen.getByLabelText("Permission"), { target: { value: "READ_TRADE" } });
    fireEvent.click(screen.getByRole("button", { name: /Store credentials/ }));
    await waitFor(() => {
      const call = api.mock.calls.find(([path]) => path === "/connections" && api.mock.calls.length > 0);
      expect(call).toBeTruthy();
    });
    const post = api.mock.calls.find(([, init]) => init?.method === "POST");
    expect(post).toBeTruthy();
    const body = JSON.parse(post![1].body as string);
    expect(body).toMatchObject({
      venue: "binance",
      environment: "demo",
      permission: "READ_TRADE",
      credentials: { api_key: "key", api_secret: "secret" },
    });
  });

  it("shows verified balances only after the venue reported them", async () => {
    api.mockImplementation(async (path: string) => {
      if (path === "/connections/catalogue") return catalogue;
      if (path === "/connections") return [connected];
      return {};
    });
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    expect(await screen.findByText("BTC")).toBeTruthy();
    expect(screen.getByText("0.5")).toBeTruthy();
    expect(screen.getByText("1260.50")).toBeTruthy();
    expect(screen.getByText("1240.50")).toBeTruthy();
    expect(screen.getByText("#2")).toBeTruthy();
    expect(screen.getAllByText("Verified").length).toBeGreaterThan(0);
  });

  it("keeps MT5 live activation disabled without verified order submission", async () => {
    const mt5Account = {
      ...connected,
      venue: "mt5",
      title: "MetaTrader 5",
      category: "terminal",
      connection_id: 55,
      account_id: "mt5:123456@Broker-Demo",
      account_details: {
        balance: "1000",
        equity: "1050",
        margin: "100",
        free_margin: "950",
      },
    };
    api.mockImplementation(async (path: string) => {
      if (path === "/connections/catalogue") return catalogue;
      if (path === "/connections") return [mt5Account];
      if (path.includes("/live-readiness")) {
        return {
          state: "LIVE_VERIFIED",
          blocking_gates: ["order_submission_verified"],
          activation: { active: false },
        };
      }
      return mt5Account;
    });
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /MetaTrader 5/ }));
    const confirmation = await screen.findByLabelText("Type LIVE:mt5:demo to activate this account");
    fireEvent.change(confirmation, { target: { value: "LIVE:mt5:demo" } });
    const activate = await screen.findByRole("button", { name: /Activate live trading for this account/ });
    expect((activate as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/order_submission_verified/)).toBeTruthy();
  });

  it("selects the exact stored account when verifying multiple connections", async () => {
    const accounts = [
      { ...connected, connection_id: 11, label: "primary" },
      { ...connected, connection_id: 22, label: "secondary", account_id: "binance:secondary" },
    ];
    api.mockImplementation(async (path: string) => {
      if (path === "/connections/catalogue") return catalogue;
      if (path === "/connections") return accounts;
      return accounts[1];
    });
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    const selector = await screen.findByLabelText("Stored account");
    fireEvent.change(selector, { target: { value: "22" } });
    fireEvent.click(screen.getByRole("button", { name: /Verify with venue/ }));
    await waitFor(() => {
      expect(
        api.mock.calls.some(([path]) => path === "/connections/binance/demo/verify?label=secondary"),
      ).toBe(true);
    });
    fireEvent.click(screen.getByRole("button", { name: /Check connection health/ }));
    await waitFor(() => {
      expect(
        api.mock.calls.some(([path]) => path === "/connections/binance/demo/health/check?connection_id=22"),
      ).toBe(true);
    });
  });

  it("activates and pauses live trading only for the selected connection", async () => {
    const account = { ...connected, connection_id: 11, label: "primary" };
    api.mockImplementation(async (path: string, init?: { body?: string }) => {
      if (path === "/connections/catalogue") return catalogue;
      if (path === "/connections") return [account];
      if (path.includes("/live-readiness")) {
        return { state: "LIVE_READY", blocking_gates: [], activation: { active: false } };
      }
      if (path.includes("/live-activation")) {
        const body = JSON.parse(init?.body ?? "{}");
        return {
          state: body.active ? "LIVE_ACTIVE" : "LIVE_READY",
          blocking_gates: [],
          activation: { active: body.active },
        };
      }
      return account;
    });
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    const confirmation = await screen.findByLabelText("Type LIVE:binance:demo to activate this account");
    fireEvent.change(confirmation, { target: { value: "LIVE:binance:demo" } });
    await waitFor(() => {
      expect(
        (screen.getByRole("button", { name: /Activate live trading for this account/ }) as HTMLButtonElement)
          .disabled,
      ).toBe(false);
    });
    fireEvent.click(screen.getByRole("button", { name: /Activate live trading for this account/ }));
    await waitFor(() => {
      expect(
        api.mock.calls.some(([path]) => path === "/connections/binance/demo/live-activation?connection_id=11"),
      ).toBe(true);
    });
    fireEvent.click(await screen.findByRole("button", { name: /Pause live trading for this account/ }));
    await waitFor(() => {
      const pauseCall = api.mock.calls.find(
        ([path, init]) =>
          path === "/connections/binance/demo/live-activation?connection_id=11" &&
          JSON.parse(init?.body ?? "{}").active === false,
      );
      expect(pauseCall).toBeTruthy();
    });
  });

  it("states that withdrawal is never granted", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    expect(await screen.findByText(/Withdrawal and fund-transfer permissions are never requested or granted/)).toBeTruthy();
  });

  it("does not verify before credentials are stored", async () => {
    render(<ConnectionsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Binance/ }));
    const verify = await screen.findByRole("button", { name: /Verify with venue/ });
    expect((verify as HTMLButtonElement).disabled).toBe(true);
  });
});
