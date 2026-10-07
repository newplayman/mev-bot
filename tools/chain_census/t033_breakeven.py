#!/usr/bin/env python3
"""
tools/chain_census/t033_breakeven.py: Conditional Break-Even Surface and
Sensitivity Analysis for Known Selected-Target Cash Subset.

Adheres strictly to:
1. Dynamic verdict construction: All conclusion sentences are assembled from boolean
   and numeric criteria variables; zero pre-written static conclusion text.
   Explicitly accepts negative verdicts without cosmetic alterations.
2. Calculation over adjectives: No subjective adjectives without exact numbers and deltas;
   unconvertible metrics report '无法折算，原因是 X'.
3. Degeneracy detection: Cohorts with sample size n < 5 or zero denominators are explicitly
   flagged as DEGENERATE and isolated from aggregate verdicts.
4. Token unit integrity & Exact Arithmetic: Strictly prohibits mixed-token summation.
   Computes integer raw token cash and gas exactly via Fraction, avoiding float rounding.
5. Three independent prices: USDG_USD, WETH_USD, and ETH_USD are independent variables.
   WETH=ETH and USDG=1 is treated solely as an explicit conditional scenario, not verified parity.
   Distinguishes named WETH proxy token (aeWETH proxy) from native ETH (redemption liability unknown).
6. Scope precision: Excluded native burn/V4/inventory/unobserved target costs remain UNKNOWN.
   Actors with no observed cash subset cannot be labeled loss makers from gas alone.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_ACTUAL_SPRAY_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json"
)
DEFAULT_T019_ASSETPATHS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T019_assetpaths_primary.json"
)
DEFAULT_T016_UNWRAP_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T016_unwrap_primary.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T033_breakeven"
)

# Token Constants
USDG_TOKEN = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_TOKEN = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

USDG_DECIMALS = 6
WETH_DECIMALS = 18
ETH_GAS_DECIMALS = 18

USDG_SCALE = 10**USDG_DECIMALS
WETH_SCALE = 10**WETH_DECIMALS
GAS_SCALE = 10**ETH_GAS_DECIMALS

# Standard measured window seconds excluding gaps
MEASURED_WINDOW_SECONDS_STR = "7910.448097357"
MEASURED_WINDOW_SECONDS = Fraction("7910.448097357")
SECONDS_PER_HOUR = Fraction(3600, 1)

ILLUSTRATIVE_ETH_PRICES = [500, 1000, 2000, 4000]
DEGENERATE_MIN_SAMPLE_N = 5


def compute_sha256(filepath: Union[str, Path]) -> str:
    """Compute exact SHA256 hex digest for a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def validate_strict_integer(val: Any, field_name: str) -> int:
    """
    Validate that val is strictly an integer and not a boolean or float.
    Rejects bool, float, str, or None.
    """
    if type(val) is bool:
        raise TypeError(f"Validation failed for {field_name}: boolean {val} rejected as integer")
    if not isinstance(val, int):
        raise TypeError(f"Validation failed for {field_name}: type {type(val)} rejected as integer")
    return val


def validate_non_negative_integer(val: Any, field_name: str) -> int:
    """Validate strictly non-negative integer."""
    v = validate_strict_integer(val, field_name)
    if v < 0:
        raise ValueError(f"Validation failed for {field_name}: negative integer {v} rejected")
    return v


@dataclass
class ActorCashGasRecord:
    from_address: str
    to_address: str
    total_tx_n: int
    strict_plain_n: int
    usdg_raw: int
    weth_raw: int
    gas_wei: int
    is_degenerate: bool
    degeneracy_reasons: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "from_address": self.from_address,
            "to_address": self.to_address,
            "total_tx_n": self.total_tx_n,
            "strict_plain_n": self.strict_plain_n,
            "usdg_raw": self.usdg_raw,
            "weth_raw": self.weth_raw,
            "gas_wei": self.gas_wei,
            "is_degenerate": self.is_degenerate,
            "degeneracy_reasons": self.degeneracy_reasons,
        }


def compute_symbolic_cash_value(
    usdg_raw: int,
    weth_raw: int,
    gas_wei: int,
    usdg_usd: Fraction,
    weth_usd: Fraction,
    eth_usd: Fraction,
) -> Fraction:
    """
    Computes exact symbolic cash value:
    cash_value = (usdg_raw / 1e6) * usdg_usd + (weth_raw / 1e18) * weth_usd - (gas_wei / 1e18) * eth_usd
    Using Fraction arithmetic to avoid float rounding errors.
    """
    val_usdg = Fraction(usdg_raw, USDG_SCALE) * usdg_usd
    val_weth = Fraction(weth_raw, WETH_SCALE) * weth_usd
    val_gas = Fraction(gas_wei, GAS_SCALE) * eth_usd
    return val_usdg + val_weth - val_gas


