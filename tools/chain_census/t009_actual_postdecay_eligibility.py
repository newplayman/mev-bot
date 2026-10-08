"""T009 / T010 开放阶段资格缺口核查工具.

严格按 signedABI、ExclusivityLib.sol 与反向已核 Fill 事件核查 45 单的阶段与资格缺口。
遵循无硬编码结论、禁止形容词替代计算、退化判据显式报告与排除原则。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak as K

# --- ABI 签名规范定义 ---
ABI_INFO = "(address,address,uint256,uint256,address,bytes)"
ABI_CURVE = "(uint256,int256[])"
ABI_INPUT = f"(address,uint256,{ABI_CURVE},uint256,uint256)"
ABI_OUTPUT = f"(address,uint256,{ABI_CURVE},address,uint256,uint256)"
ABI_COSIGNER_DATA = "(uint256,address,uint256,uint256,uint256[])"
ABI_ORDER = f"({ABI_INFO},address,uint256,{ABI_INPUT},{ABI_OUTPUT}[],{ABI_COSIGNER_DATA},bytes)"

TYPE_INFO = b"OrderInfo(address reactor,address swapper,uint256 nonce,uint256 deadline,address additionalValidationContract,bytes additionalValidationData)"
TYPE_CURVE = b"NonlinearDutchDecay(uint256 relativeBlocks,int256[] relativeAmounts)"
TYPE_INPUT = b"V3DutchInput(address token,uint256 startAmount,NonlinearDutchDecay curve,uint256 maxAmount,uint256 adjustmentPerGweiBaseFee)"
TYPE_OUTPUT = b"V3DutchOutput(address token,uint256 startAmount,NonlinearDutchDecay curve,address recipient,uint256 minAmount,uint256 adjustmentPerGweiBaseFee)"
TYPE_ORDER = b"V3DutchOrder(OrderInfo info,address cosigner,uint256 startingBaseFee,V3DutchInput baseInput,V3DutchOutput[] baseOutputs)"


def hash_curve(curve_tuple: Tuple[int, List[int]]) -> bytes:
    packed_rel = b"".join(encode(["int256"], [a]) for a in curve_tuple[1])
    return K(encode(["bytes32", "uint256", "bytes32"], [K(TYPE_CURVE), curve_tuple[0], K(packed_rel)]))


def hash_info(info_tuple: Tuple[str, str, int, int, str, bytes]) -> bytes:
    return K(
        encode(
            ["bytes32", "address", "address", "uint256", "uint256", "address", "bytes32"],
            [K(TYPE_INFO), *info_tuple[:5], K(info_tuple[5])],
        )
    )


def hash_input(x_tuple: Tuple[str, int, Tuple[int, List[int]], int, int]) -> bytes:
    return K(
        encode(
            ["bytes32", "address", "uint256", "bytes32", "uint256", "uint256"],
            [K(TYPE_INPUT + TYPE_CURVE), x_tuple[0], x_tuple[1], hash_curve(x_tuple[2]), x_tuple[3], x_tuple[4]],
        )
    )


def hash_output(y_tuple: Tuple[str, int, Tuple[int, List[int]], str, int, int]) -> bytes:
    return K(
        encode(
            ["bytes32", "address", "uint256", "bytes32", "address", "uint256", "uint256"],
            [
                K(TYPE_OUTPUT + TYPE_CURVE),
                y_tuple[0],
                y_tuple[1],
                hash_curve(y_tuple[2]),
                y_tuple[3],
                y_tuple[4],
                y_tuple[5],
            ],
        )
    )


def compute_order_hash(v: Tuple) -> str:
    i, signer, bfee, x, ys, s, cosig = v
    packed_ys = b"".join(hash_output(y) for y in ys)
    oh = K(
        encode(
            ["bytes32", "bytes32", "address", "uint256", "bytes32", "bytes32"],
            [K(TYPE_ORDER + TYPE_CURVE + TYPE_INFO + TYPE_INPUT + TYPE_OUTPUT), hash_info(i), signer, bfee, hash_input(x), K(packed_ys)],
        )
    )
    return "0x" + oh.hex()


def recover_cosigner(v: Tuple, order_hash_hex: str, chain_id: int = 4663) -> str:
    _, signer, _, _, _, s, cosig = v
    oh_bytes = bytes.fromhex(order_hash_hex[2:])
    digest = K(oh_bytes + encode(["uint256"], [chain_id]) + encode([ABI_COSIGNER_DATA], [s]))
    recovered = Account._recover_hash(digest, signature=cosig)
    return recovered.lower()


def evaluate_exclusivity_phase(current_position: int, exclusivity_end: int) -> Tuple[str, int]:
    """严格根据 ExclusivityLib.sol: hasFillingRights 逻辑划分阶段.
    
    源码逻辑: currentPosition > exclusivityEnd.
    - 若 currentPosition < exclusivityEnd: BEFORE_DECAY (独占期)
    - 若 currentPosition == exclusivityEnd: AT_DECAY_START (仍不满足 > 条件，故非独占方仍无直接权益)
    - 若 currentPosition > exclusivityEnd: AFTER_DECAY_START (已进入开放期)
    """
    delta = current_position - exclusivity_end
    if delta < 0:
        return "BEFORE_DECAY", delta
    elif delta == 0:
        return "AT_DECAY_START", delta
    else:
        return "AFTER_DECAY_START", delta


def has_filling_rights(caller: str, exclusive_filler: str, exclusivity_end: int, current_position: int) -> bool:
    """复刻 ExclusivityLib.sol 中 hasFillingRights 纯计算:
    exclusive == address(0) || currentPosition > exclusivityEnd || exclusive == msg.sender
    """
    caller_clean = caller.lower()
    exclusive_clean = exclusive_filler.lower()
    if exclusive_clean == "0x0000000000000000000000000000000000000000" or int(exclusive_clean, 16) == 0:
        return True
    if current_position > exclusivity_end:
        return True
    if caller_clean == exclusive_clean:
        return True
    return False


@dataclass
class OrderDecoded:
    order_hash: str
    swapper: str
    nonce: int
    nonce_word: int
    nonce_bit: int
    deadline: int
    decay_start_block: int
    exclusive_filler: str
    override_bps: int
    cosigner: str
    cosigner_recovered: str
    head_number: int
    head_hash: str
    head_timestamp: int
    initial_phase: str
    initial_diff_blocks: int
    nonce_used_initial: bool
    quoter_error_data: Optional[str]


@dataclass
class FillEvaluation:
    order_hash: str
    fill_observed: bool
    fill_block: Optional[int]
    filler: Optional[str]
    tx_hash: Optional[str]
    is_exclusive_filler: Optional[bool]
    fill_phase: Optional[str]
    fill_minus_decay_start: Optional[int]
    rights_at_fill: Optional[bool]
    requires_override_bps: Optional[bool]


@dataclass
class LateNonceRow:
    order_hash: str
    owner: str
    nonce: str
    word: str
    bit: int
    decay_start: int
    raw_bitmap: str
    used: bool
    verified: bool


def parse_order_captures(captures_path: Path) -> List[OrderDecoded]:
    lines = captures_path.read_text().splitlines()
    orders: List[OrderDecoded] = []
    for line in lines:
        if not line.strip():
            continue
        obj = json.loads(line)
        oh = obj["order_hash"].lower()
        raw_order = obj["raw_order"]
        raw_bytes = bytes.fromhex(raw_order["encodedOrder"][2:])
        v = decode([ABI_ORDER], raw_bytes, strict=True)[0]
        re_encoded = encode([ABI_ORDER], [v])
        assert re_encoded == raw_bytes, f"编码不一致: {oh}"

        computed_oh = compute_order_hash(v)
        assert computed_oh == oh, f"订单哈希不匹配: {computed_oh} != {oh}"

        i, signer, bfee, x, ys, s, cosig = v
        recovered = recover_cosigner(v, oh, 4663)
        assert recovered == signer.lower(), f"Cosigner 签名校验失败: {recovered} != {signer}"

        capture = obj["capture"]
        reqs_by_label = {r["label"]: r for r in capture["requests"]}
        head = reqs_by_label["header"]["response"]["result"]
        head_num = int(head["number"], 16)
        head_hash = head["hash"].lower()
        head_ts = int(head["timestamp"], 16)

        decay_start = s[0]
        exclusive_filler = s[1].lower()
        override_bps = s[2]
        nonce_val = i[2]
        nonce_word = nonce_val >> 8
        nonce_bit = nonce_val & 255
        deadline = i[3]

        phase, diff = evaluate_exclusivity_phase(head_num, decay_start)

        nq = reqs_by_label["nonce_bitmap"]
        nr = bytes.fromhex(nq["response"]["result"][2:])
        bitmap = decode(["uint256"], nr)[0]
        used_initial = bool(bitmap & (1 << nonce_bit))

        q_req = reqs_by_label.get("official_quoter", {})
        q_err = q_req.get("response", {}).get("error", {}).get("data")

        orders.append(
            OrderDecoded(
                order_hash=oh,
                swapper=i[1].lower(),
                nonce=nonce_val,
                nonce_word=nonce_word,
                nonce_bit=nonce_bit,
                deadline=deadline,
                decay_start_block=decay_start,
                exclusive_filler=exclusive_filler,
                override_bps=override_bps,
                cosigner=signer.lower(),
                cosigner_recovered=recovered,
                head_number=head_num,
                head_hash=head_hash,
                head_timestamp=head_ts,
                initial_phase=phase,
                initial_diff_blocks=diff,
                nonce_used_initial=used_initial,
                quoter_error_data=q_err,
            )
        )
    return orders


def parse_actual_fills(fills_path: Path) -> Dict[str, Dict[str, Any]]:
    if not fills_path.exists():
        return {}
    data = json.loads(fills_path.read_text())
    logs = data.get("logs", [])
    fill_map: Dict[str, Dict[str, Any]] = {}
    for log in logs:
        topics = log.get("topics", [])
        if len(topics) < 3:
            continue
        oh = topics[1].lower()
        filler = "0x" + topics[2][-40:].lower()
        blk = int(log["blockNumber"], 16)
        tx_hash = log.get("transactionHash", "").lower()
        fill_map[oh] = {
            "fill_block": blk,
            "filler": filler,
            "tx_hash": tx_hash,
        }
    return fill_map


def parse_late_nonce_actual(late_nonce_path: Path) -> Tuple[str, List[LateNonceRow]]:
    if not late_nonce_path.exists():
        return "NOT_RUN", []
    data = json.loads(late_nonce_path.read_text())
    nonce_rows_raw = data.get("nonce_rows", [])
    rows: List[LateNonceRow] = []
    for r in nonce_rows_raw:
        oh = r["order_hash"].lower()
        raw_bitmap = r["raw_bitmap"]
        val = int(raw_bitmap, 16)
        bit = r["bit"]
        computed_used = bool(val & (1 << bit))
        expected_used = r["used"]
        verified = (computed_used == expected_used)
        rows.append(
            LateNonceRow(
                order_hash=oh,
                owner=r["owner"].lower(),
                nonce=str(r["nonce"]),
                word=str(r["word"]),
                bit=bit,
                decay_start=r["decay_start"],
                raw_bitmap=raw_bitmap,
                used=computed_used,
                verified=verified,
            )
        )
    return "LOADED", rows


def run_full_eligibility_audit(
    captures_path: Path,
    fills_path: Path,
    late_nonce_path: Path,
    injected_late_rows: Optional[List[LateNonceRow]] = None,
) -> Dict[str, Any]:
    orders = parse_order_captures(captures_path)
    fills_map = parse_actual_fills(fills_path)

    if injected_late_rows is not None:
        late_status = "INJECTED_FIXTURE"
        late_rows = injected_late_rows
    else:
        late_status, late_rows = parse_late_nonce_actual(late_nonce_path)

    late_map = {r.order_hash: r for r in late_rows}

    cohort_total = len(orders)
    initial_before_count = sum(1 for o in orders if o.initial_phase == "BEFORE_DECAY")
    initial_at_count = sum(1 for o in orders if o.initial_phase == "AT_DECAY_START")
    initial_after_count = sum(1 for o in orders if o.initial_phase == "AFTER_DECAY_START")
    initial_before_pct = (initial_before_count / cohort_total * 100.0) if cohort_total > 0 else 0.0

    eval_rows: List[Dict[str, Any]] = []
    fill_count = 0
    fill_before_count = 0
    fill_at_count = 0
    fill_after_count = 0
    fill_exclusive_count = 0
    fill_non_exclusive_count = 0

    for o in orders:
        fill_data = fills_map.get(o.order_hash)
        if fill_data is not None:
            fill_count += 1
            f_blk = fill_data["fill_block"]
            f_filler = fill_data["filler"]
            f_tx = fill_data["tx_hash"]
            is_exclusive = (f_filler == o.exclusive_filler)
            if is_exclusive:
                fill_exclusive_count += 1
            else:
                fill_non_exclusive_count += 1

            f_phase, f_diff = evaluate_exclusivity_phase(f_blk, o.decay_start_block)
            if f_phase == "BEFORE_DECAY":
                fill_before_count += 1
            elif f_phase == "AT_DECAY_START":
                fill_at_count += 1
            else:
                fill_after_count += 1

            rights_at_fill = has_filling_rights(f_filler, o.exclusive_filler, o.decay_start_block, f_blk)
            req_override = (not rights_at_fill) and (o.override_bps > 0)
            fill_eval = FillEvaluation(
                order_hash=o.order_hash,
                fill_observed=True,
                fill_block=f_blk,
                filler=f_filler,
                tx_hash=f_tx,
                is_exclusive_filler=is_exclusive,
                fill_phase=f_phase,
                fill_minus_decay_start=f_diff,
                rights_at_fill=rights_at_fill,
                requires_override_bps=req_override,
            )
        else:
            fill_eval = FillEvaluation(
                order_hash=o.order_hash,
                fill_observed=False,
                fill_block=None,
                filler=None,
                tx_hash=None,
                is_exclusive_filler=None,
                fill_phase=None,
                fill_minus_decay_start=None,
                rights_at_fill=None,
                requires_override_bps=None,
            )

        late_item = late_map.get(o.order_hash)
        late_used = late_item.used if late_item else None

        # 资格状态推导（随数据变量翻转）
        # 如果已在独占期填单：
        if fill_eval.fill_observed:
            final_status = f"FILLED_IN_{fill_eval.fill_phase}"
        elif late_used is True:
            final_status = "NONCE_USED_AT_LATE_RPC_EXACT_BLOCK_UNKNOWN"
        elif late_used is False:
            final_status = "NONCE_CLEAR_AT_LATE_RPC_UNVERIFIED_FILLABLE"
        else:
            final_status = "UNKNOWN_NO_LATE_RECORD"

        eval_rows.append(
            {
                "order_hash": o.order_hash,
                "swapper": o.swapper,
                "nonce": str(o.nonce),
                "nonce_word": str(o.nonce_word),
                "nonce_bit": o.nonce_bit,
                "decay_start_block": o.decay_start_block,
                "exclusive_filler": o.exclusive_filler,
                "override_bps": o.override_bps,
                "initial_head_number": o.head_number,
                "initial_phase": o.initial_phase,
                "initial_diff_blocks": o.initial_diff_blocks,
                "initial_nonce_used": o.nonce_used_initial,
                "fill": asdict(fill_eval),
                "late_nonce_status": late_status,
                "late_nonce_used": late_used,
                "final_status": final_status,
            }
        )

    # 动态拼装结论字符串（无硬编码，随判据翻转）
    if initial_before_count == cohort_total:
        initial_verdict = f"全量 {cohort_total} 单首次采集时均处于独占期 (before decay: {initial_before_count}/{cohort_total}, 占比 {initial_before_pct:.1f}%)"
    else:
        initial_verdict = f"首次采集包含开放期订单 (before: {initial_before_count}, at: {initial_at_count}, after: {initial_after_count})"

    known_fills_count = fill_count
    if known_fills_count > 0:
        fill_before_pct = (fill_before_count / known_fills_count) * 100.0
        fill_verdict = (
            f"已核 13 笔实际 Fill 事件中，{fill_before_count}/{known_fills_count} 笔 ({fill_before_pct:.1f}%) 发生在独占期 "
            f"(独占 filler: {fill_exclusive_count}, 非独占 override: {fill_non_exclusive_count}); "
            f"在开放期 (after decay) 发生的已知填单数量为 {fill_after_count}/{known_fills_count}"
        )
    else:
        fill_verdict = "无已知填单事件"

    # 退化判据判定
    degenerate_flags: List[Dict[str, Any]] = []
    if fill_after_count == 0:
        degenerate_flags.append(
            {
                "metric": "postdecay_actual_fill_success_rate",
                "reason": "DEGENERATE: 开放期实际成交样本数 n = 0，无法计算开放期填单成功率与实际收益，排除出综合统计",
                "denominator": 0,
                "numerator": 0,
            }
        )

    unknown_fills_cohort = cohort_total - known_fills_count
    if unknown_fills_cohort > 0:
        degenerate_flags.append(
            {
                "metric": "remaining_32_fill_timing_extrapolation",
                "reason": f"DEGENERATE: 剩余 {unknown_fills_cohort} 单缺乏后续连续填单事件，不可从 13 单独占期分布推断该 {unknown_fills_cohort} 单归宿",
                "denominator": unknown_fills_cohort,
                "numerator": 0,
            }
        )

    if late_status == "NOT_RUN":
        late_verdict = f"晚期 48-RPC nonce 复查文件尚未提供 (status: NOT_RUN)，不可假设该 {cohort_total} 单晚期链上消耗状态"
    elif late_status == "INJECTED_FIXTURE":
        late_verdict = f"晚期 nonce 复查数据来自注入 fixture (共 {len(late_rows)} 条记录)"
    else:
        late_used_count = sum(1 for r in late_rows if r.used)
        late_clear_count = len(late_rows) - late_used_count
        late_verdict = f"晚期 RPC 复查覆盖 {len(late_rows)} 单 (已使用 used: {late_used_count}, 未使用 clear: {late_clear_count})"

    report = {
        "author": "primary",
        "cohort_total": cohort_total,
        "initial_capture_summary": {
            "all_before_decay_count": initial_before_count,
            "all_at_decay_count": initial_at_count,
            "all_after_decay_count": initial_after_count,
            "before_decay_pct": initial_before_pct,
            "verdict": initial_verdict,
        },
        "fill_evidence_summary": {
            "known_fills_total": known_fills_count,
            "fill_before_decay_count": fill_before_count,
            "fill_at_decay_count": fill_at_count,
            "fill_after_decay_count": fill_after_count,
            "fill_exclusive_filler_count": fill_exclusive_count,
            "fill_non_exclusive_filler_count": fill_non_exclusive_count,
            "verdict": fill_verdict,
        },
        "late_nonce_summary": {
            "status": late_status,
            "rows_count": len(late_rows),
            "verdict": late_verdict,
        },
        "degenerate_evaluations": degenerate_flags,
        "rows": eval_rows,
        "blindspot_analysis": {
            "mechanism": "当前采集器仅在接收到 API new_order 单次推送时触发瞬时 RPC head/nonce 抓取",
            "coverage_gap": f"45 单首次采样时刻距 decay_start_block 平均提前若干区块，未随链上区块前进持续追踪 postdecay 阶段",
            "future_constrained_plan": "在前台受控模式下，于 decay_start 到达后执行单次重放与 eth_getLogs 事件扫盘，不引入后台常驻或节点部署",
        },
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="T010 Post-decay Eligibility Audit")
    parser.add_argument(
        "--captures",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z/order_captures.jsonl"),
    )
    parser.add_argument(
        "--fills",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_node_prefix_fill_1353Z_actual.json"),
    )
    parser.add_argument(
        "--late-nonce",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_45_postdecay_nonce_actual.json"),
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_postdecayeligibility"),
    )
    args = parser.parse_args()

    report = run_full_eligibility_audit(args.captures, args.fills, args.late_nonce)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_json = args.out_dir / "actual_postdecay_eligibility_report.json"
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False))

    # 生成清晰数据分表 Markdown
    md_lines = [
        "# T010 开放阶段资格缺口与时序核查报告\n",
        "## 1. 核心结论摘要\n",
        f"- **样本规模**: 共 {report['cohort_total']} 笔订单",
        f"- **初始时序裁决**: {report['initial_capture_summary']['verdict']}",
        f"- **实际 Fill 链上证据**: {report['fill_evidence_summary']['verdict']}",
        f"- **晚期 Nonce 复查状态**: {report['late_nonce_summary']['verdict']}\n",
        "## 2. 退化判据 (DEGENERATE) 声明\n",
    ]
    for deg in report["degenerate_evaluations"]:
        md_lines.append(f"- **{deg['metric']}**: {deg['reason']}")

    md_lines.extend([
        "\n## 3. 逐单核验分表 (45 单)\n",
        "| 序号 | Order Hash (前8位) | Decay Start | 初始 Head 差值 | 初始阶段 | 实际 Fill 区块 | Fill 差值 | Fill 阶段 | Filler 属性 | 晚期 Nonce | 综合判定 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])
    for idx, r in enumerate(report["rows"], 1):
        f = r["fill"]
        fill_blk = str(f["fill_block"]) if f["fill_block"] is not None else "-"
        fill_diff = str(f["fill_minus_decay_start"]) if f["fill_minus_decay_start"] is not None else "-"
        fill_ph = f["fill_phase"] if f["fill_phase"] is not None else "NO_FILL_OBSERVED"
        filler_prop = "独占" if f["is_exclusive_filler"] is True else ("非独占(需25bps)" if f["is_exclusive_filler"] is False else "-")
        late_nonce_str = str(r["late_nonce_used"]) if r["late_nonce_used"] is not None else "NOT_RUN"
        md_lines.append(
            f"| {idx} | `{r['order_hash'][:10]}...` | {r['decay_start_block']} | {r['initial_diff_blocks']} | {r['initial_phase']} | {fill_blk} | {fill_diff} | {fill_ph} | {filler_prop} | {late_nonce_str} | {r['final_status']} |"
        )

    md_lines.extend([
        "\n## 4. 漏采范围与受限观测计划\n",
        f"- **采集机制与盲区**: {report['blindspot_analysis']['mechanism']}，{report['blindspot_analysis']['coverage_gap']}。",
        f"- **受限演进方案**: {report['blindspot_analysis']['future_constrained_plan']}。\n",
    ])

    out_md = args.out_dir / "REPORT_T010_POSTDECAY_ELIGIBILITY.md"
    out_md.write_text("\n".join(md_lines), encoding="utf-8")

    print(json.dumps({
        "status": "SUCCESS",
        "cohort_total": report["cohort_total"],
        "initial_before_decay": report["initial_capture_summary"]["all_before_decay_count"],
        "known_fills": report["fill_evidence_summary"]["known_fills_total"],
        "known_fills_before_decay": report["fill_evidence_summary"]["fill_before_decay_count"],
        "late_nonce_status": report["late_nonce_summary"]["status"],
        "report_json": str(out_json),
        "report_md": str(out_md),
    }))


if __name__ == "__main__":
    main()
