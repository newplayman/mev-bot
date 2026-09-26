#!/usr/bin/env python3
"""
R16-PROPAMM step 2 (refinement): try to fund the two test callers' USDG balance
via eth_call state override, to distinguish "reverts because no funds" from
"reverts because of a caller/router gate", instead of stopping at the
funds-agnostic negative control in propamm_probe.py.

Method:
1. For each of a small set of candidate storage slots, apply a state override
   to USDG setting balanceOf(test_addr) via slot `keccak256(pad(addr)+pad(slot))`,
   then call USDG.balanceOf(test_addr) WITH that same override active and check
   whether the returned balance matches what we set. This empirically finds the
   correct slot instead of assuming a layout.
2. Once (if) a slot is found, re-run swapExactIn(zeroForOne=false, amountIn=100 USDG)
   from the fake EOA and from the live RialtoRouter address, both with the
   balance override (and a generous allowance override at slot+1, the common
   adjacent-mapping convention) applied, and compare revert reasons / success.

Purely read-only (eth_call only). Writes PROPAMM_PROBE2.json.
"""
import sys
import json
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
from propamm_rpc_lite import RpcLiteClient, keccak_selector, enc_uint256, enc_bool, enc_address
from Crypto.Hash import keccak

ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
RIALTO_ROUTER = "0xc94135b63772b91d79d0a2daab2a8801f32359bd"
FAKE_EOA = "0x" + "dead" * 10

SEL_BALANCE_OF = keccak_selector("balanceOf(address)")
SEL_ALLOWANCE = keccak_selector("allowance(address,address)")
SEL_SWAP_EXACT_IN = keccak_selector("swapExactIn(bool,uint256,uint256,address,uint256)")


def mapping_slot(addr_hex: str, base_slot: int) -> str:
    """keccak256(pad32(address) . pad32(base_slot)) -- standard Solidity mapping layout."""
    addr_word = bytes.fromhex(addr_hex.lower().replace("0x", "").rjust(64, "0"))
    slot_word = bytes.fromhex(format(base_slot, "064x"))
    h = keccak.new(digest_bits=256)
    h.update(addr_word + slot_word)
    return "0x" + h.hexdigest()


def nested_mapping_slot(owner_hex: str, spender_hex: str, base_slot: int) -> str:
    """keccak256(pad32(spender) . keccak256(pad32(owner) . pad32(base_slot)))
    -- standard Solidity layout for allowance[owner][spender] (outer key = owner first)."""
    inner = mapping_slot(owner_hex, base_slot)  # keccak(owner . base_slot) as hex string
    inner_bytes = bytes.fromhex(inner[2:])
    spender_word = bytes.fromhex(spender_hex.lower().replace("0x", "").rjust(64, "0"))
    h = keccak.new(digest_bits=256)
    h.update(spender_word + inner_bytes)
    return "0x" + h.hexdigest()


def find_allowance_slot(rpc, token, owner, spender, want_amount_raw):
    candidates = [0, 1, 2, 3, 4, 5, 6, 9, 51]
    data = SEL_ALLOWANCE + enc_address(owner) + enc_address(spender)
    for base in candidates:
        slot = nested_mapping_slot(owner, spender, base)
        override = {token: {"stateDiff": {slot: "0x" + format(want_amount_raw, "064x")}}}
        result, err = rpc.call("eth_call", [{"to": token, "data": data}, "latest", override],
                                params_summary=f"allowance probe base_slot={base}")
        if err:
            continue
        got = int(result, 16) if result else 0
        if got == want_amount_raw:
            return base, slot
    return None, None


def find_balance_slot(rpc, token, test_addr, want_amount_raw):
    """Brute-force a small set of common OZ/ERC20 balance-mapping base slots."""
    candidates = [0, 1, 2, 3, 4, 5, 6, 9, 51]
    data = SEL_BALANCE_OF + enc_address(test_addr)
    for base in candidates:
        slot = mapping_slot(test_addr, base)
        override = {token: {"stateDiff": {slot: "0x" + format(want_amount_raw, "064x")}}}
        result, err = rpc.call("eth_call", [{"to": token, "data": data}, "latest", override],
                                params_summary=f"balanceOf probe base_slot={base}")
        if err:
            continue
        got = int(result, 16) if result else 0
        if got == want_amount_raw:
            return base, slot
    return None, None


