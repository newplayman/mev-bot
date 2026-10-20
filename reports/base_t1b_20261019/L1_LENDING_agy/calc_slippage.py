#!/usr/bin/env python3
import urllib.request
import json

usdc = '0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'
weth = '0x4200000000000000000000000000000000000006'
cbbtc = '0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf'
quoter = '0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a'
sel = 'c6a5026a'

def quote(token_in, token_out, amt_in, fee=500):
    data = (
        sel
        + '000000000000000000000000' + token_in[2:]
        + '000000000000000000000000' + token_out[2:]
        + f"{amt_in:064x}"
        + f"{fee:064x}"
        + f"{0:064x}"
    )
    req = urllib.request.Request('https://base.api.pocket.network', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'eth_call', 'params': [{'to': quoter, 'data': '0x' + data}, 'latest']}).encode(), headers={'User-Agent': 'mev-research-l1/1.0', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            res = json.loads(r.read())
            if 'result' in res:
                raw = res['result'][2:]
                return int(raw[0:64], 16)
    except Exception as e:
        print(f"Quote error: {e}")
    return 0

def test_slippages():
    # 抵押品 WETH 退出为 USDC (清算人收 WETH 卖成 USDC 偿还债务)
    # 1. WETH -> USDC (池 0.05%)
    # 1k USD 约 0.417 WETH, 10k USD 约 4.17 WETH
    amt_weth_1k = int(0.417 * 1e18)
    amt_weth_10k = int(4.17 * 1e18)
    usdc_1k = quote(weth, usdc, amt_weth_1k, fee=500) / 1e6
    usdc_10k = quote(weth, usdc, amt_weth_10k, fee=500) / 1e6

    p_weth_1k = usdc_1k / 0.417
    p_weth_10k = usdc_10k / 4.17
    slip_weth = (p_weth_1k - p_weth_10k) / p_weth_1k * 100

    print(f"WETH -> USDC (UniV3 0.05% fee pool 0xd44061da436703680396ee2a100c6d5287f39474):")
    print(f"  1k USD:  {amt_weth_1k/1e18:.4f} WETH -> {usdc_1k:.2f} USDC (Price: ${p_weth_1k:.2f})")
    print(f"  10k USD: {amt_weth_10k/1e18:.4f} WETH -> {usdc_10k:.2f} USDC (Price: ${p_weth_10k:.2f})")
    print(f"  Slippage: {slip_weth:.4f}%\n")

    # 2. cbBTC -> USDC (池 0.05% 或 0.3%)
    # 1k USD 约 0.0147 cbBTC (8 decimals)
    amt_btc_1k = int(0.0147 * 1e8)
    amt_btc_10k = int(0.147 * 1e8)
    usdc_btc_1k = quote(cbbtc, usdc, amt_btc_1k, fee=500) / 1e6
    usdc_btc_10k = quote(cbbtc, usdc, amt_btc_10k, fee=500) / 1e6
    p_btc_1k = usdc_btc_1k / 0.0147 if usdc_btc_1k > 0 else 0
    p_btc_10k = usdc_btc_10k / 0.147 if usdc_btc_10k > 0 else 0
    slip_btc = (p_btc_1k - p_btc_10k) / p_btc_1k * 100 if p_btc_1k > 0 else 0

    print(f"cbBTC -> USDC (UniV3 0.05% fee pool):")
    print(f"  1k USD:  {amt_btc_1k/1e8:.6f} cbBTC -> {usdc_btc_1k:.2f} USDC (Price: ${p_btc_1k:.2f})")
    print(f"  10k USD: {amt_btc_10k/1e8:.6f} cbBTC -> {usdc_btc_10k:.2f} USDC (Price: ${p_btc_10k:.2f})")
    print(f"  Slippage: {slip_btc:.4f}%")

if __name__ == "__main__":
    test_slippages()
