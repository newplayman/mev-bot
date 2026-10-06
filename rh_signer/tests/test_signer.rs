use rh_signer::abi::{encode_execute_arb, encode_execute_arb_guarded};
use rh_signer::key::check_key_file_perms;
use rh_signer::signer::ExecutorSigner;
use rh_signer::types::{ArbPlan, PoolGuard};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::File;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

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


const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn get_golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("parent of rh_signer")
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl")
}

fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

fn create_test_signer() -> ExecutorSigner {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let key_file = dir.join("test_key.txt");
    {
        let mut f = File::create(&key_file).unwrap();
        f.write_all(format!("0x{}\n", key_hex).as_bytes()).unwrap();
    }
    std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600)).unwrap();

    let key = load_test_key(&key_file).expect("valid test key");

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(), // WETH
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), // USDC
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), // USDT
    ];

    let allowed_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
        "0x4444444444444444444444444444444444444444".to_string(),
        "0x5555555555555555555555555555555555555555".to_string(),
        "0x77c25b9386d47de62e0155c393696e9f43f7e6d036c6ca52f66735ccbb8808a7".to_string(),
        "0xfcfae8fa0bd6da961bcf5d990f27690932deac4f093e99bf3e871691c6586593".to_string(),
        "0x0e492ab6dafd5a263afd4449e73e89145182704728c61725e81914e4bbbfeeb6".to_string(),
    ];

    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000,
    );
    max_amount_in.insert(
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
        500_000_000,
    );
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        10_000_000_000_000_000_000,
    );

    ExecutorSigner::new(
        key,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
    .expect("test signer creation")
}

