use serde::{self, Deserialize, Deserializer, Serialize, Serializer};

pub const TOPIC_V2_SYNC: &str =
    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1";
pub const TOPIC_V2_SWAP: &str =
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822";
pub const TOPIC_V3_SWAP: &str =
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67";
pub const TOPIC_V3_SWAP_VARIANT: &str =
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83";
pub const TOPIC_V4_SWAP: &str =
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f";

pub const COMPILED_TOPICS: [&str; 5] = [
    TOPIC_V2_SYNC,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_V3_SWAP_VARIANT,
    TOPIC_V4_SWAP,
];

pub const TOPIC_V3_MINT: &str =
    "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde";
pub const TOPIC_V3_BURN: &str =
    "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c";
pub const TOPIC_V4_MODIFY_LIQUIDITY: &str =
    "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec";
pub const TOPIC_RAMSES_V3_FEE_ADJUSTMENT: &str =
    "0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24";

pub const CORPUS_TOPICS: [&str; 9] = [
    TOPIC_V2_SYNC,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_V3_SWAP_VARIANT,
    TOPIC_V4_SWAP,
    TOPIC_V3_MINT,
    TOPIC_V3_BURN,
    TOPIC_V4_MODIFY_LIQUIDITY,
    TOPIC_RAMSES_V3_FEE_ADJUSTMENT,
];

#[inline(always)]
fn hex_val(b: u8) -> Result<u8, String> {
    match b {
        b'0'..=b'9' => Ok(b - b'0'),
        b'a'..=b'f' => Ok(b - b'a' + 10),
        b'A'..=b'F' => Ok(b - b'A' + 10),
        _ => Err(format!("invalid hex character: '{}'", b as char)),
    }
}

pub fn decode_hex_exact<const N: usize>(mut s: &str) -> Result<[u8; N], String> {
    if let Some(stripped) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
        s = stripped;
    }
    if s.len() != N * 2 {
        return Err(format!("expected {} hex chars, got {}", N * 2, s.len()));
    }
    let mut out = [0u8; N];
    let bytes = s.as_bytes();
    for i in 0..N {
        let hi = hex_val(bytes[i * 2])?;
        let lo = hex_val(bytes[i * 2 + 1])?;
        out[i] = (hi << 4) | lo;
    }
    Ok(out)
}

pub fn parse_hex_u64(mut s: &str) -> Result<u64, String> {
    if let Some(stripped) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
        s = stripped;
    }
    if s.is_empty() {
        return Ok(0);
    }
    u64::from_str_radix(s, 16).map_err(|e| e.to_string())
}

pub fn encode_hex_prefixed<const N: usize>(bytes: &[u8; N]) -> String {
    let mut buf = String::with_capacity(2 + N * 2);
    buf.push_str("0x");
    const HEX_CHARS: &[u8; 16] = b"0123456789abcdef";
    for &b in bytes.iter() {
        buf.push(HEX_CHARS[(b >> 4) as usize] as char);
        buf.push(HEX_CHARS[(b & 0x0f) as usize] as char);
    }
    buf
}

pub fn serialize_hex_32<S>(bytes: &[u8; 32], serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    serializer.serialize_str(&encode_hex_prefixed(bytes))
}

pub fn deserialize_hex_32<'de, D>(deserializer: D) -> Result<[u8; 32], D::Error>
where
    D: Deserializer<'de>,
{
    let s = String::deserialize(deserializer)?;
    decode_hex_exact::<32>(&s).map_err(serde::de::Error::custom)
}

pub fn serialize_hex_20<S>(bytes: &[u8; 20], serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    serializer.serialize_str(&encode_hex_prefixed(bytes))
}

pub fn deserialize_hex_20<'de, D>(deserializer: D) -> Result<[u8; 20], D::Error>
where
    D: Deserializer<'de>,
{
    let s = String::deserialize(deserializer)?;
    decode_hex_exact::<20>(&s).map_err(serde::de::Error::custom)
}

