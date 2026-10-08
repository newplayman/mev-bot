//! Submitter: Coordinates the complete send chain for rh-hotpath.
//!
//! Enforces strict ordering invariant:
//! 1. `rh_plan` (calldata + sim calldata + guards)
//! 2. `rh_ctl` Gate::check_and_reserve (fail-closed check & slot reservation)
//! 3. `rh_signer` sign_execute_arb_guarded (restricted signer)
//! 4. `rh_ctl` Gate::commit_sent (journal fdatasync & state commit)
//! 5. `rh_sender` send_raw (single choke point broadcast, refuse by default)
//!
//! Followed by receipt/outcome ingestion:
//! 6. `rh_ctl` Gate::report_outcome -> order_outcome
//! 7. wait for outcome_ack before the next order (enforced by the gate).

use crate::types::{SubmitError, SubmitInput, SubmitMode, SubmitOutcome, SubmitTiming};
use rh_ctl::clock::DynBlockClock;
use rh_ctl::error::{Refusal, RefusalReason};
use rh_ctl::gate::{CheckOrder, Gate};
use rh_ctl::types::{OrderOutcome, OrderSent, OutcomeAck, OutcomeResult, TokenDelta};
use rh_plan::{build_live_plan, LivePlanConfig};
use rh_sender::types::{LiveKeys, SignedRawTx};
#[cfg(any(feature = "live", feature = "test-mock"))]
use rh_sender::types::Mode as SenderMode;
use rh_sender::Sender;
use rh_signer::signer::ExecutorSigner;
use crate::shadow_observer::ShadowCandidateObserver;
use std::sync::Arc;
use std::time::Instant;
use tiny_keccak::{Hasher, Keccak};

fn compute_tx_hash(raw_bytes: &[u8]) -> String {
    let mut hasher = Keccak::v256();
    let mut output = [0u8; 32];
    hasher.update(raw_bytes);
    hasher.finalize(&mut output);
    format!("0x{}", hex::encode(output))
}

/// N5 pure window re-check (Python `_PreChargeGuard._recheck_margins`, live_runner.py:1134-1141):
/// `blocks_left = max_block - highest head seen`, `secs_left = deadline - now`; refuse when either is below its
/// minimum. A window that does not fit u64 can never be valid and is refused (fail closed). No IO, no allocation.
pub fn pre_send_window_check(
    plan: &rh_plan::PlanDto,
    head_now: u64,
    now_s: f64,
    min_block_margin: u64,
    min_deadline_margin_s: f64,
) -> Result<(), SubmitError> {
    let (block_margin, deadline_margin_s) = match (
        u64::try_from(plan.max_block_number).ok(),
        u64::try_from(plan.deadline).ok(),
    ) {
        (Some(mb), Some(dl)) => (mb as i128 - head_now as i128, dl as f64 - now_s),
        _ => (i128::MIN, f64::NEG_INFINITY),
    };
    if block_margin < min_block_margin as i128 || deadline_margin_s < min_deadline_margin_s {
        return Err(SubmitError::PreSendWindowExpired {
            block_margin,
            deadline_margin_s,
            min_block_margin,
            min_deadline_margin_s,
        });
    }
    Ok(())
}

/// Main submit chain coordinator.
pub struct Submitter {
    gate: Arc<Gate>,
    /// `None` for refuse/shadow built via [`Submitter::new_unsigned`]: no key material exists in the process.
    signer: Option<Arc<ExecutorSigner>>,
    sender: Option<Sender>,
    block_clock: DynBlockClock,
    live_keys: Option<LiveKeys>,
    cli_confirmed: bool,
    mode: SubmitMode,
    /// N5: `(min_block_margin, min_deadline_margin_s)` for the pre-send window re-check; `None` = check disabled
    /// (golden / harness paths that do not model a moving head).
    pre_send_margins: Option<(u64, f64)>,
    /// When true, `submit_order` rejects an input without explicit order id / quote block.
    require_explicit_identity: bool,
    /// Opt-in, bounded observer for shadow candidate eth_call replay. Never enabled implicitly.
    shadow_candidate_observer: Option<ShadowCandidateObserver>,
    plan_config: Option<Arc<LivePlanConfig>>,
    #[cfg(any(test, feature = "test-mock"))]
    tamper_tx_hash: bool,
}

