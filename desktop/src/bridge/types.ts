/**
 * Wire types for the desktop bridge. They mirror `sam/desktop/models.py`.
 *
 * Nothing here can express authority: there is no principal, scope, risk-to-
 * apply, permission decision or endpoint in any request type. Response types
 * are untrusted display data (model/document/provider text included).
 */

export type Capability =
  | "available"
  | "configured"
  | "not_configured"
  | "foundation_ready"
  | "unavailable";

export type OperationStatus =
  | "ok"
  | "confirmation_required"
  | "denied"
  | "rejected"
  | "failed"
  | "not_configured";

export type Risk = "low" | "medium" | "high" | "critical";

export interface Challenge {
  confirmation_id: string;
  action: string;
  resource: string;
  scope: string;
  risk: Risk;
  target: string | null;
  reason: string | null;
  expires_at: string;
}

export interface OperationResult {
  status: OperationStatus;
  reason_code: string | null;
  message: string | null;
  reference_id: string | null;
  challenge: Challenge | null;
}

export interface ChatResponse extends OperationResult {
  reply: string | null;
  language: ResponseLanguage | null;
  direction: Direction | null;
  citations?: Citation[];
  /** Live web research sources the answer drew on. */
  sources?: WebSource[];
}

export interface WebSource {
  n: number;
  title: string;
  url: string;
  site: string;
  published?: string | null;
}

export interface StatusResponse {
  backend: { status: string; service: string; environment: string };
  agent: Capability;
  model_issue?: { provider: string | null; reason_code: string; message: string; resolution: string } | null;
  knowledge: Capability;
  memory: Capability;
  tools: Capability;
  tool_count: number;
  server_count: number;
  voice_input: Capability;
  speech_output: Capability;
  speech_profiles: { profile_id: string; languages: ResponseLanguage[] }[];
  voice_identity: Capability;
  persian_tts: Capability;
  computer_control: Capability;
  coding_agent: Capability;
  conversation_history: "session_local";
  memory_storage: "in_process";
  principal_label: string;
  /** Phase 17: content-free health (reason codes only). */
  health?: SystemHealth | null;
  /** Added by the desktop shell: which shell build is running. */
  desktop_build?: "release" | "development";
  /** Hands-free "Sam" wake word: an owner-only switch (off until turned on). */
  voice_activation?: VoiceActivationState;
  /** Development Voice Test Mode (trusted startup configuration only). */
  voice_identity_mode?: VoiceIdentityMode;
  /** The owner chose on-device only (LOCAL PRIVATE / OFFLINE ONLY). */
  on_device?: boolean;
}

export type VoiceIdentityMode = "owner_verified" | "development_bypass";

export type HealthComponent =
  | "ok"
  | "in_memory"
  | "not_configured"
  | "disabled"
  | "degraded"
  | "unavailable"
  | "blocked";

export interface SystemHealth {
  status: "ready" | "degraded" | "blocked";
  phase: string;
  reason_code: string | null;
  storage_mode: "memory" | "sqlite";
  schema_version: number | null;
  last_backup_at: string | null;
  backup_count: number;
  scheduler: "off" | "on" | "on_persistent";
  reconciliation_required: number;
  subsystems: { name: string; status: HealthComponent; reason_code: string | null }[];
}

export interface SourceLocation {
  page_number: number | null;
  section_title: string | null;
  paragraph_index: number | null;
  character_start: number | null;
  character_end: number | null;
}

export interface ResourceInfo {
  resource_id: string;
  name: string;
  resource_type: string;
  size_bytes: number;
  chunk_count: number;
  created_at: string;
}

export interface KnowledgeListResponse extends OperationResult {
  resources: ResourceInfo[];
}

export interface KnowledgeHit {
  resource_id: string;
  resource_name: string;
  resource_type: string;
  chunk_id: string;
  score: number;
  snippet: string;
  location: SourceLocation;
}

export interface KnowledgeQueryResponse extends OperationResult {
  hits: KnowledgeHit[];
}

export interface KnowledgeIngestResponse extends OperationResult {
  resource: ResourceInfo | null;
  duplicate_of: string | null;
}

export interface MemoryItem {
  memory_id: string;
  memory_type: string;
  content: string;
  source: string;
  confidence: string;
  created_at: string;
  tags: string[];
}

export interface MemoryResponse extends OperationResult {
  items: MemoryItem[];
  working: MemoryItem[];
}

export interface ToolInfo {
  tool_id: string;
  server_id: string;
  description: string;
  permission_resource: string;
  permission_action: string;
  enabled: boolean;
  verification_required: boolean;
  credential_configured: boolean;
}

export interface ToolsResponse {
  state: Capability;
  servers: { server_id: string; display_name: string }[];
  tools: ToolInfo[];
}

export interface GrantInfo {
  grant_id: string;
  resource: string;
  action: string;
  scope: string;
  status: "active" | "revoked";
  expires_at: string | null;
  requires_confirmation: boolean;
  origin: string | null;
}

export interface PermissionsResponse {
  grants: GrantInfo[];
}

export interface ActivityItem {
  timestamp: string;
  kind: string;
  label: string;
  outcome: string;
  risk: string | null;
}

