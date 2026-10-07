//! Triangular Arbitrage Cycle Enumeration & Local Quoting Engine (`rh_tri`)
//!
//! Provides:
//! - `TokenGraph`: Pruned adjacency graph of AMM pools.
//! - `enumerate_cycles`: Cycle enumeration for a triggered pool.
//! - `quote_cycle`: Chained 3-leg local math quotation.
//! - `best_size`: Grid + golden-section optimal size search with gas deduction.

pub mod cycle;
pub mod graph;
pub mod hooks;
pub mod quote;
pub mod size;

pub use cycle::{enumerate_cycles, Cycle};
pub use graph::{build_token_graph, NeighborPool, TokenGraph, TokenGraphStats};
pub use hooks::{
    ConstBpsModel, HookDeductions, HookError, HookModel, HookParams, HookQuote, HookRegistry,
    Hook64e9Model, HookE5e7Model, PassThroughModel,
};
pub use quote::{quote_cycle, CycleQuoteResult, QuoteError};
pub use size::{best_size, sub_gas, BestSizeResult};

