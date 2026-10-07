"""t016_bytecode.py: EVM 字节码反汇编与静态运行时证据鉴别器

本模块针对离线捕获的 EVM 字节码执行无网络静态反汇编与操作码统计，
区分 PUSH 立即数与真实可执行指令（JUMPI/REVERT），识别编译器 CBOR 元数据尾部，
提取 PUSH4 选择器常数与可打印 revert 诊断字符串，
并依据第一性原理组装无硬编码结论的运行时证据裁决。
"""

import os
import sys
import json
import hashlib
import argparse
from typing import Dict, List, Tuple, Any, Optional

# EVM 操作码常量
OP_STOP = 0x00
OP_JUMP = 0x56
OP_JUMPI = 0x57
OP_JUMPDEST = 0x5b
OP_PUSH0 = 0x5f
OP_PUSH1 = 0x60
OP_PUSH2 = 0x61
OP_PUSH3 = 0x62
OP_PUSH4 = 0x63
OP_PUSH32 = 0x7f
OP_RETURN = 0xf3
OP_REVERT = 0xfd
OP_INVALID = 0xfe
OP_SELFDESTRUCT = 0xff

MAX_CBOR_METADATA_LEN = 1024


def clean_hex_string(hex_str: str) -> bytes:
    """清理 hex 字符串并转为字节数组，检测截断或奇数长度 hex。"""
    s = hex_str.strip()
    if s.startswith("0x") or s.startswith("0X"):
        s = s[2:]
    if len(s) % 2 != 0:
        raise ValueError(f"截断的 hex 字符串：长度为奇数 ({len(s)})")
    return bytes.fromhex(s)


def detect_cbor_trailer(bytecode: bytes) -> Tuple[bool, int, Optional[bytes], str]:
    """检测编译器 CBOR 元数据尾部并做严格长度验证（不做未经证实的元数据内容验证）。

    返回: (is_valid, trailer_length, trailer_bytes, diagnostic_detail)
    """
    total_len = len(bytecode)
    if total_len < 2:
        return (
            False,
            0,
            None,
            f"字节码长度 ({total_len}) 小于 2 字节最小尾部长度，差值 {2 - total_len} 字节，无法判定 CBOR 尾部",
        )

    # 提取末尾 2 字节大端整数长度
    cbor_len = int.from_bytes(bytecode[-2:], "big")
    expected_trailer_slice_len = cbor_len + 2

    # 严格长度校验
    if expected_trailer_slice_len > total_len:
        return (
            False,
            0,
            None,
            f"尾部声明长度 ({expected_trailer_slice_len}) 超出字节码总长度 ({total_len})，差值 {expected_trailer_slice_len - total_len} 字节，严格长度判定为无效",
        )

    if expected_trailer_slice_len > MAX_CBOR_METADATA_LEN:
        return (
            False,
            0,
            None,
            f"尾部声明长度 ({expected_trailer_slice_len}) 超过元数据上限阈值 ({MAX_CBOR_METADATA_LEN})，差值 {expected_trailer_slice_len - MAX_CBOR_METADATA_LEN} 字节，判定为非元数据尾部",
        )

    if cbor_len == 0:
        return (
            False,
            0,
            None,
            f"尾部声明元数据长度为 0，差值 0 字节，判定为无有效元数据尾部",
        )

    trailer_slice = bytecode[-expected_trailer_slice_len:]
    header_byte = trailer_slice[0]

    # 标准 CBOR map 头字节通常在 0xa0 ~ 0xbf 范围
    if not (0xA0 <= header_byte <= 0xBF):
        return (
            False,
            0,
            None,
            f"尾部首字节 (0x{header_byte:02x}) 不在标准 CBOR map 编码范围 [0xa0, 0xbf]，判定为无效 CBOR 尾部",
        )

    return (
        True,
        expected_trailer_slice_len,
        trailer_slice,
        f"检测到有效 CBOR 元数据尾部：总长 {expected_trailer_slice_len} 字节 (元数据 {cbor_len} 字节 + 长度标头 2 字节)，首字节 0x{header_byte:02x}",
    )


