use serde::Deserialize;
use serde_json::json;
use std::path::Path;
use std::time::Duration;

#[derive(Clone)]
pub struct LocalRpcClient {
    url: String,
    client: reqwest::blocking::Client,
    bearer_token: Option<String>,
}

#[derive(Debug, thiserror::Error)]
pub enum RpcError {
    #[error("http transport error: {0}")]
    Http(#[from] reqwest::Error),
    #[error("json parsing error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("rpc response error: {0}")]
    Rpc(String),
    #[error("missing result in rpc response")]
    MissingResult,
    #[error("nonce mismatch: pending ({0}) != latest ({1})")]
    NonceMismatch(u64, u64),
    #[error("malformed transaction receipt: {0}")]
    MalformedReceipt(&'static str),
}

#[derive(Debug, Clone, Deserialize)]
pub struct ReceiptInfo {
    pub block_number: u64,
    pub block_hash: Option<String>,
    pub transaction_index: u64,
    pub gas_used: u64,
    pub gas_used_for_l1: Option<u64>,
    pub effective_gas_price: u128,
    pub status: u64,
}

impl ReceiptInfo {
    /// Arbitrum receipt gasUsed is the complete metered amount. The optional
    /// gasUsedForL1 component is diagnostic and must never be added again.
    pub fn fee_breakdown_wei(&self) -> Result<(u128, Option<u128>), RpcError> {
        if self
            .gas_used_for_l1
            .is_some_and(|l1_gas| l1_gas > self.gas_used)
        {
            return Err(RpcError::MalformedReceipt("gasUsedForL1 exceeds gasUsed"));
        }
        let metered = (self.gas_used as u128)
            .checked_mul(self.effective_gas_price)
            .ok_or(RpcError::MalformedReceipt("fee overflow"))?;
        let l1_component = match self.gas_used_for_l1 {
            Some(gas) => Some(
                (gas as u128)
                    .checked_mul(self.effective_gas_price)
                    .ok_or(RpcError::MalformedReceipt("L1 component fee overflow"))?,
            ),
            None => None,
        };
        Ok((metered, l1_component))
    }
}

#[derive(Debug, Clone)]
pub struct BlockSummary {
    pub number: u64,
    pub hash: Option<String>,
    pub timestamp: u64,
    pub tx_count: u64,
    pub tx_hashes: Vec<String>,
}

impl LocalRpcClient {
    pub fn new(url: &str) -> Self {
        crate::ensure_tls_provider();
        let client = reqwest::blocking::Client::builder()
            .timeout(Duration::from_secs(5))
            .build()
            .expect("failed to build reqwest client");
        Self {
            url: url.to_string(),
            client,
            bearer_token: None,
        }
    }

    pub fn new_with_bearer_file(url: &str, path: Option<&Path>) -> Result<Self, RpcError> {
        let mut client = Self::new(url);
        if let Some(path) = path {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mode = std::fs::metadata(path)
                    .map_err(|_| RpcError::Rpc("read-RPC auth file unavailable".into()))?
                    .permissions()
                    .mode();
                if mode & 0o077 != 0 {
                    return Err(RpcError::Rpc(
                        "read-RPC auth file must be 0600 or stricter".into(),
                    ));
                }
            }
            client.bearer_token = Some(
                std::fs::read_to_string(path)
                    .map_err(|_| RpcError::Rpc("read-RPC auth file unavailable".into()))?
                    .trim()
                    .to_string(),
            );
        }
        Ok(client)
    }

    fn call(&self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, RpcError> {
        let payload = json!({
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        });

        let mut request = self.client.post(&self.url).json(&payload);
        if let Some(token) = &self.bearer_token {
            request = request.bearer_auth(token);
        }
        let resp = request.send()?;
        let body: serde_json::Value = resp.json()?;
        if let Some(err) = body.get("error") {
            return Err(RpcError::Rpc(err.to_string()));
        }
        body.get("result").cloned().ok_or(RpcError::MissingResult)
    }

    pub fn get_transaction_count(&self, address: &str, tag: &str) -> Result<u64, RpcError> {
        let res = self.call("eth_getTransactionCount", json!([address, tag]))?;
        let hex_str = res.as_str().ok_or(RpcError::MissingResult)?;
        parse_hex_u64(hex_str)
    }

    pub fn get_chain_id(&self) -> Result<u64, RpcError> {
        let res = self.call("eth_chainId", json!([]))?;
        let hex_str = res.as_str().ok_or(RpcError::MissingResult)?;
        parse_hex_u64(hex_str)
    }

    /// Hard Rule 3: Validates pending transaction count == latest transaction count.
    /// Fails closed if pending != latest.
    pub fn verify_and_get_nonce(&self, address: &str) -> Result<u64, RpcError> {
        let latest = self.get_transaction_count(address, "latest")?;
        let pending = self.get_transaction_count(address, "pending")?;
        if pending != latest {
            return Err(RpcError::NonceMismatch(pending, latest));
        }
        Ok(latest)
    }

    pub fn get_balance(&self, address: &str) -> Result<u128, RpcError> {
        let result = self.call("eth_getBalance", json!([address, "latest"]))?;
        let value = result.as_str().ok_or(RpcError::MissingResult)?;
        parse_hex_u128(value)
    }

    /// Fetches the current node base fee via latest block or gas price.
    pub fn get_base_fee(&self) -> Result<u128, RpcError> {
        let block_res = self.call("eth_getBlockByNumber", json!(["latest", false]))?;
        if let Some(base_hex) = block_res.get("baseFeePerGas").and_then(|v| v.as_str()) {
            return parse_hex_u128(base_hex);
        }

        // Fallback to eth_gasPrice
        let gp_res = self.call("eth_gasPrice", json!([]))?;
        if let Some(gp_hex) = gp_res.as_str() {
            return parse_hex_u128(gp_hex);
        }
        Err(RpcError::Rpc("cannot determine base fee".into()))
    }

    /// Estimates gas for the probe's fixed-shape, zero-value self-transfer.
    pub fn estimate_self_transfer_gas(&self, address: &str) -> Result<u64, RpcError> {
        self.estimate_self_transfer_gas_with_data(address, &[])
    }

    pub fn estimate_self_transfer_gas_with_data(
        &self,
        address: &str,
        data: &[u8],
    ) -> Result<u64, RpcError> {
        let request = json!({
            "from": address,
            "to": address,
            "value": "0x0",
            "data": format!("0x{}", hex::encode(data)),
        });
        let result = self.call("eth_estimateGas", json!([request]))?;
        let estimate = result.as_str().ok_or(RpcError::MissingResult)?;
        parse_hex_u64(estimate)
    }

    pub fn get_code(&self, address: &str) -> Result<String, RpcError> {
        let result = self.call("eth_getCode", json!([address, "latest"]))?;
        result
            .as_str()
            .map(str::to_owned)
            .ok_or(RpcError::MissingResult)
    }

    /// Fetches transaction receipt. Returns None if pending / unmined.
    pub fn get_receipt(&self, tx_hash: &str) -> Result<Option<ReceiptInfo>, RpcError> {
        let res = self.call("eth_getTransactionReceipt", json!([tx_hash]))?;
        if res.is_null() {
            return Ok(None);
        }
        Ok(Some(parse_receipt(&res)?))
    }

    /// Fetches block header / tx list by block number.
    pub fn get_block_summary(&self, block_number: u64) -> Result<BlockSummary, RpcError> {
        let hex_num = format!("0x{:x}", block_number);
        let res = self.call("eth_getBlockByNumber", json!([hex_num, false]))?;
        if res.is_null() {
            return Err(RpcError::Rpc(format!("block {} not found", block_number)));
        }

        let number = res
            .get("number")
            .and_then(|v| v.as_str())
            .map(parse_hex_u64)
            .transpose()?
            .unwrap_or(block_number);

        let timestamp = res
            .get("timestamp")
            .and_then(|v| v.as_str())
            .map(parse_hex_u64)
            .transpose()?
            .unwrap_or(0);

        let hash = res
            .get("hash")
            .and_then(|v| v.as_str())
            .map(str::to_lowercase);

        let txs_array = res.get("transactions").and_then(|v| v.as_array());
        let mut tx_hashes = Vec::new();
        if let Some(arr) = txs_array {
            for item in arr {
                if let Some(h) = item.as_str() {
                    tx_hashes.push(h.to_lowercase());
                }
            }
        }
        let tx_count = tx_hashes.len() as u64;

        Ok(BlockSummary {
            number,
            hash,
            timestamp,
            tx_count,
            tx_hashes,
        })
    }
}

fn parse_receipt(res: &serde_json::Value) -> Result<ReceiptInfo, RpcError> {
    let parse_u64 = |key: &str| -> Result<u64, RpcError> {
        res.get(key)
            .and_then(|v| v.as_str())
            .map(parse_hex_u64)
            .transpose()
            .and_then(|value| value.ok_or(RpcError::MissingResult))
    };
    let receipt = ReceiptInfo {
        block_number: parse_u64("blockNumber")?,
        block_hash: res
            .get("blockHash")
            .and_then(|v| v.as_str())
            .map(str::to_lowercase),
        transaction_index: parse_u64("transactionIndex")?,
        gas_used: parse_u64("gasUsed")?,
        gas_used_for_l1: res
            .get("gasUsedForL1")
            .and_then(|v| v.as_str())
            .map(parse_hex_u64)
            .transpose()?,
        effective_gas_price: parse_hex_u128(
            res.get("effectiveGasPrice")
                .and_then(|v| v.as_str())
                .ok_or(RpcError::MissingResult)?,
        )?,
        status: parse_u64("status")?,
    };
    receipt.fee_breakdown_wei()?;
    Ok(receipt)
}

fn parse_hex_u64(s: &str) -> Result<u64, RpcError> {
    let clean = s
        .strip_prefix("0x")
        .or_else(|| s.strip_prefix("0X"))
        .unwrap_or(s);
    u64::from_str_radix(clean, 16)
        .map_err(|e| RpcError::Rpc(format!("invalid hex integer {}: {}", s, e)))
}

fn parse_hex_u128(s: &str) -> Result<u128, RpcError> {
    let clean = s
        .strip_prefix("0x")
        .or_else(|| s.strip_prefix("0X"))
        .unwrap_or(s);
    u128::from_str_radix(clean, 16)
        .map_err(|e| RpcError::Rpc(format!("invalid hex integer {}: {}", s, e)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arbitrum_receipt_metered_fee_includes_l1_without_double_counting() {
        let receipt = parse_receipt(&json!({
            "blockNumber": "0x10",
            "blockHash": format!("0x{}", "a".repeat(64)),
            "transactionIndex": "0x0",
            "gasUsed": "0x64",
            "gasUsedForL1": "0x14",
            "effectiveGasPrice": "0xa",
            "status": "0x1",
            "l1Fee": "0xdeadbeef"
        }))
        .unwrap();
        let (metered, l1_component) = receipt.fee_breakdown_wei().unwrap();
        assert_eq!(metered, 1000);
        assert_eq!(l1_component, Some(200));
        assert_eq!(metered, 100 * 10);
    }

    #[test]
    fn missing_arbitrum_l1_component_keeps_metered_total_and_marks_component_unknown() {
        let receipt = parse_receipt(&json!({
            "blockNumber": "0x10",
            "blockHash": format!("0x{}", "a".repeat(64)),
            "transactionIndex": "0x0",
            "gasUsed": "0x64",
            "effectiveGasPrice": "0xa",
            "status": "0x1"
        }))
        .unwrap();
        assert_eq!(receipt.fee_breakdown_wei().unwrap(), (1000, None));
    }

    #[test]
    fn arbitrum_l1_gas_component_cannot_exceed_total_receipt_gas() {
        let result = parse_receipt(&json!({
            "blockNumber": "0x10",
            "blockHash": format!("0x{}", "a".repeat(64)),
            "transactionIndex": "0x0",
            "gasUsed": "0x10",
            "gasUsedForL1": "0x11",
            "effectiveGasPrice": "0xa",
            "status": "0x1"
        }));
        assert!(matches!(result, Err(RpcError::MalformedReceipt(_))));
    }
}
