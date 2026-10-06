mod common;

use common::{create_test_signer, EXECUTOR_ADDRESS};
use proptest::prelude::*;
use rh_signer::abi::{
    decode_execute_arb, decode_execute_arb_guarded, encode_execute_arb,
    encode_execute_arb_guarded, parse_leg_pool_id, parse_leg_pool_id_str,
    EXECUTE_ARB_GUARDED_SELECTOR, EXECUTE_ARB_SELECTOR,
};
use rh_signer::types::{ArbPlan, PoolGuard};
use serde_json::Value;

// Proptest strategy for generating arbitrary bytes and calldata strings
#[allow(dead_code)]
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

// Strategy for generating arbitrary PoolGuard objects
fn arbitrary_pool_guard_strategy() -> impl Strategy<Value = PoolGuard> {
    (
        0u8..4u8,
        any::<[u8; 20]>(),
        any::<[u8; 32]>(),
        any::<[u8; 32]>(),
        any::<[u8; 32]>(),
        0u8..3u8,
    ).prop_map(|(kind, target, pool_id, lo, hi, which)| {
        PoolGuard {
            kind,
            target,
            pool_id,
            lo,
            hi,
            which,
        }
    })
}

// Strategy for generating structured ArbPlan objects
fn arbitrary_arb_plan_strategy() -> impl Strategy<Value = ArbPlan> {
    (
        prop::collection::vec(any::<u8>(), 0..128),
        prop::collection::vec(any::<u8>(), 0..128),
        any::<[u8; 20]>(),
        any::<[u8; 20]>(),
        prop_oneof![Just(1u8), Just(2u8), any::<u8>()],
        any::<u128>(),
        any::<u128>(),
        any::<u64>(),
        any::<u64>(),
    ).prop_map(|(leg_a, leg_b, token_quote, token_base, direction, amount_in, min_profit, deadline, max_block_number)| {
        ArbPlan {
            leg_a,
            leg_b,
            token_quote,
            token_base,
            direction,
            amount_in,
            min_profit,
            deadline,
            max_block_number,
        }
    })
}

// Structured calldata strategy: valid selector + valid ABI head, followed by mutated tails/fields
fn structured_calldata_strategy() -> impl Strategy<Value = (String, Option<String>)> {
    (
        arbitrary_arb_plan_strategy(),
        prop::collection::vec(arbitrary_pool_guard_strategy(), 0..5),
        prop_oneof![Just(EXECUTE_ARB_SELECTOR), Just(EXECUTE_ARB_GUARDED_SELECTOR)],
        0u8..5u8, // mutation mode
        any::<usize>(),
        prop::collection::vec(any::<u8>(), 0..64),
    ).prop_map(|(plan, guards, selector, mode, rand_idx, extra_bytes)| {
        let mut encoded = if selector == EXECUTE_ARB_SELECTOR {
            encode_execute_arb(&plan)
        } else {
            encode_execute_arb_guarded(&plan, &guards)
        };

        // Apply mutation modes
        match mode {
            0 => {} // Canonical form unmodified
            1 => {
                // Mutate a random byte in the encoded buffer
                if !encoded.is_empty() {
                    let idx = rand_idx % encoded.len();
                    encoded[idx] ^= 0x5a;
                }
            }
            2 => {
                // Dirty padding: append random bytes to the end
                if !extra_bytes.is_empty() {
                    encoded.extend_from_slice(&extra_bytes);
                }
            }
            3 => {
                // Truncation: drop 1..32 bytes from tail
                if encoded.len() > 4 {
                    let drop_n = (rand_idx % 32).min(encoded.len() - 4);
                    encoded.truncate(encoded.len() - drop_n);
                }
            }
            4 => {
                // Corrupt head offset word (between bytes 4 and 68)
                if encoded.len() >= 36 {
                    let idx = 4 + (rand_idx % 32);
                    encoded[idx] ^= 0xff;
                }
            }
            _ => {}
        }

        let calldata_hex = format!("0x{}", hex::encode(&encoded));
        let sim_hex = if selector == EXECUTE_ARB_GUARDED_SELECTOR {
            Some(format!("0x{}", hex::encode(encode_execute_arb(&plan))))
        } else {
            None
        };
        (calldata_hex, sim_hex)
    })
}

