//! High-resolution per-pair / venue offline diagnostic profiler.
//!
//! Provides granular measurement of pool closure, pair candidates, fingerprint generation,
//! quote grid search, and venue attribution with ZERO runtime cost when disabled.

use std::{
    cell::{Cell, RefCell},
    collections::{BTreeMap, HashMap},
    time::Instant,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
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
    FpInputValue,
    FpJsonStream,
    FpKeccak,
    WindowPrep,
    PrescreenWordStep,
}

pub const STAGE_COUNT: usize = 16;
pub const STAGE_NAMES: [&str; STAGE_COUNT] = [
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
    "window_prep",
    "prescreen_word_step",
];

#[derive(Clone, Copy, Default, Debug, serde::Serialize, serde::Deserialize)]
pub struct StageCounter {
    pub calls: u64,
    pub inclusive_ns: u64,
    pub exclusive_ns: u64,
}

#[derive(Clone, Default, Debug, serde::Serialize, serde::Deserialize)]
pub struct PairProfileRecord {
    pub pair_key: (String, String),
    pub pair_venue_type: String,
    pub cheap_venue: String,
    pub expensive_venue: String,
    pub cheap_tick_count: usize,
    pub expensive_tick_count: usize,
    pub candidate_calls: u64,
    pub candidate_inclusive_ns: u64,
    pub candidate_exclusive_ns: u64,
    pub quote_estimate_calls: u64,
    pub quote_estimate_inclusive_ns: u64,
    pub quote_estimate_exclusive_ns: u64,
    pub window_prep_calls: u64,
    pub window_prep_inclusive_ns: u64,
    pub window_prep_exclusive_ns: u64,
    pub outcome: String,
}

#[derive(Clone, Default, Debug, serde::Serialize, serde::Deserialize)]
pub struct VenueProfileRecord {
    pub venue_combination: String,
    pub pair_count: u64,
    pub candidate_calls: u64,
    pub candidate_exclusive_ns: u64,
    pub quote_calls: u64,
    pub quote_exclusive_ns: u64,
    pub window_prep_calls: u64,
    pub window_prep_exclusive_ns: u64,
    pub total_exclusive_ns: u64,
}

#[derive(Clone, Default, Debug, serde::Serialize, serde::Deserialize)]
pub struct BatchProfileReport {
    pub block: u64,
    pub block_hash: String,
    pub epoch: u64,
    pub pipeline_whole_ns: u64,
    pub touched_pool_count: usize,
    pub closure_pool_count: usize,
    pub token_pairs_expanded_count: usize,
    pub evaluated_pairs_count: usize,
    pub ready_groups_count: usize,
    pub stages: BTreeMap<String, StageCounter>,
    pub pair_profiles: Vec<PairProfileRecord>,
    pub venue_summaries: BTreeMap<String, VenueProfileRecord>,
    pub unmeasured_residual_ns: u64,
}

struct Frame {
    stage_counters: [StageCounter; STAGE_COUNT],
    stack: Vec<Stage>,
    last_mono: Instant,
    start_mono: Instant,

    // Metadata recorded during batch
    block: u64,
    block_hash: [u8; 32],
    epoch: u64,
    touched_pool_count: usize,
    closure_pool_count: usize,
    token_pairs_count: usize,
    ready_groups_count: usize,

    // Per pair tracking
    pair_records: HashMap<(String, String), PairProfileRecord>,
    current_pair: Option<(String, String)>,
}

thread_local! {
    static ENABLED: Cell<bool> = const { Cell::new(false) };
    static FRAME: RefCell<Option<Frame>> = const { RefCell::new(None) };
}

pub fn is_enabled() -> bool {
    ENABLED.with(Cell::get)
}

pub fn set_enabled(v: bool) {
    ENABLED.with(|e| e.set(v));
}

fn account_time(frame: &mut Frame, now: Instant) {
    let delta = now.duration_since(frame.last_mono).as_nanos().min(u64::MAX as u128) as u64;
    if let Some(&top) = frame.stack.last() {
        frame.stage_counters[top as usize].exclusive_ns += delta;

        // Also attribute to current active pair if within candidate/quote/prep
        if let Some(pair_key) = &frame.current_pair {
            if let Some(rec) = frame.pair_records.get_mut(pair_key) {
                match top {
                    Stage::Candidate => rec.candidate_exclusive_ns += delta,
                    Stage::QuoteEstimate => rec.quote_estimate_exclusive_ns += delta,
                    Stage::WindowPrep => rec.window_prep_exclusive_ns += delta,
                    _ => {}
                }
            }
        }
    }
    frame.last_mono = now;
}

pub struct StageScope {
    stage: Stage,
    start: Option<Instant>,
}

