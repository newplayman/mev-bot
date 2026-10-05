use clap::Parser;
use std::path::PathBuf;

#[derive(Parser, Debug, Clone)]
#[command(
    name = "rh-replay",
    about = "Replay real EVM logs through rh_core and verify against Python oracle dump"
)]
pub struct Config {
    #[arg(long, help = "Path to input corpus (.jsonl or .jsonl.gz)")]
    pub corpus: PathBuf,

    #[arg(long, help = "Path to Python oracle dump (.jsonl or .jsonl.gz)")]
    pub oracle: PathBuf,

    #[arg(long, help = "Path to exported watchlist JSON")]
    pub watchlist: PathBuf,

    #[arg(long, help = "Output directory for comparison reports")]
    pub out: PathBuf,

    #[arg(long, default_value_t = 1000.0, help = "Minimum pool USD volume for judge_pair")]
    pub min_pool_usd_volume: f64,

    #[arg(long, default_value_t = 200, help = "Maximum detailed mismatches to record")]
    pub max_mismatches: usize,
}