#[test]
fn test_golden_ok_records_byte_exact() {
    let path = get_golden_path();
    assert!(path.exists(), "golden file not found: {:?}", path);

    let content = std::fs::read_to_string(&path).expect("read golden file");
    let signer = create_test_signer();

    let mut ok_count = 0;
    for line in content.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let record: serde_json::Value = serde_json::from_str(trimmed).expect("json parse");
        if record["expected"].as_str() != Some("ok") {
            continue;
        }

        let case_id = record["case_id"].as_str().unwrap();
        let inputs = &record["inputs"];
        let plan_json = &record["plan"];
        let guards_json = record["guards"].as_array().unwrap();

        let leg_a_hex = plan_json["legA"].as_str().unwrap().strip_prefix("0x").unwrap();
        let leg_b_hex = plan_json["legB"].as_str().unwrap().strip_prefix("0x").unwrap();
        let token_quote_hex = plan_json["tokenQuote"].as_str().unwrap().strip_prefix("0x").unwrap();
        let token_base_hex = plan_json["tokenBase"].as_str().unwrap().strip_prefix("0x").unwrap();

        let mut token_quote = [0u8; 20];
        hex::decode_to_slice(token_quote_hex, &mut token_quote).unwrap();
        let mut token_base = [0u8; 20];
        hex::decode_to_slice(token_base_hex, &mut token_base).unwrap();

        let plan = ArbPlan {
            leg_a: hex::decode(leg_a_hex).unwrap(),
            leg_b: hex::decode(leg_b_hex).unwrap(),
            token_quote,
            token_base,
            direction: plan_json["direction"].as_u64().unwrap() as u8,
            amount_in: plan_json["amountIn"].as_u64().unwrap() as u128,
            min_profit: plan_json["minProfit"].as_u64().unwrap() as u128,
            deadline: plan_json["deadline"].as_u64().unwrap(),
            max_block_number: plan_json["maxBlockNumber"].as_u64().unwrap(),
        };

        let mut guards = Vec::with_capacity(guards_json.len());
        for g in guards_json {
            let tgt_hex = g["target"].as_str().unwrap().strip_prefix("0x").unwrap();
            let mut target = [0u8; 20];
            hex::decode_to_slice(tgt_hex, &mut target).unwrap();

            let pid_hex = g["poolId"].as_str().unwrap().strip_prefix("0x").unwrap();
            let mut pool_id = [0u8; 32];
            hex::decode_to_slice(pid_hex, &mut pool_id).unwrap();

            let lo_str = g["lo"].as_str().map(|s| s.to_string()).unwrap_or_else(|| g["lo"].to_string());
            let lo_val: u128 = lo_str.parse().expect("parse lo as u128");
            let mut lo = [0u8; 32];
            lo[16..32].copy_from_slice(&lo_val.to_be_bytes());

            let hi_str = g["hi"].as_str().map(|s| s.to_string()).unwrap_or_else(|| g["hi"].to_string());
            let hi_val: u128 = hi_str.parse().expect("parse hi as u128");
            let mut hi = [0u8; 32];
            hi[16..32].copy_from_slice(&hi_val.to_be_bytes());

            guards.push(PoolGuard {
                kind: g["kind"].as_u64().unwrap() as u8,
                target,
                pool_id,
                lo,
                hi,
                which: g["which"].as_u64().unwrap() as u8,
            });
        }

        // 1. Check re-encoded executeArbGuarded calldata
        let re_calldata = encode_execute_arb_guarded(&plan, &guards);
        let re_calldata_hex = format!("0x{}", hex::encode(&re_calldata));
        let expected_calldata = record["calldata_hex"].as_str().unwrap();
        assert_eq!(
            re_calldata_hex.to_lowercase(),
            expected_calldata.to_lowercase(),
            "[{}] calldata mismatch",
            case_id
        );

        // 2. Encode simulation calldata
        let sim_calldata_bytes = encode_execute_arb(&plan);
        let sim_calldata_hex = format!("0x{}", hex::encode(&sim_calldata_bytes));

        // 3. Sign using production signer
        let nonce = inputs["nonce"].as_u64().unwrap();
        let gas_limit = inputs["gas_limit"].as_u64().unwrap();
        let max_fee_per_gas = inputs["max_fee_per_gas"].as_u64().unwrap() as u128;
        let max_priority_fee_per_gas = inputs["max_priority_fee_per_gas"].as_u64().unwrap() as u128;
        let l2_head_block = inputs["l2_head_block"].as_u64().unwrap();
        let now_unix = inputs["now_unix"].as_f64().unwrap();

        let signed = signer
            .sign_execute_arb_guarded(
                &re_calldata_hex,
                nonce,
                gas_limit,
                max_fee_per_gas,
                max_priority_fee_per_gas,
                l2_head_block,
                now_unix,
                None,
                Some(&sim_calldata_hex),
            )
            .unwrap_or_else(|e| panic!("[{}] signing failed: {:?}", case_id, e));

        let expected_raw = record["raw_tx_hex"].as_str().unwrap();
        let expected_hash = record["tx_hash"].as_str().unwrap();

        assert_eq!(
            signed.raw_hex().to_lowercase(),
            expected_raw.to_lowercase(),
            "[{}] raw_tx mismatch",
            case_id
        );
        assert_eq!(
            signed.tx_hash.to_lowercase(),
            expected_hash.to_lowercase(),
            "[{}] tx_hash mismatch",
            case_id
        );

        ok_count += 1;
    }

    assert_eq!(ok_count, 370, "expected 370 OK samples");
    println!("raw_tx {}/{}", ok_count, 370);
}

