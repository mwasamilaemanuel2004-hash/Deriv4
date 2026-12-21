import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Dashboard } from "./Dashboard";

const user = { id: 1, email: "owner@example.com" };

const account = { account_type: "demo" as const, login_id: "CR123", currency: "USD", balance: "1000.00" };

const settings = {
  daily_profit_target: "5.00",
  daily_loss_limit: "2.00",
  demo_automation_enabled: false,
  note: "Targets are goals, not guarantees.",
};

type Call = { url: string; method: string; body: unknown };

type StubOptions = {
  /** "METHOD /path" keys that must answer 404. */
  missing?: string[];
  /** "METHOD /path" keys with the body to answer. */
  answers?: Record<string, unknown>;
};

/**
 * A fetch stub that records every request and answers the endpoints the Dashboard itself
 * owns. Panel endpoints answer 404, so each panel renders its own error state; this test
 * is about the Dashboard's buttons, not the panels.
 */
function stubFetch({ missing = [], answers = {} }: StubOptions = {}) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo, init: RequestInit = {}) => {
      const url = String(input);
      const method = (init.method ?? "GET").toUpperCase();
      calls.push({ url, method, body: init.body ? JSON.parse(String(init.body)) : null });
      const key = `${method} ${url.split("?")[0]}`;
      if (missing.includes(key)) {
        return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
      }
      if (key in answers) {
        const body = answers[key];
        if (body === "NO_CONTENT") return new Response(null, { status: 204 });
        return new Response(JSON.stringify(body), { status: 200 });
      }
      if (key === "GET /api/account") return new Response(JSON.stringify(account), { status: 200 });
      if (key === "GET /api/trades" || key === "GET /api/markets") {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (key === "GET /api/agents/settings") return new Response(JSON.stringify(settings), { status: 200 });
      if (key === "GET /api/auth/access") {
        return new Response(JSON.stringify({ permissions: [] }), { status: 200 });
      }
      if (key === "DELETE /api/account") return new Response(null, { status: 204 });
      return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
    }),
  );
  return calls;
}

describe("Dashboard buttons", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    localStorage.setItem("deriv4_token", "token");
    vi.stubGlobal("confirm", vi.fn(() => true));
  });

  it("keeps Connect account disabled until a token is typed, then posts it", async () => {
    const calls = stubFetch({
      missing: ["GET /api/account"],
      answers: { "POST /api/account": account },
    });
    render(<Dashboard user={user} onLogout={() => {}} />);

    const connect = await screen.findByRole("button", { name: /connect account/i });
    expect(connect).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText(/paste your api token/i), {
      target: { value: "secret-token" },
    });
    expect(connect).toBeEnabled();
    fireEvent.click(connect);

    await waitFor(() =>
      expect(calls.some((call) => call.method === "POST" && call.url.endsWith("/api/account"))).toBe(true),
    );
    const post = calls.find((call) => call.method === "POST" && call.url.endsWith("/api/account"));
    expect(post?.body).toEqual({ token: "secret-token", account_type: "demo" });
    expect(await screen.findByText(/Demo account CR123 connected/)).toBeInTheDocument();
    expect(screen.getByText(/No account connected/)).toBeInTheDocument();
  });

  it("disconnects only after confirmation and calls DELETE", async () => {
    const calls = stubFetch();
    render(<Dashboard user={user} onLogout={() => {}} />);
    await screen.findByText(/CR123/);

    fireEvent.click(screen.getByRole("button", { name: /^disconnect$/i }));

    await waitFor(() =>
      expect(calls.some((call) => call.method === "DELETE" && call.url.endsWith("/api/account"))).toBe(true),
    );
    expect(await screen.findByText(/Deriv account disconnected/)).toBeInTheDocument();
  });

  it("refuses to disconnect when the confirmation is declined", async () => {
    const calls = stubFetch();
    vi.stubGlobal("confirm", vi.fn(() => false));
    render(<Dashboard user={user} onLogout={() => {}} />);
    await screen.findByText(/CR123/);

    fireEvent.click(screen.getByRole("button", { name: /^disconnect$/i }));

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);
  });

  it("keeps the demo agent cycle disabled until demo automation is allowed", async () => {
    stubFetch();
    render(<Dashboard user={user} onLogout={() => {}} />);
    await screen.findByText(/CR123/);
    expect(screen.getByRole("button", { name: /run demo agent cycle/i })).toBeDisabled();

    fireEvent.click(screen.getByLabelText(/allow demo agent entries/i));
    expect(screen.getByRole("button", { name: /run demo agent cycle/i })).toBeEnabled();
  });

  it("submits a demo trade with the acknowledge flag and reports it", async () => {
    const calls = stubFetch({ answers: { "POST /api/trades": { id: 9, symbol: "R_100", status: "open" } } });
    render(<Dashboard user={user} onLogout={() => {}} />);
    await screen.findByText(/CR123/);

    fireEvent.click(screen.getByRole("button", { name: /place demo trade/i }));

    await waitFor(() =>
      expect(calls.some((call) => call.method === "POST" && call.url.endsWith("/api/trades"))).toBe(true),
    );
    const post = calls.find((call) => call.method === "POST" && call.url.endsWith("/api/trades"));
    expect(post?.body).toMatchObject({
      symbol: "R_100",
      contract_type: "CALL",
      stake: "1",
      duration: 5,
      duration_unit: "t",
      acknowledge_live_risk: true,
    });
    expect(await screen.findByText(/Trade submitted to Deriv/)).toBeInTheDocument();
  });

  it("saves the agent limits through the settings endpoint", async () => {
    const calls = stubFetch({
      answers: { "PUT /api/agents/settings": { ...settings, daily_profit_target: "1.00" } },
    });
    render(<Dashboard user={user} onLogout={() => {}} />);
    await screen.findByText(/CR123/);

    fireEvent.click(screen.getByRole("button", { name: /save agent limits/i }));

    await waitFor(() =>
      expect(calls.some((call) => call.method === "PUT" && call.url.endsWith("/api/agents/settings"))).toBe(true),
    );
    expect(await screen.findByText(/Profit targets are goals, not guaranteed returns/)).toBeInTheDocument();
  });

  it("shows a dismissible notice and a dismissible error", async () => {
    stubFetch({ missing: ["POST /api/agents/scan"] });
    render(<Dashboard user={user} onLogout={() => {}} />);
    await screen.findByText(/CR123/);

    fireEvent.click(screen.getByRole("button", { name: /run agent team scan/i }));

    // The panels render their own alerts when their endpoints are missing, so the
    // assertion is about the Dashboard's own banner: it appears and it can be dismissed.
    const findBanner = () =>
      Array.from(document.querySelectorAll("div.notice.error")).find((node) =>
        node.querySelector("button.notice-close"),
      );
    await waitFor(() => expect(findBanner()).toBeTruthy());
    const banner = findBanner() as HTMLElement;
    expect(banner.textContent).toMatch(/not found/);

    fireEvent.click(banner.querySelector("button.notice-close") as HTMLButtonElement);
    await waitFor(() => expect(document.body.contains(banner)).toBe(false));
  });
});
