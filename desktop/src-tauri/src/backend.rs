//! The one and only network path out of the desktop app.
//!
//! Everything here is deliberately narrow:
//!
//! * the destination host is the constant `127.0.0.1` — never configurable,
//!   never derived from a request, never from the webview;
//! * the path is one of the fixed [`Route`] constants — the webview cannot
//!   supply a path, query string, header, method or URL;
//! * bodies and responses are size-bounded, calls have a finite timeout,
//!   redirects are never followed and environment proxies are ignored;
//! * failures are reduced to a short code (see [`BridgeError`]); no backend
//!   body, header, URL, token or OS error text ever reaches the webview.
//!
//! Nothing here decides authorization. The backend's PermissionEngine does.

use serde_json::Value;
use std::sync::RwLock;
use std::time::Duration;

/// Loopback only. Not configurable.
pub const BACKEND_HOST: &str = "127.0.0.1";
pub const DEFAULT_PORT: u16 = 8000;
pub const TOKEN_HEADER: &str = "X-Sam-Desktop-Token";
pub const TOKEN_ENV: &str = "DESKTOP_BRIDGE_TOKEN";
pub const PORT_ENV: &str = "SAM_BACKEND_PORT";
pub const MIN_TOKEN_CHARS: usize = 32;

pub const MAX_REQUEST_BYTES: usize = 30_000_000;
/// A Knowledge Library document (50 MB) as base64 plus a small envelope.
pub const MAX_LIBRARY_REQUEST_BYTES: usize = 70_000_000;
pub const MAX_RESPONSE_BYTES: u64 = 40_000_000;
pub const SHORT_TIMEOUT: Duration = Duration::from_secs(20);
pub const LONG_TIMEOUT: Duration = Duration::from_secs(120);

/// The complete list of backend endpoints this app can ever call.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Route {
    Status,
    Chat,
    KnowledgeList,
    KnowledgeQuery,
    KnowledgeIngest,
    KnowledgeRemove,
    MemorySearch,
    Tools,
    Permissions,
    RevokeGrant,
    Activity,
    DecideConfirmation,
    VoiceUtterance,
    VoiceConversationEnd,
    Speak,
    IdentityStatus,
    IdentityEnrollBegin,
    IdentityEnrollSample,
    IdentityEnrollComplete,
    IdentityEnrollCancel,
    IdentityDelete,
    GuestChallenge,
    GuestStart,
    GuestEnd,
    ModelsStatus,
    ModelsPreferences,
    ProfessionalProfile,
    ProfessionalIngest,
    ProfessionalReview,
    ProfessionalRemove,
    ProfessionalQuery,
    ProactiveOverview,
    ProactiveCreate,
    ProactiveUpdate,
    ProactiveDelete,
    ProactiveRun,
    ProactiveNotification,
    ProactiveScheduler,
    CareerOverview,
    CareerOpportunity,
    CareerFit,
    CareerDraft,
    CareerSubmit,
    CareerContact,
    CareerOutreach,
    CareerSend,
    CareerPreferences,
    VoiceWake,
    VoiceActivation,
    VoiceModelsInstall,
    OwnerSetup,
    SpeechStatus,
    SpeechSettings,
    SpeechPreview,
    SpeechPlay,
    LibraryList,
    LibraryImport,
    LibraryCancel,
    LibraryDismiss,
    LibraryDetail,
    LibrarySearch,
    LibraryReindex,
    LibraryScope,
    LibraryInstallModel,
    ModelsMode,
    VoiceStream,
    VoiceLab,
    VoiceLabChoose,
    VoiceLabRegion,
    VoiceLabInstall,
    VoiceLabPreview,
    LanguageSettings,
    LanguageSet,
    LocalAi,
    LocalAiInstall,
    LocalAiModel,
    LocalAiMode,
    LocalAiTest,
    Apps,
    AppsAccess,
    AppsLaunch,
    AppsPlace,
    AppsOsSettings,
    AppsComputerControl,
    AppsControl,
    Images,
    ImagesGenerate,
    ImagesAction,
    ImagesData,
    MemoryPersonal,
    MemoryPersonalAction,
    Improvement,
    Conversations,
    AppsTest,
}

