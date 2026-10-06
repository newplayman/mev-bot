use clap::Parser;
use rh_lprobe::config::{
    Cli, ConfigValidationError, COMPILED_MAX_FEE_PER_GAS_WEI, HARD_MAX_TXS_CAP,
};
use rh_lprobe::tx::{verify_probe_tx_shape, TxBuildError};
use std::fs::File;

fn make_test_cli() -> Cli {
    Cli::parse_from([
        "rh-lprobe",
        "--delays-ms",
        "0,2,5",
        "--per-delay",
        "1",
        "--max-txs",
        "10",
        "--max-fee-wei",
        "50000000",
        "--read-rpc",
        "http://127.0.0.1:8547",
        "--sequencer-url",
        "https://sequencer.mainnet.chain.robinhood.com/",
    ])
}

/// Mutation 1: Allowing value > 0 in probe transaction.
/// Guard: verify_probe_tx_shape MUST reject any transaction with value != 0.
#[test]
fn test_mutation_defense_1_value_nonzero_rejected() {
    let expected_addr = [0x11u8; 20];
    // Construct an EIP-1559 payload with value = 1 wei
    let mut payload = Vec::new();
    rh_signer::rlp::rlp_encode_uint(4663, &mut payload);
    rh_signer::rlp::rlp_encode_uint(1, &mut payload); // nonce
    rh_signer::rlp::rlp_encode_uint(0, &mut payload); // tip
    rh_signer::rlp::rlp_encode_uint(20_000_000, &mut payload); // fee
    rh_signer::rlp::rlp_encode_uint(21000, &mut payload);
    rh_signer::rlp::rlp_encode_bytes(&expected_addr, &mut payload);
    rh_signer::rlp::rlp_encode_uint(1, &mut payload); // MUTATION: value = 1 wei instead of 0!
    rh_signer::rlp::rlp_encode_bytes(&[], &mut payload); // data
    payload.push(0xc0); // access list
    rh_signer::rlp::rlp_encode_uint(0, &mut payload); // y_parity
    rh_signer::rlp::rlp_encode_u256(&[0xaa; 32], &mut payload); // r
    rh_signer::rlp::rlp_encode_u256(&[0xbb; 32], &mut payload); // s

    let mut raw_bytes = vec![0x02];
    rh_signer::rlp::rlp_encode_list(&payload, &mut raw_bytes);

    let res = verify_probe_tx_shape(&raw_bytes, &expected_addr, 1, 21_000, 20_000_000, 0);
    assert!(
        matches!(res, Err(TxBuildError::ShapeVerificationFailed(ref msg)) if msg.contains("value must be 0")),
        "Mutant allowing value > 0 MUST be detected and rejected! Got: {:?}",
        res
    );
}

/// Mutation 2: Sending to an external third-party address (to != self).
/// Guard: verify_probe_tx_shape MUST reject when to != expected_address.
#[test]
fn test_mutation_defense_2_to_not_self_rejected() {
    let expected_addr = [0x11u8; 20];
    let external_addr = [0x99u8; 20]; // MUTATION: target is not self

    let mut payload = Vec::new();
    rh_signer::rlp::rlp_encode_uint(4663, &mut payload);
    rh_signer::rlp::rlp_encode_uint(1, &mut payload);
    rh_signer::rlp::rlp_encode_uint(0, &mut payload);
    rh_signer::rlp::rlp_encode_uint(20_000_000, &mut payload);
    rh_signer::rlp::rlp_encode_uint(21000, &mut payload);
    rh_signer::rlp::rlp_encode_bytes(&external_addr, &mut payload);
    rh_signer::rlp::rlp_encode_uint(0, &mut payload);
    rh_signer::rlp::rlp_encode_bytes(&[], &mut payload);
    payload.push(0xc0);
    rh_signer::rlp::rlp_encode_uint(0, &mut payload);
    rh_signer::rlp::rlp_encode_u256(&[0xaa; 32], &mut payload);
    rh_signer::rlp::rlp_encode_u256(&[0xbb; 32], &mut payload);

    let mut raw_bytes = vec![0x02];
    rh_signer::rlp::rlp_encode_list(&payload, &mut raw_bytes);

    let res = verify_probe_tx_shape(&raw_bytes, &expected_addr, 1, 21_000, 20_000_000, 0);
    assert!(
        matches!(res, Err(TxBuildError::ShapeVerificationFailed(_))),
        "Mutant allowing to != self MUST be rejected! Got: {:?}",
        res
    );
}

