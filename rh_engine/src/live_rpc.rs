use hdrhistogram::Histogram;
use rh_replay::rpc::{RpcClient, RpcError};
use serde_json::Value;
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::{Duration, Instant};
use url::Url;

#[derive(Debug, Clone)]
pub struct LiveRpcConfig {
    pub url: String,
    pub timeout: Duration,
    pub allow_remote_rpc: bool,
}

impl Default for LiveRpcConfig {
    fn default() -> Self {
        Self {
            url: "http://127.0.0.1:8547".to_string(),
            timeout: Duration::from_millis(800),
            allow_remote_rpc: false,
        }
    }
}

pub fn is_loopback_host(host_str: &str) -> bool {
    if host_str.eq_ignore_ascii_case("localhost") {
        return true;
    }
    if let Ok(ip) = host_str.parse::<std::net::IpAddr>() {
        return ip.is_loopback();
    }
    if let Ok(addrs) = (host_str, 0).to_socket_addrs() {
        let mut count = 0;
        for addr in addrs {
            count += 1;
            if !addr.ip().is_loopback() {
                return false;
            }
        }
        return count > 0;
    }
    false
}

#[derive(Debug, Clone)]
pub struct MethodMetric {
    pub calls: u64,
    pub errors: u64,
    pub latency_hist: Histogram<u64>, // in microseconds
}

impl Default for MethodMetric {
    fn default() -> Self {
        Self {
            calls: 0,
            errors: 0,
            latency_hist: Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
                .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap()),
        }
    }
}

#[derive(Debug, Default, Clone)]
pub struct LiveRpcMetrics {
    pub total_calls: u64,
    pub total_errors: u64,
    pub bytes_sent: u64,
    pub bytes_recv: u64,
    pub reconnects: u64,
    pub method_metrics: HashMap<String, MethodMetric>,
}

impl LiveRpcMetrics {
    pub fn merge(&mut self, other: &LiveRpcMetrics) {
        self.total_calls += other.total_calls;
        self.total_errors += other.total_errors;
        self.bytes_sent += other.bytes_sent;
        self.bytes_recv += other.bytes_recv;
        self.reconnects += other.reconnects;
        for (m, metric) in &other.method_metrics {
            let entry = self.method_metrics.entry(m.clone()).or_default();
            entry.calls += metric.calls;
            entry.errors += metric.errors;
            let _ = entry.latency_hist.add(&metric.latency_hist);
        }
    }
}

use std::sync::atomic::{AtomicU64, Ordering};

static TOTAL_SOCKETS_OPENED: AtomicU64 = AtomicU64::new(0);
/// Real instrument for the D1/D5 invariant "no RPC on the hot thread": incremented by `LiveRpc::call_raw`
/// whenever the calling thread is flagged as the hot-path thread (`rh_ctl::events::set_hot_path_thread(true)`).
static HOT_THREAD_RPC_CALLS: AtomicU64 = AtomicU64::new(0);

pub fn hot_thread_rpc_calls() -> u64 {
    HOT_THREAD_RPC_CALLS.load(Ordering::SeqCst)
}
static ACTIVE_SOCKETS: AtomicU64 = AtomicU64::new(0);

pub fn total_sockets_opened() -> u64 {
    TOTAL_SOCKETS_OPENED.load(Ordering::SeqCst)
}

pub fn active_sockets() -> u64 {
    ACTIVE_SOCKETS.load(Ordering::SeqCst)
}

struct TrackedTcpStream(BufReader<TcpStream>);

impl std::ops::Deref for TrackedTcpStream {
    type Target = BufReader<TcpStream>;
    fn deref(&self) -> &Self::Target {
        &self.0
    }
}

impl std::ops::DerefMut for TrackedTcpStream {
    fn deref_mut(&mut self) -> &mut Self::Target {
        &mut self.0
    }
}

impl Drop for TrackedTcpStream {
    fn drop(&mut self) {
        ACTIVE_SOCKETS.fetch_sub(1, Ordering::SeqCst);
    }
}

pub struct LiveRpc {
    config: LiveRpcConfig,
    stream: Option<TrackedTcpStream>,
    host: String,
    port: u16,
    path: String,
    id_counter: u64,
    pub metrics: LiveRpcMetrics,
    response_body_limit: Option<usize>,
}

