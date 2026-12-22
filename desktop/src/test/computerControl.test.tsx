import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ComputerControlStatus } from "../bridge/types";
import { ComputerControl } from "../components/ComputerControl";

const base: ComputerControlStatus = {
  state: "not_requested",
  message: "Sam needs to request computer-control access first.",
  os_version: "27.3",
  targeted_api: true,
  full_override: false,
  targets: [{ bundle_id: "com.apple.TextEdit", name: "TextEdit", state: "not_allowed" }],
  requested_at: null,
  probe: null,
  sam_control_on: true,
  identity: { app_path: "/Applications/Sam.app", bundle_id: "app.sam.desktop", signing: "adhoc", stable_signing: false, hardened_runtime: false },
};
const { computerControl, sam } = vi.hoisted(() => {
  const computerControl = vi.fn();
  return { computerControl, sam: { bridge: { computerControl } } };
});
vi.mock("../state", () => ({ useSam: () => sam }));

describe("ComputerControl", () => {
  it("asks Sam to request access, never says to add Sam manually", async () => {
    computerControl.mockReset().mockImplementation(async (change: { action: string }) =>
      change.action === "request"
        ? { ...base, state: "requested", message: "Sam has asked macOS.", probe: "not_allowed" }
        : base,
    );
    render(<ComputerControl />);
    expect(await screen.findByText("NOT REQUESTED")).toBeTruthy();
    expect(screen.getByText(/request computer-control access first/)).toBeTruthy();
    expect(screen.queryByText(/add Sam manually/i)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Request Access" }));
    await waitFor(() => expect(screen.getByText("REQUESTED")).toBeTruthy());
    expect(computerControl).toHaveBeenLastCalledWith({ action: "request" });
  });

  it("full override needs an explicit acknowledgement", async () => {
    computerControl.mockReset().mockResolvedValue(base);
    render(<ComputerControl />);
    const button = await screen.findByRole("button", { name: "Request full override" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(/I understand the risk/));
    fireEvent.click(button);
    await waitFor(() =>
      expect(computerControl).toHaveBeenLastCalledWith({ action: "request", everything: true, acknowledged: true }),
    );
  });
});
