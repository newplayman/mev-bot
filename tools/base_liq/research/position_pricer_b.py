#!/usr/bin/env python3
"""G3b: sized quote cache for C112 opportunity templates (position pricer, part B).

For each watchlist position (observer row with hf_at_b0 < HF_WATCH_MAX) at one state block S:
  1. Read market params / market / oracle price / borrow rate / position with eth_call at S and
     run the G3a arithmetic (accrue_interest, is_healthy, full_liquidation) to get repaidAssets
     and seizedAssets (full repay, capped so seized <= collateral).
  2. Quote seizedAssets (collateral raw) and 2x seizedAssets through QuoteProducer.quote_pair from
     route_quote_producer.py (reused unchanged) at block S.
  3. loan_token_usd: 1 for USDC; otherwise a same-block quote loan -> USDC via quote_pair.
  4. Write one JSONL row per (market_id, borrower) that opportunity_generator.build_templates reads.

reprice() is pure: it scales a cached row to a new oracle price with no network access.

Network: only https://mainnet.base.org, one request in flight, <= 1 rps (SerializedRpc), explicit
User-Agent, any HTTP 4xx/429 or RPC rate-limit stops the run (GateTrip), hard request cap.
"""
from __future__ import annotations

import argparse
import json

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from research import position_pricer_a as pa
    from research.route_quote_producer import (GateTrip, QuoteProducer, RpcFailure, SerializedRpc,
                                               USDC, WETH)
    from research.schema_validation import observer_issues, read_validated_jsonl
except ModuleNotFoundError:  # direct execution from this directory
    import position_pricer_a as pa
    from route_quote_producer import GateTrip, QuoteProducer, RpcFailure, SerializedRpc, USDC, WETH
    from schema_validation import observer_issues, read_validated_jsonl

ENDPOINT = "https://base-rpc.publicnode.com"
APPROVED_ENDPOINTS = (
    "https://mainnet.base.org",
    "https://base-rpc.publicnode.com",
    "https://base.drpc.org",
)
CHAIN_ID = 8453
MAX_REQUESTS = 120
HF_WATCH_MAX = 1.05
DEPTH_MAX_SLIPPAGE = 0.01  # 2x-size slippage vs 1x above this -> depth is the 1x value
# Pool addresses from factory getPool() are immutable once a pool exists, so cached answers are reused
# across runs (the pool cache file is the only persistence; a None answer can go stale if a pool is later created).
POOL_TTL_S = 10**12
SOURCE_TAG = "g3b_sized_v1"
SIZE_SCOPE = "G3b sized: seizedAssets collateral (1x) and 2x, same-block quote; not a whole-token reference"
LOAN_USD_MARKET_ID = "0x" + "00" * 32  # synthetic id for loan->USDC quotes; never written to a row
EURC = "0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42"  # loan token in fixtures/collateral_registry.head5.jsonl
# Loan tokens the generator whitelists (opportunity_generator.BORROW_WHITELIST): address -> (symbol, decimals).
LOAN_TOKENS = {
    USDC.lower(): ("USDC", 6),
    WETH.lower(): ("WETH", 18),
    EURC.lower(): ("EURC", 6),
}


class BudgetExhausted(GateTrip):
    """Hard request cap reached; no further requests are sent."""


class BudgetedRpc(SerializedRpc):
    """SerializedRpc with a hard request cap and a log of every raw return (for fixtures)."""

    def __init__(self, url: str, max_requests: int = MAX_REQUESTS, max_rps: float = 1.0):
        if url not in APPROVED_ENDPOINTS and url != ENDPOINT:
            raise ValueError(f"only approved endpoints {APPROVED_ENDPOINTS} are allowed")
        if not 0 < max_requests <= MAX_REQUESTS:
            raise ValueError(f"max_requests must be in (0, {MAX_REQUESTS}]")
        super().__init__(url, max_rps=max_rps)
        self.max_requests = max_requests
        self.log: list[dict[str, Any]] = []

    def request(self, method: str, params: list[Any]) -> Any:
        if self.seq >= self.max_requests:
            raise BudgetExhausted(f"request cap {self.max_requests} reached; no further requests")
        entry: dict[str, Any] = {"method": method, "params": params}
        self.log.append(entry)
        try:
            result = super().request(method, params)
        except Exception as exc:  # recorded for replay fixtures, then propagated unchanged
            entry["error"] = str(exc)[:300]
            raise
        entry["result"] = result
        return result