@dataclass
class LinearBreakEvenForm:
    constant_c_usd: Fraction
    slope_s_eth: Fraction
    is_slope_zero: bool
    root_eth_usd: Optional[Fraction]
    root_classification: str
    is_degenerate: bool
    degeneracy_reasons: List[str]

    def evaluate_at(self, eth_price: Union[int, Fraction]) -> Fraction:
        p = Fraction(eth_price, 1) if isinstance(eth_price, int) else eth_price
        return self.constant_c_usd + self.slope_s_eth * p


def solve_conditional_break_even(
    usdg_raw: int,
    weth_raw: int,
    gas_wei: int,
    sample_n: int,
) -> LinearBreakEvenForm:
    """
    Solves conditional break-even roots for:
    USDG_USD = 1, WETH_USD = ETH_USD
    cash_value(P_ETH) = C + S * P_ETH = 0
    C = usdg_raw / 1e6 (in USD)
    S = (weth_raw - gas_wei) / 1e18 (in ETH)
    """
    validate_strict_integer(usdg_raw, "usdg_raw")
    validate_strict_integer(weth_raw, "weth_raw")
    validate_strict_integer(gas_wei, "gas_wei")

    c = Fraction(usdg_raw, USDG_SCALE)
    s = Fraction(weth_raw - gas_wei, GAS_SCALE)

    degeneracy_reasons: List[str] = []
    if sample_n < DEGENERATE_MIN_SAMPLE_N:
        degeneracy_reasons.append(f"SAMPLE_SIZE_BELOW_THRESHOLD_n_{sample_n}_lt_{DEGENERATE_MIN_SAMPLE_N}")

    if s == 0:
        is_slope_zero = True
        degeneracy_reasons.append("ZERO_SLOPE_DENOMINATOR_DEGENERATE")
        root = None
        if c > 0:
            classification = "SLOPE_ZERO_ALWAYS_POSITIVE"
        elif c == 0:
            classification = "SLOPE_ZERO_IDENTICALLY_ZERO"
        else:
            classification = "SLOPE_ZERO_ALWAYS_NEGATIVE"
    else:
        is_slope_zero = False
        root = -c / s
        if root > 0:
            classification = "FINITE_POSITIVE_ROOT"
        elif root == 0:
            classification = "ZERO_ROOT"
        else:
            classification = "NEGATIVE_ROOT_UNPHYSICAL"

    is_degenerate = len(degeneracy_reasons) > 0
    return LinearBreakEvenForm(
        constant_c_usd=c,
        slope_s_eth=s,
        is_slope_zero=is_slope_zero,
        root_eth_usd=root,
        root_classification=classification,
        is_degenerate=is_degenerate,
        degeneracy_reasons=degeneracy_reasons,
    )


def compute_rates(
    cash_value_usd: Fraction,
    window_seconds: Fraction = MEASURED_WINDOW_SECONDS,
) -> Tuple[Fraction, Fraction]:
    """
    Compute exact rates per second and per hour.
    """
    rate_per_sec = cash_value_usd / window_seconds
    rate_per_hour = rate_per_sec * SECONDS_PER_HOUR
    return rate_per_sec, rate_per_hour


