use clap::{Parser, Subcommand};
use rh_lprobe::ab::{
    broadcast_compare_endpoint_client, broadcast_compare_probe_endpoint_client,
    validate_compare_endpoint, verify_no_active_engine_or_bridge, AbConfig, AbError, Endpoint,
    EndpointClient,
};
use rh_lprobe::compare::{
    load_baseline, prepare_compare_trial, randomized_schedule, validate_prepared_compare_trial,
    CompareConfig, DispatchCounter,
};
use rh_lprobe::config::FIXED_CHAIN_ID;
use rh_lprobe::feed::{FeedBlockMessage, FeedReceiver};
use rh_lprobe::offset::calibrate_feed_offset;
use rh_lprobe::rpc::LocalRpcClient;
use rh_lprobe::tx::gas_limit_from_estimate;
use rh_sender::sender::{Sender, SenderConfig};
use rh_sender::types::Mode;
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::key::RedactedKey;
use serde::Serialize;
use std::fs::{self, OpenOptions};
use std::io::{BufWriter, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

#[derive(Parser)]
#[command(
    name = "rh-lprobe-compare",
    about = "Three-arm same-sequencer landing comparison; dry plan by default"
)]
struct Cli {
    #[command(subcommand)]
    command: Option<Command>,
    #[arg(long)]
    config: Option<std::path::PathBuf>,
    #[arg(long)]
    live: bool,
    #[arg(long)]
    i_understand_this_sends_real_transactions: bool,
    #[arg(long)]
    tls_smoke: bool,
    #[arg(long)]
    rehearse_offline: bool,
    #[arg(long)]
    output: Option<std::path::PathBuf>,
    /// CLOCK_MONOTONIC deadline shared with the observer, in nanoseconds.
    #[arg(long)]
    deadline_mono_ns: Option<u64>,
}

#[derive(Subcommand)]
enum Command {
    /// Decode collector raw feed rows with the production Rust L2 decoder.
    Decode {
        #[arg(long)]
        raw_frames: std::path::PathBuf,
        #[arg(long)]
        output: std::path::PathBuf,
    },
}

