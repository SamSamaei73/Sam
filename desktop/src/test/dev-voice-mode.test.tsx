import { act, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { IdentityStatus, StatusResponse, VoiceResponse } from "../bridge/types";
import { attentionItems } from "../home/useAttention";
import type { LocalSpeechOutput } from "../lib/localSpeech";
import { baseIdentity, baseStatus, fakeAudioEnvironment, mockBridge, ok, renderApp } from "./helpers";

const FRAME = 1_600;
// Local voice is ready but NO owner voice is enrolled.
const notEnrolled: IdentityStatus = {
  ...baseIdentity,
  available: true,
  enrolled: false,
  setup_state: "not_enrolled",
  step_up_configured: false,
  speaker_model: "configured",
};
const devStatus: StatusResponse = {
  ...baseStatus,
  voice_input: "configured",
  voice_identity: "configured",
  voice_activation: "on",
  voice_identity_mode: "development_bypass",
};
const reply = (): VoiceResponse => ({
  ...ok,
  speech_id: "reply-ticket",
  transcript: "what phase are we working on",
  forwarded_to_agent: true,
  reply: "Phase 17.",
  speaker: "owner",
  speaker_result: "development_bypass",
  language: "en",
  direction: "ltr",
});

function setup(status: StatusResponse, overrides: Parameters<typeof mockBridge>[0] = {}) {
  const fake = fakeAudioEnvironment();
  const bridge = mockBridge({
    status: vi.fn(async () => status),
    identityStatus: vi.fn(async () => notEnrolled),
    ...overrides,
  });
  const spoken: string[] = [];
  const endings: (() => void)[] = [];
  const speech: LocalSpeechOutput = { speak: (text, _l, onEnd) => { spoken.push(text); endings.push(onEnd); return { stop: () => onEnd() }; } };
  bridge.playSamSpeech.mockImplementation((id: string) => new Promise((resolve) => {
    spoken.push(id);
    endings.push(() => resolve({ ...ok, kind: "local" }));
  }));
  renderApp(bridge, fake.env, speech);
  const say = (frames = 6, turn = false) => act(() => {
    for (let i = 0; i < frames; i++) fake.emit(new Float32Array(FRAME).fill(0.2));
    for (let i = 0; i < (turn ? 11 : 6); i++) fake.emit(new Float32Array(FRAME));
  });
  const finishSpeaking = () => act(() => endings.shift()?.());
  return { fake, bridge, say, spoken, finishSpeaking };
}

const state = () => (document.querySelector(".presence") as HTMLElement | null)?.dataset.state;

describe("Development Voice Test Mode", () => {
  it("listens for Sam without enrollment and shows the test-mode badge", async () => {
    const { fake } = setup(devStatus);
    await waitFor(() => expect(state()).toBe("sleeping"));
    expect(fake.getUserMedia).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Voice test mode")).toBeInTheDocument();
  });

  it("wake -> greeting -> turn -> spoken answer -> follow-up, with no enrollment", async () => {
    const utterance = vi.fn(async () => reply());
    const { bridge, say, spoken, finishSpeaking } = setup(devStatus, {
      voiceWake: vi.fn(async () => ({
        ...ok, wake: true, owner_verified: false, identity_mode: "development_bypass" as const,
        followed: false, speech_id: "greeting-ticket",
      })),
      voiceUtterance: utterance,
    });
    await waitFor(() => expect(state()).toBe("sleeping"));
    say(); // "Sam"
    await waitFor(() => expect(spoken).toEqual(["greeting-ticket"]));
    finishSpeaking();
    await waitFor(() => expect(state()).toBe("attending"));
    say(8, true);
    await waitFor(() => expect(utterance).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(spoken).toEqual(["greeting-ticket", "reply-ticket"]));
    finishSpeaking();
    await waitFor(() => expect(state()).toBe("attending"));
    say(8, true); // follow-up: no "Sam" again
    await waitFor(() => expect(utterance).toHaveBeenCalledTimes(2));
    expect(bridge.voiceWake).toHaveBeenCalledTimes(1);
  });

  it("without test mode the same unenrolled owner is still asked to set up voice", async () => {
    const { fake, bridge } = setup({ ...devStatus, voice_identity_mode: "owner_verified" });
    await screen.findByRole("button", { name: /Set up your voice/i });
    expect(fake.getUserMedia).not.toHaveBeenCalled();
    expect(bridge.voiceWake).not.toHaveBeenCalled();
    expect(screen.queryByText("Voice test mode")).toBeNull();
  });

  it("Action Required: enrollment is not a blocker in test mode, missing models still are", () => {
    const voice = { micDenied: false, needsSetup: false, identity: notEnrolled };
    expect(attentionItems(devStatus, "connected", null, 0, 0, voice).map((i) => i.id)).not.toContain("owner");
    expect(attentionItems({ ...devStatus, voice_identity_mode: "owner_verified" }, "connected", null, 0, 0, voice)
      .map((i) => i.reason_code)).toContain("voice_not_enrolled");
    const missing = { ...voice, identity: { ...notEnrolled, setup_state: "models_missing" as const } };
    expect(attentionItems(devStatus, "connected", null, 0, 0, missing).map((i) => i.reason_code)).toContain("voice_models_missing");
  });
});
