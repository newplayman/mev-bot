use alloy_primitives::{b256, hex, Address, Bytes, B256, U256};
use revm::{
    database_interface::{DBErrorMarker, DatabaseRef},
    state::{AccountInfo, Bytecode},
};
use serde::{Deserialize, Serialize};
use std::cell::RefCell;
use std::collections::HashMap;
use tiny_keccak::{Hasher, Keccak};

pub const KECCAK_EMPTY: B256 = b256!("c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470");

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum StrictDbError {
    #[error("Unverified account field {field} at {address}")]
    UnverifiedField { address: Address, field: String },
    #[error("Missing unverified account: {0}")]
    MissingAccount(Address),
    #[error("Missing bytecode for code_hash: {0}")]
    MissingCode(B256),
    #[error("Missing storage slot for account {address}, slot {slot}")]
    MissingStorageSlot { address: Address, slot: U256 },
    #[error("Missing block hash for block number {0}")]
    MissingBlockHash(u64),
    #[error("Code hash mismatch for account {address}: expected {expected}, computed {computed}")]
    CodeHashMismatch {
        address: Address,
        expected: B256,
        computed: B256,
    },
}

impl DBErrorMarker for StrictDbError {}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum StrictMissingRead {
    Account(String),
    Code(String),
    StorageSlot { address: String, slot: String },
    BlockHash(u64),
}

#[derive(Debug, Clone, Deserialize)]
pub struct RawAccountPrestate {
    pub balance: Option<String>,
    pub nonce: Option<serde_json::Value>,
    pub code: Option<String>,
    #[serde(rename = "codeHash")]
    pub code_hash: Option<String>,
    #[serde(default)]
    pub storage: HashMap<String, String>,
}

#[derive(Clone, Debug)]
pub struct StrictPrestateDb {
    pub accounts: HashMap<Address, AccountInfo>,
    pub contracts: HashMap<B256, Bytecode>,
    pub storage: HashMap<(Address, U256), U256>,
    pub block_hashes: HashMap<u64, B256>,
    pub unverified_fields: HashMap<Address, Vec<String>>,
    pub first_missing: RefCell<Option<StrictMissingRead>>,
    pub missing_history: RefCell<Vec<StrictMissingRead>>,
}

pub fn parse_u64_from_hex_or_dec(s: &str) -> Option<u64> {
    let clean = s.trim();
    if let Some(hex_str) = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")) {
        if hex_str.is_empty() {
            Some(0)
        } else {
            u64::from_str_radix(hex_str, 16).ok()
        }
    } else {
        clean.parse::<u64>().ok()
    }
}

pub fn parse_u128_from_hex_or_dec(s: &str) -> Option<u128> {
    let clean = s.trim();
    if let Some(hex_str) = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")) {
        if hex_str.is_empty() {
            Some(0)
        } else {
            u128::from_str_radix(hex_str, 16).ok()
        }
    } else {
        clean.parse::<u128>().ok()
    }
}

pub fn parse_u256_from_hex_or_dec(s: &str) -> Option<U256> {
    let clean = s.trim();
    if let Some(hex_str) = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")) {
        if hex_str.is_empty() {
            Some(U256::ZERO)
        } else {
            U256::from_str_radix(hex_str, 16).ok()
        }
    } else {
        clean.parse::<U256>().ok()
    }
}

pub fn parse_address(s: &str) -> Option<Address> {
    s.parse::<Address>().ok()
}

pub fn parse_b256(s: &str) -> Option<B256> {
    s.parse::<B256>().ok()
}

pub fn parse_bytes(s: &str) -> Bytes {
    let clean = s.trim();
    let stripped = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")).unwrap_or(clean);
    if stripped.is_empty() {
        Bytes::new()
    } else if let Ok(b) = hex::decode(stripped) {
        Bytes::from(b)
    } else {
        Bytes::new()
    }
}

pub fn compute_keccak256(data: &[u8]) -> B256 {
    let mut keccak = Keccak::v256();
    let mut out = [0u8; 32];
    keccak.update(data);
    keccak.finalize(&mut out);
    B256::from(out)
}

impl StrictPrestateDb {
    pub fn new() -> Self {
        Self {
            accounts: HashMap::new(),
            contracts: HashMap::new(),
            storage: HashMap::new(),
            block_hashes: HashMap::new(),
            unverified_fields: HashMap::new(),
            first_missing: RefCell::new(None),
            missing_history: RefCell::new(Vec::new()),
        }
    }

