import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Building2, Globe2, Plus, RefreshCw } from "lucide-react";
import { api } from "./api";

/**
 * Stocks & Global Exchanges.
 *
 * Every number here comes from the server: the exchange directory, the holdings ledger and the
 * valuation. Nothing is invented locally, and a market that cannot be traded says so on the
 * row instead of offering a button that would fail.
 */

interface Exchange {
  code: string;
  name: string;
  region: string;
  currency: string;
  capability: string;
  execution_capable: boolean;
  licence_required: boolean;
  indices: string[];
}

interface Position {
  exchange: string;
  symbol: string;
  shares: string;
  average_cost: string;
  currency: string;
  cost_basis: string;
}

interface ValuationRow {
  exchange: string;
  symbol: string;
  shares: string;
  price_status: string;
  market_value: string | null;
  unrealized: string | null;
  allocation_pct: string | null;
}

interface Valuation {
  target_currency: string;
  rows: ValuationRow[];
  totals: Record<string, string>;
  total_return: string;
  return_pct: string | null;
  data_status: string;
  data_notes: string[];
}

const EMPTY_FORM = {
  exchange: "DSE",
  symbol: "",
  kind: "buy",
  quantity: "",
  price: "",
  currency: "TZS",
  traded_at: new Date().toISOString().slice(0, 10),
};