pub fn serialize_opt_hex_20<S>(opt: &Option<[u8; 20]>, serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    match opt {
        Some(bytes) => serializer.serialize_str(&encode_hex_prefixed(bytes)),
        None => serializer.serialize_none(),
    }
}

pub fn deserialize_opt_hex_20<'de, D>(deserializer: D) -> Result<Option<[u8; 20]>, D::Error>
where
    D: Deserializer<'de>,
{
    let opt = Option::<String>::deserialize(deserializer)?;
    match opt {
        Some(s) => decode_hex_exact::<20>(&s).map(Some).map_err(serde::de::Error::custom),
        None => Ok(None),
    }
}

pub fn serialize_opt_hex_4<S>(opt: &Option<[u8; 4]>, serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    match opt {
        Some(bytes) => serializer.serialize_str(&encode_hex_prefixed(bytes)),
        None => serializer.serialize_none(),
    }
}

pub fn deserialize_opt_hex_4<'de, D>(deserializer: D) -> Result<Option<[u8; 4]>, D::Error>
where
    D: Deserializer<'de>,
{
    let opt = Option::<String>::deserialize(deserializer)?;
    match opt {
        Some(s) => decode_hex_exact::<4>(&s).map(Some).map_err(serde::de::Error::custom),
        None => Ok(None),
    }
}

pub fn serialize_opt_hex_32<S>(opt: &Option<[u8; 32]>, serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    match opt {
        Some(bytes) => serializer.serialize_str(&encode_hex_prefixed(bytes)),
        None => serializer.serialize_none(),
    }
}

pub fn deserialize_opt_hex_32<'de, D>(deserializer: D) -> Result<Option<[u8; 32]>, D::Error>
where
    D: Deserializer<'de>,
{
    let opt = Option::<String>::deserialize(deserializer)?;
    match opt {
        Some(s) => decode_hex_exact::<32>(&s).map(Some).map_err(serde::de::Error::custom),
        None => Ok(None),
    }
}

pub fn serialize_vec_hex_32<S>(topics: &[[u8; 32]], serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    use serde::ser::SerializeSeq;
    let mut seq = serializer.serialize_seq(Some(topics.len()))?;
    for t in topics {
        seq.serialize_element(&encode_hex_prefixed(t))?;
    }
    seq.end()
}

pub fn deserialize_vec_hex_32<'de, D>(deserializer: D) -> Result<Vec<[u8; 32]>, D::Error>
where
    D: Deserializer<'de>,
{
    let strings = Vec::<String>::deserialize(deserializer)?;
    let mut out = Vec::with_capacity(strings.len());
    for s in strings {
        out.push(decode_hex_exact::<32>(&s).map_err(serde::de::Error::custom)?);
    }
    Ok(out)
}

pub fn encode_hex_bytes(bytes: &[u8]) -> String {
    let mut buf = String::with_capacity(2 + bytes.len() * 2);
    buf.push_str("0x");
    const HEX_CHARS: &[u8; 16] = b"0123456789abcdef";
    for &b in bytes.iter() {
        buf.push(HEX_CHARS[(b >> 4) as usize] as char);
        buf.push(HEX_CHARS[(b & 0x0f) as usize] as char);
    }
    buf
}

pub fn decode_hex_bytes(mut s: &str) -> Result<Vec<u8>, String> {
    if let Some(stripped) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
        s = stripped;
    }
    if s.len() & 1 != 0 {
        return Err(format!("odd hex string length: {}", s.len()));
    }
    let mut out = Vec::with_capacity(s.len() / 2);
    let bytes = s.as_bytes();
    for chunk in bytes.chunks_exact(2) {
        let hi = hex_val(chunk[0])?;
        let lo = hex_val(chunk[1])?;
        out.push((hi << 4) | lo);
    }
    Ok(out)
}

pub fn serialize_hex_bytes<S>(bytes: &[u8], serializer: S) -> Result<S::Ok, S::Error>
where
    S: Serializer,
{
    serializer.serialize_str(&encode_hex_bytes(bytes))
}