impl Submitter {
    /// Creates a production Submitter.
    ///
    /// SAFETY CHOKE POINT:
    /// - If mode is Live, verifies:
    ///   1. `rh_sender::TEST_BYPASSES_COMPILED` is strictly `false`.
    ///   2. `live_keys` is provided.
    ///   3. `cli_confirmed` is true.
    ///   4. sender is present and its mode matches Live.
    /// - In Refuse or Shadow mode, sender can be omitted (None) to avoid opening network sockets.
    pub fn new(
        gate: Arc<Gate>,
        signer: Arc<ExecutorSigner>,
        sender: impl Into<Option<Sender>>,
        block_clock: DynBlockClock,
        #[allow(unused_mut)]
        mut live_keys: Option<LiveKeys>,
        cli_confirmed: bool,
        mode: SubmitMode,
    ) -> Result<Self, SubmitError> {
        let sender = sender.into();
        #[cfg(any(feature = "live", feature = "test-mock"))]
        if mode == SubmitMode::Live {
            if crate::TEST_BYPASSES_COMPILED {
                return Err(SubmitError::TestBypassesCompiled);
            }
            if live_keys.is_none() {
                return Err(SubmitError::InvalidInput(
                    "Live mode requires valid LiveKeys token".to_string(),
                ));
            }
            if !cli_confirmed {
                return Err(SubmitError::InvalidInput(
                    "Live mode requires cli_confirmed=true".to_string(),
                ));
            }
            let s = sender.as_ref().ok_or_else(|| {
                SubmitError::InvalidInput("Live mode requires valid Sender instance".to_string())
            })?;
            if s.mode() != SenderMode::Live {
                return Err(SubmitError::InvalidInput(
                    "Sender mode must be configured as Live for Live submitter".to_string(),
                ));
            }
        }
        #[cfg(feature = "test-mock")]
        if mode == SubmitMode::MockLive {
            let s = sender.as_ref().ok_or_else(|| {
                SubmitError::InvalidInput(
                    "mock-live mode requires valid Sender connected to loopback mock".to_string(),
                )
            })?;
            if s.mode() != SenderMode::Live {
                return Err(SubmitError::InvalidInput(
                    "Sender mode must be configured as Live for mock-live submitter".to_string(),
                ));
            }
        }

        #[cfg(not(feature = "test-mock"))]
        if mode == SubmitMode::MockLive {
            return Err(SubmitError::InvalidInput(
                "mock-live mode not compiled in (build with feature test-mock)".to_string(),
            ));
        }

        // M1 fail-closed: any mode that can SEND must refuse to start without an attached poller snapshot.
        if mode == SubmitMode::MockLive && !gate.has_nonce_snapshot() {
            return Err(SubmitError::InvalidInput(
                "send-capable mode requires Gate with attached nonce poller snapshot (M1 fail-closed)".to_string(),
            ));
        }
        #[cfg(any(feature = "live", feature = "test-mock"))]
        if mode == SubmitMode::Live && !gate.has_nonce_snapshot() {
            return Err(SubmitError::InvalidInput(
                "send-capable mode requires Gate with attached nonce poller snapshot (M1 fail-closed)".to_string(),
            ));
        }

        #[cfg(feature = "test-mock")]
        if mode == SubmitMode::MockLive && live_keys.is_none() {
            live_keys = Some(LiveKeys::new_test_token());
        }
        let cli_confirmed = if mode == SubmitMode::MockLive {
            true
        } else {
            cli_confirmed
        };

        Ok(Self {
            gate,
            signer: Some(signer),
            sender,
            block_clock,
            live_keys,
            cli_confirmed,
            mode,
            pre_send_margins: None,
            require_explicit_identity: false,
            shadow_candidate_observer: None,
            plan_config: None,
            #[cfg(any(test, feature = "test-mock"))]
            tamper_tx_hash: false,
        })
    }

    /// Builds a Submitter that holds NO signer at all. Only Refuse / Shadow are allowed: those modes return
    /// before the sign stage, so no key material has to exist in the process. Any other mode is an error.
    pub fn new_unsigned(
        gate: Arc<Gate>,
        sender: impl Into<Option<Sender>>,
        block_clock: DynBlockClock,
        mode: SubmitMode,
    ) -> Result<Self, SubmitError> {
        if mode != SubmitMode::Refuse && mode != SubmitMode::Shadow {
            return Err(SubmitError::NoSignerInMode { mode });
        }
        Ok(Self {
            gate,
            signer: None,
            sender: sender.into(),
            block_clock,
            live_keys: None,
            cli_confirmed: false,
            mode,
            pre_send_margins: None,
            require_explicit_identity: false,
            shadow_candidate_observer: None,
            plan_config: None,
            #[cfg(any(test, feature = "test-mock"))]
            tamper_tx_hash: false,
        })
    }

    /// Explicitly configure the strictly-parsed typed plan config (P4/B2: avoids re-parsing lax config at runtime).
    pub fn set_plan_config(&mut self, cfg: Arc<LivePlanConfig>) {
        self.plan_config = Some(cfg);
    }

    /// Enables the N5 pre-send window re-check (Python `_PreChargeGuard`: `maxBlock - highest head >= min_block_margin`
    /// and `deadline - now >= min_deadline_margin_s`, evaluated right before the charge).
    pub fn set_pre_send_margins(&mut self, min_block_margin: u64, min_deadline_margin_s: f64) {
        self.pre_send_margins = Some((min_block_margin, min_deadline_margin_s));
    }

    /// Production switch: reject inputs without explicit order id / quote block instead of synthesising them.
    pub fn set_require_explicit_identity(&mut self, on: bool) {
        self.require_explicit_identity = on;
    }

    /// Attach a report-only candidate observer. The observer is restricted to Shadow mode so
    /// simulation artifacts cannot become a side channel in a send-capable mode.
    pub fn set_shadow_candidate_observer(
        &mut self,
        observer: ShadowCandidateObserver,
    ) -> Result<(), SubmitError> {
        if self.mode != SubmitMode::Shadow {
            return Err(SubmitError::InvalidInput(
                "shadow candidate observer is only available in Shadow mode".to_string(),
            ));
        }
        self.shadow_candidate_observer = Some(observer);
        Ok(())
    }

