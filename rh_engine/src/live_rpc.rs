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
    call_deadline: Option<Instant>,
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
    const MAX_HTTP_LINE_BYTES: usize = 8 * 1024;
    const MAX_HTTP_HEADER_BYTES: usize = 64 * 1024;

    fn read_line_bounded(
        reader: &mut BufReader<TcpStream>,
        deadline: Instant,
        cap: usize,
        what: &str,
    ) -> Result<Vec<u8>, RpcError> {
        let mut out = Vec::with_capacity(128);
        loop {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(RpcError::Io(format!(
                    "HTTP absolute deadline exceeded while reading {what}"
                )));
            }
            // Set the socket timeout only when BufReader has no cached bytes and the
            // following fill_buf can block on the socket. Updating SO_RCVTIMEO for
            // every byte was especially expensive on headers split across reads.
            if reader.buffer().is_empty() {
                reader
                    .get_mut()
                    .set_read_timeout(Some(remaining))
                    .map_err(|e| RpcError::Io(e.to_string()))?;
            }

            let buffer = reader
                .fill_buf()
                .map_err(|e| RpcError::Io(format!("HTTP {what}: {e}")))?;
            if buffer.is_empty() {
                return Err(RpcError::Io(format!("connection closed in {what}")));
            }

            let remaining_cap = cap.saturating_sub(out.len());
            let scan_len = buffer.len().min(remaining_cap.saturating_add(1));
            let scanned = &buffer[..scan_len];
            let take = scanned
                .iter()
                .position(|byte| *byte == b'\n')
                .map_or(scan_len, |newline| newline + 1);
            if take > remaining_cap {
                return Err(RpcError::MalformedResponse(format!(
                    "HTTP {what} exceeds {cap} byte limit"
                )));
            }
            let ended = scanned[take - 1] == b'\n';
            out.extend_from_slice(&scanned[..take]);
            reader.consume(take);
            if ended {
                return Ok(out);
            }
        }
    }

    fn read_exact_deadline(
        reader: &mut BufReader<TcpStream>,
        mut dst: &mut [u8],
        deadline: Instant,
        what: &str,
    ) -> Result<(), RpcError> {
        while !dst.is_empty() {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(RpcError::Io(format!(
                    "HTTP absolute deadline exceeded while reading {what}"
                )));
            }
            reader
                .get_mut()
                .set_read_timeout(Some(remaining))
                .map_err(|e| RpcError::Io(e.to_string()))?;
            let n = reader
                .read(dst)
                .map_err(|e| RpcError::Io(format!("HTTP {what}: {e}")))?;
            if n == 0 {
                return Err(RpcError::Io(format!(
                    "connection closed while reading {what}"
                )));
            }
            dst = &mut dst[n..];
        }
        Ok(())
    }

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
            call_deadline: None,
        })
    }

    /// Caps HTTP response allocation for dedicated high-volume RPC workers. The default remains
    /// unlimited to preserve existing callers; block-final sets a fixed bound before use.
    pub fn set_response_body_limit(&mut self, limit: usize) {
        self.response_body_limit = Some(limit);
    }

    fn connect_stream(&self, deadline: Instant) -> Result<TrackedTcpStream, RpcError> {
        let addr = format!("{}:{}", self.host, self.port);
        let remaining = if self.call_deadline.is_some() || self.response_body_limit.is_some() {
            deadline.saturating_duration_since(Instant::now())
        } else { self.config.timeout };
        if remaining.is_zero() {
            return Err(RpcError::Io(
                "HTTP absolute deadline exceeded before connect".into(),
            ));
        }
        let tcp = TcpStream::connect_timeout(
            &addr
                .to_socket_addrs()
                .map_err(|e| RpcError::Io(format!("DNS resolution failed for {}: {}", addr, e)))?
                .next()
                .ok_or_else(|| RpcError::Io(format!("No address found for {}", addr)))?,
            self.config.timeout.min(remaining),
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

    fn ensure_connected(&mut self, deadline: Instant) -> Result<(), RpcError> {
        if self.stream.is_none() {
            self.stream = Some(self.connect_stream(deadline)?);
        }
        Ok(())
    }

    fn read_http_response(
        reader: &mut BufReader<TcpStream>,
        body_limit: Option<usize>,
        deadline: Instant,
    ) -> Result<(u16, Vec<u8>, bool), RpcError> {
        // 1. Read status line
        let status_line = String::from_utf8_lossy(&Self::read_line_bounded(
            reader,
            deadline,
            Self::MAX_HTTP_LINE_BYTES,
            "status line",
        )?)
        .into_owned();
        if status_line.is_empty() {
            return Err(RpcError::Io(
                "Connection closed by peer before response".to_string(),
            ));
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

        let mut header_bytes = 0usize;
        loop {
            let line = String::from_utf8_lossy(&Self::read_line_bounded(
                reader,
                deadline,
                Self::MAX_HTTP_LINE_BYTES,
                "header line",
            )?)
            .into_owned();
            header_bytes = header_bytes.saturating_add(line.len());
            if header_bytes > Self::MAX_HTTP_HEADER_BYTES {
                return Err(RpcError::MalformedResponse(
                    "HTTP headers exceed configured byte limit".into(),
                ));
            }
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
                } else if key == "transfer-encoding" && val.to_ascii_lowercase().contains("chunked")
                {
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
                let size_line = String::from_utf8_lossy(&Self::read_line_bounded(
                    reader,
                    deadline,
                    Self::MAX_HTTP_LINE_BYTES,
                    "chunk size line",
                )?)
                .into_owned();
                let chunk_size_str = size_line.trim().split(';').next().unwrap_or("").trim();
                let chunk_size = usize::from_str_radix(chunk_size_str, 16).map_err(|_| {
                    RpcError::MalformedResponse(format!("Invalid chunk size: {}", chunk_size_str))
                })?;

                if body_limit.is_some_and(|limit| chunk_size > limit.saturating_sub(body.len())) {
                    return Err(RpcError::MalformedResponse(
                        "HTTP response body exceeds configured limit".into(),
                    ));
                }

                if chunk_size == 0 {
                    // Consume trailing CRLF
                    let mut trailer_bytes = 0usize;
                    loop {
                        let trailer = Self::read_line_bounded(
                            reader,
                            deadline,
                            Self::MAX_HTTP_LINE_BYTES,
                            "chunk trailer",
                        )?;
                        trailer_bytes = trailer_bytes.saturating_add(trailer.len());
                        if trailer_bytes > Self::MAX_HTTP_HEADER_BYTES {
                            return Err(RpcError::MalformedResponse(
                                "HTTP chunk trailers exceed configured byte limit".into(),
                            ));
                        }
                        if trailer == b"\r\n" || trailer == b"\n" {
                            break;
                        }
                    }
                    break;
                }

                let mut chunk_buf = vec![0u8; chunk_size];
                Self::read_exact_deadline(reader, &mut chunk_buf, deadline, "chunk body")?;
                body.extend_from_slice(&chunk_buf);

                // Consume trailing CRLF after chunk
                let mut crlf = [0u8; 2];
                Self::read_exact_deadline(reader, &mut crlf, deadline, "chunk separator")?;
            }
        } else if let Some(len) = content_length {
            if body_limit.is_some_and(|limit| len > limit) {
                return Err(RpcError::MalformedResponse(
                    "HTTP response body exceeds configured limit".into(),
                ));
            }
            body.resize(len, 0);
            Self::read_exact_deadline(reader, &mut body, deadline, "body")?;
        } else {
            // Read until EOF
            let max = body_limit
                .map(|n| n.saturating_add(1))
                .unwrap_or(usize::MAX);
            let mut buf = [0u8; 8192];
            while body.len() < max {
                let remaining = deadline.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    return Err(RpcError::Io(
                        "HTTP absolute deadline exceeded while reading body".into(),
                    ));
                }
                reader
                    .get_mut()
                    .set_read_timeout(Some(remaining))
                    .map_err(|e| RpcError::Io(e.to_string()))?;
                let cap = buf.len().min(max - body.len());
                match reader.read(&mut buf[..cap]) {
                    Ok(0) => break,
                    Ok(n) => body.extend_from_slice(&buf[..n]),
                    Err(e) => {
                        return Err(RpcError::Io(format!(
                            "Failed to read body before deadline: {e}"
                        )))
                    }
                }
            }
            if body_limit.is_some_and(|limit| body.len() > limit) {
                return Err(RpcError::MalformedResponse(
                    "HTTP response body exceeds configured limit".into(),
                ));
            }
            should_close = true;
        }

        Ok((status_code, body, should_close))
    }

    /// Existing legacy transport behavior; strict bounds are opted into only by block-final RPC.
    fn read_http_response_legacy(reader: &mut BufReader<TcpStream>) -> Result<(u16, Vec<u8>, bool), RpcError> {
        let mut status_line=String::new();reader.read_line(&mut status_line).map_err(|e|RpcError::Io(format!("Failed to read HTTP status line: {e}")))?;
        if status_line.is_empty(){return Err(RpcError::Io("Connection closed by peer before response".into()));}
        let parts:Vec<_>=status_line.split_whitespace().collect();if parts.len()<2{return Err(RpcError::MalformedResponse(format!("Malformed HTTP status line: {}",status_line.trim())));}
        let status:u16=parts[1].parse().map_err(|_|RpcError::MalformedResponse(format!("Invalid HTTP status code: {}",parts[1])))?;
        let(mut len,mut chunked,mut close)=(None,false,false);
        loop {let mut line=String::new();reader.read_line(&mut line).map_err(|e|RpcError::Io(format!("Failed to read HTTP header: {e}")))?;let t=line.trim();if t.is_empty(){break;}
            if let Some((k,v))=t.split_once(':'){let key=k.trim().to_ascii_lowercase();let val=v.trim();if key=="content-length"{if let Ok(n)=val.parse::<usize>(){len=Some(n);}}
                else if key=="transfer-encoding"&&val.to_ascii_lowercase().contains("chunked"){chunked=true;}else if key=="connection"&&val.to_ascii_lowercase().contains("close"){close=true;}}
        }
        let mut body=Vec::new();if chunked{loop{let mut line=String::new();reader.read_line(&mut line).map_err(|e|RpcError::Io(format!("Failed to read chunk size: {e}")))?;
            let text=line.trim().split(';').next().unwrap_or("").trim();let n=usize::from_str_radix(text,16).map_err(|_|RpcError::MalformedResponse(format!("Invalid chunk size: {text}")))?;
            if n==0{let mut trailer=String::new();let _=reader.read_line(&mut trailer);break;}let mut buf=vec![0;n];reader.read_exact(&mut buf).map_err(|e|RpcError::Io(format!("Failed to read chunk data: {e}")))?;body.extend_from_slice(&buf);let mut crlf=[0;2];let _=reader.read_exact(&mut crlf);}}
        else if let Some(n)=len{body.resize(n,0);reader.read_exact(&mut body).map_err(|e|RpcError::Io(format!("Failed to read body: {e}")))?;}
        else{reader.read_to_end(&mut body).map_err(|e|RpcError::Io(format!("Failed to read body to EOF: {e}")))?;close=true;}
        Ok((status,body,close))
    }

    fn execute_http_roundtrip(&mut self, request_bytes: &[u8]) -> Result<(u16, Vec<u8>), RpcError> {
        let strict_boundary=self.call_deadline.is_some() || self.response_body_limit.is_some();
        let mut deadline = self.call_deadline.map_or_else(|| Instant::now() + self.config.timeout, |d| d.min(Instant::now() + self.config.timeout));
        let response_body_limit = self.response_body_limit;
        self.ensure_connected(deadline)?;

        let mut should_reconnect = false;
        let send_res = {
            let reader = self.stream.as_mut().unwrap();
            let tcp = reader.get_mut();
            tcp.set_write_timeout(Some(
                if strict_boundary { deadline.saturating_duration_since(Instant::now()).min(self.config.timeout) } else { self.config.timeout },
            ))
            .map_err(|e| RpcError::Io(e.to_string()))?;
            tcp.write_all(request_bytes).and_then(|_| tcp.flush())
        };

        if send_res.is_err() {
            should_reconnect = true;
        }

        if !should_reconnect {
            let reader = self.stream.as_mut().unwrap();
            let read_result=if strict_boundary {Self::read_http_response(reader,response_body_limit,deadline)} else {Self::read_http_response_legacy(reader)};
            match read_result {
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
            if strict_boundary && Instant::now() >= deadline {
                return Err(RpcError::Io(
                    "HTTP absolute deadline exceeded before retry".into(),
                ));
            }
            // Legacy retries retain their independent timeout budget.
            if !strict_boundary { deadline = Instant::now() + self.config.timeout; }
            self.metrics.reconnects += 1;
            self.stream = None;
            self.stream = Some(self.connect_stream(deadline)?);

            let reader = self.stream.as_mut().unwrap();
            let tcp = reader.get_mut();
            tcp.set_write_timeout(Some(
                if strict_boundary { deadline.saturating_duration_since(Instant::now()).min(self.config.timeout) } else { self.config.timeout },
            ))
            .map_err(|e| RpcError::Io(e.to_string()))?;
            tcp.write_all(request_bytes)
                .and_then(|_| tcp.flush())
                .map_err(|e| RpcError::Io(format!("Write failed after reconnect: {}", e)))?;

            let (status, body, close) = if strict_boundary {Self::read_http_response(reader,response_body_limit,deadline)?} else {Self::read_http_response_legacy(reader)?};
            if close {
                self.stream = None;
            }
            return Ok((status, body));
        }

        Err(RpcError::RpcFailed(
            "HTTP roundtrip unexpected state".to_string(),
        ))
    }
}

impl RpcClient for LiveRpc {
    fn set_call_deadline(&mut self, deadline: Option<Instant>) { self.call_deadline = deadline; }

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

        let body_str =
            serde_json::to_string(&json_req).map_err(|e| RpcError::Json(e.to_string()))?;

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
        let (stream, server) =
            response_head("HTTP/1.1 200 OK\r\nContent-Length: 104857600\r\n\r\n");
        let err = LiveRpc::read_http_response(
            &mut BufReader::new(stream),
            Some(1024),
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap_err();
        assert!(err.to_string().contains("exceeds configured limit"));
        server.join().unwrap();
    }

    #[test]
    fn oversized_chunk_is_rejected_before_chunk_allocation() {
        let (stream, server) =
            response_head("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1000000\r\n");
        let err = LiveRpc::read_http_response(
            &mut BufReader::new(stream),
            Some(1024),
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap_err();
        assert!(err.to_string().contains("exceeds configured limit"));
        server.join().unwrap();
    }

    #[test]
    fn oversized_header_line_is_rejected_with_bounded_allocation() {
        let (stream, server) = response_head(&format!(
            "HTTP/1.1 200 OK\r\nX-Long: {}\r\n\r\n",
            "x".repeat(LiveRpc::MAX_HTTP_LINE_BYTES + 10)
        ));
        let err = LiveRpc::read_http_response(
            &mut BufReader::new(stream),
            Some(1024),
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap_err();
        assert!(err.to_string().contains("header line exceeds"));
        let _ = server.join();
    }

    #[test]
    fn unterminated_http_line_fails_closed_on_eof() {
        let (stream, server) = response_head("HTTP/1.1 200 OK");
        let err = LiveRpc::read_http_response(
            &mut BufReader::new(stream),
            Some(1024),
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap_err();
        assert!(
            err.to_string().contains("connection closed in status line"),
            "{err}"
        );
        server.join().unwrap();
    }

    #[test]
    fn incomplete_header_block_fails_closed_on_eof() {
        let (stream, server) = response_head("HTTP/1.1 200 OK\r\n");
        let err = LiveRpc::read_http_response(
            &mut BufReader::new(stream),
            Some(1024),
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap_err();
        assert!(
            err.to_string().contains("connection closed in header line"),
            "{err}"
        );
        server.join().unwrap();
    }

    #[test]
    fn slow_drip_status_line_obeys_absolute_deadline() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let server = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            for b in b"HTTP/1.1 200 OK\r\n" {
                if stream.write_all(&[*b]).is_err() {
                    break;
                }
                let _ = stream.flush();
                thread::sleep(Duration::from_millis(20));
            }
        });
        let stream = TcpStream::connect(addr).unwrap();
        let start = Instant::now();
        let err = LiveRpc::read_http_response(
            &mut BufReader::new(stream),
            Some(1024),
            start + Duration::from_millis(90),
        )
        .unwrap_err();
        assert!(err.to_string().contains("deadline") || err.to_string().contains("timed out") || err.to_string().contains("temporarily"), "{err}");
        assert!(start.elapsed() < Duration::from_millis(500));
        let _ = server.join();
    }
}
