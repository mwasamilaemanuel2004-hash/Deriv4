import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { OperationsPanel } from "./OperationsPanel";

const summary = {
  generated_at: "2026-01-01T12:00:00Z",
  worker: { worker_id: "worker-1", state: "idle" as const, age_seconds: 3, jobs_completed: 4, jobs_failed: 1 },
  queue: { jobs: 2, due: 1, by_status: { pending: 1, succeeded: 1 } },
  jobs: [
    {
      name: "validation-security",
      kind: "validation.security",
      enabled: true,
      status: "pending",
      schedule: "every 1440m",
      last_run_at: null,
      next_run_at: "2026-01-01T13:00:00Z",
    },
  ],
  datasets: [
    {
      division: "deriv",
      symbol: "R_100",
      timeframe: "ticks",
      provider: "deriv",
      versions: 2,
      latest_version: 2,
      latest_status: "verified",
      bars: 500,
      last_retrieved_at: "2026-01-01T11:58:00Z",
      content_hash: "abc",
    },
  ],
  stale_datasets: [],
  divisions: {
    divisions: [
      {
        division: "deriv",
        title: "Deriv Intelligence",
        scope: "synthetic indices",
        status: "verified",
        adapter_state: "implemented",
        data_state: "verified",
        providers: ["deriv"],
        instruments: ["R_100"],
        last_update: "2026-01-01T11:58:00Z",
        data_quality: {},
        execution_available: true,
        notes: "",
        technical_debt: "Dataset verified by the ingestion checks.",
      },
      {
        division: "forex",
        title: "Forex Intelligence",
        scope: "fx",
        status: "no_adapter",
        adapter_state: "unavailable",
        data_state: "no_data_source",
        providers: [],
        instruments: [],
        last_update: null,
        data_quality: {},
        execution_available: false,
        notes: "",
        technical_debt: "No provider selected.",
      },
    ],
    by_status: { verified: 1, no_adapter: 1 },
    usable: ["deriv"],
  },
  validation: {
    risk_scenarios: {
      id: 3,
      kind: "risk_scenarios",
      status: "partial",
      total: 24,
      passed: 20,
      failed: 0,
      started_at: "2026-01-01T10:00:00Z",
      finished_at: "2026-01-01T10:00:02Z",
    },
    security: null,
  },
  counts: { validation_runs: 3, failed_runs: 0, quantum_benchmarks: 4, hardware_benchmarks: 0 },
  recent_runs: [
    {
      id: 7,
      job: "validation-risk-scenarios",
      kind: "validation.risk",
      status: "succeeded",
      attempt: 1,
      started_at: "2026-01-01T10:00:00Z",
      finished_at: "2026-01-01T10:00:02Z",
      error: null,
    },
  ],
  blockers: ["No execution gateway: order-level validation scenarios are blocked."],
  hardware: { quantum: "unavailable", note: "simulator only" },
};

const getValidationSummary = vi.fn();
const runValidation = vi.fn();
const cancelValidationJob = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getValidationSummary: () => getValidationSummary(),
    runValidation: (kind: string) => runValidation(kind),
    cancelValidationJob: (name: string) => cancelValidationJob(name),
  };
});

describe("OperationsPanel", () => {
  beforeEach(() => {
    getValidationSummary.mockReset();
    runValidation.mockReset();
    cancelValidationJob.mockReset();
  });

  it("shows a loading state before data arrives", () => {
    getValidationSummary.mockReturnValue(new Promise(() => {}));
    render(<OperationsPanel />);
    expect(screen.getByText(/Loading the validation centre/)).toBeInTheDocument();
  });

  it("renders worker, datasets, divisions and recorded validation", async () => {
    getValidationSummary.mockResolvedValue(summary);
    render(<OperationsPanel />);

    expect(await screen.findByText("Institutional validation centre")).toBeInTheDocument();
    expect(screen.getByText("Worker idle")).toBeInTheDocument();
    expect(screen.getByText("Deriv Intelligence")).toBeInTheDocument();
    expect(screen.getByText("no adapter")).toBeInTheDocument();
    expect(screen.getAllByText("R_100").length).toBeGreaterThan(0);
    expect(screen.getByText("partial")).toBeInTheDocument();
    expect(screen.getByText("never run")).toBeInTheDocument();
    expect(screen.getByText(/No execution gateway/)).toBeInTheDocument();
    expect(screen.getByText(/Quantum hardware unavailable/i)).toBeInTheDocument();
  });

  it("says so when no worker heartbeat exists", async () => {
    getValidationSummary.mockResolvedValue({
      ...summary,
      worker: { worker_id: "worker-1", state: "absent", age_seconds: null },
    });
    render(<OperationsPanel />);
    expect(await screen.findByText(/No worker heartbeat has been recorded/)).toBeInTheDocument();
  });

  it("reports a restricted role instead of inventing data", async () => {
    getValidationSummary.mockRejectedValue(new ApiError("forbidden", 403));
    render(<OperationsPanel />);
    expect(await screen.findByText(/cannot read operations data/)).toBeInTheDocument();
  });

  it("surfaces an API failure", async () => {
    getValidationSummary.mockRejectedValue(new Error("backend unavailable"));
    render(<OperationsPanel />);
    expect(await screen.findByText(/backend unavailable/)).toBeInTheDocument();
  });

  it("queues a validation job and reports it", async () => {
    getValidationSummary.mockResolvedValue(summary);
    runValidation.mockResolvedValue({
      job: "validation-security",
      kind: "validation.security",
      status: "pending",
      note: "queued",
    });
    render(<OperationsPanel />);
    const button = await screen.findByRole("button", { name: /Security checks/ });
    button.click();
    expect(await screen.findByText(/validation-security queued/)).toBeInTheDocument();
    expect(runValidation).toHaveBeenCalledWith("security");
  });

  it("explains a forbidden action", async () => {
    getValidationSummary.mockResolvedValue(summary);
    runValidation.mockRejectedValue(new ApiError("forbidden", 403));
    render(<OperationsPanel />);
    const button = await screen.findByRole("button", { name: /Risk scenarios/ });
    button.click();
    expect(await screen.findByText(/cannot queue validation jobs/)).toBeInTheDocument();
  });
});
