import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { SecurityPanel } from "./SecurityPanel";

const status = vi.fn();
const enroll = vi.fn();
const confirm = vi.fn();
const rotate = vi.fn();
const disable = vi.fn();

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    api: (path: string, init?: RequestInit) => {
      if (path === "/auth/mfa/status") return status();
      if (path === "/auth/mfa/enroll") return enroll();
      if (path === "/auth/mfa/confirm") return confirm(JSON.parse(String(init?.body)));
      if (path === "/auth/mfa/recovery-codes") return rotate(JSON.parse(String(init?.body)));
      if (path === "/auth/mfa/disable") return disable(JSON.parse(String(init?.body)));
      return Promise.reject(new Error(`unexpected path ${path}`));
    },
  };
});

const passwordOnly = {
  enrolled: false,
  verified: false,
  verification_available: true,
  supported_methods: ["totp"],
  pending_enrolment: false,
  recovery_codes_remaining: 0,
  locked_until: null,
};

const enabled = {
  ...passwordOnly,
  enrolled: true,
  verified: true,
  recovery_codes_remaining: 10,
};

describe("SecurityPanel", () => {
  beforeEach(() => {
    status.mockReset();
    enroll.mockReset();
    confirm.mockReset();
    rotate.mockReset();
    disable.mockReset();
  });

  it("shows a loading line before the state arrives", () => {
    status.mockReturnValue(new Promise(() => {}));
    render(<SecurityPanel />);
    expect(screen.getByText(/Reading the security state/)).toBeInTheDocument();
  });

  it("offers enrolment when no factor is confirmed", async () => {
    status.mockResolvedValue(passwordOnly);
    render(<SecurityPanel />);
    expect(await screen.findByTestId("mfa-state")).toHaveTextContent("password only");
    expect(screen.getByRole("button", { name: /Enable two-factor/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Turn off/ })).not.toBeInTheDocument();
  });

  it("shows the secret and the setup URI once, and needs six digits to confirm", async () => {
    status.mockResolvedValue(passwordOnly);
    enroll.mockResolvedValue({
      secret: "ABCDEF234567",
      provisioning_uri: "otpauth://totp/MWASA%20AI:me?secret=ABCDEF234567",
      note: "shown once",
    });
    render(<SecurityPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Enable two-factor/ }));

    const secret = await screen.findByLabelText("TOTP secret");
    expect(secret).toHaveValue("ABCDEF234567");
    expect(screen.getByLabelText("Setup URI")).toHaveValue(
      "otpauth://totp/MWASA%20AI:me?secret=ABCDEF234567",
    );

    const confirmButton = screen.getByRole("button", { name: /Confirm and turn on/ });
    expect(confirmButton).toBeDisabled();
    fireEvent.change(await screen.findByLabelText(/Code from the app/), {
      target: { value: "123456" },
    });
    expect(confirmButton).toBeEnabled();
  });

  it("lists the recovery codes after confirmation and reloads the state", async () => {
    status.mockResolvedValueOnce(passwordOnly).mockResolvedValue(enabled);
    enroll.mockResolvedValue({ secret: "S", provisioning_uri: "otpauth://totp/x?secret=S", note: "" });
    confirm.mockResolvedValue({ recovery_codes: ["AAAAA-BBBBB", "CCCCC-DDDDD"], note: "" });
    render(<SecurityPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Enable two-factor/ }));
    fireEvent.change(await screen.findByLabelText(/Code from the app/), {
      target: { value: "123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm and turn on/ }));

    const list = await screen.findByTestId("recovery-codes");
    expect(list).toHaveTextContent("AAAAA-BBBBB");
    expect(confirm).toHaveBeenCalledWith({ code: "123456" });
    await waitFor(() => expect(screen.getByTestId("mfa-state")).toHaveTextContent("two-factor on"));
  });

  it("turns the factor off only with a password and a code", async () => {
    status.mockResolvedValue(enabled);
    disable.mockResolvedValue({ ...passwordOnly, verified: false });
    render(<SecurityPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /Turn off two-factor/ }));

    const confirmButton = screen.getByRole("button", { name: /Confirm turn off/ });
    expect(confirmButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "password1234" } });
    fireEvent.change(screen.getByLabelText("Code"), { target: { value: "123456" } });
    expect(confirmButton).toBeEnabled();
    fireEvent.click(confirmButton);

    expect(disable).toHaveBeenCalledWith({ password: "password1234", code: "123456" });
    expect(await screen.findByText(/Two-factor authentication is off/)).toBeInTheDocument();
  });

  it("reports a refusal without pretending the change happened", async () => {
    status.mockResolvedValue(enabled);
    rotate.mockRejectedValue(new ApiError("That code was already used. Wait for the next one.", 401));
    render(<SecurityPanel />);
    fireEvent.change(await screen.findByLabelText(/Regenerate recovery codes/), {
      target: { value: "123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Issue new recovery codes/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already used");
  });
});
