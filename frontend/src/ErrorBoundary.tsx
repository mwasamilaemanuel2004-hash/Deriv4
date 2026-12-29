import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { formatErrorLog, logError, subscribeErrorLog, type ErrorEntry } from "./errorLog";

interface Props {
  /** Shown in the recovery screen so the user knows which part failed. */
  area: string;
  children: ReactNode;
}

interface State {
  error: Error | null;
  log: ErrorEntry[];
  attempt: number;
}

/**
 * Last line of defence against a white screen: a render error anywhere below becomes a recoverable panel that
 * names the area, keeps the rest of the app alive where possible, and offers retry plus a support log.
 * Data-shape problems are caught earlier by the API validators; this only catches what still slips through.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, log: [], attempt: 0 };
  private unsubscribe?: () => void;

  componentDidMount(): void {
    this.unsubscribe = subscribeErrorLog((log) => this.setState({ log }));
  }

  componentWillUnmount(): void {
    this.unsubscribe?.();
  }

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    logError({
      kind: "render",
      source: `render:${this.props.area}`,
      message: error.message || error.name,
      problems: (info.componentStack ?? "").split("\n").slice(0, 4).map((line) => line.trim()).filter(Boolean),
    });
  }

  private retry = () => {
    this.setState((prev) => ({ error: null, attempt: prev.attempt + 1 }));
  };

  render(): ReactNode {
    const { error, log } = this.state;
    if (!error) return <div key={this.state.attempt}>{this.props.children}</div>;

    return (
      <section className="panel error-boundary" role="alert">
        <div className="panel-heading">
          <div>
            <div className="eyebrow">RECOVERABLE ERROR</div>
            <h2>{this.props.area} could not be displayed</h2>
            <p>
              Nothing was guessed or filled in. Trading controls stay disabled until this area renders with real
              data again.
            </p>
          </div>
          <span className="panel-icon"><AlertTriangle size={22} /></span>
        </div>
        <div className="notice error">{error.message || "Unexpected render error."}</div>
        <div className="pwa-tools">
          <button className="button primary" onClick={this.retry}>
            <RotateCcw size={16} /> Try again
          </button>
          <button className="button subtle" onClick={() => window.location.reload()}>
            Reload the app
          </button>
        </div>
        <details className="error-details">
          <summary>Diagnostics ({log.length} recorded)</summary>
          <pre>{formatErrorLog(log)}</pre>
        </details>
      </section>
    );
  }
}
