//! Transaction Sender - the single broadcast choke point and pre-warmed connection manager.

use crate::connection::{PREALLOC_BUFFER_SIZE, PreWarmedConnection};
use crate::types::{HaltedLatch, LiveKeys, Mode, Permit, SendError, SendOutcome, SignedRawTx};
use rustls::ClientConfig;
use std::net::{SocketAddr, ToSocketAddrs};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, Sender as MpscSender, channel};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

/// The only allowed sequencer host in production.
pub const ALLOWED_HOST: &str = "sequencer.mainnet.chain.robinhood.com";
/// The only allowed sequencer port in production.
pub const ALLOWED_PORT: u16 = 443;

/// Error creating Sender instance.
#[derive(Debug, thiserror::Error, PartialEq, Eq, Clone)]
pub enum SenderConfigError {
    #[error("endpoint host '{0}' is not allowed (only '{ALLOWED_HOST}' is permitted)")]
    DisallowedHost(String),
    #[error("endpoint port {0} is not allowed (only {ALLOWED_PORT} is permitted)")]
    DisallowedPort(u16),
    #[error("failed to resolve endpoint: {0}")]
    ResolutionFailed(String),
    #[error("connection failed: {0}")]
    ConnectionFailed(String),
    #[error(
        "critical safety check: Live sender refused because TEST_BYPASSES_COMPILED is true in this build"
    )]
    TestBypassesCompiled,
    #[error("TLS configuration error: {0}")]
    TlsConfigError(String),
}

/// Configuration for transaction sender.
#[derive(Debug, Clone)]
pub struct SenderConfig {
    pub mode: Mode,
    pub host: String,
    pub port: u16,
    pub enable_keep_alive_pinger: bool,
}

impl Default for SenderConfig {
    fn default() -> Self {
        Self {
            mode: Mode::Refuse,
            host: ALLOWED_HOST.to_string(),
            port: ALLOWED_PORT,
            enable_keep_alive_pinger: true,
        }
    }
}

/// In-flight transaction notification for reader thread.
#[derive(Debug, Clone)]
pub struct InFlightTx {
    pub order_id: String,
    pub tx_hash: String,
    pub connection_idx: usize,
    #[cfg(feature = "lprobe")]
    compare_response: Option<MpscSender<CompareResponse>>,
    #[cfg(feature = "lprobe")]
    request_id: Option<u64>,
}

/// Response metadata delivered by the independent FIFO reader for the lprobe comparison adapter.
#[cfg(feature = "lprobe")]
#[derive(Debug, Clone)]
pub struct CompareResponse {
    pub request_id: u64,
    pub reader_dequeue_mono_ns: Option<u64>,
    pub recv_mono_ns: Option<u64>,
    pub http_status: Option<u16>,
    pub classification: Option<String>,
    pub error_class: Option<String>,
    pub connection_generation: Option<u64>,
}

/// Result of an lprobe-gated fire-and-forget write. The response receiver is read separately.
#[cfg(feature = "lprobe")]
pub struct CompareSendOutcome {
    pub request_id: u64,
    pub tx_hash: String,
    pub bytes_written: usize,
    pub request_start_mono_ns: u64,
    pub write_start_mono_ns: u64,
    pub write_complete_mono_ns: u64,
    pub reader_enqueue_mono_ns: u64,
    pub send_return_mono_ns: u64,
    pub connection_idx: usize,
    pub response: std::sync::mpsc::Receiver<CompareResponse>,
}

/// Low-latency transaction sender.
pub struct Sender {
    mode: Mode,
    live_keys: Option<LiveKeys>,
    halted: HaltedLatch,
    host: String,
    connections: [Arc<Mutex<Option<PreWarmedConnection>>>; 2],
    active_conn_idx: usize,
    req_counter: Arc<AtomicU64>,
    no_healthy_counter: Arc<AtomicU64>,
    write_buf: Vec<u8>,
    last_built_bytes: Arc<Mutex<Vec<u8>>>,
    in_flight_tx: MpscSender<InFlightTx>,
    #[allow(dead_code)]
    maintenance_paused: Arc<AtomicBool>,
    shutdown: Arc<AtomicBool>,
    reconnect_counter: Arc<AtomicU64>,
    keep_alive_stats: Arc<crate::types::KeepAliveStatsTracker>,
    _worker_threads: Vec<JoinHandle<()>>,
}

/// Returns true for loopback addresses (127.0.0.0/8, ::1) and the "localhost" hostname.
/// This is the production-safe check: TEST-NET and unspecified addresses are NOT included.
/// Only compiled in non-test, non-test-mock builds where it is actually called.
#[cfg(not(any(test, feature = "test-mock")))]
fn is_loopback_only(host: &str) -> bool {
    if host == "localhost" {
        return true;
    }
    if let Ok(ip) = host.parse::<std::net::IpAddr>() {
        match ip {
            std::net::IpAddr::V4(ipv4) => ipv4.is_loopback(),
            std::net::IpAddr::V6(ipv6) => ipv6.is_loopback(),
        }
    } else {
        false
    }
}

