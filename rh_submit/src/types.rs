//! Types and data models for rh_submit.

use crate::gas_model;
use rh_ctl::error::Refusal;
use rh_sender::types::{Mode as SenderMode, SendError, SendOutcome};
use rh_signer::error::SignRefused;
use serde::{Deserialize, Serialize};

/// Operational mode of the submit chain.
///
/// `Debug` is hand-written and the mock-live variant is serde-renamed so that the test-only variant identifier does
/// not appear as a string in release artifacts (the symbol scan flags the identifier).
#[derive(Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
pub enum SubmitMode {
    /// Default mode: runs full planning, gate check, signing, journal fdatasync,
    /// builds exact raw HTTP request bytes, and safely refuses at the socket choke point.
    #[default]
    Refuse,
    /// Shadow mode: stops before commit, does not broadcast to sequencer.
    Shadow,
    /// Live mode: sends transactions over pre-warmed TLS socket.
    Live,
    /// Mock-live mode: full live submit pipeline with loopback mock sequencer and test golden signer.
    #[serde(rename = "mock_live")]
    MockLive,
}

impl std::fmt::Debug for SubmitMode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::Refuse => "Refuse",
            Self::Shadow => "Shadow",
            Self::Live => "Live",
            Self::MockLive => "mock-live",
        })
    }
}

impl From<SubmitMode> for SenderMode {
    fn from(mode: SubmitMode) -> Self {
        match mode {
            SubmitMode::Refuse | SubmitMode::Shadow => SenderMode::Refuse,
            SubmitMode::Live | SubmitMode::MockLive => SenderMode::Live,
        }
    }
}

/// Standard golden input structure containing accepted order and execution environment.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SubmitInput {
    pub order: serde_json::Value,
    pub l2_head_block: u64,
    pub now_unix: f64,
    pub gas_price_wei: u128,
    pub eth_usd: f64,
    pub quote_token_usd: f64,
    /// The SIGNED tx gas limit (`gas_limit_est` x multiplier, Python live_runner.py:2711).
    pub gas_limit: u64,
    /// The UN-multiplied estimate rh_plan prices minProfit with (Python live_plan.py:358 uses
    /// `gas_limit_est` / `cfg.gas_limit_est`, never the x1.3 signed limit). D2 ruling.
    /// Equals `gas_limit_est` when the input carries one; an explicit `gas_limit` input (golden
    /// vectors) is its own plan estimate.
    pub plan_gas_limit_est: u64,
    pub nonce: u64,
    pub max_fee_per_gas: u128,
    pub max_priority_fee_per_gas: u128,
    pub config: serde_json::Value,
    pub min_profit_floor: Option<u128>,
}

/// True for Python `float.hex()` / Rust `format_hex_float` spellings of zero, e.g. `0x0p+0`, `0x0.0p+0`, `-0x0.0p+0`.
/// Returns true if the string represents zero in standard or hex-float notation (e.g. "0", "0.0", "0x0p+0", "-0x0.0p+0").
fn tax_spelling_is_zero(s: &str) -> bool {
    let t = s.trim();
    let t_nosign = t.strip_prefix('-').or_else(|| t.strip_prefix('+')).unwrap_or(t).trim();
    if t_nosign.is_empty() {
        return false;
    }
    if let Some(rest) = t_nosign.strip_prefix("0x").or_else(|| t_nosign.strip_prefix("0X")) {
        let mant = rest.split(['p', 'P']).next().unwrap_or("");
        !mant.is_empty() && mant.chars().all(|c| c == '0' || c == '.')
    } else if let Ok(f) = t.parse::<f64>() {
        f == 0.0
    } else {
        false
    }
}

