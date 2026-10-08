use alloy_consensus::{transaction::SignerRecoverable, Transaction, TxEnvelope};
use alloy_eips::eip2718::Decodable2718;
use alloy_primitives::{keccak256, Address, Bytes, TxKind, B256, U256};
use revm::{
    bytecode::Bytecode,
    context::{BlockEnv, Context, TxEnv},
    handler::{ExecuteEvm, MainBuilder, MainContext},
    primitives::hardfork::SpecId,
    state::AccountInfo,
    Database,
};
use serde::Deserialize;
use std::{collections::HashMap, error::Error, fmt, fs, time::Instant};

#[derive(Deserialize)]
struct Input {
    source: Source,
    block: serde_json::Value,
    transaction: TransactionInput,
    accounts: HashMap<String, AccountInput>,
}

#[derive(Deserialize)]
struct Source {
    block_hash: String,
    parent_hash: String,
    sha256: String,
}

#[derive(Deserialize)]
struct TransactionInput {
    raw_eip2718: String,
    hash: String,
    signature_recovered_from_source: String,
}

#[derive(Deserialize)]
struct AccountInput {
    balance: String,
    nonce: u64,
    code: String,
    code_hash: String,
    storage: HashMap<String, String>,
}

#[derive(Debug)]
struct MissingState(String);

impl fmt::Display for MissingState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}
impl Error for MissingState {}
impl revm::database_interface::DBErrorMarker for MissingState {}

struct StrictDb {
    accounts: HashMap<Address, AccountInfo>,
    code: HashMap<B256, Bytecode>,
    storage: HashMap<(Address, U256), U256>,
    basic_reads: usize,
    storage_reads: usize,
    code_reads: usize,
    block_hash_reads: usize,
}

impl StrictDb {
    fn from_input(input: &Input) -> Result<Self, Box<dyn Error>> {
        let mut db = Self {
            accounts: HashMap::new(),
            code: HashMap::new(),
            storage: HashMap::new(),
            basic_reads: 0,
            storage_reads: 0,
            code_reads: 0,
            block_hash_reads: 0,
        };
        for (address_text, row) in &input.accounts {
            let address = address_text.parse::<Address>()?;
            let code_bytes = hex_bytes(&row.code)?;
            let expected_hash = row.code_hash.parse::<B256>()?;
            let actual_hash = keccak256(&code_bytes);
            if expected_hash != actual_hash {
                return Err(format!(
                    "code hash mismatch for {address}: expected {expected_hash}, got {actual_hash}"
                )
                .into());
            }
            let code = Bytecode::new_raw(Bytes::from(code_bytes));
            let info = AccountInfo {
                balance: parse_u256(&row.balance)?,
                nonce: row.nonce,
                code_hash: expected_hash,
                account_id: None,
                code: Some(code.clone()),
            };
            db.code.insert(expected_hash, code);
            db.accounts.insert(address, info);
            for (slot_text, value_text) in &row.storage {
                db.storage
                    .insert((address, parse_u256(slot_text)?), parse_u256(value_text)?);
            }
        }
        Ok(db)
    }
}

impl Database for StrictDb {
    type Error = MissingState;
    fn basic(&mut self, address: Address) -> Result<Option<AccountInfo>, Self::Error> {
        self.basic_reads += 1;
        self.accounts
            .get(&address)
            .cloned()
            .map(Some)
            .ok_or_else(|| MissingState(format!("ACCOUNT_NOT_IN_TRACER_OUTPUT:{address}")))
    }
    fn code_by_hash(&mut self, hash: B256) -> Result<Bytecode, Self::Error> {
        self.code_reads += 1;
        self.code
            .get(&hash)
            .cloned()
            .ok_or_else(|| MissingState(format!("CODE_NOT_IN_TRACER_OUTPUT:{hash}")))
    }
    fn storage(&mut self, address: Address, index: U256) -> Result<U256, Self::Error> {
        self.storage_reads += 1;
        self.storage.get(&(address, index)).copied().ok_or_else(|| {
            MissingState(format!(
                "STORAGE_SLOT_NOT_IN_TRACER_OUTPUT:{address}:{index:#x}"
            ))
        })
    }
    fn block_hash(&mut self, number: u64) -> Result<B256, Self::Error> {
        self.block_hash_reads += 1;
        Err(MissingState(format!("BLOCK_HASH_NOT_CAPTURED:{number}")))
    }
}

