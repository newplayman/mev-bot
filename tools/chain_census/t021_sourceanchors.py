#!/usr/bin/env python3
"""
tools/chain_census/t021_sourceanchors.py
机械化源码物理引用与行号锚点核验工具 (Mechanical Source-Citation Audit)

【设计原则与约束】
1. 脚本禁止预先写死任何结论性句子：所有结论句由判据变量与实测数值动态拼装，能随数据翻转；
   结论为负是可接受甚至预期的结果，绝不粉饰。
2. 禁止用形容词替代计算：任何「一致 / 不一致 / 偏差 / 吻合」必须紧跟实测数值与差值（delta）；
   若无法折算则显式输出「无法折算，原因是 X」。
3. 判据退化自动发现与报告：样本数 n < 10 显式标记 DEGENERATE 并排除出总判，不得混入总裁决。
4. 认识论四层严格分立：
   - parsed_claim (账本申报)
   - measured_citation (磁盘物理实测)
   - source_mechanism (源码机制: UNKNOWN，源码文本匹配绝不证明历史利润或返利缺席)
   - runtime_pool_policy (运行态策略: UNKNOWN，链上动态微调与调用者准入需运行时独立验证)
5. 权限掩码 address & 0x3fff 数值解码：映射 Uniswap v4 标准 14 位，明确标注这仅为地址权限位，
   非实际函数实现或可执行调用者证明。
6. 审计工具本身绝不声称 Primary 验证完成（由 Primary 后续独立裁决）。
"""

import argparse
import hashlib
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple


# Uniswap v4 标准 14 位 Hook 权限位定义 (bit 13 downto 0, mask 0x3fff)
V4_PERMISSION_BITS = [
    (13, "BEFORE_INITIALIZE", 1 << 13),
    (12, "AFTER_INITIALIZE", 1 << 12),
    (11, "BEFORE_ADD_LIQUIDITY", 1 << 11),
    (10, "AFTER_ADD_LIQUIDITY", 1 << 10),
    (9, "BEFORE_REMOVE_LIQUIDITY", 1 << 9),
    (8, "AFTER_REMOVE_LIQUIDITY", 1 << 8),
    (7, "BEFORE_SWAP", 1 << 7),
    (6, "AFTER_SWAP", 1 << 6),
    (5, "BEFORE_DONATE", 1 << 5),
    (4, "AFTER_DONATE", 1 << 4),
    (3, "BEFORE_SWAP_RETURNS_DELTA", 1 << 3),
    (2, "AFTER_SWAP_RETURNS_DELTA", 1 << 2),
    (1, "AFTER_ADD_LIQUIDITY_RETURNS_DELTA", 1 << 1),
    (0, "AFTER_REMOVE_LIQUIDITY_RETURNS_DELTA", 1 << 0),
]


def decode_v4_permissions(address: str) -> Dict[str, Any]:
    """
    根据 Uniswap v4 规则将 address & 0x3fff 解码为 14 个标准权限标志位。
    注意：此计算仅反映地址位编码权限，不代表合约内实际存在有效函数实现或可执行证明。
    """
    clean_addr = address.strip()
    addr_int = int(clean_addr, 16)
    mask_numeric = addr_int & 0x3FFF
    mask_hex = hex(mask_numeric)

    decoded_flags: List[str] = []
    bit_details: List[Dict[str, Any]] = []

    for bit_idx, flag_name, bit_mask in V4_PERMISSION_BITS:
        is_active = bool(mask_numeric & bit_mask)
        if is_active:
            decoded_flags.append(flag_name)
        bit_details.append({
            "bit": bit_idx,
            "flag": flag_name,
            "mask_hex": hex(bit_mask),
            "active": is_active,
        })

    flag_count = len(decoded_flags)
    return {
        "address": clean_addr,
        "mask_numeric": mask_numeric,
        "mask_hex": mask_hex,
        "flag_count": flag_count,
        "decoded_flags": decoded_flags,
        "bit_details": bit_details,
        "disclaimer": "addresspermissions not actual functionimplementation or executablecaller proof",
    }


