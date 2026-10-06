use rh_core::amm_state::PoolStateStore;
use rh_core::types::{
    format_address, format_b256, parse_address, parse_b256, parse_hex_float, LogRef, PoolId,
    PoolMeta,
};
use ruint::aliases::U256;
use serde::Deserialize;
use smallvec::SmallVec;
use std::collections::HashMap;
use std::fs::File;
use std::io::BufReader;
use std::path::Path;
use std::str::FromStr;

#[derive(Deserialize)]
struct RawMeta {
    token0: String,
    token1: String,
    fee: Option<u32>,
    is_v3: bool,
    is_v4: bool,
}

#[derive(Deserialize)]
struct RawLog {
    address: Option<String>,
    topics: Option<Vec<String>>,
    data: Option<String>,
    #[serde(rename = "blockNumber")]
    block_number: Option<String>,
    #[serde(rename = "logIndex")]
    log_index: Option<String>,
    #[serde(rename = "transactionIndex")]
    transaction_index: Option<String>,
    #[serde(rename = "transactionHash")]
    transaction_hash: Option<String>,
    #[serde(default)]
    removed: bool,
}

#[derive(Deserialize)]
struct ExpCounters {
    skipped_unknown_pool: u64,
    skipped_undecodable: u64,
    skipped_stale_out_of_order: u64,
    last_seen_block: Option<u64>,
}

#[derive(Deserialize)]
struct ExpState {
    pool: String,
    venue: String,
    pair: Vec<String>,
    price: String,
    block_number: u64,
    tx_hash: Option<String>,
    log_index: Option<u64>,
    updated_local_monotonic_ns: u64,
    updated_wall_utc: String,
    reserve0: Option<String>,
    reserve1: Option<String>,
    sqrt_price_x96: Option<String>,
    liquidity: Option<String>,
    tick: Option<i32>,
    logs_in_block: u64,
    block_to_local_latency_ms: Option<String>,
    update_count: u64,
    tx_index: Option<u64>,
    v4_swap_fee_zfo: Option<u32>,
    v4_swap_fee_ofz: Option<u32>,
    reserve_source_tx: Option<String>,
    reserve_source_log_index: Option<u64>,
    reserve_source_block: Option<u64>,
}

#[derive(Deserialize)]
struct Step {
    log: RawLog,
    received_mono_ns: u64,
    expected_state: Option<ExpState>,
    counters: ExpCounters,
}

#[derive(Deserialize)]
struct Sequence {
    seq_id: String,
    pool_meta: HashMap<String, RawMeta>,
    steps: Vec<Step>,
}

fn parse_hex_u64(s: Option<&str>) -> u64 {
    match s {
        Some(v) => {
            let clean = v.strip_prefix("0x").unwrap_or(v);
            u64::from_str_radix(clean, 16).unwrap_or(0)
        }
        None => 0,
    }
}

