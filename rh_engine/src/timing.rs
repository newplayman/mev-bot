//! Shadow-run instrumentation (engine B2). Report-only: nothing in here feeds back into
//! any gate or order decision.

use hdrhistogram::Histogram;
use rh_replay::compare::ReplaySignal;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

/// Parse the Python `float.hex()` style strings emitted by `format_hex_float`.
pub fn parse_hex_float(s: &str) -> Option<f64> {
    let s = s.trim();
    match s {
        "inf" => return Some(f64::INFINITY),
        "-inf" => return Some(f64::NEG_INFINITY),
        "nan" => return Some(f64::NAN),
        _ => {}
    }
    let (neg, rest) = match s.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, s),
    };
    let rest = rest.strip_prefix("0x")?;
    let (mant, exp) = rest.split_once('p')?;
    let exp: i32 = exp.parse().ok()?;
    let (lead, frac) = mant.split_once('.')?;
    let lead: u64 = lead.parse().ok()?;
    if lead == 0 && frac.bytes().all(|b| b == b'0') {
        return Some(if neg { -0.0 } else { 0.0 });
    }
    if frac.len() != 13 {
        return None;
    }
    let frac_bits = u64::from_str_radix(frac, 16).ok()?;
    let bits = if lead == 0 {
        if frac_bits == 0 {
            0
        } else {
            frac_bits // subnormal (exp_bits == 0)
        }
    } else {
        let e = exp + 1023;
        if !(1..=2046).contains(&e) {
            return None;
        }
        ((e as u64) << 52) | frac_bits
    };
    let v = f64::from_bits(bits);
    Some(if neg { -v } else { v })
}

pub fn new_hist(max: u64) -> Histogram<u64> {
    Histogram::<u64>::new_with_bounds(1, max, 3).unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap())
}

/// Nearest-rank percentile over a sorted slice.
pub fn percentile_sorted(sorted: &[i64], q: f64) -> Option<i64> {
    if sorted.is_empty() {
        return None;
    }
    let rank = ((q * sorted.len() as f64).ceil() as usize).clamp(1, sorted.len());
    Some(sorted[rank - 1])
}

/// Minimum n for a distribution to be treated as non-degenerate.
pub const MIN_N_OK: usize = 30;

pub fn summarize_signed(values: &[i64]) -> Value {
    let mut v = values.to_vec();
    v.sort_unstable();
    let n = v.len();
    json!({
        "n": n,
        "status": if n < MIN_N_OK { "DEGENERATE" } else { "OK" },
        "min_n_for_ok": MIN_N_OK,
        "p50_us": percentile_sorted(&v, 0.50),
        "p90_us": percentile_sorted(&v, 0.90),
        "p99_us": percentile_sorted(&v, 0.99),
        "min_us": v.first(),
        "max_us": v.last(),
    })
}

pub fn summarize_hist(h: &Histogram<u64>) -> Value {
    let n = h.len() as usize;
    if n == 0 {
        return json!({"n": 0, "status": "DEGENERATE", "min_n_for_ok": MIN_N_OK});
    }
    json!({
        "n": n,
        "status": if n < MIN_N_OK { "DEGENERATE" } else { "OK" },
        "min_n_for_ok": MIN_N_OK,
        "p50_us": h.value_at_quantile(0.50),
        "p90_us": h.value_at_quantile(0.90),
        "p99_us": h.value_at_quantile(0.99),
        "max_us": h.max(),
        "mean_us": h.mean(),
    })
}

/// Per-signal timing breakdown, all in microseconds. `None` = phase not reached
/// (the signal left the gate chain earlier); that is different from 0.
#[derive(Clone, Debug, Default)]
pub struct Phases {
    /// log parsed on the ingest thread -> dequeued by the hot thread
    pub ingest_wait_us: u64,
    /// dequeue -> `handle_log` entry (corpus write + convert + decode)
    pub convert_decode_us: u64,
    /// `pump_bootstrap_results` inside `handle_log` (worker results applied)
    pub pump_us: u64,
    /// end of pump (or end of previous signal) -> judge/pre-gates done
    pub judge_pre_gates_us: Option<u64>,
    /// judge done -> window/state snapshot + lag/rate gates + dedup fingerprint
    pub window_lookup_us: Option<u64>,
    /// window lookup done -> `local_prescreen_estimate` returned
    pub prescreen_us: Option<u64>,
    /// prescreen done -> post gates + order build done
    pub post_gates_build_us: Option<u64>,
}