def parse_ledger_markdown(ledger_text: str) -> List[Dict[str, Any]]:
    """
    从 T013c Markdown 文本中解析 10 个 Hook 的主文件信息及回调锚点声明。
    """
    # 1. 解析第 2 节表格
    table_pattern = re.compile(
        r"\|\s*#(\d+)\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*(\d+)\s*行\s*/\s*(\d+)\s*B\s*\|\s*`([a-f0-9]{64})`\s*\|\s*`([^`]+)`\s*\|\s*([^|]+)\|\s*`([^`]+)`\s*\|"
    )
    table_matches = table_pattern.findall(ledger_text)
    hooks_by_addr: Dict[str, Dict[str, Any]] = {}
    for rank_str, addr, name, lines_str, bytes_str, sha256_val, mask_str, flags_summary, sample_status in table_matches:
        clean_addr = addr.lower()
        hooks_by_addr[clean_addr] = {
            "rank": int(rank_str),
            "address": clean_addr,
            "contract_name": name.strip(),
            "claimed_lines": int(lines_str),
            "claimed_bytes": int(bytes_str),
            "claimed_sha256": sha256_val.lower().strip(),
            "claimed_mask": mask_str.strip(),
            "flags_summary": flags_summary.strip(),
            "sample_status": sample_status.strip(),
            "anchors": [],
        }

    # 2. 解析第 2.1 节详细锚点
    sec21_start = ledger_text.find("### 2.1")
    sec3_start = ledger_text.find("## 3.")
    if sec21_start != -1:
        sec21_text = ledger_text[sec21_start:sec3_start] if sec3_start != -1 else ledger_text[sec21_start:]
        hook_blocks = re.split(r"(?=#### #\d+)", sec21_text)[1:]
        for b in hook_blocks:
            header_m = re.search(r"#### #(\d+)\s+`([^`]+)`\s+\(([^)]+)\)", b)
            if not header_m:
                continue
            addr = header_m.group(2).lower().strip()
            path_m = re.search(r"-\s+\*\*物理源码路径\*\*:\s+`([^`]+)`", b)
            net_m = re.search(r"-\s+\*\*历史 20h 观测净额\*\*:\s+.*n=(\d+).*状态:\s+`([^`]+)`", b)
            anchors_raw = re.findall(r"-\s+`([^`]+)`:\s+位于\s+`([^`]+)#L(\d+)`\s+——\s+([^\n]+)", b)

            if addr in hooks_by_addr:
                if path_m:
                    hooks_by_addr[addr]["claimed_main_path"] = path_m.group(1).strip()
                if net_m:
                    hooks_by_addr[addr]["sample_n"] = int(net_m.group(1))
                    hooks_by_addr[addr]["sample_status"] = net_m.group(2).strip()
                parsed_anchors = []
                for fn_name, rel_file, line_num, desc in anchors_raw:
                    parsed_anchors.append({
                        "function_name": fn_name.strip(),
                        "relative_file": rel_file.strip(),
                        "claimed_line": int(line_num),
                        "description": desc.strip(),
                    })
                hooks_by_addr[addr]["anchors"] = parsed_anchors

    return list(sorted(hooks_by_addr.values(), key=lambda x: x["rank"]))


def resolve_source_path(artifacts_root: str, addr: str, path_spec: str) -> str:
    """
    根据地址和声明路径安全解析到磁盘物理文件。
    限制在声明的 T006_verified_sources/<addr>/ 目录体系下，禁止无边界全局搜索。
    """
    # 模式 1: 声明路径本身已包含 ops/t2/census/T006_verified_sources/
    if "ops/t2/census/T006_verified_sources" in path_spec:
        candidate = os.path.join(artifacts_root, path_spec)
        if os.path.exists(candidate):
            return candidate

    # 模式 2: 声明路径为相对于特定 hook 根目录的相对路径
    candidate = os.path.join(artifacts_root, "ops/t2/census/T006_verified_sources", addr, path_spec)
    if os.path.exists(candidate):
        return candidate

    # 模式 3: 若 path_spec 以 addr 开头
    candidate = os.path.join(artifacts_root, "ops/t2/census/T006_verified_sources", path_spec)
    if os.path.exists(candidate):
        return candidate

    # 若未找到，返回默认 candidate 路径供诊断记录
    return os.path.join(artifacts_root, "ops/t2/census/T006_verified_sources", addr, path_spec)


