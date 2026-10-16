//! G2 v3.1 universe: registry file loader, PoolGraph builder and the multi-pool / multi-tick state reader. SHADOW ONLY (reads, never writes).
//!
//! Universe file (JSON, REQUIRED; missing / unparsable / empty / zero loadable pools => the binary refuses to start). Schema `g2-universe-v1`:
//! ```json
//! { "schema": "g2-universe-v1", "pool_manager": "0x..",            // required iff any V4 pool is listed
//!   "pools": [ { "address": "0x..", "kind": "V3", "token0": "0x..", "token1": "0x..", "fee_pips": 500, "tick_spacing": 10, "evidence_sha256": "<64 hex>" },
//!              { "address": "0x..", "kind": "V2", "token0": "0x..", "token1": "0x..", "fee_bps": 30, "factory": "0x..", "evidence_sha256": ".." },
//!              { "kind": "V4", "pool_id": "0x<32 bytes>", "pool_key": {"currency0":"0x..","currency1":"0x..","fee":500,"tick_spacing":10,"hooks":"0x000..0"}, "token0": "0x..", "token1": "0x..", "evidence_sha256": ".." } ] }
//! ```
//! A listed pool that fails validation is NOT loaded and is counted by reason (never silently dropped, never defaulted): missing evidence, V2 without fee evidence / factory,
//! V4 with hooks != 0 or a dynamic fee or a pool_id that is not keccak(abi.encode(poolKey)), unsorted tokens, duplicates, V2 factory fee conflicts.
//! `tax_free` (optional bool, default = ASSUMED true, counted in `tax_assumed`; false => not loaded).
//!
//! State reading (all pure over a `StateSource`; the same code runs over the node RPC pinned to a block hash and over the full-execution REVM overlay):
//!   V2: reserves = slot 8 (packed).  V3: slot0 = slot 0, liquidity = slot 4, tickBitmap = mapping at slot 6, ticks = mapping at slot 5 (UniswapV3Pool layout).
//!   V4: PoolManager `_pools` = slot 6; state base = keccak(poolId . 6); slot0 = base, liquidity = base+3, ticks = base+4, tickBitmap = base+5 (v4-core StateLibrary layout).
//! V3/V4 windows cover +-`word_radius` bitmap words around the current tick's word and carry EVERY initialized tick in them; the quoter runs with word_boundary_steps=true and fails
//! with STATE_RANGE_INCOMPLETE when a swap would leave the window (the pool is never quoted as if the window were the whole book).
use crate::blockpack::keccak256;
use rh_core::amm_state::PoolState;
use rh_core::types::{normalize_token_addr, PoolId, Venue};
use rh_core::v2_math::{V2FeeTable, V2FeeTableEntry};
use rh_discovery::PoolGraph;
use rh_quote::tick_window::{clamp_tick_window, LocalTickWindow};
use rh_quote::PoolQuoteMeta;
use ruint::aliases::U256;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};

pub const SCHEMA: &str = "g2-universe-v1";
pub const SCHEMA_R2: &str = "rh-pool-universe.v1";
pub const MAX_POOLS: usize = 4096;
const V4_DYNAMIC_FEE_FLAG: u32 = 0x80_0000;
pub type Addr = [u8; 20];
/// Storage layout of one V3-style pool implementation (measured per implementation, see layouts.json / HANDOFF-V3.1c). Slots are absolute (a hashed-base implementation carries base+offset).
/// `liq_shift`: bit offset of the 128-bit liquidity inside its slot. The price slot always packs sqrtPriceX96 in bits 0..160 and the signed tick in bits 160..184.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LayoutSpec { pub slot0: U256, pub liq: U256, pub liq_shift: u32, pub ticks_map: U256, pub bitmap_map: U256 }
impl LayoutSpec { /// UniswapV3Pool: slot0=0, liquidity=4, ticks=5, tickBitmap=6
    pub fn std() -> Self { Self { slot0: U256::ZERO, liq: U256::from(4u64), liq_shift: 0, ticks_map: U256::from(5u64), bitmap_map: U256::from(6u64) } } }

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Kind { V2, V3, V4 }
#[derive(Clone, Debug)]
pub struct V4Key { pub pool_id: [u8; 32], pub c0: Addr, pub c1: Addr, pub fee: u32, pub tick_spacing: i32, pub hooks: Addr }
#[derive(Clone, Debug)]
pub struct UPool {
    pub kind: Kind, pub id: PoolId, /// pool contract (V2/V3) or the PoolManager (V4): the account whose storage holds the state
    pub addr: Addr, pub token0: Addr, pub token1: Addr, /// pips (V3 fee_pips, V4 pool_key.fee, V2 fee_bps*100)
    pub fee_pips: u32, pub fee_bps: Option<u32>, pub tick_spacing: i32, pub factory: Option<Addr>, pub v4: Option<V4Key>, pub evidence: String,
    /// registry flag `production_eligible` (shadow mode loads everything and only RECORDS it per candidate leg; `--require-eligible` makes it a hard gate)
    pub eligible: bool, pub code_hash: Option<String>,
    /// V3 storage layout. None for V2/V4, and for an R2 V3 pool until `Universe::apply_layouts` assigned one (a V3 pool without layout gets NO state: never decoded with a default layout)
    pub layout: Option<LayoutSpec>, pub layout_id: Option<String>,
    /// v3.1d token transfer-tax gate: Some(reason) = a token of this pool is TAXED or its tax is UNKNOWN => the pool is never part of a candidate (it is still read, so blocked candidates can be counted)
    pub tax_block: Option<String>,
}
#[derive(Clone, Debug)]
pub struct Universe { pub pools: Vec<UPool>, pub pool_manager: Option<Addr>, pub sha256: String, pub declared: usize, pub skipped: BTreeMap<String, u64>, pub skipped_detail: Vec<(String, String)>, pub tax_assumed: u64, pub v2_factory_fee_bps: HashMap<Addr, u32>,
    pub schema: String, pub anchor_block: Option<String>, pub evidence_file: Option<Value>, pub excluded_in_file: Option<Value>, pub v2_zero_fee_pools: u64, pub layout_info: Option<Value>, pub token_tax_info: Option<Value> }

fn parse_hex_n(v: Option<&Value>, n: usize) -> Option<Vec<u8>> { let s = v?.as_str()?; let t = s.strip_prefix("0x").unwrap_or(s); if t.len() != n * 2 { return None; } hex::decode(t).ok() }
fn parse_addr(v: Option<&Value>) -> Option<Addr> { let b = parse_hex_n(v, 20)?; let mut a = [0u8; 20]; a.copy_from_slice(&b); Some(a) }
fn parse_h32(v: Option<&Value>) -> Option<[u8; 32]> { let b = parse_hex_n(v, 32)?; let mut a = [0u8; 32]; a.copy_from_slice(&b); Some(a) }
fn word_u64(v: u64) -> [u8; 32] { let mut w = [0u8; 32]; w[24..].copy_from_slice(&v.to_be_bytes()); w }
fn word_addr(a: &Addr) -> [u8; 32] { let mut w = [0u8; 32]; w[12..].copy_from_slice(a); w }
/// two's-complement sign-extended 32-byte word of a signed key (int16 word position / int24 tick)
pub fn word_i64(v: i64) -> [u8; 32] { let mut w = if v < 0 { [0xffu8; 32] } else { [0u8; 32] }; w[24..].copy_from_slice(&v.to_be_bytes()); w }
/// keccak256(abi.encode(poolKey)) = keccak(c0 . c1 . fee . tickSpacing . hooks), 5 words
pub fn v4_pool_id(k: &V4Key) -> [u8; 32] { let mut b = Vec::with_capacity(160); b.extend_from_slice(&word_addr(&k.c0)); b.extend_from_slice(&word_addr(&k.c1)); b.extend_from_slice(&word_u64(k.fee as u64)); b.extend_from_slice(&word_i64(k.tick_spacing as i64)); b.extend_from_slice(&word_addr(&k.hooks)); keccak256(&b) }
/// abi.encode(PoolKey) for the executor's V4 leg `poolKey` bytes (5 static words)
pub fn v4_pool_key_bytes(k: &V4Key) -> Vec<u8> { let mut b = Vec::with_capacity(160); b.extend_from_slice(&word_addr(&k.c0)); b.extend_from_slice(&word_addr(&k.c1)); b.extend_from_slice(&word_u64(k.fee as u64)); b.extend_from_slice(&word_i64(k.tick_spacing as i64)); b.extend_from_slice(&word_addr(&k.hooks)); b }
pub fn mapping_slot(key_word: [u8; 32], slot: U256) -> U256 { let mut b = [0u8; 64]; b[..32].copy_from_slice(&key_word); b[32..].copy_from_slice(&slot.to_be_bytes::<32>()); U256::from_be_bytes(keccak256(&b)) }
fn v4_base(pool_id: &[u8; 32]) -> U256 { let mut b = [0u8; 64]; b[..32].copy_from_slice(pool_id); b[32..].copy_from_slice(&U256::from(6u64).to_be_bytes::<32>()); U256::from_be_bytes(keccak256(&b)) }

