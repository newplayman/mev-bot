//! Optional, explicitly configured multi-endpoint broadcast workers.
//!
//! Each configured endpoint has one fixed worker and a one-item queue. Workers
//! send only the immutable request body supplied by `Sender::send_raw`; they do
//! not sign, allocate nonces, acquire permits, or retry. A response only counts
//! as acceptance when JSON-RPC returns the expected transaction hash or an
//! explicit already-known response. HTTP write completion alone is not success.

use crate::classify::classify_response;
use crate::types::ResponseClassification;
use reqwest::blocking::{Client, ClientBuilder};
use reqwest::header::{AUTHORIZATION, CONTENT_TYPE, HeaderName, HeaderValue};
use reqwest::redirect::Policy;
use serde::Deserialize;
use std::collections::VecDeque;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, SyncSender, TrySendError};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};
use url::Url;

const MAX_ENDPOINTS: usize = 8;
const MAX_RESPONSE_BYTES: usize = 64 * 1024;
const OBSERVATION_CAPACITY: usize = 128;
const BLOCKRAZOR_MIN_START_INTERVAL_MS: u64 = 5_000;
static RUSTLS_PROVIDER_READY: OnceLock<bool> = OnceLock::new();

/// Public endpoint configuration. `api_key_file` is a path reference; key
/// material is read only after an explicitly enabled config is loaded and is
/// never formatted, logged, or included in errors.
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BroadcastEndpointConfig {
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub url_env: Option<String>,
    #[serde(default)]
    pub api_key_file: Option<PathBuf>,
    #[serde(default)]
    pub api_key_header: ApiKeyHeader,
    #[serde(default)]
    pub auth_header_env: Option<String>,
    #[serde(default)]
    pub auth_value_env: Option<String>,
    #[serde(default)]
    pub provider: BroadcastProvider,
    #[serde(default)]
    pub provider_region: Option<BroadcastRegion>,
    #[serde(default)]
    pub min_start_interval_ms: Option<u64>,
    pub timeout_ms: u64,
}

#[derive(Debug, Clone, Copy, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum BroadcastProvider {
    #[default]
    Generic,
    Blockrazor,
}

#[derive(Debug, Clone, Copy, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum BroadcastRegion {
    Global,
    Ohio,
}

#[derive(Debug, Clone, Copy, Default, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ApiKeyHeader {
    #[default]
    AuthorizationBearer,
    XApiKey,
}

impl std::fmt::Debug for BroadcastEndpointConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("BroadcastEndpointConfig")
            .field("url", &"<redacted>")
            .field("url_env", &self.url_env)
            .field(
                "api_key_file",
                &self.api_key_file.as_ref().map(|_| "<path-ref>"),
            )
            .field("api_key_header", &self.api_key_header)
            .field("auth_header_env", &self.auth_header_env)
            .field("auth_value_env", &self.auth_value_env)
            .field("provider", &self.provider)
            .field("provider_region", &self.provider_region)
            .field("min_start_interval_ms", &self.min_start_interval_ms)
            .field("timeout_ms", &self.timeout_ms)
            .finish()
    }
}

/// Opt-in multi-endpoint configuration loaded from a JSON file.
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BroadcastConfig {
    pub endpoints: Vec<BroadcastEndpointConfig>,
}

impl std::fmt::Debug for BroadcastConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("BroadcastConfig")
            .field("endpoint_count", &self.endpoints.len())
            .finish()
    }
}

impl BroadcastConfig {
    /// Parse a config without echoing potentially sensitive input in errors.
    pub fn read(path: &Path) -> Result<Self, BroadcastConfigError> {
        let bytes = fs::read(path).map_err(|_| BroadcastConfigError::UnreadableConfig)?;
        let config: Self =
            serde_json::from_slice(&bytes).map_err(|_| BroadcastConfigError::InvalidConfig)?;
        config.validate_structure()?;
        Ok(config)
    }

    pub fn validate(&self) -> Result<(), BroadcastConfigError> {
        self.validate_structure()
    }

    fn validate_structure(&self) -> Result<(), BroadcastConfigError> {
        if !(2..=MAX_ENDPOINTS).contains(&self.endpoints.len()) {
            return Err(BroadcastConfigError::EndpointCount);
        }
        if self
            .endpoints
            .iter()
            .filter(|endpoint| endpoint.provider == BroadcastProvider::Blockrazor)
            .count()
            > 1
        {
            return Err(BroadcastConfigError::InvalidConfig);
        }
        for endpoint in &self.endpoints {
            if endpoint.url_env.is_some() != endpoint.url.is_empty() {
                return Err(BroadcastConfigError::InvalidEndpoint);
            }
            let env_auth = endpoint.auth_header_env.is_some() || endpoint.auth_value_env.is_some();
            let invalid_auth_refs = match endpoint.provider {
                BroadcastProvider::Generic => {
                    endpoint.auth_header_env.is_some() != endpoint.auth_value_env.is_some()
                }
                BroadcastProvider::Blockrazor => {
                    (endpoint.auth_header_env.is_some() && endpoint.auth_value_env.is_none())
                        || (endpoint.auth_value_env.is_none() && endpoint.api_key_file.is_none())
                }
            };
            if invalid_auth_refs || (env_auth && endpoint.api_key_file.is_some()) {
                return Err(BroadcastConfigError::InvalidConfig);
            }
            if endpoint.provider_region.is_some()
                && endpoint.provider != BroadcastProvider::Blockrazor
            {
                return Err(BroadcastConfigError::InvalidConfig);
            }
            for name in [
                endpoint.url_env.as_deref(),
                endpoint.auth_header_env.as_deref(),
                endpoint.auth_value_env.as_deref(),
            ]
            .into_iter()
            .flatten()
            {
                validate_env_name(name)?;
            }
            if endpoint.url_env.is_none() {
                validate_literal_url(&endpoint.url)?;
            }
            if !(25..=5_000).contains(&endpoint.timeout_ms) {
                return Err(BroadcastConfigError::TimeoutRange);
            }
            if endpoint.min_start_interval_ms == Some(0)
                || (endpoint.provider == BroadcastProvider::Blockrazor
                    && endpoint
                        .min_start_interval_ms
                        .is_some_and(|interval| interval < BLOCKRAZOR_MIN_START_INTERVAL_MS))
            {
                return Err(BroadcastConfigError::RateLimitInterval);
            }
        }
        Ok(())
    }

    fn validate_runtime_with(
        &self,
        env_lookup: &impl Fn(&str) -> Option<String>,
    ) -> Result<(), BroadcastConfigError> {
        self.validate_structure()?;
        for endpoint in &self.endpoints {
            let parsed = Url::parse(&resolve_url_with(endpoint, env_lookup)?)
                .map_err(|_| BroadcastConfigError::InvalidEndpoint)?;
            if parsed.scheme() != "https"
                || parsed.host_str().is_none()
                || has_url_userinfo(&parsed)
                || parsed.fragment().is_some()
            {
                return Err(BroadcastConfigError::InvalidEndpoint);
            }
        }
        Ok(())
    }

    /// Resolve secret URL/auth references after the caller's safety gates and
    /// before opening any sender connection. The resolved URLs stay private.
    pub fn prepare(self) -> Result<BroadcastPreparedConfig, BroadcastConfigError> {
        self.prepare_with_roots(None)
    }

    fn prepare_with_roots(
        self,
        test_roots: Option<Vec<Vec<u8>>>,
    ) -> Result<BroadcastPreparedConfig, BroadcastConfigError> {
        self.prepare_with_lookup(test_roots, &|name| std::env::var(name).ok())
    }

    fn prepare_with_lookup(
        self,
        test_roots: Option<Vec<Vec<u8>>>,
        env_lookup: &impl Fn(&str) -> Option<String>,
    ) -> Result<BroadcastPreparedConfig, BroadcastConfigError> {
        ensure_rustls_provider()?;
        self.validate_runtime_with(env_lookup)?;
        if test_roots
            .as_ref()
            .is_some_and(|roots| roots.len() != self.endpoints.len())
        {
            return Err(BroadcastConfigError::TransportInit);
        }
        let mut endpoints = Vec::with_capacity(self.endpoints.len());
        for (endpoint_idx, endpoint) in self.endpoints.into_iter().enumerate() {
            let mut url = Url::parse(&resolve_url_with(&endpoint, env_lookup)?)
                .map_err(|_| BroadcastConfigError::InvalidEndpoint)?;
            apply_provider_region(
                &mut url,
                endpoint.provider,
                endpoint.provider_region,
                test_roots.is_some(),
            )?;
            let safe_url = url.to_string();
            let timeout = Duration::from_millis(endpoint.timeout_ms);
            let (auth_header, auth) = auth_for_endpoint_with(&endpoint, env_lookup)?;
            let min_start_interval = effective_start_interval(&endpoint);
            let mut client_builder = ClientBuilder::new()
                .timeout(timeout)
                .redirect(Policy::none());
            if let Some(roots) = &test_roots {
                let root = reqwest::Certificate::from_der(&roots[endpoint_idx])
                    .map_err(|_| BroadcastConfigError::TransportInit)?;
                client_builder = client_builder.add_root_certificate(root);
            }
            let client = client_builder
                .build()
                .map_err(|_| BroadcastConfigError::TransportInit)?;
            endpoints.push(RuntimeEndpoint {
                url: safe_url,
                timeout,
                auth,
                auth_header,
                min_start_interval,
                client,
            });
        }
        Ok(BroadcastPreparedConfig { endpoints })
    }
}

