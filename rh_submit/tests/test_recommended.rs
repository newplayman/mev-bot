mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;

fn load_one_golden_record() -> (SubmitInput, String, String) {
    let golden_path = get_golden_path();
    let file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    for line_res in reader.lines() {
        let line = line_res.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            let input = SubmitInput::from_json(&common::golden_inputs(&record["inputs"])).expect("parse SubmitInput");
            let raw_tx_hex = record["raw_tx_hex"].as_str().expect("raw_tx_hex").to_string();
            let tx_hash = record["tx_hash"].as_str().expect("tx_hash").to_string();
            return (input, raw_tx_hex, tx_hash);
        }
    }
    panic!("no golden ok case found");
}

#[test]
fn test_recommended_send_raw_failure_reports_not_included_and_halts() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let (input, _raw_hex, _tx_hash) = load_one_golden_record();
    test_env.align_with_input(&input);

    // Pause maintenance and break all connections to trigger write failure
    submitter.sender_mut().unwrap().pause_maintenance_for_test();
    submitter.sender_mut().unwrap().mark_all_connections_broken_for_test();

    let res = submitter.submit_order(&input);
    assert!(res.is_err(), "expected send failure");
    match res {
        Err(SubmitError::SendError(_)) => {}
        other => panic!("expected SendError, got {:?}", other),
    }

    // Recommended invariant: Gate must be latched halted immediately to prevent nonce reuse
    assert!(test_env.gate.is_halted(), "gate must be halted after send_raw failure");
    assert!(submitter.is_halted(), "submitter must report is_halted=true");

    // Any subsequent order must be rejected with Halted
    let res_next = submitter.submit_order(&input);
    match res_next {
        Err(SubmitError::Halted(_)) => {}
        other => panic!("expected SubmitError::Halted, got {:?}", other),
    }
}

#[test]
fn test_recommended_keccak_raw_tx_hash_verification() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let (input, expected_raw_hex, expected_tx_hash) = load_one_golden_record();
    test_env.align_with_input(&input);

    let expected_raw_bytes = hex::decode(expected_raw_hex.trim_start_matches("0x")).unwrap();
    mock_server.register_tx(&expected_raw_bytes, &expected_tx_hash);

    let outcome = submitter.submit_order(&input).expect("submit must succeed");

    // Recommended: Submitter verifies keccak(raw) == tx_hash before writing
    use tiny_keccak::{Hasher, Keccak};
    let mut hasher = Keccak::v256();
    let mut hash_bytes = [0u8; 32];
    hasher.update(&outcome.raw_tx_bytes);
    hasher.finalize(&mut hash_bytes);
    let recomputed = format!("0x{}", hex::encode(hash_bytes));

    assert_eq!(outcome.tx_hash, recomputed, "keccak(raw) must strictly match tx_hash");
    assert_eq!(outcome.tx_hash.to_lowercase(), expected_tx_hash.to_lowercase());
}

#[test]
fn test_negative_keccak_raw_tx_hash_mismatch_aborts_permit() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let (input, expected_raw_hex, expected_tx_hash) = load_one_golden_record();
    test_env.align_with_input(&input);

    let expected_raw_bytes = hex::decode(expected_raw_hex.trim_start_matches("0x")).unwrap();
    mock_server.register_tx(&expected_raw_bytes, &expected_tx_hash);

    // Turn on tamper hook: modifies signed.tx_hash to mismatch keccak(signed.raw)
    submitter.set_tamper_tx_hash_for_test(true);

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::TxHashMismatch { computed, expected }) => {
            assert_ne!(computed, expected);
            assert_eq!(
                expected,
                "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
            );
        }
        other => panic!("expected SubmitError::TxHashMismatch, got {:?}", other),
    }

    // Safety check: permit must be aborted (in_flight cleared, zero bytes written to wire)
    assert_eq!(mock_server.request_count(), 0, "no bytes written to socket on hash mismatch");
    assert!(!test_env.gate.is_halted(), "hash mismatch aborts permit cleanly without corrupting gate state");
}

