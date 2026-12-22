import { render } from "@testing-library/react";
import { vi } from "vitest";
import { App } from "../App";
import type { SamBridge } from "../bridge/bridge";
import type {
  ImprovementResponse,
  LifeMemoryItem,
  PersonalMemoryResponse,
  AppsStatus,
  ImagesStatus,
  LocalAIStatus,
  RoutingMode,
  LanguageDefault,
  LanguageStatus,
  IdentityStatus,
  VoiceLabResponse,
  OperationResult,
  CareerOverview,
  ProactiveOverview,
  ProfessionalIngestResult,
  ProfessionalProfile,
  ProvidersStatus,
  LibraryResponse,
  StatusResponse,
  SamVoiceStatus,
} from "../bridge/types";
import type { LocalSpeechOutput } from "../lib/localSpeech";
import type { AudioEnvironment } from "../lib/recorder";

export const ok: OperationResult = {
  status: "ok",
  reason_code: null,
  message: null,
  reference_id: null,
  challenge: null,
};

export const readyVoice: SamVoiceStatus = {
  state: "SAM_VOICE_READY", enabled: true, external_approved: false,
  provider: "macos-system", profile: "sam-local-en", voice_name: "Samantha",
  language: "en", external: false, reason_code: null,
};

export const baseStatus: StatusResponse = {
  backend: { status: "ok", service: "Sam", environment: "test" },
  agent: "configured",
  knowledge: "available",
  memory: "available",
  tools: "foundation_ready",
  tool_count: 0,
  server_count: 0,
  voice_input: "not_configured",
  speech_output: "not_configured",
  speech_profiles: [],
  voice_identity: "not_configured",
  persian_tts: "not_configured",
  computer_control: "not_configured",
  coding_agent: "not_configured",
  conversation_history: "session_local",
  memory_storage: "in_process",
  principal_label: "local-user",
};

export const baseIdentity: IdentityStatus = {
  available: false,
  setup_state: "voice_unavailable",
  step_up_configured: false,
  models: { state: "unavailable", bytes_done: 0, bytes_total: 0, reason_code: null },
  enrolled: null,
  mode: "owner_only",
  guest: { active: false, seconds_remaining: 0 },
  last_verification: null,
  speaker_model: "not_configured",
  local_stt: "not_configured",
  persian_tts: "not_configured",
  samples_needed: 3,
  samples_max: 5,
};

export const emptyLibrary: LibraryResponse = {
  status: "ok",
  reason_code: null,
  message: null,
  reference_id: null,
  challenge: null,
  items: [],
  search_mode: "hybrid",
  embedding_model: "multilingual-e5-small (local)",
  embedding_state: "ready",
  processing: "local",
  scope: null,
};

export const baseProviders: ProvidersStatus = {
  available: true,
  providers: [
    {
      provider_id: "openrouter",
      display_name: "OpenRouter",
      state: "not_configured",
      enabled: false,
      cost_class: "paid_api",
      external: true,
      free_tier_data_use: false,
      note: "Connect your OpenRouter account in the local configuration to use hosted models.",
      models: [],
    },
    {
      provider_id: "claude_subscription",
      display_name: "Claude (subscription)",
      state: "available",
      enabled: true,
      cost_class: "subscription_included",
      external: true,
      free_tier_data_use: false,
      note: "Uses your Claude subscription through the local Claude Code app, not Anthropic API billing.",
      models: ["subscription_default"],
    },
    {
      provider_id: "gemini_free",
      display_name: "Gemini (Free Tier)",
      state: "available",
      enabled: true,
      cost_class: "free_tier",
      external: true,
      free_tier_data_use: true,
      note: "External cloud provider (Google). Data leaves this device.",
      models: ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
    },
    {
      provider_id: "openai_api",
      display_name: "OpenAI (API)",
      state: "disabled",
      enabled: false,
      cost_class: "paid_api",
      external: true,
      free_tier_data_use: false,
      note: "Disabled. The OpenAI API is separate paid billing.",
      models: [],
    },
    {
      provider_id: "grok_api",
      display_name: "Grok (xAI API)",
      state: "disabled",
      enabled: false,
      cost_class: "paid_api",
      external: true,
      free_tier_data_use: false,
      note: "Disabled. The xAI API is separate prepaid billing.",
      models: [],
    },
  ],
  preferences: {
    preferred_provider: null,
    allow_free_fallback: true,
    personal_to_free_tier: false,
    private_to_free_tier: false,
    claude_improvement_state: "unknown",
    private_to_claude_when_improvement_enabled: false,
    gemini_attestation: "unknown",
  },
  content: { mode: "permissive", topic_blocklist: [], follow_user_tone: true, private_content_auto_memory: false },
  routing_mode: "auto",
  paid_fallback: "off",
  max_provider_attempts: 2,
};

