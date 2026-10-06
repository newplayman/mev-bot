use rh_lprobe::config::COMPILED_MAX_FEE_PER_GAS_WEI;
use rh_lprobe::tx::{build_and_sign_probe_tx, verify_probe_tx_shape, TxBuildError};
use rh_signer::key::load_key_file_with_expected_address;
use std::fs::File;
use std::io::Write;
use std::path::PathBuf;

#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;

/// Creates a safe isolated key fixture on disk adhering to strict 0600 permissions.
fn create_test_fixture() -> (tempfile::TempDir, PathBuf, String, [u8; 20]) {
    let dir = tempfile::tempdir().unwrap();
    #[cfg(unix)]
    {
        let mut dir_perms = std::fs::metadata(dir.path()).unwrap().permissions();
        dir_perms.set_mode(0o700);
        std::fs::set_permissions(dir.path(), dir_perms).unwrap();
    }

    // Fixture private key (TEST FIXTURE ONLY)
    let key_hex = "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314";
    let expected_addr_str = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
    let key_path = dir.path().join("fixture.key");
    {
        let mut f = File::create(&key_path).unwrap();
        f.write_all(key_hex.as_bytes()).unwrap();
        #[cfg(unix)]
        {
            let mut perms = std::fs::metadata(&key_path).unwrap().permissions();
            perms.set_mode(0o600);
            std::fs::set_permissions(&key_path, perms).unwrap();
        }
    }

    let mut addr_bytes = [0u8; 20];
    hex::decode_to_slice(&expected_addr_str[2..], &mut addr_bytes).unwrap();

    (dir, key_path, expected_addr_str.to_string(), addr_bytes)
}

#[test]
fn test_exact_tx_shape_and_hand_calculated_fields() {
    let (_dir, key_path, expected_addr_str, expected_addr) = create_test_fixture();
    let key = load_key_file_with_expected_address(&key_path, &expected_addr_str).unwrap();

    let test_nonce = 42;
    let gas_limit = 27_814;
    let max_fee = 25_000_000; // 0.025 gwei
    let tip = 0;

    let signed_tx =
        build_and_sign_probe_tx(&key, &expected_addr, test_nonce, gas_limit, max_fee, tip)
            .expect("build and sign must succeed");

    // 1. Assert raw bytes properties
    assert_eq!(signed_tx.raw_bytes[0], 0x02, "EIP-1559 type byte MUST be 0x02");
    assert_eq!(signed_tx.nonce, test_nonce);
    assert_eq!(signed_tx.max_fee_per_gas, max_fee);
    assert_eq!(signed_tx.max_priority_fee_per_gas, tip);

    // 2. Independent hand-verified decoding cross check
    let res = verify_probe_tx_shape(
        &signed_tx.raw_bytes,
        &expected_addr,
        test_nonce,
        gas_limit,
        max_fee,
        tip,
    );
    assert!(res.is_ok(), "Tx shape verification failed: {:?}", res);

    // 3. Decode manually using rh_hotpath parser for cross-crate validation
    let parsed = rh_hotpath::rlp::parse_raw_signed_tx(&signed_tx.raw_bytes)
        .expect("rh_hotpath parser should decode");
    assert_eq!(parsed.tx_type, 2);
    assert_eq!(parsed.nonce, Some(test_nonce));
    assert_eq!(parsed.to, Some(expected_addr));
    assert_eq!(parsed.selector, None, "Probe transactions MUST NOT have calldata");
}

#[test]
fn test_immutable_hard_rule_values_enforced() {
    let (_dir, key_path, expected_addr_str, expected_addr) = create_test_fixture();
    let key = load_key_file_with_expected_address(&key_path, &expected_addr_str).unwrap();

    // Max fee at limit
    let signed = build_and_sign_probe_tx(
        &key,
        &expected_addr,
        1,
        50_000,
        COMPILED_MAX_FEE_PER_GAS_WEI,
        0,
    );
    assert!(signed.is_ok());

    let err_gas = build_and_sign_probe_tx(&key, &expected_addr, 1, 50_001, 20_000_000, 0);
    assert!(matches!(
        err_gas,
        Err(TxBuildError::GasLimitExceedsCap(50_001))
    ));

    // Max fee exceeding compile time cap of 1 gwei MUST fail
    let err = build_and_sign_probe_tx(
        &key,
        &expected_addr,
        1,
        50_000,
        COMPILED_MAX_FEE_PER_GAS_WEI + 1,
        0,
    );
    assert!(matches!(err, Err(TxBuildError::MaxFeeExceedsLimit(_))));

    // Tip exceeding max fee MUST fail
    let err_tip = build_and_sign_probe_tx(&key, &expected_addr, 1, 50_000, 100, 101);
    assert!(matches!(err_tip, Err(TxBuildError::TipExceedsMaxFee(_, _))));
}
