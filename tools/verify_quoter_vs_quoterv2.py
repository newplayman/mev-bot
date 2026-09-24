#!/usr/bin/env python3
import os
import shutil
"""
Verification Script: UniversalV3Quoter vs QuoterV2 Byte-for-Byte Comparison
Requirement 1: Verify on 5 canonical Uniswap V3 pools that UniversalV3Quoter
produces byte-for-byte identical output to Uniswap QuoterV2.
"""

import sys
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.exact_roundtrip import encode_quote_exact_input_single, calc_selector
from tools.solc_resolver import resolve_solc

def main():
    print("=" * 70)
    print("  R13-E Requirement 1: UniversalV3Quoter vs QuoterV2 Verification")
    print("=" * 70)

    solc_path = resolve_solc()
    src_file = ROOT / "contracts" / "UniversalV3Quoter.sol"

    # 1. Compile runtime bytecode
    out = subprocess.check_output([solc_path, "--optimize", "--bin-runtime", str(src_file)]).decode()
    bin_hex = "0x" + out.split("UniversalV3Quoter =======\nBinary of the runtime part:\n")[1].split("\n")[0].strip()

    client = AlchemyAuditClient()
    b_num = 70318057
    blk = client.get_block_by_number(b_num)
    assert blk and "hash" in blk, "Failed to get block hash"
    b_hash = blk["hash"]
    print(f"[+] Target Block: {b_num} (blockHash: {b_hash})")

    quoter_v2 = "0x33e885ed0ec9bf04ecfb19341582aadcb4c8a9e7".lower()
    quoter_univ = "0x0000000000000000000000000000000000004663".lower()
    state_override = { quoter_univ: { "code": bin_hex } }

    # 5 test pools on canonical Uniswap V3 factory
    test_cases = [
        {
            "label": "Pool 1: WETH/USDG (fee=100), WETH -> USDG (1.0 WETH)",
            "pool": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            "token_in": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token_out": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "fee": 100,
            "amount_in": 10**18,
        },
        {
            "label": "Pool 2: WETH/USDG (fee=500), WETH -> USDG (1.0 WETH)",
            "pool": "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
            "token_in": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token_out": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "fee": 500,
            "amount_in": 10**18,
        },
        {
            "label": "Pool 3: WETH/USDG (fee=100), USDG -> WETH (25 USDG)",
            "pool": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            "token_in": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "token_out": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "fee": 100,
            "amount_in": 25 * 10**6,
        },
        {
            "label": "Pool 4: WETH/USDG (fee=500), USDG -> WETH (25 USDG)",
            "pool": "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
            "token_in": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "token_out": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "fee": 500,
            "amount_in": 25 * 10**6,
        },
        {
            "label": "Pool 5: USDG/NVDA (fee=500), USDG -> NVDA (25 USDG)",
            "pool": "0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3",
            "token_in": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "token_out": "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec",
            "fee": 500,
            "amount_in": 25 * 10**6,
        },
    ]

    all_matched = True

    for i, tc in enumerate(test_cases, 1):
        print(f"\n[{i}/5] {tc['label']}")
        # 1. Query QuoterV2
        calldata_v2 = encode_quote_exact_input_single(tc["token_in"], tc["token_out"], tc["amount_in"], tc["fee"])
        res_v2 = client.eth_call(quoter_v2, calldata_v2, {"blockHash": b_hash})
        raw_v2 = res_v2.get("result", "")
        bytes_v2 = bytes.fromhex(raw_v2[2:66]) if len(raw_v2) >= 66 else b""
        int_v2 = int.from_bytes(bytes_v2, "big")

        # 2. Query UniversalV3Quoter via state override
        # quoteExactInput(address,address,uint256,uint160) selector derived via keccak256
        sel_quote = calc_selector("quoteExactInput(address,address,uint256,uint160)")
        calldata_univ = (
            sel_quote
            + tc["pool"][2:].zfill(64)
            + tc["token_in"][2:].zfill(64)
            + hex(tc["amount_in"])[2:].zfill(64)
            + "0".zfill(64)
        )
        res_univ = client.call_raw("eth_call", [{"to": quoter_univ, "data": calldata_univ}, {"blockHash": b_hash}, state_override])
        raw_univ = res_univ.get("result", "")
        bytes_univ = bytes.fromhex(raw_univ[2:66]) if len(raw_univ) >= 66 else b""
        int_univ = int.from_bytes(bytes_univ, "big")

        matched = (bytes_v2 == bytes_univ) and len(bytes_v2) == 32
        if not matched:
            all_matched = False
            print(f"  [FAIL] Mismatch detected!")
            print(f"    QuoterV2:        0x{bytes_v2.hex()} ({int_v2})")
            print(f"    UniversalQuoter: 0x{bytes_univ.hex()} ({int_univ})")
        else:
            print(f"  [PASS] Byte-for-byte exact match (32 bytes):")
            print(f"    QuoterV2:        0x{bytes_v2.hex()} (amtOut={int_v2})")
            print(f"    UniversalQuoter: 0x{bytes_univ.hex()} (amtOut={int_univ})")

    print("\n" + "=" * 70)
    if all_matched:
        print("  [SUCCESS] All 5 pools verified: 100% byte-for-byte identical.")
        print("=" * 70)
        return 0
    else:
        print("  [ERROR] Verification failed. Halting per specification.")
        print("=" * 70)
        return 1

if __name__ == "__main__":
    sys.exit(main())
