#!/usr/bin/env python3
"""
tools/scan_basis_targets.py
快速离线扫描 T005_basis 原件并核验 13 个候选目标的四种分母分布：
1. exact_ordered_route (保持 UNKNOWN)
2. exact_two_pool (严格触及且仅触及两池)
3. unordered_pool_set_contain (包含该两池匹配)
4. any_shared_pool (任一共享池匹配)
严格遵守纪律：所有发送者只称 sender_address，严禁称 EOA 或独立实体。
"""

import gzip
import json
import collections

targets_pools = {
    # 4 T018 exact routes
    "T018_R1": ("0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e", "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f"),
    "T018_R2": ("0x0e40080f39c897b93a60eadfd2b45ffb3e143b39", "0x39a200271525e9641e799127bdab299daef21953"),
    "T018_R3": ("0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d", "0x08c61bce766fd0d83145a71e14c282c592f3ab4b"),
    "T018_R4": ("0x008d840b94c02cd33de9346fff07e2d810789791", "0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded"),
    # 6 proposals
    "PROP_P1": ("0x590eb1069a71fe72e3470f094c324513da3691987868a2b355fd8f29713d889b", "0xec63725edbc13d1a931fd3b37d284b71d1037f01"),
    "PROP_P2": ("0x0d3a5699534abefe19d0d55c399d93a9ac6a9437", "0xe53377eb912d08e1b0160e5ea0c626cf162870ff"),
    "PROP_P3": ("0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1", "0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8"),
    "PROP_P4": ("0x1cd650500fa6f07646361f5f508aa6fbf7ddad36", "0x9b977d504d94cf1efbee30531392545fa55349ab"),
    "PROP_P5": ("0xd77dcda732a762ec8b04ee44a1c7370602759d2372037a5008135ab9f60305ef", "0xf501656d60cca4f2c8276cfe54b47756a716cf27"),
    "PROP_P6": ("0x7d848146e295397a9ecbc729f2193b96bcf35577", "0xfbadffca5e8dfa71f33f9cd22bb5ceaab6ad9e17b6f1ce8f0c21012bac3e2db3"),
    # Prior top 3 candidates (endpoint)
    "CAND_21": ("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "0xe163485cabfb8b1c2d9922cc410bfc77a50714fc"),
    "CAND_15": ("0x51b6ca77deae9f17c1d89edfb301ae50053c57a5", "0x544e1492315f24ec61c2a500a1c75e55e5bb20eb"),
    "CAND_04": ("0x5eaed561d88812a2d0ac4d1df65f9c793f7af316", "0xd42a491087a15e5afd51feb3606066cc152d2b09"),
}

basis_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl.gz"

stats = {k: {
    "exact_2pool_txs": [],
    "contain_2pool_txs": [],
    "p1_txs": [],
    "p2_txs": [],
    "from_exact_2pool": set(),
    "from_contain_2pool": set(),
    "from_p1": set(),
    "from_p2": set(),
    "from_shared": set(),
    "tx_shared": set()
} for k in targets_pools}

target_sender_addresses = {k: collections.Counter() for k in targets_pools}

total_rows = 0
with gzip.open(basis_path, "rt", encoding="utf-8") as f:
    for line in f:
        d = json.loads(line)
        if d.get("type") == "metadata":
            continue
        total_rows += 1
        pools = set(p.lower() for p in d.get("pools", []))
        invoker = d.get("invoker_from")
        invoker_lower = invoker.lower() if invoker else None
        tx_hash = d.get("tx_hash")

        for name, (p1, p2) in targets_pools.items():
            p1_l = p1.lower()
            p2_l = p2.lower()
            has_p1 = p1_l in pools
            has_p2 = p2_l in pools

            if has_p1 and has_p2:
                stats[name]["contain_2pool_txs"].append(d)
                if invoker_lower:
                    stats[name]["from_contain_2pool"].add(invoker_lower)
                if len(pools) == 2:
                    stats[name]["exact_2pool_txs"].append(d)
                    if invoker_lower:
                        stats[name]["from_exact_2pool"].add(invoker_lower)

            if has_p1:
                stats[name]["p1_txs"].append(d)
                if invoker_lower:
                    stats[name]["from_p1"].add(invoker_lower)
                    stats[name]["from_shared"].add(invoker_lower)
                    target_sender_addresses[name][invoker_lower] += 1
                if tx_hash:
                    stats[name]["tx_shared"].add(tx_hash)

            if has_p2:
                stats[name]["p2_txs"].append(d)
                if invoker_lower:
                    stats[name]["from_p2"].add(invoker_lower)
                    stats[name]["from_shared"].add(invoker_lower)
                    target_sender_addresses[name][invoker_lower] += 1
                if tx_hash:
                    stats[name]["tx_shared"].add(tx_hash)

print(f"Total basis rows: {total_rows}")
for name, s in stats.items():
    ex2_cnt = len(s["exact_2pool_txs"])
    ex2_froms = len(s["from_exact_2pool"])
    cnt2_cnt = len(s["contain_2pool_txs"])
    cnt2_froms = len(s["from_contain_2pool"])
    shared_tx_cnt = len(s["tx_shared"])
    shared_froms = len(s["from_shared"])
    top3_senders = target_sender_addresses[name].most_common(3)
    print(f"{name:10} | exact_2p={ex2_cnt:3} (froms={ex2_froms:2}) | contain_2p={cnt2_cnt:3} (froms={cnt2_froms:2}) | shared_tx={shared_tx_cnt:4} (froms={shared_froms:3}) | top3={top3_senders}")
