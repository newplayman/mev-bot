//! Census `--record-all` pipeline tests (offline, synthetic corpus built in-test).
//!
//! The expected values here are derived from the scenario construction (which pool is hooked,
//! which pair has a persistence entry, ...), never by re-running the implementation's own logic.

use rh_replay::config::Config;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::{LogOutcome, Pipeline};
use rh_replay::types::{PairPersistenceEntry, PairPersistenceTable, RawLog, TaxCache};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::Write;

const WETH: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
const V2_SYNC: &str = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1";
const V4_SWAP: &str = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f";
const PM: &str = "0x8366a39cc670b4001a1121b8f6a443a643e40951";
const V4_ID: &str = "0x00000000000000000000000000000000000000000000000000000000000000c4";

fn tok(n: u8) -> String {
    format!("0x{:040x}", n)
}
fn addr(c: char) -> String {
    format!("0x{}", c.to_string().repeat(40))
}

fn v2_pool(a: &str, t0: &str, t1: &str) -> Value {
    json!({"pool": a, "token0": t0, "token1": t1, "fee": null, "is_v3": false, "is_v4": false,
           "tick_spacing": null, "hooks": null, "usd_volume": 50000.0,
           "factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f",
           "fee_bps": 30.0, "fee_ok": true, "venue": "uniswap_v2"})
}

fn watchlist() -> Value {
    let (p1, p2, p3) = (tok(1), tok(2), tok(3));
    let mut pools = serde_json::Map::new();
    // pair 1: two plain V2 pools (A, B)
    pools.insert(addr('a'), v2_pool(&addr('a'), &p1, WETH));
    pools.insert(addr('b'), v2_pool(&addr('b'), &p1, WETH));
    // pair 2: two plain V2 pools (C, D), pair has a persistence entry that blocks it
    pools.insert(addr('c'), v2_pool(&addr('c'), &p2, WETH));
    pools.insert(addr('d'), v2_pool(&addr('d'), &p2, WETH));
    // pair 3: V2 pool E + hooked V4 pool
    pools.insert(addr('e'), v2_pool(&addr('e'), &p3, WETH));
    pools.insert(addr('f'), v2_pool(&addr('f'), &tok(4), WETH));
    pools.insert(addr('9'), v2_pool(&addr('9'), &tok(4), WETH));
    // pair 5: V3 pool X (no window anywhere in these tests) vs V2 pool Y, persistence-blocked
    pools.insert(addr('7'), json!({"pool": addr('7'), "token0": tok(5), "token1": WETH, "fee": 500,
        "is_v3": true, "is_v4": false, "tick_spacing": 10, "hooks": null, "usd_volume": 50000.0,
        "factory": null, "fee_bps": 5.0, "fee_ok": true, "venue": "uniswap_v3"}));
    pools.insert(addr('8'), v2_pool(&addr('8'), &tok(5), WETH));
    pools.insert(
        V4_ID.to_string(),
        json!({"pool": V4_ID, "token0": p3, "token1": WETH, "fee": 3000, "is_v3": false,
               "is_v4": true, "tick_spacing": 60,
               "hooks": "0x000000000000000000000000000000000000dead",
               "usd_volume": 50000.0, "factory": null, "fee_bps": 30.0, "fee_ok": true,
               "venue": "uniswap_v4"}),
    );
    json!({"_meta": {}, "v3_onchain_fee_venues": [], "pools": pools,
        "pair_index": [
            {"pair": [p1, WETH], "pools": [addr('a'), addr('b')]},
            {"pair": [p2, WETH], "pools": [addr('c'), addr('d')]},
            {"pair": [p3, WETH], "pools": [addr('e'), V4_ID]},
            {"pair": [tok(4), WETH], "pools": [addr('f'), addr('9')]},
            {"pair": [tok(5), WETH], "pools": [addr('7'), addr('8')]},
        ]})
}

fn word(v: u128) -> String {
    format!("{:064x}", v)
}

fn sync_log(a: &str, r0: u128, r1: u128, blk: u64, idx: u64) -> Value {
    json!({"address": a, "topics": [V2_SYNC], "data": format!("0x{}{}", word(r0), word(r1)),
           "blockNumber": blk, "logIndex": idx, "transactionIndex": idx + 7,
           "transactionHash": format!("0x{:064x}", blk * 1000 + idx), "removed": false})
}