impl Route {
    #[cfg(test)]
    pub const ALL: [Route; 94] = [
        Route::LibraryList,
        Route::LibraryImport,
        Route::LibraryCancel,
        Route::LibraryDismiss,
        Route::LibraryDetail,
        Route::LibrarySearch,
        Route::LibraryReindex,
        Route::LibraryScope,
        Route::LibraryInstallModel,
        Route::ModelsMode,
        Route::VoiceStream,
        Route::VoiceLab,
        Route::VoiceLabChoose,
        Route::VoiceLabRegion,
        Route::VoiceLabInstall,
        Route::VoiceLabPreview,
        Route::LanguageSettings,
        Route::LanguageSet,
        Route::LocalAi,
        Route::LocalAiInstall,
        Route::LocalAiModel,
        Route::LocalAiMode,
        Route::LocalAiTest,
        Route::Apps,
        Route::AppsAccess,
        Route::AppsLaunch,
        Route::AppsPlace,
        Route::AppsOsSettings,
        Route::AppsComputerControl,
        Route::AppsControl,
        Route::Images,
        Route::ImagesGenerate,
        Route::ImagesAction,
        Route::ImagesData,
        Route::MemoryPersonal,
        Route::MemoryPersonalAction,
        Route::Improvement,
        Route::Conversations,
        Route::AppsTest,
        Route::SpeechStatus,
        Route::SpeechSettings,
        Route::SpeechPreview,
        Route::SpeechPlay,
        Route::Status,
        Route::Chat,
        Route::KnowledgeList,
        Route::KnowledgeQuery,
        Route::KnowledgeIngest,
        Route::KnowledgeRemove,
        Route::MemorySearch,
        Route::Tools,
        Route::Permissions,
        Route::RevokeGrant,
        Route::Activity,
        Route::DecideConfirmation,
        Route::VoiceUtterance,
        Route::VoiceConversationEnd,
        Route::Speak,
        Route::IdentityStatus,
        Route::IdentityEnrollBegin,
        Route::IdentityEnrollSample,
        Route::IdentityEnrollComplete,
        Route::IdentityEnrollCancel,
        Route::IdentityDelete,
        Route::GuestChallenge,
        Route::GuestStart,
        Route::GuestEnd,
        Route::ModelsStatus,
        Route::ModelsPreferences,
        Route::ProfessionalProfile,
        Route::ProfessionalIngest,
        Route::ProfessionalReview,
        Route::ProfessionalRemove,
        Route::ProfessionalQuery,
        Route::ProactiveOverview,
        Route::ProactiveCreate,
        Route::ProactiveUpdate,
        Route::ProactiveDelete,
        Route::ProactiveRun,
        Route::ProactiveNotification,
        Route::ProactiveScheduler,
        Route::CareerOverview,
        Route::CareerOpportunity,
        Route::CareerFit,
        Route::CareerDraft,
        Route::CareerSubmit,
        Route::CareerContact,
        Route::CareerOutreach,
        Route::CareerSend,
        Route::CareerPreferences,
        Route::VoiceWake,
        Route::VoiceActivation,
        Route::VoiceModelsInstall,
        Route::OwnerSetup,
    ];

