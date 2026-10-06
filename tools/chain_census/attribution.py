#!/usr/bin/env python3
"""
tools/chain_census/attribution.py: Incumbent arbitrageur transaction identification & attribution matching.
Conforms strictly to r2 specifications:
- Cyclic arbitrage detection:
  - Deduces token_in and token_out for each leg using pool metadata.
  - Enforces strict consecutive token continuity: leg[i].token_out == leg[i+1].token_in.
  - Enforces strict cycle closure: leg[-1].token_out == leg[0].token_in.
  - Drops non-cyclic multi-hop trades and mixed-token endings.
- Authentic gross profit:
  - Formatted as {token, raw_amount, usd|null}.
  - Converts to USD strictly via decimals and USD price; null if non-derivable; NEVER defaults to /1e18.
- Attribution matching rules:
  - Opportunities are end-of-block states: incumbent tx must execute at block >= open_block + 1 (lag >= 1, lag = 0 strictly rejected).
  - Empty pool opportunities are never matched.
  - One-to-one incumbent exclusivity: each incumbent tx is attributed to exactly one opportunity (earliest opened matching opp).
  - Exact match requirements: 2-leg matches pools and token direction; 3-leg strictly matches pools, tokens, and direction.
  - In-block tie breaking: selects incumbent with minimum transaction_index.
"""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
from Crypto.Hash import keccak


def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")

SWAP_TOPICS = {
    TOPIC_V2_SWAP.lower(): "V2",
    TOPIC_V3_SWAP.lower(): "V3",
    TOPIC_PANCAKE_V3_SWAP.lower(): "V3",
    TOPIC_V4_SWAP.lower(): "V4",
}


V4_SWAP_SIGN_NOTE = "V4 Swap event amounts are swapper-perspective (neg = paid in); not verified against a live chain sample (OPEN_ISSUE)"


def _to_signed(val: int, bits: int = 256) -> int:
    if val >= (1 << (bits - 1)):
        return val - (1 << bits)
    return val


def parse_int_value(value: Any, default: int = 0) -> int:
    """Parse RPC quantities and decoded decimal integers with one hex/int rule."""
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return int(value, 16 if value.lower().startswith("0x") else 10)
    return int(value)


@dataclass
class IncumbentTx:
    tx_hash: str
    block_number: int
    transaction_index: int
    invoker_from: str
    invoker_to: str
    swap_count: int
    pools: List[str]
    tokens: List[str]
    cycle_token: str
    raw_profit: int
    gross_profit_usd: Optional[float]
    gross_profit_info: Dict[str, Any]
    last_recipient: Optional[str] = None
    validation: Optional[Dict[str, Any]] = None

    @property
    def invoker(self) -> str:
        return self.invoker_from

    @property
    def gross_profit(self) -> Optional[float]:
        return self.gross_profit_usd


