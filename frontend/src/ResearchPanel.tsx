import { useEffect, useState } from "react";
import { AlertTriangle, Atom } from "lucide-react";
import {
  ApiError,
  getQuantumBenchmarks,
  getQuantumProviders,
  getQuantumVerification,
  getResearchCenter,
  type QuantumBenchmark,
  type QuantumProvider,
  type QuantumVerification,
  type ResearchCenter,
} from "./api";

function statusClass(state: string) {
  if (state === "connected" || state === "verified" || state === "tested" || state === "benchmarked") {
    return "ok";
  }
  if (state === "validated") return "ok";
  if (state === "experimental" || state === "unverified" || state === "unknown") return "warn";
  if (state === "unavailable" || state === "disconnected") return "neutral";
  return "bad";
}

export function ResearchPanel() {
  const [providers, setProviders] = useState<QuantumProvider[]>([]);
  const [verification, setVerification] = useState<QuantumVerification | null>(null);
  const [center, setCenter] = useState<ResearchCenter | null>(null);
  const [benchmarks, setBenchmarks] = useState<QuantumBenchmark[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      getQuantumProviders(),
      getQuantumVerification(),
      getResearchCenter(),
      getQuantumBenchmarks(),
    ])
      .then(([nextProviders, nextVerification, nextCenter, nextBenchmarks]) => {
        if (!active) return;
        setProviders(nextProviders);
        setVerification(nextVerification);
        setCenter(nextCenter);
        setBenchmarks(nextBenchmarks);
        setError("");
      })
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
          setRestricted(true);
          return;
        }
        setError(reason instanceof Error ? reason.message : "Quantum research status could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <section className="panel system-panel" id="research">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">RESEARCH</div>
          <h2>Quantum research centre</h2>
          <p>
            Simulator and hardware are reported separately. Every result below was produced by the
            backend that recorded it, and a status only becomes tested, benchmarked or validated once
            the matching record exists.
          </p>
        </div>
        <div className="panel-icon"><Atom size={21} /></div>
      </div>

      {loading && <div className="system-state">Loading quantum research status…</div>}

      {!loading && restricted && (
        <div className="system-state">
          <AlertTriangle size={15} /> Your role cannot read quantum research. Ask an administrator for
          the quantum.read permission.
        </div>
      )}

      {!loading && !restricted && error && (
        <div className="system-state bad">
          <AlertTriangle size={15} /> {error}
        </div>
      )}

      {!loading && !restricted && !error && verification && (
        <>
          <div className="system-summary">
            <span className={`system-badge ${statusClass(verification.simulator)}`}>
              Simulator {verification.simulator}
            </span>
            <span className={`system-badge ${statusClass(verification.hardware)}`}>
              Hardware {verification.hardware}
            </span>
            <span className={`system-badge ${statusClass(verification.qml_models)}`}>
              QML models {verification.qml_models}
            </span>
            <span className={`system-badge ${statusClass(verification.optimization)}`}>
              Optimisation {verification.optimization}
            </span>
            <span className={`system-badge ${statusClass(verification.research_results)}`}>
              Results {verification.research_results}
            </span>
          </div>

          <h3 className="system-subtitle">Providers</h3>
          {providers.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Provider</th>
                    <th>Kind</th>
                    <th>Connection</th>
                    <th>Simulator</th>
                    <th>Hardware</th>
                    <th>Qubits</th>
                  </tr>
                </thead>
                <tbody>
                  {providers.map((provider) => (
                    <tr key={provider.provider}>
                      <td>
                        <strong>{provider.display_name}</strong>
                        <small>{provider.provider}</small>
                      </td>
                      <td>{provider.kind}</td>
                      <td>
                        <span className={`system-badge ${statusClass(provider.state)}`}>
                          {provider.state}
                        </span>
                      </td>
                      <td>{provider.simulator}</td>
                      <td>{provider.hardware}</td>
                      <td>{provider.max_qubits}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No quantum providers are registered.</div>
          )}

          <h3 className="system-subtitle">Research labs</h3>
          {center && center.labs.length > 0 ? (
            <div className="system-grid">
              {center.labs.map((lab) => {
                const families = Object.keys(lab.families);
                return (
                  <article className="system-card" key={lab.division}>
                    <div className="system-card-head">
                      <strong>{lab.lab}</strong>
                      <span className={`system-badge ${lab.data_available ? "ok" : "neutral"}`}>
                        {lab.data_available ? "Data available" : "No data source"}
                      </span>
                    </div>
                    <p>{families.length > 0 ? families.join(", ") : lab.note}</p>
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="system-state">No research labs are registered.</div>
          )}

          <h3 className="system-subtitle">Benchmarks</h3>
          {benchmarks.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Problem</th>
                    <th>Size</th>
                    <th>Quantum</th>
                    <th>Classical</th>
                    <th>Winner</th>
                    <th>Backend</th>
                  </tr>
                </thead>
                <tbody>
                  {benchmarks.map((benchmark) => (
                    <tr key={benchmark.id}>
                      <td><strong>{benchmark.problem}</strong></td>
                      <td>{benchmark.size}</td>
                      <td>
                        {benchmark.quantum_objective.toFixed(2)}
                        <small>{(benchmark.quantum_seconds * 1000).toFixed(1)} ms</small>
                      </td>
                      <td>
                        {benchmark.classical_objective.toFixed(2)}
                        <small>{(benchmark.classical_seconds * 1000).toFixed(2)} ms</small>
                      </td>
                      <td>{benchmark.winner}</td>
                      <td>{benchmark.is_hardware ? "Quantum hardware" : "Statevector simulator"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="system-state">No benchmarks recorded yet.</div>
          )}

          {center && (
            <div className="inline-help">
              {center.runs} recorded runs · {center.validated_hypotheses} validated hypotheses ·{" "}
              {center.open_hypotheses} open hypotheses
            </div>
          )}
        </>
      )}
    </section>
  );
}
