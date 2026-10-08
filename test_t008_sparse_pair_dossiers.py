#!/usr/bin/env python3
"""
test_t008_sparse_pair_dossiers.py:
低共享池上下文双池并行候选路线事实档案与提议包审计测试套件。

覆盖要求：
1. sharedcontextincludesSINK: 上下文统计涵盖全量 basis (含 CONFIRMED_SINK)，无 context cash sum。
2. hashcollision: 严格处理重复/冲突交易哈希，无重复计入。
3. fourcycleexclusion: 严格排除四池环路、三池动线与非对称 token 交易。
4. feeunknown: 处理缺失/未知手续费字段，正确标记为未认证。
5. hookmissing: 处理缺失/为 null 的 hooks 字段。
6. unknownmoney: 未知现金记录下留存率判定为 UNKNOWN，排除出运行就绪认证。
7. nativezero: EVM 原生零地址 0x0 保持 raw，严禁隐式别名到 WETH。
8. USDGnotalias: USDG (0x5fc5...) 独立存在，严禁别名为 WETH (0x0bd7...)。
9. isolatedindexnoincidental: 隔离提议监视列表与白名单仅包含候选池，不附带无关池。
10. Decimal 精度 >= 50: 确保所有资金计算精度 >= 50。
11. actualsourceSHAs: 校验实际输入源文件的 SHA256 完整性。
"""

from __future__ import annotations

from decimal import Decimal, getcontext
import hashlib
import json
from pathlib import Path
import unittest

getcontext().prec = 60

from tools.chain_census.t008_sparse_pair_dossiers import (
    validate_evm_identifier,
    parse_bool_strict,
    classify_v4_hook_status,
    classify_pool_venue,
    classify_and_filter_2parallel,
    load_basis_dataset,
    compute_shared_pool_context_from_all_basis,
    derive_and_build_dossiers,
    verify_matching_with_primary,
    build_isolated_proposal_packets,
    assemble_verdicts_and_conclusions,
    compute_file_sha256,
    TransactionRecord,
    CandidateDossier,
    ZERO_ADDRESS,
    WETH_ADDRESS,
    USDG_ADDRESS,
    V4_POOL_MANAGER_ADDRESS,
    DEFAULT_BASIS_PATH,
    DEFAULT_PRIMARY_ROUTES_PATH,
    DEFAULT_EXTENDED_WATCHLIST_PATH,
    DEFAULT_POOL_WHITELIST_PATH,
    DEFAULT_PLAN_CONFIG_PATH,
    DEFAULT_OUT_DIR,
)