impl Phases {
    pub fn to_json(&self) -> Value {
        json!({
            "ingest_wait_us": self.ingest_wait_us,
            "convert_decode_us": self.convert_decode_us,
            "pump_bootstrap_us": self.pump_us,
            "judge_pre_gates_us": self.judge_pre_gates_us,
            "window_lookup_us": self.window_lookup_us,
            "prescreen_us": self.prescreen_us,
            "post_gates_build_us": self.post_gates_build_us,
        })
    }
}

/// Compute phases for one signal. `prev_end_ns` = end of the previous signal of the same
/// log (its `gate_decision_ns`) or, for the first signal, handle_log entry + pump.
pub fn phases_for(
    s: &ReplaySignal,
    prev_end_ns: u64,
    ingest_wait_us: u64,
    convert_decode_us: u64,
    pump_us: u64,
) -> Phases {
    let judge = s.t_after_judge_gates.map(|t| t.saturating_sub(prev_end_ns) / 1000);
    let window = match (s.t_after_judge_gates, s.t_after_window_lookup) {
        (Some(a), Some(b)) => Some(b.saturating_sub(a) / 1000),
        _ => None,
    };
    let prescreen = match (s.t_after_window_lookup, s.t_after_prescreen) {
        (Some(a), Some(b)) => Some(b.saturating_sub(a) / 1000),
        _ => None,
    };
    let post = match (s.t_after_prescreen, s.t_after_post_gates) {
        (Some(a), Some(b)) => Some(b.saturating_sub(a) / 1000),
        _ => None,
    };
    Phases {
        ingest_wait_us,
        convert_decode_us,
        pump_us,
        judge_pre_gates_us: judge,
        window_lookup_us: window,
        prescreen_us: prescreen,
        post_gates_build_us: post,
    }
}

#[derive(Clone, Debug)]
pub struct SlowSignal {
    pub block: u64,
    pub log_index: u64,
    pub pool_cheap: String,
    pub pool_expensive: String,
    pub outcome: String,
    pub recv_to_gate_us: u64,
    pub phases: Phases,
}

/// Keeps the N largest `recv_to_gate_us` without growing.
pub struct TopSlow {
    cap: usize,
    items: Vec<SlowSignal>,
}

impl TopSlow {
    pub fn new(cap: usize) -> Self {
        Self { cap, items: Vec::with_capacity(cap) }
    }

    /// `make` is only evaluated when the signal would be kept (avoids allocating strings).
    pub fn offer(&mut self, total_us: u64, make: impl FnOnce() -> SlowSignal) {
        if self.items.len() < self.cap {
            self.items.push(make());
            return;
        }
        let (min_i, min_v) = self
            .items
            .iter()
            .enumerate()
            .map(|(i, s)| (i, s.recv_to_gate_us))
            .min_by_key(|&(_, v)| v)
            .unwrap_or((0, 0));
        if total_us > min_v {
            self.items[min_i] = make();
        }
    }

    pub fn sorted_json(&self) -> Vec<Value> {
        let mut v = self.items.clone();
        v.sort_by(|a, b| b.recv_to_gate_us.cmp(&a.recv_to_gate_us));
        v.iter()
            .map(|s| {
                let mut o = json!({
                    "block": s.block,
                    "log_index": s.log_index,
                    "pool_cheap": s.pool_cheap,
                    "pool_expensive": s.pool_expensive,
                    "outcome": s.outcome,
                    "recv_to_gate_us": s.recv_to_gate_us,
                });
                o["phases"] = s.phases.to_json();
                o
            })
            .collect()
    }
}

/// How an order-like signal is classified. Both the decisions.jsonl count and the
/// pipeline's `local2_orders_emitted` are compared against this single classification.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OrderClass {
    /// `order` payload present (counted by the pipeline as an emitted order)
    OrderPresent,
    /// `gate_outcome == "order"` but no order payload (post-estimate excess gate)
    OutcomeOrderNoPayload,
    NotOrder,
}

pub fn classify(gate_outcome: &str, has_order: bool) -> OrderClass {
    if has_order {
        OrderClass::OrderPresent
    } else if gate_outcome == "order" {
        OrderClass::OutcomeOrderNoPayload
    } else {
        OrderClass::NotOrder
    }
}

