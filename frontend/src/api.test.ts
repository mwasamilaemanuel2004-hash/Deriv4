import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";

function mockFetch(response: Partial<Response> & { json?: () => Promise<unknown> }) {
  const fetchMock = vi.fn().mockResolvedValue({
    status: 200,
    ok: true,
    json: async () => ({}),
    ...response,
  } as Response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it("prefixes the api path and sends the stored bearer token", async () => {
    localStorage.setItem("deriv4_token", "abc123");
    const fetchMock = mockFetch({ json: async () => ({ status: "ok" }) });

    await api("/system/health");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/system/health");
    const headers = init.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer abc123");
    expect(headers.get("Content-Type")).toBe("application/json");
  });

  it("omits the authorization header when no token is stored", async () => {
    const fetchMock = mockFetch({ json: async () => ({}) });

    await api("/markets");

    const [, init] = fetchMock.mock.calls[0];
    expect((init.headers as Headers).get("Authorization")).toBeNull();
  });

  it("returns the parsed body", async () => {
    mockFetch({ json: async () => ({ provider: "deriv" }) });

    await expect(api("/system/integrations")).resolves.toEqual({ provider: "deriv" });
  });

  it("returns undefined for 204 responses", async () => {
    mockFetch({ status: 204, json: async () => ({}) });

    await expect(api("/account", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("raises ApiError with the server detail and status", async () => {
    mockFetch({ status: 403, ok: false, json: async () => ({ detail: "Forbidden." }) });

    await expect(api("/system/health")).rejects.toMatchObject({
      message: "Forbidden.",
      status: 403,
    });
  });

  it("falls back to a safe message when the error body is not JSON", async () => {
    mockFetch({
      status: 500,
      ok: false,
      json: async () => {
        throw new Error("not json");
      },
    });

    await expect(api("/system/health")).rejects.toBeInstanceOf(ApiError);
    await expect(api("/system/health")).rejects.toMatchObject({
      message: "The request could not be completed.",
      status: 500,
    });
  });

  it("propagates network failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(api("/system/health")).rejects.toThrow("Failed to fetch");
  });
});
