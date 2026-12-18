import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const request = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    api: (path: string, init?: RequestInit) => request(path, init),
  };
});

vi.mock("./Dashboard", () => ({
  Dashboard: ({ user }: { user: { email: string } }) => <div>signed in as {user.email}</div>,
}));

describe("App sign-in with a second factor", () => {
  beforeEach(() => {
    request.mockReset();
    localStorage.clear();
  });

  async function submitCredentials() {
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "me@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "password1234" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Sign in/ }));
  }

  it("stops at the code step and stores no token", async () => {
    request.mockResolvedValue({
      access_token: null,
      user: null,
      mfa_required: true,
      challenge_token: "challenge-token-value",
      expires_in: 300,
    });
    render(<App />);
    await submitCredentials();

    expect(await screen.findByText("Enter your code")).toBeInTheDocument();
    expect(localStorage.getItem("deriv4_token")).toBeNull();
  });

  it("exchanges the code for a session", async () => {
    request
      .mockResolvedValueOnce({
        access_token: null,
        user: null,
        mfa_required: true,
        challenge_token: "challenge-token-value",
        expires_in: 300,
      })
      .mockResolvedValueOnce({
        access_token: "session-token",
        user: { id: 7, email: "me@example.com" },
        method: "totp",
      });
    render(<App />);
    await submitCredentials();
    await screen.findByText("Enter your code");

    fireEvent.change(screen.getByLabelText("Code"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: /Verify/ }));

    expect(await screen.findByText("signed in as me@example.com")).toBeInTheDocument();
    expect(localStorage.getItem("deriv4_token")).toBe("session-token");
    const [path, init] = request.mock.calls[1];
    expect(path).toBe("/auth/mfa/challenge");
    expect(JSON.parse(String(init.body))).toEqual({
      challenge_token: "challenge-token-value",
      code: "123456",
    });
  });

  it("shows the refusal and keeps the code form open", async () => {
    request
      .mockResolvedValueOnce({
        access_token: null,
        user: null,
        mfa_required: true,
        challenge_token: "challenge-token-value",
        expires_in: 300,
      })
      .mockRejectedValueOnce(new Error("That code is not valid."));
    render(<App />);
    await submitCredentials();
    await screen.findByText("Enter your code");

    fireEvent.change(screen.getByLabelText("Code"), { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: /Verify/ }));

    expect(await screen.findByText("That code is not valid.")).toBeInTheDocument();
    await waitFor(() => expect(localStorage.getItem("deriv4_token")).toBeNull());
    expect(screen.getByText("Enter your code")).toBeInTheDocument();
  });

  it("signs in directly when the account has no second factor", async () => {
    request.mockResolvedValue({
      access_token: "session-token",
      user: { id: 7, email: "me@example.com" },
      mfa_required: false,
    });
    render(<App />);
    await submitCredentials();

    expect(await screen.findByText("signed in as me@example.com")).toBeInTheDocument();
    expect(screen.queryByText("Enter your code")).not.toBeInTheDocument();
  });
});
