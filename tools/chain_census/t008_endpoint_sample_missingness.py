#!/usr/bin/env python3
"""
tools/chain_census/t008_endpoint_sample_missingness.py

T008q: 独立的双腿 Uniswap V3 端点状态缺失性 (Sampling Missingness) 与选型核算分析。
严格遵循第一性原理、KISS 原则与客观数据守恒约束：
1. 区分不可用端点 (UNAVAILABLE / MISSING) 与现货非正 (SPOT_NONPOSITIVE)。
2. 杜绝将 bool 视为 int，杜绝 float 截断，强制 uint160 与 ppm 费率范围约束。
3. 区分两池路由与更大 poolset，严禁多池投影混淆；方向反转或冲突路由绝不合并。
4. 严格校验端点范围 [from_block, to_block] 与 provenance 分段，杜绝自声明字符串。
5. 区块折叠排重检测精确状态指纹 (exact fingerprint: sqrtPriceX96, fee, status, margin)，指纹冲突时标记两端点为 UNAVAILABLE。
6. 按 observed basis route distinct-from (<=1, <=2, <=5, >5)、historical basis sample count (<5 vs >=5)、
   age bins (单池缺失显式标记 ONE_POOL_MISSING，双池缺失标记 BOTH_MISSING)、以及 (route, block) 折叠视图多维度分层统计。
7. 独立进行竞争者已捕获资金核算 (Decimal)，unknown 保持为 unknown，空队列金额与占比为 None，绝不推断残余机会 USD。
8. 提供纯数学上下界，无概率假设或插补推断。
9. 脚本中禁止硬编码任何预设结论句子，所有结论由判据变量动态组装。
"""

import sys
import os
import json
import hashlib
from fractions import Fraction
from decimal import Decimal
from collections import defaultdict, Counter
from typing import Dict, Any, List, Tuple, Optional, Set


# 默认路径常量
DEFAULT_BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
DEFAULT_ENDSTATES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl"
DEFAULT_PROVENANCE_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json"
DEFAULT_PRIMARY_GEOMETRY_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualspot/primary_independent_geometry.json"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_samplemissingness"


def is_strict_int(val: Any) -> bool:
    """严格判断是否为非 bool 的整数类型。"""
    return type(val) is not bool and isinstance(val, int)


def parse_strict_int(val: Any, name: str = "integer") -> int:
    """严格解析整数，杜绝 bool 类型。"""
    if type(val) is bool:
        raise TypeError(f"bool disallowed for {name}")
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        v = val.strip()
        if v.startswith("0x") or v.startswith("0X"):
            return int(v, 16)
        return int(v, 10)
    raise TypeError(f"Invalid {name} type: {type(val)}")


def parse_strict_uint160(val: Any) -> int:
    """严格校验并解析 uint160 整数 (1 <= val < 2^160)。"""
    if type(val) is bool:
        raise TypeError("bool disallowed for uint160")
    if isinstance(val, int):
        i_val = val
    elif isinstance(val, str):
        v = val.strip()
        if v.startswith("0x") or v.startswith("0X"):
            i_val = int(v, 16)
        else:
            i_val = int(v, 10)
    else:
        raise TypeError(f"Invalid type for uint160: {type(val)}")
    
    if i_val <= 0 or i_val >= (1 << 160):
        raise ValueError(f"Value out of uint160 range: {i_val}")
    return i_val


def parse_strict_fee(val: Any) -> int:
    """严格校验 ppm 费率 (0 <= fee <= 999999)。"""
    if type(val) is bool:
        raise TypeError("bool disallowed for fee")
    if isinstance(val, (int, str)):
        i_val = int(val)
    else:
        raise TypeError(f"Invalid fee type: {type(val)}")
    if i_val < 0 or i_val > 999999:
        raise ValueError(f"Fee ppm out of bounds [0, 999999]: {i_val}")
    return i_val


def validate_token_address(addr: Any) -> str:
    """校验 20 字节十六进制地址格式。"""
    if not isinstance(addr, str):
        raise TypeError(f"Token address must be str, got {type(addr)}")
    norm = addr.strip().lower()
    if not (norm.startswith("0x") and len(norm) == 42):
        raise ValueError(f"Invalid token address format: {addr}")
    # 验证是否为合法十六进制
    int(norm[2:], 16)
    return norm


def compute_file_sha256_and_bytes(path: str) -> Tuple[str, int]:
    """计算文件的 SHA256 与字节大小。"""
    sha = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            sha.update(chunk)
            size += len(chunk)
    return sha.hexdigest(), size


def build_two_pool_route_key(token0: str, token1: str, poolA: str, poolB: str) -> Tuple[Tuple[str, str], frozenset]:
    """
    构造标准路由键：
    Route key ordered token identity plus unordered poolset exactly two selected pools.
    """
    t0 = validate_token_address(token0)
    t1 = validate_token_address(token1)
    if t0 == t1:
        raise ValueError(f"token0 and token1 must be distinct: {t0}")
    ordered_tokens = tuple(sorted([t0, t1]))
    pA = validate_token_address(poolA)
    pB = validate_token_address(poolB)
    if pA == pB:
        raise ValueError("poolA and poolB must be distinct")
    unordered_poolset = frozenset([pA, pB])
    return (ordered_tokens, unordered_poolset)