impl StageScope {
    #[inline]
    pub fn new(stage: Stage) -> Self {
        if !is_enabled() {
            return Self { stage, start: None };
        }
        let start = FRAME.with(|f| {
            let mut slot = f.borrow_mut();
            if let Some(frame) = slot.as_mut() {
                let now = Instant::now();
                account_time(frame, now);
                frame.stack.push(stage);
                Some(now)
            } else {
                None
            }
        });
        Self { stage, start }
    }
}

impl Drop for StageScope {
    #[inline]
    fn drop(&mut self) {
        if let Some(start) = self.start {
            FRAME.with(|f| {
                if let Some(frame) = f.borrow_mut().as_mut() {
                    let now = Instant::now();
                    account_time(frame, now);
                    frame.stack.pop();
                    let c = &mut frame.stage_counters[self.stage as usize];
                    c.calls += 1;
                    let dur = now.duration_since(start).as_nanos().min(u64::MAX as u128) as u64;
                    c.inclusive_ns += dur;

                    if let Some(pair_key) = &frame.current_pair {
                        if let Some(rec) = frame.pair_records.get_mut(pair_key) {
                            match self.stage {
                                Stage::Candidate => {
                                    rec.candidate_calls += 1;
                                    rec.candidate_inclusive_ns += dur;
                                }
                                Stage::QuoteEstimate => {
                                    rec.quote_estimate_calls += 1;
                                    rec.quote_estimate_inclusive_ns += dur;
                                }
                                Stage::WindowPrep => {
                                    rec.window_prep_calls += 1;
                                    rec.window_prep_inclusive_ns += dur;
                                }
                                _ => {}
                            }
                        }
                    }
                }
            });
        }
    }
}

pub struct PairScope {
    pair_key: Option<(String, String)>,
}

impl PairScope {
    #[inline]
    pub fn empty() -> Self {
        Self { pair_key: None }
    }

    pub fn new(
        pair_key: (String, String),
        pair_venue_type: String,
        cheap_venue: String,
        expensive_venue: String,
        cheap_tick_count: usize,
        expensive_tick_count: usize,
    ) -> Self {
        if !is_enabled() {
            return Self { pair_key: None };
        }
        FRAME.with(|f| {
            let mut slot = f.borrow_mut();
            if let Some(frame) = slot.as_mut() {
                frame.pair_records.entry(pair_key.clone()).or_insert_with(|| {
                    PairProfileRecord {
                        pair_key: pair_key.clone(),
                        pair_venue_type,
                        cheap_venue,
                        expensive_venue,
                        cheap_tick_count,
                        expensive_tick_count,
                        outcome: "UNKNOWN".into(),
                        ..Default::default()
                    }
                });
                frame.current_pair = Some(pair_key.clone());
            }
        });
        Self { pair_key: Some(pair_key) }
    }

    pub fn record_outcome(&self, outcome: &str) {
        if let Some(pair_key) = &self.pair_key {
            FRAME.with(|f| {
                if let Some(frame) = f.borrow_mut().as_mut() {
                    if let Some(rec) = frame.pair_records.get_mut(pair_key) {
                        rec.outcome = outcome.to_string();
                    }
                }
            });
        }
    }
}

impl Drop for PairScope {
    fn drop(&mut self) {
        if self.pair_key.is_some() {
            FRAME.with(|f| {
                if let Some(frame) = f.borrow_mut().as_mut() {
                    frame.current_pair = None;
                }
            });
        }
    }
}

pub fn record_batch_metadata(
    block: u64,
    block_hash: [u8; 32],
    epoch: u64,
    touched: usize,
    closure_pools: usize,
    token_pairs: usize,
    ready_groups: usize,
) {
    if !is_enabled() {
        return;
    }
    FRAME.with(|f| {
        if let Some(frame) = f.borrow_mut().as_mut() {
            frame.block = block;
            frame.block_hash = block_hash;
            frame.epoch = epoch;
            frame.touched_pool_count = touched;
            frame.closure_pool_count = closure_pools;
            frame.token_pairs_count = token_pairs;
            frame.ready_groups_count = ready_groups;
        }
    });
}

