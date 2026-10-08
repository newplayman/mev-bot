//! Shared test support: produces REAL Pipeline orders by driving `rh_replay::pipeline::Pipeline` (the same code
//! the live engine runs) with in-repo synthetic V2 Sync logs. Nothing here is derived from golden JSON.
#![allow(dead_code)]

use rh_replay::config::{Config, OrdersPerLog};
use rh_replay::compare::Local2DedupTicket;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::{LogOutcome, Pipeline};
use rh_replay::types::{PairPersistenceTable, RawLog, TaxCache};
use serde_json::{json, Value};
use std::path::Path;

pub const WETH: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
pub const USDG: &str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168";
pub const POOL_A: &str = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
pub const POOL_B: &str = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
const SYNC_TOPIC: &str = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1";

pub(crate) fn watchlist_json() -> Value {
    let pool = |addr: &str, vol: f64| {
        json!({"pool": addr, "token0": WETH, "token1": USDG, "fee": null, "is_v3": false, "is_v4": false,
               "tick_spacing": null, "hooks": null, "usd_volume": vol, "factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f",
               "fee_bps": 30.0, "fee_ok": true, "venue": "uniswap_v2"})
    };
    json!({
        "_meta": {"total_pools": 2, "total_pairs": 1},
        "v3_onchain_fee_venues": [],
        "pools": {POOL_A: pool(POOL_A, 500000.0), POOL_B: pool(POOL_B, 500000.0)},
        "pair_index": [{"pair": [WETH, USDG], "pools": [POOL_A, POOL_B]}]
    })
}

fn word(n: u128) -> String {
    format!("{:064x}", n)
}

pub(crate) fn sync_log(pool: &str, block: u64, log_index: u64, r0: u128, r1: u128, tx_byte: u8) -> RawLog {
    RawLog {
        block_hash: None,
        address: Some(pool.to_string()),
        topics: vec![SYNC_TOPIC.to_string()],
        data: Some(format!("0x{}{}", word(r0), word(r1))),
        block_number: Some(json!(format!("0x{:x}", block))),
        log_index: Some(json!(format!("0x{:x}", log_index))),
        transaction_index: Some(json!("0x0")),
        transaction_hash: Some(format!("0x{}", hex::encode([tx_byte; 32]))),
        removed: Some(false),
        recv_ns: Some(1_000_000 * log_index),
        recv_wall: None,
        recv_wall_bits: None,
    }
}

/// Runs the Pipeline over two V2 Sync logs (pool B priced ~1.5% above pool A) and returns every emitted order
/// (the `ReplaySignal::order` Values, exactly as `rh-engine` hands them to `OrderPath::handle_order`).
pub fn real_pipeline_orders(tmp: &Path, tax_json: &str, block: u64) -> Vec<Value> {
    let wl_path = tmp.join("real_wl.json");
    std::fs::write(&wl_path, watchlist_json().to_string()).unwrap();
    let tax_path = tmp.join("real_tax.json");
    std::fs::write(&tax_path, tax_json).unwrap();
    let wl = load_watchlist(&wl_path).expect("watchlist");
    let tax = TaxCache::load_from_file(&tax_path).expect("tax");
    let cfg = Config {
        watchlist: wl_path.clone(),
        tax_cache: Some(tax_path),
        orders_per_log: OrdersPerLog::Best1,
        ..Default::default()
    };
    let mut pl = Pipeline::new(&cfg, &wl, None, tax, PairPersistenceTable::default(), Some(3000.0));
    let mut orders = Vec::new();
    // 10 WETH / 30_000 USDG(6 dec) vs 10 WETH / 30_450 USDG
    for raw in [
        sync_log(POOL_A, block, 1, 10_000_000_000_000_000_000, 30_000_000_000, 0x11),
        sync_log(POOL_B, block, 2, 10_000_000_000_000_000_000, 30_450_000_000, 0x22),
    ] {
        let decoded = raw.decode().expect("decode");
        let out = pl.handle_log(&decoded);
        if std::env::var("RH_PROTO_DEBUG").is_ok() {
            match &out {
                LogOutcome::Applied { signals, .. } => {
                    for s in signals {
                        eprintln!("SIGNAL gate_outcome={} est={:?}", s.gate_outcome, s.estimate);
                    }
                    eprintln!("applied, {} signals", signals.len());
                }
                _ => eprintln!("not applied"),
            }
        }
        if let LogOutcome::Applied { signals, .. } = out {
            for s in signals {
                if let Some(o) = s.order {
                    orders.push(o);
                }
            }
        }
    }
    orders
}

