mod common;

use common::{create_test_signer, EXECUTOR_ADDRESS};
use rh_signer::abi::{encode_execute_arb, encode_execute_arb_guarded};
use rh_signer::error::SignRefused;
use rh_signer::signer::ExecutorSigner;
use rh_signer::types::{ArbPlan, PoolGuard};

fn make_base_plan_and_guards() -> (ArbPlan, Vec<PoolGuard>) {
    let mut token_quote = [0u8; 20];
    hex::decode_to_slice("5fc5360d0400a0fd4f2af552add042d716f1d168", &mut token_quote).unwrap();
    let mut token_base = [0u8; 20];
    hex::decode_to_slice("0bd7d308f8e1639fab988df18a8011f41eacad73", &mut token_base).unwrap();

    let mut leg_a = vec![0u8; 96];
    leg_a[31] = 2; // kind = 2
    hex::decode_to_slice("1111111111111111111111111111111111111111", &mut leg_a[44..64]).unwrap();
    leg_a[95] = 30; // fee = 30 bps

    let mut leg_b = vec![0u8; 20];
    hex::decode_to_slice("3333333333333333333333333333333333333333", &mut leg_b).unwrap();

    let plan = ArbPlan {
        leg_a,
        leg_b,
        token_quote,
        token_base,
        direction: 1,
        amount_in: 100_000_000,
        min_profit: 78997,
        deadline: 1791174749,
        max_block_number: 80507035,
    };

    let mut target_v2 = [0u8; 20];
    hex::decode_to_slice("1111111111111111111111111111111111111111", &mut target_v2).unwrap();
    let mut target_v3 = [0u8; 20];
    hex::decode_to_slice("3333333333333333333333333333333333333333", &mut target_v3).unwrap();

    let guards = vec![
        PoolGuard {
            kind: 1,
            target: target_v2,
            pool_id: [0u8; 32],
            lo: [0u8; 32],
            hi: [1u8; 32],
            which: 0,
        },
        PoolGuard {
            kind: 1,
            target: target_v2,
            pool_id: [0u8; 32],
            lo: [0u8; 32],
            hi: [1u8; 32],
            which: 1,
        },
        PoolGuard {
            kind: 2,
            target: target_v3,
            pool_id: [0u8; 32],
            lo: [0u8; 32],
            hi: [1u8; 32],
            which: 0,
        },
    ];

    (plan, guards)
}

#[allow(clippy::too_many_arguments)]
fn sign_with_plan(
    signer: &ExecutorSigner,
    plan: &ArbPlan,
    guards: &[PoolGuard],
    now: f64,
    current_block: u64,
    gas: u64,
    max_fee: u128,
    max_prio: u128,
    min_profit_floor: Option<u128>,
) -> Result<rh_signer::types::SignedExecArb, SignRefused> {
    let guarded_cd = format!("0x{}", hex::encode(encode_execute_arb_guarded(plan, guards)));
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(plan)));
    signer.sign_execute_arb_guarded(
        &guarded_cd,
        0,
        gas,
        max_fee,
        max_prio,
        current_block,
        now,
        min_profit_floor,
        Some(&sim_cd),
    )
}

#[test]
fn test_gas_bounds() {
    let signer = create_test_signer();
    let (plan, guards) = make_base_plan_and_guards();

    // Bound 0: gas = 0 -> refuse
    let res0 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 0, 50_000_000, 0, None);
    assert_eq!(res0.err().unwrap(), SignRefused("gas out of bounds".into()));

    // Bound 1: gas = 1 -> accept
    let res1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 1, 50_000_000, 0, None);
    assert!(res1.is_ok());

    // Bound max: gas = max_gas_limit (3_000_000) -> accept
    let res_max = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 3_000_000, 50_000_000, 0, None);
    assert!(res_max.is_ok());

    // Bound max + 1: gas = 3_000_001 -> refuse
    let res_max_p1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 3_000_001, 50_000_000, 0, None);
    assert_eq!(res_max_p1.err().unwrap(), SignRefused("gas out of bounds".into()));
}

