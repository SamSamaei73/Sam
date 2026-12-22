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
