//! Shadow-only asynchronous JSONL sink for unsigned candidate observations.

use rh_submit::ShadowCandidateObserver;
use serde_json::Value;
use std::fs::{File, OpenOptions};
use std::io::{self, BufWriter, Write};
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::thread::{self, JoinHandle};

pub struct ShadowCandidateWriter {
    observer: Option<ShadowCandidateObserver>,
    worker: Option<JoinHandle<io::Result<u64>>>,
    path: PathBuf,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ShadowCandidateWriterStats {
    pub records_written: u64,
    pub records_dropped: u64,
}

impl ShadowCandidateWriter {
    /// Create a new file exclusively; a run never silently overwrites prior candidate evidence.
    pub fn start(path: impl AsRef<Path>, capacity: usize, run_context: Value) -> io::Result<Self> {
        let path = path.as_ref().to_path_buf();
        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)?;
        let (tx, rx) = mpsc::sync_channel::<Value>(capacity.max(1));
        let worker_path = path.clone();
        let worker = thread::Builder::new()
            .name("shadow-candidate-jsonl".to_string())
            .spawn(move || write_records(file, rx, &worker_path))?;
        Ok(Self {
            observer: Some(ShadowCandidateObserver::new(tx).with_run_context(run_context)),
            worker: Some(worker),
            path,
        })
    }

    pub fn observer(&self) -> ShadowCandidateObserver {
        self.observer
            .as_ref()
            .expect("writer already finished")
            .clone()
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Call after dropping every observer clone (including OrderPath/Submitter) to close the channel.
    pub fn finish(mut self) -> io::Result<ShadowCandidateWriterStats> {
        let records_dropped = self
            .observer
            .as_ref()
            .map(ShadowCandidateObserver::dropped_count)
            .unwrap_or(0);
        self.observer.take();
        let worker = self.worker.take().expect("writer already joined");
        let records_written = worker
            .join()
            .map_err(|_| io::Error::other("shadow candidate writer thread panicked"))??;
        Ok(ShadowCandidateWriterStats {
            records_written,
            records_dropped,
        })
    }
}

fn write_records(file: File, receiver: mpsc::Receiver<Value>, path: &Path) -> io::Result<u64> {
    let mut output = BufWriter::new(file);
    let mut records = 0u64;
    for value in receiver {
        serde_json::to_writer(&mut output, &value)?;
        output.write_all(b"\n")?;
        // Candidate simulation must begin within seconds; only the dedicated observer thread flushes.
        output
            .flush()
            .map_err(|e| io::Error::new(e.kind(), format!("flush {}: {e}", path.display())))?;
        records += 1;
    }
    output
        .flush()
        .map_err(|e| io::Error::new(e.kind(), format!("final flush {}: {e}", path.display())))?;
    Ok(records)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writer_flushes_contextual_records_and_refuses_overwrite() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("shadow_candidates.jsonl");
        let writer = ShadowCandidateWriter::start(
            &path,
            2,
            serde_json::json!({"quote_mode":"block-final","config_sha256":"abc"}),
        )
        .unwrap();
        let observer = writer.observer();
        assert!(observer.try_record(serde_json::json!({"record":"plan_built"})));
        drop(observer);
        let stats = writer.finish().unwrap();
        assert_eq!(stats.records_written, 1);
        assert_eq!(stats.records_dropped, 0);
        let row: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        assert_eq!(row["run_context"]["quote_mode"], "block-final");
        assert_eq!(row["record"], "plan_built");
        assert!(ShadowCandidateWriter::start(&path, 2, Value::Null).is_err());
    }
}
