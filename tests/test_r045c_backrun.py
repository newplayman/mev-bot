#!/usr/bin/env python3
"""
Unit and regression tests for R045c high-precision backrun analysis (small-repair edition).
Directly invokes production functions from tools.r045c_backrun_analysis:
- is_price_reversion: Root negative fake case, partial reversion, exact reversion, overshoot tests (sqrt-price metric)
- match_backrun_candidate: Negative tests (same executor, same direction, earlier tx_idx/log_idx, candidate pre-state unknown)
- pre-state UNKNOWN rejection: Ensures first pool swap cannot trigger false matches
- Block continuity & gap tests: lag=1 unvisited block rejected
- Token pricing & unknown handling: Rejection of hardcoded ETH 2500, assumed USD vs unknown
- Global logIndex verification: Verifies extraction of real receipt logIndex (e.g. 0x2e -> 46)
- Cache deduplication and conflict detection: Conflicted records excluded and not confirmed
- Degenerate detection and dynamic conclusion assembly
- Production analyze E2E tests:
  * Continuous coverage gate invalidates pre-state across gaps
  * Continuous empty blocks allow pre-state continuation
  * Candidate missing pre-state rejected without None arithmetic errors
  * Parse conflicts not confirmed and excluded from production swaps
"""

import os
import json
import tempfile
import unittest
from tools.r045c_backrun_analysis import (
    parse_int256,
    decode_v3_swap_data,
    compute_swap_pricing,
    is_price_reversion,
    match_backrun_candidate,
    parse_and_deduplicate_receipts,
    assemble_decision,
    analyze
)

