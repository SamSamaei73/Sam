import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { appsFixture, mockBridge, ok, renderApp } from "./helpers";

async function openApps(bridge = mockBridge()) {
  renderApp(bridge);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /Permissions/ }));
  const panel = (await screen.findByRole("heading", { name: "Applications" })).closest("section");
  if (!panel) throw new Error("no Applications panel");
  return { bridge, user, panel };
}

describe("Access & Permissions → Applications", () => {
  it("lists apps with their bundle id and state", async () => {
    const { panel } = await openApps();
    const list = within(panel).getByRole("list", { name: "Discovered applications" });
    expect(within(list).getByText("Visual Studio Code")).toBeInTheDocument();
    expect(within(list).getByText("com.microsoft.VSCode")).toBeInTheDocument();
    expect(within(list).getByText("ALLOWED")).toBeInTheDocument();
    expect(within(list).getByText("BLOCKED")).toBeInTheDocument();
    expect(within(list).getByText("ASK EVERY TIME")).toBeInTheDocument();
    expect(within(list).getByText(/Sam can: open it\. It asks you first each time\./)).toBeInTheDocument();
    expect(within(list).getByText("Sam can't use this app.")).toBeInTheDocument();
  });

  it("allows, asks every time, blocks and tests through the bridge", async () => {
    const bridge = mockBridge({
      testAccess: vi.fn(async (target: string) =>
        target === "com.apple.finder"
          ? { status: "blocked" as const, message: "Finder is blocked. Allow it first." }
          : { status: "working" as const, message: "Working." }),
    });
    const { user, panel } = await openApps(bridge);
    await user.click(within(panel).getByRole("button", { name: "Allow: Finder" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledWith("com.apple.finder", "allowed"));
    await user.click(within(panel).getByRole("button", { name: "Block: Visual Studio Code" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledWith("com.microsoft.VSCode", "not_allowed"));
    await user.click(within(panel).getByRole("button", { name: "Ask Every Time: Visual Studio Code" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledWith("com.microsoft.VSCode", "confirm_required"));
    await user.click(within(panel).getByRole("button", { name: "Test Visual Studio Code" }));
    expect(await within(panel).findByText("Working.")).toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Test Finder" }));
    expect(await within(panel).findByText("Finder is blocked. Allow it first.")).toBeInTheDocument();
    expect(bridge.launchApp).not.toHaveBeenCalled(); // Test never opens or clicks anything
  });

  it("explains missing macOS permissions with a System Settings button", async () => {
    const { bridge, user, panel } = await openApps();
    const os = within(panel).getByRole("list", { name: "macOS permissions" });
    expect(within(os).getAllByText("MACOS PERMISSION NEEDED")).toHaveLength(2);
    expect(within(os).getByText(/Required so Sam can click, type and control apps you allow/)).toBeInTheDocument();
    expect(within(os).getAllByRole("button", { name: "Retry" })).toHaveLength(3);
    expect(within(panel).getByText(/Full Disk Access: not requested/)).toBeInTheDocument();
    await user.click(within(panel).getAllByRole("button", { name: "Open System Settings" })[0]!);
    await waitFor(() => expect(bridge.openOsSettings).toHaveBeenCalledWith("accessibility"));
  });

  it("Allow everyday apps only sets app open access for installed apps", async () => {
    const { bridge, user, panel } = await openApps();
    await user.click(within(panel).getByRole("button", { name: "Allow everyday apps" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledTimes(2));
    expect(bridge.setAppAccess).toHaveBeenCalledWith("com.apple.finder", "allowed");
    expect(bridge.setAppAccess).toHaveBeenCalledWith("com.microsoft.VSCode", "allowed");
    expect(bridge.setAppAccess).not.toHaveBeenCalledWith("com.apple.mail", expect.anything());
  });

  it("hides the choice that is already current and explains a rejected folder", async () => {
    const bridge = mockBridge({ setPlace: vi.fn(async () => appsFixture) });
    const { user, panel } = await openApps(bridge);
    expect(within(panel).queryByRole("button", { name: "Allow: Visual Studio Code" })).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Block: Finder" })).toBeNull();
    await user.type(within(panel).getByLabelText("Folder name"), "Secrets");
    await user.type(within(panel).getByLabelText("Folder path"), "/etc");
    await user.click(within(panel).getByRole("button", { name: "Add Folder" }));
    expect(await within(panel).findByText(/That folder can't be used/)).toBeInTheDocument();
  });

  it("adds a folder, removes one, and revokes all", async () => {
    const { bridge, user, panel } = await openApps();
    await user.type(within(panel).getByLabelText("Folder name"), "Notes");
    await user.type(within(panel).getByLabelText("Folder path"), "/Users/owner/Notes");
    await user.click(within(panel).getByRole("button", { name: "Add Folder" }));
    await waitFor(() => expect(bridge.setPlace).toHaveBeenCalledWith("Notes", "/Users/owner/Notes"));
    await user.click(within(panel).getByRole("button", { name: "Remove folder Downloads" }));
    await waitFor(() => expect(bridge.setPlace).toHaveBeenCalledWith("Downloads", null));
    await user.click(within(panel).getByRole("button", { name: "Revoke All" }));
    await waitFor(() => expect(bridge.setPlace).toHaveBeenCalledWith("Sam project", null));
  });
});

describe("chat → app that requires confirmation", () => {
  it("asks with the standard dialog, then retries only the pending action", async () => {
    const challenge = {
      confirmation_id: "conf-app",
      action: "execute",
      resource: "application",
      scope: "applications/com.apple.Terminal",
      risk: "low" as const,
      target: "Terminal",
      reason: "Open Terminal",
      expires_at: "2026-12-20T12:05:00Z",
    };
    const bridge = mockBridge({
      chat: vi.fn(async () => ({
        ...ok,
        reply: "Opening Terminal needs your confirmation.",
        language: "en" as const,
        direction: "ltr" as const,
        challenge,
      })),
      decideConfirmation: vi.fn(async (id: string) => ({ status: "approved" as const, confirmation_id: id })),
      launchApp: vi.fn(async () => ({
        ...ok,
        app_name: "Terminal",
        confirmation_id: null,
      })),
    });
    renderApp(bridge);
    const user = userEvent.setup();
    await screen.findByLabelText("Connection: Connected");
    await user.click(screen.getByRole("button", { name: "Type to Sam" }));
    await user.type(screen.getByLabelText("Message Sam"), "open Terminal");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(bridge.launchApp).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(bridge.decideConfirmation).toHaveBeenCalledWith("conf-app", true, undefined));
    await waitFor(() => expect(bridge.launchApp).toHaveBeenCalledWith(null, "conf-app"));
  });
});

describe("Activity shows what Sam did; details stay one click away", () => {
  it("hides implementation records until Show details", async () => {
    const items = [
      { timestamp: "2026-12-20T19:54:00Z", kind: "apps", label: "Opened Downloads in Finder", outcome: "completed", risk: null },
      { timestamp: "2026-12-20T19:54:01Z", kind: "permission", label: "Permission checked: Speech generation", outcome: "allowed", risk: "medium" },
      { timestamp: "2026-12-20T19:54:02Z", kind: "voice", label: "Language detected", outcome: "ok", risk: null },
    ];
    renderApp(mockBridge({ activity: vi.fn(async () => ({ scope: "current_session" as const, items })) }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Activity" }));
    expect(await screen.findByText("Opened Downloads in Finder")).toBeInTheDocument();
    expect(screen.queryByText("Permission checked: Speech generation")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show details (2)" }));
    expect(screen.getByText("Permission checked: Speech generation")).toBeInTheDocument();
    expect(screen.getByText("Language detected")).toBeInTheDocument();
  });
});

describe("In-app control (CDI)", () => {
  it("presets switch control level through the trusted bridge and show live capabilities", async () => {
    const status = {
      ...appsFixture,
      control: false,
      power_user: false,
      capabilities: [
        { name: "spotify.playback", available: true, reason: null },
        { name: "keyboard.type", available: false, reason: "os_permission" },
      ],
    };
    const bridge = mockBridge({
      apps: vi.fn(async () => status),
      setAppControl: vi.fn(async () => ({ ...status, control: true })),
    });
    renderApp(bridge);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Permissions" }));
    const levels = await screen.findByRole("radiogroup", { name: "Control level" });
    expect(within(levels).getByRole("radio", { name: /Private/ })).toHaveAttribute("aria-checked", "true");
    expect(within(levels).getByRole("radio", { name: /Power User/ })).toHaveTextContent(/passwords still need you/);
    expect(screen.getByText("Spotify play / pause / skip")).toBeInTheDocument();
    expect(screen.getByText("macOS permission needed")).toBeInTheDocument();
    await user.click(within(levels).getByRole("radio", { name: /Balanced/ }));
    expect(bridge.setAppControl).toHaveBeenCalledWith({ control: true, powerUser: false });
    await user.click(within(levels).getByRole("radio", { name: /Power User/ }));
    expect(bridge.setAppControl).toHaveBeenLastCalledWith({ control: true, powerUser: true });
  });

  it("macOS permissions show ALLOWED once granted, with why each is needed", async () => {
    const bridge = mockBridge({
      apps: vi.fn(async () => ({
        ...appsFixture,
        os_permissions: {
          accessibility: "granted",
          screen_recording: "granted",
          automation: "asked_on_first_use",
          "automation:com.spotify.client": "granted",
          full_disk_access: "not_requested",
        },
      })),
    });
    const { panel } = await openApps(bridge);
    const list = within(panel).getByRole("list", { name: "macOS permissions" });
    expect(within(list).getAllByText("ALLOWED")).toHaveLength(3);
    expect(within(list).getByText("System & App Protection Override")).toBeInTheDocument();
    expect(within(list).getByText("Screen Recording")).toBeInTheDocument();
    expect(within(list).getByText("Automation (Spotify)")).toBeInTheDocument();
    expect(within(list).getByText(/click, type and control apps you allow/)).toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: "Open System Settings" })).toBeNull();
    expect(within(list).getByRole("button", { name: "Test System & App Protection Override" })).toBeInTheDocument();
  });

  it("each app card offers only the possible choices plus Test", async () => {
    const { panel } = await openApps();
    const list = within(panel).getByRole("list", { name: "Discovered applications" });
    const finder = within(list).getByText("Finder").closest("li") as HTMLElement;
    for (const label of ["Allow", "Ask Every Time", "Test"]) {
      expect(within(finder).getByText(label)).toBeInTheDocument();
    }
    expect(within(finder).queryByText("Block")).toBeNull(); // already BLOCKED
  });

  it("Spotify's card says what Sam can do there", async () => {
    const bridge = mockBridge({
      apps: vi.fn(async () => ({
        ...appsFixture,
        control: true,
        preset: "balanced" as const,
        apps: [{ bundle_id: "com.spotify.client", name: "Spotify", state: "allowed" as const }],
      })),
    });
    const { panel } = await openApps(bridge);
    expect(
      within(panel).getByText("Sam can: open it · control playback · search and play music · interact with its window."),
    ).toBeInTheDocument();
  });
});

