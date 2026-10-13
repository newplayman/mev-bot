#!/usr/bin/env python3
"""G3d: Multicall3 batching module for Morpho Blue state collection and quoter calls.

Implements:
1. Multicall3 (0xcA11bde05977b3631167028862bE2a173976CA11) aggregate3(Call3[]).
2. State batch read: morpho position(id,borrower), market(id), idToMarketParams(id),
   IOracle.price(), IRM borrowRateView in <= 150 subcalls per batch, <= 10 RPC calls total.
3. Grouped quoting by (collateral_token, loan_token):
   - Single route discovery per group, cached to pool_cache.json (24h TTL).
   - Batch 1x & 2x seized quotes via Multicall3 on UniV3 / Slipstream / Aero quoters.
   - Fallback to item-by-item quoting if any quoter in multicall fails, with fallback counting.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import eth_abi
from eth_utils import keccak

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from research import position_pricer_a as pa
    from research import position_pricer_b as pb
    from research.route_quote_producer import (
        AERO_FACTORY,
        AERO_ROUTER,
        CHAIN_ID,
        INTERMEDIATES,
        SLIP_QUOTER,
        UNI_QUOTER,
        USDC,
        WETH,
        GateTrip,
        QuoteProducer,
        RpcFailure,
        RpcTimeout,
        decode_array,
        decode_uint,
        encode_aero_routes,
        encode_path_quote,
        encode_slip_single,
        encode_uni_single,
        hex_data,
    )
except ModuleNotFoundError:
    import position_pricer_a as pa
    import position_pricer_b as pb
    from route_quote_producer import (
        AERO_FACTORY,
        AERO_ROUTER,
        CHAIN_ID,
        INTERMEDIATES,
        SLIP_QUOTER,
        UNI_QUOTER,
        USDC,
        WETH,
        GateTrip,
        QuoteProducer,
        RpcFailure,
        RpcTimeout,
        decode_array,
        decode_uint,
        encode_aero_routes,
        encode_path_quote,
        encode_slip_single,
        encode_uni_single,
        hex_data,
    )

MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11"
MAX_BATCH_SIZE = 50  # Conservative default <= 50 subcalls
MAX_HTTP_PAYLOAD_BYTES = 20480  # Conservative <= 20KiB (20480 bytes) JSON-RPC eth_call payload
POOL_TTL_24H_S = 86400

AGGREGATE3_SELECTOR = keccak(text="aggregate3((address,bool,bytes)[])")[:4]


def encode_aggregate3(calls: list[tuple[str, bool, bytes]]) -> bytes:
    """Encode calls array for Multicall3 aggregate3((address,bool,bytes)[])."""
    formatted_calls = [
        (c[0].lower() if isinstance(c[0], str) else c[0], bool(c[1]), bytes(c[2]))
        for c in calls
    ]
    return AGGREGATE3_SELECTOR + eth_abi.encode(["(address,bool,bytes)[]"], [formatted_calls])


def decode_aggregate3(raw_bytes: bytes) -> list[tuple[bool, bytes]]:
    """Decode raw bytes returned by Multicall3 aggregate3 -> list of (success, return_data)."""
    decoded = eth_abi.decode(["(bool,bytes)[]"], raw_bytes)[0]
    return [(bool(s), bytes(d)) for s, d in decoded]


def calculate_eth_call_payload_size(
    calls: list[tuple[str, bool, bytes]],
    block_tag: str,
    rpc_client: Any = None,
) -> int:
    """Calculate exact JSON-RPC eth_call HTTP request payload bytes size.

    Reflects realistic RPC client seq/fields matching SerializedRpc formatting.
    """
    calldata = encode_aggregate3(calls)
    rpc_id: Any = 1
    if rpc_client is not None:
        raw_seq = getattr(rpc_client, "seq", 0)
        if isinstance(raw_seq, int):
            rpc_id = raw_seq + 1
    payload_dict = {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "method": "eth_call",
        "params": [{"to": MULTICALL3_ADDRESS, "data": hex_data(calldata)}, block_tag],
    }
    return len(json.dumps(payload_dict).encode("utf-8"))


def split_calls_by_constraints(
    calls: list[tuple[str, bool, bytes]],
    block_tag: str,
    max_subcalls: int = MAX_BATCH_SIZE,
    max_payload_bytes: int = MAX_HTTP_PAYLOAD_BYTES,
    rpc_client: Any = None,
) -> list[list[tuple[str, bool, bytes]]]:
    """Split calls into contiguous chunks respecting both max_subcalls (hard <= 50) and max_payload_bytes (<= 20KiB).

    If an individual call alone exceeds max_payload_bytes, it is returned as a single-element chunk
    which caller will mark as UNKNOWN/unsupported without sending (0 HTTP).
    """
    if not calls:
        return []

    effective_max_subcalls = min(int(max_subcalls), MAX_BATCH_SIZE)
    chunks: list[list[tuple[str, bool, bytes]]] = []
    current_chunk: list[tuple[str, bool, bytes]] = []

    for call in calls:
        test_chunk = current_chunk + [call]
        if len(test_chunk) > effective_max_subcalls or (
            current_chunk and calculate_eth_call_payload_size(test_chunk, block_tag, rpc_client=rpc_client) > max_payload_bytes
        ):
            if current_chunk:
                chunks.append(current_chunk)
            current_chunk = [call]
        else:
            current_chunk = test_chunk

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


def execute_multicall3(
    rpc_client: Any,
    calls: list[tuple[str, bool, bytes]],
    block_tag: str,
    batch_size: int = MAX_BATCH_SIZE,
    max_payload_bytes: int = MAX_HTTP_PAYLOAD_BYTES,
) -> tuple[list[tuple[bool, bytes]], int]:
    """Execute aggregate3 calls in chunks <= batch_size (hard <= 50) and <= max_payload_bytes (<= 20KiB),
    returning results and RPC calls count.

    - Hard cap <= 50 enforced even if explicit batch_size > 50 passed.
    - Exact JSON-RPC HTTP size verified including realistic client seq.
    - Single call exceeding 20KiB marked as UNKNOWN / failed with 0 HTTP dispatch.
    - Result length mismatch treated as integrity failure (RpcFailure), not normal decode.
    - Bounded chunk split (depth < 2) on RpcTimeout without re-sending already succeeded chunks.
    """
    if not calls:
        return [], 0

    hard_batch_size = min(int(batch_size), MAX_BATCH_SIZE)
    max_payload_bytes = min(int(max_payload_bytes), MAX_HTTP_PAYLOAD_BYTES)
    if max_payload_bytes <= 0:
        raise ValueError("Multicall payload budget must be positive")
    results: list[tuple[bool, bytes]] = []
    rpc_count = 0

    initial_chunks = split_calls_by_constraints(
        calls, block_tag, max_subcalls=hard_batch_size, max_payload_bytes=max_payload_bytes, rpc_client=rpc_client
    )

    work_queue: list[tuple[list[tuple[str, bool, bytes]], int]] = [(c, 0) for c in initial_chunks]

    while work_queue:
        chunk, split_depth = work_queue.pop(0)
        # Check if single call or chunk exceeds max_payload_bytes
        payload_size = calculate_eth_call_payload_size(chunk, block_tag, rpc_client=rpc_client)
        if payload_size > max_payload_bytes:
            if len(chunk) > 1 and split_depth < 2:
                mid = len(chunk) // 2
                work_queue.insert(0, (chunk[mid:], split_depth + 1))
                work_queue.insert(0, (chunk[:mid], split_depth + 1))
                continue
            else:
                # Unsupported oversized call/chunk: mark as UNKNOWN / failed without dispatching (0 HTTP)
                results.extend([(False, b"") for _ in chunk])
                continue

        calldata = encode_aggregate3(chunk)
        try:
            raw_hex = rpc_client.request(
                "eth_call",
                [{"to": MULTICALL3_ADDRESS, "data": hex_data(calldata)}, block_tag],
            )
            rpc_count += 1
            if not isinstance(raw_hex, str) or not raw_hex.startswith("0x"):
                raise RpcFailure("Multicall3 eth_call returned non-hex response")
            chunk_res = decode_aggregate3(bytes.fromhex(raw_hex.removeprefix("0x")))
            if len(chunk_res) != len(chunk):
                raise RpcFailure(
                    f"Multicall3 result count mismatch: expected {len(chunk)}, got {len(chunk_res)}"
                )
            results.extend(chunk_res)
        except RpcTimeout as exc:
            # 408 timeout on chunk: if chunk can be split boundedly (depth < 2), split into halves
            # Succeeded chunks remain in results, NEVER re-sent!
            if len(chunk) > 1 and split_depth < 2:
                mid = len(chunk) // 2
                work_queue.insert(0, (chunk[mid:], split_depth + 1))
                work_queue.insert(0, (chunk[:mid], split_depth + 1))
            else:
                # Timeout at boundary: raise RpcTimeout so caller can handle boundedly or skip group
                raise exc

    return results, rpc_count


def batch_collect_state(
    rpc_client: Any,
    watch: list[dict[str, Any]],
    hints: dict[str, pa.MarketParams],
    state_block: int,
    block_timestamp: int,
    head_block: int,
    chain_id: int = CHAIN_ID,
    batch_size: int = MAX_BATCH_SIZE,
) -> tuple[dict[str, Any], int]:
    """Collect Morpho positions and market state in <= 150 subcalls per batch via Multicall3.

    Phase 1: market(id), idToMarketParams(id) for distinct markets, position(id, borrower) for all entries.
    Phase 2: oracle price(), IRM borrowRateView(params, market) for distinct markets.
    """
    tag = hex(state_block)
    observer_ts = sorted({int(o["block_timestamp"]) for o in watch}) if watch else [block_timestamp]
    observer_blocks = sorted({int(o["first_liq_block_B0"]) for o in watch}) if watch else [state_block]

    if not watch:
        return {
            "state_block": state_block,
            "state_tag": tag,
            "state_timestamp": block_timestamp,
            "head_block": head_block,
            "chain_id": chain_id,
            "observer_blocks": observer_blocks,
            "observer_block_timestamps": observer_ts,
            "block_matches_observer": True,
            "positions": [],
        }, 0

    distinct_mids = sorted(list({p["market_id"].lower() for p in watch}))
    total_batch_calls = 0

    # Phase 1: market(id), idToMarketParams(id), position(id, borrower)
    p1_calls: list[tuple[str, bool, bytes]] = []
    # Index tracking
    market_call_indices: dict[str, tuple[int, int]] = {}  # mid -> (market_idx, params_idx)
    for mid in distinct_mids:
        m_idx = len(p1_calls)
        p1_calls.append((pa.MORPHO, True, bytes.fromhex(pa.calldata_market(mid).removeprefix("0x"))))
        p_idx = len(p1_calls)
        p1_calls.append((pa.MORPHO, True, bytes.fromhex(pa.calldata_id_to_params(mid).removeprefix("0x"))))
        market_call_indices[mid] = (m_idx, p_idx)

    pos_call_indices: list[int] = []
    for entry in watch:
        pos_call_indices.append(len(p1_calls))
        p1_calls.append((
            pa.MORPHO,
            True,
            bytes.fromhex(pa.calldata_position(entry["market_id"], entry["borrower"]).removeprefix("0x")),
        ))

    p1_results, rpc_cnt1 = execute_multicall3(rpc_client, p1_calls, tag, batch_size=batch_size)
    total_batch_calls += rpc_cnt1

    # Parse Phase 1 markets and prepare Phase 2 (price and IRM)
    markets: dict[str, dict[str, Any]] = {}
    p2_calls: list[tuple[str, bool, bytes]] = []
    p2_indices: dict[str, tuple[int, int | None]] = {}  # mid -> (price_call_idx, rate_call_idx)

    for mid in distinct_mids:
        m_idx, p_idx = market_call_indices[mid]
        m_succ, m_data = p1_results[m_idx]
        p_succ, p_data = p1_results[p_idx]

        if not m_succ or len(m_data) < 192:
            markets[mid] = {"error": f"market({mid}) call failed or truncated"}
            continue

        market_raw = hex_data(m_data)

        # Params resolution: hint if available, else parsed from idToMarketParams
        params: pa.MarketParams | None = hints.get(mid)
        params_raw: str | None = None
        if params is None:
            if not p_succ or len(p_data) < 160:
                markets[mid] = {"error": f"idToMarketParams({mid}) call failed"}
                continue
            params_raw = hex_data(p_data)
            try:
                params = pa.parse_market_params(params_raw)
            except Exception as exc:
                markets[mid] = {"error": f"cannot parse market params: {exc}"}
                continue

        if pa.market_id(params).lower() != mid:
            markets[mid] = {"error": "market params do not hash to market id"}
            continue

        try:
            market_struct = pa.parse_market(market_raw)
        except Exception as exc:
            markets[mid] = {"error": f"cannot parse market struct: {exc}"}
            continue

        markets[mid] = {
            "params": pb._params_dict(params),
            "params_raw": params_raw,
            "market_raw": market_raw,
            "market_struct": market_struct,
            "params_obj": params,
        }

        # Plan Phase 2 calls
        price_idx = len(p2_calls)
        p2_calls.append((params.oracle, True, bytes.fromhex(pa.calldata_price().removeprefix("0x"))))
        rate_idx = None
        if params.irm != pa.ZERO_ADDRESS:
            rate_idx = len(p2_calls)
            p2_calls.append((
                params.irm,
                True,
                bytes.fromhex(pa.calldata_borrow_rate_view(params, market_struct).removeprefix("0x")),
            ))
        p2_indices[mid] = (price_idx, rate_idx)

    # Execute Phase 2
    if p2_calls:
        p2_results, rpc_cnt2 = execute_multicall3(rpc_client, p2_calls, tag, batch_size=batch_size)
        total_batch_calls += rpc_cnt2
    else:
        p2_results = []

    # Assemble market records with price_raw and rate_raw
    for mid, m_dict in markets.items():
        if "error" in m_dict:
            continue
        price_idx, rate_idx = p2_indices[mid]
        pr_succ, pr_data = p2_results[price_idx]
        if not pr_succ or len(pr_data) < 32:
            m_dict["error"] = "oracle price() call failed"
            continue
        m_dict["price_raw"] = hex_data(pr_data)

        if rate_idx is not None:
            rt_succ, rt_data = p2_results[rate_idx]
            if rt_succ and len(rt_data) >= 32:
                m_dict["rate_raw"] = hex_data(rt_data)
            else:
                m_dict["rate_raw"] = None
        else:
            m_dict["rate_raw"] = None

    # Assemble positions
    positions: list[dict[str, Any]] = []
    for i, observer in enumerate(watch):
        mid = observer["market_id"].lower()
        borrower = observer["borrower"].lower()
        entry: dict[str, Any] = {
            "market_id": mid,
            "borrower": borrower,
            "observer_hf_at_b0": observer.get("hf_at_b0", 0.0),
            "observer_first_liq_block_B0": observer.get("first_liq_block_B0", state_block),
        }
        market = markets.get(mid)
        if not market or "error" in market:
            positions.append({
                **entry,
                "status": "market_unreadable",
                "reason": (market or {}).get("error", "unknown error"),
            })
            continue

        pos_res_idx = pos_call_indices[i]
        pos_succ, pos_data = p1_results[pos_res_idx]
        if not pos_succ or len(pos_data) < 96:
            positions.append({
                **entry,
                "status": "position_unreadable",
                "reason": "Morpho.position call failed or returned short data",
            })
            continue

        position_raw = hex_data(pos_data)
        sized = pb.size_position(
            market["market_raw"],
            market["params"],
            market["rate_raw"],
            position_raw,
            market["price_raw"],
            block_timestamp,
        )
        # Store clean market dict without non-serializable struct/obj
        clean_market = {
            "params": market["params"],
            "params_raw": market["params_raw"],
            "market_raw": market["market_raw"],
            "price_raw": market["price_raw"],
            "rate_raw": market["rate_raw"],
        }
        positions.append({**entry, **sized, "position_raw": position_raw, "market": clean_market})

    return {
        "state_block": state_block,
        "state_tag": tag,
        "state_timestamp": block_timestamp,
        "head_block": head_block,
        "chain_id": chain_id,
        "observer_blocks": observer_blocks,
        "observer_block_timestamps": observer_ts,
        "block_matches_observer": observer_blocks == [state_block] and observer_ts == [block_timestamp],
        "positions": positions,
    }, total_batch_calls


def find_intermediate_token(
    producer: QuoteProducer,
    venue: str,
    token_in: str,
    token_out: str,
    pools: list[str],
    params: list[int],
    block_tag: str,
) -> str:
    """Determine intermediate token for a 2-hop route via cached get_pool checks."""
    if len(pools) < 2:
        return WETH

    for _name, middle in INTERMEDIATES:
        if middle.lower() in (token_in.lower(), token_out.lower()):
            continue
        p1 = producer.get_pool(venue, token_in, middle, params[0], block_tag)
        if p1 and p1.lower() == pools[0].lower():
            return middle
    return WETH


def encode_route_quote(
    venue: str,
    token_in: str,
    token_out: str,
    pools: list[str],
    params: list[int],
    amount: int,
    intermediate: str | None = None,
) -> tuple[str, bytes] | None:
    """Encode quoter call for a known best route."""
    if amount <= 0:
        return None

    if venue == "univ3":
        if len(pools) == 1:
            fee = params[0] if params else 3000
            return UNI_QUOTER, encode_uni_single(token_in, token_out, amount, fee)
        else:
            middle = intermediate or WETH
            fees = params if len(params) >= 2 else [3000, 3000]
            return UNI_QUOTER, encode_path_quote(
                "quoteExactInput(bytes,uint256)", [token_in, middle, token_out], fees, amount
            )

    elif venue == "slipstream":
        if len(pools) == 1:
            spacing = params[0] if params else 100
            return SLIP_QUOTER, encode_slip_single(token_in, token_out, amount, spacing)
        else:
            middle = intermediate or WETH
            spacings = params if len(params) >= 2 else [100, 100]
            return SLIP_QUOTER, encode_path_quote(
                "quoteExactInput(bytes,uint256)", [token_in, middle, token_out], spacings, amount
            )

    elif venue == "aero_v2":
        if len(pools) == 1:
            stable = bool(params[0]) if params else False
            routes = [(token_in, token_out, stable, AERO_FACTORY)]
            return AERO_ROUTER, encode_aero_routes(routes, amount)
        else:
            middle = intermediate or WETH
            s1 = bool(params[0]) if params else False
            s2 = bool(params[1]) if len(params) >= 2 else False
            routes = [(token_in, middle, s1, AERO_FACTORY), (middle, token_out, s2, AERO_FACTORY)]
            return AERO_ROUTER, encode_aero_routes(routes, amount)

    return None


def decode_quoter_output(venue: str, return_data: bytes) -> int | None:
    """Decode raw bytes returned by a quoter contract."""
    if not return_data:
        return None
    try:
        raw_hex = hex_data(return_data)
        if venue in ("univ3", "slipstream"):
            val = decode_uint(raw_hex)
            return val if val > 0 else None
        elif venue == "aero_v2":
            arr = decode_array(raw_hex)
            return arr[-1] if arr and arr[-1] > 0 else None
    except Exception:
        return None
    return None


def build_quote_row(
    pos: dict[str, Any],
    full_params: dict[str, Any],
    state_block: int,
    head_block: int,
    state_timestamp: int,
    out_1x: int | None,
    out_2x: int | None,
    route_info: dict[str, Any] | None,
    loan_usd: float,
    loan_source: str,
    loan_decimals: int,
) -> dict[str, Any]:
    """Construct standard G3b cache row identical to position_pricer_b output."""
    mid = pos["market_id"]
    borrower = pos["borrower"]
    seized = pos["seized_assets"]
    repaid = pos["repaid_assets"]

    best_route = None
    if out_1x is not None and route_info and route_info.get("route"):
        best_route = copy_route_with_min_out(route_info["route"], out_1x)

    row: dict[str, Any] = {
        "market_id": mid,
        "borrower": borrower,
        "market_params": full_params,
        "quote_block": state_block,
        "head_block": head_block,
        "quoted_at_utc": datetime.now(timezone.utc).isoformat(),
        "quote_status": "quoted" if out_1x is not None else "no_route_quote",
        "amount_in_raw": str(seized),
        "amount_in_scope": pb.SIZE_SCOPE,
        "amount_out_raw": str(out_1x) if out_1x is not None else None,
        "route": best_route,
        "best_venue": route_info.get("best_venue") if route_info else None,
        "best_pools": route_info.get("best_pools", []) if route_info else [],
        "candidate_quotes": route_info.get("candidate_quotes", []) if route_info else [],
        "slipstream_verified": bool(route_info.get("slipstream_verified")) if route_info else False,
        "seized_assets": seized,
        "seized_assets_raw": str(seized),
        "collateral_raw": str(pos.get("collateral_raw", pos.get("collateral", 0))),
        "repaid_assets_raw": str(repaid),
        "repaid_shares_raw": str(pos.get("repaid_shares", 0)),
        "lif": str(pos.get("lif", "")),
        "sizing_mode": pos.get("sizing_mode", ""),
        "oracle_price_used": str(pos.get("price", "")),
        "state_block": state_block,
        "state_timestamp": state_timestamp,
        "quote_out_1x_raw": str(out_1x) if out_1x is not None else None,
        "quote_out_2x_raw": str(out_2x) if out_2x is not None else None,
        "quote_2x_status": "quoted" if out_2x is not None else "no_route_quote",
        "loan_token_usd": loan_usd,
        "loan_token_usd_source": loan_source,
        "loan_token_decimals": loan_decimals,
        "repriced": False,
        "source": pb.SOURCE_TAG,
    }

    if out_1x is None:
        row.update({
            "repay_usd": None,
            "route_depth_usd": None,
            "est_profit_usd": None,
            "est_profit_usd_signed": None,
            "depth_basis": None,
            "slippage_2x_pct": None,
        })
    else:
        econ = pb.economics(out_1x, out_2x, repaid, loan_usd, loan_decimals)
        row.update({
            "repay_usd": pb._positive_or_none(econ["repay_usd"]),
            "route_depth_usd": pb._positive_or_none(econ["route_depth_usd"]),
            "depth_basis": econ["depth_basis"],
            "slippage_2x_pct": econ["slippage_2x_pct"],
            "est_profit_usd_signed": econ["est_profit_usd_signed"],
            "est_profit_usd": pb._positive_or_none(econ["est_profit_usd_signed"]),
        })

    return row


def copy_route_with_min_out(template_route: list[dict[str, Any]], final_min_out: int) -> list[dict[str, Any]]:
    """Clone route structure, setting the final hop min_out to the sized quote output."""
    res = []
    for i, hop in enumerate(template_route):
        h = dict(hop)
        if i == len(template_route) - 1:
            h["min_out"] = final_min_out
        res.append(h)
    return res


def batch_quote_positions(
    producer: QuoteProducer,
    rpc_client: Any,
    state: dict[str, Any],
    symbols: dict[str, dict[str, Any]],
    only: set[str] | None,
    out_cache: Path,
    pool_cache: Path,
    rpc_log: Path,
    pool_ttl_s: int = POOL_TTL_24H_S,
    batch_size: int = MAX_BATCH_SIZE,
) -> dict[str, Any]:
    """Group positions by (collateral, loan), discover route once, and batch quote via Multicall3."""
    tag = state["state_tag"]
    state_block = state["state_block"]
    timestamp = state["state_timestamp"]
    head = state["head_block"]
    loan_usd_cache: dict[str, tuple[float, str]] = {}

    counts: dict[str, int] = {
        "written": 0,
        "not_liquidatable_or_healthy": 0,
        "loan_not_whitelisted": 0,
        "filtered_by_only_market": 0,
        "unpriced": 0,
        "stopped": 0,
    }
    unpriced_reasons: list[str] = []
    stop_reason: str | None = None
    batch_calls = 0
    fallback_count = 0

    # Ensure producer uses 24h pool TTL
    producer.pool_ttl_s = pool_ttl_s

    # Filter candidates
    all_candidates = [p for p in state["positions"] if p.get("status") == "liquidatable"]
    candidates: list[dict[str, Any]] = []
    for p in all_candidates:
        mid = p["market_id"].lower()
        if only is not None and mid not in only:
            counts["filtered_by_only_market"] += 1
            continue
        loan = p["market"]["params"]["loan_token"].lower()
        if loan not in pb.LOAN_TOKENS:
            counts["loan_not_whitelisted"] += 1
            continue
        if p.get("seized_assets", 0) <= 0:
            counts["unpriced"] += 1
            continue
        candidates.append(p)

    counts["not_liquidatable_or_healthy"] = len(state["positions"]) - len(all_candidates)

    # Group positions by (collateral_token, loan_token)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for p in candidates:
        params = p["market"]["params"]
        pair_key = (params["collateral_token"].lower(), params["loan_token"].lower())
        groups.setdefault(pair_key, []).append(p)

    # Sort groups deterministically
    sorted_pairs = sorted(
        groups.keys(),
        key=lambda pair: (pair[1] != USDC.lower(), pair[0], pair[1]),
    )

    written_rows: list[dict[str, Any]] = []

    for pair_key in sorted_pairs:
        group_positions = groups[pair_key]
        collateral_token, loan_token = pair_key
        loan_symbol, loan_decimals = pb.LOAN_TOKENS[loan_token]

        # Resolve collateral token symbol & decimals
        sample_pos = group_positions[0]
        sample_mid = sample_pos["market_id"]
        sample_params = sample_pos["market"]["params"]

        try:
            if sample_mid in symbols and "collateral_token_symbol" in symbols[sample_mid]:
                coll = symbols[sample_mid]
                collateral_symbol = coll["collateral_token_symbol"]
                collateral_decimals = int(coll["collateral_token_decimals"])
            else:
                collateral_symbol = producer.token_symbol(collateral_token, tag)
                collateral_decimals = producer.token_decimals(collateral_token, tag)
        except Exception as exc:
            counts["unpriced"] += len(group_positions)
            unpriced_reasons.append(f"{pair_key}: token symbol/decimals failure: {exc}")
            continue

        full_params = {
            **sample_params,
            "loan_token_symbol": loan_symbol,
            "loan_token_decimals": loan_decimals,
            "collateral_token_symbol": collateral_symbol,
            "collateral_token_decimals": collateral_decimals,
        }

        # Resolve loan USD
        if loan_token == USDC.lower():
            loan_usd, loan_source = 1.0, "USDC=1 by definition"
        else:
            if loan_token not in loan_usd_cache:
                try:
                    synthetic = {
                        "collateral_token": loan_token,
                        "loan_token": USDC,
                        "oracle": pa.ZERO_ADDRESS,
                        "irm": pa.ZERO_ADDRESS,
                        "lltv": 0,
                        "loan_token_symbol": "USDC",
                        "loan_token_decimals": 6,
                        "collateral_token_symbol": loan_symbol,
                        "collateral_token_decimals": loan_decimals,
                    }
                    qu = pb.quote_sized(producer, synthetic, pb.LOAN_USD_MARKET_ID, 10**loan_decimals)
                    if qu.get("quote_status") != "quoted":
                        raise ValueError("loan->USDC quote has no route")
                    loan_usd_cache[loan_token] = (
                        pb.loan_usd_from_quote(int(qu["amount_out_raw"]), 10**loan_decimals, loan_decimals),
                        f"same-block quote {loan_symbol}->USDC at {tag} via quote_pair",
                    )
                except GateTrip as exc:
                    stop_reason = f"{type(exc).__name__}: {exc}"
                    counts["stopped"] += 1
                    break
                except Exception as exc:
                    counts["unpriced"] += len(group_positions)
                    unpriced_reasons.append(f"{loan_symbol}->USDC: {exc}")
                    continue
            loan_usd, loan_source = loan_usd_cache[loan_token]

        # 1. Route Discovery ONCE per group
        try:
            sample_seized = sample_pos["seized_assets"]
            disc_market = {
                "market_id": sample_mid,
                "market_params": full_params,
                "quote_amount_raw": str(sample_seized),
                "quote_amount_source": pb.SIZE_SCOPE,
            }
            q_disc = producer.quote_pair(disc_market, tag)
            pb._save_pool_cache(producer, pool_cache)
        except GateTrip as exc:
            stop_reason = f"{type(exc).__name__}: {exc}"
            counts["stopped"] += 1
            break
        except Exception as exc:
            counts["unpriced"] += len(group_positions)
            unpriced_reasons.append(f"route discovery failure for {pair_key}: {exc}")
            continue

        best_venue = q_disc.get("best_venue")
        if q_disc.get("quote_status") != "quoted" or not best_venue:
            # No route found for this entire pair group
            for pos in group_positions:
                row = build_quote_row(
                    pos=pos,
                    full_params=full_params,
                    state_block=state_block,
                    head_block=head,
                    state_timestamp=timestamp,
                    out_1x=None,
                    out_2x=None,
                    route_info=q_disc,
                    loan_usd=loan_usd,
                    loan_source=loan_source,
                    loan_decimals=loan_decimals,
                )
                pb._write_jsonl(out_cache, [row])
                written_rows.append(row)
                counts["written"] += 1
            continue

        # Route found: prepare Multicall3 sizing for all positions (1x & 2x)
        best_pools = q_disc.get("best_pools", [])
        candidates_list = q_disc.get("candidate_quotes", [])
        best_cand = next(
            (c for c in candidates_list if c.get("venue") == best_venue and c.get("pool_addresses") == best_pools),
            candidates_list[0] if candidates_list else {},
        )
        pool_params = best_cand.get("pool_parameters", [])
        intermediate = find_intermediate_token(
            producer, best_venue, collateral_token, loan_token, best_pools, pool_params, tag
        )

        calls: list[tuple[str, bool, bytes]] = []
        for pos in group_positions:
            s = pos["seized_assets"]
            c1 = encode_route_quote(
                best_venue, collateral_token, loan_token, best_pools, pool_params, s, intermediate
            )
            c2 = encode_route_quote(
                best_venue, collateral_token, loan_token, best_pools, pool_params, 2 * s, intermediate
            )
            if c1:
                calls.append((c1[0], True, c1[1]))
            else:
                calls.append((MULTICALL3_ADDRESS, True, b""))
            if c2:
                calls.append((c2[0], True, c2[1]))
            else:
                calls.append((MULTICALL3_ADDRESS, True, b""))

        # Execute Multicall3
        group_fallback = False
        multicall_outputs: list[tuple[int | None, int | None]] = []

        try:
            results, rpc_cnt = execute_multicall3(rpc_client, calls, tag, batch_size=batch_size)
            batch_calls += rpc_cnt
            if len(results) != len(calls):
                group_fallback = True
            else:
                for idx in range(len(group_positions)):
                    succ_1, data_1 = results[2 * idx]
                    succ_2, data_2 = results[2 * idx + 1]

                    if not succ_1 or not data_1:
                        group_fallback = True
                        break

                    out_1 = decode_quoter_output(best_venue, data_1)
                    if out_1 is None or out_1 <= 0:
                        group_fallback = True
                        break

                    out_2 = decode_quoter_output(best_venue, data_2) if succ_2 and data_2 else None
                    multicall_outputs.append((out_1, out_2))
        except GateTrip as exc:
            stop_reason = f"{type(exc).__name__}: {exc}"
            counts["stopped"] += 1
            break
        except RpcTimeout as exc:
            # 408 timeout: bounded skip of this group, do NOT infinitely fallback to item-by-item single queries
            counts["unpriced"] += len(group_positions)
            counts["skipped_groups"] = counts.get("skipped_groups", 0) + 1
            counts["partial_timeout"] = True
            unpriced_reasons.append(f"{pair_key}: multicall timed out (408), skipped group: {exc}")
            continue
        except (RpcFailure, AssertionError, Exception):
            group_fallback = True

        if group_fallback:
            fallback_count += 1
            # Fallback to item-by-item quoting for this group
            for pos in group_positions:
                try:
                    s = pos["seized_assets"]
                    q1 = pb.quote_sized(producer, full_params, pos["market_id"], s)
                    q2 = pb.quote_sized(producer, full_params, pos["market_id"], 2 * s)
                    out_1 = int(q1["amount_out_raw"]) if q1.get("quote_status") == "quoted" else None
                    out_2 = int(q2["amount_out_raw"]) if q2.get("quote_status") == "quoted" else None
                    row = build_quote_row(
                        pos=pos,
                        full_params=full_params,
                        state_block=state_block,
                        head_block=head,
                        state_timestamp=timestamp,
                        out_1x=out_1,
                        out_2x=out_2,
                        route_info=q1,
                        loan_usd=loan_usd,
                        loan_source=loan_source,
                        loan_decimals=loan_decimals,
                    )
                    pb._write_jsonl(out_cache, [row])
                    written_rows.append(row)
                    counts["written"] += 1
                    pb._save_pool_cache(producer, pool_cache)
                except GateTrip as exc:
                    stop_reason = f"{type(exc).__name__}: {exc}"
                    counts["stopped"] += 1
                    break
                except Exception as exc:
                    counts["unpriced"] += 1
                    unpriced_reasons.append(f"{pos['market_id']} {pos['borrower']}: {exc}")
            if stop_reason:
                break
        else:
            # Multicall succeeded: emit rows with decoded outputs
            for idx, pos in enumerate(group_positions):
                out_1, out_2 = multicall_outputs[idx]
                row = build_quote_row(
                    pos=pos,
                    full_params=full_params,
                    state_block=state_block,
                    head_block=head,
                    state_timestamp=timestamp,
                    out_1x=out_1,
                    out_2x=out_2,
                    route_info=q_disc,
                    loan_usd=loan_usd,
                    loan_source=loan_source,
                    loan_decimals=loan_decimals,
                )
                pb._write_jsonl(out_cache, [row])
                written_rows.append(row)
                counts["written"] += 1

    if hasattr(rpc_client, "log"):
        pb._write_rpc_log(rpc_client, rpc_log)

    return {
        "counts": counts,
        "stop_reason": stop_reason,
        "unpriced_reasons": unpriced_reasons[:20],
        "batch_calls": batch_calls,
        "groups": len(sorted_pairs),
        "fallback_count": fallback_count,
        "skipped_groups": counts.get("skipped_groups", 0),
        "partial_timeout": counts.get("partial_timeout", False),
        "rows": written_rows,
    }
