#![forbid(unsafe_code)]
pub mod api;
pub mod budget;
pub mod capture;
pub mod config;
pub mod error;
pub mod evidence;
pub mod feed;
pub mod models;
pub mod radar;
pub mod replay;
pub mod request;
pub mod router;
pub mod scheduler;
pub mod store;
mod transport; // Only this module may construct an outbound HTTP client.

pub use error::{AtsError, Result};
pub fn wall_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis()
        .try_into()
        .unwrap_or(u64::MAX)
}
