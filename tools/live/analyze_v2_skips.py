#!/usr/bin/env python3
"""
tools/live/analyze_v2_skips.py -- Post-hoc analysis for ArbExecutorV2 ArbSkipped transactions.

Answers two key operational questions about ArbSkipped transactions:
1. How many were caused by benign small swaps moving pool state slightly, where the arbitrage
   would still have been profitable (OK_PROFIT) if guard bands were wider?
2. How many opportunities were actually depleted/eaten (REVERT_MIN_PROFIT / REVERT_NO_EDGE)?

Purely read-only offline tool. No transactions are signed or broadcasted.
All RPC endpoints and secrets are strictly redacted from stdout, logs, and output files.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import urllib.request
import urllib.error
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.arbplan import encode_execute_arb
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.live.receipt_ledger import ARB_SKIPPED_TOPIC0, parse_arb_skipped
from tools.live.verify_arbplan_calldata import classify_rpc_error
from tools.shadow.provider import ProviderConfig, load_provider_config

logger = logging.getLogger("analyze_v2_skips")

REDACTED = "<redacted>"
UINT256_MAX = (1 << 256) - 1

# Simulation outcome classes
OK_PROFIT = "OK_PROFIT"
REVERT_MIN_PROFIT = "REVERT_MIN_PROFIT"
REVERT_NO_EDGE = "REVERT_NO_EDGE"
HISTORICAL_STATE_UNAVAILABLE = "HISTORICAL_STATE_UNAVAILABLE"
REVERT_MAX_BLOCK = "REVERT_MAX_BLOCK"
REVERT_DEADLINE = "REVERT_DEADLINE"
REVERT_OTHER = "REVERT_OTHER"
RPC_ERROR = "RPC_ERROR"

BUCKETS = ("<0.01%", "0.01-0.1%", "0.1-1%", ">1%")


class SecretRedactor:
    """Tracks secrets (URLs, API keys) and strips them from any string."""

    def __init__(self) -> None:
        self._secrets: Set[str] = set()

    def add(self, secret: Optional[str]) -> None:
        if not secret:
            return
        clean = secret.strip()
        if len(clean) >= 4:
            self._secrets.add(clean)
            for part in clean.replace("//", "/").split("/"):
                sub = part.split("?")[0].strip()
                if len(sub) >= 12:
                    self._secrets.add(sub)
            if "?" in clean:
                qs = clean.split("?", 1)[1]
                for param in qs.split("&"):
                    if "=" in param:
                        val = param.split("=", 1)[1].strip()
                        if len(val) >= 6:
                            self._secrets.add(val)

    def redact(self, text: str) -> str:
        if not text:
            return text
        res = text
        for s in sorted(self._secrets, key=len, reverse=True):
            if s in res:
                res = res.replace(s, REDACTED)
        return res


class RpcBudgetExceeded(RuntimeError):
    """Raised when the configured RPC call budget is exhausted."""


class ReadOnlyRpcClient:
    """Minimal, strictly read-only RPC client enforcing a call limit and method whitelist."""

    ALLOWED_METHODS = frozenset({"eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_call"})

    def __init__(self, endpoint_url: str, max_calls: int = 400, timeout: float = 15.0) -> None:
        self._url = endpoint_url
        self._max_calls = max(1, max_calls)
        self._timeout = timeout
        self.call_count = 0
        self._id = 0

    def call(self, method: str, params: Sequence[Any]) -> Any:
        if method not in self.ALLOWED_METHODS:
            raise ValueError(f"RPC method {method!r} is not in the read-only whitelist")
        if self.call_count >= self._max_calls:
            raise RpcBudgetExceeded(
                f"RPC budget exhausted ({self.call_count}/{self._max_calls} calls sent)"
            )

        self.call_count += 1
        self._id += 1
        req_payload = {
            "jsonrpc": "2.0",
            "id": self._id,
            "method": method,
            "params": list(params),
        }
        body = json.dumps(req_payload).encode("utf-8")
        req = urllib.request.Request(
            self._url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "analyze-v2-skips/1.0"},
        )

        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8")
                res = json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                res = json.loads(err_body)
            except Exception:
                raise RuntimeError(f"HTTP {exc.code}: {err_body[:200]}") from exc
        except Exception as exc:
            raise RuntimeError(f"RPC transport error on {method}: {type(exc).__name__}") from exc

        if isinstance(res, dict) and "error" in res and res["error"] is not None:
            return {"ok": False, "error": res["error"]}
        if isinstance(res, dict) and "result" in res:
            return {"ok": True, "result": res["result"]}
        return {"ok": False, "error": f"Invalid JSON-RPC response: {res!r}"[:200]}


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    records: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def parse_order_sources(run_dirs: Sequence[Path]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Parses sent orders and quote blocks from run directories:
    Returns (sent_orders, order_id_to_quote_block).
    """
    sent_orders: List[Dict[str, Any]] = []
    order_quote_blocks: Dict[str, int] = {}

    for r_dir in run_dirs:
        p_orders = r_dir / "runner_orders.jsonl"
        p_sim = r_dir / "simulate.jsonl"

        # 1. Read quote_block from simulate.jsonl
        if p_sim.is_file():
            for rec in read_jsonl(p_sim):
                oid = rec.get("order_id")
                qb = rec.get("quote_block")
                if oid and qb is not None:
                    try:
                        order_quote_blocks[str(oid)] = int(qb)
                    except (ValueError, TypeError):
                        pass

        # 2. Read runner_orders.jsonl
        if p_orders.is_file():
            # First pass: map settled results per order_id in this run dir
            settled_results: Dict[str, str] = {}
            for rec in read_jsonl(p_orders):
                if rec.get("outcome") == "settled" and rec.get("order_id"):
                    settled_results[str(rec["order_id"])] = str(rec.get("result", ""))

            for rec in read_jsonl(p_orders):
                if rec.get("outcome") == "sent" and rec.get("tx_hash"):
                    oid = str(rec.get("order_id", ""))
                    sent_orders.append({
                        "order_id": oid,
                        "tx_hash": str(rec["tx_hash"]).lower(),
                        "nonce": rec.get("nonce"),
                        "run_dir": str(r_dir),
                        "settled_result": settled_results.get(oid),
                    })

    return sent_orders, order_quote_blocks