#[test]
fn test_golden_refuse_records_error_exact() {
    let path = get_golden_path();
    let content = std::fs::read_to_string(&path).expect("read golden file");
    let signer = create_test_signer();

    let mut refuse_count = 0;
    for line in content.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let record: serde_json::Value = serde_json::from_str(trimmed).expect("json parse");
        if record["expected"].as_str() != Some("refuse") || record["stage"].as_str() != Some("signer") {
            continue;
        }

        let case_id = record["case_id"].as_str().unwrap();
        let expected_err = record["error"].as_str().unwrap();
        let inputs = &record["inputs"];

        let actual_err = if inputs.get("tx").is_some() {
            let tx = &inputs["tx"];
            let now = inputs["now"].as_f64().unwrap();
            let current_block = inputs["current_block"].as_i64().unwrap();
            let sim_calldata = inputs.get("sim_calldata").and_then(|v| v.as_str());

            match signer.assert_tx_json(tx, now, current_block, None, sim_calldata) {
                Ok(_) => panic!("[{}] expected refusal but passed!", case_id),
                Err(e) => e.0,
            }
        } else if inputs.get("min_profit_floor").is_some() {
            let calldata = inputs["calldata"].as_str().unwrap();
            let current_block = inputs["current_block"].as_u64().unwrap();
            let now = inputs["now"].as_f64().unwrap();
            let min_profit_floor = inputs["min_profit_floor"].as_u64().map(|v| v as u128);
            let sim_calldata = inputs.get("sim_calldata").and_then(|v| v.as_str());

            match signer.sign_execute_arb_guarded(
                calldata,
                0,
                600_000,
                50_000_000,
                0,
                current_block,
                now,
                min_profit_floor,
                sim_calldata,
            ) {
                Ok(_) => panic!("[{}] expected refusal but passed!", case_id),
                Err(e) => e.0,
            }
        } else if inputs.get("calldata").is_some() {
            let calldata = inputs["calldata"].as_str().unwrap();
            let now = inputs.get("now").and_then(|v| v.as_f64()).unwrap_or(1791174746.0);
            let current_block = inputs.get("current_block").and_then(|v| v.as_i64()).unwrap_or(80507010);
            let sim_calldata = inputs.get("sim_calldata").and_then(|v| v.as_str());

            match signer.validate_plan_calldata(calldata, now, current_block, None, sim_calldata) {
                Ok(_) => panic!("[{}] expected refusal but passed!", case_id),
                Err(e) => e.0,
            }
        } else {
            panic!("[{}] unrecognized input structure: {:?}", case_id, inputs);
        };

        assert_eq!(
            actual_err, expected_err,
            "[{}] error mismatch: got {:?}, want {:?}",
            case_id, actual_err, expected_err
        );

        refuse_count += 1;
    }

    assert_eq!(refuse_count, 55, "expected 55 signer refuse samples");
    println!("signer_refuse {}/{}", refuse_count, 55);
}

