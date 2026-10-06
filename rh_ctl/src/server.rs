use crate::clock::DynClock;
use crate::error::CtlError;
use crate::gate::Gate;
use crate::types::{RawJson, EXT_UNACKED_OUTCOMES};
use crate::types::{
    parse_inbound_line, Halted, Hello, InboundMessage, OutboundMessage,
};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

#[derive(Debug, Clone)]
pub struct ServerConfig {
    pub socket_path: PathBuf,
    pub instance_id: String,
    pub version: String,
    pub mode: String,
    pub address: String,
    pub executor: String,
    pub armed: bool,
    pub trace_path: Option<PathBuf>,
}

impl Default for ServerConfig {
    fn default() -> Self {
        Self {
            socket_path: PathBuf::from("/tmp/rh_ctl.sock"),
            instance_id: "rh_ctl".to_string(),
            version: "0.3".to_string(),
            mode: "refuse".to_string(),
            address: String::new(),
            executor: String::new(),
            armed: false,
            trace_path: None,
        }
    }
}

#[derive(Clone)]
pub struct TraceLogger {
    file: Arc<std::sync::Mutex<std::fs::File>>,
}

impl TraceLogger {
    pub fn open(path: &Path) -> Result<Self, std::io::Error> {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let mut opts = std::fs::OpenOptions::new();
        opts.create(true).append(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let file = opts.open(path)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600));
        }
        Ok(Self {
            file: Arc::new(std::sync::Mutex::new(file)),
        })
    }

    pub fn log_msg(&self, direction: &str, ts_ms: u64, msg: &serde_json::Value) {
        let msg_type = msg.get("type").and_then(|v| v.as_str()).unwrap_or("unknown");
        let entry = serde_json::json!({
            "direction": direction,
            "msg_type": msg_type,
            "ts_ms": ts_ms,
            "msg": msg,
        });
        if let Ok(line) = serde_json::to_string(&entry) {
            if let Ok(mut f) = self.file.lock() {
                let _ = writeln!(f, "{}", line);
                let _ = f.flush();
            }
        }
    }
}

pub struct ControlPlaneServer {
    config: ServerConfig,
    running: Arc<AtomicBool>,
    halted_flushed: Arc<AtomicBool>,
    server_thread: Option<JoinHandle<()>>,
}

/// Verifies that the parent directory of `path` has 0700 permissions and is owned by current uid.
pub fn verify_parent_dir(path: &Path) -> Result<(), CtlError> {
    let parent = path.parent().ok_or_else(|| {
        CtlError::DirectoryPermission("Socket path has no parent directory".to_string())
    })?;

    if !parent.exists() {
        return Err(CtlError::DirectoryPermission(format!(
            "Parent directory {:?} does not exist",
            parent
        )));
    }

    let metadata = std::fs::metadata(parent)?;
    let mode = metadata.permissions().mode() & 0o777;
    if mode != 0o700 {
        return Err(CtlError::DirectoryPermission(format!(
            "Parent directory {:?} permissions 0{:o} != 0700",
            parent, mode
        )));
    }

    let current_uid = unsafe { libc::geteuid() };
    if metadata.uid() != current_uid {
        return Err(CtlError::DirectoryPermission(format!(
            "Parent directory {:?} uid {} != current uid {}",
            parent,
            metadata.uid(),
            current_uid
        )));
    }

    Ok(())
}

