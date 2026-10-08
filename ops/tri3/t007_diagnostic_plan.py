#!/usr/bin/env python3
"""T007 Diagnostic Plan Generator and Validator.

Prepares DIAGNOSTIC_BPS1_NET001 configuration variant for shadow analysis.
Baseline:
  min_effective_excess_bps = 3.0
  target_net_usd = 0.03
Diagnostic:
  min_effective_excess_bps = 1.0
  target_net_usd = 0.01
Every other field must be EXACTLY UNCHANGED.

Execution Disciplines:
1. No pre-canned conclusive sentences in code; verdicts assembled dynamically from variables.
2. No adjectives replacing calculations; exact values and deltas required.
3. Degenerate metrics explicitly identified and excluded from aggregate verdict.
4. Fail-closed typed validation (reject bool masquerading as float/int, NaN/Inf, negative).
5. Deterministic serialization and before-after diff assertion.
6. Offline foreground only, no file deletions, retain test fixtures under external TMPDIR.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Frozen Baseline and Source Artifacts
DEFAULT_BASELINE_PLAN_PATH = (
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/"
    "mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/plan_config.json"
)
EXPECTED_BASELINE_SHA256 = (
    "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba"
)

DEFAULT_FROZEN_SOURCE_ARCHIVE = (
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/"
    "mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz"
)
EXPECTED_FROZEN_SOURCE_ARCHIVE_SHA256 = (
    "317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3"
)
FROZEN_SOURCE_COMMIT = "9c6884f0f1c923ffa84c197da8913b9856125939"

DEFAULT_OUT_DIR = (
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/"
    "mev-bot-artifacts/ops/t2/census/T007e_diagnosticplan"
)

DIAGNOSTIC_PLAN_VARIANT_NAME = "DIAGNOSTIC_BPS1_NET001"
TARGET_MIN_EFFECTIVE_EXCESS_BPS = 1.0
TARGET_TARGET_NET_USD = 0.01

BASELINE_MIN_EFFECTIVE_EXCESS_BPS = 3.0
BASELINE_TARGET_NET_USD = 0.03

# All 13 top-level keys known in baseline plan_config.json
EXPECTED_PLAN_KEYS = {
    "executor_version",
    "v2_guard_band",
    "v2_guard_residual_cap",
    "v2_guard_residual_gas",
    "min_effective_excess_bps",
    "gas_limit_est",
    "gas_buffer",
    "target_net_usd",
    "slack_blocks",
    "slack_seconds",
    "allow_hooked_v4",
    "allow_algebra",
    "require_base_tax_clear",
    "quote_tokens",
    "max_amount_in_by_asset",
}

MODIFIABLE_KEYS = {
    "min_effective_excess_bps",
    "target_net_usd",
}


class DiagnosticPlanError(Exception):
    """Base exception for diagnostic plan validation and generation."""


class BaselineIntegrityError(DiagnosticPlanError):
    """Raised when baseline plan file hash or structure is invalid."""


class TypeValidationError(DiagnosticPlanError):
    """Raised when a field type fails strict non-bool finite validation."""


class UnauthorizedModificationError(DiagnosticPlanError):
    """Raised when an unapproved field modification is detected."""


def compute_file_sha256(filepath: str | Path) -> str:
    """Compute deterministic SHA-256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    """Compute SHA-256 hash of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def validate_strict_non_bool_finite_float(val: Any, field_name: str) -> float:
    """Strictly validate numeric value as non-bool finite non-negative float.

    Explicitly rejects bool (e.g., True is not 1.0), NaN, Inf, and negative numbers.
    """
    if isinstance(val, bool):
        raise TypeValidationError(
            f"字段 '{field_name}' 禁止使用布尔类型 (got bool: {val})"
        )
    if not isinstance(val, (int, float)):
        raise TypeValidationError(
            f"字段 '{field_name}' 必须为数值类型，实际类型为 {type(val).__name__} (val={val})"
        )
    f_val = float(val)
    if not math.isfinite(f_val):
        raise TypeValidationError(
            f"字段 '{field_name}' 必须为有限数值，实际为非有限值 (val={f_val})"
        )
    if f_val < 0.0:
        raise TypeValidationError(
            f"字段 '{field_name}' 必须非负 (>= 0.0)，实际值为 {f_val}"
        )
    return f_val


def validate_strict_int(val: Any, field_name: str) -> int:
    """Strictly validate integer value, rejecting bool and floats."""
    if isinstance(val, bool):
        raise TypeValidationError(
            f"字段 '{field_name}' 禁止使用布尔类型 (got bool: {val})"
        )
    if not isinstance(val, int):
        raise TypeValidationError(
            f"字段 '{field_name}' 必须为整数类型，实际类型为 {type(val).__name__}"
        )
    if val < 0:
        raise TypeValidationError(
            f"字段 '{field_name}' 必须非负 (>= 0)，实际值为 {val}"
        )
    return val


def validate_strict_bool(val: Any, field_name: str) -> bool:
    """Strictly validate boolean value."""
    if not isinstance(val, bool):
        raise TypeValidationError(
            f"字段 '{field_name}' 必须为布尔类型，实际类型为 {type(val).__name__}"
        )
    return val


def validate_strict_str(val: Any, field_name: str) -> str:
    """Strictly validate string value."""
    if not isinstance(val, str):
        raise TypeValidationError(
            f"字段 '{field_name}' 必须为字符串类型，实际类型为 {type(val).__name__}"
        )
    return val


def validate_plan_schema(plan: Dict[str, Any]) -> None:
    """Validate structure and types of a plan_config object."""
    missing_keys = EXPECTED_PLAN_KEYS - set(plan.keys())
    if missing_keys:
        raise TypeValidationError(f"方案配置缺少必要键: {sorted(missing_keys)}")

    unexpected_keys = set(plan.keys()) - EXPECTED_PLAN_KEYS
    if unexpected_keys:
        raise TypeValidationError(f"方案配置包含未识别未知键: {sorted(unexpected_keys)}")

    validate_strict_str(plan["executor_version"], "executor_version")
    validate_strict_str(plan["v2_guard_band"], "v2_guard_band")
    validate_strict_str(plan["v2_guard_residual_cap"], "v2_guard_residual_cap")
    validate_strict_str(plan["v2_guard_residual_gas"], "v2_guard_residual_gas")

    validate_strict_non_bool_finite_float(
        plan["min_effective_excess_bps"], "min_effective_excess_bps"
    )
    validate_strict_int(plan["gas_limit_est"], "gas_limit_est")
    validate_strict_non_bool_finite_float(plan["gas_buffer"], "gas_buffer")
    validate_strict_non_bool_finite_float(plan["target_net_usd"], "target_net_usd")
    validate_strict_int(plan["slack_blocks"], "slack_blocks")
    validate_strict_int(plan["slack_seconds"], "slack_seconds")

    validate_strict_bool(plan["allow_hooked_v4"], "allow_hooked_v4")
    validate_strict_bool(plan["allow_algebra"], "allow_algebra")
    validate_strict_bool(plan["require_base_tax_clear"], "require_base_tax_clear")

    quote_tokens = plan["quote_tokens"]
    if not isinstance(quote_tokens, dict):
        raise TypeValidationError("quote_tokens 必须为映射字典")
    for k, v in quote_tokens.items():
        validate_strict_str(k, "quote_tokens key")
        validate_strict_int(v, f"quote_tokens[{k}] decimals")

    max_amounts = plan["max_amount_in_by_asset"]
    if not isinstance(max_amounts, dict):
        raise TypeValidationError("max_amount_in_by_asset 必须为映射字典")
    for k, v in max_amounts.items():
        validate_strict_str(k, "max_amount_in_by_asset key")
        validate_strict_str(v, f"max_amount_in_by_asset[{k}] amount")
        # Ensure it is a valid base-10 integer string
        try:
            int_val = int(v)
            if int_val <= 0:
                raise TypeValidationError(f"max_amount_in_by_asset[{k}] 必须为正整数字符串")
        except ValueError as exc:
            raise TypeValidationError(f"max_amount_in_by_asset[{k}] 必须为合法整数字符串: {exc}") from exc


def load_and_verify_baseline_plan(
    path: str | Path = DEFAULT_BASELINE_PLAN_PATH,
    expected_sha256: str = EXPECTED_BASELINE_SHA256,
) -> Tuple[Dict[str, Any], str, bytes]:
    """Load baseline plan config, verify its SHA-256 hash and schema."""
    p = Path(path)
    if not p.is_file():
        raise BaselineIntegrityError(f"基准配置文件不存在: {p}")

    raw_bytes = p.read_bytes()
    actual_sha = compute_bytes_sha256(raw_bytes)
    if actual_sha != expected_sha256:
        raise BaselineIntegrityError(
            f"基准配置 SHA-256 哈希不匹配: 期望 {expected_sha256}, 实际 {actual_sha}"
        )

    try:
        plan = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise BaselineIntegrityError(f"基准配置 JSON 解析失败: {exc}") from exc

    validate_plan_schema(plan)

    # Verify baseline specific values
    curr_bps = plan["min_effective_excess_bps"]
    curr_net = plan["target_net_usd"]
    if curr_bps != BASELINE_MIN_EFFECTIVE_EXCESS_BPS:
        raise BaselineIntegrityError(
            f"基准配置 min_effective_excess_bps={curr_bps} 与预期基准值 {BASELINE_MIN_EFFECTIVE_EXCESS_BPS} 不一致"
        )
    if curr_net != BASELINE_TARGET_NET_USD:
        raise BaselineIntegrityError(
            f"基准配置 target_net_usd={curr_net} 与预期基准值 {BASELINE_TARGET_NET_USD} 不一致"
        )

    return plan, actual_sha, raw_bytes


def build_diagnostic_plan(
    baseline_plan: Dict[str, Any],
    new_min_effective_excess_bps: float = TARGET_MIN_EFFECTIVE_EXCESS_BPS,
    new_target_net_usd: float = TARGET_TARGET_NET_USD,
) -> Dict[str, Any]:
    """Build diagnostic plan with strictly updated thresholds and all other fields untouched."""
    validate_plan_schema(baseline_plan)
    valid_bps = validate_strict_non_bool_finite_float(
        new_min_effective_excess_bps, "min_effective_excess_bps"
    )
    valid_net = validate_strict_non_bool_finite_float(
        new_target_net_usd, "target_net_usd"
    )

    diag_plan = copy.deepcopy(baseline_plan)
    diag_plan["min_effective_excess_bps"] = valid_bps
    diag_plan["target_net_usd"] = valid_net

    validate_plan_schema(diag_plan)
    return diag_plan


@dataclass
class FieldDelta:
    field: str
    baseline_value: Any
    diagnostic_value: Any
    arithmetic_delta: Optional[float]
    relative_change_pct: Optional[float]
    status: str


@dataclass
class PlanDiffReport:
    is_valid: bool
    modified_keys: List[str]
    unmodified_keys: List[str]
    deltas: List[FieldDelta]
    unauthorized_modifications: List[str]
    degenerate_metrics: List[str]
    assembly_verdict: str


def compute_plan_diff(
    baseline_plan: Dict[str, Any], diagnostic_plan: Dict[str, Any]
) -> PlanDiffReport:
    """Perform deterministic before-after diff and assert strict boundary isolation."""
    all_keys = sorted(set(baseline_plan.keys()) | set(diagnostic_plan.keys()))
    modified_keys: List[str] = []
    unmodified_keys: List[str] = []
    deltas: List[FieldDelta] = []
    unauthorized_modifications: List[str] = []
    degenerate_metrics: List[str] = []

    for k in all_keys:
        b_val = baseline_plan.get(k)
        d_val = diagnostic_plan.get(k)
        if b_val != d_val:
            modified_keys.append(k)
            if k not in MODIFIABLE_KEYS:
                unauthorized_modifications.append(k)

            # Compute numerical delta if applicable
            if (
                isinstance(b_val, (int, float))
                and isinstance(d_val, (int, float))
                and not isinstance(b_val, bool)
                and not isinstance(d_val, bool)
            ):
                b_float = float(b_val)
                d_float = float(d_val)
                delta = d_float - b_float
                if abs(b_float) < 1e-12:
                    rel_pct = None
                    degenerate_metrics.append(
                        f"字段 '{k}' 基准分母={b_float} 接近0，相对变化率标记为 DEGENERATE 并从总裁决中剔除"
                    )
                else:
                    rel_pct = (delta / b_float) * 100.0

                deltas.append(
                    FieldDelta(
                        field=k,
                        baseline_value=b_val,
                        diagnostic_value=d_val,
                        arithmetic_delta=delta,
                        relative_change_pct=rel_pct,
                        status="MODIFIED_AUTHORIZED" if k in MODIFIABLE_KEYS else "MODIFIED_UNAUTHORIZED",
                    )
                )
            else:
                deltas.append(
                    FieldDelta(
                        field=k,
                        baseline_value=b_val,
                        diagnostic_value=d_val,
                        arithmetic_delta=None,
                        relative_change_pct=None,
                        status="MODIFIED_AUTHORIZED" if k in MODIFIABLE_KEYS else "MODIFIED_UNAUTHORIZED",
                    )
                )
        else:
            unmodified_keys.append(k)

    expected_modifications = sorted(MODIFIABLE_KEYS)
    actual_modifications = sorted(modified_keys)

    is_valid = (
        actual_modifications == expected_modifications
        and len(unauthorized_modifications) == 0
    )

    # Assemble dynamic verdict sentence without hardcoded conclusion
    verdict_items = [
        f"授权修改字段数={len(actual_modifications)}",
        f"期望修改字段数={len(expected_modifications)}",
        f"未授权修改数={len(unauthorized_modifications)}",
        f"退化指标数={len(degenerate_metrics)}",
    ]
    if is_valid:
        verdict_str = f"核准状态=PASS（{', '.join(verdict_items)}）"
    else:
        verdict_str = f"核准状态=FAIL（{', '.join(verdict_items)}，违规项={unauthorized_modifications}）"

    return PlanDiffReport(
        is_valid=is_valid,
        modified_keys=modified_keys,
        unmodified_keys=unmodified_keys,
        deltas=deltas,
        unauthorized_modifications=unauthorized_modifications,
        degenerate_metrics=degenerate_metrics,
        assembly_verdict=verdict_str,
    )


def serialize_plan_deterministic(
    plan: Dict[str, Any], trailing_newline: bool = False
) -> str:
    """Serialize plan to deterministic formatted JSON matching baseline style."""
    validate_plan_schema(plan)
    # The baseline json uses 2 spaces indentation
    s = json.dumps(plan, indent=2, ensure_ascii=False)
    if trailing_newline:
        s += "\n"
    return s


@dataclass
class DiagnosticPlanManifest:
    plan_variant_name: str
    target_purpose: str
    preregistered_hypothesis: str
    baseline_plan_path: str
    baseline_plan_sha256: str
    diagnostic_plan_sha256: str
    frozen_source_commit: str
    frozen_source_archive_path: str
    frozen_source_archive_sha256: str
    modified_fields: List[Dict[str, Any]]
    unmodified_fields_count: int
    validation_status: str
    source_spans_documentation: Dict[str, Any]


def generate_manifest(
    baseline_sha: str,
    diagnostic_sha: str,
    diff_report: PlanDiffReport,
    baseline_path: str = DEFAULT_BASELINE_PLAN_PATH,
    frozen_archive_path: str = DEFAULT_FROZEN_SOURCE_ARCHIVE,
    frozen_archive_sha: str = EXPECTED_FROZEN_SOURCE_ARCHIVE_SHA256,
) -> DiagnosticPlanManifest:
    """Generate complete small manifest documenting hashes, diffs, and source spans."""
    deltas_dict = [asdict(d) for d in diff_report.deltas]

    hypothesis = (
        "放宽阈值（min_effective_excess_bps 3.0->1.0, target_net_usd 0.03->0.01）"
        "仅作为候选生成与计划构建准入门槛的敏感性诊断探针。"
        "预注册科学假设：更宽松的阈值可能增加候选（Candidate）发现数与构建（Built）数，"
        "但绝对不保证能增加最终链上成交（Executed）或净期望收益（Net EV）；"
        "任何观测到的正毛利（positive gross）均未扣除实测L1费用与真实收据gasPrice，"
        "放宽阈值后依然严格要求进行链后费用与滑点模拟，不得将毛利等同于正期望收益。"
    )

    source_spans = {
        "candidate_floor": {
            "source_crate": "rh_replay",
            "file": "rh_replay/src/pipeline.rs",
            "lines": "2804-2820",
            "parameter": "min_effective_excess_bps",
            "mechanism": (
                "在 pipeline post-gates 阶段计算 eff_hurdle 与 eff_excess = sig.gap_bps - eff_hurdle。"
                "若 self.cfg.min_effective_excess_bps > 0.0 且 eff_excess < min_effective_excess_bps，"
                "则直接作为 Evaluated 返回丢弃，不再作为 OrderCandidateInputs 输出。"
                "因此该参数构成 Candidate Floor（候选底限）。"
            ),
        },
        "plan_excess_gate": {
            "source_crate": "rh_plan",
            "file": "rh_plan/src/plan.rs",
            "lines": "385-399",
            "parameter": "min_effective_excess_bps",
            "mechanism": (
                "在 build_live_plan 中校验 order.excess_bps >= cfg.min_effective_excess_bps。"
                "若不满足则拒绝并返回 PlanRejectCode::MinEffectiveExcess。"
            ),
        },
        "executor_min_profit_math": {
            "source_crate": "rh_plan",
            "file": "rh_plan/src/math.rs",
            "lines": "86-130",
            "parameter": "target_net_usd",
            "mechanism": (
                "在 compute_gross_min_profit 中计算："
                "required_usd = gas_cost_usd_est * gas_buffer + tax_cost_usd + target_net_usd；"
                "随后转换为代币原生单位并向上取整得到 min_profit_raw。"
                "该值既决定了 build_live_plan 中 est_gross_raw >= min_profit_raw 的门槛，"
                "也是传入链上执行器合约的最低保底利润 minProfit 参数。"
            ),
        },
        "executor_min_profit_rejection": {
            "source_crate": "rh_plan",
            "file": "rh_plan/src/plan.rs",
            "lines": "338-382",
            "parameter": "target_net_usd",
            "mechanism": (
                "若估计毛利 est_gross_raw < min_profit_raw，"
                "计划构建阶段直接拒绝并报错 PlanRejectCode::PlanMinProfitUnreachable。"
            ),
        },
        "order_adapter_binding": {
            "source_crate": "rh_engine",
            "file": "rh_engine/src/order_adapter.rs",
            "lines": "127-136",
            "parameter": "target_net_usd",
            "mechanism": (
                "OrderAdapter 在构造 SubmitInput 时调用 compute_gross_min_profit，"
                "将 min_profit_raw 绑定并送入发送链路。"
            ),
        },
        "chain_executor_min_profit": {
            "source_crate": "contracts / rh_submit",
            "file": "rh_submit/tests/test_d2_min_profit_unmultiplied.rs",
            "lines": "1-100",
            "parameter": "minProfit",
            "mechanism": (
                "链上合约在执行代币兑换闭环时校验套利结余 >= minProfit，"
                "若不满足则合约内部 revert 保护本金。"
            ),
        },
    }

    return DiagnosticPlanManifest(
        plan_variant_name=DIAGNOSTIC_PLAN_VARIANT_NAME,
        target_purpose="准备第三个串行 >=60min 影子输入变体之公开计划，仅产出方案配置，不触碰生产运行时与资金",
        preregistered_hypothesis=hypothesis,
        baseline_plan_path=str(baseline_path),
        baseline_plan_sha256=baseline_sha,
        diagnostic_plan_sha256=diagnostic_sha,
        frozen_source_commit=FROZEN_SOURCE_COMMIT,
        frozen_source_archive_path=str(frozen_archive_path),
        frozen_source_archive_sha256=frozen_archive_sha,
        modified_fields=deltas_dict,
        unmodified_fields_count=len(diff_report.unmodified_keys),
        validation_status=diff_report.assembly_verdict,
        source_spans_documentation=source_spans,
    )


def export_diagnostic_plan_artifacts(
    out_dir: str | Path = DEFAULT_OUT_DIR,
    baseline_path: str | Path = DEFAULT_BASELINE_PLAN_PATH,
    expected_baseline_sha: str = EXPECTED_BASELINE_SHA256,
    frozen_archive_path: str | Path = DEFAULT_FROZEN_SOURCE_ARCHIVE,
    expected_frozen_archive_sha: str = EXPECTED_FROZEN_SOURCE_ARCHIVE_SHA256,
) -> Tuple[Path, Path, DiagnosticPlanManifest]:
    """Export the verified diagnostic plan config and its manifest to OUT_DIR."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # 1. Load & verify baseline
    baseline_plan, baseline_sha, raw_bytes = load_and_verify_baseline_plan(
        baseline_path, expected_baseline_sha
    )

    # 2. Build diagnostic plan
    diag_plan = build_diagnostic_plan(baseline_plan)

    # 3. Diff and strict validation
    diff_report = compute_plan_diff(baseline_plan, diag_plan)
    if not diff_report.is_valid:
        raise UnauthorizedModificationError(
            f"方案变更审计未通过: {diff_report.assembly_verdict}"
        )

    # 4. Serialize deterministically, matching baseline trailing newline convention
    baseline_has_newline = raw_bytes.endswith(b"\n")
    diag_json_str = serialize_plan_deterministic(
        diag_plan, trailing_newline=baseline_has_newline
    )
    diag_bytes = diag_json_str.encode("utf-8")
    diag_sha = compute_bytes_sha256(diag_bytes)

    # 5. Verify frozen archive hash if file exists
    frozen_p = Path(frozen_archive_path)
    if frozen_p.is_file():
        actual_archive_sha = compute_file_sha256(frozen_p)
        if actual_archive_sha != expected_frozen_archive_sha:
            raise BaselineIntegrityError(
                f"冻结源码归档 SHA-256 不匹配: 期望 {expected_frozen_archive_sha}, 实际 {actual_archive_sha}"
            )
    else:
        # If missing in test environment, record clearly
        actual_archive_sha = "ARCHIVE_FILE_NOT_FOUND_IN_TEST_RUNTIME"

    # 6. Generate manifest
    manifest = generate_manifest(
        baseline_sha=baseline_sha,
        diagnostic_sha=diag_sha,
        diff_report=diff_report,
        baseline_path=str(baseline_path),
        frozen_archive_path=str(frozen_archive_path),
        frozen_archive_sha=actual_archive_sha,
    )

    # 7. Write to OUT_DIR
    plan_out_file = out_path / "plan_config.diagnostic_bps1_net001.json"
    manifest_out_file = out_path / "diagnostic_plan_manifest.json"

    plan_out_file.write_bytes(diag_bytes)
    manifest_out_file.write_text(
        json.dumps(asdict(manifest), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return plan_out_file, manifest_out_file, manifest


def main() -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(
        description="Generate and validate T007 diagnostic plan variant DIAGNOSTIC_BPS1_NET001."
    )
    parser.add_argument(
        "--baseline-plan",
        default=DEFAULT_BASELINE_PLAN_PATH,
        help="Path to original baseline plan_config.json",
    )
    parser.add_argument(
        "--out-dir",
        default=DEFAULT_OUT_DIR,
        help="Output directory for generated plan and manifest",
    )
    parser.add_argument(
        "--frozen-archive",
        default=DEFAULT_FROZEN_SOURCE_ARCHIVE,
        help="Path to frozen 9cT018 node source tar.gz",
    )
    args = parser.parse_args()

    try:
        plan_file, manifest_file, manifest = export_diagnostic_plan_artifacts(
            out_dir=args.out_dir,
            baseline_path=args.baseline_plan,
            expected_baseline_sha=EXPECTED_BASELINE_SHA256,
            frozen_archive_path=args.frozen_archive,
            expected_frozen_archive_sha=EXPECTED_FROZEN_SOURCE_ARCHIVE_SHA256,
        )
        print("=== T007 诊断计划生成与核验报告 ===")
        print(f"变体名称: {manifest.plan_variant_name}")
        print(f"基准配置路径: {manifest.baseline_plan_path}")
        print(f"基准 SHA-256: {manifest.baseline_plan_sha256}")
        print(f"生成文件路径: {plan_file}")
        print(f"生成 SHA-256: {manifest.diagnostic_plan_sha256}")
        print(f"清单文件路径: {manifest_file}")
        print(f"未变更字段总数: {manifest.unmodified_fields_count}")
        print(f"修改字段明细: {len(manifest.modified_fields)} 项")
        for f in manifest.modified_fields:
            pct_str = (
                f"{f['relative_change_pct']:.4f}%"
                if f["relative_change_pct"] is not None
                else "DEGENERATE"
            )
            print(
                f"  - [{f['field']}]: 基准={f['baseline_value']}, "
                f"诊断={f['diagnostic_value']}, 算术差={f['arithmetic_delta']}, 相对变化={pct_str}"
            )
        print(f"裁决状态: {manifest.validation_status}")
        return 0
    except Exception as exc:
        sys.stderr.write(f"执行异常退出: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
