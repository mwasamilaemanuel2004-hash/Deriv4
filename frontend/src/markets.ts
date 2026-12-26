import type { Market } from "./api";

export interface MarketGroup {
  name: string;
  submarkets: { name: string; markets: Market[] }[];
}

/** Group the catalogue for the select, preserving every pair — no slicing anywhere. */
export function groupMarkets(markets: Market[]): MarketGroup[] {
  const groups = new Map<string, Map<string, Market[]>>();
  for (const market of markets) {
    if (!groups.has(market.market_name)) groups.set(market.market_name, new Map());
    const submarkets = groups.get(market.market_name)!;
    if (!submarkets.has(market.submarket_name)) submarkets.set(market.submarket_name, []);
    submarkets.get(market.submarket_name)!.push(market);
  }
  return Array.from(groups.entries()).map(([name, submarkets]) => ({
    name,
    submarkets: Array.from(submarkets.entries()).map(([subName, items]) => ({
      name: subName,
      markets: items,
    })),
  }));
}
