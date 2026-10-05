use crate::types::{ExportedWatchlist, OracleRecord, RawLog, RuntimeWatchlist};
use flate2::read::GzDecoder;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

/// Opens a text stream from either a plaintext or gzip-compressed file.
pub fn open_reader(path: &Path) -> Result<Box<dyn BufRead>, String> {
    let file = File::open(path).map_err(|e| format!("Failed to open {}: {}", path.display(), e))?;
    if path.to_string_lossy().ends_with(".gz") {
        let gz = GzDecoder::new(file);
        Ok(Box::new(BufReader::new(gz)))
    } else {
        Ok(Box::new(BufReader::new(file)))
    }
}

/// Loads exported watchlist JSON and converts it to RuntimeWatchlist.
pub fn load_watchlist(path: &Path) -> Result<RuntimeWatchlist, String> {
    let file = File::open(path).map_err(|e| format!("Failed to open {}: {}", path.display(), e))?;
    let exported: ExportedWatchlist = serde_json::from_reader(BufReader::new(file))
        .map_err(|e| format!("Failed to parse watchlist JSON {}: {}", path.display(), e))?;
    RuntimeWatchlist::from_exported(exported)
}

/// Iterator over corpus logs, skipping meta and blank lines.
pub struct CorpusReader {
    reader: Box<dyn BufRead>,
    line_buf: String,
    line_number: u64,
}

impl CorpusReader {
    pub fn new(reader: Box<dyn BufRead>) -> Self {
        Self {
            reader,
            line_buf: String::with_capacity(4096),
            line_number: 0,
        }
    }

    pub fn next_log(&mut self) -> Result<Option<RawLog>, String> {
        loop {
            self.line_buf.clear();
            let bytes_read = self
                .reader
                .read_line(&mut self.line_buf)
                .map_err(|e| format!("Read error at corpus line {}: {}", self.line_number + 1, e))?;
            if bytes_read == 0 {
                return Ok(None);
            }
            self.line_number += 1;
            let trimmed = self.line_buf.trim();
            if trimmed.is_empty() {
                continue;
            }
            if trimmed.contains("\"_corpus_meta\"") {
                continue;
            }
            let raw: RawLog = serde_json::from_str(trimmed).map_err(|e| {
                format!(
                    "JSON decode error at corpus line {}: {} (line: {})",
                    self.line_number, e, trimmed
                )
            })?;
            return Ok(Some(raw));
        }
    }
}

/// Iterator over oracle records, skipping summary and blank lines.
pub struct OracleReader {
    reader: Box<dyn BufRead>,
    line_buf: String,
    line_number: u64,
}

impl OracleReader {
    pub fn new(reader: Box<dyn BufRead>) -> Self {
        Self {
            reader,
            line_buf: String::with_capacity(4096),
            line_number: 0,
        }
    }

    pub fn next_record(&mut self) -> Result<Option<OracleRecord>, String> {
        loop {
            self.line_buf.clear();
            let bytes_read = self
                .reader
                .read_line(&mut self.line_buf)
                .map_err(|e| format!("Read error at oracle line {}: {}", self.line_number + 1, e))?;
            if bytes_read == 0 {
                return Ok(None);
            }
            self.line_number += 1;
            let trimmed = self.line_buf.trim();
            if trimmed.is_empty() {
                continue;
            }
            if trimmed.contains("\"_oracle_summary\"") {
                continue;
            }
            let record: OracleRecord = serde_json::from_str(trimmed).map_err(|e| {
                format!(
                    "JSON decode error at oracle line {}: {} (line: {})",
                    self.line_number, e, trimmed
                )
            })?;
            return Ok(Some(record));
        }
    }
}
