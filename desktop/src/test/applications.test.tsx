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
    expect(within(list).getByText("NOT ALLOWED")).toBeInTheDocument();
    expect(within(list).getByText("CONFIRM REQUIRED")).toBeInTheDocument();
  });

  it("allows, requires confirmation, denies and tests through the bridge", async () => {
    const { bridge, user, panel } = await openApps();
    await user.click(within(panel).getByRole("button", { name: "Allow Finder" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledWith("com.apple.finder", "allowed"));
    await user.click(within(panel).getByRole("button", { name: "Deny Visual Studio Code" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledWith("com.microsoft.VSCode", "not_allowed"));
    await user.click(within(panel).getByRole("button", { name: "Test access to Visual Studio Code" }));
    expect(await within(panel).findByText("Opened Visual Studio Code.")).toBeInTheDocument();
  });

  it("explains missing macOS permissions with a System Settings button", async () => {
    const { bridge, user, panel } = await openApps();
    expect(within(panel).getByText("Permission required: Accessibility")).toBeInTheDocument();
    expect(within(panel).getByText(/Full Disk Access: not requested/)).toBeInTheDocument();
    await user.click(within(panel).getAllByRole("button", { name: "Open System Settings" })[0]!);
    await waitFor(() => expect(bridge.openOsSettings).toHaveBeenCalledWith("accessibility"));
  });

  it("Power User preset only sets app launch access for installed apps", async () => {
    const { bridge, user, panel } = await openApps();
    await user.click(within(panel).getByRole("button", { name: "Use Power User preset" }));
    await waitFor(() => expect(bridge.setAppAccess).toHaveBeenCalledTimes(2));
    expect(bridge.setAppAccess).toHaveBeenCalledWith("com.apple.finder", "allowed");
    expect(bridge.setAppAccess).toHaveBeenCalledWith("com.microsoft.VSCode", "allowed");
    expect(bridge.setAppAccess).not.toHaveBeenCalledWith("com.apple.mail", expect.anything());
  });

  it("marks the current choice and explains a rejected place", async () => {
    const bridge = mockBridge({ setPlace: vi.fn(async () => appsFixture) });
    const { user, panel } = await openApps(bridge);
    expect(within(panel).getByRole("button", { name: "Allow Visual Studio Code" })).toHaveAttribute("aria-pressed", "true");
    await user.type(within(panel).getByLabelText("Place name"), "Secrets");
    await user.type(within(panel).getByLabelText("Folder path"), "/etc");
    await user.click(within(panel).getByRole("button", { name: "Add place" }));
    expect(await within(panel).findByText(/That folder can't be used/)).toBeInTheDocument();
  });

  it("adds a named place", async () => {
    const { bridge, user, panel } = await openApps();
    await user.type(within(panel).getByLabelText("Place name"), "Notes");
    await user.type(within(panel).getByLabelText("Folder path"), "/Users/owner/Notes");
    await user.click(within(panel).getByRole("button", { name: "Add place" }));
    await waitFor(() => expect(bridge.setPlace).toHaveBeenCalledWith("Notes", "/Users/owner/Notes"));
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
  it("turns control on through the trusted bridge and shows live capabilities", async () => {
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
    const toggle = await screen.findByRole("checkbox", { name: /Let Sam control allowed apps/ });
    expect(screen.getByRole("checkbox", { name: /Power User mode/ })).toBeDisabled();
    expect(screen.getByText("Spotify play / pause / skip")).toBeInTheDocument();
    expect(screen.getByText("needs macOS permission")).toBeInTheDocument();
    await user.click(toggle);
    expect(bridge.setAppControl).toHaveBeenCalledWith({ control: true });
    expect(await screen.findByRole("checkbox", { name: /Power User mode/ })).toBeEnabled();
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
    expect(within(list).getByText("Accessibility")).toBeInTheDocument();
    expect(within(list).getByText("Screen Recording")).toBeInTheDocument();
    expect(within(list).getByText("Automation (Spotify)")).toBeInTheDocument();
    expect(within(list).getByText(/arrange windows/)).toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: "Open System Settings" })).toBeNull();
  });

  it("each app card offers Allow, Confirm each time, Deny and Test", async () => {
    const { panel } = await openApps();
    const list = within(panel).getByRole("list", { name: "Discovered applications" });
    const finder = within(list).getByText("Finder").closest("li") as HTMLElement;
    for (const label of ["Allow", "Confirm each time", "Deny", "Test"]) {
      expect(within(finder).getByText(label)).toBeInTheDocument();
    }
  });
});

