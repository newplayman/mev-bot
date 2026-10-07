use std::collections::{HashMap, VecDeque};
use std::fs::File;
use std::io::{BufRead, BufReader, Read};
use std::path::Path;
use flate2::read::GzDecoder;
use serde::{Deserialize, Serialize};

#[derive(Debug)]
pub enum RpcError {
    TapeMiss(String),
    RpcFailed(String),
    Io(String),
    Json(String),
    MalformedResponse(String),
}

pub fn string_to_rpc_error(s: &str) -> RpcError {
    if let Some(msg) = s.strip_prefix("IO error: ") {
        RpcError::Io(msg.to_string())
    } else if let Some(msg) = s.strip_prefix("RPC failed: ") {
        RpcError::RpcFailed(msg.to_string())
    } else if let Some(msg) = s.strip_prefix("Malformed response: ") {
        RpcError::MalformedResponse(msg.to_string())
    } else if let Some(msg) = s.strip_prefix("JSON error: ") {
        RpcError::Json(msg.to_string())
    } else if let Some(msg) = s.strip_prefix("Tape miss: ") {
        RpcError::TapeMiss(msg.to_string())
    } else {
        RpcError::Io(s.to_string())
    }
}

impl std::fmt::Display for RpcError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::TapeMiss(s) => write!(f, "{}", s),
            Self::RpcFailed(s) => write!(f, "RPC failed: {}", s),
            Self::Io(s) => write!(f, "IO error: {}", s),
            Self::Json(s) => write!(f, "JSON error: {}", s),
            Self::MalformedResponse(s) => write!(f, "Malformed response: {}", s),
        }
    }
}

impl std::error::Error for RpcError {}

