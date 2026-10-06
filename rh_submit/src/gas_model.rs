//! Gas, fee, spend cap and receipt settlement models for rh_submit.
//!
//! Reconciled bit-exact with live Python reference at commit 8eef5af
//! (`tools/live/live_runner.py`, `tools/live/live_submitter.py`, `tools/live/receipt_ledger.py`).

pub use rh_ctl::gas_settle::{
    order_exceeds_gas_cap, settle_order_gas, validate_lease_limits, LeaseLimitError, OrderGasSettlement, SettleError,
};
pub use rh_plan::math::{compute_max_fee_per_gas, fast_gas_limit, worst_case_wei};

use serde::{Deserialize, Serialize};

/// Default gas limit estimate: 700,000 units (live_plan.py DEFAULT_GAS_LIMIT_EST).
pub const DEFAULT_GAS_LIMIT_EST: u64 = 700_000;

/// Default multiplier for max_fee_per_gas: 2.0 (live_runner.py DEFAULT_MAX_FEE_MULTIPLIER).
pub const DEFAULT_MAX_FEE_MULTIPLIER: f64 = 2.0;

/// Default gas limit multiplier: 1.3.
/// Python (8eef5af tools/live/live_runner.py:120): `DEFAULT_GAS_LIMIT_MULTIPLIER = 1.3`.
pub const DEFAULT_GAS_LIMIT_MULTIPLIER: f64 = 1.3;

/// Validates the gas-limit / max-fee multipliers before they reach `fast_gas_limit` /
/// `compute_max_fee_per_gas` (which would silently turn NaN into 1 / saturate inf).
///
/// Python (8eef5af tools/live/live_runner.py:464-467):
/// ```text
/// if isinstance(cfg.max_fee_multiplier, bool) or not isinstance(cfg.max_fee_multiplier, (int, float)) or not math.isfinite(cfg.max_fee_multiplier):
///     problems.append("--max-fee-multiplier must be a finite number")
/// elif not (cfg.gas_limit_multiplier >= 1.0) or not (cfg.max_fee_multiplier >= 1.0):
///     problems.append("--gas-limit-multiplier / --max-fee-multiplier must be >= 1.0")
/// ```
/// Deviation (stricter, fail-closed): Python never checks that `gas_limit_multiplier` is finite
/// (+inf passes `>= 1.0` and then `math.ceil(inf)` raises OverflowError at use time); here both
/// multipliers must be finite.
pub fn validate_multipliers(gas_limit_multiplier: f64, max_fee_multiplier: f64) -> Result<(), &'static str> {
    if !max_fee_multiplier.is_finite() {
        return Err("--max-fee-multiplier must be a finite number");
    }
    if !gas_limit_multiplier.is_finite() {
        return Err("--gas-limit-multiplier must be a finite number");
    }
    if gas_limit_multiplier < 1.0 || max_fee_multiplier < 1.0 {  // both finite here, so NaN cannot slip through
        return Err("--gas-limit-multiplier / --max-fee-multiplier must be >= 1.0");
    }
    Ok(())
}

/// Gas price cache TTL in seconds: 2.0s (live_runner.py GAS_PRICE_TTL_S).
pub const GAS_PRICE_TTL_S: f64 = 2.0;

/// Spend constants have ONE source of truth (the enforcing crate): DEFAULT_MAX_SPEND_WEI = 5e15
/// (live_submitter.py:117) and ABSOLUTE_MAX_SPEND_WEI = 1e16 (live_submitter.py:118).
pub use rh_ctl::gas_settle::{ABSOLUTE_MAX_SPEND_WEI, DEFAULT_MAX_SPEND_WEI};

/// Gas price cache evaluation decision (live_runner.py lines 2158-2184).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum GasPriceCacheDecision {
    /// Age is within TTL (< 2.0s): cache hit, return cached value immediately.
    CacheHit,
    /// Age is within stale_ok window (2.0s <= age <= stale_ok_s): served stale value and triggers async refresh.
    StaleServedAsyncRefresh,
    /// Age exceeds window or stale_ok is disabled: synchronous fallback to RPC.
    SyncFallback,
}

/// Evaluates gas price cache status based on age and stale_ok window.
/// Matches Python live_runner.py lines 2158-2184.
pub fn eval_gas_price_cache(age_s: f64, stale_ok_s: f64) -> GasPriceCacheDecision {
    if age_s < GAS_PRICE_TTL_S {
        GasPriceCacheDecision::CacheHit
    } else if stale_ok_s > 0.0 && age_s <= stale_ok_s {
        GasPriceCacheDecision::StaleServedAsyncRefresh
    } else {
        GasPriceCacheDecision::SyncFallback
    }
}

