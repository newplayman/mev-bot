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

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CurvePoint {
    pub horizon_ms: u64,
    pub value: Option<f64>,
    pub profit_raw: Option<String>,
    pub status: String,
    pub reason: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub anchor_hash: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub state_time_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub actual_state_time_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub knowledge_ready_ms: Option<u64>,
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
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct DualCurveReport {
    pub episode_id: String,
    pub r_curve: Vec<CurvePoint>,
    pub c_curve: Vec<CurvePoint>,
    pub pointwise_survival_ms: u64,
    pub continuous_survival_ms: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PointEvaluation {
    pub horizon_ms: u64,
    pub profit: Option<i128>,
    pub reason: Option<String>,
    pub knowledge: Option<Knowledge>,
}

impl From<(u64, Option<i128>, Option<&str>)> for PointEvaluation {
    fn from(t: (u64, Option<i128>, Option<&str>)) -> Self {
        Self {
            horizon_ms: t.0,
            profit: t.1,
            reason: t.2.map(|s| s.to_string()),
            knowledge: None,
        }
    }
}

impl From<(u64, Option<i128>, Option<&str>, Option<Knowledge>)> for PointEvaluation {
    fn from(t: (u64, Option<i128>, Option<&str>, Option<Knowledge>)) -> Self {
        Self {
            horizon_ms: t.0,
            profit: t.1,
            reason: t.2.map(|s| s.to_string()),
            knowledge: t.3,
        }
    }
}

pub fn build_dual_curves(
    episode_id: &str,
    base_knowledge: &Knowledge,
    feed_received_ms: u64,
    canonical_profits_at_horizons: &[PointEvaluation],
    causal_profits_at_horizons: &[PointEvaluation],
) -> DualCurveReport {
    let mut r_points = Vec::new();
    let mut c_points = Vec::new();

    let mut r_survives_pointwise = 0;
    let mut r_continuous_alive = true;
    let mut r_continuous_max = 0;

    // Freeze R/C episode origins once per episode
    let r_t0 = feed_received_ms;
    let c_t0 = base_knowledge.causal_ready_ms();

    for &h in &HORIZONS_MS {
        // --- 1. Retrospective (R) curve evaluation ---
        let r_target = r_t0.saturating_add(h);
        let r_match = canonical_profits_at_horizons
            .iter()
            .find(|p| p.horizon_ms == h);
        let r_point_k = r_match.and_then(|p| p.knowledge.as_ref());
        let r_k = r_point_k.unwrap_or(base_knowledge);
        let r_actual_state_time = r_k.received_at_ms;
        let r_ready = r_k.causal_ready_ms();

        let (r_status, r_reason, r_val, r_raw) = if r_k.anchor.validate().is_err() {
            (
                "UNKNOWN".to_string(),
                Some("INVALID_ANCHOR".to_string()),
                None,
                None,
            )
        } else if r_k.boot_id.is_empty() {
            (
                "UNKNOWN".to_string(),
                Some("EMPTY_BOOT_ID".to_string()),
                None,
                None,
            )
        } else if r_k.gap {
            (
                "UNKNOWN".to_string(),
                Some("STATE_GAP".to_string()),
                None,
                None,
            )
        } else if r_k.boot_id != base_knowledge.boot_id {
            (
                "UNKNOWN".to_string(),
                Some("BOOT_COHERENCE_MISMATCH".to_string()),
                None,
                None,
            )
        } else if r_k.received_at_ms < feed_received_ms
            || r_k.validated_at_ms < r_k.received_at_ms
            || r_k.computed_at_ms < r_k.validated_at_ms
        {
            (
                "UNKNOWN".to_string(),
                Some("CLOCK_COHERENCE_MISMATCH".to_string()),
                None,
                None,
            )
        } else if r_ready > r_target {
            (
                "UNKNOWN".to_string(),
                Some("FUTURE_KNOWLEDGE".to_string()),
                None,
                None,
            )
        } else if let Some(p) = r_match {
            if let Some(reason) = &p.reason {
                ("UNKNOWN".to_string(), Some(reason.clone()), None, None)
            } else if let Some(profit) = p.profit {
                let val = profit as f64 / 1_000_000.0;
                ("OK".to_string(), None, Some(val), Some(profit.to_string()))
            } else {
                (
                    "UNKNOWN".to_string(),
                    Some("INSUFFICIENT_TIME_RESOLUTION".to_string()),
                    None,
                    None,
                )
            }
        } else {
            (
                "UNKNOWN".to_string(),
                Some("INSUFFICIENT_TIME_RESOLUTION".to_string()),
                None,
                None,
            )
        };

        if r_status == "OK" {
            if let Some(raw) = &r_raw {
                let p_num: i128 = raw.parse().unwrap_or(0);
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
            value: r_val,
            profit_raw: r_raw,
            status: r_status,
            reason: r_reason,
            anchor_hash: Some(r_k.anchor.block_hash.clone()),
            state_time_ms: Some(r_actual_state_time),
            actual_state_time_ms: Some(r_actual_state_time),
            knowledge_ready_ms: Some(r_ready),
            timing_uncertainty_ms: Some(r_ready.saturating_sub(r_actual_state_time)),
            source_resolution: Some("INDEPENDENT_OBSERVATION_RPC".into()),
            evidence_grade: Some("UNSUPPORTED".into()),
            target_time_ms: Some(r_target),
            selected_anchor_id: Some(r_k.anchor.anchor_id()),
            boot_id: Some(r_k.boot_id.clone()),
        });

        // --- 2. Causal (C) curve evaluation ---
        let c_target = c_t0.saturating_add(h);
        let c_match = causal_profits_at_horizons
            .iter()
            .find(|p| p.horizon_ms == h);
        let c_point_k = c_match.and_then(|p| p.knowledge.as_ref());
        let c_k = c_point_k.unwrap_or(base_knowledge);
        let c_actual_state_time = c_k.received_at_ms;
        let c_ready = c_k.causal_ready_ms();

        let (c_status, c_reason, c_val, c_raw) = if c_k.anchor.validate().is_err() {
            (
                "UNKNOWN".to_string(),
                Some("INVALID_ANCHOR".to_string()),
                None,
                None,
            )
        } else if c_k.boot_id.is_empty() {
            (
                "UNKNOWN".to_string(),
                Some("EMPTY_BOOT_ID".to_string()),
                None,
                None,
            )
        } else if c_k.gap {
            (
                "UNKNOWN".to_string(),
                Some("STATE_GAP".to_string()),
                None,
                None,
            )
        } else if c_k.boot_id != base_knowledge.boot_id {
            (
                "UNKNOWN".to_string(),
                Some("BOOT_COHERENCE_MISMATCH".to_string()),
                None,
                None,
            )
        } else if c_k.received_at_ms < feed_received_ms
            || c_k.validated_at_ms < c_k.received_at_ms
            || c_k.computed_at_ms < c_k.validated_at_ms
        {
            (
                "UNKNOWN".to_string(),
                Some("CLOCK_COHERENCE_MISMATCH".to_string()),
                None,
                None,
            )
        } else if c_ready > c_target {
            (
                "UNKNOWN".to_string(),
                Some("FUTURE_KNOWLEDGE".to_string()),
                None,
                None,
            )
        } else if let Some(p) = c_match {
            if let Some(reason) = &p.reason {
                ("UNKNOWN".to_string(), Some(reason.clone()), None, None)
            } else if let Some(profit) = p.profit {
                let val = profit as f64 / 1_000_000.0;
                ("OK".to_string(), None, Some(val), Some(profit.to_string()))
            } else {
                (
                    "UNKNOWN".to_string(),
                    Some("INSUFFICIENT_TIME_RESOLUTION".to_string()),
                    None,
                    None,
                )
            }
        } else {
            (
                "UNKNOWN".to_string(),
                Some("INSUFFICIENT_TIME_RESOLUTION".to_string()),
                None,
                None,
            )
        };

        c_points.push(CurvePoint {
            horizon_ms: h,
            value: c_val,
            profit_raw: c_raw,
            status: c_status,
            reason: c_reason,
            anchor_hash: Some(c_k.anchor.block_hash.clone()),
            state_time_ms: Some(c_actual_state_time),
            actual_state_time_ms: Some(c_actual_state_time),
            knowledge_ready_ms: Some(c_ready),
            timing_uncertainty_ms: Some(c_ready.saturating_sub(feed_received_ms)),
            source_resolution: Some("INDEPENDENT_OBSERVATION_RPC".into()),
            evidence_grade: Some("UNSUPPORTED".into()),
            target_time_ms: Some(c_target),
            selected_anchor_id: Some(c_k.anchor.anchor_id()),
            boot_id: Some(c_k.boot_id.clone()),
        });
    }

    DualCurveReport {
        episode_id: episode_id.into(),
        r_curve: r_points,
        c_curve: c_points,
        pointwise_survival_ms: r_survives_pointwise,
        continuous_survival_ms: r_continuous_max,
    }
}
