use serde::Serialize;
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

/// Event structure logged to `events.jsonl` (mode 0600).
#[derive(Debug, Clone, Serialize)]
pub struct Event {
    pub ts_ms: u64,
    pub event_type: String,
    #[serde(flatten)]
    pub details: serde_json::Value,
}

/// Durable events logger writing state transitions to a 0600 file.
#[derive(Debug)]
pub struct EventsLogger {
    path: PathBuf,
    file: Mutex<File>,
}

impl EventsLogger {
    pub fn open(path: &Path) -> std::io::Result<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }

        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .mode(0o600)
            .open(path)?;

        Ok(Self {
            path: path.to_path_buf(),
            file: Mutex::new(file),
        })
    }

    pub fn log<T: Serialize>(&self, ts_ms: u64, event_type: &str, details: &T) {
        let details_val = serde_json::to_value(details).unwrap_or(serde_json::Value::Null);
        let event = Event {
            ts_ms,
            event_type: event_type.to_string(),
            details: details_val,
        };

        if let Ok(line) = serde_json::to_string(&event) {
            if let Ok(mut f) = self.file.lock() {
                let _ = writeln!(f, "{}", line);
                let _ = f.flush();
            }
        }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}
