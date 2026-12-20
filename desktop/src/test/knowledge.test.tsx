import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { emptyLibrary, mockBridge, ok, renderApp } from "./helpers";

async function goto(name: string) {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name }));
  return user;
}

const readyItem = {
  item_id: "r1",
  resource_id: "r1",
  job_id: null,
  title: "Field Manual.pdf",
  file_type: "pdf",
  size_bytes: 184_320,
  added_at: "2026-12-19T10:00:00Z",
  state: "ready" as const,
  progress: null,
  page_count: 12,
  image_only_pages: 0,
  passages: 31,
  reason_code: null,
  replaces: null,
};

describe("Knowledge Library", () => {
  it("shows an empty state, local processing and separation from Memory", async () => {
    renderApp(mockBridge());
    await goto("Knowledge");
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
    expect(screen.getByText(/Separate from Memory/)).toBeInTheDocument();
    expect(screen.getByText(/Local and free/)).toBeInTheDocument();
  });

  it("lists title, type, size, pages and state", async () => {
    renderApp(mockBridge({ libraryList: vi.fn(async () => ({ ...emptyLibrary, items: [readyItem] })) }));
    await goto("Knowledge");
    const card = await screen.findByRole("article", { name: "Document Field Manual.pdf" });
    expect(card).toHaveTextContent("PDF");
    expect(card).toHaveTextContent("12 pages");
    expect(card).toHaveTextContent("Ready");
  });

  it("is honest about scanned PDFs that need OCR", async () => {
    const scanned = { ...readyItem, item_id: "j", resource_id: null, job_id: "b".repeat(32), state: "needs_ocr" as const, reason_code: "ocr_required" };
    renderApp(mockBridge({ libraryList: vi.fn(async () => ({ ...emptyLibrary, items: [scanned] })) }));
    await goto("Knowledge");
    expect(await screen.findByText("Needs OCR")).toBeInTheDocument();
    expect(screen.getByText(/scanned document/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  });

  it("shows progress and cancels a running import", async () => {
    const job = "c".repeat(32);
    const running = { ...readyItem, item_id: job, resource_id: null, job_id: job, state: "indexing" as const, progress: 0.4 };
    const bridge = mockBridge({ libraryList: vi.fn(async () => ({ ...emptyLibrary, items: [running] })) });
    renderApp(bridge);
    const user = await goto("Knowledge");
    expect(await screen.findByLabelText("Progress for Field Manual.pdf")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(bridge.libraryCancel).toHaveBeenCalledWith(job));
  });

  it("renders search results as inert text with only backend provenance", async () => {
    renderApp(
      mockBridge({
        librarySearch: vi.fn(async () => ({
          ...ok,
          hits: [
            { resource_id: "r1", document: "Plan.pdf", page: 4, section: null, snippet: "<script>alert(1)</script> quarterly goals", relevance: 0.81 },
            { resource_id: "r2", document: "a.txt", page: null, section: null, snippet: "text", relevance: 0.5 },
          ],
        })),
      }),
    );
    const user = await goto("Knowledge");
    await user.type(await screen.findByLabelText("Search Knowledge"), "goals");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Page 4")).toBeInTheDocument();
    expect(screen.getByText("Location not available")).toBeInTheDocument();
    expect(screen.getByText(/<script>alert\(1\)<\/script> quarterly goals/)).toBeInTheDocument();
    expect(document.querySelector(".snippet script")).toBeNull();
  });

  it("rejects unsupported file types before anything is sent", async () => {
    const bridge = mockBridge();
    renderApp(bridge);
    await goto("Knowledge");
    const user = userEvent.setup({ applyAccept: false });
    const input = await screen.findByLabelText("Choose a document");
    await user.upload(input, new File(["MZ"], "malware.exe"));
    expect(await screen.findByText(/file type isn't supported/i)).toBeInTheDocument();
    expect(bridge.libraryImport).not.toHaveBeenCalled();
  });

  it("imports a document with only name, type and content (no path, no scope)", async () => {
    const bridge = mockBridge();
    renderApp(bridge);
    const user = await goto("Knowledge");
    await user.upload(await screen.findByLabelText("Choose a document"), new File(["hello"], "notes.docx"));
    await waitFor(() => expect(bridge.libraryImport).toHaveBeenCalled());
    const arg = (bridge.libraryImport as ReturnType<typeof vi.fn>).mock.calls[0]?.[0];
    expect(Object.keys(arg).sort()).toEqual(["confirmationId", "contentBase64", "name", "replaces", "resourceType"]);
    expect(arg.resourceType).toBe("docx");
    expect(arg.replaces).toBeUndefined();
    expect(atob(arg.contentBase64)).toBe("hello");
  });

  it("removes a document only through the confirmation flow", async () => {
    const challenge = {
      confirmation_id: "conf-1", action: "delete", resource: "knowledge", scope: "default/r1", risk: "high" as const,
      target: "Field Manual.pdf", reason: "Removing a document can't be undone.", expires_at: "2099-01-01T00:00:00Z",
    };
    const remove = vi.fn(async (_id: string, confirmationId?: string) =>
      confirmationId ? ok : { ...ok, status: "confirmation_required" as const, challenge });
    const bridge = mockBridge({ knowledgeRemove: remove, libraryList: vi.fn(async () => ({ ...emptyLibrary, items: [readyItem] })) });
    renderApp(bridge);
    const user = await goto("Knowledge");
    await user.click(await screen.findByRole("button", { name: "Remove Field Manual.pdf" }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    expect(remove).toHaveBeenCalledTimes(1);
    expect(remove.mock.calls[0]?.[1]).toBeUndefined();
  });

  it("scopes answers to selected documents", async () => {
    const bridge = mockBridge({ libraryList: vi.fn(async () => ({ ...emptyLibrary, items: [readyItem] })) });
    renderApp(bridge);
    const user = await goto("Knowledge");
    await user.click(await screen.findByRole("checkbox", { name: /Answer only from selected/ }));
    await waitFor(() => expect(bridge.libraryFocus).toHaveBeenCalledWith(["r1"]));
  });
});

describe("Memory", () => {
  it("is read-only and distinct from Knowledge", async () => {
    renderApp(mockBridge());
    await goto("Memory");
    expect(await screen.findByText("Nothing remembered yet")).toBeInTheDocument();
    expect(screen.getByText(/separate from Knowledge/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /add|save|edit|delete|remove/i })).toBeNull();
  });

  it("renders memory content as inert text", async () => {
    renderApp(
      mockBridge({
        memorySearch: vi.fn(async () => ({
          ...ok,
          items: [
            {
              memory_id: "m1",
              memory_type: "preference",
              content: "<img src=x onerror=alert(1)>likes tea",
              source: "user_stated",
              confidence: "high",
              created_at: "2026-01-01T00:00:00Z",
              tags: [],
            },
          ],
          working: [],
        })),
      }),
    );
    await goto("Memory");
    expect(await screen.findByText(/<img src=x onerror=alert\(1\)>likes tea/)).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });
});
