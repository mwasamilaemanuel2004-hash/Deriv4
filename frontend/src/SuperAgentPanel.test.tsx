import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { SuperAgentPanel } from "./SuperAgentPanel";

const catalog = {
  token_level: 3,
  entitlement: {
    id: 1,
    token_level: 3,
    modes: ["standard", "market_x100", "super_agent"],
    limits: { objectives_per_day: 5, bot_reviews_per_hour: 20 },
    expires_at: "2027-01-15T00:00:00Z",
  },
  financial_permissions: ["trade.live", "trade.write"],
  financial_note:
    "Super Agent never grants trade.write or trade.live. Execution authorization is a separate domain enforced by the execution gateway.",
  skills: [
    { domain: "trading", label: "Trading intelligence", version: "1.0", status: "implemented", state: "available", route_enabled: true, requires_approval: false, permissions: [], execution_mode: "review_only", dependencies: ["market.data", "risk.guardian"], input_contract: ["market_context"], output_contract: ["analysis"], data_scope: ["market_data"], approval_policy: "No order submission.", audit_required: true, failure_policy: "fail_closed", probe_passed: true, probe_state: "passed", detail: "Orders remain behind Hard Risk." },
    { domain: "betting", label: "Betting", version: "1.0", status: "not_implemented", state: "blocked", route_enabled: false, requires_approval: false, permissions: [], execution_mode: "blocked", dependencies: ["jurisdiction_legal_review"], input_contract: ["educational_question_only"], output_contract: ["risk_explanation"], data_scope: ["public_information_only"], approval_policy: "No wagering or bankroll actions.", audit_required: true, failure_policy: "fail_closed", probe_passed: null, probe_state: "not_configured", detail: "Blocked pending jurisdiction/legal review." },
    { domain: "ecommerce", label: "E-commerce and dropshipping", version: "1.0", status: "not_implemented", state: "unavailable", route_enabled: false, requires_approval: true, permissions: [], execution_mode: "approval_gated_not_connected", dependencies: ["product_provider", "store_connector"], input_contract: ["product_brief"], output_contract: ["draft_listing"], data_scope: ["approved_store_data"], approval_policy: "Owner approval before publishing or purchasing.", audit_required: true, failure_policy: "fail_closed", probe_passed: null, probe_state: "not_configured", detail: "No product or store workflow is registered." },
  ],
  modes: [
    {
      mode: "standard",
      label: "Standard agent",
      description: "Analysis, bot assistance and simple research.",
      state: "active",
      entitled: true,
      opt_in_required: false,
      capabilities: [
        {
          key: "market_intelligence",
          label: "Market intelligence",
          status: "implemented",
          state: "active",
          detail: "Behaviour profiles and regime detection.",
          touches_execution: false,
        },
      ],
    },
    {
      mode: "super_agent",
      label: "Super Agent",
      description: "Objective planning and task decomposition.",
      state: "degraded",
      entitled: true,
      opt_in_required: false,
      capabilities: [
        {
          key: "task_orchestration",
          label: "Task orchestration",
          status: "partial",
          state: "degraded",
          detail: "Objectives are planned and stored. No autonomous executor runs them yet.",
          touches_execution: false,
        },
      ],
    },
    {
      mode: "super_agent_trader",
      label: "Super Agent Trader",
      description: "Super Agent plus execution review.",
      state: "blocked",
      entitled: false,
      opt_in_required: true,
      capabilities: [
        {
          key: "execution_review",
          label: "Execution review",
          status: "tested",
          state: "blocked",
          detail: "Reads the B4 gateway. It cannot submit an order.",
          touches_execution: true,
        },
      ],
    },
  ],
};

const objectives = {
  objectives: [
    {
      id: 4,
      user_id: 2,
      mode: "super_agent",
      kind: "capital_growth",
      goal: "grow the account ten times",
      status: "awaiting_approval",
      financial_target: { capital: "1000", target: "10000", months: 12 },
      plan: {
        kind: "capital_growth",
        tasks: [
          {
            key: "feasibility",
            title: "Compute the required return",
            owner: "l3_expert",
            depends_on: ["define_objective"],
            requires_approval: false,
            budget_units: 1,
            success_criteria: "A required-return figure with its assumptions.",
            produces: "feasibility report",
            state: "planned",
          },
        ],
        milestones: ["Objective recorded"],
        stop_conditions: ["Hard Risk returns a block."],
        approvals_required: ["risk_budget"],
        total_budget: 9,
        notes: [],
      },
      feasibility: {
        verdict: "unsupported_by_evidence",
        required_annual_return_pct: "900.0000",
        reasons: ["A required annual return of 900% is not supported by any evidence recorded."],
        risk_of_ruin: null,
      },
      evidence: {
        executor: "none",
        executor_note:
          "No autonomous executor runs these tasks in this release. An objective records what was agreed.",
      },
      approval_required: true,
      approved_by: null,
      approved_at: null,
      cancelled_at: null,
      created_at: "2026-12-16T09:00:00Z",
    },
  ],
};