#[test]
fn test_amm_state_differential_vectors() {
    let vector_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("vectors")
        .join("amm_state.json");
    let file = File::open(&vector_path).expect("Could not open amm_state.json");
    let reader = BufReader::new(file);
    let sequences: Vec<Sequence> =
        serde_json::from_reader(reader).expect("Failed to parse amm_state.json");

    let total_seqs = sequences.len();
    assert!(total_seqs >= 200, "Sequence count below 200: {}", total_seqs);

    let mut pass_seqs = 0usize;
    let mut total_steps = 0usize;
    let mut pass_steps = 0usize;

    for seq in sequences.iter() {
        // Build pool_meta
        let mut meta_map: HashMap<PoolId, PoolMeta> = HashMap::new();
        for (pool_str, raw_m) in &seq.pool_meta {
            let pid = match PoolId::from_str(pool_str) {
                Ok(p) => p,
                Err(_) => continue,
            };
            let t0 = parse_address(&raw_m.token0).unwrap_or([0u8; 20]);
            let t1 = parse_address(&raw_m.token1).unwrap_or([0u8; 20]);
            meta_map.insert(
                pid,
                PoolMeta {
                    token0: t0,
                    token1: t1,
                    fee: raw_m.fee,
                    is_v3: raw_m.is_v3,
                    is_v4: raw_m.is_v4,
                    tick_spacing: None,
                    hooks: None,
                    usd_volume: None,
                    factory: None,
                },
            );
        }

        let mut store = PoolStateStore::new(meta_map);

        for (step_idx, step) in seq.steps.iter().enumerate() {
            total_steps += 1;

            let addr = step
                .log
                .address
                .as_deref()
                .and_then(|a| parse_address(a).ok())
                .unwrap_or([0u8; 20]);

            let mut topics: SmallVec<[[u8; 32]; 4]> = SmallVec::new();
            if let Some(ref raw_topics) = step.log.topics {
                for t in raw_topics {
                    if let Ok(b) = parse_b256(t) {
                        topics.push(b);
                    }
                }
            }

            let data_bytes = step
                .log
                .data
                .as_deref()
                .and_then(|d| {
                    let clean = d.strip_prefix("0x").unwrap_or(d);
                    hex::decode(clean).ok()
                })
                .unwrap_or_default();

            let block = parse_hex_u64(step.log.block_number.as_deref());
            let log_index = parse_hex_u64(step.log.log_index.as_deref());
            let tx_index = parse_hex_u64(step.log.transaction_index.as_deref());
            let tx_hash = step
                .log
                .transaction_hash
                .as_deref()
                .and_then(|h| parse_b256(h).ok())
                .unwrap_or([0u8; 32]);

            let log_ref = LogRef {
                address: addr,
                topics,
                data: &data_bytes,
                block,
                log_index,
                tx_index,
                removed: step.log.removed,
                tx_hash,
            };

            let res = store.update_from_log_with_wall(&log_ref, step.received_mono_ns, 0.0).cloned();

            // Assert counters
            assert_eq!(
                store.skipped_unknown_pool, step.counters.skipped_unknown_pool,
                "Seq {} step {}: skipped_unknown_pool mismatch: {} != {}",
                seq.seq_id, step_idx, store.skipped_unknown_pool, step.counters.skipped_unknown_pool
            );
            assert_eq!(
                store.skipped_undecodable, step.counters.skipped_undecodable,
                "Seq {} step {}: skipped_undecodable mismatch: {} != {}",
                seq.seq_id, step_idx, store.skipped_undecodable, step.counters.skipped_undecodable
            );
            assert_eq!(
                store.skipped_stale_out_of_order, step.counters.skipped_stale_out_of_order,
                "Seq {} step {}: skipped_stale_out_of_order mismatch: {} != {}",
                seq.seq_id, step_idx, store.skipped_stale_out_of_order, step.counters.skipped_stale_out_of_order
            );
            assert_eq!(
                store.last_seen_block, step.counters.last_seen_block,
                "Seq {} step {}: last_seen_block mismatch: {:?} != {:?}",
                seq.seq_id, step_idx, store.last_seen_block, step.counters.last_seen_block
            );

            // Assert state
            match (res, &step.expected_state) {
                (None, None) => {}
                (Some(st), Some(exp)) => {
                    assert_eq!(
                        st.pool.to_hex().to_lowercase(),
                        exp.pool.to_lowercase(),
                        "Seq {} step {}: pool mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.venue.to_string(),
                        exp.venue,
                        "Seq {} step {}: venue mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        format_address(&st.pair.0),
                        exp.pair[0].to_lowercase(),
                        "Seq {} step {}: pair[0] mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        format_address(&st.pair.1),
                        exp.pair[1].to_lowercase(),
                        "Seq {} step {}: pair[1] mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.price.to_bits(),
                        parse_hex_float(&exp.price).unwrap().to_bits(),
                        "Seq {} step {}: price float bit mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.block_number, exp.block_number,
                        "Seq {} step {}: block_number mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.tx_hash.map(|h| format_b256(&h)),
                        exp.tx_hash.as_ref().map(|s| s.to_lowercase()),
                        "Seq {} step {}: tx_hash mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.log_index, exp.log_index,
                        "Seq {} step {}: log_index mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.updated_local_monotonic_ns, exp.updated_local_monotonic_ns,
                        "Seq {} step {}: monotonic_ns mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.updated_wall_utc.to_bits(),
                        parse_hex_float(&exp.updated_wall_utc).unwrap().to_bits(),
                        "Seq {} step {}: wall_utc bit mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.reserve0,
                        exp.reserve0.as_ref().map(|s| U256::from_str(s).unwrap()),
                        "Seq {} step {}: reserve0 mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.reserve1,
                        exp.reserve1.as_ref().map(|s| U256::from_str(s).unwrap()),
                        "Seq {} step {}: reserve1 mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.sqrt_price_x96,
                        exp.sqrt_price_x96
                            .as_ref()
                            .map(|s| U256::from_str(s).unwrap()),
                        "Seq {} step {}: sqrt_price_x96 mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.liquidity,
                        exp.liquidity
                            .as_ref()
                            .map(|s| U256::from_str(s).unwrap()),
                        "Seq {} step {}: liquidity mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.tick, exp.tick,
                        "Seq {} step {}: tick mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.logs_in_block, exp.logs_in_block,
                        "Seq {} step {}: logs_in_block mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.update_count, exp.update_count,
                        "Seq {} step {}: update_count mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.tx_index, exp.tx_index,
                        "Seq {} step {}: tx_index mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.block_to_local_latency_ms.map(|f| f.to_bits()),
                        exp.block_to_local_latency_ms.as_ref().map(|s| parse_hex_float(s).unwrap().to_bits()),
                        "Seq {} step {}: latency mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.v4_swap_fee_zfo, exp.v4_swap_fee_zfo,
                        "Seq {} step {}: v4_swap_fee_zfo mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.v4_swap_fee_ofz, exp.v4_swap_fee_ofz,
                        "Seq {} step {}: v4_swap_fee_ofz mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.reserve_source_tx.map(|h| format_b256(&h)),
                        exp.reserve_source_tx.as_ref().map(|s| s.to_lowercase()),
                        "Seq {} step {}: reserve_source_tx mismatch",
                        seq.seq_id,
                        step_idx
                    );
                    assert_eq!(
                        st.reserve_source_log_index, exp.reserve_source_log_index,
                        "Seq {} step {}: reserve_source_log_index mismatch",
                        seq.seq_id, step_idx
                    );
                    assert_eq!(
                        st.reserve_source_block, exp.reserve_source_block,
                        "Seq {} step {}: reserve_source_block mismatch",
                        seq.seq_id, step_idx
                    );
                }
                (Some(_), None) => {
                    panic!("Seq {} step {}: expected None, got Some(PoolState)", seq.seq_id, step_idx);
                }
                (None, Some(_)) => {
                    panic!("Seq {} step {}: expected Some(PoolState), got None", seq.seq_id, step_idx);
                }
            }

            pass_steps += 1;
        }

        pass_seqs += 1;
    }

    println!(
        "amm_state pass counts: sequences {}/{}, individual logs {}/{}",
        pass_seqs, total_seqs, pass_steps, total_steps
    );
    assert_eq!(pass_seqs, total_seqs);
    assert_eq!(pass_steps, total_steps);
}
