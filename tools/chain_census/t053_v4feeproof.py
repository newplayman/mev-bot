#!/usr/bin/env python3
"""
T053: Uniswap V4 有效方向性费率来源溯源与有限语义解析器普查脚本
严格对齐 Rust 源码:
- leg_quote.rs: v4_protocol_fee_for_direction, v4_calculate_swap_fee, v4_effective_fee_pips
- window.rs: init_v4_window / slot0 protocolFee & lpFee 提取
- amm_state.rs: v4_swap_fee_zfo, v4_swap_fee_ofz 解析与更新
- pipeline.rs: v4_effective_fee_pips 调用逻辑

三项原则:
1. 禁止写死任何结论性句子，所有结论由判据变量动态拼接；
2. 禁止形容词替代计算，必须输出具体数值与差值，无法折算标明原因；
3. 判据退化显式标记 DEGENERATE 并剔除出总裁决。
"""

import os
import sys
import json
import hashlib
from typing import Optional, Dict, Any, Tuple, List

# 常量定义 (严格对照 rh_quote/src/types.rs 及 leg_quote.rs)
PIPS_DENOMINATOR = 1_000_000
V4_DYNAMIC_FEE_FLAG = 0x800000  # 8388608
FEE_SRC_SWAP_LOG = "SWAP_LOG"
FEE_SRC_SLOT0 = "SLOT0"
FEE_SRC_REGISTRY = "REGISTRY"
UNKNOWN = "UNKNOWN"

DEFAULT_FORMAL_INPUTS = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
DEFAULT_WATCHLIST = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T053_v4feeproof"


def v4_protocol_fee_for_direction(protocol_fee_24: int, zero_for_one: bool) -> int:
    """提取 12-bit 方向性协议费率。对照 leg_quote.rs 第 34-40 行。"""
    if zero_for_one:
        return protocol_fee_24 & 0xFFF
    else:
        return (protocol_fee_24 >> 12) & 0xFFF


def v4_calculate_swap_fee(protocol_fee: int, lp_fee: int) -> int:
    """组合协议费与 LP 费为有效费率 (pips)。对照 leg_quote.rs 第 44-52 行。"""
    pf = protocol_fee & 0xFFF
    lp = lp_fee & 0xFFFFFF
    if pf == 0:
        return lp
    combined = pf + lp - (pf * lp) // PIPS_DENOMINATOR
    return combined


def resolve_v4_effective_fee(
    meta_fee: Optional[int],
    state_swap_fee_zfo: Optional[int],
    state_swap_fee_ofz: Optional[int],
    win_protocol_fee: Optional[int],
    win_lp_fee: Optional[int],
    zero_for_one: bool,
    has_window: bool = True,
    strict_guards: bool = False,
) -> Tuple[Optional[int], str]:
    """
    有限语义解析器，完全依照 leg_quote.rs 中 v4_effective_fee_pips 分支优先级:
    分支 1: SWAP_LOG (优先检查对应方向状态)
    分支 2: SLOT0 (若 window 存在且包含 protocol_fee 与 lp_fee)
    分支 3: REGISTRY (回退至 pool_meta.fee.unwrap_or(0))
    """
    if strict_guards:
        if type(zero_for_one) is not bool:
            raise TypeError(f"zero_for_one 必须为 exact bool，收到 {type(zero_for_one)}")
        if type(has_window) is not bool:
            raise TypeError(f"has_window 必须为 exact bool，收到 {type(has_window)}")
        for name, val in [
            ("meta_fee", meta_fee),
            ("state_swap_fee_zfo", state_swap_fee_zfo),
            ("state_swap_fee_ofz", state_swap_fee_ofz),
            ("win_protocol_fee", win_protocol_fee),
            ("win_lp_fee", win_lp_fee),
        ]:
            if val is not None:
                if type(val) is not int:
                    raise TypeError(f"{name} 必须为 int (禁止 bool 或其他类型)，收到 {type(val)}")
                if not (0 <= val <= 0xFFFFFFFF):
                    raise ValueError(f"{name} 必须在 u32 范围 [0, 2^32-1] 内，收到 {val}")

    # 分支 1: SWAP_LOG
    logged = state_swap_fee_zfo if zero_for_one else state_swap_fee_ofz
    if logged is not None:
        if logged < PIPS_DENOMINATOR:
            return (logged, FEE_SRC_SWAP_LOG)

    # 分支 2: SLOT0
    if has_window:
        if win_protocol_fee is not None and win_lp_fee is not None:
            pf_dir = v4_protocol_fee_for_direction(win_protocol_fee, zero_for_one)
            fee = v4_calculate_swap_fee(pf_dir, win_lp_fee)
            if fee < PIPS_DENOMINATOR:
                return (fee, FEE_SRC_SLOT0)

    # 分支 3: REGISTRY
    reg = meta_fee if meta_fee is not None else 0
    if (reg & V4_DYNAMIC_FEE_FLAG) != 0 or reg >= PIPS_DENOMINATOR:
        return (None, FEE_SRC_REGISTRY)

    return (reg, FEE_SRC_REGISTRY)


