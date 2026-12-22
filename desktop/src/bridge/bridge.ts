import type {
  ImprovementResponse,
  PersonalMemoryActionRequest,
  PersonalMemoryActionResponse,
  PersonalMemoryResponse,
  ImageAction,
  ImageData,
  ImageResolution,
  ImagesStatus,
  AppAccessChoice,
  AppActionResponse,
  AppsStatus,
  ComputerControlChange,
  ComputerControlStatus,
  OSPermission,
  LocalAIStatus,
  LocalModelTag,
  LocalTestResult,
  RoutingMode,
  LanguageDefault,
  LanguageStatus,
  ActivityResponse,
  ResponseLanguage,
  ChallengeResponse,
  ChatResponse,
  DecisionResponse,
  EnrollBeginResponse,
  EnrollProgressResponse,
  IdentityStatus,
  ChatPrivacy,
  ProfessionalIngestResult,
  ProfessionalPrivacy,
  ProfessionalProfile,
  ProfessionalQueryResult,
  ProfessionalReviewInput,
  ProfessionalSourceType,
  CareerContactInput,
  CareerDraftInput,
  CareerFit,
  CareerItemResult,
  CareerOpportunityInput,
  CareerOutreachInput,
  CareerOverview,
  CareerPreferencesInput,
  ProactiveCreateInput,
  ProactiveOverview,
  ProactiveSchedulerResult,
  ProactiveTaskResult,
  ProactiveUpdateInput,
  ProviderPreferencesInput,
  ProvidersStatus,
  LanguageChoice,
  KnowledgeIngestResponse,
  KnowledgeListResponse,
  KnowledgeQueryResponse,
  MemoryResponse,
  OperationResult,
  PermissionsResponse,
  ResourceKind,
  SpeakResponse,
  StatusResponse,
  ToolsResponse,
  VoiceActivationResponse,
  VoiceComponentsInstallResponse,
  VoiceResponse,
  VoiceWakeResponse,
  SamVoiceStatus,
  SamVoiceOptions,
  SpeechTicketResponse,
  SpeechPlaybackResponse,
  LibraryDetailResponse,
  LibraryFileType,
  LibraryImportResponse,
  LibraryResponse,
  LibrarySearchResponse,
  ReasoningMode,
  VoiceStreamResponse,
  LabLanguage,
  VoiceLabResponse,
  AccessTestResult,
  AccessTestTarget,
  ConversationAction,
  ConversationsResponse,
  ResponseStyle,
} from "./types";

/**
 * The ONLY way the UI reaches Sam. Every method is a fixed, typed operation.
 * There is deliberately no `request(url)`, `invoke(command)`, `fetch`,
 * `runShell` or `readFile`; and no method accepts a principal, scope, risk,
 * permission decision, endpoint, model, voice reference or API key.
 */