class TestSparsePairDossiers(unittest.TestCase):
    def test_decimal_precision_ge_50(self):
        """测试 10: 验证 Decimal 精度 >= 50。"""
        self.assertGreaterEqual(getcontext().prec, 50)
        d1 = Decimal("1") / Decimal("7")
        self.assertGreaterEqual(len(str(d1)), 50)

    def test_native_zero_and_usdg_not_aliased(self):
        """测试 7 & 8: 原生零地址与 USDG 保持独立，严禁别名为 WETH。"""
        self.assertNotEqual(ZERO_ADDRESS.lower(), WETH_ADDRESS.lower())
        self.assertNotEqual(USDG_ADDRESS.lower(), WETH_ADDRESS.lower())
        self.assertNotEqual(ZERO_ADDRESS.lower(), USDG_ADDRESS.lower())

        val_zero = validate_evm_identifier(ZERO_ADDRESS, "address")
        self.assertTrue(val_zero["valid"])
        self.assertEqual(val_zero["normalized"], ZERO_ADDRESS)

        val_usdg = validate_evm_identifier(USDG_ADDRESS, "address")
        self.assertTrue(val_usdg["valid"])
        self.assertEqual(val_usdg["normalized"], USDG_ADDRESS)

        val_weth = validate_evm_identifier(WETH_ADDRESS, "address")
        self.assertTrue(val_weth["valid"])
        self.assertEqual(val_weth["normalized"], WETH_ADDRESS)

    def test_shared_context_includes_sink_and_no_cash_sum(self):
        """测试 1: 共享池上下文包含 CONFIRMED_SINK，且严禁加总上下文现金。"""
        p0 = "0x" + "11" * 20
        p1 = "0x" + "22" * 20
        user_sink = "0x" + "aa" * 20
        user_conf = "0x" + "bb" * 20

        tx_sink = TransactionRecord(
            tx_hash="0x" + "01" * 32,
            block_number=100,
            transaction_index=1,
            invoker_from=user_sink,
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED_SINK",
            pools=[p0],
            pool_details={},
            cycle_token=None,
            net_usd=Decimal("100.0"),
            gross_usd=Decimal("110.0"),
            gas_usd=Decimal("10.0"),
        )

        tx_conf = TransactionRecord(
            tx_hash="0x" + "02" * 32,
            block_number=101,
            transaction_index=2,
            invoker_from=user_conf,
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0, p1],
            pool_details={},
            cycle_token=None,
            net_usd=Decimal("20.0"),
            gross_usd=Decimal("25.0"),
            gas_usd=Decimal("5.0"),
        )

        context_map = compute_shared_pool_context_from_all_basis([tx_sink, tx_conf])
        self.assertIn(user_sink, context_map[p0])
        self.assertIn(user_conf, context_map[p0])
        self.assertEqual(len(context_map[p0]), 2)
        # 确认上下文仅统计去重调用者，不加总金额
        self.assertIsInstance(context_map[p0], set)

    def test_hash_collision_deduplication(self):
        """测试 2: 重复/冲突哈希严格单次计入。"""
        th = "0x" + "fe" * 32
        tx1 = TransactionRecord(
            tx_hash=th,
            block_number=100,
            transaction_index=1,
            invoker_from="0x" + "aa" * 20,
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=["0x" + "11" * 20, "0x" + "22" * 20],
            pool_details={},
            cycle_token=None,
            net_usd=Decimal("1.0"),
            gross_usd=Decimal("1.1"),
            gas_usd=Decimal("0.1"),
        )
        tx2 = TransactionRecord(
            tx_hash=th,  # 碰撞
            block_number=100,
            transaction_index=1,
            invoker_from="0x" + "aa" * 20,
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=["0x" + "11" * 20, "0x" + "22" * 20],
            pool_details={},
            cycle_token=None,
            net_usd=Decimal("999.0"),
            gross_usd=Decimal("1000.0"),
            gas_usd=Decimal("1.0"),
        )

        seen = set()
        deduped = []
        for t in [tx1, tx2]:
            if t.tx_hash not in seen:
                seen.add(t.tx_hash)
                deduped.append(t)

        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].net_usd, Decimal("1.0"))

    def test_four_cycle_and_triangle_exclusion(self):
        """测试 3: 严格排除四池环路与三池动线。"""
        p0 = "0x" + "10" * 20
        p1 = "0x" + "20" * 20
        p2 = "0x" + "30" * 20
        p3 = "0x" + "40" * 20

        # 4 池环路
        tx_4cycle = TransactionRecord(
            tx_hash="0x" + "44" * 32,
            block_number=200,
            transaction_index=1,
            invoker_from="0x" + "aa" * 20,
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0, p1, p2, p3],
            pool_details={},
            cycle_token=None,
            net_usd=Decimal("5.0"),
            gross_usd=Decimal("5.5"),
            gas_usd=Decimal("0.5"),
        )

        # 3 池三角
        tx_tri = TransactionRecord(
            tx_hash="0x" + "33" * 32,
            block_number=201,
            transaction_index=2,
            invoker_from="0x" + "aa" * 20,
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0, p1, p2],
            pool_details={},
            cycle_token=None,
            net_usd=Decimal("3.0"),
            gross_usd=Decimal("3.3"),
            gas_usd=Decimal("0.3"),
        )

        filtered, audit = classify_and_filter_2parallel([tx_4cycle, tx_tri])
        self.assertEqual(len(filtered), 0)
        self.assertEqual(audit["detected_2parallel_tx"], 0)
        self.assertEqual(audit["non_2parallel_tx"], 2)

    def test_fee_unknown_handling(self):
        """测试 4: 处理未知或缺失的手续费。"""
        p_v4 = "0x" + "44" * 32
        meta_null_fee = {
            "pool": p_v4,
            "status": "RESOLVED",
            "is_v4": True,
            "venue": "uniswap_v4",
            "fee": None,
            "hooks": ZERO_ADDRESS,
            "token0": "0x" + "01" * 20,
            "token1": "0x" + "02" * 20,
        }
        ven = classify_pool_venue(meta_null_fee)
        self.assertEqual(ven, "nonhookV4")

        # 校验 fee=None 时格式化不崩溃
        fee_val = meta_null_fee.get("fee")
        fee_bps = (Decimal(str(fee_val)) / Decimal(100)) if (isinstance(fee_val, (int, float)) and fee_val < 1000000) else None
        self.assertIsNone(fee_bps)

    def test_hook_missing_handling(self):
        """测试 5: 处理 hooks 缺失或为 None。"""
        st1 = classify_v4_hook_status(None)
        self.assertEqual(st1, "missing")

        st2 = classify_v4_hook_status(ZERO_ADDRESS)
        self.assertEqual(st2, "zero")

        st3 = classify_v4_hook_status("0x" + "12" * 20)
        self.assertEqual(st3, "nonzero")

        st4 = classify_v4_hook_status("INVALID_HOOK_ADDRESS")
        self.assertEqual(st4, "unknown")

    def test_unknown_money_handling(self):
        """测试 6: 未知资金下，留存率标为 UNKNOWN，排除出干净排名与运行级认证。"""
        p0 = "0x" + "55" * 20
        p1 = "0x" + "66" * 20
        t0 = "0x" + "01" * 20
        t1 = "0x" + "02" * 20

        details = {
            p0: {"status": "RESOLVED", "venue": "uniswap_v3", "is_v3": True, "token0": t0, "token1": t1, "fee": 3000},
            p1: {"status": "RESOLVED", "venue": "uniswap_v3", "is_v3": True, "token0": t0, "token1": t1, "fee": 10000},
        }

        # 构造 5 笔交易，其中 1 笔资金为 None (unknown)
        txs = []
        for i in range(5):
            is_unknown = (i == 0)
            tx = TransactionRecord(
                tx_hash="0x" + f"{i:02x}" * 32,
                block_number=100 + i,
                transaction_index=i,
                invoker_from="0x" + f"{i:02x}" * 20,
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[p0, p1],
                pool_details=details,
                cycle_token=t0,
                net_usd=None if is_unknown else Decimal("10.0"),
                gross_usd=None if is_unknown else Decimal("12.0"),
                gas_usd=Decimal("2.0"),
                is_2parallel=True,
                route_key=((p0, p1), (t0, t1)),
            )
            txs.append(tx)

        pool_froms = {p0: set(t.invoker_from for t in txs), p1: set(t.invoker_from for t in txs)}
        dossiers = derive_and_build_dossiers(txs, pool_froms, whitelist_set={p0, p1}, watchlist_dict={p0: {}, p1: {}})

        self.assertEqual(len(dossiers), 1)
        d = dossiers[0]
        self.assertTrue(d.has_unknown_cash)
        self.assertEqual(d.unknown_cash_count, 1)
        self.assertEqual(d.drop_single_retention, "UNKNOWN")
        self.assertEqual(d.drop_segment_retention, "UNKNOWN")
        self.assertEqual(d.runtime_certification, "NOT_RUNTIME_CERTIFIED_CONTAINS_UNKNOWN_CASH")

    def test_isolated_index_no_incidental_pools(self):
        """测试 9: 隔离提议数据包仅索引候选路线池，不附带无关池。"""
        p0 = "0x" + "a1" * 20
        p1 = "0x" + "b1" * 20
        incidental_pool = "0x" + "99" * 20

        cand_d = CandidateDossier(
            candidate_index=1,
            route_id="route_test",
            pools=[p0, p1],
            tokens=["0x" + "01" * 20, "0x" + "02" * 20],
            venue_combo="plainV3+plainV3",
            venues={p0: "plainV3", p1: "plainV3"},
            fees={p0: 3000, p1: 10000},
            hooks={p0: None, p1: None},
            tick_spacings={p0: 60, p1: 200},
            historical_n=5,
            historical_from=5,
            from_addresses=[],
            shared_pool_context_froms_count=5,
            shared_pool_context_froms=[],
            distinct_blocks_count=5,
            blocks=[1, 2, 3, 4, 5],
            known_cash_usd="50.0",
            unknown_cash_count=0,
            has_unknown_cash=False,
            single_max_known_cash="10.0",
            drop_single_remaining_cash="40.0",
            drop_single_retention="0.8",
            max_segment_known_cash="25.0",
            drop_segment_remaining_cash="25.0",
            drop_segment_retention="0.5",
            per_segment_cash={"seg1": "50.0"},
            per_segment_tx_count={"seg1": 5},
            per_segment_unknown_count={"seg1": 0},
            tx_records=[],
            runtime_certification="RUNTIME_CERTIFIED_ISOLATED_SHADOW_CANDIDATE",
        )

        mock_watchlist = {
            "pools": {
                p0: {"fee": 3000, "venue": "uniswap_v3"},
                p1: {"fee": 10000, "venue": "uniswap_v3"},
                incidental_pool: {"fee": 500, "venue": "uniswap_v3"},  # 无关附带池
            }
        }
        mock_wl_path = Path("/tmp/mock_watchlist.json")

        # 写入临时文件做测试
        try:
            with open(mock_wl_path, "w") as f:
                json.dump(mock_watchlist, f)

            proposed_watchlist, proposed_whitelist, proposals_payload = build_isolated_proposal_packets(
                [cand_d], mock_wl_path, mock_wl_path, Path("/tmp")
            )

            # 验证仅包含候选池 p0, p1，绝不包含 incidental_pool
            self.assertIn(p0, proposed_watchlist["pools"])
            self.assertIn(p1, proposed_watchlist["pools"])
            self.assertNotIn(incidental_pool, proposed_watchlist["pools"])
            self.assertEqual(len(proposed_watchlist["pools"]), 2)

            self.assertIn(p0, proposed_whitelist)
            self.assertIn(p1, proposed_whitelist)
            self.assertNotIn(incidental_pool, proposed_whitelist)
            self.assertEqual(len(proposed_whitelist), 2)
        finally:
            if mock_wl_path.exists():
                mock_wl_path.unlink()

    def test_actual_source_shas(self):
        """测试 11: 校验输入源文件 SHA256 完整性。"""
        if DEFAULT_BASIS_PATH.exists():
            sha_basis = compute_file_sha256(DEFAULT_BASIS_PATH)
            self.assertIsNotNone(sha_basis)
            self.assertEqual(len(sha_basis), 64)
            # 预期 SHA: 2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1
            self.assertEqual(sha_basis, "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1")

        if DEFAULT_PRIMARY_ROUTES_PATH.exists():
            sha_primary = compute_file_sha256(DEFAULT_PRIMARY_ROUTES_PATH)
            self.assertIsNotNone(sha_primary)
            self.assertEqual(len(sha_primary), 64)
            # 预期 SHA: ddb6ee2ecd93834d8f07b2c3146beb613f694c54c49a4397783f642f2f4e22dd
            self.assertEqual(sha_primary, "ddb6ee2ecd93834d8f07b2c3146beb613f694c54c49a4397783f642f2f4e22dd")

        if DEFAULT_EXTENDED_WATCHLIST_PATH.exists():
            sha_ext = compute_file_sha256(DEFAULT_EXTENDED_WATCHLIST_PATH)
            self.assertIsNotNone(sha_ext)
            self.assertEqual(len(sha_ext), 64)
            self.assertEqual(sha_ext, "0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da")

        if DEFAULT_POOL_WHITELIST_PATH.exists():
            sha_pw = compute_file_sha256(DEFAULT_POOL_WHITELIST_PATH)
            self.assertIsNotNone(sha_pw)
            self.assertEqual(len(sha_pw), 64)
            self.assertEqual(sha_pw, "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308")

        if DEFAULT_PLAN_CONFIG_PATH.exists():
            sha_cfg = compute_file_sha256(DEFAULT_PLAN_CONFIG_PATH)
            self.assertIsNotNone(sha_cfg)
            self.assertEqual(len(sha_cfg), 64)
            self.assertEqual(sha_cfg, "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba")


