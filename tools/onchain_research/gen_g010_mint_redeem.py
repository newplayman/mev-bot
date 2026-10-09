#!/usr/bin/env python3
"""G-010: Measurement of On-Chain Mint/Redeem / ERC-4626 / PSM Quotes vs DEX Prices.

Strictly read-only; adheres to <= 2.0 rps hard cap via shared SQLite EndpointPacer.
Compares same-chain, same-block observations using Multicall3 on Ethereum Mainnet.
"""

import argparse
import datetime
import decimal
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal

# Ensure higher precision for 18-decimal comparisons
decimal.getcontext().prec = 60

# Import shared rate pacer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gen_rh_rpc_pool import EndpointPacer

RPC_ENDPOINT = "https://eth.drpc.org"
PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"
DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g010"
RAW_DIR = os.path.join(DATA_DIR, "raw")
REPAIR1_DIR = os.path.join(DATA_DIR, "repair1")
REPAIR2_DIR = os.path.join(DATA_DIR, "repair2")

MULTICALL3 = "0xca11bde05977b3631167028862be2a173976ca11"

# Contract inventory
SDAI_ADDR = "0x83F20F44975D03b1b09e64809B757c47f942BEeA"
PSM_USDC_ADDR = "0x89B78CfA322F6C5dE0aBcEecab66Aee45393cC5A"
VAT_ADDR = "0x35D1b3F3D7966A1DFe207aa4514C12a259A0492B"
USDC_ADDR = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
DAI_ADDR = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
WETH_ADDR = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
PSM_GEMJOIN = "0x0A59649758aa4d66E25f08Dd01271e891fe52199"
UNI_DAI_USDC = "0x5777d92f208679DB4b9778590Fa3CAB3aC9e2168"
WSTETH_ADDR = "0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0"
UNI_WSTETH_WETH = "0x109830a1AAaD605BbF02a9dFA7B0B92EC2FB7dAa"
CURVE_STETH_ETH = "0xDC24316b9AE028F1497c275EB9192a3Ea0f67022"
LIDO_WITHDRAWAL_QUEUE = "0x889edc2edab5f40e902b864ad4d7ade8e412f9b1"
QUOTER_V1 = "0xb27308f9F90D607463bb33eA1BeBb41C27CE5AB6"

PSM_ILK_HEX = "50534d2d555344432d4100000000000000000000000000000000000000000000"
PSM_PADDED = PSM_USDC_ADDR[2:].lower().rjust(64, "0")


def make_quoter_calldata(token_in, token_out, fee, amount_in):
    return (
        "0xf7729d43"
        + token_in[2:].lower().rjust(64, "0")
        + token_out[2:].lower().rjust(64, "0")
        + hex(fee)[2:].rjust(64, "0")
        + hex(amount_in)[2:].rjust(64, "0")
        + "0".rjust(64, "0")
    )


def make_curve_get_dy_calldata(i, j, dx):
    return (
        "0x5e0d443f"
        + hex(i)[2:].rjust(64, "0")
        + hex(j)[2:].rjust(64, "0")
        + hex(dx)[2:].rjust(64, "0")
    )


# Call specs: (target, allowFailure, calldata_hex, name, decode_sig)
CALL_SPECS = [
    # 0: sDAI previewRedeem(1e18)
    (SDAI_ADDR, True, "0x4cdad5060000000000000000000000000000000000000000000000000de0b6b3a7640000", "sdai_preview_redeem_1e18", "uint256"),
    # 1: sDAI convertToAssets(1e18)
    (SDAI_ADDR, True, "0x07a2d13a0000000000000000000000000000000000000000000000000de0b6b3a7640000", "sdai_convert_to_assets_1e18", "uint256"),
    # 2: sDAI previewDeposit(1e18)
    (SDAI_ADDR, True, "0xef8b30f70000000000000000000000000000000000000000000000000de0b6b3a7640000", "sdai_preview_deposit_1e18", "uint256"),
    # 3: PSM tin()
    (PSM_USDC_ADDR, True, "0x568d4b6f", "psm_tin", "uint256"),
    # 4: PSM tout()
    (PSM_USDC_ADDR, True, "0xfae036d5", "psm_tout", "uint256"),
    # 5: USDC balanceOf(gemJoin)
    (USDC_ADDR, True, "0x70a082310000000000000000000000000a59649758aa4d66e25f08dd01271e891fe52199", "psm_usdc_reserves", "uint256"),
    # 6: Vat ilks(PSM-USDC-A)
    (VAT_ADDR, True, "0xd9638d3650534d2d555344432d4100000000000000000000000000000000000000000000", "vat_psm_ilk", "(uint256,uint256,uint256,uint256,uint256)"),
    # 7: Vat urns(PSM-USDC-A, PSM)
    (VAT_ADDR, True, "0x2424be5c" + PSM_ILK_HEX + PSM_PADDED, "vat_psm_urn", "(uint256,uint256)"),
    # 8: Vat dai(PSM)
    (VAT_ADDR, True, "0x6c25b346" + PSM_PADDED, "vat_psm_dai", "uint256"),
    # 9: Uniswap V3 DAI/USDC slot0()
    (UNI_DAI_USDC, True, "0x3850c7bd", "uni_dai_usdc_slot0", "(uint160,int24,uint16,uint16,uint16,uint8,bool)"),
    # 10: Uniswap V3 DAI/USDC liquidity()
    (UNI_DAI_USDC, True, "0x1a686502", "uni_dai_usdc_liquidity", "uint128"),
    # 11: Quoter DAI -> USDC 1 DAI
    (QUOTER_V1, True, make_quoter_calldata(DAI_ADDR, USDC_ADDR, 100, 1 * 10**18), "quoter_dai_usdc_1", "uint256"),
    # 12: Quoter DAI -> USDC 10 DAI
    (QUOTER_V1, True, make_quoter_calldata(DAI_ADDR, USDC_ADDR, 100, 10 * 10**18), "quoter_dai_usdc_10", "uint256"),
    # 13: Quoter DAI -> USDC 100 DAI
    (QUOTER_V1, True, make_quoter_calldata(DAI_ADDR, USDC_ADDR, 100, 100 * 10**18), "quoter_dai_usdc_100", "uint256"),
    # 14: Quoter DAI -> USDC 10,000 DAI
    (QUOTER_V1, True, make_quoter_calldata(DAI_ADDR, USDC_ADDR, 100, 10000 * 10**18), "quoter_dai_usdc_10k", "uint256"),
    # 15: wstETH stEthPerToken()
    (WSTETH_ADDR, True, "0x035faf82", "wsteth_steth_per_token", "uint256"),
    # 16: wstETH tokensPerStEth()
    (WSTETH_ADDR, True, "0x9576a0c8", "wsteth_tokens_per_steth", "uint256"),
    # 17: Uniswap V3 wstETH/WETH slot0()
    (UNI_WSTETH_WETH, True, "0x3850c7bd", "uni_wsteth_weth_slot0", "(uint160,int24,uint16,uint16,uint16,uint8,bool)"),
    # 18: Uniswap V3 wstETH/WETH liquidity()
    (UNI_WSTETH_WETH, True, "0x1a686502", "uni_wsteth_weth_liquidity", "uint128"),
    # 19: Quoter wstETH -> WETH 1 wstETH
    (QUOTER_V1, True, make_quoter_calldata(WSTETH_ADDR, WETH_ADDR, 100, 1 * 10**18), "quoter_wsteth_weth_1", "uint256"),
    # 20: Quoter wstETH -> WETH 10 wstETH
    (QUOTER_V1, True, make_quoter_calldata(WSTETH_ADDR, WETH_ADDR, 100, 10 * 10**18), "quoter_wsteth_weth_10", "uint256"),
    # 21: Quoter wstETH -> WETH 100 wstETH
    (QUOTER_V1, True, make_quoter_calldata(WSTETH_ADDR, WETH_ADDR, 100, 100 * 10**18), "quoter_wsteth_weth_100", "uint256"),
    # 22: Curve stETH -> ETH 1 stETH
    (CURVE_STETH_ETH, True, make_curve_get_dy_calldata(1, 0, 1 * 10**18), "curve_steth_to_eth_1", "uint256"),
    # 23: Curve stETH -> ETH 10 stETH
    (CURVE_STETH_ETH, True, make_curve_get_dy_calldata(1, 0, 10 * 10**18), "curve_steth_to_eth_10", "uint256"),
    # 24: Curve stETH -> ETH 100 stETH
    (CURVE_STETH_ETH, True, make_curve_get_dy_calldata(1, 0, 100 * 10**18), "curve_steth_to_eth_100", "uint256"),
    # 25: Curve ETH balance (0)
    (CURVE_STETH_ETH, True, "0x4903b0d10000000000000000000000000000000000000000000000000000000000000000", "curve_eth_balance", "uint256"),
    # 26: Curve stETH balance (1)
    (CURVE_STETH_ETH, True, "0x4903b0d10000000000000000000000000000000000000000000000000000000000000001", "curve_steth_balance", "uint256"),
    # 27: Lido WithdrawalQueue isPaused()
    (LIDO_WITHDRAWAL_QUEUE, True, "0xb187bd26", "lido_queue_is_paused", "bool"),
]