export const emptyProfessional: ProfessionalProfile = {
  ...ok,
  claims: [],
  publications: [],
  education: [],
  experience: {
    entries: [],
    total_months: 0,
    total_years: 0,
    remainder_months: 0,
    conservative_months: 0,
    excluded_conflicted: 0,
    excluded_incomplete: 0,
    gaps: [],
  },
  conflicts: [],
  gaps: [],
  sources: [],
  counts: {},
};

export const emptyProactive: ProactiveOverview = {
  ...ok,
  tasks: [],
  notifications: [],
  history: [],
  conditions: [
    {
      condition_id: "deadline_approaching",
      label: "deadline",
      required_params: ["date"],
      optional_params: ["lead_hours", "time", "timezone"],
    },
  ],
  limits: {
    min_interval_hours: 1,
    max_tasks: 100,
    max_enabled_tasks: 50,
    max_title_chars: 120,
    max_instruction_chars: 1000,
  },
  live_runs: 0,
  scheduler_enabled: false,
};

export const emptyCareer: CareerOverview = {
  ...ok,
  opportunities: [],
  applications: [],
  contacts: [],
  outreach: [],
  follow_ups: [],
  review_queue: [],
  preferences: null,
  submission_available: false,
  sending_available: false,
};

export const emptyIngest: ProfessionalIngestResult = {
  ...ok,
  source_id: null,
  ingest_status: null,
  claims_created: 0,
  claims_updated: 0,
  claims_skipped_rejected: 0,
  evidence_added: 0,
  conflicts_open: 0,
  candidate_extraction: "off",
  candidates_proposed: 0,
  candidates_accepted: 0,
  candidates_rejected: 0,
  unmapped_skills: 0,
};

export type MockBridge = { [K in keyof SamBridge]: ReturnType<typeof vi.fn> } & SamBridge;

export const appsFixture: AppsStatus = {
  available: true,
  apps: [
    { bundle_id: "com.microsoft.VSCode", name: "Visual Studio Code", state: "allowed" },
    { bundle_id: "com.apple.finder", name: "Finder", state: "not_allowed" },
    { bundle_id: "com.apple.mail", name: "Mail", state: "confirm_required" },
  ],
  places: { Downloads: "/Users/owner/Downloads", "Sam project": "/Users/owner/Projects/Sam" },
  os_permissions: { accessibility: "required", screen_recording: "required", automation: "asked_on_first_use", full_disk_access: "not_requested" },
};

export function lifeItem(overrides: Partial<LifeMemoryItem> = {}): LifeMemoryItem {
  return {
    memory_id: "mem-00000000000000a1",
    domain: "preference",
    kind: "owner_preference",
    kind_label: "Your preference",
    layer: "semantic",
    content: "I prefer concise implementation reports.",
    scope: "global",
    temporal: "current",
    importance: "high",
    confidence: 1,
    evidence_count: 2,
    pinned: false,
    status: "active",
    sensitive: false,
    source: "owner_explicit",
    created_at: "2026-12-21T09:00:00+00:00",
    last_seen_at: "2026-12-21T10:00:00+00:00",
    valid_until: null,
    superseded_by: null,
    ...overrides,
  };
}

export function personalMemoryFixture(items: LifeMemoryItem[] = [lifeItem()]): PersonalMemoryResponse {
  return {
    status: "ok",
    available: true,
    settings: { personal_reflection: "off", temporary: "off", temporary_uses_memory: "on" },
    summary: items.length ? [{ key: "preferences", items: items.slice(0, 3) }] : [],
    items,
    counts: { preference: items.length },
    total: items.length,
  };
}

