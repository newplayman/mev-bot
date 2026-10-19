import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

FZ = 92414432

# Candidates to probe:
# Real WETH address observed in receipts: 0x0bd7d308f8e1639fab988df18a8011f41eacad73
WETH_CANDIDATE = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

# Common MetaMorpho / Pendle / ERC4626 known addresses or factories from documentation
# Let's check WETH
def probe_weth():
    print(f"--- Probing WETH Candidate {WETH_CANDIDATE} ---")
    name = d_rpc.ecs(WETH_CANDIDATE, "0x06fdde03", FZ)
    sym = d_rpc.ecs(WETH_CANDIDATE, "0x95d89b41", FZ)
    dec = d_rpc.ecs(WETH_CANDIDATE, "0x313ce567", FZ)
    tot = d_rpc.ecs(WETH_CANDIDATE, "0x18160ddd", FZ)
    code = d_rpc.call("eth_getCode", [WETH_CANDIDATE, hex(FZ)])
    
    # Check deposit() and withdraw(uint256)
    # keccak256("deposit()") = 0xd0e30db0
    # keccak256("withdraw(uint256)") = 0x2e1a7d4d
    has_deposit = "d0e30db0" in code
    has_withdraw = "2e1a7d4d" in code
    
    dec_val = int(dec, 16) if dec and len(dec) > 2 else None
    tot_val = int(tot, 16) if tot and len(tot) > 2 else None
    
    res = {
        "address": WETH_CANDIDATE,
        "name_raw": name,
        "symbol_raw": sym,
        "decimals": dec_val,
        "totalSupply": tot_val,
        "code_bytes": (len(code) - 2) // 2,
        "has_deposit": has_deposit,
        "has_withdraw": has_withdraw
    }
    print("WETH info:", json.dumps(res, indent=2))
    return res

def probe_pendle_and_metamorpho():
    print("\n--- Probing Pendle & MetaMorpho Factories on RH Chain ---")
    # Known canonical Pendle factory addresses on L2s (Arbitrum etc.):
    # router: 0x00000000005BBB0EF59571E58418F9a4357b68A0
    # PendleMarketFactoryV3: 0x166F53106B33220Fe397faee7c35FBFEE7055745
    # MetaMorpho factory: 0xA9c3D3a366466Fa809d1Ae982Fb2c46E5fC41101
    candidates = [
        ("PendleRouter", "0x00000000005BBB0EF59571E58418F9a4357b68A0"),
        ("PendleMarketFactory", "0x166F53106B33220Fe397faee7c35FBFEE7055745"),
        ("MetaMorphoFactory", "0xA9c3D3a366466Fa809d1Ae982Fb2c46E5fC41101"),
        ("MetaMorphoV1", "0x38989bBAebE83233749f7b140685C83489839446")
    ]
    results = {}
    for name, addr in candidates:
        code = d_rpc.call("eth_getCode", [addr, hex(FZ)], f"probe_{name}")
        c_len = (len(code) - 2) // 2
        results[name] = {"address": addr, "code_len": c_len, "deployed": (c_len > 0)}
        print(f"  {name} ({addr}): code_len={c_len}, deployed={c_len > 0}")
    return results

def main():
    w = probe_weth()
    p = probe_pendle_and_metamorpho()
    
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "other_assets_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "freeze_block": FZ,
            "weth": w,
            "external_factories": p,
            "total_rpc_calls": d_rpc.count()
        }, f, indent=2)
    print(f"\nSaved other assets probe to {out_file}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    main()