fn validate_literal_url(raw_url: &str) -> Result<(), BroadcastConfigError> {
    let parsed = Url::parse(raw_url).map_err(|_| BroadcastConfigError::InvalidEndpoint)?;
    if parsed.scheme() != "https"
        || parsed.host_str().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.query().is_some()
        || parsed.fragment().is_some()
        || parsed
            .path_segments()
            .is_some_and(|mut segments| segments.any(looks_like_inline_secret_segment))
    {
        return Err(BroadcastConfigError::InvalidEndpoint);
    }
    Ok(())
}

#[derive(Debug, thiserror::Error, PartialEq, Eq, Clone)]
pub enum BroadcastConfigError {
    #[error("broadcast config could not be read")]
    UnreadableConfig,
    #[error("broadcast config is invalid")]
    InvalidConfig,
    #[error("broadcast config must contain between 2 and 8 endpoints")]
    EndpointCount,
    #[error("broadcast endpoint must be HTTPS and contain no credentials, query, or fragment")]
    InvalidEndpoint,
    #[error("endpoint timeout must be between 25 and 5000 milliseconds")]
    TimeoutRange,
    #[error("blockrazor endpoint start interval must be at least 5000 milliseconds")]
    RateLimitInterval,
    #[error("could not read an endpoint API key file")]
    ApiKeyFile,
    #[error("endpoint API key file is empty or invalid")]
    ApiKeyValue,
    #[error("could not initialize endpoint transport")]
    TransportInit,
}

#[cfg(all(test, feature = "test-mock"))]
fn auth_for_endpoint(
    endpoint: &BroadcastEndpointConfig,
) -> Result<(HeaderName, Option<HeaderValue>), BroadcastConfigError> {
    auth_for_endpoint_with(endpoint, &|name| std::env::var(name).ok())
}

fn auth_for_endpoint_with(
    endpoint: &BroadcastEndpointConfig,
    env_lookup: &impl Fn(&str) -> Option<String>,
) -> Result<(HeaderName, Option<HeaderValue>), BroadcastConfigError> {
    if endpoint.auth_value_env.is_some() || endpoint.auth_header_env.is_some() {
        let value_env = endpoint
            .auth_value_env
            .as_deref()
            .ok_or(BroadcastConfigError::InvalidConfig)?;
        let value = env_lookup(value_env).ok_or(BroadcastConfigError::ApiKeyFile)?;
        if value.trim().is_empty() {
            if endpoint.provider == BroadcastProvider::Blockrazor {
                return Err(BroadcastConfigError::ApiKeyValue);
            }
            return Ok((AUTHORIZATION, None));
        }
        let header = if endpoint.provider == BroadcastProvider::Blockrazor {
            AUTHORIZATION
        } else {
            let header_env = endpoint
                .auth_header_env
                .as_deref()
                .ok_or(BroadcastConfigError::InvalidConfig)?;
            let header = env_lookup(header_env).ok_or(BroadcastConfigError::ApiKeyFile)?;
            HeaderName::from_bytes(header.trim().as_bytes())
                .map_err(|_| BroadcastConfigError::ApiKeyValue)?
        };
        if !matches!(header.as_str(), "authorization" | "x-api-key") {
            return Err(BroadcastConfigError::ApiKeyValue);
        }
        let value = if header == AUTHORIZATION {
            normalize_authorization_value(&value)?
        } else {
            HeaderValue::from_str(value.trim()).map_err(|_| BroadcastConfigError::ApiKeyValue)?
        };
        if value.is_empty() {
            return Err(BroadcastConfigError::ApiKeyValue);
        }
        return Ok((header, Some(value)));
    }
    if let Some(path) = endpoint.api_key_file.as_deref() {
        let key = read_private_key_file(path)?;
        let key = key.trim();
        if key.is_empty() || key.len() > 4096 || key.contains(['\r', '\n']) {
            return Err(BroadcastConfigError::ApiKeyValue);
        }
        let (name, value) = if endpoint.provider == BroadcastProvider::Blockrazor {
            (AUTHORIZATION, authorization_value(key)?)
        } else {
            match endpoint.api_key_header {
                ApiKeyHeader::AuthorizationBearer => (AUTHORIZATION, authorization_value(key)?),
                ApiKeyHeader::XApiKey => (HeaderName::from_static("x-api-key"), key.to_string()),
            }
        };
        let value = HeaderValue::from_str(&value).map_err(|_| BroadcastConfigError::ApiKeyValue)?;
        Ok((name, Some(value)))
    } else {
        if endpoint.provider == BroadcastProvider::Blockrazor {
            return Err(BroadcastConfigError::ApiKeyFile);
        }
        let name = match endpoint.api_key_header {
            ApiKeyHeader::AuthorizationBearer => AUTHORIZATION,
            ApiKeyHeader::XApiKey => HeaderName::from_static("x-api-key"),
        };
        Ok((name, None))
    }
}

fn authorization_value(raw: &str) -> Result<String, BroadcastConfigError> {
    let token = raw.trim();
    if token.is_empty() {
        return Err(BroadcastConfigError::ApiKeyValue);
    }
    if token.eq_ignore_ascii_case("Bearer") {
        return Err(BroadcastConfigError::ApiKeyValue);
    }
    if let Some((scheme, remainder)) = token.split_once(char::is_whitespace)
        && scheme.eq_ignore_ascii_case("Bearer")
    {
        let remainder = remainder.trim();
        if remainder.is_empty() {
            return Err(BroadcastConfigError::ApiKeyValue);
        }
        return Ok(format!("Bearer {remainder}"));
    }
    Ok(format!("Bearer {token}"))
}

fn normalize_authorization_value(raw: &str) -> Result<HeaderValue, BroadcastConfigError> {
    let value = authorization_value(raw)?;
    HeaderValue::from_str(&value).map_err(|_| BroadcastConfigError::ApiKeyValue)
}

#[cfg(unix)]
fn read_private_key_file(path: &Path) -> Result<String, BroadcastConfigError> {
    use std::ffi::CString;
    use std::io::Read as _;
    use std::os::fd::FromRawFd;
    use std::os::unix::ffi::OsStrExt;

    let path =
        CString::new(path.as_os_str().as_bytes()).map_err(|_| BroadcastConfigError::ApiKeyFile)?;
    // Open without following a symlink, then validate the opened inode to avoid
    // a metadata/read race on a path-referenced secret.
    let fd = unsafe {
        libc::open(
            path.as_ptr(),
            libc::O_RDONLY | libc::O_CLOEXEC | libc::O_NOFOLLOW | libc::O_NONBLOCK,
        )
    };
    if fd < 0 {
        return Err(BroadcastConfigError::ApiKeyFile);
    }
    let file = unsafe { std::fs::File::from_raw_fd(fd) };
    let mut metadata: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstat(fd, &mut metadata) } != 0
        || metadata.st_mode & libc::S_IFMT != libc::S_IFREG
        || metadata.st_uid != unsafe { libc::geteuid() }
        || metadata.st_mode & 0o077 != 0
    {
        return Err(BroadcastConfigError::ApiKeyFile);
    }
    let mut key = String::new();
    file.take(4097)
        .read_to_string(&mut key)
        .map_err(|_| BroadcastConfigError::ApiKeyFile)?;
    if key.len() > 4096 {
        return Err(BroadcastConfigError::ApiKeyValue);
    }
    Ok(key)
}

#[cfg(not(unix))]
fn read_private_key_file(path: &Path) -> Result<String, BroadcastConfigError> {
    let metadata = fs::symlink_metadata(path).map_err(|_| BroadcastConfigError::ApiKeyFile)?;
    if !metadata.file_type().is_file() {
        return Err(BroadcastConfigError::ApiKeyFile);
    }
    fs::read_to_string(path).map_err(|_| BroadcastConfigError::ApiKeyFile)
}

fn validate_env_name(name: &str) -> Result<(), BroadcastConfigError> {
    let mut chars = name.chars();
    let valid_start = chars
        .next()
        .is_some_and(|c| c.is_ascii_uppercase() || c == '_');
    if !valid_start || !chars.all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_') {
        return Err(BroadcastConfigError::InvalidConfig);
    }
    Ok(())
}

