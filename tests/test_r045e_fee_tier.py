#!/usr/bin/env python3
"""
Unit tests for R045e Cross-Fee Tier Arbitrage Analysis (小返修严证版).
All synthetic test data is strictly isolated from real research data.

测试覆盖范围:
原 14 项严格规则:
1. 完整真实 ABI 正例双向 V3/V4 (带测试 fixture proof，验证 VERIFIED_CROSS_FEE_PATTERN)
2. wrong manager (0xcccc... 拦截进入 UNKNOWN_PARSE failclosed)
3. short data / topics 不足 (topics 2 或 data 2 words 拦截进入 UNKNOWN_PARSE failclosed)
4. None hook / 缺失 hook 严格排除
5. 动态 fee flag 与 Algebra (0x19b472...) 排除与 failclosed 触发
6. V2 fee 0 未证排除 (不混入主模式，只能进候选附录)
7. token0 顺序相反正确按真实地址对齐
8. 同符号两资产非 swap 拦截 (invalid internal swap)
9. 重复 logs 去重与内容冲突检测 (冲突触发 UNKNOWN_PARSE)
10. cache key 变体解析
11. missing gas UNKNOWN 测试 (不可自动当 0)
12. 零样本低成本待命 (且 degenerate=True, 绝不 ABANDON)
13. n=1 DEGENERATE 测试 (排除出总裁决)
14. 生产 decoder 真实双向单测

新增 Counterexamples 与返修断言:
15. Counterexample: load_receipts_from_rpc_cache 非 list error dict 绝对不计入 complete_blocks (complete=0)，空 list 计入完整块 (complete=1, empty=1)
16. Counterexample: Failclosed 门控——2条正常Swap + 1条 malformed 第三Swap (如伪manager/Algebra/截断)，整笔交易严格 UNKNOWN_PARSE，绝不冒充 2 池
17. Counterexample: Receipt source conflict 严格隔离受影响 hash，不采用 first/last wins，隔离后不进入主分析
18. Counterexample: Fee Proof Gate 缺证降级——未注入 primary proof 时，正例交易默认降级为 CANDIDATE_CROSS_FEE_METADATA_UNVERIFIED，严格 verified=0
19. Counterexample: 经济判据严分——candidate=175, verified=0 时裁决为【低成本待命】，显式标 DEGENERATE=True，绝不放弃
"""

import os
import json
import tempfile
import unittest
import hashlib
from tools.r045e_fee_tier_analysis import (
    analyze_cross_fee_strict,
    parse_receipt_swaps_strict,
    deduplicate_receipt_logs,
    parse_block_number_from_key,
    load_receipts_from_rpc_cache,
    evaluate_decision_and_narrative,
    verify_static_fee_proof,
    RH_POOL_MANAGER,
    TOPIC_V4_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_ALGEBRA_SWAP,
    TOPIC_V2_SWAP,
    TOPIC_TRANSFER,
    DYNAMIC_FEE_FLAG,
    ZERO_ADDR,
    s256,
    s128
)

def to_hex256(val: int) -> str:
    val_u = val if val >= 0 else val + 2**256
    return f"{val_u:064x}"

def make_v4_data(amount0: int, amount1: int, sqrtPriceX96: int = 1000, liquidity: int = 500, tick: int = 10, exec_fee: int = 3000) -> str:
    return "0x" + to_hex256(amount0) + to_hex256(amount1) + to_hex256(sqrtPriceX96) + to_hex256(liquidity) + to_hex256(tick) + to_hex256(exec_fee)

def make_v3_data(amount0: int, amount1: int, sqrtPriceX96: int = 1000, liquidity: int = 500, tick: int = 10) -> str:
    return "0x" + to_hex256(amount0) + to_hex256(amount1) + to_hex256(sqrtPriceX96) + to_hex256(liquidity) + to_hex256(tick)

def make_v2_data(amount0In: int, amount1In: int, amount0Out: int, amount1Out: int) -> str:
    return "0x" + to_hex256(amount0In) + to_hex256(amount1In) + to_hex256(amount0Out) + to_hex256(amount1Out)

