import { useCallback, useEffect, useMemo, useState } from "react";
import { BridgeError, toBridgeError } from "../bridge/bridge";
import type {
  LifeDomain,
  LifeMemoryItem,
  PersonalMemoryActionRequest,
  PersonalMemoryActionResponse,
  PersonalMemoryResponse,
  ResponseStyle,
} from "../bridge/types";
import { EmptyState, NeonButton, Notice, SectionHeader, StatusPill } from "../components/primitives";
import { Loader } from "../components/Loader";
import { useSam } from "../state";

const STYLES: { key: ResponseStyle; label: string; detail: string }[] = [
  { key: "concise", label: "Short", detail: "1–4 sentences or a one-word confirmation. Ask “explain” for more." },
  { key: "balanced", label: "Balanced", detail: "A short paragraph when it helps." },
  { key: "detailed", label: "Detailed", detail: "Full explanations by default." },
];

/** The owner's default answer length (trusted setting; the model can't change it). */
function ResponseStyleChoice() {
  const { bridge } = useSam();
  const [style, setStyle] = useState<ResponseStyle | null>(null);
  useEffect(() => {
    let live = true;
    bridge.conversations("list").then(
      (r) => { if (live) setStyle(r.response_style ?? "concise"); },
      () => { if (live) setStyle(null); },
    );
    return () => { live = false; };
  }, [bridge]);
  if (style === null) return null;
  return (
    <div className="memory-style" role="radiogroup" aria-label="Answer length">
      <strong>Answer length</strong>
      {STYLES.map((s) => (
        <label key={s.key} className="memory-style-option">
          <input
            type="radio"
            name="response-style"
            checked={style === s.key}
            onChange={() => {
              setStyle(s.key);
              void bridge.conversations("style", undefined, s.key).catch(() => undefined);
            }}
          />
          <span>{s.label}</span>
          <span className="muted small"> {s.detail}</span>
        </label>
      ))}
    </div>
  );
}

/** Memory & Personalization: everything Sam has learned about the owner,
 * kept on this Mac, with full owner control. Memory content is rendered as
 * inert text only. The model has no route to anything on this page. */

type TabKey =
  | "overview"
  | "preferences"
  | "personal"
  | "events"
  | "projects"
  | "goals"
  | "decisions"
  | "relationships"
  | "routines"
  | "archived";

const TABS: { key: TabKey; label: string; domains?: LifeDomain[] }[] = [
  { key: "overview", label: "Overview" },
  { key: "preferences", label: "Preferences", domains: ["preference"] },
  { key: "personal", label: "Personal context", domains: ["personal_context", "reflection"] },
  { key: "events", label: "Life events", domains: ["life_event"] },
  { key: "projects", label: "Projects", domains: ["project", "work"] },
  { key: "goals", label: "Goals", domains: ["goal"] },
  { key: "decisions", label: "Decisions", domains: ["decision"] },
  { key: "relationships", label: "Relationships", domains: ["relationship"] },
  { key: "routines", label: "Routines", domains: ["routine"] },
  { key: "archived", label: "Archived / superseded" },
];

const DOMAIN_LABEL: Record<LifeDomain, string> = {
  preference: "Preference",
  personal_context: "Personal context",
  life_event: "Life event",
  relationship: "Relationship",
  goal: "Goal",
  project: "Project",
  work: "Work",
  reflection: "Reflection",
  routine: "Routine",
  decision: "Decision",
};

const SUMMARY_LABEL: Record<string, string> = {
  preferences: "Preferences and communication style",
  projects: "Important projects",
  goals: "Current goals",
  work: "Work and recurring workflows",
  personal: "Relevant personal context",
  recent: "Recent significant changes",
};

const SOURCE_LABEL: Record<string, string> = {
  conversation: "From a conversation",
  owner_explicit: "You asked Sam to remember",
  manual_edit: "Your edit",
  project: "Project",
  professional: "Professional",
  connected_app: "Connected app",
  outcome: "Task outcome",
  legacy_memory: "Earlier Memory",
};

const archived = (m: LifeMemoryItem) =>
  m.status === "archived" || m.temporal === "superseded" || m.temporal === "historical";

const day = (iso: string) => iso.slice(0, 10);

function scopeLabel(scope: string) {
  return scope === "global" ? "Everywhere" : `Project: ${scope.replace("project:", "")}`;
}