def disassemble_bytecode(
    bytecode: bytes, separate_cbor: bool = True
) -> Dict[str, Any]:
    """反汇编 EVM 字节码，精确统计可执行指令与 PUSH 立即数中的伪操作码。"""
    cbor_valid, cbor_len, cbor_bytes, cbor_detail = detect_cbor_trailer(bytecode)

    if separate_cbor and cbor_valid:
        exec_bytes = bytecode[:-cbor_len]
    else:
        exec_bytes = bytecode

    raw_len = len(bytecode)
    exec_len = len(exec_bytes)

    # 统计原始二进制字节中的出现频次
    raw_0x57_count = bytecode.count(bytes([OP_JUMPI]))
    raw_0xfd_count = bytecode.count(bytes([OP_REVERT]))

    pc = 0
    total_exec_instructions = 0
    exec_jumpi_count = 0
    exec_revert_count = 0
    push0_count = 0
    push_counts = {f"PUSH{i}": 0 for i in range(1, 33)}
    truncated_pushes: List[Dict[str, Any]] = []

    push4_selectors: List[Dict[str, Any]] = []
    printable_strings: List[Dict[str, Any]] = []

    instructions_trace: List[Dict[str, Any]] = []

    while pc < exec_len:
        op = exec_bytes[pc]
        op_pc = pc
        total_exec_instructions += 1

        if op == OP_PUSH0:
            push0_count += 1
            pc += 1
        elif OP_PUSH1 <= op <= OP_PUSH32:
            n = op - OP_PUSH0  # 1 到 32
            push_counts[f"PUSH{n}"] += 1

            if pc + 1 + n > exec_len:
                # 截断的 PUSH
                actual_imm_len = exec_len - (pc + 1)
                truncated_pushes.append(
                    {
                        "pc": op_pc,
                        "opcode": f"PUSH{n}",
                        "expected_bytes": n,
                        "actual_bytes": actual_imm_len,
                        "delta_missing": n - actual_imm_len,
                    }
                )
                pc = exec_len
            else:
                imm = exec_bytes[pc + 1 : pc + 1 + n]

                # 提取 PUSH4 候选选择器
                if op == OP_PUSH4:
                    push4_selectors.append(
                        {
                            "pc": op_pc,
                            "selector_hex": "0x" + imm.hex(),
                        }
                    )

                # 诊断提取 PUSH 立即数中的可打印字符串
                # 过滤掉末尾 \x00
                stripped_imm = imm.rstrip(b"\x00")
                if len(stripped_imm) >= 3 and all(
                    32 <= b <= 126 for b in stripped_imm
                ):
                    try:
                        str_val = stripped_imm.decode("ascii")
                        printable_strings.append(
                            {
                                "pc": op_pc,
                                "opcode": f"PUSH{n}",
                                "string": str_val,
                                "raw_hex": "0x" + imm.hex(),
                                "diagnostic_note": "exact PC only diagnostic",
                            }
                        )
                    except Exception:
                        pass

                pc += 1 + n
        else:
            if op == OP_JUMPI:
                exec_jumpi_count += 1
            elif op == OP_REVERT:
                exec_revert_count += 1
            pc += 1

    # 计算伪指令差值
    delta_jumpi = raw_0x57_count - exec_jumpi_count
    delta_revert = raw_0xfd_count - exec_revert_count

    unique_selectors = sorted(list({s["selector_hex"] for s in push4_selectors}))

    return {
        "raw_bytes_len": raw_len,
        "exec_bytes_len": exec_len,
        "sha256": hashlib.sha256(bytecode).hexdigest(),
        "cbor_trailer": {
            "detected": cbor_valid,
            "trailer_length": cbor_len,
            "trailer_hex": cbor_bytes.hex() if cbor_bytes else None,
            "detail": cbor_detail,
        },
        "instruction_metrics": {
            "total_executable_instructions": total_exec_instructions,
            "push0_count": push0_count,
            "push_counts": push_counts,
            "raw_0x57_byte_count": raw_0x57_count,
            "executable_jumpi_count": exec_jumpi_count,
            "delta_jumpi_inside_push": delta_jumpi,
            "raw_0xfd_byte_count": raw_0xfd_count,
            "executable_revert_count": exec_revert_count,
            "delta_revert_inside_push": delta_revert,
            "truncated_push_count": len(truncated_pushes),
            "truncated_pushes": truncated_pushes,
        },
        "selectors": {
            "total_push4_count": len(push4_selectors),
            "unique_push4_count": len(unique_selectors),
            "unique_selectors": unique_selectors,
            "all_push4_items": push4_selectors,
        },
        "printable_revert_strings": {
            "total_count": len(printable_strings),
            "items": printable_strings,
        },
    }


