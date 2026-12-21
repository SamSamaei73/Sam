import type { ViewId } from "./viewIds";
import { SelfImprovementPanel } from "../components/SelfImprovementPanel";
import type { Capability } from "../bridge/types";
import { Notice, SectionHeader, StatusPill, type Tone } from "../components/primitives";
import { BUILD_INFO } from "../build";
import { ConnectionIndicator } from "../components/ConnectionIndicator";
import { useEffect, useState } from "react";
import { ModelSettings } from "../components/ModelSettings";
import { EnrollmentDialog, GuestDialog, RemoveProfileDialog } from "../components/IdentityDialogs";
import { NeonButton } from "../components/primitives";
import { useSam } from "../state";
import { SamVoiceSettings } from "../components/SamVoiceSettings";
import { LanguageLock } from "../components/LanguageLock";
import { LocalAISettings } from "../components/LocalAISettings";

const CAPABILITY: Record<Capability, { label: string; tone: Tone }> = {
  available: { label: "Available", tone: "ok" },
  configured: { label: "Configured", tone: "ok" },
  not_configured: { label: "Not configured", tone: "muted" },
  foundation_ready: { label: "Foundation ready", tone: "info" },
  unavailable: { label: "Unavailable", tone: "danger" },
};

function SelectRow({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: [string, string][];
}) {
  return (
    <label className="row">
      <span>{label}</span>
      <select className="field" style={{ width: "auto" }} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}

function capabilityPill(value: string | undefined, t: (k: "settings.configured" | "settings.notConfigured") => string) {
  const on = value === "configured";
  return <StatusPill tone={on ? "ok" : "muted"} label={on ? t("settings.configured") : t("settings.notConfigured")} />;
}

export function SettingsView({ onNavigate }: { onNavigate?: (view: ViewId) => void } = {}) {
  const { status, connection, prefs, updatePrefs, refreshStatus, identity, refreshIdentity, bridge, t } = useSam();
  const [dialog, setDialog] = useState<null | "setup" | "enroll" | "reEnroll" | "remove" | "guest">(null);
  const rows: [string, Capability | undefined, string][] = [
    ["Sam (language model)", status?.agent, "Answers your messages."],
    ["Knowledge", status?.knowledge, "Your documents, kept for this session."],
    ["Memory", status?.memory, "Read-only view of what Sam remembers."],
    ["Tools & integrations", status?.tools, "Connectors registered by trusted configuration."],
    ["Voice input", status?.voice_input, "Push-to-record speech understanding."],
    ["Read aloud", status?.speech_output, "Speech generation for Sam's replies."],
    ["Computer control", status?.computer_control, "Not available from this window."],
    ["Coding agent", status?.coding_agent, "Not available from this window."],
  ];
  const profiles = status?.speech_profiles ?? [];

  return (
    <div className="page-narrow">
      <SectionHeader title={t("settings.title")} description="Connection status and interface preferences." />
      <section className="glass panel" aria-labelledby="conn-h">
        <h3 id="conn-h">Connection</h3>
        <div className="card-row">
          <ConnectionIndicator state={connection} />
          <button type="button" className="neon-button" data-variant="quiet" onClick={() => void refreshStatus()}>
            Check again
          </button>
        </div>
        <p className="faint" style={{ marginBottom: 0 }}>
          The app talks to Sam's engine on this computer only. The address and credentials are held by the app shell —
          they're never shown or editable here.
        </p>
      </section>

      <section className="glass panel" aria-labelledby="lang-h">
        <h3 id="lang-h">{t("settings.language")}</h3>
        <div className="row" style={{ flexDirection: "column", alignItems: "flex-start", gap: 14 }}>
          <SelectRow
            label={t("settings.interfaceLanguage")}
            value={prefs.uiLanguage}
            onChange={(v) => updatePrefs({ uiLanguage: v === "fa" ? "fa" : "en" })}
            options={[["en", "English"], ["fa", "فارسی"]]}
          />
          <SelectRow
            label={t("settings.responseLanguage")}
            value={prefs.responseLanguage}
            onChange={(v) => updatePrefs({ responseLanguage: v === "fa" || v === "en" ? v : "auto" })}
            options={[["auto", t("settings.lang.auto")], ["fa", t("settings.lang.fa")], ["en", t("settings.lang.en")]]}
          />
        </div>
        <LanguageLock />
      </section>

      <section className="glass panel" aria-labelledby="owner-h">
        <h3 id="owner-h">{t("settings.ownerVoice")}</h3>
        {identity?.setup_state === "models_missing" || identity?.setup_state === "restart_required" ? (
          <VoiceComponents />
        ) : identity?.setup_state === "setup_required" ? (
          <>
            <p className="muted">{t("setup.body")}</p>
            <div className="row">
              <NeonButton onClick={() => setDialog("setup")}>{t("setup.start")}</NeonButton>
            </div>
          </>
        ) : !identity?.available ? (
          <p className="muted">{t("settings.voiceIdentityOff")}</p>
        ) : (
          <>
            <div className="card-row" style={{ marginBottom: 10 }}>
              <span className="muted">{t("settings.ownerVoice")}</span>
              <StatusPill
                tone={identity.profile_compatible === false ? "warn" : identity.enrolled === true ? "ok" : identity.enrolled === false ? "muted" : "warn"}
                label={
                  identity.profile_compatible === false
                    ? t("settings.voiceUpdateRequired")
                    : identity.enrolled === true
                    ? t("settings.enrolled")
                    : identity.enrolled === false
                      ? t("settings.notEnrolled")
                      : t("settings.enrollUnknown")
                }
              />
            </div>
            {identity.profile_compatible === false ? (
              <Notice tone="warn">{t("settings.voiceUpdateHint")}</Notice>
            ) : null}
            <div className="card-row" style={{ marginBottom: 14 }}>
              <span className="muted">{t("settings.lastVerification")}</span>
              <span>
                {identity.last_verification
                  ? t(`settings.verification.${identity.last_verification}`)
                  : t("settings.verification.none")}
              </span>
            </div>
            <div className="row">
              {identity.enrolled === false ? (
                <NeonButton onClick={() => setDialog("enroll")}>{t("settings.enroll")}</NeonButton>
              ) : null}
              {identity.enrolled === true ? (
                <>
                  <NeonButton variant="quiet" onClick={() => setDialog("reEnroll")}>
                    {t("settings.reEnroll")}
                  </NeonButton>
                  <NeonButton variant="danger" onClick={() => setDialog("remove")}>
                    {t("settings.remove")}
                  </NeonButton>
                </>
              ) : null}
            </div>
          </>
        )}
        <p className="faint" style={{ marginBottom: 0 }}>
          {t("settings.privacy")}
        </p>
      </section>

      <DevVoiceModeNotice />
      {identity?.guest.active ? null : <VoiceActivation />}
      <SamVoiceSettings />

      <section className="glass panel" aria-labelledby="guest-h">
        <h3 id="guest-h">{t("settings.guestMode")}</h3>
        <div className="card-row" style={{ marginBottom: 12 }}>
          <span className="muted">{t("settings.guestMode")}</span>
          <StatusPill
            tone={identity?.guest.active ? "warn" : "muted"}
            label={identity?.guest.active ? t("guest.active") : t("guest.off")}
          />
        </div>
        {identity?.guest.active ? (
          <NeonButton
            variant="danger"
            onClick={() => void bridge.guestEnd().finally(() => void refreshIdentity())}
          >
            {t("guest.end")}
          </NeonButton>
        ) : (
          <>
            <NeonButton disabled={identity?.enrolled !== true || identity.profile_compatible === false} onClick={() => setDialog("guest")}>
              {t("guest.start")}
            </NeonButton>
            {identity?.available && identity.enrolled !== true ? (
              <p className="faint">{t("guest.needsEnrollment")}</p>
            ) : null}
          </>
        )}
      </section>

      <ModelSettings />
      <LocalAISettings />

      <section className="glass panel" aria-labelledby="vp-h">
        <h3 id="vp-h">{t("settings.voiceProcessing")}</h3>
        <div className="kv">
          <span className="muted">{t("settings.localStt")}</span>
          {capabilityPill(identity?.local_stt, t)}
        </div>
        <div className="kv">
          <span className="muted">{t("settings.speakerModel")}</span>
          {capabilityPill(identity?.speaker_model, t)}
        </div>
        <div className="kv">
          <span className="muted">{t("settings.persianTts")}</span>
          {capabilityPill(status?.persian_tts, t)}
        </div>
        <p className="muted small" data-testid="persian-tts-note">
          {t("settings.persianTtsNote")}
        </p>
      </section>

      {dialog === "enroll" || dialog === "reEnroll" || dialog === "setup" ? (
        <EnrollmentDialog
          reEnroll={dialog === "reEnroll"}
          firstTime={dialog === "setup"}
          onClose={() => setDialog(null)}
          onDone={() => void refreshIdentity()}
        />
      ) : null}
      {dialog === "remove" ? (
        <RemoveProfileDialog onClose={() => setDialog(null)} onDone={() => void refreshIdentity()} />
      ) : null}
      {dialog === "guest" ? (
        <GuestDialog onClose={() => setDialog(null)} onDone={() => void refreshIdentity()} />
      ) : null}

      <section className="glass panel" aria-labelledby="mem-settings-h">
        <h3 id="mem-settings-h">Memory &amp; Personalization</h3>
        <p className="muted">
          What Sam has learned about you, Personal Reflection Memory and Temporary conversation. Everything stays on this
          Mac and you can correct or delete any of it.
        </p>
        {onNavigate ? (
          <NeonButton variant="quiet" onClick={() => onNavigate("memory")}>
            Open Memory &amp; Personalization
          </NeonButton>
        ) : null}
      </section>

      <SelfImprovementPanel />

      <section className="glass panel" aria-labelledby="cap-h">
        <h3 id="cap-h">Capabilities</h3>
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Capability</th>
              <th scope="col">Status</th>
              <th scope="col">Notes</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([name, value, note]) => {
              const copy = value ? CAPABILITY[value] : null;
              return (
                <tr key={name}>
                  <th scope="row" style={{ textTransform: "none", letterSpacing: 0, fontSize: 14, color: "inherit" }}>
                    {name}
                  </th>
                  <td>{copy ? <StatusPill tone={copy.tone} label={copy.label} /> : <span className="faint">Checking…</span>}</td>
                  <td className="muted">{note}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>

      <section className="glass panel" aria-labelledby="pref-h">
        <h3 id="pref-h">Interface</h3>
        <div className="row" style={{ flexDirection: "column", alignItems: "flex-start", gap: 14 }}>
          <label className="row">
            <input
              type="checkbox"
              checked={prefs.reducedMotion}
              onChange={(event) => updatePrefs({ reducedMotion: event.target.checked })}
            />
            <span>Reduce motion</span>
          </label>
          <label className="row">
            <input
              type="checkbox"
              checked={prefs.sidebarCollapsed}
              onChange={(event) => updatePrefs({ sidebarCollapsed: event.target.checked })}
            />
            <span>Collapse the sidebar</span>
          </label>
          {profiles.length > 0 ? (
            <label className="row">
              <span>Read-aloud voice</span>
              <select
                className="field"
                style={{ width: "auto" }}
                value={prefs.readAloudVoice ?? profiles[0]?.profile_id ?? ""}
                onChange={(event) => updatePrefs({ readAloudVoice: event.target.value })}
              >
                {profiles.map((profile) => (
                  <option key={profile.profile_id} value={profile.profile_id}>
                    {profile.profile_id}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
      </section>

      <About />

      <Notice live={false}>
        Privacy: conversation history is kept only in this window and disappears when you close it. Only the
        interface preferences above are stored on this device — never messages, transcripts, documents or
        credentials.
      </Notice>
    </div>
  );
}

/** Development Voice Test Mode: impossible to miss while it is on. */
function DevVoiceModeNotice() {
  const { status, identity, t } = useSam();
  if (status?.voice_identity_mode !== "development_bypass") return null;
  return (
    <section className="glass panel dev-voice-panel" aria-labelledby="dev-voice-h" role="status">
      <h3 id="dev-voice-h">{t("devVoice.notice")}</h3>
      <p className="muted">{t("devVoice.detail")}</p>
      {identity?.enrolled !== true ? <p className="faint">{t("devVoice.enrollment")}</p> : null}
    </section>
  );
}

/** Which build is running: version, commit, build time and shell type. */
function About() {
  const { status, t } = useSam();
  const shell = status?.desktop_build;
  return (
    <section className="glass panel" aria-labelledby="about-h">
      <h3 id="about-h">{t("about.title")}</h3>
      <dl className="about-list">
        <dt>{t("about.version")}</dt>
        <dd>{BUILD_INFO.version}</dd>
        <dt>{t("about.build")}</dt>
        <dd>
          <bdi dir="ltr">{BUILD_INFO.commit}</bdi>
          {BUILD_INFO.modified ? <span className="faint"> · {t("about.modified")}</span> : null}
        </dd>
        <dt>{t("about.builtAt")}</dt>
        <dd>
          <bdi dir="ltr">{BUILD_INFO.builtAt}</bdi>
        </dd>
        {shell ? (
          <>
            <dt>{t("about.shell")}</dt>
            <dd>{shell === "release" ? t("about.release") : t("about.development")}</dd>
          </>
        ) : null}
        {status?.voice_identity_mode === "development_bypass" ? (
          <>
            <dt>{t("devVoice.badge")}</dt>
            <dd className="dev-voice-text">{t("devVoice.notice")}</dd>
          </>
        ) : null}
      </dl>
    </section>
  );
}

/**
 * The owner-only hands-free switch. Hidden in Guest Mode (and the backend
 * refuses it there anyway). It changes nothing else: no permission, no
 * scheduler, no confirmation.
 */
/**
 * The owner-started installer for Sam's pinned local voice models, then the
 * restart that loads them. Never started automatically; text keeps working
 * whatever happens here.
 */
function VoiceComponents() {
  const { identity, bridge, refreshIdentity, refreshStatus, t } = useSam();
  const [error, setError] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);
  const models = identity?.models;
  const installing = models?.state === "installing";
  const restartNeeded = identity?.setup_state === "restart_required";

  useEffect(() => {
    if (!installing && !restarting) return;
    const timer = window.setInterval(() => {
      void refreshIdentity();
      if (restarting) void refreshStatus();
    }, 1000);
    return () => window.clearInterval(timer);
  }, [installing, restarting, refreshIdentity, refreshStatus]);

  useEffect(() => {
    if (restarting && identity && identity.setup_state !== "restart_required") setRestarting(false);
  }, [restarting, identity]);

  const install = async () => {
    setError(null);
    try {
      await bridge.installVoiceComponents();
      await refreshIdentity();
    } catch {
      setError(t("voiceSetup.failed"));
    }
  };
  const restart = async () => {
    setError(null);
    setRestarting(true);
    try {
      await bridge.restartBackend();
    } catch {
      setRestarting(false);
      setError(t("voiceSetup.restartFailed"));
    }
  };

  const total = models?.bytes_total ?? 0;
  const done = models?.bytes_done ?? 0;
  const percent = total > 0 ? Math.floor((done / total) * 100) : 0;
  const megabytes = Math.round(total / 1_000_000);
  return (
    <div data-testid="voice-components">
      {restartNeeded ? (
        <>
          <p className="muted">{t("voiceSetup.installed")}</p>
          <div className="row">
            <NeonButton disabled={restarting} onClick={() => void restart()}>
              {restarting ? t("voiceSetup.restarting") : t("voiceSetup.restart")}
            </NeonButton>
          </div>
        </>
      ) : installing ? (
        <div role="status" aria-live="polite">
          <p className="muted">{t("voiceSetup.installing")}</p>
          <progress max={100} value={percent} aria-label={t("voiceSetup.install")} style={{ width: "100%" }} />
          <p className="faint">{percent}%</p>
        </div>
      ) : (
        <>
          <p className="muted">{t("voiceSetup.body").replace("{mb}", String(megabytes))}</p>
          <p className="faint">{t("voiceSetup.source")}</p>
          {models?.state === "failed" ? <Notice tone="warn">{t("voiceSetup.failed")}</Notice> : null}
          <div className="row">
            <NeonButton onClick={() => void install()}>{t("voiceSetup.install")}</NeonButton>
          </div>
        </>
      )}
      {error ? <Notice tone="danger">{error}</Notice> : null}
    </div>
  );
}

function VoiceActivation() {
  const { status, bridge, refreshStatus, t } = useSam();
  const [busy, setBusy] = useState(false);
  const state = status?.voice_activation ?? "unavailable";
  const toggle = async (enabled: boolean) => {
    setBusy(true);
    try {
      await bridge.setVoiceActivation(enabled);
    } catch {
      // The switch simply stays as it was; status below is the truth.
    } finally {
      setBusy(false);
      void refreshStatus();
    }
  };
  return (
    <section className="glass panel" aria-labelledby="va-h">
      <h3 id="va-h">{t("settings.voiceActivation.title")}</h3>
      <p className="muted">{t("settings.voiceActivation.body")}</p>
      {state === "unavailable" ? (
        <p className="faint">{t("settings.voiceActivation.unavailable")}</p>
      ) : (
        <label className="row">
          <input
            type="checkbox"
            checked={state === "on"}
            disabled={busy}
            onChange={(event) => void toggle(event.target.checked)}
          />
          <span>{t("settings.voiceActivation.toggle")}</span>
        </label>
      )}
    </section>
  );
}
