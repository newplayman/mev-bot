use chrono::Utc;
use flate2::write::GzEncoder;
use flate2::Compression;
use rh_hotpath::event::{encode_hex_bytes, encode_hex_prefixed, NodeFullLog};
use serde::Serialize;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;

#[derive(Serialize)]
struct CorpusMeta {
    #[serde(skip_serializing_if = "Option::is_none")]
    rpc_host: Option<String>,
    created_utc: String,
}

#[derive(Serialize)]
struct CorpusMetaLine {
    _corpus_meta: CorpusMeta,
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
    #[serde(rename = "recv_ns", skip_serializing_if = "Option::is_none")]
    pub recv_ns: Option<u64>,
    #[serde(rename = "parsed_ns", skip_serializing_if = "Option::is_none")]
    pub parsed_ns: Option<u64>,
}

pub struct CorpusWriter<W: Write> {
    writer: W,
    pub written_count: u64,
}

impl CorpusWriter<GzEncoder<BufWriter<File>>> {
    pub fn from_path(path: impl AsRef<Path>, rpc_host: Option<&str>) -> std::io::Result<Self> {
        let file = File::create(path)?;
        let buf = BufWriter::with_capacity(128 * 1024, file);
        let encoder = GzEncoder::new(buf, Compression::default());
        let mut writer = Self {
            writer: encoder,
            written_count: 0,
        };

        // Write _corpus_meta line
        let meta = CorpusMetaLine {
            _corpus_meta: CorpusMeta {
                rpc_host: rpc_host.map(|s| s.to_string()),
                created_utc: Utc::now().to_rfc3339(),
            },
        };
        let meta_json = serde_json::to_string(&meta)?;
        writer.writer.write_all(meta_json.as_bytes())?;
        writer.writer.write_all(b"\n")?;
        Ok(writer)
    }
}

impl<W: Write> CorpusWriter<W> {
    pub fn new_with_writer(mut writer: W, rpc_host: Option<&str>) -> std::io::Result<Self> {
        let meta = CorpusMetaLine {
            _corpus_meta: CorpusMeta {
                rpc_host: rpc_host.map(|s| s.to_string()),
                created_utc: Utc::now().to_rfc3339(),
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

    pub fn write_log(&mut self, log: &NodeFullLog) -> std::io::Result<()> {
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
            recv_ns: Some(log.recv_ns),
            parsed_ns: Some(log.parsed_ns),
        };

        let json = serde_json::to_string(&entry)?;
        self.writer.write_all(json.as_bytes())?;
        self.writer.write_all(b"\n")?;
        self.written_count += 1;
        Ok(())
    }

    pub fn flush(&mut self) -> std::io::Result<()> {
        self.writer.flush()
    }

    pub fn finish(mut self) -> std::io::Result<u64> {
        self.writer.flush()?;
        Ok(self.written_count)
    }
}