class TestR045cBackrunHigh(unittest.TestCase):

    def test_parse_int256(self):
        # 100 in hex
        self.assertEqual(parse_int256("0x64"), 100)
        # -1 in two's complement 256-bit
        self.assertEqual(parse_int256("0x" + "f" * 64), -1)

    def test_decode_v3_swap_data(self):
        a0_hex = f"{((1 << 256) - 500):064x}"
        a1_hex = f"{1000:064x}"
        sqrtP_hex = f"{4102345:064x}"
        liq_hex = f"{999999:064x}"
        tick_hex = f"{((1 << 256) - 197381):064x}"
        data = "0x" + a0_hex + a1_hex + sqrtP_hex + liq_hex + tick_hex

        decoded = decode_v3_swap_data(data)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded["a0"], -500)
        self.assertEqual(decoded["a1"], 1000)
        self.assertEqual(decoded["sqrtP"], 4102345)
        self.assertEqual(decoded["liq"], 999999)
        self.assertEqual(decoded["tick"], -197381)

    def test_root_fake_counterexample_rejected(self):
        """
        根 fake 反例测试：
        pre sqrtP = 1000 -> trigger 900 -> 3rd party 600 -> candidate 700.
        trigger 偏离 = |900 - 1000| = 100.
        candidate 执行前 600，执行后 700，离 pre 距离为 |700 - 1000| = 300.
        因为 300 > 100，候选交易没有使池状态相较于 trigger 偏离收窄，必须拒绝！
        """
        is_rev, reason, d_trig, d_cand = is_price_reversion(
            pre_sqrtP=1000,
            trig_sqrtP=900,
            cand_pre_sqrtP=600,
            cand_post_sqrtP=700
        )
        self.assertFalse(is_rev)
        self.assertEqual(reason, "deviation_not_reduced")
        self.assertEqual(d_trig, 100)
        self.assertEqual(d_cand, 300)

    def test_true_partial_reversion_accepted(self):
        """
        真实部分回归测试：
        pre 1000 -> trigger 900 (偏离 100) -> candidate 980 (偏离 20).
        20 < 100 且 20 < 100，有效部分回归。
        """
        is_rev, reason, d_trig, d_cand = is_price_reversion(
            pre_sqrtP=1000,
            trig_sqrtP=900,
            cand_pre_sqrtP=900,
            cand_post_sqrtP=980
        )
        self.assertTrue(is_rev)
        self.assertEqual(reason, "partial_reversion")
        self.assertEqual(d_trig, 100)
        self.assertEqual(d_cand, 20)

    def test_exact_reversion_and_overshoot(self):
        # 完全回归: pre 1000 -> trigger 900 -> candidate 1000
        is_rev, reason, d_trig, d_cand = is_price_reversion(1000, 900, 900, 1000)
        self.assertTrue(is_rev)
        self.assertEqual(reason, "exact_reversion")
        self.assertEqual(d_cand, 0)

        # 超调但偏离收窄: pre 1000 -> trigger 900 -> candidate 1030 (偏离 30 < 100)
        is_rev2, reason2, _, d_cand2 = is_price_reversion(1000, 900, 900, 1030)
        self.assertTrue(is_rev2)
        self.assertEqual(reason2, "overshoot_reduced")
        self.assertEqual(d_cand2, 30)

        # 超调但偏离恶化 (反向过度): pre 1000 -> trigger 900 -> candidate 1150 (偏离 150 > 100)
        is_rev3, reason3, _, d_cand3 = is_price_reversion(1000, 900, 900, 1150)
        self.assertFalse(is_rev3)
        self.assertEqual(reason3, "deviation_not_reduced")
        self.assertEqual(d_cand3, 150)

    def test_match_negative_cases(self):
        base_trig = {
            "block": 100,
            "tx": "0xtrig",
            "tx_idx": 5,
            "log_idx": 10,
            "from": "0xalice",
            "pool": "0xpool1",
            "pre_state_known": True,
            "pre_sqrtP": 1000,
            "sqrtP": 900,
            "a0": 1000,
            "a1": -500
        }
        covered_blocks = {100, 101}

        # 1. 负例：同执行者 (自交易非 MEV backrun)
        cand_same_from = {
            "block": 100, "tx": "0xcand1", "tx_idx": 6, "log_idx": 11,
            "from": "0xalice", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 980,
            "a0": -200, "a1": 100, "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(base_trig, cand_same_from, covered_blocks)
        self.assertFalse(matched)
        self.assertEqual(reason, "same_executor")

        # 2. 负例：同方向交易 (顺势追单非回归)
        cand_same_dir = {
            "block": 100, "tx": "0xcand2", "tx_idx": 6, "log_idx": 11,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 850,
            "a0": 300, "a1": -150, "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(base_trig, cand_same_dir, covered_blocks)
        self.assertFalse(matched)
        self.assertEqual(reason, "same_direction")

        # 3. 负例：同块交易序在前 (frontrun 或先前无关交易)
        cand_earlier = {
            "block": 100, "tx": "0xcand3", "tx_idx": 4, "log_idx": 8,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 980,
            "a0": -200, "a1": 100, "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(base_trig, cand_earlier, covered_blocks)
        self.assertFalse(matched)
        self.assertEqual(reason, "earlier_tx_index")

        # 4. 负例：同块同 tx_idx 但 log_idx 在前
        cand_earlier_log = {
            "block": 100, "tx": "0xcand4", "tx_idx": 5, "log_idx": 9,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 980,
            "a0": -200, "a1": 100, "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(base_trig, cand_earlier_log, covered_blocks)
        self.assertFalse(matched)
        self.assertEqual(reason, "same_or_earlier_log_index")

    def test_pre_state_unknown_rejected(self):
        """
        首条缺少 pre-state 的 Swap 必须判定为 pre_state_unknown 并拒绝假匹配
        """
        trig_no_pre = {
            "block": 100, "tx": "0xtrig_first", "tx_idx": 1, "log_idx": 1,
            "from": "0xalice", "pool": "0xpool1",
            "pre_state_known": False,
            "pre_sqrtP": None,
            "sqrtP": 900, "a0": 1000, "a1": -500
        }
        cand = {
            "block": 100, "tx": "0xcand", "tx_idx": 2, "log_idx": 2,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 980,
            "a0": -200, "a1": 100, "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(trig_no_pre, cand, {100})
        self.assertFalse(matched)
        self.assertEqual(reason, "pre_state_unknown")

    def test_block_gap_and_uncovered_rejected(self):
        """
        测试下一块不在覆盖集合中 (跨块 gap)
        """
        base_trig = {
            "block": 100, "tx": "0xtrig", "tx_idx": 5, "log_idx": 10,
            "from": "0xalice", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 1000, "sqrtP": 900,
            "a0": 1000, "a1": -500
        }
        cand_next_block = {
            "block": 101, "tx": "0xcand", "tx_idx": 2, "log_idx": 2,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 980,
            "a0": -200, "a1": 100, "gas_used": 100000, "gas_price": 20000000
        }
        # 区块 101 未覆盖
        matched, reason, _ = match_backrun_candidate(base_trig, cand_next_block, {100})
        self.assertFalse(matched)
        self.assertEqual(reason, "next_block_not_covered")

        # 跨越 >1 块
        cand_far_block = {
            "block": 102, "tx": "0xcand", "tx_idx": 2, "log_idx": 2,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 900, "sqrtP": 980,
            "a0": -200, "a1": 100, "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(base_trig, cand_far_block, {100, 101, 102})
        self.assertFalse(matched)
        self.assertEqual(reason, "out_of_lag_window")

    def test_pricing_and_unknown_handling(self):
        pool_meta = {
            "0xusdg_pool": {"pool": "0xusdg_pool", "symbol0": "WETH", "symbol1": "USDG"},
            "0xusde_pool": {"pool": "0xusde_pool", "symbol0": "USDe", "symbol1": "WETH"},
            "0xunpriced_pool": {"pool": "0xunpriced_pool", "symbol0": "AI", "symbol1": "ROBINPEPE"}
        }

        # 1. USDG 6 decimals assumed USD
        swap_usdg = {"pool": "0xusdg_pool", "a0": -1000000000000000000, "a1": 5000000000}
        p1 = compute_swap_pricing(swap_usdg, pool_meta)
        self.assertEqual(p1["pricing_tier"], "assumed_usd")
        self.assertEqual(p1["assumed_usd"], 5000.0)
        self.assertIn("unverified token decimals heuristic", p1["reason"])

        # 2. USDe 18 decimals assumed USD
        swap_usde = {"pool": "0xusde_pool", "a0": 3000000000000000000000, "a1": -1000000000000000000}
        p2 = compute_swap_pricing(swap_usde, pool_meta)
        self.assertEqual(p2["pricing_tier"], "assumed_usd")
        self.assertEqual(p2["assumed_usd"], 3000.0)

        # 3. 未知代币对：无硬编码 ETH 2500，返回 unknown 及具体原因
        swap_unknown = {"pool": "0xunpriced_pool", "a0": 1000, "a1": -2000}
        p3 = compute_swap_pricing(swap_unknown, pool_meta)
        self.assertEqual(p3["pricing_tier"], "unknown")
        self.assertIsNone(p3["assumed_usd"])
        self.assertIn("无法折算，原因是", p3["reason"])

    def test_degenerate_detection(self):
        # 样本过小 (n_triggers < 10) 显式触发 DEGENERATE
        tier, reason, is_deg = assemble_decision(n_triggers=5, triggers_next_covered=3, n_backruns=2, lag0_count=1, lag1_count=1, unique_execs=1)
        self.assertTrue(is_deg)
        self.assertIn("DEGENERATE", reason)

        # 正常样本量
        tier2, reason2, is_deg2 = assemble_decision(n_triggers=56, triggers_next_covered=51, n_backruns=17, lag0_count=9, lag1_count=8, unique_execs=15)
        self.assertFalse(is_deg2)
        self.assertEqual(tier2, "低成本待命")
        self.assertIn("56 笔", reason2)
        self.assertIn("17 对", reason2)
        self.assertIn("15 个", reason2)

    def test_global_log_index_extraction_and_empty_blocks(self):
        """
        验证真实 receipt 中提取的 logIndex 是 log['logIndex'] (如 0x2e -> 46)，
        而不是交易内 enumerate 序号 (例如第 3 个 log 为 2)。
        同时验证空 receipt 块被正确记录到 coverage 中。
        """
        with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".jsonl") as tf1:
            dummy_swap_data = "0x" + "0"*64 + "0"*64 + "0"*63 + "1" + "0"*64 + "0"*64
            line1 = json.dumps([
                'eth_getBlockReceipts["0x4b75dd8"]',
                [{
                    "status": "0x1",
                    "transactionHash": "0x4eee62c7bbc2cb5d8ef7541e419ad940658dbd3e6a848b42c2483462e5db2953",
                    "from": "0x9afbd80ab1069792a5e1abbb384f43f02bc71593",
                    "transactionIndex": "0xf",
                    "gasUsed": "0x1f598",
                    "effectiveGasPrice": "0x17597c0",
                    "logs": [
                        {"address": "0xother", "topics": ["0x1111"], "logIndex": "0x2c", "data": "0x"},
                        {"address": "0xother", "topics": ["0x2222"], "logIndex": "0x2d", "data": "0x"},
                        {
                            "address": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                            "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
                            "logIndex": "0x2e",
                            "data": dummy_swap_data
                        }
                    ]
                }]
            ])
            # 空块测试
            line_empty = json.dumps(['eth_getBlockReceipts["0x4b75dd9"]', []])
            tf1.write(line1 + "\n" + line_empty + "\n")
            tf1_path = tf1.name

        with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".jsonl") as tf2:
            tf2_path = tf2.name

        swaps, blocks, conflicts, cov = parse_and_deduplicate_receipts(tf1_path, tf2_path)
        self.assertEqual(len(swaps), 1)
        key = list(swaps.keys())[0]
        # 验证 logIndex 是 46 (0x2e) 而不是交易内 enum 索引 2
        self.assertEqual(key[2], 46)
        self.assertEqual(swaps[key]["log_idx"], 46)
        self.assertEqual(cov["empty_receipt_blocks_count"], 1)

    def test_cache_dedup_and_conflicts(self):
        """
        测试两个重叠缓存去重与冲突检测：
        当存在冲突记录时，记录被剔除且不被 confirmed。
        """
        dummy_swap1 = "0x" + "0"*64 + "0"*64 + f"{1000:064x}" + "0"*64 + "0"*64
        dummy_swap2 = "0x" + "0"*64 + "0"*64 + f"{2000:064x}" + "0"*64 + "0"*64

        item1 = json.dumps([
            'eth_getBlockReceipts["0x100"]',
            [{
                "status": "0x1",
                "transactionHash": "0xdup_tx",
                "from": "0xsender",
                "transactionIndex": "0x1",
                "gasUsed": "0x5208",
                "gasPrice": "0x1",
                "logs": [{
                    "address": "0xpool",
                    "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
                    "logIndex": "0x1",
                    "data": dummy_swap1
                }]
            }]
        ])

        # 冲突项：同一 (block, tx, logIndex) 但 sqrtP 不同
        item_conflict = json.dumps([
            'eth_getBlockReceipts["0x100"]',
            [{
                "status": "0x1",
                "transactionHash": "0xdup_tx",
                "from": "0xsender",
                "transactionIndex": "0x1",
                "gasUsed": "0x5208",
                "gasPrice": "0x1",
                "logs": [{
                    "address": "0xpool",
                    "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
                    "logIndex": "0x1",
                    "data": dummy_swap2
                }]
            }]
        ])

        with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".jsonl") as f1, \
             tempfile.NamedTemporaryFile("w+", delete=False, suffix=".jsonl") as f2:
            f1.write(item1 + "\n")
            f2.write(item_conflict + "\n")
            f1_path = f1.name
            f2_path = f2.name

        swaps, blocks, conflicts, cov = parse_and_deduplicate_receipts(f1_path, f2_path)
        # 冲突项已被彻底从 swaps 剔除，不被 confirmed
        self.assertEqual(len(swaps), 0)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(cov["conflicted_swaps_excluded_count"], 1)
        self.assertEqual(conflicts[0]["existing"]["sqrtP"], 1000)
        self.assertEqual(conflicts[0]["incoming"]["sqrtP"], 2000)

    # ---------------- 生产 analyze 小数据 E2E 新增测试 ----------------

    def test_e2e_production_analyze_gap_invalidation(self):
        """
        生产 analyze 小数据 E2E 测试：跨 gap 门禁禁止
        构造 block 100 有 swap1，block 105 有 swap2 (中间 101-104 未覆盖)。
        生产 analyze 必须将 swap2 的前态判定为未知 (across gap invalidated)，拒绝假匹配。
        """
        pool_addr = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
        dummy_pools = {"top50_by_24h": [{"pool": pool_addr, "symbol0": "USDG", "symbol1": "WETH"}]}

        swap1_data = "0x" + f"{10000000000:064x}" + f"{((1<<256)-500):064x}" + f"{4102345:064x}" + "0"*64 + "0"*64
        swap2_data = "0x" + f"{((1<<256)-5000000000):064x}" + f"{200:064x}" + f"{4102000:064x}" + "0"*64 + "0"*64

        item1 = json.dumps([
            'eth_getBlockReceipts["0x64"]', # block 100
            [{
                "status": "0x1", "transactionHash": "0xtx1", "from": "0xalice", "transactionIndex": "0x1",
                "gasUsed": "0x5208", "gasPrice": "0x1",
                "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x1", "data": swap1_data}]
            }]
        ])
        item2 = json.dumps([
            'eth_getBlockReceipts["0x69"]', # block 105 (跨 gap)
            [{
                "status": "0x1", "transactionHash": "0xtx2", "from": "0xbob", "transactionIndex": "0x1",
                "gasUsed": "0x5208", "gasPrice": "0x1",
                "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x1", "data": swap2_data}]
            }]
        ])

        with tempfile.TemporaryDirectory() as tmpdir:
            c1 = os.path.join(tmpdir, "c1.jsonl")
            c2 = os.path.join(tmpdir, "c2.jsonl")
            pj = os.path.join(tmpdir, "pools.json")
            out = os.path.join(tmpdir, "out")
            with open(c1, "w") as fp: fp.write(item1 + "\n" + item2 + "\n")
            with open(c2, "w") as fp: pass
            with open(pj, "w") as fp: json.dump(dummy_pools, fp)

            summary, pairs = analyze(out_dir=out, tactics_cache=c1, revenue_cache=c2, pools_json=pj)
            self.assertEqual(summary["swaps_across_gap_invalidated"], 1)
            self.assertEqual(len(pairs), 0)

    def test_e2e_production_analyze_continuous_empty_blocks_allowed(self):
        """
        生产 analyze 小数据 E2E 测试：跨连续空块允许延续前态
        构造 block 100 有基准 swap0；block 101 为被覆盖的空块；
        block 102 有大额 trigger 与回补 candidate。
        验证跨连续覆盖空块时前态成功恢复，并正确检出有效回补。
        """
        pool_addr = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
        dummy_pools = {"top50_by_24h": [{"pool": pool_addr, "symbol0": "USDG", "symbol1": "WETH"}]}

        swap0_data = "0x" + f"{1000000:064x}" + f"{((1<<256)-100):064x}" + f"{1000:064x}" + "0"*64 + "0"*64
        swap_trig_data = "0x" + f"{10000000000:064x}" + f"{((1<<256)-500):064x}" + f"{900:064x}" + "0"*64 + "0"*64
        swap_cand_data = f"0x{((1<<256)-5000000000):064x}{200:064x}{980:064x}" + "0"*64 + "0"*64

        item0 = json.dumps([
            'eth_getBlockReceipts["0x64"]', # block 100
            [{
                "status": "0x1", "transactionHash": "0xtx0", "from": "0xuser0", "transactionIndex": "0x1",
                "gasUsed": "0x5208", "gasPrice": "0x1",
                "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x1", "data": swap0_data}]
            }]
        ])
        item_empty = json.dumps(['eth_getBlockReceipts["0x65"]', []]) # block 101: 覆盖但无交易
        item_trig_cand = json.dumps([
            'eth_getBlockReceipts["0x66"]', # block 102
            [
                {
                    "status": "0x1", "transactionHash": "0xtrig", "from": "0xalice", "transactionIndex": "0x1",
                    "gasUsed": "0x5208", "gasPrice": "0x1",
                    "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x1", "data": swap_trig_data}]
                },
                {
                    "status": "0x1", "transactionHash": "0xcand", "from": "0xbob", "transactionIndex": "0x2",
                    "gasUsed": "0x5208", "gasPrice": "0x1",
                    "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x2", "data": swap_cand_data}]
                }
            ]
        ])

        with tempfile.TemporaryDirectory() as tmpdir:
            c1 = os.path.join(tmpdir, "c1.jsonl")
            c2 = os.path.join(tmpdir, "c2.jsonl")
            pj = os.path.join(tmpdir, "pools.json")
            out = os.path.join(tmpdir, "out")
            with open(c1, "w") as fp: fp.write(item0 + "\n" + item_empty + "\n" + item_trig_cand + "\n")
            with open(c2, "w") as fp: pass
            with open(pj, "w") as fp: json.dump(dummy_pools, fp)

            summary, pairs = analyze(out_dir=out, tactics_cache=c1, revenue_cache=c2, pools_json=pj)
            # block 102 的 trig 其前态跨越了被覆盖的空块 101，因此前态成功恢复为 block 100 的 sqrtP (1000)
            self.assertEqual(summary["swaps_across_gap_invalidated"], 0)
            self.assertEqual(len(pairs), 1)
            self.assertEqual(pairs[0]["trig_pre_sqrtP"], 1000)
            self.assertEqual(pairs[0]["trig_post_sqrtP"], 900)
            self.assertEqual(pairs[0]["back_post_sqrtP"], 980)
            self.assertEqual(pairs[0]["reversion_type"], "partial_reversion")

    def test_e2e_candidate_pre_state_unknown_rejected(self):
        """
        生产 candidate 前态未知或 None 拒绝测试：
        验证当 candidate 自身前态未知时被安全拒绝，且绝不抛出 None 算术异常。
        """
        trig = {
            "block": 100, "tx": "0xtrig", "tx_idx": 1, "log_idx": 1,
            "from": "0xalice", "pool": "0xpool1",
            "pre_state_known": True, "pre_sqrtP": 1000, "sqrtP": 900,
            "a0": 1000, "a1": -500
        }
        cand_no_pre = {
            "block": 100, "tx": "0xcand", "tx_idx": 2, "log_idx": 2,
            "from": "0xbob", "pool": "0xpool1",
            "pre_state_known": False, "pre_sqrtP": None,
            "sqrtP": 980, "a0": -200, "a1": 100,
            "gas_used": 100000, "gas_price": 20000000
        }
        matched, reason, _ = match_backrun_candidate(trig, cand_no_pre, {100})
        self.assertFalse(matched)
        self.assertEqual(reason, "candidate_pre_state_unknown")

    def test_e2e_production_analyze_conflict_not_confirmed(self):
        """
        生产 analyze 小数据 E2E 测试：冲突记录不被 confirmed 且受影响位置被彻底剔除
        输入存在相同 (block, tx, logIndex) 但数据冲突的两份记录。
        生产 analyze 必须检出冲突，剔除该位置，不将其作为有效 swap，且如实报告排除数。
        """
        pool_addr = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
        dummy_pools = {"top50_by_24h": [{"pool": pool_addr, "symbol0": "USDG", "symbol1": "WETH"}]}

        swap_data_v1 = "0x" + f"{1000000:064x}" + f"{((1<<256)-100):064x}" + f"{1000:064x}" + "0"*64 + "0"*64
        swap_data_v2 = "0x" + f"{1000000:064x}" + f"{((1<<256)-100):064x}" + f"{2000:064x}" + "0"*64 + "0"*64

        item1 = json.dumps([
            'eth_getBlockReceipts["0x64"]',
            [{
                "status": "0x1", "transactionHash": "0xconflicted_tx", "from": "0xalice", "transactionIndex": "0x1",
                "gasUsed": "0x5208", "gasPrice": "0x1",
                "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x1", "data": swap_data_v1}]
            }]
        ])
        item2 = json.dumps([
            'eth_getBlockReceipts["0x64"]',
            [{
                "status": "0x1", "transactionHash": "0xconflicted_tx", "from": "0xalice", "transactionIndex": "0x1",
                "gasUsed": "0x5208", "gasPrice": "0x1",
                "logs": [{"address": pool_addr, "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"], "logIndex": "0x1", "data": swap_data_v2}]
            }]
        ])

        with tempfile.TemporaryDirectory() as tmpdir:
            c1 = os.path.join(tmpdir, "c1.jsonl")
            c2 = os.path.join(tmpdir, "c2.jsonl")
            pj = os.path.join(tmpdir, "pools.json")
            out = os.path.join(tmpdir, "out")
            with open(c1, "w") as fp: fp.write(item1 + "\n")
            with open(c2, "w") as fp: fp.write(item2 + "\n")
            with open(pj, "w") as fp: json.dump(dummy_pools, fp)

            summary, pairs = analyze(out_dir=out, tactics_cache=c1, revenue_cache=c2, pools_json=pj)
            self.assertEqual(summary["conflicts_count"], 1)
            self.assertEqual(summary["conflicted_swaps_excluded_count"], 1)
            self.assertEqual(summary["total_unique_swaps"], 0)
            self.assertEqual(len(pairs), 0)

if __name__ == "__main__":
    unittest.main()