def load_ledger_entries(state_dir: Path) -> Dict[str, Dict[str, Any]]:
    """
    Loads order entries from state_dir (receipt_ledger_snapshot.json and/or receipt_ledger.jsonl).
    Returns mapping: order_id -> entry_dict.
    """
    entries: Dict[str, Dict[str, Any]] = {}
    snap_path = state_dir / "receipt_ledger_snapshot.json"
    log_path = state_dir / "receipt_ledger.jsonl"

    if snap_path.is_file():
        try:
            data = json.loads(snap_path.read_text(encoding="utf-8"))
            for oid, ent in (data.get("entries") or {}).items():
                entries[str(oid)] = ent
        except Exception as exc:
            logger.warning("Failed to load snapshot %s: %s", snap_path, exc)

    if log_path.is_file():
        try:
            for rec in read_jsonl(log_path):
                ev = rec.get("event")
                oid = str(rec.get("order_id", ""))
                if not oid:
                    continue
                if ev == "register":
                    entries.setdefault(oid, {"order_id": oid, "state": "reserved"})
                elif ev == "bind_tx":
                    ent = entries.setdefault(oid, {"order_id": oid})
                    ent["tx_hash"] = rec.get("tx_hash")
                    ent["nonce"] = rec.get("nonce")
                    ent["state"] = "submitted"
                elif ev == "settle":
                    ent = entries.setdefault(oid, {"order_id": oid})
                    ent["state"] = "settled"
                    ent["settlement"] = rec.get("settlement")
        except Exception as exc:
            logger.warning("Failed to parse log %s: %s", log_path, exc)

    return entries


