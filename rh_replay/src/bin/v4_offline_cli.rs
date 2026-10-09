//! Offline Uniswap V4 historical candidate diagnostic CLI (`rh-v4-offline-cli`).
//!
//! Loads static Uniswap V4 PoolKey registry metadata from an input file (e.g. `RANKING_FINAL_VERIFIED.json`),
//! applies fail-closed validations, wires the pools into `ThreeLegTokenGraph`,
//! and outputs structured diagnostic records without fabricating any dynamic state.

use clap::Parser;
use rh_replay::v4_wire::{
    load_v4_registry_from_ranking_json, run_historical_top3_discovery_replay,
    run_v4_offline_diagnostics, V4CliExecutionOutput,
};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::exit;

#[derive(Parser, Debug)]
#[command(
    name = "rh-v4-offline-cli",
    about = "Offline Uniswap V4 historical candidate diagnostic & discovery replay CLI"
)]
struct Cli {
    /// Path to input JSON (e.g. RANKING_FINAL_VERIFIED.json or metadata file)
    #[arg(short, long, visible_alias = "ranking")]
    input: PathBuf,

    /// Optional path to write output JSON report (fail-closed if file already exists)
    #[arg(short, long)]
    out: Option<PathBuf>,

    /// Run historical discovery replay on Top-3 pool sets (receipt-conditioned reachability)
    #[arg(long, default_value_t = false)]
    replay_top3: bool,

    /// Pretty-print JSON output
    #[arg(long, default_value_t = true)]
    pretty: bool,
}

fn main() {
    let cli = Cli::parse();

    let content = match fs::read_to_string(&cli.input) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("FAIL_CLOSED: Failed to read input file {:?}: {}", cli.input, e);
            exit(1);
        }
    };

    let (pool_metas, records) = match load_v4_registry_from_ranking_json(&content) {
        Ok(res) => res,
        Err(e) => {
            eprintln!("FAIL_CLOSED: V4 registry validation failed: {}", e);
            exit(1);
        }
    };

    let diag = run_v4_offline_diagnostics(&pool_metas, records);

    let replay_summary = if cli.replay_top3 {
        match run_historical_top3_discovery_replay(&content, &pool_metas) {
            Ok(summary) => Some(summary),
            Err(e) => {
                eprintln!("FAIL_CLOSED: Historical discovery replay failed: {}", e);
                exit(1);
            }
        }
    } else {
        None
    };

    let cli_output = V4CliExecutionOutput {
        v4_static_diagnostic: diag,
        historical_discovery_replay: replay_summary,
    };

    let json_output = if cli.pretty {
        match serde_json::to_string_pretty(&cli_output) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("FAIL_CLOSED: Serialization error: {}", e);
                exit(1);
            }
        }
    } else {
        match serde_json::to_string(&cli_output) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("FAIL_CLOSED: Serialization error: {}", e);
                exit(1);
            }
        }
    };

    if let Some(out_path) = &cli.out {
        if let Some(parent) = out_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let mut file = match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(out_path)
        {
            Ok(f) => f,
            Err(e) => {
                eprintln!(
                    "FAIL_CLOSED: Cannot write output file {:?} (create_new failed, file exists or permission denied): {}",
                    out_path, e
                );
                exit(1);
            }
        };
        if let Err(e) = file.write_all(json_output.as_bytes()) {
            eprintln!("FAIL_CLOSED: Failed to write output bytes to {:?}: {}", out_path, e);
            exit(1);
        }
    }

    println!("{}", json_output);
    exit(0);
}

