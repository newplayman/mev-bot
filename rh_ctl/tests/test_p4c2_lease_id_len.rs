//! Item 11b: lease_id longer than 64 bytes is refused (never silently truncated).
use rh_ctl::error::CtlError;
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::types::GrantLease;

fn grant(id: &str, nonce: u64) -> GrantLease {
    GrantLease {
        seq: 9,
        ts_ms: 1000,
        lease_id: id.to_string(),
        max_orders: 5,
        max_spend_wei: 5_000_000_000_000_000,
        max_gas_wei_per_order: 100_000_000_000_000,
        ttl_s: 60,
        nonce_expected: nonce,
    }
}

#[test]
fn grant_with_lease_id_over_64_bytes_is_refused_and_state_unchanged() {
    let env = TestGateEnv::new(0);
    let before = env.gate.current_lease_id();
    assert_eq!(before, "lease-test-01");

    let long65 = "x".repeat(65);
    match env.gate.grant_lease(&grant(&long65, 0)) {
        Err(CtlError::LeaseRefused(r)) => {
            assert!(r.contains("LEASE_ID_TOO_LONG"), "distinct reason expected, got {r}");
            assert!(r.contains("65"), "reason must carry the length: {r}");
        }
        other => panic!("65-byte lease_id must be refused, got {:?}", other.map(|a| a.lease_id)),
    }
    assert_eq!(env.gate.current_lease_id(), before, "refused grant must not change the lease");
}

#[test]
fn grant_with_exactly_64_bytes_is_accepted_and_revoke_matches() {
    let env = TestGateEnv::new(0);
    let id64 = "y".repeat(64);
    env.gate.grant_lease(&grant(&id64, 0)).expect("64 bytes is the maximum and must be accepted");
    assert_eq!(env.gate.current_lease_id(), id64);
    env.gate.revoke_lease(&id64, "test");
    assert!(!env.gate.lease_is_active(), "revoke with the full 64-byte id must match");
}

#[test]
fn multibyte_lease_id_is_measured_in_bytes() {
    let env = TestGateEnv::new(0);
    // 22 x 3-byte chars = 66 bytes (22 chars would pass a char-count check)
    let id = "漢".repeat(22);
    assert_eq!(id.len(), 66);
    assert!(matches!(env.gate.grant_lease(&grant(&id, 0)), Err(CtlError::LeaseRefused(_))));
}
