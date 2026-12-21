import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { imagesFixture, mockBridge, renderApp } from "./helpers";

async function openCreate(bridge = mockBridge()) {
  renderApp(bridge);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Create" }));
  await screen.findByRole("heading", { name: "Create → Image" });
  return { bridge, user };
}

describe("Create → Image (Local Creative Mode)", () => {
  it("shows ON DEVICE, the model, resolution and status", async () => {
    await openCreate();
    expect(screen.getByText("ON DEVICE")).toBeInTheDocument();
    const facts = screen.getByLabelText("Image model");
    expect(within(facts).getByText("Z-Image Turbo (4-bit, MLX)")).toBeInTheDocument();
    expect(within(facts).getByRole("combobox", { name: "Resolution" })).toHaveValue("1024x1024");
    expect(within(facts).getByText("Idle")).toBeInTheDocument();
  });

  it("generates with the chosen resolution, then can stop", async () => {
    const { bridge, user } = await openCreate();
    await user.type(screen.getByRole("textbox", { name: "Describe the image" }), "A simple blue robot");
    await user.selectOptions(screen.getByRole("combobox", { name: "Resolution" }), "768x768");
    await user.click(screen.getByRole("button", { name: "Generate" }));
    expect(bridge.generateImage).toHaveBeenCalledWith("A simple blue robot", "768x768");
    expect(await screen.findByText(/Creating…/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(bridge.imageAction).toHaveBeenCalledWith("cancel");
  });

  it("gallery actions: Save As, Regenerate, Delete local result", async () => {
    const { bridge, user } = await openCreate();
    const gallery = screen.getByRole("list", { name: "Generated images" });
    await waitFor(() => expect(within(gallery).getByRole("img")).toHaveAttribute("src", expect.stringMatching(/^data:image\/png/)));
    await user.click(within(gallery).getByRole("button", { name: "Save As: A simple blue robot" }));
    expect(bridge.imageAction).toHaveBeenCalledWith("save", "img-0123456789abcdef");
    await user.click(within(gallery).getByRole("button", { name: "Delete local result: A simple blue robot" }));
    expect(bridge.imageAction).toHaveBeenCalledWith("delete", "img-0123456789abcdef");
    await user.click(within(gallery).getByRole("button", { name: "Regenerate: A simple blue robot" }));
    expect(bridge.generateImage).toHaveBeenCalledWith("A simple blue robot", undefined, "img-0123456789abcdef");
  });

  it("Local Creative Mode is an explicit owner switch; prompt disabled while off", async () => {
    const bridge = mockBridge({ images: vi.fn(async () => ({ ...imagesFixture, creative_mode: false })) });
    const { user } = await openCreate(bridge);
    expect(screen.getByRole("textbox", { name: "Describe the image" })).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /Local Creative Mode/ }));
    expect(bridge.imageAction).toHaveBeenCalledWith("creative_on");
  });

  it("shows size, license and pinned source BEFORE install", async () => {
    const bridge = mockBridge({ images: vi.fn(async () => ({ ...imagesFixture, runtime: "not_installed" as const })) });
    const { user } = await openCreate(bridge);
    expect(screen.getByText(/download 5.91 GB/)).toBeInTheDocument();
    expect(screen.getByText(/License: Apache-2.0/)).toBeInTheDocument();
    expect(screen.getByText(/filipstrand\/Z-Image-Turbo-mflux-4bit@b3a8f31/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Install (5.91 GB)" }));
    expect(bridge.imageAction).toHaveBeenCalledWith("install");
  });
});

describe("Create → Image errors", () => {
  it("shows an error and a retry instead of loading forever", async () => {
    const images = vi.fn(async () => { throw new Error("unavailable"); });
    renderApp(mockBridge({ images }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Create couldn't load. Try again.");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(images).toHaveBeenCalledTimes(2);
  });
});