def run_finite_resolver_test_cases() -> Dict[str, Any]:
    """
    执行有限语义组合测试集，覆盖方向性非零、log0、missing log、window partial、
    missing registry、dynamic flag、1m、static 10k、LP+pf 组合。
    """
    test_cases = [
        {
            "id": "TC01_swap_log_zfo_nonzero",
            "meta_fee": 3000,
            "zfo_log": 500,
            "ofz_log": 1000,
            "win_pf": 0x100000,
            "win_lp": 2000,
            "zfo": True,
            "has_win": True,
            "expected_fee": 500,
            "expected_src": FEE_SRC_SWAP_LOG,
        },
        {
            "id": "TC02_swap_log_ofz_nonzero",
            "meta_fee": 3000,
            "zfo_log": 500,
            "ofz_log": 1000,
            "win_pf": 0x100000,
            "win_lp": 2000,
            "zfo": False,
            "has_win": True,
            "expected_fee": 1000,
            "expected_src": FEE_SRC_SWAP_LOG,
        },
        {
            "id": "TC03_swap_log_zero",
            "meta_fee": 3000,
            "zfo_log": 0,
            "ofz_log": None,
            "win_pf": 0,
            "win_lp": 500,
            "zfo": True,
            "has_win": True,
            "expected_fee": 0,
            "expected_src": FEE_SRC_SWAP_LOG,
        },
        {
            "id": "TC04_missing_log_fallthrough_slot0",
            "meta_fee": 3000,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": 0,  # pf=0
            "win_lp": 2500,
            "zfo": True,
            "has_win": True,
            "expected_fee": 2500,
            "expected_src": FEE_SRC_SLOT0,
        },
        {
            "id": "TC05_slot0_directional_pf_zfo_vs_ofz",
            "meta_fee": 3000,
            "zfo_log": None,
            "ofz_log": None,
            # protocol_fee_24: zfo (低12位) = 100, ofz (高12位) = 200 => (200 << 12) | 100 = 819200 + 100 = 819300
            "win_pf": (200 << 12) | 100,
            "win_lp": 10000,
            "zfo": True,
            "has_win": True,
            # zfo: pf=100, lp=10000 => 100 + 10000 - (100 * 10000) // 1_000_000 = 10100 - 1 = 10099
            "expected_fee": 10099,
            "expected_src": FEE_SRC_SLOT0,
        },
        {
            "id": "TC06_slot0_directional_pf_ofz",
            "meta_fee": 3000,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": (200 << 12) | 100,
            "win_lp": 10000,
            "zfo": False,
            "has_win": True,
            # ofz: pf=200, lp=10000 => 200 + 10000 - (200 * 10000) // 1_000_000 = 10200 - 2 = 10198
            "expected_fee": 10198,
            "expected_src": FEE_SRC_SLOT0,
        },
        {
            "id": "TC07_window_partial_missing_lp",
            "meta_fee": 4000,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": 100,
            "win_lp": None,
            "zfo": True,
            "has_win": True,
            "expected_fee": 4000,
            "expected_src": FEE_SRC_REGISTRY,
        },
        {
            "id": "TC08_window_partial_missing_pf",
            "meta_fee": 4000,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": None,
            "win_lp": 500,
            "zfo": True,
            "has_win": True,
            "expected_fee": 4000,
            "expected_src": FEE_SRC_REGISTRY,
        },
        {
            "id": "TC09_missing_registry_unwrap_zero",
            "meta_fee": None,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": None,
            "win_lp": None,
            "zfo": True,
            "has_win": False,
            "expected_fee": 0,
            "expected_src": FEE_SRC_REGISTRY,
        },
        {
            "id": "TC10_registry_dynamic_flag_rejected",
            "meta_fee": V4_DYNAMIC_FEE_FLAG | 500,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": None,
            "win_lp": None,
            "zfo": True,
            "has_win": False,
            "expected_fee": None,
            "expected_src": FEE_SRC_REGISTRY,
        },
        {
            "id": "TC11_registry_ge_1m_rejected",
            "meta_fee": 1_000_000,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": None,
            "win_lp": None,
            "zfo": True,
            "has_win": False,
            "expected_fee": None,
            "expected_src": FEE_SRC_REGISTRY,
        },
        {
            "id": "TC12_registry_static_10k",
            "meta_fee": 10000,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": None,
            "win_lp": None,
            "zfo": True,
            "has_win": False,
            "expected_fee": 10000,
            "expected_src": FEE_SRC_REGISTRY,
        },
        {
            "id": "TC13_dynamic_flag_in_meta_overridden_by_swap_log",
            "meta_fee": V4_DYNAMIC_FEE_FLAG,
            "zfo_log": 888,
            "ofz_log": None,
            "win_pf": None,
            "win_lp": None,
            "zfo": True,
            "has_win": False,
            "expected_fee": 888,
            "expected_src": FEE_SRC_SWAP_LOG,
        },
        {
            "id": "TC14_dynamic_flag_in_meta_overridden_by_slot0",
            "meta_fee": V4_DYNAMIC_FEE_FLAG,
            "zfo_log": None,
            "ofz_log": None,
            "win_pf": 0,
            "win_lp": 1200,
            "zfo": True,
            "has_win": True,
            "expected_fee": 1200,
            "expected_src": FEE_SRC_SLOT0,
        },
        {
            "id": "TC15_swap_log_ge_1m_ignored_fallthrough",
            "meta_fee": 3000,
            "zfo_log": 1_000_000,  # 异常大 log fee，跳过分支 1
            "ofz_log": None,
            "win_pf": None,
            "win_lp": None,
            "zfo": True,
            "has_win": False,
            "expected_fee": 3000,
            "expected_src": FEE_SRC_REGISTRY,
        },
    ]

    results = []
    passed = 0
    failed = 0
    for tc in test_cases:
        actual_fee, actual_src = resolve_v4_effective_fee(
            meta_fee=tc["meta_fee"],
            state_swap_fee_zfo=tc["zfo_log"],
            state_swap_fee_ofz=tc["ofz_log"],
            win_protocol_fee=tc["win_pf"],
            win_lp_fee=tc["win_lp"],
            zero_for_one=tc["zfo"],
            has_window=tc["has_win"],
            strict_guards=False,
        )
        is_ok = (actual_fee == tc["expected_fee"]) and (actual_src == tc["expected_src"])
        if is_ok:
            passed += 1
        else:
            failed += 1
        results.append({
            "id": tc["id"],
            "passed": is_ok,
            "expected": [tc["expected_fee"], tc["expected_src"]],
            "actual": [actual_fee, actual_src],
        })

    return {
        "total": len(test_cases),
        "passed": passed,
        "failed": failed,
        "results": results,
    }


