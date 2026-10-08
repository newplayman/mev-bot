pub mod ab;
pub mod clock;
pub mod compare;

pub mod config;
pub mod feed;
pub mod offset;
pub mod probe;
pub mod rpc;
pub mod summary;
pub mod tx;

/// Install the explicit ring provider before any reqwest TLS client is built.
pub(crate) fn ensure_tls_provider() {
    if rustls::crypto::CryptoProvider::get_default().is_none() {
        let _ = rustls::crypto::ring::default_provider().install_default();
    }
}

pub use config::{Cli, COMPILED_MAX_FEE_PER_GAS_WEI, HARD_MAX_GAS_LIMIT, HARD_MAX_TXS_CAP};
pub use probe::LandingProbeRunner;
pub use summary::{generate_summary, ProbeRecord, RunSummary};
pub use tx::{build_and_sign_probe_tx, verify_probe_tx_shape, SignedProbeTx};