impl ControlPlaneServer {
    /// Starts the blocking UDS server on its own thread.
    pub fn start(
        config: ServerConfig,
        gate: Arc<Gate>,
        clock: DynClock,
    ) -> Result<Self, CtlError> {
        // 1. Verify parent directory permissions (0700 & current uid)
        verify_parent_dir(&config.socket_path)?;

        // 2. Remove stale socket file if it exists
        if config.socket_path.exists() {
            let _ = std::fs::remove_file(&config.socket_path);
        }

        let trace_logger = if let Some(ref tp) = config.trace_path {
            Some(TraceLogger::open(tp)?)
        } else {
            None
        };

        // 3. Bind UnixListener
        let listener = UnixListener::bind(&config.socket_path)?;
        listener.set_nonblocking(true)?;

        let (outbound_tx, outbound_rx) = channel::<OutboundMessage>();
        gate.set_outbound_sender(outbound_tx.clone());

        let running = Arc::new(AtomicBool::new(true));
        let running_clone = Arc::clone(&running);
        let config_clone = config.clone();
        let halted_flushed = Arc::new(AtomicBool::new(false));
        let halted_flushed_clone = Arc::clone(&halted_flushed);

        let server_thread = thread::Builder::new()
            .name("rh_ctl_uds_server".to_string())
            .spawn(move || {
                Self::run_loop(
                    listener,
                    config_clone,
                    gate,
                    clock,
                    outbound_rx,
                    trace_logger,
                    running_clone,
                    halted_flushed_clone,
                );
            })?;

        Ok(Self {
            config,
            running,
            halted_flushed,
            server_thread: Some(server_thread),
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn run_loop(
        listener: UnixListener,
        config: ServerConfig,
        gate: Arc<Gate>,
        clock: DynClock,
        outbound_rx: Receiver<OutboundMessage>,
        trace_logger: Option<TraceLogger>,
        running: Arc<AtomicBool>,
        halted_flushed: Arc<AtomicBool>,
    ) {
        let mut active_client: Option<(Arc<AtomicBool>, Sender<OutboundMessage>)> = None;
        let mut last_activity_ns = clock.monotonic_now_ns();

        while running.load(Ordering::Relaxed) {
            gate.poller_health_tick();
            // Check if active client disconnected
            if let Some((ref is_conn, _)) = active_client {
                if !is_conn.load(Ordering::Acquire) {
                    active_client = None;
                }
            }

            // Check for incoming connections
            match listener.accept() {
                Ok((stream, _addr)) => {
                    let has_active = active_client
                        .as_ref()
                        .is_some_and(|(c, _)| c.load(Ordering::Acquire));

                    if has_active {
                        // Enforce single-client rule: reject second connection immediately
                        drop(stream);
                    } else {
                        // Ensure accepted stream is in blocking mode
                        let _ = stream.set_nonblocking(false);
                        let _ = stream.set_read_timeout(Some(Duration::from_millis(50)));
                        let _ = stream.set_write_timeout(Some(Duration::from_millis(1000)));

                        let is_connected = Arc::new(AtomicBool::new(true));
                        let is_connected_writer = Arc::clone(&is_connected);
                        let is_connected_reader = Arc::clone(&is_connected);
                        let (client_tx, client_rx) = channel::<OutboundMessage>();

                        // Clone stream for reading and writing
                        if let Ok(reader_stream) = stream.try_clone() {
                            let writer_stream = stream;

                            // Send `hello` message immediately.
                            // M4: recovery failure is fail-closed: halt + refuse the handshake
                            // (no hello is sent; the client receives `halted` and the socket closes).
                            let hello_state = match gate.hello_state_for_hello() {
                                Ok(v) => v,
                                Err(_) => {
                                    let reason = gate
                                        .halt_reason()
                                        .unwrap_or_else(|| "JOURNAL_RECOVERY_FAILED".to_string());
                                    let halted = Halted {
                                        msg_type: "halted".to_string(),
                                        seq: gate.next_seq(),
                                        ts_ms: clock.wall_now_ms(),
                                        reason,
                                    };
                                    let mut ws = writer_stream;
                                    if let Ok(line) = serde_json::to_string(&OutboundMessage::Halted(halted)) {
                                        let _ = ws.write_all(format!("{}\n", line).as_bytes());
                                        let _ = ws.flush();
                                    }
                                    halted_flushed.store(true, Ordering::Release);
                                    continue;
                                }
                            };

                            let hello = Hello {
                                msg_type: "hello".to_string(),
                                seq: gate.next_seq(),
                                ts_ms: clock.wall_now_ms(),
                                instance_id: config.instance_id.clone(),
                                version: config.version.clone(),
                                mode: config.mode.clone(),
                                address: config.address.clone(),
                                executor: config.executor.clone(),
                                state_flock_held: gate.is_state_flock_held(),
                                armed: config.armed && !gate.is_halted(),
                                local_nonce: gate.local_nonce(),
                                open_orders: hello_state.0,
                                ext: vec![EXT_UNACKED_OUTCOMES.to_string()],
                                unacked_outcomes: hello_state.1.into_iter().map(RawJson).collect(),
                            };

                            let _ = client_tx.send(OutboundMessage::Hello(hello));
                            last_activity_ns = clock.monotonic_now_ns();

                            // Spawn dedicated writer thread for this client
                            let running_writer = Arc::clone(&running);
                            let trace_for_writer = trace_logger.clone();
                            let clock_for_writer = clock.clone();
                            let halted_flushed_writer = Arc::clone(&halted_flushed);
                            thread::spawn(move || {
                                Self::client_writer_loop(
                                    writer_stream,
                                    client_rx,
                                    trace_for_writer,
                                    clock_for_writer,
                                    is_connected_writer,
                                    running_writer,
                                    halted_flushed_writer,
                                );
                            });

                            // Spawn dedicated reader thread for this client
                            let gate_for_reader = Arc::clone(&gate);
                            let running_reader = Arc::clone(&running);
                            let trace_for_reader = trace_logger.clone();
                            let clock_for_reader = clock.clone();
                            let client_tx_for_reader = client_tx.clone();
                            let config_for_reader = config.clone();
                            thread::spawn(move || {
                                Self::client_reader_loop(
                                    reader_stream,
                                    config_for_reader,
                                    client_tx_for_reader,
                                    gate_for_reader,
                                    trace_for_reader,
                                    clock_for_reader,
                                    is_connected_reader,
                                    running_reader,
                                );
                            });

                            active_client = Some((is_connected, client_tx));
                        }
                    }
                }
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    // Small sleep when idle in accept
                    thread::sleep(Duration::from_millis(5));
                }
                Err(_) => {
                    break;
                }
            }

            // Route any outbound messages to the active client
            while let Ok(msg) = outbound_rx.try_recv() {
                if let Some((ref is_conn, ref client_tx)) = active_client {
                    if is_conn.load(Ordering::Acquire) {
                        let _ = client_tx.send(msg);
                        last_activity_ns = clock.monotonic_now_ns();
                    }
                }
            }

            // Idle heartbeat: Rust sends lease_ack every 1s while idle (Rust -> Python heartbeat)
            if let Some((ref is_conn, ref client_tx)) = active_client {
                if is_conn.load(Ordering::Acquire) {
                    let now_ns = clock.monotonic_now_ns();
                    if now_ns.saturating_sub(last_activity_ns) >= 1_000_000_000 {
                        let idle_ack = gate.create_idle_lease_ack();
                        if client_tx.send(OutboundMessage::LeaseAck(idle_ack)).is_ok() {
                            last_activity_ns = now_ns;
                        }
                    }
                }
            }
        }

        // Clean up socket file on exit
        let _ = std::fs::remove_file(&config.socket_path);
    }

    #[allow(clippy::too_many_arguments)]
    fn client_writer_loop(
        mut stream: UnixStream,
        rx: Receiver<OutboundMessage>,
        trace_logger: Option<TraceLogger>,
        clock: DynClock,
        is_connected: Arc<AtomicBool>,
        running: Arc<AtomicBool>,
        halted_flushed: Arc<AtomicBool>,
    ) {
        while running.load(Ordering::Relaxed) && is_connected.load(Ordering::Relaxed) {
            match rx.recv_timeout(Duration::from_millis(10)) {
                Ok(msg) => {
                    let is_halted_msg = matches!(msg, OutboundMessage::Halted(_));
                    if let Ok(serialized) = serde_json::to_string(&msg) {
                        if let Some(ref logger) = trace_logger {
                            if let Ok(val) = serde_json::from_str::<serde_json::Value>(&serialized) {
                                logger.log_msg("tx", clock.wall_now_ms(), &val);
                            }
                        }
                        let line = format!("{}\n", serialized);
                        if stream.write_all(line.as_bytes()).is_err() {
                            is_connected.store(false, Ordering::Release);
                            break;
                        }
                        let _ = stream.flush();
                        if is_halted_msg {
                            halted_flushed.store(true, Ordering::Release);
                        }
                    }
                }
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                    continue;
                }
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    break;
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn client_reader_loop(
        stream: UnixStream,
        config: ServerConfig,
        client_tx: Sender<OutboundMessage>,
        gate: Arc<Gate>,
        trace_logger: Option<TraceLogger>,
        clock: DynClock,
        is_connected: Arc<AtomicBool>,
        running: Arc<AtomicBool>,
    ) {
        let mut reader = BufReader::new(stream);
        let mut line = String::new();

        while running.load(Ordering::Relaxed) && is_connected.load(Ordering::Relaxed) {
            line.clear();
            match reader.read_line(&mut line) {
                Ok(0) => {
                    // Client disconnected (EOF) -> Connection lost
                    is_connected.store(false, Ordering::Release);
                    gate.mark_connection_lost();
                    break;
                }
                Ok(_) => {
                    if let Some(ref logger) = trace_logger {
                        if let Ok(val) = serde_json::from_str::<serde_json::Value>(&line) {
                            logger.log_msg("rx", clock.wall_now_ms(), &val);
                        }
                    }
                    match parse_inbound_line(&line) {
                        Ok(Some(msg)) => match msg {
                            InboundMessage::GrantLease(grant) => {
                                let _ = gate.grant_lease(&grant);
                            }
                            InboundMessage::RevokeLease(rev) => {
                                gate.revoke_lease(&rev.lease_id, &rev.reason);
                                // M6+: Re-send hello after revoke/reconnect so bridge can grant lease again
                                // M4: recovery failure -> gate halted (send halted msg to client; never send hello)
                                let hello_state = match gate.hello_state_for_hello() {
                                    Ok(v) => v,
                                    Err(_) => {
                                        let reason = gate
                                            .halt_reason()
                                            .unwrap_or_else(|| "JOURNAL_RECOVERY_FAILED".to_string());
                                        let halted = Halted {
                                            msg_type: "halted".to_string(),
                                            seq: gate.next_seq(),
                                            ts_ms: clock.wall_now_ms(),
                                            reason,
                                        };
                                        let _ = client_tx.send(OutboundMessage::Halted(halted));
                                        continue;
                                    }
                                };
                                let hello = Hello {
                                    msg_type: "hello".to_string(),
                                    seq: gate.next_seq(),
                                    ts_ms: clock.wall_now_ms(),
                                    instance_id: config.instance_id.clone(),
                                    version: config.version.clone(),
                                    mode: config.mode.clone(),
                                    address: config.address.clone(),
                                    executor: config.executor.clone(),
                                    state_flock_held: gate.is_state_flock_held(),
                                    armed: config.armed && !gate.is_halted(),
                                    local_nonce: gate.local_nonce(),
                                    open_orders: hello_state.0,
                                    ext: vec![EXT_UNACKED_OUTCOMES.to_string()],
                                    unacked_outcomes: hello_state.1.into_iter().map(RawJson).collect(),
                                };
                                let _ = client_tx.send(OutboundMessage::Hello(hello));
                            }
                            InboundMessage::Heartbeat(hb) => {
                                gate.process_heartbeat(&hb);
                            }
                            InboundMessage::OutcomeAck(ack) => {
                                gate.process_outcome_ack(&ack);
                            }
                        },
                        Ok(None) => {}
                        Err(_) => {}
                    }
                }
                Err(ref e)
                    if e.kind() == std::io::ErrorKind::WouldBlock
                        || e.kind() == std::io::ErrorKind::TimedOut =>
                {
                    continue;
                }
                Err(_) => {
                    is_connected.store(false, Ordering::Release);
                    gate.mark_connection_lost();
                    break;
                }
            }
        }
    }

    /// Shared flag that turns true once a `halted` message has been written to the bridge UDS
    /// (P4d review item 3: lets a signal/watcher thread arm an exit backstop without owning the server).
    pub fn halted_flushed_flag(&self) -> Arc<AtomicBool> {
        Arc::clone(&self.halted_flushed)
    }

    /// Waits until any pending `halted` message is flushed to the bridge UDS, or up to `timeout`.
    pub fn wait_for_halted_flush(&self, timeout: Duration) -> bool {
        let start = Instant::now();
        while start.elapsed() < timeout {
            if self.halted_flushed.load(Ordering::Acquire) {
                return true;
            }
            thread::sleep(Duration::from_millis(5));
        }
        self.halted_flushed.load(Ordering::Acquire)
    }

    pub fn shutdown(mut self) {
        self.running.store(false, Ordering::SeqCst);
        if let Some(thread) = self.server_thread.take() {
            let _ = thread.join();
        }
        let _ = std::fs::remove_file(&self.config.socket_path);
    }
}

impl Drop for ControlPlaneServer {
    fn drop(&mut self) {
        self.running.store(false, Ordering::SeqCst);
        let _ = std::fs::remove_file(&self.config.socket_path);
    }
}