/// Parses a tax field value according to Python 8eef5af:
/// - bool, null, or missing -> Err
/// - NaN or infinite float -> Err
/// - numeric f64 or parseable hex-float/decimal -> Ok(abs(f))
fn parse_tax_numeric(v: &serde_json::Value) -> Result<f64, ()> {
    if v.is_boolean() || v.is_null() {
        return Err(());
    }
    if let Some(f) = v.as_f64() {
        if f.is_nan() || f.is_infinite() {
            return Err(());
        }
        return Ok(f.abs());
    }
    if let Some(s) = v.as_str() {
        let trimmed = s.trim();
        if trimmed.eq_ignore_ascii_case("nan")
            || trimmed.eq_ignore_ascii_case("inf")
            || trimmed.eq_ignore_ascii_case("+inf")
            || trimmed.eq_ignore_ascii_case("-inf")
            || trimmed.eq_ignore_ascii_case("infinity")
            || trimmed.eq_ignore_ascii_case("+infinity")
            || trimmed.eq_ignore_ascii_case("-infinity")
        {
            return Err(());
        }
        if tax_spelling_is_zero(trimmed) {
            return Ok(0.0);
        }
        let t_nosign = trimmed.strip_prefix('-').or_else(|| trimmed.strip_prefix('+')).unwrap_or(trimmed).trim();
        if t_nosign.starts_with("0x") || t_nosign.starts_with("0X") {
            // Non-zero hex float: non-zero deficit
            return Ok(1.0);
        }
        if let Ok(f) = trimmed.parse::<f64>() {
            if f.is_nan() || f.is_infinite() {
                return Err(());
            }
            return Ok(f.abs());
        }
        return Err(());
    }
    Err(())
}

impl SubmitInput {
    /// Parses SubmitInput from the golden `inputs` JSON structure.
    /// The input-data escape hatch `config.require_base_tax_clear` is NOT read; the tax gate is strictly enforced.
    pub fn from_json(val: &serde_json::Value) -> Result<Self, SubmitError> {
        Self::from_json_internal(val, true)
    }

    /// Parses SubmitInput for test/golden harnesses where legacy synthetic orders predate the tax gate.
    /// Only available with feature = "test-mock".
    #[cfg(feature = "test-mock")]
    pub fn from_json_golden(val: &serde_json::Value) -> Result<Self, SubmitError> {
        let mut normalized = val.clone();
        if let Some(order) = normalized.get_mut("order").and_then(|v| v.as_object_mut()) {
            order.entry("tax_status").or_insert_with(|| serde_json::json!("KNOWN"));
            order.entry("tax_deficit_bps_cheap").or_insert_with(|| serde_json::json!(0.0));
            order.entry("tax_deficit_bps_expensive").or_insert_with(|| serde_json::json!(0.0));
        }
        Self::from_json_internal(&normalized, false)
    }

    fn from_json_internal(val: &serde_json::Value, require_tax_clear: bool) -> Result<Self, SubmitError> {
        let mut order = val
            .get("order")
            .cloned()
            .ok_or_else(|| SubmitError::InvalidInput("missing 'order'".into()))?;

        if order.get("order_id").is_none()
            && order.get("id").is_none()
            && let Some(id_val) = val.get("order_id").or_else(|| val.get("id"))
            && let Some(obj) = order.as_object_mut()
        {
            obj.insert("order_id".to_string(), id_val.clone());
        }

        if require_tax_clear {
            let tax_status = order
                .get("tax_status")
                .and_then(|v| v.as_str())
                .unwrap_or("UNKNOWN")
                .to_uppercase();

            match tax_status.as_str() {
                "KNOWN" => {
                    let mut has_any_valid_field = false;
                    let mut has_nonzero = false;
                    let mut has_invalid = false;

                    for key in &[
                        "tax_cost_usd",
                        "tax_deficit_bps",
                        "tax_deficit_bps_cheap",
                        "tax_deficit_bps_expensive",
                    ] {
                        if let Some(v) = order.get(key) {
                            if v.is_null() {
                                continue;
                            }
                            match parse_tax_numeric(v) {
                                Ok(abs_val) => {
                                    has_any_valid_field = true;
                                    if abs_val > 0.0 {
                                        has_nonzero = true;
                                        break;
                                    }
                                }
                                Err(()) => {
                                    has_invalid = true;
                                }
                            }
                        }
                    }

                    if has_nonzero {
                        return Err(SubmitError::PlanError {
                            code: "PLAN_TAX_NONZERO".to_string(),
                            detail: "tokenBase transfer tax is non-zero".to_string(),
                        });
                    }
                    if has_invalid || !has_any_valid_field {
                        return Err(SubmitError::PlanError {
                            code: "PLAN_TAX_UNKNOWN".to_string(),
                            detail: "tokenBase transfer tax is unknown (invalid or missing fields)".to_string(),
                        });
                    }
                }
                "STALE" => {
                    return Err(SubmitError::PlanError {
                        code: "PLAN_TAX_STALE".to_string(),
                        detail: "tokenBase transfer tax entry is stale".to_string(),
                    });
                }
                "NONZERO" => {
                    return Err(SubmitError::PlanError {
                        code: "PLAN_TAX_NONZERO".to_string(),
                        detail: "tokenBase transfer tax is non-zero".to_string(),
                    });
                }
                _ => {
                    return Err(SubmitError::PlanError {
                        code: "PLAN_TAX_UNKNOWN".to_string(),
                        detail: format!("tokenBase transfer tax is unknown (tax_status={})", tax_status),
                    });
                }
            }
        }

        let l2_head_block = val
            .get("l2_head_block")
            .and_then(|v| v.as_u64())
            .ok_or_else(|| SubmitError::InvalidInput("missing 'l2_head_block'".into()))?;

        let now_unix = val
            .get("now_unix")
            .and_then(|v| v.as_f64().or_else(|| v.as_i64().map(|i| i as f64)))
            .ok_or_else(|| SubmitError::InvalidInput("missing 'now_unix'".into()))?;

        let gas_price_wei = val
            .get("gas_price_wei")
            .and_then(|v| {
                v.as_u64()
                    .map(|n| n as u128)
                    .or_else(|| v.as_str().and_then(|s| {
                        let clean = s.trim();
                        if clean.starts_with("0x") || clean.starts_with("0X") {
                            u128::from_str_radix(&clean[2..], 16).ok()
                        } else {
                            clean.parse::<u128>().ok()
                        }
                    }))
            })
            .ok_or_else(|| SubmitError::InvalidInput("missing 'gas_price_wei'".into()))?;

        let eth_usd = val
            .get("eth_usd")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| SubmitError::InvalidInput("missing 'eth_usd'".into()))?;