def encode_aggregate3(specs):
    n = len(specs)
    parts = [(32).to_bytes(32, "big"), n.to_bytes(32, "big")]
    elem_heads = []
    elem_bodies = []
    cur_offset = n * 32
    for target, allow_failure, cdata_hex, _, _ in specs:
        target_b = bytes.fromhex(target[2:]).rjust(32, b"\x00")
        fail_b = (1 if allow_failure else 0).to_bytes(32, "big")
        cdata = bytes.fromhex(cdata_hex[2:])
        bytes_offset = (3 * 32).to_bytes(32, "big")
        bytes_len = len(cdata).to_bytes(32, "big")
        pad = (32 - (len(cdata) % 32)) % 32
        padded_cdata = cdata + (b"\x00" * pad if pad else b"")
        body = target_b + fail_b + bytes_offset + bytes_len + padded_cdata
        elem_bodies.append(body)
        elem_heads.append(cur_offset.to_bytes(32, "big"))
        cur_offset += len(body)
    calldata = bytes.fromhex("82ad56cb") + b"".join(parts) + b"".join(elem_heads) + b"".join(elem_bodies)
    return "0x" + calldata.hex()


def rpc_call(method, params, pacer=None, max_retries=3):
    alias = "eth_drpc"
    req_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for attempt in range(max_retries):
        if pacer:
            pacer.wait_and_mark(alias, target_rps=2.0)
        req = urllib.request.Request(
            RPC_ENDPOINT,
            data=req_body,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 mev-research-g010/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
                if "error" in data:
                    raise RuntimeError(f"RPC error: {data['error']}")
                return data["result"], req_body, data
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < max_retries - 1:
                backoff_s = (attempt + 1) * 3.0
                time.sleep(backoff_s)
                continue
            raise
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(2.0)
                continue
            raise
    raise RuntimeError("Failed after retries")


def decode_results_via_cast(raw_multicall_hex, specs):
    cmd = ["cast", "abi-decode", "aggregate3((address,bool,bytes)[])((bool,bytes)[])", raw_multicall_hex]
    res = subprocess.check_output(cmd).decode().strip()
    items = []
    text = res.strip("[]")
    parts = text.split("), (")
    for idx, p in enumerate(parts):
        p_clean = p.strip("() ")
        chunks = p_clean.split(", ")
        success = (chunks[0].lower() == "true")
        hex_data = chunks[1] if len(chunks) > 1 else "0x"
        spec = specs[idx]
        name = spec[3]
        sig = spec[4]
        decoded_val = None
        if success and hex_data != "0x":
            try:
                dec_cmd = ["cast", "abi-decode", f"f()({sig})", hex_data]
                dec_out = subprocess.check_output(dec_cmd).decode().strip()
                decoded_val = dec_out
            except Exception as e:
                decoded_val = f"DECODE_ERR: {str(e)}"
        items.append({
            "name": name,
            "target": spec[0],
            "success": success,
            "raw_hex": hex_data,
            "decoded": decoded_val,
            "type": sig,
        })
    return items


def clean_val(raw_val):
    if raw_val is None:
        return None
    s = str(raw_val).strip()
    if not s:
        return None
    return s.split()[0]


def sample_block(block_number, pacer, calldata_hex):
    tag = hex(block_number)
    # 1. Fetch block header for timestamp
    header_res, h_req, h_data = rpc_call("eth_getBlockByNumber", [tag, False], pacer=pacer)
    block_ts = int(header_res["timestamp"], 16)
    block_utc = datetime.datetime.fromtimestamp(block_ts, datetime.timezone.utc).isoformat()
    block_hash = header_res["hash"]

    # 2. Call Multicall3 aggregate3
    mc_res, mc_req, mc_data = rpc_call("eth_call", [{"to": MULTICALL3, "data": calldata_hex}, tag], pacer=pacer)
    items = decode_results_via_cast(mc_res, CALL_SPECS)

    # 3. Parse specific values for analysis
    parsed = {}
    for it in items:
        parsed[it["name"]] = it

    # sDAI (ERC-4626)
    sdai_preview_redeem = int(clean_val(parsed.get("sdai_preview_redeem_1e18", {}).get("decoded"))) if parsed.get("sdai_preview_redeem_1e18", {}).get("success") else None
    sdai_convert = int(clean_val(parsed.get("sdai_convert_to_assets_1e18", {}).get("decoded"))) if parsed.get("sdai_convert_to_assets_1e18", {}).get("success") else None
    sdai_preview_deposit = int(clean_val(parsed.get("sdai_preview_deposit_1e18", {}).get("decoded"))) if parsed.get("sdai_preview_deposit_1e18", {}).get("success") else None
    sdai_preview_vs_convert_diff_wei = (sdai_convert - sdai_preview_redeem) if (sdai_convert is not None and sdai_preview_redeem is not None) else None

    # Maker PSM-USDC-A
    psm_tin = int(clean_val(parsed.get("psm_tin", {}).get("decoded"))) if parsed.get("psm_tin", {}).get("success") else None
    psm_tout = int(clean_val(parsed.get("psm_tout", {}).get("decoded"))) if parsed.get("psm_tout", {}).get("success") else None
    psm_usdc_res = int(clean_val(parsed.get("psm_usdc_reserves", {}).get("decoded"))) if parsed.get("psm_usdc_reserves", {}).get("success") else None
    gemjoin_usdc_balance = (Decimal(psm_usdc_res) / Decimal(10**6)) if psm_usdc_res is not None else None

    # Vat ilks(PSM-USDC-A): (Art, rate, spot, line, dust)
    vat_ilk_parts = parsed.get("vat_psm_ilk", {}).get("decoded", "").strip("() ").split(", ") if parsed.get("vat_psm_ilk", {}).get("success") else []
    psm_art = int(clean_val(vat_ilk_parts[0])) if len(vat_ilk_parts) >= 1 else None
    psm_rate = int(clean_val(vat_ilk_parts[1])) if len(vat_ilk_parts) >= 2 else None
    psm_line = int(clean_val(vat_ilk_parts[3])) if len(vat_ilk_parts) >= 4 else None

    # Vat urns(PSM-USDC-A, PSM): (ink, art)
    urn_parts = parsed.get("vat_psm_urn", {}).get("decoded", "").strip("() ").split(", ") if parsed.get("vat_psm_urn", {}).get("success") else []
    vat_urn_ink = int(clean_val(urn_parts[0])) if len(urn_parts) >= 1 and clean_val(urn_parts[0]) is not None else None
    vat_urn_art = int(clean_val(urn_parts[1])) if len(urn_parts) >= 2 and clean_val(urn_parts[1]) is not None else None
    vat_psm_dai = int(clean_val(parsed.get("vat_psm_dai", {}).get("decoded"))) if parsed.get("vat_psm_dai", {}).get("success") else None

    # Uniswap DAI/USDC slot0 & liquidity
    uni_dai_usdc_parts = parsed.get("uni_dai_usdc_slot0", {}).get("decoded", "").strip("() ").split(", ") if parsed.get("uni_dai_usdc_slot0", {}).get("success") else []
    uni_dai_usdc_sqrt = int(clean_val(uni_dai_usdc_parts[0])) if len(uni_dai_usdc_parts) >= 1 else None
    uni_dai_usdc_price = str((Decimal(uni_dai_usdc_sqrt) / (Decimal(2) ** 96)) ** 2 * Decimal(10 ** 12)) if uni_dai_usdc_sqrt else None
    uni_dai_usdc_liq = int(clean_val(parsed.get("uni_dai_usdc_liquidity", {}).get("decoded"))) if parsed.get("uni_dai_usdc_liquidity", {}).get("success") else None

    # Quoter DAI -> USDC amounts (1, 10, 100, 10,000)
    quoter_dai_1_raw = int(clean_val(parsed.get("quoter_dai_usdc_1", {}).get("decoded"))) if parsed.get("quoter_dai_usdc_1", {}).get("success") else None
    quoter_dai_10_raw = int(clean_val(parsed.get("quoter_dai_usdc_10", {}).get("decoded"))) if parsed.get("quoter_dai_usdc_10", {}).get("success") else None
    quoter_dai_100_raw = int(clean_val(parsed.get("quoter_dai_usdc_100", {}).get("decoded"))) if parsed.get("quoter_dai_usdc_100", {}).get("success") else None
    quoter_dai_10k_raw = int(clean_val(parsed.get("quoter_dai_usdc_10k", {}).get("decoded"))) if parsed.get("quoter_dai_usdc_10k", {}).get("success") else None

    # wstETH rates
    wsteth_per_steth = int(clean_val(parsed.get("wsteth_steth_per_token", {}).get("decoded"))) if parsed.get("wsteth_steth_per_token", {}).get("success") else None
    tokens_per_steth = int(clean_val(parsed.get("wsteth_tokens_per_steth", {}).get("decoded"))) if parsed.get("wsteth_tokens_per_steth", {}).get("success") else None

    # Uniswap wstETH/WETH slot0 & liquidity
    uni_wsteth_parts = parsed.get("uni_wsteth_weth_slot0", {}).get("decoded", "").strip("() ").split(", ") if parsed.get("uni_wsteth_weth_slot0", {}).get("success") else []
    uni_wsteth_sqrt = int(clean_val(uni_wsteth_parts[0])) if len(uni_wsteth_parts) >= 1 else None
    uni_wsteth_price = str((Decimal(uni_wsteth_sqrt) / (Decimal(2) ** 96)) ** 2) if uni_wsteth_sqrt else None
    uni_wsteth_liq = int(clean_val(parsed.get("uni_wsteth_weth_liquidity", {}).get("decoded"))) if parsed.get("uni_wsteth_weth_liquidity", {}).get("success") else None

    # Quoter wstETH -> WETH amounts (1, 10, 100)
    quoter_wsteth_1_raw = int(clean_val(parsed.get("quoter_wsteth_weth_1", {}).get("decoded"))) if parsed.get("quoter_wsteth_weth_1", {}).get("success") else None
    quoter_wsteth_10_raw = int(clean_val(parsed.get("quoter_wsteth_weth_10", {}).get("decoded"))) if parsed.get("quoter_wsteth_weth_10", {}).get("success") else None
    quoter_wsteth_100_raw = int(clean_val(parsed.get("quoter_wsteth_weth_100", {}).get("decoded"))) if parsed.get("quoter_wsteth_weth_100", {}).get("success") else None

    # Curve stETH -> ETH (1, 10, 100 stETH)
    curve_steth_1_raw = int(clean_val(parsed.get("curve_steth_to_eth_1", {}).get("decoded"))) if parsed.get("curve_steth_to_eth_1", {}).get("success") else None
    curve_steth_10_raw = int(clean_val(parsed.get("curve_steth_to_eth_10", {}).get("decoded"))) if parsed.get("curve_steth_to_eth_10", {}).get("success") else None
    curve_steth_100_raw = int(clean_val(parsed.get("curve_steth_to_eth_100", {}).get("decoded"))) if parsed.get("curve_steth_to_eth_100", {}).get("success") else None
    curve_eth_bal = int(clean_val(parsed.get("curve_eth_balance", {}).get("decoded"))) if parsed.get("curve_eth_balance", {}).get("success") else None
    curve_steth_bal = int(clean_val(parsed.get("curve_steth_balance", {}).get("decoded"))) if parsed.get("curve_steth_balance", {}).get("success") else None

    # Lido Queue
    queue_paused = (clean_val(parsed.get("lido_queue_is_paused", {}).get("decoded")).lower() == "true") if parsed.get("lido_queue_is_paused", {}).get("success") else None

    # Deviations
    psm_dex_dev_bps = None
    if uni_dai_usdc_price:
        dex_p = Decimal(uni_dai_usdc_price)
        psm_dex_dev_bps = str((dex_p - Decimal("1.0")) * Decimal(10000))

    wsteth_dev_bps = None
    if wsteth_per_steth and uni_wsteth_price:
        off_p = Decimal(wsteth_per_steth) / Decimal(10 ** 18)
        dex_p = Decimal(uni_wsteth_price)
        wsteth_dev_bps = str((dex_p - off_p) / off_p * Decimal(10000))

    curve_steth_dev_bps = None
    if curve_steth_1_raw:
        curve_p = Decimal(curve_steth_1_raw) / Decimal(10 ** 18)
        curve_steth_dev_bps = str((curve_p - Decimal("1.0")) * Decimal(10000))

    return {
        "block_number": block_number,
        "block_hash": block_hash,
        "block_timestamp": block_ts,
        "block_utc": block_utc,
        "scope": {
            "chain_id": 1,
            "chain_name": "Ethereum Mainnet",
            "coverage": "Interval-censored single-pool sampling across measured blocks; other chains/protocols UNENUMERATED / UNKNOWN",
        },
        "metrics": {
            "sdai": {
                "preview_redeem_raw": sdai_preview_redeem,
                "convert_to_assets_raw": sdai_convert,
                "preview_deposit_raw": sdai_preview_deposit,
                "preview_vs_convert_diff_wei": sdai_preview_vs_convert_diff_wei,
                "official_rate_dai_per_sdai": str(Decimal(sdai_preview_redeem) / Decimal(10**18)) if sdai_preview_redeem else None,
                "dex_price_series": "EXCLUDED (no measured DEX series in this test; excluded from DEX deviation claims)",
            },
            "psm_usdc": {
                "tin_raw": psm_tin,
                "tout_raw": psm_tout,
                "gemjoin_usdc_raw": psm_usdc_res,
                "gemjoin_usdc_custody_balance": str(gemjoin_usdc_balance) if gemjoin_usdc_balance is not None else None,
                "vat_psm_dai_rad": vat_psm_dai,
                "vat_psm_urn_ink_wad": vat_urn_ink,
                "vat_psm_urn_art_wad": vat_urn_art,
                "debt_ceiling_line_raw": psm_line,
                "current_art_raw": psm_art,
                "vat_rate_raw": psm_rate,
                "is_mint_executable": None,
                "executable_mint_quote_depth": "UNKNOWN",
                "mint_failure_reason": "UNKNOWN until a same-block Vat.frob proof is attached",
                "is_redeem_executable": None,
                "executable_redeem_quote_depth": "UNKNOWN",
                "redeem_failure_reason": "UNKNOWN until a same-block Vat.frob proof is attached",
                "custody_vs_depth_distinction": "GemJoin USDC balance is external token custody; it is not a PSM executable quote.",
                "prerequisites_and_gates": "Mint requires USDC approval to GemJoin and line>0 gate; Redeem requires DAI approval to PSM (transferFrom) and non-empty PSM urn debt/collateral to repay.",
                "dex_marginal_price_usdc_per_dai": uni_dai_usdc_price,
                "dex_active_tick_liquidity": uni_dai_usdc_liq,
                "target_quoter_quotes": {
                    "1_dai": {
                        "amount_in_raw": 1 * 10**18,
                        "amount_out_raw": quoter_dai_1_raw,
                        "amount_out_usdc": str(Decimal(quoter_dai_1_raw) / Decimal(10**6)) if quoter_dai_1_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_dai_1_raw) / Decimal(10**6)) if quoter_dai_1_raw else "UNKNOWN",
                    },
                    "10_dai": {
                        "amount_in_raw": 10 * 10**18,
                        "amount_out_raw": quoter_dai_10_raw,
                        "amount_out_usdc": str(Decimal(quoter_dai_10_raw) / Decimal(10**6)) if quoter_dai_10_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_dai_10_raw) / Decimal(10**7)) if quoter_dai_10_raw else "UNKNOWN",
                    },
                    "100_dai": {
                        "amount_in_raw": 100 * 10**18,
                        "amount_out_raw": quoter_dai_100_raw,
                        "amount_out_usdc": str(Decimal(quoter_dai_100_raw) / Decimal(10**6)) if quoter_dai_100_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_dai_100_raw) / Decimal(10**8)) if quoter_dai_100_raw else "UNKNOWN",
                    },
                    "10000_dai": {
                        "amount_in_raw": 10000 * 10**18,
                        "amount_out_raw": quoter_dai_10k_raw,
                        "amount_out_usdc": str(Decimal(quoter_dai_10k_raw) / Decimal(10**6)) if quoter_dai_10k_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_dai_10k_raw) / Decimal(10**10)) if quoter_dai_10k_raw else "UNKNOWN",
                    },
                },
                "v3_depth_beyond_tested_sizes": "UNKNOWN (beyond single active tick without multi-tick simulation)",
                "deviation_from_par_bps": psm_dex_dev_bps,
            },
            "wsteth": {
                "official_steth_per_wsteth": str(Decimal(wsteth_per_steth) / Decimal(10**18)) if wsteth_per_steth else None,
                "tokens_per_steth": str(Decimal(tokens_per_steth) / Decimal(10**18)) if tokens_per_steth else None,
                "dex_marginal_price_weth_per_wsteth": uni_wsteth_price,
                "dex_active_tick_liquidity": uni_wsteth_liq,
                "target_quoter_quotes": {
                    "1_wsteth": {
                        "amount_in_raw": 1 * 10**18,
                        "amount_out_raw": quoter_wsteth_1_raw,
                        "amount_out_weth": str(Decimal(quoter_wsteth_1_raw) / Decimal(10**18)) if quoter_wsteth_1_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_wsteth_1_raw) / Decimal(10**18)) if quoter_wsteth_1_raw else "UNKNOWN",
                    },
                    "10_wsteth": {
                        "amount_in_raw": 10 * 10**18,
                        "amount_out_raw": quoter_wsteth_10_raw,
                        "amount_out_weth": str(Decimal(quoter_wsteth_10_raw) / Decimal(10**18)) if quoter_wsteth_10_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_wsteth_10_raw) / (Decimal(10) * Decimal(10**18))) if quoter_wsteth_10_raw else "UNKNOWN",
                    },
                    "100_wsteth": {
                        "amount_in_raw": 100 * 10**18,
                        "amount_out_raw": quoter_wsteth_100_raw,
                        "amount_out_weth": str(Decimal(quoter_wsteth_100_raw) / Decimal(10**18)) if quoter_wsteth_100_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(quoter_wsteth_100_raw) / (Decimal(100) * Decimal(10**18))) if quoter_wsteth_100_raw else "UNKNOWN",
                    },
                },
                "v3_depth_beyond_tested_sizes": "UNKNOWN",
                "deviation_bps": wsteth_dev_bps,
            },
            "steth": {
                "official_mint_ratio": "1.000000000000000000",
                "queue_is_paused": queue_paused,
                "queue_immediate_redeem_possible": False,
                "target_curve_quotes": {
                    "1_steth": {
                        "amount_in_raw": 1 * 10**18,
                        "amount_out_raw": curve_steth_1_raw,
                        "amount_out_eth": str(Decimal(curve_steth_1_raw) / Decimal(10**18)) if curve_steth_1_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(curve_steth_1_raw) / Decimal(10**18)) if curve_steth_1_raw else "UNKNOWN",
                    },
                    "10_steth": {
                        "amount_in_raw": 10 * 10**18,
                        "amount_out_raw": curve_steth_10_raw,
                        "amount_out_eth": str(Decimal(curve_steth_10_raw) / Decimal(10**18)) if curve_steth_10_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(curve_steth_10_raw) / (Decimal(10) * Decimal(10**18))) if curve_steth_10_raw else "UNKNOWN",
                    },
                    "100_steth": {
                        "amount_in_raw": 100 * 10**18,
                        "amount_out_raw": curve_steth_100_raw,
                        "amount_out_eth": str(Decimal(curve_steth_100_raw) / Decimal(10**18)) if curve_steth_100_raw else "UNKNOWN",
                        "effective_rate": str(Decimal(curve_steth_100_raw) / (Decimal(100) * Decimal(10**18))) if curve_steth_100_raw else "UNKNOWN",
                    },
                },
                "curve_eth_reserves": str(Decimal(curve_eth_bal) / Decimal(10**18)) if curve_eth_bal else None,
                "curve_steth_reserves": str(Decimal(curve_steth_bal) / Decimal(10**18)) if curve_steth_bal else None,
                "curve_steth_1_discount_bps": curve_steth_dev_bps,
            },
        },
        "raw_calls": items,
        "raw_rpc_exchange": {
            "header": {"res": header_res},
            "multicall": {"res": mc_res},
        },
    }


