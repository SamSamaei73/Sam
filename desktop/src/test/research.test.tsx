import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { WebSources } from "../components/MessageBubble";
import { appsFixture, mockBridge, renderApp } from "./helpers";

describe("Live web research", () => {
  it("shows web sources as plain text with the link, never as markup", () => {
    render(
      <WebSources
        sources={[
          { n: 1, title: "Python 3.15.3", url: "https://www.python.org/downloads/", site: "python.org", published: "2026-12-08T10:00:00Z" },
          { n: 2, title: "<img src=x onerror=alert(1)>", url: "javascript:alert(1)", site: "evil.example" },
        ]}
      />,
    );
    const list = screen.getByRole("list", { name: "Web sources" });
    expect(within(list).getByText("Python 3.15.3")).toBeInTheDocument();
    expect(within(list).getByText(/python\.org · 2026-12-08/)).toBeInTheDocument();
    expect(within(list).getByText("https://www.python.org/downloads/")).toBeInTheDocument();
    expect(within(list).getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(list.querySelector("a, img")).toBeNull();
  });

  it("the owner can block, allow and test web research", async () => {
    const bridge = mockBridge({
      apps: vi.fn(async () => ({ ...appsFixture, web_research: "allowed" as const })),
      setAppControl: vi.fn(async () => ({ ...appsFixture, web_research: "blocked" as const })),
      testAccess: vi.fn(async () => ({ status: "working" as const, message: "Working. 10 results." })),
    });
    renderApp(bridge);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Permissions/ }));
    const panel = (await screen.findByRole("heading", { name: "Applications" })).closest("section")!;
    const toggle = within(panel).getByRole("switch", { name: /Web research/ });
    expect(toggle).toBeChecked();
    await user.click(within(panel).getByRole("button", { name: "Test Web research" }));
    expect(await within(panel).findByText("Working. 10 results.")).toBeInTheDocument();
    expect(bridge.testAccess).toHaveBeenCalledWith("web");
    await user.click(toggle);
    await waitFor(() => expect(bridge.setAppControl).toHaveBeenCalledWith({ webResearch: false }));
    expect(await within(panel).findByText("BLOCKED", { selector: ".apps-switch .os-state" })).toBeInTheDocument();
  });

  it("the global control switch turns app control off with Power User", async () => {
    const bridge = mockBridge({ apps: vi.fn(async () => ({ ...appsFixture, control: true, preset: "balanced" as const })) });
    renderApp(bridge);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Permissions/ }));
    const panel = (await screen.findByRole("heading", { name: "Applications" })).closest("section")!;
    const toggle = within(panel).getByRole("switch", { name: /Allow Sam to control approved applications/ });
    expect(toggle).toBeChecked();
    await user.click(toggle);
    await waitFor(() => expect(bridge.setAppControl).toHaveBeenCalledWith({ control: false, powerUser: false }));
  });
});

describe("Sam's own improvement steps", () => {
  it("asks for each approved step in turn", async () => {
    const step = (id: string, reason: string) => ({
      confirmation_id: id, action: "execute", resource: "code", scope: `sam:${id}`,
      risk: "high" as const, target: null, reason, expires_at: "2026-12-22T12:05:00Z",
    });
    const launchApp = vi.fn()
      .mockResolvedValueOnce({ status: "confirmation_required" as const, reason_code: null, reference_id: null,
        app_name: "Sam", confirmation_id: "typecheck", message: "Approve to run the typecheck.", challenge: step("typecheck", "Self-improvement: typecheck") })
      .mockResolvedValueOnce({ status: "ok" as const, reason_code: null, reference_id: null, challenge: null,
        app_name: "Sam", confirmation_id: null, message: "Running the full test suite now (a few minutes)." });
    const bridge = mockBridge({
      chat: vi.fn(async () => ({
        status: "ok" as const, reason_code: null, message: null, reference_id: "r1",
        reply: "Edited src/sam/x.py: clearer text. Approve to run lint.",
        language: "en" as const, direction: "ltr" as const, challenge: step("lint", "Self-improvement: lint"),
      })),
      decideConfirmation: vi.fn(async (id: string) => ({ status: "approved" as const, confirmation_id: id })),
      launchApp,
    });
    renderApp(bridge);
    const user = userEvent.setup();
    await screen.findByLabelText("Connection: Connected");
    await user.click(screen.getByRole("button", { name: "Type to Sam" }));
    await user.type(screen.getByLabelText("Message Sam"), "Sam, improve one status message");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(launchApp).toHaveBeenCalledWith(null, "lint"));
    await waitFor(() => expect(screen.getByRole("alertdialog")).toHaveTextContent(/typecheck/i));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(bridge.decideConfirmation).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(launchApp).toHaveBeenCalledWith(null, "typecheck"));
    expect(launchApp).toHaveBeenCalledTimes(2); // the chain ends when no step is pending
    expect(bridge.decideConfirmation).toHaveBeenCalledWith("typecheck", true, undefined);
  });
});