impl UPool {
    /// the storage slots that define this pool's quotable base state (what the audit compares against the node)
    pub fn state_keys(&self) -> Vec<(Addr, U256)> {
        match layout(self) { Some(l) => vec![(l.acct, l.slot0), (l.acct, l.liq)], None => vec![(self.addr, U256::from(8u64))] }
    }
}
impl Universe {
    pub fn load_file(path: &std::path::Path) -> Result<Universe, String> { Universe::load_file_with(path, None) }
    /// `evidence`: explicit evidence.jsonl path; default = `evidence.jsonl` next to the universe file. REQUIRED (and verified record by record) for schema `rh-pool-universe.v1`; ignored for `g2-universe-v1`.
    pub fn load_file_with(path: &std::path::Path, evidence: Option<&std::path::Path>) -> Result<Universe, String> {
        let b = std::fs::read(path).map_err(|e| format!("universe_unreadable:{}", e))?;
        let is_r2 = serde_json::from_slice::<Value>(&b).ok().and_then(|v| v.get("schema").and_then(Value::as_str).map(|s| s == SCHEMA_R2)).unwrap_or(false);
        if !is_r2 { return Universe::parse(&b); }
        let ep = evidence.map(|p| p.to_path_buf()).unwrap_or_else(|| path.with_file_name("evidence.jsonl"));
        let eb = std::fs::read(&ep).map_err(|e| format!("r2_evidence_jsonl_required_next_to_universe({}):{}", ep.display(), e))?;
        let mut u = Universe::parse_r2(&b, &eb)?;
        use sha2::Digest; if let Some(Value::Object(m)) = u.evidence_file.as_mut() { m.insert("path".into(), json!(ep.display().to_string())); m.insert("sha256".into(), json!(format!("{:x}", sha2::Sha256::digest(&eb)))); }
        Ok(u)
    }
    /// load_file_with + the per-implementation V3 layout table. `rh-pool-universe.v1` REQUIRES the table (no default layout exists for it); `g2-universe-v1` (synthetic/test) must not be given one.
    pub fn load_file_full(path: &std::path::Path, evidence: Option<&std::path::Path>, layouts: Option<&std::path::Path>) -> Result<Universe, String> {
        let mut u = Universe::load_file_with(path, evidence)?;
        match (u.schema.as_str() == SCHEMA_R2, layouts) {
            (true, None) => return Err("r2_layout_table_required(--universe-layouts)".into()),
            (false, Some(_)) => return Err("layout_table_only_valid_for_rh_pool_universe_v1".into()),
            (true, Some(lp)) => { let b = std::fs::read(lp).map_err(|e| format!("layout_table_unreadable({}):{}", lp.display(), e))?; u.apply_layouts(&b, &lp.display().to_string())?; }
            (false, None) => {}
        }
        Ok(u)
    }
    /// v3.1d TOKEN TRANSFER-TAX GATE (`g2-token-tax-v1`). A pool may be part of a candidate only if BOTH its tokens are PROVEN zero-tax (status ZERO with an explicit `bps: 0` and an evidence record). TAXED, UNKNOWN or absent => the pool
    /// is gate-blocked (reason `taxed:<token>` / `unknown:<token>`), in shadow AND production mode. The table is bound to this registry + evidence by sha256. Blocked pools stay loaded and are still read so the number of candidates the gate stopped is measurable.
    pub fn apply_token_tax(&mut self, bytes: &[u8], path: &str) -> Result<(), String> {
        use sha2::Digest;
        let t_sha = format!("{:x}", sha2::Sha256::digest(bytes));
        let v: Value = serde_json::from_slice(bytes).map_err(|e| format!("token_tax_json:{}", e))?;
        let schema = v.get("schema").and_then(Value::as_str).unwrap_or("").to_string();
        let mut status: HashMap<Addr, &'static str> = HashMap::new(); let mut observation_only = false; let mut anchor: Option<Value> = None;
        if schema == "rh-observation-allowlist.v1" {
            // second-tier OBSERVATION allowlist (proofscope TRANSFER_SCREEN = balance deltas of plain transfers only, NOT a swap proof). Shadow filtering only: it can never be a production admission (see the binary: refused together with --require-eligible).
            if v.get("production_eligible_all_false") != Some(&Value::Bool(true)) { return Err("observation_allowlist_must_declare_production_eligible_all_false".into()); }
            let rows = v.get("tokens").and_then(Value::as_array).ok_or("observation_allowlist_tokens_missing")?;
            let rank = |x: &str| match x { "TAXED" => 2, "UNKNOWN" => 1, _ => 0 };
            for r in rows {
                let a = parse_addr(r.get("token_address_lower")).ok_or("observation_allowlist_bad_token_address")?;
                let st: &'static str = match r.get("token_status").and_then(Value::as_str) {
                    Some("ZERO_TAX_OBSERVED") => { let z = |k: &str| r.get(k).and_then(Value::as_u64) == Some(0);
                        if r.get("proofscope").and_then(Value::as_str) == Some("TRANSFER_SCREEN") && z("exact_tax_bps") && z("in_tax_bps") && z("out_tax_bps") && r.get("production_eligible") == Some(&Value::Bool(false)) { "ZERO" } else { "UNKNOWN" } }
                    Some("TAX_OBSERVED") => "TAXED", _ => "UNKNOWN" };
                let prev = status.get(&a).copied(); if prev.map_or(true, |p| rank(st) > rank(p)) { status.insert(a, st); }
            }
            observation_only = true; anchor = v.get("anchor_block").cloned();
        } else if schema == "g2-token-tax-v1" {
            if v.get("chain_id").and_then(Value::as_u64) != Some(4663) { return Err("token_tax_chain_id_must_be_4663".into()); }
            if v.get("universe_sha256").and_then(Value::as_str) != Some(self.sha256.as_str()) { return Err("token_tax_universe_sha256_mismatch".into()); }
            let ev_sha = self.evidence_file.as_ref().and_then(|e| e.get("sha256")).and_then(Value::as_str).unwrap_or("").to_string();
            if v.get("evidence_sha256").and_then(Value::as_str) != Some(ev_sha.as_str()) || ev_sha.is_empty() { return Err("token_tax_evidence_sha256_mismatch".into()); }
            let toks = v.get("tokens").and_then(Value::as_object).ok_or("token_tax_tokens_missing")?;
            for (k, e) in toks {
                let a = parse_addr(Some(&json!(k))).ok_or_else(|| format!("token_tax_bad_token_address:{}", k))?;
                let st = match e.get("status").and_then(Value::as_str) { Some("ZERO") => "ZERO", Some("TAXED") => "TAXED", Some("UNKNOWN") => "UNKNOWN", _ => return Err(format!("token_tax_bad_status:{}", k)) };
                if st == "ZERO" && !(e.get("bps").and_then(Value::as_u64) == Some(0) && e.get("evidence").map_or(false, |x| x.is_object() && !x.as_object().unwrap().is_empty())) { return Err(format!("token_tax_zero_without_proof:{}", k)); }
                if st == "TAXED" && e.get("bps").and_then(Value::as_u64).map_or(true, |b| b == 0) { return Err(format!("token_tax_taxed_without_positive_bps:{}", k)); }
                status.insert(a, st);
            }
            anchor = v.get("pinned_block").cloned();
        } else { return Err("token_tax_schema_must_be_g2-token-tax-v1_or_rh-observation-allowlist.v1".into()); }
        let hx = |a: &Addr| format!("0x{}", hex::encode(a));
        let mut universe_tokens: HashSet<Addr> = HashSet::new(); let (mut blocked_taxed, mut blocked_unknown) = (0u64, 0u64); let mut per_token: BTreeMap<String, u64> = BTreeMap::new();
        for p in self.pools.iter_mut() {
            p.tax_block = None; let mut reason: Option<String> = None;
            for t in [p.token0, p.token1] { universe_tokens.insert(t);
                match status.get(&t).copied() { Some("ZERO") => {}, Some("TAXED") => { reason = Some(format!("taxed:{}", hx(&t))); },
                    _ => { if !reason.as_deref().map_or(false, |r| r.starts_with("taxed:")) { reason = Some(format!("unknown:{}", hx(&t))); } } } }
            if let Some(r) = &reason { if r.starts_with("taxed:") { blocked_taxed += 1; } else { blocked_unknown += 1; } *per_token.entry(r.split(':').nth(1).unwrap_or("").to_string()).or_insert(0) += 1; }
            p.tax_block = reason;
        }
        let (mut z, mut tx, mut un) = (0u64, 0u64, 0u64); for t in &universe_tokens { match status.get(t).copied() { Some("ZERO") => z += 1, Some("TAXED") => tx += 1, _ => un += 1 } }
        self.token_tax_info = Some(json!({"path": path, "sha256": t_sha, "schema": schema, "observation_only_not_a_production_admission": observation_only, "pinned_block": anchor, "universe_tokens": universe_tokens.len(), "tokens_zero": z, "tokens_taxed": tx, "tokens_unknown": un,
            "pools_blocked_taxed": blocked_taxed, "pools_blocked_unknown": blocked_unknown, "pools_clean": self.pools.iter().filter(|p| p.tax_block.is_none()).count(), "blocked_pools_by_token": per_token}));
        Ok(())
    }
    pub fn token_tax_is_observation_only(&self) -> bool { self.token_tax_info.as_ref().and_then(|i| i.get("observation_only_not_a_production_admission")).and_then(Value::as_bool).unwrap_or(false) }
    pub fn tax_blocked_ids(&self) -> HashSet<PoolId> { self.pools.iter().filter(|p| p.tax_block.is_some()).map(|p| p.id).collect() }
    /// first gate reason among the given pools (None = all clean)
    pub fn tax_gate_reason(&self, ids: &[PoolId]) -> Option<String> { let ix = self.index_of(); ids.iter().find_map(|i| ix.get(i).and_then(|k| self.pools[*k].tax_block.clone())) }
    /// Assign every R2 V3 pool its storage layout from the layout table (`g2-v3-layouts-v1`), keyed by runtime code hash and bound to this exact registry + evidence file by sha256.
    /// A V3 pool whose code hash is absent, whose factory differs from the table entry, whose entry has no layout (LAYOUT_UNKNOWN) or that is listed in `excluded_pools` is NOT loaded and counted.
    pub fn apply_layouts(&mut self, bytes: &[u8], path: &str) -> Result<(), String> {
        use sha2::Digest;
        let t_sha = format!("{:x}", sha2::Sha256::digest(bytes));
        let v: Value = serde_json::from_slice(bytes).map_err(|e| format!("layout_table_json:{}", e))?;
        if v.get("schema").and_then(Value::as_str) != Some("g2-v3-layouts-v1") { return Err("layout_table_schema_must_be_g2-v3-layouts-v1".into()); }
        if v.get("chain_id").and_then(Value::as_u64) != Some(4663) { return Err("layout_table_chain_id_must_be_4663".into()); }
        if v.get("universe_sha256").and_then(Value::as_str) != Some(self.sha256.as_str()) { return Err("layout_table_universe_sha256_mismatch".into()); }
        let ev_sha = self.evidence_file.as_ref().and_then(|e| e.get("sha256")).and_then(Value::as_str).unwrap_or("").to_string();
        if v.get("evidence_sha256").and_then(Value::as_str) != Some(ev_sha.as_str()) || ev_sha.is_empty() { return Err("layout_table_evidence_sha256_mismatch".into()); }
        let hx_u256 = |x: Option<&Value>| -> Option<U256> { let s = x?.as_str()?; let t = s.strip_prefix("0x")?; if t.is_empty() || t.len() > 64 { return None; } U256::from_str_radix(t, 16).ok() };
        let mut specs: HashMap<String, LayoutSpec> = HashMap::new();
        for (id, l) in v.get("layouts").and_then(Value::as_object).ok_or("layout_table_layouts_missing")? {
            let shift = l.get("liq_shift").and_then(Value::as_u64).ok_or("layout_liq_shift_missing")?; if shift > 128 { return Err("layout_liq_shift_out_of_range".into()); }
            if l.get("tick_info").and_then(Value::as_str) != Some("uniswap_v3_packed_gross_lo128_net_hi128") { return Err(format!("layout_{}_tick_info_format_unsupported", id)); }
            if l.get("price_pack").and_then(Value::as_str) != Some("sqrt_lo160_tick_bits160_184") { return Err(format!("layout_{}_price_pack_unsupported", id)); }
            specs.insert(id.clone(), LayoutSpec { slot0: hx_u256(l.get("slot0")).ok_or("layout_slot0_bad")?, liq: hx_u256(l.get("liq")).ok_or("layout_liq_bad")?, liq_shift: shift as u32, ticks_map: hx_u256(l.get("ticks")).ok_or("layout_ticks_bad")?, bitmap_map: hx_u256(l.get("bitmap")).ok_or("layout_bitmap_bad")? });
        }
        let by = v.get("by_code_hash").and_then(Value::as_object).ok_or("layout_table_by_code_hash_missing")?;
        let excl = v.get("excluded_pools").and_then(Value::as_object);
        let mut loaded_by_layout: BTreeMap<String, u64> = BTreeMap::new(); let mut excluded_detail: Vec<(String, String)> = Vec::new();
        let mut keep: Vec<UPool> = Vec::with_capacity(self.pools.len());
        for mut p in std::mem::take(&mut self.pools) {
            if p.kind != Kind::V3 { keep.push(p); continue; }
            let a_hex = format!("0x{}", hex::encode(p.addr));
            let why: Option<String> = (|| {
                if let Some(e) = excl.and_then(|m| m.iter().find(|(k, _)| k.eq_ignore_ascii_case(&a_hex))) { return Some(format!("layout_pool_excluded_by_acceptance:{}", e.1.as_str().unwrap_or("?"))); }
                let Some(ch) = p.code_hash.clone() else { return Some("layout_code_hash_missing".to_string()) }; let Some(ent) = by.get(&ch) else { return Some("layout_not_in_table".to_string()) };
                let fac_ok = ent.get("factory").and_then(Value::as_str).map(|f| p.factory.map_or(false, |pf| f.eq_ignore_ascii_case(&format!("0x{}", hex::encode(pf))))).unwrap_or(false);
                if !fac_ok { return Some("layout_factory_mismatch".to_string()); }
                match ent.get("layout").and_then(Value::as_str) { None => Some(format!("layout_unknown:{}", ent.get("reason").and_then(Value::as_str).unwrap_or("LAYOUT_UNKNOWN").split(|c: char| c == ' ' || c == '(').next().unwrap_or("LAYOUT_UNKNOWN"))),
                    Some(id) => match specs.get(id) { None => Some("layout_id_not_defined".to_string()), Some(sp) => { p.layout = Some(*sp); p.layout_id = Some(id.to_string()); None } } }
            })();
            match why { None => { *loaded_by_layout.entry(p.layout_id.clone().unwrap()).or_insert(0) += 1; keep.push(p); }
                Some(w) => { *self.skipped.entry(w.clone()).or_insert(0) += 1; if excluded_detail.len() < 512 { excluded_detail.push((a_hex, w)); } } }
        }
        self.pools = keep;
        self.layout_info = Some(json!({"path": path, "sha256": t_sha, "schema": "g2-v3-layouts-v1", "pinned_block": v.get("pinned_block"), "loaded_v3_by_layout": loaded_by_layout, "excluded_v3_detail_first_512": excluded_detail}));
        if self.pools.is_empty() { return Err(format!("universe_zero_loadable_pools_after_layouts(skipped={:?})", self.skipped)); }
        Ok(())
    }
    pub fn parse(bytes: &[u8]) -> Result<Universe, String> {
        use sha2::Digest;
        let sha = format!("{:x}", sha2::Sha256::digest(bytes));
        let v: Value = serde_json::from_slice(bytes).map_err(|e| format!("universe_json:{}", e))?;
        if v.get("schema").and_then(Value::as_str) != Some(SCHEMA) { return Err(format!("universe_schema_must_be_{}", SCHEMA)); }
        let arr = v.get("pools").and_then(Value::as_array).ok_or("universe_pools_missing")?;
        if arr.is_empty() { return Err("universe_empty".into()); }
        if arr.len() > MAX_POOLS { return Err(format!("universe_too_large_{}_max_{}", arr.len(), MAX_POOLS)); }
        let pool_manager = match v.get("pool_manager") { None | Some(Value::Null) => None, Some(x) => Some(parse_addr(Some(x)).ok_or("pool_manager_bad_address")?) };
        let mut u = Universe { pools: Vec::new(), pool_manager, sha256: sha, declared: arr.len(), skipped: BTreeMap::new(), skipped_detail: Vec::new(), tax_assumed: 0, v2_factory_fee_bps: HashMap::new(), schema: SCHEMA.to_string(), anchor_block: None, evidence_file: None, excluded_in_file: None, v2_zero_fee_pools: 0, layout_info: None, token_tax_info: None };
        let mut seen: HashSet<PoolId> = HashSet::new();
        for (i, p) in arr.iter().enumerate() {
            match u.parse_pool(p, &mut seen) { Ok(up) => u.pools.push(up), Err(reason) => { *u.skipped.entry(reason.clone()).or_insert(0) += 1; if u.skipped_detail.len() < 256 { u.skipped_detail.push((format!("#{}:{}", i, p.get("address").and_then(Value::as_str).or(p.get("pool_id").and_then(Value::as_str)).unwrap_or("?")), reason)); } } }
        }
        if u.pools.is_empty() { return Err(format!("universe_zero_loadable_pools(skipped={:?})", u.skipped)); }
        Ok(u)
    }
    /// Real registry `rh-pool-universe.v1` (top keys supported_pools / excluded_pools). EVERY pool field is checked against `evidence.jsonl`: each `evidence_ref[field]` must be the record_sha256 of exactly one
    /// error-free evidence record for (pool, field) and the decoded value (token0/token1/factory/fee/tickSpacing) must equal the registry value; the code hash must be keccak256 of the recorded code.
    /// A pool failing any check is NOT loaded and counted by reason; missing fields are never defaulted (`production_eligible` included).
    pub fn parse_r2(bytes: &[u8], evidence: &[u8]) -> Result<Universe, String> {
        use sha2::Digest;
        let sha = format!("{:x}", sha2::Sha256::digest(bytes));
        let v: Value = serde_json::from_slice(bytes).map_err(|e| format!("universe_json:{}", e))?;
        if v.get("schema").and_then(Value::as_str) != Some(SCHEMA_R2) { return Err(format!("universe_schema_must_be_{}", SCHEMA_R2)); }
        if v.get("chain_id").and_then(Value::as_u64) != Some(4663) { return Err("universe_chain_id_must_be_4663".into()); }
        let arr = v.get("supported_pools").and_then(Value::as_array).ok_or("universe_supported_pools_missing")?;
        if arr.is_empty() { return Err("universe_empty".into()); } if arr.len() > MAX_POOLS { return Err(format!("universe_too_large_{}_max_{}", arr.len(), MAX_POOLS)); }
        // evidence index: (target lowercase, field) -> [(record_sha256, raw_result, had_error)]
        let mut idx: HashMap<(String, String), Vec<(String, String, bool)>> = HashMap::new(); let mut lines = 0usize;
        for l in evidence.split(|b| *b == b'\n') { if l.iter().all(|b| b.is_ascii_whitespace()) { continue; } lines += 1;
            let r: Value = serde_json::from_slice(l).map_err(|e| format!("evidence_jsonl_line_{}:{}", lines, e))?;
            let (Some(t), Some(f), Some(h)) = (r.get("target").and_then(Value::as_str), r.get("field").and_then(Value::as_str), r.get("record_sha256").and_then(Value::as_str)) else { return Err(format!("evidence_jsonl_line_{}_missing_target_field_record_sha256", lines)); };
            idx.entry((t.to_ascii_lowercase(), f.to_string())).or_default().push((h.to_ascii_lowercase(), r.get("raw_result").and_then(Value::as_str).unwrap_or("").to_string(), !r.get("error").map_or(true, Value::is_null))); }
        let pool_manager = match v.get("pool_manager") { None | Some(Value::Null) => None, Some(x) => Some(parse_addr(x.get("address")).ok_or("pool_manager_bad_address")?) };
        let mut u = Universe { pools: Vec::new(), pool_manager, sha256: sha, declared: arr.len(), skipped: BTreeMap::new(), skipped_detail: Vec::new(), tax_assumed: 0, v2_factory_fee_bps: HashMap::new(), schema: SCHEMA_R2.to_string(),
            anchor_block: v.get("anchor_block").and_then(Value::as_str).map(String::from), evidence_file: Some(json!({"lines": lines, "records_indexed": idx.len(), "sha256": Value::Null, "path": Value::Null})),
            excluded_in_file: v.get("metrics").and_then(|m| m.get("excluded_by_reason")).cloned().map(|r| json!({"count": v.get("excluded_pools").and_then(Value::as_array).map(|a| a.len()), "by_reason": r})), v2_zero_fee_pools: 0, layout_info: None, token_tax_info: None };
        let mut seen: HashSet<PoolId> = HashSet::new();
        for (i, p) in arr.iter().enumerate() {
            match u.parse_pool_r2(p, &idx, &mut seen) { Ok(up) => { if up.kind == Kind::V2 && up.fee_bps == Some(0) { u.v2_zero_fee_pools += 1; } u.pools.push(up) }
                Err(reason) => { *u.skipped.entry(reason.clone()).or_insert(0) += 1; if u.skipped_detail.len() < 256 { u.skipped_detail.push((format!("#{}:{}", i, p.get("address").and_then(Value::as_str).unwrap_or("?")), reason)); } } }
        }
        if u.pools.is_empty() { return Err(format!("universe_zero_loadable_pools(skipped={:?})", u.skipped)); }
        Ok(u)
    }
    fn parse_pool_r2(&mut self, p: &Value, idx: &HashMap<(String, String), Vec<(String, String, bool)>>, seen: &mut HashSet<PoolId>) -> Result<UPool, String> {
        use sha2::Digest;
        let kind = match p.get("kind").and_then(Value::as_str) { Some("V2") => Kind::V2, Some("V3") => Kind::V3, Some("V4") => return Err("v4_not_supported_by_r2_loader".into()), _ => return Err("bad_kind".into()) };
        let addr = parse_addr(p.get("address")).ok_or("address_bad")?; let (t0, t1) = (parse_addr(p.get("token0")).ok_or("token0_bad")?, parse_addr(p.get("token1")).ok_or("token1_bad")?);
        let factory = parse_addr(p.get("factory")).ok_or("factory_bad")?;
        let eligible = match p.get("production_eligible") { Some(Value::Bool(b)) => *b, _ => return Err("production_eligible_missing".into()) };
        let code_hash = p.get("code_hash").and_then(Value::as_str).map(|s| s.trim_start_matches("0x").to_ascii_lowercase()).filter(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit())).ok_or("code_hash_missing_or_bad")?;
        let eref = p.get("evidence_ref").and_then(Value::as_object).ok_or("evidence_ref_missing")?;
        if t0 == t1 { return Err("identical_tokens".into()); } if t0 > t1 { return Err("tokens_not_sorted".into()); }
        let fields: &[&str] = if kind == Kind::V3 { &["token0", "token1", "factory", "fee", "tickSpacing", "code"] } else { &["token0", "token1", "factory", "code"] };
        let key = format!("0x{}", hex::encode(addr)); let mut refs: Vec<String> = Vec::new();
        for f in fields {
            let want = eref.get(*f).and_then(Value::as_str).map(|s| s.to_ascii_lowercase()).filter(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit())).ok_or_else(|| format!("evidence_ref_missing_{}", f))?;
            let recs = idx.get(&(key.clone(), f.to_string())).ok_or_else(|| format!("evidence_record_missing_{}", f))?;
            if recs.len() != 1 { return Err(format!("evidence_record_not_unique_{}", f)); } let (h, raw, err) = &recs[0];
            if *err || *h != want { return Err(format!("evidence_record_mismatch_{}", f)); }
            let r = raw.strip_prefix("0x").unwrap_or(raw);
            let word = |r: &str| -> Option<Vec<u8>> { if r.len() == 64 { hex::decode(r).ok() } else { None } };
            let a_of = |r: &str| -> Option<Addr> { let w = word(r)?; if w[..12].iter().any(|b| *b != 0) { return None; } let mut a = [0u8; 20]; a.copy_from_slice(&w[12..]); Some(a) };
            let ok = match *f {
                "token0" => a_of(r) == Some(t0), "token1" => a_of(r) == Some(t1), "factory" => a_of(r) == Some(factory),
                "fee" => word(r).map(|w| U256::from_be_slice(&w) == U256::from(p.get("fee_pips").and_then(Value::as_u64).unwrap_or(u64::MAX))).unwrap_or(false),
                "tickSpacing" => word(r).map(|w| { let x = U256::from_be_slice(&w); let neg = w[29] & 0x80 != 0; let lo = (x & U256::from(0xff_ffffu32)).to::<u32>() as i64; (if neg { lo - (1 << 24) } else { lo }) == p.get("tick_spacing").and_then(Value::as_i64).unwrap_or(i64::MIN) }).unwrap_or(false),
                _ => { if r.is_empty() { return Err("code_empty".into()); } hex::decode(r).ok().map(|c| hex::encode(keccak256(&c)) == code_hash).unwrap_or(false) } };
            if !ok { return Err(if *f == "code" { "code_hash_mismatch".to_string() } else { format!("evidence_value_mismatch_{}", f) }); }
            refs.push(want);
        }
        refs.sort(); let evidence = format!("{:x}", sha2::Sha256::digest(refs.join("").as_bytes()));
        let up = if kind == Kind::V3 {
            let fee = p.get("fee_pips").and_then(Value::as_u64).ok_or("v3_fee_pips_missing")?; let ts = p.get("tick_spacing").and_then(Value::as_i64).ok_or("v3_tick_spacing_missing")?;
            if fee == 0 || fee >= 1_000_000 { return Err("v3_fee_pips_out_of_range".into()); } if ts <= 0 || ts > 16384 { return Err("v3_tick_spacing_out_of_range".into()); }
            UPool { kind, id: PoolId::Address(addr), addr, token0: t0, token1: t1, fee_pips: fee as u32, fee_bps: None, tick_spacing: ts as i32, factory: Some(factory), v4: None, evidence, eligible, code_hash: Some(code_hash), layout: None, layout_id: None, tax_block: None }
        } else {
            let bps = p.get("fee_bps").and_then(Value::as_u64).ok_or("v2_fee_bps_evidence_missing")?; let (n, d) = (p.get("fee_numerator").and_then(Value::as_u64).ok_or("v2_fee_numerator_missing")?, p.get("fee_denominator").and_then(Value::as_u64).ok_or("v2_fee_denominator_missing")?);
            if bps >= 10_000 { return Err("v2_fee_bps_out_of_range".into()); } if d == 0 || n * 10_000 != bps * d { return Err("v2_fee_fraction_inconsistent".into()); }
            if !p.get("factory_evidence").and_then(Value::as_str).map_or(false, |s| !s.trim().is_empty()) { return Err("v2_factory_evidence_missing".into()); }
            if let Some(prev) = self.v2_factory_fee_bps.get(&factory) { if *prev as u64 != bps { return Err("v2_factory_fee_conflict".into()); } }
            UPool { kind, id: PoolId::Address(addr), addr, token0: t0, token1: t1, fee_pips: bps as u32 * 100, fee_bps: Some(bps as u32), tick_spacing: 0, factory: Some(factory), v4: None, evidence, eligible, code_hash: Some(code_hash), layout: None, layout_id: None, tax_block: None }
        };
        if !seen.insert(up.id) { return Err("duplicate_pool".into()); }
        if let (Kind::V2, Some(f), Some(b)) = (up.kind, up.factory, up.fee_bps) { self.v2_factory_fee_bps.insert(f, b); }
        Ok(up)
    }
    /// production gate: drop every pool whose registry flag `production_eligible` is not true (counted). Shadow mode does NOT call this (it only records eligibility per candidate leg).
    pub fn retain_eligible(&mut self) -> Result<(), String> {
        let before = self.pools.len(); self.pools.retain(|p| p.eligible); let dropped = before - self.pools.len();
        if dropped > 0 { *self.skipped.entry("ineligible_excluded_by_require_eligible_gate".into()).or_insert(0) += dropped as u64; }
        if self.pools.is_empty() { return Err("require_eligible_left_zero_pools".into()); } Ok(())
    }
    fn parse_pool(&mut self, p: &Value, seen: &mut HashSet<PoolId>) -> Result<UPool, String> {
        let kind = match p.get("kind").and_then(Value::as_str) { Some("V2") => Kind::V2, Some("V3") => Kind::V3, Some("V4") => Kind::V4, _ => return Err("bad_kind".into()) };
        let evidence = p.get("evidence_sha256").and_then(Value::as_str).map(|s| s.to_ascii_lowercase());
        let evidence = match evidence { Some(e) if e.len() == 64 && e.bytes().all(|c| c.is_ascii_hexdigit()) => e, _ => return Err("evidence_sha256_missing_or_bad".into()) };
        if p.get("tax_free") == Some(&Value::Bool(false)) { return Err("tax_free_false".into()); }
        let tax_assumed = !matches!(p.get("tax_free"), Some(Value::Bool(true)));
        let (o0, o1) = (parse_addr(p.get("token0")), parse_addr(p.get("token1")));
        let up = match kind {
            Kind::V2 | Kind::V3 => {
                let addr = parse_addr(p.get("address")).ok_or("address_bad")?; let (t0, t1) = (o0.ok_or("token0_bad")?, o1.ok_or("token1_bad")?);
                if t0 == t1 { return Err("identical_tokens".into()); } if t0 > t1 { return Err("tokens_not_sorted".into()); }
                if kind == Kind::V3 {
                    let fee = p.get("fee_pips").and_then(Value::as_u64).ok_or("v3_fee_pips_missing")?; let ts = p.get("tick_spacing").and_then(Value::as_i64).ok_or("v3_tick_spacing_missing")?;
                    if fee == 0 || fee >= 1_000_000 { return Err("v3_fee_pips_out_of_range".into()); } if ts <= 0 || ts > 16384 { return Err("v3_tick_spacing_out_of_range".into()); }
                    UPool { kind, id: PoolId::Address(addr), addr, token0: t0, token1: t1, fee_pips: fee as u32, fee_bps: None, tick_spacing: ts as i32, factory: None, v4: None, evidence, eligible: p.get("production_eligible") == Some(&Value::Bool(true)), code_hash: None, layout: None, layout_id: None, tax_block: None }
                } else {
                    let bps = p.get("fee_bps").and_then(Value::as_u64).ok_or("v2_fee_bps_evidence_missing")?; if bps == 0 || bps >= 10_000 { return Err("v2_fee_bps_out_of_range".into()); }
                    let f = parse_addr(p.get("factory")).ok_or("v2_factory_missing")?;
                    if let Some(prev) = self.v2_factory_fee_bps.get(&f) { if *prev as u64 != bps { return Err("v2_factory_fee_conflict".into()); } }
                    UPool { kind, id: PoolId::Address(addr), addr, token0: t0, token1: t1, fee_pips: bps as u32 * 100, fee_bps: Some(bps as u32), tick_spacing: 0, factory: Some(f), v4: None, evidence, eligible: p.get("production_eligible") == Some(&Value::Bool(true)), code_hash: None, layout: None, layout_id: None, tax_block: None }
                }
            }
            Kind::V4 => {
                let pm = self.pool_manager.ok_or("v4_pool_manager_missing")?;
                let pid = parse_h32(p.get("pool_id")).ok_or("v4_pool_id_bad")?; let k = p.get("pool_key").ok_or("v4_pool_key_missing")?;
                let key = V4Key { pool_id: pid, c0: parse_addr(k.get("currency0")).ok_or("v4_currency0_bad")?, c1: parse_addr(k.get("currency1")).ok_or("v4_currency1_bad")?,
                    fee: k.get("fee").and_then(Value::as_u64).ok_or("v4_fee_missing")? as u32, tick_spacing: k.get("tick_spacing").and_then(Value::as_i64).ok_or("v4_tick_spacing_missing")? as i32, hooks: parse_addr(k.get("hooks")).ok_or("v4_hooks_bad")? };
                if key.hooks != [0u8; 20] { return Err("v4_hooks_nonzero".into()); }
                if key.fee & V4_DYNAMIC_FEE_FLAG != 0 { return Err("v4_dynamic_fee".into()); } if key.fee >= 1_000_000 { return Err("v4_fee_out_of_range".into()); }
                if key.tick_spacing <= 0 || key.tick_spacing > 32767 { return Err("v4_tick_spacing_out_of_range".into()); }
                if key.c0 == [0u8; 20] { return Err("v4_native_eth_currency_unsupported_by_executor_chain_check".into()); }
                if key.c0 >= key.c1 { return Err("v4_currencies_not_sorted".into()); }
                if v4_pool_id(&key) != pid { return Err("v4_pool_id_mismatch".into()); }
                let (t0, t1) = (normalize_token_addr(key.c0), normalize_token_addr(key.c1));
                if let Some(a) = o0 { if normalize_token_addr(a) != t0 { return Err("v4_token0_differs_from_currency0".into()); } } if let Some(a) = o1 { if normalize_token_addr(a) != t1 { return Err("v4_token1_differs_from_currency1".into()); } }
                if t0 == t1 { return Err("identical_tokens".into()); }
                UPool { kind, id: PoolId::V4(pid), addr: pm, token0: t0, token1: t1, fee_pips: key.fee, fee_bps: None, tick_spacing: key.tick_spacing, factory: None, v4: Some(key), evidence, eligible: p.get("production_eligible") == Some(&Value::Bool(true)), code_hash: None, layout: None, layout_id: None, tax_block: None }
            }
        };
        if !seen.insert(up.id) { return Err("duplicate_pool".into()); }
        if let (Kind::V2, Some(f), Some(b)) = (up.kind, up.factory, up.fee_bps) { self.v2_factory_fee_bps.insert(f, b); }
        if tax_assumed { self.tax_assumed += 1; }
        let mut up = up; if up.kind == Kind::V3 { up.layout = Some(LayoutSpec::std()); up.layout_id = Some("std_uniswap_v3(g2-universe-v1 default: synthetic/test universes only)".into()); }
        Ok(up)
    }
    pub fn n_by_kind(&self) -> (usize, usize, usize) { let c = |k: Kind| self.pools.iter().filter(|p| p.kind == k).count(); (c(Kind::V2), c(Kind::V3), c(Kind::V4)) }
    pub fn weth_pools(&self) -> usize { let w = rh_core::types::WETH_ADDR; self.pools.iter().filter(|p| p.token0 == w || p.token1 == w).count() }
    /// accounts whose storage writes mean "a universe pool may have changed" (V2/V3 pool contracts + the PoolManager)
    pub fn watched_addrs(&self) -> Vec<Addr> { let mut s: Vec<Addr> = self.pools.iter().map(|p| p.addr).collect::<HashSet<_>>().into_iter().collect(); s.sort(); s }
    /// pool indices affected by a storage write to `addr` (a PoolManager write cannot be attributed to one V4 pool from the account diff alone => all V4 pools)
    pub fn pools_for_written(&self, addr: &Addr) -> Vec<usize> { self.pools.iter().enumerate().filter(|(_, p)| p.addr == *addr).map(|(i, _)| i).collect() }
    pub fn index_of(&self) -> HashMap<PoolId, usize> { self.pools.iter().enumerate().map(|(i, p)| (p.id, i)).collect() }
    /// Fee table: the file table with every universe V2 factory pinned to its evidence fee (verified=true: the universe entry carries `evidence_sha256`).
    pub fn fee_table(&self, base: V2FeeTable) -> V2FeeTable {
        let mut t = base; for (f, bps) in &self.v2_factory_fee_bps { t.factories.insert(*f, V2FeeTableEntry { fee_numerator: *bps, fee_denominator: 10_000, source: format!("universe:{}", &self.sha256[..16]), verified: true }); } t
    }
    /// PoolGraph over the whole universe (WETH-closed 2..4 leg cycles are enumerated by rh_discovery). Registration failures are returned, never ignored.
    pub fn build_graph(&self, epoch: u64) -> Result<PoolGraph, String> {
        let mut g = PoolGraph::new();
        for p in &self.pools {
            let meta = self.meta(p);
            g.register_pool_with_tax_clearance(meta, true).map_err(|e| format!("graph_register:{}:{}", p.id.to_hex(), e))?;
            if let Some(r) = g.is_pool_unsupported(&p.id) { return Err(format!("graph_unsupported:{}:{}", p.id.to_hex(), r)); }
        }
        g.bind_epoch(epoch, 0); Ok(g)
    }
    pub fn meta(&self, p: &UPool) -> PoolQuoteMeta {
        match p.kind {
            Kind::V3 => { let mut m = PoolQuoteMeta::new(p.id, p.token0, p.token1, Some(p.fee_pips), true, false); m.tick_spacing = Some(p.tick_spacing); m }
            Kind::V4 => { let mut m = PoolQuoteMeta::new(p.id, p.token0, p.token1, Some(p.fee_pips), false, true); m.tick_spacing = Some(p.tick_spacing); m.hooks = Some([0u8; 20]); m }
            Kind::V2 => { let mut m = PoolQuoteMeta::new(p.id, p.token0, p.token1, p.fee_bps, false, false); m.factory = p.factory; m }
        }
    }
    pub fn start_record(&self, path: &str) -> Value {
        let (v2, v3, v4) = self.n_by_kind();
        json!({"path": path, "sha256": self.sha256, "schema": self.schema, "anchor_block": self.anchor_block, "evidence_file": self.evidence_file, "excluded_in_file": self.excluded_in_file, "layouts": self.layout_info, "token_tax": self.token_tax_info, "eligible_true": self.pools.iter().filter(|p| p.eligible).count(), "eligible_false": self.pools.iter().filter(|p| !p.eligible).count(), "v2_zero_fee_pools": self.v2_zero_fee_pools, "declared": self.declared, "loaded": self.pools.len(), "loaded_v2": v2, "loaded_v3": v3, "loaded_v4": v4, "skipped_by_reason": self.skipped, "weth_pools": self.weth_pools(), "tax_free_assumed_for": self.tax_assumed, "pool_manager": self.pool_manager.map(|a| format!("0x{}", hex::encode(a))), "skipped_detail_first_256": self.skipped_detail})
    }
}