export interface SamBridge {
  status(): Promise<StatusResponse>;
  /** ``threadId``: the History thread (continuity); a lookup handle only. */
  chat(message: string, language?: LanguageChoice, privacy?: ChatPrivacy, threadId?: string): Promise<ChatResponse>;
  knowledgeList(): Promise<KnowledgeListResponse>;
  knowledgeQuery(query: string): Promise<KnowledgeQueryResponse>;
  knowledgeIngest(input: {
    name: string;
    resourceType: ResourceKind;
    contentBase64: string;
    confirmationId?: string;
  }): Promise<KnowledgeIngestResponse>;
  knowledgeRemove(
    resourceId: string,
    confirmationId?: string,
  ): Promise<OperationResult>;
  memorySearch(text?: string): Promise<MemoryResponse>;
  tools(): Promise<ToolsResponse>;
  permissions(): Promise<PermissionsResponse>;
  revokeGrant(grantId: string): Promise<OperationResult>;
  activity(): Promise<ActivityResponse>;
  decideConfirmation(
    confirmationId: string,
    approved: boolean,
    stepUp?: string,
  ): Promise<DecisionResponse>;
  voiceUtterance(
    audioBase64: string,
    confirmationId?: string,
    language?: LanguageChoice,
    /** A hands-free conversation turn (a stop phrase ends it, unsent). */
    handsFree?: boolean,
    /** Context only: the recording must still independently verify its owner. */
    conversationId?: string,
    /** A fresh random id: Sam speaks phrases while it is still thinking. */
    streamId?: string,
    /** The History thread this turn belongs to (continuity across sleep). */
    threadId?: string,
  ): Promise<VoiceResponse>;
  /** Speech tickets produced so far for a streamed reply. */
  voiceStream(streamId: string, after: number): Promise<VoiceStreamResponse>;
  /** Erase temporary context; omission also cancels an in-flight first turn. */
  endVoiceConversation(conversationId?: string, threadId?: string): Promise<OperationResult>;
  /** History threads and the owner's response style (continuity). */
  conversations(action: ConversationAction, threadId?: string, value?: ResponseStyle): Promise<ConversationsResponse>;
  /** Is this short speech segment Sam's name? LOCAL recognizer; one bit back. */
  voiceWake(audioBase64: string, language?: ResponseLanguage): Promise<VoiceWakeResponse>;
  samVoiceStatus(language: ResponseLanguage): Promise<SamVoiceStatus>;
  setSamVoice(
    enabled: boolean,
    externalApproved: boolean,
    language: ResponseLanguage,
    options?: SamVoiceOptions,
  ): Promise<SamVoiceStatus>;
  previewSamVoice(language: ResponseLanguage): Promise<SpeechTicketResponse>;
  /** Voice Lab: Sam's fixed voice catalog with honest cost/state labels. */
  voiceLab(): Promise<VoiceLabResponse>;
  /** Owner choice of the voice for one language (closed catalog). */
  chooseLabVoice(language: LabLanguage, voiceId: string): Promise<VoiceLabResponse>;
  setLabRegion(region: string): Promise<VoiceLabResponse>;
  /** Owner-started install of the verified on-device voice. */
  installLabVoice(): Promise<VoiceLabResponse>;
  /** The same fixed phrase in one exact voice. */
  previewLabVoice(language: LabLanguage, voiceId: string): Promise<SpeechTicketResponse>;
  languageSettings(): Promise<LanguageStatus>;
  localAI(): Promise<LocalAIStatus>;
  installLocalAI(): Promise<LocalAIStatus>;
  localModel(action: "install" | "remove" | "default", tag: LocalModelTag): Promise<LocalAIStatus>;
  setLocalMode(mode: RoutingMode): Promise<LocalAIStatus>;
  testLocalAI(): Promise<LocalTestResult>;
  apps(): Promise<AppsStatus>;
  setAppAccess(bundleId: string, access: AppAccessChoice): Promise<AppsStatus>;
  /** Open one app, or retry ONE pending app action by its confirmation id. */
  launchApp(bundleId: string | null, confirmationId?: string): Promise<AppActionResponse>;
  setPlace(name: string, path: string | null): Promise<AppsStatus>;
  setAppControl(change: { control?: boolean; powerUser?: boolean; webResearch?: boolean }): Promise<AppsStatus>;
  openOsSettings(permission: OSPermission): Promise<AppsStatus>;
  /** macOS 27.3 System & App Protection Override onboarding: asks macOS or
   * reads state. Never grants anything. */
  computerControl(change: ComputerControlChange): Promise<ComputerControlStatus>;
  /** "Test": a read-only check of one app or macOS permission. */
  testAccess(target: AccessTestTarget): Promise<AccessTestResult>;
  /** Create → Image: Local Creative Mode, the pinned model and the gallery. */
  images(): Promise<ImagesStatus>;
  generateImage(prompt: string, resolution?: ImageResolution, regenerateOf?: string): Promise<ImagesStatus>;
  imageAction(action: ImageAction, imageId?: string): Promise<ImagesStatus>;
  imageData(imageId: string): Promise<ImageData>;
  /** Memory & Personalization (owner only; the model has no such route). */
  personalMemory(query?: string, includeArchived?: boolean): Promise<PersonalMemoryResponse>;
  personalMemoryAction(request: PersonalMemoryActionRequest): Promise<PersonalMemoryActionResponse>;
  /** Sam's capability catalog, improvement proposals and engineering lessons. */
  improvement(): Promise<ImprovementResponse>;
  setLanguageSettings(defaultLanguage: LanguageDefault, extraOnRequest: boolean): Promise<LanguageStatus>;
  playSamSpeech(speechId: string): Promise<SpeechPlaybackResponse>;
  stopSamSpeech(speechId: string): Promise<void>;
  /** The owner-only hands-free switch (refused in Guest Mode). */
  setVoiceActivation(enabled: boolean): Promise<VoiceActivationResponse>;
  speak(input: {
    text: string;
    voiceProfile: string;
    /** Language of the text; the backend refuses a voice that can't speak it. */
    language?: ResponseLanguage;
    confirmationId?: string;
  }): Promise<SpeakResponse>;

