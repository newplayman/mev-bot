"""test_t016_bytecode.py: 离线字节码分析单元测试集

覆盖项：
1. opcodes inside PUSH (PUSH 立即数内的伪操作码过滤与差值计算)
2. zero opcode (PUSH0 操作码行为与 STOP 操作码)
3. truncated hex (奇数长度 hex 检测与截断 PUSH 立即数检测)
4. dead metadata / CBOR trailer separation (严格长度与边界分离)
5. input mutation dynamically changes counts & verdicts (输入变异动态翻转判据)
6. real artifacts pipeline regression (真实数据端到端测试)
"""

import os
import json
import pytest
from tools.chain_census.t016_bytecode import (
    clean_hex_string,
    detect_cbor_trailer,
    disassemble_bytecode,
    evaluate_runtime_evidence,
    run_pipeline,
    OP_PUSH0,
    OP_PUSH1,
    OP_PUSH2,
    OP_PUSH4,
    OP_PUSH32,
    OP_JUMPI,
    OP_REVERT,
    OP_STOP,
)


def test_opcodes_inside_push_separation():
    """验证 PUSH 立即数内部的 0x57/0xfd 不计入真实可执行指令，且精确计算差值。"""
    # 构造字节码:
    # 0x60 0x57 -> PUSH1 0x57 (立即数包含 JUMPI)
    # 0x61 0xfd 0x57 -> PUSH2 0xfd57 (立即数包含 REVERT 和 JUMPI)
    # 0x57 -> 真实 JUMPI
    # 0xfd -> 真实 REVERT
    bytecode = bytes([OP_PUSH1, OP_JUMPI, OP_PUSH2, OP_REVERT, OP_JUMPI, OP_JUMPI, OP_REVERT])

    res = disassemble_bytecode(bytecode, separate_cbor=False)
    metrics = res["instruction_metrics"]

    # 原始字节统计: 0x57 出现了 3 次, 0xfd 出现了 2 次
    assert metrics["raw_0x57_byte_count"] == 3
    assert metrics["raw_0xfd_byte_count"] == 2

    # 可执行指令统计: 只有最后 1 个 0x57 和 1 个 0xfd 是真实指令
    assert metrics["executable_jumpi_count"] == 1
    assert metrics["executable_revert_count"] == 1

    # 差值: PUSH 立即数内部伪操作码数量
    assert metrics["delta_jumpi_inside_push"] == 2
    assert metrics["delta_revert_inside_push"] == 1


def test_zero_opcode_and_push0():
    """验证 PUSH0 (0x5f) 不消耗立即数，后续字节被作为独立指令正常执行；STOP (0x00) 正确识别。"""
    # 构造:
    # 0x5f -> PUSH0 (消耗 0 字节立即数)
    # 0x57 -> JUMPI (真实执行)
    # 0x00 -> STOP
    # 0x5f -> PUSH0
    # 0xfd -> REVERT (真实执行)
    bytecode = bytes([OP_PUSH0, OP_JUMPI, OP_STOP, OP_PUSH0, OP_REVERT])

    res = disassemble_bytecode(bytecode, separate_cbor=False)
    metrics = res["instruction_metrics"]

    assert metrics["push0_count"] == 2
    assert metrics["executable_jumpi_count"] == 1
    assert metrics["executable_revert_count"] == 1
    assert metrics["total_executable_instructions"] == 5
    assert metrics["delta_jumpi_inside_push"] == 0
    assert metrics["delta_revert_inside_push"] == 0


def test_truncated_hex_and_truncated_push():
    """验证奇数长度 hex 字符串与指令尾部截断 PUSH 的检测。"""
    # 1. 奇数长度 hex 触发异常
    with pytest.raises(ValueError, match="奇数"):
        clean_hex_string("0x600")

    with pytest.raises(ValueError, match="奇数"):
        clean_hex_string("abc")

    # 2. 截断的 PUSH: PUSH3 (0x62) 期望 3 字节，但只给 2 字节
    truncated_code = bytes([0x62, 0xAA, 0xBB])
    res = disassemble_bytecode(truncated_code, separate_cbor=False)
    metrics = res["instruction_metrics"]

    assert metrics["truncated_push_count"] == 1
    tp = metrics["truncated_pushes"][0]
    assert tp["opcode"] == "PUSH3"
    assert tp["expected_bytes"] == 3
    assert tp["actual_bytes"] == 2
    assert tp["delta_missing"] == 1


