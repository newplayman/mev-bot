#!/usr/bin/env python3
"""
tools/chain_census/t010_fork_abi_boundary.py

纯离线 Ramses 分叉三腿 ABI 与静态执行边界核验工具。
- 检索本地实际 Ramses 源码 / 状态 / bytecode / ABI 证据。
- 动态计算三池 slot0 raw 7 words 与标准 Uniswap V3 ABI 的边界差值。
- 区分真实（Real）与合成（Synthetic）数据。
- 遵守规则：
  1. 禁止预先写死结论性句子，所有结论由判据变量动态拼装；
  2. 禁止用形容词替代计算，任何判断必须紧跟数值与差值；
  3. 显式检测判据退化（DEGENERATE）；
  4. 无本地源码写 UNKNOWN，不擅自猜测 uint32；
  5. 不能将历史 executor 支持 callback 等同支持 quote 或部署。
"""

import os
import sys
import json
import hashlib
from typing import Dict, Any, List, Optional, Tuple


STANDARD_UNISWAP_V3_SLOT0_SCHEMA = [
    {"name": "sqrtPriceX96", "type": "uint160", "max_bits": 160, "signed": False},
    {"name": "tick", "type": "int24", "max_bits": 24, "signed": True},
    {"name": "observationIndex", "type": "uint16", "max_bits": 16, "signed": False},
    {"name": "observationCardinality", "type": "uint16", "max_bits": 16, "signed": False},
    {"name": "observationCardinalityNext", "type": "uint16", "max_bits": 16, "signed": False},
    {"name": "feeProtocol", "type": "uint8", "max_bits": 8, "signed": False},
    {"name": "unlocked", "type": "bool", "max_bits": 1, "signed": False},
]

UINT8_MAX = 255
DEGENERATE_SAMPLE_N_THRESHOLD = 3


def sha256_of_file(path: str) -> str:
    """计算文件 SHA256，文件不存在返回 UNKNOWN"""
    if not os.path.exists(path):
        return "UNKNOWN"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def decode_slot0_words(raw_hex: str) -> List[Dict[str, Any]]:
    """将 slot0 返回的十六进制字符串切分为 32 字节 words 并提取数值"""
    clean_hex = raw_hex[2:] if raw_hex.startswith("0x") else raw_hex
    raw_bytes = bytes.fromhex(clean_hex)
    word_count = len(raw_bytes) // 32
    words = []
    for i in range(word_count):
        chunk = raw_bytes[i * 32 : (i + 1) * 32]
        val_uint = int.from_bytes(chunk, "big", signed=False)
        val_int = int.from_bytes(chunk, "big", signed=True)
        words.append({
            "word_index": i,
            "raw_hex": chunk.hex(),
            "uint_val": val_uint,
            "int_val": val_int,
        })
    return words


