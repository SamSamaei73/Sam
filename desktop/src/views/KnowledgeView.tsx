import { useCallback, useEffect, useRef, useState } from "react";
import { BridgeError, toBridgeError } from "../bridge/bridge";
import type {
  LibraryDetailResponse,
  LibraryFileType,
  LibraryHit,
  LibraryItem,
  LibraryResponse,
  OperationResult,
} from "../bridge/types";
import { IconSearch, IconTrash, IconUpload } from "../components/Icons";
import { EmptyState, IconButton, NeonButton, Notice, SectionHeader, StatusPill, type Tone } from "../components/primitives";
import { formatBytes, formatTime } from "../lib/format";
import { bytesToBase64 } from "../lib/wav";
import { useSam } from "../state";
import { Loader } from "../components/Loader";

/** The Library accepts larger files than chat attachments (books, papers). */
export const MAX_LIBRARY_BYTES = 50_000_000;
const POLL_MS = 700;
const BUSY_STATES = new Set(["queued", "parsing", "indexing"]);

export function libraryTypeFor(filename: string): LibraryFileType | null {
  const ext = filename.toLowerCase().split(".").pop() ?? "";
  if (ext === "pdf") return "pdf";
  if (ext === "txt") return "txt";
  if (ext === "md" || ext === "markdown") return "markdown";
  if (ext === "docx") return "docx";
  return null;
}

const STATE_LABEL: Record<LibraryItem["state"], [string, Tone]> = {
  queued: ["Queued", "muted"],
  parsing: ["Processing", "info"],
  indexing: ["Indexing", "info"],
  ready: ["Ready", "ok"],
  failed: ["Failed", "danger"],
  needs_ocr: ["Needs OCR", "warn"],
  cancelled: ["Cancelled", "muted"],
  duplicate: ["Already added", "muted"],
};

const REASON_TEXT: Record<string, string> = {
  ocr_required:
    "This looks like a scanned document: its pages are images with no text layer. Sam can't read it yet (OCR isn't available), so nothing was added.",
  secret_detected: "It looked like it contained a password or key, so it was withheld.",
  empty_resource: "No readable text was found.",
  parse_failed: "The file couldn't be read. It may be damaged or protected.",
  unsupported_type: "That file type isn't supported.",
  too_large: "That document is too large.",
  cancelled: "You cancelled the import. Nothing was kept.",
};

function messageFor(error: unknown): string {
  return (error instanceof BridgeError ? error : toBridgeError(error)).message;
}

function readFile(file: File): Promise<string> {
  return file.arrayBuffer().then((buffer) => bytesToBase64(new Uint8Array(buffer)));
}

