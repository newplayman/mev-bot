"""test_t016_bytecode.py: 离线字节码分析单元测试集

覆盖项：
1. opcodes inside PUSH (PUSH 立即数内伪操作码剥离与精确守恒)
2. zero opcode (PUSH0 操作码与 STOP 操作码)
3. truncated hex (奇数长度 hex 与截断 PUSH 立即数)
4. strict CBOR parsing / malformed CBOR rejection (包含 57fd 的元数据、canonical solc 与假 a2 拒绝)
5. input mutation dynamically changes counts & verdicts (输入变异动态翻转判据、0 指令退化)
6. diagnostic extraction (PUSH4 选择器与 PC 可打印字符串)
7. missing metadata handling (不编造默认 82783870，标记 UNKNOWN)
8. real two contracts pipeline regression (真实数据端到端测试与严格守恒验证)
"""

import os
import json
import pytest
from tools.chain_census.t016_bytecode import (
    clean_hex_string,
    detect_cbor_trailer,
    parse_strict_bounded_cbor_map,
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


def test_opcodes_inside_push_separation_and_conservation():
    """验证 PUSH 立即数内部的 0x57/0xfd 不计入真实可执行指令，且精确核算执行域守恒。"""
    # 构造字节码:
    # 0x60 0x57 -> PUSH1 0x57 (立即数包含 JUMPI)
    # 0x61 0xfd 0x57 -> PUSH2 0xfd57 (立即数包含 REVERT 和 JUMPI)
    # 0x57 -> 真实 JUMPI
    # 0xfd -> 真实 REVERT
    bytecode = bytes([OP_PUSH1, OP_JUMPI, OP_PUSH2, OP_REVERT, OP_JUMPI, OP_JUMPI, OP_REVERT])

    res = disassemble_bytecode(bytecode, separate_cbor=False)
    metrics = res["instruction_metrics"]
    audit = res["conservation_audit"]

    # 原始字节统计: 0x57 出现了 3 次, 0xfd 出现了 2 次
    assert metrics["raw_whole_0x57_count"] == 3
    assert metrics["raw_whole_0xfd_count"] == 2

    # 可执行指令统计: 只有最后 1 个 0x57 和 1 个 0xfd 是真实指令
    assert metrics["executable_jumpi_count"] == 1
    assert metrics["executable_revert_count"] == 1

    # PUSH 立即数内统计
    assert metrics["push_payload_0x57_count"] == 2
    assert metrics["push_payload_0xfd_count"] == 1

    # 无元数据剥离时，metadata 计数为 0
    assert metrics["metadata_0x57_count"] == 0
    assert metrics["metadata_0xfd_count"] == 0

    # 守恒律验证
    assert audit["jumpi_exec_conservation"] is True
    assert audit["jumpi_whole_conservation"] is True
    assert audit["revert_exec_conservation"] is True
    assert audit["revert_whole_conservation"] is True
    assert audit["exec_bytes_conservation"] is True
    assert audit["len_conservation"] is True


def test_zero_opcode_and_push0():
    """验证 PUSH0 (0x5f) 不消耗立即数，后续字节被作为独立指令正常执行；STOP (0x00) 正确识别。"""
    bytecode = bytes([OP_PUSH0, OP_JUMPI, OP_STOP, OP_PUSH0, OP_REVERT])

    res = disassemble_bytecode(bytecode, separate_cbor=False)
    metrics = res["instruction_metrics"]
    audit = res["conservation_audit"]

    assert metrics["push0_count"] == 2
    assert metrics["executable_jumpi_count"] == 1
    assert metrics["executable_revert_count"] == 1
    assert metrics["total_executable_instructions"] == 5
    assert metrics["push_payload_0x57_count"] == 0
    assert metrics["push_payload_0xfd_count"] == 0
    assert audit["exec_bytes_conservation"] is True


def test_truncated_hex_and_truncated_push():
    """验证奇数长度 hex 字符串与指令尾部截断 PUSH 的检测。"""
    with pytest.raises(ValueError, match="奇数"):
        clean_hex_string("0x600")

    with pytest.raises(ValueError, match="奇数"):
        clean_hex_string("abc")

    # 截断的 PUSH: PUSH3 (0x62) 期望 3 字节，但只给 2 字节包含 0x57 和 0xfd
    truncated_code = bytes([0x62, OP_JUMPI, OP_REVERT])
    res = disassemble_bytecode(truncated_code, separate_cbor=False)
    metrics = res["instruction_metrics"]

    assert metrics["truncated_push_count"] == 1
    tp = metrics["truncated_pushes"][0]
    assert tp["opcode"] == "PUSH3"
    assert tp["expected_bytes"] == 3
    assert tp["actual_bytes"] == 2
    assert tp["delta_missing"] == 1
    # 截断立即数内的 57/fd 仍归入 push_payload
    assert metrics["push_payload_0x57_count"] == 1
    assert metrics["push_payload_0xfd_count"] == 1
    assert metrics["executable_jumpi_count"] == 0
    assert metrics["executable_revert_count"] == 0


def test_cbor_trailer_strict_parsing_and_malformed_rejection():
    """验证严格 CBOR 解析：规范 solc 尾部通过、假 a2 夹具必 FAIL、包含 57fd 的元数据精确守恒。"""
    # 1. 规范 solc CBOR 尾部: a1 64 73 6f 6c 63 43 00 08 1a (len=10) + 000a (len=2)
    canonical_body = bytes.fromhex("a164736f6c634300081a")
    trailer_len = len(canonical_body)
    canonical_trailer = canonical_body + trailer_len.to_bytes(2, "big")
    code_with_canonical = bytes([OP_PUSH1, 0x01, OP_REVERT]) + canonical_trailer

    is_valid, t_len, t_bytes, detail = detect_cbor_trailer(code_with_canonical)
    assert is_valid is True
    assert t_len == len(canonical_trailer)
    assert t_bytes == canonical_trailer
    assert "候选" in detail

    res_canonical = disassemble_bytecode(code_with_canonical, separate_cbor=True)
    assert res_canonical["cbor_trailer"]["detected"] is True
    assert res_canonical["exec_bytes_len"] == 3
    assert res_canonical["metadata_bytes_len"] == len(canonical_trailer)

    # 2. 既有假 a2 夹具: b"\xa2ipfs1234" + 长度标头 必须失败 (FAIL)！
    fake_a2_body = bytes([0xA2]) + b"ipfs1234"
    fake_a2_trailer = fake_a2_body + len(fake_a2_body).to_bytes(2, "big")
    code_with_fake = bytes([OP_PUSH1, 0x01]) + fake_a2_trailer

    is_valid_fake, _, _, detail_fake = detect_cbor_trailer(code_with_fake)
    assert is_valid_fake is False
    assert "严格语法解析失败" in detail_fake

    # 3. 不定长 map (以 0xbf 开头) 必须失败
    indefinite_body = bytes([0xBF, 0x64, 0x73, 0x6F, 0x6C, 0x63, 0xFF])
    indefinite_trailer = indefinite_body + len(indefinite_body).to_bytes(2, "big")
    is_valid_indef, _, _, _ = detect_cbor_trailer(bytes(10) + indefinite_trailer)
    assert is_valid_indef is False

    # 4. 元数据中包含 0x57 与 0xfd 的情况：测试精确守恒
    # 构造有效 CBOR map: key="solc" (64736f6c63), value=bytes([0x57, 0xfd]) (4257fd)
    # map(1 pair): a1 64 73 6f 6c 63 42 57 fd -> 9 bytes
    body_with_57fd = bytes.fromhex("a164736f6c634257fd")
    trailer_with_57fd = body_with_57fd + len(body_with_57fd).to_bytes(2, "big")
    # 执行域: PUSH1 0x57 (push_payload 包含 1 个 57) + REVERT (真实 1 个 fd)
    exec_part = bytes([OP_PUSH1, OP_JUMPI, OP_REVERT])
    full_code = exec_part + trailer_with_57fd

    res_57fd = disassemble_bytecode(full_code, separate_cbor=True)
    m = res_57fd["instruction_metrics"]
    audit_57fd = res_57fd["conservation_audit"]

    # 全局统计
    assert m["raw_whole_0x57_count"] == 2  # 1 在 push payload, 1 在元数据
    assert m["raw_whole_0xfd_count"] == 2  # 1 在可执行 REVERT, 1 在元数据

    # 执行指令
    assert m["executable_jumpi_count"] == 0
    assert m["executable_revert_count"] == 1

    # PUSH 负荷
    assert m["push_payload_0x57_count"] == 1
    assert m["push_payload_0xfd_count"] == 0

    # 剥离元数据域
    assert m["metadata_0x57_count"] == 1
    assert m["metadata_0xfd_count"] == 1

    # 全局差值必须等于 push负荷 + 元数据
    assert m["delta_whole_minus_executable_jumpi"] == 2
    assert m["delta_whole_minus_executable_revert"] == 1

    # 严格守恒审计
    assert audit_57fd["jumpi_whole_conservation"] is True
    assert audit_57fd["revert_whole_conservation"] is True
    assert audit_57fd["jumpi_exec_conservation"] is True
    assert audit_57fd["revert_exec_conservation"] is True


def test_input_mutation_dynamically_changes_counts_and_verdicts():
    """验证输入变异动态改变指令统计与结论判定（无任何写死结论，机理推断统一 UNKNOWN）。"""
    # 基础代码：1 个 PUSH0 + 1 个 STOP
    base_code = bytes([OP_PUSH0, OP_STOP])
    disasm_0 = disassemble_bytecode(base_code, separate_cbor=False)
    eval_0 = evaluate_runtime_evidence(
        address="0x1111",
        disasm_res=disasm_0,
        sourcify_record={"error": "HTTP Error 404: Not Found"},
        pinned_block=82783870,
        total_n=2,
    )

    # 确定性 2 runtime disassembly 无 n<5 退化要求
    assert eval_0["degradation"]["is_degenerate"] is False
    assert eval_0["verdicts"]["blind_spray"]["verdict"] == "UNKNOWN"
    assert eval_0["verdicts"]["profit_check"]["verdict"] == "UNKNOWN"
    assert eval_0["verdicts"]["router_grouping_equals_entity"]["verdict"] == "UNKNOWN"

    # 变异：加入 3 个 REVERT
    mutated_code = base_code + bytes([OP_REVERT, OP_REVERT, OP_REVERT])
    disasm_mut = disassemble_bytecode(mutated_code, separate_cbor=False)
    eval_mut = evaluate_runtime_evidence(
        address="0x1111",
        disasm_res=disasm_mut,
        sourcify_record={"error": "HTTP Error 404: Not Found"},
        pinned_block=82783870,
        total_n=2,
    )
    assert disasm_mut["instruction_metrics"]["executable_revert_count"] == 3
    assert "3 次" in eval_mut["verdicts"]["blind_spray"]["reason"]

    # 变异：退化代码（0 指令 / 空字节码）
    disasm_empty = disassemble_bytecode(b"", separate_cbor=False)
    eval_empty = evaluate_runtime_evidence(
        address="0x0000",
        disasm_res=disasm_empty,
        sourcify_record=None,
        pinned_block=82783870,
        total_n=2,
    )
    assert eval_empty["degradation"]["is_degenerate"] is True
    assert any("分母退化" in r for r in eval_empty["degradation"]["reasons"])


def test_push4_selectors_and_revert_strings_diagnostic():
    """验证 PUSH4 选择器与可打印字符串提取的准确性。"""
    selector_bytes = bytes.fromhex("a9059cbb")
    string_bytes = b"transfer" + bytes(24)

    code = bytes([OP_PUSH4]) + selector_bytes + bytes([OP_PUSH32]) + string_bytes
    res = disassemble_bytecode(code, separate_cbor=False)

    assert res["selectors"]["total_push4_count"] == 1
    assert res["selectors"]["unique_selectors"] == ["0xa9059cbb"]

    assert res["printable_revert_strings"]["total_count"] == 1
    ps = res["printable_revert_strings"]["items"][0]
    assert ps["string"] == "transfer"
    assert ps["opcode"] == "PUSH32"
    assert ps["diagnostic_note"] == "exact PC only diagnostic"


def test_missing_metadata_handled_without_invented_default():
    """验证缺少 block 元数据时不编造默认 82783870，而标记为 UNKNOWN。"""
    eval_res = evaluate_runtime_evidence(
        address="0x2222",
        disasm_res=disassemble_bytecode(bytes([OP_STOP]), separate_cbor=False),
        sourcify_record=None,
        pinned_block="UNKNOWN",
        total_n=1,
    )
    assert "UNKNOWN" in eval_res["verdicts"]["historical_continuity"]["reason"]


def test_real_two_contracts_pipeline_and_conservation():
    """运行真实输入数据端到端测试，验证 2 个实际合约的严格守恒与 UNKNOWN 裁决（保留 mkdtemp 目录）。"""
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
    assert summary["is_overall_degenerate"] is False
    assert summary["overall_status"] == "VALID"

    c1 = "0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb"
    c2 = "0xc4dddf1ee0708dca794c9417f00398eb67497c78"
    assert c1 in summary["contracts"]
    assert c2 in summary["contracts"]

    # 合约 1: 具有严格合规 CBOR 尾部 53 字节，包含 1 个 0x57
    d1 = res["contracts_analyzed"][c1]
    assert d1["cbor_trailer"]["detected"] is True
    assert d1["metadata_bytes_len"] == 53
    assert d1["instruction_metrics"]["raw_whole_0x57_count"] == 402
    assert d1["instruction_metrics"]["metadata_0x57_count"] == 1
    assert d1["instruction_metrics"]["executable_jumpi_count"] == 393
    assert d1["instruction_metrics"]["push_payload_0x57_count"] == 8
    assert d1["instruction_metrics"]["raw_whole_0xfd_count"] == 160
    assert d1["instruction_metrics"]["metadata_0xfd_count"] == 0
    assert d1["instruction_metrics"]["executable_revert_count"] == 148
    assert d1["instruction_metrics"]["push_payload_0xfd_count"] == 12

    audit1 = d1["conservation_audit"]
    assert audit1["jumpi_whole_conservation"] is True
    assert audit1["revert_whole_conservation"] is True
    assert audit1["exec_bytes_conservation"] is True
    assert audit1["len_conservation"] is True

    # 合约 2: 尾部超长且非 CBOR，未剥离
    d2 = res["contracts_analyzed"][c2]
    assert d2["cbor_trailer"]["detected"] is False
    assert d2["metadata_bytes_len"] == 0
    assert d2["instruction_metrics"]["raw_whole_0x57_count"] == 870
    assert d2["instruction_metrics"]["executable_jumpi_count"] == 764
    assert d2["instruction_metrics"]["push_payload_0x57_count"] == 106
    assert d2["instruction_metrics"]["raw_whole_0xfd_count"] == 181
    assert d2["instruction_metrics"]["executable_revert_count"] == 88
    assert d2["instruction_metrics"]["push_payload_0xfd_count"] == 93

    audit2 = d2["conservation_audit"]
    assert audit2["jumpi_whole_conservation"] is True
    assert audit2["revert_whole_conservation"] is True
    assert audit2["exec_bytes_conservation"] is True
    assert audit2["len_conservation"] is True

    # 验证裁决全部为 UNKNOWN
    v1 = summary["contracts"][c1]["verdicts"]
    assert v1["profit_check"]["verdict"] == "UNKNOWN"
    assert v1["blind_spray"]["verdict"] == "UNKNOWN"
    assert v1["historical_continuity"]["verdict"] == "UNKNOWN"
    assert v1["router_grouping_equals_entity"]["verdict"] == "UNKNOWN"

    v2 = summary["contracts"][c2]["verdicts"]
    assert v2["profit_check"]["verdict"] == "UNKNOWN"
    assert v2["blind_spray"]["verdict"] == "UNKNOWN"
    assert v2["historical_continuity"]["verdict"] == "UNKNOWN"
    assert v2["router_grouping_equals_entity"]["verdict"] == "UNKNOWN"