def cross_check_order_with_ledger(
    order: Dict[str, Any], ledger_entries: Dict[str, Dict[str, Any]]
) -> Tuple[str, Optional[str]]:
    """
    Cross-checks sent order with ledger entry.
    Returns (status_str, ledger_result).
    """
    oid = order.get("order_id")
    if not oid or oid not in ledger_entries:
        return "NOT_IN_LEDGER", None

    lent = ledger_entries[oid]
    tx_hash = order.get("tx_hash", "").lower()
    ltx = str(lent.get("tx_hash", "")).lower()

    if ltx and ltx != tx_hash:
        return f"TX_HASH_MISMATCH(ledger={ltx})", None

    settlement = lent.get("settlement") or {}
    l_res = settlement.get("result")
    s_res = order.get("settled_result")
    if l_res and s_res and l_res != s_res:
        return f"RESULT_MISMATCH(ledger={l_res}, runner={s_res})", l_res

    return "OK", (l_res or s_res)


def compute_guard_deviation(
    guard: Dict[str, Any], observed: int
) -> Tuple[Optional[float], Optional[float], Optional[float], str]:
    """
    Computes guard relative deviation:
    - V2 reserves (kind 1): (observed - g) / g
    - V3/V4 sqrtPrice (kind 2, 3): relative price diff = (observed / g)^2 - 1
    Returns (rel_diff, price_rel_diff, abs_rel_diff, bucket_name).
    """
    if observed == UINT256_MAX:
        return None, None, None, "READ_FAILED"

    g = int(guard.get("lo", 0))
    if g <= 0:
        return 0.0, 0.0, 0.0, "<0.01%"

    kind = int(guard.get("kind", 1))
    obs_f = float(observed)
    g_f = float(g)

    if kind == 1:
        # V2 reserve relative deviation
        rel_diff = (obs_f - g_f) / g_f
        price_rel_diff = rel_diff
    else:
        # V3 / V4 sqrtPrice -> price relative deviation
        ratio = obs_f / g_f
        rel_diff = ratio - 1.0
        price_rel_diff = (ratio ** 2) - 1.0

    abs_diff = abs(price_rel_diff)

    if abs_diff < 0.0001:
        bucket = "<0.01%"
    elif abs_diff < 0.001:
        bucket = "0.01-0.1%"
    elif abs_diff < 0.01:
        bucket = "0.1-1%"
    else:
        bucket = ">1%"

    return rel_diff, price_rel_diff, abs_diff, bucket


def is_historical_state_unavailable(error: Any) -> bool:
    """Determines whether an eth_call error indicates historical state unavailability."""
    msg = ""
    if isinstance(error, dict):
        msg = f"{error.get('message', '')} {error.get('data', '')}".lower()
    else:
        msg = str(error).lower()
    indicators = (
        "historical state",
        "missing trie node",
        "header not found",
        "unknown block",
        "state at block",
        "state is not available",
        "state not available",
        "archive",
        "pruned",
        "height not found",
    )
    return any(ind in msg for ind in indicators)


def classify_unguarded_call(call_resp: Dict[str, Any]) -> Tuple[str, str]:
    """
    Classifies the outcome of unguarded executeArb eth_call on blockNumber - 1.
    Returns (class_name, reason).
    """
    if call_resp.get("ok"):
        return OK_PROFIT, "eth_call succeeded"

    err = call_resp.get("error")
    if is_historical_state_unavailable(err):
        err_str = err.get("message") if isinstance(err, dict) else str(err)
        return HISTORICAL_STATE_UNAVAILABLE, str(err_str)[:200]

    err_text = ""
    if isinstance(err, dict):
        err_text = f"{err.get('message', '')} {err.get('data', '')}"
    else:
        err_text = str(err)

    cls, reason = classify_rpc_error(err)
    if cls == REVERT_OTHER:
        if "INSUFFICIENT_QUOTE_FOR_REPAY" in err_text:
            return REVERT_NO_EDGE, err_text[:200]
        if "INSUFFICIENT_PROFIT" in err_text:
            return REVERT_MIN_PROFIT, err_text[:200]
        if "BLOCK_TOO_HIGH" in err_text:
            return REVERT_MAX_BLOCK, err_text[:200]
        if "EXPIRED" in err_text:
            return REVERT_DEADLINE, err_text[:200]

    if cls == REVERT_OTHER and "EXPIRED" in reason:
        cls = REVERT_DEADLINE
    return cls, reason[:200]


