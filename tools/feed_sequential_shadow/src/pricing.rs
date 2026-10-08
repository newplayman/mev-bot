//! Source-bounded pure submodels for Nitro v3.12.1 / ArbOS 61 L2 pricing.
//!
//! This module computes only when the branch and every required value are
//! supplied. It does not mutate ArbOS state or affect qualification.

use crate::arbos::{
    arbos_storage_slot, ARBOS_STATE_ACCOUNT, NITRO_V3_12_1_ARBOSSTATE_SHA256,
    NITRO_V3_12_1_L2PRICING_SHA256, NITRO_V3_12_1_STORAGE_SHA256,
};
use alloy_primitives::{B256, U256, U512};
use serde::{Deserialize, Serialize};

pub const ARBOS_VERSION_PROFILE: u64 = 61;
pub const ARBOS_SINGLE_GAS_CONSTRAINTS_VERSION: u64 = 50;
pub const ARBOS_MULTI_GAS_CONSTRAINTS_VERSION: u64 = 60;
pub const ARBOS_MULTIGAS_REFUND_FIX_VERSION: u64 = 61;
pub const MODEL_SOURCE_SHA256: &str =
    "6d8959dd7f2ec8f532293ab8c4cdc8bf363234b6eb853a4c8d912eae239419af";
pub const ARBMATH_BIPS_SOURCE_SHA256: &str =
    "47106ad3c4cf26fdcc3a60e6c419cc1e8e47a627d025313636dd172dfad6430a";
pub const ARBMATH_MATH_SOURCE_SHA256: &str =
    "7b56cbdcda8acf3b3ab3bb718aa48213a430b0d96990ee20e4b5ba16f17c95a5";
