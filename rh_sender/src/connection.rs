//! Low-level pre-warmed keep-alive TLS connection and framing.

use rustls::pki_types::ServerName;
use rustls::{ClientConfig, ClientConnection};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::Arc;
use std::time::{Duration, Instant};

/// Size of pre-allocated buffers for zero-allocation send path.
pub const PREALLOC_BUFFER_SIZE: usize = 16 * 1024;

/// Connection keep-alive idle interval threshold (15 seconds).
#[allow(dead_code)]
pub const KEEP_ALIVE_IDLE_SECS: u64 = 15;

#[cfg(not(any(test, feature = "test-mock")))]
pub const KEEP_ALIVE_IDLE_INTERVAL: Duration = Duration::from_secs(KEEP_ALIVE_IDLE_SECS);
#[cfg(any(test, feature = "test-mock"))]
pub const KEEP_ALIVE_IDLE_INTERVAL: Duration = Duration::from_millis(100);

/// Outcome of a keep-alive ping request.
#[derive(Debug, Clone)]
pub(crate) struct KeepAlivePingOutcome {
    pub(crate) rtt_us: u64,
    #[allow(dead_code)]
    pub(crate) status: u16,
    pub(crate) classification: crate::types::KeepAliveClassification,
}

/// Pre-warmed TLS keep-alive connection to sequencer.
pub(crate) struct PreWarmedConnection {
    stream: TcpStream,
    tls: ClientConnection,
    write_buf: Vec<u8>,
    read_buf: Vec<u8>,
    host: String,
    last_activity: Instant,
    #[allow(dead_code)]
    connection_idx: usize,
    healthy: bool,
    peer_addr: SocketAddr,
    local_addr: Option<SocketAddr>,
    handshake_time_ms: f64,
    pub(crate) epoch: u64,
    pub(crate) read_observation: crate::observation::ReadObservation,
}