    fn observe_shadow_candidate<F>(&self, candidate_id: Option<u64>, stage: &str, detail: F)
    where
        F: FnOnce() -> serde_json::Value,
    {
        write_shadow_candidate_observation(
            self.shadow_candidate_observer.as_ref(),
            candidate_id,
            stage,
            detail,
        );
    }

    /// Configured pre-send margins `(min_block_margin, min_deadline_margin_s)`.
    pub fn pre_send_margins(&self) -> Option<(u64, f64)> {
        self.pre_send_margins
    }

    pub fn has_plan_config(&self) -> bool { self.plan_config.is_some() }

    /// Whether explicit identity is required.
    pub fn require_explicit_identity(&self) -> bool {
        self.require_explicit_identity
    }


    /// True when a signer is present.
    pub fn has_signer(&self) -> bool {
        self.signer.is_some()
    }

    /// The signer, or the distinct [`SubmitError::NoSignerInMode`] when none exists (always the case for
    /// Refuse / Shadow built through [`Submitter::new_unsigned`]). The sign stage goes through this.
    pub fn require_signer(&self) -> Result<&Arc<ExecutorSigner>, SubmitError> {
        self.signer
            .as_ref()
            .ok_or(SubmitError::NoSignerInMode { mode: self.mode })
    }

