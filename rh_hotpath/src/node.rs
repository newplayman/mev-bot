use crate::affinity::pin_current_thread;
use crate::clock::mono_ns;
use crate::event::{
    decode_hex_exact, parse_hex_u64, truncate_snippet, HotpathEvent, NodeLogEvent, COMPILED_TOPICS,
};
use crossbeam_channel::Sender;
use serde::{Deserialize, Serialize};
use std::net::TcpStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tungstenite::client::IntoClientRequest;
use tungstenite::stream::MaybeTlsStream;
use tungstenite::Message;

#[derive(Serialize)]
struct LogsFilter<'a> {
    address: &'a [String],
    topics: [&'static [&'static str; 5]; 1],
}

#[derive(Serialize)]
struct SubscribeRequest<'a> {
    jsonrpc: &'static str,
    id: u64,
    method: &'static str,
    params: (&'static str, LogsFilter<'a>),
}

#[derive(Serialize)]
struct BlockNumberRequest {
    jsonrpc: &'static str,
    id: u64,
    method: &'static str,
    params: [(); 0],
}

#[derive(Deserialize)]
struct NodeFrameBorrowed<'a> {
    #[serde(default, borrow)]
    #[allow(dead_code)]
    jsonrpc: Option<&'a str>,
    #[serde(default)]
    id: Option<u64>,
    #[serde(default, borrow)]
    method: Option<&'a str>,
    #[serde(default, borrow)]
    result: Option<&'a str>,
    #[serde(default, borrow)]
    params: Option<NodeParamsBorrowed<'a>>,
}

#[derive(Deserialize)]
struct NodeParamsBorrowed<'a> {
    #[serde(default, borrow)]
    #[allow(dead_code)]
    subscription: Option<&'a str>,
    #[serde(default, borrow)]
    result: Option<NodeLogBorrowed<'a>>,
}

#[derive(Deserialize)]
struct NodeLogBorrowed<'a> {
    address: &'a str,
    #[serde(rename = "blockNumber")]
    block_number: &'a str,
    data: &'a str,
    #[serde(rename = "logIndex")]
    log_index: &'a str,
    #[serde(default)]
    removed: bool,
    topics: Vec<&'a str>,
    #[serde(rename = "transactionHash")]
    transaction_hash: &'a str,
    #[serde(rename = "transactionIndex")]
    transaction_index: &'a str,
}

pub enum NodeParsedFrame {
    Log(NodeLogEvent),
    Head(u64),
    Ack(u64),
    Ignored,
}

