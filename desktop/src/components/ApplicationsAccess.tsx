import { useCallback, useEffect, useMemo, useState } from "react";
import type { AppAccessChoice, AppEntry, AppsStatus, OSPermission } from "../bridge/types";
import { useSam } from "../state";

/** The only states the owner sees. */
const STATE_LABEL: Record<AppEntry["state"], string> = {
  allowed: "ALLOWED",
  confirm_required: "ASK EVERY TIME",
  not_allowed: "BLOCKED",
  unavailable: "UNAVAILABLE",
};
const CHOICE_LABEL: Record<AppAccessChoice, string> = {
  allowed: "Allow",
  confirm_required: "Ask Every Time",
  not_allowed: "Block",
};

const OS: { key: OSPermission; label: string; why: string; stateKey: string }[] = [
  { key: "accessibility", stateKey: "accessibility", label: "System & App Protection Override", why: "Required so Sam can click, type and control apps you allow (see Computer Control above). Opening apps doesn't need it." },
  { key: "screen_recording", stateKey: "screen_recording", label: "Screen Recording", why: "Lets Sam look at one allowed app's window when it can't find a button another way. Nothing is recorded or saved." },
  { key: "automation", stateKey: "automation:com.spotify.client", label: "Automation (Spotify)", why: "Lets Sam play, pause, skip and check what's playing in Spotify. macOS asks once, the first time." },
];
/** macOS states, folded into the owner's vocabulary. */
const OS_STATE: Record<string, string> = {
  granted: "ALLOWED",
  required: "MACOS PERMISSION NEEDED",
  denied: "MACOS PERMISSION NEEDED",
  not_determined: "ASKED ON FIRST USE",
  asked_on_first_use: "ASKED ON FIRST USE",
  not_running: "OPEN SPOTIFY TO CHECK",
  unknown: "UNAVAILABLE",
};

/**
 * "Allow everyday apps": app OPEN access only. It cannot touch any other
 * permission: sending, deleting, payments, account or security changes,
 * credentials, Career SUBMIT/SEND and HIGH/CRITICAL actions are separate
 * resources that still always need confirmation.
 */
export const POWER_USER_PRESET: Record<string, AppAccessChoice> = {
  "com.apple.finder": "allowed",
  "com.apple.Safari": "allowed",
  "com.google.Chrome": "allowed",
  "com.microsoft.VSCode": "allowed",
  "com.apple.Preview": "allowed",
  "com.apple.Notes": "allowed",
  "com.apple.TextEdit": "allowed",
  "com.apple.iCal": "allowed",
  "com.apple.Terminal": "confirm_required",
  "com.spotify.client": "allowed",
};

type Preset = NonNullable<AppsStatus["preset"]>;
const PRESETS: { key: Preset; label: string; detail: string }[] = [
  { key: "private", label: "Private", detail: "Sam only opens apps you allowed. No clicking or typing inside apps." },
  { key: "balanced", label: "Balanced", detail: "Sam can also work inside allowed apps. Every click and keystroke asks you first." },
  { key: "power_user", label: "Power User", detail: "Routine clicks and scrolls in allowed apps don't ask. Typing, sending, deleting, payments, account changes and passwords still need you." },
];

const CAPABILITY_LABELS: Record<string, string> = {
  "app.open": "Open apps",
  "folder.open": "Open approved folders",
  "file.open": "Open documents",
  "browser.navigate": "Web pages and search",
  "spotify.playback": "Spotify play / pause / skip",
  "spotify.play_specific": "Spotify search and play",
  "mouse.click": "Click",
  "mouse.scroll": "Scroll",
  "keyboard.type": "Type text (asks each time)",
  "keyboard.shortcut": "Keyboard shortcuts (asks each time)",
  "screen.capture_bounded": "See the allowed app's window",
  "window.move": "Move, resize and center windows",
  "view.zoom": "Zoom in / out",
  "local_image.generate": "Create images (on device)",
};
const REASON_LABELS: Record<string, string> = {
  os_permission: "macOS permission needed",
  owner_disabled: "off",
  not_installed: "not installed",
  not_configured: "not connected",
  not_supported: "unavailable",
};

