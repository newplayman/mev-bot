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
use rh_replay::rpc::{canonical_json, RpcClient, TapeRpc};
use rh_replay::types::{PairPersistenceTable, TaxCache};
use serde_json::json;
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tempfile::tempdir;

/// Content-addressed idempotent fixture: the same (method, canonical_params) always returns the
/// same recorded answer and entries are NEVER consumed.  This is critical for the determinism
/// test: 4 concurrent workers may issue the same RPC request; they must all receive the same
/// answer regardless of arrival order, so the engine's output is a pure function of the corpus
/// log stream — not of thread scheduling.
///
/// Build: scan the tape once; for each unique (method, canonical_params) key keep the FIRST
/// recorded answer (bootstraps are pinned-block calls, so the first answer is the relevant one).
struct DeterministicFixture {
    /// (method, canonical_params_json) -> (result_opt, error_opt)
    answers: HashMap<(String, String), (Option<String>, Option<String>)>,
}

impl DeterministicFixture {
    fn from_tape(tape: &TapeRpc) -> Self {
        let mut answers: HashMap<(String, String), (Option<String>, Option<String>)> = HashMap::new();
        for rec in tape.records.iter() {
            let canonical = canonical_json(&serde_json::Value::Array(rec.params.clone()));
            let key = (rec.method.clone(), canonical);
            if answers.contains_key(&key) {
                continue; // keep first recorded answer per key
            }
            // Resolve result / error same way TapeRpc does
            let mut err = rec.error.clone();
            if err.is_none() {
                if let Some(resp) = &rec.response {
                    if let Some(e) = resp.get("error") {
                        if !e.is_null() { err = Some(e.clone()); }
                    }
                }
            }
            let result_str = if err.is_some() {
                None
            } else {
                let mut res = rec.result.clone();
                if res.is_none() {
                    if let Some(resp) = &rec.response {
                        if let Some(r) = resp.get("result") {
                            if !r.is_null() { res = Some(r.clone()); }
                        }
                    }
                }
                match res {
                    Some(serde_json::Value::String(s)) if !s.is_empty() && s != "0x" => Some(s),
                    Some(other) => Some(other.to_string()),
                    None => None,
                }
            };
            let err_str = err.map(|e| {
                if let Some(s) = e.as_str() { s.to_string() }
                else { rh_replay::rpc::py_repr(&e) }
            });
            answers.insert(key, (result_str, err_str));
        }
        Self { answers }
    }
}