impl PreWarmedConnection {
    /// Connects, completes TLS handshake, and prepares pre-allocated buffers.
    pub(crate) fn connect(
        addr: SocketAddr,
        host: &str,
        tls_config: Arc<ClientConfig>,
        connection_idx: usize,
    ) -> Result<Self, std::io::Error> {
        let stream = TcpStream::connect_timeout(&addr, Duration::from_secs(5))?;
        let peer_addr = stream.peer_addr().unwrap_or(addr);
        let local_addr = stream.local_addr().ok();
        stream.set_nodelay(true)?;
        stream.set_read_timeout(Some(Duration::from_secs(10)))?;
        stream.set_write_timeout(Some(Duration::from_secs(5)))?;

        let server_name = ServerName::try_from(host.to_string())
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidInput, e.to_string()))?;

        let tls = ClientConnection::new(tls_config, server_name)
            .map_err(|e| std::io::Error::other(e.to_string()))?;

        // Complete TLS handshake immediately during warmup
        let mut conn = Self {
            stream,
            tls,
            write_buf: Vec::with_capacity(PREALLOC_BUFFER_SIZE),
            read_buf: Vec::with_capacity(PREALLOC_BUFFER_SIZE),
            host: host.to_string(),
            last_activity: Instant::now(),
            connection_idx,
            healthy: true,
            peer_addr,
            local_addr,
            handshake_time_ms: 0.0,
            epoch: crate::observation::next_epoch(),
            read_observation: Default::default(),
        };

        let handshake_start = Instant::now();
        conn.complete_handshake()?;
        conn.handshake_time_ms = handshake_start.elapsed().as_secs_f64() * 1000.0;
        Ok(conn)
    }

    fn complete_handshake(&mut self) -> Result<(), std::io::Error> {
        while self.tls.is_handshaking() {
            while self.tls.wants_write() {
                self.tls.write_tls(&mut self.stream)?;
            }
            if self.tls.wants_read() {
                self.tls.read_tls(&mut self.stream)?;
                self.tls
                    .process_new_packets()
                    .map_err(|e| std::io::Error::other(e.to_string()))?;
            }
        }
        while self.tls.wants_write() {
            self.tls.write_tls(&mut self.stream)?;
        }
        self.stream.flush()?;
        Ok(())
    }

    #[allow(dead_code)]
    pub(crate) fn connection_idx(&self) -> usize {
        self.connection_idx
    }

    pub(crate) fn peer_addr(&self) -> SocketAddr {
        self.peer_addr
    }

    pub(crate) fn local_addr(&self) -> Option<SocketAddr> {
        self.local_addr
    }

    pub(crate) fn handshake_time_ms(&self) -> f64 {
        self.handshake_time_ms
    }

    pub(crate) fn last_activity(&self) -> Instant {
        self.last_activity
    }

    /// Returns true if the connection is currently healthy and open.
    pub(crate) fn is_healthy(&self) -> bool {
        self.healthy
    }

    /// Marks this connection as broken/unhealthy so that maintenance can reconnect.
    pub(crate) fn mark_broken(&mut self) {
        self.healthy = false;
    }

    /// Zero-allocation write of pre-formatted HTTP/1.1 request bytes.
    pub(crate) fn write_http_request(&mut self, request_bytes: &[u8]) -> Result<usize, std::io::Error> {
        if !self.healthy {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotConnected,
                "connection is marked unhealthy",
            ));
        }

        // 1. Push payload into TLS record layer
        let write_res = (|| {
            let mut writer = self.tls.writer();
            writer.write_all(request_bytes)?;
            while self.tls.wants_write() {
                self.tls.write_tls(&mut self.stream)?;
            }
            self.stream.flush()?;
            Ok(())
        })();

        if let Err(e) = write_res {
            self.healthy = false;
            return Err(e);
        }

        self.last_activity = Instant::now();
        Ok(request_bytes.len())
    }

    /// Reads an HTTP/1.1 response, parsing headers and Content-Length.
    pub(crate) fn read_http_response(&mut self) -> Result<(u16, String), std::io::Error> {
        self.read_http_response_inner(false)
    }

    pub(crate) fn read_http_response_observed(&mut self) -> Result<(u16, String), std::io::Error> {
        self.read_http_response_inner(true)
    }

    fn read_http_response_inner(&mut self, observe: bool) -> Result<(u16, String), std::io::Error> {
        self.read_observation = crate::observation::ReadObservation { buffered_at_start: !self.read_buf.is_empty(), ..Default::default() };
        let read_start = Instant::now();
        let timeout = Duration::from_secs(5);
        let mut temp_chunk = [0u8; 4096];

        // Read until we have complete HTTP headers and full body
        loop {
            // 1. Drain any available plaintext from TLS reader
            {
                let mut reader = self.tls.reader();
                while let Ok(n) = reader.read(&mut temp_chunk) {
                    if n == 0 {
                        break;
                    }
                    if observe && self.read_observation.first_plaintext_seen_ns == 0 && !self.read_observation.buffered_at_start {
                        self.read_observation.first_plaintext_seen_ns = crate::observation::mono_ns();
                    }
                    self.read_buf.extend_from_slice(&temp_chunk[..n]);
                }
            }

            // 2. Check if read_buf contains a complete HTTP response
            if let Some(pos) = find_header_end(&self.read_buf) {
                let header_part = match std::str::from_utf8(&self.read_buf[..pos]) {
                    Ok(s) => s,
                    Err(_) => {
                        self.healthy = false;
                        return Err(std::io::Error::new(
                            std::io::ErrorKind::InvalidData,
                            "invalid HTTP headers utf8",
                        ));
                    }
                };

                if observe && self.read_observation.headers_complete_seen_ns == 0 {
                    self.read_observation.headers_complete_seen_ns = crate::observation::mono_ns();
                    self.read_observation.supported_framing = observation_supports_framing(header_part);
                }
                let (status, content_len) = match parse_http_headers(header_part) {
                    Ok(res) => res,
                    Err(e) => {
                        self.healthy = false;
                        return Err(e);
                    }
                };
                let total_needed = pos + content_len;

                if self.read_buf.len() >= total_needed {
                    if observe && self.read_observation.supported_framing {
                        self.read_observation.response_complete_seen_ns = crate::observation::mono_ns();
                    }
                    let body_str = String::from_utf8_lossy(&self.read_buf[pos..total_needed]).to_string();
                    self.read_buf.drain(..total_needed);
                    self.last_activity = Instant::now();
                    return Ok((status, body_str));
                }
            }

            // 3. Need more data from socket
            match self.tls.read_tls(&mut self.stream) {
                Ok(0) => {
                    self.healthy = false;
                    return Err(std::io::Error::new(
                        std::io::ErrorKind::UnexpectedEof,
                        "connection closed by peer while reading HTTP response",
                    ));
                }
                Ok(_) => {
                    if let Err(e) = self.tls.process_new_packets() {
                        self.healthy = false;
                        return Err(std::io::Error::other(e.to_string()));
                    }
                }
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => {
                    if read_start.elapsed() >= timeout {
                        self.healthy = false;
                        return Err(std::io::Error::new(
                            std::io::ErrorKind::TimedOut,
                            "HTTP response read timed out after 5s",
                        ));
                    }
                    std::thread::sleep(Duration::from_micros(200));
                }
                Err(e) => {
                    self.healthy = false;
                    return Err(e);
                }
            }
        }
    }

    /// Sends a lightweight keep-alive request (eth_chainId) to prevent idle timeouts.
    ///
    /// Choice of request:
    /// On the real Robinhood sequencer (sequencer.mainnet.chain.robinhood.com), methods other
    /// than transaction broadcast (such as eth_chainId, net_version, eth_blockNumber) return
    /// HTTP 200 with JSON-RPC error -32601 ("the method ... does not exist/is not available").
    /// We keep `eth_chainId` because:
    /// - It is standard and neutral across EVM tooling, carrying no state-mutation risk.
    /// - It has minimal payload size: `{"jsonrpc":"2.0","id":0,"method":"eth_chainId","params":[]}`.
    /// - Alternative read methods yield the identical -32601 error with zero byte or compute savings.
    /// - If the sequencer gateway enables chainId querying in the future, the response seamlessly
    ///   validates against Ok("0x1237").
    pub(crate) fn send_keep_alive_ping(&mut self) -> Result<KeepAlivePingOutcome, std::io::Error> {
        self.write_buf.clear();
        let body = r#"{"jsonrpc":"2.0","id":0,"method":"eth_chainId","params":[]}"#;
        let req = format!(
            "POST / HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            self.host,
            body.len(),
            body
        );
        let ping_start = Instant::now();
        if let Err(e) = self.write_http_request(req.as_bytes()) {
            self.healthy = false;
            return Err(e);
        }
        let (status, resp_body) = match self.read_http_response() {
            Ok(res) => res,
            Err(e) => {
                self.healthy = false;
                return Err(e);
            }
        };
        let rtt_us = ping_start.elapsed().as_micros() as u64;
        let classification = crate::classify::classify_keep_alive_response(status, &resp_body);
        Ok(KeepAlivePingOutcome {
            rtt_us,
            status,
            classification,
        })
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

fn parse_http_headers(headers: &str) -> Result<(u16, usize), std::io::Error> {
    let mut lines = headers.split("\r\n");
    let status_line = lines
        .next()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidData, "missing status line"))?;

    let mut parts = status_line.split_whitespace();
    let _version = parts.next();
    let status_code_str = parts.next().ok_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::InvalidData, "missing status code")
    })?;
    let status_code = status_code_str
        .parse::<u16>()
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e.to_string()))?;

    let mut content_length = 0;
    for line in lines {
        if line.is_empty() {
            break;
        }
        let mut kv = line.splitn(2, ':');
        match (kv.next(), kv.next()) {
            (Some(k), Some(v)) if k.trim().eq_ignore_ascii_case("content-length") => {
                content_length = v
                    .trim()
                    .parse::<usize>()
                    .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e.to_string()))?;
            }
            _ => {}
        }
    }

    Ok((status_code, content_length))
}

