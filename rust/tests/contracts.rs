use rh_ats::{
    budget::{RateGate, byte_charge, inclusive_windows},
    config::Config,
    evidence::{Knowledge, coherent, independent_agreement},
    feed::{FeedDecoder, SequenceTracker, UnverifiedNitroDecoder},
    models::{Amount, PoolAdapter, UnimplementedPoolAdapter},
    request::{Anchor, ReadRequest, validate_read_payload},
    router::RpcPool,
    scheduler::CapitalScheduler,
    store::{Store, sqlite_wal_fixed},
};
use serde_json::json;
fn anchor() -> Anchor {
    Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "ab".repeat(32)),
        complete_prefix: true,
    }
}
fn cfg() -> Config {
    toml::from_str(include_str!("../../config/demo.toml")).unwrap()
}
fn knowledge() -> Knowledge {
    Knowledge {
        anchor: anchor(),
        received_at_ms: 10,
        validated_at_ms: 20,
        computed_at_ms: 30,
        boot_id: "boot-a".into(),
        gap: false,
    }
}

#[test]
fn config_demo_is_safe() {
    cfg().validate().unwrap();
}
#[test]
fn config_readonly_capture_rejects_mock() {
    let mut c = cfg();
    c.profile = "READONLY_CAPTURE".into();
    c.database = "data/observation/ats.sqlite".into();
    // cfg() has mock providers by default for DEMO profile
    assert!(c.validate().is_err());
    match c.validate() {
        Err(rh_ats::AtsError::Unsupported("MOCK_CAPTURE_NOT_ALLOWED")) => {}
        other => panic!("expected MOCK_CAPTURE_NOT_ALLOWED, got {:?}", other),
    }
}
#[test]
fn config_cannot_enable_broadcast() {
    let mut c = cfg();
    c.safety.broadcast_enabled = true;
    assert!(c.validate().is_err());
}
#[test]
fn config_cannot_enable_paid() {
    let mut c = cfg();
    c.safety.paid_authorized = true;
    assert!(c.validate().is_err());
}
#[test]
fn dashboard_cannot_bind_public() {
    let mut c = cfg();
    c.listen = "0.0.0.0:8787".into();
    assert!(c.validate().is_err());
}
#[test]
fn amount_json_is_string() {
    assert_eq!(
        serde_json::to_value(Amount::parse("500000000").unwrap()).unwrap(),
        json!("500000000")
    );
}
#[test]
fn amount_rejects_float() {
    assert!(Amount::parse("0.1").is_err());
}
#[test]
fn amount_rejects_u256_overflow() {
    assert!(Amount::parse(&"9".repeat(78)).is_err());
}
#[test]
fn amount_rejects_leading_zero() {
    assert!(Amount::parse("01").is_err());
}
#[test]
fn blocked_write_methods() {
    for m in [
        "eth_sendRawTransaction",
        "eth_sendTransaction",
        "eth_sign",
        "personal_sign",
        "wallet_sendCalls",
        "eth_sendBundle",
    ] {
        assert!(
            validate_read_payload(&json!({"jsonrpc":"2.0","id":1,"method":m,"params":[]})).is_err()
        );
    }
}
#[test]
fn mixed_batch_is_rejected() {
    assert!(validate_read_payload(&json!([{"jsonrpc":"2.0","method":"eth_chainId","params":[]},{"jsonrpc":"2.0","method":"eth_sendRawTransaction","params":[]}])).is_err());
}
#[test]
fn nested_batch_rejected() {
    assert!(
        validate_read_payload(&json!([[{"jsonrpc":"2.0","method":"eth_chainId","params":[]}]] ))
            .is_err()
    );
}
#[test]
fn block_key_includes_hash() {
    let a = anchor();
    let mut b = a.clone();
    b.block_hash = format!("0x{}", "cd".repeat(32));
    assert_ne!(
        ReadRequest::block_at(a, false).unwrap().key().unwrap(),
        ReadRequest::block_at(b, false).unwrap().key().unwrap()
    );
}
#[test]
fn identity_not_immutable_cached() {
    assert!(ReadRequest::identity().key().is_err());
}
#[test]
fn eip1898_call_is_pinned() {
    let r = ReadRequest::call_at(
        anchor(),
        &format!("0x{}", "11".repeat(20)),
        "0x",
        &format!("0x{}", "22".repeat(20)),
        false,
    )
    .unwrap();
    assert_eq!(r.payload()["params"][1]["requireCanonical"], true);
}
#[test]
fn windows_are_inclusive() {
    assert_eq!(
        inclusive_windows(0, 20, 10).unwrap(),
        vec![(0, 9), (10, 19), (20, 20)]
    );
}
#[test]
fn log_limit_zero_is_not_unlimited() {
    assert!(inclusive_windows(0, 1, 0).is_err());
}
#[test]
fn ws_budget_uses_correct_tariff() {
    assert_eq!(byte_charge(1000, 40000).unwrap(), 40_000_000);
}
#[test]
fn budget_overflow_rejected() {
    assert!(byte_charge(u64::MAX, 2).is_err());
}
#[test]
fn rate_scope_is_shared() {
    let mut r = RateGate::default();
    r.admit("account", 0, 100).unwrap();
    assert!(r.admit("account", 99, 100).is_err());
    assert!(r.admit("account", 100, 100).is_ok());
}
#[test]
fn cooldown_is_not_shortened() {
    let mut r = RateGate::default();
    r.cooldown("account", 1000);
    r.cooldown("account", 100);
    assert!(r.admit("account", 500, 0).is_err());
}
#[test]
fn no_future_knowledge() {
    assert!(knowledge().usable_at(29).is_err());
    assert!(knowledge().usable_at(30).is_ok());
}
#[test]
fn receipt_delay_moves_causal_time() {
    let mut k = knowledge();
    k.validated_at_ms = 3010;
    assert_eq!(k.causal_ready_ms(), 3010);
}
#[test]
fn gaps_block_evidence() {
    let mut k = knowledge();
    k.gap = true;
    assert!(k.usable_at(5000).is_err());
}
#[test]
fn mixed_anchors_rejected() {
    let a = knowledge();
    let mut b = a.clone();
    b.anchor.block_hash = format!("0x{}", "cd".repeat(32));
    assert!(coherent(&a, &b, 100).is_err());
}
#[test]
fn same_backend_not_independent() {
    assert!(
        !independent_agreement(&[("a".into(), "h".into()), ("a".into(), "h".into())], 2).unwrap()
    );
}
#[test]
fn dissent_blocks_agreement() {
    assert!(
        independent_agreement(&[("a".into(), "h".into()), ("b".into(), "j".into())], 2).is_err()
    );
}
#[test]
fn unknown_adapter_does_not_quote() {
    assert!(
        UnimplementedPoolAdapter
            .quote_exact_input(&Amount::parse("500").unwrap(), &anchor())
            .is_err()
    );
}
#[test]
fn unknown_feed_does_not_guess() {
    assert!(UnverifiedNitroDecoder.decode(b"{}").is_err());
}
#[test]
fn sequence_gap_recorded() {
    let mut t = SequenceTracker::default();
    t.observe(1).unwrap();
    assert!(t.observe(3).is_err());
    assert!(t.gap);
}
#[test]
fn capital_is_not_double_used() {
    let amount = Amount::parse("500").unwrap();
    let mut c = CapitalScheduler::new(amount.clone());
    assert!(c.try_select("a", &amount, 100, 1000).unwrap());
    assert!(!c.try_select("b", &amount, 101, 1000).unwrap());
    assert!(c.try_select("b", &amount, 1100, 1000).unwrap());
}
#[test]
fn duplicate_episode_not_income() {
    let amount = Amount::parse("500").unwrap();
    let mut c = CapitalScheduler::new(amount.clone());
    assert!(c.try_select("a", &amount, 0, 1).unwrap());
    assert!(!c.try_select("a", &amount, 100, 1).unwrap());
}
#[test]
fn lock_cannot_be_zero() {
    let a = Amount::parse("500").unwrap();
    assert!(
        CapitalScheduler::new(a.clone())
            .try_select("a", &a, 0, 0)
            .is_err()
    );
}
#[test]
fn wal_version_gate() {
    assert!(!sqlite_wal_fixed("3.51.2"));
    assert!(sqlite_wal_fixed("3.51.3"));
    assert!(sqlite_wal_fixed("3.50.7"));
    assert!(sqlite_wal_fixed("3.44.6"));
}
#[tokio::test]
async fn quota_survives_reopen() {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("demo.sqlite");
    let p = path.to_str().unwrap();
    let c = cfg();
    let q = &c.quotas[0];
    {
        let s = Store::open(p, false).await.unwrap();
        s.register_quota(q).await.unwrap();
        s.reserve(q, "p", "eth_call", q.hard_cap_micro_units, 1)
            .await
            .unwrap();
    }
    let s = Store::open(p, false).await.unwrap();
    s.register_quota(q).await.unwrap();
    assert_eq!(
        s.spent(&q.id, &q.period_id).await.unwrap(),
        q.hard_cap_micro_units
    );
    assert!(s.reserve(q, "p2", "eth_call", 1, 2).await.is_err());
}
#[tokio::test]
async fn cache_and_independent_verification() {
    let temp = tempfile::tempdir().unwrap();
    let p = temp.path().join("demo.sqlite");
    let c = cfg();
    let s = Store::open(p.to_str().unwrap(), false).await.unwrap();
    let mut r = RpcPool::new(c, s).await.unwrap();
    let first = r
        .read(ReadRequest::block_at(anchor(), false).unwrap(), None, false)
        .await
        .unwrap();
    let second = r
        .read(ReadRequest::block_at(anchor(), false).unwrap(), None, false)
        .await
        .unwrap();
    assert!(second.cache_hit);
    assert_eq!(first.observed_at_ms, second.observed_at_ms);
    let verify = r
        .read(
            ReadRequest::block_at(anchor(), true).unwrap(),
            Some(&first.failure_domain),
            false,
        )
        .await
        .unwrap();
    assert!(!verify.cache_hit);
    assert_ne!(verify.failure_domain, first.failure_domain);
}
