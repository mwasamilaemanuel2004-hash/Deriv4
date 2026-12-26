import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    document.cookie = "deriv4_csrf=csrf-value; path=/";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends cookies and no CSRF header on reads", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([]));

    await api("/trades");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/trades");
    expect(init.credentials).toBe("same-origin");
    expect(new Headers(init.headers).get("X-CSRF-Token")).toBeNull();
    expect(new Headers(init.headers).get("Authorization")).toBeNull();
  });

  it("echoes the CSRF cookie on writes", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }, 201));

    await api("/trades", { method: "POST", body: JSON.stringify({}) });

    const [, init] = fetchMock.mock.calls[0];
    expect(new Headers(init.headers).get("X-CSRF-Token")).toBe("csrf-value");
  });

  it("refreshes once and replays the request after a 401", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401))
      .mockResolvedValueOnce(jsonResponse({ access_token: "new" }))
      .mockResolvedValueOnce(jsonResponse([{ id: 1 }]));

    const result = await api<{ id: number }[]>("/trades");

    expect(result).toEqual([{ id: 1 }]);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/auth/refresh");
  });

  it("does not refresh when the refresh call fails", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "revoked" }, 401));

    await expect(api("/trades")).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not try to refresh an auth endpoint", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "Incorrect email or password." }, 401));

    await expect(api("/auth/login", { method: "POST", body: "{}" })).rejects.toThrow(
      "Incorrect email or password.",
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("returns undefined for 204 responses", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(api("/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });
});
