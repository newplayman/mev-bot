use crate::{AtsError, Result, request::Anchor};
use serde::{Deserialize, Serialize};

pub const HORIZONS_MS: [u64; 6] = [0, 50, 100, 250, 500, 1000];

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Knowledge {
    pub anchor: Anchor,
    pub received_at_ms: u64,
    pub validated_at_ms: u64,
    pub computed_at_ms: u64,
    pub boot_id: String,
    pub gap: bool,
}

impl Knowledge {
    pub fn causal_ready_ms(&self) -> u64 {
        self.received_at_ms
            .max(self.validated_at_ms)
            .max(self.computed_at_ms)
    }

    pub fn usable_at(&self, t: u64) -> Result<()> {
        self.anchor.validate()?;
        if self.gap
            || self.boot_id.is_empty()
            || self.validated_at_ms < self.received_at_ms
            || self.computed_at_ms < self.validated_at_ms
            || self.causal_ready_ms() > t
        {
            return Err(AtsError::StateMismatch);
        }
        Ok(())
    }
}

pub fn coherent(a: &Knowledge, b: &Knowledge, at_ms: u64) -> Result<()> {
    a.usable_at(at_ms)?;
    b.usable_at(at_ms)?;
    if a.anchor != b.anchor || a.boot_id != b.boot_id {
        return Err(AtsError::StateMismatch);
    }
    Ok(())
}

// This is agreement evidence, NEVER consensus/finality proof.
// Multi-failure domain: if domains disagree, reject without majority voting.
pub fn independent_agreement(samples: &[(String, String)], minimum: usize) -> Result<bool> {
    let domains: std::collections::BTreeSet<_> = samples.iter().map(|(d, _)| d).collect();
    if domains.len() < minimum || samples.is_empty() {
        return Ok(false);
    }
    let hash = &samples[0].1;
    if samples.iter().any(|(_, h)| h != hash) {
        return Err(AtsError::StateMismatch);
    }
    Ok(true)
}

pub const VALID_GAP_CODES: &[&str] = &[
    "SOURCE_UNAVAILABLE",
    "INSUFFICIENT_HISTORY",
    "FUTURE_KNOWLEDGE",
    "BOUNDARY_UNPROVEN",
    "BOUNDARY_COVERAGE_INSUFFICIENT",
    "HORIZON_OVERFLOW",
    "NO_CANDIDATE_OBSERVATION",
    "CLOCK_COHERENCE_MISMATCH",
    "SOURCE_AGREEMENT_MISMATCH",
    "UNVERIFIED_STATE_ANCHOR",
    "INCOMPLETE_PREFIX",
    "BOOT_COHERENCE_MISMATCH",
    "STATE_GAP",
    "STATE_NOT_READY",
    "INVALID_ANCHOR",
    "EMPTY_BOOT_ID",
    "BOUNDARY_BLOCK_MISMATCH",
    "BOUNDARY_HASH_MISMATCH",
    "INSUFFICIENT_TIME_RESOLUTION",
    "MISSING_SOURCE_RESOLUTION",
    "LEGACY_UNVERIFIED",
];