/// Returns true for loopback, unspecified (0.0.0.0, ::), and TEST-NET ranges
/// (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24).
/// Only compiled in test / test-mock builds; production must use `is_loopback_only`.
#[cfg(any(test, feature = "test-mock"))]
fn is_loopback_or_testnet(host: &str) -> bool {
    if host == "localhost" {
        return true;
    }
    if let Ok(ip) = host.parse::<std::net::IpAddr>() {
        match ip {
            std::net::IpAddr::V4(ipv4) => {
                let octets = ipv4.octets();
                ipv4.is_loopback()
                    || ipv4.is_unspecified()
                    || (octets[0] == 192 && octets[1] == 0 && octets[2] == 2)
                    || (octets[0] == 198 && octets[1] == 51 && octets[2] == 100)
                    || (octets[0] == 203 && octets[1] == 0 && octets[2] == 113)
            }
            std::net::IpAddr::V6(ipv6) => ipv6.is_loopback() || ipv6.is_unspecified(),
        }
    } else {
        false
    }
}

/// Test/test-mock helper: returns true if the host would be accepted as a refuse-mode
/// safe target (loopback, unspecified, or TEST-NET ranges).
/// Used by integration tests to verify host-validation logic without making network connections.
#[cfg(any(test, feature = "test-mock"))]
pub fn refuse_mode_host_accepted_in_test_build(host: &str) -> bool {
    is_loopback_or_testnet(host)
}

/// Builds the production rustls ClientConfig using an explicit ring CryptoProvider
/// and webpki root certificates.
pub fn build_production_tls_config() -> Result<Arc<ClientConfig>, rustls::Error> {
    let mut root_store = rustls::RootCertStore::empty();
    root_store.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let client_config =
        ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
            .with_safe_default_protocol_versions()?
            .with_root_certificates(root_store)
            .with_no_client_auth();
    Ok(Arc::new(client_config))
}

impl Sender {
    /// Builds the production rustls ClientConfig using an explicit ring CryptoProvider.
    pub fn build_production_tls_config() -> Result<Arc<ClientConfig>, rustls::Error> {
        build_production_tls_config()
    }

    /// Creates a production sender.
    /// Strictly verifies host == ALLOWED_HOST and port == ALLOWED_PORT,
    /// or loopback target in Refuse mode for drill and test verification.
    /// TEST-NET ranges and unspecified addresses are only accepted under
    /// cfg(any(test, feature = "test-mock")).
    pub fn new(
        config: SenderConfig,
        live_keys: Option<LiveKeys>,
    ) -> Result<Self, SenderConfigError> {
        // Defense in depth: a binary that carries test bypasses must never build a LIVE sender.
        if config.mode == Mode::Live && crate::types::TEST_BYPASSES_COMPILED {
            return Err(SenderConfigError::TestBypassesCompiled);
        }

        let is_allowed_host = config.host == ALLOWED_HOST;

        // Production: only loopback ("localhost", 127.0.0.0/8, ::1) is safe.
        // Test/test-mock: also accept TEST-NET (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24)
        // and unspecified (0.0.0.0, ::).
        #[cfg(any(test, feature = "test-mock"))]
        let is_refuse_safe_target =
            config.mode == Mode::Refuse && is_loopback_or_testnet(&config.host);
        #[cfg(not(any(test, feature = "test-mock")))]
        let is_refuse_safe_target = config.mode == Mode::Refuse && is_loopback_only(&config.host);

        if !is_allowed_host && !is_refuse_safe_target {
            return Err(SenderConfigError::DisallowedHost(config.host));
        }
        if is_allowed_host && config.port != ALLOWED_PORT {
            return Err(SenderConfigError::DisallowedPort(config.port));
        }

        let addr = format!("{}:{}", config.host, config.port)
            .to_socket_addrs()
            .map_err(|e| SenderConfigError::ResolutionFailed(e.to_string()))?
            .next()
            .ok_or_else(|| {
                SenderConfigError::ResolutionFailed("no socket addresses found".to_string())
            })?;

        let tls_config = build_production_tls_config()
            .map_err(|e| SenderConfigError::TlsConfigError(e.to_string()))?;

        Self::init_with_addr(config, addr, tls_config, live_keys)
    }

    /// Constructs the comparison-only legacy transport after rh-lprobe has completed its
    /// arming, account, STOP, process, and endpoint gates. Available only to lprobe builds.
    #[cfg(feature = "lprobe")]
    pub fn new_lprobe_compare(config: SenderConfig) -> Result<Self, SenderConfigError> {
        if config.mode != Mode::Live {
            return Err(SenderConfigError::DisallowedHost(config.host));
        }
        if config.host != ALLOWED_HOST {
            return Err(SenderConfigError::DisallowedHost(config.host));
        }
        if config.port != ALLOWED_PORT {
            return Err(SenderConfigError::DisallowedPort(config.port));
        }
        Self::new(config, None)
    }

