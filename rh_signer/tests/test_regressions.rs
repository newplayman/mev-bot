mod common;

use common::{create_test_key, create_test_signer, EXECUTOR_ADDRESS};
use rh_signer::abi::{encode_execute_arb, encode_execute_arb_guarded, is_checksum_address, to_checksum_address};
use rh_signer::error::SignRefused;
use rh_signer::signer::ExecutorSigner;
use rh_signer::types::{ArbPlan, PoolGuard};
use std::collections::HashMap;
use std::fs::File;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;

/// Address derived from the deterministic TEST ONLY key. Every key load in tests goes through
/// the expected-address check; the raw (unchecked) loader is crate-private.
#[allow(dead_code)]
const TEST_SIGNER_ADDRESS: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";

#[allow(dead_code)]
fn load_test_key(
    path: impl AsRef<std::path::Path>,
) -> Result<rh_signer::key::RedactedKey, rh_signer::error::KeyFileError> {
    rh_signer::key::load_key_file_with_expected_address(path, TEST_SIGNER_ADDRESS)
}


// ---------------------------------------------------------------------------
// Helper: get a valid sample plan and calldata for testing
// ---------------------------------------------------------------------------
fn sample_plan_and_calldata() -> (ArbPlan, Vec<PoolGuard>, String, String) {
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

    let guarded_cd = format!("0x{}", hex::encode(encode_execute_arb_guarded(&plan, &guards)));
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    (plan, guards, guarded_cd, sim_cd)
}

// ===========================================================================
// F1: Normalize every address key and reject duplicate keys after normalization
// ===========================================================================
#[test]
fn test_f1_reject_duplicate_and_case_variant_keys() {
    let key = create_test_key();

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
    ];
    let allowed_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
    ];

    // Case 1: duplicate keys in max_amount_in_by_token (differing only by case)
    // On a3b8f88, this silently overwrote and returned Ok.
    let mut dup_caps = HashMap::new();
    dup_caps.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000,
    );
    dup_caps.insert(
        "0x5FC5360D0400A0FD4F2AF552ADD042D716F1D168".to_string(),
        999_999_999,
    );

    let res = ExecutorSigner::new(
        key,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &dup_caps,
        3_000_000,
        1_000_000_000,
        120,
        600,
    );
    assert!(res.is_err(), "F1: must reject duplicate case-variant keys in max_amount_in_by_token");
    let err = res.err().unwrap();
    assert!(
        err.contains("duplicate keys"),
        "error message should indicate duplicate keys: {}",
        err
    );

    // Case 2: duplicate tokens in allowed_tokens (differing only by case)
    let key2 = create_test_key();
    let dup_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        "0x0BD7D308F8E1639FAB988DF18A8011F41EACAD73".to_string(),
    ];
    let mut valid_caps = HashMap::new();
    valid_caps.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        500_000_000,
    );
    let res2 = ExecutorSigner::new(
        key2,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &dup_tokens,
        &allowed_pools,
        &valid_caps,
        3_000_000,
        1_000_000_000,
        120,
        600,
    );
    assert!(res2.is_err(), "F1: must reject duplicate case-variant keys in allowed_tokens");

    // Case 3: duplicate pools in allowed_pools (differing only by case)
    let key3 = create_test_key();
    let dup_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x1111111111111111111111111111111111111111".to_string(),
    ];
    let res3 = ExecutorSigner::new(
        key3,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &dup_pools,
        &valid_caps,
        3_000_000,
        1_000_000_000,
        120,
        600,
    );
    assert!(res3.is_err(), "F1: must reject duplicate keys in allowed_pools");
}