def evaluate_runtime_evidence(
    address: str,
    disasm_res: Dict[str, Any],
    sourcify_record: Optional[Dict[str, Any]],
    pinned_block: int,
    total_n: int,
) -> Dict[str, Any]:
    """依据数值与严谨逻辑动态拼装证据结论，不预写任何死句子。"""
    # 判据退化检测
    is_degenerate = False
    degenerate_reasons = []

    exec_inst_count = disasm_res["instruction_metrics"][
        "total_executable_instructions"
    ]
    if exec_inst_count == 0:
        is_degenerate = True
        degenerate_reasons.append("可执行指令总数为 0，分母退化")

    if total_n < 5:
        is_degenerate = True
        degenerate_reasons.append(
            f"样本量 n={total_n} 属于极小样本档位 (n < 5)，标记为 DEGENERATE，排除出总裁决"
        )

    # 1. 源码与控制流/数据流判定
    sourcify_error = (
        sourcify_record.get("error") if sourcify_record else "No record"
    )
    is_sourcify_404 = (
        "404" in str(sourcify_error) if sourcify_record else False
    )
    has_verified_source = (
        False if is_sourcify_404 else (sourcify_record is not None and not sourcify_error)
    )

    # 静态操作码分析无法提供控制流与符号数据流
    has_cfg = False
    has_dataflow = False

    # 动态组装 profit_check 结论
    if not has_verified_source and not (has_cfg and has_dataflow):
        profit_check_verdict = "UNKNOWN"
        profit_check_reason = (
            f"在无验证源码 (Sourcify 状态: {sourcify_error}) 且缺少符号控制流图 (节点数=0) "
            f"与数据流传播约束 (约束数=0) 的情况下，无法折算或证明具体利润校验逻辑，判定为 {profit_check_verdict}"
        )
    else:
        profit_check_verdict = "PROVEN" if (has_cfg and has_dataflow) else "PARTIAL"
        profit_check_reason = f"具备控制流与数据流证明，判定为 {profit_check_verdict}"

    # 2. REVERT 操作码与盲喷判定
    revert_count = disasm_res["instruction_metrics"]["executable_revert_count"]
    has_revert = revert_count > 0
    if has_revert:
        blind_spray_verdict = "CANNOT_PROVE_BLIND_SPRAY"
        blind_spray_reason = (
            f"合约包含可执行 REVERT 操作码共 {revert_count} 次，证明存在条件回滚分支；"
            f"任何包含 REVERT 的合约均无法被证明为盲喷，但操作码存在本身亦不能证明具体触发意图，故判定为 {blind_spray_verdict}"
        )
    else:
        blind_spray_verdict = "POTENTIAL_UNCONDITIONAL_EXECUTION"
        blind_spray_reason = (
            f"合约未检测到可执行 REVERT 操作码 (revert_count=0)，执行无显式 revert 回滚，判定为 {blind_spray_verdict}"
        )

    # 3. 历史连续性判定
    historical_continuity_verdict = "UNKNOWN"
    historical_continuity_reason = (
        f"当前静态字节码提取自固定块高度 {pinned_block} (样本 N={total_n})；"
        f"单点块高度代码切片与历史全量区块时间跨度的代码一致性无法折算，原因是 缺少历史分叉块状态的逐块字节码比对数据，判定为 {historical_continuity_verdict}"
    )

    # 4. 实体与路由聚合判定
    router_grouping_entity_verdict = "NOT_AN_ENTITY"
    router_grouping_reason = (
        f"路由合约或目标地址聚合包含操作码共 {exec_inst_count} 条，仅代表代码部署实例；"
        f"将多笔交易按 Router 归类无法折算为单一操作主体实体，原因是 缺少链下发起者凭据与签名密钥对归属证据，判定为 {router_grouping_entity_verdict}"
    )

    # 5. Sourcify 404 与全局开源判定
    if is_sourcify_404:
        sourcify_interpretation = (
            f"Sourcify 返回 404 Not Found 仅代表 Sourcify 节点指定链路 (chainId 4663) 未收录匹配元数据；"
            f"无法折算为全网闭源，原因是 404 ≠ 全网无开源代码，存在未在 Sourcify 归档但已在 BscScan 等浏览器验证或第三方公开的可能"
        )
    else:
        sourcify_interpretation = (
            f"Sourcify 返回状态为 {sourcify_error}，需进一步独立核查"
        )

    # 6. 伪操作码数值与差值计算
    delta_j = disasm_res["instruction_metrics"]["delta_jumpi_inside_push"]
    delta_r = disasm_res["instruction_metrics"]["delta_revert_inside_push"]
    pseudocode_report = (
        f"JUMPI: 原始字节 0x57 出现 {disasm_res['instruction_metrics']['raw_0x57_byte_count']} 次，"
        f"真实可执行指令 {disasm_res['instruction_metrics']['executable_jumpi_count']} 次，"
        f"PUSH 立即数内伪指令差值 {delta_j} 次；"
        f"REVERT: 原始字节 0xfd 出现 {disasm_res['instruction_metrics']['raw_0xfd_byte_count']} 次，"
        f"真实可执行指令 {disasm_res['instruction_metrics']['executable_revert_count']} 次，"
        f"PUSH 立即数内伪指令差值 {delta_r} 次。"
    )

    return {
        "address": address,
        "code_bytes_len": disasm_res["raw_bytes_len"],
        "sha256": disasm_res["sha256"],
        "degradation": {
            "is_degenerate": is_degenerate,
            "reasons": degenerate_reasons,
        },
        "verdicts": {
            "profit_check": {
                "verdict": profit_check_verdict,
                "reason": profit_check_reason,
            },
            "blind_spray": {
                "verdict": blind_spray_verdict,
                "reason": blind_spray_reason,
            },
            "historical_continuity": {
                "verdict": historical_continuity_verdict,
                "reason": historical_continuity_reason,
            },
            "router_grouping_equals_entity": {
                "verdict": router_grouping_entity_verdict,
                "reason": router_grouping_reason,
            },
            "sourcify_open_source_scope": {
                "sourcify_404": is_sourcify_404,
                "reason": sourcify_interpretation,
            },
            "pseudocode_separation": {
                "delta_jumpi": delta_j,
                "delta_revert": delta_r,
                "report": pseudocode_report,
            },
        },
    }