    pub fn path(self) -> &'static str {
        match self {
            Route::Status => "/desktop/v1/status",
            Route::Chat => "/desktop/v1/chat",
            Route::KnowledgeList => "/desktop/v1/knowledge/resources",
            Route::KnowledgeQuery => "/desktop/v1/knowledge/query",
            Route::KnowledgeIngest => "/desktop/v1/knowledge/ingest",
            Route::KnowledgeRemove => "/desktop/v1/knowledge/remove",
            Route::MemorySearch => "/desktop/v1/memory/search",
            Route::Tools => "/desktop/v1/tools",
            Route::Permissions => "/desktop/v1/permissions",
            Route::RevokeGrant => "/desktop/v1/permissions/revoke",
            Route::Activity => "/desktop/v1/activity",
            Route::DecideConfirmation => "/desktop/v1/confirmations/decide",
            Route::VoiceUtterance => "/desktop/v1/voice/utterance",
            Route::VoiceConversationEnd => "/desktop/v1/voice/conversation/end",
            Route::Speak => "/desktop/v1/tts/speak",
            Route::IdentityStatus => "/desktop/v1/voice/identity",
            Route::IdentityEnrollBegin => "/desktop/v1/voice/identity/enroll/begin",
            Route::IdentityEnrollSample => "/desktop/v1/voice/identity/enroll/sample",
            Route::IdentityEnrollComplete => "/desktop/v1/voice/identity/enroll/complete",
            Route::IdentityEnrollCancel => "/desktop/v1/voice/identity/enroll/cancel",
            Route::IdentityDelete => "/desktop/v1/voice/identity/delete",
            Route::GuestChallenge => "/desktop/v1/voice/guest/challenge",
            Route::GuestStart => "/desktop/v1/voice/guest/start",
            Route::GuestEnd => "/desktop/v1/voice/guest/end",
            Route::ModelsStatus => "/desktop/v1/models",
            Route::ModelsPreferences => "/desktop/v1/models/preferences",
            Route::ProfessionalProfile => "/desktop/v1/professional/profile",
            Route::ProfessionalIngest => "/desktop/v1/professional/ingest",
            Route::ProfessionalReview => "/desktop/v1/professional/review",
            Route::ProfessionalRemove => "/desktop/v1/professional/remove",
            Route::ProfessionalQuery => "/desktop/v1/professional/query",
            Route::ProactiveOverview => "/desktop/v1/proactive/overview",
            Route::ProactiveCreate => "/desktop/v1/proactive/create",
            Route::ProactiveUpdate => "/desktop/v1/proactive/update",
            Route::ProactiveDelete => "/desktop/v1/proactive/delete",
            Route::ProactiveRun => "/desktop/v1/proactive/run",
            Route::ProactiveNotification => "/desktop/v1/proactive/notification",
            Route::ProactiveScheduler => "/desktop/v1/proactive/scheduler",
            Route::CareerOverview => "/desktop/v1/career/overview",
            Route::CareerOpportunity => "/desktop/v1/career/opportunity",
            Route::CareerFit => "/desktop/v1/career/fit",
            Route::CareerDraft => "/desktop/v1/career/draft",
            Route::CareerSubmit => "/desktop/v1/career/submit",
            Route::CareerContact => "/desktop/v1/career/contact",
            Route::CareerOutreach => "/desktop/v1/career/outreach",
            Route::CareerSend => "/desktop/v1/career/send",
            Route::CareerPreferences => "/desktop/v1/career/preferences",
            Route::VoiceWake => "/desktop/v1/voice/wake",
            Route::VoiceActivation => "/desktop/v1/voice/activation",
            Route::VoiceModelsInstall => "/desktop/v1/voice/models/install",
            Route::OwnerSetup => "/desktop/v1/voice/identity/setup",
            Route::SpeechStatus => "/desktop/v1/speech/status",
            Route::SpeechSettings => "/desktop/v1/speech/settings",
            Route::SpeechPreview => "/desktop/v1/speech/preview",
            Route::SpeechPlay => "/desktop/v1/speech/play",
            Route::LibraryList => "/desktop/v1/knowledge/library",
            Route::LibraryImport => "/desktop/v1/knowledge/library/import",
            Route::LibraryCancel => "/desktop/v1/knowledge/library/cancel",
            Route::LibraryDismiss => "/desktop/v1/knowledge/library/dismiss",
            Route::LibraryDetail => "/desktop/v1/knowledge/library/detail",
            Route::LibrarySearch => "/desktop/v1/knowledge/library/search",
            Route::LibraryReindex => "/desktop/v1/knowledge/library/reindex",
            Route::LibraryScope => "/desktop/v1/knowledge/library/scope",
            Route::LibraryInstallModel => "/desktop/v1/knowledge/library/install-model",
            Route::ModelsMode => "/desktop/v1/models/mode",
            Route::VoiceLab => "/desktop/v1/speech/voices",
            Route::VoiceLabChoose => "/desktop/v1/speech/voices/choose",
            Route::VoiceLabRegion => "/desktop/v1/speech/voices/region",
            Route::VoiceLabInstall => "/desktop/v1/speech/voices/install",
            Route::VoiceLabPreview => "/desktop/v1/speech/voices/preview",
            Route::LanguageSettings => "/desktop/v1/language",
            Route::LanguageSet => "/desktop/v1/language/set",
            Route::LocalAi => "/desktop/v1/local-ai",
            Route::LocalAiInstall => "/desktop/v1/local-ai/install",
            Route::LocalAiModel => "/desktop/v1/local-ai/model",
            Route::LocalAiMode => "/desktop/v1/local-ai/mode",
            Route::LocalAiTest => "/desktop/v1/local-ai/test",
            Route::Apps => "/desktop/v1/apps",
            Route::AppsAccess => "/desktop/v1/apps/access",
            Route::AppsLaunch => "/desktop/v1/apps/open",
            Route::AppsPlace => "/desktop/v1/apps/place",
            Route::AppsOsSettings => "/desktop/v1/apps/os-settings",
            Route::AppsComputerControl => "/desktop/v1/apps/computer-control",
            Route::AppsControl => "/desktop/v1/apps/control",
            Route::Images => "/desktop/v1/images",
            Route::ImagesGenerate => "/desktop/v1/images/generate",
            Route::ImagesAction => "/desktop/v1/images/action",
            Route::ImagesData => "/desktop/v1/images/data",
            Route::MemoryPersonal => "/desktop/v1/memory/personal",
            Route::MemoryPersonalAction => "/desktop/v1/memory/personal/action",
            Route::Improvement => "/desktop/v1/improvement",
            Route::Conversations => "/desktop/v1/conversations",
            Route::AppsTest => "/desktop/v1/apps/test",
            Route::VoiceStream => "/desktop/v1/voice/stream",
        }
    }

    pub fn is_get(self) -> bool {
        matches!(
            self,
            Route::Status
                | Route::KnowledgeList
                | Route::Tools
                | Route::Permissions
                | Route::Activity
                | Route::IdentityStatus
                | Route::ModelsStatus
                | Route::ProfessionalProfile
                | Route::ProactiveOverview
                | Route::CareerOverview
                | Route::LibraryList
        )
    }

    pub fn timeout(self) -> Duration {
        match self {
            Route::Chat
            | Route::VoiceUtterance
            | Route::Speak
            | Route::SpeechPlay
            | Route::KnowledgeIngest
            | Route::ProfessionalIngest
            | Route::IdentityEnrollSample
            | Route::GuestStart
            | Route::LocalAiTest
            | Route::LocalAiMode
            | Route::LocalAiInstall => LONG_TIMEOUT,
            _ => SHORT_TIMEOUT,
        }
    }
}

