//! Offline mock TLS server using rcgen and rustls for testing.

#![cfg(any(test, feature = "test-mock"))]

use rustls::pki_types::{CertificateDer, PrivateKeyDer};
use rustls::{ClientConfig, ServerConfig, ServerConnection};
use serde_json::Value;
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

/// Canned response generator or fixed string.
#[derive(Clone)]
pub enum MockServerResponse {
    EchoHash,
    FixedJson(String),
    HttpStatus(u16, String),
    HttpRedirect(String),
}

#[derive(Clone)]
struct MockServerShared {
    server_config: Arc<ServerConfig>,
    handshake_count: Arc<AtomicUsize>,
    request_count: Arc<AtomicUsize>,
    received_requests: Arc<Mutex<Vec<Vec<u8>>>>,
    tx_hash_map: Arc<Mutex<HashMap<String, String>>>,
    shutdown: Arc<AtomicBool>,
    response_mode: Arc<Mutex<MockServerResponse>>,
    response_delay_ms: Arc<AtomicU64>,
    disconnect_clients: Arc<AtomicBool>,
    close_idle_ms: Arc<AtomicU64>,
    response_delay_ms: Arc<AtomicU64>,
}

/// Offline mock TLS server.
pub struct MockTlsServer {
    addr: SocketAddr,
    client_config: Arc<ClientConfig>,
    handshake_count: Arc<AtomicUsize>,
    request_count: Arc<AtomicUsize>,
    received_requests: Arc<Mutex<Vec<Vec<u8>>>>,
    tx_hash_map: Arc<Mutex<HashMap<String, String>>>,
    shutdown: Arc<AtomicBool>,
    response_mode: Arc<Mutex<MockServerResponse>>,
    response_delay_ms: Arc<AtomicU64>,
    certificate_der: Vec<u8>,
    disconnect_clients: Arc<AtomicBool>,
    close_idle_ms: Arc<AtomicU64>,
    response_delay_ms: Arc<AtomicU64>,
    _server_thread: Option<JoinHandle<()>>,
}

impl MockTlsServer {
    /// Spawns a new mock TLS server on 127.0.0.1 with random port and specified SAN list.
    pub fn start_with_san(san: Vec<String>) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").expect("failed to bind mock listener");
        let addr = listener.local_addr().unwrap();

        // 1. Generate self-signed certificate with rcgen
        let params = rcgen::CertificateParams::new(san).unwrap();

        let key_pair = rcgen::KeyPair::generate().unwrap();
        let cert = params.self_signed(&key_pair).unwrap();
        let cert_der = CertificateDer::from(cert.der().to_vec());
        let certificate_der = cert_der.as_ref().to_vec();
        let key_der = PrivateKeyDer::Pkcs8(key_pair.serialize_der().into());

        // 2. Server config
        let server_config = Arc::new(
            ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
                .with_safe_default_protocol_versions()
                .unwrap()
                .with_no_client_auth()
                .with_single_cert(vec![cert_der.clone()], key_der)
                .unwrap(),
        );

        // 3. Client config with self-signed root
        let mut root_store = rustls::RootCertStore::empty();
        root_store.add(cert_der).unwrap();
        let client_config = Arc::new(
            ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
                .with_safe_default_protocol_versions()
                .unwrap()
                .with_root_certificates(root_store)
                .with_no_client_auth(),
        );

        let handshake_count = Arc::new(AtomicUsize::new(0));
        let request_count = Arc::new(AtomicUsize::new(0));
        let received_requests = Arc::new(Mutex::new(Vec::new()));
        let tx_hash_map = Arc::new(Mutex::new(HashMap::new()));
        let shutdown = Arc::new(AtomicBool::new(false));
        let response_mode = Arc::new(Mutex::new(MockServerResponse::EchoHash));
        let response_delay_ms = Arc::new(AtomicU64::new(0));
        let disconnect_clients = Arc::new(AtomicBool::new(false));
        let close_idle_ms = Arc::new(AtomicU64::new(0));
        let response_delay_ms = Arc::new(AtomicU64::new(0));

