"""
RH K1 Winner Trigger Attribution Analysis Pipeline
Offline execution on remote node cache (amd-mi50: /data2/t1r-trigger-attr-20261019)
Outputs:
1. attributed_rows.jsonl
2. REPORT_TRIGGER_ATTR_CN.md
"""
import json, gzip, os
from collections import defaultdict, Counter
from web3 import Web3

OUT_DIR = "/data2/t1r-trigger-attr-20261019"
WD = "/data2/t1n-trigger-loc-7f3a2b"
SRCDIR = "/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z"

w3 = Web3(Web3.HTTPProvider("http://127.0.0.1:8547"))

# 1. Load source rows
trigger_rows = {json.loads(l)["tx"]: json.loads(l) for l in open(WD + "/trigger_rows.jsonl")}
comp_rows = {json.loads(l)["tx"]: json.loads(l) for l in open(SRCDIR + "/competition_rows.jsonl")}
exec_rows = {json.loads(l)["tx"]: json.loads(l) for l in open(SRCDIR + "/exec_events.jsonl")}

DEFS = {
    "MID": lambda c: c["cls"] == "ORD",
    "STRICT": lambda c: c["cls"] == "ORD" and c["n_pools"] == 1,
}

strict_sb = set()
for tx, o in trigger_rows.items():
    pre = [c for c in o["same_block_cands"] if c["idx"] < o["winner_idx"] and DEFS["STRICT"](c)]
    if pre:
        strict_sb.add(tx)

mid_sb = set()
for tx, o in trigger_rows.items():
    pre = [c for c in o["same_block_cands"] if c["idx"] < o["winner_idx"] and DEFS["MID"](c)]
    if pre:
        mid_sb.add(tx)

strict_nf = [o for tx, o in trigger_rows.items() if tx not in strict_sb and not any((o["lookback"].get(str(-k)) or {}).get("n_ord") for k in (1, 2, 3))]
mid_nf = {o["tx"] for tx, o in trigger_rows.items() if tx not in mid_sb and not any((o["lookback"].get(str(-k)) or {}).get("n_ord") for k in (1, 2, 3))}

print(f"Total strict not found: {len(strict_nf)}")
print(f"Total mid not found: {len(mid_nf)}")
print(f"Intersection: {len(set(o['tx'] for o in strict_nf) & mid_nf)}")

def load_traces(b):
    with gzip.open(f"{OUT_DIR}/traces/{b}.json.gz", "rt") as f:
        return json.load(f)

def load_receipts(b):
    with gzip.open(f"{OUT_DIR}/receipts/{b}.json.gz", "rt") as f:
        return json.load(f)

# Signature definitions
SWAP_TOPICS = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": "Uniswap_V2_Swap",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67": "Uniswap_V3_Swap",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83": "PancakeSwap_V3_Swap",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f": "Uniswap_V4_Swap",
}
SWAP_SELECTORS = {"0x022c0d9f", "0x128acb08"}

LIQUIDITY_TOPICS = {
    "0x4c0104e1a46424bb820408ab168ab73e0a72923001890f145897bc65b2f0c5f6": "V2_Mint",
    "0xdccd4140ae450f220377482f076b6ef9d5f757e5d8ec16410425a817f0ec5b25": "V2_Burn",
    "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0b0f": "V3_Mint",
    "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c": "V3_Burn",
    "0x70935338e3849244769018e6983750f55cf55db4db5ca17e57c6b41295963283": "V3_Collect",
    "0x27f711234720e985b9b8b375b4260a92f02da6f0ba3550e6be67245781a799c5": "V4_ModifyLiquidity",
}

POOL_PARAM_TOPICS = {
    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1": "V2_Sync",
    "0x98150c99f91a5e173a1441a17fa2b67f40cf9a22830f9ec3964149fa8a892b1b": "V3_SetFeeProtocol",
}

ORACLE_TOPICS = {
    "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f": "Chainlink_AnswerUpdated",
    "0xf6a97944f31eaab4e6decf447b870d6a066527e02b0c95029a43cc2ef6c4d7ec": "Chainlink_NewTransmission",
    "0xd0264197e6822183c50970a049f3e1b0042456e408ec20098f988898124db5d4": "Pyth_PriceFeedUpdate",
    "0xc48c26427d7f76378e9b6a37eb5f0fb5ab8a05c7ccb8ab9602e1c3a647038e2d": "Chronicle_LogValue",
}

LENDING_TOPICS = {
    "0x4bb57f20e4ee54e7d953a8427f71fb437abf3c98379435b54637731a547fa0d9": "Morpho_AccrueInterest",
    "0x4c209b5fc8ad50758f13e2e1088ba56a560dff690a1c6fef16394f4c038240c9": "Compound_AccrueInterest",
    "0x2b627736b704b74e5daab583721302824e2a7a54f18379ba4881360f5229ca60": "Borrow",
    "0x13ed6866d4e99da46fc550c62d73e1104f22d009e71871613f18ea870cb2681d": "Repay",
    "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286": "Liquidate",
    "0x804c9b842b2748a22bb64b345453a3de7ca54a6bc45be1eb6137a42e464333ced": "Aave_ReserveDataUpdated",
}

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

