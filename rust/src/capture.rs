use crate::{AtsError, Result, config::Config, request::ReadRequest, store::Store};
use sha2::{Digest, Sha256};
use std::{
    fs::{File, OpenOptions},
    io::{Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    sync::OnceLock,
    time::Instant,
};

#[derive(Clone, Debug)]
pub struct CaptureOptions {
    pub config_path: PathBuf,
    pub allow_network: bool,
    pub duration_secs: u64,
    pub max_rpc_requests: u64,
    pub max_raw_bytes: usize,
    pub out_dir: PathBuf,
    pub run_id: String,
    pub resume_from_manifest: bool,
    pub start_block: Option<u64>,
    pub topics_path: Option<PathBuf>,
}

#[derive(Clone, Debug, Default, serde::Deserialize, serde::Serialize)]
pub struct TopicsConfig {
    #[serde(default)]
    pub swaps: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub liquidity: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub pools: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub reserves: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub lending: std::collections::BTreeMap<String, String>,
}

impl TopicsConfig {
    pub fn load_from_file<P: AsRef<Path>>(path: P) -> Result<Self> {
        let content = std::fs::read_to_string(path)?;
        let cfg: Self =
            toml::from_str(&content).map_err(|_| AtsError::Config("TOPICS_TOML_PARSE_FAILED"))?;
        Ok(cfg)
    }

    pub fn all_topics(&self) -> Vec<String> {
        let mut list = Vec::new();
        for v in self.swaps.values() {
            list.push(v.clone());
        }
        for v in self.liquidity.values() {
            list.push(v.clone());
        }
        for v in self.pools.values() {
            list.push(v.clone());
        }
        for v in self.reserves.values() {
            list.push(v.clone());
        }
        for v in self.lending.values() {
            list.push(v.clone());
        }
        list
    }

    pub fn swap_topics(&self) -> Vec<String> {
        self.swaps.values().cloned().collect()
    }
}

#[derive(Clone, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct CapturedLogIdentity {
    pub block_number: u64,
    pub block_hash: String,
    pub tx_hash: String,
    pub tx_index: u64,
    pub log_index: u64,
    pub removed: bool,
    pub arrival_time: String,
    pub arrival_monotonic_ns: u128,
}

pub fn parse_log_identity(
    log_val: &serde_json::Value,
    arrival_time: &str,
    arrival_monotonic_ns: u128,
) -> Option<CapturedLogIdentity> {
    let obj = log_val.as_object()?;
    let block_number = match obj.get("blockNumber")? {
        serde_json::Value::String(s) => u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()?,
        serde_json::Value::Number(n) => n.as_u64()?,
        _ => return None,
    };
    let block_hash = obj.get("blockHash").and_then(|v| v.as_str())?.to_string();
    let tx_hash = obj
        .get("transactionHash")
        .or_else(|| obj.get("txHash"))
        .and_then(|v| v.as_str())?
        .to_string();
    let tx_index = match obj.get("transactionIndex").or_else(|| obj.get("txIndex"))? {
        serde_json::Value::String(s) => u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()?,
        serde_json::Value::Number(n) => n.as_u64()?,
        _ => return None,
    };
    let log_index = match obj.get("logIndex")? {
        serde_json::Value::String(s) => u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()?,
        serde_json::Value::Number(n) => n.as_u64()?,
        _ => return None,
    };
    let removed = obj
        .get("removed")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    Some(CapturedLogIdentity {
        block_number,
        block_hash,
        tx_hash,
        tx_index,
        log_index,
        removed,
        arrival_time: arrival_time.to_string(),
        arrival_monotonic_ns,
    })
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AdaptiveWindow {
    pub current_window: u64,
    pub min_window: u64,
    pub max_window: u64,
    pub half_max_response_bytes: usize,
}

impl AdaptiveWindow {
    pub fn new() -> Self {
        Self {
            current_window: 200,
            min_window: 10,
            max_window: 500,
            half_max_response_bytes: 8 * 1024 * 1024, // 8 MiB (half of 16 MiB max)
        }
    }

    pub fn on_success(&mut self, response_bytes: usize) {
        if response_bytes < self.half_max_response_bytes {
            self.current_window =
                std::cmp::min(self.max_window, self.current_window.saturating_add(50));
        }
    }

    pub fn on_error(&mut self) {
        self.current_window = std::cmp::max(self.min_window, self.current_window / 2);
    }
}

impl Default for AdaptiveWindow {
    fn default() -> Self {
        Self::new()
    }
}

pub const PROVISIONAL_TOP_POOLS: &[&str] = &[
    "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    "0xc61284332117c3fb23a2a56cceffd07f7af60029",
    "0x8366a39cc670b4001a1121b8f6a443a643e40951",
    "0x7a35168956f129c032ec035cc47383a605a71df0",
    "0x16679e2ac1a798865ecf1c1639e67693ddb1c220",
    "0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0",
    "0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3",
    "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
    "0x6a2c2ef14dcff6849e7bdf559dfbb4ee64273842",
    "0x0ebc82110c3b012903e1e9389f41b9d4df8573fc",
];

pub const SWAP_TOPICS: &[&str] = &[
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
];

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
pub struct RawRecord {
    pub run_id: String,
    pub source_id: String,
    pub connection_id: String,
    pub boot_id: String,
    pub local_record_seq: u64,
    pub received_utc: String,
    pub received_monotonic_ns: u128,
    pub payload_type: String,
    pub byte_length: usize,
    pub payload_hash: String,
    pub segment_id: String,
    pub offset: u64,
    pub parse_status: String,
    pub payload_json: Option<serde_json::Value>,
    pub raw_body_base64: Option<String>,
    #[serde(default)]
    pub request_id: u64,
    #[serde(default)]
    pub method: String,
    #[serde(default)]
    pub params_summary: String,
    #[serde(default)]
    pub http_status: u16,
    #[serde(default)]
    pub error_code: Option<String>,
}

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
pub struct SegmentInfo {
    pub segment_id: String,
    pub file_name: String,
    pub file_path: String,
    pub record_count: u64,
    pub byte_size: usize,
    pub sha256: String,
    pub sealed: bool,
}

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
pub struct CaptureReport {
    pub run_id: String,
    pub status: String,
    pub stop_reason: String,
    pub records_captured: u64,
    pub bytes_captured: usize,
    pub segments_created: usize,
    pub report_dir: PathBuf,
    pub message: String,
}

pub fn monotonic_ns() -> u128 {
    static START: OnceLock<Instant> = OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_nanos()
}

pub fn iso8601_utc() -> String {
    let now = std::time::SystemTime::now();
    let dur = now
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default();
    let secs = dur.as_secs();
    let nanos = dur.subsec_nanos();
    let days = (secs / 86400) as i64;
    let time_secs = (secs % 86400) as u32;
    let hour = time_secs / 3600;
    let minute = (time_secs % 3600) / 60;
    let second = time_secs % 60;
    let (year, month, day) = days_to_ymd(days);
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:03}Z",
        year,
        month,
        day,
        hour,
        minute,
        second,
        nanos / 1_000_000
    )
}

fn days_to_ymd(days: i64) -> (i32, u32, u32) {
    let z = days + 719468;
    let era = (if z >= 0 { z } else { z - 146096 }) / 146097;
    let doe = (z - era * 146097) as u32;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = (yoe as i64) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    (y as i32, m, d)
}