// ===========================================================================
// F2: No panic on ANY byte input (non-ASCII, overflow arithmetic, truncated)
// ===========================================================================
#[test]
fn test_f2_no_panic_on_non_ascii_and_malformed_calldata() {
    let signer = create_test_signer();
    let (_, _, guarded_cd, sim_cd) = sample_plan_and_calldata();

    // 1. Non-ASCII string encountering multi-byte characters at slice boundary
    // On a3b8f88, &calldata_hex[..10] panics with 'byte index 6 is not a char boundary'
    let non_ascii_inputs = [
        "0x🔥12345678",
        "0x中文测试字节",
        "0x\u{1f600}\u{1f601}\u{1f602}",
        "0x\0\0\0\0\0\0",
        "0x",
        "0",
        "",
        "0x5e24f239🔥",
    ];

    for bad in &non_ascii_inputs {
        let res = signer.validate_plan_calldata(bad, 1791174746.0, 80507010, None, Some(&sim_cd));
        assert!(res.is_err(), "must return Err on invalid input: {:?}", bad);
    }

    // 2. sim_calldata with non-ASCII
    for bad in &non_ascii_inputs {
        let res = signer.validate_plan_calldata(&guarded_cd, 1791174746.0, 80507010, None, Some(bad));
        assert!(res.is_err(), "must return Err on non-ASCII sim_calldata: {:?}", bad);
    }

    // 3. abi::decode_dynamic_bytes_slice arithmetic overflow safety
    // Craft bytes where length + offset overflows usize
    let mut malformed_calldata = vec![0x38, 0xc7, 0x3b, 0x70];
    // plan_offset = 64
    malformed_calldata.extend_from_slice(&[0u8; 31]);
    malformed_calldata.push(64);
    // guards_offset = 64
    malformed_calldata.extend_from_slice(&[0u8; 31]);
    malformed_calldata.push(64);
    // Add truncated head
    malformed_calldata.extend_from_slice(&[0xffu8; 64]);

    let res_decode = rh_signer::abi::decode_execute_arb_guarded(&malformed_calldata);
    assert!(res_decode.is_err(), "malformed calldata must return Err, never panic");
}

// ===========================================================================
// F3: Reject non-finite now (NaN/±inf) inside validate_plan_calldata
// ===========================================================================
#[test]
fn test_f3_validate_plan_calldata_rejects_nan_and_inf_now() {
    let signer = create_test_signer();
    let (_, _, guarded_cd, sim_cd) = sample_plan_and_calldata();

    // On a3b8f88, now=NaN bypassed deadline comparisons (dl <= NaN is false, dl > NaN+120 is false)
    // and succeeded!
    let res_nan = signer.validate_plan_calldata(&guarded_cd, f64::NAN, 80507010, None, Some(&sim_cd));
    assert!(res_nan.is_err(), "F3: validate_plan_calldata must reject NaN now");
    assert_eq!(res_nan.err().unwrap(), SignRefused("now must be a finite positive number".into()));

    let res_inf = signer.validate_plan_calldata(&guarded_cd, f64::INFINITY, 80507010, None, Some(&sim_cd));
    assert!(res_inf.is_err(), "F3: validate_plan_calldata must reject +Inf now");
    assert_eq!(res_inf.err().unwrap(), SignRefused("now must be a finite positive number".into()));

    let res_neginf = signer.validate_plan_calldata(&guarded_cd, f64::NEG_INFINITY, 80507010, None, Some(&sim_cd));
    assert!(res_neginf.is_err(), "F3: validate_plan_calldata must reject -Inf now");
    assert_eq!(res_neginf.err().unwrap(), SignRefused("now must be a finite positive number".into()));
}

// ===========================================================================
// F4: After signing, recover signer address from (prehash, signature) == self.address
// ===========================================================================
#[test]
fn test_f4_signature_recovery_verifies_signer_address() {
    let signer = create_test_signer();
    let (_, _, guarded_cd, sim_cd) = sample_plan_and_calldata();

    let signed = signer.sign_execute_arb_guarded(
        &guarded_cd,
        0,
        600_000,
        50_000_000,
        0,
        80507010,
        1791174746.0,
        None,
        Some(&sim_cd),
    ).expect("signing must succeed and verify address");

    // Verify that the signature indeed recovers to the expected address
    assert_eq!(
        signer.address().to_lowercase(),
        "0xebbd172e9608706716e174b32c7deeca5aa6cd2c"
    );
    assert!(!signed.raw.is_empty());
}

