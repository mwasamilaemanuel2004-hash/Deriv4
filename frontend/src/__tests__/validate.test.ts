import { describe, expect, it } from "vitest";
import { accountSchema, marketSchema, tradeSchema } from "../schemas";
import { v } from "../validate";

describe("decimal validator", () => {
  it("accepts the string form Pydantic emits", () => {
    expect(v.decimal()("10000.50")).toEqual({ ok: true, data: "10000.50" });
  });

  it("normalises a finite JSON number to a string", () => {
    expect(v.decimal()(12.5)).toEqual({ ok: true, data: "12.5" });
  });

  it.each([null, undefined, "", "abc", "NaN", Infinity, {}, [], true])(
    "rejects %s instead of turning it into a number",
    (value) => {
      const result = v.decimal()(value);
      expect(result.ok).toBe(false);
    },
  );

  it("rejects an overflowing numeric string", () => {
    expect(v.decimal()("1e999").ok).toBe(false);
  });
});

describe("account schema", () => {
  it("accepts a real account payload", () => {
    const result = accountSchema({ account_type: "demo", login_id: "VRTC1", currency: "USD", balance: "10000.50" });
    expect(result.ok && result.data.balance).toBe("10000.50");
  });

  it("reports a missing balance rather than defaulting it to zero", () => {
    const result = accountSchema({ account_type: "demo", login_id: "VRTC1", currency: "USD" });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems[0]).toMatch(/balance: expected decimal string, got undefined/);
  });

  it("rejects a null balance", () => {
    const result = accountSchema({ account_type: "demo", login_id: "VRTC1", currency: "USD", balance: null });
    expect(result.ok).toBe(false);
  });

  it("rejects an unknown account type", () => {
    const result = accountSchema({ account_type: "real", login_id: "VRTC1", currency: "USD", balance: "1" });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems[0]).toMatch(/one of demo\|live/);
  });

  it("rejects a bare string body", () => {
    expect(accountSchema("ok").ok).toBe(false);
  });

  it("drops unknown keys", () => {
    const result = accountSchema({
      account_type: "demo", login_id: "VRTC1", currency: "USD", balance: "1", injected: "<script>",
    });
    expect(result.ok).toBe(true);
    if (result.ok) expect("injected" in result.data).toBe(false);
  });
});

describe("collection schemas", () => {
  it("points at the offending index", () => {
    const result = v.array(tradeSchema)([validTrade(), { id: 2 }]);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems.some((line) => line.includes("[1]"))).toBe(true);
  });

  it("rejects an object where an array is expected", () => {
    expect(v.array(tradeSchema)({ trades: [] }).ok).toBe(false);
  });

  it("rejects null entries", () => {
    expect(v.array(marketSchema)([null]).ok).toBe(false);
  });

  it("caps the number of reported problems", () => {
    const result = v.array(tradeSchema)(Array.from({ length: 40 }, () => ({})));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.problems.length).toBeLessThanOrEqual(13);
  });
});

function validTrade() {
  return {
    id: 1,
    symbol: "R_100",
    contract_type: "CALL",
    stake: "1",
    currency: "USD",
    duration: 5,
    duration_unit: "t",
    contract_id: null,
    buy_price: null,
    payout: "1.9",
    profit: null,
    status: "open",
    created_at: "2026-01-01T00:00:00Z",
  };
}
