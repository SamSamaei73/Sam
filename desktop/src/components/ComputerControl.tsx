import { useCallback, useEffect, useState } from "react";
import type { ComputerControlChange, ComputerControlState, ComputerControlStatus } from "../bridge/types";
import { useSam } from "../state";

/** Settings → Access & Permissions → Computer Control (macOS 27.3+).
 *
 * macOS lists an app in "System & App Protection Override" only after the app
 * REQUESTS control of specific apps. "Request Access" makes that request (macOS
 * shows its own prompt) plus one harmless read of TextEdit. The owner then
 * chooses apps, and "Ask First" or "Always", in System Settings. Nothing here
 * grants anything; Sam's own rules still check every action. */

const LABEL: Record<ComputerControlState, string> = {
  not_requested: "NOT REQUESTED",
  requested: "REQUESTED",
  partial: "PARTIAL",
  allowed: "ALLOWED",
  blocked: "BLOCKED",
  unavailable: "UNAVAILABLE",
};

export function ComputerControl() {
  const { bridge } = useSam();
  const [status, setStatus] = useState<ComputerControlStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [advanced, setAdvanced] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [details, setDetails] = useState(false);

  const act = useCallback(
    async (change: ComputerControlChange) => {
      setBusy(true);
      setError(null);
      try {
        setStatus(await bridge.computerControl(change));
      } catch {
        setError("Couldn't reach Sam's computer-control check. Try again.");
      } finally {
        setBusy(false);
      }
    },
    [bridge],
  );

  useEffect(() => {
    void act({ action: "status" });
    // System Settings changes happen outside Sam: re-read on return.
    const refresh = () => void act({ action: "status" });
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [act]);

  if (status === null) {
    return (
      <section className="glass panel computer-control" aria-labelledby="cc-h">
        <h3 id="cc-h">Computer Control</h3>
        <p className="muted small">{error ?? "Checking…"}</p>
      </section>
    );
  }

  const ok = status.state === "allowed" || status.state === "partial";
  const unavailable = status.state === "unavailable";
  return (
    <section className="glass panel computer-control" aria-labelledby="cc-h" data-state={status.state}>
      <h3 id="cc-h">
        Computer Control{" "}
        <span className={`os-state os-state-${ok ? "ok" : "needs"}`} role="status">
          {LABEL[status.state]}
        </span>
      </h3>
      <p className="small">{status.message}</p>
      {status.targeted_api ? (
        <p className="muted small">
          macOS calls this <strong>Privacy &amp; Security → System &amp; App Protection Override</strong>. Choose
          specific apps there and set each to <strong>Ask First</strong> or <strong>Always</strong>.
        </p>
      ) : null}

      {!unavailable ? (
        <div className="cc-actions">
          <button type="button" className="btn small primary" disabled={busy} onClick={() => void act({ action: "request" })}>
            Request Access
          </button>
          <button type="button" className="btn small" disabled={busy} onClick={() => void act({ action: "open_settings" })}>
            Open System Settings
          </button>
          <button type="button" className="btn small" disabled={busy} onClick={() => void act({ action: "retry" })}>
            Retry
          </button>
        </div>
      ) : null}
      {error ? <p className="small danger" role="alert">{error}</p> : null}

      {status.targets.length > 0 ? (
        <ul className="cc-targets" aria-label="Apps Sam may control">
          {status.targets.map((t) => (
            <li key={t.bundle_id} data-state={t.state}>
              <span>{t.name}</span>
              <span className={`os-state os-state-${t.state === "allowed" ? "ok" : "needs"}`}>
                {t.state === "allowed" ? "ALLOWED" : "NOT ALLOWED"}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {!status.identity.stable_signing && status.identity.app_path ? (
        <p className="muted small">
          This development build isn't signed with a stable certificate, so macOS treats each rebuild as a new app and
          the grants above won't carry over.
        </p>
      ) : null}

      <details className="cc-advanced" open={advanced} onToggle={(e) => setAdvanced((e.target as HTMLDetailsElement).open)}>
        <summary className="small">Advanced: control the entire Mac</summary>
        <p className="small danger">
          Not recommended. This asks macOS to let Sam bypass system protections for every app and see everything on
          your screen. Per-app grants are enough for Sam's workflows. Sam's own confirmations still apply either way.
        </p>
        <label className="small">
          <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} /> I
          understand the risk
        </label>{" "}
        <button
          type="button"
          className="btn small"
          disabled={busy || !acknowledged}
          onClick={() => void act({ action: "request", everything: true, acknowledged: true })}
        >
          Request full override
        </button>
      </details>

      <details className="cc-diagnostics" open={details} onToggle={(e) => setDetails((e.target as HTMLDetailsElement).open)}>
        <summary className="small">Diagnostics</summary>
        <dl className="small">
          <dt>macOS</dt>
          <dd>{status.os_version}</dd>
          <dt>Bundle id</dt>
          <dd>{status.identity.bundle_id ?? "unknown"}</dd>
          <dt>App path</dt>
          <dd>{status.identity.app_path ?? "unknown"}</dd>
          <dt>Signing</dt>
          <dd>{status.identity.signing}</dd>
          <dt>Requested</dt>
          <dd>{status.requested_at ?? "not by this build"}</dd>
          <dt>Targeted request API</dt>
          <dd>{status.targeted_api ? "available (macOS 27.3+)" : "not available"}</dd>
          <dt>Whole-Mac override</dt>
          <dd>{status.full_override === null ? "unknown" : status.full_override ? "on" : "off"}</dd>
          <dt>TextEdit probe</dt>
          <dd>{status.probe ?? "not run"}</dd>
          <dt>Sam control switch</dt>
          <dd>{status.sam_control_on ? "on" : "off"}</dd>
        </dl>
      </details>
    </section>
  );
}