fn apply_provider_region(
    url: &mut Url,
    provider: BroadcastProvider,
    region: Option<BroadcastRegion>,
    allow_test_host: bool,
) -> Result<(), BroadcastConfigError> {
    if has_url_userinfo(url) {
        return Err(BroadcastConfigError::InvalidEndpoint);
    }
    if allow_test_host {
        return Ok(());
    }
    let host = url
        .host_str()
        .ok_or(BroadcastConfigError::InvalidEndpoint)?;
    let is_blockrazor_host = matches!(
        host,
        "robinhood.blockrazor.io" | "us.robinhood.blockrazor.io"
    );
    if url.scheme() != "https" || url.port().is_some_and(|port| port != 443) {
        return Err(BroadcastConfigError::InvalidEndpoint);
    }
    match provider {
        BroadcastProvider::Generic if !is_blockrazor_host && region.is_none() => Ok(()),
        BroadcastProvider::Blockrazor if is_blockrazor_host => {
            if let Some(region) = region {
                let region_host = match region {
                    BroadcastRegion::Global => "robinhood.blockrazor.io",
                    BroadcastRegion::Ohio => "us.robinhood.blockrazor.io",
                };
                url.set_host(Some(region_host))
                    .map_err(|_| BroadcastConfigError::InvalidEndpoint)?;
            }
            Ok(())
        }
        _ => Err(BroadcastConfigError::InvalidEndpoint),
    }
}

fn has_url_userinfo(url: &Url) -> bool {
    !url.username().is_empty() || url.password().is_some()
}

fn effective_start_interval(endpoint: &BroadcastEndpointConfig) -> Option<Duration> {
    endpoint
        .min_start_interval_ms
        .map(Duration::from_millis)
        .or_else(|| {
            (endpoint.provider == BroadcastProvider::Blockrazor)
                .then(|| Duration::from_millis(BLOCKRAZOR_MIN_START_INTERVAL_MS))
        })
}

fn resolve_url_with(
    endpoint: &BroadcastEndpointConfig,
    env_lookup: &impl Fn(&str) -> Option<String>,
) -> Result<String, BroadcastConfigError> {
    if let Some(name) = endpoint.url_env.as_deref() {
        env_lookup(name).ok_or(BroadcastConfigError::InvalidEndpoint)
    } else if endpoint.url.is_empty() {
        Err(BroadcastConfigError::InvalidEndpoint)
    } else {
        Ok(endpoint.url.clone())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EndpointResultKind {
    AcceptedHash,
    AlreadyKnown,
    Rejected,
    InvalidResponse,
    TransportFailure,
    ConnectFailure,
    Timeout,
    CancelledBeforeStart,
    RateLimited,
    QueueFull,
}

/// Sanitized endpoint observation. Endpoint URLs, auth references, bodies, and
/// transport error strings are deliberately omitted.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct EndpointObservation {
    pub endpoint_index: usize,
    pub request_id: u64,
    pub result: EndpointResultKind,
    pub latency_ns: u64,
}

struct RuntimeEndpoint {
    url: String,
    timeout: Duration,
    auth: Option<HeaderValue>,
    auth_header: HeaderName,
    min_start_interval: Option<Duration>,
    client: Client,
}

/// Runtime-resolved endpoints. It contains credentials in memory and therefore
/// intentionally has no `Debug` or serialization implementation.
pub struct BroadcastPreparedConfig {
    endpoints: Vec<RuntimeEndpoint>,
}

impl std::fmt::Debug for RuntimeEndpoint {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("RuntimeEndpoint")
            .field("url", &"<redacted>")
            .field("timeout", &self.timeout)
            .field("authenticated", &self.auth.is_some())
            .field("auth_header", &self.auth_header.as_str())
            .field("min_start_interval", &self.min_start_interval)
            .finish()
    }
}

struct WorkerRequest {
    request_id: u64,
    rpc_id: u64,
    body: Arc<String>,
    tx_hash: String,
    start_state: Arc<Mutex<WorkerTaskState>>,
    results: mpsc::Sender<WorkerResult>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum WorkerTaskState {
    Queued,
    Started,
    Cancelled,
}

struct WorkerResult {
    observation: EndpointObservation,
    accepted: bool,
}

struct EndpointWorker {
    sender: SyncSender<WorkerRequest>,
    join: Option<JoinHandle<()>>,
}

fn log_observation(observation: &EndpointObservation) {
    // Keep this payload deliberately limited to public, non-secret metadata.
    // Logging is isolated from the send path and never includes URL, key, or body.
    if let Ok(json) = serde_json::to_string(observation) {
        eprintln!("RH_BROADCAST_OBSERVATION {json}");
    }
}

/// Persistent bounded broadcaster. Its worker count is exactly endpoint count;
/// each worker has at most one queued request in addition to its active request.
pub(crate) struct ParallelBroadcaster {
    workers: Vec<EndpointWorker>,
    next_request_id: AtomicU64,
    observations: Arc<Mutex<VecDeque<EndpointObservation>>>,
    log_sender: SyncSender<EndpointObservation>,
    log_join: Option<JoinHandle<()>>,
    log_shutdown: Arc<AtomicBool>,
    log_dropped: Arc<AtomicU64>,
    shutdown: Arc<AtomicBool>,
}

impl ParallelBroadcaster {
    #[cfg(feature = "live")]
    pub(crate) fn new(config: BroadcastPreparedConfig) -> Self {
        Self::from_endpoints(config.endpoints)
    }

    #[cfg(feature = "test-mock")]
    pub(crate) fn new_test_mock(
        config: BroadcastConfig,
        roots: Vec<Vec<u8>>,
    ) -> Result<Self, BroadcastConfigError> {
        let config = config.prepare_with_roots(Some(roots))?;
        Ok(Self::from_endpoints(config.endpoints))
    }

    fn from_endpoints(endpoints: Vec<RuntimeEndpoint>) -> Self {
        let observations = Arc::new(Mutex::new(VecDeque::with_capacity(OBSERVATION_CAPACITY)));
        let shutdown = Arc::new(AtomicBool::new(false));
        let log_shutdown = Arc::new(AtomicBool::new(false));
        let log_dropped = Arc::new(AtomicU64::new(0));
        let (log_sender, log_receiver) = mpsc::sync_channel::<EndpointObservation>(256);
        let logger_stop = log_shutdown.clone();
        let logger_dropped = log_dropped.clone();
        let log_join = thread::Builder::new()
            .name("rh-broadcast-observation-log".to_string())
            .spawn(move || {
                loop {
                    match log_receiver.recv_timeout(Duration::from_millis(10)) {
                        Ok(observation) => log_observation(&observation),
                        Err(mpsc::RecvTimeoutError::Timeout)
                            if !logger_stop.load(Ordering::Acquire) => {}
                        Err(mpsc::RecvTimeoutError::Timeout) => break,
                        Err(mpsc::RecvTimeoutError::Disconnected) => break,
                    }
                }
                let dropped = logger_dropped.load(Ordering::Relaxed);
                if dropped > 0 {
                    eprintln!("RH_BROADCAST_OBSERVATION_DROPPED {{\"count\":{dropped}}}");
                }
            })
            .expect("failed to start bounded broadcast observation logger");
        let mut workers = Vec::with_capacity(endpoints.len());
        for (endpoint_index, endpoint) in endpoints.into_iter().enumerate() {
            let (sender, receiver) = mpsc::sync_channel(1);
            let obs = observations.clone();
            let logs = log_sender.clone();
            let dropped = log_dropped.clone();
            let stop = shutdown.clone();
            let join = thread::Builder::new()
                .name(format!("rh-broadcast-{endpoint_index}"))
                .spawn(move || {
                    endpoint_worker(endpoint_index, endpoint, receiver, obs, logs, dropped, stop)
                })
                .expect("failed to start bounded broadcast worker");
            workers.push(EndpointWorker {
                sender,
                join: Some(join),
            });
        }
        Self {
            workers,
            next_request_id: AtomicU64::new(1),
            observations,
            log_sender,
            log_join: Some(log_join),
            log_shutdown,
            log_dropped,
            shutdown,
        }
    }

