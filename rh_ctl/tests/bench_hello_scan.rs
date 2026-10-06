//! Perf evidence for P4j item 2: append_intent latency while a full-journal hello scan runs.
//! Prints numbers; asserts only that the sample sizes are not degenerate.
use rh_ctl::journal::{JournalOptions, PresendJournal};
use rh_ctl::types::OrderSent;
use std::os::unix::fs::PermissionsExt;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Instant;

fn order(i: u64) -> OrderSent {
    OrderSent {
        msg_type: "order_sent".to_string(),
        seq: i,
        ts_ms: 1_700_000_000_000 + i,
        order_id: format!("bench_{}", i),
        lease_id: "lease".to_string(),
        nonce: i,
        tx_hash: format!("0x{:064x}", i),
        worst_case_wei: 1000,
        quote_block: 100,
        head_block_at_send: 100,
        journal_seq: i,
        t_int_ns: 1,
        classification: None,
    }
}

fn pct(v: &mut Vec<f64>, p: usize) -> f64 {
    v.sort_by(|a, b| a.partial_cmp(b).unwrap());
    v[((v.len() * p) / 100).min(v.len() - 1)]
}

#[test]
#[ignore = "perf evidence (~80 s): run with --ignored --nocapture"]
fn bench_append_latency_during_hello_scan() {
    let n_orders: u64 = std::env::var("BENCH_ORDERS").ok().and_then(|s| s.parse().ok()).unwrap_or(20_000);
    let dir = tempfile::tempdir().unwrap();
    std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let path = dir.path().join("bench.bin");
    let j = Arc::new(
        PresendJournal::open_with_options(
            &path,
            JournalOptions {
                capacity: 64 * 1024 * 1024,
                use_odsync: false,
                enable_bg_extender: false,
                low_water_mark_slots: 0,
            },
        )
        .unwrap(),
    );
    for i in 0..n_orders {
        j.append_intent(&order(i + 1)).unwrap();
    }

    // Baseline: appends with no scan running.
    let mut base = Vec::new();
    for i in 0..300u64 {
        let t = Instant::now();
        j.append_intent(&order(n_orders + 1 + i)).unwrap();
        base.push(t.elapsed().as_nanos() as f64 / 1000.0);
    }

    // Under scan: 5 rounds; each round the scanner thread forces a rescan (epoch was bumped by
    // the preceding append) while the main thread keeps appending until the scan returns.
    let mut during = Vec::new();
    let mut scan_ms = Vec::new();
    let mut next = n_orders + 1000;
    for _ in 0..5 {
        j.append_intent(&order(next)).unwrap();
        next += 1;
        let done = Arc::new(AtomicBool::new(false));
        let (jc, dc) = (j.clone(), done.clone());
        let started = Arc::new(AtomicBool::new(false));
        let sc = started.clone();
        let h = std::thread::spawn(move || {
            sc.store(true, Ordering::SeqCst);
            let t = Instant::now();
            let r = jc.open_orders_cached().unwrap();
            let ms = t.elapsed().as_secs_f64() * 1000.0;
            dc.store(true, Ordering::SeqCst);
            (ms, r.len())
        });
        while !started.load(Ordering::SeqCst) {}
        while !done.load(Ordering::SeqCst) {
            let t = Instant::now();
            j.append_intent(&order(next)).unwrap();
            let us = t.elapsed().as_nanos() as f64 / 1000.0;
            next += 1;
            during.push(us);
        }
        let (ms, _len) = h.join().unwrap();
        scan_ms.push(ms);
    }
    let (b50, b99) = (pct(&mut base.clone(), 50), pct(&mut base.clone(), 99));
    let (d50, d99) = (pct(&mut during.clone(), 50), pct(&mut during.clone(), 99));
    let dmax = during.iter().cloned().fold(0.0, f64::max);
    let bmax = base.iter().cloned().fold(0.0, f64::max);
    println!(
        "[BENCH] orders={} scan_ms={:?}\n[BENCH] append baseline n={} p50={:.1}us p99={:.1}us max={:.1}us\n[BENCH] append during scan n={} p50={:.1}us p99={:.1}us max={:.1}us",
        n_orders, scan_ms.iter().map(|x| (x * 10.0).round() / 10.0).collect::<Vec<_>>(),
        base.len(), b50, b99, bmax, during.len(), d50, d99, dmax
    );
    assert!(base.len() == 300);
    assert!(!during.is_empty(), "DEGENERATE: no appends completed while scan running (appends blocked for whole scan?)");
}