// ------------------------------------------------------------------------------------------------ state reading
#[derive(Clone, Copy, Debug)]
pub struct ReadCfg { /// +-N bitmap words around the current tick's word
    pub word_radius: i64, pub max_ticks_per_pool: usize, pub max_rounds: u32 }
impl Default for ReadCfg { fn default() -> Self { Self { word_radius: 2, max_ticks_per_pool: 1024, max_rounds: 6 } } }
pub trait StateSource {
    /// values for (account, storage slot) pairs, same order; one call == one network round
    fn read(&mut self, keys: &[(Addr, U256)]) -> Result<Vec<U256>, String>;
}
/// Cached window shape of a pool: used to read the next block's words + ticks speculatively in the SAME round as slot0/liquidity.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct WinCache { pub word_lo: i64, pub word_hi: i64, pub ticks: BTreeMap<i32, i128> }
#[derive(Clone, Debug)]
pub struct PoolRead { pub idx: usize, pub sqrt: Option<U256>, pub tick: Option<i32>, pub liquidity: Option<U256>, pub reserve0: Option<U256>, pub reserve1: Option<U256>, pub protocol_fee: Option<u32>, pub lp_fee: Option<u32>, pub win: Option<WinCache> }
#[derive(Clone, Debug, Default)]
pub struct RefreshStats { pub rounds: u32, pub items: u64, pub per_round_items: Vec<u64>, pub failed: Vec<(usize, String)>, pub pools: usize, pub ticks_total: u64 }
impl RefreshStats { pub fn to_json(&self) -> Value { let mut r: BTreeMap<&str, u64> = BTreeMap::new(); for (_, w) in &self.failed { *r.entry(w.split(':').next().unwrap_or("")).or_insert(0) += 1; } json!({"pools": self.pools, "rounds": self.rounds, "items": self.items, "per_round_items": self.per_round_items, "failed": self.failed.len(), "failed_by_reason": r, "ticks_total": self.ticks_total}) } }

pub fn packed_reserves(x: U256) -> (U256, U256) { let b = x.to_be_bytes::<32>(); (U256::from_be_slice(&b[18..32]), U256::from_be_slice(&b[4..18])) }
fn signed_tick_of(slot0: U256) -> i32 { let raw = ((slot0 >> 160usize) & U256::from(0x00ff_ffffu32)).to::<u32>(); if raw & 0x0080_0000 != 0 { (raw | 0xff00_0000) as i32 } else { raw as i32 } }
fn bits24(slot0: U256, shift: usize) -> u32 { ((slot0 >> shift) & U256::from(0x00ff_ffffu32)).to::<u32>() }
fn tick_net(v: U256) -> (u128, i128) { let lo = v.as_limbs(); let gross = lo[0] as u128 | ((lo[1] as u128) << 64); let net = (lo[2] as u128 | ((lo[3] as u128) << 64)) as i128; (gross, net) }
fn word_pos(tick: i32, ts: i32) -> i64 { (tick as i64).div_euclid(ts as i64) >> 8 }

struct Layout { /// storage account
    acct: Addr, slot0: U256, liq: U256, liq_shift: u32, ticks_map: U256, bitmap_map: U256 }
fn layout(p: &UPool) -> Option<Layout> {
    match p.kind {
        Kind::V3 => p.layout.map(|s| Layout { acct: p.addr, slot0: s.slot0, liq: s.liq, liq_shift: s.liq_shift, ticks_map: s.ticks_map, bitmap_map: s.bitmap_map }),
        Kind::V4 => { let b = v4_base(&p.v4.as_ref()?.pool_id); Some(Layout { acct: p.addr, slot0: b, liq: b + U256::from(3u64), liq_shift: 0, ticks_map: b + U256::from(4u64), bitmap_map: b + U256::from(5u64) }) }
        Kind::V2 => None,
    }
}

/// Read the state of `idxs` (V2 reserves; V3/V4 slot0 + liquidity + bitmap words +-radius + every initialized tick in them). `cache` (indexed by universe pool index) is updated for pools that read fully and is used to
/// speculate the word/tick keys of the next read into the first round. A pool that cannot be read completely is reported in `failed` and gets NO state (never a partial one).
pub fn refresh(uni: &Universe, src: &mut dyn StateSource, idxs: &[usize], cache: &mut Vec<Option<WinCache>>, cfg: &ReadCfg) -> (Vec<PoolRead>, RefreshStats) {
    let mut st = RefreshStats { pools: idxs.len(), ..Default::default() };
    if cache.len() < uni.pools.len() { cache.resize(uni.pools.len(), None); }
    let mut vals: HashMap<(Addr, U256), U256> = HashMap::new();
    let mut want: Vec<(Addr, U256)> = Vec::new(); let mut wanted: HashSet<(Addr, U256)> = HashSet::new();
    let mut add = |want: &mut Vec<(Addr, U256)>, wanted: &mut HashSet<(Addr, U256)>, vals: &HashMap<(Addr, U256), U256>, k: (Addr, U256)| { if !vals.contains_key(&k) && wanted.insert(k) { want.push(k); } };
    // round-1 keys: base slots + speculation from the cache
    for &i in idxs { let p = &uni.pools[i];
        match p.kind {
            Kind::V2 => add(&mut want, &mut wanted, &vals, (p.addr, U256::from(8u64))),
            _ => { let Some(l) = layout(p) else { continue }; add(&mut want, &mut wanted, &vals, (l.acct, l.slot0)); add(&mut want, &mut wanted, &vals, (l.acct, l.liq));
                if let Some(c) = &cache[i] { for w in c.word_lo..=c.word_hi { add(&mut want, &mut wanted, &vals, (l.acct, mapping_slot(word_i64(w), l.bitmap_map))); } for t in c.ticks.keys() { add(&mut want, &mut wanted, &vals, (l.acct, mapping_slot(word_i64(*t as i64), l.ticks_map))); } } }
        } }
    let mut reads: BTreeMap<usize, Result<PoolRead, String>> = BTreeMap::new();
    let mut failed_set: HashSet<usize> = HashSet::new();
    loop {
        if !want.is_empty() {
            if st.rounds >= cfg.max_rounds { for &i in idxs { if !reads.contains_key(&i) && failed_set.insert(i) { st.failed.push((i, "max_rounds_exceeded".into())); } } break; }
            match src.read(&want) {
                Ok(v) if v.len() == want.len() => { for (k, x) in want.iter().zip(v) { vals.insert(*k, x); } st.rounds += 1; st.items += want.len() as u64; st.per_round_items.push(want.len() as u64); }
                Ok(v) => { for &i in idxs { if failed_set.insert(i) { st.failed.push((i, format!("source_short_read:{}!={}", v.len(), want.len()))); } } break; }
                Err(e) => { for &i in idxs { if failed_set.insert(i) { st.failed.push((i, format!("source_error:{}", e))); } } break; }
            }
            want.clear(); wanted.clear();
        }
        // evaluate; collect what is still missing
        let mut need_more = false;
        for &i in idxs {
            if reads.contains_key(&i) || failed_set.contains(&i) { continue; }
            let p = &uni.pools[i];
            if p.kind == Kind::V2 {
                match vals.get(&(p.addr, U256::from(8u64))) { Some(x) => { let (r0, r1) = packed_reserves(*x); reads.insert(i, Ok(PoolRead { idx: i, sqrt: None, tick: None, liquidity: None, reserve0: Some(r0), reserve1: Some(r1), protocol_fee: None, lp_fee: None, win: None })); } None => { need_more = true; } }
                continue;
            }
            let Some(l) = layout(p) else { reads.insert(i, Err("layout_missing_fail_closed".into())); continue; };
            let (Some(s0), Some(liq_raw)) = (vals.get(&(l.acct, l.slot0)).copied(), vals.get(&(l.acct, l.liq)).copied()) else { need_more = true; continue };
            let liq = (liq_raw >> (l.liq_shift as usize)) & ((U256::from(1u64) << 128usize) - U256::from(1u64));
            if (s0 & ((U256::from(1u64) << 160usize) - U256::from(1u64))).is_zero() { reads.insert(i, Err("pool_uninitialized_slot0_zero".into())); continue; }
            let tick = signed_tick_of(s0);
            // runtime plausibility guard (defence in depth against a wrong layout): the tick packed next to sqrtPrice must be (within 1) the tick of that sqrtPrice; garbage read through a wrong slot essentially never satisfies this
            match rh_fastpath::tickmath::get_tick_at_sqrt_ratio(s0 & ((U256::from(1u64) << 160usize) - U256::from(1u64))) { Ok(tc) if (tc as i64 - tick as i64).abs() <= 1 => {}, Ok(tc) => { reads.insert(i, Err(format!("slot0_tick_inconsistent_with_sqrt:{}!={}", tick, tc))); continue; }, Err(_) => { reads.insert(i, Err("slot0_sqrt_out_of_range".into())); continue; } }
            let ts = p.tick_spacing; let w = word_pos(tick, ts);
            let (lo, hi) = (w - cfg.word_radius, w + cfg.word_radius);
            let mut missing = false; let mut bits: Vec<i32> = Vec::new();
            for wp in lo..=hi { let k = (l.acct, mapping_slot(word_i64(wp), l.bitmap_map));
                match vals.get(&k) { None => { add(&mut want, &mut wanted, &vals, k); missing = true; }
                    Some(word) => { if !word.is_zero() { for b in 0..256usize { if word.bit(b) { bits.push(((wp * 256 + b as i64) * ts as i64) as i32); } } } } } }
            if missing { need_more = true; continue; }
            if bits.len() > cfg.max_ticks_per_pool { reads.insert(i, Err(format!("too_many_ticks:{}>{}", bits.len(), cfg.max_ticks_per_pool))); continue; }
            let mut ticks: BTreeMap<i32, i128> = BTreeMap::new(); let mut tmiss = false; let mut bad: Option<String> = None;
            for t in &bits { let k = (l.acct, mapping_slot(word_i64(*t as i64), l.ticks_map));
                match vals.get(&k) { None => { add(&mut want, &mut wanted, &vals, k); tmiss = true; } Some(v) => { let (gross, net) = tick_net(*v); if gross == 0 { bad = Some(format!("tick_bit_without_liquidity_gross:{}", t)); } ticks.insert(*t, net); } } }
            if let Some(b) = bad { reads.insert(i, Err(b)); continue; }
            if tmiss { need_more = true; continue; }
            let (lp_fee, protocol_fee) = if p.kind == Kind::V4 { (Some(bits24(s0, 208)), Some(bits24(s0, 184))) } else { (None, None) };
            reads.insert(i, Ok(PoolRead { idx: i, sqrt: Some(s0 & ((U256::from(1u64) << 160usize) - U256::from(1u64))), tick: Some(tick), liquidity: Some(liq), reserve0: None, reserve1: None, protocol_fee, lp_fee, win: Some(WinCache { word_lo: lo, word_hi: hi, ticks }) }));
        }
        if !need_more || want.is_empty() { break; }
    }
    let mut out = Vec::new();
    for &i in idxs { match reads.remove(&i) { Some(Ok(r)) => { if let Some(w) = &r.win { st.ticks_total += w.ticks.len() as u64; cache[i] = r.win.clone(); } out.push(r); } Some(Err(e)) => { cache[i] = None; if failed_set.insert(i) { st.failed.push((i, e)); } } None => { cache[i] = None; if failed_set.insert(i) { st.failed.push((i, "unresolved".into())); } } } }
    for (i, _) in &st.failed { cache[*i] = None; }
    (out, st)
}

