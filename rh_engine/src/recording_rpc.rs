use flate2::write::GzEncoder;
use flate2::Compression;
use rh_replay::rpc::{RpcClient, RpcError, TapeRecord};
use serde_json::Value;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

pub struct RecordingRpc<R: RpcClient, W: Write> {
    pub inner: R,
    writer: W,
    pub seq: u64,
    unflushed_records: usize,
    flush_interval_records: usize,
    flush_interval_duration: Duration,
    last_flush: Instant,
}

impl<R: RpcClient> RecordingRpc<R, GzEncoder<BufWriter<File>>> {
    pub fn from_path(
        inner: R,
        path: impl AsRef<Path>,
        flush_interval_records: usize,
        flush_interval_duration: Duration,
    ) -> std::io::Result<Self> {
        let file = File::create(path)?;
        let buf = BufWriter::with_capacity(64 * 1024, file);
        let encoder = GzEncoder::new(buf, Compression::default());
        Ok(Self::new(
            inner,
            encoder,
            flush_interval_records,
            flush_interval_duration,
        ))
    }
}

impl<R: RpcClient, W: Write> RecordingRpc<R, W> {
    pub fn new(
        inner: R,
        writer: W,
        flush_interval_records: usize,
        flush_interval_duration: Duration,
    ) -> Self {
        Self {
            inner,
            writer,
            seq: 0,
            unflushed_records: 0,
            flush_interval_records,
            flush_interval_duration,
            last_flush: Instant::now(),
        }
    }

    pub fn flush(&mut self) -> std::io::Result<()> {
        self.writer.flush()?;
        self.unflushed_records = 0;
        self.last_flush = Instant::now();
        Ok(())
    }

    pub fn into_inner(mut self) -> (R, W) {
        let _ = self.flush();
        (self.inner, self.writer)
    }
}

impl<R: RpcClient, W: Write> RpcClient for RecordingRpc<R, W> {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        let call_res = self.inner.call_raw(method, params);
        self.seq += 1;

        let (result_val, error_val, response_val, transport_error_val) = match &call_res {
            Ok((Some(res_str), None)) => {
                let res = Value::String(res_str.clone());
                (
                    Some(res.clone()),
                    None,
                    Some(serde_json::json!({ "result": res })),
                    None,
                )
            }
            Ok((None, None)) => {
                let res = Value::String("0x".to_string());
                (
                    Some(res.clone()),
                    None,
                    Some(serde_json::json!({ "result": res })),
                    None,
                )
            }
            Ok((None, Some(err_str))) => {
                let err = Value::String(err_str.clone());
                (
                    None,
                    Some(err.clone()),
                    Some(serde_json::json!({ "error": err })),
                    None,
                )
            }
            Err(rpc_err) => {
                let err = Value::String(rpc_err.to_string());
                (
                    None,
                    Some(err.clone()),
                    None,
                    Some(rpc_err.to_string()),
                )
            }
            Ok((Some(res_str), Some(err_str))) => {
                let res = Value::String(res_str.clone());
                let err = Value::String(err_str.clone());
                (
                    Some(res.clone()),
                    Some(err.clone()),
                    Some(serde_json::json!({ "result": res, "error": err })),
                    None,
                )
            }
        };

        let record = TapeRecord {
            seq: Some(self.seq),
            method: method.to_string(),
            params: params.to_vec(),
            response: response_val,
            result: result_val,
            error: error_val,
            transport_error: transport_error_val,
        };

        if let Ok(line) = serde_json::to_string(&record) {
            let _ = self.writer.write_all(line.as_bytes());
            let _ = self.writer.write_all(b"\n");
            self.unflushed_records += 1;
        }

        if self.unflushed_records >= self.flush_interval_records
            || self.last_flush.elapsed() >= self.flush_interval_duration
        {
            let _ = self.flush();
        }

        call_res
    }
}

#[derive(Clone)]
pub struct SharedTapeRecorder {
    inner: Arc<Mutex<Option<GzEncoder<BufWriter<File>>>>>,
    seq: Arc<AtomicU64>,
}

impl SharedTapeRecorder {
    pub fn from_path(path: impl AsRef<Path>) -> std::io::Result<Self> {
        let file = File::create(path)?;
        let buf = BufWriter::with_capacity(64 * 1024, file);
        let encoder = GzEncoder::new(buf, Compression::default());
        Ok(Self {
            inner: Arc::new(Mutex::new(Some(encoder))),
            seq: Arc::new(AtomicU64::new(0)),
        })
    }