#[test]
fn test_fee_bounds() {
    let signer = create_test_signer();
    let (plan, guards) = make_base_plan_and_guards();

    // maxFeePerGas = 0 -> refuse
    let res0 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 0, 0, None);
    assert_eq!(res0.err().unwrap(), SignRefused("maxFeePerGas out of bounds".into()));

    // maxFeePerGas = 1 -> accept
    let res1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 1, 0, None);
    assert!(res1.is_ok());

    // maxFeePerGas = max_fee (1_000_000_000) -> accept
    let res_max = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 1_000_000_000, 0, None);
    assert!(res_max.is_ok());

    // maxFeePerGas = max_fee + 1 -> refuse
    let res_max_p1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 1_000_000_001, 0, None);
    assert_eq!(res_max_p1.err().unwrap(), SignRefused("maxFeePerGas out of bounds".into()));
}

#[test]
fn test_priority_fee_bounds() {
    let signer = create_test_signer();
    let (plan, guards) = make_base_plan_and_guards();

    // maxPriorityFeePerGas = 0 -> accept
    let res0 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res0.is_ok());

    // maxPriorityFeePerGas == maxFeePerGas -> accept
    let res_eq = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 50_000_000, None);
    assert!(res_eq.is_ok());

    // maxPriorityFeePerGas == maxFeePerGas + 1 -> refuse
    let res_gt = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 50_000_001, None);
    assert_eq!(res_gt.err().unwrap(), SignRefused("maxPriorityFeePerGas out of bounds".into()));
}

#[test]
fn test_deadline_bounds() {
    let signer = create_test_signer();
    let (mut plan, guards) = make_base_plan_and_guards();
    let now = 1791174746.0;

    // deadline == now -> refuse
    plan.deadline = now as u64;
    let res_eq = sign_with_plan(&signer, &plan, &guards, now, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res_eq.err().unwrap(), SignRefused("deadline is not in the future".into()));

    // deadline == now + 1 -> accept
    plan.deadline = (now + 1.0) as u64;
    let res_p1 = sign_with_plan(&signer, &plan, &guards, now, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res_p1.is_ok());

    // deadline == now + max_deadline_horizon_s (120) -> accept
    plan.deadline = (now + 120.0) as u64;
    let res_max = sign_with_plan(&signer, &plan, &guards, now, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res_max.is_ok());

    // deadline == now + 121 -> refuse
    plan.deadline = (now + 121.0) as u64;
    let res_too_far = sign_with_plan(&signer, &plan, &guards, now, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res_too_far.err().unwrap(), SignRefused("deadline is too far in the future".into()));
}

