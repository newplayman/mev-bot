//! Offline-safe primitives for paired endpoint landing probes.
//!
//! A/B observations use different nonces for each endpoint. The only operation
//! that fans out one identical signed transaction is `broadcast_same_tx`; it
//! never constructs or signs transactions itself.

use crate::tx::SignedProbeTx;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::io::Read;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

pub const AB_HARD_MAX_TRANSACTIONS: usize = 40;
pub const AB_DEFAULT_TRANSACTIONS: usize = 10;
pub const BLOCKRAZOR_MIN_SEND_INTERVAL: Duration = Duration::from_secs(5);
const BLOCKRAZOR_PACING_MARGIN: Duration = Duration::from_millis(20);

type EndpointPacer = Mutex<Option<Instant>>;
type EndpointPacerRegistry = Mutex<HashMap<String, Arc<EndpointPacer>>>;

static BLOCKRAZOR_PACERS: OnceLock<EndpointPacerRegistry> = OnceLock::new();

fn with_endpoint_send_slot<T>(
    pacing_key: Option<&str>,
    before_send: impl FnOnce() -> Result<(), AbError>,
    send: impl FnOnce() -> T,
) -> Result<T, AbError> {
    let Some(key) = pacing_key else {
        before_send()?;
        return Ok(send());
    };
    let pacers = BLOCKRAZOR_PACERS.get_or_init(|| Mutex::new(HashMap::new()));
    let pacer = {
        let mut all = pacers
            .lock()
            .map_err(|_| AbError::Io("endpoint pacing registry unavailable".into()))?;
        all.entry(key.to_string())
            .or_insert_with(|| Arc::new(Mutex::new(None)))
            .clone()
    };
    let mut last = pacer
        .lock()
        .map_err(|_| AbError::Io("endpoint pacing state unavailable".into()))?;
    if let Some(previous) = *last {
        let due = previous + BLOCKRAZOR_MIN_SEND_INTERVAL + BLOCKRAZOR_PACING_MARGIN;
        let now = Instant::now();
        if now < due {
            std::thread::sleep(due - now);
        }
    }
    before_send()?;
    *last = Some(Instant::now());
    // Keep the endpoint lock through the request, making concurrent ordinary/fanout paths
    // share the same send-start schedule for this host:port.
    Ok(send())
}

fn bearer_token(value: &str) -> &str {
    if value
        .get(..7)
        .is_some_and(|prefix| prefix.eq_ignore_ascii_case("Bearer "))
    {
        value[7..].trim_start()
    } else {
        value
    }
}