    pub fn record(
        &self,
        method: &str,
        params: &[Value],
        call_res: &Result<(Option<String>, Option<String>), RpcError>,
    ) {
        let seq = self.seq.fetch_add(1, Ordering::SeqCst) + 1;
        let (result_val, error_val, response_val, transport_error_val) = match call_res {
            Ok((Some(res_str), None)) => {
                let res = Value::String(res_str.clone());
                (
                    Some(res.clone()),
                    None,
                    Some(serde_json::json!({ "result": res })),
                    None,
                )
            }
            Ok((None, None)) => {
                let res = Value::String("0x".to_string());
                (
                    Some(res.clone()),
                    None,
                    Some(serde_json::json!({ "result": res })),
                    None,
                )
            }
            Ok((None, Some(err_str))) => {
                let err = Value::String(err_str.clone());
                (
                    None,
                    Some(err.clone()),
                    Some(serde_json::json!({ "error": err })),
                    None,
                )
            }
            Err(rpc_err) => {
                let err = Value::String(rpc_err.to_string());
                (
                    None,
                    Some(err.clone()),
                    None,
                    Some(rpc_err.to_string()),
                )
            }
            Ok((Some(res_str), Some(err_str))) => {
                let res = Value::String(res_str.clone());
                let err = Value::String(err_str.clone());
                (
                    Some(res.clone()),
                    Some(err.clone()),
                    Some(serde_json::json!({ "result": res, "error": err })),
                    None,
                )
            }
        };

        let record = TapeRecord {
            seq: Some(seq),
            method: method.to_string(),
            params: params.to_vec(),
            response: response_val,
            result: result_val,
            error: error_val,
            transport_error: transport_error_val,
        };

        if let Ok(mut lock) = self.inner.lock() {
            if let Some(writer) = lock.as_mut() {
                if let Ok(line) = serde_json::to_string(&record) {
                    let _ = writer.write_all(line.as_bytes());
                    let _ = writer.write_all(b"\n");
                }
            }
        }
    }

    pub fn finish(self) -> std::io::Result<u64> {
        let seq = self.seq.load(Ordering::SeqCst);
        let mut lock = self.inner.lock().map_err(|_| {
            std::io::Error::other("Failed to lock tape writer")
        })?;
        if let Some(encoder) = lock.take() {
            let mut buf_writer = encoder.finish()?;
            buf_writer.flush()?;
        }
        Ok(seq)
    }
}

pub struct RecordingClient<R: RpcClient> {
    pub inner: R,
    recorder: Option<SharedTapeRecorder>,
}

impl<R: RpcClient> RecordingClient<R> {
    pub fn new(inner: R, recorder: Option<SharedTapeRecorder>) -> Self {
        Self { inner, recorder }
    }
}

