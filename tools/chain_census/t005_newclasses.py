"""T005 New Strategy Classes Census & Candidate Triage Tool.

Offline triage across strict realized incumbent rows and optional decoded event JSONL.
Implements first-principles evidence predicates:
- Dynamic conclusion assembly: conclusions flip with data, zero hardcoded verdicts.
- Computations over adjectives: numbers and differences required, no unsupported baseline thresholds.
- Degeneracy detection: n < min_sample or zero denominator explicitly flagged as DEGENERATE.
- Union total calculation: overlapping hypotheses counted once, preventing inflation.
- Explicit falsification criteria and bounded next measurement proposals.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.attribution import compute_keccak_topic


def parse_int_value(val: Any) -> int:
    if val is None:
        return 0
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.startswith("0x") or s.startswith("0X"):
        try:
            return int(s, 16)
        except ValueError:
            return 0
    try:
        return int(s)
    except ValueError:
        return 0

# Verified contract addresses from repository source code
# Source: contracts/ArbExecutorV2.sol:98, contracts/MinimalFlashArb.sol:42
MORPHO_BLUE_ADDRESS = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"

# Verified liquidation event topics
LIQUIDATION_TOPICS: Set[str] = {
    # Morpho Blue: Liquidate(bytes32 indexed id, address indexed user, address indexed liquidator,
    # uint256 seizedAssets, uint256 repaidAssets, uint256 badDebtAssets, uint256 badDebtShares, uint256 protocolFee)
    compute_keccak_topic("Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)").lower(),
    # Aave V3: LiquidationCall(address,address,address,uint256,uint256,address,bool)
    compute_keccak_topic("LiquidationCall(address,address,address,uint256,uint256,address,bool)").lower(),
    # Compound V2: LiquidateBorrow(address,address,uint256,address,uint256)
    compute_keccak_topic("LiquidateBorrow(address,address,uint256,address,uint256)").lower(),
}

# Morpho Flashloan topic (NOT liquidation)
# Source: event FlashLoan(address indexed caller, address indexed token, uint256 assets)
MORPHO_FLASHLOAN_TOPIC = compute_keccak_topic("FlashLoan(address,address,uint256)").lower()

# Pool initialization / creation topics
POOL_INITIALIZATION_TOPICS: Set[str] = {
    # Uniswap V4 PoolManager: Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)
    compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").lower(),
    # Uniswap V3 Factory: PoolCreated(address,address,uint24,int24,address)
    compute_keccak_topic("PoolCreated(address,address,uint24,int24,address)").lower(),
    # Uniswap V2 Factory: PairCreated(address,address,address,uint256)
    compute_keccak_topic("PairCreated(address,address,address,uint256)").lower(),
}

# Strict confirmed incumbent statuses (source: cw attribution)
# CONFIRMED_SINK_CONTRACT is strictly non-additive / not confirmed acquisition
STRICT_CONFIRMED_STATUSES: Set[str] = {"CONFIRMED", "CONFIRMED_SINK"}

# Recognized Liquid Staking and Wrapper Token addresses (lowercase) on Arbitrum
KNOWN_LST_WRAPPERS: Dict[str, str] = {
    "0x5979d7b546e38e414f7e9822514be443a4800529": "wstETH",
    "0x2416092f143378750bb29b79ed961ab192659611": "ezETH",
    "0x35751007a407ca6feffe80b3cb397736d2cf4dbe": "weETH",
    "0xec537e5ecdc94073359d57a26f39fa2776c5b964": "rETH",
    "0x82af49447d8a07e3bd95bd0d56f35241523fbab1": "WETH",
}

CATEGORY_NAMES = [
    "OUTSIDE_WHITELIST_LARGE_SWAP",
    "SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL",
    "NEW_POOL_PROXIMITY",
    "LENDING_LIQUIDATION",
    "WRAPPERS_LST_DEVIATION",
]


@dataclass
class SegmentWindow:
    segment: str
    from_block: int
    to_block: int
    blocks: int
    window_seconds: float

    @property
    def window_hours(self) -> float:
        return self.window_seconds / 3600.0 if self.window_seconds > 0 else 0.0


@dataclass
class IncumbentRow:
    segment: str
    tx_hash: str
    block_number: int
    transaction_index: int
    invoker_from: Optional[str]
    invoker_to: Optional[str]
    swap_count: int
    pools: List[str]
    tokens: List[str]
    cycle_token: Optional[str]
    validation_status: str
    confirmed_gross_usd: Optional[float]
    gas_usd: Optional[float]
    net_usd: Optional[float]
    touches_hooked: bool
    venue_combo: str
    all_legs_in_watchlist: bool
    linked_episodes: Optional[Dict[str, Any]] = None
    pool_details: Optional[List[Dict[str, Any]]] = None


@dataclass
class DecodedEvent:
    tx_hash: str
    block_number: int
    log_index: int
    event_type: str
    contract_address: str
    topics: List[str]
    data: str
    decoded: Dict[str, Any] = field(default_factory=dict)
    volume_usd: Optional[float] = None


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_basis_data(
    input_path: Path,
    report_path: Optional[Path] = None,
) -> Tuple[Dict[str, Any], List[IncumbentRow]]:
    """Loads basis data from either T005_basis.jsonl or attribution.json."""
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    input_sha = compute_file_sha256(input_path)
    metadata: Dict[str, Any] = {
        "input_file": str(input_path),
        "input_sha256": input_sha,
        "segment_windows": {},
    }
    rows: List[IncumbentRow] = []

    # Case 1: JSONL input
    if input_path.suffix == ".jsonl":
        with open(input_path, "r", encoding="utf-8") as f:
            for line_idx, line in enumerate(f):
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                rec_type = record.get("type")
                if rec_type == "metadata":
                    metadata["segment_windows"] = record.get("segment_windows") or {x["segment"]: {"window_seconds": x.get("window_seconds", 0)} for x in record.get("segments", [])}
                    if "source_sha256" in record:
                        metadata["source_sha256"] = record["source_sha256"]
                elif rec_type == "incumbent" or "tx_hash" in record:
                    row = IncumbentRow(
                        segment=str(record.get("segment", "seg1")),
                        tx_hash=str(record.get("tx_hash", "")).lower(),
                        block_number=int(record.get("block_number", 0)),
                        transaction_index=int(record.get("transaction_index", 0)),
                        invoker_from=str(record["invoker_from"]).lower() if record.get("invoker_from") else None,
                        invoker_to=str(record["invoker_to"]).lower() if record.get("invoker_to") else None,
                        swap_count=int(record.get("swap_count", 0)),
                        pools=[str(p).lower() for p in (record.get("pools") or [])],
                        tokens=[str(t).lower() for t in (record.get("tokens") or [])],
                        cycle_token=str(record["cycle_token"]).lower() if record.get("cycle_token") else None,
                        validation_status=str(record.get("validation_status", "UNKNOWN")),
                        confirmed_gross_usd=(
                            float(record["confirmed_gross_usd"])
                            if record.get("confirmed_gross_usd") is not None
                            else None
                        ),
                        gas_usd=float(record["gas_usd"]) if record.get("gas_usd") is not None else None,
                        net_usd=float(record["net_usd"]) if record.get("net_usd") is not None else None,
                        touches_hooked=bool(record.get("touches_hooked", False)),
                        venue_combo=str(record.get("venue_combo", "")),
                        all_legs_in_watchlist=bool(record.get("all_legs_in_watchlist", False)),
                        linked_episodes=record.get("linked_episodes"),
                        # Primary: normalize actual basis/v1 keyed metadata, preserving unknowns by omission.
                        pool_details=[pd for pd in (record.get("pool_details", {}).values() if isinstance(record.get("pool_details"), dict) else (record.get("pool_details") or [])) if isinstance(pd, dict)],
                    )
                    rows.append(row)
        return metadata, rows

    # Case 2: Standard attribution.json
    with open(input_path, "r", encoding="utf-8") as f:
        attr_data = json.load(f)

    # Check for accompanying census_report.json
    rep_obj = None
    if report_path and report_path.exists():
        metadata["report_file"] = str(report_path)
        metadata["report_sha256"] = compute_file_sha256(report_path)
        with open(report_path, "r", encoding="utf-8") as rf:
            rep_obj = json.load(rf)
    else:
        # Search sibling or parent directory for census_report.json
        candidate_rep = input_path.parent.parent / "report_cw2" / "census_report.json"
        if candidate_rep.exists():
            metadata["report_file"] = str(candidate_rep)
            metadata["report_sha256"] = compute_file_sha256(candidate_rep)
            with open(candidate_rep, "r", encoding="utf-8") as rf:
                rep_obj = json.load(rf)

    if rep_obj:
        seg_window = {
            "from_block": int(rep_obj.get("from_block", 0)),
            "to_block": int(rep_obj.get("to_block", 0)),
            "blocks": int(rep_obj.get("blocks", 0)),
            "window_seconds": float(rep_obj.get("window_seconds", 0.0)),
        }
        metadata["segment_windows"]["seg1"] = seg_window

    inc_list = attr_data.get("incumbents", [])
    for item in inc_list:
        val = item.get("validation") or {}
        st = val.get("status") if isinstance(val, dict) else "UNKNOWN"

        confirmed_gross = None
        if st in STRICT_CONFIRMED_STATUSES:
            if isinstance(val, dict) and val.get("confirmed_usd") is not None:
                confirmed_gross = float(val["confirmed_usd"])
            elif item.get("gross_profit_usd") is not None:
                confirmed_gross = float(item["gross_profit_usd"])

        row = IncumbentRow(
            segment="seg1",
            tx_hash=str(item.get("tx_hash", "")).lower(),
            block_number=int(item.get("block_number", 0)),
            transaction_index=int(item.get("transaction_index", 0)),
            invoker_from=str(item["invoker_from"]).lower() if item.get("invoker_from") else None,
            invoker_to=str(item["invoker_to"]).lower() if item.get("invoker_to") else None,
            swap_count=int(item.get("swap_count", 0)),
            pools=[str(p).lower() for p in (item.get("pools") or [])],
            tokens=[str(t).lower() for t in (item.get("tokens") or [])],
            cycle_token=str(item["cycle_token"]).lower() if item.get("cycle_token") else None,
            validation_status=st,
            confirmed_gross_usd=confirmed_gross,
            gas_usd=None,  # fee unknown for raw attr unless joined
            net_usd=None,  # null cost => unknown net, no fake dollars/h
            touches_hooked=bool(item.get("touches_hooked", False)),
            venue_combo=str(item.get("venue_combo", "")),
            all_legs_in_watchlist=bool(item.get("all_legs_in_watchlist", False)),
            linked_episodes=None,
            pool_details=None,
        )
        rows.append(row)

    return metadata, rows


def load_decoded_events(events_path: Optional[Path]) -> List[DecodedEvent]:
    if not events_path or not events_path.exists():
        return []
    events: List[DecodedEvent] = []
    with open(events_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            ev = DecodedEvent(
                tx_hash=str(rec.get("tx_hash", "")).lower(),
                block_number=int(rec.get("block_number", 0)),
                log_index=int(rec.get("log_index", 0)),
                event_type=str(rec.get("event_type", "UNKNOWN")).upper(),
                contract_address=str(rec.get("contract_address", "")).lower(),
                topics=[str(t).lower() for t in (rec.get("topics") or [])],
                data=str(rec.get("data", "")),
                decoded=rec.get("decoded") or {},
                volume_usd=float(rec["volume_usd"]) if rec.get("volume_usd") is not None else None,
            )
            events.append(ev)
    return events


def triage_incumbent_row(
    row: IncumbentRow,
    events_by_tx: Dict[str, List[DecodedEvent]],
    new_pool_inits: Dict[str, int],
    conversion_rate_evidence: Set[str],
    large_swap_threshold_usd: float = 10.0,
    new_pool_blocks_window: int = 100,
) -> Dict[str, Dict[str, Any]]:
    """Evaluates an incumbent row across the 5 candidate categories.

    Returns dict mapping category -> match details.
    """
    matches: Dict[str, Dict[str, Any]] = {}
    tx_events = events_by_tx.get(row.tx_hash, [])

    # 1. OUTSIDE_WHITELIST_LARGE_SWAP
    # Must have all_legs_in_watchlist == False, and confirmed gross or volume meets threshold
    if not row.all_legs_in_watchlist:
        gross = row.confirmed_gross_usd or 0.0
        if gross >= large_swap_threshold_usd:
            matches["OUTSIDE_WHITELIST_LARGE_SWAP"] = {
                "matched": True,
                "reason": (
                    f"交易包含白名单外池（all_legs_in_watchlist=False），"
                    f"且确认毛利 {gross:.4f} USD >= 门槛 {large_swap_threshold_usd:.4f} USD"
                ),
            }

    # 2. SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL
    # Must involve same token pair across different fees or cross-protocol/cross-venue.
    # Note: fee/protocol metadata needed; without metadata, cannot infer different fee.
    is_cross_protocol = ("+" in row.venue_combo) and (row.swap_count >= 2)
    has_diff_fee_metadata = False
    diff_fee_reason = ""
    if row.pool_details and len(row.pool_details) >= 2:
        fees = [p.get("fee") for p in row.pool_details if p.get("fee") is not None]
        if len(fees) >= 2 and len(set(fees)) > 1:
            has_diff_fee_metadata = True
            diff_fee_reason = f"池费率元数据存在差异：{fees}"

    if (is_cross_protocol or has_diff_fee_metadata) and len(set(row.tokens)) <= 3:
        matches["SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL"] = {
            "matched": True,
            "reason": (
                f"同币对跨协议/跨费率套利：venue_combo='{row.venue_combo}'"
                + (f", {diff_fee_reason}" if diff_fee_reason else "")
            ),
        }

    # 3. NEW_POOL_PROXIMITY
    # ONLY with supplied initialization event/age!
    # Unknown pool alone is NOT new pool!
    new_pool_match = False
    init_info = []
    for p in row.pools:
        # Check supplied events or pool_details
        init_block = new_pool_inits.get(p)
        if init_block is None and row.pool_details:
            for pd in row.pool_details:
                if str(pd.get("address", "")).lower() == p and pd.get("initialization_block") is not None:
                    init_block = int(pd["initialization_block"])
                    break
        if init_block is not None:
            age = row.block_number - init_block
            if 0 <= age <= new_pool_blocks_window:
                new_pool_match = True
                init_info.append(f"池 {p} 初始化于块 {init_block}（距交易 {age} 块 <= 门槛 {new_pool_blocks_window}）")

    if new_pool_match:
        matches["NEW_POOL_PROXIMITY"] = {
            "matched": True,
            "reason": "；".join(init_info),
        }

    # 4. LENDING_LIQUIDATION
    # ONLY with supplied known decoded liquidation event/address/signature!
    # Flashloan from Morpho is NOT liquidation!
    # Morpho actual address: 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010
    has_liquidation_event = False
    liq_details = []
    has_morpho_flashloan_only = False

    for ev in tx_events:
        topics_lower = [t.lower() for t in ev.topics]
        t0 = topics_lower[0] if topics_lower else ""

        # Check for Morpho flashloan event
        if ev.contract_address == MORPHO_BLUE_ADDRESS and t0 == MORPHO_FLASHLOAN_TOPIC:
            has_morpho_flashloan_only = True

        # Check for actual verified liquidation topic
        if t0 in LIQUIDATION_TOPICS or ev.event_type == "LIQUIDATION":
            has_liquidation_event = True
            liq_details.append(f"包含已验证清算事件（合约: {ev.contract_address}, topic0: {t0}）")

    if has_liquidation_event:
        matches["LENDING_LIQUIDATION"] = {
            "matched": True,
            "reason": "；".join(liq_details),
        }
    elif has_morpho_flashloan_only:
        # Explicit guard: flashloan not liquidation!
        pass

    # 5. WRAPPERS_LST_DEVIATION
    # ONLY with supplied conversion-rate evidence!
    # Missing rate is UNOBSERVED/UNMEASURED, NOT LST arb!
    touches_lst = any(t in KNOWN_LST_WRAPPERS for t in row.tokens)
    if touches_lst:
        if row.tx_hash in conversion_rate_evidence:
            matches["WRAPPERS_LST_DEVIATION"] = {
                "matched": True,
                "reason": "包含 LST 代币且提供汇率偏差实证依据",
            }

    return matches


def assemble_category_verdict(
    category_name: str,
    n: int,
    min_sample_n: int,
    gross_usd: Optional[float],
    gross_rate_per_hour: Optional[float],
    net_usd: Optional[float],
    net_rate_per_hour: Optional[float],
    window_hours: float,
    is_unobserved: bool = False,
    unobserved_reason: str = "",
) -> Dict[str, Any]:
    """Dynamically assembles category verdict without hardcoded conclusions."""
    if window_hours <= 1e-9:
        status = "DEGENERATE"
        reason = f"时间窗口分母为 0 或接近 0（window_hours={window_hours:.6f}）"
        text = (
            f"类别 [{category_name}]：时间窗口接近 0，判定状态={status}。"
            f"退化原因：{reason}。已排除出综合裁决。"
        )
        return {"status": status, "is_degenerate": True, "degenerate_reason": reason, "verdict_text": text}

    if is_unobserved:
        status = "UNOBSERVED"
        text = (
            f"类别 [{category_name}]：供给数据中观测事件样本数 n={n}。判定状态={status}。"
            f"依据说明：数据源中未提供该机制所需的输入凭证（{unobserved_reason}）。"
            f"根据实证准则：未观测/未度量不等于链上零机会。结论为负或未观测是客观且预期的实证结果，禁止粉饰。"
        )
        return {
            "status": status,
            "is_degenerate": True,
            "degenerate_reason": f"未观测凭证缺失（{unobserved_reason}）",
            "verdict_text": text,
        }

    if n < min_sample_n:
        status = "DEGENERATE"
        reason = f"样本量 n={n} 低于统计有效门槛 min_n={min_sample_n}"
        text = (
            f"类别 [{category_name}]：样本量 n={n}（门槛 {min_sample_n}）。判定状态={status}。"
            f"退化原因：{reason}。已显式排除出综合裁决，不得混入总裁决。"
            f"根据第一性原则：结论为负或样本退化是客观可接受的实证结果，禁止粉饰。"
        )
        return {"status": status, "is_degenerate": True, "degenerate_reason": reason, "verdict_text": text}

    gross_val = gross_usd or 0.0
    status = "POSITIVE" if gross_val > 0.0 else "NEGATIVE"

    gross_str = f"{gross_usd:.4f} USD" if gross_usd is not None else "未知"
    gross_rate_str = f"{gross_rate_per_hour:.4f} USD/h" if gross_rate_per_hour is not None else "无法折算"
    net_str = f"{net_usd:.4f} USD" if net_usd is not None else "未知"
    net_rate_str = (
        f"{net_rate_per_hour:.4f} USD/h"
        if net_rate_per_hour is not None
        else "无法折算，原因是 gas_usd 缺失/未关联，不能虚构净利润速率"
    )

    text = (
        f"类别 [{category_name}]：样本量 n={n}（门槛 {min_sample_n}），确认毛利={gross_str}，"
        f"毛利获取速率={gross_rate_str}；净利={net_str}，净利获取速率={net_rate_str}。"
        f"判定状态={status}。根据第一性原则：结论为负或收益受限是客观且预期的实证结果，禁止粉饰。"
    )
    return {
        "status": status,
        "is_degenerate": False,
        "degenerate_reason": None,
        "verdict_text": text,
    }


def run_triage(
    metadata: Dict[str, Any],
    incumbents: List[IncumbentRow],
    events: List[DecodedEvent],
    large_swap_threshold_usd: float = 10.0,
    new_pool_blocks_window: int = 100,
    min_sample_n: int = 5,
) -> Dict[str, Any]:
    """Executes full candidate triage and rate calculations across unique windows."""
    # Index events
    events_by_tx: Dict[str, List[DecodedEvent]] = {}
    new_pool_inits: Dict[str, int] = {}
    conversion_rate_evidence: Set[str] = set()

    for ev in events:
        events_by_tx.setdefault(ev.tx_hash, []).append(ev)
        t0 = ev.topics[0].lower() if ev.topics else ""
        if t0 in POOL_INITIALIZATION_TOPICS or ev.event_type in ("POOL_INITIALIZED", "POOL_CREATED", "PAIR_CREATED"):
            pool_addr = ev.decoded.get("pool") or ev.contract_address
            new_pool_inits[str(pool_addr).lower()] = ev.block_number
        if ev.event_type in ("CONVERSION_RATE", "ORACLE_RATE", "RATE_DEVIATION"):
            conversion_rate_evidence.add(ev.tx_hash)

    # Window calculations
    segment_windows = metadata.get("segment_windows", {})
    total_window_seconds = sum(w.get("window_seconds", 0.0) for w in segment_windows.values())
    total_window_hours = total_window_seconds / 3600.0 if total_window_seconds > 0 else 0.0

    # Strict confirmed incumbent filtering
    # Strict CONFIRMED / CONFIRMED_SINK; CONFIRMED_SINK_CONTRACT never additive
    proven_rows = [r for r in incumbents if r.validation_status in STRICT_CONFIRMED_STATUSES]

    per_category_matches: Dict[str, List[IncumbentRow]] = {c: [] for c in CATEGORY_NAMES}
    per_category_reasons: Dict[str, List[Dict[str, Any]]] = {c: [] for c in CATEGORY_NAMES}

    for row in proven_rows:
        matches = triage_incumbent_row(
            row,
            events_by_tx,
            new_pool_inits,
            conversion_rate_evidence,
            large_swap_threshold_usd=large_swap_threshold_usd,
            new_pool_blocks_window=new_pool_blocks_window,
        )
        for cat, details in matches.items():
            per_category_matches[cat].append(row)
            per_category_reasons[cat].append({"tx_hash": row.tx_hash, **details})

    # Calculate per-category metrics
    category_summaries: Dict[str, Any] = {}
    union_txs: Dict[str, IncumbentRow] = {}

    for cat in CATEGORY_NAMES:
        rows = per_category_matches[cat]
        n = len(rows)
        for r in rows:
            union_txs[r.tx_hash] = r

        gross_usd = sum(r.confirmed_gross_usd for r in rows if r.confirmed_gross_usd is not None) if rows else 0.0
        # If any row has confirmed_gross_usd as None while having rows, track properly
        has_known_net = all(r.net_usd is not None for r in rows) if rows else False
        net_usd = sum(r.net_usd for r in rows if r.net_usd is not None) if (rows and has_known_net) else None
        has_known_gas = all(r.gas_usd is not None for r in rows) if rows else False
        gas_usd = sum(r.gas_usd for r in rows if r.gas_usd is not None) if (rows and has_known_gas) else None

        gross_rate = (gross_usd / total_window_hours) if (total_window_hours > 0 and n > 0) else None
        net_rate = (net_usd / total_window_hours) if (net_usd is not None and total_window_hours > 0 and n > 0) else None

        is_unobs = False
        unobs_reason = ""
        if cat == "NEW_POOL_PROXIMITY" and not new_pool_inits and n == 0:
            is_unobs = True
            unobs_reason = "数据集中未提供池初始化事件（Initialize/PoolCreated/PairCreated）或池龄元数据"
        elif cat == "LENDING_LIQUIDATION" and n == 0:
            is_unobs = True
            unobs_reason = "数据集中未提供已验证借贷清算事件（Liquidate/LiquidationCall/LiquidateBorrow）"
        elif cat == "WRAPPERS_LST_DEVIATION" and not conversion_rate_evidence and n == 0:
            is_unobs = True
            unobs_reason = "数据集中未提供 LST/包装代币官方兑换率或预言机偏差依据"

        verdict = assemble_category_verdict(
            category_name=cat,
            n=n,
            min_sample_n=min_sample_n,
            gross_usd=gross_usd if n > 0 else 0.0,
            gross_rate_per_hour=gross_rate,
            net_usd=net_usd,
            net_rate_per_hour=net_rate,
            window_hours=total_window_hours,
            is_unobserved=is_unobs,
            unobserved_reason=unobs_reason,
        )

        category_summaries[cat] = {
            "category": cat,
            "proven_count": n,
            "confirmed_gross_usd": round(gross_usd, 6) if gross_usd is not None else None,
            "gas_usd": round(gas_usd, 6) if gas_usd is not None else None,
            "net_usd": round(net_usd, 6) if net_usd is not None else None,
            "confirmed_gross_rate_per_hour": round(gross_rate, 4) if gross_rate is not None else None,
            "net_rate_per_hour": round(net_rate, 4) if net_rate is not None else None,
            "verdict": verdict,
            "sample_tx_hashes": [r.tx_hash for r in rows[:5]],
        }

    # Union total calculation (counted ONCE, no double counting)
    union_rows = list(union_txs.values())
    union_n = len(union_rows)
    sum_individual_counts = sum(len(per_category_matches[c]) for c in CATEGORY_NAMES)
    overlap_count = sum_individual_counts - union_n

    union_gross = sum(r.confirmed_gross_usd for r in union_rows if r.confirmed_gross_usd is not None)
    union_has_net = all(r.net_usd is not None for r in union_rows) if union_rows else False
    union_net = sum(r.net_usd for r in union_rows if r.net_usd is not None) if (union_rows and union_has_net) else None
    union_has_gas = all(r.gas_usd is not None for r in union_rows) if union_rows else False
    union_gas = sum(r.gas_usd for r in union_rows if r.gas_usd is not None) if (union_rows and union_has_gas) else None

    sum_individual_gross = sum(category_summaries[c]["confirmed_gross_usd"] or 0.0 for c in CATEGORY_NAMES)
    overlap_gross_usd = sum_individual_gross - union_gross

    union_gross_rate = (union_gross / total_window_hours) if total_window_hours > 0 else None
    union_net_rate = (union_net / total_window_hours) if (union_net is not None and total_window_hours > 0) else None

    union_summary = {
        "union_proven_count": union_n,
        "sum_individual_counts": sum_individual_counts,
        "overlap_count": overlap_count,
        "union_confirmed_gross_usd": round(union_gross, 6),
        "union_gas_usd": round(union_gas, 6) if union_gas is not None else None,
        "union_net_usd": round(union_net, 6) if union_net is not None else None,
        "union_gross_rate_per_hour": round(union_gross_rate, 4) if union_gross_rate is not None else None,
        "union_net_rate_per_hour": round(union_net_rate, 4) if union_net_rate is not None else None,
        "overlap_gross_usd": round(overlap_gross_usd, 6),
        "overlap_explanation": (
            f"各类别独立匹配笔数总和为 {sum_individual_counts} 笔，去重后并集唯一交易为 {union_n} 笔，"
            f"重叠交易 {overlap_count} 笔，重叠毛利 {overlap_gross_usd:.4f} USD。"
            f"并集毛利总额为 {union_gross:.4f} USD（去重后仅计入一次，禁止跨类别简单相加虚增）。"
        ),
    }

    # Event-only candidates summary
    event_type_counts: Dict[str, int] = {}
    event_type_volume: Dict[str, float] = {}
    for ev in events:
        et = ev.event_type
        event_type_counts[et] = event_type_counts.get(et, 0) + 1
        if ev.volume_usd is not None:
            event_type_volume[et] = event_type_volume.get(et, 0.0) + ev.volume_usd

    event_summary = {
        "event_candidates_count": len(events),
        "by_event_type": {
            et: {
                "count": event_type_counts[et],
                "volume_usd": round(event_type_volume.get(et, 0.0), 4),
            }
            for et in event_type_counts
        },
        "event_pnl_rule": "事件级候选仅统计数量与代币交易量，不折算 PnL。观测事件数为 0 仅代表供给数据集中无该事件，不代表全链无机会。",
    }

    # Degeneracy & Overall Verdict
    degenerate_cats = [
        c for c, s in category_summaries.items() if s["verdict"]["is_degenerate"]
    ]
    conclusive_cats = [
        c for c, s in category_summaries.items() if not s["verdict"]["is_degenerate"]
    ]

    if not conclusive_cats:
        overall_status = "ALL_DEGENERATE_OR_UNOBSERVED"
        overall_text = (
            f"所有类别均处于退化或未观测状态（退化类别: {degenerate_cats}）。"
            f"分母接近 0 或样本量低于门槛 min_n={min_sample_n}，无法形成确定性综合收益裁决。"
            f"根据实证准则：结论为负或样本退化是客观可接受的实证结果，禁止粉饰。"
        )
    else:
        positive_cats = [
            c for c in conclusive_cats if category_summaries[c]["verdict"]["status"] == "POSITIVE"
        ]
        overall_status = "PARTIAL_POSITIVE" if positive_cats else "ALL_NEGATIVE"
        overall_text = (
            f"有效评估类别数={len(conclusive_cats)}（排除退化/未观测类别: {degenerate_cats}）。"
            f"正收益有效类别={positive_cats}。并集确认毛利={union_gross:.4f} USD，"
            f"并集毛利获取速率={union_gross_rate_str(union_gross_rate)}；"
            f"并集净利获取速率={union_net_rate_str(union_net_rate)}。"
            f"判定状态={overall_status}。根据第一性原则：结论为负是可接受且预期的实证结果，禁止粉饰。"
        )

    # Next measurements proposals for mechanisms not yet covered
    next_measurements = build_bounded_next_measurements_plan()

    return {
        "metadata": metadata,
        "input_stats": {
            "total_incumbents": len(incumbents),
            "proven_incumbents": len(proven_rows),
            "excluded_unconfirmed": len(incumbents) - len(proven_rows),
            "window_seconds": total_window_seconds,
            "window_hours": round(total_window_hours, 6),
        },
        "per_category": category_summaries,
        "union_realized": union_summary,
        "event_candidates": event_summary,
        "overall_verdict": {
            "status": overall_status,
            "conclusive_categories": conclusive_cats,
            "degenerate_categories": degenerate_cats,
            "verdict_text": overall_text,
        },
        "next_measurements_plan": next_measurements,
    }


def union_gross_rate_str(rate: Optional[float]) -> str:
    return f"{rate:.4f} USD/h" if rate is not None else "无法折算"


def union_net_rate_str(rate: Optional[float]) -> str:
    return f"{rate:.4f} USD/h" if rate is not None else "无法折算，原因是 gas_usd 缺失/未关联"


def build_bounded_next_measurements_plan() -> Dict[str, Dict[str, Any]]:
    """Proposes bounded read-only next measurements for unobserved/partially covered mechanisms."""
    return {
        "LENDING_LIQUIDATION": {
            "mechanism": "借贷协议链上清算套利（Morpho Blue、Aave V3、Compound V2）",
            "target_contracts": {
                "Morpho_Blue": MORPHO_BLUE_ADDRESS,
                "Aave_V3_Pool": "0x794a61358d6845594f94dc1db02a252b5b4814ad",
            },
            "required_data": "全量区块回执中匹配 Liquidate / LiquidationCall topic0 的事件日志及抵押品/债务代币定价",
            "required_calculation": "清算罚金收入（seizedAssets 折算 USD） - 偿还债务支出（repaidAssets 折算 USD） - 实际 gas 成本 USD",
            "falsification_condition": "在目标区段内匹配清算事件数量为 0，或清算扣除 L1+L2 gas 后的单笔净利润中位数 <= 0 USD",
            "feasibility": "高：仅需使用已有分片日志离线过滤特定 topic0，无需网络与 RPC 交互",
        },
        "WRAPPERS_LST_DEVIATION": {
            "mechanism": "LST / 包装代币汇率脱锚套利（wstETH、ezETH、weETH 与原生 ETH）",
            "target_tokens": list(KNOWN_LST_WRAPPERS.keys()),
            "required_data": "wstETH stEthPerToken 官方合约兑换率或 Chainlink 汇率预言机日志，对齐 DEX 瞬时兑换价格",
            "required_calculation": "绝对脱锚率 delta = |P_dex - P_official| / P_official；可套利边际 = delta - pool_fee - gas_usd / trade_size",
            "falsification_condition": "全段区块中脱锚率 delta 始终小于池费率（如 V3 5 bps），且无法覆盖单笔交易 gas 成本",
            "feasibility": "高：仅需挂载历史汇率时间序列表进行离线比对",
        },
        "NEW_POOL_PROXIMITY": {
            "mechanism": "新池创建初期的价格发现与首日套利",
            "target_factories": {
                "Uniswap_V3_Factory": "0x1f98431c8ad98523631ae4a59f267346ea31f984",
                "Uniswap_V4_PoolManager": "0x498581ff718922c3f8e6ac144785458aead301cd",
            },
            "required_data": "工厂合约的 PoolCreated / Initialize 日志及新池创建后 100 块内的全部交易",
            "required_calculation": "新池首笔/前 5 笔交易的价格滑点与流动性深度重建",
            "falsification_condition": "目标时间窗内新池创建数为 0，或新池创建后 100 块内无后续交易交互",
            "feasibility": "高：工厂日志已有分片记录，可完全离线提取",
        },
        "OUTSIDE_WHITELIST_LARGE_SWAP": {
            "mechanism": "白名单外长尾大额兑换触发的跨池回补机会",
            "target_scope": "当前 60/300 池观察名单之外的所有 AMM 池",
            "required_data": "单笔交易输入金额 >= 10,000 USD 且涉及非白名单池的兑换回执",
            "required_calculation": "滑点冲击深度与反向对冲回补路径的可行性模拟",
            "falsification_condition": "非白名单池交易中 95% 以上为单向税币/恶意合约，或滑点冲击无法构建闭合环路",
            "feasibility": "中：依赖非白名单代币的有效 decimals 与价格字典支持",
        },
        "SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL": {
            "mechanism": "同币对在不同费率档位或跨协议间的固定价差套利",
            "target_scope": "同一代币对在 V2/V3/V4 及不同 fee tier 之间的价差",
            "required_data": "包含完整 pool_details（费率、协议类型）的交易元数据",
            "required_calculation": "价差 spread = |P_A - P_B| / P_mean - (fee_A + fee_B)；净获利 = spread * size - gas_usd",
            "falsification_condition": "双池费率之和大于价差的比例超过 98%，导致净获利空间为负",
            "feasibility": "高：本地已具备完整的 pool_registry 元数据映射表",
        },
    }


def render_markdown_report(result: Dict[str, Any]) -> str:
    """Renders the triage result into a structured Markdown review document."""
    meta = result["metadata"]
    stats = result["input_stats"]
    per_cat = result["per_category"]
    union = result["union_realized"]
    events = result["event_candidates"]
    verdict = result["overall_verdict"]
    next_plan = result["next_measurements_plan"]

    lines: List[str] = [
        "# T005 新策略类别普查与候选分流评估报告",
        "",
        "## 1. 元数据与数据源输入",
        f"- **输入文件**: `{meta.get('input_file')}`",
        f"- **输入 SHA-256**: `{meta.get('input_sha256')}`",
        f"- **总交易数 (Incumbents)**: {stats['total_incumbents']} 笔",
        f"- **严格确认交易数 (CONFIRMED/CONFIRMED_SINK)**: {stats['proven_incumbents']} 笔",
        f"- **排除非加和交易数**: {stats['excluded_unconfirmed']} 笔（CONFIRMED_SINK_CONTRACT 严禁累加）",
        f"- **有效观测时间窗口**: {stats['window_seconds']:.2f} 秒（{stats['window_hours']:.4f} 小时）",
        "",
        "> [!IMPORTANT]",
        "> **实证纪律声明**：",
        "> 1. 历史数据中出现的 $393/h 与 $812.8/h 均来自早期非 P3 探索性记录，**并非 P3 全链总额，亦非当前有效基准阈值**。",
        "> 2. 结论为负或数据未观测是完全客观、可接受且预期的实证结果，严禁粉饰。",
        "> 3. 任何对比严禁使用无依据形容词，必须严格基于计算数值与差值；无法折算时明确标注原因。",
        "",
        "## 2. 五大候选类别分流与已知确认获取速率",
        "",
        "| 类别名称 | 严格确认笔数 (n) | 确认毛利 (USD) | 毛利获取速率 (USD/h) | 净利 (USD) | 净利获取速率 (USD/h) | 判定状态 | 样本退化 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for cat_name, cat in per_cat.items():
        v = cat["verdict"]
        gross_usd_str = f"{cat['confirmed_gross_usd']:.4f}" if cat["confirmed_gross_usd"] is not None else "未知"
        gross_rate_str = f"{cat['confirmed_gross_rate_per_hour']:.4f}" if cat["confirmed_gross_rate_per_hour"] is not None else "无法折算"
        net_usd_str = f"{cat['net_usd']:.4f}" if cat["net_usd"] is not None else "未知"
        net_rate_str = f"{cat['net_rate_per_hour']:.4f}" if cat["net_rate_per_hour"] is not None else "无法折算"
        degen_str = "是 (DEGENERATE)" if v["is_degenerate"] else "否"

        lines.append(
            f"| `{cat_name}` | {cat['proven_count']} | {gross_usd_str} | {gross_rate_str} | "
            f"{net_usd_str} | {net_rate_str} | **{v['status']}** | {degen_str} |"
        )

    lines.extend([
        "",
        "### 类别详细判定陈述（动态拼装）",
    ])
    for cat_name, cat in per_cat.items():
        lines.append(f"- **{cat_name}**: {cat['verdict']['verdict_text']}")

    lines.extend([
        "",
        "## 3. 并集去重与防虚增核验 (Union Realized Total)",
        f"- **各类别独立匹配笔数总和**: {union['sum_individual_counts']} 笔",
        f"- **去重后并集唯一交易数**: {union['union_proven_count']} 笔",
        f"- **重叠交易笔数**: {union['overlap_count']} 笔",
        f"- **并集确认毛利总额**: {union['union_confirmed_gross_usd']:.4f} USD",
        f"- **各类别毛利简单相加虚增差额**: {union['overlap_gross_usd']:.4f} USD",
        f"- **并集毛利获取速率**: {union_gross_rate_str(union['union_gross_rate_per_hour'])}",
        f"- **并集净利获取速率**: {union_net_rate_str(union['union_net_rate_per_hour'])}",
        f"- **去重说明**: {union['overlap_explanation']}",
        "",
        "## 4. 事件级候选摘要 (Event-Only Candidates)",
        f"- **观测事件总数**: {events['event_candidates_count']}",
        f"- **按事件类型分布**:",
    ])

    if events["by_event_type"]:
        for et, info in events["by_event_type"].items():
            lines.append(f"  - `{et}`: count={info['count']}, volume_usd={info['volume_usd']:.4f}")
    else:
        lines.append("  - 当前供给数据中无独立事件记录（count=0 仅代表未供给事件日志，不代表链上无机会）")

    lines.extend([
        f"- **核算准则**: {events['event_pnl_rule']}",
        "",
        "## 5. 综合判定与退化指标隔离",
        f"- **综合判定状态**: **{verdict['status']}**",
        f"- **有效纳入裁决类别**: {verdict['conclusive_categories'] if verdict['conclusive_categories'] else '无'}",
        f"- **显式隔离退化/未观测类别**: {verdict['degenerate_categories']}",
        f"- **综合裁决声明**: {verdict['verdict_text']}",
        "",
        "## 6. 未覆盖机制的下一步有限度只读度量方案",
        "",
    ])

    for mech_name, plan in next_plan.items():
        lines.extend([
            f"### 机制: {mech_name}",
            f"- **机制定义**: {plan['mechanism']}",
            f"- **所需数据**: {plan['required_data']}",
            f"- **计算口径**: {plan['required_calculation']}",
            f"- **可证伪条件**: {plan['falsification_condition']}",
            f"- **离线可行性**: {plan['feasibility']}",
            "",
        ])

    return "\n".join(lines)


def build_seg1_basis_jsonl(
    attribution_path: Path,
    report_path: Path,
    output_path: Path,
) -> None:
    """Helper to convert local seg1 attribution + report into standard T005_basis.jsonl."""
    metadata, rows = load_basis_data(attribution_path, report_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        # First row: metadata
        f.write(json.dumps({"type": "metadata", **metadata}) + "\n")
        # Subsequent rows: incumbent rows
        for r in rows:
            rec = {
                "type": "incumbent",
                "segment": r.segment,
                "tx_hash": r.tx_hash,
                "block_number": r.block_number,
                "transaction_index": r.transaction_index,
                "invoker_from": r.invoker_from,
                "invoker_to": r.invoker_to,
                "swap_count": r.swap_count,
                "pools": r.pools,
                "tokens": r.tokens,
                "cycle_token": r.cycle_token,
                "validation_status": r.validation_status,
                "confirmed_gross_usd": r.confirmed_gross_usd,
                "gas_usd": r.gas_usd,
                "net_usd": r.net_usd,
                "touches_hooked": r.touches_hooked,
                "venue_combo": r.venue_combo,
                "all_legs_in_watchlist": r.all_legs_in_watchlist,
                "linked_episodes": r.linked_episodes,
                "pool_details": r.pool_details,
            }
            f.write(json.dumps(rec) + "\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="T005 New Strategy Classes Candidate Triage Tool")
    parser.add_argument("--input", type=Path, required=True, help="Input basis JSONL or attribution JSON path")
    parser.add_argument("--events", type=Path, default=None, help="Optional decoded event JSONL path")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for reports")
    parser.add_argument("--report", type=Path, default=None, help="Optional census_report.json path")
    parser.add_argument("--large-swap-usd", type=float, default=10.0, help="Large swap threshold USD")
    parser.add_argument("--new-pool-blocks", type=int, default=100, help="New pool proximity window blocks")
    parser.add_argument("--min-sample-n", type=int, default=5, help="Minimum sample size to avoid degeneracy")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    metadata, rows = load_basis_data(args.input, args.report)
    events = load_decoded_events(args.events)

    result = run_triage(
        metadata=metadata,
        incumbents=rows,
        events=events,
        large_swap_threshold_usd=args.large_swap_usd,
        new_pool_blocks_window=args.new_pool_blocks,
        min_sample_n=args.min_sample_n,
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / "t005_candidate_triage.json"
    md_path = args.out_dir / "t005_candidate_triage.md"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    md_content = render_markdown_report(result)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    print(f"T005 Triage completed successfully.")
    print(f"JSON report: {json_path}")
    print(f"Markdown report: {md_path}")
    print(f"Overall verdict: {result['overall_verdict']['status']}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
