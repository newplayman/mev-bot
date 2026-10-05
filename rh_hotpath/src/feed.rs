use crate::affinity::pin_current_thread;
use crate::clock::mono_ns;
use crate::event::{truncate_snippet, FeedMsgEvent, HotpathEvent};
use crate::ws::{WebSocket, WsError, WsMessage};
use crossbeam_channel::Sender;
use rustls_pki_types::CertificateDer;
use serde::Deserialize;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

pub fn build_tls_client_config(
    extra_root_certs: &[CertificateDer<'static>],
) -> Result<Arc<rustls::ClientConfig>, rustls::Error> {
    let _ = rustls::crypto::ring::default_provider().install_default();

    let mut root_store = rustls::RootCertStore::empty();
    root_store.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    for cert in extra_root_certs {
        root_store.add(cert.clone())?;
    }
    let config = rustls::ClientConfig::builder()
        .with_root_certificates(root_store)
        .with_no_client_auth();
    Ok(Arc::new(config))
}

pub fn connect_feed_ws(
    feed_url: &str,
    tls_config: Arc<rustls::ClientConfig>,
) -> Result<WebSocket, WsError> {
    WebSocket::connect(
        feed_url,
        &[("Arbitrum-Feed-Client-Version", "2")],
        Some(tls_config),
        true, // Offer and negotiate permessage-deflate
    )
}

#[derive(Deserialize)]
struct FeedFrameBorrowed {
    #[serde(default)]
    #[allow(dead_code)]
    version: Option<u64>,
    #[serde(default)]
    messages: Option<Vec<FeedMessageBorrowed>>,
}

#[derive(Deserialize)]
struct FeedMessageBorrowed {
    #[serde(rename = "sequenceNumber")]
    sequence_number: u64,
}

#[derive(Debug, PartialEq, Eq)]
pub enum FeedParseResult {
    Messages(Vec<FeedMsgEvent>),
    Other,
}

pub fn parse_feed_frame(
    raw: &str,
    recv_ns: u64,
    parsed_ns: u64,
) -> Result<FeedParseResult, String> {
    let frame: FeedFrameBorrowed = serde_json::from_str(raw).map_err(|e| e.to_string())?;

    match frame.messages {
        Some(msgs) if !msgs.is_empty() => {
            let n_msgs = msgs.len();
            let mut events = Vec::with_capacity(n_msgs);
            for msg in msgs {
                events.push(FeedMsgEvent {
                    recv_ns,
                    parsed_ns,
                    seq: msg.sequence_number,
                    n_msgs_in_frame: n_msgs,
                    frame_compressed_bytes: None,
                });
            }
            Ok(FeedParseResult::Messages(events))
        }
        _ => Ok(FeedParseResult::Other),
    }
}

pub struct FeedIngestConfig {
    pub feed_url: String,
    pub feed_core: Option<usize>,
    pub tx: Sender<HotpathEvent>,
    pub stop_flag: Arc<AtomicBool>,
    pub counters: crate::stats::LiveCounters,
    pub health: Option<crate::health::HealthTracker>,
    #[doc(hidden)]
    pub extra_root_certs: Vec<CertificateDer<'static>>,
}

pub fn run_feed_ingest(config: FeedIngestConfig) {
    if let Some(ref h) = config.health {
        h.mark_started(crate::health::WorkerId::FeedIngest);
    }
    let _ = pin_current_thread("feed_ingest", config.feed_core);

    let tls_config = match build_tls_client_config(&config.extra_root_certs) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("[feed FATAL] Failed to build TLS client config: {}", e);
            if let Some(ref h) = config.health {
                h.report_failure(&format!("Failed to build TLS client config: {}", e));
            }
            return;
        }
    };

    let mut backoff = Duration::from_millis(500);
    let max_backoff = Duration::from_secs(10);
    let mut ever_connected = false;

    while !config.stop_flag.load(Ordering::Relaxed) {
        match connect_feed_ws(&config.feed_url, tls_config.clone()) {
            Ok(mut ws) => {
                if ever_connected {
                    config.counters.reconnects_feed.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "feed",
                        "reconnected after disconnect",
                    ));
                }
                ever_connected = true;
                backoff = Duration::from_millis(500);
                let _ = ws.set_nodelay(true);
                let _ = ws.set_read_timeout(Some(Duration::from_millis(500)));

                while !config.stop_flag.load(Ordering::Relaxed) {
                    let msg = match ws.read_message() {
                        Ok(m) => m,
                        Err(WsError::Io(ref e))
                            if e.kind() == std::io::ErrorKind::WouldBlock
                                || e.kind() == std::io::ErrorKind::TimedOut =>
                        {
                            continue;
                        }
                        Err(e) => {
                            eprintln!("[feed] read error: {}", e);
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "feed",
                                format!("read error: {}", e),
                            ));
                            break;
                        }
                    };

                    let t_recv = mono_ns();

                    match msg {
                        WsMessage::Text(text, metrics) => {
                            config.counters.feed_frames.fetch_add(1, Ordering::Relaxed);
                            let t_parsed_start = mono_ns();
                            let parsed = parse_feed_frame(&text, t_recv, t_parsed_start);
                            let t_parsed = mono_ns();

                            match parsed {
                                Ok(FeedParseResult::Messages(events)) => {
                                    config.counters.feed_msgs
                                        .fetch_add(events.len() as u64, Ordering::Relaxed);
                                    for (idx, mut ev) in events.into_iter().enumerate() {
                                        ev.parsed_ns = t_parsed;
                                        if idx == 0 && metrics.compressed {
                                            ev.frame_compressed_bytes = Some(metrics.compressed_wire_bytes as u64);
                                        }
                                        if config.tx.try_send(HotpathEvent::FeedMsg(ev)).is_err() {
                                            config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                        }
                                    }
                                }
                                Ok(FeedParseResult::Other) => {
                                    config.counters.feed_other.fetch_add(1, Ordering::Relaxed);
                                }
                                Err(err) => {
                                    config.counters.parse_errors_feed.fetch_add(1, Ordering::Relaxed);
                                    let snippet = truncate_snippet(&text, 200);
                                    if config.tx
                                        .try_send(HotpathEvent::parse_error(
                                            "feed", t_recv, snippet,
                                        ))
                                        .is_err()
                                    {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                    }
                                    eprintln!("[feed] parse error: {}", err);
                                }
                            }
                        }
                        WsMessage::Binary(_, _) => {}
                        WsMessage::Ping(_) => {}
                        WsMessage::Pong(_) => {}
                        WsMessage::Close(_) => {
                            eprintln!("[feed] connection closed by peer");
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "feed",
                                "closed by peer",
                            ));
                            break;
                        }
                    }
                }
            }
            Err(e) => {
                eprintln!("[feed] connect failed: {}", e);
                if ever_connected {
                    config.counters.reconnects_feed.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "feed",
                        format!("connect failed: {}", e),
                    ));
                }
                std::thread::sleep(backoff);
                backoff = (backoff * 2).min(max_backoff);
            }
        }
    }

    if let Some(ref h) = config.health {
        let stop_requested = config.stop_flag.load(Ordering::Relaxed);
        h.mark_exited(crate::health::WorkerId::FeedIngest, stop_requested);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_exact_feed_tls_client_config_does_not_panic() {
        let res = build_tls_client_config(&[]);
        assert!(res.is_ok(), "Exact feed TLS client config must build successfully without panic");
    }

    #[test]
    fn test_parse_feed_frame_success() {
        let raw = r#"{"version":1,"messages":[{"sequenceNumber":72896478,"message":{"message":{"header":{"blockNumber":26060062}}}}]}"#;
        let res = parse_feed_frame(raw, 100, 200).unwrap();
        match res {
            FeedParseResult::Messages(events) => {
                assert_eq!(events.len(), 1);
                assert_eq!(events[0].seq, 72896478);
                assert_eq!(events[0].n_msgs_in_frame, 1);
                assert_eq!(events[0].recv_ns, 100);
                assert_eq!(events[0].parsed_ns, 200);
                assert_eq!(events[0].frame_compressed_bytes, None);
            }
            FeedParseResult::Other => panic!("expected Messages"),
        }
    }

    #[test]
    fn test_parse_feed_frame_other() {
        let raw_empty_msgs = r#"{"version":1,"messages":[]}"#;
        let res1 = parse_feed_frame(raw_empty_msgs, 100, 200).unwrap();
        assert_eq!(res1, FeedParseResult::Other);

        let raw_no_msgs = r#"{"version":1,"type":"ping"}"#;
        let res2 = parse_feed_frame(raw_no_msgs, 100, 200).unwrap();
        assert_eq!(res2, FeedParseResult::Other);
    }

    #[test]
    fn test_parse_feed_frame_malformed() {
        let bad = r#"{"version":1,"messages":[{"sequenceNumber":"not_a_number"}]}"#;
        assert!(parse_feed_frame(bad, 100, 200).is_err());
    }
}