/// Spawn a deterministic content-addressed HTTP fixture server.
/// The fixture is wrapped in `Arc<DeterministicFixture>` (read-only, no mutex needed).
fn spawn_fixture_rpc_server(
    fixture: Arc<DeterministicFixture>,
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

            let fixture_inner = fixture.clone();
            let running_inner = running_clone.clone();

            std::thread::spawn(move || {
                let _ = stream.set_read_timeout(Some(Duration::from_millis(60000)));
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
                            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => {
                                if running_inner.load(Ordering::Relaxed) {
                                    continue;
                                } else {
                                    return;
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

                    let canonical = canonical_json(&serde_json::Value::Array(params));
                    let key = (method.to_string(), canonical.clone());
                    let resp_body = match fixture_inner.answers.get(&key) {
                        Some((Some(res_str), _)) => {
                            json!({"jsonrpc": "2.0", "id": id, "result": res_str})
                        }
                        Some((None, Some(err_str))) => {
                            json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32000, "message": err_str}})
                        }
                        Some((None, None)) => {
                            json!({"jsonrpc": "2.0", "id": id, "result": "0x"})
                        }
                        None => {
                            json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32000, "message": format!("FIXTURE_MISS: {method} {canonical}")}})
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
// IGNORED: The f2 fixture tape is id-less (no `seq` field in RPC records for bootstrap calls).
// During the live phase, the synthetic shadow pipeline issues eth_call bootstrap requests whose
// (method, canonical_params) keys are NOT present in the f2 tape (different pinned blocks, etc.),
// causing FIXTURE_MISS errors. The test therefore cannot meaningfully verify determinism without a
// fresh recording that includes id-tagged bootstrap RPC tape entries.  The REAL-recording check
// (tests/check_determinism.rs on run3-style data via RH_DET_RUN3_DIR env var) is the gating test.
// The race-repro test (test_concurrent_completion_order_race_repro) below is kept runnable.
#[ignore = "offline fixture tape is id-less; live phase issues requests the tape never saw (FIXTURE_MISS on bootstrap calls)"]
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
    // Build a content-addressed idempotent fixture from the tape; no FIFO consumption,
    // so concurrent workers always get the same answer for the same request.
    let fixture = Arc::new(DeterministicFixture::from_tape(&tape_rpc_fixture));
    println!("[Determinism Test] Fixture built: {} unique (method,params) keys", fixture.answers.len());

    let (fake_rpc_url, server_running, server_handle) =
        spawn_fixture_rpc_server(fixture.clone());
    println!("[Determinism Test] Spawned deterministic fake live RPC server at {fake_rpc_url}");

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
        quote_mode: rh_replay::config::QuoteMode::Legacy,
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
        stop_after_log: None,
        dump_state_at_log: None,
        max_tape_fallback_rate: 0.0,
        orders_per_log: rh_replay::config::OrdersPerLog::All,
        check_subset_all: None,
        check_subset_best1: None,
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
            recv_wall_bits: None,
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
        quote_mode: rh_replay::config::QuoteMode::Legacy,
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
        stop_after_log: None,
        dump_state_at_log: None,
        max_tape_fallback_rate: 0.0,
        orders_per_log: rh_replay::config::OrdersPerLog::All,
        check_subset_all: None,
        check_subset_best1: None,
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
    use std::collections::HashMap;
    use std::sync::atomic::AtomicUsize;

    let num_iterations = 50usize;

    // 1. Synthetic tape fixture: 50 pairs of ("eth_gasPrice", []) with distinct answers
    let out_dir = tempdir().expect("tempdir");
    let fixture_tape_path = out_dir.path().join("fixture_tape.jsonl.gz");
    let rec_tape_path = out_dir.path().join("recorded_tape.jsonl.gz");

    {
        let f = File::create(&fixture_tape_path).unwrap();
        let mut gz = flate2::write::GzEncoder::new(f, flate2::Compression::default());
        for i in 0..num_iterations {
            let r1 = json!({
                "seq": 2 * i + 1,
                "method": "eth_gasPrice",
                "params": [],
                "result": format!("0x{:04x}", 0x1000 + i)
            });
            let r2 = json!({
                "seq": 2 * i + 2,
                "method": "eth_gasPrice",
                "params": [],
                "result": format!("0x{:04x}", 0x2000 + i)
            });
            gz.write_all(serde_json::to_string(&r1).unwrap().as_bytes()).unwrap();
            gz.write_all(b"\n").unwrap();
            gz.write_all(serde_json::to_string(&r2).unwrap().as_bytes()).unwrap();
            gz.write_all(b"\n").unwrap();
        }
        gz.finish().unwrap();
    }

    let fixture_tape = TapeRpc::from_file(&fixture_tape_path).unwrap();
    let fixture_tape_shared = Arc::new(Mutex::new(fixture_tape));

    // 2. Spawn a mock RPC server that forces the race for every pair:
    // Request 1 of pair i arrives -> pops 0x1000+i -> waits for Request 2 of pair i
    // Request 2 of pair i arrives -> pops 0x2000+i -> responds first, records first, then unblocks Request 1
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let url = format!("http://127.0.0.1:{}", port);

    let server_running = Arc::new(AtomicBool::new(true));
    let server_running_c = server_running.clone();
    let req_counter = Arc::new(AtomicUsize::new(0));

    let pair_channels: Arc<Mutex<HashMap<usize, crossbeam_channel::Sender<()>>>> =
        Arc::new(Mutex::new(HashMap::new()));

    let pair_channels_c = pair_channels.clone();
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
            let pair_channels_inner = pair_channels_c.clone();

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

                let pair_idx = (req_num - 1) / 2;
                let is_odd = req_num % 2 == 1;

                if is_odd {
                    let (tx, rx) = crossbeam_channel::bounded::<()>(1);
                    pair_channels_inner.lock().unwrap().insert(pair_idx, tx);
                    let _ = rx.recv_timeout(Duration::from_secs(5));
                }

                let resp_bytes = serde_json::to_vec(&resp_body).unwrap();
                let http_response = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    resp_bytes.len()
                );
                let _ = stream.write_all(http_response.as_bytes());
                let _ = stream.write_all(&resp_bytes);
                let _ = stream.flush();

                if !is_odd {
                    // Even request: allow worker to write to SharedTapeRecorder first, then unblock odd request
                    std::thread::sleep(Duration::from_millis(10));
                    let waiter = pair_channels_inner.lock().unwrap().remove(&pair_idx);
                    if let Some(tx) = waiter {
                        let _ = tx.send(());
                    }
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

    let mut live_races_forced = 0usize;
    for i in 0..num_iterations {
        let id1 = (2 * i + 1) as u64;
        let id2 = (2 * i + 2) as u64;
        pool.job_sender().send(WorkerJob::MarketRefs { id: Some(id1) }).unwrap();
        std::thread::sleep(Duration::from_millis(2));
        pool.job_sender().send(WorkerJob::MarketRefs { id: Some(id2) }).unwrap();

        let r_first = pool.result_receiver().recv_timeout(Duration::from_secs(5)).unwrap();
        let r_second = pool.result_receiver().recv_timeout(Duration::from_secs(5)).unwrap();
        match (r_first, r_second) {
            (WorkerResult::MarketRefs { base_fee_wei: Ok(f1), .. },
             WorkerResult::MarketRefs { base_fee_wei: Ok(f2), .. }) => {
                let expected_first = (0x2000 + i) as u64;
                let expected_second = (0x1000 + i) as u64;
                if f1 == expected_first && f2 == expected_second {
                    live_races_forced += 1;
                }
            }
            _ => panic!("unexpected worker result at iteration {i}"),
        }
    }
    assert_eq!(
        live_races_forced, num_iterations,
        "Every iteration forced the second-issued request to complete first"
    );

    drop(pool);
    server_running.store(false, Ordering::Relaxed);
    let _ = server_handle.join();
    let rec_count = recorder.finish().unwrap();
    assert_eq!(rec_count, (num_iterations * 2) as u64);

    // 4. Replay from recorded tape WITH job IDs (the fix)
    let mut replay_tape = TapeRpc::from_file(&rec_tape_path).unwrap();
    let mut id_match_count = 0usize;
    for i in 0..num_iterations {
        let id1 = (2 * i + 1) as u64;
        let id2 = (2 * i + 2) as u64;

        replay_tape.set_call_id(Some(id1));
        let (ans1, _) = replay_tape.call_raw("eth_gasPrice", &[]).unwrap();
        replay_tape.set_call_id(Some(id2));
        let (ans2, _) = replay_tape.call_raw("eth_gasPrice", &[]).unwrap();

        let exp1 = format!("0x{:04x}", 0x1000 + i);
        let exp2 = format!("0x{:04x}", 0x2000 + i);
        if ans1.as_deref() == Some(&exp1) && ans2.as_deref() == Some(&exp2) {
            id_match_count += 1;
        }
    }

    // 5. Replay WITHOUT IDs to verify that FIFO inverts every single iteration
    let mut replay_tape_noid = TapeRpc::from_file(&rec_tape_path).unwrap();
    let mut fifo_inversion_count = 0usize;
    for i in 0..num_iterations {
        let (ans1, _) = replay_tape_noid.call_raw("eth_gasPrice", &[]).unwrap();
        let (ans2, _) = replay_tape_noid.call_raw("eth_gasPrice", &[]).unwrap();

        let inv1 = format!("0x{:04x}", 0x2000 + i);
        let inv2 = format!("0x{:04x}", 0x1000 + i);
        if ans1.as_deref() == Some(&inv1) && ans2.as_deref() == Some(&inv2) {
            fifo_inversion_count += 1;
        }
    }

    println!("[Race Repro Evidence] Live completion races forced: {}/{}", live_races_forced, num_iterations);
    println!("[Race Repro Evidence] ID-matched replays passed: {}/{}", id_match_count, num_iterations);
    println!("[Race Repro Evidence] FIFO (no-ID) replays inverted: {}/{}", fifo_inversion_count, num_iterations);

    assert_eq!(id_match_count, num_iterations, "All {}/{} iterations passed with ID matching", id_match_count, num_iterations);
    assert_eq!(fifo_inversion_count, num_iterations, "All {}/{} iterations inverted without ID matching", fifo_inversion_count, num_iterations);
}

