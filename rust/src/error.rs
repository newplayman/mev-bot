#[derive(Debug, thiserror::Error)]
pub enum AtsError {
    #[error("SAFETY_REJECTED: {0}")]
    Safety(&'static str),
    #[error("CONFIG_INVALID: {0}")]
    Config(&'static str),
    #[error("BUDGET_EXHAUSTED")]
    Budget,
    #[error("RATE_LIMITED")]
    RateLimited,
    #[error("NO_ELIGIBLE_PROVIDER")]
    NoProvider,
    #[error("STATE_INCONSISTENT")]
    StateMismatch,
    #[error("UNSUPPORTED: {0}")]
    Unsupported(&'static str),
    #[error("TRANSPORT_FAILED: {code}")]
    Transport {
        code: &'static str,
        retry_after_ms: u64,
    },
    #[error("STORAGE_FAILURE")]
    Storage(#[from] sqlx::Error),
    #[error("MIGRATION_FAILURE")]
    Migration(#[from] sqlx::migrate::MigrateError),
    #[error("FILESYSTEM_FAILURE")]
    Io(#[from] std::io::Error),
    #[error("SERIALIZATION_FAILURE")]
    Json(#[from] serde_json::Error),
}
pub type Result<T> = std::result::Result<T, AtsError>;