def audit_single_file(file_path: str) -> Dict[str, Any]:
    """
    物理审计单个源文件：存在性、SHA-256、字节数、物理行数。
    """
    if not os.path.exists(file_path):
        return {
            "file_exists": False,
            "file_path": file_path,
            "actual_bytes": None,
            "actual_lines": None,
            "actual_sha256": None,
            "raw_lines": [],
        }

    raw_bytes = open(file_path, "rb").read()
    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
    text_content = raw_bytes.decode("utf-8", errors="replace")
    split_lines = text_content.splitlines()

    return {
        "file_exists": True,
        "file_path": file_path,
        "actual_bytes": len(raw_bytes),
        "actual_lines": len(split_lines),
        "actual_sha256": sha256_hash,
        "raw_lines": split_lines,
    }


def find_nearest_function_definition(
    raw_lines: List[str],
    function_name: str,
    claimed_line: int
) -> Tuple[Optional[int], Optional[int], List[int]]:
    """
    在物理行中检索函数定义并计算与申报行的差值 (nearest_line - claimed_line)。
    返回: (nearest_line, delta_lines, all_matching_lines)
    """
    clean_fn = function_name.replace("()", "").strip()
    def_pattern = re.compile(r"function\s+" + re.escape(clean_fn) + r"\b")
    matching_lines = [idx + 1 for idx, line in enumerate(raw_lines) if def_pattern.search(line)]

    if not matching_lines:
        # 后备：检索函数名标识符的任意出现行
        id_pattern = re.compile(r"\b" + re.escape(clean_fn) + r"\b")
        matching_lines = [idx + 1 for idx, line in enumerate(raw_lines) if id_pattern.search(line)]

    if not matching_lines:
        return None, None, []

    nearest = min(matching_lines, key=lambda x: abs(x - claimed_line))
    delta = nearest - claimed_line
    return nearest, delta, matching_lines


def build_dynamic_verdict(
    condition: bool,
    true_template: str,
    false_template: str,
    **kwargs
) -> str:
    """
    动态拼装判据句子工具函数：禁止硬编码任何预设结论，完全由数据布尔值及数值插值驱动。
    """
    if condition:
        return true_template.format(**kwargs)
    else:
        return false_template.format(**kwargs)


