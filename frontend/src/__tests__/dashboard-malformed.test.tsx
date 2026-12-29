import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Dashboard } from "../Dashboard";
import { ErrorBoundary } from "../ErrorBoundary";
import { clearErrorLog, getErrorLog } from "../errorLog";

const malformed = new Set<string>(["/api/account", "/api/trades", "/api/markets", "/api/agents/settings"]);

function respond(path: string): Response {
  if (malformed.has(path)) {
    // A 200 that claims success but carries a shape the dashboard cannot trust.
    return new Response(JSON.stringify({ status: "ok" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }
  if (path.startsWith("/api/venues") || path === "/api/providers") {
    return new Response(JSON.stringify({}), { status: 200 });
  }
  return new Response(JSON.stringify([]), { status: 200 });
}

describe("dashboard with malformed API data", () => {
  beforeEach(() => {
    clearErrorLog();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => respond(String(input))),
    );
  });

  afterEach(() => vi.unstubAllGlobals());

  it("shows an integrity notice instead of a white screen", async () => {
    render(
      <ErrorBoundary area="Trading workspace">
        <Dashboard user={{ id: 1, email: "owner@example.com" }} onLogout={() => undefined} />
      </ErrorBoundary>,
    );

    await waitFor(() => expect(screen.getByText(/Some data could not be verified/)).toBeInTheDocument());
    expect(screen.getByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    expect(screen.queryByText(/could not be displayed/)).not.toBeInTheDocument();
  });

  it("never renders a guessed balance, open count or settled P/L", async () => {
    render(
      <ErrorBoundary area="Trading workspace">
        <Dashboard user={{ id: 1, email: "owner@example.com" }} onLogout={() => undefined} />
      </ErrorBoundary>,
    );

    await waitFor(() => expect(screen.getByText(/Some data could not be verified/)).toBeInTheDocument());
    expect(screen.getByText("Contract history unavailable")).toBeInTheDocument();
    expect(screen.queryByText(/No contracts yet/)).not.toBeInTheDocument();
    expect(screen.queryByText("$0.00")).not.toBeInTheDocument();
  });

  it("records schema failures with the offending section", async () => {
    render(
      <ErrorBoundary area="Trading workspace">
        <Dashboard user={{ id: 1, email: "owner@example.com" }} onLogout={() => undefined} />
      </ErrorBoundary>,
    );

    await waitFor(() => expect(getErrorLog().length).toBeGreaterThan(0));
    const sources = getErrorLog().map((entry) => entry.source);
    expect(sources).toContain("GET /account");
    expect(sources).toContain("GET /trades");
    expect(getErrorLog().every((entry) => entry.kind === "schema")).toBe(true);
  });
});
