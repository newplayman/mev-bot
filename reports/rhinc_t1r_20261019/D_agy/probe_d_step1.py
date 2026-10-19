import json, os, sys, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

FZ = 92414432

USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf"
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87"
PAIR = "0x59F95461E68e0c77605299791E1449f175165B54"
FACTORY_V2 = "0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f"
FACTORY_V3 = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"
WETH = "0x0bd70bf311aa8075f8cd6239ba26a96f1039ad73"

def decstr(x):
    if not x or x == "0x":
        return None
    try:
        b = bytes.fromhex(x[2:])
        if len(b) >= 64:
            offset = int.from_bytes(b[0:32], "big")
            length = int.from_bytes(b[32:64], "big")
            if 64 + length <= len(b):
                return b[64:64+length].decode("utf-8", errors="replace")
        return b.rstrip(b"\0").decode("utf-8", errors="replace")
    except Exception:
        return x[:30]

def get_token_info(addr, blk=FZ):
    info = {"address": addr}
    for name, sel in [("name", "06fdde03"), ("symbol", "95d89b41"), ("decimals", "313ce567"), ("totalSupply", "18160ddd")]:
        r = d_rpc.ecs(addr, "0x" + sel, blk, f"{name}_{addr[:8]}")
        if r is None or r == "0x":
            info[name] = None
        elif name in ("decimals", "totalSupply"):
            info[name] = int(r, 16) if len(r) > 2 else None
        else:
            info[name] = decstr(r)
    return info

def extract_selectors(bytecode):
    """Scan EVM bytecode for PUSH4 <selector> EQ / PUSH4 <selector> (EVM dispatch table)"""
    if not bytecode or bytecode == "0x":
        return []
    b = bytes.fromhex(bytecode[2:])
    selectors = set()
    # Pattern: PUSH4 (0x63) xx xx xx xx
    for i in range(len(b) - 5):
        if b[i] == 0x63:
            # Check next opcodes: usually 14 (EQ), 80 (DUP1), 81 (DUP2), 10 (LT), 11 (GT)
            # Or followed closely by JUMPI (0x57)
            sel = b[i+1:i+5].hex()
            selectors.add(sel)
    return sorted(list(selectors))

def probe_4626(addr, blk=FZ):
    methods = {
        "asset": "38d52e0f",
        "totalAssets": "01e1d014",
        "convertToShares_1e18": "c6e6f592" + "0000000000000000000000000000000000000000000000000de0b6b3a7640000",
        "convertToAssets_1e18": "07a2d107" + "0000000000000000000000000000000000000000000000000de0b6b3a7640000",
        "maxRedeem_self": "d9057dc2" + "000000000000000000000000" + addr[2:].lower(),
        "previewRedeem_1e18": "4cdad506" + "0000000000000000000000000000000000000000000000000de0b6b3a7640000"
    }
    results = {}
    for m, data in methods.items():
        res = d_rpc.ecs(addr, "0x" + data, blk, f"4626_{m}_{addr[:8]}")
        if res and res != "0x":
            results[m] = {"status": "SUCCESS", "raw": res, "val": int(res, 16) if len(res) <= 66 else res}
        else:
            results[m] = {"status": "REVERT_OR_EMPTY"}
    return results

def check_v2_pair(factory, t0, t1, blk=FZ):
    pad0 = t0[2:].lower().rjust(64, '0')
    pad1 = t1[2:].lower().rjust(64, '0')
    data = "0xe6a43905" + pad0 + pad1 # getPair(address,address)
    res = d_rpc.ecs(factory, data, blk, "v2_getPair")
    if res and res != "0x":
        addr = "0x" + res[-40:]
        if addr != "0x0000000000000000000000000000000000000000":
            return addr
    return None