/// Validates gas_price_stale_ok_s configuration against safety constraints.
/// Matches Python live_runner.py lines 384-389.
pub fn validate_gas_price_stale_ok(stale_ok_s: f64, max_fee_multiplier: f64) -> Result<(), &'static str> {
    if !stale_ok_s.is_finite() || stale_ok_s < 0.0 {
        return Err("gas_price_stale_ok_s must be finite and >= 0.0");
    }
    if stale_ok_s != 0.0 && !(3.0..=15.0).contains(&stale_ok_s) {
        return Err("gas_price_stale_ok_s must be 0.0 or in [3.0, 15.0]");
    }
    if stale_ok_s > 0.0 && max_fee_multiplier < 1.5 {
        return Err("gas_price_stale_ok_s requires max_fee_multiplier >= 1.5");
    }
    Ok(())
}

/// Spend cap settlement mode (--spend-cap-settle-actual).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
pub enum SpendCapMode {
    /// Default mode: cumulative spend strictly charges worst-case signed cost without refund.
    ///
    /// NOT USED IN PRODUCTION: the Rust Gate always settles through
    /// `rh_ctl::gas_settle::settle_order_gas` (refund = worst - actual), i.e. the behaviour of
    /// `On`. `Off` exists only for Python-parity unit vectors; see
    /// `tests/test_gas_differential.rs` for the permanent `On` vs `settle_order_gas` check.
    #[default]
    Off,
    /// Actual mode: refunds (worst - actual) fee upon receipt settlement.
    On,
}

impl SpendCapMode {
    pub fn parse(s: &str) -> Result<Self, &'static str> {
        match s.trim().to_lowercase().as_str() {
            "off" => Ok(Self::Off),
            "on" => Ok(Self::On),
            _ => Err("spend_cap_settle_actual must be 'off' or 'on'"),
        }
    }
}

/// Errors raised during spend cap check and settlement.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum SpendCapError {
    CapExceeded {
        spent_upper: u128,
        worst_wei: u128,
        max_spend_wei: u128,
    },
    MalformedReceipt(String),
    SpendSettleNegative(i128),
    SubmitterHalted(String),
}

impl std::fmt::Display for SpendCapError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::CapExceeded { spent_upper, worst_wei, max_spend_wei } => {
                write!(f, "spent_upper ({spent_upper}) + worst ({worst_wei}) exceeds max_spend_wei ({max_spend_wei})")
            }
            Self::MalformedReceipt(reason) => write!(f, "malformed receipt: {reason}"),
            Self::SpendSettleNegative(val) => write!(f, "spend_settle_negative: {val}"),
            Self::SubmitterHalted(reason) => write!(f, "submitter halted: {reason}"),
        }
    }
}

impl std::error::Error for SpendCapError {}

/// Result of spend cap receipt settlement.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SpendSettleOutcome {
    pub actual_cost_wei: u128,
    pub spent_upper_after: u128,
    pub refund_diff: u128,
}

/// Checks pre-send spend cap without mutating state.
/// Matches Python live_submitter.py line 1124.
pub fn check_spend_cap(spent_upper: u128, worst_wei: u128, max_spend_wei: u128) -> Result<u128, SpendCapError> {
    if spent_upper.saturating_add(worst_wei) > max_spend_wei {
        Err(SpendCapError::CapExceeded {
            spent_upper,
            worst_wei,
            max_spend_wei,
        })
    } else {
        Ok(spent_upper + worst_wei)
    }
}

/// Settles transaction execution fee against spent_upper.
/// Matches Python live_submitter.py lines 1520-1558.
pub fn settle_spend(
    spent_upper: u128,
    worst_wei: u128,
    gas_used: u64,
    effective_gas_price: u128,
    mode: SpendCapMode,
) -> Result<SpendSettleOutcome, SpendCapError> {
    let actual_cost_wei = (gas_used as u128).saturating_mul(effective_gas_price);

    if mode == SpendCapMode::Off {
        return Ok(SpendSettleOutcome {
            actual_cost_wei,
            spent_upper_after: spent_upper,
            refund_diff: 0,
        });
    }

    // Mode::On validations
    if gas_used == 0 || effective_gas_price == 0 {
        return Err(SpendCapError::MalformedReceipt(
            "non-positive gas metrics".into(),
        ));
    }

    if actual_cost_wei > worst_wei {
        return Err(SpendCapError::MalformedReceipt(
            "actual cost exceeds worst".into(),
        ));
    }

    let diff = worst_wei - actual_cost_wei;
    if diff > spent_upper {
        let neg = (spent_upper as i128) - (diff as i128);
        return Err(SpendCapError::SpendSettleNegative(neg));
    }

    let spent_upper_after = spent_upper - diff;
    Ok(SpendSettleOutcome {
        actual_cost_wei,
        spent_upper_after,
        refund_diff: diff,
    })
}

