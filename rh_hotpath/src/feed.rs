use crate::affinity::pin_current_thread;
use crate::clock::mono_ns;
use crate::event::{truncate_snippet, FeedMsgEvent, HotpathEvent};
use crossbeam_channel::Sender;
use serde::Deserialize;
use rustls_pki_types::CertificateDer;
use std::net::TcpStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tungstenite::client::IntoClientRequest;
use tungstenite::http::HeaderValue;
use tungstenite::stream::MaybeTlsStream;
use tungstenite::Message;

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

#[allow(clippy::result_large_err)]
pub fn connect_feed_ws(
    feed_url: &str,
    request: tungstenite::http::Request<()>,
    tls_config: Arc<rustls::ClientConfig>,
) -> Result<
    (
        tungstenite::WebSocket<MaybeTlsStream<TcpStream>>,
        tungstenite::handshake::client::Response,
    ),
    tungstenite::Error,
> {
    let uri = request.uri();
    let mode = tungstenite::client::uri_mode(uri)?;
    let host = uri.host().ok_or(tungstenite::error::Error::Url(
        tungstenite::error::UrlError::NoHostName,
    ))?;
    let host_cleaned = if host.starts_with('[') && host.ends_with(']') {
        &host[1..host.len() - 1]
    } else {
        host
    };
    let port = uri.port_u16().unwrap_or(match mode {
        tungstenite::stream::Mode::Plain => 80,
        tungstenite::stream::Mode::Tls => 443,
    });

    use std::net::ToSocketAddrs;
    let addrs = (host_cleaned, port)
        .to_socket_addrs()
        .map_err(tungstenite::Error::Io)?;
    let mut tcp_stream = None;
    for addr in addrs {
        if let Ok(stream) = TcpStream::connect_timeout(&addr, Duration::from_secs(5)) {
            tcp_stream = Some(stream);
            break;
        }
    }
    let tcp_stream = tcp_stream.ok_or_else(|| {
        tungstenite::Error::Url(tungstenite::error::UrlError::UnableToConnect(
            feed_url.to_string(),
        ))
    })?;

    let connector = tungstenite::Connector::Rustls(tls_config);
    tungstenite::client_tls_with_config(request, tcp_stream, None, Some(connector)).map_err(
        |e| match e {
            tungstenite::HandshakeError::Failure(f) => f,
            tungstenite::HandshakeError::Interrupted(_) => {
                tungstenite::Error::Io(std::io::Error::new(
                    std::io::ErrorKind::Interrupted,
                    "handshake interrupted",
                ))
            }
        },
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
                });
            }
            Ok(FeedParseResult::Messages(events))
        }
        _ => Ok(FeedParseResult::Other),
    }
}

fn set_ws_options(ws: &mut tungstenite::WebSocket<MaybeTlsStream<TcpStream>>) {
    match ws.get_ref() {
        MaybeTlsStream::Plain(tcp) => {
            let _ = tcp.set_nodelay(true);
            let _ = tcp.set_read_timeout(Some(Duration::from_millis(500)));
        }
        MaybeTlsStream::Rustls(tls) => {
            let _ = tls.get_ref().set_nodelay(true);
            let _ = tls.get_ref().set_read_timeout(Some(Duration::from_millis(500)));
        }
        _ => {}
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
        let mut request = match config.feed_url.as_str().into_client_request() {
            Ok(r) => r,
            Err(e) => {
                eprintln!("[feed] invalid URL request: {}", e);
                std::thread::sleep(backoff);
                continue;
            }
        };

        request.headers_mut().insert(
            "Arbitrum-Feed-Client-Version",
            HeaderValue::from_static("2"),
        );

        match connect_feed_ws(&config.feed_url, request, tls_config.clone()) {
            Ok((mut ws, _response)) => {
                if ever_connected {
                    config.counters.reconnects_feed.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "feed",
                        "reconnected after disconnect",
                    ));
                }
                ever_connected = true;
                backoff = Duration::from_millis(500);
                set_ws_options(&mut ws);

                while !config.stop_flag.load(Ordering::Relaxed) {
                    let msg = match ws.read() {
                        Ok(m) => m,
                        Err(tungstenite::Error::Io(ref e))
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
                        Message::Text(text) => {
                            config.counters.feed_frames.fetch_add(1, Ordering::Relaxed);
                            let t_parsed_start = mono_ns();
                            let parsed = parse_feed_frame(&text, t_recv, t_parsed_start);
                            let t_parsed = mono_ns();

                            match parsed {
                                Ok(FeedParseResult::Messages(events)) => {
                                    config.counters.feed_msgs
                                        .fetch_add(events.len() as u64, Ordering::Relaxed);
                                    for mut ev in events {
                                        ev.parsed_ns = t_parsed;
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
                        Message::Ping(payload) => {
                            let _ = ws.write(Message::Pong(payload));
                            let _ = ws.flush();
                        }
                        Message::Close(_) => {
                            eprintln!("[feed] connection closed by peer");
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "feed",
                                "closed by peer",
                            ));
                            break;
                        }
                        _ => {}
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
