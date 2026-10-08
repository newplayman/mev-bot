use clap::Parser;
use rh_lprobe::ab::{
    broadcast_endpoint_client, broadcast_same_tx_clients, paired_schedule,
    verify_no_active_engine_or_bridge, AbConfig, AbError, EndpointClient,
};
use rh_lprobe::config::FIXED_CHAIN_ID;
use rh_lprobe::feed::FeedReceiver;
use rh_lprobe::offset::calibrate_feed_offset;
use rh_lprobe::rpc::LocalRpcClient;
use rh_lprobe::tx::{build_and_sign_probe_tx, gas_limit_from_estimate};
use rh_signer::key::load_key_file_with_expected_address;
use std::fs::{self, OpenOptions};
use std::io::{BufWriter, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

#[derive(Parser)]
#[command(
    name = "rh-lprobe-ab",
    about = "Paired endpoint lprobe A/B; dry plan is the default"
)]
struct Args {
    #[arg(long)]
    config: std::path::PathBuf,
    #[arg(long)]
    live: bool,
    #[arg(long)]
    i_understand_this_sends_real_transactions: bool,
    #[arg(long)]
    output: Option<std::path::PathBuf>,
    /// Fan out the same signed bytes/hash/nonce to every endpoint concurrently.
    /// This measures acceptance paths, not endpoint-specific landing causality.
    #[arg(long)]
    fanout_identical: bool,
    /// Read-only TLS and endpoint health check; never signs or sends transactions.
    #[arg(long)]
    tls_smoke: bool,
}

