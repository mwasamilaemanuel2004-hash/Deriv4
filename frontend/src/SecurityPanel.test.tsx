import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { SecurityPanel } from "./SecurityPanel";

const status = vi.fn();
const enroll = vi.fn();
const confirm = vi.fn();
const rotate = vi.fn();
const disable = vi.fn();
const stepUp = vi.fn();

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
      if (path === "/auth/mfa/step-up") return stepUp(JSON.parse(String(init?.body)));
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
  step_up_required: false,
  step_up_expires_at: null,
};

const enabled = {
  ...passwordOnly,
  enrolled: true,
  verified: true,
  recovery_codes_remaining: 10,
};

const staleProof = {
  ...enabled,
  step_up_required: true,
  step_up_expires_at: "2026-01-01T11:00:00Z",
};

describe("SecurityPanel", () => {
  beforeEach(() => {
    status.mockReset();
    enroll.mockReset();
    confirm.mockReset();
    rotate.mockReset();
    disable.mockReset();
    stepUp.mockReset();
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

  it("says sensitive actions are blocked when the proof is stale", async () => {
    status.mockResolvedValue(staleProof);
    render(<SecurityPanel />);

    expect(await screen.findByTestId("step-up-state")).toHaveTextContent(/blocked/i);
    expect(screen.getByTestId("step-up-form")).toBeInTheDocument();
  });

  it("does not ask for a proof when the window is open", async () => {
    status.mockResolvedValue({ ...enabled, step_up_expires_at: "2026-01-01T12:05:00Z" });
    render(<SecurityPanel />);

    expect(await screen.findByTestId("step-up-state")).toHaveTextContent(/open until/i);
    expect(screen.queryByTestId("step-up-form")).not.toBeInTheDocument();
  });

  it("sends a code to unlock sensitive actions and reloads", async () => {
    status.mockResolvedValueOnce(staleProof).mockResolvedValue(enabled);
    stepUp.mockResolvedValue({
      verified_at: "2026-01-01T12:00:00Z",
      expires_at: "2026-01-01T12:05:00Z",
      method: "totp",
      note: "",
    });
    render(<SecurityPanel />);

    const input = await screen.findByLabelText(/Code to unlock sensitive actions/i);
    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: /Prove the factor again/i }));

    await waitFor(() => expect(stepUp).toHaveBeenCalledWith({ code: "123456" }));
    expect(await screen.findByText(/Sensitive actions are open until/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("step-up-form")).not.toBeInTheDocument());
  });
});
