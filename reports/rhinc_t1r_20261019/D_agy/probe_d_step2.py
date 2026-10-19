import json, os, sys, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

FZ = 92414432

USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf"
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87"
V3_POOL_WWSNET_USDG = "0x8315627976cab8bd937eb53d44d009e265d0e4dc"

def keccak256_sel(sig):
    # Using hashlib sha3 / Crypto / eth_utils
    # In python standard library: hashlib.sha3_256 is NOT keccak256.
    # But we can query RPC web3_sha3 or compute via pure python keccak
    pass

# We can query web3_sha3 or implement pure python keccak or test via RPC call
def rpc_sha3(text):
    hex_str = "0x" + text.encode("utf-8").hex()
    return d_rpc.call("web3_sha3", [hex_str])[:10]

def inspect_v3_pool():
    print(f"\n--- Inspecting Uniswap V3 Pool {V3_POOL_WWSNET_USDG} ---")
    p = V3_POOL_WWSNET_USDG
    t0 = "0x" + d_rpc.ec(p, "0x0dfe1681", FZ, "v3_t0")[-40:]
    t1 = "0x" + d_rpc.ec(p, "0xd21220a7", FZ, "v3_t1")[-40:]
    fee = int(d_rpc.ec(p, "0xddca3f43", FZ, "v3_fee"), 16)
    liq = int(d_rpc.ec(p, "0x1a686502", FZ, "v3_liq"), 16)
    slot0_raw = d_rpc.ec(p, "0x3850c7bd", FZ, "v3_slot0")
    
    # Parse slot0: sqrtPriceX96 (uint160), tick (int24), ...
    sqrtPriceX96 = int(slot0_raw[2:66], 16)
    tick_raw = int(slot0_raw[66:130], 16)
    tick = tick_raw if tick_raw < (1 << 23) else tick_raw - (1 << 24)
    if tick_raw >= (1 << 255): # if 256-bit sign-extended
        tick = tick_raw - (1 << 256)

    # Balances
    b_t0 = int(d_rpc.ec(t0, "0x70a08231" + p[2:].lower().rjust(64, '0'), FZ, "b_t0"), 16)
    b_t1 = int(d_rpc.ec(t1, "0x70a08231" + p[2:].lower().rjust(64, '0'), FZ, "b_t1"), 16)

    pool_data = {
        "address": p,
        "token0": t0,
        "token1": t1,
        "fee": fee,
        "liquidity": liq,
        "sqrtPriceX96": str(sqrtPriceX96),
        "tick": tick,
        "balance_token0": str(b_t0),
        "balance_token1": str(b_t1),
        "t0_is_USDG": (t0.lower() == USDG.lower()),
        "t1_is_WWSNET": (t1.lower() == WWSNET.lower())
    }
    print("V3 Pool status:")
    print(json.dumps(pool_data, indent=2))
    return pool_data

def inspect_wwsnet_functions():
    print("\n--- Inspecting WWSNET functions & wrapping rate ---")
    # In RhMorphoWwsNetExecutor.sol: IRhWrapped(WWSNET).unwrap(amount)
    # What is the selector for unwrap(uint256)?
    # Let's test potential selectors and probe rate
    # Let's test calling unwrap preview or rate or wsNET()
    # Is there a wsNET() or underlying() or sNET() getter on WWSNET?
    potential_getters = [
        "wsNET()", "sNET()", "net()", "underlying()", "asset()", "token()",
        "rate()", "index()", "exchangeRate()", "getRate()", "price()",
        "totalAssets()", "totalSupply()", "decimals()", "name()", "symbol()"
    ]
    matches = {}
    for g in potential_getters:
        sel = rpc_sha3(g)
        res = d_rpc.ecs(WWSNET, sel, FZ, f"wwsnet_{g}")
        if res and res != "0x":
            matches[g] = {"selector": sel, "result": res}
            print(f"  WWSNET.{g} -> {res[:66]}")
    
    # Also check unwrap / wrap function selectors
    unwrap_sel = rpc_sha3("unwrap(uint256)")
    wrap_sel = rpc_sha3("wrap(uint256)")
    matches["unwrap(uint256)"] = unwrap_sel
    matches["wrap(uint256)"] = wrap_sel
    print(f"  unwrap(uint256) sel: {unwrap_sel}")
    print(f"  wrap(uint256) sel: {wrap_sel}")
    return matches

def inspect_staking_functions():
    print("\n--- Inspecting STAKING functions ---")
    potential_getters = [
        "epoch()", "index()", "rate()", "net()", "sNet()", "wsNet()", "stakingToken()",
        "rewardToken()", "totalStaked()", "warmupPeriod()", "contractBalance()"
    ]
    matches = {}
    for g in potential_getters:
        sel = rpc_sha3(g)
        res = d_rpc.ecs(STAKING, sel, FZ, f"staking_{g}")
        if res and res != "0x":
            matches[g] = {"selector": sel, "result": res}
            print(f"  STAKING.{g} -> {res[:66]}")
    return matches

def inspect_morpho_collaterals():
    print("\n--- Probing all 11 Morpho Collateral Tokens for ERC-4626 ---")
    # From B_market_table
    collaterals = [
        "0x39dbed3a2bd333467115de45665cc57f813c4571",
        "0x6330d8c3178a418788df01a47479c0ce7ccf450b",
        "0xeea1ce1b585e58a55c1458b2b4e612d06e16f52a",
        "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec",
        "0x50a7910be9ba426f49dae2ccdff66f71085e5972",
        "0x40858070814a57fdf33a613ae84fe0a8b4a874f7",
        "0x4a0e65a3eccec6dbe60ae065f2e7bb85fae35eea",
        "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea",
        "0x5d3a1ff2b6bab83b63cd9ad0787074081a52ef34"
    ]
    collaterals = sorted(list(set(collaterals)))
    results = {}
    for c in collaterals:
        name_raw = d_rpc.ecs(c, "0x06fdde03", FZ)
        sym_raw = d_rpc.ecs(c, "0x95d89b41", FZ)
        dec_raw = d_rpc.ecs(c, "0x313ce567", FZ)
        asset_raw = d_rpc.ecs(c, "0x38d52e0f", FZ) # asset()
        tot_asset_raw = d_rpc.ecs(c, "0x01e1d014", FZ) # totalAssets()
        
        dec = int(dec_raw, 16) if dec_raw and len(dec_raw) > 2 else None
        is_4626 = bool(asset_raw and asset_raw != "0x")
        
        info = {
            "address": c,
            "decimals": dec,
            "asset_raw": asset_raw,
            "totalAssets_raw": tot_asset_raw,
            "is_erc4626": is_4626
        }
        results[c] = info
        print(f"  Collateral {c}: dec={dec}, is_4626={is_4626}, asset_res={asset_raw}")
    return results

def main():
    pool_data = inspect_v3_pool()
    wwsnet_data = inspect_wwsnet_functions()
    staking_data = inspect_staking_functions()
    morpho_coll = inspect_morpho_collaterals()
    
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step2_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "freeze_block": FZ,
            "v3_pool_wwsnet_usdg": pool_data,
            "wwsnet_probe": wwsnet_data,
            "staking_probe": staking_data,
            "morpho_collaterals_probe": morpho_coll,
            "total_rpc_calls": d_rpc.count()
        }, f, indent=2)
    print(f"\nStep 2 probe saved to {out_file}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    main()