/// The only failures the webview can observe. `as_code` is the whole message.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BridgeError {
    /// The app's own backend is still starting (bounded; see `sidecar`).
    Starting,
    Unavailable,
    Timeout,
    Unauthorized,
    StepUpUnavailable,
    StepUpFailed,
    StepUpLocked,
    GuestModeActive,
    NotConfigured,
    TooLarge,
    Invalid,
    Failed,
}

impl BridgeError {
    pub fn as_code(self) -> &'static str {
        match self {
            BridgeError::Starting => "starting",
            BridgeError::Unavailable => "unavailable",
            BridgeError::Timeout => "timeout",
            BridgeError::Unauthorized => "unauthorized",
            BridgeError::StepUpUnavailable => "step_up_unavailable",
            BridgeError::StepUpFailed => "step_up_failed",
            BridgeError::StepUpLocked => "step_up_locked",
            BridgeError::GuestModeActive => "guest_mode_active",
            BridgeError::NotConfigured => "not_configured",
            BridgeError::TooLarge => "too_large",
            BridgeError::Invalid => "invalid",
            BridgeError::Failed => "failed",
        }
    }
}

/// Parse the backend port. Only an unprivileged numeric port is accepted;
/// anything else falls back to the default rather than erroring or echoing.
pub fn parse_port(raw: Option<&str>) -> u16 {
    raw.and_then(|value| value.trim().parse::<u16>().ok())
        .filter(|port| *port >= 1024)
        .unwrap_or(DEFAULT_PORT)
}

pub fn valid_token(raw: Option<&str>) -> Option<String> {
    let token = raw?.trim();
    (token.chars().count() >= MIN_TOKEN_CHARS).then(|| token.to_string())
}

/// Where the app's backend is in its (bounded) startup. The window opens at
/// once; bridge calls answer `starting` until the owned backend is ready.
pub enum Slot {
    Starting,
    Ready(Backend),
    Failed,
}

pub struct BackendSlot(RwLock<Slot>);

impl BackendSlot {
    pub fn new(slot: Slot) -> Self {
        BackendSlot(RwLock::new(slot))
    }

    pub fn set(&self, slot: Slot) {
        if let Ok(mut guard) = self.0.write() {
            *guard = slot;
        }
    }

