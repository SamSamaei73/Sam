import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { lifeItem, mockBridge, personalMemoryFixture, renderApp } from "./helpers";

async function gotoMemory() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Memory" }));
  await screen.findByRole("heading", { name: "Memory & Personalization" });
  return user;
}

describe("Memory & Personalization", () => {
  it("shows the owner summary, settings and separation from Knowledge", async () => {
    renderApp(mockBridge());
    await gotoMemory();
    expect(screen.getByText(/Separate from Knowledge/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Owner context summary" })).toBeInTheDocument();
    expect(screen.getByText("I prefer concise implementation reports.")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Personal Reflection Memory/ })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Temporary conversation/ })).not.toBeChecked();
    for (const tab of ["Overview", "Preferences", "Personal context", "Life events", "Projects", "Goals", "Decisions", "Relationships", "Routines", "Archived / superseded"]) {
      expect(screen.getByRole("tab", { name: new RegExp(`^${tab}`) })).toBeInTheDocument();
    }
  });

  it("shows an empty state when nothing is remembered", async () => {
    renderApp(mockBridge({ personalMemory: vi.fn(async () => personalMemoryFixture([])) }));
    await gotoMemory();
    expect(await screen.findByText("Nothing remembered yet")).toBeInTheDocument();
  });

  it("lets the owner correct, pin, explain and delete a memory", async () => {
    const personalMemoryAction = vi.fn(async (request: { action: string }) =>
      request.action === "why"
        ? { status: "ok", evidence: [{ observed_at: "2026-12-21T10:00:00Z", source: "owner_explicit", excerpt: "Remember that I prefer concise reports" }], links: [], report: {} }
        : { status: "ok", evidence: [], links: [], report: {} },
    );
    const bridge = mockBridge({ personalMemoryAction });
    renderApp(bridge);
    const user = await gotoMemory();
    await user.click(screen.getByRole("tab", { name: /^Preferences/ }));
    const card = await screen.findByRole("article", { name: /Memory: I prefer concise/ });
    await user.click(within(card).getByRole("button", { name: /^Why:/ }));
    expect(await within(card).findByText(/Remember that I prefer concise reports/)).toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: /^Edit:/ }));
    const box = within(card).getByRole("textbox", { name: "Correct this memory" });
    await user.clear(box);
    await user.type(box, "I prefer very short reports.");
    await user.click(within(card).getByRole("button", { name: "Save correction" }));
    await waitFor(() =>
      expect(personalMemoryAction).toHaveBeenCalledWith({ action: "edit", memoryId: "mem-00000000000000a1", content: "I prefer very short reports." }),
    );
    await user.click(within(card).getByRole("button", { name: /^Pin:/ }));
    expect(personalMemoryAction).toHaveBeenCalledWith({ action: "pin", memoryId: "mem-00000000000000a1" });
    await user.click(within(card).getByRole("button", { name: /^Delete:/ }));
    expect(personalMemoryAction).not.toHaveBeenCalledWith(expect.objectContaining({ action: "delete" }));
    await user.click(within(card).getByRole("button", { name: /^Confirm delete:/ }));
    expect(personalMemoryAction).toHaveBeenCalledWith({ action: "delete", memoryId: "mem-00000000000000a1" });
  });

  it("changes trusted memory settings only through the owner's toggles", async () => {
    const bridge = mockBridge();
    renderApp(bridge);
    const user = await gotoMemory();
    await user.click(screen.getByRole("checkbox", { name: /Personal Reflection Memory/ }));
    expect(bridge.personalMemoryAction).toHaveBeenCalledWith({ action: "setting", key: "memory.personal_reflection", value: "on" });
    await user.click(screen.getByRole("checkbox", { name: /Temporary conversation/ }));
    expect(bridge.personalMemoryAction).toHaveBeenCalledWith({ action: "setting", key: "memory.temporary", value: "on" });
  });

  it("labels inferences and keeps superseded memories apart", async () => {
    const items = [
      lifeItem({ memory_id: "mem-00000000000000b1", kind: "observed_pattern", kind_label: "Pattern Sam noticed", content: "Prefers concise responses.", status: "candidate", evidence_count: 2 }),
      lifeItem({ memory_id: "mem-00000000000000b2", content: "I prefer the Samantha voice.", temporal: "superseded" }),
    ];
    renderApp(mockBridge({ personalMemory: vi.fn(async () => personalMemoryFixture(items)) }));
    const user = await gotoMemory();
    await user.click(screen.getByRole("tab", { name: /^Preferences/ }));
    const pattern = await screen.findByRole("article", { name: /Prefers concise/ });
    expect(within(pattern).getByText("Pattern Sam noticed")).toBeInTheDocument();
    expect(within(pattern).getByText("Still learning (2 of 3)")).toBeInTheDocument();
    expect(screen.queryByText("I prefer the Samantha voice.")).toBeNull();
    await user.click(screen.getByRole("tab", { name: /^Archived/ }));
    const old = await screen.findByRole("article", { name: /Samantha/ });
    expect(within(old).getByRole("button", { name: /^Restore:/ })).toBeInTheDocument();
  });

  it("renders memory content as inert text", async () => {
    const items = [lifeItem({ content: "<img src=x onerror=alert(1)>likes tea" })];
    renderApp(mockBridge({ personalMemory: vi.fn(async () => personalMemoryFixture(items)) }));
    const user = await gotoMemory();
    await user.click(screen.getByRole("tab", { name: /^Preferences/ }));
    expect((await screen.findAllByText(/<img src=x onerror=alert\(1\)>likes tea/)).length).toBeGreaterThan(0);
    expect(document.querySelector("img[src='x']")).toBeNull();
  });

  it("shows load errors instead of loading forever", async () => {
    renderApp(mockBridge({ personalMemory: vi.fn(async () => Promise.reject(new Error("unavailable"))) }));
    await gotoMemory();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});

describe("Sam's capabilities and self-improvement", () => {
  it("shows the catalog, proposals and lessons in Settings, apart from Memory", async () => {
    renderApp(mockBridge());
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    const catalog = await screen.findByRole("list", { name: "Capability catalog" });
    expect(within(catalog).getByText("Web research")).toBeInTheDocument();
    expect(within(catalog).getByText("Not yet")).toBeInTheDocument();
    expect(screen.getByText("Improve your Persian voice")).toBeInTheDocument();
    expect(screen.getByText(/A desktop view stayed on/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open Memory & Personalization" }));
    expect(await screen.findByRole("heading", { name: "Memory & Personalization" })).toBeInTheDocument();
  });
});