export interface ActivityResponse {
  scope: "current_session";
  items: ActivityItem[];
}

export interface VoiceResponse extends OperationResult {
  speech_id?: string | null;
  /** Phrases of the reply are spoken as they are generated: poll this stream. */
  speech_stream?: string | null;
  citations?: Citation[];
  speech_reason?: string | null;
  /** Ephemeral context lookup, never owner authentication. */
  conversation_id?: string | null;
  transcript: string | null;
  forwarded_to_agent: boolean;
  reply: string | null;
  /** Safe, normalized speaker metadata: never a score or biometric value. */
  speaker: "owner" | "guest" | null;
  speaker_result: string | null;
  verification_reason?: string | null;
  language: ResponseLanguage | null;
  direction: Direction | null;
}

export interface SpeakResponse extends OperationResult {
  audio_base64: string | null;
  audio_format: string | null;
  byte_length: number | null;
}

export interface DecisionResponse {
  status: "approved" | "denied";
  confirmation_id: string;
}

/** Canonical language tag validated by the backend; independent of UI locale. */
export type ResponseLanguage = string;
/** Request preferences remain the three choices accepted by Python and IPC. */
export type LanguageChoice = "auto" | "en" | "fa";
export type Direction = "rtl" | "ltr";

export type ResourceKind = "pdf" | "txt" | "markdown" | "json" | "csv";

export interface GuestInfo {
  active: boolean;
  seconds_remaining: number;
}

/** Everything Settings may show about owner voice identity. */
/** The owner's voice setup stage. Each has its own message and action. */
export type VoiceSetupState =
  | "voice_unavailable"
  | "models_missing"
  | "restart_required"
  | "setup_required"
  | "not_enrolled"
  | "enrolled";

/** The owner-started local model installer. Content-free: no URL or path. */
export interface VoiceModelsInfo {
  state: "not_installed" | "installing" | "installed" | "failed" | "unavailable";
  bytes_done: number;
  bytes_total: number;
  reason_code: string | null;
}

export interface VoiceComponentsInstallResponse extends OperationResult {
  models: VoiceModelsInfo;
}

export interface IdentityStatus {
  available: boolean;
  setup_state: VoiceSetupState;
  /** Whether owner security (the step-up secret) is set. Never the value. */
  step_up_configured: boolean;
  models: VoiceModelsInfo;
  /** null: the secure store could not be read. */
  enrolled: boolean | null;
  /** False: a saved template needs re-enrollment for the current voice processing. */
  profile_compatible?: boolean | null;
  reason_code?: string | null;
  last_verification_reason?: string | null;
  mode: "owner_only" | "guest_mode";
  guest: GuestInfo;
  last_verification: "verified" | "not_verified" | "insufficient_audio" | "unknown" | null;
  speaker_model: Capability;
  local_stt: Capability;
  persian_tts: Capability;
  samples_needed: number;
  samples_max: number;
}

export interface EnrollBeginResponse extends OperationResult {
  session_id: string | null;
  samples_needed: number;
}

export interface EnrollProgressResponse extends OperationResult {
  accepted: boolean;
  sample_count: number;
  samples_needed: number;
}

export interface ChallengeResponse extends OperationResult {
  challenge_id: string | null;
  text_en: string | null;
  text_fa: string | null;
  expires_in_seconds: number;
}

// ---- AI providers, routing and privacy (Phase 13). Display/preferences only:
// no key, token, prefix, header or provider response body ever appears here.

export type ProviderId = "claude_subscription" | "gemini_free" | "openai_api" | "grok_api" | "openrouter" | "ollama_local";
export type ProviderState =
  | "available"
  | "rate_limited"
  | "usage_limit"
  | "unauthorized"
  | "not_configured"
  | "disabled"
  | "unattested"
  | "unavailable";
export type CostClass = "subscription_included" | "free_tier" | "paid_api" | "local";
export type ClaudeImprovementState = "unknown" | "owner_reports_disabled" | "owner_reports_enabled";
export type GeminiAttestation = "unknown" | "owner_attested_unbilled";
export type ChatPrivacy = "normal" | "personal" | "private";

export interface ProviderStatus {
  provider_id: ProviderId;
  display_name: string;
  state: ProviderState;
  enabled: boolean;
  cost_class: CostClass;
  external: boolean;
  free_tier_data_use: boolean;
  note: string;
  detail?: string | null;
  models: string[];
}

export interface ProviderPreferences {
  preferred_provider: ProviderId | null;
  allow_free_fallback: boolean;
  personal_to_free_tier: boolean;
  private_to_free_tier: boolean;
  claude_improvement_state: ClaudeImprovementState;
  private_to_claude_when_improvement_enabled: boolean;
  gemini_attestation: GeminiAttestation;
}

export interface ContentPolicyInfo {
  mode: "permissive";
  topic_blocklist: string[];
  follow_user_tone: boolean;
  private_content_auto_memory: false;
}