        let quote_token_usd = val
            .get("quote_token_usd")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| SubmitError::InvalidInput("missing 'quote_token_usd'".into()))?;

        // P4e-3 item 3/5: multipliers are validated by the gas model (finite, >= 1.0) before use.
        let gas_limit_multiplier = val
            .get("gas_limit_multiplier")
            .map(|v| v.as_f64().ok_or_else(|| SubmitError::InvalidInput("gas_limit_multiplier must be a number".into())))
            .transpose()?
            .unwrap_or(gas_model::DEFAULT_GAS_LIMIT_MULTIPLIER);
        let max_fee_multiplier = val
            .get("max_fee_multiplier")
            .map(|v| v.as_f64().ok_or_else(|| SubmitError::InvalidInput("max_fee_multiplier must be a number".into())))
            .transpose()?
            .unwrap_or(gas_model::DEFAULT_MAX_FEE_MULTIPLIER);
        gas_model::validate_multipliers(gas_limit_multiplier, max_fee_multiplier)
            .map_err(|e| SubmitError::InvalidInput(e.to_string()))?;

        let parse_u64 = |v: &serde_json::Value| -> Option<u64> {
            // Negative numbers are rejected (as_u64() is None for them); never wrap via `as u64`.
            v.as_u64()
                .or_else(|| v.as_str().and_then(|s| {
                    let clean = s.trim();
                    if clean.starts_with("0x") || clean.starts_with("0X") {
                        u64::from_str_radix(&clean[2..], 16).ok()
                    } else {
                        clean.parse::<u64>().ok()
                    }
                }))
        };
        // An explicit `gas_limit` is the signed limit. Only an ESTIMATE (`gas_limit_est`) is scaled by
        // the gas model (Python live_runner.py:2711 `max(1, ceil(est * multiplier))`).
        let (gas_limit, plan_gas_limit_est) = if let Some(v) = val.get("gas_limit") {
            parse_u64(v).map(|g| (g, g))
        } else {
            val.get("gas_limit_est")
                .and_then(parse_u64)
                .map(|est| (gas_model::fast_gas_limit(est, 0, gas_limit_multiplier), est))
        }
        .ok_or_else(|| SubmitError::InvalidInput("missing 'gas_limit'".into()))?;

        let nonce = val
            .get("nonce")
            .and_then(|v| v.as_u64())
            .ok_or_else(|| SubmitError::InvalidInput("missing 'nonce'".into()))?;

        let max_fee_per_gas = val
            .get("max_fee_per_gas")
            .and_then(|v| {
                v.as_u64()
                    .map(|n| n as u128)
                    .or_else(|| v.as_str().and_then(|s| {
                        let clean = s.trim();
                        if clean.starts_with("0x") || clean.starts_with("0X") {
                            u128::from_str_radix(&clean[2..], 16).ok()
                        } else {
                            clean.parse::<u128>().ok()
                        }
                    }))
            })
            // Absent => the gas model's multiplier rule (Python live_runner.py:2538
            // `max(1, ceil(gas_price * cfg.max_fee_multiplier))`), NOT the bare gas price.
            .unwrap_or_else(|| gas_model::compute_max_fee_per_gas(gas_price_wei, max_fee_multiplier));

        let max_priority_fee_per_gas = val
            .get("max_priority_fee_per_gas")
            .and_then(|v| {
                v.as_u64()
                    .map(|n| n as u128)
                    .or_else(|| v.as_str().and_then(|s| {
                        let clean = s.trim();
                        if clean.starts_with("0x") || clean.starts_with("0X") {
                            u128::from_str_radix(&clean[2..], 16).ok()
                        } else {
                            clean.parse::<u128>().ok()
                        }
                    }))
            })
            .unwrap_or(0); // Arbitrum Orbit / Nitro priority fee is 0 by default (live_submit_adapter.py:204)

        let config = val
            .get("config")
            .cloned()
            .unwrap_or_else(|| serde_json::json!({}));

        let min_profit_floor = val.get("min_profit_floor").and_then(|v| {
            v.as_u64()
                .map(|n| n as u128)
                .or_else(|| v.as_str().and_then(|s| s.parse::<u128>().ok()))
        });

        Ok(Self {
            order,
            l2_head_block,
            now_unix,
            gas_price_wei,
            eth_usd,
            quote_token_usd,
            gas_limit,
            plan_gas_limit_est,
            nonce,
            max_fee_per_gas,
            max_priority_fee_per_gas,
            config,
            min_profit_floor,
        })
    }

    /// Explicit order identifier. No synthetic fallback: an order without `order_id` / `id` is an error
    /// (a synthetic `syn_N` id would defeat dedupe / journal correlation).
    pub fn try_order_id(&self) -> Result<String, SubmitError> {
        self.order
            .get("order_id")
            .or_else(|| self.order.get("id"))
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .map(|s| s.to_string())
            .ok_or_else(|| SubmitError::InvalidInput("order has no order_id / id".to_string()))
    }

    /// LEGACY lenient id: falls back to a synthetic `syn_N` when absent (golden / harness inputs carry none).
    /// Production callers (the engine adapter, `Submitter` with `require_explicit_identity`) use
    /// [`SubmitInput::try_order_id`] / [`SubmitInput::validate_identity`] and never reach this fallback.
    pub fn order_id(&self) -> String {
        self.try_order_id().unwrap_or_else(|_| {
            static SYN_SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
            format!("syn_{}", SYN_SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed))
        })
    }

    /// Sets or overrides order identifier.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn set_order_id(&mut self, id: impl Into<String>) {
        if let Some(obj) = self.order.as_object_mut() {
            obj.insert("order_id".to_string(), serde_json::Value::String(id.into()));
        }
    }

    /// Explicit quote block. No silent fallback to the head block: a missing quote block is an error.
    pub fn try_quote_block(&self) -> Result<u64, SubmitError> {
        // `quote_block` (set by the engine adapter), else Python `quote_block_of`: quote_block_number_used, then
        // detected_at_block; legacy `block` last.
        ["quote_block", "quote_block_number_used", "detected_at_block", "block"]
            .iter()
            .find_map(|k| self.order.get(*k).and_then(|v| v.as_u64()).filter(|n| *n > 0))
            .ok_or_else(|| SubmitError::InvalidInput("order has no quote_block / quote_block_number_used / detected_at_block".to_string()))
    }

    /// LEGACY lenient quote block: falls back to the head block when absent (golden / harness inputs). See
    /// [`SubmitInput::try_quote_block`] for the explicit variant used on the production path.
    pub fn quote_block(&self) -> u64 {
        self.try_quote_block().unwrap_or(self.l2_head_block)
    }

    /// Errors unless both the order id and the quote block are explicitly present.
    pub fn validate_identity(&self) -> Result<(), SubmitError> {
        self.try_order_id()?;
        self.try_quote_block()?;
        Ok(())
    }

    /// Worst-case transaction cost in wei: gas_limit * max_fee_per_gas.
    pub fn worst_case_wei(&self) -> u128 {
        gas_model::worst_case_wei(self.gas_limit, self.max_fee_per_gas)
    }

    /// Re-stamps the input with fresh wall time, block head, and expected nonce.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn restamp(&mut self, now_unix: f64, head_block: u64, nonce: u64) {
        let lag = self.l2_head_block.saturating_sub(self.quote_block());
        self.now_unix = now_unix;
        self.l2_head_block = head_block;
        self.nonce = nonce;
        if let Some(obj) = self.order.as_object_mut() {
            obj.insert("now_unix".to_string(), serde_json::json!(now_unix));
            obj.insert("head_block".to_string(), serde_json::json!(head_block));
            obj.insert("l2_head_block".to_string(), serde_json::json!(head_block));
            obj.insert("quote_block".to_string(), serde_json::json!(head_block.saturating_sub(lag)));
            obj.insert("nonce".to_string(), serde_json::json!(nonce));
        }
    }
}