#[test]
fn test_h3_non_finite_now_rejected_in_both_submitter_and_gate() {
    use rh_ctl::error::RefusalReason;
    use rh_ctl::gate::CheckOrder;

    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let (base_input, _, _) = load_one_golden_record();
    test_env.align_with_input(&base_input);

    let non_finite_values = [f64::NAN, f64::INFINITY, f64::NEG_INFINITY, -1.0];

    for &bad_now in &non_finite_values {
        // 1. Submitter level check
        let mut input = base_input.clone();
        input.now_unix = bad_now;
        let res_sub = submitter.submit_order(&input);
        match res_sub {
            Err(SubmitError::GateRefused(refusal)) => {
                assert_eq!(refusal.reason, RefusalReason::WallTimeDrift);
            }
            other => panic!("Submitter must refuse bad now_unix={}, got {:?}", bad_now, other),
        }

        // 2. Direct Gate check
        let check_order = CheckOrder {
            order_id: format!("test_bad_now_{}", bad_now),
            quote_block: base_input.quote_block(),
            head_block: base_input.l2_head_block,
            now_unix: bad_now,
            nonce: base_input.nonce,
            worst_case_wei: base_input.worst_case_wei(),
        };
        let res_gate = test_env.gate.check_and_reserve(&check_order);
        match res_gate {
            Err(refusal) => {
                assert_eq!(refusal.reason, RefusalReason::WallTimeDrift);
            }
            Ok(_) => panic!("Gate must refuse bad now_unix={}", bad_now),
        }
    }

    // Submitter also rejects 0.0 for real orders
    let mut zero_input = base_input.clone();
    zero_input.now_unix = 0.0;
    assert!(submitter.submit_order(&zero_input).is_err());
}

#[test]
fn test_h3_submitter_level_m2_independent_rejection() {
    use rh_ctl::clock::MockBlockClock;
    use rh_ctl::error::RefusalReason;

    // Test that Submitter rejects forged head independently of Gate.
    // Isolate Submitter check from Gate:
    // Make Gate's clock agree with forged value while Submitter's clock keeps the true value,
    // so ONLY the Submitter check can refuse.
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);

    let (input, _, _) = load_one_golden_record();
    test_env.align_with_input(&input);
    let plausible_head = input.l2_head_block;
    assert!(plausible_head > 50_000_000, "Golden record head must be plausible for rh_plan (>50M)");

    // Submitter's clock keeps the true value
    let submitter_block_clock = Arc::new(MockBlockClock::new(plausible_head));

    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        submitter_block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    // 1. Forge head block with a value still plausible to rh_plan (>50M) but mismatched with submitter_block_clock
    let forged_head = plausible_head + 1;
    let mut bad_head_input = input.clone();
    bad_head_input.l2_head_block = forged_head;

    // Make Gate's clock agree with the forged value, while Submitter's clock keeps the true value
    test_env.block_clock.set_head_block(forged_head);
    test_env.gate.set_last_seen_head_for_test(0);

    // ONLY the Submitter check can refuse; removing Submitter check makes the order actually send
    let res = submitter.submit_order(&bad_head_input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(refusal.reason, RefusalReason::HeadBlockMismatch);
        }
        other => panic!("Submitter must independently reject HeadBlockMismatch, got {:?}", other),
    }

    // Verify mock server received 0 orders
    assert_eq!(mock_server.received_requests().len(), 0);
}

#[test]
fn test_recommended_token_delta_validation() {
    use rh_ctl::types::TokenDelta;

    // Valid standard ERC20 addresses (0x + 40 hex)
    assert!(TokenDelta::validate_token_address("0x0bd7d308f8e1639fab988df18a8011f41eacad73"));
    assert!(TokenDelta::validate_token_address("0x5FC5360D0400A0FD4F2AF552ADD042D716F1D168"));

    let valid_delta = TokenDelta::new(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D",
        "100",
    );
    assert!(valid_delta.is_valid_token());
    assert!(valid_delta.validate().is_ok());

    // Invalid: no 0x prefix
    assert!(!TokenDelta::validate_token_address("0bd7d308f8e1639fab988df18a8011f41eacad73"));
    // Invalid: too short
    assert!(!TokenDelta::validate_token_address("0x0bd7d308f8e1639fab988df18a8011f41eacad"));
    // Invalid: non-hex characters
    assert!(!TokenDelta::validate_token_address("0x0bd7d308f8e1639fab988df18a8011f41eacadZZ"));

    let invalid_delta = TokenDelta::new("bad_token", "holder", "100");
    assert!(!invalid_delta.is_valid_token());
    assert!(invalid_delta.validate().is_err());
    assert!(TokenDelta::try_new("bad_token", "holder", "100").is_err());
}