    pub fn from_raw_prestate(
        pre_map: &HashMap<String, RawAccountPrestate>,
    ) -> Result<Self, StrictDbError> {
        let mut db = Self::new();

        for (addr_str, raw_acc) in pre_map {
            let addr = match parse_address(addr_str) {
                Some(a) => a,
                None => continue,
            };

            // Parent: internal placeholders must never be exposed for unknown fields.
            let mut unknown = Vec::new();
            if raw_acc.balance.as_deref().and_then(parse_u256_from_hex_or_dec).is_none() { unknown.push("balance".to_string()); }
            let valid_nonce = raw_acc.nonce.as_ref().and_then(|v| match v {
                serde_json::Value::Number(n)=>n.as_u64(),
                serde_json::Value::String(v)=>parse_u64_from_hex_or_dec(v), _=>None
            }).is_some();
            if !valid_nonce { unknown.push("nonce".to_string()); }
            match raw_acc.code.as_deref() {
                Some(code) => { if hex::decode(code.trim_start_matches("0x")).is_err() { unknown.push("invalid_code".to_string()); } },
                None => { if raw_acc.code_hash.as_deref().and_then(parse_b256) != Some(KECCAK_EMPTY) { unknown.push("code_not_explicitly_verified_empty".to_string()); } }
            }
            if raw_acc.code_hash.as_deref().map(|v|parse_b256(v).is_none()).unwrap_or(false) { unknown.push("invalid_code_hash".to_string()); }
            if !unknown.is_empty() { db.unverified_fields.insert(addr,unknown); }

            let balance = raw_acc
                .balance
                .as_deref()
                .and_then(parse_u256_from_hex_or_dec)
                .unwrap_or(U256::ZERO);

            let nonce = raw_acc
                .nonce
                .as_ref()
                .and_then(|v| match v {
                    serde_json::Value::Number(n) => n.as_u64(),
                    serde_json::Value::String(s) => parse_u64_from_hex_or_dec(s),
                    _ => None,
                })
                .unwrap_or(0);

            let code_bytes = raw_acc.code.as_deref().map(parse_bytes).unwrap_or_default();
            let (code_hash, bytecode_opt) = if code_bytes.is_empty() {
                (KECCAK_EMPTY, None)
            } else {
                let computed_hash = compute_keccak256(&code_bytes);
                if let Some(expected_str) = &raw_acc.code_hash {
                    if let Some(expected_h) = parse_b256(expected_str) {
                        if expected_h != computed_hash {
                            return Err(StrictDbError::CodeHashMismatch {
                                address: addr,
                                expected: expected_h,
                                computed: computed_hash,
                            });
                        }
                    }
                }
                let bc = Bytecode::new_raw(code_bytes);
                db.contracts.insert(computed_hash, bc.clone());
                (computed_hash, Some(bc))
            };

            db.accounts.insert(
                addr,
                AccountInfo {
                    balance,
                    nonce,
                    code_hash,
                    code: bytecode_opt,
                    account_id: None,
                },
            );

            for (slot_str, val_str) in &raw_acc.storage {
                if let (Some(slot), Some(val)) = (
                    parse_u256_from_hex_or_dec(slot_str),
                    parse_u256_from_hex_or_dec(val_str),
                ) {
                    db.storage.insert((addr, slot), val);
                }
            }
        }

        Ok(db)
    }

    pub fn record_missing(&self, item: StrictMissingRead) {
        if self.first_missing.borrow().is_none() {
            *self.first_missing.borrow_mut() = Some(item.clone());
        }
        self.missing_history.borrow_mut().push(item);
    }

    pub fn get_first_missing(&self) -> Option<StrictMissingRead> {
        self.first_missing.borrow().clone()
    }
}

impl Default for StrictPrestateDb {
    fn default() -> Self {
        Self::new()
    }
}

impl DatabaseRef for StrictPrestateDb {
    type Error = StrictDbError;

    fn basic_ref(&self, address: Address) -> Result<Option<AccountInfo>, Self::Error> {
        if let Some(fields) = self.unverified_fields.get(&address) {
            self.record_missing(StrictMissingRead::Account(format!("{address:?}")));
            return Err(StrictDbError::UnverifiedField { address, field: fields.join(",") });
        }
        if let Some(acc) = self.accounts.get(&address) {
            Ok(Some(acc.clone()))
        } else {
            let miss = StrictMissingRead::Account(format!("{address:?}"));
            self.record_missing(miss);
            Err(StrictDbError::MissingAccount(address))
        }
    }

    fn code_by_hash_ref(&self, code_hash: B256) -> Result<Bytecode, Self::Error> {
        if code_hash == KECCAK_EMPTY {
            return Ok(Bytecode::default());
        }
        if let Some(bc) = self.contracts.get(&code_hash) {
            Ok(bc.clone())
        } else {
            let miss = StrictMissingRead::Code(format!("{code_hash:?}"));
            self.record_missing(miss);
            Err(StrictDbError::MissingCode(code_hash))
        }
    }