fn v3_log(a: &str, sqrt: u128, blk: u64, idx: u64) -> Value {
    let data = format!("0x{}{}{:064x}{}{}", word(0), word(0), sqrt, word(1_000_000_000), word(0));
    json!({"address": a, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
           "data": data, "blockNumber": blk, "logIndex": idx, "transactionIndex": 4,
           "transactionHash": format!("0x{:064x}", blk * 1000 + idx), "removed": false})
}

fn v4_log(sqrt: u128, blk: u64, idx: u64) -> Value {
    // data words: amount0, amount1, sqrtPriceX96, liquidity, tick, fee
    let data = format!(
        "0x{}{}{:064x}{}{}{}",
        word(0),
        word(0),
        sqrt,
        word(1_000_000_000),
        word(0),
        word(3000)
    );
    json!({"address": PM, "topics": [V4_SWAP, V4_ID, format!("0x{:064x}", 1u8)], "data": data,
           "blockNumber": blk, "logIndex": idx, "transactionIndex": 3,
           "transactionHash": format!("0x{:064x}", blk * 1000 + idx), "removed": false})
}

/// token1(WETH)/token0 price = r1/r0.
fn corpus() -> Vec<Value> {
    let big = 1_000_000_000_000_000_000_000_000u128; // 1e24
    let mut v = Vec::new();
    // pair 1: A price 100, B price 101 (1% gap) -> a real signal chain, plus a duplicate Sync
    v.push(sync_log(&addr('a'), big, big * 100, 100, 1));
    v.push(sync_log(&addr('b'), big, big * 101, 100, 2));
    v.push(sync_log(&addr('b'), big, big * 101, 100, 3)); // unchanged state, same block -> dedup
    // pair 2: persistence-blocked
    v.push(sync_log(&addr('c'), big, big * 100, 100, 4));
    v.push(sync_log(&addr('d'), big, big * 101, 100, 5));
    // pair 3: hooked V4 pool H (price 100.? via sqrt) vs V2 pool E (price 100)
    v.push(sync_log(&addr('e'), big, big * 100, 100, 6));
    // sqrt = sqrt(101) * 2^96 ~= 10.0498756 * 2^96
    let sqrt = (100_498_756u128 << 96) / 10_000_000;
    v.push(v4_log(sqrt, 100, 7));
    // next block: pair 1 moves again
    v.push(sync_log(&addr('a'), big, big * 102, 101, 1));
    v.push(sync_log(&addr('b'), big, big * 101, 101, 2));
    // pair 2 again, twice with identical state: both stay persistence-blocked (indices 9, 10)
    v.push(sync_log(&addr('d'), big, big * 101, 101, 3));
    v.push(sync_log(&addr('d'), big, big * 101, 101, 4));
    // pair 4: 61 bps gap against a 60 bps (2 x 30) hurdle -> excess ~1 bps < min_effective_excess 3
    v.push(sync_log(&addr('f'), big * 10000, big * 1_000_000, 102, 1));
    v.push(sync_log(&addr('9'), big * 10000, big * 1_000_000 + big * 6100, 102, 2));
    // pair 5: Y price 100 (index 13), then V3 swap on X at price ~101 (index 14)
    v.push(sync_log(&addr('8'), big, big * 100, 103, 1));
    v.push(v3_log(&addr('7'), (100_498_756u128 << 96) / 10_000_000, 103, 2));
    v
}

fn write_watchlist() -> tempfile::NamedTempFile {
    let mut f = tempfile::NamedTempFile::new().unwrap();
    f.write_all(serde_json::to_string(&watchlist()).unwrap().as_bytes()).unwrap();
    f
}

fn persistence() -> PairPersistenceTable {
    let key = PairPersistenceTable::make_pair_key(&addr('c'), &addr('d'));
    let mut entries = HashMap::new();
    entries.insert(
        PairPersistenceTable::make_pair_key(&addr('7'), &addr('8')),
        PairPersistenceEntry { close_le1_frac: Some(0.9), p_duration_le1: None, duration_p50: Some(5.0), insufficient: false },
    );
    entries.insert(
        key,
        PairPersistenceEntry {
            close_le1_frac: Some(0.9),
            p_duration_le1: None,
            duration_p50: Some(5.0),
            insufficient: false,
        },
    );
    PairPersistenceTable { entries }
}

