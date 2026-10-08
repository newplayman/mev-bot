use feed_shadow_live::auto_driver::{AutoFeedDriver, SequenceHeightMap};
use feed_shadow_live::automatic_prefetch::{AutomaticPrefetchJob, AutomaticPrefetchWorker};
use feed_shadow_live::hot_runtime::{
    BackgroundCanonicalWorker, BackgroundCommand, HotPredictionWorker, MissingReadsetRequest,
};
use feed_shadow_live::hot_state::HotStateCache;
use feed_shadow_live::{ObservationState, PrefetchBridge, MAX_LINE_BYTES};
use serde::Serialize;
#[path = "causal_input.rs"]
mod causal_input;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashSet, VecDeque};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{
    atomic::{AtomicBool, AtomicUsize, Ordering},
    Arc, RwLock,
};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

enum PrefetchEngine {
    Hot {
        worker: HotPredictionWorker,
        bg_worker: BackgroundCanonicalWorker,
        #[allow(dead_code)]
        cache: Arc<RwLock<HotStateCache>>,
        bootstrap_started: Arc<AtomicBool>,
    },
    Cold(AutomaticPrefetchWorker),
}

impl PrefetchEngine {
    fn try_submit(&self, job: AutomaticPrefetchJob) -> Result<(), String> {
        match self {
            Self::Hot { worker, .. } => worker.try_submit(job).map_err(str::to_string),
            Self::Cold(c) => c.try_submit(job),
        }
    }

    fn try_result(
        &self,
    ) -> Result<feed_shadow_live::automatic_prefetch::AutomaticPrefetchResult, mpsc::TryRecvError>
    {
        match self {
            Self::Hot { worker, .. } => worker.try_result(),
            Self::Cold(c) => c.try_result(),
        }
    }

    fn seed_from_feed(&self, job: &AutomaticPrefetchJob) {
        if let Self::Hot {
            bg_worker,
            cache,
            bootstrap_started,
            ..
        } = self
        {
            let empty = cache.try_read().map(|g| g.is_empty()).unwrap_or(false);
            if empty
                && bootstrap_started
                    .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
                    .is_ok()
            {
                if bg_worker
                    .submit_command(BackgroundCommand::BootstrapSeed {
                        job: job.clone(),
                        in_flight: bootstrap_started.clone(),
                    })
                    .is_err()
                {
                    bootstrap_started.store(false, Ordering::SeqCst);
                }
            }
        }
    }

    fn on_head(
        &self,
        number: u64,
        hash: alloy_primitives::B256,
        parent_hash: alloy_primitives::B256,
        timestamp: u64,
        received_mono_ns: u64,
    ) {
        if let Self::Hot { bg_worker, .. } = self {
            let _ = bg_worker.submit_command(BackgroundCommand::NewHeadDiff {
                number,
                hash,
                parent_hash,
                timestamp,
                received_mono_ns,
            });
        }
    }

    fn shutdown_and_drain(
        self,
    ) -> Vec<feed_shadow_live::automatic_prefetch::AutomaticPrefetchResult> {
        match self {
            Self::Hot {
                worker, bg_worker, ..
            } => {
                bg_worker.shutdown();
                worker.shutdown_and_drain()
            }
            Self::Cold(mut c) => c.shutdown_and_drain(),
        }
    }
}

const P4_DEFAULT: &str = "/data/census_work/P4_WINDOW";
const PIPE_BACKLOG_LIMIT: Duration = Duration::from_secs(1);
const CHANNELS_READY_TIMEOUT: Duration = Duration::from_secs(15);
const MAPPING_READY_TIMEOUT: Duration = Duration::from_secs(15);
const RUNNER_MAX_RUNTIME_SECS: u64 = 1830; // 15s readiness + 1800s collector + 15s drain
const MISMATCH_STOP_NS: u64 = 30_000_000_000;

fn continuous_mismatch_expired(started_ns: u64, now_ns: u64) -> bool {
    now_ns.saturating_sub(started_ns) >= MISMATCH_STOP_NS
}
const MAX_QUEUED_BYTES: usize = 32 * 1024 * 1024;
const BASE_COLLECTOR: &str = include_str!("../collector_readonly.py");
const SUCCESSOR_PROBE: &str = include_str!("../../feed_arbos_probe/successor_probe.py");
const SUCCESSOR_PROBE_COMMON: &str = include_str!("../../feed_arbos_probe/probe.py");
fn channels_ready_timed_out(has_collector: bool, channels_ready: bool, elapsed: Duration) -> bool {
    has_collector && !channels_ready && elapsed > CHANNELS_READY_TIMEOUT
}

const SUCCESSOR_PROBE_BOOTSTRAP: &str = r#"import os,sys,types
fd=sys.stdin.fileno()
def read_source():
    line=bytearray()
    while not line.endswith(b"\n"):
        part=os.read(fd,1)
        if not part: raise SystemExit(70)
        line.extend(part)
    n=int(line)
    source=bytearray()
    while len(source)<n:
        part=os.read(fd,n-len(source))
        if not part: raise SystemExit(71)
        source.extend(part)
    return bytes(source)
common=read_source()
module=types.ModuleType("probe")
module.__file__="probe.py"
sys.modules["probe"]=module
exec(compile(common,"probe.py","exec"),module.__dict__)
source=read_source()
sys.argv=["successor_probe.py","--observer-control-fd","0"]
namespace={"__name__":"__main__","__file__":"successor_probe.py"}
exec(compile(bytes(source),"successor_probe.py","exec"),namespace,namespace)
"#;

fn runner_deadline_secs(capture_secs: u64) -> u64 {
    capture_secs
        .saturating_add(CHANNELS_READY_TIMEOUT.as_secs())
        .saturating_add(15)
}
fn runner_deadline_expired(elapsed: Duration, capture_secs: u64) -> bool {
    elapsed >= Duration::from_secs(runner_deadline_secs(capture_secs))
}

#[derive(Clone, Debug)]
struct PendingFeedHealth {
    sequence: u64,
    hash: Option<String>,
    source_mono_ns: Option<u64>,
}

#[derive(Clone, Debug)]
struct ObservedHeadHealth {
    number: u64,
    hash: String,
    parent_hash: String,
    raw: Value,
    source_mono_ns: u64,
    received_mono_ns: u64,
}

/// Runtime health-only sequence/height mapping. It is learned exclusively from
/// equal feed outer block hashes and canonical-linked newHeads; it never amends
/// the feed-arrival simulation input.
#[derive(Default)]
struct FeedHeadHealth {
    feeds: BTreeMap<u64, PendingFeedHealth>,
    heads: BTreeMap<u64, ObservedHeadHealth>,
    pending: VecDeque<u64>,
    mapping_offset: Option<i64>,
    epoch: u64,
    mapping_samples: usize,
    overdue_matched: Option<(u64, u64)>,
    mapping_locked_received_mono_ns: Option<u64>,
}

impl FeedHeadHealth {
    fn observe_feed(&mut self, event: &Value, received_mono_ns: u64) -> Result<(), String> {
        let raw = parse_embedded_json(event, "raw")?;
        let seq = raw
            .pointer("/messages/0/sequenceNumber")
            .and_then(Value::as_u64)
            .or_else(|| event.get("seq").and_then(Value::as_u64))
            .ok_or("feed sequence missing for runtime health mapping")?;
        let hash = [
            "/blockHash",
            "/block_hash",
            "/header/blockHash",
            "/header/block_hash",
            "/messages/0/blockHash",
            "/messages/0/block_hash",
        ]
        .iter()
        .find_map(|path| raw.pointer(path).and_then(Value::as_str))
        .filter(|s| valid_hash_string(s))
        .map(str::to_ascii_lowercase);
        let feed = PendingFeedHealth {
            sequence: seq,
            hash,
            source_mono_ns: event.get("mono_ns").and_then(Value::as_u64),
        };
        if let Some(previous) = self.feeds.insert(seq, feed) {
            if previous.hash != self.feeds.get(&seq).and_then(|f| f.hash.clone()) {
                self.epoch = self.epoch.saturating_add(1);
                self.mapping_offset = None;
                self.mapping_samples = 0;
                self.mapping_locked_received_mono_ns = None;
                self.overdue_matched = None;
            }
        }
        if !self.pending.contains(&seq) {
            self.pending.push_back(seq);
        }
        while self.feeds.len() > 4096 {
            if let Some(first) = self.feeds.keys().next().copied() {
                self.feeds.remove(&first);
                self.pending.retain(|s| *s != first);
            }
        }
        self.reconcile(received_mono_ns)
    }

    fn observe_head(&mut self, event: &Value, received_mono_ns: u64) -> Result<(), String> {
        let raw = parse_embedded_json(event, "raw")?;
        let header = raw
            .pointer("/params/result")
            .or_else(|| raw.pointer("/result"))
            .ok_or("newHeads result missing for runtime health mapping")?;
        let number = event
            .get("block_number")
            .and_then(Value::as_u64)
            .or_else(|| parse_quantity(header.get("number")))
            .ok_or("newHeads number missing for runtime health mapping")?;
        let hash = header
            .get("hash")
            .and_then(Value::as_str)
            .filter(|s| valid_hash_string(s))
            .ok_or("newHeads hash missing/invalid")?
            .to_ascii_lowercase();
        let parent_hash = header
            .get("parentHash")
            .and_then(Value::as_str)
            .filter(|s| valid_hash_string(s))
            .ok_or("newHeads parentHash missing/invalid")?
            .to_ascii_lowercase();
        let source_mono_ns = event
            .get("mono_ns")
            .and_then(Value::as_u64)
            .ok_or("newHeads original mono_ns missing")?;
        if let Some(old) = self.heads.get(&number) {
            if old.hash != hash {
                self.epoch = self.epoch.saturating_add(1);
                self.heads.clear();
                self.mapping_offset = None;
                self.mapping_samples = 0;
                self.mapping_locked_received_mono_ns = None;
                self.overdue_matched = None;
            }
        }
        self.heads.insert(
            number,
            ObservedHeadHealth {
                number,
                hash,
                parent_hash,
                raw,
                source_mono_ns,
                received_mono_ns,
            },
        );
        while self.heads.len() > 256 {
            if let Some(first) = self.heads.keys().next().copied() {
                self.heads.remove(&first);
            }
        }
        self.reconcile(received_mono_ns)
    }