attributed_rows = []

for idx, o in enumerate(strict_nf):
    tx = o["tx"]
    N = o["N"]
    widx = o["winner_idx"]
    c = comp_rows[tx]
    e = exec_rows.get(tx, {})
    usd_gross = e.get("competitor_gross_usd", o["usd_gross"])
    in_mid = tx in mid_nf
    
    v23_addrs = {p[2].lower() for p in c["winner_pools"] if p[0] == "V23"}
    v4_ids = {p[2].lower() for p in c["winner_pools"] if p[0] == "V4"}
    
    rc_N = load_receipts(N)
    rc_N_prev = load_receipts(N - 1)
    tr_N = load_traces(N)
    tr_N_prev = load_traces(N - 1)
    
    # We will search in reverse order: block N (widx-1 down to 0), then block N-1 (end down to 0)
    found_attr = None
    
    # Helper to evaluate candidate tx
    def evaluate_cand(rc, tr, blk_label, t_idx):
        if rc.get("status") != "0x1":
            return None
        cand_tx = rc.get("transactionHash")
        cand_logs = rc.get("logs", [])
        
        # Check pool logs
        has_swap_on_pool = False
        pool_liq_event = None
        pool_param_event = None
        
        for lg in cand_logs:
            addr = lg.get("address", "").lower()
            topics = [t.lower() for t in lg.get("topics", [])]
            t0 = topics[0] if topics else ""
            if addr in v23_addrs or (v4_ids and addr == "0x8366a39cc670b4001a1121b8f6a443a643e40951" and len(topics) > 1 and topics[1] in v4_ids):
                if t0 in SWAP_TOPICS:
                    has_swap_on_pool = True
                elif t0 in LIQUIDITY_TOPICS:
                    pool_liq_event = (addr, t0, LIQUIDITY_TOPICS[t0])
                elif t0 in POOL_PARAM_TOPICS:
                    # Note: V2 Sync is emitted during V2 swap, so if has_swap_on_pool, it is a swap byproduct
                    pool_param_event = (addr, t0, POOL_PARAM_TOPICS[t0])
                    
        if pool_liq_event and not has_swap_on_pool:
            return {
                "category": "流动性变更",
                "trigger_tx": cand_tx,
                "trigger_block": blk_label,
                "trigger_idx": t_idx,
                "trigger_contract": pool_liq_event[0],
                "event_signature": pool_liq_event[1],
                "event_name": pool_liq_event[2],
                "detail": f"Direct liquidity modification on pool: {pool_liq_event[2]}"
            }
            
        if pool_param_event and not has_swap_on_pool:
            return {
                "category": "费率或池参数变更",
                "trigger_tx": cand_tx,
                "trigger_block": blk_label,
                "trigger_idx": t_idx,
                "trigger_contract": pool_param_event[0],
                "event_signature": pool_param_event[1],
                "event_name": pool_param_event[2],
                "detail": f"Direct pool param/sync without swap: {pool_param_event[2]}"
            }
            
        # Check Oracle updates in block
        for lg in cand_logs:
            addr = lg.get("address", "").lower()
            topics = [t.lower() for t in lg.get("topics", [])]
            t0 = topics[0] if topics else ""
            if t0 in ORACLE_TOPICS:
                return {
                    "category": "预言机喂价更新",
                    "trigger_tx": cand_tx,
                    "trigger_block": blk_label,
                    "trigger_idx": t_idx,
                    "trigger_contract": addr,
                    "event_signature": t0,
                    "event_name": ORACLE_TOPICS[t0],
                    "detail": f"Oracle price feed update: {ORACLE_TOPICS[t0]}"
                }
                
        # Check Lending events in block
        for lg in cand_logs:
            addr = lg.get("address", "").lower()
            topics = [t.lower() for t in lg.get("topics", [])]
            t0 = topics[0] if topics else ""
            if t0 in LENDING_TOPICS:
                return {
                    "category": "借贷利率或份额累积",
                    "trigger_tx": cand_tx,
                    "trigger_block": blk_label,
                    "trigger_idx": t_idx,
                    "trigger_contract": addr,
                    "event_signature": t0,
                    "event_name": LENDING_TOPICS[t0],
                    "detail": f"Lending protocol state change: {LENDING_TOPICS[t0]}"
                }
                
        # Check direct ERC20 transfer to pool without swap (Wrap/Rebase/Tax)
        for lg in cand_logs:
            addr = lg.get("address", "").lower()
            topics = [t.lower() for t in lg.get("topics", [])]
            if len(topics) == 3 and topics[0] == TRANSFER_TOPIC:
                dst = ("0x" + topics[2][-40:]).lower()
                if dst in v23_addrs and not has_swap_on_pool:
                    return {
                        "category": "包装/解包、rebase、转账税类余额变化",
                        "trigger_tx": cand_tx,
                        "trigger_block": blk_label,
                        "trigger_idx": t_idx,
                        "trigger_contract": addr,
                        "event_signature": TRANSFER_TOPIC,
                        "event_name": "Direct_Transfer_To_Pool",
                        "detail": f"Non-swap token transfer to pool {dst}"
                    }

        return None

    # Search Block N
    for t_i in range(widx - 1, -1, -1):
        tr = tr_N[t_i] if t_i < len(tr_N) else {}
        rc = rc_N[t_i] if t_i < len(rc_N) else {}
        ev = evaluate_cand(rc, tr, "N", t_i)
        if ev:
            found_attr = ev
            break
            
    # Search Block N-1 if not found
    if not found_attr:
        for t_i in range(len(rc_N_prev) - 1, -1, -1):
            tr = tr_N_prev[t_i] if t_i < len(tr_N_prev) else {}
            rc = rc_N_prev[t_i] if t_i < len(rc_N_prev) else {}
            ev = evaluate_cand(rc, tr, "N-1", t_i)
            if ev:
                found_attr = ev
                break
                
    if not found_attr:
        found_attr = {
            "category": "仍然找不到",
            "trigger_tx": None,
            "trigger_block": None,
            "trigger_idx": None,
            "trigger_contract": None,
            "event_signature": None,
            "event_name": None,
            "detail": "在同块 N 赢家之前以及块 N-1 全块中，均未检测到任何触及目标池子的非 Swap 状态变更（无预言机更新、无借贷累积、无流动性增减、无池参数修改、无非 Swap 余额变化）"
        }

    row_data = {
        "tx": tx,
        "N": N,
        "winner_idx": widx,
        "in_mid_19": in_mid,
        "competitor_gross_usd": round(usd_gross, 4),
        "winner_pools": c["winner_pools"],
        "attribution_category": found_attr["category"],
        "trigger_tx": found_attr["trigger_tx"],
        "trigger_block": found_attr["trigger_block"],
        "trigger_idx": found_attr["trigger_idx"],
        "trigger_contract": found_attr["trigger_contract"],
        "event_signature": found_attr["event_signature"],
        "event_name": found_attr["event_name"],
        "attribution_detail": found_attr["detail"]
    }
    attributed_rows.append(row_data)