impl std::fmt::Debug for LiveRpc {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("LiveRpc")
            .field("config", &self.config)
            .field("host", &self.host)
            .field("port", &self.port)
            .field("path", &self.path)
            .field("id_counter", &self.id_counter)
            .field("metrics", &self.metrics)
            .finish()
    }
}

impl LiveRpc {
    pub fn new(config: LiveRpcConfig) -> Result<Self, RpcError> {
        let parsed = Url::parse(&config.url)
            .map_err(|e| RpcError::RpcFailed(format!("Invalid RPC URL '{}': {}", config.url, e)))?;

        let host = parsed
            .host_str()
            .ok_or_else(|| RpcError::RpcFailed("RPC URL missing host".to_string()))?
            .to_string();

        if !config.allow_remote_rpc && !is_loopback_host(&host) {
            return Err(RpcError::RpcFailed(format!(
                "Refusing non-loopback RPC host '{}' without --allow-remote-rpc",
                host
            )));
        }

        let port = parsed.port_or_known_default().unwrap_or(8545);
        let path = if parsed.path().is_empty() {
            "/".to_string()
        } else {
            parsed.path().to_string()
        };

        Ok(Self {
            config,
            stream: None,
            host,
            port,
            path,
            id_counter: 0,
            metrics: LiveRpcMetrics::default(),
            response_body_limit: None,
        })
    }

    /// Caps HTTP response allocation for dedicated high-volume RPC workers. The default remains
    /// unlimited to preserve existing callers; block-final sets a fixed bound before use.
    pub fn set_response_body_limit(&mut self, limit: usize) { self.response_body_limit = Some(limit); }

    fn connect_stream(&self) -> Result<TrackedTcpStream, RpcError> {
        let addr = format!("{}:{}", self.host, self.port);
        let tcp = TcpStream::connect_timeout(
            &addr
                .to_socket_addrs()
                .map_err(|e| RpcError::Io(format!("DNS resolution failed for {}: {}", addr, e)))?
                .next()
                .ok_or_else(|| RpcError::Io(format!("No address found for {}", addr)))?,
            self.config.timeout,
        )
        .map_err(|e| RpcError::Io(format!("Connect failed to {}: {}", addr, e)))?;

        tcp.set_nodelay(true)
            .map_err(|e| RpcError::Io(e.to_string()))?;
        tcp.set_read_timeout(Some(self.config.timeout))
            .map_err(|e| RpcError::Io(e.to_string()))?;
        tcp.set_write_timeout(Some(self.config.timeout))
            .map_err(|e| RpcError::Io(e.to_string()))?;

        TOTAL_SOCKETS_OPENED.fetch_add(1, Ordering::SeqCst);
        ACTIVE_SOCKETS.fetch_add(1, Ordering::SeqCst);
        Ok(TrackedTcpStream(BufReader::with_capacity(32 * 1024, tcp)))
    }

    fn ensure_connected(&mut self) -> Result<(), RpcError> {
        if self.stream.is_none() {
            self.stream = Some(self.connect_stream()?);
        }
        Ok(())
    }

