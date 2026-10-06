use crate::replay::DeterministicClock;
use std::sync::atomic::Ordering;
use std::time::SystemTime;

/// Clock mode for the pipeline.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default, clap::ValueEnum, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ClockMode {
    /// Deterministic synthetic clock: ns = block * 1e9 + logIndex * 1e3, wall = 1.7e9 + block + logIndex * 1e-3.
    #[default]
    Synthetic,
    /// Live clock: CLOCK_MONOTONIC for now_mono, SystemTime for now_wall.
    Live,
    /// Recorded clock: per-log mono/wall values read from corpus line _recv_ns / _recv_wall.
    Recorded,
}

#[derive(Debug)]
pub struct PipelineClock {
    pub mode: ClockMode,
    pub now_ns: u64,
    pub now_wall: f64,
    pub quote_clock: DeterministicClock,
}

impl Default for PipelineClock {
    fn default() -> Self {
        Self::new(ClockMode::Synthetic)
    }
}

impl PipelineClock {
    pub fn new(mode: ClockMode) -> Self {
        Self {
            mode,
            now_ns: 0,
            now_wall: 1_700_000_000.0,
            quote_clock: DeterministicClock::default(),
        }
    }

    pub fn mode(&self) -> ClockMode {
        self.mode
    }

    /// Sets the clock based on block and log_index.
    pub fn set_clock(&mut self, block: u64, log_index: u64) {
        match self.mode {
            ClockMode::Synthetic | ClockMode::Recorded => {
                self.now_ns = block * 1_000_000_000 + log_index * 1_000;
                self.now_wall = 1_700_000_000.0 + (block as f64) + (log_index as f64) * 0.001;
                self.quote_clock.ns.store(self.now_ns, Ordering::Relaxed);
            }
            ClockMode::Live => {
                let mono = rh_hotpath::clock::mono_ns();
                let wall = SystemTime::now()
                    .duration_since(SystemTime::UNIX_EPOCH)
                    .map(|d| d.as_secs_f64())
                    .unwrap_or(0.0);
                self.now_ns = mono;
                self.now_wall = wall;
                self.quote_clock.ns.store(mono, Ordering::Relaxed);
            }
        }
    }

    /// Sets the clock from a decoded log line (handles Recorded mode reading _recv_ns / _recv_wall).
    pub fn set_from_log(
        &mut self,
        block: u64,
        log_index: u64,
        recv_ns: Option<u64>,
        recv_wall: Option<f64>,
    ) {
        match self.mode {
            ClockMode::Synthetic => {
                self.set_clock(block, log_index);
            }
            ClockMode::Live => {
                self.set_clock(block, log_index);
            }
            ClockMode::Recorded => {
                let ns = recv_ns.unwrap_or(block * 1_000_000_000 + log_index * 1_000);
                let wall = recv_wall
                    .unwrap_or(1_700_000_000.0 + (block as f64) + (log_index as f64) * 0.001);
                self.now_ns = ns;
                self.now_wall = wall;
                self.quote_clock.ns.store(ns, Ordering::Relaxed);
            }
        }
    }

    #[inline]
    pub fn now_ns(&self) -> u64 {
        match self.mode {
            ClockMode::Live => rh_hotpath::clock::mono_ns(),
            _ => self.now_ns,
        }
    }

    #[inline]
    pub fn now_mono(&self) -> f64 {
        match self.mode {
            ClockMode::Live => (rh_hotpath::clock::mono_ns() as f64) / 1e9,
            _ => (self.now_ns as f64) / 1e9,
        }
    }

    #[inline]
    pub fn now_wall(&self) -> f64 {
        match self.mode {
            ClockMode::Live => SystemTime::now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0),
            _ => self.now_wall,
        }
    }
}

impl rh_quote::types::Clock for PipelineClock {
    fn perf_counter_ns(&self) -> u64 {
        match self.mode {
            ClockMode::Live => rh_hotpath::clock::mono_ns(),
            _ => self.quote_clock.perf_counter_ns(),
        }
    }

    fn monotonic_ns(&self) -> u64 {
        match self.mode {
            ClockMode::Live => rh_hotpath::clock::mono_ns(),
            _ => self.quote_clock.monotonic_ns(),
        }
    }
}