    pub fn call(&self, route: Route, body: Option<Value>) -> Result<Value, BridgeError> {
        match self.0.read() {
            Ok(guard) => match &*guard {
                Slot::Starting => Err(BridgeError::Starting),
                Slot::Ready(backend) => backend.call(route, body),
                Slot::Failed => Err(BridgeError::Unavailable),
            },
            Err(_) => Err(BridgeError::Unavailable),
        }
    }
}

pub struct Backend {
    port: u16,
    token: Option<String>,
}

impl Backend {
    pub fn new(port: u16, token: Option<String>) -> Self {
        Backend { port, token }
    }

    /// Reads the token and port from the process environment, in Rust only.
    /// Neither value is ever passed to the webview.
    pub fn from_env() -> Self {
        Backend::new(
            parse_port(std::env::var(PORT_ENV).ok().as_deref()),
            valid_token(std::env::var(TOKEN_ENV).ok().as_deref()),
        )
    }

    pub fn url(&self, route: Route) -> String {
        format!("http://{}:{}{}", BACKEND_HOST, self.port, route.path())
    }

    pub fn call(&self, route: Route, body: Option<Value>) -> Result<Value, BridgeError> {
        let token = self.token.as_deref().ok_or(BridgeError::NotConfigured)?;
        let payload = match (&body, route.is_get()) {
            (_, true) => None,
            (Some(value), false) => {
                let bytes = serde_json::to_vec(value).map_err(|_| BridgeError::Invalid)?;
                let limit = if route == Route::LibraryImport {
                    MAX_LIBRARY_REQUEST_BYTES
                } else {
                    MAX_REQUEST_BYTES
                };
                if bytes.len() > limit {
                    return Err(BridgeError::TooLarge);
                }
                Some(bytes)
            }
            (None, false) => return Err(BridgeError::Invalid),
        };

        let agent: ureq::Agent = ureq::Agent::config_builder()
            .max_redirects(0)
            .http_status_as_error(false)
            .proxy(None)
            .timeout_global(Some(route.timeout()))
            .build()
            .into();

        let url = self.url(route);
        let result = match &payload {
            None => agent.get(&url).header(TOKEN_HEADER, token).call(),
            Some(bytes) => agent
                .post(&url)
                .header(TOKEN_HEADER, token)
                .content_type("application/json")
                .send(&bytes[..]),
        };
        let mut response = result.map_err(classify_transport)?;

        let status = response.status().as_u16();
        let bytes = response
            .body_mut()
            .with_config()
            .limit(MAX_RESPONSE_BYTES)
            .read_to_vec()
            .map_err(classify_transport)?;

        match status {
            200..=299 => serde_json::from_slice(&bytes).map_err(|_| BridgeError::Failed),
            403 => Err(step_up_code(&bytes).unwrap_or(BridgeError::Unauthorized)),
            401 => Err(BridgeError::Unauthorized),
            413 => Err(BridgeError::TooLarge),
            400 | 422 => Err(BridgeError::Invalid),
            503 => Err(BridgeError::NotConfigured),
            _ => Err(BridgeError::Failed),
        }
    }
}

/// The backend reports step-up outcomes as `{"detail":{"code":"step_up_*"}}`.
/// Only these allowlisted codes are surfaced; nothing else from the body.
fn step_up_code(body: &[u8]) -> Option<BridgeError> {
    let value: Value = serde_json::from_slice(body).ok()?;
    match value.get("detail")?.get("code")?.as_str()? {
        "step_up_unavailable" => Some(BridgeError::StepUpUnavailable),
        "step_up_failed" => Some(BridgeError::StepUpFailed),
        "step_up_locked" => Some(BridgeError::StepUpLocked),
        "guest_mode_active" => Some(BridgeError::GuestModeActive),
        _ => None,
    }
}

