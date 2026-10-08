use crate::mock_server::{MockServerResponse, MockTlsServer};
use crate::observation::{HttpResponseObservation, ResponseObserver, mono_ns};
use crate::{LiveKeys, Mode, Sender, SenderConfig, SignedRawTx};
use rh_ctl::{gate::CheckOrder, test_helpers::TestGateEnv};
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicU64, Ordering},
};
use std::time::{Duration, Instant};
#[derive(Default)]
struct Sink {
    event: Mutex<Option<HttpResponseObservation>>,
    dropped: AtomicU64,
}
impl ResponseObserver for Sink {
    fn try_emit(&self, e: HttpResponseObservation) {
        if let Ok(mut slot) = self.event.try_lock()
            && slot.is_none()
        {
            *slot = Some(e);
            return;
        }
        self.dropped.fetch_add(1, Ordering::Relaxed);
    }
}
fn run_case(body: String, expected_association: &str, should_halt: bool, sends: usize) {
    let server = MockTlsServer::start();
    server.set_response_mode(MockServerResponse::DelayedJson(
        Duration::from_millis(300),
        body,
    ));
    let keys = LiveKeys::new_test_token();
    let mut sender = Sender::new_test_mock(
        SenderConfig {
            mode: Mode::Live,
            host: "localhost".into(),
            port: server.addr().port(),
            enable_keep_alive_pinger: false,
        },
        server.addr(),
        server.client_config(),
        Some(keys.clone()),
    )
    .unwrap();
    sender.pause_maintenance_for_test();
    let sink = Arc::new(Sink::default());
    assert!(sender.set_response_observer(sink.clone()));
    let gate = TestGateEnv::new(0);
    let txhash = format!("0x{}", "11".repeat(32));
    let start = Instant::now();
    for i in 0..sends {
        let tx = SignedRawTx {
            order_id: format!("observation_{i}"),
            tx_hash: txhash.clone(),
            nonce: i as u64,
            raw_bytes: vec![2, 1, 3],
            timestamp_max: None,
        };
        let order = CheckOrder {
            order_id: tx.order_id.clone(),
            quote_block: 100,
            head_block: 100,
            now_unix: 1.0,
            nonce: tx.nonce,
            worst_case_wei: 1000,
        };
        let permit = gate.issue_committed_permit(&order, &tx.tx_hash);
        sender.send_raw(&tx, Some(&keys), &permit, true).unwrap();
    }
    let returned = mono_ns();
    let return_elapsed = start.elapsed();
    assert!(
        return_elapsed < Duration::from_millis(200),
        "send waited for delayed response: {return_elapsed:?}"
    );
    assert!(sink.event.lock().unwrap().is_none());
    let deadline = Instant::now() + Duration::from_secs(4);
    loop {
        let has = sink.event.lock().unwrap().is_some();
        let dropped = sink.dropped.load(Ordering::Relaxed);
        if has && (sends == 1 || dropped > 0) {
            break;
        }
        assert!(Instant::now() < deadline, "missing response observation");
        std::thread::sleep(Duration::from_millis(10));
    }
    let event = sink.event.lock().unwrap().unwrap();
    assert!(event.first_plaintext_seen_ns > returned);
    assert!(event.response_complete_seen_ns >= event.first_plaintext_seen_ns);
    assert_eq!(event.association, expected_association);
    assert_eq!(sender.is_halted(), should_halt);
    println!(
        "return_us={} delayed_response_us={} association={} dropped={} halted={}",
        return_elapsed.as_micros(),
        (event.response_complete_seen_ns - returned) / 1000,
        event.association,
        sink.dropped.load(Ordering::Relaxed),
        sender.is_halted()
    );
}
#[test]
fn delayed_response_returns_before_http_and_queue_drop_does_not_halt() {
    run_case(
        format!(
            r#"{{"jsonrpc":"2.0","id":1,"result":"0x{}"}}"#,
            "11".repeat(32)
        ),
        "MATCHED_RESULT",
        false,
        2,
    );
}
#[test]
fn wrong_id_is_observational_unknown_without_new_safety_halt() {
    run_case(
        format!(
            r#"{{"jsonrpc":"2.0","id":999,"result":"0x{}"}}"#,
            "11".repeat(32)
        ),
        "UNKNOWN",
        false,
        1,
    );
}
#[test]
fn rpc_error_is_sanitized_and_preserves_existing_halt() {
    run_case(
        r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"secret test message"}}"#
            .into(),
        "MATCHED_ERROR",
        true,
        1,
    );
}

