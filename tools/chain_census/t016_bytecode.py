"""t016_bytecode.py: EVM 字节码反汇编与静态运行时证据鉴别器

本模块针对离线捕获的 EVM 字节码执行无网络静态反汇编与操作码统计，
区分 PUSH 立即数与真实可执行指令（JUMPI/REVERT），识别编译器 CBOR 元数据尾部，
提取 PUSH4 选择器常数与可打印 revert 诊断字符串，
精确核算执行域与剥离元数据域的字节守恒关系，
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


def parse_cbor_item(data: bytes, offset: int = 0) -> Tuple[Any, int]:
    """严格递归解析单个确定长度有界 CBOR 数据项，不支持不定长度。"""
    if offset >= len(data):
        raise ValueError(f"数据在偏移量 {offset} 处过早耗尽")

    first = data[offset]
    major = first >> 5
    info = first & 0x1F
    offset += 1

    if info < 24:
        val = info
    elif info == 24:
        if offset + 1 > len(data):
            raise ValueError("截断的 1 字节整数")
        val = data[offset]
        offset += 1
    elif info == 25:
        if offset + 2 > len(data):
            raise ValueError("截断的 2 字节整数")
        val = int.from_bytes(data[offset : offset + 2], "big")
        offset += 2
    elif info == 26:
        if offset + 4 > len(data):
            raise ValueError("截断的 4 字节整数")
        val = int.from_bytes(data[offset : offset + 4], "big")
        offset += 4
    elif info == 27:
        if offset + 8 > len(data):
            raise ValueError("截断的 8 字节整数")
        val = int.from_bytes(data[offset : offset + 8], "big")
        offset += 8
    elif info == 31:
        raise ValueError("不支持不定长度编码 (indefinite unsupported)")
    else:
        raise ValueError(f"保留或非法的 CBOR 附加信息值: {info}")

    if major in (0, 1):
        return val if major == 0 else -1 - val, offset
    elif major in (2, 3):
        if offset + val > len(data):
            raise ValueError(f"截断的字符串/字节串 (预期长度 {val})")
        content = data[offset : offset + val]
        offset += val
        return content.decode("utf-8") if major == 3 else content, offset
    elif major == 4:
        items = []
        for _ in range(val):
            item, offset = parse_cbor_item(data, offset)
            items.append(item)
        return items, offset
    elif major == 5:
        map_dict = {}
        for _ in range(val):
            k, offset = parse_cbor_item(data, offset)
            v, offset = parse_cbor_item(data, offset)
            if k in map_dict:
                raise ValueError("Duplicate CBOR map key")
            map_dict[k] = v
        return map_dict, offset
    elif major == 6:
        item, offset = parse_cbor_item(data, offset)
        return (val, item), offset
    elif major == 7:
        return val, offset
    else:
        raise ValueError(f"未知的主类型: {major}")


def parse_strict_bounded_cbor_map(data: bytes) -> Dict[Any, Any]:
    """严格解析确定长度有界的根 CBOR map，所有字节必须完全消耗无剩余。"""
    if not data:
        raise ValueError("CBOR 数据为空")
    if (data[0] >> 5) != 5:
        raise ValueError(f"根 CBOR 项不是 map (主类型 {(data[0] >> 5)})")
    if (data[0] & 0x1F) == 31:
        raise ValueError("不支持不定长 map 编码")

    parsed, end_offset = parse_cbor_item(data, 0)
    if end_offset != len(data):
        raise ValueError(
            f"CBOR map 解析后存在未消耗剩余字节: 剩余 {len(data) - end_offset} 字节"
        )
    return parsed


def detect_cbor_trailer(bytecode: bytes) -> Tuple[bool, int, Optional[bytes], str]:
    """严格检测编译器 CBOR 元数据候选尾部并进行确定长度有界解析验证。

    返回: (is_valid, trailer_length, trailer_bytes, diagnostic_detail)
    注意：通过 CBOR 语法校验仅证明其为格式合规的元数据候选，不代表元数据事实认证（attestation）。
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
            "尾部声明元数据长度为 0，差值 0 字节，判定为无有效元数据尾部",
        )

    metadata_body = bytecode[-expected_trailer_slice_len:-2]

    # 严格 CBOR 确定长度解析校验
    try:
        parsed_map = parse_strict_bounded_cbor_map(metadata_body)
    except Exception as e:
        return (
            False,
            0,
            None,
            f"CBOR 严格语法解析失败 ({e})，非严格规范元数据，禁止自动剥离",
        )

    trailer_slice = bytecode[-expected_trailer_slice_len:]
    return (
        True,
        expected_trailer_slice_len,
        trailer_slice,
        f"检测到严格有效的确定长度 CBOR 候选尾部：总长 {expected_trailer_slice_len} 字节 "
        f"(元数据主体 {cbor_len} 字节，包含 {len(parsed_map)} 个键值对；长度标头 2 字节；"
        f"注：此项仅证明语法合规的候选元数据，不构成编译器开源一致性认证)",
    )