    fn read_http_response(reader: &mut BufReader<TcpStream>, body_limit: Option<usize>) -> Result<(u16, Vec<u8>, bool), RpcError> {
        // 1. Read status line
        let mut status_line = String::new();
        reader
            .read_line(&mut status_line)
            .map_err(|e| RpcError::Io(format!("Failed to read HTTP status line: {}", e)))?;
        if status_line.is_empty() {
            return Err(RpcError::Io("Connection closed by peer before response".to_string()));
        }

        let parts: Vec<&str> = status_line.split_whitespace().collect();
        if parts.len() < 2 {
            return Err(RpcError::MalformedResponse(format!(
                "Malformed HTTP status line: {}",
                status_line.trim()
            )));
        }
        let status_code: u16 = parts[1].parse().map_err(|_| {
            RpcError::MalformedResponse(format!("Invalid HTTP status code: {}", parts[1]))
        })?;

        // 2. Read headers
        let mut content_length: Option<usize> = None;
        let mut is_chunked = false;
        let mut should_close = false;

        loop {
            let mut line = String::new();
            reader
                .read_line(&mut line)
                .map_err(|e| RpcError::Io(format!("Failed to read HTTP header: {}", e)))?;
            let trimmed = line.trim();
            if trimmed.is_empty() {
                break;
            }

            if let Some((k, v)) = trimmed.split_once(':') {
                let key = k.trim().to_ascii_lowercase();
                let val = v.trim();
                if key == "content-length" {
                    if let Ok(len) = val.parse::<usize>() {
                        content_length = Some(len);
                    }
                } else if key == "transfer-encoding" && val.to_ascii_lowercase().contains("chunked") {
                    is_chunked = true;
                } else if key == "connection" && val.to_ascii_lowercase().contains("close") {
                    should_close = true;
                }
            }
        }

        // 3. Read body
        let mut body = Vec::new();
        if is_chunked {
            loop {
                let mut size_line = String::new();
                reader
                    .read_line(&mut size_line)
                    .map_err(|e| RpcError::Io(format!("Failed to read chunk size: {}", e)))?;
                let chunk_size_str = size_line.trim().split(';').next().unwrap_or("").trim();
                let chunk_size = usize::from_str_radix(chunk_size_str, 16).map_err(|_| {
                    RpcError::MalformedResponse(format!("Invalid chunk size: {}", chunk_size_str))
                })?;

                if body_limit.is_some_and(|limit| chunk_size > limit.saturating_sub(body.len())) {
                    return Err(RpcError::MalformedResponse("HTTP response body exceeds configured limit".into()));
                }

                if chunk_size == 0 {
                    // Consume trailing CRLF
                    let mut trailer = String::new();
                    let _ = reader.read_line(&mut trailer);
                    break;
                }

                let mut chunk_buf = vec![0u8; chunk_size];
                reader
                    .read_exact(&mut chunk_buf)
                    .map_err(|e| RpcError::Io(format!("Failed to read chunk data: {}", e)))?;
                body.extend_from_slice(&chunk_buf);

                // Consume trailing CRLF after chunk
                let mut crlf = [0u8; 2];
                let _ = reader.read_exact(&mut crlf);
            }
        } else if let Some(len) = content_length {
            if body_limit.is_some_and(|limit| len > limit) {
                return Err(RpcError::MalformedResponse("HTTP response body exceeds configured limit".into()));
            }
            body.resize(len, 0);
            reader
                .read_exact(&mut body)
                .map_err(|e| RpcError::Io(format!("Failed to read body: {}", e)))?;
        } else {
            // Read until EOF
            let mut limited = (&mut *reader).take(body_limit.map(|n| (n as u64).saturating_add(1)).unwrap_or(u64::MAX));
            limited.read_to_end(&mut body)
                .map_err(|e| RpcError::Io(format!("Failed to read body to EOF: {}", e)))?;
            if body_limit.is_some_and(|limit| body.len() > limit) {
                return Err(RpcError::MalformedResponse("HTTP response body exceeds configured limit".into()));
            }
            should_close = true;
        }

        Ok((status_code, body, should_close))
    }

    fn execute_http_roundtrip(&mut self, request_bytes: &[u8]) -> Result<(u16, Vec<u8>), RpcError> {
        let response_body_limit = self.response_body_limit;
        self.ensure_connected()?;

        let mut should_reconnect = false;
        let send_res = {
            let reader = self.stream.as_mut().unwrap();
            let tcp = reader.get_mut();
            tcp.write_all(request_bytes)
                .and_then(|_| tcp.flush())
        };

        if send_res.is_err() {
            should_reconnect = true;
        }

        if !should_reconnect {
            let reader = self.stream.as_mut().unwrap();
            match Self::read_http_response(reader, response_body_limit) {
                Ok((status, body, close)) => {
                    if close {
                        self.stream = None;
                    }
                    return Ok((status, body));
                }
                Err(_e) => {
                    // If error looks like connection was closed by peer, retry once
                    should_reconnect = true;
                }
            }
        }

        if should_reconnect {
            self.metrics.reconnects += 1;
            self.stream = None;
            self.stream = Some(self.connect_stream()?);

            let reader = self.stream.as_mut().unwrap();
            let tcp = reader.get_mut();
            tcp.write_all(request_bytes)
                .and_then(|_| tcp.flush())
                .map_err(|e| RpcError::Io(format!("Write failed after reconnect: {}", e)))?;

            let (status, body, close) = Self::read_http_response(reader, response_body_limit)?;
            if close {
                self.stream = None;
            }
            return Ok((status, body));
        }

        Err(RpcError::RpcFailed("HTTP roundtrip unexpected state".to_string()))
    }
}

impl RpcClient for LiveRpc {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        if rh_ctl::events::is_hot_path_thread() {
            HOT_THREAD_RPC_CALLS.fetch_add(1, Ordering::SeqCst);
        }
        let t0 = Instant::now();
        self.id_counter += 1;
        self.metrics.total_calls += 1;

