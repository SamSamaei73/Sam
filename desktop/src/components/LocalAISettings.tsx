import { useCallback, useEffect, useState } from "react";
import type { LocalAIStatus, LocalModelInfo, LocalTestResult, RoutingMode } from "../bridge/types";
import { useSam } from "../state";

const MODES: { mode: RoutingMode; label: string; detail: string }[] = [
  { mode: "auto", label: "Auto", detail: "Your cloud model first; this Mac's model only if the cloud is unreachable." },
  { mode: "cloud_best", label: "Cloud best", detail: "Always your cloud model. The local model is never used." },
  { mode: "local_private", label: "Local private", detail: "Everything stays on this Mac. Nothing is sent to any cloud model." },
  { mode: "offline_only", label: "Offline only", detail: "Like Local private, for when you have no internet." },
];

const RUNTIME: Record<LocalAIStatus["runtime"], string> = {
  not_installed: "Not installed",
  installing: "Installing…",
  stopped: "Stopped",
  running: "Running",
  error: "Install failed",
};

const MODEL_STATE: Record<LocalModelInfo["state"], string> = {
  installed: "Installed",
  not_installed: "Not installed",
  installing: "Downloading…",
  error: "Download failed",
};

const LANGS: Record<string, string> = { en: "English", fa: "Persian" };

/**
 * Settings → AI Models → Local AI. On-device models through a local Ollama
 * server bound to 127.0.0.1. Every model comes from Sam's reviewed catalog.
 * The routing mode is the owner's trusted choice. Sam never moves a request
 * to the local model because a cloud model refused it.
 */
export function LocalAISettings() {
  const { bridge, identity, refreshStatus } = useSam();
  const [status, setStatus] = useState<LocalAIStatus | null>(null);
  const [test, setTest] = useState<LocalTestResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const guest = identity?.guest.active === true;

  const load = useCallback(async () => {
    try { setStatus(await bridge.localAI()); setError(null); }
    catch { setError("Local AI status couldn't load. Try again."); }
  }, [bridge]);

  useEffect(() => { void load(); }, [load]);

  const working = status?.runtime === "installing" || status?.models.some((m) => m.state === "installing");
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
  }, [working, load]);

  const act = async (work: () => Promise<LocalAIStatus>) => {
    setBusy(true);
    try { setStatus(await work()); setError(null); void refreshStatus(); }
    catch { setError("That change couldn't be saved. Try again."); }
    finally { setBusy(false); }
  };

  const runTest = async () => {
    setBusy(true);
    setTest(null);
    try { setTest(await bridge.testLocalAI()); }
    catch { setTest({ status: "failed", reply: null, model: null, seconds: null, cloud_calls: 0, reason_code: "bridge" }); }
    finally { setBusy(false); }
  };

  if (!status) return error ? <p role="alert">{error}</p> : null;
  if (!status.available) return null;
  const disabled = busy || guest;
  return (
    <section className="glass panel local-ai" aria-labelledby="local-ai-h">
      <h3 id="local-ai-h">Local AI</h3>
      <p className="muted small">
        Runs language models on this Mac through {status.runtime_name} {status.runtime_version}, bound
        to 127.0.0.1. Cloud-hosted models are turned off. The local model can't approve anything:
        every action still goes through your permissions.
      </p>
      <div className="local-ai-runtime">
        <span>Runtime: <strong>{RUNTIME[status.runtime]}</strong></span>
        {status.install_progress != null && status.runtime === "installing"
          ? <span> {Math.round(status.install_progress * 100)}%</span> : null}
        {status.memory_gb ? <span className="muted"> · Memory {status.memory_gb} GB</span> : null}
        {status.free_disk_gb != null ? <span className="muted"> · Free disk {status.free_disk_gb} GB</span> : null}
        {status.runtime === "not_installed" || status.runtime === "error" ? (
          <button type="button" className="btn" disabled={disabled} onClick={() => void act(() => bridge.installLocalAI())}>
            Install runtime (≈ 195 MB)
          </button>
        ) : status.runtime === "stopped" ? (
          <button type="button" className="btn" disabled={disabled} onClick={() => void act(() => bridge.installLocalAI())}>
            Start
          </button>
        ) : null}
      </div>

      <fieldset className="local-ai-modes" disabled={disabled}>
        <legend>Where Sam's AI runs</legend>
        {MODES.map((m) => (
          <label key={m.mode} className="local-ai-mode">
            <input
              type="radio"
              name="routing-mode"
              checked={status.mode === m.mode}
              onChange={() => void act(() => bridge.setLocalMode(m.mode))}
            />
            <span><strong>{m.label}</strong> <span className="muted small">{m.detail}</span></span>
          </label>
        ))}
      </fieldset>

      <table className="local-ai-models" aria-label="On-device models">
        <thead>
          <tr><th>Model</th><th>Size</th><th>RAM</th><th>Languages</th><th>Context</th><th>Status</th><th /></tr>
        </thead>
        <tbody>
          {status.models.map((m) => (
            <tr key={m.tag} data-in-use={m.in_use || undefined}>
              <td>
                {m.display_name}
                {m.roles.length ? <span className="pill">{m.roles.join(" · ")}</span> : null}
                {m.in_use ? <span className="pill pill-live">In use</span> : null}
              </td>
              <td>{m.size_gb} GB</td>
              <td>{m.ram_gb} GB</td>
              <td>{m.languages.map((l) => LANGS[l] ?? l).join(", ")}</td>
              <td>{Math.round(m.context_tokens / 1024)}K</td>
              <td>
                {MODEL_STATE[m.state]}
                {m.state === "installing" && m.progress != null ? ` ${Math.round(m.progress * 100)}%` : ""}
              </td>
              <td className="local-ai-actions">
                {m.state === "installed" ? (
                  <>
                    <button type="button" className="btn small" disabled={disabled || m.selected}
                      aria-label={`Set ${m.display_name} as default`}
                      onClick={() => void act(() => bridge.localModel("default", m.tag))}>
                      {m.selected ? "Default" : "Set default"}
                    </button>
                    <button type="button" className="btn small" disabled={disabled}
                      aria-label={`Remove ${m.display_name}`}
                      onClick={() => void act(() => bridge.localModel("remove", m.tag))}>
                      Remove
                    </button>
                  </>
                ) : m.state !== "installing" ? (
                  <button type="button" className="btn small" disabled={disabled || status.runtime !== "running"}
                    aria-label={`Install ${m.display_name}`}
                    onClick={() => void act(() => bridge.localModel("install", m.tag))}>
                    Install
                  </button>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="local-ai-test">
        <button type="button" className="btn" disabled={disabled || status.runtime !== "running"} onClick={() => void runTest()}>
          Test local model
        </button>
        {test ? (
          <span role="status">
            {test.status === "ok"
              ? `“${test.reply}” from ${test.model} in ${test.seconds}s. No cloud calls.`
              : "The local model didn't answer. Check that a model is installed."}
          </span>
        ) : null}
      </div>
      {error ? <p role="alert">{error}</p> : null}
    </section>
  );
}