export function improvementFixture(): ImprovementResponse {
  return {
    status: "ok",
    capabilities: [
      { key: "memory", name: "Personal memory", area: "memory", state: "available", detail: "Learns and recalls owner context locally." },
      { key: "web_research", name: "Web research", area: "research", state: "unavailable", detail: "Sam doesn't browse the web yet." },
    ],
    proposals: [
      {
        proposal_id: "imp-000000000001",
        title: "Improve your Persian voice",
        area: "voice",
        signal: "owner_request",
        status: "proposed",
        security_critical: false,
        updated_at: "2026-12-21T10:00:00+00:00",
      },
    ],
    lessons: [
      {
        lesson_id: "les-bridge-post-body",
        area: "desktop-bridge",
        issue: "A desktop view stayed on 'Loading…'.",
        root_cause: "No JSON body to a POST route.",
        fix: "Send an empty JSON object.",
        regression_tests: "config_tests",
      },
    ],
  };
}

export const imagesFixture: ImagesStatus = {
  available: true,
  on_device: true,
  creative_mode: true,
  runtime: "ready",
  runtime_name: "mflux (MLX)",
  runtime_version: "0.25.0",
  install_step: null,
  install_progress: null,
  install_error: null,
  model: {
    model_id: "z-image-turbo-4bit",
    name: "Z-Image Turbo (4-bit, MLX)",
    version: "Turbo 6B, mflux 4-bit quantization",
    license: "Apache-2.0 (upstream Tongyi-MAI/Z-Image-Turbo)",
    license_note: "Review before commercial use.",
    size_gb: 5.91,
    ram_gb: 8,
    source: "filipstrand/Z-Image-Turbo-mflux-4bit",
    revision: "b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b",
    capabilities: ["text_to_image"],
  },
  resolution: "1024x1024",
  job: "idle",
  job_image_id: null,
  job_seconds: null,
  job_reason: null,
  free_disk_gb: 600,
  images: [
    { image_id: "img-0123456789abcdef", model: "Z-Image Turbo (4-bit, MLX)", width: 1024, height: 1024, created_at: "2026-12-21T10:00:00+00:00", seconds: 31.2, prompt: "A simple blue robot" },
  ],
  saved_to: null,
  message: null,
};

export const localAIFixture: LocalAIStatus = {
  available: true,
  runtime: "running",
  runtime_name: "Ollama",
  runtime_version: "0.40.25",
  install_progress: null,
  mode: "auto",
  on_device: false,
  active_model: "qwen3.5:4b",
  chosen_model: "auto",
  free_disk_gb: 700,
  memory_gb: 24,
  models: [
    { tag: "qwen3.5:4b", display_name: "Qwen 3.5 4B", family: "qwen", size_gb: 4, ram_gb: 5.5, context_tokens: 32768, languages: ["en", "fa"], roles: ["balanced"], state: "installed", progress: null, selected: false, in_use: true },
    { tag: "llama3.1:8b", display_name: "Llama 3.1 8B", family: "llama", size_gb: 4.9, ram_gb: 8, context_tokens: 32768, languages: ["en"], roles: [], state: "not_installed", progress: null, selected: false, in_use: false },
  ],
};

export const languageFixture: LanguageStatus = {
  allowed: ["en", "fa"],
  default_language: "auto",
  allow_temporary: true,
  active_language: "fa",
  temporary_language: null,
  temporary_language_name: null,
};

export const voiceLabFixture: VoiceLabResponse = {
  options: [
    { voice_id: "macos-samantha", language: "en", provider: "macOS", voice: "Samantha", location: "local",
      cost: "local_free", state: "ready", selected: true, in_use: true },
    { voice_id: "tiny-ava-maya", language: "en", provider: "tiny-ava (on this Mac)", voice: "Maya", location: "local",
      cost: "local_free", state: "ready", selected: false, in_use: false },
    { voice_id: "elevenlabs", language: "en", provider: "ElevenLabs", voice: "Premium", location: "cloud",
      cost: "usage", state: "not_configured", selected: false, in_use: false },
    { voice_id: "tiny-ava-mana", language: "fa", provider: "tiny-ava (on this Mac)", voice: "Mana", location: "local",
      cost: "local_free", state: "ready", selected: true, in_use: true },
    { voice_id: "azure-dilara", language: "fa", provider: "Azure AI Speech", voice: "Dilara", location: "cloud",
      cost: "cloud_free_tier", state: "not_configured", selected: false, in_use: false },
  ],
  region: null, regions: ["westeurope", "eastus"], external_approved: false, enabled: true,
  install_state: "idle", attribution: "Powered by tiny-ava (Mehdi Allahyari / OncillaAI), CC BY 4.0",
};