fn main() {
    if let Err(error) = run() {
        eprintln!("[rh-lprobe-compare] ERROR: {error}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let cli = Cli::parse();
    if let Some(Command::Decode { raw_frames, output }) = cli.command {
        if cli.config.is_some()
            || cli.live
            || cli.tls_smoke
            || cli.rehearse_offline
            || cli.output.is_some()
            || cli.deadline_mono_ns.is_some()
        {
            return Err("decode accepts only --raw-frames and --output".into());
        }
        return decode_raw_frames(&raw_frames, &output);
    }
    if cli.rehearse_offline
        && (cli.live
            || cli.tls_smoke
            || cli.i_understand_this_sends_real_transactions
            || cli.deadline_mono_ns.is_some())
    {
        return Err(
            "--rehearse-offline cannot be combined with live, TLS, or deadline flags".into(),
        );
    }
    let config_path = cli.config.as_ref().ok_or("--config is required")?;
    if cli.tls_smoke
        && (cli.live || cli.i_understand_this_sends_real_transactions || cli.output.is_some())
    {
        return Err(
            "--tls-smoke is read-only and cannot combine with live flags or --output".into(),
        );
    }
    let bytes = fs::read(config_path)?;
    let config: CompareConfig = serde_json::from_slice(&bytes)?;
    config.ab.validate_compare()?;
    if config.ab.max_transactions != 30 {
        return Err("comparison requires max_transactions=30".into());
    }
    let baseline_path = resolve_from(config_path, &config.baseline_path);
    let baseline =
        load_baseline(&baseline_path).map_err(|kind| format!("baseline rejected: {kind}"))?;
    let sequencer = config
        .ab
        .endpoints
        .iter()
        .find(|e| e.name == "SEQUENCER")
        .ok_or("config must include exactly one SEQUENCER endpoint")?
        .clone();
    if config
        .ab
        .endpoints
        .iter()
        .filter(|e| e.name == "SEQUENCER")
        .count()
        != 1
    {
        return Err("config must include exactly one SEQUENCER endpoint".into());
    }
    if cli.rehearse_offline {
        let output = cli.output.ok_or("offline rehearsal requires --output")?;
        return run_offline_rehearsal(config.ab, sequencer, baseline, output);
    }
    if cli.tls_smoke {
        config.ab.check_stop()?;
        verify_no_active_engine_or_bridge()?;
        if config.ab.read_rpc_bearer_file.is_some() {
            return Err("TLS smoke requires local read RPC without a bearer file".into());
        }
        let client = EndpointClient::new(sequencer)?;
        let result = client.tls_smoke();
        let rpc_url = reqwest::Url::parse(&config.ab.read_rpc)?;
        if !matches!(rpc_url.host_str(), Some("127.0.0.1" | "localhost" | "::1"))
            || rpc_url.port_or_known_default() != Some(8547)
        {
            return Err("local read RPC must be loopback port 8547".into());
        }
        let node_chain_id =
            LocalRpcClient::new_with_bearer_file(&config.ab.read_rpc, None)?.get_chain_id()?;
        println!(
            "{}",
            serde_json::to_string(&serde_json::json!({
                "mode":"TLS_SMOKE", "endpoint":"SEQUENCER", "ok":result.ok,
                "http_status":result.http_status, "sequencer_chain_id":result.chain_id,
                "node_chain_id":node_chain_id,
                "send_probe_http_status":result.send_probe_http_status,
                "send_probe_error_code":result.send_probe_error_code,
                "send_probe_error_kind":result.send_probe_error_kind,
                "key_read":false, "transactions_sent":0, "baseline_bytes":baseline.len()
            }))?
        );
        if !result.ok || node_chain_id != FIXED_CHAIN_ID {
            return Err("read-only TLS or local node chain smoke failed".into());
        }
        return Ok(());
    }
    if !cli.live {
        let schedule = randomized_schedule(config.ab.schedule_seed);
        let worst_case_gas = config.ab.gas_limit.checked_mul(30).ok_or(AbError::Budget)?;
        let worst_case_fee = (config.ab.gas_limit as u128)
            .checked_mul(config.ab.max_fee_per_gas_wei)
            .and_then(|fee| fee.checked_add(config.ab.max_l1_fee_per_tx_wei))
            .and_then(|fee| fee.checked_mul(30))
            .ok_or(AbError::Budget)?;
        println!(
            "{}",
            serde_json::to_string(&serde_json::json!({
                "mode":"DRY_PLAN", "transactions":30, "arm_counts":{"L":10,"R":10,"Rp":10},
                "schedule":schedule, "baseline_bytes":baseline.len(),
                "baseline_sha256":rh_lprobe::compare::BASELINE_DATA_SHA256,
                "configured_gas_limit_per_tx":config.ab.gas_limit,
                "worst_case_gas":worst_case_gas,
                "worst_case_fee_wei":worst_case_fee,
                "max_total_gas_cap":config.ab.max_total_gas,
                "max_total_fee_wei_cap":config.ab.max_total_fee_wei,
                "endpoint":"SEQUENCER", "key_read":false,"network":false
            }))?
        );
        return Ok(());
    }
    if !cli.i_understand_this_sends_real_transactions {
        return Err(AbError::NotArmed.into());
    }
    let output_path = cli.output.ok_or("live mode requires --output")?;
    if output_path.exists() {
        return Err("output path already exists".into());
    }
    let intent_path = config
        .intent_manifest
        .as_ref()
        .map(|p| resolve_from(&output_path, p))
        .unwrap_or_else(|| output_path.with_extension("intent.jsonl"));
    if intent_path.exists() {
        return Err("intent manifest already exists".into());
    }
    run_live(
        config.ab,
        sequencer,
        baseline,
        output_path,
        intent_path,
        cli.deadline_mono_ns,
    )
}

fn resolve_from(base_file: &std::path::Path, path: &std::path::Path) -> std::path::PathBuf {
    if path.is_absolute() {
        path.to_owned()
    } else {
        base_file
            .parent()
            .unwrap_or(std::path::Path::new("."))
            .join(path)
    }
}

fn run_offline_rehearsal(
    mut config: AbConfig,
    endpoint: Endpoint,
    baseline: Vec<u8>,
    output_path: std::path::PathBuf,
) -> Result<(), Box<dyn std::error::Error>> {
    let intent_path = output_path.with_extension("intent.jsonl");
    if output_path == intent_path || output_path.exists() || intent_path.exists() {
        return Err("offline output or intent path already exists".into());
    }
    let output_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&output_path)?;
    let intent_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&intent_path)?;
    let mut output = BufWriter::new(output_file);
    let mut intents = BufWriter::new(intent_file);

    config.validate_compare()?;
    if config.max_transactions != 30 {
        return Err("offline rehearsal requires max_transactions=30".into());
    }
    config.check_stop()?;
    verify_rehearsal_processes()?;

    let key = RedactedKey::generate_ephemeral_for_lprobe()
        .map_err(|_| "OS-generated rehearsal key unavailable")?;
    let address = key.ethereum_address();
    config.expected_address = format!("0x{}", hex::encode(address));

    let schedule = randomized_schedule(config.schedule_seed);
    let dispatch_counter = DispatchCounter::default();
    let mut prepared_count = 0usize;
    let mut validated_count = 0usize;
    let mut intent_count = 0usize;
    let mut arm_counts = std::collections::BTreeMap::<&str, usize>::new();

    for scheduled in &schedule {
        config.check_stop()?;
        verify_rehearsal_processes()?;
        let selected_gas = match scheduled.arm {
            "L" | "R" => 27_087,
            "Rp" => 39_450,
            _ => return Err("unknown rehearsal arm".into()),
        };
        let nonce = (scheduled.trial - 1) as u64;
        let prepared = match prepare_compare_trial(
            scheduled,
            &key,
            &address,
            nonce,
            selected_gas,
            config.max_fee_per_gas_wei.min(20_000_000),
            &config,
            &endpoint,
            &baseline,
        ) {
            Ok(prepared) => prepared,
            Err(_) => {
                write_json_line(
                    &mut output,
                    &serde_json::json!({"kind":"rehearsal_failure","trial":scheduled.trial,"arm":scheduled.arm,"prepared":prepared_count,"validated":validated_count,"intents":intent_count,"dispatch_calls":dispatch_counter.calls()}),
                )?;
                output.flush()?;
                output.get_ref().sync_data()?;
                return Err(format!("offline trial {} preparation failed", scheduled.trial).into());
            }
        };
        prepared_count += 1;
        if validate_prepared_compare_trial(&prepared, &config, &endpoint, &baseline).is_err() {
            write_json_line(
                &mut output,
                &serde_json::json!({"kind":"rehearsal_failure","trial":scheduled.trial,"arm":scheduled.arm,"prepared":prepared_count,"validated":validated_count,"intents":intent_count,"dispatch_calls":dispatch_counter.calls()}),
            )?;
            output.flush()?;
            output.get_ref().sync_data()?;
            return Err(
                format!("offline trial {} second validation failed", scheduled.trial).into(),
            );
        }
        validated_count += 1;
        let arm_count = arm_counts.entry(prepared.arm).or_default();
        *arm_count += 1;
        let tx = &prepared.tx;
        let intent = serde_json::json!({
            "kind":"intent",
            "trial":prepared.trial,
            "arm":prepared.arm,
            "nonce":tx.nonce,
            "nonce_source":"synthetic_sequence",
            "selected_gas":prepared.selected_gas,
            "tx_gas_metadata":tx.gas_limit,
            "tx_hash":tx.tx_hash,
            "raw_bytes_len":tx.raw_bytes.len(),
            "payload_bytes":if prepared.arm == "Rp" { baseline.len() } else { 0 },
            "payload_sha256":if prepared.arm == "Rp" { rh_lprobe::compare::BASELINE_DATA_SHA256 } else { "" },
            "synthetic_fixture":true,
            "network_checks":"not_performed"
        });
        write_durable_intent(&mut intents, &intent)?;
        intent_count += 1;
        write_json_line(
            &mut output,
            &serde_json::json!({
                "kind":"validated_trial", "trial":prepared.trial, "arm":prepared.arm,
                "selected_gas":prepared.selected_gas, "tx_gas_metadata":tx.gas_limit,
                "tx_hash":tx.tx_hash, "raw_bytes_len":tx.raw_bytes.len(), "synthetic_fixture":true
            }),
        )?;
    }

    let dispatch_calls = dispatch_counter.calls();
    let complete = prepared_count == 30
        && validated_count == 30
        && intent_count == 30
        && arm_counts.get("L") == Some(&10)
        && arm_counts.get("R") == Some(&10)
        && arm_counts.get("Rp") == Some(&10)
        && dispatch_calls == 0;
    write_json_line(
        &mut output,
        &serde_json::json!({
            "kind":"rehearsal_summary", "mode":"REHEARSE_OFFLINE", "complete":complete,
            "prepared":prepared_count, "validated":validated_count, "intents":intent_count,
            "arm_counts":arm_counts, "send_calls":dispatch_calls,
            "dispatch_boundary":"compare live dispatch counter",
            "synthetic_fixture":true, "estimated_gas":{"R":22_572,"Rp":32_875},
            "selected_gas":{"L":27_087,"R":27_087,"Rp":39_450},
            "live_authorization":"not_performed", "nonce_balance_network_checks":"not_performed",
            "feed_tls_rpc_checks":"not_performed", "key_file_access":"not_performed",
            "baseline_bytes":baseline.len(), "baseline_sha256":rh_lprobe::compare::BASELINE_DATA_SHA256
        }),
    )?;
    output.flush()?;
    output.get_ref().sync_data()?;
    if !complete {
        return Err(
            "offline rehearsal did not validate all trials with zero dispatch calls".into(),
        );
    }
    Ok(())
}

