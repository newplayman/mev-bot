use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fmt;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OutcomeResult {
    Success,
    Revert,
    NotIncluded,
    ExpiredUnknown,
    SkippedOnchain,
}

impl OutcomeResult {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Success => "success",
            Self::Revert => "revert",
            Self::NotIncluded => "not_included",
            Self::ExpiredUnknown => "expired_unknown",
            Self::SkippedOnchain => "skipped_onchain",
        }
    }
}

// ============================================================================
// Inbound Messages (Python -> Rust)
// ============================================================================

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GrantLease {
    pub seq: u64,
    pub ts_ms: u64,
    pub lease_id: String,
    pub max_orders: u32,
    pub max_spend_wei: u128,
    pub max_gas_wei_per_order: u128,
    pub ttl_s: u64,
    pub nonce_expected: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RevokeLease {
    pub seq: u64,
    pub ts_ms: u64,
    pub lease_id: String,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Heartbeat {
    pub seq: u64,
    pub ts_ms: u64,
    pub governor_ok: bool,
    pub daily_remaining_wei: u128,
    /// `None` = "no-lease heartbeat" (bridge sent `lease_id` null or omitted it): refreshes the
    /// heartbeat clock and applies governor_ok, but associates with no lease (no TTL refresh).
    pub lease_id: Option<String>,
    pub lease_ttl_refreshed: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutcomeAck {
    pub seq: u64,
    pub ts_ms: u64,
    pub order_id: String,
    pub governor_ok: bool,
    pub lease_remaining_orders: u32,
    pub lease_remaining_wei: u128,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum InboundMessage {
    GrantLease(GrantLease),
    RevokeLease(RevokeLease),
    Heartbeat(Heartbeat),
    OutcomeAck(OutcomeAck),
}

// ============================================================================
// Outbound Messages (Rust -> Python)
// ============================================================================

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrderSent {
    #[serde(rename = "type")]
    pub msg_type: String,
    pub seq: u64,
    pub ts_ms: u64,
    pub order_id: String,
    pub lease_id: String,
    pub nonce: u64,
    pub tx_hash: String,
    pub worst_case_wei: u128,
    pub quote_block: u64,
    pub head_block_at_send: u64,
    pub journal_seq: u64,
    pub t_int_ns: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub classification: Option<String>,
}

/// Durable pre-send dedup ticket payload stored in presend_intent.bin.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DedupTicketRecord {
    pub order_id: String,
    pub pool_a: String,
    pub pool_b: String,
    pub fee: u64,
    pub fingerprint: String,
    pub block: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum IntentClassification {
    #[serde(rename = "mined-success")]
    MinedSuccess,
    #[serde(rename = "mined-revert")]
    MinedRevert,
    #[serde(rename = "pending-in-mempool")]
    PendingInMempool,
    #[serde(rename = "dropped")]
    Dropped,
    #[serde(rename = "unknown")]
    Unknown,
}

impl IntentClassification {
    pub fn as_str(&self) -> &'static str {
        match self {
            IntentClassification::MinedSuccess => "mined-success",
            IntentClassification::MinedRevert => "mined-revert",
            IntentClassification::PendingInMempool => "pending-in-mempool",
            IntentClassification::Dropped => "dropped",
            IntentClassification::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TokenDelta {
    pub token: String,
    pub holder: String,
    pub amount: String,
}

impl TokenDelta {
    /// Validates whether the token address follows Ethereum standard: 0x-prefixed 40-character hex string.
    pub fn validate_token_address(token: &str) -> bool {
        if token.len() != 42 || !token.starts_with("0x") {
            return false;
        }
        token[2..].chars().all(|c| c.is_ascii_hexdigit())
    }

    /// Checks if this TokenDelta contains a valid token address.
    pub fn is_valid_token(&self) -> bool {
        Self::validate_token_address(&self.token)
    }

    /// Validates TokenDelta fields, ensuring token is a valid 0x + 40-hex string.
    pub fn validate(&self) -> Result<(), &'static str> {
        if !self.is_valid_token() {
            return Err("TokenDelta token must be 0x-prefixed 40-character hex string");
        }
        Ok(())
    }

    pub fn new(token: impl Into<String>, holder: impl Into<String>, amount: impl Into<String>) -> Self {
        Self {
            token: token.into(),
            holder: holder.into(),
            amount: amount.into(),
        }
    }

    pub fn try_new(
        token: impl Into<String>,
        holder: impl Into<String>,
        amount: impl Into<String>,
    ) -> Result<Self, &'static str> {
        let delta = Self::new(token, holder, amount);
        delta.validate()?;
        Ok(delta)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrderOutcome {
    #[serde(rename = "type")]
    pub msg_type: String,
    pub seq: u64,
    pub ts_ms: u64,
    pub order_id: String,
    pub tx_hash: String,
    pub result: OutcomeResult,
    pub gas_spent_wei: u128,
    pub block: Option<u64>,
    pub receipt_status: Option<u64>,
    pub token_deltas: Vec<TokenDelta>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Hello {
    #[serde(rename = "type")]
    pub msg_type: String,
    pub seq: u64,
    pub ts_ms: u64,
    pub instance_id: String,
    pub version: String,
    pub mode: String,
    pub address: String,
    pub executor: String,
    pub state_flock_held: bool,
    pub armed: bool,
    pub local_nonce: u64,
    pub open_orders: Vec<OrderSent>,
    /// Protocol v0.3.1 additive extension list (version stays "0.3").
    pub ext: Vec<String>,
    /// Original `order_outcome` lines (byte-identical) the bridge has not ACKed yet.
    pub unacked_outcomes: Vec<RawJson>,
}

/// A pre-serialized JSON value embedded verbatim (byte-identical) into an outer message.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RawJson(pub String);

impl Serialize for RawJson {
    fn serialize<S: serde::Serializer>(&self, ser: S) -> Result<S::Ok, S::Error> {
        let raw = serde_json::value::RawValue::from_string(self.0.clone()).map_err(serde::ser::Error::custom)?;
        raw.serialize(ser)
    }
}

impl<'de> Deserialize<'de> for RawJson {
    fn deserialize<D: serde::Deserializer<'de>>(de: D) -> Result<Self, D::Error> {
        let raw = Box::<serde_json::value::RawValue>::deserialize(de)?;
        Ok(RawJson(raw.get().to_string()))
    }
}

/// The only protocol extension rh_ctl advertises in `hello.ext` (v0.3.1).
pub const EXT_UNACKED_OUTCOMES: &str = "unacked_outcomes";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LeaseAck {
    #[serde(rename = "type")]
    pub msg_type: String,
    pub seq: u64,
    pub ts_ms: u64,
    pub lease_id: Option<String>,
    pub orders_left: u32,
    pub spend_left_wei: u128,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OutboundRefused {
    #[serde(rename = "type")]
    pub msg_type: String,
    pub seq: u64,
    pub ts_ms: u64,
    pub order_id: String,
    pub reason: String,
    pub quote_block: u64,
    pub head_block: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Halted {
    #[serde(rename = "type")]
    pub msg_type: String,
    pub seq: u64,
    pub ts_ms: u64,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(untagged)]
pub enum OutboundMessage {
    Hello(Hello),
    LeaseAck(LeaseAck),
    OrderSent(OrderSent),
    OrderOutcome(OrderOutcome),
    Refused(OutboundRefused),
    Halted(Halted),
}

// ============================================================================
// Strict Parser Implementation
// ============================================================================

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ParseError {
    MalformedJson(String),
    NotAnObject,
    MissingField(&'static str),
    MalformedNumber(&'static str),
    InvalidType(&'static str),
    ValueOutOfRange(&'static str),
}

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::MalformedJson(e) => write!(f, "malformed JSON: {}", e),
            Self::NotAnObject => write!(f, "JSON is not an object"),
            Self::MissingField(field) => write!(f, "missing required field: {}", field),
            Self::MalformedNumber(field) => write!(f, "malformed number in field: {}", field),
            Self::InvalidType(field) => write!(f, "invalid type in field: {}", field),
            Self::ValueOutOfRange(field) => write!(f, "value out of range in field: {}", field),
        }
    }
}

impl std::error::Error for ParseError {}

fn get_u64(map: &serde_json::Map<String, serde_json::Value>, key: &'static str) -> Result<u64, ParseError> {
    let val = map.get(key).ok_or(ParseError::MissingField(key))?;
    if let Some(n) = val.as_u64() {
        Ok(n)
    } else {
        Err(ParseError::MalformedNumber(key))
    }
}

fn get_u32(map: &serde_json::Map<String, serde_json::Value>, key: &'static str) -> Result<u32, ParseError> {
    let val = map.get(key).ok_or(ParseError::MissingField(key))?;
    if let Some(n) = val.as_u64() {
        if n <= u32::MAX as u64 {
            Ok(n as u32)
        } else {
            Err(ParseError::ValueOutOfRange(key))
        }
    } else {
        Err(ParseError::MalformedNumber(key))
    }
}

fn get_u128(map: &serde_json::Map<String, serde_json::Value>, key: &'static str) -> Result<u128, ParseError> {
    let val = map.get(key).ok_or(ParseError::MissingField(key))?;
    if let Some(n) = val.as_u64() {
        Ok(n as u128)
    } else if let Some(s) = val.as_str() {
        s.parse::<u128>().map_err(|_| ParseError::MalformedNumber(key))
    } else {
        Err(ParseError::MalformedNumber(key))
    }
}

fn get_string(map: &serde_json::Map<String, serde_json::Value>, key: &'static str) -> Result<String, ParseError> {
    let val = map.get(key).ok_or(ParseError::MissingField(key))?;
    if let Some(s) = val.as_str() {
        Ok(s.to_string())
    } else {
        Err(ParseError::InvalidType(key))
    }
}

/// F2: `lease_id` may be absent or JSON null (no-lease heartbeat); a present non-string is still an error.
fn get_opt_string(map: &serde_json::Map<String, serde_json::Value>, key: &'static str) -> Result<Option<String>, ParseError> {
    match map.get(key) {
        None | Some(serde_json::Value::Null) => Ok(None),
        Some(v) => match v.as_str() {
            Some(s) => Ok(Some(s.to_string())),
            None => Err(ParseError::InvalidType(key)),
        },
    }
}

fn get_bool(map: &serde_json::Map<String, serde_json::Value>, key: &'static str) -> Result<bool, ParseError> {
    let val = map.get(key).ok_or(ParseError::MissingField(key))?;
    if let Some(b) = val.as_bool() {
        Ok(b)
    } else {
        Err(ParseError::InvalidType(key))
    }
}

/// Parses an inbound line with strict parsing rules:
/// - Unknown type -> returns Ok(None) (logged & ignored)
/// - Unknown field -> returns Ok(None) (logged & ignored)
/// - Malformed numbers / JSON -> returns Err(ParseError) (rejected)
/// - Never panics.
pub fn parse_inbound_line(line: &str) -> Result<Option<InboundMessage>, ParseError> {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }

    let val: serde_json::Value = serde_json::from_str(trimmed)
        .map_err(|e| ParseError::MalformedJson(e.to_string()))?;

    let map = match val.as_object() {
        Some(m) => m,
        None => return Err(ParseError::NotAnObject),
    };

    let msg_type = match map.get("type") {
        Some(serde_json::Value::String(s)) => s.as_str(),
        Some(_) => return Err(ParseError::InvalidType("type")),
        None => return Err(ParseError::MissingField("type")),
    };

    let seq = get_u64(map, "seq")?;
    let ts_ms = get_u64(map, "ts_ms")?;

    match msg_type {
        "grant_lease" => {
            let allowed: HashSet<&'static str> = [
                "type",
                "seq",
                "ts_ms",
                "lease_id",
                "max_orders",
                "max_spend_wei",
                "max_gas_wei_per_order",
                "ttl_s",
                "nonce_expected",
            ]
            .into_iter()
            .collect();

            for k in map.keys() {
                if !allowed.contains(k.as_str()) {
                    // Unknown field -> ignore message per spec
                    return Ok(None);
                }
            }

            let lease_id = get_string(map, "lease_id")?;
            let max_orders = get_u32(map, "max_orders")?;
            if max_orders > 3 {
                return Err(ParseError::ValueOutOfRange("max_orders must be <= 3"));
            }
            let max_spend_wei = get_u128(map, "max_spend_wei")?;
            let max_gas_wei_per_order = get_u128(map, "max_gas_wei_per_order")?;
            let ttl_s = get_u64(map, "ttl_s").unwrap_or(60);
            let nonce_expected = get_u64(map, "nonce_expected")?;

            Ok(Some(InboundMessage::GrantLease(GrantLease {
                seq,
                ts_ms,
                lease_id,
                max_orders,
                max_spend_wei,
                max_gas_wei_per_order,
                ttl_s,
                nonce_expected,
            })))
        }
        "revoke_lease" => {
            let allowed: HashSet<&'static str> = ["type", "seq", "ts_ms", "lease_id", "reason"]
                .into_iter()
                .collect();

            for k in map.keys() {
                if !allowed.contains(k.as_str()) {
                    return Ok(None);
                }
            }

            let lease_id = get_string(map, "lease_id")?;
            let reason = get_string(map, "reason")?;

            Ok(Some(InboundMessage::RevokeLease(RevokeLease {
                seq,
                ts_ms,
                lease_id,
                reason,
            })))
        }
        "heartbeat" => {
            let allowed: HashSet<&'static str> = [
                "type",
                "seq",
                "ts_ms",
                "governor_ok",
                "daily_remaining_wei",
                "lease_id",
                "lease_ttl_refreshed",
            ]
            .into_iter()
            .collect();

            for k in map.keys() {
                if !allowed.contains(k.as_str()) {
                    return Ok(None);
                }
            }

            let governor_ok = get_bool(map, "governor_ok")?;
            let daily_remaining_wei = get_u128(map, "daily_remaining_wei")?;
            let lease_id = get_opt_string(map, "lease_id")?;
            let lease_ttl_refreshed = get_bool(map, "lease_ttl_refreshed")?;

            Ok(Some(InboundMessage::Heartbeat(Heartbeat {
                seq,
                ts_ms,
                governor_ok,
                daily_remaining_wei,
                lease_id,
                lease_ttl_refreshed,
            })))
        }
        "outcome_ack" => {
            let allowed: HashSet<&'static str> = [
                "type",
                "seq",
                "ts_ms",
                "order_id",
                "governor_ok",
                "lease_remaining_orders",
                "lease_remaining_wei",
            ]
            .into_iter()
            .collect();

            for k in map.keys() {
                if !allowed.contains(k.as_str()) {
                    return Ok(None);
                }
            }

            let order_id = get_string(map, "order_id")?;
            let governor_ok = get_bool(map, "governor_ok")?;
            let lease_remaining_orders = get_u32(map, "lease_remaining_orders")?;
            let lease_remaining_wei = get_u128(map, "lease_remaining_wei")?;

            Ok(Some(InboundMessage::OutcomeAck(OutcomeAck {
                seq,
                ts_ms,
                order_id,
                governor_ok,
                lease_remaining_orders,
                lease_remaining_wei,
            })))
        }
        _ => {
            // Unknown message type -> ignore per spec
            Ok(None)
        }
    }
}
