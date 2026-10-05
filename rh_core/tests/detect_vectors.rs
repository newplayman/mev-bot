use rh_core::amm_state::PoolState;
use rh_core::detect::judge_pair;
use rh_core::types::{parse_hex_float, PoolId, Venue};
use serde::Deserialize;
use std::fs::File;
use std::io::BufReader;
use std::path::Path;
use std::str::FromStr;

#[derive(Deserialize)]
struct ExpSignal {
    cheap: String,
    expensive: String,
    p_cheap: String,
    p_expensive: String,
    gap: String,
    hurdle: String,
    excess: String,
    fc: String,
    fe: String,
    vc: String,
    ve: String,
    blk: u64,
    mono: u64,
}

#[derive(Deserialize)]
struct DetectVectorEntry {
    pa: String,
    pb: String,
    ba: u64,
    bb: u64,
    ma: u64,
    mb: u64,
    fa: String,
    fb: String,
    va: String,
    vb: String,
    max_ex: String,
    min_vol: String,
    exp: Option<ExpSignal>,
}

#[test]
fn test_detect_differential_vectors() {
    let vector_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("vectors")
        .join("detect.json");
    let file = File::open(&vector_path).expect("Could not open detect.json");
    let reader = BufReader::new(file);
    let entries: Vec<DetectVectorEntry> = serde_json::from_reader(reader).expect("Failed to parse detect.json");

    let total = entries.len();
    assert!(total >= 20000, "Vector count below threshold: {}", total);

    let mut pass_count = 0usize;

    for (i, entry) in entries.iter().enumerate() {
        let p1 = parse_hex_float(&entry.pa).unwrap();
        let p2 = parse_hex_float(&entry.pb).unwrap();
        let fee_a = parse_hex_float(&entry.fa).unwrap();
        let fee_b = parse_hex_float(&entry.fb).unwrap();
        let vol_a = parse_hex_float(&entry.va).unwrap();
        let vol_b = parse_hex_float(&entry.vb).unwrap();
        let max_excess = parse_hex_float(&entry.max_ex).unwrap();
        let min_vol = parse_hex_float(&entry.min_vol).unwrap();

        let pool_a = PoolId::from_str("0x0000000000000000000000000000000000000001").unwrap();
        let pool_b = PoolId::from_str("0x0000000000000000000000000000000000000002").unwrap();
        let pair = ([0u8; 20], [1u8; 20]);

        // Construct minimal PoolState for state_a and state_b
        let state_a = PoolState {
            pool: if let Some(ref exp) = entry.exp {
                PoolId::from_str(if exp.cheap != exp.expensive && exp.cheap.ends_with('1') { &exp.cheap } else { &exp.expensive }).unwrap_or(pool_a)
            } else {
                pool_a
            },
            venue: Venue::V2,
            pair,
            price: p1,
            block_number: entry.ba,
            tx_hash: None,
            log_index: Some(0),
            updated_local_monotonic_ns: entry.ma,
            updated_wall_utc: 0.0,
            reserve0: None,
            reserve1: None,
            sqrt_price_x96: None,
            liquidity: None,
            tick: None,
            logs_in_block: 1,
            block_to_local_latency_ms: None,
            update_count: 1,
            tx_index: Some(0),
            v4_swap_fee_zfo: None,
            v4_swap_fee_ofz: None,
            reserve_source_tx: None,
            reserve_source_log_index: None,
            reserve_source_block: None,
        };

        let state_b = PoolState {
            pool: if let Some(ref exp) = entry.exp {
                PoolId::from_str(if exp.cheap != exp.expensive && exp.cheap.ends_with('2') { &exp.cheap } else { &exp.expensive }).unwrap_or(pool_b)
            } else {
                pool_b
            },
            venue: Venue::V3,
            pair,
            price: p2,
            block_number: entry.bb,
            tx_hash: None,
            log_index: Some(0),
            updated_local_monotonic_ns: entry.mb,
            updated_wall_utc: 0.0,
            reserve0: None,
            reserve1: None,
            sqrt_price_x96: None,
            liquidity: None,
            tick: None,
            logs_in_block: 1,
            block_to_local_latency_ms: None,
            update_count: 1,
            tx_index: Some(0),
            v4_swap_fee_zfo: None,
            v4_swap_fee_ofz: None,
            reserve_source_tx: None,
            reserve_source_log_index: None,
            reserve_source_block: None,
        };

        let result = judge_pair(
            &state_a,
            &state_b,
            fee_a,
            fee_b,
            vol_a,
            vol_b,
            max_excess,
            min_vol,
        );

        match (&result, &entry.exp) {
            (None, None) => {}
            (Some(sig), Some(exp)) => {
                assert_eq!(
                    sig.price_cheap.to_bits(),
                    parse_hex_float(&exp.p_cheap).unwrap().to_bits(),
                    "Case {}: price_cheap bit mismatch",
                    i
                );
                assert_eq!(
                    sig.price_expensive.to_bits(),
                    parse_hex_float(&exp.p_expensive).unwrap().to_bits(),
                    "Case {}: price_expensive bit mismatch",
                    i
                );
                assert_eq!(
                    sig.gap_bps.to_bits(),
                    parse_hex_float(&exp.gap).unwrap().to_bits(),
                    "Case {}: gap_bps bit mismatch",
                    i
                );
                assert_eq!(
                    sig.hurdle_bps.to_bits(),
                    parse_hex_float(&exp.hurdle).unwrap().to_bits(),
                    "Case {}: hurdle_bps bit mismatch",
                    i
                );
                assert_eq!(
                    sig.excess_bps.to_bits(),
                    parse_hex_float(&exp.excess).unwrap().to_bits(),
                    "Case {}: excess_bps bit mismatch",
                    i
                );
                assert_eq!(
                    sig.fee_cheap_bps.to_bits(),
                    parse_hex_float(&exp.fc).unwrap().to_bits(),
                    "Case {}: fee_cheap_bps bit mismatch",
                    i
                );
                assert_eq!(
                    sig.fee_expensive_bps.to_bits(),
                    parse_hex_float(&exp.fe).unwrap().to_bits(),
                    "Case {}: fee_expensive_bps bit mismatch",
                    i
                );
                assert_eq!(
                    sig.usd_volume_cheap.to_bits(),
                    parse_hex_float(&exp.vc).unwrap().to_bits(),
                    "Case {}: usd_volume_cheap bit mismatch",
                    i
                );
                assert_eq!(
                    sig.usd_volume_expensive.to_bits(),
                    parse_hex_float(&exp.ve).unwrap().to_bits(),
                    "Case {}: usd_volume_expensive bit mismatch",
                    i
                );
                assert_eq!(
                    sig.block_number, exp.blk,
                    "Case {}: block_number mismatch: {} != {}",
                    i, sig.block_number, exp.blk
                );
                assert_eq!(
                    sig.detected_local_monotonic_ns, exp.mono,
                    "Case {}: detected_ns mismatch: {} != {}",
                    i, sig.detected_local_monotonic_ns, exp.mono
                );
                assert!(!sig.warmup, "Case {}: warmup must default to false", i);
            }
            (Some(_), None) => {
                panic!("Case {}: expected None, got Some(MispriceSignal)", i);
            }
            (None, Some(_)) => {
                panic!("Case {}: expected Some(MispriceSignal), got None", i);
            }
        }

        pass_count += 1;
    }

    println!("detect pass count: {}/{}", pass_count, total);
    assert_eq!(pass_count, total);
}
