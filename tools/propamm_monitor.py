#!/usr/bin/env python3
"""
R16-PROPAMM step 3: synchronized propAMM vs passive-pool price/spread capture.

For each pair with a confirmed propAMM leg (has_propamm_leg == True in
PROPAMM_INVENTORY.json), each tick reads:
  - propAMM.getAmountOut(zeroForOne, amountIn) both directions, at 3 USDG-equivalent
    sizes (100 / 1,000 / 5,000), via direct eth_call (no state override needed --
    getAmountOut is a plain view function).
  - the paired passive Uniswap V3 pool's slot0() (spot sqrtPriceX96), once per pair
    per tick, per the task spec's explicit allowance of slot0/getReserves for the
    passive side (no full swap simulation on the passive leg).

Rate limit: enforced by rpc_lite.RpcLiteClient at >=2s between individual JSON-RPC
calls (task requirement: "not more than 1 request / 2 seconds"). CU hard cap is
also enforced by the same client and this script fails loudly (does not silently
truncate) if it would be exceeded.

Output: one JSON line per tick to ~/r14_artifacts/propamm/PROPAMM_MONITOR_RAW.jsonl.
This is a raw capture; statistics/verdicts are computed afterward by
propamm_analyze.py from this file, never fabricated here.
"""
import sys
import json
import time
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal, getcontext

sys.path.insert(0, str(Path(__file__).resolve().parent))
from propamm_rpc_lite import RpcLiteClient, keccak_selector, enc_uint256, enc_bool, enc_address

getcontext().prec = 60

ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"
RAW_LOG = ARTIFACT_DIR / "PROPAMM_MONITOR_RAW.jsonl"
STATUS_FILE = ARTIFACT_DIR / "PROPAMM_MONITOR_STATUS.json"

USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
USDG_DECIMALS = 6
STOCK_DECIMALS = 18  # confirmed via /tokens for all 10 symbols in this universe

SEL_GET_AMOUNT_OUT = keccak_selector("getAmountOut(bool,uint256)")
SEL_SLOT0 = keccak_selector("slot0()")

SIZES_USDG = [100, 1000, 5000]


def eth_call(rpc, to, data, summary):
    result, err = rpc.call("eth_call", [{"to": to, "data": data}, "latest"], params_summary=summary)
    return result, err


def get_amount_out(rpc, pool, zero_for_one, amount_in, summary):
    data = SEL_GET_AMOUNT_OUT + enc_bool(zero_for_one) + enc_uint256(amount_in)
    result, err = eth_call(rpc, pool, data, summary)
    if err or not result:
        return None, err
    return int(result, 16), None


def get_slot0(rpc, pool, summary):
    result, err = eth_call(rpc, pool, SEL_SLOT0, summary)
    if err or not result or len(result) < 2 + 64:
        return None, err
    sqrt_price_x96 = int(result[2:2 + 64], 16)
    return sqrt_price_x96, None


def v3_price_token1_per_token0(sqrt_price_x96: int, dec0: int, dec1: int) -> Decimal:
    """Standard Uniswap V3 spot price: token1 per token0, decimal-adjusted."""
    ratio = (Decimal(sqrt_price_x96) / Decimal(2 ** 96)) ** 2
    return ratio * (Decimal(10) ** (dec0 - dec1))