#[test]
fn test_block_bounds() {
    let signer = create_test_signer();
    let (mut plan, guards) = make_base_plan_and_guards();
    let current_block = 80507010u64;

    // current_block == L2_BLOCK_SANITY_MIN (50_000_000) -> refuse
    let res_sanity = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 50_000_000, 600_000, 50_000_000, 0, None);
    assert_eq!(res_sanity.err().unwrap(), SignRefused("current_block must be an L2-scale block number".into()));

    // current_block == 50_000_001 -> accept
    plan.max_block_number = 50_000_002;
    let res_sanity_p1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 50_000_001, 600_000, 50_000_000, 0, None);
    assert!(res_sanity_p1.is_ok());

    // maxBlockNumber == current_block -> refuse
    plan.max_block_number = current_block;
    let res_mb_eq = sign_with_plan(&signer, &plan, &guards, 1791174746.0, current_block, 600_000, 50_000_000, 0, None);
    assert_eq!(res_mb_eq.err().unwrap(), SignRefused("maxBlockNumber is not after the current block".into()));

    // maxBlockNumber == current_block + 1 -> accept
    plan.max_block_number = current_block + 1;
    let res_mb_p1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, current_block, 600_000, 50_000_000, 0, None);
    assert!(res_mb_p1.is_ok());

    // maxBlockNumber == current_block + max_block_horizon (600) -> accept
    plan.max_block_number = current_block + 600;
    let res_mb_max = sign_with_plan(&signer, &plan, &guards, 1791174746.0, current_block, 600_000, 50_000_000, 0, None);
    assert!(res_mb_max.is_ok());

    // maxBlockNumber == current_block + 601 -> refuse
    plan.max_block_number = current_block + 601;
    let res_mb_too_far = sign_with_plan(&signer, &plan, &guards, 1791174746.0, current_block, 600_000, 50_000_000, 0, None);
    assert_eq!(res_mb_too_far.err().unwrap(), SignRefused("maxBlockNumber is too far ahead".into()));

    // G3: Boundaries at i64::MAX (checked arithmetic overflow tests)
    // 1. current_block at i64::MAX, max_block == i64::MAX -> not after current block
    let i64_max = i64::MAX as u64;
    plan.max_block_number = i64_max;
    let res_cb_max = sign_with_plan(&signer, &plan, &guards, 1791174746.0, i64_max, 600_000, 50_000_000, 0, None);
    assert_eq!(res_cb_max.err().unwrap(), SignRefused("maxBlockNumber is not after the current block".into()));

    // 2. current_block = i64::MAX - 100, mb = i64::MAX - 50:
    //    current_block + 600 overflows i64 -> must refuse with horizon error (no panic)
    let cb_near_max = (i64::MAX - 100) as u64;
    plan.max_block_number = (i64::MAX - 50) as u64;
    let res_overflow = sign_with_plan(&signer, &plan, &guards, 1791174746.0, cb_near_max, 600_000, 50_000_000, 0, None);
    assert_eq!(res_overflow.err().unwrap(), SignRefused("maxBlockNumber is too far ahead".into()));

    // 3. current_block = i64::MAX - 600, mb = i64::MAX:
    //    current_block + 600 = i64::MAX exactly -> valid, accepts
    let cb_exact_fit = (i64::MAX - 600) as u64;
    plan.max_block_number = i64_max;
    let res_exact = sign_with_plan(&signer, &plan, &guards, 1791174746.0, cb_exact_fit, 600_000, 50_000_000, 0, None);
    assert!(res_exact.is_ok());

    // 4. current_block = i64::MAX - 600, mb = i64::MAX + 1 (exceeds i64):
    //    must refuse with horizon error (no panic)
    plan.max_block_number = i64_max + 1;
    let res_u64_overflow = sign_with_plan(&signer, &plan, &guards, 1791174746.0, cb_exact_fit, 600_000, 50_000_000, 0, None);
    assert_eq!(res_u64_overflow.err().unwrap(), SignRefused("maxBlockNumber is too far ahead".into()));

    // 5. current_block = i64::MAX - 599, mb = i64::MAX:
    //    current_block + 600 overflows i64 -> must refuse with horizon error
    let cb_overflow_by_1 = (i64::MAX - 599) as u64;
    plan.max_block_number = i64_max;
    let res_overflow2 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, cb_overflow_by_1, 600_000, 50_000_000, 0, None);
    assert_eq!(res_overflow2.err().unwrap(), SignRefused("maxBlockNumber is too far ahead".into()));
}

#[test]
fn test_amount_in_bounds() {
    let signer = create_test_signer();
    let (mut plan, guards) = make_base_plan_and_guards();
    // cap for USDC (0x5fc...) is 500_000_000

    // amountIn == 0 -> refuse
    plan.amount_in = 0;
    let res0 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res0.err().unwrap(), SignRefused("amountIn out of bounds".into()));

    // amountIn == 1 -> accept
    plan.amount_in = 1;
    let res1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res1.is_ok());

    // amountIn == cap (500_000_000) -> accept
    plan.amount_in = 500_000_000;
    let res_cap = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res_cap.is_ok());

    // amountIn == cap + 1 -> refuse
    plan.amount_in = 500_000_001;
    let res_cap_p1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res_cap_p1.err().unwrap(), SignRefused("amountIn out of bounds".into()));
}

#[test]
fn test_min_profit_bounds() {
    let signer = create_test_signer();
    let (mut plan, guards) = make_base_plan_and_guards();

    // minProfit == 0 -> refuse
    plan.min_profit = 0;
    let res0 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res0.err().unwrap(), SignRefused("minProfit must be > 0".into()));

    // minProfit == 1 -> accept
    plan.min_profit = 1;
    let res1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res1.is_ok());

    // min_profit_floor: minProfit < floor -> refuse
    plan.min_profit = 99;
    let res_floor_fail = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, Some(100));
    assert_eq!(res_floor_fail.err().unwrap(), SignRefused("minProfit is below the caller's gas-cost floor".into()));

    // min_profit_floor: minProfit == floor -> accept
    plan.min_profit = 100;
    let res_floor_ok = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, Some(100));
    assert!(res_floor_ok.is_ok());
}