const inventory = {
  entries: [
    {
      key: "session_tokens",
      purpose: "Access token signing",
      algorithm: "JWT HS256 (HMAC-SHA256)",
      location: "app/security/tokens.py",
      rotation: "Single shared secret",
      quantum_status: "not_supported",
      risk: "medium",
      migration: "Replace HS256 with a hybrid signature once a reviewed library is available.",
      note: "No algorithm agility today.",
    },
  ],
  summary: {
    entries: 8,
    by_status: { pqc_ready: 2, not_supported: 6 },
    quantum_safe: false,
    statement: "This application is not quantum-safe.",
  },
  standard_note: "Post-quantum targets are ML-KEM, ML-DSA and SLH-DSA.",
};

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);

});

function respond(body: unknown, status = 200) {
  fetchMock.mockResolvedValue({
    ok: status < 400,
    status,
    json: async () => body,
  });
}

describe("SuperAgentPanel", () => {
  it("shows the entitlement and the honest mode states", async () => {
    respond(catalog);
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => inventory });

    render(<SuperAgentPanel />);

    expect(await screen.findByText("Token level 3")).toBeInTheDocument();
    expect(screen.getByText("5 objectives/day · 20 reviews/hour")).toBeInTheDocument();
    expect(screen.getByText(/Super Agent never grants trade\.write or trade\.live/)).toBeInTheDocument();
    // A blocked mode says so rather than looking selectable.
    expect(screen.getAllByText("blocked")).toHaveLength(3);
    expect(screen.getByText("degraded")).toBeInTheDocument();
  });

  it("labels a mode capability by its real implementation status", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => inventory });

    render(<SuperAgentPanel />);

    // The selector changes which capability set is shown, and the status is the
    // implementation status, not a marketing word.
    fireEvent.click(await screen.findByRole("button", { name: "Super Agent" }));
    expect(await screen.findByText("partial")).toBeInTheDocument();
    // Both the mode row and the capability row say degraded; neither is hidden.
    expect(screen.getAllByText("degraded")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Super Agent Trader" }));
    expect(await screen.findByText("reviews execution; cannot submit")).toBeInTheDocument();
    expect(screen.getByText("Execution review")).toBeInTheDocument();
  });

  it("reports a financial objective as unsupported rather than optimistic", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => inventory });

    render(<SuperAgentPanel />);

    expect(await screen.findByText("grow the account ten times")).toBeInTheDocument();
    expect(screen.getByText("unsupported by evidence")).toBeInTheDocument();
    expect(screen.getByText("900.0000% a year required")).toBeInTheDocument();
    expect(screen.getByText("awaiting approval")).toBeInTheDocument();
  });

  it("states that no autonomous executor runs an objective", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => inventory });

    render(<SuperAgentPanel />);

    expect(
      await screen.findByText(/No autonomous executor runs these tasks in this release/),
    ).toBeInTheDocument();
  });

  it("shows the cryptographic inventory as not quantum-safe", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => inventory });

    render(<SuperAgentPanel />);

    expect(await screen.findByText("This application is not quantum-safe.")).toBeInTheDocument();
    expect(screen.getByText("not supported")).toBeInTheDocument();
    expect(screen.getByText(/ML-KEM, ML-DSA and SLH-DSA/)).toBeInTheDocument();
  });

  it("reports a missing role instead of inventing data", async () => {
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 403,
      json: async () => ({ detail: "forbidden" }),
    });
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 403,
      json: async () => ({ detail: "forbidden" }),
    });

    render(<SuperAgentPanel />);

    await waitFor(() =>
      expect(screen.getByText(/cannot read Super Agent state/)).toBeInTheDocument(),
    );
  });

  it("keeps the modes visible when only the inventory is forbidden", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 403,
      json: async () => ({ detail: "forbidden" }),
    });

    render(<SuperAgentPanel />);

    expect(await screen.findByText("Standard agent")).toBeInTheDocument();
    expect(screen.queryByText("Cryptographic inventory")).not.toBeInTheDocument();
  });

  it("turns a network failure into an error line", async () => {
    fetchMock.mockRejectedValueOnce(new ApiError("Super Agent state could not be loaded.", 500));
    fetchMock.mockRejectedValueOnce(new ApiError("Super Agent state could not be loaded.", 500));

    render(<SuperAgentPanel />);

    expect(
      await screen.findByText(/Super Agent state could not be loaded/),
    ).toBeInTheDocument();
  });

  it("shows available and blocked Buddy domain skills honestly", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => catalog });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => objectives });
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => inventory });

    render(<SuperAgentPanel />);

    expect(await screen.findByText("Buddy domain skills")).toBeInTheDocument();
    expect(screen.getByText("Trading intelligence")).toBeInTheDocument();
    expect(screen.getByText("Betting")).toBeInTheDocument();
    expect(screen.getByText("explicit approval required")).toBeInTheDocument();
    expect(screen.getByText("review only")).toBeInTheDocument();
    expect(screen.getByText(/Dependencies: market.data, risk.guardian/)).toBeInTheDocument();
    expect(screen.getAllByText(/Failure: fail_closed; audit: required/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Input: market_context/)).toBeInTheDocument();
    expect(screen.getByText(/Output: analysis/)).toBeInTheDocument();
    expect(screen.getByText(/Version 1.0; probe passed/)).toBeInTheDocument();
    expect(screen.getAllByText(/probe not configured/).length).toBeGreaterThan(0);
  });

});