pub fn base64_encode(data: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let b0 = chunk[0];
        let b1 = chunk.get(1).copied().unwrap_or(0);
        let b2 = chunk.get(2).copied().unwrap_or(0);
        let n = ((b0 as u32) << 16) | ((b1 as u32) << 8) | (b2 as u32);
        out.push(TABLE[((n >> 18) & 63) as usize] as char);
        out.push(TABLE[((n >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            out.push(TABLE[((n >> 6) & 63) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(TABLE[(n & 63) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}

pub fn base64_decode(input: &str) -> std::result::Result<Vec<u8>, &'static str> {
    fn decode_char(c: u8) -> std::result::Result<u8, &'static str> {
        match c {
            b'A'..=b'Z' => Ok(c - b'A'),
            b'a'..=b'z' => Ok(c - b'a' + 26),
            b'0'..=b'9' => Ok(c - b'0' + 52),
            b'+' => Ok(62),
            b'/' => Ok(63),
            _ => Err("invalid character"),
        }
    }
    let cleaned: Vec<u8> = input.bytes().filter(|b| !b.is_ascii_whitespace()).collect();
    if cleaned.len() % 4 != 0 {
        return Err("invalid length");
    }
    let mut out = Vec::with_capacity(cleaned.len() / 4 * 3);
    for chunk in cleaned.chunks(4) {
        let b0 = decode_char(chunk[0])?;
        let b1 = decode_char(chunk[1])?;
        if chunk[2] == b'=' {
            if chunk[3] != b'=' {
                return Err("invalid padding");
            }
            out.push((b0 << 2) | (b1 >> 4));
        } else if chunk[3] == b'=' {
            let b2 = decode_char(chunk[2])?;
            out.push((b0 << 2) | (b1 >> 4));
            out.push((b1 << 4) | (b2 >> 2));
        } else {
            let b2 = decode_char(chunk[2])?;
            let b3 = decode_char(chunk[3])?;
            out.push((b0 << 2) | (b1 >> 4));
            out.push((b1 << 4) | (b2 >> 2));
            out.push((b2 << 6) | b3);
        }
    }
    Ok(out)
}

pub struct SegmentManager {
    base_dir: PathBuf,
    current_segment_idx: usize,
    current_file: Option<File>,
    current_segment_records: u64,
    current_segment_bytes: usize,
    sealed_segments: Vec<SegmentInfo>,
}

impl SegmentManager {
    pub fn new(base_dir: PathBuf, resume_from_manifest: bool) -> Result<Self> {
        let mut sealed_segments = Vec::new();
        if base_dir.exists() {
            let mut has_existing_data = false;
            let manifest_path = base_dir.join("MANIFEST.json");
            for entry in std::fs::read_dir(&base_dir)? {
                let entry = entry?;
                let name = entry.file_name();
                let name_str = name.to_string_lossy();
                if (name_str.starts_with("segment_") && name_str.ends_with(".jsonl"))
                    || name_str == "MANIFEST.json"
                {
                    has_existing_data = true;
                    break;
                }
            }

            if has_existing_data {
                if !resume_from_manifest {
                    return Err(AtsError::Safety("EXISTING_SEGMENT_DIRECTORY_REFUSED"));
                }
                if manifest_path.exists() {
                    let content = std::fs::read_to_string(&manifest_path)?;
                    if let Ok(segs) = serde_json::from_str::<Vec<SegmentInfo>>(&content) {
                        sealed_segments = segs;
                    } else if let Ok(val) = serde_json::from_str::<serde_json::Value>(&content) {
                        if let Some(segs) = val.get("segments").and_then(|s| {
                            serde_json::from_value::<Vec<SegmentInfo>>(s.clone()).ok()
                        }) {
                            sealed_segments = segs;
                        }
                    }
                }
            }
        } else {
            std::fs::create_dir_all(&base_dir)?;
        }

        let current_segment_idx = sealed_segments.len();
        Ok(Self {
            base_dir,
            current_segment_idx,
            current_file: None,
            current_segment_records: 0,
            current_segment_bytes: 0,
            sealed_segments,
        })
    }

    pub fn append_record(&mut self, mut record: RawRecord) -> Result<RawRecord> {
        // Roll over at 16MiB if not empty
        if self.current_file.is_some()
            && self.current_segment_bytes >= 16 * 1024 * 1024
            && self.current_segment_records > 0
        {
            self.seal_current()?;
            self.current_segment_idx += 1;
        }

        let segment_id = format!("segment_{:06}", self.current_segment_idx);
        let file_name = format!("{}.jsonl", segment_id);
        let segment_path = self.base_dir.join(&file_name);

        if self
            .sealed_segments
            .iter()
            .any(|s| s.segment_id == segment_id)
        {
            return Err(AtsError::Safety("CANNOT_REOPEN_SEALED_SEGMENT"));
        }

        if self.current_file.is_none() {
            let f = OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&segment_path)?;
            self.current_file = Some(f);
            self.current_segment_bytes = 0;
        }

        let file = self.current_file.as_mut().unwrap();
        let offset = file.seek(SeekFrom::End(0))?;

        record.segment_id = segment_id;
        record.offset = offset;

        let mut line = serde_json::to_string(&record)?;
        line.push('\n');

        file.write_all(line.as_bytes())?;
        file.flush()?;

        self.current_segment_bytes += line.len();
        self.current_segment_records += 1;

        Ok(record)
    }

    pub fn open_segment(&mut self, segment_id: &str) -> Result<()> {
        if self
            .sealed_segments
            .iter()
            .any(|s| s.segment_id == segment_id)
        {
            return Err(AtsError::Safety("CANNOT_REOPEN_SEALED_SEGMENT"));
        }
        Ok(())
    }

    pub fn seal_current(&mut self) -> Result<()> {
        if let Some(mut f) = self.current_file.take() {
            f.flush()?;
            f.sync_all()?;
            let segment_id = format!("segment_{:06}", self.current_segment_idx);
            let file_name = format!("{}.jsonl", segment_id);
            let segment_path = self.base_dir.join(&file_name);

            let bytes = std::fs::read(&segment_path)?;
            let sha256 = format!("0x{}", hex::encode(Sha256::digest(&bytes)));

            self.sealed_segments.push(SegmentInfo {
                segment_id,
                file_name,
                file_path: segment_path.to_string_lossy().to_string(),
                record_count: self.current_segment_records,
                byte_size: bytes.len(),
                sha256,
                sealed: true,
            });

            self.current_segment_records = 0;
            self.current_segment_bytes = 0;

            let manifest_path = self.base_dir.join("MANIFEST.json");
            let manifest_data = serde_json::to_string_pretty(&self.sealed_segments)?;
            std::fs::write(&manifest_path, manifest_data)?;
        }
        Ok(())
    }

    pub fn sealed_segments(&self) -> &[SegmentInfo] {
        &self.sealed_segments
    }

    pub fn segments(&self) -> &[SegmentInfo] {
        &self.sealed_segments
    }

    pub fn segment_paths(&self) -> Vec<PathBuf> {
        self.sealed_segments
            .iter()
            .map(|s| PathBuf::from(&s.file_path))
            .collect()
    }
}

pub fn validate_raw_segments(segment_paths: &[PathBuf]) -> Result<serde_json::Value> {
    let mut total_records = 0u64;
    let mut last_seq = 0u64;
    let mut last_monotonic = 0u128;
    let mut last_boot_id: Option<String> = None;
    let mut errors = Vec::new();
    let mut verified = true;

    for path in segment_paths {
        if !path.exists() {
            errors.push(format!("Segment file does not exist: {}", path.display()));
            verified = false;
            continue;
        }
        let file_bytes = std::fs::read(path)?;
        let file_sha256 = format!("0x{}", hex::encode(Sha256::digest(&file_bytes)));
        let _ = file_sha256;

        let mut current_line_offset = 0u64;
        let mut rest = &file_bytes[..];
        let mut line_idx = 0;

        while !rest.is_empty() {
            line_idx += 1;
            let newline_pos = rest.iter().position(|&b| b == b'\n');
            let (line_bytes, consumed) = match newline_pos {
                Some(pos) => (&rest[..pos], pos + 1),
                None => (rest, rest.len()),
            };
            rest = &rest[consumed..];
            let line_start_offset = current_line_offset;
            current_line_offset += consumed as u64;

            let line_str = match std::str::from_utf8(line_bytes) {
                Ok(s) => s.trim_end_matches('\r'),
                Err(_) => {
                    errors.push(format!(
                        "Line {} in {}: invalid UTF-8",
                        line_idx,
                        path.display()
                    ));
                    verified = false;
                    continue;
                }
            };

            if line_str.trim().is_empty() {
                continue;
            }

            let record: RawRecord = match serde_json::from_str(line_str) {
                Ok(r) => r,
                Err(e) => {
                    errors.push(format!(
                        "Line {} in {}: invalid JSON: {}",
                        line_idx,
                        path.display(),
                        e
                    ));
                    verified = false;
                    continue;
                }
            };
            total_records += 1;

            if record.offset != line_start_offset {
                errors.push(format!(
                    "Record seq {}: offset mismatch: expected {}, recorded {}",
                    record.local_record_seq, line_start_offset, record.offset
                ));
                verified = false;
            }

            if total_records == 1 {
                last_seq = record.local_record_seq;
            } else {
                if record.local_record_seq != last_seq + 1 {
                    errors.push(format!(
                        "Non-sequential record seq: expected {}, got {}",
                        last_seq + 1,
                        record.local_record_seq
                    ));
                    verified = false;
                }
                last_seq = record.local_record_seq;
            }

            if let Some(ref prev_boot) = last_boot_id {
                if prev_boot == &record.boot_id {
                    if record.received_monotonic_ns < last_monotonic {
                        errors.push(format!(
                            "Monotonic clock regression: last {}, current {}",
                            last_monotonic, record.received_monotonic_ns
                        ));
                        verified = false;
                    }
                } else {
                    last_boot_id = Some(record.boot_id.clone());
                }
            } else {
                last_boot_id = Some(record.boot_id.clone());
            }
            last_monotonic = record.received_monotonic_ns;

            let (raw_bytes, computed_hash) = if let Some(ref b64) = record.raw_body_base64 {
                let raw = match base64_decode(b64) {
                    Ok(b) => b,
                    Err(e) => {
                        errors.push(format!(
                            "Record seq {}: base64 decode failed: {}",
                            record.local_record_seq, e
                        ));
                        verified = false;
                        continue;
                    }
                };
                let h = format!("0x{}", hex::encode(Sha256::digest(&raw)));
                (raw, h)
            } else if let Some(ref json_val) = record.payload_json {
                let json_bytes = match serde_json::to_vec(json_val) {
                    Ok(b) => b,
                    Err(e) => {
                        errors.push(format!(
                            "Record seq {}: JSON serialization failed: {}",
                            record.local_record_seq, e
                        ));
                        verified = false;
                        continue;
                    }
                };
                let h = format!("0x{}", hex::encode(Sha256::digest(&json_bytes)));
                (json_bytes, h)
            } else {
                errors.push(format!(
                    "Record seq {}: missing both payload_json and raw_body_base64",
                    record.local_record_seq
                ));
                verified = false;
                continue;
            };

            if record.byte_length != raw_bytes.len() {
                errors.push(format!(
                    "Record seq {}: byte_length mismatch: expected {}, recorded {}",
                    record.local_record_seq,
                    raw_bytes.len(),
                    record.byte_length
                ));
                verified = false;
            }

            if computed_hash != record.payload_hash {
                errors.push(format!(
                    "Record seq {}: hash mismatch. Expected {}, computed {}",
                    record.local_record_seq, record.payload_hash, computed_hash
                ));
                verified = false;
            }
        }
    }

    let status = if !verified || !errors.is_empty() {
        "FAILED"
    } else if total_records == 0 {
        "EMPTY"
    } else {
        "PASSED"
    };

    Ok(serde_json::json!({
        "validation_status": status,
        "segments_validated": segment_paths.len(),
        "records_validated": total_records,
        "hashes_verified": verified && errors.is_empty(),
        "sequences_monotonic": verified && errors.is_empty(),
        "errors": errors,
    }))
}

pub async fn run_capture(options: CaptureOptions) -> Result<CaptureReport> {
    let start_instant = Instant::now();
    let started_utc = iso8601_utc();
    let boot_id = uuid::Uuid::new_v4().to_string();
    let run_id = options.run_id.clone();
    let run_report_dir = options.out_dir.join(&run_id);
    if run_report_dir.exists() {
        let has_files = match std::fs::read_dir(&run_report_dir) {
            Ok(mut entries) => entries.next().is_some(),
            Err(_) => false,
        };
        if (has_files || run_report_dir.join("RUN_MANIFEST.json").exists())
            && !options.resume_from_manifest
        {
            return Err(AtsError::Safety("COLLISION_PREVENTED"));
        }
    }
    tokio::fs::create_dir_all(&run_report_dir).await?;

    let cfg = Config::load(&options.config_path)?;
    if cfg.profile != "READONLY_CAPTURE" {
        return Err(AtsError::Unsupported("PROFILE_NOT_READONLY_CAPTURE"));
    }
    if cfg.providers.iter().any(|p| p.kind == "mock") {
        return Err(AtsError::Unsupported("MOCK_CAPTURE_NOT_ALLOWED"));
    }

    let store = if !cfg.database.is_empty() {
        let expected_mode = if cfg.profile == "DEMO" {
            Some("DEMO_SYNTHETIC")
        } else if cfg.profile == "READONLY_CAPTURE" {
            Some("OBSERVATION")
        } else {
            None
        };
        let s = Store::open_with_mode(&cfg.database, false, expected_mode).await?;
        s.recover_in_flight_attempts().await?;
        for q in &cfg.quotas {
            s.register_quota(q).await?;
        }
        for prov in &cfg.providers {
            s.register_provider(
                &prov.id,
                &prov.quota_id,
                &prov.rate_id,
                &prov.failure_domain,
                "NOT_RUN",
            )
            .await?;
        }
        Some(s)
    } else {
        None
    };

    let config_hash = format!(
        "0x{}",
        hex::encode(Sha256::digest(serde_json::to_string(&cfg)?.as_bytes()))
    );

    let provider = cfg.providers.iter().find(|p| p.enabled).cloned();
    if let Some(ref p) = provider {
        if p.kind == "mock" {
            return Err(AtsError::Unsupported("MOCK_CAPTURE_NOT_ALLOWED"));
        }
    }

    let mut gaps_events: Vec<serde_json::Value> = Vec::new();
    let mut sample_index: Vec<serde_json::Value> = Vec::new();
    let mut http_429_count = 0u64;

    gaps_events.push(serde_json::json!({
        "timestamp_utc": started_utc,
        "event_type": "SESSION_INIT",
        "details": format!("Capture session {} initialized with profile {}", run_id, cfg.profile),
    }));

    // Evaluate provider & authorization guardrails (Double authorization)
    let (status, stop_reason, endpoint_status, provider_err) = match &provider {
        None => (
            "BLOCKED_ACCESS",
            "NO_ENABLED_PROVIDER",
            "NOT_RUN",
            Some("No enabled provider in configuration".to_string()),
        ),
        Some(p) => {
            if !options.allow_network || !cfg.safety.network_authorized {
                (
                    "NOT_RUN",
                    "NETWORK_NOT_AUTHORIZED",
                    "NOT_RUN",
                    Some("Network execution flag or configuration not authorized".to_string()),
                )
            } else if std::env::var(&p.endpoint_env).is_err()
                && !p.endpoint_env.starts_with("http://")
                && !p.endpoint_env.starts_with("https://")
            {
                (
                    "BLOCKED_ACCESS",
                    "MISSING_ENDPOINT_ENV",
                    "BLOCKED_ACCESS",
                    Some(format!(
                        "Environment variable '{}' is missing or not set",
                        p.endpoint_env
                    )),
                )
            } else {
                ("READY", "NONE", "READY", None)
            }
        }
    };

    let expected_env_var = provider
        .as_ref()
        .map(|p| p.endpoint_env.clone())
        .unwrap_or_else(|| "ATS_ROBINHOOD_RPC_HTTP".to_string());

    // If blocked or not run, generate reports immediately without network access
    if status == "NOT_RUN" || status == "BLOCKED_ACCESS" {
        let finished_utc = iso8601_utc();
        let elapsed_secs = start_instant.elapsed().as_secs();

        let capabilities_json = serde_json::json!({
            "probed_at_utc": started_utc,
            "profile": cfg.profile,
            "providers": provider.iter().map(|p| {
                serde_json::json!({
                    "id": p.id,
                    "account": p.quota_id,
                    "kind": p.kind,
                    "allowed_host": p.allowed_host,
                    "endpoint_env": p.endpoint_env,
                    "status": endpoint_status,
                    "verified_chain_id": null,
                    "capabilities": {
                        "eth_chainId": "NOT_RUN",
                        "eth_blockNumber": "NOT_RUN",
                        "eth_getBlockByHash": "NOT_RUN",
                        "eth_getLogs": "NOT_RUN"
                    },
                    "failure_reason": provider_err.clone()
                })
            }).collect::<Vec<_>>()
        });

        let manifest_json = serde_json::json!({
            "run_id": run_id,
            "profile": cfg.profile,
            "chain_id": cfg.chain_id,
            "boot_id": boot_id,
            "started_utc": started_utc,
            "finished_utc": finished_utc,
            "duration_secs": elapsed_secs,
            "status": status,
            "coverage_status": "CONNECTIVITY_ONLY",
            "stop_reason": stop_reason,
            "config_hash": config_hash,
            "allow_network": options.allow_network,
            "segments_count": 0,
            "total_records": 0,
            "total_bytes": 0,
            "requested_start_block": null,
            "last_observed_head": null,
            "last_durable_block": null,
            "next_block": null,
            "pending_backlog_blocks": 0,
            "market_ready": false,
            "live_pnl": null
        });

        let summary_json = serde_json::json!({
            "run_id": run_id,
            "status": status,
            "coverage_status": "CONNECTIVITY_ONLY",
            "stop_reason": stop_reason,
            "records_captured": 0,
            "bytes_captured": 0,
            "segments_created": 0,
            "start_block": null,
            "end_block": null,
            "requested_start_block": null,
            "last_observed_head": null,
            "last_durable_block": null,
            "next_block": null,
            "pending_backlog_blocks": 0,
            "rpc_requests_count": 0,
            "http_429_count": 0,
            "market_ready": false,
            "live_pnl": null,
            "message": format!("{}: {}", status, stop_reason)
        });

        let segments_json = serde_json::json!({
            "run_id": run_id,
            "segments": []
        });

        let budget_json = serde_json::json!({
            "duration_secs_used": elapsed_secs,
            "duration_secs_limit": options.duration_secs,
            "rpc_requests_used": 0,
            "rpc_requests_limit": options.max_rpc_requests,
            "raw_bytes_used": 0,
            "raw_bytes_limit": options.max_raw_bytes,
            "http_429_count": 0,
            "budget_exhausted": false,
            "stop_condition_met": stop_reason,
            "requested_start_block": null,
            "last_observed_head": null,
            "last_durable_block": null,
            "next_block": null,
            "pending_backlog_blocks": 0,
            "coverage_status": "CONNECTIVITY_ONLY"
        });

        let replay_val = serde_json::json!({
            "validation_status": "EMPTY",
            "segments_validated": 0,
            "records_validated": 0,
            "hashes_verified": true,
            "sequences_monotonic": true,
            "errors": []
        });

        let sample_idx = serde_json::json!({
            "run_id": run_id,
            "sample_count": 0,
            "samples": []
        });

        let first_line = format!("{}: {}", status, stop_reason);
        let acceptance_md = format!(
            "{first_line}\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: `{status}`\n- **Coverage Status**: `CONNECTIVITY_ONLY`\n- **Stop Reason**: `{stop_reason}`\n- **Config Hash**: `{config_hash}`\n- **Expected Endpoint Env**: `{expected_env_var}`\n- **Requested Start Block**: `null`\n- **Last Observed Head**: `null`\n- **Last Durable Block**: `null`\n- **Next Block**: `null`\n- **Pending Backlog Blocks**: `0`\n\n## 说明与执行指导\n\n当前只读录制子系统由于环境限制进入诚实停止状态：`{status}: {stop_reason}`。\n\n如需在部署环境执行真实观察录制，请设置该环境变量：\n```bash\nexport {expected_env_var}=\"https://rpc.mainnet.chain.robinhood.com\"\n cargo run --bin ats -- capture --config config/rh-observation.toml --allow-network --duration-secs 900\n```\n\n> [!NOTE]\n> 本录制链路为有界只读采集模式：未启用签名、无广播、无交易操作。`market_ready=false`，`live_pnl=null`。\n",
            first_line = first_line,
            run_id = run_id,
            status = status,
            stop_reason = stop_reason,
            config_hash = config_hash,
            expected_env_var = expected_env_var
        );

        write_report_files(
            &run_report_dir,
            &manifest_json,
            &capabilities_json,
            &summary_json,
            &segments_json,
            &gaps_events,
            &budget_json,
            &replay_val,
            &sample_idx,
            &acceptance_md,
        )
        .await?;

        return Ok(CaptureReport {
            run_id,
            status: status.to_string(),
            stop_reason: stop_reason.to_string(),
            records_captured: 0,
            bytes_captured: 0,
            segments_created: 0,
            report_dir: run_report_dir,
            message: format!("{}: {}", status, stop_reason),
        });
    }

    let p = provider.unwrap();

    let mut rpc_requests_count = 0u64;
    let mut raw_bytes_captured = 0usize;

    // Budget checks before preflight
    if start_instant.elapsed().as_secs() >= options.duration_secs {
        return Ok(CaptureReport {
            run_id,
            status: "NOT_RUN".into(),
            stop_reason: "STOP_REASON_DURATION_REACHED".into(),
            records_captured: 0,
            bytes_captured: 0,
            segments_created: 0,
            report_dir: run_report_dir,
            message: "Duration reached before preflight".into(),
        });
    }
    if rpc_requests_count >= options.max_rpc_requests {
        return Ok(CaptureReport {
            run_id,
            status: "NOT_RUN".into(),
            stop_reason: "STOP_REASON_REQUEST_BUDGET_REACHED".into(),
            records_captured: 0,
            bytes_captured: 0,
            segments_created: 0,
            report_dir: run_report_dir,
            message: "Request budget reached before preflight".into(),
        });
    }
    let remaining_bytes = options.max_raw_bytes.saturating_sub(raw_bytes_captured);
    if remaining_bytes == 0 {
        return Ok(CaptureReport {
            run_id,
            status: "NOT_RUN".into(),
            stop_reason: "STOP_REASON_BYTES_BUDGET_REACHED".into(),
            records_captured: 0,
            bytes_captured: 0,
            segments_created: 0,
            report_dir: run_report_dir,
            message: "Bytes budget reached before preflight".into(),
        });
    }
    let min_interval = cfg
        .rates
        .iter()
        .find(|r| r.id == p.rate_id)
        .map(|r| r.minimum_interval_ms)
        .unwrap_or(1000);
    let throttle_dur = std::time::Duration::from_millis(min_interval);
    let mut last_request_instant: Option<Instant> = None;

    if let Some(last) = last_request_instant {
        if last.elapsed() < throttle_dur {
            tokio::time::sleep(throttle_dur - last.elapsed()).await;
        }
    }
    last_request_instant = Some(Instant::now());

    let preflight_cost = p
        .method_micro_units
        .get("eth_chainId")
        .copied()
        .unwrap_or(1);
    let preflight_attempt =
        if let (Some(s), Some(q)) = (&store, cfg.quotas.iter().find(|q| q.id == p.quota_id)) {
            match s
                .reserve(q, &p.id, "eth_chainId", preflight_cost, crate::wall_ms())
                .await
            {
                Ok(att) => Some(att),
                Err(e) => {
                    return Ok(CaptureReport {
                        run_id,
                        status: "NOT_RUN".into(),
                        stop_reason: "STOP_REASON_RESERVATION_FAILED".into(),
                        records_captured: 0,
                        bytes_captured: 0,
                        segments_created: 0,
                        report_dir: run_report_dir,
                        message: format!("Preflight reservation failed: {:?}", e),
                    });
                }
            }
        } else {
            None
        };

    let preflight_cap = std::cmp::min(cfg.safety.max_response_bytes, remaining_bytes);

    // Perform preflight probe: eth_chainId
    let preflight_req = ReadRequest::identity();
    rpc_requests_count += 1;
    let preflight_res = crate::transport::send_raw_envelope(
        &p,
        &preflight_req,
        preflight_cap,
        options.allow_network,
    )
    .await;

    if let (Some(s), Some(att_id)) = (&store, &preflight_attempt) {
        let (is_ok, err_c, bytes_len) = match &preflight_res {
            Ok(env) => match &env.parsed_result {
                Ok(_) => (true, None, env.bytes.len()),
                Err(e) => (false, Some(format!("{:?}", e)), env.bytes.len()),
            },
            Err(e) => (false, Some(format!("{:?}", e)), 0),
        };
        let _ = s.finish(att_id, is_ok, err_c.as_deref(), bytes_len).await;
    }

    let preflight_env = match preflight_res {
        Ok(env) => {
            raw_bytes_captured += env.bytes.len();
            env
        }
        Err(e) => {
            let finished_utc = iso8601_utc();
            let elapsed_secs = start_instant.elapsed().as_secs();
            let err_msg = format!("Preflight identity probe failed: {:?}", e);

            let capabilities_json = serde_json::json!({
                "probed_at_utc": started_utc,
                "profile": cfg.profile,
                "providers": [{
                    "id": p.id,
                    "account": p.quota_id,
                    "kind": p.kind,
                    "allowed_host": p.allowed_host,
                    "endpoint_env": p.endpoint_env,
                    "status": "FAILED",
                    "verified_chain_id": null,
                    "capabilities": {
                        "eth_chainId": "FAILED",
                        "eth_blockNumber": "NOT_RUN",
                        "eth_getBlockByHash": "NOT_RUN",
                        "eth_getLogs": "NOT_RUN"
                    },
                    "failure_reason": err_msg
                }]
            });

            let manifest_json = serde_json::json!({
                "run_id": run_id,
                "profile": cfg.profile,
                "chain_id": cfg.chain_id,
                "boot_id": boot_id,
                "started_utc": started_utc,
                "finished_utc": finished_utc,
                "duration_secs": elapsed_secs,
                "status": "BLOCKED_ACCESS",
                "coverage_status": "CONNECTIVITY_ONLY",
                "stop_reason": "PREFLIGHT_PROBE_FAILED",
                "config_hash": config_hash,
                "allow_network": options.allow_network,
                "segments_count": 0,
                "total_records": 0,
                "total_bytes": raw_bytes_captured,
                "requested_start_block": null,
                "last_observed_head": null,
                "last_durable_block": null,
                "next_block": null,
                "pending_backlog_blocks": 0,
                "market_ready": false,
                "live_pnl": null
            });

            let summary_json = serde_json::json!({
                "run_id": run_id,
                "status": "BLOCKED_ACCESS",
                "coverage_status": "CONNECTIVITY_ONLY",
                "stop_reason": "PREFLIGHT_PROBE_FAILED",
                "records_captured": 0,
                "bytes_captured": raw_bytes_captured,
                "segments_created": 0,
                "start_block": null,
                "end_block": null,
                "requested_start_block": null,
                "last_observed_head": null,
                "last_durable_block": null,
                "next_block": null,
                "pending_backlog_blocks": 0,
                "rpc_requests_count": rpc_requests_count,
                "http_429_count": 0,
                "market_ready": false,
                "live_pnl": null,
                "message": format!("BLOCKED_ACCESS: {}", err_msg)
            });

            let segments_json = serde_json::json!({
                "run_id": run_id,
                "segments": []
            });

            let budget_json = serde_json::json!({
                "duration_secs_used": elapsed_secs,
                "duration_secs_limit": options.duration_secs,
                "rpc_requests_used": rpc_requests_count,
                "rpc_requests_limit": options.max_rpc_requests,
                "raw_bytes_used": raw_bytes_captured,
                "raw_bytes_limit": options.max_raw_bytes,
                "http_429_count": 0,
                "budget_exhausted": false,
                "stop_condition_met": "PREFLIGHT_PROBE_FAILED",
                "requested_start_block": null,
                "last_observed_head": null,
                "last_durable_block": null,
                "next_block": null,
                "pending_backlog_blocks": 0,
                "coverage_status": "CONNECTIVITY_ONLY"
            });

            let replay_val = serde_json::json!({
                "validation_status": "EMPTY",
                "segments_validated": 0,
                "records_validated": 0,
                "hashes_verified": true,
                "sequences_monotonic": true,
                "errors": []
            });

            let sample_idx = serde_json::json!({
                "run_id": run_id,
                "sample_count": 0,
                "samples": []
            });

            let acceptance_md = format!(
                "BLOCKED_ACCESS: PREFLIGHT_PROBE_FAILED\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: BLOCKED_ACCESS\n- **Coverage Status**: `CONNECTIVITY_ONLY`\n- **Stop Reason**: PREFLIGHT_PROBE_FAILED\n- **Config Hash**: `{config_hash}`\n- **Details**: `{err_msg}`\n- **Requested Start Block**: `null`\n- **Last Observed Head**: `null`\n- **Last Durable Block**: `null`\n- **Next Block**: `null`\n- **Pending Backlog Blocks**: `0`\n",
                run_id = run_id,
                config_hash = config_hash,
                err_msg = err_msg
            );

            write_report_files(
                &run_report_dir,
                &manifest_json,
                &capabilities_json,
                &summary_json,
                &segments_json,
                &gaps_events,
                &budget_json,
                &replay_val,
                &sample_idx,
                &acceptance_md,
            )
            .await?;

            return Ok(CaptureReport {
                run_id,
                status: "BLOCKED_ACCESS".into(),
                stop_reason: "PREFLIGHT_PROBE_FAILED".into(),
                records_captured: 0,
                bytes_captured: raw_bytes_captured,
                segments_created: 0,
                report_dir: run_report_dir,
                message: err_msg,
            });
        }
    };

    let chain_id_bytes = preflight_env.bytes.clone();
    let val = match preflight_env.parsed_result {
        Ok(v) => v,
        Err(e) => {
            let finished_utc = iso8601_utc();
            let elapsed_secs = start_instant.elapsed().as_secs();
            let err_msg = format!("Preflight identity probe returned error: {:?}", e);

            let capabilities_json = serde_json::json!({
                "probed_at_utc": started_utc,
                "profile": cfg.profile,
                "providers": [{
                    "id": p.id,
                    "account": p.quota_id,
                    "kind": p.kind,
                    "allowed_host": p.allowed_host,
                    "endpoint_env": p.endpoint_env,
                    "status": "FAILED",
                    "verified_chain_id": null,
                    "capabilities": {
                        "eth_chainId": "FAILED",
                        "eth_blockNumber": "NOT_RUN",
                        "eth_getBlockByHash": "NOT_RUN",
                        "eth_getLogs": "NOT_RUN"
                    },
                    "failure_reason": err_msg
                }]
            });

            let manifest_json = serde_json::json!({
                "run_id": run_id,
                "profile": cfg.profile,
                "chain_id": cfg.chain_id,
                "boot_id": boot_id,
                "started_utc": started_utc,
                "finished_utc": finished_utc,
                "duration_secs": elapsed_secs,
                "status": "BLOCKED_ACCESS",
                "coverage_status": "CONNECTIVITY_ONLY",
                "stop_reason": "PREFLIGHT_PROBE_FAILED",
                "config_hash": config_hash,
                "allow_network": options.allow_network,
                "segments_count": 0,
                "total_records": 0,
                "total_bytes": raw_bytes_captured,
                "requested_start_block": null,
                "last_observed_head": null,
                "last_durable_block": null,
                "next_block": null,
                "pending_backlog_blocks": 0,
                "market_ready": false,
                "live_pnl": null
            });

            let summary_json = serde_json::json!({
                "run_id": run_id,
                "status": "BLOCKED_ACCESS",
                "coverage_status": "CONNECTIVITY_ONLY",
                "stop_reason": "PREFLIGHT_PROBE_FAILED",
                "records_captured": 0,
                "bytes_captured": raw_bytes_captured,
                "segments_created": 0,
                "start_block": null,
                "end_block": null,
                "requested_start_block": null,
                "last_observed_head": null,
                "last_durable_block": null,
                "next_block": null,
                "pending_backlog_blocks": 0,
                "rpc_requests_count": rpc_requests_count,
                "http_429_count": 0,
                "market_ready": false,
                "live_pnl": null,
                "message": format!("BLOCKED_ACCESS: {}", err_msg)
            });

            let segments_json = serde_json::json!({
                "run_id": run_id,
                "segments": []
            });

            let budget_json = serde_json::json!({
                "duration_secs_used": elapsed_secs,
                "duration_secs_limit": options.duration_secs,
                "rpc_requests_used": rpc_requests_count,
                "rpc_requests_limit": options.max_rpc_requests,
                "raw_bytes_used": raw_bytes_captured,
                "raw_bytes_limit": options.max_raw_bytes,
                "http_429_count": 0,
                "budget_exhausted": false,
                "stop_condition_met": "PREFLIGHT_PROBE_FAILED",
                "requested_start_block": null,
                "last_observed_head": null,
                "last_durable_block": null,
                "next_block": null,
                "pending_backlog_blocks": 0,
                "coverage_status": "CONNECTIVITY_ONLY"
            });

            let replay_val = serde_json::json!({
                "validation_status": "EMPTY",
                "segments_validated": 0,
                "records_validated": 0,
                "hashes_verified": true,
                "sequences_monotonic": true,
                "errors": []
            });

            let sample_idx = serde_json::json!({
                "run_id": run_id,
                "sample_count": 0,
                "samples": []
            });

            let acceptance_md = format!(
                "BLOCKED_ACCESS: PREFLIGHT_PROBE_FAILED\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: BLOCKED_ACCESS\n- **Coverage Status**: `CONNECTIVITY_ONLY`\n- **Stop Reason**: PREFLIGHT_PROBE_FAILED\n- **Config Hash**: `{config_hash}`\n- **Details**: `{err_msg}`\n- **Requested Start Block**: `null`\n- **Last Observed Head**: `null`\n- **Last Durable Block**: `null`\n- **Next Block**: `null`\n- **Pending Backlog Blocks**: `0`\n",
                run_id = run_id,
                config_hash = config_hash,
                err_msg = err_msg
            );

            write_report_files(
                &run_report_dir,
                &manifest_json,
                &capabilities_json,
                &summary_json,
                &segments_json,
                &gaps_events,
                &budget_json,
                &replay_val,
                &sample_idx,
                &acceptance_md,
            )
            .await?;

            return Ok(CaptureReport {
                run_id,
                status: "BLOCKED_ACCESS".into(),
                stop_reason: "PREFLIGHT_PROBE_FAILED".into(),
                records_captured: 0,
                bytes_captured: raw_bytes_captured,
                segments_created: 0,
                report_dir: run_report_dir,
                message: err_msg,
            });
        }
    };

    let chain_id_hex = val.as_str().unwrap_or("unknown");
    if chain_id_hex != "0x1237" {
        let finished_utc = iso8601_utc();
        let elapsed_secs = start_instant.elapsed().as_secs();
        let err_msg = format!(
            "Chain ID mismatch: expected 0x1237 (4663), observed {}",
            chain_id_hex
        );

        let capabilities_json = serde_json::json!({
            "probed_at_utc": started_utc,
            "profile": cfg.profile,
            "providers": [{
                "id": p.id,
                "account": p.quota_id,
                "kind": p.kind,
                "allowed_host": p.allowed_host,
                "endpoint_env": p.endpoint_env,
                "status": "FAILED",
                "verified_chain_id": chain_id_hex,
                "capabilities": {
                    "eth_chainId": "FAILED",
                    "eth_blockNumber": "NOT_RUN",
                    "eth_getBlockByHash": "NOT_RUN",
                    "eth_getLogs": "NOT_RUN"
                },
                "failure_reason": err_msg
            }]
        });

        let manifest_json = serde_json::json!({
            "run_id": run_id,
            "profile": cfg.profile,
            "chain_id": cfg.chain_id,
            "boot_id": boot_id,
            "started_utc": started_utc,
            "finished_utc": finished_utc,
            "duration_secs": elapsed_secs,
            "status": "BLOCKED_ACCESS",
            "coverage_status": "CONNECTIVITY_ONLY",
            "stop_reason": "WRONG_CHAIN_ID",
            "config_hash": config_hash,
            "allow_network": options.allow_network,
            "segments_count": 0,
            "total_records": 0,
            "total_bytes": chain_id_bytes.len(),
            "requested_start_block": null,
            "last_observed_head": null,
            "last_durable_block": null,
            "next_block": null,
            "pending_backlog_blocks": 0,
            "market_ready": false,
            "live_pnl": null
        });

        let summary_json = serde_json::json!({
            "run_id": run_id,
            "status": "BLOCKED_ACCESS",
            "coverage_status": "CONNECTIVITY_ONLY",
            "stop_reason": "WRONG_CHAIN_ID",
            "records_captured": 0,
            "bytes_captured": chain_id_bytes.len(),
            "segments_created": 0,
            "start_block": null,
            "end_block": null,
            "requested_start_block": null,
            "last_observed_head": null,
            "last_durable_block": null,
            "next_block": null,
            "pending_backlog_blocks": 0,
            "rpc_requests_count": 1,
            "http_429_count": 0,
            "market_ready": false,
            "live_pnl": null,
            "message": format!("BLOCKED_ACCESS: {}", err_msg)
        });

        let segments_json = serde_json::json!({
            "run_id": run_id,
            "segments": []
        });

        let budget_json = serde_json::json!({
            "duration_secs_used": elapsed_secs,
            "duration_secs_limit": options.duration_secs,
            "rpc_requests_used": 1,
            "rpc_requests_limit": options.max_rpc_requests,
            "raw_bytes_used": chain_id_bytes.len(),
            "raw_bytes_limit": options.max_raw_bytes,
            "http_429_count": 0,
            "budget_exhausted": false,
            "stop_condition_met": "WRONG_CHAIN_ID",
            "requested_start_block": null,
            "last_observed_head": null,
            "last_durable_block": null,
            "next_block": null,
            "pending_backlog_blocks": 0,
            "coverage_status": "CONNECTIVITY_ONLY"
        });

        let replay_val = serde_json::json!({
            "validation_status": "EMPTY",
            "segments_validated": 0,
            "records_validated": 0,
            "hashes_verified": true,
            "sequences_monotonic": true,
            "errors": []
        });

        let sample_idx = serde_json::json!({
            "run_id": run_id,
            "sample_count": 0,
            "samples": []
        });

        let acceptance_md = format!(
            "BLOCKED_ACCESS: WRONG_CHAIN_ID\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: BLOCKED_ACCESS\n- **Coverage Status**: `CONNECTIVITY_ONLY`\n- **Stop Reason**: WRONG_CHAIN_ID\n- **Config Hash**: `{config_hash}`\n- **Observed Chain ID**: `{chain_id_hex}`\n- **Requested Start Block**: `null`\n- **Last Observed Head**: `null`\n- **Last Durable Block**: `null`\n- **Next Block**: `null`\n- **Pending Backlog Blocks**: `0`\n",
            run_id = run_id,
            config_hash = config_hash,
            chain_id_hex = chain_id_hex
        );

        write_report_files(
            &run_report_dir,
            &manifest_json,
            &capabilities_json,
            &summary_json,
            &segments_json,
            &gaps_events,
            &budget_json,
            &replay_val,
            &sample_idx,
            &acceptance_md,
        )
        .await?;

        return Ok(CaptureReport {
            run_id,
            status: "BLOCKED_ACCESS".into(),
            stop_reason: "WRONG_CHAIN_ID".into(),
            records_captured: 0,
            bytes_captured: chain_id_bytes.len(),
            segments_created: 0,
            report_dir: run_report_dir,
            message: err_msg,
        });
    }

    // Preflight succeeded! Initialize SegmentManager in data/raw_capture/<run_id>
    let raw_capture_dir = PathBuf::from("data/raw_capture").join(&run_id);
    let mut segment_mgr = SegmentManager::new(raw_capture_dir, options.resume_from_manifest)?;

    let mut local_seq = if options.resume_from_manifest {
        segment_mgr
            .sealed_segments()
            .iter()
            .map(|s| s.record_count)
            .sum::<u64>()
            + 1
    } else {
        1u64
    };
    let mut start_block: Option<u64> = None;
    let mut end_block: Option<u64> = None;

    // Record preflight response
    let chain_id_hash = format!("0x{}", hex::encode(Sha256::digest(&chain_id_bytes)));
    let initial_rec = RawRecord {
        run_id: run_id.clone(),
        source_id: p.id.clone(),
        connection_id: format!("{}-conn-1", p.id),
        boot_id: boot_id.clone(),
        local_record_seq: local_seq,
        received_utc: started_utc.clone(),
        received_monotonic_ns: monotonic_ns(),
        payload_type: "eth_chainId".to_string(),
        byte_length: chain_id_bytes.len(),
        payload_hash: chain_id_hash,
        segment_id: format!("segment_{:06}", segment_mgr.sealed_segments().len()),
        offset: 0,
        parse_status: "SUCCESS".to_string(),
        payload_json: serde_json::from_slice(&chain_id_bytes).ok(),
        raw_body_base64: Some(base64_encode(&chain_id_bytes)),
        request_id: rpc_requests_count,
        method: "eth_chainId".to_string(),
        params_summary: "[]".to_string(),
        http_status: preflight_env.http_status,
        error_code: None,
    };
    let appended = segment_mgr.append_record(initial_rec)?;
    sample_index.push(serde_json::json!({
        "seq": appended.local_record_seq,
        "type": appended.payload_type,
        "bytes": appended.byte_length,
        "hash": appended.payload_hash,
        "segment": appended.segment_id,
        "offset": appended.offset
    }));

    let mut bn_attempts = 0usize;
    let mut bn_successes = 0usize;
    let mut logs_attempts = 0usize;
    let mut logs_successes = 0usize;
    let mut logs_failures = 0usize;
    let configured_start_block: Option<u64> = options.start_block.or_else(|| {
        std::env::var("ATS_START_BLOCK")
            .ok()
            .and_then(|s| s.parse::<u64>().ok())
    });
    let configured_end_block: Option<u64> = std::env::var("ATS_END_BLOCK")
        .ok()
        .and_then(|s| s.parse::<u64>().ok());
    let mut requested_start_block: Option<u64> = configured_start_block;
    let mut last_observed_head: Option<u64> = None;
    let mut last_durable_block: Option<u64> = None;
    let mut next_block: Option<u64> = configured_start_block;
    let mut stop_reason = "STOP_REASON_DURATION_REACHED";

    let topics_cfg = if let Some(ref tp) = options.topics_path {
        TopicsConfig::load_from_file(tp).ok()
    } else {
        let default_tp = Path::new("config/topics.toml");
        if default_tp.exists() {
            TopicsConfig::load_from_file(default_tp).ok()
        } else {
            None
        }
    };

    let (capture_addresses, capture_topics) = if let Some(ref tc) = topics_cfg {
        // Topic-based capture: unrestricted addresses
        (Vec::<String>::new(), tc.all_topics())
    } else {
        (
            PROVISIONAL_TOP_POOLS
                .iter()
                .map(|s| s.to_string())
                .collect(),
            SWAP_TOPICS.iter().map(|s| s.to_string()).collect(),
        )
    };

    let mut adaptive_window = AdaptiveWindow::new();
    let mut last_bn_poll_time: Option<Instant> = None;

    let p_primary = p.clone();
    let mut p = p;
    let p_sec = cfg
        .providers
        .iter()
        .find(|prov| prov.enabled && prov.id != p.id)
        .cloned();

    // Main capture loop
    while start_instant.elapsed().as_secs() < options.duration_secs {
        let should_poll_bn = last_observed_head.is_none()
            || last_bn_poll_time.is_none()
            || last_bn_poll_time
                .as_ref()
                .is_some_and(|t| t.elapsed() >= std::time::Duration::from_secs(30))
            || next_block.is_some_and(|nb| nb > last_observed_head.unwrap_or(0));

        let block_head = if should_poll_bn {
            if rpc_requests_count >= options.max_rpc_requests {
                stop_reason = "STOP_REASON_REQUEST_BUDGET_REACHED";
                break;
            }
            let remaining_bytes = options.max_raw_bytes.saturating_sub(raw_bytes_captured);
            if remaining_bytes == 0 {
                stop_reason = "STOP_REASON_BYTES_BUDGET_REACHED";
                break;
            }
            let bn_cap = std::cmp::min(cfg.safety.max_response_bytes, remaining_bytes);

            let is_official_rh_rpc = p.allowed_host == "rpc.mainnet.chain.robinhood.com";
            let mut min_interval = cfg
                .rates
                .iter()
                .find(|r| r.id == p.rate_id)
                .map(|r| r.minimum_interval_ms)
                .unwrap_or(1000);
            if is_official_rh_rpc {
                min_interval = std::cmp::max(min_interval, 4000);
            }
            let throttle_dur = std::time::Duration::from_millis(min_interval);

            if let Some(last) = last_request_instant {
                if last.elapsed() < throttle_dur {
                    tokio::time::sleep(throttle_dur - last.elapsed()).await;
                }
            }
            last_request_instant = Some(Instant::now());

            let bn_cost = p
                .method_micro_units
                .get("eth_blockNumber")
                .copied()
                .unwrap_or(1);
            let bn_attempt = if let (Some(s), Some(q)) =
                (&store, cfg.quotas.iter().find(|q| q.id == p.quota_id))
            {
                match s
                    .reserve(q, &p.id, "eth_blockNumber", bn_cost, crate::wall_ms())
                    .await
                {
                    Ok(att) => Some(att),
                    Err(_) => {
                        stop_reason = "STOP_REASON_RESERVATION_FAILED";
                        break;
                    }
                }
            } else {
                None
            };

            // 1. Fetch block number
            let bn_req = ReadRequest::block_number();
            rpc_requests_count += 1;
            bn_attempts += 1;
            let bn_res =
                crate::transport::send_raw_envelope(&p, &bn_req, bn_cap, options.allow_network)
                    .await;

            if let (Some(s), Some(att_id)) = (&store, &bn_attempt) {
                let (is_ok, err_c, bytes_len) = match &bn_res {
                    Ok(env) => match &env.parsed_result {
                        Ok(val) => {
                            let is_valid = val
                                .as_str()
                                .and_then(|str_val| {
                                    u64::from_str_radix(str_val.trim_start_matches("0x"), 16).ok()
                                })
                                .is_some();
                            (
                                is_valid,
                                if is_valid {
                                    None
                                } else {
                                    Some("MISSING_BLOCK_NUMBER".to_string())
                                },
                                env.bytes.len(),
                            )
                        }
                        Err(e) => (false, Some(format!("{:?}", e)), env.bytes.len()),
                    },
                    Err(e) => (false, Some(format!("{:?}", e)), 0),
                };
                let _ = s.finish(att_id, is_ok, err_c.as_deref(), bytes_len).await;
            }

            match bn_res {
                Ok(env) => {
                    raw_bytes_captured += env.bytes.len();
                    local_seq += 1;
                    let bn_hash = format!("0x{}", hex::encode(Sha256::digest(&env.bytes)));

                    let (parse_status, err_code, b_opt) = match &env.parsed_result {
                        Ok(val) => {
                            let b = val.as_str().and_then(|s| {
                                u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()
                            });
                            if b.is_some() {
                                bn_successes += 1;
                                last_bn_poll_time = Some(Instant::now());
                                ("SUCCESS".to_string(), None, b)
                            } else {
                                (
                                    "RPC_ERROR".to_string(),
                                    Some("MISSING_BLOCK_NUMBER".to_string()),
                                    None,
                                )
                            }
                        }
                        Err(AtsError::Transport {
                            code,
                            retry_after_ms,
                        }) => {
                            if *code == "HTTP_429" {
                                http_429_count += 1;
                                gaps_events.push(serde_json::json!({
                                    "timestamp_utc": iso8601_utc(),
                                    "event_type": "HTTP_429_RATE_LIMIT",
                                    "retry_after_ms": retry_after_ms
                                }));
                                ("HTTP_ERROR".to_string(), Some("HTTP_429".to_string()), None)
                            } else if *code == "ACCESS_DENIED" {
                                gaps_events.push(serde_json::json!({
                                    "timestamp_utc": iso8601_utc(),
                                    "event_type": "ACCESS_DENIED"
                                }));
                                (
                                    "HTTP_ERROR".to_string(),
                                    Some("ACCESS_DENIED".to_string()),
                                    None,
                                )
                            } else if *code == "RPC_ERROR" {
                                ("RPC_ERROR".to_string(), Some("RPC_ERROR".to_string()), None)
                            } else {
                                ("HTTP_ERROR".to_string(), Some(code.to_string()), None)
                            }
                        }
                        Err(e) => ("HTTP_ERROR".to_string(), Some(format!("{:?}", e)), None),
                    };

                    let rec = RawRecord {
                        run_id: run_id.clone(),
                        source_id: p.id.clone(),
                        connection_id: format!("{}-conn-1", p.id),
                        boot_id: boot_id.clone(),
                        local_record_seq: local_seq,
                        received_utc: iso8601_utc(),
                        received_monotonic_ns: monotonic_ns(),
                        payload_type: "eth_blockNumber".to_string(),
                        byte_length: env.bytes.len(),
                        payload_hash: bn_hash,
                        segment_id: "".to_string(),
                        offset: 0,
                        parse_status,
                        payload_json: serde_json::from_slice(&env.bytes).ok(),
                        raw_body_base64: Some(base64_encode(&env.bytes)),
                        request_id: rpc_requests_count,
                        method: "eth_blockNumber".to_string(),
                        params_summary: "[]".to_string(),
                        http_status: env.http_status,
                        error_code: err_code.clone(),
                    };
                    let saved = segment_mgr.append_record(rec)?;
                    if sample_index.len() < 50 {
                        sample_index.push(serde_json::json!({
                            "seq": saved.local_record_seq,
                            "type": saved.payload_type,
                            "bytes": saved.byte_length,
                            "hash": saved.payload_hash,
                            "segment": saved.segment_id,
                            "offset": saved.offset
                        }));
                    }

                    if err_code.as_deref() == Some("ACCESS_DENIED") {
                        if p.id != p_primary.id {
                            gaps_events.push(serde_json::json!({
                                "timestamp_utc": iso8601_utc(),
                                "event_type": "SECONDARY_ACCESS_DENIED",
                                "details": format!("Provider {} returned ACCESS_DENIED on block_number; reverting to primary", p.id)
                            }));
                            p = p_primary.clone();
                            tokio::time::sleep(std::time::Duration::from_millis(5000)).await;
                            continue;
                        }
                        stop_reason = "ACCESS_DENIED";
                        break;
                    }
                    if let Err(AtsError::Transport {
                        code,
                        retry_after_ms,
                    }) = &env.parsed_result
                    {
                        if *code == "HTTP_429" {
                            let cooldown_dur = std::time::Duration::from_millis(*retry_after_ms);
                            if start_instant.elapsed() + cooldown_dur
                                >= std::time::Duration::from_secs(options.duration_secs)
                            {
                                stop_reason = "STOP_REASON_RATE_LIMIT_COOLDOWN_EXCEEDS_DURATION";
                                break;
                            } else {
                                tokio::time::sleep(cooldown_dur).await;
                            }
                        }
                    }

                    b_opt
                }
                Err(e) => {
                    gaps_events.push(serde_json::json!({
                        "timestamp_utc": iso8601_utc(),
                        "event_type": "CAPTURE_ERROR",
                        "details": format!("{:?}", e)
                    }));
                    None
                }
            }
        } else {
            last_observed_head
        };

        if let Some(b) = block_head {
            last_observed_head = Some(b);
            if start_block.is_none() {
                start_block = Some(configured_start_block.unwrap_or(b));
            }
            end_block = Some(b);

            if next_block.is_none() {
                let init_b = configured_start_block
                    .unwrap_or_else(|| b.saturating_sub(p.max_logs_blocks.saturating_sub(1)));
                next_block = Some(init_b);
                if requested_start_block.is_none() {
                    requested_start_block = Some(init_b);
                }
            }
            let curr_next = next_block.unwrap();
            if requested_start_block.is_none() {
                requested_start_block = Some(curr_next);
            }

            if let Some(target_end) = configured_end_block {
                if curr_next > target_end {
                    stop_reason = "STOP_REASON_TARGET_BLOCK_REACHED";
                    break;
                }
            }

            if curr_next <= b {
                let from_b = curr_next;
                let backlog = b.saturating_sub(curr_next);
                let window_span =
                    std::cmp::min(adaptive_window.current_window, std::cmp::max(1, backlog));
                let to_b = if let Some(target_end) = configured_end_block {
                    std::cmp::min(
                        target_end,
                        std::cmp::min(b, curr_next.saturating_add(window_span.saturating_sub(1))),
                    )
                } else {
                    std::cmp::min(b, curr_next.saturating_add(window_span.saturating_sub(1)))
                };
                let addresses = capture_addresses.clone();
                let topics = capture_topics.clone();

                // Throttling before logs request
                let is_official_rh_rpc = p.allowed_host == "rpc.mainnet.chain.robinhood.com";
                let mut min_interval = cfg
                    .rates
                    .iter()
                    .find(|r| r.id == p.rate_id)
                    .map(|r| r.minimum_interval_ms)
                    .unwrap_or(1000);
                if is_official_rh_rpc {
                    min_interval = std::cmp::max(min_interval, 4000);
                }
                let throttle_dur = std::time::Duration::from_millis(min_interval);

                if let Some(last) = last_request_instant {
                    if last.elapsed() < throttle_dur {
                        tokio::time::sleep(throttle_dur - last.elapsed()).await;
                    }
                }
                last_request_instant = Some(Instant::now());

                // Check budget before logs request
                if start_instant.elapsed().as_secs() >= options.duration_secs {
                    stop_reason = "STOP_REASON_DURATION_REACHED";
                    break;
                }
                if rpc_requests_count >= options.max_rpc_requests {
                    stop_reason = "STOP_REASON_REQUEST_BUDGET_REACHED";
                    break;
                }
                let rem_bytes = options.max_raw_bytes.saturating_sub(raw_bytes_captured);
                let headroom = if options.max_raw_bytes >= 8 * 1024 * 1024 {
                    4 * 1024 * 1024
                } else {
                    0
                };
                if rem_bytes <= headroom {
                    stop_reason = "STOP_REASON_BYTES_BUDGET_REACHED";
                    break;
                }
                let single_max = std::cmp::max(cfg.safety.max_response_bytes, 16 * 1024 * 1024);
                let logs_cap = std::cmp::min(single_max, rem_bytes);

                let logs_cost = p
                    .method_micro_units
                    .get("eth_getLogs")
                    .copied()
                    .unwrap_or(1);
                let logs_attempt = if let (Some(s), Some(q)) =
                    (&store, cfg.quotas.iter().find(|q| q.id == p.quota_id))
                {
                    match s
                        .reserve(q, &p.id, "eth_getLogs", logs_cost, crate::wall_ms())
                        .await
                    {
                        Ok(att) => Some(att),
                        Err(_) => {
                            stop_reason = "STOP_REASON_RESERVATION_FAILED";
                            break;
                        }
                    }
                } else {
                    None
                };

                let max_allowed_blocks =
                    std::cmp::max(adaptive_window.max_window, p.max_logs_blocks);
                if let Ok(l_req) = ReadRequest::logs_range_filtered(
                    from_b,
                    to_b,
                    &addresses,
                    &topics,
                    max_allowed_blocks,
                    false,
                ) {
                    logs_attempts += 1;
                    rpc_requests_count += 1;
                    let logs_res = crate::transport::send_raw_envelope(
                        &p,
                        &l_req,
                        logs_cap,
                        options.allow_network,
                    )
                    .await;

                    if let (Some(s), Some(att_id)) = (&store, &logs_attempt) {
                        let (is_ok, err_c, bytes_len) = match &logs_res {
                            Ok(env) => match &env.parsed_result {
                                Ok(val) => {
                                    let is_valid = val
                                        .as_array()
                                        .is_some_and(|arr| arr.iter().all(|item| item.is_object()));
                                    (
                                        is_valid,
                                        if is_valid {
                                            None
                                        } else {
                                            Some("NON_ARRAY_LOGS_RESULT".to_string())
                                        },
                                        env.bytes.len(),
                                    )
                                }
                                Err(e) => (false, Some(format!("{:?}", e)), env.bytes.len()),
                            },
                            Err(e) => (false, Some(format!("{:?}", e)), 0),
                        };
                        let _ = s.finish(att_id, is_ok, err_c.as_deref(), bytes_len).await;
                    }

                    match logs_res {
                        Ok(l_env) => {
                            raw_bytes_captured += l_env.bytes.len();
                            local_seq += 1;
                            let l_hash = format!("0x{}", hex::encode(Sha256::digest(&l_env.bytes)));

                            let (l_parse_status, l_err_code, is_success) = match &l_env
                                .parsed_result
                            {
                                Ok(val) => {
                                    let is_valid_array = val
                                        .as_array()
                                        .is_some_and(|arr| arr.iter().all(|item| item.is_object()));
                                    if is_valid_array {
                                        logs_successes += 1;
                                        ("SUCCESS".to_string(), None, true)
                                    } else {
                                        logs_failures += 1;
                                        (
                                            "INVALID_PAYLOAD_STRUCTURE".to_string(),
                                            Some("NON_ARRAY_LOGS_RESULT".to_string()),
                                            false,
                                        )
                                    }
                                }
                                Err(AtsError::Transport {
                                    code,
                                    retry_after_ms,
                                }) => {
                                    logs_failures += 1;
                                    if *code == "HTTP_429" {
                                        http_429_count += 1;
                                        gaps_events.push(serde_json::json!({
                                            "timestamp_utc": iso8601_utc(),
                                            "event_type": "HTTP_429_RATE_LIMIT",
                                            "retry_after_ms": retry_after_ms
                                        }));
                                        (
                                            "HTTP_ERROR".to_string(),
                                            Some("HTTP_429".to_string()),
                                            false,
                                        )
                                    } else if *code == "ACCESS_DENIED" {
                                        gaps_events.push(serde_json::json!({
                                            "timestamp_utc": iso8601_utc(),
                                            "event_type": "ACCESS_DENIED"
                                        }));
                                        (
                                            "HTTP_ERROR".to_string(),
                                            Some("ACCESS_DENIED".to_string()),
                                            false,
                                        )
                                    } else if *code == "RPC_ERROR" {
                                        (
                                            "RPC_ERROR".to_string(),
                                            Some("RPC_ERROR".to_string()),
                                            false,
                                        )
                                    } else {
                                        ("HTTP_ERROR".to_string(), Some(code.to_string()), false)
                                    }
                                }
                                Err(e) => {
                                    logs_failures += 1;
                                    ("HTTP_ERROR".to_string(), Some(format!("{:?}", e)), false)
                                }
                            };

                            let l_rec = RawRecord {
                                run_id: run_id.clone(),
                                source_id: p.id.clone(),
                                connection_id: format!("{}-conn-1", p.id),
                                boot_id: boot_id.clone(),
                                local_record_seq: local_seq,
                                received_utc: iso8601_utc(),
                                received_monotonic_ns: monotonic_ns(),
                                payload_type: "eth_getLogs".to_string(),
                                byte_length: l_env.bytes.len(),
                                payload_hash: l_hash,
                                segment_id: "".to_string(),
                                offset: 0,
                                parse_status: l_parse_status,
                                payload_json: serde_json::from_slice(&l_env.bytes).ok(),
                                raw_body_base64: Some(base64_encode(&l_env.bytes)),
                                request_id: rpc_requests_count,
                                method: "eth_getLogs".to_string(),
                                params_summary: format!(
                                    "[fromBlock=0x{:x}, toBlock=0x{:x}]",
                                    from_b, to_b
                                ),
                                http_status: l_env.http_status,
                                error_code: l_err_code.clone(),
                            };
                            let saved_log = segment_mgr.append_record(l_rec)?;
                            if sample_index.len() < 50 {
                                sample_index.push(serde_json::json!({
                                    "seq": saved_log.local_record_seq,
                                    "type": saved_log.payload_type,
                                    "bytes": saved_log.byte_length,
                                    "hash": saved_log.payload_hash,
                                    "segment": saved_log.segment_id,
                                    "offset": saved_log.offset
                                }));
                            }

                            if is_success {
                                last_durable_block = Some(to_b);
                                next_block = Some(to_b + 1);
                                adaptive_window.on_success(l_env.bytes.len());

                                if let Ok(ref val) = l_env.parsed_result {
                                    if let Some(arr) = val.as_array() {
                                        for item in arr {
                                            if let Some(log_id) = parse_log_identity(
                                                item,
                                                &saved_log.received_utc,
                                                saved_log.received_monotonic_ns,
                                            ) {
                                                if let Some(h) = last_observed_head {
                                                    if log_id.block_number > h {
                                                        last_observed_head =
                                                            Some(log_id.block_number);
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            } else {
                                adaptive_window.on_error();
                                if l_err_code.as_deref() == Some("ACCESS_DENIED") {
                                    if p.id != p_primary.id {
                                        gaps_events.push(serde_json::json!({
                                            "timestamp_utc": iso8601_utc(),
                                            "event_type": "SECONDARY_ACCESS_DENIED",
                                            "details": format!("Provider {} returned ACCESS_DENIED on logs; reverting to primary", p.id)
                                        }));
                                        p = p_primary.clone();
                                        tokio::time::sleep(std::time::Duration::from_millis(5000))
                                            .await;
                                        continue;
                                    }
                                    stop_reason = "ACCESS_DENIED";
                                    break;
                                }
                                if let Err(AtsError::Transport {
                                    code,
                                    retry_after_ms,
                                }) = &l_env.parsed_result
                                {
                                    if *code == "HTTP_429" {
                                        let cooldown_dur =
                                            std::time::Duration::from_millis(*retry_after_ms);
                                        if let Some(ref sec) = p_sec {
                                            if p.id != sec.id {
                                                if sec.id == "robinhood-rpc-secondary"
                                                    && curr_next < b.saturating_sub(60)
                                                {
                                                    gaps_events.push(serde_json::json!({
                                                        "timestamp_utc": iso8601_utc(),
                                                        "event_type": "FAILOVER_DEPTH_INSUFFICIENT",
                                                        "details": format!(
                                                            "Secondary provider {} cannot serve blocks older than 60 from head (target: {}, head: {})",
                                                            sec.id, curr_next, b
                                                        )
                                                    }));
                                                    if start_instant.elapsed() + cooldown_dur
                                                        >= std::time::Duration::from_secs(
                                                            options.duration_secs,
                                                        )
                                                    {
                                                        stop_reason = "STOP_REASON_RATE_LIMIT_COOLDOWN_EXCEEDS_DURATION";
                                                        break;
                                                    } else {
                                                        tokio::time::sleep(cooldown_dur).await;
                                                    }
                                                } else {
                                                    gaps_events.push(serde_json::json!({
                                                        "timestamp_utc": iso8601_utc(),
                                                        "event_type": "FAILOVER_SWITCH",
                                                        "details": format!(
                                                            "Switched provider from {} to {}",
                                                            p.id, sec.id
                                                        )
                                                    }));
                                                    p = sec.clone();
                                                }
                                            } else if start_instant.elapsed() + cooldown_dur
                                                >= std::time::Duration::from_secs(
                                                    options.duration_secs,
                                                )
                                            {
                                                stop_reason = "STOP_REASON_RATE_LIMIT_COOLDOWN_EXCEEDS_DURATION";
                                                break;
                                            } else {
                                                tokio::time::sleep(cooldown_dur).await;
                                            }
                                        } else if start_instant.elapsed() + cooldown_dur
                                            >= std::time::Duration::from_secs(options.duration_secs)
                                        {
                                            stop_reason =
                                                "STOP_REASON_RATE_LIMIT_COOLDOWN_EXCEEDS_DURATION";
                                            break;
                                        } else {
                                            tokio::time::sleep(cooldown_dur).await;
                                        }
                                    }
                                }
                            }
                        }
                        Err(e) => {
                            logs_failures += 1;
                            gaps_events.push(serde_json::json!({
                                "timestamp_utc": iso8601_utc(),
                                "event_type": "LOGS_TRANSPORT_ERROR",
                                "details": format!("{:?}", e)
                            }));
                            if let Some(ref sec) = p_sec {
                                if p.id != sec.id {
                                    if sec.id == "robinhood-rpc-secondary"
                                        && curr_next < b.saturating_sub(3600)
                                    {
                                        gaps_events.push(serde_json::json!({
                                            "timestamp_utc": iso8601_utc(),
                                            "event_type": "FAILOVER_DEPTH_INSUFFICIENT",
                                            "details": format!(
                                                "Secondary provider {} cannot serve blocks older than 3600 from head (target: {}, head: {})",
                                                sec.id, curr_next, b
                                            )
                                        }));
                                        p = p_primary.clone();
                                    } else {
                                        gaps_events.push(serde_json::json!({
                                            "timestamp_utc": iso8601_utc(),
                                            "event_type": "FAILOVER_SWITCH",
                                            "details": format!(
                                                "Switched provider from {} to {}",
                                                p.id, sec.id
                                            )
                                        }));
                                        p = sec.clone();
                                    }
                                } else {
                                    p = p_primary.clone();
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // Seal current segment
    segment_mgr.seal_current()?;

    // Perform offline replay validation of sealed segments
    let replay_val = validate_raw_segments(&segment_mgr.segment_paths())?;
    let replay_ok = replay_val.get("validation_status").and_then(|v| v.as_str()) == Some("PASSED");

    if requested_start_block.is_none() {
        requested_start_block = last_observed_head;
    }

    let pending_backlog_blocks: u64 = last_observed_head
        .unwrap_or(0)
        .saturating_sub(last_durable_block.unwrap_or(0));

    let coverage_status = if logs_successes == 0 {
        "CONNECTIVITY_ONLY"
    } else if pending_backlog_blocks == 0 && logs_failures == 0 {
        "COVERAGE_COMPLETED"
    } else {
        "PARTIAL_COVERAGE"
    };

    let final_status = if local_seq > 0 {
        if logs_successes > 0 && coverage_status == "COVERAGE_COMPLETED" && replay_ok {
            "CAPTURE_VERIFIED"
        } else if logs_successes > 0 {
            "PARTIAL_CAPTURE"
        } else {
            "CONNECTIVITY_ONLY"
        }
    } else {
        "NO_DATA"
    };

    let eth_block_number_cap = if bn_successes > 0 {
        "SUCCESS"
    } else if bn_attempts > 0 {
        "FAILED"
    } else {
        "NOT_RUN"
    };

    let eth_get_logs_cap = if logs_successes > 0 {
        "SUCCESS"
    } else if logs_attempts > 0 {
        "FAILED"
    } else {
        "NOT_RUN"
    };

    let finished_utc = iso8601_utc();
    let elapsed_secs = start_instant.elapsed().as_secs();

    let capabilities_json = serde_json::json!({
        "probed_at_utc": started_utc,
        "profile": cfg.profile,
        "providers": [{
            "id": p.id,
            "account": p.quota_id,
            "kind": p.kind,
            "allowed_host": p.allowed_host,
            "endpoint_env": p.endpoint_env,
            "status": "SUCCESS",
            "verified_chain_id": "0x1237",
            "capabilities": {
                "eth_chainId": "SUCCESS",
                "eth_blockNumber": eth_block_number_cap,
                "eth_getBlockByHash": "NOT_RUN",
                "eth_getLogs": eth_get_logs_cap
            }
        }]
    });

    let manifest_json = serde_json::json!({
        "run_id": run_id,
        "profile": cfg.profile,
        "chain_id": cfg.chain_id,
        "boot_id": boot_id,
        "started_utc": started_utc,
        "finished_utc": finished_utc,
        "duration_secs": elapsed_secs,
        "status": final_status,
        "coverage_status": coverage_status,
        "stop_reason": stop_reason,
        "config_hash": config_hash,
        "allow_network": options.allow_network,
        "segments_count": segment_mgr.segments().len(),
        "total_records": local_seq,
        "total_bytes": raw_bytes_captured,
        "requested_start_block": requested_start_block,
        "last_observed_head": last_observed_head,
        "last_durable_block": last_durable_block,
        "next_block": next_block,
        "pending_backlog_blocks": pending_backlog_blocks,
        "market_ready": false,
        "live_pnl": null
    });

    let summary_json = serde_json::json!({
        "run_id": run_id,
        "status": final_status,
        "coverage_status": coverage_status,
        "stop_reason": stop_reason,
        "records_captured": local_seq,
        "bytes_captured": raw_bytes_captured,
        "segments_created": segment_mgr.segments().len(),
        "start_block": start_block,
        "end_block": end_block,
        "requested_start_block": requested_start_block,
        "last_observed_head": last_observed_head,
        "last_durable_block": last_durable_block,
        "next_block": next_block,
        "pending_backlog_blocks": pending_backlog_blocks,
        "rpc_requests_count": rpc_requests_count,
        "http_429_count": http_429_count,
        "market_ready": false,
        "live_pnl": null,
        "message": format!("{}: {} records captured across {} segment(s)", final_status, local_seq, segment_mgr.segments().len())
    });

    let segments_json = serde_json::json!({
        "run_id": run_id,
        "segments": segment_mgr.segments()
    });

    let budget_json = serde_json::json!({
        "duration_secs_used": elapsed_secs,
        "duration_secs_limit": options.duration_secs,
        "rpc_requests_used": rpc_requests_count,
        "rpc_requests_limit": options.max_rpc_requests,
        "raw_bytes_used": raw_bytes_captured,
        "raw_bytes_limit": options.max_raw_bytes,
        "http_429_count": http_429_count,
        "budget_exhausted": stop_reason != "STOP_REASON_DURATION_REACHED",
        "stop_condition_met": stop_reason,
        "requested_start_block": requested_start_block,
        "last_observed_head": last_observed_head,
        "last_durable_block": last_durable_block,
        "next_block": next_block,
        "pending_backlog_blocks": pending_backlog_blocks,
        "coverage_status": coverage_status
    });

    let sample_idx = serde_json::json!({
        "run_id": run_id,
        "sample_count": sample_index.len(),
        "samples": sample_index
    });

    let acceptance_md = format!(
        "{final_status}\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: `{final_status}`\n- **Coverage Status**: `{coverage_status}`\n- **Stop Reason**: `{stop_reason}`\n- **Config Hash**: `{config_hash}`\n- **Total Records Captured**: `{records}`\n- **Total Bytes Captured**: `{bytes}`\n- **Segments Count**: `{segments}`\n- **Start Block**: `{start_b}`\n- **End Block**: `{end_b}`\n- **Requested Start Block**: `{req_start_b}`\n- **Last Observed Head**: `{last_head}`\n- **Last Durable Block**: `{last_durable}`\n- **Next Block**: `{next_b}`\n- **Pending Backlog Blocks**: `{backlog}`\n- **Replay Validation**: `{replay_status}`\n\n## 安全与经济边界声明\n\n- 本录制为纯只读载荷落盘；**未签名、未广播、无交易执行**。\n- `market_ready=false`，`live_pnl=null`。\n- 离线回放验证核验了载荷 SHA256 哈希与序号严格自增单调性。\n",
        final_status = final_status,
        coverage_status = coverage_status,
        run_id = run_id,
        stop_reason = stop_reason,
        config_hash = config_hash,
        records = local_seq,
        bytes = raw_bytes_captured,
        segments = segment_mgr.segments().len(),
        start_b = start_block
            .map(|b| b.to_string())
            .unwrap_or_else(|| "null".into()),
        end_b = end_block
            .map(|b| b.to_string())
            .unwrap_or_else(|| "null".into()),
        req_start_b = requested_start_block
            .map(|b| b.to_string())
            .unwrap_or_else(|| "null".into()),
        last_head = last_observed_head
            .map(|b| b.to_string())
            .unwrap_or_else(|| "null".into()),
        last_durable = last_durable_block
            .map(|b| b.to_string())
            .unwrap_or_else(|| "null".into()),
        next_b = next_block
            .map(|b| b.to_string())
            .unwrap_or_else(|| "null".into()),
        backlog = pending_backlog_blocks,
        replay_status = replay_val
            .get("validation_status")
            .and_then(|v| v.as_str())
            .unwrap_or("UNKNOWN")
    );

    write_report_files(
        &run_report_dir,
        &manifest_json,
        &capabilities_json,
        &summary_json,
        &segments_json,
        &gaps_events,
        &budget_json,
        &replay_val,
        &sample_idx,
        &acceptance_md,
    )
    .await?;

    Ok(CaptureReport {
        run_id,
        status: final_status.to_string(),
        stop_reason: stop_reason.to_string(),
        records_captured: local_seq,
        bytes_captured: raw_bytes_captured,
        segments_created: segment_mgr.segments().len(),
        report_dir: run_report_dir,
        message: format!("{}: {} records captured", final_status, local_seq),
    })
}

#[allow(clippy::too_many_arguments)]
async fn write_report_files(
    out_dir: &Path,
    manifest: &serde_json::Value,
    capabilities: &serde_json::Value,
    summary: &serde_json::Value,
    segments: &serde_json::Value,
    gaps: &[serde_json::Value],
    budget: &serde_json::Value,
    replay: &serde_json::Value,
    sample_index: &serde_json::Value,
    acceptance_md: &str,
) -> Result<()> {
    tokio::fs::create_dir_all(out_dir).await?;

    tokio::fs::write(
        out_dir.join("RUN_MANIFEST.json"),
        serde_json::to_string_pretty(manifest)?,
    )
    .await?;

    tokio::fs::write(
        out_dir.join("ENDPOINT_CAPABILITIES.json"),
        serde_json::to_string_pretty(capabilities)?,
    )
    .await?;

    tokio::fs::write(
        out_dir.join("CAPTURE_SUMMARY.json"),
        serde_json::to_string_pretty(summary)?,
    )
    .await?;

    tokio::fs::write(
        out_dir.join("RAW_SEGMENTS.json"),
        serde_json::to_string_pretty(segments)?,
    )
    .await?;

    let mut gaps_str = String::new();
    for g in gaps {
        gaps_str.push_str(&serde_json::to_string(g)?);
        gaps_str.push('\n');
    }
    tokio::fs::write(out_dir.join("GAPS_AND_RECONNECTS.jsonl"), gaps_str).await?;

    tokio::fs::write(
        out_dir.join("BUDGET_USAGE.json"),
        serde_json::to_string_pretty(budget)?,
    )
    .await?;

    tokio::fs::write(
        out_dir.join("REPLAY_VALIDATION.json"),
        serde_json::to_string_pretty(replay)?,
    )
    .await?;

    tokio::fs::write(
        out_dir.join("SAMPLE_INDEX.json"),
        serde_json::to_string_pretty(sample_index)?,
    )
    .await?;

    tokio::fs::write(out_dir.join("ACCEPTANCE_CN.md"), acceptance_md).await?;

    Ok(())
}