pub fn mk_state(p: &UPool, block: u64, r: &PoolRead) -> PoolState {
    let venue = match p.kind { Kind::V2 => Venue::V2, Kind::V3 => Venue::V3, Kind::V4 => Venue::V4 };
    PoolState { pool: p.id, venue, pair: (p.token0, p.token1), price: 0.0, block_number: block, tx_hash: None, log_index: None, updated_local_monotonic_ns: 0, updated_wall_utc: 0.0, reserve0: r.reserve0, reserve1: r.reserve1, sqrt_price_x96: r.sqrt, liquidity: r.liquidity, tick: r.tick, logs_in_block: 0,
        block_to_local_latency_ms: None, update_count: 0, tx_index: None, v4_swap_fee_zfo: None, v4_swap_fee_ofz: None, reserve_source_tx: None, reserve_source_log_index: None, reserve_source_block: None }
}
pub fn build_window(p: &UPool, r: &PoolRead, block: u64) -> Option<LocalTickWindow> {
    let (c, ts) = (r.win.as_ref()?, p.tick_spacing);
    let (mn, mx) = clamp_tick_window(((c.word_lo * 256) * ts as i64).clamp(i32::MIN as i64, i32::MAX as i64) as i32, ((c.word_hi * 256 + 255) * ts as i64).clamp(i32::MIN as i64, i32::MAX as i64) as i32, ts);
    let mut w = LocalTickWindow::default(); w.initialized = true; w.init_reason = format!("universe multi-tick window words {}..{} ({} initialized ticks)", c.word_lo, c.word_hi, c.ticks.len());
    w.ticks = c.ticks.clone().into_iter().collect(); w.min_observed_tick = mn; w.max_observed_tick = mx; w.tick_spacing = ts; w.fee_pips = p.fee_pips;
    w.sqrt_price_x96 = r.sqrt; w.tick = r.tick; w.liquidity = r.liquidity; w.pinned_block = Some(block);
    if p.kind == Kind::V4 { w.v4_lp_fee = r.lp_fee; w.v4_protocol_fee = r.protocol_fee; }
    Some(w)
}

/// Quote inputs of the whole universe at one block. Only pools that read completely have an entry; everything else is absent (=> quotes through it fail as MISSING state, counted by the search).
/// a pool that failed to read is retried only after this many blocks (an always-unreadable pool must not turn every head into a multi-round cold read)
pub const RETRY_BLOCKS: u64 = 64;
#[derive(Default)]
pub struct UniState { pub states: HashMap<PoolId, PoolState>, pub windows: HashMap<String, LocalTickWindow>, pub cache: Vec<Option<WinCache>>, pub unknown: HashMap<usize, String>, pub retry_at: HashMap<usize, u64> }
impl UniState {
    pub fn new(n: usize) -> Self { Self { cache: vec![None; n], ..Default::default() } }
    pub fn apply(&mut self, uni: &Universe, reads: &[PoolRead], stats: &RefreshStats, block: u64) {
        for r in reads { let p = &uni.pools[r.idx]; self.states.insert(p.id, mk_state(p, block, r)); self.unknown.remove(&r.idx); self.retry_at.remove(&r.idx);
            if let Some(w) = build_window(p, r, block) { self.windows.insert(p.id.to_hex().to_lowercase(), w); } }
        for (i, why) in &stats.failed { let p = &uni.pools[*i]; self.states.remove(&p.id); self.windows.remove(&p.id.to_hex().to_lowercase()); self.unknown.insert(*i, why.clone()); self.retry_at.insert(*i, block.saturating_add(RETRY_BLOCKS)); }
    }
    /// forget everything (reorg / gap / dropped frame / resync): the next read is a full cold read
    /// forget every STATE (reorg / gap / dropped frame / resync / skipped head). The window-shape cache is kept: it only decides which keys the next read speculates; correctness comes from reading words and ticks fresh.
    pub fn invalidate_all(&mut self) { self.states.clear(); self.windows.clear(); self.unknown.clear(); }
    /// may pool `idx` be (re)read at `block`? (true unless it failed recently)
    pub fn retry_ok(&self, idx: usize, block: u64) -> bool { self.retry_at.get(&idx).map_or(true, |t| block >= *t) }
    pub fn known(&self, idx: usize, uni: &Universe) -> bool { self.states.contains_key(&uni.pools[idx].id) }
}

/// Why did a search that found cycles produce NO candidate? Re-quote the first cycles (<=16) through the touched pools at two WETH sizes and histogram the failure reasons
/// (STATE_RANGE_INCOMPLETE = a swap needs ticks outside the read window; MISSING_POOL_STATE / NO_LOCAL_TICK_WINDOW = a pool had no readable state; ...). Cheap, only run on the no-candidate path.
pub fn diagnose_quotes(graph: &PoolGraph, touched: &[PoolId], states: &HashMap<PoolId, PoolState>, windows: &HashMap<String, LocalTickWindow>, ft: Option<&V2FeeTable>, word_boundary_steps: bool) -> BTreeMap<String, u64> {
    let mut h: BTreeMap<String, u64> = BTreeMap::new();
    let no_state = touched.iter().filter(|p| !states.contains_key(p)).count(); if no_state > 0 { h.insert("touched_pool_without_state".into(), no_state as u64); }
    let mut lim = rh_discovery::SearchLimits::default(); lim.max_cycles_enumerated = 16; lim.max_touched_pools = touched.len().max(64);
    let (cycles, _) = rh_discovery::search::search_bounded_cycles_until(graph, touched, &lim, std::time::Instant::now() + std::time::Duration::from_millis(3));
    if cycles.is_empty() { h.insert("no_cycle_through_touched_pools".into(), 1); return h; }
    for c in &cycles { for amt in [U256::from(1_000_000_000_000_000u64), U256::from(100_000_000_000_000_000u64)] {
        let k = match rh_discovery::quote_multi_leg_with_mode(c, amt, graph, states, windows, ft, word_boundary_steps) { Ok(out) => if out > amt { "quoted_profitable".to_string() } else { "quoted_not_profitable".to_string() }, Err(e) => e.trim_start_matches("Leg failed: ").split(':').next().unwrap_or("").trim().to_string() };
        *h.entry(k).or_insert(0) += 1; } }
    h
}
/// short machine token of the dominant failure for the reason string
pub fn dominant(h: &BTreeMap<String, u64>) -> String {
    let skip = |k: &str| k == "quoted_profitable" || k == "quoted_not_profitable";
    h.iter().filter(|(k, _)| !skip(k)).max_by_key(|(_, n)| **n).map(|(k, _)| k.to_ascii_lowercase().replace(' ', "_")).unwrap_or_else(|| "all_quotes_ok_but_none_profitable".to_string())
}

/// Universe pools that logged in a block (receipts): V2/V3 by emitting address; V4 by (PoolManager, topics[1] == poolId).
pub fn dirty_from_receipts(uni: &Universe, receipts: &Value) -> Result<Vec<usize>, String> {
    let arr = receipts.as_array().ok_or("receipts_not_array")?;
    let mut by_addr: HashMap<Addr, Vec<usize>> = HashMap::new(); let mut by_pid: HashMap<[u8; 32], usize> = HashMap::new();
    for (i, p) in uni.pools.iter().enumerate() { match p.kind { Kind::V4 => { by_pid.insert(p.v4.as_ref().unwrap().pool_id, i); } _ => by_addr.entry(p.addr).or_default().push(i) } }
    let mut hit: HashSet<usize> = HashSet::new();
    for r in arr { let logs = r.get("logs").and_then(Value::as_array).ok_or("receipt_without_logs_array")?;
        for l in logs { let a = parse_addr(l.get("address")).ok_or("log_bad_address")?;
            if let Some(v) = by_addr.get(&a) { for i in v { hit.insert(*i); } }
            if Some(a) == uni.pool_manager { if let Some(t1) = l.get("topics").and_then(Value::as_array).and_then(|t| t.get(1)) { if let Some(pid) = parse_h32(Some(t1)) { if let Some(i) = by_pid.get(&pid) { hit.insert(*i); } } } } } }
    let mut v: Vec<usize> = hit.into_iter().collect(); v.sort(); Ok(v)
}

/// Deterministic synthetic chain/universe builder (tests, the scale benchmark and the `g2-gen-universe` tool). Storage layouts are the ones documented above; NOT real chain data.
pub mod testkit {
    use super::*;
    /// in-memory chain storage + round counter
    #[derive(Default)]
    pub struct MockChain { pub st: HashMap<(Addr, U256), U256>, pub rounds: u32, pub items: u64, pub fail: bool }
    impl StateSource for MockChain {
        fn read(&mut self, keys: &[(Addr, U256)]) -> Result<Vec<U256>, String> { if self.fail { return Err("boom".into()); } self.rounds += 1; self.items += keys.len() as u64; Ok(keys.iter().map(|k| self.st.get(k).copied().unwrap_or(U256::ZERO)).collect()) }
    }
    pub fn sqrt_at(t: i32) -> U256 { rh_fastpath::tickmath::get_sqrt_ratio_at_tick(t).unwrap() }
    pub fn pack_slot0(sqrt: U256, tick: i32, lp_fee: u32, proto: u32) -> U256 { let t = (tick as i64 & 0xff_ffff) as u64; sqrt | (U256::from(t) << 160usize) | (U256::from(proto) << 184usize) | (U256::from(lp_fee) << 208usize) }
    fn set_bit(c: &mut MockChain, acct: Addr, bitmap_map: U256, tick: i32, ts: i32) { let comp = (tick / ts) as i64 - if tick < 0 && tick % ts != 0 { 1 } else { 0 }; let w = comp >> 8; let b = (comp - w * 256) as usize; let k = (acct, mapping_slot(word_i64(w), bitmap_map)); let cur = c.st.get(&k).copied().unwrap_or(U256::ZERO); c.st.insert(k, cur | (U256::from(1u64) << b)); }
    pub fn set_tick(c: &mut MockChain, acct: Addr, ticks_map: U256, bitmap_map: U256, tick: i32, ts: i32, gross: u128, net: i128) {
        let v = U256::from(gross) | (U256::from(net as u128) << 128usize); c.st.insert((acct, mapping_slot(word_i64(tick as i64), ticks_map)), v); set_bit(c, acct, bitmap_map, tick, ts);
    }
    pub fn set_v3(c: &mut MockChain, a: Addr, tick: i32, liq: u128, ticks: &[(i32, i128)], ts: i32) { set_v3_with(c, a, tick, liq, ticks, ts, &LayoutSpec::std()) }
    /// synthetic V3 book written in the given implementation layout (the loopback chain-state of the real registry follows each pool's layout)
    pub fn set_v3_with(c: &mut MockChain, a: Addr, tick: i32, liq: u128, ticks: &[(i32, i128)], ts: i32, l: &LayoutSpec) {
        c.st.insert((a, l.slot0), pack_slot0(sqrt_at(tick), tick, 0, 0)); c.st.insert((a, l.liq), U256::from(liq) << (l.liq_shift as usize));
        for (t, n) in ticks { set_tick(c, a, l.ticks_map, l.bitmap_map, *t, ts, n.unsigned_abs().max(1), *n); }
    }
    pub fn set_v2(c: &mut MockChain, a: Addr, r0: u128, r1: u128) { c.st.insert((a, U256::from(8u64)), (U256::from(r1) << 112usize) | U256::from(r0)); }
    pub fn set_v4(c: &mut MockChain, pm: Addr, k: &V4Key, tick: i32, liq: u128, lp_fee: u32, ticks: &[(i32, i128)]) {
        let b = v4_base(&k.pool_id); c.st.insert((pm, b), pack_slot0(sqrt_at(tick), tick, lp_fee, 0)); c.st.insert((pm, b + U256::from(3u64)), U256::from(liq));
        for (t, n) in ticks { set_tick(c, pm, b + U256::from(4u64), b + U256::from(5u64), *t, k.tick_spacing, n.unsigned_abs().max(1), *n); }
    }
    pub fn a(n: u8) -> Addr { [n; 20] }
    pub fn evid() -> String { "ab".repeat(32) }
    pub fn weth() -> Addr { rh_core::types::WETH_ADDR }

    pub struct Synth { pub universe: Value, pub storage: Vec<(Addr, U256, U256)>, pub counts: (usize, usize, usize), pub mispriced: usize }
    fn hx(a: &Addr) -> String { format!("0x{}", hex::encode(a)) }
    struct Rng(u64);
    impl Rng { fn next(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0 } fn f(&mut self) -> f64 { (self.next() >> 11) as f64 / (1u64 << 53) as f64 } }
    fn tick_of(p: f64) -> i32 { (p.ln() / 1.0001f64.ln()).round() as i32 }
    pub const FIXTURE_V3: &str = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca";
    pub const FIXTURE_V2: &str = "0x8803c117ccae7b5146297876c2a25df135141c4d";
    pub const FIXTURE_FACTORY: &str = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
    pub const FIXTURE_T1: &str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168";
    pub fn pm_addr() -> Addr { [0x44; 20] }
    fn h64(a: &Addr, salt: u64) -> u64 { let mut x = salt ^ 0x9e3779b97f4a7c15; for b in a { x = (x ^ *b as u64).wrapping_mul(0x100000001b3); } x ^= x >> 29; x }
    /// Plausible book state for the pools of ANY universe (real topology, synthetic prices): every token gets a deterministic rate (WETH = 1), pools are priced at the implied ratio, ~20% are mispriced by 0.3..0.9%.
    /// V2 reserves 1e21-scale, V3/V4 books = four initialized ticks around the price. Used for the offline scale test and the loopback chain-state of the REAL registry. NOT chain data.
    pub fn synth_chain_for(u: &Universe, skip: &[Addr]) -> MockChain {
        let mut c = MockChain::default(); let w = weth();
        let rate = |t: &Addr| -> f64 { if *t == w { 1.0 } else { 10f64.powf(-3.0 + 3.0 * ((h64(t, 1) >> 11) as f64 / (1u64 << 53) as f64)) } };
        for p in &u.pools { if skip.contains(&p.addr) && p.kind != Kind::V4 { continue; }
            let eps = if (h64(&p.addr, 2) % 100) < 20 { (0.003 + 0.006 * ((h64(&p.addr, 3) >> 11) as f64 / (1u64 << 53) as f64)) * if h64(&p.addr, 4) % 2 == 0 { 1.0 } else { -1.0 } } else { 0.0 };
            let pr = rate(&p.token0) / rate(&p.token1) * (1.0 + eps); let big = 1e20 * (0.5 + 3.0 * ((h64(&p.addr, 5) >> 11) as f64 / (1u64 << 53) as f64));
            match p.kind {
                Kind::V2 => set_v2(&mut c, p.addr, big as u128, (big * pr) as u128),
                Kind::V3 => { let ts = p.tick_spacing; let tick = tick_of(pr); let al = tick.div_euclid(ts) * ts; set_v3_with(&mut c, p.addr, tick, (big * 0.75) as u128, &[(al - 40 * ts, (big / 2.0) as i128), (al - 10 * ts, (big / 4.0) as i128), (al + 10 * ts, -((big / 4.0) as i128)), (al + 40 * ts, -((big / 2.0) as i128))], ts, &p.layout.unwrap_or_else(LayoutSpec::std)); }
                Kind::V4 => { let k = p.v4.as_ref().unwrap(); let ts = k.tick_spacing; let tick = tick_of(pr); let al = tick.div_euclid(ts) * ts; set_v4(&mut c, p.addr, k, tick, (big * 0.75) as u128, k.fee, &[(al - 40 * ts, (big / 2.0) as i128), (al - 10 * ts, (big / 4.0) as i128), (al + 10 * ts, -((big / 4.0) as i128)), (al + 40 * ts, -((big / 2.0) as i128))]); }
            } }
        c
    }
    /// `n_pools` pools over WETH + K tokens: V3 (fee 500/ts 10, fee 3000/ts 60), V2 (factory 0x8bce.., 30 bps) and V4 (fee 500/ts 10, hooks 0) pools against WETH, plus cross pools between consecutive tokens
    /// (3-4 leg cycles). ~20% of the pools are mispriced by 0.3..0.9% so cycles with a positive gross exist. With `fixture_pools` the two pools of the recorded fixtures are listed too (their state is served by the fixture mock, not by `storage`).
    pub fn synth_universe(n_pools: usize, seed: u64, fixture_pools: bool) -> Synth {
        let mut rng = Rng(seed | 1); let mut c = MockChain::default(); let k = (n_pools / 4).clamp(6, 160); let w = weth();
        let toks: Vec<Addr> = (0..k).map(|i| { let mut a = [0u8; 20]; a[0] = 0x10; a[18] = (i >> 8) as u8; a[19] = i as u8 + 1; a }).collect();
        let rate: Vec<f64> = (0..k).map(|_| 10f64.powf(-3.0 + 3.0 * rng.f())).collect();      // WETH per token
        // pool descriptors in two lists, merged 2:1 so even small universes contain multi-hop cycles
        #[derive(Clone)] enum D { V3W(usize, u32, i32), V2W(usize), V4W(usize), V3X(usize), V2X(usize) }
        let mut wl: Vec<D> = Vec::new(); let mut xl: Vec<D> = Vec::new();
        for t in 0..k { wl.push(D::V3W(t, 500, 10)); wl.push(D::V2W(t)); if t % 3 == 0 { wl.push(D::V3W(t, 3000, 60)); } if t % 7 == 0 { wl.push(D::V4W(t)); } if t + 1 < k { xl.push(D::V3X(t)); xl.push(D::V2X(t)); } }
        let mut order: Vec<D> = Vec::new(); let (mut i, mut j) = (0, 0); while order.len() < n_pools && (i < wl.len() || j < xl.len()) { for _ in 0..2 { if i < wl.len() && order.len() < n_pools { order.push(wl[i].clone()); i += 1; } } if j < xl.len() && order.len() < n_pools { order.push(xl[j].clone()); j += 1; } }
        let mut pools: Vec<Value> = Vec::new(); let (mut n2, mut n3, mut n4) = (0usize, 0usize, 0usize); let mut mis = 0usize;
        let factory = { let b = hex::decode(&FIXTURE_FACTORY[2..]).unwrap(); let mut a = [0u8; 20]; a.copy_from_slice(&b); a };
        for (idx, d) in order.iter().enumerate() {
            let eps = if rng.f() < 0.2 { mis += 1; (0.003 + 0.006 * rng.f()) * if rng.f() < 0.5 { 1.0 } else { -1.0 } } else { 0.0 };
            let big = 1e20 * (0.5 + 3.0 * rng.f());
            let ev = evid();
            match d {
                D::V3W(t, fee, ts) => { let (t, fee, ts) = (*t, *fee, *ts); let addr = { let mut a = [0u8; 20]; a[0] = 0x30; a[18] = (idx >> 8) as u8; a[19] = idx as u8; a };
                    let p = 1.0 / rate[t] * (1.0 + eps); let tick = tick_of(p); let al = tick.div_euclid(ts) * ts;
                    set_v3(&mut c, addr, tick, (big * 0.75) as u128, &[(al - 40 * ts, (big / 2.0) as i128), (al - 10 * ts, (big / 4.0) as i128), (al + 10 * ts, -((big / 4.0) as i128)), (al + 40 * ts, -((big / 2.0) as i128))], ts);
                    pools.push(json!({"address": hx(&addr), "kind": "V3", "token0": hx(&w), "token1": hx(&toks[t]), "fee_pips": fee, "tick_spacing": ts, "evidence_sha256": ev, "tax_free": true})); n3 += 1; }
                D::V2W(t) => { let t = *t; let addr = { let mut a = [0u8; 20]; a[0] = 0x20; a[18] = (idx >> 8) as u8; a[19] = idx as u8; a }; let p = 1.0 / rate[t] * (1.0 + eps);
                    set_v2(&mut c, addr, (big) as u128, (big * p) as u128); pools.push(json!({"address": hx(&addr), "kind": "V2", "token0": hx(&w), "token1": hx(&toks[t]), "fee_bps": 30, "factory": hx(&factory), "evidence_sha256": ev, "tax_free": true})); n2 += 1; }
                D::V4W(t) => { let t = *t; let key = { let mut k = V4Key { pool_id: [0; 32], c0: w, c1: toks[t], fee: 500, tick_spacing: 10, hooks: [0; 20] }; k.pool_id = v4_pool_id(&k); k }; let p = 1.0 / rate[t] * (1.0 + eps); let tick = tick_of(p); let al = tick.div_euclid(10) * 10;
                    set_v4(&mut c, pm_addr(), &key, tick, (big * 0.75) as u128, 500, &[(al - 400, (big / 2.0) as i128), (al - 100, (big / 4.0) as i128), (al + 100, -((big / 4.0) as i128)), (al + 400, -((big / 2.0) as i128))]);
                    pools.push(json!({"kind": "V4", "pool_id": format!("0x{}", hex::encode(key.pool_id)), "pool_key": {"currency0": hx(&w), "currency1": hx(&toks[t]), "fee": 500, "tick_spacing": 10, "hooks": hx(&[0u8; 20])}, "evidence_sha256": ev, "tax_free": true})); n4 += 1; }
                D::V3X(t) => { let t = *t; let addr = { let mut a = [0u8; 20]; a[0] = 0x31; a[18] = (idx >> 8) as u8; a[19] = idx as u8; a }; let p = rate[t] / rate[t + 1] * (1.0 + eps); let tick = tick_of(p); let al = tick.div_euclid(10) * 10;
                    set_v3(&mut c, addr, tick, (big * 0.75) as u128, &[(al - 400, (big / 2.0) as i128), (al - 100, (big / 4.0) as i128), (al + 100, -((big / 4.0) as i128)), (al + 400, -((big / 2.0) as i128))], 10);
                    pools.push(json!({"address": hx(&addr), "kind": "V3", "token0": hx(&toks[t]), "token1": hx(&toks[t + 1]), "fee_pips": 500, "tick_spacing": 10, "evidence_sha256": ev, "tax_free": true})); n3 += 1; }
                D::V2X(t) => { let t = *t; let addr = { let mut a = [0u8; 20]; a[0] = 0x21; a[18] = (idx >> 8) as u8; a[19] = idx as u8; a }; let p = rate[t] / rate[t + 1] * (1.0 + eps);
                    set_v2(&mut c, addr, (big) as u128, (big * p) as u128); pools.push(json!({"address": hx(&addr), "kind": "V2", "token0": hx(&toks[t]), "token1": hx(&toks[t + 1]), "fee_bps": 30, "factory": hx(&factory), "evidence_sha256": ev, "tax_free": true})); n2 += 1; }
            }
        }
        if fixture_pools {
            pools.push(json!({"address": FIXTURE_V3, "kind": "V3", "token0": hx(&w), "token1": FIXTURE_T1, "fee_pips": 100, "tick_spacing": 1, "evidence_sha256": evid(), "tax_free": true}));
            pools.push(json!({"address": FIXTURE_V2, "kind": "V2", "token0": hx(&w), "token1": FIXTURE_T1, "fee_bps": 30, "factory": FIXTURE_FACTORY, "evidence_sha256": evid(), "tax_free": true})); n3 += 1; n2 += 1;
        }
        let mut storage: Vec<(Addr, U256, U256)> = c.st.into_iter().map(|((a, k), v)| (a, k, v)).collect(); storage.sort();
        Synth { universe: json!({"schema": SCHEMA, "pool_manager": hx(&pm_addr()), "pools": pools}), storage, counts: (n2, n3, n4), mispriced: mis }
    }
}

