#!/usr/bin/env python3
"""T007 影子输入扩展与成交模拟 Companion Analyzer.

用于离线分析单组或两组串行 block-final 测量结果。
严格遵守判据变量拼装结论、无形容词替代计算、退化自动标 DEGENERATE 并剔除总判。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

SCHEMA_EXPANSION_ANALYSIS = "t007_expansion_analysis_v1"
FROZEN_ANALYZER_SHA256 = "f09fb4918d3b739091efa2e548512922a9bb1f81c057543e007e16994981ab0b"
FROZEN_FILLSIM_SHA256 = "0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8"
TRACEGAS_WRAPPER_COMMIT = "7c3d2875bc4ad7ec1df2ef311ed3ae3e74254369"
TRACEGAS_WRAPPER_SHA256 = "b80fdb8ff8c62e7105331f263add8fc90b637d0241c09796fb1070cc91dd81c9"


def sha256_file(path: Path | str) -> str:
    """计算文件的 SHA-256 哈希。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    digest = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl(path: Path | str) -> tuple[list[dict[str, Any]], int]:
    """读取 JSONL 文件，严格统计畸形行数。"""
    p = Path(path)
    rows: list[dict[str, Any]] = []
    malformed = 0
    if not p.exists():
        return rows, malformed
    with p.open("r", encoding="utf-8") as source:
        for line in source:
            trimmed = line.strip()
            if not trimmed:
                continue
            try:
                row = json.loads(trimmed)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if isinstance(row, dict):
                rows.append(row)
            else:
                malformed += 1
    return rows, malformed


def decimal_value(value: Any) -> Decimal | None:
    """安全解析 Decimal，严格排除 bool、None、NaN、Infinity。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        val_str = str(value).strip()
        if not val_str or val_str.lower() in ("nan", "inf", "-inf", "+inf"):
            return None
        num = Decimal(val_str)
        return num if num.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def as_int(value: Any) -> int | None:
    """安全解析 int，严格排除 bool。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def money_string(value: Decimal | None) -> str | None:
    """将 Decimal 格式化为精确字符串，不使用科学计数法。"""
    return format(value, "f") if value is not None else None


def safe_ratio(numerator: int | float | Decimal | None, denominator: int | float | Decimal | None) -> float | None:
    """安全计算比例，分母为 0 或非有限数返回 None。"""
    if numerator is None or denominator is None:
        return None
    try:
        d_val = float(denominator)
        if abs(d_val) < 1e-12:
            return None
        return float(numerator) / d_val
    except (ZeroDivisionError, OverflowError, ValueError):
        return None


def load_quote_decimals(path: Path | str) -> dict[str, int]:
    """从 plan_config 加载 quote_tokens 的 decimals 配置。"""
    p = Path(path)
    config = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(config, dict) and isinstance(config.get("plan_config"), dict):
        config = config["plan_config"]
    quote_tokens = config.get("quote_tokens") if isinstance(config, dict) else None
    if not isinstance(quote_tokens, dict):
        raise ValueError(f"{path}: quote_tokens map missing")
    result: dict[str, int] = {}
    for token, raw_decimals in quote_tokens.items():
        decimals = as_int(raw_decimals)
        if decimals is None or decimals < 0 or decimals > 36:
            raise ValueError(f"{path}: invalid decimals for {token}")
        result[str(token).lower()] = decimals
    return result


def pair_from_candidate(row: dict[str, Any]) -> tuple[str, str] | None:
    """从 candidate 记录提取无序 token 对 (按小写字典序排列)。"""
    order = row.get("candidate_order")
    arb = order.get("arb_plan") if isinstance(order, dict) else None
    if not isinstance(arb, dict):
        # 兼容直接从 plan 字段提取
        arb = row.get("plan") if isinstance(row.get("plan"), dict) else None
    if not isinstance(arb, dict):
        return None
    quote = arb.get("tokenQuote")
    base = arb.get("tokenBase")
    if not (isinstance(quote, str) and isinstance(base, str)):
        return None
    return tuple(sorted((quote.lower(), base.lower())))


def is_valid_hex_address(addr: Any) -> bool:
    """验证 20 字节 EVM 地址 (以 0x 开头的 42 个字符十六进制串，严格排除 bool)。"""
    if type(addr) is bool or not isinstance(addr, str):
        return False
    s = addr.strip().lower()
    if not (s.startswith("0x") and len(s) == 42):
        return False
    return all(c in "0123456789abcdef" for c in s[2:])


def is_valid_32byte_hash(hash_val: Any) -> bool:
    """验证 32 字节哈希 (以 0x 开头的 66 字符或 64 字符十六进制串，严格排除 bool)。"""
    if type(hash_val) is bool or not isinstance(hash_val, str):
        return False
    s = hash_val.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) != 64:
        return False
    return all(c in "0123456789abcdef" for c in s)


def is_valid_even_hex(data: Any) -> bool:
    """验证 calldata 为非空偶数长度十六进制串 (严格排除 bool)。"""
    if type(data) is bool or not isinstance(data, str):
        return False
    s = data.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if len(s) == 0 or len(s) % 2 != 0:
        return False
    return all(c in "0123456789abcdef" for c in s)


def parse_request_gas_limit(gas_val: Any) -> tuple[int | None, str]:
    """解析并校验请求 gas limit (必须为非 bool 正整数，且 0 < gas <= 2,000,000)。"""
    if type(gas_val) is bool:
        return None, "INVALID_TYPE_BOOL"
    if gas_val is None:
        return None, "MISSING_GAS_LIMIT"
    val: int | None = None
    if isinstance(gas_val, str):
        clean = gas_val.strip()
        if clean.startswith("0x") or clean.startswith("0X"):
            try:
                val = int(clean, 16)
            except ValueError:
                return None, "INVALID_HEX_STRING"
        else:
            try:
                val = int(clean, 10)
            except ValueError:
                return None, "INVALID_INT_STRING"
    elif type(gas_val) is int:
        val = gas_val
    else:
        return None, "INVALID_TYPE"

    if val is None or val <= 0:
        return None, "NON_POSITIVE_GAS_LIMIT"
    if val > 2_000_000:
        return None, "GAS_LIMIT_EXCEEDS_MAX"
    return val, "VALID"


def decode_raw_hex_gas(raw_gas: Any) -> tuple[int | None, str]:
    """严格解码 raw gasUsed 十六进制串为非负 int (排除 bool 与非字符串)。"""
    if type(raw_gas) is bool:
        return None, "INVALID_TYPE_BOOL"
    if raw_gas is None:
        return None, "MISSING_GAS"
    if not isinstance(raw_gas, str):
        return None, "INVALID_TYPE"
    clean = raw_gas.strip()
    if not (clean.startswith("0x") or clean.startswith("0X")):
        return None, "INVALID_HEX_PREFIX"
    hex_body = clean[2:]
    if not hex_body:
        return None, "EMPTY_HEX_BODY"
    try:
        val = int(clean, 16)
    except ValueError:
        return None, "INVALID_HEX_STRING"
    if val < 0:
        return None, "NEGATIVE_GAS"
    return val, "VALID"


def validate_hex_gas(gas_val: Any) -> tuple[int | None, str | None, str]:
    """严格类型与格式化 gas 校验，防守 bool 与非十六进制。"""
    if isinstance(gas_val, bool):
        return None, str(gas_val), "INVALID_TYPE_BOOL"
    if gas_val is None:
        return None, None, "MISSING_GAS"
    if isinstance(gas_val, str):
        raw_str = gas_val
        clean = gas_val.strip()
        if not (clean.startswith("0x") or clean.startswith("0X")):
            return None, raw_str, "INVALID_HEX_PREFIX"
        hex_body = clean[2:]
        if not hex_body:
            return None, raw_str, "EMPTY_HEX_BODY"
        try:
            val = int(clean, 16)
        except ValueError:
            return None, raw_str, "INVALID_HEX_STRING"
        if val < 0:
            return None, raw_str, "NEGATIVE_GAS"
        return val, raw_str, "VALID"
    if isinstance(gas_val, int):
        if gas_val < 0:
            return None, str(gas_val), "NEGATIVE_GAS"
        return gas_val, hex(gas_val), "VALID"
    return None, repr(gas_val), "INVALID_TYPE"