def parse_swap_leg(
    log: Dict[str, Any],
    pool_meta_map: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Extracts standardized leg details from a swap event:
    deduces token_in, token_out, amount_in, amount_out.
    """
    topics = log.get("topics") or []
    if not topics:
        return None
    t0 = topics[0].lower()
    venue = SWAP_TOPICS.get(t0)
    if not venue:
        return None

    data_hex = (log.get("data") or "").replace("0x", "")
    tx_hash = (log.get("transactionHash") or "").lower()
    bn = parse_int_value(log.get("blockNumber"))
    tx_idx = parse_int_value(log.get("transactionIndex"))
    log_idx = parse_int_value(log.get("logIndex"))

    # Invoker fields
    tx_from = (log.get("tx_from") or log.get("from") or "").lower()
    tx_to = (log.get("tx_to") or log.get("to") or "").lower()

    if venue == "V4":
        if len(topics) < 2:
            return None
        pool_key = topics[1].lower()
    else:
        pool_key = (log.get("address") or "").lower()

    meta = (pool_meta_map or {}).get(pool_key, {})
    t0_addr = meta.get("token0", "").lower()
    t1_addr = meta.get("token1", "").lower()

    token_in = ""
    token_out = ""
    amount_in = 0
    amount_out = 0
    leg_recipient = ""

    if venue == "V2":
        if len(data_hex) < 256:
            return None
        a0_in = int(data_hex[0:64], 16)
        a1_in = int(data_hex[64:128], 16)
        a0_out = int(data_hex[128:192], 16)
        a1_out = int(data_hex[192:256], 16)

        sender = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
        to_addr = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        leg_recipient = to_addr
        if not tx_from:
            tx_from = sender
        if not tx_to:
            tx_to = to_addr

        if a0_in > 0 and a1_out > 0:
            token_in = t0_addr
            token_out = t1_addr
            amount_in = a0_in
            amount_out = a1_out
        elif a1_in > 0 and a0_out > 0:
            token_in = t1_addr
            token_out = t0_addr
            amount_in = a1_in
            amount_out = a0_out

    elif venue == "V3":
        if len(data_hex) < 128:
            return None
        amt0 = _to_signed(int(data_hex[0:64], 16), 256)
        amt1 = _to_signed(int(data_hex[64:128], 16), 256)

        sender = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
        recipient = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
        leg_recipient = recipient
        if not tx_from:
            tx_from = sender
        if not tx_to:
            tx_to = recipient

        # In V3, user pays amt > 0, receives amt < 0
        if amt0 > 0 and amt1 < 0:
            token_in = t0_addr
            token_out = t1_addr
            amount_in = amt0
            amount_out = -amt1
        elif amt1 > 0 and amt0 < 0:
            token_in = t1_addr
            token_out = t0_addr
            amount_in = amt1
            amount_out = -amt0

    elif venue == "V4":
        # Real ABI (radar_full_scanner.decode_v4_swap_log): topics = [sig, poolId, sender];
        # data = 6 words: amount0 int128, amount1 int128, sqrtPriceX96, liquidity, tick, fee.
        if len(topics) < 3 or len(data_hex) < 384:
            return None
        sender = ("0x" + topics[2][-40:]).lower()
        # int128 values are sign-extended to 32 bytes -> decode as signed 256.
        amt0 = _to_signed(int(data_hex[0:64], 16), 256)
        amt1 = _to_signed(int(data_hex[64:128], 16), 256)
        if not tx_from:
            tx_from = sender

        # V4 event amounts are the swapper's BalanceDelta: negative = swapper pays the pool,
        # positive = swapper receives (opposite sign to V3). See V4_SWAP_SIGN_NOTE.
        if amt0 < 0 and amt1 > 0:
            token_in = t0_addr
            token_out = t1_addr
            amount_in = -amt0
            amount_out = amt1
        elif amt1 < 0 and amt0 > 0:
            token_in = t1_addr
            token_out = t0_addr
            amount_in = -amt1
            amount_out = amt0

    if not token_in or not token_out or amount_in <= 0 or amount_out <= 0:
        return None

    return {
        "venue": venue,
        "pool": pool_key,
        "tx_hash": tx_hash,
        "block_number": bn,
        "transaction_index": tx_idx,
        "log_index": log_idx,
        "invoker_from": tx_from,
        "invoker_to": tx_to,
        "token_in": token_in,
        "token_out": token_out,
        "amount_in": amount_in,
        "amount_out": amount_out,
        "recipient": leg_recipient,
    }


def _legs_bucket(n: int) -> str:
    return "1" if n <= 1 else ("2" if n == 2 else ("3" if n == 3 else "4+"))


def missing_legs_split(dropped: List[Dict[str, Any]], swaps_per_tx: Dict[str, int]) -> Dict[str, Any]:
    """Where the legs we could NOT decode sit: by reason, swap-event kind (V2/V3/V4), venue class (from the pool metadata when
    present, else 'unknown(meta_missing)'), hooked (True/False from metadata, 'unknown' without metadata) and the swap count of
    the containing tx.  Also the number of distinct txs holding >= 1 missing leg (and those with >= 2 swaps = possible missed
    cycles).  Lets us test whether the missing share is biased toward hooked / multi-leg / one venue."""
    from tools.chain_census.chainwide import venue_class
    out: Dict[str, Any] = {"total": len(dropped), "by_reason": {}, "by_kind": {}, "by_venue_class": {}, "by_hooked": {},
                           "by_tx_swap_count": {}, "cross_reason_hooked": {}, "cross_reason_legs": {}, "cross_reason_venue": {}}

    def bump(d, k, n=1):
        d[k] = d.get(k, 0) + n
    txs, txs_multi = set(), set()
    for x in dropped:
        m = x["meta"]
        vc = venue_class(m) if m else "unknown(meta_missing)"
        if m:
            hk = "true" if str(m.get("hooks") or ZERO_ADDR).lower() not in ("", ZERO_ADDR, "0x") else "false"
        else:
            hk = "unknown" if x["kind"] == "V4" else "false"
        # no metadata: V2/V3 pools have no hook concept -> false; V4 without metadata -> unknown
        legs = _legs_bucket(swaps_per_tx.get(x["tx"], 1))
        bump(out["by_reason"], x["reason"]), bump(out["by_kind"], x["kind"]), bump(out["by_venue_class"], vc)
        bump(out["by_hooked"], hk), bump(out["by_tx_swap_count"], legs)
        bump(out["cross_reason_hooked"], f'{x["reason"]}|hooked={hk}')
        bump(out["cross_reason_legs"], f'{x["reason"]}|legs={legs}')
        bump(out["cross_reason_venue"], f'{x["reason"]}|{vc}')
        txs.add(x["tx"])
        if swaps_per_tx.get(x["tx"], 1) >= 2:
            txs_multi.add(x["tx"])
    out["dropped_tx_with_missing_leg_count"] = len(txs)
    out["dropped_tx_with_missing_leg_and_ge2_swaps"] = len(txs_multi)
    return out


def extract_incumbent_arbitrages(
    logs: Iterable[Dict[str, Any]],
    pool_meta_map: Optional[Dict[str, Any]] = None,
    token_decimals: Optional[Dict[str, int]] = None,
    token_prices: Optional[Dict[str, float]] = None,
    stats: Optional[Dict[str, int]] = None,
) -> List[IncumbentTx]:
    """
    Identifies cyclic arbitrage transactions:
    - Same tx, >= 2 swap logs.
    - Requires consecutive token continuity and closure (leg[0].token_in == leg[-1].token_out).
    - Gross profit output formatted strictly as {token, raw_amount, usd|null}.
    """
    tx_swaps: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    dropped: List[Dict[str, Any]] = []                       # missing legs, for the coverage split (stats only)
    swaps_per_tx: Dict[str, int] = defaultdict(int)
    for log in logs:
        leg = parse_swap_leg(log, pool_meta_map=pool_meta_map)
        if stats is not None:
            topics = log.get("topics") or []
            if topics and topics[0].lower() in SWAP_TOPICS:
                stats["legs_total"] = stats.get("legs_total", 0) + 1
                pk = ((topics[1].lower() if SWAP_TOPICS[topics[0].lower()] == "V4" and len(topics) > 1
                       else (log.get("address") or "").lower()))
                m = (pool_meta_map or {}).get(pk) or {}
                has_meta = bool(m.get("token0") and m.get("token1"))
                src = (m.get("meta_source") or "unknown") if has_meta else "missing"
                mk = "meta_missing" if src == "missing" else "meta_from_" + src
                stats[mk] = stats.get(mk, 0) + 1
                swaps_per_tx[(log.get("transactionHash") or "").lower()] += 1
                if not leg:
                    dropped.append({"tx": (log.get("transactionHash") or "").lower(), "kind": SWAP_TOPICS[topics[0].lower()],
                                    "reason": "dropped_other" if has_meta else "dropped_no_meta",
                                    "meta": m if has_meta else None})
                if leg:
                    stats["decoded"] = stats.get("decoded", 0) + 1
                else:
                    key = "dropped_no_meta" if not has_meta else "dropped_other"
                    stats[key] = stats.get(key, 0) + 1
        if leg:
            tx_swaps[leg["tx_hash"]].append(leg)

    if stats is not None:
        stats["missing_legs"] = missing_legs_split(dropped, swaps_per_tx)
    incumbents: List[IncumbentTx] = []
    decimals_map = token_decimals or {}
    prices_map = token_prices or {}

    for tx_h, swaps in tx_swaps.items():
        if len(swaps) < 2:
            continue

        swaps.sort(key=lambda s: s["log_index"])

        # Validate token continuity: leg[i].token_out == leg[i+1].token_in
        is_continuous = True
        for i in range(len(swaps) - 1):
            if swaps[i]["token_out"] != swaps[i + 1]["token_in"]:
                is_continuous = False
                break
        if not is_continuous:
            continue

        # Validate cycle closure: leg[-1].token_out == leg[0].token_in
        first_swap = swaps[0]
        last_swap = swaps[-1]
        cycle_token = first_swap["token_in"]
        if last_swap["token_out"] != cycle_token:
            continue

        # Compute raw profit in units of cycle_token
        amt_start = first_swap["amount_in"]
        amt_end = last_swap["amount_out"]
        raw_profit = amt_end - amt_start
        if raw_profit <= 0:
            continue

        # Authentically derive USD profit without 1e18 fallback
        dec = decimals_map.get(cycle_token)
        price_usd = prices_map.get(cycle_token)
        usd_profit: Optional[float] = None
        if dec is not None and price_usd is not None and price_usd > 0:
            usd_profit = round((raw_profit / (10 ** dec)) * price_usd, 4)

        profit_info = {
            "token": cycle_token,
            "raw_amount": raw_profit,
            "usd": usd_profit,
        }

        pools = [s["pool"] for s in swaps]
        tokens = [s["token_in"] for s in swaps]

        incumbents.append(IncumbentTx(
            tx_hash=tx_h,
            block_number=first_swap["block_number"],
            transaction_index=first_swap["transaction_index"],
            invoker_from=first_swap["invoker_from"] or "unknown",
            invoker_to=first_swap["invoker_to"] or "unknown",
            swap_count=len(swaps),
            pools=pools,
            tokens=tokens,
            cycle_token=cycle_token,
            raw_profit=raw_profit,
            gross_profit_usd=usd_profit,
            gross_profit_info=profit_info,
            last_recipient=(swaps[-1].get("recipient") or None),
        ))

    return incumbents


def load_decimals(path: Optional[Path]) -> Dict[str, int]:
    """token(lowercase) -> decimals from a JSON file: {tok: int} or {tok: {"decimals": int}}.
    Tokens without a readable integer decimals are simply absent (usd -> null, never default 18)."""
    out: Dict[str, int] = {}
    if not path:
        return out
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    for k, v in d.items():
        if isinstance(v, dict):
            v = v.get("decimals")
        if isinstance(v, int) and not isinstance(v, bool):
            out[k.lower()] = v
    return out


def builtin_prices(eth_usd: Optional[float]) -> Dict[str, float]:
    """USDG/USDC = 1.0 USD, WETH = eth_usd (omitted when not given).  Addresses imported from the
    production module tools.stock_token_radar_engine (USDG_ADDR/USDC_ADDR/WETH_ADDR)."""
    from tools.stock_token_radar_engine import USDC_ADDR, USDG_ADDR, WETH_ADDR
    out = {USDG_ADDR.lower(): 1.0, USDC_ADDR.lower(): 1.0}
    if eth_usd is not None and eth_usd > 0:
        out[WETH_ADDR.lower()] = float(eth_usd)
    return out


def load_prices(path: Optional[Path], eth_usd: Optional[float]) -> Dict[str, float]:
    """Built-ins overlaid by an optional {token: usd} JSON file.  Tokens without a price stay absent."""
    prices = builtin_prices(eth_usd)
    if path:
        with open(path, "r", encoding="utf-8") as f:
            for k, v in json.load(f).items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                    prices[k.lower()] = float(v)
    return prices


TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


MAGNITUDE_REL_TOL = 0.05
NATIVE_ETH = "0x" + "0" * 40
CONFIRMED_STATUSES = ("CONFIRMED", "CONFIRMED_SINK")
ALL_STATUSES = ("CONFIRMED", "CONFIRMED_SINK", "CONFIRMED_SINK_CONTRACT", "AMBIGUOUS", "MAGNITUDE_MISMATCH", "UNWRAPPED_NATIVE", "UNCONFIRMED", "UNKNOWN_NATIVE", "UNKNOWN")
# burn / null addresses are never profit recipients (a WETH Transfer to 0x0 is an unwrap to native ETH, not a landing)
BURN_ADDRS = frozenset({"0x" + "0" * 40, "0x000000000000000000000000000000000000dead"})
# addresses that are pools / infrastructure, never "profit recipients": the V4 PoolManager (engine constant,
# rh_replay/src/replay.rs:23) and Multicall3
INFRA_ADDRS = frozenset({"0x8366a39cc670b4001a1121b8f6a443a643e40951", "0xca11bde05977b3631167028862be2a173976ca11"})


def _other_tokens_acquired(net_by_addr: Dict[str, Dict[str, int]], addrs, cyc: str, decimals, prices, dust_usd):
    """Tokens other than `cyc` net-acquired (sum over `addrs`) beyond dust.  Returns (details, ambiguous_reason|None)."""
    tot: Dict[str, int] = defaultdict(int)
    for a in addrs:
        for tok, v in net_by_addr.get(a, {}).items():
            if tok != cyc:
                tot[tok] += v
    details, reason = {}, None
    for tok, v in tot.items():
        if v <= 0:
            continue
        d, px = decimals.get(tok), prices.get(tok)
        if d is not None and px is not None and px > 0:
            usd = v / (10 ** d) * px
            details[tok] = {"raw": v, "usd": usd}
            if usd > dust_usd:
                reason = "OTHER_TOKEN_NET_ACQUIRED"
        else:
            details[tok] = {"raw": v, "usd": None}
            reason = "OTHER_TOKEN_NET_ACQUIRED_UNPRICED"
    return details, reason


def validate_incumbent(inc: "IncumbentTx", rec: Optional[Dict[str, Any]], decimals: Optional[Dict[str, int]] = None,
                       prices: Optional[Dict[str, float]] = None, dust_usd: float = 0.01,
                       pool_addrs: Optional[set] = None) -> Dict[str, Any]:
    """Receipt net-flow validation of a cyclic incumbent.
      UNKNOWN_NATIVE  cycle token is native ETH (V4 native-currency pools): ERC20 Transfer logs can never show it;
                      historical traces are unavailable -> no further check, counted separately;
      UNKNOWN         no txmeta record / no receipt transfers (older txmeta);
      CONFIRMED       actors = {tx.from, tx.to, last-leg recipient} net-receive the cycle token (> 0) and net-acquire
                      no other token beyond dust;
      AMBIGUOUS       something else is net-acquired beyond dust (> dust_usd at known price+decimals, or any amount > 0
                      when price/decimals are unknown) -- e.g. an aggregator split mistaken for a cycle;
      CONFIRMED_SINK  the actors got nothing, but NON-pool addresses (pools = watchlist/registry addresses, the
                      incumbent's own leg pools, the V4 PoolManager, Multicall3) net-receive the cycle token in an amount
                      >= 0.99 * raw_profit and none of them net-acquires another token beyond dust: the profit went to a
                      third "sink" address; `profit_recipients` lists them;
      UNCONFIRMED     otherwise."""
    cyc = inc.cycle_token.lower()
    if cyc == NATIVE_ETH:
        return {"status": "UNKNOWN_NATIVE", "reason": "NATIVE_ETH_CYCLE_TOKEN"}
    if not rec or rec.get("error") or not isinstance(rec.get("transfers"), list):
        return {"status": "UNKNOWN", "reason": "NO_RECEIPT_TRANSFERS"}
    decimals, prices = decimals or {}, prices or {}
    actors = {a for a in (str(rec.get("from") or "").lower(), str(rec.get("to") or "").lower(),
                          str(inc.last_recipient or "").lower()) if a}
    net_by_addr: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in rec["transfers"]:
        tok = str(t.get("address") or "").lower()
        try:
            v = int(t.get("value"))
        except (TypeError, ValueError):
            continue
        net_by_addr[str(t.get("to") or "").lower()][tok] += v
        net_by_addr[str(t.get("from") or "").lower()][tok] -= v
    actor_net = sum(net_by_addr.get(a, {}).get(cyc, 0) for a in actors)
    out: Dict[str, Any] = {"cycle_token_net": actor_net, "other_net_acquired": {}}
    d_c, px_c = decimals.get(cyc), prices.get(cyc)
    dust_raw = (dust_usd / px_c) * (10 ** d_c) if (d_c is not None and px_c is not None and px_c > 0) else 0.0
    tol = max(MAGNITUDE_REL_TOL * inc.raw_profit, dust_raw)      # relative-first; dust is only the $0.01 floor

    def usd_of(raw_amt):
        return (raw_amt / (10 ** d_c) * px_c) if (d_c is not None and px_c is not None and px_c > 0) else None
    if actor_net > 0:
        det, reason = _other_tokens_acquired(net_by_addr, actors, cyc, decimals, prices, dust_usd)
        out["other_net_acquired"] = det
        if reason:
            out.update(status="AMBIGUOUS", reason=reason)
        elif abs(actor_net - inc.raw_profit) > tol:      # magnitude must match the decoded cycle profit
            out.update(status="MAGNITUDE_MISMATCH", reason="NET_INFLOW_NE_RAW_PROFIT", raw_profit=inc.raw_profit,
                       net_over_raw=(actor_net / inc.raw_profit) if inc.raw_profit else None)
        else:
            out.update(status="CONFIRMED", reason="OK", confirmed_net_raw=actor_net, confirmed_usd=usd_of(actor_net),
                       net_over_raw=(actor_net / inc.raw_profit) if inc.raw_profit else None)
        return out
    pools = {p.lower() for p in (pool_addrs or set())} | {p.lower() for p in inc.pools} | set(INFRA_ADDRS)
    recips = {a: n.get(cyc, 0) for a, n in net_by_addr.items() if a not in pools and a not in BURN_ADDRS and n.get(cyc, 0) > 0}
    total = sum(recips.values())
    burned = {a: net_by_addr[a].get(cyc, 0) for a in BURN_ADDRS if net_by_addr.get(a, {}).get(cyc, 0) > 0}
    burn_total = sum(burned.values())
    if recips and inc.raw_profit > 0 and total >= inc.raw_profit - tol:
        # only the actors and the identified profit recipients count: arbitrary third parties (e.g. a hook fee recipient
        # paid by the PoolManager) do not make the tx ambiguous
        entity = actors | set(recips)
        det, reason = _other_tokens_acquired(net_by_addr, entity, cyc, decimals, prices, dust_usd)
        out["other_net_acquired"] = det
        out["profit_recipients"] = [{"addr": a, "amount": v} for a, v in sorted(recips.items(), key=lambda kv: -kv[1])]
        if reason:
            out.update(status="AMBIGUOUS", reason="SINK_" + reason)
        elif total - inc.raw_profit > tol:               # two-sided: a sink far larger than the cycle profit is suspicious
            out.update(status="MAGNITUDE_MISMATCH", reason="SINK_NET_GT_RAW_PROFIT", raw_profit=inc.raw_profit, sink_total=total,
                       net_over_raw=(total / inc.raw_profit) if inc.raw_profit else None)
        else:
            out.update(status="CONFIRMED_SINK", reason="PROFIT_TO_SINK_ADDRESS", confirmed_net_raw=total, confirmed_usd=usd_of(total),
                       net_over_raw=(total / inc.raw_profit) if inc.raw_profit else None)
        return out
    if burn_total > 0 and burn_total > total and burn_total >= inc.raw_profit - tol:
        # the major positive net of the cycle token went to the zero/dead address: an unwrap to native ETH
        out.update(status="UNWRAPPED_NATIVE", reason="CYCLE_TOKEN_BURNED_TO_NULL_ADDRESS",
                   unwrapped=[{"addr": a, "amount": v} for a, v in sorted(burned.items())], unwrapped_raw=burn_total,
                   unwrapped_usd=usd_of(burn_total), net_over_raw=(burn_total / inc.raw_profit) if inc.raw_profit else None)
        return out
    out.update(status="UNCONFIRMED", reason="NO_CYCLE_TOKEN_NET_INFLOW")
    return out


def receipt_net_by_token(transfers: Iterable[Dict[str, Any]], actors: Iterable[str]) -> Dict[str, int]:
    """Net receipt transfers for the supplied beneficiary set, using attribution's receipt convention."""
    actor_set = {str(a or "").lower() for a in actors if a}
    net: Dict[str, int] = defaultdict(int)
    for transfer in transfers:
        token = str(transfer.get("address") or "").lower()
        try:
            value = int(transfer.get("value"))
        except (TypeError, ValueError):
            continue
        if str(transfer.get("from") or "").lower() in actor_set:
            net[token] -= value
        if str(transfer.get("to") or "").lower() in actor_set:
            net[token] += value
    return dict(net)


def net_usd_by_token(net_by_token: Dict[str, int], decimals: Dict[str, int], prices: Dict[str, float]) -> Tuple[Optional[float], Dict[str, Optional[float]]]:
    """Convert every nonzero token net with attribution's strict no-fallback pricing rules."""
    amounts: Dict[str, Optional[float]] = {}
    total = 0.0
    for token, raw in net_by_token.items():
        if raw == 0:
            continue
        dec, price = decimals.get(token), prices.get(token)
        if dec is None or price is None or price <= 0:
            amounts[token] = None
        else:
            amounts[token] = raw / (10 ** dec) * price
            total += amounts[token]
    if any(value is None for value in amounts.values()):
        return None, amounts
    return total, amounts


CONTRACT_EXCLUSIVITY = 0.80


def apply_sink_entity_evidence(incumbents: List["IncumbentTx"], min_repeats: int = 3) -> Dict[str, Any]:
    """Same-entity evidence for sink profits (applied to provisional CONFIRMED_SINK incumbents).
    HEADLINE (originator) evidence: the sink recipient received profit from >= min_repeats distinct txs with the SAME
    tx.from -> stays CONFIRMED_SINK.
    SECONDARY (contract-entity) evidence, reported alongside and never in the headline: the SAME tx.to >= min_repeats
    times AND that tx.to sends >= 80% of its sink-candidate txs (by count, in the window) to this same sink (a dedicated
    fleet contract, not a public router) -> CONFIRMED_SINK_CONTRACT.
    Neither -> UNCONFIRMED (SINK_NO_ENTITY_EVIDENCE).  A recipient carrying < 10% of the sink total is ignored; with
    several significant recipients the weakest level decides.  Returns per-sink / per-contract evidence counts."""
    cands = [i for i in incumbents if (i.validation or {}).get("status") == "CONFIRMED_SINK"]
    by_from: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
    by_to: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
    to_txs: Dict[str, set] = defaultdict(set)                      # tx.to -> all sink-candidate txs
    for i in cands:
        to_ = (i.invoker_to or "").lower()
        to_txs[to_].add(i.tx_hash)
        for r in i.validation.get("profit_recipients") or []:
            by_from[r["addr"]][(i.invoker_from or "").lower()].add(i.tx_hash)
            by_to[r["addr"]][to_].add(i.tx_hash)

    def level(i, r) -> int:
        f = len(by_from[r["addr"]].get((i.invoker_from or "").lower(), ()))
        if f >= min_repeats:
            return 2
        to_ = (i.invoker_to or "").lower()
        t = len(by_to[r["addr"]].get(to_, ()))
        excl = (t / len(to_txs[to_])) if to_txs.get(to_) else 0.0
        return 1 if (t >= min_repeats and excl >= CONTRACT_EXCLUSIVITY) else 0
    n_contract = downgraded = 0
    for i in cands:
        recs = i.validation.get("profit_recipients") or []
        tot = sum(r["amount"] for r in recs) or 1
        lv = [level(i, r) for r in recs if r["amount"] >= 0.10 * tot] or [2]
        m = min(lv)
        i.validation["sink_entity_evidence"] = "originator" if m == 2 else ("contract" if m == 1 else None)
        if m == 1:
            i.validation.update(status="CONFIRMED_SINK_CONTRACT", reason="SINK_CONTRACT_ENTITY_ONLY")
            n_contract += 1
        elif m == 0:
            i.validation.update(status="UNCONFIRMED", reason="SINK_NO_ENTITY_EVIDENCE", sink_provisional=True)
            downgraded += 1
    per_sink = {}
    for sink in by_from:
        per_sink[sink] = {"txs": len(set().union(*by_from[sink].values())),
                          "same_from_max": max(len(v) for v in by_from[sink].values()),
                          "same_to_max": max(len(v) for v in by_to[sink].values()),
                          "by_from": {k: len(v) for k, v in sorted(by_from[sink].items(), key=lambda kv: -len(kv[1]))[:5]},
                          "by_to": {k: len(v) for k, v in sorted(by_to[sink].items(), key=lambda kv: -len(kv[1]))[:5]}}
    per_contract = {t: {"sink_candidate_txs": len(v),
                        "to_one_sink_share": max((len(by_to[sk].get(t, ())) for sk in by_to), default=0) / len(v)}
                    for t, v in to_txs.items()}
    return {"min_repeats": min_repeats, "contract_exclusivity": CONTRACT_EXCLUSIVITY, "sink_candidates": len(cands),
            "confirmed_contract_only": n_contract, "downgraded_no_entity_evidence": downgraded,
            "per_sink": dict(sorted(per_sink.items(), key=lambda kv: -kv[1]["txs"])[:50]),
            "per_contract": dict(sorted(per_contract.items(), key=lambda kv: -kv[1]["sink_candidate_txs"])[:50])}


def apply_confirmed_net(inc: "IncumbentTx", decimals: Optional[Dict[str, int]], prices: Optional[Dict[str, float]]) -> None:
    """For receipt-confirmed incumbents the ACTUAL gross is the confirmed net inflow (not the decoded raw_profit)."""
    v = inc.validation or {}
    if v.get("status") in CONFIRMED_STATUSES + ("CONFIRMED_SINK_CONTRACT",) and v.get("confirmed_net_raw") is not None:
        inc.gross_profit_info = dict(inc.gross_profit_info, confirmed_net_raw=v["confirmed_net_raw"],
                                     decoded_raw_profit=inc.raw_profit, usd=v.get("confirmed_usd"))
        inc.gross_profit_usd = v.get("confirmed_usd")


def sink_recipient_top(incumbents: List["IncumbentTx"], decimals: Optional[Dict[str, int]] = None,
                       prices: Optional[Dict[str, float]] = None, n: int = 20) -> Dict[str, Any]:
    """Audit view of sink recipients (every validation that recorded `profit_recipients`, any status):
    top-n addresses by tx count and by amount (USD where price+decimals are known, else raw per token)."""
    decimals, prices = decimals or {}, prices or {}
    agg: Dict[str, Dict[str, Any]] = {}
    for i in incumbents:
        v = i.validation or {}
        cyc = i.cycle_token.lower()
        d, px = decimals.get(cyc), prices.get(cyc)
        for r in v.get("profit_recipients") or []:
            a = agg.setdefault(r["addr"], {"addr": r["addr"], "count": 0, "usd_sum": 0.0, "usd_unknown_count": 0,
                                           "raw_by_token": {}, "statuses": {}})
            a["count"] += 1
            a["raw_by_token"][cyc] = a["raw_by_token"].get(cyc, 0) + r["amount"]
            st = v.get("status")
            a["statuses"][st] = a["statuses"].get(st, 0) + 1
            if d is not None and px is not None and px > 0:
                a["usd_sum"] += r["amount"] / (10 ** d) * px
            else:
                a["usd_unknown_count"] += 1
    rows = list(agg.values())
    return {"distinct_recipients": len(rows),
            "by_count": sorted(rows, key=lambda r: (-r["count"], -r["usd_sum"], r["addr"]))[:n],
            "by_amount": sorted(rows, key=lambda r: (-r["usd_sum"], -r["count"], r["addr"]))[:n]}


def validation_summary(incumbents: List["IncumbentTx"]) -> Dict[str, Any]:
    out: Dict[str, Dict[str, Any]] = {}
    for st in ALL_STATUSES:
        grp = [i for i in incumbents if ((i.validation or {}).get("status") or "UNKNOWN") == st]
        usd = [i.gross_profit_usd for i in grp if i.gross_profit_usd is not None]
        out[st] = {"count": len(grp), "gross_usd_sum": sum(usd), "gross_usd_null_count": len(grp) - len(usd)}
    return out


def _pair_key(a: str, b: str) -> frozenset:
    return frozenset((a.lower(), b.lower()))


def direction_ok(ep: Dict[str, Any], inc: IncumbentTx) -> Optional[bool]:
    """Direction check of a 2-leg incumbent against an episode (engine buys asset at pool_cheap,
    sells at pool_expensive).  Needs ep['asset_token'] (the token bought at the cheap pool):
    the incumbent's leg on pool_cheap must output it and the leg on pool_expensive must take it in.
    Returns None when the episode carries no asset_token (direction not verifiable)."""
    asset = (ep.get("asset_token") or "").lower()
    if not asset:
        return None
    cheap = ep["pool_cheap"].lower()
    exp = ep["pool_expensive"].lower()
    legs = dict(zip(inc.pools, zip(inc.tokens, inc.tokens[1:] + inc.tokens[:1])))
    # tokens[i] = token_in of leg i; token_out of leg i = tokens[i+1] (cycle closed)
    if cheap not in legs or exp not in legs:
        return False
    return legs[cheap][1] == asset and legs[exp][0] == asset


def match_incumbents(
    episodes: List[Dict[str, Any]],
    incumbents: List[IncumbentTx],
    txmeta: Optional[Dict[str, Dict[str, Any]]] = None,
    window_end_block: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Match incumbent 2-leg cycles to episodes.
    Rules: same unordered pool pair; direction consistent when verifiable; block in
    [open_block+1, close_block] (inclusive; lag 0 never matches; right-censored episodes use
    window_end_block); one incumbent tx matches at most one episode (earliest open wins)."""
    txmeta = {k.lower(): v for k, v in (txmeta or {}).items()}
    by_pair: Dict[frozenset, List[IncumbentTx]] = defaultdict(list)
    for inc in incumbents:
        if len(inc.pools) == 2:
            by_pair[_pair_key(inc.pools[0], inc.pools[1])].append(inc)
    for lst in by_pair.values():
        lst.sort(key=lambda i: (i.block_number, i.transaction_index))

    used: Set[str] = set()
    out: List[Dict[str, Any]] = []
    order = sorted(range(len(episodes)), key=lambda i: (episodes[i].get("open_block", 0), i))
    result: Dict[int, Dict[str, Any]] = {}
    for i in order:
        ep = dict(episodes[i])
        ob = ep.get("open_block")
        cb = ep.get("close_block")
        if cb is None:
            cb = window_end_block
        ep.update(taken_by_incumbent=False, incumbent_tx_hash=None, lag_blocks=None,
                  tx_index=None, incumbent_from=None, incumbent_to=None,
                  incumbent_gross_profit=None, direction_verified=None,
                  incumbent_validation=None)
        ep["same_block_later_tx"] = None
        if ob is not None and ep.get("open_tx_index") is not None and ep.get("pool_cheap") and ep.get("pool_expensive"):
            ep["same_block_later_tx"] = sum(
                1 for inc in by_pair.get(_pair_key(ep["pool_cheap"], ep["pool_expensive"]), [])
                if inc.block_number == ob and inc.transaction_index > ep["open_tx_index"]
                and direction_ok(ep, inc) is not False)
        if ob is not None and cb is not None and ep.get("pool_cheap") and ep.get("pool_expensive"):
            for inc in by_pair.get(_pair_key(ep["pool_cheap"], ep["pool_expensive"]), []):
                if inc.tx_hash in used:
                    continue
                if not (ob + 1 <= inc.block_number <= cb):
                    continue
                d = direction_ok(ep, inc)
                if d is False:
                    continue
                used.add(inc.tx_hash)
                meta = txmeta.get(inc.tx_hash.lower(), {})
                ep.update(taken_by_incumbent=True, incumbent_tx_hash=inc.tx_hash,
                          incumbent_block=inc.block_number,
                          lag_blocks=inc.block_number - ob, tx_index=inc.transaction_index,
                          incumbent_from=meta.get("from") or inc.invoker_from,
                          incumbent_to=meta.get("to") or inc.invoker_to,
                          incumbent_gross_profit=inc.gross_profit_info,
                          incumbent_validation=((inc.validation or {}).get("status") or "UNKNOWN"),
                          direction_verified=(d is True))
                break
        result[i] = ep
    out = [result[i] for i in range(len(episodes))]
    matched = sum(1 for e in out if e["taken_by_incumbent"])
    later = sum(1 for e in out if e.get("same_block_later_tx"))
    return out, {"total_episodes": len(episodes), "matched_episodes": matched,
                 "same_block_later_tx_episodes": later,
                 "unique_incumbents_matched": len(used)}


def load_pool_meta(watchlist: Optional[Path] = None, registry: Optional[Path] = None,
                   universe: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """pool(lowercase) -> meta with token0/token1.  Priority: census watchlist, then registry, then universe
    (window factory events).  Both watchlist and registry are {"pools": {key: {token0, token1, ...}}}."""
    meta: Dict[str, Dict[str, Any]] = {}

    def add(d, src):
        pools = d.get("pools") if isinstance(d.get("pools"), dict) else d
        for k, v in pools.items():
            if isinstance(v, dict) and v.get("token0") and v.get("token1") and k.lower() not in meta:
                meta[k.lower()] = dict(v, token0=v["token0"].lower(), token1=v["token1"].lower(), meta_source=src)
    for path, src in ((watchlist, "watchlist"), (registry, "registry"), (universe, "universe")):
        if path:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            add(d.get("universe", d) if src == "universe" and isinstance(d, dict) else d, src)
    return meta


def initialize_meta(logs) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """Pool metadata for V4 pools from PoolManager `Initialize` logs of the window (currency0/currency1/fee/tickSpacing/hooks).
    Topic: universe.TOPIC_V4_INITIALIZE = keccak("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")
    (same string as collect.TOPIC_V4_INITIALIZE, verified with `git show HEAD:tools/chain_census/universe.py`); decoding
    reuses universe.parse_v4_initialize, which also verifies keccak(abi.encode(PoolKey)) == poolId (mismatches are
    skipped and counted)."""
    from tools.chain_census.universe import TOPIC_V4_INITIALIZE, parse_v4_initialize
    meta: Dict[str, Dict[str, Any]] = {}
    st = {"initialize_events": 0, "initialize_poolkey_mismatch": 0, "initialize_malformed": 0}
    for log in logs:
        t = log.get("topics") or []
        if not t or t[0].lower() != TOPIC_V4_INITIALIZE.lower():
            continue
        st["initialize_events"] += 1
        try:
            info = parse_v4_initialize(log)
        except ValueError:
            st["initialize_poolkey_mismatch"] += 1
            continue
        if not info:
            st["initialize_malformed"] += 1
            continue
        meta[info["pool_id"]] = {"token0": info["token0"], "token1": info["token1"], "fee": info["fee"],
                                 "tickSpacing": info["tickSpacing"], "hooks": info["hooks"], "venue": "v4",
                                 "factory": info["factory"], "meta_source": "initialize_event"}
    return meta, st


def _venue_combo_of(inc: "IncumbentTx", universe: Dict[str, Dict[str, Any]]) -> str:
    from tools.chain_census.chainwide import venue_class, venue_combo
    return venue_combo([venue_class(universe.get(p)) for p in inc.pools])


def apply_txmeta_to_incumbents(incumbents: List["IncumbentTx"], txmeta: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    """Join txmeta (key: `hash`) onto the incumbents: invoker_from/invoker_to become the real tx.from/tx.to
    (the log-derived values are only sender/recipient topics).  Returns counts."""
    n_joined = n_to_unknown = 0
    for inc in incumbents:
        m = txmeta.get(inc.tx_hash.lower())
        if m and not m.get("error"):
            if m.get("from"):
                inc.invoker_from = m["from"].lower()
            if m.get("to"):
                inc.invoker_to = m["to"].lower()
            n_joined += 1
        if not inc.invoker_to or inc.invoker_to == "unknown":
            n_to_unknown += 1
    return {"incumbents": len(incumbents), "txmeta_joined": n_joined, "invoker_to_unknown": n_to_unknown}


def load_txmeta(path: Optional[Path]) -> Dict[str, Dict[str, Any]]:
    res: Dict[str, Dict[str, Any]] = {}
    if not path:
        return res
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                r = json.loads(line)
                if r.get("hash"):
                    res[r["hash"].lower()] = r
    return res


ZERO_ADDR = "0x" + "0" * 40


def hooked_pools_of(meta: Dict[str, Dict[str, Any]]) -> set:
    """Pools whose metadata `hooks` is a non-zero address (V4 hooked pools)."""
    return {p for p, m in meta.items() if str(m.get("hooks") or ZERO_ADDR).lower() not in ("", ZERO_ADDR, "0x")}


def hooked_incumbent_stats(incumbents: List["IncumbentTx"], hooked: set) -> Dict[str, Any]:
    hit = [i for i in incumbents if any(p in hooked for p in i.pools)]
    usd = [i.gross_profit_usd for i in hit if i.gross_profit_usd is not None]
    by_status = {}
    for st in ALL_STATUSES:
        g = [i for i in hit if ((i.validation or {}).get("status") or "UNKNOWN") == st]
        u = [i.gross_profit_usd for i in g if i.gross_profit_usd is not None]
        by_status[st] = {"count": len(g), "gross_usd_sum": sum(u), "gross_usd_null_count": len(g) - len(u)}
    conf = [i for i in hit if ((i.validation or {}).get("status")) in CONFIRMED_STATUSES]
    cu = [i.gross_profit_usd for i in conf if i.gross_profit_usd is not None]
    return {"hooked_pools_known": len(hooked), "incumbent_txs": len(hit), "gross_usd_sum": sum(usd),
            "gross_usd_null_count": len(hit) - len(usd), "incumbent_txs_total": len(incumbents),
            "by_status": by_status, "confirmed_txs": len(conf), "confirmed_gross_usd_sum": sum(cu),
            "note": "headline = receipt-confirmed statuses only (CONFIRMED + CONFIRMED_SINK); gross_usd_sum is unvalidated"}


def coverage_summary(stats: Dict[str, int], min_cov: float) -> Dict[str, Any]:
    total = stats.get("legs_total", 0)
    dec = stats.get("decoded", 0)
    cov = (dec / total) if total else None
    flags = []
    if cov is None or cov < min_cov:
        flags.append("ATTRIBUTION_LOW_COVERAGE")
    return {"coverage": {"legs_total": total, "decoded": dec, "dropped_no_meta": stats.get("dropped_no_meta", 0),
                         "meta_from_watchlist": stats.get("meta_from_watchlist", 0), "meta_from_registry": stats.get("meta_from_registry", 0),
                         "meta_from_initialize_event": stats.get("meta_from_initialize_event", 0),
                         "meta_from_universe": stats.get("meta_from_universe", 0), "meta_missing": stats.get("meta_missing", 0), "missing_legs": stats.get("missing_legs"),
                         "dropped_other": stats.get("dropped_other", 0), "decoded_ratio": cov, "min_coverage": min_cov},
            "flags": flags}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Incumbent cyclic-arbitrage attribution (r3)")
    parser.add_argument("--episodes", type=Path, required=True, help="episodes JSON produced by report --out-episodes")
    parser.add_argument("--shards-dir", type=Path, required=True, help="collected log shards")
    parser.add_argument("--universe", type=Path, default=None, help="fallback pool meta JSON: pool -> {token0, token1}")
    parser.add_argument("--watchlist", type=Path, default=None, help="census watchlist json {pools:{key:{token0,token1,...}}} (first choice)")
    parser.add_argument("--registry", type=Path, default=None, help="pool_registry.json (fallback after watchlist)")
    parser.add_argument("--min-coverage", type=float, default=0.9, help="below this decoded/total -> ATTRIBUTION_LOW_COVERAGE")
    parser.add_argument("--decimals", type=Path, default=None, help="token decimals JSON (e.g. data/token_registry.json)")
    parser.add_argument("--token-prices", type=Path, default=None, help="JSON {token: usd}; overrides built-ins")
    parser.add_argument("--eth-usd", type=float, default=None, help="WETH USD price (USDG/USDC are built in as 1.0)")
    parser.add_argument("--txmeta", type=Path, default=None, help="txmeta jsonl(.gz) from collect txmeta")
    parser.add_argument("--dust-usd", type=float, default=0.01, help="receipt validation: other-token net acquisition above this USD (or unpriced) -> AMBIGUOUS")
    parser.add_argument("--sink-min-repeats", type=int, default=3,
                        help="CONFIRMED_SINK needs the sink to receive from >= N txs with the same tx.from or tx.to")
    parser.add_argument("--window-end-block", type=int, default=None, help="close bound for RIGHT_CENSORED episodes")
    parser.add_argument("--out", type=Path, default=Path("reports/attribution.json"))
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    with open(args.episodes, "r", encoding="utf-8") as f:
        ep_data = json.load(f)
    episodes = ep_data.get("episodes", ep_data) if isinstance(ep_data, dict) else ep_data
    universe = load_pool_meta(args.watchlist, args.registry, args.universe)
    from tools.chain_census.universe import iter_logs_from_shards as _iter_logs
    init_meta, init_stats = initialize_meta(_iter_logs(args.shards_dir))
    for pid, m in init_meta.items():                         # priority: watchlist > registry > universe > Initialize event
        universe.setdefault(pid, m)
    if not universe:
        raise SystemExit("no pool metadata: give --watchlist and/or --registry and/or --universe")
    window_end = args.window_end_block
    if window_end is None and isinstance(ep_data, dict):
        window_end = ep_data.get("window_end_block")
    from tools.chain_census.universe import iter_logs_from_shards
    stats: Dict[str, int] = {}
    incumbents = extract_incumbent_arbitrages(
        iter_logs_from_shards(args.shards_dir), pool_meta_map=universe,
        token_decimals=load_decimals(args.decimals),
        token_prices=load_prices(args.token_prices, args.eth_usd), stats=stats)
    txm = load_txmeta(args.txmeta)
    dmap, pmap = load_decimals(args.decimals), load_prices(args.token_prices, args.eth_usd)
    join_stats = apply_txmeta_to_incumbents(incumbents, txm)
    pool_addrs = set(universe)
    for inc in incumbents:
        inc.validation = validate_incumbent(inc, txm.get(inc.tx_hash.lower()), dmap, pmap, args.dust_usd, pool_addrs)
    sink_ev = apply_sink_entity_evidence(incumbents, args.sink_min_repeats)
    for inc in incumbents:
        apply_confirmed_net(inc, dmap, pmap)
    matched, summary = match_incumbents(episodes, incumbents, txm, window_end)
    summary["incumbent_validation"] = validation_summary(incumbents)
    summary["txmeta_join"] = join_stats
    summary["initialize_events"] = dict(init_stats, pools_added=sum(1 for p in init_meta if universe.get(p, {}).get("meta_source") == "initialize_event"))
    summary["sink_recipient_top"] = sink_recipient_top(incumbents, dmap, pmap)
    summary["sink_entity_evidence"] = sink_ev
    summary.update(coverage_summary(stats, args.min_coverage))
    summary["window_end_block_used"] = window_end
    hooked_set = hooked_pools_of(universe)
    wl_pools = set(load_pool_meta(args.watchlist)) if args.watchlist else set(universe)
    summary["hooked"] = hooked_incumbent_stats(incumbents, hooked_set)
    if isinstance(ep_data, dict) and ("SHARDS_NOT_GIVEN" in (ep_data.get("flags") or []) or ep_data.get("touch_filter") is False):
        summary["flags"] = list(summary.get("flags") or []) + ["EPISODES_UNFILTERED"]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "episodes": matched,
                   "incumbents": [dict(asdict(i), touches_hooked=any(p in hooked_set for p in i.pools),
                                       venue_combo=_venue_combo_of(i, universe),
                                       meta_sources=[(universe.get(p) or {}).get("meta_source") for p in i.pools],
                                       all_legs_in_watchlist=all(p in wl_pools for p in i.pools)) for i in incumbents]}, f, indent=2)
    print(f"incumbents={len(incumbents)} matched={summary['matched_episodes']}/{summary['total_episodes']} -> {args.out}")


if __name__ == "__main__":
    main()