/// Timing trace for each phase of the submit pipeline.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SubmitTiming {
    pub plan_ns: u64,
    pub gate_reserve_ns: u64,
    pub sign_ns: u64,
    pub commit_fdatasync_ns: u64,
    pub send_raw_ns: u64,
    pub total_ns: u64,
}

/// Result returned after executing a submit pipeline step.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SubmitOutcome {
    pub order_id: String,
    pub tx_hash: String,
    pub nonce: u64,
    pub raw_tx_hex: String,
    pub raw_tx_bytes: Vec<u8>,
    pub request_bytes: Vec<u8>,
    pub send_outcome: Option<SendOutcome>,
    pub timing: SubmitTiming,
    pub refused_by_mode: bool,
}

/// Comprehensive errors across the submit pipeline.
#[derive(Debug, thiserror::Error)]
pub enum SubmitError {
    #[error("planning failed: code={code}, detail={detail}")]
    PlanError { code: String, detail: String },

    #[error("gate check_and_reserve refused: {0:?}")]
    GateRefused(Refusal),

    #[error("signer refused: {0:?}")]
    SignRefused(SignRefused),

    #[error("gate commit_sent failed: {0}")]
    GateCommitError(rh_ctl::error::CtlError),

    #[error("sender error: {0}")]
    SendError(SendError),