    /// Test-only constructor allowing mock TLS server endpoints.
    /// Gated strictly by cfg(any(test, feature = "test-mock")) to prevent non-test feature or release builds
    /// from building a sender against non-allow-listed endpoints.
    #[cfg(feature = "test-mock")]
    pub fn new_test_mock(
        config: SenderConfig,
        addr: SocketAddr,
        client_tls_config: Arc<ClientConfig>,
        live_keys: Option<LiveKeys>,
    ) -> Result<Self, SenderConfigError> {
        Self::init_with_addr(config, addr, client_tls_config, live_keys)
    }

    fn init_with_addr(
        config: SenderConfig,
        addr: SocketAddr,
        tls_config: Arc<ClientConfig>,
        live_keys: Option<LiveKeys>,
    ) -> Result<Self, SenderConfigError> {
        // Pre-warm 2 keep-alive TLS connections
        let conn0 = PreWarmedConnection::connect(addr, &config.host, tls_config.clone(), 0)
            .map_err(|e| SenderConfigError::ConnectionFailed(e.to_string()))?;
        let conn1 = PreWarmedConnection::connect(addr, &config.host, tls_config.clone(), 1)
            .map_err(|e| SenderConfigError::ConnectionFailed(e.to_string()))?;

        let connections = [
            Arc::new(Mutex::new(Some(conn0))),
            Arc::new(Mutex::new(Some(conn1))),
        ];

        let halted = HaltedLatch::new();
        let shutdown = Arc::new(AtomicBool::new(false));
        let maintenance_paused = Arc::new(AtomicBool::new(false));
        let (in_flight_tx, in_flight_rx) = channel::<InFlightTx>();
        let req_counter = Arc::new(AtomicU64::new(1));
        let no_healthy_counter = Arc::new(AtomicU64::new(0));
        let reconnect_counter = Arc::new(AtomicU64::new(0));
        let keep_alive_stats = Arc::new(crate::types::KeepAliveStatsTracker::new());

        let mut worker_threads = Vec::new();

        // Background reader thread
        {
            let connections = connections.clone();
            let halted = halted.clone();
            let shutdown = shutdown.clone();
            let handle = thread::Builder::new()
                .name("rh-sender-reader".to_string())
                .spawn(move || {
                    run_reader_loop(in_flight_rx, connections, halted, shutdown);
                })
                .expect("failed to spawn reader thread");
            worker_threads.push(handle);
        }

        // Background keep-alive maintenance thread (reconnects broken connections OFF hot path, pings idle)
        {
            let params = MaintenanceParams {
                connections: connections.clone(),
                addr,
                host: config.host.clone(),
                tls_config,
                enable_keep_alive_pinger: config.enable_keep_alive_pinger,
                maintenance_paused: maintenance_paused.clone(),
                shutdown: shutdown.clone(),
                reconnect_counter: reconnect_counter.clone(),
                keep_alive_stats: keep_alive_stats.clone(),
            };
            let handle = thread::Builder::new()
                .name("rh-sender-maintenance".to_string())
                .spawn(move || {
                    run_maintenance_loop(params);
                })
                .expect("failed to spawn maintenance thread");
            worker_threads.push(handle);
        }

        Ok(Self {
            mode: config.mode,
            live_keys,
            halted,
            host: config.host,
            connections,
            active_conn_idx: 0,
            req_counter,
            no_healthy_counter,
            write_buf: Vec::with_capacity(PREALLOC_BUFFER_SIZE),
            last_built_bytes: Arc::new(Mutex::new(Vec::new())),
            in_flight_tx,
            maintenance_paused,
            shutdown,
            reconnect_counter,
            keep_alive_stats,
            _worker_threads: worker_threads,
        })
    }

    pub fn mode(&self) -> Mode {
        self.mode
    }

    pub fn is_halted(&self) -> bool {
        self.halted.is_halted()
    }

    pub fn halt_reason(&self) -> Option<String> {
        self.halted.reason()
    }

    pub fn halted_latch(&self) -> HaltedLatch {
        self.halted.clone()
    }

