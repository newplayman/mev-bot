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
        if self.gap || self.boot_id.is_empty() || self.causal_ready_ms() > t {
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
    pub knowledge_ready_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub timing_uncertainty_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_resolution: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub evidence_grade: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct DualCurveReport {
    pub episode_id: String,
    pub r_curve: Vec<CurvePoint>,
    pub c_curve: Vec<CurvePoint>,
    pub pointwise_survival_ms: u64,
    pub continuous_survival_ms: u64,
}

pub fn build_dual_curves(
    episode_id: &str,
    knowledge: &Knowledge,
    feed_received_ms: u64,
    canonical_profits_at_horizons: &[(u64, Option<i128>, Option<&str>)], // (horizon_ms, profit, error_reason)
    causal_profits_at_horizons: &[(u64, Option<i128>, Option<&str>)],
) -> DualCurveReport {
    let mut r_points = Vec::new();
    let mut c_points = Vec::new();

    let causal_t0 = knowledge.causal_ready_ms();

    let mut r_survives_pointwise = 0;
    let mut r_continuous_alive = true;
    let mut r_continuous_max = 0;

    let make_pt = |h: u64,
                   val: Option<f64>,
                   raw: Option<String>,
                   st: &str,
                   re: Option<String>|
     -> CurvePoint {
        CurvePoint {
            horizon_ms: h,
            value: val,
            profit_raw: raw,
            status: st.into(),
            reason: re,
            anchor_hash: Some(knowledge.anchor.block_hash.clone()),
            state_time_ms: Some(feed_received_ms),
            knowledge_ready_ms: Some(causal_t0),
            timing_uncertainty_ms: Some(causal_t0.saturating_sub(feed_received_ms)),
            source_resolution: Some("INDEPENDENT_OBSERVATION_RPC".into()),
            evidence_grade: Some("UNSUPPORTED".into()),
        }
    };

    for &h in &HORIZONS_MS {
        // Find retrospective point
        let r_match = canonical_profits_at_horizons
            .iter()
            .find(|(hz, _, _)| *hz == h);
        if let Some((_, profit_opt, reason_opt)) = r_match {
            if let Some(profit) = profit_opt {
                if knowledge.gap {
                    r_points.push(make_pt(h, None, None, "UNKNOWN", Some("STATE_GAP".into())));
                    r_continuous_alive = false;
                } else {
                    let val = *profit as f64 / 1_000_000.0;
                    r_points.push(make_pt(h, Some(val), Some(profit.to_string()), "OK", None));
                    if *profit > 0 {
                        r_survives_pointwise = h;
                        if r_continuous_alive {
                            r_continuous_max = h;
                        }
                    } else {
                        r_continuous_alive = false;
                    }
                }
            } else {
                r_points.push(make_pt(
                    h,
                    None,
                    None,
                    "UNKNOWN",
                    Some((*reason_opt).unwrap_or("STATE_GAP").to_string()),
                ));
                r_continuous_alive = false;
            }
        } else {
            r_points.push(make_pt(
                h,
                None,
                None,
                "UNKNOWN",
                Some("INSUFFICIENT_TIME_RESOLUTION".into()),
            ));
            r_continuous_alive = false;
        }

        // Find causal point
        let target_causal_time = feed_received_ms.saturating_add(h);
        if causal_t0 > target_causal_time {
            // Knowledge was not available until after this horizon
            c_points.push(make_pt(
                h,
                None,
                None,
                "UNKNOWN",
                Some("STATE_NOT_READY".into()),
            ));
        } else if knowledge.gap {
            c_points.push(make_pt(h, None, None, "UNKNOWN", Some("STATE_GAP".into())));
        } else {
            let c_match = causal_profits_at_horizons
                .iter()
                .find(|(hz, _, _)| *hz == h);
            if let Some((_, profit_opt, reason_opt)) = c_match {
                if let Some(profit) = profit_opt {
                    let val = *profit as f64 / 1_000_000.0;
                    c_points.push(make_pt(h, Some(val), Some(profit.to_string()), "OK", None));
                } else {
                    c_points.push(make_pt(
                        h,
                        None,
                        None,
                        "UNKNOWN",
                        Some(
                            (*reason_opt)
                                .unwrap_or("INSUFFICIENT_TIME_RESOLUTION")
                                .to_string(),
                        ),
                    ));
                }
            } else {
                c_points.push(make_pt(
                    h,
                    None,
                    None,
                    "UNKNOWN",
                    Some("INSUFFICIENT_TIME_RESOLUTION".into()),
                ));
            }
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
