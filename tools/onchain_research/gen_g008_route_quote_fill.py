#!/usr/bin/env python3
"""Read-only Dutch_V3 curve resolution, V3 QuoterV2 route quotes, and Fill receipt checks.

Price evidence is restricted to the allowlisted Robinhood Uniswap V3 QuoterV2. Routes
are only enumerated from the T007b watchlist and the allowlisted Uniswap V3 factory;
this is a bounded candidate set, never an exhaustive market search.
"""
from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

try:
    from Crypto.Hash import keccak
except ImportError:  # pragma: no cover - dependency is available in the research env
    keccak = None

try:
    from .gen_g008_uniswapx_collect import (
        CANONICAL_REACTOR, FILL_EVENT_TOPIC0, ParsedOrder, clean_hex,
        is_valid_hex_address, is_valid_hex_hash, parse_strict_int,
        reconcile_fill_evidence,
    )
except ImportError:  # direct execution/import by tools placed on sys.path
    from gen_g008_uniswapx_collect import (
        CANONICAL_REACTOR, FILL_EVENT_TOPIC0, ParsedOrder, clean_hex,
        is_valid_hex_address, is_valid_hex_hash, parse_strict_int,
        reconcile_fill_evidence,
    )

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = ROOT / "tools" / "protocol_constants_allowlist.toml"
DEFAULT_WATCHLIST = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/"
    "mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json"
)
DEFAULT_POOL_WHITELIST = DEFAULT_WATCHLIST.parent / "pool_whitelist.json"
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"
QUOTE_FEE_TIERS = (100, 500, 3000, 10000)
INTERMEDIATE_TOKENS = (
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73",  # WETH
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
    "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326",  # USDC
)


def _selector(signature: str) -> str:
    if keccak is None:
        raise RuntimeError("Keccak-256 is required to encode the QuoterV2 call")
    h = keccak.new(digest_bits=256)
    h.update(signature.encode("ascii"))
    return h.digest()[:4].hex()


def _uint_word(value: int) -> str:
    if value < 0 or value >= 1 << 256:
        raise ValueError("uint256 out of range")
    return f"{value:064x}"


def _address_bytes(address: str) -> bytes:
    a = clean_hex(address)
    if not is_valid_hex_address(a):
        raise ValueError("invalid token address")
    return bytes.fromhex(a[2:])


def evaluate_dutch_curve(
    *, start_amount: int, min_amount: int, max_amount: int, decay_start_block: int,
    current_block: int, relative_blocks: list[int], relative_amounts: list[int], is_input: bool,
) -> int:
    """Evaluate Dutch V3 NonlinearDutchDecayLib curve using its exact integer rounding."""
    if len(relative_blocks) != len(relative_amounts) or len(relative_amounts) > 16:
        raise ValueError("invalid Dutch curve dimensions")
    if any(b < 0 or b > 65535 for b in relative_blocks):
        raise ValueError("relative block outside uint16")
    if any(relative_blocks[i] >= relative_blocks[i + 1] for i in range(len(relative_blocks) - 1)):
        raise ValueError("relative blocks must be strictly increasing")
    if decay_start_block >= current_block or not relative_amounts:
        return min(max(start_amount, min_amount), max_amount)

    delta_block = min(current_block - decay_start_block, 65535)
    if relative_blocks[0] >= delta_block:
        p0, p1, a0, a1 = 0, relative_blocks[0], 0, relative_amounts[0]
    else:
        pair = next((i for i in range(1, len(relative_blocks)) if relative_blocks[i] >= delta_block), None)
        if pair is None:
            p0 = p1 = relative_blocks[-1]
            a0 = a1 = relative_amounts[-1]
        else:
            p0, p1 = relative_blocks[pair - 1], relative_blocks[pair]
            a0, a1 = relative_amounts[pair - 1], relative_amounts[pair]

    if delta_block >= p1 or p1 == p0:
        curve_delta = a1
    else:
        diff = abs(a1 - a0)
        elapsed, duration = delta_block - p0, p1 - p0
        round_up = (a1 < a0) if is_input else (a1 >= a0)
        magnitude = (diff * elapsed + duration - 1) // duration if round_up else (diff * elapsed) // duration
        curve_delta = a0 - magnitude if a1 < a0 else a0 + magnitude
    result = start_amount - curve_delta
    return min(max(result, min_amount), max_amount)


