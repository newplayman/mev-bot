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
    pub current_id: Option<u64>,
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
            current_id: None,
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
    fn set_call_id(&mut self, id: Option<u64>) {
        self.current_id = id;
        self.inner.set_call_id(id);
    }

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
            id: self.current_id,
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

    fn tape_fallback_stats(&self) -> (u64, u64) {
        self.inner.tape_fallback_stats()
    }

    fn tape_has_ids(&self) -> bool {
        self.inner.tape_has_ids()
    }
}

/// Gzip sink for the shared tape. With `max_bytes == u64::MAX` it is a single file;
/// otherwise it rotates into `{stem}.{N}.jsonl.gz` parts of at most `max_bytes`
/// uncompressed bytes each (a record is never split across parts).
struct TapeSink {
    encoder: Option<GzEncoder<BufWriter<File>>>,
    bytes_in_part: u64,
    part_index: u32,
    rotate_dir: Option<(PathBuf, String)>,
    max_bytes: u64,
    parts: Vec<PathBuf>,
}

impl TapeSink {
    fn open_encoder(path: &Path) -> std::io::Result<GzEncoder<BufWriter<File>>> {
        let file = File::create(path)?;
        let buf = BufWriter::with_capacity(64 * 1024, file);
        Ok(GzEncoder::new(buf, Compression::default()))
    }

    fn write_line(&mut self, line: &[u8]) {
        let need = line.len() as u64 + 1;
        if self.bytes_in_part > 0 && self.bytes_in_part + need > self.max_bytes {
            if let Some((dir, stem)) = self.rotate_dir.clone() {
                if let Some(old) = self.encoder.take() {
                    if let Ok(mut b) = old.finish() {
                        let _ = b.flush();
                    }
                }
                self.part_index += 1;
                let path = dir.join(format!("{stem}.{}.jsonl.gz", self.part_index));
                match Self::open_encoder(&path) {
                    Ok(enc) => {
                        self.encoder = Some(enc);
                        self.bytes_in_part = 0;
                        self.parts.push(path);
                    }
                    Err(e) => {
                        eprintln!("[tape-rotate] failed to open {}: {e}", path.display());
                        return;
                    }
                }
            }
        }
        if let Some(enc) = self.encoder.as_mut() {
            let _ = enc.write_all(line);
            let _ = enc.write_all(b"\n");
            self.bytes_in_part += need;
        }
    }
}

#[derive(Clone)]
pub struct SharedTapeRecorder {
    inner: Arc<Mutex<TapeSink>>,
    seq: Arc<AtomicU64>,
}

impl SharedTapeRecorder {
    pub fn from_path(path: impl AsRef<Path>) -> std::io::Result<Self> {
        let encoder = TapeSink::open_encoder(path.as_ref())?;
        Ok(Self {
            inner: Arc::new(Mutex::new(TapeSink {
                encoder: Some(encoder),
                bytes_in_part: 0,
                part_index: 0,
                rotate_dir: None,
                max_bytes: u64::MAX,
                parts: vec![path.as_ref().to_path_buf()],
            })),
            seq: Arc::new(AtomicU64::new(0)),
        })
    }

    /// Rotating tape: parts `{dir}/{stem}.0.jsonl.gz`, `.1.`, ... each holding at most
    /// `max_mb` MiB of uncompressed JSONL. `TapeRpc::from_file` on the `.0.` part reads
    /// all sibling parts in order.
    pub fn rotating(dir: impl AsRef<Path>, stem: &str, max_mb: u64) -> std::io::Result<Self> {
        Self::rotating_bytes(dir, stem, max_mb.max(1).saturating_mul(1024 * 1024))
    }

    /// Like [`Self::rotating`] with a byte budget (used by tests).
    pub fn rotating_bytes(dir: impl AsRef<Path>, stem: &str, max_bytes: u64) -> std::io::Result<Self> {
        let dir = dir.as_ref().to_path_buf();
        let first = dir.join(format!("{stem}.0.jsonl.gz"));
        let encoder = TapeSink::open_encoder(&first)?;
        Ok(Self {
            inner: Arc::new(Mutex::new(TapeSink {
                encoder: Some(encoder),
                bytes_in_part: 0,
                part_index: 0,
                rotate_dir: Some((dir, stem.to_string())),
                max_bytes: max_bytes.max(1),
                parts: vec![first],
            })),
            seq: Arc::new(AtomicU64::new(0)),
        })
    }

    pub fn record(
        &self,
        method: &str,
        params: &[Value],
        call_res: &Result<(Option<String>, Option<String>), RpcError>,
    ) {
        self.record_with_id(None, method, params, call_res);
    }

    pub fn record_with_id(
        &self,
        id: Option<u64>,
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
            id,
            seq: Some(seq),
            method: method.to_string(),
            params: params.to_vec(),
            response: response_val,
            result: result_val,
            error: error_val,
            transport_error: transport_error_val,
        };

        if let Ok(line) = serde_json::to_string(&record) {
            if let Ok(mut lock) = self.inner.lock() {
                lock.write_line(line.as_bytes());
            }
        }
    }

    pub fn finish(self) -> std::io::Result<u64> {
        self.finish_with_parts().map(|(n, _)| n)
    }

    /// Finish and return (record count, part paths in order).
    pub fn finish_with_parts(self) -> std::io::Result<(u64, Vec<PathBuf>)> {
        let seq = self.seq.load(Ordering::SeqCst);
        let mut lock = self.inner.lock().map_err(|_| {
            std::io::Error::other("Failed to lock tape writer")
        })?;
        if let Some(encoder) = lock.encoder.take() {
            let mut buf_writer = encoder.finish()?;
            buf_writer.flush()?;
        }
        Ok((seq, lock.parts.clone()))
    }
}

pub struct RecordingClient<R: RpcClient> {
    pub inner: R,
    recorder: Option<SharedTapeRecorder>,
    pub current_id: Option<u64>,
}

impl<R: RpcClient> RecordingClient<R> {
    pub fn new(inner: R, recorder: Option<SharedTapeRecorder>) -> Self {
        Self { inner, recorder, current_id: None }
    }
}

impl<R: RpcClient> RpcClient for RecordingClient<R> {
    fn set_call_id(&mut self, id: Option<u64>) {
        self.current_id = id;
        self.inner.set_call_id(id);
    }

    fn call_raw(
        &mut self,
        method: &str,
        params: &[Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        let res = self.inner.call_raw(method, params);
        if let Some(recorder) = &self.recorder {
            recorder.record_with_id(self.current_id, method, params, &res);
        }
        res
    }

    fn miss_count(&self) -> u64 {
        self.inner.miss_count()
    }

    fn tape_summary(&self) -> Option<String> {
        self.inner.tape_summary()
    }

    fn tape_fallback_stats(&self) -> (u64, u64) {
        self.inner.tape_fallback_stats()
    }

    fn tape_has_ids(&self) -> bool {
        self.inner.tape_has_ids()
    }
}