export interface ProvidersStatus {
  available: boolean;
  providers: ProviderStatus[];
  preferences: ProviderPreferences | null;
  content: ContentPolicyInfo | null;
  routing_mode: "auto";
  paid_fallback: "off";
  max_provider_attempts: number;
  /** Claude subscription reasoning modes (absent when Claude isn't set up). */
  reasoning_mode?: ReasoningMode;
  reasoning_modes?: ReasoningModeInfo[];
  reasoning_provider?: string | null;
  cost_class?: "subscription" | "usage" | "local" | "none";
  last_served_model?: string | null;
}

/** What the owner may set. There is no field for an endpoint, key, model,
 * cost class or billing switch. `stepUp` is needed only to LOOSEN privacy. */
export interface ProviderPreferencesInput extends ProviderPreferences {
  topic_blocklist: string[];
  stepUp?: string;
}

// ---- Professional Intelligence (Phase 14). Display data only: every fact carries
// its provenance and a deterministic evidence strength. Nothing here can assert a
// verification, a principal or a permission; the backend computes all of it.

export type ProfessionalSourceType =
  | "master_cv"
  | "publication"
  | "transcript"
  | "project_documentation"
  | "github"
  | "linkedin_export"
  | "owner_document";
/** The owner's choice for a source. There is no "secret" (never ingested). */
export type ProfessionalPrivacy = "public" | "personal" | "private";
/** Documentary support only, counted in independent source families. */
export type EvidenceStrength = "none" | "single_source" | "corroborated";
/** The owner's decision: independent of documentary strength. */
export type ReviewState = "unreviewed" | "owner_confirmed" | "owner_rejected";
export type EvidenceNature = "explicit_source" | "inferred_relationship" | "owner_attestation" | "model_candidate";
export type Sensitivity = "public" | "normal" | "personal" | "private";
export type MatchStatus = "matched" | "partially_supported" | "not_supported" | "unknown";

export interface ProEvidence {
  evidence_id: string;
  source_id: string;
  source_label: string;
  source_type: ProfessionalSourceType;
  source_family_id: string;
  nature: EvidenceNature;
  page_number: number | null;
  section_title: string | null;
  paragraph_index: number | null;
  character_start: number | null;
  character_end: number | null;
  reference: string;
  context_claim_id: string | null;
  context_statement: string | null;
  basis_evidence_id: string | null;
}

export interface ProClaim {
  claim_id: string;
  category: string;
  statement: string;
  strength: EvidenceStrength;
  review: ReviewState;
  accepted: boolean;
  inferred: boolean;
  candidate: boolean;
  sensitivity: Sensitivity;
  attributes: Record<string, string>;
  conflicted_attributes: string[];
  source_count: number;
  source_family_count: number;
  canonical: boolean;
  evidence: ProEvidence[];
}

export interface ProPublication {
  claim_id: string;
  strength: EvidenceStrength;
  review: ReviewState;
  accepted: boolean;
  sensitivity: Sensitivity;
  title: string;
  authors: string[];
  owner_author_position: number | null;
  venue: string | null;
  year: string | null;
  doi: string | null;
  abstract: string | null;
  methods: string | null;
  models: string[];
  datasets: string | null;
  findings: string | null;
  limitations: string | null;
  topics: string[];
  owner_contribution: string | null;
  evidence: ProEvidence[];
  conflicted_attributes: string[];
}

export interface ProEducation {
  claim_id: string;
  strength: EvidenceStrength;
  review: ReviewState;
  accepted: boolean;
  sensitivity: Sensitivity;
  institution: string | null;
  degree: string;
  subject: string;
  classification: string | null;
  start: string | null;
  end: string | null;
  modules: string[];
  dissertation: string | null;
  evidence: ProEvidence[];
  conflicted_attributes: string[];
}

export interface ProTimelineEntry {
  claim_id: string;
  employer: string;
  title: string;
  start: string | null;
  end: string | null;
  status: "resolved" | "conflicted" | "incomplete";
  months: number;
  approximate: boolean;
}

export interface ProExperience {
  entries: ProTimelineEntry[];
  total_months: number;
  total_years: number;
  remainder_months: number;
  conservative_months: number;
  excluded_conflicted: number;
  excluded_incomplete: number;
  gaps: string[];
}

export interface ProConflictOption {
  option_id: string;
  value: string;
  claim_id: string | null;
  source_ids: string[];
}

export interface ProConflict {
  conflict_id: string;
  kind: "attribute" | "role_overlap";
  attribute: string;
  claim_ids: string[];
  options: ProConflictOption[];
  resolved: boolean;
  resolved_value: string | null;
}

export interface ProGap {
  kind: string;
  detail: string;
  claim_id: string | null;
  source_id: string | null;
}

export interface ProSource {
  source_id: string;
  label: string;
  source_type: ProfessionalSourceType;
  source_family_id: string;
  version: number;
  privacy_class: ProfessionalPrivacy;
  freshness: "fresh" | "aging" | "stale";
  ingested_at: string;
  refreshed_at: string;
  resource_type: string;
  accepted_claims: number;
  pending_candidates: number;
  conflicts: number;
  candidate_extraction: string;
}