    fn reconcile(&mut self, received_mono_ns: u64) -> Result<(), String> {
        let mut pairs = Vec::new();
        for feed in self.feeds.values() {
            let Some(hash) = feed.hash.as_ref() else {
                continue;
            };
            if let Some(head) = self.heads.values().find(|head| &head.hash == hash) {
                if let Some(feed_mono) = feed.source_mono_ns {
                    let delay = head.source_mono_ns.saturating_sub(feed_mono);
                    if delay > 2_000_000_000
                        && self.overdue_matched.is_none_or(|(_, old)| delay > old)
                    {
                        self.overdue_matched = Some((feed.sequence, delay));
                    }
                }
                pairs.push((
                    feed.sequence,
                    head.number,
                    head.hash.clone(),
                    head.parent_hash.clone(),
                ));
                self.pending.retain(|seq| *seq != feed.sequence);
            }
        }
        pairs.sort_by_key(|p| p.0);
        let mut candidate = None;
        for window in pairs.windows(3) {
            let linked = window[1].0 == window[0].0 + 1
                && window[2].0 == window[1].0 + 1
                && window[1].1 == window[0].1 + 1
                && window[2].1 == window[1].1 + 1
                && window[1].3 == window[0].2
                && window[2].3 == window[1].2;
            if linked {
                let offset = i64::try_from(window[0].1)
                    .ok()
                    .and_then(|h| {
                        i64::try_from(window[0].0)
                            .ok()
                            .and_then(|s| h.checked_sub(s))
                    })
                    .ok_or("runtime mapping offset overflow")?;
                if candidate.is_some_and(|old| old != offset) {
                    return Err("runtime sequence-height mapping is non-unique/reorged".into());
                }
                candidate = Some(offset);
            }
        }
        if let Some(offset) = candidate {
            if self.mapping_offset.is_some_and(|old| old != offset) {
                return Err("runtime sequence-height mapping changed after lock".into());
            }
            if self.mapping_offset.is_none() {
                self.mapping_locked_received_mono_ns = Some(received_mono_ns);
            }
            self.mapping_offset = Some(offset);
            self.mapping_samples = pairs.len();
        } else {
            self.overdue_matched = None;
        }
        Ok(())
    }

    fn causal_parent_context(
        &self,
        event: &Value,
        received_mono_ns: u64,
    ) -> (
        Option<u64>,
        bool,
        Option<causal_input::CachedHeader>,
        Option<causal_input::CachedHeader>,
    ) {
        let seq = event.get("seq").and_then(Value::as_u64);
        let mapped_height = seq.and_then(|s| {
            let offset = self.mapping_offset?;
            let value = i64::try_from(s).ok()?.checked_add(offset)?;
            u64::try_from(value).ok()
        });
        let locked_before_feed = self.mapping_offset.is_some()
            && self
                .mapping_locked_received_mono_ns
                .is_some_and(|locked| locked < received_mono_ns);
        let Some(parent_number) = mapped_height.and_then(|height| height.checked_sub(1)) else {
            return (mapped_height, locked_before_feed, None, None);
        };
        let parent = self.heads.get(&parent_number);
        let previous = parent_number
            .checked_sub(1)
            .and_then(|number| self.heads.get(&number));
        let (Some(parent), Some(previous)) = (parent, previous) else {
            return (mapped_height, locked_before_feed, None, None);
        };
        if parent.received_mono_ns >= received_mono_ns
            || previous.received_mono_ns >= received_mono_ns
        {
            return (mapped_height, locked_before_feed, None, None);
        }
        let to_cached = |head: &ObservedHeadHealth| causal_input::CachedHeader {
            raw: head.raw.clone(),
            received_mono_ns: head.received_mono_ns,
            source_mono_ns: head.source_mono_ns,
        };
        (
            mapped_height,
            locked_before_feed,
            Some(to_cached(parent)),
            Some(to_cached(previous)),
        )
    }

    fn pending_overdue(&self, now_mono_ns: u64) -> Option<(u64, u64)> {
        self.pending_overdue_all(now_mono_ns)
            .into_iter()
            .max_by_key(|(_, age)| *age)
    }

    fn pending_overdue_all(&self, now_mono_ns: u64) -> Vec<(u64, u64)> {
        if self.mapping_offset.is_none() {
            return Vec::new();
        }
        self.pending
            .iter()
            .filter_map(|seq| {
                let feed = self.feeds.get(seq)?;
                let age = feed
                    .source_mono_ns
                    .and_then(|since| now_mono_ns.checked_sub(since))
                    .unwrap_or(u64::MAX);
                (age > 2_000_000_000).then_some((*seq, age))
            })
            .collect()
    }

    fn late_matched_block(&self, head: &Value) -> Option<(u64, Option<u64>, String, u64)> {
        let hash = head
            .get("block_hash")
            .and_then(Value::as_str)?
            .to_ascii_lowercase();
        let number = head.get("block_number").and_then(Value::as_u64);
        let head_mono = head.get("mono_ns").and_then(Value::as_u64)?;
        self.feeds.values().find_map(|feed| {
            let feed_hash = feed.hash.as_ref()?;
            let feed_mono = feed.source_mono_ns?;
            let age = head_mono.checked_sub(feed_mono)?;
            (feed_hash == &hash && age > 2_000_000_000).then_some((
                feed.sequence,
                number,
                hash.clone(),
                age,
            ))
        })
    }

    /// Suppress generic head silence only when recent feeds are covered by
    /// exact mapped heads, the canonical head chain extends that covered tip,
    /// and any newer unmatched feed is still within the strict pending window.
    /// Feed-to-head pending age remains enforced independently by `pending_overdue`.
    fn matched_tip_covers_head_silence(&self, now_mono_ns: u64) -> bool {
        if self.mapping_offset.is_none() || self.mapping_samples < 3 {
            return false;
        }
        let Some(offset) = self.mapping_offset else {
            return false;
        };
        let Some((latest_height, head)) = self.heads.iter().next_back() else {
            return false;
        };
        let latest_height = *latest_height;
        let matched_tip = self.feeds.iter().rev().find_map(|(seq, feed)| {
            let mapped_height = i64::try_from(*seq)
                .ok()?
                .checked_add(offset)
                .and_then(|height| u64::try_from(height).ok())?;
            let mapped_head = self.heads.get(&mapped_height)?;
            (feed.hash.as_ref() == Some(&mapped_head.hash)
                && feed.source_mono_ns.is_some_and(|mono| mono > 0)
                && mapped_head.source_mono_ns > 0)
                .then_some((*seq, mapped_height))
        });
        let Some((matched_tip_seq, matched_tip_height)) = matched_tip else {
            return false;
        };

        // Every retained feed that maps into the observed head range must have
        // an exact hash match; the head chain may then extend beyond that tip.
        let Some(first_head_height) = self.heads.keys().next().copied() else {
            return false;
        };
        for (seq, feed) in &self.feeds {
            let Some(mapped_height) = i64::try_from(*seq)
                .ok()
                .and_then(|seq| seq.checked_add(offset))
                .and_then(|height| u64::try_from(height).ok())
            else {
                return false;
            };
            if (first_head_height..=latest_height).contains(&mapped_height) {
                let Some(mapped_head) = self.heads.get(&mapped_height) else {
                    return false;
                };
                if feed.hash.as_ref() != Some(&mapped_head.hash) {
                    return false;
                }
            }
        }

        // Require every head after the last feed-matched tip to form a
        // contiguous canonical parent-hash chain through the latest head.
        if matched_tip_height > latest_height {
            return false;
        }
        let Some(mut previous) = self.heads.get(&matched_tip_height) else {
            return false;
        };
        if matched_tip_height < latest_height {
            let Some(first_child_height) = matched_tip_height.checked_add(1) else {
                return false;
            };
            for height in first_child_height..=latest_height {
                let Some(next) = self.heads.get(&height) else {
                    return false;
                };
                if next.number != height || next.parent_hash != previous.hash {
                    return false;
                }
                previous = next;
            }
        }
        if previous.hash != head.hash {
            return false;
        }

        self.pending.iter().all(|seq| {
            if *seq <= matched_tip_seq {
                return false;
            }
            let Some(feed) = self.feeds.get(seq) else {
                return false;
            };
            let Some(hash) = feed.hash.as_ref() else {
                return false;
            };
            let Some(source_mono_ns) = feed.source_mono_ns else {
                return false;
            };
            let Some(mapped_height) = i64::try_from(*seq)
                .ok()
                .and_then(|seq| seq.checked_add(offset))
                .and_then(|height| u64::try_from(height).ok())
            else {
                return false;
            };
            mapped_height > latest_height
                && !hash.is_empty()
                && now_mono_ns
                    .checked_sub(source_mono_ns)
                    .is_some_and(|age| age <= 2_000_000_000)
        })
    }

    fn missing_hash_count(&self) -> usize {
        self.feeds.values().filter(|f| f.hash.is_none()).count()
    }
}

fn suppress_head_silence_for_matched_idle(
    state: &ObservationState,
    health: &FeedHeadHealth,
    now_mono_ns: u64,
) -> bool {
    state.channels_ready
        && state.same_host_clock
        && health.matched_tip_covers_head_silence(now_mono_ns)
}

fn parse_embedded_json(event: &Value, key: &str) -> Result<Value, String> {
    let value = event
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("{key} missing/not string"))?;
    serde_json::from_str(value).map_err(|e| format!("{key} JSON invalid: {e}"))
}

fn valid_hash_string(value: &str) -> bool {
    value.len() == 66
        && value.starts_with("0x")
        && value[2..].bytes().all(|b| b.is_ascii_hexdigit())
}

fn parse_quantity(value: Option<&Value>) -> Option<u64> {
    let value = value?;
    value
        .as_u64()
        .or_else(|| u64::from_str_radix(value.as_str()?.strip_prefix("0x")?, 16).ok())
}

#[derive(Debug)]
enum StreamMessage {
    Line {
        source: &'static str,
        bytes: Vec<u8>,
    },
    Error {
        source: &'static str,
        message: String,
    },
    Eof {
        source: &'static str,
    },
}