def main():
    rpc = RpcLiteClient(min_interval_sec=0.6, cu_hard_cap=int(sys.argv[1]) if len(sys.argv) > 1 else 10000)
    report = {"schema_version": "r16-propamm-probe2/1.0",
              "generated_at_utc": datetime.now(timezone.utc).isoformat()}

    want = 10_000 * 10**6  # 10,000 USDG (6 decimals)
    base_eoa, slot_eoa = find_balance_slot(rpc, USDG, FAKE_EOA, want)
    base_router, slot_router = find_balance_slot(rpc, USDG, RIALTO_ROUTER, want)
    report["usdg_balance_slot_found"] = {
        "fake_eoa": {"base_slot": base_eoa, "computed_slot": slot_eoa},
        "rialto_router": {"base_slot": base_router, "computed_slot": slot_router},
    }

    want_allow = 10_000 * 10**6
    # Discover the allowance-mapping base slot once using an arbitrary spender probe
    # address; the base slot number is a token-contract property, independent of
    # which spender we later compute the real per-pool slot for.
    allow_base_eoa, _ = find_allowance_slot(rpc, USDG, FAKE_EOA, RIALTO_ROUTER, want_allow)
    allow_base_router, _ = find_allowance_slot(rpc, USDG, RIALTO_ROUTER, FAKE_EOA, want_allow)
    report["usdg_allowance_base_slot_found"] = {
        "fake_eoa_as_owner": allow_base_eoa,
        "rialto_router_as_owner": allow_base_router,
    }

    pairs = json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else {}
    probe = json.loads((ARTIFACT_DIR / "PROPAMM_PROBE.json").read_text())
    propamm_pools = probe["propamm_pools"]

    results = {}
    amt = 100 * 10**6  # 100 USDG
    for sym, info in propamm_pools.items():
        pool = info["pool_address"]
        entry = {"pool_address": pool}
        for label, addr, base, slot in (
            ("from_fake_eoa", FAKE_EOA, base_eoa, slot_eoa),
            ("from_rialto_router", RIALTO_ROUTER, base_router, slot_router),
        ):
            data = (SEL_SWAP_EXACT_IN
                    + enc_bool(False)          # zeroForOne=false: selling token1 = USDG
                    + enc_uint256(amt)
                    + enc_uint256(0)
                    + enc_address(addr)
                    + enc_uint256(9_999_999_999))
            tx = {"to": pool, "data": data, "from": addr}
            allow_base = allow_base_eoa if label == "from_fake_eoa" else allow_base_router
            state_diff = {}
            if slot is not None:
                state_diff[slot] = "0x" + format(want, "064x")
            if allow_base is not None:
                allow_slot = nested_mapping_slot(addr, pool, allow_base)
                state_diff[allow_slot] = "0x" + format(want_allow, "064x")
            override = {USDG: {"stateDiff": state_diff}} if state_diff else None
            if override:
                result, err = rpc.call("eth_call", [tx, "latest", override],
                                        params_summary=f"swapExactIn funded+approved {sym} {label}")
            else:
                result, err = rpc.call("eth_call", [tx, "latest"],
                                        params_summary=f"swapExactIn unfunded(no slot found) {sym} {label}")
            entry[label] = {"from": addr, "funded": slot is not None,
                             "approved": allow_base is not None, "result": result, "error": err}
        entry["revert_reason_identical"] = (
            (entry["from_fake_eoa"].get("error") or {}).get("data")
            == (entry["from_rialto_router"].get("error") or {}).get("data")
        )
        entry["fake_eoa_succeeded"] = entry["from_fake_eoa"]["error"] is None
        entry["router_succeeded"] = entry["from_rialto_router"]["error"] is None
        results[sym] = entry

    report["funded_fillability_simulation"] = results
    report["cu_consumed_total"] = rpc.cu_consumed
    report["rpc_calls_total"] = rpc.n_calls

    out_path = ARTIFACT_DIR / "PROPAMM_PROBE2.json"
    out_path.write_text(json.dumps(report, indent=2))
    print(f"WROTE {out_path} cu_consumed={rpc.cu_consumed} calls={rpc.n_calls}")


if __name__ == "__main__":
    main()
