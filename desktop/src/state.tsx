import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { SamBridge } from "./bridge/bridge";
import { BridgeError, toBridgeError } from "./bridge/bridge";
import type { Challenge, IdentityStatus, OperationResult, StatusResponse, SamVoiceOptions, SamVoiceStatus } from "./bridge/types";
import { translate, type StringKey } from "./i18n/strings";
import { ConfirmationDialog } from "./components/ConfirmationDialog";
import { loadPrefs, savePrefs, type Prefs } from "./lib/prefs";
import type { AudioEnvironment } from "./lib/recorder";

export type ConnectionState = "starting" | "connected" | "degraded" | "unavailable";

export function deriveConnection(status: StatusResponse | null, failed: boolean): ConnectionState {
  if (failed) return "unavailable";
  if (!status) return "starting";
  if (status.backend.status !== "ok") return "degraded";
  return status.agent === "configured" ? "connected" : "degraded";
}

interface SamContextValue {
  bridge: SamBridge;
  status: StatusResponse | null;
  connection: ConnectionState;
  refreshStatus: () => Promise<void>;
  /** Owner voice identity + Guest Mode state (safe metadata only). */
  identity: IdentityStatus | null;
  refreshIdentity: () => Promise<void>;
  samVoice: SamVoiceStatus | null;
  refreshSamVoice: () => Promise<void>;
  setSamVoice: (enabled: boolean, externalApproved?: boolean, options?: SamVoiceOptions) => Promise<void>;
  /** Static, reviewed UI text in the chosen interface language. */
  t: (key: StringKey) => string;
  /** Test seam: the audio environment recorders use (defaults to the browser). */
  audioEnvironment?: AudioEnvironment | null;
  prefs: Prefs;
  updatePrefs: (patch: Partial<Prefs>) => void;
  /**
   * Run an operation; when the backend answers `confirmation_required`, show
   * the confirmation dialog. Approve/Deny only *records the human's answer*
   * with the backend. The operation is then retried and the backend's
   * PermissionEngine decides again — the UI never assumes it was allowed.
   */
  confirmable: <T extends OperationResult>(run: (confirmationId?: string) => Promise<T>) => Promise<T>;
  /** True while the owner is being asked to approve something (real state). */
  confirmationPending: boolean;
}

const SamContext = createContext<SamContextValue | null>(null);

export function useSam(): SamContextValue {
  const value = useContext(SamContext);
  if (!value) throw new Error("SamProvider is missing");
  return value;
}

interface Decision {
  approved: boolean;
  stepUp?: string;
}

interface PendingConfirmation {
  challenge: Challenge;
  error: string | null;
  resolve: (decision: Decision) => void;
}

export const STATUS_POLL_MS = 30_000;
/** While the app's own backend starts, ask again quickly, for a bounded time. */
export const STARTUP_POLL_MS = 400;
export const STARTUP_LIMIT_MS = 60_000;

