//! Transaction Sender - the single broadcast choke point and pre-warmed connection manager.

<<<<<<< HEAD
use crate::connection::{PREALLOC_BUFFER_SIZE, PreWarmedConnection};
use crate::observation::{SendObservation, SendObserver, SendStage};
=======
#[cfg(feature = "test-mock")]
use crate::broadcast::BroadcastConfig;
#[cfg(any(feature = "live", feature = "test-mock"))]
use crate::broadcast::{BroadcastConfigError, ParallelBroadcaster};
use crate::connection::{PREALLOC_BUFFER_SIZE, PreWarmedConnection};
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
use crate::types::{HaltedLatch, LiveKeys, Mode, Permit, SendError, SendOutcome, SignedRawTx};
use rustls::ClientConfig;
use std::net::{SocketAddr, ToSocketAddrs};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, Sender as MpscSender, channel};
<<<<<<< HEAD
use std::sync::{Arc, Mutex, OnceLock};
=======
use std::sync::{Arc, Mutex};
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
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
    pub request_id: u64,
    pub connection_generation: u64,
    pub peer: Option<String>,
    pub payload_len: usize,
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
<<<<<<< HEAD
    observer: Arc<OnceLock<Arc<SendObserver>>>,
=======
    #[cfg(any(feature = "live", feature = "test-mock"))]
    parallel_broadcast: Option<ParallelBroadcaster>,
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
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
        #[cfg(any(feature = "live", feature = "test-mock", test))]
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

    /// Loopback-only constructor for offline test and verification in live feature builds.
    #[cfg(feature = "live")]
    pub fn init_with_addr_loopback(
        config: SenderConfig,
        addr: SocketAddr,
        tls_config: Arc<ClientConfig>,
        live_keys: Option<LiveKeys>,
    ) -> Result<Self, SenderConfigError> {
        if !addr.ip().is_loopback() {
            return Err(SenderConfigError::DisallowedHost(addr.to_string()));
        }
        Self::init_with_addr(config, addr, tls_config, live_keys)
    }

    fn init_with_addr(
        config: SenderConfig,
        addr: SocketAddr,
        tls_config: Arc<ClientConfig>,
        live_keys: Option<LiveKeys>,
    ) -> Result<Self, SenderConfigError> {
        // Pre-warm 2 keep-alive TLS connections
        let conn0 = PreWarmedConnection::connect(addr, &config.host, tls_config.clone(), 0, 0)
            .map_err(|e| SenderConfigError::ConnectionFailed(e.to_string()))?;
        let conn1 = PreWarmedConnection::connect(addr, &config.host, tls_config.clone(), 1, 0)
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
        let observer = Arc::new(OnceLock::<Arc<SendObserver>>::new());

        let mut worker_threads = Vec::new();

        // Background reader thread
        {
            let connections = connections.clone();
            let halted = halted.clone();
            let shutdown = shutdown.clone();
            let observer = observer.clone();
            let handle = thread::Builder::new()
                .name("rh-sender-reader".to_string())
                .spawn(move || {
                    run_reader_loop(in_flight_rx, connections, halted, shutdown, observer);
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
<<<<<<< HEAD
            observer,
=======
            #[cfg(any(feature = "live", feature = "test-mock"))]
            parallel_broadcast: None,
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
            _worker_threads: worker_threads,
        })
    }

    pub fn mode(&self) -> Mode {
        self.mode
    }

    /// Enable bounded, nonblocking send observations. Default sender construction leaves this disabled.
    /// The first observer attached wins; later calls retain the original observer so the sender and
    /// its already-running reader thread always use the same observation queue.
    pub fn with_observer(self, observer: Arc<SendObserver>) -> Self {
        let _ = self.observer.set(observer);
        self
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

    /// Enables the explicitly configured multi-endpoint route. The default
    /// sender leaves this unset and follows the original ALLOWED_HOST socket
    /// path. Constructing workers performs no endpoint network requests.
    #[cfg(feature = "live")]
    pub fn enable_parallel_broadcast(
        &mut self,
        config: crate::broadcast::BroadcastPreparedConfig,
    ) -> Result<(), BroadcastConfigError> {
        if self.parallel_broadcast.is_some() {
            return Err(BroadcastConfigError::InvalidConfig);
        }
        self.parallel_broadcast = Some(ParallelBroadcaster::new(config));
        Ok(())
    }

    /// Loopback TLS-root injection for offline sender tests only.
    #[cfg(feature = "test-mock")]
    pub fn enable_parallel_broadcast_test(
        &mut self,
        config: BroadcastConfig,
        roots: Vec<Vec<u8>>,
    ) -> Result<(), BroadcastConfigError> {
        if self.parallel_broadcast.is_some() {
            return Err(BroadcastConfigError::InvalidConfig);
        }
        self.parallel_broadcast = Some(ParallelBroadcaster::new_test_mock(config, roots)?);
        Ok(())
    }

    /// Sanitized observations from the configured endpoint workers.
    #[cfg(any(feature = "live", feature = "test-mock"))]
    pub fn broadcast_observations(&self) -> Vec<crate::broadcast::EndpointObservation> {
        self.parallel_broadcast
            .as_ref()
            .map(ParallelBroadcaster::observations)
            .unwrap_or_default()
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
        let request_started = self.observation_timestamp();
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
        let payload_len = self.write_buf.len();
        self.emit_observation(
            &tx.order_id,
            &tx.tx_hash,
            req_id,
            None,
            None,
            None,
            payload_len,
            SendStage::RequestStart,
            request_started,
            None,
        );
        *self.last_built_bytes.lock().unwrap() = self.write_buf.clone();

        // 4. Safety mode checks
        #[cfg(any(feature = "live", feature = "test-mock", test))]
        let is_live_mode = self.mode == Mode::Live;
        #[cfg(not(any(feature = "live", feature = "test-mock", test)))]
        let is_live_mode = false;
        if !is_live_mode {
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
<<<<<<< HEAD
=======
        }

        // The opt-in route keeps the exact permit, arm, confirmation, halt,
        // and shutdown choke-point checks above. It sends the same signed
        // JSON-RPC body and returns only after a matching acceptance response.
        #[cfg(any(feature = "live", feature = "test-mock"))]
        if let Some(broadcaster) = &self.parallel_broadcast {
            if permit.shutdown_requested() {
                return Err(SendError::Refused(
                    "shutdown requested before transaction broadcast".to_string(),
                ));
            }
            *self.last_built_bytes.lock().unwrap() = json_body.as_bytes().to_vec();
            return match broadcaster.broadcast(json_body, &tx.tx_hash, req_id) {
                Ok((endpoint_idx, payload_bytes, latency_ns)) => Ok(SendOutcome {
                    order_id: tx.order_id.clone(),
                    tx_hash: tx.tx_hash.clone(),
                    bytes_written: 0,
                    latency_ns,
                    // No pre-warmed socket slot was used; report endpoint
                    // identity separately and retain the legacy field shape.
                    connection_idx: 0,
                    broadcast_endpoint_idx: Some(endpoint_idx),
                    payload_bytes: Some(payload_bytes),
                }),
                Err(reason) => {
                    self.halted
                        .trip("parallel broadcast failed; transaction outcome is ambiguous");
                    Err(SendError::BroadcastAmbiguous(reason))
                }
            };
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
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
<<<<<<< HEAD
        let lock_acquired_at = self.observation_timestamp();
=======
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8

        let conn = match conn_guard.as_mut() {
            Some(c) if c.is_healthy() => c,
            _ => {
                self.no_healthy_counter.fetch_add(1, Ordering::SeqCst);
                return Err(SendError::NoHealthyConnection);
            }
        };

        let peer = self.observer.get().map(|_| conn.peer_addr().to_string());

        self.emit_observation(
            &tx.order_id,
            &tx.tx_hash,
            req_id,
            Some(conn_idx),
            Some(conn.generation()),
            peer.clone(),
            payload_len,
            SendStage::LockAcquired,
            lock_acquired_at,
            None,
        );

        if permit.shutdown_requested() {
            return Err(SendError::Refused(
                "shutdown requested before transaction write".to_string(),
            ));
        }

        // 7. Direct write onto the pre-warmed socket (measure write latency)
        // NEVER reconnects inline and NEVER retries a send!
        let write_start = Instant::now();
        let write_started_at = self.observation_timestamp();
        self.emit_observation(
            &tx.order_id,
            &tx.tx_hash,
            req_id,
            Some(conn_idx),
            Some(conn.generation()),
            peer.clone(),
            payload_len,
            SendStage::WriteStart,
            write_started_at,
            None,
        );
        let bytes_written = match conn.write_http_request(&self.write_buf) {
            Ok(n) => n,
            Err(e) => {
                let write_error_at = self.observation_timestamp();
                self.emit_observation(
                    &tx.order_id,
                    &tx.tx_hash,
                    req_id,
                    Some(conn_idx),
                    Some(conn.generation()),
                    peer.clone(),
                    payload_len,
                    SendStage::WriteError,
                    write_error_at,
                    Some(format!("write_error:{}", e.kind())),
                );
                conn.mark_broken();
                self.halted.trip(&format!("write failure: {}", e));
                return Err(SendError::Transport(e.to_string()));
            }
        };
        let write_completed_at = self.observation_timestamp();
        let latency_ns = write_start.elapsed().as_nanos() as u64;
        self.emit_observation(
            &tx.order_id,
            &tx.tx_hash,
            req_id,
            Some(conn_idx),
            Some(conn.generation()),
            peer.clone(),
            payload_len,
            SendStage::WriteComplete,
            write_completed_at,
            None,
        );

        // 7. Fire-and-forget: dispatch to reader thread
        let in_flight = InFlightTx {
            order_id: tx.order_id.clone(),
            tx_hash: tx.tx_hash.clone(),
            connection_idx: conn_idx,
            request_id: req_id,
            connection_generation: conn.generation(),
            peer: peer.clone(),
            payload_len,
        };
        let dispatched_at = self.observation_timestamp();
        let _ = self.in_flight_tx.send(in_flight);
        self.emit_observation(
            &tx.order_id,
            &tx.tx_hash,
            req_id,
            Some(conn_idx),
            Some(conn.generation()),
            peer,
            payload_len,
            SendStage::Dispatch,
            dispatched_at,
            None,
        );

        Ok(SendOutcome {
            order_id: tx.order_id.clone(),
            tx_hash: tx.tx_hash.clone(),
            bytes_written,
            latency_ns,
            connection_idx: conn_idx,
            broadcast_endpoint_idx: None,
            payload_bytes: None,
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn emit_observation(
        &self,
        order_id: &str,
        tx_hash: &str,
        request_id: u64,
        connection_slot: Option<usize>,
        connection_generation: Option<u64>,
        peer: Option<String>,
        payload_len: usize,
        stage: SendStage,
        timestamp: Option<Result<u64, String>>,
        result: Option<String>,
    ) {
        let Some(observer) = self.observer.get() else {
            return;
        };
        let (monotonic_ns, clock_error) = match timestamp {
            Some(Ok(ns)) => (Some(ns), None),
            Some(Err(e)) => (None, Some(e)),
            None => (None, None),
        };
        observer.emit(SendObservation {
            order_id: order_id.to_string(),
            tx_hash: tx_hash.to_string(),
            request_id,
            connection_slot,
            connection_generation,
            peer,
            payload_len,
            rpc_response_id: None,
            response_tx_hash: None,
            stage,
            monotonic_ns,
            clock_error,
            result,
        });
    }

    fn observation_timestamp(&self) -> Option<Result<u64, String>> {
        self.observer
            .get()
            .map(|_| crate::observation::monotonic_timestamp())
    }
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
    observer: Arc<OnceLock<Arc<SendObserver>>>,
) {
    while !shutdown.load(Ordering::Relaxed) {
        match rx.recv_timeout(Duration::from_millis(50)) {
            Ok(item) => {
                let dequeued_at = observation_timestamp(&observer);
                emit_reader_observation(
                    &observer,
                    &item,
                    SendStage::ReaderDequeue,
                    None,
                    None,
                    None,
                    dequeued_at,
                );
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
<<<<<<< HEAD
                        let response_completed_at = observation_timestamp(&observer);
                        emit_reader_observation(
                            &observer,
                            &item,
                            SendStage::HttpResponseComplete,
                            None,
                            None,
                            None,
                            response_completed_at,
                        );
                        let classification =
                            crate::classify::classify_response(status, &body, &item.tx_hash);
                        let classified_at = observation_timestamp(&observer);
                        if observer.get().is_some() {
                            let response_value: serde_json::Value =
                                serde_json::from_str(&body).unwrap_or(serde_json::Value::Null);
                            let response_id =
                                response_value.get("id").and_then(serde_json::Value::as_u64);
                            let response_hash = response_value
                                .get("result")
                                .and_then(serde_json::Value::as_str)
                                .filter(|hash| is_tx_hash(hash))
                                .map(str::to_owned);
                            let id_matches = response_id == Some(item.request_id);
                            let accepted = matches!(
                                classification,
                                crate::types::ResponseClassification::Ok { .. }
                            ) && id_matches;
                            let result = Some(if id_matches {
                                classification.as_str().to_string()
                            } else {
                                format!("{}:response_id_mismatch", classification.as_str())
                            });
                            emit_reader_observation(
                                &observer,
                                &item,
                                if accepted {
                                    SendStage::RpcAccepted
                                } else {
                                    SendStage::RpcError
                                },
                                result,
                                response_id,
                                response_hash,
                                classified_at,
                            );
                        }
=======
                        let classification =
                            crate::classify::classify_response(status, &body, &item.tx_hash);
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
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
                        let read_error_at = observation_timestamp(&observer);
                        emit_reader_observation(
                            &observer,
                            &item,
                            SendStage::RpcError,
                            Some(format!("transport: {}", e.kind())),
                            None,
                            None,
                            read_error_at,
                        );
                        conn.mark_broken();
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

fn emit_reader_observation(
    observer: &Arc<OnceLock<Arc<SendObserver>>>,
    item: &InFlightTx,
    stage: SendStage,
    result: Option<String>,
    rpc_response_id: Option<u64>,
    response_tx_hash: Option<String>,
    timestamp: Option<Result<u64, String>>,
) {
    if let Some(observer) = observer.get() {
        observer.emit(SendObservation {
            order_id: item.order_id.clone(),
            tx_hash: item.tx_hash.clone(),
            request_id: item.request_id,
            connection_slot: Some(item.connection_idx),
            connection_generation: Some(item.connection_generation),
            peer: item.peer.clone(),
            payload_len: item.payload_len,
            rpc_response_id,
            response_tx_hash,
            stage,
            monotonic_ns: timestamp
                .as_ref()
                .and_then(|result| result.as_ref().ok().copied()),
            clock_error: timestamp.and_then(Result::err),
            result,
        });
    }
}

fn observation_timestamp(
    observer: &Arc<OnceLock<Arc<SendObserver>>>,
) -> Option<Result<u64, String>> {
    observer
        .get()
        .map(|_| crate::observation::monotonic_timestamp())
}

fn is_tx_hash(value: &str) -> bool {
    value.len() == 66
        && value.starts_with("0x")
        && value.as_bytes()[2..].iter().all(u8::is_ascii_hexdigit)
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
<<<<<<< HEAD
                if let Ok(new_conn) = PreWarmedConnection::connect(
                    addr,
                    &host,
                    tls_config.clone(),
                    idx,
                    reconnect_counter.load(Ordering::Relaxed).saturating_add(1),
                ) && let Ok(mut guard) = conn_arc.lock()
=======
                if let Ok(new_conn) =
                    PreWarmedConnection::connect(addr, &host, tls_config.clone(), idx)
                    && let Ok(mut guard) = conn_arc.lock()
>>>>>>> 834b5105a45639a9259691e0a6c4735ef7f321c8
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