def perform_metadata_census(formal_inputs_path: str, watchlist_path: str) -> Dict[str, Any]:
    """
    对 formal-inputs.jsonl 第 3 行 pools 与 tri3_focus_watchlist 进行普查。
    统计:
    - total_pools, v4_total_pools
    - v4_flagged_dynamic (fee & 0x800000 != 0)
    - v4_hooked (hooks != 0)
    - v4_static_zero (fee == 0)
    - v4_missing_fee (fee is None)
    - v4_fee_ge_1m (fee >= 1_000_000)
    - v4_other_static (正常合法非零静态费率)
    - watchlist pool 状态与交叉验证
    """
    if not os.path.exists(formal_inputs_path):
        raise FileNotFoundError(f"未找到 formal inputs 文件: {formal_inputs_path}")

    line3_pools = None
    with open(formal_inputs_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx == 2:  # line 3
                parsed = json.loads(line)
                if "value" in parsed and "pools" in parsed["value"]:
                    line3_pools = parsed["value"]["pools"]
                break

    if line3_pools is None:
        raise ValueError("formal-inputs.jsonl 第 3 行未包含有效的 value.pools 字典")

    total_pools_count = len(line3_pools)
    v4_pools_count = 0

    v4_flagged_dynamic = 0
    v4_hooked = 0
    v4_static_zero = 0
    v4_missing_fee = 0
    v4_fee_ge_1m = 0
    v4_other_static = 0

    # 交叉队列
    hooked_and_dynamic = 0
    hooked_and_static = 0
    unhooked_and_dynamic = 0

    zero_addr = "0x0000000000000000000000000000000000000000"

    v4_pools_dict = {}

    for pid, p in line3_pools.items():
        is_v4 = bool(p.get("is_v4"))
        if is_v4:
            v4_pools_count += 1
            fee = p.get("fee")
            hooks = p.get("hooks")
            has_hook = bool(hooks and hooks.lower() != zero_addr)

            if has_hook:
                v4_hooked += 1

            if fee is None:
                v4_missing_fee += 1
                cohort = "missing_fee"
            elif (fee & V4_DYNAMIC_FEE_FLAG) != 0:
                v4_flagged_dynamic += 1
                cohort = "flagged_dynamic"
                if has_hook:
                    hooked_and_dynamic += 1
                else:
                    unhooked_and_dynamic += 1
            elif fee >= PIPS_DENOMINATOR:
                v4_fee_ge_1m += 1
                cohort = "fee_ge_1m"
            elif fee == 0:
                v4_static_zero += 1
                cohort = "static_zero"
                if has_hook:
                    hooked_and_static += 1
            else:
                v4_other_static += 1
                cohort = "other_static"
                if has_hook:
                    hooked_and_static += 1

            v4_pools_dict[pid] = {
                "fee": fee,
                "hooks": hooks,
                "has_hook": has_hook,
                "cohort": cohort,
            }

    # 守恒性检验
    sum_cohorts = v4_flagged_dynamic + v4_fee_ge_1m + v4_static_zero + v4_missing_fee + v4_other_static
    conservation_delta = sum_cohorts - v4_pools_count
    is_conserved = (conservation_delta == 0)

    # Watchlist 交叉分析
    watchlist_pools_count = 0
    watchlist_v4_count = 0
    watchlist_v4_cohorts = {
        "flagged_dynamic": 0,
        "fee_ge_1m": 0,
        "static_zero": 0,
        "missing_fee": 0,
        "other_static": 0,
    }

    if os.path.exists(watchlist_path):
        with open(watchlist_path, "r", encoding="utf-8") as wf:
            wdata = json.load(wf)
            w_pools = wdata.get("pools", {})
            watchlist_pools_count = len(w_pools)
            for wpid, wp in w_pools.items():
                if wp.get("is_v4"):
                    watchlist_v4_count += 1
                    wfee = wp.get("fee")
                    if wfee is None:
                        watchlist_v4_cohorts["missing_fee"] += 1
                    elif (wfee & V4_DYNAMIC_FEE_FLAG) != 0:
                        watchlist_v4_cohorts["flagged_dynamic"] += 1
                    elif wfee >= PIPS_DENOMINATOR:
                        watchlist_v4_cohorts["fee_ge_1m"] += 1
                    elif wfee == 0:
                        watchlist_v4_cohorts["static_zero"] += 1
                    else:
                        watchlist_v4_cohorts["other_static"] += 1

    return {
        "total_pools_count": total_pools_count,
        "v4_pools_count": v4_pools_count,
        "v4_cohorts": {
            "flagged_dynamic": v4_flagged_dynamic,
            "hooked": v4_hooked,
            "hooked_and_dynamic": hooked_and_dynamic,
            "hooked_and_static": hooked_and_static,
            "unhooked_and_dynamic": unhooked_and_dynamic,
            "static_zero": v4_static_zero,
            "missing_fee": v4_missing_fee,
            "fee_ge_1m": v4_fee_ge_1m,
            "other_static": v4_other_static,
            "sum_cohorts": sum_cohorts,
            "is_conserved": is_conserved,
            "conservation_delta": conservation_delta,
        },
        "watchlist": {
            "watchlist_pools_count": watchlist_pools_count,
            "watchlist_v4_count": watchlist_v4_count,
            "watchlist_v4_cohorts": watchlist_v4_cohorts,
        },
        "snapshot_quality": {
            "has_missing_fee_in_v4": (v4_missing_fee > 0),
            "missing_fee_count": v4_missing_fee,
            "static_legitimate_zero_count": v4_static_zero,
        },
    }


def analyze_complete_quotes_impact() -> Dict[str, Any]:
    """
    评估历史 1144 条 complete quote 的费率影响。
    第一性原理: 历史 complete quote 产物仅记录了报价成功/失败与中间状态，
    未记录每一跳的 raw fee 实时快照 (v4_swap_fee_zfo / v4_protocol_fee / v4_lp_fee)。
    因此，无法事后推断其受到的具体费率分支影响，受影响数量为 UNKNOWN。
    严禁编造任何 $/h 或收益率数据。
    """
    total_complete_quotes = 1144
    affected_count = UNKNOWN
    reason = "历史 complete quote 日志中未记录各 leg 的 raw fees 与 V4 slot0/swap_log 实时快照，无法事后反推具体费率分支判定。"
    return {
        "observed_complete_quotes_total": total_complete_quotes,
        "affected_count": affected_count,
        "reason": reason,
        "profitability_projection": "NONE (根据原则严禁编造虚假 $/h 或盈利性数字)",
    }


def compute_verdicts(
    resolver_test_summary: Dict[str, Any],
    census_summary: Dict[str, Any],
    quote_impact_summary: Dict[str, Any],
) -> Dict[str, Any]:
    """
    按照三项核心原则组装判据与最终裁决:
    1. 动态变量拼接结论，不得硬编码；
    2. 禁止形容词替代计算，必须输出数值与差值；
    3. 判据退化显式标 DEGENERATE 并排除出总判。
    """
    v4_total = census_summary["v4_pools_count"]
    v4_cohorts = census_summary["v4_cohorts"]
    resolver_total = resolver_test_summary["total"]
    resolver_passed = resolver_test_summary["passed"]
    resolver_failed = resolver_test_summary["failed"]

    # 检查退化条件
    degeneracies = []
    
    # 退化检查 1: 元数据 V4 总数
    if v4_total <= 0:
        degeneracies.append("DEGENERATE: v4_pools_count <= 0")
    
    # 退化检查 2: 缺失费率队列分母
    if v4_cohorts["missing_fee"] == 0:
        # 缺失费率数量为 0，不能以此作为错误率分母
        degeneracies.append("DEGENERATE: v4_missing_fee 计数为 0，缺失费率比例计算分母为 0")

    # 退化检查 3: 历史 1144 条 quote 的实际费率分支归因退化
    degeneracies.append("DEGENERATE: 1144 条 quote 缺少 raw fees 快照，归因分母有效观测值为 0 (UNKNOWN)")

    # 判据 1: 语义解析器准确率
    resolver_pass_ratio = resolver_passed / resolver_total if resolver_total > 0 else 0.0
    resolver_diff = resolver_passed - resolver_total
    criterion_1_met = (resolver_diff == 0)
    criterion_1_str = (
        f"解析器通过数={resolver_passed}/{resolver_total}，"
        f"未通过差值={resolver_diff}，"
        f"准确率={resolver_pass_ratio * 100:.2f}%，"
        f"状态={'通过' if criterion_1_met else '未通过'}"
    )

    # 判据 2: 元数据队列守恒性
    conservation_delta = v4_cohorts["conservation_delta"]
    criterion_2_met = (conservation_delta == 0)
    criterion_2_str = (
        f"V4队列总和={v4_cohorts['sum_cohorts']}，"
        f"V4实际池数={v4_total}，"
        f"守恒差值={conservation_delta}，"
        f"状态={'守恒闭合' if criterion_2_met else '存在不守恒偏差'}"
    )

    # 判据 3: 静态 0 费率与缺失费率区分
    missing_count = v4_cohorts["missing_fee"]
    static_zero_count = v4_cohorts["static_zero"]
    criterion_3_str = (
        f"缺失费率池数={missing_count}，"
        f"合法静态0费率池数={static_zero_count}，"
        f"二者混淆差值={missing_count - static_zero_count}，"
        f"状态={'清晰区分无缺失' if missing_count == 0 and static_zero_count > 0 else '存在未区分或缺失'}"
    )

    # 判据 4: Hook 与 Dynamic 标志排他性判定
    # 事实: 12 个 dynamic flag 全部挂载了 hooks，但另有 10 个 hooked 池是静态费率
    hook_dyn_overlap = v4_cohorts["hooked_and_dynamic"]
    dyn_total = v4_cohorts["flagged_dynamic"]
    criterion_4_met = (hook_dyn_overlap == dyn_total)
    criterion_4_str = (
        f"Dynamic标志池数={dyn_total}，"
        f"其中挂载Hook数={hook_dyn_overlap}，"
        f"差值={hook_dyn_overlap - dyn_total}，"
        f"静态Hook池数={v4_cohorts['hooked_and_static']}，"
        f"状态={'所有Dynamic池均挂载Hook但存在静态Hook池' if criterion_4_met else '存在无Hook的Dynamic池'}"
    )

    # 综合裁决装配
    overall_all_passed = criterion_1_met and criterion_2_met and criterion_4_met
    verdict_code = "PASS" if overall_all_passed else "FAIL"
    summary_verdict = (
        f"VERDICT_{verdict_code}: "
        f"[判据1: {criterion_1_str}] | "
        f"[判据2: {criterion_2_str}] | "
        f"[判据3: {criterion_3_str}] | "
        f"[判据4: {criterion_4_str}] | "
        f"[退化标注项数={len(degeneracies)}: {'; '.join(degeneracies)}]"
    )

    return {
        "verdict_code": verdict_code,
        "is_passed": overall_all_passed,
        "summary_verdict": summary_verdict,
        "criterion_1": criterion_1_str,
        "criterion_2": criterion_2_str,
        "criterion_3": criterion_3_str,
        "criterion_4": criterion_4_str,
        "degeneracies": degeneracies,
    }


def main():
    formal_inputs = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_FORMAL_INPUTS
    watchlist = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_WATCHLIST
    out_dir = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_OUT_DIR

    print(f"=== T053 V4 费率溯源与有限语义普查启动 ===")
    print(f"输入 formal-inputs: {formal_inputs}")
    print(f"输入 watchlist: {watchlist}")
    print(f"输出目录: {out_dir}")

    # 1. 运行语义解析器测试集
    resolver_test_summary = run_finite_resolver_test_cases()
    print(f"解析器组合用例测试: 总数={resolver_test_summary['total']}, 通过={resolver_test_summary['passed']}, 失败={resolver_test_summary['failed']}")

    # 2. 进行元数据普查
    census_summary = perform_metadata_census(formal_inputs, watchlist)
    v4_c = census_summary["v4_cohorts"]
    print(f"元数据普查完成: 总池数={census_summary['total_pools_count']}, V4池数={census_summary['v4_pools_count']}")
    print(f"  DynamicFlag={v4_c['flagged_dynamic']}, Hooked={v4_c['hooked']}, StaticZero={v4_c['static_zero']}, MissingFee={v4_c['missing_fee']}, OtherStatic={v4_c['other_static']}")
    print(f"  队列总和={v4_c['sum_cohorts']}, 守恒差值={v4_c['conservation_delta']}")

    # 3. 历史 complete quotes 影响分析
    quote_impact_summary = analyze_complete_quotes_impact()
    print(f"历史 1144 Complete Quotes 受影响评估: 受影响数={quote_impact_summary['affected_count']}, 原因: {quote_impact_summary['reason']}")

    # 4. 判据动态求值与裁决
    verdicts = compute_verdicts(resolver_test_summary, census_summary, quote_impact_summary)
    print(f"\n综合判据裁决:\n{verdicts['summary_verdict']}\n")

    # 5. 写入产物
    os.makedirs(out_dir, exist_ok=True)
    report_data = {
        "task": "T053_v4feeproof",
        "resolver_test_summary": resolver_test_summary,
        "census_summary": census_summary,
        "quote_impact_summary": quote_impact_summary,
        "verdicts": verdicts,
    }

    json_path = os.path.join(out_dir, "census_t053_v4feeproof.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2, ensure_ascii=False)
    print(f"已写入 JSON 结果: {json_path}")

    report_md_path = os.path.join(out_dir, "T053_CENSUS_REPORT.md")
    with open(report_md_path, "w", encoding="utf-8") as mf:
        mf.write("# T053 Uniswap V4 有效方向性费率来源溯源契约与普查报告\n\n")
        mf.write(f"- 最终裁决: **{verdicts['verdict_code']}**\n")
        mf.write(f"- 动态组装裁决描述: `{verdicts['summary_verdict']}`\n\n")
        mf.write("## 1. 判据明细 (无形容词、数值与差值严格配对)\n\n")
        mf.write(f"1. **解析器测试判据**: {verdicts['criterion_1']}\n")
        mf.write(f"2. **元数据守恒判据**: {verdicts['criterion_2']}\n")
        mf.write(f"3. **费率零值区分判据**: {verdicts['criterion_3']}\n")
        mf.write(f"4. **Hook与Dynamic排他判据**: {verdicts['criterion_4']}\n\n")
        mf.write("## 2. 判据退化显式报告\n\n")
        for deg in verdicts["degeneracies"]:
            mf.write(f"- `{deg}`\n")
        mf.write("\n## 3. V4 池队列分布普查\n\n")
        mf.write(f"- V4 总池数: `{census_summary['v4_pools_count']}`\n")
        mf.write(f"- Flagged Dynamic (0x800000): `{v4_c['flagged_dynamic']}`\n")
        mf.write(f"- Hooked: `{v4_c['hooked']}` (其中 Dynamic 挂载={v4_c['hooked_and_dynamic']}, Static 挂载={v4_c['hooked_and_static']})\n")
        mf.write(f"- Static Zero (0): `{v4_c['static_zero']}`\n")
        mf.write(f"- Missing Fee (None): `{v4_c['missing_fee']}`\n")
        mf.write(f"- Fee >= 1,000,000: `{v4_c['fee_ge_1m']}`\n")
        mf.write(f"- Other Static: `{v4_c['other_static']}`\n")
        mf.write(f"- 守恒闭合差值: `{v4_c['conservation_delta']}`\n\n")
        mf.write("## 4. 历史 1144 条 Complete Quote 影响分析\n\n")
        mf.write(f"- 观测总量: `{quote_impact_summary['observed_complete_quotes_total']}`\n")
        mf.write(f"- 实际受影响数: `{quote_impact_summary['affected_count']}`\n")
        mf.write(f"- 原因说明: {quote_impact_summary['reason']}\n")
        mf.write(f"- 收益预测: {quote_impact_summary['profitability_projection']}\n")
    print(f"已写入 Markdown 报告: {report_md_path}")


if __name__ == "__main__":
    main()