#[test]
fn real_partial_eof_observation_never_claims_complete_or_accepted() {
    for truncated in [false, true] {
        let server = MockTlsServer::start();
        let body = format!(
            r#"{{"jsonrpc":"2.0","id":1,"result":"0x{}"}}"#,
            "11".repeat(32)
        );
        server.set_response_mode(if truncated {
            MockServerResponse::TruncatedJson(body)
        } else {
            MockServerResponse::FragmentedJson(body)
        });
        let keys = LiveKeys::new_test_token();
        let mut sender = Sender::new_test_mock(
            SenderConfig {
                mode: Mode::Live,
                host: "localhost".into(),
                port: server.addr().port(),
                enable_keep_alive_pinger: false,
            },
            server.addr(),
            server.client_config(),
            Some(keys.clone()),
        )
        .unwrap();
        sender.pause_maintenance_for_test();
        let sink = Arc::new(Sink::default());
        sender.set_response_observer(sink.clone());
        let gate = TestGateEnv::new(0);
        let tx = SignedRawTx {
            order_id: "partial".into(),
            tx_hash: format!("0x{}", "11".repeat(32)),
            nonce: 0,
            raw_bytes: vec![2, 1],
            timestamp_max: None,
        };
        let order = CheckOrder {
            order_id: tx.order_id.clone(),
            quote_block: 100,
            head_block: 100,
            now_unix: 1.0,
            nonce: 0,
            worst_case_wei: 1000,
        };
        let permit = gate.issue_committed_permit(&order, &tx.tx_hash);
        sender.send_raw(&tx, Some(&keys), &permit, true).unwrap();
        let deadline = Instant::now() + Duration::from_secs(3);
        while sink.event.lock().unwrap().is_none() {
            assert!(Instant::now() < deadline);
            std::thread::sleep(Duration::from_millis(10));
        }
        let obs = sink.event.lock().unwrap().unwrap();
        assert!(obs.first_plaintext_seen_ns > 0);
        assert!(obs.headers_complete_seen_ns >= obs.first_plaintext_seen_ns);
        if truncated {
            assert_eq!(obs.response_complete_seen_ns, 0);
            assert_eq!(obs.association, "UNKNOWN");
            assert!(sender.is_halted());
        } else {
            assert!(obs.response_complete_seen_ns > obs.headers_complete_seen_ns);
            assert_eq!(obs.association, "MATCHED_RESULT");
            assert!(!sender.is_halted());
        }
        println!(
            "fragmented={} complete_ns={} classification={} halted={}",
            !truncated,
            obs.response_complete_seen_ns,
            obs.classification,
            sender.is_halted()
        );
    }
}

#[test]
fn paired_observer_enabled_disabled_send_latency() {
    let mut stats = Vec::new();
    for enabled in [false, true] {
        let server = MockTlsServer::start();
        let keys = LiveKeys::new_test_token();
        let mut sender = Sender::new_test_mock(
            SenderConfig {
                mode: Mode::Live,
                host: "localhost".into(),
                port: server.addr().port(),
                enable_keep_alive_pinger: false,
            },
            server.addr(),
            server.client_config(),
            Some(keys.clone()),
        )
        .unwrap();
        let sink = Arc::new(BenchSink {
            stamps: Mutex::new(Vec::with_capacity(128)),
            dropped: AtomicU64::new(0),
        });
        if enabled {
            sender.set_response_observer(sink.clone());
        }
        let gate = TestGateEnv::new(0);
        let mut us = Vec::new();
        for i in 0..110 {
            let tx = SignedRawTx {
                order_id: format!("paired_{i}"),
                tx_hash: format!("0x{:064x}", i + 1),
                nonce: i as u64,
                raw_bytes: vec![2, 1, i as u8],
                timestamp_max: None,
            };
            server.register_tx(&tx.raw_bytes, &tx.tx_hash);
            let order = CheckOrder {
                order_id: tx.order_id.clone(),
                quote_block: 100,
                head_block: 100,
                now_unix: 1.0,
                nonce: tx.nonce,
                worst_case_wei: 1000,
            };
            let permit = gate.issue_committed_permit(&order, &tx.tx_hash);
            let start = Instant::now();
            sender.send_raw(&tx, Some(&keys), &permit, true).unwrap();
            if i >= 10 {
                us.push(start.elapsed().as_nanos() as f64 / 1000.0);
            }
            // Same pacing for both modes; includes old reader locking in measured send call.
            std::thread::sleep(Duration::from_millis(2));
        }
        us.sort_by(f64::total_cmp);
        let p50 = us[49];
        let p99 = us[98];
        println!(
            "paired enabled={enabled} n={} P50_us={p50:.3} P99_us={p99:.3} observation_drop={}",
            us.len(),
            sink.dropped.load(Ordering::Relaxed)
        );
        if enabled {
            let hist = sink.stamps.lock().unwrap();
            for idx in 0..2 {
                let mut vals: Vec<u64> = hist
                    .iter()
                    .skip(10)
                    .map(|r| if idx == 0 { r.0 } else { r.1 })
                    .collect();
                vals.sort_unstable();
                let n = vals.len();
                assert!(n >= 30);
                println!(
                    "reader_profile field={} n={} P50_ns={} P99_ns={}",
                    if idx == 0 {
                        "read_lock"
                    } else {
                        "observer_after_unlock"
                    },
                    n,
                    vals[(n - 1) / 2],
                    vals[(n * 99).div_ceil(100) - 1]
                );
            }
        }
        stats.push((p50, p99));
        assert!(!sender.is_halted());
    }
    println!(
        "paired_delta_enabled_minus_disabled_P50_us={:.3} P99_us={:.3}; baseline_is_same_binary_observer_off_not_prepatch",
        stats[1].0 - stats[0].0,
        stats[1].1 - stats[0].1
    );
}

struct BenchSink {
    stamps: Mutex<Vec<(u64, u64)>>,
    dropped: AtomicU64,
}
impl ResponseObserver for BenchSink {
    fn try_emit(&self, e: HttpResponseObservation) {
        if let Ok(mut hist) = self.stamps.try_lock()
            && hist.len() < 128
        {
            hist.push((
                e.reader_lock_released_ns
                    .saturating_sub(e.reader_lock_acquired_ns),
                e.observation_done_ns
                    .saturating_sub(e.reader_lock_released_ns),
            ));
            return;
        }
        self.dropped.fetch_add(1, Ordering::Relaxed);
    }
}