pub fn deserialize_hex_bytes<'de, D>(deserializer: D) -> Result<Vec<u8>, D::Error>
where
    D: Deserializer<'de>,
{
    let s = String::deserialize(deserializer)?;
    decode_hex_bytes(&s).map_err(serde::de::Error::custom)
}


pub fn truncate_snippet(s: &str, max_bytes: usize) -> String {
    if s.len() <= max_bytes {
        s.to_string()
    } else {
        let mut end = max_bytes;
        while !s.is_char_boundary(end) && end > 0 {
            end -= 1;
        }
        s[..end].to_string()
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NodeLogEvent {
    pub recv_ns: u64,
    pub parsed_ns: u64,
    pub block: u64,
    #[serde(
        serialize_with = "serialize_hex_32",
        deserialize_with = "deserialize_hex_32"
    )]
    pub tx_hash: [u8; 32],
    pub tx_index: u64,
    pub log_index: u64,
    #[serde(
        serialize_with = "serialize_hex_20",
        deserialize_with = "deserialize_hex_20"
    )]
    pub address: [u8; 20],
    #[serde(
        serialize_with = "serialize_hex_32",
        deserialize_with = "deserialize_hex_32"
    )]
    pub topic0: [u8; 32],
    pub removed: bool,
    pub data_len: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NodeFullLogEvent {
    pub recv_ns: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recv_wall_bits: Option<u64>,
    pub parsed_ns: u64,
    pub block: u64,
    #[serde(
        serialize_with = "serialize_hex_32",
        deserialize_with = "deserialize_hex_32"
    )]
    pub tx_hash: [u8; 32],
    pub tx_index: u64,
    pub log_index: u64,
    #[serde(
        serialize_with = "serialize_hex_20",
        deserialize_with = "deserialize_hex_20"
    )]
    pub address: [u8; 20],
    #[serde(
        serialize_with = "serialize_hex_32",
        deserialize_with = "deserialize_hex_32"
    )]
    pub topic0: [u8; 32],
    pub removed: bool,
    pub data_len: usize,
    #[serde(
        serialize_with = "serialize_vec_hex_32",
        deserialize_with = "deserialize_vec_hex_32"
    )]
    pub topics: Vec<[u8; 32]>,
    #[serde(
        serialize_with = "serialize_hex_bytes",
        deserialize_with = "deserialize_hex_bytes"
    )]
    pub data: Vec<u8>,
    #[serde(
        serialize_with = "serialize_opt_hex_32",
        deserialize_with = "deserialize_opt_hex_32",
        default,
        skip_serializing_if = "Option::is_none"
    )]
    pub block_hash: Option<[u8; 32]>,
}