def validate_tracegas_event_row(row: dict[str, Any]) -> tuple[bool, str, tuple[str, str, str, str] | None, int | None, int | None]:
    """独立校验单个 tracegas 事件行。
    
    返回: (is_valid, reason, key, verified_gas_used_int, gas_limit_int)
    """
    # 1. require_canonical / canonical 必须严格为 True
    canonical = row.get("require_canonical")
    if canonical is None:
        canonical = row.get("canonical")
    if canonical is not True or type(canonical) is not bool:
        return False, "UNKNOWN_NON_CANONICAL", None, None, None

    # 2. rpc_ok 必须严格为 True
    rpc_ok = row.get("rpc_ok")
    if rpc_ok is not True or type(rpc_ok) is not bool:
        return False, "UNKNOWN_RPC_ERROR", None, None, None

    # 3. 地址与哈希格式
    from_addr = str(row.get("from", "")).strip().lower()
    to_addr = str(row.get("to", "")).strip().lower()
    b_hash = str(row.get("block_hash", "")).strip().lower()
    cd_sha = str(row.get("call_data_sha256", "")).strip().lower()

    if not is_valid_hex_address(from_addr) or not is_valid_hex_address(to_addr):
        return False, "UNKNOWN_INVALID_ADDRESS", None, None, None
    if not is_valid_32byte_hash(b_hash):
        return False, "UNKNOWN_INVALID_BLOCK_HASH", None, None, None
    if not is_valid_32byte_hash(cd_sha):
        return False, "UNKNOWN_INVALID_CALLDATA_SHA", None, None, None

    # 4. gas limit 检查 (positive <= 2e6)
    s_gas_limit, s_limit_status = parse_request_gas_limit(row.get("gas_limit_int"))
    if s_gas_limit is None:
        return False, f"UNKNOWN_INVALID_GAS_LIMIT_{s_limit_status}", None, None, None

    # 5. root_gas_used_raw 与 declared root_gas_used_int 必须相等
    raw_gas = row.get("root_gas_used_raw")
    derived_int, raw_status = decode_raw_hex_gas(raw_gas)
    if derived_int is None:
        return False, f"UNKNOWN_RAW_GAS_INVALID_{raw_status}", None, None, None

    declared_int = row.get("root_gas_used_int")
    if type(declared_int) is bool or not isinstance(declared_int, int):
        return False, "UNKNOWN_DECLARED_GAS_NOT_STRICT_INT", None, None, None
    if declared_int != derived_int:
        return False, "UNKNOWN_DERIVED_GAS_MISMATCH", None, None, None

    key = (cd_sha, b_hash, from_addr, to_addr)
    return True, "VALID", key, derived_int, s_gas_limit


def extract_child_exit_code(child_val: Any) -> tuple[int | None, str]:
    """严格提取子进程退出码 (必须为 strict non-bool int)。"""
    rc_raw: Any = None
    if isinstance(child_val, dict):
        if "returncode" in child_val:
            rc_raw = child_val["returncode"]
        elif "exit" in child_val:
            rc_raw = child_val["exit"]
        elif "exit_code" in child_val:
            rc_raw = child_val["exit_code"]
    else:
        rc_raw = child_val

    if rc_raw is None:
        return None, "MISSING_EXIT_CODE"
    if type(rc_raw) is bool:
        return None, "INVALID_TYPE_BOOL"
    if type(rc_raw) is not int:
        return None, "INVALID_TYPE_NOT_INT"
    return rc_raw, "OK"


def parse_supervisor_data(supervisor_path: Path | str | None, label: str) -> dict[str, Any]:
    """解析 supervisor 运行状态与子进程退出码。

    严格遵循 Primary Corrections:
    1. Inner children 兼容 returncode 与 legacy exit;
    2. Single inner bf+fillsim required child set (必须包含 runner 与 fillsim);
    3. Strict int nonbool rc == 0;
    4. VALID WINDOW 必须使用 last_alive_elapsed_s[bf] - ready_elapsed_s[bf] (或 lower_bound)，
       严禁使用 observed ended - ready (poll inflates);
    5. 要求 backing process exits 和 actual lower bound >= 3600s，不轻信 status 标签。
    """
    if supervisor_path is None or not Path(supervisor_path).exists():
        return {
            "supervisor_present": False,
            "ready_elapsed_s": None,
            "ended_elapsed_s": None,
            "last_alive_elapsed_s": None,
            "common_valid_seconds": None,
            "all_children_exit_0": False,
            "required_children_present": False,
            "children_exit_codes": {},
            "alive_ge_3600s": False,
            "time_diff_to_3600s": "无法折算，原因是 缺少supervisor数据",
            "reason": "缺少 supervisor 数据文件",
        }

    p = Path(supervisor_path)
    sup_final: dict[str, Any] = {}
    raw_children: dict[str, Any] = {}
    valid_seconds: Decimal | None = None
    ready_s: Decimal | None = None
    ended_s: Decimal | None = None
    last_alive_s: Decimal | None = None

    if p.suffix == ".json":
        try:
            sup_final = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            return {
                "supervisor_present": False,
                "error": f"解析supervisor_final失败: {e}",
                "all_children_exit_0": False,
                "required_children_present": False,
                "alive_ge_3600s": False,
                "time_diff_to_3600s": "无法折算，原因是 supervisor解析失败",
            }
        if "children" in sup_final and isinstance(sup_final["children"], dict):
            raw_children = sup_final["children"]
    else:
        # JSONL 文件
        rows, _ = read_jsonl(p)
        for r in rows:
            if r.get("record") == "ready" and r.get("label") in (label, "block-final"):
                ready_s = decimal_value(r.get("elapsed_s"))
            if r.get("record") == "exit":
                child_label = r.get("label", "unknown")
                raw_children[child_label] = r.get("exit_code")

    # 提取并严格验证 children 退出码
    children_exit_codes: dict[str, Any] = {}
    all_children_rc0 = True
    for ch_name, ch_obj in raw_children.items():
        rc, rc_status = extract_child_exit_code(ch_obj)
        children_exit_codes[ch_name] = rc if rc_status == "OK" else f"INVALID_{rc_status}({ch_obj!r})"
        if rc_status != "OK" or rc != 0:
            all_children_rc0 = False

    # 必需子进程集合检查: 必须包含 fillsim 以及 runner (label 或 block-final)
    # Main runtime group/gate/observer/log_guard 是 distinct from inner children
    has_fillsim = "fillsim" in raw_children
    has_runner = (label in raw_children) or ("block-final" in raw_children)
    required_children_present = has_fillsim and has_runner
    if not required_children_present:
        all_children_rc0 = False

    # 计算时间窗口:
    # Primary fix: reported duration labels cannot replace raw liveness observations.
    reported_seconds = decimal_value(sup_final.get("engine_valid_lower_bound_s", sup_final.get("common_valid_seconds")))
    duration_consistent = True

    last_alive_dict = sup_final.get("last_alive_elapsed_s") if isinstance(sup_final.get("last_alive_elapsed_s"), dict) else {}
    ready_dict = sup_final.get("ready_elapsed_s") if isinstance(sup_final.get("ready_elapsed_s"), dict) else {}
    ended_dict = sup_final.get("ended_elapsed_s") if isinstance(sup_final.get("ended_elapsed_s"), dict) else {}

    runner_key = label if label in ready_dict else ("block-final" if "block-final" in ready_dict else None)
    if runner_key:
        ready_s = decimal_value(ready_dict.get(runner_key))
        ended_s = decimal_value(ended_dict.get(runner_key))
        if runner_key in last_alive_dict:
            last_alive_s = decimal_value(last_alive_dict.get(runner_key))

    if last_alive_s is not None and ready_s is not None and ready_s >= 0 and last_alive_s >= ready_s:
        valid_seconds = last_alive_s - ready_s
        # Lower-bound labels may round floating arithmetic by less than a microsecond.
        if reported_seconds is not None:
            duration_consistent = abs(reported_seconds - valid_seconds) <= Decimal("0.000001")
    elif reported_seconds is not None:
        duration_consistent = False

    # 绝不能使用 ended - ready 替代 valid_seconds (poll 会虚增时间)!
    # 如果仅有 ended 和 ready，或者 last_alive - ready < 3600，即使 ended - ready >= 3600 也判定为不足
    alive_ge_3600 = duration_consistent and valid_seconds is not None and valid_seconds >= Decimal(3600)

    time_diff_str: str
    if valid_seconds is not None:
        diff = valid_seconds - Decimal(3600)
        time_diff_str = f"{money_string(diff)}s (实测={money_string(valid_seconds)}s, 阈值=3600s)"
    else:
        time_diff_str = "无法折算，原因是 缺少有效秒数测量值 (禁止使用可能虚增的ended-ready)"

    return {
        "supervisor_present": True,
        "ready_elapsed_s": money_string(ready_s),
        "ended_elapsed_s": money_string(ended_s),
        "last_alive_elapsed_s": money_string(last_alive_s),
        "common_valid_seconds": money_string(valid_seconds),
        "reported_duration_s": money_string(reported_seconds),
        "duration_label_consistent": duration_consistent,
        "all_children_exit_0": all_children_rc0 and bool(raw_children),
        "required_children_present": required_children_present,
        "children_exit_codes": children_exit_codes,
        "alive_ge_3600s": alive_ge_3600,
        "time_diff_to_3600s": time_diff_str,
        "raw_status": sup_final.get("status"),
        "raw_reason": sup_final.get("reason"),
    }


