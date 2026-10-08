//! N2: guard observation for REAL Pipeline orders (rh_replay `Pipeline` output, not golden-derived).
//!
//! Python reference (git show 8eef5af:tools/shadow/pipeline.py, `executor_version == "v2"` block) builds
//! `guard_observed` from the local window state `self.store.states[pool]`; the Rust Pipeline serializes the SAME
//! state object into `pool_state_{cheap,expensive}_pre_quote` (rh_replay replay.rs `serialize_pool_state(st_c)`).
//! These tests pin the adapter's derivation to that state, field by field, and its fail-closed cases.

mod common;

use rh_engine::order_adapter::{derive_guard_observation, order_to_submit_input, AdapterInput, OrderAdapterConfig};
use serde_json::{json, Value};

const HEAD: u64 = 80_507_010;

fn one_real_order() -> Value {
    let d = tempfile::tempdir().unwrap();
    let mut orders = common::real_pipeline_orders(d.path(), &common::tax_known_zero_json(), HEAD);
    assert_eq!(orders.len(), 1);
    orders.remove(0)
}

#[test]
fn real_pipeline_order_has_no_guard_fields_and_derivation_matches_state() {
    let o = one_real_order();
    assert!(o.get("guard_observed").is_none() && o.get("guard_status").is_none());
    let g = derive_guard_observation(&o).expect("derivable from a real order");
    assert_eq!(g.len(), 2);
    for (obs, (pool_key, st_key)) in g.iter().zip([
        ("pool_cheap", "pool_state_cheap_pre_quote"),
        ("pool_expensive", "pool_state_expensive_pre_quote"),
    ]) {
        let st = &o[st_key];
        assert_eq!(obs["pool"], o[pool_key]);
        assert_eq!(obs["kind"], 1, "v2 pool => kind 1");
        assert_eq!(obs["reserve0"], st["reserve0"]);
        assert_eq!(obs["reserve1"], st["reserve1"]);
        assert_eq!(obs["block"], st["block_number"]);
        assert_eq!(obs["log_index"], st["log_index"]);
        assert!(obs.get("value").is_none());
    }
    // cheap = A (reserve1 30_000_000_000), expensive = B (30_450_000_000): values come from state, not constants
    assert_eq!(g[0]["reserve1"], "30000000000");
    assert_eq!(g[1]["reserve1"], "30450000000");
}

#[test]
fn derivation_is_meta_driven_and_fails_closed() {
    let o = one_real_order();
    // v3 leg: kind 2 from sqrt_price_x96
    let mut v3 = o.clone();
    v3["venue_expensive"] = json!("v3");
    v3["pool_state_expensive_pre_quote"]["sqrt_price_x96"] = json!("4000000000000000000000000");
    let g = derive_guard_observation(&v3).unwrap();
    assert_eq!(g[1]["kind"], 2);
    assert_eq!(g[1]["value"], "4000000000000000000000000");
    // v4 leg: kind 3
    let mut v4 = v3.clone();
    v4["venue_expensive"] = json!("v4");
    assert_eq!(derive_guard_observation(&v4).unwrap()[1]["kind"], 3);
    // v3 leg WITHOUT sqrt price (data present for v2 only) => None, even though reserves exist (meta-driven)
    let mut bad = o.clone();
    bad["venue_cheap"] = json!("v3");
    assert!(derive_guard_observation(&bad).is_none());
    // v2 leg with a null reserve => None
    let mut nr = o.clone();
    nr["pool_state_cheap_pre_quote"]["reserve1"] = Value::Null;
    assert!(derive_guard_observation(&nr).is_none());
    // missing state / unknown venue / missing venue => None
    let mut ms = o.clone();
    ms.as_object_mut().unwrap().remove("pool_state_expensive_pre_quote");
    assert!(derive_guard_observation(&ms).is_none());
    let mut uv = o.clone();
    uv["venue_cheap"] = json!("curve");
    assert!(derive_guard_observation(&uv).is_none());
    let mut nv = o.clone();
    nv.as_object_mut().unwrap().remove("venue_cheap");
    assert!(derive_guard_observation(&nv).is_none());
}

fn plan_cfg_json() -> Value {
    json!({
        "executor_version": "v2",
        "min_effective_excess_bps": 3.0,
        "v2_guard_band": "profit_band",
        "v2_guard_residual_cap": "on",
        "v2_guard_residual_gas": "once",
        "max_amount_in_by_asset": {
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "10000000000000000000",
            "0x38b2d137f8646b2b48981442c5b967d8f4bc9243": "500000000",
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "500000000"
        },
        "quote_tokens": {
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,
            "0x38b2d137f8646b2b48981442c5b967d8f4bc9243": 6,
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6
        }
    })
}

fn plan_cfg() -> rh_plan::LivePlanConfig {
    rh_plan::LivePlanConfig::from_json_strict(&plan_cfg_json()).unwrap()
}

fn adapt(order: &Value) -> Result<rh_submit::SubmitInput, rh_engine::order_adapter::AdapterRefusal> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();
    let wl = rh_engine::PoolWhitelist::parse_str(
        r#"["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]"#,
    )
    .unwrap();
    let cfg = OrderAdapterConfig { eth_usd_start: Some(2705.0), ..Default::default() };
    let inp = AdapterInput {
        order,
        detected_at_utc: now,
        now_wall: now,
        head: HEAD,
        gas_price_wei: 20_126_000,
        nonce: 0,
        canonical_epoch: None,
        canonical_block_hash: None,
        lane: None,
    };
    order_to_submit_input(&inp, Some(&wl), &cfg, &plan_cfg(), &plan_cfg_json())
}

#[test]
fn real_pipeline_order_passes_adapter_and_underived_one_is_refused() {
    let o = one_real_order();
    let ok = adapt(&o);
    assert!(ok.is_ok(), "real Pipeline order must adapt: {:?}", ok.err());
    // Same order but with a leg whose state cannot be observed: fail closed with V2_GUARD_UNAVAILABLE
    let mut bad = o.clone();
    bad["pool_state_cheap_pre_quote"]["reserve0"] = Value::Null;
    let err = adapt(&bad).expect_err("unobservable leg must be refused");
    let txt = format!("{} {}", err.code, err.detail);
    assert!(txt.contains("V2_GUARD_UNAVAILABLE"), "unexpected refusal: {txt}");
}