export function mockBridge(overrides: Partial<SamBridge> = {}): MockBridge {
  const base: SamBridge = {
    status: vi.fn(async () => baseStatus),
    chat: vi.fn(async () => ({ ...ok, reply: "Hello from Sam", language: "en" as const, direction: "ltr" as const })),
    knowledgeList: vi.fn(async () => ({ ...ok, resources: [] })),
    knowledgeQuery: vi.fn(async () => ({ ...ok, hits: [] })),
    knowledgeIngest: vi.fn(async () => ({ ...ok, resource: null, duplicate_of: null })),
    knowledgeRemove: vi.fn(async () => ok),
    memorySearch: vi.fn(async () => ({ ...ok, items: [], working: [] })),
    tools: vi.fn(async () => ({ state: "foundation_ready" as const, servers: [], tools: [] })),
    permissions: vi.fn(async () => ({ grants: [] })),
    revokeGrant: vi.fn(async () => ok),
    activity: vi.fn(async () => ({ scope: "current_session" as const, items: [] })),
    decideConfirmation: vi.fn(async (id: string, approved: boolean) => ({
      status: approved ? ("approved" as const) : ("denied" as const),
      confirmation_id: id,
    })),
    endVoiceConversation: vi.fn(async () => ok),
    samVoiceStatus: vi.fn(async () => readyVoice),
    setSamVoice: vi.fn(async (enabled, external_approved, language) => ({
      ...readyVoice, enabled, external_approved, language,
      state: enabled ? "SAM_VOICE_READY" as const : "SAM_VOICE_PERMISSION_REQUIRED" as const,
      reason_code: enabled ? null : "automatic_speech_off",
    })),
    previewSamVoice: vi.fn(async () => ({ ...ok, speech_id: "preview-ticket" })),
    voiceLab: vi.fn(async () => voiceLabFixture),
    chooseLabVoice: vi.fn(async () => voiceLabFixture),
    setLabRegion: vi.fn(async () => voiceLabFixture),
    languageSettings: vi.fn(async () => languageFixture),
    localAI: vi.fn(async () => localAIFixture),
    apps: vi.fn(async () => appsFixture),
    setAppAccess: vi.fn(async () => appsFixture),
    setAppControl: vi.fn(async () => ({ ...appsFixture, control: true })),
    launchApp: vi.fn(async () => ({
      status: "ok" as const,
      reason_code: null,
      message: null,
      reference_id: null,
      challenge: null,
      app_name: "Visual Studio Code",
      confirmation_id: null,
    })),
    setPlace: vi.fn(async () => appsFixture),
    openOsSettings: vi.fn(async () => appsFixture),
    computerControl: vi.fn(async () => ({
      state: "not_requested" as const,
      message: "Sam needs to request computer-control access first.",
      os_version: "27.3",
      targeted_api: true,
      full_override: false,
      targets: [],
      requested_at: null,
      probe: null,
      sam_control_on: false,
      identity: { app_path: null, bundle_id: "app.sam.desktop", signing: "adhoc", stable_signing: false, hardened_runtime: false },
    })),
    testAccess: vi.fn(async () => ({ status: "working" as const, message: "Working." })),
    images: vi.fn(async () => imagesFixture),
    generateImage: vi.fn(async () => ({ ...imagesFixture, job: "running" as const, job_image_id: "img-00000000000000aa", job_seconds: 0 })),
    imageAction: vi.fn(async () => imagesFixture),
    imageData: vi.fn(async (imageId: string) => ({ image_id: imageId, data_url: "data:image/png;base64,iVBORw0KGgo=" })),
    personalMemory: vi.fn(async () => personalMemoryFixture()),
    personalMemoryAction: vi.fn(async () => ({ status: "ok", evidence: [], links: [], report: {} })),
    improvement: vi.fn(async () => improvementFixture()),
    conversations: vi.fn(async (action: string) => ({
      status: "ok",
      threads: [],
      turns: [],
      thread_id: action === "new" ? "f".repeat(32) : null,
      response_style: "concise" as const,
    })),
    installLocalAI: vi.fn(async () => localAIFixture),
    localModel: vi.fn(async () => localAIFixture),
    setLocalMode: vi.fn(async (mode: RoutingMode) => ({ ...localAIFixture, mode, on_device: mode === "local_private" || mode === "offline_only" })),
    testLocalAI: vi.fn(async () => ({ status: "ok" as const, reply: "LOCAL OK", model: "qwen3.5:4b", seconds: 1.1, cloud_calls: 0, reason_code: null })),
    setLanguageSettings: vi.fn(async (d: LanguageDefault, a: boolean) => ({ ...languageFixture, default_language: d, allow_temporary: a })),
    installLabVoice: vi.fn(async () => voiceLabFixture),
    previewLabVoice: vi.fn(async () => ({ ...ok, speech_id: "lab-ticket" })),
    playSamSpeech: vi.fn(async () => ({ ...ok, kind: "local" as const, audio_base64: null, audio_format: null, byte_length: null })),
    stopSamSpeech: vi.fn(async () => undefined),
    voiceUtterance: vi.fn(async () => ({
      ...ok,
      transcript: null,
      forwarded_to_agent: false,
      reply: null,
      speaker: null,
      speaker_result: null,
      language: null,
      direction: null,
    })),
    voiceWake: vi.fn(async () => ({ ...ok, wake: false, followed: false })),
    setVoiceActivation: vi.fn(async (enabled: boolean) => ({
      ...ok,
      voice_activation: enabled ? ("on" as const) : ("off" as const),
    })),
    speak: vi.fn(async () => ({
      ...ok,
      audio_base64: null,
      audio_format: null,
      byte_length: null,
    })),
    identityStatus: vi.fn(async () => baseIdentity),
    identityEnrollBegin: vi.fn(async () => ({ ...ok, session_id: "enroll-1", samples_needed: 3 })),
    installVoiceComponents: vi.fn(async () => ({
      ...ok,
      models: { state: "installing" as const, bytes_done: 0, bytes_total: 100, reason_code: null },
    })),
    ownerSetup: vi.fn(async () => ({ ...ok, session_id: "enroll-1", samples_needed: 3 })),
    restartBackend: vi.fn(async () => ({ status: "ok" })),
    identityEnrollSample: vi.fn(async () => ({ ...ok, accepted: true, sample_count: 1, samples_needed: 3 })),
    identityEnrollComplete: vi.fn(async () => ok),
    identityEnrollCancel: vi.fn(async () => ok),
    identityDelete: vi.fn(async () => ok),
    guestChallenge: vi.fn(async () => ({
      ...ok,
      challenge_id: "ch-1",
      text_en: "Please say: 7 4 9 2 blue",
      text_fa: "بگویید: 7 4 9 2 آبی",
      expires_in_seconds: 60,
    })),
    guestStart: vi.fn(async () => ok),
    guestEnd: vi.fn(async () => ok),
    providersStatus: vi.fn(async () => baseProviders),
    setProviderPreferences: vi.fn(async () => baseProviders),
    setReasoningMode: vi.fn(async () => baseProviders),
    voiceStream: vi.fn(async () => ({ ...ok, speech_ids: [], done: true })),
    libraryList: vi.fn(async () => emptyLibrary),
    libraryImport: vi.fn(async () => ({ ...ok, job_id: "a".repeat(32), state: "parsing", resource_id: null, duplicate_of: null })),
    libraryCancel: vi.fn(async () => ok),
    libraryDismiss: vi.fn(async () => ok),
    libraryDetail: vi.fn(async () => ({ ...ok, item: null, author: null, language: null, source: null, preview: [] })),
    librarySearch: vi.fn(async () => ({ ...ok, hits: [] })),
    libraryReindex: vi.fn(async () => ok),
    libraryFocus: vi.fn(async (ids: string[] | null) => ({ ...emptyLibrary, scope: ids })),
    libraryInstallSearch: vi.fn(async () => emptyLibrary),
    professionalProfile: vi.fn(async () => emptyProfessional),
    professionalIngest: vi.fn(async () => ({ ...emptyIngest, ingest_status: "ingested" })),
    proactiveOverview: vi.fn(async () => emptyProactive),
    careerOverview: vi.fn(async () => emptyCareer),
    careerOpportunity: vi.fn(async () => ({ ...ok, item_id: "op_1", state: null })),
    careerFit: vi.fn(async () => ({ ...ok, requirements: [], alignment_status: null, alignment: [] })),
    careerDraft: vi.fn(async () => ({ ...ok, item_id: "ap_1", state: "drafting" })),
    careerSubmit: vi.fn(async () => ({ ...ok, item_id: "ap_1", state: null })),
    careerContact: vi.fn(async () => ({ ...ok, item_id: "ct_1", state: null })),
    careerOutreach: vi.fn(async () => ({ ...ok, item_id: "or_1", state: "draft" })),
    careerSend: vi.fn(async () => ({ ...ok, item_id: "or_1", state: null })),
    careerPreferences: vi.fn(async () => ({ ...ok, item_id: null, state: null })),
    proactiveCreate: vi.fn(async () => ({ ...ok, task: null })),
    proactiveUpdate: vi.fn(async () => ({ ...ok, task: null })),
    proactiveDelete: vi.fn(async () => ok),
    proactiveRun: vi.fn(async () => ok),
    proactiveNotification: vi.fn(async () => ok),
    proactiveScheduler: vi.fn(async (enabled: boolean) => ({ ...ok, scheduler_enabled: enabled })),
    professionalReview: vi.fn(async () => ok),
    professionalRemove: vi.fn(async () => ok),
    professionalQuery: vi.fn(async (mode: "search" | "evidence_for") => ({
      ...ok,
      mode,
      claims: [],
      requirement: null,
    })),
  };
  return { ...base, ...overrides } as MockBridge;
}