/// Produces the same real Best1 winner while retaining its process-local B′ ticket for the
/// test-mock runner result-hook E2E. The ticket is never serialized by ReplaySignal itself.
pub fn real_pipeline_winner_with_ticket(
    tmp: &Path,
    tax_json: &str,
    block: u64,
    gate_in_flight_at_estimate: bool,
) -> (Value, Local2DedupTicket) {
    let wl_path = tmp.join("ticket_real_wl.json");
    std::fs::write(&wl_path, watchlist_json().to_string()).unwrap();
    let tax_path = tmp.join("ticket_real_tax.json");
    std::fs::write(&tax_path, tax_json).unwrap();
    let wl = load_watchlist(&wl_path).expect("watchlist");
    let tax = TaxCache::load_from_file(&tax_path).expect("tax");
    let cfg = Config {
        watchlist: wl_path,
        tax_cache: Some(tax_path),
        orders_per_log: OrdersPerLog::Best1,
        ..Default::default()
    };
    let mut pl = Pipeline::new(&cfg, &wl, None, tax, PairPersistenceTable::default(), Some(3000.0));
    pl.set_winner_dedup_on_sent(true);
    pl.set_gate_in_flight_reader(std::sync::Arc::new(move || gate_in_flight_at_estimate));
    for raw in [
        sync_log(POOL_A, block, 1, 10_000_000_000_000_000_000, 30_000_000_000, 0x11),
        sync_log(POOL_B, block, 2, 10_000_000_000_000_000_000, 30_450_000_000, 0x22),
    ] {
        if let LogOutcome::Applied { signals, .. } = pl.handle_log(&raw.decode().expect("decode")) {
            for signal in signals {
                if let (Some(order), Some(ticket)) = (signal.order, signal.local2_dedup_ticket) {
                    return (order, ticket);
                }
            }
        }
    }
    panic!("fixture Pipeline did not emit a winner with a deferred ticket");
}

/// Tax cache with tokenBase=WETH KNOWN and zero on both V2 pairs (cache key format of `TaxCache::lookup`).
pub fn tax_known_zero_json() -> String {
    let now_s = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    json!({"tax_results": {
        format!("{}|V2_PAIR|{}", WETH, POOL_A): {
            "status": "OK",
            "probed_at": now_s,
            "rule_version": 1,
            "deficit_bps": 0.0
        },
        format!("{}|V2_PAIR|{}", WETH, POOL_B): {
            "status": "OK",
            "probed_at": now_s,
            "rule_version": 1,
            "deficit_bps": 0.0
        },
    }})
    .to_string()
}

/// Tax cache with tokenBase=WETH expired beyond TTL (probed_at = now - expired_age_s).
pub fn tax_stale_expired_json(expired_age_s: u64) -> String {
    let now_s = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let probed_at_s = now_s.saturating_sub(expired_age_s);
    json!({"tax_results": {
        format!("{}|V2_PAIR|{}", WETH, POOL_A): {
            "status": "OK",
            "probed_at": probed_at_s,
            "rule_version": 1,
            "deficit_bps": 0.0
        },
        format!("{}|V2_PAIR|{}", WETH, POOL_B): {
            "status": "OK",
            "probed_at": probed_at_s,
            "rule_version": 1,
            "deficit_bps": 0.0
        },
    }})
    .to_string()
}