const SPOTIFY = "com.spotify.client";

/** What Sam may do with one app, in plain words. */
function abilities(app: AppEntry, control: boolean): string {
  if (app.state === "not_allowed") return "Sam can't use this app.";
  if (app.state === "unavailable") return "Not installed any more.";
  const parts = ["open it"];
  if (app.bundle_id === SPOTIFY) parts.push("control playback", "search and play music");
  if (control) parts.push("interact with its window");
  const ask = app.state === "confirm_required" ? " It asks you first each time." : "";
  return `Sam can: ${parts.join(" · ")}.${ask}`;
}

/**
 * Settings → Access & Permissions → Applications. Trusted owner decisions
 * that the PermissionEngine enforces; Sam's AI can never change them, and
 * every change applies at once (no restart).
 */
export function ApplicationsAccess() {
  const { bridge, identity } = useSam();
  const [status, setStatus] = useState<AppsStatus | null>(null);
  const [filter, setFilter] = useState("");
  const [note, setNote] = useState<string | null>(null);
  const [tests, setTests] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [placeName, setPlaceName] = useState("");
  const [placePath, setPlacePath] = useState("");
  const guest = identity?.guest.active === true;

  const load = useCallback(async () => {
    try { setStatus(await bridge.apps()); }
    catch { setNote("Applications couldn't load. Try again."); }
  }, [bridge]);

  useEffect(() => { void load(); }, [load]);
  // Coming back from System Settings: re-check macOS permissions
  // (on focus, and every few seconds while one is still missing).
  useEffect(() => {
    const refresh = () => void load();
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [load]);
  const missing = status?.available === true &&
    (status.os_permissions.accessibility !== "granted" || status.os_permissions.screen_recording !== "granted");
  useEffect(() => {
    if (!missing) return;
    const timer = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(timer);
  }, [missing, load]);

  const act = async (work: () => Promise<AppsStatus>) => {
    setBusy(true);
    try { setStatus(await work()); setNote(null); }
    catch { setNote("That change couldn't be saved. Try again."); }
    finally { setBusy(false); }
  };

  const test = async (target: string) => {
    setTests((t) => ({ ...t, [target]: "Testing…" }));
    try {
      const result = await bridge.testAccess(target);
      setTests((t) => ({ ...t, [target]: result.message }));
    } catch {
      setTests((t) => ({ ...t, [target]: "The test couldn't run. Try again." }));
    }
  };

  const choosePreset = (preset: Preset) =>
    void act(() =>
      bridge.setAppControl(
        preset === "private" ? { control: false, powerUser: false }
          : preset === "balanced" ? { control: true, powerUser: false }
          : { control: true, powerUser: true },
      ),
    );

  const allowEveryday = () =>
    void act(async () => {
      let latest = status as AppsStatus;
      const present = new Set(latest.apps.map((a) => a.bundle_id));
      for (const [bundle, choice] of Object.entries(POWER_USER_PRESET)) {
        if (present.has(bundle)) latest = await bridge.setAppAccess(bundle, choice);
      }
      return latest;
    });

  const revokeAllPlaces = () =>
    void act(async () => {
      let latest = status as AppsStatus;
      for (const name of Object.keys(latest.places)) latest = await bridge.setPlace(name, null);
      return latest;
    });

  const shown = useMemo(() => {
    const query = filter.trim().toLowerCase();
    const apps = status?.apps ?? [];
    return query ? apps.filter((a) => a.name.toLowerCase().includes(query) || a.bundle_id.toLowerCase().includes(query)) : apps;
  }, [filter, status]);

  if (!status?.available) return null;
  const disabled = busy || guest;
  const control = status.control === true;
  const preset: Preset = status.preset ?? (!control ? "private" : status.power_user ? "power_user" : "balanced");
  const osState = (p: (typeof OS)[number]) =>
    status.os_permissions[p.stateKey] ?? (p.key === "automation" ? "asked_on_first_use" : "unknown");
  return (
    <section className="glass panel apps-access" aria-labelledby="apps-h">
      <h3 id="apps-h">Applications</h3>
      <p className="muted small">
        Choose what Sam may do on this Mac. Changes apply at once. Sending, deleting, payments, account changes and
        passwords always need your confirmation, in every mode.
      </p>

      <div className="apps-presets" role="radiogroup" aria-label="Control level">
        {PRESETS.map((p) => (
          <button
            key={p.key}
            type="button"
            role="radio"
            aria-checked={preset === p.key}
            className={`apps-preset-card${preset === p.key ? " apps-preset-current" : ""}`}
            disabled={disabled}
            onClick={() => preset !== p.key && choosePreset(p.key)}
          >
            <strong>{p.label}</strong>
            <span className="muted small">{p.detail}</span>
          </button>
        ))}
      </div>

      <div className="apps-switches">
        <label className="apps-switch">
          <input
            type="checkbox"
            role="switch"
            aria-checked={control}
            checked={control}
            disabled={disabled}
            onChange={(e) => void act(() => bridge.setAppControl(
              e.target.checked ? { control: true } : { control: false, powerUser: false },
            ))}
          />
          <span>
            <strong>Allow Sam to control approved applications</strong>
            <span className="muted small"> {control ? "On" : "Off"}: clicks, typing and playback in the apps you allow below.</span>
          </span>
        </label>
        {status.web_research && status.web_research !== "unavailable" ? (
          <div className="apps-switch" data-state={status.web_research}>
            <label>
              <input
                type="checkbox"
                role="switch"
                aria-checked={status.web_research === "allowed"}
                checked={status.web_research === "allowed"}
                disabled={disabled || status.web_research === "offline"}
                onChange={(e) => void act(() => bridge.setAppControl({ webResearch: e.target.checked }))}
              />
              <span>
                <strong>Web research</strong>
                <span className={`os-state os-state-${status.web_research === "allowed" ? "ok" : "needs"}`}>
                  {status.web_research === "allowed" ? "ALLOWED" : status.web_research === "offline" ? "OFFLINE ONLY" : "BLOCKED"}
                </span>
                <span className="muted small">
                  {" "}Sam searches and reads public web pages for current information and shows the sources. Pages never
                  get access to your Mac, files or accounts.
                </span>
              </span>
            </label>
            <button type="button" className="btn small" disabled={disabled} aria-label="Test Web research" onClick={() => void test("web")}>
              Test
            </button>
            {tests.web ? <span className="muted small" role="status">{tests.web}</span> : null}
          </div>
        ) : null}
      </div>

      <ul className="os-permissions" aria-label="macOS permissions">
        {OS.map((p) => {
          const state = osState(p);
          const granted = state === "granted";
          const result = tests[p.key];
          return (
            <li key={p.key} className={`os-permission${granted ? " os-permission-ok" : ""}`} data-state={state}>
              <strong>{p.label}</strong>
              <span className={`os-state os-state-${granted ? "ok" : "needs"}`}>{OS_STATE[state] ?? "UNAVAILABLE"}</span>
              <span className="muted small">{p.why}</span>
              <span className="os-permission-actions">
                {!granted ? (
                  <>
                    <button type="button" className="btn small" disabled={disabled} onClick={() => void act(() => bridge.openOsSettings(p.key))}>
                      Open System Settings
                    </button>
                    <button type="button" className="btn small" disabled={disabled} onClick={() => void load()}>Retry</button>
                  </>
                ) : null}
                <button type="button" className="btn small" disabled={disabled} aria-label={`Test ${p.label}`} onClick={() => void test(p.key)}>
                  Test
                </button>
                {result ? <span className="apps-test small" role="status">{result}</span> : null}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="muted small">Full Disk Access: not requested. Sam doesn't need it.</p>

      {status.capabilities && status.capabilities.length > 0 && (
        <ul className="apps-capabilities" aria-label="What Sam can do now">
          {status.capabilities.map((c) => (
            <li key={c.name} className={c.available ? "on" : "off"}>
              <span>{CAPABILITY_LABELS[c.name] ?? c.name}</span>
              <span className="muted small">{c.available ? "ready" : REASON_LABELS[c.reason ?? ""] ?? "unavailable"}</span>
            </li>
          ))}
        </ul>
      )}

      <div className="apps-toolbar">
        <input
          type="search"
          className="apps-filter"
          placeholder="Filter apps"
          aria-label="Filter apps"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <button type="button" className="btn small" disabled={disabled} onClick={allowEveryday}
          title="Finder, Safari, Chrome, VS Code, Preview, Notes, TextEdit, Calendar and Spotify; Terminal asks each time.">
          Allow everyday apps
        </button>
      </div>
      <ul className="apps-list" aria-label="Discovered applications">
        {shown.map((app) => (
          <li key={app.bundle_id} data-state={app.state}>
            <span className="apps-name">
              <strong>{app.name}</strong>
              <span className="muted small"> {app.bundle_id}</span>
              <span className="apps-can small">{abilities(app, control)}</span>
              {tests[app.bundle_id] ? <span className="apps-test small" role="status">{tests[app.bundle_id]}</span> : null}
            </span>
            <span className={`apps-state apps-state-${app.state}`}>{STATE_LABEL[app.state]}</span>
            <span className="apps-actions">
              {app.state === "unavailable" ? (
                <button type="button" className="btn small" disabled={disabled}
                  title="Remove Sam's existing access."
                  onClick={() => void act(() => bridge.setAppAccess(app.bundle_id, "not_allowed"))}>Revoke</button>
              ) : (
                <>
                  {(["allowed", "confirm_required", "not_allowed"] as AppAccessChoice[])
                    .filter((choice) => choice !== app.state)
                    .map((choice) => (
                      <button key={choice} type="button" className="btn small" disabled={disabled}
                        aria-label={`${CHOICE_LABEL[choice]}: ${app.name}`}
                        onClick={() => void act(() => bridge.setAppAccess(app.bundle_id, choice))}>
                        {CHOICE_LABEL[choice]}
                      </button>
                    ))}
                  <button type="button" className="btn small" disabled={disabled}
                    aria-label={`Test ${app.name}`} onClick={() => void test(app.bundle_id)}>
                    Test
                  </button>
                </>
              )}
            </span>
          </li>
        ))}
      </ul>

      <h4>Folders Sam can open</h4>
      <ul className="apps-places" aria-label="Folders">
        {Object.entries(status.places).map(([name, path]) => (
          <li key={name}>
            <strong>{name}</strong> <span className="muted small">{path}</span>
            <button type="button" className="btn small" disabled={disabled} aria-label={`Remove folder ${name}`}
              onClick={() => void act(() => bridge.setPlace(name, null))}>Remove</button>
          </li>
        ))}
      </ul>
      {Object.keys(status.places).length > 0 ? (
        <button type="button" className="btn small" disabled={disabled} onClick={revokeAllPlaces}
          title="Remove Sam's existing access to every folder above.">
          Revoke All
        </button>
      ) : <p className="muted small">Sam can't open any folders.</p>}
      <form
        className="apps-place-form"
        onSubmit={(e) => {
          e.preventDefault();
          const name = placeName.trim();
          const path = placePath.trim();
          if (!name || !path) return;
          void (async () => {
            setBusy(true);
            try {
              const next = await bridge.setPlace(name, path);
              setStatus(next);
              if (next.places[name]) {
                setNote(`Added ${name}.`);
                setPlaceName("");
                setPlacePath("");
              } else {
                setNote("That folder can't be used. Choose an existing folder inside your home folder (not Library or a hidden folder).");
              }
            } catch {
              setNote("That folder couldn't be saved. Try again.");
            } finally {
              setBusy(false);
            }
          })();
        }}
      >
        <input aria-label="Folder name" placeholder="Name (e.g. Sam project)" value={placeName} onChange={(e) => setPlaceName(e.target.value)} />
        <input aria-label="Folder path" placeholder="/Users/you/Projects/Sam" value={placePath} onChange={(e) => setPlacePath(e.target.value)} />
        <button type="submit" className="btn small" disabled={disabled}>Add Folder</button>
      </form>
      {note ? <p role="status">{note}</p> : null}
    </section>
  );
}