#[test]
fn live_worker_job_id_reaches_tape_and_pipeline_apply() {
    use rh_replay::pipeline::{AppliedJob, WorkerJob};
    use std::io::{Read, Write};

    let dir = tempdir().unwrap();
    let tape_path = dir.path().join("worker_ids.jsonl.gz");
    let recorder = SharedTapeRecorder::from_path(&tape_path).unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let server = std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut request = Vec::new();
        let mut chunk = [0u8; 1024];
        loop {
            let n = stream.read(&mut chunk).unwrap();
            if n == 0 { break; }
            request.extend_from_slice(&chunk[..n]);
            let Some(pos) = request.windows(4).position(|w| w == b"\r\n\r\n") else { continue };
            let headers = String::from_utf8_lossy(&request[..pos]);
            let content_len = headers.lines().find_map(|line| line.to_ascii_lowercase()
                .strip_prefix("content-length:").and_then(|v| v.trim().parse::<usize>().ok()))
                .unwrap_or(0);
            if request.len() >= pos + 4 + content_len { break; }
        }
        let body = String::from_utf8_lossy(&request);
        let request_json: serde_json::Value = serde_json::from_str(body.split("\r\n\r\n").nth(1).unwrap()).unwrap();
        let response = serde_json::to_vec(&json!({"jsonrpc":"2.0", "id":request_json["id"], "result":"0x3b9aca00"})).unwrap();
        write!(stream, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", response.len()).unwrap();
        stream.write_all(&response).unwrap();
    });

    let pool = RpcWorkerPool::spawn_live(1, LiveRpcConfig {
        url,
        timeout: Duration::from_secs(2),
        allow_remote_rpc: false,
    }, Some(recorder.clone())).unwrap();
    let fixture_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../rh_replay/tests/fixtures");
    let watchlist = load_watchlist(&fixture_dir.join("test_watchlist.json")).unwrap();
    let cfg = Config { clock: ClockMode::Live, ..Default::default() };
    let mut pipeline = Pipeline::new(&cfg, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
    pipeline.set_worker_channels(pool.job_sender(), pool.result_receiver());
    let job_id = 0x5a17_u64;
    pool.job_sender().send(WorkerJob::MarketRefs { id: Some(job_id) }).unwrap();
    server.join().unwrap();

    let deadline = Instant::now() + Duration::from_secs(3);
    loop {
        pipeline.pump_bootstrap_results();
        if !pipeline.applied_since_last_log.is_empty() { break; }
        assert!(Instant::now() < deadline, "worker result was not pumped");
        std::thread::yield_now();
    }
    assert!(matches!(pipeline.take_applied_jobs().as_slice(), [AppliedJob::MarketRefs { id: Some(id), .. }] if *id == job_id));

    pool.shutdown();
    let count = recorder.finish().unwrap();
    assert_eq!(count, 1);
    let recorded = TapeRpc::from_file(&tape_path).unwrap();
    assert_eq!(recorded.records.len(), 1);
    assert_eq!(recorded.records[0].id, Some(job_id));
}
