use std::path::PathBuf;
use std::process::ExitCode;

use clap::Parser;
use rh_journal_bench::{
    print_summary_table, run_benchmark, BenchMode, BenchOptions, BenchmarkReport,
};

#[derive(Parser, Debug)]
#[command(
    name = "rh-journal-bench",
    about = "Pre-send intent journal durability benchmark (P0-T2)"
)]
struct Cli {
    /// Target base path (must not exist; created 0600, parent must exist)
    #[arg(long)]
    path: PathBuf,

    /// Number of records to append
    #[arg(long, default_value_t = 2000)]
    records: usize,

    /// Size of each record in bytes
    #[arg(long, default_value_t = 256)]
    record_bytes: usize,

    /// Preallocation size in megabytes
    #[arg(long, default_value_t = 64)]
    prealloc_mb: u64,

    /// Sleep interval between records in milliseconds (0 = back-to-back)
    #[arg(long, default_value_t = 20)]
    interval_ms: u64,

    /// Comma-separated durability modes {fdatasync, fsync, odsync, none}
    #[arg(
        long,
        value_delimiter = ',',
        default_values_t = vec![
            BenchMode::Fdatasync,
            BenchMode::Fsync,
            BenchMode::Odsync,
            BenchMode::None,
        ]
    )]
    modes: Vec<BenchMode>,

    /// Path to output JSON summary
    #[arg(long)]
    out: Option<PathBuf>,
}

fn main() -> ExitCode {
    let cli = Cli::parse();

    let opts = BenchOptions {
        base_path: cli.path,
        records: cli.records,
        record_bytes: cli.record_bytes,
        prealloc_mb: cli.prealloc_mb,
        interval_ms: cli.interval_ms,
        modes: cli.modes,
    };

    let report: BenchmarkReport = match run_benchmark(&opts) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("Error: {}", e);
            return ExitCode::FAILURE;
        }
    };

    print_summary_table(&report);

    if let Some(out_path) = cli.out {
        let json_str = match serde_json::to_string_pretty(&report) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("Error serializing report JSON: {}", e);
                return ExitCode::FAILURE;
            }
        };

        if let Err(e) = std::fs::write(&out_path, json_str) {
            eprintln!("Error writing output JSON to {}: {}", out_path.display(), e);
            return ExitCode::FAILURE;
        }
    }

    ExitCode::SUCCESS
}
