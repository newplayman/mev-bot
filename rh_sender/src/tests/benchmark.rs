use crate::mock_server::MockTlsServer;
use crate::types::{LiveKeys, Mode, SignedRawTx};
use crate::{Sender, SenderConfig};
use rh_ctl::gate::CheckOrder;
use rh_ctl::test_helpers::TestGateEnv;
use std::time::Duration;

#[test]
fn test_send_raw_latency_p50_p99_against_mock() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(0);
    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: false,
    };

    let keys = LiveKeys::new_test_token();
    let mut sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        Some(keys.clone()),
    )
    .expect("test sender creation failed");

    // Allow mock server and client to finish warmup
    std::thread::sleep(Duration::from_millis(50));

    let n_samples = 100usize;
    let mut latencies_us = Vec::with_capacity(n_samples);

    // Warmup 5 sends first
    for i in 0..5 {
        let tx = SignedRawTx {
            order_id: format!("ord_warmup_{i}"),
            tx_hash: format!("0x{:0>64x}", i + 1000),
            nonce: i,
            raw_bytes: vec![0x02, 0xf8, 0x64, 0x01, i as u8],
            timestamp_max: None,
        };
        mock_server.register_tx(&tx.raw_bytes, &tx.tx_hash);

        let order = CheckOrder {
            order_id: tx.order_id.clone(),
            quote_block: 100,
            head_block: 100,
        now_unix: 0.0,
            nonce: tx.nonce,
            worst_case_wei: 1000,
        };
        let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);
        let _ = sender.send_raw(&tx, Some(&keys), &permit, true);
    }

    // Benchmark loop
    for i in 0..n_samples {
        let mut raw = vec![0x02, 0xf8, 0x64, 0xaa, 0xbb, 0xcc, 0xdd];
        raw.extend_from_slice(&(i as u64).to_be_bytes());
        let tx = SignedRawTx {
            order_id: format!("ord_bench_{i:04}"),
            tx_hash: format!("0x{:0>64x}", i + 1),
            nonce: (i + 10) as u64,
            raw_bytes: raw,
            timestamp_max: None,
        };
        mock_server.register_tx(&tx.raw_bytes, &tx.tx_hash);

        let order = CheckOrder {
            order_id: tx.order_id.clone(),
            quote_block: 100,
            head_block: 100,
        now_unix: 0.0,
            nonce: tx.nonce,
            worst_case_wei: 1000,
        };
        let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

        let outcome = sender
            .send_raw(&tx, Some(&keys), &permit, true)
            .expect("send_raw failed in benchmark");

        let lat_us = (outcome.latency_ns as f64) / 1000.0;
        latencies_us.push(lat_us);
    }

    // Sort to compute percentiles
    latencies_us.sort_by(|a: &f64, b: &f64| a.partial_cmp(b).unwrap());

    let is_degenerate = n_samples < 30;
    let min_us = latencies_us[0];
    let max_us = latencies_us[latencies_us.len() - 1];
    let p50_us = latencies_us[(n_samples as f64 * 0.50) as usize];
    let p90_us = latencies_us[(n_samples as f64 * 0.90) as usize];
    let p99_us = latencies_us[(n_samples as f64 * 0.99) as usize];
    let sum_us: f64 = latencies_us.iter().sum();
    let mean_us = sum_us / (n_samples as f64);

    let p50_target_us = 2000.0;
    let p99_target_us = 8000.0;
    let p50_pass = p50_us <= p50_target_us;
    let p99_pass = p99_us <= p99_target_us;
    let verdict_pass = p50_pass && p99_pass && !is_degenerate;

    let verdict_str = if is_degenerate {
        format!("DEGENERATE (n = {} < 30)", n_samples)
    } else if verdict_pass {
        format!(
            "PASS (p50: {:.2} µs <= {:.2} µs [margin: +{:.2} µs], p99: {:.2} µs <= {:.2} µs [margin: +{:.2} µs])",
            p50_us, p50_target_us, p50_target_us - p50_us,
            p99_us, p99_target_us, p99_target_us - p99_us
        )
    } else {
        format!(
            "FAIL (p50: {:.2} µs vs {:.2} µs [diff: {:+.2} µs], p99: {:.2} µs vs {:.2} µs [diff: {:+.2} µs])",
            p50_us, p50_target_us, p50_us - p50_target_us,
            p99_us, p99_target_us, p99_us - p99_target_us
        )
    };

    println!("\n================== SEND PATH LATENCY (MOCK TLS) ==================");
    println!("Samples (n):      {}", n_samples);
    println!("Min:              {:.2} µs", min_us);
    println!("Mean:             {:.2} µs", mean_us);
    println!("p50:              {:.2} µs", p50_us);
    println!("p90:              {:.2} µs", p90_us);
    println!("p99:              {:.2} µs", p99_us);
    println!("Max:              {:.2} µs", max_us);
    println!("Target Line:      p50 <= {:.2} µs, p99 <= {:.2} µs", p50_target_us, p99_target_us);
    println!("Verdict:          {}", verdict_str);
    println!("==================================================================\n");

    assert!(!is_degenerate, "Sample count n < 30 is degenerate");
    assert!(
        p50_pass,
        "p50 latency {:.2} µs exceeded target {:.2} µs (diff: +{:.2} µs)",
        p50_us, p50_target_us, p50_us - p50_target_us
    );
    assert!(
        p99_pass,
        "p99 latency {:.2} µs exceeded target {:.2} µs (diff: +{:.2} µs)",
        p99_us, p99_target_us, p99_us - p99_target_us
    );
}