        let shared = MockServerShared {
            server_config,
            handshake_count: handshake_count.clone(),
            request_count: request_count.clone(),
            received_requests: received_requests.clone(),
            tx_hash_map: tx_hash_map.clone(),
            shutdown: shutdown.clone(),
            response_mode: response_mode.clone(),
            response_delay_ms: response_delay_ms.clone(),
            disconnect_clients: disconnect_clients.clone(),
            close_idle_ms: close_idle_ms.clone(),
            response_delay_ms: response_delay_ms.clone(),
        };

        let server_thread = {
            let shared = shared.clone();
            let shutdown = shutdown.clone();

            thread::Builder::new()
                .name("mock-tls-server".to_string())
                .spawn(move || {
                    listener
                        .set_nonblocking(true)
                        .expect("failed to set nonblocking");

                    while !shutdown.load(Ordering::Relaxed) {
                        match listener.accept() {
                            Ok((stream, _)) => {
                                let shared_clone = shared.clone();
                                thread::spawn(move || {
                                    handle_client(stream, shared_clone);
                                });
                            }
                            Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                                thread::sleep(Duration::from_millis(5));
                            }
                            Err(_) => break,
                        }
                    }
                })
                .expect("failed to spawn mock server thread")
        };

        Self {
            addr,
            client_config,
            handshake_count,
            request_count,
            received_requests,
            tx_hash_map,
            shutdown,
            response_mode,
            response_delay_ms,
            certificate_der,
            disconnect_clients,
            close_idle_ms,
            response_delay_ms,
            _server_thread: Some(server_thread),
        }
    }

    /// Spawns a new mock TLS server with standard test SANs.
    pub fn start() -> Self {
        Self::start_with_san(vec![
            "127.0.0.1".to_string(),
            "localhost".to_string(),
            "sequencer.mainnet.chain.robinhood.com".to_string(),
        ])
    }

    /// Spawns a new mock TLS server with a cert for an untrusted/different host to test TLS rejection.
    pub fn start_wrong_cert() -> Self {
        Self::start_with_san(vec!["untrusted-wrong-host.invalid".to_string()])
    }

    pub fn addr(&self) -> SocketAddr {
        self.addr
    }

    pub fn client_config(&self) -> Arc<ClientConfig> {
        self.client_config.clone()
    }

    pub fn certificate_der_for_test(&self) -> Vec<u8> {
        self.certificate_der.clone()
    }

    pub fn handshake_count(&self) -> usize {
        self.handshake_count.load(Ordering::SeqCst)
    }

    pub fn request_count(&self) -> usize {
        self.request_count.load(Ordering::SeqCst)
    }

    pub fn received_requests(&self) -> Vec<Vec<u8>> {
        self.received_requests.lock().unwrap().clone()
    }

    pub fn set_response_mode(&self, mode: MockServerResponse) {
        *self.response_mode.lock().unwrap() = mode;
    }

    pub fn set_response_delay_for_test(&self, delay: Duration) {
        self.response_delay_ms
            .store(delay.as_millis() as u64, Ordering::SeqCst);
    }

    pub fn set_disconnect_clients(&self, disconnect: bool) {
        self.disconnect_clients.store(disconnect, Ordering::SeqCst);
    }

    pub fn set_close_on_idle(&self, timeout: Duration) {
        self.close_idle_ms
            .store(timeout.as_millis() as u64, Ordering::SeqCst);
    }

    /// Delay mock HTTP responses to expose the write-return / response boundary.
    pub fn set_response_delay(&self, delay: Duration) {
        self.response_delay_ms
            .store(delay.as_millis() as u64, Ordering::SeqCst);
    }

    pub fn register_tx(&self, raw_bytes: &[u8], tx_hash: &str) {
        let key = hex::encode(raw_bytes);
        self.tx_hash_map
            .lock()
            .unwrap()
            .insert(key, tx_hash.to_string());
    }

    pub fn register_wildcard_tx_hash(&self, tx_hash: &str) {
        self.tx_hash_map
            .lock()
            .unwrap()
            .insert("*".to_string(), tx_hash.to_string());
    }
}