struct RunOut {
    /// (log idx, gate_outcome, estimate?, order?, serialized signal)
    signals: Vec<(u64, Value)>,
    stats: Value,
    signals_detected: u64,
    digest: String,
}

fn run(record_all: Option<u64>) -> RunOut {
    run_with(record_all, Config::default(), persistence())
}

fn run_with(record_all: Option<u64>, cfg: Config, pers: PairPersistenceTable) -> RunOut {
    run_setup(record_all, cfg, pers, &|_| {})
}

fn run_setup(record_all: Option<u64>, cfg: Config, pers: PairPersistenceTable, setup: &dyn for<'p> Fn(&mut Pipeline<'p>)) -> RunOut {
    let wf = write_watchlist();
    let wl = load_watchlist(wf.path()).unwrap();
    let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), pers, Some(2000.0));
    if let Some(cap) = record_all {
        pl.set_record_all(cap);
    }
    setup(&mut pl);
    let mut signals = Vec::new();
    for (i, l) in corpus().into_iter().enumerate() {
        let raw: RawLog = serde_json::from_value(l).unwrap();
        let dl = raw.decode().unwrap();
        if let LogOutcome::Applied { signals: sigs, .. } = pl.handle_log(&dl) {
            for s in sigs {
                signals.push((i as u64, serde_json::to_value(&s).unwrap()));
            }
        }
    }
    RunOut {
        signals,
        stats: serde_json::to_value(&pl.scheduler_stats).unwrap(),
        signals_detected: pl.stats.signals_detected,
        digest: pl.decision_state_digest(),
    }
}

fn outcome(v: &Value) -> &str {
    v["gate_outcome"].as_str().unwrap()
}

#[test]
fn off_mode_serialization_has_no_record_all_fields() {
    let off = run(None);
    assert!(!off.signals.is_empty(), "scenario must produce signals");
    for (_, s) in &off.signals {
        let o = s.as_object().unwrap();
        for k in ["would_block", "hook_unmodeled", "record_all_capped"] {
            assert!(!o.contains_key(k), "off mode leaked field {k}");
        }
        assert!(s["estimate"].get("leg_tick_spans").is_none(), "off mode leaked leg_tick_spans");
    }
}

#[test]
fn scenario_covers_expected_off_mode_outcomes() {
    // Independent expectation from the scenario construction.
    let off = run(None);
    let outs: Vec<(u64, String)> =
        off.signals.iter().map(|(i, s)| (*i, outcome(s).to_string())).collect();
    // log 1 (B sync) -> real signal that reaches order
    assert!(outs.contains(&(1, "order".to_string())), "{outs:?}");
    // log 2 (B duplicate) -> dedup
    assert!(outs.contains(&(2, "DEDUP_UNCHANGED_STATE".to_string())), "{outs:?}");
    // log 4 (D sync) -> persistence
    assert!(outs.contains(&(4, "PAIR_PERSISTENCE_LOW".to_string())), "{outs:?}");
    // log 6 (V4 hooked) -> hooked
    assert!(outs.contains(&(6, "signals_skipped_hooked".to_string())), "{outs:?}");
}

#[test]
fn record_all_does_not_change_gate_outcomes_orders_or_state() {
    let off = run(None);
    let on = run(Some(500));
    assert_eq!(off.signals.len(), on.signals.len());
    for ((i0, a), (i1, b)) in off.signals.iter().zip(on.signals.iter()) {
        assert_eq!(i0, i1);
        assert_eq!(outcome(a), outcome(b), "gate_outcome changed at log {i0}");
        assert_eq!(a["order"], b["order"], "order changed at log {i0}");
        assert_eq!(a["signal"], b["signal"], "signal changed at log {i0}");
        // an estimate present in off mode must be unchanged in on mode
        if !a["estimate"].is_null() {
            // record-all adds only `leg_tick_spans` to ok estimates; everything else is identical
            let mut be = b["estimate"].clone();
            let had = be.as_object_mut().unwrap().remove("leg_tick_spans");
            assert_eq!(a["estimate"], be, "estimate changed at log {i0}");
            assert_eq!(had.is_some(), a["estimate"]["ok"] == json!(true), "spans iff ok at log {i0}");
        }
    }
    // no decision-affecting state / counters moved (bootstrap queue stats, rate/dedup buckets, ...)
    assert_eq!(off.stats, on.stats, "scheduler_stats changed with record-all");
    assert_eq!(off.signals_detected, on.signals_detected);
    assert_eq!(off.digest, on.digest, "decision-affecting scheduler state changed with record-all");
}

