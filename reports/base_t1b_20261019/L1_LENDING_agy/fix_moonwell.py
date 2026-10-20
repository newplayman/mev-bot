import json
import urllib.request
import time

RPC_URL = "https://base.gateway.tenderly.co"
UA = "mev-research-l1/1.0"
COMPTROLLER = "0xfBb21d0380beE3312B33c4353c8936a0F13EF26C"
ORACLE = "0xec942be8a8114bfd0396a5052c36027f2ca6a9d0"

PRICE_TOPICS = {
    "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f",
    "0x8d530b9dcd87b403487c6b45a6c071d0717e3fed320a1ebf279165cc1a8a29b0"
}

def rpc_call(method, params):
    req = urllib.request.Request(
        RPC_URL,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": UA}
    )
    for _ in range(3):
        try:
            res = json.loads(urllib.request.urlopen(req, timeout=10).read().decode())
            if "result" in res:
                return res["result"]
            time.sleep(1)
        except Exception as e:
            time.sleep(1)
    return None

def pad32_addr(a):
    cleaned = a.lower().replace("0x", "")
    return "0" * (64 - len(cleaned)) + cleaned

def fix_all():
    rows = []
    with open("l1_rows.jsonl") as f:
        for line in f:
            rows.append(json.loads(line))

    fixed_count = 0
    for r in rows:
        if r["protocol"] == "Moonwell" and (r["trigger_class"] in ["UNKNOWN", "HEALTHY_PRICE_UNCHANGED"] or r.get("gross_bonus_usd", 0) > 100000):
            tx_hash = r["tx_hash"]
            L = r["block_number"]
            liq_idx = r["tx_index"]
            borrower = r["borrower"]

            print(f"[*] Processing {tx_hash} at block {L}")
            rc = rpc_call("eth_getTransactionReceipt", [tx_hash])
            if not rc:
                print(f"  [!] Failed to get receipt for {tx_hash}")
                continue

            gas_used = int(rc["gasUsed"], 16)
            eff_gas_price = int(rc.get("effectiveGasPrice", "0x0"), 16)
            l1_fee = int(rc.get("l1Fee", "0x0"), 16)
            tx_to = (rc.get("to") or "").lower()
            tx_from = (rc.get("from") or "").lower()

            # 检查 L-1 块流动性
            calldata_l = "0x5ec88c79" + pad32_addr(borrower)
            raw_liq_l_minus_1 = rpc_call("eth_call", [{"to": COMPTROLLER, "data": calldata_l}, hex(L - 1)])
            sf1 = 0
            is_liq_l_minus_1 = False
            if isinstance(raw_liq_l_minus_1, str) and len(raw_liq_l_minus_1) >= 194:
                raw = raw_liq_l_minus_1[2:]
                sf1 = int(raw[128:192], 16)
                is_liq_l_minus_1 = (sf1 > 0)

            # 检查 L 块价格变化
            borrowed_ctoken = r["debt_asset"]
            p_l_minus_1 = rpc_call("eth_call", [{"to": ORACLE, "data": "0xfc57d4df" + pad32_addr(borrowed_ctoken)}, hex(L - 1)])
            p_l = rpc_call("eth_call", [{"to": ORACLE, "data": "0xfc57d4df" + pad32_addr(borrowed_ctoken)}, hex(L)])
            price_changed = False
            p_val = 0.0
            if isinstance(p_l, str) and isinstance(p_l_minus_1, str):
                p_val = int(p_l, 16) / 1e18
                price_changed = (int(p_l, 16) != int(p_l_minus_1, 16))

            # 检查自身回执和同块价格更新
            has_prior_price_topic = False
            for pl in rc.get("logs", []):
                top = pl.get("topics", [])
                if top and top[0].lower() in PRICE_TOPICS:
                    has_prior_price_topic = True
                    break

            same_block_push_hit = False
            if not is_liq_l_minus_1 and price_changed:
                block_logs = rpc_call("eth_getLogs", [{
                    "fromBlock": hex(L), "toBlock": hex(L),
                    "topics": [list(PRICE_TOPICS)]
                }])
                if isinstance(block_logs, list):
                    for bl in block_logs:
                        if int(bl.get("transactionIndex", "0x0"), 16) < liq_idx:
                            same_block_push_hit = True
                            break

            # 重新判定类别
            if tx_to == "0x583dcfef0d240dc80753f0f0b26513fee27d9b77" or has_prior_price_topic:
                new_class = "SELF_UPDATE"
                reason = "SVR Atlas contract or prior price update in tx receipt"
            elif is_liq_l_minus_1:
                new_class = "PRE_BLOCK"
                reason = "Shortfall > 0 at L-1"
            elif same_block_push_hit:
                new_class = "SAME_BLOCK_PUSH"
                reason = f"Prior price update in block {L} before txIndex {liq_idx}"
            elif price_changed:
                new_class = "IN_BLOCK_UNEXPLAINED"
                reason = "Price changed in block L without detected push tx"
            else:
                new_class = "HEALTHY_PRICE_UNCHANGED"
                reason = "Position healthy at L-1 and price unchanged in L"

            # 重新计算真实金额
            # Compound v2 / Moonwell 的 underlying price 转换为 USD
            # repay_usd = (repay_amount * u_price) / 10^36
            repay_amount = r["debt_to_cover"]
            if p_val > 0:
                repay_usd = (repay_amount * p_val * 1e18) / (10**36)
            else:
                repay_usd = r.get("repay_usd", 1.0)

            seized_usd = repay_usd * 1.05
            gross_usd = round(max(0.0, seized_usd - repay_usd), 4)
            gas_fee_eth = (gas_used * eff_gas_price + l1_fee) / 1e18
            gas_usd = round(gas_fee_eth * 2600.0, 4)
            net_usd = round(gross_usd - gas_usd, 4)

            # 更新数据
            r["trigger_class"] = new_class
            r["trigger_reason"] = reason
            r["tx_to"] = tx_to
            r["tx_from"] = tx_from
            r["shortfall_l_minus_1"] = sf1
            r["is_liq_l_minus_1"] = is_liq_l_minus_1
            r["gross_bonus_usd"] = gross_usd
            r["gas_usd"] = gas_usd
            r["net_est_usd"] = net_usd
            fixed_count += 1
            print(f"  -> Fixed: class={new_class}, gross=${gross_usd}, gas=${gas_usd}, net=${net_usd}")

    print(f"\n[*] Total fixed rows: {fixed_count}")
    with open("l1_rows.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print("[*] Successfully overwrote l1_rows.jsonl")

if __name__ == "__main__":
    fix_all()
