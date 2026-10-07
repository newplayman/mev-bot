#[cfg(all(feature = "live", any(feature = "test-helpers", feature = "perf")))]
compile_error!("feature 'live' is mutually exclusive with test-helpers / perf");

pub mod build_info;
pub mod clock;
pub mod error;
pub mod events;
pub mod flock;
pub mod gas_settle;
pub mod gate;
pub mod journal;
pub mod kill_file;
pub mod nonce;
pub mod seqlock;
pub mod server;
pub mod settlement;
pub mod tracker;
pub mod types;

pub use clock::{BlockClock, Clock, DynBlockClock, DynClock, MockBlockClock, MockClock, SystemClock};
pub use error::{CtlError, Refusal, RefusalReason};
pub use events::{DiagEvent, Event, EventsLogger, FundsEvent, FundsKind, MpmcRing};
pub use flock::StateFlock;
pub use gate::{CheckOrder, Gate, GateConfig, LeaseSnapshot, Permit};
pub use journal::{
    scan_corrections_file, scan_journal_state, AuditPayload, PresendJournal, RecordType,
    SettlementCorrection,
};
pub use kill_file::KillFileChecker;
pub use nonce::{AtomicNonceSnapshot, NonceSnapshot};
pub use seqlock::SeqLock;
pub use gate::{LeaseCell, LEASE_WORDS, MAX_LEASE_ID_BYTES};
pub use server::{verify_parent_dir, ControlPlaneServer, ServerConfig, TraceLogger};
pub use settlement::{
    apply_settlement_correction, reconcile_order_settlement, SettlementRpcClient, TxReceipt,
};
pub use tracker::{InFlightOrder, InFlightSettlement, OutcomeTracker};
pub use types::*;

#[cfg(any(test, feature = "test-helpers"))]
pub mod test_helpers;

#[cfg(test)]
mod minors_tests;