/// Python `repr()` of a parsed JSON value (what `str(res.get("error"))` yields for a dict error).
pub fn py_repr(v: &serde_json::Value) -> String {
    use serde_json::Value;
    fn repr_str(s: &str) -> String {
        let quote = if s.contains('\'') && !s.contains('"') { '"' } else { '\'' };
        let mut out = String::new();
        out.push(quote);
        for c in s.chars() {
            match c {
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                c if c == quote => {
                    out.push('\\');
                    out.push(c);
                }
                c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                    out.push_str(&format!("\\x{:02x}", c as u32))
                }
                c => out.push(c),
            }
        }
        out.push(quote);
        out
    }
    match v {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(n) => {
            if let Some(f) = n.as_f64().filter(|_| n.is_f64()) {
                if f.is_finite() && f == f.trunc() && f.abs() < 1e16 {
                    format!("{f:.1}")
                } else {
                    format!("{f}")
                }
            } else {
                n.to_string()
            }
        }
        Value::String(s) => repr_str(s),
        Value::Array(a) => format!("[{}]", a.iter().map(py_repr).collect::<Vec<_>>().join(", ")),
        Value::Object(m) => format!(
            "{{{}}}",
            m.iter()
                .map(|(k, v)| format!("{}: {}", repr_str(k), py_repr(v)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// Produces canonical JSON identical to Python `json.dumps(obj, sort_keys=True, separators=(',', ':'))`.
pub fn canonical_json(val: &serde_json::Value) -> String {
    fn sort_val(v: &serde_json::Value) -> serde_json::Value {
        match v {
            serde_json::Value::Object(map) => {
                let sorted: std::collections::BTreeMap<_, _> =
                    map.iter().map(|(k, v)| (k.clone(), sort_val(v))).collect();
                serde_json::to_value(sorted).unwrap()
            }
            serde_json::Value::Array(arr) => {
                serde_json::Value::Array(arr.iter().map(sort_val).collect())
            }
            other => other.clone(),
        }
    }
    let sorted = sort_val(val);
    serde_json::to_string(&sorted).unwrap_or_default()
}

pub trait RpcClient {
    /// Calls an RPC method with parameters.
    /// Returns `(result_hex, error_str)` matching Python `_eth_call_raw`.
    /// - If call succeeds and returns non-empty hex (not "0x"): returns `Ok((Some(hex), None))`
    /// - If call succeeds but returns empty or "0x": returns `Ok((None, None))`
    /// - If RPC returns an error: returns `Ok((None, Some(err)))`
    /// - If a TapeMiss or transport error occurs: returns `Err(RpcError)`
    fn call_raw(
        &mut self,
        method: &str,
        params: &[serde_json::Value],
    ) -> Result<(Option<String>, Option<String>), RpcError>;

    fn set_call_id(&mut self, _id: Option<u64>) {}

    /// Optional absolute deadline for the next transport call. Live transports enforce it in
    /// connect, write and each individual read; tape/mock clients may ignore it.
    fn set_call_deadline(&mut self, _deadline: Option<std::time::Instant>) {}

    fn miss_count(&self) -> u64 {
        0
    }

    fn tape_summary(&self) -> Option<String> {
        None
    }

    fn tape_fallback_stats(&self) -> (u64, u64) {
        (0, 0)
    }

    fn tape_has_ids(&self) -> bool {
        false
    }
}

/// Recorded tape entry.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TapeRecord {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<u64>,
    #[serde(default)]
    pub seq: Option<u64>,
    pub method: String,
    pub params: Vec<serde_json::Value>,
    #[serde(default)]
    pub response: Option<serde_json::Value>,
    #[serde(default)]
    pub result: Option<serde_json::Value>,
    #[serde(default)]
    pub error: Option<serde_json::Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub transport_error: Option<String>,
}

/// TapeRpc: reads tools/hotpath_oracle tapes and serves recorded responses as an ANSWER source.
///
/// Matching rule: entries with an issue id are matched by (id, key) first;
/// entries without id (or when id is absent) fall back to FIFO per (method, canonical_json(params)).
/// Old Python/f2 tapes have no id and replay identically via FIFO.
pub struct TapeRpc {
    entries_by_id_and_key: HashMap<(u64, String, String), VecDeque<usize>>,
    entries_by_key: HashMap<(String, String), VecDeque<usize>>,
    pub records: Vec<TapeRecord>,
    consumed: Vec<bool>,
    pub current_id: Option<u64>,
    pub calls: Vec<(String, Vec<serde_json::Value>)>,
    pub total_loaded: usize,
    /// Keep every issued call in `calls` (tests); disabled for full replays to save memory.
    pub record_calls: bool,
    /// Number of calls the tape had no (remaining) entry for.
    pub miss_count: u64,
    /// First few miss descriptions (method + truncated params) for diagnostics.
    pub miss_samples: Vec<String>,
    /// Number of calls served per method.
    pub served_by_method: HashMap<String, u64>,
    /// Whether any record in the loaded tape has an explicit job ID.
    pub tape_has_ids: bool,
    /// Number of tape lookups that fell back from (id, key) matching to per-key FIFO.
    pub fallback_count: u64,
    /// Total number of tape lookups attempted through `call_raw`.
    pub total_lookups: u64,
}

impl TapeRpc {
    pub fn new() -> Self {
        Self {
            entries_by_id_and_key: HashMap::new(),
            entries_by_key: HashMap::new(),
            records: Vec::new(),
            consumed: Vec::new(),
            current_id: None,
            calls: Vec::new(),
            total_loaded: 0,
            record_calls: true,
            miss_count: 0,
            miss_samples: Vec::new(),
            served_by_method: HashMap::new(),
            tape_has_ids: false,
            fallback_count: 0,
            total_lookups: 0,
        }
    }

    pub fn from_file<P: AsRef<Path>>(path: P) -> Result<Self, RpcError> {
        let p = path.as_ref();
        // Rotated tape (`<stem>.0.jsonl.gz`, `<stem>.1.jsonl.gz`, ...): read all parts in order.
        if let Some(name) = p.file_name().and_then(|n| n.to_str()) {
            if let Some(stem) = name.strip_suffix(".0.jsonl.gz") {
                let dir = p.parent().map(|d| d.to_path_buf()).unwrap_or_default();
                let mut chained: Box<dyn Read> = Box::new(std::io::empty());
                let mut i = 0u32;
                loop {
                    let part = dir.join(format!("{stem}.{i}.jsonl.gz"));
                    if !part.exists() {
                        break;
                    }
                    let f = File::open(&part)
                        .map_err(|e| RpcError::Io(format!("{}: {}", part.display(), e)))?;
                    chained = Box::new(chained.chain(GzDecoder::new(f)));
                    i += 1;
                }
                return Self::from_reader(chained);
            }
        }
        let file = File::open(p).map_err(|e| RpcError::Io(format!("{}: {}", p.display(), e)))?;
        let is_gz = p.extension().is_some_and(|ext| ext == "gz")
            || p.to_string_lossy().ends_with(".jsonl.gz");
        if is_gz {
            let decoder = GzDecoder::new(file);
            Self::from_reader(decoder)
        } else {
            Self::from_reader(file)
        }
    }

    pub fn from_reader<R: Read>(reader: R) -> Result<Self, RpcError> {
        let mut tape = Self::new();
        let buf = BufReader::new(reader);
        for line_res in buf.lines() {
            let line = line_res.map_err(|e| RpcError::Io(e.to_string()))?;
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            let val: serde_json::Value = match serde_json::from_str(trimmed) {
                Ok(v) => v,
                Err(_) => continue,
            };
            if val.get("_tape_meta").is_some() {
                continue;
            }
            let rec: TapeRecord = match serde_json::from_value(val) {
                Ok(r) => r,
                Err(_) => continue,
            };
            let idx = tape.records.len();
            let canonical = canonical_json(&serde_json::Value::Array(rec.params.clone()));
            let key = (rec.method.clone(), canonical);
            if let Some(id) = rec.id {
                tape.tape_has_ids = true;
                tape.entries_by_id_and_key
                    .entry((id, key.0.clone(), key.1.clone()))
                    .or_default()
                    .push_back(idx);
            }
            tape.entries_by_key.entry(key).or_default().push_back(idx);
            tape.records.push(rec);
            tape.consumed.push(false);
            tape.total_loaded += 1;
        }
        Ok(tape)
    }

    pub fn fallback_count(&self) -> u64 {
        self.fallback_count
    }

    pub fn total_lookups(&self) -> u64 {
        self.total_lookups
    }

    pub fn tape_has_ids(&self) -> bool {
        self.tape_has_ids
    }

    pub fn fallback_rate(&self) -> f64 {
        if self.total_lookups > 0 {
            self.fallback_count as f64 / self.total_lookups as f64
        } else {
            0.0
        }
    }

    pub fn remaining_count(&self) -> usize {
        self.consumed.iter().filter(|&&c| !c).count()
    }

    /// Short descriptions of tape entries that were never served (diagnostics only).
    pub fn remaining_summary(&self, limit: usize) -> Vec<String> {
        let mut out = Vec::new();
        for (idx, rec) in self.records.iter().enumerate() {
            if self.consumed[idx] {
                continue;
            }
            if out.len() >= limit {
                return out;
            }
            let canonical = canonical_json(&serde_json::Value::Array(rec.params.clone()));
            let head: String = canonical.chars().take(120).collect();
            let tail: String = {
                let n = canonical.chars().count();
                canonical.chars().skip(n.saturating_sub(100)).collect()
            };
            out.push(format!(
                "{} id={:?} seq={:?} err={} params={head} ... {tail}",
                rec.method,
                rec.id,
                rec.seq,
                rec.error.is_some()
            ));
        }
        out
    }
}

impl Default for TapeRpc {
    fn default() -> Self {
        Self::new()
    }
}

impl RpcClient for TapeRpc {
    fn set_call_id(&mut self, id: Option<u64>) {
        self.current_id = id;
    }

    fn call_raw(
        &mut self,
        method: &str,
        params: &[serde_json::Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        if self.record_calls {
            self.calls.push((method.to_string(), params.to_vec()));
        }
        self.total_lookups += 1;
        let canonical = canonical_json(&serde_json::Value::Array(params.to_vec()));
        let key = (method.to_string(), canonical);

        let mut found_idx = None;
        let mut fell_back = false;
        if let Some(id) = self.current_id {
            if let Some(q) = self.entries_by_id_and_key.get_mut(&(id, key.0.clone(), key.1.clone())) {
                while let Some(idx) = q.pop_front() {
                    if !self.consumed[idx] {
                        found_idx = Some(idx);
                        break;
                    }
                }
            }
            if found_idx.is_none() {
                if let Some(q) = self.entries_by_key.get_mut(&key) {
                    while let Some(idx) = q.pop_front() {
                        if !self.consumed[idx] {
                            found_idx = Some(idx);
                            fell_back = true;
                            break;
                        }
                    }
                }
            }
        } else if let Some(q) = self.entries_by_key.get_mut(&key) {
            while let Some(idx) = q.pop_front() {
                if !self.consumed[idx] {
                    found_idx = Some(idx);
                    break;
                }
            }
        }

        let entry = match found_idx {
            Some(idx) => {
                self.consumed[idx] = true;
                if fell_back {
                    self.fallback_count += 1;
                }
                self.records[idx].clone()
            }
            _ => {
                self.miss_count += 1;
                let msg = format!("TAPE_MISS: {} with params {}", method, key.1);
                if self.miss_samples.len() < 64 {
                    let head: String = msg.chars().take(160).collect();
                    let tail: String = {
                        let n = msg.chars().count();
                        msg.chars().skip(n.saturating_sub(80)).collect()
                    };
                    self.miss_samples.push(format!("{head} ... {tail}"));
                }
                return Ok((None, Some(format!("TAPE_MISS: {method}"))));
            }
        };
        *self.served_by_method.entry(method.to_string()).or_insert(0) += 1;

        if let Some(ref te) = entry.transport_error {
            return Err(string_to_rpc_error(te));
        }

        // Replay logic matching Python TapeReplayer / OracleStubClient:
        // err = entry.get("error") or entry["response"].get("error")
        let mut err = entry.error.clone();
        if err.is_none() {
            if let Some(resp) = &entry.response {
                if let Some(e) = resp.get("error") {
                    if !e.is_null() {
                        err = Some(e.clone());
                    }
                }
            }
        }
        if let Some(e) = err {
            if let Some(s) = e.as_str() {
                if s.starts_with("IO error: ")
                    || s.starts_with("Malformed response: ")
                    || s.starts_with("RPC failed: ")
                {
                    return Err(string_to_rpc_error(s));
                }
            }
            // Python: `str(res.get("error"))` -> the string itself, or the dict's repr().
            let err_str = if let Some(s) = e.as_str() {
                s.to_string()
            } else {
                py_repr(&e)
            };
            return Ok((None, Some(err_str)));
        }

        let mut res = entry.result.clone();
        if res.is_none() {
            if let Some(resp) = &entry.response {
                if let Some(r) = resp.get("result") {
                    if !r.is_null() {
                        res = Some(r.clone());
                    }
                }
            }
        }

        match res {
            Some(serde_json::Value::String(s)) => {
                if s.is_empty() || s == "0x" {
                    Ok((None, None))
                } else {
                    Ok((Some(s), None))
                }
            }
            Some(other) => Ok((Some(other.to_string()), None)),
            None => Ok((None, None)),
        }
    }

    fn miss_count(&self) -> u64 {
        self.miss_count
    }

    fn tape_summary(&self) -> Option<String> {
        let mut s = format!(
            "tape: loaded={} remaining={} misses={} fallbacks={}/{} (rate={:.4}) has_ids={} served_by_method={:?}",
            self.total_loaded,
            self.remaining_count(),
            self.miss_count,
            self.fallback_count,
            self.total_lookups,
            self.fallback_rate(),
            self.tape_has_ids,
            self.served_by_method
        );
        for m in self.miss_samples.iter().take(8) {
            s.push_str(&format!("\nTAPE_MISS sample: {m}"));
        }
        for m in self.remaining_summary(16) {
            s.push_str(&format!("\nTAPE_UNSERVED: {m}"));
        }
        Some(s)
    }

    fn tape_fallback_stats(&self) -> (u64, u64) {
        (self.fallback_count, self.total_lookups)
    }

    fn tape_has_ids(&self) -> bool {
        self.tape_has_ids
    }
}

/// FixtureRpc: in-memory map of canned responses for unit tests.
pub struct FixtureRpc {
    responses_by_key: HashMap<(String, String), VecDeque<(Option<String>, Option<String>)>>,
    pub calls: Vec<(String, Vec<serde_json::Value>)>,
}

impl FixtureRpc {
    pub fn new() -> Self {
        Self {
            responses_by_key: HashMap::new(),
            calls: Vec::new(),
        }
    }

    pub fn push_ok(&mut self, method: &str, params: &[serde_json::Value], result_hex: &str) {
        let canonical = canonical_json(&serde_json::Value::Array(params.to_vec()));
        let key = (method.to_string(), canonical);
        self.responses_by_key
            .entry(key)
            .or_default()
            .push_back((Some(result_hex.to_string()), None));
    }

    pub fn push_err(&mut self, method: &str, params: &[serde_json::Value], error_str: &str) {
        let canonical = canonical_json(&serde_json::Value::Array(params.to_vec()));
        let key = (method.to_string(), canonical);
        self.responses_by_key
            .entry(key)
            .or_default()
            .push_back((None, Some(error_str.to_string())));
    }

    pub fn push_empty(&mut self, method: &str, params: &[serde_json::Value]) {
        let canonical = canonical_json(&serde_json::Value::Array(params.to_vec()));
        let key = (method.to_string(), canonical);
        self.responses_by_key
            .entry(key)
            .or_default()
            .push_back((None, None));
    }
}

impl Default for FixtureRpc {
    fn default() -> Self {
        Self::new()
    }
}

impl RpcClient for FixtureRpc {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[serde_json::Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        self.calls.push((method.to_string(), params.to_vec()));
        let canonical = canonical_json(&serde_json::Value::Array(params.to_vec()));
        let key = (method.to_string(), canonical.clone());

        match self.responses_by_key.get_mut(&key) {
            Some(queue) if !queue.is_empty() => Ok(queue.pop_front().unwrap()),
            _ => Err(RpcError::TapeMiss(format!(
                "FIXTURE_MISS: {} with params {}",
                method, canonical
            ))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_canonical_json_sorting() {
        let obj = serde_json::json!([
            {"to": "0x123", "data": "0xabc"},
            "latest"
        ]);
        let s = canonical_json(&obj);
        assert_eq!(s, r#"[{"data":"0xabc","to":"0x123"},"latest"]"#);
    }

    #[test]
    fn py_repr_matches_python_str_of_error_dict() {
        let e = serde_json::json!({"code": -32000, "message": "historical state 6e1a is not available"});
        assert_eq!(
            py_repr(&e),
            "{'code': -32000, 'message': 'historical state 6e1a is not available'}"
        );
        let e2 = serde_json::json!({"a": null, "b": [true, 1.5, "it's"], "c": {"d": "x\"y"}});
        assert_eq!(py_repr(&e2), "{'a': None, 'b': [True, 1.5, \"it's\"], 'c': {'d': 'x\"y'}}");
    }

    #[test]
    fn test_fixture_rpc_ok() {
        let mut rpc = FixtureRpc::new();
        let params = vec![
            serde_json::json!({"to": "0xabc", "data": "0x123"}),
            serde_json::json!("latest"),
        ];
        rpc.push_ok("eth_call", &params, "0xbeef");

        let (res, err) = rpc.call_raw("eth_call", &params).unwrap();
        assert_eq!(res.as_deref(), Some("0xbeef"));
        assert!(err.is_none());

        // Second call without response produces error
        let miss = rpc.call_raw("eth_call", &params);
        assert!(miss.is_err());
    }

    fn tape_from_lines(lines: &[&str]) -> TapeRpc {
        TapeRpc::from_reader(std::io::Cursor::new(lines.join("\n"))).unwrap()
    }

    #[test]
    fn tape_is_fifo_per_key_and_order_insensitive_across_keys() {
        let mut t = tape_from_lines(&[
            r#"{"method":"eth_call","params":[{"data":"0xaa","to":"0x1"},"0x10"],"result":"0x01"}"#,
            r#"{"method":"eth_call","params":[{"data":"0xbb","to":"0x1"},"0x10"],"result":"0x02"}"#,
            r#"{"method":"eth_call","params":[{"data":"0xaa","to":"0x1"},"0x10"],"result":"0x03"}"#,
        ]);
        let pa = [serde_json::json!({"to":"0x1","data":"0xaa"}), serde_json::json!("0x10")];
        let pb = [serde_json::json!({"to":"0x1","data":"0xbb"}), serde_json::json!("0x10")];
        // key B first although it was recorded second: order across keys does not matter
        assert_eq!(t.call_raw("eth_call", &pb).unwrap().0.as_deref(), Some("0x02"));
        // same key is served in recorded order
        assert_eq!(t.call_raw("eth_call", &pa).unwrap().0.as_deref(), Some("0x01"));
        assert_eq!(t.call_raw("eth_call", &pa).unwrap().0.as_deref(), Some("0x03"));
        assert_eq!(t.miss_count, 0);
    }

    #[test]
    fn tape_miss_is_counted_and_returned_as_rpc_error() {
        let mut t = tape_from_lines(&[
            r#"{"method":"eth_gasPrice","params":[],"result":"0x5"}"#,
        ]);
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0x5"));
        // second identical call: tape exhausted => miss, surfaced as RPC error (not a hard Err)
        let (res, err) = t.call_raw("eth_gasPrice", &[]).unwrap();
        assert!(res.is_none());
        assert!(err.unwrap().starts_with("TAPE_MISS"));
        // unknown key
        let (res, err) = t.call_raw("eth_call", &[serde_json::json!("x")]).unwrap();
        assert!(res.is_none() && err.is_some());
        assert_eq!(t.miss_count, 2);
        assert_eq!(t.remaining_count(), 0);
    }

    #[test]
    fn tape_id_matching_matches_id_regardless_of_order() {
        let mut t = tape_from_lines(&[
            r#"{"id":2,"method":"eth_gasPrice","params":[],"result":"0x2222"}"#,
            r#"{"id":1,"method":"eth_gasPrice","params":[],"result":"0x1111"}"#,
        ]);
        // Query id 1 first, even though id 2 is recorded first
        t.set_call_id(Some(1));
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0x1111"));
        // Query id 2 second
        t.set_call_id(Some(2));
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0x2222"));
        assert_eq!(t.miss_count, 0);
        assert_eq!(t.remaining_count(), 0);
        assert!(t.tape_has_ids());
        assert_eq!(t.fallback_count(), 0);
        assert_eq!(t.total_lookups(), 2);
        assert_eq!(t.fallback_rate(), 0.0);
    }

    #[test]
    fn tape_id_matching_falls_back_to_fifo_when_id_absent() {
        // Entries have NO id (like old tapes)
        let mut t = tape_from_lines(&[
            r#"{"method":"eth_gasPrice","params":[],"result":"0xaaaa"}"#,
            r#"{"method":"eth_gasPrice","params":[],"result":"0xbbbb"}"#,
        ]);
        assert!(!t.tape_has_ids());
        // Calling with set_call_id falls back cleanly to FIFO
        t.set_call_id(Some(42));
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0xaaaa"));
        t.set_call_id(Some(99));
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0xbbbb"));
        assert_eq!(t.miss_count, 0);
        assert_eq!(t.remaining_count(), 0);
        assert_eq!(t.fallback_count(), 2);
        assert_eq!(t.total_lookups(), 2);
        assert_eq!(t.fallback_rate(), 1.0);
    }

    #[test]
    fn tape_id_matching_counts_fallbacks_when_id_mismatched() {
        // Tape with IDs
        let mut t = tape_from_lines(&[
            r#"{"id":1,"method":"eth_gasPrice","params":[],"result":"0x1111"}"#,
            r#"{"id":2,"method":"eth_gasPrice","params":[],"result":"0x2222"}"#,
        ]);
        assert!(t.tape_has_ids());

        // First call with matching ID -> no fallback
        t.set_call_id(Some(1));
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0x1111"));
        assert_eq!(t.fallback_count(), 0);
        assert_eq!(t.total_lookups(), 1);

        // Second call with mismatched ID -> falls back to FIFO (served record 2)
        t.set_call_id(Some(999));
        assert_eq!(t.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(), Some("0x2222"));
        assert_eq!(t.fallback_count(), 1);
        assert_eq!(t.total_lookups(), 2);
        assert_eq!(t.fallback_rate(), 0.5);
    }
}