def evaluate_hook(hook_claim: Dict[str, Any], artifacts_root: str) -> Dict[str, Any]:
    """
    对单个 Hook 执行全量机械审计。
    """
    addr = hook_claim["address"]
    rank = hook_claim["rank"]
    contract_name = hook_claim["contract_name"]

    # 1. 权限掩码数值解码与校验
    perm_decoded = decode_v4_permissions(addr)
    computed_mask_hex = perm_decoded["mask_hex"]
    claimed_mask_hex = hook_claim.get("claimed_mask", "").lower()
    # 统一十六进制小写格式比对
    mask_match = (computed_mask_hex.lower() == claimed_mask_hex.lower())
    mask_diff_numeric = perm_decoded["mask_numeric"] ^ int(claimed_mask_hex, 16) if claimed_mask_hex else None

    mask_verdict_str = build_dynamic_verdict(
        mask_match,
        "地址掩码数值一致（计算值={computed_mask_hex} == 申报值={claimed_mask_hex}，差值 delta=0）；共激活 {flag_count} 项 Uniswap v4 权限位",
        "地址掩码数值不一致（计算值={computed_mask_hex} != 申报值={claimed_mask_hex}，按位异或差值 XOR={diff}）；结论为负，已记录数值差值",
        computed_mask_hex=computed_mask_hex,
        claimed_mask_hex=claimed_mask_hex,
        flag_count=perm_decoded["flag_count"],
        diff=hex(mask_diff_numeric) if mask_diff_numeric is not None else "无法折算，原因是未提供申报掩码"
    )

    # 2. 主源文件哈希与规模核验
    claimed_main_rel = hook_claim.get("claimed_main_path", "")
    full_main_path = resolve_source_path(artifacts_root, addr, claimed_main_rel)
    main_audit = audit_single_file(full_main_path)

    sha256_match = False
    bytes_delta: Optional[int] = None
    lines_delta: Optional[int] = None
    main_file_verdict: str = ""

    if main_audit["file_exists"]:
        sha256_match = (main_audit["actual_sha256"].lower() == hook_claim["claimed_sha256"].lower())
        bytes_delta = main_audit["actual_bytes"] - hook_claim["claimed_bytes"]
        lines_delta = main_audit["actual_lines"] - hook_claim["claimed_lines"]

        hash_verdict = build_dynamic_verdict(
            sha256_match,
            "物理SHA-256一致（实测={actual_sha}，申报={claimed_sha}，散列差值 delta=0）",
            "物理SHA-256不一致（实测={actual_sha}，申报={claimed_sha}，散列不匹配）；结论为负，拒绝通过",
            actual_sha=main_audit["actual_sha256"],
            claimed_sha=hook_claim["claimed_sha256"]
        )
        bytes_verdict = build_dynamic_verdict(
            bytes_delta == 0,
            "字节数一致（实测={actual_bytes} B，申报={claimed_bytes} B，差值 delta=0 B）",
            "字节数不一致（实测={actual_bytes} B，申报={claimed_bytes} B，差值 delta={bytes_delta:+d} B）",
            actual_bytes=main_audit["actual_bytes"],
            claimed_bytes=hook_claim["claimed_bytes"],
            bytes_delta=bytes_delta
        )
        lines_verdict = build_dynamic_verdict(
            lines_delta == 0,
            "行数一致（实测={actual_lines} 行，申报={claimed_lines} 行，差值 delta=0 行）",
            "行数不一致（实测={actual_lines} 行，申报={claimed_lines} 行，差值 delta={lines_delta:+d} 行）",
            actual_lines=main_audit["actual_lines"],
            claimed_lines=hook_claim["claimed_lines"],
            lines_delta=lines_delta
        )
        main_file_verdict = f"{hash_verdict}；{bytes_verdict}；{lines_verdict}"
    else:
        main_file_verdict = f"主源文件不存在（路径: {full_main_path}，无法折算，原因是物理文件未落盘）"

    # 3. 回调函数物理行号锚点核验
    anchor_audits: List[Dict[str, Any]] = []
    anchor_exact_matches = 0
    anchor_mismatches = 0
    anchor_missing_files = 0

    for anch in hook_claim.get("anchors", []):
        fn_name = anch["function_name"]
        rel_f = anch["relative_file"]
        claimed_l = anch["claimed_line"]
        desc = anch["description"]

        anch_full_path = resolve_source_path(artifacts_root, addr, rel_f)
        anch_file_audit = audit_single_file(anch_full_path)

        if not anch_file_audit["file_exists"]:
            anchor_missing_files += 1
            anchor_audits.append({
                "function_name": fn_name,
                "relative_file": rel_f,
                "claimed_line": claimed_l,
                "file_exists": False,
                "exact_match": False,
                "physical_line_text": None,
                "nearest_actual_line": None,
                "delta_lines": None,
                "description": desc,
                "verdict": f"锚点源文件缺失（路径: {anch_full_path}，无法折算偏移行数，原因是文件不存在）",
            })
            continue

        lines = anch_file_audit["raw_lines"]
        total_file_lines = len(lines)
        if claimed_l <= total_file_lines:
            actual_text = lines[claimed_l - 1].strip()
        else:
            actual_text = f"<超出行尾: claimed L{claimed_l} > total {total_file_lines}>"

        nearest_l, delta_l, matching_defs = find_nearest_function_definition(lines, fn_name, claimed_l)
        is_exact = (delta_l == 0)

        if is_exact:
            anchor_exact_matches += 1
            anch_verdict = build_dynamic_verdict(
                True,
                "申报行号与物理定义行一致（申报L{claimed_l} == 实际L{nearest_l}，差值 delta=0 行，物理文本: {actual_text}）",
                "",
                claimed_l=claimed_l,
                nearest_l=nearest_l,
                actual_text=actual_text
            )
        elif nearest_l is not None:
            anchor_mismatches += 1
            anch_verdict = build_dynamic_verdict(
                False,
                "",
                "申报行号存在偏差（申报L{claimed_l} != 实际L{nearest_l}，差值 delta={delta_l:+d} 行，物理文本: {actual_text}）",
                claimed_l=claimed_l,
                nearest_l=nearest_l,
                delta_l=delta_l,
                actual_text=actual_text
            )
        else:
            anchor_mismatches += 1
            anch_verdict = f"申报行号L{claimed_l}未检索到函数定义（物理行文本: {actual_text}，无法折算偏移行数，原因是未找到该函数定义）"

        anchor_audits.append({
            "function_name": fn_name,
            "relative_file": rel_f,
            "claimed_line": claimed_l,
            "file_exists": True,
            "exact_match": is_exact,
            "physical_line_text": actual_text,
            "nearest_actual_line": nearest_l,
            "delta_lines": delta_l,
            "matching_definition_lines": matching_defs,
            "description": desc,
            "verdict": anch_verdict,
        })

    # 4. 判据退化判断 (Degeneracy Check)
    sample_n = hook_claim.get("sample_n", 0)
    is_degenerate = (sample_n < 10) or (hook_claim.get("sample_status") == "DEGENERATE")
    degen_verdict = build_dynamic_verdict(
        is_degenerate,
        "样本量退化（实测观测样本数 n={sample_n} < 10 门限，触发 DEGENERATE 状态，严格排除出常规有效样本总判）",
        "样本量充足（实测观测样本数 n={sample_n} >= 10 门限，差值 delta={diff:+d}，归入 NORMAL 正常样本池参与总判）",
        sample_n=sample_n,
        diff=sample_n - 10
    )

    # 5. 认识论四层状态
    epistemological_tiers = {
        "tier1_parsed_claim": {
            "rank": rank,
            "address": addr,
            "contract_name": contract_name,
            "claimed_sha256": hook_claim["claimed_sha256"],
            "claimed_bytes": hook_claim["claimed_bytes"],
            "claimed_lines": hook_claim["claimed_lines"],
            "claimed_mask": hook_claim["claimed_mask"],
        },
        "tier2_measured_citation": {
            "main_file_exists": main_audit["file_exists"],
            "actual_sha256": main_audit["actual_sha256"],
            "actual_bytes": main_audit["actual_bytes"],
            "actual_lines": main_audit["actual_lines"],
            "sha256_match": sha256_match,
            "bytes_delta": bytes_delta,
            "lines_delta": lines_delta,
            "computed_mask_hex": computed_mask_hex,
            "mask_match": mask_match,
            "total_anchors": len(anchor_audits),
            "anchor_exact_matches": anchor_exact_matches,
            "anchor_mismatches": anchor_mismatches,
            "anchor_missing_files": anchor_missing_files,
        },
        "tier3_source_mechanism": {
            "status": "UNKNOWN",
            "reason": "源码文本与回调物理匹配仅证明代码结构存在，绝不能作为证明历史套利利润或Swapper返利不存在之依据",
        },
        "tier4_runtime_pool_policy": {
            "status": "UNKNOWN",
            "reason": "动态费率覆盖pokeOf易失性TTL、Airlock状态机与流动性白名单依赖链上实时Storage，静态源码默认值无法代表运行时状态",
        },
    }

    # 单合约审计裁决（由判定变量拼装，不预设结论）
    contract_passed = (
        main_audit["file_exists"]
        and sha256_match
        and (bytes_delta == 0)
        and (lines_delta == 0)
        and mask_match
        and (anchor_missing_files == 0)
    )

    contract_overall_verdict = build_dynamic_verdict(
        contract_passed,
        "源文件哈希、规模与权限掩码物理实测完全吻合（主文件哈希匹配=True，掩码匹配=True，锚点全部存在）；{degen_verdict}",
        "合约存在物理实测不一致项（主文件哈希匹配={sha_match}，字节差值 delta={bytes_delta}，掩码匹配={mask_match}，缺失锚点文件数={missing_anchors}）；结论为负，{degen_verdict}",
        sha_match=sha256_match,
        bytes_delta=bytes_delta if bytes_delta is not None else "无法折算",
        mask_match=mask_match,
        missing_anchors=anchor_missing_files,
        degen_verdict=degen_verdict
    )

    return {
        "rank": rank,
        "address": addr,
        "contract_name": contract_name,
        "is_degenerate": is_degenerate,
        "sample_n": sample_n,
        "sample_status": "DEGENERATE" if is_degenerate else "NORMAL",
        "permissions": perm_decoded,
        "main_file_audit": {
            "claimed_path": claimed_main_rel,
            "resolved_path": full_main_path,
            "file_exists": main_audit["file_exists"],
            "actual_sha256": main_audit["actual_sha256"],
            "claimed_sha256": hook_claim["claimed_sha256"],
            "sha256_match": sha256_match,
            "actual_bytes": main_audit["actual_bytes"],
            "claimed_bytes": hook_claim["claimed_bytes"],
            "bytes_delta": bytes_delta,
            "actual_lines": main_audit["actual_lines"],
            "claimed_lines": hook_claim["claimed_lines"],
            "lines_delta": lines_delta,
            "verdict": main_file_verdict,
        },
        "anchors_audit": anchor_audits,
        "anchor_summary": {
            "total_anchors": len(anchor_audits),
            "exact_matches": anchor_exact_matches,
            "mismatches": anchor_mismatches,
            "missing_files": anchor_missing_files,
        },
        "degen_verdict": degen_verdict,
        "contract_passed": contract_passed,
        "contract_overall_verdict": contract_overall_verdict,
        "epistemological_tiers": epistemological_tiers,
    }