def resolve_api_order_amounts(order: dict[str, Any], current_block: int) -> dict[str, Any]:
    """Resolve raw token obligations from API curve fields; fail closed on missing inputs."""
    c = order.get("cosignerData")
    inp = order.get("input")
    outs = order.get("outputs")
    if not isinstance(c, dict) or not isinstance(inp, dict) or not isinstance(outs, list) or not outs:
        raise ValueError("required Dutch V3 fields absent")
    dsb = parse_strict_int(c.get("decayStartBlock"))
    if dsb is None:
        raise ValueError("decayStartBlock absent")
    def curve_amount(record: dict[str, Any], is_input: bool, override: int = 0) -> int:
        start = parse_strict_int(record.get("startAmount"))
        lo = parse_strict_int(record.get("minAmount")) if not is_input else 0
        hi = parse_strict_int(record.get("maxAmount")) if is_input else (1 << 256) - 1
        curve = record.get("curve")
        if start is None or lo is None or hi is None or not isinstance(curve, dict):
            raise ValueError("Dutch amount bounds/curve absent")
        rb = curve.get("relativeBlocks")
        ra = curve.get("relativeAmounts")
        if not isinstance(rb, list) or not isinstance(ra, list):
            raise ValueError("Dutch curve arrays absent")
        blocks = [parse_strict_int(x) for x in rb]
        amounts = [parse_strict_int(x) for x in ra]
        if any(x is None for x in blocks + amounts):
            raise ValueError("Dutch curve has invalid integer")
        if override:
            if is_input and override > start:
                raise ValueError("cosigner input override exceeds signed base input")
            if not is_input and override < start:
                raise ValueError("cosigner output override is below signed base output")
            start = override
        return evaluate_dutch_curve(start_amount=start, min_amount=lo, max_amount=hi,
                                    decay_start_block=dsb, current_block=current_block,
                                    relative_blocks=blocks, relative_amounts=amounts,
                                    is_input=is_input)  # type: ignore[arg-type]
    input_token = clean_hex(inp.get("token"))
    if not is_valid_hex_address(input_token):
        raise ValueError("input token invalid")
    input_override = parse_strict_int(c.get("inputOverride"))
    if input_override is None:
        raise ValueError("cosigner inputOverride absent or invalid")
    input_amount = curve_amount(inp, True, input_override)
    overrides = c.get("outputOverrides")
    if not isinstance(overrides, list) or len(overrides) != len(outs):
        raise ValueError("cosigner outputOverrides length does not match output legs")
    resolved_outputs = []
    for i, out in enumerate(outs):
        if not isinstance(out, dict):
            raise ValueError("output leg malformed")
        token = clean_hex(out.get("token"))
        recipient = clean_hex(out.get("recipient"))
        if not is_valid_hex_address(token) or not is_valid_hex_address(recipient):
            raise ValueError("output token/recipient invalid")
        output_override = parse_strict_int(overrides[i])
        if output_override is None:
            raise ValueError("cosigner output override invalid")
        resolved_outputs.append({"leg_index": i, "token": token, "recipient": recipient,
                                 "required_amount_raw": str(curve_amount(out, False, output_override))})
    adjustment_fields = [inp.get("adjustmentPerGweiBaseFee")]
    adjustment_fields.extend(x.get("adjustmentPerGweiBaseFee") for x in outs if isinstance(x, dict))
    if any(parse_strict_int(x) is None for x in adjustment_fields):
        raise ValueError("base-fee adjustment field absent or invalid")
    if any(parse_strict_int(x) != 0 for x in adjustment_fields):
        raise ValueError("nonzero base-fee adjustments require current base-fee evidence")
    return {"input_token": input_token, "input_amount_raw": str(input_amount),
            "outputs": resolved_outputs, "current_l2_block": current_block,
            "decay_start_block": dsb, "curve_source": "UniswapX NonlinearDutchDecayLib semantics"}