#[test]
fn test_recommended_gate_refuses_empty_or_zero_executor() {
    use rh_ctl::clock::SystemClock;
    use rh_ctl::error::RefusalReason;
    use rh_ctl::events::EventsLogger;
    use rh_ctl::flock::StateFlock;
    use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
    use rh_ctl::journal::PresendJournal;
    use rh_ctl::kill_file::KillFileChecker;
    use rh_ctl::tracker::OutcomeTracker;

    let bad_executors = [
        "",
        "   ",
        "0x0",
        "0x0000000000000000000000000000000000000000",
        "0000000000000000000000000000000000000000",
    ];

    use std::os::unix::fs::PermissionsExt;
    for &bad_exec in &bad_executors {
        let temp = tempfile::tempdir().unwrap();
        let state_dir = temp.path();
        std::fs::set_permissions(state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let clock = Arc::new(SystemClock::new());
        let flock = StateFlock::acquire(&state_dir.join("state.json"));
        let kill_checker = KillFileChecker::new(state_dir.join("LIVE_STOP"));
        let journal = Arc::new(PresendJournal::open(&state_dir.join("journal.bin")).unwrap());
        let events = Arc::new(EventsLogger::open(&state_dir.join("events.jsonl")).unwrap());
        let tracker = Arc::new(OutcomeTracker::new());

        let gate_config = GateConfig {
            mode: "refuse".to_string(),
            armed: false,
            cli_confirmed: false,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce: 0,
            executor: bad_exec.to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 0,
            poller_stale_bound_ns: 0,
            poller_continuous_stale_halt_ns: 0,
        };

        let gate = Gate::new(
            clock,
            gate_config,
            flock,
            kill_checker,
            journal,
            events,
            tracker,
        );

        let order = CheckOrder {
            order_id: "test_zero_exec".to_string(),
            quote_block: 100,
            head_block: 100,
            now_unix: (std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_millis() as f64)
                / 1000.0,
            nonce: 0,
            worst_case_wei: 1000,
        };

        let res = gate.check_and_reserve(&order);
        match res {
            Err(refusal) => {
                assert_eq!(
                    refusal.reason,
                    RefusalReason::InvalidExecutor,
                    "Expected InvalidExecutor for '{}'",
                    bad_exec
                );
            }
            Ok(_) => panic!("Gate must refuse empty/zero executor '{}'", bad_exec),
        }
    }
}

/// m2: Executor address must NOT be accepted when padded with whitespace.
/// " 0x..." or "0x... " must both be refused. No trimming.
/// Mutation proof: removing the whitespace check (restoring exec.trim()) makes this test FAIL.
#[test]
fn test_m2_executor_rejects_whitespace_padded_addresses() {
    use rh_ctl::clock::SystemClock;
    use rh_ctl::error::RefusalReason;
    use rh_ctl::events::EventsLogger;
    use rh_ctl::flock::StateFlock;
    use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
    use rh_ctl::journal::PresendJournal;
    use rh_ctl::kill_file::KillFileChecker;
    use rh_ctl::tracker::OutcomeTracker;

    // A valid address (42 chars, 0x + 40 hex, non-zero) with whitespace padding
    let base_addr = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";
    // leading space — must be REJECTED
    let leading_space = format!(" {}", base_addr);
    // trailing space — must be REJECTED
    let trailing_space = format!("{} ", base_addr);

    // Also verify the unit function directly (no Gate needed)
    assert!(
        !Gate::is_valid_executor_address(&leading_space),
        "is_valid_executor_address must reject leading-space address '{}' (m2)",
        leading_space
    );
    assert!(
        !Gate::is_valid_executor_address(&trailing_space),
        "is_valid_executor_address must reject trailing-space address '{}' (m2)",
        trailing_space
    );
    // Confirm valid address passes
    assert!(
        Gate::is_valid_executor_address(base_addr),
        "is_valid_executor_address must accept valid address '{}' (m2 positive case)",
        base_addr
    );

    use std::os::unix::fs::PermissionsExt;
    for padded_exec in &[leading_space.as_str(), trailing_space.as_str()] {
        let temp = tempfile::tempdir().unwrap();
        let state_dir = temp.path();
        std::fs::set_permissions(state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let clock = Arc::new(SystemClock::new());
        let flock = StateFlock::acquire(&state_dir.join("state.json"));
        let kill_checker = KillFileChecker::new(state_dir.join("LIVE_STOP"));
        let journal = Arc::new(PresendJournal::open(&state_dir.join("journal.bin")).unwrap());
        let events = Arc::new(EventsLogger::open(&state_dir.join("events.jsonl")).unwrap());
        let tracker = Arc::new(OutcomeTracker::new());

        let gate_config = GateConfig {
            mode: "refuse".to_string(),
            armed: false,
            cli_confirmed: false,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce: 0,
            executor: padded_exec.to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 0,
            poller_stale_bound_ns: 0,
            poller_continuous_stale_halt_ns: 0,
        };

        let gate = Gate::new(
            clock,
            gate_config,
            flock,
            kill_checker,
            journal,
            events,
            tracker,
        );

        let order = CheckOrder {
            order_id: "test_padded_exec".to_string(),
            quote_block: 100,
            head_block: 100,
            now_unix: (std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_millis() as f64)
                / 1000.0,
            nonce: 0,
            worst_case_wei: 1000,
        };

        let res = gate.check_and_reserve(&order);
        match res {
            Err(refusal) => {
                assert_eq!(
                    refusal.reason,
                    RefusalReason::InvalidExecutor,
                    "Expected InvalidExecutor for whitespace-padded executor '{}' (m2)",
                    padded_exec
                );
            }
            Ok(_) => panic!(
                "Gate must refuse whitespace-padded executor '{}' (m2); trimming must NOT occur",
                padded_exec
            ),
        }
    }
}
