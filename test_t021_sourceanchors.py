"""
test_t021_sourceanchors.py
机械化源码物理引用与行号锚点核验工具单元测试集

【合规要求】
1. 禁止删除任何文件 (no unlink/rmtree/remove/rm/TemporaryDirectory cleanup; 夹具使用 mkdtemp 保留)。
2. 覆盖 changedhash / falseanchor / missingfile / duplicatepaths / smalln / permissionfacts 等场景。
3. 验证实际 10 行 Hook 合约机械审计结果与诊断指标。
4. 验证判据退化自动发现与隔离。
5. 验证禁止形容词替代计算与无预设写死结论句。
"""

import os
import re
import tempfile
import pytest

from tools.chain_census.t021_sourceanchors import (
    decode_v4_permissions,
    parse_ledger_markdown,
    audit_single_file,
    find_nearest_function_definition,
    evaluate_hook,
    run_full_audit,
    build_dynamic_verdict,
    V4_PERMISSION_BITS,
)


ARTIFACTS_ROOT = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts"
LEDGER_PATH = "../wt-census-t013-ledger/ops/tri3/T013c_TEN_HOOK_LEDGER_CN.md"
OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T021_sourceanchors"


def test_actual_10_hooks_audit():
    """
    针对实际 10 个 Hook 合约进行全量机械审计测试，验证真实诊断数据。
    """
    res = run_full_audit(
        ledger_path=LEDGER_PATH,
        artifacts_root=ARTIFACTS_ROOT,
        out_dir=OUT_DIR,
    )
    summary = res["summary"]
    contracts = res["contracts"]

    # 1. 验证合约总数与有效/退化样本分流
    assert summary["total_contracts_audited"] == 10
    assert summary["normal_samples_total"] == 10
    assert summary["normal_samples_passed"] < 10
    assert summary["normal_samples_failed"] > 0
    assert summary["degenerate_samples_count"] == 0

    # 2. 验证锚点总数与精准/偏移比对指标
    assert summary["anchors_total"] == 30
    assert summary["anchors_exact_matches"] == 24
    assert summary["anchors_mismatches"] == 6
    assert abs(summary["anchors_mismatch_rate"] - (6.0 / 30.0)) < 1e-6

    # 3. 验证 6 个确切锚点偏差被真实检出并记录偏移行数
    mismatches = []
    for c in contracts:
        for a in c["anchors_audit"]:
            if not a["exact_match"]:
                mismatches.append((c["address"][:8], a["function_name"], a["claimed_line"], a["nearest_actual_line"], a["delta_lines"]))

    assert len(mismatches) == 6
    # #2 0x08e525: beforeInitialize claimed L108, nearest L115, delta=+7
    assert ("0x08e525", "beforeInitialize()", 108, 115, 7) in mismatches
    # #4 0x06a889: beforeInitialize claimed L88, nearest L96, delta=+8
    assert ("0x06a889", "beforeInitialize()", 88, 96, 8) in mismatches
    # #5 0x1af626: _beforeSwap claimed L134, nearest L189, delta=+55
    assert ("0x1af626", "_beforeSwap()", 134, 189, 55) in mismatches
    # #5 0x1af626: _afterSwap claimed L165, nearest L208, delta=+43
    assert ("0x1af626", "_afterSwap()", 165, 208, 43) in mismatches
    # #6 0x594e8e: beforeInitialize claimed L108, nearest L115, delta=+7
    assert ("0x594e8e", "beforeInitialize()", 108, 115, 7) in mismatches
    # #10 0x4e3468: _beforeInitialize claimed L480, nearest L496, delta=+16
    assert ("0x4e3468", "_beforeInitialize()", 480, 496, 16) in mismatches

    # 4. 验证各 Hook 权限掩码与 Flags 解码数量
    mask_map = {c["address"]: (c["permissions"]["mask_hex"], c["permissions"]["flag_count"]) for c in contracts}
    assert mask_map["0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"] == ("0x2044", 3)
    assert mask_map["0x08e52564bad99e05a694b4809f397edca417a080"] == ("0x2080", 2)
    assert mask_map["0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"] == ("0x2088", 3)
    assert mask_map["0x06a889870c8f83640d6816319f72e2aa579b6080"] == ("0x2080", 2)
    assert mask_map["0x1af6269a7e53422406ff2410b8ed5590f610aacc"] == ("0x2acc", 7)
    assert mask_map["0x594e8e6281edf2d363a0293a50004cf868e7a080"] == ("0x2080", 2)
    assert mask_map["0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000"] == ("0x2000", 1)
    assert mask_map["0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc"] == ("0x1ddc", 9)
    assert mask_map["0xa4e6f5500e88691fdcb289aa0e99067481434880"] == ("0x880", 2)
    assert mask_map["0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544"] == ("0x2544", 5)