def test_cbor_trailer_separation_and_dead_metadata():
    """验证严格长度有效时的 CBOR 尾部分离，以及超长/非法/死元数据的判定。"""
    # 1. 有效 CBOR 尾部
    # 构造尾部: 0xa2 (CBOR map) + 8 字节数据 + 2 字节长度 (0x0009)
    metadata_body = bytes([0xA2]) + b"ipfs1234"
    cbor_len = len(metadata_body)  # 9
    len_bytes = cbor_len.to_bytes(2, "big")
    cbor_trailer = metadata_body + len_bytes

    exec_code = bytes([OP_PUSH1, 0x01, OP_REVERT])
    full_bytecode = exec_code + cbor_trailer

    is_valid, t_len, t_bytes, detail = detect_cbor_trailer(full_bytecode)
    assert is_valid is True
    assert t_len == len(cbor_trailer)
    assert t_bytes == cbor_trailer

    # 分离后的反汇编仅解析 exec_code
    res = disassemble_bytecode(full_bytecode, separate_cbor=True)
    assert res["cbor_trailer"]["detected"] is True
    assert res["exec_bytes_len"] == len(exec_code)
    assert res["instruction_metrics"]["executable_revert_count"] == 1

    # 2. 无效尾部: 声明长度超过总字节码长度
    invalid_len_trailer = bytes([OP_PUSH1, 0x01, 0xFF, 0xFF])  # 长度 65535 > 4
    is_valid_inv, _, _, detail_inv = detect_cbor_trailer(invalid_len_trailer)
    assert is_valid_inv is False
    assert "超出字节码总长度" in detail_inv

    # 3. 超大长度 (超过 MAX_CBOR_METADATA_LEN=1024)
    huge_len = (2000).to_bytes(2, "big")
    huge_trailer = bytes(3000) + huge_len
    is_valid_huge, _, _, detail_huge = detect_cbor_trailer(huge_trailer)
    assert is_valid_huge is False
    assert "超过元数据上限阈值" in detail_huge

    # 4. 首字节非 CBOR map 范围 (例如 0xfc)
    non_cbor_body = bytes([0xFC]) + b"abcdef"
    non_cbor_trailer = non_cbor_body + (len(non_cbor_body)).to_bytes(2, "big")
    is_valid_non, _, _, detail_non = detect_cbor_trailer(bytes(20) + non_cbor_trailer)
    assert is_valid_non is False
    assert "不在标准 CBOR map 编码范围" in detail_non


def test_input_mutation_dynamically_changes_counts_and_verdicts():
    """验证输入变异动态改变指令统计与结论判定（无任何写死结论）。"""
    # 基础代码：无 REVERT
    base_code = bytes([OP_PUSH1, 0x01, OP_PUSH0, OP_STOP])
    disasm_0 = disassemble_bytecode(base_code, separate_cbor=False)
    eval_0 = evaluate_runtime_evidence(
        address="0x1111",
        disasm_res=disasm_0,
        sourcify_record={"error": "HTTP Error 404: Not Found"},
        pinned_block=82783870,
        total_n=10,
    )

    # 无 REVERT 时，blind_spray 判定为 POTENTIAL_UNCONDITIONAL_EXECUTION
    assert disasm_0["instruction_metrics"]["executable_revert_count"] == 0
    assert eval_0["verdicts"]["blind_spray"]["verdict"] == "POTENTIAL_UNCONDITIONAL_EXECUTION"
    assert "revert_count=0" in eval_0["verdicts"]["blind_spray"]["reason"]

    # 变异代码：追加 2 个 REVERT
    mutated_code = base_code + bytes([OP_REVERT, OP_REVERT])
    disasm_mut = disassemble_bytecode(mutated_code, separate_cbor=False)
    eval_mut = evaluate_runtime_evidence(
        address="0x1111",
        disasm_res=disasm_mut,
        sourcify_record={"error": "HTTP Error 404: Not Found"},
        pinned_block=82783870,
        total_n=10,
    )

    # 结论随数据翻转为 CANNOT_PROVE_BLIND_SPRAY，且包含真实计数 2
    assert disasm_mut["instruction_metrics"]["executable_revert_count"] == 2
    assert eval_mut["verdicts"]["blind_spray"]["verdict"] == "CANNOT_PROVE_BLIND_SPRAY"
    assert "2 次" in eval_mut["verdicts"]["blind_spray"]["reason"]

    # 变异样本量：total_n 从 10 变为 2 (退化档位)
    eval_degen = evaluate_runtime_evidence(
        address="0x1111",
        disasm_res=disasm_mut,
        sourcify_record={"error": "HTTP Error 404: Not Found"},
        pinned_block=82783870,
        total_n=2,
    )
    assert eval_degen["degradation"]["is_degenerate"] is True
    assert "极小样本档位" in eval_degen["degradation"]["reasons"][0]