  // Owner voice identity & Guest Mode. Identity is an authentication signal
  // only: none of these can grant a permission or answer a confirmation, and
  // none accepts a principal, an "owner" flag or a capability.
  identityStatus(): Promise<IdentityStatus>;
  identityEnrollBegin(input: {
    stepUp: string;
    reEnroll: boolean;
  }): Promise<EnrollBeginResponse>;
  /** The owner explicitly installs Sam's pinned local voice models. */
  installVoiceComponents(): Promise<VoiceComponentsInstallResponse>;
  /**
   * First-time owner security: the chosen step-up secret (and its
   * confirmation) goes to the backend once, which keeps it only in the macOS
   * Keychain and begins enrollment. Callers must not retain the values.
   */
  ownerSetup(input: { stepUp: string; confirm: string }): Promise<EnrollBeginResponse>;
  /** Restart Sam's own backend so newly installed voice components load. */
  restartBackend(): Promise<{ status: string }>;
  identityEnrollSample(
    sessionId: string,
    audioBase64: string,
  ): Promise<EnrollProgressResponse>;
  identityEnrollComplete(sessionId: string): Promise<OperationResult>;
  identityEnrollCancel(sessionId: string): Promise<OperationResult>;
  identityDelete(stepUp: string): Promise<OperationResult>;
  guestChallenge(): Promise<ChallengeResponse>;
  guestStart(input: {
    challengeId: string;
    audioBase64: string;
    stepUp: string;
    minutes: number;
  }): Promise<OperationResult>;
  guestEnd(): Promise<OperationResult>;

  // AI providers, routing and privacy. Read-only status plus the owner's own
  // preferences: nothing here can enable a paid provider or carry a credential.
  providersStatus(): Promise<ProvidersStatus>;
  /** The owner's reasoning mode. Only Sam's three named modes; never a model id. */
  setReasoningMode(mode: ReasoningMode): Promise<ProvidersStatus>;

  // Knowledge Library: documents processed and searched LOCALLY. Removing or
  // replacing a document is confirmed by the Permission Engine.
  libraryList(): Promise<LibraryResponse>;
  libraryImport(input: {
    name: string;
    resourceType: LibraryFileType;
    contentBase64: string;
    replaces?: string;
    confirmationId?: string;
  }): Promise<LibraryImportResponse>;
  libraryCancel(jobId: string): Promise<OperationResult>;
  libraryDismiss(jobId: string): Promise<OperationResult>;
  libraryDetail(resourceId: string): Promise<LibraryDetailResponse>;
  librarySearch(query: string, resourceIds?: string[]): Promise<LibrarySearchResponse>;
  libraryReindex(resourceId: string): Promise<OperationResult>;
  libraryFocus(resourceIds: string[] | null): Promise<LibraryResponse>;
  libraryInstallSearch(): Promise<LibraryResponse>;
  setProviderPreferences(input: ProviderPreferencesInput): Promise<ProvidersStatus>;

