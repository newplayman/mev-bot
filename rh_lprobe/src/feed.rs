use crate::clock::mono_ns;
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use rh_hotpath::feed::{build_tls_client_config, connect_feed_ws};
use rh_hotpath::ws::{WebSocket, WsError, WsMessage};
use serde::Deserialize;
use std::sync::atomic::{AtomicBool, Ordering};

#[derive(Debug, Clone)]
pub struct FeedBlockMessage {
    pub sequence_number: u64,
    pub recv_mono_ns: u64,
    pub recv_utc: String,
    pub tx_hashes: Vec<String>,
}

#[derive(Deserialize)]
struct FeedFrameBorrowed<'a> {
    #[serde(default, borrow)]
    messages: Option<Vec<FeedMessageItem<'a>>>,
}

#[derive(Deserialize)]
struct FeedMessageItem<'a> {
    #[serde(rename = "sequenceNumber")]
    sequence_number: u64,
    #[serde(default, borrow)]
    message: Option<FeedInnerMessage<'a>>,
}

#[derive(Deserialize)]
struct FeedInnerMessage<'a> {
    #[serde(default, borrow)]
    message: Option<FeedPayload<'a>>,
}

#[derive(Deserialize)]
struct FeedPayload<'a> {
    #[serde(rename = "l2Msg", default)]
    l2_msg: Option<&'a str>,
}

pub struct FeedReceiver {
    ws: WebSocket,
}

#[derive(Debug, thiserror::Error)]
pub enum FeedError {
    #[error("feed connection failed: {0}")]
    Connection(#[from] WsError),
    #[error("feed json parse error: {0}")]
    Parse(String),
    #[error("feed disconnected or closed by server")]
    Disconnected,
    #[error("feed stopped by stop flag")]
    Stopped,
}

impl FeedReceiver {
    pub fn connect(feed_url: &str) -> Result<Self, FeedError> {
        let tls_config = build_tls_client_config(&[])
            .map_err(|e| FeedError::Parse(format!("tls config error: {}", e)))?;
        let ws = connect_feed_ws(feed_url, tls_config)?;
        Ok(Self { ws })
    }

    /// Reads the next frame of feed messages.
    /// If the feed disconnects, returns FeedError::Disconnected immediately.
    pub fn next_messages(&mut self, stop_flag: &AtomicBool) -> Result<Vec<FeedBlockMessage>, FeedError> {
        while !stop_flag.load(Ordering::Relaxed) {
            let msg = match self.ws.read_message() {
                Ok(m) => m,
                Err(e) => {
                    return Err(FeedError::Connection(e));
                }
            };

            let recv_mono = mono_ns();
            let recv_utc = crate::clock::now_utc_rfc3339();

            match msg {
                WsMessage::Text(txt, _) => {
                    let items = parse_frame(&txt, recv_mono, recv_utc)?;
                    if !items.is_empty() {
                        return Ok(items);
                    }
                }
                WsMessage::Binary(bin, _) => {
                    if let Ok(txt) = std::str::from_utf8(&bin) {
                        let items = parse_frame(txt, recv_mono, recv_utc)?;
                        if !items.is_empty() {
                            return Ok(items);
                        }
                    }
                }
                WsMessage::Close(_) => {
                    return Err(FeedError::Disconnected);
                }
                WsMessage::Ping(_) | WsMessage::Pong(_) => {
                    // Control frames ignored
                }
            }
        }

        Err(FeedError::Stopped)
    }
}

pub fn parse_frame(
    raw: &str,
    recv_mono: u64,
    recv_utc: String,
) -> Result<Vec<FeedBlockMessage>, FeedError> {
    let frame: FeedFrameBorrowed = serde_json::from_str(raw)
        .map_err(|e| FeedError::Parse(e.to_string()))?;

    let mut out = Vec::new();
    if let Some(msgs) = frame.messages {
        for m in msgs {
            let mut tx_hashes = Vec::new();
            if let Some(b64) = m.message.and_then(|im| im.message).and_then(|p| p.l2_msg) {
                let bytes_opt = STANDARD.decode(b64.as_bytes()).ok().or_else(|| {
                    let clean: String = b64
                        .chars()
                        .filter(|&c| c.is_ascii_alphanumeric() || c == '+' || c == '/' || c == '=')
                        .collect();
                    STANDARD.decode(&clean).ok()
                });

                if let Some(ref bytes) = bytes_opt {
                    let decode_res = rh_fastpath::seq_feed::decode_l2_message_bytes_top(bytes);
                    for h in decode_res.tx_hashes {
                        tx_hashes.push(h.to_lowercase());
                    }
                }
            }

            out.push(FeedBlockMessage {
                sequence_number: m.sequence_number,
                recv_mono_ns: recv_mono,
                recv_utc: recv_utc.clone(),
                tx_hashes,
            });
        }
    }

    Ok(out)
}