function MemoryCard({
  item,
  scopes,
  act,
}: {
  item: LifeMemoryItem;
  scopes: string[];
  act: (request: PersonalMemoryActionRequest) => Promise<PersonalMemoryActionResponse | null>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(item.content);
  const [why, setWhy] = useState<PersonalMemoryActionResponse | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const short = item.content.length > 60 ? `${item.content.slice(0, 57)}…` : item.content;
  const learning = item.status === "candidate";
  return (
    <article className="card memory-card" aria-label={`Memory: ${short}`}>
      <div className="card-row" style={{ flexWrap: "wrap", gap: 6 }}>
        <StatusPill tone={item.kind === "sam_inference" || item.kind === "observed_pattern" ? "warn" : "info"} label={item.kind_label} />
        <StatusPill tone="muted" label={DOMAIN_LABEL[item.domain]} />
        {item.temporal !== "current" ? <StatusPill tone="muted" label={item.temporal === "temporary" ? "Temporary" : item.temporal === "superseded" ? "Superseded" : "No longer current"} /> : null}
        {item.scope !== "global" ? <StatusPill tone="muted" label={scopeLabel(item.scope)} /> : null}
        {item.pinned ? <StatusPill tone="ok" label="Pinned" /> : null}
        {item.sensitive ? <StatusPill tone="muted" label="Personal" /> : null}
        {learning ? <StatusPill tone="warn" label={`Still learning (${item.evidence_count} of 3)`} /> : null}
      </div>
      {editing ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void act({ action: "edit", memoryId: item.memory_id, content: draft.trim() }).then((r) => {
              if (r?.status === "ok") setEditing(false);
            });
          }}
        >
          <label className="sr-only" htmlFor={`edit-${item.memory_id}`}>
            Correct this memory
          </label>
          <textarea
            id={`edit-${item.memory_id}`}
            className="text-input"
            rows={3}
            maxLength={1000}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <div className="row">
            <NeonButton type="submit" disabled={draft.trim().length < 3}>
              Save correction
            </NeonButton>
            <NeonButton variant="quiet" onClick={() => setEditing(false)}>
              Cancel
            </NeonButton>
          </div>
        </form>
      ) : (
        <p style={{ margin: "8px 0", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{item.content}</p>
      )}
      <p className="faint" style={{ margin: 0 }}>
        {SOURCE_LABEL[item.source] ?? item.source} · since {day(item.created_at)}
        {item.evidence_count > 1 ? ` · mentioned ${item.evidence_count} times` : ""}
        {item.valid_until && item.temporal === "temporary" ? ` · until ${day(item.valid_until)}` : ""}
      </p>
      {why ? (
        <div className="memory-why" role="region" aria-label={`Why Sam knows: ${short}`}>
          <strong>Why Sam knows this</strong>
          <ul>
            {why.evidence.map((e, index) => (
              <li key={`${e.observed_at}-${index}`}>
                {day(e.observed_at)} · {SOURCE_LABEL[e.source] ?? e.source}
                {e.excerpt ? <>: “{e.excerpt}”</> : null}
              </li>
            ))}
          </ul>
          {why.links.length ? <p className="faint">Linked to {why.links.length} other memory item(s).</p> : null}
        </div>
      ) : null}
      {!editing ? (
        <div className="row memory-actions" style={{ flexWrap: "wrap" }}>
          <NeonButton
            variant="quiet"
            aria-label={`Why: ${short}`}
            onClick={() =>
              why ? setWhy(null) : void act({ action: "why", memoryId: item.memory_id }).then((r) => setWhy(r))
            }
          >
            {why ? "Hide why" : "Why?"}
          </NeonButton>
          <NeonButton variant="quiet" aria-label={`Edit: ${short}`} onClick={() => setEditing(true)}>
            Edit
          </NeonButton>
          <NeonButton
            variant="quiet"
            aria-label={`${item.pinned ? "Unpin" : "Pin"}: ${short}`}
            onClick={() => void act({ action: item.pinned ? "unpin" : "pin", memoryId: item.memory_id })}
          >
            {item.pinned ? "Unpin" : "Pin"}
          </NeonButton>
          {archived(item) ? (
            <NeonButton variant="quiet" aria-label={`Restore: ${short}`} onClick={() => void act({ action: "restore", memoryId: item.memory_id })}>
              Restore
            </NeonButton>
          ) : (
            <NeonButton variant="quiet" aria-label={`Mark outdated: ${short}`} onClick={() => void act({ action: "outdated", memoryId: item.memory_id })}>
              Mark outdated
            </NeonButton>
          )}
          <label className="sr-only" htmlFor={`scope-${item.memory_id}`}>
            {`Applies to: ${short}`}
          </label>
          <select
            id={`scope-${item.memory_id}`}
            className="select-input"
            value={item.scope}
            onChange={(event) => void act({ action: "scope", memoryId: item.memory_id, scope: event.target.value })}
          >
            {scopes.map((scope) => (
              <option key={scope} value={scope}>
                {scopeLabel(scope)}
              </option>
            ))}
          </select>
          {confirmDelete ? (
            <>
              <NeonButton variant="danger" aria-label={`Confirm delete: ${short}`} onClick={() => void act({ action: "delete", memoryId: item.memory_id })}>
                Delete permanently
              </NeonButton>
              <NeonButton variant="quiet" onClick={() => setConfirmDelete(false)}>
                Keep
              </NeonButton>
            </>
          ) : (
            <NeonButton variant="quiet" aria-label={`Delete: ${short}`} onClick={() => setConfirmDelete(true)}>
              Delete
            </NeonButton>
          )}
        </div>
      ) : null}
    </article>
  );
}