fn write_json_line<W: Write>(writer: &mut W, value: &serde_json::Value) -> std::io::Result<()> {
    serde_json::to_writer(&mut *writer, value).map_err(std::io::Error::other)?;
    writer.write_all(b"\n")
}

fn write_durable_intent(
    writer: &mut BufWriter<fs::File>,
    intent: &serde_json::Value,
) -> std::io::Result<()> {
    write_json_line(writer, intent)?;
    writer.flush()?;
    writer.get_ref().sync_data()
}

fn verify_rehearsal_processes() -> Result<(), Box<dyn std::error::Error>> {
    #[cfg(target_os = "linux")]
    {
        verify_no_active_engine_or_bridge()?;
    }
    #[cfg(target_os = "macos")]
    {
        let result = std::process::Command::new("/bin/ps")
            .args(["-axo", "comm="])
            .env_clear()
            .output()?;
        if !result.status.success() {
            return Err("cannot inspect local process names for offline rehearsal".into());
        }
        let output = String::from_utf8(result.stdout)?;
        for line in output.lines() {
            let name = line.trim().rsplit('/').next().unwrap_or_default();
            if ["rh-engine", "rh-bridge", "arb-bridge", "hotpath_bridge.py"]
                .iter()
                .any(|blocked| name.eq_ignore_ascii_case(blocked))
            {
                return Err("active engine/bridge process detected".into());
            }
        }
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos")))]
    {
        return Err("offline rehearsal process scan is unsupported on this platform".into());
    }
    Ok(())
}

#[derive(Serialize)]
struct Row {
    kind: &'static str,
    trial: usize,
    arm: &'static str,
    nonce: Option<u64>,
    tx_hash: String,
    feed_seq: Option<u64>,
    feed_hash: String,
    feed_first_mono_ns: Option<u64>,
    trigger_feed_seq: Option<u64>,
    trigger_feed_mono_ns: Option<u64>,
    trigger_block: Option<u64>,
    request_start_mono_ns: Option<u64>,
    write_start_mono_ns: Option<u64>,
    write_complete_mono_ns: Option<u64>,
    reader_enqueue_mono_ns: Option<u64>,
    send_return_mono_ns: Option<u64>,
    reader_dequeue_mono_ns: Option<u64>,
    rpc_accept_mono_ns: Option<u64>,
    response_mono_ns: Option<u64>,
    connection_generation: Option<u64>,
    socket_slot: Option<usize>,
    acceptance: Option<bool>,
    error_class: Option<String>,
    receipt_block: Option<u64>,
    receipt_block_hash: Option<String>,
    receipt_index: Option<u64>,
    receipt_fee_wei: Option<u128>,
    feed_observed: bool,
    feed_observed_mono_ns: Option<u64>,
    feed_observed_seq: Option<u64>,
    observer_feed_drop_count: u64,
    observer_feed_drop_seen: bool,
}

fn run_live(
    config: AbConfig,
    sequencer: Endpoint,
    baseline: Vec<u8>,
    output_path: std::path::PathBuf,
    intent_path: std::path::PathBuf,
    supplied_deadline_mono_ns: Option<u64>,
) -> Result<(), Box<dyn std::error::Error>> {
    let started_ns = monotonic_ns().ok_or("CLOCK_MONOTONIC unavailable")?;
    let deadline_ns = supplied_deadline_mono_ns
        .unwrap_or_else(|| started_ns.saturating_add(150_000_000_000))
        .min(started_ns.saturating_add(150_000_000_000));
    let schedule = randomized_schedule(config.schedule_seed);
    if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
        return Err(AbError::NotArmed.into());
    }
    verify_no_active_engine_or_bridge()?;
    config.check_stop()?;
    validate_compare_endpoint(&config, &sequencer)?;
    let parsed = reqwest::Url::parse(&sequencer.url)?;
    let endpoint_client = EndpointClient::new(sequencer.clone())?;
    let tls_smoke = endpoint_client.tls_smoke();
    if !tls_smoke.ok
        || tls_smoke.http_status != Some(200)
        || tls_smoke.send_probe_http_status != Some(200)
    {
        return Err("SEQUENCER TLS smoke failed; key was not read".into());
    }
    let rpc_url = reqwest::Url::parse(&config.read_rpc)?;
    if !matches!(rpc_url.host_str(), Some("127.0.0.1" | "localhost" | "::1"))
        || rpc_url.port_or_known_default() != Some(8547)
    {
        return Err("local read RPC must be loopback port 8547".into());
    }
    let rpc = LocalRpcClient::new_with_bearer_file(
        &config.read_rpc,
        config.read_rpc_bearer_file.as_deref(),
    )?;
    let chain = rpc.get_chain_id()?;
    if chain != FIXED_CHAIN_ID {
        return Err(format!("chain id {chain} != {FIXED_CHAIN_ID}").into());
    }
    let address_hex = config
        .expected_address
        .strip_prefix("0x")
        .unwrap_or(&config.expected_address);
    let mut address = [0u8; 20];
    hex::decode_to_slice(address_hex, &mut address)?;
    let address_text = format!("0x{}", hex::encode(address));
    if !rpc.get_code(&address_text)?.eq_ignore_ascii_case("0x") {
        return Err("expected sender address has deployed code".into());
    }
    let nonce = rpc.verify_and_get_nonce(&address_text)?;
    let base_fee = rpc.get_base_fee()?;
    let effective_fee = base_fee
        .saturating_mul(2)
        .min(config.max_fee_per_gas_wei)
        .min(rh_lprobe::COMPILED_MAX_FEE_PER_GAS_WEI);
    if effective_fee < base_fee {
        return Err("fee cap below base fee".into());
    }
    let estimate_r = rpc.estimate_self_transfer_gas(&address_text)?;
    let estimate_rp = rpc.estimate_self_transfer_gas_with_data(&address_text, &baseline)?;
    let gas_r = gas_limit_from_estimate(estimate_r)?;
    let gas_rp = gas_limit_from_estimate(estimate_rp)?;
    if gas_r > config.gas_limit || gas_rp > config.gas_limit {
        return Err("per-arm padded gas exceeds configured gas cap".into());
    }
    let max_total_gas = (gas_r as u128 + gas_r as u128 + gas_rp as u128) * 10;
    let max_total_fee = ((gas_r as u128 + gas_r as u128 + gas_rp as u128) * effective_fee
        + config.max_l1_fee_per_tx_wei * 3)
        * 10;
    if max_total_gas > config.max_total_gas as u128
        || max_total_fee > config.max_total_fee_wei
        || max_total_fee > 3_000_000_000_000_000
    {
        return Err(AbError::Budget.into());
    }
    let initial_balance = rpc.get_balance(&address_text)?;
    if initial_balance < max_total_fee {
        return Err(format!(
            "account balance below the {} wei worst-case comparison budget",
            max_total_fee
        )
        .into());
    }
    config.check_stop()?;
    verify_no_active_engine_or_bridge()?;
    if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
        return Err(AbError::NotArmed.into());
    }
    if deadline_expired(deadline_ns) {
        return Err("experiment deadline expired during preflight; key was not read".into());
    }
    let authorization = config.authorize_compare(true, true)?;
    let key = load_key_file_with_expected_address(&config.key_file, &address_text)
        .map_err(|_| "key file rejected")?;
    config.check_stop()?;
    let host = parsed.host_str().ok_or("SEQUENCER URL has no host")?;
    let port = parsed
        .port_or_known_default()
        .ok_or("SEQUENCER URL has no port")?;
    let mut sender = Sender::new_lprobe_compare(SenderConfig {
        mode: Mode::Live,
        host: host.to_owned(),
        port,
        enable_keep_alive_pinger: true,
    })?;
    let mut feed = FeedReceiver::connect(&config.feed_url)?;
    let stop = Arc::new(AtomicBool::new(false));
    let offset = calibrate_feed_offset(&mut feed, &rpc, &stop)?;
    let output_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&output_path)?;
    let intent_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&intent_path)?;
    let mut output = BufWriter::new(output_file);
    let mut intents = BufWriter::new(intent_file);
    let (feed_tx, feed_rx) = mpsc::sync_channel::<FeedBlockMessage>(64);
    let latest_feed = Arc::new(std::sync::Mutex::new(None::<FeedBlockMessage>));
    let feed_drop_count = Arc::new(std::sync::atomic::AtomicU64::new(0));
    let thread_latest = latest_feed.clone();
    let thread_drops = feed_drop_count.clone();
    let feed_stop = stop.clone();
    ctrlc::set_handler({
        let stop = stop.clone();
        move || stop.store(true, Ordering::SeqCst)
    })?;
    std::thread::spawn(move || loop {
        match feed.next_messages(&feed_stop) {
            Ok(messages) => {
                for message in messages {
                    if let Ok(mut latest) = thread_latest.lock() {
                        *latest = Some(message.clone());
                    }
                    match feed_tx.try_send(message) {
                        Ok(()) => (),
                        Err(mpsc::TrySendError::Full(_)) => {
                            thread_drops.fetch_add(1, Ordering::Relaxed);
                        }
                        Err(mpsc::TrySendError::Disconnected(_)) => return,
                    }
                }
            }
            Err(_) => return,
        }
    });
    let mut next_nonce = nonce;
    let mut last_block = 0u64;
    let mut total_fee = 0u128;
    let dispatch_counter = DispatchCounter::default();
    for (schedule_index, scheduled) in schedule.iter().enumerate() {
        if deadline_expired(deadline_ns) {
            write_censored(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                "experiment_deadline",
            )?;
            return Err(
                "150-second experiment deadline reached; no further signing or sends".into(),
            );
        }
        if stop.load(Ordering::Relaxed) {
            return Err("stopped; nonce range will not be reused".into());
        }
        verify_no_active_engine_or_bridge()?;
        config.check_stop()?;
        if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
            return Err(AbError::NotArmed.into());
        }
        let (mut trigger, mut trigger_block) = loop {
            if deadline_expired(deadline_ns) {
                write_censored(
                    &mut output,
                    scheduled.trial,
                    scheduled.arm,
                    "experiment_deadline_waiting_feed",
                )?;
                return Err("experiment deadline reached while waiting for feed".into());
            }
            match feed_rx.recv_timeout(Duration::from_secs(1)) {
                Ok(message) => {
                    let block = ((message.sequence_number as i64) + offset) as u64;
                    if last_block == 0 || block > last_block {
                        break (message, block);
                    }
                }
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    return Err("feed observer disconnected".into());
                }
            }
        };
        if let Some(newest) = latest_feed
            .lock()
            .map_err(|_| "feed snapshot mutex poisoned")?
            .clone()
        {
            let block = ((newest.sequence_number as i64) + offset) as u64;
            if block >= trigger_block {
                trigger = newest;
                trigger_block = block;
            }
        }
        if rpc.verify_and_get_nonce(&address_text)? != next_nonce {
            return Err("account nonce changed; refusing".into());
        }
        let remaining_upper = remaining_worst_fee(
            &schedule,
            schedule_index,
            gas_r,
            gas_rp,
            effective_fee,
            config.max_l1_fee_per_tx_wei,
        )
        .ok_or(AbError::Budget)?;
        if total_fee
            .checked_add(remaining_upper)
            .ok_or(AbError::Budget)?
            > config.max_total_fee_wei
            || rpc.get_balance(&address_text)? < remaining_upper
        {
            write_censored(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                "balance_or_remaining_budget",
            )?;
            return Err(
                "current balance cannot cover actual fees plus remaining worst-case budget".into(),
            );
        }
        if deadline_expired(deadline_ns) {
            write_censored(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                "experiment_deadline_before_sign",
            )?;
            return Err("experiment deadline reached before signing".into());
        }
        let data = if scheduled.arm == "Rp" {
            baseline.as_slice()
        } else {
            &[]
        };
        let gas_limit = if scheduled.arm == "Rp" { gas_rp } else { gas_r };
        let prepared = prepare_compare_trial(
            scheduled,
            &key,
            &address,
            next_nonce,
            gas_limit,
            effective_fee,
            &config,
            &sequencer,
            &baseline,
        )
        .map_err(|_| "selected comparison transaction failed shared preparation")?;
        let tx = &prepared.tx;
        validate_prepared_compare_trial(&prepared, &config, &sequencer, &baseline)?;
        let intent = serde_json::json!({"kind":"intent","trial":scheduled.trial,"arm":scheduled.arm,"nonce":tx.nonce,"tx_hash":tx.tx_hash,"trigger_feed_seq":trigger.sequence_number,"trigger_feed_mono_ns":trigger.recv_mono_ns,"payload_bytes":data.len()});
        write_durable_intent(&mut intents, &intent)?;
        config.check_stop()?;
        verify_no_active_engine_or_bridge()?;
        if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
            return Err(AbError::NotArmed.into());
        }
        if let Some(newest) = latest_feed
            .lock()
            .map_err(|_| "feed snapshot mutex poisoned")?
            .clone()
        {
            let block = ((newest.sequence_number as i64) + offset) as u64;
            if block >= trigger_block {
                trigger = newest;
                trigger_block = block;
            }
        }
        if deadline_expired(deadline_ns) {
            write_censored(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                "experiment_deadline_before_send",
            )?;
            return Err(
                "experiment deadline reached before send; signed intent not broadcast".into(),
            );
        }
        let request_start;
        let mut write_start = None;
        let mut write_complete = None;
        let mut reader_enqueue = None;
        let send_return;
        let mut reader_dequeue = None;
        let mut rpc_accept = None;
        let mut response_time = None;
        let mut slot: Option<usize> = None;
        let mut generation: Option<u64> = None;
        let mut acceptance = false;
        let mut error_class;
        if scheduled.arm == "L" {
            validate_prepared_compare_trial(&prepared, &config, &sequencer, &baseline)?;
            let sent = match dispatch_counter
                .invoke(|| sender.send_compare_raw(&tx.raw_bytes, &tx.tx_hash))
            {
                Ok(sent) => sent,
                Err(_) => {
                    write_censored_with_tx(
                        &mut output,
                        scheduled.trial,
                        scheduled.arm,
                        tx.nonce,
                        &tx.tx_hash,
                        "send_failed",
                    )?;
                    return Err("L write failed; nonce will not be reused".into());
                }
            };
            request_start = Some(sent.request_start_mono_ns);
            write_start = Some(sent.write_start_mono_ns);
            write_complete = Some(sent.write_complete_mono_ns);
            reader_enqueue = Some(sent.reader_enqueue_mono_ns);
            send_return = Some(sent.send_return_mono_ns);
            slot = Some(sent.connection_idx);
            generation = None;
            write_stage_record(
                &mut output,
                "trial_attempt",
                scheduled,
                &tx.tx_hash,
                tx.nonce,
                &trigger,
                trigger_block,
                request_start,
                write_start,
                write_complete,
                reader_enqueue,
                send_return,
                None,
                None,
                None,
                None,
                None,
                slot,
                generation,
            )?;
            let response = sent.response.recv_timeout(Duration::from_secs(10));
            match response {
                Ok(result) => {
                    reader_dequeue = result.reader_dequeue_mono_ns;
                    response_time = result.recv_mono_ns;
                    acceptance = result.classification.as_deref() == Some("accepted_exact_hash")
                        && result.error_class.is_none()
                        && result.request_id == sent.request_id;
                    error_class = result.error_class;
                    rpc_accept = acceptance.then_some(response_time).flatten();
                    if !acceptance && error_class.is_none() {
                        error_class = Some("response_unknown".into());
                    }
                }
                Err(_) => error_class = Some("reader_timeout".into()),
            }
        } else {
            let response = match if scheduled.arm == "Rp" {
                dispatch_counter.invoke(|| {
                    broadcast_compare_endpoint_client(
                        tx,
                        &endpoint_client,
                        &config,
                        &authorization,
                        gas_limit,
                        &baseline,
                    )
                })
            } else {
                dispatch_counter.invoke(|| {
                    broadcast_compare_probe_endpoint_client(
                        tx,
                        &endpoint_client,
                        &config,
                        &authorization,
                        gas_limit,
                        &baseline,
                    )
                })
            } {
                Ok(response) => response,
                Err(_) => {
                    write_censored_with_tx(
                        &mut output,
                        scheduled.trial,
                        scheduled.arm,
                        tx.nonce,
                        &tx.tx_hash,
                        "send_unresolved",
                    )?;
                    return Err(
                        "R/Rp send did not return a classified response; nonce will not be reused"
                            .into(),
                    );
                }
            };
            request_start = Some(response.send_start_mono_ns);
            response_time = Some(response.response_mono_ns);
            send_return = Some(response.send_return_mono_ns);
            acceptance = response.accepted;
            error_class = response.error_kind;
            rpc_accept = acceptance.then_some(response.response_mono_ns);
        }
        write_stage_record(
            &mut output,
            "trial_ack",
            scheduled,
            &tx.tx_hash,
            tx.nonce,
            &trigger,
            trigger_block,
            request_start,
            write_start,
            write_complete,
            reader_enqueue,
            send_return,
            reader_dequeue,
            rpc_accept,
            response_time,
            Some(acceptance),
            error_class.as_deref(),
            slot,
            generation,
        )?;
        if !acceptance {
            write_censored_with_tx(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                tx.nonce,
                &tx.tx_hash,
                "acceptance_unresolved",
            )?;
            return Err(format!(
                "trial {} acceptance unresolved ({:?}); nonce will not be reused",
                scheduled.trial, error_class
            )
            .into());
        }
        let deadline = Instant::now() + Duration::from_secs(30);
        let mut receipt = None;
        let mut feed_hit = None;
        while receipt.is_none() || feed_hit.is_none() {
            config.check_stop()?;
            if stop.load(Ordering::Relaxed) {
                write_censored_with_tx(
                    &mut output,
                    scheduled.trial,
                    scheduled.arm,
                    tx.nonce,
                    &tx.tx_hash,
                    "stopped_after_broadcast",
                )?;
                return Err("stopped after broadcast; nonce will not be reused".into());
            }
            if Instant::now() >= deadline {
                write_censored_with_tx(
                    &mut output,
                    scheduled.trial,
                    scheduled.arm,
                    tx.nonce,
                    &tx.tx_hash,
                    "receipt_feed_timeout",
                )?;
                return Err(
                    "receipt/feed timeout; trial censored and nonce will not be reused".into(),
                );
            }
            if deadline_expired(deadline_ns) {
                write_censored_with_tx(
                    &mut output,
                    scheduled.trial,
                    scheduled.arm,
                    tx.nonce,
                    &tx.tx_hash,
                    "experiment_deadline_awaiting_receipt",
                )?;
                return Err("experiment deadline reached while awaiting evidence".into());
            }
            if receipt.is_none() {
                receipt = rpc.get_receipt(&tx.tx_hash)?;
            }
            if let Ok(message) = feed_rx.recv_timeout(Duration::from_millis(25)) {
                if feed_hit.is_none() {
                    if let Some((at, seq)) =
                        rh_lprobe::ab::detect_feed_hash(std::slice::from_ref(&message), &tx.tx_hash)
                    {
                        feed_hit = Some((at, seq));
                    }
                }
            }
        }
        let receipt = receipt.expect("receipt loop complete");
        if receipt.status != 1 {
            write_censored_with_tx(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                tx.nonce,
                &tx.tx_hash,
                "receipt_status_failed",
            )?;
            return Err("transaction receipt status is not successful".into());
        }
        let block = rpc.get_block_summary(receipt.block_number)?;
        if !receipt
            .block_hash
            .as_deref()
            .zip(block.hash.as_deref())
            .is_some_and(|(a, b)| a.eq_ignore_ascii_case(b))
        {
            write_censored_with_tx(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                tx.nonce,
                &tx.tx_hash,
                "receipt_block_hash_mismatch",
            )?;
            return Err("receipt and canonical block hash differ".into());
        }
        if !block
            .tx_hashes
            .get(receipt.transaction_index as usize)
            .is_some_and(|h| h.eq_ignore_ascii_case(&tx.tx_hash))
        {
            write_censored_with_tx(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                tx.nonce,
                &tx.tx_hash,
                "receipt_index_hash_mismatch",
            )?;
            return Err("receipt index does not identify the transaction hash".into());
        }
        let fee = receipt.fee_breakdown_wei()?.0;
        total_fee = total_fee.checked_add(fee).ok_or(AbError::Budget)?;
        if total_fee > config.max_total_fee_wei || total_fee > 3_000_000_000_000_000 {
            write_censored_with_tx(
                &mut output,
                scheduled.trial,
                scheduled.arm,
                tx.nonce,
                &tx.tx_hash,
                "actual_fee_cap",
            )?;
            return Err(AbError::Budget.into());
        }
        let (feed_first_mono_ns, feed_observed_seq) = feed_hit.expect("feed loop complete");
        let row = Row {
            kind: "trial_final",
            trial: scheduled.trial,
            arm: scheduled.arm,
            nonce: Some(tx.nonce),
            tx_hash: tx.tx_hash.clone(),
            feed_seq: Some(feed_observed_seq),
            feed_hash: tx.tx_hash.clone(),
            feed_first_mono_ns: Some(feed_first_mono_ns),
            trigger_feed_seq: Some(trigger.sequence_number),
            trigger_feed_mono_ns: Some(trigger.recv_mono_ns),
            trigger_block: Some(trigger_block),
            request_start_mono_ns: request_start,
            write_start_mono_ns: write_start,
            write_complete_mono_ns: write_complete,
            reader_enqueue_mono_ns: reader_enqueue,
            send_return_mono_ns: send_return,
            reader_dequeue_mono_ns: reader_dequeue,
            rpc_accept_mono_ns: rpc_accept,
            response_mono_ns: response_time,
            connection_generation: generation,
            socket_slot: slot,
            acceptance: Some(acceptance),
            error_class,
            receipt_block: Some(receipt.block_number),
            receipt_block_hash: receipt.block_hash.clone(),
            receipt_index: Some(receipt.transaction_index),
            receipt_fee_wei: Some(fee),
            feed_observed: true,
            feed_observed_mono_ns: Some(feed_first_mono_ns),
            feed_observed_seq: Some(feed_observed_seq),
            observer_feed_drop_count: feed_drop_count.load(Ordering::Relaxed),
            observer_feed_drop_seen: feed_drop_count.load(Ordering::Relaxed) > 0,
        };
        serde_json::to_writer(&mut output, &row)?;
        output.write_all(b"\n")?;
        output.flush()?;
        next_nonce = next_nonce.checked_add(1).ok_or(AbError::Budget)?;
        last_block = receipt.block_number;
    }
    Ok(())
}

