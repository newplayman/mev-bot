use chrono::Utc;
use flate2::write::GzEncoder;
use flate2::Compression;
use rh_hotpath::event::{encode_hex_bytes, encode_hex_prefixed, NodeFullLog};
use serde::Serialize;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;

#[derive(Serialize)]
pub struct CorpusMeta {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rpc_host: Option<String>,
    pub created_utc: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub from_block: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bootstrap_pinned_block: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub eth_price_usd: Option<f64>,
    /// Engine monotonic clock (ns) at which startup eager windows were installed; replay stamps
    /// the startup fee confirmations with it (live-shadow determinism).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub startup_mono_ns: Option<u64>,
}

#[derive(Serialize)]
pub struct CorpusMetaLine {
    pub _corpus_meta: CorpusMeta,
}

#[derive(Serialize)]
pub struct CorpusLogEntry {
    pub address: String,
    pub topics: Vec<String>,
    pub data: String,
    #[serde(rename = "blockNumber")]
    pub block_number: String,
    #[serde(rename = "logIndex")]
    pub log_index: String,
    #[serde(rename = "transactionIndex")]
    pub transaction_index: String,
    #[serde(rename = "transactionHash")]
    pub transaction_hash: String,
    pub removed: bool,
    #[serde(rename = "blockHash", skip_serializing_if = "Option::is_none")]
    pub block_hash: Option<String>,
    #[serde(rename = "_recv_ns")]
    pub recv_ns: u64,
    #[serde(rename = "_parsed_ns")]
    pub parsed_ns: u64,
    #[serde(rename = "_recv_wall", skip_serializing_if = "Option::is_none")]
    pub recv_wall: Option<f64>,
    /// Exact IEEE-754 bit pattern of _recv_wall as u64; replay prefers this over _recv_wall
    /// to guarantee sub-ULP round-trip fidelity. Written by rh-engine shadow >= this commit;
    /// old corpora lack this field and fall back to reading _recv_wall as f64.
    #[serde(rename = "_recv_wall_bits", skip_serializing_if = "Option::is_none")]
    pub recv_wall_bits: Option<u64>,
}

pub struct CorpusWriter<W: Write> {
    writer: W,
    pub written_count: u64,
}

impl CorpusWriter<GzEncoder<BufWriter<File>>> {
    pub fn from_path_with_pinned_block(
        path: impl AsRef<Path>,
        rpc_host: Option<&str>,
        pinned_block: Option<u64>,
    ) -> std::io::Result<Self> {
        Self::from_path_with_startup(path, rpc_host, pinned_block, None)
    }

    pub fn from_path_with_startup(
        path: impl AsRef<Path>,
        rpc_host: Option<&str>,
        pinned_block: Option<u64>,
        startup_mono_ns: Option<u64>,
    ) -> std::io::Result<Self> {
        let file = File::create(path)?;
        let buf = BufWriter::with_capacity(128 * 1024, file);
        let encoder = GzEncoder::new(buf, Compression::default());
        let mut writer = Self {
            writer: encoder,
            written_count: 0,
        };

        let meta = CorpusMetaLine {
            _corpus_meta: CorpusMeta {
                rpc_host: rpc_host.map(|s| s.to_string()),
                created_utc: Utc::now().to_rfc3339(),
                from_block: pinned_block,
                bootstrap_pinned_block: pinned_block,
                eth_price_usd: None,
                startup_mono_ns,
            },
        };
        let meta_json = serde_json::to_string(&meta)?;
        writer.writer.write_all(meta_json.as_bytes())?;
        writer.writer.write_all(b"\n")?;
        Ok(writer)
    }

    pub fn from_path(path: impl AsRef<Path>, rpc_host: Option<&str>) -> std::io::Result<Self> {
        Self::from_path_with_pinned_block(path, rpc_host, None)
    }
}

impl<W: Write> CorpusWriter<W> {
    pub fn new_with_writer(mut writer: W, rpc_host: Option<&str>) -> std::io::Result<Self> {
        let meta = CorpusMetaLine {
            _corpus_meta: CorpusMeta {
                rpc_host: rpc_host.map(|s| s.to_string()),
                created_utc: Utc::now().to_rfc3339(),
                from_block: None,
                bootstrap_pinned_block: None,
                eth_price_usd: None,
                startup_mono_ns: None,
            },
        };
        let meta_json = serde_json::to_string(&meta)?;
        writer.write_all(meta_json.as_bytes())?;
        writer.write_all(b"\n")?;
        Ok(Self {
            writer,
            written_count: 0,
        })
    }

    pub fn write_log_with_wall(
        &mut self,
        log: &NodeFullLog,
        recv_wall: Option<f64>,
    ) -> std::io::Result<()> {
        let recv_wall_bits = recv_wall.map(|w| w.to_bits());
        let entry = CorpusLogEntry {
            address: encode_hex_prefixed(&log.address),
            topics: log.topics.iter().map(encode_hex_prefixed).collect(),
            data: encode_hex_bytes(&log.data),
            block_number: format!("0x{:x}", log.block),
            log_index: format!("0x{:x}", log.log_index),
            transaction_index: format!("0x{:x}", log.tx_index),
            transaction_hash: encode_hex_prefixed(&log.tx_hash),
            removed: log.removed,
            block_hash: log.block_hash.as_ref().map(encode_hex_prefixed),
            recv_ns: log.recv_ns,
            parsed_ns: log.parsed_ns,
            recv_wall,
            recv_wall_bits,
        };

        let json = serde_json::to_string(&entry)?;
        self.writer.write_all(json.as_bytes())?;
        self.writer.write_all(b"\n")?;
        self.written_count += 1;
        Ok(())
    }

    pub fn write_log(&mut self, log: &NodeFullLog) -> std::io::Result<()> {
        self.write_log_with_wall(log, None)
    }

    pub fn flush(&mut self) -> std::io::Result<()> {
        self.writer.flush()
    }

    pub fn finish(mut self) -> std::io::Result<u64> {
        self.writer.flush()?;
        Ok(self.written_count)
    }
}