    /// Test helper to simulate peer disconnections on all active connections.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn mark_all_connections_broken_for_test(&self) {
        for slot in &self.connections {
            if let Ok(mut guard) = slot.lock()
                && let Some(ref mut c) = *guard
            {
                c.mark_broken();
            }
        }
    }

    /// Test helper to pause the background maintenance loop to prevent race conditions during tests.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn pause_maintenance_for_test(&self) {
        self.maintenance_paused.store(true, Ordering::SeqCst);
    }

    /// Test helper to resume the background maintenance loop.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn resume_maintenance_for_test(&self) {
        self.maintenance_paused.store(false, Ordering::SeqCst);
    }

    /// Count of send_raw refusals due to lack of healthy pre-warmed connections.
    pub fn no_healthy_connection_count(&self) -> u64 {
        self.no_healthy_counter.load(Ordering::SeqCst)
    }

    /// Access to the last built request bytes for audit/testing.
    pub fn last_built_request_bytes(&self) -> Vec<u8> {
        self.last_built_bytes.lock().unwrap().clone()
    }

    /// Returns the number of background reconnection events performed by the maintenance thread.
    pub fn reconnect_count(&self) -> u64 {
        self.reconnect_counter.load(Ordering::SeqCst)
    }

    /// Returns a report of keep-alive pings sent, responses, classification and RTT percentiles.
    pub fn keep_alive_stats(&self) -> crate::types::KeepAliveStatsReport {
        self.keep_alive_stats.report()
    }

    /// Returns snapshots of both pre-warmed connection slots.
    pub fn connection_snapshots(&self) -> [Option<crate::types::ConnectionSnapshot>; 2] {
        let mut snapshots = [None, None];
        for (idx, slot) in self.connections.iter().enumerate() {
            if let Ok(guard) = slot.lock()
                && let Some(ref conn) = *guard
            {
                snapshots[idx] = Some(crate::types::ConnectionSnapshot {
                    connection_idx: idx,
                    peer_addr: Some(conn.peer_addr().to_string()),
                    local_addr: conn.local_addr().map(|a| a.to_string()),
                    tls_handshake_ms: conn.handshake_time_ms(),
                    is_healthy: conn.is_healthy(),
                });
            }
        }
        snapshots
    }

    /// Broadcasts a signed raw transaction.
    ///
    /// SAFETY CHOKE POINT:
    /// - `refuse` mode (default): builds the exact request bytes and then refuses without writing.
    /// - `live` mode: checked inside this function on EVERY call:
    ///   mode == live, explicit LiveKeys token, CLI confirmation flag, Permit object.
    /// - Unexpected response or halted state rejects immediately.
    /// - NEVER reconnects inline and NEVER retries a send automatically.
    /// - If no healthy connection exists, refuses with `NoHealthyConnection` (counted).
    pub fn send_raw(
        &mut self,
        tx: &SignedRawTx,
        live_keys: Option<&LiveKeys>,
        permit: &Permit<'_>,
        cli_confirmed: bool,
    ) -> Result<SendOutcome, SendError> {
        // 1. Check halted latch
        if self.halted.is_halted() {
            let reason = self
                .halted
                .reason()
                .unwrap_or_else(|| "previous failure".to_string());
            return Err(SendError::Halted(format!("sender is halted: {}", reason)));
        }

        // 2. Unforgeable permit validation:
        // - Permit must be committed (commit_sent / journal fdatasync occurred before any send)
        // - Permit must belong to this exact order
        // - Permit must be bound to this exact tx_hash
        if !permit.is_committed() {
            return Err(SendError::Refused(
                "permit is not committed: commit_sent (journal fdatasync) must precede send_raw"
                    .to_string(),
            ));
        }
        if permit.order_id() != tx.order_id {
            return Err(SendError::Refused(format!(
                "permit order_id '{}' does not match tx order_id '{}'",
                permit.order_id(),
                tx.order_id
            )));
        }
        match permit.committed_tx_hash() {
            Some(h) if h.eq_ignore_ascii_case(&tx.tx_hash) => {}
            Some(h) => {
                return Err(SendError::Refused(format!(
                    "permit committed tx_hash '{}' does not match tx tx_hash '{}'",
                    h, tx.tx_hash
                )));
            }
            None => {
                return Err(SendError::Refused(
                    "permit is missing committed tx_hash binding".to_string(),
                ));
            }
        }

        // 3. Format request payload
        // NOTE: The broadcast method string appears in this function and nowhere else in src/
        let method = if tx.timestamp_max.is_some() {
            "eth_sendRawTransactionConditional"
        } else {
            "eth_sendRawTransaction"
        };

        let req_id = self.req_counter.fetch_add(1, Ordering::SeqCst);

        // Pre-allocate and format request bytes into write_buf without heap allocation
        self.write_buf.clear();
        let hex_payload = hex::encode(&tx.raw_bytes);

        let json_body = if let Some(ts_max) = tx.timestamp_max {
            format!(
                r#"{{"jsonrpc":"2.0","id":{},"method":"{}","params":["0x{}",{{"timestampMax":{}}}]}}"#,
                req_id, method, hex_payload, ts_max
            )
        } else {
            format!(
                r#"{{"jsonrpc":"2.0","id":{},"method":"{}","params":["0x{}"]}}"#,
                req_id, method, hex_payload
            )
        };

        let http_request = format!(
            "POST / HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            self.host,
            json_body.len(),
            json_body
        );

        self.write_buf.extend_from_slice(http_request.as_bytes());
        *self.last_built_bytes.lock().unwrap() = self.write_buf.clone();

        // 4. Safety mode checks
        if self.mode != Mode::Live {
            return Err(SendError::Refused(
                "refuse mode: built request bytes, refused broadcast at choke point without writing".to_string(),
            ));
        }

        // 5. Live mode keys & permit checks
        let effective_keys = live_keys.or(self.live_keys.as_ref());
        if effective_keys.is_none() {
            return Err(SendError::Refused(
                "missing LiveKeys token in live mode".to_string(),
            ));
        }

        if !cli_confirmed {
            return Err(SendError::Refused(
                "missing CLI confirmation flag in live mode".to_string(),
            ));
        }

        // 6. Select a healthy pre-warmed connection without inline reconnect
        let mut chosen_slot = None;
        for offset in 0..2 {
            let idx = (self.active_conn_idx + offset) % 2;
            let conn_arc = &self.connections[idx];
            if let Ok(guard) = conn_arc.try_lock()
                && let Some(ref conn) = *guard
                && conn.is_healthy()
            {
                chosen_slot = Some((idx, conn_arc.clone()));
                break;
            }
        }

        let (conn_idx, conn_arc) = match chosen_slot {
            Some(pair) => pair,
            None => {
                // Fallback blocking check
                let mut found = None;
                for offset in 0..2 {
                    let idx = (self.active_conn_idx + offset) % 2;
                    let conn_arc = &self.connections[idx];
                    if let Ok(guard) = conn_arc.lock()
                        && let Some(ref conn) = *guard
                        && conn.is_healthy()
                    {
                        found = Some((idx, conn_arc.clone()));
                        break;
                    }
                }
                match found {
                    Some(pair) => pair,
                    None => {
                        self.no_healthy_counter.fetch_add(1, Ordering::SeqCst);
                        return Err(SendError::NoHealthyConnection);
                    }
                }
            }
        };

        self.active_conn_idx = (conn_idx + 1) % 2;

        let mut conn_guard = conn_arc
            .lock()
            .map_err(|_| SendError::Transport("failed to acquire connection lock".to_string()))?;

        let conn = match conn_guard.as_mut() {
            Some(c) if c.is_healthy() => c,
            _ => {
                self.no_healthy_counter.fetch_add(1, Ordering::SeqCst);
                return Err(SendError::NoHealthyConnection);
            }
        };

        // 7. Direct write onto the pre-warmed socket (measure write latency)
        // NEVER reconnects inline and NEVER retries a send!
        let write_start = Instant::now();
        let bytes_written = match conn.write_http_request(&self.write_buf) {
            Ok(n) => n,
            Err(e) => {
                conn.mark_broken();
                self.halted.trip(&format!("write failure: {}", e));
                return Err(SendError::Transport(e.to_string()));
            }
        };
        let latency_ns = write_start.elapsed().as_nanos() as u64;

        // 7. Fire-and-forget: dispatch to reader thread
        let in_flight = InFlightTx {
            order_id: tx.order_id.clone(),
            tx_hash: tx.tx_hash.clone(),
            connection_idx: conn_idx,
            #[cfg(feature = "lprobe")]
            compare_response: None,
            #[cfg(feature = "lprobe")]
            request_id: None,
        };
        let _ = self.in_flight_tx.send(in_flight);

        Ok(SendOutcome {
            order_id: tx.order_id.clone(),
            tx_hash: tx.tx_hash.clone(),
            bytes_written,
            latency_ns,
            connection_idx: conn_idx,
        })
    }

    /// lprobe-only adapter using the pinned sender's legacy HTTP/1.1 framing and independent
    /// FIFO response reader. This returns immediately after the request write and enqueue.
    #[cfg(feature = "lprobe")]
    pub fn send_compare_raw(
        &mut self,
        raw_tx_bytes: &[u8],
        tx_hash: &str,
    ) -> Result<CompareSendOutcome, SendError> {
        if self.halted.is_halted() {
            let reason = self
                .halted
                .reason()
                .unwrap_or_else(|| "previous failure".to_string());
            return Err(SendError::Halted(format!("sender is halted: {}", reason)));
        }
        let request_start_mono_ns = monotonic_ns()
            .ok_or_else(|| SendError::Transport("CLOCK_MONOTONIC unavailable".into()))?;
        let request_id = self.req_counter.fetch_add(1, Ordering::SeqCst);
        self.write_buf.clear();
        let body = format!(
            r#"{{"jsonrpc":"2.0","id":{},"method":"eth_sendRawTransaction","params":["0x{}"]}}"#,
            request_id,
            hex::encode(raw_tx_bytes)
        );
        let request = format!(
            "POST / HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            self.host,
            body.len(),
            body
        );
        self.write_buf.extend_from_slice(request.as_bytes());
        *self.last_built_bytes.lock().unwrap() = self.write_buf.clone();
        if self.mode != Mode::Live {
            return Err(SendError::Refused(
                "refuse mode: comparison adapter will not write".into(),
            ));
        }

        let mut chosen = None;
        for offset in 0..2 {
            let idx = (self.active_conn_idx + offset) % 2;
            let slot = &self.connections[idx];
            if let Ok(guard) = slot.try_lock()
                && let Some(conn) = guard.as_ref()
                && conn.is_healthy()
            {
                chosen = Some((idx, slot.clone()));
                break;
            }
        }
        let (idx, slot) = match chosen {
            Some(pair) => pair,
            None => {
                for offset in 0..2 {
                    let candidate = (self.active_conn_idx + offset) % 2;
                    let slot = &self.connections[candidate];
                    if let Ok(guard) = slot.lock()
                        && let Some(conn) = guard.as_ref()
                        && conn.is_healthy()
                    {
                        chosen = Some((candidate, slot.clone()));
                        break;
                    }
                }
                chosen.ok_or(SendError::NoHealthyConnection)?
            }
        };
        self.active_conn_idx = (idx + 1) % 2;
        let mut guard = slot
            .lock()
            .map_err(|e| SendError::Transport(e.to_string()))?;
        let conn = guard
            .as_mut()
            .filter(|c| c.is_healthy())
            .ok_or(SendError::NoHealthyConnection)?;
        let write_start_mono_ns = monotonic_ns()
            .ok_or_else(|| SendError::Transport("CLOCK_MONOTONIC unavailable".into()))?;
        let bytes_written = match conn.write_http_request(&self.write_buf) {
            Ok(n) => n,
            Err(e) => {
                conn.mark_broken();
                self.halted.trip(&format!("write failure: {e}"));
                return Err(SendError::Transport(e.to_string()));
            }
        };
        let write_complete_mono_ns = monotonic_ns()
            .ok_or_else(|| SendError::Transport("CLOCK_MONOTONIC unavailable".into()))?;
        let (response_tx, response) = std::sync::mpsc::channel();
        let reader_enqueue_mono_ns = monotonic_ns()
            .ok_or_else(|| SendError::Transport("CLOCK_MONOTONIC unavailable".into()))?;
        self.in_flight_tx
            .send(InFlightTx {
                order_id: format!("compare-{request_id}"),
                tx_hash: tx_hash.to_owned(),
                connection_idx: idx,
                compare_response: Some(response_tx),
                request_id: Some(request_id),
            })
            .map_err(|e| SendError::Transport(e.to_string()))?;
        let send_return_mono_ns = monotonic_ns()
            .ok_or_else(|| SendError::Transport("CLOCK_MONOTONIC unavailable".into()))?;
        Ok(CompareSendOutcome {
            request_id,
            tx_hash: tx_hash.to_owned(),
            bytes_written,
            request_start_mono_ns,
            write_start_mono_ns,
            write_complete_mono_ns,
            reader_enqueue_mono_ns,
            send_return_mono_ns,
            connection_idx: idx,
            response,
        })
    }

    /// Narrow, direct transaction transmission path for the landing probe (rh-lprobe).
    ///
    /// Exclusively compiled under the `lprobe` feature. Never compiled into rh_engine or rh_submit.
    /// Reuses the exact same production TLS + keep-alive connection pool as `send_raw`,
    /// but measures synchronous write latency and HTTP response latency without involving
    /// the arbitrage journal/Permit system or background reader threads.
    #[cfg(feature = "lprobe")]
    pub fn send_probe_raw(
        &mut self,
        raw_tx_bytes: &[u8],
        tx_hash: &str,
    ) -> Result<ProbeSendOutcome, SendError> {
        if self.halted.is_halted() {
            let reason = self
                .halted
                .reason()
                .unwrap_or_else(|| "previous failure".to_string());
            return Err(SendError::Halted(format!("sender is halted: {}", reason)));
        }

        let req_id = self.req_counter.fetch_add(1, Ordering::SeqCst);
        self.write_buf.clear();
        let hex_payload = hex::encode(raw_tx_bytes);
        let json_body = format!(
            r#"{{"jsonrpc":"2.0","id":{},"method":"eth_sendRawTransaction","params":["0x{}"]}}"#,
            req_id, hex_payload
        );
        let http_request = format!(
            "POST / HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            self.host,
            json_body.len(),
            json_body
        );
        self.write_buf.extend_from_slice(http_request.as_bytes());
        *self.last_built_bytes.lock().unwrap() = self.write_buf.clone();

        if self.mode != Mode::Live {
            return Err(SendError::Refused(
                "refuse mode: built request bytes, refused broadcast at choke point without writing".to_string(),
            ));
        }

        // Select a healthy pre-warmed connection without inline reconnect
        let mut chosen_slot = None;
        for offset in 0..2 {
            let idx = (self.active_conn_idx + offset) % 2;
            let conn_arc = &self.connections[idx];
            if let Ok(guard) = conn_arc.try_lock()
                && let Some(ref conn) = *guard
                && conn.is_healthy()
            {
                chosen_slot = Some((idx, conn_arc.clone()));
                break;
            }
        }

        let (conn_idx, conn_arc) = match chosen_slot {
            Some(pair) => pair,
            None => {
                let mut found = None;
                for offset in 0..2 {
                    let idx = (self.active_conn_idx + offset) % 2;
                    let conn_arc = &self.connections[idx];
                    if let Ok(guard) = conn_arc.lock()
                        && let Some(ref conn) = *guard
                        && conn.is_healthy()
                    {
                        found = Some((idx, conn_arc.clone()));
                        break;
                    }
                }
                match found {
                    Some(pair) => pair,
                    None => {
                        self.no_healthy_counter.fetch_add(1, Ordering::SeqCst);
                        return Err(SendError::NoHealthyConnection);
                    }
                }
            }
        };

        self.active_conn_idx = (conn_idx + 1) % 2;

        let mut conn_guard = conn_arc
            .lock()
            .map_err(|_| SendError::Transport("failed to acquire connection lock".to_string()))?;

        let conn = match conn_guard.as_mut() {
            Some(c) if c.is_healthy() => c,
            _ => {
                self.no_healthy_counter.fetch_add(1, Ordering::SeqCst);
                return Err(SendError::NoHealthyConnection);
            }
        };

        let write_start = Instant::now();
        let bytes_written = match conn.write_http_request(&self.write_buf) {
            Ok(n) => n,
            Err(e) => {
                conn.mark_broken();
                self.halted.trip(&format!("write failure: {}", e));
                return Err(SendError::Transport(e.to_string()));
            }
        };
        let write_latency_ns = write_start.elapsed().as_nanos() as u64;

        let resp_start = Instant::now();
        let (status, body) = match conn.read_http_response() {
            Ok(pair) => pair,
            Err(e) => {
                conn.mark_broken();
                self.halted.trip(&format!("read failure: {}", e));
                return Err(SendError::Transport(e.to_string()));
            }
        };
        let response_latency_ns = resp_start.elapsed().as_nanos() as u64;

        let classification = crate::classify::classify_response(status, &body, tx_hash);
        if classification.should_halt() {
            let snippet: String = body.chars().take(200).collect();
            self.halted.trip(&format!(
                "classification {}: {}",
                classification.as_str(),
                snippet
            ));
        }

        Ok(ProbeSendOutcome {
            bytes_written,
            write_latency_ns,
            response_latency_ns,
            http_status: status,
            classification,
            response_body: body,
        })
    }
}