#[test]
fn hooked_signal_has_estimate_and_hook_unmodeled() {
    let on = run(Some(500));
    let (_, s) = on.signals.iter().find(|(i, _)| *i == 6).expect("hooked signal");
    assert_eq!(outcome(s), "signals_skipped_hooked");
    assert_eq!(s["hook_unmodeled"], json!(true));
    assert!(s["estimate"].is_object(), "hooked signal must carry an estimate: {s}");
    assert_eq!(s["would_block"][0], json!("signals_skipped_hooked"));
    assert!(s["order"].is_null());
    // non-hooked signals never carry the flag
    for (i, s) in &on.signals {
        if *i != 6 {
            assert!(s.get("hook_unmodeled").is_none(), "unexpected hook flag at {i}");
        }
    }
}

#[test]
fn persistence_blocked_signal_has_would_block_and_estimate() {
    let on = run(Some(500));
    let (_, s) = on.signals.iter().find(|(i, _)| *i == 4).expect("persistence signal");
    assert_eq!(outcome(s), "PAIR_PERSISTENCE_LOW");
    let wb: Vec<&str> = s["would_block"].as_array().unwrap().iter().map(|x| x.as_str().unwrap()).collect();
    assert_eq!(wb[0], "PAIR_PERSISTENCE_LOW", "first would_block must be the first blocker");
    assert!(s["estimate"].is_object(), "must carry an estimate: {s}");
    assert!(s.get("record_all_capped").is_none());
    assert!(s["order"].is_null());
}

#[test]
fn dedup_signal_keeps_first_blocker_and_gets_estimate() {
    let on = run(Some(500));
    let (_, s) = on.signals.iter().find(|(i, _)| *i == 2).expect("dedup signal");
    assert_eq!(outcome(s), "DEDUP_UNCHANGED_STATE");
    assert_eq!(s["would_block"][0], json!("DEDUP_UNCHANGED_STATE"));
    assert!(s["estimate"].is_object());
}

#[test]
fn cap_zero_marks_every_extra_computation_capped() {
    let off = run(None);
    let on = run(Some(0));
    // gate decisions are unchanged even when everything extra is capped
    for ((_, a), (_, b)) in off.signals.iter().zip(on.signals.iter()) {
        assert_eq!(outcome(a), outcome(b));
        assert_eq!(a["order"], b["order"]);
    }
    let mut capped = 0;
    for ((_, a), (i, b)) in off.signals.iter().zip(on.signals.iter()) {
        // signals that off-mode blocked BEFORE any estimate existed need an extra computation
        let pre_estimate_block = a["estimate"].is_null() && a["order"].is_null();
        if pre_estimate_block {
            assert_eq!(b["record_all_capped"], json!(true), "log {i} should be capped");
            assert!(b["estimate"].is_null(), "capped signal must not carry an estimate");
            assert!(!b["would_block"].as_array().unwrap().is_empty());
            capped += 1;
        } else {
            assert!(b.get("record_all_capped").is_none(), "log {i} must not be flagged");
        }
    }
    assert!(capped >= 3, "scenario has dedup+persistence+hooked, got {capped}");
}

#[test]
fn record_all_leaves_no_dedup_memory_behind() {
    // Pair 2 is persistence-blocked in off mode, so no dedup memo exists for it. If the extra
    // (record-all) path wrote one, the repeated identical signal at index 10 would additionally
    // list DEDUP_UNCHANGED_STATE in would_block.
    let on = run(Some(500));
    for idx in [4u64, 9, 10] {
        let (_, s) = on.signals.iter().find(|(i, _)| *i == idx).unwrap_or_else(|| panic!("no signal at {idx}"));
        assert_eq!(s["would_block"], json!(["PAIR_PERSISTENCE_LOW"]), "log {idx}: {s}");
        assert!(s["estimate"].is_object());
    }
}

