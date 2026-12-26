import { describe, expect, it } from "vitest";
import type { Market } from "../api";
import { groupMarkets } from "../markets";

function market(symbol: string, marketName: string, submarketName: string, open = true): Market {
  return {
    symbol,
    display_name: symbol,
    market: marketName.toLowerCase(),
    market_name: marketName,
    submarket: submarketName.toLowerCase(),
    submarket_name: submarketName,
    exchange_is_open: open,
  };
}

describe("groupMarkets", () => {
  it("keeps every pair, however many there are", () => {
    const markets = [
      ...Array.from({ length: 60 }, (_, index) => market(`syn${index}`, "Synthetic", "Continuous")),
      market("frxEURUSD", "Forex", "Major Pairs"),
      market("cryETHUSD", "Cryptocurrency", "Crypto Pairs", false),
    ];

    const groups = groupMarkets(markets);
    const symbols = groups.flatMap((group) =>
      group.submarkets.flatMap((submarket) => submarket.markets.map((item) => item.symbol)),
    );

    expect(symbols).toHaveLength(markets.length);
    expect(new Set(symbols).size).toBe(markets.length);
    expect(symbols).toContain("frxEURUSD");
    expect(symbols).toContain("cryETHUSD");
  });

  it("nests submarkets under their market and preserves input order", () => {
    const groups = groupMarkets([
      market("R_10", "Synthetic", "Continuous"),
      market("R_25", "Synthetic", "Continuous"),
      market("frxEURUSD", "Forex", "Major Pairs"),
    ]);

    expect(groups.map((group) => group.name)).toEqual(["Synthetic", "Forex"]);
    expect(groups[0].submarkets[0].markets.map((item) => item.symbol)).toEqual(["R_10", "R_25"]);
  });

  it("returns an empty list for an empty catalogue", () => {
    expect(groupMarkets([])).toEqual([]);
  });
});
