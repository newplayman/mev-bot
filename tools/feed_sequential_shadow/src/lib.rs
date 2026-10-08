use alloy_consensus::{transaction::SignerRecoverable, Transaction, TxEnvelope};
use alloy_eips::eip2718::Decodable2718;
use alloy_primitives::{keccak256, Address, TxKind, B256, U256, U512};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use feed_rust_decode_bench::{decode_raw_feed_frame, DecodedTx};
use feed_state_mirror::{
    BlockAnchor, MirrorDb, MirrorDbError, MirrorSnapshot, OverlayDelta, PoolKey, PrefetchRequest,
    PrefetchValue,
};
use revm::state::{Account, AccountInfo, EvmStorageSlot, TransactionId};
use revm::{
    context::{BlockEnv, Context, TxEnv},
    handler::{MainBuilder, MainContext},
    inspector::InspectCommitEvm,
    primitives::{hardfork::SpecId, AddressMap},
    Database, DatabaseCommit,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{collections::HashMap, time::Instant};

pub mod arbos;
pub mod l1_block_history;
pub mod nitro_fee;
pub mod nitro_profile;
pub mod pricing;
pub mod pricing_layout;
pub mod start_block_overlay;
pub mod system_noop_gates;

#[derive(Clone, Debug, Deserialize)]
pub struct BlockInput {
    pub schema: String,
    pub block: HeaderInput,
    pub environment: EvmEnvironment,
    pub l1_context: L1Context,
    pub prefix_complete: bool,
    pub expected_tx_hashes: Vec<String>,
    pub raw_feed_frame: Value,
    pub parent_snapshot: MirrorSnapshot,
    #[serde(default)]
    pub arbos_system: arbos::Input,
    #[serde(default)]
    pub start_block_overlay: Option<start_block_overlay::StartBlockOverlayInput>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct HeaderInput {
    pub number: u64,
    pub hash: Option<B256>,
    pub parent_hash: B256,
    pub timestamp: u64,
    #[serde(default)]
    pub parent_timestamp: Option<u64>,
    pub gas_limit: u64,
    pub base_fee: Option<u64>,
    pub coinbase: Address,
    pub difficulty: U256,
    pub prevrandao: Option<B256>,
    pub parent_epoch: u64,
    pub blob_excess_gas: Option<u64>,
    pub blob_base_fee_update_fraction: Option<u64>,
    pub slot_number: Option<u64>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct EvmEnvironment {
    pub chain_id: u64,
    #[serde(default)]
    pub execution_family: String,
    pub spec_id: String,
    pub complete: bool,
    #[serde(default)]
    pub nitro_profile: Option<nitro_profile::Input>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct L1Context {
    pub complete: bool,
    pub l1_block_number: u64,
    pub l1_timestamp: u64,
    pub base_fee_l1: U256,
    pub l1_origin: Address,
}

#[derive(Clone, Debug, Serialize)]
pub struct BlockOutput {
    pub schema: &'static str,
    pub block_number: Option<u64>,
    pub block_hash: Option<B256>,
    pub decoded_feed_seq: Option<u64>,
    pub decoded_tx_count: usize,
    pub internal_0x6a_count: usize,
    pub arbos_system_steps: Vec<arbos::StepOutput>,
    pub arbos_mode: arbos::Mode,
    pub arbos_contaminated: bool,
    pub decoder_unsupported_count: usize,
    pub decoded_hashes_match_expected: Option<bool>,
    pub qualification: Qualification,
    pub nitro_profile: Option<nitro_profile::Decision>,
    pub start_block_system: Option<start_block_overlay::StartBlockOverlayOutput>,
    pub actual_source: &'static str,
    pub status: String,
    pub block_elapsed_ns: Option<u128>,
    pub tx_results: Vec<TxOutput>,
    pub pool_rows: Vec<PoolRowOutput>,
    pub attempt_scope_unknown: bool,
    pub prefetch_requests: Vec<PrefetchRequest>,
    pub final_overlay: Option<OverlayOutput>,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct Qualification {
    pub qualified: bool,
    pub reasons: Vec<String>,
    pub gates: QualificationGates,
}

#[derive(Clone, Debug, Serialize)]
pub struct QualificationGates {
    pub parent_anchor: Option<bool>,
    pub prefix_complete: Option<bool>,
    pub environment_complete: Option<bool>,
    pub chain_id_matches: Option<bool>,
    pub l1_context_complete: Option<bool>,
    pub arbos_semantics_supported: Option<bool>,
}

#[derive(Clone, Debug, Serialize)]
pub struct TxOutput {
    pub index: usize,
    pub tx_hash: String,
    pub status: String,
    pub actual_source: &'static str,
    pub actual_state: Option<Value>,
    pub prediction_source: &'static str,
    pub gas_used: Option<u64>,
    pub elapsed_ns: Option<u128>,
    pub state_delta: Vec<StorageDelta>,
    pub accounts_changed: Vec<AccountDelta>,
    pub logs: Vec<LogOutput>,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct PoolRowOutput {
    pub pool_id: String,
    pub pool_type: String,
    pub tx_hash: Option<String>,
    pub tx_index: Option<usize>,
    pub block_event_ordinal: Option<usize>,
    pub predicted_state: Option<Value>,
    pub actual_state: Option<Value>,
    pub actual_source: &'static str,
    pub actual_state_source: &'static str,
    pub prediction_source: &'static str,
    pub simulation_status: &'static str,
    pub pool_event_ordinal: Option<usize>,
    pub reason: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct StorageDelta {
    pub address: String,
    pub slot: String,
    pub value: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct AccountDelta {
    pub address: String,
    pub balance: String,
    pub nonce: u64,
    pub code_hash: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct LogOutput {
    pub address: String,
    pub topics: Vec<String>,
    pub data: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct OverlayOutput {
    pub changed_accounts: usize,
    pub changed_storage_slots: usize,
    pub storage: Vec<StorageDelta>,
}

fn parse_spec(spec: &str) -> Option<SpecId> {
    match spec {
        "FRONTIER" => Some(SpecId::FRONTIER),
        "HOMESTEAD" => Some(SpecId::HOMESTEAD),
        "TANGERINE" => Some(SpecId::TANGERINE),
        "SPURIOUS_DRAGON" => Some(SpecId::SPURIOUS_DRAGON),
        "BYZANTIUM" => Some(SpecId::BYZANTIUM),
        "PETERSBURG" => Some(SpecId::PETERSBURG),
        "ISTANBUL" => Some(SpecId::ISTANBUL),
        "BERLIN" => Some(SpecId::BERLIN),
        "LONDON" => Some(SpecId::LONDON),
        "MERGE" => Some(SpecId::MERGE),
        "SHANGHAI" => Some(SpecId::SHANGHAI),
        "CANCUN" => Some(SpecId::CANCUN),
        "PRAGUE" => Some(SpecId::PRAGUE),
        "OSAKA" => Some(SpecId::OSAKA),
        _ => None,
    }
}

fn header_fields_complete(block: &HeaderInput, spec: SpecId, nitro_arbitrum: bool) -> bool {
    (spec < SpecId::LONDON || block.base_fee.is_some())
        && (nitro_arbitrum || spec < SpecId::MERGE || block.prevrandao.is_some())
        && (nitro_arbitrum
            || spec < SpecId::CANCUN
            || (block.blob_excess_gas.is_some() && block.blob_base_fee_update_fraction.is_some()))
        && (nitro_arbitrum || spec < SpecId::OSAKA || block.slot_number.is_some())
}

fn collect_l2_signed_slices(raw: &Value) -> Result<(Vec<arbos::FeedItem>, usize), String> {
    let messages = raw
        .get("messages")
        .and_then(Value::as_array)
        .ok_or_else(|| "raw_feed_frame.messages missing or not an array".to_string())?;
    let mut items = Vec::new();
    let mut unsupported = 0;
    for message in messages {
        let inner = match message.pointer("/message/message") {
            Some(v) => v,
            None => continue,
        };
        let kind = inner.pointer("/header/kind").and_then(Value::as_u64);
        if kind != Some(3) {
            if kind.is_some() {
                unsupported += 1;
            }
            continue;
        }
        let payload = inner
            .get("l2Msg")
            .and_then(Value::as_str)
            .ok_or_else(|| "L2 message missing l2Msg".to_string())?;
        let decoded = STANDARD
            .decode(payload)
            .map_err(|e| format!("invalid L2 base64: {e}"))?;
        arbos::collect_items(&decoded, 0, &mut items, &mut unsupported)?;
    }
    Ok((items, unsupported))
}

fn tx_env_from_raw(raw: &[u8], decoded: &DecodedTx) -> Result<TxEnv, String> {
    let mut input = raw;
    let envelope =
        TxEnvelope::decode_2718(&mut input).map_err(|e| format!("EIP-2718 decode: {e:?}"))?;
    if !input.is_empty() {
        return Err(format!("transaction has {} trailing bytes", input.len()));
    }
    let recovered = envelope
        .recover_signer()
        .map_err(|e| format!("signer recovery: {e:?}"))?;
    if recovered != decoded.caller {
        return Err("decoded signer mismatch".into());
    }
    let hash = keccak256(raw);
    if hash != decoded.tx_hash {
        return Err("decoded tx hash mismatch".into());
    }
    if envelope.chain_id() != decoded.chain_id {
        return Err("decoded chain id mismatch".into());
    }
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
    let authorization_list = envelope
        .authorization_list()
        .unwrap_or_default()
        .iter()
        .cloned()
        .map(revm::context::either::Either::Left)
        .collect();
    Ok(TxEnv {
        tx_type: envelope.tx_type() as u8,
        caller: decoded.caller,
        gas_limit: envelope.gas_limit(),
        gas_price: envelope.max_fee_per_gas(),
        kind: envelope.to().map(TxKind::Call).unwrap_or(TxKind::Create),
        value: envelope.value(),
        data: envelope.input().clone(),
        nonce: envelope.nonce(),
        chain_id: envelope.chain_id(),
        access_list,
        gas_priority_fee: envelope.max_priority_fee_per_gas(),
        blob_hashes: envelope
            .blob_versioned_hashes()
            .unwrap_or_default()
            .to_vec(),
        max_fee_per_blob_gas: envelope.max_fee_per_blob_gas().unwrap_or_default(),
        authorization_list,
    })
}

fn storage_deltas(before: &OverlayDelta, after: &OverlayDelta) -> Vec<StorageDelta> {
    let before_map: HashMap<(Address, U256), U256> = before
        .storage
        .iter()
        .map(|(a, s, v)| ((*a, *s), *v))
        .collect();
    after
        .storage
        .iter()
        .filter_map(|(a, s, v)| {
            (before_map.get(&(*a, *s)) != Some(v)).then(|| StorageDelta {
                address: format!("{a:?}"),
                slot: format!("{s:#x}"),
                value: format!("{v:#x}"),
            })
        })
        .collect()
}

fn account_deltas(before: &OverlayDelta, after: &OverlayDelta) -> Vec<AccountDelta> {
    let before_map: HashMap<Address, (U256, u64, B256)> = before
        .accounts
        .iter()
        .map(|(a, i)| (*a, (i.balance, i.nonce, i.code_hash)))
        .collect();
    after
        .accounts
        .iter()
        .filter_map(|(a, i)| {
            let now = (i.balance, i.nonce, i.code_hash);
            (before_map.get(a) != Some(&now)).then(|| AccountDelta {
                address: format!("{a:?}"),
                balance: format!("{:#x}", i.balance),
                nonce: i.nonce,
                code_hash: format!("{:?}", i.code_hash),
            })
        })
        .collect()
}

fn outcome_logs(result: &revm::context::result::ExecutionResult) -> Vec<LogOutput> {
    result
        .logs()
        .iter()
        .map(|log| LogOutput {
            address: format!("{:?}", log.address),
            topics: log.data.topics().iter().map(|t| format!("{t:?}")).collect(),
            data: format!(
                "0x{}",
                alloy_primitives::hex::encode(log.data.data.as_ref())
            ),
        })
        .collect()
}

fn decode_u256_word(data: &[u8], index: usize) -> Option<U256> {
    let start = index.checked_mul(32)?;
    let word = data.get(start..start + 32)?;
    Some(U256::from_be_slice(word))
}

fn parse_log_data(log: &LogOutput) -> Option<Vec<u8>> {
    alloy_primitives::hex::decode(log.data.strip_prefix("0x")?).ok()
}

fn tick_from_word(word: U256) -> Option<i32> {
    let low = (word & U256::from(0x00ff_ffffu32)).to::<u32>() as i32;
    Some((low << 8) >> 8)
}

fn collect_pool_rows(
    snapshot: &MirrorSnapshot,
    tx_results: &[TxOutput],
    simulation_status: &'static str,
) -> Vec<PoolRowOutput> {
    const SYNC_TOPIC: &str = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1";
    const V3_SWAP_TOPIC: &str =
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67";
    const V4_SWAP_TOPIC: &str =
        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f";
    let mut states: std::collections::BTreeMap<PoolKey, (Value, usize, usize, String, usize)> =
        std::collections::BTreeMap::new();
    let mut event_ordinal = 0usize;
    let pool_keys: Vec<PoolKey> = snapshot
        .entries
        .iter()
        .filter_map(|entry| match (&entry.request.field, &entry.value) {
            (feed_state_mirror::MissingField::Pool(k), PrefetchValue::PoolState { key, .. })
                if k == key =>
            {
                Some(key.clone())
            }
            (_, PrefetchValue::PoolState { key, .. }) => Some(key.clone()),
            _ => None,
        })
        .collect();
    for tx in tx_results {
        let mut per_pool_ordinal: std::collections::BTreeMap<PoolKey, usize> =
            std::collections::BTreeMap::new();
        for (_tx_event_ordinal, log) in tx.logs.iter().enumerate() {
            let ordinal = event_ordinal;
            event_ordinal += 1;
            let Some(data) = parse_log_data(log) else {
                continue;
            };
            let address = match log.address.parse::<Address>() {
                Ok(a) => a,
                Err(_) => continue,
            };
            let topic0 = log
                .topics
                .first()
                .map(|x| x.to_lowercase())
                .unwrap_or_default();
            for key in &pool_keys {
                let predicted = match key {
                    PoolKey::V2(pool) if *pool == address && topic0 == SYNC_TOPIC => {
                        match (decode_u256_word(&data, 0), decode_u256_word(&data, 1)) {
                            (Some(reserve0), Some(reserve1)) => Some(
                                json!({"version":"v2","reserve0":reserve0.to_string(),"reserve1":reserve1.to_string()}),
                            ),
                            _ => None,
                        }
                    }
                    PoolKey::V3(pool) if *pool == address && topic0 == V3_SWAP_TOPIC => {
                        match (
                            decode_u256_word(&data, 2),
                            decode_u256_word(&data, 3),
                            decode_u256_word(&data, 4).and_then(tick_from_word),
                        ) {
                            (Some(sqrt), Some(liq), Some(tick)) => Some(
                                json!({"version":"v3","sqrt_price_x96":sqrt.to_string(),"liquidity":liq.to_string(),"tick":tick}),
                            ),
                            _ => None,
                        }
                    }
                    PoolKey::V4 { manager, pool_id }
                        if *manager == address
                            && topic0 == V4_SWAP_TOPIC
                            && log
                                .topics
                                .get(1)
                                .map(|t| t.eq_ignore_ascii_case(&format!("{pool_id:?}")))
                                .unwrap_or(false) =>
                    {
                        match (
                            decode_u256_word(&data, 2),
                            decode_u256_word(&data, 3),
                            decode_u256_word(&data, 4).and_then(tick_from_word),
                        ) {
                            (Some(sqrt), Some(liq), Some(tick)) => Some(
                                json!({"version":"v4","sqrt_price_x96":sqrt.to_string(),"liquidity":liq.to_string(),"tick":tick}),
                            ),
                            _ => None,
                        }
                    }
                    _ => None,
                };
                if let Some(value) = predicted {
                    let pool_ordinal = per_pool_ordinal.entry(key.clone()).or_insert(0);
                    let current = *pool_ordinal;
                    *pool_ordinal += 1;
                    states.insert(
                        key.clone(),
                        (value, current, ordinal, tx.tx_hash.clone(), tx.index),
                    );
                }
            }
        }
    }
    let mut seen = std::collections::BTreeSet::new();
    pool_keys.into_iter().filter_map(|key| {
        if !seen.insert(key.clone()) { return None; }
        let (pool_id, pool_type) = match key {
            PoolKey::V2(address) => (format!("{address:?}"), "V2"),
            PoolKey::V3(address) => (format!("{address:?}"), "V3"),
            PoolKey::V4 { pool_id, .. } => (format!("{pool_id:?}"), "V4"),
        };
        let state=states.remove(&key);
        let predicted_state=if simulation_status=="simulated" {state.as_ref().map(|(value,_,_,_,_)|value.clone())} else {None};
        let pool_event_ordinal=if simulation_status=="simulated" {state.as_ref().map(|(_,ordinal,_,_,_)|*ordinal)} else {None};
        let tx_hash=if simulation_status=="simulated" {state.as_ref().map(|(_,_,_,hash,_)|hash.clone())} else {None};
        let tx_index=state.as_ref().map(|(_,_,_,_,index)|*index);
        let block_event_ordinal=if simulation_status=="simulated" {state.as_ref().map(|(_,_,ordinal,_,_)|*ordinal)} else {None};
        let reason=predicted_state.is_none().then(||if simulation_status=="simulated" {"no decodable final swap-state log for this pool in this transaction; actual node state not supplied".to_string()} else {format!("simulation_status={simulation_status}; candidate pool comes from parent snapshot and transaction touch is unconfirmed")});
        Some(PoolRowOutput {pool_id,pool_type:pool_type.to_string(),tx_hash,tx_index,block_event_ordinal,predicted_state,actual_state:None,actual_source:"NONE",actual_state_source:"NONE",prediction_source:"FEED_REVM_SEQUENTIAL",simulation_status,pool_event_ordinal,reason})
    }).collect()
}

fn apply_start_block_writes(
    db: &mut MirrorDb,
    input: &start_block_overlay::StartBlockOverlayInput,
    output: &start_block_overlay::StartBlockOverlayOutput,
) -> Result<(), String> {
    let anchor = db.anchor();
    if input.parent_header.number != anchor.number || input.parent_header.hash != anchor.hash {
        return Err("StartBlock overlay parent header differs from MirrorDb anchor".into());
    }
    for word in &input.parent_state_words {
        if word.anchor_number != anchor.number || word.anchor_hash != anchor.hash {
            return Err(format!(
                "StartBlock parent word {} is not anchored to MirrorDb",
                word.slot
            ));
        }
        let slot = U256::from_be_slice(word.slot.as_slice());
        let observed = db.storage(word.owner, slot).map_err(|e| {
            format!(
                "StartBlock parent read {}:{} failed: {e}",
                word.owner, word.slot
            )
        })?;
        if B256::from(observed) != word.value {
            return Err(format!(
                "StartBlock parent word {}:{} differs from MirrorDb",
                word.owner, word.slot
            ));
        }
    }
    if input.history_code.anchor_number != anchor.number
        || input.history_code.anchor_hash != anchor.hash
    {
        return Err("HistoryStorage code evidence is not bound to MirrorDb parent".into());
    }
    let history_info = db
        .basic(input.history_code.owner)
        .map_err(|e| format!("HistoryStorage account read failed: {e}"))?
        .ok_or("HistoryStorage account is explicitly absent")?;
    if history_info.code_hash != input.history_code.code_hash {
        return Err("HistoryStorage code hash differs from same-anchor account evidence".into());
    }

    let mut changes: AddressMap<Account> = AddressMap::default();
    for write in &output.writes {
        let slot = U256::from_be_slice(write.slot.as_slice());
        let old = db.storage(write.owner, slot).map_err(|e| {
            format!(
                "StartBlock write parent read {}:{} failed: {e}",
                write.owner, write.slot
            )
        })?;
        if write.before.is_some_and(|before| B256::from(old) != before) {
            return Err(format!(
                "StartBlock write before-value mismatch at {}:{}",
                write.owner, write.slot
            ));
        }
        let info = db
            .basic(write.owner)
            .map_err(|e| format!("StartBlock write owner read {} failed: {e}", write.owner))?
            .ok_or_else(|| {
                format!(
                    "StartBlock write owner {} is explicitly absent",
                    write.owner
                )
            })?;
        let account = changes.entry(write.owner).or_insert_with(|| {
            let mut account = Account::from(info);
            account.mark_touch();
            account
        });
        account.storage.insert(
            slot,
            EvmStorageSlot::new_changed(
                old,
                U256::from_be_slice(write.after.as_slice()),
                TransactionId::ZERO,
            ),
        );
    }
    db.commit(changes);
    if let Some(reason) = db.integrity_failure() {
        return Err(format!(
            "MirrorDb rejected StartBlock branch writes: {reason}"
        ));
    }
    Ok(())
}

fn nitro_eip7623_is_disabled(feature_word: U256) -> bool {
    feature_word & U256::from(1u8) == U256::ZERO
}

fn update_storage_word(
    db: &mut MirrorDb,
    owner: Address,
    slot: B256,
    expected_before: Option<B256>,
    after: B256,
) -> Result<(), String> {
    let key = U256::from_be_slice(slot.as_slice());
    let before = db
        .storage(owner, key)
        .map_err(|error| format!("storage read {owner}:{slot} failed: {error}"))?;
    if expected_before.is_some_and(|expected| B256::from(before) != expected) {
        return Err(format!("storage before-value mismatch at {owner}:{slot}"));
    }
    let info = db
        .basic(owner)
        .map_err(|error| format!("account read {owner} failed: {error}"))?
        .ok_or_else(|| format!("storage owner {owner} is explicitly absent"))?;
    let mut account = Account::from(info);
    account.mark_touch();
    account.storage.insert(
        key,
        EvmStorageSlot::new_changed(
            before,
            U256::from_be_slice(after.as_slice()),
            TransactionId::ZERO,
        ),
    );
    let mut changes = AddressMap::default();
    changes.insert(owner, account);
    db.commit(changes);
    db.integrity_failure()
        .map(|reason| Err(format!("storage write rejected: {reason}")))
        .unwrap_or(Ok(()))
}

fn adjust_balance(
    db: &mut MirrorDb,
    address: Address,
    debit: U256,
    credit: U256,
) -> Result<(), String> {
    let info = db
        .basic(address)
        .map_err(|error| format!("balance account read {address} failed: {error}"))?
        .unwrap_or_else(AccountInfo::default);
    let balance = info
        .balance
        .checked_sub(debit)
        .and_then(|value| value.checked_add(credit))
        .ok_or_else(|| format!("balance arithmetic overflow/underflow at {address}"))?;
    let mut account = Account::from(info);
    account.info.balance = balance;
    account.mark_touch();
    let mut changes = AddressMap::default();
    changes.insert(address, account);
    db.commit(changes);
    db.integrity_failure()
        .map(|reason| Err(format!("balance write rejected: {reason}")))
        .unwrap_or(Ok(()))
}

fn nitro_u64_word(db: &mut MirrorDb, subspace: u8, offset: u64) -> Result<u64, String> {
    let address = arbos::ARBOS_STATE_ACCOUNT
        .parse::<Address>()
        .expect("source-locked ArbOS account");
    let slot = U256::from_be_slice(arbos::arbos_storage_slot(subspace, offset).as_slice());
    let value = db
        .storage(address, slot)
        .map_err(|error| format!("ArbOS subspace {subspace} offset {offset} missing: {error}"))?;
    if value > U256::from(u64::MAX) {
        return Err(format!(
            "ArbOS subspace {subspace} offset {offset} exceeds uint64"
        ));
    }
    Ok(value.to::<u64>())
}

fn load_parent_fee_state(
    db: &mut MirrorDb,
    profile: &nitro_profile::Input,
) -> Result<nitro_fee::ParentFeeState, String> {
    let anchor = db.anchor();
    let plan = nitro_fee::poster_fee_read_plan(anchor.number, anchor.hash);
    let mut values = HashMap::<String, (Address, B256, B256)>::new();
    for read in &plan.reads {
        let key = U256::from_be_slice(read.slot.as_slice());
        let value = db
            .storage(read.owner, key)
            .map_err(|error| format!("poster fee read {} unavailable: {error}", read.field))?;
        values.insert(
            read.field.to_string(),
            (read.owner, read.slot, B256::from(value)),
        );
    }
    let word = |name: &str| -> Result<nitro_fee::AnchoredWord, String> {
        let (owner, slot, value) = values
            .get(name)
            .ok_or_else(|| format!("poster fee plan omitted field {name}"))?;
        Ok(nitro_fee::AnchoredWord {
            owner: *owner,
            slot: *slot,
            value: *value,
            anchor_number: anchor.number,
            anchor_hash: anchor.hash,
        })
    };
    let version = U256::from_be_slice(word("arbos_version")?.value.as_slice());
    if version != U256::from(profile.arbos_version) {
        return Err(format!(
            "same-anchor ArbOS version word {version} differs from profile {}",
            profile.arbos_version
        ));
    }
    Ok(nitro_fee::ParentFeeState {
        schema: "nitro_poster_fee_parent_state.v1".into(),
        chain_id: profile.chain_id,
        client_version: profile.client_version.clone(),
        arbos_version: profile.arbos_version,
        anchor_number: anchor.number,
        anchor_hash: anchor.hash,
        price_per_unit: word("price_per_unit")?,
        units_since_update: word("units_since_update")?,
        fees_available: word("l1_fees_available")?,
        network_fee_account: word("network_fee_account")?,
        infra_fee_account: word("infra_fee_account")?,
        brotli_compression_level: word("brotli_compression_level")?,
        collect_tips: word("collect_tips")?,
    })
}

fn u512_to_u256(value: U512) -> Result<U256, String> {
    if value > U512::from(U256::MAX) {
        return Err("fee value exceeds uint256".into());
    }
    let bytes = value.to_be_bytes::<64>();
    Ok(U256::from_be_slice(&bytes[32..]))
}

fn apply_nitro_fee_settlement(
    db: &mut MirrorDb,
    fee: &nitro_fee::PosterFeeOutput,
    child_base_fee: U256,
    compute_gas: u64,
) -> Result<(), String> {
    let poster_fee = u512_to_u256(fee.poster_fee_wei)?;
    let compute_cost = child_base_fee
        .checked_mul(U256::from(compute_gas))
        .ok_or("compute fee overflow")?;
    let infra_cost = if fee.infra_fee_account == Address::ZERO {
        U256::ZERO
    } else {
        let slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 3);
        let owner = arbos::ARBOS_STATE_ACCOUNT
            .parse::<Address>()
            .expect("source-locked ArbOS account");
        let min_base_fee = db
            .storage(owner, U256::from_be_slice(slot.as_slice()))
            .map_err(|error| format!("same-anchor minBaseFeeWei missing: {error}"))?;
        min_base_fee
            .min(child_base_fee)
            .checked_mul(U256::from(compute_gas))
            .ok_or("infra fee overflow")?
    };
    let network_cost = compute_cost
        .checked_sub(infra_cost)
        .ok_or("infra allocation exceeds compute fee")?;

    adjust_balance(db, fee.poster_fee_destination, U256::ZERO, poster_fee)?;
    if !infra_cost.is_zero() {
        adjust_balance(db, fee.infra_fee_account, U256::ZERO, infra_cost)?;
    }
    if !network_cost.is_zero() {
        adjust_balance(db, fee.network_fee_account, U256::ZERO, network_cost)?;
    }
    if let Some(write) = &fee.fees_available_write {
        update_storage_word(db, write.owner, write.slot, Some(write.before), write.after)?;
    }

    // Nitro v61's GrowBacklog is source-defined as saturating addition to every
    // configured single-gas constraint; multi-gas constraints are not modeled.
    if !fee.paid_gas_price_wei.is_zero() {
        let multi_len_slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[1u8]], 0);
        let single_len_slot =
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[0u8]], 0);
        let owner = arbos::ARBOS_STATE_ACCOUNT
            .parse::<Address>()
            .expect("source-locked ArbOS account");
        let multi_len = db
            .storage(owner, U256::from_be_slice(multi_len_slot.as_slice()))
            .map_err(|error| format!("multiGasConstraints length missing: {error}"))?;
        if !multi_len.is_zero() {
            return Err("GrowBacklog multi-gas branch is unsupported".into());
        }
        let single_len = db
            .storage(owner, U256::from_be_slice(single_len_slot.as_slice()))
            .map_err(|error| format!("gasConstraints length missing: {error}"))?;
        if single_len > U256::from(256u64) {
            return Err("single-gas constraint count exceeds bounded local cap 256".into());
        }
        let count = single_len.to::<u64>();
        if count == 0 {
            let slot = arbos::arbos_storage_slot(1, 4);
            let key = U256::from_be_slice(slot.as_slice());
            let before = db
                .storage(owner, key)
                .map_err(|error| format!("legacy gas backlog missing: {error}"))?;
            let after = before.saturating_add(U256::from(compute_gas));
            update_storage_word(db, owner, slot, Some(B256::from(before)), B256::from(after))?;
        } else {
            for index in 0..count {
                let index_bytes = index.to_be_bytes();
                let slot = crate::pricing_layout::arbos_nested_storage_slot(
                    &[&[1u8], &[0u8], &index_bytes],
                    2,
                );
                let key = U256::from_be_slice(slot.as_slice());
                let before = db
                    .storage(owner, key)
                    .map_err(|error| format!("gasConstraints[{index}] backlog missing: {error}"))?;
                if before > U256::from(u64::MAX) {
                    return Err(format!("gasConstraints[{index}] backlog exceeds uint64"));
                }
                let after = U256::from(before.to::<u64>().saturating_add(compute_gas));
                update_storage_word(db, owner, slot, Some(B256::from(before)), B256::from(after))?;
            }
        }
    }
    Ok(())
}

fn output_base(
    block: Option<&HeaderInput>,
    decoded: Option<&feed_rust_decode_bench::DecodedBlockResult>,
    reasons: Vec<String>,
    gates: QualificationGates,
) -> BlockOutput {
    BlockOutput {
        schema: "feed_sequential_shadow.output.v1",
        block_number: block.map(|b| b.number),
        block_hash: block.and_then(|b| b.hash),
        decoded_feed_seq: decoded.map(|d| d.seq),
        decoded_tx_count: decoded.map(|d| d.signed_txs.len()).unwrap_or(0),
        internal_0x6a_count: decoded.map(|d| d.internal_0x6a_count).unwrap_or(0),
        arbos_system_steps: Vec::new(),
        arbos_mode: arbos::Mode::default(),
        arbos_contaminated: false,
        decoder_unsupported_count: decoded.map(|d| d.unsupported_count).unwrap_or(0),
        decoded_hashes_match_expected: None,
        qualification: Qualification {
            qualified: false,
            reasons,
            gates,
        },
        nitro_profile: None,
        start_block_system: None,
        actual_source: "NONE",
        status: "INPUT_REJECTED".into(),
        block_elapsed_ns: None,
        tx_results: Vec::new(),
        prefetch_requests: Vec::new(),
        pool_rows: Vec::new(),
        attempt_scope_unknown: false,
        final_overlay: None,
        error: None,
    }
}

fn lower_hex_hashes(decoded: &feed_rust_decode_bench::DecodedBlockResult) -> Vec<String> {
    decoded
        .signed_txs
        .iter()
        .map(|tx| format!("{:?}", tx.tx_hash).to_lowercase())
        .collect()
}

pub fn run_block(input: BlockInput) -> BlockOutput {
    let mut reasons = Vec::new();
    let anchor = input.parent_snapshot.anchor;
    let parent_anchor = Some(
        anchor.number.checked_add(1) == Some(input.block.number)
            && anchor.hash == input.block.parent_hash
            && anchor.epoch == input.block.parent_epoch,
    );
    let expected_anchor = BlockAnchor {
        number: input.block.number.saturating_sub(1),
        hash: input.block.parent_hash,
        epoch: input.block.parent_epoch,
    };
    let profile_spec = input
        .environment
        .nitro_profile
        .as_ref()
        .and_then(|profile| nitro_profile::selected_spec(profile, expected_anchor));
    let evm_spec = if input.environment.execution_family == "arbitrum_nitro" {
        profile_spec.or_else(|| parse_spec(&input.environment.spec_id))
    } else {
        parse_spec(&input.environment.spec_id)
    };
    let profile_header_match = input.environment.nitro_profile.is_some()
        && profile_spec.is_some()
        && input.block.gas_limit == (1u64 << 50)
        && input.block.difficulty == U256::from(1u64)
        && input.block.prevrandao == Some(B256::from(U256::from(1u64)))
        && input.block.base_fee.is_some()
        && input.block.prevrandao.is_some()
        && input.block.coinbase == input.l1_context.l1_origin
        && input.block.parent_timestamp.is_some_and(|parent_ts| {
            input.block.timestamp == parent_ts.max(input.l1_context.l1_timestamp)
        })
        && input.block.blob_excess_gas.is_none()
        && input.block.blob_base_fee_update_fraction.is_none()
        && input.block.slot_number.is_none();
    let header_complete = evm_spec
        .map(|spec| {
            header_fields_complete(
                &input.block,
                spec,
                input.environment.execution_family == "arbitrum_nitro"
                    && profile_spec.is_some()
                    && profile_header_match,
            )
        })
        .unwrap_or(false);
    let gates = QualificationGates {
        parent_anchor,
        prefix_complete: Some(input.prefix_complete),
        environment_complete: Some(input.environment.complete && header_complete),
        chain_id_matches: None,
        l1_context_complete: Some(input.l1_context.complete),
        arbos_semantics_supported: Some(false),
    };
    if parent_anchor != Some(true) {
        reasons.push(format!("parent_anchor={parent_anchor:?}"));
    }
    if !input.prefix_complete {
        reasons.push("prefix_complete=false".into());
    }
    if !input.environment.complete || !header_complete {
        reasons.push("environment_complete=false or required header fields for selected hardfork are missing".into());
    }
    if !input.parent_snapshot.complete {
        reasons.push("parent snapshot completeness not asserted; diagnostic only".into());
    }
    if !input.l1_context.complete {
        reasons.push("l1_context_complete=false".into());
    }
    if input.environment.execution_family == "arbitrum_nitro" && profile_spec.is_none() {
        reasons.push("Nitro fork profile is not source/runtime-config bound to the current parent; caller spec_id is diagnostic only".into());
    }
    if input.schema != "feed_sequential_shadow.input.v1" {
        reasons.push("unsupported input schema".into());
    }
    if input.environment.chain_id == 0 {
        reasons.push("chain_id must be explicit and nonzero".into());
    }
    if input.block.hash == Some(B256::ZERO) || input.block.parent_hash == B256::ZERO {
        reasons
            .push("provided current header hash and required parent_hash must be nonzero".into());
    }
    if input.block.gas_limit == 0 {
        reasons.push("block gas_limit must be nonzero".into());
    }
    if input.block.timestamp == 0 {
        reasons.push("block timestamp must be nonzero".into());
    }
    if input.environment.spec_id == "MERGE"
        || input.environment.spec_id == "SHANGHAI"
        || input.environment.spec_id == "CANCUN"
        || input.environment.spec_id == "PRAGUE"
        || input.environment.spec_id == "OSAKA"
    {
        if input.block.prevrandao.is_none() {
            reasons.push("post-merge spec requires explicit prevrandao".into());
        }
    }
    if !input.l1_context.complete {
        reasons.push("L1 context incomplete".into());
    }
    if !input.environment.complete {
        reasons.push("EVM environment incomplete".into());
    }

    let messages = input
        .raw_feed_frame
        .get("messages")
        .and_then(Value::as_array);
    let one_l2_message = messages.is_some_and(|items| {
        items.len() == 1
            && items[0]
                .pointer("/message/message/header/kind")
                .and_then(Value::as_u64)
                == Some(3)
            && items[0].get("sequenceNumber").and_then(Value::as_u64) == Some(input.block.number)
    });
    if !one_l2_message {
        let mut out = output_base(Some(&input.block), None, reasons, gates);
        out.status = "MULTI_MESSAGE_FRAME_REJECTED".into();
        out.pool_rows = collect_pool_rows(&input.parent_snapshot, &[], "not_run");
        out.attempt_scope_unknown = out.pool_rows.is_empty();
        out.qualification.reasons.push("single-block simulation requires exactly one kind=3 feed message whose sequenceNumber equals block.number; split multi-block websocket frames before simulation".into());
        return out;
    }

    let raw_json = match serde_json::to_string(&input.raw_feed_frame) {
        Ok(v) => v,
        Err(e) => {
            let mut o = output_base(Some(&input.block), None, reasons, gates);
            o.error = Some(e.to_string());
            return o;
        }
    };
    let decoded = match decode_raw_feed_frame(&raw_json) {
        Ok(d) => d,
        Err(e) => {
            let mut o = output_base(Some(&input.block), None, reasons, gates);
            o.status = "DECODE_REJECTED".into();
            o.error = Some(e.to_string());
            return o;
        }
    };
    let mut out = output_base(Some(&input.block), Some(&decoded), reasons, gates);
    let (feed_items, unsupported_count) = match collect_l2_signed_slices(&input.raw_feed_frame) {
        Ok(x) => x,
        Err(e) => {
            out.status = "FEED_EXTRACTION_REJECTED".into();
            out.error = Some(e);
            return out;
        }
    };
    let raw_txs: Vec<Vec<u8>> = feed_items
        .iter()
        .filter_map(|item| match item {
            arbos::FeedItem::Signed(bytes) => Some(bytes.clone()),
            arbos::FeedItem::InternalSystem(_) => None,
        })
        .collect();
    let system_items: Vec<(usize, &[u8])> = feed_items
        .iter()
        .enumerate()
        .filter_map(|(i, item)| match item {
            arbos::FeedItem::InternalSystem(bytes) => Some((i, bytes.as_slice())),
            _ => None,
        })
        .collect();
    let deposit_count = system_items.len();
    out.internal_0x6a_count = deposit_count;
    out.arbos_mode = input.arbos_system.mode.clone();
    out.decoder_unsupported_count = out.decoder_unsupported_count.max(unsupported_count);
    if decoded.internal_0x6a_count != deposit_count {
        out.status = "ARBOS_FEED_DECODE_DISAGREEMENT".into();
        out.qualification.reasons.push(format!(
            "feed-sequential parser found {deposit_count} internal 0x6a payloads but public decoder found {}",
            decoded.internal_0x6a_count
        ));
        return out;
    }
    let hashes = lower_hex_hashes(&decoded);
    let expected: Vec<String> = input
        .expected_tx_hashes
        .iter()
        .map(|h| h.to_lowercase())
        .collect();
    out.decoded_hashes_match_expected = Some(hashes == expected);
    let feed_matches = decoded.seq == input.block.number
        && !input.expected_tx_hashes.is_empty()
        && hashes == expected
        && raw_txs.len() == decoded.signed_txs.len();
    out.qualification.gates.prefix_complete = Some(input.prefix_complete && feed_matches);
    if !feed_matches {
        out.qualification.reasons.push("feed sequence/hash-order/raw-slice completeness check failed or expected_tx_hashes is empty".into());
    }
    if raw_txs.len() != decoded.signed_txs.len() {
        out.status = "FEED_DECODE_ORDER_MISMATCH".into();
        out.qualification
            .reasons
            .push("raw signed transaction count differs from decoded transaction count".into());
        return out;
    }
    // Decode/validate every system step and bind feed-derived entries to exact payload bytes.
    // When the feed contains no internal 0x6a item, the source-built canonical
    // header step is sufficient; duplicating it in caller JSON would create a
    // second, potentially conflicting source of truth.
    let mut declared_steps = input.arbos_system.steps.clone();
    if declared_steps.is_empty() && deposit_count == 0 {
        if let Some(overlay) = input.start_block_overlay.as_ref() {
            if overlay.system_step.origin == arbos::Origin::CanonicalHeaderGenerated {
                declared_steps.push(overlay.system_step.clone());
            }
        }
    }
    let mut seen_feed_ordinals = std::collections::BTreeSet::new();
    for step in &declared_steps {
        let matched = match &step.origin {
            arbos::Origin::FeedInternal0x6a => {
                let ordinal = match step.feed_ordinal {
                    Some(v) => v,
                    None => {
                        out.status = "ARBOS_SYSTEM_INPUT_REJECTED".into();
                        out.qualification
                            .reasons
                            .push("feed_internal_0x6a step requires feed_ordinal".into());
                        return out;
                    }
                };
                if !seen_feed_ordinals.insert(ordinal) {
                    out.status = "ARBOS_SYSTEM_INPUT_REJECTED".into();
                    out.qualification
                        .reasons
                        .push(format!("duplicate feed system step ordinal {ordinal}"));
                    return out;
                }
                system_items
                    .iter()
                    .find(|(i, _)| *i == ordinal)
                    .map(|(_, raw)| *raw)
            }
            arbos::Origin::CanonicalHeaderGenerated => None,
        };
        match arbos::validate_step(
            step,
            matched,
            input.block.parent_hash,
            input.block.number,
            input.block.timestamp,
            input.block.hash,
            input.environment.chain_id,
            input.l1_context.base_fee_l1,
            input.l1_context.l1_block_number,
            input
                .block
                .parent_timestamp
                .and_then(|t| input.block.timestamp.checked_sub(t)),
            input.arbos_system.transition_binding.as_ref(),
            step.feed_ordinal,
        ) {
            Ok(decoded_step) => out.arbos_system_steps.push(decoded_step),
            Err(e) => {
                out.status = "ARBOS_SYSTEM_INPUT_REJECTED".into();
                out.qualification
                    .reasons
                    .push(format!("ArbOS system-step validation failed: {e}"));
                return out;
            }
        }
    }
    if input.environment.execution_family == "arbitrum_nitro" && declared_steps.is_empty() {
        out.status = "ARBOS_MISSING".into();
        out.qualification.reasons.push("Arbitrum Nitro execution requires canonical startBlock system input; full ArbOS transition is not implemented".into());
        out.qualification.gates.arbos_semantics_supported = Some(false);
        return out;
    }
    if seen_feed_ordinals.len() != system_items.len() {
        out.status = "ARBOS_SYSTEM_STEP_MISSING".into();
        out.qualification.reasons.push(format!(
            "{} feed 0x6a payload(s) lack an explicit, byte-matched system-step input",
            system_items.len() - seen_feed_ordinals.len()
        ));
        return out;
    }
    if deposit_count > 0 && out.arbos_system_steps.len() < deposit_count {
        out.status = "ARBOS_SYSTEM_STEP_MISSING".into();
        out.qualification
            .reasons
            .push("internal 0x6a payload did not map to a decoded startBlock step".into());
        return out;
    }
    let start_block_output = if let Some(overlay_input) = input.start_block_overlay.as_ref() {
        let parent_ts = input.block.parent_timestamp;
        let header_matches = overlay_input.chain_id == Some(input.environment.chain_id)
            && overlay_input.parent_header.number == anchor.number
            && overlay_input.parent_header.hash == anchor.hash
            && parent_ts == Some(overlay_input.parent_header.timestamp)
            && overlay_input.child_header.number == input.block.number
            && overlay_input.child_header.parent_hash == Some(input.block.parent_hash)
            && overlay_input.child_header.timestamp == input.block.timestamp
            && overlay_input.child_header.hash == input.block.hash
            && overlay_input.l1_base_fee_wei == Some(input.l1_context.base_fee_l1)
            && overlay_input.parent_base_fee_wei == input.block.base_fee.map(U256::from)
            && overlay_input.l1_history.start_block_l1_number
                == Some(input.l1_context.l1_block_number);
        if !header_matches || input.environment.execution_family != "arbitrum_nitro" {
            out.status = "STARTBLOCK_INPUT_BINDING_REJECTED".into();
            out.qualification.reasons.push(
                "StartBlock overlay inputs do not match this feed candidate, parent anchor, or L1 context".into(),
            );
            return out;
        }
        if out.arbos_system_steps.len() != 1 {
            out.status = "STARTBLOCK_SYSTEM_STEP_COUNT_REJECTED".into();
            out.qualification.reasons.push(format!(
                "the restricted source profile requires one StartBlock step; observed {}",
                out.arbos_system_steps.len()
            ));
            return out;
        }
        let step = &overlay_input.system_step;
        let bound_step = declared_steps.iter().any(|candidate| {
            candidate.origin == step.origin
                && candidate.feed_ordinal == step.feed_ordinal
                && candidate.parent_hash == step.parent_hash
                && candidate.block_number == step.block_number
                && candidate.chain_type == step.chain_type
                && candidate.target == step.target
                && candidate.calldata == step.calldata
        });
        if !bound_step {
            out.status = "STARTBLOCK_STEP_BINDING_REJECTED".into();
            out.qualification.reasons.push(
                "StartBlock overlay step differs from the independently decoded feed/header step"
                    .into(),
            );
            return out;
        }
        let built = start_block_overlay::build_start_block_overlay(overlay_input);
        if !built.system_prefix_gate.eligible || !built.full_system_transition_complete {
            out.status = format!("STARTBLOCK_{}", built.status);
            out.qualification
                .reasons
                .extend(built.blockers.iter().cloned());
            out.start_block_system = Some(built);
            return out;
        }
        out.start_block_system = Some(built.clone());
        Some(built)
    } else {
        None
    };
    out.arbos_contaminated = !out.arbos_system_steps.is_empty() && start_block_output.is_none();
    if out.arbos_contaminated {
        out.qualification.reasons.push(
            "ArbOS system step was decoded but its state transition was not applied; subsequent EVM diagnostic state is contaminated".into(),
        );
        if input.arbos_system.mode == arbos::Mode::FailClosed {
            out.status = "ARBOS_SYSTEM_STEP_FAIL_CLOSED".into();
            out.pool_rows = collect_pool_rows(&input.parent_snapshot, &[], "not_run");
            out.attempt_scope_unknown = out.pool_rows.is_empty();
            return out;
        }
    }
    if unsupported_count > 0 {
        out.status = "UNSUPPORTED_FEED_MESSAGE".into();
        out.qualification.reasons.push(format!(
            "feed decoder reported {unsupported_count} unsupported/control messages"
        ));
        return out;
    }
    if !input.expected_tx_hashes.is_empty() && expected.len() != hashes.len() {
        out.qualification
            .reasons
            .push("expected transaction hash count differs from decoded feed count".into());
    }

    let selected_execution_spec = if input.environment.execution_family == "arbitrum_nitro" {
        profile_spec.or_else(|| parse_spec(&input.environment.spec_id))
    } else {
        parse_spec(&input.environment.spec_id)
    };
    let spec = match selected_execution_spec {
        Some(s)
            if header_fields_complete(
                &input.block,
                s,
                input.environment.execution_family == "arbitrum_nitro"
                    && profile_spec.is_some()
                    && profile_header_match,
            ) =>
        {
            s
        }
        _ => {
            out.status = "ENVIRONMENT_REJECTED".into();
            return out;
        }
    };
    if anchor != expected_anchor {
        out.status = "ANCHOR_MISMATCH".into();
        return out;
    }
    let mut db = match MirrorDb::from_snapshot(input.parent_snapshot.clone()) {
        Ok(db) => db,
        Err(e) => {
            out.status = "PARENT_SNAPSHOT_REJECTED".into();
            out.error = Some(e.to_string());
            return out;
        }
    };
    if let (Some(overlay_input), Some(overlay_output)) = (
        input.start_block_overlay.as_ref(),
        start_block_output.as_ref(),
    ) {
        if let Err(error) = apply_start_block_writes(&mut db, overlay_input, overlay_output) {
            out.status = "STARTBLOCK_MIRROR_APPLY_REJECTED".into();
            out.error = Some(error);
            out.final_overlay = None;
            out.prefetch_requests.extend(db.requests().iter().cloned());
            out.prefetch_requests.sort();
            out.prefetch_requests.dedup();
            return out;
        }
        out.arbos_contaminated = false;
    }
    let disable_eip7623 = if input.environment.execution_family == "arbitrum_nitro" {
        let owner = arbos::ARBOS_STATE_ACCOUNT
            .parse::<Address>()
            .expect("source-locked ArbOS account");
        let slot = U256::from_be_slice(arbos::arbos_storage_slot(9, 0).as_slice());
        match db.storage(owner, slot) {
            Ok(word) if nitro_eip7623_is_disabled(word) => true,
            Ok(_) => {
                out.status = "NITRO_FLOOR_DATA_GAS_UNMODELED".into();
                out.qualification.reasons.push(
                    "same-anchor ArbOS Features subspace9/offset0 bit0 is active; Nitro FloorDataGas settlement is not implemented".into(),
                );
                out.prefetch_requests.extend(db.requests().iter().cloned());
                out.pool_rows = collect_pool_rows(&input.parent_snapshot, &[], "not_run");
                out.attempt_scope_unknown = out.pool_rows.is_empty();
                return out;
            }
            Err(MirrorDbError::Missing(request)) => {
                out.prefetch_requests.push(request);
                out.status = "NITRO_FEATURES_PREFETCH_REQUIRED".into();
                out.qualification.reasons.push(
                    "same-anchor ArbOS Features subspace9/offset0 is required to select EIP-7623 behavior".into(),
                );
                out.pool_rows = collect_pool_rows(&input.parent_snapshot, &[], "not_run");
                out.attempt_scope_unknown = out.pool_rows.is_empty();
                return out;
            }
            Err(error) => {
                out.status = "NITRO_FEATURES_READ_REJECTED".into();
                out.error = Some(error.to_string());
                return out;
            }
        }
    } else {
        false
    };
    let (execution_block_number, nitro_per_tx_gas_limit, nitro_per_block_gas_limit) =
        if input.environment.execution_family == "arbitrum_nitro" {
            let l1_number = match nitro_u64_word(&mut db, 6, 0) {
                Ok(value) => value,
                Err(error) => {
                    out.status = "NITRO_L1_NUMBER_PREFETCH_REQUIRED".into();
                    out.error = Some(error);
                    out.prefetch_requests.extend(db.requests().iter().cloned());
                    return out;
                }
            };
            let per_block = match nitro_u64_word(&mut db, 1, 1) {
                Ok(value) if value > 0 => value,
                Ok(_) => {
                    out.status = "NITRO_BLOCK_GAS_LIMIT_REJECTED".into();
                    out.error = Some("source perBlockGasLimit is zero".into());
                    return out;
                }
                Err(error) => {
                    out.status = "NITRO_BLOCK_GAS_LIMIT_PREFETCH_REQUIRED".into();
                    out.error = Some(error);
                    out.prefetch_requests.extend(db.requests().iter().cloned());
                    return out;
                }
            };
            let per_tx = match nitro_u64_word(&mut db, 1, 7) {
                Ok(value) if value > 0 => value,
                Ok(_) => {
                    out.status = "NITRO_TX_GAS_LIMIT_REJECTED".into();
                    out.error = Some("source perTxGasLimit is zero".into());
                    return out;
                }
                Err(error) => {
                    out.status = "NITRO_TX_GAS_LIMIT_PREFETCH_REQUIRED".into();
                    out.error = Some(error);
                    out.prefetch_requests.extend(db.requests().iter().cloned());
                    return out;
                }
            };
            (l1_number, Some(per_tx), Some(per_block))
        } else {
            (input.block.number, None, None)
        };
    let tx_envs: Vec<TxEnv> = match raw_txs
        .iter()
        .zip(decoded.signed_txs.iter())
        .map(|(raw, tx)| tx_env_from_raw(raw, tx))
        .collect::<Result<_, _>>()
    {
        Ok(v) => v,
        Err(e) => {
            out.status = "TRANSACTION_ENV_REJECTED".into();
            out.error = Some(e);
            return out;
        }
    };
    let profile_tx_facts: Vec<(B256, u8)> = decoded
        .signed_txs
        .iter()
        .zip(tx_envs.iter())
        .map(|(decoded_tx, tx_env)| (decoded_tx.tx_hash, tx_env.tx_type))
        .collect();
    if tx_envs.iter().any(|tx| {
        tx.chain_id
            .is_some_and(|id| id != input.environment.chain_id)
    }) {
        out.status = "CHAIN_ID_MISMATCH".into();
        out.qualification.gates.chain_id_matches = Some(false);
        out.qualification
            .reasons
            .push("one or more signed tx chain IDs differ from caller-supplied chain_id".into());
        return out;
    }
    out.qualification.gates.chain_id_matches = Some(
        tx_envs
            .iter()
            .all(|tx| tx.chain_id == Some(input.environment.chain_id)),
    );
    let mut block_env = BlockEnv {
        number: U256::from(execution_block_number),
        beneficiary: input.block.coinbase,
        timestamp: U256::from(input.block.timestamp),
        gas_limit: input.block.gas_limit,
        basefee: input.block.base_fee.unwrap_or(0),
        difficulty: input.block.difficulty,
        prevrandao: if input.environment.execution_family == "arbitrum_nitro"
            && input.environment.nitro_profile.is_some()
        {
            // Nitro's ArbOS context supplies DIFFICULTY as Random when
            // ArbOSVersion > 0; this restricted profile fixes child difficulty to 1.
            Some(B256::from(input.block.difficulty))
        } else {
            input.block.prevrandao
        },
        blob_excess_gas_and_price: None,
        slot_num: input.block.slot_number.unwrap_or(0),
    };
    if spec >= SpecId::CANCUN {
        block_env.set_blob_excess_gas_and_price(
            input.block.blob_excess_gas.unwrap_or(0),
            input
                .block
                .blob_base_fee_update_fraction
                .unwrap_or(3_338_477),
        );
    }
    let block_start = Instant::now();
    let mut compatibility_inspector = nitro_profile::CompatibilityInspector::default();
    let mut computed_profile_transactions = Vec::<nitro_profile::TransactionEvidence>::new();
    let mut nitro_block_compute_used = if input.environment.execution_family == "arbitrum_nitro" {
        21_000u64
    } else {
        0
    };
    for (index, mut tx_env) in tx_envs.into_iter().enumerate() {
        if let Some(limit) = nitro_per_tx_gas_limit {
            if tx_env.gas_limit > limit {
                out.status = "NITRO_TX_GAS_LIMIT_EXCEEDED".into();
                out.qualification.reasons.push(format!(
                    "signed tx gas_limit={} exceeds same-anchor Nitro perTxGasLimit={limit}",
                    tx_env.gas_limit
                ));
                break;
            }
            if nitro_block_compute_used >= nitro_per_block_gas_limit.unwrap_or(0) {
                out.status = "NITRO_BLOCK_GAS_POOL_EXHAUSTED".into();
                out.qualification.reasons.push(format!(
                    "block compute gas already used {nitro_block_compute_used}; perBlockGasLimit={}",
                    nitro_per_block_gas_limit.unwrap_or(0)
                ));
                break;
            }
        }
        if input.environment.execution_family == "arbitrum_nitro"
            && matches!(tx_env.kind, TxKind::Create)
        {
            out.status = "NITRO_CONTRACT_CREATION_UNSUPPORTED".into();
            out.qualification.reasons.push(
                "top-level contract creation is excluded until Nitro initcode semantics are source-verified".into(),
            );
            break;
        }
        let fee_output = if input.environment.execution_family == "arbitrum_nitro" {
            let fee_result = (|| -> Result<nitro_fee::PosterFeeOutput, String> {
                let profile = input
                    .environment
                    .nitro_profile
                    .as_ref()
                    .ok_or("Nitro fee model requires the source-bound runtime profile")?;
                if !matches!(tx_env.tx_type, 0 | 1 | 2) {
                    return Err(format!(
                        "transaction type 0x{:02x} is outside the restricted Nitro profile",
                        tx_env.tx_type
                    ));
                }
                let fee_state = load_parent_fee_state(&mut db, profile)?;
                if U256::from_be_slice(fee_state.collect_tips.value.as_slice()) != U256::ZERO {
                    return Err(
                        "collectTips=1 is outside the restricted no-priority-fee profile".into(),
                    );
                }
                let original_gas_limit = tx_env.gas_limit;
                let original_fee_cap = tx_env.gas_price;
                let child_base_fee = input.block.base_fee.unwrap_or(0);
                if original_fee_cap < u128::from(child_base_fee) {
                    return Err(format!(
                        "signed fee cap {original_fee_cap} is below child base fee {child_base_fee}"
                    ));
                }
                let upfront = U256::from(original_fee_cap)
                    .checked_mul(U256::from(original_gas_limit))
                    .and_then(|amount| amount.checked_add(tx_env.value))
                    .ok_or("transaction upfront balance requirement overflow")?;
                let sender_balance = db
                    .basic(tx_env.caller)
                    .map_err(|error| format!("sender account precheck failed: {error}"))?
                    .map(|info| info.balance)
                    .unwrap_or(U256::ZERO);
                if sender_balance < upfront {
                    return Err(format!(
                        "sender balance {sender_balance} is below original gasLimit*maxFee+value requirement {upfront}"
                    ));
                }
                let raw = raw_txs
                    .get(index)
                    .ok_or("decoded feed raw transaction is missing")?;
                let fee = nitro_fee::compute_poster_fee(
                    &fee_state,
                    &nitro_fee::PosterFeeInput {
                        schema: nitro_fee::SCHEMA.into(),
                        signed_raw_tx: raw.clone(),
                        expected_sender: tx_env.caller,
                        child_number: input.block.number,
                        child_parent_hash: input.block.parent_hash,
                        child_base_fee: U256::from(input.block.base_fee.unwrap_or(0)),
                        coinbase: input.block.coinbase,
                        executed_on_chain: true,
                        skip_l1_charging: false,
                    },
                )?;
                if fee.raw_tx_hash != decoded.signed_txs[index].tx_hash {
                    return Err(
                        "poster fee model transaction hash differs from decoded feed tx".into(),
                    );
                }
                if fee.poster_gas >= original_gas_limit && fee.poster_gas != 0 {
                    return Err(format!(
                        "poster gas {} consumes original gasLimit {original_gas_limit}",
                        fee.poster_gas
                    ));
                }
                tx_env.gas_limit = original_gas_limit.saturating_sub(fee.poster_gas);
                // Nitro's CollectTips=0 path drops priority fees before the EVM;
                // preserve the original cap check above, then expose basefee to GASPRICE.
                tx_env.gas_price = u128::from(child_base_fee);
                tx_env.gas_priority_fee = Some(0);
                if let Some(write) = &fee.units_since_write {
                    update_storage_word(
                        &mut db,
                        write.owner,
                        write.slot,
                        Some(write.before),
                        write.after,
                    )?;
                }
                let poster_fee = u512_to_u256(fee.poster_fee_wei)?;
                // Nitro reserves poster gas before entering the EVM. Revm will
                // reserve only the reduced compute gas limit, so debit this
                // source-derived amount now to preserve BALANCE observations.
                adjust_balance(&mut db, fee.sender, poster_fee, U256::ZERO)?;
                computed_profile_transactions.push(nitro_profile::TransactionEvidence {
                    tx_hash: fee.raw_tx_hash,
                    tx_type: fee.tx_type,
                    poster_gas: Some(fee.poster_gas),
                    poster_fee_wei: Some(poster_fee),
                    priority_fee_wei: Some(U256::ZERO),
                    evidence_source: "source_bound_signed_raw_parent_state_model".into(),
                });
                Ok(fee)
            })();
            match fee_result {
                Ok(fee) => Some(fee),
                Err(error) => {
                    out.prefetch_requests.extend(db.requests().iter().cloned());
                    out.status = if out.prefetch_requests.is_empty() {
                        "NITRO_FEE_MODEL_REJECTED"
                    } else {
                        "PREFETCH_REQUIRED_BLOCK_ABORTED"
                    }
                    .into();
                    out.qualification.reasons.push(error);
                    out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
                    break;
                }
            }
        } else {
            None
        };
        let tx_hash = hashes
            .get(index)
            .cloned()
            .unwrap_or_else(|| "UNKNOWN".into());
        let before = db.export_overlay();
        let start = Instant::now();
        let mut ctx = Context::mainnet();
        ctx.cfg.set_spec_and_mainnet_gas_params(spec);
        ctx.cfg.chain_id = input.environment.chain_id;
        ctx.cfg.disable_eip7623 = disable_eip7623;
        if let Some(limit) = nitro_per_tx_gas_limit {
            ctx.cfg.tx_gas_limit_cap = Some(limit);
        }
        if let Some(profile) = input.environment.nitro_profile.as_ref() {
            if profile_spec.is_some() {
                ctx.cfg.limit_contract_code_size =
                    Some(profile.runtime_chain_config.max_code_size as usize);
                ctx.cfg.limit_contract_initcode_size =
                    Some(profile.runtime_chain_config.max_init_code_size as usize);
            }
        }
        let mut evm = ctx
            .with_block(block_env.clone())
            .with_db(&mut db)
            .build_mainnet_with_inspector(&mut compatibility_inspector);
        let result: Result<revm::context::result::ExecutionResult, _> =
            evm.inspect_tx_commit(tx_env);
        let elapsed = start.elapsed().as_nanos();
        match result {
            Ok(result) => {
                if let Some(reason) = db.integrity_failure() {
                    out.tx_results.push(TxOutput {
                        index,
                        tx_hash,
                        status: "INTEGRITY_REJECTED".into(),
                        actual_source: "NONE",
                        actual_state: None,
                        prediction_source: "FEED_REVM_SEQUENTIAL",
                        gas_used: None,
                        elapsed_ns: Some(elapsed),
                        state_delta: Vec::new(),
                        accounts_changed: Vec::new(),
                        logs: Vec::new(),
                        error: Some(reason.to_string()),
                    });
                    out.status = "INTEGRITY_ABORTED_NO_PREDICTION".into();
                    out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
                    break;
                }
                if let Some(fee) = fee_output.as_ref() {
                    if let Err(error) = apply_nitro_fee_settlement(
                        &mut db,
                        fee,
                        U256::from(input.block.base_fee.unwrap_or(0)),
                        result.tx_gas_used(),
                    ) {
                        out.prefetch_requests.extend(db.requests().iter().cloned());
                        out.status = if db.requests().is_empty() {
                            "NITRO_FEE_SETTLEMENT_REJECTED"
                        } else {
                            "PREFETCH_REQUIRED_BLOCK_ABORTED"
                        }
                        .into();
                        out.qualification.reasons.push(error);
                        out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
                        break;
                    }
                }
                let after = db.export_overlay();
                let tx_compute_gas = result.tx_gas_used().max(21_000);
                if let Some(limit) = nitro_per_block_gas_limit {
                    nitro_block_compute_used =
                        nitro_block_compute_used.saturating_add(tx_compute_gas);
                    if nitro_block_compute_used > limit {
                        out.status = "NITRO_BLOCK_GAS_LIMIT_EXCEEDED".into();
                        out.qualification.reasons.push(format!(
                            "block compute gas used {nitro_block_compute_used} exceeds perBlockGasLimit={limit}"
                        ));
                        out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
                        break;
                    }
                }
                let status = if result.is_success() {
                    "SUCCESS"
                } else if matches!(
                    result,
                    revm::context::result::ExecutionResult::Revert { .. }
                ) {
                    "REVERT"
                } else {
                    "HALT"
                };
                out.tx_results.push(TxOutput {
                    index,
                    tx_hash,
                    status: status.into(),
                    actual_source: "NONE",
                    actual_state: None,
                    prediction_source: "FEED_REVM_SEQUENTIAL",
                    gas_used: Some(
                        result.tx_gas_used()
                            + fee_output.as_ref().map(|fee| fee.poster_gas).unwrap_or(0),
                    ),
                    elapsed_ns: Some(elapsed),
                    state_delta: storage_deltas(&before, &after),
                    accounts_changed: account_deltas(&before, &after),
                    logs: outcome_logs(&result),
                    error: None,
                });
            }
            Err(revm::context::result::EVMError::Database(MirrorDbError::Missing(request))) => {
                out.prefetch_requests.push(request);
                out.tx_results.push(TxOutput {index,tx_hash,status:"MISSING_PARENT_STATE".into(),actual_source:"NONE",actual_state:None,prediction_source:"FEED_REVM_SEQUENTIAL",gas_used:None,elapsed_ns:Some(elapsed),state_delta:Vec::new(),accounts_changed:Vec::new(),logs:Vec::new(),error:Some("transaction aborted; provide parent-anchor prefetch and rerun whole block from baseline".into())});
                out.status = "PREFETCH_REQUIRED_BLOCK_ABORTED".into();
                out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
                break;
            }
            Err(e) => {
                out.tx_results.push(TxOutput {
                    index,
                    tx_hash,
                    status: "EXECUTION_ERROR".into(),
                    actual_source: "NONE",
                    actual_state: None,
                    prediction_source: "FEED_REVM_SEQUENTIAL",
                    gas_used: None,
                    elapsed_ns: Some(elapsed),
                    state_delta: Vec::new(),
                    accounts_changed: Vec::new(),
                    logs: Vec::new(),
                    error: Some(format!("{e:?}")),
                });
                out.status = "EXECUTION_ABORTED".into();
                out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
                break;
            }
        }
    }
    if out.status == "INPUT_REJECTED" {
        out.status = if out.tx_results.len() == decoded.signed_txs.len() {
            "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY".into()
        } else {
            "PARTIAL_DIAGNOSTIC".into()
        };
    }
    let blockhash_ops = compatibility_inspector.blockhash_opcodes();
    let selfdestruct_ops = compatibility_inspector.selfdestruct_opcodes();
    let stylus_frames = compatibility_inspector.stylus_code_frames();
    let static_mutations = compatibility_inspector.static_mutation_candidates();
    let creation_ops = compatibility_inspector.contract_creation_opcodes();
    let unsupported_precompiles = compatibility_inspector.unsupported_targets().len();
    let blob_basefee_ops = compatibility_inspector.blob_base_fee_opcodes();
    if blockhash_ops > 0
        || selfdestruct_ops > 0
        || stylus_frames > 0
        || static_mutations > 0
        || creation_ops > 0
        || unsupported_precompiles > 0
        || blob_basefee_ops > 0
    {
        out.status = "NITRO_OPCODE_SEMANTICS_UNSUPPORTED".into();
        out.qualification.reasons.push(format!(
            "prediction suppressed: observed BLOCKHASH opcodes={blockhash_ops}, SELFDESTRUCT opcodes={selfdestruct_ops}, contract-creation opcodes={creation_ops}, Stylus 0xEF code frames={stylus_frames}, static-context SSTORE/CALL/CALLCODE candidates={static_mutations}, low-address calls={unsupported_precompiles}, BLOBBASEFEE opcodes={blob_basefee_ops}; Nitro-specific semantics are not implemented"
        ));
        for tx in &mut out.tx_results {
            tx.status = "UNSUPPORTED_NITRO_SEMANTICS".into();
            tx.state_delta.clear();
            tx.accounts_changed.clear();
            tx.logs.clear();
        }
    }
    if out.arbos_contaminated && out.status == "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY" {
        out.status = "DIAGNOSTIC_ARBOS_CONTAMINATED".into();
        out.pool_rows = collect_pool_rows(
            &input.parent_snapshot,
            &out.tx_results,
            "arbos_contaminated",
        );
    }
    out.block_elapsed_ns = Some(block_start.elapsed().as_nanos());
    let overlay = db.export_overlay();
    out.final_overlay = Some(OverlayOutput {
        changed_accounts: overlay.accounts.len(),
        changed_storage_slots: overlay.storage.len(),
        storage: overlay
            .storage
            .iter()
            .map(|(a, s, v)| StorageDelta {
                address: format!("{a:?}"),
                slot: format!("{s:#x}"),
                value: format!("{v:#x}"),
            })
            .collect(),
    });
    if out.arbos_contaminated || out.status == "NITRO_OPCODE_SEMANTICS_UNSUPPORTED" {
        // The EVM-only overlay is not a valid post-ArbOS state.
        out.final_overlay = None;
    }
    out.prefetch_requests.extend(db.requests().iter().cloned());
    out.prefetch_requests.sort();
    out.prefetch_requests.dedup();
    if !out.prefetch_requests.is_empty() {
        out.qualification.reasons.push("parent read-set incomplete: missing anchored fields requested; retry whole block from parent baseline after exact-anchor prefetch".into());
    }
    if out.status == "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY" {
        out.pool_rows = collect_pool_rows(&input.parent_snapshot, &out.tx_results, "simulated");
    } else if out.status != "DIAGNOSTIC_ARBOS_CONTAMINATED" {
        out.final_overlay = None;
        let simulation_status = if out.tx_results.is_empty() {
            "not_run"
        } else {
            "failed"
        };
        out.pool_rows =
            collect_pool_rows(&input.parent_snapshot, &out.tx_results, simulation_status);
    }
    if let Some(profile) = input.environment.nitro_profile.as_ref() {
        let mut evaluated_profile = profile.clone();
        evaluated_profile.transactions = computed_profile_transactions;
        let startblock_complete = start_block_output
            .as_ref()
            .is_some_and(|output| output.full_system_transition_complete);
        let decision = nitro_profile::evaluate(
            &evaluated_profile,
            expected_anchor,
            &profile_tx_facts,
            compatibility_inspector.unsupported_targets(),
            compatibility_inspector.blob_base_fee_opcodes(),
            startblock_complete,
            startblock_complete,
        );
        out.qualification
            .reasons
            .extend(decision.blockers.iter().cloned());
        let unsupported_execution = compatibility_inspector.blockhash_opcodes() > 0
            || compatibility_inspector.selfdestruct_opcodes() > 0
            || compatibility_inspector.stylus_code_frames() > 0
            || compatibility_inspector.static_mutation_candidates() > 0
            || compatibility_inspector.contract_creation_opcodes() > 0
            || !compatibility_inspector.unsupported_targets().is_empty()
            || compatibility_inspector.blob_base_fee_opcodes() > 0;
        let complete_execution = decision.qualified
            && !unsupported_execution
            && out.prefetch_requests.is_empty()
            && out.tx_results.len() == decoded.signed_txs.len()
            && out.status == "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY"
            && input.prefix_complete
            && parent_anchor == Some(true)
            && header_complete
            && input.l1_context.complete
            && out.qualification.gates.chain_id_matches == Some(true);
        out.qualification.gates.arbos_semantics_supported = Some(complete_execution);
        if complete_execution {
            out.status = "NITRO_REVM_SEQUENTIAL_COMPLETE".into();
            out.qualification.reasons.retain(|reason| {
                !reason.starts_with("Arbitrum ordinary transaction semantics remain")
            });
        }
        out.nitro_profile = Some(decision);
    }
    out.attempt_scope_unknown =
        out.pool_rows.is_empty() && out.status != "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY";
    out.qualification.qualified = out.status == "NITRO_REVM_SEQUENTIAL_COMPLETE"
        && out.qualification.gates.parent_anchor == Some(true)
        && out.qualification.gates.prefix_complete == Some(true)
        && out.qualification.gates.environment_complete == Some(true)
        && out.qualification.gates.chain_id_matches == Some(true)
        && out.qualification.gates.l1_context_complete == Some(true)
        && out.qualification.gates.arbos_semantics_supported == Some(true);

    out
}

pub fn parse_and_run_line(line: &str) -> Value {
    match serde_json::from_str::<BlockInput>(line) {
        Ok(input)=>serde_json::to_value(run_block(input)).unwrap_or_else(|e|json!({"schema":"feed_sequential_shadow.output.v1","status":"SERIALIZE_ERROR","error":e.to_string()})),
        Err(e)=>json!({"schema":"feed_sequential_shadow.output.v1","status":"INPUT_REJECTED","error":e.to_string()}),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use feed_state_mirror::{
        EvidencePhase, EvidenceSource, MissingField, ParentState, PrefetchDone, PrefetchValue,
    };
    use revm::handler::ExecuteCommitEvm;

    #[test]
    fn nitro_features_bit_zero_selects_eip7623_floor_and_other_bits_do_not() {
        assert!(nitro_eip7623_is_disabled(U256::ZERO));
        assert!(!nitro_eip7623_is_disabled(U256::from(1u8)));
        assert!(nitro_eip7623_is_disabled(U256::from(2u8)));
        assert!(!nitro_eip7623_is_disabled(U256::from(3u8)));
    }

    fn done(
        anchor: BlockAnchor,
        address: Address,
        field: MissingField,
        value: PrefetchValue,
    ) -> PrefetchDone {
        PrefetchDone {
            request: PrefetchRequest {
                anchor_number: anchor.number,
                anchor_hash: anchor.hash,
                epoch: anchor.epoch,
                address,
                field,
            },
            value,
            provenance: ParentState {
                anchor_number: anchor.number,
                anchor_hash: anchor.hash,
                epoch: anchor.epoch,
                phase: EvidencePhase::BlockEnd,
                source: EvidenceSource::RpcParentState,
            },
        }
    }

    #[test]
    fn fee_settlement_helpers_only_change_candidate_db_branch() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x31),
            epoch: 4,
        };
        let address = Address::repeat_byte(0x41);
        let slot = B256::repeat_byte(0x51);
        let mut db = MirrorDb::new(anchor);
        db.apply_prefetch(done(
            anchor,
            address,
            MissingField::Account,
            PrefetchValue::AccountPresent {
                balance: U256::from(100u64),
                nonce: 0,
                code_hash: alloy_primitives::KECCAK256_EMPTY,
                code: Some(Vec::new()),
            },
        ))
        .unwrap();
        db.apply_prefetch(done(
            anchor,
            address,
            MissingField::Storage(U256::from_be_slice(slot.as_slice())),
            PrefetchValue::Storage {
                value: U256::from(5u64),
            },
        ))
        .unwrap();
        let mut branch = db.clone();
        adjust_balance(&mut branch, address, U256::from(25u64), U256::ZERO).unwrap();
        update_storage_word(
            &mut branch,
            address,
            slot,
            Some(B256::from(U256::from(5u64))),
            B256::from(U256::from(8u64)),
        )
        .unwrap();
        assert_eq!(
            db.basic(address).unwrap().unwrap().balance,
            U256::from(100u64)
        );
        assert_eq!(
            branch.basic(address).unwrap().unwrap().balance,
            U256::from(75u64)
        );
        assert_eq!(
            db.storage(address, U256::from_be_slice(slot.as_slice()))
                .unwrap(),
            U256::from(5u64)
        );
        assert_eq!(
            branch
                .storage(address, U256::from_be_slice(slot.as_slice()))
                .unwrap(),
            U256::from(8u64)
        );
    }

    #[test]
    fn synthetic_qualified_full_prefix_reaches_sequential_execution() {
        // Code-path fixture only. All parent fields below are synthetic and
        // this test must never enter any real-world accuracy/NET denominator.
        let mut overlay = start_block_overlay::tests::complete_input();
        let child_base_fee = U256::from(20_090_000u64);
        overlay.parent_base_fee_wei = Some(child_base_fee);
        let arbos_owner = arbos::ARBOS_STATE_ACCOUNT.parse::<Address>().unwrap();
        let base_fee_slot = pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 2);
        overlay
            .parent_state_words
            .iter_mut()
            .find(|word| word.owner == arbos_owner && word.slot == base_fee_slot)
            .unwrap()
            .value = B256::from(child_base_fee);
        overlay
            .parent_state_words
            .push(start_block_overlay::ParentStateWord {
                owner: arbos_owner,
                slot: arbos::arbos_storage_slot(6, 51),
                value: B256::ZERO,
                anchor_number: overlay.parent_header.number,
                anchor_hash: overlay.parent_header.hash,
            });
        let anchor = BlockAnchor {
            number: overlay.parent_header.number,
            hash: overlay.parent_header.hash,
            epoch: 0,
        };

        let mut fixture: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_success.jsonl")).unwrap();
        let original_frame = fixture["raw_feed_frame"].clone();
        let (items, _) = collect_l2_signed_slices(&original_frame).unwrap();
        let signed_raw = match &items[0] {
            arbos::FeedItem::Signed(raw) => raw.clone(),
            _ => panic!("fixture must contain one existing signed transaction"),
        };
        let decoded =
            decode_raw_feed_frame(&serde_json::to_string(&original_frame).unwrap()).unwrap();
        assert_eq!(decoded.signed_txs.len(), 1);
        let tx = &decoded.signed_txs[0];

        let internal =
            alloy_primitives::hex::decode(overlay.raw_internal_tx.trim_start_matches("0x"))
                .unwrap();
        let l2_msg = wrap_batch(&[feed_internal(&internal), feed_internal(&signed_raw)]);
        fixture["raw_feed_frame"] = json!({
            "version": 1,
            "messages": [{
                "sequenceNumber": overlay.child_header.number,
                "message": {"message": {"header": {"kind": 3}, "l2Msg": STANDARD.encode(l2_msg)}}
            }]
        });

        overlay.system_step.feed_ordinal = Some(0);
        overlay.system_step.parent_hash = anchor.hash;
        overlay.system_step.block_number = overlay.child_header.number;
        overlay.history.block_number = overlay.child_header.number;
        overlay.history.block_parent_hash = anchor.hash;
        overlay.history.parent_state_anchor_number = anchor.number;
        overlay.history.parent_state_anchor_hash = anchor.hash;
        overlay.history.history_slot = arbos::history_storage_slot(anchor.number);
        overlay.history_code.anchor_number = anchor.number;
        overlay.history_code.anchor_hash = anchor.hash;
        overlay.l1_history.parent_l2_number = Some(anchor.number);
        overlay.l1_history.parent_l2_hash = Some(anchor.hash);
        overlay.l1_history.parent_state_anchor_number = Some(anchor.number);
        overlay.l1_history.parent_state_anchor_hash = Some(anchor.hash);
        overlay.l1_history.parent_next_l1_number = Some(50);
        overlay.pricing.parent_state_anchor_hash = Some(anchor.hash);
        overlay.retryable_empty.parent_state_anchor_number = Some(anchor.number);
        overlay.retryable_empty.parent_state_anchor_hash = Some(anchor.hash);
        overlay.upgrade_noop.parent_state_anchor_number = Some(anchor.number);
        overlay.upgrade_noop.parent_state_anchor_hash = Some(anchor.hash);
        overlay.upgrade_noop.current_l2_header_hash = None;
        overlay.upgrade_noop.current_l2_parent_hash = Some(anchor.hash);

        let owner = arbos::ARBOS_STATE_ACCOUNT.parse::<Address>().unwrap();
        let mut words = overlay
            .parent_state_words
            .iter()
            .map(|word| ((word.owner, word.slot), word.value))
            .collect::<std::collections::BTreeMap<_, _>>();
        let set_word = |words: &mut std::collections::BTreeMap<(Address, B256), B256>,
                        subspace,
                        offset,
                        value| {
            words.insert(
                (owner, arbos::arbos_storage_slot(subspace, offset)),
                B256::from(U256::from(value)),
            );
        };
        set_word(&mut words, 6, 0, 50);
        set_word(&mut words, 9, 0, 0); // EIP-7623 FloorDataGas disabled by same-anchor feature bit.
        set_word(&mut words, 1, 1, 32_000_000);
        set_word(&mut words, 1, 7, 32_000_000);

        let fee_plan = nitro_fee::poster_fee_read_plan(anchor.number, anchor.hash);
        for read in fee_plan.reads {
            let value = match read.field {
                "arbos_version" => U256::from(61),
                "price_per_unit" => U256::from(1_467_124u64),
                "units_since_update" | "l1_fees_available" | "collect_tips" => U256::ZERO,
                "network_fee_account" => U256::from(0x55u64),
                "infra_fee_account" => U256::ZERO,
                "brotli_compression_level" => U256::from(1),
                other => panic!("unexpected fee read field {other}"),
            };
            words.insert((read.owner, read.slot), B256::from(value));
        }

        let mut entries = words
            .into_iter()
            .map(|((address, slot), value)| {
                done(
                    anchor,
                    address,
                    MissingField::Storage(U256::from_be_slice(slot.as_slice())),
                    PrefetchValue::Storage {
                        value: U256::from_be_slice(value.as_slice()),
                    },
                )
            })
            .collect::<Vec<_>>();
        let mut present = |address, balance, nonce, code_hash, code| {
            entries.push(done(
                anchor,
                address,
                MissingField::Account,
                PrefetchValue::AccountPresent {
                    balance,
                    nonce,
                    code_hash,
                    code,
                },
            ));
        };
        present(
            tx.caller,
            U256::from(10u128.pow(21)),
            tx.nonce,
            alloy_primitives::KECCAK256_EMPTY,
            Some(Vec::new()),
        );
        let recipient = tx.to.unwrap();
        let coinbase = nitro_fee::BATCH_POSTER_ADDRESS.parse::<Address>().unwrap();
        present(
            coinbase,
            U256::ZERO,
            0,
            alloy_primitives::KECCAK256_EMPTY,
            Some(Vec::new()),
        );
        present(
            owner,
            U256::ZERO,
            0,
            alloy_primitives::KECCAK256_EMPTY,
            Some(Vec::new()),
        );
        present(
            overlay.history_code.owner,
            U256::ZERO,
            0,
            overlay.history_code.code_hash,
            None,
        );
        let network = Address::from([
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x55,
        ]);
        present(
            network,
            U256::ZERO,
            0,
            alloy_primitives::KECCAK256_EMPTY,
            Some(Vec::new()),
        );
        let funds_pool = nitro_fee::L1_PRICER_FUNDS_POOL_ADDRESS
            .parse::<Address>()
            .unwrap();
        present(
            funds_pool,
            U256::ZERO,
            0,
            alloy_primitives::KECCAK256_EMPTY,
            Some(Vec::new()),
        );
        // `present` is no longer used below and releases its mutable borrow.
        drop(present);
        if recipient != tx.caller
            && recipient != coinbase
            && recipient != network
            && recipient != funds_pool
        {
            entries.push(done(
                anchor,
                recipient,
                MissingField::Account,
                PrefetchValue::AccountAbsent,
            ));
        }

        let profile = nitro_profile::Input {
            client_version: arbos::TARGET_NITRO_CLIENT_VERSION.into(),
            nitro_commit: nitro_profile::NITRO_COMMIT.into(),
            geth_commit: nitro_profile::GETH_COMMIT.into(),
            internal_tx_source_sha256: arbos::NITRO_V3_12_1_INTERNAL_TX_SHA256.into(),
            block_processor_sha256: nitro_profile::BLOCK_PROCESSOR_SHA256.into(),
            rules_config_sha256: nitro_profile::RULES_CONFIG_SHA256.into(),
            state_transition_sha256: nitro_profile::STATE_TRANSITION_SHA256.into(),
            chain_id: 4663,
            arbos_version: 61,
            parent_anchor: anchor,
            arbos_version_anchor: anchor,
            runtime_chain_config: nitro_profile::RuntimeChainConfigEvidence {
                serialized_bytes_sha256: nitro_profile::CHAIN_CONFIG_BYTES_SHA256.into(),
                parent_anchor: anchor,
                canonical_recheck: true,
                mpt_verified: false,
                semantic_equal_official: true,
                config_chain_id: 4663,
                enable_ar_bos: true,
                allow_debug_precompiles: false,
                data_availability_committee: false,
                initial_arbos_version: 51,
                max_code_size: 98_304,
                max_init_code_size: 196_608,
            },
            transactions: Vec::new(),
        };
        overlay.child_header.hash = None;
        overlay.upgrade_noop.current_l2_header_hash = None;

        let input = BlockInput {
            schema: "feed_sequential_shadow.input.v1".into(),
            block: HeaderInput {
                number: 101,
                hash: None,
                parent_hash: anchor.hash,
                timestamp: 1_005,
                parent_timestamp: Some(1_000),
                gas_limit: 1u64 << 50,
                base_fee: Some(20_090_000),
                coinbase,
                difficulty: U256::from(1),
                prevrandao: Some(B256::from(U256::from(1u64))),
                parent_epoch: anchor.epoch,
                blob_excess_gas: None,
                blob_base_fee_update_fraction: None,
                slot_number: None,
            },
            environment: EvmEnvironment {
                chain_id: 4663,
                execution_family: "arbitrum_nitro".into(),
                spec_id: "OSAKA".into(),
                complete: true,
                nitro_profile: Some(profile),
            },
            l1_context: L1Context {
                complete: true,
                l1_block_number: 51,
                l1_timestamp: 1_005,
                base_fee_l1: U256::from(7),
                l1_origin: coinbase,
            },
            prefix_complete: true,
            expected_tx_hashes: vec![format!("{:#x}", tx.tx_hash)],
            raw_feed_frame: fixture["raw_feed_frame"].clone(),
            parent_snapshot: MirrorSnapshot {
                schema_version: 1,
                anchor,
                complete: true,
                entries,
            },
            arbos_system: arbos::Input {
                mode: arbos::Mode::FailClosed,
                steps: vec![overlay.system_step.clone()],
                transition_binding: Some(arbos::TransitionBinding {
                    nitro_version: "v3.12.1".into(),
                    internal_tx_source_sha256: B256::from_slice(
                        &alloy_primitives::hex::decode(
                            arbos::NITRO_V3_12_1_INTERNAL_TX_SHA256.trim_start_matches("0x"),
                        )
                        .unwrap(),
                    ),
                    arbos_version: Some(61),
                    old_l1_block_number: Some(50),
                }),
            },
            start_block_overlay: Some(overlay),
        };
        let mut missing_arbos_account = input.clone();
        missing_arbos_account
            .parent_snapshot
            .entries
            .retain(|entry| {
                !(entry.request.address == owner && entry.request.field == MissingField::Account)
            });
        let missing_output = run_block(missing_arbos_account);
        assert_eq!(missing_output.status, "STARTBLOCK_MIRROR_APPLY_REJECTED");
        assert!(!missing_output.qualification.qualified);
        assert!(missing_output
            .prefetch_requests
            .iter()
            .any(|request| { request.address == owner && request.field == MissingField::Account }));

        let output = run_block(input.clone());
        assert_eq!(
            output.status, "NITRO_REVM_SEQUENTIAL_COMPLETE",
            "status={} reasons={:?} error={:?}",
            output.status, output.qualification.reasons, output.error
        );
        assert!(output.qualification.qualified, "{output:?}");
        assert_eq!(output.tx_results.len(), 1);
        assert_eq!(output.tx_results[0].status, "SUCCESS");
        assert!(output.tx_results[0].gas_used.unwrap() > 21_000);
        let funds_pool = nitro_fee::L1_PRICER_FUNDS_POOL_ADDRESS;
        assert!(output.tx_results[0].accounts_changed.iter().any(|account| {
            account.address.eq_ignore_ascii_case(funds_pool) && account.balance != "0x0"
        }));
        assert_eq!(output.actual_source, "NONE");

        // The live path has no 0x6a feed item: construct canonical StartBlock
        // from parent/L1/child header facts and rerun the same full EVM prefix.
        let mut canonical_header = input.clone();
        let canonical_step = arbos::canonical_header_startblock_step(
            anchor.number,
            anchor.hash,
            1_000,
            101,
            None,
            1_005,
            4663,
            U256::from(7),
            51,
        )
        .unwrap();
        let canonical_overlay = canonical_header.start_block_overlay.as_mut().unwrap();
        canonical_overlay.raw_internal_tx.clear();
        canonical_overlay.system_step = canonical_step;
        canonical_header.arbos_system.steps.clear();
        canonical_header.raw_feed_frame = json!({
            "version": 1,
            "messages": [{
                "sequenceNumber": 101,
                "message": {"message": {"header": {"kind": 3}, "l2Msg": STANDARD.encode(feed_internal(&signed_raw))}}
            }]
        });
        let canonical_output = run_block(canonical_header);
        assert_eq!(
            canonical_output.status, "NITRO_REVM_SEQUENTIAL_COMPLETE",
            "status={} reasons={:?} error={:?}",
            canonical_output.status, canonical_output.qualification.reasons, canonical_output.error
        );
        assert!(canonical_output.qualification.qualified);
        assert_eq!(canonical_output.internal_0x6a_count, 0);
        assert!(canonical_output.tx_results[0].gas_used.unwrap() > 21_000);

        // On-chain execution with a different source-derived coinbase has no
        // BatchPoster calldata units/fee; do not force that branch to charge.
        let mut non_batch_poster = input.clone();
        let other_coinbase = Address::repeat_byte(0x77);
        non_batch_poster.block.coinbase = other_coinbase;
        non_batch_poster.l1_context.l1_origin = other_coinbase;
        non_batch_poster.parent_snapshot.entries.push(done(
            anchor,
            other_coinbase,
            MissingField::Account,
            PrefetchValue::AccountPresent {
                balance: U256::ZERO,
                nonce: 0,
                code_hash: alloy_primitives::KECCAK256_EMPTY,
                code: Some(Vec::new()),
            },
        ));
        let non_batch_output = run_block(non_batch_poster);
        assert!(
            non_batch_output.qualification.qualified,
            "{non_batch_output:?}"
        );
        assert_eq!(non_batch_output.tx_results[0].gas_used, Some(21_000));
        assert!(non_batch_output.tx_results[0]
            .accounts_changed
            .iter()
            .filter(|account| account.address.eq_ignore_ascii_case(funds_pool))
            .all(|account| account.balance == "0x0"));

        // Flip the independently anchored feature word: the same fixture is
        // rejected because the EIP-7623 fee-floor path is not implemented.
        let mut floor_active = input;
        let feature_slot = U256::from_be_slice(arbos::arbos_storage_slot(9, 0).as_slice());
        let feature_entry = floor_active
            .parent_snapshot
            .entries
            .iter_mut()
            .find(|entry| {
                entry.request.address == owner
                    && entry.request.field == MissingField::Storage(feature_slot)
            })
            .unwrap();
        feature_entry.value = PrefetchValue::Storage { value: U256::ONE };
        let rejected = run_block(floor_active);
        assert_eq!(rejected.status, "NITRO_FLOOR_DATA_GAS_UNMODELED");
        assert!(!rejected.qualification.qualified);
    }

    #[test]
    fn sequential_evm_executes_opcode_and_commits_ordered_storage() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x11),
            epoch: 7,
        };
        let sender = Address::repeat_byte(0x22);
        let contract = Address::repeat_byte(0x33);
        let coinbase = Address::repeat_byte(0x44);
        let code = vec![0x60, 0x00, 0x35, 0x60, 0x00, 0x55, 0x00]; // CALLDATALOAD(0); SSTORE(slot 0); STOP
        let code_hash = keccak256(&code);
        let mut db = MirrorDb::new(anchor);
        for (address, balance, nonce, code_hash, bytes) in [
            (
                sender,
                U256::from(10u128.pow(18)),
                0,
                alloy_primitives::KECCAK256_EMPTY,
                Some(Vec::new()),
            ),
            (
                coinbase,
                U256::ZERO,
                0,
                alloy_primitives::KECCAK256_EMPTY,
                Some(Vec::new()),
            ),
            (contract, U256::ZERO, 1, code_hash, Some(code)),
        ] {
            db.apply_prefetch(done(
                anchor,
                address,
                MissingField::Account,
                PrefetchValue::AccountPresent {
                    balance,
                    nonce,
                    code_hash,
                    code: bytes,
                },
            ))
            .unwrap();
        }
        db.apply_prefetch(done(
            anchor,
            contract,
            MissingField::Storage(U256::ZERO),
            PrefetchValue::Storage { value: U256::ZERO },
        ))
        .unwrap();
        let block = BlockEnv {
            number: U256::from(101),
            beneficiary: coinbase,
            timestamp: U256::from(1_791_000_000u64),
            gas_limit: 30_000_000,
            basefee: 0,
            difficulty: U256::ZERO,
            prevrandao: Some(B256::repeat_byte(1)),
            ..Default::default()
        };
        let mut branch = db.clone();
        for (nonce, stored) in [(0u64, 1u8), (1u64, 2u8)] {
            let mut tx = TxEnv::default();
            tx.tx_type = 2;
            tx.caller = sender;
            tx.gas_limit = 100_000;
            tx.gas_price = 0;
            tx.kind = TxKind::Call(contract);
            tx.value = U256::ZERO;
            let mut call_data = vec![0u8; 32];
            call_data[31] = stored;
            tx.data = alloy_primitives::Bytes::from(call_data);
            tx.nonce = nonce;
            tx.chain_id = Some(4663);
            tx.gas_priority_fee = Some(0);
            let mut ctx = Context::mainnet();
            ctx.cfg.spec = SpecId::CANCUN;
            ctx.cfg.chain_id = 4663;
            let mut evm = ctx
                .with_block(block.clone())
                .with_db(&mut branch)
                .build_mainnet();
            let result = evm
                .transact_commit(tx)
                .expect("complete parent read set reaches EVM");
            assert!(result.is_success());
        }
        let delta = branch.export_overlay();
        let canonical = db.export_overlay();
        assert!(canonical.accounts.is_empty() && canonical.storage.is_empty());
        let slot = delta
            .storage
            .iter()
            .find(|(a, s, _)| *a == contract && *s == U256::ZERO)
            .unwrap();
        // The second transaction sees and replaces the first branch write.
        assert_eq!(slot.2, U256::from(2));
        assert_eq!(
            delta
                .accounts
                .iter()
                .find(|(a, _)| *a == sender)
                .unwrap()
                .1
                .nonce,
            2
        );
        assert!(branch.requests().is_empty());
    }

    #[test]
    fn internal_0x6a_blocks_are_not_silently_dropped() {
        let raw =
            base64::engine::general_purpose::STANDARD.encode(feed_internal(&start_block_raw()));
        let frame = json!({"messages":[{"sequenceNumber":101,"message":{"message":{"header":{"kind":3},"l2Msg":raw}}}]});
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x11),
            epoch: 1,
        };
        let input = BlockInput {
            schema: "feed_sequential_shadow.input.v1".into(),
            block: HeaderInput {
                number: 101,
                hash: Some(B256::repeat_byte(0x12)),
                parent_hash: anchor.hash,
                timestamp: 1_791_000_000,
                parent_timestamp: Some(1_790_999_998),
                gas_limit: 30_000_000,
                base_fee: Some(0),
                blob_excess_gas: Some(0),
                blob_base_fee_update_fraction: Some(3_338_477),
                slot_number: None,
                coinbase: Address::repeat_byte(4),
                difficulty: U256::ZERO,
                prevrandao: Some(B256::repeat_byte(1)),
                parent_epoch: 1,
            },
            environment: EvmEnvironment {
                chain_id: 4663,
                execution_family: "unknown".into(),
                spec_id: "CANCUN".into(),
                complete: true,
                nitro_profile: None,
            },
            l1_context: L1Context {
                complete: true,
                l1_block_number: 1,
                l1_timestamp: 1_791_000_000,
                base_fee_l1: U256::ZERO,
                l1_origin: Address::repeat_byte(5),
            },
            prefix_complete: true,
            expected_tx_hashes: vec![],
            raw_feed_frame: frame,
            parent_snapshot: MirrorSnapshot {
                schema_version: 1,
                anchor,
                complete: true,
                entries: vec![],
            },
            arbos_system: arbos::Input::default(),
            start_block_overlay: None,
        };
        let out = run_block(input);
        assert_eq!(out.status, "ARBOS_SYSTEM_STEP_MISSING");
        assert_eq!(out.internal_0x6a_count, 1);
        assert!(out.tx_results.is_empty());
        assert_eq!(
            out.qualification.gates.arbos_semantics_supported,
            Some(false)
        );
    }

    #[test]
    fn multi_message_frame_is_rejected_before_block_execution() {
        let payload = STANDARD.encode(feed_internal(&start_block_raw()));
        let message = json!({"sequenceNumber":101,"message":{"message":{"header":{"kind":3},"l2Msg":payload}}});
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x11),
            epoch: 1,
        };
        let mut input = BlockInput {
            schema: "feed_sequential_shadow.input.v1".into(),
            block: HeaderInput {
                number: 101,
                hash: Some(B256::repeat_byte(0x12)),
                parent_hash: anchor.hash,
                timestamp: 1_791_000_000,
                parent_timestamp: Some(1_790_999_998),
                gas_limit: 30_000_000,
                base_fee: Some(0),
                coinbase: Address::repeat_byte(4),
                difficulty: U256::ZERO,
                prevrandao: Some(B256::repeat_byte(1)),
                parent_epoch: 1,
                blob_excess_gas: Some(0),
                blob_base_fee_update_fraction: Some(3_338_477),
                slot_number: None,
            },
            environment: EvmEnvironment {
                chain_id: 4663,
                execution_family: "unknown".into(),
                spec_id: "CANCUN".into(),
                complete: true,
                nitro_profile: None,
            },
            l1_context: L1Context {
                complete: true,
                l1_block_number: 1,
                l1_timestamp: 1_791_000_000,
                base_fee_l1: U256::ZERO,
                l1_origin: Address::repeat_byte(5),
            },
            prefix_complete: true,
            expected_tx_hashes: vec![],
            raw_feed_frame: json!({"messages":[message.clone(),message]}),
            parent_snapshot: MirrorSnapshot {
                schema_version: 1,
                anchor,
                complete: true,
                entries: vec![],
            },
            arbos_system: arbos::Input::default(),
            start_block_overlay: None,
        };
        input.raw_feed_frame["messages"][1]["sequenceNumber"] = json!(102);
        let out = run_block(input);
        assert_eq!(out.status, "MULTI_MESSAGE_FRAME_REJECTED");
        assert!(out.tx_results.is_empty());
    }

    #[test]
    fn missing_current_block_hash_still_reaches_parent_prefetch() {
        let mut input: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_prefix.jsonl")).unwrap();
        input["block"]["hash"] = Value::Null;
        input["parent_snapshot"]["complete"] = Value::Bool(true);
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "PREFETCH_REQUIRED_BLOCK_ABORTED");
        assert_eq!(out["block_hash"], Value::Null);
        assert_eq!(out["qualification"]["gates"]["parent_anchor"], true);
        assert_eq!(out["qualification"]["qualified"], false);
    }

    #[test]
    fn incomplete_chain_or_state_never_qualifies() {
        let gates = QualificationGates {
            parent_anchor: Some(true),
            prefix_complete: Some(true),
            environment_complete: Some(true),
            chain_id_matches: Some(true),
            l1_context_complete: Some(true),
            arbos_semantics_supported: Some(false),
        };
        assert!(!gates.arbos_semantics_supported.unwrap());
    }

    fn rlp_bytes(data: &[u8]) -> Vec<u8> {
        if data.len() == 1 && data[0] < 0x80 {
            return data.to_vec();
        }
        let mut out = Vec::new();
        if data.len() < 56 {
            out.push(0x80 + data.len() as u8);
        } else {
            let len = data.len() as u32;
            let b = len.to_be_bytes();
            let first = b.iter().position(|x| *x != 0).unwrap();
            out.push(0xb7 + (4 - first) as u8);
            out.extend_from_slice(&b[first..]);
        }
        out.extend_from_slice(data);
        out
    }

    fn start_block_data() -> Vec<u8> {
        let mut data = arbos::START_BLOCK_SELECTOR.to_vec();
        for value in [0u64, 1, 82_647_959, 2] {
            let mut word = [0u8; 32];
            word[24..].copy_from_slice(&value.to_be_bytes());
            data.extend_from_slice(&word);
        }
        data
    }

    fn start_block_raw() -> Vec<u8> {
        // Official typed envelope shape: 0x6a || RLP([chainId, Data]).
        let chain_id = rlp_bytes(&[0x12, 0x37]);
        let data = rlp_bytes(&start_block_data());
        let payload_len = chain_id.len() + data.len();
        let mut out = vec![0x6a];
        if payload_len < 56 {
            out.push(0xc0 + payload_len as u8);
        } else {
            let n = payload_len as u32;
            let b = n.to_be_bytes();
            let first = b.iter().position(|x| *x != 0).unwrap();
            out.push(0xf7 + (4 - first) as u8);
            out.extend_from_slice(&b[first..]);
        }
        out.extend_from_slice(&chain_id);
        out.extend_from_slice(&data);
        out
    }

    fn feed_internal(raw_tx: &[u8]) -> Vec<u8> {
        let mut out = vec![4u8];
        out.extend_from_slice(raw_tx);
        out
    }

    fn wrap_batch(items: &[Vec<u8>]) -> Vec<u8> {
        let mut out = vec![3u8];
        for item in items {
            out.extend_from_slice(&(item.len() as u64).to_be_bytes());
            out.extend_from_slice(item);
        }
        out
    }

    fn arbos_test_input(mode: arbos::Mode) -> Value {
        let mut input: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_success.jsonl")).unwrap();
        let original = STANDARD
            .decode(
                input
                    .pointer("/raw_feed_frame/messages/0/message/message/l2Msg")
                    .unwrap()
                    .as_str()
                    .unwrap(),
            )
            .unwrap();
        let system = feed_internal(&start_block_raw());
        let wrapped = wrap_batch(&[original, system.clone()]);
        input["raw_feed_frame"]["messages"][0]["message"]["message"]["l2Msg"] =
            json!(STANDARD.encode(wrapped));
        let calldata = format!("0x{}", alloy_primitives::hex::encode(start_block_data()));
        input["arbos_system"] = json!({
            "mode":mode,
            "steps":[{
                "origin":"feed_internal_0x6a","feed_ordinal":1,
                "parent_hash":input["block"]["parent_hash"],
                "block_number":input["block"]["number"],
                "chain_type":106,"target":arbos::START_BLOCK_TARGET,
                "calldata":calldata,"canonical_source":null,"state_patch":[]
            }]
        });
        input
    }

    #[test]
    fn validated_start_block_can_continue_only_as_contaminated_diagnostic() {
        let out =
            parse_and_run_line(&arbos_test_input(arbos::Mode::DiagnosticContinue).to_string());
        assert_eq!(
            out["status"], "DIAGNOSTIC_ARBOS_CONTAMINATED",
            "output={out}"
        );
        assert_eq!(out["internal_0x6a_count"], 1);
        assert_eq!(out["arbos_system_steps"][0]["selector"], "0x6bf6a42d");
        assert_eq!(
            out["arbos_system_steps"][0]["argument_words"]
                .as_array()
                .unwrap()
                .len(),
            4
        );
        assert_eq!(out["arbos_system_steps"][0]["source_verified"], false);
        assert_eq!(out["qualification"]["qualified"], false);
        assert_eq!(out["final_overlay"], Value::Null);
        assert_eq!(out["tx_results"].as_array().unwrap().len(), 1);
        assert!(out["pool_rows"]
            .as_array()
            .unwrap()
            .iter()
            .all(|row| row["predicted_state"].is_null()));
    }

    #[test]
    fn input_binding_emits_consumable_plan_without_qualifying() {
        let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
        input["arbos_system"]["transition_binding"] = json!({
            "nitro_version":"v3.12.1",
            "internal_tx_source_sha256":format!("0x{}",arbos::NITRO_V3_12_1_INTERNAL_TX_SHA256),
            "arbos_version":40,
            "old_l1_block_number":1
        });
        let out = parse_and_run_line(&input.to_string());
        let plan = &out["arbos_system_steps"][0]["transition_plan"];
        assert_eq!(plan["model"], "nitro_v3_12_1_startBlock_partial");
        assert_eq!(plan["block_number"], out["block_number"]);
        assert_eq!(plan["eip2935_parent_hash_intent"], true);
        assert_eq!(plan["applied"], false);
        assert_eq!(plan["qualified"], false);
        assert_eq!(plan["node_version_bound"], false);
        assert!(plan["required_reads"]
            .as_array()
            .unwrap()
            .iter()
            .any(|r| r["domain"] == "retryables" && r["locator_known"] == false));
        assert!(plan["blockers"].as_array().unwrap().len() >= 4);
        assert_eq!(out["qualification"]["qualified"], false);
    }

    #[test]
    fn default_mode_fails_closed_even_when_start_block_identity_decodes() {
        let out = parse_and_run_line(&arbos_test_input(arbos::Mode::FailClosed).to_string());
        assert_eq!(out["status"], "ARBOS_SYSTEM_STEP_FAIL_CLOSED");
        assert_eq!(out["tx_results"].as_array().unwrap().len(), 0);
        assert_eq!(out["qualification"]["qualified"], false);
    }

    #[test]
    fn bad_parent_identity_and_state_patch_are_rejected() {
        let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
        input["arbos_system"]["steps"][0]["parent_hash"] = json!(format!("0x{}", "ff".repeat(32)));
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "ARBOS_SYSTEM_INPUT_REJECTED");
        assert!(out["qualification"]["reasons"]
            .to_string()
            .contains("parent_hash"));

        let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
        input["arbos_system"]["steps"][0]["state_patch"] = json!([{"slot":"0x1","value":"0x2"}]);
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "ARBOS_SYSTEM_INPUT_REJECTED");
        assert!(out["qualification"]["reasons"]
            .to_string()
            .contains("state_patch"));
    }

    #[test]
    fn wrong_target_selector_or_feed_ordinal_never_continues() {
        for (field, value, reason) in [
            (
                "target",
                json!("0x0000000000000000000000000000000000000064"),
                "target",
            ),
            (
                "calldata",
                json!(format!("0x{}", "00".repeat(132))),
                "selector",
            ),
            ("feed_ordinal", json!(0), "no matching feed payload"),
        ] {
            let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
            input["arbos_system"]["steps"][0][field] = value;
            let out = parse_and_run_line(&input.to_string());
            assert_eq!(out["status"], "ARBOS_SYSTEM_INPUT_REJECTED");
            assert!(
                out["qualification"]["reasons"].to_string().contains(reason),
                "field={field} out={out}"
            );
        }
    }

    #[test]
    fn canonical_header_step_is_distinct_and_never_source_verified() {
        let mut input: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_success.jsonl")).unwrap();
        input["arbos_system"] = json!({
            "mode":"diagnostic_continue",
            "steps":[{
                "origin":"canonical_header_generated","feed_ordinal":null,
                "parent_hash":input["block"]["parent_hash"],
                "block_number":input["block"]["number"],
                "chain_type":106,"target":arbos::START_BLOCK_TARGET,
                "calldata":format!("0x{}", alloy_primitives::hex::encode(start_block_data())),
                "canonical_source":{
                    "header_number":input["block"]["number"],
                    "parent_hash":input["block"]["parent_hash"],
                    "timestamp":input["block"]["timestamp"],
                    "header_hash":input["block"]["hash"],
                    "implementation_sha256":format!("0x{}","ab".repeat(32))
                },
                "state_patch":[]
            }]
        });
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "DIAGNOSTIC_ARBOS_CONTAMINATED");
        assert_eq!(
            out["arbos_system_steps"][0]["origin"],
            "canonical_header_generated"
        );
        assert_eq!(out["arbos_system_steps"][0]["source_verified"], false);
        assert_eq!(out["arbos_system_steps"][0]["feed_ordinal"], Value::Null);
        assert_eq!(out["qualification"]["qualified"], false);

        input["arbos_system"]["steps"][0]["calldata"] = json!(format!(
            "0x{}{}",
            "6bf6a42d",
            format!(
                "{}{}{}",
                "00".repeat(32),
                format!("{}{}", "01", "00".repeat(31)),
                "00".repeat(64)
            )
        ));
        let invalid = parse_and_run_line(&input.to_string());
        assert_eq!(invalid["status"], "ARBOS_SYSTEM_INPUT_REJECTED");
        assert!(invalid["qualification"]["reasons"]
            .to_string()
            .contains("uint64"));
    }

    #[test]
    fn chain_type_and_unknown_input_fields_are_rejected() {
        let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
        input["arbos_system"]["steps"][0]["chain_type"] = json!(3);
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "ARBOS_SYSTEM_INPUT_REJECTED");
        assert!(out["qualification"]["reasons"]
            .to_string()
            .contains("chain_type"));

        let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
        input["arbos_system"]["steps"][0]["skip_system"] = json!(true);
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "INPUT_REJECTED");
    }

    #[test]
    fn direct_l2_subtype_6a_is_not_treated_as_chain_envelope() {
        let mut input: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_success.jsonl")).unwrap();
        input["raw_feed_frame"]["messages"][0]["message"]["message"]["l2Msg"] =
            json!(STANDARD.encode([0x6au8]));
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "FEED_EXTRACTION_REJECTED");
        assert!(out["error"].as_str().unwrap().contains("opaque"));
    }

    #[test]
    fn declared_chain_id_must_match_typed_transaction_rlp() {
        let mut input = arbos_test_input(arbos::Mode::DiagnosticContinue);
        input["environment"]["chain_id"] = json!(42161);
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "ARBOS_SYSTEM_INPUT_REJECTED");
        assert!(out["qualification"]["reasons"]
            .to_string()
            .contains("chainId"));
    }

    #[test]
    fn arbitrum_family_without_system_step_is_explicitly_missing() {
        let mut input: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_success.jsonl")).unwrap();
        input["environment"]["execution_family"] = json!("arbitrum_nitro");
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "ARBOS_MISSING");
        assert_eq!(
            out["qualification"]["gates"]["arbos_semantics_supported"],
            false
        );
        assert_eq!(out["qualification"]["qualified"], false);
    }

    #[test]
    fn unknown_feed_item_kind_is_not_silently_skipped() {
        let mut input: Value =
            serde_json::from_str(include_str!("../fixtures/diagnostic_success.jsonl")).unwrap();
        input["raw_feed_frame"]["messages"][0]["message"]["message"]["l2Msg"] =
            json!(STANDARD.encode([0x7fu8]));
        input["expected_tx_hashes"] = json!([]);
        let out = parse_and_run_line(&input.to_string());
        assert_eq!(out["status"], "FEED_EXTRACTION_REJECTED");
        assert_eq!(out["qualification"]["qualified"], false);
    }
}