export interface ProfessionalProfile extends OperationResult {
  claims: ProClaim[];
  publications: ProPublication[];
  education: ProEducation[];
  experience: ProExperience | null;
  conflicts: ProConflict[];
  gaps: ProGap[];
  sources: ProSource[];
  counts: Record<string, number>;
}

export interface ProfessionalIngestResult extends OperationResult {
  source_id: string | null;
  ingest_status: string | null;
  claims_created: number;
  claims_updated: number;
  claims_skipped_rejected: number;
  evidence_added: number;
  conflicts_open: number;
  candidate_extraction: string;
  candidates_proposed: number;
  candidates_accepted: number;
  candidates_rejected: number;
  unmapped_skills: number;
}

export interface ProRequirement {
  status: MatchStatus;
  normalized_requirement: string;
  skills: ProClaim[];
  inferred_skills: ProClaim[];
  projects: ProClaim[];
  employment: ProClaim[];
  research: ProClaim[];
  education: ProClaim[];
  unsupported_aspects: string[];
  notes: string[];
}

export interface ProfessionalQueryResult extends OperationResult {
  mode: "search" | "evidence_for" | null;
  claims: ProClaim[];
  requirement: ProRequirement | null;
}

/** The owner's review answers. There is no "verify": only confirm/reject a
 * candidate, choose among conflicting values, or set a source's privacy class. */
export interface ProfessionalReviewInput {
  action: "confirm" | "reject" | "resolve" | "set_privacy";
  claimId?: string;
  conflictId?: string;
  optionId?: string;
  sourceId?: string;
  privacyClass?: ProfessionalPrivacy;
}

// ---- Proactive Agent / Automations (Phase 15) ----

export type ProactiveTaskType = "one_time" | "recurring" | "condition_watch";
export type ProactiveTiming = "exact_schedule" | "flexible_schedule" | "condition_watch";
export type ProactiveAction = "reminder" | "summary" | "watch";
export type ProactiveFrequency = "none" | "hourly" | "daily" | "weekly";
export type ProactiveDaypart = "morning" | "afternoon" | "evening";
export type ProactiveSemantics = "becomes_true" | "on_change" | "repeat_while_true";
export type ProactiveLevel = "silent" | "notify_owner" | "requires_attention";
/** A label for what the owner might do next. The app never executes it. */
export type ProactiveProposed =
  | "none"
  | "review_in_sam"
  | "open_professional"
  | "open_model_settings"
  | "review_deadline";
export type ProactivePrivacy = "public" | "personal" | "private";
export type ProactiveStatus = "active" | "completed" | "missed" | "expired" | "invalid";

/** A deterministic schedule. The timezone is explicit and separate from the
 * local time. There is no cron string, RRULE text or command. */
export interface ProactiveScheduleInput {
  timezone: string;
  startDate: string;
  timeOfDay: string | null;
  daypart: ProactiveDaypart | null;
  frequency: ProactiveFrequency;
  interval: number;
  weekdays: number[];
  until: string | null;
  maxRuns: number | null;
}

export interface ProSchedule {
  timezone: string;
  start_date: string;
  time_of_day: string | null;
  daypart: ProactiveDaypart | null;
  frequency: ProactiveFrequency;
  interval: number;
  weekdays: number[];
  until: string | null;
  max_runs: number | null;
}

export interface ProTask {
  task_id: string;
  title: string;
  task_type: ProactiveTaskType;
  timing_mode: ProactiveTiming;
  action: ProactiveAction;
  schedule: ProSchedule;
  condition_id: string | null;
  condition_params: Record<string, string>;
  semantics: ProactiveSemantics | null;
  instruction: string;
  privacy_class: ProactivePrivacy;
  notification_level: ProactiveLevel;
  proposed_action: ProactiveProposed;
  cooldown_hours: number;
  enabled: boolean;
  status: ProactiveStatus;
  expires_at: string | null;
  created_at: string;
  next_run_at: string | null;
  last_run_at: string | null;
  last_result: string | null;
  last_failure: string | null;
  last_reason: string | null;
  running: boolean;
  version: number;
}

export interface ProNotification {
  notification_id: string;
  task_id: string;
  title: string;
  summary: string;
  created_at: string;
  reason_code: string;
  importance: "info" | "attention";
  source_label: string;
  proposed_action: ProactiveProposed;
  /** Can be stricter than the task's class: privacy only ever tightens. */
  privacy_class: ProactivePrivacy | "normal" | "secret";
  read: boolean;
}

export interface ProHistory {
  record_id: string;
  task_id: string;
  kind: string;
  trigger: string | null;
  started_at: string;
  completed_at: string | null;
  result: string | null;
  failure: string | null;
  change: string | null;
  reason_code: string | null;
  notification_created: boolean;
  provider_id: string | null;
}

export interface ProCondition {
  condition_id: string;
  label: string;
  required_params: string[];
  optional_params: string[];
}

export interface ProLimits {
  min_interval_hours: number;
  max_tasks: number;
  max_enabled_tasks: number;
  max_title_chars: number;
  max_instruction_chars: number;
}