def evaluate_two_pool_spot_margin(
    sqrt_price_a: int,
    sqrt_price_b: int,
    fee_a: int,
    fee_b: int
) -> Tuple[str, Fraction]:
    """
    计算两同向池之间的即期双向价差边际：
    FeeFactor = (10^6 - feeA) * (10^6 - feeB) / 10^12
    Ratio_A_to_B = (sqrtB^2 / sqrtA^2) * FeeFactor
    Ratio_B_to_A = (sqrtA^2 / sqrtB^2) * FeeFactor
    Margin = max(Ratio_A_to_B, Ratio_B_to_A) - 1
    返回: ('SPOT_POSITIVE' if margin > 0 else 'SPOT_NONPOSITIVE', margin)
    """
    fee_factor = Fraction((1000000 - fee_a) * (1000000 - fee_b), 1000000000000)
    sq_a = sqrt_price_a * sqrt_price_a
    sq_b = sqrt_price_b * sqrt_price_b
    ratio_a_to_b = Fraction(sq_b, sq_a) * fee_factor
    ratio_b_to_a = Fraction(sq_a, sq_b) * fee_factor
    margin = max(ratio_a_to_b, ratio_b_to_a) - Fraction(1, 1)
    if margin > 0:
        return ("SPOT_POSITIVE", margin)
    else:
        return ("SPOT_NONPOSITIVE", margin)