def make_test_fee_proof(pool_id: str, fee: int, tmp_dir: str) -> tuple[dict, str]:
    content = f"OFFICIAL_INITIALIZE_PROOF_{pool_id}_{fee}".encode("utf-8")
    sha = hashlib.sha256(content).hexdigest()
    path = os.path.join(tmp_dir, f"proof_{pool_id[-8:]}.bin")
    with open(path, "wb") as f:
        f.write(content)
    proof = {
        "primary_source_path": path,
        "primary_source_sha256": sha,
        "pool_id": pool_id.lower(),
        "expected_static_fee": fee,
        "semantic_type": "OFFICIAL_INITIALIZE_PROOF"
    }
    return proof, path

class TestR045eFeeTierStrict(unittest.TestCase):
    def setUp(self):
        self.tok_a = "0x1111111111111111111111111111111111111111"
        self.tok_b = "0x2222222222222222222222222222222222222222"
        self.tok_c = "0x3333333333333333333333333333333333333333"
        self.eoa = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        self.contract = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_full_abi_v3_v4_positive_verified(self):
        """1. 完整真实 ABI 正例双向 V3/V4 (带测试 fixture proof，验证 VERIFIED_CROSS_FEE_PATTERN)"""
        p_v4 = "0x4444444444444444444444444444444444444444444444444444444444444444"
        p_v3 = "0x3333333333333333333333333333333333333333"
        registry = {
            p_v4: [self.tok_a, self.tok_b, "uniswap_v4", 500, ZERO_ADDR, RH_POOL_MANAGER],
            p_v3: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        proof_v4, _ = make_test_fee_proof(p_v4, 500, self.temp_dir.name)
        proof_v3, _ = make_test_fee_proof(p_v3, 3000, self.temp_dir.name)
        fee_proofs = {p_v4.lower(): proof_v4, p_v3.lower(): proof_v3}

        log_v4 = {
            "address": RH_POOL_MANAGER,
            "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v4_data(-100, 200, exec_fee=500),
            "logIndex": "0x1"
        }
        log_v3 = {
            "address": p_v3,
            "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v3_data(-100, 210),
            "logIndex": "0x2"
        }
        receipt = {
            "transactionHash": "0xtx_pos_01",
            "status": "0x1",
            "from": self.eoa,
            "to": self.contract,
            "blockNumber": "0x10",
            "transactionIndex": "0x1",
            "gasUsed": "0x5000",
            "effectiveGasPrice": "0x10",
            "logs": [log_v4, log_v3]
        }
        res = analyze_cross_fee_strict({"0xtx_pos_01": receipt}, registry, fee_proof_registry=fee_proofs)
        self.assertEqual(res["verified_tx_count"], 1)
        self.assertEqual(res["exact_amount_match_count"], 1)
        rec = res["verified_txs"][0]
        self.assertEqual(rec["pattern"], "VERIFIED_CROSS_FEE_PATTERN")
        self.assertEqual(rec["exact_amount_match"], True)
        self.assertEqual(rec["matched_leg"], self.tok_a)
        self.assertEqual(rec["pool1_reg_fee"], 500)
        self.assertEqual(rec["pool1_exec_fee"], 500)
        self.assertEqual(rec["pool2_reg_fee"], 3000)

    def test_wrong_manager_rejected(self):
        """2. wrong manager: 0xcccc... 必须被 ABI Gate 拦截，整笔交易 failclosed"""
        fake_manager = "0xcccccccccccccccccccccccccccccccccccccccc"
        p_v4 = "0x4444444444444444444444444444444444444444444444444444444444444444"
        registry = {
            p_v4: [self.tok_a, self.tok_b, "uniswap_v4", 500, ZERO_ADDR, fake_manager]
        }
        log = {
            "address": fake_manager,
            "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v4_data(-100, 200),
            "logIndex": "0x1"
        }
        swaps, _, warnings = parse_receipt_swaps_strict({"logs": [log]}, registry)
        self.assertEqual(len(swaps), 0)
        self.assertTrue(any(w["type"] == "v4_untrusted_manager" for w in warnings))

        # 验证进入 analyze_cross_fee_strict 时被 failclosed 隔离
        res = analyze_cross_fee_strict({"0xtx_fake_pm": {"status": "0x1", "logs": [log]}}, registry)
        self.assertEqual(res["candidate_cross_fee_tx_count"], 0)
        self.assertEqual(res["verified_tx_count"], 0)
        self.assertEqual(res["rejection_counters"].get("unknown_parse_warning", 0), 1)

    def test_short_data_and_topics_rejected(self):
        """3. short data / topics 不足: topics 2 或 data 2 words 拦截并 failclosed"""
        p_v4 = "0x4444444444444444444444444444444444444444444444444444444444444444"
        registry = {p_v4: [self.tok_a, self.tok_b, "uniswap_v4", 500, ZERO_ADDR, RH_POOL_MANAGER]}
        
        # 缺少 topic2
        log_short_topics = {
            "address": RH_POOL_MANAGER,
            "topics": [TOPIC_V4_SWAP, p_v4],
            "data": make_v4_data(-100, 200),
            "logIndex": "0x1"
        }
        swaps, _, warnings = parse_receipt_swaps_strict({"logs": [log_short_topics]}, registry)
        self.assertEqual(len(swaps), 0)
        self.assertTrue(any(w["type"] == "v4_malformed_topics" for w in warnings))

        # 截断 data (仅 2 words)
        log_short_data = {
            "address": RH_POOL_MANAGER,
            "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]],
            "data": "0x" + to_hex256(-100) + to_hex256(200),
            "logIndex": "0x2"
        }
        swaps, _, warnings = parse_receipt_swaps_strict({"logs": [log_short_data]}, registry)
        self.assertEqual(len(swaps), 0)
        self.assertTrue(any(w["type"] == "v4_short_data" for w in warnings))

    def test_none_hook_and_missing_hook_rejected(self):
        """4. None hook / 缺失 hook 严格排除，不可视为 zero hook"""
        p_v4_1 = "0x4444444444444444444444444444444444444444444444444444444444444441"
        p_v4_2 = "0x4444444444444444444444444444444444444444444444444444444444444442"
        registry = {
            p_v4_1: [self.tok_a, self.tok_b, "uniswap_v4", 500, None, RH_POOL_MANAGER],
            p_v4_2: [self.tok_a, self.tok_b, "uniswap_v4", 3000, ZERO_ADDR, RH_POOL_MANAGER]
        }
        receipt = {
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [
                {"address": RH_POOL_MANAGER, "topics": [TOPIC_V4_SWAP, p_v4_1, "0x000000000000000000000000" + self.eoa[2:]], "data": make_v4_data(-100, 200), "logIndex": "0x1"},
                {"address": RH_POOL_MANAGER, "topics": [TOPIC_V4_SWAP, p_v4_2, "0x000000000000000000000000" + self.eoa[2:]], "data": make_v4_data(100, -205), "logIndex": "0x2"},
            ]
        }
        res = analyze_cross_fee_strict({"0xtx": receipt}, registry)
        self.assertEqual(res["verified_tx_count"], 0)
        self.assertEqual(res["rejection_counters"].get("hook_or_dynamic", 0), 1)

    def test_dynamic_fee_and_algebra_excluded(self):
        """5. 动态 fee flag 与 Algebra (0x19b472...) 排除"""
        # Algebra 测试
        p_algebra = "0xalgebra1111111111111111111111111111111111"
        registry_alg = {p_algebra: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]}
        log_alg = {
            "address": p_algebra,
            "topics": [TOPIC_ALGEBRA_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v3_data(100, -100),
            "logIndex": "0x1"
        }
        swaps, _, warnings = parse_receipt_swaps_strict({"logs": [log_alg]}, registry_alg)
        self.assertEqual(len(swaps), 0)
        self.assertTrue(any(w["type"] == "algebra_swap_excluded" for w in warnings))

        # Dynamic fee flag 测试
        p_dyn = "0x4444444444444444444444444444444444444444444444444444444444444443"
        p_v4_norm = "0x4444444444444444444444444444444444444444444444444444444444444444"
        registry_dyn = {
            p_dyn: [self.tok_a, self.tok_b, "uniswap_v4", 500 | DYNAMIC_FEE_FLAG, ZERO_ADDR, RH_POOL_MANAGER],
            p_v4_norm: [self.tok_a, self.tok_b, "uniswap_v4", 3000, ZERO_ADDR, RH_POOL_MANAGER]
        }
        receipt = {
            "status": "0x1",
            "logs": [
                {"address": RH_POOL_MANAGER, "topics": [TOPIC_V4_SWAP, p_dyn, "0x000000000000000000000000" + self.eoa[2:]], "data": make_v4_data(-100, 200), "logIndex": "0x1"},
                {"address": RH_POOL_MANAGER, "topics": [TOPIC_V4_SWAP, p_v4_norm, "0x000000000000000000000000" + self.eoa[2:]], "data": make_v4_data(100, -205), "logIndex": "0x2"},
            ]
        }
        res = analyze_cross_fee_strict({"0xtx": receipt}, registry_dyn)
        self.assertEqual(res["verified_tx_count"], 0)
        self.assertEqual(res["rejection_counters"].get("hook_or_dynamic", 0), 1)

    def test_v2_fee0_unproven_excluded_to_appendix(self):
        """6. V2 fee 0 占位值排除出主模式，单列到候选附录 UNKNOWN"""
        p_v2 = "0x0a7e371fb2b3232cd0742c0cc6fd31042b46ad8f"
        p_v3 = "0xc54c8ba611111111111111111111111111111111"
        registry = {
            p_v2: [self.tok_a, self.tok_b, "other_v2_factory_0xc802a440", 0, "", "0xc802a440559cee8a66e2023403d34be9084a720e"],
            p_v3: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        receipt = {
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [
                {"address": p_v2, "topics": [TOPIC_V2_SWAP, "0x000000000000000000000000" + self.eoa[2:], "0x000000000000000000000000" + self.contract[2:]], "data": make_v2_data(100, 0, 0, 200), "logIndex": "0x1"},
                {"address": p_v3, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(100, -200), "logIndex": "0x2"},
            ]
        }
        res = analyze_cross_fee_strict({"0xtx_v2": receipt}, registry)
        self.assertEqual(res["verified_tx_count"], 0)
        self.assertEqual(res["v2_candidate_appendix_count"], 1)
        self.assertEqual(res["rejection_counters"].get("v2_excluded_to_appendix", 0), 1)

    def test_token0_reverse_order_alignment(self):
        """7. token0 顺序相反池按真实地址正确对齐 (带 fixture proof 验证 VERIFIED)"""
        p1 = "0xpool_111111111111111111111111111111111111"
        p2 = "0xpool_222222222222222222222222222222222222"
        registry = {
            p1: [self.tok_a, self.tok_b, "uniswap_v3", 500, ZERO_ADDR, None],
            p2: [self.tok_b, self.tok_a, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        proof1, _ = make_test_fee_proof(p1, 500, self.temp_dir.name)
        proof2, _ = make_test_fee_proof(p2, 3000, self.temp_dir.name)
        fee_proofs = {p1.lower(): proof1, p2.lower(): proof2}

        receipt = {
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [
                {"address": p1, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(100, -200), "logIndex": "0x1"},
                {"address": p2, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(200, -105), "logIndex": "0x2"},
            ]
        }
        res = analyze_cross_fee_strict({"0xtx_rev": receipt}, registry, fee_proof_registry=fee_proofs)
        self.assertEqual(res["verified_tx_count"], 1)
        self.assertEqual(res["exact_amount_match_count"], 1)
        rec = res["verified_txs"][0]
        self.assertEqual(rec["matched_leg"], self.tok_b)

    def test_same_sign_assets_rejected(self):
        """8. 同符号两资产非 swap: 单池内同号或为 0 拦截"""
        p1 = "0xpool_111111111111111111111111111111111111"
        p2 = "0xpool_222222222222222222222222222222222222"
        registry = {
            p1: [self.tok_a, self.tok_b, "uniswap_v3", 500, ZERO_ADDR, None],
            p2: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        receipt = {
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [
                {"address": p1, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(100, 100), "logIndex": "0x1"},
                {"address": p2, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(-100, 200), "logIndex": "0x2"},
            ]
        }
        res = analyze_cross_fee_strict({"0xtx_bad_sign": receipt}, registry)
        self.assertEqual(res["verified_tx_count"], 0)
        self.assertEqual(res["rejection_counters"].get("invalid_internal_swap", 0), 1)

    def test_duplicate_logs_and_conflict_handling(self):
        """9. 重复 logs 去重与冲突检测 (相同去重，冲突整 tx UNKNOWN_PARSE)"""
        log1 = {"address": "0x1111", "topics": ["0xaaaa"], "data": "0x1234", "logIndex": "0x1"}
        log1_dup = {"address": "0x1111", "topics": ["0xaaaa"], "data": "0x1234", "logIndex": "0x1"}
        log1_conflict = {"address": "0x2222", "topics": ["0xbbbb"], "data": "0x5678", "logIndex": "0x1"}

        deduped, conflicts = deduplicate_receipt_logs([log1, log1_dup])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(len(conflicts), 0)

        deduped_c, conflicts_c = deduplicate_receipt_logs([log1, log1_conflict])
        self.assertEqual(len(conflicts_c), 1)
        self.assertEqual(conflicts_c[0][1], "log_data_conflict")

    def test_cache_key_variants_and_empty_blocks(self):
        """10. cache key 变体解析"""
        k1 = 'eth_getBlockReceipts["0x4c3ccdf"]'
        k2 = 'eth_getBlockReceipts(79941131)'
        k3 = 'eth_getBlockReceipts["0x10"]'
        self.assertEqual(parse_block_number_from_key(k1), int("0x4c3ccdf", 16))
        self.assertEqual(parse_block_number_from_key(k2), 79941131)
        self.assertEqual(parse_block_number_from_key(k3), 16)

    def test_missing_gas_kept_unknown(self):
        """11. missing gas 保持 UNKNOWN，不可自动为 0"""
        p1 = "0xpool_111111111111111111111111111111111111"
        p2 = "0xpool_222222222222222222222222222222222222"
        registry = {
            p1: [self.tok_a, self.tok_b, "uniswap_v3", 500, ZERO_ADDR, None],
            p2: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        proof1, _ = make_test_fee_proof(p1, 500, self.temp_dir.name)
        proof2, _ = make_test_fee_proof(p2, 3000, self.temp_dir.name)
        fee_proofs = {p1.lower(): proof1, p2.lower(): proof2}

        receipt = {
            "transactionHash": "0xtx_gas_unk",
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [
                {"address": p1, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(100, -200), "logIndex": "0x1"},
                {"address": p2, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(-100, 205), "logIndex": "0x2"},
            ]
        }
        res = analyze_cross_fee_strict({"0xtx_gas_unk": receipt}, registry, fee_proof_registry=fee_proofs)
        self.assertEqual(res["verified_tx_count"], 1)
        self.assertEqual(res["verified_txs"][0]["gas_used"], "UNKNOWN")
        self.assertEqual(res["verified_txs"][0]["gas_cost_native_wei"], "UNKNOWN")

    def test_zero_sample_verdict_watch_not_abandon(self):
        """12. 零样本低成本待命 (且 degenerate=True, 绝不 ABANDON)"""
        stats_zero = {"verified_cross_fee_tx_count": 0, "candidate_cross_fee_tx_count": 0, "exact_amount_match_count": 0}
        tier, narrative, degenerate = evaluate_decision_and_narrative(stats_zero, is_sampling_discontinuous=True)
        self.assertEqual(tier, "低成本待命")
        self.assertEqual(degenerate, True)
        self.assertNotIn("放弃", tier)

    def test_n1_small_sample_degenerate(self):
        """13. n=1 DEGENERATE 测试 (标退化待审，不混入总裁决)"""
        stats_one = {"verified_cross_fee_tx_count": 1, "candidate_cross_fee_tx_count": 1, "exact_amount_match_count": 1}
        tier, narrative, degenerate = evaluate_decision_and_narrative(stats_one, is_sampling_discontinuous=True)
        self.assertEqual(tier, "低成本待命")
        self.assertEqual(degenerate, True)

    def test_production_decoder_bidirectional(self):
        """14. 生产 decoder 真实双向单测 (V4 negative input positive output / V3 pool 取负)"""
        p_v4 = "0x4444444444444444444444444444444444444444444444444444444444444444"
        p_v3 = "0x3333333333333333333333333333333333333333"
        registry = {
            p_v4: [self.tok_a, self.tok_b, "uniswap_v4", 500, ZERO_ADDR, RH_POOL_MANAGER],
            p_v3: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        # 方向 1
        log1 = {"address": RH_POOL_MANAGER, "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]], "data": make_v4_data(50, -100), "logIndex": "0x1"}
        log2 = {"address": p_v3, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(50, -105), "logIndex": "0x2"}
        swaps, _, _ = parse_receipt_swaps_strict({"logs": [log1, log2]}, registry)
        self.assertEqual(swaps[0]["d0"], 50)
        self.assertEqual(swaps[0]["d1"], -100)
        self.assertEqual(swaps[1]["d0"], -50)
        self.assertEqual(swaps[1]["d1"], 105)

        # 方向 2
        log3 = {"address": RH_POOL_MANAGER, "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]], "data": make_v4_data(-50, 100), "logIndex": "0x3"}
        log4 = {"address": p_v3, "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]], "data": make_v3_data(-50, 95), "logIndex": "0x4"}
        swaps_r, _, _ = parse_receipt_swaps_strict({"logs": [log3, log4]}, registry)
        self.assertEqual(swaps_r[0]["d0"], -50)
        self.assertEqual(swaps_r[0]["d1"], 100)
        self.assertEqual(swaps_r[1]["d0"], 50)
        self.assertEqual(swaps_r[1]["d1"], -95)

    def test_counterexample_rpc_cache_error_dict_not_complete_block(self):
        """15. Counterexample: 非 list error dict 绝对不能加入 complete_blocks, empty list 成功算完整空块"""
        fake_cache = os.path.join(self.temp_dir.name, "cache_error_test.jsonl")
        lines = [
            # 1. error dict: 必须 complete=0, failed_rpc_responses+=1
            json.dumps(['eth_getBlockReceipts["0x123"]', {"error": {"code": -32000, "message": "header not found"}}]),
            # 2. null/None: 必须 complete=0, failed_rpc_responses+=1
            json.dumps(['eth_getBlockReceipts["0x124"]', None]),
            # 3. 成功空 list: complete=1, empty_complete_blocks=1
            json.dumps(['eth_getBlockReceipts["0x125"]', []]),
            # 4. 成功有效 list: complete=1
            json.dumps(['eth_getBlockReceipts["0x126"]', [{"transactionHash": "0xaaa", "blockNumber": "0x126"}]])
        ]
        with open(fake_cache, "w") as f:
            f.write("\n".join(lines) + "\n")

        res = load_receipts_from_rpc_cache([fake_cache])
        self.assertNotIn(int("0x123", 16), res["complete_blocks"])
        self.assertNotIn(int("0x124", 16), res["complete_blocks"])
        self.assertIn(int("0x125", 16), res["complete_blocks"])
        self.assertIn(int("0x125", 16), res["empty_blocks"])
        self.assertIn(int("0x126", 16), res["complete_blocks"])
        self.assertEqual(res["audit"]["total_complete_blocks"], 2)
        self.assertEqual(res["audit"]["empty_complete_blocks"], 1)
        self.assertEqual(res["failed_rpc_responses"], 2)

    def test_counterexample_failclosed_malformed_third_swap(self):
        """16. Counterexample: 2条正常Swap + 1条坏Swap，整tx严格 UNKNOWN_PARSE，绝不冒充 2 池"""
        p_v4 = "0x4444444444444444444444444444444444444444444444444444444444444444"
        p_v3 = "0x3333333333333333333333333333333333333333"
        fake_manager = "0xcccccccccccccccccccccccccccccccccccccccc"
        registry = {
            p_v4: [self.tok_a, self.tok_b, "uniswap_v4", 500, ZERO_ADDR, RH_POOL_MANAGER],
            p_v3: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        log_good1 = {
            "address": RH_POOL_MANAGER,
            "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v4_data(-100, 200, exec_fee=500),
            "logIndex": "0x1"
        }
        log_good2 = {
            "address": p_v3,
            "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v3_data(-100, 200),
            "logIndex": "0x2"
        }
        log_bad_third = {
            "address": fake_manager, # 坏 manager
            "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v4_data(50, -50),
            "logIndex": "0x3"
        }
        receipt = {
            "transactionHash": "0xtx_with_bad_third",
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [log_good1, log_good2, log_bad_third]
        }
        res = analyze_cross_fee_strict({"0xtx_with_bad_third": receipt}, registry)
        self.assertEqual(res["candidate_cross_fee_tx_count"], 0)
        self.assertEqual(res["verified_tx_count"], 0)
        self.assertEqual(res["rejection_counters"].get("unknown_parse_warning", 0), 1)
        self.assertEqual(len(res["unknown_parse_txs"]), 1)

    def test_counterexample_receipt_source_conflict_isolated(self):
        """17. Counterexample: 收据源冲突隔离受影响 hash，不采用 first/last wins 冒充正常分析"""
        fake_cache = os.path.join(self.temp_dir.name, "cache_conflict_test.jsonl")
        r_block = {"transactionHash": "0xconflicted_tx", "blockNumber": "0x10", "status": "0x1", "gasUsed": "0x100"}
        r_single = {"transactionHash": "0xconflicted_tx", "blockNumber": "0x10", "status": "0x1", "gasUsed": "0x200"} # 内容冲突
        lines = [
            json.dumps(['eth_getBlockReceipts["0x10"]', [r_block]]),
            json.dumps(['eth_getTransactionReceipt["0xconflicted_tx"]', r_single])
        ]
        with open(fake_cache, "w") as f:
            f.write("\n".join(lines) + "\n")

        res_loader = load_receipts_from_rpc_cache([fake_cache])
        self.assertIn("0xconflicted_tx", res_loader["conflict_hashes"])
        self.assertNotIn("0xconflicted_tx", res_loader["receipts_by_hash"])
        self.assertEqual(res_loader["audit"]["conflict_hashes_count"], 1)

        # 验证分析器接收隔离集合并剔除
        res_analysis = analyze_cross_fee_strict(
            res_loader["all_receipts_raw"],
            {},
            isolated_conflict_hashes=res_loader["conflict_hashes"]
        )
        self.assertEqual(res_analysis["rejection_counters"].get("receipt_source_conflict_isolated", 0), 1)

    def test_counterexample_fee_proof_gate_missing_downgraded_to_candidate(self):
        """18. Counterexample: 缺乏 Primary Proof 默认降级为 CANDIDATE，严格 VERIFIED=0，证据 UNKNOWN"""
        p_v4 = "0x4444444444444444444444444444444444444444444444444444444444444444"
        p_v3 = "0x3333333333333333333333333333333333333333"
        registry = {
            p_v4: [self.tok_a, self.tok_b, "uniswap_v4", 500, ZERO_ADDR, RH_POOL_MANAGER],
            p_v3: [self.tok_a, self.tok_b, "uniswap_v3", 3000, ZERO_ADDR, None]
        }
        log_v4 = {
            "address": RH_POOL_MANAGER,
            "topics": [TOPIC_V4_SWAP, p_v4, "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v4_data(-100, 200, exec_fee=500),
            "logIndex": "0x1"
        }
        log_v3 = {
            "address": p_v3,
            "topics": [TOPIC_V3_SWAP, "0x000000000000000000000000" + self.contract[2:], "0x000000000000000000000000" + self.eoa[2:]],
            "data": make_v3_data(-100, 210),
            "logIndex": "0x2"
        }
        receipt = {
            "transactionHash": "0xtx_unverified_fee",
            "status": "0x1",
            "from": self.eoa, "to": self.contract,
            "logs": [log_v4, log_v3]
        }
        # 不传 fee_proof_registry (模拟真实离线数据缺证环境)
        res = analyze_cross_fee_strict({"0xtx_unverified_fee": receipt}, registry, fee_proof_registry=None)
        self.assertEqual(res["verified_tx_count"], 0) # 严格 VERIFIED=0
        self.assertEqual(res["candidate_cross_fee_tx_count"], 1) # 保留候选
        cand = res["candidate_txs"][0]
        self.assertEqual(cand["pattern"], "CANDIDATE_CROSS_FEE_METADATA_UNVERIFIED")
        self.assertEqual(cand["fee_proof_status"], "UNKNOWN")

    def test_counterexample_economic_decision_candidate_vs_verified_degenerate(self):
        """19. Counterexample: 候选模式 n=175 但已验证 n=0 状态下，必须 LOW_COST_STANDBY + DEGENERATE=True"""
        stats = {
            "candidate_cross_fee_tx_count": 175,
            "candidate_exact_amount_match_count": 173,
            "verified_cross_fee_tx_count": 0,
            "exact_amount_match_count": 0
        }
        tier, narrative, degenerate = evaluate_decision_and_narrative(stats, is_sampling_discontinuous=True)
        self.assertEqual(tier, "低成本待命")
        self.assertEqual(degenerate, True)
        self.assertNotIn("放弃", tier)
        self.assertIn("DEGENERATE=True", narrative)

if __name__ == "__main__":
    unittest.main()
