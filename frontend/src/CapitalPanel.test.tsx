import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CapitalPanel } from "./CapitalPanel";

const sessions = {
  at: "2026-12-16T13:00:00Z",
  timezone_note: "Windows are computed in UTC and shown in EAT (UTC+3).",
  markets: [
    {
      division: "forex",
      label: "Forex majors",
      state: "preferred" as const,
      preferred_windows_utc: ["07:00–16:00"],
      preferred_windows_eat: ["10:00–19:00 EAT"],
      always_open: false,
      note: "London/New York overlap carries the deepest liquidity.",
    },
    {
      division: "stocks",
      label: "US stocks",
      state: "closed" as const,
      preferred_windows_utc: ["14:30–16:30"],
      preferred_windows_eat: ["17:30–19:30 EAT"],
      always_open: false,
      note: "Regular US session only.",
    },
  ],
};

const plan = {
  amount: "10",
  currency: "USD",
  tier: "tier_a_micro",
  tier_label: "Tier A — micro capital (1–10)",
  focus: ["capital preservation"],
  caution: "At this size a single spread can exceed a 1% risk budget.",
  growth: {
    verdict: "not_feasible",
    required_annual_rate: "3.9",
    reasons: ["the target needs 390.0% a year"],
    note: "This is arithmetic on the objective, not a forecast.",
  },
};

const schedule = {
  phase: "rest",
  next_phase: "restart",
  next_transition: "2026-12-19T15:00:00+00:00",
  policy: { timezone: "Africa/Dar_es_Salaam", shutdown: "Friday 18:00", restart: "Saturday 18:00" },
};

function stubFetch(handler: (url: string) => unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo) => {
      const url = String(input);
      const body = handler(url);
      if (body === undefined) {
        return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
      }
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

describe("CapitalPanel", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    localStorage.setItem("deriv4_token", "token");
  });

  it("renders the session state the API reported, not a placeholder", async () => {
    stubFetch((url) => (url.includes("/capital/sessions") ? sessions : url.endsWith("/schedule") ? schedule : undefined));
    render(<CapitalPanel />);
    expect(await screen.findByText("Forex majors")).toBeInTheDocument();
    expect(await screen.findByText(/Saturday 18:00/)).toBeInTheDocument();
    expect(screen.getByText("Preferred")).toBeInTheDocument();
    expect(screen.getByText("Closed")).toBeInTheDocument();
    expect(screen.getByText("10:00–19:00 EAT")).toBeInTheDocument();
  });

  it("shows an explicit error when sessions cannot be loaded", async () => {
    stubFetch(() => undefined);
    render(<CapitalPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("not found");
    expect(await screen.findByText("Week phase: unavailable")).toBeInTheDocument();
  });

  it("asks the API for the objective and renders its verdict", async () => {
    stubFetch((url) => {
      if (url.includes("/capital/sessions")) return sessions;
      if (url.endsWith("/schedule")) return schedule;
      return plan;
    });
    render(<CapitalPanel />);
    await screen.findByText("Forex majors");
    fireEvent.click(screen.getByRole("button", { name: /evaluate/i }));
    await waitFor(() => expect(screen.getByText("Not feasible")).toBeInTheDocument());
    expect(screen.getAllByText(/390\.0% a year required/).length).toBeGreaterThan(0);
    expect(screen.getByText(/not a forecast/)).toBeInTheDocument();
  });
});