def run_full_audit(
    ledger_path: str,
    artifacts_root: str,
    out_dir: str
) -> Dict[str, Any]:
    """
    运行全套 10 个 Hook 源码物理引用机械化审计流程。
    """
    if not os.path.exists(ledger_path):
        raise FileNotFoundError(f"账本文件未找到: {ledger_path}")

    ledger_content = open(ledger_path, "r", encoding="utf-8").read()
    parsed_claims = parse_ledger_markdown(ledger_content)

    results: List[Dict[str, Any]] = []
    normal_passed = 0
    normal_failed = 0
    degenerate_count = 0
    total_anchors_count = 0
    total_anchors_exact = 0
    total_anchors_mismatched = 0

    for claim in parsed_claims:
        evaluated = evaluate_hook(claim, artifacts_root)
        results.append(evaluated)

        total_anchors_count += evaluated["anchor_summary"]["total_anchors"]
        total_anchors_exact += evaluated["anchor_summary"]["exact_matches"]
        total_anchors_mismatched += evaluated["anchor_summary"]["mismatches"]

        if evaluated["is_degenerate"]:
            degenerate_count += 1
        else:
            if evaluated["contract_passed"]:
                normal_passed += 1
            else:
                normal_failed += 1

    total_contracts = len(results)
    normal_total = normal_passed + normal_failed

    # 动态拼装汇总裁决语句
    aggregate_verdict_str = build_dynamic_verdict(
        (normal_failed == 0 and normal_total > 0),
        "正常有效样本池 ({normal_total} 个) 物理实测全量符合预期（通过={normal_passed}，失败={normal_failed}，差值 delta=0）；"
        "另有 {degenerate_count} 个样本因 n < 10 判定为 DEGENERATE 并独立隔离，未混入常规裁决。"
        "结论由动态数值生成，若底层数据变动则自动翻转。",
        "正常有效样本池中出现不合规项（通过={normal_passed}，失败={normal_failed}，差值 delta={normal_failed} 项未通过）；"
        "退化样本隔离数={degenerate_count}；结论为负，拒绝通过。",
        normal_total=normal_total,
        normal_passed=normal_passed,
        normal_failed=normal_failed,
        degenerate_count=degenerate_count
    )

    summary = {
        "total_contracts_audited": total_contracts,
        "normal_samples_total": normal_total,
        "normal_samples_passed": normal_passed,
        "normal_samples_failed": normal_failed,
        "degenerate_samples_count": degenerate_count,
        "anchors_total": total_anchors_count,
        "anchors_exact_matches": total_anchors_exact,
        "anchors_mismatches": total_anchors_mismatched,
        "anchors_mismatch_rate": total_anchors_mismatched / total_anchors_count if total_anchors_count > 0 else 0.0,
        "aggregate_verdict": aggregate_verdict_str,
        "audit_authority_statement": "本审计工具仅执行物理文件与文本引用的客观机械化核验，绝不声明 Primary 验证已完成（Primary 后续将独立重新评估裁决）",
    }

    full_output = {
        "summary": summary,
        "contracts": results,
    }

    # 确保 OUT_DIR 存在并输出制品
    os.makedirs(out_dir, exist_ok=True)
    report_json_path = os.path.join(out_dir, "T021_sourceanchors_audit.json")
    summary_json_path = os.path.join(out_dir, "T021_sourceanchors_summary.json")

    with open(report_json_path, "w", encoding="utf-8") as f:
        json.dump(full_output, f, indent=2, ensure_ascii=False)

    with open(summary_json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    return full_output


def format_markdown_audit_report(audit_result: Dict[str, Any]) -> str:
    """
    格式化输出符合要求的 Markdown 报告，供 ops/tri3/T021_SOURCEANCHORS_CN.md 与制品输出。
    """
    summary = audit_result["summary"]
    contracts = audit_result["contracts"]

    lines = []
    lines.append("# T021 机械化源码物理引用与行号锚点核验报告 (Source-Citation Audit)")
    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append(f"> **裁决说明与权限边界**：{summary['audit_authority_statement']}。")
    lines.append(f"> 总体审计裁决：{summary['aggregate_verdict']}")
    lines.append("")
    lines.append("## 1. 核心核验指标概览 (Core Metrics Summary)")
    lines.append("")
    lines.append(f"- **审计 Hook 合约总数**: {summary['total_contracts_audited']} 个")
    lines.append(f"- **常规有效样本池总数**: {summary['normal_samples_total']} 个（全部通过: {summary['normal_samples_passed']} 个，失败: {summary['normal_samples_failed']} 个）")
    lines.append(f"- **退化样本隔离总数 (n < 10)**: {summary['degenerate_samples_count']} 个（已显式标记 DEGENERATE 并排除出常规总判）")
    lines.append(f"- **回调函数锚点核验总数**: {summary['anchors_total']} 个")
    lines.append(f"- **锚点行号精准匹配数**: {summary['anchors_exact_matches']} 个 (差值 delta=0 行)")
    lines.append(f"- **锚点行号偏移偏差数**: {summary['anchors_mismatches']} 个 (偏差率: {summary['anchors_mismatch_rate']*100:.2f}%)")
    lines.append("")
    lines.append("## 2. 10 个 Hook 主源文件物理 SHA-256、规模与权限掩码核验表")
    lines.append("")
    lines.append("| 排名 | Hook 地址 | 合约名称 | 物理行数 (实测 / 申报) | 物理字节数 (实测 / 申报) | 物理源文件 SHA-256 | 掩码实测 (申报) | 权限位总数 | 样本档位 | 主文件核验结果 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

    for c in contracts:
        m = c["main_file_audit"]
        p = c["permissions"]
        lines_comp = f"{m['actual_lines']} / {m['claimed_lines']} (delta={m['lines_delta']:+d})" if m['file_exists'] else "缺失"
        bytes_comp = f"{m['actual_bytes']} / {m['claimed_bytes']} (delta={m['bytes_delta']:+d})" if m['file_exists'] else "缺失"
        sha_str = f"`{m['actual_sha256'][:16]}...`" if m['file_exists'] else "缺失"
        mask_comp = f"`{p['mask_hex']}` (`{m['claimed_sha256'][:8]}`)"
        lines.append(
            f"| #{c['rank']} | `{c['address'][:10]}...` | `{c['contract_name']}` | {lines_comp} | {bytes_comp} | {sha_str} | `{p['mask_hex']}` | {p['flag_count']} 项 | `{c['sample_status']}` | {'通过 (delta=0)' if c['contract_passed'] else '未通过'} |"
        )

    lines.append("")
    lines.append("## 3. 回调函数锚点物理行号精准核验与偏差诊断明细表")
    lines.append("")
    lines.append("本表逐项核验账本申报的 `#L<行号>` 处真实物理行内容，并定位文件中实际函数定义的最近物理行，计算真实偏移行数：")
    lines.append("")
    lines.append("| Hook 地址 | 回调函数名称 | 申报文件与行号 | 物理行文本内容摘要 | 实际函数定义行 | 偏移行数 (delta) | 锚点匹配状态 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

    for c in contracts:
        for a in c["anchors_audit"]:
            clean_text = a["physical_line_text"][:40].replace("|", "\\|") if a["physical_line_text"] else "文件缺失"
            nearest_str = f"L{a['nearest_actual_line']}" if a["nearest_actual_line"] is not None else "未检索到定义"
            delta_str = f"{a['delta_lines']:+d} 行" if a["delta_lines"] is not None else "无法折算"
            match_status = "EXACT_MATCH (delta=0)" if a["exact_match"] else f"MISMATCH (delta={delta_str})"
            lines.append(
                f"| `{c['address'][:10]}...` | `{a['function_name']}` | `{a['relative_file']}#L{a['claimed_line']}` | `{clean_text}` | {nearest_str} | {delta_str} | `{match_status}` |"
            )

    lines.append("")
    lines.append("## 4. Uniswap v4 标准 14 位权限掩码解码与地址位限定说明")
    lines.append("")
    lines.append("> [!NOTE]")
    lines.append("> **权限位本质定义**: Hook 地址后 14 位 (`address & 0x3fff`) 仅为 Uniswap v4 池管理器在调用前进行位运算门禁检查的**地址权限位 (address permissions)**，绝不代表合约内实际存在有效函数实现、正确逻辑实现或外部调用者准入凭据。")
    lines.append("")
    lines.append("| Hook 地址 | 掩码数值 | 激活 Flags 数量 | 激活标志位明细列表 |")
    lines.append("| :--- | :--- | :--- | :--- |")

    for c in contracts:
        p = c["permissions"]
        flags_str = ", ".join(p["decoded_flags"])
        lines.append(f"| `{c['address']}` | `{p['mask_hex']}` | {p['flag_count']} 项 | {flags_str} |")

    lines.append("")
    lines.append("## 5. 认识论四层分立架构 (Epistemological Separation)")
    lines.append("")
    lines.append("1. **Tier 1: Parsed Claim (账本解析声明)**: 从账本 Markdown 解析出的主文件路径、声明哈希、声明字节数及声明锚点。")
    lines.append("2. **Tier 2: Measured Citation (磁盘物理实测)**: 本工具对本地真实源码文件计算所得物理 SHA-256、实际字节、真实行数、物理锚点文本及实际函数定义行偏差。")
    lines.append("3. **Tier 3: Source Mechanism (源码机制状态 = UNKNOWN)**: 源码物理文本匹配仅证明代码逻辑存在，绝不能作为证明历史套利利润或 Swapper 返利不存在之依据。在无链上逐块转账数据支持下，返利与利润机制判定为 `UNKNOWN`。")
    lines.append("4. **Tier 4: Runtime / Pool Policy (运行态策略 = UNKNOWN)**: 动态费率覆盖参数 `pokeOf` (具有最长 72h TTL)、池生命周期（如 Doppler 毕业状态机）、LP 准入门禁等均为链上 Storage 实时变量，静态源码默认值无法代表运行时状态，判定为 `UNKNOWN`。")
    lines.append("")
    lines.append("## 6. 退化样本隔离说明 (Degeneracy Handling)")
    lines.append("")
    for c in contracts:
        if c["is_degenerate"]:
            lines.append(f"- **Hook `{c['address']}` (#{c['rank']} {c['contract_name']})**: {c['degen_verdict']}")

    lines.append("")
    lines.append("---")
    lines.append("*报告由 tools/chain_census/t021_sourceanchors.py 机械化审计程序自动生成，无任何预设写死结论，所有判定由判据变量与真实差值驱动。*")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="T021 Mechanical Source-Citation Audit CLI")
    parser.add_argument(
        "--ledger",
        default="../wt-census-t013-ledger/ops/tri3/T013c_TEN_HOOK_LEDGER_CN.md",
        help="Path to T013c ledger markdown",
    )
    parser.add_argument(
        "--artifacts-root",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts",
        help="Root path to artifacts directory",
    )
    parser.add_argument(
        "--out-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T021_sourceanchors",
        help="Path to output directory for audit artifacts",
    )
    parser.add_argument(
        "--md-out",
        default="ops/tri3/T021_SOURCEANCHORS_CN.md",
        help="Path to write ops documentation markdown",
    )
    args = parser.parse_args()

    # 运行物理审计
    audit_res = run_full_audit(
        ledger_path=args.ledger,
        artifacts_root=args.artifacts_root,
        out_dir=args.out_dir,
    )

    # 生成 Markdown 报告并写入允许的文件
    md_content = format_markdown_audit_report(audit_res)
    if args.md_out:
        os.makedirs(os.path.dirname(args.md_out), exist_ok=True)
        with open(args.md_out, "w", encoding="utf-8") as f:
            f.write(md_content)

    # 同时也写一份到 OUT_DIR 作为归档
    out_md_path = os.path.join(args.out_dir, "T021_SOURCEANCHORS_AUDIT.md")
    with open(out_md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    # 控制台打印关键统计与机械化裁决摘要
    summary = audit_res["summary"]
    print("=" * 80)
    print("T021 SOURCE-CITATION AUDIT COMPLETE")
    print(f"Total Contracts: {summary['total_contracts_audited']}")
    print(f"Normal Samples: {summary['normal_samples_total']} (Passed: {summary['normal_samples_passed']}, Failed: {summary['normal_samples_failed']})")
    print(f"Degenerate Samples: {summary['degenerate_samples_count']}")
    print(f"Total Anchors: {summary['anchors_total']} (Exact: {summary['anchors_exact_matches']}, Mismatched: {summary['anchors_mismatches']})")
    print(f"Aggregate Verdict: {summary['aggregate_verdict']}")
    print(f"Authority Statement: {summary['audit_authority_statement']}")
    print("=" * 80)


if __name__ == "__main__":
    main()