fn main() {
    if let Err(e) = run() {
        eprintln!("[rh-lprobe-ab] ERROR: {e}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let args = Args::parse();
    let bytes = fs::read(&args.config)?;
    let mut config: AbConfig = serde_json::from_slice(&bytes)?;
    config.validate()?;
    if args.tls_smoke {
        if args.live
            || args.i_understand_this_sends_real_transactions
            || args.output.is_some()
            || args.fanout_identical
        {
            return Err("--tls-smoke is mutually exclusive with live-mode flags".into());
        }
        let required = ["BLOCKRAZOR", "EIRA", "SEQUENCER"];
        if config.endpoints.len() != required.len()
            || required
                .iter()
                .any(|name| !config.endpoints.iter().any(|e| e.name == *name))
        {
            println!("{{\"mode\":\"TLS_SMOKE\",\"ok\":false,\"key_read\":false,\"transactions_sent\":0,\"error_kind\":\"endpoint_set\"}}");
            std::process::exit(1);
        }
        let clients = config
            .endpoints
            .iter()
            .cloned()
            .map(EndpointClient::new)
            .collect::<Result<Vec<_>, _>>();
        let clients = match clients {
            Ok(clients) => clients,
            Err(_) => {
                println!("{{\"mode\":\"TLS_SMOKE\",\"ok\":false,\"key_read\":false,\"transactions_sent\":0,\"error_kind\":\"configuration\"}}");
                std::process::exit(1);
            }
        };
        let results = clients
            .iter()
            .map(|client| (client.endpoint_name().to_owned(), client.tls_smoke()))
            .collect::<Vec<_>>();
        let all_ok = results.iter().all(|(_, result)| result.ok);
        for (name, result) in results {
            let name = serde_json::to_string(&name)?;
            let status = result
                .http_status
                .map_or("null".to_string(), |n| n.to_string());
            let chain = result
                .chain_id
                .map_or("null".to_string(), |n| n.to_string());
            let error = result
                .error_kind
                .map_or("null".to_string(), |v| serde_json::to_string(&v).unwrap());
            println!("{{\"mode\":\"TLS_SMOKE\",\"endpoint\":{name},\"http_status\":{status},\"chain_id\":{chain},\"elapsed_ms\":{},\"ok\":{},\"error_kind\":{error},\"key_read\":false,\"transactions_sent\":0}}", result.elapsed_ms, result.ok);
        }
        if !all_ok {
            std::process::exit(1);
        }
        return Ok(());
    }
    if !args.live {
        let gas = config
            .gas_limit
            .checked_mul(config.max_transactions as u64)
            .ok_or(AbError::Budget)?;
        let fee = (config.gas_limit as u128)
            .checked_mul(config.max_fee_per_gas_wei)
            .and_then(|x| x.checked_add(config.max_l1_fee_per_tx_wei))
            .and_then(|x| x.checked_mul(config.max_transactions as u128))
            .ok_or(AbError::Budget)?;
        let schedule = paired_schedule(
            config.endpoints.len(),
            0,
            config.max_transactions,
            config.schedule_seed,
        )?;
        println!("{{\"mode\":\"DRY_PLAN\",\"transactions\":{},\"worst_case_gas\":{},\"worst_case_fee_wei\":{},\"additional_l1_reserve_cap_per_tx_wei\":{},\"endpoint_names\":[{}],\"schedule\":{},\"key_read\":false,\"network\":false}}",
            config.max_transactions, gas, fee, config.max_l1_fee_per_tx_wei,
            config.endpoints.iter().map(|e| serde_json::to_string(&e.name).unwrap()).collect::<Vec<_>>().join(","),
            serde_json::to_string(&schedule)?);
        return Ok(());
    }
    if !args.i_understand_this_sends_real_transactions {
        return Err(AbError::NotArmed.into());
    }
    if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
        return Err(AbError::NotArmed.into());
    }
    if config.process_guard_files.len() < 3 {
        return Err(
            "live mode requires engine, bridge, and account-owner process-guard paths".into(),
        );
    }
    verify_no_active_engine_or_bridge()?;
    config.check_stop()?;
    let output_path = args.output.ok_or("live mode requires --output path")?;
    if output_path.exists() {
        return Err("output path already exists; choose a fresh path".into());
    }

    let rpc = LocalRpcClient::new_with_bearer_file(
        &config.read_rpc,
        config.read_rpc_bearer_file.as_deref(),
    )?;
    let chain = rpc.get_chain_id()?;
    if chain != FIXED_CHAIN_ID {
        return Err(format!("read RPC chain id {chain} != {FIXED_CHAIN_ID}").into());
    }
    let mut address_bytes = [0u8; 20];
    let address_hex = config
        .expected_address
        .strip_prefix("0x")
        .unwrap_or(&config.expected_address);
    hex::decode_to_slice(address_hex, &mut address_bytes)?;
    let address = format!("0x{}", hex::encode(address_bytes));
    let mut nonce = rpc.verify_and_get_nonce(&address)?;
    let base_fee = rpc.get_base_fee()?;
    let effective_fee = (base_fee.saturating_mul(2))
        .min(config.max_fee_per_gas_wei)
        .min(rh_lprobe::COMPILED_MAX_FEE_PER_GAS_WEI);
    let estimated_gas = rpc.estimate_self_transfer_gas(&address)?;
    let gas_limit = gas_limit_from_estimate(estimated_gas)?;
    if gas_limit > config.gas_limit {
        return Err(format!(
            "estimated padded gas {gas_limit} exceeds configured cap {}",
            config.gas_limit
        )
        .into());
    }
    config.gas_limit = gas_limit;
    let worst_gas = gas_limit
        .checked_mul(config.max_transactions as u64)
        .ok_or(AbError::Budget)?;
    let worst_fee = (gas_limit as u128)
        .checked_mul(effective_fee)
        .and_then(|v| v.checked_add(config.max_l1_fee_per_tx_wei))
        .and_then(|v| v.checked_mul(config.max_transactions as u128))
        .ok_or(AbError::Budget)?;
    if worst_gas > config.max_total_gas || worst_fee > config.max_total_fee_wei {
        return Err(AbError::Budget.into());
    }
    if effective_fee < base_fee {
        return Err("configured fee cap is below current base fee".into());
    }
    config.validate()?;
    verify_no_active_engine_or_bridge()?;
    let authorization =
        config.authorize(args.live, args.i_understand_this_sends_real_transactions)?;
    // Resolve secret-bearing URLs and auth only after the explicit live authorization gates.
    // EndpointClient has no Debug/Serialize implementation, so resolved values stay in memory.
    let endpoint_clients = config
        .endpoints
        .iter()
        .cloned()
        .map(EndpointClient::new)
        .collect::<Result<Vec<_>, _>>()?;
    println!("[rh-lprobe-ab] PREFLIGHT chain={chain} nonce={nonce} gas_estimate={estimated_gas} gas_limit={gas_limit} max_fee_per_gas={effective_fee} additional_l1_reserve_cap_per_tx={} worst_gas={worst_gas} worst_fee_wei={worst_fee}", config.max_l1_fee_per_tx_wei);

    let key = load_key_file_with_expected_address(&config.key_file, &address)
        .map_err(|e| format!("key file rejected: {e}"))?;
    config.check_stop()?;
    let mut feed = FeedReceiver::connect(&config.feed_url)?;
    let stop = Arc::new(AtomicBool::new(false));
    let offset = calibrate_feed_offset(&mut feed, &rpc, &stop)?;
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&output_path)?;
    let mut output = BufWriter::new(file);
    let (feed_tx, feed_rx) = mpsc::channel();
    let feed_stop = stop.clone();
    let signal_stop = stop.clone();
    ctrlc::set_handler(move || signal_stop.store(true, Ordering::SeqCst))?;
    std::thread::spawn(move || loop {
        match feed.next_messages(&feed_stop) {
            Ok(messages) => {
                for message in messages {
                    if feed_tx.send(message).is_err() {
                        return;
                    }
                }
            }
            Err(_) => return,
        }
    });
    let schedule = paired_schedule(
        config.endpoints.len(),
        nonce,
        config.max_transactions,
        config.schedule_seed,
    )?;
    let mut last_probe_block = 0u64;
    let mut endpoint_first = vec![true; config.endpoints.len()];
    let mut observed_fee_total = 0u128;
    let timeout = Duration::from_secs(30);
    for item in &schedule {
        if stop.load(Ordering::Relaxed) {
            return Err("stopped by signal; no nonce reuse".into());
        }
        verify_no_active_engine_or_bridge()?;
        config.check_stop()?;
        if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
            return Err(AbError::NotArmed.into());
        }
        let (trigger_message, trigger_block) = loop {
            let message = feed_rx.recv_timeout(Duration::from_secs(10))?;
            let block = ((message.sequence_number as i64) + offset) as u64;
            if last_probe_block == 0 || block >= last_probe_block.saturating_add(1) {
                break (message, block);
            }
        };
        let current_nonce = rpc.verify_and_get_nonce(&address)?;
        if current_nonce != item.nonce {
            return Err(format!(
                "account nonce changed: expected {}, observed {}; refusing",
                item.nonce, current_nonce
            )
            .into());
        }
        let tx = build_and_sign_probe_tx(
            &key,
            &address_bytes,
            item.nonce,
            gas_limit,
            effective_fee,
            0,
        )?;
        rh_lprobe::ab::verify_probe_for_config(&tx, &config)?;
        verify_no_active_engine_or_bridge()?;
        config.check_stop()?;
        if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
            return Err(AbError::NotArmed.into());
        }
        let responses = if args.fanout_identical {
            broadcast_same_tx_clients(&tx, &endpoint_clients, &config, &authorization)?
        } else {
            verify_no_active_engine_or_bridge()?;
            vec![broadcast_endpoint_client(
                &tx,
                &endpoint_clients[item.endpoint_index],
                &config,
                &authorization,
            )?]
        };
        if !responses.iter().any(|r| r.accepted) {
            let record = serde_json::json!({"endpoint":config.endpoints[item.endpoint_index].name,"nonce":tx.nonce,"tx_hash":tx.tx_hash,"trigger_block":trigger_block,"trigger_feed_sequence":trigger_message.sequence_number,"trigger_feed_arrival_mono_ns":trigger_message.recv_mono_ns,"responses":responses,"censored":true,"censor_reason":"no_confirmed_acceptance_or_timeout"});
            serde_json::to_writer(&mut output, &record)?;
            output.write_all(b"\n")?;
            output.flush()?;
            return Err(format!("no endpoint confirmed exact hash for nonce {}; state is ambiguous and nonce will not be reused", item.nonce).into());
        }
        if !args.fanout_identical && !responses[0].accepted {
            return Err(format!("endpoint {} did not confirm exact tx hash; nonce {} is ambiguous and will not be reused", responses[0].endpoint, item.nonce).into());
        }

        let deadline = Instant::now() + timeout;
        let mut receipt: Option<rh_lprobe::rpc::ReceiptInfo> = None;
        let mut feed_detect: Option<(u64, u64)> = None;
        while receipt.is_none() || feed_detect.is_none() {
            config.check_stop()?;
            if stop.load(Ordering::Relaxed) {
                return Err("stopped by signal after broadcast; nonce will not be reused".into());
            }
            if std::env::var("RH_LPROBE_ARMED").as_deref() != Ok("1") {
                return Err(AbError::NotArmed.into());
            }
            if Instant::now() >= deadline {
                let record = serde_json::json!({"nonce":tx.nonce,"tx_hash":tx.tx_hash,"trigger_block":trigger_block,"responses":responses,"feed_detect_mono_ns":feed_detect.map(|v|v.0),"receipt_block":receipt.as_ref().map(|r|r.block_number),"censored":true,"censor_reason":"receipt_or_feed_timeout"});
                serde_json::to_writer(&mut output, &record)?;
                output.write_all(b"\n")?;
                output.flush()?;
                return Err(
                    "receipt/feed timeout: observation censored; nonce range will not be reused"
                        .into(),
                );
            }
            if receipt.is_none() {
                if let Some(found) = rpc.get_receipt(&tx.tx_hash)? {
                    if found.status != 1 {
                        return Err(format!(
                            "receipt status {} for nonce {}",
                            found.status, tx.nonce
                        )
                        .into());
                    }
                    receipt = Some(found);
                }
            }
            if let Ok(feed_message) = feed_rx.recv_timeout(Duration::from_millis(25)) {
                feed_detect = feed_detect.or_else(|| {
                    rh_lprobe::ab::detect_feed_hash(
                        std::slice::from_ref(&feed_message),
                        &tx.tx_hash,
                    )
                });
            }
        }
        let receipt = receipt.as_ref().expect("receipt loop complete");
        let block = rpc.get_block_summary(receipt.block_number)?;
        if !receipt
            .block_hash
            .as_deref()
            .zip(block.hash.as_deref())
            .is_some_and(|(r, b)| r.eq_ignore_ascii_case(b))
        {
            return Err(format!(
                "receipt/block canonical hash mismatch for nonce {}",
                tx.nonce
            )
            .into());
        }
        if !block
            .tx_hashes
            .get(receipt.transaction_index as usize)
            .is_some_and(|hash| hash.eq_ignore_ascii_case(&tx.tx_hash))
        {
            return Err(format!(
                "receipt block transaction list does not match tx hash/index for nonce {}",
                tx.nonce
            )
            .into());
        }
        if !block
            .tx_hashes
            .get(receipt.transaction_index as usize)
            .is_some_and(|hash| hash.eq_ignore_ascii_case(&tx.tx_hash))
        {
            return Err(format!(
                "receipt transaction index/hash mismatch for nonce {}",
                tx.nonce
            )
            .into());
        }
        if receipt.gas_used > gas_limit {
            return Err("actual gas exceeded configured per-transaction cap".into());
        }
        let (receipt_metered_fee, l1_component_metered) = receipt.fee_breakdown_wei()?;
        let total_fee = receipt_metered_fee;
        observed_fee_total = observed_fee_total
            .checked_add(total_fee)
            .ok_or(AbError::Budget)?;
        if observed_fee_total > config.max_total_fee_wei {
            return Err(AbError::Budget.into());
        }
        let (feed_detect_mono_ns, feed_sequence) = feed_detect.expect("feed loop complete");
        let detected_trigger_block = ((feed_sequence as i64) + offset) as u64;
        let record = serde_json::json!({
            "endpoint": if args.fanout_identical { "parallel_identical_hash".to_string() } else { config.endpoints[item.endpoint_index].name.clone() },
            "pair": item.pair,
            "order_in_pair": item.order_in_pair,
            "schedule_seed": config.schedule_seed,
            "nonce": tx.nonce,
            "tx_hash": tx.tx_hash,
            "responses": responses,
            "request_write_complete_mono_ns": null,
            "feed_detect_mono_ns": feed_detect_mono_ns,
            "feed_sequence": feed_sequence,
            "trigger_block": trigger_block,
            "trigger_feed_sequence": trigger_message.sequence_number,
            "trigger_feed_arrival_mono_ns": trigger_message.recv_mono_ns,
            "send_delay_from_trigger_ns": responses.iter().map(|r| r.send_start_mono_ns.saturating_sub(trigger_message.recv_mono_ns)).min(),
            "feed_detected_block": detected_trigger_block,
            "receipt_block": receipt.block_number,
            "receipt_block_hash": receipt.block_hash,
            "receipt_qb_delta": (receipt.block_number as i64) - (trigger_block as i64),
            "receipt_vs_feed_detected_block_delta": (receipt.block_number as i64) - (detected_trigger_block as i64),
            "transaction_index": receipt.transaction_index,
            "block_tx_count": block.tx_count,
            "gas_estimate": estimated_gas,
            "gas_limit": gas_limit,
            "gas_used": receipt.gas_used,
            "effective_gas_price": receipt.effective_gas_price,
            "receipt_metered_fee_wei": receipt_metered_fee,
            "total_fee_wei": total_fee,
            "cumulative_observed_total_fee_wei": observed_fee_total,
            "actual_fee_total_complete": true,
            "gas_used_for_l1": receipt.gas_used_for_l1,
            "l1_component_metered_wei": l1_component_metered,
            "l1_component_is_included_in_receipt_metered_fee": true,
            "additional_l1_reserve_cap_per_tx_wei": config.max_l1_fee_per_tx_wei,
            "keep_alive_client_pool_reused": true,
            "connection_cold_or_unknown": endpoint_first[item.endpoint_index],
            "endpoint_connection_states": config.endpoints.iter().enumerate().map(|(i,e)| serde_json::json!({"endpoint":e.name,"first_request_cold_or_unknown":endpoint_first[i]})).collect::<Vec<_>>(),
            "fanout_identical": args.fanout_identical,
            "censored": false
        });
        serde_json::to_writer(&mut output, &record)?;
        output.write_all(b"\n")?;
        endpoint_first[item.endpoint_index] = false;
        if args.fanout_identical {
            endpoint_first.fill(false);
        }
        output.flush()?;
        nonce = nonce.checked_add(1).ok_or(AbError::Budget)?;
        last_probe_block = receipt.block_number;
    }
    Ok(())
}