def join_tracegas_index(
    tracegas_rows: list[dict[str, Any]]
) -> tuple[dict[tuple[str, str, str, str], dict[str, Any]], set[tuple[str, str, str, str]]]:
    """建立 tracegas 索引，校验每个事件合法性，严格检测重复键冲突并标为歧义 (ambiguous UNKNOWN，绝非 last wins)。"""
    raw_groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)

    for row in tracegas_rows:
        if row.get("schema") not in ("t007_tracegas_event_v1", None):
            # 忽略 run_end 等非 event 记录
            if str(row.get("schema", "")).endswith("run_end_v1"):
                continue

        cd_sha = str(row.get("call_data_sha256", "")).strip().lower()
        b_hash = str(row.get("block_hash", "")).strip().lower()
        f_addr = str(row.get("from", "")).strip().lower()
        t_addr = str(row.get("to", "")).strip().lower()
        if not (cd_sha and b_hash and f_addr and t_addr):
            continue
        key = (cd_sha, b_hash, f_addr, t_addr)
        raw_groups[key].append(row)

    index: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    ambiguous_keys: set[tuple[str, str, str, str]] = set()

    for key, items in raw_groups.items():
        if len(items) > 1:
            ambiguous_keys.add(key)
        else:
            row = items[0]
            is_valid, reason, _, verified_gas, s_gas_limit = validate_tracegas_event_row(row)
            if is_valid and verified_gas is not None and s_gas_limit is not None:
                index[key] = {
                    "row": row,
                    "verified_gas": verified_gas,
                    "gas_limit": s_gas_limit,
                }
            else:
                ambiguous_keys.add(key)

    return index, ambiguous_keys



def check_degeneracy(total_n: int, built_n: int, valid_gas_n: int | None = None) -> tuple[bool, list[str]]:
    """检测判据退化: 分母接近 0 或样本量过小 (n < 5)。

    发生退化时返回 True 并列出退化数值判据原因，排除出总判，不得混入总裁决。
    """
    is_degenerate = False
    reasons: list[str] = []
    if total_n == 0:
        is_degenerate = True
        reasons.append("总样本量分母为0 (seen n=0)")
    elif total_n < 5:
        is_degenerate = True
        reasons.append(f"总样本量过小 (seen n={total_n} < 5)")

    if built_n == 0:
        is_degenerate = True
        reasons.append("构建样本量分母为0 (built n=0)")
    elif built_n < 5:
        is_degenerate = True
        reasons.append(f"构建样本量过小 (built n={built_n} < 5)")

    if valid_gas_n is not None and valid_gas_n == 0 and built_n > 0:
        is_degenerate = True
        reasons.append("有效gas样本量为0，无法计算均值或总gas")

    return is_degenerate, reasons


