#!/usr/bin/env python3
"""
tools/exec0_verify_replay.py

Pre-live, read-only verification tooling to replay 60 verified historical arbitrage
records against the ArbExecutorV1 smart contract using eth_call and state overrides.
Never deploys, signs, or broadcasts transactions.
"""

import argparse
import datetime
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.exec_verify_candidates import (  # noqa: E402
    BudgetedRpcClient,
    BudgetExhaustedError,
    decode_revert_data,
    TARGET_OVERRIDE_ADDR as TARGET_ADDR,
)
from tools.alchemy_audit_client import AlchemyAuditClient
from tools.radar_full_scanner import encode_v4_pool_key_bytes
from tools.exec_verify_v4 import encode_v2_leg, resolve_v2_leg_fee_bps
from tools.v2_quote_adapter import load_v2_fee_table

try:
    from tools.alchemy_audit_client import CU_WEIGHTS
except ImportError:
    CU_WEIGHTS = {"eth_call": 26, "eth_estimateGas": 26}

# Fixed placeholder address for simulated owner in read-only state override
OWNER_ADDR = "0x00000000000000000000000000000000000000a1"


def resolve_leg(pool_id: str, pool_registry: Dict[str, Any], fee_table: Dict[str, Any]) -> Dict[str, Any]:
    """
    Mirrors r15_execchk_driver.py::resolve_leg byte-for-byte.
    """
    pool_id_norm = str(pool_id).lower()
    pools = pool_registry.get("pools", {})
    meta = pools.get(pool_id_norm)
    if not meta:
        return {"status": "NOT_IN_REGISTRY", "leg_bytes": None, "kind": None,
                "reason": f"pool {pool_id_norm} absent from pool_registry"}

    if bool(meta.get("is_v4")):
        required = ["token0", "token1", "fee", "tickSpacing", "hooks"]
        missing = [f for f in required if f not in meta]
        if missing:
            return {"status": "MISSING_V4_FIELDS", "leg_bytes": None, "kind": "v4",
                     "reason": f"missing fields {missing}"}
        return {
            "status": "RESOLVED", "kind": "v4", "leg_bytes": encode_v4_pool_key_bytes(meta),
            "factory": meta.get("factory"), "fee_bps": None, "venue": meta.get("venue"),
        }

    if meta.get("is_v3") is False:
        factory = meta.get("factory")
        fee_bps, fee_status, fee_reason = resolve_v2_leg_fee_bps(factory, fee_table=fee_table)
        if fee_status != "OK":
            return {"status": "FEE_UNKNOWN", "leg_bytes": None, "kind": "v2",
                     "factory": str(factory).lower() if factory else None, "reason": fee_reason}
        return {
            "status": "RESOLVED", "kind": "v2", "leg_bytes": encode_v2_leg(pool_id_norm, fee_bps),
            "factory": str(factory).lower(), "fee_bps": fee_bps, "venue": meta.get("venue"),
        }

    return {
        "status": "RESOLVED", "kind": "v3",
        "leg_bytes": bytes.fromhex(pool_id_norm.replace("0x", "").zfill(40)[-40:]),
        "factory": meta.get("factory"), "fee_bps": None, "venue": meta.get("venue"),
    }


def get_arb_executor_v1_runtime_bytecode(solc_bin: str) -> str:
    cmd = [solc_bin, "--via-ir", "--optimize", "--bin-runtime", "contracts/ArbExecutorV1.sol"]
    out = subprocess.check_output(cmd, stderr=subprocess.PIPE).decode("utf-8")
    marker = "ArbExecutorV1 =======\nBinary of the runtime part:\n"
    if marker not in out:
        raise RuntimeError("Failed to locate ArbExecutorV1 runtime bytecode in solc output")
    return "0x" + out.split(marker)[1].split("\n")[0].strip()


def slot_hex(n: int) -> str:
    return "0x" + n.to_bytes(32, "big").hex()


def owner_slot0_value(owner_addr: str) -> str:
    # paused defaults to False (0) at offset 20; owner occupies the low 20 bytes (offset 0).
    return "0x" + owner_addr.lower().replace("0x", "").zfill(64)


