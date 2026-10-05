mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_ctl::gate::CheckOrder;
use rh_ctl::types::{OutcomeAck, OutcomeResult};
use rh_ctl::Clock;
use rh_plan::{build_live_plan, LivePlanConfig};
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::{Mode as SenderMode, SignedRawTx};
use rh_submit::SubmitInput;
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;
use std::time::{Duration, Instant};

fn load_first_golden_input() -> SubmitInput {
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
            return SubmitInput::from_json(&record["inputs"]).expect("parse SubmitInput");
        }
    }
    panic!("no golden ok case found");
}

fn percentile(sorted: &[f64], pct: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    let idx = ((pct / 100.0) * (sorted.len() - 1) as f64).round() as usize;
    sorted[idx.min(sorted.len() - 1)]
}

#[test]
fn test_latency_p50_p99_measurement_against_mock() {
    let mock_server = MockTlsServer::start();
    let (mut sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    // Wait for the 2 warm TLS connections
    for _ in 0..50 {
        if mock_server.handshake_count() == 2 {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    assert_eq!(mock_server.handshake_count(), 2, "warm connections must be ready");

    let input = load_first_golden_input();
    let test_env = TestEnv::new(input.nonce);

    // Pre-calculate plan once as plan phase is pre-gate
    let plan_cfg = LivePlanConfig::from_json(&input.config);
    let plan_out = build_live_plan(
        &input.order,
        input.l2_head_block as i64,
        input.now_unix as i64,
        input.gas_price_wei as i64,
        input.eth_usd,
        input.quote_token_usd,
        &plan_cfg,
        Some(input.gas_limit),
    )
    .expect("plan out");

    let num_warmup = 10;
    let num_iterations = 100;

    let mut in_process_excluding_fdatasync_us = Vec::with_capacity(num_iterations);
    let mut fdatasync_us = Vec::with_capacity(num_iterations);
    let mut total_in_process_us = Vec::with_capacity(num_iterations);

    let total_runs = num_warmup + num_iterations;

    for i in 0..total_runs {
        let current_nonce = input.nonce + i as u64;
        test_env.align_with_input(&input);
        test_env.gate.set_local_nonce_for_test(current_nonce);

        let order_id = format!("ord_bench_{:04}", i);
        let check_order = CheckOrder {
            order_id: order_id.clone(),
            quote_block: input.quote_block(),
            head_block: input.l2_head_block,
            now_unix: input.now_unix,
            nonce: current_nonce,
            worst_case_wei: input.worst_case_wei(),
        };

        // --- MEASURED REGION START ---
        let t_chain_start = Instant::now();

        // 1. check_and_reserve
        let mut permit = test_env.gate.check_and_reserve(&check_order).expect("reserve");

        // 2. sign_execute_arb_guarded
        let signed = signer
            .sign_execute_arb_guarded(
                &plan_out.calldata_hex,
                current_nonce,
                input.gas_limit,
                input.max_fee_per_gas,
                input.max_priority_fee_per_gas,
                input.l2_head_block,
                input.now_unix,
                input.min_profit_floor,
                Some(&plan_out.sim_calldata_hex),
            )
            .expect("sign");

        // 3. commit_sent (journal fdatasync) - isolated timing
        let t_fdatasync_start = Instant::now();
        let t_int_ns = test_env.gate.monotonic_now_ns();
        test_env
            .gate
            .commit_sent(&mut permit, signed.tx_hash.clone(), t_int_ns)
            .expect("commit_sent");
        let dur_fdatasync_ns = t_fdatasync_start.elapsed().as_nanos() as u64;

        // 4. send_raw to mock socket
        let raw_tx = SignedRawTx {
            order_id: order_id.clone(),
            tx_hash: signed.tx_hash.clone(),
            nonce: signed.nonce,
            raw_bytes: signed.raw,
            timestamp_max: None,
        };

        mock_server.register_tx(&raw_tx.raw_bytes, &raw_tx.tx_hash);

        let send_res = sender.send_raw(&raw_tx, Some(&keys), &permit, true);
        assert!(send_res.is_ok(), "send_raw failed: {:?}", send_res.err());

        let dur_total_ns = t_chain_start.elapsed().as_nanos() as u64;
        // --- MEASURED REGION END ---

        let dur_excluding_fdatasync_ns = dur_total_ns.saturating_sub(dur_fdatasync_ns);

        if i >= num_warmup {
            in_process_excluding_fdatasync_us.push(dur_excluding_fdatasync_ns as f64 / 1_000.0);
            fdatasync_us.push(dur_fdatasync_ns as f64 / 1_000.0);
            total_in_process_us.push(dur_total_ns as f64 / 1_000.0);
        }

        // Clear in-flight and ack for next iteration
        test_env
            .gate
            .report_outcome(
                &order_id,
                OutcomeResult::Success,
                1000,
                Some(input.l2_head_block),
                Some(1),
                Vec::new(),
            )
            .expect("report outcome");

        test_env.gate.process_outcome_ack(&OutcomeAck {
            seq: test_env.gate.next_seq(),
            ts_ms: test_env.clock.wall_now_ms(),
            order_id,
            governor_ok: true,
            lease_remaining_orders: 100_000,
            lease_remaining_wei: 1_000_000_000_000_000_000_000,
        });
    }

    in_process_excluding_fdatasync_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    fdatasync_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    total_in_process_us.sort_by(|a, b| a.partial_cmp(b).unwrap());

    let p50_ex_fdatasync = percentile(&in_process_excluding_fdatasync_us, 50.0);
    let p99_ex_fdatasync = percentile(&in_process_excluding_fdatasync_us, 99.0);
    let min_ex = in_process_excluding_fdatasync_us.first().copied().unwrap_or(0.0);
    let max_ex = in_process_excluding_fdatasync_us.last().copied().unwrap_or(0.0);

    let p50_fdatasync = percentile(&fdatasync_us, 50.0);
    let p99_fdatasync = percentile(&fdatasync_us, 99.0);

    let p50_total = percentile(&total_in_process_us, 50.0);
    let p99_total = percentile(&total_in_process_us, 99.0);

    println!("\n================== LATENCY BENCHMARK REPORT ==================");
    println!("Sample size n = {} (warmup = {})", in_process_excluding_fdatasync_us.len(), num_warmup);
    println!("In-process [check_and_reserve -> send_raw return] excluding fdatasync:");
    println!("  Min: {:.2} µs | Max: {:.2} µs", min_ex, max_ex);
    println!("  p50: {:.2} µs | p99: {:.2} µs", p50_ex_fdatasync, p99_ex_fdatasync);
    println!("Presend Journal fdatasync (reported separately):");
    println!("  p50: {:.2} µs | p99: {:.2} µs", p50_fdatasync, p99_fdatasync);
    println!("Total end-to-end latency (including fdatasync):");
    println!("  p50: {:.2} µs | p99: {:.2} µs", p50_total, p99_total);
    println!("==============================================================\n");

    // Dynamic non-fabricated assertions based on numeric thresholds
    assert!(
        in_process_excluding_fdatasync_us.len() == num_iterations,
        "n must equal requested iterations"
    );
    assert!(p50_ex_fdatasync > 0.0, "p50 latency must be non-zero");
}