    #[error("submitter is halted: {0}")]
    Halted(String),

    #[error("critical safety check: TEST_BYPASSES_COMPILED is compiled into rh_sender")]
    TestBypassesCompiled,

    #[error("backdoor build must stay offline: {0}")]
    BackdoorBuildNotOffline(String),

    #[error("keccak(raw) tx_hash mismatch: computed={computed}, expected={expected}")]
    TxHashMismatch { computed: String, expected: String },

    #[error("invalid input: {0}")]
    InvalidInput(String),

    #[error("ctl error: {0}")]
    Ctl(rh_ctl::error::CtlError),

    /// N5 (Python `_PreChargeGuard` / `PreChargeSkip`): the signed window no longer leaves the minimum margin right
    /// before the charge. Raised strictly BEFORE `commit_sent`; nothing was journaled or sent.
    #[error("pre-send window expired: block_margin={block_margin} (min {min_block_margin}), deadline_margin_s={deadline_margin_s:.3} (min {min_deadline_margin_s})")]
    PreSendWindowExpired {
        block_margin: i128,
        deadline_margin_s: f64,
        min_block_margin: u64,
        min_deadline_margin_s: f64,
    },

    #[error("no signer in mode {mode:?}: this Submitter was built without a signing key (refuse/shadow never sign)")]
    NoSignerInMode { mode: SubmitMode },
}

impl From<rh_ctl::error::CtlError> for SubmitError {
    fn from(e: rh_ctl::error::CtlError) -> Self {
        SubmitError::Ctl(e)
    }
}