# Write attributed_rows.jsonl
with open(OUT_DIR + "/attributed_rows.jsonl", "w") as f:
    for row in attributed_rows:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")

print(f"Written {len(attributed_rows)} rows to {OUT_DIR}/attributed_rows.jsonl")

# Category summary
cat_counts = Counter(r["attribution_category"] for r in attributed_rows)
cat_usd = defaultdict(float)
cat_mid_counts = Counter()
for r in attributed_rows:
    cat_usd[r["attribution_category"]] += r["competitor_gross_usd"]
    if r["in_mid_19"]:
        cat_mid_counts[r["attribution_category"]] += 1

total_usd = sum(r["competitor_gross_usd"] for r in attributed_rows)

print("\n--- ATTRIBUTION SUMMARY ---")
for cat, cnt in cat_counts.items():
    print(f"{cat}: count={cnt} ({cnt/len(attributed_rows):.1%}), mid_19_cnt={cat_mid_counts[cat]}, gross_usd={cat_usd[cat]:.4f} ({cat_usd[cat]/total_usd:.1%})")

# Check 70% concentration rule
# Does >= 70% share the same trigger contract or event signature?
max_contract_cnt = 0
max_sig_cnt = 0
valid_attributed = [r for r in attributed_rows if r["attribution_category"] != "仍然找不到"]

if valid_attributed:
    contract_counts = Counter(r["trigger_contract"] for r in valid_attributed)
    sig_counts = Counter(r["event_signature"] for r in valid_attributed)
    max_contract, max_contract_cnt = contract_counts.most_common(1)[0]
    max_sig, max_sig_cnt = sig_counts.most_common(1)[0]

rule_70_satisfied = (max_contract_cnt / len(attributed_rows) >= 0.7) or (max_sig_cnt / len(attributed_rows) >= 0.7)
print(f"Rule >= 70% shared trigger contract or event signature: {rule_70_satisfied}")

# Context: Top 5 most active contracts in precursor transactions before winners in Block N
precursor_to_counts = Counter()
for o in strict_nf:
    N = o["N"]
    widx = o["winner_idx"]
    rc_N = load_receipts(N)
    for rc in rc_N[:widx]:
        if rc.get("status") == "0x1":
            to = (rc.get("to") or "").lower()
            if to:
                precursor_to_counts[to] += 1

top5_contracts = precursor_to_counts.most_common(5)
top5_details = []
for addr, cnt in top5_contracts:
    code = w3.eth.get_code(Web3.to_checksum_address(addr))
    codehash = w3.keccak(code).hex() if code else "EOA"
    top5_details.append({
        "address": addr,
        "codehash": codehash,
        "precursor_invocations": cnt
    })

print("\nTop 5 precursor contracts:")
for d in top5_details:
    print(d)
