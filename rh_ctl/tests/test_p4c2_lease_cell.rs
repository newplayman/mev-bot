//! Item 11: LeaseCell (word-packed lease over the word-wise atomic SeqLock) and lease_id >64 refusal.
use rh_ctl::gate::{LeaseCell, LeaseSnapshot};
use std::panic::{catch_unwind, AssertUnwindSafe};

#[test]
fn lease_snapshot_pack_roundtrip_edge_values() {
    let mut id = [0u8; 64];
    for (i, b) in id.iter_mut().enumerate() {
        *b = (i as u8).wrapping_mul(7).wrapping_add(1);
    }
    for (active, len, orders, spend, gas) in [
        (true, 64usize, u32::MAX, u128::MAX, u128::MAX),
        (false, 0, 0, 0, 0),
        (true, 1, 1, 1u128 << 64, (1u128 << 64) - 1),
    ] {
        let s = LeaseSnapshot {
            active,
            lease_id_bytes: id,
            lease_id_len: len,
            orders_left: orders,
            spend_left_wei: spend,
            max_gas_wei_per_order: gas,
            ttl_s: u64::MAX,
            expiry_monotonic_ns: 0xDEAD_BEEF_0000_0001,
            nonce_expected: u64::MAX - 1,
        };
        assert_eq!(LeaseSnapshot::from_words(&s.to_words()), s);
    }
}

#[test]
fn lease_cell_modify_returns_value_and_panic_does_not_wedge() {
    let cell = LeaseCell::new(LeaseSnapshot { orders_left: 3, ..Default::default() });
    let r = cell.modify(|l| {
        l.orders_left -= 1;
        l.orders_left
    });
    assert_eq!(r, 2);
    let p = catch_unwind(AssertUnwindSafe(|| {
        cell.modify(|l| {
            l.orders_left = 99;
            panic!("injected");
        })
    }));
    assert!(p.is_err());
    assert_eq!(cell.read().orders_left, 2, "panicking closure must not publish");
    cell.modify(|l| l.orders_left = 7);
    assert_eq!(cell.read().orders_left, 7, "cell still writable after a panic");
}

