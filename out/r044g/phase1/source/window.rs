use std::collections::{BTreeMap, HashMap, HashSet};
use rh_core::amm_state::PoolState;
use rh_quote::tick_window::clamp_tick_window;
pub use rh_quote::LocalTickWindow;
use ruint::aliases::U256;
use tiny_keccak::{Hasher, Keccak};

use crate::rpc::{RpcClient, RpcError};

pub const V4_POOLS_BASE_SLOT: u64 = 6;
pub const V4_TICKS_OFFSET: u64 = 4;
pub const V4_TICK_BITMAP_OFFSET: u64 = 5;
pub const PIPS_DENOMINATOR_V3: u32 = 1_000_000;
pub const MULTICALL3_ADDRESS: &str = "0xcA11bde05977b3631167028862bE2a173976CA11";

pub const SEL_SLOT0: &str = "0x3850c7bd";
pub const SEL_LIQUIDITY: &str = "0x1a686502";
pub const SEL_TICK_BITMAP: &str = "0x5339c296";
pub const SEL_TICKS: &str = "0xf30dba93";
pub const SEL_TICK_SPACING: &str = "0xd0c93a7c";
pub const SEL_FEE: &str = "0xddca3f43";
pub const SEL_EXTSLOAD: &str = "0x30999516";
pub const SEL_AGGREGATE3: &str = "0x82ad56cb";
pub const SEL_EXTSLOAD_ARRAY: &str = "0xdbd035ff";

pub const V3_MINT_TOPIC: &str =
    "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde";
pub const V3_BURN_TOPIC: &str =
    "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c";
pub const V4_MODIFY_LIQUIDITY_TOPIC: &str =
    "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec";

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum BootstrapMode {
    #[default]
    Batch,
    Legacy,
}

pub fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut keccak = Keccak::v256();
    keccak.update(data);
    let mut out = [0u8; 32];
    keccak.finalize(&mut out);
    out
}

pub fn canonical_pool_key(key: &str) -> String {
    let k = key.trim().to_lowercase();
    if k.is_empty() {
        return k;
    }
    if k.starts_with("0x") {
        k
    } else {
        format!("0x{k}")
    }
}

pub fn pinned_block_from_ref(block_ref: &str, current_block: Option<u64>) -> Option<u64> {
    if !block_ref.starts_with("0x") || block_ref.len() >= 66 {
        return None;
    }
    let n = u64::from_str_radix(block_ref.trim_start_matches("0x"), 16).ok()?;
    if n == 0 {
        return None;
    }
    let cur = current_block?;
    if n != cur {
        return None;
    }
    Some(n)
}

pub fn word_pos(tick_index: i32) -> (i32, usize) {
    let word = tick_index >> 8;
    let bit = (tick_index & 255) as usize;
    (word, bit)
}

pub fn to_signed_24(u: U256) -> i32 {
    let low = (u.as_limbs()[0] & 0x00ff_ffff) as i32;
    if low >= (1 << 23) {
        low - (1 << 24)
    } else {
        low
    }
}

pub fn to_signed_128(u: U256) -> i128 {
    let limbs = u.as_limbs();
    let low_128 = ((limbs[1] as u128) << 64) | (limbs[0] as u128);
    low_128 as i128
}

pub fn int256_word(val: i64) -> [u8; 32] {
    if val >= 0 {
        U256::from(val as u64).to_be_bytes()
    } else {
        U256::ZERO
            .wrapping_sub(U256::from((-val) as u64))
            .to_be_bytes()
    }
}

pub fn int256_hex_to_i32(hex_str: &str) -> Option<i32> {
    let clean = hex_str.trim_start_matches("0x");
    let u = U256::from_str_radix(clean, 16).ok()?;
    let low_24 = (u.as_limbs()[0] & 0x00ff_ffff) as i32;
    if low_24 >= (1 << 23) {
        Some(low_24 - (1 << 24))
    } else {
        Some(low_24)
    }
}

pub fn int256_hex_to_i128(hex_str: &str) -> Option<i128> {
    let clean = hex_str.trim_start_matches("0x");
    let u = U256::from_str_radix(clean, 16).ok()?;
    let half = U256::from(1) << 255;
    if u >= half {
        let neg = U256::ZERO.wrapping_sub(u);
        let limbs = neg.as_limbs();
        let low_128 = ((limbs[1] as u128) << 64) | (limbs[0] as u128);
        Some(-(low_128 as i128))
    } else {
        let limbs = u.as_limbs();
        let low_128 = ((limbs[1] as u128) << 64) | (limbs[0] as u128);
        Some(low_128 as i128)
    }
}

// ---------------------------------------------------------------------------
// ABI Codecs for Multicall3 and extsload(bytes32[])
// ---------------------------------------------------------------------------

pub fn encode_aggregate3(calls: &[(&str, &[u8])]) -> String {
    let n = calls.len();
    let mut elems: Vec<Vec<u8>> = Vec::with_capacity(n);
    for (target, cd) in calls {
        let tgt_hex = target.trim_start_matches("0x");
        let tgt_bytes = hex::decode(tgt_hex).unwrap_or_default();
        let mut padded_tgt = [0u8; 32];
        if tgt_bytes.len() <= 32 {
            padded_tgt[32 - tgt_bytes.len()..].copy_from_slice(&tgt_bytes);
        }
        let mut body = Vec::new();
        body.extend_from_slice(&padded_tgt);
        let mut allow_failure = [0u8; 32];
        allow_failure[31] = 1;
        body.extend_from_slice(&allow_failure);
        let mut cd_offset = [0u8; 32];
        cd_offset[31] = 0x60;
        body.extend_from_slice(&cd_offset);
        let mut cd_len_bytes = [0u8; 32];
        cd_len_bytes[24..32].copy_from_slice(&(cd.len() as u64).to_be_bytes());
        body.extend_from_slice(&cd_len_bytes);
        body.extend_from_slice(cd);
        let rem = (32 - (cd.len() % 32)) % 32;
        body.resize(body.len() + rem, 0);
        elems.push(body);
    }
    let mut offsets: Vec<usize> = Vec::with_capacity(n);
    let mut cur = 32 * n;
    for e in &elems {
        offsets.push(cur);
        cur += e.len();
    }
    let mut arr = Vec::new();
    let mut n_bytes = [0u8; 32];
    n_bytes[24..32].copy_from_slice(&(n as u64).to_be_bytes());
    arr.extend_from_slice(&n_bytes);
    for off in offsets {
        let mut off_bytes = [0u8; 32];
        off_bytes[24..32].copy_from_slice(&(off as u64).to_be_bytes());
        arr.extend_from_slice(&off_bytes);
    }
    for e in elems {
        arr.extend_from_slice(&e);
    }
    let mut prefix = [0u8; 32];
    prefix[31] = 0x20;
    let mut out = String::from(SEL_AGGREGATE3);
    out.push_str(&hex::encode(prefix));
    out.push_str(&hex::encode(arr));
    out
}

pub fn decode_aggregate3(result_hex: &str) -> Result<Vec<(bool, Vec<u8>)>, String> {
    let clean = result_hex.trim_start_matches("0x");
    let data = hex::decode(clean).map_err(|e| format!("non-hex multicall result: {e}"))?;
    let word = |off: usize| -> Result<usize, String> {
        if off + 32 > data.len() {
            return Err("multicall result truncated".to_string());
        }
        let mut b = [0u8; 8];
        b.copy_from_slice(&data[off + 24..off + 32]);
        Ok(u64::from_be_bytes(b) as usize)
    };
    let arr = word(0)?;
    let n = word(arr)?;
    if n > (1 << 20) {
        return Err("multicall result absurd length".to_string());
    }
    let base = arr + 32;
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let tup = base + word(base + 32 * i)?;
        let success = word(tup)? != 0;
        let rd_off = tup + word(tup + 32)?;
        let rd_len = word(rd_off)?;
        if rd_off + 32 + rd_len > data.len() {
            return Err("multicall result truncated (returnData)".to_string());
        }
        out.push((success, data[rd_off + 32..rd_off + 32 + rd_len].to_vec()));
    }
    Ok(out)
}

