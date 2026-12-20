import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockBridge, renderApp, voiceLabFixture } from "./helpers";

async function openLab() {
  const bridge = mockBridge();
  renderApp(bridge);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await screen.findByRole("heading", { name: "Voice Lab" });
  return { bridge, user };
}

describe("Voice Lab", () => {
  it("lists English and Persian voices with where they run, cost and state", async () => {
    await openLab();
    const persian = screen.getByRole("group", { name: "Persian (فارسی) voices" });
    expect(within(persian).getByText("Mana")).toBeInTheDocument();
    expect(within(persian).getAllByText("Local · free").length).toBeGreaterThan(0);
    expect(within(persian).getByText("Cloud · free tier")).toBeInTheDocument();
    expect(within(persian).getByText("Not set up")).toBeInTheDocument();
    const english = screen.getByRole("group", { name: "English voices" });
    expect(within(english).getByText("Cloud · usage-based")).toBeInTheDocument();
    expect(screen.getByText(/never switches to a paid voice by itself/)).toBeInTheDocument();
    expect(screen.getByText(/Powered by tiny-ava/)).toBeInTheDocument();
  });

  it("previews the fixed phrase in one exact voice", async () => {
    const { bridge, user } = await openLab();
    await user.click(screen.getByRole("button", { name: "Preview Mana (Persian (فارسی))" }));
    await waitFor(() => expect(bridge.previewLabVoice).toHaveBeenCalledWith("fa", "tiny-ava-mana"));
    await waitFor(() => expect(bridge.playSamSpeech).toHaveBeenCalledWith("lab-ticket"));
    // Voices that are not ready offer no preview button at all.
    expect(screen.queryByRole("button", { name: /Preview Dilara/ })).toBeNull();
  });

  it("chooses a voice per language through the trusted bridge only", async () => {
    const { bridge, user } = await openLab();
    const persian = screen.getByRole("group", { name: "Persian (فارسی) voices" });
    const dilara = within(persian).getAllByRole("radio")[1];
    if (!dilara) throw new Error("Dilara radio missing");
    await user.click(dilara);
    await waitFor(() => expect(bridge.chooseLabVoice).toHaveBeenCalledWith("fa", "azure-dilara"));
  });

  it("offers an install button for the on-device voice when missing", async () => {
    const lab = {
      ...voiceLabFixture,
      options: voiceLabFixture.options.map((o) => (o.voice_id === "tiny-ava-mana" ? { ...o, state: "not_installed" as const } : o)),
    };
    const bridge = mockBridge({ voiceLab: async () => lab, installLabVoice: async () => ({
      ...lab,
      install_state: "installing" as const,
      options: lab.options.map((o) => (o.voice_id === "tiny-ava-mana" ? { ...o, state: "installing" as const } : o)),
    }) });
    renderApp(bridge);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(await screen.findByRole("button", { name: /Install \(≈ 48 MB, on this Mac\)/ }));
    expect(await screen.findByText("Installing…")).toBeInTheDocument();
  });
});