def main():
    inv_path = sys.argv[1]
    duration_sec = int(sys.argv[2])
    cu_cap = int(sys.argv[3])
    min_interval = float(sys.argv[4]) if len(sys.argv) > 4 else 2.0

    inv = json.loads(Path(inv_path).read_text())
    pairs = {}
    for sym, e in inv["pairs"].items():
        if not e["has_propamm_leg"]:
            continue
        oc = e["passive_pool_onchain"]
        pairs[sym] = {
            "propamm_pool": e["propamm_pool_address"],
            "base_token": e["base_token_address"].lower(),
            "quote_token": USDG,
            "passive_pool": e["passive_pool_address_selected"],
            "passive_fee_bps_x100": oc["fee_bps_x100"],
            "passive_token0": oc["token0"].lower(),
            "passive_token1": oc["token1"].lower(),
        }

    rpc = RpcLiteClient(min_interval_sec=min_interval, cu_hard_cap=cu_cap)
    start_ts = time.time()
    deadline = start_ts + duration_sec
    tick_no = 0

    RAW_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(RAW_LOG, "a", encoding="utf-8") as logf:
        while time.time() < deadline:
            tick_no += 1
            tick_start = time.time()
            block_hex, _ = rpc.call("eth_blockNumber", [])
            block_num = int(block_hex, 16) if block_hex else None
            tick_rec = {
                "tick": tick_no,
                "ts_utc": datetime.now(timezone.utc).isoformat(),
                "block_at_tick_start": block_num,
                "pairs": {},
            }

            for sym, cfg in pairs.items():
                if time.time() >= deadline:
                    break
                pool = cfg["propamm_pool"]
                base_is_token0 = True  # propAMM: token0 == base/stock per probe (verified for all 10 in PROPAMM_PROBE.json)

                pair_rec = {"quotes": []}
                # 3 sizes, buy direction (USDG -> stock): zeroForOne = (sell token1=USDG) => False
                # since propAMM token0 = stock (base), token1 = USDG for every pair in this universe
                # (confirmed on-chain in propamm_probe.py's token0()/token1() calls).
                base_price_hint = None
                for size in SIZES_USDG:
                    amt_in_usdg = size * (10 ** USDG_DECIMALS)
                    out_stock, err_buy = get_amount_out(
                        rpc, pool, False, amt_in_usdg, f"{sym} propAMM buy size={size}"
                    )
                    if out_stock and base_price_hint is None:
                        # USDG per stock, from this size's implied price (used only to size the
                        # sell-direction leg in comparable USDG-equivalent notional).
                        base_price_hint = Decimal(amt_in_usdg) / Decimal(10 ** USDG_DECIMALS) / (
                            Decimal(out_stock) / Decimal(10 ** STOCK_DECIMALS)
                        )
                    pair_rec["quotes"].append({
                        "size_usdg": size, "direction": "usdg_to_stock",
                        "amount_in_raw": amt_in_usdg, "amount_out_raw": out_stock, "error": err_buy,
                    })

                for size in SIZES_USDG:
                    if base_price_hint is None or base_price_hint == 0:
                        pair_rec["quotes"].append({
                            "size_usdg": size, "direction": "stock_to_usdg",
                            "amount_in_raw": None, "amount_out_raw": None,
                            "error": {"degenerate": "no base_price_hint available this tick"},
                        })
                        continue
                    stock_amt = int((Decimal(size) / base_price_hint) * Decimal(10 ** STOCK_DECIMALS))
                    out_usdg, err_sell = get_amount_out(
                        rpc, pool, True, stock_amt, f"{sym} propAMM sell size={size}"
                    )
                    pair_rec["quotes"].append({
                        "size_usdg": size, "direction": "stock_to_usdg",
                        "amount_in_raw": stock_amt, "amount_out_raw": out_usdg, "error": err_sell,
                    })

                sqrt_price, err_slot0 = get_slot0(rpc, cfg["passive_pool"], f"{sym} passive slot0")
                passive_price_usdg_per_stock = None
                if sqrt_price is not None:
                    dec0 = USDG_DECIMALS if cfg["passive_token0"] == USDG else STOCK_DECIMALS
                    dec1 = STOCK_DECIMALS if cfg["passive_token0"] == USDG else USDG_DECIMALS
                    p_t1_per_t0 = v3_price_token1_per_token0(sqrt_price, dec0, dec1)
                    if cfg["passive_token0"] == USDG:
                        # price is stock(token1) per usdg(token0); invert for usdg-per-stock
                        passive_price_usdg_per_stock = (Decimal(1) / p_t1_per_t0) if p_t1_per_t0 != 0 else None
                    else:
                        # token0 = stock, token1 = usdg -> p_t1_per_t0 IS usdg-per-stock already
                        passive_price_usdg_per_stock = p_t1_per_t0

                pair_rec["passive_slot0_sqrt_price_x96"] = sqrt_price
                pair_rec["passive_slot0_error"] = err_slot0
                pair_rec["passive_price_usdg_per_stock"] = str(passive_price_usdg_per_stock) if passive_price_usdg_per_stock is not None else None
                pair_rec["passive_fee_bps_x100"] = cfg["passive_fee_bps_x100"]

                tick_rec["pairs"][sym] = pair_rec

            logf.write(json.dumps(tick_rec) + "\n")
            logf.flush()

            STATUS_FILE.write_text(json.dumps({
                "tick_no": tick_no,
                "elapsed_sec": round(time.time() - start_ts, 1),
                "cu_consumed": rpc.cu_consumed,
                "rpc_calls": rpc.n_calls,
                "last_tick_ts_utc": tick_rec["ts_utc"],
                "target_duration_sec": duration_sec,
            }, indent=2))

    print(f"DONE ticks={tick_no} elapsed={time.time()-start_ts:.1f}s cu={rpc.cu_consumed} calls={rpc.n_calls}")


if __name__ == "__main__":
    main()