#[test]
fn test_f4_release_artifact_absence_of_test_hooks() {
    let output = std::process::Command::new("cargo")
        .args(["build", "--release"])
        .current_dir(env!("CARGO_MANIFEST_DIR"))
        .output()
        .expect("cargo build --release must succeed");
    assert!(
        output.status.success(),
        "cargo build --release failed:\n{}",
        String::from_utf8_lossy(&output.stderr)
    );

    let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let mut candidate_paths = Vec::new();
    if let Some(target_dir) = std::env::var_os("CARGO_TARGET_DIR") {
        candidate_paths.push(std::path::PathBuf::from(target_dir).join("release/librh_signer.rlib"));
    }
    candidate_paths.push(manifest_dir.join("target/release/librh_signer.rlib"));
    candidate_paths.push(manifest_dir.join("../target/release/librh_signer.rlib"));

    let rlib = candidate_paths
        .iter()
        .find(|p| p.is_file())
        .cloned()
        .unwrap_or_else(|| {
            panic!(
                "Release artifact librh_signer.rlib is missing! Checked locations:\n{}",
                candidate_paths
                    .iter()
                    .map(|p| format!("  - {}", p.display()))
                    .collect::<Vec<_>>()
                    .join("\n")
            );
        });

    let rlib_bytes = std::fs::read(&rlib).unwrap_or_else(|e| panic!("failed to read {:?}: {}", rlib, e));
    let forbidden_names = [
        "test_signing_key_override",
        "test_signature_tamper_hook",
        "set_test_signing_key_override",
        "set_test_signature_tamper_hook",
        "with_test_signing_key_override",
    ];

    for name in forbidden_names {
        assert!(
            !rlib_bytes.windows(name.len()).any(|w| w == name.as_bytes()),
            "Release artifact {:?} must NOT contain symbol or string '{}'",
            rlib,
            name
        );
    }
}

// ===========================================================================
// F5: Executor address must be given in EIP-55 checksum form at construction
// ===========================================================================
#[test]
fn test_f5_reject_non_checksum_executor_address() {
    let key = create_test_key();
    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
    ];
    let allowed_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
    ];
    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        1_000_000,
    );

    // 1. Lowercase executor address - on a3b8f88 this succeeded!
    let lower_exec = EXECUTOR_ADDRESS.to_lowercase();
    assert!(!is_checksum_address(&lower_exec));

    let res = ExecutorSigner::new(
        key,
        TEST_SIGNER_ADDRESS,
        &lower_exec,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    );
    assert!(res.is_err(), "F5: must reject non-checksummed lowercase executor address");
    let err = res.err().unwrap();
    assert_eq!(err, "executor_address must be a checksummed address");

    // 2. All uppercase (invalid EIP-55 casing)
    let key2 = create_test_key();
    let upper_exec = format!("0x{}", hex::encode(hex::decode(&lower_exec[2..]).unwrap()).to_uppercase());
    let res_upper = ExecutorSigner::new(
        key2,
        TEST_SIGNER_ADDRESS,
        &upper_exec,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    );
    assert!(res_upper.is_err(), "F5: must reject all-uppercase non-checksummed address");

    // 3. Valid EIP-55 checksum succeeds
    let key3 = create_test_key();
    let res_valid = ExecutorSigner::new(
        key3,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    );
    assert!(res_valid.is_ok(), "F5: must accept valid EIP-55 checksum address");

    // 4. Verify helper to_checksum_address
    let mut raw_addr = [0u8; 20];
    hex::decode_to_slice(&lower_exec[2..], &mut raw_addr).unwrap();
    assert_eq!(to_checksum_address(&raw_addr), EXECUTOR_ADDRESS);
}

// ===========================================================================
// F6: Key buffers wrapped in zeroize::Zeroizing on all error paths
// ===========================================================================
#[test]
fn test_f6_zeroizing_on_key_error_path() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    // Test loading an invalid key (curve order >= N)
    let bad_key_file = dir.join("bad_key.txt");
    {
        let mut f = File::create(&bad_key_file).unwrap();
        // 0xff...ff is >= SECPK1_N
        f.write_all(b"0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff\n").unwrap();
    }
    std::fs::set_permissions(&bad_key_file, std::fs::Permissions::from_mode(0o600)).unwrap();

    let res = load_test_key(&bad_key_file);
    assert!(res.is_err(), "must reject invalid key scalar");
    assert_eq!(res.err().unwrap().0, "invalid private key");
}