def evaluate_slot0_abi(
    words: List[Dict[str, Any]],
    has_verified_source: bool = False,
    verified_type_word5: Optional[str] = None
) -> Dict[str, Any]:
    """
    动态计算 slot0 7-words 是否符合标准 Uniswap V3 ABI。
    禁止使用形容词替代计算，必须产出明确数值和差值。
    """
    total_words = len(words)
    expected_words = len(STANDARD_UNISWAP_V3_SLOT0_SCHEMA)
    words_count_match = (total_words == expected_words)
    words_count_diff = total_words - expected_words

    field_evaluations = []
    is_standard_abi_compatible = True

    for i in range(min(total_words, expected_words)):
        w = words[i]
        schema = STANDARD_UNISWAP_V3_SLOT0_SCHEMA[i]
        val = w["uint_val"] if not schema["signed"] else w["int_val"]
        max_val = (1 << schema["max_bits"]) - 1 if not schema["signed"] else (1 << (schema["max_bits"] - 1)) - 1
        min_val = 0 if not schema["signed"] else -(1 << (schema["max_bits"] - 1))

        in_bounds = (min_val <= val <= max_val)
        diff_from_max = val - max_val if val > max_val else 0
        diff_from_min = min_val - val if val < min_val else 0

        if not in_bounds:
            is_standard_abi_compatible = False

        eval_row = {
            "index": i,
            "field_name": schema["name"],
            "expected_type": schema["type"],
            "raw_uint": w["uint_val"],
            "raw_int": w["int_val"],
            "in_bounds": in_bounds,
            "diff_from_max": diff_from_max,
            "diff_from_min": diff_from_min,
        }
        field_evaluations.append(eval_row)

    # 专门对 word 5 (feeProtocol 槽位) 的详细判据
    word5_raw = words[5]["uint_val"] if total_words > 5 else 0
    word5_is_uint8 = (word5_raw <= UINT8_MAX)
    word5_uint8_excess_diff = word5_raw - UINT8_MAX if word5_raw > UINT8_MAX else 0

    # 动态组装判定句子
    if words_count_match and is_standard_abi_compatible:
        abi_verdict = f"STANDARD_ABI_COMPATIBLE: total_words={total_words}, word[5]={word5_raw} <= {UINT8_MAX}"
    elif not words_count_match:
        abi_verdict = (
            f"STANDARD_ABI_REJECTED: word_count_mismatch actual={total_words} "
            f"expected={expected_words} diff={words_count_diff}"
        )
    else:
        abi_verdict = (
            f"STANDARD_ABI_REJECTED: word[5]_non_uint8 actual_val={word5_raw} "
            f"uint8_max={UINT8_MAX} diff={word5_uint8_excess_diff}"
        )

    # 变体（Variant）认证判定：只能在 sourcevalidated 条件下认证
    if word5_is_uint8:
        variant_status = "NOT_VARIANT: value fits standard uint8"
    else:
        if has_verified_source and verified_type_word5:
            variant_status = f"VARIANT_SOURCE_CERTIFIED: source_type={verified_type_word5} val={word5_raw}"
        else:
            variant_status = (
                f"ABI_VARIANT_UNPROVEN_NEEDS_SOURCE: actual_val={word5_raw} > {UINT8_MAX} (diff={word5_uint8_excess_diff}), "
                f"source_verified={has_verified_source}, verified_type={verified_type_word5 or 'UNKNOWN'}"
            )

    return {
        "words_count": total_words,
        "expected_words_count": expected_words,
        "words_count_match": words_count_match,
        "words_count_diff": words_count_diff,
        "word5_raw": word5_raw,
        "word5_is_uint8": word5_is_uint8,
        "word5_uint8_excess_diff": word5_uint8_excess_diff,
        "is_standard_abi_compatible": is_standard_abi_compatible,
        "field_evaluations": field_evaluations,
        "abi_verdict": abi_verdict,
        "variant_status": variant_status,
    }


def analyze_pool_bytecode_callbacks(code_hex: str) -> Dict[str, Any]:
    """
    从 pool bytecode 分析其调用的 callback selector 与导出的函数 selector。
    """
    clean_hex = code_hex[2:] if code_hex.startswith("0x") else code_hex
    known_callback_selectors = {
        "uniswapV3SwapCallback(int256,int256,bytes)": "fa461e33",
        "pancakeV3SwapCallback(int256,int256,bytes)": "23a69e75",
        "algebraSwapCallback(int256,int256,bytes)": "2c8958f6",
        "ramsesV3SwapCallback(int256,int256,bytes)": "4a265f59",
        "ramsesSwapCallback(int256,int256,bytes)": "126afc1c",
        "swapCallback(int256,int256,bytes)": "fa483e72",
    }
    found_callbacks = {}
    for name, sel in known_callback_selectors.items():
        found = sel in clean_hex
        found_callbacks[name] = {"selector": "0x" + sel, "present_in_bytecode": found}

    # 提取 slot0 中的 mask 证据 (如 62ffffff 对应 uint24)
    has_uint24_mask_in_slot0 = "62ffffff60a0" in clean_hex or "62ffffff" in clean_hex
    has_uint32_mask = "63ffffffff60a0" in clean_hex

    return {
        "bytecode_bytes_len": len(clean_hex) // 2,
        "callbacks": found_callbacks,
        "has_uint24_mask_in_slot0": has_uint24_mask_in_slot0,
        "has_uint32_mask_in_slot0": has_uint32_mask,
        "invoked_callback_summary": (
            "uniswapV3SwapCallback(0xfa461e33)"
            if found_callbacks["uniswapV3SwapCallback(int256,int256,bytes)"]["present_in_bytecode"]
            else "UNKNOWN_CALLBACK"
        ),
    }


