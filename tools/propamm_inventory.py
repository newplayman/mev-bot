#!/usr/bin/env python3
"""
R16-PROPAMM step 1: build the final pair inventory combining
  - Rialto public /market-volume + /router-volume (already fetched, passed in as JSON)
  - the U26D production checkout's data/pool_registry_v4keys.json (read-only match by
    pool address -> token0/token1/fee/venue)
  - on-chain confirmation (fee()/token0()/token1()) of the chosen passive V3 pool

Read-only. Writes ~/r14_artifacts/propamm/PROPAMM_INVENTORY.json.
Never writes into the production repo's data/ or reports/ directories.
"""
import sys
import json
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
from propamm_rpc_lite import RpcLiteClient, keccak_selector, enc_uint256, enc_bool, enc_address

REPO = Path.home() / "Documents" / "ChatGPT" / "work" / "RH_ATOMIC_TURNOVER_SHADOW_v1.1"
ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"

SEL_FEE = keccak_selector("fee()")
SEL_TOKEN0 = keccak_selector("token0()")
SEL_TOKEN1 = keccak_selector("token1()")
SEL_DECIMALS = keccak_selector("decimals()")


def main():
    pairs = json.loads(Path(sys.argv[1]).read_text())          # router-volume providers per symbol
    passive_sel = json.loads(Path(sys.argv[2]).read_text())    # symbol -> chosen v3 pool addr (or None)
    probe = json.loads((ARTIFACT_DIR / "PROPAMM_PROBE.json").read_text())
    market_meta = json.loads(Path(sys.argv[3]).read_text())    # symbol -> {address, name, 30d volume from market-volume}

    rpc = RpcLiteClient(min_interval_sec=0.6, cu_hard_cap=int(sys.argv[4]) if len(sys.argv) > 4 else 8000)

    # Load production pool registry (read-only) for cross-reference.
    registry_path = REPO / "data" / "pool_registry_v4keys.json"
    registry = json.loads(registry_path.read_text())
    pools_by_addr = registry["pools"]

    out = {
        "schema_version": "r16-propamm-inventory/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": 4663,
        "source_repo_registry": str(registry_path),
        "source_repo_registry_schema_version": registry.get("schema_version"),
        "pairs": {},
    }

    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    for sym, pair in pairs.items():
        propamm_info = probe["propamm_pools"].get(sym)
        passive_addr = passive_sel.get(sym)
        entry = {
            "symbol": sym,
            "base_token_address": market_meta.get(sym, {}).get("address"),
            "quote_token_address": usdg,
            "volume_30d_quote_usdg": pair.get("total_volume_quote"),
            "trade_count_30d": pair.get("total_trade_count"),
            "providers_raw": pair["providers"],
            "has_propamm_leg": propamm_info is not None,
            "propamm_pool_address": propamm_info["pool_address"] if propamm_info else None,
            "propamm_pool_id_label": propamm_info.get("pool_id_label") if propamm_info else None,
            "passive_pool_address_selected": passive_addr,
        }

        if passive_addr:
            key = passive_addr.lower()
            reg_entry = pools_by_addr.get(key)
            entry["passive_pool_registry_match"] = reg_entry
            # On-chain confirmation, independent of the local registry file.
            fee_res, fee_err = rpc.call("eth_call", [{"to": passive_addr, "data": SEL_FEE}, "latest"])
            t0_res, t0_err = rpc.call("eth_call", [{"to": passive_addr, "data": SEL_TOKEN0}, "latest"])
            t1_res, t1_err = rpc.call("eth_call", [{"to": passive_addr, "data": SEL_TOKEN1}, "latest"])
            entry["passive_pool_onchain"] = {
                "fee_raw": fee_res, "fee_bps_x100": int(fee_res, 16) if fee_res else None,
                "token0": ("0x" + t0_res[-40:]) if t0_res else None,
                "token1": ("0x" + t1_res[-40:]) if t1_res else None,
                "fee_err": fee_err, "token0_err": t0_err, "token1_err": t1_err,
            }
            if reg_entry:
                onchain_fee = int(fee_res, 16) if fee_res else None
                entry["registry_vs_onchain_fee_match"] = (reg_entry.get("fee") == onchain_fee)
                entry["registry_vs_onchain_token0_match"] = (
                    reg_entry.get("token0", "").lower() == (("0x" + t0_res[-40:]).lower() if t0_res else None)
                )
        else:
            entry["passive_pool_registry_match"] = None
            entry["passive_pool_onchain"] = None

        out["pairs"][sym] = entry

    out["cu_consumed_total"] = rpc.cu_consumed
    out["rpc_calls_total"] = rpc.n_calls

    out_path = ARTIFACT_DIR / "PROPAMM_INVENTORY.json"
    out_path.write_text(json.dumps(out, indent=2))
    print(f"WROTE {out_path} cu={rpc.cu_consumed} calls={rpc.n_calls}")


if __name__ == "__main__":
    main()