pub const ARBOS_PARAMS_CONFIG_SHA256: &str =
    "229c8897ce78450384d53ad21e091d4876fc35be70103656372a382fbf7714ac";

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PricingInput {
    pub schema: String,
    /// Must be parent-state sourced; absence does not mean version zero.
    pub arbos_version: Option<u64>,
    pub parent_state_anchor_hash: Option<B256>,
    /// Effective value used by startBlock after its version-specific rules.
    pub time_passed: Option<u64>,
    pub minimum_base_fee_wei: Option<U256>,
    /// Length is a dynamic vector read; None means unknown, not empty.
    pub multi_constraints_len: Option<u64>,
    pub single_constraints_len: Option<u64>,
    /// Required only when single_constraints_len > 0.
    pub single_constraints: Option<Vec<SingleGasConstraint>>,
    /// Required only when the selected model is legacy.
    pub legacy_state: Option<LegacyPricingState>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LegacyPricingState {
    pub speed_limit_per_second: u64,
    pub gas_backlog: u64,
    pub pricing_inertia: u64,
    pub backlog_tolerance: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SingleGasConstraint {
    pub target: u64,
    pub backlog: u64,
    pub adjustment_window: u64,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PricingReadRequest {
    pub domain: String,
    pub path: String,
    pub anchor: String,
    pub physical_owner: Option<String>,
    pub physical_slot: Option<B256>,
    pub source_refs: Vec<String>,
    pub completeness: String,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PricingOutput {
    pub model: Option<String>,
    pub status: String,
    pub input_anchor_hash: Option<B256>,
    pub time_passed: Option<u64>,
    pub updated_base_fee_wei: Option<U256>,
    pub updated_legacy_backlog: Option<u64>,
    pub updated_single_constraint_backlogs: Option<Vec<u64>>,
    pub exponent_bips: Option<i64>,
    pub read_set: Vec<PricingReadRequest>,
    pub write_targets: Vec<PricingReadRequest>,
    pub source_bindings: Vec<String>,
    pub blockers: Vec<String>,
    pub applied: bool,
    pub qualified: bool,
}

/// One source-derived write intent from the isolated v61 single-constraint
/// pricing branch. This is a diagnostic delta only: it is never applied to a
/// canonical mirror and never makes the enclosing startBlock qualified.
#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PricingStateWrite {
    pub field: String,
    pub physical_owner: String,
    pub physical_slot: B256,
    pub before: String,
    pub after: String,
    pub changed: bool,
    pub source_refs: Vec<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct SinglePricingDelta {
    pub schema: &'static str,
    pub status: String,
    pub parent_anchor_hash: Option<B256>,
    pub writes: Vec<PricingStateWrite>,
    pub blockers: Vec<String>,
    pub applied: bool,
    pub qualified: bool,
}

/// Produce exact parent-to-predicted write intents for the implemented v61
/// single-constraint branch. The caller must provide the base fee at the same
/// parent anchor as all `PricingInput` values. Missing values and other
/// branches fail closed rather than treating absent storage as zero.
pub fn single_constraint_state_delta(
    input: &PricingInput,
    parent_base_fee_wei: Option<U256>,
) -> SinglePricingDelta {
    let mut delta = SinglePricingDelta {
        schema: "feed_arbos61_single_pricing_delta.v1",
        status: "BLOCKED_INPUTS".into(),
        parent_anchor_hash: input.parent_state_anchor_hash,
        writes: Vec::new(),
        blockers: Vec::new(),
        applied: false,
        qualified: false,
    };
    let out = evaluate_update(input);
    if out.status != "COMPUTED_SINGLE_GAS_DIAGNOSTIC" {
        delta.status = "REJECTED_OR_UNSUPPORTED_BRANCH".into();
        delta
            .blockers
            .push(format!("pricing evaluator status: {}", out.status));
        delta.blockers.extend(out.blockers);
        return delta;
    }
    let Some(anchor) = input.parent_state_anchor_hash else {
        delta
            .blockers
            .push("parent state anchor hash is missing".into());
        return delta;
    };
    let Some(before_fee) = parent_base_fee_wei else {
        delta.blockers.push(
            "parent baseFeeWei at the same parent anchor is missing; zero is not assumed".into(),
        );
        return delta;
    };
    if input.multi_constraints_len != Some(0) || input.single_constraints_len.unwrap_or(0) == 0 {
        delta.status = "REJECTED_BRANCH_MISMATCH".into();
        delta.blockers.push(
            "requires proven multiGasConstraints.length=0 and gasConstraints.length>0".into(),
        );
        return delta;
    }
    let constraints = match input.single_constraints.as_ref() {
        Some(values) if Some(values.len() as u64) == input.single_constraints_len => values,
        _ => {
            delta
                .blockers
                .push("complete parent single-constraint vector is required".into());
            return delta;
        }
    };
    let after_backlogs = out
        .updated_single_constraint_backlogs
        .as_ref()
        .expect("computed single result has backlogs");
    let source = format!("Nitro v3.12.1 l2pricing-model.go SHA256 {MODEL_SOURCE_SHA256}; updatePricingModelSingleConstraints writes SetBacklog for each vector entry");
    for (index, (before, after)) in constraints.iter().zip(after_backlogs).enumerate() {
        let index_bytes = (index as u64).to_be_bytes();
        let slot =
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[0u8], &index_bytes], 2);
        delta.writes.push(PricingStateWrite {
            field: format!("gasConstraints[{index}].backlog"),
            physical_owner: ARBOS_STATE_ACCOUNT.into(),
            physical_slot: slot,
            before: before.backlog.to_string(),
            after: after.to_string(),
            changed: before.backlog != *after,
            source_refs: vec![
                source.clone(),
                format!(
                    "constraint backlog offset=2; Nitro v3.12.1 gas constraint source SHA256 {}",
                    crate::arbos::NITRO_V3_12_1_L2PRICING_SHA256
                ),
            ],
        });
    }
    let Some(after_fee) = out.updated_base_fee_wei else {
        delta.blockers.push("computed next base fee missing".into());
        delta.writes.clear();
        return delta;
    };
    delta.writes.push(PricingStateWrite {
        field: "baseFeeWei".into(),
        physical_owner: ARBOS_STATE_ACCOUNT.into(),
        physical_slot: crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 2),
        before: format!("0x{before_fee:x}"),
        after: format!("0x{after_fee:x}"),
        changed: before_fee != after_fee,
        source_refs: vec![
            source,
            format!(
                "L2PricingState baseFeeWeiOffset=2; Nitro v3.12.1 l2pricing.go SHA256 {}",
                crate::arbos::NITRO_V3_12_1_L2PRICING_SHA256
            ),
        ],
    });
    delta.status = "COMPUTED_SINGLE_BRANCH_DIAGNOSTIC_DELTA".into();
    delta.parent_anchor_hash = Some(anchor);
    delta
}

fn fixed_read(path: &str, offset: u64, source: &str) -> PricingReadRequest {
    PricingReadRequest {
        domain: "l2_pricing".into(),
        path: path.into(),
        anchor: "parent_state".into(),
        physical_owner: Some(ARBOS_STATE_ACCOUNT.into()),
        physical_slot: Some(arbos_storage_slot(1, offset)),
        source_refs: vec![
            format!("L2PricingState offset source SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}"),
            format!("storage map source SHA256 {NITRO_V3_12_1_STORAGE_SHA256}"),
            source.into(),
        ],
        completeness: "exact fixed slot; fetch at parent anchor".into(),
    }
}

fn dynamic_read(path: String, source: &str) -> PricingReadRequest {
    PricingReadRequest {
        domain: "l2_pricing".into(),
        path,
        anchor: "parent_state".into(),
        physical_owner: Some(ARBOS_STATE_ACCOUNT.into()),
        physical_slot: None,
        source_refs: vec![
            format!("L2PricingState model source SHA256 {MODEL_SOURCE_SHA256}"),
            format!("storage source SHA256 {NITRO_V3_12_1_STORAGE_SHA256}"),
            source.into(),
        ],
        completeness: "dynamic vector logical read; slot intentionally unresolved".into(),
    }
}

fn base_output(input: &PricingInput) -> PricingOutput {
    PricingOutput {
        model: None,
        status: "BLOCKED_MISSING_INPUTS".into(),
        input_anchor_hash: input.parent_state_anchor_hash,
        time_passed: input.time_passed,
        updated_base_fee_wei: None,
        updated_legacy_backlog: None,
        updated_single_constraint_backlogs: None,
        exponent_bips: None,
        read_set: vec![
            PricingReadRequest {
                domain: "arbos_global".into(),
                path: "arbos_version/root_offset_0".into(),
                anchor: "parent_state".into(),
                physical_owner: Some(ARBOS_STATE_ACCOUNT.into()),
                physical_slot: Some(arbos_storage_slot(0, 0)),
                source_refs: vec![format!(
                    "arbosstate SHA256 {NITRO_V3_12_1_ARBOSSTATE_SHA256}"
                )],
                completeness: "exact fixed slot; fetch at parent anchor".into(),
            },
            dynamic_read(
                "multiGasConstraints.length".into(),
                "Nitro v3.12.1 GasModelToUse; threshold ArbOS 60",
            ),
            dynamic_read(
                "gasConstraints.length".into(),
                "Nitro v3.12.1 GasModelToUse; threshold ArbOS 50",
            ),
            PricingReadRequest {
                domain: "evm_context".into(),
                path: "effective_startBlock.timePassed".into(),
                anchor: "current_header_and_parent_header".into(),
                physical_owner: None,
                physical_slot: None,
                source_refs: vec![format!(
                    "Nitro internal_tx SHA256 {}",
                    crate::arbos::NITRO_V3_12_1_INTERNAL_TX_SHA256
                )],
                completeness: "requires current and parent timestamp plus ArbOS version rule"
                    .into(),
            },
            fixed_read("minBaseFeeWei", 3, "Nitro v3.12.1 minBaseFeeWeiOffset=3"),
        ],
        write_targets: vec![fixed_read(
            "baseFeeWei (next block fee)",
            2,
            "Nitro v3.12.1 baseFeeWeiOffset=2",
        )],
        source_bindings: vec![
            format!("Nitro v3.12.1 l2pricing-model.go SHA256 {MODEL_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 arbmath/bips.go SHA256 {ARBMATH_BIPS_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 arbmath/math.go SHA256 {ARBMATH_MATH_SOURCE_SHA256}"),
            format!("geth ArbOS version thresholds SHA256 {ARBOS_PARAMS_CONFIG_SHA256}"),
        ],
        blockers: Vec::new(),
        applied: false,
        qualified: false,
    }
}

/// Evaluate the version-61 branch using only supplied parent-state values.
/// Multi-gas constraints are deliberately not simulated yet; their complete
/// state is reported as a machine-readable dynamic read set.
pub fn evaluate_update(input: &PricingInput) -> PricingOutput {
    let mut out = base_output(input);
    if input.schema != "feed_arbos_pricing_input.v1" {
        out.status = "REJECTED_SCHEMA".into();
        out.blockers.push("unsupported pricing input schema".into());
        return out;
    }
    if input.arbos_version != Some(ARBOS_VERSION_PROFILE) {
        out.status = "BLOCKED_ARBOS_VERSION_UNKNOWN_OR_UNSUPPORTED".into();
        out.blockers.push("requires parent-state ArbOS version 61; missing is UNKNOWN and other versions are outside this submodel".into());
        return out;
    }
    if input.parent_state_anchor_hash.is_none() {
        out.blockers
            .push("parent state anchor hash is missing".into());
        return out;
    }
    if input.time_passed.is_none() {
        out.blockers
            .push("effective startBlock timePassed is missing".into());
        return out;
    }
    let Some(min_base_fee) = input.minimum_base_fee_wei else {
        out.blockers
            .push("minimumBaseFeeWei parent-state value is missing".into());
        return out;
    };

    // Nitro v3.12.1 GasModelToUse: multi (>=60) if its vector is nonempty,
    // then single (>=50) if nonempty, otherwise legacy.
    let Some(multi_len) = input.multi_constraints_len else {
        out.blockers.push(
            "multiGasConstraints.length is unknown; cannot select version-61 pricing branch".into(),
        );
        return out;
    };
    if multi_len > 0 {
        out.model = Some("multi_gas_constraints".into());
        out.status = "BLOCKED_MULTI_GAS_STATE_UNMODELED".into();
        for index in 0..multi_len {
            for field in [
                "target",
                "backlog",
                "adjustmentWindow",
                "maxWeight",
                "usedResources",
                "resourceWeightByKind",
            ] {
                out.read_set.push(dynamic_read(
                    format!("multiGasConstraints[{index}].{field}"),
                    "Nitro v3.12.1 CalcMultiGasConstraintsExponents and updatePricingModelMultiConstraints",
                ));
            }
        }
        for path in [
            "multiGasFees.nextBlockFeeByKind",
            "gas backlog updated per constraint",
        ] {
            let request = dynamic_read(path.into(), "Nitro v3.12.1 multi-gas pricing update");
            out.write_targets.push(request);
        }
        out.blockers.push(
            "multi-gas branch is not implemented; no base fee is inferred from observed post-state"
                .into(),
        );
        out.blockers.push(
            "constraint vector slots are dynamic and remain unresolved; no slot layout was guessed"
                .into(),
        );
        return out;
    }
    out.read_set.push(dynamic_read(
        "multiGasConstraints.length=0 (parent-state proof)".into(),
        "Nitro v3.12.1 GasModelToUse",
    ));

    let Some(single_len) = input.single_constraints_len else {
        out.blockers.push("gasConstraints.length is unknown; cannot distinguish single-constraint from legacy pricing".into());
        return out;
    };
    if single_len > 0 {
        out.model = Some("single_gas_constraints".into());
        let Some(constraints) = input.single_constraints.as_ref() else {
            out.status = "BLOCKED_SINGLE_GAS_VALUES_MISSING".into();
            for index in 0..single_len {
                for field in ["target", "backlog", "adjustmentWindow"] {
                    out.read_set.push(dynamic_read(
                        format!("gasConstraints[{index}].{field}"),
                        "Nitro v3.12.1 updatePricingModelSingleConstraints",
                    ));
                }
            }
            out.blockers.push("single-constraint vector values are missing; unknown values are not replaced with zero".into());
            return out;
        };
        if constraints.len() as u64 != single_len {
            out.status = "REJECTED_SINGLE_GAS_LENGTH_MISMATCH".into();
            out.blockers
                .push("single constraint count does not equal parent-state vector length".into());
            return out;
        }
        let Some(time_passed) = input.time_passed else {
            unreachable!()
        };
        let mut total_exponent = 0i64;
        let mut new_backlogs = Vec::with_capacity(constraints.len());
        for (index, c) in constraints.iter().enumerate() {
            out.read_set
                .extend(
                    ["target", "backlog", "adjustmentWindow"]
                        .into_iter()
                        .map(|field| {
                            dynamic_read(
                                format!("gasConstraints[{index}].{field}"),
                                "Nitro v3.12.1 updatePricingModelSingleConstraints",
                            )
                        }),
                );
            let backlog = c
                .backlog
                .saturating_sub(time_passed.saturating_mul(c.target));
            new_backlogs.push(backlog);
            if backlog > 0 {
                let product = c.adjustment_window.saturating_mul(c.target);
                let divisor = saturating_u64_to_i64(product);
                if divisor == 0 {
                    out.status = "REJECTED_ZERO_SINGLE_CONSTRAINT_DIVISOR".into();
                    out.blockers.push(format!("gasConstraints[{index}] produces zero divisor; Nitro integer division would panic"));
                    return out;
                }
                let dividend = natural_to_bips(saturating_u64_to_i64(backlog));
                total_exponent = total_exponent.saturating_add(dividend / divisor);
            }
        }
        let multiplier = approx_exp_basis_points(total_exponent, 4);
        out.updated_base_fee_wei = Some(big_mul_by_bips_saturating_u256(min_base_fee, multiplier));
        out.updated_single_constraint_backlogs = Some(new_backlogs);
        out.exponent_bips = Some(total_exponent);
        out.status = "COMPUTED_SINGLE_GAS_DIAGNOSTIC".into();
        return out;
    }
    out.read_set.push(dynamic_read(
        "gasConstraints.length=0 (parent-state proof)".into(),
        "Nitro v3.12.1 GasModelToUse",
    ));
    out.model = Some("legacy".into());
    out.read_set.extend([
        fixed_read(
            "speedLimitPerSecond",
            0,
            "Nitro v3.12.1 speedLimitPerSecondOffset=0",
        ),
        fixed_read("gasBacklog", 4, "Nitro v3.12.1 gasBacklogOffset=4"),
        fixed_read("pricingInertia", 5, "Nitro v3.12.1 pricingInertiaOffset=5"),
        fixed_read(
            "backlogTolerance",
            6,
            "Nitro v3.12.1 backlogToleranceOffset=6",
        ),
    ]);
    let Some(legacy) = input.legacy_state.as_ref() else {
        out.status = "BLOCKED_LEGACY_VALUES_MISSING".into();
        out.blockers.push("legacy speedLimit/backlog/inertia/tolerance parent-state values are missing; unknown values are not replaced with zero".into());
        return out;
    };
    let Some(time_passed) = input.time_passed else {
        unreachable!()
    };
    let backlog = legacy
        .gas_backlog
        .saturating_sub(time_passed.saturating_mul(legacy.speed_limit_per_second));
    // This multiplication is ordinary Go uint64 arithmetic in v3.12.1 and therefore wraps.
    let threshold = legacy
        .backlog_tolerance
        .wrapping_mul(legacy.speed_limit_per_second);
    let mut exponent = 0i64;
    let mut fee = min_base_fee;
    if backlog > threshold {
        let excess = saturating_u64_to_i64(backlog - threshold);
        let denominator = saturating_u64_to_i64(
            legacy
                .pricing_inertia
                .saturating_mul(legacy.speed_limit_per_second),
        );
        if denominator == 0 {
            out.status = "REJECTED_ZERO_LEGACY_DIVISOR".into();
            out.blockers.push(
                "legacy pricing denominator is zero; Nitro integer division would panic".into(),
            );
            return out;
        }
        exponent = natural_to_bips(excess) / denominator;
        let multiplier = approx_exp_basis_points(exponent, 4);
        fee = big_mul_by_bips_saturating_u256(min_base_fee, multiplier);
    }
    out.updated_base_fee_wei = Some(fee);
    out.updated_legacy_backlog = Some(backlog);
    out.exponent_bips = Some(exponent);
    out.status = "COMPUTED_LEGACY_DIAGNOSTIC".into();
    out
}

fn saturating_u64_to_i64(n: u64) -> i64 {
    n.min(i64::MAX as u64) as i64
}

fn natural_to_bips(n: i64) -> i64 {
    n.saturating_mul(10_000)
}

fn approx_exp_basis_points(value: i64, accuracy: u64) -> i64 {
    if accuracy == 0 {
        return i64::MAX;
    }
    let input = value.unsigned_abs();
    let b = 10_000u64;
    let mut result = b.saturating_add(input / accuracy);
    for i in (1..accuracy).rev() {
        let divisor = i.saturating_mul(b);
        if divisor == 0 {
            return i64::MAX;
        }
        result = b.saturating_add(result.saturating_mul(input) / divisor);
    }
    let result = if value < 0 {
        b.saturating_mul(b) / result
    } else {
        result
    };
    saturating_u64_to_i64(result)
}

fn big_mul_by_bips_saturating_u256(value: U256, bips: i64) -> U256 {
    if bips <= 0 {
        return U256::ZERO;
    }
    let product = U512::from(value) * U512::from(bips as u64);
    let result = product / U512::from(10_000u64);
    let max = U512::from(U256::MAX);
    if result > max {
        U256::MAX
    } else {
        U256::from(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn anchored_input() -> PricingInput {
        PricingInput {
            schema: "feed_arbos_pricing_input.v1".into(),
            arbos_version: Some(61),
            parent_state_anchor_hash: Some(B256::from([0x42; 32])),
            time_passed: Some(1),
            minimum_base_fee_wei: Some(U256::from(100_000_000u64)),
            multi_constraints_len: Some(0),
            single_constraints_len: Some(0),
            single_constraints: None,
            legacy_state: Some(LegacyPricingState {
                speed_limit_per_second: 1_000_000,
                gas_backlog: 10_000_000,
                pricing_inertia: 102,
                backlog_tolerance: 10,
            }),
        }
    }

    #[test]
    fn actual_parent_single_branch_emits_fee_and_all_backlog_write_intents() {
        let mut input = anchored_input();
        input.parent_state_anchor_hash = Some(
            "0x8f07a957600d96ef03f53a9726bf537131d91549483a811f809a547de67be747"
                .parse()
                .unwrap(),
        );
        input.time_passed = Some(0);
        input.minimum_base_fee_wei = Some(U256::from(20_000_000u64));
        input.multi_constraints_len = Some(0);
        input.single_constraints_len = Some(2);
        input.single_constraints = Some(vec![
            SingleGasConstraint {
                target: 60_000_000,
                backlog: 842_141,
                adjustment_window: 15,
            },
            SingleGasConstraint {
                target: 15_000_000,
                backlog: 842_141,
                adjustment_window: 86_400,
            },
        ]);
        let delta = single_constraint_state_delta(&input, Some(U256::from(20_004_000u64)));
        assert_eq!(delta.status, "COMPUTED_SINGLE_BRANCH_DIAGNOSTIC_DELTA");
        assert!(!delta.applied && !delta.qualified);
        assert_eq!(delta.writes.len(), 3);
        assert_eq!(delta.writes[0].field, "gasConstraints[0].backlog");
        assert_eq!(
            delta.writes[0].physical_slot,
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1], &[0], &0u64.to_be_bytes()], 2)
        );
        assert_eq!(
            (&*delta.writes[0].before, &*delta.writes[0].after),
            ("842141", "842141")
        );
        assert!(!delta.writes[0].changed && !delta.writes[1].changed);
        assert_eq!(delta.writes[2].field, "baseFeeWei");
        assert_eq!(delta.writes[2].before, "0x1313ca0");
        assert_eq!(delta.writes[2].after, "0x1317350");
        // The pinned child tx0 trace has a different post-fee (20,018,000 in
        // this source-run fixture); replay verification is performed by the
        // dedicated audit example, not inferred from this synthetic input.
        assert!(delta
            .writes
            .iter()
            .all(|w| w.physical_owner == ARBOS_STATE_ACCOUNT));
    }

    #[test]
    fn state_delta_rejects_missing_fee_and_unmodeled_branch() {
        let mut input = anchored_input();
        input.multi_constraints_len = Some(0);
        input.single_constraints_len = Some(1);
        input.single_constraints = Some(vec![SingleGasConstraint {
            target: 1,
            backlog: 1,
            adjustment_window: 1,
        }]);
        assert_eq!(
            single_constraint_state_delta(&input, None).status,
            "BLOCKED_INPUTS"
        );
        input.multi_constraints_len = Some(1);
        let blocked = single_constraint_state_delta(&input, Some(U256::from(1)));
        assert_eq!(blocked.status, "REJECTED_OR_UNSUPPORTED_BRANCH");
        assert!(blocked.writes.is_empty());
    }

    fn expect_base_fee(input: PricingInput, vector: &serde_json::Value) {
        let out = evaluate_update(&input);
        assert_eq!(out.exponent_bips, vector["exponent_bips"].as_i64());
        assert_eq!(
            out.updated_base_fee_wei.unwrap().to_string(),
            vector["new_base_fee_wei"].as_str().unwrap()
        );
    }

    #[test]
    fn rust_submodels_match_pinned_go_reference_vectors() {
        let fixture: serde_json::Value = serde_json::from_str(include_str!(
            "../fixtures/arbos_pricing_go_reference_vectors.json"
        ))
        .unwrap();
        assert_eq!(
            fixture["source_commit"],
            "70fa99a6e711f09eedd96a907290c3df0f3bcf7d"
        );
        let vectors = fixture["vectors"].as_array().unwrap();

        let mut legacy = anchored_input();
        legacy.time_passed = Some(0);
        legacy.legacy_state = Some(LegacyPricingState {
            speed_limit_per_second: 1,
            gas_backlog: 11,
            pricing_inertia: 1,
            backlog_tolerance: 10,
        });
        expect_base_fee(legacy, &vectors[0]);

        let mut shrink = anchored_input();
        shrink.time_passed = Some(u64::MAX);
        shrink.legacy_state = Some(LegacyPricingState {
            speed_limit_per_second: u64::MAX,
            gas_backlog: u64::MAX,
            pricing_inertia: 102,
            backlog_tolerance: 10,
        });
        let shrink_out = evaluate_update(&shrink);
        assert_eq!(
            shrink_out.updated_legacy_backlog,
            vectors[1]["new_backlog"].as_u64()
        );
        expect_base_fee(shrink, &vectors[1]);

        let mut single = anchored_input();
        single.time_passed = Some(0);
        single.single_constraints_len = Some(1);
        single.single_constraints = Some(vec![SingleGasConstraint {
            target: 1,
            backlog: 1,
            adjustment_window: 1,
        }]);
        let single_out = evaluate_update(&single);
        assert_eq!(single_out.updated_single_constraint_backlogs, Some(vec![1]));
        expect_base_fee(single, &vectors[2]);

        let mut saturated = anchored_input();
        saturated.time_passed = Some(0);
        saturated.minimum_base_fee_wei = Some(U256::MAX);
        saturated.single_constraints_len = Some(1);
        saturated.single_constraints = Some(vec![SingleGasConstraint {
            target: 1,
            backlog: u64::MAX,
            adjustment_window: 1,
        }]);
        let saturated_out = evaluate_update(&saturated);
        assert_eq!(
            saturated_out.updated_single_constraint_backlogs,
            Some(vec![u64::MAX])
        );
        expect_base_fee(saturated, &vectors[3]);

        let mut fee_sat = anchored_input();
        fee_sat.time_passed = Some(0);
        fee_sat.minimum_base_fee_wei = Some(U256::MAX);
        fee_sat.legacy_state = Some(LegacyPricingState {
            speed_limit_per_second: 1,
            gas_backlog: 11,
            pricing_inertia: 1,
            backlog_tolerance: 10,
        });
        expect_base_fee(fee_sat, &vectors[4]);
    }

    #[test]
    fn observed_three_fee_changes_do_not_fill_missing_parent_pricing_state() {
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../fixtures/arbos_pricing_posthoc_fees.json"))
                .unwrap();
        assert_eq!(fixture["scope_complete"], false);
        let rows = fixture["observations"].as_array().unwrap();
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0]["block_number"], 83_166_109);
        assert_eq!(rows[0]["base_fee_before"], "0x1322700");
        assert_eq!(rows[0]["base_fee_after"], "0x13284c0");
        assert_eq!(rows[1]["base_fee_after"], "0x132b3a0");
        assert_eq!(rows[2]["base_fee_after"], "0x1334040");
        assert_eq!(rows[0]["base_fee_after"], rows[1]["base_fee_before"]);
        assert_eq!(rows[1]["base_fee_after"], rows[2]["base_fee_before"]);
        let deltas: Vec<u64> = rows
            .iter()
            .map(|row| {
                let before = U256::from_str_radix(
                    row["base_fee_before"]
                        .as_str()
                        .unwrap()
                        .trim_start_matches("0x"),
                    16,
                )
                .unwrap();
                let after = U256::from_str_radix(
                    row["base_fee_after"]
                        .as_str()
                        .unwrap()
                        .trim_start_matches("0x"),
                    16,
                )
                .unwrap();
                (after - before).to::<u64>()
            })
            .collect();
        assert_eq!(deltas, vec![24_000, 12_000, 36_000]);
        let mut input = anchored_input();
        input.multi_constraints_len = None;
        input.single_constraints_len = None;
        input.minimum_base_fee_wei = None;
        input.legacy_state = None;
        input.single_constraints = None;
        let out = evaluate_update(&input);
        assert_eq!(out.status, "BLOCKED_MISSING_INPUTS");
        assert!(out.model.is_none());
        assert!(out.updated_base_fee_wei.is_none());
        assert!(!out.applied && !out.qualified);
    }

    #[test]
    fn arbos61_branch_selection_requires_lengths_and_keeps_multigas_blocked() {
        let mut input = anchored_input();
        input.multi_constraints_len = None;
        assert_eq!(evaluate_update(&input).status, "BLOCKED_MISSING_INPUTS");
        let mut input = anchored_input();
        input.multi_constraints_len = Some(1);
        let out = evaluate_update(&input);
        assert_eq!(out.model.as_deref(), Some("multi_gas_constraints"));
        assert_eq!(out.status, "BLOCKED_MULTI_GAS_STATE_UNMODELED");
        assert!(out.updated_base_fee_wei.is_none());
        assert!(
            out.read_set
                .iter()
                .any(|r| r.path == "multiGasConstraints[0].usedResources"
                    && r.physical_slot.is_none())
        );
        let mut input = anchored_input();
        input.arbos_version = Some(60);
        assert_eq!(
            evaluate_update(&input).status,
            "BLOCKED_ARBOS_VERSION_UNKNOWN_OR_UNSUPPORTED"
        );
    }

    #[test]
    fn legacy_branch_matches_target_arithmetic_and_saturates_backlog_and_fee() {
        let mut input = anchored_input();
        input.time_passed = Some(u64::MAX);
        let out = evaluate_update(&input);
        assert_eq!(out.status, "COMPUTED_LEGACY_DIAGNOSTIC");
        assert_eq!(out.updated_legacy_backlog, Some(0));
        assert_eq!(out.updated_base_fee_wei, input.minimum_base_fee_wei);

        let mut input = anchored_input();
        input.legacy_state = Some(LegacyPricingState {
            speed_limit_per_second: 1,
            gas_backlog: u64::MAX,
            pricing_inertia: 1,
            backlog_tolerance: 0,
        });
        input.minimum_base_fee_wei = Some(U256::MAX);
        let out = evaluate_update(&input);
        assert_eq!(out.status, "COMPUTED_LEGACY_DIAGNOSTIC");
        assert_eq!(out.updated_base_fee_wei, Some(U256::MAX));
    }

    #[test]
    fn single_constraint_branch_uses_saturating_backlog_and_quartic_exp() {
        let mut input = anchored_input();
        input.single_constraints_len = Some(1);
        input.single_constraints = Some(vec![SingleGasConstraint {
            target: 100,
            backlog: 1_000,
            adjustment_window: 10,
        }]);
        input.time_passed = Some(20);
        let out = evaluate_update(&input);
        assert_eq!(out.status, "COMPUTED_SINGLE_GAS_DIAGNOSTIC");
        assert_eq!(out.updated_single_constraint_backlogs, Some(vec![0]));
        assert_eq!(out.exponent_bips, Some(0));
        assert_eq!(out.updated_base_fee_wei, input.minimum_base_fee_wei);
        let mut missing = anchored_input();
        missing.single_constraints_len = Some(1);
        missing.single_constraints = None;
        let out = evaluate_update(&missing);
        assert_eq!(out.status, "BLOCKED_SINGLE_GAS_VALUES_MISSING");
        assert!(out.updated_base_fee_wei.is_none());
    }

    #[test]
    fn zero_divisor_is_rejected_instead_of_fabricating_a_fee() {
        let mut input = anchored_input();
        input.legacy_state = Some(LegacyPricingState {
            speed_limit_per_second: 0,
            gas_backlog: 1,
            pricing_inertia: 0,
            backlog_tolerance: 0,
        });
        let out = evaluate_update(&input);
        assert_eq!(out.status, "REJECTED_ZERO_LEGACY_DIVISOR");
        assert!(out.updated_base_fee_wei.is_none());
    }
}