fn remaining_worst_fee(
    schedule: &[rh_lprobe::compare::ScheduledTrial],
    from: usize,
    gas_r: u64,
    gas_rp: u64,
    fee_per_gas: u128,
    reserve_per_tx: u128,
) -> Option<u128> {
    schedule
        .get(from..)?
        .iter()
        .try_fold(0u128, |total, trial| {
            let gas = if trial.arm == "Rp" { gas_rp } else { gas_r };
            total.checked_add(
                (gas as u128)
                    .checked_mul(fee_per_gas)?
                    .checked_add(reserve_per_tx)?,
            )
        })
}

#[allow(clippy::too_many_arguments)]
fn write_stage_record(
    output: &mut BufWriter<fs::File>,
    kind: &'static str,
    scheduled: &rh_lprobe::compare::ScheduledTrial,
    tx_hash: &str,
    nonce: u64,
    trigger: &FeedBlockMessage,
    trigger_block: u64,
    request_start_mono_ns: Option<u64>,
    write_start_mono_ns: Option<u64>,
    write_complete_mono_ns: Option<u64>,
    reader_enqueue_mono_ns: Option<u64>,
    send_return_mono_ns: Option<u64>,
    reader_dequeue_mono_ns: Option<u64>,
    rpc_accept_mono_ns: Option<u64>,
    response_mono_ns: Option<u64>,
    acceptance: Option<bool>,
    error_class: Option<&str>,
    socket_slot: Option<usize>,
    connection_generation: Option<u64>,
) -> Result<(), Box<dyn std::error::Error>> {
    let row = Row {
        kind,
        trial: scheduled.trial,
        arm: scheduled.arm,
        nonce: Some(nonce),
        tx_hash: tx_hash.to_owned(),
        feed_seq: None,
        feed_hash: tx_hash.to_owned(),
        feed_first_mono_ns: None,
        trigger_feed_seq: Some(trigger.sequence_number),
        trigger_feed_mono_ns: Some(trigger.recv_mono_ns),
        trigger_block: Some(trigger_block),
        request_start_mono_ns,
        write_start_mono_ns,
        write_complete_mono_ns,
        reader_enqueue_mono_ns,
        send_return_mono_ns,
        reader_dequeue_mono_ns,
        rpc_accept_mono_ns,
        response_mono_ns,
        connection_generation,
        socket_slot,
        acceptance,
        error_class: error_class.map(str::to_owned),
        receipt_block: None,
        receipt_block_hash: None,
        receipt_index: None,
        receipt_fee_wei: None,
        feed_observed: false,
        feed_observed_mono_ns: None,
        feed_observed_seq: None,
        observer_feed_drop_count: 0,
        observer_feed_drop_seen: false,
    };
    serde_json::to_writer(&mut *output, &row)?;
    output.write_all(b"\n")?;
    output.flush()?;
    Ok(())
}

