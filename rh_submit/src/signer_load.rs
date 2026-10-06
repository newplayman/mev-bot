//! The ONLY signer constructor available in non-test builds: external key file + EXPECTED ADDRESS + external
//! limits file. No key, token list, pool list or amount cap is hard-coded in the binary.
//!
//! Refuse / shadow never call this (they build `Submitter::new_unsigned`, which holds no key at all).
//! Every limits field is mandatory (a missing field is an error, never a default) and unknown fields are rejected.

use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
use serde::Deserialize;
use std::collections::HashMap;
use std::path::Path;

/// On-disk limits for the signer. Numeric 128-bit amounts are decimal strings (JSON numbers lose precision).
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SignerLimits {
    pub executor_address: String,
    pub allowed_tokens: Vec<String>,
    pub allowed_pools: Vec<String>,
    pub max_amount_in: HashMap<String, String>,
    pub max_gas_limit: u64,
    pub max_fee_per_gas: String,
    pub max_deadline_horizon_s: u64,
    pub max_block_horizon: u64,
}

impl SignerLimits {
    pub fn from_json_str(s: &str) -> Result<Self, String> {
        serde_json::from_str(s).map_err(|e| format!("signer limits file: {}", e))
    }
}

/// Loads the key from `key_file` (permission / owner checks + address check done by rh_signer, p4b API) and the
/// limits from `limits_file`. `expected_address` is mandatory: the derived address must match it.
pub fn load_signer_from_files(
    key_file: &Path,
    expected_address: &str,
    limits_file: &Path,
) -> Result<ExecutorSigner, String> {
    if expected_address.trim().is_empty() {
        return Err("expected signer address is required (empty)".to_string());
    }
    let limits_txt = std::fs::read_to_string(limits_file)
        .map_err(|e| format!("read limits file {:?}: {}", limits_file, e))?;
    let limits = SignerLimits::from_json_str(&limits_txt)?;
    let mut max_amount_in: HashMap<String, u128> = HashMap::new();
    for (tok, v) in &limits.max_amount_in {
        let n: u128 = v
            .parse()
            .map_err(|_| format!("max_amount_in[{}] is not a decimal u128 string: {:?}", tok, v))?;
        max_amount_in.insert(tok.clone(), n);
    }
    let max_fee: u128 = limits
        .max_fee_per_gas
        .parse()
        .map_err(|_| format!("max_fee_per_gas is not a decimal u128 string: {:?}", limits.max_fee_per_gas))?;
    let key = load_key_file_with_expected_address(key_file, expected_address)
        .map_err(|e| format!("load key file: {}", e))?;
    ExecutorSigner::new(
        key,
        expected_address,
        &limits.executor_address,
        &limits.allowed_tokens,
        &limits.allowed_pools,
        &max_amount_in,
        limits.max_gas_limit,
        max_fee,
        limits.max_deadline_horizon_s,
        limits.max_block_horizon,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    const FULL: &str = r#"{"executor_address":"0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D",
        "allowed_tokens":["0x0bd7d308f8e1639fab988df18a8011f41eacad73"],
        "allowed_pools":["0xc31e54c7a869b9fcbecc14363cf510d1c41fa443"],
        "max_amount_in":{"0x0bd7d308f8e1639fab988df18a8011f41eacad73":"1000"},
        "max_gas_limit":3000000,"max_fee_per_gas":"1000000000",
        "max_deadline_horizon_s":120,"max_block_horizon":600}"#;

    #[test]
    fn limits_parse_full() {
        assert!(SignerLimits::from_json_str(FULL).is_ok());
    }

    #[test]
    fn limits_missing_field_is_error() {
        let v: serde_json::Value = serde_json::from_str(FULL).unwrap();
        for k in v.as_object().unwrap().keys() {
            let mut m = v.clone();
            m.as_object_mut().unwrap().remove(k);
            assert!(SignerLimits::from_json_str(&m.to_string()).is_err(), "missing {} must error", k);
        }
    }

    #[test]
    fn limits_unknown_field_is_error() {
        let mut v: serde_json::Value = serde_json::from_str(FULL).unwrap();
        v["surprise"] = serde_json::json!(1);
        assert!(SignerLimits::from_json_str(&v.to_string()).is_err());
    }

    #[test]
    fn empty_expected_address_refused() {
        let r = load_signer_from_files(Path::new("/nonexistent/k"), "  ", Path::new("/nonexistent/l"));
        assert!(r.unwrap_err().contains("expected signer address is required"));
    }

    #[test]
    fn missing_key_file_errors_not_panics() {
        let dir = tempfile::tempdir().unwrap();
        let lim = dir.path().join("limits.json");
        std::fs::write(&lim, FULL).unwrap();
        let r = load_signer_from_files(
            &dir.path().join("nokey"),
            "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf",
            &lim,
        );
        assert!(r.unwrap_err().contains("load key file"));
    }
}
