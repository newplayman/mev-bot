use crate::strict_db::{
    parse_address, parse_bytes, parse_u128_from_hex_or_dec, parse_u256_from_hex_or_dec,
    parse_u64_from_hex_or_dec, RawAccountPrestate,
};
use alloy_primitives::{Address, Bytes, TxKind, U256};
use flate2::read::GzDecoder;
use revm::context::TxEnv;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum SwapCategory {
    DirectV2Swap,
    DirectV3Swap,
    RouterV3ExactInputSingle,
    RouterUniversalRouter,
    RouterV2Swap,
    RouterOdos,
    RouterParaswap,
    RouterMulticall,
    Other,
}

impl SwapCategory {
    pub fn as_str(&self) -> &'static str {
        match self {
            SwapCategory::DirectV2Swap => "direct_v2_swap_022c0d9f",
            SwapCategory::DirectV3Swap => "direct_v3_swap_128acb08",
            SwapCategory::RouterV3ExactInputSingle => "router_v3_exact_input_single",
            SwapCategory::RouterUniversalRouter => "router_universal_router",
            SwapCategory::RouterV2Swap => "router_v2_swap",
            SwapCategory::RouterOdos => "router_odos",
            SwapCategory::RouterParaswap => "router_paraswap",
            SwapCategory::RouterMulticall => "router_multicall",
            SwapCategory::Other => "other",
        }
    }
}

