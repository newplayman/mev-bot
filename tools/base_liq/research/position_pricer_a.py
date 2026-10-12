#!/usr/bin/env python3
"""G3a: Morpho Blue liquidation arithmetic (position pricer, part A).

Integer arithmetic mirrors Morpho Blue v1 source:
  src/libraries/MathLib.sol      (wMulDown, wDivDown, wDivUp, mulDivDown/Up, wTaylorCompounded)
  src/libraries/SharesMathLib.sol (VIRTUAL_SHARES=1e6, VIRTUAL_ASSETS=1, toAssets*/toShares*)
  src/libraries/ConstantsLib.sol  (ORACLE_PRICE_SCALE=1e36, LIQUIDATION_CURSOR=0.3e18, MAX_LIF=1.15e18)
  src/Morpho.sol                  (_accrueInterest, _isHealthy, liquidate)

Network use is limited to `fetch`, which captures raw eth_call / log returns into
fixtures/g3a_case_<name>.json. All network calls go through SerializedGate:
one in flight, <=3 rps, explicit User-Agent, and any HTTP 4xx/429 or RPC rate-limit
stops the run with no retry. Endpoints are probed in order for archive eth_call
support at the state block; the first that answers is used for the whole run.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eth_utils import keccak
try:
    from research import host_rpc_guard
except ImportError:
    import host_rpc_guard

MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
CHAIN_ID = 8453
ZERO_ADDRESS = "0x" + "00" * 20

WAD = 10**18
ORACLE_PRICE_SCALE = 10**36
VIRTUAL_SHARES = 10**6
VIRTUAL_ASSETS = 1
LIQUIDATION_CURSOR = 3 * 10**17  # 0.3e18
MAX_LIQUIDATION_INCENTIVE_FACTOR = 115 * 10**16  # 1.15e18
UINT128_MAX = 2**128 - 1

# Only mainnet.base.org is used (archive eth_call verified). Other endpoints were 403/525 in the first run.
ENDPOINTS = ("https://mainnet.base.org",)
USER_AGENT = "c112-g3a-pricer/1.0"

SIG_MARKET = "market(bytes32)"
SIG_POSITION = "position(bytes32,address)"
SIG_PRICE = "price()"
SIG_BORROW_RATE_VIEW = (
    "borrowRateView((address,address,address,address,uint256),"
    "(uint128,uint128,uint128,uint128,uint128,uint128))"
)
SIG_LIQUIDATE_EVENT = "Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"


def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


LIQUIDATE_TOPIC = "0x" + keccak(text=SIG_LIQUIDATE_EVENT).hex()


# ---------------------------------------------------------------- math (MathLib / SharesMathLib)

def mul_div_down(x: int, y: int, d: int) -> int:
    return (x * y) // d


def mul_div_up(x: int, y: int, d: int) -> int:
    return (x * y + (d - 1)) // d


def w_mul_down(x: int, y: int) -> int:
    return mul_div_down(x, y, WAD)


def w_div_down(x: int, y: int) -> int:
    return mul_div_down(x, WAD, y)


def w_div_up(x: int, y: int) -> int:
    return mul_div_up(x, WAD, y)


def to_shares_down(assets: int, total_assets: int, total_shares: int) -> int:
    return mul_div_down(assets, total_shares + VIRTUAL_SHARES, total_assets + VIRTUAL_ASSETS)


def to_assets_down(shares: int, total_assets: int, total_shares: int) -> int:
    return mul_div_down(shares, total_assets + VIRTUAL_ASSETS, total_shares + VIRTUAL_SHARES)


def to_shares_up(assets: int, total_assets: int, total_shares: int) -> int:
    return mul_div_up(assets, total_shares + VIRTUAL_SHARES, total_assets + VIRTUAL_ASSETS)


def to_assets_up(shares: int, total_assets: int, total_shares: int) -> int:
    return mul_div_up(shares, total_assets + VIRTUAL_ASSETS, total_shares + VIRTUAL_SHARES)


def w_taylor_compounded(x: int, n: int) -> int:
    """MathLib.wTaylorCompounded: x*n + (x*n)^2/2 + (x*n)^3/6 in WAD units, rounded down per term."""
    first = x * n
    second = mul_div_down(first, first, 2 * WAD)
    third = mul_div_down(second, first, 3 * WAD)
    return first + second + third


def liquidation_incentive_factor(lltv: int) -> int:
    """min(1.15e18, WAD.wDivDown(WAD - LIQUIDATION_CURSOR.wMulDown(WAD - lltv)))."""
    return min(
        MAX_LIQUIDATION_INCENTIVE_FACTOR,
        w_div_down(WAD, WAD - w_mul_down(LIQUIDATION_CURSOR, WAD - lltv)),
    )


# ---------------------------------------------------------------- state

@dataclass(frozen=True)
class MarketParams:
    loan_token: str
    collateral_token: str
    oracle: str
    irm: str
    lltv: int


@dataclass(frozen=True)
class Market:
    total_supply_assets: int
    total_supply_shares: int
    total_borrow_assets: int
    total_borrow_shares: int
    last_update: int
    fee: int


@dataclass(frozen=True)
class Position:
    supply_shares: int
    borrow_shares: int
    collateral: int


@dataclass(frozen=True)
class Liquidation:
    repaid_shares: int
    repaid_assets: int
    seized_assets: int
    bad_debt_shares: int
    bad_debt_assets: int
    healthy_at_state: bool
    liquidation_incentive_factor: int


def _addr_word(address: str) -> bytes:
    raw = bytes.fromhex(address[2:].lower())
    if len(raw) != 20:
        raise ValueError(f"bad address: {address}")
    return b"\x00" * 12 + raw


def _uint_word(value: int) -> bytes:
    if not 0 <= value < 2**256:
        raise ValueError("uint256 out of range")
    return value.to_bytes(32, "big")


def market_id(params: MarketParams) -> str:
    """Morpho Id = keccak256(abi.encode(MarketParams)), five static words."""
    data = b"".join([
        _addr_word(params.loan_token),
        _addr_word(params.collateral_token),
        _addr_word(params.oracle),
        _addr_word(params.irm),
        _uint_word(params.lltv),
    ])
    return "0x" + keccak(data).hex()


def accrue_interest(market: Market, params: MarketParams, borrow_rate: int, timestamp: int) -> Market:
    """Morpho._accrueInterest. `borrow_rate` is IRM.borrowRate(params, market) on the pre-accrual market."""
    elapsed = timestamp - market.last_update
    if elapsed == 0:
        return market
    total_supply_assets = market.total_supply_assets
    total_supply_shares = market.total_supply_shares
    total_borrow_assets = market.total_borrow_assets
    if params.irm != ZERO_ADDRESS:
        interest = w_mul_down(total_borrow_assets, w_taylor_compounded(borrow_rate, elapsed))
        total_borrow_assets += interest
        total_supply_assets += interest
        if market.fee != 0:
            fee_amount = w_mul_down(interest, market.fee)
            fee_shares = to_shares_down(fee_amount, total_supply_assets - fee_amount, total_supply_shares)
            total_supply_shares += fee_shares
    _check_u128(total_supply_assets, total_supply_shares, total_borrow_assets)
    return Market(total_supply_assets, total_supply_shares, total_borrow_assets,
                  market.total_borrow_shares, timestamp, market.fee)


def _check_u128(*values: int) -> None:
    for value in values:
        if not 0 <= value <= UINT128_MAX:
            raise ValueError("uint128 overflow")


def is_healthy(market: Market, position: Position, params: MarketParams, price: int) -> bool:
    """Morpho._isHealthy(params, id, borrower, collateralPrice)."""
    borrowed = to_assets_up(position.borrow_shares, market.total_borrow_assets, market.total_borrow_shares)
    max_borrow = w_mul_down(mul_div_down(position.collateral, price, ORACLE_PRICE_SCALE), params.lltv)
    return max_borrow >= borrowed


def liquidate(market: Market, position: Position, params: MarketParams, price: int, *,
              seized_assets: int = 0, repaid_shares: int = 0,
              check_health: bool = True, enforce_bounds: bool = True) -> Liquidation:
    """Morpho.liquidate arithmetic on an already-accrued market.

    Exactly one of seized_assets / repaid_shares must be non-zero (Morpho: exactlyOneZero).
    check_health=False reports healthy_at_state instead of raising. enforce_bounds=False
    floors balances at zero instead of raising when repaid/seized exceed the stored state
    (used only to replay an event whose state was read one block early).
    """
    if (seized_assets > 0) == (repaid_shares > 0):
        raise ValueError("exactly one of seized_assets / repaid_shares must be > 0")
    healthy = is_healthy(market, position, params, price)
    if check_health and healthy:
        raise ValueError("HEALTHY_POSITION: liquidate would revert")
    lif = liquidation_incentive_factor(params.lltv)

    if seized_assets > 0:
        quoted = mul_div_up(seized_assets, price, ORACLE_PRICE_SCALE)
        repaid_shares = to_shares_up(w_div_up(quoted, lif), market.total_borrow_assets,
                                     market.total_borrow_shares)
    else:
        # Source: seizedAssets = toAssetsDown(repaidShares).wMulDown(LIF).mulDivDown(ORACLE, price)
        seized_assets = mul_div_down(
            w_mul_down(to_assets_down(repaid_shares, market.total_borrow_assets, market.total_borrow_shares), lif),
            ORACLE_PRICE_SCALE, price)

    repaid_assets = to_assets_up(repaid_shares, market.total_borrow_assets, market.total_borrow_shares)

    if enforce_bounds:
        if repaid_shares > position.borrow_shares:
            raise ValueError("repaid shares exceed borrow shares (Morpho reverts)")
        if seized_assets > position.collateral:
            raise ValueError("seized assets exceed collateral (Morpho reverts)")

    borrow_shares = max(0, position.borrow_shares - repaid_shares)
    total_borrow_shares = max(0, market.total_borrow_shares - repaid_shares)
    total_borrow_assets = max(0, market.total_borrow_assets - repaid_assets)  # zeroFloorSub
    collateral = max(0, position.collateral - seized_assets)

    bad_debt_shares = 0
    bad_debt_assets = 0
    if collateral == 0:
        bad_debt_shares = borrow_shares
        bad_debt_assets = min(
            total_borrow_assets,
            to_assets_up(bad_debt_shares, total_borrow_assets, total_borrow_shares))

    return Liquidation(
        repaid_shares=repaid_shares,
        repaid_assets=repaid_assets,
        seized_assets=seized_assets,
        bad_debt_shares=bad_debt_shares,
        bad_debt_assets=bad_debt_assets,
        healthy_at_state=healthy,
        liquidation_incentive_factor=lif,
    )


def full_liquidation(market: Market, position: Position, params: MarketParams, price: int) -> Liquidation:
    """Full liquidation of an unhealthy position.

    Repays the whole borrow (repaidShares = borrowShares) when the seized collateral fits.
    If it would exceed collateral (Morpho reverts), the liquidator seizes all collateral
    instead (seized-assets mode) and repays what that buys; the rest becomes bad debt.
    """
    lif = liquidation_incentive_factor(params.lltv)
    seized_for_full_repay = mul_div_down(
        w_mul_down(to_assets_down(position.borrow_shares, market.total_borrow_assets, market.total_borrow_shares), lif),
        ORACLE_PRICE_SCALE, price)
    if seized_for_full_repay <= position.collateral:
        return liquidate(market, position, params, price, repaid_shares=position.borrow_shares, check_health=False)
    return liquidate(market, position, params, price, seized_assets=position.collateral, check_health=False)


# ---------------------------------------------------------------- raw return parsing

def _words(hex_result: str, count: int) -> list[int]:
    if not isinstance(hex_result, str) or not hex_result.startswith("0x"):
        raise ValueError("eth_call result is not hex")
    raw = bytes.fromhex(hex_result[2:])
    if len(raw) < 32 * count:
        raise ValueError(f"eth_call result has {len(raw)} bytes, need {32 * count}")
    return [int.from_bytes(raw[i * 32:(i + 1) * 32], "big") for i in range(count)]


def parse_market(hex_result: str) -> Market:
    s, ss, b, bs, last, fee = _words(hex_result, 6)
    _check_u128(s, ss, b, bs, last, fee)
    return Market(s, ss, b, bs, last, fee)


def parse_position(hex_result: str) -> Position:
    supply_shares, borrow_shares, collateral = _words(hex_result, 3)
    _check_u128(borrow_shares, collateral)
    return Position(supply_shares, borrow_shares, collateral)


def parse_uint(hex_result: str) -> int:
    return _words(hex_result, 1)[0]


def decode_liquidate_log(log: dict[str, Any]) -> dict[str, Any]:
    topics = log["topics"]
    if topics[0].lower() != LIQUIDATE_TOPIC:
        raise ValueError("not a Morpho Liquidate log")
    repaid_assets, repaid_shares, seized_assets, bad_debt_assets, bad_debt_shares = _words(log["data"], 5)
    return {
        "market_id": topics[1].lower(),
        "caller": "0x" + topics[2][-40:].lower(),
        "borrower": "0x" + topics[3][-40:].lower(),
        "repaid_assets": repaid_assets,
        "repaid_shares": repaid_shares,
        "seized_assets": seized_assets,
        "bad_debt_assets": bad_debt_assets,
        "bad_debt_shares": bad_debt_shares,
    }


def _pad_address(address: str) -> str:
    return "0x" + address[2:].lower().rjust(64, "0")


def _pad_uint(value: int) -> str:
    return format(value, "064x")


def calldata_market(mid: str) -> str:
    return "0x" + selector(SIG_MARKET).hex() + mid[2:].lower().rjust(64, "0")


def calldata_position(mid: str, borrower: str) -> str:
    return "0x" + selector(SIG_POSITION).hex() + mid[2:].lower().rjust(64, "0") + borrower[2:].lower().rjust(64, "0")


def calldata_price() -> str:
    return "0x" + selector(SIG_PRICE).hex()


def calldata_borrow_rate_view(params: MarketParams, market: Market) -> str:
    body = (
        _pad_address(params.loan_token)[2:] + _pad_address(params.collateral_token)[2:]
        + _pad_address(params.oracle)[2:] + _pad_address(params.irm)[2:] + _pad_uint(params.lltv)
        + _pad_uint(market.total_supply_assets) + _pad_uint(market.total_supply_shares)
        + _pad_uint(market.total_borrow_assets) + _pad_uint(market.total_borrow_shares)
        + _pad_uint(market.last_update) + _pad_uint(market.fee)
    )
    return "0x" + selector(SIG_BORROW_RATE_VIEW).hex() + body


# ---------------------------------------------------------------- replay of a captured case

def replay_case(case: dict[str, Any]) -> dict[str, Any]:
    """Recompute repaid/seized/bad-debt from raw captured returns, offline.

    repaidAssets does not depend on the oracle price. seizedAssets is computed with the
    price read at block-1 (primary), and also with the price implied by the event and with
    the price read at the liquidation block (diagnostics for in-block oracle updates).
    """
    p = case["market_params"]
    params = MarketParams(p["loan_token"], p["collateral_token"], p["oracle"], p["irm"], int(p["lltv"]))
    raw = case["raw"]
    if market_id(params).lower() != case["market_id"].lower():
        raise ValueError("market params do not hash to market_id")
    state = parse_market(raw["market"])
    position = parse_position(raw["position"])
    price = parse_uint(raw["price"])
    rate = parse_uint(raw["borrow_rate_view"])
    timestamp = int(raw["block_timestamp"], 16)
    accrued = accrue_interest(state, params, rate, timestamp)
    event = decode_liquidate_log(raw["liquidate_log"])
    if event["market_id"] != case["market_id"].lower() or event["borrower"] != case["borrower"].lower():
        raise ValueError("Liquidate log does not match case market/borrower")

    replayed = liquidate(accrued, position, params, price,
                         repaid_shares=event["repaid_shares"], check_health=False, enforce_bounds=False)
    lif = replayed.liquidation_incentive_factor
    assets_down = to_assets_down(event["repaid_shares"], accrued.total_borrow_assets, accrued.total_borrow_shares)
    pre_fee = w_mul_down(assets_down, lif)

    implied_price = None
    seized_with_implied = None
    if event["seized_assets"] > 0:
        implied_price = ORACLE_PRICE_SCALE * pre_fee // event["seized_assets"]
        seized_with_implied = mul_div_down(pre_fee, ORACLE_PRICE_SCALE, implied_price)

    price_at_n = parse_uint(raw["price_at_liquidation_block"]) if "price_at_liquidation_block" in raw else None
    seized_with_price_n = mul_div_down(pre_fee, ORACLE_PRICE_SCALE, price_at_n) if price_at_n else None

    fields = {
        "repaid_assets": (replayed.repaid_assets, event["repaid_assets"]),
        "seized_assets": (replayed.seized_assets, event["seized_assets"]),
        "bad_debt_assets": (replayed.bad_debt_assets, event["bad_debt_assets"]),
        "bad_debt_shares": (replayed.bad_debt_shares, event["bad_debt_shares"]),
    }
    errors = {name: pct_error(computed, expected) for name, (computed, expected) in fields.items()}
    return {
        "computed": {name: computed for name, (computed, _) in fields.items()},
        "event": {name: expected for name, (_, expected) in fields.items()},
        "error_pct": errors,
        "healthy_at_state": replayed.healthy_at_state,
        "oracle_price_block_minus_1": price,
        "oracle_price_implied_by_event": implied_price,
        "price_error_pct_block_minus_1_vs_implied": pct_error(price, implied_price) if implied_price else None,
        "seized_with_implied_price": seized_with_implied,
        "error_pct_seized_with_implied_price": (pct_error(seized_with_implied, event["seized_assets"])
                                                if seized_with_implied is not None else None),
        "oracle_price_at_liquidation_block_end": price_at_n,
        "error_pct_seized_with_price_at_block_end": (pct_error(seized_with_price_n, event["seized_assets"])
                                                     if seized_with_price_n is not None else None),
        "lif": lif,
    }


def pct_error(computed: int, expected: int) -> float:
    if expected == 0:
        return 0.0 if computed == 0 else float("inf")
    return abs(computed - expected) * 100.0 / abs(expected)


# ---------------------------------------------------------------- gated RPC (fixture capture only)

class GateTrip(Exception):
    """HTTP 4xx/429 or RPC rate limit: stop, do not retry."""


class RpcFailure(Exception):
    """Transport or JSON-RPC error that is not a rate limit."""


class SerializedGate:
    def __init__(self, url: str, max_rps: float = 1.0, timeout_s: float = 15.0):
        if not url.startswith("https://") or "@" in url:
            raise ValueError("RPC URL must be HTTPS without embedded credentials")
        if not 0 < max_rps <= 1.0:
            raise ValueError("max_rps must be in (0, 1]")
        self.url = url
        self.min_gap = 1.0 / max_rps + 0.005
        self.timeout_s = timeout_s
        self._lock = threading.Lock()
        self._last = 0.0
        self.requests = 0

    def call(self, method: str, params: list[Any]) -> Any:
        with self._lock:
            wait = self.min_gap - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            body = json.dumps({"jsonrpc": "2.0", "id": self.requests, "method": method, "params": params}).encode()
            request = urllib.request.Request(
                self.url, body, {"Content-Type": "application/json", "User-Agent": USER_AGENT})
            try:
                with host_rpc_guard.acquire(self.url):
                    with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                        payload = json.loads(response.read())
            except host_rpc_guard.HostBanned as exc:
                raise GateTrip(f"Host banned: {exc}") from exc
            except urllib.error.HTTPError as exc:
                if host_rpc_guard.is_rate_limit_error(exc):
                    host_rpc_guard.report_rate_limit(self.url, reason=f"HTTP {exc.code} rate limit")
                if 400 <= exc.code < 500:
                    raise GateTrip(f"HTTP {exc.code}; stopped without retry") from None
                raise RpcFailure(f"HTTP {exc.code}") from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise RpcFailure(f"transport failure: {type(exc).__name__}") from None
        if not isinstance(payload, dict):
            raise RpcFailure("non-object JSON-RPC response")
        if "error" in payload:
            err = payload["error"]
            message = str(err.get("message", "")) if isinstance(err, dict) else str(err)
            lowered = message.lower()
            if host_rpc_guard.is_rate_limit_error(err) or any(term in lowered for term in ("429", "rate limit", "request limit", "too many requests", "throttl")):
                host_rpc_guard.report_rate_limit(self.url, reason=f"RPC rate limit: {message[:100]}")
                raise GateTrip(f"RPC rate limit: {message[:160]}")
            raise RpcFailure(f"JSON-RPC error for {method}: {message[:200]}")
        return payload.get("result")


def _eth_call(gate: SerializedGate, to: str, data: str, block_tag: str) -> str:
    result = gate.call("eth_call", [{"to": to, "data": data}, block_tag])
    if not isinstance(result, str):
        raise RpcFailure("eth_call returned no result")
    return result


SIG_ID_TO_PARAMS = "idToMarketParams(bytes32)"


def calldata_id_to_params(mid: str) -> str:
    return "0x" + selector(SIG_ID_TO_PARAMS).hex() + mid[2:].lower().rjust(64, "0")


def parse_market_params(hex_result: str) -> MarketParams:
    loan, collateral, oracle, irm, lltv = _words(hex_result, 5)
    for word in (loan, collateral, oracle, irm):
        if word >= 2**160:
            raise ValueError("address word out of range")
    return MarketParams("0x" + format(loan, "040x"), "0x" + format(collateral, "040x"),
                        "0x" + format(oracle, "040x"), "0x" + format(irm, "040x"), lltv)


def fetch_tx(gate: SerializedGate, name: str, tx_hash: str, out_dir: Path,
             expect_block: int | None = None) -> list[Path]:
    """Capture raw returns for every Morpho Liquidate log in tx_hash.

    One fixture per log: out_dir/g3a_case_<name>.json when the tx has one Liquidate log,
    otherwise out_dir/g3a_case_<name>_L<k>.json. Market id and borrower come from the log topics.
    Market params come from idToMarketParams(id) at block-1 (hash checked). All state reads are
    at block-1 (historical eth_call), plus one diagnostic price() read at the liquidation block.
    Market-level reads are cached within the tx. Any GateTrip or RPC failure raises
    RuntimeError and the caller stops the whole run.
    """
    paths: list[Path] = []
    try:
        receipt = gate.call("eth_getTransactionReceipt", [tx_hash])
        if not receipt:
            raise RpcFailure("receipt not found")
        if receipt.get("status") != "0x1":
            raise RpcFailure("transaction status is not success")
        liq_logs = [lg for lg in receipt["logs"]
                    if lg["address"].lower() == MORPHO.lower() and lg["topics"][0].lower() == LIQUIDATE_TOPIC]
        if not liq_logs:
            raise RpcFailure("no Morpho Liquidate log in receipt")
        liq_block = int(receipt["blockNumber"], 16)
        if expect_block is not None and liq_block != expect_block:
            raise RpcFailure(f"receipt block {liq_block} != expected {expect_block}")
        pre_tag = hex(liq_block - 1)
        block = gate.call("eth_getBlockByNumber", [hex(liq_block), False])
        cache: dict[str, dict[str, Any]] = {}
        for index, log in enumerate(liq_logs):
            mid = log["topics"][1].lower()
            borrower = "0x" + log["topics"][3][-40:].lower()
            if mid not in cache:
                params_raw = _eth_call(gate, MORPHO, calldata_id_to_params(mid), pre_tag)
                params = parse_market_params(params_raw)
                if market_id(params).lower() != mid:
                    raise RpcFailure("idToMarketParams does not hash to the log market id")
                market_raw = _eth_call(gate, MORPHO, calldata_market(mid), pre_tag)
                price_raw = _eth_call(gate, params.oracle, calldata_price(), pre_tag)
                rate_raw = _eth_call(gate, params.irm,
                                     calldata_borrow_rate_view(params, parse_market(market_raw)), pre_tag)
                price_n_raw = _eth_call(gate, params.oracle, calldata_price(), hex(liq_block))
                cache[mid] = {"params": params, "params_raw": params_raw, "market": market_raw,
                              "price": price_raw, "rate": rate_raw, "price_n": price_n_raw}
            c = cache[mid]
            position_raw = _eth_call(gate, MORPHO, calldata_position(mid, borrower), pre_tag)
            case_name = name if len(liq_logs) == 1 else f"{name}_L{index}"
            case = {
                "case": case_name,
                "chain_id": CHAIN_ID,
                "morpho": MORPHO,
                "tx_hash": tx_hash.lower(),
                "log_index_in_receipt": int(log["logIndex"], 16) if "logIndex" in log else None,
                "market_id": mid,
                "borrower": borrower,
                "market_params": {
                    "loan_token": c["params"].loan_token, "collateral_token": c["params"].collateral_token,
                    "oracle": c["params"].oracle, "irm": c["params"].irm, "lltv": str(c["params"].lltv),
                },
                "market_params_source": "Morpho.idToMarketParams(id) eth_call at block-1 (hash checked)",
                "liquidation_block": liq_block,
                "state_block_tag": pre_tag,
                "endpoint": ENDPOINTS[0],
                "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "requests_so_far_in_run": gate.requests,
                "raw": {
                    "receipt_liquidate_log": {"address": log["address"], "topics": log["topics"], "data": log["data"]},
                    "block_timestamp": block["timestamp"],
                    "id_to_market_params": c["params_raw"],
                    "market": c["market"],
                    "position": position_raw,
                    "price": c["price"],
                    "borrow_rate_view": c["rate"],
                    "price_at_liquidation_block": c["price_n"],
                    "liquidate_log": {"topics": log["topics"], "data": log["data"]},
                },
            }
            case["replay_check"] = replay_case(case)
            out_path = out_dir / f"g3a_case_{case_name}.json"
            out_path.write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
            paths.append(out_path)
    except GateTrip as exc:
        raise RuntimeError(f"GATE STOP for {name}: {exc}; no retry") from None
    except RpcFailure as exc:
        raise RuntimeError(f"RPC FAILURE for {name}: {exc}") from None
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    fetch = sub.add_parser("fetch", help="capture raw returns for liquidation txs (gated RPC, shared 1 rps gate)")
    fetch.add_argument("--out-dir", required=True)
    fetch.add_argument("--case", action="append", required=True,
                       help="NAME:BLOCK:TXHASH; repeated; run stops at the first gate trip")
    replay = sub.add_parser("replay", help="recompute one captured case offline")
    replay.add_argument("fixture")
    args = parser.parse_args(argv)

    if args.cmd == "replay":
        result = replay_case(json.loads(Path(args.fixture).read_text(encoding="utf-8")))
        print(json.dumps(result, indent=2, default=str))
        return 0

    gate = SerializedGate(ENDPOINTS[0], max_rps=1.0)
    for spec in args.case:
        name, block_text, tx_hash = spec.split(":", 2)
        try:
            paths = fetch_tx(gate, name, tx_hash, Path(args.out_dir), expect_block=int(block_text))
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            print(f"requests used: {gate.requests}", file=sys.stderr)
            return 3
        for path in paths:
            print(f"wrote {path}")
    print(f"requests used: {gate.requests}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
