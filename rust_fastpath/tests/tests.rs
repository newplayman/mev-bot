use rh_fastpath::local_quote::{quote_leg_v3_v4_step_loop, StepLoopResult};
use rh_fastpath::seq_feed::{decode_l2_msg_tx_hashes_rust, L2DecodeResult};
use rh_fastpath::swapmath::*;
use rh_fastpath::tickmath::*;
use ruint::aliases::U256;

#[test]
fn test_tickmath_known_vectors() {
    // tick 0 -> sqrt ratio Q96 = 2^96
    let r0 = get_sqrt_ratio_at_tick(0).unwrap();
    let q96 = U256::from(1) << 96usize;
    assert_eq!(r0, q96);
    assert_eq!(get_tick_at_sqrt_ratio(r0).unwrap(), 0);

    // MIN_TICK
    let r_min = get_sqrt_ratio_at_tick(MIN_TICK).unwrap();
    assert_eq!(r_min, MIN_SQRT_RATIO);
    assert_eq!(get_tick_at_sqrt_ratio(r_min).unwrap(), MIN_TICK);

    // MAX_TICK is MAX_SQRT_RATIO, which is the upper exclusive bound for get_tick_at_sqrt_ratio
    let r_max = get_sqrt_ratio_at_tick(MAX_TICK).unwrap();
    assert_eq!(r_max, MAX_SQRT_RATIO);
    assert!(get_tick_at_sqrt_ratio(r_max).is_err());
    // MAX_TICK - 1 should roundtrip
    let r_prev = get_sqrt_ratio_at_tick(MAX_TICK - 1).unwrap();
    assert_eq!(get_tick_at_sqrt_ratio(r_prev).unwrap(), MAX_TICK - 1);

    // Out of bounds
    assert!(get_sqrt_ratio_at_tick(MIN_TICK - 1).is_err());
    assert!(get_sqrt_ratio_at_tick(MAX_TICK + 1).is_err());
    assert!(get_tick_at_sqrt_ratio(MIN_SQRT_RATIO - U256::from(1)).is_err());
    assert!(get_tick_at_sqrt_ratio(MAX_SQRT_RATIO).is_err());

    // Roundtrip across several ticks
    for &t in &[-800000, -100000, -1000, -1, 0, 1, 1000, 100000, 800000] {
        let r = get_sqrt_ratio_at_tick(t).unwrap();
        let t_back = get_tick_at_sqrt_ratio(r).unwrap();
        assert_eq!(t, t_back, "Failed roundtrip for tick {t}");
    }
}

#[test]
fn test_swapmath_vectors() {
    let r0 = get_sqrt_ratio_at_tick(0).unwrap();
    let r1 = get_sqrt_ratio_at_tick(100).unwrap();
    let liq = 10_000_000_000_000_000_000u128;

    let delta0 = get_amount0_delta(r0, r1, liq, true);
    assert!(delta0 > U256::ZERO);
    let delta1 = get_amount1_delta(r0, r1, liq, true);
    assert!(delta1 > U256::ZERO);

    // Next price from input
    let p_next0 = get_next_sqrt_price_from_input(r1, liq, delta0, true);
    assert!(p_next0 <= r1);

    // Compute swap step: partial step
    let (next_p, used, out, fee) = compute_swap_step(r0, r1, liq, U256::from(1000000), 500, false);
    assert_eq!(next_p, U256::from_str_radix("79228162514272256448387251056", 10).unwrap());
    assert_eq!(used, U256::from(1000000));
    assert_eq!(out, U256::from(999499));
    assert_eq!(fee, U256::from(500));

    // Full step to target
    let (next_p_full, _used_full, _out_full, _fee_full) =
        compute_swap_step(r0, r1, liq, delta1 * U256::from(2), 500, false);
    assert_eq!(next_p_full, r1);
}

#[test]
fn test_local_quote_step_loop() {
    let r0 = get_sqrt_ratio_at_tick(0).unwrap();
    let ticks = vec![-100, 0, 100];
    let liqs = vec![1000i128, 2000i128, 3000i128];

    let res: StepLoopResult = quote_leg_v3_v4_step_loop(
        r0,
        0,
        10_000_000_000_000u128,
        500,
        Some(10),
        -1000,
        1000,
        &ticks,
        &liqs,
        true,
        U256::from(5000),
        false,
    );
    assert!(res.ok);
    assert_eq!(res.reason, "OK");
    assert!(res.amount_out > U256::ZERO);
}

#[test]
fn test_seq_feed_decode() {
    // Empty message
    let r: L2DecodeResult = decode_l2_msg_tx_hashes_rust("");
    assert!(r.decode_error.is_some());
    assert!(r.decode_error.as_deref().unwrap().contains("empty L2 message"));

    // Invalid base64
    let r: L2DecodeResult = decode_l2_msg_tx_hashes_rust("A");
    assert!(r.decode_error.is_some());
    let err = r.decode_error.as_deref().unwrap();
    assert!(err.contains("base64") || err.contains("binascii"));

    // Single signed tx: kind 4 followed by dummy payload
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    let payload = vec![4u8, 1, 2, 3, 4];
    let b64 = STANDARD.encode(&payload);
    let r = decode_l2_msg_tx_hashes_rust(&b64);
    assert!(r.decode_error.is_none());
    assert_eq!(r.tx_hashes.len(), 1);
    assert!(r.tx_hashes[0].starts_with("0x"));
    assert_eq!(r.kind_counts.get(&4), Some(&1));

    // Batch nesting
    let mut batch_inner = vec![4u8, 10, 20];
    let mut batch_outer = vec![3u8];
    let len_bytes = (batch_inner.len() as u64).to_be_bytes();
    batch_outer.extend_from_slice(&len_bytes);
    batch_outer.append(&mut batch_inner);
    let b64_batch = STANDARD.encode(&batch_outer);
    let r_batch = decode_l2_msg_tx_hashes_rust(&b64_batch);
    assert!(r_batch.decode_error.is_none());
    assert_eq!(r_batch.tx_hashes.len(), 1);
    assert_eq!(r_batch.kind_counts.get(&3), Some(&1));
    assert_eq!(r_batch.kind_counts.get(&4), Some(&1));
}