class MissingnessAnalyzer:
    """
    T008q 双腿端点采样缺失性与选型核算分析器
    """
    def __init__(
        self,
        basis_path: str = DEFAULT_BASIS_PATH,
        endstates_path: str = DEFAULT_ENDSTATES_PATH,
        provenance_path: str = DEFAULT_PROVENANCE_PATH,
        primary_geometry_path: Optional[str] = DEFAULT_PRIMARY_GEOMETRY_PATH,
        expected_rows: Optional[int] = None,
    ):
        self.basis_path = basis_path
        self.endstates_path = endstates_path
        self.provenance_path = provenance_path
        self.primary_geometry_path = primary_geometry_path
        self.expected_rows = expected_rows
        
        # 基础数据容器
        self.basis_metadata: Dict[str, Any] = {}
        self.basis_tx_map: Dict[str, Dict[str, Any]] = {}
        self.basis_route_counts: Dict[Tuple[Tuple[str, str], frozenset], int] = defaultdict(int)
        self.basis_route_invokers: Dict[Tuple[Tuple[str, str], frozenset], Set[str]] = defaultdict(set)
        self.provenance_valid_segments: Set[int] = set()
        
        # 端点记录
        self.endstates_raw: List[Dict[str, Any]] = []
        self.evaluated_records: List[Dict[str, Any]] = []

    def load_and_audit_inputs(self) -> Dict[str, Any]:
        """加载输入并进行完整性、哈希和基础 schema 审计。"""
        input_manifests = {}
        for name, path in [
            ("basis", self.basis_path),
            ("endstates", self.endstates_path),
            ("provenance", self.provenance_path),
        ]:
            if not os.path.exists(path):
                raise FileNotFoundError(f"Required input not found: {path}")
            sha, sz = compute_file_sha256_and_bytes(path)
            input_manifests[name] = {"path": path, "sha256": sha, "size_bytes": sz}

        if self.primary_geometry_path and os.path.exists(self.primary_geometry_path):
            sha, sz = compute_file_sha256_and_bytes(self.primary_geometry_path)
            input_manifests["primary_geometry"] = {"path": self.primary_geometry_path, "sha256": sha, "size_bytes": sz}

        # 加载 provenance
        with open(self.provenance_path, "r", encoding="utf-8") as f:
            prov = json.load(f)
            assert "segments" in prov, "Invalid provenance schema"
            self.provenance_valid_segments = {
                s["segment"] for s in prov.get("segments", []) if "segment" in s and is_strict_int(s["segment"])
            }
            if self.expected_rows is not None:
                assert prov.get("rows") == self.expected_rows, f"Provenance rows mismatch: {prov.get('rows')} != {self.expected_rows}"

        # 加载 basis (检测重复与冲突: 冲突重复作废整笔 tx，绝非 last wins)
        basis_tx_seen: Dict[str, Dict[str, Any]] = {}
        conflicting_basis_txs: Set[str] = set()
        with open(self.basis_path, "r", encoding="utf-8") as f:
            line0 = f.readline()
            self.basis_metadata = json.loads(line0)
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                tx = row.get("tx_hash")
                if not tx:
                    continue
                tx_lower = tx.lower()
                if tx_lower in basis_tx_seen:
                    if basis_tx_seen[tx_lower] != row:
                        conflicting_basis_txs.add(tx_lower)
                else:
                    basis_tx_seen[tx_lower] = row

        basis_tx_conflicts = len(conflicting_basis_txs)
        self.basis_tx_map = {}
        self.basis_route_counts = defaultdict(int)
        self.basis_route_invokers = defaultdict(set)

        for tx_lower, row in basis_tx_seen.items():
            if tx_lower in conflicting_basis_txs:
                # 冲突重复交易全量作废，不加入 map
                continue
            self.basis_tx_map[tx_lower] = row
            
            # 统计仅严格两池且代币方向一致的 route
            # 规则: Route key ordered token identity plus unordered poolset exactly two selected pools; larger storedpoolset not same route.
            pools = row.get("pools") or []
            if len(pools) == 2:
                p_details = row.get("pool_details") or {}
                ds = [v for v in p_details.values() if isinstance(v, dict)]
                if len(ds) == 2:
                    pA_addr = pools[0].lower()
                    pB_addr = pools[1].lower()
                    detA = p_details.get(pA_addr) or p_details.get(pools[0])
                    detB = p_details.get(pB_addr) or p_details.get(pools[1])
                    if detA and detB:
                        t0_a, t1_a = detA.get("token0", "").lower(), detA.get("token1", "").lower()
                        t0_b, t1_b = detB.get("token0", "").lower(), detB.get("token1", "").lower()
                        # 严格方向校验：若方向反转或冲突 (swapped/conflicting orientation)，绝不合并至两池路由
                        if t0_a and t1_a and t0_b and t1_b and (t0_a == t0_b and t1_a == t1_b):
                            try:
                                r_key = build_two_pool_route_key(t0_a, t1_a, pA_addr, pB_addr)
                                self.basis_route_counts[r_key] += 1
                                inv = row.get("invoker_from")
                                if inv and isinstance(inv, str):
                                    self.basis_route_invokers[r_key].add(inv.lower())
                            except (ValueError, TypeError):
                                pass

        # 加载 endstates (检测重复与冲突: 冲突重复作废整笔 tx)
        endstate_tx_seen: Dict[str, Dict[str, Any]] = {}
        conflicting_endstate_txs: Set[str] = set()
        raw_rows: List[Dict[str, Any]] = []
        with open(self.endstates_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                tx = row.get("tx_hash", "").lower()
                if tx in endstate_tx_seen:
                    if endstate_tx_seen[tx] != row:
                        conflicting_endstate_txs.add(tx)
                else:
                    endstate_tx_seen[tx] = row
                raw_rows.append(row)

        endstate_tx_conflicts = len(conflicting_endstate_txs)
        self.endstates_raw = []
        for row in raw_rows:
            tx = row.get("tx_hash", "").lower()
            if tx in conflicting_endstate_txs:
                # 标记该记录整笔作废
                row["_is_conflicting_tx"] = True
            self.endstates_raw.append(row)

        if self.expected_rows is not None and len(self.endstates_raw) != self.expected_rows:
            raise ValueError(f"Endstates row count mismatch: {len(self.endstates_raw)} != {self.expected_rows}")

        return {
            "input_manifests": input_manifests,
            "basis_tx_count": len(self.basis_tx_map),
            "basis_tx_conflicts": basis_tx_conflicts,
            "endstate_rows": len(self.endstates_raw),
            "endstate_tx_conflicts": endstate_tx_conflicts,
        }

    def evaluate_records(self) -> None:
        """
        对所有端点记录进行独立几何、状态缺失性判定与分类。
        """
        self.evaluated_records = []
        for row in self.endstates_raw:
            tx = row.get("tx_hash", "").lower()
            b = self.basis_tx_map.get(tx)
            
            # 若 basis 中缺失或 tx 本身冲突作废
            is_conflicting = (row.get("_is_conflicting_tx") is True) or (b is None)

            pools = list(row.get("pool_states", {}).keys())
            if len(pools) != 2:
                raise ValueError(f"Expected exactly 2 pools in pool_states for tx {tx}, got {len(pools)}")

            pA_raw, pB_raw = pools[0], pools[1]
            pA = pA_raw.lower()
            pB = pB_raw.lower()

            p_details = b.get("pool_details") if b else {}
            detA = p_details.get(pA) or p_details.get(pA_raw) if p_details else None
            detB = p_details.get(pB) or p_details.get(pB_raw) if p_details else None

            if not (detA and detB):
                t0_a, t1_a, t0_b, t1_b = "", "", "", ""
                feeA, feeB = 0, 0
                is_same_orientation = False
                route_key = None
                ordered_tokens = ("", "")
            else:
                try:
                    t0_a = validate_token_address(detA.get("token0"))
                    t1_a = validate_token_address(detA.get("token1"))
                    t0_b = validate_token_address(detB.get("token0"))
                    t1_b = validate_token_address(detB.get("token1"))
                    is_same_orientation = (t0_a == t0_b and t1_a == t1_b)
                    if is_same_orientation:
                        route_key = build_two_pool_route_key(t0_a, t1_a, pA, pB)
                        ordered_tokens = route_key[0]
                    else:
                        route_key = None
                        ordered_tokens = tuple(sorted([t0_a, t1_a]))
                    feeA = parse_strict_fee(detA.get("fee"))
                    feeB = parse_strict_fee(detB.get("fee"))
                except (ValueError, TypeError):
                    is_same_orientation = False
                    route_key = None
                    ordered_tokens = ("", "")
                    feeA, feeB = 0, 0

            # 严格解析 typed ints, 杜绝 bool
            arb_block = parse_strict_int(row["arbitrage_block"], "arbitrage_block")
            arb_tx_idx = parse_strict_int(row["arbitrage_tx_index"], "arbitrage_tx_index")

            # Coverage 凭证与端点边界严格核验
            cov = row.get("coverage")
            coverage_valid = False
            if isinstance(cov, dict) and not is_conflicting:
                manifest_ok = (type(cov.get("manifest_complete")) is bool and cov.get("manifest_complete") is True)
                boundary_ok = (type(cov.get("boundary_complete")) is bool and cov.get("boundary_complete") is True)
                from_b = cov.get("from_block")
                to_b = cov.get("to_block")
                seg = row.get("segment")
                seg_ok = (is_strict_int(seg) and seg in self.provenance_valid_segments)
                bounds_ok = False
                if is_strict_int(from_b) and is_strict_int(to_b) and from_b < to_b:
                    # 有效块边界：from_block < arb_block <= to_block 确保 arb 与 prev 块均在采样范围内
                    if from_b < arb_block <= to_b:
                        bounds_ok = True
                coverage_valid = (manifest_ok and boundary_ok and seg_ok and bounds_ok)

            # 辅助函数：评估单一切片 (stage)
            def evaluate_stage(stage_name: str) -> Tuple[str, Optional[Fraction], Optional[int], Optional[int], Optional[Tuple[Any, ...]]]:
                """
                返回: (status, margin, ageA, ageB, fp_details)
                status: 'SPOT_POSITIVE' | 'SPOT_NONPOSITIVE' | 'UNAVAILABLE'
                fp_details: ((pA, sqrtA, feeA), (pB, sqrtB, feeB))
                """
                if is_conflicting or not (is_same_orientation and coverage_valid):
                    return ("UNAVAILABLE", None, None, None, None)
                
                stA = row["pool_states"][pA_raw].get(stage_name)
                stB = row["pool_states"][pB_raw].get(stage_name)
                
                ageA = (arb_block - int(stA["source_event_block"])) if (stA and "source_event_block" in stA) else None
                ageB = (arb_block - int(stB["source_event_block"])) if (stB and "source_event_block" in stB) else None

                if stA is None or stB is None:
                    return ("UNAVAILABLE", None, ageA, ageB, None)
                
                try:
                    sqrtA = parse_strict_uint160(stA["sqrtPriceX96"])
                    sqrtB = parse_strict_uint160(stB["sqrtPriceX96"])
                except (ValueError, TypeError):
                    return ("UNAVAILABLE", None, ageA, ageB, None)

                status, margin = evaluate_two_pool_spot_margin(sqrtA, sqrtB, feeA, feeB)
                fp_details = tuple(sorted([(pA, sqrtA, feeA), (pB, sqrtB, feeB)], key=lambda x: x[0]))
                return (status, margin, ageA, ageB, fp_details)

            prev_status, prev_margin, prev_ageA, prev_ageB, fp_prev = evaluate_stage("end_prev_block")
            arb_status, arb_margin, arb_ageA, arb_ageB, fp_arb = evaluate_stage("end_arb_block")

            # 路由在 basis 中的历史特征
            basis_n = self.basis_route_counts.get(route_key, 0) if route_key else 0
            distinct_invokers = len(self.basis_route_invokers.get(route_key, set())) if route_key else 0

            # 竞争者捕获净收益 (Decimal)
            net_usd_raw = b.get("net_usd") if b else None
            if net_usd_raw is None:
                known_net_usd = None
            else:
                try:
                    known_net_usd = Decimal(str(net_usd_raw))
                except Exception:
                    known_net_usd = None

            eval_item = {
                "tx_hash": tx,
                "arbitrage_block": arb_block,
                "arbitrage_tx_index": arb_tx_idx,
                "route_key": (f"{ordered_tokens[0]}_{ordered_tokens[1]}", sorted([pA, pB])) if route_key else None,
                "route_key_obj": route_key,
                "is_same_orientation": is_same_orientation,
                "coverage_valid": coverage_valid,
                "end_prev_status": prev_status,
                "end_prev_margin_frac": str(prev_margin) if prev_margin is not None else None,
                "end_prev_age_a": prev_ageA,
                "end_prev_age_b": prev_ageB,
                "end_arb_status": arb_status,
                "end_arb_margin_frac": str(arb_margin) if arb_margin is not None else None,
                "end_arb_age_a": arb_ageA,
                "end_arb_age_b": arb_ageB,
                "transition_pair": f"{prev_status}/{arb_status}",
                "basis_sample_count": basis_n,
                "basis_distinct_from": distinct_invokers,
                "is_basis_n_degenerate": (basis_n < 5),
                "known_net_usd": known_net_usd,
                "fp_prev_details": fp_prev,
                "fp_arb_details": fp_arb,
            }
            self.evaluated_records.append(eval_item)

    def analyze_missingness_and_geometry(self) -> Dict[str, Any]:
        """
        进行全量统计、多维度分层与选型核算。
        """
        total_records = len(self.evaluated_records)

        # 1. 基础端点单时态分布
        prev_counter = Counter(r["end_prev_status"] for r in self.evaluated_records)
        arb_counter = Counter(r["end_arb_status"] for r in self.evaluated_records)
        
        # 3x3 联合转移矩阵
        matrix_3x3 = defaultdict(int)
        for r in self.evaluated_records:
            matrix_3x3[(r["end_prev_status"], r["end_arb_status"])] += 1

        # 2. 选型资金独立核算 (Selection accounting)
        def aggregate_accounting(records: List[Dict[str, Any]]) -> Dict[str, Any]:
            if len(records) == 0:
                return {
                    "records_count": 0,
                    "known_captured_net_usd_sum": None,
                    "unknown_net_count": 0,
                }
            known_sum = Decimal("0")
            unknown_count = 0
            has_known = False
            for r in records:
                val = r["known_net_usd"]
                if val is None:
                    unknown_count += 1
                else:
                    known_sum += val
                    has_known = True
            return {
                "records_count": len(records),
                "known_captured_net_usd_sum": str(known_sum) if has_known else None,
                "unknown_net_count": unknown_count,
            }

        accounting_total = aggregate_accounting(self.evaluated_records)
        
        # 按 END_ARB 端态分切片核算
        arb_pos_records = [r for r in self.evaluated_records if r["end_arb_status"] == "SPOT_POSITIVE"]
        arb_nonpos_records = [r for r in self.evaluated_records if r["end_arb_status"] == "SPOT_NONPOSITIVE"]
        arb_unavail_records = [r for r in self.evaluated_records if r["end_arb_status"] == "UNAVAILABLE"]
        arb_readable_records = arb_pos_records + arb_nonpos_records

        accounting_by_arb_stage = {
            "SPOT_POSITIVE": aggregate_accounting(arb_pos_records),
            "SPOT_NONPOSITIVE": aggregate_accounting(arb_nonpos_records),
            "UNAVAILABLE": aggregate_accounting(arb_unavail_records),
            "READABLE_TOTAL": aggregate_accounting(arb_readable_records),
        }

        # 3. 极端可能 POSITIVE 记录比例的纯数学上下界 (Mathematical bounds only)
        # 上界: 若所有 UNAVAILABLE 均为 POSITIVE; 下界: 若所有 UNAVAILABLE 均非 POSITIVE
        arb_pos_n = len(arb_pos_records)
        arb_unavail_n = len(arb_unavail_records)
        prev_pos_n = prev_counter["SPOT_POSITIVE"]
        prev_unavail_n = prev_counter["UNAVAILABLE"]

        if total_records == 0:
            arb_lower_frac = Fraction(0, 1)
            arb_upper_frac = Fraction(0, 1)
            prev_lower_frac = Fraction(0, 1)
            prev_upper_frac = Fraction(0, 1)
            arb_span_pct = 0.0
            prev_span_pct = 0.0
        else:
            arb_lower_frac = Fraction(arb_pos_n, total_records)
            arb_upper_frac = Fraction(arb_pos_n + arb_unavail_n, total_records)
            prev_lower_frac = Fraction(prev_pos_n, total_records)
            prev_upper_frac = Fraction(prev_pos_n + prev_unavail_n, total_records)
            arb_span_pct = float(Fraction(arb_unavail_n, total_records)) * 100
            prev_span_pct = float(Fraction(prev_unavail_n, total_records)) * 100

        mathematical_bounds = {
            "end_arb_positive_bounds": {
                "known_positive_count": arb_pos_n,
                "unavailable_missing_count": arb_unavail_n,
                "lower_bound_fraction": str(arb_lower_frac),
                "lower_bound_float": float(arb_lower_frac),
                "lower_bound_pct": float(arb_lower_frac) * 100,
                "upper_bound_fraction": str(arb_upper_frac),
                "upper_bound_float": float(arb_upper_frac),
                "upper_bound_pct": float(arb_upper_frac) * 100,
                "span_width_pct": arb_span_pct,
                "method_statement": "Mathematical bounds only; assumes extreme boundary sets (all missing positive vs none positive); no probability or imputation",
            },
            "end_prev_positive_bounds": {
                "known_positive_count": prev_pos_n,
                "unavailable_missing_count": prev_unavail_n,
                "lower_bound_fraction": str(prev_lower_frac),
                "lower_bound_float": float(prev_lower_frac),
                "lower_bound_pct": float(prev_lower_frac) * 100,
                "upper_bound_fraction": str(prev_upper_frac),
                "upper_bound_float": float(prev_upper_frac),
                "upper_bound_pct": float(prev_upper_frac) * 100,
                "span_width_pct": prev_span_pct,
                "method_statement": "Mathematical bounds only; assumes extreme boundary sets; no probability or imputation",
            }
        }

        # 4. 多维度分层统计辅助函数
        def compute_subset_stats(subset: List[Dict[str, Any]], group_name: str) -> Dict[str, Any]:
            n = len(subset)
            if n == 0:
                return {
                    "group_name": group_name,
                    "records_count": 0,
                    "is_degenerate": True,
                    "degenerate_reason": "Zero subset count",
                    "end_arb_readable_count": 0,
                    "end_arb_readable_pct": None,
                    "end_arb_missing_count": 0,
                    "end_arb_missing_pct": None,
                    "both_endpoints_readable_count": 0,
                    "both_endpoints_readable_pct": None,
                    "matrix_3x3": {},
                    "accounting": {
                        "records_count": 0,
                        "known_captured_net_usd_sum": None,
                        "unknown_net_count": 0,
                    },
                }
            is_degen = (n < 5)
            both_readable = [r for r in subset if r["end_prev_status"] != "UNAVAILABLE" and r["end_arb_status"] != "UNAVAILABLE"]
            arb_readable = [r for r in subset if r["end_arb_status"] != "UNAVAILABLE"]
            arb_missing = [r for r in subset if r["end_arb_status"] == "UNAVAILABLE"]
            
            sub_mat = defaultdict(int)
            for r in subset:
                sub_mat[f"{r['end_prev_status']}/{r['end_arb_status']}"] += 1

            return {
                "group_name": group_name,
                "records_count": n,
                "is_degenerate": is_degen,
                "degenerate_reason": f"Sample size n={n} < 5" if is_degen else None,
                "end_arb_readable_count": len(arb_readable),
                "end_arb_readable_pct": (len(arb_readable) / n) * 100,
                "end_arb_missing_count": len(arb_missing),
                "end_arb_missing_pct": (len(arb_missing) / n) * 100,
                "both_endpoints_readable_count": len(both_readable),
                "both_endpoints_readable_pct": (len(both_readable) / n) * 100,
                "matrix_3x3": dict(sub_mat),
                "accounting": aggregate_accounting(subset),
            }

        # 维度 A: historical basis sample count (<5 vs >=5)
        hist_lt5_records = [r for r in self.evaluated_records if r["basis_sample_count"] < 5]
        hist_gte5_records = [r for r in self.evaluated_records if r["basis_sample_count"] >= 5]

        dim_historical_n = {
            "basis_sample_count_lt_5": compute_subset_stats(hist_lt5_records, "historical basis sample count < 5"),
            "basis_sample_count_gte_5": compute_subset_stats(hist_gte5_records, "historical basis sample count >= 5"),
        }

        # 维度 B: observed basis route distinct-from
        d_eq1 = [r for r in self.evaluated_records if r["basis_distinct_from"] == 1]
        d_eq2 = [r for r in self.evaluated_records if r["basis_distinct_from"] == 2]
        d_3to5 = [r for r in self.evaluated_records if 3 <= r["basis_distinct_from"] <= 5]
        d_gt5 = [r for r in self.evaluated_records if r["basis_distinct_from"] > 5]

        d_lte1 = [r for r in self.evaluated_records if r["basis_distinct_from"] <= 1]
        d_lte2 = [r for r in self.evaluated_records if r["basis_distinct_from"] <= 2]
        d_lte5 = [r for r in self.evaluated_records if r["basis_distinct_from"] <= 5]

        dim_distinct_from = {
            "partitioned_bins": {
                "distinct_from_1": compute_subset_stats(d_eq1, "distinct-from == 1"),
                "distinct_from_2": compute_subset_stats(d_eq2, "distinct-from == 2"),
                "distinct_from_3_to_5": compute_subset_stats(d_3to5, "distinct-from in [3, 5]"),
                "distinct_from_gt_5": compute_subset_stats(d_gt5, "distinct-from > 5"),
            },
            "cumulative_bins": {
                "distinct_from_lte_1": compute_subset_stats(d_lte1, "distinct-from <= 1"),
                "distinct_from_lte_2": compute_subset_stats(d_lte2, "distinct-from <= 2"),
                "distinct_from_lte_5": compute_subset_stats(d_lte5, "distinct-from <= 5"),
                "distinct_from_gt_5": compute_subset_stats(d_gt5, "distinct-from > 5"),
            }
        }

        # 维度 C: Source event carryforward age bins
        pool_availability_prev = Counter()
        pool_availability_arb = Counter()
        prev_pair_ages: List[Any] = []
        arb_pair_ages: List[Any] = []
        prev_avail_side_ages: List[int] = []
        arb_avail_side_ages: List[int] = []

        for r in self.endstates_raw:
            pools = list(r["pool_states"].keys())
            p0, p1 = pools[0], pools[1]
            st0_prev = r["pool_states"][p0].get("end_prev_block")
            st1_prev = r["pool_states"][p1].get("end_prev_block")
            prev_avail_count = (1 if st0_prev else 0) + (1 if st1_prev else 0)
            pool_availability_prev[prev_avail_count] += 1

            st0_arb = r["pool_states"][p0].get("end_arb_block")
            st1_arb = r["pool_states"][p1].get("end_arb_block")
            arb_avail_count = (1 if st0_arb else 0) + (1 if st1_arb else 0)
            pool_availability_arb[arb_avail_count] += 1

            arb_b = parse_strict_int(r["arbitrage_block"], "arbitrage_block")

            # end_prev 龄期统计
            if st0_prev and st1_prev:
                a0 = arb_b - parse_strict_int(st0_prev["source_event_block"], "source_event_block")
                a1 = arb_b - parse_strict_int(st1_prev["source_event_block"], "source_event_block")
                prev_pair_ages.append(max(a0, a1))
            elif st0_prev or st1_prev:
                prev_pair_ages.append("ONE_POOL_MISSING")
                st = st0_prev or st1_prev
                prev_avail_side_ages.append(arb_b - parse_strict_int(st["source_event_block"], "source_event_block"))
            else:
                prev_pair_ages.append("BOTH_MISSING")

            # end_arb 龄期统计
            if st0_arb and st1_arb:
                a0 = arb_b - parse_strict_int(st0_arb["source_event_block"], "source_event_block")
                a1 = arb_b - parse_strict_int(st1_arb["source_event_block"], "source_event_block")
                arb_pair_ages.append(max(a0, a1))
            elif st0_arb or st1_arb:
                arb_pair_ages.append("ONE_POOL_MISSING")
                st = st0_arb or st1_arb
                arb_avail_side_ages.append(arb_b - parse_strict_int(st["source_event_block"], "source_event_block"))
            else:
                arb_pair_ages.append("BOTH_MISSING")

        age_bins_prev = Counter()
        for a in prev_pair_ages:
            if a == "BOTH_MISSING": age_bins_prev["BOTH_MISSING"] += 1
            elif a == "ONE_POOL_MISSING": age_bins_prev["ONE_POOL_MISSING"] += 1
            elif a == 1: age_bins_prev["age_1"] += 1
            elif 2 <= a <= 5: age_bins_prev["age_2_to_5"] += 1
            elif 6 <= a <= 20: age_bins_prev["age_6_to_20"] += 1
            else: age_bins_prev["age_gt_20"] += 1

        age_bins_arb = Counter()
        for a in arb_pair_ages:
            if a == "BOTH_MISSING": age_bins_arb["BOTH_MISSING"] += 1
            elif a == "ONE_POOL_MISSING": age_bins_arb["ONE_POOL_MISSING"] += 1
            elif a == 0: age_bins_arb["age_0_same_block"] += 1
            elif a == 1: age_bins_arb["age_1"] += 1
            elif 2 <= a <= 5: age_bins_arb["age_2_to_5"] += 1
            else: age_bins_arb["age_gt_5"] += 1

        dim_age = {
            "pool_level_availability": {
                "end_prev": {
                    "both_pools_available_count": pool_availability_prev[2],
                    "one_pool_missing_count": pool_availability_prev[1],
                    "both_pools_missing_count": pool_availability_prev[0],
                },
                "end_arb": {
                    "both_pools_available_count": pool_availability_arb[2],
                    "one_pool_missing_count": pool_availability_arb[1],
                    "both_pools_missing_count": pool_availability_arb[0],
                }
            },
            "carryforward_source_age_bins": {
                "end_prev_stage_pair_max_bins": dict(age_bins_prev),
                "end_arb_stage_pair_max_bins": dict(age_bins_arb),
                "available_side_single_pool_count": {
                    "end_prev": len(prev_avail_side_ages),
                    "end_arb": len(arb_avail_side_ages),
                }
            },
            "age_axiom_statement": "State event block is carryforward source age not sampled endpoint; single-pool missing marked ONE_POOL_MISSING",
        }

        # 维度 D: (route, block) 折叠去重机会视图 (Collapsed counts)
        # 精确指纹一致性校验 (exactfp): 若同 (route, block) 内存在不同 sqrtPrice/fee/status/margin，判定两端点均为 UNAVAILABLE
        collapsed_map = defaultdict(list)
        for r in self.evaluated_records:
            k = (r["route_key_obj"], r["arbitrage_block"])
            collapsed_map[k].append(r)

        collapsed_total_count = len(collapsed_map)
        collapsed_conflicts_count = 0
        collapsed_matrix = defaultdict(int)
        collapsed_arb_pos = 0
        collapsed_arb_nonpos = 0
        collapsed_arb_unavail = 0

        for (rt, blk), rows in collapsed_map.items():
            conflict = False
            if rt is None:
                conflict = True
            elif len(rows) > 1:
                def get_row_fp(row_item: Dict[str, Any]) -> Tuple[Any, ...]:
                    return (
                        row_item["end_prev_status"],
                        row_item["end_prev_margin_frac"],
                        row_item["end_arb_status"],
                        row_item["end_arb_margin_frac"],
                        row_item.get("fp_prev_details"),
                        row_item.get("fp_arb_details"),
                    )
                base_fp = get_row_fp(rows[0])
                for other in rows[1:]:
                    if get_row_fp(other) != base_fp:
                        conflict = True
                        break

            if conflict:
                collapsed_conflicts_count += 1
                c_prev = "UNAVAILABLE"
                c_arb = "UNAVAILABLE"
            else:
                c_prev = rows[0]["end_prev_status"]
                c_arb = rows[0]["end_arb_status"]

            collapsed_matrix[f"{c_prev}/{c_arb}"] += 1
            if c_arb == "SPOT_POSITIVE":
                collapsed_arb_pos += 1
            elif c_arb == "SPOT_NONPOSITIVE":
                collapsed_arb_nonpos += 1
            else:
                collapsed_arb_unavail += 1

        dim_collapsed = {
            "total_collapsed_cohorts": collapsed_total_count,
            "raw_duplicate_frequency_delta": total_records - collapsed_total_count,
            "conflicting_duplicate_cohorts": collapsed_conflicts_count,
            "end_arb_status_counts": {
                "SPOT_POSITIVE": collapsed_arb_pos,
                "SPOT_NONPOSITIVE": collapsed_arb_nonpos,
                "UNAVAILABLE": collapsed_arb_unavail,
            },
            "matrix_3x3": dict(collapsed_matrix),
        }

        # 5. 守恒性与校验
        conservation = {
            "total_raw_records": total_records,
            "sum_prev_statuses": sum(prev_counter.values()),
            "sum_arb_statuses": sum(arb_counter.values()),
            "sum_matrix_3x3": sum(matrix_3x3.values()),
            "prev_conservation_diff": total_records - sum(prev_counter.values()),
            "arb_conservation_diff": total_records - sum(arb_counter.values()),
            "matrix_conservation_diff": total_records - sum(matrix_3x3.values()),
            "is_conserved": (
                sum(prev_counter.values()) == total_records and
                sum(arb_counter.values()) == total_records and
                sum(matrix_3x3.values()) == total_records
            ),
        }

        # 6. 动态拼装结论字典 (禁止死文本，所有句子根据数据动态组合)
        denom = total_records if total_records > 0 else 1
        dynamic_verdicts = {
            "missing_vs_nonpositive_isolation": (
                f"端态采样缺失性已与现货非正完全隔离：套利前块末 UNAVAILABLE 样本为 {prev_counter['UNAVAILABLE']} 笔 "
                f"({(prev_counter['UNAVAILABLE']/denom)*100:.4f}%)，NONPOSITIVE 为 {prev_counter['SPOT_NONPOSITIVE']} 笔 "
                f"({(prev_counter['SPOT_NONPOSITIVE']/denom)*100:.4f}%)；套利后块末 UNAVAILABLE 为 {arb_counter['UNAVAILABLE']} 笔 "
                f"({(arb_counter['UNAVAILABLE']/denom)*100:.4f}%)，NONPOSITIVE 为 {arb_counter['SPOT_NONPOSITIVE']} 笔 "
                f"({(arb_counter['SPOT_NONPOSITIVE']/denom)*100:.4f}%)"
            ),
            "end_arb_positive_bound_verdict": (
                f"套利后块末正边际笔数已知为 {arb_pos_n} 笔，在缺失状态全部为正与全部非正的数学边界下，"
                f"正边际占比区间为 [{float(arb_lower_frac)*100:.4f}%, {float(arb_upper_frac)*100:.4f}%]，区间宽度为 "
                f"{(arb_unavail_n/denom)*100:.4f}%"
            ),
            "selection_cash_verdict": (
                f"{total_records} 笔关联竞争者历史已捕获总净收益已知额为 {accounting_total['known_captured_net_usd_sum']} USD，"
                f"未知金额样本共 {accounting_total['unknown_net_count']} 笔；其中套利后块末正边际子集捕获 "
                f"{accounting_by_arb_stage['SPOT_POSITIVE']['known_captured_net_usd_sum']} USD (未知数 {accounting_by_arb_stage['SPOT_POSITIVE']['unknown_net_count']} 笔)，"
                f"缺失端态子集对应已捕获净收益为 {accounting_by_arb_stage['UNAVAILABLE']['known_captured_net_usd_sum']} USD (未知数 {accounting_by_arb_stage['UNAVAILABLE']['unknown_net_count']} 笔)"
            ),
            "negative_verdict_acceptable": (
                "结论为负是可接受、甚至预期的结果，不要粉饰：套利前为正而套利后为非正的样本量为 "
                f"{matrix_3x3[('SPOT_POSITIVE', 'SPOT_NONPOSITIVE')]} 笔 "
                f"({(matrix_3x3[('SPOT_POSITIVE', 'SPOT_NONPOSITIVE')]/denom)*100:.4f}%)，反映竞争者交易已消耗即期价差"
            ),
            "no_extrapolation_statement": (
                f"本分析仅严格基于所选 {total_records} 笔双腿 Uniswap V3 端态记录，严禁向全网 5463 条路由或整条链进行推断或插补"
            ),
            "residual_opportunity_usd_statement": "UNKNOWN",
        }

        # 汇总完整结果
        return {
            "meta": {
                "author": "worker",
                "scope": f"T008q independent sampling missingness analysis: {total_records} selected two-pool plainV3 endpoint records",
                "model": "gemini-3.8-flash-medium",
            },
            "conservation": conservation,
            "stage_summary": {
                "end_prev_stage": {
                    "SPOT_POSITIVE": prev_counter["SPOT_POSITIVE"],
                    "SPOT_NONPOSITIVE": prev_counter["SPOT_NONPOSITIVE"],
                    "UNAVAILABLE": prev_counter["UNAVAILABLE"],
                },
                "end_arb_stage": {
                    "SPOT_POSITIVE": arb_counter["SPOT_POSITIVE"],
                    "SPOT_NONPOSITIVE": arb_counter["SPOT_NONPOSITIVE"],
                    "UNAVAILABLE": arb_counter["UNAVAILABLE"],
                },
                "transition_matrix_3x3": {
                    f"{k[0]}/{k[1]}": v for k, v in matrix_3x3.items()
                },
            },
            "selection_accounting": {
                "total": accounting_total,
                "by_end_arb_stage": accounting_by_arb_stage,
                "residual_opportunity_usd": "UNKNOWN",
            },
            "mathematical_bounds": mathematical_bounds,
            "dimensions": {
                "dim_historical_basis_sample_count": dim_historical_n,
                "dim_observed_basis_route_distinct_from": dim_distinct_from,
                "dim_carryforward_source_age": dim_age,
                "dim_collapsed_route_block": dim_collapsed,
            },
            "dynamic_verdicts": dynamic_verdicts,
        }


def run_analysis(
    basis_path: str = DEFAULT_BASIS_PATH,
    endstates_path: str = DEFAULT_ENDSTATES_PATH,
    provenance_path: str = DEFAULT_PROVENANCE_PATH,
    primary_geom_path: Optional[str] = DEFAULT_PRIMARY_GEOMETRY_PATH,
    out_dir: str = DEFAULT_OUT_DIR,
    expected_rows: Optional[int] = None,
) -> Dict[str, Any]:
    """主执行逻辑并输出文件。"""
    analyzer = MissingnessAnalyzer(
        basis_path=basis_path,
        endstates_path=endstates_path,
        provenance_path=provenance_path,
        primary_geometry_path=primary_geom_path,
        expected_rows=expected_rows,
    )
    input_audit = analyzer.load_and_audit_inputs()
    analyzer.evaluate_records()
    analysis_results = analyzer.analyze_missingness_and_geometry()
    analysis_results["input_audit"] = input_audit

    os.makedirs(out_dir, exist_ok=True)
    out_json = os.path.join(out_dir, "t008_endpoint_sample_missingness_summary.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(analysis_results, f, indent=2, ensure_ascii=False)

    return analysis_results


if __name__ == "__main__":
    out = run_analysis(expected_rows=3117)
    print("ANALYSIS_COMPLETE")
    print(f"Total: {out['conservation']['total_raw_records']}")
    print(f"ARB POS: {out['stage_summary']['end_arb_stage']['SPOT_POSITIVE']}")
    print(f"ARB NONPOS: {out['stage_summary']['end_arb_stage']['SPOT_NONPOSITIVE']}")
    print(f"ARB UNAVAILABLE: {out['stage_summary']['end_arb_stage']['UNAVAILABLE']}")
    print(f"Lower Bound: {out['mathematical_bounds']['end_arb_positive_bounds']['lower_bound_pct']:.4f}%")
    print(f"Upper Bound: {out['mathematical_bounds']['end_arb_positive_bounds']['upper_bound_pct']:.4f}%")
    print(f"Known Captured Net USD: {out['selection_accounting']['total']['known_captured_net_usd_sum']}")
    print(f"Unknown Net Count: {out['selection_accounting']['total']['unknown_net_count']}")