pub fn encode_extsload_array(slots: &[[u8; 32]]) -> String {
    let mut out = String::from(SEL_EXTSLOAD_ARRAY);
    let mut prefix = [0u8; 32];
    prefix[31] = 0x20;
    out.push_str(&hex::encode(prefix));
    let mut len_bytes = [0u8; 32];
    len_bytes[24..32].copy_from_slice(&(slots.len() as u64).to_be_bytes());
    out.push_str(&hex::encode(len_bytes));
    for s in slots {
        out.push_str(&hex::encode(s));
    }
    out
}

pub fn decode_bytes32_array(result_hex: &str) -> Result<Vec<[u8; 32]>, String> {
    let clean = result_hex.trim_start_matches("0x");
    let data = hex::decode(clean).map_err(|e| format!("non-hex extsload result: {e}"))?;
    if data.len() < 64 {
        return Err("extsload result truncated".to_string());
    }
    let word = |off: usize| -> Result<usize, String> {
        if off + 32 > data.len() {
            return Err("extsload result truncated".to_string());
        }
        let mut b = [0u8; 8];
        b.copy_from_slice(&data[off + 24..off + 32]);
        Ok(u64::from_be_bytes(b) as usize)
    };
    let off = word(0)?;
    let n = word(off)?;
    if n > (1 << 20) || off + 32 + 32 * n > data.len() {
        return Err("extsload result truncated (items)".to_string());
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let mut slot = [0u8; 32];
        slot.copy_from_slice(&data[off + 32 + 32 * i..off + 64 + 32 * i]);
        out.push(slot);
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// LocalWindow: holds LocalTickWindow plus mutable event tracking fields
// ---------------------------------------------------------------------------

/// Ledger event IDs share immutable contents across quote frames; mutation is COW.
#[derive(Clone,Default)]
pub struct SharedEventIds(std::sync::Arc<HashSet<(u64,i64)>>);
impl std::ops::Deref for SharedEventIds {type Target=HashSet<(u64,i64)>;fn deref(&self)->&Self::Target{&self.0}}
impl std::ops::DerefMut for SharedEventIds {fn deref_mut(&mut self)->&mut Self::Target{std::sync::Arc::make_mut(&mut self.0)}}
impl std::fmt::Debug for SharedEventIds {fn fmt(&self,f:&mut std::fmt::Formatter<'_>)->std::fmt::Result{self.0.fmt(f)}}
impl PartialEq for SharedEventIds {fn eq(&self,other:&Self)->bool{std::sync::Arc::ptr_eq(&self.0,&other.0)||self.0==other.0}}
impl Eq for SharedEventIds {}

#[derive(Clone, Debug, PartialEq)]
pub struct LocalWindow {
    pub window: LocalTickWindow,
    pub applied_event_ids: SharedEventIds,
    pub refresh_jitter: f64,
    /// Highest canonical block whose complete filtered event set has been applied to this window.
    /// This is runtime proof metadata; a pinned snapshot alone does not establish later coverage.
    pub covered_through_block: Option<u64>,
    /// Sticky proof bit: a failed ledger replay remains invalid until a trusted resync installs
    /// a new snapshot and full event coverage is replayed successfully.
    pub coverage_valid: bool,
    /// (block, logIndex) of the last applied Ramses FeeAdjustment event (Python `last_fee_event_id`).
    pub last_fee_event_id: Option<(u64, u64)>,
}

impl LocalWindow {
    pub fn new(window: LocalTickWindow) -> Self {
        Self {
            window,
            applied_event_ids: SharedEventIds::default(),
            refresh_jitter: 1.0,
            covered_through_block: None,
            coverage_valid: false,
            last_fee_event_id: None,
        }
    }

    pub fn to_quote_window(&self) -> LocalTickWindow {
        self.window.clone()
    }

    pub fn quote_window(&self) -> &LocalTickWindow {
        &self.window
    }
}

// ---------------------------------------------------------------------------
// Decoded Liquidity Logs
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum V3LiquidityKind {
    Mint,
    Burn,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DecodedV3LiquidityLog {
    pub kind: V3LiquidityKind,
    pub pool: String,
    pub tick_lower: i32,
    pub tick_upper: i32,
    pub amount: u128,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DecodedV4LiquidityLog {
    pub pool_id: String,
    pub tick_lower: i32,
    pub tick_upper: i32,
    pub liquidity_delta: i128,
}

// ---------------------------------------------------------------------------
// LocalStateStore
// ---------------------------------------------------------------------------

pub struct LocalStateStore {
    pub windows: HashMap<String, LocalWindow>,
    pub refresh_interval_seconds: f64,
    pub half_width_words: i32,
    pub bootstrap_mode: BootstrapMode,
    pub multicall_max_subcalls: usize,
    pub read_v3_fee: bool,
    pub strict_pinned: bool,
    pub bootstrap_calls: u64,
    pub multicall_subcalls: u64,
    pub multicall_subcall_failures: u64,
    pub multicall_rpc_failures: u64,
    pub batch_decode_errors: u64,
    pub last_batch_decode_error: String,
    pub mint_burn_applied: u64,
    pub mint_burn_skipped_stale_block: u64,
    pub mint_burn_skipped_duplicate: u64,
    pub mint_burn_skipped_unpinned: u64,
    pub mint_burn_skipped_no_block: u64,
    pub mint_burn_liquidity_already_in_state: u64,
    pub phantom_ticks_excluded: u64,
}

impl Default for LocalStateStore {
    fn default() -> Self {
        Self::new(300.0, 8, BootstrapMode::Batch, 256, false)
    }
}

impl LocalStateStore {
    pub fn new(
        refresh_interval_seconds: f64,
        half_width_words: i32,
        bootstrap_mode: BootstrapMode,
        multicall_max_subcalls: usize,
        read_v3_fee: bool,
    ) -> Self {
        Self {
            windows: HashMap::new(),
            refresh_interval_seconds,
            half_width_words,
            bootstrap_mode,
            multicall_max_subcalls: multicall_max_subcalls.max(1),
            read_v3_fee,
            strict_pinned: false,
            bootstrap_calls: 0,
            multicall_subcalls: 0,
            multicall_subcall_failures: 0,
            multicall_rpc_failures: 0,
            batch_decode_errors: 0,
            last_batch_decode_error: String::new(),
            mint_burn_applied: 0,
            mint_burn_skipped_stale_block: 0,
            mint_burn_skipped_duplicate: 0,
            mint_burn_skipped_unpinned: 0,
            mint_burn_skipped_no_block: 0,
            mint_burn_liquidity_already_in_state: 0,
            phantom_ticks_excluded: 0,
        }
    }

    /// Check whether a window needs refresh due to window age, uninitialized state,
    /// or current tick wandering outside [min_observed_tick, max_observed_tick].
    pub fn needs_refresh(
        &self,
        pool_key: &str,
        current_tick: Option<i32>,
        refresh_interval_seconds: Option<f64>,
        now_monotonic_ns: u64,
    ) -> bool {
        let win = match self.windows.get(&canonical_pool_key(pool_key)) {
            Some(w) => w,
            None => return true,
        };
        if !win.window.initialized {
            return true;
        }
        let last_refresh = match win.window.last_refresh_monotonic_ns {
            Some(t) => t,
            None => return true,
        };
        if let Some(tick) = current_tick {
            if tick < win.window.min_observed_tick || tick > win.window.max_observed_tick {
                return true;
            }
        }
        let interval = refresh_interval_seconds.unwrap_or(self.refresh_interval_seconds);
        let age_s = if now_monotonic_ns >= last_refresh {
            (now_monotonic_ns - last_refresh) as f64 / 1e9
        } else {
            0.0
        };
        age_s >= interval * win.refresh_jitter
    }

    // ---- Bootstrap V3 ----

    pub fn init_v3_window<R: RpcClient>(
        &mut self,
        client: &mut R,
        pool_addr: &str,
        tick_spacing: Option<i32>,
        fee_pips: u32,
        block_ref: &str,
        current_block: Option<u64>,
        read_fee: Option<bool>,
        now_monotonic_ns: u64,
    ) -> Result<LocalTickWindow, RpcError> {
        let pool_addr = canonical_pool_key(pool_addr);
        let start_calls = self.bootstrap_calls;
        let pinned_block = pinned_block_from_ref(block_ref, current_block);
        let do_read_fee = read_fee.unwrap_or(self.read_v3_fee);

        if self.bootstrap_mode == BootstrapMode::Batch {
            self.init_v3_window_batch(
                client,
                &pool_addr,
                tick_spacing,
                fee_pips,
                block_ref,
                current_block,
                pinned_block,
                do_read_fee,
                start_calls,
                now_monotonic_ns,
            )
        } else {
            self.init_v3_window_legacy(
                client,
                &pool_addr,
                tick_spacing,
                fee_pips,
                block_ref,
                current_block,
                pinned_block,
                start_calls,
                now_monotonic_ns,
            )
        }
    }

    fn init_v3_window_batch<R: RpcClient>(
        &mut self,
        client: &mut R,
        pool_addr: &str,
        mut tick_spacing: Option<i32>,
        fee_pips: u32,
        block_ref: &str,
        current_block: Option<u64>,
        pinned_block: Option<u64>,
        do_read_fee: bool,
        start_calls: u64,
        now_monotonic_ns: u64,
    ) -> Result<LocalTickWindow, RpcError> {
        let fail = |store: &mut Self, reason: &str, ts: i32| -> LocalTickWindow {
            let win = LocalTickWindow {
                tick_spacing: ts,
                fee_pips,
                initialized: false,
                init_reason: reason.to_string(),
                bootstrap_calls: store.bootstrap_calls - start_calls,
                pinned_block,
                onchain_fee_attempted: do_read_fee,
                ..Default::default()
            };
            store
                .windows
                .insert(pool_addr.to_string(), LocalWindow::new(win.clone()));
            win
        };

        // Step 1: tickSpacing (if None) + slot0 + liquidity + fee (if do_read_fee)
        let sel_ts = hex::decode(SEL_TICK_SPACING.trim_start_matches("0x")).unwrap();
        let sel_s0 = hex::decode(SEL_SLOT0.trim_start_matches("0x")).unwrap();
        let sel_liq = hex::decode(SEL_LIQUIDITY.trim_start_matches("0x")).unwrap();
        let sel_fee = hex::decode(SEL_FEE.trim_start_matches("0x")).unwrap();

        let mut calls1: Vec<(&str, &[u8])> = Vec::new();
        if tick_spacing.is_none() {
            calls1.push((pool_addr, &sel_ts));
        }
        calls1.push((pool_addr, &sel_s0));
        calls1.push((pool_addr, &sel_liq));
        if do_read_fee {
            calls1.push((pool_addr, &sel_fee));
        }

        let cd1 = encode_aggregate3(&calls1);
        let params1 = [
            serde_json::json!({ "to": MULTICALL3_ADDRESS, "data": cd1 }),
            serde_json::json!(block_ref),
        ];
        self.bootstrap_calls += 1;
        self.multicall_subcalls += calls1.len() as u64;

        let (res1_hex, err1) = client.call_raw("eth_call", &params1)?;
        let res1_data = match res1_hex {
            Some(h) => match decode_aggregate3(&h) {
                Ok(r) if r.len() == calls1.len() => r,
                Ok(_) => {
                    self.multicall_rpc_failures += 1;
                    let msg = if tick_spacing.is_none() {
                        "TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR"
                    } else {
                        "SLOT0_CALL_FAILED: BATCH_DECODE_ERROR"
                    };
                    return Ok(fail(self, msg, tick_spacing.unwrap_or(1)));
                }
                Err(e) => {
                    self.multicall_rpc_failures += 1;
                    self.batch_decode_errors += 1;
                    self.last_batch_decode_error = e;
                    let msg = if tick_spacing.is_none() {
                        "TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR"
                    } else {
                        "SLOT0_CALL_FAILED: BATCH_DECODE_ERROR"
                    };
                    return Ok(fail(self, msg, tick_spacing.unwrap_or(1)));
                }
            },
            None => {
                self.multicall_rpc_failures += 1;
                let reason = if tick_spacing.is_none() {
                    format!(
                        "TICKSPACING_CALL_FAILED: {}",
                        err1.clone().unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                    )
                } else {
                    format!(
                        "SLOT0_CALL_FAILED: {}",
                        err1.clone().unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                    )
                };
                return Ok(fail(self, &reason, tick_spacing.unwrap_or(1)));
            }
        };

        // Fee decoding (best effort)
        let mut onchain_fee = None;
        if do_read_fee {
            let fee_idx = if tick_spacing.is_none() { 3 } else { 2 };
            let (fee_ok, fee_rd) = &res1_data[fee_idx];
            if *fee_ok && fee_rd.len() >= 32 {
                let fv = U256::from_be_slice(&fee_rd[0..32]);
                if fv < U256::from(PIPS_DENOMINATOR_V3) {
                    onchain_fee = Some(fv.as_limbs()[0] as u32);
                }
            }
        }

        let mut k = 0;
        if tick_spacing.is_none() {
            let (ts_ok, ts_rd) = &res1_data[0];
            k = 1;
            if !ts_ok || ts_rd.is_empty() {
                return Ok(fail(
                    self,
                    "TICKSPACING_CALL_FAILED: MULTICALL_SUBCALL_FAILED",
                    1,
                ));
            }
            if ts_rd.len() < 32 {
                return Ok(fail(self, "TICKSPACING_CALL_FAILED", 1));
            }
            tick_spacing = Some(to_signed_24(U256::from_be_slice(&ts_rd[0..32])));
        }
        let ts = tick_spacing.unwrap_or(1);

        let (s0_ok, s0_rd) = &res1_data[k];
        if !s0_ok || s0_rd.len() < 64 {
            let r = if !s0_ok {
                "SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
            } else {
                "SLOT0_CALL_FAILED"
            };
            return Ok(fail(self, r, ts));
        }
        let sqrt_price_x96 = U256::from_be_slice(&s0_rd[0..32]);
        let tick = to_signed_24(U256::from_be_slice(&s0_rd[32..64]));

        let (liq_ok, liq_rd) = &res1_data[k + 1];
        if !liq_ok || liq_rd.len() < 32 {
            return Ok(fail(self, "SLOT0_CALL_FAILED: LIQUIDITY_SUBCALL_FAILED", ts));
        }
        let liquidity = U256::from_be_slice(&liq_rd[0..32]);

        // Scan bitmap (batch)
        let tick_index = if ts != 0 { tick.div_euclid(ts) } else { tick };
        let (center_word, _) = word_pos(tick_index);
        let lo_word = center_word - self.half_width_words;
        let hi_word = center_word + self.half_width_words;
        let min_observed = lo_word * 256 * ts;
        let max_observed = (hi_word * 256 + 255) * ts;
        let (min_observed, max_observed) = clamp_tick_window(min_observed, max_observed, ts);

        let words: Vec<i32> = (lo_word..=hi_word).collect();
        let sel_bm = hex::decode(SEL_TICK_BITMAP.trim_start_matches("0x")).unwrap();
        let calls2_data: Vec<Vec<u8>> = words
            .iter()
            .map(|&w| {
                let mut cd = sel_bm.clone();
                cd.extend_from_slice(&int256_word(w as i64));
                cd
            })
            .collect();
        let calls2: Vec<(&str, &[u8])> = calls2_data.iter().map(|c| (pool_addr, c.as_slice())).collect();

        // Step 2 (tick bitmap words). Python `_batched_requests` sends EVERY chunk first and only
        // stops early when a chunk fails as a whole; per-sub-call failures are examined after all
        // chunks were fetched (so later chunks' RPC calls are still issued).
        let step = self.multicall_max_subcalls;
        let mut scan_err: Option<String> = None;
        let mut all_r2: Vec<(bool, Vec<u8>)> = Vec::with_capacity(calls2.len());
        for chunk in calls2.chunks(step) {
            let cd2 = encode_aggregate3(chunk);
            let p2 = [
                serde_json::json!({ "to": MULTICALL3_ADDRESS, "data": cd2 }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            self.multicall_subcalls += chunk.len() as u64;
            let (r2_hex, err2) = client.call_raw("eth_call", &p2)?;
            match r2_hex {
                Some(h) => match decode_aggregate3(&h) {
                    Ok(r) if r.len() == chunk.len() => all_r2.extend(r),
                    Ok(_) => {
                        self.multicall_rpc_failures += 1;
                        self.batch_decode_errors += 1;
                        scan_err = Some("TICK_BITMAP_CALL_FAILED: BATCH_DECODE_ERROR".to_string());
                        break;
                    }
                    Err(e) => {
                        self.multicall_rpc_failures += 1;
                        self.batch_decode_errors += 1;
                        self.last_batch_decode_error = e;
                        scan_err = Some("TICK_BITMAP_CALL_FAILED: BATCH_DECODE_ERROR".to_string());
                        break;
                    }
                },
                None => {
                    self.multicall_rpc_failures += 1;
                    scan_err = Some(format!(
                        "TICK_BITMAP_CALL_FAILED: {}",
                        err2.unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                    ));
                    break;
                }
            }
        }
        let mut initialized_indices = Vec::new();
        if scan_err.is_none() {
            for (ok, rd) in &all_r2 {
                if !ok {
                    scan_err = Some("TICK_BITMAP_CALL_FAILED: MULTICALL_SUBCALL_FAILED".to_string());
                    break;
                }
                if rd.len() < 32 {
                    scan_err = Some("TICK_BITMAP_CALL_FAILED: SUBCALL_SHORT_RETURNDATA".to_string());
                    break;
                }
            }
        }
        if scan_err.is_none() {
            for (&w, (_ok, rd)) in words.iter().zip(all_r2.iter()) {
                let bitmap = U256::from_be_slice(&rd[0..32]);
                if bitmap != U256::ZERO {
                    for bit in 0..256 {
                        if ((bitmap >> bit) & U256::from(1)) == U256::from(1) {
                            initialized_indices.push(w * 256 + bit);
                        }
                    }
                }
            }
        }

        // Step 3 (ticks()), same fetch-all-then-validate order.
        let mut ticks = BTreeMap::new();
        let mut phantom_count = 0;
        if scan_err.is_none() && !initialized_indices.is_empty() {
            let raw_ticks: Vec<i32> = initialized_indices.iter().map(|&idx| idx * ts).collect();
            let sel_ticks = hex::decode(SEL_TICKS.trim_start_matches("0x")).unwrap();
            let calls3_data: Vec<Vec<u8>> = raw_ticks
                .iter()
                .map(|&rt| {
                    let mut cd = sel_ticks.clone();
                    cd.extend_from_slice(&int256_word(rt as i64));
                    cd
                })
                .collect();
            let calls3: Vec<(&str, &[u8])> =
                calls3_data.iter().map(|c| (pool_addr, c.as_slice())).collect();

            let mut all_r3: Vec<(bool, Vec<u8>)> = Vec::with_capacity(calls3.len());
            for chunk in calls3.chunks(step) {
                let cd3 = encode_aggregate3(chunk);
                let p3 = [
                    serde_json::json!({ "to": MULTICALL3_ADDRESS, "data": cd3 }),
                    serde_json::json!(block_ref),
                ];
                self.bootstrap_calls += 1;
                self.multicall_subcalls += chunk.len() as u64;
                let (r3_hex, err3) = client.call_raw("eth_call", &p3)?;
                match r3_hex {
                    Some(h) => match decode_aggregate3(&h) {
                        Ok(r) if r.len() == chunk.len() => all_r3.extend(r),
                        Ok(_) => {
                            self.multicall_rpc_failures += 1;
                            self.batch_decode_errors += 1;
                            scan_err = Some("TICKS_CALL_FAILED: BATCH_DECODE_ERROR".to_string());
                            break;
                        }
                        Err(e) => {
                            self.multicall_rpc_failures += 1;
                            self.batch_decode_errors += 1;
                            self.last_batch_decode_error = e;
                            scan_err = Some("TICKS_CALL_FAILED: BATCH_DECODE_ERROR".to_string());
                            break;
                        }
                    },
                    None => {
                        self.multicall_rpc_failures += 1;
                        scan_err = Some(format!(
                            "TICKS_CALL_FAILED: {}",
                            err3.unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                        ));
                        break;
                    }
                }
            }
            if scan_err.is_none() {
                for (ok, rd) in &all_r3 {
                    if !ok {
                        scan_err = Some("TICKS_CALL_FAILED: MULTICALL_SUBCALL_FAILED".to_string());
                        break;
                    }
                    if rd.len() < 64 {
                        scan_err = Some("TICKS_CALL_FAILED: SUBCALL_SHORT_RETURNDATA".to_string());
                        break;
                    }
                }
            }
            if scan_err.is_none() {
                for (&rt, (_ok, rd)) in raw_ticks.iter().zip(all_r3.iter()) {
                    let liquidity_gross = U256::from_be_slice(&rd[0..32]);
                    let liquidity_net = to_signed_128(U256::from_be_slice(&rd[32..64]));
                    if liquidity_gross == U256::ZERO {
                        phantom_count += 1;
                        continue;
                    }
                    ticks.insert(rt, liquidity_net);
                }
            }
        }

        self.phantom_ticks_excluded += phantom_count;
        let mut initialized = true;
        let mut init_reason = "OK".to_string();
        if let Some(err) = scan_err {
            initialized = false;
            init_reason = err;
        } else if phantom_count > 0 {
            initialized = false;
            init_reason = format!("TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)");
        }

        let win = LocalTickWindow {
            ticks: ticks.into(),
            min_observed_tick: min_observed,
            max_observed_tick: max_observed,
            tick_spacing: ts,
            fee_pips,
            initialized,
            last_refresh_block: current_block,
            last_refresh_monotonic_ns: Some(now_monotonic_ns),
            init_reason,
            sqrt_price_x96: Some(sqrt_price_x96),
            tick: Some(tick),
            liquidity: Some(liquidity),
            bootstrap_calls: self.bootstrap_calls - start_calls,
            pinned_block,
            applied_event_max_block: 0,
            v4_protocol_fee: None,
            v4_lp_fee: None,
            onchain_fee_pips: onchain_fee,
            onchain_fee_margin_pips: 0,
            onchain_fee_attempted: do_read_fee,
            onchain_fee_required: false,
            fee_last_confirmed_monotonic_ns: if onchain_fee.is_some() {
                Some(now_monotonic_ns)
            } else {
                None
            },
            fee_source: "onchain_fee()".to_string(),
            revision: 0,
        };
        self.windows
            .insert(pool_addr.to_string(), LocalWindow::new(win.clone()));
        Ok(win)
    }

    fn init_v3_window_legacy<R: RpcClient>(
        &mut self,
        client: &mut R,
        pool_addr: &str,
        mut tick_spacing: Option<i32>,
        fee_pips: u32,
        block_ref: &str,
        current_block: Option<u64>,
        pinned_block: Option<u64>,
        start_calls: u64,
        now_monotonic_ns: u64,
    ) -> Result<LocalTickWindow, RpcError> {
        let fail = |store: &mut Self, reason: &str, ts: i32| -> LocalTickWindow {
            let win = LocalTickWindow {
                tick_spacing: ts,
                fee_pips,
                initialized: false,
                init_reason: reason.to_string(),
                bootstrap_calls: store.bootstrap_calls - start_calls,
                pinned_block,
                ..Default::default()
            };
            store
                .windows
                .insert(pool_addr.to_string(), LocalWindow::new(win.clone()));
            win
        };

        if tick_spacing.is_none() {
            let p_ts = [
                serde_json::json!({ "to": pool_addr, "data": SEL_TICK_SPACING }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            let (ts_raw, ts_err) = client.call_raw("eth_call", &p_ts)?;
            if ts_raw.is_none() {
                let reason = format!(
                    "TICKSPACING_CALL_FAILED{}",
                    ts_err.as_ref().map(|e| format!(": {e}")).unwrap_or_default()
                );
                return Ok(fail(self, &reason, 1));
            }
            let u = U256::from_str_radix(ts_raw.unwrap().trim_start_matches("0x"), 16)
                .unwrap_or_default();
            tick_spacing = Some(to_signed_24(u));
        }
        let ts = tick_spacing.unwrap_or(1);

        let p_s0 = [
            serde_json::json!({ "to": pool_addr, "data": SEL_SLOT0 }),
            serde_json::json!(block_ref),
        ];
        self.bootstrap_calls += 1;
        let (s0_raw, s0_err) = client.call_raw("eth_call", &p_s0)?;
        if s0_raw.is_none() || s0_raw.as_ref().unwrap().len() < 2 + 64 {
            let reason = format!(
                "SLOT0_CALL_FAILED{}",
                s0_err.as_ref().map(|e| format!(": {e}")).unwrap_or_default()
            );
            return Ok(fail(self, &reason, ts));
        }
        let s0_bytes = hex::decode(s0_raw.unwrap().trim_start_matches("0x")).unwrap_or_default();
        let sqrt_price_x96 = U256::from_be_slice(&s0_bytes[0..32]);
        let tick = to_signed_24(U256::from_be_slice(&s0_bytes[32..64]));

        let p_liq = [
            serde_json::json!({ "to": pool_addr, "data": SEL_LIQUIDITY }),
            serde_json::json!(block_ref),
        ];
        self.bootstrap_calls += 1;
        let (liq_raw, _) = client.call_raw("eth_call", &p_liq)?;
        let liquidity = liq_raw
            .and_then(|h| U256::from_str_radix(h.trim_start_matches("0x"), 16).ok())
            .unwrap_or(U256::ZERO);

        let tick_index = if ts != 0 { tick.div_euclid(ts) } else { tick };
        let (center_word, _) = word_pos(tick_index);
        let lo_word = center_word - self.half_width_words;
        let hi_word = center_word + self.half_width_words;
        let min_observed = lo_word * 256 * ts;
        let max_observed = (hi_word * 256 + 255) * ts;
        let (min_observed, max_observed) = clamp_tick_window(min_observed, max_observed, ts);

        let mut initialized_indices = Vec::new();
        for w in lo_word..=hi_word {
            let calldata = format!("{}{}", SEL_TICK_BITMAP, hex::encode(int256_word(w as i64)));
            let p_bm = [
                serde_json::json!({ "to": pool_addr, "data": calldata }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            let (raw, _) = client.call_raw("eth_call", &p_bm)?;
            if let Some(r) = raw {
                let bitmap =
                    U256::from_str_radix(r.trim_start_matches("0x"), 16).unwrap_or_default();
                if bitmap != U256::ZERO {
                    for bit in 0..256 {
                        if ((bitmap >> bit) & U256::from(1)) == U256::from(1) {
                            initialized_indices.push(w * 256 + bit);
                        }
                    }
                }
            }
        }

        let mut ticks = BTreeMap::new();
        let mut phantom_count = 0;
        for idx in initialized_indices {
            let raw_tick = idx * ts;
            let calldata = format!("{}{}", SEL_TICKS, hex::encode(int256_word(raw_tick as i64)));
            let p_t = [
                serde_json::json!({ "to": pool_addr, "data": calldata }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            let (raw, _) = client.call_raw("eth_call", &p_t)?;
            if let Some(r) = raw {
                let bytes = hex::decode(r.trim_start_matches("0x")).unwrap_or_default();
                if bytes.len() >= 64 {
                    let liquidity_gross = U256::from_be_slice(&bytes[0..32]);
                    let liquidity_net = to_signed_128(U256::from_be_slice(&bytes[32..64]));
                    if liquidity_gross == U256::ZERO {
                        phantom_count += 1;
                        continue;
                    }
                    ticks.insert(raw_tick, liquidity_net);
                }
            }
        }
        self.phantom_ticks_excluded += phantom_count;

        let (initialized, init_reason) = if phantom_count > 0 {
            (
                false,
                format!("TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)"),
            )
        } else {
            (true, "OK".to_string())
        };

        let win = LocalTickWindow {
            ticks: ticks.into(),
            min_observed_tick: min_observed,
            max_observed_tick: max_observed,
            tick_spacing: ts,
            fee_pips,
            initialized,
            last_refresh_block: current_block,
            last_refresh_monotonic_ns: Some(now_monotonic_ns),
            init_reason,
            sqrt_price_x96: Some(sqrt_price_x96),
            tick: Some(tick),
            liquidity: Some(liquidity),
            bootstrap_calls: self.bootstrap_calls - start_calls,
            pinned_block,
            applied_event_max_block: 0,
            v4_protocol_fee: None,
            v4_lp_fee: None,
            onchain_fee_pips: None,
            onchain_fee_margin_pips: 0,
            onchain_fee_attempted: false,
            onchain_fee_required: false,
            fee_last_confirmed_monotonic_ns: None,
            fee_source: "onchain_fee()".to_string(),
            revision: 0,
        };
        self.windows
            .insert(pool_addr.to_string(), LocalWindow::new(win.clone()));
        Ok(win)
    }

    // ---- Bootstrap V4 ----

    pub fn init_v4_window<R: RpcClient>(
        &mut self,
        client: &mut R,
        pool_id_hex: &str,
        pool_manager_addr: &str,
        tick_spacing: i32,
        fee_pips: u32,
        block_ref: &str,
        current_block: Option<u64>,
        now_monotonic_ns: u64,
    ) -> Result<LocalTickWindow, RpcError> {
        let pool_id_clean = pool_id_hex.trim().to_lowercase().replace("0x", "");
        let wkey = canonical_pool_key(&pool_id_clean);
        let start_calls = self.bootstrap_calls;
        let pinned_block = pinned_block_from_ref(block_ref, current_block);

        let mut pool_id_bytes = [0u8; 32];
        let raw_id = hex::decode(&pool_id_clean).unwrap_or_default();
        if raw_id.len() <= 32 {
            pool_id_bytes[32 - raw_id.len()..].copy_from_slice(&raw_id);
        }

        let mut base_slot_input = [0u8; 64];
        base_slot_input[0..32].copy_from_slice(&pool_id_bytes);
        base_slot_input[32..64].copy_from_slice(&U256::from(V4_POOLS_BASE_SLOT).to_be_bytes::<32>());
        let state_slot = keccak256(&base_slot_input);
        let state_slot_u256 = U256::from_be_bytes(state_slot);

        if self.bootstrap_mode == BootstrapMode::Batch {
            self.init_v4_window_batch(
                client,
                &wkey,
                pool_manager_addr,
                state_slot,
                state_slot_u256,
                tick_spacing,
                fee_pips,
                block_ref,
                current_block,
                pinned_block,
                start_calls,
                now_monotonic_ns,
            )
        } else {
            self.init_v4_window_legacy(
                client,
                &wkey,
                pool_manager_addr,
                state_slot,
                state_slot_u256,
                tick_spacing,
                fee_pips,
                block_ref,
                current_block,
                pinned_block,
                start_calls,
                now_monotonic_ns,
            )
        }
    }

    fn init_v4_window_batch<R: RpcClient>(
        &mut self,
        client: &mut R,
        wkey: &str,
        pool_manager_addr: &str,
        state_slot: [u8; 32],
        state_slot_u256: U256,
        tick_spacing: i32,
        fee_pips: u32,
        block_ref: &str,
        current_block: Option<u64>,
        pinned_block: Option<u64>,
        start_calls: u64,
        now_monotonic_ns: u64,
    ) -> Result<LocalTickWindow, RpcError> {
        let fail = |store: &mut Self, reason: &str| -> LocalTickWindow {
            let win = LocalTickWindow {
                tick_spacing,
                fee_pips,
                initialized: false,
                init_reason: reason.to_string(),
                bootstrap_calls: store.bootstrap_calls - start_calls,
                pinned_block,
                ..Default::default()
            };
            store
                .windows
                .insert(wkey.to_string(), LocalWindow::new(win.clone()));
            win
        };

        let liquidity_slot = (state_slot_u256 + U256::from(3u64)).to_be_bytes::<32>();
        let cd1 = encode_extsload_array(&[state_slot, liquidity_slot]);
        let p1 = [
            serde_json::json!({ "to": pool_manager_addr, "data": cd1 }),
            serde_json::json!(block_ref),
        ];
        self.bootstrap_calls += 1;
        self.multicall_subcalls += 2;

        let (r1_hex, err1) = client.call_raw("eth_call", &p1)?;
        let res1 = match r1_hex {
            Some(h) => match decode_bytes32_array(&h) {
                Ok(words) if words.len() == 2 => words,
                Ok(_) => {
                    self.multicall_rpc_failures += 1;
                    return Ok(fail(self, "V4_SLOT0_EXTSLOAD_FAILED: BATCH_DECODE_ERROR"));
                }
                Err(e) => {
                    self.multicall_rpc_failures += 1;
                    self.batch_decode_errors += 1;
                    self.last_batch_decode_error = e;
                    return Ok(fail(self, "V4_SLOT0_EXTSLOAD_FAILED: BATCH_DECODE_ERROR"));
                }
            },
            None => {
                self.multicall_rpc_failures += 1;
                let reason = format!(
                    "V4_SLOT0_EXTSLOAD_FAILED: {}",
                    err1.clone().unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                );
                return Ok(fail(self, &reason));
            }
        };

        let val = U256::from_be_bytes(res1[0]);
        let sqrt_price_x96 = val & ((U256::from(1) << 160) - U256::from(1));
        let tick = to_signed_24((val >> 160) & ((U256::from(1) << 24) - U256::from(1)));
        let v4_protocol_fee = (((val >> 184usize).as_limbs()[0]) as u32) & 0x00ff_ffff;
        let v4_lp_fee = (((val >> 208usize).as_limbs()[0]) as u32) & 0x00ff_ffff;
        let liquidity = U256::from_be_bytes(res1[1]);

        let ticks_base_slot = (state_slot_u256 + U256::from(V4_TICKS_OFFSET)).to_be_bytes::<32>();
        let bitmap_base_slot = (state_slot_u256 + U256::from(V4_TICK_BITMAP_OFFSET)).to_be_bytes::<32>();

        let ts = tick_spacing;
        let tick_index = if ts != 0 { tick.div_euclid(ts) } else { tick };
        let (center_word, _) = word_pos(tick_index);
        let lo_word = center_word - self.half_width_words;
        let hi_word = center_word + self.half_width_words;
        let min_observed = lo_word * 256 * ts;
        let max_observed = (hi_word * 256 + 255) * ts;
        let (min_observed, max_observed) = clamp_tick_window(min_observed, max_observed, ts);

        let words: Vec<i32> = (lo_word..=hi_word).collect();
        let slots2: Vec<[u8; 32]> = words
            .iter()
            .map(|&w| {
                let mut inp = [0u8; 64];
                inp[0..32].copy_from_slice(&int256_word(w as i64));
                inp[32..64].copy_from_slice(&bitmap_base_slot);
                keccak256(&inp)
            })
            .collect();

        let mut initialized_indices = Vec::new();
        let mut scan_err = None;
        let step = self.multicall_max_subcalls;
        for (i, chunk) in slots2.chunks(step).enumerate() {
            let cd2 = encode_extsload_array(chunk);
            let p2 = [
                serde_json::json!({ "to": pool_manager_addr, "data": cd2 }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            self.multicall_subcalls += chunk.len() as u64;

            let (r2_hex, err2) = client.call_raw("eth_call", &p2)?;
            let r2_words = match r2_hex {
                Some(h) => match decode_bytes32_array(&h) {
                    Ok(w) if w.len() == chunk.len() => w,
                    Ok(_) => {
                        self.multicall_rpc_failures += 1;
                        scan_err =
                            Some("V4_TICK_BITMAP_EXTSLOAD_FAILED: BATCH_DECODE_ERROR".to_string());
                        break;
                    }
                    Err(e) => {
                        self.multicall_rpc_failures += 1;
                        self.batch_decode_errors += 1;
                        self.last_batch_decode_error = e;
                        scan_err =
                            Some("V4_TICK_BITMAP_EXTSLOAD_FAILED: BATCH_DECODE_ERROR".to_string());
                        break;
                    }
                },
                None => {
                    self.multicall_rpc_failures += 1;
                    scan_err = Some(format!(
                        "V4_TICK_BITMAP_EXTSLOAD_FAILED: {}",
                        err2.clone().unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                    ));
                    break;
                }
            };

            let chunk_words = &words[i * step..i * step + chunk.len()];
            for (&w, word_b) in chunk_words.iter().zip(r2_words.iter()) {
                let bitmap = U256::from_be_bytes(*word_b);
                if bitmap != U256::ZERO {
                    for bit in 0..256 {
                        if ((bitmap >> bit) & U256::from(1)) == U256::from(1) {
                            initialized_indices.push(w * 256 + bit);
                        }
                    }
                }
            }
        }

        let mut ticks = BTreeMap::new();
        let mut phantom_count = 0;
        if scan_err.is_none() && !initialized_indices.is_empty() {
            let raw_ticks: Vec<i32> = initialized_indices.iter().map(|&idx| idx * ts).collect();
            let slots3: Vec<[u8; 32]> = raw_ticks
                .iter()
                .map(|&rt| {
                    let mut inp = [0u8; 64];
                    inp[0..32].copy_from_slice(&int256_word(rt as i64));
                    inp[32..64].copy_from_slice(&ticks_base_slot);
                    keccak256(&inp)
                })
                .collect();

            for (i, chunk) in slots3.chunks(step).enumerate() {
                let cd3 = encode_extsload_array(chunk);
                let p3 = [
                    serde_json::json!({ "to": pool_manager_addr, "data": cd3 }),
                    serde_json::json!(block_ref),
                ];
                self.bootstrap_calls += 1;
                self.multicall_subcalls += chunk.len() as u64;

                let (r3_hex, err3) = client.call_raw("eth_call", &p3)?;
                let r3_words = match r3_hex {
                    Some(h) => match decode_bytes32_array(&h) {
                        Ok(w) if w.len() == chunk.len() => w,
                        Ok(_) => {
                            self.multicall_rpc_failures += 1;
                            scan_err =
                                Some("V4_TICKS_EXTSLOAD_FAILED: BATCH_DECODE_ERROR".to_string());
                            break;
                        }
                        Err(e) => {
                            self.multicall_rpc_failures += 1;
                            self.batch_decode_errors += 1;
                            self.last_batch_decode_error = e;
                            scan_err =
                                Some("V4_TICKS_EXTSLOAD_FAILED: BATCH_DECODE_ERROR".to_string());
                            break;
                        }
                    },
                    None => {
                        self.multicall_rpc_failures += 1;
                        scan_err = Some(format!(
                            "V4_TICKS_EXTSLOAD_FAILED: {}",
                            err3.clone().unwrap_or_else(|| "EMPTY_BATCH_RESULT".to_string())
                        ));
                        break;
                    }
                };

                let chunk_rts = &raw_ticks[i * step..i * step + chunk.len()];
                for (&rt, word_b) in chunk_rts.iter().zip(r3_words.iter()) {
                    let word_val = U256::from_be_bytes(*word_b);
                    let limbs = word_val.as_limbs();
                    let liquidity_gross = ((limbs[1] as u128) << 64) | (limbs[0] as u128);
                    let liquidity_net = (((limbs[3] as u128) << 64) | (limbs[2] as u128)) as i128;
                    if liquidity_gross == 0 {
                        phantom_count += 1;
                        continue;
                    }
                    ticks.insert(rt, liquidity_net);
                }
            }
        }

        self.phantom_ticks_excluded += phantom_count;
        let mut initialized = true;
        let mut init_reason = "OK".to_string();
        if let Some(err) = scan_err {
            initialized = false;
            init_reason = err;
        } else if phantom_count > 0 {
            initialized = false;
            init_reason = format!("TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)");
        }

        let win = LocalTickWindow {
            ticks: ticks.into(),
            min_observed_tick: min_observed,
            max_observed_tick: max_observed,
            tick_spacing: ts,
            fee_pips,
            initialized,
            last_refresh_block: current_block,
            last_refresh_monotonic_ns: Some(now_monotonic_ns),
            init_reason,
            sqrt_price_x96: Some(sqrt_price_x96),
            tick: Some(tick),
            liquidity: Some(liquidity),
            bootstrap_calls: self.bootstrap_calls - start_calls,
            pinned_block,
            applied_event_max_block: 0,
            v4_protocol_fee: Some(v4_protocol_fee),
            v4_lp_fee: Some(v4_lp_fee),
            onchain_fee_pips: None,
            onchain_fee_margin_pips: 0,
            onchain_fee_attempted: false,
            onchain_fee_required: false,
            fee_last_confirmed_monotonic_ns: None,
            fee_source: "onchain_fee()".to_string(),
            revision: 0,
        };
        self.windows
            .insert(wkey.to_string(), LocalWindow::new(win.clone()));
        Ok(win)
    }

    fn init_v4_window_legacy<R: RpcClient>(
        &mut self,
        client: &mut R,
        wkey: &str,
        pool_manager_addr: &str,
        state_slot: [u8; 32],
        state_slot_u256: U256,
        tick_spacing: i32,
        fee_pips: u32,
        block_ref: &str,
        current_block: Option<u64>,
        pinned_block: Option<u64>,
        start_calls: u64,
        now_monotonic_ns: u64,
    ) -> Result<LocalTickWindow, RpcError> {
        let fail = |store: &mut Self, reason: &str| -> LocalTickWindow {
            let win = LocalTickWindow {
                tick_spacing,
                fee_pips,
                initialized: false,
                init_reason: reason.to_string(),
                bootstrap_calls: store.bootstrap_calls - start_calls,
                pinned_block,
                ..Default::default()
            };
            store
                .windows
                .insert(wkey.to_string(), LocalWindow::new(win.clone()));
            win
        };

        let cd_s0 = format!("{}{}", SEL_EXTSLOAD, hex::encode(state_slot));
        let p_s0 = [
            serde_json::json!({ "to": pool_manager_addr, "data": cd_s0 }),
            serde_json::json!(block_ref),
        ];
        self.bootstrap_calls += 1;
        let (s0_raw, s0_err) = client.call_raw("eth_call", &p_s0)?;
        if s0_raw.is_none() {
            let reason = format!(
                "V4_SLOT0_EXTSLOAD_FAILED{}",
                s0_err.as_ref().map(|e| format!(": {e}")).unwrap_or_default()
            );
            return Ok(fail(self, &reason));
        }
        let val =
            U256::from_str_radix(s0_raw.unwrap().trim_start_matches("0x"), 16).unwrap_or_default();
        let sqrt_price_x96 = val & ((U256::from(1) << 160) - U256::from(1));
        let tick = to_signed_24((val >> 160) & ((U256::from(1) << 24) - U256::from(1)));
        let v4_protocol_fee = (((val >> 184usize).as_limbs()[0]) as u32) & 0x00ff_ffff;
        let v4_lp_fee = (((val >> 208usize).as_limbs()[0]) as u32) & 0x00ff_ffff;

        let liquidity_slot = (state_slot_u256 + U256::from(3u64)).to_be_bytes::<32>();
        let cd_liq = format!("{}{}", SEL_EXTSLOAD, hex::encode(liquidity_slot));
        let p_liq = [
            serde_json::json!({ "to": pool_manager_addr, "data": cd_liq }),
            serde_json::json!(block_ref),
        ];
        self.bootstrap_calls += 1;
        let (liq_raw, _) = client.call_raw("eth_call", &p_liq)?;
        let liquidity = liq_raw
            .and_then(|h| U256::from_str_radix(h.trim_start_matches("0x"), 16).ok())
            .unwrap_or(U256::ZERO);

        let ticks_base_slot = (state_slot_u256 + U256::from(V4_TICKS_OFFSET)).to_be_bytes::<32>();
        let bitmap_base_slot = (state_slot_u256 + U256::from(V4_TICK_BITMAP_OFFSET)).to_be_bytes::<32>();

        let ts = tick_spacing;
        let tick_index = if ts != 0 { tick.div_euclid(ts) } else { tick };
        let (center_word, _) = word_pos(tick_index);
        let lo_word = center_word - self.half_width_words;
        let hi_word = center_word + self.half_width_words;
        let min_observed = lo_word * 256 * ts;
        let max_observed = (hi_word * 256 + 255) * ts;
        let (min_observed, max_observed) = clamp_tick_window(min_observed, max_observed, ts);

        let mut initialized_indices = Vec::new();
        for w in lo_word..=hi_word {
            let mut inp = [0u8; 64];
            inp[0..32].copy_from_slice(&int256_word(w as i64));
            inp[32..64].copy_from_slice(&bitmap_base_slot);
            let slot = keccak256(&inp);
            let cd_bm = format!("{}{}", SEL_EXTSLOAD, hex::encode(slot));
            let p_bm = [
                serde_json::json!({ "to": pool_manager_addr, "data": cd_bm }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            let (raw, _) = client.call_raw("eth_call", &p_bm)?;
            if let Some(r) = raw {
                let bitmap =
                    U256::from_str_radix(r.trim_start_matches("0x"), 16).unwrap_or_default();
                if bitmap != U256::ZERO {
                    for bit in 0..256 {
                        if ((bitmap >> bit) & U256::from(1)) == U256::from(1) {
                            initialized_indices.push(w * 256 + bit);
                        }
                    }
                }
            }
        }

        let mut ticks = BTreeMap::new();
        let mut phantom_count = 0;
        for idx in initialized_indices {
            let raw_tick = idx * ts;
            let mut inp = [0u8; 64];
            inp[0..32].copy_from_slice(&int256_word(raw_tick as i64));
            inp[32..64].copy_from_slice(&ticks_base_slot);
            let slot = keccak256(&inp);
            let cd_t = format!("{}{}", SEL_EXTSLOAD, hex::encode(slot));
            let p_t = [
                serde_json::json!({ "to": pool_manager_addr, "data": cd_t }),
                serde_json::json!(block_ref),
            ];
            self.bootstrap_calls += 1;
            let (raw, _) = client.call_raw("eth_call", &p_t)?;
            if let Some(r) = raw {
                let bytes = hex::decode(r.trim_start_matches("0x")).unwrap_or_default();
                if bytes.len() >= 32 {
                    let word_val = U256::from_be_slice(&bytes[0..32]);
                    let limbs = word_val.as_limbs();
                    let liquidity_gross = ((limbs[1] as u128) << 64) | (limbs[0] as u128);
                    let liquidity_net = (((limbs[3] as u128) << 64) | (limbs[2] as u128)) as i128;
                    if liquidity_gross == 0 {
                        phantom_count += 1;
                        continue;
                    }
                    ticks.insert(raw_tick, liquidity_net);
                }
            }
        }
        self.phantom_ticks_excluded += phantom_count;

        let (initialized, init_reason) = if phantom_count > 0 {
            (
                false,
                format!("TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)"),
            )
        } else {
            (true, "OK".to_string())
        };

        let win = LocalTickWindow {
            ticks: ticks.into(),
            min_observed_tick: min_observed,
            max_observed_tick: max_observed,
            tick_spacing: ts,
            fee_pips,
            initialized,
            last_refresh_block: current_block,
            last_refresh_monotonic_ns: Some(now_monotonic_ns),
            init_reason,
            sqrt_price_x96: Some(sqrt_price_x96),
            tick: Some(tick),
            liquidity: Some(liquidity),
            bootstrap_calls: self.bootstrap_calls - start_calls,
            pinned_block,
            applied_event_max_block: 0,
            v4_protocol_fee: Some(v4_protocol_fee),
            v4_lp_fee: Some(v4_lp_fee),
            onchain_fee_pips: None,
            onchain_fee_margin_pips: 0,
            onchain_fee_attempted: false,
            onchain_fee_required: false,
            fee_last_confirmed_monotonic_ns: None,
            fee_source: "onchain_fee()".to_string(),
            revision: 0,
        };
        self.windows
            .insert(wkey.to_string(), LocalWindow::new(win.clone()));
        Ok(win)
    }

    // ---- Liquidity Event Application ----

    pub fn apply_v3_mint(
        &mut self,
        pool_key: &str,
        tick_lower: i32,
        tick_upper: i32,
        amount: u128,
        block_number: Option<u64>,
        current_tick: Option<i32>,
        state: Option<&mut PoolState>,
        log_index: Option<i64>,
    ) -> bool {
        self.apply_liquidity_delta(
            pool_key,
            tick_lower,
            tick_upper,
            amount as i128,
            block_number,
            current_tick,
            state,
            log_index,
        )
    }

    pub fn apply_v3_burn(
        &mut self,
        pool_key: &str,
        tick_lower: i32,
        tick_upper: i32,
        amount: u128,
        block_number: Option<u64>,
        current_tick: Option<i32>,
        state: Option<&mut PoolState>,
        log_index: Option<i64>,
    ) -> bool {
        self.apply_liquidity_delta(
            pool_key,
            tick_lower,
            tick_upper,
            -(amount as i128),
            block_number,
            current_tick,
            state,
            log_index,
        )
    }

    pub fn apply_v4_modify_liquidity(
        &mut self,
        pool_key: &str,
        tick_lower: i32,
        tick_upper: i32,
        liquidity_delta: i128,
        block_number: Option<u64>,
        current_tick: Option<i32>,
        state: Option<&mut PoolState>,
        log_index: Option<i64>,
    ) -> bool {
        self.apply_liquidity_delta(
            pool_key,
            tick_lower,
            tick_upper,
            liquidity_delta,
            block_number,
            current_tick,
            state,
            log_index,
        )
    }

    pub fn apply_liquidity_delta(
        &mut self,
        pool_key: &str,
        tick_lower: i32,
        tick_upper: i32,
        delta: i128,
        block_number: Option<u64>,
        current_tick: Option<i32>,
        mut state: Option<&mut PoolState>,
        log_index: Option<i64>,
    ) -> bool {
        let win = match self.windows.get_mut(&canonical_pool_key(pool_key)) {
            Some(w) => w,
            None => return false,
        };
        if !win.window.initialized {
            return false;
        }

        let gated = win.window.pinned_block.is_some() && win.window.pinned_block.unwrap() > 0;
        if !gated {
            if self.strict_pinned {
                self.mint_burn_skipped_unpinned += 1;
                return false;
            }
            *win.window.ticks.entry(tick_lower).or_insert(0) += delta;
            *win.window.ticks.entry(tick_upper).or_insert(0) -= delta;
            win.window.revision += 1;
            self.mint_burn_applied += 1;
            return true;
        }

        let blk = match block_number {
            Some(b) => b,
            None => {
                self.mint_burn_skipped_no_block += 1;
                return false;
            }
        };

        if blk <= win.window.pinned_block.unwrap() {
            self.mint_burn_skipped_stale_block += 1;
            return false;
        }

        let ev_id = (blk, log_index.unwrap_or(-1));
        if log_index.is_some() && win.applied_event_ids.contains(&ev_id) {
            self.mint_burn_skipped_duplicate += 1;
            return false;
        }

        *win.window.ticks.entry(tick_lower).or_insert(0) += delta;
        *win.window.ticks.entry(tick_upper).or_insert(0) -= delta;

        if log_index.is_some() {
            win.applied_event_ids.insert(ev_id);
            if blk > win.window.applied_event_max_block {
                win.window.applied_event_max_block = blk;
                if win.applied_event_ids.len() > 4096 {
                    let keep_from = blk.saturating_sub(64);
                    win.applied_event_ids.retain(|&(b, _)| b >= keep_from);
                }
            }
        }

        // Active liquidity update
        let ev_pos = (blk, log_index.unwrap_or(i64::MAX));
        let st_pos: Option<(u64, i64)> = state
            .as_ref()
            .map(|s| (s.block_number, s.log_index.unwrap_or(0) as i64));

        let eff_tick = current_tick
            .or_else(|| state.as_ref().and_then(|s| s.tick))
            .or(win.window.tick);

        let event_after_state = st_pos.is_none() || ev_pos > st_pos.unwrap();
        if event_after_state
            && eff_tick.is_some()
            && eff_tick.unwrap() >= tick_lower
            && eff_tick.unwrap() < tick_upper
        {
            if let Some(liq) = win.window.liquidity {
                let new_liq = if delta >= 0 {
                    liq.saturating_add(U256::from(delta as u128))
                } else {
                    let abs_delta = U256::from((-delta) as u128);
                    if liq > abs_delta {
                        liq - abs_delta
                    } else {
                        U256::ZERO
                    }
                };
                win.window.liquidity = Some(new_liq);
            }
            if let Some(st) = state.as_mut() {
                if let Some(liq) = st.liquidity {
                    let new_liq = if delta >= 0 {
                        liq.saturating_add(U256::from(delta as u128))
                    } else {
                        let abs_delta = U256::from((-delta) as u128);
                        if liq > abs_delta {
                            liq - abs_delta
                        } else {
                            U256::ZERO
                        }
                    };
                    st.liquidity = Some(new_liq);
                }
            }
        } else if !event_after_state {
            self.mint_burn_liquidity_already_in_state += 1;
        }

        win.window.revision += 1;
        self.mint_burn_applied += 1;
        true
    }

    // ---- Log Decoding (Pure, Zero Network) ----

    pub fn decode_v3_mint_or_burn_log(
        topics: &[String],
        data_hex: &str,
        address: &str,
    ) -> Option<DecodedV3LiquidityLog> {
        if topics.is_empty() {
            return None;
        }
        let t0 = topics[0].trim().to_lowercase();
        let clean_data = data_hex.trim().trim_start_matches("0x").trim_start_matches("0X");

        if t0 == V3_MINT_TOPIC {
            if topics.len() < 4 || clean_data.len() < 192 {
                return None;
            }
            let tick_lower = int256_hex_to_i32(&topics[2])?;
            let tick_upper = int256_hex_to_i32(&topics[3])?;
            let amount = u128::from_str_radix(&clean_data[64..128], 16).ok()?;
            return Some(DecodedV3LiquidityLog {
                kind: V3LiquidityKind::Mint,
                pool: address.trim().to_lowercase(),
                tick_lower,
                tick_upper,
                amount,
            });
        }

        if t0 == V3_BURN_TOPIC {
            if topics.len() < 4 || clean_data.len() < 64 {
                return None;
            }
            let tick_lower = int256_hex_to_i32(&topics[2])?;
            let tick_upper = int256_hex_to_i32(&topics[3])?;
            let amount = u128::from_str_radix(&clean_data[0..64], 16).ok()?;
            return Some(DecodedV3LiquidityLog {
                kind: V3LiquidityKind::Burn,
                pool: address.trim().to_lowercase(),
                tick_lower,
                tick_upper,
                amount,
            });
        }

        None
    }

    pub fn decode_v4_modify_liquidity_log(
        topics: &[String],
        data_hex: &str,
    ) -> Option<DecodedV4LiquidityLog> {
        if topics.len() < 2 {
            return None;
        }
        let t0 = topics[0].trim().to_lowercase();
        if t0 != V4_MODIFY_LIQUIDITY_TOPIC {
            return None;
        }
        let clean_data = data_hex.trim().trim_start_matches("0x").trim_start_matches("0X");
        if clean_data.len() < 192 {
            return None;
        }
        let pool_id = topics[1].trim().to_lowercase();
        let tick_lower = int256_hex_to_i32(&clean_data[0..64])?;
        let tick_upper = int256_hex_to_i32(&clean_data[64..128])?;
        let liquidity_delta = int256_hex_to_i128(&clean_data[128..192])?;

        Some(DecodedV4LiquidityLog {
            pool_id,
            tick_lower,
            tick_upper,
            liquidity_delta,
        })
    }

    /// Try to decode and apply a liquidity event log, mirroring pipeline._try_apply_liquidity_event (~L3609).
    /// Returns true if this log was decoded and applied to the pool window.
    pub fn try_apply_liquidity_event(
        &mut self,
        topics: &[String],
        data_hex: &str,
        address: &str,
        block_number: Option<u64>,
        log_index: Option<i64>,
        current_tick: Option<i32>,
        state: Option<&mut PoolState>,
    ) -> bool {
        if let Some(dec) = Self::decode_v3_mint_or_burn_log(topics, data_hex, address) {
            return match dec.kind {
                V3LiquidityKind::Mint => self.apply_v3_mint(
                    &dec.pool,
                    dec.tick_lower,
                    dec.tick_upper,
                    dec.amount,
                    block_number,
                    current_tick,
                    state,
                    log_index,
                ),
                V3LiquidityKind::Burn => self.apply_v3_burn(
                    &dec.pool,
                    dec.tick_lower,
                    dec.tick_upper,
                    dec.amount,
                    block_number,
                    current_tick,
                    state,
                    log_index,
                ),
            };
        }

        if let Some(dec4) = Self::decode_v4_modify_liquidity_log(topics, data_hex) {
            return self.apply_v4_modify_liquidity(
                &dec4.pool_id,
                dec4.tick_lower,
                dec4.tick_upper,
                dec4.liquidity_delta,
                block_number,
                current_tick,
                state,
                log_index,
            );
        }

        false
    }
}