def test_changed_hash_detection():
    """
    验证篡改源文件内容后，哈希比对必然翻转为负 (sha256_match = False)，不接受粉饰。
    夹具目录使用 mkdtemp 保留，不执行任何 unlink/rmtree。
    """
    tmp_dir = tempfile.mkdtemp(prefix="t021_changed_hash_")
    hook_addr = "0x08e52564bad99e05a694b4809f397edca417a080"
    hook_dir = os.path.join(tmp_dir, "ops/t2/census/T006_verified_sources", hook_addr, "src")
    os.makedirs(hook_dir, exist_ok=True)

    fake_file_path = os.path.join(hook_dir, "FablesRamp.sol")
    with open(fake_file_path, "wb") as f:
        f.write(b"// Tampered source content\ncontract FablesRamp {}\n")

    fake_claim = {
        "rank": 2,
        "address": hook_addr,
        "contract_name": "FablesRamp (ERC20)",
        "claimed_lines": 82,
        "claimed_bytes": 4840,
        "claimed_sha256": "3277ad5c644158450c52191c9c6a1f073801c9461e57c7e9156f4ace6d267f6a",
        "claimed_mask": "0x2080",
        "claimed_main_path": f"ops/t2/census/T006_verified_sources/{hook_addr}/src/FablesRamp.sol",
        "sample_n": 578,
        "sample_status": "NORMAL",
        "anchors": [],
    }

    evaluated = evaluate_hook(fake_claim, artifacts_root=tmp_dir)
    assert evaluated["main_file_audit"]["sha256_match"] is False
    assert evaluated["contract_passed"] is False
    assert "物理SHA-256不一致" in evaluated["main_file_audit"]["verdict"]
    assert "结论为负" in evaluated["contract_overall_verdict"]


def test_false_anchor_detection():
    """
    验证虚假锚点行号场景下，能准确检出行号偏差并指出最近定义行号与偏移行数。
    """
    tmp_dir = tempfile.mkdtemp(prefix="t021_false_anchor_")
    hook_addr = "0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000"
    hook_dir = os.path.join(tmp_dir, "ops/t2/census/T006_verified_sources", hook_addr, "contracts")
    os.makedirs(hook_dir, exist_ok=True)

    fake_file_path = os.path.join(hook_dir, "ClankInitializationGuardHook.sol")
    content_lines = [
        "// SPDX-License-Identifier: MIT\n",
        "pragma solidity ^0.8.24;\n",
        "// Line 3 comment\n",
        "// Line 4 comment\n",
        "contract ClankInitializationGuardHook {\n",
        "    // Line 6\n",
        "    // Line 7\n",
        "    // Line 8\n",
        "    // Line 9\n",
        "    function beforeInitialize() external returns (bytes4) {\n",  # line 10
        "        return 0;\n",
        "    }\n",
    ]
    with open(fake_file_path, "w", encoding="utf-8") as f:
        f.writelines(content_lines)

    fake_claim = {
        "rank": 7,
        "address": hook_addr,
        "contract_name": "ClankInitializationGuardHook",
        "claimed_lines": len(content_lines),
        "claimed_bytes": sum(len(l.encode()) for l in content_lines),
        "claimed_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
        "claimed_mask": "0x2000",
        "claimed_main_path": f"ops/t2/census/T006_verified_sources/{hook_addr}/contracts/ClankInitializationGuardHook.sol",
        "sample_n": 84,
        "sample_status": "NORMAL",
        "anchors": [
            {
                "function_name": "beforeInitialize()",
                "relative_file": "contracts/ClankInitializationGuardHook.sol",
                "claimed_line": 3,  # 虚假声明在第 3 行，实际在第 10 行
                "description": "测试虚假锚点",
            }
        ],
    }

    evaluated = evaluate_hook(fake_claim, artifacts_root=tmp_dir)
    anch = evaluated["anchors_audit"][0]
    assert anch["exact_match"] is False
    assert anch["claimed_line"] == 3
    assert anch["nearest_actual_line"] == 10
    assert anch["delta_lines"] == 7
    assert "申报行号存在偏差" in anch["verdict"]
    assert "delta=+7 行" in anch["verdict"]