def percentile(values: Sequence[float], p: float) -> Optional[float]:
    """Computes p-th percentile (0 <= p <= 100) using linear interpolation."""
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return s[int(k)]
    d0 = s[int(f)] * (c - k)
    d1 = s[int(c)] * (k - f)
    return d0 + d1


def generate_summary_md(
    records: List[Dict[str, Any]], redactor: SecretRedactor
) -> str:
    """Generates the Markdown summary report from analyzed skips."""
    n_total = len(records)
    is_degenerate = n_total < 20
    status_label = f"DEGENERATE (n = {n_total} < 20)" if is_degenerate else f"NORMAL (n = {n_total})"

    # Deviation percentile statistics (using abs_rel_diff where available)
    valid_diffs = [
        r["abs_rel_diff"] for r in records if r.get("abs_rel_diff") is not None
    ]
    p10_diff = percentile(valid_diffs, 10.0)
    p50_diff = percentile(valid_diffs, 50.0)
    p90_diff = percentile(valid_diffs, 90.0)

    # Delay statistics
    valid_delays = [
        r["block_delay"] for r in records if r.get("block_delay") is not None
    ]
    p10_delay = percentile(valid_delays, 10.0)
    p50_delay = percentile(valid_delays, 50.0)
    p90_delay = percentile(valid_delays, 90.0)

    # Cross tabulation: Bucket -> Sim outcome count
    matrix: Dict[str, Dict[str, int]] = {
        b: {
            "total": 0,
            OK_PROFIT: 0,
            REVERT_MIN_PROFIT: 0,
            REVERT_NO_EDGE: 0,
            HISTORICAL_STATE_UNAVAILABLE: 0,
            "OTHER": 0,
        }
        for b in BUCKETS
    }
    unbucketed_count = 0

    for r in records:
        b = r.get("rel_diff_bucket")
        sim_cls = r.get("unguarded_sim_class", "")
        if b in matrix:
            matrix[b]["total"] += 1
            if sim_cls == OK_PROFIT:
                matrix[b][OK_PROFIT] += 1
            elif sim_cls == REVERT_MIN_PROFIT:
                matrix[b][REVERT_MIN_PROFIT] += 1
            elif sim_cls == REVERT_NO_EDGE:
                matrix[b][REVERT_NO_EDGE] += 1
            elif sim_cls == HISTORICAL_STATE_UNAVAILABLE:
                matrix[b][HISTORICAL_STATE_UNAVAILABLE] += 1
            else:
                matrix[b]["OTHER"] += 1
        else:
            unbucketed_count += 1

    total_ok = sum(m[OK_PROFIT] for m in matrix.values())
    total_min_profit = sum(m[REVERT_MIN_PROFIT] for m in matrix.values())
    total_no_edge = sum(m[REVERT_NO_EDGE] for m in matrix.values())
    total_hist_unavail = sum(m[HISTORICAL_STATE_UNAVAILABLE] for m in matrix.values())
    total_other = sum(m["OTHER"] for m in matrix.values())
    total_in_buckets = sum(m["total"] for m in matrix.values())

    ok_pct_overall = (total_ok / total_in_buckets * 100.0) if total_in_buckets > 0 else 0.0
    depleted_count = total_min_profit + total_no_edge
    depleted_pct_overall = (depleted_count / total_in_buckets * 100.0) if total_in_buckets > 0 else 0.0

    lines: List[str] = [
        "# ArbExecutorV2 空操作 (ArbSkipped) 事后分析报告",
        "",
        f"- **分析状态**: {status_label}",
        f"- **总空操作交易数**: {n_total}",
        f"- **有效偏差样本数**: {len(valid_diffs)}",
        "",
        "## 1. 守卫偏差分布",
        "",
    ]

    if valid_diffs:
        lines.extend([
            f"- **p10**: {p10_diff * 100.0:.4f}%",
            f"- **p50 (中位数)**: {p50_diff * 100.0:.4f}%",
            f"- **p90**: {p90_diff * 100.0:.4f}%",
        ])
    else:
        lines.append("- 无有效数值偏差数据")

    lines.extend([
        "",
        "## 2. 偏差分档与历史状态模拟交叉表 (blockNumber - 1 无守卫)",
        "",
        "| 偏差分档 | 总数 | OK_PROFIT (可获利) | REVERT_MIN_PROFIT | REVERT_NO_EDGE | HIST_STATE_UNAVAIL | 其它 | OK_PROFIT 比例 |",
        "|---|---|---|---|---|---|---|---|",
    ])

    for b in BUCKETS:
        m = matrix[b]
        tot = m["total"]
        ok = m[OK_PROFIT]
        min_p = m[REVERT_MIN_PROFIT]
        no_e = m[REVERT_NO_EDGE]
        hist_u = m[HISTORICAL_STATE_UNAVAILABLE]
        oth = m["OTHER"]
        pct = (ok / tot * 100.0) if tot > 0 else 0.0
        lines.append(
            f"| {b} | {tot} | {ok} | {min_p} | {no_e} | {hist_u} | {oth} | {pct:.1f}% |"
        )

    lines.append(
        f"| **合计** | **{total_in_buckets}** | **{total_ok}** | **{total_min_profit}** | **{total_no_edge}** | **{total_hist_unavail}** | **{total_other}** | **{ok_pct_overall:.1f}%** |"
    )

    if unbucketed_count > 0:
        lines.append(f"\n*(注：另有 {unbucketed_count} 笔因读池失败未能进入标准分档)*")

    lines.extend([
        "",
        "## 3. 落块距离分布 (上链块 − 报价块)",
        "",
    ])

    if valid_delays:
        lines.extend([
            f"- **有效记录数**: {len(valid_delays)}",
            f"- **p10**: {p10_delay:.1f} 块",
            f"- **p50 (中位数)**: {p50_delay:.1f} 块",
            f"- **p90**: {p90_delay:.1f} 块",
            f"- **Min / Max**: {min(valid_delays)} / {max(valid_delays)} 块",
        ])
    else:
        lines.append("- 无有效落块距离数据 (缺少 quote_block 记录)")

    # Conclusion sentences synthesized by variables
    conclusion = (
        f"在已分析的 {total_in_buckets} 笔分档样本中，共有 {total_ok} 笔（{ok_pct_overall:.1f}%）"
        f"在 blockNumber - 1 上去掉守卫后仍为 OK_PROFIT，表明属于池子轻微变动但套利利润仍存的情况（放宽守卫区间可成交）；"
        f"共有 {depleted_count} 笔（{depleted_pct_overall:.1f}%）模拟回滚为 REVERT_MIN_PROFIT 或 REVERT_NO_EDGE，"
        f"表明套利空间已被他人吃掉或价差自然消失。"
    )
    if total_hist_unavail > 0:
        conclusion += f" 另外有 {total_hist_unavail} 笔节点未能提供历史状态 (HISTORICAL_STATE_UNAVAILABLE)。"
    if is_degenerate:
        conclusion += f" 需要注意：当前样本数 n = {n_total} < 20 处于 DEGENERATE 状态，统计结论需在后续积累更多样本后进一步确认。"

    lines.extend([
        "",
        "## 4. 分析结论",
        "",
        f"> {conclusion}",
        "",
    ])

    return redactor.redact("\n".join(lines))