#[cfg(test)]
mod tests {
    use super::testkit::*;
    use super::*;
    use serde_json::json;
    use std::time::Instant;
    fn hx(a: &Addr) -> String { format!("0x{}", hex::encode(a)) }
    fn v3j(addr: Addr, t0: Addr, t1: Addr, fee: u32, ts: i32) -> Value { json!({"address": hx(&addr), "kind": "V3", "token0": hx(&t0), "token1": hx(&t1), "fee_pips": fee, "tick_spacing": ts, "evidence_sha256": evid()}) }
    fn v2j(addr: Addr, t0: Addr, t1: Addr, bps: u32, f: Addr) -> Value { json!({"address": hx(&addr), "kind": "V2", "token0": hx(&t0), "token1": hx(&t1), "fee_bps": bps, "factory": hx(&f), "evidence_sha256": evid()}) }
    fn v4j(k: &V4Key) -> Value { json!({"kind": "V4", "pool_id": format!("0x{}", hex::encode(k.pool_id)), "pool_key": {"currency0": hx(&k.c0), "currency1": hx(&k.c1), "fee": k.fee, "tick_spacing": k.tick_spacing, "hooks": hx(&k.hooks)}, "evidence_sha256": evid()}) }
    pub fn v4key(c0: Addr, c1: Addr, fee: u32, ts: i32, hooks: Addr) -> V4Key { let mut k = V4Key { pool_id: [0; 32], c0, c1, fee, tick_spacing: ts, hooks }; k.pool_id = v4_pool_id(&k); k }
    fn doc(pools: Vec<Value>, pm: Option<Addr>) -> Vec<u8> { let mut d = json!({"schema": SCHEMA, "pools": pools}); if let Some(p) = pm { d["pool_manager"] = json!(hx(&p)); } serde_json::to_vec(&d).unwrap() }
    fn tok(n: u8) -> Addr { let mut x = [0u8; 20]; x[0] = 0x10; x[19] = n; x }

