use clap::{Args, Parser, Subcommand};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Parser, Debug)]
#[command(
    name = "rh-hotpath",
    version,
    about = "Robinhood Hotpath measurement skeleton (P0-T1, shadow only)"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Subcommand, Debug)]
pub enum Commands {
    /// Ingest logs from node WebSocket and sequencer feed WebSocket
    Ingest(IngestArgs),
}

#[derive(Args, Debug, Clone)]
pub struct IngestArgs {
    /// Nitro node WebSocket JSON-RPC endpoint
    #[arg(long, default_value = "ws://127.0.0.1:8548")]
    pub node_ws: String,

    /// Arbitrum sequencer feed WebSocket URL
    #[arg(long, default_value = "wss://feed.mainnet.chain.robinhood.com")]
    pub feed_url: String,

    /// Path to JSON array of 0x-prefixed 20-byte hex addresses (max 1000)
    #[arg(long)]
    pub addresses_file: Option<PathBuf>,

    /// Duration in minutes to run ingest
    #[arg(long, default_value_t = 60.0)]
    pub minutes: f64,

    /// Output directory for events.jsonl and summary.json
    #[arg(long)]
    pub out: PathBuf,

    /// Optional CPU core to pin node ingest thread
    #[arg(long)]
    pub node_core: Option<usize>,

    /// Optional CPU core to pin feed ingest thread
    #[arg(long)]
    pub feed_core: Option<usize>,

    /// Optional CPU core to pin writer thread
    #[arg(long)]
    pub writer_core: Option<usize>,

    /// Interval in seconds between periodic status lines to stdout
    #[arg(long, default_value_t = 10)]
    pub stats_every_s: u64,

    /// Timeout in seconds to receive first feed message before failing fast (0 to disable)
    #[arg(long, default_value_t = 20)]
    pub feed_first_msg_timeout_s: u64,

    /// Timeout in seconds to receive node subscription ack before failing fast (0 to disable)
    #[arg(long, default_value_t = 10)]
    pub node_ack_timeout_s: u64,

    /// Hidden flag for testing fail-fast panic behavior in worker threads
    #[doc(hidden)]
    #[arg(long, hide = true)]
    pub test_panic_worker: bool,

    /// Opt-in to capture full log bodies (topics, data, blockHash)
    #[arg(long, default_value_t = false)]
    pub full_logs: bool,
}


pub fn load_and_validate_addresses(path: &Path) -> anyhow::Result<Vec<String>> {
    let content = fs::read_to_string(path)
        .map_err(|e| anyhow::anyhow!("failed to read addresses file {}: {}", path.display(), e))?;
    let raw: Vec<String> = serde_json::from_str(&content).map_err(|e| {
        anyhow::anyhow!(
            "addresses file {} must be a JSON array of strings: {}",
            path.display(),
            e
        )
    })?;

    if raw.len() > 1000 {
        anyhow::bail!(
            "addresses file {} contains {} addresses, maximum allowed is 1000",
            path.display(),
            raw.len()
        );
    }

    let mut validated = Vec::with_capacity(raw.len());
    for (idx, addr) in raw.iter().enumerate() {
        let trimmed = addr.trim();
        if !trimmed.starts_with("0x") && !trimmed.starts_with("0X") {
            anyhow::bail!(
                "address #{} ({}) is malformed: missing 0x prefix",
                idx,
                addr
            );
        }
        if trimmed.len() != 42 {
            anyhow::bail!(
                "address #{} ({}) is malformed: expected 42 characters (0x + 20 bytes hex), got {}",
                idx,
                addr,
                trimmed.len()
            );
        }
        let hex_part = &trimmed[2..];
        if !hex_part.chars().all(|c| c.is_ascii_hexdigit()) {
            anyhow::bail!(
                "address #{} ({}) is malformed: contains non-hex characters",
                idx,
                addr
            );
        }
        validated.push(trimmed.to_ascii_lowercase());
    }

    Ok(validated)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::NamedTempFile;
    use std::io::Write;

    #[test]
    fn test_load_and_validate_addresses_ok() {
        let mut file = NamedTempFile::new().unwrap();
        writeln!(
            file,
            r#"["0x8366a39cc670b4001a1121b8f6a443a643e40951", "0x0000000000000000000000000000000000000001"]"#
        )
        .unwrap();
        let addrs = load_and_validate_addresses(file.path()).unwrap();
        assert_eq!(addrs.len(), 2);
        assert_eq!(addrs[0], "0x8366a39cc670b4001a1121b8f6a443a643e40951");
    }

    #[test]
    fn test_load_and_validate_addresses_reject_too_many() {
        let mut file = NamedTempFile::new().unwrap();
        let addrs = vec!["\"0x8366a39cc670b4001a1121b8f6a443a643e40951\""; 1001];
        writeln!(file, "[{}]", addrs.join(",")).unwrap();
        let err = load_and_validate_addresses(file.path()).unwrap_err();
        assert!(err.to_string().contains("maximum allowed is 1000"));
    }

    #[test]
    fn test_load_and_validate_addresses_reject_malformed() {
        let mut file = NamedTempFile::new().unwrap();
        writeln!(file, r#"["0x123"]"#).unwrap();
        let err = load_and_validate_addresses(file.path()).unwrap_err();
        assert!(err.to_string().contains("expected 42 characters"));

        let mut file2 = NamedTempFile::new().unwrap();
        writeln!(file2, r#"["0x8366a39cc670b4001a1121b8f6a443a643e4095g"]"#).unwrap();
        let err2 = load_and_validate_addresses(file2.path()).unwrap_err();
        assert!(err2.to_string().contains("non-hex characters"));
    }
}