def encode_execute_arb(
    leg_a_bytes: bytes,
    leg_b_bytes: bytes,
    token_quote: str,
    token_base: str,
    direction: int,
    amount_in: int,
    min_profit: int,
    deadline: int,
    max_block_number: int,
) -> str:
    """
    ABI-encodes executeArb((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256))
    Selector: 0x5e24f239 (confirmed via keccak256 of the signature AND by grepping the real
    compiled runtime bytecode for this exact 4-byte value -- both independently agree).

    executeArb takes a SINGLE struct (ArbPlan) parameter. Since the struct contains two
    dynamic `bytes` members, the struct itself is a dynamic type, so per the ABI spec the
    top-level call has exactly one head word (the offset to the tuple's own encoding,
    always 0x20 since there is only one parameter), followed by the tuple's own encoding:
    a 9-word head (one word per struct member, in declaration order) followed by a tail
    carrying the two dynamic `bytes` payloads at the offsets given in the head.
    """
    selector = "0x5e24f239"
    NUM_MEMBERS = 9
    tuple_head_size = NUM_MEMBERS * 32

    def encode_dynamic_bytes(b: bytes) -> bytes:
        pad_len = ((len(b) + 31) // 32) * 32
        return len(b).to_bytes(32, "big") + b.ljust(pad_len, b"\x00")

    leg_a_encoded = encode_dynamic_bytes(leg_a_bytes)
    leg_b_encoded = encode_dynamic_bytes(leg_b_bytes)
    offset_leg_a = tuple_head_size
    offset_leg_b = tuple_head_size + len(leg_a_encoded)

    def addr_word(a: str) -> bytes:
        return bytes.fromhex(a.lower().replace("0x", "").zfill(64))

    def uint_word(n: int) -> bytes:
        return int(n).to_bytes(32, "big")

    tuple_head = (
        uint_word(offset_leg_a) + uint_word(offset_leg_b)
        + addr_word(token_quote) + addr_word(token_base)
        + uint_word(direction) + uint_word(amount_in) + uint_word(min_profit)
        + uint_word(deadline) + uint_word(max_block_number)
    )
    tuple_tail = leg_a_encoded + leg_b_encoded
    top_level = uint_word(0x20) + tuple_head + tuple_tail
    return selector + top_level.hex()


def compute_percentiles(values: List[int]) -> Dict[str, Any]:
    if not values:
        return {
            "n_samples": 0,
            "min": None,
            "p10": None,
            "p50": None,
            "p90": None,
            "max": None,
            "is_degenerate": True,
        }
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    is_deg = n < 3

    def get_p(p: float) -> int:
        if n == 1:
            return sorted_vals[0]
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_vals[int(k)]
        d0 = sorted_vals[int(f)] * (c - k)
        d1 = sorted_vals[int(c)] * (k - f)
        return int(round(d0 + d1))

    return {
        "n_samples": n,
        "min": sorted_vals[0],
        "p10": get_p(0.10),
        "p50": get_p(0.50),
        "p90": get_p(0.90),
        "max": sorted_vals[-1],
        "is_degenerate": is_deg,
    }


def main():
    parser = argparse.ArgumentParser(description="Replay 60 historical arbitrage samples against ArbExecutorV1.")
    parser.add_argument(
        "--execchk-file",
        type=Path,
        default=Path.home() / "r14_artifacts" / "execchk_r15" / "EXECCHK_R15.json",
        help="Path to EXECCHK_R15.json",
    )
    parser.add_argument(
        "--pool-registry-file",
        type=Path,
        default=Path.home() / "r14_artifacts" / "v4key2" / "pool_registry_with_v4keys.json",
        help="Path to pool registry JSON",
    )
    parser.add_argument(
        "--solc-bin",
        type=str,
        default=os.environ.get("SOLC_BIN", "solc"),
        help="Path to solc compiler binary",
    )
    parser.add_argument("--max-calls", type=int, default=400, help="Maximum calls allowed for BudgetedRpcClient")
    parser.add_argument("--cu-budget", type=int, default=40000, help="Compute Unit (CU) hard stop budget")
    parser.add_argument(
        "--cu-ledger-file",
        type=Path,
        default=Path.home() / "r14_artifacts" / "exec0" / "cu_ledger.jsonl",
        help="Path to append per-RPC CU ledger",
    )
    parser.add_argument(
        "--rpc-audit-file",
        type=str,
        default=None,
        help="Accepted for interface consistency (AlchemyAuditClient log path is fixed internally)",
    )
    parser.add_argument(
        "--tax-probe-cache-file",
        type=str,
        default=None,
        help="Accepted for interface consistency (tax probe cache is not used here)",
    )
    parser.add_argument("--out", type=Path, required=True, help="Output JSON report file")
    parser.add_argument(
        "--quick-success-only",
        action="store_true",
        default=False,
        help=(
            "Default OFF (full behavior unchanged for comparability with prior runs). When set, "
            "skips the low_bound/high_bound deviation-classification probes and the gas_estimate "
            "call for every record, doing ONLY the zero_floor success/revert check. Reduces CU cost "
            "from ~223 calls (~5,798 CU) to 60 calls (~1,560 CU), for rounds where only a binary "
            "'did N/60 still succeed' regression check is needed and the full deviation-bound "
            "classification was already established in a prior round."
        ),
    )

    args = parser.parse_args()

    if args.rpc_audit_file is not None:
        print("--rpc-audit-file is accepted for interface consistency but AlchemyAuditClient's own audit log path is fixed by that class and not redirected here")

    if args.tax_probe_cache_file is not None:
        print("--tax-probe-cache-file is accepted for interface consistency but transfer-tax probing was already done in TAX_PROBE_R15.json and is not performed here")

    # Load inputs
    with open(args.execchk_file, "r", encoding="utf-8") as f:
        execchk_data = json.load(f)

    with open(args.pool_registry_file, "r", encoding="utf-8") as f:
        pool_registry = json.load(f)

    fee_table = load_v2_fee_table()

    # Compile ArbExecutorV1 runtime bytecode
    bytecode = get_arb_executor_v1_runtime_bytecode(args.solc_bin)
    bytecode_len_bytes = len(bytecode.replace("0x", "")) // 2

    # Filter records: source == "A" and verification_status == "VERIFIED"
    all_raw_records = execchk_data.get("records", [])
    records_to_replay = [
        r for r in all_raw_records
        if r.get("source") == "A" and r.get("verification_status") == "VERIFIED"
    ]

    # Set up RPC client and state override
    base_client = AlchemyAuditClient()
    rpc_client = BudgetedRpcClient(base_client, max_calls=args.max_calls)

    state_override = {
        TARGET_ADDR: {
            "code": bytecode,
            "stateDiff": {
                slot_hex(0): owner_slot0_value(OWNER_ADDR),
                slot_hex(1): slot_hex(1),  # _locked = _NOT_ENTERED = 1
            },
        }
    }

    # Ensure cu ledger directory exists
    args.cu_ledger_file.parent.mkdir(parents=True, exist_ok=True)
    if args.out.parent:
        args.out.parent.mkdir(parents=True, exist_ok=True)

    cumulative_cu = 0
    cu_budget_exhausted = False

    def execute_rpc(
        method: str,
        params: list,
        episode_id: str,
        probe: str,
    ) -> Dict[str, Any]:
        nonlocal cumulative_cu, cu_budget_exhausted
        cu_cost = CU_WEIGHTS.get(method, 26)
        if cumulative_cu + cu_cost > args.cu_budget:
            cu_budget_exhausted = True
            raise BudgetExhaustedError(
                f"CU budget would exceed limit: {cumulative_cu} + {cu_cost} > {args.cu_budget}"
            )

        rpc_client.set_category(f"exec0_{probe}")
        res = rpc_client.call_raw(method, params)

        cumulative_cu += cu_cost
        ledger_entry = {
            "ts": time.time(),
            "method": method,
            "cu_cost": cu_cost,
            "cumulative_cu": cumulative_cu,
            "record_episode_id": episode_id,
            "probe": probe,
        }
        with open(args.cu_ledger_file, "a", encoding="utf-8") as lf:
            lf.write(json.dumps(ledger_entry) + "\n")

        return res

    results: List[Dict[str, Any]] = []

    # Replay loop
    for rec in records_to_replay:
        if cu_budget_exhausted:
            break

        ep_id = rec.get("episode_id", "unknown")
        pool_a = rec.get("pool_a")
        pool_b = rec.get("pool_b")
        notes: List[str] = []

        leg_a = resolve_leg(pool_a, pool_registry, fee_table)
        leg_b = resolve_leg(pool_b, pool_registry, fee_table)

        if leg_a["status"] != "RESOLVED" or leg_b["status"] != "RESOLVED":
            notes.append(f"Leg resolution failure: legA={leg_a['status']} legB={leg_b['status']}")
            results.append({
                "episode_id": ep_id,
                "pair": rec.get("pair"),
                "pool_a": pool_a,
                "pool_b": pool_b,
                "venue_a": rec.get("venue_a"),
                "venue_b": rec.get("venue_b"),
                "direction": rec.get("direction"),
                "open_block": rec.get("open_block"),
                "block_hash": rec.get("block_hash"),
                "tok_quote": rec.get("tok_quote"),
                "tok_base": rec.get("tok_base"),
                "quote_decimals": rec.get("quote_decimals"),
                "quote_type": rec.get("quote_type"),
                "amount_in_raw": rec.get("amount_in_raw"),
                "exec_net_usdg": rec.get("exec_net_usdg"),
                "sim_success_at_zero_floor": False,
                "deviation_bound": "RESOLUTION_FAILED",
                "gas_used_estimate": None,
                "probes": {},
                "notes": notes,
            })
            continue

        raw_amt_in = rec.get("amount_in_raw")
        if isinstance(raw_amt_in, str) and raw_amt_in.startswith("0x"):
            amount_in_int = int(raw_amt_in, 16)
        else:
            amount_in_int = int(raw_amt_in)

        tok_quote = rec.get("tok_quote")
        tok_base = rec.get("tok_base")
        direction = int(rec.get("direction", 0))
        quote_type = rec.get("quote_type")
        quote_decimals = int(rec.get("quote_decimals", 18))
        exec_net_usdg = float(rec.get("exec_net_usdg", 0.0))
        block_ref = {"blockHash": rec.get("block_hash")}

        # Infinite deadline & maxBlockNumber for historical replay
        deadline = (1 << 256) - 1
        max_block_number = (1 << 256) - 1

        rec_probes: Dict[str, Any] = {}
        sim_success_at_zero = False
        deviation_bound = "UNKNOWN"
        gas_used: Optional[int] = None

        try:
            if quote_type in ("USDG", "USDC"):
                usd_derived_raw = round(exec_net_usdg * (10 ** quote_decimals))
                low_raw = max(0, math.floor(0.995 * usd_derived_raw))
                high_raw = max(1, math.ceil(1.005 * usd_derived_raw))

                # (a) minProfit = 0
                calldata_zero = encode_execute_arb(
                    leg_a["leg_bytes"], leg_b["leg_bytes"], tok_quote, tok_base,
                    direction, amount_in_int, 0, deadline, max_block_number
                )
                tx_zero = {"from": OWNER_ADDR, "to": TARGET_ADDR, "data": calldata_zero}
                res_zero = execute_rpc("eth_call", [tx_zero, block_ref, state_override], ep_id, "zero_floor")
                if res_zero.get("ok"):
                    sim_success_at_zero = True
                    rec_probes["zero_floor"] = {"ok": True, "result": res_zero.get("result")}
                else:
                    raw_rev, dec_rev = decode_revert_data(res_zero.get("error"))
                    rec_probes["zero_floor"] = {
                        "ok": False,
                        "error": res_zero.get("error"),
                        "revert_raw": raw_rev,
                        "revert_decoded": dec_rev,
                    }

                if args.quick_success_only:
                    deviation_bound = (
                        "NOT_CLASSIFIED_QUICK_SUCCESS_ONLY_MODE" if sim_success_at_zero
                        else "REVERTED_AT_ZERO_FLOOR"
                    )
                else:
                    # (b) minProfit = floor(0.995 * raw)
                    calldata_low = encode_execute_arb(
                        leg_a["leg_bytes"], leg_b["leg_bytes"], tok_quote, tok_base,
                        direction, amount_in_int, low_raw, deadline, max_block_number
                    )
                    tx_low = {"from": OWNER_ADDR, "to": TARGET_ADDR, "data": calldata_low}
                    res_low = execute_rpc("eth_call", [tx_low, block_ref, state_override], ep_id, "low_bound")
                    low_ok = res_low.get("ok", False)
                    if low_ok:
                        rec_probes["low_bound"] = {"ok": True, "result": res_low.get("result")}
                    else:
                        raw_rev, dec_rev = decode_revert_data(res_low.get("error"))
                        rec_probes["low_bound"] = {
                            "ok": False,
                            "error": res_low.get("error"),
                            "revert_raw": raw_rev,
                            "revert_decoded": dec_rev,
                        }

                    # (c) minProfit = ceil(1.005 * raw)
                    calldata_high = encode_execute_arb(
                        leg_a["leg_bytes"], leg_b["leg_bytes"], tok_quote, tok_base,
                        direction, amount_in_int, high_raw, deadline, max_block_number
                    )
                    tx_high = {"from": OWNER_ADDR, "to": TARGET_ADDR, "data": calldata_high}
                    res_high = execute_rpc("eth_call", [tx_high, block_ref, state_override], ep_id, "high_bound")
                    high_ok = res_high.get("ok", False)
                    if high_ok:
                        rec_probes["high_bound"] = {"ok": True, "result": res_high.get("result")}
                    else:
                        raw_rev, dec_rev = decode_revert_data(res_high.get("error"))
                        rec_probes["high_bound"] = {
                            "ok": False,
                            "error": res_high.get("error"),
                            "revert_raw": raw_rev,
                            "revert_decoded": dec_rev,
                        }

                    # Determine deviation bound
                    if not sim_success_at_zero:
                        deviation_bound = "REVERTED_AT_ZERO_FLOOR"
                    elif low_ok and not high_ok:
                        deviation_bound = "[-0.5%, +0.5%]"
                    elif not low_ok and not high_ok:
                        deviation_bound = "< -0.5%"
                    elif low_ok and high_ok:
                        deviation_bound = "> +0.5%"
                    else:
                        deviation_bound = "ANOMALOUS"

                    # Gas estimation if minProfit=0 succeeded
                    if sim_success_at_zero:
                        res_gas = execute_rpc("eth_estimateGas", [tx_zero, block_ref, state_override], ep_id, "gas_estimate")
                        if res_gas.get("ok"):
                            gas_res = res_gas.get("result")
                            gas_used = int(gas_res, 16) if isinstance(gas_res, str) else int(gas_res)
                            rec_probes["gas_estimate"] = {"ok": True, "gas_used": gas_used}
                        else:
                            raw_rev, dec_rev = decode_revert_data(res_gas.get("error"))
                            rec_probes["gas_estimate"] = {
                                "ok": False,
                                "error": res_gas.get("error"),
                                "revert_raw": raw_rev,
                                "revert_decoded": dec_rev,
                            }

            elif quote_type == "WETH":
                deviation_bound = "UNKNOWN_NO_HISTORICAL_ETH_PRICE"

                # (a) minProfit = 0
                calldata_zero = encode_execute_arb(
                    leg_a["leg_bytes"], leg_b["leg_bytes"], tok_quote, tok_base,
                    direction, amount_in_int, 0, deadline, max_block_number
                )
                tx_zero = {"from": OWNER_ADDR, "to": TARGET_ADDR, "data": calldata_zero}
                res_zero = execute_rpc("eth_call", [tx_zero, block_ref, state_override], ep_id, "weth_zero_floor")
                if res_zero.get("ok"):
                    sim_success_at_zero = True
                    rec_probes["weth_zero_floor"] = {"ok": True, "result": res_zero.get("result")}
                else:
                    raw_rev, dec_rev = decode_revert_data(res_zero.get("error"))
                    rec_probes["weth_zero_floor"] = {
                        "ok": False,
                        "error": res_zero.get("error"),
                        "revert_raw": raw_rev,
                        "revert_decoded": dec_rev,
                    }

                if not args.quick_success_only:
                    # (b) minProfit = amount_in (high revert sanity probe)
                    calldata_high = encode_execute_arb(
                        leg_a["leg_bytes"], leg_b["leg_bytes"], tok_quote, tok_base,
                        direction, amount_in_int, amount_in_int, deadline, max_block_number
                    )
                    tx_high = {"from": OWNER_ADDR, "to": TARGET_ADDR, "data": calldata_high}
                    res_high = execute_rpc("eth_call", [tx_high, block_ref, state_override], ep_id, "weth_high_revert_sanity")
                    if res_high.get("ok"):
                        rec_probes["weth_high_revert_sanity"] = {"ok": True, "result": res_high.get("result")}
                    else:
                        raw_rev, dec_rev = decode_revert_data(res_high.get("error"))
                        rec_probes["weth_high_revert_sanity"] = {
                            "ok": False,
                            "error": res_high.get("error"),
                            "revert_raw": raw_rev,
                            "revert_decoded": dec_rev,
                        }

                    # Gas estimate if zero_floor succeeded
                    if sim_success_at_zero:
                        res_gas = execute_rpc("eth_estimateGas", [tx_zero, block_ref, state_override], ep_id, "gas_estimate")
                        if res_gas.get("ok"):
                            gas_res = res_gas.get("result")
                            gas_used = int(gas_res, 16) if isinstance(gas_res, str) else int(gas_res)
                            rec_probes["gas_estimate"] = {"ok": True, "gas_used": gas_used}
                        else:
                            raw_rev, dec_rev = decode_revert_data(res_gas.get("error"))
                            rec_probes["gas_estimate"] = {
                                "ok": False,
                                "error": res_gas.get("error"),
                                "revert_raw": raw_rev,
                                "revert_decoded": dec_rev,
                            }

            else:
                notes.append(f"Unexpected quote_type {quote_type}")
                deviation_bound = "UNKNOWN_QUOTE_TYPE"

        except BudgetExhaustedError:
            cu_budget_exhausted = True
            notes.append("CU_BUDGET_EXHAUSTED")
            results.append({
                "episode_id": ep_id,
                "pair": rec.get("pair"),
                "pool_a": pool_a,
                "pool_b": pool_b,
                "venue_a": rec.get("venue_a"),
                "venue_b": rec.get("venue_b"),
                "direction": direction,
                "open_block": rec.get("open_block"),
                "block_hash": rec.get("block_hash"),
                "tok_quote": tok_quote,
                "tok_base": tok_base,
                "quote_decimals": quote_decimals,
                "quote_type": quote_type,
                "amount_in_raw": raw_amt_in,
                "exec_net_usdg": exec_net_usdg,
                "sim_success_at_zero_floor": sim_success_at_zero,
                "deviation_bound": deviation_bound,
                "gas_used_estimate": gas_used,
                "probes": rec_probes,
                "notes": notes,
            })
            break

        results.append({
            "episode_id": ep_id,
            "pair": rec.get("pair"),
            "pool_a": pool_a,
            "pool_b": pool_b,
            "venue_a": rec.get("venue_a"),
            "venue_b": rec.get("venue_b"),
            "direction": direction,
            "open_block": rec.get("open_block"),
            "block_hash": rec.get("block_hash"),
            "tok_quote": tok_quote,
            "tok_base": tok_base,
            "quote_decimals": quote_decimals,
            "quote_type": quote_type,
            "amount_in_raw": raw_amt_in,
            "exec_net_usdg": exec_net_usdg,
            "sim_success_at_zero_floor": sim_success_at_zero,
            "deviation_bound": deviation_bound,
            "gas_used_estimate": gas_used,
            "probes": rec_probes,
            "notes": notes,
        })

    # Summary statistics calculation
    n_total_records = len(records_to_replay)
    usdg_records = [r for r in results if r["quote_type"] in ("USDG", "USDC")]
    weth_records = [r for r in results if r["quote_type"] == "WETH"]

    n_usdg_segment = len([r for r in records_to_replay if r.get("quote_type") in ("USDG", "USDC")])
    n_weth_segment = len([r for r in records_to_replay if r.get("quote_type") == "WETH"])

    n_success_at_zero_floor = sum(1 for r in results if r["sim_success_at_zero_floor"])
    n_reverted_at_zero_floor = sum(1 for r in results if not r["sim_success_at_zero_floor"])

    revert_reason_counts: Dict[str, int] = {}
    for r in results:
        if not r["sim_success_at_zero_floor"]:
            p = r["probes"].get("zero_floor") or r["probes"].get("weth_zero_floor")
            if p and not p.get("ok"):
                reason = p.get("revert_decoded") or p.get("revert_raw") or "UNKNOWN_REVERT"
                revert_reason_counts[reason] = revert_reason_counts.get(reason, 0) + 1
            else:
                revert_reason_counts["NOT_RUN_OR_ERROR"] = revert_reason_counts.get("NOT_RUN_OR_ERROR", 0) + 1

    # Diagnosis rule: check for REENTRANT_CALL indicating missing slot 1 state override
    if revert_reason_counts.get("REENTRANT_CALL", 0) == n_total_records and n_total_records > 0:
        sys.stderr.write(
            "CRITICAL WARNING: ALL records reverted with REENTRANT_CALL! "
            "The slot-1 state override (_locked = 1) may be malformed or dropped.\n"
        )
    elif revert_reason_counts.get("REENTRANT_CALL", 0) > 0:
        sys.stderr.write(
            f"WARNING: {revert_reason_counts['REENTRANT_CALL']} records reverted with REENTRANT_CALL. "
            "Inspect state override configuration for slot 1.\n"
        )

    # USDG segment deviation bound tally
    n_within_band = sum(1 for r in usdg_records if r["deviation_bound"] == "[-0.5%, +0.5%]")
    n_wider = sum(1 for r in usdg_records if r["deviation_bound"] in ("< -0.5%", "> +0.5%"))
    n_degenerate_or_unknown = sum(
        1 for r in usdg_records if r["deviation_bound"] not in ("[-0.5%, +0.5%]", "< -0.5%", "> +0.5%")
    )

    # Gas used estimates percentiles
    gas_values = [r["gas_used_estimate"] for r in results if r["gas_used_estimate"] is not None]
    gas_stats = compute_percentiles(gas_values)

    # High minProfit revert check for WETH records
    n_tested_high = 0
    n_reverted_as_expected = 0
    n_unexpectedly_succeeded = 0
    for r in weth_records:
        probe = r["probes"].get("weth_high_revert_sanity")
        if probe is not None:
            n_tested_high += 1
            if probe.get("ok"):
                n_unexpectedly_succeeded += 1
            else:
                n_reverted_as_expected += 1

    weth_reason = "historical quote-time ETH/USD price is not stored per-record in this dataset"

    # Assemble dynamic conclusion strictly via format interpolation of computed metrics
    conclusion = (
        f"Replayed {n_total_records} historical samples against ArbExecutorV1 via eth_call+state-override (no deployment): "
        f"{n_success_at_zero_floor} succeeded at a zero profit floor, {n_reverted_at_zero_floor} reverted ({revert_reason_counts}). "
        f"Of the {n_usdg_segment} USDG/USDC-quoted samples, {n_within_band} showed realized profit within the tested ±0.5% band "
        f"around ExecSimArbV4's recorded net profit, {n_wider} showed a wider deviation. "
        f"The {n_weth_segment} WETH-quoted samples could not be bound this way: {weth_reason}. "
        f"High-minProfit revert check: {n_reverted_as_expected}/{n_tested_high} reverted as expected."
    )
    if not gas_stats["is_degenerate"]:
        conclusion += f" Gas used estimates (n={gas_stats['n_samples']}): p50={gas_stats['p50']}, min={gas_stats['min']}, max={gas_stats['max']}."
    else:
        conclusion += f" Gas used estimates (n={gas_stats['n_samples']}) marked degenerate (n < 3)."

    report = {
        "schema_version": "ats-r16-exec0-replay/1.0",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "inputs": {
            "execchk_file": str(args.execchk_file),
            "pool_registry_file": str(args.pool_registry_file),
            "solc_bin": args.solc_bin,
            "contract_bytecode_len_bytes": bytecode_len_bytes,
        },
        "cu_budget": {
            "budget": args.cu_budget,
            "used": cumulative_cu,
            "budget_exhausted": cu_budget_exhausted,
        },
        "records": results,
        "summary": {
            "n_total_records": n_total_records,
            "n_usdg_segment": n_usdg_segment,
            "n_weth_segment": n_weth_segment,
            "n_success_at_zero_floor": n_success_at_zero_floor,
            "n_reverted_at_zero_floor": n_reverted_at_zero_floor,
            "revert_reason_counts_at_zero_floor": revert_reason_counts,
            "usdg_segment_deviation_bound_summary": {
                "n_within_expected_0.5pct_band": n_within_band,
                "n_wider_than_expected": n_wider,
                "n_degenerate_or_unknown": n_degenerate_or_unknown,
            },
            "gas_used_estimates": gas_stats,
            "high_minprofit_revert_check": {
                "n_tested": n_tested_high,
                "n_reverted_as_expected": n_reverted_as_expected,
                "n_unexpectedly_succeeded": n_unexpectedly_succeeded,
            },
            "conclusion": conclusion,
        },
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"Replay completed. Output written to {args.out}")


if __name__ == "__main__":
    main()