    /// Send one immutable request to every available endpoint worker. Returns
    /// immediately on the first accepted response and only cancels queued work;
    /// an already-written request cannot be recalled, but remains the same tx.
    pub(crate) fn broadcast(
        &self,
        body: String,
        tx_hash: &str,
        rpc_id: u64,
    ) -> Result<(usize, usize, u64), String> {
        let request_id = self.next_request_id.fetch_add(1, Ordering::Relaxed);
        let body = Arc::new(body);
        let start = Instant::now();
        let (result_tx, results) = mpsc::channel();
        let mut task_states = Vec::with_capacity(self.workers.len());
        let mut completed = 0usize;

        for (endpoint_index, worker) in self.workers.iter().enumerate() {
            let start_state = Arc::new(Mutex::new(WorkerTaskState::Queued));
            task_states.push(start_state.clone());
            let request = WorkerRequest {
                request_id,
                rpc_id,
                body: body.clone(),
                tx_hash: tx_hash.to_string(),
                start_state,
                results: result_tx.clone(),
            };
            match worker.sender.try_send(request) {
                Ok(()) => {}
                Err(TrySendError::Full(_)) => {
                    completed += 1;
                    self.record(EndpointObservation {
                        endpoint_index,
                        request_id,
                        result: EndpointResultKind::QueueFull,
                        latency_ns: 0,
                    });
                }
                Err(TrySendError::Disconnected(_)) => {
                    completed += 1;
                    self.record(EndpointObservation {
                        endpoint_index,
                        request_id,
                        result: EndpointResultKind::TransportFailure,
                        latency_ns: 0,
                    });
                }
            }
        }

        while completed < self.workers.len() {
            let result = results
                .recv()
                .map_err(|_| "broadcast workers stopped".to_string())?;
            completed += 1;
            let observation = result.observation;
            let accepted = result.accepted;
            let winner = observation.endpoint_index;
            let latency_ns = start.elapsed().as_nanos().min(u64::MAX as u128) as u64;
            if accepted {
                for state in task_states {
                    if let Ok(mut state) = state.lock()
                        && *state == WorkerTaskState::Queued
                    {
                        *state = WorkerTaskState::Cancelled;
                    }
                }
                return Ok((winner, body.len(), latency_ns));
            }
        }

        Err("no endpoint accepted the transaction; transaction outcome is ambiguous".to_string())
    }

    pub(crate) fn observations(&self) -> Vec<EndpointObservation> {
        self.observations
            .lock()
            .map(|items| items.iter().cloned().collect())
            .unwrap_or_default()
    }

    fn record(&self, observation: EndpointObservation) {
        let log_observation = observation.clone();
        if let Ok(mut items) = self.observations.lock() {
            if items.len() == OBSERVATION_CAPACITY {
                items.pop_front();
            }
            items.push_back(observation);
        }
        // Never let diagnostic backpressure delay a send or first acceptance.
        if self.log_sender.try_send(log_observation).is_err() {
            self.log_dropped.fetch_add(1, Ordering::Relaxed);
        }
    }
}

fn ensure_rustls_provider() -> Result<(), BroadcastConfigError> {
    let ready = RUSTLS_PROVIDER_READY.get_or_init(|| {
        rustls::crypto::CryptoProvider::get_default().is_some()
            || rustls::crypto::ring::default_provider()
                .install_default()
                .is_ok()
    });
    if *ready {
        Ok(())
    } else {
        Err(BroadcastConfigError::TransportInit)
    }
}

impl Drop for ParallelBroadcaster {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::Release);
        for worker in self.workers.drain(..) {
            drop(worker.sender);
            if let Some(join) = worker.join {
                let _ = join.join();
            }
        }
        // Worker clones have been dropped after joins; closing drains queued logs.
        self.log_shutdown.store(true, Ordering::Release);
        if let Some(join) = self.log_join.take() {
            let _ = join.join();
        }
    }
}

fn endpoint_worker(
    endpoint_index: usize,
    endpoint: RuntimeEndpoint,
    requests: Receiver<WorkerRequest>,
    observations: Arc<Mutex<VecDeque<EndpointObservation>>>,
    log_sender: SyncSender<EndpointObservation>,
    log_dropped: Arc<AtomicU64>,
    shutdown: Arc<AtomicBool>,
) {
    let mut last_started: Option<Instant> = None;
    while !shutdown.load(Ordering::Acquire) {
        let request = match requests.recv() {
            Ok(request) => request,
            Err(_) => break,
        };
        let start = Instant::now();
        let can_start = if let Ok(mut state) = request.start_state.lock() {
            if *state == WorkerTaskState::Queued && !shutdown.load(Ordering::Acquire) {
                *state = WorkerTaskState::Started;
                true
            } else {
                *state = WorkerTaskState::Cancelled;
                false
            }
        } else {
            false
        };
        let result = if !can_start {
            EndpointResultKind::CancelledBeforeStart
        } else {
            send_one(
                &endpoint,
                &request.body,
                &request.tx_hash,
                request.rpc_id,
                &mut last_started,
            )
        };
        let latency_ns = start.elapsed().as_nanos().min(u64::MAX as u128) as u64;
        let accepted = matches!(
            result,
            EndpointResultKind::AcceptedHash | EndpointResultKind::AlreadyKnown
        );
        let observation = EndpointObservation {
            endpoint_index,
            request_id: request.request_id,
            result,
            latency_ns,
        };
        let observation_for_log = observation.clone();
        if let Ok(mut items) = observations.lock() {
            if items.len() == OBSERVATION_CAPACITY {
                items.pop_front();
            }
            items.push_back(observation.clone());
        }
        // Publish the result first: diagnostic output must not delay first-accept return.
        let _ = request.results.send(WorkerResult {
            observation,
            accepted,
        });
        if log_sender.try_send(observation_for_log).is_err() {
            log_dropped.fetch_add(1, Ordering::Relaxed);
        }
    }
}

fn admit_endpoint_start(
    min_interval: Option<Duration>,
    last_started: &mut Option<Instant>,
    now: Instant,
) -> bool {
    let Some(min_interval) = min_interval else {
        return true;
    };
    if last_started.is_some_and(|last| now.saturating_duration_since(last) < min_interval) {
        return false;
    }
    *last_started = Some(now);
    true
}

fn send_one(
    endpoint: &RuntimeEndpoint,
    body: &str,
    expected_hash: &str,
    expected_rpc_id: u64,
    last_started: &mut Option<Instant>,
) -> EndpointResultKind {
    let mut request = endpoint
        .client
        .post(&endpoint.url)
        .header(CONTENT_TYPE, "application/json")
        .body(body.to_string());
    if let Some(auth) = &endpoint.auth {
        request = request.header(endpoint.auth_header.clone(), auth.clone());
    }
    // Admit as close as possible to reqwest's actual send boundary. A blocked
    // endpoint is skipped immediately; other endpoint workers remain free.
    if !admit_endpoint_start(endpoint.min_start_interval, last_started, Instant::now()) {
        return EndpointResultKind::RateLimited;
    }
    let mut response = match request.send() {
        Ok(response) => response,
        Err(error) if error.is_timeout() => return EndpointResultKind::Timeout,
        Err(error) if error.is_connect() => return EndpointResultKind::ConnectFailure,
        Err(_) => return EndpointResultKind::TransportFailure,
    };
    if response.status().as_u16() != 200 {
        return EndpointResultKind::Rejected;
    }
    let mut bytes = Vec::with_capacity(1024);
    let read_result = response
        .by_ref()
        .take((MAX_RESPONSE_BYTES + 1) as u64)
        .read_to_end(&mut bytes);
    if let Err(error) = read_result {
        return if error.kind() == std::io::ErrorKind::TimedOut {
            EndpointResultKind::Timeout
        } else {
            EndpointResultKind::TransportFailure
        };
    }
    if bytes.len() > MAX_RESPONSE_BYTES {
        return EndpointResultKind::InvalidResponse;
    }
    let body = match std::str::from_utf8(&bytes) {
        Ok(body) => body,
        Err(_) => return EndpointResultKind::InvalidResponse,
    };
    let parsed: serde_json::Value = match serde_json::from_str(body) {
        Ok(value) => value,
        Err(_) => return EndpointResultKind::InvalidResponse,
    };
    if parsed.get("jsonrpc").and_then(serde_json::Value::as_str) != Some("2.0")
        || parsed.get("id").and_then(serde_json::Value::as_u64) != Some(expected_rpc_id)
    {
        return EndpointResultKind::InvalidResponse;
    }
    match classify_response(200, body, expected_hash) {
        ResponseClassification::Ok { .. } => EndpointResultKind::AcceptedHash,
        ResponseClassification::AlreadyKnown { message }
            if parsed
                .get("error")
                .and_then(|error| error.get("code"))
                .and_then(serde_json::Value::as_i64)
                == Some(-32000)
                && is_exact_already_known(&message) =>
        {
            EndpointResultKind::AlreadyKnown
        }
        ResponseClassification::ConditionalRejected { .. }
        | ResponseClassification::NonceTooLow { .. }
        | ResponseClassification::AlreadyKnown { .. }
        | ResponseClassification::InsufficientFunds { .. }
        | ResponseClassification::UnexpectedRpcError { .. } => EndpointResultKind::Rejected,
        ResponseClassification::Garbage { .. } | ResponseClassification::TransportError { .. } => {
            EndpointResultKind::InvalidResponse
        }
    }
}