def test_push4_selectors_and_revert_strings_diagnostic():
    """验证 PUSH4 选择器与可打印字符串提取的准确性。"""
    # 构造:
    # PUSH4 0xa9059cbb (transfer 选择器)
    # PUSH32 'transfer\x00...'
    selector_bytes = bytes.fromhex("a9059cbb")
    string_bytes = b"transfer" + bytes(24)  # 32 字节

    code = bytes([OP_PUSH4]) + selector_bytes + bytes([OP_PUSH32]) + string_bytes
    res = disassemble_bytecode(code, separate_cbor=False)

    assert res["selectors"]["total_push4_count"] == 1
    assert res["selectors"]["unique_selectors"] == ["0xa9059cbb"]

    assert res["printable_revert_strings"]["total_count"] == 1
    ps = res["printable_revert_strings"]["items"][0]
    assert ps["string"] == "transfer"
    assert ps["opcode"] == "PUSH32"
    assert ps["diagnostic_note"] == "exact PC only diagnostic"


def test_real_pipeline_execution():
    """运行真实输入数据端到端测试，验证产物生成与退化标志（保留 mkdtemp 目录，不删除任何文件）。"""
    import tempfile
    meta_path = "../mev-bot-artifacts/ops/t2/census/T006e_primary/metadata_probe.json"
    sourcify_path = "../mev-bot-artifacts/ops/t2/census/T006e_primary/source_fetch_results.json"
    temp_dir = tempfile.mkdtemp(prefix="t016_test_fixtures_")
    out_dir = os.path.join(temp_dir, "T016_test_out")

    res = run_pipeline(meta_path, sourcify_path, out_dir)

    assert os.path.exists(os.path.join(out_dir, "t016_bytecode_analysis.json"))
    assert os.path.exists(os.path.join(out_dir, "summary.json"))

    summary = res["summary"]
    assert summary["contracts_count_n"] == 2
    assert summary["is_overall_degenerate"] is True
    assert summary["overall_status"] == "DEGENERATE"

    # 验证 2 个实际合约地址
    c1 = "0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb"
    c2 = "0xc4dddf1ee0708dca794c9417f00398eb67497c78"
    assert c1 in summary["contracts"]
    assert c2 in summary["contracts"]

    # 验证数值差值与 UNKNOWN 裁决
    v1 = summary["contracts"][c1]["verdicts"]
    assert v1["profit_check"]["verdict"] == "UNKNOWN"
    assert v1["blind_spray"]["verdict"] == "CANNOT_PROVE_BLIND_SPRAY"
    assert v1["pseudocode_separation"]["delta_jumpi"] == 9
    assert v1["pseudocode_separation"]["delta_revert"] == 12

    v2 = summary["contracts"][c2]["verdicts"]
    assert v2["profit_check"]["verdict"] == "UNKNOWN"
    assert v2["blind_spray"]["verdict"] == "CANNOT_PROVE_BLIND_SPRAY"
    assert v2["pseudocode_separation"]["delta_jumpi"] == 106
    assert v2["pseudocode_separation"]["delta_revert"] == 93