#[cfg(target_os = "linux")]
fn mono_ns(_start: Instant) -> u64 {
    #[repr(C)]
    struct Timespec {
        tv_sec: i64,
        tv_nsec: i64,
    }
    unsafe extern "C" {
        fn clock_gettime(clock_id: i32, tp: *mut Timespec) -> i32;
    }
    let mut ts = Timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    let rc = unsafe { clock_gettime(1, &mut ts) }; // CLOCK_MONOTONIC on Linux
    assert_eq!(rc, 0, "CLOCK_MONOTONIC unavailable; fail closed");
    (ts.tv_sec as u64)
        .saturating_mul(1_000_000_000)
        .saturating_add(ts.tv_nsec as u64)
}
#[cfg(not(target_os = "linux"))]
fn mono_ns(start: Instant) -> u64 {
    start.elapsed().as_nanos().min(u64::MAX as u128) as u64
}
fn wall_ns() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos()
}
fn emit<T: Serialize>(value: &T) -> io::Result<()> {
    let mut o = io::stdout().lock();
    serde_json::to_writer(&mut o, value)?;
    o.write_all(b"\n")?;
    o.flush()
}
fn p4_present(path: &str) -> bool {
    std::path::Path::new(path).exists()
}

fn root_usage_pct() -> Option<u8> {
    let out = Command::new("df").args(["-P", "/"]).output().ok()?;
    if !out.status.success() {
        return None;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let line = text.lines().last()?;
    let pct = line
        .split_whitespace()
        .find(|v| v.ends_with('%'))?
        .trim_end_matches('%')
        .parse::<u8>()
        .ok()?;
    Some(pct)
}

fn safe_collector_body() -> Result<String, String> {
    let body = BASE_COLLECTOR.to_owned();
    if body.contains("args.p4_window_path=''") || body.contains("class T006Collector") {
        return Err("collector T006 exemption survived source trimming".into());
    }
    Ok(body)
}

fn start_collector(inputs_dir: &str, p4_path: &str) -> Result<Child, String> {
    let script = safe_collector_body()?;
    let mut child = Command::new("python3")
        .args([
            "-u",
            "-",
            "--duration",
            "1800",
            "--inputs-dir",
            inputs_dir,
            "--sample-target",
            "0",
            "--max-rps",
            "1.0",
            "--p4-window-path",
            p4_path,
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env(
            "FEED_SHADOW_STOP_BEFORE_UTC",
            std::env::var("FEED_SHADOW_STOP_BEFORE_UTC").unwrap_or_default(),
        )
        .env(
            "FEED_SHADOW_RETRY_AUTHORIZATION_TAG",
            std::env::var("FEED_SHADOW_RETRY_AUTHORIZATION_TAG").unwrap_or_default(),
        )
        .spawn()
        .map_err(|e| format!("start python3 collector: {e}"))?;
    let mut stdin = child.stdin.take().ok_or("collector stdin unavailable")?;
    stdin
        .write_all(script.as_bytes())
        .map_err(|e| format!("write in-memory collector source: {e}"))?;
    drop(stdin);
    Ok(child)
}

fn start_successor_probe(
    p4_path: &str,
    ready_event: &Value,
) -> Result<(Child, ChildStdin), String> {
    if p4_present(p4_path) {
        return Err("P4_WINDOW_PRESENT_BEFORE_PROBE".into());
    }
    match root_usage_pct() {
        Some(used) if used > 85 => {
            return Err(format!("ROOT_DISK_OVER_85_PERCENT_BEFORE_PROBE:{used}"))
        }
        None => return Err("ROOT_USAGE_UNAVAILABLE_BEFORE_PROBE".into()),
        _ => {}
    }
    spawn_inmemory_successor_probe(SUCCESSOR_PROBE, ready_event)
}

fn spawn_inmemory_successor_probe(
    source: &str,
    ready_event: &Value,
) -> Result<(Child, ChildStdin), String> {
    spawn_inmemory_successor_probe_with_tail(source, ready_event, &[])
}

fn spawn_inmemory_successor_probe_with_tail(
    source: &str,
    ready_event: &Value,
    tail: &[u8],
) -> Result<(Child, ChildStdin), String> {
    let mut child = Command::new("python3")
        .args(["-B", "-u", "-c", SUCCESSOR_PROBE_BOOTSTRAP])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .spawn()
        .map_err(|e| format!("start in-memory ArbOS tx0 probe: {e}"))?;
    let mut stdin = child
        .stdin
        .take()
        .ok_or("successor probe stdin unavailable")?;
    let setup = (|| -> Result<(), String> {
        let mut payload =
            Vec::with_capacity(SUCCESSOR_PROBE_COMMON.len() + source.len() + tail.len() + 128);
        writeln!(payload, "{}", SUCCESSOR_PROBE_COMMON.len()).map_err(|e| e.to_string())?;
        payload.extend_from_slice(SUCCESSOR_PROBE_COMMON.as_bytes());
        writeln!(payload, "{}", source.len()).map_err(|e| e.to_string())?;
        payload.extend_from_slice(source.as_bytes());
        serde_json::to_writer(&mut payload, ready_event).map_err(|e| e.to_string())?;
        payload.push(b'\n');
        payload.extend_from_slice(tail);
        stdin.write_all(&payload).map_err(|e| e.to_string())?;
        stdin.flush().map_err(|e| e.to_string())?;
        Ok(())
    })();
    if let Err(error) = setup {
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
    Ok((child, stdin))
}

fn read_child_lines(
    mut stdout: impl Read + Send + 'static,
    source: &'static str,
    tx: mpsc::SyncSender<StreamMessage>,
    backlog: Arc<AtomicBool>,
    queued_bytes: Arc<AtomicUsize>,
    child_pid: Option<u32>,
) {
    thread::spawn(move || {
        let mut reader = BufReader::new(&mut stdout);
        loop {
            let mut line = Vec::new();
            let mut capped = reader.by_ref().take((MAX_LINE_BYTES + 1) as u64);
            match capped.read_until(b'\n', &mut line) {
                Ok(0) => {
                    send_bounded(&tx, StreamMessage::Eof { source }, &backlog, child_pid);
                    break;
                }
                Ok(_) if line.len() > MAX_LINE_BYTES => {
                    send_bounded(
                        &tx,
                        StreamMessage::Error {
                            source,
                            message: "line exceeds 16 MiB".into(),
                        },
                        &backlog,
                        child_pid,
                    );
                    break;
                }
                Ok(_) => {
                    let line_bytes = line.len();
                    let before = queued_bytes.fetch_add(line_bytes, Ordering::SeqCst);
                    if before.saturating_add(line_bytes) > MAX_QUEUED_BYTES {
                        queued_bytes.fetch_sub(line_bytes, Ordering::SeqCst);
                        backlog.store(true, Ordering::SeqCst);
                        stop_collector(child_pid);
                        break;
                    }
                    if !send_bounded(
                        &tx,
                        StreamMessage::Line {
                            source,
                            bytes: line,
                        },
                        &backlog,
                        child_pid,
                    ) {
                        queued_bytes.fetch_sub(line_bytes, Ordering::SeqCst);
                        break;
                    }
                }
                Err(e) => {
                    send_bounded(
                        &tx,
                        StreamMessage::Error {
                            source,
                            message: format!("pipe read: {e}"),
                        },
                        &backlog,
                        child_pid,
                    );
                    break;
                }
            }
        }
    });
}

fn send_bounded<T>(
    tx: &mpsc::SyncSender<T>,
    mut message: T,
    backlog: &AtomicBool,
    child_pid: Option<u32>,
) -> bool {
    let blocked_at = Instant::now();
    loop {
        match tx.try_send(message) {
            Ok(()) => return true,
            Err(mpsc::TrySendError::Disconnected(_)) => return false,
            Err(mpsc::TrySendError::Full(returned)) => {
                message = returned;
                if blocked_at.elapsed() > PIPE_BACKLOG_LIMIT {
                    backlog.store(true, Ordering::SeqCst);
                    stop_collector(child_pid);
                    return false;
                }
                thread::sleep(Duration::from_millis(10));
            }
        }
    }
}

#[cfg(unix)]
fn stop_collector(pid: Option<u32>) {
    if let Some(pid) = pid {
        unsafe extern "C" {
            fn kill(pid: i32, signal: i32) -> i32;
        }
        unsafe {
            let _ = kill(pid as i32, 15);
        } // SIGTERM this runner's own collector child only
    }
}
#[cfg(not(unix))]
fn stop_collector(_pid: Option<u32>) {}

fn make_successor_ready_event(
    start: &Value,
    channels_ready: &Value,
    received_mono_ns: u64,
) -> Value {
    json!({
        "schema":"feed_shadow_live.event.v1",
        "kind":"observed",
        "received_mono_ns":received_mono_ns,
        "clock_domain":"host_monotonic",
        "collector":channels_ready,
        "collector_start":start,
        "observer_health":{"status":"active","channels":["feed","8548logs"],"sequence":1},
    })
}

fn write_successor_heartbeat(
    input: &mut ChildStdin,
    sequence: u64,
    head: &Value,
) -> Result<(), String> {
    let mono_ns = head
        .get("mono_ns")
        .and_then(Value::as_u64)
        .ok_or_else(|| "collector head is missing source mono_ns".to_string())?;
    let heartbeat = json!({
        "kind":"observer_health",
        "status":"active",
        "sequence":sequence,
        "head_mono_ns":mono_ns,
        "head_number":head.get("block_number"),
        "head_hash":head.get("block_hash"),
        "clock_domain":"collector_host_monotonic",
    });
    serde_json::to_writer(&mut *input, &heartbeat).map_err(|e| e.to_string())?;
    input.write_all(b"\n").map_err(|e| e.to_string())?;
    input.flush().map_err(|e| e.to_string())
}

fn successor_probe_event_envelope(record: Value, received_mono_ns: u64) -> Value {
    json!({
        "schema":"feed_shadow_live.event.v1",
        "kind":"observed",
        "source":"successor_probe",
        "received_mono_ns":received_mono_ns,
        "clock_domain":"host_monotonic",
        "probe":record,
    })
}

fn process_events(
    rx: mpsc::Receiver<StreamMessage>,
    tx: mpsc::SyncSender<StreamMessage>,
    mut child: Option<Child>,
    p4_path: &str,
    same_host_candidate: bool,
    launch_probe: bool,
    sequence_mapping: Option<SequenceHeightMap>,
    backlog: Arc<AtomicBool>,
    queued_bytes: Arc<AtomicUsize>,
    cold_diagnostic: bool,
) -> Result<(), String> {
    let started = Instant::now();
    let mut state = ObservationState::new(false);
    let mut prefetch = PrefetchBridge::default();
    let mut collector_start: Option<Value> = None;
    let mut auto_feed = AutoFeedDriver::new(sequence_mapping);
    let mut feed_head_health = FeedHeadHealth::default();
    let mut channels_ready_mono_ns: Option<u64> = None;
    let mut mapping_health_error: Option<String> = None;
    let mut mapping_announced = false;
    let mut mismatch_started: Option<(u64, String)> = None;
    let mut discarded_sequences: HashSet<u64> = HashSet::new();
    let mut probe: Option<Child> = None;
    let mut probe_control: Option<ChildStdin> = None;
    let mut probe_health_sequence = 1_u64;
    let rpc_guard_active = Arc::new(AtomicBool::new(false));
    let worker_guard_active = rpc_guard_active.clone();
    let worker_p4_path = p4_path.to_string();
    let mut automatic_prefetch: Option<PrefetchEngine> = if launch_probe {
        if cold_diagnostic {
            Some(PrefetchEngine::Cold(AutomaticPrefetchWorker::spawn(
                worker_p4_path.clone(),
                Arc::new(move || {
                    if !worker_guard_active.load(Ordering::SeqCst) {
                        return Err("observer health gate is not active".into());
                    }
                    if p4_present(&worker_p4_path) {
                        return Err("P4_WINDOW_PRESENT".into());
                    }
                    match root_usage_pct() {
                        Some(used) if used <= 85 => Ok(()),
                        Some(used) => Err(format!("ROOT_DISK_OVER_85_PERCENT:{used}")),
                        None => Err("ROOT_USAGE_UNAVAILABLE".into()),
                    }
                }),
            )))
        } else {
            let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
            let (missing_tx, missing_rx) = mpsc::sync_channel::<MissingReadsetRequest>(16);
            let bg_guard_active = rpc_guard_active.clone();
            let bg_p4_path = p4_path.to_string();
            let bg_worker = BackgroundCanonicalWorker::spawn(
                cache.clone(),
                Arc::new(move || {
                    if !bg_guard_active.load(Ordering::SeqCst) {
                        return Err("bg health gate is not active".into());
                    }
                    if p4_present(&bg_p4_path) {
                        return Err("P4_WINDOW_PRESENT".into());
                    }
                    match root_usage_pct() {
                        Some(used) if used <= 85 => Ok(()),
                        Some(used) => Err(format!("ROOT_DISK_OVER_85_PERCENT:{used}")),
                        None => Err("ROOT_USAGE_UNAVAILABLE".into()),
                    }
                }),
                feed_shadow_live::rpc_adapter::Loopback8547Rpc::default(),
            );
            let observed_identity = bg_worker.observed_identity();
            let hot_worker = HotPredictionWorker::spawn_with_observed_identity(
                cache.clone(),
                observed_identity,
                Some(missing_tx),
            );
            let bootstrap_started = Arc::new(AtomicBool::new(false));
            let missing_commands = bg_worker.command_sender();
            thread::Builder::new()
                .name("missing-readset-bridge".into())
                .spawn(move || {
                    while let Ok(req) = missing_rx.recv() {
                        if missing_commands
                            .try_send(BackgroundCommand::MissingReadset(req))
                            .is_err()
                        { /* bounded queue: drop and count as a miss */
                        }
                    }
                })
                .expect("spawn bounded missing-readset bridge");
            Some(PrefetchEngine::Hot {
                worker: hot_worker,
                bg_worker,
                cache,
                bootstrap_started,
            })
        }
    } else {
        None
    };
    let mut end_seen = false;
    let mut input_closed = false;
    let mut next_disk_check = Instant::now();
    let mut cached_root_usage = if launch_probe {
        root_usage_pct()
    } else {
        Some(0)
    };
    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"runner_start","mono_ns":mono_ns(started),"wall_ns":wall_ns(),"same_host_clock":false,"same_host_clock_candidate":same_host_candidate,"duration_limit_s":RUNNER_MAX_RUNTIME_SECS,"collector_capture_limit_s":1800,"max_line_bytes":MAX_LINE_BYTES,"rpc_methods_allowlist":feed_shadow_live::PREFETCH_RPC_ALLOWLIST,"simulation_status":if cold_diagnostic { "AUTO_FEED_INPUT_DIAGNOSTIC_ONLY" } else { "HOT_STATE_RESIDENT_T009" },"automatic_sampler":"successor_probe_only","legacy_arbos_probe_spawned":false,"collector_rpc_sample_target":0,"sequence_mapping_configured":auto_feed.mapping_configured(),"runtime_hash_mapping_required":same_host_candidate,"retry_authorization_tag":std::env::var("FEED_SHADOW_RETRY_AUTHORIZATION_TAG").ok(),"stop_before_utc":std::env::var("FEED_SHADOW_STOP_BEFORE_UTC").ok()})).map_err(|e| e.to_string())?;
    if p4_present(p4_path) {
        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_AT_START","path":p4_path,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
        if let Some(mut c) = child {
            let _ = c.kill();
            let _ = c.wait();
        }
        return Ok(());
    }
    loop {
        let now = mono_ns(started);
        if let Some(worker) = automatic_prefetch.as_ref() {
            match worker.try_result() {
                Ok(mut result) => {
                    let _ =
                        feed_shadow_live::hot_runtime::mark_prediction_result_received(&mut result);
                    state.record_automatic_worker_result(&result);
                    emit(&result).map_err(|e| e.to_string())?;
                }
                Err(mpsc::TryRecvError::Empty | mpsc::TryRecvError::Disconnected) => {}
            }
        }
        if launch_probe {
            if let Some(ready_ns) = channels_ready_mono_ns {
                if feed_head_health.mapping_offset.is_none()
                    && now.saturating_sub(ready_ns) > MAPPING_READY_TIMEOUT.as_nanos() as u64
                {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"health_unknown","reason":"RUNTIME_SEQUENCE_HEIGHT_MAPPING_NOT_PROVEN","mapping_wait_ns":now.saturating_sub(ready_ns),"matching_pairs":feed_head_health.mapping_samples,"feeds_missing_outer_hash":feed_head_health.missing_hash_count(),"detail":mapping_health_error})).map_err(|e| e.to_string())?;
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"RUNTIME_SEQUENCE_HEIGHT_MAPPING_TIMEOUT","mono_ns":now})).map_err(|e| e.to_string())?;
                    if let Some(c) = child.as_mut() {
                        let _ = c.kill();
                    }
                    if let Some(p) = probe.as_mut() {
                        let _ = p.kill();
                    }
                    break;
                }
                let pending = state
                    .same_host_clock
                    .then(|| feed_head_health.pending_overdue(now))
                    .flatten();
                let generic_lag = state.check_head_lag(now).filter(|_| {
                    !suppress_head_silence_for_matched_idle(&state, &feed_head_health, now)
                });
                let mismatch = if pending.is_some() {
                    Some("FEED_HEAD_PENDING_OVER_2S")
                } else if generic_lag.is_some() {
                    Some("HEAD_SILENCE_OVER_2S")
                } else {
                    None
                };
                if let Some(reason) = mismatch {
                    let started_ns = mismatch_started
                        .as_ref()
                        .map(|(start, _)| *start)
                        .unwrap_or(now);
                    if mismatch_started.is_none() {
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"mismatch_started","started_mono_ns":started_ns,"reason":reason})).map_err(|e| e.to_string())?;
                        mismatch_started = Some((started_ns, reason.to_string()));
                    }
                    for (seq, age) in feed_head_health.pending_overdue_all(now) {
                        if discarded_sequences.insert(seq) {
                            let feed = feed_head_health.feeds.get(&seq);
                            let number = i64::try_from(seq)
                                .ok()
                                .and_then(|s| feed_head_health.mapping_offset?.checked_add(s))
                                .and_then(|h| u64::try_from(h).ok());
                            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"block_discarded","feed_seq":seq,"number":number,"hash":feed.and_then(|f| f.hash.as_deref()),"mono_ns":now,"reason":"FEED_HEAD_PENDING_OVER_2S","age_ns":age})).map_err(|e| e.to_string())?;
                        }
                    }
                    if continuous_mismatch_expired(started_ns, now) {
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"CONTINUOUS_MISMATCH_OVER_30S","mismatch_reason":reason,"started_mono_ns":started_ns,"mono_ns":now})).map_err(|e| e.to_string())?;
                        if let Some(c) = child.as_mut() {
                            let _ = c.kill();
                        }
                        if let Some(p) = probe.as_mut() {
                            let _ = p.kill();
                        }
                        break;
                    }
                } else if let Some((start, reason)) = mismatch_started.take() {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"mismatch_recovered","started_mono_ns":start,"recovered_mono_ns":now,"duration_ns":now.saturating_sub(start),"reason":reason})).map_err(|e| e.to_string())?;
                }
            }
        }
        if channels_ready_timed_out(child.is_some(), state.channels_ready, started.elapsed()) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"CHANNELS_READY_TIMEOUT","timeout_s":CHANNELS_READY_TIMEOUT.as_secs(),"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        // Head silence is evaluated by the shared 2s/30s mismatch state above.
        if backlog.load(Ordering::SeqCst) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"INPUT_PIPE_BACKLOG_OVER_1S","mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if runner_deadline_expired(started.elapsed(), 1800) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"MAX_RUNTIME_WITH_READINESS_AND_DRAIN_MARGIN","capture_limit_s":1800,"runner_limit_s":RUNNER_MAX_RUNTIME_SECS,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if p4_present(p4_path) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_DETECTED","path":p4_path,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if Instant::now() >= next_disk_check {
            next_disk_check = Instant::now() + Duration::from_secs(2);
            cached_root_usage = root_usage_pct();
            match cached_root_usage {
                Some(used) if used > 85 => {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_DISK_OVER_85_PERCENT","root_used_pct":used,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
                    if let Some(c) = child.as_mut() {
                        let _ = c.kill();
                    }
                    if let Some(p) = probe.as_mut() {
                        let _ = p.kill();
                    }
                    break;
                }
                None if child.is_some() => {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_USAGE_UNAVAILABLE","mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
                    if let Some(c) = child.as_mut() {
                        let _ = c.kill();
                    }
                    if let Some(p) = probe.as_mut() {
                        let _ = p.kill();
                    }
                    break;
                }
                _ => {}
            }
        }
        rpc_guard_active.store(
            launch_probe
                && state.channels_ready
                && state.same_host_clock
                && !backlog.load(Ordering::SeqCst)
                && !p4_present(p4_path)
                && cached_root_usage.is_some_and(|used| used <= 85),
            Ordering::SeqCst,
        );
        match rx.recv_timeout(Duration::from_millis(200)) {
            Ok(StreamMessage::Line { source, bytes }) => {
                queued_bytes.fetch_sub(bytes.len(), Ordering::SeqCst);
                let receive = mono_ns(started);
                let event: Value = match serde_json::from_slice(&bytes) {
                    Ok(v) => v,
                    Err(e) => {
                        if source == "successor_probe" {
                            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_protocol_error","source":"successor_probe","error":e.to_string(),"mono_ns":receive})).map_err(|x| x.to_string())?;
                            if let Some(p) = probe.as_mut() {
                                let _ = p.kill();
                            }
                            continue;
                        }
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"protocol_error","source":source,"error":e.to_string(),"mono_ns":receive})).map_err(|x| x.to_string())?;
                        if let Some(c) = child.as_mut() {
                            let _ = c.kill();
                        }
                        if let Some(p) = probe.as_mut() {
                            let _ = p.kill();
                        }
                        break;
                    }
                };
                if source == "successor_probe" {
                    emit(&successor_probe_event_envelope(event, receive))
                        .map_err(|e| e.to_string())?;
                    continue;
                }
                let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
                if kind == "start" && same_host_candidate {
                    state.same_host_clock =
                        event.get("clock_implementation").and_then(Value::as_str)
                            == Some("clock_gettime(CLOCK_MONOTONIC)");
                }
                if kind == "start" {
                    collector_start = Some(event.clone());
                }
                if kind == "channels_ready" {
                    channels_ready_mono_ns = Some(receive);
                }
                state.on_event(&event, receive).map_err(|e| e.to_string())?;
                if kind == "end" {
                    end_seen = true;
                }
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"observed","received_mono_ns":receive,"clock_domain":"host_monotonic","collector":event})).map_err(|e| e.to_string())?;
                if kind == "head" {
                    if launch_probe {
                        let mapping_was_locked = feed_head_health.mapping_offset.is_some();
                        match feed_head_health.observe_head(&event, receive) {
                            Ok(())
                                if feed_head_health.mapping_offset.is_some()
                                    && !mapping_announced =>
                            {
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"runtime_health_mapping","status":"PROVEN_FROM_FEED_OUTER_HASH_AND_CANONICAL_HEADS","mapping_offset":feed_head_health.mapping_offset,"matching_pairs":feed_head_health.mapping_samples,"mono_ns":event.get("mono_ns")})).map_err(|e| e.to_string())?;
                                mapping_announced = true;
                            }
                            Ok(()) => {
                                if mapping_was_locked && feed_head_health.mapping_offset.is_none() {
                                    mapping_announced = false;
                                }
                            }
                            Err(reason) => mapping_health_error = Some(reason),
                        }
                        if state.same_host_clock {
                            if let Some((seq, number, hash, age)) =
                                feed_head_health.late_matched_block(&event)
                            {
                                if discarded_sequences.insert(seq) {
                                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"block_discarded","feed_seq":seq,"number":number,"hash":hash,"mono_ns":receive,"reason":"LATE_HEAD_MATCH_OVER_2S","age_ns":age})).map_err(|e| e.to_string())?;
                                }
                            }
                        }
                    }
                    match auto_feed.observe_head(&event) {
                        Ok(Some(join)) => emit(&join).map_err(|e| e.to_string())?,
                        Ok(None) => {}
                        Err(reason) => emit(&json!({"schema":"feed_shadow_live.auto_input.v1","kind":"head_context_error","reason":reason,"received_mono_ns":receive})).map_err(|e| e.to_string())?,
                    }
                    if let Some(engine) = automatic_prefetch.as_ref() {
                        if let Ok(raw) = parse_embedded_json(&event, "raw") {
                            let header = raw
                                .pointer("/params/result")
                                .or_else(|| raw.pointer("/result"));
                            let number = event
                                .get("block_number")
                                .and_then(Value::as_u64)
                                .or_else(|| parse_quantity(header.and_then(|h| h.get("number"))));
                            let hash = header
                                .and_then(|h| h.get("hash"))
                                .and_then(Value::as_str)
                                .and_then(|s| s.parse::<alloy_primitives::B256>().ok());
                            let parent_hash = header
                                .and_then(|h| h.get("parentHash"))
                                .and_then(Value::as_str)
                                .and_then(|s| s.parse::<alloy_primitives::B256>().ok());
                            let timestamp = header
                                .and_then(|h| h.get("timestamp"))
                                .and_then(|v| parse_quantity(Some(v)))
                                .unwrap_or(0);
                            if let (Some(num), Some(h), Some(ph)) = (number, hash, parent_hash) {
                                engine.on_head(num, h, ph, timestamp, receive);
                            }
                        }
                    }
                    if let Some(control) = probe_control.as_mut() {
                        let next_sequence = probe_health_sequence.saturating_add(1);
                        match write_successor_heartbeat(control, next_sequence, &event) {
                            Ok(()) => {
                                probe_health_sequence = next_sequence;
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"sampler_health_forwarded","source":"successor_probe","sequence":next_sequence,"head_source_mono_ns":event.get("mono_ns"),"head_number":event.get("block_number")})).map_err(|e| e.to_string())?;
                            }
                            Err(reason) => {
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_control_error","source":"successor_probe","reason":reason,"head_source_mono_ns":event.get("mono_ns")})).map_err(|e| e.to_string())?;
                                if let Some(p) = probe.as_mut() {
                                    let _ = p.kill();
                                }
                                probe_control = None;
                            }
                        }
                    }
                }
                if kind == "feed" {
                    if launch_probe {
                        if !state.same_host_clock {
                            mapping_health_error =
                                Some("collector CLOCK_MONOTONIC identity not verified".into());
                        }
                        if let Err(reason) = feed_head_health.observe_feed(&event, receive) {
                            mapping_health_error = Some(reason.clone());
                            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"block_discarded","feed_seq":event.get("seq"),"number":event.get("number"),"hash":event.get("block_hash"),"mono_ns":receive,"reason":"INVALID_BLOCK_FAIL_CLOSED","detail":reason})).map_err(|e| e.to_string())?;
                            continue;
                        }
                    }
                    if state.channels_ready {
                        if launch_probe {
                            let (mapped_height, locked_before_feed, parent, previous) =
                                feed_head_health.causal_parent_context(&event, receive);
                            let candidate = causal_input::assemble_candidate(
                                &event,
                                receive,
                                mapped_height,
                                feed_head_health.mapping_offset,
                                feed_head_health.mapping_samples,
                                locked_before_feed,
                                parent.as_ref(),
                                previous.as_ref(),
                            );
                            emit(&candidate).map_err(|e| e.to_string())?;
                            if let Some(worker) = automatic_prefetch.as_ref() {
                                let sequence_number = candidate
                                    .get("feed_sequence_number")
                                    .and_then(Value::as_u64);
                                let anchor_number = candidate
                                    .pointer("/parent_anchor/number")
                                    .and_then(Value::as_u64);
                                let anchor_hash = candidate
                                    .pointer("/parent_anchor/hash")
                                    .and_then(Value::as_str)
                                    .and_then(|s| s.parse::<alloy_primitives::B256>().ok());
                                let l1_number = candidate
                                    .pointer("/l1_context/l1_block_number")
                                    .and_then(Value::as_u64);
                                match (sequence_number, anchor_number, anchor_hash, l1_number) {
                                    (
                                        Some(sequence_number),
                                        Some(number),
                                        Some(hash),
                                        Some(l1_number),
                                    ) if l1_number > 0
                                        && rpc_guard_active.load(Ordering::SeqCst) =>
                                    {
                                        let job = AutomaticPrefetchJob {
                                            sequence_number,
                                            // Use the collector's original arrival timestamp; channel processing time
                                            // can be delayed by queue/RPC work and must not create positive NET.
                                            feed_received_mono_ns: event
                                                .get("mono_ns")
                                                .and_then(Value::as_u64)
                                                .unwrap_or(0),
                                            anchor: feed_state_mirror::BlockAnchor {
                                                number,
                                                hash,
                                                epoch: feed_head_health.epoch,
                                            },
                                            l1_incoming_block_number: l1_number,
                                            raw_event: event.clone(),
                                            causal_candidate: candidate.clone(),
                                        };
                                        worker.seed_from_feed(&job);
                                        match worker.try_submit(job) {
                                            Ok(()) => emit(&json!({"schema":"feed_shadow_live.automatic_prefetch.v1","kind":"automatic_prefetch_queued","sequence_number":sequence_number,"feed_received_mono_ns":receive,"anchor_number":number,"anchor_hash":format!("{:#x}",hash),"l1_incoming_block_number":l1_number,"worker_count":1,"queue_capacity":feed_shadow_live::automatic_prefetch::AUTOMATIC_PREFETCH_QUEUE_CAPACITY,"same_anchor":true,"simulation_started":false})).map_err(|e| e.to_string())?,
                                            Err(reason) => {
                                                state.record_automatic_skip();
                                                emit(&json!({"schema":"feed_shadow_live.automatic_prefetch.v1","kind":"automatic_prefetch_status","status":reason,"sequence_number":sequence_number,"feed_received_mono_ns":receive,"prediction_counted":false,"net_counted":false})).map_err(|e| e.to_string())?
                                            },
                                        }
                                    }
                                    _ => {
                                        state.record_automatic_skip();
                                        emit(&json!({"schema":"feed_shadow_live.automatic_prefetch.v1","kind":"automatic_prefetch_status","status":"BLOCKED_CAUSAL_ANCHOR_OR_L1_CONTEXT","feed_sequence_number":sequence_number,"feed_received_mono_ns":receive,"prediction_counted":false,"net_counted":false})).map_err(|e| e.to_string())?
                                    }
                                }
                            }
                        } else {
                            emit(&auto_feed.on_feed(&event, receive)).map_err(|e| e.to_string())?;
                        }
                    } else {
                        emit(&json!({"schema":"feed_shadow_live.auto_input.v1","kind":"automatic_input_status","status":"BLOCKED_CHANNELS_NOT_READY","qualified":false,"prediction_counted":false,"net_counted":false,"input_emitted_at_feed_arrival":true,"feed_received_mono_ns":receive,"feed_source_mono_ns":event.get("mono_ns"),"simulation_input":null})).map_err(|e| e.to_string())?;
                    }
                }
                if kind == "channels_ready" && launch_probe && probe.is_none() {
                    let ready = make_successor_ready_event(
                        collector_start.as_ref().unwrap_or(&Value::Null),
                        &event,
                        receive,
                    );
                    let feed_host = ready
                        .pointer("/collector_start/feed_host")
                        .and_then(Value::as_str);
                    if feed_host != Some("feed.mainnet.chain.robinhood.com") {
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_start_skipped","source":"successor_probe","reason":"OBSERVER_FEED_HOST_UNKNOWN_OR_MISMATCH","observed_feed_host":feed_host})).map_err(|e| e.to_string())?;
                    } else if p4_present(p4_path) {
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_BEFORE_PROBE"})).map_err(|e| e.to_string())?;
                        if let Some(c) = child.as_mut() {
                            let _ = c.kill();
                        }
                        break;
                    } else {
                        match start_successor_probe(p4_path, &ready) {
                            Ok((mut p, control)) => {
                                let pid = p.id();
                                let stdout = p.stdout.take().ok_or("probe stdout unavailable")?;
                                read_child_lines(
                                    stdout,
                                    "successor_probe",
                                    tx.clone(),
                                    backlog.clone(),
                                    queued_bytes.clone(),
                                    Some(pid),
                                );
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_started","source":"successor_probe","runtime_limit_s":30,"max_blocks":3,"observer_ready":ready,"control_fd":0,"head_health_source":"collector_original_mono_ns"})).map_err(|e| e.to_string())?;
                                probe = Some(p);
                                probe_control = Some(control);
                                probe_health_sequence = 1;
                            }
                            Err(reason) => {
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_start_skipped","source":"successor_probe","reason":reason})).map_err(|e| e.to_string())?;
                                if reason.starts_with("P4_WINDOW")
                                    || reason.starts_with("ROOT_DISK")
                                    || reason.starts_with("ROOT_USAGE")
                                {
                                    if let Some(c) = child.as_mut() {
                                        let _ = c.kill();
                                    }
                                    break;
                                }
                            }
                        }
                    }
                }
                if kind == "simulation_input" {
                    if state.channels_ready {
                        if let Some(input) = feed_shadow_live::parse_simulation_input(&event) {
                            let result = feed_shadow_live::evaluate_simulation_input(&input);
                            state
                                .on_event(&result, receive)
                                .map_err(|e| e.to_string())?;
                            state.record_internal_simulation_result(&result, receive);
                            emit(&result).map_err(|e| e.to_string())?;
                            match prefetch.plan_for_simulation(&input, &result) {
                                Ok(Some(plan)) => emit(&plan).map_err(|e| e.to_string())?,
                                Ok(None) => {}
                                Err(e) => emit(&json!({"kind":"rpc_plan_error","error":e}))
                                    .map_err(|e| e.to_string())?,
                            }
                        } else {
                            emit(&json!({"kind":"simulation_result","status":"INPUT_ERROR","qualified":false,"reason":"simulation_input.input_missing"})).map_err(|e| e.to_string())?;
                        }
                    } else {
                        emit(&json!({"kind":"simulation_result","status":"REFUSED_BEFORE_CHANNELS_READY","qualified":false})).map_err(|e| e.to_string())?;
                    }
                }
                if kind == "rpc_response_batch" {
                    match prefetch.apply_responses(&event) {
                        Ok(Some((result, input))) => {
                            state
                                .on_event(&result, receive)
                                .map_err(|e| e.to_string())?;
                            state.record_internal_simulation_result(&result, receive);
                            emit(&result).map_err(|e| e.to_string())?;
                            match prefetch.plan_for_simulation(&input, &result) {
                                Ok(Some(plan)) => emit(&plan).map_err(|e| e.to_string())?,
                                Ok(None) => {}
                                Err(e) => emit(&json!({"kind":"rpc_plan_error","error":e}))
                                    .map_err(|e| e.to_string())?,
                            }
                        }
                        Ok(None) => {}
                        Err(e) => emit(&json!({"kind":"rpc_response_error","error":e}))
                            .map_err(|e| e.to_string())?,
                    }
                }
                // Guard evaluation occurs on the supervisor timer so a brief
                // >2s mismatch is logged and discarded before the 30s stop rule.
            }
            Ok(StreamMessage::Error {
                source: "successor_probe",
                message,
            }) => {
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_protocol_error","source":"successor_probe","error":message,"mono_ns":mono_ns(started)})).map_err(|e|e.to_string())?;
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
            }
            Ok(StreamMessage::Error { source, message }) => {
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"protocol_error","source":source,"error":message,"mono_ns":mono_ns(started)})).map_err(|e|e.to_string())?;
                if let Some(c) = child.as_mut() {
                    let _ = c.kill();
                }
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
                break;
            }
            Ok(StreamMessage::Eof {
                source: "successor_probe",
            }) => {
                drop(probe_control.take());
                if let Some(mut p) = probe.take() {
                    if p.try_wait().ok().flatten().is_none() {
                        let _ = p.kill();
                    }
                    let status = p.wait().map_err(|e| e.to_string())?;
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_exit","source":"successor_probe","status":status.code(),"successful":status.success()})).map_err(|e|e.to_string())?;
                }
            }
            Ok(StreamMessage::Eof {
                source: "collector",
            }) => {
                input_closed = true;
                state.closed_early = !state.channels_ready || !end_seen;
                if let Some(c) = child.as_mut() {
                    let _ = c.kill();
                }
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
                break;
            }
            Ok(StreamMessage::Eof { source }) => {
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"protocol_eof","source":source,"mono_ns":mono_ns(started)})).map_err(|e|e.to_string())?;
            }
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => {
                input_closed = true;
                state.closed_early = !state.channels_ready || !end_seen;
                if let Some(c) = child.as_mut() {
                    let _ = c.kill();
                }
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
                break;
            }
        }
    }
    rpc_guard_active.store(false, Ordering::SeqCst);
    if let Some(mut c) = child {
        let status = c.wait().map_err(|e| e.to_string())?;
        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"collector_exit","status":status.code(),"successful":status.success()})).map_err(|e| e.to_string())?;
    }
    if let Some(mut p) = probe {
        drop(probe_control.take());
        let _ = p.kill();
        let status = p.wait().map_err(|e| e.to_string())?;
        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_exit","source":"successor_probe","status":status.code(),"successful":status.success()})).map_err(|e| e.to_string())?;
    }
    if let Some(worker) = automatic_prefetch.take() {
        for result in worker.shutdown_and_drain() {
            state.record_automatic_worker_result(&result);
            let value = serde_json::to_value(result).map_err(|e| e.to_string())?;
            emit(&value).map_err(|e| e.to_string())?;
        }
    }
    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"summary","input_closed":input_closed,"result":state.summary()})).map_err(|e| e.to_string())?;
    Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let launch = args.iter().any(|x| x == "--launch-collector");
    let p4_path = args
        .iter()
        .find_map(|x| x.strip_prefix("--p4-window-path="))
        .unwrap_or(P4_DEFAULT);
    if launch && p4_path != P4_DEFAULT {
        emit(
            &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_PATH_OVERRIDE_REFUSED_IN_LAUNCH_MODE","required_path":P4_DEFAULT,"provided_path":p4_path}),
        )?;
        return Ok(());
    }
    let inputs_dir = args
        .iter()
        .find_map(|x| x.strip_prefix("--inputs-dir="))
        .unwrap_or("/home/ubuntu/rhlive/inputs");
    let sequence_mapping = match args
        .iter()
        .find_map(|x| x.strip_prefix("--sequence-height-evidence-json="))
    {
        Some(path) => {
            let bytes = std::fs::read(path)?;
            if bytes.len() > 1024 * 1024 {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"SEQUENCE_HEIGHT_EVIDENCE_FILE_OVER_1MIB"}),
                )?;
                return Ok(());
            }
            match SequenceHeightMap::from_json(&bytes) {
                Ok(map) => Some(map),
                Err(reason) => {
                    emit(
                        &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"SEQUENCE_HEIGHT_EVIDENCE_INVALID","detail":reason}),
                    )?;
                    return Ok(());
                }
            }
        }
        None => None,
    };
    if args.iter().any(|x| x == "--help" || x == "-h") {
        println!("feed_shadow_live [--launch-collector] [--p4-window-path=PATH] [--inputs-dir=PATH] [--sequence-height-evidence-json=PATH]\nDefault reads a JSONL fake/outer-collector stream on stdin. Launch mode starts the vendored base observer with its T006-only exemption removed and sample-target=0; it opens one official-feed and one 8548 observer connection. Sequence mapping is blocked unless explicit adjacent hash-linked evidence is supplied.");
        return Ok(());
    }
    if p4_present(p4_path) {
        let started = Instant::now();
        emit(
            &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_AT_START","path":p4_path,"mono_ns":mono_ns(started)}),
        )?;
        return Ok(());
    }
    if launch {
        match root_usage_pct() {
            Some(used) if used > 85 => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_DISK_OVER_85_PERCENT","root_used_pct":used}),
                )?;
                return Ok(());
            }
            None => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_USAGE_UNAVAILABLE"}),
                )?;
                return Ok(());
            }
            _ => {}
        }
    }
    let (tx, rx) = mpsc::sync_channel(128);
    let backlog = Arc::new(AtomicBool::new(false));
    let queued_bytes = Arc::new(AtomicUsize::new(0));
    let child = if launch {
        if p4_present(p4_path) {
            emit(
                &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_BEFORE_SPAWN","path":p4_path}),
            )?;
            return Ok(());
        }
        match root_usage_pct() {
            Some(used) if used > 85 => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_DISK_OVER_85_PERCENT_BEFORE_SPAWN","root_used_pct":used}),
                )?;
                return Ok(());
            }
            None => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_USAGE_UNAVAILABLE_BEFORE_SPAWN"}),
                )?;
                return Ok(());
            }
            _ => {}
        }
        let mut c = start_collector(inputs_dir, p4_path).map_err(io::Error::other)?;
        let child_pid = c.id();
        let stdout = c.stdout.take().ok_or("collector stdout unavailable")?;
        read_child_lines(
            stdout,
            "collector",
            tx.clone(),
            backlog.clone(),
            queued_bytes.clone(),
            Some(child_pid),
        );
        Some(c)
    } else {
        let stdin = io::stdin();
        read_child_lines(
            stdin,
            "collector",
            tx.clone(),
            backlog.clone(),
            queued_bytes.clone(),
            None,
        );
        None
    };
    let cold_diagnostic = args.iter().any(|x| x == "--cold-diagnostic");
    // Launch mode is only a same-host candidate; the collector's reported clock implementation must match.
    process_events(
        rx,
        tx,
        child,
        p4_path,
        launch && cfg!(target_os = "linux"),
        launch,
        sequence_mapping,
        backlog,
        queued_bytes,
        cold_diagnostic,
    )
    .map_err(io::Error::other)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn continuous_mismatch_stop_is_strictly_at_thirty_seconds() {
        assert!(!continuous_mismatch_expired(10, 30_000_000_009));
        assert!(continuous_mismatch_expired(10, 30_000_000_010));
        assert!(!continuous_mismatch_expired(30_000_000_010, 1));
    }

    #[test]
    fn channels_ready_has_bounded_startup_grace_only() {
        assert!(!channels_ready_timed_out(
            true,
            false,
            CHANNELS_READY_TIMEOUT
        ));
        assert!(channels_ready_timed_out(
            true,
            false,
            CHANNELS_READY_TIMEOUT + Duration::from_nanos(1)
        ));
        assert!(!channels_ready_timed_out(
            true,
            true,
            CHANNELS_READY_TIMEOUT + Duration::from_secs(1)
        ));
        assert!(!channels_ready_timed_out(
            false,
            false,
            CHANNELS_READY_TIMEOUT + Duration::from_secs(1)
        ));
    }

    #[test]
    fn outer_runtime_leaves_bounded_readiness_and_drain_margin() {
        assert_eq!(runner_deadline_secs(1800), 1830);
        assert_eq!(runner_deadline_secs(1800), RUNNER_MAX_RUNTIME_SECS);
        assert!(!runner_deadline_expired(Duration::from_secs(2), 2));
        assert!(!runner_deadline_expired(Duration::from_secs(31), 2));
        assert!(runner_deadline_expired(Duration::from_secs(32), 2));
    }

    fn health_feed(seq: u64, hash: Option<&str>, mono_ns: u64) -> Value {
        let mut raw = json!({"messages":[{"sequenceNumber":seq}]});
        if let Some(hash) = hash {
            raw["blockHash"] = json!(hash);
        }
        json!({"kind":"feed","seq":seq,"mono_ns":mono_ns,"raw":raw.to_string()})
    }

    fn health_head(number: u64, hash: u8, parent: u8, mono_ns: u64) -> Value {
        let hash = format!("0x{:0>64x}", hash);
        let parent = format!("0x{:0>64x}", parent);
        json!({"kind":"head","block_number":number,"mono_ns":mono_ns,"raw":json!({"params":{"result":{"number":format!("0x{:x}",number),"hash":hash,"parentHash":parent}}}).to_string()})
    }

    #[test]
    fn runtime_mapping_requires_three_feed_hash_matched_linked_heads_and_guards_pending_age() {
        let hashes = [
            "0x0000000000000000000000000000000000000000000000000000000000000001",
            "0x0000000000000000000000000000000000000000000000000000000000000002",
            "0x0000000000000000000000000000000000000000000000000000000000000003",
        ];
        let mut health = FeedHeadHealth::default();
        for i in 0..3 {
            health
                .observe_feed(
                    &health_feed(500 + i as u64, Some(hashes[i]), 100 + i as u64),
                    101 + i as u64,
                )
                .unwrap();
            health
                .observe_head(
                    &health_head(900 + i as u64, (i + 1) as u8, i as u8, 200 + i as u64),
                    201 + i as u64,
                )
                .unwrap();
        }
        assert_eq!(health.mapping_offset, Some(400));
        assert_eq!(health.mapping_samples, 3);
        assert_eq!(health.pending_overdue(2_000_000_000), None);

        health
            .observe_feed(
                &health_feed(
                    503,
                    Some("0x0000000000000000000000000000000000000000000000000000000000000004"),
                    1_000,
                ),
                1_001,
            )
            .unwrap();
        assert_eq!(
            health.pending_overdue(2_000_001_001),
            Some((503, 2_000_000_001))
        );
    }

    fn locked_health_for_idle_tests() -> FeedHeadHealth {
        let hashes = [
            "0x0000000000000000000000000000000000000000000000000000000000000001",
            "0x0000000000000000000000000000000000000000000000000000000000000002",
            "0x0000000000000000000000000000000000000000000000000000000000000003",
        ];
        let mut health = FeedHeadHealth::default();
        for i in 0..3 {
            health
                .observe_feed(
                    &health_feed(500 + i as u64, Some(hashes[i]), 100 + i as u64),
                    101 + i as u64,
                )
                .unwrap();
            health
                .observe_head(
                    &health_head(900 + i as u64, (i + 1) as u8, i as u8, 200 + i as u64),
                    201 + i as u64,
                )
                .unwrap();
        }
        health
    }

    #[test]
    fn matched_idle_tip_suppresses_generic_head_age_after_1140ms() {
        let health = locked_health_for_idle_tests();
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready","mono_ns":1}), 1)
            .unwrap();
        state.on_event(&health_head(902, 3, 2, 200), 200).unwrap();

        let (_, age) = state.check_head_lag(2_140_900_911).unwrap();
        assert_eq!(age, 2_140_900_711);
        assert!(health.matched_tip_covers_head_silence(2_140_900_911));
        assert!(suppress_head_silence_for_matched_idle(
            &state,
            &health,
            2_140_900_911
        ));
        assert_eq!(health.pending_overdue(2_140_900_911), None);
    }

    #[test]
    fn canonical_head_extension_after_all_matched_feeds_suppresses_idle_head_guard() {
        let mut health = locked_health_for_idle_tests();
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready","mono_ns":1}), 1)
            .unwrap();
        let last_child = health_head(903, 4, 3, 300);
        state.on_event(&last_child, 301).unwrap();
        health.observe_head(&last_child, 301).unwrap();

        let now = 2_140_900_911;
        assert!(state.check_head_lag(now).is_some());
        assert_eq!(health.pending_overdue(now), None);
        assert!(suppress_head_silence_for_matched_idle(&state, &health, now));
    }

    #[test]
    fn disconnected_head_extension_does_not_suppress_idle_head_guard() {
        let mut health = locked_health_for_idle_tests();
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready","mono_ns":1}), 1)
            .unwrap();
        let disconnected = health_head(903, 4, 99, 300);
        state.on_event(&disconnected, 301).unwrap();
        health.observe_head(&disconnected, 301).unwrap();

        let now = 2_140_900_911;
        assert!(state.check_head_lag(now).is_some());
        assert!(!suppress_head_silence_for_matched_idle(
            &state, &health, now
        ));
    }

    #[test]
    fn unmatched_feed_over_one_second_keeps_strict_feed_to_head_guard() {
        let mut health = locked_health_for_idle_tests();
        health
            .observe_feed(
                &health_feed(
                    503,
                    Some("0x0000000000000000000000000000000000000000000000000000000000000004"),
                    1_000,
                ),
                1_001,
            )
            .unwrap();
        assert!(!health.matched_tip_covers_head_silence(2_000_001_001));
        assert_eq!(
            health.pending_overdue(2_000_001_001),
            Some((503, 2_000_000_001))
        );
    }

    #[test]
    fn fresh_head_stream_cannot_hide_feed_alive_pending_mapping_lag() {
        let mut health = locked_health_for_idle_tests();
        health
            .observe_feed(
                &health_feed(
                    503,
                    Some("0x0000000000000000000000000000000000000000000000000000000000000004"),
                    10_000,
                ),
                10_001,
            )
            .unwrap();
        health
            .observe_head(&health_head(903, 5, 4, 10_000_000_000), 10_000_000_001)
            .unwrap();
        assert!(!health.matched_tip_covers_head_silence(2_000_010_001));
        assert_eq!(
            health.pending_overdue(2_000_010_001),
            Some((503, 2_000_000_001))
        );
    }

    #[test]
    fn head_stream_before_mapping_does_not_suppress_existing_head_age_guard() {
        let health = FeedHeadHealth::default();
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready","mono_ns":1}), 1)
            .unwrap();
        state.on_event(&health_head(900, 1, 0, 200), 200).unwrap();
        assert_eq!(health.mapping_offset, None);
        assert!(state.check_head_lag(2_000_000_201).is_some());
        assert!(!suppress_head_silence_for_matched_idle(
            &state,
            &health,
            2_000_000_201
        ));
    }

    #[test]
    fn quiet_to_new_feed_twenty_ms_pending_is_not_old_idle_head_lag() {
        let mut health = locked_health_for_idle_tests();
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready","mono_ns":1}), 1)
            .unwrap();
        state.on_event(&health_head(902, 3, 2, 200), 200).unwrap();
        health
            .observe_feed(
                &health_feed(
                    503,
                    Some("0x0000000000000000000000000000000000000000000000000000000000000004"),
                    1_140_000_000,
                ),
                1_140_000_001,
            )
            .unwrap();
        let now = 2_160_000_000;
        assert!(state.check_head_lag(now).is_some());
        assert_eq!(health.pending_overdue(now), None);
        assert!(suppress_head_silence_for_matched_idle(&state, &health, now));

        let overdue = 3_140_000_001;
        assert_eq!(health.pending_overdue(overdue), Some((503, 2_000_000_001)));
        assert!(!suppress_head_silence_for_matched_idle(
            &state, &health, overdue
        ));
    }

    #[test]
    fn late_head_match_over_one_second_is_not_idle_suppressed() {
        let mut health = locked_health_for_idle_tests();
        health
            .observe_feed(
                &health_feed(
                    503,
                    Some("0x0000000000000000000000000000000000000000000000000000000000000004"),
                    1_000,
                ),
                1_001,
            )
            .unwrap();
        health
            .observe_head(&health_head(903, 4, 3, 2_000_001_001), 1_000_001_002)
            .unwrap();
        assert_eq!(health.pending_overdue(2_000_001_003), None);
        assert!(health.matched_tip_covers_head_silence(2_000_001_003));
    }

    #[test]
    fn head_first_hash_match_can_still_be_a_matched_idle_tip() {
        let mut health = locked_health_for_idle_tests();
        health
            .observe_head(&health_head(903, 4, 3, 1_000), 1_001)
            .unwrap();
        health
            .observe_feed(
                &health_feed(
                    503,
                    Some("0x0000000000000000000000000000000000000000000000000000000000000004"),
                    1_100,
                ),
                1_101,
            )
            .unwrap();
        assert_eq!(health.pending_overdue(2_000_000_000), None);
        assert!(health.matched_tip_covers_head_silence(2_000_000_000));
    }

    #[test]
    fn runtime_mapping_does_not_lock_on_unlinked_or_hashless_pairs() {
        let mut health = FeedHeadHealth::default();
        for i in 0..3 {
            health
                .observe_feed(
                    &health_feed(10 + i as u64, None, 10 + i as u64),
                    11 + i as u64,
                )
                .unwrap();
            health
                .observe_head(
                    &health_head(20 + i as u64, (i + 1) as u8, 0, 20 + i as u64),
                    21 + i as u64,
                )
                .unwrap();
        }
        assert_eq!(health.mapping_offset, None);
        assert_eq!(health.missing_hash_count(), 3);
    }

    #[test]
    fn runtime_mapping_detects_overdue_hash_match_even_if_newheads_stays_fresh() {
        let hashes = [
            "0x0000000000000000000000000000000000000000000000000000000000000001",
            "0x0000000000000000000000000000000000000000000000000000000000000002",
            "0x0000000000000000000000000000000000000000000000000000000000000003",
        ];
        let mut health = FeedHeadHealth::default();
        for i in 0..3 {
            health
                .observe_feed(
                    &health_feed(700 + i as u64, Some(hashes[i]), 100 + i as u64),
                    101 + i as u64,
                )
                .unwrap();
            health
                .observe_head(
                    &health_head(
                        1100 + i as u64,
                        (i + 1) as u8,
                        i as u8,
                        1_100_000_200 + 10 * i as u64,
                    ),
                    1_100_000_201 + 10 * i as u64,
                )
                .unwrap();
        }
        assert_eq!(health.mapping_offset, Some(400));
        assert_eq!(health.pending_overdue(2_100_000_203), None);
        assert_eq!(
            health.pending_overdue_all(2_100_000_203),
            Vec::<(u64, u64)>::new()
        );
    }

    #[test]
    fn runtime_mapping_is_available_only_to_feed_arrivals_after_lock() {
        let hashes = [
            "0x0000000000000000000000000000000000000000000000000000000000000001",
            "0x0000000000000000000000000000000000000000000000000000000000000002",
            "0x0000000000000000000000000000000000000000000000000000000000000003",
        ];
        let mut health = FeedHeadHealth::default();
        for i in 0..3 {
            health
                .observe_feed(
                    &health_feed(10 + i as u64, Some(hashes[i]), 100 + i as u64),
                    101 + i as u64,
                )
                .unwrap();
            health
                .observe_head(
                    &health_head(100 + i as u64, (i + 1) as u8, i as u8, 200 + i as u64),
                    201 + i as u64,
                )
                .unwrap();
        }
        let (old_height, old_lock, old_parent, _) =
            health.causal_parent_context(&health_feed(12, Some(hashes[2]), 102), 103);
        assert_eq!(old_height, Some(102));
        assert!(!old_lock);
        assert!(old_parent.is_none());

        let (future_height, future_lock, parent, previous) =
            health.causal_parent_context(&health_feed(13, None, 10_000), 10_001);
        assert_eq!(future_height, Some(103));
        assert!(future_lock);
        assert_eq!(parent.unwrap().received_mono_ns, 203);
        assert_eq!(previous.unwrap().received_mono_ns, 202);
    }

    #[test]
    fn vendored_collector_has_normal_p4_guard_and_no_8547_sampler() {
        let script = safe_collector_body().unwrap();
        assert!(script.contains("check_p4_window(self.guard_path)"));
        assert!(!script.contains("args.p4_window_path=''"));
        assert!(!script.contains("class T006Collector"));
        assert!(!script.contains("eth_getBlockByNumber"));
        assert!(script.contains("\"feed_host\": self.args.feed_host"));
        let source = include_str!("main.rs");
        assert!(source.contains("\"--sample-target\",\n            \"0\""));
        assert!(source.contains("\"--max-rps\",\n            \"1.0\""));
    }

    #[test]
    fn saturated_pipe_is_declared_stop_after_one_second() {
        let (tx, _rx) = mpsc::sync_channel::<u8>(0);
        let backlog = AtomicBool::new(false);
        let mut child = Command::new("python3")
            .args(["-c", "import time; time.sleep(30)"])
            .spawn()
            .expect("start disposable local pipe-race child");
        let start = Instant::now();
        assert!(!send_bounded(&tx, 1, &backlog, Some(child.id())));
        assert!(backlog.load(Ordering::SeqCst));
        assert!(start.elapsed() >= PIPE_BACKLOG_LIMIT);
        assert!(start.elapsed() < Duration::from_secs(2));
        let status = child.wait().unwrap();
        assert!(
            !status.success(),
            "backlogged collector child must be terminated"
        );
    }

    #[test]
    fn fake_successor_probe_receives_ready_and_original_head_heartbeat() {
        let start = json!({"kind":"start","feed_host":"feed.mainnet.chain.robinhood.com"});
        let ready = json!({"kind":"channels_ready","mono_ns":123});
        let handshake = make_successor_ready_event(&start, &ready, 456);
        assert_eq!(handshake["collector"]["kind"], "channels_ready");
        assert_eq!(
            handshake["collector_start"]["feed_host"],
            "feed.mainnet.chain.robinhood.com"
        );
        assert_eq!(handshake["received_mono_ns"], 456);
        assert_eq!(handshake["observer_health"]["status"], "active");
        assert_eq!(handshake["observer_health"]["sequence"], 1);
        let fake_source = r#"
import json,sys
ready=json.loads(sys.stdin.readline())
heartbeat=json.loads(sys.stdin.readline())
assert ready["observer_health"]["channels"] == ["feed", "8548logs"]
assert ready["collector"]["kind"] == "channels_ready"
assert heartbeat["kind"] == "observer_health" and heartbeat["status"] == "active"
assert heartbeat["sequence"] == 2 and heartbeat["head_mono_ns"] == 1_234_567
print(json.dumps({"kind":"head_health","head_progress_observed":True,"head_health_asserted":False}),flush=True)
"#;
        let (mut child, mut control) =
            spawn_inmemory_successor_probe(fake_source, &handshake).unwrap();
        write_successor_heartbeat(
            &mut control,
            2,
            &json!({"mono_ns":1_234_567,"block_number":99,"block_hash":"0xbeef"}),
        )
        .unwrap();
        drop(control);
        let mut output = String::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_string(&mut output)
            .unwrap();
        let status = child.wait().unwrap();
        assert!(status.success());
        let probe_record: Value = serde_json::from_str(output.trim()).unwrap();
        let envelope = successor_probe_event_envelope(probe_record, 789);
        assert_eq!(envelope["source"], "successor_probe");
        assert_eq!(envelope["probe"]["head_health_asserted"], false);
        let state = ObservationState::new(true);
        assert_eq!(state.summary()["feed_count"], 0);
        assert_eq!(state.summary()["actual_trigger_log_count"], 0);
        assert_eq!(state.summary()["qualified_prediction_count"], 0);
        assert_eq!(state.summary()["actual_net_count"], Value::Null);
    }

    #[test]
    fn failed_fake_successor_exit_is_waited_and_not_observation_health() {
        let handshake = make_successor_ready_event(
            &json!({"feed_host":"feed.mainnet.chain.robinhood.com"}),
            &json!({"kind":"channels_ready","mono_ns":1}),
            2,
        );
        let fake_source = "import json,sys; json.loads(sys.stdin.readline()); print(json.dumps({'kind':'probe_stop','reason':'FAKE_ERROR'}),flush=True); sys.exit(2)";
        let (mut child, control) = spawn_inmemory_successor_probe(fake_source, &handshake).unwrap();
        drop(control);
        let mut output = String::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_string(&mut output)
            .unwrap();
        let status = child.wait().unwrap();
        assert_eq!(status.code(), Some(2));
        let state = ObservationState::new(true);
        assert_eq!(state.feed_count, 0);
        assert_eq!(state.head_count, 0);
        assert_eq!(state.cache_miss_count, 0);
    }

    #[test]
    fn vendored_successor_probe_rejects_wrong_feed_handshake_before_rpc() {
        let handshake = make_successor_ready_event(
            &json!({"kind":"start","feed_host":"wrong.example"}),
            &json!({"kind":"channels_ready","mono_ns":1}),
            2,
        );
        // The actual vendored script validates the feed-host handshake before creating an RPC
        // transport. This deliberately invalid event makes the network path unreachable.
        let queued_heartbeat =
            b"{\"kind\":\"observer_health\",\"status\":\"active\",\"sequence\":2}\n";
        let (mut child, control) =
            spawn_inmemory_successor_probe_with_tail(SUCCESSOR_PROBE, &handshake, queued_heartbeat)
                .unwrap();
        drop(control);
        let mut output = String::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_string(&mut output)
            .unwrap();
        let status = child.wait().unwrap();
        assert_eq!(status.code(), Some(1));
        let record: Value = serde_json::from_str(output.trim()).unwrap();
        assert_eq!(record["kind"], "probe_stop");
        assert_eq!(
            record["reason"],
            "OBSERVER_CHANNELS_NOT_READY_OR_HOST_UNKNOWN"
        );
        assert_eq!(record["retry_count"], 0);
        assert!(!output.contains("\"kind\":\"rpc\""));
    }
}
