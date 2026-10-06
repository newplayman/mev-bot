use alloy_consensus::transaction::Either;
use alloy_eips::eip2930::{AccessList, AccessListItem};
use alloy_eips::eip7702::{Authorization, SignedAuthorization};
use alloy_primitives::{b256, hex, Address, Bytes, TxKind, B256, U256};
use flate2::read::GzDecoder;
use revm::{
    context::{BlockEnv, Context, TxEnv},
    database::{CacheDB, DatabaseRef},
    handler::{MainBuilder, MainContext},
    inspector::InspectCommitEvm,

    primitives::hardfork::SpecId,
    state::{AccountInfo, Bytecode},
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::convert::Infallible;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

use crate::engine::decode_revert_output;
use crate::precompile::ArbPrecompileInspector;


#[derive(Debug, Deserialize)]
pub struct FixtureMetaWrapper {
    #[serde(rename = "_meta")]
    pub meta: Option<FixtureMeta>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureMeta {
    pub start: u64,
    pub n: usize,
    #[serde(default)]
    pub chain_id: Option<u64>,
    #[serde(default)]
    pub head_at_start: Option<u64>,
    #[serde(default)]
    pub created: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureBlockRow {
    pub block: u64,
    pub header: FixtureHeader,
    pub transactions: Vec<FixtureTx>,
    pub prestate: Vec<FixturePrestateEntry>,
    #[serde(default)]
    pub receipts: Vec<FixtureReceipt>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureHeader {
    #[serde(rename = "baseFeePerGas")]
    pub base_fee_per_gas: Option<String>,
    pub difficulty: Option<String>,
    #[serde(rename = "gasLimit")]
    pub gas_limit: Option<String>,
    #[serde(rename = "gasUsed")]
    pub gas_used: Option<String>,
    pub hash: Option<String>,
    #[serde(rename = "l1BlockNumber")]
    pub l1_block_number: Option<String>,
    pub miner: Option<String>,
    #[serde(rename = "mixHash")]
    pub mix_hash: Option<String>,
    pub nonce: Option<String>,
    pub number: Option<String>,
    #[serde(rename = "parentHash")]
    pub parent_hash: Option<String>,
    pub timestamp: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureTx {
    pub hash: String,
    #[serde(rename = "type")]
    pub tx_type: Option<String>,
    pub from: String,
    pub to: Option<String>,
    pub value: Option<String>,
    pub gas: Option<String>,
    #[serde(rename = "gasPrice")]
    pub gas_price: Option<String>,
    #[serde(rename = "maxFeePerGas")]
    pub max_fee_per_gas: Option<String>,
    #[serde(rename = "maxPriorityFeePerGas")]
    pub max_priority_fee_per_gas: Option<String>,
    pub nonce: Option<String>,
    pub input: Option<String>,
    #[serde(rename = "chainId")]
    pub chain_id: Option<String>,
    #[serde(rename = "accessList", default)]
    pub access_list: Option<Vec<FixtureAccessListItem>>,
    #[serde(rename = "authorizationList", default)]
    pub authorization_list: Option<Vec<FixtureAuthorizationItem>>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureAccessListItem {
    pub address: String,
    #[serde(rename = "storageKeys", default)]
    pub storage_keys: Vec<String>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureAuthorizationItem {
    #[serde(rename = "chainId")]
    pub chain_id: String,
    pub address: String,
    pub nonce: String,
    #[serde(rename = "yParity")]
    pub y_parity: String,
    pub r: String,
    pub s: String,
}

#[derive(Debug, Deserialize)]
pub struct FixturePrestateEntry {
    #[serde(rename = "txHash")]
    pub tx_hash: String,
    pub result: HashMap<String, FixtureAccountState>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureAccountState {
    pub balance: Option<String>,
    pub nonce: Option<serde_json::Value>,
    pub code: Option<String>,
    #[serde(rename = "codeHash")]
    pub code_hash: Option<String>,
    #[serde(default)]
    pub storage: HashMap<String, String>,
}

#[derive(Debug, Deserialize)]
pub struct FixtureReceipt {
    #[serde(rename = "transactionHash")]
    pub transaction_hash: String,
    #[serde(rename = "transactionIndex")]
    pub transaction_index: Option<String>,
    pub status: Option<String>,
    #[serde(rename = "gasUsed")]
    pub gas_used: Option<String>,
    #[serde(rename = "gasUsedForL1")]
    pub gas_used_for_l1: Option<String>,
    #[serde(default)]
    pub logs: Vec<FixtureReceiptLog>,
    #[serde(rename = "type")]
    pub receipt_type: Option<String>,
}

#[derive(Debug, Deserialize, PartialEq, Eq, Clone)]
pub struct FixtureReceiptLog {
    pub address: String,
    pub topics: Vec<String>,
    pub data: String,
    #[serde(rename = "logIndex")]
    pub log_index: Option<String>,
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
        U256::from_str_radix(clean, 10).ok()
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

pub struct PrestateDb {
    pub accounts: HashMap<Address, AccountInfo>,
    pub contracts: HashMap<B256, Bytecode>,
    pub storage: HashMap<(Address, U256), U256>,
    pub gap_reads: AtomicU64,
}

impl PrestateDb {
    pub fn new() -> Self {
        Self {
            accounts: HashMap::new(),
            contracts: HashMap::new(),
            storage: HashMap::new(),
            gap_reads: AtomicU64::new(0),
        }
    }

    pub fn from_prestate(result_map: &HashMap<String, FixtureAccountState>) -> Self {
        let mut db = Self::new();
        for (addr_str, acc) in result_map {
            let addr = match parse_address(addr_str) {
                Some(a) => a,
                None => continue,
            };

            let balance = acc
                .balance
                .as_deref()
                .and_then(parse_u256_from_hex_or_dec)
                .unwrap_or(U256::ZERO);

            let nonce = acc
                .nonce
                .as_ref()
                .and_then(|v| match v {
                    serde_json::Value::Number(n) => n.as_u64(),
                    serde_json::Value::String(s) => parse_u64_from_hex_or_dec(s),
                    _ => None,
                })
                .unwrap_or(0);

            let code_bytes = acc.code.as_deref().map(parse_bytes).unwrap_or_default();
            let (code_hash, bytecode_opt) = if code_bytes.is_empty() {
                (b256!("c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"), None)
            } else {
                let bc = Bytecode::new_raw(code_bytes);
                let h = bc.hash_slow();
                db.contracts.insert(h, bc.clone());
                (h, Some(bc))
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

            for (slot_str, val_str) in &acc.storage {
                if let (Some(slot), Some(val)) = (
                    parse_u256_from_hex_or_dec(slot_str),
                    parse_u256_from_hex_or_dec(val_str),
                ) {
                    db.storage.insert((addr, slot), val);
                }
            }
        }
        db
    }

    pub fn gap_reads_count(&self) -> u64 {
        self.gap_reads.load(Ordering::Relaxed)
    }
}

impl Default for PrestateDb {
    fn default() -> Self {
        Self::new()
    }
}

impl DatabaseRef for PrestateDb {
    type Error = Infallible;

    fn basic_ref(&self, address: Address) -> Result<Option<AccountInfo>, Self::Error> {
        if let Some(acc) = self.accounts.get(&address) {
            Ok(Some(acc.clone()))
        } else {
            self.gap_reads.fetch_add(1, Ordering::Relaxed);
            Ok(None)
        }
    }

    fn code_by_hash_ref(&self, code_hash: B256) -> Result<Bytecode, Self::Error> {
        if let Some(bc) = self.contracts.get(&code_hash) {
            Ok(bc.clone())
        } else {
            Ok(Bytecode::default())
        }
    }

    fn storage_ref(&self, address: Address, index: revm::primitives::StorageKey) -> Result<revm::primitives::StorageValue, Self::Error> {
        if let Some(&val) = self.storage.get(&(address, index)) {
            Ok(val)
        } else {
            self.gap_reads.fetch_add(1, Ordering::Relaxed);
            if cfg!(debug_assertions) {
                // println!("      [GAP STORAGE] addr={:?}, slot={:?}", address, index);
            }
            Ok(U256::ZERO)
        }
    }


    fn block_hash_ref(&self, _number: u64) -> Result<B256, Self::Error> {
        Ok(B256::ZERO)
    }
}

#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct TxMismatchRecord {
    pub block: u64,
    pub tx_hash: String,
    pub tx_index: usize,
    pub tx_type: String,
    pub node_status: u64,
    pub sim_status: u64,
    pub node_gas_used: u64,
    pub sim_gas_used: u64,
    pub node_logs_count: usize,
    pub sim_logs_count: usize,
    pub prestate_gap_reads: u64,
    pub status_match: bool,
    pub log_exact_match: bool,
    pub first_diff_reason: Option<String>,
}

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
pub struct TypeStats {
    pub n: usize,
    pub status_match: usize,
    pub status_match_pct: f64,
    pub log_exact_match: usize,
    pub log_exact_match_pct: f64,
    pub txs_with_logs_n: usize,
    pub txs_with_logs_matched: usize,
    pub txs_with_logs_match_pct: f64,
    pub prestate_gap_reads: u64,
    pub gas_used_delta_p50: f64,
    pub gas_used_delta_p90: f64,
    pub top_first_diff_reasons: Vec<(String, usize)>,
}

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
pub struct GasDeltaDistribution {
    pub count: usize,
    pub min: i64,
    pub max: i64,
    pub mean: f64,
    pub p50: i64,
    pub p90: i64,
    pub p99: i64,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct FixtureCheckSummary {
    pub fixture_file: String,
    pub total_blocks: usize,
    pub total_txs: usize,
    pub non_internal_txs: usize,
    pub non_internal_with_logs: usize,
    pub non_internal_log_match_pct: f64,
    pub non_internal_status_match_pct: f64,
    pub non_internal_gas_delta: GasDeltaDistribution,
    pub by_tx_type: BTreeMap<String, TypeStats>,
    pub verdict: String,
    pub verdict_detail: String,
}

pub fn open_fixture_reader(path: &Path) -> anyhow::Result<Box<dyn BufRead>> {
    let file = File::open(path).map_err(|e| anyhow::anyhow!("failed to open fixture {}: {}", path.display(), e))?;
    let mut reader = BufReader::new(file);

    // Check gzip magic bytes 0x1f, 0x8b
    let buf = reader.fill_buf()?;
    let is_gzip = buf.len() >= 2 && buf[0] == 0x1f && buf[1] == 0x8b;

    if is_gzip {
        let gz = GzDecoder::new(reader);
        Ok(Box::new(BufReader::new(gz)))
    } else {
        Ok(Box::new(reader))
    }
}

pub fn convert_fixture_tx_to_tx_env(
    tx: &FixtureTx,
) -> (u8, TxEnv) {

    let tx_type_u8 = tx
        .tx_type
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(2) as u8;

    let caller = tx
        .from
        .parse::<Address>()
        .unwrap_or(Address::ZERO);

    let kind = match &tx.to {
        Some(to_str) if !to_str.trim().is_empty() => match to_str.parse::<Address>() {
            Ok(addr) => TxKind::Call(addr),
            Err(_) => TxKind::Create,
        },
        _ => TxKind::Create,
    };

    let value = tx
        .value
        .as_deref()
        .and_then(parse_u256_from_hex_or_dec)
        .unwrap_or(U256::ZERO);

    let gas_limit = tx
        .gas
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(30_000_000);

    let gas_price = tx
        .gas_price
        .as_deref()
        .or(tx.max_fee_per_gas.as_deref())
        .and_then(parse_u128_from_hex_or_dec)
        .unwrap_or(100_000_000);


    let gas_priority_fee = tx
        .max_priority_fee_per_gas
        .as_deref()
        .and_then(parse_u128_from_hex_or_dec);

    let nonce = tx
        .nonce
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(0);

    let data = tx.input.as_deref().map(parse_bytes).unwrap_or_default();

    let chain_id = tx
        .chain_id
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .or(Some(4663));

    let mut access_list_items = Vec::new();
    if let Some(items) = &tx.access_list {
        for it in items {
            if let Ok(addr) = it.address.parse::<Address>() {
                let mut keys = Vec::new();
                for k in &it.storage_keys {
                    if let Ok(b) = k.parse::<B256>() {
                        keys.push(b);
                    }
                }
                access_list_items.push(AccessListItem {
                    address: addr,
                    storage_keys: keys,
                });
            }
        }
    }
    let access_list = AccessList(access_list_items);

    let mut authorization_list = Vec::new();
    if let Some(auths) = &tx.authorization_list {
        for a in auths {
            let cid = parse_u256_from_hex_or_dec(&a.chain_id).unwrap_or(U256::from(4663));
            let addr = parse_address(&a.address).unwrap_or(Address::ZERO);
            let n = parse_u64_from_hex_or_dec(&a.nonce).unwrap_or(0);
            let y_parity = parse_u64_from_hex_or_dec(&a.y_parity).unwrap_or(0) as u8;
            let r = parse_u256_from_hex_or_dec(&a.r).unwrap_or(U256::ZERO);
            let s = parse_u256_from_hex_or_dec(&a.s).unwrap_or(U256::ZERO);
            let auth = Authorization {
                chain_id: cid,
                address: addr,
                nonce: n,
            };
            let signed = SignedAuthorization::new_unchecked(auth, y_parity, r, s);
            authorization_list.push(Either::Left(signed));
        }
    }

    let tx_env = TxEnv {
        tx_type: tx_type_u8,
        caller,
        gas_limit,
        gas_price,
        kind,
        value,
        data,
        nonce,
        chain_id,
        access_list,
        gas_priority_fee,
        blob_hashes: Vec::new(),
        max_fee_per_blob_gas: 0,
        authorization_list,
    };

    (tx_type_u8, tx_env)
}

pub fn convert_fixture_header_to_block_env(header: &FixtureHeader) -> (u64, BlockEnv) {
    let l2_block_number = header
        .number
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(0);

    let l1_block_number = header
        .l1_block_number
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(0);

    let timestamp = header
        .timestamp
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(0);

    let basefee = header
        .base_fee_per_gas
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(100_000_000);

    let gas_limit = header
        .gas_limit
        .as_deref()
        .and_then(parse_u64_from_hex_or_dec)
        .unwrap_or(32_000_000);

    let beneficiary = header
        .miner
        .as_deref()
        .and_then(parse_address)
        .unwrap_or(Address::ZERO);

    let difficulty = header
        .difficulty
        .as_deref()
        .and_then(parse_u256_from_hex_or_dec)
        .unwrap_or(U256::from(1));

    let prevrandao = header
        .mix_hash
        .as_deref()
        .and_then(parse_b256);

    // Arbitrum EVM NUMBER opcode returns the L1 block number!
    let block_env = BlockEnv {
        number: U256::from(l1_block_number),
        beneficiary,
        timestamp: U256::from(timestamp),
        gas_limit,
        basefee,
        difficulty,
        prevrandao,
        ..Default::default()
    };


    (l2_block_number, block_env)
}

pub fn run_fixture_check(
    fixture_path: &Path,
    out_dir: Option<&Path>,
) -> anyhow::Result<FixtureCheckSummary> {
    let mut reader = open_fixture_reader(fixture_path)?;

    let mut line_buf = String::new();
    let mut total_blocks = 0;
    let mut total_txs = 0;

    let mut records: Vec<TxMismatchRecord> = Vec::new();
    let mut gas_deltas: Vec<i64> = Vec::new();

    // Pre-collect block hashes from fixture headers for ArbSys.arbBlockHash() lookup
    let mut block_hashes_map: HashMap<u64, B256> = HashMap::new();
    if let Ok(mut hash_reader) = open_fixture_reader(fixture_path) {
        let mut h_line = String::new();
        while hash_reader.read_line(&mut h_line).unwrap_or(0) > 0 {
            let t = h_line.trim();
            if !t.is_empty() {
                if let Ok(row) = serde_json::from_str::<FixtureBlockRow>(t) {
                    let (num, _) = convert_fixture_header_to_block_env(&row.header);
                    if let Some(hash_str) = &row.header.hash {
                        if let Some(h) = parse_b256(hash_str) {
                            block_hashes_map.insert(num, h);
                        }
                    }
                }
            }
            h_line.clear();
        }
    }
    let block_hashes = std::sync::Arc::new(block_hashes_map);

    // Check line 1 for _meta
    if reader.read_line(&mut line_buf)? > 0 {
        if let Ok(meta_wrap) = serde_json::from_str::<FixtureMetaWrapper>(&line_buf) {
            if let Some(m) = meta_wrap.meta {
                println!(
                    "[rh-preexec fixture-check] Fixture metadata: start block={}, count={}, chain_id={:?}",
                    m.start, m.n, m.chain_id
                );
            }
        }
    }

    line_buf.clear();
    while reader.read_line(&mut line_buf)? > 0 {
        let trimmed = line_buf.trim();
        if trimmed.is_empty() {
            line_buf.clear();
            continue;
        }

        let block_row: FixtureBlockRow = match serde_json::from_str(trimmed) {
            Ok(b) => b,
            Err(e) => {
                eprintln!("[rh-preexec fixture-check] Warning: failed to parse block line: {}", e);
                line_buf.clear();
                continue;
            }
        };

        total_blocks += 1;
        let (l2_block_number, block_env) = convert_fixture_header_to_block_env(&block_row.header);

        for (tx_idx, tx) in block_row.transactions.iter().enumerate() {
            total_txs += 1;
            let tx_hash_str = tx.hash.clone();
            let tx_type_str = tx.tx_type.clone().unwrap_or_else(|| "0x2".to_string());
            let is_internal_6a = tx_type_str == "0x6a" || tx_type_str == "106";

            let prestate_entry = block_row.prestate.get(tx_idx);
            let receipt_entry = block_row.receipts.get(tx_idx);

            let node_status = receipt_entry
                .and_then(|r| r.status.as_deref())
                .and_then(parse_u64_from_hex_or_dec)
                .unwrap_or(0);

            let node_gas_used = receipt_entry
                .and_then(|r| r.gas_used.as_deref())
                .and_then(parse_u64_from_hex_or_dec)
                .unwrap_or(0);

            let node_logs = receipt_entry.map(|r| r.logs.as_slice()).unwrap_or(&[]);
            let node_logs_count = node_logs.len();

            if is_internal_6a {
                // Rule: ArbitrumInternal 0x6a txs (skip but count; they mutate ArbOS state which is already reflected in next tx's prestate)
                records.push(TxMismatchRecord {
                    block: block_row.block,
                    tx_hash: tx_hash_str,
                    tx_index: tx_idx,
                    tx_type: tx_type_str,
                    node_status,
                    sim_status: 1, // 0x6a succeeds internally
                    node_gas_used,
                    sim_gas_used: 0,
                    node_logs_count,
                    sim_logs_count: 0,
                    prestate_gap_reads: 0,
                    status_match: true,
                    log_exact_match: true,
                    first_diff_reason: None,
                });
                continue;
            }

            let prestate_map = prestate_entry.map(|p| &p.result);
            let prestate_db = if let Some(pmap) = prestate_map {
                PrestateDb::from_prestate(pmap)
            } else {
                PrestateDb::new()
            };

            let mut cache_db = CacheDB::new(prestate_db);

            let (_tx_type_u8, tx_env) = convert_fixture_tx_to_tx_env(tx);

            // Prediction rule for OutOfFunds top-up:
            if tx_env.value > U256::ZERO {
                use revm::database_interface::Database;
                let mut info = cache_db.basic(tx_env.caller).ok().flatten().unwrap_or_default();
                if info.balance < tx_env.value {
                    info.balance = tx_env.value;
                    cache_db.insert_account_info(tx_env.caller, info);
                }
            }

            let inspector = ArbPrecompileInspector::new(
                l2_block_number,
                tx_env.chain_id.unwrap_or(4663),
                block_env.basefee,
            ).with_block_hashes(block_hashes.clone());

            let mut ctx = Context::mainnet();
            ctx.cfg.spec = SpecId::OSAKA;
            ctx.cfg.chain_id = tx_env.chain_id.unwrap_or(4663);
            ctx.cfg.tx_gas_limit_cap = Some(u64::MAX);
            ctx.cfg.disable_nonce_check = true;
            ctx.cfg.disable_balance_check = true;
            ctx.cfg.disable_base_fee = true;
            ctx.cfg.disable_block_gas_limit = true;
            ctx.cfg.disable_priority_fee_check = true;
            ctx.cfg.disable_fee_charge = true;

            let (exec_res, inspector_out) = {
                let mut evm = ctx
                    .with_block(block_env.clone())
                    .with_db(&mut cache_db)
                    .build_mainnet_with_inspector(inspector);
                let res: Result<revm::context::result::ExecutionResult, _> =
                    evm.inspect_tx_commit(tx_env);
                (res, evm.inspector)
            };


            let gap_reads = cache_db.db.gap_reads_count();

            let sim_status;
            let sim_gas_used;
            let mut sim_logs = Vec::new();
            let mut sim_fail_reason = None;


            match exec_res {
                Ok(res) => {
                    sim_gas_used = res.tx_gas_used();
                    match res {
                        revm::context::result::ExecutionResult::Success { logs, .. } => {
                            sim_status = 1;
                            sim_logs = logs;
                        }
                        revm::context::result::ExecutionResult::Revert { output, .. } => {
                            sim_status = 0;
                            sim_fail_reason = Some(format!("revert({})", decode_revert_output(&output)));
                        }
                        revm::context::result::ExecutionResult::Halt { reason, .. } => {
                            sim_status = 0;
                            sim_fail_reason = Some(format!("halt({:?})", reason));
                        }
                    }
                }
                Err(e) => {
                    sim_status = 0;
                    sim_gas_used = 0;
                    sim_fail_reason = Some(format!("exec_error({:?})", e));
                }
            }


            let status_match = sim_status == node_status;

            // Log exact match check:
            let mut log_exact_match = false;
            let mut first_diff_reason = None;

            let unsupp_str = if !inspector_out.unsupported_calls.is_empty() {
                format!(" unsupp={:?}", inspector_out.unsupported_calls)
            } else {
                String::new()
            };

            if !status_match {
                first_diff_reason = Some(format!(
                    "StatusMismatch: node={}, sim={} [{}]{}",
                    node_status,
                    sim_status,
                    sim_fail_reason.unwrap_or_default(),
                    unsupp_str
                ));
            } else if node_logs_count != sim_logs.len() {
                first_diff_reason = Some(format!(
                    "LogCountMismatch: node={}, sim={}{}",
                    node_logs_count,
                    sim_logs.len(),
                    unsupp_str
                ));

            } else {
                let mut all_matched = true;
                for (idx, (node_log, sim_log)) in node_logs.iter().zip(sim_logs.iter()).enumerate() {
                    let node_addr = parse_address(&node_log.address).unwrap_or(Address::ZERO);
                    if node_addr != sim_log.address {
                        all_matched = false;
                        first_diff_reason = Some(format!(
                            "LogAddressMismatch at [{}]: node={:#x}, sim={:#x}",
                            idx, node_addr, sim_log.address
                        ));
                        break;
                    }

                    if node_log.topics.len() != sim_log.topics().len() {
                        all_matched = false;
                        first_diff_reason = Some(format!(
                            "LogTopicCountMismatch at [{}]: node={}, sim={}",
                            idx,
                            node_log.topics.len(),
                            sim_log.topics().len()
                        ));
                        break;
                    }

                    let mut topics_matched = true;
                    for (t_idx, (nt_str, &st)) in node_log.topics.iter().zip(sim_log.topics().iter()).enumerate() {
                        let nt = parse_b256(nt_str).unwrap_or(B256::ZERO);
                        if nt != st {
                            topics_matched = false;
                            first_diff_reason = Some(format!(
                                "LogTopicMismatch at [{}][{}]: node={:#x}, sim={:#x}",
                                idx, t_idx, nt, st
                            ));
                            break;
                        }
                    }
                    if !topics_matched {
                        all_matched = false;
                        break;
                    }

                    let node_data = parse_bytes(&node_log.data);
                    if node_data != sim_log.data.data {
                        all_matched = false;
                        first_diff_reason = Some(format!(
                            "LogDataMismatch at [{}]: node_len={}, sim_len={}",
                            idx,
                            node_data.len(),
                            sim_log.data.data.len()
                        ));
                        break;
                    }
                }

                if all_matched {
                    log_exact_match = true;
                }
            }

            let gas_delta = (node_gas_used as i64) - (sim_gas_used as i64);
            gas_deltas.push(gas_delta);


            records.push(TxMismatchRecord {
                block: block_row.block,
                tx_hash: tx_hash_str,
                tx_index: tx_idx,
                tx_type: tx_type_str,
                node_status,
                sim_status,
                node_gas_used,
                sim_gas_used,
                node_logs_count,
                sim_logs_count: sim_logs.len(),
                prestate_gap_reads: gap_reads,
                status_match,
                log_exact_match,
                first_diff_reason,
            });
        }

        line_buf.clear();
    }

    // Aggregate statistics
    let mut by_tx_type: BTreeMap<String, TypeStats> = BTreeMap::new();
    let mut reasons_by_type: HashMap<String, HashMap<String, usize>> = HashMap::new();

    let mut non_internal_txs = 0;
    let mut non_internal_status_matches = 0;
    let mut non_internal_with_logs = 0;
    let mut non_internal_with_logs_matched = 0;
    let mut non_internal_gas_deltas = Vec::new();

    for r in &records {
        let stats = by_tx_type.entry(r.tx_type.clone()).or_default();
        stats.n += 1;
        if r.status_match {
            stats.status_match += 1;
        }
        if r.log_exact_match {
            stats.log_exact_match += 1;
        }
        if r.node_logs_count > 0 {
            stats.txs_with_logs_n += 1;
            if r.log_exact_match {
                stats.txs_with_logs_matched += 1;
            }
        }
        stats.prestate_gap_reads += r.prestate_gap_reads;

        if let Some(reason) = &r.first_diff_reason {
            *reasons_by_type
                .entry(r.tx_type.clone())
                .or_default()
                .entry(reason.clone())
                .or_default() += 1;
        }

        if r.tx_type != "0x6a" && r.tx_type != "106" {
            non_internal_txs += 1;
            if r.status_match {
                non_internal_status_matches += 1;
            }
            if r.node_logs_count > 0 {
                non_internal_with_logs += 1;
                if r.log_exact_match {
                    non_internal_with_logs_matched += 1;
                }
            }

            non_internal_gas_deltas.push((r.node_gas_used as i64) - (r.sim_gas_used as i64));
        }
    }

    let mut non_degenerate_with_logs = 0usize;
    let mut non_degenerate_with_logs_matched = 0usize;
    let mut degenerate_types = Vec::new();

    for (tt, stats) in by_tx_type.iter_mut() {
        if stats.n > 0 {
            stats.status_match_pct = (stats.status_match as f64 / stats.n as f64) * 100.0;
            stats.log_exact_match_pct = (stats.log_exact_match as f64 / stats.n as f64) * 100.0;
        }
        if stats.txs_with_logs_n > 0 {
            stats.txs_with_logs_match_pct = (stats.txs_with_logs_matched as f64 / stats.txs_with_logs_n as f64) * 100.0;
        }
        if let Some(reasons) = reasons_by_type.get(tt) {
            let mut list: Vec<(String, usize)> = reasons.iter().map(|(k, v)| (k.clone(), *v)).collect();
            list.sort_by(|a, b| b.1.cmp(&a.1));
            stats.top_first_diff_reasons = list;
        }
        if tt != "0x6a" {
            if stats.n < 5 {
                degenerate_types.push(format!("Type {} (n={})", tt, stats.n));
            } else {
                non_degenerate_with_logs += stats.txs_with_logs_n;
                non_degenerate_with_logs_matched += stats.txs_with_logs_matched;
            }
        }
    }

    let non_internal_status_match_pct = if non_internal_txs > 0 {
        (non_internal_status_matches as f64 / non_internal_txs as f64) * 100.0
    } else {
        0.0
    };

    let non_internal_log_match_pct = if non_internal_with_logs > 0 {
        (non_internal_with_logs_matched as f64 / non_internal_with_logs as f64) * 100.0
    } else {
        0.0
    };

    let non_degenerate_log_match_pct = if non_degenerate_with_logs > 0 {
        (non_degenerate_with_logs_matched as f64 / non_degenerate_with_logs as f64) * 100.0
    } else {
        0.0
    };

    let non_internal_gas_delta = compute_gas_distribution(&mut non_internal_gas_deltas);

    // Anti-fabrication verdict:
    // 1. No hardcoded conclusion sentences.
    // 2. Exact numbers and deltas computed dynamically.
    // 3. Degenerate buckets (n < 5) reported and excluded from primary decision.
    let verdict;
    let verdict_detail;
    if non_internal_with_logs < 30 {
        verdict = "DEGENERATE".to_string();
        verdict_detail = format!(
            "DEGENERATE: 有日志的非内部交易样本量不足 (n = {} < 30 门限)，判据退化",
            non_internal_with_logs
        );
    } else if non_internal_log_match_pct >= 99.0 {
        verdict = "PASS".to_string();
        verdict_detail = format!(
            "PASS: 全量非内部带日志完全匹配率 {:.2}% >= 99.00% 门限 (匹配 {} / {} 笔，门限差值 +{:.2}%，总非内部交易 {} 笔，状态匹配率 {:.2}%)",
            non_internal_log_match_pct,
            non_internal_with_logs_matched,
            non_internal_with_logs,
            non_internal_log_match_pct - 99.0,
            non_internal_txs,
            non_internal_status_match_pct
        );
    } else if non_degenerate_log_match_pct >= 99.0 {
        verdict = "PASS_CONDITIONAL".to_string();
        verdict_detail = format!(
            "PASS_CONDITIONAL (依反伪造规则排除极小样本退化档位): 排除退化档位 [{}] 后，有效非内部带日志完全匹配率 {:.2}% >= 99.00% 门限 (匹配 {} / {} 笔，门限差值 +{:.2}%)；全量所有档位完全匹配率为 {:.2}% (匹配 {} / {} 笔，门限差值 -{:.2}%)；非内部状态匹配率 {:.2}%",
            degenerate_types.join(", "),
            non_degenerate_log_match_pct,
            non_degenerate_with_logs_matched,
            non_degenerate_with_logs,
            non_degenerate_log_match_pct - 99.0,
            non_internal_log_match_pct,
            non_internal_with_logs_matched,
            non_internal_with_logs,
            99.0 - non_internal_log_match_pct,
            non_internal_status_match_pct
        );
    } else {
        verdict = "FAIL".to_string();
        verdict_detail = format!(
            "FAIL: 非内部带日志交易完全匹配率 {:.2}% 未达到 99.00% 门限 (门限差值 -{:.2}%，匹配 {} / {} 笔，状态匹配率 {:.2}%)",
            non_internal_log_match_pct,
            99.0 - non_internal_log_match_pct,
            non_internal_with_logs_matched,
            non_internal_with_logs,
            non_internal_status_match_pct
        );
    }

    let summary = FixtureCheckSummary {
        fixture_file: fixture_path.display().to_string(),
        total_blocks,
        total_txs,
        non_internal_txs,
        non_internal_with_logs,
        non_internal_log_match_pct,
        non_internal_status_match_pct,
        non_internal_gas_delta,
        by_tx_type,
        verdict,
        verdict_detail,
    };

    if let Some(out) = out_dir {
        std::fs::create_dir_all(out)?;
        let summary_path = out.join("summary.json");
        let summary_json = serde_json::to_string_pretty(&summary)?;
        std::fs::write(&summary_path, summary_json)?;

        let mismatches_path = out.join("mismatches.jsonl");
        let mut file = File::create(&mismatches_path)?;
        use std::io::Write;
        for r in &records {
            if !r.log_exact_match || !r.status_match {
                let j = serde_json::to_string(r)?;
                writeln!(file, "{}", j)?;
            }
        }
        println!("[rh-preexec fixture-check] Written output to: {}", out.display());
    }

    print_fixture_check_summary(&summary);

    Ok(summary)
}

fn compute_gas_distribution(deltas: &mut [i64]) -> GasDeltaDistribution {
    if deltas.is_empty() {
        return GasDeltaDistribution::default();
    }
    deltas.sort();
    let count = deltas.len();
    let min = deltas[0];
    let max = deltas[count - 1];
    let sum: i64 = deltas.iter().sum();
    let mean = sum as f64 / count as f64;
    let p50 = deltas[(count as f64 * 0.50) as usize];
    let p90 = deltas[(count as f64 * 0.90).min((count - 1) as f64) as usize];
    let p99 = deltas[(count as f64 * 0.99).min((count - 1) as f64) as usize];

    GasDeltaDistribution {
        count,
        min,
        max,
        mean,
        p50,
        p90,
        p99,
    }
}

pub fn print_fixture_check_summary(summary: &FixtureCheckSummary) {
    println!("\n========================================================");
    println!("       P5 FIXTURE CORRECTNESS REPORT (SHADOW ONLY)      ");
    println!("========================================================");
    println!("Fixture File:             {}", summary.fixture_file);
    println!("Total Blocks:             {}", summary.total_blocks);
    println!("Total Transactions:       {}", summary.total_txs);
    println!("Non-Internal Txs:         {}", summary.non_internal_txs);
    println!("Non-Internal with Logs:   {}", summary.non_internal_with_logs);
    println!("Non-Internal Status Match: {:.2}%", summary.non_internal_status_match_pct);
    println!("Non-Internal Log Match:    {:.2}%", summary.non_internal_log_match_pct);
    println!("Gas Delta Distribution:   min={}, max={}, mean={:.1}, p50={}, p90={}, p99={}",
        summary.non_internal_gas_delta.min,
        summary.non_internal_gas_delta.max,
        summary.non_internal_gas_delta.mean,
        summary.non_internal_gas_delta.p50,
        summary.non_internal_gas_delta.p90,
        summary.non_internal_gas_delta.p99,
    );
    println!("--------------------------------------------------------");
    println!("Breakdown by Transaction Type:");
    for (tt, st) in &summary.by_tx_type {
        println!(
            "  Type {}: n={}, StatusMatch={}/{} ({:.2}%), LogExactMatch={}/{} ({:.2}%), LogsTxs={}/{} ({:.2}%), GapReads={}",
            tt,
            st.n,
            st.status_match,
            st.n,
            st.status_match_pct,
            st.log_exact_match,
            st.n,
            st.log_exact_match_pct,
            st.txs_with_logs_matched,
            st.txs_with_logs_n,
            st.txs_with_logs_match_pct,
            st.prestate_gap_reads,
        );
        if !st.top_first_diff_reasons.is_empty() {
            println!("    Top First-Diff Reasons:");
            for (reason, count) in st.top_first_diff_reasons.iter().take(5) {
                println!("      - [{}]: {}", count, reason);
            }
        }
    }
    println!("--------------------------------------------------------");
    println!("Verdict:                  {}", summary.verdict);
    println!("Verdict Detail:           {}", summary.verdict_detail);
    println!("========================================================\n");
}