def _call_key(method: str, params: list[Any]) -> str:
    return json.dumps([method, params], sort_keys=True)


class ReplayRpc:
    """Offline stand-in for BudgetedRpc that serves recorded raw returns. Unrecorded calls fail loudly."""

    def __init__(self, log: list[dict[str, Any]]):
        self.seq = 0
        self.max_active = 1
        self.min_gap = 0.0
        self.log: list[dict[str, Any]] = []
        self._answers: dict[str, dict[str, Any]] = {}
        for entry in log:
            self._answers.setdefault(_call_key(entry["method"], entry["params"]), entry)

    def request(self, method: str, params: list[Any]) -> Any:
        self.seq += 1
        self.log.append({"method": method, "params": params})
        entry = self._answers.get(_call_key(method, params))
        if entry is None:
            raise AssertionError(f"no recorded return for {method} {json.dumps(params)[:160]}")
        if "error" in entry:
            raise RpcFailure(entry["error"])
        return entry.get("result")


# ---------------------------------------------------------------- state reads (eth_call at block S)

def _eth_call(rpc: Any, to: str, data: str, tag: str) -> str:
    raw = rpc.request("eth_call", [{"to": to, "data": data}, tag])
    if not isinstance(raw, str) or not raw.startswith("0x"):
        raise RpcFailure("eth_call returned no hex result")
    return raw


def _params_dict(params: pa.MarketParams) -> dict[str, Any]:
    return {"loan_token": params.loan_token, "collateral_token": params.collateral_token,
            "oracle": params.oracle, "irm": params.irm, "lltv": params.lltv}


def read_market(rpc: Any, mid: str, tag: str, hint: pa.MarketParams | None) -> dict[str, Any]:
    """Market params (idToMarketParams unless a hash-checked registry hint is given), market, oracle price, rate."""
    mid = mid.lower()
    if hint is None:
        params_raw: str | None = _eth_call(rpc, pa.MORPHO, pa.calldata_id_to_params(mid), tag)
        params = pa.parse_market_params(params_raw)
    else:
        params_raw, params = None, hint
    if pa.market_id(params).lower() != mid:
        raise ValueError("market params do not hash to market id")
    market_raw = _eth_call(rpc, pa.MORPHO, pa.calldata_market(mid), tag)
    market = pa.parse_market(market_raw)
    price_raw = _eth_call(rpc, params.oracle, pa.calldata_price(), tag)
    rate_raw: str | None = None
    if params.irm != pa.ZERO_ADDRESS:
        rate_raw = _eth_call(rpc, params.irm, pa.calldata_borrow_rate_view(params, market), tag)
    return {"params": _params_dict(params), "params_raw": params_raw, "market_raw": market_raw,
            "price_raw": price_raw, "rate_raw": rate_raw}