def check_v3_pool(factory, t0, t1, fee, blk=FZ):
    pad0 = t0[2:].lower().rjust(64, '0')
    pad1 = t1[2:].lower().rjust(64, '0')
    padfee = hex(fee)[2:].rjust(64, '0')
    data = "0x1698ee82" + pad0 + pad1 + padfee # getPool(address,address,uint24)
    res = d_rpc.ecs(factory, data, blk, f"v3_getPool_{fee}")
    if res and res != "0x":
        addr = "0x" + res[-40:]
        if addr != "0x0000000000000000000000000000000000000000":
            return addr
    return None

def main():
    print(f"Executing D step 1 probe on freeze_block {FZ}...")
    tokens = [
        ("USDG", USDG),
        ("WWSNET", WWSNET),
        ("WSNET", WSNET),
        ("NET", NET),
        ("STAKING", STAKING),
        ("WETH", WETH)
    ]
    report = {"freeze_block": FZ, "tokens": {}, "pools": {}, "selectors": {}, "erc4626_probes": {}}
    
    for name, addr in tokens:
        print(f"Probing {name} ({addr})...")
        t_info = get_token_info(addr)
        code = d_rpc.call("eth_getCode", [addr, hex(FZ)], f"code_{name}")
        t_info["code_len"] = (len(code) - 2) // 2
        report["tokens"][name] = t_info
        
        # Selectors
        sels = extract_selectors(code)
        report["selectors"][name] = sels
        print(f"  {name}: {t_info['name']} ({t_info['symbol']}), dec={t_info['decimals']}, supply={t_info['totalSupply']}, code_bytes={t_info['code_len']}, selectors_count={len(sels)}")
        
        # 4626 probe
        p4626 = probe_4626(addr)
        report["erc4626_probes"][name] = p4626
    
    # DEX pool probes for WWSNET and WSNET
    print("\nProbing DEX pairs / pools for WWSNET and WSNET...")
    test_counterparts = [
        ("USDG", USDG),
        ("NET", NET),
        ("WETH", WETH)
    ]
    
    for subject_name, subject_addr in [("WWSNET", WWSNET), ("WSNET", WSNET)]:
        for cp_name, cp_addr in test_counterparts:
            # V2
            v2_pair = check_v2_pair(FACTORY_V2, subject_addr, cp_addr)
            pair_key = f"{subject_name}/{cp_name}"
            report["pools"][f"V2_{pair_key}"] = v2_pair
            print(f"  V2 pair {pair_key}: {v2_pair}")
            
            # V3
            for fee in [100, 500, 3000, 10000]:
                v3_pool = check_v3_pool(FACTORY_V3, subject_addr, cp_addr, fee)
                if v3_pool:
                    report["pools"][f"V3_{pair_key}_{fee}"] = v3_pool
                    print(f"  V3 pool {pair_key} fee={fee}: {v3_pool}")
                else:
                    report["pools"][f"V3_{pair_key}_{fee}"] = None
    
    # Check NET/USDG V2 pair reserves
    reserves_raw = d_rpc.ec(PAIR, "0x0902f1ac", FZ, "pair_getReserves")
    r0 = int(reserves_raw[2:66], 16)
    r1 = int(reserves_raw[66:130], 16)
    t0 = "0x" + d_rpc.ec(PAIR, "0x0dfe1681", FZ, "token0")[-40:]
    t1 = "0x" + d_rpc.ec(PAIR, "0xd21220a7", FZ, "token1")[-40:]
    report["net_usdg_v2_pair"] = {
        "address": PAIR,
        "token0": t0,
        "token1": t1,
        "reserve0": r0,
        "reserve1": r1,
        "desc": f"token0={'USDG' if t0.lower()==USDG.lower() else 'NET'}={r0}, token1={'NET' if t1.lower()==NET.lower() else 'USDG'}={r1}"
    }
    print(f"\nNET/USDG V2 pair ({PAIR}):")
    print(f"  {report['net_usdg_v2_pair']['desc']}")
    
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step1_result.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"\nStep 1 probe saved to {out_path}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    main()