#[cfg(feature = "lprobe")]
#[derive(Debug, Clone)]
pub struct ProbeSendOutcome {
    pub bytes_written: usize,
    pub write_latency_ns: u64,
    pub response_latency_ns: u64,
    pub http_status: u16,
    pub classification: crate::types::ResponseClassification,
    pub response_body: String,
}

impl Drop for Sender {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::SeqCst);
    }
}

fn run_reader_loop(
    rx: Receiver<InFlightTx>,
    connections: [Arc<Mutex<Option<PreWarmedConnection>>>; 2],
    halted: HaltedLatch,
    shutdown: Arc<AtomicBool>,
) {
    while !shutdown.load(Ordering::Relaxed) {
        match rx.recv_timeout(Duration::from_millis(50)) {
            Ok(item) => {
                #[cfg(feature = "lprobe")]
                let reader_dequeue_mono_ns = monotonic_ns();
                let conn_arc = connections[item.connection_idx].clone();
                let mut conn_guard = match conn_arc.lock() {
                    Ok(c) => c,
                    Err(e) => {
                        halted.trip(&format!("lock poisoned: {}", e));
                        continue;
                    }
                };

                let conn = match conn_guard.as_mut() {
                    Some(c) => c,
                    None => {
                        halted.trip(&format!(
                            "missing connection: slot {} empty",
                            item.connection_idx
                        ));
                        continue;
                    }
                };

                match conn.read_http_response() {
                    Ok((status, body)) => {
                        let classification =
                            crate::classify::classify_response(status, &body, &item.tx_hash);
                        #[cfg(feature = "lprobe")]
                        if let (Some(sender), Some(request_id)) =
                            (&item.compare_response, item.request_id)
                        {
                            let (checked_classification, error_class) =
                                compare_response_classification(
                                    status,
                                    &body,
                                    request_id,
                                    &item.tx_hash,
                                );
                            let _ = sender.send(CompareResponse {
                                request_id,
                                reader_dequeue_mono_ns,
                                recv_mono_ns: monotonic_ns(),
                                http_status: Some(status),
                                classification: checked_classification,
                                error_class,
                                connection_generation: None,
                            });
                        }
                        if classification.should_halt() {
                            let snippet: String = body.chars().take(200).collect();
                            halted.trip(&format!(
                                "classification {}: {}",
                                classification.as_str(),
                                snippet
                            ));
                        }
                    }
                    Err(e) => {
                        conn.mark_broken();
                        #[cfg(feature = "lprobe")]
                        if let (Some(sender), Some(request_id)) =
                            (&item.compare_response, item.request_id)
                        {
                            let _ = sender.send(CompareResponse {
                                request_id,
                                reader_dequeue_mono_ns,
                                recv_mono_ns: monotonic_ns(),
                                http_status: None,
                                classification: None,
                                error_class: Some("transport_read".to_owned()),
                                connection_generation: None,
                            });
                        }
                        // Transport read error on in-flight transaction halts sender
                        halted.trip(&format!("read failure: {}", e));
                    }
                }
            }
            Err(_) => {
                // Timeout, check shutdown
            }
        }
    }
}