def analyze_single_mode(
    label: str,
    candidate_path: Path | str,
    fillsim_path: Path | str,
    plan_config_path: Path | str,
    effective_seconds: Decimal,
    supervisor_path: Path | str | None = None,
    tracegas_path: Path | str | None = None,
    gas_price_wei: int | Decimal = 10_000_000,  # 默认基准常数假设 10^7 wei (0.01 gwei)
) -> dict[str, Any]:
    """离线分析单个模式 (例如 block-final 或 expansion) 的度量与生命周期。"""
    c_path = Path(candidate_path)
    f_path = Path(fillsim_path)
    cfg_path = Path(plan_config_path)

    quote_decimals = load_quote_decimals(cfg_path)
    candidate_rows, malformed_candidate_rows = read_jsonl(c_path)
    fillsim_rows, malformed_fillsim_rows = read_jsonl(f_path)

    tracegas_rows: list[dict[str, Any]] = []
    malformed_tracegas_rows = 0
    if tracegas_path and Path(tracegas_path).exists():
        tracegas_rows, malformed_tracegas_rows = read_jsonl(tracegas_path)

    sup_info = parse_supervisor_data(supervisor_path, label)

    # 1. 解析 candidate 生命周期
    by_seq: dict[int, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    ignored_candidate_rows = 0
    context_modes: set[str] = set()
    context_config_shas: set[str] = set()
    context_run_ids: set[str] = set()

    for row in candidate_rows:
        context = row.get("run_context")
        if isinstance(context, dict):
            if isinstance(context.get("quote_mode"), str):
                context_modes.add(context["quote_mode"])
            if isinstance(context.get("config_sha256"), str):
                context_config_shas.add(context["config_sha256"])
            if isinstance(context.get("run_id"), str):
                context_run_ids.add(context["run_id"])
        seq = as_int(row.get("candidate_seq"))
        if seq is None:
            ignored_candidate_rows += 1
            continue
        record = row.get("record")
        if record in ("candidate_seen", "plan_built", "plan_rejected", "gate_result", "submit_mode_result"):
            by_seq[seq][record].append(row)

    duplicate_events: Counter[str] = Counter()
    for records in by_seq.values():
        for record, values in records.items():
            if len(values) > 1:
                duplicate_events[record] += len(values) - 1

    seen = sum(bool(records.get("candidate_seen")) for records in by_seq.values())
    built = sum(bool(records.get("plan_built")) for records in by_seq.values())
    rejected = sum(bool(records.get("plan_rejected")) for records in by_seq.values())
    preplan_unknown = sum(
        bool(records.get("candidate_seen")) and not records.get("plan_built") and not records.get("plan_rejected")
        for records in by_seq.values()
    )
    missing_seen = sum(bool(records.get("plan_built")) and not records.get("candidate_seen") for records in by_seq.values())

    identity_mismatch = 0
    for records in by_seq.values():
        seen_row = (records.get("candidate_seen") or [None])[0]
        built_row = (records.get("plan_built") or [None])[0]
        if seen_row and built_row and any(
            seen_row.get(k) != built_row.get(k)
            for k in ("order_id", "quote_block", "head_block")
            if seen_row.get(k) is not None and built_row.get(k) is not None
        ):
            identity_mismatch += 1

    plan_built = {seq: records["plan_built"][0] for seq, records in by_seq.items() if records.get("plan_built")}
    plan_rejected = {seq: records["plan_rejected"][0] for seq, records in by_seq.items() if records.get("plan_rejected")}
    built_missing_quote_block = sum(as_int(row.get("quote_block")) is None for row in plan_built.values())
    rejected_missing_quote_block = sum(as_int(row.get("quote_block")) is None for row in plan_rejected.values())

    # Gate 统计
    gate_counts: Counter[str] = Counter()
    gate_unknown = 0
    gate_orphan_results = 0
    submit_counts: Counter[str] = Counter()
    for records in by_seq.values():
        if records.get("gate_result") and records.get("plan_built") and len(records["gate_result"]) == 1:
            row = records["gate_result"][0]
            outcome = str(row.get("outcome", "unknown")).lower()
            gate_counts[outcome] += 1
        elif records.get("plan_built"):
            gate_unknown += 1
        elif records.get("gate_result"):
            gate_orphan_results += len(records["gate_result"])
        for row in records.get("submit_mode_result", []):
            submit_counts[str(row.get("result", "unknown")).lower()] += 1

    # 2. 模拟结果与 TraceGas Index 准备
    selected_sim = [
        row for row in fillsim_rows
        if row.get("pipeline") == label and row.get("schema") == "shadow_fillsim_result_v1"
    ]
    sim_by_key: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    malformed_sim_identity = 0
    for row in selected_sim:
        seq = as_int(row.get("candidate_seq"))
        target = as_int(row.get("target_block"))
        if seq is None or target is None:
            malformed_sim_identity += 1
            continue
        sim_by_key[(seq, target)].append(row)

    expected_slots: dict[tuple[int, int], int] = {}
    expected_rejected_slots: dict[tuple[int, int], int] = {}
    for seq, row in plan_built.items():
        qb = as_int(row.get("quote_block"))
        if qb is None:
            continue
        expected_slots[(seq, qb + 1)] = 1
        expected_slots[(seq, qb + 2)] = 2
    for seq, row in plan_rejected.items():
        qb = as_int(row.get("quote_block"))
        if qb is None:
            continue
        expected_rejected_slots[(seq, qb + 1)] = 1
        expected_rejected_slots[(seq, qb + 2)] = 2

    # TraceGas sidecar join
    trace_index, trace_ambiguous = join_tracegas_index(tracegas_rows)

    # 3. 统计 coverage 与执行事件
    coverage_outcomes: Counter[str] = Counter()
    duplicate_sim_rows = 0
    extra_sim_keys = 0
    unknown_slots = 0
    executed_events: list[dict[str, Any]] = []
    all_built_sim_events: list[dict[str, Any]] = []
    skip_guard_counts: Counter[str] = Counter()
    missing_slots = 0
    rejected_observed_slots = 0
    rejected_missing_slots = 0
    rejected_duplicate_rows = 0
    rejected_unknown_slots = 0
    per_offset_coverage = {offset: Counter() for offset in (1, 2)}

    for key, rows in sim_by_key.items():
        if key not in expected_slots and key not in expected_rejected_slots:
            extra_sim_keys += 1
            continue
        if key in expected_rejected_slots and key not in expected_slots:
            if len(rows) > 1:
                rejected_duplicate_rows += len(rows) - 1
                rejected_unknown_slots += 1
            elif str(rows[0].get("outcome", "")).upper() != "NOT_SIMULATABLE_PLAN_REJECTED":
                rejected_unknown_slots += 1
            continue

        if len(rows) > 1:
            duplicate_sim_rows += len(rows) - 1
            coverage_outcomes["UNKNOWN_DUPLICATE_RESULT"] += 1
            unknown_slots += 1
            offset = expected_slots[key]
            per_offset_coverage[offset]["duplicate"] += 1
            per_offset_coverage[offset]["unknown"] += 1
            continue

        sim = rows[0]
        outcome = str(sim.get("outcome", "UNKNOWN")).upper()
        offset = expected_slots[key]
        events = sim.get("events") if isinstance(sim.get("events"), list) else []

        # TraceGas join 匹配
        calldata = sim.get("calldata")
        is_cd_valid = is_valid_even_hex(calldata)
        cd_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest() if is_cd_valid else ""
        b_hash = str(sim.get("target_block_hash", "")).strip().lower()
        is_bhash_valid = is_valid_32byte_hash(b_hash)
        f_addr = str(sim.get("from", "")).strip().lower()
        is_from_valid = is_valid_hex_address(f_addr)
        t_addr = str(sim.get("to", "")).strip().lower()
        is_to_valid = is_valid_hex_address(t_addr)
        t_key = (cd_sha, b_hash, f_addr, t_addr)

        f_gas_limit, f_gas_status = parse_request_gas_limit(sim.get("gas"))
        cand_gas_limit, cand_gas_status = parse_request_gas_limit(plan_built[key[0]].get("gas_limit"))

        sim_gas_used: int | None = None
        gas_join_status = "UNKNOWN_NO_TRACEGAS"
        if trace_index or trace_ambiguous:
            if not is_cd_valid:
                gas_join_status = "UNKNOWN_INVALID_CALLDATA_HEX"
            elif not is_bhash_valid:
                gas_join_status = "UNKNOWN_INVALID_BLOCK_HASH"
            elif not (is_from_valid and is_to_valid):
                gas_join_status = "UNKNOWN_INVALID_ADDRESS"
            elif f_gas_limit is None:
                gas_join_status = f"UNKNOWN_INVALID_REQUEST_GAS_{f_gas_status}"
            elif t_key in trace_ambiguous:
                gas_join_status = "UNKNOWN_AMBIGUOUS_COLLISION"
            elif t_key not in trace_index:
                gas_join_status = "UNKNOWN_MISSING_TRACEGAS"
            else:
                matched_item = trace_index[t_key]
                s_limit = matched_item["gas_limit"]
                if s_limit != f_gas_limit:
                    gas_join_status = "UNKNOWN_GAS_IDENTITY_MISMATCH"
                elif cand_gas_limit is not None and s_limit != cand_gas_limit:
                    gas_join_status = "UNKNOWN_CANDIDATE_GAS_IDENTITY_MISMATCH"
                else:
                    sim_gas_used = matched_item["verified_gas"]
                    gas_join_status = "MATCHED"

        sim_record_item = {
            "seq": key[0],
            "target": key[1],
            "offset": offset,
            "sim": sim,
            "outcome": outcome,
            "sim_gas_used": sim_gas_used,
            "gas_join_status": gas_join_status,
        }
        all_built_sim_events.append(sim_record_item)

        if (
            outcome == "ARBEXECUTED"
            and len(events) == 1
            and events[0].get("kind") == "ArbExecuted"
            and str(sim.get("eth_call_outcome", "")).upper() == "RETURNED"
        ):
            coverage_outcomes["ArbExecuted"] += 1
            per_offset_coverage[offset]["ArbExecuted"] += 1
            executed_events.append({
                "seq": key[0],
                "target": key[1],
                "offset": offset,
                "sim": sim,
                "event": events[0],
                "sim_gas_used": sim_gas_used,
                "gas_join_status": gas_join_status,
            })
        elif outcome == "ARBSKIPPED" and len(events) == 1 and events[0].get("kind") == "ArbSkipped":
            coverage_outcomes["ArbSkipped"] += 1
            per_offset_coverage[offset]["ArbSkipped"] += 1
            skip_guard_counts[str(events[0].get("guard_index", "UNKNOWN"))] += 1
        elif outcome == "CHAIN_REVERT":
            coverage_outcomes["KNOWN_CHAIN_REVERT"] += 1
            per_offset_coverage[offset]["KNOWN_CHAIN_REVERT"] += 1
        else:
            coverage_outcomes["UNKNOWN_OR_UNCLASSIFIED"] += 1
            unknown_slots += 1
            per_offset_coverage[offset]["unknown"] += 1

    for key in expected_slots:
        if key not in sim_by_key:
            missing_slots += 1
            coverage_outcomes["UNKNOWN_MISSING_RESULT"] += 1
            unknown_slots += 1
            offset = expected_slots[key]
            per_offset_coverage[offset]["missing"] += 1
            per_offset_coverage[offset]["unknown"] += 1

    for key in expected_rejected_slots:
        if key not in sim_by_key:
            rejected_missing_slots += 1
        elif (
            len(sim_by_key[key]) == 1
            and str(sim_by_key[key][0].get("outcome", "")).upper() == "NOT_SIMULATABLE_PLAN_REJECTED"
        ):
            rejected_observed_slots += 1

    # 4. Gross 毛利与去重 (Dedup selection: SAME candidate for gross and gas per key)
    gross_sum = Decimal(0)
    converted_count = 0
    unknown_gross = 0
    offset_gross_sum = {offset: Decimal(0) for offset in (1, 2)}
    offset_converted_count = Counter()
    offset_unknown_gross = Counter()
    fee_cap_sum = Decimal(0)
    fee_cap_count = 0
    offset_fee_cap_sum = {offset: Decimal(0) for offset in (1, 2)}
    offset_fee_cap_count = Counter()

    # block + unordered pair 结构: 存储同一最佳 candidate 记录对象，确保 gross 与 gas 来自同一行
    block_pair_candidates: dict[int, dict[tuple[int, tuple[str, str]], dict[str, Any]]] = {1: {}, 2: {}}
    unkeyed_pair_events = 0
    missing_fee_caps = 0

    with localcontext() as context:
        context.prec = 100
        for item in executed_events:
            built_row = plan_built[item["seq"]]
            plan = built_row.get("plan") if isinstance(built_row.get("plan"), dict) else {}
            if not plan and isinstance(built_row.get("candidate_order"), dict):
                cand_order = built_row["candidate_order"]
                if isinstance(cand_order.get("arb_plan"), dict):
                    plan = cand_order["arb_plan"]
            token_quote = plan.get("tokenQuote")
            event = item["event"]
            raw = event.get("realized_profit_quote_raw")
            quote_usd = decimal_value(built_row.get("quote_token_usd"))
            decimals = quote_decimals.get(token_quote.lower()) if isinstance(token_quote, str) else None
            event_quote = event.get("token_quote")
            event_base = event.get("token_base")
            plan_base = plan.get("tokenBase")
            gross_usd = None

            if (
                isinstance(token_quote, str)
                and isinstance(event_quote, str)
                and token_quote.lower() == event_quote.lower()
                and decimals is not None
                and isinstance(plan_base, str)
                and isinstance(event_base, str)
                and plan_base.lower() == event_base.lower()
                and quote_usd is not None
                and quote_usd > 0
            ):
                try:
                    raw_amount = int(raw)
                    if raw_amount >= 0:
                        gross_usd = (Decimal(raw_amount) / (Decimal(10) ** decimals)) * quote_usd
                except (TypeError, ValueError, InvalidOperation):
                    gross_usd = None

            if gross_usd is None:
                unknown_gross += 1
                offset_unknown_gross[item["offset"]] += 1
            else:
                gross_sum += gross_usd
                converted_count += 1
                offset_gross_sum[item["offset"]] += gross_usd
                offset_converted_count[item["offset"]] += 1
                pair = pair_from_candidate(built_row)
                if pair is None:
                    unkeyed_pair_events += 1
                else:
                    pair_key = (item["target"], pair)
                    cand_record = {
                        "seq": item["seq"],
                        "gross_usd": gross_usd,
                        "sim_gas_used": item["sim_gas_used"],
                        "gas_join_status": item["gas_join_status"],
                        "eth_usd": decimal_value(built_row.get("eth_usd")),
                    }
                    prior = block_pair_candidates[item["offset"]].get(pair_key)
                    if prior is None or gross_usd > prior["gross_usd"]:
                        # 严格选取同一条 candidate 用于 gross 与 gas
                        block_pair_candidates[item["offset"]][pair_key] = cand_record

            gas_limit = as_int(built_row.get("gas_limit"))
            max_fee = as_int(built_row.get("max_fee_per_gas"))
            eth_usd = decimal_value(built_row.get("eth_usd"))
            if gas_limit is not None and max_fee is not None and eth_usd is not None and eth_usd > 0:
                fee_cap = Decimal(gas_limit) * Decimal(max_fee) * eth_usd / (Decimal(10) ** 18)
                fee_cap_sum += fee_cap
                fee_cap_count += 1
                offset_fee_cap_sum[item["offset"]] += fee_cap
                offset_fee_cap_count[item["offset"]] += 1
            else:
                missing_fee_caps += 1

    # 5. 有效小时与 offset 统计
    hours = effective_seconds / Decimal(3600) if effective_seconds > 0 else Decimal(0)
    offset_stats: dict[str, Any] = {}

    for offset in (1, 2):
        name = f"q+{offset}"
        expected_for_offset = sum(v == offset for v in expected_slots.values())
        known_for_offset = sum(
            per_offset_coverage[offset][k] for k in ("ArbExecuted", "ArbSkipped", "KNOWN_CHAIN_REVERT")
        )
        offset_complete = expected_for_offset > 0 and known_for_offset == expected_for_offset
        gross_complete = offset_complete and offset_unknown_gross[offset] == 0

        # 去重总毛利与同 candidate gas
        dedup_dict = block_pair_candidates[offset]
        dedup_gross_sum = sum((c["gross_usd"] for c in dedup_dict.values()), Decimal(0))

        # 检查 dedup gas 完整性 (必须选自同一个 candidate)
        dedup_gas_vals = [c["sim_gas_used"] for c in dedup_dict.values() if isinstance(c["sim_gas_used"], int)]
        dedup_gas_complete = len(dedup_gas_vals) == len(dedup_dict) and len(dedup_dict) > 0

        # 算同 candidate 条件 L2 成本
        dedup_l2_cost_sum = Decimal(0)
        dedup_l2_cost_valid = True
        for c in dedup_dict.values():
            if isinstance(c["sim_gas_used"], int) and c["eth_usd"] is not None and c["eth_usd"] > 0:
                cost = (Decimal(c["sim_gas_used"]) * Decimal(gas_price_wei) * c["eth_usd"]) / (Decimal(10) ** 18)
                dedup_l2_cost_sum += cost
            else:
                dedup_l2_cost_valid = False

        offset_unkeyed = sum(
            1 for ev in executed_events
            if ev["offset"] == offset and pair_from_candidate(plan_built[ev["seq"]]) is None
        )

        offset_stats[name] = {
            "expected_offsets": expected_for_offset,
            "ArbExecuted": per_offset_coverage[offset]["ArbExecuted"],
            "ArbSkipped": per_offset_coverage[offset]["ArbSkipped"],
            "known_chain_revert": per_offset_coverage[offset]["KNOWN_CHAIN_REVERT"],
            "missing_offsets": per_offset_coverage[offset]["missing"],
            "duplicate_result_slots": per_offset_coverage[offset]["duplicate"],
            "unknown_offsets": per_offset_coverage[offset]["unknown"],
            "coverage_complete": offset_complete,
            "executed_fraction_of_built": safe_ratio(per_offset_coverage[offset]["ArbExecuted"], built),
            "executed_fraction_of_seen": safe_ratio(per_offset_coverage[offset]["ArbExecuted"], seen),
            "converted_executions": offset_converted_count[offset],
            "unknown_gross_conversions": offset_unknown_gross[offset],
            "gross_usd_sum_observed_partial_diagnostic_only": money_string(offset_gross_sum[offset]),
            "gross_usd_per_effective_hour_observed_partial_diagnostic_only": (
                money_string(offset_gross_sum[offset] / hours) if hours > 0 else None
            ),
            "block_pair_dedup_key_count": len(dedup_dict),
            "block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only": money_string(dedup_gross_sum),
            "block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only": (
                money_string(dedup_gross_sum / hours) if hours > 0 else None
            ),
            "dedup_same_candidate_gas_sum": sum(dedup_gas_vals) if dedup_gas_complete else None,
            "dedup_conditional_l2_cost_usd": money_string(dedup_l2_cost_sum) if dedup_l2_cost_valid and dedup_dict else None,
            "unkeyed_pair_events": offset_unkeyed,
            "planned_max_fee_upper_bound_usd_on_executed_rows": (
                money_string(offset_fee_cap_sum[offset])
                if offset_fee_cap_count[offset] == per_offset_coverage[offset]["ArbExecuted"]
                else None
            ),
        }

    # 6. 全发送策略 (All-built send policy) 统计
    all_built_valid_gas = [
        ev["sim_gas_used"] for ev in all_built_sim_events if isinstance(ev["sim_gas_used"], int)
    ]
    all_built_gas_count = len(all_built_valid_gas)

    # 7. 退化检测 (Degeneracy detection)
    is_degenerate, degeneracy_reasons = check_degeneracy(
        total_n=seen,
        built_n=built,
        valid_gas_n=all_built_gas_count if tracegas_rows else None,
    )

    # 8. 完整性判定 (Completeness criteria)
    expected_count = len(expected_slots)
    valid_observed_slots = sum(coverage_outcomes[k] for k in ("ArbExecuted", "ArbSkipped", "KNOWN_CHAIN_REVERT"))

    observer_checks_ok = True
    # 核对 fillsim run_end
    run_ends = [row for row in fillsim_rows if row.get("schema") == "shadow_fillsim_run_end_v1"]
    fillsim_run_end = run_ends[0] if run_ends else {}
    collector_complete = bool(fillsim_run_end.get("complete", False)) and malformed_fillsim_rows == 0

    local_data_complete = (
        malformed_candidate_rows == 0
        and ignored_candidate_rows == 0
        and not any(duplicate_events.values())
        and missing_slots == 0
        and rejected_missing_slots == 0
        and rejected_duplicate_rows == 0
        and rejected_unknown_slots == 0
        and rejected_observed_slots == len(expected_rejected_slots)
        and built_missing_quote_block == 0
        and rejected_missing_quote_block == 0
        and duplicate_sim_rows == 0
        and extra_sim_keys == 0
        and malformed_sim_identity == 0
        and unknown_slots == 0
        and missing_seen == 0
        and preplan_unknown == 0
        and identity_mismatch == 0
        and gate_unknown == 0
        and gate_orphan_results == 0
        and context_modes == {label}
        and len(context_config_shas) == 1
    )

    overall_complete = (
        local_data_complete
        and collector_complete
        and sup_info.get("alive_ge_3600s", False)
        and sup_info.get("all_children_exit_0", False)
        and sup_info.get("required_children_present", False)
        and not is_degenerate
    )

    # Formal EV 判定: 若不完整，则为 UNKNOWN，同时保留计算已知子集
    for offset in (1, 2):
        name = f"q+{offset}"
        if overall_complete and offset_stats[name]["coverage_complete"] and offset_stats[name]["unknown_gross_conversions"] == 0:
            offset_stats[name]["gross_usd_sum"] = offset_stats[name]["gross_usd_sum_observed_partial_diagnostic_only"]
            offset_stats[name]["gross_usd_per_effective_hour"] = offset_stats[name]["gross_usd_per_effective_hour_observed_partial_diagnostic_only"]
            offset_stats[name]["block_pair_dedup_gross_usd_max_per_key"] = offset_stats[name]["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"]
            offset_stats[name]["block_pair_dedup_gross_usd_per_effective_hour"] = offset_stats[name]["block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"]
        else:
            offset_stats[name]["gross_usd_sum"] = None
            offset_stats[name]["gross_usd_per_effective_hour"] = None
            offset_stats[name]["block_pair_dedup_gross_usd_max_per_key"] = None
            offset_stats[name]["block_pair_dedup_gross_usd_per_effective_hour"] = None

    # 动态拼装结论句 (严格无预先写死，由判据变量拼装，能随数据翻转)
    verdict_items: list[str] = []
    if overall_complete:
        verdict_items.append(f"数据完整性核验通过 (有效秒数={sup_info.get('common_valid_seconds')}s >= 3600s)")
    else:
        unmet_reasons: list[str] = []
        if not sup_info.get("alive_ge_3600s"):
            unmet_reasons.append(f"运行时间不足 ({sup_info.get('time_diff_to_3600s')})")
        if not sup_info.get("required_children_present"):
            unmet_reasons.append(f"缺少必需子进程集合 ({sup_info.get('children_exit_codes')})")
        if not sup_info.get("all_children_exit_0"):
            unmet_reasons.append(f"子进程非0退出或异常 ({sup_info.get('children_exit_codes')})")
        if not collector_complete:
            unmet_reasons.append(f"模拟采集未标记complete (incomplete_rows={fillsim_run_end.get('incomplete_rows')})")
        if preplan_unknown > 0:
            unmet_reasons.append(f"存在preplan_unknown候选 (count={preplan_unknown})")
        if is_degenerate:
            unmet_reasons.append(f"判据退化 ({'; '.join(degeneracy_reasons)})")
        verdict_items.append(f"数据完整性未满足 (原因: {'; '.join(unmet_reasons)})")

    formal_ev_status = "VALID" if overall_complete else "FORMAL_EV_UNKNOWN"
    verdict_items.append(f"正规期望判定={formal_ev_status} (结论为负是可接受甚至预期的结果，绝不粉饰)")

    return {
        "label": label,
        "input_identity": {
            "candidate_sha256": sha256_file(c_path),
            "plan_config_sha256": sha256_file(cfg_path),
            "fillsim_sha256": sha256_file(f_path),
            "tracegas_sha256": sha256_file(tracegas_path) if tracegas_path and Path(tracegas_path).exists() else None,
        },
        "run_context": {
            "quote_modes": sorted(context_modes),
            "config_sha256_values": sorted(context_config_shas),
            "run_ids": sorted(context_run_ids),
            "quote_mode_matches_label": context_modes == {label},
        },
        "effective_seconds": money_string(effective_seconds),
        "effective_hours": money_string(hours),
        "supervisor_verification": sup_info,
        "degeneracy": {
            "is_degenerate": is_degenerate,
            "reasons": degeneracy_reasons,
            "excluded_from_main_verdict": is_degenerate,
        },
        "data_complete": overall_complete,
        "local_data_complete": local_data_complete,
        "lifecycle": {
            "unique_candidate_seq": len(by_seq),
            "candidate_seen": seen,
            "plan_built_unique": built,
            "plan_rejected_unique": rejected,
            "preplan_unknown_unique": preplan_unknown,
            "plan_built_missing_candidate_seen": missing_seen,
            "identity_mismatch_unique": identity_mismatch,
            "built_fraction_of_seen": safe_ratio(built, seen),
            "rejected_fraction_of_seen": safe_ratio(rejected, seen),
            "preplan_unknown_fraction_of_seen": safe_ratio(preplan_unknown, seen),
            "duplicate_event_rows": dict(sorted(duplicate_events.items())),
            "malformed_candidate_rows": malformed_candidate_rows,
            "candidate_rows_without_seq": ignored_candidate_rows,
        },
        "gate": {
            "denominator_plan_built": built,
            "gate_result_covered": sum(gate_counts.values()),
            "gate_result_coverage_fraction_of_plan_built": safe_ratio(sum(gate_counts.values()), built),
            "accepted": gate_counts.get("accepted", 0),
            "refused": gate_counts.get("refused", 0),
            "accepted_fraction_of_plan_built": safe_ratio(gate_counts.get("accepted", 0), built),
            "accepted_fraction_of_observed_gate_results": safe_ratio(gate_counts.get("accepted", 0), sum(gate_counts.values())),
            "unknown_or_missing_result": gate_unknown,
            "orphan_gate_result_rows_without_plan_built": gate_orphan_results,
            "submit_mode_results": dict(sorted(submit_counts.items())),
            "note": "Gate accepted 仅表示 check_and_reserve 接受；不表示实盘可发送或 would-send。",
        },
        "simulation_coverage": {
            "expected_plan_built_offsets": expected_count,
            "observed_expected_offsets": valid_observed_slots,
            "missing_offsets": missing_slots,
            "duplicate_result_rows": duplicate_sim_rows,
            "unknown_offsets": unknown_slots,
            "expected_plan_rejected_not_simulatable_offsets": len(expected_rejected_slots),
            "observed_plan_rejected_not_simulatable_offsets": rejected_observed_slots,
            "missing_plan_rejected_offsets": rejected_missing_slots,
            "duplicate_plan_rejected_result_rows": rejected_duplicate_rows,
            "unknown_plan_rejected_offsets": rejected_unknown_slots,
            "extra_simulation_keys": extra_sim_keys,
            "malformed_sim_identity_rows": malformed_sim_identity,
            "outcomes": dict(sorted(coverage_outcomes.items())),
            "arb_skipped_guard_index_counts": dict(sorted(skip_guard_counts.items())),
        },
        "gross": {
            "successful_ArbExecuted_rows": len(executed_events),
            "converted_rows": converted_count,
            "unknown_conversion_rows": unknown_gross,
            "by_offset": offset_stats,
            "both_offsets_diagnostic_sum_usd_not_hourly_or_product_metric": None,
            "both_offsets_observed_partial_sum_usd_diagnostic_only": money_string(gross_sum),
            "both_offsets_diagnostic_not_hourly_or_product_metric": True,
            "unkeyed_pair_events": unkeyed_pair_events,
            "interpretation": "unsigned block-state 反事实 gross；q+1 与 q+2 互斥独立不相加；去重对每个 target block + 无序 token pair 取最大值选同一候选，非可实现累计 PNL。",
        },
        "fees_and_gas": {
            "fee_cap_bound_rows": fee_cap_count,
            "unknown_fee_cap_rows": missing_fee_caps,
            "planned_max_fee_upper_bound_usd_on_executed_rows": (
                money_string(fee_cap_sum) if missing_fee_caps == 0 else None
            ),
            "tracegas_input_provided": bool(tracegas_rows),
            "all_built_send_policy_valid_gas_calls": all_built_gas_count,
            "all_built_send_policy_total_built_calls": len(all_built_sim_events),
            "all_built_gas_used_sum": sum(all_built_valid_gas) if all_built_gas_count > 0 else None,
            "net_pnl_usd": "FORMAL_NET_PNL_UNKNOWN",
            "net_pnl_reason": "无法折算，原因是 缺少真实收据gasPrice与未测L1费用",
            "conditional_gas_price_wei_assumption": str(gas_price_wei),
        },
        "assembled_verdict": "; ".join(verdict_items),
    }


def compare_two_modes(baseline: dict[str, Any], extension: dict[str, Any]) -> dict[str, Any]:
    """对比基线组与扩展组指标。

    严格遵循: 差值为观测算术差，因非同期进行，不具备随机对照因果效力，绝非全链实际 PnL。
    """
    diff_report: dict[str, Any] = {
        "nature": "两个非同期窗口的观测算术差，不可解释为随机对照因果增益或全链实际PnL",
        "immutable_inputs_match": (
            baseline["input_identity"]["plan_config_sha256"] == extension["input_identity"]["plan_config_sha256"]
        ),
        "metrics_diff": {},
    }

    base_hours = decimal_value(baseline.get("effective_hours")) or Decimal(0)
    ext_hours = decimal_value(extension.get("effective_hours")) or Decimal(0)

    for offset in (1, 2):
        name = f"q+{offset}"
        b_off = baseline["gross"]["by_offset"][name]
        e_off = extension["gross"]["by_offset"][name]

        b_gross_h = decimal_value(b_off.get("gross_usd_per_effective_hour_observed_partial_diagnostic_only"))
        e_gross_h = decimal_value(e_off.get("gross_usd_per_effective_hour_observed_partial_diagnostic_only"))
        gross_h_diff = (e_gross_h - b_gross_h) if (e_gross_h is not None and b_gross_h is not None) else None

        b_dedup_h = decimal_value(b_off.get("block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"))
        e_dedup_h = decimal_value(e_off.get("block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"))
        dedup_h_diff = (e_dedup_h - b_dedup_h) if (e_dedup_h is not None and b_dedup_h is not None) else None

        b_exec = b_off.get("ArbExecuted", 0)
        e_exec = e_off.get("ArbExecuted", 0)

        diff_report["metrics_diff"][name] = {
            "executed_count_diff": f"扩展组={e_exec}, 基线组={b_exec}, 差值={e_exec - b_exec}",
            "gross_usd_per_hour_diff": (
                f"扩展组={money_string(e_gross_h)}, 基线组={money_string(b_gross_h)}, 差值={money_string(gross_h_diff)}"
                if gross_h_diff is not None
                else "无法折算，原因是 存在缺失毛利或不完整模式"
            ),
            "dedup_gross_usd_per_hour_diff": (
                f"扩展组={money_string(e_dedup_h)}, 基线组={money_string(b_dedup_h)}, 差值={money_string(dedup_h_diff)}"
                if dedup_h_diff is not None
                else "无法折算，原因是 存在缺失去重毛利"
            ),
        }

    return diff_report


def generate_markdown_report(summary: dict[str, Any]) -> str:
    """生成中文分析报告，结论句全由判据变量拼装，无形容词无证据现象。"""
    lines: list[str] = [
        "# T-007 影子输入扩展与成交模拟分析报告",
        "",
        "> **核心原则**: 结论为负是可接受甚至预期的结果，绝不粉饰。任何比较均为非同期窗口算术差，非因果增益。",
        "",
        "## 1. 运行与完整性裁决",
        "",
        "| 模式 | 有效时长 (s) | 时长>=3600s | 子进程退出码0 | 判据退化 | 正规期望判定 | 组装裁决描述 |",
        "|---|---:|:---:|:---:|:---:|:---:|---|",
    ]

    for label, mode in summary["modes"].items():
        sup = mode["supervisor_verification"]
        degen = mode["degeneracy"]
        eff_s = mode.get("effective_seconds") or "UNKNOWN"
        time_ok = "是" if sup.get("alive_ge_3600s") else "否"
        child_ok = "是" if sup.get("all_children_exit_0") else "否"
        degen_str = "退化排除" if degen.get("is_degenerate") else "正常"
        formal_str = "VALID" if mode.get("data_complete") else "UNKNOWN"
        verdict = mode.get("assembled_verdict", "")

        lines.append(
            f"| {label} | {eff_s} | {time_ok} | {child_ok} | {degen_str} | {formal_str} | {verdict} |"
        )

    lines.extend([
        "",
        "## 2. 候选生命周期与覆盖率 (各分母独立暴露)",
        "",
        "| 模式 | seen | built (built/seen) | rejected (rej/seen) | preplan_unknown | Gate acc/ref/unknown |",
        "|---|---:|---:|---:|---:|---:|",
    ])

    for label, mode in summary["modes"].items():
        lc = mode["lifecycle"]
        gate = mode["gate"]
        built_ratio = f"{lc['built_fraction_of_seen']:.4f}" if lc.get("built_fraction_of_seen") is not None else "N/A"
        rej_ratio = f"{lc['rejected_fraction_of_seen']:.4f}" if lc.get("rejected_fraction_of_seen") is not None else "N/A"
        lines.append(
            f"| {label} | {lc['candidate_seen']} | {lc['plan_built_unique']} ({built_ratio}) | "
            f"{lc['plan_rejected_unique']} ({rej_ratio}) | {lc['preplan_unknown_unique']} | "
            f"{gate['accepted']}/{gate['refused']}/{gate['unknown_or_missing_result']} |"
        )

    lines.extend([
        "",
        "## 3. q+1 与 q+2 模拟度量 (互斥独立不相加)",
        "",
        "| 模式 | Offset | Executed (exec/built) | Skipped | Revert | Unknown | 观测毛利/h (USD) | 观测去重毛利/h (USD) |",
        "|---|:---:|---:|---:|---:|---:|---:|---:|",
    ])

    for label, mode in summary["modes"].items():
        gross = mode["gross"]
        built_n = mode["lifecycle"]["plan_built_unique"]
        for offset_name in ("q+1", "q+2"):
            off = gross["by_offset"][offset_name]
            exec_ratio = f"{off['executed_fraction_of_built']:.4f}" if off.get("executed_fraction_of_built") is not None else "N/A"
            obs_gross_h = off.get("gross_usd_per_effective_hour_observed_partial_diagnostic_only") or "UNKNOWN"
            obs_dedup_h = off.get("block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only") or "UNKNOWN"
            lines.append(
                f"| {label} | {offset_name} | {off['ArbExecuted']} ({exec_ratio}) | {off['ArbSkipped']} | "
                f"{off['known_chain_revert']} | {off['unknown_offsets']} | {obs_gross_h} | {obs_dedup_h} |"
            )

    lines.extend([
        "",
        "## 4. 费用、Gas 与净额判定",
        "",
        "- **实际收据与 GasPrice**: 无实际 receipt 或真实 gasPrice 证据，不编造数据。",
        "- **L1 费用缺失**: L1 fee absent，正式净额判定为 `FORMAL_NET_PNL_UNKNOWN`。",
        "- **去重规则**: 对每个 target block + 无序 token pair，由毛利最大 candidate 的同一条记录决定去重 gas，严禁最大毛利拼接最小 gas。",
        "",
    ])

    if "comparison" in summary and summary["comparison"]:
        lines.extend([
            "## 5. 基线与扩展对比 (非同期观测算术差)",
            "",
            f"- **性质**: {summary['comparison'].get('nature')}",
            f"- **不可变输入配置一致性**: {'匹配' if summary['comparison'].get('immutable_inputs_match') else '不匹配'}",
            "",
        ])
        for off_name, diff_vals in summary["comparison"].get("metrics_diff", {}).items():
            lines.append(f"### {off_name} 差异")
            for k, v in diff_vals.items():
                lines.append(f"- **{k}**: {v}")
            lines.append("")

    return "\n".join(lines)


def parse_labeled_arg(items: list[str] | None, name: str) -> dict[str, str]:
    """解析 LABEL=PATH 命令行参数。"""
    if not items:
        return {}
    parsed: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"--{name} 参数格式必须为 LABEL=VALUE: {item}")
        label, val = item.split("=", 1)
        label = label.strip()
        val = val.strip()
        if not label or not val:
            raise ValueError(f"--{name} 存在空键或空值: {item}")
        if label in parsed:
            raise ValueError(f"--{name} 存在重复标签: {label}")
        parsed[label] = val
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", action="append", required=True, metavar="LABEL=PATH")
    parser.add_argument("--fillsim", required=True, type=Path)
    parser.add_argument("--plan-config", action="append", required=True, metavar="LABEL=PATH")
    parser.add_argument("--supervisor", action="append", metavar="LABEL=PATH", help="supervisor_final.json 或 supervisor.jsonl")
    parser.add_argument("--tracegas", action="append", metavar="LABEL=PATH", help="可选 tracegas sidecar JSONL")
    parser.add_argument("--effective-seconds", action="append", metavar="LABEL=SECONDS")
    parser.add_argument("--gas-price-wei", type=int, default=10_000_000, help="基准常数 gas_price_wei 假设")
    parser.add_argument("--outdir", required=True, type=Path)

    args = parser.parse_args(argv)

    try:
        candidates = parse_labeled_arg(args.candidate, "candidate")
        configs = parse_labeled_arg(args.plan_config, "plan-config")
        supervisors = parse_labeled_arg(args.supervisor, "supervisor")
        tracegas_map = parse_labeled_arg(args.tracegas, "tracegas")
        seconds_map = parse_labeled_arg(args.effective_seconds, "effective-seconds")

        # 检查候选与配置标签对应
        for label in candidates:
            if label not in configs:
                raise ValueError(f"缺少模式 {label} 的 plan-config")

        modes: dict[str, Any] = {}
        for label, cand_path in candidates.items():
            cfg_path = configs[label]
            sup_path = supervisors.get(label)
            tg_path = tracegas_map.get(label)

            eff_s: Decimal
            if label in seconds_map:
                parsed_s = decimal_value(seconds_map[label])
                if parsed_s is None or parsed_s <= 0:
                    raise ValueError(f"模式 {label} 的 effective-seconds 无效: {seconds_map[label]}")
                eff_s = parsed_s
            elif sup_path:
                sup_data = parse_supervisor_data(sup_path, label)
                cvs = decimal_value(sup_data.get("common_valid_seconds"))
                eff_s = cvs if cvs is not None else Decimal(0)
            else:
                eff_s = Decimal(0)

            modes[label] = analyze_single_mode(
                label=label,
                candidate_path=cand_path,
                fillsim_path=args.fillsim,
                plan_config_path=cfg_path,
                effective_seconds=eff_s,
                supervisor_path=sup_path,
                tracegas_path=tg_path,
                gas_price_wei=args.gas_price_wei,
            )

        comparison: dict[str, Any] | None = None
        if len(modes) == 2:
            labels = list(modes.keys())
            comparison = compare_two_modes(modes[labels[0]], modes[labels[1]])

        manifest = {
            "schema": SCHEMA_EXPANSION_ANALYSIS,
            "reused_frozen_analyzer_sha256": FROZEN_ANALYZER_SHA256,
            "reused_frozen_fillsim_sha256": FROZEN_FILLSIM_SHA256,
            "accepted_tracegas_wrapper_commit": TRACEGAS_WRAPPER_COMMIT,
            "accepted_tracegas_wrapper_sha256": TRACEGAS_WRAPPER_SHA256,
            "modes": modes,
            "comparison": comparison,
        }

        args.outdir.mkdir(parents=True, exist_ok=True)
        (args.outdir / "analysis.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        report_md = generate_markdown_report(manifest)
        (args.outdir / "analysis.md").write_text(report_md, encoding="utf-8")

        print(json.dumps({
            "outdir": str(args.outdir),
            "modes_analyzed": list(modes),
            "all_data_complete": all(m["data_complete"] for m in modes.values()),
        }, ensure_ascii=False))

        return 0
    except Exception as exc:
        print(f"analysis failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
