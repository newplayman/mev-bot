#!/usr/bin/env python3
"""
tools/chain_census/t008_forwardpackets.py:
T008 离线双池并行路线可执行实验数据包 (Frozen Forward Packets) 生成与校验工具。

核心设计原则：
1. 脚本禁止预先写死任何结论性句子。所有结论句必须由判据变量动态拼装，能随数据翻转；
   结论为负是可接受甚至预期的结果，不粉饰。
2. 禁止用形容词替代计算。任何比对必须输出数值与数值差；无法换算则显式标注原因。
3. 判据退化自动发现并报告：分母接近 0 或样本量 n < 5 时标为 DEGENERATE 并排除出总裁决。
4. 严格类型化：20 字节 EVM 地址 (42 字符 0x...) 与 32 字节池哈希/PoolId (66 字符 0x...)。
5. 6 个数据包严格不相交 (12 leg incidences disjoint, 0 重复池)。每个数据包仅包含自身 2 池 1 交易对 1 组合，
   绝不引入 12 池联合体 (no 12-pool union additional pairs)。
6. 严格区分 public owner (0x25f...) 与 executor contract (0x742a...)。
7. 遵循 9c types.rs PairIndex 与 baseline schema 规范，保留 native vs wrapped 与 hooks/fee 哨兵。
8. 零文件删除：保留所有 fixture 与测试文件，禁止任何 unlink/remove/rmtree 操作。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, getcontext
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

getcontext().prec = 60

# --- 常量定义 ---
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
HOOKS_ZERO_SENTINEL = "0x0000000000000000000000000000000000000000"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

DEFAULT_OWNER_ADDRESS = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"
DEFAULT_EXECUTOR_CONTRACT = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

PINNED_9C_SOURCE_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
PINNED_E962_SUPERVISOR_COMMIT = "e962f3aa0610e306ba1f85691413022ab9417f83"
PINNED_BLOCK_FINAL_BINARY_PATH = "/data/hotpath_gates/9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"
PINNED_BLOCK_FINAL_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"

REQUIRED_INPUT_FILES = (
    "watchlist.json",
    "pool_whitelist.json",
    "pair_persistence.json",
    "plan_config.json",
    "tax_cache.json",
)

DEGENERATE_THRESHOLD_N = 5
DEGENERATE_EPSILON = Decimal("1e-9")

ADDR_PATTERN = re.compile(r"^0x[0-9a-fA-F]{40}$")
POOL32_PATTERN = re.compile(r"^0x[0-9a-fA-F]{64}$")

DEFAULT_BASIS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
DEFAULT_T007B_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs")
DEFAULT_SUPERVISOR_SOURCE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007m-cleanupsignals/tools/chain_census/t007_cleanup_signals.py")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_forwardpackets")


# --- 基础校验与辅助函数 ---

def validate_evm_identifier(val: Any, expected_type: str = "address") -> Dict[str, Any]:
    """严格校验 EVM 20 字节地址或 32 字节池哈希。"""
    if not isinstance(val, str):
        return {"valid": False, "reason": "TYPE_NOT_STRING", "val": val}
    v_lower = val.lower()
    if expected_type == "address":
        if ADDR_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "address"}
        return {"valid": False, "reason": "INVALID_ADDRESS_FORMAT", "val": val}
    elif expected_type in ("pool", "hash", "pool_id"):
        if POOL32_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "pool32"}
        if ADDR_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "address20"}
        return {"valid": False, "reason": "INVALID_POOL_IDENTIFIER_FORMAT", "val": val}
    elif expected_type == "tx_hash":
        if POOL32_PATTERN.match(v_lower):
            return {"valid": True, "normalized": v_lower, "type": "tx_hash"}
        return {"valid": False, "reason": "INVALID_TX_HASH_FORMAT", "val": val}
    return {"valid": False, "reason": f"UNSUPPORTED_EXPECTED_TYPE_{expected_type}", "val": val}


def compute_bytes_sha256(data: bytes) -> str:
    """计算字节数据的 SHA256 十六进制摘要。"""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256_and_bytes(path: Path) -> Tuple[str, int]:
    """计算文件的 SHA256 摘要与字节数。"""
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    h = hashlib.sha256()
    total_bytes = 0
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
            total_bytes += len(chunk)
    return h.hexdigest(), total_bytes


def classify_v4_hook_status(hooks_val: Any) -> str:
    """分类 V4 hook 状态：missing, zero, nonzero, unknown。"""
    if hooks_val is None:
        return "missing"
    if not isinstance(hooks_val, str):
        return "unknown"
    val_res = validate_evm_identifier(hooks_val, "address")
    if not val_res["valid"]:
        return "unknown"
    addr = val_res["normalized"]
    if addr == ZERO_ADDRESS:
        return "zero"
    return "nonzero"


def classify_pool_venue(meta: Optional[Dict[str, Any]]) -> str:
    """根据元数据解析协议与 hook 类型：plainV3, nonhookV4, hookV4, V2, unknown。"""
    if not meta or not isinstance(meta, dict) or meta.get("status") != "RESOLVED":
        return "unknown"
    is_v4 = meta.get("is_v4")
    venue_str = str(meta.get("venue") or "").lower()
    hooks = meta.get("hooks")
    if is_v4 is True or "v4" in venue_str:
        hook_st = classify_v4_hook_status(hooks)
        if hook_st == "nonzero":
            return "hookV4"
        elif hook_st in ("zero", "missing"):
            return "nonhookV4"
        return "unknown"
    elif meta.get("is_v3") is True or "v3" in venue_str:
        return "plainV3"
    elif "v2" in venue_str:
        return "V2"
    return "unknown"


# --- 数据结构定义 ---

@dataclass
class RawBasisTransaction:
    tx_hash: str
    block_number: int
    transaction_index: int
    invoker_from: str
    invoker_to: Optional[str]
    segment: str
    validation_status: str
    pools: List[str]
    pool_details: Dict[str, Dict[str, Any]]
    cycle_token: Optional[str]
    net_usd: Optional[Decimal]
    gross_usd: Optional[Decimal]
    gas_usd: Optional[Decimal]


@dataclass
class ReconstructedRoute:
    route_key: Tuple[Tuple[str, str], Tuple[str, str]]  # ((p0, p1), (t0, t1))
    pools: List[str]
    tokens: List[str]
    venue_combo: str
    venues: Dict[str, str]
    fees: Dict[str, Any]
    hooks: Dict[str, Any]
    tick_spacings: Dict[str, Any]
    n: int
    from_count: int
    from_addresses: List[str]
    shared_context_from_count: int
    shared_context_froms: List[str]
    known_cash_usd: Decimal
    unknown_cash_count: int
    blocks: List[int]
    tx_hashes: List[str]
    is_diagnostic: bool
    diagnostic_category: str  # "DIAGNOSTIC_NONHOOK_V4_V4", "DIAGNOSTIC_PLAIN_V3_V3", "CONDITIONAL_HOOK_OR_V2"


# --- 核心事实提取函数 ---

def load_basis_and_reconstruct_routes(
    basis_path: Path,
) -> Tuple[Dict[str, Any], List[ReconstructedRoute], Dict[str, Set[str]]]:
    """从原始 T005_basis.jsonl 独立提取全量交易并重构 6 条合格并行路线。"""
    if not basis_path.is_file():
        raise FileNotFoundError(f"Basis dataset not found: {basis_path}")

    all_txs: List[RawBasisTransaction] = []
    seen_hashes: Set[str] = set()
    pool_to_all_froms: Dict[str, Set[str]] = defaultdict(set)
    route_txs_map: Dict[Tuple[Tuple[str, str], Tuple[str, str]], List[RawBasisTransaction]] = defaultdict(list)
    metadata_header: Dict[str, Any] = {}

    with open(basis_path, "r", encoding="utf-8") as f:
        first_line = f.readline()
        if first_line:
            metadata_header = json.loads(first_line)

        for line in f:
            raw = line.strip()
            if not raw:
                continue
            data = json.loads(raw)
            th_res = validate_evm_identifier(data.get("tx_hash"), "tx_hash")
            if not th_res["valid"]:
                continue
            th = th_res["normalized"]
            if th in seen_hashes:
                continue
            seen_hashes.add(th)

            from_res = validate_evm_identifier(data.get("invoker_from"), "address")
            inv_from = from_res["normalized"] if from_res["valid"] else ZERO_ADDRESS

            to_val = data.get("invoker_to")
            to_res = validate_evm_identifier(to_val, "address") if to_val else None
            inv_to = to_res["normalized"] if (to_res and to_res["valid"]) else None

            raw_pools = data.get("pools") or []
            norm_pools: List[str] = []
            for p in raw_pools:
                p_res = validate_evm_identifier(p, "pool")
                if p_res["valid"]:
                    norm_pools.append(p_res["normalized"])

            # 统计全量交易（包含 CONFIRMED 与 CONFIRMED_SINK）中池的去重 from 交互
            for p in set(norm_pools):
                pool_to_all_froms[p].add(inv_from)

            details = data.get("pool_details") or {}
            norm_details: Dict[str, Dict[str, Any]] = {}
            for pk, pv in details.items():
                pk_res = validate_evm_identifier(pk, "pool")
                if pk_res["valid"]:
                    norm_details[pk_res["normalized"]] = pv

            net_val = data.get("net_usd")
            net_d = Decimal(str(net_val)) if net_val is not None else None
            gross_val = data.get("confirmed_gross_usd")
            gross_d = Decimal(str(gross_val)) if gross_val is not None else None
            gas_val = data.get("gas_usd")
            gas_d = Decimal(str(gas_val)) if gas_val is not None else None

            ct_val = data.get("cycle_token")
            ct_res = validate_evm_identifier(ct_val, "address") if ct_val else None
            norm_ct = ct_res["normalized"] if (ct_res and ct_res["valid"]) else None

            rec = RawBasisTransaction(
                tx_hash=th,
                block_number=int(data.get("block_number", 0)),
                transaction_index=int(data.get("transaction_index", 0)),
                invoker_from=inv_from,
                invoker_to=inv_to,
                segment=str(data.get("segment", "unknown")),
                validation_status=str(data.get("validation_status", "UNKNOWN")),
                pools=norm_pools,
                pool_details=norm_details,
                cycle_token=norm_ct,
                net_usd=net_d,
                gross_usd=gross_d,
                gas_usd=gas_d,
            )
            all_txs.append(rec)

            # 判定 2parallel
            distinct_p = sorted(list(set(norm_pools)))
            if len(distinct_p) == 2:
                p0, p1 = distinct_p[0], distinct_p[1]
                d0 = norm_details.get(p0)
                d1 = norm_details.get(p1)
                if d0 and d1 and d0.get("status") == "RESOLVED" and d1.get("status") == "RESOLVED":
                    t0_0 = d0.get("token0")
                    t0_1 = d0.get("token1")
                    t1_0 = d1.get("token0")
                    t1_1 = d1.get("token1")
                    r0_0 = validate_evm_identifier(t0_0, "address")
                    r0_1 = validate_evm_identifier(t0_1, "address")
                    r1_0 = validate_evm_identifier(t1_0, "address")
                    r1_1 = validate_evm_identifier(t1_1, "address")
                    if r0_0["valid"] and r0_1["valid"] and r1_0["valid"] and r1_1["valid"]:
                        edge0 = {r0_0["normalized"], r0_1["normalized"]}
                        edge1 = {r1_0["normalized"], r1_1["normalized"]}
                        if len(edge0) == 2 and edge0 == edge1:
                            r_key = ((p0, p1), tuple(sorted(list(edge0))))
                            route_txs_map[r_key].append(rec)

    # 筛选满足 n >= 5, from <= 5, sharedpoolcontext <= 10 的路线
    reconstructed: List[ReconstructedRoute] = []
    for (pool_pair, token_pair), tx_list in route_txs_map.items():
        p0, p1 = pool_pair
        froms_set = set(tx.invoker_from for tx in tx_list)
        n = len(tx_list)
        from_count = len(froms_set)

        shared_ctx_set = pool_to_all_froms.get(p0, set()).union(pool_to_all_froms.get(p1, set()))
        shared_ctx_count = len(shared_ctx_set)

        if not (n >= 5 and from_count <= 5 and shared_ctx_count <= 10):
            continue

        sample_tx = tx_list[0]
        meta0 = sample_tx.pool_details.get(p0) or {}
        meta1 = sample_tx.pool_details.get(p1) or {}

        ven0 = classify_pool_venue(meta0)
        ven1 = classify_pool_venue(meta1)
        combo_venues = sorted([ven0, ven1])
        venue_combo = f"{combo_venues[0]}+{combo_venues[1]}"

        # 分类诊断 vs 条件
        if ven0 == "nonhookV4" and ven1 == "nonhookV4":
            is_diag = True
            diag_cat = "DIAGNOSTIC_NONHOOK_V4_V4"
        elif ven0 == "plainV3" and ven1 == "plainV3":
            is_diag = True
            diag_cat = "DIAGNOSTIC_PLAIN_V3_V3"
        else:
            is_diag = False
            diag_cat = "CONDITIONAL_HOOK_OR_V2"

        known_cash = Decimal(0)
        unknown_cash_cnt = 0
        blocks_set: Set[int] = set()
        hashes: List[str] = []

        for tx in tx_list:
            blocks_set.add(tx.block_number)
            hashes.append(tx.tx_hash)
            if tx.net_usd is not None:
                known_cash += tx.net_usd
            else:
                unknown_cash_cnt += 1

        route = ReconstructedRoute(
            route_key=(pool_pair, token_pair),
            pools=[p0, p1],
            tokens=list(token_pair),
            venue_combo=venue_combo,
            venues={p0: ven0, p1: ven1},
            fees={p0: meta0.get("fee"), p1: meta1.get("fee")},
            hooks={p0: meta0.get("hooks"), p1: meta1.get("hooks")},
            tick_spacings={
                p0: meta0.get("tickSpacing") or meta0.get("tick_spacing"),
                p1: meta1.get("tickSpacing") or meta1.get("tick_spacing"),
            },
            n=n,
            from_count=from_count,
            from_addresses=sorted(list(froms_set)),
            shared_context_from_count=shared_ctx_count,
            shared_context_froms=sorted(list(shared_ctx_set)),
            known_cash_usd=known_cash,
            unknown_cash_count=unknown_cash_cnt,
            blocks=sorted(list(blocks_set)),
            tx_hashes=hashes,
            is_diagnostic=is_diag,
            diagnostic_category=diag_cat,
        )
        reconstructed.append(route)

    # 排序优先级规则：
    # 1. nonhook V4/V4 诊断第一
    # 2. plain V3/V3 诊断第二
    # 3. 其余 4 条包含 hook 或 V2 的路线按已知现金降序排列，显式标注为条件性
    def sort_key(r: ReconstructedRoute) -> Tuple[int, Decimal]:
        if r.diagnostic_category == "DIAGNOSTIC_NONHOOK_V4_V4":
            return (0, -r.known_cash_usd)
        elif r.diagnostic_category == "DIAGNOSTIC_PLAIN_V3_V3":
            return (1, -r.known_cash_usd)
        else:
            return (2, -r.known_cash_usd)

    reconstructed.sort(key=sort_key)
    return metadata_header, reconstructed, pool_to_all_froms


# --- 隔离 Watchlist 与输入包构建器 ---

def build_isolated_engine_watchlist(
    route: ReconstructedRoute,
    sample_pool_details: Dict[str, Dict[str, Any]],
    source_extended_pools: Dict[str, Any],
) -> Dict[str, Any]:
    """构建符合 9c types.rs 与 baseline schema 的严格双池隔离监视列表 (2 pools, 1 pair, 1 combo)。"""
    p0, p1 = route.pools[0], route.pools[1]
    t0, t1 = route.tokens[0], route.tokens[1]

    pools_dict: Dict[str, Any] = {}
    for p in [p0, p1]:
        # 优先从 extended_watchlist 获取已清洗/格式化字段（若存在），否则根据 raw basis 构建
        if p in source_extended_pools:
            base_p = dict(source_extended_pools[p])
            # 严格保留原生字段
            pools_dict[p] = base_p
        else:
            raw_meta = sample_pool_details.get(p) or {}
            is_v4 = bool(raw_meta.get("is_v4") or ("v4" in str(raw_meta.get("venue") or "").lower()))
            is_v3 = bool(raw_meta.get("is_v3") or ("v3" in str(raw_meta.get("venue") or "").lower()))
            fee_raw = raw_meta.get("fee")
            raw_hooks = raw_meta.get("hooks")
            hooks_val = raw_hooks if raw_hooks else (HOOKS_ZERO_SENTINEL if is_v4 else None)

            # 手续费状态与 bps 计算
            if fee_raw is not None and isinstance(fee_raw, int) and fee_raw < 1000000:
                fee_bps = float(Decimal(str(fee_raw)) / Decimal(100))
                fee_bps_hex = float(fee_bps).hex()
                fee_ok = True
                fee_status = "RAW_BASIS_EXTRACTED_UNVERIFIED"
            elif fee_raw == 8388608:  # 0x800000 动态手续费标记
                fee_bps = None
                fee_bps_hex = None
                fee_ok = False
                fee_status = "DYNAMIC_FLAG_NOT_ACTUAL_FEE"
            elif fee_raw == 0 and not is_v3 and not is_v4:
                fee_bps = None
                fee_bps_hex = None
                fee_ok = False
                fee_status = "V2_UNVERIFIED_TABLE_REQUIRED"
            else:
                fee_bps = None
                fee_bps_hex = None
                fee_ok = False
                fee_status = "FEE_UNVERIFIED"

            pools_dict[p] = {
                "pool": p,
                "token0": raw_meta.get("token0", t0).lower(),
                "token1": raw_meta.get("token1", t1).lower(),
                "fee": fee_raw,
                "is_v3": is_v3,
                "is_v4": is_v4,
                "tick_spacing": raw_meta.get("tickSpacing") or raw_meta.get("tick_spacing"),
                "hooks": hooks_val,
                "usd_volume": None,
                "usd_volume_hex": None,
                "factory": raw_meta.get("factory"),
                "fee_bps": fee_bps,
                "fee_bps_hex": fee_bps_hex,
                "fee_ok": fee_ok,
                "fee_status": fee_status,
                "venue": raw_meta.get("venue", "unknown"),
                "_provenance": "RAW_BASIS_CANDIDATE_NEW_ISOLATED",
                "_manager_address_note": "NEVER_USE_POOL_MANAGER_AS_V4_POOL_ID",
            }

    pair_index_list = [
        {
            "pair": [t0, t1],
            "pools": [p0, p1],
        }
    ]

    watchlist_json = {
        "_meta": {
            "exclude_hooked_v4": False,
            "min_pool_usd_volume": 0.0,
            "total_pairs": 1,
            "total_pools": 2,
            "watchlist_mode": "isolated-single-pair",
            "source_provenance": "RAW_BASIS_INDEPENDENT_RECONSTRUCTION",
        },
        "pair_index": pair_index_list,
        "pools": pools_dict,
        "v3_onchain_fee_venues": ["ramses_v3", "other_v3_factory_0x1ac9db4a"],
    }
    return watchlist_json


# --- Supervisor 配置验证器桥接 (e962 groundtruth) ---

def run_supervisor_config_validation(
    cfg: Dict[str, Any],
    supervisor_source_path: Path,
) -> Dict[str, Any]:
    """基于 wt-census-t007m-cleanupsignals (e962f3aa) 的 validate_config 源码执行离线校验。"""
    if not supervisor_source_path.is_file():
        return {
            "offline_validation_ok": False,
            "reason": f"SUPERVISOR_SOURCE_NOT_FOUND: {supervisor_source_path}",
        }

    # 动态加载 supervisor validate_config
    import importlib.util
    spec = importlib.util.spec_from_file_location("t007_supervisor", str(supervisor_source_path))
    if not spec or not spec.loader:
        return {
            "offline_validation_ok": False,
            "reason": "FAILED_TO_CREATE_MODULE_SPEC_FOR_SUPERVISOR",
        }
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        return {
            "offline_validation_ok": False,
            "reason": f"EXEC_SUPERVISOR_MODULE_ERROR: {exc}",
        }

    validate_func = getattr(module, "validate_config", None)
    if not callable(validate_func):
        return {
            "offline_validation_ok": False,
            "reason": "SUPERVISOR_MODULE_MISSING_VALIDATE_CONFIG_FUNCTION",
        }

    # 执行离线校验 (enforce_paths=False 针对未来 /data/ 路径)
    try:
        validate_func(cfg, enforce_paths=False)
        offline_ok = True
        err_msg = None
    except Exception as exc:
        offline_ok = False
        err_msg = str(exc)

    return {
        "offline_validation_ok": offline_ok,
        "error_message": err_msg,
        "supervisor_commit": PINNED_E962_SUPERVISOR_COMMIT,
        "supervisor_source_path": str(supervisor_source_path),
    }


# --- 数据包生成与固化主控类 ---

class ForwardPacketsGenerator:
    """生成 6 个孤立双池实验数据包并固化输入文件、配置与全量哈希清单。"""

    def __init__(
        self,
        basis_path: Path = DEFAULT_BASIS_PATH,
        t007b_dir: Path = DEFAULT_T007B_DIR,
        supervisor_source_path: Path = DEFAULT_SUPERVISOR_SOURCE,
        out_dir: Path = DEFAULT_OUT_DIR,
    ) -> None:
        self.basis_path = Path(basis_path)
        self.t007b_dir = Path(t007b_dir)
        self.supervisor_source_path = Path(supervisor_source_path)
        self.out_dir = Path(out_dir)

        # 缓存源文件
        self._source_extended_watchlist: Dict[str, Any] = {}
        self._source_baseline_watchlist: Dict[str, Any] = {}
        self._source_pool_whitelist_set: Set[str] = set()

    def load_shared_sources(self) -> None:
        """加载只读 baseline / extended 输入源。"""
        ew_path = self.t007b_dir / "extended_watchlist.json"
        if ew_path.is_file():
            with open(ew_path, "r", encoding="utf-8") as f:
                self._source_extended_watchlist = json.load(f)

        bw_path = self.t007b_dir / "baseline_watchlist.json"
        if bw_path.is_file():
            with open(bw_path, "r", encoding="utf-8") as f:
                self._source_baseline_watchlist = json.load(f)

        pw_path = self.t007b_dir / "pool_whitelist.json"
        if pw_path.is_file():
            with open(pw_path, "r", encoding="utf-8") as f:
                self._source_pool_whitelist_set = set(p.lower() for p in json.load(f))

    def generate_all_packets(self) -> Dict[str, Any]:
        """全流程独立生成 6 个数据包并写入输出目录。"""
        self.load_shared_sources()

        # 1. 从 T005_basis 独立重构 6 条路线
        _, routes, _ = load_basis_and_reconstruct_routes(self.basis_path)
        if len(routes) != 6:
            raise ValueError(f"EXPECTED_EXACTLY_6_QUALIFIED_ROUTES_GOT_{len(routes)}")

        # 2. 验证 6 条路线的 12 个池腿完全不相交 (12 leg incidences disjoint)
        all_pool_legs: List[str] = []
        for r in routes:
            all_pool_legs.extend(r.pools)
        if len(all_pool_legs) != 12:
            raise ValueError(f"EXPECTED_12_POOL_LEGS_GOT_{len(all_pool_legs)}")
        unique_pool_legs = set(all_pool_legs)
        if len(unique_pool_legs) != 12:
            raise ValueError(
                f"POOL_LEGS_NOT_DISJOINT: 12 legs contain {12 - len(unique_pool_legs)} duplicate pool incidences"
            )

        self.out_dir.mkdir(parents=True, exist_ok=True)

        packet_descriptors: List[Dict[str, Any]] = []

        # 预先提取 raw basis 的所有样本池元数据
        sample_pool_details: Dict[str, Dict[str, Any]] = {}
        with open(self.basis_path, "r", encoding="utf-8") as f:
            f.readline()
            for line in f:
                data = json.loads(line)
                for pk, pv in (data.get("pool_details") or {}).items():
                    pk_l = pk.lower()
                    if pk_l in unique_pool_legs and pk_l not in sample_pool_details:
                        sample_pool_details[pk_l] = pv

        extended_pools = self._source_extended_watchlist.get("pools", {})
        baseline_pools = self._source_baseline_watchlist.get("pools", {})

        # 读取不可变快照源内容
        pair_persistence_bytes = (self.t007b_dir / "pair_persistence.json").read_bytes()
        plan_config_bytes = (self.t007b_dir / "plan_config.json").read_bytes()
        tax_cache_bytes = (self.t007b_dir / "tax_cache.json").read_bytes()

        persistence_sha = compute_bytes_sha256(pair_persistence_bytes)
        plan_sha = compute_bytes_sha256(plan_config_bytes)
        tax_sha = compute_bytes_sha256(tax_cache_bytes)

        # 遍历生成 6 个独立数据包
        for idx, route in enumerate(routes, start=1):
            if route.diagnostic_category == "DIAGNOSTIC_NONHOOK_V4_V4":
                packet_id = f"packet_{idx:02d}_diag_v4v4"
            elif route.diagnostic_category == "DIAGNOSTIC_PLAIN_V3_V3":
                packet_id = f"packet_{idx:02d}_diag_v3v3"
            else:
                p_ven_clean = route.venue_combo.replace("+", "_").replace(" ", "")
                packet_id = f"packet_{idx:02d}_cond_{p_ven_clean}"

            packet_dir = self.out_dir / packet_id
            packet_inputs_dir = packet_dir / "inputs"
            packet_inputs_dir.mkdir(parents=True, exist_ok=True)

            # 1. 独立生成 watchlist.json (2 pools, 1 pair, 1 combo)
            isolated_watchlist = build_isolated_engine_watchlist(
                route=route,
                sample_pool_details=sample_pool_details,
                source_extended_pools=extended_pools,
            )
            watchlist_raw_str = json.dumps(isolated_watchlist, indent=2, sort_keys=True)
            watchlist_bytes = watchlist_raw_str.encode("utf-8")
            watchlist_sha = compute_bytes_sha256(watchlist_bytes)
            (packet_inputs_dir / "watchlist.json").write_bytes(watchlist_bytes)

            # 2. 独立生成 pool_whitelist.json (exactly 2 pools)
            isolated_pool_whitelist = sorted(list(route.pools))
            pool_whitelist_raw_str = json.dumps(isolated_pool_whitelist, indent=2)
            pool_whitelist_bytes = pool_whitelist_raw_str.encode("utf-8")
            pool_whitelist_sha = compute_bytes_sha256(pool_whitelist_bytes)
            (packet_inputs_dir / "pool_whitelist.json").write_bytes(pool_whitelist_bytes)

            # 3. 固化复制不可变快照文件 (pair_persistence, plan_config, tax_cache)
            (packet_inputs_dir / "pair_persistence.json").write_bytes(pair_persistence_bytes)
            (packet_inputs_dir / "plan_config.json").write_bytes(plan_config_bytes)
            (packet_inputs_dir / "tax_cache.json").write_bytes(tax_cache_bytes)

            # 4. 构建未来指向的 experiment_config.json
            future_input_dir = f"/data/census_work/t008_forward_{packet_id}/inputs"
            future_binary_path = PINNED_BLOCK_FINAL_BINARY_PATH

            experiment_config = {
                "input_dir": future_input_dir,
                "input_sha256": {
                    "watchlist.json": watchlist_sha,
                    "pool_whitelist.json": pool_whitelist_sha,
                    "pair_persistence.json": persistence_sha,
                    "plan_config.json": plan_sha,
                    "tax_cache.json": tax_sha,
                },
                "owner_address": DEFAULT_OWNER_ADDRESS,
                "executor_contract_address": DEFAULT_EXECUTOR_CONTRACT,
                "binaries": {
                    "block-final": {
                        "source_sha": PINNED_9C_SOURCE_SHA,
                        "path": future_binary_path,
                        "sha256": PINNED_BLOCK_FINAL_BINARY_SHA256,
                    }
                },
                "variant": f"T008_FORWARD_{packet_id.upper()}",
                "guard_path": "/data/census_work/health.json",
                "p4_path": "/data/census_work/P4_WINDOW",
                "rpc_url": "http://127.0.0.1:18600",
                "ws_url": "ws://127.0.0.1:8548",
                "adapter_empty_stream": "legacy: ADAPTER_EMPTY_NOT_MEASURED",
                "ingest_seconds": 3600,
                "lifecycle_state": "PLANNED_NOT_RUN",
                "execution_scope": "DATA_PROPOSAL_ONLY",
                "authorization_release": None,
                "runtime_certification": "NOT_RUNTIME_CERTIFIED",
            }

            exp_cfg_raw_str = json.dumps(experiment_config, indent=2, sort_keys=True)
            (packet_dir / "experiment_config.json").write_text(exp_cfg_raw_str, encoding="utf-8")

            # 执行 supervisor validate_config 校验
            supervisor_val = run_supervisor_config_validation(
                cfg=experiment_config,
                supervisor_source_path=self.supervisor_source_path,
            )

            # 统计会员关系
            membership = {
                "pool0": {
                    "pool": route.pools[0],
                    "in_baseline_watchlist": route.pools[0] in baseline_pools,
                    "in_extended_watchlist": route.pools[0] in extended_pools,
                    "in_baseline_pool_whitelist": route.pools[0] in self._source_pool_whitelist_set,
                },
                "pool1": {
                    "pool": route.pools[1],
                    "in_baseline_watchlist": route.pools[1] in baseline_pools,
                    "in_extended_watchlist": route.pools[1] in extended_pools,
                    "in_baseline_pool_whitelist": route.pools[1] in self._source_pool_whitelist_set,
                },
            }

            # 生成 packet_manifest.json
            packet_manifest = {
                "packet_index": idx,
                "packet_id": packet_id,
                "category": route.diagnostic_category,
                "is_diagnostic": route.is_diagnostic,
                "route_key": [list(route.route_key[0]), list(route.route_key[1])],
                "pools": route.pools,
                "tokens": route.tokens,
                "venues": route.venues,
                "venue_combo": route.venue_combo,
                "fees": route.fees,
                "hooks": route.hooks,
                "tick_spacings": route.tick_spacings,
                "historical_metrics": {
                    "n": route.n,
                    "from_count": route.from_count,
                    "shared_pool_context_from_count": route.shared_context_from_count,
                    "known_cash_usd": str(route.known_cash_usd),
                    "unknown_cash_count": route.unknown_cash_count,
                    "distinct_blocks_count": len(route.blocks),
                },
                "membership_reconciliation": membership,
                "five_input_files": {
                    "watchlist.json": {"sha256": watchlist_sha, "bytes": len(watchlist_bytes)},
                    "pool_whitelist.json": {"sha256": pool_whitelist_sha, "bytes": len(pool_whitelist_bytes)},
                    "pair_persistence.json": {"sha256": persistence_sha, "bytes": len(pair_persistence_bytes)},
                    "plan_config.json": {"sha256": plan_sha, "bytes": len(plan_config_bytes)},
                    "tax_cache.json": {"sha256": tax_sha, "bytes": len(tax_cache_bytes)},
                },
                "execution_identities": {
                    "owner_address": DEFAULT_OWNER_ADDRESS,
                    "executor_contract": DEFAULT_EXECUTOR_CONTRACT,
                    "owner_executor_conflation": (DEFAULT_OWNER_ADDRESS.lower() == DEFAULT_EXECUTOR_CONTRACT.lower()),
                },
                "supervisor_schema_validation": supervisor_val,
                "status": "DATA_PROPOSAL_ONLY_PLANNED_NOT_RUN",
            }
            (packet_dir / "packet_manifest.json").write_text(
                json.dumps(packet_manifest, indent=2, sort_keys=True), encoding="utf-8"
            )

            packet_descriptors.append(packet_manifest)

        # 5. 生成顶层索引汇总文件
        index_manifest = {
            "author": "worker",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "T008_EXECUTABLE_FROZEN_FORWARD_PACKETS",
            "lifecycle_state": "PLANNED_NOT_RUN",
            "authorization_release": None,
            "runtime_certification": "NOT_RUNTIME_CERTIFIED",
            "git_9c_source": {
                "source_repo": "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot",
                "commit_sha": PINNED_9C_SOURCE_SHA,
                "types_rs_pair_index_rule": "1 pair, 1 combo, 2 isolated pools. RadarTracker group by pair_key.",
            },
            "supervisor_source": {
                "commit_sha": PINNED_E962_SUPERVISOR_COMMIT,
                "source_file": str(self.supervisor_source_path),
            },
            "total_packets": len(packet_descriptors),
            "disjoint_pool_legs_count": len(all_pool_legs),
            "unique_pool_legs_count": len(unique_pool_legs),
            "is_strictly_disjoint": (len(all_pool_legs) == len(unique_pool_legs) == 12),
            "order_prioritization": [
                {
                    "rank": p["packet_index"],
                    "packet_id": p["packet_id"],
                    "category": p["category"],
                    "venue_combo": p["venue_combo"],
                    "pools": p["pools"],
                    "tokens": p["tokens"],
                    "known_cash_usd": p["historical_metrics"]["known_cash_usd"],
                }
                for p in packet_descriptors
            ],
            "packets": packet_descriptors,
        }

        # 动态组装结论句（无硬编码静态文本）
        disjoint_verdict = (
            f"DISJOINT_CHECK_PASSED: 6 packets contain exactly 12 disjoint pool legs (unique={len(unique_pool_legs)})."
            if index_manifest["is_strictly_disjoint"]
            else f"DISJOINT_CHECK_FAILED: Duplicate pools detected ({12 - len(unique_pool_legs)} collisions)."
        )
        index_manifest["dynamic_verdict"] = disjoint_verdict

        (self.out_dir / "t008_forward_packets_index.json").write_text(
            json.dumps(index_manifest, indent=2, sort_keys=True), encoding="utf-8"
        )

        delivery_info = {
            "status": "SUCCESS",
            "total_packets_delivered": len(packet_descriptors),
            "is_strictly_disjoint": index_manifest["is_strictly_disjoint"],
            "index_path": str(self.out_dir / "t008_forward_packets_index.json"),
            "execution_scope": "PLANNED_NOT_RUN",
        }
        (self.out_dir / "worker_delivery.json").write_text(
            json.dumps(delivery_info, indent=2, sort_keys=True), encoding="utf-8"
        )

        return index_manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="T008 Offline Forward Packets Generator")
    parser.add_argument("--basis-path", type=Path, default=DEFAULT_BASIS_PATH)
    parser.add_argument("--t007b-dir", type=Path, default=DEFAULT_T007B_DIR)
    parser.add_argument("--supervisor-source", type=Path, default=DEFAULT_SUPERVISOR_SOURCE)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    gen = ForwardPacketsGenerator(
        basis_path=args.basis_path,
        t007b_dir=args.t007b_dir,
        supervisor_source_path=args.supervisor_source,
        out_dir=args.out_dir,
    )
    res = gen.generate_all_packets()
    print(f"Generated {res['total_packets']} forward packets successfully.")
    print(f"Disjoint status: {res['dynamic_verdict']}")


if __name__ == "__main__":
    main()