#[test]
fn eff_excess_drop_is_named_min_effective_excess_in_would_block_only() {
    let off = run(None);
    let on = run(Some(500));
    // log index 11 = second sync of pair 4 (corpus position)
    let (i, a) = off.signals.iter().find(|(_, s)| s["estimate"].is_object() && outcome(s) == "order" && s["order"].is_null()).expect("eff-excess dropped signal in off mode");
    assert_eq!(outcome(a), "order");
    let (_, b) = on.signals.iter().find(|(j, _)| j == i).unwrap();
    assert_eq!(outcome(b), "order", "gate_outcome must stay exactly `order`");
    assert!(b["order"].is_null(), "no order field for a dropped signal");
    assert_eq!(b["would_block"], json!(["MIN_EFFECTIVE_EXCESS"]));
    assert!(!b["would_block"].to_string().contains("\"order\""));
}

fn est_of(r: &RunOut, idx: u64) -> Value {
    r.signals.iter().find(|(i, _)| *i == idx).unwrap_or_else(|| panic!("no signal at {idx}")).1["estimate"].clone()
}

fn strip_order(mut e: Value) -> Value {
    // the normal path attaches order-derived keys only when an order was built
    if let Some(o) = e.as_object_mut() {
        o.retain(|k, _| !k.contains("order"));
    }
    e
}

#[test]
fn extra_estimate_equals_normal_path_estimate_persistence() {
    // record-all with persistence blocking vs normal path with persistence disabled
    let on = run(Some(500));
    let mut cfg = Config::default();
    cfg.max_pair_close_le1_frac = 1.0; // disables the LE1 persistence rule
    let normal = run_with(None, cfg, PairPersistenceTable::default());
    let extra = est_of(&on, 4);
    let norm = est_of(&normal, 4);
    assert!(extra.is_object() && norm.is_object());
    let (obj_e, obj_n) = (extra.as_object().unwrap(), norm.as_object().unwrap());
    assert_eq!(obj_e["leg_tick_spans"], json!([]), "V2/V2 pair has no V3/V4 legs");
    assert!(obj_e.len() >= 3, "estimate must be a real estimate: {extra}");
    // every field the extra path produced is identical in the normal path (hex floats included)
    for (k, v) in obj_e {
        if k == "leg_tick_spans" {
            continue;
        }
        assert_eq!(Some(v), obj_n.get(k), "field {k} differs: extra={extra} normal={norm}");
    }
    for k in ["amount_in", "expected_gross_profit", "expected_net_profit_usd", "direction"] {
        assert!(obj_e.contains_key(k), "missing {k}");
    }
}

#[test]
fn extra_estimate_equals_normal_path_estimate_hooked() {
    let on = run(Some(500));
    let mut cfg = Config::default();
    cfg.skip_hooked_signals = false;
    let normal = run_with(None, cfg, persistence());
    let extra = est_of(&on, 6);
    let norm = est_of(&normal, 6);
    assert!(extra.is_object() && norm.is_object(), "extra={extra} normal={norm}");
    assert_eq!(strip_order(extra), strip_order(norm));
}

fn v4_key() -> String {
    V4_ID.to_string()
}

#[test]
fn window_cause_never_requested_when_no_window_exists() {
    let on = run(Some(500));
    let (_, s) = on.signals.iter().find(|(i, _)| *i == 14).expect("pair 5 signal");
    assert_eq!(outcome(s), "PAIR_PERSISTENCE_LOW");
    assert_eq!(s["estimate"]["ok"], json!(false), "V3 pool has no window: {s}");
    assert_eq!(s["ra_window_cause"], json!("NEVER_REQUESTED"));
    // hooked pool: estimate refused for hooks (not a window problem) -> no window cause
    let (_, h) = on.signals.iter().find(|(i, _)| *i == 6).unwrap();
    assert!(h.get("ra_window_cause").is_none(), "{h}");
    // signals whose estimate is ok never carry a cause
    for (i, s) in &on.signals {
        if *i != 14 {
            assert!(s.get("ra_window_cause").is_none(), "unexpected cause at {i}: {s}");
        }
    }
    // off mode never emits it
    for (_, s) in &run(None).signals {
        assert!(s.get("ra_window_cause").is_none());
    }
}

#[test]
fn window_cause_bootstrap_failed_when_uninitialized_window_recorded() {
    use rh_quote::LocalTickWindow;
    use rh_replay::window::LocalWindow;
    let on = run_setup(Some(500), Config::default(), persistence(), &|pl| {
        let win = LocalTickWindow {
            initialized: false,
            init_reason: "SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED".to_string(),
            ..Default::default()
        };
        pl.lss.windows.insert(addr('7'), LocalWindow::new(win));
    });
    let (_, s) = on.signals.iter().find(|(i, _)| *i == 14).unwrap();
    assert_eq!(s["ra_window_cause"], json!("BOOTSTRAP_FAILED"), "{s}");
}

