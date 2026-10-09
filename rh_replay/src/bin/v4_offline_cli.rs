//! Offline Uniswap V4 historical candidate diagnostic CLI (`rh-v4-offline-cli`).
//!
//! Loads static Uniswap V4 PoolKey registry metadata from an input file (e.g. `RANKING_FINAL_VERIFIED.json`),
//! applies fail-closed validations, wires the pools into `ThreeLegTokenGraph`,
//! and outputs structured diagnostic records without fabricating any dynamic state.

use clap::Parser;
use rh_replay::v4_wire::{load_v4_registry_from_ranking_json, run_v4_offline_diagnostics};
use std::fs;
use std::path::PathBuf;
use std::process::exit;

#[derive(Parser, Debug)]
#[command(
    name = "rh-v4-offline-cli",
    about = "Offline Uniswap V4 historical candidate diagnostic CLI"
)]
struct Cli {
    /// Path to input JSON (e.g. RANKING_FINAL_VERIFIED.json or metadata file)
    #[arg(short, long, visible_alias = "ranking")]
    input: PathBuf,

    /// Optional path to write output JSON report
    #[arg(short, long)]
    out: Option<PathBuf>,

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

    let json_output = if cli.pretty {
        match serde_json::to_string_pretty(&diag) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("FAIL_CLOSED: Serialization error: {}", e);
                exit(1);
            }
        }
    } else {
        match serde_json::to_string(&diag) {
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
        if let Err(e) = fs::write(out_path, &json_output) {
            eprintln!("FAIL_CLOSED: Failed to write output to {:?}: {}", out_path, e);
            exit(1);
        }
    }

    println!("{}", json_output);
    exit(0);
}
