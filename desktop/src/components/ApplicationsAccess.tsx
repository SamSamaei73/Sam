import { useCallback, useEffect, useMemo, useState } from "react";
import type { AppAccessChoice, AppEntry, AppsStatus, OSPermission } from "../bridge/types";
import { useSam } from "../state";

const STATE_LABEL: Record<AppEntry["state"], string> = {
  allowed: "ALLOWED",
  confirm_required: "CONFIRM REQUIRED",
  not_allowed: "NOT ALLOWED",
  unavailable: "UNAVAILABLE",
};

const OS: { key: OSPermission; label: string; why: string; stateKey: string }[] = [
  { key: "accessibility", stateKey: "accessibility", label: "Accessibility", why: "Needed to click, type, scroll and arrange windows inside apps you allowed. Opening apps doesn't need it." },
  { key: "screen_recording", stateKey: "screen_recording", label: "Screen Recording", why: "Needed only to look at one allowed app's window when you ask Sam to click something. Nothing is recorded or saved." },
  { key: "automation", stateKey: "automation:com.spotify.client", label: "Automation (Spotify)", why: "Needed to play, pause and skip in Spotify. macOS asks once, the first time." },
];
const OS_STATE: Record<string, string> = {
  granted: "ALLOWED",
  required: "REQUIRED",
  denied: "DENIED",
  not_determined: "NOT ASKED YET",
  not_running: "OPEN SPOTIFY TO CHECK",
  asked_on_first_use: "ASKED ON FIRST USE",
  unknown: "UNKNOWN",
};

/**
 * POWER USER preset: app LAUNCH access only, for everyday apps. It cannot
 * touch any other permission: sending, deleting, payments, account or
 * security changes, credentials, Career SUBMIT/SEND and HIGH/CRITICAL
 * actions are separate resources that still always need confirmation.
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

const CAPABILITY_LABELS: Record<string, string> = {
  "app.open": "Open apps",
  "folder.open": "Open approved folders",
  "file.open": "Open documents",
  "browser.navigate": "Web pages and search",
  "spotify.playback": "Spotify play / pause / skip",
  "spotify.play_specific": "Play a specific song",
  "mouse.click": "Click (finds things on screen, on device)",
  "mouse.scroll": "Scroll",
  "keyboard.type": "Type text (asks each time)",
  "keyboard.shortcut": "Keyboard shortcuts (asks each time)",
  "screen.capture_bounded": "See the allowed app's window",
  "window.move": "Move, resize and center windows",
  "view.zoom": "Zoom in / out",
  "local_image.generate": "Create images (on device)",
};
const REASON_LABELS: Record<string, string> = {
  os_permission: "needs macOS permission",
  owner_disabled: "off",
  not_installed: "not installed",
  not_configured: "not connected",
  not_supported: "not supported yet",
};

/**
 * Settings → Access & Permissions → Applications. The owner decides, per
 * app, whether Sam may open it (ALLOWED), must ask each time (CONFIRM
 * REQUIRED) or may not (NOT ALLOWED). These are trusted owner decisions that
 * the PermissionEngine enforces; Sam's AI can never change them.
 */
