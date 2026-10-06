//! Census-only end-of-run state dump (`final_state.json.gz`).
//!
//! Written once, after ingest has been stopped and before the process exits; never on the hot path.

use flate2::write::GzEncoder;
use flate2::Compression;
use rh_replay::pipeline::{pid_key, Pipeline};
use rh_replay::types::{format_address, PoolId, RuntimeWatchlist};
use ruint::aliases::U256;
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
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
                // tick-table verification data (read-only): exactly the window values the quoter uses
                let ts = if w.tick_spacing > 0 { w.tick_spacing } else { meta.tick_spacing.unwrap_or(0).max(1) };
                let cur = pl.store.states.get(pid).and_then(|st| st.tick).or(w.tick);
                o.insert("tick_spacing".into(), json!(ts));
                if let Some(cur) = cur {
                    o.insert("tick_sample".into(), json!(tick_sample(&w.ticks, cur)));
                    let (bm, derived) = bitmap_sample(&w.ticks, cur, ts);
                    o.insert("bitmap_sample".into(), bm);
                    if derived {
                        o.insert("bitmap_derived".into(), json!(true));
                    }
                }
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


/// Up to 8 nearest initialized ticks strictly below `cur` (nearest first) followed by up to 8 at-or-above
/// (nearest first), with the window's own liquidity_net values (decimal strings).
pub fn tick_sample(ticks: &BTreeMap<i32, i128>, cur: i32) -> Vec<Value> {
    let below = ticks.range(..cur).rev().take(8);
    let above = ticks.range(cur..).take(8);
    below
        .chain(above)
        .map(|(t, net)| json!({"tick": t, "liquidity_net": net.to_string()}))
        .collect()
}

/// tickBitmap words for word indices center-1, center, center+1 where
/// compressed = floor(cur / ts) (floor, not truncation) and word = compressed >> 8 (arithmetic).
/// The window stores no bitmap words, so they are derived from its initialized-tick set
/// (returns `derived = true`). Ticks not aligned to the spacing are ignored.
pub fn bitmap_sample(ticks: &BTreeMap<i32, i128>, cur: i32, ts: i32) -> (Value, bool) {
    let ts = ts.max(1);
    let center = cur.div_euclid(ts).div_euclid(256);
    let mut words: BTreeMap<i32, U256> = BTreeMap::new();
    for w in (center - 1)..=(center + 1) {
        words.insert(w, U256::ZERO);
    }
    for t in ticks.keys() {
        if t.rem_euclid(ts) != 0 {
            continue;
        }
        let idx = t.div_euclid(ts);
        let word = idx.div_euclid(256);
        let bit = idx.rem_euclid(256) as usize;
        if let Some(v) = words.get_mut(&word) {
            *v |= U256::from(1u8) << bit;
        }
    }
    let mut m = Map::new();
    for (w, v) in words {
        m.insert(w.to_string(), json!(v.to_string()));
    }
    (Value::Object(m), true)
}

#[cfg(test)]
mod tick_tests {
    use super::*;

    fn win() -> BTreeMap<i32, i128> {
        // ts = 60: compressed indices -300, -257, -256, -255, -1, 0, 1, 255, 256
        [-300, -257, -256, -255, -1, 0, 1, 255, 256]
            .iter()
            .map(|c| (c * 60, (*c as i128) * 1000 - 7))
            .collect()
    }

    #[test]
    fn tick_sample_nearest_below_and_at_or_above() {
        let t = tick_sample(&win(), 0); // current tick 0: tick 0 is "at-or-above"
        let ticks: Vec<i64> = t.iter().map(|v| v["tick"].as_i64().unwrap()).collect();
        // below, nearest first: -60, -15300(-255), -15360(-256), -15420(-257), -18000(-300); then above: 0, 60, 15300, 15360
        assert_eq!(ticks, vec![-60, -15300, -15360, -15420, -18000, 0, 60, 15300, 15360]);
        assert_eq!(t[0]["liquidity_net"], "-1007");
        assert_eq!(t[5]["liquidity_net"], "-7");
    }

    #[test]
    fn tick_sample_caps_at_eight_each_side() {
        let m: BTreeMap<i32, i128> = (-20..20).map(|i| (i * 10, i as i128)).collect();
        let t = tick_sample(&m, 5);
        assert_eq!(t.len(), 16);
        assert_eq!(t[0]["tick"], 0);   // nearest below
        assert_eq!(t[7]["tick"], -70);
        assert_eq!(t[8]["tick"], 10);  // nearest above
        assert_eq!(t[15]["tick"], 80);
    }

    #[test]
    fn bitmap_uses_floor_for_negative_compressed_ticks() {
        // cur=-30, ts=60: floor(-30/60) = -1 -> word -1 (truncation would give 0 -> word 0)
        let (v, derived) = bitmap_sample(&win(), -30, 60);
        assert!(derived);
        let m = v.as_object().unwrap();
        let keys: Vec<&str> = m.keys().map(|k| k.as_str()).collect();
        assert_eq!(keys.len(), 3);
        assert!(m.contains_key("-2") && m.contains_key("-1") && m.contains_key("0"), "{keys:?}");
        // word -1 holds compressed -256..-1 -> bits 0..255: -256 -> bit 0, -255 -> bit 1, -1 -> bit 255
        let w_m1: U256 = m["-1"].as_str().unwrap().parse().unwrap();
        let expect = (U256::from(1u8) << 0usize) | (U256::from(1u8) << 1usize) | (U256::from(1u8) << 255usize);
        assert_eq!(w_m1, expect);
        // word -2 holds compressed -512..-257: -300 -> bit 212, -257 -> bit 255
        let w_m2: U256 = m["-2"].as_str().unwrap().parse().unwrap();
        assert_eq!(w_m2, (U256::from(1u8) << 212usize) | (U256::from(1u8) << 255usize));
        // word 0 holds compressed 0..255: 0 -> bit 0, 1 -> bit 1, 255 -> bit 255
        let w0: U256 = m["0"].as_str().unwrap().parse().unwrap();
        assert_eq!(w0, (U256::from(1u8) << 0usize) | (U256::from(1u8) << 1usize) | (U256::from(1u8) << 255usize));
    }

    #[test]
    fn bitmap_word_boundary_at_positive_edge() {
        // cur compressed 255 (tick 15300..15359) is word 0; neighbours -1,0,1; compressed 256 lands in word 1 bit 0
        let (v, _) = bitmap_sample(&win(), 15330, 60);
        let m = v.as_object().unwrap();
        assert!(m.contains_key("-1") && m.contains_key("0") && m.contains_key("1"));
        let w1: U256 = m["1"].as_str().unwrap().parse().unwrap();
        assert_eq!(w1, U256::from(1u8));
    }
}