@dataclass(frozen=True)
class V3Route:
    tokens: tuple[str, ...]
    fees: tuple[int, ...]
    pool_ids: tuple[str, ...]
    venue_names: tuple[str, ...]

    @property
    def route_id(self) -> str:
        body = "|".join((*self.tokens, *(str(x) for x in self.fees), *self.pool_ids))
        return hashlib.sha256(body.encode()).hexdigest()[:16]


def discover_candidate_routes(input_token: str, output_token: str,
                              watchlist_path: Path = DEFAULT_WATCHLIST,
                              whitelist_path: Path = DEFAULT_POOL_WHITELIST,
                              max_routes: int = 40) -> list[V3Route]:
    """Build bounded direct/two-hop V3 routes from the preserved T007b candidate set."""
    constants = tomllib.loads(ALLOWLIST.read_text(encoding="utf-8"))
    factory = constants["contracts"]["univ3_factory"]["address"].lower()
    doc = json.loads(watchlist_path.read_text(encoding="utf-8"))
    pools = doc.get("pools")
    if not isinstance(pools, dict):
        raise ValueError("watchlist pools missing")
    whitelist_doc = json.loads(whitelist_path.read_text(encoding="utf-8"))
    if isinstance(whitelist_doc, list):
        whitelist = {str(x).lower() for x in whitelist_doc}
    elif isinstance(whitelist_doc, dict) and isinstance(whitelist_doc.get("whitelisted_pools"), list):
        whitelist = {str(x).lower() for x in whitelist_doc["whitelisted_pools"]}
    else:
        raise ValueError("pool whitelist schema unsupported")
    pool_edges: dict[frozenset[str], list[tuple[str, int, str]]] = {}
    for pid, p in pools.items():
        if not isinstance(p, dict) or p.get("is_v4") or p.get("is_v3") is not True:
            continue
        if str(p.get("factory", "")).lower() != factory or p.get("fee_status") != "VERIFIED":
            continue
        a, b = clean_hex(p.get("token0")), clean_hex(p.get("token1"))
        fee = parse_strict_int(p.get("fee"))
        pool_address = str(p.get("pool") or pid).lower()
        if pool_address not in whitelist:
            continue
        if not is_valid_hex_address(a) or not is_valid_hex_address(b) or fee not in QUOTE_FEE_TIERS:
            continue
        pool_edges.setdefault(frozenset((a, b)), []).append((pool_address, fee, str(p.get("venue", "unknown"))))
    source, target = clean_hex(input_token), clean_hex(output_token)
    routes: list[V3Route] = []
    for pid, fee, venue in pool_edges.get(frozenset((source, target)), []):
        routes.append(V3Route((source, target), (fee,), (pid,), (venue,)))
    for mid in INTERMEDIATE_TOKENS:
        mid = mid.lower()
        if mid in (source, target):
            continue
        left = pool_edges.get(frozenset((source, mid)), [])
        right = pool_edges.get(frozenset((mid, target)), [])
        for lp, lf, lv in left[:3]:
            for rp, rf, rv in right[:3]:
                routes.append(V3Route((source, mid, target), (lf, rf), (lp, rp), (lv, rv)))
    # Keep candidate cap deterministic and prefer routes with fewer hops then lower pool ID.
    routes.sort(key=lambda r: (len(r.fees), r.pool_ids, r.fees))
    return routes[:max_routes]