fn is_exact_already_known(message: &str) -> bool {
    let lower = message.to_ascii_lowercase();
    matches!(
        lower.trim(),
        "already known" | "known transaction" | "transaction already in pool" | "already imported"
    )
}

fn looks_like_inline_secret_segment(segment: &str) -> bool {
    let lower = segment.to_ascii_lowercase();
    ["api-key", "apikey", "token", "secret", "credential", "auth"]
        .iter()
        .any(|marker| lower.contains(marker))
        || (segment.len() >= 24
            && segment
                .chars()
                .all(|ch| ch.is_ascii_alphanumeric() || ch == '-' || ch == '_'))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn endpoint(url: &str) -> BroadcastEndpointConfig {
        BroadcastEndpointConfig {
            url: url.to_string(),
            url_env: None,
            api_key_file: None,
            api_key_header: ApiKeyHeader::default(),
            auth_header_env: None,
            auth_value_env: None,
            provider: BroadcastProvider::Generic,
            provider_region: None,
            min_start_interval_ms: None,
            timeout_ms: 200,
        }
    }

    #[test]
    fn config_requires_multiple_verified_https_urls_without_inline_credentials() {
        let good = BroadcastConfig {
            endpoints: vec![
                endpoint("https://rpc-one.invalid/"),
                endpoint("https://rpc-two.invalid/"),
            ],
        };
        assert!(good.validate().is_ok());
        for bad in [
            "http://rpc-one.invalid/",
            "https://user:secret@rpc-one.invalid/",
            "https://:secret@rpc-one.invalid/",
            "https://rpc-one.invalid/?apikey=secret",
            "https://rpc-one.invalid/#secret",
            "https://rpc-one.invalid/v1/api-key/opaque",
            "https://rpc-one.invalid/v1/0123456789abcdefghijklmn",
        ] {
            let config = BroadcastConfig {
                endpoints: vec![endpoint(bad), endpoint("https://rpc-two.invalid/")],
            };
            assert_eq!(
                config.validate(),
                Err(BroadcastConfigError::InvalidEndpoint)
            );
            assert_eq!(
                config
                    .clone()
                    .prepare_with_lookup(None, &|_| None)
                    .err()
                    .expect("userinfo URL should be rejected"),
                BroadcastConfigError::InvalidEndpoint
            );
        }
        assert!(!format!("{:?}", good).contains("rpc-one"));
    }

    #[test]
    fn environment_references_resolve_only_from_runtime_environment_and_redact_values() {
        let config = BroadcastConfig {
            endpoints: vec![
                BroadcastEndpointConfig {
                    url: String::new(),
                    url_env: Some("T016_EIRA_URL".to_string()),
                    api_key_file: None,
                    api_key_header: ApiKeyHeader::default(),
                    auth_header_env: Some("T016_EIRA_AUTH_HEADER".to_string()),
                    auth_value_env: Some("T016_EIRA_AUTH_VALUE".to_string()),
                    provider: BroadcastProvider::Generic,
                    provider_region: None,
                    min_start_interval_ms: None,
                    timeout_ms: 300,
                },
                endpoint("https://rpc-two.invalid/"),
            ],
        };
        let env = std::collections::HashMap::from([
            (
                "T016_EIRA_URL",
                "https://eira.invalid/send?apikey=opaque-token".to_string(),
            ),
            ("T016_EIRA_AUTH_HEADER", "X-Api-Key".to_string()),
            ("T016_EIRA_AUTH_VALUE", "opaque-auth-value".to_string()),
        ]);
        let lookup = |name: &str| env.get(name).cloned();
        assert!(config.validate_runtime_with(&lookup).is_ok());
        let (header, value) = auth_for_endpoint_with(&config.endpoints[0], &lookup).unwrap();
        assert_eq!(header.as_str(), "x-api-key");
        assert_eq!(value.unwrap().to_str().unwrap(), "opaque-auth-value");
        let prepared = config.clone().prepare_with_lookup(None, &lookup).unwrap();
        assert!(prepared.endpoints[0].url.contains("opaque-token"));
        assert_eq!(prepared.endpoints[0].auth_header.as_str(), "x-api-key");
        assert_eq!(
            prepared.endpoints[0]
                .auth
                .as_ref()
                .unwrap()
                .to_str()
                .unwrap(),
            "opaque-auth-value"
        );

        let debug = format!("{config:?}");
        assert!(!debug.contains("eira.invalid"));
        assert!(!debug.contains("opaque"));
        assert_eq!(
            resolve_url_with(&config.endpoints[0], &|_| None),
            Err(BroadcastConfigError::InvalidEndpoint)
        );
        assert_eq!(
            auth_for_endpoint_with(&config.endpoints[0], &|_| None),
            Err(BroadcastConfigError::ApiKeyFile)
        );

        let unsafe_header = |name: &str| match name {
            "T016_EIRA_AUTH_HEADER" => Some("Host".to_string()),
            _ => env.get(name).cloned(),
        };
        assert_eq!(
            auth_for_endpoint_with(&config.endpoints[0], &unsafe_header),
            Err(BroadcastConfigError::ApiKeyValue)
        );
        let empty_auth = |name: &str| match name {
            "T016_EIRA_AUTH_VALUE" => Some(String::new()),
            _ => None,
        };
        assert!(
            auth_for_endpoint_with(&config.endpoints[0], &empty_auth)
                .unwrap()
                .1
                .is_none()
        );

        for bad_url in [
            "https://opaque-user:opaque-pass@eira.invalid/send?apikey=toy-token",
            "https://:opaque-pass@eira.invalid/send?apikey=toy-token",
        ] {
            let unsafe_url = |name: &str| match name {
                "T016_EIRA_URL" => Some(bad_url.to_string()),
                _ => env.get(name).cloned(),
            };
            assert_eq!(
                config.validate_runtime_with(&unsafe_url),
                Err(BroadcastConfigError::InvalidEndpoint)
            );
            assert_eq!(
                config
                    .clone()
                    .prepare_with_lookup(None, &unsafe_url)
                    .err()
                    .expect("userinfo URL should be rejected"),
                BroadcastConfigError::InvalidEndpoint
            );
            assert!(!format!("{config:?}").contains("opaque-user"));
            assert!(!format!("{config:?}").contains("opaque-pass"));
        }
    }

    #[test]
    fn public_config_read_validates_environment_reference_names_without_resolving_secrets() {
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "rh-broadcast-config-{}-{nonce}.json",
            std::process::id()
        ));
        fs::write(
            &path,
            r#"{"endpoints":[{"url_env":"T016_MISSING_PROVIDER_URL","auth_header_env":"T016_MISSING_HEADER","auth_value_env":"T016_MISSING_AUTH","timeout_ms":300},{"url":"https://rpc-two.invalid/","timeout_ms":300}]}"#,
        )
        .unwrap();
        let config = BroadcastConfig::read(&path)
            .expect("public config validation must not resolve runtime secret env vars");
        assert_eq!(config.endpoints.len(), 2);
    }

    #[test]
    fn already_known_acceptance_is_narrow_and_does_not_accept_replacement_underpriced() {
        assert!(is_exact_already_known("already known"));
        assert!(is_exact_already_known("known transaction"));
        assert!(!is_exact_already_known("not already known"));
        assert!(!is_exact_already_known(
            "this transaction is not already imported"
        ));
        assert!(!is_exact_already_known(
            "replacement transaction underpriced"
        ));
        assert!(!is_exact_already_known("nonce too low"));
        assert!(!is_exact_already_known("-32006"));
    }

    #[test]
    fn authorization_bearer_is_normalized_without_double_prefix() {
        assert_eq!(
            authorization_value(" raw-token ").unwrap(),
            "Bearer raw-token"
        );
        assert_eq!(
            authorization_value("Bearer raw-token").unwrap(),
            "Bearer raw-token"
        );
        assert_eq!(
            authorization_value("bearer raw-token").unwrap(),
            "Bearer raw-token"
        );
        assert_eq!(
            authorization_value("Bearer   raw-token").unwrap(),
            "Bearer raw-token"
        );
        assert_eq!(
            authorization_value("Bearer   "),
            Err(BroadcastConfigError::ApiKeyValue)
        );
        assert_eq!(
            authorization_value("x-api-key-value").unwrap(),
            "Bearer x-api-key-value"
        );
        assert_eq!(
            normalize_authorization_value("raw-token")
                .unwrap()
                .to_str()
                .unwrap(),
            "Bearer raw-token"
        );

        let mut blockrazor = endpoint("https://us.robinhood.blockrazor.io/");
        blockrazor.provider = BroadcastProvider::Blockrazor;
        blockrazor.auth_value_env = Some("T016_BR_VALUE".to_string());
        blockrazor.auth_header_env = Some("T016_BR_HEADER".to_string());
        blockrazor.auth_value_env = Some("T016_BR_VALUE".to_string());
        let env = std::collections::HashMap::from([
            ("T016_BR_HEADER", "X-Api-Key".to_string()),
            ("T016_BR_VALUE", "Bearer already-prefixed".to_string()),
        ]);
        let (header, value) = auth_for_endpoint_with(&blockrazor, &|name| env.get(name).cloned())
            .expect("Blockrazor contract overrides a legacy custom header");
        assert_eq!(header, AUTHORIZATION);
        assert_eq!(value.unwrap().to_str().unwrap(), "Bearer already-prefixed");

        let mut missing_auth = endpoint("https://us.robinhood.blockrazor.io/");
        missing_auth.provider = BroadcastProvider::Blockrazor;
        let missing_auth_config = BroadcastConfig {
            endpoints: vec![missing_auth.clone(), endpoint("https://rpc-two.invalid/")],
        };
        assert_eq!(
            missing_auth_config.validate(),
            Err(BroadcastConfigError::InvalidConfig)
        );
        assert_eq!(
            auth_for_endpoint_with(&missing_auth, &|_| None),
            Err(BroadcastConfigError::ApiKeyFile)
        );
        missing_auth.auth_value_env = Some("T016_BR_VALUE".to_string());
        assert_eq!(
            auth_for_endpoint_with(&missing_auth, &|_| Some("  \t".to_string())),
            Err(BroadcastConfigError::ApiKeyValue)
        );
        assert_eq!(
            auth_for_endpoint_with(&missing_auth, &|_| Some("Bearer   ".to_string())),
            Err(BroadcastConfigError::ApiKeyValue)
        );
    }

    #[test]
    fn blockrazor_region_is_derived_in_memory_from_a_validated_environment_url() {
        let config = BroadcastConfig {
            endpoints: vec![
                BroadcastEndpointConfig {
                    url: String::new(),
                    url_env: Some("T016_BR_URL".to_string()),
                    api_key_file: None,
                    api_key_header: ApiKeyHeader::XApiKey,
                    auth_header_env: Some("T016_BR_OLD_HEADER".to_string()),
                    auth_value_env: Some("T016_BR_VALUE".to_string()),
                    provider: BroadcastProvider::Blockrazor,
                    provider_region: Some(BroadcastRegion::Ohio),
                    min_start_interval_ms: None,
                    timeout_ms: 500,
                },
                endpoint("https://rpc-two.invalid/"),
            ],
        };
        let env = std::collections::HashMap::from([
            (
                "T016_BR_URL",
                "https://robinhood.blockrazor.io/path/private?key=toy-only".to_string(),
            ),
            ("T016_BR_OLD_HEADER", "X-Api-Key".to_string()),
            ("T016_BR_VALUE", "raw-toy-token".to_string()),
        ]);
        let prepared = config
            .prepare_with_lookup(None, &|name| env.get(name).cloned())
            .expect("official source host should be region-routable");
        let runtime_endpoint = &prepared.endpoints[0];
        let url = Url::parse(&runtime_endpoint.url).unwrap();
        assert_eq!(url.host_str(), Some("us.robinhood.blockrazor.io"));
        assert_eq!(url.path(), "/path/private");
        assert_eq!(url.query(), Some("key=toy-only"));
        assert_eq!(runtime_endpoint.auth_header, AUTHORIZATION);
        assert_eq!(
            runtime_endpoint.auth.as_ref().unwrap().to_str().unwrap(),
            "Bearer raw-toy-token"
        );
        assert_eq!(
            runtime_endpoint.min_start_interval,
            Some(Duration::from_millis(BLOCKRAZOR_MIN_START_INTERVAL_MS))
        );

        let invalid = BroadcastConfig {
            endpoints: vec![
                BroadcastEndpointConfig {
                    url: String::new(),
                    url_env: Some("T016_BR_URL".to_string()),
                    api_key_file: None,
                    api_key_header: ApiKeyHeader::default(),
                    auth_header_env: None,
                    auth_value_env: Some("T016_BR_VALUE".to_string()),
                    provider: BroadcastProvider::Blockrazor,
                    provider_region: Some(BroadcastRegion::Ohio),
                    min_start_interval_ms: None,
                    timeout_ms: 500,
                },
                endpoint("https://rpc-two.invalid/"),
            ],
        };
        let invalid_env = std::collections::HashMap::from([
            (
                "T016_BR_URL",
                "https://attacker.example/path?key=toy-only".to_string(),
            ),
            ("T016_BR_VALUE", "toy-token".to_string()),
        ]);
        assert!(matches!(
            invalid.prepare_with_lookup(None, &|name| invalid_env.get(name).cloned()),
            Err(BroadcastConfigError::InvalidEndpoint)
        ));
    }

    #[test]
    fn blockrazor_alias_defaults_to_five_seconds_and_rejects_short_intervals() {
        let mut blockrazor = endpoint("https://us.robinhood.blockrazor.io/");
        blockrazor.provider = BroadcastProvider::Blockrazor;
        blockrazor.auth_value_env = Some("T016_BR_VALUE".to_string());
        assert!(effective_start_interval(&blockrazor).unwrap() >= Duration::from_secs(5));
        assert!(
            apply_provider_region(
                &mut Url::parse("https://us.robinhood.blockrazor.io/").unwrap(),
                blockrazor.provider,
                None,
                false
            )
            .is_ok()
        );
        assert_eq!(
            apply_provider_region(
                &mut Url::parse("https://us.robinhood.blockrazor.io/").unwrap(),
                BroadcastProvider::Generic,
                None,
                false
            ),
            Err(BroadcastConfigError::InvalidEndpoint)
        );
        assert_eq!(
            apply_provider_region(
                &mut Url::parse("https://rpc.example.net/").unwrap(),
                BroadcastProvider::Blockrazor,
                None,
                false
            ),
            Err(BroadcastConfigError::InvalidEndpoint)
        );

        let mut global_url =
            Url::parse("https://robinhood.blockrazor.io/v1/opaque-path?auth=opaque-query").unwrap();
        apply_provider_region(
            &mut global_url,
            BroadcastProvider::Blockrazor,
            Some(BroadcastRegion::Ohio),
            false,
        )
        .unwrap();
        assert_eq!(global_url.host_str(), Some("us.robinhood.blockrazor.io"));
        assert_eq!(global_url.path(), "/v1/opaque-path");
        assert_eq!(global_url.query(), Some("auth=opaque-query"));

        assert_eq!(
            apply_provider_region(
                &mut Url::parse("http://robinhood.blockrazor.io/").unwrap(),
                BroadcastProvider::Blockrazor,
                Some(BroadcastRegion::Ohio),
                false
            ),
            Err(BroadcastConfigError::InvalidEndpoint)
        );
        assert_eq!(
            apply_provider_region(
                &mut Url::parse("https://robinhood.blockrazor.io:8443/").unwrap(),
                BroadcastProvider::Blockrazor,
                Some(BroadcastRegion::Ohio),
                false
            ),
            Err(BroadcastConfigError::InvalidEndpoint)
        );
        let mut generic = endpoint("https://rpc.example.net/");
        generic.provider_region = Some(BroadcastRegion::Ohio);
        assert_eq!(
            BroadcastConfig {
                endpoints: vec![generic, endpoint("https://rpc-two.invalid/")],
            }
            .validate(),
            Err(BroadcastConfigError::InvalidConfig)
        );

        blockrazor.min_start_interval_ms = Some(4_999);
        let config = BroadcastConfig {
            endpoints: vec![blockrazor, endpoint("https://rpc-two.invalid/")],
        };
        assert_eq!(
            config.validate(),
            Err(BroadcastConfigError::RateLimitInterval)
        );

        let mut blockrazor_one = endpoint("https://robinhood.blockrazor.io/");
        blockrazor_one.provider = BroadcastProvider::Blockrazor;
        blockrazor_one.auth_value_env = Some("T016_BR_VALUE".to_string());
        let blockrazor_two = blockrazor_one.clone();
        assert_eq!(
            BroadcastConfig {
                endpoints: vec![blockrazor_one, blockrazor_two],
            }
            .validate(),
            Err(BroadcastConfigError::InvalidConfig)
        );
    }

    #[test]
    fn rate_start_gate_skips_without_reserving_and_admits_at_exact_boundary() {
        let interval = effective_start_interval(&BroadcastEndpointConfig {
            provider: BroadcastProvider::Blockrazor,
            ..endpoint("https://us.robinhood.blockrazor.io/")
        })
        .unwrap();
        let start = Instant::now();
        let mut last_started = None;
        assert!(admit_endpoint_start(
            Some(interval),
            &mut last_started,
            start
        ));
        assert!(!admit_endpoint_start(
            Some(interval),
            &mut last_started,
            start + interval - Duration::from_nanos(1)
        ));
        assert_eq!(
            last_started,
            Some(start),
            "a skipped send must not reserve a slot"
        );
        assert!(admit_endpoint_start(
            Some(interval),
            &mut last_started,
            start + interval
        ));
        assert_eq!(last_started, Some(start + interval));
        assert!(admit_endpoint_start(None, &mut last_started, start));
    }
}