pub fn is_valid_gap_code(code: &str) -> bool {
    VALID_GAP_CODES.contains(&code)
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CurvePoint {
    pub horizon_ms: u64,
    pub value: Option<f64>,
    pub profit_raw: Option<String>,
    pub status: String,
    pub reason: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gap_code: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_provenance: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub anchor_hash: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub state_time_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub actual_state_time_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub received_at_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub knowledge_ready_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reconstructed_at_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub timing_uncertainty_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_resolution: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub evidence_grade: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target_time_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub selected_anchor_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub boot_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub boundary_proof: Option<BoundaryProof>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub evidence_version: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct DualCurveReport {
    pub episode_id: String,
    pub r_curve: Vec<CurvePoint>,
    pub c_curve: Vec<CurvePoint>,
    pub pointwise_survival_ms: u64,
    pub continuous_survival_ms: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum SelectionStrategy {
    /// R: Retrospective Feed Aligned.
    /// Selects state proven at the target complete Feed/block boundary.
    /// Permits historical reconstruction after target (reconstructed_at > target).
    /// Requires verified complete boundary proof.
    RetrospectiveFeedAligned,
    /// C: Causal Available Information.
    /// Selects complete, non-stale knowledge whose derived knowledge_ready <= frozen c_target.
    /// ready > target produces UNKNOWN/FUTURE_KNOWLEDGE.
    CausalAvailableInformation,
}

/// Evidence-linked boundary proof data.
/// Proves that the feed/state boundary is complete, uncorrupted, and continuous
/// up to `covered_through_ms` at the specified feed block and hash.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct BoundaryProof {
    pub feed_block_number: u64,
    pub feed_block_hash: String,
    pub complete_prefix: bool,
    pub covered_through_ms: u64,
    pub source_agreement: String,
}

impl BoundaryProof {
    pub fn validate(
        &self,
        anchor: &Anchor,
        target_time_ms: u64,
        state_time_ms: u64,
    ) -> std::result::Result<(), &'static str> {
        if !self.complete_prefix {
            return Err("INCOMPLETE_PREFIX");
        }
        if self.feed_block_number != anchor.block_number {
            return Err("BOUNDARY_BLOCK_MISMATCH");
        }
        if !self
            .feed_block_hash
            .eq_ignore_ascii_case(&anchor.block_hash)
        {
            return Err("BOUNDARY_HASH_MISMATCH");
        }
        if self.covered_through_ms < target_time_ms || self.covered_through_ms < state_time_ms {
            return Err("BOUNDARY_COVERAGE_INSUFFICIENT");
        }
        if anchor.validate().is_err() {
            return Err("INVALID_ANCHOR");
        }
        if self.source_agreement.trim().is_empty() {
            return Err("MISSING_SOURCE_RESOLUTION");
        }
        Ok(())
    }

    pub fn validate_with_source(
        &self,
        anchor: &Anchor,
        target_time_ms: u64,
        state_time_ms: u64,
        source_provenance: Option<&str>,
    ) -> std::result::Result<(), &'static str> {
        self.validate(anchor, target_time_ms, state_time_ms)?;
        let Some(src) = source_provenance else {
            return Err("SOURCE_AGREEMENT_MISMATCH");
        };
        if src.trim().is_empty() || !self.source_agreement.eq_ignore_ascii_case(src.trim()) {
            return Err("SOURCE_AGREEMENT_MISMATCH");
        }
        Ok(())
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct HorizonStateObservation {
    pub anchor: Anchor,
    /// State mapping time (feed message / block timestamp).
    pub state_time_ms: u64,
    /// Source data arrival time (when message / block was received by local engine).
    pub received_at_ms: u64,
    /// Snapshot / log verification completion time.
    pub validated_at_ms: u64,
    /// Computation / quote execution completion time.
    pub computed_at_ms: u64,
    /// Historical reconstruction completion time (None if online; Some if retroactively reconstructed).
    pub reconstructed_at_ms: Option<u64>,
    pub boot_id: String,
    pub gap: bool,
    /// Evidence-linked boundary proof data.
    pub boundary_proof: Option<BoundaryProof>,
    /// Net profit in micro-units computed from actual pool quotes (never hardcoded constants).
    pub net_profit: Option<i128>,
    pub explicit_reason: Option<String>,
    pub source_provenance: Option<String>,
    pub source_resolution: Option<String>,
    pub timing_uncertainty_ms: Option<u64>,
}

impl HorizonStateObservation {
    /// Derived knowledge ready time = max(received, validated, computed).
    /// Must be derived, never caller-overridden earlier.
    pub fn derived_knowledge_ready_ms(&self) -> u64 {
        self.received_at_ms
            .max(self.validated_at_ms)
            .max(self.computed_at_ms)
    }

    /// Historical reconstruction completion time.
    pub fn reconstruction_complete_ms(&self) -> u64 {
        self.reconstructed_at_ms
            .unwrap_or_else(|| self.derived_knowledge_ready_ms())
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct SelectedHorizonPoint {
    pub horizon_ms: u64,
    pub target_time_ms: u64,
    pub status: String,
    pub reason: Option<String>,
    pub gap_code: Option<String>,
    pub source_provenance: Option<String>,
    pub profit: Option<i128>,
    pub profit_raw: Option<String>,
    pub value: Option<f64>,
    pub anchor: Option<Anchor>,
    pub actual_state_time_ms: Option<u64>,
    pub received_at_ms: Option<u64>,
    pub knowledge_ready_ms: Option<u64>,
    pub reconstructed_at_ms: Option<u64>,
    pub timing_uncertainty_ms: Option<u64>,
    pub source_resolution: Option<String>,
    pub boot_id: Option<String>,
    pub boundary_proof: Option<BoundaryProof>,
}

#[derive(Clone, Debug, Default)]
pub struct HorizonStateSelector {
    observations: Vec<HorizonStateObservation>,
}

impl HorizonStateSelector {
    pub fn new() -> Self {
        Self {
            observations: Vec::new(),
        }
    }

    pub fn with_observations(observations: Vec<HorizonStateObservation>) -> Self {
        let mut s = Self { observations };
        s.sort_timeline();
        s
    }

    /// Add an observation to the time-ordered selector timeline.
    pub fn add_observation(&mut self, obs: HorizonStateObservation) {
        self.observations.push(obs);
        self.sort_timeline();
    }

    fn sort_timeline(&mut self) {
        self.observations.sort_by(|a, b| {
            a.state_time_ms
                .cmp(&b.state_time_ms)
                .then_with(|| a.received_at_ms.cmp(&b.received_at_ms))
                .then_with(|| {
                    a.derived_knowledge_ready_ms()
                        .cmp(&b.derived_knowledge_ready_ms())
                })
        });
    }

    pub fn observations(&self) -> &[HorizonStateObservation] {
        &self.observations
    }

    /// Select state and quote evaluation for a specific horizon target.
    pub fn select_for_horizon(
        &self,
        strategy: SelectionStrategy,
        horizon_ms: u64,
        target_time_ms: u64,
        base_boot_id: &str,
    ) -> SelectedHorizonPoint {
        match strategy {
            SelectionStrategy::RetrospectiveFeedAligned => {
                self.select_retrospective(horizon_ms, target_time_ms, base_boot_id)
            }
            SelectionStrategy::CausalAvailableInformation => {
                self.select_causal(horizon_ms, target_time_ms, base_boot_id)
            }
        }
    }

    fn select_retrospective(
        &self,
        horizon_ms: u64,
        target_time_ms: u64,
        base_boot_id: &str,
    ) -> SelectedHorizonPoint {
        // Strict invariant: only observations with state_time_ms <= target_time_ms are considered
        let candidates: Vec<&HorizonStateObservation> = self
            .observations
            .iter()
            .filter(|obs| obs.state_time_ms <= target_time_ms)
            .collect();

        if candidates.is_empty() {
            return SelectedHorizonPoint {
                horizon_ms,
                target_time_ms,
                status: "UNKNOWN".into(),
                reason: Some("INSUFFICIENT_TIME_RESOLUTION".into()),
                gap_code: Some("INSUFFICIENT_TIME_RESOLUTION".into()),
                source_provenance: Some("SOURCE_UNAVAILABLE".into()),
                profit: None,
                profit_raw: None,
                value: None,
                anchor: None,
                actual_state_time_ms: None,
                received_at_ms: None,
                knowledge_ready_ms: None,
                reconstructed_at_ms: None,
                timing_uncertainty_ms: None,
                source_resolution: None,
                boot_id: None,
                boundary_proof: None,
            };
        }

        let max_state_time = candidates.iter().map(|o| o.state_time_ms).max().unwrap();
        let latest_state_obs: Vec<&HorizonStateObservation> = candidates
            .iter()
            .copied()
            .filter(|o| o.state_time_ms == max_state_time)
            .collect();

        // If any observation of this latest state marks a gap or explicit error, coverage is broken:
        if latest_state_obs
            .iter()
            .any(|o| o.gap || o.explicit_reason.is_some())
        {
            let latest = latest_state_obs.last().unwrap();
            let reason = latest
                .explicit_reason
                .clone()
                .unwrap_or_else(|| "STATE_GAP".into());
            return SelectedHorizonPoint {
                horizon_ms,
                target_time_ms,
                status: "UNKNOWN".into(),
                reason: Some(reason.clone()),
                gap_code: Some(reason),
                source_provenance: latest
                    .source_provenance
                    .clone()
                    .or_else(|| Some("SOURCE_UNAVAILABLE".into())),
                profit: None,
                profit_raw: None,
                value: None,
                anchor: Some(latest.anchor.clone()),
                actual_state_time_ms: Some(latest.state_time_ms),
                received_at_ms: Some(latest.received_at_ms),
                knowledge_ready_ms: Some(latest.derived_knowledge_ready_ms()),
                reconstructed_at_ms: latest.reconstructed_at_ms,
                timing_uncertainty_ms: latest.timing_uncertainty_ms,
                source_resolution: latest.source_resolution.clone(),
                boot_id: Some(latest.boot_id.clone()),
                boundary_proof: latest.boundary_proof.clone(),
            };
        }

        // Find if there is an observation of this latest state that meets retrospective criteria:
        let eligible = latest_state_obs.iter().rev().find(|obs| {
            let ready = obs.derived_knowledge_ready_ms();
            if let Some(recon) = obs.reconstructed_at_ms {
                if recon < ready {
                    return false;
                }
            }
            if obs.state_time_ms > obs.received_at_ms
                || obs.validated_at_ms < obs.received_at_ms
                || obs.computed_at_ms < obs.validated_at_ms
            {
                return false;
            }
            if obs.anchor.validate().is_err() {
                return false;
            }
            if obs.boot_id.is_empty() || obs.boot_id != base_boot_id {
                return false;
            }
            let Some(ref proof) = obs.boundary_proof else {
                return false;
            };
            if proof
                .validate_with_source(
                    &obs.anchor,
                    target_time_ms,
                    obs.state_time_ms,
                    obs.source_provenance.as_deref(),
                )
                .is_err()
            {
                return false;
            }
            if obs
                .source_resolution
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                return false;
            }
            if obs
                .source_provenance
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                return false;
            }
            obs.net_profit.is_some()
        });

        if let Some(obs) = eligible {
            let ready = obs.derived_knowledge_ready_ms();
            let p = obs.net_profit.unwrap();
            let val = p as f64 / 1_000_000.0;
            return SelectedHorizonPoint {
                horizon_ms,
                target_time_ms,
                status: "OK".into(),
                reason: None,
                gap_code: None,
                source_provenance: obs.source_provenance.clone(),
                profit: Some(p),
                profit_raw: Some(p.to_string()),
                value: Some(val),
                anchor: Some(obs.anchor.clone()),
                actual_state_time_ms: Some(obs.state_time_ms),
                received_at_ms: Some(obs.received_at_ms),
                knowledge_ready_ms: Some(ready),
                reconstructed_at_ms: obs.reconstructed_at_ms,
                timing_uncertainty_ms: obs.timing_uncertainty_ms,
                source_resolution: obs.source_resolution.clone(),
                boot_id: Some(obs.boot_id.clone()),
                boundary_proof: obs.boundary_proof.clone(),
            };
        }

        // No eligible observation for this latest state: return UNKNOWN with honest failure reason from latest observation
        // (DO NOT fall back to older states with state_time_ms < max_state_time)
        let latest = latest_state_obs.last().unwrap();
        let ready = latest.derived_knowledge_ready_ms();

        // Evaluate latest against Retrospective criteria:
        let reason = if latest.anchor.validate().is_err() {
            Some("INVALID_ANCHOR")
        } else if latest.boot_id.is_empty() {
            Some("EMPTY_BOOT_ID")
        } else if latest.boot_id != base_boot_id {
            Some("BOOT_COHERENCE_MISMATCH")
        } else if latest.state_time_ms > latest.received_at_ms
            || latest.validated_at_ms < latest.received_at_ms
            || latest.computed_at_ms < latest.validated_at_ms
            || latest.reconstructed_at_ms.is_some_and(|r| r < ready)
        {
            Some("CLOCK_COHERENCE_MISMATCH")
        } else if let Some(ref proof) = latest.boundary_proof {
            if let Err(e) = proof.validate_with_source(
                &latest.anchor,
                target_time_ms,
                latest.state_time_ms,
                latest.source_provenance.as_deref(),
            ) {
                Some(e)
            } else if latest
                .source_resolution
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                Some("MISSING_SOURCE_RESOLUTION")
            } else if latest
                .source_provenance
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                Some("SOURCE_AGREEMENT_MISMATCH")
            } else if latest.net_profit.is_none() {
                Some("INSUFFICIENT_TIME_RESOLUTION")
            } else {
                None
            }
        } else {
            Some("BOUNDARY_UNPROVEN")
        };

        let err_code = reason.unwrap_or("STATE_NOT_READY");
        SelectedHorizonPoint {
            horizon_ms,
            target_time_ms,
            status: "UNKNOWN".into(),
            reason: Some(err_code.into()),
            gap_code: Some(err_code.into()),
            source_provenance: latest
                .source_provenance
                .clone()
                .or_else(|| Some("SOURCE_UNAVAILABLE".into())),
            profit: None,
            profit_raw: None,
            value: None,
            anchor: Some(latest.anchor.clone()),
            actual_state_time_ms: Some(latest.state_time_ms),
            received_at_ms: Some(latest.received_at_ms),
            knowledge_ready_ms: Some(ready),
            reconstructed_at_ms: latest.reconstructed_at_ms,
            timing_uncertainty_ms: latest.timing_uncertainty_ms,
            source_resolution: latest.source_resolution.clone(),
            boot_id: Some(latest.boot_id.clone()),
            boundary_proof: latest.boundary_proof.clone(),
        }
    }

    fn select_causal(
        &self,
        horizon_ms: u64,
        target_time_ms: u64,
        base_boot_id: &str,
    ) -> SelectedHorizonPoint {
        // Strict invariant: only observations with state_time_ms <= target_time_ms are considered
        let candidates: Vec<&HorizonStateObservation> = self
            .observations
            .iter()
            .filter(|obs| obs.state_time_ms <= target_time_ms)
            .collect();

        if candidates.is_empty() {
            return SelectedHorizonPoint {
                horizon_ms,
                target_time_ms,
                status: "UNKNOWN".into(),
                reason: Some("INSUFFICIENT_TIME_RESOLUTION".into()),
                gap_code: Some("INSUFFICIENT_TIME_RESOLUTION".into()),
                source_provenance: Some("SOURCE_UNAVAILABLE".into()),
                profit: None,
                profit_raw: None,
                value: None,
                anchor: None,
                actual_state_time_ms: None,
                received_at_ms: None,
                knowledge_ready_ms: None,
                reconstructed_at_ms: None,
                timing_uncertainty_ms: None,
                source_resolution: None,
                boot_id: None,
                boundary_proof: None,
            };
        }

        let max_state_time = candidates.iter().map(|o| o.state_time_ms).max().unwrap();
        let latest_state_obs: Vec<&HorizonStateObservation> = candidates
            .iter()
            .copied()
            .filter(|o| o.state_time_ms == max_state_time)
            .collect();

        // If any observation of this latest state marks a gap or explicit error, coverage is broken:
        if latest_state_obs
            .iter()
            .any(|o| o.gap || o.explicit_reason.is_some())
        {
            let latest = latest_state_obs.last().unwrap();
            let reason = latest
                .explicit_reason
                .clone()
                .unwrap_or_else(|| "STATE_GAP".into());
            return SelectedHorizonPoint {
                horizon_ms,
                target_time_ms,
                status: "UNKNOWN".into(),
                reason: Some(reason.clone()),
                gap_code: Some(reason),
                source_provenance: latest
                    .source_provenance
                    .clone()
                    .or_else(|| Some("SOURCE_UNAVAILABLE".into())),
                profit: None,
                profit_raw: None,
                value: None,
                anchor: Some(latest.anchor.clone()),
                actual_state_time_ms: Some(latest.state_time_ms),
                received_at_ms: Some(latest.received_at_ms),
                knowledge_ready_ms: Some(latest.derived_knowledge_ready_ms()),
                reconstructed_at_ms: latest.reconstructed_at_ms,
                timing_uncertainty_ms: latest.timing_uncertainty_ms,
                source_resolution: latest.source_resolution.clone(),
                boot_id: Some(latest.boot_id.clone()),
                boundary_proof: latest.boundary_proof.clone(),
            };
        }

        // Find if there is an observation of this latest state that was already causal-available at target_time_ms:
        let eligible = latest_state_obs.iter().rev().find(|obs| {
            let ready = obs.derived_knowledge_ready_ms();
            if ready > target_time_ms {
                return false;
            }
            if let Some(recon) = obs.reconstructed_at_ms {
                if recon > target_time_ms || recon < ready {
                    return false;
                }
            }
            if obs.state_time_ms > obs.received_at_ms
                || obs.validated_at_ms < obs.received_at_ms
                || obs.computed_at_ms < obs.validated_at_ms
            {
                return false;
            }
            if obs.anchor.validate().is_err() {
                return false;
            }
            if obs.boot_id.is_empty() || obs.boot_id != base_boot_id {
                return false;
            }
            let Some(ref proof) = obs.boundary_proof else {
                return false;
            };
            if proof
                .validate_with_source(
                    &obs.anchor,
                    target_time_ms,
                    obs.state_time_ms,
                    obs.source_provenance.as_deref(),
                )
                .is_err()
            {
                return false;
            }
            if obs
                .source_resolution
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                return false;
            }
            if obs
                .source_provenance
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                return false;
            }
            obs.net_profit.is_some()
        });

        if let Some(obs) = eligible {
            let ready = obs.derived_knowledge_ready_ms();
            let p = obs.net_profit.unwrap();
            let val = p as f64 / 1_000_000.0;
            return SelectedHorizonPoint {
                horizon_ms,
                target_time_ms,
                status: "OK".into(),
                reason: None,
                gap_code: None,
                source_provenance: obs.source_provenance.clone(),
                profit: Some(p),
                profit_raw: Some(p.to_string()),
                value: Some(val),
                anchor: Some(obs.anchor.clone()),
                actual_state_time_ms: Some(obs.state_time_ms),
                received_at_ms: Some(obs.received_at_ms),
                knowledge_ready_ms: Some(ready),
                reconstructed_at_ms: obs.reconstructed_at_ms,
                timing_uncertainty_ms: obs.timing_uncertainty_ms,
                source_resolution: obs.source_resolution.clone(),
                boot_id: Some(obs.boot_id.clone()),
                boundary_proof: obs.boundary_proof.clone(),
            };
        }

        // No eligible observation for this latest state: return UNKNOWN with honest failure reason from latest observation
        // (DO NOT fall back to older states with state_time_ms < max_state_time)
        let latest = latest_state_obs.last().unwrap();
        let ready = latest.derived_knowledge_ready_ms();

        // Evaluate latest against Causal criteria:
        let reason = if ready > target_time_ms
            || latest
                .reconstructed_at_ms
                .is_some_and(|r| r > target_time_ms)
        {
            Some("FUTURE_KNOWLEDGE")
        } else if latest.state_time_ms > latest.received_at_ms
            || latest.validated_at_ms < latest.received_at_ms
            || latest.computed_at_ms < latest.validated_at_ms
            || latest.reconstructed_at_ms.is_some_and(|r| r < ready)
        {
            Some("CLOCK_COHERENCE_MISMATCH")
        } else if latest.anchor.validate().is_err() {
            Some("INVALID_ANCHOR")
        } else if latest.boot_id.is_empty() {
            Some("EMPTY_BOOT_ID")
        } else if latest.boot_id != base_boot_id {
            Some("BOOT_COHERENCE_MISMATCH")
        } else if let Some(ref proof) = latest.boundary_proof {
            if let Err(e) = proof.validate_with_source(
                &latest.anchor,
                target_time_ms,
                latest.state_time_ms,
                latest.source_provenance.as_deref(),
            ) {
                Some(e)
            } else if latest
                .source_resolution
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                Some("MISSING_SOURCE_RESOLUTION")
            } else if latest
                .source_provenance
                .as_ref()
                .is_none_or(|s| s.trim().is_empty())
            {
                Some("SOURCE_AGREEMENT_MISMATCH")
            } else if latest.net_profit.is_none() {
                Some("INSUFFICIENT_TIME_RESOLUTION")
            } else {
                None
            }
        } else {
            Some("BOUNDARY_UNPROVEN")
        };

        let err_code = reason.unwrap_or("FUTURE_KNOWLEDGE");
        SelectedHorizonPoint {
            horizon_ms,
            target_time_ms,
            status: "UNKNOWN".into(),
            reason: Some(err_code.into()),
            gap_code: Some(err_code.into()),
            source_provenance: latest
                .source_provenance
                .clone()
                .or_else(|| Some("SOURCE_UNAVAILABLE".into())),
            profit: None,
            profit_raw: None,
            value: None,
            anchor: Some(latest.anchor.clone()),
            actual_state_time_ms: Some(latest.state_time_ms),
            received_at_ms: Some(latest.received_at_ms),
            knowledge_ready_ms: Some(ready),
            reconstructed_at_ms: latest.reconstructed_at_ms,
            timing_uncertainty_ms: latest.timing_uncertainty_ms,
            source_resolution: latest.source_resolution.clone(),
            boot_id: Some(latest.boot_id.clone()),
            boundary_proof: latest.boundary_proof.clone(),
        }
    }
}

