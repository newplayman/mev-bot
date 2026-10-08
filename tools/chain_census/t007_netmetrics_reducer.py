#!/usr/bin/env python3
"""
T-007 每组指标聚合器 (Reducer)。
负责从生命周期记录、模拟结果中聚合执行指标、反事实毛利、去重口径与尝试 gas 成本。

严格准则：
1. 候选每有效小时折算；
2. qb+1 与 qb+2 互斥独立情景，严禁相加；
3. 每个模拟尝试 gas 成本含 skip；
4. 去重键 (sameplan, route, persistenceepisode)，无法识别 episode 时给出保守上下口径；
5. 跨币 gross 必须有目标时点价格，缺 price 严禁 native 多币相加；
6. 未知额外 L1 费用时，仅给出 execution_only_net 标签，总净额保留 UNKNOWN；
7. 分母为 0 或样本极小时显式标 DEGENERATE。
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, Final

MIN_SAMPLE_THRESHOLD: Final[int] = 5
MIN_DURATION_SECONDS: Final[int] = 3600


def money_format(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value, "f")


def decimal_or_none(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        val = Decimal(str(value))
        return val if val.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def extract_route_key(plan: dict[str, Any] | None) -> str:
    """提取计划路由标识。"""
    if not isinstance(plan, dict):
        return "UNKNOWN_ROUTE"
    hops = plan.get("hops") or plan.get("pools") or []
    if isinstance(hops, list) and hops:
        route_tokens = []
        for h in hops:
            if isinstance(h, dict):
                p = h.get("pool") or h.get("address") or ""
                route_tokens.append(str(p).lower())
            else:
                route_tokens.append(str(h).lower())
        return "->".join(route_tokens)
    token_in = str(plan.get("tokenIn") or plan.get("tokenQuote") or "").lower()
    token_out = str(plan.get("tokenOut") or plan.get("tokenBase") or "").lower()
    return f"{token_in}->{token_out}"


def compute_plan_hash(plan: dict[str, Any] | None, calldata: str | None = None) -> str:
    """计算计划唯一指纹 (sameplan)。"""
    payload = json.dumps(plan, sort_keys=True, ensure_ascii=True) if isinstance(plan, dict) else (calldata or "")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class NetmetricsReducer:
    def __init__(
        self,
        label: str,
        effective_seconds: Decimal,
        quote_decimals_map: dict[str, int] | None = None,
        eth_usd_price: Decimal | None = None,
    ):
        self.label = label
        self.effective_seconds = effective_seconds
        self.quote_decimals = quote_decimals_map or {}
        self.eth_usd_price = eth_usd_price

    def reduce(
        self,
        candidate_rows: list[dict[str, Any]],
        sim_rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        with localcontext() as ctx:
            ctx.prec = 80

            # 1. 有效时长判据
            hours = self.effective_seconds / Decimal(3600) if self.effective_seconds > 0 else Decimal(0)
            duration_is_sufficient = self.effective_seconds >= Decimal(MIN_DURATION_SECONDS)

            # 2. 候选生命周期分类
            by_seq: dict[int, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
            malformed_candidates = 0
            for row in candidate_rows:
                seq = int_or_none(row.get("candidate_seq"))
                if seq is None:
                    malformed_candidates += 1
                    continue
                record = row.get("record")
                if isinstance(record, str):
                    by_seq[seq][record].append(row)

            seen_count = sum(bool(recs.get("candidate_seen")) for recs in by_seq.values())
            built_count = sum(bool(recs.get("plan_built")) for recs in by_seq.values())
            rejected_count = sum(bool(recs.get("plan_rejected")) for recs in by_seq.values())
            preplan_unknown = sum(
                bool(recs.get("candidate_seen")) and not recs.get("plan_built") and not recs.get("plan_rejected")
                for recs in by_seq.values()
            )

            # 建立 plan_built 字典以便索引
            plan_built_map: dict[int, dict[str, Any]] = {}
            for seq, recs in by_seq.items():
                if recs.get("plan_built"):
                    plan_built_map[seq] = recs["plan_built"][0]

            # 3. 模拟行匹配与分组 (按 qb+1 和 qb+2 严格分离)
            # 建立 expected slots
            expected_slots: dict[tuple[int, int], int] = {}
            for seq, row in plan_built_map.items():
                target_base = int_or_none(row.get("quote_block")) or int_or_none(row.get("target_block"))
                if target_base is not None:
                    expected_slots[(seq, 1)] = target_base + 1
                    expected_slots[(seq, 2)] = target_base + 2

            sim_by_seq_offset: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
            for sim in sim_rows:
                seq = int_or_none(sim.get("candidate_seq"))
                target = int_or_none(sim.get("target_block"))
                quote = int_or_none(sim.get("quote_block"))
                if seq is not None and target is not None:
                    if quote is not None:
                        offset = target - quote
                    else:
                        built_row = plan_built_map.get(seq)
                        b_quote = int_or_none(built_row.get("quote_block")) if built_row else None
                        offset = target - b_quote if b_quote is not None else 1
                    if offset in (1, 2):
                        sim_by_seq_offset[(seq, offset)].append(sim)

            # 4. 对 qb+1 和 qb+2 独立处理指标
            offset_metrics: dict[str, Any] = {}
            for offset in (1, 2):
                offset_name = f"qb+{offset}"
                expected_count = len(plan_built_map)

                executed_count = 0
                skipped_count = 0
                revert_count = 0
                error_count = 0
                missing_count = 0

                # gas 成本累计 (包含 skip 尝试)
                sim_attempts_count = 0
                total_root_gas_used = 0
                has_missing_gas_used = False
                total_gas_cost_eth = Decimal(0)
                has_missing_gas_price = False

                # gross 收益
                gross_usd_sum = Decimal(0)
                gross_native_tokens: Counter[str] = Counter()
                has_missing_quote_price = False
                executed_items: list[dict[str, Any]] = []

                for seq, built_row in plan_built_map.items():
                    sim_list = sim_by_seq_offset.get((seq, offset), [])
                    if not sim_list:
                        missing_count += 1
                        continue

                    # 每个尝试
                    for sim_item in sim_list:
                        sim_attempts_count += 1
                        outcome = str(sim_item.get("outcome", "")).upper()

                        # 提取 gasUsed (绝非 receiptgas)
                        root_gas = int_or_none(sim_item.get("trace_root_gas_used"))
                        if root_gas is None:
                            # 兼容性检查：若原件未适配，尝试从 debug_trace_call 或 root 中寻找
                            root_gas = int_or_none(sim_item.get("gas_used"))

                        if root_gas is not None and root_gas >= 0:
                            total_root_gas_used += root_gas
                        else:
                            has_missing_gas_used = True

                        # 提取 gas price (禁止常数 9.3e-7 ETH)
                        gas_price_wei: Decimal | None = None
                        fee_ctx = sim_item.get("fee_context") if isinstance(sim_item.get("fee_context"), dict) else None
                        if fee_ctx and fee_ctx.get("effective_gas_price") is not None:
                            gas_price_wei = Decimal(str(fee_ctx["effective_gas_price"]))
                        elif built_row.get("max_fee_per_gas") is not None:
                            gas_price_wei = Decimal(str(built_row["max_fee_per_gas"]))

                        if gas_price_wei is not None and root_gas is not None:
                            cost_eth = (Decimal(root_gas) * gas_price_wei) / Decimal(10**18)
                            total_gas_cost_eth += cost_eth
                        else:
                            has_missing_gas_price = True

                        # 结果分类
                        if outcome == "ARBEXECUTED":
                            executed_count += 1
                            # 提取 gross
                            events = sim_item.get("events") or []
                            exec_event = next((e for e in events if e.get("kind") == "ArbExecuted"), None)
                            raw_profit = None
                            token_quote = None
                            if exec_event:
                                raw_profit = int_or_none(exec_event.get("realized_profit_quote_raw"))
                                token_quote = exec_event.get("token_quote")
                            if raw_profit is not None and raw_profit >= 0 and token_quote:
                                token_lower = token_quote.lower()
                                decimals = self.quote_decimals.get(token_lower)
                                quote_usd = decimal_or_none(built_row.get("quote_token_usd"))
                                if decimals is not None and quote_usd is not None and quote_usd > 0:
                                    item_gross_usd = (Decimal(raw_profit) / (Decimal(10) ** decimals)) * quote_usd
                                    gross_usd_sum += item_gross_usd
                                    executed_items.append({
                                        "seq": seq,
                                        "target_block": sim_item.get("target_block"),
                                        "plan": built_row.get("plan"),
                                        "gross_usd": item_gross_usd,
                                        "calldata": built_row.get("calldata"),
                                        "persistence_episode": built_row.get("persistence_episode"),
                                    })
                                else:
                                    has_missing_quote_price = True
                                    gross_native_tokens[token_lower] += Decimal(raw_profit)
                            else:
                                has_missing_quote_price = True
                        elif outcome == "ARBSKIPPED":
                            skipped_count += 1
                        elif outcome in ("CHAIN_REVERT", "KNOWN_CHAIN_REVERT"):
                            revert_count += 1
                        else:
                            error_count += 1

                # 5. 去重口径计算：(sameplan, route, persistenceepisode) 及保守上下界
                # 下界（全窗口严格去重）：(plan_hash, route)
                strict_lower_max: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
                # 上界（单块独立去重）：(target_block, plan_hash, route)
                block_upper_max: dict[tuple[int, str, str], Decimal] = defaultdict(Decimal)
                # 显式 episode 去重（若能识别）
                episode_max: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
                has_unidentified_episodes = False

                for item in executed_items:
                    plan_data = item["plan"]
                    r_key = extract_route_key(plan_data)
                    p_hash = compute_plan_hash(plan_data, item.get("calldata"))
                    target_b = item["target_block"] or 0
                    ep = item.get("persistence_episode")

                    # 下界
                    strict_key = (p_hash, r_key)
                    strict_lower_max[strict_key] = max(strict_lower_max[strict_key], item["gross_usd"])

                    # 上界
                    block_key = (target_b, p_hash, r_key)
                    block_upper_max[block_key] = max(block_upper_max[block_key], item["gross_usd"])

                    # Episode
                    if ep is not None:
                        ep_key = (p_hash, r_key, str(ep))
                        episode_max[ep_key] = max(episode_max[ep_key], item["gross_usd"])
                    else:
                        has_unidentified_episodes = True

                dedup_gross_strict_lower = sum(strict_lower_max.values(), Decimal(0))
                dedup_gross_block_upper = sum(block_upper_max.values(), Decimal(0))
                dedup_gross_episode = sum(episode_max.values(), Decimal(0)) if not has_unidentified_episodes else None

                # 6. 条件净额计算 (execution_only_net vs total_net)
                # 尝试 gas 费用转化为 USD
                gas_cost_usd: Decimal | None = None
                if not has_missing_gas_used and not has_missing_gas_price and self.eth_usd_price is not None:
                    gas_cost_usd = total_gas_cost_eth * self.eth_usd_price

                # 毛利计算
                final_gross_usd: Decimal | None = None
                if not has_missing_quote_price:
                    final_gross_usd = gross_usd_sum

                # 条件净额：若无 extra L1 fee 证据，总净额必须保留 UNKNOWN，仅提供 execution_only_net
                execution_only_net_usd: Decimal | None = None
                execution_only_net_dedup_lower_usd: Decimal | None = None
                execution_only_net_dedup_upper_usd: Decimal | None = None

                if final_gross_usd is not None and gas_cost_usd is not None:
                    execution_only_net_usd = final_gross_usd - gas_cost_usd
                    execution_only_net_dedup_lower_usd = dedup_gross_strict_lower - gas_cost_usd
                    execution_only_net_dedup_upper_usd = dedup_gross_block_upper - gas_cost_usd

                # 7. 退化与小时化判据
                is_degenerate = (
                    expected_count < MIN_SAMPLE_THRESHOLD
                    or sim_attempts_count < MIN_SAMPLE_THRESHOLD
                    or hours <= Decimal(0)
                )

                offset_metrics[offset_name] = {
                    "is_degenerate": is_degenerate,
                    "sample_size": expected_count,
                    "sim_attempts_count": sim_attempts_count,
                    "coverage": {
                        "expected_plan_built": expected_count,
                        "ArbExecuted": executed_count,
                        "ArbSkipped": skipped_count,
                        "reverts": revert_count,
                        "errors": error_count,
                        "missing": missing_count,
                    },
                    "gas_accounting": {
                        "total_trace_root_gas_used": total_root_gas_used if not has_missing_gas_used else None,
                        "has_missing_gas_used": has_missing_gas_used,
                        "has_missing_gas_price": has_missing_gas_price,
                        "gas_cost_eth": money_format(total_gas_cost_eth) if not (has_missing_gas_used or has_missing_gas_price) else None,
                        "gas_cost_usd": money_format(gas_cost_usd),
                        "note": "包含所有尝试(含skip)的反事实trace root gas开销；绝非receiptgas；禁估常数9.3e-7 ETH",
                    },
                    "gross_accounting": {
                        "gross_usd_undedup": money_format(final_gross_usd),
                        "has_missing_quote_price": has_missing_quote_price,
                        "unconverted_native_tokens": dict(gross_native_tokens),
                        "dedup_bounds_usd": {
                            "strict_lower_bound": money_format(dedup_gross_strict_lower) if not has_missing_quote_price else None,
                            "block_upper_bound": money_format(dedup_gross_block_upper) if not has_missing_quote_price else None,
                            "episode_identified_value": money_format(dedup_gross_episode),
                            "has_unidentified_episodes": has_unidentified_episodes,
                        },
                    },
                    "net_accounting": {
                        # 条件净额：当额外费用未知时，必须为 execution_only_net
                        "execution_only_net_usd_undedup": money_format(execution_only_net_usd),
                        "execution_only_net_usd_dedup_lower": money_format(execution_only_net_dedup_lower_usd),
                        "execution_only_net_usd_dedup_upper": money_format(execution_only_net_dedup_upper_usd),
                        "execution_only_net_usd_per_hour_dedup_lower": (
                            money_format(execution_only_net_dedup_lower_usd / hours)
                            if execution_only_net_dedup_lower_usd is not None and hours > 0 and duration_is_sufficient
                            else None
                        ),
                        "total_net_usd": None,  # 因未知额外L1/rollup费用，总净额严格保留UNKNOWN
                        "total_net_status": "UNKNOWN_DUE_TO_MISSING_EXTRA_FEE_OR_PRICE",
                    },
                }

            # 汇总结构
            return {
                "schema": "t007_netmetrics_reduced_v1",
                "label": self.label,
                "duration_criteria": {
                    "effective_seconds": money_format(self.effective_seconds),
                    "effective_hours": money_format(hours),
                    "duration_sufficient_ge_3600s": duration_is_sufficient,
                },
                "lifecycle": {
                    "candidate_seen": seen_count,
                    "plan_built": built_count,
                    "plan_rejected": rejected_count,
                    "preplan_unknown": preplan_unknown,
                    "malformed_candidates": malformed_candidates,
                },
                "scenarios": offset_metrics,
                "note_on_mutual_exclusivity": "qb+1 与 qb+2 为互斥独立落块情景，禁止将两情景数值相加为总产品毛利或净额。",
            }