pub fn classify_selector(sel_hex: &str) -> SwapCategory {
    match sel_hex {
        "0x022c0d9f" => SwapCategory::DirectV2Swap,
        "0x128acb08" => SwapCategory::DirectV3Swap,
        "0x04e45aaf" | "0x414bf382" => SwapCategory::RouterV3ExactInputSingle,
        "0x3593564c" | "0x24856bc3" => SwapCategory::RouterUniversalRouter,
        "0x38ed1739" | "0x8803dbee" | "0x7ff36ab2" | "0x18cbafe5" => SwapCategory::RouterV2Swap,
        "0xb6621842" => SwapCategory::RouterOdos,
        "0xc1120e3d" => SwapCategory::RouterParaswap,
        "0x5ae401dc" | "0xac9650d8" => SwapCategory::RouterMulticall,
        _ => SwapCategory::Other,
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExtractedSample {
    pub index_in_source: usize,
    pub tx_hash: String,
    pub parent_block_hex: String,
    pub category: SwapCategory,
    pub selector: String,
    pub caller_str: String,
    pub target_str: Option<String>,
    pub value_str: String,
    pub gas_limit: u64,
    pub gas_price: u128,
    pub gas_priority_fee: Option<u128>,
    pub nonce: u64,
    pub calldata_hex: String,
    #[serde(skip)]
    pub caller: Address,
    #[serde(skip)]
    pub target: Option<Address>,
    #[serde(skip)]
    pub value: U256,
    #[serde(skip)]
    pub calldata: Bytes,
    #[serde(skip)]
    pub raw_prestate: HashMap<String, RawAccountPrestate>,
    pub prestate_accounts_count: usize,
    pub target_in_prestate: bool,
    pub caller_in_prestate: bool,
    pub calltracer_success: bool,
    pub calltracer_gas_used: Option<u64>,
}

impl ExtractedSample {
    pub fn to_tx_env(&self) -> TxEnv {
        TxEnv {
            caller: self.caller,
            gas_limit: self.gas_limit,
            gas_price: self.gas_price,
            kind: match self.target {
                Some(addr) => TxKind::Call(addr),
                None => TxKind::Create,
            },
            value: self.value,
            data: self.calldata.clone(),
            nonce: self.nonce,
            chain_id: Some(42161),
            access_list: Default::default(),
            gas_priority_fee: self.gas_priority_fee,
            blob_hashes: Vec::new(),
            max_fee_per_blob_gas: 0,
            authorization_list: Vec::new(),
            tx_type: 2,
        }
    }
}

pub fn load_tx0_samples_from_gz(path: &Path) -> anyhow::Result<Vec<ExtractedSample>> {
    let file = File::open(path)?;
    let gz = GzDecoder::new(file);
    let reader = BufReader::new(gz);

    let mut samples = Vec::new();
    let mut line_index = 0;

    for line in reader.lines() {
        let line = line?;
        line_index += 1;
        if !line.contains("\"prediction_result\"") {
            continue;
        }

        let val: serde_json::Value = match serde_json::from_str(&line) {
            Ok(v) => v,
            Err(_) => continue,
        };

        if val.get("kind").and_then(|k| k.as_str()) != Some("prediction_result") {
            continue;
        }

        let audits = match val.get("audit_traces").and_then(|a| a.as_array()) {
            Some(a) => a,
            None => continue,
        };

        for at in audits {
            if at.get("tx_index").and_then(|t| t.as_u64()) != Some(0) {
                continue;
            }

            let pre_req = match at.get("prestate_request") {
                Some(r) => r,
                None => continue,
            };

            let params = match pre_req.get("params").and_then(|p| p.as_array()) {
                Some(p) => p,
                None => continue,
            };

            if params.is_empty() {
                continue;
            }

            // Exclude if request has stateOverrides
            if params.len() >= 3 {
                if let Some(config) = params[2].as_object() {
                    if config.contains_key("stateOverrides") {
                        continue;
                    }
                }
            }

            let call_obj = match params[0].as_object() {
                Some(o) => o,
                None => continue,
            };

            let parent_block_hex = params
                .get(1)
                .and_then(|p| p.as_str())
                .unwrap_or("0x0")
                .to_string();

            let caller_str_raw = call_obj.get("from").and_then(|f| f.as_str()).unwrap_or("");
            let caller = parse_address(caller_str_raw).unwrap_or(Address::ZERO);
            let caller_str = format!("{caller:?}");

            let target_str_raw = call_obj.get("to").and_then(|t| t.as_str());
            let target = target_str_raw.and_then(parse_address);
            let target_str = target.map(|t| format!("{t:?}"));

            let value_str_raw = call_obj.get("value").and_then(|v| v.as_str()).unwrap_or("0x0");
            let value = parse_u256_from_hex_or_dec(value_str_raw).unwrap_or(U256::ZERO);
            let value_str = format!("{value}");

            let gas_limit = call_obj
                .get("gas")
                .and_then(|g| g.as_str())
                .and_then(parse_u64_from_hex_or_dec)
                .unwrap_or(30_000_000);

            let gas_price = call_obj
                .get("gasPrice")
                .or_else(|| call_obj.get("maxFeePerGas"))
                .and_then(|g| g.as_str())
                .and_then(parse_u128_from_hex_or_dec)
                .unwrap_or(100_000_000);

            let gas_priority_fee = call_obj
                .get("maxPriorityFeePerGas")
                .and_then(|g| g.as_str())
                .and_then(parse_u128_from_hex_or_dec);

            let nonce = call_obj
                .get("nonce")
                .and_then(|n| n.as_str())
                .and_then(parse_u64_from_hex_or_dec)
                .unwrap_or(0);

            let calldata_str = call_obj.get("data").and_then(|d| d.as_str()).unwrap_or("");
            let calldata = parse_bytes(calldata_str);
            let calldata_hex = calldata_str.to_string();

            let sel_hex = if calldata_str.starts_with("0x") && calldata_str.len() >= 10 {
                calldata_str[..10].to_lowercase()
            } else {
                "0x".to_string()
            };

            let category = classify_selector(&sel_hex);

            // Raw prestate map extraction
            let pre_resp = at.get("prestate_raw_response");
            let raw_prestate: HashMap<String, RawAccountPrestate> = pre_resp
                .and_then(|r| r.get("result"))
                .and_then(|res| res.get("pre"))
                .and_then(|pre| serde_json::from_value(pre.clone()).ok())
                .unwrap_or_default();

            let prestate_accounts_count = raw_prestate.len();
            let target_in_prestate = target
                .map(|t| raw_prestate.contains_key(&format!("{t:?}").to_lowercase()))
                .unwrap_or(false);
            let caller_in_prestate =
                raw_prestate.contains_key(&format!("{caller:?}").to_lowercase());

            // CallTracer verification info
            let call_resp = at.get("calltracer_raw_response");
            let call_res = call_resp.and_then(|r| r.get("result"));
            let calltracer_success = call_res
                .map(|res| !res.as_object().map_or(false, |o| o.contains_key("error")))
                .unwrap_or(false)
                && at.get("calltracer_err").is_none();

            let calltracer_gas_used = call_res
                .and_then(|r| r.get("gasUsed"))
                .and_then(|g| g.as_str())
                .and_then(parse_u64_from_hex_or_dec);

            let tx_hash = at
                .get("tx_hash")
                .or_else(|| val.get("hash"))
                .and_then(|h| h.as_str())
                .unwrap_or("unknown")
                .to_string();

            samples.push(ExtractedSample {
                index_in_source: line_index,
                tx_hash,
                parent_block_hex,
                category,
                selector: sel_hex,
                caller_str,
                target_str,
                value_str,
                gas_limit,
                gas_price,
                gas_priority_fee,
                nonce,
                calldata_hex,
                caller,
                target,
                value,
                calldata,
                raw_prestate,
                prestate_accounts_count,
                target_in_prestate,
                caller_in_prestate,
                calltracer_success,
                calltracer_gas_used,
            });
        }
    }

    Ok(samples)
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_selector_classification_accuracy() {
        assert_eq!(classify_selector("0x022c0d9f"), SwapCategory::DirectV2Swap);
        assert_eq!(classify_selector("0x128acb08"), SwapCategory::DirectV3Swap);
        assert_eq!(
            classify_selector("0x04e45aaf"),
            SwapCategory::RouterV3ExactInputSingle
        );
        assert_eq!(
            classify_selector("0x414bf382"),
            SwapCategory::RouterV3ExactInputSingle
        );
        assert_eq!(
            classify_selector("0x3593564c"),
            SwapCategory::RouterUniversalRouter
        );
        assert_eq!(
            classify_selector("0x24856bc3"),
            SwapCategory::RouterUniversalRouter
        );
        assert_eq!(classify_selector("0x38ed1739"), SwapCategory::RouterV2Swap);
        assert_eq!(classify_selector("0x18cbafe5"), SwapCategory::RouterV2Swap);
        assert_eq!(classify_selector("0xb6621842"), SwapCategory::RouterOdos);
        assert_eq!(classify_selector("0xc1120e3d"), SwapCategory::RouterParaswap);
        assert_eq!(classify_selector("0x5ae401dc"), SwapCategory::RouterMulticall);
        assert_eq!(classify_selector("0xac9650d8"), SwapCategory::RouterMulticall);
        assert_eq!(classify_selector("0x095ea7b3"), SwapCategory::Other);
    }
}
