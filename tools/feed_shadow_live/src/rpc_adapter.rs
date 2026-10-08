//! Explicit, read-only parent-prefetch RPC adapter. Network use is opt-in at the
//! call site; tests use only the in-memory FakeRpc implementation below.
use feed_parent_prefetch::{plan_for_requests, response_from_rpc, RpcPlan, RpcResponse};
use feed_state_mirror::{BlockAnchor, PrefetchRequest};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};

pub const RPC_TIMEOUT: Duration = Duration::from_secs(2);
pub const RPC_TOTAL_DEADLINE: Duration = Duration::from_secs(30);
pub const RPC_MAX_CALLS: usize = 256;
pub const RPC_MAX_RESPONSE_BYTES: usize = 8 * 1024 * 1024;
pub const RPC_MAX_BATCH_BYTES: usize = 32 * 1024 * 1024;

pub trait ReadOnlyRpcTransport {
    fn call(&mut self, method: &str, params: &[Value], deadline: Instant) -> Result<Value, String>;
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct RpcCallTiming {
    pub call_id: String,
    pub method: String,
    pub start_offset_ns: u128,
    pub end_offset_ns: u128,
    pub elapsed_ns: u128,
    pub response_bytes: usize,
}
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct RpcExecution {
    pub anchor: BlockAnchor,
    pub responses: Vec<RpcResponse>,
    pub call_timing: Vec<RpcCallTiming>,
    pub elapsed_ns: u128,
    pub total_response_bytes: usize,
    pub complete_mirror: bool,
}

/// Execute exactly a producer-generated allowlisted plan. The request plan is
/// recomputed before the first call; the caller must perform runtime P4/disk/
/// health checks around this bounded operation before accepting its result.
pub fn execute_plan<T: ReadOnlyRpcTransport>(
    anchor: BlockAnchor,
    requests: &[PrefetchRequest],
    plan: &RpcPlan,
    transport: &mut T,
    guard: &mut impl FnMut() -> Result<(), String>,
) -> Result<RpcExecution, String> {
    execute_plan_until(
        anchor,
        requests,
        plan,
        transport,
        Instant::now() + RPC_TOTAL_DEADLINE,
        guard,
    )
}

/// Execute a plan under a caller-owned absolute deadline as well as the
/// adapter's standard plan budget. Multi-phase jobs can therefore share one
/// deadline instead of resetting their budget after each read stage.
pub fn execute_plan_until<T: ReadOnlyRpcTransport>(
    anchor: BlockAnchor,
    requests: &[PrefetchRequest],
    plan: &RpcPlan,
    transport: &mut T,
    absolute_deadline: Instant,
    guard: &mut impl FnMut() -> Result<(), String>,
) -> Result<RpcExecution, String> {
    if plan_for_requests(anchor, requests).map_err(|e| e.to_string())? != *plan {
        return Err("RPC plan differs from canonical parent-anchor request plan".into());
    }
    if plan.calls.is_empty() || plan.calls.len() > RPC_MAX_CALLS {
        return Err(format!("RPC plan call count outside 1..={RPC_MAX_CALLS}"));
    }
    if plan.calls.iter().any(|call| {
        !crate::rpc_method_allowed(&call.method)
            || call.method.starts_with("debug_")
            || call.method == "eth_call"
    }) {
        return Err("RPC plan contains a method outside the strict read-only allowlist".into());
    }
    let run_start = Instant::now();
    let deadline = (run_start + RPC_TOTAL_DEADLINE).min(absolute_deadline);
    let mut responses = Vec::with_capacity(plan.calls.len());
    let mut timings = Vec::with_capacity(plan.calls.len());
    let mut total_bytes = 0usize;
    for call in &plan.calls {
        guard().map_err(|e| format!("RPC preflight guard refused {}: {e}", call.call_id))?;
        if Instant::now() >= deadline {
            return Err("RPC plan exceeded 30 second absolute deadline".into());
        }
        let call_start = Instant::now();
        let call_deadline = (call_start + RPC_TIMEOUT).min(deadline);
        let response = transport.call(&call.method, &call.params, call_deadline);
        let call_end = Instant::now();
        guard().map_err(|e| format!("RPC postflight guard refused {}: {e}", call.call_id))?;
        if call_end > call_deadline {
            return Err(format!(
                "RPC call {} exceeded per-request/plan absolute deadline",
                call.call_id
            ));
        }
        let value = response?;
        let bytes = serde_json::to_vec(&value).map_err(|e| e.to_string())?.len();
        if bytes > RPC_MAX_RESPONSE_BYTES {
            return Err(format!(
                "RPC response {} exceeds per-response cap",
                call.call_id
            ));
        }
        total_bytes = total_bytes.saturating_add(bytes);
        if total_bytes > RPC_MAX_BATCH_BYTES {
            return Err("RPC batch exceeds 32 MiB response cap".into());
        }
        responses.push(response_from_rpc(call, anchor, Some(value), None));
        timings.push(RpcCallTiming {
            call_id: call.call_id.clone(),
            method: call.method.clone(),
            start_offset_ns: call_start.duration_since(run_start).as_nanos(),
            end_offset_ns: call_end.duration_since(run_start).as_nanos(),
            elapsed_ns: call_end.duration_since(call_start).as_nanos(),
            response_bytes: bytes,
        });
    }
    Ok(RpcExecution {
        anchor,
        responses,
        call_timing: timings,
        elapsed_ns: run_start.elapsed().as_nanos(),
        total_response_bytes: total_bytes,
        complete_mirror: false,
    })
}

/// Fixed unauthenticated loopback HTTP client. It cannot accept an arbitrary
/// URL, host, port, credentials, or HTTP method from a plan.
pub struct Loopback8547Rpc {
    next_id: u64,
}
impl Default for Loopback8547Rpc {
    fn default() -> Self {
        Self { next_id: 1 }
    }
}
impl ReadOnlyRpcTransport for Loopback8547Rpc {
    fn call(&mut self, method: &str, params: &[Value], deadline: Instant) -> Result<Value, String> {
        if !(crate::rpc_method_allowed(method) || method == "debug_traceBlockByHash")
            || (method.starts_with("debug_") && method != "debug_traceBlockByHash")
            || method == "eth_call"
        {
            return Err(format!("RPC method denied: {method}"));
        }
        let body = serde_json::to_vec(&json!({
            "jsonrpc":"2.0", "id":self.next_id, "method":method, "params":params
        }))
        .map_err(|e| e.to_string())?;
        self.next_id = self.next_id.saturating_add(1);
        let addr: SocketAddr = "127.0.0.1:8547".parse().unwrap();
        let remaining = deadline
            .saturating_duration_since(Instant::now())
            .min(RPC_TIMEOUT);
        if remaining.is_zero() {
            return Err("RPC absolute deadline expired before connect".into());
        }
        let mut stream = TcpStream::connect_timeout(&addr, remaining)
            .map_err(|e| format!("loopback RPC connect failed: {e}"))?;
        stream
            .set_read_timeout(Some(remaining))
            .map_err(|e| e.to_string())?;
        stream
            .set_write_timeout(Some(remaining))
            .map_err(|e| e.to_string())?;
        write!(
            stream,
            "POST / HTTP/1.1\r\nHost: 127.0.0.1:8547\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n",
            body.len()
        )
        .and_then(|_| stream.write_all(&body))
        .map_err(|e| format!("loopback RPC write failed: {e}"))?;
        let mut raw = Vec::new();
        let mut reader = stream;
        let mut buffer = [0u8; 16 * 1024];
        loop {
            let remaining = deadline
                .saturating_duration_since(Instant::now())
                .min(RPC_TIMEOUT);
            if remaining.is_zero() {
                return Err("RPC absolute read deadline expired".into());
            }
            reader
                .set_read_timeout(Some(remaining))
                .map_err(|e| e.to_string())?;
            match reader.read(&mut buffer) {
                Ok(0) => break,
                Ok(n) => {
                    raw.extend_from_slice(&buffer[..n]);
                    if raw.len() > RPC_MAX_RESPONSE_BYTES {
                        return Err("loopback RPC response exceeds 8 MiB".into());
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(format!("loopback RPC read failed: {e}")),
            }
        }
        let response = parse_http_json_rpc_response(&raw, self.next_id - 1)?;
        if let Some(error) = response.get("error").filter(|e| !e.is_null()) {
            return Err(format!("loopback RPC method error: {error}"));
        }
        response
            .get("result")
            .cloned()
            .ok_or_else(|| "loopback RPC response missing result".into())
    }
}

fn parse_http_json_rpc_response(raw: &[u8], id: u64) -> Result<Value, String> {
    if raw.len() > RPC_MAX_RESPONSE_BYTES {
        return Err("loopback RPC response exceeds 8 MiB".into());
    }
    let split = raw
        .windows(4)
        .position(|window| window == b"\r\n\r\n")
        .ok_or("loopback HTTP response lacks header separator")?;
    let header = std::str::from_utf8(&raw[..split]).map_err(|e| e.to_string())?;
    if !header
        .lines()
        .next()
        .is_some_and(|line| line.starts_with("HTTP/1.1 200 ") || line.starts_with("HTTP/1.0 200 "))
    {
        return Err("loopback RPC HTTP status is not 200".into());
    }
    if header
        .to_ascii_lowercase()
        .contains("transfer-encoding: chunked")
    {
        return Err("chunked HTTP response is unsupported".into());
    }
    let content_lengths = header
        .lines()
        .filter_map(|line| {
            let (name, value) = line.split_once(':')?;
            name.eq_ignore_ascii_case("content-length")
                .then(|| value.trim().parse::<usize>().ok())
                .flatten()
        })
        .collect::<Vec<_>>();
    if content_lengths.len() != 1 {
        return Err("loopback HTTP requires exactly one valid Content-Length".into());
    }
    let content_length = content_lengths[0];
    if content_length > RPC_MAX_RESPONSE_BYTES {
        return Err("loopback HTTP Content-Length exceeds 8 MiB".into());
    }
    let body = &raw[split + 4..];
    if content_length != body.len() {
        return Err("loopback HTTP Content-Length mismatch".into());
    }
    validate_json_rpc_response(body, id)
}

fn validate_json_rpc_response(body: &[u8], id: u64) -> Result<Value, String> {
    let response: Value =
        serde_json::from_slice(body).map_err(|e| format!("loopback RPC JSON invalid: {e}"))?;
    if response.get("jsonrpc").and_then(Value::as_str) != Some("2.0") {
        return Err("loopback RPC jsonrpc version mismatch".into());
    }
    if response.get("id").and_then(Value::as_u64) != Some(id) {
        return Err("loopback RPC response id mismatch".into());
    }
    let has_result = response.get("result").is_some();
    let has_error = response.get("error").is_some_and(|e| !e.is_null());
    if has_result == has_error {
        return Err("loopback RPC response must contain exactly one of result or error".into());
    }
    Ok(response)
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::{Address, B256};
    use feed_state_mirror::MissingField;

    struct FakeRpc {
        calls: Vec<String>,
    }
    impl ReadOnlyRpcTransport for FakeRpc {
        fn call(
            &mut self,
            method: &str,
            params: &[Value],
            _deadline: Instant,
        ) -> Result<Value, String> {
            self.calls.push(method.to_string());
            if method == "eth_getBlockByNumber" {
                let number = params[0].as_str().unwrap();
                let n = u64::from_str_radix(number.trim_start_matches("0x"), 16).unwrap();
                let h = if n == 100 { 0xaa } else { n as u8 };
                return Ok(
                    json!({"number":format!("0x{n:x}"),"hash":format!("0x{:0>64x}",h),"parentHash":format!("0x{:0>64x}",h.wrapping_sub(1))}),
                );
            }
            if method == "eth_getProof" {
                return Ok(
                    json!({"address":params[0],"balance":"0x1","nonce":"0x1","codeHash":format!("{:#x}",alloy_primitives::KECCAK256_EMPTY),"accountProof":["0xc0"]}),
                );
            }
            Err(format!("unexpected method {method}"))
        }
    }
    #[test]
    fn fake_transport_executes_only_exact_allowlisted_parent_plan() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 3,
        };
        let requests = vec![PrefetchRequest {
            anchor_number: 100,
            anchor_hash: anchor.hash,
            epoch: 3,
            address: Address::repeat_byte(1),
            field: MissingField::Account,
        }];
        let plan = plan_for_requests(anchor, &requests).unwrap();
        let mut fake = FakeRpc { calls: Vec::new() };
        let exec = execute_plan(anchor, &requests, &plan, &mut fake, &mut || Ok(())).unwrap();
        assert_eq!(
            fake.calls,
            vec![
                "eth_getBlockByNumber",
                "eth_getProof",
                "eth_getBlockByNumber"
            ]
        );
        assert_eq!(exec.responses.len(), 3);
        assert!(!exec.complete_mirror);
        assert!(exec
            .call_timing
            .iter()
            .all(|t| t.end_offset_ns >= t.start_offset_ns));
    }
    #[test]
    fn mutating_or_unpinned_plans_are_rejected_before_transport() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 3,
        };
        let requests = vec![];
        let mut plan = plan_for_requests(anchor, &requests).unwrap();
        plan.calls[0].method = "eth_sendRawTransaction".into();
        let mut fake = FakeRpc { calls: Vec::new() };
        assert!(execute_plan(anchor, &requests, &plan, &mut fake, &mut || Ok(())).is_err());
        assert!(fake.calls.is_empty());
    }

    #[test]
    fn postflight_guard_aborts_before_next_rpc() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 3,
        };
        let plan = plan_for_requests(anchor, &[]).unwrap();
        let mut fake = FakeRpc { calls: Vec::new() };
        let mut count = 0;
        let result = execute_plan(anchor, &[], &plan, &mut fake, &mut || {
            count += 1;
            if count == 2 {
                Err("head unhealthy".into())
            } else {
                Ok(())
            }
        });
        assert!(result.is_err());
        assert_eq!(fake.calls.len(), 1);
    }

    struct FailingRpc {
        seen_deadline: Option<Instant>,
    }
    impl ReadOnlyRpcTransport for FailingRpc {
        fn call(
            &mut self,
            _method: &str,
            _params: &[Value],
            deadline: Instant,
        ) -> Result<Value, String> {
            self.seen_deadline = Some(deadline);
            Err("synthetic timeout".into())
        }
    }
    #[test]
    fn per_request_deadline_is_two_seconds_and_post_guard_runs_on_error() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 3,
        };
        let plan = plan_for_requests(anchor, &[]).unwrap();
        let entered = Instant::now();
        let mut rpc = FailingRpc {
            seen_deadline: None,
        };
        let mut guard_count = 0;
        assert!(execute_plan(anchor, &[], &plan, &mut rpc, &mut || {
            guard_count += 1;
            Ok(())
        })
        .is_err());
        assert_eq!(guard_count, 2);
        let deadline = rpc.seen_deadline.unwrap();
        assert!(deadline <= entered + RPC_TIMEOUT + Duration::from_millis(10));
    }

    #[test]
    fn malformed_http_rpc_envelopes_fail_closed() {
        for body in [
            br#"{"jsonrpc":"1.0","id":1,"result":{}}"#.as_slice(),
            br#"{"jsonrpc":"2.0","id":2,"result":{}}"#.as_slice(),
            br#"{"jsonrpc":"2.0","id":1,"result":{},"error":{}}"#.as_slice(),
        ] {
            assert!(validate_json_rpc_response(body, 1).is_err());
        }
        assert!(validate_json_rpc_response(br#"{"jsonrpc":"2.0","id":1,"result":{}}"#, 1).is_ok());
        assert!(
            validate_json_rpc_response(br#"{"jsonrpc":"2.0","id":1,"error":{"code":-1}}"#, 1)
                .is_ok()
        );
    }

    #[test]
    fn content_length_status_and_chunking_are_checked() {
        let body = br#"{"jsonrpc":"2.0","id":1,"result":{}}"#;
        let valid = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n", body.len());
        let mut raw = valid.as_bytes().to_vec();
        raw.extend_from_slice(body);
        assert!(parse_http_json_rpc_response(&raw, 1).is_ok());
        for header in [
            "HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\n",
            "HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\n",
            "HTTP/1.1 200 OK\r\n\r\n",
            "HTTP/1.1 503 Unavailable\r\nContent-Length: 2\r\n\r\n",
            "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n",
        ] {
            let mut bad = header.as_bytes().to_vec();
            bad.extend_from_slice(body);
            assert!(parse_http_json_rpc_response(&bad, 1).is_err());
        }
    }

    struct HugeRpc {
        calls: usize,
    }
    impl ReadOnlyRpcTransport for HugeRpc {
        fn call(
            &mut self,
            _method: &str,
            _params: &[Value],
            _deadline: Instant,
        ) -> Result<Value, String> {
            self.calls += 1;
            Ok(Value::String("x".repeat(RPC_MAX_RESPONSE_BYTES)))
        }
    }
    #[test]
    fn oversized_fake_response_stops_the_plan() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 3,
        };
        let plan = plan_for_requests(anchor, &[]).unwrap();
        let mut fake = HugeRpc { calls: 0 };
        assert!(execute_plan(anchor, &[], &plan, &mut fake, &mut || Ok(())).is_err());
        assert_eq!(fake.calls, 1);
    }
}
