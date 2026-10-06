//! Census-only end-of-run state dump (`final_state.json.gz`).
//!
//! Written once, after ingest has been stopped and before the process exits; never on the hot path.

use flate2::write::GzEncoder;
use flate2::Compression;
use rh_replay::pipeline::{pid_key, Pipeline};
use rh_replay::types::{format_address, PoolId, RuntimeWatchlist};
use serde_json::{json, Map, Value};
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;

/// Why the shadow run stopped.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopReason {
    Duration,
    CtrlC,
    Error,
}

impl StopReason {
    pub fn as_str(self) -> &'static str {
        match self {
            StopReason::Duration => "duration",
            StopReason::CtrlC => "ctrl_c",
            StopReason::Error => "error",
        }
    }
}

/// Block-boundary bookkeeping for the global `last_applied_block`.
#[derive(Debug, Clone, Copy, Default)]
pub struct BlockProgress {
    /// Block of the last log fed to the pipeline.
    pub last_block: Option<u64>,
    /// True once a log of a later block was observed (so `last_block` is known to be complete).
    pub boundary_seen: bool,
}

impl BlockProgress {
    /// (L, last_block_complete, partial_block)
    pub fn resolve(&self) -> (Option<u64>, bool, Option<u64>) {
        match self.last_block {
            None => (None, true, None),
            Some(b) if self.boundary_seen => (Some(b), true, None),
            Some(b) => (b.checked_sub(1), false, Some(b)),
        }
    }
}

fn pool_venue(is_v3: bool, is_v4: bool) -> &'static str {
    if is_v4 {
        "v4"
    } else if is_v3 {
        "v3"
    } else {
        "v2"
    }
}

/// Build the final-state document. Pure read of pipeline state.
pub fn build_final_state(
    pl: &Pipeline<'_>,
    wl: &RuntimeWatchlist,
    progress: BlockProgress,
    touched_in_block: &[String],
    stop_reason: StopReason,
    written_at_ns: u64,
) -> Value {
    let (l, complete, partial) = progress.resolve();
    let mut pools = Map::new();
    for (pid, meta) in wl.pool_meta.iter() {
        let key = pid_key(pid);
        let mut o = Map::new();
        o.insert("pool".into(), json!(key));
        o.insert("venue".into(), json!(pool_venue(meta.is_v3, meta.is_v4)));
        o.insert("is_v4".into(), json!(meta.is_v4));
        o.insert("hooks".into(), json!(meta.hooks.map(|h| format_address(&h))));
        o.insert("factory".into(), json!(meta.factory.map(|f| format_address(&f))));
        match pl.store.states.get(pid) {
            Some(st) => {
                o.insert("last_applied_block".into(), json!(st.block_number));
                o.insert("log_index".into(), json!(st.log_index));
                o.insert("update_count".into(), json!(st.update_count));
                o.insert("reserve_source_block".into(), json!(st.reserve_source_block));
                if st.reserve_source_block.is_some_and(|b| b != st.block_number) {
                    o.insert("reserve_from_snapshot".into(), json!(true));
                }
                if let Some(v) = st.reserve0 {
                    o.insert("reserve0".into(), json!(v.to_string()));
                }
                if let Some(v) = st.reserve1 {
                    o.insert("reserve1".into(), json!(v.to_string()));
                }
                if let Some(v) = st.sqrt_price_x96 {
                    o.insert("sqrt_price_x96".into(), json!(v.to_string()));
                }
                if let Some(v) = st.tick {
                    o.insert("tick".into(), json!(v));
                }
                if let Some(v) = st.liquidity {
                    o.insert("liquidity".into(), json!(v.to_string()));
                }
            }
            None => {
                o.insert("last_applied_block".into(), Value::Null);
            }
        }
        if let Some(we) = pl.lss.windows.get(&key) {
            let w = &we.window;
            o.insert("window_initialized".into(), json!(w.initialized));
            if w.initialized {
                o.insert("window_tick_lo".into(), json!(w.min_observed_tick));
                o.insert("window_tick_hi".into(), json!(w.max_observed_tick));
            }
            o.insert("window_pinned_block".into(), json!(w.pinned_block));
            o.insert("window_last_refresh_block".into(), json!(w.last_refresh_block));
            // `applied_event_ids` is pruned by the window code (4096-entry cap), so this is the
            // latest applied (block, logIndex) among the retained ids: a diagnostic lower bound.
            o.insert(
                "window_last_event_block".into(),
                json!(we.applied_event_ids.iter().map(|(b, _)| *b).max()),
            );
            o.insert(
                "window_applied_event_max_block".into(),
                json!(w.applied_event_max_block),
            );
            if let Some(v) = w.sqrt_price_x96 {
                o.insert("window_sqrt_price_x96".into(), json!(v.to_string()));
            }
            if let Some(v) = w.tick {
                o.insert("window_tick".into(), json!(v));
            }
            if let Some(v) = w.liquidity {
                o.insert("window_liquidity".into(), json!(v.to_string()));
            }
        } else if meta.is_v3 || meta.is_v4 {
            o.insert("window_initialized".into(), json!(false));
        }
        if !complete && touched_in_block.iter().any(|t| *t == key) {
            o.insert("touched_in_partial_block".into(), json!(true));
        }
        pools.insert(pool_json_key(pid), Value::Object(o));
    }

    let mut top = Map::new();
    top.insert("last_applied_block".into(), json!(l));
    top.insert("last_block_complete".into(), json!(complete));
    if let Some(p) = partial {
        top.insert("partial_block".into(), json!(p));
    }
    if !complete {
        top.insert("partial_block_touched_pools".into(), json!(touched_in_block));
    }
    top.insert("stop_reason".into(), json!(stop_reason.as_str()));
    top.insert("final_state_written_at_ns".into(), json!(written_at_ns));
    top.insert("pools".into(), Value::Object(pools));
    Value::Object(top)
}

fn pool_json_key(pid: &PoolId) -> String {
    pid_key(pid)
}

/// Write the document as gzip-compressed JSON.
pub fn write_final_state(path: &Path, doc: &Value) -> std::io::Result<()> {
    let f = File::create(path)?;
    let mut enc = GzEncoder::new(BufWriter::new(f), Compression::default());
    serde_json::to_writer(&mut enc, doc)?;
    enc.write_all(b"\n")?;
    let mut w = enc.finish()?;
    w.flush()?;
    Ok(())
}

pub fn now_wall_ns() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::SystemTime::UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0)
}

/// Open the tape recorder unless `--no-tape` was given (then no tape file is created).
pub fn open_tape(
    out_dir: &Path,
    no_tape: bool,
) -> std::io::Result<Option<crate::recording_rpc::SharedTapeRecorder>> {
    if no_tape {
        return Ok(None);
    }
    crate::recording_rpc::SharedTapeRecorder::from_path(out_dir.join("tape.jsonl.gz")).map(Some)
}