impl Drop for MockTlsServer {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::SeqCst);
    }
}

fn handle_client(mut stream: TcpStream, shared: MockServerShared) {
    let _ = stream.set_nodelay(true);
    let _ = stream.set_read_timeout(Some(Duration::from_millis(20)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));

    let mut tls = match ServerConnection::new(shared.server_config) {
        Ok(t) => t,
        Err(_) => return,
    };

    // Complete TLS handshake
    while tls.is_handshaking() {
        while tls.wants_write() {
            match tls.write_tls(&mut stream) {
                Ok(_) => {}
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(1));
                }
                Err(_) => return,
            }
        }
        let _ = stream.flush();

        if tls.wants_read() {
            match tls.read_tls(&mut stream) {
                Ok(0) => return,
                Ok(_) => {
                    if tls.process_new_packets().is_err() {
                        return;
                    }
                }
                Err(ref e)
                    if e.kind() == std::io::ErrorKind::WouldBlock
                        || e.kind() == std::io::ErrorKind::TimedOut =>
                {
                    thread::sleep(Duration::from_millis(1));
                }
                Err(_) => return,
            }
        }
    }
    let _ = stream.flush();
    shared.handshake_count.fetch_add(1, Ordering::SeqCst);

    // Keep-alive HTTP request loop on this connection
    let mut buf = Vec::with_capacity(16 * 1024);
    let mut chunk = [0u8; 4096];
    let mut last_activity = std::time::Instant::now();

    while !shared.shutdown.load(Ordering::Relaxed) {
        if shared.disconnect_clients.load(Ordering::Relaxed) {
            break;
        }
        let idle_limit_ms = shared.close_idle_ms.load(Ordering::Relaxed);
        if idle_limit_ms > 0 && last_activity.elapsed().as_millis() as u64 >= idle_limit_ms {
            break;
        }

        // Read decrypted application data
        {
            let mut reader = tls.reader();
            while let Ok(n) = reader.read(&mut chunk) {
                if n == 0 {
                    break;
                }
                buf.extend_from_slice(&chunk[..n]);
            }
        }

        // Check for complete HTTP request
        if let Some(pos) = find_header_end(&buf) {
            let header_str = match std::str::from_utf8(&buf[..pos]) {
                Ok(s) => s,
                Err(_) => break,
            };

            let content_len = parse_content_length(header_str);
            let total_len = pos + content_len;

            if buf.len() >= total_len {
                let req_bytes = buf[..total_len].to_vec();
                buf.drain(..total_len);

                shared
                    .received_requests
                    .lock()
                    .unwrap()
                    .push(req_bytes.clone());
                shared.request_count.fetch_add(1, Ordering::SeqCst);

                // Prepare HTTP response
                let (status, resp_body, location) = {
                    let mode = shared.response_mode.lock().unwrap().clone();
                    match mode {
                        MockServerResponse::HttpStatus(status, body) => (status, body, None),
                        MockServerResponse::FixedJson(body) => (200, body, None),
                        MockServerResponse::HttpRedirect(location) => {
                            (302, "redirect".to_string(), Some(location))
                        }
                        MockServerResponse::EchoHash => {
                            let body_bytes = &req_bytes[pos..total_len];
                            let body_json: Value =
                                serde_json::from_slice(body_bytes).unwrap_or(Value::Null);
                            let req_id_str = body_json
                                .get("id")
                                .map(|v| v.to_string())
                                .unwrap_or_else(|| "1".to_string());
                            let method = body_json
                                .get("method")
                                .and_then(|m| m.as_str())
                                .unwrap_or("");

                            let is_broadcast_method = method
                                == concat!("eth_send", "RawTransaction")
                                || method == concat!("eth_send", "RawTransactionConditional");

                            if is_broadcast_method {
                                // Extract tx hash from raw tx in params if possible
                                let tx_hash = body_json
                                    .get("params")
                                    .and_then(|p| p.as_array())
                                    .and_then(|a| a.first())
                                    .and_then(|s| s.as_str())
                                    .map(|s| {
                                        let clean = s.trim_start_matches("0x");
                                        let map = shared.tx_hash_map.lock().unwrap();
                                        if let Some(h) = map.get("*").or_else(|| map.get(clean)).or_else(|| map.get(s)) {
                                            h.clone()
                                        } else {
                                            use tiny_keccak::{Hasher, Keccak};
                                            let raw_bytes = hex::decode(clean).unwrap_or_default();
                                            let mut hasher = Keccak::v256();
                                            let mut hash_bytes = [0u8; 32];
                                            hasher.update(&raw_bytes);
                                            hasher.finalize(&mut hash_bytes);
                                            format!("0x{}", hex::encode(hash_bytes))
                                        }
                                    })
                                    .unwrap_or_else(|| "0x0000000000000000000000000000000000000000000000000000000000000000".to_string());

                                (
                                    200,
                                    format!(
                                        r#"{{"jsonrpc":"2.0","id":{},"result":"{}"}}"#,
                                        req_id_str, tx_hash
                                    ),
                                    None,
                                )
                            } else {
                                let err_msg = format!(
                                    "the method {} does not exist/is not available",
                                    method
                                );
                                (
                                    200,
                                    format!(
                                        r#"{{"jsonrpc":"2.0","id":{},"error":{{"code":-32601,"message":"{}"}}}}"#,
                                        req_id_str, err_msg
                                    ),
                                    None,
                                )
                            }
                        }
                    }
                };
                let delay_ms = shared.response_delay_ms.load(Ordering::SeqCst);
                if delay_ms > 0 {
                    thread::sleep(Duration::from_millis(delay_ms));
                }

                let location_header = location
                    .map(|location| format!("Location: {}\r\n", location))
                    .unwrap_or_default();
                let resp_str = format!(
                    "HTTP/1.1 {} OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n{}Connection: keep-alive\r\n\r\n{}",
                    status,
                    resp_body.len(),
                    location_header,
                    resp_body
                );

                let delay_ms = shared.response_delay_ms.load(Ordering::Relaxed);
                if delay_ms > 0 {
                    thread::sleep(Duration::from_millis(delay_ms));
                }

                {
                    let mut writer = tls.writer();
                    if writer.write_all(resp_str.as_bytes()).is_err() {
                        break;
                    }
                }

                while tls.wants_write() {
                    if tls.write_tls(&mut stream).is_err() {
                        return;
                    }
                }
                let _ = stream.flush();
                last_activity = std::time::Instant::now();
                continue;
            }
        }

        // Wait for more data
        match tls.read_tls(&mut stream) {
            Ok(0) => break,
            Ok(_n) => {
                if tls.process_new_packets().is_err() {
                    break;
                }
            }
            Err(ref e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut =>
            {
                thread::sleep(Duration::from_millis(1));
            }
            Err(_) => break,
        }
    }
}

fn find_header_end(buf: &[u8]) -> Option<usize> {
    for i in 0..buf.len().saturating_sub(3) {
        if &buf[i..i + 4] == b"\r\n\r\n" {
            return Some(i + 4);
        }
    }
    None
}

fn parse_content_length(headers: &str) -> usize {
    for line in headers.split("\r\n") {
        let mut kv = line.splitn(2, ':');
        match (kv.next(), kv.next()) {
            (Some(k), Some(v)) if k.trim().eq_ignore_ascii_case("content-length") => {
                if let Ok(n) = v.trim().parse::<usize>() {
                    return n;
                }
            }
            _ => {}
        }
    }
    0
}
