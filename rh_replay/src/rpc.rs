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
}

/// Recorded tape entry.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TapeRecord {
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
}

/// TapeRpc: reads tools/hotpath_oracle tapes and serves ordered responses.
/// TAPE_MISS is a hard error.
pub struct TapeRpc {
    entries_by_key: HashMap<(String, String), VecDeque<TapeRecord>>,
    pub calls: Vec<(String, Vec<serde_json::Value>)>,
    pub total_loaded: usize,
}

impl TapeRpc {
    pub fn new() -> Self {
        Self {
            entries_by_key: HashMap::new(),
            calls: Vec::new(),
            total_loaded: 0,
        }
    }

    pub fn from_file<P: AsRef<Path>>(path: P) -> Result<Self, RpcError> {
        let p = path.as_ref();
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
            let canonical = canonical_json(&serde_json::Value::Array(rec.params.clone()));
            let key = (rec.method.clone(), canonical);
            tape.entries_by_key.entry(key).or_default().push_back(rec);
            tape.total_loaded += 1;
        }
        Ok(tape)
    }

    pub fn remaining_count(&self) -> usize {
        self.entries_by_key.values().map(|q| q.len()).sum()
    }
}

impl Default for TapeRpc {
    fn default() -> Self {
        Self::new()
    }
}

impl RpcClient for TapeRpc {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[serde_json::Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        self.calls.push((method.to_string(), params.to_vec()));
        let canonical = canonical_json(&serde_json::Value::Array(params.to_vec()));
        let key = (method.to_string(), canonical.clone());

        let q = self.entries_by_key.get_mut(&key);
        let entry = match q {
            Some(queue) if !queue.is_empty() => queue.pop_front().unwrap(),
            _ => {
                return Err(RpcError::TapeMiss(format!(
                    "TAPE_MISS: {} with params {}",
                    method, canonical
                )));
            }
        };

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
            let err_str = if let Some(s) = e.as_str() {
                s.to_string()
            } else {
                e.to_string()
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
            "0x4d3d39e"
        ]);
        let s = canonical_json(&obj);
        assert_eq!(s, r#"[{"data":"0xabc","to":"0x123"},"0x4d3d39e"]"#);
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
}
