import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ErrorBoundary } from "../ErrorBoundary";
import { getErrorLog } from "../errorLog";

function Exploding({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) throw new Error("Cannot read properties of undefined (reading 'balance')");
  return <p>recovered content</p>;
}

describe("ErrorBoundary", () => {
  it("replaces a crashed subtree with a recoverable panel", () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.spyOn(console, "error").mockImplementation(() => undefined);

    render(
      <ErrorBoundary area="Trading workspace">
        <Exploding shouldThrow />
      </ErrorBoundary>,
    );

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/Trading workspace could not be displayed/)).toBeInTheDocument();
    expect(screen.getByText(/Nothing was guessed or filled in/)).toBeInTheDocument();
    expect(getErrorLog()[0].kind).toBe("render");
  });

  it("restores the children when the user retries after the cause is gone", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.spyOn(console, "error").mockImplementation(() => undefined);

    const { rerender } = render(
      <ErrorBoundary area="Trading workspace">
        <Exploding shouldThrow />
      </ErrorBoundary>,
    );
    rerender(
      <ErrorBoundary area="Trading workspace">
        <Exploding shouldThrow={false} />
      </ErrorBoundary>,
    );

    await userEvent.click(screen.getByRole("button", { name: /Try again/i }));

    expect(screen.getByText("recovered content")).toBeInTheDocument();
  });
});