export function SamProvider({
  bridge,
  audioEnvironment,
  children,
}: {
  bridge: SamBridge;
  audioEnvironment?: AudioEnvironment | null;
  children: ReactNode;
}) {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [identity, setIdentity] = useState<IdentityStatus | null>(null);
  const [samVoice, setSamVoiceState] = useState<SamVoiceStatus | null>(null);
  const [prefs, setPrefs] = useState<Prefs>(() => loadPrefs());
  const [pending, setPending] = useState<PendingConfirmation | null>(null);
  const alive = useRef(true);
  const identityGeneration = useRef<symbol | null>(null);
  const identityStartupFailed = useRef(false);
  const speechGeneration = useRef(0);
  const speechSaving = useRef(false);
  const speechLanguage = prefs.responseLanguage === "auto" ? prefs.uiLanguage : prefs.responseLanguage;
  const refreshSamVoice = useCallback(async () => {
    if (speechSaving.current) return;
    const generation = ++speechGeneration.current;
    try {
      const next = await bridge.samVoiceStatus(speechLanguage);
      if (alive.current && generation === speechGeneration.current) setSamVoiceState(next);
    } catch {
      if (alive.current && generation === speechGeneration.current) setSamVoiceState(null);
    }
  }, [bridge, speechLanguage]);
  const setSamVoice = useCallback(async (enabled: boolean, externalApproved = false, options?: SamVoiceOptions) => {
    speechSaving.current = true;
    const generation = ++speechGeneration.current;
    try {
      const next = await bridge.setSamVoice(enabled, externalApproved, speechLanguage, options);
      if (alive.current && generation === speechGeneration.current) setSamVoiceState(next);
    } finally { speechSaving.current = false; }
  }, [bridge, speechLanguage]);

  useEffect(() => {
    void refreshSamVoice();
    const timer = window.setInterval(() => void refreshSamVoice(), STATUS_POLL_MS);
    return () => window.clearInterval(timer);
  }, [refreshSamVoice, identity?.guest.active]);

  const startedAt = useRef(Date.now());
  const startupRetry = useRef<number | undefined>(undefined);
  const refreshStatus = useCallback(async () => {
    window.clearTimeout(startupRetry.current);
    try {
      const next = await bridge.status();
      if (!alive.current) return;
      setStatus(next);
      setFailed(false);
    } catch (error) {
      if (!alive.current) return;
      // "starting" means the app's backend is genuinely still starting (the
      // shell bounds that); only after the bounded window is it a failure.
      const starting = toBridgeError(error).code === "starting";
      if (starting && Date.now() - startedAt.current < STARTUP_LIMIT_MS) {
        startupRetry.current = window.setTimeout(() => void refreshStatusRef.current(), STARTUP_POLL_MS);
        return;
      }
      setFailed(true);
    }
  }, [bridge]);
  const refreshStatusRef = useRef(refreshStatus);
  useEffect(() => {
    refreshStatusRef.current = refreshStatus;
  });

  const refreshIdentity = useCallback(async () => {
    // A slow poll must not replace the refresh after a newer voice decision.
    const generation = Symbol();
    identityGeneration.current = generation;
    try {
      const next = await bridge.identityStatus();
      if (alive.current && generation === identityGeneration.current) {
        identityStartupFailed.current = false;
        setIdentity(next);
      }
    } catch (error) {
      if (alive.current && generation === identityGeneration.current) {
        identityStartupFailed.current = toBridgeError(error).code === "starting";
        setIdentity(null);
      }
    }
  }, [bridge]);

  // The first identity/speech requests can precede sidecar readiness. Retry
  // as soon as the backend is ready, so enabled wake mode starts immediately.
  useEffect(() => {
    if (status?.backend.status === "ok") {
      if (identityStartupFailed.current) void refreshIdentity();
      void refreshSamVoice();
    }
  }, [status?.backend.status, refreshIdentity, refreshSamVoice]);

  useEffect(() => {
    alive.current = true;
    void refreshStatus();
    void refreshIdentity();
    const timer = window.setInterval(() => {
      void refreshStatus();
      void refreshIdentity();
    }, STATUS_POLL_MS);
    return () => {
      alive.current = false;
      identityGeneration.current = null;
      window.clearInterval(timer);
      window.clearTimeout(startupRetry.current);
    };
  }, [refreshStatus, refreshIdentity]);

  useEffect(() => {
    document.documentElement.dataset.reducedMotion = prefs.reducedMotion ? "true" : "false";
  }, [prefs.reducedMotion]);

  // Only the *interface* language flips the whole app's direction; a Persian
  // message inside an English UI is laid out per message instead.
  useEffect(() => {
    document.documentElement.lang = prefs.uiLanguage;
    document.documentElement.dir = prefs.uiLanguage === "fa" ? "rtl" : "ltr";
  }, [prefs.uiLanguage]);

  const t = useCallback((key: StringKey) => translate(prefs.uiLanguage, key), [prefs.uiLanguage]);

  const updatePrefs = useCallback((patch: Partial<Prefs>) => {
    setPrefs((current) => {
      const next = { ...current, ...patch };
      savePrefs(next);
      return next;
    });
  }, []);

  const confirmable = useCallback(
    async <T extends OperationResult>(run: (confirmationId?: string) => Promise<T>): Promise<T> => {
      const first = await run();
      const challenge = first.challenge;
      if (first.status !== "confirmation_required" || !challenge) return first;
      const denied = (message: string): T => ({
        ...first,
        status: "denied",
        reason_code: "confirmation_denied",
        message,
        challenge: null,
      });
      let error: string | null = null;
      for (;;) {
        const decision = await new Promise<Decision>((resolve) =>
          setPending({ challenge, error, resolve }),
        );
        try {
          await bridge.decideConfirmation(
            challenge.confirmation_id,
            decision.approved,
            decision.stepUp,
          );
          setPending(null);
          if (!decision.approved) return denied("You declined, so nothing was changed.");
          return run(challenge.confirmation_id);
        } catch (failure) {
          const known = failure instanceof BridgeError ? failure : toBridgeError(failure);
          if (known.code === "step_up_failed") {
            error = known.message; // ask again; the backend counts attempts
            continue;
          }
          setPending(null);
          if (known.code === "step_up_locked" || known.code === "step_up_unavailable") {
            return denied(known.message);
          }
          throw known;
        }
      }
    },
    [bridge],
  );

  const value = useMemo<SamContextValue>(
    () => ({
      bridge,
      status,
      connection: deriveConnection(status, failed),
      refreshStatus,
      identity,
      refreshIdentity,
      samVoice,
      refreshSamVoice,
      setSamVoice,
      t,
      audioEnvironment,
      prefs,
      updatePrefs,
      confirmable,
      confirmationPending: pending !== null,
    }),
    [
      bridge,
      status,
      failed,
      refreshStatus,
      identity,
      refreshIdentity,
      samVoice,
      refreshSamVoice,
      setSamVoice,
      t,
      audioEnvironment,
      prefs,
      updatePrefs,
      confirmable,
      pending,
    ],
  );

  return (
    <SamContext.Provider value={value}>
      {children}
      {pending ? (
        <ConfirmationDialog
          // A fresh dialog per confirmation: a chained step must never
          // inherit the previous step's "submitted" state.
          key={pending.challenge.confirmation_id}
          challenge={pending.challenge}
          error={pending.error}
          onApprove={(stepUp) => pending.resolve({ approved: true, stepUp })}
          onDeny={() => pending.resolve({ approved: false })}
        />
      ) : null}
    </SamContext.Provider>
  );
}