export function KnowledgeView() {
  const { bridge, confirmable } = useSam();
  const [library, setLibrary] = useState<LibraryResponse | null>(null);
  const [hits, setHits] = useState<LibraryHit[] | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<LibraryDetailResponse | null>(null);
  const [notice, setNotice] = useState<{ tone?: "danger" | "warn"; text: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const replaceRef = useRef<HTMLInputElement>(null);
  const replaceTarget = useRef<LibraryItem | null>(null);

  const report = (result: OperationResult, success?: string) => {
    if (result.status === "ok") setNotice(success ? { text: success } : null);
    else setNotice({ tone: result.status === "denied" ? "warn" : "danger", text: result.message ?? "That couldn't be completed." });
  };

  const load = useCallback(async () => {
    try {
      const result = await bridge.libraryList();
      setLibrary(result);
      if (result.status !== "ok") setNotice({ tone: "warn", text: result.message ?? "The Library couldn't be listed." });
    } catch (error) {
      setLibrary((current) => current ?? null);
      setNotice({ tone: "danger", text: messageFor(error) });
    }
  }, [bridge]);

  useEffect(() => {
    void load();
  }, [load]);

  // Poll only while something is being processed.
  const processing = library?.items.some((item) => BUSY_STATES.has(item.state)) || library?.embedding_state === "installing";
  useEffect(() => {
    if (!processing) return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [processing, load]);

  const upload = async (file: File | undefined, replaces?: LibraryItem) => {
    if (!file) return;
    const kind = libraryTypeFor(file.name);
    if (!kind) {
      setNotice({ tone: "danger", text: "That file type isn't supported. Use PDF, Word (DOCX), TXT or Markdown." });
      return;
    }
    if (file.size === 0 || file.size > MAX_LIBRARY_BYTES) {
      setNotice({ tone: "danger", text: file.size === 0 ? "That file is empty." : "That file is too large (50 MB maximum)." });
      return;
    }
    setBusy(true);
    setNotice(null);
    try {
      const contentBase64 = await readFile(file);
      const result = await confirmable((confirmationId) =>
        bridge.libraryImport({
          name: file.name,
          resourceType: kind,
          contentBase64,
          replaces: replaces?.resource_id ?? undefined,
          confirmationId,
        }),
      );
      if (result.status === "ok" && result.duplicate_of) setNotice({ text: `“${file.name}” is already in your Library.` });
      else report(result, replaces ? `Replacing “${replaces.title}” with “${file.name}”…` : `Adding “${file.name}”…`);
      await load();
    } catch (error) {
      setNotice({ tone: "danger", text: messageFor(error) });
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
      if (replaceRef.current) replaceRef.current.value = "";
      replaceTarget.current = null;
    }
  };

  const remove = async (item: LibraryItem) => {
    if (!item.resource_id) return;
    const resourceId = item.resource_id;
    setBusy(true);
    setNotice(null);
    try {
      const result = await confirmable((confirmationId) => bridge.knowledgeRemove(resourceId, confirmationId));
      report(result, `Removed “${item.title}”. Sam can no longer use it.`);
      setHits(null);
      if (detail?.item?.resource_id === resourceId) setDetail(null);
      await load();
    } catch (error) {
      setNotice({ tone: "danger", text: messageFor(error) });
    } finally {
      setBusy(false);
    }
  };

  const act = async (run: () => Promise<OperationResult>, success?: string) => {
    setBusy(true);
    try {
      report(await run(), success);
      await load();
    } catch (error) {
      setNotice({ tone: "danger", text: messageFor(error) });
    } finally {
      setBusy(false);
    }
  };

  const showDetail = async (item: LibraryItem) => {
    if (!item.resource_id) return;
    try {
      setDetail(await bridge.libraryDetail(item.resource_id));
    } catch (error) {
      setNotice({ tone: "danger", text: messageFor(error) });
    }
  };

  const search = async () => {
    const text = query.trim();
    if (!text) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await bridge.librarySearch(text);
      setHits(result.status === "ok" ? result.hits : []);
      if (result.status !== "ok") report(result);
    } catch (error) {
      setNotice({ tone: "danger", text: messageFor(error) });
    } finally {
      setBusy(false);
    }
  };

  const scope = library?.scope ?? null;
  const toggleScope = async (item: LibraryItem) => {
    if (!item.resource_id) return;
    const current = new Set(scope ?? []);
    if (current.has(item.resource_id)) current.delete(item.resource_id);
    else current.add(item.resource_id);
    try {
      setLibrary(await bridge.libraryFocus(current.size ? [...current] : null));
    } catch (error) {
      setNotice({ tone: "danger", text: messageFor(error) });
    }
  };

  const items = library?.items ?? null;
  return (
    <div className="page-narrow">
      <SectionHeader
        title="Knowledge Library"
        description="Books, papers and notes Sam can answer from, with page citations. Processed and searched on this Mac. Separate from Memory."
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              className="sr-only"
              tabIndex={-1}
              aria-label="Choose a document"
              accept=".pdf,.docx,.txt,.md,.markdown"
              onChange={(event) => void upload(event.target.files?.[0])}
            />
            <input
              ref={replaceRef}
              type="file"
              className="sr-only"
              tabIndex={-1}
              aria-label="Choose a replacement document"
              accept=".pdf,.docx,.txt,.md,.markdown"
              onChange={(event) => void upload(event.target.files?.[0], replaceTarget.current ?? undefined)}
            />
            <NeonButton disabled={busy} onClick={() => fileRef.current?.click()}>
              <IconUpload /> Add document
            </NeonButton>
          </>
        }
      />
      {notice ? <Notice tone={notice.tone}>{notice.text}</Notice> : null}

      {library ? (
        <p className="faint" aria-label="Library search mode">
          {library.search_mode === "hybrid"
            ? `Search: meaning + keywords (${library.embedding_model ?? "local model"}). Local and free.`
            : "Search: keywords only."}
          {library.embedding_state === "not_installed" ? (
            <>
              {" "}
              <button type="button" className="link-button" disabled={busy} onClick={() => void act(() => bridge.libraryInstallSearch(), "Downloading the local search model (about 135 MB)…")}>
                Install the local meaning-search model
              </button>
            </>
          ) : null}
          {library.embedding_state === "installing" ? " Installing the local search model…" : null}
          {scope ? ` Sam is answering only from ${scope.length} selected document${scope.length === 1 ? "" : "s"}.` : null}
        </p>
      ) : null}

      <form
        className="row panel glass"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          void search();
        }}
      >
        <label className="sr-only" htmlFor="knowledge-query">
          Search Knowledge
        </label>
        <input
          id="knowledge-query"
          className="text-input row-grow"
          value={query}
          maxLength={1000}
          placeholder="Search your documents…"
          onChange={(event) => setQuery(event.target.value)}
        />
        <NeonButton type="submit" disabled={busy || query.trim() === ""}>
          <IconSearch /> Search
        </NeonButton>
      </form>

      {hits !== null ? (
        <section aria-label="Search results" style={{ marginBottom: 22 }}>
          <h3 style={{ margin: "0 0 10px" }}>Results</h3>
          {hits.length === 0 ? (
            <EmptyState title="No matching passages" body="Nothing in your documents matched that search." />
          ) : (
            <div className="grid">
              {hits.map((hit, index) => (
                <article className="card" key={`${hit.resource_id}-${index}`} aria-label={`Result from ${hit.document}`}>
                  <div className="card-row">
                    <h4>{hit.document}</h4>
                    <span className="faint">{hit.page !== null ? `Page ${hit.page}` : "Location not available"}</span>
                  </div>
                  {hit.section ? <div className="faint">{hit.section}</div> : null}
                  <p className="snippet">{hit.snippet}</p>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {detail?.item ? (
        <section className="card" aria-label="Document details" style={{ marginBottom: 22 }}>
          <div className="card-row">
            <h3 style={{ margin: 0 }}>{detail.item.title}</h3>
            <button type="button" className="link-button" onClick={() => setDetail(null)}>
              Close
            </button>
          </div>
          <div className="faint">
            {[
              detail.item.file_type.toUpperCase(),
              formatBytes(detail.item.size_bytes),
              detail.item.page_count ? `${detail.item.page_count} pages` : null,
              detail.item.passages !== null ? `${detail.item.passages} passages` : null,
              detail.item.added_at ? `Added ${formatTime(detail.item.added_at)}` : null,
              detail.author ? `Author: ${detail.author}` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </div>
          {detail.item.image_only_pages > 0 ? (
            <Notice tone="warn">{detail.item.image_only_pages} page(s) are scanned images: their text isn't searchable.</Notice>
          ) : null}
          <h4>Text preview</h4>
          {detail.preview.map((passage, index) => (
            <p className="snippet" key={index}>
              {passage.page !== null ? <strong>Page {passage.page}: </strong> : null}
              {passage.text}
            </p>
          ))}
        </section>
      ) : null}

      <h3 style={{ margin: "0 0 10px" }}>Documents</h3>
      {items === null ? (
        <Loader />
      ) : items.length === 0 ? (
        <EmptyState
          title="No documents yet"
          body="Add a PDF, Word document, text or Markdown file. Sam only reads what you add here, and answers with page citations."
        />
      ) : (
        <div className="grid">
          {items.map((item) => {
            const [label, tone] = STATE_LABEL[item.state];
            const working = BUSY_STATES.has(item.state);
            const settled = !working && item.state !== "ready";
            const inScope = item.resource_id !== null && (scope ?? []).includes(item.resource_id);
            return (
              <article className="card" key={item.item_id} aria-label={`Document ${item.title}`}>
                <div className="card-row">
                  <h4>{item.title}</h4>
                  <StatusPill tone={tone} label={label} />
                </div>
                <div className="faint">
                  {[
                    item.file_type.toUpperCase(),
                    formatBytes(item.size_bytes),
                    item.page_count ? `${item.page_count} pages` : null,
                    item.added_at ? formatTime(item.added_at) : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
                {working ? (
                  <div className="card-row">
                    <progress
                      aria-label={`Progress for ${item.title}`}
                      max={1}
                      value={item.progress ?? undefined}
                    />
                    {item.job_id ? (
                      <button type="button" className="link-button" onClick={() => void act(() => bridge.libraryCancel(item.job_id ?? ""))}>
                        Cancel
                      </button>
                    ) : null}
                  </div>
                ) : null}
                {settled && item.reason_code ? <p className="faint">{REASON_TEXT[item.reason_code] ?? "Sam couldn't add this document."}</p> : null}
                <div className="card-row faint">
                  {item.state === "ready" ? (
                    <>
                      <button type="button" className="link-button" onClick={() => void showDetail(item)}>
                        Details
                      </button>
                      <label>
                        <input type="checkbox" checked={inScope} onChange={() => void toggleScope(item)} /> Answer only from selected
                      </label>
                      <button type="button" className="link-button" disabled={busy} onClick={() => void act(() => bridge.libraryReindex(item.resource_id ?? ""), `Re-indexed “${item.title}”.`)}>
                        Re-index
                      </button>
                      <button
                        type="button"
                        className="link-button"
                        disabled={busy}
                        onClick={() => {
                          replaceTarget.current = item;
                          replaceRef.current?.click();
                        }}
                      >
                        Replace…
                      </button>
                      <IconButton label={`Remove ${item.title}`} disabled={busy} onClick={() => void remove(item)}>
                        <IconTrash />
                      </IconButton>
                    </>
                  ) : settled && item.job_id ? (
                    <button type="button" className="link-button" onClick={() => void act(() => bridge.libraryDismiss(item.job_id ?? ""))}>
                      Dismiss
                    </button>
                  ) : null}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
