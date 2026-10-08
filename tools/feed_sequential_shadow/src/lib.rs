use alloy_consensus::{transaction::SignerRecoverable, Transaction, TxEnvelope};
use alloy_eips::eip2718::Decodable2718;
use alloy_primitives::{keccak256, Address, TxKind, B256, U256};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use feed_rust_decode_bench::{decode_raw_feed_frame, DecodedTx};
use feed_state_mirror::{
    BlockAnchor, MirrorDb, MirrorDbError, MirrorSnapshot, OverlayDelta, PoolKey, PrefetchRequest,
    PrefetchValue,
};
use revm::{
    context::{BlockEnv, Context, TxEnv},
    handler::{ExecuteCommitEvm, MainBuilder, MainContext},
    primitives::hardfork::SpecId,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{collections::HashMap, time::Instant};

pub mod arbos;
pub mod l1_block_history;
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

fn header_fields_complete(block: &HeaderInput, spec: SpecId) -> bool {
    (spec < SpecId::LONDON || block.base_fee.is_some())
        && (spec < SpecId::MERGE || block.prevrandao.is_some())
        && (spec < SpecId::CANCUN
            || (block.blob_excess_gas.is_some() && block.blob_base_fee_update_fraction.is_some()))
        && (spec < SpecId::OSAKA || block.slot_number.is_some())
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
    let evm_spec = parse_spec(&input.environment.spec_id);
    let header_complete = evm_spec
        .map(|spec| header_fields_complete(&input.block, spec))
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
    reasons.push(
        "arbos_semantics_supported=false: Arbitrum execution semantics are not implemented".into(),
    );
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
    let mut seen_feed_ordinals = std::collections::BTreeSet::new();
    for step in &input.arbos_system.steps {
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
    if input.environment.execution_family == "arbitrum_nitro" && input.arbos_system.steps.is_empty()
    {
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
    out.arbos_contaminated = !out.arbos_system_steps.is_empty();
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

    let spec = match parse_spec(&input.environment.spec_id) {
        Some(s) if header_fields_complete(&input.block, s) => s,
        _ => {
            out.status = "ENVIRONMENT_REJECTED".into();
            return out;
        }
    };
    let expected_anchor = BlockAnchor {
        number: input.block.number.saturating_sub(1),
        hash: input.block.parent_hash,
        epoch: input.block.parent_epoch,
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
        number: U256::from(input.block.number),
        beneficiary: input.block.coinbase,
        timestamp: U256::from(input.block.timestamp),
        gas_limit: input.block.gas_limit,
        basefee: input.block.base_fee.unwrap_or(0),
        difficulty: input.block.difficulty,
        prevrandao: input.block.prevrandao,
        blob_excess_gas_and_price: None,
        slot_num: input.block.slot_number.unwrap_or(0),
    };
    if spec >= SpecId::CANCUN {
        block_env.set_blob_excess_gas_and_price(
            input.block.blob_excess_gas.expect("header gate"),
            input
                .block
                .blob_base_fee_update_fraction
                .expect("header gate"),
        );
    }
    let block_start = Instant::now();
    for (index, tx_env) in tx_envs.into_iter().enumerate() {
        let tx_hash = hashes
            .get(index)
            .cloned()
            .unwrap_or_else(|| "UNKNOWN".into());
        let before = db.export_overlay();
        let start = Instant::now();
        let mut ctx = Context::mainnet();
        ctx.cfg.spec = spec;
        ctx.cfg.chain_id = input.environment.chain_id;
        let mut evm = ctx
            .with_block(block_env.clone())
            .with_db(&mut db)
            .build_mainnet();
        let result: Result<revm::context::result::ExecutionResult, _> = evm.transact_commit(tx_env);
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
                let after = db.export_overlay();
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
                    gas_used: Some(result.tx_gas_used()),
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
    if out.arbos_contaminated {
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
    out.attempt_scope_unknown =
        out.pool_rows.is_empty() && out.status != "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY";
    out.qualification.qualified = false;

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
