//! Latency Benchmark against Mock Sequencer (spec v0.4 / P3-C2b).
//!
//! BENCHMARK INVOCATION COMMAND:
//! ```sh
//! cargo test --profile perf --features test-mock --test test_latency_bench -- --nocapture
//! ```
//!
//! NOTE ON COMPILER PROFILES:
//! Numbers obtained from the default `dev` profile are UNOPTIMIZED and heavily dominated
//! by debug-mode secp256k1 signing (~5 ms). They are NOT latency numbers.
//! Valid latency benchmarks MUST be run with `--profile perf` (which inherits from `dev`
//! with `opt-level = 3`, `debug = false`, `debug-assertions = false`, `overflow-checks = false`,
//! preserving M4 build.rs guards while providing production-representative codegen).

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
            return SubmitInput::from_json(&common::golden_inputs(&record["inputs"])).expect("parse SubmitInput");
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

    let mut check_reserve_us = Vec::with_capacity(num_iterations);
    let mut sign_us = Vec::with_capacity(num_iterations);
    let mut commit_sent_us = Vec::with_capacity(num_iterations);
    let mut send_raw_us = Vec::with_capacity(num_iterations);
    let mut in_process_excluding_fdatasync_us = Vec::with_capacity(num_iterations);
    let mut total_in_process_us = Vec::with_capacity(num_iterations);
    // N5: pre-send window re-check (added to the chain between sign and commit_sent)
    let mut window_check_us = Vec::with_capacity(num_iterations);
    let mut total_without_check_us = Vec::with_capacity(num_iterations);

    let total_runs = num_warmup + num_iterations;

    for i in 0..total_runs {
        let current_nonce = input.nonce + i as u64;
        test_env.align_with_input(&input);
        test_env.gate.set_local_nonce_for_test(current_nonce);
        test_env.gate.set_nonce_snapshot(std::sync::Arc::new(
            rh_ctl::nonce::AtomicNonceSnapshot::new(
                current_nonce,
                0,
                test_env.clock.monotonic_now_ns(),
            ),
        ));

        let order_id = format!("ord_bench_{:04}", i);
        let check_order = CheckOrder {
            order_id: order_id.clone(),
            quote_block: input.quote_block(),
            head_block: input.l2_head_block,
            now_unix: input.now_unix,
            nonce: current_nonce,
            worst_case_wei: input.worst_case_wei(),
        };

        // --- MEASURED REGIONS ---
        let t_chain_start = Instant::now();

        // 1. check_and_reserve
        let t_cr_start = Instant::now();
        let mut permit = test_env.gate.check_and_reserve(&check_order).expect("reserve");
        let dur_cr_ns = t_cr_start.elapsed().as_nanos() as u64;

        // 2. sign_execute_arb_guarded
        let t_sign_start = Instant::now();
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
        let dur_sign_ns = t_sign_start.elapsed().as_nanos() as u64;

        // 2b. N5 pre-send window re-check: in-memory head read + wall clock + two compares
        let t_wc_start = Instant::now();
        let head_now = test_env.block_clock.head_block();
        let now_s = (test_env.gate.wall_now_ms() as f64) / 1000.0;
        let wc = rh_submit::pre_send_window_check(&plan_out.plan_dto, head_now, now_s, 15, 1.5);
        let dur_wc_ns = t_wc_start.elapsed().as_nanos() as u64;
        assert!(wc.is_ok(), "golden window must satisfy the margins: {:?}", wc);

        // 3. commit_sent (journal fdatasync)
        let t_cs_start = Instant::now();
        let t_int_ns = test_env.gate.monotonic_now_ns();
        test_env
            .gate
            .commit_sent(&mut permit, signed.tx_hash.clone(), t_int_ns)
            .expect("commit_sent");
        let dur_cs_ns = t_cs_start.elapsed().as_nanos() as u64;

        // Prepare raw_tx and register mock (outside send_raw timing)
        let raw_tx = SignedRawTx {
            order_id: order_id.clone(),
            tx_hash: signed.tx_hash.clone(),
            nonce: signed.nonce,
            raw_bytes: signed.raw,
            timestamp_max: None,
        };
        mock_server.register_tx(&raw_tx.raw_bytes, &raw_tx.tx_hash);

        // 4. send_raw to mock socket
        let t_send_start = Instant::now();
        let send_res = sender.send_raw(&raw_tx, Some(&keys), &permit, true);
        let dur_send_ns = t_send_start.elapsed().as_nanos() as u64;
        assert!(send_res.is_ok(), "send_raw failed: {:?}", send_res.err());

        let dur_total_ns = t_chain_start.elapsed().as_nanos() as u64;
        let dur_excluding_fdatasync_ns = dur_total_ns.saturating_sub(dur_cs_ns);

        if i >= num_warmup {
            check_reserve_us.push(dur_cr_ns as f64 / 1_000.0);
            sign_us.push(dur_sign_ns as f64 / 1_000.0);
            commit_sent_us.push(dur_cs_ns as f64 / 1_000.0);
            send_raw_us.push(dur_send_ns as f64 / 1_000.0);
            in_process_excluding_fdatasync_us.push(dur_excluding_fdatasync_ns as f64 / 1_000.0);
            total_in_process_us.push(dur_total_ns as f64 / 1_000.0);
            window_check_us.push(dur_wc_ns as f64 / 1_000.0);
            total_without_check_us.push(dur_total_ns.saturating_sub(dur_wc_ns) as f64 / 1_000.0);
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

    check_reserve_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    sign_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    commit_sent_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    send_raw_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    in_process_excluding_fdatasync_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    total_in_process_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    window_check_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    total_without_check_us.sort_by(|a, b| a.partial_cmp(b).unwrap());

    let p50_cr = percentile(&check_reserve_us, 50.0);
    let p99_cr = percentile(&check_reserve_us, 99.0);
    let p50_sign = percentile(&sign_us, 50.0);
    let p99_sign = percentile(&sign_us, 99.0);
    let p50_cs = percentile(&commit_sent_us, 50.0);
    let p99_cs = percentile(&commit_sent_us, 99.0);
    let p50_send = percentile(&send_raw_us, 50.0);
    let p99_send = percentile(&send_raw_us, 99.0);

    let p50_ex_fdatasync = percentile(&in_process_excluding_fdatasync_us, 50.0);
    let p99_ex_fdatasync = percentile(&in_process_excluding_fdatasync_us, 99.0);
    let min_ex = in_process_excluding_fdatasync_us.first().copied().unwrap_or(0.0);
    let max_ex = in_process_excluding_fdatasync_us.last().copied().unwrap_or(0.0);

    let p50_total = percentile(&total_in_process_us, 50.0);
    let p99_total = percentile(&total_in_process_us, 99.0);

    println!("\n[N5] pre-send window re-check: p50 {:.3} us | p99 {:.3} us | max {:.3} us",
        percentile(&window_check_us, 50.0), percentile(&window_check_us, 99.0), window_check_us.last().copied().unwrap_or(0.0));
    println!("[N5] total in-process BEFORE (without check): p50 {:.2} us | p99 {:.2} us",
        percentile(&total_without_check_us, 50.0), percentile(&total_without_check_us, 99.0));
    println!("[N5] total in-process AFTER  (with check):    p50 {:.2} us | p99 {:.2} us",
        percentile(&total_in_process_us, 50.0), percentile(&total_in_process_us, 99.0));
    println!("\n================== LATENCY BENCHMARK REPORT ==================");
    println!("Platform Note: Measured on macOS local testbed (indicative, not authoritative for production Linux).");
    println!("Sample size n = {} (warmup = {})", check_reserve_us.len(), num_warmup);
    println!("Stage-by-stage latency breakdown:");
    println!("  1. check_and_reserve:      p50: {:>8.2} µs | p99: {:>8.2} µs", p50_cr, p99_cr);
    println!("  2. sign:                  p50: {:>8.2} µs | p99: {:>8.2} µs", p50_sign, p99_sign);
    println!("  3. commit_sent(fdatasync): p50: {:>8.2} µs | p99: {:>8.2} µs", p50_cs, p99_cs);
    println!("  4. send_raw:              p50: {:>8.2} µs | p99: {:>8.2} µs", p50_send, p99_send);
    println!("Summary aggregates:");
    println!("  In-process [check_and_reserve -> send_raw return] excluding fdatasync:");
    println!("    Min: {:.2} µs | Max: {:.2} µs", min_ex, max_ex);
    println!("    p50: {:.2} µs | p99: {:.2} µs", p50_ex_fdatasync, p99_ex_fdatasync);
    println!("  Presend Journal fdatasync (reported separately):");
    println!("    p50: {:.2} µs | p99: {:.2} µs", p50_cs, p99_cs);
    println!("  Total end-to-end latency (including fdatasync):");
    println!("    p50: {:.2} µs | p99: {:.2} µs", p50_total, p99_total);
    println!("==============================================================\n");

    // Dynamic non-fabricated assertions based on numeric thresholds
    assert_eq!(
        check_reserve_us.len(),
        num_iterations,
        "sample size must equal requested iterations"
    );
    assert!(p50_cr > 0.0, "check_and_reserve p50 must be > 0");
    assert!(p50_sign > 0.0, "sign p50 must be > 0");
    assert!(p50_cs > 0.0, "commit_sent p50 must be > 0");
    assert!(p50_send > 0.0, "send_raw p50 must be > 0");
    assert!(p50_ex_fdatasync > 0.0, "p50 latency must be non-zero");
}