#[derive(Default, Debug, Clone)]
pub struct OrderAccounting {
    pub signals_total: u64,
    pub outcome_order: u64,
    pub order_present: u64,
    pub outcome_order_no_payload: u64,
    pub dedup_unchanged_state_signals: u64,
    /// orders whose (canonical pair, block, direction, amount_in) key was already used by an
    /// earlier order in this run (the Python `local2_last_quoted` key + quote)
    pub quote_key_duplicates: u64,
    quote_keys: HashSet<String>,
    orders_per_pair_block: HashMap<String, u64>,
}

impl OrderAccounting {
    /// Returns `true` if this order's quote key was already seen.
    pub fn observe(&mut self, gate_outcome: &str, order: Option<&Value>) -> bool {
        self.signals_total += 1;
        if gate_outcome == "DEDUP_UNCHANGED_STATE" {
            self.dedup_unchanged_state_signals += 1;
        }
        match classify(gate_outcome, order.is_some()) {
            OrderClass::OrderPresent => {
                self.outcome_order += (gate_outcome == "order") as u64;
                self.order_present += 1;
                let o = order.unwrap();
                let (pair_block, quote_key) = order_keys(o);
                *self.orders_per_pair_block.entry(pair_block).or_insert(0) += 1;
                let dup = !self.quote_keys.insert(quote_key);
                if dup {
                    self.quote_key_duplicates += 1;
                }
                dup
            }
            OrderClass::OutcomeOrderNoPayload => {
                self.outcome_order += 1;
                self.outcome_order_no_payload += 1;
                false
            }
            OrderClass::NotOrder => false,
        }
    }

    pub fn pair_blocks_with_multiple_orders(&self) -> u64 {
        self.orders_per_pair_block.values().filter(|&&c| c > 1).count() as u64
    }

    /// `emitted_counter` = pipeline `local2_orders_emitted`.
    pub fn to_json(&self, emitted_counter: u64, recount: Option<(u64, u64)>) -> Value {
        let diff_present_vs_emitted = self.order_present as i64 - emitted_counter as i64;
        let diff_outcome_vs_emitted = self.outcome_order as i64 - emitted_counter as i64;
        let identity_holds =
            self.outcome_order == self.order_present + self.outcome_order_no_payload;
        let reconciliation = format!(
            "signals with gate_outcome==\"order\": {a}; of these with order payload: {b}; without payload (post-estimate excess gate): {c}; identity {a} == {b} + {c}: {id}. \
             pipeline local2_orders_emitted: {d}; order payloads minus local2_orders_emitted = {e}; gate_outcome==\"order\" minus local2_orders_emitted = {f}.",
            a = self.outcome_order,
            b = self.order_present,
            c = self.outcome_order_no_payload,
            id = identity_holds,
            d = emitted_counter,
            e = diff_present_vs_emitted,
            f = diff_outcome_vs_emitted,
        );
        let recount_json = match recount {
            Some((oo, op)) => json!({
                "decisions_jsonl_outcome_order": oo,
                "decisions_jsonl_order_payload": op,
                "matches_in_memory_outcome_order": oo == self.outcome_order,
                "matches_in_memory_order_payload": op == self.order_present,
            }),
            None => json!(null),
        };
        json!({
            "signals_total": self.signals_total,
            "gate_outcome_order": self.outcome_order,
            "order_payload_present": self.order_present,
            "gate_outcome_order_without_payload": self.outcome_order_no_payload,
            "local2_orders_emitted": emitted_counter,
            "diff_order_payload_minus_emitted": diff_present_vs_emitted,
            "diff_gate_outcome_order_minus_emitted": diff_outcome_vs_emitted,
            "identity_outcome_eq_payload_plus_nopayload": identity_holds,
            "reconciliation": reconciliation,
            "decisions_jsonl_recount": recount_json,
            "dedup_unchanged_state_signals": self.dedup_unchanged_state_signals,
            "quote_key_duplicates": self.quote_key_duplicates,
            "orders_that_would_actually_be_emitted": self.order_present.saturating_sub(self.quote_key_duplicates),
            "pair_blocks_with_multiple_orders": self.pair_blocks_with_multiple_orders(),
            "note": "an emitted order already passed the local2_last_quoted dedup (same pair+block+state fingerprint returns DEDUP_UNCHANGED_STATE before an order is built); quote_key_duplicates counts orders that repeat an earlier order's (pair, block, direction, amount_in)",
        })
    }
}