        let entry = self
            .metrics
            .method_metrics
            .entry(method.to_string())
            .or_default();
        entry.calls += 1;

        let json_req = serde_json::json!({
            "jsonrpc": "2.0",
            "id": self.id_counter,
            "method": method,
            "params": params,
        });

        let body_str = serde_json::to_string(&json_req)
            .map_err(|e| RpcError::Json(e.to_string()))?;

        let request_str = format!(
            "POST {} HTTP/1.1\r\nHost: {}:{}\r\nContent-Type: application/json\r\nConnection: keep-alive\r\nContent-Length: {}\r\n\r\n{}",
            self.path,
            self.host,
            self.port,
            body_str.len(),
            body_str
        );

        let req_bytes = request_str.as_bytes();
        self.metrics.bytes_sent += req_bytes.len() as u64;

        let res = self.execute_http_roundtrip(req_bytes);
        let elapsed_us = t0.elapsed().as_micros() as u64;

        let (status, resp_bytes) = match res {
            Ok(pair) => pair,
            Err(e) => {
                self.metrics.total_errors += 1;
                if let Some(m) = self.metrics.method_metrics.get_mut(method) {
                    m.errors += 1;
                    let _ = m.latency_hist.record(elapsed_us.max(1));
                }
                return Err(e);
            }
        };

        self.metrics.bytes_recv += resp_bytes.len() as u64;
        if let Some(m) = self.metrics.method_metrics.get_mut(method) {
            let _ = m.latency_hist.record(elapsed_us.max(1));
        }

        let resp_val: Value = match serde_json::from_slice(&resp_bytes) {
            Ok(v) => v,
            Err(e) => {
                self.metrics.total_errors += 1;
                if let Some(m) = self.metrics.method_metrics.get_mut(method) {
                    m.errors += 1;
                }
                return Err(RpcError::MalformedResponse(format!(
                    "Failed to parse JSON-RPC response (HTTP {}): {}",
                    status, e
                )));
            }
        };

        // 1. JSON-RPC error
        if let Some(err_val) = resp_val.get("error") {
            if !err_val.is_null() {
                self.metrics.total_errors += 1;
                if let Some(m) = self.metrics.method_metrics.get_mut(method) {
                    m.errors += 1;
                }
                let err_str = if let Some(s) = err_val.as_str() {
                    s.to_string()
                } else {
                    err_val.to_string()
                };
                return Ok((None, Some(err_str)));
            }
        }

        // 2. JSON-RPC result
        if let Some(res_val) = resp_val.get("result") {
            if res_val.is_null() {
                return Ok((None, None));
            }
            if let Some(s) = res_val.as_str() {
                if s.is_empty() || s == "0x" {
                    return Ok((None, None));
                } else {
                    return Ok((Some(s.to_string()), None));
                }
            }
            return Ok((Some(res_val.to_string()), None));
        }

        // Neither error nor result
        self.metrics.total_errors += 1;
        if let Some(m) = self.metrics.method_metrics.get_mut(method) {
            m.errors += 1;
        }
        Err(RpcError::MalformedResponse(
            "JSON-RPC response missing both result and error".to_string(),
        ))
    }
}

#[cfg(test)]
mod bounded_response_tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    fn response_head(body: &str) -> (TcpStream, thread::JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let response = body.to_owned();
        let handle = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            stream.write_all(response.as_bytes()).unwrap();
            stream.flush().unwrap();
        });
        (TcpStream::connect(addr).unwrap(), handle)
    }

    #[test]
    fn declared_oversized_response_is_rejected_before_body_allocation() {
        let (stream, server) = response_head("HTTP/1.1 200 OK\r\nContent-Length: 104857600\r\n\r\n");
        let err = LiveRpc::read_http_response(&mut BufReader::new(stream), Some(1024)).unwrap_err();
        assert!(err.to_string().contains("exceeds configured limit"));
        server.join().unwrap();
    }

    #[test]
    fn oversized_chunk_is_rejected_before_chunk_allocation() {
        let (stream, server) = response_head("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1000000\r\n");
        let err = LiveRpc::read_http_response(&mut BufReader::new(stream), Some(1024)).unwrap_err();
        assert!(err.to_string().contains("exceeds configured limit"));
        server.join().unwrap();
    }
}