def encode_quote_exact_output(path: V3Route, amount_out: int) -> str:
    if len(path.tokens) != len(path.fees) + 1 or len(path.fees) != len(path.pool_ids):
        raise ValueError("route dimensions do not align")
    # V3 exact-output path is reversed: output token, fee, ..., input token.
    reversed_tokens = list(reversed(path.tokens))
    reversed_fees = list(reversed(path.fees))
    route_bytes = bytearray(_address_bytes(reversed_tokens[0]))
    for fee, token in zip(reversed_fees, reversed_tokens[1:]):
        if fee <= 0 or fee >= 1 << 24:
            raise ValueError("fee tier outside uint24")
        route_bytes.extend(fee.to_bytes(3, "big"))
        route_bytes.extend(_address_bytes(token))
    selector = _selector("quoteExactOutput(bytes,uint256)")
    return "0x" + selector + _uint_word(64) + _uint_word(amount_out) + _uint_word(len(route_bytes)) + bytes(route_bytes).hex().ljust(((len(route_bytes) + 31) // 32) * 64, "0")


def _decode_quote(data: str) -> tuple[int, int]:
    from eth_abi import decode
    raw = bytes.fromhex(clean_hex(data)[2:])
    amount_in, _, _, gas_estimate = decode(["uint256", "uint160[]", "uint32[]", "uint256"], raw)
    return int(amount_in), int(gas_estimate)


def quote_order_outputs(order: dict[str, Any], rpc_pool: Any,
                        watchlist_path: Path = DEFAULT_WATCHLIST,
                        whitelist_path: Path = DEFAULT_POOL_WHITELIST,
                        amount_resolver: Callable[..., dict[str, Any]] = resolve_api_order_amounts) -> dict[str, Any]:
    """Quote each Dutch_V3 output obligation using allowlisted QuoterV2 at one observed head.

    Each leg's alternatives are bounded by the watchlist. Best route means best only in
    that candidate set. Cross-leg summed cost is UNKNOWN when route pool sets overlap.
    Gas is reported in gas units; conversion and net profit are intentionally absent.
    """
    ohash = clean_hex(order.get("orderHash"))
    if order.get("type") != "Dutch_V3" or parse_strict_int(order.get("chainId")) != 4663:
        return {"schema": "g008-route-quote-fill/1", "quote_state": "UNKNOWN",
                "order_hash": ohash, "legs": [], "gross_profit": "UNKNOWN", "net_profit": "UNKNOWN",
                "reason": "UNSUPPORTED_ORDER_TYPE_OR_CHAIN"}
    try:
        chain = rpc_pool.request("eth_chainId").get("result")
        if chain != "0x1237":
            raise RuntimeError("shared pool did not return Robinhood chainId 4663")
        head = rpc_pool.request("eth_blockNumber").get("result")
        block = parse_strict_int(head)
        if block is None:
            raise RuntimeError("shared pool head block unavailable")
        resolved = amount_resolver(order, current_block=block)
        constants = tomllib.loads(ALLOWLIST.read_text(encoding="utf-8"))
        quoter = constants["contracts"]["univ3_quoterv2"]["address"].lower()
        source_manifest = {}
        for source_path in (watchlist_path, whitelist_path):
            source_bytes = Path(source_path).read_bytes()
            source_manifest[str(Path(source_path).resolve())] = {
                "sha256": hashlib.sha256(source_bytes).hexdigest(),
                "size_bytes": len(source_bytes),
            }
    except Exception as exc:
        return {"schema": "g008-route-quote-fill/1", "quote_state": "UNKNOWN",
                "order_hash": ohash, "legs": [], "gross_profit": "UNKNOWN", "net_profit": "UNKNOWN",
                "reason": "RESOLUTION_OR_CHAIN_PROVENANCE_UNAVAILABLE",
                "error_type": type(exc).__name__}
    grouped: dict[str, dict[str, Any]] = {}
    for leg in resolved["outputs"]:
        g = grouped.setdefault(leg["token"], {"token": leg["token"], "required_amount_raw": 0, "recipient_amounts": {}})
        amount = int(leg["required_amount_raw"])
        g["required_amount_raw"] += amount
        g["recipient_amounts"][leg["recipient"]] = g["recipient_amounts"].get(leg["recipient"], 0) + amount
    legs: list[dict[str, Any]] = []
    route_discovery_errors = 0
    for group_idx, group in enumerate(grouped.values()):
        # UniswapX's zero-address native-ETH sentinel is priced through the
        # chain's allowlisted WETH contract; this is a 1:1 wrapped-unit quote,
        # not a claim that unwrap/transfer execution or gas is simulated.
        quote_token = (INTERMEDIATE_TOKENS[0]
                       if group["token"] == "0x" + "0" * 40
                       else group["token"])
        try:
            routes = discover_candidate_routes(resolved["input_token"], quote_token, watchlist_path, whitelist_path)
            discovery_error = None
        except Exception as exc:
            routes = []
            discovery_error = type(exc).__name__
            route_discovery_errors += 1
        attempts = []
        successes = []
        for route in routes:
            calldata = encode_quote_exact_output(route, group["required_amount_raw"])
            call = {"to": quoter, "data": calldata}
            try:
                # Pin every route to the same observed block. The shared pool will
                # select only endpoints whose configured archive_state capability permits it.
                state_tag = hex(block)
                result = rpc_pool.request("eth_call", [call, state_tag])
                cost, gas = _decode_quote(result["result"])
                successes.append({"route": asdict(route), "route_id": route.route_id,
                                  "input_cost_raw": str(cost), "gas_estimate": str(gas),
                                  "state_tag": state_tag})
                attempts.append({"route_id": route.route_id, "outcome": "QUOTED"})
            except Exception as exc:
                # The pool sanitizes transport/provider errors; do not persist endpoint URLs.
                attempts.append({"route_id": route.route_id,
                                 "outcome": "REVERT_OR_RPC_ERROR",
                                 "error_type": type(exc).__name__})
        successes.sort(key=lambda x: (int(x["input_cost_raw"]), x["route_id"]))
        legs.append({"output_token_group_index": group_idx, "token_out": group["token"],
                     "quote_token_out": quote_token,
                     "native_wrap_equivalence": "WRAPPED_NATIVE_1_TO_1" if quote_token != group["token"] else None,
                     "recipient_amounts_raw": {k: str(v) for k, v in group["recipient_amounts"].items()},
                     "required_output_raw": str(group["required_amount_raw"]),
                     "candidate_route_count": len(routes), "route_discovery_error_type": discovery_error,
                     "attempts": attempts,
                     "best_candidate_route": successes[0] if successes else None,
                     "successful_candidates": successes})
    successful = [x["best_candidate_route"] for x in legs if x["best_candidate_route"]]
    all_legs_quoted = len(successful) == len(legs) and bool(legs)
    pool_sets = [set(x["route"]["pool_ids"]) for x in successful]
    shared_pool = any(pool_sets[i] & pool_sets[j] for i in range(len(pool_sets)) for j in range(i + 1, len(pool_sets)))
    cost_status = "KNOWN_IN_INPUT_TOKEN" if all_legs_quoted and not shared_pool else "UNKNOWN"
    total_cost = str(sum(int(x["input_cost_raw"]) for x in successful)) if cost_status == "KNOWN_IN_INPUT_TOKEN" else None
    quote_state = "OBSERVED" if any(successful) else ("UNKNOWN" if route_discovery_errors else "NO_SUPPORTED_QUOTE")
    return {"schema": "g008-route-quote-fill/1", "quote_state": quote_state,
            "order_hash": clean_hex(order.get("orderHash")), "chain_id": 4663,
            "quoter_address": quoter, "quoter_method": "quoteExactOutput(bytes,uint256)",
            "state_tag": hex(block), "observed_head_block": block,
            "resolved_obligations": resolved, "legs": legs,
            "candidate_set_scope": "T007b watchlist, allowlisted Uniswap V3 factory only; bounded direct and WETH/USDG/USDC 2-hop paths",
            "candidate_source_manifest": source_manifest,
            "best_route_scope": "best among successful routes in this bounded candidate set",
            "cross_leg_cost_status": cost_status, "cross_leg_cost_input_raw": total_cost,
            "cross_leg_shared_pool_detected": shared_pool,
            "token_tax_status": "UNKNOWN_NOT_SIMULATED",
            "input_transfer_semantics": "NOT_SIMULATED",
            "gas_cost_token": "UNKNOWN", "net_profit": "UNKNOWN",
            "gross_profit": "UNKNOWN", "reason": "gas conversion, token tax, cosigner execution and/or route interaction may be unresolved" if cost_status == "UNKNOWN" else "gas/token-tax/callback costs unresolved; raw input-token comparison is not net profit"}


def verify_fill_receipt(order: ParsedOrder, receipt: dict[str, Any],
                        api_record: dict[str, Any] | None = None) -> dict[str, Any]:
    """Match actual transaction receipt Fill log; API FILLED alone is never proof."""
    if str(receipt.get("status", "")).lower() not in ("0x1", "1"):
        return {"fill_status": "UNPROVEN", "reason": "receipt_not_successful"}
    receipt_hash = clean_hex(receipt.get("transactionHash"))
    if not is_valid_hex_hash(receipt_hash):
        return {"fill_status": "UNPROVEN", "reason": "receipt_tx_hash_invalid"}
    if api_record:
        api_hash = clean_hex(api_record.get("txHash") or "")
        api_block = parse_strict_int(api_record.get("fillBlock"))
        receipt_block = parse_strict_int(receipt.get("blockNumber"))
        if api_hash and is_valid_hex_hash(api_hash) and api_hash != receipt_hash:
            return {"fill_status": "UNPROVEN", "reason": "api_receipt_tx_hash_mismatch"}
        if api_block is not None and api_block != receipt_block:
            return {"fill_status": "UNPROVEN", "reason": "api_receipt_block_mismatch"}
    matches = []
    for log in receipt.get("logs", []):
        if not isinstance(log, dict) or clean_hex(log.get("address")) != CANONICAL_REACTOR:
            continue
        ts = log.get("topics")
        if isinstance(ts, list) and len(ts) == 4 and clean_hex(ts[0]) == FILL_EVENT_TOPIC0 and clean_hex(ts[1]) == order.order_hash:
            matches.append(log)
    if len(matches) != 1:
        return {"fill_status": "UNPROVEN", "reason": "expected_exactly_one_matching_reactor_fill", "matches": len(matches)}
    log = matches[0]
    log_data = clean_hex(log.get("data", ""))
    log_tx = clean_hex(log.get("transactionHash", ""))
    receipt_block = parse_strict_int(receipt.get("blockNumber"))
    log_block = parse_strict_int(log.get("blockNumber"))
    if len(log_data) != 66 or order.nonce is None:
        return {"fill_status": "UNPROVEN", "reason": "fill_nonce_data_or_order_nonce_missing"}
    if log_tx != receipt_hash or (receipt_block is not None and log_block != receipt_block):
        return {"fill_status": "UNPROVEN", "reason": "fill_log_receipt_provenance_mismatch"}
    verified = reconcile_fill_evidence(order, log)
    result = asdict(verified)
    # fillTimestamp comes from API and is explicitly retained with provenance; this
    # shared pool's allowlist intentionally excludes eth_getBlockByNumber.
    api_ts = parse_strict_int(api_record.get("fillTimestamp")) if api_record else None
    result["fill_timestamp_source"] = "API_REPORTED" if api_ts is not None else "UNKNOWN"
    result["api_reported_fill_timestamp"] = api_ts
    result["receipt_block_number"] = parse_strict_int(receipt.get("blockNumber"))
    return result


def fetch_and_verify_fill(order: ParsedOrder, api_record: dict[str, Any], rpc_pool: Any) -> dict[str, Any]:
    """Read receipt via existing shared-pool method and verify Fill attribution."""
    tx_hash = clean_hex(api_record.get("txHash") or "")
    if not is_valid_hex_hash(tx_hash):
        return {"fill_status": "UNPROVEN", "reason": "api_tx_hash_missing_or_invalid"}
    receipt = rpc_pool.request("eth_getTransactionReceipt", [tx_hash]).get("result")
    if not isinstance(receipt, dict):
        return {"fill_status": "UNPROVEN", "reason": "receipt_missing"}
    return verify_fill_receipt(order, receipt, api_record)


class LunaQuoteFillHook:
    """Collector callback that reads only its linked raw API body and writes external evidence.

    New/open or updated/open records receive current-state read-only QuoterV2 quotes.
    API-filled records are separately checked against their on-chain transaction receipt.
    The hook never converts API status alone into a proven Fill.
    """

    def __init__(self, rpc_pool: Any, data_dir: Path, watchlist_path: Path = DEFAULT_WATCHLIST):
        self.rpc_pool = rpc_pool
        self.data_dir = Path(data_dir).resolve()
        self.watchlist_path = Path(watchlist_path)
        self.quote_path = self.data_dir / "quotes.jsonl"
        self.fill_path = self.data_dir / "fills.jsonl"
        self.error_path = self.data_dir / "hook_errors.jsonl"

    def _find_raw_order(self, event_meta: dict[str, Any], expected_hash: str) -> dict[str, Any]:
        raw_ref = event_meta.get("raw_response_path")
        if not isinstance(raw_ref, str):
            raise ValueError("linked raw response path missing")
        raw_path = Path(raw_ref).resolve()
        if self.data_dir not in raw_path.parents:
            raise ValueError("raw response path is outside task data directory")
        payload = json.loads(raw_path.read_bytes())
        records = payload.get("orders", []) if isinstance(payload, dict) else []
        matches = [x for x in records if isinstance(x, dict) and clean_hex(x.get("orderHash")) == expected_hash.lower()]
        if len(matches) != 1:
            raise ValueError("linked API body does not contain exactly one matching order")
        return matches[0]

    @staticmethod
    def _append(path: Path, record: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    def _handle(self, order: ParsedOrder, event_meta: dict[str, Any]) -> None:
        try:
            raw = self._find_raw_order(event_meta, order.order_hash)
            status = str(raw.get("orderStatus", "")).lower()
            base = {"order_hash": order.order_hash, "api_order_status": status,
                    "raw_response_path": event_meta.get("raw_response_path"),
                    "raw_sha256": event_meta.get("raw_sha256"),
                    "observed_at": event_meta.get("observation_iso")}
            if status == "filled":
                result = fetch_and_verify_fill(order, raw, self.rpc_pool)
                result.update(base)
                result["api_fill_block"] = parse_strict_int(raw.get("fillBlock"))
                result["exclusive_fill"] = (
                    order.cosigner_decay_start_block is not None
                    and result["api_fill_block"] is not None
                    and result["api_fill_block"] < order.cosigner_decay_start_block
                )
                result["exclusive_filler_expected"] = order.cosigner_exclusive_filler
                result["filler_matches_exclusive"] = (
                    order.cosigner_exclusive_filler is not None
                    and result.get("proven_filler") is not None
                    and order.cosigner_exclusive_filler.lower() == result["proven_filler"].lower()
                )
                self._append(self.fill_path, result)
            elif status == "open":
                result = quote_order_outputs(raw, self.rpc_pool, self.watchlist_path)
                result.update(base)
                result["quote_timing"] = "CURRENT_STATE_AT_OBSERVATION"
                self._append(self.quote_path, result)
            else:
                self._append(self.error_path, {**base, "outcome": "SKIPPED_UNSUPPORTED_API_STATUS"})
        except Exception as exc:
            # Fail visibly to an external error ledger; no UNKNOWN price is represented as a quote.
            self._append(self.error_path, {"order_hash": order.order_hash,
                                            "outcome": "HOOK_ERROR",
                                            "error_type": type(exc).__name__,
                                            "raw_response_path": event_meta.get("raw_response_path"),
                                            "raw_sha256": event_meta.get("raw_sha256")})

    def on_order_observed(self, order: ParsedOrder, event_meta: dict[str, Any]) -> None:
        self._handle(order, event_meta)

    def on_order_updated(self, order: ParsedOrder, event_meta: dict[str, Any]) -> None:
        self._handle(order, event_meta)