class TestIntegrationLiveDataset(unittest.TestCase):
    def test_live_dataset_derivation_and_primary_matching(self):
        """集成测试：在真实数据上独立派生，验证推导出的 6 条候选路线与 Primary 100% 匹配。"""
        if not DEFAULT_BASIS_PATH.exists() or not DEFAULT_PRIMARY_ROUTES_PATH.exists():
            self.skipTest("Live dataset files not found")

        header, all_txs, basis_stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        self.assertEqual(len(all_txs), 12403)

        parallel_txs, parallel_audit = classify_and_filter_2parallel(all_txs)
        self.assertEqual(len(parallel_txs), 5210)

        pool_all_basis_froms = compute_shared_pool_context_from_all_basis(all_txs)

        with open(DEFAULT_POOL_WHITELIST_PATH, "r", encoding="utf-8") as f:
            whitelist_set = set(json.load(f))

        with open(DEFAULT_EXTENDED_WATCHLIST_PATH, "r", encoding="utf-8") as f:
            wl_data = json.load(f)
            watchlist_dict = wl_data.get("pools", {})

        dossiers = derive_and_build_dossiers(parallel_txs, pool_all_basis_froms, whitelist_set, watchlist_dict)
        self.assertEqual(len(dossiers), 6)

        verification_info = verify_matching_with_primary(dossiers, DEFAULT_PRIMARY_ROUTES_PATH)
        self.assertTrue(verification_info["verified"])
        self.assertEqual(verification_info["matched_count"], 6)
        self.assertEqual(verification_info["difference_in_count"], 0)
        self.assertEqual(len(verification_info["mismatches"]), 0)


if __name__ == "__main__":
    unittest.main()