def size_position(market_raw: str, params_dict: dict[str, Any], rate_raw: str | None,
                  position_raw: str, price_raw: str, timestamp: int) -> dict[str, Any]:
    """Pure G3a arithmetic on raw state. Full repay (repaidShares = borrowShares) unless the seize would exceed
    collateral, in which case liquidate seizes all collateral (sizing_mode seize_all_collateral)."""
    params = pa.MarketParams(params_dict["loan_token"], params_dict["collateral_token"], params_dict["oracle"],
                             params_dict["irm"], int(params_dict["lltv"]))
    rate = pa.parse_uint(rate_raw) if rate_raw is not None else 0
    market = pa.accrue_interest(pa.parse_market(market_raw), params, rate, timestamp)
    position = pa.parse_position(position_raw)
    price = pa.parse_uint(price_raw)
    result: dict[str, Any] = {
        "price": price, "collateral_raw": position.collateral, "borrow_shares": position.borrow_shares,
        "borrow_assets_accrued": pa.to_assets_up(position.borrow_shares, market.total_borrow_assets,
                                                 market.total_borrow_shares),
    }
    if position.borrow_shares == 0:
        return {**result, "status": "no_debt"}
    if pa.is_healthy(market, position, params, price):
        return {**result, "status": "healthy"}
    try:
        liq = pa.full_liquidation(market, position, params, price)
    except ValueError as exc:
        return {**result, "status": "not_liquidatable", "reason": str(exc)[:200]}
    return {**result, "status": "liquidatable",
            "repaid_shares": liq.repaid_shares, "repaid_assets": liq.repaid_assets,
            "seized_assets": liq.seized_assets, "lif": liq.liquidation_incentive_factor,
            "bad_debt_assets": liq.bad_debt_assets,
            "sizing_mode": "full_repay" if liq.repaid_shares == position.borrow_shares else "seize_all_collateral"}


# ---------------------------------------------------------------- pure economics

def economics(out_1x: int, out_2x: int | None, repaid_raw: int, loan_usd: float, loan_decimals: int) -> dict[str, Any]:
    """USD fields from raw loan-token amounts. Depth = 2x value if 2x slippage vs 1x <= 1%, else 1x value."""
    unit = 10 ** loan_decimals

    def to_usd(raw: int) -> float:
        return raw * loan_usd / unit

    basis, depth_raw, slippage_pct = "1x", out_1x, None
    if out_2x is not None and out_1x > 0:
        slippage = 1.0 - out_2x / (2.0 * out_1x)
        slippage_pct = 100.0 * slippage
        if slippage <= DEPTH_MAX_SLIPPAGE:
            basis, depth_raw = "2x", out_2x
    return {"repay_usd": to_usd(repaid_raw), "route_depth_usd": to_usd(depth_raw), "depth_basis": basis,
            "slippage_2x_pct": slippage_pct, "est_profit_usd_signed": to_usd(out_1x - repaid_raw)}


def _positive_or_none(value: float | None) -> float | None:
    return value if value is not None and value > 0 else None


def reprice(row: dict[str, Any], new_oracle_price: int) -> dict[str, Any]:
    """Pure (no network): rescale a cached sized row to new_oracle_price (1e36-scaled).

    Full-repay sizing gives seizedAssets = repaid * LIF * 1e36 / price, so seized scales by
    old_price / new_price (floored). repaidAssets does not depend on price. Quote outputs are scaled
    linearly by the same seized ratio. Rows that cannot be scaled come back with est_* / depth set to
    None and reprice_status saying why (seize-all sizing, seize cap binding at the new price, no route).
    """
    if not isinstance(new_oracle_price, int) or isinstance(new_oracle_price, bool) or new_oracle_price <= 0:
        raise ValueError("new_oracle_price must be a positive int scaled by 1e36")
    out = dict(row)
    out.update({"repriced": True, "reprice_method": "linear_v1",
                "reprice_source_oracle_price": row.get("oracle_price_used")})

    def unsupported(status: str) -> dict[str, Any]:
        out.update({"reprice_status": status, "seized_assets_raw": None, "est_profit_usd": None,
                    "est_profit_usd_signed": None, "route_depth_usd": None, "repay_usd": None})
        return out

    if row.get("quote_status") != "quoted" or row.get("sizing_mode") != "full_repay":
        return unsupported("unsupported_sizing_or_no_route")
    old_price = int(row["oracle_price_used"])
    seized_old = int(row["seized_assets_raw"])
    if seized_old <= 0:
        return unsupported("zero_seized")
    seized_new = seized_old * old_price // new_oracle_price
    if seized_new > int(row["collateral_raw"]):
        return unsupported("seize_cap_binds_at_new_price")

    def scale(raw: str) -> int:
        return int(raw) * seized_new // seized_old

    out_1x = scale(row["quote_out_1x_raw"])
    out_2x = scale(row["quote_out_2x_raw"]) if row.get("quote_out_2x_raw") else None
    econ = economics(out_1x, out_2x, int(row["repaid_assets_raw"]), float(row["loan_token_usd"]),
                     int(row["loan_token_decimals"]))
    out.update({
        "reprice_status": "ok", "oracle_price_used": str(new_oracle_price),
        "seized_assets": seized_new, "seized_assets_raw": str(seized_new),
        "amount_in_raw": str(seized_new), "amount_out_raw": str(out_1x),
        "quote_out_1x_raw": str(out_1x), "quote_out_2x_raw": str(out_2x) if out_2x is not None else None,
        "repay_usd": _positive_or_none(econ["repay_usd"]),
        "route_depth_usd": _positive_or_none(econ["route_depth_usd"]),
        "depth_basis": econ["depth_basis"], "slippage_2x_pct": econ["slippage_2x_pct"],
        "est_profit_usd_signed": econ["est_profit_usd_signed"],
        "est_profit_usd": _positive_or_none(econ["est_profit_usd_signed"]),
    })
    return out


