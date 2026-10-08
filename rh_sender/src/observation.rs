//! Sanitized response observations. These never participate in sender decisions.
use std::sync::atomic::{AtomicU64, Ordering};

pub(crate) fn mono_ns() -> u64 {
    #[cfg(unix)]
    {
        let mut ts = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) } != 0 {
            return 0;
        }
        ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
    }
    #[cfg(not(unix))]
    {
        0
    } // No cross-process clock-domain claim on unsupported platforms.
}
static EPOCH: AtomicU64 = AtomicU64::new(1);
pub(crate) fn next_epoch() -> u64 {
    EPOCH.fetch_add(1, Ordering::Relaxed)
}

#[derive(Debug, Default, Clone, Copy)]
pub(crate) struct ReadObservation {
    pub first_plaintext_seen_ns: u64,
    pub headers_complete_seen_ns: u64,
    pub response_complete_seen_ns: u64,
    pub buffered_at_start: bool,
    pub supported_framing: bool,
}

/// Fixed-size, bounded data. No raw transaction, response message, headers or body.
#[derive(Debug, Clone, Copy)]
pub struct HttpResponseObservation {
    pub order_id: [u8; 64],
    pub order_id_len: u8,
    pub order_id_truncated: bool,
    pub expected_hash: Option<[u8; 32]>,
    pub result_hash: Option<[u8; 32]>,
    pub request_id: u64,
    pub response_id: Option<u64>,
    pub connection_slot: usize,
    pub sent_epoch: u64,
    pub read_epoch: u64,
    pub reader_dispatch_ns: u64,
    pub reader_lock_acquired_ns: u64,
    pub reader_lock_released_ns: u64,
    pub observation_done_ns: u64,
    pub first_plaintext_seen_ns: u64,
    pub headers_complete_seen_ns: u64,
    pub response_complete_seen_ns: u64,
    pub classified_ns: u64,
    pub http_status: Option<u16>,
    pub rpc_error_code: Option<i64>,
    pub buffered_at_start: bool,
    pub association: &'static str,
    pub classification: &'static str,
    pub clock_domain: &'static str,
}
/// Implementations MUST be bounded and nonblocking. Called only by the existing reader.
pub trait ResponseObserver: Send + Sync {
    fn try_emit(&self, observation: HttpResponseObservation);
}
fn hash(s: &str) -> Option<[u8; 32]> {
    let mut out = [0; 32];
    hex::decode_to_slice(s.strip_prefix("0x")?, &mut out).ok()?;
    Some(out)
}
impl HttpResponseObservation {
    pub(crate) fn new(
        item: &crate::sender::InFlightTx,
        dispatch: u64,
        lock: u64,
        epoch: u64,
    ) -> Self {
        let mut order_id = [0; 64];
        let n = item.order_id.len().min(64);
        order_id[..n].copy_from_slice(&item.order_id.as_bytes()[..n]);
        Self {
            order_id,
            order_id_len: n as u8,
            order_id_truncated: item.order_id.len() > 64,
            expected_hash: hash(&item.tx_hash),
            result_hash: None,
            request_id: item.request_id,
            response_id: None,
            connection_slot: item.connection_idx,
            sent_epoch: item.connection_epoch,
            read_epoch: epoch,
            reader_dispatch_ns: dispatch,
            reader_lock_acquired_ns: lock,
            reader_lock_released_ns: 0,
            observation_done_ns: 0,
            first_plaintext_seen_ns: 0,
            headers_complete_seen_ns: 0,
            response_complete_seen_ns: 0,
            classified_ns: 0,
            http_status: None,
            rpc_error_code: None,
            buffered_at_start: false,
            association: if item.connection_epoch == epoch {
                "UNKNOWN"
            } else {
                "STALE_EPOCH_UNKNOWN"
            },
            classification: "TRANSPORT_UNKNOWN",
            clock_domain: if cfg!(unix) {
                "CLOCK_MONOTONIC"
            } else {
                "UNKNOWN"
            },
        }
    }
    pub(crate) fn response(&mut self, status: u16, body: &str, read: ReadObservation) {
        self.association = "UNKNOWN";
        self.http_status = Some(status);
        self.first_plaintext_seen_ns = read.first_plaintext_seen_ns;
        self.headers_complete_seen_ns = read.headers_complete_seen_ns;
        self.response_complete_seen_ns = read.response_complete_seen_ns;
        self.buffered_at_start = read.buffered_at_start;
        // Association is observational only; old parser/classifier still determine safety.
        if body.len() <= 65536
            && let Ok(v) = serde_json::from_str::<serde_json::Value>(body)
        {
            self.response_id = v.get("id").and_then(|id| id.as_u64());
            self.rpc_error_code = v
                .get("error")
                .and_then(|e| e.get("code"))
                .and_then(|c| c.as_i64());
            self.result_hash = v.get("result").and_then(|r| r.as_str()).and_then(hash);
            if self.sent_epoch == self.read_epoch
                && read.supported_framing
                && self.response_id == Some(self.request_id)
                && v.get("jsonrpc").and_then(|v| v.as_str()) == Some("2.0")
            {
                if v.get("error").is_none()
                    && self.expected_hash.is_some()
                    && self.result_hash == self.expected_hash
                    && status == 200
                {
                    self.association = "MATCHED_RESULT";
                } else if v.get("result").is_none() && self.rpc_error_code.is_some() {
                    self.association = "MATCHED_ERROR";
                }
            }
        }
        if self.sent_epoch != self.read_epoch {
            self.association = "STALE_EPOCH_UNKNOWN";
        } else if !read.supported_framing {
            self.association = "UNSUPPORTED_FRAMING_UNKNOWN";
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn item() -> crate::sender::InFlightTx {
        crate::sender::InFlightTx {
            order_id: "x".into(),
            tx_hash: format!("0x{}", "11".repeat(32)),
            connection_idx: 1,
            request_id: 7,
            connection_epoch: 10,
        }
    }
    #[test]
    fn stale_epoch_missing_id_and_unsupported_framing_never_confirm() {
        let body = format!(
            r#"{{"jsonrpc":"2.0","id":7,"result":"0x{}"}}"#,
            "11".repeat(32)
        );
        let read = ReadObservation {
            supported_framing: true,
            ..Default::default()
        };
        let mut obs = HttpResponseObservation::new(&item(), 1, 2, 11);
        obs.response(200, &body, read);
        assert_eq!(obs.association, "STALE_EPOCH_UNKNOWN");
        let mut obs = HttpResponseObservation::new(&item(), 1, 2, 10);
        obs.response(200, &body, ReadObservation::default());
        assert_eq!(obs.association, "UNSUPPORTED_FRAMING_UNKNOWN");
        obs.response(200, &body.replace("\"id\":7,", ""), read);
        assert_eq!(obs.association, "UNKNOWN");
    }
}
