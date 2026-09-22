use crate::{AtsError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Anchor {
    pub chain_id: u64,
    pub block_number: u64,
    pub block_hash: String,
    pub complete_prefix: bool,
}

impl Anchor {
    pub fn validate(&self) -> Result<()> {
        if self.chain_id != 4663 || !hex_bytes(&self.block_hash, 32) || !self.complete_prefix {
            return Err(AtsError::StateMismatch);
        }
        Ok(())
    }

    pub fn anchor_id(&self) -> String {
        format!(
            "{}:{}:{}",
            self.chain_id,
            self.block_number,
            self.block_hash.to_ascii_lowercase()
        )
    }
}

#[derive(Clone, Debug)]
pub struct ReadRequest {
    pub method: &'static str,
    pub params: Value,
    pub anchor: Option<Anchor>,
    pub capability: &'static str,
    pub verification: bool,
}

fn hex_bytes(s: &str, bytes: usize) -> bool {
    s.starts_with("0x") && s.len() == 2 + bytes * 2 && s[2..].bytes().all(|x| x.is_ascii_hexdigit())
}

impl ReadRequest {
    pub fn identity() -> Self {
        Self {
            method: "eth_chainId",
            params: json!([]),
            anchor: None,
            capability: "identity",
            verification: false,
        }
    }

    pub fn block_number() -> Self {
        Self {
            method: "eth_blockNumber",
            params: json!([]),
            anchor: None,
            capability: "block_number",
            verification: false,
        }
    }

    pub fn block_at(anchor: Anchor, verification: bool) -> Result<Self> {
        anchor.validate()?;
        Ok(Self {
            method: "eth_getBlockByHash",
            params: json!([anchor.block_hash, false]),
            anchor: Some(anchor),
            capability: "block_by_hash",
            verification,
        })
    }

    pub fn call_at(
        anchor: Anchor,
        to: &str,
        data: &str,
        from: &str,
        verification: bool,
    ) -> Result<Self> {
        anchor.validate()?;
        if !hex_bytes(to, 20)
            || !hex_bytes(from, 20)
            || !data.starts_with("0x")
            || data.len() % 2 != 0
            || data.len() > 262_146
            || !data[2..].bytes().all(|x| x.is_ascii_hexdigit())
        {
            return Err(AtsError::Config("CALL_CONTEXT"));
        }
        Ok(Self {
            method: "eth_call",
            params: json!([
                {"to":to,"data":data,"from":from},
                {"blockHash":anchor.block_hash,"requireCanonical":true}
            ]),
            anchor: Some(anchor),
            capability: "archive_eip1898",
            verification,
        })
    }

    pub fn logs_by_hash(
        anchor: Anchor,
        address: Option<&str>,
        topics: &[String],
        verification: bool,
    ) -> Result<Self> {
        anchor.validate()?;
        let mut filter = serde_json::Map::new();
        filter.insert("blockHash".into(), json!(anchor.block_hash.to_lowercase()));
        if let Some(addr) = address {
            if !hex_bytes(addr, 20) {
                return Err(AtsError::Config("INVALID_LOG_ADDRESS"));
            }
            filter.insert("address".into(), json!(addr));
        }
        if !topics.is_empty() {
            for t in topics {
                if !hex_bytes(t, 32) {
                    return Err(AtsError::Config("INVALID_LOG_TOPIC"));
                }
            }
            filter.insert("topics".into(), json!(topics));
        }
        Ok(Self {
            method: "eth_getLogs",
            params: json!([filter]),
            anchor: Some(anchor),
            capability: "logs",
            verification,
        })
    }

    pub fn logs_range(
        from_block: u64,
        to_block: u64,
        address: Option<&str>,
        topics: &[String],
        max_blocks: u64,
        verification: bool,
    ) -> Result<Self> {
        if to_block < from_block {
            return Err(AtsError::Config("LOG_WINDOW_REVERSED"));
        }
        let span = to_block - from_block + 1;
        if span > max_blocks || span == 0 {
            return Err(AtsError::Config("LOG_WINDOW_TOO_LARGE"));
        }
        let mut filter = serde_json::Map::new();
        filter.insert("fromBlock".into(), json!(format!("0x{:x}", from_block)));
        filter.insert("toBlock".into(), json!(format!("0x{:x}", to_block)));
        if let Some(addr) = address {
            if !hex_bytes(addr, 20) {
                return Err(AtsError::Config("INVALID_LOG_ADDRESS"));
            }
            filter.insert("address".into(), json!(addr));
        }
        if !topics.is_empty() {
            for t in topics {
                if !hex_bytes(t, 32) {
                    return Err(AtsError::Config("INVALID_LOG_TOPIC"));
                }
            }
            filter.insert("topics".into(), json!(topics));
        }
        Ok(Self {
            method: "eth_getLogs",
            params: json!([filter]),
            anchor: None,
            capability: "logs",
            verification,
        })
    }

    pub fn logs_range_filtered(
        from_block: u64,
        to_block: u64,
        addresses: &[String],
        topics_or: &[String],
        max_blocks: u64,
        verification: bool,
    ) -> Result<Self> {
        if to_block < from_block {
            return Err(AtsError::Config("LOG_WINDOW_REVERSED"));
        }
        let span = to_block - from_block + 1;
        if span > max_blocks || span == 0 {
            return Err(AtsError::Config("LOG_WINDOW_TOO_LARGE"));
        }
        let mut filter = serde_json::Map::new();
        filter.insert("fromBlock".into(), json!(format!("0x{:x}", from_block)));
        filter.insert("toBlock".into(), json!(format!("0x{:x}", to_block)));
        if !addresses.is_empty() {
            for a in addresses {
                if !hex_bytes(a, 20) {
                    return Err(AtsError::Config("INVALID_LOG_ADDRESS"));
                }
            }
            if addresses.len() == 1 {
                filter.insert("address".into(), json!(addresses[0]));
            } else {
                filter.insert("address".into(), json!(addresses));
            }
        }
        if !topics_or.is_empty() {
            for t in topics_or {
                if !hex_bytes(t, 32) {
                    return Err(AtsError::Config("INVALID_LOG_TOPIC"));
                }
            }
            filter.insert("topics".into(), json!([topics_or]));
        }
        Ok(Self {
            method: "eth_getLogs",
            params: json!([filter]),
            anchor: None,
            capability: "logs",
            verification,
        })
    }


    pub fn logs_at(
        anchor: Anchor,
        from_block: u64,
        to_block: u64,
        address: Option<&str>,
        topics: &[String],
        max_blocks: u64,
        verification: bool,
    ) -> Result<Self> {
        anchor.validate()?;
        if from_block == to_block && anchor.block_number == from_block {
            Self::logs_by_hash(anchor, address, topics, verification)
        } else {
            // Multi-block range must not retain single-block anchor Some.
            // Delegate directly to logs_range.
            Self::logs_range(
                from_block,
                to_block,
                address,
                topics,
                max_blocks,
                verification,
            )
        }
    }

    pub fn method(&self) -> &'static str {
        self.method
    }

    pub fn payload(&self) -> Value {
        json!({"jsonrpc":"2.0","id":1,"method":self.method,"params":self.params})
    }

    pub fn key(&self) -> Result<String> {
        let Some(a) = &self.anchor else {
            return Err(AtsError::Config("IMMUTABLE_CACHE_REQUIRES_ANCHOR"));
        };
        a.validate()?;
        let material = json!([
            a.chain_id,
            a.block_hash.to_lowercase(),
            self.method,
            self.params
        ]);
        Ok(hex::encode(Sha256::digest(serde_json::to_vec(&material)?)))
    }
}

// Defense-in-depth validator. There is deliberately no public arbitrary JSON-RPC proxy.
pub fn validate_read_payload(v: &Value) -> Result<()> {
    if let Some(batch) = v.as_array() {
        if batch.is_empty() || batch.len() > 8 {
            return Err(AtsError::Safety("BATCH_LIMIT"));
        }
        for item in batch {
            if item.is_array() {
                return Err(AtsError::Safety("NESTED_BATCH"));
            }
            validate_read_payload(item)?;
        }
        return Ok(());
    }
    let method = v
        .get("method")
        .and_then(Value::as_str)
        .ok_or(AtsError::Safety("INVALID_RPC"))?;
    if ![
        "eth_chainId",
        "eth_getBlockByHash",
        "eth_call",
        "eth_getLogs",
        "eth_blockNumber",
    ]
    .contains(&method)
    {
        return Err(AtsError::Safety("METHOD_NOT_ALLOWED"));
    }
    if v.get("jsonrpc") != Some(&json!("2.0")) || !v.get("params").is_some_and(Value::is_array) {
        return Err(AtsError::Safety("INVALID_RPC_ENVELOPE"));
    }
    Ok(())
}