# ---------------------------------------------------------------- quoting (reuses QuoteProducer.quote_pair)

def quote_sized(producer: QuoteProducer, params: dict[str, Any], mid: str, amount_raw: int) -> dict[str, Any]:
    market = {"market_id": mid, "market_params": params, "quote_amount_raw": str(amount_raw),
              "quote_amount_source": SIZE_SCOPE}
    return producer.quote_pair(market, producer.current_block_tag)


def loan_usd_from_quote(out_usdc_raw: int, in_raw: int, in_decimals: int) -> float:
    return (out_usdc_raw / 10**6) / (in_raw / 10**in_decimals)


def _load_hints(path: Path | None) -> dict[str, pa.MarketParams]:
    hints: dict[str, pa.MarketParams] = {}
    if path is None:
        return hints
    for row in read_validated_jsonl(path, lambda _row: []):
        p = row["market_params"]
        params = pa.MarketParams(p["loan_token"].lower(), p["collateral_token"].lower(), p["oracle"].lower(),
                                 p["irm"].lower(), int(p["lltv"]))
        if pa.market_id(params).lower() == row["market_id"].lower():  # registry hint must hash to its id
            hints[row["market_id"].lower()] = params
    return hints


def _load_registry_symbols(path: Path | None) -> dict[str, dict[str, Any]]:
    symbols: dict[str, dict[str, Any]] = {}
    if path is None:
        return symbols
    for row in read_validated_jsonl(path, lambda _row: []):
        symbols[row["market_id"].lower()] = row["market_params"]
    return symbols


READ_ERROR_STATUSES = frozenset({"market_unreadable", "position_unreadable"})


def state_has_read_errors(state: dict[str, Any] | None) -> bool:
    """c2 fix: a state with RPC read failures must not be cached, or a transient error permanently skips the position."""
    return bool(state) and any(p.get("status") in READ_ERROR_STATUSES for p in state.get("positions", []))


