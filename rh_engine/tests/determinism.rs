use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::LiveRpcConfig;
use rh_engine::recording_rpc::SharedTapeRecorder;
use rh_engine::shadow_instr::{handle_node_log, LatHists, ShadowInstr};
use rh_engine::timing::SanityParams;
use rh_engine::worker_pool::RpcWorkerPool;
use rh_hotpath::event::NodeFullLog;
use rh_replay::clock::ClockMode;
use rh_replay::config::Config;
use rh_replay::loader::{load_watchlist, open_reader, read_corpus_meta, CorpusReader};
use rh_replay::pipeline::Pipeline;
use rh_replay::replay::run_check_decisions;
use rh_replay::rpc::{RpcClient, RpcError, TapeRpc};
use rh_replay::types::{PairPersistenceTable, TaxCache};
use serde_json::json;
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tempfile::tempdir;

fn spawn_fixture_rpc_server(
    tape_rpc: Arc<Mutex<TapeRpc>>,
) -> (String, Arc<AtomicBool>, std::thread::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let url = format!("http://127.0.0.1:{}", port);
    let running = Arc::new(AtomicBool::new(true));
    let running_clone = running.clone();

    let handle = std::thread::spawn(move || {
        listener.set_nonblocking(true).unwrap();
        while running_clone.load(Ordering::Relaxed) {
            let (mut stream, _) = match listener.accept() {
                Ok(conn) => conn,
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    std::thread::sleep(Duration::from_millis(1));
                    continue;
                }
                Err(_) => break,
            };

            let tape_rpc_inner = tape_rpc.clone();
            let running_inner = running_clone.clone();

            std::thread::spawn(move || {
                let _ = stream.set_read_timeout(Some(Duration::from_millis(5000)));
                let mut reader = BufReader::new(match stream.try_clone() {
                    Ok(s) => s,
                    Err(_) => return,
                });

                while running_inner.load(Ordering::Relaxed) {
                    let mut line = String::new();
                    let mut content_length = 0usize;
                    loop {
                        line.clear();
                        match reader.read_line(&mut line) {
                            Ok(0) => return,
                            Ok(_) => {
                                let trimmed = line.trim();
                                if trimmed.is_empty() {
                                    break;
                                }
                                if let Some((k, v)) = trimmed.split_once(':') {
                                    if k.trim().eq_ignore_ascii_case("content-length") {
                                        content_length = v.trim().parse().unwrap_or(0);
                                    }
                                }
                            }
                            Err(_) => return,
                        }
                    }
                    if content_length == 0 {
                        return;
                    }

                    let mut body = vec![0u8; content_length];
                    if reader.read_exact(&mut body).is_err() {
                        return;
                    }

                    let req_json: serde_json::Value = match serde_json::from_slice(&body) {
                        Ok(v) => v,
                        Err(_) => return,
                    };

                    let id = req_json.get("id").cloned().unwrap_or(json!(1));
                    let method = req_json.get("method").and_then(|m| m.as_str()).unwrap_or("");
                    let params = req_json
                        .get("params")
                        .and_then(|p| p.as_array())
                        .cloned()
                        .unwrap_or_default();

                    let resp_body = {
                        let mut lock = tape_rpc_inner.lock().unwrap();
                        let res = lock.call_raw(method, &params);
                        match res {
                            Ok((Some(res_str), _)) => {
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "result": res_str,
                                })
                            }
                            Ok((None, Some(err_str))) => {
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "error": { "code": -32000, "message": err_str },
                                })
                            }
                            Ok((None, None)) => {
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "result": "0x",
                                })
                            }
                            Err(e) => {
                                let err_msg: String = match e {
                                    RpcError::TapeMiss(m) => format!("TAPE_MISS: {m}"),
                                    RpcError::RpcFailed(m) => m,
                                    other => other.to_string(),
                                };
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "error": { "code": -32000, "message": err_msg },
                                })
                            }
                        }
                    };

                    let resp_bytes = serde_json::to_vec(&resp_body).unwrap();
                    let http_response = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n",
                        resp_bytes.len()
                    );

                    if stream.write_all(http_response.as_bytes()).is_err() {
                        return;
                    }
                    if stream.write_all(&resp_bytes).is_err() {
                        return;
                    }
                    let _ = stream.flush();
                }
            });
        }
    });

    (url, running, handle)
}

