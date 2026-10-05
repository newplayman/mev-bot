mod common;

use common::create_test_signer;
use proptest::prelude::*;
use rh_signer::abi::{decode_execute_arb, decode_execute_arb_guarded, parse_leg_pool_id, parse_leg_pool_id_str};
use serde_json::Value;

// Proptest strategy for generating arbitrary bytes and calldata strings
fn arbitrary_calldata_strategy() -> impl Strategy<Value = String> {
    prop_oneof![
        // Completely random strings (including arbitrary UTF-8 and non-ASCII)
        any::<String>(),
        // Hex-like strings with "0x" prefix
        "[0-9a-fA-F]{0,1024}".prop_map(|s| format!("0x{}", s)),
        // Random strings with "0x" prefix
        any::<String>().prop_map(|s| format!("0x{}", s)),
        // Mutated executeArb / executeArbGuarded selector prefixes
        prop::collection::vec(any::<u8>(), 0..512).prop_map(|bytes| {
            let mut prefix = if bytes.len() % 2 == 0 {
                "0x38c73b70".to_string()
            } else {
                "0x5e24f239".to_string()
            };
            prefix.push_str(&hex::encode(bytes));
            prefix
        }),
    ]
}

// Proptest strategy for generating arbitrary tx JSON objects
fn arbitrary_tx_json_strategy() -> impl Strategy<Value = Value> {
    prop_oneof![
        // Arbitrary JSON values (scalars, arrays, null)
        any::<bool>().prop_map(Value::Bool),
        any::<i64>().prop_map(|n| Value::Number(n.into())),
        any::<String>().prop_map(Value::String),
        Just(Value::Null),
        // Well-formed JSON object with randomized fields
        (
            any::<i64>(),
            any::<i64>(),
            any::<i64>(),
            any::<String>(),
            any::<i64>(),
            any::<i64>(),
            any::<i64>(),
            any::<i64>(),
            arbitrary_calldata_strategy(),
        ).prop_map(|(t, cid, n, to, val, gas, mf, mp, data)| {
            serde_json::json!({
                "type": t,
                "chainId": cid,
                "nonce": n,
                "to": to,
                "value": val,
                "gas": gas,
                "maxFeePerGas": mf,
                "maxPriorityFeePerGas": mp,
                "data": data,
            })
        }),
    ]
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(10_000))]

    #[test]
    fn fuzz_calldata_and_tx_never_panics(
        calldata in arbitrary_calldata_strategy(),
        sim_calldata in prop::option::of(arbitrary_calldata_strategy()),
        tx_json in arbitrary_tx_json_strategy(),
        now in any::<f64>(),
        current_block in any::<i64>(),
        raw_bytes in prop::collection::vec(any::<u8>(), 0..600),
    ) {
        let signer = create_test_signer();

        // 1. validate_plan_calldata must NEVER panic
        let _ = signer.validate_plan_calldata(
            &calldata,
            now,
            current_block,
            None,
            sim_calldata.as_deref(),
        );

        // 2. assert_tx_json must NEVER panic
        let _ = signer.assert_tx_json(
            &tx_json,
            now,
            current_block,
            None,
            sim_calldata.as_deref(),
        );

        // 3. decode_execute_arb must NEVER panic
        let _ = decode_execute_arb(&raw_bytes);

        // 4. decode_execute_arb_guarded must NEVER panic
        let _ = decode_execute_arb_guarded(&raw_bytes);

        // 5. parse_leg_pool_id must NEVER panic
        let _ = parse_leg_pool_id(&raw_bytes);

        // 6. parse_leg_pool_id_str must NEVER panic
        let _ = parse_leg_pool_id_str(&calldata);
    }
}