export interface ProactiveOverview extends OperationResult {
  tasks: ProTask[];
  notifications: ProNotification[];
  history: ProHistory[];
  conditions: ProCondition[];
  limits: ProLimits | null;
  live_runs: number;
  /** Background scheduling is off by default and after every restart. */
  scheduler_enabled: boolean;
  /** Phase 17: the owner chose to keep scheduling on across restarts. */
  scheduler_persistent?: boolean;
}

export interface ProactiveSchedulerResult extends OperationResult {
  scheduler_enabled: boolean;
  scheduler_persistent?: boolean;
}

export interface ProactiveTaskResult extends OperationResult {
  task: ProTask | null;
}

export interface ProactiveCreateInput {
  title: string;
  taskType: ProactiveTaskType;
  timingMode: ProactiveTiming;
  action: ProactiveAction;
  schedule: ProactiveScheduleInput;
  conditionId: string | null;
  conditionParams: Record<string, string>;
  semantics: ProactiveSemantics;
  instruction: string;
  privacyClass: ProactivePrivacy;
  notificationLevel: ProactiveLevel;
  proposedAction: ProactiveProposed;
  cooldownHours: number;
  enabled: boolean;
}

/** Trusted task management by the owner. Omitted fields stay as they are. */
export interface ProactiveUpdateInput {
  taskId: string;
  enabled?: boolean;
  title?: string;
  schedule?: ProactiveScheduleInput;
  instruction?: string;
  privacyClass?: ProactivePrivacy;
  notificationLevel?: ProactiveLevel;
  cooldownHours?: number;
}

// ---- Career & PhD Agent (Phase 16) ----

export type CareerSourceKind =
  | "official_career_page"
  | "official_ats"
  | "linkedin"
  | "indeed"
  | "glassdoor"
  | "university_page"
  | "funding_page"
  | "supervisor_page"
  | "academic_source"
  | "other";
export type CareerRole = "recruiter" | "hiring_manager" | "team_lead" | "professor" | "supervisor" | "research_group";
export type CareerChannel = "email" | "recruiter_message" | "linkedin_connection_note" | "linkedin_message";
export type CareerOutreachKind = "recruiter" | "hiring_manager" | "supervisor" | "phd_inquiry" | "follow_up";

export interface CareerOpportunity {
  opportunity_id: string;
  type: "job" | "phd";
  title: string;
  organization: string;
  location: string | null;
  work_mode: "onsite" | "hybrid" | "remote" | "unknown";
  source: string;
  canonical_url: string;
  source_count: number;
  deadline: string | null;
  status: string;
  compensation: string | null;
  funding: string | null;
  sponsorship: string;
  requirements: { text: string; preferred: boolean }[];
  research_topics: string[];
  tracked: boolean;
  has_official_application_url: boolean;
  last_verified: string;
}

export interface CareerLine {
  text: string;
  fact: boolean;
  evidence_count: number;
  flagged: boolean;
  flag_reason: string | null;
}

export interface CareerDocument {
  document_id: string;
  kind: string;
  version: number;
  approved: boolean;
  sha256: string;
  unresolved: number;
  lines: CareerLine[];
}

export interface CareerQuestion {
  question_id: string;
  text: string;
  kind: string;
  classification: "safe" | "evidence_backed" | "owner_review_required";
  answered: boolean;
  answer: string | null;
  answer_source: string | null;
}

export interface CareerApplication {
  draft_id: string;
  opportunity_id: string;
  state: string;
  version: number;
  documents: CareerDocument[];
  questions: CareerQuestion[];
  last_failure: string | null;
  submitted_at: string | null;
  approved: boolean;
}

export interface CareerContact {
  contact_id: string;
  name: string;
  role: string;
  organization: string;
  email: string | null;
  source_url: string;
  source_kind: string;
  opportunity_id: string | null;
  research_topics: string[];
}

export interface CareerOutreach {
  outreach_id: string;
  kind: string;
  channel: string;
  contact_id: string;
  opportunity_id: string | null;
  subject: string;
  state: string;
  lines: CareerLine[];
  unresolved: number;
  sendable: boolean;
}

export interface CareerFollowUp {
  follow_up_id: string;
  opportunity_id: string;
  contact_id: string | null;
  due_at: string;
  count: number;
  state: string;
}

export interface CareerReviewItem {
  kind: string;
  label: string;
  opportunity_id: string | null;
  item_id: string | null;
}

export interface CareerPreferences {
  preferred_roles: string[];
  locations: string[];
  work_modes: string[];
  role_types: string[];
  salary_preference: string | null;
  needs_sponsorship: boolean | null;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  portfolio_url: string | null;
  linkedin_url: string | null;
}

export interface CareerOverview extends OperationResult {
  opportunities: CareerOpportunity[];
  applications: CareerApplication[];
  contacts: CareerContact[];
  outreach: CareerOutreach[];
  follow_ups: CareerFollowUp[];
  review_queue: CareerReviewItem[];
  preferences: CareerPreferences | null;
  submission_available: boolean;
  sending_available: boolean;
}

export interface CareerClaim {
  claim_id: string;
  category: string;
  statement: string;
  evidence_count: number;
}

export interface CareerFit extends OperationResult {
  requirements: { requirement: string; preferred: boolean; status: string; claims: CareerClaim[]; unsupported: string[] }[];
  alignment_status: string | null;
  alignment: { topic: string; status: string; claims: CareerClaim[] }[];
}

