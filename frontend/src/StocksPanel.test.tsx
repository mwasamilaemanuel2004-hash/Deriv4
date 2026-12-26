import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { StocksPanel } from "./StocksPanel";

vi.mock("./api", () => ({ api: vi.fn(), ApiError: class ApiError extends Error {} }));

const directory = {
  exchanges: [
    { code: "DSE", name: "Dar es Salaam Stock Exchange", region: "Africa", currency: "TZS",
      capability: "tracking_only", execution_capable: false, licence_required: true, indices: ["DSEI"] },
    { code: "LSE", name: "London Stock Exchange", region: "Europe", currency: "GBP",
      capability: "tracking_only", execution_capable: false, licence_required: false, indices: ["FTSE100"] },
  ],
};

describe("StocksPanel", () => {
  beforeEach(() => vi.mocked(api).mockReset());

  it("shows the exchange directory with tracking-only status", async () => {
    vi.mocked(api)
      .mockResolvedValueOnce(directory)
      .mockResolvedValueOnce({ positions: [] });
    render(<StocksPanel />);
    await waitFor(() => expect(screen.getByText(/Dar es Salaam Stock Exchange/)).toBeInTheDocument());
    expect(screen.getAllByText(/tracking only/i).length).toBeGreaterThan(0);
  });

  it("states that no holding is recorded instead of inventing one", async () => {
    vi.mocked(api)
      .mockResolvedValueOnce(directory)
      .mockResolvedValueOnce({ positions: [] });
    render(<StocksPanel />);
    await waitFor(() => expect(screen.getByText(/No holdings recorded/)).toBeInTheDocument());
  });

  it("reports a load failure rather than showing an empty market", async () => {
    vi.mocked(api).mockRejectedValueOnce(new Error("Server unavailable"));
    render(<StocksPanel />);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Server unavailable"));
  });

  it("labels a partial valuation and never shows an unavailable price as a value", async () => {
    vi.mocked(api)
      .mockResolvedValueOnce(directory)
      .mockResolvedValueOnce({ positions: [] })
      .mockResolvedValueOnce({
        valuation: {
          target_currency: "TZS", totals: {}, total_return: "0", return_pct: null,
          data_status: "partial",
          data_notes: ["DSE:CRDB has no quote"],
          rows: [{ exchange: "DSE", symbol: "CRDB", shares: "100", price_status: "unavailable",
                   market_value: null, unrealized: null, allocation_pct: null }],
        },
      });
    render(<StocksPanel />);
    await waitFor(() => expect(screen.getByText(/Dar es Salaam/)).toBeInTheDocument());
    screen.getByRole("button", { name: /Recalculate/i }).click();
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/partial/i));
    expect(screen.getByText(/no quote/)).toBeInTheDocument();
  });
});