  // Professional Intelligence: the owner's evidence-backed professional profile.
  // The owner selects a file's bytes, a source type and a privacy class; nothing
  // here accepts a path, a verification state, an identity or a decision.
  professionalProfile(): Promise<ProfessionalProfile>;
  professionalIngest(input: {
    name: string;
    sourceType: ProfessionalSourceType;
    privacyClass: ProfessionalPrivacy;
    resourceType: ResourceKind;
    contentBase64: string;
    useCandidates: boolean;
  }): Promise<ProfessionalIngestResult>;
  professionalReview(input: ProfessionalReviewInput): Promise<OperationResult>;
  professionalRemove(sourceId: string, confirmationId?: string): Promise<OperationResult>;
  professionalQuery(mode: "search" | "evidence_for", text: string): Promise<ProfessionalQueryResult>;

  // Proactive Agent (Automations): the owner's own reminders, summaries and
  // condition watches, plus the in-app notification inbox. Nothing here accepts
  // a command, code, a provider, a permission or a confirmation for a future
  // run, and a notification's suggested action is never executed.
  proactiveOverview(): Promise<ProactiveOverview>;
  proactiveCreate(input: ProactiveCreateInput): Promise<ProactiveTaskResult>;
  proactiveUpdate(input: ProactiveUpdateInput): Promise<ProactiveTaskResult>;
  proactiveDelete(taskId: string, confirmationId?: string): Promise<OperationResult>;
  proactiveRun(taskId: string): Promise<OperationResult>;
  proactiveNotification(notificationId: string, action: "read" | "dismiss"): Promise<OperationResult>;
  /** The owner's switch for background scheduling. Turning it on grants nothing. */
  /** ``remember`` keeps scheduling on across restarts (owner choice, default off). */
  proactiveScheduler(enabled: boolean, remember?: boolean): Promise<ProactiveSchedulerResult>;

  // Career & PhD Agent: review first. Sam discovers, analyses and drafts
  // locally. Submitting and sending are separate, confirmed commands bound to
  // the exact package or message; nothing here takes a path, a principal, a
  // permission or an application state.
  careerOverview(): Promise<CareerOverview>;
  careerOpportunity(input: CareerOpportunityInput): Promise<CareerItemResult>;
  careerFit(opportunityId: string, contactId?: string): Promise<CareerFit>;
  careerDraft(input: CareerDraftInput): Promise<CareerItemResult>;
  careerSubmit(draftId: string, confirmationId?: string): Promise<CareerItemResult>;
  careerContact(input: CareerContactInput): Promise<CareerItemResult>;
  careerOutreach(input: CareerOutreachInput): Promise<CareerItemResult>;
  careerSend(outreachId: string, confirmationId?: string, emailConfirmationId?: string): Promise<CareerItemResult>;
  careerPreferences(input: CareerPreferencesInput): Promise<CareerItemResult>;
}

/** A failure the UI may show. Contains no backend body, path or secret. */
export class BridgeError extends Error {
  readonly code: string;
  readonly referenceId: string | null;
  constructor(code: string, message: string, referenceId: string | null = null) {
    super(message);
    this.name = "BridgeError";
    this.code = code;
    this.referenceId = referenceId;
  }
}

export const SAFE_ERROR_MESSAGES: Record<string, string> = {
  starting: "Sam is starting.",
  unavailable: "Sam's backend isn't reachable.",
  timeout: "Sam's backend took too long to respond.",
  unauthorized: "The desktop app couldn't authenticate with Sam's backend.",
  not_configured: "The desktop bridge isn't configured.",
  step_up_unavailable:
    "Critical actions can't be approved from this window. Nothing was changed.",
  step_up_failed: "That step-up secret wasn't accepted.",
  step_up_locked: "Too many wrong attempts. The request was denied.",
  guest_mode_active: "Guest Mode is active. End Guest Mode to use this.",
  too_large: "That is too large to send.",
  invalid: "That request was not valid.",
  failed: "Something went wrong.",
};

export function toBridgeError(value: unknown): BridgeError {
  if (value instanceof BridgeError) return value;
  const raw = typeof value === "string" ? value : "";
  const code = raw in SAFE_ERROR_MESSAGES ? raw : "failed";
  return new BridgeError(code, SAFE_ERROR_MESSAGES[code] ?? "Something went wrong.");
}