def analyze_skips(
    run_dirs: Sequence[Path],
    state_dir: Path,
    secrets_file: Optional[Path],
    out_dir: Path,
    max_rpc: int = 400,
    rpc_client_override: Optional[ReadOnlyRpcClient] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Main analysis pipeline:
    1. Discovers sent orders from run_dirs and cross-checks with ledger in state_dir.
    2. Queries read-only RPC for tx input, receipt, ArbSkipped logs.
    3. Re-encodes executeArb without guards and simulates via eth_call at blockNumber - 1.
    4. Writes skips.jsonl and summary.md into out_dir.
    """
    redactor = SecretRedactor()

    # Track secrets from secrets_file
    if secrets_file is not None and secrets_file.is_file():
        try:
            for line in secrets_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    _, v = line.split("=", 1)
                    val = v.strip().strip("'").strip('"')
                    redactor.add(val)
        except Exception:
            pass

    # Load provider config
    provider_cfg: Optional[ProviderConfig] = None
    if rpc_client_override is None:
        provider_cfg = load_provider_config(secrets_file)
        redactor.add(provider_cfg.http_url)
        client = ReadOnlyRpcClient(provider_cfg.http_url, max_calls=max_rpc)
    else:
        client = rpc_client_override

    # Discover orders and ledger
    sent_orders, quote_blocks = parse_order_sources(run_dirs)
    ledger_entries = load_ledger_entries(state_dir)

    skips_records: List[Dict[str, Any]] = []

    for order in sent_orders:
        oid = order["order_id"]
        tx_hash = order["tx_hash"]
        cc_status, ledger_result = cross_check_order_with_ledger(order, ledger_entries)

        try:
            # 1. Fetch transaction input
            tx_resp = client.call("eth_getTransactionByHash", [tx_hash])
            if not tx_resp.get("ok") or not tx_resp.get("result"):
                logger.warning("Failed to fetch tx %s", tx_hash)
                continue
            tx_data = tx_resp["result"]
            tx_input = tx_data.get("input") or ""
            signer_addr = tx_data.get("from") or ""
            v2_contract = tx_data.get("to") or ""

            # 2. Fetch receipt
            rcpt_resp = client.call("eth_getTransactionReceipt", [tx_hash])
            if not rcpt_resp.get("ok") or not rcpt_resp.get("result"):
                logger.warning("Failed to fetch receipt for %s", tx_hash)
                continue
            rcpt_data = rcpt_resp["result"]

            raw_block = rcpt_data.get("blockNumber")
            mined_block = int(raw_block, 16) if isinstance(raw_block, str) and raw_block.startswith("0x") else int(raw_block or 0)
            raw_tx_idx = rcpt_data.get("transactionIndex")
            tx_idx = int(raw_tx_idx, 16) if isinstance(raw_tx_idx, str) and raw_tx_idx.startswith("0x") else int(raw_tx_idx or 0)

            # Parse ArbSkipped event from logs
            logs = tuple(rcpt_data.get("logs") or ())
            skipped_events = parse_arb_skipped(logs)
            if not skipped_events:
                # Not an ArbSkipped transaction
                continue

            # Decode executeArbGuarded calldata
            try:
                decoded_plan = decode_execute_arb_guarded_calldata(tx_input)
            except Exception as dec_exc:
                logger.warning("Failed to decode calldata for %s: %s", tx_hash, dec_exc)
                continue

            guards = decoded_plan.get("guards", [])
            skip_ev = skipped_events[0]
            guard_idx = int(skip_ev["guardIndex"])
            observed = int(skip_ev["observed"])

            guard = guards[guard_idx] if guard_idx < len(guards) else {}
            rel_diff, price_rel_diff, abs_diff, bucket = compute_guard_deviation(guard, observed)

            # Re-encode unguarded executeArb calldata
            leg_a_hex = decoded_plan["legA"]
            leg_b_hex = decoded_plan["legB"]
            leg_a_bytes = bytes.fromhex(leg_a_hex[2:] if leg_a_hex.startswith("0x") else leg_a_hex)
            leg_b_bytes = bytes.fromhex(leg_b_hex[2:] if leg_b_hex.startswith("0x") else leg_b_hex)

            unguarded_calldata = encode_execute_arb(
                leg_a_bytes=leg_a_bytes,
                leg_b_bytes=leg_b_bytes,
                token_quote=decoded_plan["tokenQuote"],
                token_base=decoded_plan["tokenBase"],
                direction=int(decoded_plan["direction"]),
                amount_in=int(decoded_plan["amountIn"]),
                min_profit=int(decoded_plan["minProfit"]),
                deadline=int(decoded_plan["deadline"]),
                max_block_number=int(decoded_plan["maxBlockNumber"]),
            )

            # Simulate unguarded call on mined_block - 1
            sim_block = mined_block - 1
            sim_block_hex = hex(sim_block)
            eth_call_tx = {
                "from": signer_addr,
                "to": v2_contract,
                "data": unguarded_calldata,
            }

            call_resp = client.call("eth_call", [eth_call_tx, sim_block_hex])
            sim_cls, sim_reason = classify_unguarded_call(call_resp)

            quote_block = quote_blocks.get(oid)
            block_delay = (mined_block - quote_block) if (quote_block is not None and mined_block > 0) else None

            item = {
                "order_id": oid,
                "tx_hash": tx_hash,
                "mined_block": mined_block,
                "tx_index": tx_idx,
                "quote_block": quote_block,
                "block_delay": block_delay,
                "guard_index": guard_idx,
                "guard_kind": guard.get("kind"),
                "guard_target": guard.get("target"),
                "guard_lo": guard.get("lo"),
                "guard_hi": guard.get("hi"),
                "observed": observed,
                "rel_diff": rel_diff,
                "price_rel_diff": price_rel_diff,
                "abs_rel_diff": abs_diff,
                "rel_diff_bucket": bucket,
                "sim_block": sim_block,
                "unguarded_sim_class": sim_cls,
                "unguarded_sim_reason": sim_reason,
                "settled_result": ledger_result or order.get("settled_result"),
                "ledger_cross_check": cc_status,
            }
            skips_records.append(item)

        except RpcBudgetExceeded:
            logger.warning("Stopping skip analysis: RPC budget exceeded (%d calls)", client.call_count)
            break
        except Exception as exc:
            logger.error("Error analyzing tx %s: %s", tx_hash, exc)

    # Write output
    out_dir.mkdir(parents=True, exist_ok=True)
    skips_path = out_dir / "skips.jsonl"
    with open(skips_path, "w", encoding="utf-8") as f:
        for rec in skips_records:
            line = json.dumps(rec, ensure_ascii=False)
            f.write(redactor.redact(line) + "\n")

    summary_content = generate_summary_md(skips_records, redactor)
    summary_path = out_dir / "summary.md"
    summary_path.write_text(summary_content, encoding="utf-8")

    return skips_records, summary_content


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze ArbExecutorV2 ArbSkipped transactions post-hoc.",
        prog="python3 -m tools.live.analyze_v2_skips",
    )
    parser.add_argument(
        "--run-dirs",
        nargs="+",
        required=True,
        help="One or more run directories containing runner_orders.jsonl and simulate.jsonl.",
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        help="State directory containing receipt ledger files.",
    )
    parser.add_argument(
        "--secrets-file",
        required=True,
        help="Path to dotenv-style secrets file containing RPC URL.",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Output directory to write skips.jsonl and summary.md.",
    )
    parser.add_argument(
        "--max-rpc",
        type=int,
        default=400,
        help="Maximum number of read-only RPC calls allowed (default: 400).",
    )

    args = parser.parse_args(argv)

    run_dirs = [Path(d).resolve() for d in args.run_dirs]
    state_dir = Path(args.state_dir).resolve()
    secrets_file = Path(args.secrets_file).resolve()
    out_dir = Path(args.out).resolve()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    try:
        skips, summary = analyze_skips(
            run_dirs=run_dirs,
            state_dir=state_dir,
            secrets_file=secrets_file,
            out_dir=out_dir,
            max_rpc=args.max_rpc,
        )
        print(f"Analysis complete: {len(skips)} ArbSkipped transactions processed.")
        print(f"Output written to {out_dir}")
        return 0
    except Exception as exc:
        print(f"Fatal error during analysis: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