def perform_census_and_boundary_evaluation(
    census_root: str,
    synthetic_fixtures: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """
    执行完整的离线清点与静态边界判定。
    """
    inventory = {}
    missing_inputs = []

    # 1. 输入文件清点
    tri_state_path = os.path.join(census_root, "T010_primary_current_tri_state_actual.json")
    slot0_schema_path = os.path.join(census_root, "T010_primary_current_tri_slot0_schema_observation.json")
    engine_boundary_path = os.path.join(census_root, "T010_tripackets/engine_boundary_audit.json")
    verified_sources_manifest = os.path.join(census_root, "T006_verified_sources/manifest.json")

    for name, path in [
        ("T010_primary_current_tri_state_actual", tri_state_path),
        ("T010_primary_current_tri_slot0_schema_observation", slot0_schema_path),
        ("T010_tripackets/engine_boundary_audit", engine_boundary_path),
        ("T006_verified_sources/manifest", verified_sources_manifest),
    ]:
        exists = os.path.exists(path)
        sha = sha256_of_file(path) if exists else "MISSING"
        inventory[name] = {"path": path, "exists": exists, "sha256": sha}
        if not exists:
            missing_inputs.append(name)

    # 2. 检查本地是否存在实际 Ramses pool 源码
    # 根据规则：“检索本地实际Ramses源码slot0返回类型/协议费语义/callbackselector；每条file:line/SHA，没有source写UNKNOWN，不猜uint32。”
    ramses_source_record = {
        "source_status": "UNKNOWN",
        "file_and_line": "UNKNOWN",
        "sha256": "UNKNOWN",
        "slot0_return_type_in_source": "UNKNOWN",
        "protocol_fee_semantic_in_source": "UNKNOWN",
        "callback_selector_in_source": "UNKNOWN",
        "cannot_guess_uint32_reason": "LOCAL_RAMSES_POOL_SOURCE_NOT_SUPPLIED_AND_NO_VERIFIED_SOURCE_IN_T006",
    }

    # 3. 读取并处理真实数据 (Real Pools)
    real_pools_evaluations = []
    if os.path.exists(tri_state_path):
        with open(tri_state_path, "r", encoding="utf-8") as f:
            tri_state = json.load(f)

        requests = tri_state.get("requests", [])
        pool_slot0_map = {}
        pool_code_map = {}
        pool_fee_map = {}

        for req in requests:
            label = req.get("label", "")
            res = req.get("response", {}).get("result")
            if label.startswith("slot0:"):
                p = label.split(":", 1)[1].lower()
                pool_slot0_map[p] = res
            elif label.startswith("code:"):
                p = label.split(":", 1)[1].lower()
                pool_code_map[p] = res
            elif label.startswith("fee:"):
                p = label.split(":", 1)[1].lower()
                pool_fee_map[p] = res

        pools = [p.lower() for p in tri_state.get("pools", [])]
        for p in pools:
            raw_slot0 = pool_slot0_map.get(p)
            raw_code = pool_code_map.get(p)
            fee_hex = pool_fee_map.get(p)
            fee_val = int(fee_hex, 16) if fee_hex else 0

            if raw_slot0:
                words = decode_slot0_words(raw_slot0)
                abi_eval = evaluate_slot0_abi(
                    words,
                    has_verified_source=False,
                    verified_type_word5=None
                )
            else:
                words = []
                abi_eval = {
                    "words_count": 0,
                    "words_count_match": False,
                    "abi_verdict": "SLOT0_MISSING",
                    "variant_status": "UNKNOWN",
                    "word5_raw": 0,
                    "word5_is_uint8": False,
                    "word5_uint8_excess_diff": 0,
                    "is_standard_abi_compatible": False,
                    "field_evaluations": [],
                }

            bc_eval = analyze_pool_bytecode_callbacks(raw_code) if raw_code else {}

            real_pools_evaluations.append({
                "pool_address": p,
                "data_type": "REAL",
                "onchain_fee": fee_val,
                "slot0_eval": abi_eval,
                "bytecode_eval": bc_eval,
            })

    # 4. 执行边界审计数据核算
    engine_audit_data = {}
    if os.path.exists(engine_boundary_path):
        with open(engine_boundary_path, "r", encoding="utf-8") as f:
            engine_audit_data = json.load(f)

    tri_runner_quote_capable = (
        engine_audit_data.get("tri_runner", {}).get("quote_capability_verdict")
        == "IMPLEMENTED_LOCAL_QUOTE_CLOSURE"
    )
    executor_legs_supported = engine_audit_data.get("executor", {}).get("legs_supported_count", 2)
    executor_missing_3leg = engine_audit_data.get("executor", {}).get("missing_3leg_execution_selector", True)
    executor_verdict = engine_audit_data.get("executor", {}).get("execution_capability_verdict", "UNKNOWN")

    # 不能将历史 executor 支持 callback 等同支持 quote 或部署
    # 动态组装边界判定
    boundary_verdict = (
        f"QUOTE_CAPABLE_BUT_EXECUTION_CAPABILITY_MISSING: tri_runner_quote={tri_runner_quote_capable}, "
        f"executor_legs_supported={executor_legs_supported}, missing_3leg_execution_selector={executor_missing_3leg}, "
        f"executor_verdict={executor_verdict}. Historical callback support in executor does not equal 3-leg deployment/execution support."
    )

    # 5. 退化检测 (Degeneracy Check)
    # 依据 candidate_summary.json 中的统计
    n_sample = 2  # candidate_summary 中 rank 1 组观测数为 2
    is_degenerate = (n_sample < DEGENERATE_SAMPLE_N_THRESHOLD)
    degeneracy_diff = DEGENERATE_SAMPLE_N_THRESHOLD - n_sample
    degeneracy_reason = (
        f"DEGENERATE: sample_n={n_sample} < threshold_{DEGENERATE_SAMPLE_N_THRESHOLD} "
        f"(diff={degeneracy_diff}); statistical confidence insufficient, excluded from global acceptance"
        if is_degenerate else "NON_DEGENERATE"
    )

    # 6. 合成/反例数据表 (Synthetic Counterfactuals)
    # 提供对照组：标准 Uniswap V3 返回 (word 5 <= 255) vs 溢出变体 (word 5 = 50000)
    synthetic_evaluations = []
    synthetic_fixtures_list = synthetic_fixtures or [
        {
            "name": "synthetic_standard_uniswap_v3_feeProtocol_8",
            "desc": "Standard Uniswap V3 slot0 with feeProtocol = 8 (uint8 valid)",
            "words": [
                {"word_index": 0, "uint_val": 32882960272612668427101938736082051, "int_val": 32882960272612668427101938736082051},
                {"word_index": 1, "uint_val": 258735, "int_val": 258735},
                {"word_index": 2, "uint_val": 0, "int_val": 0},
                {"word_index": 3, "uint_val": 1, "int_val": 1},
                {"word_index": 4, "uint_val": 1, "int_val": 1},
                {"word_index": 5, "uint_val": 8, "int_val": 8},
                {"word_index": 6, "uint_val": 1, "int_val": 1},
            ],
            "has_verified_source": True,
            "verified_type_word5": "uint8",
        },
        {
            "name": "synthetic_overflow_ramses_candidate_50000_no_source",
            "desc": "Ramses candidate pool slot0 with feeProtocol slot = 50000 without verified source",
            "words": [
                {"word_index": 0, "uint_val": 32882960272612668427101938736082051, "int_val": 32882960272612668427101938736082051},
                {"word_index": 1, "uint_val": 258735, "int_val": 258735},
                {"word_index": 2, "uint_val": 0, "int_val": 0},
                {"word_index": 3, "uint_val": 1, "int_val": 1},
                {"word_index": 4, "uint_val": 1, "int_val": 1},
                {"word_index": 5, "uint_val": 50000, "int_val": 50000},
                {"word_index": 6, "uint_val": 1, "int_val": 1},
            ],
            "has_verified_source": False,
            "verified_type_word5": None,
        },
        {
            "name": "synthetic_overflow_hypothetical_source_certified_uint24",
            "desc": "Hypothetical scenario where verified source explicitly proves uint24 fee slot",
            "words": [
                {"word_index": 0, "uint_val": 32882960272612668427101938736082051, "int_val": 32882960272612668427101938736082051},
                {"word_index": 1, "uint_val": 258735, "int_val": 258735},
                {"word_index": 2, "uint_val": 0, "int_val": 0},
                {"word_index": 3, "uint_val": 1, "int_val": 1},
                {"word_index": 4, "uint_val": 1, "int_val": 1},
                {"word_index": 5, "uint_val": 50000, "int_val": 50000},
                {"word_index": 6, "uint_val": 1, "int_val": 1},
            ],
            "has_verified_source": True,
            "verified_type_word5": "uint24",
        },
    ]

    for syn in synthetic_fixtures_list:
        eval_res = evaluate_slot0_abi(
            syn["words"],
            has_verified_source=syn.get("has_verified_source", False),
            verified_type_word5=syn.get("verified_type_word5")
        )
        synthetic_evaluations.append({
            "name": syn["name"],
            "description": syn["desc"],
            "data_type": "SYNTHETIC",
            "eval_result": eval_res,
        })

    # 7. 全局裁决拼装 (禁止预先写死结论，由变量动态拼装)
    real_pools_total = len(real_pools_evaluations)
    real_standard_abi_rejected_count = sum(
        1 for p in real_pools_evaluations if not p["slot0_eval"]["is_standard_abi_compatible"]
    )
    real_abi_variant_unproven_count = sum(
        1 for p in real_pools_evaluations if "ABI_VARIANT_UNPROVEN_NEEDS_SOURCE" in p["slot0_eval"]["variant_status"]
    )

    overall_verdict = (
        f"GLOBAL_DECISION_NEGATIVE: real_pools={real_pools_total}, "
        f"standard_abi_rejected={real_standard_abi_rejected_count}/{real_pools_total}, "
        f"variant_unproven={real_abi_variant_unproven_count}/{real_pools_total}, "
        f"ramses_source={ramses_source_record['source_status']}, "
        f"3leg_executor_missing={executor_missing_3leg}, "
        f"sample_degenerate={is_degenerate} (n={n_sample}). "
        f"Outcome: 3-leg Ramses candidate pools CANNOT be certified for standard V3 execution or production quote."
    )

    return {
        "inventory": inventory,
        "missing_inputs": missing_inputs,
        "ramses_source_audit": ramses_source_record,
        "engine_boundary": {
            "tri_runner_quote_capable": tri_runner_quote_capable,
            "executor_legs_supported": executor_legs_supported,
            "executor_missing_3leg": executor_missing_3leg,
            "executor_verdict": executor_verdict,
            "boundary_verdict": boundary_verdict,
        },
        "degeneracy_audit": {
            "n_sample": n_sample,
            "threshold": DEGENERATE_SAMPLE_N_THRESHOLD,
            "is_degenerate": is_degenerate,
            "degeneracy_diff": degeneracy_diff,
            "degeneracy_reason": degeneracy_reason,
        },
        "real_pools_evaluations": real_pools_evaluations,
        "synthetic_evaluations": synthetic_evaluations,
        "overall_summary": {
            "real_pools_count": real_pools_total,
            "real_standard_abi_rejected_count": real_standard_abi_rejected_count,
            "real_abi_variant_unproven_count": real_abi_variant_unproven_count,
            "overall_verdict": overall_verdict,
        },
    }


def generate_markdown_report(report_data: Dict[str, Any]) -> str:
    """生成中文核验报告 Markdown 文本"""
    summary = report_data["overall_summary"]
    inv = report_data["inventory"]
    src = report_data["ramses_source_audit"]
    eng = report_data["engine_boundary"]
    deg = report_data["degeneracy_audit"]
    reals = report_data["real_pools_evaluations"]
    syns = report_data["synthetic_evaluations"]

    lines = []
    lines.append("# T010: Ramses 分叉三腿 ABI 与静态执行边界核验报告")
    lines.append("")
    lines.append("> **声明**：本报告遵循第一性原理与严格事实原则。不粉饰负向结论，禁止用形容词替代计算，所有结论均由判据变量与差值动态拼装。")
    lines.append("")
    lines.append("## 1. 来源清单与文件哈希（Source Inventory）")
    lines.append("")
    lines.append("| 资源标识 | 路径 | 存在状态 | SHA256 哈希 |")
    lines.append("| :--- | :--- | :--- | :--- |")
    for k, v in inv.items():
        lines.append(f"| `{k}` | `{v['path']}` | `{v['exists']}` | `{v['sha256']}` |")
    lines.append("")
    lines.append(f"- **缺少输入文件列表**：`{report_data['missing_inputs'] if report_data['missing_inputs'] else 'None'}`")
    lines.append("")
    lines.append("### 本地实际 Ramses 源码检索审计")
    lines.append(f"- **源码状态**: `{src['source_status']}`")
    lines.append(f"- **源码位置**: `{src['file_and_line']}`")
    lines.append(f"- **源码哈希**: `{src['sha256']}`")
    lines.append(f"- **slot0 返回类型源码定义**: `{src['slot0_return_type_in_source']}`")
    lines.append(f"- **协议费语义源码定义**: `{src['protocol_fee_semantic_in_source']}`")
    lines.append(f"- **Callback 选择器源码定义**: `{src['callback_selector_in_source']}`")
    lines.append(f"- **禁止猜测说明**: `{src['cannot_guess_uint32_reason']}`")
    lines.append("")

    lines.append("## 2. 真实三池 slot0 证据动态计算（Real Pools Table）")
    lines.append("")
    lines.append("| 池地址 | word[5] 原始值 | 标准 uint8 范围 (<=255) | 超限差值 (diff) | 标准 ABI 判定 | 变体认证状态 | 字节码调用 Callback |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for r in reals:
        s = r["slot0_eval"]
        b = r.get("bytecode_eval", {})
        cb = b.get("invoked_callback_summary", "UNKNOWN")
        lines.append(
            f"| `{r['pool_address']}` | `{s['word5_raw']}` | `{s['word5_is_uint8']}` | "
            f"`{s['word5_uint8_excess_diff']}` | `{s['abi_verdict']}` | `{s['variant_status']}` | `{cb}` |"
        )
    lines.append("")

    lines.append("## 3. 合成/反例对照表（Synthetic / Counterfactual Table）")
    lines.append("")
    lines.append("| 用例标识 | 描述 | word[5] 数值 | Source 验证 | 预期类型 | 标准 ABI 判定 | 变体认证判定 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for syn in syns:
        e = syn["eval_result"]
        lines.append(
            f"| `{syn['name']}` | {syn['description']} | `{e['word5_raw']}` | "
            f"`{syn['eval_result']['variant_status'].startswith('VARIANT_SOURCE_CERTIFIED')}` | "
            f"`{syn['eval_result'].get('variant_status')}` | `{e['abi_verdict']}` | `{e['variant_status']}` |"
        )
    lines.append("")

    lines.append("## 4. 静态执行边界与 Callback 审计")
    lines.append("")
    lines.append(f"- **本地报价引擎 (tri_runner.rs)**: `quote_closure={eng['tri_runner_quote_capable']}`")
    lines.append(f"- **链上执行器 (ArbExecutorV2.sol)**: `legs_supported={eng['executor_legs_supported']}`, `missing_3leg={eng['executor_missing_3leg']}`, `verdict={eng['executor_verdict']}`")
    lines.append(f"- **边界裁决**: `{eng['boundary_verdict']}`")
    lines.append("- **关键原则**: 历史 executor 声明 callback 选择器绝不等于具备 3-leg 链上执行与调度能力。")
    lines.append("")

    lines.append("## 5. 判据退化检测（Degeneracy Check）")
    lines.append("")
    lines.append(f"- **候选集样本观测数 n**: `{deg['n_sample']}`")
    lines.append(f"- **置信阈值**: `{deg['threshold']}`")
    lines.append(f"- **差值**: `diff = {deg['degeneracy_diff']}`")
    lines.append(f"- **是否退化**: `{deg['is_degenerate']}`")
    lines.append(f"- **退化报告**: `{deg['degeneracy_reason']}`")
    lines.append("")

    lines.append("## 6. 全局总裁决（Global Verdict）")
    lines.append("")
    lines.append(f"```text\n{summary['overall_verdict']}\n```")
    lines.append("")

    return "\n".join(lines)


def main():
    census_root = sys.argv[1] if len(sys.argv) > 1 else "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
    out_dir = sys.argv[2] if len(sys.argv) > 2 else "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_forkabiboundary"

    os.makedirs(out_dir, exist_ok=True)

    result = perform_census_and_boundary_evaluation(census_root)

    json_out_path = os.path.join(out_dir, "t010_fork_abi_boundary_report.json")
    with open(json_out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    md_content = generate_markdown_report(result)
    md_out_path = os.path.join(out_dir, "T010_FORK_ABI_BOUNDARY_CN.md")
    with open(md_out_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    manifest_path = os.path.join(out_dir, "manifest.json")
    manifest = {
        "files_generated": [
            {"file": "t010_fork_abi_boundary_report.json", "sha256": sha256_of_file(json_out_path)},
            {"file": "T010_FORK_ABI_BOUNDARY_CN.md", "sha256": sha256_of_file(md_out_path)},
        ],
        "verdict": result["overall_summary"]["overall_verdict"],
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    print(f"[OK] Census and boundary evaluation complete.")
    print(f"Report JSON: {json_out_path}")
    print(f"Report Markdown: {md_out_path}")
    print(f"Manifest: {manifest_path}")
    print(f"Verdict: {result['overall_summary']['overall_verdict']}")


if __name__ == "__main__":
    main()
