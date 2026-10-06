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

/// Header of a corpus file (`_corpus_meta`): inputs of the oracle run.
#[derive(Debug, Clone, Default)]
pub struct CorpusMeta {
    pub from_block: Option<u64>,
    pub bootstrap_pinned_block: Option<u64>,
    pub eth_price_usd: Option<f64>,
    /// Monotonic clock (ns) of the live engine at the moment its startup eager bootstrap windows
    /// were installed (`pl.now_ns` after `startup_eager_bootstrap_live`). Absent in corpora written
    /// before round 5.
    pub startup_mono_ns: Option<u64>,
    /// `created_utc` (RFC3339) of the corpus writer; written right after the startup drain.
    pub created_utc: Option<String>,
}

/// Seconds since the UNIX epoch of an RFC3339 UTC timestamp (`YYYY-MM-DDTHH:MM:SS[.frac]+00:00|Z`).
/// Only UTC offsets are supported (the engine writes `Utc::now().to_rfc3339()`).
pub fn parse_rfc3339_utc_epoch(s: &str) -> Option<f64> {
    let b = s.as_bytes();
    if b.len() < 19 || b[4] != b'-' || b[7] != b'-' || (b[10] != b'T' && b[10] != b' ') {
        return None;
    }
    let num = |a: usize, e: usize| s.get(a..e)?.parse::<i64>().ok();
    let (y, m, d) = (num(0, 4)?, num(5, 7)?, num(8, 10)?);
    let (hh, mm, ss) = (num(11, 13)?, num(14, 16)?, num(17, 19)?);
    let mut rest = &s[19..];
    let mut frac = 0.0f64;
    if let Some(r) = rest.strip_prefix('.') {
        let n = r.bytes().take_while(|c| c.is_ascii_digit()).count();
        frac = format!("0.{}", &r[..n]).parse::<f64>().ok()?;
        rest = &r[n..];
    }
    if rest != "Z" && rest != "+00:00" {
        return None;
    }
    // days-from-civil (Howard Hinnant)
    let y2 = if m <= 2 { y - 1 } else { y };
    let era = if y2 >= 0 { y2 } else { y2 - 399 } / 400;
    let yoe = y2 - era * 400;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    Some((days * 86400 + hh * 3600 + mm * 60 + ss) as f64 + frac)
}

/// Reads `_corpus_meta` from the first non-empty corpus line (None if the first line is a log).
pub fn read_corpus_meta(path: &Path) -> Result<Option<CorpusMeta>, String> {
    let mut reader = open_reader(path)?;
    let mut line = String::new();
    loop {
        line.clear();
        let n = reader
            .read_line(&mut line)
            .map_err(|e| format!("Read error in {}: {}", path.display(), e))?;
        if n == 0 {
            return Ok(None);
        }
        let t = line.trim();
        if t.is_empty() {
            continue;
        }
        let v: serde_json::Value = match serde_json::from_str(t) {
            Ok(v) => v,
            Err(_) => return Ok(None),
        };
        let meta = match v.get("_corpus_meta") {
            Some(m) => m,
            None => return Ok(None),
        };
        let as_u64 = |k: &str| meta.get(k).and_then(|x| x.as_u64());
        return Ok(Some(CorpusMeta {
            from_block: as_u64("from_block"),
            bootstrap_pinned_block: as_u64("bootstrap_pinned_block"),
            eth_price_usd: meta.get("eth_price_usd").and_then(|x| x.as_f64()),
            startup_mono_ns: as_u64("startup_mono_ns"),
            created_utc: meta.get("created_utc").and_then(|x| x.as_str()).map(|x| x.to_string()),
        }));
    }
}

/// Block number of the first log in the corpus (fallback when no meta block is recorded).
pub fn peek_corpus_first_block(path: &Path) -> Result<Option<u64>, String> {
    let mut rdr = CorpusReader::new(open_reader(path)?);
    match rdr.next_log()? {
        Some(raw) => Ok(Some(raw.decode()?.block)),
        None => Ok(None),
    }
}

/// `(recv_ns, recv_wall)` of the first log in the corpus (for mapping wall time to the recorded
/// monotonic clock).
pub fn peek_corpus_first_recv(path: &Path) -> Result<Option<(u64, f64)>, String> {
    let mut rdr = CorpusReader::new(open_reader(path)?);
    match rdr.next_log()? {
        Some(raw) => {
            let d = raw.decode()?;
            Ok(match (d.recv_ns, d.recv_wall) {
                (Some(n), Some(w)) => Some((n, w)),
                _ => None,
            })
        }
        None => Ok(None),
    }
}
