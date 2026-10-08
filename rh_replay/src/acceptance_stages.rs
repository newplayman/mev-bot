//! Offline-only paired stage accounting; nested inclusive values must never be summed.
use std::{cell::{Cell, RefCell}, time::Instant};

#[derive(Clone, Copy)]
pub enum Stage {
    Residual = 0,
    RecordedJobReplay,
    WorkerPump,
    WorkerInstall,
    ApplyLogState,
    PairClosure,
    FingerprintBuild,
    PairFingerprint,
    Candidate,
    QuoteEstimate,
    PairTrace,
    FpInput,
    FpJson,
    FpKeccak,
}

const N: usize = 14;
const NAMES: [&str; N] = [
    "batch_residual",
    "recorded_job_replay_including_tape_rpc_decode",
    "worker_pump",
    "worker_install",
    "apply_log_state",
    "pair_closure",
    "fingerprint_build",
    "pair_fingerprint",
    "candidate",
    "quote_estimate",
    "pair_trace",
    "fp_input_value",
    "fp_json_stream",
    "fp_keccak",
];

#[derive(Clone, Copy, Default, serde::Serialize)]
pub struct Counter {
    pub calls: u64,
    pub inclusive_ns: u64,
    pub exclusive_ns: u64,
}

#[derive(Clone, Copy)]
pub struct Snapshot {
    pub measured_whole_ns: u64,
    pub counters: [Counter; N],
}

impl serde::Serialize for Snapshot {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let stages: std::collections::BTreeMap<_, _> = NAMES
            .iter()
            .enumerate()
            .map(|(i, name)| (*name, self.counters[i]))
            .collect();
        serde::Serialize::serialize(
            &serde_json::json!({
                "measured_whole_ns": self.measured_whole_ns,
                "stages": stages,
                "scope": "same batch paired wall-clock stages; exclusive disjoint, inclusive nested; profiling overhead included"
            }),
            serializer,
        )
    }
}

struct Frame {
    stats: [Counter; N],
    stack: Vec<Stage>,
    last: Instant,
    start: Instant,
}

thread_local! {
    static ENABLED: Cell<bool> = const { Cell::new(false) };
    static FRAME: RefCell<Option<Frame>> = const { RefCell::new(None) };
}

pub fn set_enabled(v: bool) {
    ENABLED.with(|e| e.set(v));
}

pub fn is_enabled() -> bool {
    ENABLED.with(|e| e.get())
}

fn account(f: &mut Frame, now: Instant) {
    let delta = now.duration_since(f.last).as_nanos().min(u64::MAX as u128) as u64;
    if let Some(stage) = f.stack.last() {
        f.stats[*stage as usize].exclusive_ns += delta;
    }
    f.last = now;
}

pub struct Scope {
    stage: Stage,
    start: Option<Instant>,
}

impl Scope {
    #[inline]
    pub fn new(stage: Stage) -> Self {
        let start = FRAME.with(|f| {
            let mut slot = f.borrow_mut();
            if let Some(frame) = slot.as_mut() {
                let now = Instant::now();
                account(frame, now);
                frame.stack.push(stage);
                Some(now)
            } else {
                None
            }
        });
        Self { stage, start }
    }
}

impl Drop for Scope {
    #[inline]
    fn drop(&mut self) {
        if let Some(start) = self.start {
            FRAME.with(|f| {
                if let Some(frame) = f.borrow_mut().as_mut() {
                    let now = Instant::now();
                    account(frame, now);
                    frame.stack.pop();
                    let c = &mut frame.stats[self.stage as usize];
                    c.calls += 1;
                    c.inclusive_ns += now.duration_since(start).as_nanos().min(u64::MAX as u128) as u64;
                }
            });
        }
    }
}

pub fn measure<R>(evaluate: impl FnOnce() -> R) -> (R, Option<Snapshot>) {
    if !ENABLED.with(Cell::get) {
        return (evaluate(), None);
    }
    struct Restore(Option<Frame>);
    impl Drop for Restore {
        fn drop(&mut self) {
            FRAME.with(|f| *f.borrow_mut() = self.0.take());
        }
    }
    let now = Instant::now();
    let restore = Restore(FRAME.with(|f| {
        f.borrow_mut().replace(Frame {
            stats: [Counter::default(); N],
            stack: vec![Stage::Residual],
            last: now,
            start: now,
        })
    }));
    let result = evaluate();
    let snapshot = FRAME.with(|f| {
        let mut slot = f.borrow_mut();
        let frame = slot.as_mut().unwrap();
        let now = Instant::now();
        account(frame, now);
        Snapshot {
            measured_whole_ns: now.duration_since(frame.start).as_nanos().min(u64::MAX as u128) as u64,
            counters: frame.stats,
        }
    });
    drop(restore);
    (result, Some(snapshot))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nested_stages_partition_same_whole() {
        set_enabled(true);
        let (_, data) = measure(|| {
            let _outer = Scope::new(Stage::Candidate);
            std::thread::sleep(std::time::Duration::from_millis(1));
            {
                let _inner = Scope::new(Stage::QuoteEstimate);
                std::thread::sleep(std::time::Duration::from_millis(1));
            }
        });
        set_enabled(false);
        let data = serde_json::to_value(data.unwrap()).unwrap();
        let stages = data["stages"].as_object().unwrap();
        let sum: u64 = stages.values().map(|s| s["exclusive_ns"].as_u64().unwrap()).sum();
        assert_eq!(sum, data["measured_whole_ns"].as_u64().unwrap());
        assert!(
            data["stages"]["candidate"]["inclusive_ns"].as_u64().unwrap()
                > data["stages"]["candidate"]["exclusive_ns"].as_u64().unwrap()
        );
        assert!(FRAME.with(|f| f.borrow().is_none()));
    }

    #[test]
    fn unwind_restores_and_disabled_is_empty() {
        set_enabled(true);
        let _ = std::panic::catch_unwind(|| {
            measure(|| {
                let _scope = Scope::new(Stage::WorkerInstall);
                panic!("test")
            })
        });
        assert!(FRAME.with(|f| f.borrow().is_none()));
        set_enabled(false);
        assert!(measure(|| 1).1.is_none());
    }
}