def test_missing_file_detection():
    """
    验证文件缺失时不崩溃，清晰标记 file_exists = False，偏移行数标为无法折算。
    """
    tmp_dir = tempfile.mkdtemp(prefix="t021_missing_file_")
    fake_claim = {
        "rank": 1,
        "address": "0x1111111111111111111111111111111111111111",
        "contract_name": "MissingHook",
        "claimed_lines": 100,
        "claimed_bytes": 1000,
        "claimed_sha256": "abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890",
        "claimed_mask": "0x2000",
        "claimed_main_path": "non_existent.sol",
        "sample_n": 50,
        "sample_status": "NORMAL",
        "anchors": [
            {
                "function_name": "beforeSwap()",
                "relative_file": "non_existent_anchor.sol",
                "claimed_line": 20,
                "description": "缺失文件测试",
            }
        ],
    }

    evaluated = evaluate_hook(fake_claim, artifacts_root=tmp_dir)
    assert evaluated["main_file_audit"]["file_exists"] is False
    assert evaluated["contract_passed"] is False
    assert "主源文件不存在" in evaluated["main_file_audit"]["verdict"]
    assert evaluated["anchors_audit"][0]["file_exists"] is False
    assert evaluated["anchors_audit"][0]["delta_lines"] is None
    assert "无法折算偏移行数" in evaluated["anchors_audit"][0]["verdict"]


def test_duplicate_paths():
    """
    验证多个锚点指向同一物理文件时，各项独立解析且互不干扰。
    例如在同一个合同样本中，对同一源码文件的不同行号进行多次引用，
    能够各自产出准确的实际行文本与偏移量。
    """
    tmp_dir = tempfile.mkdtemp(prefix="t021_dup_paths_")
    hook_addr = "0x2222222222222222222222222222222222222222"
    hook_dir = os.path.join(tmp_dir, "ops/t2/census/T006_verified_sources", hook_addr, "src")
    os.makedirs(hook_dir, exist_ok=True)

    shared_file = os.path.join(hook_dir, "SharedHook.sol")
    content = [
        "contract SharedHook {\n",
        "    function fnOne() external {}\n",  # line 2
        "    function fnTwo() external {}\n",  # line 3
        "}\n",
    ]
    with open(shared_file, "w", encoding="utf-8") as f:
        f.writelines(content)

    fake_claim = {
        "rank": 1,
        "address": hook_addr,
        "contract_name": "SharedHook",
        "claimed_lines": 4,
        "claimed_bytes": sum(len(l.encode()) for l in content),
        "claimed_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
        "claimed_mask": "0x0000",
        "claimed_main_path": f"ops/t2/census/T006_verified_sources/{hook_addr}/src/SharedHook.sol",
        "sample_n": 100,
        "sample_status": "NORMAL",
        "anchors": [
            {
                "function_name": "fnOne()",
                "relative_file": "src/SharedHook.sol",
                "claimed_line": 2,
                "description": "第一项引用",
            },
            {
                "function_name": "fnTwo()",
                "relative_file": "src/SharedHook.sol",  # 重复指向同一文件
                "claimed_line": 3,
                "description": "第二项引用",
            },
        ],
    }

    evaluated = evaluate_hook(fake_claim, artifacts_root=tmp_dir)
    assert len(evaluated["anchors_audit"]) == 2
    a1, a2 = evaluated["anchors_audit"]
    assert a1["exact_match"] is True
    assert a1["claimed_line"] == 2
    assert a1["nearest_actual_line"] == 2
    assert a2["exact_match"] is True
    assert a2["claimed_line"] == 3
    assert a2["nearest_actual_line"] == 3


