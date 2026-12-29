import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiMalformedResponseError, ApiSchemaError, api, apiValidated } from "../api";
import { accountSchema } from "../schemas";
import { clearErrorLog, getErrorLog } from "../errorLog";

function response(body: string, status = 200, contentType = "application/json"): Response {
  return new Response(body, { status, headers: { "Content-Type": contentType } });
}

describe("malformed 2xx responses", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    clearErrorLog();
  });

  afterEach(() => vi.unstubAllGlobals());

  it.each([
    ["empty body", ""],
    ["html error page", "<!doctype html><h1>Gateway</h1>"],
    ["truncated json", '{"account_type": "demo",'],
    ["whitespace only", "   \n "],
  ])("rejects a %s with 200 instead of casting it", async (_label, body) => {
    fetchMock.mockResolvedValueOnce(response(body));
    await expect(api("/account")).rejects.toBeInstanceOf(ApiMalformedResponseError);
    expect(getErrorLog()[0].kind).toBe("malformed-json");
  });

  it("keeps the JSON primitive but the schema rejects it", async () => {
    fetchMock.mockResolvedValueOnce(response("null"));
    await expect(apiValidated("/account", accountSchema)).rejects.toBeInstanceOf(ApiSchemaError);
    expect(getErrorLog()[0].kind).toBe("schema");
  });

  it("rejects an object where the UI needs a balance", async () => {
    fetchMock.mockResolvedValueOnce(response(JSON.stringify({ account_type: "demo", login_id: "VRTC1", currency: "USD" })));
    const failure = await apiValidated("/account", accountSchema).catch((reason: unknown) => reason);
    expect(failure).toBeInstanceOf(ApiSchemaError);
    expect((failure as ApiSchemaError).problems.join(" ")).toMatch(/balance/);
  });

  it("accepts a valid payload and records no error", async () => {
    const account = { account_type: "demo", login_id: "VRTC1", currency: "USD", balance: "10.00" };
    fetchMock.mockResolvedValueOnce(response(JSON.stringify(account)));
    await expect(apiValidated("/account", accountSchema)).resolves.toEqual(account);
    expect(getErrorLog()).toHaveLength(0);
  });

  it("keeps the server detail on a 4xx and logs it as http", async () => {
    fetchMock.mockResolvedValueOnce(response(JSON.stringify({ detail: "Account not connected." }), 404));
    await expect(api("/account")).rejects.toMatchObject({ message: "Account not connected.", status: 404 });
    expect(getErrorLog()[0].kind).toBe("http");
  });

  it("explains an offline failure instead of a fetch error", async () => {
    const original = navigator.onLine;
    Object.defineProperty(navigator, "onLine", { configurable: true, value: false });
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(api("/trades")).rejects.toMatchObject({ status: 0 });
    expect(getErrorLog()[0].kind).toBe("offline");
    Object.defineProperty(navigator, "onLine", { configurable: true, value: original });
  });

  it("never stores response bodies in the error log", async () => {
    fetchMock.mockResolvedValueOnce(response(JSON.stringify({ balance: "SECRET-BALANCE" })));
    await apiValidated("/account", accountSchema).catch(() => undefined);
    expect(JSON.stringify(getErrorLog())).not.toContain("SECRET-BALANCE");
  });
});