// Structured tx JSON strategy with valid shape (all 9 keys present) and random field values
fn structured_tx_json_strategy() -> impl Strategy<Value = (Value, String, Option<String>)> {
    (
        structured_calldata_strategy(),
        prop_oneof![Just(2i64), any::<i64>()],
        prop_oneof![Just(4663u64), any::<u64>()],
        any::<u64>(),
        prop_oneof![Just(EXECUTOR_ADDRESS.to_string()), any::<[u8; 20]>().prop_map(|b| format!("0x{}", hex::encode(b)))],
        prop_oneof![Just(0i64), any::<i64>()],
        any::<u64>(),
        any::<u128>(),
        any::<u128>(),
    ).prop_map(|((calldata_hex, sim_hex), t, cid, nonce, to, val, gas, mf, mp)| {
        let tx_json = serde_json::json!({
            "type": t,
            "chainId": cid,
            "nonce": nonce,
            "to": to,
            "value": val,
            "gas": gas,
            "maxFeePerGas": mf,
            "maxPriorityFeePerGas": mp,
            "data": calldata_hex,
        });
        (tx_json, calldata_hex, sim_hex)
    })
}

proptest! {
    // ≥ 10,000 cases required by review
    #![proptest_config(ProptestConfig::with_cases(10_000))]

    #[test]
    fn proptest_structured_fuzz_never_panics_and_accepted_is_canonical(
        (tx_json, calldata, sim_calldata) in structured_tx_json_strategy(),
        now in any::<f64>(),
        current_block in any::<i64>(),
        min_profit_floor in prop::option::of(any::<u128>()),
        raw_bytes in prop::collection::vec(any::<u8>(), 0..600),
    ) {
        let signer = create_test_signer();

        // 1. validate_plan_calldata must NEVER panic; if accepted, must be byte-identical to canonical
        let plan_res = signer.validate_plan_calldata(
            &calldata,
            now,
            current_block,
            min_profit_floor,
            sim_calldata.as_deref(),
        );

        if let Ok(plan) = plan_res {
            // Calldata was accepted: decode raw bytes and verify byte-identical canonical re-encoding
            let raw_data = hex::decode(calldata.strip_prefix("0x").unwrap_or(&calldata))
                .expect("accepted calldata must be valid hex");
            let (_, guards) = decode_execute_arb_guarded(&raw_data)
                .expect("accepted guarded calldata must decode successfully");
            let re_encoded = encode_execute_arb_guarded(&plan, &guards);
            assert_eq!(
                format!("0x{}", hex::encode(&re_encoded)).to_lowercase(),
                calldata.to_lowercase(),
                "accepted calldata must be byte-identical to re-encoded canonical form"
            );
            if let Some(ref sim) = sim_calldata {
                let re_encoded_sim = encode_execute_arb(&plan);
                assert_eq!(
                    format!("0x{}", hex::encode(&re_encoded_sim)).to_lowercase(),
                    sim.to_lowercase(),
                    "accepted sim_calldata must be byte-identical to re-encoded canonical form"
                );
            }
        }

        // 2. assert_tx_json must NEVER panic; if accepted, must be byte-identical to canonical
        let tx_res = signer.assert_tx_json(
            &tx_json,
            now,
            current_block,
            min_profit_floor,
            sim_calldata.as_deref(),
        );

        if let Ok(plan) = tx_res {
            let data_str = tx_json["data"].as_str().expect("data must be string");
            let raw_data = hex::decode(data_str.strip_prefix("0x").unwrap_or(data_str))
                .expect("accepted tx data must be valid hex");
            let (_, guards) = decode_execute_arb_guarded(&raw_data)
                .expect("accepted guarded tx data must decode successfully");
            let re_encoded = encode_execute_arb_guarded(&plan, &guards);
            assert_eq!(
                format!("0x{}", hex::encode(&re_encoded)).to_lowercase(),
                data_str.to_lowercase(),
                "accepted tx json data must be byte-identical to re-encoded canonical form"
            );
        }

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
