import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AdminPanel } from "./AdminPanel";

const users = vi.fn();
const roles = vi.fn();
const setRoles = vi.fn();
const resetMfa = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    api: (path: string, init?: RequestInit) => {
      if (path === "/admin/users" && !init?.method) return users();
      if (path === "/admin/roles") return roles();
      if (path.startsWith("/admin/users/") && path.endsWith("/roles")) {
        return setRoles(JSON.parse(String(init?.body)));
      }
      if (path.endsWith("/mfa/reset")) return resetMfa();
      return Promise.reject(new Error(`unexpected path ${path}`));
    },
  };
});

const people = [
  {
    id: 1,
    email: "admin@example.com",
    roles: ["admin", "trader"],
    permission_count: 23,
    mfa_verified: true,
    recovery_codes_remaining: 9,
  },
  {
    id: 2,
    email: "trader@example.com",
    roles: ["trader"],
    permission_count: 13,
    mfa_verified: false,
    recovery_codes_remaining: 0,
  },
];

const catalogue = [
  { name: "admin", description: "Built-in admin role", permissions: ["admin.users", "trade.read"] },
  { name: "trader", description: "Built-in trader role", permissions: ["trade.read", "trade.write"] },
];

describe("AdminPanel", () => {
  beforeEach(() => {
    users.mockReset();
    roles.mockReset();
    setRoles.mockReset();
    resetMfa.mockReset();
  });

  it("waits for both lists before rendering the table", () => {
    users.mockReturnValue(new Promise(() => {}));
    roles.mockResolvedValue(catalogue);
    render(<AdminPanel />);
    expect(screen.getByText(/Reading accounts/)).toBeInTheDocument();
  });

  it("shows each account with its roles and second-factor state", async () => {
    users.mockResolvedValue(people);
    roles.mockResolvedValue(catalogue);
    render(<AdminPanel />);

    expect(await screen.findByText("admin@example.com")).toBeInTheDocument();
    expect(screen.getByText("on, 9 codes left")).toBeInTheDocument();
    expect(screen.getByText("password only")).toBeInTheDocument();
    expect(screen.getByText(/2 accounts/)).toBeInTheDocument();
  });

  it("only offers a reset for an account that has a factor", async () => {
    users.mockResolvedValue(people);
    roles.mockResolvedValue(catalogue);
    render(<AdminPanel />);
    await screen.findByText("trader@example.com");

    const resets = screen.getAllByRole("button", { name: /Reset factor/ });
    expect(resets[0]).toBeEnabled();
    expect(resets[1]).toBeDisabled();
  });

  it("reassigns a role and reports the new assignment", async () => {
    users.mockResolvedValue(people);
    roles.mockResolvedValue(catalogue);
    setRoles.mockResolvedValue({ ...people[1], roles: ["viewer"], permission_count: 6 });
    render(<AdminPanel />);
    await screen.findByText("trader@example.com");

    fireEvent.change(screen.getByLabelText("Role for trader@example.com"), {
      target: { value: "trader" },
    });
    fireEvent.click(screen.getAllByRole("button", { name: "Apply" })[1]);

    await waitFor(() => expect(setRoles).toHaveBeenCalledWith({ roles: ["trader"] }));
    expect(await screen.findByText(/trader@example.com now holds viewer/)).toBeInTheDocument();
  });

  it("reports the outcome of a reset in the words the server used", async () => {
    users.mockResolvedValue(people);
    roles.mockResolvedValue(catalogue);
    resetMfa.mockResolvedValue({
      user_id: 1,
      mfa_removed: true,
      note: "The second factor was removed.",
    });
    render(<AdminPanel />);
    await screen.findByText("admin@example.com");
    fireEvent.click(screen.getAllByRole("button", { name: /Reset factor/ })[0]);
    expect(await screen.findByText(/The second factor was removed/)).toBeInTheDocument();
  });
});