// Conservative observation gate, deliberately NOT a replacement HTTP parser.
fn observation_supports_framing(headers: &str) -> bool {
    if headers.len() > 16 * 1024 { return false; }
    let mut lengths=0;
    let mut valid=true;
    for line in headers.split("\r\n").skip(1) {
        if let Some((k,v))=line.split_once(':') {
            if k.trim().eq_ignore_ascii_case("transfer-encoding") { return false; }
            if k.trim().eq_ignore_ascii_case("content-length") {
                lengths+=1;
                valid &= v.trim().parse::<usize>().is_ok();
            }
        }
    }
    lengths==1 && valid && headers.split_whitespace().nth(1).and_then(|s|s.parse::<u16>().ok()).is_some_and(|s|s>=200)
}

#[cfg(test)]
mod observation_tests {
    use super::*;
    #[test]
    fn unsupported_http_framing_is_unknown_without_changing_parser() {
        for h in ["HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", "HTTP/1.1 200 OK\r\n\r\n", "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 3\r\n\r\n", "HTTP/1.1 100 Continue\r\nContent-Length: 0\r\n\r\n"] {
            assert!(!observation_supports_framing(h));
            assert!(parse_http_headers(h).is_ok());
        }
        assert!(observation_supports_framing("HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n"));
    }
}
