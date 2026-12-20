import { useCallback, useEffect, useState } from "react";
import type { LanguageDefault, LanguageStatus } from "../bridge/types";
import { useSam } from "../state";

/** Languages shown as available-but-off, so the lock is visible. */
const OTHER = ["Arabic", "Turkish", "French", "German", "Spanish"];

/**
 * Settings → Language → Conversation languages. Sam converses in English and
 * Persian only. The owner chooses where conversations start and whether an
 * explicit request ("speak Turkish") may add one language for the current
 * conversation. That extra language is never saved and ends with the
 * conversation. These are trusted owner settings: nothing Sam reads or hears
 * can change them.
 */
export function LanguageLock() {
  const { bridge, identity } = useSam();
  const [status, setStatus] = useState<LanguageStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const guest = identity?.guest.active === true;

  const load = useCallback(async () => {
    try { setStatus(await bridge.languageSettings()); setError(null); }
    catch { setError("Language settings couldn't load. Try again."); }
  }, [bridge]);

  useEffect(() => { void load(); }, [load]);

  const save = async (defaultLanguage: LanguageDefault, allowTemporary: boolean) => {
    setBusy(true);
    try { setStatus(await bridge.setLanguageSettings(defaultLanguage, allowTemporary)); setError(null); }
    catch { setError("That change couldn't be saved. Try again."); }
    finally { setBusy(false); }
  };

  if (!status) return error ? <p role="alert">{error}</p> : null;
  const disabled = busy || guest;
  return (
    <div className="language-lock" aria-label="Conversation languages">
      <p className="muted small">
        Sam listens, answers and speaks in English and Persian. It never switches into
        another language on its own.
      </p>
      <ul className="language-lock-list">
        <li><input type="checkbox" checked disabled aria-label="English (on)" /> English</li>
        <li><input type="checkbox" checked disabled aria-label="Persian (on)" /> Persian (فارسی)</li>
        {OTHER.map((name) => (
          <li key={name} className="muted">
            <input type="checkbox" checked={false} disabled aria-label={`${name} (off)`} /> {name}
          </li>
        ))}
      </ul>
      <label className="select-row">
        <span>Start conversations in</span>
        <select
          value={status.default_language}
          disabled={disabled}
          onChange={(e) => {
            const v = e.target.value;
            void save(v === "en" || v === "fa" ? v : "auto", status.allow_temporary);
          }}
        >
          <option value="auto">Auto (English or Persian)</option>
          <option value="en">English</option>
          <option value="fa">Persian (فارسی)</option>
        </select>
      </label>
      <label className="check-row">
        <input
          type="checkbox"
          checked={status.allow_temporary}
          disabled={disabled}
          onChange={(e) => void save(status.default_language, e.target.checked)}
        />
        <span>Allow a temporary extra language when I explicitly ask (for example “speak Turkish”)</span>
      </label>
      {status.temporary_language_name ? (
        <p className="language-lock-temp" role="status">
          Using {status.temporary_language_name} for this conversation only. It ends when the
          conversation ends.
        </p>
      ) : null}
      {error ? <p role="alert">{error}</p> : null}
    </div>
  );
}
