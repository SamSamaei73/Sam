import { memo, useEffect, useRef, useState, type CSSProperties } from "react";
import type { VoiceState } from "../session";
import { SamAvatar } from "./SamAvatar";

/**
 * Sam's presence: Sam the robot (``SamAvatar``), big and free-standing, with
 * no circle or backdrop behind it. All inline SVG: scalable, no raster.
 *
 * Layers
 *   motion layer    the .avatar wrapper floats (composited transform) over a
 *                   soft floor glow that breathes with it
 *   expression      data-expression picks the visor face, antenna light,
 *                   ears and arm (see home.css, "Sam the robot")
 *   base drawing    SamAvatar
 *
 * Motion follows Sam's real interaction state only; listening follows the
 * real microphone level. ``happy`` and ``confused`` are short reactions after a
 * reply ends. Blinks and glances run on a sparse random timer (no per-frame
 * work). Reduced motion stops every animation and timer.
 */
export type Expression =
  | "neutral"
  | "listen"
  | "think"
  | "talk"
  | "happy"
  | "confused"
  | "error"
  | "permission"
  | "alert"
  | "sleep"
  | "offline";

export const HAPPY_MS = 1_800;
export const CONFUSED_MS = 2_600;

export function expressionFor(state: VoiceState, attention: boolean, reaction: Reaction | null): Expression {
  if (state === "offline") return "offline";
  if (state === "error") return "error";
  if (state === "permission") return "permission";
  if (reaction && (state === "idle" || state === "attending" || state === "sleeping")) return reaction;
  switch (state) {
    case "sleeping":
      return "sleep";
    case "waking":
    case "attending":
    case "listening":
      return "listen";
    case "thinking":
    case "verifying":
      return "think";
    case "speaking":
    case "greeting":
      return "talk";
    default:
      return attention ? "alert" : "neutral";
  }
}

type Reaction = "happy" | "confused";

/** A short clarifying question (not a long answer that ends with an offer). */
export function isClarifying(reply: string | null | undefined): boolean {
  if (!reply) return false;
  const text = reply.trim();
  return text.length > 0 && text.length <= 160 && /[?؟]$/.test(text);
}

function reducedMotion(): boolean {
  if (typeof document !== "undefined" && document.documentElement.dataset.reducedMotion === "true") return true;
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export const SamPresence = memo(function SamPresence({
  state,
  level = 0,
  attention = false,
  guest = false,
  label,
  reply,
}: {
  state: VoiceState;
  level?: number;
  attention?: boolean;
  guest?: boolean;
  /** Overrides the spoken description (e.g. while Sam starts up). */
  label?: string;
  /** Sam's latest reply text: picks the happy / confused reaction. */
  reply?: string | null;
}) {
  const root = useRef<HTMLDivElement>(null);
  const [reaction, setReaction] = useState<Reaction | null>(null);
  const previous = useRef<VoiceState>(state);

  // A finished reply earns a short reaction: a smile, or a curious look when
  // Sam has just asked a short clarifying question.
  useEffect(() => {
    const before = previous.current;
    previous.current = state;
    const replied = before === "speaking" || before === "greeting" || before === "thinking";
    const settled = state === "idle" || state === "attending" || state === "sleeping";
    if (!replied || !settled) {
      if (state !== before && !settled) setReaction(null);
      return;
    }
    const next: Reaction = isClarifying(reply) ? "confused" : "happy";
    setReaction(next);
    const timer = window.setTimeout(() => setReaction(null), next === "happy" ? HAPPY_MS : CONFUSED_MS);
    return () => window.clearTimeout(timer);
  }, [state, reply]);

  // Blinks and glances: sparse, random, written straight to the DOM so React
  // never re-renders for them. Nothing runs while asleep, offline or with
  // reduced motion.
  useEffect(() => {
    const el = root.current;
    if (!el || state === "offline" || state === "sleeping" || reducedMotion()) return;
    let timer = 0;
    let alive = true;
    const schedule = () => {
      timer = window.setTimeout(() => {
        if (!alive) return;
        const roll = Math.random();
        if (roll < 0.18 && (state === "idle" || state === "attending")) {
          el.dataset.glance = Math.random() < 0.5 ? "l" : "r";
          window.setTimeout(() => { if (alive) delete el.dataset.glance; }, 1_100);
        } else {
          el.dataset.blink = "true";
          window.setTimeout(() => { if (alive) delete el.dataset.blink; }, 140);
          if (roll > 0.85) {
            window.setTimeout(() => { if (alive) el.dataset.blink = "true"; }, 280);
            window.setTimeout(() => { if (alive) delete el.dataset.blink; }, 420);
          }
        }
        schedule();
      }, 2_400 + Math.random() * 3_800);
    };
    schedule();
    return () => {
      alive = false;
      window.clearTimeout(timer);
      delete el.dataset.blink;
      delete el.dataset.glance;
    };
  }, [state]);

  const expression = expressionFor(state, attention, reaction);
  const style = { "--level": level.toFixed(3) } as CSSProperties;
  return (
    <div
      ref={root}
      className="presence"
      data-state={state}
      data-expression={expression}
      data-attention={attention ? "true" : "false"}
      data-guest={guest ? "true" : "false"}
      style={style}
      role="img"
      aria-label={label ?? `Sam is ${STATE_WORDS[state]}`}
    >
      <div className="avatar-floor" aria-hidden="true" />
      <div className="avatar">
        <SamAvatar />
      </div>
    </div>
  );
});

const STATE_WORDS: Record<VoiceState, string> = {
  idle: "ready",
  sleeping: "waiting for its name",
  waking: "awake",
  verifying: "verifying the speaker locally",
  greeting: "speaking a greeting",
  attending: "waiting for you to speak",
  listening: "listening",
  thinking: "thinking",
  speaking: "speaking",
  permission: "waiting for your permission",
  error: "having a problem",
  offline: "offline",
};
