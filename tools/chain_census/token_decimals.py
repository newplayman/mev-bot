#!/usr/bin/env python3
"""
tools/chain_census/token_decimals.py: builds the {token: decimals} file attribution needs.

Reads every token0/token1 from a census watchlist ({"pools": {key: {token0, token1, ...}}}), calls
`decimals()` (0x313ce567) on each token through Multicall3.aggregate3 (allowFailure=true) pinned at ONE block
(the head resolved at start unless --block is given), <=200 sub-calls per batch, rate limited by --max-rps.
Output: {"<token>": int, ..., "_meta": {block, tokens_total, ok, failed, failed_tokens: [...]}}.
Tokens whose call failed, returned empty data, or returned a value > 255 are OMITTED (and counted): attribution
then keeps usd=null for them -- decimals are never defaulted.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.local_state import (  # noqa: E402
    MULTICALL3_ADDRESS,
    compute_selector,
    decode_aggregate3,
    encode_aggregate3,
)

SEL_DECIMALS = compute_selector("decimals()")     # 0x313ce567
MAX_SUBCALLS = 200


def tokens_from_watchlist(path: Path) -> List[str]:
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    pools = d.get("pools") if isinstance(d.get("pools"), dict) else d
    toks = set()
    for v in pools.values():
        if isinstance(v, dict):
            for k in ("token0", "token1"):
                t = v.get(k)
                if isinstance(t, str) and t.lower().startswith("0x") and len(t) == 42:
                    toks.add(t.lower())
    return sorted(toks)


def _result(client: Any, method: str, params: List[Any]) -> Any:
    res = client.call(method, params)
    if isinstance(res, dict):
        if res.get("error"):
            raise RuntimeError(str(res["error"]))
        return res.get("result")
    return res


def read_decimals(client: Any, tokens: List[str], block: Optional[int] = None) -> Dict[str, Any]:
    if block is None:
        block = int(_result(client, "eth_blockNumber", []), 16)
    block_hex = hex(block)
    code = _result(client, "eth_getCode", [MULTICALL3_ADDRESS, block_hex])
    if not code or code in ("0x", "0x0"):
        raise RuntimeError("Multicall3 not deployed at the pinned block")
    ok: Dict[str, int] = {}
    failed: List[Dict[str, Any]] = []
    sel = bytes.fromhex(SEL_DECIMALS[2:])
    for i in range(0, len(tokens), MAX_SUBCALLS):
        chunk = tokens[i:i + MAX_SUBCALLS]
        try:
            raw = _result(client, "eth_call", [{"to": MULTICALL3_ADDRESS,
                                                "data": encode_aggregate3([(t, sel) for t in chunk])}, block_hex])
            res = decode_aggregate3(raw)
            if len(res) != len(chunk):
                raise ValueError(f"{len(res)} results for {len(chunk)} calls")
        except Exception as e:
            failed.extend({"token": t, "reason": f"BATCH_ERROR:{e}"} for t in chunk)
            continue
        for t, (success, data) in zip(chunk, res):
            if not success:
                failed.append({"token": t, "reason": "CALL_FAILED"})
            elif len(data) < 32:
                failed.append({"token": t, "reason": "EMPTY_RETURN"})
            else:
                v = int.from_bytes(data[:32], "big")
                if v > 255:
                    failed.append({"token": t, "reason": f"UNDECODABLE:{v}"})
                else:
                    ok[t] = v
    out: Dict[str, Any] = dict(sorted(ok.items()))
    out["_meta"] = {"block": block, "tokens_total": len(tokens), "ok": len(ok), "failed": len(failed),
                    "failed_tokens": failed}
    return out


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Read token decimals() on-chain for every token in a census watchlist")
    p.add_argument("--rpc", type=str, default="http://172.31.19.150:8547")
    p.add_argument("--watchlist", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="token_decimals.json")
    p.add_argument("--block", type=int, default=None, help="pin block (default: head at start)")
    p.add_argument("--max-rps", type=float, default=30.0)
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    from tools.chain_census.collect import HttpRpcClient, RateLimiter
    client = HttpRpcClient(a.rpc, RateLimiter(a.max_rps))
    out = read_decimals(client, tokens_from_watchlist(a.watchlist), a.block)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    m = out["_meta"]
    print(f"token_decimals: block={m['block']} ok={m['ok']} failed={m['failed']} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