#[test]
fn window_cause_in_flight_when_bootstrap_pending() {
    let on = run_setup(Some(500), Config::default(), persistence(), &|pl| {
        pl.test_mark_in_flight(&addr('7'));
    });
    let (_, s) = on.signals.iter().find(|(i, _)| *i == 14).unwrap();
    assert_eq!(s["ra_window_cause"], json!("IN_FLIGHT"), "{s}");
}

#[test]
fn window_cause_refresh_suppressed_classifier() {
    use rh_quote::LocalTickWindow;
    use rh_replay::types::PoolId;
    use rh_replay::window::LocalWindow;
    let wf = write_watchlist();
    let wl = load_watchlist(wf.path()).unwrap();
    let cfg = Config::default();
    let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), persistence(), Some(2000.0));
    let pid: PoolId = V4_ID.parse().unwrap();
    pl.lss.windows.insert(
        v4_key(),
        LocalWindow::new(LocalTickWindow { initialized: true, ..Default::default() }),
    );
    // existing initialized window, estimate says the range is incomplete: refresh was suppressed
    assert_eq!(
        pl.classify_window_cause(&[pid], "STATE_RANGE_INCOMPLETE: tick outside window"),
        Some("REFRESH_SUPPRESSED")
    );
    // initialized window + NOT_INITIALIZED-style reason on that pool -> no uninitialized pool to blame
    assert_eq!(pl.classify_window_cause(&[pid], "NO_LOCAL_TICK_WINDOW"), None);
    // unrelated failure reasons are not window causes
    assert_eq!(pl.classify_window_cause(&[pid], "UNVERIFIED_V2_FEE:x"), None);
}

#[test]
fn census_eager_hooked_appends_hooked_after_normal_set() {
    // watchlist with a normal V3 pool + hooked V4 pool in one pair
    let t0 = tok(1);
    let v3 = addr('3');
    let hooked = "0x".to_string() + &"d4".repeat(32);
    let wl_json = json!({"_meta": {}, "v3_onchain_fee_venues": [], "pools": {
        v3.clone(): {"pool": v3, "token0": t0, "token1": WETH, "fee": 500, "is_v3": true, "is_v4": false,
            "tick_spacing": 10, "hooks": null, "usd_volume": 1.0e5, "factory": null, "fee_bps": 5.0,
            "fee_ok": true, "venue": "uniswap_v3"},
        "0x".to_string() + &"a1".repeat(32): {"pool": "0x".to_string() + &"a1".repeat(32), "token0": t0, "token1": WETH,
            "fee": 3000, "is_v3": false, "is_v4": true, "tick_spacing": 60, "hooks": null,
            "usd_volume": 1.0e5, "factory": null, "fee_bps": 30.0, "fee_ok": true, "venue": "uniswap_v4"},
        hooked.clone(): {"pool": hooked, "token0": t0, "token1": WETH, "fee": 3000, "is_v3": false, "is_v4": true,
            "tick_spacing": 60, "hooks": "0x000000000000000000000000000000000000dead",
            "usd_volume": 1.0e5, "factory": null, "fee_bps": 30.0, "fee_ok": true, "venue": "uniswap_v4"},
    }, "pair_index": [{"pair": [t0, WETH], "pools": [v3, "0x".to_string() + &"a1".repeat(32), hooked]}]});
    let mut f = tempfile::NamedTempFile::new().unwrap();
    f.write_all(wl_json.to_string().as_bytes()).unwrap();
    let wl = load_watchlist(f.path()).unwrap();
    let cfg = Config::default();
    let mk = |on: bool| {
        let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), Some(2000.0));
        pl.set_census_eager_hooked(on);
        pl.live_eager_order()
    };
    let off = mk(false);
    let on = mk(true);
    let hk = "0x".to_string() + &"d4".repeat(32);
    assert_eq!(off.len(), 2, "hooked pool never in the normal eager set: {off:?}");
    assert!(!off.contains(&hk));
    assert_eq!(&on[..2], &off[..], "normal eager order must be unchanged and first");
    assert_eq!(on.len(), 3);
    assert_eq!(on[2], hk, "hooked pool appended last");
}