export interface CareerItemResult extends OperationResult {
  item_id: string | null;
  state: string | null;
}

export interface CareerOpportunityInput {
  action: "import" | "track" | "review";
  opportunityId?: string;
  draftId?: string;
  text?: string;
  url?: string;
  sourceKind?: CareerSourceKind;
  opportunityType?: "job" | "phd";
  applicationUrl?: string;
  externalId?: string;
}

/** Local drafting only. There is no "submit" here: submission is its own
 * confirmed command, and nothing can set an application's state directly. */
export interface CareerDraftInput {
  action: "create" | "answer" | "edit_document" | "approve_document" | "approve_submission" | "withdraw";
  opportunityId?: string;
  draftId?: string;
  documentId?: string;
  questionId?: string;
  text?: string;
  questions?: string[];
  lines?: string[];
  motivation?: string;
  direction?: string;
  confirmationId?: string;
}

export interface CareerContactInput {
  name: string;
  role: CareerRole;
  organization: string;
  sourceKind: CareerSourceKind;
  url: string;
  quote: string;
  email?: string;
  opportunityId?: string;
  researchTopics?: string[];
}

export interface CareerOutreachInput {
  action: "create" | "approve" | "follow_up";
  outreachId?: string;
  contactId?: string;
  followUpId?: string;
  kind?: CareerOutreachKind;
  channel?: CareerChannel;
  opportunityId?: string;
  note?: string;
}

export interface CareerPreferencesInput {
  preferredRoles: string[];
  locations: string[];
  workModes: string[];
  roleTypes: string[];
  salaryPreference: string | null;
  needsSponsorship: boolean | null;
  contactName: string | null;
  contactEmail: string | null;
  contactPhone: string | null;
  portfolioUrl: string | null;
  linkedinUrl: string | null;
}

export type VoiceActivationState = "on" | "off" | "unavailable";

/** One wake candidate: one bit (never the recognized text). */
export interface VoiceWakeResponse extends OperationResult {
  wake: boolean;
  followed: boolean;
  owner_verified?: boolean;
  identity_mode?: VoiceIdentityMode | null;
  speech_id?: string | null;
  speech_reason?: string | null;
  language?: ResponseLanguage | null;
}

export interface SamVoiceStatus {
  state: "SAM_VOICE_READY" | "SAM_VOICE_NOT_CONFIGURED" | "SAM_VOICE_PROVIDER_UNAVAILABLE" | "SAM_VOICE_PERMISSION_REQUIRED";
  reason_code: string | null;
  enabled: boolean;
  external_approved: boolean;
  provider: string | null;
  profile: string | null;
  voice_name: string | null;
  language: ResponseLanguage;
  external: boolean;
  /** The owner's choice; premium still needs a Keychain key + consent. */
  voice_choice?: VoiceChoice;
  premium_available?: boolean;
  premium_vendor?: string | null;
  rate?: SpeakingRate;
  cost_class?: "local" | "usage" | "none";
  /** Voice Lab voice in use for this language, and the owner's choice. */
  voice_id?: string | null;
  chosen_voice?: string | null;
}

export type LabLanguage = "en" | "fa";
export interface VoiceLabOption {
  voice_id: string;
  language: LabLanguage;
  provider: string;
  voice: string;
  location: "local" | "cloud";
  cost: "local_free" | "cloud_free_tier" | "usage";
  state: "ready" | "not_installed" | "installing" | "not_configured" | "needs_region" | "unavailable";
  selected: boolean;
  in_use: boolean;
}
export interface VoiceLabResponse {
  options: VoiceLabOption[];
  region: string | null;
  regions: string[];
  external_approved: boolean;
  enabled: boolean;
  install_state: "idle" | "installing" | "ready" | "failed";
  attribution: string;
}

export type VoiceChoice = "local" | "premium";
export type SpeakingRate = "relaxed" | "normal" | "brisk";
export interface SamVoiceOptions { provider?: VoiceChoice; rate?: SpeakingRate }

export interface SpeechTicketResponse extends OperationResult {
  speech_id: string | null;
}

export interface SpeechPlaybackResponse extends SpeakResponse {
  kind: "local" | "audio" | null;
}

export interface VoiceActivationResponse extends OperationResult {
  voice_activation: VoiceActivationState;
}

// ---- Knowledge Library. Display data only: documents are processed LOCALLY;
// nothing here carries a path, URL, principal, scope or embedding.

export type LibraryFileType = "pdf" | "txt" | "markdown" | "docx";
export type LibraryState =
  | "queued" | "parsing" | "indexing" | "ready" | "failed" | "needs_ocr" | "cancelled" | "duplicate";

export interface LibraryItem {
  item_id: string;
  resource_id: string | null;
  job_id: string | null;
  title: string;
  file_type: string;
  size_bytes: number;
  added_at: string | null;
  state: LibraryState;
  progress: number | null;
  page_count: number | null;
  image_only_pages: number;
  passages: number | null;
  reason_code: string | null;
  replaces: string | null;
}