#[test]
fn test_guard_count_bounds() {
    let signer = create_test_signer();
    let (plan, guards) = make_base_plan_and_guards();

    // guards count 0 -> refuse
    let res0 = sign_with_plan(&signer, &plan, &[], 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res0.err().unwrap(), SignRefused("guards count must be between 1 and 4".into()));

    // 5 guards -> refuse
    let mut five_guards = guards.clone();
    five_guards.push(guards[0].clone());
    five_guards.push(guards[1].clone());
    assert_eq!(five_guards.len(), 5);
    let res5 = sign_with_plan(&signer, &plan, &five_guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res5.err().unwrap(), SignRefused("guards count must be between 1 and 4".into()));
}

#[test]
fn test_direction_bounds() {
    let signer = create_test_signer();
    let (mut plan, guards) = make_base_plan_and_guards();

    // direction 0 -> refuse
    plan.direction = 0;
    let res0 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res0.err().unwrap(), SignRefused("direction must be 1 or 2".into()));

    // direction 1 -> accept
    plan.direction = 1;
    let res1 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res1.is_ok());

    // direction 2 -> accept
    plan.direction = 2;
    let res2 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert!(res2.is_ok());

    // direction 3 -> refuse
    plan.direction = 3;
    let res3 = sign_with_plan(&signer, &plan, &guards, 1791174746.0, 80507010, 600_000, 50_000_000, 0, None);
    assert_eq!(res3.err().unwrap(), SignRefused("direction must be 1 or 2".into()));
}

#[test]
fn test_json_tx_fields_boundaries() {
    let signer = create_test_signer();
    let (plan, guards) = make_base_plan_and_guards();
    let guarded_cd = format!("0x{}", hex::encode(encode_execute_arb_guarded(&plan, &guards)));
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));

    let base_json = serde_json::json!({
        "type": 2,
        "chainId": 4663,
        "nonce": 0,
        "to": EXECUTOR_ADDRESS,
        "value": 0,
        "gas": 600_000,
        "maxFeePerGas": 50_000_000,
        "maxPriorityFeePerGas": 0,
        "data": guarded_cd,
    });

    // Valid tx
    assert!(signer.assert_tx_json(&base_json, 1791174746.0, 80507010, None, Some(&sim_cd)).is_ok());

    // value != 0 -> refuse
    let mut v_bad = base_json.clone();
    v_bad["value"] = serde_json::json!(1);
    assert_eq!(signer.assert_tx_json(&v_bad, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("value must be 0".into()));

    // chainId != 4663 -> refuse
    let mut cid_bad = base_json.clone();
    cid_bad["chainId"] = serde_json::json!(1);
    assert_eq!(signer.assert_tx_json(&cid_bad, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("chainId must be 4663".into()));

    // type != 2 -> refuse
    let mut type_bad = base_json.clone();
    type_bad["type"] = serde_json::json!(1);
    assert_eq!(signer.assert_tx_json(&type_bad, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("type must be 2 (EIP-1559)".into()));

    // to != executor -> refuse
    let mut to_bad = base_json.clone();
    to_bad["to"] = serde_json::json!("0x1111111111111111111111111111111111111111");
    assert_eq!(signer.assert_tx_json(&to_bad, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("to must be the pinned ArbExecutorV1 address".into()));

    // nonce boundaries
    let mut nonce_max = base_json.clone();
    nonce_max["nonce"] = serde_json::json!(u64::MAX);
    assert!(signer.assert_tx_json(&nonce_max, 1791174746.0, 80507010, None, Some(&sim_cd)).is_ok());

    let mut nonce_neg = base_json.clone();
    nonce_neg["nonce"] = serde_json::json!(-1);
    assert_eq!(signer.assert_tx_json(&nonce_neg, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("nonce must be an int in [0, 2**64)".into()));

    let mut nonce_bool = base_json.clone();
    nonce_bool["nonce"] = serde_json::json!(true);
    assert_eq!(signer.assert_tx_json(&nonce_bool, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("nonce must be an int in [0, 2**64)".into()));

    let mut nonce_float = base_json.clone();
    nonce_float["nonce"] = serde_json::json!(12.5);
    assert_eq!(signer.assert_tx_json(&nonce_float, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(), SignRefused("nonce must be an int in [0, 2**64)".into()));

    // extra keys (e.g. accessList) -> refuse
    let mut extra_keys = base_json.clone();
    extra_keys["accessList"] = serde_json::json!([]);
    assert_eq!(
        signer.assert_tx_json(&extra_keys, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap(),
        SignRefused("tx has unexpected fields (accessList and extra keys are not allowed)".into())
    );
}
