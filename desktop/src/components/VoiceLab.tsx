import { useCallback, useEffect, useState } from "react";
import type { LabLanguage, VoiceLabOption, VoiceLabResponse } from "../bridge/types";
import { useSam } from "../state";
import { useSession } from "../session";

const COST: Record<VoiceLabOption["cost"], string> = {
  local_free: "Local · free",
  cloud_free_tier: "Cloud · free tier",
  usage: "Cloud · usage-based",
};

const STATE: Record<VoiceLabOption["state"], string> = {
  ready: "Ready",
  not_installed: "Not installed",
  installing: "Installing…",
  not_configured: "Not set up",
  needs_region: "Choose a region",
  unavailable: "Unavailable",
};

const LANGUAGE: Record<LabLanguage, string> = { en: "English", fa: "Persian (فارسی)" };

/**
 * Settings → Sam Voice → Voice Lab. Every voice Sam can use, per language,
 * with where it runs, what it costs and whether it is ready. The owner
 * previews the SAME fixed phrase in each voice and chooses one per language.
 * Choosing a cloud voice never grants consent: external speech stays a
 * separate owner switch, and Sam never falls back to a paid voice.
 */
export function VoiceLab() {
  const { bridge, identity, refreshSamVoice } = useSam();
  const session = useSession();
  const [lab, setLab] = useState<VoiceLabResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const guest = identity?.guest.active === true;

  const load = useCallback(async () => {
    try { setLab(await bridge.voiceLab()); setError(null); }
    catch { setError("The Voice Lab couldn't load. Try again."); }
  }, [bridge]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (lab?.install_state !== "installing") return;
    const timer = window.setInterval(() => void load(), 1500);
    return () => window.clearInterval(timer);
  }, [lab?.install_state, load]);

  const act = async (work: () => Promise<VoiceLabResponse>) => {
    setBusy(true);
    try { setLab(await work()); setError(null); void refreshSamVoice(); }
    catch { setError("That change couldn't be saved. Try again."); }
    finally { setBusy(false); }
  };

  if (!lab) return error ? <p role="alert">{error}</p> : null;
  const needsKey = lab.options.some((o) => o.location === "cloud" && o.state === "not_configured");
  const needsRegion = lab.options.some((o) => o.state === "needs_region");

  return <section className="voice-lab" aria-labelledby="voice-lab-heading">
    <h4 id="voice-lab-heading">Voice Lab</h4>
    <p className="faint">Listen to the same phrase in each voice, then choose one for each language. Sam uses the voice that matches the language a reply is written in.</p>
    {(["en", "fa"] as LabLanguage[]).map((language) => (
      <div key={language} className="voice-lab-language" role="group" aria-label={`${LANGUAGE[language]} voices`}>
        <h5>{LANGUAGE[language]}</h5>
        <ul className="voice-lab-list">
          {lab.options.filter((o) => o.language === language).map((option) => (
            <li key={`${language}-${option.voice_id}`} className={option.selected ? "voice-lab-row selected" : "voice-lab-row"}>
              <label className="row">
                <input type="radio" name={`voice-${language}`} checked={option.selected}
                  disabled={guest || busy}
                  onChange={() => void act(() => bridge.chooseLabVoice(language, option.voice_id))} />
                <span className="voice-lab-name">{option.voice}</span>
                <span className="faint">{option.provider}</span>
              </label>
              <span className={`state-pill ${option.location}`}>{COST[option.cost]}</span>
              <span className={`state-pill state-${option.state}`}>{STATE[option.state]}</span>
              {option.in_use ? <span className="state-pill in-use">In use</span> : null}
              {option.state === "ready" ? (
                <button className="link-button" disabled={guest || session.previewingVoice}
                  aria-label={`Preview ${option.voice} (${LANGUAGE[language]})`}
                  onClick={() => void session.previewSamVoice({ language, voiceId: option.voice_id })}>
                  {language === "fa" ? "Preview Persian" : "Preview English"}
                </button>
              ) : null}
              {option.state === "not_installed" ? (
                <button className="link-button" disabled={guest || busy}
                  onClick={() => void act(() => bridge.installLabVoice())}>
                  Install (≈ 48 MB, on this Mac)
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      </div>
    ))}
    {lab.install_state === "failed" ? <p role="alert">The on-device voice couldn't be installed. Check the connection and try again.</p> : null}
    {needsRegion || lab.region ? (
      <label className="row">
        <span>Azure Speech region</span>
        <select aria-label="Azure Speech region" value={lab.region ?? "none"} disabled={guest || busy}
          onChange={(e) => void act(() => bridge.setLabRegion(e.target.value))}>
          <option value="none">Not set</option>
          {lab.regions.map((r) => <option key={r} value={r}>{r}</option>)}
        </select>
      </label>
    ) : null}
    {needsKey ? (
      <p className="muted">Cloud voices need your own key in the macOS Keychain (see docs/persian-voice.md). Sam never creates accounts, never upgrades a free tier and never switches to a paid voice by itself. Cloud voices also need “Allow this configured provider” below.</p>
    ) : null}
    {error ? <p role="alert">{error}</p> : null}
    <p className="faint">{lab.attribution}</p>
  </section>;
}
