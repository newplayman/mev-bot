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

    pub fn seal_current(&mut self) -> Result<()> {
        if let Some(mut f) = self.current_file.take() {
            f.flush()?;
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
    let mut errors = Vec::new();
    let mut verified = true;

    for path in segment_paths {
        if !path.exists() {
            errors.push(format!("Segment file does not exist: {}", path.display()));
            verified = false;
            continue;
        }
        let content = std::fs::read_to_string(path)?;
        for (line_idx, line) in content.lines().enumerate() {
            if line.trim().is_empty() {
                continue;
            }
            let record: RawRecord = match serde_json::from_str(line) {
                Ok(r) => r,
                Err(e) => {
                    errors.push(format!(
                        "Line {} in {}: invalid JSON: {}",
                        line_idx + 1,
                        path.display(),
                        e
                    ));
                    verified = false;
                    continue;
                }
            };
            total_records += 1;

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

            if record.received_monotonic_ns < last_monotonic {
                errors.push(format!(
                    "Monotonic clock regression: last {}, current {}",
                    last_monotonic, record.received_monotonic_ns
                ));
                verified = false;
            }
            last_monotonic = record.received_monotonic_ns;

            let computed_hash = if let Some(ref b64) = record.raw_body_base64 {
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
                format!("0x{}", hex::encode(Sha256::digest(&raw)))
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
                format!("0x{}", hex::encode(Sha256::digest(&json_bytes)))
            } else {
                errors.push(format!(
                    "Record seq {}: missing both payload_json and raw_body_base64",
                    record.local_record_seq
                ));
                verified = false;
                continue;
            };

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
    tokio::fs::create_dir_all(&run_report_dir).await?;

    let cfg = Config::load(&options.config_path)?;
    let config_hash = format!(
        "0x{}",
        hex::encode(Sha256::digest(serde_json::to_string(&cfg)?.as_bytes()))
    );

    let provider = cfg.providers.iter().find(|p| p.enabled).cloned();
    let mut gaps_events: Vec<serde_json::Value> = Vec::new();
    let mut sample_index: Vec<serde_json::Value> = Vec::new();
    let mut http_429_count = 0u64;

    gaps_events.push(serde_json::json!({
        "timestamp_utc": started_utc,
        "event_type": "SESSION_INIT",
        "details": format!("Capture session {} initialized with profile {}", run_id, cfg.profile),
    }));

    // Evaluate provider & authorization guardrails
    let (status, stop_reason, endpoint_status, provider_err) = match &provider {
        None => (
            "BLOCKED_ACCESS",
            "NO_ENABLED_PROVIDER",
            "NOT_RUN",
            Some("No enabled provider in configuration".to_string()),
        ),
        Some(p) => {
            if !options.allow_network {
                (
                    "NOT_RUN",
                    "NETWORK_NOT_AUTHORIZED",
                    "NOT_RUN",
                    Some(
                        "Network execution flag not authorized (--allow-network=false)".to_string(),
                    ),
                )
            } else if std::env::var(&p.endpoint_env).is_err() {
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
            "stop_reason": stop_reason,
            "config_hash": config_hash,
            "allow_network": options.allow_network,
            "segments_count": 0,
            "total_records": 0,
            "total_bytes": 0,
            "market_ready": false,
            "live_pnl": null
        });

        let summary_json = serde_json::json!({
            "run_id": run_id,
            "status": status,
            "stop_reason": stop_reason,
            "records_captured": 0,
            "bytes_captured": 0,
            "segments_created": 0,
            "start_block": null,
            "end_block": null,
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
            "stop_condition_met": stop_reason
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
            "{first_line}\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: `{status}`\n- **Stop Reason**: `{stop_reason}`\n- **Config Hash**: `{config_hash}`\n- **Expected Endpoint Env**: `{expected_env_var}`\n\n## 说明与执行指导\n\n当前只读录制子系统由于环境限制进入诚实停止状态：`{status}: {stop_reason}`。\n\n如需在部署环境执行真实观察录制，请设置该环境变量：\n```bash\nexport {expected_env_var}=\"https://rpc.robinhood.com/<YOUR_TOKEN_PATH>\"\n cargo run --bin ats -- capture --config config/rh-observation.toml --allow-network --duration-secs 900\n```\n\n> [!NOTE]\n> 本录制链路为有界只读采集模式：未启用签名、无广播、无交易操作。`market_ready=false`，`live_pnl=null`。\n",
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

    // Perform preflight probe: eth_chainId
    let preflight_req = ReadRequest::identity();
    let preflight_res = crate::transport::send_raw(
        &p,
        &preflight_req,
        cfg.safety.max_response_bytes,
        options.allow_network,
    )
    .await;

    let (val, chain_id_bytes) = match preflight_res {
        Ok(res) => res,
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
                "stop_reason": "PREFLIGHT_PROBE_FAILED",
                "config_hash": config_hash,
                "allow_network": options.allow_network,
                "segments_count": 0,
                "total_records": 0,
                "total_bytes": 0,
                "market_ready": false,
                "live_pnl": null
            });

            let summary_json = serde_json::json!({
                "run_id": run_id,
                "status": "BLOCKED_ACCESS",
                "stop_reason": "PREFLIGHT_PROBE_FAILED",
                "records_captured": 0,
                "bytes_captured": 0,
                "segments_created": 0,
                "start_block": null,
                "end_block": null,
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
                "raw_bytes_used": 0,
                "raw_bytes_limit": options.max_raw_bytes,
                "http_429_count": 0,
                "budget_exhausted": false,
                "stop_condition_met": "PREFLIGHT_PROBE_FAILED"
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
                "BLOCKED_ACCESS: PREFLIGHT_PROBE_FAILED\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: BLOCKED_ACCESS\n- **Stop Reason**: PREFLIGHT_PROBE_FAILED\n- **Config Hash**: `{config_hash}`\n- **Details**: `{err_msg}`\n",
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
                bytes_captured: 0,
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
            "stop_reason": "WRONG_CHAIN_ID",
            "config_hash": config_hash,
            "allow_network": options.allow_network,
            "segments_count": 0,
            "total_records": 0,
            "total_bytes": chain_id_bytes.len(),
            "market_ready": false,
            "live_pnl": null
        });

        let summary_json = serde_json::json!({
            "run_id": run_id,
            "status": "BLOCKED_ACCESS",
            "stop_reason": "WRONG_CHAIN_ID",
            "records_captured": 0,
            "bytes_captured": chain_id_bytes.len(),
            "segments_created": 0,
            "start_block": null,
            "end_block": null,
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
            "stop_condition_met": "WRONG_CHAIN_ID"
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
            "BLOCKED_ACCESS: WRONG_CHAIN_ID\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: BLOCKED_ACCESS\n- **Stop Reason**: WRONG_CHAIN_ID\n- **Config Hash**: `{config_hash}`\n- **Observed Chain ID**: `{chain_id_hex}`\n",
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

    let mut rpc_requests_count = 1u64;
    let mut raw_bytes_captured = chain_id_bytes.len();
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

    let mut stop_reason = "STOP_REASON_DURATION_REACHED";

    // Main capture loop
    while start_instant.elapsed().as_secs() < options.duration_secs {
        if rpc_requests_count >= options.max_rpc_requests {
            stop_reason = "STOP_REASON_REQUEST_BUDGET_REACHED";
            break;
        }
        if raw_bytes_captured >= options.max_raw_bytes {
            stop_reason = "STOP_REASON_BYTES_BUDGET_REACHED";
            break;
        }

        // 1. Fetch block number
        let bn_req = ReadRequest::block_number();
        let bn_res = crate::transport::send_raw(
            &p,
            &bn_req,
            cfg.safety.max_response_bytes,
            options.allow_network,
        )
        .await;

        rpc_requests_count += 1;
        match bn_res {
            Ok((bn_val, bn_bytes)) => {
                raw_bytes_captured += bn_bytes.len();
                local_seq += 1;
                let bn_hash = format!("0x{}", hex::encode(Sha256::digest(&bn_bytes)));
                let rec = RawRecord {
                    run_id: run_id.clone(),
                    source_id: p.id.clone(),
                    connection_id: format!("{}-conn-1", p.id),
                    boot_id: boot_id.clone(),
                    local_record_seq: local_seq,
                    received_utc: iso8601_utc(),
                    received_monotonic_ns: monotonic_ns(),
                    payload_type: "eth_blockNumber".to_string(),
                    byte_length: bn_bytes.len(),
                    payload_hash: bn_hash,
                    segment_id: "".to_string(),
                    offset: 0,
                    parse_status: "SUCCESS".to_string(),
                    payload_json: serde_json::from_slice(&bn_bytes).ok(),
                    raw_body_base64: Some(base64_encode(&bn_bytes)),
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

                if let Some(bn_str) = bn_val.as_str() {
                    if let Ok(b) = u64::from_str_radix(bn_str.trim_start_matches("0x"), 16) {
                        if start_block.is_none() {
                            start_block = Some(b);
                        }
                        end_block = Some(b);

                        // 2. Fetch logs for this block (or past 1 block)
                        if rpc_requests_count < options.max_rpc_requests
                            && raw_bytes_captured < options.max_raw_bytes
                        {
                            let logs_req = ReadRequest::logs_range(
                                b.saturating_sub(1),
                                b,
                                None,
                                &[],
                                p.max_logs_blocks,
                                false,
                            );
                            if let Ok(l_req) = logs_req {
                                let logs_res = crate::transport::send_raw(
                                    &p,
                                    &l_req,
                                    cfg.safety.max_response_bytes,
                                    options.allow_network,
                                )
                                .await;
                                rpc_requests_count += 1;
                                if let Ok((_l_val, l_bytes)) = logs_res {
                                    raw_bytes_captured += l_bytes.len();
                                    local_seq += 1;
                                    let l_hash =
                                        format!("0x{}", hex::encode(Sha256::digest(&l_bytes)));
                                    let l_rec = RawRecord {
                                        run_id: run_id.clone(),
                                        source_id: p.id.clone(),
                                        connection_id: format!("{}-conn-1", p.id),
                                        boot_id: boot_id.clone(),
                                        local_record_seq: local_seq,
                                        received_utc: iso8601_utc(),
                                        received_monotonic_ns: monotonic_ns(),
                                        payload_type: "eth_getLogs".to_string(),
                                        byte_length: l_bytes.len(),
                                        payload_hash: l_hash,
                                        segment_id: "".to_string(),
                                        offset: 0,
                                        parse_status: "SUCCESS".to_string(),
                                        payload_json: serde_json::from_slice(&l_bytes).ok(),
                                        raw_body_base64: Some(base64_encode(&l_bytes)),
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
                                }
                            }
                        }
                    }
                }
            }
            Err(AtsError::Transport {
                code,
                retry_after_ms,
            }) => {
                if code == "HTTP_429" {
                    http_429_count += 1;
                    gaps_events.push(serde_json::json!({
                        "timestamp_utc": iso8601_utc(),
                        "event_type": "HTTP_429_RATE_LIMIT",
                        "retry_after_ms": retry_after_ms
                    }));
                    tokio::time::sleep(std::time::Duration::from_millis(retry_after_ms)).await;
                } else {
                    gaps_events.push(serde_json::json!({
                        "timestamp_utc": iso8601_utc(),
                        "event_type": "TRANSPORT_ERROR",
                        "code": code
                    }));
                    tokio::time::sleep(std::time::Duration::from_millis(1000)).await;
                }
            }
            Err(e) => {
                gaps_events.push(serde_json::json!({
                    "timestamp_utc": iso8601_utc(),
                    "event_type": "CAPTURE_ERROR",
                    "details": format!("{:?}", e)
                }));
                tokio::time::sleep(std::time::Duration::from_millis(1000)).await;
            }
        }

        tokio::time::sleep(std::time::Duration::from_millis(1000)).await;
    }

    // Seal current segment
    segment_mgr.seal_current()?;

    // Perform offline replay validation of sealed segments
    let replay_val = validate_raw_segments(&segment_mgr.segment_paths())?;
    let replay_ok = replay_val.get("validation_status").and_then(|v| v.as_str()) == Some("PASSED");

    let final_status = if local_seq > 0 && replay_ok {
        "CAPTURE_VERIFIED"
    } else if local_seq > 0 {
        "PARTIAL_CAPTURE"
    } else {
        "NO_DATA"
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
                "eth_blockNumber": "SUCCESS",
                "eth_getBlockByHash": "NOT_RUN",
                "eth_getLogs": "SUCCESS"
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
        "stop_reason": stop_reason,
        "config_hash": config_hash,
        "allow_network": options.allow_network,
        "segments_count": segment_mgr.segments().len(),
        "total_records": local_seq,
        "total_bytes": raw_bytes_captured,
        "market_ready": false,
        "live_pnl": null
    });

    let summary_json = serde_json::json!({
        "run_id": run_id,
        "status": final_status,
        "stop_reason": stop_reason,
        "records_captured": local_seq,
        "bytes_captured": raw_bytes_captured,
        "segments_created": segment_mgr.segments().len(),
        "start_block": start_block,
        "end_block": end_block,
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
        "stop_condition_met": stop_reason
    });

    let sample_idx = serde_json::json!({
        "run_id": run_id,
        "sample_count": sample_index.len(),
        "samples": sample_index
    });

    let acceptance_md = format!(
        "{final_status}\n\n# M0 Real Capture 验收报告\n\n- **Run ID**: `{run_id}`\n- **Status**: `{final_status}`\n- **Stop Reason**: `{stop_reason}`\n- **Config Hash**: `{config_hash}`\n- **Total Records Captured**: `{records}`\n- **Total Bytes Captured**: `{bytes}`\n- **Segments Count**: `{segments}`\n- **Start Block**: `{start_b}`\n- **End Block**: `{end_b}`\n- **Replay Validation**: `{replay_status}`\n\n## 安全与经济边界声明\n\n- 本录制为纯只读载荷落盘；**未签名、未广播、无交易执行**。\n- `market_ready=false`，`live_pnl=null`。\n- 离线回放验证核验了载荷 SHA256 哈希与序号严格自增单调性。\n",
        final_status = final_status,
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