/// Spend cap tracker maintaining cumulative `spent_upper` and in-flight tracking.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpendCapTracker {
    pub max_spend_wei: u128,
    pub mode: SpendCapMode,
    pub spent_upper: u128,
    pub in_flight_order_id: Option<String>,
    pub in_flight_worst_wei: u128,
    pub halted: Option<String>,
}

impl SpendCapTracker {
    pub fn new(max_spend_wei: u128, mode: SpendCapMode) -> Self {
        Self {
            max_spend_wei,
            mode,
            spent_upper: 0,
            in_flight_order_id: None,
            in_flight_worst_wei: 0,
            halted: None,
        }
    }

    /// Pre-send charge. Fails if halted or if cap is exceeded.
    pub fn charge_pre_send(&mut self, order_id: &str, worst_wei: u128) -> Result<(), SpendCapError> {
        if let Some(ref h) = self.halted {
            return Err(SpendCapError::SubmitterHalted(h.clone()));
        }
        let new_spent = check_spend_cap(self.spent_upper, worst_wei, self.max_spend_wei)?;
        self.spent_upper = new_spent;
        self.in_flight_order_id = Some(order_id.to_string());
        self.in_flight_worst_wei = worst_wei;
        Ok(())
    }

    /// Post-send receipt settlement.
    pub fn settle_receipt(
        &mut self,
        order_id: &str,
        gas_used: u64,
        effective_gas_price: u128,
    ) -> Result<SpendSettleOutcome, SpendCapError> {
        if let Some(ref h) = self.halted {
            return Err(SpendCapError::SubmitterHalted(h.clone()));
        }

        let worst_wei = if self.in_flight_order_id.as_deref() == Some(order_id) {
            self.in_flight_worst_wei
        } else {
            0
        };

        match settle_spend(self.spent_upper, worst_wei, gas_used, effective_gas_price, self.mode) {
            Ok(outcome) => {
                self.spent_upper = outcome.spent_upper_after;
                self.in_flight_order_id = None;
                self.in_flight_worst_wei = 0;
                Ok(outcome)
            }
            Err(e) => {
                let halt_str = match &e {
                    SpendCapError::MalformedReceipt(r) => format!("malformed_receipt: {r}"),
                    SpendCapError::SpendSettleNegative(n) => format!("spend_settle_negative: {n}"),
                    _ => e.to_string(),
                };
                self.halted = Some(halt_str);
                Err(e)
            }
        }
    }
}

/// Normalized transaction receipt accounting structure.
/// Matches Python receipt_ledger.py NormalizedReceipt lines 125-168.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ParsedReceipt {
    pub tx_hash: String,
    pub status: u64,
    pub gas_used: u64,
    pub effective_gas_price: u128,
    pub gas_spent_wei: u128,
    pub gas_used_for_l1: Option<u64>,
    pub block_number: Option<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReceiptParseError {
    MissingField(&'static str),
    InvalidFormat(&'static str),
    InvalidStatus(u64),
    NegativeGasMetrics,
}

impl std::fmt::Display for ReceiptParseError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::MissingField(field) => write!(f, "receipt is missing required field: {field}"),
            Self::InvalidFormat(msg) => write!(f, "receipt invalid numeric format: {msg}"),
            Self::InvalidStatus(s) => write!(f, "receipt status must be 0 or 1, got {s}"),
            Self::NegativeGasMetrics => write!(f, "receipt negative gas metrics"),
        }
    }
}

impl std::error::Error for ReceiptParseError {}