pub type NodeFullLog = NodeFullLogEvent;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FeedMsgEvent {
    pub recv_ns: u64,
    pub parsed_ns: u64,
    pub seq: u64,
    pub n_msgs_in_frame: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub frame_compressed_bytes: Option<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FeedTxEvent {
    pub seq: u64,
    pub recv_ns: u64,
    pub decoded_ns: u64,
    #[serde(
        serialize_with = "serialize_hex_32",
        deserialize_with = "deserialize_hex_32"
    )]
    pub tx_hash: [u8; 32],
    pub tx_type: u8,
    #[serde(
        serialize_with = "serialize_opt_hex_20",
        deserialize_with = "deserialize_opt_hex_20",
        default
    )]
    pub to: Option<[u8; 20]>,
    #[serde(
        serialize_with = "serialize_opt_hex_4",
        deserialize_with = "deserialize_opt_hex_4",
        default
    )]
    pub selector: Option<[u8; 4]>,
    pub idx_in_block: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub nonce: Option<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NodeHead0Event {
    pub block: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recv_ns: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub head_hash: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parent_hash: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReconnectEvent {
    pub src: String,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ParseErrorEvent {
    pub src: String,
    pub recv_ns: u64,
    pub snippet: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(tag = "kind")]
pub enum HotpathEvent {
    #[serde(rename = "node_log")]
    NodeLog(NodeLogEvent),
    #[serde(rename = "node_full_log")]
    NodeFullLog(NodeFullLogEvent),
    #[serde(rename = "feed_msg")]
    FeedMsg(FeedMsgEvent),
    #[serde(rename = "feed_tx")]
    FeedTx(FeedTxEvent),
    #[serde(rename = "node_head0")]
    NodeHead0(NodeHead0Event),
    #[serde(rename = "reconnect")]
    Reconnect(ReconnectEvent),
    #[serde(rename = "parse_error")]
    ParseError(ParseErrorEvent),
}

// Decode tagged payloads through serde_json::Value. This keeps event JSON compatible while
// avoiding serde's buffered-number representation when arbitrary_precision is unified by a
// downstream crate such as rh_engine.
#[derive(Deserialize)]
#[serde(tag = "kind")]
enum HotpathEventRepr {
    #[serde(rename = "node_log")]
    NodeLog(NodeLogEvent),
    #[serde(rename = "node_full_log")]
    NodeFullLog(NodeFullLogEvent),
    #[serde(rename = "feed_msg")]
    FeedMsg(FeedMsgEvent),
    #[serde(rename = "feed_tx")]
    FeedTx(FeedTxEvent),
    #[serde(rename = "node_head0")]
    NodeHead0(NodeHead0Event),
    #[serde(rename = "reconnect")]
    Reconnect(ReconnectEvent),
    #[serde(rename = "parse_error")]
    ParseError(ParseErrorEvent),
}

impl<'de> Deserialize<'de> for HotpathEvent {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: Deserializer<'de>,
    {
        let value = <serde_json::Value as Deserialize>::deserialize(deserializer)?;
        let repr: HotpathEventRepr =
            serde_json::from_value(value).map_err(serde::de::Error::custom)?;
        Ok(match repr {
            HotpathEventRepr::NodeLog(v) => Self::NodeLog(v),
            HotpathEventRepr::NodeFullLog(v) => Self::NodeFullLog(v),
            HotpathEventRepr::FeedMsg(v) => Self::FeedMsg(v),
            HotpathEventRepr::FeedTx(v) => Self::FeedTx(v),
            HotpathEventRepr::NodeHead0(v) => Self::NodeHead0(v),
            HotpathEventRepr::Reconnect(v) => Self::Reconnect(v),
            HotpathEventRepr::ParseError(v) => Self::ParseError(v),
        })
    }
}

impl HotpathEvent {
    pub fn reconnect(src: impl Into<String>, reason: impl Into<String>) -> Self {
        HotpathEvent::Reconnect(ReconnectEvent {
            src: src.into(),
            reason: reason.into(),
        })
    }

    pub fn parse_error(src: impl Into<String>, recv_ns: u64, snippet: impl Into<String>) -> Self {
        HotpathEvent::ParseError(ParseErrorEvent {
            src: src.into(),
            recv_ns,
            snippet: snippet.into(),
        })
    }

    pub fn node_head0(block: u64) -> Self {
        HotpathEvent::NodeHead0(NodeHead0Event { block, recv_ns: None, source: None, head_hash: None, parent_hash: None })
    }

    pub fn node_head0_observed(block: u64, recv_ns: u64, source: impl Into<String>) -> Self {
        HotpathEvent::NodeHead0(NodeHead0Event { block, recv_ns: Some(recv_ns), source: Some(source.into()), head_hash: None, parent_hash: None })
    }

    pub fn node_head0_with_proof(
        block: u64,
        recv_ns: u64,
        source: impl Into<String>,
        head_hash: String,
        parent_hash: String,
    ) -> Self {
        HotpathEvent::NodeHead0(NodeHead0Event {
            block,
            recv_ns: Some(recv_ns),
            source: Some(source.into()),
            head_hash: Some(head_hash),
            parent_hash: Some(parent_hash),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn legacy_head_event_keeps_optional_proof_fields_omitted() {
        let json = serde_json::to_string(&HotpathEvent::node_head0(7)).unwrap();
        assert_eq!(json, r#"{"kind":"node_head0","block":7}"#);
        let decoded: HotpathEvent = serde_json::from_str(&json).unwrap();
        assert_eq!(decoded, HotpathEvent::node_head0(7));
    }

    #[test]
    fn test_tagged_event_deserializes_with_arbitrary_precision_numbers() {
        let json = r#"{"kind":"parse_error","src":"ws","recv_ns":1791288288264690000,"snippet":"bad frame"}"#;
        let decoded: HotpathEvent = serde_json::from_str(json).unwrap();
        assert_eq!(
            decoded,
            HotpathEvent::ParseError(ParseErrorEvent {
                src: "ws".to_string(),
                recv_ns: 1_791_288_288_264_690_000,
                snippet: "bad frame".to_string(),
            })
        );
    }

    #[test]
    fn test_event_serde_node_log() {
        let ev = HotpathEvent::NodeLog(NodeLogEvent {
            recv_ns: 123456789,
            parsed_ns: 123457000,
            block: 26000000,
            tx_hash: [0xaa; 32],
            tx_index: 2,
            log_index: 5,
            address: [0xbb; 20],
            topic0: [0xcc; 32],
            removed: false,
            data_len: 64,
        });

        let json = serde_json::to_string(&ev).unwrap();
        assert!(json.contains(r#""kind":"node_log""#));
        assert!(json.contains(r#""block":26000000"#));
        assert!(json.contains("0xaaaaaaaa"));

        let de: HotpathEvent = serde_json::from_str(&json).unwrap();
        assert_eq!(ev, de);
    }

    #[test]
    fn test_event_serde_node_full_log() {
        let ev = HotpathEvent::NodeFullLog(NodeFullLogEvent {
            recv_ns: 123456789,
            recv_wall_bits: Some(1700000000.0f64.to_bits()),
            parsed_ns: 123457000,
            block: 26000000,
            tx_hash: [0xaa; 32],
            tx_index: 2,
            log_index: 5,
            address: [0xbb; 20],
            topic0: [0xcc; 32],
            removed: false,
            data_len: 4,
            topics: vec![[0xcc; 32], [0xdd; 32]],
            data: vec![0x12, 0x34, 0x56, 0x78],
            block_hash: Some([0xee; 32]),
        });

        let json = serde_json::to_string(&ev).unwrap();
        assert!(json.contains(r#""kind":"node_full_log""#));
        assert!(json.contains(r#""block":26000000"#));
        assert!(json.contains("0x12345678"));
        assert!(json.contains("0xeeeeeeee"));

        let de: HotpathEvent = serde_json::from_str(&json).unwrap();
        assert_eq!(ev, de);
    }

    #[test]
    fn test_event_serde_feed_msg() {
        let ev = HotpathEvent::FeedMsg(FeedMsgEvent {
            recv_ns: 100,
            parsed_ns: 200,
            seq: 72896478,
            n_msgs_in_frame: 1,
            frame_compressed_bytes: None,
        });
        let json = serde_json::to_string(&ev).unwrap();
        assert!(json.contains(r#""kind":"feed_msg""#));
        assert!(json.contains(r#""seq":72896478"#));

        let de: HotpathEvent = serde_json::from_str(&json).unwrap();
        assert_eq!(ev, de);

        let ev_comp = HotpathEvent::FeedMsg(FeedMsgEvent {
            recv_ns: 100,
            parsed_ns: 200,
            seq: 72896478,
            n_msgs_in_frame: 1,
            frame_compressed_bytes: Some(512),
        });
        let json_comp = serde_json::to_string(&ev_comp).unwrap();
        assert!(json_comp.contains(r#""frame_compressed_bytes":512"#));
        let de_comp: HotpathEvent = serde_json::from_str(&json_comp).unwrap();
        assert_eq!(ev_comp, de_comp);
    }

    #[test]
    fn test_event_serde_reconnect_and_parse_error() {
        let ev = HotpathEvent::reconnect("node", "timeout");
        let json = serde_json::to_string(&ev).unwrap();
        assert!(json.contains(r#""kind":"reconnect""#));
        assert!(json.contains(r#""src":"node""#));

        let err = HotpathEvent::parse_error("feed", 100, "bad json");
        let json2 = serde_json::to_string(&err).unwrap();
        assert!(json2.contains(r#""kind":"parse_error""#));
        assert!(json2.contains(r#""snippet":"bad json""#));
    }

    #[test]
    fn test_event_serde_feed_tx() {
        let ev = HotpathEvent::FeedTx(FeedTxEvent {
            seq: 72896474,
            recv_ns: 1000,
            decoded_ns: 1500,
            tx_hash: [0x55; 32],
            tx_type: 2,
            to: Some([0x66; 20]),
            selector: Some([0x12, 0x34, 0x56, 0x78]),
            idx_in_block: 3,
            nonce: Some(10),
        });
        let json = serde_json::to_string(&ev).unwrap();
        assert!(json.contains(r#""kind":"feed_tx""#));
        assert!(json.contains(r#""seq":72896474"#));
        assert!(json.contains(r#""tx_type":2"#));
        assert!(json.contains(r#""idx_in_block":3"#));
        assert!(json.contains("0x55555555"));
        assert!(json.contains("0x66666666"));
        assert!(json.contains("0x12345678"));

        let de: HotpathEvent = serde_json::from_str(&json).unwrap();
        assert_eq!(ev, de);

        // Test with None for to, selector, nonce
        let ev_none = HotpathEvent::FeedTx(FeedTxEvent {
            seq: 72896474,
            recv_ns: 1000,
            decoded_ns: 1500,
            tx_hash: [0x55; 32],
            tx_type: 0x64,
            to: None,
            selector: None,
            idx_in_block: 0,
            nonce: None,
        });
        let json_none = serde_json::to_string(&ev_none).unwrap();
        assert!(json_none.contains(r#""to":null"#));
        assert!(json_none.contains(r#""selector":null"#));
        let de_none: HotpathEvent = serde_json::from_str(&json_none).unwrap();
        assert_eq!(ev_none, de_none);
    }

    #[test]
    fn test_corpus_topics_match_python_capture_script() {
        let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
        let py_path = manifest_dir
            .parent()
            .unwrap()
            .join("tools/hotpath_oracle/capture_corpus.py");
        let content = std::fs::read_to_string(&py_path)
            .unwrap_or_else(|e| panic!("failed to read {}: {}", py_path.display(), e));

        // Parse TOPIC_* definitions and CORPUS_TOPICS list
        let mut topic_defs = std::collections::HashMap::new();
        let mut in_topics_list = false;
        let mut py_topic_names = Vec::new();

        for line in content.lines() {
            let trimmed = line.trim();
            if trimmed.starts_with("TOPIC_") && trimmed.contains(" = ") {
                let parts: Vec<&str> = trimmed.split(" = ").collect();
                if parts.len() == 2 {
                    let name = parts[0].trim();
                    let val = parts[1].trim().trim_matches('"');
                    topic_defs.insert(name.to_string(), val.to_string());
                }
            } else if trimmed.starts_with("CORPUS_TOPICS:") || trimmed.starts_with("CORPUS_TOPICS =") {
                in_topics_list = true;
            } else if in_topics_list {
                if trimmed.starts_with(']') {
                    in_topics_list = false;
                } else {
                    let name = trimmed.trim_end_matches(',').trim();
                    if !name.is_empty() {
                        py_topic_names.push(name.to_string());
                    }
                }
            }
        }

        assert_eq!(py_topic_names.len(), 9);
        let py_resolved_topics: Vec<&str> = py_topic_names
            .iter()
            .map(|name| {
                topic_defs
                    .get(name)
                    .map(|s| s.as_str())
                    .unwrap_or_else(|| panic!("unknown topic constant: {}", name))
            })
            .collect();

        assert_eq!(CORPUS_TOPICS.len(), 9);
        assert_eq!(&CORPUS_TOPICS[..], &py_resolved_topics[..]);
    }
}