#[cfg(feature = "lprobe")]
fn monotonic_ns() -> Option<u64> {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: clock_gettime writes one valid timespec to the supplied pointer.
    let rc = unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) };
    if rc != 0 {
        return None;
    }
    Some(
        (ts.tv_sec as u64)
            .saturating_mul(1_000_000_000)
            .saturating_add(ts.tv_nsec as u64),
    )
}

#[cfg(feature = "lprobe")]
fn compare_response_classification(
    status: u16,
    body: &str,
    expected_id: u64,
    expected_hash: &str,
) -> (Option<String>, Option<String>) {
    let parsed: serde_json::Value = match serde_json::from_str(body) {
        Ok(value) => value,
        Err(_) => return (None, Some("invalid_json".into())),
    };
    if status != 200 {
        return (None, Some("http_status".into()));
    }
    if parsed.get("id").and_then(serde_json::Value::as_u64) != Some(expected_id) {
        return (None, Some("rpc_id_mismatch".into()));
    }
    if let Some(error) = parsed.get("error") {
        return (
            None,
            Some(
                match error.get("code").and_then(serde_json::Value::as_i64) {
                    Some(-32000) | Some(-32003) => "rpc_rejected",
                    Some(-32600) | Some(-32601) | Some(-32602) => "rpc_method_or_params",
                    _ => "rpc_error",
                }
                .into(),
            ),
        );
    }
    match parsed.get("result").and_then(serde_json::Value::as_str) {
        Some(hash) if hash.eq_ignore_ascii_case(expected_hash) => {
            (Some("accepted_exact_hash".into()), None)
        }
        Some(_) => (None, Some("tx_hash_mismatch".into())),
        None => (None, Some("missing_result".into())),
    }
}