fn parse_u64_field(val: &serde_json::Value, field: &'static str) -> Result<u64, ReceiptParseError> {
    let raw = val.get(field).ok_or(ReceiptParseError::MissingField(field))?;
    if raw.is_boolean() {
        return Err(ReceiptParseError::InvalidFormat(field));
    }
    if let Some(n) = raw.as_u64() {
        return Ok(n);
    }
    if let Some(s) = raw.as_str() {
        let clean = s.trim();
        if clean.starts_with("0x") || clean.starts_with("0X") {
            u64::from_str_radix(&clean[2..], 16)
                .map_err(|_| ReceiptParseError::InvalidFormat(field))
        } else {
            clean
                .parse::<u64>()
                .map_err(|_| ReceiptParseError::InvalidFormat(field))
        }
    } else {
        Err(ReceiptParseError::InvalidFormat(field))
    }
}

fn parse_u128_field(val: &serde_json::Value, field: &'static str) -> Result<u128, ReceiptParseError> {
    let raw = val.get(field).ok_or(ReceiptParseError::MissingField(field))?;
    if raw.is_boolean() {
        return Err(ReceiptParseError::InvalidFormat(field));
    }
    if let Some(n) = raw.as_u64() {
        return Ok(n as u128);
    }
    if let Some(s) = raw.as_str() {
        let clean = s.trim();
        if clean.starts_with("0x") || clean.starts_with("0X") {
            u128::from_str_radix(&clean[2..], 16)
                .map_err(|_| ReceiptParseError::InvalidFormat(field))
        } else {
            clean
                .parse::<u128>()
                .map_err(|_| ReceiptParseError::InvalidFormat(field))
        }
    } else {
        Err(ReceiptParseError::InvalidFormat(field))
    }
}

fn parse_optional_u64_field(val: &serde_json::Value, field: &'static str) -> Option<u64> {
    let raw = val.get(field)?;
    if raw.is_boolean() {
        return None;
    }
    if let Some(n) = raw.as_u64() {
        return Some(n);
    }
    if let Some(s) = raw.as_str() {
        let clean = s.trim();
        if clean.starts_with("0x") || clean.starts_with("0X") {
            u64::from_str_radix(&clean[2..], 16).ok()
        } else {
            clean.parse::<u64>().ok()
        }
    } else {
        None
    }
}

/// Normalizes and parses raw JSON receipt (hex or decimal).
/// Enforces Arbitrum Nitro invariant: L1 data fee is subsumed inside gas_used
/// and NOT double-counted. `gas_spent_wei = gas_used * effective_gas_price`.
/// Matches Python receipt_ledger.py `normalize_receipt`.
pub fn parse_receipt_json(raw: &serde_json::Value) -> Result<ParsedReceipt, ReceiptParseError> {
    let tx_hash = raw
        .get("transactionHash")
        .or_else(|| raw.get("tx_hash"))
        .and_then(|v| v.as_str())
        .ok_or(ReceiptParseError::MissingField("transactionHash"))?
        .to_lowercase();

    let status = if raw.get("status").is_some() {
        parse_u64_field(raw, "status")?
    } else if raw.get("receipt_status").is_some() {
        parse_u64_field(raw, "receipt_status")?
    } else {
        return Err(ReceiptParseError::MissingField("status"));
    };

    if status != 0 && status != 1 {
        return Err(ReceiptParseError::InvalidStatus(status));
    }

    let gas_used = if raw.get("gasUsed").is_some() {
        parse_u64_field(raw, "gasUsed")?
    } else if raw.get("gas_used").is_some() {
        parse_u64_field(raw, "gas_used")?
    } else {
        return Err(ReceiptParseError::MissingField("gasUsed"));
    };

    let effective_gas_price = if raw.get("effectiveGasPrice").is_some() {
        parse_u128_field(raw, "effectiveGasPrice")?
    } else if raw.get("effective_gas_price").is_some() {
        parse_u128_field(raw, "effective_gas_price")?
    } else {
        return Err(ReceiptParseError::MissingField("effectiveGasPrice"));
    };

    let gas_used_for_l1 = parse_optional_u64_field(raw, "gasUsedForL1").or_else(|| {
        raw.get("l1_fields")
            .and_then(|l1| parse_optional_u64_field(l1, "gasUsedForL1"))
    });

    let block_number = parse_optional_u64_field(raw, "blockNumber").or_else(|| {
        parse_optional_u64_field(raw, "block_number")
    });

    let gas_spent_wei = (gas_used as u128).saturating_mul(effective_gas_price);

    Ok(ParsedReceipt {
        tx_hash,
        status,
        gas_used,
        effective_gas_price,
        gas_spent_wei,
        gas_used_for_l1,
        block_number,
    })
}