def test_small_n_degeneracy():
    """
    历史交易小样本标记与确定性源码核验分离；n=2仍参与物理文件判断。
    """
    tmp_dir = tempfile.mkdtemp(prefix="t021_small_n_")
    fake_claim = {
        "rank": 9,
        "address": "0xa4e6f5500e88691fdcb289aa0e99067481434880",
        "contract_name": "ArrakisPrivateHook",
        "claimed_lines": 396,
        "claimed_bytes": 11568,
        "claimed_sha256": "440ba2097f6436c717c08775bc4d15246d41439bf7451d67076f952868c9dd53",
        "claimed_mask": "0x880",
        "sample_n": 2,  # n = 2 < 10
        "sample_status": "DEGENERATE",
        "anchors": [],
    }

    evaluated = evaluate_hook(fake_claim, artifacts_root=tmp_dir)
    assert evaluated["is_degenerate"] is False
    assert evaluated["empirical_sample_degenerate"] is True
    assert evaluated["sample_status"] == "NORMAL"
    assert "不因交易样本量而排除" in evaluated["degen_verdict"]
    assert evaluated["contract_passed"] is False  # Missing physical files still fail even when n=2.


def test_permission_v4_bit_decoding():
    """
    验证标准 Uniswap v4 14 位权限掩码解码算法的准确性与免责声明。
    """
    # 1. 0x0000 边界
    zero_dec = decode_v4_permissions("0x0000000000000000000000000000000000000000")
    assert zero_dec["mask_numeric"] == 0
    assert zero_dec["flag_count"] == 0
    assert len(zero_dec["decoded_flags"]) == 0

    # 2. 0x3fff 全满位 (14 位全部激活)
    full_dec = decode_v4_permissions("0x0000000000000000000000000000000000003fff")
    assert full_dec["mask_numeric"] == 0x3FFF
    assert full_dec["flag_count"] == 14
    assert len(full_dec["decoded_flags"]) == 14
    assert "BEFORE_INITIALIZE" in full_dec["decoded_flags"]
    assert "AFTER_REMOVE_LIQUIDITY_RETURNS_DELTA" in full_dec["decoded_flags"]

    # 3. 0x1ddc 复杂组合位 (9 项权限)
    ducat_dec = decode_v4_permissions("0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc")
    assert ducat_dec["mask_numeric"] == 0x1DDC
    assert ducat_dec["flag_count"] == 9
    expected_flags = [
        "AFTER_INITIALIZE",
        "BEFORE_ADD_LIQUIDITY",
        "AFTER_ADD_LIQUIDITY",
        "AFTER_REMOVE_LIQUIDITY",
        "BEFORE_SWAP",
        "AFTER_SWAP",
        "AFTER_DONATE",
        "BEFORE_SWAP_RETURNS_DELTA",
        "AFTER_SWAP_RETURNS_DELTA",
    ]
    assert ducat_dec["decoded_flags"] == expected_flags

    # 4. 验证免责声明已注入
    assert "addresspermissions not actual functionimplementation" in ducat_dec["disclaimer"]


def test_no_hardcoded_conclusion_sentences():
    """
    代码审查测试：验证 tools/chain_census/t021_sourceanchors.py 中禁止预先写死静态结论句子。
    所有结论句子均必须包含插值模板或由判据函数拼装。
    """
    code_path = "tools/chain_census/t021_sourceanchors.py"
    with open(code_path, "r", encoding="utf-8") as f:
        code_text = f.read()

    # 验证动态拼装器存在
    assert "build_dynamic_verdict" in code_text
    assert "delta=" in code_text
    # 验证禁止写死固定的假阳性结论短语
    forbidden_static_phrases = [
        "所有源文件哈希完全正确无误",
        "验证全部通过，系统稳健",
        "源码验证无任何偏差",
        "全部锚点精准匹配",
    ]
    for phrase in forbidden_static_phrases:
        assert phrase not in code_text, f"发现预先写死的结论短语: {phrase}"


def test_no_adjective_without_calculation():
    """
    验证任何形容词（一致 / 不一致 / 偏差 / 吻合）必须紧跟数值或差值 (delta)。
    """
    res = run_full_audit(
        ledger_path=LEDGER_PATH,
        artifacts_root=ARTIFACTS_ROOT,
        out_dir=OUT_DIR,
    )
    for c in res["contracts"]:
        verdict = c["contract_overall_verdict"]
        # 若出现 "吻合" 或 "一致"，必须包含数值
        if "吻合" in verdict or "一致" in verdict:
            assert "delta" in verdict or "匹配=True" in verdict

        for a in c["anchors_audit"]:
            a_verdict = a["verdict"]
            if "一致" in a_verdict or "偏差" in a_verdict:
                assert "delta=" in a_verdict