/// Mutation 3: Skipping LIVE_STOP check.
/// Guard: cli.validate() and cli.is_stopped_by_file() MUST immediately abort if stop file exists.
#[test]
fn test_mutation_defense_3_skip_live_stop_check_rejected() {
    let dir = tempfile::tempdir().unwrap();
    let stop_file = dir.path().join("LIVE_STOP");
    File::create(&stop_file).unwrap();

    let mut cli = make_test_cli();
    cli.live_stop_file = Some(stop_file);

    let val_res = cli.validate();
    assert!(
        matches!(val_res, Err(ConfigValidationError::LiveStopFileExists(_))),
        "Mutant ignoring existing LIVE_STOP file at startup MUST be rejected"
    );
    assert!(
        cli.is_stopped_by_file(),
        "is_stopped_by_file MUST return true"
    );
}

/// Mutation 6: Stripping any arming requirement while still claiming live mode.
/// Guard: is_armed() MUST return false if ANY single arming condition is missing.
#[test]
fn test_mutation_defense_6_missing_armed_conditions_rejected() {
    let dir = tempfile::tempdir().unwrap();
    let key_file = dir.path().join("k.key");
    File::create(&key_file).unwrap();

    let mut cli = make_test_cli();
    cli.live = true;
    cli.i_understand_this_sends_real_transactions = true;
    cli.key_file = Some(key_file);
    cli.expected_address = Some("0x1111111111111111111111111111111111111111".into());

    // Without RH_LPROBE_ARMED=1, must be false
    std::env::remove_var("RH_LPROBE_ARMED");
    assert!(!cli.is_armed(), "Missing env var MUST NOT be armed");

    // Without i_understand flag, must be false
    std::env::set_var("RH_LPROBE_ARMED", "1");
    cli.i_understand_this_sends_real_transactions = false;
    assert!(!cli.is_armed(), "Missing ack flag MUST NOT be armed");

    // Without live flag, must be false
    cli.i_understand_this_sends_real_transactions = true;
    cli.live = false;
    assert!(!cli.is_armed(), "Missing live flag MUST NOT be armed");
}

/// Mutation 7: Permitting max-txs > 60.
/// Guard: validate() MUST reject max-txs > 60.
#[test]
fn test_mutation_defense_7_exceed_max_txs_cap_rejected() {
    let mut cli = make_test_cli();
    cli.max_txs = HARD_MAX_TXS_CAP + 1;
    let res = cli.validate();
    assert!(
        matches!(res, Err(ConfigValidationError::MaxTxsExceeded(val)) if val == 61),
        "Mutant allowing max-txs > 60 MUST be rejected"
    );
}

#[test]
fn test_mutation_defense_9_literal_1100m_fee_is_rejected() {
    let mut cli = make_test_cli();
    cli.max_fee_wei = 1_100_000_000;

    assert!(matches!(
        cli.validate(),
        Err(ConfigValidationError::MaxFeeExceedsCompiledCap(
            1_100_000_000
        ))
    ));
    assert_eq!(COMPILED_MAX_FEE_PER_GAS_WEI, 1_000_000_000);
}

#[test]
fn test_mutation_defense_13_runtime_fee_is_capped_at_double_base_fee() {
    let mut cli = make_test_cli();
    cli.max_fee_wei = 1_000_000_000;

    assert_eq!(cli.compute_runtime_max_fee(100_000_000), 200_000_000);
    assert_eq!(
        cli.compute_runtime_max_fee(900_000_000),
        COMPILED_MAX_FEE_PER_GAS_WEI
    );
}