export function StocksPanel() {
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [valuation, setValuation] = useState<Valuation | null>(null);
  const [target, setTarget] = useState("TZS");
  const [query, setQuery] = useState("");
  const [form, setForm] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [directory, holdings] = await Promise.all([
        api<{ exchanges: Exchange[] }>("/stocks/exchanges"),
        api<{ positions: Position[] }>("/stocks/holdings"),
      ]);
      setExchanges(directory.exchanges);
      setPositions(holdings.positions);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not load stock data.");
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const loadValuation = useCallback(async () => {
    setError(null);
    try {
      const result = await api<{ valuation: Valuation }>(`/stocks/portfolio?target=${target}`);
      setValuation(result.valuation);
    } catch (caught) {
      setValuation(null);
      setError(caught instanceof Error ? caught.message : "Valuation failed.");
    }
  }, [target]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return exchanges;
    return exchanges.filter(
      (exchange) =>
        exchange.code.toLowerCase().includes(needle) ||
        exchange.name.toLowerCase().includes(needle),
    );
  }, [exchanges, query]);

  async function addTransaction(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/stocks/holdings", {
        method: "POST",
        body: JSON.stringify({
          ...form,
          symbol: form.symbol.toUpperCase(),
          currency: form.currency.toUpperCase(),
          traded_at: `${form.traded_at}T00:00:00Z`,
          fees: "0",
          taxes: "0",
        }),
      });
      setForm({ ...EMPTY_FORM, exchange: form.exchange, currency: form.currency });
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The transaction was not stored.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <section className="panel" id="stocks">
        <div className="panel-heading">
          <div>
            <div className="eyebrow">INVESTMENTS</div>
            <h2>Stocks &amp; global exchanges</h2>
          </div>
          <button className="button" onClick={() => void load()} disabled={busy}>
            <RefreshCw size={15} /> Refresh
          </button>
        </div>

        {error ? (
          <div className="inline-help error-state" role="alert">
            <AlertTriangle size={15} /> {error}
          </div>
        ) : null}

        <div className="stocks-grid">
          <div className="stocks-section">
            <h3>
              <Globe2 size={16} /> Exchange directory ({exchanges.length})
            </h3>
            <label className="stocks-search">
              Search exchanges
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="DSE, London, Tokyo..."
              />
            </label>
            {!loaded ? (
              <p className="muted">Loading the exchange directory...</p>
            ) : (
              <ul className="exchange-list">
                {visible.map((exchange) => (
                  <li key={exchange.code}>
                    <div>
                      <strong>{exchange.code}</strong>
                      <span> {exchange.name}</span>
                    </div>
                    <div className="exchange-meta">
                      <span className="chip">{exchange.region}</span>
                      <span className="chip">{exchange.currency}</span>
                      <span className={`chip ${exchange.execution_capable ? "" : "muted-chip"}`}>
                        {exchange.execution_capable ? "execution" : "tracking only"}
                      </span>
                      {exchange.licence_required ? (
                        <span className="chip muted-chip">licence required</span>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <p className="muted">
              No exchange in this deployment has an active execution route. Holdings are tracked
              and analysed; an order can never be routed to a tracking-only market.
            </p>
          </div>

          <div className="stocks-section">
            <h3>
              <Building2 size={16} /> My holdings ({positions.length})
            </h3>
            {positions.length === 0 ? (
              <div className="empty-state">
                <strong>No holdings recorded</strong>
                <span>Add a purchase below, or import a CSV from the API.</span>
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Exchange</th>
                      <th>Symbol</th>
                      <th>Shares</th>
                      <th>Average cost</th>
                      <th>Cost basis</th>
                    </tr>
                  </thead>
                  <tbody>
                    {positions.map((position) => (
                      <tr key={`${position.exchange}-${position.symbol}`}>
                        <td>{position.exchange}</td>
                        <td>
                          <strong>{position.symbol}</strong>
                        </td>
                        <td>{position.shares}</td>
                        <td>
                          {position.average_cost} {position.currency}
                        </td>
                        <td>
                          {position.cost_basis} {position.currency}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <form className="stock-form" onSubmit={addTransaction}>
              <label>
                Exchange
                <select
                  value={form.exchange}
                  onChange={(event) => setForm({ ...form, exchange: event.target.value })}
                >
                  {exchanges.map((exchange) => (
                    <option key={exchange.code} value={exchange.code}>
                      {exchange.code}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Symbol
                <input
                  value={form.symbol}
                  onChange={(event) => setForm({ ...form, symbol: event.target.value })}
                  required
                  placeholder="CRDB"
                />
              </label>
              <label>
                Type
                <select
                  value={form.kind}
                  onChange={(event) => setForm({ ...form, kind: event.target.value })}
                >
                  <option value="buy">Buy</option>
                  <option value="sell">Sell</option>
                  <option value="dividend">Dividend</option>
                  <option value="split">Split</option>
                  <option value="rights">Rights</option>
                  <option value="fee">Fee</option>
                </select>
              </label>
              <label>
                Quantity
                <input
                  value={form.quantity}
                  onChange={(event) => setForm({ ...form, quantity: event.target.value })}
                  inputMode="decimal"
                  required
                />
              </label>
              <label>
                Price
                <input
                  value={form.price}
                  onChange={(event) => setForm({ ...form, price: event.target.value })}
                  inputMode="decimal"
                  required
                />
              </label>
              <label>
                Currency
                <input
                  value={form.currency}
                  onChange={(event) => setForm({ ...form, currency: event.target.value })}
                  maxLength={3}
                  required
                />
              </label>
              <label>
                Date
                <input
                  type="date"
                  value={form.traded_at}
                  onChange={(event) => setForm({ ...form, traded_at: event.target.value })}
                  required
                />
              </label>
              <button className="button primary" type="submit" disabled={busy}>
                <Plus size={15} /> {busy ? "Saving..." : "Add transaction"}
              </button>
            </form>
          </div>
        </div>
      </section>

      <section className="panel" id="portfolio-stocks">
        <div className="panel-heading">
          <div>
            <div className="eyebrow">PORTFOLIO</div>
            <h2>Valuation</h2>
          </div>
          <div className="stocks-actions">
            <label>
              Report currency
              <select value={target} onChange={(event) => setTarget(event.target.value)}>
                <option value="TZS">TZS</option>
                <option value="USD">USD</option>
                <option value="GBP">GBP</option>
                <option value="EUR">EUR</option>
                <option value="INR">INR</option>
                <option value="JPY">JPY</option>
              </select>
            </label>
            <button className="button" onClick={() => void loadValuation()} disabled={busy}>
              Recalculate
            </button>
          </div>
        </div>

        {valuation === null ? (
          <p className="muted">
            Recalculate to value the portfolio. A price is only used when a source reported it,
            and its age is shown.
          </p>
        ) : (
          <>
            {valuation.data_status !== "complete" ? (
              <div className="inline-help" role="status">
                <AlertTriangle size={15} /> Data is {valuation.data_status}: some holdings have no
                current price. Values below are not live prices.
              </div>
            ) : null}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Holding</th>
                    <th>Shares</th>
                    <th>Price status</th>
                    <th>Market value</th>
                    <th>Unrealized</th>
                    <th>Allocation</th>
                  </tr>
                </thead>
                <tbody>
                  {valuation.rows.map((row) => (
                    <tr key={`${row.exchange}-${row.symbol}`}>
                      <td>
                        {row.exchange} {row.symbol}
                      </td>
                      <td>{row.shares}</td>
                      <td>
                        <span className={`chip ${row.price_status === "live" ? "" : "muted-chip"}`}>
                          {row.price_status}
                        </span>
                      </td>
                      <td>{row.market_value ?? "—"}</td>
                      <td>{row.unrealized ?? "—"}</td>
                      <td>{row.allocation_pct ? `${row.allocation_pct}%` : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <dl className="valuation-totals">
              <div>
                <dt>Total return ({valuation.target_currency})</dt>
                <dd>{valuation.total_return}</dd>
              </div>
              <div>
                <dt>Return</dt>
                <dd>{valuation.return_pct ? `${valuation.return_pct}%` : "—"}</dd>
              </div>
            </dl>
            {valuation.data_notes.length > 0 ? (
              <ul className="data-notes">
                {valuation.data_notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            ) : null}
          </>
        )}
      </section>
    </>
  );
}
