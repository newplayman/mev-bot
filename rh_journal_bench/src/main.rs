use std::fs::OpenOptions;
use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;

use clap::Parser;
use rh_journal_bench::{
    print_summary_table, run_benchmark, BenchError, BenchMode, BenchOptions, BenchmarkReport,
};

#[derive(Parser, Debug)]
#[command(
    name = "rh-journal-bench",
    about = "Pre-send intent journal durability benchmark (P0-T2 / v0.4-T3)"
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

    /// Slot size in bytes for prezero/odirect modes (512 or 4096)
    #[arg(long, default_value_t = 4096)]
    slot_bytes: usize,

    /// Preallocation size in megabytes
    #[arg(long, default_value_t = 64)]
    prealloc_mb: u64,

    /// Sleep interval between records in milliseconds (0 = back-to-back)
    #[arg(long, default_value_t = 20)]
    interval_ms: u64,

    /// Background writer rate in MB/s (0 = disabled)
    #[arg(long, default_value_t = 0)]
    bg_writer_mbps: u64,

    /// Background writer file cap in megabytes (default 2048, max 4096)
    #[arg(long, default_value_t = 2048)]
    bg_file_mb: u64,

    /// Minimum required free disk space floor in gigabytes (default 10)
    #[arg(long, default_value_t = 10)]
    min_free_gb: u64,

    /// Keep mode files after run instead of deleting them
    #[arg(long)]
    keep_files: bool,

    /// Comma-separated durability modes {fdatasync, fsync, odsync, none, prezero_fdatasync, prezero_odsync, odirect_dsync}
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

    /// Path to append JSONL summary (one JSON line per mode)
    #[arg(long)]
    append_jsonl: Option<PathBuf>,

    /// Output single-line JSON per mode to stdout
    #[arg(long)]
    json: bool,
}

fn main() -> ExitCode {
    let cli = Cli::parse();

    let opts = BenchOptions {
        base_path: cli.path,
        records: cli.records,
        record_bytes: cli.record_bytes,
        slot_bytes: cli.slot_bytes,
        prealloc_mb: cli.prealloc_mb,
        interval_ms: cli.interval_ms,
        bg_writer_mbps: cli.bg_writer_mbps,
        bg_file_mb: cli.bg_file_mb,
        min_free_gb: cli.min_free_gb,
        keep_files: cli.keep_files,
        modes: cli.modes,
    };

    let report: BenchmarkReport = match run_benchmark(&opts) {
        Ok(r) => r,
        Err(e) => {
            if let Some(BenchError::FloorViolated(res)) = e.downcast_ref::<BenchError>() {
                if let Ok(s) = serde_json::to_string(res) {
                    println!("{}", s);
                    if let Some(ref append_path) = cli.append_jsonl {
                        if let Ok(mut file) = OpenOptions::new()
                            .create(true)
                            .append(true)
                            .open(append_path)
                        {
                            let _ = writeln!(file, "{}", s);
                        }
                    }
                }
                eprintln!("Error: {}", e);
                return ExitCode::FAILURE;
            }
            eprintln!("Error: {}", e);
            return ExitCode::FAILURE;
        }
    };

    if !cli.json {
        print_summary_table(&report);
    }

    if cli.json {
        for res in report.modes.values() {
            match serde_json::to_string(res) {
                Ok(s) => println!("{}", s),
                Err(e) => {
                    eprintln!("Error serializing mode JSON: {}", e);
                    return ExitCode::FAILURE;
                }
            }
        }
    }

    if let Some(append_path) = cli.append_jsonl {
        let mut file = match OpenOptions::new()
            .create(true)
            .append(true)
            .open(&append_path)
        {
            Ok(f) => f,
            Err(e) => {
                eprintln!(
                    "Error opening append JSONL file {}: {}",
                    append_path.display(),
                    e
                );
                return ExitCode::FAILURE;
            }
        };

        for res in report.modes.values() {
            let json_line = match serde_json::to_string(res) {
                Ok(s) => s,
                Err(e) => {
                    eprintln!("Error serializing mode JSON line: {}", e);
                    return ExitCode::FAILURE;
                }
            };
            if let Err(e) = writeln!(file, "{}", json_line) {
                eprintln!(
                    "Error writing to append JSONL file {}: {}",
                    append_path.display(),
                    e
                );
                return ExitCode::FAILURE;
            }
        }
    }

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
