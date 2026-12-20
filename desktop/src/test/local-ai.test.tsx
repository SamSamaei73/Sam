import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { baseStatus, mockBridge, renderApp } from "./helpers";

async function openLocalAI(bridge = mockBridge()) {
  renderApp(bridge);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  const panel = (await screen.findByRole("heading", { name: "Local AI" })).closest("section");
  if (!panel) throw new Error("no Local AI panel");
  return { bridge, user, panel };
}

describe("Settings → AI Models → Local AI", () => {
  it("lists catalog models with size, RAM, languages, context and status", async () => {
    const { panel } = await openLocalAI();
    const table = within(panel).getByRole("table", { name: "On-device models" });
    expect(within(table).getByText("Qwen 3.5 4B")).toBeInTheDocument();
    expect(within(table).getByText("In use")).toBeInTheDocument();
    expect(within(table).getByText("English, Persian")).toBeInTheDocument();
    expect(within(table).getByText("Not installed")).toBeInTheDocument();
    expect(within(panel).getByText(/bound\s+to 127\.0\.0\.1/)).toBeInTheDocument();
  });

  it("installs, sets default and removes only catalog models", async () => {
    const { bridge, user, panel } = await openLocalAI();
    await user.click(within(panel).getByRole("button", { name: "Install Llama 3.1 8B" }));
    await waitFor(() => expect(bridge.localModel).toHaveBeenCalledWith("install", "llama3.1:8b"));
    await user.click(within(panel).getByRole("button", { name: "Set Qwen 3.5 4B as default" }));
    await waitFor(() => expect(bridge.localModel).toHaveBeenCalledWith("default", "qwen3.5:4b"));
    await user.click(within(panel).getByRole("button", { name: "Remove Qwen 3.5 4B" }));
    await waitFor(() => expect(bridge.localModel).toHaveBeenCalledWith("remove", "qwen3.5:4b"));
  });

  it("switches to Local private and tests with zero cloud calls", async () => {
    const { bridge, user, panel } = await openLocalAI();
    await user.click(within(panel).getByRole("radio", { name: /^Local private/ }));
    await waitFor(() => expect(bridge.setLocalMode).toHaveBeenCalledWith("local_private"));
    await user.click(within(panel).getByRole("button", { name: "Test local model" }));
    expect(await within(panel).findByText(/“LOCAL OK” from qwen3\.5:4b .* No cloud calls\./)).toBeInTheDocument();
  });

  it("Home shows ON DEVICE when Sam's AI runs only on this Mac", async () => {
    renderApp(mockBridge({ status: async () => ({ ...baseStatus, on_device: true }) }));
    expect(await screen.findByText("ON DEVICE")).toBeInTheDocument();
  });
});