#[cfg(all(test, feature = "lprobe"))]
mod compare_response_tests {
    use super::compare_response_classification;

    #[test]
    fn compare_ack_requires_exact_rpc_id_and_hash_without_exposing_body() {
        let expected = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        let (class, error) = compare_response_classification(
            200,
            &format!(r#"{{"jsonrpc":"2.0","id":4,"result":"{expected}"}}"#),
            4,
            expected,
        );
        assert_eq!(class.as_deref(), Some("accepted_exact_hash"));
        assert_eq!(error, None);

        let (_, wrong_id) = compare_response_classification(
            200,
            &format!(r#"{{"jsonrpc":"2.0","id":5,"result":"{expected}"}}"#),
            4,
            expected,
        );
        assert_eq!(wrong_id.as_deref(), Some("rpc_id_mismatch"));
        let (_, wrong_hash) = compare_response_classification(
            200,
            r#"{"jsonrpc":"2.0","id":4,"result":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}"#,
            4,
            expected,
        );
        assert_eq!(wrong_hash.as_deref(), Some("tx_hash_mismatch"));
        let (_, rpc_error) = compare_response_classification(
            200,
            r#"{"jsonrpc":"2.0","id":4,"error":{"code":-32000,"message":"secret material must not escape"}}"#,
            4,
            expected,
        );
        assert_eq!(rpc_error.as_deref(), Some("rpc_rejected"));
        assert!(!format!("{rpc_error:?}").contains("secret material"));
    }
}

struct MaintenanceParams {
    connections: [Arc<Mutex<Option<PreWarmedConnection>>>; 2],
    addr: SocketAddr,
    host: String,
    tls_config: Arc<ClientConfig>,
    enable_keep_alive_pinger: bool,
    maintenance_paused: Arc<AtomicBool>,
    shutdown: Arc<AtomicBool>,
    reconnect_counter: Arc<AtomicU64>,
    keep_alive_stats: Arc<crate::types::KeepAliveStatsTracker>,
}

fn run_maintenance_loop(params: MaintenanceParams) {
    let MaintenanceParams {
        connections,
        addr,
        host,
        tls_config,
        enable_keep_alive_pinger,
        maintenance_paused,
        shutdown,
        reconnect_counter,
        keep_alive_stats,
    } = params;

    while !shutdown.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_millis(50));
        if shutdown.load(Ordering::Relaxed) {
            break;
        }

        if maintenance_paused.load(Ordering::Relaxed) {
            continue;
        }

        let now = Instant::now();

        for (idx, conn_arc) in connections.iter().enumerate() {
            if shutdown.load(Ordering::Relaxed) {
                break;
            }

            let needs_reconnect = match conn_arc.try_lock() {
                Ok(guard) => match guard.as_ref() {
                    None => true,
                    Some(conn) => !conn.is_healthy(),
                },
                Err(_) => false,
            };

            if needs_reconnect {
                // Re-establish OFF the hot path with a fresh TLS handshake
                if let Ok(new_conn) =
                    PreWarmedConnection::connect(addr, &host, tls_config.clone(), idx)
                    && let Ok(mut guard) = conn_arc.lock()
                {
                    *guard = Some(new_conn);
                    reconnect_counter.fetch_add(1, Ordering::SeqCst);
                }
            } else if enable_keep_alive_pinger
                && let Ok(mut guard) = conn_arc.try_lock()
                && let Some(ref mut conn) = *guard
                && conn.is_healthy()
                && now.duration_since(conn.last_activity())
                    >= crate::connection::KEEP_ALIVE_IDLE_INTERVAL
            {
                keep_alive_stats.record_sent();
                match conn.send_keep_alive_ping() {
                    Ok(outcome) => {
                        keep_alive_stats.record_response(outcome.rtt_us, outcome.classification);
                    }
                    Err(_) => {
                        conn.mark_broken();
                        keep_alive_stats.record_failed();
                    }
                }
            }
        }
    }
}
