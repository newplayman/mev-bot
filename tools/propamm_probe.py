#!/usr/bin/env python3
"""
R16-PROPAMM step 1+2: on-chain inventory + direct-fillability probe.

Read-only only. Writes ~/r14_artifacts/propamm/PROPAMM_PROBE.json.
Never touches the production repo's data/ or reports/ dirs.
"""
import sys
import json
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
from propamm_rpc_lite import RpcLiteClient, keccak_selector, enc_uint256, enc_bool, enc_address

ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

REGISTRY = "0x71a120CbBf3Ce7cD910a3c50fF77aFc62735687E"
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

# From /router-volume providers breakdown for the actual top-10 stock/etf-by-USDG-volume
# markets over the trailing 30d (computed via /market-volume, see PROPAMM_INVENTORY.json).
PAIRS = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else {}

RAW_CALL_ADDRS = sorted({
    p["pool_address"]
    for pair in PAIRS.values()
    for p in pair["providers"]
    if p["protocol"] == "raw_call"
})

SEL_GET_AMOUNT_OUT = keccak_selector("getAmountOut(bool,uint256)")
SEL_SWAP_EXACT_IN = keccak_selector("swapExactIn(bool,uint256,uint256,address,uint256)")
SEL_GET_RESERVES = keccak_selector("getReserves()")
SEL_SLOT0 = keccak_selector("slot0()")
SEL_TOKEN0 = keccak_selector("token0()")
SEL_TOKEN1 = keccak_selector("token1()")
SEL_GET_FEATURE = keccak_selector("getFeature(uint128)")
SEL_OWNER_OF = keccak_selector("ownerOf(uint256)")


def eth_call(rpc, to, data, frm=None, state_override=None, tag="latest"):
    tx = {"to": to, "data": data}
    if frm:
        tx["from"] = frm
    params = [tx, tag]
    if state_override:
        params.append(state_override)
    result, err = rpc.call("eth_call", params, params_summary=f"to={to} data={data[:10]} frm={frm}")
    return result, err


def try_selector(rpc, addr, selector, extra_data="", label=""):
    data = selector + extra_data
    result, err = eth_call(rpc, addr, data)
    if err is None and result and result != "0x":
        return {"ok": True, "selector": selector, "label": label, "result": result}
    return {"ok": False, "selector": selector, "label": label, "error": err}


def classify_contract(rpc, addr):
    """Probe an address for propAMM / V2 / V3 interface signatures."""
    out = {"address": addr}
    code, err = rpc.call("eth_getCode", [addr, "latest"], params_summary=f"getCode {addr}")
    out["code_size_bytes"] = (len(code) - 2) // 2 if code else 0
    out["is_contract"] = bool(code and code != "0x")
    out["is_eip1167_minimal_proxy"] = bool(code and code.startswith("0x363d3d373d3d3d363d73"))

    # getAmountOut(bool=true, amountIn=1e6) -- tiny probe amount, read-only
    probe_amt = enc_bool(True) + enc_uint256(1_000_000)
    out["getAmountOut_zeroForOne_true"] = try_selector(rpc, addr, SEL_GET_AMOUNT_OUT, probe_amt, "getAmountOut(true,1e6)")
    probe_amt2 = enc_bool(False) + enc_uint256(1_000_000)
    out["getAmountOut_zeroForOne_false"] = try_selector(rpc, addr, SEL_GET_AMOUNT_OUT, probe_amt2, "getAmountOut(false,1e6)")
    out["getReserves"] = try_selector(rpc, addr, SEL_GET_RESERVES, "", "getReserves()")
    out["slot0"] = try_selector(rpc, addr, SEL_SLOT0, "", "slot0()")
    out["token0"] = try_selector(rpc, addr, SEL_TOKEN0, "", "token0()")
    out["token1"] = try_selector(rpc, addr, SEL_TOKEN1, "", "token1()")
    return out