#[test]
fn test_synthetic_shadow_determinism_offline() {
    // Real f2 data is not in the repo. Override with RH_DET_REALDATA_DIR / RH_DET_WATCHLIST;
    // RH_DET_REQUIRE=1 turns a missing-data skip into a failure.
    let realdata_owned = std::env::var("RH_DET_REALDATA_DIR").unwrap_or_else(|_| "/private/tmp/claude-501/-Volumes-My-Passport-Local-Migrations-mev-bot-work-20261004-mev-bot--claude-worktrees-nitro-node-deploy-plan-8d1928/ab44fd4d-077c-4217-a3be-e324e5a2f8b3/scratchpad/realdata".to_string());
    let realdata_dir = Path::new(&realdata_owned);
    let watchlist_owned =
        std::env::var("RH_DET_WATCHLIST").unwrap_or_else(|_| "/tmp/f2_watchlist.json".to_string());
    let f2_corpus = realdata_dir.join("f2.corpus.jsonl.gz");
    let f2_tape = realdata_dir.join("f2.tape.jsonl.gz");
    let watchlist_path = Path::new(&watchlist_owned);
    let tax_cache_path = realdata_dir.join("rh_tax_probe_cache.engine.20261005a.json");
    let pair_persistence_path = realdata_dir.join("pair_persistence_all3_f7976d5.json");

    if !f2_corpus.exists() || !f2_tape.exists() || !watchlist_path.exists() {
        assert!(
            std::env::var("RH_DET_REQUIRE").as_deref() != Ok("1"),
            "[Determinism Test] REQUIRED but real data missing (dir={})",
            realdata_dir.display()
        );
        eprintln!("[Determinism Test] SKIPPED: real data missing (dir={}); this pass proves nothing.", realdata_dir.display());
        return;
    }

    println!("[Determinism Test] Loading f2 tape fixture...");
    let tape_rpc_fixture = TapeRpc::from_file(&f2_tape).expect("Failed to load f2 tape");
    let tape_rpc_shared = Arc::new(Mutex::new(tape_rpc_fixture));

    let (fake_rpc_url, server_running, server_handle) =
        spawn_fixture_rpc_server(tape_rpc_shared.clone());
    println!("[Determinism Test] Spawned fake live RPC server at {fake_rpc_url}");

    let out_dir = tempdir().expect("Failed to create tempdir");
    let corpus_out_path = out_dir.path().join("corpus.jsonl.gz");
    let tape_out_path = out_dir.path().join("tape.jsonl.gz");
    let decisions_out_path = out_dir.path().join("decisions.jsonl");

    let tape_recorder =
        SharedTapeRecorder::from_path(&tape_out_path).expect("Failed to create SharedTapeRecorder");

    let rpc_cfg = LiveRpcConfig {
        url: fake_rpc_url.clone(),
        timeout: Duration::from_millis(500),
        allow_remote_rpc: false,
    };
    let worker_pool = RpcWorkerPool::spawn_live(4, rpc_cfg, Some(tape_recorder.clone()))
        .expect("Failed to spawn worker pool");

    let watchlist = load_watchlist(watchlist_path).expect("Failed to load watchlist");
    let tax_cache = TaxCache::load_from_file(&tax_cache_path).expect("Failed to load tax cache");
    let pair_persistence = PairPersistenceTable::load_from_file(&pair_persistence_path)
        .expect("Failed to load pair persistence");
    let corpus_meta = read_corpus_meta(&f2_corpus).expect("Failed to read corpus meta");

    let first_block = corpus_meta
        .as_ref()
        .and_then(|m| m.bootstrap_pinned_block.or(m.from_block))
        .unwrap_or(387140813);

    let shadow_cfg = Config {
        corpus: f2_corpus.clone(),
        oracle: None,
        decisions: None,
        watchlist: watchlist_path.to_path_buf(),
        out: out_dir.path().to_path_buf(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        tape: None,
        tax_cache: Some(tax_cache_path.clone()),
        pair_persistence: Some(pair_persistence_path.clone()),
        max_pair_close_le1_frac: 0.10,
        pair_persist_unknown: "allow".to_string(),
        min_pair_persist_p50_blocks: 0.0,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        effective_fee_hurdle: "on".to_string(),
        skip_hooked_signals: true,
        max_quote_lag_blocks: 2,
        market_refs_interval: 60.0,
        bootstrap_concurrency: 16,
        dump_orders: None,
        eth_price_usd: corpus_meta.as_ref().and_then(|m| m.eth_price_usd),
        base_fee_gwei: 0.1,
        clock: ClockMode::Live,
    };

    let mut pl = Pipeline::new(
        &shadow_cfg,
        &watchlist,
        None,
        tax_cache,
        pair_persistence,
        shadow_cfg.eth_price_usd,
    );
    pl.set_worker_channels(worker_pool.job_sender(), worker_pool.result_receiver());
    pl.startup_eager_bootstrap_live(first_block);

    println!("[Determinism Test] Draining eager bootstrap across workers...");
    let drain_start = Instant::now();
    while !pl.eager_bootstrap_done && pl.in_flight_count() > 0 {
        pl.pump_bootstrap_results();
        if pl.in_flight_count() > 0 {
            std::thread::sleep(Duration::from_millis(2));
        }
    }
    println!(
        "[Determinism Test] Eager bootstrap complete in {:.2?}: initialized {} windows",
        drain_start.elapsed(),
        pl.lss.windows.values().filter(|w| w.window.initialized).count()
    );
    let _ = pl.take_applied_jobs();

    let mut corpus_writer = CorpusWriter::from_path_with_pinned_block(
        &corpus_out_path,
        Some(&fake_rpc_url),
        Some(first_block),
    )
    .expect("Failed to create CorpusWriter");
    let decisions_file = File::create(&decisions_out_path).expect("Failed to create decisions file");
    let mut decisions_writer = std::io::BufWriter::new(decisions_file);

    let corpus_file = open_reader(&f2_corpus).expect("Failed to open f2 corpus");
    let mut corpus_reader = CorpusReader::new(corpus_file);

    println!("[Determinism Test] Running synthetic shadow ingest over logs...");
    let mut total_logs = 0u64;
    let mut instr = ShadowInstr::new(
        Vec::<u8>::new(),
        false,
        0,
        SanityParams { max_gross_over_notional: 0.05, min_swaps_per_pool: 5 },
    );
    let mut lat = LatHists::new();

    while let Ok(Some(raw_log)) = corpus_reader.next_log() {
        let decoded = match raw_log.decode() {
            Ok(d) => d,
            Err(_) => continue,
        };

        let now_ns = rh_hotpath::clock::mono_ns();

        let node_log = NodeFullLog {
            recv_ns: now_ns,
            parsed_ns: now_ns + 500,
            block: decoded.block,
            tx_hash: decoded.tx_hash,
            tx_index: decoded.tx_index,
            log_index: decoded.log_index,
            address: decoded.address,
            topic0: decoded.topics.first().copied().unwrap_or([0u8; 32]),
            removed: decoded.removed,
            data_len: decoded.data.len(),
            topics: decoded.topics.to_vec(),
            data: decoded.data.clone(),
            block_hash: None,
        };

        // Same function the live `rh-engine shadow` loop runs per node log.
        let dequeued_ns = rh_hotpath::clock::mono_ns();
        handle_node_log(
            &mut pl,
            &mut corpus_writer,
            &mut decisions_writer,
            &mut instr,
            &mut lat,
            &node_log,
            dequeued_ns,
        )
        .expect("handle_node_log failed");

        total_logs += 1;
    }

    corpus_writer.finish().expect("Failed to finish corpus");
    decisions_writer.flush().expect("Failed to flush decisions");
    drop(decisions_writer);
    let _ = worker_pool.shutdown();
    let tape_records = tape_recorder.finish().expect("Failed to finish tape");

    // Hot thread must have issued 0 direct RPC calls
    assert_eq!(
        pl.hot_thread_rpc_calls,
        0,
        "Hot thread issued RPC calls directly in live mode!"
    );

    println!(
        "[Determinism Test] Synthetic shadow run completed: logs={total_logs}, tape_records={tape_records}"
    );

    // Stop mock server
    server_running.store(false, Ordering::Relaxed);
    let _ = server_handle.join();

    // -------------------------------------------------------------
    // Determinism check: replay with `--clock recorded` against generated corpus + tape + decisions
    // -------------------------------------------------------------
    println!("[Determinism Test] Starting determinism check with ClockMode::Recorded...");

    let check_cfg = Config {
        corpus: corpus_out_path,
        oracle: None,
        decisions: Some(decisions_out_path),
        watchlist: watchlist_path.to_path_buf(),
        out: out_dir.path().to_path_buf(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        tape: Some(tape_out_path),
        tax_cache: Some(tax_cache_path),
        pair_persistence: Some(pair_persistence_path),
        max_pair_close_le1_frac: 0.10,
        pair_persist_unknown: "allow".to_string(),
        min_pair_persist_p50_blocks: 0.0,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        effective_fee_hurdle: "on".to_string(),
        skip_hooked_signals: true,
        max_quote_lag_blocks: 2,
        market_refs_interval: 60.0,
        bootstrap_concurrency: 16,
        dump_orders: None,
        eth_price_usd: corpus_meta.as_ref().and_then(|m| m.eth_price_usd),
        base_fee_gwei: 0.1,
        clock: ClockMode::Recorded,
    };

    let sockets_before = rh_engine::live_rpc::total_sockets_opened();
    let check_stats = run_check_decisions(&check_cfg).expect("Determinism check failed!");
    let sockets_after = rh_engine::live_rpc::total_sockets_opened();

    assert_eq!(
        sockets_before, sockets_after,
        "Replay must open zero sockets (assert)! sockets_before={}, sockets_after={}",
        sockets_before, sockets_after
    );
    assert_eq!(
        rh_engine::live_rpc::active_sockets(),
        0,
        "No active sockets should remain open after mock server and workers shut down"
    );

    assert_eq!(check_stats.tape_miss_count, 0, "Encountered tape misses!");
    assert_eq!(
        check_stats.logs_matched, total_logs,
        "Mismatch in total logs verified"
    );
    assert_eq!(
        check_stats.signals_matched, instr.acct.signals_total,
        "Mismatch in total signals verified"
    );
    assert!(check_stats.logs_matched > 0, "No logs were checked!");
    println!("[Determinism Test] PASSED 100% exact reproduction!");
}

#[test]
fn test_concurrent_completion_order_race_repro() {
    use rh_replay::pipeline::{WorkerJob, WorkerResult};
    use std::sync::atomic::AtomicUsize;

    // 1. Synthetic tape fixture: same key ("eth_gasPrice", []) with 2 distinct answers
    let out_dir = tempdir().expect("tempdir");
    let fixture_tape_path = out_dir.path().join("fixture_tape.jsonl.gz");
    let rec_tape_path = out_dir.path().join("recorded_tape.jsonl.gz");

    {
        let f = File::create(&fixture_tape_path).unwrap();
        let mut gz = flate2::write::GzEncoder::new(f, flate2::Compression::default());
        let r1 = json!({
            "seq": 1,
            "method": "eth_gasPrice",
            "params": [],
            "result": "0x1111"
        });
        let r2 = json!({
            "seq": 2,
            "method": "eth_gasPrice",
            "params": [],
            "result": "0x2222"
        });
        gz.write_all(serde_json::to_string(&r1).unwrap().as_bytes()).unwrap();
        gz.write_all(b"\n").unwrap();
        gz.write_all(serde_json::to_string(&r2).unwrap().as_bytes()).unwrap();
        gz.write_all(b"\n").unwrap();
        gz.finish().unwrap();
    }

    let fixture_tape = TapeRpc::from_file(&fixture_tape_path).unwrap();
    let fixture_tape_shared = Arc::new(Mutex::new(fixture_tape));

    // 2. Spawn a mock RPC server that forces the race:
    // Request 1 arrives -> pops 0x1111 -> paused until Request 2 finishes
    // Request 2 arrives -> pops 0x2222 -> finishes immediately and sends response to worker
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let url = format!("http://127.0.0.1:{}", port);

    let server_running = Arc::new(AtomicBool::new(true));
    let server_running_c = server_running.clone();
    let req_counter = Arc::new(AtomicUsize::new(0));

    let (req2_done_tx, req2_done_rx) = crossbeam_channel::bounded::<()>(1);

    let server_handle = std::thread::spawn(move || {
        listener.set_nonblocking(true).unwrap();
        while server_running_c.load(Ordering::Relaxed) {
            let (mut stream, _) = match listener.accept() {
                Ok(conn) => conn,
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    std::thread::sleep(Duration::from_millis(1));
                    continue;
                }
                Err(_) => break,
            };

            let tape_inner = fixture_tape_shared.clone();
            let req_counter_inner = req_counter.clone();
            let req2_done_tx_inner = req2_done_tx.clone();
            let req2_done_rx_inner = req2_done_rx.clone();

            std::thread::spawn(move || {
                let _ = stream.set_read_timeout(Some(Duration::from_millis(5000)));
                let mut reader = BufReader::new(match stream.try_clone() {
                    Ok(s) => s,
                    Err(_) => return,
                });

                let mut line = String::new();
                let mut content_length = 0usize;
                loop {
                    line.clear();
                    match reader.read_line(&mut line) {
                        Ok(0) => return,
                        Ok(_) => {
                            let trimmed = line.trim();
                            if trimmed.is_empty() {
                                break;
                            }
                            if let Some((k, v)) = trimmed.split_once(':') {
                                if k.trim().eq_ignore_ascii_case("content-length") {
                                    content_length = v.trim().parse().unwrap_or(0);
                                }
                            }
                        }
                        Err(_) => return,
                    }
                }
                if content_length == 0 {
                    return;
                }
                let mut body = vec![0u8; content_length];
                if reader.read_exact(&mut body).is_err() {
                    return;
                }
                let req_json: serde_json::Value = match serde_json::from_slice(&body) {
                    Ok(v) => v,
                    Err(_) => return,
                };
                let id = req_json.get("id").cloned().unwrap_or(json!(1));
                let method = req_json.get("method").and_then(|m| m.as_str()).unwrap_or("");
                let params = req_json.get("params").and_then(|p| p.as_array()).cloned().unwrap_or_default();

                let (resp_body, req_num) = {
                    let mut lock = tape_inner.lock().unwrap();
                    let num = req_counter_inner.fetch_add(1, Ordering::SeqCst) + 1;
                    let (res_opt, err_opt) = lock.call_raw(method, &params).unwrap();
                    let b = json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "result": res_opt,
                        "error": err_opt,
                    });
                    (b, num)
                };

                // Request 1 waits for Request 2 to complete before sending response
                if req_num == 1 {
                    let _ = req2_done_rx_inner.recv_timeout(Duration::from_secs(5));
                }

                let resp_bytes = serde_json::to_vec(&resp_body).unwrap();
                let http_response = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    resp_bytes.len()
                );
                let _ = stream.write_all(http_response.as_bytes());
                let _ = stream.write_all(&resp_bytes);
                let _ = stream.flush();

                // If Request 2, notify Request 1 that Request 2 has finished and sent response
                if req_num == 2 {
                    // Small sleep so Request 2's worker records to SharedTapeRecorder first
                    std::thread::sleep(Duration::from_millis(50));
                    let _ = req2_done_tx_inner.send(());
                }
            });
        }
    });

    // 3. Worker pool with SharedTapeRecorder
    let recorder = SharedTapeRecorder::from_path(&rec_tape_path).unwrap();
    let rpc_cfg = LiveRpcConfig {
        url,
        timeout: Duration::from_millis(1000),
        allow_remote_rpc: false,
    };
    let pool = RpcWorkerPool::spawn_live(2, rpc_cfg, Some(recorder.clone())).unwrap();

    // Send Job 1 (first issued) and Job 2 (second issued)
    pool.job_sender().send(WorkerJob::MarketRefs).unwrap();
    std::thread::sleep(Duration::from_millis(10));
    pool.job_sender().send(WorkerJob::MarketRefs).unwrap();

    // Collect both results from worker pool
    let mut results = Vec::new();
    for _ in 0..2 {
        if let Ok(WorkerResult::MarketRefs { base_fee_wei, .. }) = pool.result_receiver().recv_timeout(Duration::from_secs(5)) {
            results.push(base_fee_wei.unwrap());
        }
    }
    assert_eq!(results.len(), 2);
    // Because Worker 2 completed first, results are received in completion order: [0x2222, 0x1111]
    assert_eq!(results[0], 0x2222, "Second-issued request completed first");
    assert_eq!(results[1], 0x1111, "First-issued request completed second");

    drop(pool);
    server_running.store(false, Ordering::Relaxed);
    let _ = server_handle.join();
    let rec_count = recorder.finish().unwrap();
    assert_eq!(rec_count, 2);

    // 4. Replay from the newly recorded tape in issue order (Job 1, then Job 2)
    let mut replay_tape = TapeRpc::from_file(&rec_tape_path).unwrap();
    let (replay_ans1, _) = replay_tape.call_raw("eth_gasPrice", &[]).unwrap();
    let (replay_ans2, _) = replay_tape.call_raw("eth_gasPrice", &[]).unwrap();

    println!("[Race Repro Evidence] Live completion order: [0x{:x}, 0x{:x}]", results[0], results[1]);
    println!("[Race Repro Evidence] Replayed Job 1 got: {:?}", replay_ans1);
    println!("[Race Repro Evidence] Replayed Job 2 got: {:?}", replay_ans2);

    // Live run: Job 1 was issued first, consumed 0x1111 from upstream fixture.
    // Live run: Job 2 was issued second, consumed 0x2222 from upstream fixture.
    // Because Job 2 completed first, the recorded tape stored [0x2222, 0x1111] in completion order.
    // Without ID matching, Replay serves FIFO:
    // Replayed Job 1 gets 0x2222 (WRONG! Should have gotten 0x1111!)
    // Replayed Job 2 gets 0x1111 (WRONG! Should have gotten 0x2222!)
    assert_eq!(replay_ans1.as_deref(), Some("0x2222"), "CONFIRMED ROOT CAUSE: Job 1 got Job 2's answer!");
    assert_eq!(replay_ans2.as_deref(), Some("0x1111"), "CONFIRMED ROOT CAUSE: Job 2 got Job 1's answer!");
    println!("[Race Repro Evidence] Hypothesis CONFIRMED: Replay inverted the answers due to completion-order tape recording!");
}