export function ApplicationsAccess() {
  const { bridge, identity, confirmable } = useSam();
  const [status, setStatus] = useState<AppsStatus | null>(null);
  const [filter, setFilter] = useState("");
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [placeName, setPlaceName] = useState("");
  const [placePath, setPlacePath] = useState("");
  const guest = identity?.guest.active === true;

  const load = useCallback(async () => {
    try { setStatus(await bridge.apps()); }
    catch { setNote("Applications couldn't load. Try again."); }
  }, [bridge]);

  useEffect(() => { void load(); }, [load]);
  // Coming back from System Settings: re-check OS permissions automatically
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

  const launch = async (app: AppEntry) => {
    setBusy(true);
    try {
      // CONFIRM REQUIRED apps show the standard confirmation dialog; the
      // retry carries the owner's recorded answer and the engine decides.
      const result = await confirmable((confirmationId) => bridge.launchApp(app.bundle_id, confirmationId));
      setNote(
        result.status === "ok" ? `Opened ${app.name}.`
          : result.status === "confirmation_required" ? `Opening ${app.name} needs your confirmation.`
          : result.status === "denied" ? `${app.name} isn't allowed yet.`
          : `${app.name} couldn't be opened.`,
      );
    } catch { setNote(`${app.name} couldn't be opened.`); }
    finally { setBusy(false); }
  };

  const applyPreset = () =>
    void act(async () => {
      let latest = status as AppsStatus;
      const present = new Set(latest.apps.map((a) => a.bundle_id));
      for (const [bundle, choice] of Object.entries(POWER_USER_PRESET)) {
        if (present.has(bundle)) latest = await bridge.setAppAccess(bundle, choice);
      }
      return latest;
    });

  const shown = useMemo(() => {
    const query = filter.trim().toLowerCase();
    const apps = status?.apps ?? [];
    return query ? apps.filter((a) => a.name.toLowerCase().includes(query) || a.bundle_id.toLowerCase().includes(query)) : apps;
  }, [filter, status]);

  if (!status?.available) return null;
  const disabled = busy || guest;
  const osState = (p: (typeof OS)[number]) =>
    status.os_permissions[p.stateKey] ?? (p.key === "automation" ? "asked_on_first_use" : "unknown");
  return (
    <section className="glass panel apps-access" aria-labelledby="apps-h">
      <h3 id="apps-h">Applications</h3>
      <p className="muted small">
        Choose which Mac apps Sam may open for you. Opening an allowed app never asks again. Sending, deleting,
        payments and account changes always need your confirmation, in every app.
      </p>

      <ul className="os-permissions" aria-label="macOS permissions">
        {OS.map((p) => {
          const state = osState(p);
          const granted = state === "granted";
          return (
            <li key={p.key} className={`os-permission${granted ? " os-permission-ok" : ""}`} data-state={state}>
              <strong>{granted ? p.label : `Permission required: ${p.label}`}</strong>
              <span className={`os-state os-state-${granted ? "ok" : "needs"}`}>{OS_STATE[state] ?? state.toUpperCase()}</span>
              <span className="muted small">{p.why}</span>
              {!granted ? (
                <span className="os-permission-actions">
                  <button type="button" className="btn small" disabled={disabled} onClick={() => void act(() => bridge.openOsSettings(p.key))}>
                    Open System Settings
                  </button>
                  <button type="button" className="btn small" disabled={disabled} onClick={() => void load()}>Retry</button>
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
      <p className="muted small">Full Disk Access: not requested. Sam doesn't need it.</p>

      <div className="apps-control" role="group" aria-label="In-app control">
        <label className="apps-toggle">
          <input
            type="checkbox"
            checked={status.control === true}
            disabled={disabled}
            onChange={(e) => void act(() => bridge.setAppControl({ control: e.target.checked }))}
          />
          <span>
            <strong>Let Sam control allowed apps</strong>
            <span className="muted small"> Play/pause Spotify, scroll, click and type, only inside apps you allowed above. Typing always asks first.</span>
          </span>
        </label>
        <label className="apps-toggle">
          <input
            type="checkbox"
            checked={status.power_user === true}
            disabled={disabled || status.control !== true}
            onChange={(e) => void act(() => bridge.setAppControl({ powerUser: e.target.checked }))}
          />
          <span>
            <strong>Power User mode</strong>
            <span className="muted small"> Skips the extra question for low-risk steps (scroll, click) in allowed apps. Sending, deleting, payments, account changes, passwords and typing still need your approval.</span>
          </span>
        </label>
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
      </div>

      <div className="apps-preset">
        <button type="button" className="btn small" disabled={disabled} onClick={applyPreset}>
          Use Power User preset
        </button>
        <span className="muted small">
          Lets Sam open Finder, Safari, Chrome, VS Code, Preview, Notes, TextEdit and Calendar; Terminal asks each time.
          It never allows sending, deleting, payments, account changes or passwords.
        </span>
      </div>
      <input
        type="search"
        className="apps-filter"
        placeholder="Filter apps"
        aria-label="Filter apps"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <ul className="apps-list" aria-label="Discovered applications">
        {shown.map((app) => (
          <li key={app.bundle_id} data-state={app.state}>
            <span className="apps-name">
              {app.name}
              <span className="muted small"> {app.bundle_id}</span>
            </span>
            <span className={`apps-state apps-state-${app.state}`}>{STATE_LABEL[app.state]}</span>
            <span className="apps-actions">
              {app.state === "unavailable" ? (
                <button type="button" className="btn small" disabled={disabled}
                  onClick={() => void act(() => bridge.setAppAccess(app.bundle_id, "not_allowed"))}>Forget</button>
              ) : (
                <>
                  {(["allowed", "confirm_required", "not_allowed"] as AppAccessChoice[]).map((choice) => (
                    <button key={choice} type="button"
                      className={`btn small${app.state === choice ? " apps-choice-current" : ""}`}
                      aria-pressed={app.state === choice}
                      disabled={disabled || app.state === choice}
                      aria-label={`${choice === "allowed" ? "Allow" : choice === "confirm_required" ? "Require confirmation for" : "Deny"} ${app.name}`}
                      onClick={() => void act(() => bridge.setAppAccess(app.bundle_id, choice))}>
                      {choice === "allowed" ? "Allow" : choice === "confirm_required" ? "Confirm each time" : "Deny"}
                    </button>
                  ))}
                  <button type="button" className="btn small" disabled={disabled}
                    aria-label={`Test access to ${app.name}`} onClick={() => void launch(app)}>
                    Test
                  </button>
                </>
              )}
            </span>
          </li>
        ))}
      </ul>

      <h4>Places Sam can open</h4>
      <ul className="apps-places" aria-label="Places">
        {Object.entries(status.places).map(([name, path]) => (
          <li key={name}>
            <strong>{name}</strong> <span className="muted small">{path}</span>
            {!["Desktop", "Documents", "Downloads"].includes(name) ? (
              <button type="button" className="btn small" disabled={disabled} aria-label={`Remove place ${name}`}
                onClick={() => void act(() => bridge.setPlace(name, null))}>Remove</button>
            ) : null}
          </li>
        ))}
      </ul>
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
              setNote("That place couldn't be saved. Try again.");
            } finally {
              setBusy(false);
            }
          })();
        }}
      >
        <input aria-label="Place name" placeholder="Name (e.g. Sam project)" value={placeName} onChange={(e) => setPlaceName(e.target.value)} />
        <input aria-label="Folder path" placeholder="/Users/you/Projects/Sam" value={placePath} onChange={(e) => setPlacePath(e.target.value)} />
        <button type="submit" className="btn small" disabled={disabled}>Add place</button>
      </form>
      {note ? <p role="status">{note}</p> : null}
    </section>
  );
}
