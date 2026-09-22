use crate::{AtsError, Result, config::Config, request::ReadRequest};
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
}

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
    pub fn new(base_dir: PathBuf) -> Result<Self> {
        std::fs::create_dir_all(&base_dir)?;
        Ok(Self {
            base_dir,
            current_segment_idx: 0,
            current_file: None,
            current_segment_records: 0,
            current_segment_bytes: 0,
            sealed_segments: Vec::new(),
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
                .create(true)
                .append(true)
                .read(true)
                .open(&segment_path)?;
            self.current_file = Some(f);
            self.current_segment_bytes = segment_path.metadata()?.len() as usize;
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
        }
        Ok(())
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
        if has_files || run_report_dir.join("RUN_MANIFEST.json").exists() {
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
    let mut segment_mgr = SegmentManager::new(raw_capture_dir)?;

    let mut local_seq = 1u64;
    let mut start_block: Option<u64> = None;
    let mut end_block: Option<u64> = None;

    // Record preflight response as record sequence 1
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
        segment_id: "segment_000000".to_string(),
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
    let mut requested_start_block: Option<u64> = None;
    let mut last_observed_head: Option<u64> = None;
    let mut last_durable_block: Option<u64> = None;
    let mut next_block: Option<u64> = None;
    let mut stop_reason = "STOP_REASON_DURATION_REACHED";

    let min_interval = cfg
        .rates
        .iter()
        .find(|r| r.id == p.rate_id)
        .map(|r| r.minimum_interval_ms)
        .unwrap_or(1000);
    let throttle_dur = std::time::Duration::from_millis(min_interval);

    // Throttle after preflight
    if throttle_dur > std::time::Duration::ZERO {
        tokio::time::sleep(throttle_dur).await;
    }

    // Main capture loop
    while start_instant.elapsed().as_secs() < options.duration_secs {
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

        // 1. Fetch block number
        let bn_req = ReadRequest::block_number();
        rpc_requests_count += 1;
        bn_attempts += 1;
        let bn_res =
            crate::transport::send_raw_envelope(&p, &bn_req, bn_cap, options.allow_network).await;

        let block_head = match bn_res {
            Ok(env) => {
                raw_bytes_captured += env.bytes.len();
                local_seq += 1;
                let bn_hash = format!("0x{}", hex::encode(Sha256::digest(&env.bytes)));

                let (parse_status, err_code, b_opt) = match &env.parsed_result {
                    Ok(val) => {
                        let b = val
                            .as_str()
                            .and_then(|s| u64::from_str_radix(s.trim_start_matches("0x"), 16).ok());
                        if b.is_some() {
                            bn_successes += 1;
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
        };

        if let Some(b) = block_head {
            last_observed_head = Some(b);
            if start_block.is_none() {
                start_block = Some(b);
            }
            end_block = Some(b);

            if next_block.is_none() {
                let init_b = b.saturating_sub(p.max_logs_blocks.saturating_sub(1));
                next_block = Some(init_b);
                if requested_start_block.is_none() {
                    requested_start_block = Some(init_b);
                }
            }
            let curr_next = next_block.unwrap();
            if requested_start_block.is_none() {
                requested_start_block = Some(curr_next);
            }

            if curr_next <= b {
                let to_b = std::cmp::min(
                    b,
                    curr_next.saturating_add(p.max_logs_blocks.saturating_sub(1)),
                );
                let from_b = curr_next;

                // Throttle between requests
                if throttle_dur > std::time::Duration::ZERO {
                    tokio::time::sleep(throttle_dur).await;
                }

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
                if rem_bytes == 0 {
                    stop_reason = "STOP_REASON_BYTES_BUDGET_REACHED";
                    break;
                }
                let logs_cap = std::cmp::min(cfg.safety.max_response_bytes, rem_bytes);

                if let Ok(l_req) =
                    ReadRequest::logs_range(from_b, to_b, None, &[], p.max_logs_blocks, false)
                {
                    logs_attempts += 1;
                    rpc_requests_count += 1;
                    let logs_res = crate::transport::send_raw_envelope(
                        &p,
                        &l_req,
                        logs_cap,
                        options.allow_network,
                    )
                    .await;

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
                            } else {
                                if l_err_code.as_deref() == Some("ACCESS_DENIED") {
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
                                        if start_instant.elapsed() + cooldown_dur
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
                        }
                    }
                }
            }
        }

        if throttle_dur > std::time::Duration::ZERO {
            tokio::time::sleep(throttle_dur).await;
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