    /// Test constructor: allows testing Live against local mock TLS endpoints.
    /// Strictly gated by `#[cfg(any(test, feature = "test-mock"))]`.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn new_test_mock(
        gate: Arc<Gate>,
        signer: Arc<ExecutorSigner>,
        sender: impl Into<Option<Sender>>,
        block_clock: DynBlockClock,
        live_keys: Option<LiveKeys>,
        cli_confirmed: bool,
        mode: SubmitMode,
    ) -> Self {
        Self {
            gate,
            signer: Some(signer),
            sender: sender.into(),
            block_clock,
            live_keys,
            cli_confirmed,
            mode,
            pre_send_margins: None,
            require_explicit_identity: false,
            shadow_candidate_observer: None,
            plan_config: None,
            tamper_tx_hash: false,
        }
    }

    /// Set tamper tx_hash hook for negative tests.
    #[cfg(any(test, feature = "test-mock"))]
    pub fn set_tamper_tx_hash_for_test(&mut self, tamper: bool) {
        self.tamper_tx_hash = tamper;
    }

    /// Current operational mode of the submit chain.
    pub fn mode(&self) -> SubmitMode {
        self.mode
    }

    /// Access to underlying gate.
    pub fn gate(&self) -> &Arc<Gate> {
        &self.gate
    }

    /// Access to underlying sender, if present.
    pub fn sender(&self) -> Option<&Sender> {
        self.sender.as_ref()
    }

    /// Mutable access to underlying sender, if present.
    pub fn sender_mut(&mut self) -> Option<&mut Sender> {
        self.sender.as_mut()
    }

    /// Propagates sender halt to gate if sender is halted and gate is not.
    pub fn check_propagate_sender_halt(&self) {
        if let Some(ref sender) = self.sender
            && sender.is_halted()
            && !self.gate.is_halted()
        {
            let reason = sender
                .halt_reason()
                .unwrap_or_else(|| "unknown".to_string());
            self.halt_after_outcome(&format!("SENDER_HALTED: {}", reason));
        }
    }

    fn halt_after_outcome(&self, reason: &str) {
        #[cfg(feature = "live")]
        if self.mode == SubmitMode::Live {
            let shutdown_reason = if self.gate.is_halted() && !self.gate.is_halt_latched() {
                if self.gate.is_kill_file_present() {
                    "LIVE_STOP_PRESENT"
                } else {
                    "SIGTERM"
                }
            } else {
                reason
            };
            self.gate.halt_deferred(shutdown_reason);
            return;
        }
        self.gate.halt(reason);
    }

    /// Checks if either gate or sender is halted, propagating sender halt to gate.
    pub fn is_halted(&self) -> bool {
        self.check_propagate_sender_halt();
        self.gate.is_halted() || self.sender.as_ref().map(|s| s.is_halted()).unwrap_or(false)
    }

    /// Retrieves last built request bytes from sender buffer.
    pub fn last_built_request_bytes(&self) -> Vec<u8> {
        self.sender.as_ref().map(|s| s.last_built_request_bytes()).unwrap_or_default()
    }

    /// Recovers open/in-flight orders from the gate's presend journal upon crash restart.
    pub fn recover_open_orders(&self) -> Result<Vec<OrderSent>, SubmitError> {
        self.gate
            .recover_open_orders_from_journal()
            .map_err(SubmitError::GateCommitError)
    }

    /// Executes the complete submit chain for an accepted order.
    ///
    /// Invariant:
    /// 1. plan
    /// 2. check_and_reserve
    /// 3. sign
    /// 4. commit_sent (journal fdatasync)
    /// 5. send_raw
    ///
    /// Any failure before `send_raw` results in `gate.abort(permit, reason)` with zero bytes written.
    pub fn submit_order(&mut self, input: &SubmitInput) -> Result<SubmitOutcome, SubmitError> {
        let t_total_start = Instant::now();
        let shadow_candidate_id = if self.mode == SubmitMode::Shadow {
            self.shadow_candidate_observer.as_ref().map(ShadowCandidateObserver::next_candidate_id)
        } else {
            None
        };
        self.observe_shadow_candidate(shadow_candidate_id, "candidate_seen", || serde_json::json!({
            "order_id": input.order_id(),
            "quote_block": input.quote_block(),
            "head_block": input.l2_head_block,
            "epoch": input.canonical_epoch_value(),
            "block_hash": input.canonical_block_hash_value(),
            "lane": input.candidate_lane_value(),
            "candidate_order": &input.order,
        }));

        // production path: explicit identity (no synthetic id / head-block fallback)
        if self.require_explicit_identity {
            input.validate_identity()?;
        }

        // 0. Pre-flight halted check
        self.check_propagate_sender_halt();
        if self.is_halted() {
            let reason = self.sender.as_ref().and_then(|s| s.halt_reason());
            let msg = if let Some(r) = reason {
                format!("Submitter is halted due to sender halt: {}", r)
            } else {
                "Submitter is halted due to previous failure or gate latch".to_string()
            };
            return Err(SubmitError::Halted(msg));
        }

        // H3 & M2 Cross-check: check wall time drift against gate's own clock (|Δnow| <= 2s)
        // Strictly reject non-finite now (NaN/±inf) and non-positive now via !is_finite() before any comparison
        if !input.now_unix.is_finite() || input.now_unix <= 0.0 {
            return Err(SubmitError::GateRefused(Refusal {
                order_id: input.order_id(),
                reason: RefusalReason::WallTimeDrift,
                quote_block: input.quote_block(),
                head_block: input.l2_head_block,
            }));
        }
        let gate_now_sec = (self.gate.wall_now_ms() as f64) / 1000.0;
        if (input.now_unix - gate_now_sec).abs() > 2.0 {
            return Err(SubmitError::GateRefused(Refusal {
                order_id: input.order_id(),
                reason: RefusalReason::WallTimeDrift,
                quote_block: input.quote_block(),
                head_block: input.l2_head_block,
            }));
        }

        // M2 Cross-check: check head against independent block clock
        if !self.block_clock.head_is_fresh(self.gate.config().max_head_age_ms) {
            return Err(SubmitError::GateRefused(Refusal {
                order_id: input.order_id(), reason: RefusalReason::HeadStale,
                quote_block: input.quote_block(), head_block: input.l2_head_block,
            }));
        }
        let clock_head = self.block_clock.head_block();
        if input.l2_head_block != clock_head {
            return Err(SubmitError::GateRefused(Refusal {
                order_id: input.order_id(),
                reason: RefusalReason::HeadBlockMismatch,
                quote_block: input.quote_block(),
                head_block: input.l2_head_block,
            }));
        }

        // 1. Stage 1: rh_plan
        let t_plan = Instant::now();
        let plan_cfg = match &self.plan_config {
            Some(c) => c.as_ref().clone(),
            None => {
                #[cfg(any(test, feature = "test-mock"))]
                { LivePlanConfig::from_json(&input.config) }
                #[cfg(not(any(test, feature = "test-mock")))]
                { return Err(SubmitError::InvalidInput("strict plan_config was not attached to Submitter".to_string())); }
            }
        };
        let plan_out = match build_live_plan(
            &input.order,
            input.l2_head_block as i64,
            input.now_unix as i64,
            input.gas_price_wei as i64,
            input.eth_usd,
            input.quote_token_usd,
            &plan_cfg,
            // D2: minProfit is priced with the UN-multiplied estimate (Python live_plan.py:358);
            // only the signed tx gas limit below carries the x1.3 multiplier.
            Some(input.plan_gas_limit_est),
        ) {
            Ok(plan) => plan,
            Err(e) => {
                self.observe_shadow_candidate(shadow_candidate_id, "plan_rejected", || serde_json::json!({
                    "order_id": input.order_id(),
                    "quote_block": input.quote_block(),
                    "head_block": input.l2_head_block,
                    "epoch": input.canonical_epoch_value(),
                    "block_hash": input.canonical_block_hash_value(),
                    "lane": input.candidate_lane_value(),
                    "code": e.code.to_string(),
                    "detail": e.detail,
                }));
                return Err(SubmitError::PlanError {
                    code: e.code.to_string(),
                    detail: e.detail,
                });
            }
        };
        let plan_ns = t_plan.elapsed().as_nanos() as u64;

        self.observe_shadow_candidate(shadow_candidate_id, "plan_built", || serde_json::json!({
            "order_id": input.order_id(),
            "quote_block": input.quote_block(),
            "head_block": input.l2_head_block,
            "epoch": input.canonical_epoch_value(),
            "block_hash": input.canonical_block_hash_value(),
            "lane": input.candidate_lane_value(),
            "now_unix": input.now_unix,
            "gas_limit": input.gas_limit,
            "gas_price_wei": input.gas_price_wei.to_string(),
            "max_fee_per_gas": input.max_fee_per_gas.to_string(),
            "max_priority_fee_per_gas": input.max_priority_fee_per_gas.to_string(),
            "eth_usd": input.eth_usd,
            "quote_token_usd": input.quote_token_usd,
            "min_profit_floor": input.min_profit_floor.map(|v| v.to_string()),
            "plan": &plan_out.plan_dto,
            "guards": &plan_out.guards_dto,
            "calldata": &plan_out.calldata_hex,
            "sim_calldata": &plan_out.sim_calldata_hex,
            "min_profit_raw": plan_out.min_profit_raw.to_string(),
            "v2_guard_band_fallback_exact": plan_out.v2_guard_band_fallback_exact,
            "v2_guard_band_fallback_large_excess": plan_out.v2_guard_band_fallback_large_excess,
            "candidate_order": &input.order,
        }));

        // 2. Stage 2: rh_ctl check_and_reserve
        let order_id = input.order_id();
        let quote_block = input.quote_block();
        let worst_case_wei = input.worst_case_wei();

        let check_order = CheckOrder {
            order_id: order_id.clone(),
            quote_block,
            head_block: input.l2_head_block,
            now_unix: input.now_unix,
            nonce: input.nonce,
            worst_case_wei,
        };

        let t_gate = Instant::now();
        let mut permit = match self.gate.check_and_reserve(&check_order) {
            Ok(permit) => permit,
            Err(refusal) => {
                let gate_reserve_ns = t_gate.elapsed().as_nanos() as u64;
                self.observe_shadow_candidate(shadow_candidate_id, "gate_result", || serde_json::json!({
                    "order_id": input.order_id(), "outcome": "refused",
                    "reason": format!("{:?}", refusal.reason),
                    "quote_block": refusal.quote_block, "head_block": refusal.head_block,
                    "epoch": input.canonical_epoch_value(),
                    "block_hash": input.canonical_block_hash_value(),
                    "lane": input.candidate_lane_value(),
                    "gate_reserve_ns": gate_reserve_ns,
                }));
                return Err(SubmitError::GateRefused(refusal));
            }
        };
        let gate_reserve_ns = t_gate.elapsed().as_nanos() as u64;
        self.observe_shadow_candidate(shadow_candidate_id, "gate_result", || serde_json::json!({
            "order_id": input.order_id(), "outcome": "accepted",
            "quote_block": input.quote_block(), "head_block": input.l2_head_block,
            "epoch": input.canonical_epoch_value(),
            "block_hash": input.canonical_block_hash_value(),
            "lane": input.candidate_lane_value(),
            "gate_reserve_ns": gate_reserve_ns,
        }));

        // Pre-signing SignerLimits check in Gate (L3)
        if let Err(reason) = self.gate.check_signer_limits(input.gas_limit, input.max_fee_per_gas) {
            let _ = self.gate.refuse_order(permit, reason.as_str());
            return Err(SubmitError::GateRefused(Refusal {
                order_id,
                reason,
                quote_block,
                head_block: input.l2_head_block,
            }));
        }

        // M5: Refuse/Shadow mode stops BEFORE commit:
        // No real-key signing, no journal append, no lease debit, no nonce increment, no ack_pending.
        // Sends refused{order_id, reason: "refuse_mode", quote_block, head_block} to Python bridge.
        let reaches_signing = self.mode == SubmitMode::MockLive
            || {
        #[cfg(any(feature = "live", feature = "test-mock"))]
                {
                    self.mode == SubmitMode::Live
                }
                #[cfg(not(any(feature = "live", feature = "test-mock")))]
                {
                    false
                }
            };
        if !reaches_signing {
            self.observe_shadow_candidate(shadow_candidate_id, "submit_mode_result", || serde_json::json!({
                "order_id": input.order_id(), "result": "refused_by_mode",
                "submit_mode": "Shadow", "signing_reached": false,
                "quote_block": input.quote_block(), "head_block": input.l2_head_block,
                "epoch": input.canonical_epoch_value(),
                "block_hash": input.canonical_block_hash_value(),
                "lane": input.candidate_lane_value(),
                "journal_written": false, "send_called": false
            }));
            let total_ns = t_total_start.elapsed().as_nanos() as u64;
            let _ = self.gate.refuse_order(permit, "refuse_mode");
            return Ok(SubmitOutcome {
                order_id,
                tx_hash: String::new(),
                nonce: input.nonce,
                raw_tx_hex: String::new(),
                raw_tx_bytes: Vec::new(),
                request_bytes: Vec::new(),
                send_outcome: None,
                timing: SubmitTiming {
                    plan_ns,
                    gate_reserve_ns,
                    sign_ns: 0,
                    commit_fdatasync_ns: 0,
                    send_raw_ns: 0,
                    total_ns,
                },
                refused_by_mode: true,
            });
        }

        // 3. Stage 3: rh_signer sign_execute_arb_guarded
        let t_sign = Instant::now();
        let signer = match self.require_signer() {
            Ok(s) => Arc::clone(s),
            Err(e) => {
                let _ = self.gate.abort(permit, "no signer in this mode");
                return Err(e);
            }
        };
        let signed = match signer.sign_execute_arb_guarded(
            &plan_out.calldata_hex,
            input.nonce,
            input.gas_limit,
            input.max_fee_per_gas,
            input.max_priority_fee_per_gas,
            input.l2_head_block,
            input.now_unix,
            input.min_profit_floor,
            Some(&plan_out.sim_calldata_hex),
        ) {
            Ok(s) => s,
            Err(err) => {
                let abort_reason = format!("signer refused: {:?}", err);
                let _ = self.gate.abort(permit, &abort_reason);
                return Err(SubmitError::SignRefused(err));
            }
        };
        let sign_ns = t_sign.elapsed().as_nanos() as u64;

        #[cfg(any(test, feature = "test-mock"))]
        let mut signed = signed;
        #[cfg(any(test, feature = "test-mock"))]
        if self.tamper_tx_hash {
            signed.tx_hash = "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string();
        }

        // Recommended check: verify keccak(raw) == tx_hash before writing
        let computed_tx_hash = compute_tx_hash(&signed.raw);
        if computed_tx_hash != signed.tx_hash {
            let abort_reason = format!(
                "keccak(raw) mismatch: computed={}, signed={}",
                computed_tx_hash, signed.tx_hash
            );
            let _ = self.gate.abort(permit, &abort_reason);
            return Err(SubmitError::TxHashMismatch {
                computed: computed_tx_hash,
                expected: signed.tx_hash,
            });
        }

        // N5: pre-send window re-check against the LATEST in-memory head and the wall clock (no RPC, no IO).
        // Python live_runner.py:1132-1140 `_PreChargeGuard._recheck_margins`:
        //   blocks_left = max_block - runner._max_head ; secs_left = deadline - utc_epoch()
        //   if blocks_left < min_block_margin or secs_left < min_deadline_margin_s: raise PreChargeSkip
        if !self.block_clock.head_is_fresh(self.gate.config().max_head_age_ms) {
            let _ = self.gate.abort(permit, "stale node head before send");
            return Err(SubmitError::GateRefused(Refusal {
                order_id: input.order_id(), reason: RefusalReason::HeadStale,
                quote_block: input.quote_block(), head_block: input.l2_head_block,
            }));
        }
        if let Some((min_block, min_deadline_s)) = self.pre_send_margins {
            let head_now = self.block_clock.head_block();
            let now_s = (self.gate.wall_now_ms() as f64) / 1000.0;
            if let Err(e) = pre_send_window_check(
                &plan_out.plan_dto,
                head_now,
                now_s,
                min_block,
                min_deadline_s,
            ) {
                let _ = self.gate.abort(permit, "pre-send window expired");
                return Err(e);
            }
        }



        // Pre-commit halt / kill-file check: if LIVE_STOP appeared between reserve and commit
        #[cfg(feature = "test-mock")]
        if std::env::var("RH_TEST_HOOK_BEFORE_COMMIT").is_ok() {
            use std::io::Write;
            eprintln!("RH_TEST: BEFORE_COMMIT");
            let _ = std::io::stderr().flush();
            if let Ok(pause_ms) = std::env::var("RH_TEST_PAUSE_BEFORE_COMMIT_MS") {
                let ms = pause_ms.parse::<u64>().unwrap_or(200);
                std::thread::sleep(std::time::Duration::from_millis(ms));
            }
        }

        if self.is_halted() || self.gate.is_kill_file_present() {
            let stop_reason = if self.gate.is_kill_file_present() {
                "LIVE_STOP_PRESENT".to_string()
            } else {
                self.gate.halt_reason().unwrap_or_else(|| "HALTED".to_string())
            };
            let _ = self.gate.abort(permit, &stop_reason);
            self.halt_after_outcome(&stop_reason);
            return Err(SubmitError::Halted(stop_reason));
        }

        // 4. Stage 4: rh_ctl commit_sent (journal fdatasync & state commit)
        let t_commit = Instant::now();
        let t_int_ns = self.gate.monotonic_now_ns();
        // m8 / D2: persist the signed raw tx length and its keccak256 (== tx_hash, verified above)
        // in the durable intent record.
        let mut raw_keccak = [0u8; 32];
        if let Ok(bytes) = hex::decode(signed.tx_hash.trim_start_matches("0x"))
            && bytes.len() == 32
        {
            raw_keccak.copy_from_slice(&bytes);
        }
        if let Err(e) = self.gate.commit_sent_with_raw(
            &mut permit,
            signed.tx_hash.clone(),
            t_int_ns,
            signed.raw.len() as u32,
            raw_keccak,
        ) {
            // P4d review item 1: the lease was revoked / governor_ok went false between reserve and
            // commit. Nothing was journaled or debited and nothing was sent: surface it as a normal
            // gate refusal (the permit drop releases in_flight).
            if let rh_ctl::CtlError::CommitRefused(reason) = e {
                let refusal = Refusal {
                    order_id: order_id.clone(),
                    reason,
                    quote_block,
                    head_block: input.l2_head_block,
                };
                drop(permit);
                return Err(SubmitError::GateRefused(refusal));
            }
            let abort_reason = format!("gate commit_sent failed: {:?}", e);
            let _ = self.gate.abort(permit, &abort_reason);
            return Err(SubmitError::GateCommitError(e));
        }
        let commit_fdatasync_ns = t_commit.elapsed().as_nanos() as u64;

        #[cfg(feature = "test-mock")]
        if std::env::var("RH_TEST_HOOK_AFTER_COMMIT_BEFORE_SEND").is_ok() {
            use std::io::Write;
            eprintln!("RH_TEST: AFTER_COMMIT_BEFORE_SEND");
            let _ = std::io::stderr().flush();
            if let Ok(pause_ms) = std::env::var("RH_TEST_PAUSE_AFTER_COMMIT_MS") {
                let ms = pause_ms.parse::<u64>().unwrap_or(200);
                std::thread::sleep(std::time::Duration::from_millis(ms));
            }
        }

        // Post-commit halt / kill-file check: if LIVE_STOP appeared between commit and send
        if self.is_halted() || self.gate.is_kill_file_present() {
            let stop_reason = if self.gate.is_kill_file_present() {
                "LIVE_STOP_PRESENT".to_string()
            } else {
                self.gate.halt_reason().unwrap_or_else(|| "HALTED".to_string())
            };
            match self.gate.report_outcome(
                &order_id,
                OutcomeResult::NotIncluded,
                worst_case_wei,
                None,
                None,
                Vec::new(),
            ) {
                Ok(Some(_)) => {}
                other => eprintln!(
                    "rh_submit: post-commit stop: report_outcome for {} did not settle: {:?}",
                    order_id, other
                ),
            }
            self.halt_after_outcome(&stop_reason);
            return Err(SubmitError::Halted(stop_reason));
        }

        #[cfg(feature = "test-mock")]
        if std::env::var("RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND").is_ok() {
            use std::io::Write;
            eprintln!("RH_TEST: INTENT_DURABLE_BEFORE_SEND");
            let _ = std::io::stderr().flush();
            loop {
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
        }

        // 5. Stage 5: rh_sender send_raw
        let raw_tx = SignedRawTx {
            order_id: order_id.clone(),
            tx_hash: signed.tx_hash.clone(),
            nonce: signed.nonce,
            raw_bytes: signed.raw.clone(),
            timestamp_max: None,
        };

        let sender = match self.sender.as_mut() {
            Some(s) => s,
            None => {
                let _ = self.gate.report_outcome(
                    &order_id,
                    OutcomeResult::NotIncluded,
                    worst_case_wei,
                    None,
                    None,
                    Vec::new(),
                );
                self.halt_after_outcome("missing sender in broadcast mode after commit_sent");
                return Err(SubmitError::Halted(
                    "missing sender in broadcast mode after commit_sent".to_string(),
                ));
            }
        };

        let t_send = Instant::now();
        let send_res = sender.send_raw(
            &raw_tx,
            self.live_keys.as_ref(),
            &permit,
            self.cli_confirmed,
        );
        let send_raw_ns = t_send.elapsed().as_nanos() as u64;

        let request_bytes = sender.last_built_request_bytes();

        let send_outcome = match send_res {
            Ok(outcome) => outcome,
            Err(e) => {
                // m3 (recorded): this ERROR path runs on the hot thread and performs a journal write
                // (report_outcome -> append_outcome -> fdatasync). It is acceptable because the gate
                // halts right after, so no further order latency matters; it must NOT be copied to the
                // success path (success outcomes go through the aux worker, D5).
                // Post-commit send failure: halt and never reuse the nonce. A failed send_raw does NOT prove
                // the tx never reached the sequencer (the write may have succeeded and only the response
                // been lost), so the outcome is `expired_unknown` (worst case stays booked), never
                // `not_included`, which downstream (Python receipt_ledger.settle_not_included) reads as
                // "known never mined" and books 0 gas. Only receipt / nonce-slot evidence may prove
                // non-inclusion (P4d review item 5, R2).
                let _ = self.gate.report_outcome(
                    &order_id,
                    OutcomeResult::ExpiredUnknown,
                    worst_case_wei,
                    None,
                    None,
                    Vec::new(),
                );
                self.check_propagate_sender_halt();
                if !self.gate.is_halt_latched() {
                    self.halt_after_outcome(&format!("send_raw failed post-commit: {:?}", e));
                }
                return Err(SubmitError::SendError(e));
            }
        };

        // M3 (test-mock only): pause AFTER send_raw returned (bytes are on the wire / counted by the
        // mock sequencer) and BEFORE any outcome handling, so a kill -9 lands strictly after send.
        #[cfg(feature = "test-mock")]
        if std::env::var("RH_TEST_PAUSE_AFTER_SEND_RAW").is_ok() {
            use std::io::Write;
            eprintln!("RH_TEST: SENT_AFTER_SEND_RAW");
            let _ = std::io::stderr().flush();
            loop {
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
        }

        self.check_propagate_sender_halt();

        let total_ns = t_total_start.elapsed().as_nanos() as u64;
        let raw_tx_hex = signed.raw_hex();

        Ok(SubmitOutcome {
            order_id,
            tx_hash: signed.tx_hash,
            nonce: signed.nonce,
            raw_tx_hex,
            raw_tx_bytes: signed.raw,
            request_bytes,
            send_outcome: Some(send_outcome),
            timing: SubmitTiming {
                plan_ns,
                gate_reserve_ns,
                sign_ns,
                commit_fdatasync_ns,
                send_raw_ns,
                total_ns,
            },
            refused_by_mode: false,
        })
    }

    /// Reports receipt outcome to the gate, settling lease and clearing in-flight.
    pub fn report_outcome(
        &self,
        order_id: &str,
        result: OutcomeResult,
        gas_spent_wei: u128,
        block: Option<u64>,
        receipt_status: Option<u64>,
        token_deltas: Vec<TokenDelta>,
    ) -> Result<Option<OrderOutcome>, SubmitError> {
        let res = self
            .gate
            .report_outcome(
                order_id,
                result,
                gas_spent_wei,
                block,
                receipt_status,
                token_deltas,
            )
            .map_err(SubmitError::GateCommitError);
        self.check_propagate_sender_halt();
        res
    }

    /// Processes outcome ACK from control plane, clearing outcome_ack_pending and unblocking next order.
    pub fn process_outcome_ack(&self, ack: &OutcomeAck) -> Result<(), SubmitError> {
        self.gate.process_outcome_ack(ack);
        Ok(())
    }
}

fn write_shadow_candidate_observation<F>(
    observer: Option<&ShadowCandidateObserver>,
    candidate_id: Option<u64>,
    stage: &str,
    detail: F,
) where
    F: FnOnce() -> serde_json::Value,
{
    let (Some(observer), Some(candidate_id)) = (observer, candidate_id) else {
        return;
    };
    let detail = detail();
    let mut record = serde_json::Map::new();
    record.insert("schema".into(), serde_json::json!("shadow_candidate_observation_v1"));
    record.insert("run_id".into(), serde_json::json!(observer.run_id()));
    record.insert("candidate_seq".into(), serde_json::json!(candidate_id));
    record.insert("record".into(), serde_json::json!(stage));
    record.insert("stage".into(), serde_json::json!(stage));
    if let Some(fields) = detail.as_object() {
        record.extend(fields.iter().map(|(key, value)| (key.clone(), value.clone())));
    }
    let _ = observer.try_record(serde_json::Value::Object(record));
}

#[cfg(test)]
mod shadow_candidate_lazy_tests {
    use super::*;

    #[test]
    fn disabled_observation_does_not_build_json_detail() {
        write_shadow_candidate_observation(None, None, "plan_built", || {
            panic!("disabled observer must not evaluate candidate serialization")
        });
    }

    #[test]
    fn enabled_observation_records_canonical_context_across_stages() {
        let (tx, rx) = std::sync::mpsc::sync_channel(10);
        let obs = ShadowCandidateObserver::new(tx);
        let cand_id = obs.next_candidate_id();
        let expected_run_id = obs.run_id().to_string();

        let epoch_val = serde_json::json!(1u64);
        let block_hash_val = serde_json::json!("0x16e08c3d0e3ed8f3f1062a6c73a3eee6213f0ef5b851c980ec029a9cf7fa32ae");
        let lane_val = serde_json::json!("hot_candidate");

        write_shadow_candidate_observation(Some(&obs), Some(cand_id), "candidate_seen", || serde_json::json!({
            "order_id": "test_order_1",
            "quote_block": 83444835u64,
            "epoch": epoch_val,
            "block_hash": block_hash_val,
            "lane": lane_val,
            "candidate_order": {"id": "test_order_1"}
        }));

        write_shadow_candidate_observation(Some(&obs), Some(cand_id), "plan_built", || serde_json::json!({
            "order_id": "test_order_1",
            "quote_block": 83444835u64,
            "epoch": epoch_val,
            "block_hash": block_hash_val,
            "lane": lane_val,
            "calldata": "0x5e24f2390000000000000000",
        }));

        write_shadow_candidate_observation(Some(&obs), Some(cand_id), "gate_result", || serde_json::json!({
            "order_id": "test_order_1",
            "outcome": "accepted",
            "quote_block": 83444835u64,
            "epoch": epoch_val,
            "block_hash": block_hash_val,
            "lane": lane_val,
        }));

        let msg1 = rx.recv().expect("receive candidate_seen");
        assert_eq!(msg1["record"], "candidate_seen");
        assert_eq!(msg1["stage"], "candidate_seen");
        assert_eq!(msg1["run_id"], expected_run_id);
        assert_eq!(msg1["candidate_seq"], cand_id);
        assert_eq!(msg1["epoch"], 1u64);
        assert_eq!(msg1["block_hash"], "0x16e08c3d0e3ed8f3f1062a6c73a3eee6213f0ef5b851c980ec029a9cf7fa32ae");
        assert_eq!(msg1["lane"], "hot_candidate");

        let msg2 = rx.recv().expect("receive plan_built");
        assert_eq!(msg2["run_id"], expected_run_id);
        assert_eq!(msg2["candidate_seq"], cand_id);
        assert_eq!(msg2["epoch"], 1u64);
        assert_eq!(msg2["block_hash"], "0x16e08c3d0e3ed8f3f1062a6c73a3eee6213f0ef5b851c980ec029a9cf7fa32ae");

        let msg3 = rx.recv().expect("receive gate_result");
        assert_eq!(msg3["run_id"], expected_run_id);
        assert_eq!(msg3["candidate_seq"], cand_id);
        assert_eq!(msg3["epoch"], 1u64);
        assert_eq!(msg3["block_hash"], "0x16e08c3d0e3ed8f3f1062a6c73a3eee6213f0ef5b851c980ec029a9cf7fa32ae");
    }
}
