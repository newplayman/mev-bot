mod feed;
mod rlp;
mod ws;

use base64::{engine::general_purpose::STANDARD, Engine};
use flate2::read::GzDecoder;
use serde::{Deserialize, Serialize};
use sha2::{Digest as ShaDigest, Sha256};
use sha3::Keccak256;
use std::{
    collections::{BTreeMap, HashSet},
    fs::{File, OpenOptions},
    io::{self, Read, Write},
    os::unix::{
        fs::OpenOptionsExt,
        net::{UnixListener, UnixStream},
    },
    time::Instant,
};

const MAX_FRAME: usize = 16 * 1024 * 1024;
const MAX_BATCH_DEPTH: usize = 4;
#[derive(Deserialize)]
struct Frame {
    version: Option<u64>,
    messages: Option<Vec<Message>>,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Message {
    sequence_number: u64,
    message: Option<Outer>,
}
#[derive(Deserialize)]
struct Outer {
    message: Option<Payload>,
}
#[derive(Deserialize)]
struct Payload {
    #[serde(rename = "l2Msg")]
    l2_msg: Option<String>,
}
#[derive(Deserialize)]
struct Args {
    #[serde(default)]
    command: String,
    input: Option<String>,
    registry: Option<String>,
    output: Option<String>,
    socket_path: Option<String>,
    lock_path: Option<String>,
    lock_fd: Option<i32>,
    feed_url: Option<String>,
    feed_url_env: Option<String>,
    schedule: Option<String>,
    offline_mock: Option<bool>,
    record_only: Option<bool>,
}
#[derive(Deserialize)]
struct Registry {
    trusted_router_selectors: BTreeMap<String, Vec<String>>,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
struct Event {
    seq: u64,
    #[serde(default)]
    frame_ordinal: u64,
    tx_hash: String,
    to: String,
    selector: String,
    calldata: String,
    calldata_sha256: String,
    recv_monotonic_ns: u64,
    decode_monotonic_ns: u64,
    match_monotonic_ns: u64,
    schedule_offset_ns: Option<u64>,
    schedule_lateness_ns: Option<u64>,
}
#[derive(Serialize)]
struct ResultDoc {
    frame_count: u64,
    tx_count: u64,
    eligible_count: usize,
    unique_count: usize,
    decode_errors: u64,
    decode_error_types: BTreeMap<String, u64>,
    events: Vec<Event>,
    frame_metrics: Vec<FrameMetric>,
    elapsed_ns: u128,
}
#[derive(Debug, Clone, Serialize)]
struct FrameMetric {
    seq: Option<u64>,
    recv_monotonic_ns: u64,
    decode_monotonic_ns: u64,
    match_monotonic_ns: u64,
    recv_to_match_ns: u64,
    schedule_offset_ns: Option<u64>,
    schedule_lateness_ns: Option<u64>,
}

#[derive(Serialize)]
struct RecordEvent {
    kind: &'static str,
    seq: u64,
    ordinal: usize,
    tx_hash: String,
    to: Option<String>,
    selector: String,
    calldata_length: usize,
    tx_length: usize,
    raw_type_byte: Option<u8>,
    tx_type_evidence: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    raw_tx: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error_class: Option<String>,
    recv_wall_ns: u64,
    recv_monotonic_ns: u64,
    decode_monotonic_ns: u64,
}

fn wall_ns() -> u64 {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    unsafe {
        libc::clock_gettime(libc::CLOCK_REALTIME, &mut ts);
    }
    ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
}

fn tx_record_fields(raw: &[u8]) -> Result<(Option<String>, String, usize, String), String> {
    let (typ, b, idx_to, idx_data) = match raw.first() {
        Some(1) => ("1", &raw[1..], 4, 6),
        Some(2) => ("2", &raw[1..], 5, 7),
        Some(4) => ("4", &raw[1..], 5, 7),
        _ => ("0", raw, 3, 5),
    };
    let fields = rlp_list(b)?;
    let want = match typ {
        "0" => 9,
        "1" => 11,
        "2" => 12,
        "4" => 13,
        _ => unreachable!(),
    };
    if fields.len() != want {
        return Err("signed tx field count".into());
    }
    let (to_list, ts, te) = fields[idx_to];
    let (data_list, ds, de) = fields[idx_data];
    if to_list || data_list || (te != ts && te - ts != 20) {
        return Err("invalid signed tx destination/calldata".into());
    }
    let to = if te == ts {
        None
    } else {
        Some(format!("0x{}", hex(&b[ts..te])))
    };
    let data = &b[ds..de];
    let selector = if data.len() >= 4 {
        format!("0x{}", hex(&data[..4]))
    } else {
        "0x".into()
    };
    let upstream =
        rlp::parse_raw_signed_tx(raw).map_err(|e| format!("upstream rlp parser: {e}"))?;
    let mut expected_to = [0u8; 20];
    if let Some(addr) = to.as_deref() {
        expected_to.copy_from_slice(&hex_decode(&addr[2..])?);
    }
    if upstream.to != to.as_ref().map(|_| expected_to) || upstream.tx_type.to_string() != typ {
        return Err("upstream RLP field disagreement".into());
    }
    let expected_selector = if data.len() >= 4 {
        Some([data[0], data[1], data[2], data[3]])
    } else {
        None
    };
    if upstream.selector != expected_selector {
        return Err("upstream RLP selector disagreement".into());
    }
    let evidence = if to.is_none() {
        "contract_creation_signed_tx".into()
    } else {
        format!("signed_tx_type_{typ}")
    };
    Ok((to, selector, data.len(), evidence))
}

fn validate_record_message(raw: &[u8], depth: usize) -> Result<(), String> {
    if raw.is_empty() || depth > MAX_BATCH_DEPTH {
        return Err("UNKNOWN: invalid/overdeep L2 message".into());
    }
    match raw[0] {
        4 if raw.len() > 1 => Ok(()),
        3 => {
            let mut p = 1;
            while p < raw.len() {
                if p + 8 > raw.len() {
                    return Err("UNKNOWN: truncated L2 batch".into());
                }
                let n = be_len(&raw[p..p + 8])?;
                p += 8;
                let end = p.checked_add(n).ok_or("UNKNOWN: L2 batch overflow")?;
                if end > raw.len() {
                    return Err("UNKNOWN: truncated L2 batch item".into());
                }
                validate_record_message(&raw[p..end], depth + 1)?;
                p = end;
            }
            Ok(())
        }
        // The upstream R029 decoder has frozen evidence for non-transaction
        // L2 kinds. They still advance the heartbeat sequence but contain no
        // transaction bytes under its extraction contract.
        _ => Ok(()),
    }
}

fn decode_record_message(
    m: Message,
    recv_wall_ns: u64,
    recv_monotonic_ns: u64,
    decode_monotonic_ns: u64,
) -> Result<Vec<RecordEvent>, String> {
    let mut events = Vec::new();
    let seq = m.sequence_number;
    let b64 = m.message.and_then(|m| m.message).and_then(|p| p.l2_msg);
    if let Some(s) = b64 {
        let decoded = STANDARD
            .decode(&s)
            .map_err(|e| format!("UNKNOWN: base64: {e}"))?;
        validate_record_message(&decoded, 0)?;
        let mut raw_txs = Vec::new();
        txs(&decoded, 0, &mut raw_txs)?;
        let mut upstream_slices = Vec::new();
        feed::extract_signed_tx_slices(&decoded, 0, &mut upstream_slices);
        if upstream_slices
            .iter()
            .map(|x| x.to_vec())
            .collect::<Vec<_>>()
            != raw_txs
        {
            return Err("upstream feed extractor disagreement".into());
        }
        for (ordinal, tx) in raw_txs.into_iter().enumerate() {
            let mut k = Keccak256::new();
            k.update(&tx);
            let hash = format!("0x{}", hex(&k.finalize()));
            match tx_record_fields(&tx) {
                Ok((to, selector, calldata_length, tx_type_evidence)) => events.push(RecordEvent {
                    kind: "event",
                    seq,
                    ordinal,
                    tx_hash: hash,
                    to,
                    selector,
                    calldata_length,
                    tx_length: tx.len(),
                    raw_type_byte: tx.first().copied(),
                    tx_type_evidence,
                    raw_tx: Some(format!("0x{}", hex(&tx))),
                    error_class: None,
                    recv_wall_ns,
                    recv_monotonic_ns,
                    decode_monotonic_ns,
                }),
                Err(error) => events.push(RecordEvent {
                    kind: "unknown",
                    seq,
                    ordinal,
                    tx_hash: hash,
                    to: None,
                    selector: String::new(),
                    calldata_length: 0,
                    tx_length: tx.len(),
                    raw_type_byte: tx.first().copied(),
                    tx_type_evidence: tx
                        .first()
                        .map(|x| format!("unsupported_or_invalid_type_0x{x:02x}"))
                        .unwrap_or_else(|| "empty_tx".into()),
                    raw_tx: None,
                    error_class: Some(format!(
                        "{}: {error}",
                        if error.contains("trailing RLP data") {
                            "rlp_trailing_data"
                        } else {
                            "rlp_validation_error"
                        }
                    )),
                    recv_wall_ns,
                    recv_monotonic_ns,
                    decode_monotonic_ns,
                }),
            }
        }
    }
    Ok(events)
}

fn rlp_item(b: &[u8], p: usize) -> Result<(bool, usize, usize), String> {
    if p >= b.len() {
        return Err("rlp eof".into());
    }
    let x = b[p];
    if x <= 0x7f {
        return Ok((false, p, p + 1));
    }
    let (list, off, n) = if x <= 0xb7 {
        (false, 1, (x - 0x80) as usize)
    } else if x <= 0xbf {
        let k = (x - 0xb7) as usize;
        if p + 1 + k > b.len() {
            return Err("rlp length eof".into());
        }
        let n = be_len(&b[p + 1..p + 1 + k])?;
        if n < 56 {
            return Err("noncanonical rlp".into());
        }
        (false, 1 + k, n)
    } else if x <= 0xf7 {
        (true, 1, (x - 0xc0) as usize)
    } else {
        let k = (x - 0xf7) as usize;
        if p + 1 + k > b.len() {
            return Err("rlp list length eof".into());
        }
        let n = be_len(&b[p + 1..p + 1 + k])?;
        if n < 56 {
            return Err("noncanonical rlp".into());
        }
        (true, 1 + k, n)
    };
    let s = p + off;
    let e = s.checked_add(n).ok_or("rlp overflow")?;
    if e > b.len() {
        return Err("rlp payload eof".into());
    }
    if !list && n == 1 && b[s] < 0x80 {
        return Err("noncanonical RLP string".into());
    }
    Ok((list, s, e))
}
fn be_len(b: &[u8]) -> Result<usize, String> {
    if b.len() > 8 {
        return Err("rlp length too wide".into());
    }
    let mut n = 0usize;
    for x in b {
        n = n
            .checked_mul(256)
            .and_then(|v| v.checked_add(*x as usize))
            .ok_or("rlp overflow")?
    }
    Ok(n)
}
fn rlp_list(b: &[u8]) -> Result<Vec<(bool, usize, usize)>, String> {
    let (list, s, e) = rlp_item(b, 0)?;
    if e != b.len() {
        return Err("trailing RLP data".into());
    }
    if !list {
        return Err("expected top rlp list".into());
    }
    let mut out = Vec::new();
    let mut p = s;
    while p < e {
        let (l, a, z) = rlp_item(b, p)?;
        out.push((l, a, z));
        p = z
    }
    Ok(out)
}
fn tx_fields(raw: &[u8]) -> Result<(String, String, String), String> {
    let (typ, b, idx_to, idx_data) = match raw.first() {
        Some(1) => ("1", &raw[1..], 4, 6),
        Some(2) => ("2", &raw[1..], 5, 7),
        _ => ("0", raw, 3, 5),
    };
    let f = rlp_list(b)?;
    let want = if typ == "0" {
        9
    } else if typ == "1" {
        11
    } else {
        12
    };
    if f.len() != want {
        return Err("signed tx field count".into());
    }
    let (to_is_list, ts, te) = f[idx_to];
    let (data_is_list, ds, de) = f[idx_data];
    if to_is_list || data_is_list || te - ts != 20 {
        return Err("contract destination/calldata missing".into());
    }
    let to = format!("0x{}", hex(&b[ts..te]));
    let data = &b[ds..de];
    let upstream =
        rlp::parse_raw_signed_tx(raw).map_err(|e| format!("upstream rlp parser: {e}"))?;
    let mut expected_to = [0u8; 20];
    for (i, pair) in b[ts..te].chunks_exact(1).enumerate() {
        expected_to[i] = pair[0];
    }
    if upstream.to != Some(expected_to) || upstream.tx_type.to_string() != typ {
        return Err("upstream RLP field disagreement".into());
    }
    let expected_selector = if data.len() >= 4 {
        Some([data[0], data[1], data[2], data[3]])
    } else {
        None
    };
    if upstream.selector != expected_selector {
        return Err("upstream RLP selector disagreement".into());
    }
    Ok((to, hex(data), typ.into()))
}
fn hex(b: &[u8]) -> String {
    const H: &[u8] = b"0123456789abcdef";
    let mut s = String::with_capacity(b.len() * 2);
    for x in b {
        s.push(H[(x >> 4) as usize] as char);
        s.push(H[(x & 15) as usize] as char)
    }
    s
}
fn txs(raw: &[u8], depth: usize, out: &mut Vec<Vec<u8>>) -> Result<(), String> {
    if raw.is_empty() {
        return Err("empty L2 msg".into());
    }
    if depth > MAX_BATCH_DEPTH {
        return Err("batch nesting too deep".into());
    }
    match raw[0] {
        4 => {
            if raw.len() < 2 {
                return Err("empty signed tx".into());
            }
            out.push(raw[1..].to_vec())
        }
        3 => {
            let mut p = 1;
            while p < raw.len() {
                if p + 8 > raw.len() {
                    return Err("batch length truncated".into());
                }
                let n = be_len(&raw[p..p + 8])?;
                p += 8;
                let e = p.checked_add(n).ok_or("batch overflow")?;
                if e > raw.len() {
                    return Err("batch item truncated".into());
                }
                txs(&raw[p..e], depth + 1, out)?;
                p = e
            }
        }
        _ => {}
    }
    Ok(())
}
fn decode_frame(
    raw: &[u8],
    _registry: &Registry,
    _seen: &mut HashSet<String>,
    events: &mut Vec<Event>,
    tx_count: &mut u64,
    decode_errors: &mut u64,
    decode_error_types: &mut BTreeMap<String, u64>,
) -> Result<(), String> {
    let frame: Frame = serde_json::from_slice(raw).map_err(|e| format!("json: {e}"))?;
    if frame.version != Some(1) {
        return Err("unsupported/missing frame version".into());
    }
    let msgs = frame.messages.unwrap_or_default();
    for m in msgs {
        let b64 = m.message.and_then(|m| m.message).and_then(|p| p.l2_msg);
        if let Some(s) = b64 {
            let decoded = STANDARD.decode(&s).map_err(|e| format!("base64: {e}"))?;
            let mut raw_txs = Vec::new();
            if let Err(e) = txs(&decoded, 0, &mut raw_txs) {
                *decode_errors += 1;
                *decode_error_types.entry(e.clone()).or_insert(0) += 1;
                return Err(e);
            }
            let mut upstream_slices = Vec::new();
            feed::extract_signed_tx_slices(&decoded, 0, &mut upstream_slices);
            if upstream_slices
                .iter()
                .map(|x| x.to_vec())
                .collect::<Vec<_>>()
                != raw_txs
            {
                return Err("upstream feed extractor disagreement".into());
            }
            for tx in raw_txs {
                *tx_count += 1;
                let mut k = Keccak256::new();
                k.update(&tx);
                let hash = format!("0x{}", hex(&k.finalize()));
                let (to, data, _) = match tx_fields(&tx) {
                    Ok(v) => v,
                    Err(reason) => {
                        *decode_errors += 1;
                        *decode_error_types.entry(reason).or_insert(0) += 1;
                        continue;
                    }
                };
                let selector = if data.len() >= 8 {
                    format!("0x{}", &data[..8])
                } else {
                    format!("0x{data}")
                };
                {
                    let calldata = format!("0x{data}");
                    let calldata_bytes = hex_decode(&data)?;
                    let mut h = Sha256::new();
                    h.update(calldata_bytes);
                    let sh = hex(&h.finalize());
                    events.push(Event {
                        seq: m.sequence_number,
                        frame_ordinal: 0,
                        tx_hash: hash,
                        to,
                        selector,
                        calldata,
                        calldata_sha256: sh,
                        recv_monotonic_ns: 0,
                        decode_monotonic_ns: 0,
                        match_monotonic_ns: 0,
                        schedule_offset_ns: None,
                        schedule_lateness_ns: None,
                    });
                }
            }
        }
    }
    Ok(())
}
fn hex_decode(s: &str) -> Result<Vec<u8>, String> {
    if s.len() % 2 != 0 {
        return Err("odd hex".into());
    }
    let mut v = Vec::with_capacity(s.len() / 2);
    for p in (0..s.len()).step_by(2) {
        v.push(u8::from_str_radix(&s[p..p + 2], 16).map_err(|e| e.to_string())?)
    }
    Ok(v)
}
fn mono_ns() -> u64 {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    #[cfg(target_os = "macos")]
    let clock = libc::CLOCK_MONOTONIC_RAW;
    #[cfg(not(target_os = "macos"))]
    let clock = libc::CLOCK_MONOTONIC;
    unsafe {
        libc::clock_gettime(clock, &mut ts);
    }
    ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
}
fn lock_exclusive(path: &str) -> Result<File, Box<dyn std::error::Error>> {
    let f = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .mode(0o600)
        .open(path)?;
    if unsafe {
        libc::flock(
            std::os::fd::AsRawFd::as_raw_fd(&f),
            libc::LOCK_EX | libc::LOCK_NB,
        )
    } != 0
    {
        return Err(format!("sidecar lock is already held: {path}").into());
    }
    Ok(f)
}
fn send_record(s: &mut UnixStream, value: &serde_json::Value) -> io::Result<()> {
    let mut value = value.clone();
    value["protocol_version"] = serde_json::json!(1);
    serde_json::to_writer(&mut *s, &value)?;
    s.write_all(b"\n")?;
    s.flush()
}
struct ReplayInput {
    gz: GzDecoder<File>,
    offsets: Option<Vec<u64>>,
    index: usize,
    start: Instant,
}
enum FrameInput {
    Replay(ReplayInput),
    Feed(ws::WebSocket),
}
fn read_schedule(path: &str) -> Result<Vec<u64>, Box<dyn std::error::Error>> {
    use std::io::BufRead;
    let values: Vec<u64> = std::io::BufReader::new(File::open(path)?)
        .lines()
        .map(|line| {
            let row: serde_json::Value = serde_json::from_str(&line?)?;
            Ok(row["first_arrival_monotonic_ns"]
                .as_u64()
                .ok_or("missing first_arrival_monotonic_ns")?)
        })
        .collect::<Result<_, Box<dyn std::error::Error>>>()?;
    if values.windows(2).any(|x| x[1] < x[0]) {
        return Err("arrival schedule is not monotonic".into());
    }
    Ok(values)
}
impl FrameInput {
    fn next(
        &mut self,
    ) -> Result<
        Option<(Vec<u8>, u64, u64, u64, Option<u64>, Option<u64>)>,
        Box<dyn std::error::Error>,
    > {
        match self {
            FrameInput::Replay(input) => {
                let mut l = [0u8; 4];
                if input.gz.read(&mut l[..1])? == 0 {
                    if input
                        .offsets
                        .as_ref()
                        .is_some_and(|xs| xs.len() != input.index)
                    {
                        return Err("schedule rows do not match replay frames".into());
                    }
                    return Ok(None);
                }
                input.gz.read_exact(&mut l[1..])?;
                let n = u32::from_be_bytes(l) as usize;
                if n == 0 || n > MAX_FRAME {
                    return Err(format!("invalid frame length {n}").into());
                }
                let mut b = vec![0u8; n];
                input.gz.read_exact(&mut b)?;
                let mut offset = None;
                let mut lateness = None;
                if let Some(xs) = &input.offsets {
                    let original = *xs
                        .get(input.index)
                        .ok_or("schedule rows shorter than replay frames")?;
                    let rel = original.saturating_sub(xs[0]);
                    let target = input.start + std::time::Duration::from_nanos(rel);
                    std::thread::sleep(target.saturating_duration_since(Instant::now()));
                    lateness =
                        Some(Instant::now().saturating_duration_since(target).as_nanos() as u64);
                    offset = Some(rel);
                }
                input.index += 1;
                let recv = mono_ns();
                Ok(Some((b, wall_ns(), recv, mono_ns(), offset, lateness)))
            }
            FrameInput::Feed(ws) => loop {
                match ws.read_message()? {
                    ws::WsMessage::Text(s, m) => {
                        if s.len() > MAX_FRAME {
                            return Err("feed WebSocket message exceeds 16 MiB".into());
                        }
                        return Ok(Some((
                            s.into_bytes(),
                            m.recv_wall_ns,
                            m.recv_monotonic_ns,
                            m.decode_monotonic_ns,
                            None,
                            None,
                        )));
                    }
                    ws::WsMessage::Binary(b, m) => {
                        if b.len() > MAX_FRAME {
                            return Err("feed WebSocket message exceeds 16 MiB".into());
                        }
                        return Ok(Some((
                            b,
                            m.recv_wall_ns,
                            m.recv_monotonic_ns,
                            m.decode_monotonic_ns,
                            None,
                            None,
                        )));
                    }
                    ws::WsMessage::Ping(_) | ws::WsMessage::Pong(_) => continue,
                    ws::WsMessage::Close(_) => {
                        return Err("feed websocket closed unexpectedly".into())
                    }
                }
            },
        }
    }
}
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let cli: Vec<String> = std::env::args().skip(1).collect();
    let raw = if cli.first().map(String::as_str) == Some("--config") {
        std::fs::read_to_string(cli.get(1).ok_or("missing config path")?)?
    } else {
        cli.join(" ")
    };
    let a: Args = serde_json::from_str(&raw)?;
    if a.command == "feed" {
        let feed_url = if let Some(name) = a.feed_url_env.as_deref() {
            std::env::var(name)?
        } else {
            a.feed_url
                .clone()
                .ok_or("feed_url or feed_url_env required")?
        };
        let u = url::Url::parse(&feed_url)?;
        let mock = a.offline_mock == Some(true);
        let local = matches!(u.host_str(), Some("localhost" | "127.0.0.1" | "::1"));
        if a.lock_path.is_none() || a.socket_path.is_none() {
            return Err("feed mode requires sidecar socket and lock paths".into());
        }
        if mock && !local {
            return Err("offline_mock only permits loopback WS endpoints".into());
        }
        if !mock
            && (a.feed_url_env.is_none()
                || u.scheme() != "wss"
                || a.lock_path.as_deref() != Some("/home/ubuntu/ohio_research/liq-feed.lock"))
        {
            return Err("production feed requires wss and the unique Ohio liq-feed.lock".into());
        }
        if mock && u.scheme() != "ws" && u.scheme() != "wss" {
            return Err("offline mock requires ws(s)".into());
        }
    }
    if a.command != "replay" && a.command != "feed" {
        eprintln!("usage: r040-rust-feed {{\"command\":\"replay|feed\",\"input\":\"...raw.gz\",\"feed_url\":\"ws(s)://...\",\"registry\":\"...json\",\"output\":\"...json\",\"socket_path\":\"private.sock\",\"lock_path\":\"required-with-socket\"}}");
        std::process::exit(2);
    }
    let _lock = if let Some(fd) = a.lock_fd {
        if a.lock_path.is_none() || unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) } != 0 {
            return Err(
                "supervisor feed lock descriptor is invalid or not exclusively held".into(),
            );
        }
        None
    } else if let Some(path) = a.lock_path.as_deref() {
        Some(lock_exclusive(path)?)
    } else {
        None
    };
    let mut socket = if let Some(path) = a.socket_path.as_deref() {
        if a.lock_path.is_none() {
            return Err("socket mode requires an exclusive lock path".into());
        }
        let listener = UnixListener::bind(path)?;
        std::fs::set_permissions(path, std::os::unix::fs::PermissionsExt::from_mode(0o600))?;
        let (s, _) = listener.accept()?;
        s.set_write_timeout(Some(std::time::Duration::from_secs(2)))?;
        Some(s)
    } else {
        None
    };
    let start = Instant::now();
    let mut source = if a.command == "feed" {
        let mut roots = rustls::RootCertStore::empty();
        roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
        let tls = rustls::ClientConfig::builder_with_provider(std::sync::Arc::new(
            rustls::crypto::ring::default_provider(),
        ))
        .with_safe_default_protocol_versions()?
        .with_root_certificates(roots)
        .with_no_client_auth();
        FrameInput::Feed(ws::WebSocket::connect(
            &if let Some(name) = a.feed_url_env.as_deref() {
                std::env::var(name)?
            } else {
                a.feed_url
                    .clone()
                    .ok_or("feed_url or feed_url_env required")?
            },
            &[("Arbitrum-Feed-Client-Version", "2")],
            Some(std::sync::Arc::new(tls)),
            true,
        )?)
    } else {
        let offsets = if let Some(p) = a.schedule.as_deref() {
            Some(read_schedule(p)?)
        } else {
            None
        };
        FrameInput::Replay(ReplayInput {
            gz: GzDecoder::new(File::open(a.input.ok_or("missing input")?)?),
            offsets,
            index: 0,
            start: Instant::now(),
        })
    };
    let reg: Registry =
        serde_json::from_reader(File::open(a.registry.ok_or("missing registry")?)?)?;
    let mut frame_count = 0;
    let mut tx_count = 0;
    let mut errors = 0;
    let mut error_types = BTreeMap::new();
    let mut seen = HashSet::new();
    let mut events = Vec::new();
    let mut frame_metrics = Vec::new();
    let mut last_seq = None;
    loop {
        let Some((
            b,
            recv_wall,
            recv_ns,
            transport_decode_ns,
            schedule_offset_ns,
            schedule_lateness_ns,
        )) = source.next()?
        else {
            break;
        };
        if a.record_only == Some(true) {
            let decode_ns = mono_ns().max(transport_decode_ns);
            let parsed: Frame = serde_json::from_slice(&b)?;
            let msgs = parsed.messages.unwrap_or_default();
            if parsed.version != Some(1) {
                return Err("UNKNOWN: unsupported/missing frame version".into());
            }
            for m in msgs {
                if let Some(prev) = last_seq {
                    if m.sequence_number != prev + 1 {
                        return Err(format!(
                            "feed heartbeat sequence discontinuity {prev} -> {}",
                            m.sequence_number
                        )
                        .into());
                    }
                }
                last_seq = Some(m.sequence_number);
                if let Some(ref mut s) = socket {
                    send_record(
                        s,
                        &serde_json::json!({"kind":"heartbeat","seq":m.sequence_number,
                        "recv_wall_ns":recv_wall,"recv_monotonic_ns":recv_ns,"decode_monotonic_ns":decode_ns}),
                    )?;
                }
                for event in decode_record_message(m, recv_wall, recv_ns, decode_ns)? {
                    if let Some(ref mut s) = socket {
                        send_record(s, &serde_json::to_value(event)?)?;
                    }
                }
            }
            frame_count += 1;
            continue;
        }
        let first_event = events.len();
        decode_frame(
            &b,
            &reg,
            &mut seen,
            &mut events,
            &mut tx_count,
            &mut errors,
            &mut error_types,
        )?;
        let decode_ns = mono_ns().max(transport_decode_ns);
        let parsed: Frame = serde_json::from_slice(&b)?;
        let mut frame_last_seq = None;
        for m in parsed.messages.unwrap_or_default() {
            if let Some(prev) = last_seq {
                if m.sequence_number < prev {
                    return Err(
                        format!("sequence regression {prev} -> {}", m.sequence_number).into(),
                    );
                }
            }
            last_seq = Some(m.sequence_number);
            frame_last_seq = Some(m.sequence_number);
            if let Some(ref mut s) = socket {
                send_record(
                    s,
                    &serde_json::json!({"kind":"heartbeat","seq":m.sequence_number,"recv_monotonic_ns":recv_ns,"decode_monotonic_ns":decode_ns}),
                )?;
            }
        }
        let mut decoded_candidates: Vec<Event> = events.drain(first_event..).collect();
        let match_start = mono_ns();
        for mut e in decoded_candidates.drain(..) {
            let allowed = reg
                .trusted_router_selectors
                .get(&e.to)
                .map(|xs| xs.iter().any(|x| x.eq_ignore_ascii_case(&e.selector)))
                .unwrap_or(false);
            if allowed && seen.insert(e.tx_hash.clone()) {
                e.frame_ordinal = frame_count + 1;
                e.recv_monotonic_ns = recv_ns;
                e.decode_monotonic_ns = decode_ns;
                e.match_monotonic_ns = mono_ns();
                e.schedule_offset_ns = schedule_offset_ns;
                e.schedule_lateness_ns = schedule_lateness_ns;
                events.push(e);
            }
        }
        let match_ns = mono_ns().max(match_start);
        frame_metrics.push(FrameMetric {
            seq: frame_last_seq,
            recv_monotonic_ns: recv_ns,
            decode_monotonic_ns: decode_ns,
            match_monotonic_ns: match_ns,
            recv_to_match_ns: match_ns.saturating_sub(recv_ns),
            schedule_offset_ns,
            schedule_lateness_ns,
        });
        for e in &mut events[first_event..] {
            if let Some(ref mut s) = socket {
                let mut row = serde_json::to_value(&*e)?;
                row["kind"] = serde_json::json!("event");
                send_record(s, &row)?;
            }
        }
        frame_count += 1;
    }
    let d = ResultDoc {
        frame_count,
        tx_count,
        eligible_count: events.len(),
        unique_count: seen.len(),
        decode_errors: errors,
        decode_error_types: error_types,
        events,
        frame_metrics,
        elapsed_ns: start.elapsed().as_nanos(),
    };
    let summary = serde_json::json!({"frame_count":d.frame_count,"tx_count":d.tx_count,"eligible_count":d.eligible_count,"unique_count":d.unique_count,"decode_errors":d.decode_errors,"elapsed_ns":d.elapsed_ns});
    let out = serde_json::to_vec(&d)?;
    if a.command == "replay" {
        if let Some(ref mut s) = socket {
            send_record(
                s,
                &serde_json::json!({"kind":"end","frame_count":d.frame_count,"eligible_count":d.eligible_count}),
            )?;
        }
    }
    if let Some(p) = a.output {
        std::fs::write(p, out)?
    } else {
        println!("{}", String::from_utf8(out)?)
    }
    println!("{}", summary);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn canonical_single_byte_rlp() {
        assert_eq!(rlp_item(&[0x05], 0).unwrap(), (false, 0, 1));
    }
    #[test]
    fn rejects_noncanonical_short_string() {
        assert!(rlp_item(&[0x81, 0x05], 0).is_err());
    }
    #[test]
    fn rejects_truncated_rlp() {
        assert!(rlp_item(&[0xb8, 0x38], 0).is_err());
    }
    #[test]
    fn decodes_nested_batch() {
        let tx = vec![4, 0xc0];
        let mut batch = vec![3];
        batch.extend_from_slice(&(tx.len() as u64).to_be_bytes());
        batch.extend_from_slice(&tx);
        let mut out = Vec::new();
        txs(&batch, 0, &mut out).unwrap();
        assert_eq!(out, vec![vec![0xc0]]);
    }
}