#[test]
fn test_key_file_permissions() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let dir_path = tmp.path();

    // Ensure parent dir mode is 0700
    std::fs::set_permissions(dir_path, std::fs::Permissions::from_mode(0o700))
        .expect("set 0700 dir perms");

    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    // 1. Regular 0600 file in 0700 dir -> OK
    let key_file_path = dir_path.join("key_0600.txt");
    {
        let mut f = File::create(&key_file_path).expect("create key file");
        f.write_all(format!("0x{}\n", key_hex).as_bytes())
            .expect("write key");
    }
    std::fs::set_permissions(&key_file_path, std::fs::Permissions::from_mode(0o600))
        .expect("set 0600 file perms");

    let perms = check_key_file_perms(&key_file_path);
    assert!(perms.is_empty(), "0600 file in 0700 dir should have no problems: {:?}", perms);

    let loaded = load_test_key(&key_file_path).expect("load 0600 key file");
    let addr = format!("0x{}", hex::encode(loaded.ethereum_address()));
    assert_eq!(
        addr.to_lowercase(),
        "0xebbd172e9608706716e174b32c7deeca5aa6cd2c"
    );

    // 2. File mode 0644 -> Refuse
    let key_0644_path = dir_path.join("key_0644.txt");
    {
        let mut f = File::create(&key_0644_path).expect("create 0644 key file");
        f.write_all(key_hex.as_bytes()).expect("write key");
    }
    std::fs::set_permissions(&key_0644_path, std::fs::Permissions::from_mode(0o644))
        .expect("set 0644 perms");

    let perms_0644 = check_key_file_perms(&key_0644_path);
    assert!(!perms_0644.is_empty(), "0644 file must be flagged");
    assert!(
        perms_0644.iter().any(|p| p.contains("0644")),
        "should flag 0644 mode: {:?}",
        perms_0644
    );
    let err_0644 = load_test_key(&key_0644_path).unwrap_err();
    assert!(err_0644.0.contains("0644"));

    // 3. Symlink -> Refuse
    let symlink_path = dir_path.join("key_symlink.txt");
    std::os::unix::fs::symlink(&key_file_path, &symlink_path).expect("create symlink");

    let perms_symlink = check_key_file_perms(&symlink_path);
    assert_eq!(perms_symlink, vec!["key file is a symlink"]);
    let err_symlink = load_test_key(&symlink_path).unwrap_err();
    assert!(err_symlink.0.contains("symlink"));

    // 4. Parent dir mode 0755 -> Refuse
    let bad_dir = dir_path.join("bad_dir_0755");
    std::fs::create_dir(&bad_dir).expect("create bad dir");
    std::fs::set_permissions(&bad_dir, std::fs::Permissions::from_mode(0o755))
        .expect("set 0755 dir perms");
    let key_in_bad_dir = bad_dir.join("key.txt");
    {
        let mut f = File::create(&key_in_bad_dir).expect("create key file in bad dir");
        f.write_all(key_hex.as_bytes()).expect("write key");
    }
    std::fs::set_permissions(&key_in_bad_dir, std::fs::Permissions::from_mode(0o600))
        .expect("set 0600 file perms");

    let perms_bad_parent = check_key_file_perms(&key_in_bad_dir);
    assert!(
        perms_bad_parent.iter().any(|p| p.contains("0755")),
        "should flag 0755 parent dir: {:?}",
        perms_bad_parent
    );
    let err_bad_parent = load_test_key(&key_in_bad_dir).unwrap_err();
    assert!(err_bad_parent.0.contains("0755"));
}

#[test]
fn test_source_scan_no_generic_sign_api_and_no_key_logging() {
    let src_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    assert!(src_dir.exists(), "src dir must exist");

    for entry in walkdir(src_dir) {
        if entry.extension().is_some_and(|ext| ext == "rs") {
            let content = std::fs::read_to_string(&entry).expect("read rs file");
            for (line_idx, line) in content.lines().enumerate() {
                let trimmed = line.trim();

                // 1. Assert no generic sign API
                let forbidden_sigs = [
                    "pub fn sign(",
                    "pub fn sign_message(",
                    "pub fn sign_bytes(",
                    "pub fn sign_transaction(",
                    "pub fn sign_hash(",
                ];
                for bad in &forbidden_sigs {
                    assert!(
                        !trimmed.contains(bad),
                        "Forbidden generic signing API detected in {:?}:L{}: {}",
                        entry,
                        line_idx + 1,
                        line
                    );
                }

                // 2. Assert no key printing or secret reveal logging
                let forbidden_logs = [
                    "println!",
                    "eprintln!",
                    "print!",
                    "eprint!",
                    "log::",
                    "tracing::",
                ];
                for bad in &forbidden_logs {
                    assert!(
                        !trimmed.contains(bad),
                        "Forbidden logging detected in {:?}:L{}: {}",
                        entry,
                        line_idx + 1,
                        line
                    );
                }
            }
        }
    }

    // 3. Assert RedactedKey format output
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let key_file = dir.join("test_key.txt");
    std::fs::write(&key_file, format!("0x{}\n", key_hex)).unwrap();
    std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600)).unwrap();
    let key = load_test_key(&key_file).unwrap();
    assert_eq!(format!("{:?}", key), "<redacted>");
    assert_eq!(format!("{}", key), "<redacted>");
}

fn walkdir(dir: PathBuf) -> Vec<PathBuf> {
    let mut files = Vec::new();
    if let Ok(entries) = std::fs::read_dir(dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() {
                files.extend(walkdir(p));
            } else {
                files.push(p);
            }
        }
    }
    files
}