fn is_blockrazor_name(name: &str) -> bool {
    matches!(name, "BLOCKRAZOR" | "BLOCKRAZOR_OHIO")
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Endpoint {
    pub name: String,
    /// Optional documented Blockrazor regional host override; secret path/query stay in memory.
    #[serde(default)]
    pub region: Option<String>,
    /// Literal public JSON-RPC URL. Secret-bearing URLs must use `url_env`.
    #[serde(default)]
    pub url: String,
    /// Environment variable name containing a secret-bearing URL, read only in live mode.
    #[serde(default)]
    pub url_env: Option<String>,
    /// Existing bearer-token form. Kept for compatibility with early drafts.
    #[serde(default)]
    pub bearer_file: Option<PathBuf>,
    /// Authorization header. Tokens are sent as Bearer credentials.
    #[serde(default)]
    pub api_key_header: Option<String>,
    /// Secret value is read from this file only when sending in live mode.
    #[serde(default)]
    pub api_key_file: Option<PathBuf>,
    /// Environment variable names for endpoint authentication; values never enter config/logs.
    #[serde(default)]
    pub api_key_header_env: Option<String>,
    #[serde(default)]
    pub api_key_value_env: Option<String>,
    /// Required for env-backed URLs: must list the supported JSON-RPC send method.
    #[serde(default)]
    pub methods_env: Option<String>,
    /// Optional operator note reference; existence is checked, contents are not emitted.
    #[serde(default)]
    pub notes_env: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct AbConfig {
    pub endpoints: Vec<Endpoint>,
    #[serde(default = "default_count")]
    pub max_transactions: usize,
    #[serde(default)]
    pub schedule_seed: u64,
    pub max_fee_per_gas_wei: u128,
    pub gas_limit: u64,
    pub max_total_gas: u64,
    pub max_total_fee_wei: u128,
    pub max_l1_fee_per_tx_wei: u128,
    pub read_rpc: String,
    #[serde(default)]
    pub read_rpc_bearer_file: Option<PathBuf>,
    pub feed_url: String,
    pub expected_address: String,
    pub key_file: PathBuf,
    pub stop_file: PathBuf,
    #[serde(default)]
    pub process_guard_files: Vec<PathBuf>,
}

fn default_count() -> usize {
    AB_DEFAULT_TRANSACTIONS
}

#[derive(Debug, thiserror::Error)]
pub enum AbError {
    #[error("at least two distinct endpoint names and URLs are required")]
    EndpointSet,
    #[error("max_transactions must be even and in 2..={AB_HARD_MAX_TRANSACTIONS}")]
    Count,
    #[error("gas/fee budget exceeded or overflowed")]
    Budget,
    #[error("stop file is present: {0}")]
    Stopped(String),
    #[error("endpoint {0} returned an invalid response")]
    Response(String),
    #[error("endpoint I/O failed: {0}")]
    Io(String),
    #[error("live endpoint broadcast requires the existing explicit lprobe arming contract")]
    NotArmed,
}

/// Unforgeable outside this module: obtained only after explicit CLI/env/key/stop gates.
#[derive(Clone)]
pub struct SendAuthorization {
    fingerprint: [u8; 32],
}

fn config_fingerprint(config: &AbConfig) -> Result<[u8; 32], AbError> {
    let bytes = serde_json::to_vec(&(
        &config.endpoints,
        config.max_transactions,
        config.schedule_seed,
        config.gas_limit,
        config.max_fee_per_gas_wei,
        config.max_total_gas,
        config.max_total_fee_wei,
        config.max_l1_fee_per_tx_wei,
        &config.read_rpc,
        &config.read_rpc_bearer_file,
        &config.feed_url,
        &config.expected_address,
        &config.key_file,
        &config.stop_file,
        &config.process_guard_files,
    ))
    .map_err(|_| AbError::EndpointSet)?;
    Ok(crate::tx::keccak256(&bytes))
}

impl AbConfig {
    /// Strict one-endpoint validation for the L/R/Rp comparison binary.
    pub fn validate_compare(&self) -> Result<(), AbError> {
        if self.endpoints.len() != 1 || self.endpoints[0].name != "SEQUENCER" {
            return Err(AbError::EndpointSet);
        }
        if self.max_total_fee_wei > 3_000_000_000_000_000
            || ![
                "ACTIVE_PIDS",
                "BRIDGE_ACTIVE_PIDS",
                "OTHER_ACCOUNT_SENDER_ACTIVE",
                "P4_WINDOW",
            ]
            .iter()
            .all(|suffix| {
                self.process_guard_files
                    .iter()
                    .any(|path| path.ends_with(suffix))
            })
        {
            return Err(AbError::EndpointSet);
        }
        let mut gate_config = self.clone();
        gate_config.endpoints.push(Endpoint {
            name: "COMPARE_VALIDATION_ONLY".into(),
            region: None,
            url: "https://validation-only.invalid/".into(),
            url_env: None,
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        });
        gate_config.validate()
    }

    pub fn authorize_compare(
        &self,
        live: bool,
        acknowledge_real_send: bool,
    ) -> Result<SendAuthorization, AbError> {
        self.validate_compare()?;
        self.check_stop()?;
        verify_no_active_engine_or_bridge()?;
        let armed = std::env::var("RH_LPROBE_ARMED").as_deref() == Ok("1");
        if !live || !acknowledge_real_send || !armed || !self.key_file.is_file() {
            return Err(AbError::NotArmed);
        }
        Ok(SendAuthorization {
            fingerprint: config_fingerprint(self)?,
        })
    }

    pub fn validate(&self) -> Result<(), AbError> {
        if self.endpoints.len() < 2
            || self.endpoints.len() > 8
            || self
                .endpoints
                .iter()
                .filter(|endpoint| is_blockrazor_name(&endpoint.name))
                .count()
                > 1
            || self.endpoints.iter().any(|e| {
                let is_blockrazor = is_blockrazor_name(&e.name);
                let literal_url_invalid = if e.url_env.is_some() {
                    !e.url.is_empty()
                } else {
                    !valid_public_send_url(&e.url)
                };
                let env_auth_present =
                    e.api_key_header_env.is_some() || e.api_key_value_env.is_some();
                e.name.trim().is_empty()
                    || e.region.as_deref().is_some_and(|region| {
                        !is_blockrazor || !region.eq_ignore_ascii_case("ohio")
                    })
                    || (e.region.is_some() && e.url_env.is_none())
                    || literal_url_invalid
                    || e.url_env
                        .as_deref()
                        .is_some_and(|name| !valid_env_name(name))
                    || (e.url_env.is_some()
                        && !matches!(e.name.as_str(), "EIRA" | "BLOCKRAZOR" | "BLOCKRAZOR_OHIO"))
                    || (e.url_env.is_some()
                        && is_blockrazor
                        && (e.methods_env.is_none() || e.notes_env.is_none()))
                    || e.methods_env
                        .as_deref()
                        .is_some_and(|name| !valid_env_name(name))
                    || e.notes_env
                        .as_deref()
                        .is_some_and(|name| !valid_env_name(name))
                    || (e.notes_env.is_some() && e.url_env.is_none())
                    || (e.api_key_header_env.is_some() != e.api_key_value_env.is_some())
                    || e.api_key_header_env
                        .as_deref()
                        .is_some_and(|name| !valid_env_name(name))
                    || e.api_key_value_env
                        .as_deref()
                        .is_some_and(|name| !valid_env_name(name))
                    || (env_auth_present && (e.api_key_file.is_some() || e.bearer_file.is_some()))
                    || (is_blockrazor
                        && !env_auth_present
                        && e.api_key_file.is_none()
                        && e.bearer_file.is_none())
                    || (e.bearer_file.is_some() && e.api_key_file.is_some())
                    || (e.api_key_file.is_some() && e.api_key_header.is_none())
                    || (e.api_key_header.is_some() && e.api_key_file.is_none())
                    || (is_blockrazor
                        && e.api_key_header
                            .as_deref()
                            .is_some_and(|h| !h.eq_ignore_ascii_case("authorization")))
                    || e.api_key_header.as_deref().is_some_and(|h| {
                        !h.eq_ignore_ascii_case("authorization")
                            && !h.eq_ignore_ascii_case("x-api-key")
                    })
            })
            || self
                .endpoints
                .iter()
                .map(|e| &e.name)
                .collect::<std::collections::BTreeSet<_>>()
                .len()
                != self.endpoints.len()
            || self
                .endpoints
                .iter()
                .map(endpoint_identity)
                .collect::<std::collections::BTreeSet<_>>()
                .len()
                != self.endpoints.len()
        {
            return Err(AbError::EndpointSet);
        }
        if self.max_transactions < 2
            || self.max_transactions > AB_HARD_MAX_TRANSACTIONS
            || !self.max_transactions.is_multiple_of(2)
        {
            return Err(AbError::Count);
        }
        if self.gas_limit > crate::config::HARD_MAX_GAS_LIMIT
            || self.max_fee_per_gas_wei > crate::config::COMPILED_MAX_FEE_PER_GAS_WEI
        {
            return Err(AbError::Budget);
        }
        if self.max_l1_fee_per_tx_wei == 0 {
            return Err(AbError::Budget);
        }
        for value in [&self.read_rpc, &self.feed_url] {
            let url = reqwest::Url::parse(value).map_err(|_| AbError::EndpointSet)?;
            if !matches!(url.scheme(), "http" | "https" | "ws" | "wss")
                || !url.username().is_empty()
                || url.password().is_some()
                || url.query().is_some()
                || url.fragment().is_some()
                || url.path() != "/"
            {
                return Err(AbError::EndpointSet);
            }
        }
        let gas = self
            .gas_limit
            .checked_mul(self.max_transactions as u64)
            .ok_or(AbError::Budget)?;
        let fee = (self.gas_limit as u128)
            .checked_mul(self.max_fee_per_gas_wei)
            .and_then(|x| x.checked_add(self.max_l1_fee_per_tx_wei))
            .and_then(|x| x.checked_mul(self.max_transactions as u128))
            .ok_or(AbError::Budget)?;
        if gas > self.max_total_gas || fee > self.max_total_fee_wei {
            return Err(AbError::Budget);
        }
        Ok(())
    }

    pub fn check_stop(&self) -> Result<(), AbError> {
        if self.stop_file.as_os_str().is_empty() {
            return Err(AbError::Stopped("required stop-file path missing".into()));
        }
        if self.stop_file.exists() {
            return Err(AbError::Stopped(self.stop_file.display().to_string()));
        }
        if let Some(path) = self.process_guard_files.iter().find(|p| p.exists()) {
            return Err(AbError::Stopped(format!(
                "process guard present: {}",
                path.display()
            )));
        }
        Ok(())
    }

    pub fn authorize(
        &self,
        live: bool,
        acknowledge_real_send: bool,
    ) -> Result<SendAuthorization, AbError> {
        self.validate()?;
        self.check_stop()?;
        verify_no_active_engine_or_bridge()?;
        let armed = std::env::var("RH_LPROBE_ARMED")
            .map(|v| v == "1")
            .unwrap_or(false);
        if !live || !acknowledge_real_send || !armed || !self.key_file.is_file() {
            return Err(AbError::NotArmed);
        }
        Ok(SendAuthorization {
            fingerprint: config_fingerprint(self)?,
        })
    }
}

fn endpoint_identity(endpoint: &Endpoint) -> String {
    endpoint
        .url_env
        .as_ref()
        .map(|name| {
            format!(
                "env:{name}:region:{}",
                endpoint.region.as_deref().unwrap_or("default")
            )
        })
        .unwrap_or_else(|| format!("literal:{}", endpoint.url))
}

fn valid_env_name(name: &str) -> bool {
    let mut chars = name.chars();
    matches!(chars.next(), Some(c) if c == '_' || c.is_ascii_alphabetic())
        && chars.all(|c| c == '_' || c.is_ascii_alphanumeric())
}

fn valid_public_send_url(value: &str) -> bool {
    let Ok(url) = reqwest::Url::parse(value) else {
        return false;
    };
    url.scheme() == "https"
        && url.host_str().is_some()
        && url.username().is_empty()
        && url.password().is_none()
        && url.query().is_none()
        && url.fragment().is_none()
        && url.path() == "/"
}

struct ResolvedEndpoint {
    url: String,
    auth_header: Option<String>,
    auth_value: Option<String>,
}

fn resolve_endpoint_with(
    endpoint: &Endpoint,
    mut get_env: impl FnMut(&str) -> Option<String>,
) -> Result<ResolvedEndpoint, AbError> {
    let url = if let Some(name) = &endpoint.url_env {
        let value = get_env(name)
            .ok_or_else(|| AbError::Io("endpoint environment is unavailable".into()))?;
        let mut parsed = reqwest::Url::parse(&value).map_err(|_| AbError::EndpointSet)?;
        let has_ohio_override = endpoint
            .region
            .as_deref()
            .is_some_and(|region| region.eq_ignore_ascii_case("ohio"));
        if (parsed.scheme() != "https" && (!cfg!(test) || has_ohio_override))
            || parsed.host_str().is_none()
            || !parsed.username().is_empty()
            || parsed.password().is_some()
            || parsed.fragment().is_some()
        {
            return Err(AbError::EndpointSet);
        }
        if has_ohio_override {
            if !is_blockrazor_name(&endpoint.name)
                || !matches!(
                    parsed.host_str(),
                    Some("robinhood.blockrazor.io" | "us.robinhood.blockrazor.io")
                )
                || parsed.port().is_some_and(|port| port != 443)
                || parsed.set_host(Some("us.robinhood.blockrazor.io")).is_err()
            {
                return Err(AbError::EndpointSet);
            }
            parsed.set_port(None).map_err(|_| AbError::EndpointSet)?;
        }
        if (parsed.scheme() != "https" && !cfg!(test))
            || parsed.host_str().is_none()
            || !parsed.username().is_empty()
            || parsed.password().is_some()
            || parsed.fragment().is_some()
        {
            return Err(AbError::EndpointSet);
        }
        if let Some(methods_name) = endpoint.methods_env.as_deref() {
            let methods = get_env(methods_name)
                .ok_or_else(|| AbError::Io("endpoint methods environment is unavailable".into()))?;
            let supports_send = methods
                .split(|c: char| {
                    c.is_ascii_whitespace() || matches!(c, ',' | ';' | '[' | ']' | '"' | '\'')
                })
                .any(|method| method == "eth_sendRawTransaction");
            if !supports_send {
                return Err(AbError::EndpointSet);
            }
        } else if endpoint.name != "EIRA" && !is_blockrazor_name(&endpoint.name) {
            return Err(AbError::EndpointSet);
        }
        if let Some(notes_name) = endpoint.notes_env.as_deref() {
            get_env(notes_name)
                .ok_or_else(|| AbError::Io("endpoint notes environment is unavailable".into()))?;
        }
        parsed.to_string()
    } else {
        endpoint.url.clone()
    };

    let (auth_header, auth_value) = if let (Some(header_name), Some(value_name)) =
        (&endpoint.api_key_header_env, &endpoint.api_key_value_env)
    {
        let value = get_env(value_name)
            .ok_or_else(|| AbError::Io("endpoint auth environment is unavailable".into()))?;
        let token = bearer_token(&value);
        if is_blockrazor_name(&endpoint.name) {
            // The BLOCKRAZOR API contract fixes authentication to Bearer Authorization;
            // its configured header value is deliberately ignored.
            let _ = header_name;
            if token.is_empty() {
                return Err(AbError::Io("BLOCKRAZOR bearer token is unavailable".into()));
            } else {
                (Some("authorization".to_string()), Some(token.to_string()))
            }
        } else if token.is_empty() {
            (None, None)
        } else {
            let header = get_env(header_name)
                .ok_or_else(|| AbError::Io("endpoint auth environment is unavailable".into()))?;
            if header.eq_ignore_ascii_case("authorization") {
                (Some("authorization".to_string()), Some(token.to_string()))
            } else if header.eq_ignore_ascii_case("x-api-key") {
                (Some("x-api-key".to_string()), Some(value))
            } else {
                return Err(AbError::EndpointSet);
            }
        }
    } else if is_blockrazor_name(&endpoint.name)
        && endpoint.api_key_file.is_none()
        && endpoint.bearer_file.is_none()
    {
        return Err(AbError::Io(
            "BLOCKRAZOR bearer token reference is missing".into(),
        ));
    } else {
        (None, None)
    };
    Ok(ResolvedEndpoint {
        url,
        auth_header,
        auth_value,
    })
}

pub fn verify_no_active_engine_or_bridge() -> Result<(), AbError> {
    #[cfg(test)]
    {
        verify_process_identity(0, "rh-lprobe-ab", &[])
    }
    #[cfg(all(not(test), target_os = "linux"))]
    {
        let entries = fs::read_dir("/proc")
            .map_err(|_| AbError::Io("cannot enumerate /proc; refusing live mode".into()))?;
        for entry in entries {
            let entry = entry
                .map_err(|_| AbError::Io("cannot enumerate /proc; refusing live mode".into()))?;
            let Some(pid) = entry.file_name().to_string_lossy().parse::<u32>().ok() else {
                continue;
            };
            if pid == std::process::id() {
                continue;
            }
            let path = entry.path();
            let cmdline = match fs::read(path.join("cmdline")) {
                Ok(bytes) => String::from_utf8_lossy(&bytes).replace('\0', " "),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
                Err(_) => {
                    return Err(AbError::Io(
                        "cannot inspect process table; refusing live mode".into(),
                    ));
                }
            };
            let basename = fs::read_link(path.join("exe"))
                .ok()
                .and_then(|p| {
                    p.file_name()
                        .map(|s| s.to_string_lossy().to_ascii_lowercase())
                })
                .unwrap_or_default();
            let argv: Vec<String> = cmdline.split_whitespace().map(str::to_string).collect();
            verify_process_identity(pid, &basename, &argv)?;
        }
        Ok(())
    }
    #[cfg(all(not(test), not(target_os = "linux")))]
    {
        Err(AbError::Io(
            "live mode requires Linux /proc process scan".into(),
        ))
    }
}

#[cfg(any(test, target_os = "linux"))]
fn verify_process_identity(pid: u32, executable: &str, argv: &[String]) -> Result<(), AbError> {
    let executable = executable.to_ascii_lowercase();
    let blocked = ["rh-engine", "rh-bridge", "arb-bridge", "hotpath_bridge.py"];
    let conflicts = blocked.iter().any(|needle| {
        executable == *needle
            || argv.iter().any(|arg| {
                std::path::Path::new(arg)
                    .file_name()
                    .is_some_and(|name| name.to_string_lossy().eq_ignore_ascii_case(needle))
            })
    });
    if conflicts {
        return Err(AbError::Stopped(format!(
            "active engine/bridge process detected (pid {pid})"
        )));
    }
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ScheduledProbe {
    pub pair: usize,
    pub endpoint_index: usize,
    pub nonce: u64,
    pub order_in_pair: u8,
}

/// Produces randomized paired order while allocating a distinct nonce to each
/// endpoint observation. This schedule is not a same-transaction counterfactual.
pub fn paired_schedule(
    endpoint_count: usize,
    first_nonce: u64,
    count: usize,
    seed: u64,
) -> Result<Vec<ScheduledProbe>, AbError> {
    if endpoint_count < 2 || count == 0 || count > AB_HARD_MAX_TRANSACTIONS {
        return Err(AbError::Count);
    }
    let mut rng = seed.max(1);
    let pairs = count.div_ceil(2);
    let mut out = Vec::with_capacity(count);
    for pair in 0..pairs {
        let a = (pair * 2) % endpoint_count;
        let b = (a + 1) % endpoint_count;
        rng ^= rng << 13;
        rng ^= rng >> 7;
        rng ^= rng << 17;
        let reverse = rng & 1 == 1;
        let order = if reverse { [b, a] } else { [a, b] };
        for (offset, endpoint_index) in order.into_iter().enumerate() {
            if out.len() == count {
                break;
            }
            out.push(ScheduledProbe {
                pair,
                endpoint_index,
                nonce: first_nonce
                    .checked_add(out.len() as u64)
                    .ok_or(AbError::Budget)?,
                order_in_pair: offset as u8,
            });
        }
    }
    Ok(out)
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct EndpointResponse {
    pub endpoint: String,
    pub tx_hash: String,
    pub accepted: bool,
    pub elapsed_ns: u128,
    pub send_start_mono_ns: u64,
    pub response_mono_ns: u64,
    pub send_return_mono_ns: u64,
    pub error_kind: Option<String>,
}

#[derive(Clone)]
pub struct EndpointClient {
    endpoint: Endpoint,
    request_url: String,
    auth_header: Option<String>,
    auth_value: Option<String>,
    pacing_key: Option<String>,
    client: reqwest::blocking::Client,
}

impl EndpointClient {
    pub fn new(endpoint: Endpoint) -> Result<Self, AbError> {
        Self::new_with_env(endpoint, |name| std::env::var(name).ok())
    }

    fn new_with_env(
        endpoint: Endpoint,
        get_env: impl FnMut(&str) -> Option<String>,
    ) -> Result<Self, AbError> {
        crate::ensure_tls_provider();
        let resolved = resolve_endpoint_with(&endpoint, get_env)?;
        let parsed = reqwest::Url::parse(&resolved.url).map_err(|_| AbError::EndpointSet)?;
        if parsed.scheme() != "https" && !cfg!(test) {
            return Err(AbError::EndpointSet);
        }
        let client = reqwest::blocking::Client::builder()
            .timeout(std::time::Duration::from_secs(5))
            .pool_max_idle_per_host(1)
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .map_err(|e| AbError::Io(e.to_string()))?;
        let pacing_key = is_blockrazor_name(&endpoint.name).then(|| {
            format!(
                "{}:{}",
                parsed.host_str().unwrap_or_default(),
                parsed.port_or_known_default().unwrap_or(443)
            )
        });
        Ok(Self {
            endpoint,
            request_url: resolved.url,
            auth_header: resolved.auth_header,
            auth_value: resolved.auth_value,
            pacing_key,
            client,
        })
    }

    pub fn endpoint_name(&self) -> &str {
        &self.endpoint.name
    }

    fn smoke_post(&self, url: &str, body: Option<serde_json::Value>) -> SmokeHttpResult {
        let start = Instant::now();
        let mut request = match &body {
            Some(body) => self.client.post(url).json(body),
            None => self.client.post(url),
        };
        if let (Some(header), Some(value)) = (&self.auth_header, &self.auth_value) {
            if header == "authorization" {
                request = request.bearer_auth(bearer_token(value));
            } else if header == "x-api-key" {
                request = request.header("X-Api-Key", value);
            } else {
                return SmokeHttpResult::failure("configuration");
            }
        } else if let Some(path) = self
            .endpoint
            .api_key_file
            .as_ref()
            .or(self.endpoint.bearer_file.as_ref())
        {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                if fs::metadata(path)
                    .map(|m| m.permissions().mode() & 0o077 != 0)
                    .unwrap_or(true)
                {
                    return SmokeHttpResult::failure("auth");
                }
            }
            let Ok(token) = fs::read_to_string(path) else {
                return SmokeHttpResult::failure("auth");
            };
            let token = token.trim();
            let header = self
                .endpoint
                .api_key_header
                .as_deref()
                .unwrap_or("Authorization");
            if header.eq_ignore_ascii_case("authorization") {
                request = request.bearer_auth(bearer_token(token));
            } else if header.eq_ignore_ascii_case("x-api-key") {
                request = request.header("X-Api-Key", token);
            } else {
                return SmokeHttpResult::failure("configuration");
            }
        }
        let response = match request.send() {
            Ok(response) => response,
            Err(error) => {
                return SmokeHttpResult {
                    http_status: None,
                    body: None,
                    elapsed_ms: start.elapsed().as_millis() as u64,
                    error_kind: Some(
                        if error.is_timeout() {
                            "timeout"
                        } else {
                            "transport"
                        }
                        .into(),
                    ),
                };
            }
        };
        let status = response.status().as_u16();
        // Health and JSON-RPC response bodies are both bounded. Callers retain only
        // a structurally redacted representation, never these bytes.
        let mut response_body = Vec::new();
        if response
            .take(64 * 1024)
            .read_to_end(&mut response_body)
            .is_err()
        {
            return SmokeHttpResult {
                http_status: Some(status),
                body: None,
                elapsed_ms: start.elapsed().as_millis() as u64,
                error_kind: Some("body".into()),
            };
        }
        SmokeHttpResult {
            http_status: Some(status),
            body: Some(response_body),
            elapsed_ms: start.elapsed().as_millis() as u64,
            error_kind: None,
        }
    }

    fn smoke_rpc(&self, method: &str, params: serde_json::Value) -> SmokeRpcResult {
        let response = self.smoke_post(
            &self.request_url,
            Some(serde_json::json!({
                "jsonrpc":"2.0", "id":1, "method":method, "params":params
            })),
        );
        let Some(body) = response.body.as_deref() else {
            return SmokeRpcResult::invalid(
                response.http_status,
                response.elapsed_ms,
                response.error_kind.unwrap_or_else(|| "rpc_response".into()),
            );
        };
        let Ok(value) = serde_json::from_slice::<serde_json::Value>(body) else {
            return SmokeRpcResult::invalid(
                response.http_status,
                response.elapsed_ms,
                "rpc_response".into(),
            );
        };
        let header_valid = value.get("jsonrpc").and_then(|v| v.as_str()) == Some("2.0")
            && value.get("id").and_then(|v| v.as_u64()) == Some(1);
        let has_result = value.get("result").is_some();
        let error = value.get("error");
        let error_parts =
            error.and_then(|v| Some((v.get("code")?.as_i64()?, v.get("message")?.as_str()?)));
        let valid_error = error_parts.is_some() && !has_result;
        let valid_result = has_result && error.is_none();
        let valid = header_valid && (valid_error || valid_result);
        let chain_id = value
            .get("result")
            .and_then(|v| v.as_str())
            .and_then(|s| u64::from_str_radix(s.strip_prefix("0x")?, 16).ok());
        let error_code = error_parts.map(|(code, _)| code);
        let error_kind = error_parts.map(|(code, message)| classify_rpc_error(code, message));
        let status_ok = response.http_status == Some(200);
        let raw_response_redacted = Some(redact_rpc_response(&value, method));
        SmokeRpcResult {
            http_status: response.http_status,
            valid: status_ok && valid,
            chain_id,
            error_code,
            error_kind,
            raw_response_redacted,
        }
    }

    /// Bounded read-only smoke using the live endpoint client, URL, auth, timeout, and
    /// redirect policy. Raw provider bodies are parsed and emitted only in a fixed-field redacted form.
    pub fn tls_smoke(&self) -> TlsSmokeResult {
        let start = Instant::now();
        if is_blockrazor_name(&self.endpoint.name) {
            let Ok(mut parsed) = reqwest::Url::parse(&self.request_url) else {
                return TlsSmokeResult::failure("configuration");
            };
            let path = format!("{}/health", parsed.path().trim_end_matches('/'));
            parsed.set_path(&path);
            let health = self.smoke_post(parsed.as_str(), None);
            let ok = health.http_status == Some(200) && health.error_kind.is_none();
            return TlsSmokeResult {
                http_status: health.http_status,
                chain_id: None,
                elapsed_ms: start.elapsed().as_millis() as u64,
                send_probe_http_status: None,
                send_probe_error_code: None,
                send_probe_error_kind: None,
                send_probe_ok: None,
                raw_response_redacted: serde_json::json!({"health_body":"[REDACTED]"}),
                ok,
                error_kind: (!ok)
                    .then(|| health.error_kind.unwrap_or_else(|| "http_status".into())),
            };
        }

        let chain = self.smoke_rpc("eth_chainId", serde_json::json!([]));
        let chain_ok = if self.endpoint.name == "SEQUENCER" {
            // SEQ is send-only: any well-formed JSON-RPC success or error is a valid read-path response.
            chain.valid
        } else {
            chain.valid
                && chain.chain_id == Some(crate::config::FIXED_CHAIN_ID)
                && chain.error_code.is_none()
        };
        let send_probe = self.smoke_rpc("eth_sendRawTransaction", serde_json::json!(["0x"]));
        let send_probe_ok = send_probe.valid
            && send_probe.error_code != Some(-32601)
            && matches!(
                send_probe.error_kind,
                Some("invalid_params" | "decode_error")
            );
        let ok = chain_ok && send_probe_ok;
        TlsSmokeResult {
            http_status: chain.http_status,
            chain_id: chain.chain_id,
            elapsed_ms: start.elapsed().as_millis() as u64,
            send_probe_http_status: send_probe.http_status,
            send_probe_error_code: send_probe.error_code,
            send_probe_error_kind: send_probe.error_kind.map(str::to_owned),
            send_probe_ok: Some(send_probe_ok),
            raw_response_redacted: serde_json::json!({
                "chain_id":chain.raw_response_redacted,
                "send_probe":send_probe.raw_response_redacted
            }),
            ok,
            error_kind: (!ok).then(|| {
                if !chain_ok {
                    "chain_id_or_rpc"
                } else {
                    "send_probe_rejected"
                }
                .into()
            }),
        }
    }
}

struct SmokeHttpResult {
    http_status: Option<u16>,
    body: Option<Vec<u8>>,
    elapsed_ms: u64,
    error_kind: Option<String>,
}
impl SmokeHttpResult {
    fn failure(kind: &str) -> Self {
        Self {
            http_status: None,
            body: None,
            elapsed_ms: 0,
            error_kind: Some(kind.into()),
        }
    }
}

struct SmokeRpcResult {
    http_status: Option<u16>,
    valid: bool,
    chain_id: Option<u64>,
    error_code: Option<i64>,
    error_kind: Option<&'static str>,
    raw_response_redacted: Option<serde_json::Value>,
}
impl SmokeRpcResult {
    fn invalid(http_status: Option<u16>, _elapsed_ms: u64, _kind: String) -> Self {
        Self {
            http_status,
            valid: false,
            chain_id: None,
            error_code: None,
            error_kind: Some("rpc_response"),
            raw_response_redacted: Some(serde_json::json!({"body":"[REDACTED]"})),
        }
    }
}

/// Only classify error messages in memory; never retain a provider-controlled message.
fn classify_rpc_error(code: i64, message: &str) -> &'static str {
    if code == -32602 {
        return "invalid_params";
    }
    if code != -32000 {
        return "server_error";
    }
    let message = message.trim().to_ascii_lowercase();
    if message == "typed transaction too short"
        || message.starts_with("typed transaction too short:")
        || message == "transaction too short"
        || message.starts_with("transaction too short:")
        || message.starts_with("rlp:")
        || message.starts_with("failed to decode")
        || message.starts_with("invalid hex")
    {
        "decode_error"
    } else {
        "server_error"
    }
}

/// Preserve only recognized JSON-RPC core fields. Provider-controlled strings are
/// redacted unless the full message is an allowlisted decoder response.
fn redact_rpc_response(value: &serde_json::Value, method: &str) -> serde_json::Value {
    let mut redacted = serde_json::Map::new();
    if value.get("jsonrpc").and_then(|v| v.as_str()) == Some("2.0") {
        redacted.insert("jsonrpc".into(), serde_json::Value::String("2.0".into()));
    }
    if value.get("id").and_then(|v| v.as_u64()) == Some(1) {
        redacted.insert("id".into(), serde_json::Value::from(1));
    }
    if let Some(result) = value.get("result") {
        let safe_result = if method == "eth_chainId" {
            result
                .as_str()
                .and_then(|s| s.strip_prefix("0x"))
                .and_then(|s| u64::from_str_radix(s, 16).ok())
                .map(|n| serde_json::Value::String(format!("0x{n:x}")))
                .unwrap_or_else(|| serde_json::Value::String("[REDACTED]".into()))
        } else {
            serde_json::Value::String("[REDACTED]".into())
        };
        redacted.insert("result".into(), safe_result);
    }
    if let Some(error) = value.get("error") {
        let mut safe_error = serde_json::Map::new();
        if let Some(code) = error.get("code").and_then(|v| v.as_i64()) {
            safe_error.insert("code".into(), serde_json::Value::from(code));
        }
        let message = error
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim();
        let safe_message = if message.eq_ignore_ascii_case("typed transaction too short") {
            "typed transaction too short"
        } else {
            "[REDACTED]"
        };
        safe_error.insert(
            "message".into(),
            serde_json::Value::String(safe_message.into()),
        );
        redacted.insert("error".into(), serde_json::Value::Object(safe_error));
    }
    serde_json::Value::Object(redacted)
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct TlsSmokeResult {
    pub http_status: Option<u16>,
    pub chain_id: Option<u64>,
    pub elapsed_ms: u64,
    pub send_probe_http_status: Option<u16>,
    pub send_probe_error_code: Option<i64>,
    pub send_probe_error_kind: Option<String>,
    pub send_probe_ok: Option<bool>,
    pub raw_response_redacted: serde_json::Value,
    pub ok: bool,
    pub error_kind: Option<String>,
}
impl TlsSmokeResult {
    fn failure(kind: &str) -> Self {
        Self {
            http_status: None,
            chain_id: None,
            elapsed_ms: 0,
            send_probe_http_status: None,
            send_probe_error_code: None,
            send_probe_error_kind: None,
            send_probe_ok: None,
            raw_response_redacted: serde_json::Value::Null,
            ok: false,
            error_kind: Some(kind.into()),
        }
    }
}

/// Timing and placement evidence. A missing feed timestamp is a censored
/// observation, never a zero-latency sample.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LandingObservation {
    pub endpoint: String,
    pub tx_hash: String,
    pub nonce: u64,
    pub send_start_mono_ns: u64,
    pub response_mono_ns: Option<u64>,
    pub feed_detect_mono_ns: Option<u64>,
    pub trigger_block: u64,
    pub receipt_block: Option<u64>,
    pub receipt_block_hash: Option<String>,
    pub receipt_qb_delta: Option<i64>,
    pub transaction_index: Option<u64>,
    pub block_tx_count: Option<u64>,
    pub censored: bool,
    pub keep_alive: bool,
}

pub fn verify_probe_for_config(tx: &SignedProbeTx, config: &AbConfig) -> Result<(), AbError> {
    verify_probe_for_selected_gas(tx, config, config.gas_limit)
}

pub fn verify_probe_for_selected_gas(
    tx: &SignedProbeTx,
    config: &AbConfig,
    selected_gas: u64,
) -> Result<(), AbError> {
    if tx.max_fee_per_gas > config.max_fee_per_gas_wei {
        return Err(AbError::Budget);
    }
    verify_selected_gas_metadata(tx, config, selected_gas)?;
    let address = config
        .expected_address
        .strip_prefix("0x")
        .unwrap_or(&config.expected_address);
    let mut expected = [0u8; 20];
    hex::decode_to_slice(address, &mut expected)
        .map_err(|_| AbError::Response("invalid expected address".into()))?;
    crate::tx::verify_probe_tx_shape(
        &tx.raw_bytes,
        &expected,
        tx.nonce,
        selected_gas,
        tx.max_fee_per_gas,
        tx.max_priority_fee_per_gas,
    )
    .map_err(|_| AbError::Response("transaction violates fixed probe shape".into()))
}

pub fn verify_compare_for_config(
    tx: &SignedProbeTx,
    config: &AbConfig,
    baseline_data: &[u8],
) -> Result<(), AbError> {
    verify_compare_for_selected_gas(tx, config, config.gas_limit, baseline_data)
}

pub fn verify_compare_for_selected_gas(
    tx: &SignedProbeTx,
    config: &AbConfig,
    selected_gas: u64,
    baseline_data: &[u8],
) -> Result<(), AbError> {
    if tx.max_fee_per_gas > config.max_fee_per_gas_wei {
        return Err(AbError::Budget);
    }
    verify_selected_gas_metadata(tx, config, selected_gas)?;
    let addr = config
        .expected_address
        .strip_prefix("0x")
        .unwrap_or(&config.expected_address);
    let mut expected = [0u8; 20];
    hex::decode_to_slice(addr, &mut expected)
        .map_err(|_| AbError::Response("invalid expected address".into()))?;
    crate::tx::verify_baseline_tx_shape(
        &tx.raw_bytes,
        &expected,
        tx.nonce,
        selected_gas,
        tx.max_fee_per_gas,
        tx.max_priority_fee_per_gas,
        baseline_data,
    )
    .map_err(|_| AbError::Response("transaction violates frozen comparison shape".into()))
}

fn verify_selected_gas_metadata(
    tx: &SignedProbeTx,
    config: &AbConfig,
    selected_gas: u64,
) -> Result<(), AbError> {
    if selected_gas == 0
        || selected_gas > config.gas_limit
        || selected_gas > crate::config::HARD_MAX_GAS_LIMIT
        || tx.gas_limit != selected_gas
    {
        return Err(AbError::Budget);
    }
    Ok(())
}

/// Pure per-arm dispatch validation shared by the live adapters and offline rehearsal.
/// Authorization, process/STOP checks, and I/O remain separate live-only gates.
pub fn validate_compare_dispatch(
    tx: &SignedProbeTx,
    endpoint: &Endpoint,
    config: &AbConfig,
    arm: &str,
    selected_gas: u64,
    baseline_data: &[u8],
) -> Result<(), AbError> {
    validate_compare_endpoint(config, endpoint)?;
    let calculated = format!("0x{}", hex::encode(crate::tx::keccak256(&tx.raw_bytes)));
    if calculated != tx.tx_hash || format!("0x{}", hex::encode(&tx.raw_bytes)) != tx.raw_hex {
        return Err(AbError::Response(
            "signed transaction hash/bytes mismatch".into(),
        ));
    }
    if tx.tx_hash_bytes != crate::tx::keccak256(&tx.raw_bytes) {
        return Err(AbError::Response(
            "signed transaction hash/bytes mismatch".into(),
        ));
    }
    match arm {
        "L" | "R" => verify_probe_for_selected_gas(tx, config, selected_gas),
        "Rp" => verify_compare_for_selected_gas(tx, config, selected_gas, baseline_data),
        _ => Err(AbError::EndpointSet),
    }
}

pub fn validate_compare_endpoint(config: &AbConfig, endpoint: &Endpoint) -> Result<(), AbError> {
    if !config.endpoints.iter().any(|e| {
        e.name == endpoint.name && e.url == endpoint.url && same_endpoint_auth(e, endpoint)
    }) {
        return Err(AbError::EndpointSet);
    }
    if endpoint.name != "SEQUENCER"
        || endpoint.url_env.is_some()
        || endpoint.api_key_file.is_some()
        || endpoint.bearer_file.is_some()
        || endpoint.api_key_header.is_some()
        || endpoint.api_key_header_env.is_some()
        || endpoint.api_key_value_env.is_some()
        || endpoint.methods_env.is_some()
        || endpoint.notes_env.is_some()
    {
        return Err(AbError::EndpointSet);
    }
    let parsed = reqwest::Url::parse(&endpoint.url).map_err(|_| AbError::EndpointSet)?;
    if parsed.scheme() != "https"
        || parsed.path() != "/"
        || parsed.query().is_some()
        || parsed.fragment().is_some()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.host_str() != Some(rh_sender::ALLOWED_HOST)
        || parsed.port_or_known_default() != Some(rh_sender::ALLOWED_PORT)
    {
        return Err(AbError::EndpointSet);
    }
    Ok(())
}

pub fn detect_feed_hash(
    messages: &[crate::feed::FeedBlockMessage],
    tx_hash: &str,
) -> Option<(u64, u64)> {
    messages.iter().find_map(|message| {
        message
            .tx_hashes
            .iter()
            .any(|hash| hash.eq_ignore_ascii_case(tx_hash))
            .then_some((message.recv_mono_ns, message.sequence_number))
    })
}

/// Broadcasts precisely the same immutable signed bytes to each configured
/// endpoint concurrently. Caller must have passed all arming/preflight gates.
pub fn broadcast_same_tx(
    tx: &SignedProbeTx,
    endpoints: &[Endpoint],
    config: &AbConfig,
    _authorization: &SendAuthorization,
) -> Result<Vec<EndpointResponse>, AbError> {
    verify_authorization(config, _authorization)?;
    if endpoints.len() < 2 {
        return Err(AbError::EndpointSet);
    }
    if endpoints.len() != config.endpoints.len()
        || endpoints
            .iter()
            .zip(&config.endpoints)
            .any(|(a, b)| !same_endpoint_auth(a, b))
    {
        return Err(AbError::EndpointSet);
    }
    let calculated = format!("0x{}", hex::encode(crate::tx::keccak256(&tx.raw_bytes)));
    if calculated != tx.tx_hash || format!("0x{}", hex::encode(&tx.raw_bytes)) != tx.raw_hex {
        return Err(AbError::Response(
            "signed transaction hash/bytes mismatch".into(),
        ));
    }
    verify_probe_for_config(tx, config)?;
    config.check_stop()?;
    let handles: Vec<_> = endpoints
        .iter()
        .cloned()
        .map(|endpoint| {
            let endpoint = EndpointClient::new(endpoint)?;
            let raw = tx.raw_hex.clone();
            let hash = tx.tx_hash.clone();
            let config = config.clone();
            Ok(std::thread::spawn(move || {
                config.check_stop()?;
                send_one(&endpoint, &raw, &hash, &config)
            }))
        })
        .collect::<Result<_, AbError>>()?;
    handles
        .into_iter()
        .map(|h| {
            h.join()
                .map_err(|_| AbError::Io("endpoint worker panicked".into()))?
        })
        .collect()
}

pub fn broadcast_same_tx_clients(
    tx: &SignedProbeTx,
    endpoints: &[EndpointClient],
    config: &AbConfig,
    auth: &SendAuthorization,
) -> Result<Vec<EndpointResponse>, AbError> {
    verify_authorization(config, auth)?;
    if endpoints.len() < 2
        || endpoints.len() != config.endpoints.len()
        || endpoints.iter().zip(&config.endpoints).any(|(a, b)| {
            a.endpoint.name != b.name
                || a.endpoint.url != b.url
                || !same_endpoint_auth(&a.endpoint, b)
        })
    {
        return Err(AbError::EndpointSet);
    }
    config.check_stop()?;
    let calculated = format!("0x{}", hex::encode(crate::tx::keccak256(&tx.raw_bytes)));
    if calculated != tx.tx_hash || format!("0x{}", hex::encode(&tx.raw_bytes)) != tx.raw_hex {
        return Err(AbError::Response(
            "signed transaction hash/bytes mismatch".into(),
        ));
    }
    verify_probe_for_config(tx, config)?;
    let handles: Vec<_> = endpoints
        .iter()
        .map(|endpoint| {
            let endpoint = endpoint.clone();
            let tx = tx.clone();
            let config = config.clone();
            let auth = auth.clone();
            std::thread::spawn(move || broadcast_endpoint_client(&tx, &endpoint, &config, &auth))
        })
        .collect();
    handles
        .into_iter()
        .map(|h| {
            h.join()
                .map_err(|_| AbError::Io("endpoint worker panicked".into()))?
        })
        .collect()
}

pub fn broadcast_endpoint(
    tx: &SignedProbeTx,
    endpoint: &Endpoint,
    config: &AbConfig,
    _authorization: &SendAuthorization,
) -> Result<EndpointResponse, AbError> {
    verify_authorization(config, _authorization)?;
    if !config.endpoints.iter().any(|e| {
        e.name == endpoint.name && e.url == endpoint.url && same_endpoint_auth(e, endpoint)
    }) {
        return Err(AbError::EndpointSet);
    }
    verify_no_active_engine_or_bridge()?;
    config.check_stop()?;
    let calculated = format!("0x{}", hex::encode(crate::tx::keccak256(&tx.raw_bytes)));
    if calculated != tx.tx_hash || format!("0x{}", hex::encode(&tx.raw_bytes)) != tx.raw_hex {
        return Err(AbError::Response(
            "signed transaction hash/bytes mismatch".into(),
        ));
    }
    verify_probe_for_config(tx, config)?;
    let client = EndpointClient::new(endpoint.clone())?;
    send_one(&client, &tx.raw_hex, &tx.tx_hash, config)
}

pub fn broadcast_endpoint_client(
    tx: &SignedProbeTx,
    endpoint: &EndpointClient,
    config: &AbConfig,
    _authorization: &SendAuthorization,
) -> Result<EndpointResponse, AbError> {
    verify_authorization(config, _authorization)?;
    verify_no_active_engine_or_bridge()?;
    if !config.endpoints.iter().any(|e| {
        e.name == endpoint.endpoint.name
            && e.url == endpoint.endpoint.url
            && same_endpoint_auth(e, &endpoint.endpoint)
    }) {
        return Err(AbError::EndpointSet);
    }
    config.check_stop()?;
    let calculated = format!("0x{}", hex::encode(crate::tx::keccak256(&tx.raw_bytes)));
    if calculated != tx.tx_hash || format!("0x{}", hex::encode(&tx.raw_bytes)) != tx.raw_hex {
        return Err(AbError::Response(
            "signed transaction hash/bytes mismatch".into(),
        ));
    }
    verify_probe_for_config(tx, config)?;
    send_one(endpoint, &tx.raw_hex, &tx.tx_hash, config)
}

/// Comparison-only broadcast adapter for the exact frozen self-transfer calldata fixture.
pub fn broadcast_compare_endpoint_client(
    tx: &SignedProbeTx,
    endpoint: &EndpointClient,
    config: &AbConfig,
    authorization: &SendAuthorization,
    selected_gas: u64,
    baseline_data: &[u8],
) -> Result<EndpointResponse, AbError> {
    verify_authorization(config, authorization)?;
    verify_no_active_engine_or_bridge()?;
    config.check_stop()?;
    validate_compare_dispatch(
        tx,
        &endpoint.endpoint,
        config,
        "Rp",
        selected_gas,
        baseline_data,
    )?;
    send_one(endpoint, &tx.raw_hex, &tx.tx_hash, config)
}

pub fn broadcast_compare_probe_endpoint_client(
    tx: &SignedProbeTx,
    endpoint: &EndpointClient,
    config: &AbConfig,
    authorization: &SendAuthorization,
    selected_gas: u64,
    baseline_data: &[u8],
) -> Result<EndpointResponse, AbError> {
    verify_authorization(config, authorization)?;
    verify_no_active_engine_or_bridge()?;
    config.check_stop()?;
    validate_compare_dispatch(
        tx,
        &endpoint.endpoint,
        config,
        "R",
        selected_gas,
        baseline_data,
    )?;
    send_one(endpoint, &tx.raw_hex, &tx.tx_hash, config)
}

fn verify_authorization(config: &AbConfig, auth: &SendAuthorization) -> Result<(), AbError> {
    if config_fingerprint(config)? != auth.fingerprint {
        return Err(AbError::NotArmed);
    }
    Ok(())
}

fn send_one(
    endpoint: &EndpointClient,
    raw: &str,
    expected_hash: &str,
    config: &AbConfig,
) -> Result<EndpointResponse, AbError> {
    let mut request = endpoint.client.post(&endpoint.request_url).json(&serde_json::json!({"jsonrpc":"2.0","id":1,"method":"eth_sendRawTransaction","params":[raw]}));
    if let (Some(header), Some(value)) = (&endpoint.auth_header, &endpoint.auth_value) {
        if header == "authorization" {
            request = request.bearer_auth(bearer_token(value));
        } else if header == "x-api-key" {
            request = request.header("X-Api-Key", value);
        } else {
            return Err(AbError::EndpointSet);
        }
    } else {
        let auth_file = endpoint
            .endpoint
            .api_key_file
            .as_ref()
            .or(endpoint.endpoint.bearer_file.as_ref());
        if let Some(path) = auth_file {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mode = fs::metadata(path)
                    .map_err(|_| AbError::Io("auth file is unavailable".into()))?
                    .permissions()
                    .mode();
                if mode & 0o077 != 0 {
                    return Err(AbError::Io(
                        "auth file permissions must be 0600 or stricter".into(),
                    ));
                }
            }
            let token = fs::read_to_string(path)
                .map_err(|_| AbError::Io("auth file is unavailable".into()))?;
            let token = token.trim();
            if is_blockrazor_name(&endpoint.endpoint.name) && bearer_token(token).is_empty() {
                return Err(AbError::Io("BLOCKRAZOR bearer token is unavailable".into()));
            }
            let header = endpoint
                .endpoint
                .api_key_header
                .as_deref()
                .unwrap_or("Authorization");
            if header.eq_ignore_ascii_case("authorization") {
                request = request.bearer_auth(bearer_token(token));
            } else if header.eq_ignore_ascii_case("x-api-key") {
                request = request.header("X-Api-Key", token);
            } else {
                return Err(AbError::EndpointSet);
            }
        }
    }
    let (elapsed_ns, send_start_mono_ns, response_mono_ns, result) = with_endpoint_send_slot(
        endpoint.pacing_key.as_deref(),
        || {
            config.check_stop()?;
            verify_no_active_engine_or_bridge()?;
            config.check_stop()
        },
        move || {
            let start = Instant::now();
            let send_start_mono_ns = crate::clock::mono_ns();
            let result = request
                .send()
                .and_then(|r| r.error_for_status())
                .and_then(|r| r.json::<serde_json::Value>());
            (
                start.elapsed().as_nanos(),
                send_start_mono_ns,
                crate::clock::mono_ns(),
                result,
            )
        },
    )?;
    match result {
        Ok(v) => {
            let got = v.get("result").and_then(|x| x.as_str()).unwrap_or("");
            let error = v.get("error");
            let id_matches = v.get("id").and_then(|id| id.as_u64()) == Some(1);
            let version_matches =
                v.get("jsonrpc").and_then(|version| version.as_str()) == Some("2.0");
            let accepted = id_matches
                && version_matches
                && error.is_none()
                && got.eq_ignore_ascii_case(expected_hash);
            let send_return_mono_ns = crate::clock::mono_ns();
            Ok(EndpointResponse {
                endpoint: endpoint.endpoint.name.clone(),
                tx_hash: expected_hash.to_string(),
                accepted,
                elapsed_ns,
                send_start_mono_ns,
                response_mono_ns,
                send_return_mono_ns,
                error_kind: if accepted {
                    None
                } else {
                    Some("rpc_error_or_hash_mismatch".into())
                },
            })
        }
        Err(e) => Ok(EndpointResponse {
            endpoint: endpoint.endpoint.name.clone(),
            tx_hash: expected_hash.to_string(),
            accepted: false,
            elapsed_ns,
            send_start_mono_ns,
            response_mono_ns,
            send_return_mono_ns: crate::clock::mono_ns(),
            error_kind: Some(
                if e.is_timeout() {
                    "timeout_censored"
                } else {
                    "transport_or_http_error"
                }
                .into(),
            ),
        }),
    }
}

fn same_endpoint_auth(a: &Endpoint, b: &Endpoint) -> bool {
    a.name == b.name
        && a.url == b.url
        && a.region == b.region
        && a.bearer_file == b.bearer_file
        && a.api_key_header.as_deref().map(str::to_ascii_lowercase)
            == b.api_key_header.as_deref().map(str::to_ascii_lowercase)
        && a.api_key_file == b.api_key_file
        && a.url_env == b.url_env
        && a.api_key_header_env == b.api_key_header_env
        && a.api_key_value_env == b.api_key_value_env
        && a.methods_env == b.methods_env
        && a.notes_env == b.notes_env
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::sync::mpsc;
    #[test]
    fn paired_schedule_uses_disjoint_nonces_and_contains_both_endpoints() {
        let mut saw_ab = false;
        let mut saw_ba = false;
        for seed in 1..=64 {
            let plan = paired_schedule(2, 100, 10, seed).unwrap();
            assert_eq!(plan.len(), 10);
            assert!(plan
                .iter()
                .enumerate()
                .all(|(i, p)| p.nonce == 100 + i as u64));
            for pair in plan.chunks_exact(2) {
                assert_ne!(pair[0].endpoint_index, pair[1].endpoint_index);
                assert_eq!(pair[0].pair, pair[1].pair);
                assert_eq!(pair[0].order_in_pair, 0);
                assert_eq!(pair[1].order_in_pair, 1);
                match (pair[0].endpoint_index, pair[1].endpoint_index) {
                    (0, 1) => saw_ab = true,
                    (1, 0) => saw_ba = true,
                    _ => panic!("unexpected endpoint order"),
                }
            }
        }
        assert!(saw_ab && saw_ba, "both real endpoint orders must occur");
    }
    #[test]
    fn endpoint_count_and_budget_are_bounded() {
        let config = AbConfig {
            endpoints: vec![
                Endpoint {
                    region: None,
                    name: "a".into(),
                    url: "https://a.invalid".into(),
                    bearer_file: None,
                    api_key_header: None,
                    api_key_file: None,
                    url_env: None,
                    api_key_header_env: None,
                    api_key_value_env: None,
                    methods_env: None,
                    notes_env: None,
                },
                Endpoint {
                    region: None,
                    name: "b".into(),
                    url: "https://b.invalid".into(),
                    bearer_file: None,
                    api_key_header: None,
                    api_key_file: None,
                    url_env: None,
                    api_key_header_env: None,
                    api_key_value_env: None,
                    methods_env: None,
                    notes_env: None,
                },
            ],
            max_transactions: 41,
            schedule_seed: 1,
            max_fee_per_gas_wei: 1,
            gas_limit: 27814,
            max_total_gas: u64::MAX,
            max_total_fee_wei: u128::MAX,
            max_l1_fee_per_tx_wei: 1,
            read_rpc: "unused".into(),
            read_rpc_bearer_file: None,
            feed_url: "unused".into(),
            expected_address: "unused".into(),
            key_file: "unused".into(),
            stop_file: "unused".into(),
            process_guard_files: vec![],
        };
        assert!(matches!(config.validate(), Err(AbError::Count)));
    }

    fn fixture_config(endpoints: Vec<Endpoint>, dir: &std::path::Path) -> AbConfig {
        AbConfig {
            endpoints,
            max_transactions: 2,
            schedule_seed: 7,
            max_fee_per_gas_wei: 25_000_000,
            gas_limit: 27_814,
            max_total_gas: 100_000,
            max_total_fee_wei: u128::MAX,
            max_l1_fee_per_tx_wei: 1_000_000,
            read_rpc: "http://127.0.0.1:1".into(),
            read_rpc_bearer_file: None,
            feed_url: "ws://127.0.0.1:1".into(),
            expected_address: "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510".into(),
            key_file: dir.join("unused-key-reference"),
            stop_file: dir.join("LIVE_STOP"),
            process_guard_files: vec![],
        }
    }

    #[test]
    fn compare_validation_requires_four_original_guards_and_hard_fee_cap() {
        let dir = secure_fixture_dir();
        let mut config = fixture_config(
            vec![Endpoint {
                name: "SEQUENCER".into(),
                region: None,
                url: "https://sequencer.mainnet.chain.robinhood.com/".into(),
                url_env: None,
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            }],
            dir.path(),
        );
        config.max_transactions = 30;
        config.max_total_gas = 1_500_000;
        config.max_total_fee_wei = 3_000_000_000_000_000;
        config.process_guard_files = [
            "ACTIVE_PIDS",
            "BRIDGE_ACTIVE_PIDS",
            "OTHER_ACCOUNT_SENDER_ACTIVE",
            "P4_WINDOW",
        ]
        .iter()
        .map(|name| dir.path().join(name))
        .collect();
        assert!(config.validate_compare().is_ok());

        config.process_guard_files.pop();
        assert!(matches!(
            config.validate_compare(),
            Err(AbError::EndpointSet)
        ));
        config
            .process_guard_files
            .push(dir.path().join("P4_WINDOW"));
        config.max_total_fee_wei += 1;
        assert!(matches!(
            config.validate_compare(),
            Err(AbError::EndpointSet)
        ));
    }

    #[test]
    fn valid_probe_shape_above_configured_fee_cap_is_rejected() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx = crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 9, 27_814, 25_000_001, 0)
            .unwrap();
        let mut config = fixture_config(
            vec![Endpoint {
                region: None,
                name: "A".into(),
                url: "http://127.0.0.1:1".into(),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            }],
            dir.path(),
        );
        config.max_fee_per_gas_wei = 25_000_000;
        assert!(
            crate::tx::verify_probe_tx_shape(
                &tx.raw_bytes,
                &address_bytes,
                tx.nonce,
                config.gas_limit,
                tx.max_fee_per_gas,
                tx.max_priority_fee_per_gas,
            )
            .is_ok(),
            "fixture must have the otherwise-valid fixed probe shape"
        );
        assert!(matches!(
            verify_probe_for_config(&tx, &config),
            Err(AbError::Budget)
        ));
    }

    fn secure_fixture_dir() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        }
        dir
    }

    fn mock_rpc_endpoint(
        listener: TcpListener,
        expected_hash: String,
        response_id: u64,
        tx: mpsc::Sender<String>,
    ) -> std::thread::JoinHandle<()> {
        std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut buf = [0u8; 4096];
            loop {
                let n = stream.read(&mut buf).unwrap();
                if n == 0 {
                    return;
                }
                request.extend_from_slice(&buf[..n]);
                let text = String::from_utf8_lossy(&request);
                if let Some(split) = text.find("\r\n\r\n") {
                    let header = &text[..split];
                    let length = header
                        .lines()
                        .find_map(|line| {
                            line.to_ascii_lowercase()
                                .strip_prefix("content-length:")
                                .and_then(|s| s.trim().parse::<usize>().ok())
                        })
                        .unwrap_or(0);
                    if request.len() >= split + 4 + length {
                        break;
                    }
                }
            }
            let text = String::from_utf8_lossy(&request);
            let body = text.split_once("\r\n\r\n").unwrap().1.to_string();
            tx.send(body).unwrap();
            let response_body =
                serde_json::json!({"jsonrpc":"2.0","id":response_id,"result":expected_hash})
                    .to_string();
            write!(stream, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", response_body.len(), response_body).unwrap();
        })
    }

    fn mock_rpc_auth_endpoint(
        listener: TcpListener,
        expected_hash: String,
        headers_tx: mpsc::Sender<String>,
    ) -> std::thread::JoinHandle<()> {
        std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut buf = [0u8; 4096];
            loop {
                let n = stream.read(&mut buf).unwrap();
                if n == 0 {
                    return;
                }
                request.extend_from_slice(&buf[..n]);
                let text = String::from_utf8_lossy(&request);
                if let Some(split) = text.find("\r\n\r\n") {
                    let header = &text[..split];
                    let length = header
                        .lines()
                        .find_map(|line| {
                            line.to_ascii_lowercase()
                                .strip_prefix("content-length:")
                                .and_then(|s| s.trim().parse::<usize>().ok())
                        })
                        .unwrap_or(0);
                    if request.len() >= split + 4 + length {
                        headers_tx.send(header.to_ascii_lowercase()).unwrap();
                        break;
                    }
                }
            }
            let response_body =
                serde_json::json!({"jsonrpc":"2.0","id":1,"result":expected_hash}).to_string();
            write!(stream, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", response_body.len(), response_body).unwrap();
        })
    }

    fn mock_redirect_endpoint(
        listener: TcpListener,
        status: u16,
        location: String,
    ) -> std::thread::JoinHandle<()> {
        std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut buf = [0u8; 4096];
            loop {
                let n = stream.read(&mut buf).unwrap();
                if n == 0 {
                    return;
                }
                request.extend_from_slice(&buf[..n]);
                let text = String::from_utf8_lossy(&request);
                if let Some(split) = text.find("\r\n\r\n") {
                    let header = &text[..split];
                    let length = header
                        .lines()
                        .find_map(|line| {
                            line.to_ascii_lowercase()
                                .strip_prefix("content-length:")
                                .and_then(|s| s.trim().parse::<usize>().ok())
                        })
                        .unwrap_or(0);
                    if request.len() >= split + 4 + length {
                        break;
                    }
                }
            }
            let reason = if status == 307 {
                "Temporary Redirect"
            } else {
                "Permanent Redirect"
            };
            write!(
                stream,
                "HTTP/1.1 {status} {reason}\r\nLocation: {location}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
            .unwrap();
        })
    }

    #[test]
    fn same_signed_bytes_are_parallel_fanned_out_and_rpc_id_is_checked() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx = crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 9, 27_814, 25_000_000, 0)
            .unwrap();
        let listener_a = TcpListener::bind("127.0.0.1:0").unwrap();
        let listener_b = TcpListener::bind("127.0.0.1:0").unwrap();
        let (tx_a, rx_a) = mpsc::channel();
        let (tx_b, rx_b) = mpsc::channel();
        let hash = tx.tx_hash.clone();
        let server_a = mock_rpc_endpoint(listener_a.try_clone().unwrap(), hash.clone(), 1, tx_a);
        let server_b = mock_rpc_endpoint(listener_b.try_clone().unwrap(), hash.clone(), 1, tx_b);
        let endpoints = vec![
            Endpoint {
                region: None,
                name: "A".into(),
                url: format!("http://{}", listener_a.local_addr().unwrap()),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
            Endpoint {
                region: None,
                name: "B".into(),
                url: format!("http://{}", listener_b.local_addr().unwrap()),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
        ];
        let config = fixture_config(endpoints.clone(), dir.path());
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let clients = endpoints
            .into_iter()
            .map(EndpointClient::new)
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        let responses = broadcast_same_tx_clients(&tx, &clients, &config, &auth).unwrap();
        assert_eq!(responses.len(), 2);
        assert!(responses.iter().all(|r| r.accepted && r.tx_hash == hash));
        let body_a: serde_json::Value = serde_json::from_str(&rx_a.recv().unwrap()).unwrap();
        let body_b: serde_json::Value = serde_json::from_str(&rx_b.recv().unwrap()).unwrap();
        assert_eq!(body_a["params"][0], tx.raw_hex);
        assert_eq!(body_a["params"][0], body_b["params"][0]);
        assert_eq!(body_a["id"], 1);
        assert_eq!(body_b["id"], 1);
        server_a.join().unwrap();
        server_b.join().unwrap();
    }

    #[test]
    fn wrong_json_rpc_id_is_not_accepted_and_stop_file_blocks_send() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx =
            crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 10, 27_814, 25_000_000, 0)
                .unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let (tx_body, rx_body) = mpsc::channel();
        let server = mock_rpc_endpoint(
            listener.try_clone().unwrap(),
            tx.tx_hash.clone(),
            99,
            tx_body,
        );
        let endpoints = vec![
            Endpoint {
                region: None,
                name: "A".into(),
                url: format!("http://{}", listener.local_addr().unwrap()),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
            Endpoint {
                region: None,
                name: "B".into(),
                url: "https://b.example".into(),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
        ];
        let config = fixture_config(endpoints, dir.path());
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let client = EndpointClient::new(Endpoint {
            region: None,
            name: "A".into(),
            url: format!("http://{}", listener.local_addr().unwrap()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            url_env: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        })
        .unwrap();
        let response = broadcast_endpoint_client(&tx, &client, &config, &auth).unwrap();
        assert!(!response.accepted);
        assert_eq!(
            response.error_kind.as_deref(),
            Some("rpc_error_or_hash_mismatch")
        );
        let _ = rx_body.recv().unwrap();
        server.join().unwrap();
        std::fs::write(&config.stop_file, "stop").unwrap();
        assert!(matches!(
            broadcast_endpoint_client(&tx, &client, &config, &auth),
            Err(AbError::Stopped(_))
        ));
    }

    #[test]
    fn bearer_auth_file_is_sent_as_authorization_and_prefix_is_not_duplicated() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        let auth_path = dir.path().join("api-key.txt");
        let secret = "Bearer fixture-only-secret-value";
        std::fs::write(&auth_path, secret).unwrap();
        let bearer_path = dir.path().join("bearer-token.txt");
        let bearer_secret = "fixture-only-bearer-token";
        std::fs::write(&bearer_path, bearer_secret).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
            std::fs::set_permissions(&auth_path, std::fs::Permissions::from_mode(0o600)).unwrap();
            std::fs::set_permissions(&bearer_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx =
            crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 11, 27_814, 25_000_000, 0)
                .unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let (headers_tx, headers_rx) = mpsc::channel();
        let listener_b = TcpListener::bind("127.0.0.1:0").unwrap();
        let (bearer_headers_tx, bearer_headers_rx) = mpsc::channel();
        let server = mock_rpc_auth_endpoint(
            listener.try_clone().unwrap(),
            tx.tx_hash.clone(),
            headers_tx,
        );
        let bearer_server = mock_rpc_auth_endpoint(
            listener_b.try_clone().unwrap(),
            tx.tx_hash.clone(),
            bearer_headers_tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "A".into(),
            url: format!("http://{}", listener.local_addr().unwrap()),
            bearer_file: None,
            api_key_header: Some("Authorization".into()),
            api_key_file: Some(auth_path),
            url_env: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let bearer_endpoint = Endpoint {
            region: None,
            name: "B".into(),
            url: format!("http://{}", listener_b.local_addr().unwrap()),
            bearer_file: None,
            api_key_header: Some("Authorization".into()),
            api_key_file: Some(bearer_path),
            url_env: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let config = fixture_config(vec![endpoint.clone(), bearer_endpoint.clone()], dir.path());
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let client = EndpointClient::new(endpoint).unwrap();
        let response = broadcast_endpoint_client(&tx, &client, &config, &auth).unwrap();
        assert!(response.accepted);
        let request_headers = headers_rx.recv().unwrap();
        assert!(request_headers.contains("authorization: bearer fixture-only-secret-value"));
        assert!(!format!("{response:?}").contains(secret));
        let bearer_client = EndpointClient::new(bearer_endpoint).unwrap();
        let bearer_response =
            broadcast_endpoint_client(&tx, &bearer_client, &config, &auth).unwrap();
        assert!(bearer_response.accepted);
        let bearer_headers = bearer_headers_rx.recv().unwrap();
        assert!(bearer_headers.contains(&format!("authorization: bearer {bearer_secret}")));
        assert!(!format!("{bearer_response:?}").contains(bearer_secret));
        server.join().unwrap();
        bearer_server.join().unwrap();
    }

    #[test]
    fn env_backed_secret_url_and_auth_are_used_without_entering_config_or_response_debug() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx =
            crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 12, 27_814, 25_000_000, 0)
                .unwrap();

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let (headers_tx, headers_rx) = mpsc::channel();
        let server = mock_rpc_auth_endpoint(
            listener.try_clone().unwrap(),
            tx.tx_hash.clone(),
            headers_tx,
        );
        let url_secret = "path-query-fixture-secret";
        let auth_secret = "auth-fixture-secret";
        let mut values = std::collections::HashMap::new();
        values.insert(
            "EIRA_URL".to_string(),
            format!(
                "http://{}/rpc/{url_secret}?apikey={url_secret}",
                listener.local_addr().unwrap()
            ),
        );
        values.insert("EIRA_AUTH_HEADER".to_string(), "X-Api-Key".to_string());
        values.insert(
            "EIRA_AUTH_VALUE".to_string(),
            format!("Bearer {auth_secret}"),
        );
        values.insert(
            "EIRA_METHODS".to_string(),
            "eth_chainId,eth_sendRawTransaction".to_string(),
        );
        values.insert(
            "EIRA_NOTES".to_string(),
            "JSON-RPC endpoint confirmed by operator".to_string(),
        );
        let endpoint = Endpoint {
            region: None,
            name: "EIRA".into(),
            url: String::new(),
            url_env: Some("EIRA_URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: Some("EIRA_AUTH_HEADER".into()),
            api_key_value_env: Some("EIRA_AUTH_VALUE".into()),
            methods_env: Some("EIRA_METHODS".into()),
            notes_env: Some("EIRA_NOTES".into()),
        };
        let second = Endpoint {
            region: None,
            name: "B".into(),
            url: "https://b.example/".into(),
            url_env: None,
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let config = fixture_config(vec![endpoint.clone(), second], dir.path());
        assert!(config.validate().is_ok());
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let client =
            EndpointClient::new_with_env(endpoint, |name| values.get(name).cloned()).unwrap();
        let response = broadcast_endpoint_client(&tx, &client, &config, &auth).unwrap();
        assert!(response.accepted);
        let headers = headers_rx.recv().unwrap();
        assert!(headers.contains(&format!("/rpc/{url_secret}?apikey={url_secret}")));
        assert!(headers.contains(&format!("x-api-key: bearer {auth_secret}")));
        assert!(!format!("{config:?}").contains(url_secret));
        assert!(!format!("{config:?}").contains(auth_secret));
        assert!(!format!("{response:?}").contains(url_secret));
        assert!(!format!("{response:?}").contains(auth_secret));
        server.join().unwrap();
    }

    #[test]
    fn config_rejects_more_than_one_blockrazor_provider_alias() {
        let dir = secure_fixture_dir();
        let blockrazor = |name: &str, region: Option<&str>, url_env: &str| Endpoint {
            region: region.map(str::to_string),
            name: name.to_string(),
            url: String::new(),
            url_env: Some(url_env.to_string()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: Some("BLOCKRAZOR_AUTH_HEADER".into()),
            api_key_value_env: Some("BLOCKRAZOR_AUTH_VALUE".into()),
            methods_env: Some("BLOCKRAZOR_METHODS".into()),
            notes_env: Some("BLOCKRAZOR_NOTES".into()),
        };
        let sequencer = Endpoint {
            region: None,
            name: "SEQUENCER".into(),
            url: "https://sequencer.example/".into(),
            url_env: None,
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let config = fixture_config(
            vec![
                sequencer,
                blockrazor("BLOCKRAZOR", None, "BLOCKRAZOR_URL"),
                blockrazor("BLOCKRAZOR_OHIO", Some("ohio"), "BLOCKRAZOR_OHIO_URL"),
            ],
            dir.path(),
        );
        assert!(matches!(config.validate(), Err(AbError::EndpointSet)));
    }

    #[test]
    fn env_backed_endpoint_requires_send_method_and_nonempty_bearer_auth() {
        let endpoint = Endpoint {
            region: Some("ohio".into()),
            name: "BLOCKRAZOR".into(),
            url: String::new(),
            url_env: Some("BLOCKRAZOR_URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: Some("BLOCKRAZOR_AUTH_HEADER".into()),
            api_key_value_env: Some("BLOCKRAZOR_AUTH_VALUE".into()),
            methods_env: Some("BLOCKRAZOR_METHODS".into()),
            notes_env: Some("BLOCKRAZOR_NOTES".into()),
        };
        let mut values = std::collections::HashMap::new();
        values.insert(
            "BLOCKRAZOR_URL".to_string(),
            "https://robinhood.blockrazor.io/rpc?token=hidden".to_string(),
        );
        values.insert(
            "BLOCKRAZOR_AUTH_HEADER".to_string(),
            "X-Api-Key".to_string(),
        );
        values.insert("BLOCKRAZOR_AUTH_VALUE".to_string(), String::new());
        values.insert(
            "BLOCKRAZOR_METHODS".to_string(),
            "eth_sendRawTransaction".to_string(),
        );
        values.insert("BLOCKRAZOR_NOTES".to_string(), "operator note".to_string());
        let mut endpoint = endpoint;
        endpoint.region = Some("ohio".into());
        values.insert(
            "BLOCKRAZOR_AUTH_VALUE".to_string(),
            "Bearer fixture-token".to_string(),
        );
        let resolved = resolve_endpoint_with(&endpoint, |name| values.get(name).cloned()).unwrap();
        let parsed = reqwest::Url::parse(&resolved.url).unwrap();
        assert_eq!(parsed.host_str(), Some("us.robinhood.blockrazor.io"));
        assert_eq!(parsed.path(), "/rpc");
        assert_eq!(parsed.query(), Some("token=hidden"));
        assert_eq!(resolved.auth_header.as_deref(), Some("authorization"));
        assert_eq!(resolved.auth_value.as_deref(), Some("fixture-token"));
        values.insert(
            "BLOCKRAZOR_URL".to_string(),
            "http://robinhood.blockrazor.io/rpc?token=hidden".to_string(),
        );
        assert!(matches!(
            resolve_endpoint_with(&endpoint, |name| values.get(name).cloned()),
            Err(AbError::EndpointSet)
        ));
        values.insert(
            "BLOCKRAZOR_URL".to_string(),
            "https://attacker.example/rpc?token=hidden".to_string(),
        );
        assert!(matches!(
            resolve_endpoint_with(&endpoint, |name| values.get(name).cloned()),
            Err(AbError::EndpointSet)
        ));
        values.insert(
            "BLOCKRAZOR_URL".to_string(),
            "https://robinhood.blockrazor.io/rpc?token=hidden".to_string(),
        );
        values.insert("BLOCKRAZOR_AUTH_VALUE".to_string(), String::new());
        let resolved_empty = resolve_endpoint_with(&endpoint, |name| values.get(name).cloned());
        assert!(matches!(resolved_empty, Err(AbError::Io(_))));
        values.insert(
            "BLOCKRAZOR_AUTH_HEADER".to_string(),
            "custom-header-from-env".to_string(),
        );
        values.insert(
            "BLOCKRAZOR_AUTH_VALUE".to_string(),
            "Bearer fixture-token".to_string(),
        );
        let resolved_header =
            resolve_endpoint_with(&endpoint, |name| values.get(name).cloned()).unwrap();
        assert_eq!(
            resolved_header.auth_header.as_deref(),
            Some("authorization")
        );
        assert_eq!(resolved_header.auth_value.as_deref(), Some("fixture-token"));
        let other = Endpoint {
            region: None,
            name: "OTHER".into(),
            url: "https://other.example/".into(),
            url_env: None,
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let config = fixture_config(
            vec![endpoint.clone(), other.clone()],
            std::path::Path::new("/tmp"),
        );
        assert!(config.validate().is_ok());
        let mut no_auth = endpoint.clone();
        no_auth.api_key_header_env = None;
        no_auth.api_key_value_env = None;
        assert!(matches!(
            fixture_config(vec![no_auth, other.clone()], std::path::Path::new("/tmp")).validate(),
            Err(AbError::EndpointSet)
        ));
        let mut invalid_region = endpoint.clone();
        invalid_region.name = "EIRA".into();
        assert!(matches!(
            fixture_config(vec![invalid_region, other], std::path::Path::new("/tmp")).validate(),
            Err(AbError::EndpointSet)
        ));
        values.insert(
            "BLOCKRAZOR_METHODS".to_string(),
            "eth_call,eth_chainId".to_string(),
        );
        assert!(matches!(
            resolve_endpoint_with(&endpoint, |name| values.get(name).cloned()),
            Err(AbError::EndpointSet)
        ));
    }

    #[test]
    fn blockrazor_send_pacing_is_five_seconds_and_other_endpoints_are_unpaced() {
        let ordinary_start = Instant::now();
        with_endpoint_send_slot(None, || Ok(()), Instant::now).unwrap();
        with_endpoint_send_slot(None, || Ok(()), Instant::now).unwrap();
        assert!(ordinary_start.elapsed() < Duration::from_secs(1));

        // This shared send hook is used by both ordinary one-endpoint sends and fanout workers.
        let first_start = Instant::now();
        with_endpoint_send_slot(Some("fixture.blockrazor:443"), || Ok(()), Instant::now).unwrap();
        let second_call = Instant::now();
        with_endpoint_send_slot(Some("fixture.blockrazor:443"), || Ok(()), Instant::now).unwrap();
        assert!(second_call.duration_since(first_start) < Duration::from_secs(1));
        assert!(second_call.elapsed() >= BLOCKRAZOR_MIN_SEND_INTERVAL);
    }

    #[test]
    fn blockrazor_send_only_mock_uses_bearer_authorization_even_if_header_env_is_custom() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx =
            crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 27, 27_814, 25_000_000, 0)
                .unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let (headers_tx, headers_rx) = mpsc::channel();
        let server = mock_rpc_auth_endpoint(
            listener.try_clone().unwrap(),
            tx.tx_hash.clone(),
            headers_tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "BLOCKRAZOR".into(),
            url: String::new(),
            url_env: Some("BLOCKRAZOR_URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: Some("BLOCKRAZOR_AUTH_HEADER".into()),
            api_key_value_env: Some("BLOCKRAZOR_AUTH_VALUE".into()),
            methods_env: Some("BLOCKRAZOR_METHODS".into()),
            notes_env: Some("BLOCKRAZOR_NOTES".into()),
        };
        let other = Endpoint {
            region: None,
            name: "OTHER".into(),
            url: "https://other.example/".into(),
            url_env: None,
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let config = fixture_config(vec![endpoint.clone(), other], dir.path());
        assert!(config.validate().is_ok());
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let mut values = std::collections::HashMap::new();
        values.insert(
            "BLOCKRAZOR_URL".to_string(),
            format!(
                "http://{}/send?fixture=not-secret",
                listener.local_addr().unwrap()
            ),
        );
        values.insert(
            "BLOCKRAZOR_AUTH_HEADER".to_string(),
            "ignored-custom-header".to_string(),
        );
        values.insert(
            "BLOCKRAZOR_AUTH_VALUE".to_string(),
            "Bearer fixture-blockrazor-token".to_string(),
        );
        values.insert(
            "BLOCKRAZOR_METHODS".to_string(),
            "eth_sendRawTransaction".to_string(),
        );
        values.insert("BLOCKRAZOR_NOTES".to_string(), "fixture note".to_string());
        let client =
            EndpointClient::new_with_env(endpoint, |name| values.get(name).cloned()).unwrap();
        let response = broadcast_endpoint_client(&tx, &client, &config, &auth).unwrap();
        assert!(response.accepted);
        assert!(headers_rx
            .recv()
            .unwrap()
            .contains("authorization: bearer fixture-blockrazor-token"));
        assert!(!format!("{response:?}").contains("fixture-blockrazor-token"));
        server.join().unwrap();
    }

    #[test]
    fn stop_created_during_blockrazor_wait_prevents_second_http_request() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx =
            crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 28, 27_814, 25_000_000, 0)
                .unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let (headers_tx, headers_rx) = mpsc::channel();
        let server = mock_rpc_auth_endpoint(
            listener.try_clone().unwrap(),
            tx.tx_hash.clone(),
            headers_tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "BLOCKRAZOR".into(),
            url: String::new(),
            url_env: Some("BLOCKRAZOR_URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: Some("BLOCKRAZOR_AUTH_HEADER".into()),
            api_key_value_env: Some("BLOCKRAZOR_AUTH_VALUE".into()),
            methods_env: Some("BLOCKRAZOR_METHODS".into()),
            notes_env: Some("BLOCKRAZOR_NOTES".into()),
        };
        let other = Endpoint {
            region: None,
            name: "OTHER".into(),
            url: "https://other.example/".into(),
            url_env: None,
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let config = fixture_config(vec![endpoint.clone(), other], dir.path());
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let mut values = std::collections::HashMap::new();
        values.insert(
            "BLOCKRAZOR_URL".to_string(),
            format!("http://{}/send", listener.local_addr().unwrap()),
        );
        values.insert(
            "BLOCKRAZOR_AUTH_HEADER".to_string(),
            "custom-header-from-fixture".to_string(),
        );
        values.insert(
            "BLOCKRAZOR_AUTH_VALUE".to_string(),
            "fixture-token".to_string(),
        );
        values.insert(
            "BLOCKRAZOR_METHODS".to_string(),
            "eth_sendRawTransaction".to_string(),
        );
        values.insert("BLOCKRAZOR_NOTES".to_string(), "fixture note".to_string());
        let client =
            EndpointClient::new_with_env(endpoint, |name| values.get(name).cloned()).unwrap();
        assert!(
            broadcast_endpoint_client(&tx, &client, &config, &auth)
                .unwrap()
                .accepted
        );
        assert!(headers_rx
            .recv()
            .unwrap()
            .contains("authorization: bearer fixture-token"));
        server.join().unwrap();
        listener.set_nonblocking(true).unwrap();

        let worker_client = client.clone();
        let worker_config = config.clone();
        let worker_auth = auth.clone();
        let worker_tx = tx.clone();
        let (entered_tx, entered_rx) = mpsc::channel();
        let worker = std::thread::spawn(move || {
            entered_tx.send(()).unwrap();
            broadcast_endpoint_client(&worker_tx, &worker_client, &worker_config, &worker_auth)
        });
        entered_rx.recv().unwrap();
        std::thread::sleep(Duration::from_millis(100));
        std::fs::write(&config.stop_file, "stop during endpoint pacing").unwrap();
        let wait_started = Instant::now();
        let result = worker.join().unwrap();
        assert!(wait_started.elapsed() >= Duration::from_secs(4));
        assert!(matches!(result, Err(AbError::Stopped(_))));
        assert!(
            listener.accept().is_err(),
            "no second TCP request may be made"
        );
    }

    #[test]
    fn secret_bearing_send_post_never_follows_307_or_308_redirects() {
        let dir = secure_fixture_dir();
        let key_path = dir.path().join("fixture.key");
        std::fs::write(
            &key_path,
            "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314",
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, address).unwrap();
        let mut address_bytes = [0u8; 20];
        hex::decode_to_slice(&address[2..], &mut address_bytes).unwrap();
        let tx =
            crate::tx::build_and_sign_probe_tx(&key, &address_bytes, 13, 27_814, 25_000_000, 0)
                .unwrap();

        for status in [307, 308] {
            let source = TcpListener::bind("127.0.0.1:0").unwrap();
            let target = TcpListener::bind("127.0.0.1:0").unwrap();
            target.set_nonblocking(true).unwrap();
            let target_url = format!(
                "http://{}/redirect-target?token=url-secret-fixture",
                target.local_addr().unwrap()
            );
            let server = mock_redirect_endpoint(source.try_clone().unwrap(), status, target_url);
            let endpoint = Endpoint {
                region: None,
                name: "EIRA".into(),
                url: String::new(),
                url_env: Some("EIRA_URL".into()),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                api_key_header_env: Some("EIRA_AUTH_HEADER".into()),
                api_key_value_env: Some("EIRA_AUTH_VALUE".into()),
                methods_env: Some("EIRA_METHODS".into()),
                notes_env: None,
            };
            let second = Endpoint {
                region: None,
                name: "B".into(),
                url: "https://b.example/".into(),
                url_env: None,
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            };
            let config = fixture_config(vec![endpoint.clone(), second], dir.path());
            let auth = SendAuthorization {
                fingerprint: config_fingerprint(&config).unwrap(),
            };
            let mut values = std::collections::HashMap::new();
            values.insert(
                "EIRA_URL".to_string(),
                format!(
                    "http://{}/send?token=url-secret-fixture",
                    source.local_addr().unwrap()
                ),
            );
            values.insert("EIRA_AUTH_HEADER".to_string(), "X-Api-Key".to_string());
            values.insert(
                "EIRA_AUTH_VALUE".to_string(),
                "header-secret-fixture".to_string(),
            );
            values.insert(
                "EIRA_METHODS".to_string(),
                "eth_sendRawTransaction".to_string(),
            );
            let client =
                EndpointClient::new_with_env(endpoint, |name| values.get(name).cloned()).unwrap();
            let response = broadcast_endpoint_client(&tx, &client, &config, &auth).unwrap();
            assert!(
                !response.accepted,
                "HTTP {status} must not count as acceptance"
            );
            assert!(!format!("{response:?}").contains("url-secret-fixture"));
            assert!(!format!("{response:?}").contains("header-secret-fixture"));
            server.join().unwrap();
            std::thread::sleep(std::time::Duration::from_millis(50));
            assert!(
                target.accept().is_err(),
                "HTTP {status} must not be followed"
            );
        }
    }

    #[test]
    fn auth_header_names_are_whitelisted_and_auth_fields_must_match() {
        let dir = secure_fixture_dir();
        let endpoints = vec![
            Endpoint {
                region: None,
                name: "A".into(),
                url: "https://a.example/".into(),
                bearer_file: None,
                api_key_header: Some("X-Forwarded-For".into()),
                api_key_file: Some(dir.path().join("never-read")),
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
            Endpoint {
                region: None,
                name: "B".into(),
                url: "https://b.example/".into(),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
        ];
        let config = fixture_config(endpoints, dir.path());
        assert!(matches!(config.validate(), Err(AbError::EndpointSet)));
    }

    #[test]
    fn authorization_fingerprint_binds_final_gas_limit() {
        let dir = secure_fixture_dir();
        let config = fixture_config(
            vec![
                Endpoint {
                    region: None,
                    name: "A".into(),
                    url: "https://a.example/".into(),
                    bearer_file: None,
                    api_key_header: None,
                    api_key_file: None,
                    url_env: None,
                    api_key_header_env: None,
                    api_key_value_env: None,
                    methods_env: None,
                    notes_env: None,
                },
                Endpoint {
                    region: None,
                    name: "B".into(),
                    url: "https://b.example/".into(),
                    bearer_file: None,
                    api_key_header: None,
                    api_key_file: None,
                    url_env: None,
                    api_key_header_env: None,
                    api_key_value_env: None,
                    methods_env: None,
                    notes_env: None,
                },
            ],
            dir.path(),
        );
        let auth = SendAuthorization {
            fingerprint: config_fingerprint(&config).unwrap(),
        };
        let mut altered = config.clone();
        altered.gas_limit += 1;
        assert!(matches!(
            verify_authorization(&altered, &auth),
            Err(AbError::NotArmed)
        ));
    }

    #[test]
    fn feed_detection_is_hash_specific_and_preserves_arrival_timestamp() {
        let messages = vec![crate::feed::FeedBlockMessage {
            sequence_number: 55,
            recv_mono_ns: 9_876,
            recv_utc: String::new(),
            tx_hashes: vec!["0xabc".into()],
        }];
        assert_eq!(detect_feed_hash(&messages, "0xABC"), Some((9_876, 55)));
        assert_eq!(detect_feed_hash(&messages, "0xdef"), None);
    }

    #[test]
    fn process_scan_matches_actual_bridge_script_and_engine_names() {
        assert!(verify_process_identity(
            91,
            "python3",
            &[
                "python3".into(),
                "/home/ubuntu/hotpath/bridge_x/src/tools/live/hotpath_bridge.py".into()
            ]
        )
        .is_err());
        assert!(verify_process_identity(92, "rh-engine", &[]).is_err());
        assert!(verify_process_identity(93, "rh-lprobe-ab", &[]).is_ok());
    }

    #[test]
    fn l1_fee_cap_is_reserved_in_total_budget_and_url_credentials_are_rejected() {
        let dir = secure_fixture_dir();
        let endpoints = vec![
            Endpoint {
                region: None,
                name: "A".into(),
                url: "https://a.example/".into(),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
            Endpoint {
                region: None,
                name: "B".into(),
                url: "https://b.example/".into(),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                url_env: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: None,
                notes_env: None,
            },
        ];
        let mut config = fixture_config(endpoints, dir.path());
        config.max_total_fee_wei = (config.gas_limit as u128)
            * config.max_fee_per_gas_wei
            * config.max_transactions as u128;
        assert!(matches!(config.validate(), Err(AbError::Budget)));
        config.max_total_fee_wei = u128::MAX;
        config.endpoints[0].url = "https://user:secret@a.example/".into();
        assert!(matches!(config.validate(), Err(AbError::EndpointSet)));
    }

    fn smoke_server(
        status: u16,
        body: &'static str,
        captured: mpsc::Sender<String>,
    ) -> (String, std::thread::JoinHandle<()>) {
        smoke_server_sequence(vec![(status, body)], captured)
    }

    fn smoke_server_sequence<B: Into<String> + Send + 'static>(
        responses: Vec<(u16, B)>,
        captured: mpsc::Sender<String>,
    ) -> (String, std::thread::JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}/", listener.local_addr().unwrap());
        let handle = std::thread::spawn(move || {
            for (status, body) in responses {
                let body = body.into();
                let (mut stream, _) = listener.accept().unwrap();
                let mut request = Vec::new();
                let mut buf = [0u8; 1024];
                loop {
                    let n = stream.read(&mut buf).unwrap();
                    if n == 0 {
                        break;
                    }
                    request.extend_from_slice(&buf[..n]);
                    let text = String::from_utf8_lossy(&request);
                    if let Some(split) = text.find("\r\n\r\n") {
                        let length = text[..split]
                            .lines()
                            .find_map(|line| {
                                line.to_ascii_lowercase()
                                    .strip_prefix("content-length:")
                                    .and_then(|v| v.trim().parse::<usize>().ok())
                            })
                            .unwrap_or(0);
                        if request.len() >= split + 4 + length {
                            break;
                        }
                    }
                }
                captured
                    .send(String::from_utf8_lossy(&request).to_string())
                    .unwrap();
                write!(stream,
                    "HTTP/1.1 {status} Test\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()).unwrap();
            }
        });
        (url, handle)
    }

    #[test]
    fn tls_smoke_parses_chain_id_and_redacts_rpc_error_body() {
        let (tx, rx) = mpsc::channel();
        let (url, server) = smoke_server_sequence(
            vec![
                (200, r#"{"jsonrpc":"2.0","id":1,"result":"0x1237"}"#),
                (
                    200,
                    r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"typed transaction too short"}}"#,
                ),
            ],
            tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "EIRA".into(),
            url: String::new(),
            url_env: Some("URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let client =
            EndpointClient::new_with_env(endpoint, |name| (name == "URL").then(|| url.clone()))
                .unwrap();
        let result = client.tls_smoke();
        let request = rx.recv().unwrap();
        let send_request = rx.recv().unwrap();
        server.join().unwrap();
        assert!(result.ok);
        assert_eq!(result.chain_id, Some(4663));
        assert!(request.contains(r#""method":"eth_chainId","params":[]"#));
        assert!(send_request.contains(r#""method":"eth_sendRawTransaction","params":["0x"]"#));
        assert_eq!(result.send_probe_error_code, Some(-32000));
        assert_eq!(
            result.send_probe_error_kind.as_deref(),
            Some("decode_error")
        );
        assert!(serde_json::to_string(&result)
            .unwrap()
            .contains("typed transaction too short"));

        let (tx, rx) = mpsc::channel();
        let (url, server) = smoke_server_sequence(
            vec![
                (
                    200,
                    r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"secret-response-body"}}"#,
                ),
                (
                    200,
                    r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"typed transaction too short"}}"#,
                ),
            ],
            tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "EIRA".into(),
            url: String::new(),
            url_env: Some("URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let client =
            EndpointClient::new_with_env(endpoint, |name| (name == "URL").then(|| url.clone()))
                .unwrap();
        let failed = client.tls_smoke();
        let _ = rx.recv().unwrap();
        let _ = rx.recv().unwrap();
        server.join().unwrap();
        assert!(!failed.ok);
        assert!(!format!("{failed:?}").contains("secret-response-body"));
        assert!(!serde_json::to_string(&failed)
            .unwrap()
            .contains("secret-response-body"));
        assert_eq!(failed.error_kind.as_deref(), Some("chain_id_or_rpc"));

        let (tx, rx) = mpsc::channel();
        let (url, server) = smoke_server_sequence(
            vec![
                (200, r#"{"jsonrpc":"2.0","id":1,"result":"0x1236"}"#),
                (
                    200,
                    r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"typed transaction too short"}}"#,
                ),
            ],
            tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "EIRA".into(),
            url: String::new(),
            url_env: Some("URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let client =
            EndpointClient::new_with_env(endpoint, |name| (name == "URL").then(|| url.clone()))
                .unwrap();
        let wrong_chain = client.tls_smoke();
        let _ = rx.recv().unwrap();
        let _ = rx.recv().unwrap();
        server.join().unwrap();
        assert!(!wrong_chain.ok);
        assert_eq!(wrong_chain.chain_id, Some(4662));
        assert_eq!(wrong_chain.error_kind.as_deref(), Some("chain_id_or_rpc"));
    }

    #[test]
    fn sequencer_accepts_chain_rpc_error_and_only_known_decode_send_errors() {
        let cases = [
            (
                r#"{"code":-32000,"message":"typed transaction too short"}"#,
                true,
                Some("decode_error"),
                -32000,
            ),
            (
                r#"{"code":-32601,"message":"method not found"}"#,
                false,
                Some("server_error"),
                -32601,
            ),
            (
                r#"{"code":-32000,"message":"backend unavailable"}"#,
                false,
                Some("server_error"),
                -32000,
            ),
        ];
        for (send_error, expected_ok, expected_kind, expected_code) in cases {
            let (tx, rx) = mpsc::channel();
            let chain_error = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"typed transaction too short"}}"#;
            let send_body = format!(r#"{{"jsonrpc":"2.0","id":1,"error":{send_error}}}"#);
            let (url, server) =
                smoke_server_sequence(vec![(200, chain_error.to_string()), (200, send_body)], tx);
            let endpoint = Endpoint {
                region: None,
                name: "SEQUENCER".into(),
                url: String::new(),
                url_env: Some("URL".into()),
                bearer_file: None,
                api_key_header: None,
                api_key_file: None,
                api_key_header_env: None,
                api_key_value_env: None,
                methods_env: Some("METHODS".into()),
                notes_env: None,
            };
            let client = EndpointClient::new_with_env(endpoint, |name| match name {
                "URL" => Some(url.clone()),
                "METHODS" => Some("eth_sendRawTransaction".into()),
                _ => None,
            })
            .unwrap();
            let result = client.tls_smoke();
            let chain_request = rx.recv().unwrap();
            let send_request = rx.recv().unwrap();
            server.join().unwrap();
            assert!(chain_request.contains(r#""method":"eth_chainId","params":[]"#));
            assert!(send_request.contains(r#""method":"eth_sendRawTransaction","params":["0x"]"#));
            assert_eq!(result.chain_id, None);
            assert_eq!(result.ok, expected_ok);
            assert_eq!(result.send_probe_error_kind.as_deref(), expected_kind);
            assert_eq!(result.send_probe_error_code, Some(expected_code));
        }
    }

    #[test]
    fn redacted_raw_rpc_response_drops_reflected_url_and_header_secrets() {
        let (tx, rx) = mpsc::channel();
        let (base_url, server) = smoke_server_sequence(
            vec![
                (
                    200,
                    r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"url-reflected-secret header-reflected-secret"}}"#,
                ),
                (
                    200,
                    r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"typed transaction too short: url-reflected-secret header-reflected-secret"},"untrusted":"drop-me"}"#,
                ),
            ],
            tx,
        );
        let endpoint = Endpoint {
            region: None,
            name: "EIRA".into(),
            url: String::new(),
            url_env: Some("URL".into()),
            bearer_file: None,
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: Some("AUTH_HEADER".into()),
            api_key_value_env: Some("AUTH_VALUE".into()),
            methods_env: None,
            notes_env: None,
        };
        let mut env = std::collections::HashMap::new();
        env.insert(
            "URL".to_string(),
            format!("{base_url}?token=url-reflected-secret"),
        );
        env.insert("AUTH_HEADER".to_string(), "Authorization".into());
        env.insert(
            "AUTH_VALUE".to_string(),
            "Bearer header-reflected-secret".into(),
        );
        let client = EndpointClient::new_with_env(endpoint, |name| env.get(name).cloned()).unwrap();
        let result = client.tls_smoke();
        let first = rx.recv().unwrap().to_ascii_lowercase();
        let second = rx.recv().unwrap().to_ascii_lowercase();
        server.join().unwrap();
        assert!(first.contains("url-reflected-secret"));
        assert!(first.contains("bearer header-reflected-secret"));
        assert!(second.contains("url-reflected-secret"));
        assert!(second.contains("bearer header-reflected-secret"));
        let emitted = serde_json::to_string(&result).unwrap();
        assert!(!emitted.contains("url-reflected-secret"));
        assert!(!emitted.contains("header-reflected-secret"));
        assert!(!emitted.contains("drop-me"));
        assert!(emitted.contains("[REDACTED]"));
        assert_eq!(
            result.send_probe_error_kind.as_deref(),
            Some("decode_error")
        );
    }

    #[test]
    fn blockrazor_smoke_uses_bearer_health_post_and_redacts_http_error() {
        let (tx, rx) = mpsc::channel();
        let (url, server) = smoke_server(503, "sensitive-error-body", tx);
        let dir = secure_fixture_dir();
        let token = dir.path().join("token");
        fs::write(&token, "fixture-secret-token").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&token, fs::Permissions::from_mode(0o600)).unwrap();
        }
        let endpoint = Endpoint {
            region: None,
            name: "BLOCKRAZOR".into(),
            url,
            url_env: None,
            bearer_file: Some(token),
            api_key_header: None,
            api_key_file: None,
            api_key_header_env: None,
            api_key_value_env: None,
            methods_env: None,
            notes_env: None,
        };
        let client = EndpointClient::new(endpoint).unwrap();
        let result = client.tls_smoke();
        let request = rx.recv().unwrap().to_ascii_lowercase();
        server.join().unwrap();
        assert!(!result.ok);
        assert_eq!(result.http_status, Some(503));
        assert_eq!(result.error_kind.as_deref(), Some("http_status"));
        assert!(request.starts_with("post /health "));
        assert!(request.contains("authorization: bearer fixture-secret-token"));
        assert!(!format!("{result:?}").contains("sensitive-error-body"));
    }
}
