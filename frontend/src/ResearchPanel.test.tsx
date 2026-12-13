import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { ResearchPanel } from "./ResearchPanel";

const providers = [
  {
    provider: "deriv4.statevector",
    display_name: "Deriv4 statevector simulator",
    kind: "simulator" as const,
    vendor: "MWASA AI",
    library: "deriv4-statevector",
    requires_credentials: false,
    max_qubits: 14,
    state: "connected" as const,
    simulator: "verified" as const,
    hardware: "unknown" as const,
    notes: "Exact classical simulation.",
    supported_kinds: ["vqc", "qaoa"],
  },
  {
    provider: "ibm.quantum",
    display_name: "IBM Quantum hardware",
    kind: "hardware" as const,
    vendor: "IBM",
    library: "qiskit-ibm-runtime",
    requires_credentials: true,
    max_qubits: 156,
    state: "unavailable" as const,
    simulator: "unavailable" as const,
    hardware: "unknown" as const,
    notes: "No credentials configured.",
    supported_kinds: ["vqc"],
  },
];

const verification = {
  provider: "connected" as const,
  hardware: "unknown" as const,
  simulator: "verified" as const,
  qml_models: "tested" as const,
  optimization: "unverified" as const,
  research_results: "experimental" as const,
  evidence: {},
};

const center = {
  labs: [
    {
      division: "deriv",
      lab: "Deriv Pattern Lab",
      families: { volatility_indices: ["R_10", "R_100"], boom_crash: ["BOOM1000"] },
      data_available: false,
      note: "A run needs a price series.",
    },
    {
      division: "forex",
      lab: "Forex Research Lab",
      families: {},
      data_available: false,
      note: "No market-data adapter is implemented for this division in Phase 3.",
    },
  ],
  experiments: 2,
  runs: 3,
  validated_hypotheses: 1,
  open_hypotheses: 2,
  note: "Labs declare research scope.",
};

const benchmarks = [
  {
    id: 1,
    problem: "maxcut",
    size: 4,
    classical_objective: 4,
    quantum_objective: 4,
    classical_seconds: 0.00002,
    quantum_seconds: 0.02,
    winner: "tie" as const,
    quantum_matched_optimum: true,
    provider: "deriv4.statevector",
    is_hardware: false,
    created_at: "2026-01-01T00:00:00Z",
  },
];

const getQuantumProviders = vi.fn();
const getQuantumVerification = vi.fn();
const getResearchCenter = vi.fn();
const getQuantumBenchmarks = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getQuantumProviders: () => getQuantumProviders(),
    getQuantumVerification: () => getQuantumVerification(),
    getResearchCenter: () => getResearchCenter(),
    getQuantumBenchmarks: () => getQuantumBenchmarks(),
  };
});

function resolveAll() {
  getQuantumProviders.mockResolvedValue(providers);
  getQuantumVerification.mockResolvedValue(verification);
  getResearchCenter.mockResolvedValue(center);
  getQuantumBenchmarks.mockResolvedValue(benchmarks);
}

describe("ResearchPanel", () => {
  beforeEach(() => {
    getQuantumProviders.mockReset();
    getQuantumVerification.mockReset();
    getResearchCenter.mockReset();
    getQuantumBenchmarks.mockReset();
  });

  it("shows a loading state before data arrives", () => {
    getQuantumProviders.mockReturnValue(new Promise(() => {}));
    getQuantumVerification.mockReturnValue(new Promise(() => {}));
    getResearchCenter.mockReturnValue(new Promise(() => {}));
    getQuantumBenchmarks.mockReturnValue(new Promise(() => {}));

    render(<ResearchPanel />);

    expect(screen.getByText(/Loading quantum research status/)).toBeInTheDocument();
  });

  it("separates the simulator from hardware and never claims a hardware run", async () => {
    resolveAll();

    render(<ResearchPanel />);

    expect(await screen.findByText("Deriv4 statevector simulator")).toBeInTheDocument();
    expect(screen.getByText("IBM Quantum hardware")).toBeInTheDocument();
    expect(screen.getByText("Simulator verified")).toBeInTheDocument();
    expect(screen.getByText("Hardware unknown")).toBeInTheDocument();
    expect(screen.getByText("QML models tested")).toBeInTheDocument();
    expect(screen.getByText("Optimisation unverified")).toBeInTheDocument();
    expect(screen.getByText("Results experimental")).toBeInTheDocument();
    expect(screen.getByText("Statevector simulator")).toBeInTheDocument();
    expect(screen.queryByText("Quantum hardware")).not.toBeInTheDocument();
  });

  it("shows labs without data sources honestly", async () => {
    resolveAll();

    render(<ResearchPanel />);

    expect(await screen.findByText("Deriv Pattern Lab")).toBeInTheDocument();
    expect(screen.getByText("Forex Research Lab")).toBeInTheDocument();
    expect(screen.getAllByText("No data source").length).toBe(2);
    expect(screen.getByText("volatility_indices, boom_crash")).toBeInTheDocument();
    expect(
      screen.getByText("No market-data adapter is implemented for this division in Phase 3."),
    ).toBeInTheDocument();
  });

  it("renders recorded benchmark results", async () => {
    resolveAll();

    render(<ResearchPanel />);

    expect(await screen.findByText("maxcut")).toBeInTheDocument();
    expect(screen.getByText("tie")).toBeInTheDocument();
    expect(screen.getByText("3 recorded runs · 1 validated hypotheses · 2 open hypotheses")).toBeInTheDocument();
  });

  it("shows an empty state when no benchmark exists", async () => {
    resolveAll();
    getQuantumBenchmarks.mockResolvedValue([]);

    render(<ResearchPanel />);

    expect(await screen.findByText("No benchmarks recorded yet.")).toBeInTheDocument();
  });

  it("explains when the role cannot read quantum research", async () => {
    const forbidden = new ApiError("Forbidden.", 403);
    getQuantumProviders.mockRejectedValue(forbidden);
    getQuantumVerification.mockRejectedValue(forbidden);
    getResearchCenter.mockRejectedValue(forbidden);
    getQuantumBenchmarks.mockRejectedValue(forbidden);

    render(<ResearchPanel />);

    expect(await screen.findByText(/cannot read quantum research/)).toBeInTheDocument();
  });

  it("shows the backend error message instead of fake data", async () => {
    getQuantumProviders.mockRejectedValue(new Error("Quantum status unavailable."));
    getQuantumVerification.mockRejectedValue(new Error("Quantum status unavailable."));
    getResearchCenter.mockRejectedValue(new Error("Quantum status unavailable."));
    getQuantumBenchmarks.mockRejectedValue(new Error("Quantum status unavailable."));

    render(<ResearchPanel />);

    expect(await screen.findByText("Quantum status unavailable.")).toBeInTheDocument();
  });
});