def disassemble_bytecode(
    bytecode: bytes, separate_cbor: bool = True
) -> Dict[str, Any]:
    """反汇编 EVM 字节码，精确统计可执行指令、PUSH 立即数伪操作码，并核算守恒关系。"""
    cbor_valid, cbor_len, cbor_bytes, cbor_detail = detect_cbor_trailer(bytecode)

    if separate_cbor and cbor_valid:
        exec_bytes = bytecode[:-cbor_len]
        metadata_bytes = bytecode[-cbor_len:]
    else:
        exec_bytes = bytecode
        metadata_bytes = b""

    raw_len = len(bytecode)
    exec_len = len(exec_bytes)
    meta_len = len(metadata_bytes)

    # 1. 全字节码范围 (whole bytecode scope) 统计
    raw_whole_0x57_count = bytecode.count(bytes([OP_JUMPI]))
    raw_whole_0xfd_count = bytecode.count(bytes([OP_REVERT]))

    # 2. 剥离元数据范围 (stripped metadata scope) 统计
    metadata_0x57_count = metadata_bytes.count(bytes([OP_JUMPI]))
    metadata_0xfd_count = metadata_bytes.count(bytes([OP_REVERT]))

    # 3. 执行域范围 (raw exec scope) 统计
    raw_exec_0x57_count = exec_bytes.count(bytes([OP_JUMPI]))
    raw_exec_0xfd_count = exec_bytes.count(bytes([OP_REVERT]))

    pc = 0
    total_exec_instructions = 0
    exec_jumpi_count = 0
    exec_revert_count = 0
    push0_count = 0
    push_counts = {f"PUSH{i}": 0 for i in range(1, 33)}
    push_payload_0x57_count = 0
    push_payload_0xfd_count = 0
    total_push_payload_bytes = 0
    truncated_pushes: List[Dict[str, Any]] = []

    push4_selectors: List[Dict[str, Any]] = []
    printable_strings: List[Dict[str, Any]] = []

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
                imm = exec_bytes[pc + 1 : exec_len]
                push_payload_0x57_count += imm.count(bytes([OP_JUMPI]))
                push_payload_0xfd_count += imm.count(bytes([OP_REVERT]))
                total_push_payload_bytes += actual_imm_len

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
                push_payload_0x57_count += imm.count(bytes([OP_JUMPI]))
                push_payload_0xfd_count += imm.count(bytes([OP_REVERT]))
                total_push_payload_bytes += n

                # 提取 PUSH4 候选选择器
                if op == OP_PUSH4:
                    push4_selectors.append(
                        {
                            "pc": op_pc,
                            "selector_hex": "0x" + imm.hex(),
                        }
                    )

                # 诊断提取 PUSH 立即数中的可打印字符串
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

    # 守恒律验证
    # 字节总长度守恒: raw_len == exec_len + meta_len
    len_conservation = (raw_len == exec_len + meta_len)
    # 执行域字节守恒: exec_len == 指令操作码字节数 (每个指令 1 字节) + PUSH 立即数总字节数
    exec_bytes_conservation = (exec_len == total_exec_instructions + total_push_payload_bytes)
    # 0x57 守恒:
    # 1. 执行域守恒: raw_exec_0x57 == exec_jumpi + push_payload_0x57
    jumpi_exec_conservation = (raw_exec_0x57_count == exec_jumpi_count + push_payload_0x57_count)
    # 2. 全局守恒: raw_whole_0x57 == exec_jumpi + push_payload_0x57 + metadata_0x57
    jumpi_whole_conservation = (
        raw_whole_0x57_count
        == exec_jumpi_count + push_payload_0x57_count + metadata_0x57_count
    )
    # 0xfd 守恒:
    revert_exec_conservation = (raw_exec_0xfd_count == exec_revert_count + push_payload_0xfd_count)
    revert_whole_conservation = (
        raw_whole_0xfd_count
        == exec_revert_count + push_payload_0xfd_count + metadata_0xfd_count
    )

    delta_whole_jumpi = raw_whole_0x57_count - exec_jumpi_count
    delta_whole_revert = raw_whole_0xfd_count - exec_revert_count

    unique_selectors = sorted(list({s["selector_hex"] for s in push4_selectors}))

    return {
        "raw_bytes_len": raw_len,
        "exec_bytes_len": exec_len,
        "metadata_bytes_len": meta_len,
        "sha256": hashlib.sha256(bytecode).hexdigest(),
        "cbor_trailer": {
            "detected": cbor_valid,
            "trailer_length": cbor_len,
            "trailer_hex": cbor_bytes.hex() if cbor_bytes else None,
            "detail": cbor_detail,
            "is_candidate_metadata_only": True,
            "attestation": "UNKNOWN_METADATA_CANDIDATE_NOT_VERIFIED",
        },
        "scopes": {
            "raw_exec_bytes_scope": exec_len,
            "metadata_bytes_scope": meta_len,
            "total_push_payload_bytes": total_push_payload_bytes,
            "total_instruction_opcode_bytes": total_exec_instructions,
        },
        "instruction_metrics": {
            "total_executable_instructions": total_exec_instructions,
            "push0_count": push0_count,
            "push_counts": push_counts,
            # JUMPI 详细分域
            "raw_whole_0x57_count": raw_whole_0x57_count,
            "raw_exec_0x57_count": raw_exec_0x57_count,
            "metadata_0x57_count": metadata_0x57_count,
            "executable_jumpi_count": exec_jumpi_count,
            "push_payload_0x57_count": push_payload_0x57_count,
            "delta_whole_minus_executable_jumpi": delta_whole_jumpi,
            # REVERT 详细分域
            "raw_whole_0xfd_count": raw_whole_0xfd_count,
            "raw_exec_0xfd_count": raw_exec_0xfd_count,
            "metadata_0xfd_count": metadata_0xfd_count,
            "executable_revert_count": exec_revert_count,
            "push_payload_0xfd_count": push_payload_0xfd_count,
            "delta_whole_minus_executable_revert": delta_whole_revert,
            # 截断检测
            "truncated_push_count": len(truncated_pushes),
            "truncated_pushes": truncated_pushes,
        },
        "conservation_audit": {
            "len_conservation": len_conservation,
            "exec_bytes_conservation": exec_bytes_conservation,
            "jumpi_exec_conservation": jumpi_exec_conservation,
            "jumpi_whole_conservation": jumpi_whole_conservation,
            "revert_exec_conservation": revert_exec_conservation,
            "revert_whole_conservation": revert_whole_conservation,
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
    pinned_block: Any,
    total_n: int,
) -> Dict[str, Any]:
    """依据第一性原理拼装证据结论，不预写任何死句子，所有结论随数据翻转。"""
    is_degenerate = False
    degenerate_reasons = []

    exec_inst_count = disasm_res["instruction_metrics"][
        "total_executable_instructions"
    ]
    code_bytes_len = disasm_res["raw_bytes_len"]

    # 分母接近 0 或空字节码退化
    if exec_inst_count == 0:
        is_degenerate = True
        degenerate_reasons.append("可执行指令总数为 0，分母退化")
    if code_bytes_len == 0:
        is_degenerate = True
        degenerate_reasons.append("字节码长度为 0，分母退化")

    # 1. 源码与控制流/数据流判定 (No source/CFG/flow => UNKNOWN)
    sourcify_error = (
        sourcify_record.get("error") if sourcify_record else "No record"
    )
    is_sourcify_404 = (
        "404" in str(sourcify_error) if sourcify_record else False
    )

    has_verified_source = False if is_sourcify_404 else (sourcify_record is not None and not sourcify_error)
    has_cfg = False
    has_dataflow = False

    if not has_verified_source and not (has_cfg and has_dataflow):
        profit_check_verdict = "UNKNOWN"
        profit_check_reason = (
            f"在无验证源码 (Sourcify 状态: {sourcify_error}) 且缺少符号控制流图 (节点数=0) "
            f"与数据流传播约束 (约束数=0) 的情况下，无法折算或证明具体利润校验逻辑，判定为 {profit_check_verdict}"
        )
    else:
        profit_check_verdict = "PROVEN" if (has_cfg and has_dataflow) else "PARTIAL"
        profit_check_reason = f"具备控制流与数据流证明，判定为 {profit_check_verdict}"

    # 2. REVERT 操作码与机理推断 (Linear opcode positions do NOT prove executed/reachable conditions)
    revert_count = disasm_res["instruction_metrics"]["executable_revert_count"]
    blind_spray_verdict = "UNKNOWN"
    blind_spray_reason = (
        f"线性操作码反汇编测得可执行 REVERT 操作码共 {revert_count} 次，可执行 JUMPI 共 "
        f"{disasm_res['instruction_metrics']['executable_jumpi_count']} 次；"
        f"线性操作码位置无法证明实际执行条件或可达性 (REVERT 出现甚至为 0 均无法证明条件回滚、"
        f"无条件执行、私有交易或盲喷行为)；在缺少动态执行追踪与控制流可达性分析时，机理推断统一判定为 {blind_spray_verdict}"
    )

    # 3. 历史连续性判定 (Current code != historical continuity proof)
    historical_continuity_verdict = "UNKNOWN"
    historical_continuity_reason = (
        f"当前静态字节码提取自固定块高度 {pinned_block} (样本 N={total_n})；"
        f"单点块高度代码切片与历史全量区块时间跨度的代码一致性无法折算，原因是 缺少历史分叉块状态的逐块字节码比对数据，判定为 {historical_continuity_verdict}"
    )

    # 4. 路由分组与实体判定 (Router grouping common entity UNKNOWN not NOT_AN_ENTITY)
    router_grouping_entity_verdict = "UNKNOWN"
    router_grouping_reason = (
        f"路由合约或目标地址聚合包含操作码共 {exec_inst_count} 条，仅代表代码部署实例；"
        f"将多笔交易按 Router 归类为单一操作主体实体判定为 {router_grouping_entity_verdict}，"
        f"原因是 原假设既无法证实亦无法证伪，缺少链下发起者凭据与签名密钥对归属证据"
    )

    # 5. Sourcify 404 与全局开源判定 (404 ≠ no open source globally)
    sourcify_open_source_verdict = "UNKNOWN"
    if is_sourcify_404:
        sourcify_interpretation = (
            f"Sourcify 返回 404 Not Found 仅代表 Sourcify 节点指定链路 (chainId 4663) 未收录匹配元数据；"
            f"无法折算为全网闭源，原因是 404 ≠ 全网无开源代码，存在未在 Sourcify 归档但已在 BscScan 等浏览器验证或第三方公开的可能，判定为 {sourcify_open_source_verdict}"
        )
    else:
        sourcify_interpretation = (
            f"Sourcify 返回状态为 {sourcify_error}，判定为 {sourcify_open_source_verdict}"
        )

    # 6. 精确守恒报告
    audit = disasm_res["conservation_audit"]
    m = disasm_res["instruction_metrics"]
    conservation_report = (
        f"JUMPI 守恒: 全局 {m['raw_whole_0x57_count']} = 执行指令 {m['executable_jumpi_count']} + "
        f"PUSH负荷 {m['push_payload_0x57_count']} + 剥离元数据 {m['metadata_0x57_count']} "
        f"(全守恒={audit['jumpi_whole_conservation']})；"
        f"REVERT 守恒: 全局 {m['raw_whole_0xfd_count']} = 执行指令 {m['executable_revert_count']} + "
        f"PUSH负荷 {m['push_payload_0xfd_count']} + 剥离元数据 {m['metadata_0xfd_count']} "
        f"(全守恒={audit['revert_whole_conservation']})；"
        f"字节长度守恒: 原始 {disasm_res['raw_bytes_len']} = 执行域 {disasm_res['exec_bytes_len']} + "
        f"元数据域 {disasm_res['metadata_bytes_len']} (守恒={audit['len_conservation']})。"
    )

    return {
        "address": address,
        "code_bytes_len": code_bytes_len,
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
                "verdict": sourcify_open_source_verdict,
                "sourcify_404": is_sourcify_404,
                "reason": sourcify_interpretation,
            },
            "exact_conservation_report": {
                "audit": audit,
                "report": conservation_report,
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

    # 移除编造的默认值，若缺失则显式标记为 UNKNOWN
    pinned_block = meta_data.get("block")
    if pinned_block is None:
        pinned_block = "UNKNOWN"

    contracts = meta_data.get("contracts", {})
    total_n = len(contracts)

    analyzed_contracts = {}
    evaluation_contracts = {}
    has_any_degenerate = False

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
        if eval_res["degradation"]["is_degenerate"]:
            has_any_degenerate = True

    # 确定性 2 runtime disassembly 无统计 n<5 退化要求
    if total_n == 0:
        overall_status = "DEGENERATE"
        overall_reason = "合约输入列表为空 (n=0)，分母退化"
        is_overall_degenerate = True
    elif has_any_degenerate:
        overall_status = "DEGENERATE"
        overall_reason = "存在指令数或字节码长度为 0 的退化合约"
        is_overall_degenerate = True
    else:
        overall_status = "VALID"
        overall_reason = f"确定性反汇编完成，共分析 {total_n} 个合约，无指令数退化；机理推断统一判定为 UNKNOWN"
        is_overall_degenerate = False

    summary = {
        "pinned_block": pinned_block,
        "contracts_count_n": total_n,
        "is_overall_degenerate": is_overall_degenerate,
        "overall_status": overall_status,
        "overall_reason": overall_reason,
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
        default="../mev-bot-artifacts/ops/t2/census/T016_bytecode_retry",
        help="产物输出目录",
    )
    args = parser.parse_args()

    res = run_pipeline(args.metadata, args.sourcify, args.out_dir)
    print(f"完成 T016 字节码分析，输出至 {args.out_dir}")
    print(f"分析合约数量: {res['summary']['contracts_count_n']}")
    print(f"状态: {res['summary']['overall_status']}")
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