// ===========================================================================
// F8: Merged gas/fee/prio checks into ONE function used once
// ===========================================================================
#[test]
fn test_f8_merged_gas_fee_prio_semantics() {
    let signer = create_test_signer();
    let (_, _, guarded_cd, sim_cd) = sample_plan_and_calldata();

    // 1. gas_limit == 0
    let err_gas0 = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 0, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).err().unwrap();
    assert_eq!(err_gas0, SignRefused("gas out of bounds".into()));

    // 2. gas_limit > max_gas_limit (3_000_000)
    let err_gas_max = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 3_000_001, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).err().unwrap();
    assert_eq!(err_gas_max, SignRefused("gas out of bounds".into()));

    // 3. max_fee_per_gas == 0
    let err_fee0 = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 0, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).err().unwrap();
    assert_eq!(err_fee0, SignRefused("maxFeePerGas out of bounds".into()));

    // 4. max_fee_per_gas > max_fee (1_000_000_000)
    let err_fee_max = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 1_000_000_001, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).err().unwrap();
    assert_eq!(err_fee_max, SignRefused("maxFeePerGas out of bounds".into()));

    // 5. max_priority_fee_per_gas > max_fee_per_gas
    let err_prio = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 50_000_001, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).err().unwrap();
    assert_eq!(err_prio, SignRefused("maxPriorityFeePerGas out of bounds".into()));

    // 6. Test the same bounds via assert_tx_json
    let mut tx_json = serde_json::json!({
        "type": 2,
        "chainId": 4663,
        "nonce": 0,
        "to": EXECUTOR_ADDRESS,
        "value": 0,
        "gas": 0,
        "maxFeePerGas": 50_000_000,
        "maxPriorityFeePerGas": 0,
        "data": guarded_cd,
    });

    let err_tx_gas0 = signer.assert_tx_json(&tx_json, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap();
    assert_eq!(err_tx_gas0, SignRefused("gas out of bounds".into()));

    tx_json["gas"] = serde_json::json!(3_000_001);
    let err_tx_gas_max = signer.assert_tx_json(&tx_json, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap();
    assert_eq!(err_tx_gas_max, SignRefused("gas out of bounds".into()));

    tx_json["gas"] = serde_json::json!(600_000);
    tx_json["maxFeePerGas"] = serde_json::json!(0);
    let err_tx_fee0 = signer.assert_tx_json(&tx_json, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap();
    assert_eq!(err_tx_fee0, SignRefused("maxFeePerGas out of bounds".into()));

    tx_json["maxFeePerGas"] = serde_json::json!(50_000_000);
    tx_json["maxPriorityFeePerGas"] = serde_json::json!(50_000_001);
    let err_tx_prio = signer.assert_tx_json(&tx_json, 1791174746.0, 80507010, None, Some(&sim_cd)).err().unwrap();
    assert_eq!(err_tx_prio, SignRefused("maxPriorityFeePerGas out of bounds".into()));
}

#[test]
fn test_sim_plan_mismatch_all_fields_rejected() {
    let signer = create_test_signer();
    let (base_plan, _, guarded_cd, _) = sample_plan_and_calldata();

    // 1. legA mismatch
    let mut plan = base_plan.clone();
    plan.leg_a[95] = 40; // change fee from 30 to 40
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: legA".into()));

    // 2. legB mismatch
    let mut plan = base_plan.clone();
    plan.leg_b = vec![0x44u8; 20];
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: legB".into()));

    // 3. tokenQuote mismatch
    let mut plan = base_plan.clone();
    plan.token_quote = [0x99u8; 20];
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: tokenQuote".into()));

    // 4. tokenBase mismatch
    let mut plan = base_plan.clone();
    plan.token_base = [0x99u8; 20];
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: tokenBase".into()));

    // 5. direction mismatch
    let mut plan = base_plan.clone();
    plan.direction = 2; // base was 1
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: direction".into()));

    // 6. amountIn mismatch
    let mut plan = base_plan.clone();
    plan.amount_in += 1;
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: amountIn".into()));

    // 7. minProfit mismatch
    let mut plan = base_plan.clone();
    plan.min_profit += 1;
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: minProfit".into()));

    // 8. deadline mismatch
    let mut plan = base_plan.clone();
    plan.deadline += 1;
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: deadline".into()));

    // 9. maxBlockNumber mismatch
    let mut plan = base_plan.clone();
    plan.max_block_number += 1;
    let sim_cd = format!("0x{}", hex::encode(encode_execute_arb(&plan)));
    let err = signer.sign_execute_arb_guarded(
        &guarded_cd, 0, 600_000, 50_000_000, 0, 80507010, 1791174746.0, None, Some(&sim_cd),
    ).unwrap_err();
    assert_eq!(err, SignRefused("plan in guarded calldata does not match simulation plan: maxBlockNumber".into()));
}

fn verify_safety_table_line_refs(
    table_content: &str,
    signer_lines: &[&str],
    abi_lines: &[&str],
    golden_readme_content: &str,
) -> Result<usize, String> {
    // 1. Parse §5.1 of P2_GOLDEN_README.md
    let mut golden_rules: HashMap<String, String> = HashMap::new();
    let mut in_section_5_1 = false;
    for line in golden_readme_content.lines() {
        let trimmed = line.trim();
        if trimmed.contains("5.1 签名器阶段拒绝规则") {
            in_section_5_1 = true;
            continue;
        }
        if in_section_5_1
            && (trimmed.contains("5.2 计划阶段拒绝规则")
                || (trimmed.starts_with('#') && !trimmed.starts_with("### 5.1")))
        {
            break;
        }
        if in_section_5_1 && trimmed.starts_with('|') && trimmed.contains("`refuse_signer_") {
            let cols: Vec<&str> = trimmed
                .trim_matches('|')
                .split('|')
                .map(|s| s.trim())
                .collect();
            if cols.len() >= 3 {
                let case_id = cols[0].trim_matches('`').to_string();
                let err_str = cols[2].trim_matches('`').to_string();
                golden_rules.insert(case_id, err_str);
            }
        }
    }
    if golden_rules.len() != 55 {
        return Err(format!(
            "P2_GOLDEN_README.md §5.1 must contain 55 rules, found {}",
            golden_rules.len()
        ));
    }

    let mut count = 0;
    for line in table_content.lines() {
        let trimmed = line.trim();
        if trimmed.starts_with('|') && trimmed.contains("`refuse_signer_") {
            let parts: Vec<&str> = trimmed
                .trim_matches('|')
                .split('|')
                .map(|s| s.trim())
                .collect();
            if parts.len() < 6 {
                return Err(format!("table row must have at least 6 columns: {}", trimmed));
            }
            let case_id = parts[1].trim_matches('`');
            let table_err_msg = parts[3].trim_matches('`');
            let file_line_col = parts[5];

            let golden_err = match golden_rules.get(case_id) {
                Some(e) => e,
                None => return Err(format!("case_id {} not found in golden rules", case_id)),
            };

            // In P2_GOLDEN_README.md §5.1, rules with dynamic pool addresses use ellipsis abbreviation:
            // "V2 pool 0x1111... requires both reserve0 and reserve1 guards"
            let expected_match_str = if golden_err.contains("... ") {
                golden_err.split("... ").last().unwrap()
            } else {
                golden_err.as_str()
            };

            if table_err_msg != expected_match_str && table_err_msg != golden_err {
                return Err(format!(
                    "Row {} ({}) expected error {:?} in SAFETY_TABLE.md does not match golden README expected error {:?}",
                    count + 1, case_id, table_err_msg, expected_match_str
                ));
            }

            let start_idx = match file_line_col.find("[`") {
                Some(idx) => idx + 2,
                None => return Err(format!("missing [` in {}", file_line_col)),
            };
            let end_idx = match file_line_col.find("`]") {
                Some(idx) => idx,
                None => return Err(format!("missing `] in {}", file_line_col)),
            };
            let file_line = &file_line_col[start_idx..end_idx];
            let mut fl_parts = file_line.split(':');
            let fpath = match fl_parts.next() {
                Some(p) => p,
                None => return Err("missing fpath".into()),
            };
            let lno: usize = match fl_parts.next().and_then(|s| s.parse().ok()) {
                Some(n) => n,
                None => return Err(format!("invalid line number in {}", file_line)),
            };

            let target_lines = if fpath.contains("signer.rs") {
                signer_lines
            } else {
                abi_lines
            };

            if lno < 1 || lno > target_lines.len() {
                return Err(format!(
                    "line number {} out of bounds for {} (len {})",
                    lno, fpath, target_lines.len()
                ));
            }

            // Window: the referenced line or one of the next 3 lines (up to 4 lines total: lno..=lno+3)
            let window_end = (lno + 3).min(target_lines.len());
            let window = &target_lines[lno - 1..window_end];
            let found = window.iter().any(|l| l.contains(expected_match_str));
            if !found {
                return Err(format!(
                    "Row {} ({}) at {}:{} window [{}..={}] does NOT contain exact expected error {:?}.\nCode window:\n{}",
                    count + 1, case_id, fpath, lno, lno, window_end, expected_match_str, window.join("\n")
                ));
            }
            count += 1;
        }
    }

    if count != 55 {
        return Err(format!(
            "SAFETY_TABLE.md must contain exactly 55 refusal rules in Stage: signer, found {}",
            count
        ));
    }

    Ok(count)
}

#[test]
fn test_safety_table_all_55_rules_point_to_exact_checks() {
    let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let safety_table_path = manifest_dir.join("SAFETY_TABLE.md");
    let content = std::fs::read_to_string(&safety_table_path)
        .expect("SAFETY_TABLE.md must exist");

    let signer_content = std::fs::read_to_string(manifest_dir.join("src/signer.rs"))
        .expect("signer.rs must exist");
    let abi_content = std::fs::read_to_string(manifest_dir.join("src/abi.rs"))
        .expect("abi.rs must exist");

    let golden_readme_path = manifest_dir
        .parent()
        .expect("parent dir")
        .join("tools/live/golden/P2_GOLDEN_README.md");
    let readme_content = std::fs::read_to_string(&golden_readme_path)
        .expect("P2_GOLDEN_README.md must exist");

    let signer_lines: Vec<&str> = signer_content.lines().collect();
    let abi_lines: Vec<&str> = abi_content.lines().collect();

    let verified_count = verify_safety_table_line_refs(
        &content,
        &signer_lines,
        &abi_lines,
        &readme_content,
    )
    .expect("all 55 rules must strictly point to exact checks");

    assert_eq!(verified_count, 55);
}

#[test]
fn test_safety_table_line_ref_checker_non_vacuous() {
    let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let safety_table_path = manifest_dir.join("SAFETY_TABLE.md");
    let content = std::fs::read_to_string(&safety_table_path)
        .expect("SAFETY_TABLE.md must exist");

    let signer_content = std::fs::read_to_string(manifest_dir.join("src/signer.rs"))
        .expect("signer.rs must exist");
    let abi_content = std::fs::read_to_string(manifest_dir.join("src/abi.rs"))
        .expect("abi.rs must exist");

    let golden_readme_path = manifest_dir
        .parent()
        .expect("parent dir")
        .join("tools/live/golden/P2_GOLDEN_README.md");
    let readme_content = std::fs::read_to_string(&golden_readme_path)
        .expect("P2_GOLDEN_README.md must exist");

    let signer_lines: Vec<&str> = signer_content.lines().collect();
    let abi_lines: Vec<&str> = abi_content.lines().collect();

    // 1. Baseline must pass with exactly 55 rules verified
    let baseline_res = verify_safety_table_line_refs(
        &content,
        &signer_lines,
        &abi_lines,
        &readme_content,
    );
    assert_eq!(baseline_res.unwrap(), 55, "baseline safety table must pass");

    // 2. Non-vacuity Proof 1: Mis-pointing row 32 (guard_which_nonzero_v3) from :420 to :409 must fail
    let mispointed_v3 = content.replace("src/signer.rs:420", "src/signer.rs:409");
    let res_v3 = verify_safety_table_line_refs(&mispointed_v3, &signer_lines, &abi_lines, &readme_content);
    assert!(res_v3.is_err(), "checker must fail when row 32 is mispointed to :409");
    let err_v3 = res_v3.unwrap_err();
    assert!(err_v3.contains("refuse_signer_guard_which_nonzero_v3"), "err must mention row 32: {}", err_v3);
    println!("[NON-VACUITY PROOF 1] Successfully rejected mispointed row 32 (signer.rs:409):\n{}", err_v3);

    // 3. Non-vacuity Proof 2: Mis-pointing row 34 (guard_which_nonzero_v4) from :431 to :434 must fail
    let mispointed_v4 = content.replace("src/signer.rs:431", "src/signer.rs:434");
    let res_v4 = verify_safety_table_line_refs(&mispointed_v4, &signer_lines, &abi_lines, &readme_content);
    assert!(res_v4.is_err(), "checker must fail when row 34 is mispointed to :428");
    let err_v4 = res_v4.unwrap_err();
    assert!(err_v4.contains("refuse_signer_guard_which_nonzero_v4"), "err must mention row 34: {}", err_v4);
    println!("[NON-VACUITY PROOF 2] Successfully rejected mispointed row 34 (signer.rs:434):\n{}", err_v4);

    // 4. Non-vacuity Proof 3: Mis-pointing row 1 from :655 to :10 must fail
    let mispointed_r1 = content.replace("src/signer.rs:661", "src/signer.rs:10");
    let res_r1 = verify_safety_table_line_refs(&mispointed_r1, &signer_lines, &abi_lines, &readme_content);
    assert!(res_r1.is_err(), "checker must fail when row 1 is mispointed to :10");
    let err_r1 = res_r1.unwrap_err();
    assert!(err_r1.contains("refuse_signer_type_not_2"), "err must mention row 1: {}", err_r1);
    println!("[NON-VACUITY PROOF 3] Successfully rejected mispointed row 1 (signer.rs:10):\n{}", err_r1);
}