    fn storage_ref(
        &self,
        address: Address,
        index: revm::primitives::StorageKey,
    ) -> Result<revm::primitives::StorageValue, Self::Error> {
        if let Some(&val) = self.storage.get(&(address, index)) {
            Ok(val)
        } else {
            let miss = StrictMissingRead::StorageSlot {
                address: format!("{address:?}"),
                slot: format!("{index}"),
            };
            self.record_missing(miss);
            Err(StrictDbError::MissingStorageSlot {
                address,
                slot: index,
            })
        }
    }

    fn block_hash_ref(&self, number: u64) -> Result<B256, Self::Error> {
        if let Some(&h) = self.block_hashes.get(&number) {
            Ok(h)
        } else {
            let miss = StrictMissingRead::BlockHash(number);
            self.record_missing(miss);
            Err(StrictDbError::MissingBlockHash(number))
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::{address, U256};
    use revm::database_interface::DatabaseRef;

    #[test]
    fn test_strict_db_rejects_unverified_account() {
        let db = StrictPrestateDb::new();
        let unverified_addr = address!("1111111111111111111111111111111111111111");

        let res = db.basic_ref(unverified_addr);
        assert!(res.is_err(), "Strict DB must error on unverified account");
        match res.unwrap_err() {
            StrictDbError::MissingAccount(addr) => assert_eq!(addr, unverified_addr),
            other => panic!("Unexpected error type: {:?}", other),
        }
        assert_eq!(
            db.get_first_missing(),
            Some(StrictMissingRead::Account(format!("{unverified_addr:?}")))
        );
    }

    #[test]
    fn test_strict_db_rejects_missing_storage_slot_zero_fill_forbidden() {
        let mut pre_map = HashMap::new();
        let target_addr = "0x2222222222222222222222222222222222222222".to_string();
        pre_map.insert(
            target_addr.clone(),
            RawAccountPrestate {
                balance: Some("0x100".to_string()),
                nonce: Some(serde_json::Value::from(1)),
                code: Some("0x6001600055".to_string()),
                code_hash: None,
                storage: HashMap::new(), // Storage empty
            },
        );

        let db = StrictPrestateDb::from_raw_prestate(&pre_map).expect("Should parse");
        let parsed_addr = parse_address(&target_addr).unwrap();

        let basic_res = db.basic_ref(parsed_addr);
        assert!(basic_res.is_ok(), "Verified account should succeed");

        let slot_to_read = U256::from(999);
        let storage_res = db.storage_ref(parsed_addr, slot_to_read);
        assert!(
            storage_res.is_err(),
            "Strict DB must reject unrecorded storage slot; zero-fill is strictly forbidden!"
        );
        match storage_res.unwrap_err() {
            StrictDbError::MissingStorageSlot { address, slot } => {
                assert_eq!(address, parsed_addr);
                assert_eq!(slot, slot_to_read);
            }
            other => panic!("Unexpected error type: {:?}", other),
        }
    }

    #[test]
    fn test_code_hash_mismatch_detection() {
        let mut pre_map = HashMap::new();
        let target_addr = "0x3333333333333333333333333333333333333333".to_string();
        pre_map.insert(
            target_addr,
            RawAccountPrestate {
                balance: Some("0x0".to_string()),
                nonce: Some(serde_json::Value::from(0)),
                code: Some("0x60806040".to_string()),
                code_hash: Some("0x0000000000000000000000000000000000000000000000000000000000000000".to_string()),
                storage: HashMap::new(),
            },
        );

        let db_res = StrictPrestateDb::from_raw_prestate(&pre_map);
        assert!(db_res.is_err(), "Must reject mismatched codeHash");
        match db_res.unwrap_err() {
            StrictDbError::CodeHashMismatch { .. } => {}
            other => panic!("Expected CodeHashMismatch, got {:?}", other),
        }
    }
}

#[cfg(test)]
mod parent_field_tests {
 use super::*;
 #[test]
 fn unknown_code_field_never_becomes_empty_contract() {
  let address=Address::from([0x11;20]);
  let mut pre=HashMap::new();
  pre.insert(format!("{address:?}"),RawAccountPrestate{balance:Some("0x0".into()),nonce:Some(serde_json::json!(0)),code:None,code_hash:None,storage:HashMap::new()});
  let db=StrictPrestateDb::from_raw_prestate(&pre).unwrap();
  assert!(matches!(db.basic_ref(address),Err(StrictDbError::UnverifiedField{..})));
 }
 #[test]
 fn explicit_empty_code_and_explicit_zero_fields_are_known() {
  let address=Address::from([0x11;20]);let mut pre=HashMap::new();
  pre.insert(format!("{address:?}"),RawAccountPrestate{balance:Some("0x0".into()),nonce:Some(serde_json::json!(0)),code:Some("0x".into()),code_hash:Some(format!("{KECCAK_EMPTY:?}")),storage:HashMap::new()});
  let db=StrictPrestateDb::from_raw_prestate(&pre).unwrap();assert!(db.basic_ref(address).unwrap().is_some());
 }
}