fn str_field<'a>(o: &'a Value, k: &str) -> &'a str {
    o.get(k).and_then(|v| v.as_str()).unwrap_or("")
}

/// (canonical pair + block key, same + direction + amount_in key)
pub fn order_keys(o: &Value) -> (String, String) {
    let a = str_field(o, "pool_cheap");
    let b = str_field(o, "pool_expensive");
    let (lo, hi) = if a <= b { (a, b) } else { (b, a) };
    let blk = o.get("detected_at_block").and_then(|v| v.as_u64()).unwrap_or(0);
    let pair_block = format!("{lo}|{hi}|{blk}");
    let dir = o.get("direction").map(|v| v.to_string()).unwrap_or_default();
    let amt = o.get("flashloan_amount_wei").map(|v| v.to_string()).unwrap_or_default();
    let quote = format!("{pair_block}|{dir}|{amt}");
    (pair_block, quote)
}

/// Notional (USD) of the flash-loan size: stables use 6 decimals, WETH 18 decimals
/// priced with the order's own `eth_price_usd_used`.
pub fn order_notional_usd(o: &Value) -> Option<f64> {
    let amt = match o.get("flashloan_amount_wei")? {
        Value::String(s) => s.parse::<f64>().ok()?,
        Value::Number(n) => n.as_f64()?,
        _ => return None,
    };
    match str_field(o, "flashloan_asset") {
        "USDG" | "USDC" => Some(amt / 1e6),
        "WETH" => {
            let px = parse_hex_float(str_field(o, "eth_price_usd_used"))?;
            Some(amt / 1e18 * px)
        }
        _ => None,
    }
}

#[derive(Clone, Debug)]
pub struct SanityParams {
    pub max_gross_over_notional: f64,
    pub min_swaps_per_pool: u32,
}

/// Report-only outlier flags for one order.
pub fn sanity_row(o: &Value, swaps_cheap: u32, swaps_exp: u32, p: &SanityParams) -> Value {
    let gross = parse_hex_float(str_field(o, "gross_profit_usd"));
    let net = parse_hex_float(str_field(o, "est_net_profit_usd"));
    let notional = order_notional_usd(o);
    let ratio = match (gross, notional) {
        (Some(g), Some(n)) if n > 0.0 => Some(g / n),
        _ => None,
    };
    let high_gross = ratio.map(|r| r > p.max_gross_over_notional);
    let low_swaps = swaps_cheap < p.min_swaps_per_pool || swaps_exp < p.min_swaps_per_pool;
    let trigger_block = o.get("trigger_block").and_then(|v| v.as_u64()).unwrap_or(0);
    let sb_c = o.get("state_block_cheap").and_then(|v| v.as_u64()).unwrap_or(0);
    let sb_e = o.get("state_block_expensive").and_then(|v| v.as_u64()).unwrap_or(0);
    let last = |k: &str| -> Value {
        let st = o.get(k).cloned().unwrap_or(Value::Null);
        json!({
            "block_number": st.get("block_number"),
            "log_index": st.get("log_index"),
            "tx_hash": st.get("tx_hash"),
        })
    };
    json!({
        "SANITY_high_gross_over_notional": high_gross,
        "SANITY_low_swaps": low_swaps,
        "SANITY_any": high_gross.unwrap_or(false) || low_swaps,
        "gross_usd": gross,
        "net_usd": net,
        "notional_usd": notional,
        "gross_over_notional": ratio,
        "threshold_gross_over_notional": p.max_gross_over_notional,
        "threshold_min_swaps_per_pool": p.min_swaps_per_pool,
        "swaps_in_run_cheap": swaps_cheap,
        "swaps_in_run_expensive": swaps_exp,
        "local_window_age_blocks": o.get("local_window_age_blocks"),
        "state_age_blocks_cheap": trigger_block.saturating_sub(sb_c),
        "state_age_blocks_expensive": trigger_block.saturating_sub(sb_e),
        "last_swap_cheap": last("pool_state_cheap_pre_quote"),
        "last_swap_expensive": last("pool_state_expensive_pre_quote"),
        "flashloan_asset": o.get("flashloan_asset"),
        "venue_cheap": o.get("venue_cheap"),
        "venue_expensive": o.get("venue_expensive"),
    })
}