#[cfg(all(feature = "test-mock", test))]
mod mock_tests {
    use super::*;
    use crate::mock_server::{MockServerResponse, MockTlsServer};
    #[cfg(unix)]
    use std::os::unix::fs::PermissionsExt;

    const TX_HASH: &str = "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890";

    fn endpoint(url: String, timeout_ms: u64) -> BroadcastEndpointConfig {
        BroadcastEndpointConfig {
            url,
            url_env: None,
            api_key_file: None,
            api_key_header: ApiKeyHeader::default(),
            auth_header_env: None,
            auth_value_env: None,
            provider: BroadcastProvider::Generic,
            provider_region: None,
            min_start_interval_ms: None,
            timeout_ms,
        }
    }

    fn config(urls: Vec<String>, timeout_ms: u64) -> BroadcastConfig {
        BroadcastConfig {
            endpoints: urls
                .into_iter()
                .map(|url| endpoint(url, timeout_ms))
                .collect(),
        }
    }

    fn endpoint_url(server: &MockTlsServer) -> String {
        format!("https://127.0.0.1:{}/", server.addr().port())
    }

    fn request_body(bytes: &[u8]) -> String {
        let request = std::str::from_utf8(bytes).expect("mock request should be UTF-8");
        request
            .split_once("\r\n\r\n")
            .expect("request headers should be present")
            .1
            .to_string()
    }

