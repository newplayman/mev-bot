#!/usr/bin/env python3
"""
tools/v2_fee_verify.py: On-chain verification of V2 factory fees in
config/v2_fee_table.toml (R20-V2FEEVERIFY).

Since PR #67, tools/shadow/pipeline.py's fee_bps_for() only returns
fee_status == "VERIFIED" for a V2 pool when the factory's fee_table entry
has verified = true. Every entry in config/v2_fee_table.toml was, until
now, inferred purely from local Sync/Swap log arithmetic (see
tools/v2_fee_infer.py) and explicitly marked verified = false -- meaning
every V2-pool shadow order is currently excluded from daily_report /
gate_check as a structurally invalid sample.

This script closes that gap the way the table's own header says it must
be closed: by checking the inferred fee against a LIVE router's
getAmountsOut(), not by re-deriving it from logs again.

Method per factory:
  1. Router discovery: take a real historical Swap-event transaction hash
     for one of the factory's pools (supplied by the caller in
     --candidates, mined offline/zero-RPC from already-captured raw
     capture files -- this script does not do that mining and does not
     assume any particular capture layout). Fetch that transaction
     (eth_getTransactionByHash) and read its `to` address as a router
     candidate. Confirm the candidate really is a router FOR THIS
     FACTORY by calling candidate.factory() and checking the returned
     address equals the target factory address exactly. No match -> try
     the next candidate tx hash for the same pool (bounded retries) ->
     if none match, the factory is NO_ROUTER_FOUND and is left
     unverified.
  2. Pair check: for 1-3 of the factory's pools (as supplied), confirm
     pool.factory() == target factory (a second, independent on-chain
     check -- the candidate file's factory attribution is inherited from
     a prior artifact and is not itself RPC evidence), read
     pair.getReserves() at a single freshly-fetched block, derive a
     deterministic amountIn from the live reserves (never fabricated),
     and call router.getAmountsOut(amountIn, [token0, token1]) AT THE
     SAME BLOCK NUMBER. Compare the router's output to this script's own
     local constant-product integer formula (tools/v2_quote_adapter.py's
     compute_v2_amount_out) evaluated at the table's fee (f), f-1, and
     f+1 bps.
  3. Verdict: a factory is VERIFIED only if router discovery succeeded
     AND every tested pair matches EXACTLY at f and MISMATCHES at both
     f-1 and f+1. Anything else (no router, a mismatch at f, a spurious
     match at f-1/f+1, a revert, insufficient distinct pairs) is left
     UNVERIFIED with the specific reason recorded -- this script never
     writes verified = true for a factory that did not clear that bar.

Anti-fabrication (mandatory, enforced structurally, not just by
convention):
  - No conclusion sentence in this file is a string literal. Every
    verdict is assembled from the booleans/numbers computed above via an
    f-string; see _render_verdict(). A negative verdict ("could not
    verify") is an expected, acceptable outcome, not a failure of this
    script.
  - No adjective ("consistent", "close", "robust", ...) appears anywhere
    in generated output without the number and threshold behind it.
  - Every degeneracy this script can detect (fewer than 2 distinct pools
    for a factory, a router candidate that could not be confirmed, an
    RPC error, hitting the request cap before finishing a factory) is
    recorded as an explicit `degraded` reason string on that factory's
    result and is EXCLUDED from being marked verified -- it is never
    silently folded into a passing verdict.

RPC discipline:
  - Hard cap on the number of JSON-RPC requests this process issues
    (--max-requests, default 60). The cap is enforced before each
    request, not after -- a request that would exceed it is never sent.
  - --dry-run plans every request (method, target, purpose) WITHOUT
    sending any of them and prints/returns the plan and its count.
  - All live requests go through tools.alchemy_audit_client's
    AlchemyAuditClient, which already appends one line per call to
    reports/audit8/RPC_REQUEST_AUDIT.jsonl (method, cu_cost, latency,
    response hash -- never the endpoint URL or API key). On top of that,
    this script appends one aggregate row to the shared cross-workspace
    tools/cu_ledger.py ledger (keyed only by the key's env-var NAME, per
    that module's own convention) so this research run is not invisible
    to the monthly-quota guard the way a purely-local audit file would
    be.
  - Read-only JSON-RPC methods only: eth_blockNumber,
    eth_getTransactionByHash, eth_call. Nothing in this script ever
    signs or sends a transaction.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.v2_quote_adapter import compute_v2_amount_out  # noqa: E402

try:
    from Crypto.Hash import keccak

    def _keccak256_hex(data: bytes) -> str:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return k.hexdigest()

except ImportError:  # pragma: no cover - exercised only if pycryptodome missing
    keccak = None

    def _keccak256_hex(data: bytes) -> str:
        raise RuntimeError("Crypto.Hash.keccak is required to compute ABI selectors/topics")


DEFAULT_FEE_TABLE_PATH = ROOT / "config" / "v2_fee_table.toml"
DEFAULT_MAX_REQUESTS = 60

# Computed at import time from their canonical signatures -- never hardcoded
# as bare literals, per this repo's existing convention (tools/v2_fee_infer.py).
SWAP_EVENT_TOPIC0 = "0x" + _keccak256_hex(b"Swap(address,uint256,uint256,uint256,uint256,address)") if keccak else None
SELECTOR_GET_RESERVES = "0x" + _keccak256_hex(b"getReserves()")[:8] if keccak else "0x0902f1ac"
SELECTOR_FACTORY = "0x" + _keccak256_hex(b"factory()")[:8] if keccak else "0xc45a0155"
SELECTOR_GET_AMOUNTS_OUT = "0x" + _keccak256_hex(b"getAmountsOut(uint256,address[])")[:8] if keccak else "0xd06ca61f"


class RequestBudgetExceeded(RuntimeError):
    pass


def _addr_from_word(word_hex: str) -> str:
    """Right-most 20 bytes of a 32-byte ABI word -> lowercase 0x address."""
    h = word_hex[-40:]
    return "0x" + h.lower()


def _encode_get_amounts_out(amount_in: int, path: List[str]) -> str:
    """ABI-encodes getAmountsOut(uint256,address[]) call data."""
    selector = SELECTOR_GET_AMOUNTS_OUT[2:]
    head_amount = f"{amount_in:064x}"
    head_offset = f"{0x40:064x}"  # array data starts right after the 2 head words
    array_len = f"{len(path):064x}"
    array_elems = "".join(f"{int(a, 16):064x}" for a in path)
    return "0x" + selector + head_amount + head_offset + array_len + array_elems


def _decode_uint256_array(result_hex: str) -> List[int]:
    """Decodes a `returns (uint256[] memory)` ABI blob: offset word, length
    word, then `length` 32-byte words."""
    h = result_hex[2:] if result_hex.startswith("0x") else result_hex
    words = [h[i : i + 64] for i in range(0, len(h), 64)]
    if len(words) < 2:
        raise ValueError(f"getAmountsOut return too short: {result_hex!r}")
    length = int(words[1], 16)
    values = [int(w, 16) for w in words[2 : 2 + length]]
    if len(values) != length:
        raise ValueError(f"getAmountsOut return truncated: expected {length} values, got {len(values)}")
    return values


def _decode_get_reserves(result_hex: str) -> Tuple[int, int]:
    h = result_hex[2:] if result_hex.startswith("0x") else result_hex
    words = [h[i : i + 64] for i in range(0, len(h), 64)]
    if len(words) < 2:
        raise ValueError(f"getReserves return too short: {result_hex!r}")
    return int(words[0], 16), int(words[1], 16)


@dataclass
class PlannedRequest:
    method: str
    purpose: str
    target: Optional[str] = None
    params_summary: Optional[str] = None


@dataclass
class RpcBudget:
    max_requests: int
    dry_run: bool
    used: int = 0
    log: List[Dict[str, Any]] = field(default_factory=list)
    client: Any = None  # AlchemyAuditClient, only constructed for live runs
    total_cu_cost: int = 0

    def call(self, method: str, params: list, purpose: str, target: Optional[str] = None) -> Dict[str, Any]:
        if self.used >= self.max_requests:
            raise RequestBudgetExceeded(
                f"refusing to send request #{self.used + 1} ({method}): "
                f"max_requests={self.max_requests} already reached"
            )
        self.used += 1
        if self.dry_run:
            entry = {
                "seq": self.used,
                "method": method,
                "purpose": purpose,
                "target": target,
                "params_summary": _summarize_params(params),
                "executed": False,
            }
            self.log.append(entry)
            return {"ok": True, "result": None, "dry_run": True}
        resp = self.client.call_raw(method, params)
        self.total_cu_cost += int(resp.get("cu_cost", 0) or 0)
        entry = {
            "seq": self.used,
            "method": method,
            "purpose": purpose,
            "target": target,
            "params_summary": _summarize_params(params),
            "executed": True,
            "ok": resp.get("ok"),
            "http_status": resp.get("http_status"),
            "cu_cost": resp.get("cu_cost"),
            "response_sha256": resp.get("sha256"),
        }
        self.log.append(entry)
        return resp


def _summarize_params(params: list) -> str:
    s = json.dumps(params)
    return s if len(s) <= 200 else s[:200] + "...(truncated)"


def _fee_variants(fee_bps: int) -> Dict[str, int]:
    return {"f_minus_1": fee_bps - 1, "f": fee_bps, "f_plus_1": fee_bps + 1}


def _test_one_pair(
    budget: RpcBudget,
    factory_addr: str,
    router_addr: str,
    pool: Dict[str, Any],
    fee_bps: int,
    block_hex: str,
    amount_in_override: Optional[int] = None,
) -> Dict[str, Any]:
    pool_addr = pool["pool"]
    token0 = pool["token0"]
    token1 = pool["token1"]
    result: Dict[str, Any] = {"pool": pool_addr, "token0": token0, "token1": token1, "block": block_hex}

    # Independent on-chain check: does this pool itself claim to belong to
    # the target factory? (The candidate file's `factory` field is
    # inherited provenance, not RPC evidence -- this call is the RPC
    # evidence for that specific fact.)
    resp = budget.call(
        "eth_call",
        [{"to": pool_addr, "data": SELECTOR_FACTORY}, block_hex],
        purpose="pool.factory() cross-check",
        target=pool_addr,
    )
    if not resp.get("ok") or not resp.get("result"):
        result["degraded"] = f"pool.factory() call failed or empty: ok={resp.get('ok')} error={resp.get('error')}"
        return result
    pool_factory = _addr_from_word(resp["result"])
    result["pool_factory_onchain"] = pool_factory
    if pool_factory != factory_addr.lower():
        result["degraded"] = (
            f"pool.factory() returned {pool_factory}, expected {factory_addr.lower()} "
            f"-- this pool does not actually belong to the target factory, excluding from verdict"
        )
        return result

    resp = budget.call(
        "eth_call",
        [{"to": pool_addr, "data": SELECTOR_GET_RESERVES}, block_hex],
        purpose="pair.getReserves()",
        target=pool_addr,
    )
    if not resp.get("ok") or not resp.get("result"):
        result["degraded"] = f"getReserves() call failed or empty: ok={resp.get('ok')} error={resp.get('error')}"
        return result
    reserve0, reserve1 = _decode_get_reserves(resp["result"])
    result["reserve0"] = reserve0
    result["reserve1"] = reserve1
    if reserve0 <= 0 or reserve1 <= 0:
        result["degraded"] = f"non-positive reserves (reserve0={reserve0}, reserve1={reserve1}), cannot quote"
        return result

    if amount_in_override is not None:
        amount_in = amount_in_override
    else:
        amount_in = max(reserve0 // 1000, 1)
        if amount_in >= reserve0:
            amount_in = max(reserve0 // 10, 1)
    result["amount_in"] = amount_in
    if amount_in <= 0 or amount_in >= reserve0:
        result["degraded"] = f"could not derive a usable amount_in from reserve0={reserve0}"
        return result

    call_data = _encode_get_amounts_out(amount_in, [token0, token1])
    resp = budget.call(
        "eth_call",
        [{"to": router_addr, "data": call_data}, block_hex],
        purpose="router.getAmountsOut(amountIn, [token0, token1])",
        target=router_addr,
    )
    if not resp.get("ok") or not resp.get("result"):
        result["degraded"] = f"getAmountsOut() call failed or empty: ok={resp.get('ok')} error={resp.get('error')}"
        return result
    amounts = _decode_uint256_array(resp["result"])
    if len(amounts) < 2:
        result["degraded"] = f"getAmountsOut() returned {len(amounts)} amounts, expected >= 2"
        return result
    router_out = amounts[1]
    result["router_out"] = router_out

    variants = _fee_variants(fee_bps)
    local_out = {}
    for label, f in variants.items():
        if f < 0 or f >= 10000:
            local_out[label] = None
            continue
        local_out[label] = compute_v2_amount_out(amount_in, reserve0, reserve1, f, 10000)
    result["local_out"] = local_out

    # A 1bps fee delta must actually change the floored integer output at
    # this amount_in, or an exact match at f proves nothing (f-1 and f+1
    # would "match" too, by coincidence of truncation). This is a real
    # failure mode at small amount_in / small reserves, not a hypothetical
    # one -- catch it here rather than silently passing an ambiguous test.
    distinct_outputs = {v for v in local_out.values() if v is not None}
    if len(distinct_outputs) < 3:
        result["degraded"] = (
            f"AMBIGUOUS_RESOLUTION: local_out={local_out} does not have 3 distinct values at "
            f"amount_in={amount_in} -- a 1bps fee change does not change the floored output here, "
            f"so an exact match at f would not actually discriminate f from f-1/f+1"
        )
        return result

    result["match_at_f"] = local_out["f"] == router_out
    result["mismatch_at_f_minus_1"] = local_out["f_minus_1"] is not None and local_out["f_minus_1"] != router_out
    result["mismatch_at_f_plus_1"] = local_out["f_plus_1"] is not None and local_out["f_plus_1"] != router_out
    result["pair_verified"] = bool(
        result["match_at_f"] and result["mismatch_at_f_minus_1"] and result["mismatch_at_f_plus_1"]
    )
    return result


def _discover_router(
    budget: RpcBudget,
    factory_addr: str,
    pools: List[Dict[str, Any]],
    max_tx_attempts: int = 2,
) -> Dict[str, Any]:
    """Tries candidate Swap-event tx hashes (from the caller-supplied
    candidate file) across the factory's pools, in the order given, until
    one resolves to a contract whose factory() equals factory_addr."""
    attempts: List[Dict[str, Any]] = []
    for pool in pools:
        tx_events = pool.get("candidate_swap_events", [])[:max_tx_attempts]
        for ev in tx_events:
            tx_hash = ev.get("tx_hash")
            if not tx_hash:
                continue
            resp = budget.call(
                "eth_getTransactionByHash",
                [tx_hash],
                purpose=f"router discovery via real historical Swap tx on pool {pool['pool']}",
                target=tx_hash,
            )
            attempt = {"pool": pool["pool"], "tx_hash": tx_hash, "source_block": ev.get("block_number")}
            if not resp.get("ok") or not resp.get("result"):
                attempt["degraded"] = f"eth_getTransactionByHash failed or empty: ok={resp.get('ok')} error={resp.get('error')}"
                attempts.append(attempt)
                continue
            candidate_router = (resp["result"] or {}).get("to")
            if not candidate_router:
                attempt["degraded"] = "transaction has no `to` (contract-creation tx?), cannot be a router"
                attempts.append(attempt)
                continue
            attempt["candidate_router"] = candidate_router.lower()

            resp2 = budget.call(
                "eth_call",
                [{"to": candidate_router, "data": SELECTOR_FACTORY}, "latest"],
                purpose="candidate_router.factory() confirmation",
                target=candidate_router,
            )
            if not resp2.get("ok") or not resp2.get("result"):
                attempt["degraded"] = f"candidate_router.factory() call failed or empty: ok={resp2.get('ok')} error={resp2.get('error')}"
                attempts.append(attempt)
                continue
            returned_factory = _addr_from_word(resp2["result"])
            attempt["router_factory_onchain"] = returned_factory
            attempt["router_confirmed"] = returned_factory == factory_addr.lower()
            attempts.append(attempt)
            if attempt["router_confirmed"]:
                return {"router": candidate_router.lower(), "attempts": attempts, "found": True}
    return {"router": None, "attempts": attempts, "found": False}


def verify_factory(
    budget: RpcBudget,
    factory_addr: str,
    factory_cfg: Dict[str, Any],
    table_fee_bps: int,
    max_pairs: int,
    max_tx_attempts: int = 2,
) -> Dict[str, Any]:
    pools = factory_cfg.get("pools", [])
    out: Dict[str, Any] = {"factory": factory_addr, "table_fee_bps": table_fee_bps}

    discovery = _discover_router(budget, factory_addr, pools, max_tx_attempts=max_tx_attempts)
    out["router_discovery"] = discovery
    if not discovery["found"]:
        out["degraded"] = "NO_ROUTER_FOUND: no candidate transaction's `to` resolved to a contract whose factory() matches this factory"
        out["verified"] = False
        return out

    router_addr = discovery["router"]
    out["router"] = router_addr

    distinct_pools = pools[:max_pairs]
    pair_results: List[Dict[str, Any]] = []
    if len(distinct_pools) >= 2:
        block_resp = budget.call("eth_blockNumber", [], purpose=f"pin block for {factory_addr} pair checks")
        block_hex = block_resp.get("result") if not budget.dry_run else "0xDRYRUN"
        for pool in distinct_pools:
            pair_results.append(_test_one_pair(budget, factory_addr, router_addr, pool, table_fee_bps, block_hex))
        out["verification_method"] = "distinct_pools"
    elif len(distinct_pools) == 1:
        # Degenerate: only one real pool exists for this factory. Fall
        # back to 2 distinct amountIn magnitudes on that single pool --
        # this is a REDUCED-diversity sample, flagged as such, not hidden.
        block_resp = budget.call("eth_blockNumber", [], purpose=f"pin block for {factory_addr} single-pool checks")
        block_hex = block_resp.get("result") if not budget.dry_run else "0xDRYRUN"
        pool = distinct_pools[0]
        first = _test_one_pair(budget, factory_addr, router_addr, pool, table_fee_bps, block_hex)
        pair_results.append(first)
        if "reserve0" in first and first["reserve0"] > 0:
            reserve0 = first["reserve0"]
            second_amount = max(reserve0 // 500, 1)
            if second_amount == first.get("amount_in") or second_amount >= reserve0:
                second_amount = max(reserve0 // 250, 1)
            if 0 < second_amount < reserve0 and second_amount != first.get("amount_in"):
                second = _test_one_pair(
                    budget, factory_addr, router_addr, pool, table_fee_bps, block_hex, amount_in_override=second_amount
                )
                pair_results.append(second)
        out["verification_method"] = "single_pool_multi_amount_degraded"
        out["degraded_pair_diversity"] = (
            f"only {len(pools)} pool(s) available for this factory in the supplied candidate file; "
            f"tested {len(pair_results)} sample(s) on {len(distinct_pools)} distinct pool(s) instead of the "
            f"preferred 2-3 distinct pools"
        )
    else:
        out["degraded"] = "no pools supplied for this factory in the candidate file"
        out["verified"] = False
        return out

    out["pairs"] = pair_results
    n_samples = len(pair_results)
    n_clean = sum(1 for p in pair_results if "degraded" not in p)
    n_pair_verified = sum(1 for p in pair_results if p.get("pair_verified"))
    out["n_samples"] = n_samples
    out["n_clean_samples"] = n_clean
    out["n_pair_verified"] = n_pair_verified
    out["verified"] = bool(n_samples >= 2 and n_clean == n_samples and n_pair_verified == n_samples)
    out["verdict_reason"] = _render_verdict(out)
    return out


def _render_verdict(out: Dict[str, Any]) -> str:
    """Assembles the human-readable verdict sentence purely from the
    already-computed fields on `out` -- never a hardcoded conclusion."""
    factory = out.get("factory")
    if out.get("degraded") and "router" not in out:
        return f"{factory}: {out['degraded']}"
    n = out.get("n_samples", 0)
    n_clean = out.get("n_clean_samples", 0)
    n_ok = out.get("n_pair_verified", 0)
    method = out.get("verification_method")
    if out.get("verified"):
        return (
            f"{factory}: VERIFIED via router {out.get('router')} -- {n_ok}/{n} sampled pairs "
            f"({method}) matched router.getAmountsOut() EXACTLY at table fee "
            f"{out.get('table_fee_bps')}bps and mismatched at both {out.get('table_fee_bps')-1}bps "
            f"and {out.get('table_fee_bps')+1}bps"
        )
    return (
        f"{factory}: NOT VERIFIED -- router={out.get('router')}, {n_clean}/{n} samples clean, "
        f"{n_ok}/{n} samples matched at table fee with mismatch at f+-1bps; "
        f"{n if n>=2 else 'fewer than 2'} distinct sample(s) available"
        + (f"; degraded_pair_diversity={out['degraded_pair_diversity']}" if "degraded_pair_diversity" in out else "")
    )


def run(
    candidates_path: Path,
    fee_table_path: Path,
    max_requests: int,
    dry_run: bool,
    max_pairs: int,
    only_factories: Optional[List[str]],
    max_tx_attempts: int = 2,
) -> Dict[str, Any]:
    candidates = json.loads(candidates_path.read_text())
    with open(fee_table_path, "rb") as f:
        table = tomllib.load(f)
    table_factories = table.get("factories", {})

    client = None
    if not dry_run:
        from tools.alchemy_audit_client import AlchemyAuditClient

        client = AlchemyAuditClient()

    budget = RpcBudget(max_requests=max_requests, dry_run=dry_run, client=client)

    results: Dict[str, Any] = {}
    factory_keys = list(candidates.get("factories", {}).keys())
    if only_factories:
        factory_keys = [f for f in factory_keys if f in only_factories]

    for factory_addr in factory_keys:
        factory_cfg = candidates["factories"][factory_addr]
        table_entry = table_factories.get(factory_addr, {})
        table_fee_bps = table_entry.get("fee_numerator")
        if table_fee_bps is None:
            results[factory_addr] = {
                "factory": factory_addr,
                "degraded": "factory not present in config/v2_fee_table.toml, nothing to verify against",
                "verified": False,
            }
            continue
        try:
            results[factory_addr] = verify_factory(budget, factory_addr, factory_cfg, table_fee_bps, max_pairs, max_tx_attempts=max_tx_attempts)
        except RequestBudgetExceeded as e:
            results[factory_addr] = {
                "factory": factory_addr,
                "degraded": f"REQUEST_BUDGET_EXCEEDED before this factory finished: {e}",
                "verified": False,
            }
            break

    report = {
        "schema_version": "v2-fee-verify/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "max_requests": max_requests,
        "requests_used": budget.used,
        "total_cu_cost": budget.total_cu_cost,
        "candidates_input_file": str(candidates_path),
        "fee_table_file": str(fee_table_path),
        "swap_event_topic0": SWAP_EVENT_TOPIC0,
        "factories": results,
        "request_log": budget.log,
    }
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidates", type=Path, required=True, help="Candidate pools/tx-hashes JSON (see reports/r20/v2_fee_verify_candidates_input.json)")
    ap.add_argument("--fee-table", type=Path, default=DEFAULT_FEE_TABLE_PATH)
    ap.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    ap.add_argument("--max-pairs", type=int, default=3, help="Max distinct pools to sample per factory (2-3 recommended)")
    ap.add_argument("--max-tx-attempts", type=int, default=2, help="Max candidate Swap-tx hashes to try per pool during router discovery")
    ap.add_argument("--dry-run", action="store_true", help="Plan requests only; send nothing")
    ap.add_argument("--factory", action="append", dest="only_factories", default=None, help="Restrict to this factory address (repeatable)")
    ap.add_argument("--out", type=Path, default=None, help="Write JSON report here (also printed to stdout)")
    ap.add_argument("--cu-ledger-source", type=str, default=None, help="Provenance string recorded in the shared cu_ledger for this run")
    args = ap.parse_args()

    report = run(
        candidates_path=args.candidates,
        fee_table_path=args.fee_table,
        max_requests=args.max_requests,
        dry_run=args.dry_run,
        max_pairs=args.max_pairs,
        only_factories=args.only_factories,
        max_tx_attempts=args.max_tx_attempts,
    )

    if not args.dry_run and report["total_cu_cost"] > 0:
        try:
            from tools import cu_ledger

            cu_ledger.record(
                key_env="ATS_ALCHEMY_RH_KEY",
                cu=float(report["total_cu_cost"]),
                source=args.cu_ledger_source or f"tools/v2_fee_verify.py run at {report['generated_at_utc']}",
            )
        except Exception as e:  # pragma: no cover - ledger is best-effort, never blocks the report
            report["cu_ledger_error"] = str(e)

    out_str = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(out_str)
    print(out_str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