pub fn measure_batch<R>(evaluate: impl FnOnce() -> R) -> (R, Option<BatchProfileReport>) {
    if !is_enabled() {
        return (evaluate(), None);
    }
    struct Guard(Option<Frame>);
    impl Drop for Guard {
        fn drop(&mut self) {
            FRAME.with(|f| *f.borrow_mut() = self.0.take());
        }
    }

    let now = Instant::now();
    let initial_frame = Frame {
        stage_counters: [StageCounter::default(); STAGE_COUNT],
        stack: vec![Stage::Residual],
        last_mono: now,
        start_mono: now,
        block: 0,
        block_hash: [0u8; 32],
        epoch: 0,
        touched_pool_count: 0,
        closure_pool_count: 0,
        token_pairs_count: 0,
        ready_groups_count: 0,
        pair_records: HashMap::new(),
        current_pair: None,
    };

    let guard = Guard(FRAME.with(|f| f.borrow_mut().replace(initial_frame)));
    let result = evaluate();

    let report = FRAME.with(|f| {
        let mut slot = f.borrow_mut();
        let frame = slot.as_mut().unwrap();
        let end = Instant::now();
        account_time(frame, end);

        let whole_ns = end.duration_since(frame.start_mono).as_nanos().min(u64::MAX as u128) as u64;

        let mut stages = BTreeMap::new();
        let mut sum_exclusive = 0u64;
        for (i, name) in STAGE_NAMES.iter().enumerate() {
            let c = frame.stage_counters[i];
            sum_exclusive += c.exclusive_ns;
            stages.insert((*name).to_string(), c);
        }

        let unmeasured = whole_ns.saturating_sub(sum_exclusive);

        // Summarize by venue combination
        let mut venue_summaries: BTreeMap<String, VenueProfileRecord> = BTreeMap::new();
        let mut pair_profiles = Vec::new();
        for (_, rec) in frame.pair_records.drain() {
            let v_comb = rec.pair_venue_type.clone();
            let vs = venue_summaries.entry(v_comb.clone()).or_insert_with(|| VenueProfileRecord {
                venue_combination: v_comb,
                ..Default::default()
            });
            vs.pair_count += 1;
            vs.candidate_calls += rec.candidate_calls;
            vs.candidate_exclusive_ns += rec.candidate_exclusive_ns;
            vs.quote_calls += rec.quote_estimate_calls;
            vs.quote_exclusive_ns += rec.quote_estimate_exclusive_ns;
            vs.window_prep_calls += rec.window_prep_calls;
            vs.window_prep_exclusive_ns += rec.window_prep_exclusive_ns;
            vs.total_exclusive_ns += rec.candidate_exclusive_ns + rec.quote_estimate_exclusive_ns + rec.window_prep_exclusive_ns;

            pair_profiles.push(rec);
        }

        pair_profiles.sort_by(|a, b| (b.quote_estimate_exclusive_ns + b.candidate_exclusive_ns).cmp(&(a.quote_estimate_exclusive_ns + a.candidate_exclusive_ns)));

        let eval_pairs_count = pair_profiles.len();

        BatchProfileReport {
            block: frame.block,
            block_hash: hex::encode(frame.block_hash),
            epoch: frame.epoch,
            pipeline_whole_ns: whole_ns,
            touched_pool_count: frame.touched_pool_count,
            closure_pool_count: frame.closure_pool_count,
            token_pairs_expanded_count: frame.token_pairs_count,
            evaluated_pairs_count: eval_pairs_count,
            ready_groups_count: frame.ready_groups_count,
            stages,
            pair_profiles,
            venue_summaries,
            unmeasured_residual_ns: unmeasured,
        }
    });

    drop(guard);
    (result, Some(report))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_profiler_disabled_by_default() {
        assert!(!is_enabled());
        let _s = StageScope::new(Stage::Candidate);
        let (res, rep) = measure_batch(|| 42);
        assert_eq!(res, 42);
        assert!(rep.is_none());
    }

    #[test]
    fn test_profiler_enabled_measures_stages_and_pairs() {
        set_enabled(true);
        let (res, rep) = measure_batch(|| {
            let _s = StageScope::new(Stage::PairClosure);
            std::thread::sleep(std::time::Duration::from_millis(1));
            let _pair = PairScope::new(
                ("poolA".into(), "poolB".into()),
                "uniswap_v3:uniswap_v4".into(),
                "uniswap_v3".into(),
                "uniswap_v4".into(),
                100,
                20,
            );
            {
                let _c = StageScope::new(Stage::Candidate);
                std::thread::sleep(std::time::Duration::from_millis(1));
                {
                    let _q = StageScope::new(Stage::QuoteEstimate);
                    std::thread::sleep(std::time::Duration::from_millis(1));
                }
            }
            _pair.record_outcome("CandidateOrderBuilt");
            100
        });
        set_enabled(false);
        assert_eq!(res, 100);
        let report = rep.expect("should produce report");
        assert!(report.pipeline_whole_ns >= 2_500_000);
        let p_closure = report.stages.get("pair_closure").unwrap();
        assert!(p_closure.exclusive_ns > 0);
        assert_eq!(report.pair_profiles.len(), 1);
        let p0 = &report.pair_profiles[0];
        assert_eq!(p0.outcome, "CandidateOrderBuilt");
        assert!(p0.quote_estimate_exclusive_ns > 0);
        assert!(p0.candidate_exclusive_ns > 0);
        let v_summary = report.venue_summaries.get("uniswap_v3:uniswap_v4").unwrap();
        assert_eq!(v_summary.pair_count, 1);
        assert!(v_summary.total_exclusive_ns > 0);
    }
}