fn monotonic_ns() -> Option<u64> {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: clock_gettime initializes the supplied timespec.
    if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) } != 0 {
        return None;
    }
    Some(
        (ts.tv_sec as u64)
            .saturating_mul(1_000_000_000)
            .saturating_add(ts.tv_nsec as u64),
    )
}

fn deadline_expired(deadline_ns: u64) -> bool {
    monotonic_ns().is_none_or(|now| now >= deadline_ns)
}

fn write_censored(
    output: &mut BufWriter<fs::File>,
    trial: usize,
    arm: &str,
    reason: &str,
) -> Result<(), Box<dyn std::error::Error>> {
    serde_json::to_writer(
        &mut *output,
        &serde_json::json!({"kind":"censored","trial":trial,"arm":arm,"reason":reason}),
    )?;
    output.write_all(b"\n")?;
    output.flush()?;
    Ok(())
}

fn write_censored_with_tx(
    output: &mut BufWriter<fs::File>,
    trial: usize,
    arm: &str,
    nonce: u64,
    tx_hash: &str,
    reason: &str,
) -> Result<(), Box<dyn std::error::Error>> {
    serde_json::to_writer(
        &mut *output,
        &serde_json::json!({
            "kind":"censored", "trial":trial, "arm":arm, "nonce":nonce,
            "tx_hash":tx_hash, "acceptance":"UNKNOWN", "reason":reason
        }),
    )?;
    output.write_all(b"\n")?;
    output.flush()?;
    Ok(())
}