def collect_state(rpc: BudgetedRpc, watch: list[dict[str, Any]], hints: dict[str, pa.MarketParams],
                  state_block: int) -> dict[str, Any]:
    chain = int(rpc.request("eth_chainId", []), 16)
    if chain != CHAIN_ID:
        raise RpcFailure("configured RPC is not Base chain_id 8453")
    head = int(rpc.request("eth_blockNumber", []), 16)
    tag = hex(state_block)
    block = rpc.request("eth_getBlockByNumber", [tag, False])
    timestamp = int(block["timestamp"], 16)
    observer_ts = sorted({int(o["block_timestamp"]) for o in watch})
    observer_blocks = sorted({int(o["first_liq_block_B0"]) for o in watch})
    markets: dict[str, dict[str, Any]] = {}
    positions: list[dict[str, Any]] = []
    for observer in watch:
        mid = observer["market_id"].lower()
        borrower = observer["borrower"].lower()
        entry: dict[str, Any] = {"market_id": mid, "borrower": borrower,
                                 "observer_hf_at_b0": observer["hf_at_b0"],
                                 "observer_first_liq_block_B0": observer["first_liq_block_B0"]}
        if mid not in markets:
            try:
                markets[mid] = read_market(rpc, mid, tag, hints.get(mid))
            except (RpcFailure, ValueError) as exc:
                markets[mid] = {"error": str(exc)[:200]}
        market = markets[mid]
        if "error" in market:
            positions.append({**entry, "status": "market_unreadable", "reason": market["error"]})
            continue
        try:
            position_raw = _eth_call(rpc, pa.MORPHO, pa.calldata_position(mid, borrower), tag)
        except RpcFailure as exc:
            positions.append({**entry, "status": "position_unreadable", "reason": str(exc)[:200]})
            continue
        sized = size_position(market["market_raw"], market["params"], market["rate_raw"], position_raw,
                              market["price_raw"], timestamp)
        positions.append({**entry, **sized, "position_raw": position_raw, "market": market})
    return {"state_block": state_block, "state_tag": tag, "state_timestamp": timestamp, "head_block": head,
            "chain_id": chain, "observer_blocks": observer_blocks, "observer_block_timestamps": observer_ts,
            "block_matches_observer": observer_blocks == [state_block] and observer_ts == [timestamp],
            "positions": positions}


def _write_jsonl(path: Path, rows: list[dict[str, Any]], mode: str = "a") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode, encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")