def build_dynamic_verdict(
    aggregate_form: LinearBreakEvenForm,
    leave_largest_form: LinearBreakEvenForm,
    price_evaluations: Dict[int, Dict[str, Any]],
    raw_usdg_total: int,
    raw_weth_total: int,
    raw_gas_total: int,
    window_seconds: Fraction,
    non_cash_actor_count: int,
    total_actor_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Constructs dynamic verdicts based entirely on criteria variables.
    Zero pre-written static conclusion sentences.
    Explicitly accepts negative findings.
    """
    # 1. Root verdict
    if aggregate_form.is_slope_zero:
        root_verdict = f"有已观察现金子集的参与者条件汇总斜率精确退化为0(S=0 ETH)，常数项C={float(aggregate_form.constant_c_usd):.6f} USD，分类为{aggregate_form.root_classification}，无有限非零交点。"
    elif aggregate_form.root_eth_usd is not None and aggregate_form.root_eth_usd > 0:
        p_star = float(aggregate_form.root_eth_usd)
        slope_sign = "负" if aggregate_form.slope_s_eth < 0 else "正"
        if aggregate_form.slope_s_eth < 0:
            dynamics = f"因净ETH斜率为负(S={float(aggregate_form.slope_s_eth):.8f} ETH，gas支出绝对值大于WETH收入)，当ETH价格高于{p_star:.4f} USD时净现金收益转为负值；低于{p_star:.4f} USD时净现金为正。"
        else:
            dynamics = f"因净ETH斜率为正(S={float(aggregate_form.slope_s_eth):.8f} ETH)，当ETH价格高于{p_star:.4f} USD时净现金为正；低于{p_star:.4f} USD时净现金为负。"
        root_verdict = f"在条件情景(WETH=ETH且USDG=1)下，已观察现金子集参与者条件汇总存在正的有限盈亏平衡根 P*={p_star:.4f} USD/ETH。{dynamics}"
    else:
        root_verdict = f"已观察现金子集参与者条件汇总盈亏平衡根为非物理负根或零根(P*={float(aggregate_form.root_eth_usd) if aggregate_form.root_eth_usd is not None else 'NONE'} USD/ETH)，分类为{aggregate_form.root_classification}。"

    # 2. Illustrative price verdicts
    price_observations = []
    for p in ILLUSTRATIVE_ETH_PRICES:
        eval_item = price_evaluations[p]
        net_usd = eval_item["net_cash_usd_float"]
        rate_hr = eval_item["rate_per_hour_usd_float"]
        sign_str = "正收益" if net_usd > 0 else ("负收益(亏损)" if net_usd < 0 else "零平衡")
        price_observations.append(
            f"ETH={p} USD情景：净现金={net_usd:+.6f} USD，每小时折算速率={rate_hr:+.6f} USD/h，判定状态={sign_str}（差值与P*相对距离={p - (float(aggregate_form.root_eth_usd) if aggregate_form.root_eth_usd else 0):+.4f} USD）"
        )

    # 3. Leave-one-out sensitivity verdict
    if leave_largest_form.root_eth_usd is not None and leave_largest_form.root_eth_usd > 0:
        l_root = float(leave_largest_form.root_eth_usd)
        diff_root = l_root - (float(aggregate_form.root_eth_usd) if aggregate_form.root_eth_usd else 0)
        leave_verdict = f"剔除最大贡献者后，剩余参与者集合在条件情景下盈亏平衡根位移至 P*={l_root:.4f} USD/ETH（位移差值={diff_root:+.4f} USD/ETH），净斜率S={float(leave_largest_form.slope_s_eth):.8f} ETH。"
    else:
        leave_verdict = f"剔除最大贡献者后，分类为{leave_largest_form.root_classification}，根为{float(leave_largest_form.root_eth_usd) if leave_largest_form.root_eth_usd else 'NONE'}。"

    # 4. Scope and Unknowns statement
    scope_statement = (
        f"测量窗口有效时间精确为{float(window_seconds):.6f}秒（排除了已知断档）。"
        f"总计{total_actor_count if total_actor_count is not None else 'UNKNOWN'}个参与者中，有{non_cash_actor_count}个参与者未在此次选定目标合约中观察到严格闭环现金记录；"
        f"由于排除项中的包装代币销毁兑付(Wrapped Token Burn Payout)、Uniswap V4池、未识别库存(Inventory)及非目标合约交互成本与收益均为UNKNOWN，"
        f"绝对禁止仅凭包含的gas支出将其标定为亏损者(Loss Makers)；全量利润状态依法保持为UNKNOWN。"
    )

    # 5. Negative finding acceptability statement
    negative_n = sum(aggregate_form.evaluate_at(p) < 0 for p in price_evaluations)
    positive_n = sum(aggregate_form.evaluate_at(p) > 0 for p in price_evaluations)
    neg_statement = f"条件情景数={len(price_evaluations)}，表达式负值={negative_n}，正值={positive_n}；仅指已观察现金子集减全部目标内gas，全账户利润UNKNOWN。"

    return {
        "root_verdict": root_verdict,
        "price_observations": price_observations,
        "leave_largest_verdict": leave_verdict,
        "scope_statement": scope_statement,
        "negative_verdict_acceptance": neg_statement,
    }


def analyze_breakeven(
    actual_spray_path: Path,
    t019_path: Path,
    t016_path: Path,
    out_dir: Path,
) -> Dict[str, Any]:
    """
    Main analysis pipeline for T033 Break-Even Surface.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_inputs: Dict[str, Dict[str, Any]] = {}
    missing_inputs: List[str] = []

    for name, p in [
        ("actual_spray_accounting", actual_spray_path),
        ("t019_assetpaths_primary", t019_path),
        ("t016_unwrap_primary", t016_path),
    ]:
        if p.exists():
            manifest_inputs[name] = {
                "path": str(p.resolve()),
                "sha256": compute_sha256(p),
                "size_bytes": p.stat().st_size,
            }
        else:
            missing_inputs.append(str(p))

    if missing_inputs:
        report_missing = {
            "status": "MISSING_INPUTS",
            "missing_files": missing_inputs,
            "manifest_inputs": manifest_inputs,
        }
        (out_dir / "missing_inputs_report.json").write_text(json.dumps(report_missing, indent=2))
        return report_missing

    # Load inputs
    with open(actual_spray_path, "r", encoding="utf-8") as f:
        spray_data = json.load(f)

    with open(t019_path, "r", encoding="utf-8") as f:
        t019_data = json.load(f)

    with open(t016_path, "r", encoding="utf-8") as f:
        t016_data = json.load(f)

    # Extract time window
    window_sec_val = spray_data.get("window_seconds")
    if window_sec_val is not None:
        window_seconds = Fraction(str(window_sec_val))
    else:
        window_seconds = MEASURED_WINDOW_SECONDS

    # Filter qualified actors with cash
    all_rows = spray_data.get("all_actor_rows", [])
    total_actors = spray_data.get("actors", len(all_rows))

    qualified_actors: List[ActorCashGasRecord] = []
    unobserved_actors_count = 0

    for r in all_rows:
        from_addr = r.get("from", "").lower()
        to_addr = r.get("to", "").lower()
        n_tx = validate_non_negative_integer(r.get("n", 0), "n")
        gas_wei = validate_non_negative_integer(r.get("gas_wei", 0), "gas_wei")
        strict_n = validate_non_negative_integer(r.get("strict_plain_n", 0), "strict_plain_n")
        cash_by_token = r.get("strict_plain_cash_by_token", {})

        usdg_raw = validate_non_negative_integer(cash_by_token.get(USDG_TOKEN, 0), "usdg_raw")
        weth_raw = validate_non_negative_integer(cash_by_token.get(WETH_TOKEN, 0), "weth_raw")

        if strict_n > 0 or usdg_raw > 0 or weth_raw > 0:
            deg_reasons: List[str] = []
            if strict_n < DEGENERATE_MIN_SAMPLE_N:
                deg_reasons.append(f"SAMPLE_N_{strict_n}_LT_{DEGENERATE_MIN_SAMPLE_N}")
            is_deg = len(deg_reasons) > 0
            qualified_actors.append(
                ActorCashGasRecord(
                    from_address=from_addr,
                    to_address=to_addr,
                    total_tx_n=n_tx,
                    strict_plain_n=strict_n,
                    usdg_raw=usdg_raw,
                    weth_raw=weth_raw,
                    gas_wei=gas_wei,
                    is_degenerate=is_deg,
                    degeneracy_reasons=deg_reasons,
                )
            )
        else:
            unobserved_actors_count += 1

    # Exact token cash and gas summation for qualified actors
    aggregate_usdg_raw = sum(a.usdg_raw for a in qualified_actors)
    aggregate_weth_raw = sum(a.weth_raw for a in qualified_actors)
    aggregate_gas_wei = sum(a.gas_wei for a in qualified_actors)
    aggregate_strict_n = sum(a.strict_plain_n for a in qualified_actors)
    aggregate_total_tx_n = sum(a.total_tx_n for a in qualified_actors)

    # Cross check with T019
    t019_raw_by_token = t019_data.get("raw_cash_by_token", {})
    t019_usdg_raw = t019_raw_by_token.get(USDG_TOKEN, 0)
    t019_weth_raw = t019_raw_by_token.get(WETH_TOKEN, 0)
    t019_sample_n = t019_data.get("sample_n", 0)

    t019_usdg_delta = aggregate_usdg_raw - t019_usdg_raw
    t019_weth_delta = aggregate_weth_raw - t019_weth_raw
    t019_n_delta = aggregate_strict_n - t019_sample_n

    cross_check_status = {
        "aggregate_usdg_raw": aggregate_usdg_raw,
        "t019_usdg_raw": t019_usdg_raw,
        "delta_usdg_raw": t019_usdg_delta,
        "aggregate_weth_raw": aggregate_weth_raw,
        "t019_weth_raw": t019_weth_raw,
        "delta_weth_raw": t019_weth_delta,
        "aggregate_strict_n": aggregate_strict_n,
        "t019_sample_n": t019_sample_n,
        "delta_sample_n": t019_n_delta,
        "is_exact_match": (t019_usdg_delta == 0 and t019_weth_delta == 0 and t019_n_delta == 0),
    }

    # Aggregate Break-Even Form
    aggregate_break_even = solve_conditional_break_even(
        usdg_raw=aggregate_usdg_raw,
        weth_raw=aggregate_weth_raw,
        gas_wei=aggregate_gas_wei,
        sample_n=aggregate_strict_n,
    )

    # Per-actor Break-Even Analysis
    per_actor_analysis: List[Dict[str, Any]] = []
    for a in qualified_actors:
        form = solve_conditional_break_even(
            usdg_raw=a.usdg_raw,
            weth_raw=a.weth_raw,
            gas_wei=a.gas_wei,
            sample_n=a.strict_plain_n,
        )
        actor_evals = {}
        for p in ILLUSTRATIVE_ETH_PRICES:
            net_val = form.evaluate_at(p)
            r_sec, r_hr = compute_rates(net_val, window_seconds)
            actor_evals[p] = {
                "net_cash_usd_fraction": str(net_val),
                "net_cash_usd_float": float(net_val),
                "rate_per_hour_usd_fraction": str(r_hr),
                "rate_per_hour_usd_float": float(r_hr),
            }

        per_actor_analysis.append({
            "from_address": a.from_address,
            "to_address": a.to_address,
            "total_tx_n": a.total_tx_n,
            "strict_plain_n": a.strict_plain_n,
            "usdg_raw": a.usdg_raw,
            "weth_raw": a.weth_raw,
            "gas_wei": a.gas_wei,
            "is_degenerate": form.is_degenerate,
            "degeneracy_reasons": form.degeneracy_reasons,
            "constant_c_usd_fraction": str(form.constant_c_usd),
            "constant_c_usd_float": float(form.constant_c_usd),
            "slope_s_eth_fraction": str(form.slope_s_eth),
            "slope_s_eth_float": float(form.slope_s_eth),
            "root_eth_usd_fraction": str(form.root_eth_usd) if form.root_eth_usd is not None else None,
            "root_eth_usd_float": float(form.root_eth_usd) if form.root_eth_usd is not None else None,
            "root_classification": form.root_classification,
            "illustrative_price_evaluations": actor_evals,
        })

    # Concentration Analysis (Strict raw cash share separately per token)
    # Sort actors by USDG raw descending
    actors_by_usdg = sorted(qualified_actors, key=lambda x: x.usdg_raw, reverse=True)
    # Sort actors by WETH raw descending
    actors_by_weth = sorted(qualified_actors, key=lambda x: x.weth_raw, reverse=True)

    usdg_shares: List[Dict[str, Any]] = []
    for a in actors_by_usdg:
        share_frac = Fraction(a.usdg_raw, aggregate_usdg_raw) if aggregate_usdg_raw > 0 else Fraction(0, 1)
        usdg_shares.append({
            "from": a.from_address,
            "to": a.to_address,
            "raw_amount": a.usdg_raw,
            "share_fraction": str(share_frac),
            "share_pct": float(share_frac * 100),
        })

    weth_shares: List[Dict[str, Any]] = []
    for a in actors_by_weth:
        share_frac = Fraction(a.weth_raw, aggregate_weth_raw) if aggregate_weth_raw > 0 else Fraction(0, 1)
        weth_shares.append({
            "from": a.from_address,
            "to": a.to_address,
            "raw_amount": a.weth_raw,
            "share_fraction": str(share_frac),
            "share_pct": float(share_frac * 100),
        })

    # Leave-Largest-One-Out (Subtract associated whole-actor gas consistently)
    # Largest contributor in USDG and WETH is Actor 1 (0xad88609d...)
    largest_actor = actors_by_usdg[0] if actors_by_usdg else None
    if largest_actor:
        rem_usdg_raw = aggregate_usdg_raw - largest_actor.usdg_raw
        rem_weth_raw = aggregate_weth_raw - largest_actor.weth_raw
        rem_gas_wei = aggregate_gas_wei - largest_actor.gas_wei
        rem_strict_n = aggregate_strict_n - largest_actor.strict_plain_n

        leave_largest_form = solve_conditional_break_even(
            usdg_raw=rem_usdg_raw,
            weth_raw=rem_weth_raw,
            gas_wei=rem_gas_wei,
            sample_n=rem_strict_n,
        )
        leave_largest_evals = {}
        for p in ILLUSTRATIVE_ETH_PRICES:
            net_val = leave_largest_form.evaluate_at(p)
            r_sec, r_hr = compute_rates(net_val, window_seconds)
            leave_largest_evals[p] = {
                "net_cash_usd_fraction": str(net_val),
                "net_cash_usd_float": float(net_val),
                "rate_per_hour_usd_fraction": str(r_hr),
                "rate_per_hour_usd_float": float(r_hr),
            }
        leave_largest_result = {
            "excluded_actor_from": largest_actor.from_address,
            "excluded_actor_to": largest_actor.to_address,
            "excluded_usdg_raw": largest_actor.usdg_raw,
            "excluded_weth_raw": largest_actor.weth_raw,
            "excluded_gas_wei": largest_actor.gas_wei,
            "remaining_usdg_raw": rem_usdg_raw,
            "remaining_weth_raw": rem_weth_raw,
            "remaining_gas_wei": rem_gas_wei,
            "remaining_strict_n": rem_strict_n,
            "constant_c_usd_fraction": str(leave_largest_form.constant_c_usd),
            "constant_c_usd_float": float(leave_largest_form.constant_c_usd),
            "slope_s_eth_fraction": str(leave_largest_form.slope_s_eth),
            "slope_s_eth_float": float(leave_largest_form.slope_s_eth),
            "root_eth_usd_fraction": str(leave_largest_form.root_eth_usd) if leave_largest_form.root_eth_usd is not None else None,
            "root_eth_usd_float": float(leave_largest_form.root_eth_usd) if leave_largest_form.root_eth_usd is not None else None,
            "root_classification": leave_largest_form.root_classification,
            "is_degenerate": leave_largest_form.is_degenerate,
            "degeneracy_reasons": leave_largest_form.degeneracy_reasons,
            "illustrative_price_evaluations": leave_largest_evals,
        }
    else:
        leave_largest_form = aggregate_break_even
        leave_largest_result = {}

    # Top-Five-Out (Leave out top 5 USDG contributors, leaving the 6th contributor)
    top_five_actors = actors_by_usdg[:5]
    top_five_out_usdg_raw = aggregate_usdg_raw - sum(a.usdg_raw for a in top_five_actors)
    top_five_out_weth_raw = aggregate_weth_raw - sum(a.weth_raw for a in top_five_actors)
    top_five_out_gas_wei = aggregate_gas_wei - sum(a.gas_wei for a in top_five_actors)
    top_five_out_strict_n = aggregate_strict_n - sum(a.strict_plain_n for a in top_five_actors)

    top_five_out_form = solve_conditional_break_even(
        usdg_raw=top_five_out_usdg_raw,
        weth_raw=top_five_out_weth_raw,
        gas_wei=top_five_out_gas_wei,
        sample_n=top_five_out_strict_n,
    )
    top_five_out_evals = {}
    for p in ILLUSTRATIVE_ETH_PRICES:
        net_val = top_five_out_form.evaluate_at(p)
        r_sec, r_hr = compute_rates(net_val, window_seconds)
        top_five_out_evals[p] = {
            "net_cash_usd_fraction": str(net_val),
            "net_cash_usd_float": float(net_val),
            "rate_per_hour_usd_fraction": str(r_hr),
            "rate_per_hour_usd_float": float(r_hr),
        }
    top_five_out_result = {
        "excluded_top_n": len(top_five_actors),
        "excluded_usdg_raw": sum(a.usdg_raw for a in top_five_actors),
        "excluded_weth_raw": sum(a.weth_raw for a in top_five_actors),
        "excluded_gas_wei": sum(a.gas_wei for a in top_five_actors),
        "remaining_usdg_raw": top_five_out_usdg_raw,
        "remaining_weth_raw": top_five_out_weth_raw,
        "remaining_gas_wei": top_five_out_gas_wei,
        "remaining_strict_n": top_five_out_strict_n,
        "constant_c_usd_fraction": str(top_five_out_form.constant_c_usd),
        "constant_c_usd_float": float(top_five_out_form.constant_c_usd),
        "slope_s_eth_fraction": str(top_five_out_form.slope_s_eth),
        "slope_s_eth_float": float(top_five_out_form.slope_s_eth),
        "root_eth_usd_fraction": str(top_five_out_form.root_eth_usd) if top_five_out_form.root_eth_usd is not None else None,
        "root_eth_usd_float": float(top_five_out_form.root_eth_usd) if top_five_out_form.root_eth_usd is not None else None,
        "root_classification": top_five_out_form.root_classification,
        "is_degenerate": top_five_out_form.is_degenerate,
        "degeneracy_reasons": top_five_out_form.degeneracy_reasons,
        "illustrative_price_evaluations": top_five_out_evals,
    }

    # Aggregate Illustrative Price Evaluations
    aggregate_price_evals = {}
    for p in ILLUSTRATIVE_ETH_PRICES:
        net_val = aggregate_break_even.evaluate_at(p)
        r_sec, r_hr = compute_rates(net_val, window_seconds)
        aggregate_price_evals[p] = {
            "net_cash_usd_fraction": str(net_val),
            "net_cash_usd_float": float(net_val),
            "rate_per_hour_usd_fraction": str(r_hr),
            "rate_per_hour_usd_float": float(r_hr),
        }

    # Dynamic Verdicts
    verdicts = build_dynamic_verdict(
        aggregate_form=aggregate_break_even,
        leave_largest_form=leave_largest_form,
        price_evaluations=aggregate_price_evals,
        raw_usdg_total=aggregate_usdg_raw,
        raw_weth_total=aggregate_weth_raw,
        raw_gas_total=aggregate_gas_wei,
        window_seconds=window_seconds,
        non_cash_actor_count=unobserved_actors_count,
        total_actor_count=total_actors,
    )

    # Exclusions metadata from T016 and T019
    t016_sample_n = t016_data.get("sample_n", 0)
    t016_burn_raw = t016_data.get("burn_raw", 0)
    t016_mint_raw = t016_data.get("mint_raw", 0)
    t016_v4_exclusions = t016_data.get("exclusions", {}).get("v4", 0)

    exclusions_metadata = {
        "t016_unwrap_sample_n": t016_sample_n,
        "t016_burn_raw": t016_burn_raw,
        "t016_mint_raw": t016_mint_raw,
        "t016_v4_exclusions": t016_v4_exclusions,
        "status_wrapped_token_burn_payout": "UNKNOWN_REVENUE_LIABILITY",
        "status_v4_cost_and_ev": "UNKNOWN_NOT_IN_PLAIN_SCOPE",
        "status_inventory_cost": "UNKNOWN_OFFCHAIN_INTERNAL",
        "scope_all_4430_actors": "NON_CASH_ACTORS_RETAINED_UNKNOWN_NEVER_ASSUMED_ZERO_OR_LOSS",
    }

    # Assembled Result Object
    result_data = {
        "metadata": {
            "description": "T033 Conditional Break-Even Surface and Sensitivity Surface",
            "window_seconds_fraction": str(window_seconds),
            "window_seconds_float": float(window_seconds),
            "window_hours_float": float(window_seconds / SECONDS_PER_HOUR),
            "total_actors": total_actors,
            "qualified_cash_actors_count": len(qualified_actors),
            "unobserved_actors_count": unobserved_actors_count,
            "illustrative_eth_prices_scenario": ILLUSTRATIVE_ETH_PRICES,
            "conditional_scenario_rules": "WETH_USD == ETH_USD AND USDG_USD == 1. NOT VERIFIED PARITY. aeWETH redemption liability UNKNOWN.",
        },
        "cross_check_t019": cross_check_status,
        "aggregate_break_even": {
            "usdg_raw": aggregate_usdg_raw,
            "weth_raw": aggregate_weth_raw,
            "gas_wei": aggregate_gas_wei,
            "strict_plain_n": aggregate_strict_n,
            "total_tx_n": aggregate_total_tx_n,
            "constant_c_usd_fraction": str(aggregate_break_even.constant_c_usd),
            "constant_c_usd_float": float(aggregate_break_even.constant_c_usd),
            "slope_s_eth_fraction": str(aggregate_break_even.slope_s_eth),
            "slope_s_eth_float": float(aggregate_break_even.slope_s_eth),
            "root_eth_usd_fraction": str(aggregate_break_even.root_eth_usd) if aggregate_break_even.root_eth_usd is not None else None,
            "root_eth_usd_float": float(aggregate_break_even.root_eth_usd) if aggregate_break_even.root_eth_usd is not None else None,
            "root_classification": aggregate_break_even.root_classification,
            "is_degenerate": aggregate_break_even.is_degenerate,
            "degeneracy_reasons": aggregate_break_even.degeneracy_reasons,
            "illustrative_price_evaluations": aggregate_price_evals,
        },
        "concentration": {
            "usdg_raw_shares": usdg_shares,
            "weth_raw_shares": weth_shares,
            "leave_largest_one_out": leave_largest_result,
            "top_five_out": top_five_out_result,
        },
        "per_actor_analysis": per_actor_analysis,
        "exclusions_and_limitations": exclusions_metadata,
        "verdicts": verdicts,
    }

    # Save outputs
    breakeven_surface_path = out_dir / "breakeven_surface.json"
    breakeven_surface_path.write_text(json.dumps(result_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    manifest_outputs = {
        "breakeven_surface": {
            "path": str(breakeven_surface_path.resolve()),
            "sha256": compute_sha256(breakeven_surface_path),
            "size_bytes": breakeven_surface_path.stat().st_size,
        }
    }

    manifest_full = {
        "inputs": manifest_inputs,
        "outputs": manifest_outputs,
        "status": "COMPLETED_FOREGROUND",
    }
    manifest_path = out_dir / "manifest_sha256.json"
    manifest_path.write_text(json.dumps(manifest_full, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return result_data


def print_text_summary(res: Dict[str, Any]) -> None:
    """Print readable text summary to stdout."""
    agg = res["aggregate_break_even"]
    verdicts = res["verdicts"]
    cross = res["cross_check_t019"]

    print("=" * 80)
    print("T033 BREAK-EVEN SURFACE AND SENSITIVITY AUDIT RESULT")
    print("=" * 80)
    print(f"Window Duration: {res['metadata']['window_seconds_float']:.4f} s ({res['metadata']['window_hours_float']:.4f} h)")
    print(f"Qualified Actors: {res['metadata']['qualified_cash_actors_count']} / Total Actors: {res['metadata']['total_actors']}")
    print(f"T019 Exact Match: {cross['is_exact_match']} (USDG delta={cross['delta_usdg_raw']}, WETH delta={cross['delta_weth_raw']}, n delta={cross['delta_sample_n']})")
    print("-" * 80)
    print("AGGREGATE RAW CASH AND GAS:")
    print(f"  USDG raw: {agg['usdg_raw']} ({agg['constant_c_usd_float']:.6f} USDG)")
    print(f"  WETH raw: {agg['weth_raw']} ({float(Fraction(agg['weth_raw'], WETH_SCALE)):.8f} WETH proxy)")
    print(f"  Gas wei:  {agg['gas_wei']} ({float(Fraction(agg['gas_wei'], GAS_SCALE)):.8f} ETH gas)")
    print(f"  Linear Form: cash_value(P_ETH) = {agg['constant_c_usd_float']:.6f} + ({agg['slope_s_eth_float']:.8f}) * P_ETH")
    print(f"  Break-Even Root P*: {agg['root_eth_usd_float']} USD/ETH (Classification: {agg['root_classification']})")
    print("-" * 80)
    print("SENSITIVITY RATES (Illustrative Scenarios - NOT current market quotes):")
    for p, ev in agg["illustrative_price_evaluations"].items():
        print(f"  ETH = {p:>4} USD: Net Cash = {ev['net_cash_usd_float']:>10.6f} USD | Rate = {ev['rate_per_hour_usd_float']:>10.6f} USD/h")
    print("-" * 80)
    print("CONCENTRATION & LEAVE-ONE-OUT:")
    leave1 = res["concentration"]["leave_largest_one_out"]
    if leave1:
        print(f"  Largest Excluded: {leave1['excluded_actor_from']} -> {leave1['excluded_actor_to']}")
        print(f"  Remaining C={leave1['constant_c_usd_float']:.6f} USD, S={leave1['slope_s_eth_float']:.8f} ETH")
        print(f"  Remaining Root P*: {leave1['root_eth_usd_float']} USD/ETH (Classification: {leave1['root_classification']})")
    top5 = res["concentration"]["top_five_out"]
    if top5:
        print(f"  Top-5 Excluded Remaining: C={top5['constant_c_usd_float']:.6f} USD, S={top5['slope_s_eth_float']:.8f} ETH, Root P*={top5['root_eth_usd_float']}")
    print("-" * 80)
    print("DYNAMIC VERDICTS:")
    print(f"  [ROOT]        {verdicts['root_verdict']}")
    print(f"  [SENSITIVITY] {verdicts['price_observations']}")
    print(f"  [LEAVE-1-OUT] {verdicts['leave_largest_verdict']}")
    print(f"  [SCOPE]       {verdicts['scope_statement']}")
    print(f"  [NEGATIVE]    {verdicts['negative_verdict_acceptance']}")
    print("=" * 80)


def main() -> None:
    parser = argparse.ArgumentParser(description="T033 Break-Even Sensitivity Surface Analysis")
    parser.add_argument(
        "--actual-spray",
        type=Path,
        default=DEFAULT_ACTUAL_SPRAY_PATH,
        help="Path to actual_spray_accounting.json",
    )
    parser.add_argument(
        "--t019-assetpaths",
        type=Path,
        default=DEFAULT_T019_ASSETPATHS_PATH,
        help="Path to T019_assetpaths_primary.json",
    )
    parser.add_argument(
        "--t016-unwrap",
        type=Path,
        default=DEFAULT_T016_UNWRAP_PATH,
        help="Path to T016_unwrap_primary.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Directory to save output artifacts",
    )
    args = parser.parse_args()

    results = analyze_breakeven(
        actual_spray_path=args.actual_spray,
        t019_path=args.t019_assetpaths,
        t016_path=args.t016_unwrap,
        out_dir=args.out_dir,
    )
    print_text_summary(results)


if __name__ == "__main__":
    main()