    #[test] fn schema_accepts_valid_mixed_universe_and_counts_each_rejection_reason() {
        let w = weth(); let (t1, t2) = (tok(1), tok(2)); let (lo, hi) = if w < t1 { (w, t1) } else { (t1, w) };
        let k_ok = v4key(lo, hi, 500, 10, [0; 20]); let k_hook = v4key(lo, hi, 3000, 60, a(9)); let mut k_badid = v4key(lo, hi, 100, 1, [0; 20]); k_badid.pool_id[0] ^= 1;
        let mut pools = vec![v3j(a(0x31), lo, hi, 500, 10), v2j(a(0x21), lo, hi, 30, a(0xf1)), v4j(&k_ok)];
        let mut bad_ev = v3j(a(0x32), lo, hi, 500, 10); bad_ev["evidence_sha256"] = json!("zz"); pools.push(bad_ev);
        let mut no_fee = v2j(a(0x22), lo, hi, 30, a(0xf1)); no_fee.as_object_mut().unwrap().remove("fee_bps"); pools.push(no_fee);
        let mut no_fac = v2j(a(0x23), lo, hi, 30, a(0xf1)); no_fac.as_object_mut().unwrap().remove("factory"); pools.push(no_fac);
        pools.push(v2j(a(0x24), lo, hi, 25, a(0xf1)));                        // same factory, other fee => conflict
        pools.push(v4j(&k_hook)); pools.push(v4j(&k_badid));
        pools.push(v3j(a(0x33), hi, lo, 500, 10));                              // tokens not sorted
        pools.push(v3j(a(0x31), lo, hi, 500, 10));                              // duplicate
        let mut dyn_fee = v4key(lo, hi, V4_DYNAMIC_FEE_FLAG | 100, 10, [0; 20]); dyn_fee.pool_id = v4_pool_id(&dyn_fee); pools.push(v4j(&dyn_fee));
        let mut taxf = v3j(a(0x34), lo, hi, 500, 10); taxf["tax_free"] = json!(false); pools.push(taxf);
        pools.push(json!({"address": hx(&a(1)), "kind": "V9"}));
        let _ = t2;
        let u = Universe::parse(&doc(pools.clone(), Some(a(0x44)))).unwrap();
        assert_eq!((u.declared, u.pools.len()), (pools.len(), 3)); assert_eq!(u.n_by_kind(), (1, 1, 1));
        for (reason, n) in [("evidence_sha256_missing_or_bad", 1u64), ("v2_fee_bps_evidence_missing", 1), ("v2_factory_missing", 1), ("v2_factory_fee_conflict", 1), ("v4_hooks_nonzero", 1), ("v4_pool_id_mismatch", 1), ("tokens_not_sorted", 1), ("duplicate_pool", 1), ("v4_dynamic_fee", 1), ("tax_free_false", 1), ("bad_kind", 1)] { assert_eq!(u.skipped.get(reason).copied(), Some(n), "{} in {:?}", reason, u.skipped); }
        assert_eq!(u.tax_assumed, 3, "no explicit tax_free => assumed (counted)"); assert!(u.weth_pools() == 3);
        // V4 without pool_manager is not loadable
        let u2 = Universe::parse(&doc(vec![v3j(a(0x31), lo, hi, 500, 10), v4j(&k_ok)], None)).unwrap(); assert_eq!(u2.skipped.get("v4_pool_manager_missing"), Some(&1)); assert_eq!(u2.pools.len(), 1);
        assert!(u.start_record("x")["sha256"].as_str().unwrap().len() == 64);
    }
    #[test] fn file_level_refusals() {
        assert!(Universe::parse(b"not json").is_err()); assert!(Universe::parse(br#"{"schema":"other","pools":[{}]}"#).is_err()); assert!(Universe::parse(br#"{"schema":"g2-universe-v1","pools":[]}"#).unwrap_err().contains("universe_empty"));
        assert!(Universe::parse(br#"{"schema":"g2-universe-v1"}"#).is_err());
        let e = Universe::parse(&doc(vec![json!({"kind": "V3"})], None)).unwrap_err(); assert!(e.contains("zero_loadable"), "{}", e);
        assert!(Universe::load_file(std::path::Path::new("/nonexistent/universe.json")).is_err());
    }
    #[test] fn v4_pool_id_is_keccak_of_abi_encoded_key_and_bytes_are_5_words() { let k = v4key(a(1), a(2), 500, 10, [0; 20]); assert_eq!(v4_pool_key_bytes(&k).len(), 160); assert_eq!(k.pool_id, keccak256(&v4_pool_key_bytes(&k))); }
    #[test] fn mapping_slot_matches_solidity_for_negative_keys() {
        // keccak256(abi.encode(int256(-1), uint256(6))): sign extension matters
        let mut b = [0u8; 64]; b[..32].copy_from_slice(&[0xff; 32]); b[32 + 31] = 6; assert_eq!(mapping_slot(word_i64(-1), U256::from(6u64)), U256::from_be_bytes(keccak256(&b)));
        assert_ne!(mapping_slot(word_i64(-1), U256::from(6u64)), mapping_slot(word_i64(1), U256::from(6u64))); assert_eq!(word_i64(-3)[0], 0xff); assert_eq!(word_i64(3)[0], 0);
    }

    fn small_universe() -> (Universe, MockChain) {
        let w = weth(); let (t1, _) = (tok(1), 0); let (lo, hi) = if w < t1 { (w, t1) } else { (t1, w) };
        let k4 = v4key(lo, hi, 500, 10, [0; 20]); let pm = a(0x44);
        let u = Universe::parse(&doc(vec![v3j(a(0x31), lo, hi, 500, 10), v2j(a(0x21), lo, hi, 30, a(0xf1)), v4j(&k4), v3j(a(0x32), lo, hi, 3000, 60)], Some(pm))).unwrap();
        let mut c = MockChain::default();
        set_v3(&mut c, a(0x31), -35, 5_900_000_000_000u128, &[(-3000, 900_000_000_000), (-120, 5_000_000_000_000), (200, -5_000_000_000_000), (4000, -900_000_000_000), (-90_000, 77)], 10); // -90000 is far outside +-2 words (2560 ticks/word => 5120)
        set_v2(&mut c, a(0x21), 123_456_789_000, 987_654_321_000);
        set_v4(&mut c, pm, &k4, 12, 2_000_000_000_000u128, 500, &[(-50, 1_000_000_000), (60, -1_000_000_000)]);
        set_v3(&mut c, a(0x32), 7, 5_000_000_000u128, &[(-60, 1), (60, -1)], 60);
        (u, c)
    }
    #[test] fn refresh_reads_v2_v3_v4_cold_in_three_rounds_and_builds_exact_windows() {
        let (u, mut c) = small_universe(); let mut cache = vec![None; u.pools.len()];
        let all: Vec<usize> = (0..u.pools.len()).collect(); let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default());
        assert!(st.failed.is_empty(), "{:?}", st.failed); assert_eq!(reads.len(), 4); assert_eq!(st.rounds, 3, "cold: base slots / bitmap words / tick infos"); assert_eq!(c.rounds, 3);
        let r3 = reads.iter().find(|r| r.idx == 0).unwrap(); assert_eq!(r3.tick, Some(-35)); assert_eq!(r3.liquidity, Some(U256::from(5_900_000_000_000u128)));
        let w = r3.win.as_ref().unwrap(); assert_eq!((w.word_lo, w.word_hi), (-3, 1));
        assert_eq!(w.ticks.keys().copied().collect::<Vec<_>>(), vec![-3000, -120, 200, 4000], "the far tick -90000 is outside +-2 words and must NOT be in the window");
        assert_eq!(w.ticks[&200], -5_000_000_000_000i128); assert_eq!(w.ticks[&-3000], 900_000_000_000i128);
        let win = build_window(&u.pools[0], r3, 100).unwrap();
        assert_eq!(win.min_observed_tick, (-3 * 256) * 10); assert_eq!(win.max_observed_tick, (1 * 256 + 255) * 10);
        let r2 = reads.iter().find(|r| r.idx == 1).unwrap(); assert_eq!((r2.reserve0, r2.reserve1), (Some(U256::from(123_456_789_000u128)), Some(U256::from(987_654_321_000u128))));
        let r4 = reads.iter().find(|r| r.idx == 2).unwrap(); assert_eq!((r4.tick, r4.lp_fee, r4.protocol_fee), (Some(12), Some(500), Some(0))); assert_eq!(r4.win.as_ref().unwrap().ticks.len(), 2);
        let r5 = reads.iter().find(|r| r.idx == 3).unwrap(); assert_eq!(r5.win.as_ref().unwrap().ticks.keys().copied().collect::<Vec<_>>(), vec![-60, 60]);
        let mut us = UniState::new(u.pools.len()); us.apply(&u, &reads, &st, 100); assert_eq!(us.states.len(), 4); assert_eq!(us.windows.len(), 3);
    }
    #[test] fn steady_state_refresh_is_one_round_thanks_to_the_cache_and_new_ticks_cost_one_more() {
        let (u, mut c) = small_universe(); let mut cache = vec![None; u.pools.len()]; let all: Vec<usize> = (0..u.pools.len()).collect();
        let _ = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default());
        c.rounds = 0; let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); assert_eq!((st.rounds, c.rounds), (1, 1), "unchanged windows: everything in the first round"); assert_eq!(reads.len(), 4);
        // a new initialized tick appears in pool 0's window => its liquidityNet needs a 2nd round; the result must include it
        set_tick(&mut c, a(0x31), U256::from(5u64), U256::from(6u64), 1000, 10, 5, 5); c.rounds = 0; let (reads, st) = refresh(&u, &mut c, &[0], &mut cache, &ReadCfg::default());
        assert_eq!(st.rounds, 2); assert!(reads[0].win.as_ref().unwrap().ticks.contains_key(&1000));
        // the price moves into another word => new words/ticks are read; the old window is dropped
        c.st.insert((a(0x31), U256::ZERO), pack_slot0(sqrt_at(6000), 6000, 0, 0)); c.rounds = 0; let (reads, st) = refresh(&u, &mut c, &[0], &mut cache, &ReadCfg::default());
        assert!(st.failed.is_empty() && st.rounds <= 3, "{:?}", st); let w = reads[0].win.as_ref().unwrap(); assert_eq!((w.word_lo, w.word_hi), (word_pos(6000, 10) - 2, word_pos(6000, 10) + 2)); assert!(w.ticks.contains_key(&4000) && w.ticks.contains_key(&1000));
    }
    #[test] fn unreadable_or_oversized_pools_get_no_state_and_a_reason() {
        let (u, mut c) = small_universe(); let mut cache = vec![None; u.pools.len()];
        c.st.remove(&(a(0x32), U256::ZERO));                                                         // uninitialized
        let (reads, st) = refresh(&u, &mut c, &(0..4).collect::<Vec<_>>(), &mut cache, &ReadCfg::default()); assert_eq!(reads.len(), 3); assert_eq!(st.failed.len(), 1); assert!(st.failed[0].1.starts_with("pool_uninitialized")); assert!(cache[3].is_none());
        let mut us = UniState::new(4); us.apply(&u, &reads, &st, 1); assert!(!us.known(3, &u) && us.known(0, &u) && us.unknown.get(&3).is_some());
        let (_, st) = refresh(&u, &mut c, &[0], &mut cache, &ReadCfg { max_ticks_per_pool: 2, ..Default::default() }); assert!(st.failed[0].1.starts_with("too_many_ticks"));
        c.fail = true; let (reads, st) = refresh(&u, &mut c, &[0, 1], &mut cache, &ReadCfg::default()); assert!(reads.is_empty() && st.failed.len() == 2 && st.failed[0].1.starts_with("source_error"));
        // gross == 0 with the bit set is inconsistent => failed, never silently skipped
        c.fail = false; c.st.insert((a(0x31), mapping_slot(word_i64(200), U256::from(5u64))), U256::ZERO); let (_, st) = refresh(&u, &mut c, &[0], &mut vec![None; 4], &ReadCfg::default()); assert!(st.failed[0].1.starts_with("tick_bit_without_liquidity_gross"));
    }
    #[test] fn graph_fee_table_dirty_sets_and_watched_addresses() {
        let (u, _) = small_universe(); let g = u.build_graph(1).unwrap(); assert_eq!(g.pools.len(), 4); let t = u.fee_table(V2FeeTable::new());
        let m = u.meta(&u.pools[1]); let f = rh_quote::resolve_v2_fee_quote(&m, Some(&t)); assert!(f.ok && f.verified && (f.fee_numerator, f.fee_denominator) == (30, 10_000));
        assert_eq!(u.pools_for_written(&a(0x44)), vec![2]); assert_eq!(u.pools_for_written(&a(0x31)), vec![0]); assert!(u.watched_addrs().contains(&a(0x44)));
        let pid = u.pools[2].v4.as_ref().unwrap().pool_id;
        let rc = json!([{"logs": [{"address": hx(&a(0x32)), "topics": []}, {"address": hx(&a(0x44)), "topics": ["0x00", format!("0x{}", hex::encode(pid))]}, {"address": hx(&a(0x44)), "topics": ["0x00", format!("0x{}", hex::encode([7u8; 32]))]}]}, {"logs": []}]);
        assert_eq!(dirty_from_receipts(&u, &rc).unwrap(), vec![2, 3]); assert!(dirty_from_receipts(&u, &json!({})).is_err());
    }
    #[test] fn multi_tick_window_quotes_across_ticks_and_refuses_to_leave_the_window() {
        // pool 0 (V3, ts 10): sell token0 (zero_for_one) a lot: price falls through -120 and -3000 inside the window; a gigantic trade needs ticks beyond the window => STATE_RANGE_INCOMPLETE (no single-tick masquerade)
        let (u, mut c) = small_universe(); let mut cache = vec![None; 4]; let (reads, _) = refresh(&u, &mut c, &[0], &mut cache, &ReadCfg::default());
        let r = &reads[0]; let win = build_window(&u.pools[0], r, 1).unwrap(); let q = |amt: u128| rh_quote::leg_quote::quote_leg_v3_v4(r.sqrt, r.tick, r.liquidity, 500, Some(10), &win, true, U256::from(amt), true);
        let small = q(1_000_000); assert!(small.ok, "{}", small.reason); let mid = q(30_000_000_000u128); assert!(mid.ok, "{}", mid.reason); assert!(mid.ticks_crossed >= 1, "crossed {}", mid.ticks_crossed);
        let huge = q(u128::MAX / 4); assert!(!huge.ok, "a trade that needs ticks beyond the window must not quote: {:?}", huge.reason); eprintln!("HUGE_REASON {}", huge.reason);
    }

    // ---------------------------------------------------------------- scale / determinism (release): synthetic universes, NOT chain data
    fn load_synth(n: usize, seed: u64) -> (Universe, MockChain, Synth) {
        let sy = synth_universe(n, seed, false); let u = Universe::parse(&serde_json::to_vec(&sy.universe).unwrap()).unwrap();
        let mut c = MockChain::default(); for (a, k, v) in &sy.storage { c.st.insert((*a, *k), *v); } (u, c, sy)
    }
    fn pct(v: &mut Vec<u64>, p: f64) -> u64 { v.sort_unstable(); if v.is_empty() { 0 } else { v[((v.len() as f64 - 1.0) * p).round() as usize] } }
    #[test] fn synthetic_universe_loads_fully_and_is_deterministic() {
        for n in [24usize, 120, 300] { let (u, mut c, sy) = load_synth(n, 7); assert_eq!(u.pools.len(), n, "all {} loaded, skipped={:?}", n, u.skipped); assert!(u.skipped.is_empty());
            let (v2, v3, v4) = u.n_by_kind(); assert_eq!((v2, v3, v4), sy.counts); assert!(v2 > 0 && v3 > 0 && (v4 > 0 || n < 24));
            let mut cache = vec![None; n]; let all: Vec<usize> = (0..n).collect(); let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default());
            assert!(st.failed.is_empty(), "n={} failed {:?}", n, &st.failed[..st.failed.len().min(3)]); assert_eq!(reads.len(), n); assert_eq!(st.rounds, 3);
            u.build_graph(1).unwrap(); }
        let (_, _, a) = load_synth(120, 7); let (_, _, b) = load_synth(120, 7); assert_eq!(a.universe, b.universe); assert_eq!(a.storage, b.storage);
    }
    #[test] fn scale_100_plus_pools_search_is_bounded_and_batches_are_sharded() {
        use rh_discovery::{DiscoveryEngine, DiscoveryService, SearchInput, SearchLimits};
        for n in [120usize, 300] {
            let (u, mut c, _) = load_synth(n, 11); let mut cache = vec![None; n]; let all: Vec<usize> = (0..n).collect();
            let t = std::time::Instant::now(); let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); let cold_ns = t.elapsed().as_nanos();
            let mut us = UniState::new(n); us.apply(&u, &reads, &st, 1); assert_eq!(us.states.len(), n);
            c.rounds = 0; c.items = 0; let t = std::time::Instant::now(); let (_, st2) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); let warm_ns = t.elapsed().as_nanos();
            let svc = DiscoveryService::new(u.build_graph(1).unwrap()); let mut input = SearchInput::default(); input.v2_fee_table = Some(u.fee_table(V2FeeTable::new())); input.word_boundary_steps = true; input.pool_states = us.states.clone(); input.tick_windows = us.windows.clone(); input.epoch = 1; input.chain_head_block = 1;
            let mut lim = SearchLimits::default(); lim.max_touched_pools = n.max(64); lim.max_quote_points = 400;
            let (mut dur, mut cyc, mut trunc, mut deadline, mut cands, mut with_cand) = (Vec::new(), Vec::new(), 0u64, 0u64, 0u64, 0u64);
            for rep in 0..3 { for i in 0..n { input.touched_pools = vec![u.pools[i].id]; let r = svc.search(&input, &lim); dur.push(r.stats.duration_micros); cyc.push(r.stats.cycles_enumerated as u64); if r.stats.truncated { trunc += 1; } if r.stats.deadline_hit { deadline += 1; } cands += r.candidates.len() as u64; if !r.candidates.is_empty() { with_cand += 1; } let _ = rep; } }
            // multi-pool touched sets (cold-resync style: ALL pools touched) are bounded by the same deadline
            input.touched_pools = u.pools.iter().map(|p| p.id).collect(); let rall = svc.search(&input, &lim);
            let (p50, p99, mx) = (pct(&mut dur.clone(), 0.5), pct(&mut dur.clone(), 0.99), *dur.iter().max().unwrap());
            eprintln!("SCALE n={} cold_refresh: rounds={} items={} ns={} per_round={:?} ticks={} | steady refresh: rounds={} items={} ns={} | search single-touched: n={} p50={}us p99={}us max={}us cycles_enum p50={} p99={} truncated={}/{} deadline_hit={} candidates_total={} searches_with_candidate={} | all-touched: dur={}us cycles={} truncated={} status={:?}",
                n, st.rounds, st.items, cold_ns, st.per_round_items, st.ticks_total, st2.rounds, st2.items, warm_ns, dur.len(), p50, p99, mx, pct(&mut cyc.clone(), 0.5), pct(&mut cyc.clone(), 0.99), trunc, dur.len(), deadline, cands, with_cand, rall.stats.duration_micros, rall.stats.cycles_enumerated, rall.stats.truncated, rall.status);
            assert_eq!(st.rounds, 3); assert_eq!(st2.rounds, 1, "steady state: one round");
            assert!(st.per_round_items.iter().sum::<u64>() == st.items && st.items > n as u64 * 2);
            assert!(mx < 20_000, "search must stay bounded, max {}us", mx);   // the 800us budget is enforced by the deadline inside the engine; this guards against runaway only (CI noise)
            assert!(rall.stats.cycles_enumerated <= lim.max_cycles_enumerated, "enumeration cap");
        }
    }
    #[test] fn anchored_enumeration_finds_exactly_the_cycles_of_the_plain_dfs() {
        use rh_discovery::search::{search_anchored_until, search_dfs_until};
        use rh_discovery::SearchLimits;
        let (u, _, _) = load_synth(40, 5); let g = u.build_graph(1).unwrap(); let mut lim = SearchLimits::default(); lim.max_cycles_enumerated = 1_000_000; lim.max_touched_pools = 64;
        let far = Instant::now() + std::time::Duration::from_secs(30); let mut total = 0usize;
        for i in 0..u.pools.len() { let t = [u.pools[i].id];
            let (mut a, ta) = search_anchored_until(&g, &t, &lim, far); let (mut d, td) = search_dfs_until(&g, &t, &lim, far); assert!(!ta && !td);
            let key = |c: &Vec<rh_discovery::DirectedEdge>| format!("{:?}", c.iter().map(|e| (e.pool_id.to_hex(), e.zero_for_one)).collect::<Vec<_>>()); a.sort_by_key(key); d.sort_by_key(key);
            assert_eq!(a.iter().map(key).collect::<Vec<_>>(), d.iter().map(key).collect::<Vec<_>>(), "pool {} cycle sets differ", i); total += a.len(); }
        // two touched pools at once
        let t = [u.pools[0].id, u.pools[7].id]; let (mut a, _) = search_anchored_until(&g, &t, &lim, far); let (mut d, _) = search_dfs_until(&g, &t, &lim, far); let key = |c: &Vec<rh_discovery::DirectedEdge>| format!("{:?}", c.iter().map(|e| (e.pool_id.to_hex(), e.zero_for_one)).collect::<Vec<_>>()); a.sort_by_key(key); d.sort_by_key(key); assert_eq!(a.iter().map(key).collect::<Vec<_>>(), d.iter().map(key).collect::<Vec<_>>());
        assert!(total > 50, "the synthetic universe must contain multi-hop cycles ({})", total);
        // bounded: a tiny cap truncates and reports it
        lim.max_cycles_enumerated = 3; let (c, tr) = search_anchored_until(&g, &[u.pools[0].id], &lim, far); assert!(c.len() <= 3 && tr);
    }
    #[test] fn ranked_enumeration_is_best_first_and_visits_exactly_the_cycles_of_the_plain_dfs() {
        use rh_discovery::search::{search_anchored_ranked, search_dfs_until};
        use rh_discovery::{DirectedEdge, SearchLimits};
        let (u, _, _) = load_synth(40, 5); let g = u.build_graph(1).unwrap(); let mut lim = SearchLimits::default(); lim.max_cycles_enumerated = 1_000_000; lim.max_touched_pools = 64;
        let far = Instant::now() + std::time::Duration::from_secs(30);
        let byte = |e: &DirectedEdge| -> u32 { match e.pool_id { PoolId::Address(a) => a[19] as u32, PoolId::V4(i) => i[31] as u32 } };
        let rate_all = |e: &DirectedEdge| -> Option<f64> { let x = (byte(e) + if e.zero_for_one { 0 } else { 97 }) % 255; Some(0.93 + 0.14 * x as f64 / 255.0) };
        let rate_mixed = |e: &DirectedEdge| -> Option<f64> { if byte(e) % 5 == 0 { None } else { rate_all(e) } };
        let key = |c: &Vec<DirectedEdge>| format!("{:?}", c.iter().map(|e| (e.pool_id.to_hex(), e.zero_for_one)).collect::<Vec<_>>());
        let prod = |c: &Vec<DirectedEdge>, r: &dyn Fn(&DirectedEdge) -> Option<f64>| -> Option<f64> { c.iter().try_fold(1.0f64, |a, e| r(e).map(|x| a * x)) };
        let (mut total, mut ordered_checked) = (0usize, 0usize);
        for i in 0..u.pools.len() { let t = [u.pools[i].id];
            let (mut d, td) = search_dfs_until(&g, &t, &lim, far); assert!(!td); d.sort_by_key(key); let dk: Vec<String> = d.iter().map(key).collect();
            for (name, r) in [("all", &rate_all as &dyn Fn(&DirectedEdge) -> Option<f64>), ("mixed", &rate_mixed), ("none", &|_: &DirectedEdge| None)] {
                let mut rr = |e: &DirectedEdge| r(e);
                let (v, tr) = search_anchored_ranked(&g, &t, &lim, far, &mut rr, 0.0); assert!(!tr, "pool {} {}", i, name);
                let mut ks: Vec<String> = v.iter().map(|(c, _)| key(c)).collect(); ks.sort(); assert_eq!(ks, dk, "pool {} rates={}: ranked cycle set differs from the plain DFS", i, name);
                // the reported product is the real product; known ones come first in non-increasing order, unknown ones last
                let mut last = f64::INFINITY; let mut seen_unknown = false;
                for (c, p) in &v { assert_eq!(p.is_some(), prod(c, r).is_some(), "pool {} {}", i, name); match p { Some(x) => { assert!(!seen_unknown, "known after unknown"); assert!((x - prod(c, r).unwrap()).abs() < 1e-12); assert!(*x <= last + 1e-15, "not best-first: {} after {}", x, last); last = *x; ordered_checked += 1; } None => seen_unknown = true } }
                // threshold: only cycles whose known product >= 1.0 (+ all unknown ones) are visited
                let mut rr = |e: &DirectedEdge| r(e); let (vt, _) = search_anchored_ranked(&g, &t, &lim, far, &mut rr, 1.0);
                let mut want: Vec<String> = d.iter().filter(|c| prod(c, r).map_or(true, |x| x >= 1.0)).map(key).collect(); want.sort(); let mut got: Vec<String> = vt.iter().map(|(c, _)| key(c)).collect(); got.sort(); assert_eq!(got, want, "pool {} rates={} threshold set", i, name);
                if name == "all" { total += v.len(); } }
        }
        // two touched pools at once: deduplicated, same set as the DFS
        let t = [u.pools[0].id, u.pools[7].id]; let (mut d, _) = search_dfs_until(&g, &t, &lim, far); d.sort_by_key(key); let mut rr = |e: &DirectedEdge| rate_mixed(e); let (v, _) = search_anchored_ranked(&g, &t, &lim, far, &mut rr, 0.0);
        let mut ks: Vec<String> = v.iter().map(|(c, _)| key(c)).collect(); ks.sort(); assert_eq!(ks, d.iter().map(key).collect::<Vec<_>>());
        assert!(total > 50 && ordered_checked > 50, "the synthetic universe must contain multi-hop cycles ({} {})", total, ordered_checked);
        // bounded: a tiny cap truncates and reports it; an expired deadline too
        lim.max_cycles_enumerated = 3; let mut rr = |e: &DirectedEdge| rate_all(e); let (c, tr) = search_anchored_ranked(&g, &[u.pools[0].id], &lim, far, &mut rr, 0.0); assert!(c.len() <= 3 && tr);
    }
    #[test] fn synthetic_universe_second_read_is_one_round_even_after_invalidate() {
        let (u, mut c, _) = load_synth(24, 3); let n = u.pools.len(); let mut us = UniState::new(n); let all: Vec<usize> = (0..n).collect();
        let (reads, st) = refresh(&u, &mut c, &all, &mut us.cache, &ReadCfg::default()); us.apply(&u, &reads, &st, 1); assert_eq!(st.rounds, 3);
        us.invalidate_all(); let (reads, st) = refresh(&u, &mut c, &all, &mut us.cache, &ReadCfg::default()); eprintln!("SECOND per_round={:?} failed={:?}", st.per_round_items, st.failed); assert_eq!(st.rounds, 1, "{:?}", st.per_round_items); us.apply(&u, &reads, &st, 2);
    }
    #[test] fn root_cause_of_the_live_discovery_unknown_single_tick_window_cannot_quote_any_real_size() {
        // v3 ran with a [tick, tick+1] window and word_boundary_steps=false: every quote that moves the price by >= 2 ticks fails STATE_RANGE_INCOMPLETE => no candidate => status Unknown (live: 1152/1152 nodestate events).
        let (u, mut c, _) = load_synth(24, 3); let n = u.pools.len(); let mut us = UniState::new(n); let all: Vec<usize> = (0..n).collect();
        let (reads, st) = refresh(&u, &mut c, &all, &mut us.cache, &ReadCfg::default()); us.apply(&u, &reads, &st, 1);
        let g = u.build_graph(1).unwrap(); let ft = u.fee_table(V2FeeTable::new()); let touched: Vec<PoolId> = u.pools.iter().map(|p| p.id).collect();
        let mut single = us.windows.clone(); for (k, w) in single.iter_mut() { let t = w.tick.unwrap(); w.min_observed_tick = t; w.max_observed_tick = t + 1; w.tick_spacing = 1; let _ = k; }
        let old = diagnose_quotes(&g, &touched, &us.states, &single, Some(&ft), false);
        let new = diagnose_quotes(&g, &touched, &us.states, &us.windows, Some(&ft), true);
        eprintln!("DIAG single_tick={:?} | multi_tick={:?}", old, new);
        assert!(old.get("STATE_RANGE_INCOMPLETE").copied().unwrap_or(0) >= 10, "single-tick domain must fail with STATE_RANGE_INCOMPLETE: {:?}", old); assert_eq!(dominant(&old), "state_range_incomplete");
        // multi-tick: every small-size quote (1e15) now works; only the 1e17 quotes that exhaust the (thin, synthetic) book still fail, and they say so
        let quoted = new.get("quoted_profitable").copied().unwrap_or(0) + new.get("quoted_not_profitable").copied().unwrap_or(0); assert!(quoted >= old["STATE_RANGE_INCOMPLETE"] / 2 - 2, "multi-tick windows quote the small sizes: {:?}", new); assert!(new.get("STATE_RANGE_INCOMPLETE").copied().unwrap_or(0) <= old["STATE_RANGE_INCOMPLETE"] / 2 + 2, "{:?}", new);
        // missing state is named, too
        let mut st2 = us.states.clone(); st2.remove(&u.pools[0].id); let d = diagnose_quotes(&g, &[u.pools[0].id], &st2, &us.windows, Some(&ft), true); assert!(d.contains_key("touched_pool_without_state"), "{:?}", d);
    }

    // ---------------------------------------------------------------- real registry schema rh-pool-universe.v1 (+ evidence.jsonl)
    fn r2_word_addr(a: &Addr) -> String { format!("0x{}{}", "0".repeat(24), hex::encode(a)) }
    fn r2_ev(target: &Addr, field: &str, raw: &str, salt: u8) -> (Value, String) { let sha = hex::encode(keccak256(format!("{}{}{}", hex::encode(target), field, salt).as_bytes())); (json!({"evidence_id": format!("{}#{}", hx(target), field), "target": hx(target).to_uppercase().replace("0X", "0x"), "field": field, "raw_result": raw, "error": null, "record_sha256": sha}), sha) }
    /// builds (universe_json, evidence_jsonl_bytes) for: one V3 pool, one V2 pool (30 bps), one V2 pool with 0 bps (own factory) + corrupted variants appended on request
    fn r2_doc(corrupt: &str) -> (Vec<u8>, Vec<u8>) {
        let (w, t1) = (weth(), tok(1)); let (lo, hi) = if w < t1 { (w, t1) } else { (t1, w) }; let code = vec![0x60u8, 0x80, 0x60, 0x40, 0x52, 0x34]; let code_hash = hex::encode(keccak256(&code));
        let mut ev: Vec<Value> = Vec::new(); let mut pools: Vec<Value> = Vec::new();
        let mut mk = |addr: Addr, kind: &str, fee: Option<(u64, i64)>, v2: Option<(u64, Addr)>, tag: u8| {
            let fac = v2.map(|x| x.1).unwrap_or(a(0xf0)); let mut eref = serde_json::Map::new();
            let fields: Vec<(&str, String)> = { let mut f = vec![("token0", r2_word_addr(&lo)), ("token1", r2_word_addr(&hi)), ("factory", r2_word_addr(&fac)), ("code", format!("0x{}", hex::encode(&code)))]; if let Some((fp, ts)) = fee { f.push(("fee", format!("0x{:064x}", fp))); f.push(("tickSpacing", format!("0x{:064x}", if ts < 0 { (1u128 << 24) - (-ts) as u128 } else { ts as u128 }))); } f };
            for (f, raw) in &fields { let mut raw = raw.clone(); if corrupt == "fee" && *f == "fee" && tag == 1 { raw = format!("0x{:064x}", 999u64); } if corrupt == "code" && *f == "code" && tag == 1 { raw = "0x6080".into(); }
                if corrupt == "tick" && *f == "tickSpacing" && tag == 1 { raw = format!("0x{:064x}", 7u64); }
                let (rec, sha) = r2_ev(&addr, f, &raw, tag); if !(corrupt == "noevidence" && *f == "fee" && tag == 1) { ev.push(rec); } eref.insert(f.to_string(), json!(if corrupt == "badref" && *f == "token0" && tag == 1 { "00".repeat(32) } else { sha })); }
            let mut p = json!({"address": hx(&addr).to_uppercase().replace("0X", "0x"), "kind": kind, "token0": hx(&lo), "token1": hx(&hi), "factory": hx(&fac), "code_hash": format!("0x{}", code_hash), "production_eligible": false, "evidence_ref": Value::Object(eref)});
            if let Some((fp, ts)) = fee { p["fee_pips"] = json!(fp); p["tick_spacing"] = json!(ts); }
            if let Some((bps, _)) = v2 { p["fee_bps"] = json!(bps); p["fee_numerator"] = json!(bps); p["fee_denominator"] = json!(10_000); p["factory_evidence"] = json!("R20-V2FEEVERIFY synthetic test evidence"); }
            if corrupt == "noelig" && tag == 1 { p.as_object_mut().unwrap().remove("production_eligible"); }
            if corrupt == "elig" && tag == 2 { p["production_eligible"] = json!(true); }
            pools.push(p); };
        mk(a(0x31), "V3", Some((500, 10)), None, 1); mk(a(0x21), "V2", None, Some((30, a(0xf1))), 2); mk(a(0x22), "V2", None, Some((0, a(0xf2))), 3);
        let doc = json!({"schema": SCHEMA_R2, "chain_id": 4663, "anchor_block": "0x559c385", "pool_manager": {"address": hx(&a(0x44)), "code_hash": "0x00"}, "metrics": {"excluded_by_reason": {"hook_nonzero": 2}}, "supported_pools": pools, "excluded_pools": [{"kind": "V4", "reason": "hook_nonzero"}, {"kind": "V4", "reason": "hook_nonzero"}]});
        (serde_json::to_vec(&doc).unwrap(), ev.iter().map(|e| e.to_string()).collect::<Vec<_>>().join("\n").into_bytes())
    }
    #[test] fn r2_registry_loads_with_every_field_verified_against_evidence_jsonl() {
        let (d, e) = r2_doc(""); let u = Universe::parse_r2(&d, &e).unwrap(); assert_eq!(u.pools.len(), 3, "{:?}", u.skipped); assert!(u.skipped.is_empty()); assert_eq!(u.n_by_kind(), (2, 1, 0));
        assert_eq!(u.schema, SCHEMA_R2); assert_eq!(u.anchor_block.as_deref(), Some("0x559c385")); assert!(u.pools.iter().all(|p| !p.eligible), "production_eligible=false is honoured (shadow loads them anyway)"); assert_eq!(u.v2_zero_fee_pools, 1);
        let sr = u.start_record("x"); assert_eq!(sr["schema"], json!(SCHEMA_R2)); assert_eq!(sr["eligible_false"], json!(3)); assert_eq!(sr["evidence_file"]["lines"], json!(e.split(|b| *b == b'\n').count())); assert_eq!(sr["excluded_in_file"]["count"], json!(2));
        u.build_graph(1).unwrap(); let t = u.fee_table(V2FeeTable::new()); assert_eq!(t.factories.len(), 2);
        let (d2, e2) = r2_doc("elig"); let u2 = Universe::parse_r2(&d2, &e2).unwrap(); assert_eq!(u2.pools.iter().filter(|p| p.eligible).count(), 1);
        let mut u3 = Universe::parse_r2(&d2, &e2).unwrap(); u3.retain_eligible().unwrap(); assert_eq!(u3.pools.len(), 1); assert_eq!(u3.skipped.get("ineligible_excluded_by_require_eligible_gate"), Some(&2));
        let mut u4 = Universe::parse_r2(&d, &e).unwrap(); assert!(u4.retain_eligible().is_err(), "no eligible pool => the gate refuses to start");
    }
    #[test] fn r2_registry_rejects_a_pool_on_any_evidence_defect_and_never_defaults() {
        for (c, reason) in [("fee", "evidence_value_mismatch_fee"), ("code", "code_hash_mismatch"), ("tick", "evidence_value_mismatch_tickSpacing"), ("noevidence", "evidence_record_missing_fee"), ("badref", "evidence_record_mismatch_token0"), ("noelig", "production_eligible_missing")] {
            let (d, e) = r2_doc(c); let u = Universe::parse_r2(&d, &e).unwrap(); assert_eq!(u.pools.len(), 2, "{}: {:?}", c, u.skipped); assert_eq!(u.skipped.get(reason), Some(&1), "{} -> {:?}", c, u.skipped); }
        // file level
        let (d, _) = r2_doc(""); assert!(Universe::parse_r2(&d, b"not json").is_err(), "garbage evidence refuses"); assert!(Universe::parse_r2(&d, b"").unwrap_err().contains("zero_loadable"), "no evidence => nothing loadable");
        let bad_chain = String::from_utf8(d.clone()).unwrap().replace("4663", "1"); assert!(Universe::parse_r2(bad_chain.as_bytes(), b"").unwrap_err().contains("chain_id"));
        // load_file_with: the evidence file is REQUIRED next to the registry
        let dir = std::env::temp_dir().join(format!("g2r2-{}-{}", std::process::id(), crate::g2_live::mono_ns())); std::fs::create_dir(&dir).unwrap(); std::fs::write(dir.join("universe.json"), &d).unwrap();
        assert!(Universe::load_file(&dir.join("universe.json")).unwrap_err().contains("r2_evidence_jsonl_required"));
        let (_, e) = r2_doc(""); std::fs::write(dir.join("evidence.jsonl"), &e).unwrap(); let u = Universe::load_file(&dir.join("universe.json")).unwrap(); assert_eq!(u.pools.len(), 3); assert_eq!(u.evidence_file.as_ref().unwrap()["sha256"].as_str().unwrap().len(), 64);
    }
    // ---------------------------------------------------------------- v3.1c: per-implementation V3 storage layouts
    fn lay_files(layout_json: &dyn Fn(&str, &str, &str) -> Value) -> (std::path::PathBuf, std::path::PathBuf, String) {
        use sha2::Digest;
        let (d, e) = r2_doc(""); let dir = std::env::temp_dir().join(format!("g2lay-{}-{}", std::process::id(), crate::g2_live::mono_ns())); std::fs::create_dir(&dir).unwrap();
        std::fs::write(dir.join("universe.json"), &d).unwrap(); std::fs::write(dir.join("evidence.jsonl"), &e).unwrap();
        let u = Universe::load_file(&dir.join("universe.json")).unwrap(); let v3 = u.pools.iter().find(|p| p.kind == Kind::V3).unwrap();
        let t = layout_json(&format!("{:x}", sha2::Sha256::digest(&d)), &format!("{:x}", sha2::Sha256::digest(&e)), v3.code_hash.as_ref().unwrap());
        std::fs::write(dir.join("layouts.json"), serde_json::to_vec(&t).unwrap()).unwrap(); (dir.join("universe.json"), dir.join("layouts.json"), v3.code_hash.clone().unwrap())
    }
    fn table(us: &str, es: &str, ch: &str, layout: Value, unknown: bool) -> Value {
        json!({"schema": "g2-v3-layouts-v1", "chain_id": 4663, "universe_sha256": us, "evidence_sha256": es, "pinned_block": 1,
               "layouts": {"alt": layout}, "by_code_hash": {ch: {"factory": hx(&a(0xf0)), "layout": if unknown { Value::Null } else { json!("alt") }, "reason": "ALGEBRA_STYLE_test"}}, "excluded_pools": {}})
    }
    fn alt_layout(base: u64) -> Value { json!({"slot0": format!("0x{:x}", base), "liq": format!("0x{:x}", base + 8), "liq_shift": 48, "ticks": format!("0x{:x}", base + 9), "bitmap": format!("0x{:x}", base + 10), "tick_info": "uniswap_v3_packed_gross_lo128_net_hi128", "price_pack": "sqrt_lo160_tick_bits160_184"}) }
    // ---------------------------------------------------------------- v3.1d: token transfer-tax gate
    fn tax_files(table: &dyn Fn(&str, &str, &Addr, &Addr) -> Value) -> (std::path::PathBuf, std::path::PathBuf) {
        use sha2::Digest;
        let (d, e) = r2_doc(""); let dir = std::env::temp_dir().join(format!("g2tax-{}-{}", std::process::id(), crate::g2_live::mono_ns())); std::fs::create_dir(&dir).unwrap();
        std::fs::write(dir.join("universe.json"), &d).unwrap(); std::fs::write(dir.join("evidence.jsonl"), &e).unwrap();
        let (w, t1) = (weth(), tok(1)); let (lo, hi) = if w < t1 { (w, t1) } else { (t1, w) };
        let t = table(&format!("{:x}", sha2::Sha256::digest(&d)), &format!("{:x}", sha2::Sha256::digest(&e)), &lo, &hi);
        std::fs::write(dir.join("token-tax.json"), serde_json::to_vec(&t).unwrap()).unwrap(); (dir.join("universe.json"), dir.join("token-tax.json"))
    }
    fn zero_entry() -> Value { json!({"status": "ZERO", "bps": 0, "evidence": {"method": "sim_transfer", "block": 1}}) }
    fn tax_table(us: &str, es: &str, a: Value, b: Value, lo: &Addr, hi: &Addr) -> Value { json!({"schema": "g2-token-tax-v1", "chain_id": 4663, "universe_sha256": us, "evidence_sha256": es, "pinned_block": 1, "tokens": {hx(lo): a, hx(hi): b}}) }
    #[test] fn token_tax_gate_blocks_pools_with_taxed_or_unknown_tokens_and_counts_by_token() {
        let load = |a: Value, b: Value| -> Universe { let (up, tp) = tax_files(&|us, es, lo, hi| tax_table(us, es, a.clone(), b.clone(), lo, hi)); let mut u = Universe::load_file(&up).unwrap(); u.apply_token_tax(&std::fs::read(&tp).unwrap(), "t").unwrap(); u };
        let u = load(zero_entry(), zero_entry()); assert!(u.pools.iter().all(|p| p.tax_block.is_none()) && u.tax_blocked_ids().is_empty()); let i = u.token_tax_info.as_ref().unwrap(); assert_eq!((i["tokens_zero"].as_u64(), i["tokens_taxed"].as_u64(), i["tokens_unknown"].as_u64()), (Some(2), Some(0), Some(0)));
        let (w, t1) = (weth(), tok(1)); let taxed = if w < t1 { t1 } else { w };
        let taxed_json = json!({"status": "TAXED", "bps": 300, "evidence": {"method": "sim_transfer"}});
        let (lo_t, hi_t) = if w < t1 { (zero_entry(), taxed_json.clone()) } else { (taxed_json.clone(), zero_entry()) };
        let u = load(lo_t, hi_t); assert!(u.pools.iter().all(|p| p.tax_block.as_deref() == Some(&format!("taxed:{}", hx(&taxed)))), "{:?}", u.pools.iter().map(|p| &p.tax_block).collect::<Vec<_>>());
        let i = u.token_tax_info.as_ref().unwrap(); assert_eq!(i["pools_blocked_taxed"], json!(3)); assert_eq!(i["tokens_taxed"], json!(1)); assert_eq!(i["blocked_pools_by_token"][hx(&taxed)], json!(3)); assert_eq!(u.start_record("x")["token_tax"]["pools_clean"], json!(0));
        assert!(u.tax_gate_reason(&[u.pools[0].id]).unwrap().starts_with("taxed:"));
        // UNKNOWN status and an ABSENT token are both blocked, as `unknown:`
        let u = load(zero_entry(), json!({"status": "UNKNOWN"})); assert!(u.pools.iter().all(|p| p.tax_block.as_deref().map_or(false, |r| r.starts_with("unknown:")))); assert_eq!(u.token_tax_info.as_ref().unwrap()["pools_blocked_unknown"], json!(3));
        let (up, tp) = tax_files(&|us, es, lo, _| json!({"schema": "g2-token-tax-v1", "chain_id": 4663, "universe_sha256": us, "evidence_sha256": es, "tokens": {hx(lo): zero_entry()}}));
        let mut u = Universe::load_file(&up).unwrap(); u.apply_token_tax(&std::fs::read(&tp).unwrap(), "t").unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.as_deref().map_or(false, |r| r.starts_with("unknown:"))), "an absent token is UNKNOWN, never zero");
    }
    #[test] fn observation_allowlist_is_accepted_as_shadow_filter_with_strict_rows() {
        let (up, _) = tax_files(&|us, es, lo, hi| tax_table(us, es, zero_entry(), zero_entry(), lo, hi));
        let (w, t1) = (weth(), tok(1)); let (lo, hi) = if w < t1 { (w, t1) } else { (t1, w) };
        let row = |a: &Addr, st: &str, bps: u64| json!({"token_address": hx(a), "token_address_lower": hx(a), "token_status": st, "proofscope": if st == "UNKNOWN" { "NONE" } else { "TRANSFER_SCREEN" }, "exact_tax_bps": bps, "in_tax_bps": bps, "out_tax_bps": bps, "production_eligible": false});
        let doc = |rows: Vec<Value>, all_false: bool| json!({"schema": "rh-observation-allowlist.v1", "anchor_block": 7, "production_eligible_all_false": all_false, "tokens": rows});
        let apply = |d: Value| -> Result<Universe, String> { let mut u = Universe::load_file(&up).unwrap(); u.apply_token_tax(&serde_json::to_vec(&d).unwrap(), "obs").map(|_| u) };
        let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), row(&hi, "ZERO_TAX_OBSERVED", 0)], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.is_none())); assert!(u.token_tax_is_observation_only()); assert_eq!(u.token_tax_info.as_ref().unwrap()["schema"], json!("rh-observation-allowlist.v1"));
        let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), row(&hi, "TAX_OBSERVED", 300)], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.as_deref().map_or(false, |r| r.starts_with("taxed:"))));
        let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), row(&hi, "UNKNOWN", 0)], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.as_deref().map_or(false, |r| r.starts_with("unknown:"))));
        let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0)], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.as_deref().map_or(false, |r| r.starts_with("unknown:"))), "tokens outside the list are UNKNOWN");
        // a ZERO row with a non-zero in/out bps, a wrong proofscope or production_eligible=true is NOT zero
        let mut bad = row(&hi, "ZERO_TAX_OBSERVED", 0); bad["out_tax_bps"] = json!(30); let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), bad], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.is_some()));
        let mut bad = row(&hi, "ZERO_TAX_OBSERVED", 0); bad["proofscope"] = json!("FULL_SWAP"); let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), bad], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.is_some()));
        // duplicates: the worst status wins
        let u = apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), row(&hi, "ZERO_TAX_OBSERVED", 0), row(&hi, "TAX_OBSERVED", 50)], true)).unwrap(); assert!(u.pools.iter().all(|p| p.tax_block.is_some()));
        assert!(apply(doc(vec![row(&lo, "ZERO_TAX_OBSERVED", 0), row(&hi, "ZERO_TAX_OBSERVED", 0)], false)).unwrap_err().contains("production_eligible_all_false"));
    }
    #[test] fn token_tax_table_is_bound_and_strict() {
        let (up, tp) = tax_files(&|us, es, lo, hi| tax_table(us, es, zero_entry(), zero_entry(), lo, hi)); let good: Value = serde_json::from_slice(&std::fs::read(&tp).unwrap()).unwrap();
        let try_t = |m: &dyn Fn(&mut Value)| -> String { let mut t = good.clone(); m(&mut t); let mut u = Universe::load_file(&up).unwrap(); u.apply_token_tax(&serde_json::to_vec(&t).unwrap(), "t").err().unwrap_or_default() };
        let k0 = good["tokens"].as_object().unwrap().keys().next().unwrap().clone();
        assert!(try_t(&|t| t["universe_sha256"] = json!("00".repeat(32))).contains("universe_sha256_mismatch"));
        assert!(try_t(&|t| t["evidence_sha256"] = json!("00".repeat(32))).contains("evidence_sha256_mismatch"));
        assert!(try_t(&|t| t["schema"] = json!("x")).contains("schema"));
        assert!(try_t(&|t| t["tokens"][&k0] = json!({"status": "ZERO"})).contains("zero_without_proof"), "ZERO needs bps 0 and an evidence record");
        assert!(try_t(&|t| t["tokens"][&k0] = json!({"status": "ZERO", "bps": 0})).contains("zero_without_proof"));
        assert!(try_t(&|t| t["tokens"][&k0] = json!({"status": "ZERO", "bps": 30, "evidence": {"m": 1}})).contains("zero_without_proof"));
        assert!(try_t(&|t| t["tokens"][&k0] = json!({"status": "TAXED", "bps": 0})).contains("taxed_without_positive_bps"));
        assert!(try_t(&|t| t["tokens"][&k0] = json!({"status": "MAYBE"})).contains("bad_status"));
        // the g2-universe-v1 (synthetic) format has no evidence file: a table cannot be bound to it
        let mut u = Universe::parse(&serde_json::to_vec(&synth_universe(8, 1, false).universe).unwrap()).unwrap(); assert!(u.apply_token_tax(&serde_json::to_vec(&good).unwrap(), "t").is_err());
    }
    #[test] fn tax_gated_cycles_are_counted_and_never_become_candidates() {
        use rh_discovery::{DiscoveryEngine, DiscoveryService, SearchInput, SearchLimits};
        let (mut u, mut c, _) = load_synth(60, 21); let n = u.pools.len(); let all: Vec<usize> = (0..n).collect(); let mut cache = vec![None; n];
        let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); let mut us = UniState::new(n); us.apply(&u, &reads, &st, 1);
        let mut input = SearchInput::default(); input.v2_fee_table = Some(u.fee_table(V2FeeTable::new())); input.pool_states = us.states.clone(); input.tick_windows = us.windows.clone(); input.epoch = 1; input.chain_head_block = 1;
        let mut lim = SearchLimits::default(); lim.max_touched_pools = n; lim.max_quote_points = 4000; lim.max_cpu_micros = 5_000_000; lim.max_cycles_enumerated = 5000;
        let pool_ids: Vec<PoolId> = u.pools.iter().map(|p| p.id).collect();
        let run = |input: &mut SearchInput, svc: &DiscoveryService| -> (usize, usize, usize, Vec<Vec<PoolId>>) { let (mut cands, mut blocked, mut touched_found) = (0usize, 0usize, 0usize); let mut legs = Vec::new();
            for i in 0..n { input.touched_pools = vec![pool_ids[i]]; let r = svc.search(input, &lim); blocked += r.stats.cycles_tax_blocked; cands += r.candidates.len(); if !r.candidates.is_empty() { touched_found += 1; } for cd in &r.candidates { legs.push(cd.legs.iter().map(|l| l.pool_id).collect()); } }
            (cands, blocked, touched_found, legs) };
        let svc = DiscoveryService::new(u.build_graph(1).unwrap()); let (c0, b0, _, legs0) = run(&mut input, &svc); assert_eq!(b0, 0); assert!(c0 > 10, "baseline must find candidates: {}", c0);
        // block every pool that touches one popular token
        let tok_pick = { let mut cnt: HashMap<Addr, usize> = HashMap::new(); for p in &u.pools { for t in [p.token0, p.token1] { if t != weth() { *cnt.entry(t).or_insert(0) += 1; } } } cnt.into_iter().max_by_key(|(t, n)| (*n, *t)).unwrap().0 };
        for p in u.pools.iter_mut() { if p.token0 == tok_pick || p.token1 == tok_pick { p.tax_block = Some(format!("taxed:{}", hx(&tok_pick))); } }
        let blocked_ids = u.tax_blocked_ids(); assert!(blocked_ids.len() >= 2); input.blocked_pools = blocked_ids.clone();
        let (c1, b1, _, legs1) = run(&mut input, &svc);
        assert!(b1 > 0, "spot-profitable cycles through the blocked token must be counted"); assert!(legs1.iter().all(|ls| ls.iter().all(|p| !blocked_ids.contains(p))), "no candidate may contain a gated pool");
        assert!(legs0.iter().any(|ls| ls.iter().any(|p| blocked_ids.contains(p))), "non-vacuous: without the gate candidates DID go through those pools"); assert!(c1 < c0 && c1 > 0, "{} {}", c1, c0);
        eprintln!("TAX_GATE_SEARCH baseline_candidates={} gated_candidates={} blocked_cycles={}", c0, c1, b1);
    }
    #[test] fn t406_replay_the_320_min_out_candidates_are_stopped_by_the_gate() {
        // set G2_REAL_UNIVERSE (R2 registry), G2_REAL_LAYOUTS, G2_REAL_TAXTABLE (real token-tax.json) and G2_T406_EVENTS (nodestate-events.jsonl of the v3.1c live run): every candidate that was sent to exec_sim and reverted MIN_OUT must be stopped by the gate
        let (Ok(up), Ok(lp), Ok(tp), Ok(ep)) = (std::env::var("G2_REAL_UNIVERSE"), std::env::var("G2_REAL_LAYOUTS"), std::env::var("G2_REAL_TAXTABLE"), std::env::var("G2_T406_EVENTS")) else { eprintln!("T406 replay inputs not set: skipped"); return };
        let mut u = Universe::load_file_full(std::path::Path::new(&up), None, Some(std::path::Path::new(&lp))).unwrap(); u.apply_token_tax(&std::fs::read(&tp).unwrap(), &tp).unwrap();
        let ix = u.index_of(); let (mut n, mut stopped, mut tax_token_hits) = (0usize, 0usize, 0usize); let mut blocks = std::collections::BTreeSet::new();
        for l in std::fs::read_to_string(&ep).unwrap().lines() { let e: Value = serde_json::from_str(l).unwrap(); let reason = e["reason"].as_str().unwrap_or("");
            if !reason.starts_with("exec_sim_revert:MIN_OUT") { continue; } n += 1; blocks.insert(e["block"].as_u64().unwrap_or(0));
            let ids: Vec<PoolId> = e["discovery"]["legs"].as_array().unwrap().iter().map(|g| { let a = parse_addr(g.get("pool")).unwrap(); PoolId::Address(a) }).collect();
            assert!(ids.iter().all(|i| ix.contains_key(i)));
            if let Some(r) = u.tax_gate_reason(&ids) { stopped += 1; if r.contains("378a50eac56f45fb74e4ce7f1962dbca33515c14") { tax_token_hits += 1; } } }
        eprintln!("T406_REPLAY min_out_candidates={} stopped_by_gate={} reason_is_token_0x378a={} blocks={}", n, stopped, tax_token_hits, blocks.len());
        assert!(n >= 300 && stopped == n && tax_token_hits == n);
        for b in [89901027u64, 89901083, 89901213] { assert!(blocks.contains(&b), "T406 block {} must be among the replayed candidates", b); }
    }
    #[test] fn grid_early_exit_changes_nothing_but_the_number_of_wasted_quote_points() {
        // v3.1d: after a failure that is monotone in the amount (STATE_RANGE_INCOMPLETE / missing state) the remaining, larger grid amounts are not quoted. Results must be IDENTICAL to the full grid.
        use rh_discovery::quoter::{optimize_cycle_candidate_with_budget, SearchBudget};
        use rh_discovery::search::search_dfs_until;
        use rh_discovery::SearchLimits;
        let (u, mut c, _) = load_synth(40, 9); let n = u.pools.len(); let all: Vec<usize> = (0..n).collect(); let mut cache = vec![None; n];
        let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); let mut us = UniState::new(n); us.apply(&u, &reads, &st, 1);
        let g = u.build_graph(1).unwrap(); let ft = u.fee_table(V2FeeTable::new());
        let mut lim = SearchLimits::default(); lim.max_cycles_enumerated = 2000; lim.max_cpu_micros = 120_000_000; lim.max_quote_points = 10_000_000; lim.max_touched_pools = 64;
        let far = Instant::now() + std::time::Duration::from_secs(60);
        let mut single = us.windows.clone(); for w in single.values_mut() { let t = w.tick.unwrap(); w.min_observed_tick = t; w.max_observed_tick = t + 1; w.tick_spacing = 1; }
        // third scenario: a pool without state (monotone "Missing pool state")
        let mut missing = us.states.clone(); missing.remove(&u.pools[1].id);
        let (mut cyc, mut found, mut saved, mut failed_any) = (0usize, 0usize, 0usize, 0usize);
        for (states, windows, wbs) in [(&us.states, &us.windows, true), (&us.states, &single, false), (&missing, &us.windows, true)] {
            for i in (0..n).step_by(2) {
                let (cycles, _) = search_dfs_until(&g, &[u.pools[i].id], &lim, far);
                for cy in cycles.iter().take(25) {
                    let mut fast = SearchBudget::new(&lim, Instant::now()); fast.word_boundary_steps = wbs;
                    let mut full = SearchBudget::new(&lim, Instant::now()); full.word_boundary_steps = wbs; full.grid_early_exit = false;
                    let a = optimize_cycle_candidate_with_budget(cy, &g, states, windows, Some(&ft), &mut fast); let b = optimize_cycle_candidate_with_budget(cy, &g, states, windows, Some(&ft), &mut full);
                    assert_eq!(a, b, "early exit must not change the candidate"); assert!(fast.quote_points_used <= full.quote_points_used);
                    assert_eq!(fast.unknown_state_count > 0, full.unknown_state_count > 0, "the unknown-state signal must survive");
                    cyc += 1; if a.is_some() { found += 1; } saved += full.quote_points_used - fast.quote_points_used; if full.quote_failure_count > 0 { failed_any += 1; } }
            }
        }
        eprintln!("GRID_EARLY_EXIT cycles={} with_candidate={} cycles_with_failures={} quote_points_saved={}", cyc, found, failed_any, saved);
        assert!(cyc > 200 && found > 20 && failed_any > 50 && saved > 100, "{} {} {} {}", cyc, found, failed_any, saved);
    }
    #[test] fn layout_table_assigns_layouts_and_the_engine_decodes_a_non_standard_layout_exactly() {
        let base = 0x7777_0000_0000u64;
        let (up, lp, _) = lay_files(&|us, es, ch| table(us, es, ch, alt_layout(base), false));
        let u = Universe::load_file_full(&up, None, Some(&lp)).unwrap(); let v3i = u.pools.iter().position(|p| p.kind == Kind::V3).unwrap(); let p = &u.pools[v3i];
        assert_eq!(p.layout_id.as_deref(), Some("alt")); assert_eq!(p.layout.unwrap().liq_shift, 48); assert!(u.layout_info.as_ref().unwrap()["sha256"].as_str().unwrap().len() == 64); assert_eq!(u.start_record("x")["layouts"]["loaded_v3_by_layout"]["alt"], json!(1));
        // a book written in THAT layout decodes exactly: price slot, liquidity at bit 48, ticks, bitmap
        let mut c = MockChain::default(); let l = p.layout.unwrap(); set_v3_with(&mut c, p.addr, 123, 5_000_000_000u128, &[(-1000, 7), (1000, -7)], p.tick_spacing, &l);
        let mut cache = vec![None; u.pools.len()]; let (reads, st) = refresh(&u, &mut c, &[v3i], &mut cache, &ReadCfg::default()); assert!(st.failed.is_empty(), "{:?}", st.failed);
        let r = &reads[0]; assert_eq!(r.tick, Some(123)); assert_eq!(r.liquidity, Some(U256::from(5_000_000_000u128))); assert_eq!(r.win.as_ref().unwrap().ticks.get(&1000), Some(&-7)); assert_eq!(r.sqrt, Some(sqrt_at(123)));
        // the SAME book read through the standard layout must NOT decode (different slots) - there is no default
        let mut std_pool = u.pools[v3i].clone(); std_pool.layout = Some(LayoutSpec::std()); let mut u2 = u.clone(); u2.pools[v3i] = std_pool; let mut cache2 = vec![None; u2.pools.len()];
        let (reads2, st2) = refresh(&u2, &mut c, &[v3i], &mut cache2, &ReadCfg::default()); assert!(reads2.is_empty() && st2.failed.len() == 1 && st2.failed[0].1.starts_with("pool_uninitialized"), "{:?}", st2.failed);
    }
    #[test] fn pools_of_unknown_layout_are_not_loaded_and_never_decoded_with_a_default() {
        // LAYOUT_UNKNOWN entry -> pool excluded + counted
        let (up, lp, _) = lay_files(&|us, es, ch| table(us, es, ch, alt_layout(100), true));
        let u = Universe::load_file_full(&up, None, Some(&lp)).unwrap(); assert_eq!(u.n_by_kind(), (2, 0, 0)); assert_eq!(u.skipped.get("layout_unknown:ALGEBRA_STYLE_test"), Some(&1), "{:?}", u.skipped);
        // code hash not in the table
        let (up, lp, _) = lay_files(&|us, es, _| table(us, es, &"ab".repeat(32), alt_layout(100), false));
        let u = Universe::load_file_full(&up, None, Some(&lp)).unwrap(); assert_eq!(u.n_by_kind().1, 0); assert_eq!(u.skipped.get("layout_not_in_table"), Some(&1));
        // R2 registry without a table refuses (no default layout exists for it)
        let (up, _, _) = lay_files(&|us, es, ch| table(us, es, ch, alt_layout(100), false)); assert!(Universe::load_file_full(&up, None, None).unwrap_err().contains("r2_layout_table_required"));
        // a V3 pool that somehow has no layout gets NO state (fail closed), it is never read with slot 0/4/5/6
        let u = Universe::load_file(&up).unwrap(); let v3i = u.pools.iter().position(|p| p.kind == Kind::V3).unwrap(); assert!(u.pools[v3i].layout.is_none());
        let mut c = MockChain::default(); set_v3(&mut c, u.pools[v3i].addr, 5, 1000, &[], u.pools[v3i].tick_spacing); let mut cache = vec![None; u.pools.len()]; let (reads, st) = refresh(&u, &mut c, &[v3i], &mut cache, &ReadCfg::default());
        assert!(reads.is_empty() && st.failed.len() == 1 && st.failed[0].1.starts_with("layout_missing"), "{:?}", st.failed);
    }
    #[test] fn a_misdecoded_slot0_is_rejected_by_the_sqrt_tick_consistency_guard() {
        // the exact v3.1b failure: a factory ADDRESS sits in the slot the engine believes is slot0 => sqrt = the address, tick bits 0 => must be rejected, not quoted
        let (u, mut c) = small_universe(); let mut cache = vec![None; u.pools.len()]; let addr = u.pools[0].addr;
        c.st.insert((addr, U256::ZERO), U256::from_be_slice(&[0x54, 0x81, 0x86, 0x4d, 0xdd, 0x46, 0xd2, 0xa7, 0x98, 0xdf, 0x09, 0x25, 0xc2, 0x3b, 0x78, 0x46, 0xe7, 0x76, 0xe5, 0xe3]));
        let (reads, st) = refresh(&u, &mut c, &[0], &mut cache, &ReadCfg::default()); assert!(reads.is_empty() && st.failed.len() == 1 && st.failed[0].1.starts_with("slot0_tick_inconsistent_with_sqrt") || st.failed[0].1.starts_with("slot0_sqrt_out_of_range"), "{:?}", st.failed);
    }
    #[test] fn layout_table_is_bound_to_the_registry_and_the_evidence_by_sha256() {
        let (up, lp, _) = lay_files(&|us, es, ch| table(us, es, ch, alt_layout(100), false));
        let good: Value = serde_json::from_slice(&std::fs::read(&lp).unwrap()).unwrap();
        let mut try_t = |m: &dyn Fn(&mut Value)| -> String { let mut t = good.clone(); m(&mut t); std::fs::write(&lp, serde_json::to_vec(&t).unwrap()).unwrap(); Universe::load_file_full(&up, None, Some(&lp)).err().unwrap_or_default() };
        assert!(try_t(&|t| t["universe_sha256"] = json!("00".repeat(32))).contains("universe_sha256_mismatch"));
        assert!(try_t(&|t| t["evidence_sha256"] = json!("00".repeat(32))).contains("evidence_sha256_mismatch"));
        assert!(try_t(&|t| t["schema"] = json!("other")).contains("schema"));
        assert!(try_t(&|t| t["layouts"]["alt"]["tick_info"] = json!("algebra")).contains("tick_info_format_unsupported"));
        let ch = good["by_code_hash"].as_object().unwrap().keys().next().unwrap().clone();
        std::fs::write(&lp, serde_json::to_vec(&{ let mut t = good.clone(); t["by_code_hash"][&ch]["factory"] = json!(hx(&a(0x99))); t }).unwrap()).unwrap();
        let u = Universe::load_file_full(&up, None, Some(&lp)).unwrap(); assert_eq!(u.skipped.get("layout_factory_mismatch"), Some(&1));
        let mut t = good.clone(); t["excluded_pools"] = json!({ hx(&a(0x31)): "acceptance_mismatch" }); std::fs::write(&lp, serde_json::to_vec(&t).unwrap()).unwrap();
        let u = Universe::load_file_full(&up, None, Some(&lp)).unwrap(); assert_eq!(u.skipped.get("layout_pool_excluded_by_acceptance:acceptance_mismatch"), Some(&1));
        // the g2-universe-v1 format must not be given a table
        let (d, _) = (synth_universe(8, 1, false), 0); let dir = std::env::temp_dir().join(format!("g2lay2-{}-{}", std::process::id(), crate::g2_live::mono_ns())); std::fs::create_dir(&dir).unwrap(); std::fs::write(dir.join("u.json"), serde_json::to_vec(&d.universe).unwrap()).unwrap();
        assert!(Universe::load_file_full(&dir.join("u.json"), None, Some(&lp)).unwrap_err().contains("only_valid_for_rh_pool_universe_v1"));
    }
    /// REAL registry (set G2_REAL_UNIVERSE=/path/universe.json, evidence.jsonl next to it): load + scale numbers with synthetic prices on the real topology
    #[test] fn real_registry_scale_offline() {
        let Ok(path) = std::env::var("G2_REAL_UNIVERSE") else { eprintln!("G2_REAL_UNIVERSE not set: skipped"); return };
        use rh_discovery::{DiscoveryEngine, DiscoveryService, SearchInput, SearchLimits};
        let rss = || std::fs::read_to_string("/proc/self/statm").ok().and_then(|s| s.split_whitespace().nth(1).and_then(|x| x.parse::<u64>().ok())).unwrap_or(0) * 4;
        let rss0 = rss(); let t = std::time::Instant::now(); let lay = std::env::var("G2_REAL_LAYOUTS").ok(); let u = Universe::load_file_full(std::path::Path::new(&path), None, lay.as_deref().map(std::path::Path::new)).unwrap(); let load_ms = t.elapsed().as_millis(); let n = u.pools.len();
        eprintln!("REAL load: pools={} {:?} skipped={:?} load_ms={} weth_pools={} eligible_true={} zero_fee_v2={} anchor={:?} evidence={}", n, u.n_by_kind(), u.skipped, load_ms, u.weth_pools(), u.pools.iter().filter(|p| p.eligible).count(), u.v2_zero_fee_pools, u.anchor_block, u.evidence_file.as_ref().unwrap());
        let excluded: u64 = u.skipped.values().sum(); assert_eq!(n as u64 + excluded, 299, "every one of the 299 supported pools is either loaded or counted as excluded: {:?}", u.skipped); assert_eq!(u.n_by_kind().0, 33); assert_eq!(u.n_by_kind().2, 0); if lay.is_none() { assert_eq!(excluded, 0); assert_eq!(u.n_by_kind(), (33, 266, 0)); }
        let fx = |s: &str| { let b = hex::decode(&s[2..]).unwrap(); let mut x = [0u8; 20]; x.copy_from_slice(&b); x };
        let mut c = synth_chain_for(&u, &[fx(FIXTURE_V3), fx(FIXTURE_V2)]); for p in &u.pools { if p.addr == fx(FIXTURE_V3) || p.addr == fx(FIXTURE_V2) { /* fixture pools: give them a synthetic book too for this offline run */ } }
        let c2 = synth_chain_for(&u, &[]); c.st.extend(c2.st);
        let mut cache = vec![None; n]; let all: Vec<usize> = (0..n).collect(); let t = std::time::Instant::now(); let (reads, st) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); let cold_us = t.elapsed().as_micros();
        eprintln!("REAL warm-up: pools_read_ok={} failed={} rounds={} items={} per_round={:?} ticks={} elapsed_us={} (mock source, in-process) max_chunk_if_sharded<=256: chunks={:?}", reads.len(), st.failed.len(), st.rounds, st.items, st.per_round_items, st.ticks_total, cold_us, st.per_round_items.iter().map(|i| (*i as usize + 255) / 256).collect::<Vec<_>>());
        let mut us = UniState::new(n); us.apply(&u, &reads, &st, 1); c.rounds = 0; let t = std::time::Instant::now(); let (_, st2) = refresh(&u, &mut c, &all, &mut cache, &ReadCfg::default()); let warm_us = t.elapsed().as_micros();
        eprintln!("REAL steady refresh: rounds={} items={} elapsed_us={}", st2.rounds, st2.items, warm_us);
        let svc = DiscoveryService::new(u.build_graph(1).unwrap()); let mut input = SearchInput::default(); input.v2_fee_table = Some(u.fee_table(V2FeeTable::new())); input.word_boundary_steps = true; input.pool_states = us.states.clone(); input.tick_windows = us.windows.clone(); input.epoch = 1; input.chain_head_block = 1;
        let mut lim = SearchLimits::default(); lim.max_touched_pools = n.max(64); lim.max_quote_points = 400;
        let (mut dur, mut cyc, mut pre, mut trunc, mut deadline, mut cands, mut with_cand, mut quoted) = (Vec::new(), Vec::new(), Vec::new(), 0u64, 0u64, 0u64, 0u64, Vec::new());
        for _ in 0..3 { for i in 0..n { input.touched_pools = vec![u.pools[i].id]; let r = svc.search(&input, &lim); dur.push(r.stats.duration_micros); cyc.push(r.stats.cycles_enumerated as u64); pre.push(r.stats.cycles_prefiltered as u64); quoted.push(r.stats.cycles_quoted as u64); if r.stats.truncated { trunc += 1; } if r.stats.deadline_hit { deadline += 1; } cands += r.candidates.len() as u64; if !r.candidates.is_empty() { with_cand += 1; } } }
        input.touched_pools = u.pools.iter().map(|p| p.id).collect(); let rall = svc.search(&input, &lim);
        let rss1 = rss();
        eprintln!("REAL search (single touched pool, n={}): p50={}us p90={}us p99={}us max={}us | cycles_enumerated p50={} p99={} max={} | prefiltered p50={} | quoted p50={} | truncated={} deadline_hit={} candidates_total={} searches_with_candidate={} | all-touched: dur={}us cycles={} truncated={} status={:?} | RSS before_load={}KB after_scale={}KB",
            dur.len(), pct(&mut dur.clone(), 0.5), pct(&mut dur.clone(), 0.9), pct(&mut dur.clone(), 0.99), dur.iter().max().unwrap(), pct(&mut cyc.clone(), 0.5), pct(&mut cyc.clone(), 0.99), cyc.iter().max().unwrap(), pct(&mut pre.clone(), 0.5), pct(&mut quoted.clone(), 0.5), trunc, deadline, cands, with_cand, rall.stats.duration_micros, rall.stats.cycles_enumerated, rall.stats.truncated, rall.status, rss0, rss1);
        assert!(*dur.iter().max().unwrap() < 20_000 && rall.stats.cycles_enumerated <= lim.max_cycles_enumerated);
    }
}
