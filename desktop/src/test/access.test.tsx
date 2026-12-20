import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { accessRows } from "../components/AccessOverview";
import type { GrantInfo } from "../bridge/types";
import { baseStatus, mockBridge, renderApp } from "./helpers";

const grant = (resource: string, action: string, requires_confirmation = false): GrantInfo => ({
  grant_id: `${resource}-${action}`, resource, action, scope: "default", status: "active",
  expires_at: null, requires_confirmation, origin: "bootstrap",
});

describe("Access overview", () => {
  it("derives honest states from Permission Engine grants and never claims file access", () => {
    const rows = accessRows(baseStatus, [grant("knowledge", "read"), grant("career", "update")], false);
    const state = Object.fromEntries(rows.map((r) => [r.key, r.state]));
    expect(state.knowledge).toBe("allowed");
    expect(state.folders).toBe("not_configured");
    expect(state.email).toBe("not_configured");
    expect(state.career).toBe("confirm_required");
  });

  it("shows everything reachable as denied in Guest Mode", () => {
    const rows = accessRows(baseStatus, [grant("knowledge", "read")], true);
    expect(rows.find((r) => r.key === "knowledge")?.state).toBe("denied");
  });

  it("is display only: the page offers no way to grant access", async () => {
    renderApp(mockBridge({ permissions: vi.fn(async () => ({ grants: [grant("knowledge", "read")] })) }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Permissions" }));
    expect(await screen.findByLabelText("Knowledge Library: Allowed")).toBeInTheDocument();
    expect(screen.getByLabelText("Selected folders: Not configured")).toBeInTheDocument();
    // Only the owner's Applications section (trusted per-app decisions) has
    // Allow buttons; the access overview and grants stay display/revoke only.
    const apps = (await screen.findByRole("heading", { name: "Applications" })).closest("section");
    const elsewhere = screen
      .queryAllByRole("button", { name: /grant|allow|enable/i })
      .filter((el) => !apps?.contains(el));
    expect(elsewhere).toEqual([]);
  });
});