fn classify_transport(error: ureq::Error) -> BridgeError {
    match error {
        ureq::Error::Timeout(_) => BridgeError::Timeout,
        ureq::Error::BodyExceedsLimit(_) => BridgeError::TooLarge,
        ureq::Error::Io(_) | ureq::Error::ConnectionFailed | ureq::Error::HostNotFound => {
            BridgeError::Unavailable
        }
        _ => BridgeError::Failed,
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_starting_or_failed_slot_never_reaches_the_network() {
        let starting = BackendSlot::new(Slot::Starting);
        assert_eq!(
            starting.call(Route::Status, None).unwrap_err().as_code(),
            "starting"
        );
        starting.set(Slot::Failed);
        assert_eq!(
            starting.call(Route::Status, None).unwrap_err().as_code(),
            "unavailable"
        );
        starting.set(Slot::Ready(Backend::new(DEFAULT_PORT, None)));
        assert_eq!(
            starting.call(Route::Status, None).unwrap_err().as_code(),
            "not_configured"
        );
    }

    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::sync::mpsc;
    use std::thread;

    const TOKEN: &str = "0123456789abcdef0123456789abcdef-token";

    /// One-shot loopback server returning a canned raw HTTP response. Returns
    /// the port and a receiver yielding the raw request it got.
    fn serve(raw_response: Vec<u8>) -> (u16, mpsc::Receiver<Vec<u8>>) {
        let listener = TcpListener::bind((BACKEND_HOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = vec![0u8; 65536];
                let mut got = Vec::new();
                stream
                    .set_read_timeout(Some(Duration::from_millis(400)))
                    .ok();
                while let Ok(n) = stream.read(&mut buf) {
                    if n == 0 {
                        break;
                    }
                    got.extend_from_slice(&buf[..n]);
                    if got.windows(4).any(|w| w == b"\r\n\r\n") && n < buf.len() {
                        break;
                    }
                }
                let _ = tx.send(got);
                let _ = stream.write_all(&raw_response);
            }
        });
        (port, rx)
    }

    fn http(status: &str, extra: &str, body: &str) -> Vec<u8> {
        format!(
            "HTTP/1.1 {status}\r\n{extra}Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        )
        .into_bytes()
    }

    fn backend(port: u16) -> Backend {
        Backend::new(port, Some(TOKEN.to_string()))
    }

    #[test]
    fn host_is_the_loopback_constant() {
        assert_eq!(BACKEND_HOST, "127.0.0.1");
        for route in Route::ALL {
            let url = Backend::new(8000, None).url(route);
            assert!(
                url.starts_with("http://127.0.0.1:8000/desktop/v1/"),
                "{url}"
            );
        }
    }

    #[test]
    fn routes_are_fixed_and_unique() {
        let mut paths: Vec<&str> = Route::ALL.iter().map(|r| r.path()).collect();
        paths.sort_unstable();
        paths.dedup();
        assert_eq!(paths.len(), Route::ALL.len());
        for path in paths {
            assert!(path.starts_with("/desktop/v1/"));
            assert!(!path.contains('?') && !path.contains(".."));
        }
    }

    #[test]
    fn port_parsing_rejects_privileged_and_garbage() {
        assert_eq!(parse_port(None), 8000);
        assert_eq!(parse_port(Some("9000")), 9000);
        assert_eq!(parse_port(Some("80")), 8000);
        assert_eq!(parse_port(Some("evil.example:80")), 8000);
        assert_eq!(parse_port(Some("99999")), 8000);
    }

    #[test]
    fn short_or_missing_tokens_are_rejected() {
        assert!(valid_token(None).is_none());
        assert!(valid_token(Some("short")).is_none());
        assert!(valid_token(Some(TOKEN)).is_some());
    }

    #[test]
    fn missing_token_fails_before_any_network_use() {
        let backend = Backend::new(1, None);
        assert_eq!(
            backend.call(Route::Status, None),
            Err(BridgeError::NotConfigured)
        );
    }

    #[test]
    fn sends_the_token_header_and_the_fixed_path() {
        let (port, rx) = serve(http("200 OK", "", "{\"ok\":true}"));
        let value = backend(port).call(Route::Status, None).unwrap();
        assert_eq!(value["ok"], true);
        let request = String::from_utf8_lossy(&rx.recv().unwrap()).to_string();
        assert!(
            request.starts_with("GET /desktop/v1/status HTTP/1.1"),
            "{request}"
        );
        assert!(request
            .to_lowercase()
            .contains(&format!("x-sam-desktop-token: {}", TOKEN.to_lowercase())));
    }

    #[test]
    fn post_sends_json_to_the_fixed_path() {
        let (port, rx) = serve(http("200 OK", "", "{}"));
        backend(port)
            .call(Route::Chat, Some(serde_json::json!({"message": "hi"})))
            .unwrap();
        let request = String::from_utf8_lossy(&rx.recv().unwrap()).to_string();
        assert!(request.starts_with("POST /desktop/v1/chat HTTP/1.1"));
        assert!(request.contains("{\"message\":\"hi\"}"));
    }

    #[test]
    fn redirects_are_never_followed() {
        let (port, _rx) = serve(http(
            "302 Found",
            "Location: http://example.invalid/\r\n",
            "",
        ));
        let result = backend(port).call(Route::Status, None);
        assert!(result.is_err());
        assert_ne!(result, Ok(serde_json::Value::Null));
    }

    #[test]
    fn oversized_request_is_rejected_locally() {
        let big = "a".repeat(MAX_REQUEST_BYTES + 1);
        let result = Backend::new(1, Some(TOKEN.to_string()))
            .call(Route::Chat, Some(serde_json::json!({ "message": big })));
        assert_eq!(result, Err(BridgeError::TooLarge));
    }

    #[test]
    fn post_without_a_body_is_invalid() {
        assert_eq!(
            Backend::new(1, Some(TOKEN.to_string())).call(Route::Chat, None),
            Err(BridgeError::Invalid)
        );
    }

    #[test]
    fn http_errors_become_sanitized_codes_without_leaking_bodies() {
        let cases = [
            ("401 Unauthorized", BridgeError::Unauthorized),
            ("403 Forbidden", BridgeError::Unauthorized),
            ("413 Payload Too Large", BridgeError::TooLarge),
            ("422 Unprocessable Entity", BridgeError::Invalid),
            ("503 Service Unavailable", BridgeError::NotConfigured),
            ("500 Internal Server Error", BridgeError::Failed),
        ];
        for (status, expected) in cases {
            let (port, _rx) = serve(http(
                status,
                "",
                "{\"detail\":\"secret-trace /etc/passwd\"}",
            ));
            let error = backend(port).call(Route::Status, None).unwrap_err();
            assert_eq!(error, expected, "{status}");
            assert!(!error.as_code().contains("secret"));
            assert!(!error.as_code().contains("passwd"));
        }
    }

    #[test]
    fn step_up_codes_are_surfaced_but_other_bodies_are_not() {
        let cases = [
            ("step_up_unavailable", BridgeError::StepUpUnavailable),
            ("step_up_failed", BridgeError::StepUpFailed),
            ("step_up_locked", BridgeError::StepUpLocked),
            ("guest_mode_active", BridgeError::GuestModeActive),
            ("bridge_forbidden", BridgeError::Unauthorized),
            ("anything-else secret", BridgeError::Unauthorized),
        ];
        for (code, expected) in cases {
            let body = format!("{{\"detail\":{{\"code\":\"{code}\"}}}}");
            let (port, _rx) = serve(http("403 Forbidden", "", &body));
            let error = backend(port)
                .call(Route::DecideConfirmation, Some(serde_json::json!({})))
                .unwrap_err();
            assert_eq!(error, expected, "{code}");
        }
    }

    #[test]
    fn unreachable_backend_is_unavailable() {
        // Bind then drop to obtain a port that is (almost certainly) closed.
        let port = TcpListener::bind((BACKEND_HOST, 0))
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        assert_eq!(
            backend(port).call(Route::Status, None),
            Err(BridgeError::Unavailable)
        );
    }

    #[test]
    fn non_json_success_body_is_a_generic_failure() {
        let (port, _rx) = serve(http("200 OK", "", "not json <html>"));
        assert_eq!(
            backend(port).call(Route::Status, None),
            Err(BridgeError::Failed)
        );
    }

    #[test]
    fn error_codes_never_contain_the_token() {
        for error in [
            BridgeError::Unavailable,
            BridgeError::Timeout,
            BridgeError::Unauthorized,
            BridgeError::StepUpUnavailable,
            BridgeError::StepUpFailed,
            BridgeError::StepUpLocked,
            BridgeError::GuestModeActive,
            BridgeError::NotConfigured,
            BridgeError::TooLarge,
            BridgeError::Invalid,
            BridgeError::Failed,
        ] {
            assert!(!error.as_code().contains(TOKEN));
        }
    }

    #[test]
    fn timeouts_are_finite() {
        for route in Route::ALL {
            assert!(route.timeout() <= Duration::from_secs(120));
            assert!(route.timeout() > Duration::ZERO);
        }
    }
}