def verify_psm_call_proof(pacer, block_number):
    """Use non-mutating eth_call at the sampled block to check the two Vat gates."""
    block_tag = hex(block_number)
    # 1. Negative dart / dink test (buyGem path): frob(-1, -1)
    cdata_neg = subprocess.check_output([
        "cast", "calldata",
        "frob(bytes32,address,address,address,int256,int256)",
        "0x" + PSM_ILK_HEX, PSM_USDC_ADDR, PSM_USDC_ADDR, PSM_USDC_ADDR, "-1000000000000000000", "-1000000000000000000"
    ]).decode().strip()

    req_neg = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "eth_call",
        "params": [{"from": PSM_USDC_ADDR, "to": VAT_ADDR, "data": cdata_neg}, block_tag]
    }).encode()
    if pacer:
        pacer.wait_and_mark("eth_drpc", target_rps=2.0)
    req = urllib.request.Request(RPC_ENDPOINT, data=req_neg, headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 mev-research-g010/1.0"})
    res_neg = json.loads(urllib.request.urlopen(req).read().decode())

    # 2. Positive dart / dink test (sellGem path): frob(1, 1)
    cdata_pos = subprocess.check_output([
        "cast", "calldata",
        "frob(bytes32,address,address,address,int256,int256)",
        "0x" + PSM_ILK_HEX, PSM_USDC_ADDR, PSM_USDC_ADDR, PSM_USDC_ADDR, "1", "1"
    ]).decode().strip()

    req_pos = json.dumps({
        "jsonrpc": "2.0", "id": 2, "method": "eth_call",
        "params": [{"from": PSM_USDC_ADDR, "to": VAT_ADDR, "data": cdata_pos}, block_tag]
    }).encode()
    if pacer:
        pacer.wait_and_mark("eth_drpc", target_rps=2.0)
    req2 = urllib.request.Request(RPC_ENDPOINT, data=req_pos, headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 mev-research-g010/1.0"})
    res_pos = json.loads(urllib.request.urlopen(req2).read().decode())

    return {
        "block_number": block_number,
        "buyGem_frob_neg_result": res_neg,
        "sellGem_frob_pos_result": res_pos,
    }


def psm_execution_assessment(sample, proofs):
    """Return zero only when same-block state and expected Vat failure are proven."""
    metrics = sample.get("metrics", {}).get("psm_usdc", {})
    block_number = sample.get("block_number")
    state = {
        "line": metrics.get("debt_ceiling_line_raw"),
        "art": metrics.get("current_art_raw"),
        "ink": metrics.get("vat_psm_urn_ink_wad"),
        "urn_art": metrics.get("vat_psm_urn_art_wad"),
        "rate": metrics.get("vat_rate_raw"),
        "vat_dai": metrics.get("vat_psm_dai_rad"),
    }
    if not isinstance(state["rate"], int):
        for call in sample.get("raw_calls", []):
            if call.get("name") == "vat_psm_ilk" and call.get("success"):
                try:
                    state["rate"] = int(clean_val(call.get("decoded", "").strip("() ").split(", ")[1]))
                except (IndexError, TypeError, ValueError):
                    pass
                break
    same_block = block_number is not None and proofs.get("block_number") == block_number
    mint_error = proofs.get("sellGem_frob_pos_result", {}).get("error", {}).get("message", "")
    # This specific Vat error occurs only after Vat/live and ilk/rate checks pass.
    state_complete = all(isinstance(value, int) for value in state.values())
    proof_base_valid = (same_block and state_complete and state["rate"] > 0
                        and "Vat/ceiling-exceeded" in mint_error)
    if (proof_base_valid and state["line"] == 0 and state["art"] == 0
            and "Vat/ceiling-exceeded" in mint_error):
        mint = {"is_executable": False, "quote_depth": "0.0", "failure_reason": "Same-block Vat.frob proof reverted: Vat/ceiling-exceeded (ilk.line=0)."}
    else:
        mint = {"is_executable": None, "quote_depth": "UNKNOWN", "failure_reason": "UNKNOWN: complete state and matching same-block ceiling proof required."}

    redeem_error = proofs.get("buyGem_frob_neg_result", {}).get("error", {}).get("message", "")
    if (proof_base_valid and state["vat_dai"] == 0 and state["ink"] == 0 and state["urn_art"] == 0
            and "revert" in redeem_error.lower()):
        redeem = {"is_executable": False, "quote_depth": "0.0", "failure_reason": "Same-block Vat.frob proof reverted with empty PSM urn (ink=art=0)."}
    else:
        redeem = {"is_executable": None, "quote_depth": "UNKNOWN", "failure_reason": "UNKNOWN: complete state and matching same-block empty-urn proof required."}

    return {"mint": mint, "redeem": redeem}


def net_edge_assessment(gross_spread_bps, total_cost_bps):
    """Do not infer net profitability without a measured all-in cost."""
    if gross_spread_bps is None or total_cost_bps is None:
        return "UNKNOWN"
    return "POSITIVE" if gross_spread_bps > total_cost_bps else "NON_POSITIVE"


def main():
    parser = argparse.ArgumentParser(description="G-010 Mint/Redeem Measurement CLI")
    parser.add_argument("--sample", action="store_true", help="Run single latest block raw sample (repair2)")
    parser.add_argument("--check1", action="store_true", help="Run Check 1: Code/State PSM Failure Proofs & sDAI Semantics")
    parser.add_argument("--check2", action="store_true", help="Run Check 2: 8-Point Dataset Integrity, Multitier Quotes & Decision Gate")
    args = parser.parse_args()

    os.makedirs(RAW_DIR, exist_ok=True)
    os.makedirs(REPAIR1_DIR, exist_ok=True)
    os.makedirs(REPAIR2_DIR, exist_ok=True)
    pacer = EndpointPacer(db_path=PACING_DB, hard_cap_rps=2.0)
    calldata_hex = encode_aggregate3(CALL_SPECS)

    if args.sample:
        print("[CLI SAMPLE - REPAIR2] Querying latest head block...")
        head_hex, _, _ = rpc_call("eth_blockNumber", [], pacer=pacer)
        head_bn = int(head_hex, 16)
        print(f"[CLI SAMPLE - REPAIR2] Head block: {head_bn}")
        data = sample_block(head_bn, pacer, calldata_hex)
        proofs = verify_psm_call_proof(pacer, head_bn)
        data["raw_psm_frob_proofs"] = proofs
        psm_status = psm_execution_assessment(data, proofs)
        data["metrics"]["psm_usdc"]["is_mint_executable"] = psm_status["mint"]["is_executable"]
        data["metrics"]["psm_usdc"]["executable_mint_quote_depth"] = psm_status["mint"]["quote_depth"]
        data["metrics"]["psm_usdc"]["mint_failure_reason"] = psm_status["mint"]["failure_reason"]
        data["metrics"]["psm_usdc"]["is_redeem_executable"] = psm_status["redeem"]["is_executable"]
        data["metrics"]["psm_usdc"]["executable_redeem_quote_depth"] = psm_status["redeem"]["quote_depth"]
        data["metrics"]["psm_usdc"]["redeem_failure_reason"] = psm_status["redeem"]["failure_reason"]
        out_file = os.path.join(REPAIR2_DIR, f"sample_block_{head_bn}.json")
        latest_file = os.path.join(REPAIR2_DIR, "sample_latest.json")
        with open(out_file, "w") as f:
            json.dump(data, f, indent=2)
        with open(latest_file, "w") as f:
            json.dump(data, f, indent=2)
        print(f"[CLI SAMPLE - REPAIR2] Saved raw repair2 sample to:\n  - {out_file}\n  - {latest_file}")
        m = data["metrics"]
        print("\n--- MEASURED RESULTS (REPAIR2 LATEST BLOCK) ---")
        print(f"Block: {head_bn} | UTC: {data['block_utc']} | Hash: {data['block_hash']}")
        print(f"1. sDAI (ERC-4626):")
        print(f"   previewRedeem(1e18) = {m['sdai']['preview_redeem_raw']} | convertToAssets = {m['sdai']['convert_to_assets_raw']} (rounding diff = {m['sdai']['preview_vs_convert_diff_wei']} wei)")
        print(f"   DEX series: {m['sdai']['dex_price_series']}")
        print(f"2. Maker PSM-USDC-A:")
        print(f"   GemJoin USDC balance = {m['psm_usdc']['gemjoin_usdc_raw']} raw = {m['psm_usdc']['gemjoin_usdc_custody_balance']} USDC (EXTERNAL CUSTODY ONLY)")
        print(f"   Vat.dai(PSM) = {m['psm_usdc']['vat_psm_dai_rad']} rad | Vat.urns(PSM) = ink:{m['psm_usdc']['vat_psm_urn_ink_wad']}, art:{m['psm_usdc']['vat_psm_urn_art_wad']}")
        print(f"   Vat debt ceiling line = {m['psm_usdc']['debt_ceiling_line_raw']} | current Art = {m['psm_usdc']['current_art_raw']}")
        print(f"   Executable Mint = {m['psm_usdc']['is_mint_executable']} | depth={m['psm_usdc']['executable_mint_quote_depth']} USDC ({m['psm_usdc']['mint_failure_reason']})")
        print(f"   Executable Redeem = {m['psm_usdc']['is_redeem_executable']} | depth={m['psm_usdc']['executable_redeem_quote_depth']} USDC ({m['psm_usdc']['redeem_failure_reason']})")
        print(f"   Custody vs Depth Distinction: {m['psm_usdc']['custody_vs_depth_distinction']}")
        print(f"   Quoter DAI -> USDC Quotes:")
        for amt_k, q_info in m['psm_usdc']['target_quoter_quotes'].items():
            print(f"     * {amt_k}: out={q_info['amount_out_usdc']} USDC (effective rate: {q_info['effective_rate']})")
        print(f"   V3 depth beyond tested sizes: {m['psm_usdc']['v3_depth_beyond_tested_sizes']}")
        print(f"3. Lido wstETH:")
        print(f"   Official unwrap rate = {m['wsteth']['official_steth_per_wsteth']} stETH/wstETH")
        print(f"   Quoter wstETH -> WETH Quotes:")
        for amt_k, q_info in m['wsteth']['target_quoter_quotes'].items():
            print(f"     * {amt_k}: out={q_info['amount_out_weth']} WETH (effective rate: {q_info['effective_rate']})")
        print(f"   V3 depth beyond tested sizes: {m['wsteth']['v3_depth_beyond_tested_sizes']}")
        print(f"4. Lido stETH & Curve:")
        print(f"   Lido official mint = {m['steth']['official_mint_ratio']} ETH/stETH (atomic unwrap to ETH not supported; queue paused={m['steth']['queue_is_paused']})")
        print(f"   Curve stETH -> ETH Quotes:")
        for amt_k, q_info in m['steth']['target_curve_quotes'].items():
            print(f"     * {amt_k}: out={q_info['amount_out_eth']} ETH (effective rate: {q_info['effective_rate']})")
        print(f"5. Scope: {data['scope']['coverage']}")
        return

    if args.check1:
        print("[CHECK 1 - REPAIR2] Verifying Exact PSM Failure Reasons & Code/State Semantics...")
        # Historical dataset integrity
        summary_file = os.path.join(DATA_DIR, "samples_7d.json")
        if not os.path.exists(summary_file):
            print("ERROR: Preserved samples_7d.json not found!")
            return
        with open(summary_file) as f:
            samples = json.load(f)
        if len(samples) != 8:
            raise AssertionError(f"expected 8 preserved historical points, got {len(samples)}")

        repair2_latest_file = os.path.join(REPAIR2_DIR, "sample_latest.json")
        latest_sample = None
        if os.path.exists(repair2_latest_file):
            with open(repair2_latest_file) as f:
                latest_sample = json.load(f)

        print(f"1. Preserved 7-day Historical Dataset: {len(samples)} blocks preserved strictly read-only.")
        all_gemjoin_balances = [Decimal(s["metrics"]["psm_usdc"]["usdc_reserves_raw"]) / Decimal(10**6) for s in samples]
        all_lines = [s["metrics"]["psm_usdc"]["debt_ceiling_line_raw"] for s in samples]
        all_arts = [s["metrics"]["psm_usdc"]["current_art_raw"] for s in samples]
        all_sdai_diffs = [s["metrics"]["sdai"]["preview_vs_convert_diff_wei"] for s in samples]
        assert len(set(all_gemjoin_balances)) == 1 and all_lines == [0] * 8 and all_arts == [0] * 8

        print(f"   - GemJoin balance across all 8 historical blocks: strictly {all_gemjoin_balances[0]} USDC")
        print(f"   - Vat debt ceiling ilk.line across all 8 blocks: strictly {all_lines[0]}")
        print(f"   - Vat current ilk.Art across all 8 blocks: strictly {all_arts[0]}")
        print(f"   - sDAI preview vs convert difference: mean = {sum(all_sdai_diffs)/len(all_sdai_diffs):.2f} wei (integer rounding)")

        if latest_sample:
            lm = latest_sample["metrics"]["psm_usdc"]
            print(f"\n2. Latest Repair2 Block {latest_sample['block_number']} State:")
            print(f"   - GemJoin USDC: {lm['gemjoin_usdc_raw']} raw ({lm['gemjoin_usdc_custody_balance']} USDC) [EXTERNAL CUSTODY ONLY]")
            print(f"   - Vat.urns(PSM): ink = {lm['vat_psm_urn_ink_wad']}, art = {lm['vat_psm_urn_art_wad']}")
            print(f"   - Vat.ilks(PSM): line = {lm['debt_ceiling_line_raw']}, Art = {lm['current_art_raw']}")

        print("\n3. Executing Real Non-Mutating RPC Call Proofs on Current Block State...")
        if latest_sample is None:
            print("ERROR: repair2/sample_latest.json required for block-pinned call proof")
            return
        lm = latest_sample["metrics"]["psm_usdc"]
        assert (lm["vat_psm_urn_ink_wad"], lm["vat_psm_urn_art_wad"], lm["debt_ceiling_line_raw"], lm["current_art_raw"]) == (0, 0, 0, 0)
        proofs = verify_psm_call_proof(pacer, latest_sample["block_number"])
        assessment = psm_execution_assessment(latest_sample, proofs)
        assert assessment["mint"]["is_executable"] is False and assessment["mint"]["quote_depth"] == "0.0"
        assert assessment["redeem"]["is_executable"] is False and assessment["redeem"]["quote_depth"] == "0.0"
        print(f"   A. PSM buyGem (negative dart/dink repayment) Proof:")
        print(f"      Call: Vat.frob(PSM_ILK, PSM, PSM, PSM, -1e18, -1e18), from=PSM, block={latest_sample['block_number']} ({latest_sample['block_hash']})")
        print(f"      RPC Result: {proofs['buyGem_frob_neg_result']}")
        assert "error" in proofs["buyGem_frob_neg_result"] and "revert" in proofs["buyGem_frob_neg_result"]["error"].get("message", "").lower()
        print(f"      Code Semantics: In Vat.frob, urn.ink=_add(urn.ink, dink) and urn.art=_add(urn.art, dart).")
        print(f"      Because urn.ink=0 and urn.art=0, _add(0, -y) evaluates 0 + (2^256 - y) which violates require(y>=0 || z<=x).")
        print(f"      EVMS uint underflow occurs deterministically; execution reverts without string error.")
        print(f"      Derived result: executable={assessment['redeem']['is_executable']} depth={assessment['redeem']['quote_depth']} USDC ({assessment['redeem']['failure_reason']})")

        print(f"\n   B. PSM sellGem (positive dart minting) Proof:")
        print(f"      Call: Vat.frob(PSM_ILK, PSM, PSM, PSM, +1, +1), from=PSM, block={latest_sample['block_number']} ({latest_sample['block_hash']})")
        print(f"      RPC Result: {proofs['sellGem_frob_pos_result']}")
        assert "Vat/ceiling-exceeded" in proofs["sellGem_frob_pos_result"].get("error", {}).get("message", "")
        print(f"      Code Semantics: In Vat.frob, require(either(dart<=0, both(Art*rate<=ilk.line, debt<=Line)), 'Vat/ceiling-exceeded').")
        print(f"      Because ilk.line=0 and dart>0, Art*rate<=0 fails, reverting 'Vat/ceiling-exceeded'.")
        print(f"      Derived result: executable={assessment['mint']['is_executable']} depth={assessment['mint']['quote_depth']} USDC ({assessment['mint']['failure_reason']})")

        print(f"\n   C. Gate & Transfer Prerequisites:")
        print(f"      - sellGem requires caller to approve USDC to GemJoin, plus non-zero ilk.line ceiling gate.")
        print(f"      - buyGem requires caller to approve DAI to PSM (transferFrom), plus non-zero PSM vault debt to extinguish.")

        print("\nRESULT: Check 1 PASSED. Verified PSM redeemability=0, mint=0, call proofs, and sDAI rounding差.")
        return

    if args.check2:
        print("[CHECK 2 - REPAIR2] Verifying 8-Point Dataset Integrity, Multitier Quotes & Decision Gate...")
        summary_file = os.path.join(DATA_DIR, "samples_7d.json")
        if not os.path.exists(summary_file):
            print("ERROR: samples_7d.json not found!")
            return
        with open(summary_file) as f:
            samples = json.load(f)

        repair2_latest_file = os.path.join(REPAIR2_DIR, "sample_latest.json")
        latest_sample = None
        if os.path.exists(repair2_latest_file):
            with open(repair2_latest_file) as f:
                latest_sample = json.load(f)

        psm_devs = []
        wsteth_devs = []
        steth_discounts = []
        timestamps = []

        for s in samples:
            m = s["metrics"]
            timestamps.append(s["block_timestamp"])
            if m["psm_usdc"]["deviation_from_par_bps"]:
                psm_devs.append(Decimal(m["psm_usdc"]["deviation_from_par_bps"]))
            if m["wsteth"]["deviation_bps"]:
                wsteth_devs.append(Decimal(m["wsteth"]["deviation_bps"]))
            if "curve_steth_discount_bps" in m["steth"] and m["steth"]["curve_steth_discount_bps"]:
                steth_discounts.append(Decimal(m["steth"]["curve_steth_discount_bps"]))
            elif "curve_steth_1_discount_bps" in m["steth"] and m["steth"]["curve_steth_1_discount_bps"]:
                steth_discounts.append(Decimal(m["steth"]["curve_steth_1_discount_bps"]))

        assert len(samples) == 8
        hashes = [s.get("block_hash", "") for s in samples]
        assert all(h.startswith("0x") and len(h) == 66 for h in hashes) and len(set(hashes)) == 8
        assert all(samples[i]["block_timestamp"] > samples[i + 1]["block_timestamp"] for i in range(len(samples) - 1))
        assert len(psm_devs) == len(wsteth_devs) == len(steth_discounts) == 8
        assert latest_sample is not None and latest_sample.get("block_hash", "").startswith("0x")
        assert all(latest_sample["metrics"]["psm_usdc"]["target_quoter_quotes"][k]["amount_out_raw"] > 0 for k in ("1_dai", "10_dai", "100_dai"))
        assert all(latest_sample["metrics"]["wsteth"]["target_quoter_quotes"][k]["amount_out_raw"] > 0 for k in ("1_wsteth", "10_wsteth", "100_wsteth"))
        assert all(latest_sample["metrics"]["steth"]["target_curve_quotes"][k]["amount_out_raw"] > 0 for k in ("1_steth", "10_steth", "100_steth"))

        print("\n--- 7-Day Interval-Censored Deviation Metrics (Ethereum Pools, 8 Points) ---")
        span_days = Decimal(timestamps[0] - timestamps[-1]) / Decimal(86400)
        print(f"Sample points: {len(samples)} blocks spanning {span_days:.2f} days (~24h / 7200 blocks intervals)")
        print("Dataset Integrity: Strictly interval-censored across preserved historical points; no continuous interpolation.")
        print("Integrity assertions passed: 8 unique block hashes, strictly increasing time coverage, 8 values per series, and positive raw 1/10/100 target quotes.")

        def stats(arr, name):
            if not arr:
                return
            min_v = min(arr)
            max_v = max(arr)
            avg_v = sum(arr) / len(arr)
            print(f"{name}: min={min_v:.4f} bps, max={max_v:.4f} bps, mean={avg_v:.4f} bps")

        stats(psm_devs, "1. DAI/USDC DEX vs PSM $1.00 Par")
        stats(wsteth_devs, "2. wstETH/WETH Uniswap vs Official Exchange Rate")
        print(f"   wstETH all-in net edge: {net_edge_assessment(None, None)} (direction-specific fees/gas not measured)")
        stats(steth_discounts, "3. Curve stETH vs Lido 1.0 Mint")
        print("4. sDAI: EXCLUDED from DEX deviation claims (no secondary DEX series in dataset)")

        print("\n--- Multitier Target-Size Executable Depth (Same-Block Multicall3) ---")
        if latest_sample:
            lm = latest_sample["metrics"]
            print(f"A. Uniswap V3 DAI/USDC (0.01% fee pool):")
            for k, v in lm["psm_usdc"]["target_quoter_quotes"].items():
                print(f"   - Size {k}: output = {v['amount_out_usdc']} USDC, effective rate = {v['effective_rate']}")
            print(f"   - Depth beyond tested sizes: {lm['psm_usdc']['v3_depth_beyond_tested_sizes']}")

            print(f"B. Uniswap V3 wstETH/WETH (0.01% fee pool):")
            for k, v in lm["wsteth"]["target_quoter_quotes"].items():
                print(f"   - Size {k}: output = {v['amount_out_weth']} WETH, effective rate = {v['effective_rate']}")
            print(f"   - Depth beyond tested sizes: {lm['wsteth']['v3_depth_beyond_tested_sizes']}")

            print(f"C. Curve stETH/ETH Pool:")
            for k, v in lm["steth"]["target_curve_quotes"].items():
                print(f"   - Size {k}: output = {v['amount_out_eth']} ETH, effective rate = {v['effective_rate']}")

        print("\n--- Scope Boundary & Final Decision Gate ---")
        print("Scope: Claims strictly restricted to the 8 measured Ethereum blocks and target pools. All other chains/protocols are UNENUMERATED / UNKNOWN.")
        print("Decision Gate (Measured Assets):")
        print("1. Maker PSM-USDC: custody balance is not executable depth; check1 derives mint/redeem status only from complete same-block state plus matching Vat.frob proof.")
        print("2. wstETH: observed spot/quote spread is reported above; total transaction costs and net edge are UNKNOWN.")
        print("3. Lido stETH: official mint is immediate; redemption uses an asynchronous WithdrawalQueue, so it is not an immediate atomic redeem path.")
        print("DECISION: No atomic net-positive result is proven by this bounded sample; unknown costs and depths remain UNKNOWN, not assumed negative.")
        print("\nRESULT: Check 2 PASSED.")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
