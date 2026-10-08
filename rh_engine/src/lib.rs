#[cfg(all(feature = "live", any(feature = "test-mock", feature = "perf")))]
compile_error!("feature 'live' is mutually exclusive with test-mock / perf");

pub mod converter;
pub mod corpus_writer;
pub mod canonical_batch;
pub mod diag_writer;
pub mod live_rpc;
pub mod order_adapter;
pub mod order_flow;
pub mod pool_whitelist;
#[cfg(feature = "live")]
pub mod receipt_poll;
pub mod recording_rpc;
pub mod safety;
pub mod shadow_instr;
pub mod shadow_candidates;
pub mod tax_guard;
pub mod timing;
pub mod worker_pool;

pub mod sender_observation;
pub mod runner;

pub use converter::{node_full_log_to_raw_log, node_full_log_to_raw_log_with_wall};
pub use corpus_writer::CorpusWriter;
pub use diag_writer::{is_same_device, AuxDiagWriter, EngineDiagRecord};
pub use live_rpc::{is_loopback_host, LiveRpc, LiveRpcConfig, LiveRpcMetrics};
pub use order_adapter::{extract_quote_block, order_to_submit_input, AdapterInput, AdapterRefusal, OrderAdapterConfig, WETH_ADDRESS};
pub use pool_whitelist::PoolWhitelist;
pub use recording_rpc::{RecordingClient, RecordingRpc, SharedTapeRecorder};
pub use runner::{run_engine, EngineMode, RunArgs};
pub use safety::{assert_backdoor_build_is_offline, is_loopback_endpoint, verify_endpoint_loopback_if_test_bypasses};
pub use sender_observation::{
    format_observation_summary, start_observation_runner, ObservationConfig, ObservationError,
    ObservationRunner, ObservationSummary, SafeObservationRecord,
};
pub use worker_pool::RpcWorkerPool;

// These hermetic tests bind ephemeral RPC ports; release live builds hard-lock
// read RPC to 127.0.0.1:8547, so keep the e2e drills in the debug test profile.
#[cfg(all(test, feature = "live", debug_assertions))]
mod live_e2e_test;