function Toggle({
  id,
  label,
  description,
  checked,
  onChange,
}: {
  id: string;
  label: string;
  description: string;
  checked: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <div className="memory-toggle">
      <input id={id} type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <label htmlFor={id}>
        <strong>{label}</strong>
        <span className="muted"> {description}</span>
      </label>
    </div>
  );
}

export function MemoryView() {
  const { bridge } = useSam();
  const [data, setData] = useState<PersonalMemoryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>("overview");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState<string | undefined>(undefined);
  const [newText, setNewText] = useState("");
  const [newDomain, setNewDomain] = useState<LifeDomain>("preference");
  const [confirmAll, setConfirmAll] = useState(false);

  const load = useCallback(
    async (search?: string) => {
      try {
        setData(await bridge.personalMemory(search, true));
        setError(null);
      } catch (failure) {
        setError((failure instanceof BridgeError ? failure : toBridgeError(failure)).message);
      }
    },
    [bridge],
  );

  useEffect(() => {
    void load(applied);
  }, [load, applied]);

  const act = useCallback(
    async (request: PersonalMemoryActionRequest) => {
      try {
        const result = await bridge.personalMemoryAction(request);
        if (result.status !== "ok") {
          setError(
            result.reason_code === "secret_like_content" || result.reason_code === "content_rejected"
              ? "Sam doesn't keep passwords, keys or codes in Memory."
              : "That change didn't go through.",
          );
        } else if (request.action !== "why") {
          setError(null);
          await load(applied);
        }
        return result;
      } catch (failure) {
        setError((failure instanceof BridgeError ? failure : toBridgeError(failure)).message);
        return null;
      }
    },
    [bridge, load, applied],
  );

  const scopes = useMemo(() => {
    const found = new Set<string>(["global"]);
    for (const item of data?.items ?? []) found.add(item.scope);
    return [...found];
  }, [data]);

  if (data === null) {
    return (
      <div className="page-narrow">
        <SectionHeader title="Memory & Personalization" description="What Sam has learned about you, kept on this Mac." />
        {error ? <Notice tone="danger">{error}</Notice> : <Loader />}
      </div>
    );
  }

  const current = TABS.find((t) => t.key === tab) ?? { key: "overview" as TabKey, label: "Overview" };
  const visible =
    tab === "archived"
      ? data.items.filter(archived)
      : current.domains
        ? data.items.filter((m) => current.domains?.includes(m.domain) && !archived(m))
        : [];
  const settings = data.settings;

  return (
    <div className="page-narrow">
      <SectionHeader
        title="Memory & Personalization"
        description="What Sam has learned about you over time, kept on this Mac. Separate from Knowledge (your documents). You stay in control: correct, pin or delete anything."
      />
      {error ? <Notice tone="danger">{error}</Notice> : null}
      {!data.available ? <Notice>Memory isn't available in this build.</Notice> : null}

      <section className="glass panel" aria-labelledby="memory-settings-h">
        <h3 id="memory-settings-h">How Sam remembers</h3>
        <Toggle
          id="memory-reflection"
          label="Personal Reflection Memory"
          description="Let Sam keep relevant personal context from conversations (feelings, situations), stored locally and used only when relevant. Off: Sam keeps only what you explicitly ask it to remember."
          checked={settings.personal_reflection === "on"}
          onChange={(on) => void act({ action: "setting", key: "memory.personal_reflection", value: on ? "on" : "off" })}
        />
        <Toggle
          id="memory-temporary"
          label="Temporary conversation"
          description="Talk normally without Sam creating any new long-term memories."
          checked={settings.temporary === "on"}
          onChange={(on) => void act({ action: "setting", key: "memory.temporary", value: on ? "on" : "off" })}
        />
        {settings.temporary === "on" ? (
          <Toggle
            id="memory-temporary-uses"
            label="Use existing memory in temporary conversations"
            description="Off: temporary conversations also ignore what Sam already knows."
            checked={settings.temporary_uses_memory !== "off"}
            onChange={(on) => void act({ action: "setting", key: "memory.temporary_uses_memory", value: on ? "on" : "off" })}
          />
        ) : null}
        <ResponseStyleChoice />
        <p className="faint" style={{ marginBottom: 0 }}>
          Passwords, keys and one-time codes are never kept. Only the few memories relevant to a request are shared with the
          model you're using.
        </p>
      </section>

      <form
        className="row panel glass"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          setApplied(query.trim() || undefined);
          if (tab === "overview") setTab("preferences");
        }}
      >
        <label className="sr-only" htmlFor="memory-query">
          Search memory
        </label>
        <input
          id="memory-query"
          className="text-input row-grow"
          value={query}
          maxLength={300}
          placeholder="Search memory…"
          onChange={(event) => setQuery(event.target.value)}
        />
        <NeonButton type="submit">Search</NeonButton>
        {applied ? (
          <NeonButton
            variant="quiet"
            onClick={() => {
              setQuery("");
              setApplied(undefined);
            }}
          >
            Clear
          </NeonButton>
        ) : null}
      </form>

      <div className="memory-tabs" role="tablist" aria-label="Memory sections">
        {TABS.map((t) => {
          const count =
            t.key === "overview"
              ? data.total
              : t.key === "archived"
                ? data.items.filter(archived).length
                : data.items.filter((m) => t.domains?.includes(m.domain) && !archived(m)).length;
          return (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={tab === t.key}
              className={`memory-tab${tab === t.key ? " active" : ""}`}
              onClick={() => setTab(t.key)}
            >
              {t.label} <span className="faint">{count}</span>
            </button>
          );
        })}
      </div>

      {tab === "overview" ? (
        <>
          <section className="glass panel" aria-labelledby="owner-summary-h">
            <h3 id="owner-summary-h">Owner context summary</h3>
            <p className="faint">Derived from the memories below; it isn't stored separately.</p>
            {data.summary.length === 0 ? (
              <EmptyState
                title="Nothing remembered yet"
                body="Say “remember that…”, or just talk: Sam learns stable preferences and important context over time."
              />
            ) : (
              data.summary.map((section) => (
                <div key={section.key} className="memory-summary-section">
                  <h4>{SUMMARY_LABEL[section.key] ?? section.key}</h4>
                  <ul>
                    {section.items.map((m) => (
                      <li key={m.memory_id}>
                        {m.content} <span className="faint">({m.kind_label.toLowerCase()})</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ))
            )}
          </section>
          <section className="glass panel" aria-labelledby="memory-add-h">
            <h3 id="memory-add-h">Add a memory</h3>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                void act({ action: "add", content: newText.trim(), domain: newDomain }).then((r) => {
                  if (r?.status === "ok") setNewText("");
                });
              }}
            >
              <label className="sr-only" htmlFor="memory-new">
                What should Sam remember?
              </label>
              <textarea
                id="memory-new"
                className="text-input"
                rows={2}
                maxLength={1000}
                placeholder="What should Sam remember?"
                value={newText}
                onChange={(event) => setNewText(event.target.value)}
              />
              <div className="row">
                <label className="sr-only" htmlFor="memory-new-domain">
                  Kind of memory
                </label>
                <select
                  id="memory-new-domain"
                  className="select-input"
                  value={newDomain}
                  onChange={(event) => setNewDomain(event.target.value as LifeDomain)}
                >
                  {(Object.keys(DOMAIN_LABEL) as LifeDomain[]).map((d) => (
                    <option key={d} value={d}>
                      {DOMAIN_LABEL[d]}
                    </option>
                  ))}
                </select>
                <NeonButton type="submit" disabled={newText.trim().length < 3}>
                  Add memory
                </NeonButton>
              </div>
            </form>
          </section>
          <section className="glass panel" aria-labelledby="memory-maint-h">
            <h3 id="memory-maint-h">Maintenance</h3>
            <div className="row" style={{ flexWrap: "wrap" }}>
              <NeonButton variant="quiet" onClick={() => void act({ action: "consolidate" })}>
                Tidy up now
              </NeonButton>
              {confirmAll ? (
                <>
                  <NeonButton
                    variant="danger"
                    onClick={() => void act({ action: "forget_all", confirm: true }).then(() => setConfirmAll(false))}
                  >
                    Delete all personal memory permanently
                  </NeonButton>
                  <NeonButton variant="quiet" onClick={() => setConfirmAll(false)}>
                    Keep everything
                  </NeonButton>
                </>
              ) : (
                <NeonButton variant="quiet" onClick={() => setConfirmAll(true)}>
                  Delete all personal memory…
                </NeonButton>
              )}
            </div>
            <p className="faint" style={{ marginBottom: 0 }}>
              Tidying merges duplicates, retires outdated facts and lets old, low-value details fade. Pinned memories and
              things you asked Sam to remember are kept.
            </p>
          </section>
        </>
      ) : visible.length === 0 ? (
        <EmptyState title={`No ${current.label.toLowerCase()} yet`} body="Memories in this section will appear here, with where they came from." />
      ) : (
        <div className="grid">
          {visible.map((item) => (
            <MemoryCard key={item.memory_id} item={item} scopes={scopes} act={act} />
          ))}
        </div>
      )}
    </div>
  );
}