def _save_pool_cache(producer: QuoteProducer, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(producer.pool_cache, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")


def quote_positions(producer: QuoteProducer, rpc: BudgetedRpc, state: dict[str, Any],
                    symbols: dict[str, dict[str, Any]], only: set[str] | None,
                    out_cache: Path, pool_cache: Path, rpc_log: Path) -> dict[str, Any]:
    """Quote every liquidatable whitelisted position at its seized size. Appends one row per position as it
    completes, saving pool cache and raw log after each, so an early stop keeps all finished work."""
    tag = state["state_tag"]
    state_block = state["state_block"]
    timestamp = state["state_timestamp"]
    head = state["head_block"]
    loan_usd_cache: dict[str, tuple[float, str]] = {}
    counts: dict[str, int] = {"written": 0, "not_liquidatable_or_healthy": 0, "loan_not_whitelisted": 0,
                              "filtered_by_only_market": 0, "unpriced": 0, "stopped": 0}
    unpriced_reasons: list[str] = []
    stop_reason: str | None = None
    candidates = [p for p in state["positions"] if p.get("status") == "liquidatable"]
    candidates.sort(key=lambda p: (p["market"]["params"]["loan_token"] != USDC.lower(), -p["repaid_assets"]))
    counts["not_liquidatable_or_healthy"] = len(state["positions"]) - len(candidates)
    for position in candidates:
        mid, borrower = position["market_id"], position["borrower"]
        if only is not None and mid not in only:
            counts["filtered_by_only_market"] += 1
            continue
        params = position["market"]["params"]
        loan = params["loan_token"].lower()
        if loan not in LOAN_TOKENS:
            counts["loan_not_whitelisted"] += 1
            continue
        loan_symbol, loan_decimals = LOAN_TOKENS[loan]
        try:
            if mid in symbols:
                coll = symbols[mid]
                collateral_symbol, collateral_decimals = coll["collateral_token_symbol"], coll["collateral_token_decimals"]
            else:
                collateral_symbol = producer.token_symbol(params["collateral_token"], tag)
                collateral_decimals = producer.token_decimals(params["collateral_token"], tag)
            full_params = {**params, "loan_token_symbol": loan_symbol, "loan_token_decimals": loan_decimals,
                           "collateral_token_symbol": collateral_symbol,
                           "collateral_token_decimals": collateral_decimals}
            seized = position["seized_assets"]
            q1 = quote_sized(producer, full_params, mid, seized)
            q2 = quote_sized(producer, full_params, mid, 2 * seized)
            if loan == USDC.lower():
                loan_usd, loan_source = 1.0, "USDC=1 by definition"
            else:
                if loan not in loan_usd_cache:
                    synthetic = {"collateral_token": loan, "loan_token": USDC, "oracle": pa.ZERO_ADDRESS,
                                 "irm": pa.ZERO_ADDRESS, "lltv": 0, "loan_token_symbol": "USDC",
                                 "loan_token_decimals": 6, "collateral_token_symbol": loan_symbol,
                                 "collateral_token_decimals": loan_decimals}
                    qu = quote_sized(producer, synthetic, LOAN_USD_MARKET_ID, 10**loan_decimals)
                    if qu.get("quote_status") != "quoted":
                        raise ValueError("loan->USDC same-block quote has no route")
                    loan_usd_cache[loan] = (loan_usd_from_quote(int(qu["amount_out_raw"]), 10**loan_decimals,
                                                                loan_decimals),
                                            f"same-block quote {loan_symbol}->USDC at {tag} via quote_pair")
                loan_usd, loan_source = loan_usd_cache[loan]
        except ValueError as exc:
            # Unpriceable here (e.g. undecodable symbol, loan->USDC without route); nothing written for it.
            counts["unpriced"] += 1
            unpriced_reasons.append(f"{mid} {borrower}: {str(exc)[:120]}")
            continue
        except GateTrip as exc:
            stop_reason = f"{type(exc).__name__}: {exc}"
            counts["stopped"] += 1
            break
        except RpcFailure as exc:
            stop_reason = f"RpcFailure: {exc}"
            counts["stopped"] += 1
            break
        out_1x = int(q1["amount_out_raw"]) if q1.get("quote_status") == "quoted" else None
        out_2x = int(q2["amount_out_raw"]) if q2.get("quote_status") == "quoted" else None
        repaid = position["repaid_assets"]
        row: dict[str, Any] = {
            "market_id": mid, "borrower": borrower, "market_params": full_params,
            "quote_block": state_block, "head_block": head,
            "quoted_at_utc": datetime.now(timezone.utc).isoformat(),
            "quote_status": "quoted" if out_1x is not None else "no_route_quote",
            "amount_in_raw": str(seized), "amount_in_scope": SIZE_SCOPE,
            "amount_out_raw": str(out_1x) if out_1x is not None else None,
            "route": q1.get("route") if out_1x is not None else None,
            "best_venue": q1.get("best_venue"), "best_pools": q1.get("best_pools", []),
            "candidate_quotes": q1.get("candidate_quotes", []),
            "slipstream_verified": bool(q1.get("slipstream_verified")),
            "seized_assets": seized, "seized_assets_raw": str(seized), "collateral_raw": str(position["collateral_raw"]),
            "repaid_assets_raw": str(repaid), "repaid_shares_raw": str(position["repaid_shares"]),
            "lif": str(position["lif"]), "sizing_mode": position["sizing_mode"],
            "oracle_price_used": str(position["price"]), "state_block": state_block, "state_timestamp": timestamp,
            "quote_out_1x_raw": str(out_1x) if out_1x is not None else None,
            "quote_out_2x_raw": str(out_2x) if out_2x is not None else None,
            "quote_2x_status": q2.get("quote_status"),
            "loan_token_usd": loan_usd, "loan_token_usd_source": loan_source,
            "loan_token_decimals": loan_decimals, "repriced": False, "source": SOURCE_TAG,
        }
        if out_1x is None:
            row.update({"repay_usd": None, "route_depth_usd": None, "est_profit_usd": None,
                        "est_profit_usd_signed": None, "depth_basis": None, "slippage_2x_pct": None})
        else:
            econ = economics(out_1x, out_2x, repaid, loan_usd, loan_decimals)
            row.update({"repay_usd": _positive_or_none(econ["repay_usd"]),
                        "route_depth_usd": _positive_or_none(econ["route_depth_usd"]),
                        "depth_basis": econ["depth_basis"], "slippage_2x_pct": econ["slippage_2x_pct"],
                        "est_profit_usd_signed": econ["est_profit_usd_signed"],
                        "est_profit_usd": _positive_or_none(econ["est_profit_usd_signed"])})
        _write_jsonl(out_cache, [row])
        _save_pool_cache(producer, pool_cache)
        counts["written"] += 1
        _write_rpc_log(rpc, rpc_log)
    _write_rpc_log(rpc, rpc_log)
    return {"counts": counts, "stop_reason": stop_reason, "unpriced_reasons": unpriced_reasons[:20]}


def _write_rpc_log(rpc: BudgetedRpc, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # c2 fix: shared gates (SharedRpcGate / RoundBudgetedRpc) may lack .log/.seq; never crash the pipeline on logging.
    log = list(getattr(rpc, "log", None) or [])[-2000:]
    path.write_text(json.dumps({"endpoint": ENDPOINT, "requests_sent": getattr(rpc, "seq", None), "log": log},
                               indent=1, sort_keys=True), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    build = sub.add_parser("build", help="state reads at one block, then sized quotes (gated RPC)")
    build.add_argument("--positions", type=Path, required=True, help="observer rows (JSONL)")
    build.add_argument("--state-block", type=int, required=True)
    build.add_argument("--registry-rows", type=Path, default=None, help="registry rows JSONL (hash-checked hints)")
    build.add_argument("--out-cache", type=Path, required=True)
    build.add_argument("--checkpoint", type=Path, required=True, help="state JSON; reused if it exists")
    build.add_argument("--pool-cache", type=Path, required=True)
    build.add_argument("--rpc-log", type=Path, required=True)
    build.add_argument("--only-market", action="append", default=None, help="repeatable market_id filter")
    build.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    build.add_argument("--state-only", action="store_true", help="write the checkpoint and stop")
    args = parser.parse_args(argv)

    watch = [row for row in read_validated_jsonl(args.positions, observer_issues)
             if float(row["hf_at_b0"]) < HF_WATCH_MAX]
    hints = _load_hints(args.registry_rows)
    symbols = _load_registry_symbols(args.registry_rows)
    rpc = BudgetedRpc(ENDPOINT, args.max_requests)
    producer = QuoteProducer(rpc, runtime_dir=args.checkpoint.parent, registry_out=args.checkpoint.parent / "unused",
                             quotes_out=args.out_cache, pool_cache_path=args.pool_cache,
                             pool_ttl_s=POOL_TTL_S)
    try:
        if args.checkpoint.exists():
            state = json.loads(args.checkpoint.read_text(encoding="utf-8"))
            if state["state_block"] != args.state_block:
                raise SystemExit("checkpoint is for a different state block")
            state_source = "checkpoint"
        else:
            state = collect_state(rpc, watch, hints, args.state_block)
            args.checkpoint.parent.mkdir(parents=True, exist_ok=True)
            args.checkpoint.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            state_source = "rpc"
        producer.current_block_number = args.state_block
        producer.current_block_tag = state["state_tag"]
        summary: dict[str, Any] = {"state_source": state_source, "state_block": args.state_block,
                                   "watchlist": len(watch),
                                   "liquidatable": sum(1 for p in state["positions"] if p.get("status") == "liquidatable"),
                                   "statuses": {f"{p['market_id'][:10]}:{p['borrower'][:10]}": p.get("status")
                                                for p in state["positions"]}}
        if not args.state_only:
            _write_jsonl(args.out_cache, [], mode="w")  # truncate: this run rebuilds the cache file
            result = quote_positions(producer, rpc, state, symbols,
                                     set(m.lower() for m in args.only_market) if args.only_market else None,
                                     args.out_cache, args.pool_cache, args.rpc_log)
            summary.update(result)
        _write_rpc_log(rpc, args.rpc_log)
        summary["requests_sent"] = rpc.seq
        print(json.dumps(summary, indent=1, sort_keys=True, default=str))
        return 0
    except GateTrip as exc:
        _write_rpc_log(rpc, args.rpc_log)
        print(json.dumps({"status": "stopped", "reason": str(exc), "requests_sent": rpc.seq}, sort_keys=True))
        return 3
    except RpcFailure as exc:
        _write_rpc_log(rpc, args.rpc_log)
        print(json.dumps({"status": "rpc_failure", "reason": str(exc), "requests_sent": rpc.seq}, sort_keys=True))
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