/// seq(->block) -> feed frame arrival (mono ns). First arrival wins. Owned by the hot
/// thread; the feed side only ever `try_send`s into a bounded channel.
pub struct FeedArrivals {
    map: HashMap<u64, u64>,
    max_seen: u64,
    pub offset: i64,
}

impl FeedArrivals {
    pub fn new(offset: i64) -> Self {
        Self { map: HashMap::with_capacity(4096), max_seen: 0, offset }
    }

    pub fn insert(&mut self, seq: u64, recv_ns: u64) {
        let blk = (seq as i64 + self.offset).max(0) as u64;
        self.map.entry(blk).or_insert(recv_ns);
        self.max_seen = self.max_seen.max(blk);
        if self.map.len() > 32768 {
            let min_keep = self.max_seen.saturating_sub(16384);
            self.map.retain(|&k, _| k >= min_keep);
        }
    }

    pub fn get(&self, block: u64) -> Option<u64> {
        self.map.get(&block).copied()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rh_replay::types::format_hex_float;

    #[test]
    fn hex_float_round_trip() {
        for v in [0.0, 1.0, -1.0, 11.91, 25.0, 1e-9, 123456.789, 5e-324, 1e300] {
            let s = format_hex_float(v);
            let back = parse_hex_float(&s).unwrap_or_else(|| panic!("parse {s}"));
            assert_eq!(back.to_bits(), v.to_bits(), "{v} via {s}");
        }
    }

    #[test]
    fn percentile_nearest_rank() {
        let v: Vec<i64> = (1..=100).collect();
        assert_eq!(percentile_sorted(&v, 0.5), Some(50));
        assert_eq!(percentile_sorted(&v, 0.99), Some(99));
        assert_eq!(percentile_sorted(&[], 0.5), None);
    }

    #[test]
    fn summarize_flags_degenerate() {
        let j = summarize_signed(&[1, 2, 3]);
        assert_eq!(j["status"], "DEGENERATE");
        let big: Vec<i64> = (0..40).collect();
        assert_eq!(summarize_signed(&big)["status"], "OK");
    }

    #[test]
    fn top_slow_keeps_largest() {
        let mut t = TopSlow::new(3);
        for us in [5u64, 1, 9, 7, 3, 8] {
            t.offer(us, || SlowSignal {
                block: 0,
                log_index: 0,
                pool_cheap: String::new(),
                pool_expensive: String::new(),
                outcome: String::new(),
                recv_to_gate_us: us,
                phases: Phases::default(),
            });
        }
        let got: Vec<u64> = t
            .sorted_json()
            .iter()
            .map(|v| v["recv_to_gate_us"].as_u64().unwrap())
            .collect();
        assert_eq!(got, vec![9, 8, 7]);
    }

    fn order(pc: &str, pe: &str, blk: u64, dir: u8, amt: &str, gross: f64, asset: &str) -> Value {
        json!({
            "pool_cheap": pc, "pool_expensive": pe, "detected_at_block": blk,
            "direction": dir, "flashloan_amount_wei": amt, "flashloan_asset": asset,
            "gross_profit_usd": format_hex_float(gross),
            "est_net_profit_usd": format_hex_float(gross - 0.1),
            "eth_price_usd_used": format_hex_float(2000.0),
            "trigger_block": blk, "state_block_cheap": blk - 2, "state_block_expensive": blk,
            "local_window_age_blocks": 3,
        })
    }

    #[test]
    fn accounting_reconciles_and_flags_dups() {
        let mut a = OrderAccounting::default();
        let o1 = order("0xa", "0xb", 10, 0, "25000000", 1.0, "USDG");
        assert!(!a.observe("order", Some(&o1)));
        // same quote key (pair reversed) -> duplicate
        let o2 = order("0xb", "0xa", 10, 0, "25000000", 1.0, "USDG");
        assert!(a.observe("order", Some(&o2)));
        // different amount -> not a quote dup but same pair+block
        let o3 = order("0xa", "0xb", 10, 0, "30000000", 1.0, "USDG");
        assert!(!a.observe("order", Some(&o3)));
        assert!(!a.observe("order", None));
        assert!(!a.observe("DEDUP_UNCHANGED_STATE", None));
        assert!(!a.observe("PARTIAL_GRID", None));
        assert_eq!(a.outcome_order, 4);
        assert_eq!(a.order_present, 3);
        assert_eq!(a.outcome_order_no_payload, 1);
        assert_eq!(a.pair_blocks_with_multiple_orders(), 1);
        let j = a.to_json(3, Some((4, 3)));
        assert_eq!(j["identity_outcome_eq_payload_plus_nopayload"], true);
        assert_eq!(j["diff_gate_outcome_order_minus_emitted"], 1);
        assert_eq!(j["diff_order_payload_minus_emitted"], 0);
        assert_eq!(j["orders_that_would_actually_be_emitted"], 2);
        assert_eq!(j["decisions_jsonl_recount"]["matches_in_memory_outcome_order"], true);
    }

    #[test]
    fn sanity_flags_follow_data() {
        let p = SanityParams { max_gross_over_notional: 0.05, min_swaps_per_pool: 5 };
        // 11.91 gross on 25 USDG -> 47.6% -> flagged
        let hi = order("0xa", "0xb", 10, 0, "25000000", 11.91, "USDG");
        let r = sanity_row(&hi, 10, 10, &p);
        assert_eq!(r["SANITY_high_gross_over_notional"], true);
        assert_eq!(r["SANITY_low_swaps"], false);
        assert_eq!(r["state_age_blocks_cheap"], 2);
        // 0.5 on 25 -> 2% -> not flagged; low swaps flagged
        let lo = order("0xa", "0xb", 10, 0, "25000000", 0.5, "USDG");
        let r = sanity_row(&lo, 2, 10, &p);
        assert_eq!(r["SANITY_high_gross_over_notional"], false);
        assert_eq!(r["SANITY_low_swaps"], true);
        // WETH notional uses the order's eth price: 0.0125 WETH * 2000 = 25
        let w = order("0xa", "0xb", 10, 0, "12500000000000000", 1.0, "WETH");
        assert!((order_notional_usd(&w).unwrap() - 25.0).abs() < 1e-9);
    }

    #[test]
    fn feed_arrivals_first_wins_and_offsets() {
        let mut f = FeedArrivals::new(-1);
        f.insert(101, 5);
        f.insert(101, 9);
        assert_eq!(f.get(100), Some(5));
        assert_eq!(f.get(101), None);
    }

    fn sig() -> ReplaySignal {
        use rh_core::detect::MispriceSignal;
        let pid = rh_replay::types::PoolId::Address([1u8; 20]);
        ReplaySignal::new(
            MispriceSignal {
                pool_cheap: pid,
                pool_expensive: pid,
                pair: ([0u8; 20], [0u8; 20]),
                price_cheap: 1.0,
                price_expensive: 1.0,
                gap_bps: 0.0,
                hurdle_bps: 0.0,
                excess_bps: 0.0,
                fee_cheap_bps: 0.0,
                fee_expensive_bps: 0.0,
                usd_volume_cheap: 0.0,
                usd_volume_expensive: 0.0,
                block_number: 1,
                detected_local_monotonic_ns: 0,
                warmup: false,
            },
            "order".to_string(),
            None,
            None,
        )
    }

    #[test]
    fn phases_are_differences_and_none_when_not_reached() {
        let mut s = sig();
        s.t_after_judge_gates = Some(12_000);
        s.t_after_window_lookup = Some(15_000);
        s.t_after_prescreen = Some(40_000);
        let p = phases_for(&s, 10_000, 7, 8, 9);
        assert_eq!(p.judge_pre_gates_us, Some(2));
        assert_eq!(p.window_lookup_us, Some(3));
        assert_eq!(p.prescreen_us, Some(25));
        assert_eq!(p.post_gates_build_us, None, "post gates not reached must be None, not 0");
        assert_eq!((p.ingest_wait_us, p.convert_decode_us, p.pump_us), (7, 8, 9));
        // a signal that left before the window phase has no later phases
        let mut early = sig();
        early.t_after_judge_gates = Some(12_000);
        let p = phases_for(&early, 10_000, 0, 0, 0);
        assert_eq!((p.window_lookup_us, p.prescreen_us), (None, None));
    }
}