fn hex_bytes(text: &str) -> Result<Vec<u8>, Box<dyn Error>> {
    Ok(alloy_primitives::hex::decode(
        text.strip_prefix("0x").unwrap_or(text),
    )?)
}
fn parse_u256(text: &str) -> Result<U256, Box<dyn Error>> {
    Ok(U256::from_str_radix(
        text.strip_prefix("0x").unwrap_or(text),
        16,
    )?)
}
fn quantity(value: &serde_json::Value, key: &str) -> Result<u64, Box<dyn Error>> {
    let text = value
        .get(key)
        .and_then(|v| v.as_str())
        .ok_or("missing quantity")?;
    Ok(u64::from_str_radix(
        text.strip_prefix("0x").unwrap_or(text),
        16,
    )?)
}
fn address(value: &serde_json::Value, key: &str) -> Result<Address, Box<dyn Error>> {
    Ok(value
        .get(key)
        .and_then(|v| v.as_str())
        .ok_or("missing address")?
        .parse()?)
}
fn word(value: &serde_json::Value, key: &str) -> Result<B256, Box<dyn Error>> {
    Ok(value
        .get(key)
        .and_then(|v| v.as_str())
        .ok_or("missing hash")?
        .parse()?)
}

fn main() -> Result<(), Box<dyn Error>> {
    let input: Input = serde_json::from_slice(&fs::read(
        std::env::args().nth(1).ok_or("input json required")?,
    )?)?;
    let raw = hex_bytes(&input.transaction.raw_eip2718)?;
    let mut raw_cursor = raw.as_slice();
    let envelope =
        TxEnvelope::decode_2718(&mut raw_cursor).map_err(|e| format!("decode tx: {e:?}"))?;
    if !raw_cursor.is_empty() {
        return Err("trailing tx bytes".into());
    }
    let recovered = envelope
        .recover_signer()
        .map_err(|e| format!("recover signature: {e:?}"))?;
    if recovered.to_string().to_lowercase()
        != input
            .transaction
            .signature_recovered_from_source
            .to_lowercase()
    {
        return Err("recovered signer differs from fullblock `from`".into());
    }
    if keccak256(&raw).to_string().to_lowercase() != input.transaction.hash.to_lowercase() {
        return Err("reconstructed tx hash mismatch".into());
    }
    let block = &input.block;
    let block_env = BlockEnv {
        number: U256::from(quantity(block, "number")?),
        beneficiary: address(block, "miner")?,
        timestamp: U256::from(quantity(block, "timestamp")?),
        gas_limit: quantity(block, "gasLimit")?,
        basefee: quantity(block, "baseFeePerGas")?,
        difficulty: parse_u256(
            block
                .get("difficulty")
                .and_then(|v| v.as_str())
                .ok_or("difficulty missing")?,
        )?,
        prevrandao: Some(word(block, "mixHash")?),
        blob_excess_gas_and_price: None,
        slot_num: 0,
    };
    let access_list = envelope
        .access_list()
        .map(|list| {
            list.0
                .iter()
                .map(|item| revm::context::transaction::AccessListItem {
                    address: item.address,
                    storage_keys: item.storage_keys.clone(),
                })
                .collect::<Vec<_>>()
                .into()
        })
        .unwrap_or_default();
    let tx = TxEnv {
        tx_type: envelope.tx_type() as u8,
        caller: recovered,
        gas_limit: envelope.gas_limit(),
        gas_price: envelope.max_fee_per_gas(),
        kind: envelope.to().map(TxKind::Call).unwrap_or(TxKind::Create),
        value: envelope.value(),
        data: envelope.input().clone(),
        nonce: envelope.nonce(),
        chain_id: envelope.chain_id(),
        access_list,
        gas_priority_fee: envelope.max_priority_fee_per_gas(),
        blob_hashes: Vec::new(),
        max_fee_per_blob_gas: 0,
        authorization_list: Vec::new(),
    };
    let mut db = StrictDb::from_input(&input)?;
    let start = Instant::now();
    let mut context = Context::mainnet();
    // Shanghai is selected explicitly because the captured L2 header lacks
    // excessBlobGas; this is a bounded EVM diagnostic, not a claim about Nitro fork parity.
    context.cfg.spec = SpecId::SHANGHAI;
    context.cfg.chain_id = envelope.chain_id().ok_or("signed tx chain id absent")?;
    let mut evm = context
        .with_block(block_env)
        .with_db(&mut db)
        .build_mainnet();
    let result = evm.transact(tx);
    let elapsed_ns = start.elapsed().as_nanos();
    match result {
        Ok(output) => {
            let state = output.state;
            let result = output.result;
            let state_changes: Vec<_> = state.iter().map(|(addr, account)| {
                let original = account.original_info();
                let changed_slots: Vec<_> = account.storage.iter().filter_map(|(slot, value)| {
                    (value.original_value != value.present_value).then(|| serde_json::json!({
                        "slot":format!("{slot:#x}"),"old":format!("{:#x}",value.original_value),
                        "new":format!("{:#x}",value.present_value)
                    }))
                }).collect();
                serde_json::json!({"address":addr.to_string(),"original_balance":format!("{:#x}",original.balance),
                    "new_balance":format!("{:#x}",account.info.balance),"original_nonce":original.nonce,
                    "new_nonce":account.info.nonce,"storage_changes":changed_slots})
            }).collect();
            println!(
                "{}",
                serde_json::json!({
                    "schema":"feed_arbos_probe.ordinary_replay_result.v1",
                    "source_block":input.source.block_hash,"parent_hash":input.source.parent_hash,
                    "source_capture_sha256":input.source.sha256,"transaction_hash":input.transaction.hash,
                    "replay_stage":"ordinary tx prestate; posthoc diagnostic; no parent-anchor claim",
                    "executor":"revm 43.0.3 Mainnet Shanghai rules; candidate header has no excessBlobGas; Nitro-specific precompile/system semantics not installed",
                    "status":if result.is_success(){"SUCCESS"}else if matches!(result, revm::context::result::ExecutionResult::Revert{..}){"REVERT"}else{"HALT"},
                    "gas_used":result.tx_gas_used(),"elapsed_ns":elapsed_ns,"elapsed_ms":elapsed_ns as f64/1_000_000.0,
                    "state_accounts_changed":state.len(),"state_changes":state_changes,
                    "db_reads":{"basic":db.basic_reads,"storage":db.storage_reads,"code":db.code_reads,"block_hash":db.block_hash_reads},
                    "attempted":true,"qualified":false,"net_claim":false,
                    "result_debug":format!("{result:?}")
                })
            );
        }
        Err(error) => println!(
            "{}",
            serde_json::json!({
                "schema":"feed_arbos_probe.ordinary_replay_result.v1",
                "source_block":input.source.block_hash,"parent_hash":input.source.parent_hash,
                "source_capture_sha256":input.source.sha256,"transaction_hash":input.transaction.hash,
                "replay_stage":"ordinary tx prestate; posthoc diagnostic; no parent-anchor claim",
                "executor":"revm 43.0.3 Mainnet Shanghai rules; candidate header has no excessBlobGas; Nitro-specific precompile/system semantics not installed",
                "status":"BLOCKED_OR_ERROR","elapsed_ns":elapsed_ns,"attempted":true,
                "qualified":false,"net_claim":false,"error":format!("{error:?}"),
                "db_reads":{"basic":db.basic_reads,"storage":db.storage_reads,"code":db.code_reads,"block_hash":db.block_hash_reads}
            })
        ),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn empty_db() -> StrictDb {
        StrictDb {
            accounts: HashMap::new(),
            code: HashMap::new(),
            storage: HashMap::new(),
            basic_reads: 0,
            storage_reads: 0,
            code_reads: 0,
            block_hash_reads: 0,
        }
    }

    #[test]
    fn missing_account_is_not_converted_to_absent() {
        let mut db = empty_db();
        let err = db.basic(Address::ZERO).unwrap_err();
        assert!(err.to_string().starts_with("ACCOUNT_NOT_IN_TRACER_OUTPUT:"));
    }

    #[test]
    fn missing_storage_is_not_converted_to_zero() {
        let mut db = empty_db();
        let err = db.storage(Address::ZERO, U256::ZERO).unwrap_err();
        assert!(err
            .to_string()
            .starts_with("STORAGE_SLOT_NOT_IN_TRACER_OUTPUT:"));
    }

    #[test]
    fn missing_block_hash_is_not_converted_to_zero() {
        let mut db = empty_db();
        let err = db.block_hash(123).unwrap_err();
        assert_eq!(err.to_string(), "BLOCK_HASH_NOT_CAPTURED:123");
    }
}
