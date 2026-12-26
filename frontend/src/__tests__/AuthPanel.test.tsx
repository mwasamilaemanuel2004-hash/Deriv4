import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthPanel } from "../App";

describe("AuthPanel", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("submits the login and hands the session to the app", async () => {
    const user = { id: 7, email: "desk@example.com" };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ access_token: "token", user }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    const onLogin = vi.fn();
    render(<AuthPanel onLogin={onLogin} />);

    await userEvent.type(screen.getByPlaceholderText("you@example.com"), "desk@example.com");
    await userEvent.type(screen.getByPlaceholderText("At least 10 characters"), "Sup3rSecret!pass");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/login");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      email: "desk@example.com",
      password: "Sup3rSecret!pass",
    });
    expect(onLogin).toHaveBeenCalledWith({ access_token: "token", user });
  });

  it("shows the server error without calling onLogin", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Incorrect email or password." }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    );
    const onLogin = vi.fn();
    render(<AuthPanel onLogin={onLogin} />);

    await userEvent.type(screen.getByPlaceholderText("you@example.com"), "desk@example.com");
    await userEvent.type(screen.getByPlaceholderText("At least 10 characters"), "Sup3rSecret!pass");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

    expect(await screen.findByText("Incorrect email or password.")).toBeInTheDocument();
    expect(onLogin).not.toHaveBeenCalled();
  });

  it("switches to the register form", async () => {
    render(<AuthPanel onLogin={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: /create an account/i }));

    expect(screen.getByRole("heading", { name: /create your account/i })).toBeInTheDocument();
  });
});
