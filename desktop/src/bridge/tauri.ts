import { invoke, isTauri } from "@tauri-apps/api/core";
import { toBridgeError, type SamBridge } from "./bridge";
import type { ResponseLanguage } from "./types";

/** Fixed local speech commands preserve their small native outcome vocabulary;
 * provider speech continues through the separate permission-aware bridge. */
export const isNativeSpeechRuntime = (): boolean => isTauri();
export const speakNative = (speechId: string, text: string, language: ResponseLanguage): Promise<void> =>
  invoke("sam_local_speak", { speechId, text, language });
export const stopNativeSpeech = (speechId: string): Promise<void> =>
  invoke("sam_local_stop", { speechId });

/**
 * Production bridge. Each call is one *named* Tauri command implemented in
 * Rust with a fixed loopback destination. The webview never sees the backend
 * URL or the bridge token, and cannot choose either.
 */
async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  try {
    return (await invoke<T>(command, args)) as T;
  } catch (error) {
    throw toBridgeError(error);
  }
}

export const tauriBridge: SamBridge = {
  status: () => call("sam_status"),
  chat: (message, language, privacy, threadId) =>
    call("sam_chat", {
      message,
      language: language ?? "auto",
      privacy: privacy ?? "normal",
      threadId: threadId ?? null,
    }),
  knowledgeList: () => call("sam_knowledge_list"),
  knowledgeQuery: (query) => call("sam_knowledge_query", { query }),
  knowledgeIngest: ({ name, resourceType, contentBase64, confirmationId }) =>
    call("sam_knowledge_ingest", {
      name,
      resourceType,
      contentBase64,
      confirmationId: confirmationId ?? null,
    }),
  knowledgeRemove: (resourceId, confirmationId) =>
    call("sam_knowledge_remove", {
      resourceId,
      confirmationId: confirmationId ?? null,
    }),
  memorySearch: (text) => call("sam_memory_search", { text: text ?? null }),
  tools: () => call("sam_tools"),
  permissions: () => call("sam_permissions"),
  revokeGrant: (grantId) => call("sam_revoke_grant", { grantId }),
  activity: () => call("sam_activity"),
  decideConfirmation: (confirmationId, approved, stepUp) =>
    call("sam_decide_confirmation", { confirmationId, approved, stepUp: stepUp ?? null }),
  voiceUtterance: (audioBase64, confirmationId, language, handsFree, conversationId, streamId, threadId) =>
    call("sam_voice_utterance", {
      audioBase64,
      confirmationId: confirmationId ?? null,
      language: language ?? "auto",
      handsFree: handsFree ?? false,
      conversationId: conversationId ?? null,
      streamId: streamId ?? null,
      threadId: threadId ?? null,
    }),
  voiceStream: (streamId, after) => call("sam_voice_stream", { streamId, after }),
  setReasoningMode: (mode) => call("sam_models_mode", { mode }),
  libraryList: () => call("sam_library_list"),
  libraryImport: ({ name, resourceType, contentBase64, replaces, confirmationId }) =>
    call("sam_library_import", {
      name,
      resourceType,
      contentBase64,
      replaces: replaces ?? null,
      confirmationId: confirmationId ?? null,
    }),
  libraryCancel: (jobId) => call("sam_library_cancel", { jobId }),
  libraryDismiss: (jobId) => call("sam_library_dismiss", { jobId }),
  libraryDetail: (resourceId) => call("sam_library_detail", { resourceId }),
  librarySearch: (query, resourceIds) =>
    call("sam_library_search", { query, resourceIds: resourceIds ?? null }),
  libraryReindex: (resourceId) => call("sam_library_reindex", { resourceId }),
  libraryFocus: (resourceIds) => call("sam_library_scope", { resourceIds }),
  libraryInstallSearch: () => call("sam_library_install_model"),
  endVoiceConversation: (conversationId, threadId) =>
    call("sam_voice_conversation_end", { conversationId: conversationId ?? null, threadId: threadId ?? null }),
  conversations: (action, threadId, value) =>
    call("sam_conversations", { action, threadId: threadId ?? null, value: value ?? null }),
  voiceWake: (audioBase64, language = "en") => call("sam_voice_wake", { audioBase64, language }),
  samVoiceStatus: (language) => call("sam_speech_status", { language }),
  setSamVoice: (enabled, externalApproved, language, options) =>
    call("sam_speech_settings", {
      enabled,
      externalApproved,
      language,
      provider: options?.provider ?? null,
      rate: options?.rate ?? null,
    }),
  previewSamVoice: (language) => call("sam_speech_preview", { language }),
  voiceLab: () => call("sam_voice_lab"),
  chooseLabVoice: (language, voiceId) => call("sam_voice_lab_choose", { language, voiceId }),
  setLabRegion: (region) => call("sam_voice_lab_region", { region }),
  installLabVoice: () => call("sam_voice_lab_install"),
  previewLabVoice: (language, voiceId) => call("sam_voice_lab_preview", { language, voiceId }),
  languageSettings: () => call("sam_language_settings"),
  localAI: () => call("sam_local_ai"),
  installLocalAI: () => call("sam_local_ai_install"),
  localModel: (action, tag) => call("sam_local_ai_model", { action, tag }),
  setLocalMode: (mode) => call("sam_local_ai_mode", { mode }),
  testLocalAI: () => call("sam_local_ai_test"),
  apps: () => call("sam_apps"),
  setAppAccess: (bundleId, access) => call("sam_apps_access", { bundleId, access }),
  launchApp: (bundleId, confirmationId) =>
    call("sam_apps_launch", { bundleId, confirmationId: confirmationId ?? null }),
  setPlace: (name, path) => call("sam_apps_place", { name, path }),
  setAppControl: (change) =>
    call("sam_apps_control", {
      control: change.control ?? null,
      powerUser: change.powerUser ?? null,
      webResearch: change.webResearch ?? null,
    }),
  openOsSettings: (permission) => call("sam_apps_os_settings", { permission }),
  computerControl: (change) =>
    call("sam_apps_computer_control", {
      action: change.action,
      targets: change.targets ?? [],
      everything: change.everything ?? false,
      acknowledged: change.acknowledged ?? false,
    }),
  testAccess: (target) => call("sam_apps_test", { target }),
  images: () => call("sam_images"),
  generateImage: (prompt, resolution, regenerateOf) =>
    call("sam_images_generate", { prompt, resolution: resolution ?? null, regenerateOf: regenerateOf ?? null }),
  imageAction: (action, imageId) => call("sam_images_action", { action, imageId: imageId ?? null }),
  imageData: (imageId) => call("sam_images_data", { imageId }),
  personalMemory: (query, includeArchived) => call("sam_memory_personal", { query, includeArchived }),
  personalMemoryAction: ({ action, memoryId, content, scope, domain, key, value, confirm }) =>
    call("sam_memory_personal_action", { action, memoryId, content, appliesTo: scope, domain, key, value, confirm }),
  improvement: () => call("sam_improvement"),
  setLanguageSettings: (defaultLanguage, allowTemporary) =>
    call("sam_language_set", { defaultLanguage, allowTemporary }),
  playSamSpeech: (speechId) => call("sam_speech_play", { speechId }),
  stopSamSpeech: (speechId) => call("sam_local_stop", { speechId }),
  setVoiceActivation: (enabled) => call("sam_voice_activation", { enabled }),
  speak: ({ text, voiceProfile, language, confirmationId }) =>
    call("sam_speak", {
      text,
      voiceProfile,
      language: language ?? null,
      confirmationId: confirmationId ?? null,
    }),
  identityStatus: () => call("sam_identity_status"),
  identityEnrollBegin: ({ stepUp, reEnroll }) =>
    call("sam_identity_enroll_begin", { stepUp, reEnroll }),
  installVoiceComponents: () => call("sam_voice_models_install"),
  ownerSetup: ({ stepUp, confirm }) => call("sam_owner_setup", { stepUp, confirm }),
  restartBackend: () => call("sam_restart_backend"),
  identityEnrollSample: (sessionId, audioBase64) =>
    call("sam_identity_enroll_sample", { sessionId, audioBase64 }),
  identityEnrollComplete: (sessionId) =>
    call("sam_identity_enroll_complete", { sessionId }),
  identityEnrollCancel: (sessionId) => call("sam_identity_enroll_cancel", { sessionId }),
  identityDelete: (stepUp) => call("sam_identity_delete", { stepUp }),
  guestChallenge: () => call("sam_guest_challenge"),
  guestStart: ({ challengeId, audioBase64, stepUp, minutes }) =>
    call("sam_guest_start", { challengeId, audioBase64, stepUp, minutes }),
  guestEnd: () => call("sam_guest_end"),
  providersStatus: () => call("sam_models_status"),
  setProviderPreferences: (input) =>
    call("sam_models_preferences", {
      preferredProvider: input.preferred_provider,
      allowFreeFallback: input.allow_free_fallback,
      personalToFreeTier: input.personal_to_free_tier,
      privateToFreeTier: input.private_to_free_tier,
      claudeImprovementState: input.claude_improvement_state,
      privateToClaudeWhenImprovementEnabled: input.private_to_claude_when_improvement_enabled,
      geminiAttestation: input.gemini_attestation,
      topicBlocklist: input.topic_blocklist,
      stepUp: input.stepUp ?? null,
    }),
  professionalProfile: () => call("sam_professional_profile"),
  professionalIngest: ({ name, sourceType, privacyClass, resourceType, contentBase64, useCandidates }) =>
    call("sam_professional_ingest", {
      name,
      sourceType,
      privacyClass,
      resourceType,
      contentBase64,
      useCandidates,
    }),
  professionalReview: (input) =>
    call("sam_professional_review", {
      action: input.action,
      claimId: input.claimId ?? null,
      conflictId: input.conflictId ?? null,
      optionId: input.optionId ?? null,
      sourceId: input.sourceId ?? null,
      privacyClass: input.privacyClass ?? null,
    }),
  professionalRemove: (sourceId, confirmationId) =>
    call("sam_professional_remove", { sourceId, confirmationId: confirmationId ?? null }),
  professionalQuery: (mode, text) => call("sam_professional_query", { mode, text }),
  proactiveOverview: () => call("sam_proactive_overview"),
  proactiveCreate: (input) =>
    call("sam_proactive_create", {
      title: input.title,
      taskType: input.taskType,
      timingMode: input.timingMode,
      action: input.action,
      schedule: input.schedule,
      conditionId: input.conditionId,
      conditionParams: input.conditionParams,
      semantics: input.semantics,
      instruction: input.instruction,
      privacyClass: input.privacyClass,
      notificationLevel: input.notificationLevel,
      proposedAction: input.proposedAction,
      cooldownHours: input.cooldownHours,
      enabled: input.enabled,
    }),
  proactiveUpdate: (input) =>
    call("sam_proactive_update", {
      taskId: input.taskId,
      enabled: input.enabled ?? null,
      title: input.title ?? null,
      schedule: input.schedule ?? null,
      instruction: input.instruction ?? null,
      privacyClass: input.privacyClass ?? null,
      notificationLevel: input.notificationLevel ?? null,
      cooldownHours: input.cooldownHours ?? null,
    }),
  proactiveDelete: (taskId, confirmationId) =>
    call("sam_proactive_delete", { taskId, confirmationId: confirmationId ?? null }),
  proactiveRun: (taskId) => call("sam_proactive_run", { taskId }),
  proactiveNotification: (notificationId, action) =>
    call("sam_proactive_notification", { notificationId, action }),
  proactiveScheduler: (enabled, remember) =>
    call("sam_proactive_scheduler", remember === undefined ? { enabled } : { enabled, remember }),
  careerOverview: () => call("sam_career_overview"),
  careerOpportunity: (input) =>
    call("sam_career_opportunity", {
      action: input.action,
      opportunityId: input.opportunityId ?? null,
      draftId: input.draftId ?? null,
      text: input.text ?? null,
      url: input.url ?? null,
      sourceKind: input.sourceKind ?? null,
      opportunityType: input.opportunityType ?? null,
      applicationUrl: input.applicationUrl ?? null,
      externalId: input.externalId ?? null,
    }),
  careerFit: (opportunityId, contactId) => call("sam_career_fit", { opportunityId, contactId: contactId ?? null }),
  careerDraft: (input) =>
    call("sam_career_draft", {
      action: input.action,
      opportunityId: input.opportunityId ?? null,
      draftId: input.draftId ?? null,
      documentId: input.documentId ?? null,
      questionId: input.questionId ?? null,
      text: input.text ?? null,
      questions: input.questions ?? [],
      lines: input.lines ?? [],
      motivation: input.motivation ?? null,
      direction: input.direction ?? null,
      confirmationId: input.confirmationId ?? null,
    }),
  careerSubmit: (draftId, confirmationId) =>
    call("sam_career_submit", { draftId, confirmationId: confirmationId ?? null }),
  careerContact: (input) =>
    call("sam_career_contact", {
      name: input.name,
      role: input.role,
      organization: input.organization,
      sourceKind: input.sourceKind,
      url: input.url,
      quote: input.quote,
      email: input.email ?? null,
      opportunityId: input.opportunityId ?? null,
      researchTopics: input.researchTopics ?? [],
    }),
  careerOutreach: (input) =>
    call("sam_career_outreach", {
      action: input.action,
      outreachId: input.outreachId ?? null,
      contactId: input.contactId ?? null,
      followUpId: input.followUpId ?? null,
      kind: input.kind ?? null,
      channel: input.channel ?? null,
      opportunityId: input.opportunityId ?? null,
      note: input.note ?? null,
    }),
  careerSend: (outreachId, confirmationId, emailConfirmationId) =>
    call("sam_career_send", {
      outreachId,
      confirmationId: confirmationId ?? null,
      emailConfirmationId: emailConfirmationId ?? null,
    }),
  careerPreferences: (input) => call("sam_career_preferences", { preferences: input }),
};