export function renderApp(
  bridge: SamBridge,
  audioEnvironment?: AudioEnvironment | null,
  speech?: LocalSpeechOutput | null,
) {
  return render(<App bridge={bridge} audioEnvironment={audioEnvironment} speech={speech} />);
}

export function fakeAudioEnvironment() {
  const track = { stop: vi.fn() };
  const stream = { getTracks: () => [track] } as unknown as MediaStream;
  let handler: ((event: { inputBuffer: { getChannelData: () => Float32Array } }) => void) | null = null;
  let speechFrame: ((frame: Float32Array, probability: number) => void) | null = null;
  let speechPaused = false;
  const processor = {
    connect: vi.fn(),
    disconnect: vi.fn(),
    set onaudioprocess(value: typeof handler) {
      handler = value;
    },
    get onaudioprocess() {
      return handler;
    },
  };
  const source = { connect: vi.fn(), disconnect: vi.fn() };
  const context = {
    sampleRate: 16_000,
    destination: {},
    createMediaStreamSource: vi.fn(() => source),
    createScriptProcessor: vi.fn(() => processor),
    close: vi.fn(async () => undefined),
  } as unknown as AudioContext;
  const getUserMedia = vi.fn(async () => stream);
  const env: AudioEnvironment = {
    getUserMedia,
    createContext: () => context,
    createSpeechInput: async (_context, _stream, onFrame) => {
      speechFrame = onFrame;
      speechPaused = false;
      return {
        pause: () => { speechPaused = true; },
        resume: () => { speechPaused = false; },
        stop: () => { speechFrame = null; },
      };
    },
  };
  return {
    env,
    track,
    getUserMedia,
    processor,
    context,
    emit(samples: Float32Array, probability?: number) {
      handler?.({ inputBuffer: { getChannelData: () => samples } });
      if (!speechPaused && speechFrame) {
        // Neural capture uses 512-sample frames; Recorder retains the original
        // native buffer above, including fixtures for other sample rates.
        for (let offset = 0; offset < samples.length && !speechPaused && speechFrame; offset += 512) {
          const frame = samples.subarray(offset, offset + 512);
          const level = Math.sqrt(frame.reduce((sum, sample) => sum + sample * sample, 0) / frame.length);
          speechFrame(frame, probability ?? (level > 0.012 ? 0.99 : 0.01));
        }
      }
    },
  };
}
