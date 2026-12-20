import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { languageFixture, mockBridge, renderApp } from "./helpers";

async function openLanguage(bridge = mockBridge()) {
  renderApp(bridge);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  const lock = await screen.findByLabelText("Conversation languages");
  return { bridge, user, lock };
}

describe("Settings → Language → language lock", () => {
  it("shows English and Persian on and every other language off", async () => {
    const { lock } = await openLanguage();
    expect(within(lock).getByLabelText("English (on)")).toBeChecked();
    expect(within(lock).getByLabelText("Persian (on)")).toBeChecked();
    expect(within(lock).getByLabelText("Turkish (off)")).not.toBeChecked();
    expect(within(lock).getByLabelText("Turkish (off)")).toBeDisabled();
    expect(within(lock).getByText(/never switches into another language on its own/)).toBeInTheDocument();
  });

  it("saves the default language and the temporary-language switch", async () => {
    const { bridge, user, lock } = await openLanguage();
    await user.selectOptions(within(lock).getByRole("combobox"), "fa");
    await waitFor(() => expect(bridge.setLanguageSettings).toHaveBeenCalledWith("fa", true));
    await user.click(within(lock).getByRole("checkbox", { name: /temporary extra language/i }));
    await waitFor(() => expect(bridge.setLanguageSettings).toHaveBeenLastCalledWith("fa", false));
  });

  it("makes a temporary language visible", async () => {
    const bridge = mockBridge({
      languageSettings: async () => ({
        ...languageFixture,
        temporary_language: "tr",
        temporary_language_name: "Turkish",
      }),
    });
    const { lock } = await openLanguage(bridge);
    expect(await within(lock).findByText(/Using Turkish for this conversation only/)).toBeInTheDocument();
  });
});