export interface LibraryResponse extends OperationResult {
  items: LibraryItem[];
  search_mode: "hybrid" | "keyword";
  embedding_model: string | null;
  embedding_state: "ready" | "not_installed" | "installing" | "failed";
  processing: "local";
  scope: string[] | null;
}

export interface LibraryImportResponse extends OperationResult {
  job_id: string | null;
  state: string | null;
  resource_id: string | null;
  duplicate_of: string | null;
}

export interface LibraryPassage { page: number | null; section: string | null; text: string }

export interface LibraryDetailResponse extends OperationResult {
  item: LibraryItem | null;
  author: string | null;
  language: string | null;
  source: string | null;
  preview: LibraryPassage[];
}

export interface LibraryHit {
  resource_id: string;
  document: string;
  page: number | null;
  section: string | null;
  snippet: string;
  relevance: number;
}

export interface LibrarySearchResponse extends OperationResult { hits: LibraryHit[] }

/** Where an answer came from. Shown in History; never read aloud. */
export interface Citation {
  resource_id: string;
  document: string;
  page: number | null;
  section: string | null;
  snippet: string | null;
}

export type ReasoningMode = "fast" | "balanced" | "deep";

export interface ReasoningModeInfo {
  mode: ReasoningMode;
  model: string;
  effort: string;
  backup_model: string | null;
  available: boolean;
}

export interface ModelModesStatus {
  reasoning_mode: ReasoningMode;
  reasoning_modes: ReasoningModeInfo[];
  reasoning_provider: string | null;
  cost_class: "subscription" | "usage" | "local" | "none";
  last_served_model: string | null;
}

export interface VoiceStreamResponse extends OperationResult {
  speech_ids: string[];
  done: boolean;
}

/** Settings → Language: the language lock (English + Persian by default). */
export type LanguageDefault = "auto" | "en" | "fa";
export interface LanguageStatus {
  allowed: string[];
  default_language: LanguageDefault;
  allow_temporary: boolean;
  active_language: string | null;
  temporary_language: string | null;
  temporary_language_name: string | null;
}

/** Settings → AI Models → Local AI (on-device models through local Ollama). */
export type RoutingMode = "auto" | "cloud_best" | "local_private" | "offline_only";
export type LocalModelTag = "qwen3.5:2b" | "qwen3.5:4b" | "qwen3.5:9b" | "llama3.2:3b" | "llama3.1:8b";
export interface LocalModelInfo {
  tag: LocalModelTag;
  display_name: string;
  family: string;
  size_gb: number;
  ram_gb: number;
  context_tokens: number;
  languages: string[];
  roles: string[];
  state: "installed" | "not_installed" | "installing" | "error";
  progress: number | null;
  selected: boolean;
  in_use: boolean;
}
export interface LocalAIStatus {
  available: boolean;
  runtime: "not_installed" | "installing" | "stopped" | "running" | "error";
  runtime_name: string;
  runtime_version: string;
  install_progress: number | null;
  mode: RoutingMode;
  on_device: boolean;
  active_model: string | null;
  chosen_model: string;
  free_disk_gb: number | null;
  memory_gb: number | null;
  models: LocalModelInfo[];
}
export interface LocalTestResult {
  status: "ok" | "failed";
  reply: string | null;
  model: string | null;
  seconds: number | null;
  cloud_calls: number;
  reason_code: string | null;
}

/** Settings → Access & Permissions → Applications (owner-approved app control). */
export type AppAccessChoice = "allowed" | "confirm_required" | "not_allowed";
export type OSPermission = "accessibility" | "screen_recording" | "automation" | "microphone";
export interface AppEntry {
  bundle_id: string;
  name: string;
  state: AppAccessChoice | "unavailable";
}
export type ComputerControlState =
  | "not_requested"
  | "requested"
  | "partial"
  | "allowed"
  | "blocked"
  | "unavailable";
export type ComputerControlAction = "status" | "request" | "retry" | "open_settings";

export interface ComputerControlStatus {
  state: ComputerControlState;
  message: string;
  os_version: string;
  targeted_api: boolean;
  full_override: boolean | null;
  targets: AppEntry[];
  requested_at: string | null;
  probe: string | null;
  sam_control_on: boolean;
  identity: {
    app_path: string | null;
    bundle_id: string | null;
    signing: string;
    stable_signing: boolean;
    hardened_runtime: boolean | null;
  };
}

export interface ComputerControlChange {
  action: ComputerControlAction;
  targets?: string[];
  everything?: boolean;
  acknowledged?: boolean;
}