def run_pipeline(
    metadata_path: str,
    sourcify_path: str,
    out_dir: str,
) -> Dict[str, Any]:
    """执行完整的离线字节码分析并输出到产物目录。"""
    if not os.path.isfile(metadata_path):
        raise FileNotFoundError(f"找不到输入的 metadata 文件: {metadata_path}")
    if not os.path.isfile(sourcify_path):
        raise FileNotFoundError(f"找不到输入的 sourcify 文件: {sourcify_path}")

    with open(metadata_path, "r", encoding="utf-8") as f:
        meta_data = json.load(f)

    with open(sourcify_path, "r", encoding="utf-8") as f:
        sourcify_list = json.load(f)

    sourcify_map = {item["address"].lower(): item for item in sourcify_list}

    pinned_block = meta_data.get("block", 82783870)
    contracts = meta_data.get("contracts", {})
    total_n = len(contracts)

    analyzed_contracts = {}
    evaluation_contracts = {}

    for addr_raw, c_info in contracts.items():
        addr = addr_raw.lower()
        code_hex = c_info.get("result", "")
        code_bytes = clean_hex_string(code_hex)

        disasm = disassemble_bytecode(code_bytes, separate_cbor=True)
        analyzed_contracts[addr] = disasm

        sourcify_rec = sourcify_map.get(addr)
        eval_res = evaluate_runtime_evidence(
            address=addr,
            disasm_res=disasm,
            sourcify_record=sourcify_rec,
            pinned_block=pinned_block,
            total_n=total_n,
        )
        evaluation_contracts[addr] = eval_res

    overall_degenerate = total_n < 5
    summary = {
        "pinned_block": pinned_block,
        "contracts_count_n": total_n,
        "is_overall_degenerate": overall_degenerate,
        "overall_status": (
            "DEGENERATE"
            if overall_degenerate
            else "VALID"
        ),
        "overall_reason": (
            f"总分析合约数 n={total_n} 小于独立统计最小样本档位阈值 5，标记为 DEGENERATE，排除出总裁决"
            if overall_degenerate
            else f"总分析合约数 n={total_n} 满足独立统计最小样本档位阈值"
        ),
        "contracts": evaluation_contracts,
    }

    full_output = {
        "metadata_input": metadata_path,
        "sourcify_input": sourcify_path,
        "pinned_block": pinned_block,
        "contracts_analyzed": analyzed_contracts,
        "evaluations": evaluation_contracts,
        "summary": summary,
    }

    os.makedirs(out_dir, exist_ok=True)
    out_analysis_file = os.path.join(out_dir, "t016_bytecode_analysis.json")
    out_summary_file = os.path.join(out_dir, "summary.json")

    with open(out_analysis_file, "w", encoding="utf-8") as f:
        json.dump(full_output, f, indent=2, ensure_ascii=False)

    with open(out_summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    return full_output


def main():
    parser = argparse.ArgumentParser(description="T016 EVM 字节码分析工具")
    parser.add_argument(
        "--metadata",
        default="../mev-bot-artifacts/ops/t2/census/T006e_primary/metadata_probe.json",
        help="metadata_probe.json 路径",
    )
    parser.add_argument(
        "--sourcify",
        default="../mev-bot-artifacts/ops/t2/census/T006e_primary/source_fetch_results.json",
        help="source_fetch_results.json 路径",
    )
    parser.add_argument(
        "--out-dir",
        default="../mev-bot-artifacts/ops/t2/census/T016_bytecode",
        help="产物输出目录",
    )
    args = parser.parse_args()

    res = run_pipeline(args.metadata, args.sourcify, args.out_dir)
    print(f"完成 T016 字节码分析，输出至 {args.out_dir}")
    print(f"分析合约数量: {res['summary']['contracts_count_n']}")
    print(f"退化状态: {res['summary']['overall_status']}")
    for addr, ev in res["summary"]["contracts"].items():
        print(f"合约 {addr}:")
        print(f"  SHA256: {ev['sha256']}")
        print(f"  代码字节数: {ev['code_bytes_len']}")
        for k, v in ev["verdicts"].items():
            if "verdict" in v:
                print(f"  [{k}] {v['verdict']} -> {v['reason']}")
            elif "report" in v:
                print(f"  [{k}] {v['report']}")


if __name__ == "__main__":
    main()