impl<R: RpcClient> RpcClient for RecordingClient<R> {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        let res = self.inner.call_raw(method, params);
        if let Some(recorder) = &self.recorder {
            recorder.record(method, params, &res);
        }
        res
    }

    fn miss_count(&self) -> u64 {
        self.inner.miss_count()
    }

    fn tape_summary(&self) -> Option<String> {
        self.inner.tape_summary()
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// RotatingTapeRecorder
// Each tape part ≤ tape_max_bytes (uncompressed). Parts are named
// tape.0.jsonl.gz, tape.1.jsonl.gz, … check-determinism can read them in order.
// ─────────────────────────────────────────────────────────────────────────────

struct TapePart {
    encoder: GzEncoder<BufWriter<File>>,
    bytes_written: u64,
}

impl TapePart {
    fn open(path: &Path) -> std::io::Result<Self> {
        let file = File::create(path)?;
        let buf = BufWriter::with_capacity(64 * 1024, file);
        let encoder = GzEncoder::new(buf, Compression::default());
        Ok(Self { encoder, bytes_written: 0 })
    }

    fn write_record(&mut self, line: &[u8]) -> std::io::Result<()> {
        self.encoder.write_all(line)?;
        self.encoder.write_all(b"\n")?;
        self.bytes_written += line.len() as u64 + 1;
        Ok(())
    }

    fn finish(self) -> std::io::Result<()> {
        let mut buf = self.encoder.finish()?;
        buf.flush()
    }
}

pub struct RotatingTapeRecorder {
    dir: PathBuf,
    stem: String,
    tape_max_bytes: u64,
    inner: Mutex<RotatingInner>,
    seq: Arc<AtomicU64>,
    /// list of part paths in order (for reporting)
    parts: Mutex<Vec<PathBuf>>,
}

struct RotatingInner {
    current: Option<TapePart>,
    part_index: u32,
}

impl RotatingTapeRecorder {
    /// Create a new rotating recorder. Parts will be written as
    /// `{dir}/{stem}.0.jsonl.gz`, `{dir}/{stem}.1.jsonl.gz`, …
    /// `tape_max_mb` = 0 → no rotation (single part).
    pub fn new(dir: PathBuf, stem: &str, tape_max_mb: u64) -> std::io::Result<Self> {
        let tape_max_bytes = if tape_max_mb == 0 {
            u64::MAX
        } else {
            tape_max_mb * 1024 * 1024
        };
        let path = dir.join(format!("{stem}.0.jsonl.gz"));
        let part = TapePart::open(&path)?;
        let parts = vec![path];
        Ok(Self {
            dir,
            stem: stem.to_string(),
            tape_max_bytes,
            inner: Mutex::new(RotatingInner {
                current: Some(part),
                part_index: 0,
            }),
            seq: Arc::new(AtomicU64::new(0)),
            parts: Mutex::new(parts),
        })
    }

    pub fn record(
        &self,
        method: &str,
        params: &[Value],
        call_res: &Result<(Option<String>, Option<String>), RpcError>,
    ) {
        let seq = self.seq.fetch_add(1, Ordering::SeqCst) + 1;
        let (result_val, error_val, response_val, transport_error_val) = match call_res {
            Ok((Some(res_str), None)) => {
                let res = Value::String(res_str.clone());
                (Some(res.clone()), None, Some(serde_json::json!({ "result": res })), None)
            }
            Ok((None, None)) => {
                let res = Value::String("0x".to_string());
                (Some(res.clone()), None, Some(serde_json::json!({ "result": res })), None)
            }
            Ok((None, Some(err_str))) => {
                let err = Value::String(err_str.clone());
                (None, Some(err.clone()), Some(serde_json::json!({ "error": err })), None)
            }
            Err(rpc_err) => {
                let err = Value::String(rpc_err.to_string());
                (None, Some(err.clone()), None, Some(rpc_err.to_string()))
            }
            Ok((Some(res_str), Some(err_str))) => {
                let res = Value::String(res_str.clone());
                let err = Value::String(err_str.clone());
                (
                    Some(res.clone()),
                    Some(err.clone()),
                    Some(serde_json::json!({ "result": res, "error": err })),
                    None,
                )
            }
        };
        let record = TapeRecord {
            seq: Some(seq),
            method: method.to_string(),
            params: params.to_vec(),
            response: response_val,
            result: result_val,
            error: error_val,
            transport_error: transport_error_val,
        };
        if let Ok(line) = serde_json::to_string(&record) {
            let line_bytes = line.as_bytes();
            if let Ok(mut lock) = self.inner.lock() {
                // rotate if this line would exceed budget
                if let Some(ref part) = lock.current {
                    if part.bytes_written + line_bytes.len() as u64 + 1 > self.tape_max_bytes {
                        let old_part = lock.current.take().unwrap();
                        let _ = old_part.finish();
                        lock.part_index += 1;
                        let new_path = self.dir.join(
                            format!("{}.{}.jsonl.gz", self.stem, lock.part_index)
                        );
                        match TapePart::open(&new_path) {
                            Ok(p) => {
                                if let Ok(mut parts) = self.parts.lock() {
                                    parts.push(new_path);
                                }
                                lock.current = Some(p);
                            }
                            Err(e) => {
                                eprintln!("[tape-rotate] Failed to open new part: {e}");
                                return;
                            }
                        }
                    }
                }
                if let Some(ref mut part) = lock.current {
                    let _ = part.write_record(line_bytes);
                }
            }
        }
    }

    pub fn finish(self) -> std::io::Result<(u64, Vec<PathBuf>)> {
        let seq = self.seq.load(Ordering::SeqCst);
        let parts_list = self.parts.into_inner().map_err(|_| {
            std::io::Error::other("Failed to lock parts list")
        })?;
        let mut inner = self.inner.into_inner().map_err(|_| {
            std::io::Error::other("Failed to lock inner state")
        })?;
        if let Some(part) = inner.current.take() {
            part.finish()?;
        }
        Ok((seq, parts_list))
    }
}

pub struct RotatingRecordingClient<R: RpcClient> {
    pub inner: R,
    recorder: Option<Arc<RotatingTapeRecorder>>,
}

impl<R: RpcClient> RotatingRecordingClient<R> {
    pub fn new(inner: R, recorder: Option<Arc<RotatingTapeRecorder>>) -> Self {
        Self { inner, recorder }
    }
}

impl<R: RpcClient> RpcClient for RotatingRecordingClient<R> {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        let res = self.inner.call_raw(method, params);
        if let Some(recorder) = &self.recorder {
            recorder.record(method, params, &res);
        }
        res
    }

    fn miss_count(&self) -> u64 {
        self.inner.miss_count()
    }

    fn tape_summary(&self) -> Option<String> {
        self.inner.tape_summary()
    }
}