def main():
    rpc = RpcLiteClient(min_interval_sec=0.6, cu_hard_cap=int(sys.argv[2]) if len(sys.argv) > 2 else 20000)

    report = {
        "schema_version": "r16-propamm-probe/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id_expected": 4663,
    }

    chain_id_hex, err = rpc.call("eth_chainId", [])
    report["chain_id_actual"] = int(chain_id_hex, 16) if chain_id_hex else None
    report["chain_id_error"] = err

    block_hex, _ = rpc.call("eth_blockNumber", [])
    report["block_at_probe"] = int(block_hex, 16) if block_hex else None

    # --- Registry ---
    registry = {"address": REGISTRY}
    code, _ = rpc.call("eth_getCode", [REGISTRY, "latest"])
    registry["is_contract"] = bool(code and code != "0x")
    registry["code_size_bytes"] = (len(code) - 2) // 2 if code else 0
    feature_routers = {}
    for feature_id in (2, 3):
        data = SEL_GET_FEATURE + enc_uint256(feature_id)
        result, err = eth_call(rpc, REGISTRY, data)
        feature_routers[str(feature_id)] = {"raw_result": result, "error": err}
        if result and len(result) >= 2 + 64 * 4:
            # (previous, current, next, paused) as 4 words
            words = [result[2 + i*64: 2 + (i+1)*64] for i in range(4)]
            feature_routers[str(feature_id)]["decoded"] = {
                "previous": "0x" + words[0][-40:],
                "current": "0x" + words[1][-40:],
                "next": "0x" + words[2][-40:],
                "paused": int(words[3], 16) != 0,
            }
    registry["features"] = feature_routers
    report["registry"] = registry

    current_router = None
    try:
        current_router = feature_routers["2"]["decoded"]["current"]
    except Exception:
        pass
    report["rialto_router_feature2_current"] = current_router
    if current_router and int(current_router, 16) != 0:
        rcode, _ = rpc.call("eth_getCode", [current_router, "latest"])
        report["rialto_router_is_contract"] = bool(rcode and rcode != "0x")
        report["rialto_router_code_size_bytes"] = (len(rcode) - 2) // 2 if rcode else 0

    # --- propAMM pool inventory + classification ---
    propamm_pools = {}
    for sym, pair in PAIRS.items():
        for p in pair["providers"]:
            if p["protocol"] == "propamm":
                addr = p["pool_address"]
                propamm_pools[sym] = {
                    "symbol": sym,
                    "pool_address": addr,
                    "pool_id_label": p.get("pool_id"),
                    "volume_quote_30d": p["volume_quote"],
                    "trade_count_30d": p["trade_count"],
                }
    for sym, info in propamm_pools.items():
        info["onchain_probe"] = classify_contract(rpc, info["pool_address"])

    report["propamm_pools"] = propamm_pools

    # --- raw_call addresses: classify them the same way to determine what protocol
    #     they actually are (Rialto's "raw_call" tag is an execution-path label, not
    #     necessarily a distinct AMM protocol -- see README note in PROPAMM_INVENTORY.json)
    raw_call_classification = {}
    for addr in RAW_CALL_ADDRS:
        raw_call_classification[addr] = classify_contract(rpc, addr)
    report["raw_call_address_classification"] = raw_call_classification

    # --- direct fillability simulation: swapExactIn from EOA vs from RialtoRouter ---
    # Arbitrary non-router "attacker-controlled" EOA-looking address for the negative-control
    # simulation. Not a real private key; used purely as the `from` field of a read-only eth_call.
    fake_eoa = "0x" + "dead" * 10
    fillability = {}
    for sym, info in propamm_pools.items():
        addr = info["pool_address"]
        # swapExactIn(bool zeroForOne, uint256 amountIn, uint256 amountOutMin, address to, uint256 deadline)
        tiny_amt = 1_000_000  # 1 USDG-equivalent unit (6 decimals) or 1e6 wei-units, tiny/probe-only
        data = (SEL_SWAP_EXACT_IN
                + enc_bool(True)
                + enc_uint256(tiny_amt)
                + enc_uint256(0)
                + enc_address(fake_eoa)
                + enc_uint256(9_999_999_999))
        res_eoa, err_eoa = eth_call(rpc, addr, data, frm=fake_eoa)
        res_router, err_router = None, None
        if current_router and int(current_router, 16) != 0:
            data2 = (SEL_SWAP_EXACT_IN
                     + enc_bool(True)
                     + enc_uint256(tiny_amt)
                     + enc_uint256(0)
                     + enc_address(current_router)
                     + enc_uint256(9_999_999_999))
            res_router, err_router = eth_call(rpc, addr, data2, frm=current_router)
        fillability[sym] = {
            "pool_address": addr,
            "from_fake_eoa": {"from": fake_eoa, "result": res_eoa, "error": err_eoa},
            "from_rialto_router": {"from": current_router, "result": res_router, "error": err_router},
            "revert_reason_identical": (
                (err_eoa or {}).get("data") == (err_router or {}).get("data")
                if err_eoa is not None and err_router is not None else None
            ),
        }
    report["fillability_simulation"] = fillability

    report["cu_consumed_total"] = rpc.cu_consumed
    report["rpc_calls_total"] = rpc.n_calls

    out_path = ARTIFACT_DIR / "PROPAMM_PROBE.json"
    out_path.write_text(json.dumps(report, indent=2))
    print(f"WROTE {out_path}  cu_consumed={rpc.cu_consumed}  calls={rpc.n_calls}")


if __name__ == "__main__":
    main()