fn decode_raw_frames(
    input: &std::path::Path,
    output: &std::path::Path,
) -> Result<(), Box<dyn std::error::Error>> {
    let source = fs::File::open(input)?;
    let mut writer = BufWriter::new(
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(output)?,
    );
    use std::io::BufRead;
    for line in std::io::BufReader::new(source).lines() {
        let line = line?;
        let row: serde_json::Value = serde_json::from_str(&line)?;
        if row.get("kind").and_then(|v| v.as_str()) != Some("feed") {
            continue;
        }
        let encoded = row
            .get("raw_payload_b64")
            .and_then(|v| v.as_str())
            .ok_or("feed row lacks raw_payload_b64")?;
        use base64::Engine;
        let raw = base64::engine::general_purpose::STANDARD.decode(encoded)?;
        let payload = std::str::from_utf8(&raw)?;
        let mono_ns = row
            .get("mono_ns")
            .and_then(|v| v.as_u64())
            .ok_or("feed row lacks mono_ns")?;
        let seq = row
            .get("seq")
            .and_then(|v| v.as_u64())
            .ok_or("feed row lacks seq")?;
        let feed_seq = row.get("feed_seq").and_then(|v| v.as_u64());
        let parsed = rh_lprobe::feed::parse_frame(payload, mono_ns, String::new())?;
        for message in parsed {
            serde_json::to_writer(
                &mut writer,
                &serde_json::json!({"kind":"feed","mono_ns":message.recv_mono_ns,"seq":message.sequence_number,"feed_seq":feed_seq,"collector_seq":seq,"tx_hashes":message.tx_hashes}),
            )?;
            writer.write_all(b"\n")?;
        }
    }
    writer.flush()?;
    Ok(())
}