pub fn parse_node_frame(
    raw: &str,
    recv_ns: u64,
    parsed_ns: u64,
) -> Result<NodeParsedFrame, String> {
    let frame: NodeFrameBorrowed = serde_json::from_str(raw).map_err(|e| e.to_string())?;

    if let Some(method) = frame.method {
        if method == "eth_subscription" {
            let params = frame
                .params
                .ok_or_else(|| "missing params in eth_subscription".to_string())?;
            let log = params
                .result
                .ok_or_else(|| "missing result in eth_subscription params".to_string())?;

            let block = parse_hex_u64(log.block_number)?;
            let tx_hash = decode_hex_exact::<32>(log.transaction_hash)?;
            let tx_index = parse_hex_u64(log.transaction_index)?;
            let log_index = parse_hex_u64(log.log_index)?;
            let address = decode_hex_exact::<20>(log.address)?;

            if log.topics.is_empty() {
                return Err("empty topics array in log".to_string());
            }
            let topic0 = decode_hex_exact::<32>(log.topics[0])?;

            let data_clean = log
                .data
                .strip_prefix("0x")
                .or_else(|| log.data.strip_prefix("0X"))
                .unwrap_or(log.data);
            let data_len = data_clean.len() / 2;

            return Ok(NodeParsedFrame::Log(NodeLogEvent {
                recv_ns,
                parsed_ns,
                block,
                tx_hash,
                tx_index,
                log_index,
                address,
                topic0,
                removed: log.removed,
                data_len,
            }));
        }
    }

    if let Some(id) = frame.id {
        if id == 1 {
            if let Some(res) = frame.result {
                let block = parse_hex_u64(res)?;
                return Ok(NodeParsedFrame::Head(block));
            }
        }
        return Ok(NodeParsedFrame::Ack(id));
    }

    Ok(NodeParsedFrame::Ignored)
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

pub struct NodeIngestConfig {
    pub node_ws: String,
    pub addresses: Vec<String>,
    pub node_core: Option<usize>,
    pub tx: Sender<HotpathEvent>,
    pub stop_flag: Arc<AtomicBool>,
    pub counters: crate::stats::LiveCounters,
    pub health: Option<crate::health::HealthTracker>,
}

pub fn run_node_ingest(config: NodeIngestConfig) {
    if let Some(ref h) = config.health {
        h.mark_started(crate::health::WorkerId::NodeIngest);
    }
    let _ = pin_current_thread("node_ingest", config.node_core);

    let mut backoff = Duration::from_millis(500);
    let max_backoff = Duration::from_secs(10);
    let mut ever_connected = false;

    while !config.stop_flag.load(Ordering::Relaxed) {
        let request = match config.node_ws.as_str().into_client_request() {
            Ok(r) => r,
            Err(e) => {
                eprintln!("[node] invalid URL request: {}", e);
                std::thread::sleep(backoff);
                continue;
            }
        };

        match tungstenite::connect(request) {
            Ok((mut ws, _response)) => {
                if ever_connected {
                    config.counters.reconnects_node.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "node",
                        "reconnected after disconnect",
                    ));
                }
                ever_connected = true;
                backoff = Duration::from_millis(500);
                set_ws_options(&mut ws);

                // Send one eth_blockNumber on connect (id: 1)
                let bn_req = BlockNumberRequest {
                    jsonrpc: "2.0",
                    id: 1,
                    method: "eth_blockNumber",
                    params: [],
                };
                if let Ok(json) = serde_json::to_string(&bn_req) {
                    let _ = ws.write(Message::Text(json));
                    let _ = ws.flush();
                }

                // Send eth_subscribe (id: 2)
                let sub_req = SubscribeRequest {
                    jsonrpc: "2.0",
                    id: 2,
                    method: "eth_subscribe",
                    params: (
                        "logs",
                        LogsFilter {
                            address: &config.addresses,
                            topics: [&COMPILED_TOPICS],
                        },
                    ),
                };
                if let Ok(json) = serde_json::to_string(&sub_req) {
                    if let Err(e) = ws.write(Message::Text(json)).and_then(|_| ws.flush()) {
                        eprintln!("[node] failed to send eth_subscribe: {}", e);
                        continue;
                    }
                }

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
                            eprintln!("[node] read error: {}", e);
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "node",
                                format!("read error: {}", e),
                            ));
                            break;
                        }
                    };

                    let t_recv = mono_ns();

                    match msg {
                        Message::Text(text) => {
                            config.counters.node_frames.fetch_add(1, Ordering::Relaxed);
                            let t_parsed_start = mono_ns();
                            let parsed = parse_node_frame(&text, t_recv, t_parsed_start);
                            let t_parsed = mono_ns();

                            match parsed {
                                Ok(NodeParsedFrame::Log(mut log_event)) => {
                                    log_event.parsed_ns = t_parsed;
                                    config.counters.node_logs.fetch_add(1, Ordering::Relaxed);
                                    if config.tx.try_send(HotpathEvent::NodeLog(log_event)).is_err() {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                    }
                                }
                                Ok(NodeParsedFrame::Head(block)) => {
                                    let prev = config.counters.node_start_block.load(Ordering::Relaxed);
                                    if prev == 0 {
                                        config.counters.node_start_block.store(block, Ordering::Relaxed);
                                    }
                                    if config.tx
                                        .try_send(HotpathEvent::node_head0(block))
                                        .is_err()
                                    {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                    }
                                }
                                Ok(NodeParsedFrame::Ack(_id)) => {
                                    // Ack received
                                    config.counters.node_sub_acked.store(true, Ordering::Relaxed);
                                }
                                Ok(NodeParsedFrame::Ignored) => {
                                    // Non-log frame
                                }
                                Err(err) => {
                                    config.counters.parse_errors_node.fetch_add(1, Ordering::Relaxed);
                                    let snippet = truncate_snippet(&text, 200);
                                    if config.tx
                                        .try_send(HotpathEvent::parse_error(
                                            "node", t_recv, snippet,
                                        ))
                                        .is_err()
                                    {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                    }
                                    eprintln!("[node] parse error: {}", err);
                                }
                            }
                        }
                        Message::Ping(payload) => {
                            let _ = ws.write(Message::Pong(payload));
                            let _ = ws.flush();
                        }
                        Message::Close(_) => {
                            eprintln!("[node] connection closed by peer");
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "node",
                                "closed by peer",
                            ));
                            break;
                        }
                        _ => {}
                    }
                }
            }
            Err(e) => {
                eprintln!("[node] connect failed: {}", e);
                if ever_connected {
                    config.counters.reconnects_node.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "node",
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
        h.mark_exited(crate::health::WorkerId::NodeIngest, stop_requested);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_node_block_number_ack() {
        let raw = r#"{"jsonrpc":"2.0","id":1,"result":"0x18e8000"}"#;
        let res = parse_node_frame(raw, 100, 200).unwrap();
        match res {
            NodeParsedFrame::Head(b) => assert_eq!(b, 0x18e8000),
            _ => panic!("expected Head"),
        }
    }

    #[test]
    fn test_parse_node_subscribe_ack() {
        let raw = r#"{"jsonrpc":"2.0","id":2,"result":"0x4a8b1234"}"#;
        let res = parse_node_frame(raw, 100, 200).unwrap();
        match res {
            NodeParsedFrame::Ack(id) => assert_eq!(id, 2),
            _ => panic!("expected Ack"),
        }
    }

    #[test]
    fn test_parse_node_log_frame() {
        let raw = r#"{
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0x4a8b1234",
                "result": {
                    "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
                    "blockNumber": "0x42ac65a",
                    "data": "0x12345678",
                    "logIndex": "0x4",
                    "removed": false,
                    "topics": [
                        "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
                    ],
                    "transactionHash": "0x10493b53edc2627e46e759a9f1350f5ca72337362e5d7d11de901bc009a58541",
                    "transactionIndex": "0x1"
                }
            }
        }"#;

        let res = parse_node_frame(raw, 100, 200).unwrap();
        match res {
            NodeParsedFrame::Log(log) => {
                assert_eq!(log.block, 0x42ac65a);
                assert_eq!(log.log_index, 4);
                assert_eq!(log.tx_index, 1);
                assert_eq!(log.data_len, 4);
                assert!(!log.removed);
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.address),
                    "0x8366a39cc670b4001a1121b8f6a443a643e40951"
                );
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.topic0),
                    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
                );
            }
            _ => panic!("expected Log"),
        }
    }
}