/// Consumes selector results and real quote computations to produce dual curve report.
pub fn build_dual_curves(
    episode_id: &str,
    base_knowledge: &Knowledge,
    feed_received_ms: u64,
    selector: &HorizonStateSelector,
) -> DualCurveReport {
    let mut r_points = Vec::new();
    let mut c_points = Vec::new();

    let mut r_survives_pointwise = 0;
    let mut r_continuous_alive = true;
    let mut r_continuous_max = 0;

    // Freeze R/C episode origins once per episode
    let r_t0 = feed_received_ms;
    let c_t0 = base_knowledge.causal_ready_ms();

    let base_reason: Option<String> = if base_knowledge.anchor.validate().is_err() {
        Some("INVALID_ANCHOR".to_string())
    } else if base_knowledge.boot_id.is_empty() {
        Some("EMPTY_BOOT_ID".to_string())
    } else if base_knowledge.gap {
        Some("STATE_GAP".to_string())
    } else if base_knowledge.validated_at_ms < base_knowledge.received_at_ms
        || base_knowledge.computed_at_ms < base_knowledge.validated_at_ms
    {
        Some("CLOCK_COHERENCE_MISMATCH".to_string())
    } else {
        None
    };

    if let Some(reason_str) = base_reason {
        for &h in &HORIZONS_MS {
            let r_target = r_t0.saturating_add(h);
            let c_target = c_t0.saturating_add(h);
            r_points.push(CurvePoint {
                horizon_ms: h,
                value: None,
                profit_raw: None,
                status: "UNKNOWN".into(),
                reason: Some(reason_str.clone()),
                gap_code: Some(reason_str.clone()),
                source_provenance: Some("SOURCE_UNAVAILABLE".into()),
                anchor_hash: None,
                state_time_ms: None,
                actual_state_time_ms: None,
                received_at_ms: None,
                knowledge_ready_ms: None,
                reconstructed_at_ms: None,
                timing_uncertainty_ms: None,
                source_resolution: None,
                evidence_grade: Some("UNSUPPORTED".into()),
                target_time_ms: Some(r_target),
                selected_anchor_id: None,
                boot_id: None,
                boundary_proof: None,
                evidence_version: Some("v6".into()),
            });
            c_points.push(CurvePoint {
                horizon_ms: h,
                value: None,
                profit_raw: None,
                status: "UNKNOWN".into(),
                reason: Some(reason_str.clone()),
                gap_code: Some(reason_str.clone()),
                source_provenance: Some("SOURCE_UNAVAILABLE".into()),
                anchor_hash: None,
                state_time_ms: None,
                actual_state_time_ms: None,
                received_at_ms: None,
                knowledge_ready_ms: None,
                reconstructed_at_ms: None,
                timing_uncertainty_ms: None,
                source_resolution: None,
                evidence_grade: Some("UNSUPPORTED".into()),
                target_time_ms: Some(c_target),
                selected_anchor_id: None,
                boot_id: None,
                boundary_proof: None,
                evidence_version: Some("v6".into()),
            });
        }
        return DualCurveReport {
            episode_id: episode_id.into(),
            r_curve: r_points,
            c_curve: c_points,
            pointwise_survival_ms: 0,
            continuous_survival_ms: 0,
        };
    }

    for &h in &HORIZONS_MS {
        // --- 1. Retrospective (R) curve evaluation ---
        // Checked target arithmetic: frozen origin cannot move with candidate time
        let r_target_opt = r_t0.checked_add(h);
        if let Some(r_target) = r_target_opt {
            let r_sel = selector.select_for_horizon(
                SelectionStrategy::RetrospectiveFeedAligned,
                h,
                r_target,
                &base_knowledge.boot_id,
            );

            if r_sel.status == "OK" {
                if let Some(p_num) = r_sel.profit {
                    if p_num > 0 {
                        r_survives_pointwise = h;
                        if r_continuous_alive {
                            r_continuous_max = h;
                        }
                    } else {
                        r_continuous_alive = false;
                    }
                }
            } else {
                r_continuous_alive = false;
            }

            r_points.push(CurvePoint {
                horizon_ms: h,
                value: r_sel.value,
                profit_raw: r_sel.profit_raw,
                status: r_sel.status,
                reason: r_sel.reason,
                gap_code: r_sel.gap_code,
                source_provenance: r_sel.source_provenance,
                anchor_hash: r_sel.anchor.as_ref().map(|a| a.block_hash.clone()),
                state_time_ms: r_sel.actual_state_time_ms,
                actual_state_time_ms: r_sel.actual_state_time_ms,
                received_at_ms: r_sel.received_at_ms,
                knowledge_ready_ms: r_sel.knowledge_ready_ms,
                reconstructed_at_ms: r_sel.reconstructed_at_ms,
                timing_uncertainty_ms: r_sel.timing_uncertainty_ms,
                source_resolution: r_sel.source_resolution,
                evidence_grade: Some("UNSUPPORTED".into()),
                target_time_ms: Some(r_target),
                selected_anchor_id: r_sel.anchor.as_ref().map(|a| a.anchor_id()),
                boot_id: r_sel.boot_id,
                boundary_proof: r_sel.boundary_proof,
                evidence_version: Some("v6".into()),
            });
        } else {
            r_continuous_alive = false;
            r_points.push(CurvePoint {
                horizon_ms: h,
                value: None,
                profit_raw: None,
                status: "UNKNOWN".into(),
                reason: Some("HORIZON_OVERFLOW".into()),
                gap_code: Some("HORIZON_OVERFLOW".into()),
                source_provenance: Some("SOURCE_UNAVAILABLE".into()),
                anchor_hash: None,
                state_time_ms: None,
                actual_state_time_ms: None,
                received_at_ms: None,
                knowledge_ready_ms: None,
                reconstructed_at_ms: None,
                timing_uncertainty_ms: None,
                source_resolution: None,
                evidence_grade: Some("UNSUPPORTED".into()),
                target_time_ms: Some(u64::MAX),
                selected_anchor_id: None,
                boot_id: None,
                boundary_proof: None,
                evidence_version: Some("v6".into()),
            });
        }

        // --- 2. Causal (C) curve evaluation ---
        // Checked target arithmetic: frozen origin cannot move with candidate time
        let c_target_opt = c_t0.checked_add(h);
        if let Some(c_target) = c_target_opt {
            let c_sel = selector.select_for_horizon(
                SelectionStrategy::CausalAvailableInformation,
                h,
                c_target,
                &base_knowledge.boot_id,
            );

            c_points.push(CurvePoint {
                horizon_ms: h,
                value: c_sel.value,
                profit_raw: c_sel.profit_raw,
                status: c_sel.status,
                reason: c_sel.reason,
                gap_code: c_sel.gap_code,
                source_provenance: c_sel.source_provenance,
                anchor_hash: c_sel.anchor.as_ref().map(|a| a.block_hash.clone()),
                state_time_ms: c_sel.actual_state_time_ms,
                actual_state_time_ms: c_sel.actual_state_time_ms,
                received_at_ms: c_sel.received_at_ms,
                knowledge_ready_ms: c_sel.knowledge_ready_ms,
                reconstructed_at_ms: c_sel.reconstructed_at_ms,
                timing_uncertainty_ms: c_sel.timing_uncertainty_ms,
                source_resolution: c_sel.source_resolution,
                evidence_grade: Some("UNSUPPORTED".into()),
                target_time_ms: Some(c_target),
                selected_anchor_id: c_sel.anchor.as_ref().map(|a| a.anchor_id()),
                boot_id: c_sel.boot_id,
                boundary_proof: c_sel.boundary_proof,
                evidence_version: Some("v6".into()),
            });
        } else {
            c_points.push(CurvePoint {
                horizon_ms: h,
                value: None,
                profit_raw: None,
                status: "UNKNOWN".into(),
                reason: Some("HORIZON_OVERFLOW".into()),
                gap_code: Some("HORIZON_OVERFLOW".into()),
                source_provenance: Some("SOURCE_UNAVAILABLE".into()),
                anchor_hash: None,
                state_time_ms: None,
                actual_state_time_ms: None,
                received_at_ms: None,
                knowledge_ready_ms: None,
                reconstructed_at_ms: None,
                timing_uncertainty_ms: None,
                source_resolution: None,
                evidence_grade: Some("UNSUPPORTED".into()),
                target_time_ms: Some(u64::MAX),
                selected_anchor_id: None,
                boot_id: None,
                boundary_proof: None,
                evidence_version: Some("v6".into()),
            });
        }
    }

    DualCurveReport {
        episode_id: episode_id.into(),
        r_curve: r_points,
        c_curve: c_points,
        pointwise_survival_ms: r_survives_pointwise,
        continuous_survival_ms: r_continuous_max,
    }
}