    fn await_requests(server: &MockTlsServer, count: usize) {
        let deadline = Instant::now() + Duration::from_secs(1);
        while server.request_count() < count && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(5));
        }
        assert!(
            server.request_count() >= count,
            "mock endpoint did not receive all requests"
        );
    }

    fn await_observation(
        broadcaster: &ParallelBroadcaster,
        request_id: u64,
        endpoint_index: usize,
        expected: EndpointResultKind,
    ) {
        let deadline = Instant::now() + Duration::from_secs(1);
        while !broadcaster.observations().iter().any(|item| {
            item.request_id == request_id
                && item.endpoint_index == endpoint_index
                && item.result == expected
        }) && Instant::now() < deadline
        {
            thread::sleep(Duration::from_millis(5));
        }
        assert!(broadcaster.observations().iter().any(|item| {
            item.request_id == request_id
                && item.endpoint_index == endpoint_index
                && item.result == expected
        }));
    }

    #[test]
    fn blockrazor_rate_limit_skips_only_that_endpoint_without_delaying_other_rpc() {
        let blockrazor = MockTlsServer::start();
        let sequencer = MockTlsServer::start();
        blockrazor.register_wildcard_tx_hash(TX_HASH);
        sequencer.register_wildcard_tx_hash(TX_HASH);
        let mut config = config(
            vec![endpoint_url(&blockrazor), endpoint_url(&sequencer)],
            1_000,
        );
        config.endpoints[0].min_start_interval_ms = Some(BLOCKRAZOR_MIN_START_INTERVAL_MS);
        let roots = vec![
            blockrazor.certificate_der_for_test(),
            sequencer.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(config, roots)
            .expect("test-mock endpoints may use loopback hostnames");
        let first = format!(
            r#"{{"jsonrpc":"2.0","id":1,"method":"{}","params":["0xdeadbeef"]}}"#,
            concat!("eth_send", "RawTransaction")
        );
        broadcaster
            .broadcast(first, TX_HASH, 1)
            .expect("first broadcast is accepted");
        await_requests(&blockrazor, 1);
        await_requests(&sequencer, 1);
        await_observation(&broadcaster, 1, 0, EndpointResultKind::AcceptedHash);
        await_observation(&broadcaster, 1, 1, EndpointResultKind::AcceptedHash);

        let second = format!(
            r#"{{"jsonrpc":"2.0","id":2,"method":"{}","params":["0xdeadbeef"]}}"#,
            concat!("eth_send", "RawTransaction")
        );
        let start = Instant::now();
        broadcaster
            .broadcast(second, TX_HASH, 2)
            .expect("sequencer acceptance succeeds while Blockrazor is skipped");
        assert!(start.elapsed() < Duration::from_secs(1));
        await_observation(&broadcaster, 2, 0, EndpointResultKind::RateLimited);
        await_observation(&broadcaster, 2, 1, EndpointResultKind::AcceptedHash);
        assert_eq!(
            blockrazor.request_count(),
            1,
            "busy Blockrazor was not sent"
        );
        assert_eq!(
            sequencer.request_count(),
            2,
            "other endpoint was not delayed/skipped"
        );
    }

    #[test]
    fn parallel_broadcast_sends_identical_signed_body_and_returns_before_slow_loser() {
        let fast = MockTlsServer::start();
        let slow = MockTlsServer::start();
        fast.register_tx(&[0xde, 0xad, 0xbe, 0xef], TX_HASH);
        slow.register_tx(&[0xde, 0xad, 0xbe, 0xef], TX_HASH);
        slow.set_response_delay_for_test(Duration::from_millis(700));
        let config = config(vec![endpoint_url(&fast), endpoint_url(&slow)], 2_000);
        let roots = vec![
            fast.certificate_der_for_test(),
            slow.certificate_der_for_test(),
        ];
        let broadcaster =
            ParallelBroadcaster::new_test_mock(config, roots).expect("valid test endpoints");
        let body = format!(
            r#"{{"jsonrpc":"2.0","id":7,"method":"{}","params":["0xdeadbeef"]}}"#,
            concat!("eth_send", "RawTransaction")
        );

        let start = Instant::now();
        let outcome = broadcaster
            .broadcast(body.clone(), TX_HASH, 7)
            .expect("matching hash accepted");
        let elapsed = start.elapsed();
        assert_eq!(outcome.0, 0, "fast endpoint should win");
        assert_eq!(outcome.1, body.len());
        assert!(
            elapsed < Duration::from_millis(500),
            "winner waited for loser: {elapsed:?}"
        );
        await_requests(&fast, 1);
        await_requests(&slow, 1);
        let fast_body = request_body(&fast.received_requests()[0]);
        let slow_body = request_body(&slow.received_requests()[0]);
        assert_eq!(fast_body, body);
        assert_eq!(slow_body, body);
        assert_eq!(
            fast_body, slow_body,
            "all endpoints must receive identical signed bytes"
        );

        let second_hash = "0x0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
        fast.register_tx(&[0xbe, 0xef], second_hash);
        slow.register_tx(&[0xbe, 0xef], second_hash);
        let second_body = format!(
            r#"{{"jsonrpc":"2.0","id":8,"method":"{}","params":["0xbeef"]}}"#,
            concat!("eth_send", "RawTransaction")
        );
        broadcaster
            .broadcast(second_body, second_hash, 8)
            .expect("second signed transaction accepted by available endpoint");
        let third_hash = "0x1111111111111111111111111111111111111111111111111111111111111111";
        fast.register_tx(&[0xca, 0xfe], third_hash);
        let third_body = format!(
            r#"{{"jsonrpc":"2.0","id":9,"method":"{}","params":["0xcafe"]}}"#,
            concat!("eth_send", "RawTransaction")
        );
        broadcaster
            .broadcast(third_body, third_hash, 9)
            .expect("third request uses the ready endpoint while the slow worker is bounded");
        assert!(
            broadcaster
                .observations()
                .iter()
                .any(|item| item.result == EndpointResultKind::QueueFull),
            "a busy endpoint must produce a bounded backpressure observation"
        );
        let cancel_deadline = Instant::now() + Duration::from_secs(1);
        while !broadcaster.observations().iter().any(|item| {
            item.request_id == 2 && item.result == EndpointResultKind::CancelledBeforeStart
        }) && Instant::now() < cancel_deadline
        {
            thread::sleep(Duration::from_millis(10));
        }
        assert!(
            broadcaster
                .observations()
                .iter()
                .any(|item| item.request_id == 2
                    && item.result == EndpointResultKind::CancelledBeforeStart),
            "queued loser should be cancelled before it reaches the endpoint"
        );
        assert_eq!(
            slow.request_count(),
            1,
            "cancelled queued request must not be sent later"
        );
        let mut unique = std::collections::HashSet::new();
        for observation in broadcaster.observations() {
            assert!(
                unique.insert((observation.request_id, observation.endpoint_index)),
                "one endpoint should create one observation per request"
            );
        }
    }

    #[test]
    fn strict_acceptance_accepts_already_known_but_rejects_wrong_hash_and_redirects() {
        let known = MockTlsServer::start();
        known.set_response_mode(MockServerResponse::FixedJson(
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"already known"}}"#
                .to_string(),
        ));
        let known_config = config(vec![endpoint_url(&known), endpoint_url(&known)], 500);
        let roots = vec![
            known.certificate_der_for_test(),
            known.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(known_config, roots).unwrap();
        let accepted = broadcaster
            .broadcast("{\"jsonrpc\":\"2.0\",\"id\":1}".to_string(), TX_HASH, 1)
            .expect("already-known is acceptance of this identical raw transaction");
        assert!(accepted.0 < 2);
        drop(broadcaster);

        let eira_duplicate = MockTlsServer::start();
        eira_duplicate.set_response_mode(MockServerResponse::FixedJson(
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32006,"message":"already known"}}"#
                .to_string(),
        ));
        let duplicate_config = config(
            vec![endpoint_url(&eira_duplicate), endpoint_url(&eira_duplicate)],
            500,
        );
        let roots = vec![
            eira_duplicate.certificate_der_for_test(),
            eira_duplicate.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(duplicate_config, roots).unwrap();
        assert!(
            broadcaster
                .broadcast("{\"jsonrpc\":\"2.0\",\"id\":1}".to_string(), TX_HASH, 1)
                .is_err(),
            "Eira -32006 duplicate response does not prove this endpoint accepted first"
        );
        assert!(
            broadcaster
                .observations()
                .iter()
                .all(|item| item.result == EndpointResultKind::Rejected)
        );
        drop(broadcaster);

        let wrong_id = MockTlsServer::start();
        wrong_id.set_response_mode(MockServerResponse::FixedJson(format!(
            r#"{{"jsonrpc":"2.0","id":2,"result":"{}"}}"#,
            TX_HASH
        )));
        let wrong_id_config = config(vec![endpoint_url(&wrong_id), endpoint_url(&wrong_id)], 500);
        let roots = vec![
            wrong_id.certificate_der_for_test(),
            wrong_id.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(wrong_id_config, roots).unwrap();
        assert!(
            broadcaster
                .broadcast("{\"jsonrpc\":\"2.0\",\"id\":1}".to_string(), TX_HASH, 1)
                .is_err(),
            "matching result hash with a mismatched JSON-RPC id is not acceptance"
        );
        assert!(
            broadcaster
                .observations()
                .iter()
                .all(|item| item.result == EndpointResultKind::InvalidResponse)
        );
        drop(broadcaster);

        let wrong = MockTlsServer::start();
        wrong.set_response_mode(MockServerResponse::FixedJson(
            r#"{"jsonrpc":"2.0","id":1,"result":"0x0000000000000000000000000000000000000000000000000000000000000000"}"#.to_string(),
        ));
        let wrong_config = config(vec![endpoint_url(&wrong), endpoint_url(&wrong)], 500);
        let roots = vec![
            wrong.certificate_der_for_test(),
            wrong.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(wrong_config, roots).unwrap();
        assert!(
            broadcaster
                .broadcast("{\"jsonrpc\":\"2.0\",\"id\":1}".to_string(), TX_HASH, 1)
                .is_err()
        );
        assert!(
            broadcaster
                .observations()
                .iter()
                .any(|item| item.result == EndpointResultKind::InvalidResponse)
        );
        drop(broadcaster);

        let redirect = MockTlsServer::start();
        let target = MockTlsServer::start();
        redirect.set_response_mode(MockServerResponse::HttpRedirect(endpoint_url(&target)));
        let redirect_config = config(vec![endpoint_url(&redirect), endpoint_url(&redirect)], 500);
        let roots = vec![
            redirect.certificate_der_for_test(),
            redirect.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(redirect_config, roots).unwrap();
        assert!(
            broadcaster
                .broadcast("{\"jsonrpc\":\"2.0\",\"id\":1}".to_string(), TX_HASH, 1)
                .is_err()
        );
        assert_eq!(
            target.request_count(),
            0,
            "redirect target must never receive transaction bytes"
        );
    }

    #[test]
    fn x_api_key_is_loaded_from_file_and_never_exposed_by_config_debug() {
        let key_path =
            std::env::temp_dir().join(format!("rh-t016-test-key-{}", std::process::id()));
        let config_path =
            std::env::temp_dir().join(format!("rh-t016-test-config-{}.json", std::process::id()));
        let fake_key = "t016-local-test-key-only";
        fs::write(&key_path, fake_key).expect("write loopback-only test key fixture");
        #[cfg(unix)]
        fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600))
            .expect("restrict loopback-only test key fixture");
        let json = serde_json::json!({"endpoints": [
            {"url": "https://127.0.0.1:1/", "api_key_file": key_path, "api_key_header": "x_api_key", "timeout_ms": 200},
            {"url": "https://127.0.0.1:2/", "timeout_ms": 200}
        ]});
        fs::write(&config_path, serde_json::to_vec(&json).unwrap())
            .expect("write test config fixture");
        let config = BroadcastConfig::read(&config_path).expect("read file-reference config");
        assert!(!format!("{config:?}").contains(fake_key));

        let keyed = MockTlsServer::start();
        let unkeyed = MockTlsServer::start();
        keyed.register_tx(&[0x44], TX_HASH);
        unkeyed.register_tx(&[0x44], TX_HASH);
        let config = BroadcastConfig {
            endpoints: vec![
                BroadcastEndpointConfig {
                    url: endpoint_url(&keyed),
                    url_env: None,
                    api_key_file: Some(key_path),
                    api_key_header: ApiKeyHeader::XApiKey,
                    auth_header_env: None,
                    auth_value_env: None,
                    provider: BroadcastProvider::Generic,
                    provider_region: None,
                    min_start_interval_ms: None,
                    timeout_ms: 500,
                },
                endpoint(endpoint_url(&unkeyed), 500),
            ],
        };
        let roots = vec![
            keyed.certificate_der_for_test(),
            unkeyed.certificate_der_for_test(),
        ];
        let broadcaster = ParallelBroadcaster::new_test_mock(config, roots).unwrap();
        broadcaster
            .broadcast(
                format!(
                    r#"{{"jsonrpc":"2.0","id":21,"method":"{}","params":["0x44"]}}"#,
                    concat!("eth_send", "RawTransaction")
                ),
                TX_HASH,
                21,
            )
            .expect("loopback endpoint accepted matching transaction hash");
        await_requests(&keyed, 1);
        await_requests(&unkeyed, 1);
        let keyed_request = String::from_utf8(keyed.received_requests()[0].clone()).unwrap();
        let unkeyed_request = String::from_utf8(unkeyed.received_requests()[0].clone()).unwrap();
        assert!(
            keyed_request
                .to_ascii_lowercase()
                .contains(&format!("x-api-key: {fake_key}"))
        );
        assert!(!unkeyed_request.to_ascii_lowercase().contains(fake_key));
        assert!(!format!("{:?}", broadcaster.observations()).contains(fake_key));
    }

    #[cfg(unix)]
    #[test]
    fn file_referenced_auth_rejects_group_world_permissions_and_symlinks() {
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let root = std::env::temp_dir().join(format!(
            "rh-t016-key-permission-{}-{nonce}",
            std::process::id()
        ));
        let key_path = root.with_extension("key");
        let symlink_path = root.with_extension("link");
        let fifo_path = root.with_extension("fifo");
        fs::write(&key_path, "opaque-test-only").unwrap();
        fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o644)).unwrap();
        let endpoint = BroadcastEndpointConfig {
            url: "https://rpc.invalid/".to_string(),
            url_env: None,
            api_key_file: Some(key_path.clone()),
            api_key_header: ApiKeyHeader::XApiKey,
            auth_header_env: None,
            auth_value_env: None,
            provider: BroadcastProvider::Generic,
            provider_region: None,
            min_start_interval_ms: None,
            timeout_ms: 200,
        };
        assert_eq!(
            auth_for_endpoint(&endpoint),
            Err(BroadcastConfigError::ApiKeyFile)
        );

        std::os::unix::fs::symlink(&key_path, &symlink_path).unwrap();
        let mut symlink_endpoint = endpoint;
        symlink_endpoint.api_key_file = Some(symlink_path);
        assert_eq!(
            auth_for_endpoint(&symlink_endpoint),
            Err(BroadcastConfigError::ApiKeyFile)
        );

        use std::os::unix::ffi::OsStrExt;
        let fifo_cstr = std::ffi::CString::new(fifo_path.as_os_str().as_bytes()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(fifo_cstr.as_ptr(), 0o600) }, 0);
        let mut fifo_endpoint = symlink_endpoint;
        fifo_endpoint.api_key_file = Some(fifo_path);
        assert_eq!(
            auth_for_endpoint(&fifo_endpoint),
            Err(BroadcastConfigError::ApiKeyFile)
        );
    }
}
