import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AgentsPanel } from "./AgentsPanel";

const policies = vi.fn();
const tasks = vi.fn();
const runTask = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    api: (path: string, init?: RequestInit) => {
      if (path === "/agents/policies") return policies();
      if (path === "/agents/tasks" && !init?.method) return tasks();
      if (path === "/agents/tasks") return runTask(JSON.parse(String(init?.body)));
      return Promise.reject(new Error(`unexpected path ${path}`));
    },
  };
});

const catalogue = {
  policies: [
    {
      agent_id: "market_expert",
      role: "expert",
      supervisor: "market_supervisor",
      allowed_tools: ["read_market_data", "propose_strategy"],
      allowed_datasets: ["quote", "ohlcv"],
      token_budget: 60000,
      timeout_seconds: 120,
      retry_limit: 2,
      max_proposal_notional: "0",
      requires_human_approval: true,
      execution_allowed: false,
    },
    {
      agent_id: "buddy",
      role: "assistant",
      supervisor: null,
      allowed_tools: ["read_market_data", "read_news"],
      allowed_datasets: ["quote", "news"],
      token_budget: 20000,
      timeout_seconds: 60,
      retry_limit: 1,
      max_proposal_notional: "0",
      requires_human_approval: true,
      execution_allowed: false,
    },
  ],
};

const report = {
  task_key: "abc123",
  agent_id: "market_expert",
  objective: "volatility is inside its band",
  status: "awaiting_approval",
  step_count: 1,
  steps: [
    {
      index: 0,
      tool: "propose_strategy",
      symbol: "R_100",
      outcome: "proposed",
      reason: "authorized and recorded as a proposal; a human must approve it",
      code: null,
      attempts: 1,
    },
  ],
  pending_approvals: 1,
  executed: false,
  duration_ms: 4,
  error: null,
  note: "The proposals are recorded and wait for a human. Execution stays off until then.",
  started_at: "2026-01-01T12:00:00Z",
  finished_at: "2026-01-01T12:00:00Z",
};

describe("AgentsPanel", () => {
  beforeEach(() => {
    policies.mockReset();
    tasks.mockReset();
    runTask.mockReset();
  });

  it("says plainly that no task has run when the history is empty", async () => {
    policies.mockResolvedValue(catalogue);
    tasks.mockResolvedValue([]);
    render(<AgentsPanel />);
    expect(await screen.findByText(/No task has run yet/)).toBeInTheDocument();
  });

  it("lists recent tasks with their status", async () => {
    policies.mockResolvedValue(catalogue);
    tasks.mockResolvedValue([report]);
    render(<AgentsPanel />);
    expect(await screen.findByText("awaiting approval")).toBeInTheDocument();
    expect(screen.getAllByText("market_expert").length).toBeGreaterThan(0);
    expect(screen.getByText(/1 recent tasks/)).toBeInTheDocument();
  });

  it("needs a rationale before it will run a task", async () => {
    policies.mockResolvedValue(catalogue);
    tasks.mockResolvedValue([]);
    render(<AgentsPanel />);
    await screen.findByText(/No task has run yet/);
    expect(screen.getByRole("button", { name: /Run task/ })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Rationale"), { target: { value: "vol is calm" } });
    expect(screen.getByRole("button", { name: /Run task/ })).toBeEnabled();
  });

  it("reports the verdict without claiming an execution", async () => {
    policies.mockResolvedValue(catalogue);
    tasks.mockResolvedValueOnce([]).mockResolvedValueOnce([report]);
    runTask.mockResolvedValue(report);
    render(<AgentsPanel />);
    await screen.findByText(/No task has run yet/);

    fireEvent.change(screen.getByLabelText("Rationale"), { target: { value: "vol is calm" } });
    fireEvent.click(screen.getByRole("button", { name: /Run task/ }));

    const block = await screen.findByTestId("task-report");
    expect(block).toHaveTextContent("awaiting approval");
    expect(block).toHaveTextContent("no");
    expect(runTask).toHaveBeenCalledWith({
      agent_id: "market_expert",
      objective: "vol is calm",
      steps: [{ tool: "propose_strategy", symbol: "R_100", rationale: "vol is calm" }],
    });
    await waitFor(() => expect(screen.getByText(/wait for a human/)).toBeInTheDocument());
  });

  it("shows a refusal code as a refusal", async () => {
    policies.mockResolvedValue(catalogue);
    tasks.mockResolvedValue([]);
    runTask.mockResolvedValue({
      ...report,
      status: "refused",
      pending_approvals: 0,
      steps: [
        {
          index: 0,
          tool: "propose_order",
          symbol: "R_100",
          outcome: "refused",
          reason: "propose_order is not granted to market_expert",
          code: "tool_not_granted",
          attempts: 1,
        },
      ],
    });
    render(<AgentsPanel />);
    await screen.findByText(/No task has run yet/);
    fireEvent.change(screen.getByLabelText("Rationale"), { target: { value: "momentum" } });
    fireEvent.click(screen.getByRole("button", { name: /Run task/ }));

    const block = await screen.findByTestId("task-report");
    expect(block).toHaveTextContent("refused");
    expect(block).toHaveTextContent("tool_not_granted");
  });
});
