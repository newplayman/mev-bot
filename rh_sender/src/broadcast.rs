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
    pub timeout_ms: u64,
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
        for endpoint in &self.endpoints {
            if endpoint.url_env.is_some() != endpoint.url.is_empty() {
                return Err(BroadcastConfigError::InvalidEndpoint);
            }
            let env_auth = endpoint.auth_header_env.is_some() || endpoint.auth_value_env.is_some();
            if endpoint.auth_header_env.is_some() != endpoint.auth_value_env.is_some()
                || (env_auth && endpoint.api_key_file.is_some())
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
            let url = Url::parse(&resolve_url_with(&endpoint, env_lookup)?)
                .map_err(|_| BroadcastConfigError::InvalidEndpoint)?;
            let safe_url = url.to_string();
            let timeout = Duration::from_millis(endpoint.timeout_ms);
            let (auth_header, auth) = auth_for_endpoint_with(&endpoint, env_lookup)?;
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
    if let (Some(header_env), Some(value_env)) = (
        endpoint.auth_header_env.as_deref(),
        endpoint.auth_value_env.as_deref(),
    ) {
        let value = env_lookup(value_env).ok_or(BroadcastConfigError::ApiKeyFile)?;
        if value.trim().is_empty() {
            return Ok((AUTHORIZATION, None));
        }
        let header = env_lookup(header_env).ok_or(BroadcastConfigError::ApiKeyFile)?;
        let header = HeaderName::from_bytes(header.trim().as_bytes())
            .map_err(|_| BroadcastConfigError::ApiKeyValue)?;
        if !matches!(header.as_str(), "authorization" | "x-api-key") {
            return Err(BroadcastConfigError::ApiKeyValue);
        }
        let value =
            HeaderValue::from_str(value.trim()).map_err(|_| BroadcastConfigError::ApiKeyValue)?;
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
        let (name, value) = match endpoint.api_key_header {
            ApiKeyHeader::AuthorizationBearer => (AUTHORIZATION, format!("Bearer {key}")),
            ApiKeyHeader::XApiKey => (HeaderName::from_static("x-api-key"), key.to_string()),
        };
        let value = HeaderValue::from_str(&value).map_err(|_| BroadcastConfigError::ApiKeyValue)?;
        Ok((name, Some(value)))
    } else {
        let name = match endpoint.api_key_header {
            ApiKeyHeader::AuthorizationBearer => AUTHORIZATION,
            ApiKeyHeader::XApiKey => HeaderName::from_static("x-api-key"),
        };
        Ok((name, None))
    }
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
            send_one(&endpoint, &request.body, &request.tx_hash, request.rpc_id)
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

fn send_one(
    endpoint: &RuntimeEndpoint,
    body: &str,
    expected_hash: &str,
    expected_rpc_id: u64,
) -> EndpointResultKind {
    let mut request = endpoint
        .client
        .post(&endpoint.url)
        .header(CONTENT_TYPE, "application/json")
        .body(body.to_string());
    if let Some(auth) = &endpoint.auth {
        request = request.header(endpoint.auth_header.clone(), auth.clone());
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
                    timeout_ms: 300,
                },
                endpoint("https://rpc-two.invalid/"),
            ],
        };
        let env = std::collections::HashMap::from([
            (
                "T016_EIRA_URL",
                "https://user:opaque@eira.invalid/send?apikey=opaque-token".to_string(),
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