export interface AppsStatus {
  available: boolean;
  apps: AppEntry[];
  places: Record<string, string>;
  os_permissions: Record<string, string>;
  control?: boolean;
  power_user?: boolean;
  capabilities?: CapabilityEntry[];
  /** private: open allowed apps only; balanced: in-app control, each click asks; power_user: routine clicks don't ask. */
  preset?: "private" | "balanced" | "power_user";
  /** Live web research (Sam-owned bounded fetcher). */
  web_research?: "allowed" | "blocked" | "offline" | "unavailable";
}
export type AccessTestTarget = "accessibility" | "screen_recording" | "automation" | string;
export interface AccessTestResult {
  status: "working" | "needs" | "blocked" | "not_installed";
  message: string;
}
export type ImageResolution = "1024x1024" | "768x768" | "1024x768" | "768x1024" | "512x512";
export type ImageAction = "delete" | "save" | "cancel" | "install" | "remove_model" | "creative_on" | "creative_off";
export interface ImageItem {
  image_id: string;
  model: string;
  width: number;
  height: number;
  created_at: string;
  seconds: number;
  prompt: string;
}
export interface ImageModelInfo {
  model_id: string;
  name: string;
  version: string;
  license: string;
  license_note: string;
  size_gb: number;
  ram_gb: number;
  source: string;
  revision: string;
  capabilities: string[];
}
/** Create → Image (Local Creative Mode): on-device generation only. */
export interface ImagesStatus {
  available: boolean;
  on_device: boolean;
  creative_mode: boolean;
  runtime: "not_installed" | "installing" | "ready" | "error";
  runtime_name: string;
  runtime_version: string;
  install_step: string | null;
  install_progress: number | null;
  install_error: string | null;
  model: ImageModelInfo | null;
  resolution: ImageResolution;
  job: "idle" | "running" | "done" | "failed" | "cancelled";
  job_image_id: string | null;
  job_seconds: number | null;
  job_reason: string | null;
  free_disk_gb: number | null;
  images: ImageItem[];
  saved_to: string | null;
  message: string | null;
}
export interface ImageData {
  image_id: string;
  data_url: string | null;
}
export interface CapabilityEntry {
  name: string;
  available: boolean;
  reason: string | null;
}
export interface AppActionResponse extends OperationResult {
  app_name: string | null;
  confirmation_id: string | null;
}

// ------------------------------------------------ Personal Life Memory

export type LifeDomain =
  | "preference"
  | "personal_context"
  | "life_event"
  | "relationship"
  | "goal"
  | "project"
  | "work"
  | "reflection"
  | "routine"
  | "decision";

export interface LifeMemoryItem {
  memory_id: string;
  domain: LifeDomain;
  kind: string;
  kind_label: string;
  layer: string;
  content: string;
  scope: string;
  temporal: "current" | "historical" | "temporary" | "superseded";
  importance: "high" | "medium" | "low";
  confidence: number;
  evidence_count: number;
  pinned: boolean;
  status: "active" | "candidate" | "archived";
  sensitive: boolean;
  source: string;
  created_at: string;
  last_seen_at: string;
  valid_until?: string | null;
  superseded_by?: string | null;
}

export interface PersonalMemorySettings {
  personal_reflection?: "on" | "off";
  temporary?: "on" | "off";
  temporary_uses_memory?: "on" | "off";
}

export interface PersonalMemoryResponse {
  status: string;
  available: boolean;
  settings: PersonalMemorySettings;
  summary: { key: string; items: LifeMemoryItem[] }[];
  items: LifeMemoryItem[];
  counts: Record<string, number>;
  total: number;
}

export type PersonalMemoryActionName =
  | "edit"
  | "delete"
  | "pin"
  | "unpin"
  | "outdated"
  | "restore"
  | "scope"
  | "domain"
  | "add"
  | "why"
  | "consolidate"
  | "setting"
  | "forget_all";

export interface PersonalMemoryActionRequest {
  action: PersonalMemoryActionName;
  memoryId?: string;
  content?: string;
  scope?: string;
  domain?: LifeDomain;
  key?: "memory.personal_reflection" | "memory.temporary" | "memory.temporary_uses_memory";
  value?: "on" | "off";
  confirm?: boolean;
}

export interface PersonalMemoryActionResponse {
  status: string;
  reason_code?: string | null;
  item?: LifeMemoryItem | null;
  evidence: { observed_at: string; source: string; excerpt?: string | null }[];
  links: string[];
  report: Record<string, number>;
}

export interface SamCapability {
  key: string;
  name: string;
  area: string;
  state: "available" | "partial" | "needs_configuration" | "unavailable";
  detail: string;
}

export interface ImprovementResponse {
  status: string;
  capabilities: SamCapability[];
  proposals: {
    proposal_id: string;
    title: string;
    area: string;
    signal: string;
    status: string;
    security_critical: boolean;
    updated_at: string;
  }[];
  lessons: { lesson_id: string; area: string; issue: string; root_cause: string; fix: string; regression_tests: string }[];
}


// ---------------------------------------------------------- continuity

export type ConversationAction = "list" | "get" | "new" | "clear" | "delete" | "style";
export type ResponseStyle = "concise" | "balanced" | "detailed";

export interface ConversationThread {
  thread_id: string;
  title: string;
  updated_at: string;
  turn_count: number;
}

export interface ConversationTurn {
  role: "owner" | "sam";
  channel: "text" | "voice";
  content: string;
  language: string | null;
  created_at: string;
}

export interface ConversationsResponse {
  status: string;
  reason_code?: string | null;
  threads: ConversationThread[];
  thread_id?: string | null;
  turns: ConversationTurn[];
  checkpoint?: string | null;
  response_style: ResponseStyle;
}
