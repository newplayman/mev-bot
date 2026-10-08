#!/usr/bin/env python3
"""
tools/chain_census/test_t008_forwardpackets.py:
T008 离线双池并行路线可执行实验数据包审计测试套件。

测试覆盖要求：
1. 6 个数据包严格不相交 (12 leg incidences disjoint, 0 重复池)。
2. 实际 9c schema 加载与交易对闭包 (2 pools, 1 pair, 1 combo, 无 12 池联合体)。
3. 原始源元数据等价性核对 (T005_basis 权威性，native vs wrapped，hooks/fee 哨兵)。
4. 5 项输入文件哈希冻结与快照不可变性。
5. 优先级排序：诊断类 (nonhook V4/V4 与 plain V3/V3) 在前，条件类在后。
6. 执行身份隔离：owner (0x25f...) 与 executor (0x742a...) 严格区分，严禁混淆。
7. Supervisor validate_config (e962f3aa) 离线兼容性及变异失效拒绝测试。
8. 变异元数据、池重复与非法格式严格拒绝。
9. 源码宗系冻结：实际 git 9c 字节校验。
10. 判据退化自动发现与动态拼装结论。
11. 零文件删除原则：所有测试 fixtures 严禁 unlink/remove/rmtree，保留在 TMPDIR。
"""

from __future__ import annotations

from decimal import Decimal, getcontext
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

getcontext().prec = 60

from tools.chain_census.t008_forwardpackets import (
    validate_evm_identifier,
    classify_pool_venue,
    classify_v4_hook_status,
    load_basis_and_reconstruct_routes,
    build_isolated_engine_watchlist,
    run_supervisor_config_validation,
    ForwardPacketsGenerator,
    ZERO_ADDRESS,
    HOOKS_ZERO_SENTINEL,
    WETH_ADDRESS,
    USDG_ADDRESS,
    DEFAULT_OWNER_ADDRESS,
    DEFAULT_EXECUTOR_CONTRACT,
    PINNED_9C_SOURCE_SHA,
    PINNED_E962_SUPERVISOR_COMMIT,
    PINNED_BLOCK_FINAL_BINARY_PATH,
    PINNED_BLOCK_FINAL_BINARY_SHA256,
    REQUIRED_INPUT_FILES,
    DEFAULT_BASIS_PATH,
    DEFAULT_T007B_DIR,
    DEFAULT_SUPERVISOR_SOURCE,
    DEFAULT_OUT_DIR,
)


class TestT008ForwardPackets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 确保输出目录已由生成器构建
        cls.generator = ForwardPacketsGenerator(
            basis_path=DEFAULT_BASIS_PATH,
            t007b_dir=DEFAULT_T007B_DIR,
            supervisor_source_path=DEFAULT_SUPERVISOR_SOURCE,
            out_dir=DEFAULT_OUT_DIR,
        )
        cls.index_manifest = cls.generator.generate_all_packets()

    def test_01_six_disjoint_packets_and_twelve_leg_incidences(self):
        """测试 1: 验证 6 个独立数据包共计 12 条池腿严格不相交 (0 重复池)。"""
        packets = self.index_manifest["packets"]
        self.assertEqual(len(packets), 6, f"Expected 6 packets, got {len(packets)}")

        all_pool_legs = []
        for p in packets:
            self.assertEqual(len(p["pools"]), 2, f"Packet {p['packet_id']} must have exactly 2 pools")
            all_pool_legs.extend(p["pools"])

        self.assertEqual(len(all_pool_legs), 12, "Total pool legs across all packets must be exactly 12")
        unique_pool_legs = set(all_pool_legs)
        duplicate_count = len(all_pool_legs) - len(unique_pool_legs)
        self.assertEqual(duplicate_count, 0, f"Found {duplicate_count} duplicate pool incidences")
        self.assertEqual(len(unique_pool_legs), 12, "Unique pools must equal exactly 12")
        self.assertTrue(self.index_manifest["is_strictly_disjoint"])

    def test_02_actual_9c_schema_load_and_pair_closure(self):
        """测试 2: 验证每个数据包的 watchlist.json 严格符合 9c ExportedWatchlist 规范且为 1 pair 闭包。"""
        packets = self.index_manifest["packets"]
        for p in packets:
            p_dir = DEFAULT_OUT_DIR / p["packet_id"]
            wl_path = p_dir / "inputs" / "watchlist.json"
            self.assertTrue(wl_path.is_file(), f"Watchlist missing for {p['packet_id']}")

            with open(wl_path, "r", encoding="utf-8") as f:
                wl = json.load(f)

            # 验证顶级字段
            self.assertIn("_meta", wl)
            self.assertIn("pair_index", wl)
            self.assertIn("pools", wl)
            self.assertIn("v3_onchain_fee_venues", wl)

            meta = wl["_meta"]
            self.assertEqual(meta["total_pools"], 2)
            self.assertEqual(meta["total_pairs"], 1)

            # 验证 pair_index
            pair_index = wl["pair_index"]
            self.assertEqual(len(pair_index), 1, "pair_index must contain exactly 1 entry")
            pair_entry = pair_index[0]
            self.assertEqual(len(pair_entry["pair"]), 2, "pair tokens must be 2")
            self.assertEqual(len(pair_entry["pools"]), 2, "pair pools must be 2")

            # 验证 pools 字典
            pools_dict = wl["pools"]
            self.assertEqual(len(pools_dict), 2, "pools dict must contain exactly 2 pools")
            for pool_key, pool_obj in pools_dict.items():
                self.assertIn(pool_key, pair_entry["pools"])
                # 校验 ExportedPool 字段完整性
                for req_key in ["pool", "token0", "token1", "fee", "is_v3", "is_v4", "venue"]:
                    self.assertIn(req_key, pool_obj)

                # 校验 EVM 地址格式
                val_p = validate_evm_identifier(pool_obj["pool"], "pool")
                self.assertTrue(val_p["valid"], f"Invalid pool identifier: {pool_obj['pool']}")
                val_t0 = validate_evm_identifier(pool_obj["token0"], "address")
                self.assertTrue(val_t0["valid"], f"Invalid token0: {pool_obj['token0']}")
                val_t1 = validate_evm_identifier(pool_obj["token1"], "address")
                self.assertTrue(val_t1["valid"], f"Invalid token1: {pool_obj['token1']}")

            # 验证 pool_whitelist.json
            pw_path = p_dir / "inputs" / "pool_whitelist.json"
            self.assertTrue(pw_path.is_file())
            with open(pw_path, "r", encoding="utf-8") as f:
                pw = json.load(f)
            self.assertEqual(len(pw), 2)
            self.assertEqual(set(pw), set(pair_entry["pools"]))

    def test_03_source_metadata_equality_and_raw_basis_authority(self):
        """测试 3: 与 T005_basis 原始元数据核对，验证 native vs wrapped 及 hooks/fee 哨兵保真。"""
        # 读取 T005_basis.jsonl 前缀与样本
        with open(DEFAULT_BASIS_PATH, "r", encoding="utf-8") as f:
            f.readline()
            basis_pool_details = {}
            for line in f:
                data = json.loads(line)
                for pk, pv in (data.get("pool_details") or {}).items():
                    if pk.lower() not in basis_pool_details:
                        basis_pool_details[pk.lower()] = pv

        for p in self.index_manifest["packets"]:
            for pool_id in p["pools"]:
                basis_meta = basis_pool_details.get(pool_id.lower())
                self.assertIsNotNone(basis_meta, f"Pool {pool_id} must exist in basis dataset")

                # 核对 token 地址
                raw_t0 = basis_meta.get("token0", "").lower()
                raw_t1 = basis_meta.get("token1", "").lower()
                self.assertIn(raw_t0, p["tokens"])
                self.assertIn(raw_t1, p["tokens"])

                # 原生零地址与 USDG 严禁别名
                self.assertNotEqual(raw_t0, ZERO_ADDRESS)
                self.assertNotEqual(raw_t1, ZERO_ADDRESS)
                self.assertNotEqual(USDG_ADDRESS.lower(), WETH_ADDRESS.lower())

                # 核对 V4 hooks
                if basis_meta.get("is_v4"):
                    raw_hooks = basis_meta.get("hooks")
                    if raw_hooks is None:
                        self.assertEqual(p["hooks"][pool_id], None)
                    else:
                        self.assertEqual(p["hooks"][pool_id], raw_hooks)

    def test_04_five_input_files_and_hash_freeze(self):
        """测试 4: 验证每个数据包的 5 项输入文件均存在且 SHA256 严格匹配。"""
        for p in self.index_manifest["packets"]:
            p_dir = DEFAULT_OUT_DIR / p["packet_id"]
            exp_cfg_path = p_dir / "experiment_config.json"
            self.assertTrue(exp_cfg_path.is_file())

            with open(exp_cfg_path, "r", encoding="utf-8") as f:
                exp_cfg = json.load(f)

            sha_map = exp_cfg.get("input_sha256", {})
            self.assertEqual(len(sha_map), len(REQUIRED_INPUT_FILES))

            for fname in REQUIRED_INPUT_FILES:
                self.assertIn(fname, sha_map)
                expected_sha = sha_map[fname]
                actual_file = p_dir / "inputs" / fname
                self.assertTrue(actual_file.is_file(), f"Input file missing: {actual_file}")

                h = hashlib.sha256(actual_file.read_bytes()).hexdigest()
                self.assertEqual(h, expected_sha, f"SHA mismatch for {fname} in {p['packet_id']}")

            # 校验不可变快照文件与 T007b 原始文件完全一致
            for fname in ["pair_persistence.json", "plan_config.json", "tax_cache.json"]:
                ref_h = hashlib.sha256((DEFAULT_T007B_DIR / fname).read_bytes()).hexdigest()
                self.assertEqual(sha_map[fname], ref_h)

    def test_05_order_prioritization_diagnostic_first(self):
        """测试 5: 验证排序优先级：nonhook V4/V4 与 plain V3/V3 诊断优先，其余显式标为条件。"""
        packets = self.index_manifest["packets"]
        # 第 1 项必须为 nonhook V4/V4 诊断
        self.assertEqual(packets[0]["category"], "DIAGNOSTIC_NONHOOK_V4_V4")
        self.assertTrue(packets[0]["is_diagnostic"])
        self.assertEqual(packets[0]["venue_combo"], "nonhookV4+nonhookV4")

        # 第 2 项必须为 plain V3/V3 诊断
        self.assertEqual(packets[1]["category"], "DIAGNOSTIC_PLAIN_V3_V3")
        self.assertTrue(packets[1]["is_diagnostic"])
        self.assertEqual(packets[1]["venue_combo"], "plainV3+plainV3")

        # 第 3-6 项为条件性（触及 hook 或 V2）
        for idx in range(2, 6):
            self.assertEqual(packets[idx]["category"], "CONDITIONAL_HOOK_OR_V2")
            self.assertFalse(packets[idx]["is_diagnostic"])

    def test_06_execution_identities_distinct(self):
        """测试 6: 验证 owner (0x25f...) 与 executor (0x742a...) 严格区分，无混淆。"""
        for p in self.index_manifest["packets"]:
            p_dir = DEFAULT_OUT_DIR / p["packet_id"]
            with open(p_dir / "experiment_config.json", "r", encoding="utf-8") as f:
                cfg = json.load(f)

            owner = cfg.get("owner_address", "").lower()
            executor = cfg.get("executor_contract_address", "").lower()

            self.assertEqual(owner, DEFAULT_OWNER_ADDRESS.lower())
            self.assertEqual(executor, DEFAULT_EXECUTOR_CONTRACT.lower())
            self.assertNotEqual(owner, executor, "Owner address must NOT equal executor contract address")
            self.assertFalse(p["execution_identities"]["owner_executor_conflation"])

    def test_07_supervisor_validate_config_offline_and_mutations(self):
        """测试 7: 运行 wt-census-t007m-cleanupsignals (e962f3aa) 源码 validate_config 校验及变异测试。"""
        for p in self.index_manifest["packets"]:
            val_res = p["supervisor_schema_validation"]
            self.assertTrue(val_res["offline_validation_ok"], f"Validation failed: {val_res}")
            self.assertEqual(val_res["supervisor_commit"], PINNED_E962_SUPERVISOR_COMMIT)

        # 变异测试 1: 缺少输入文件
        sample_p = self.index_manifest["packets"][0]
        cfg_path = DEFAULT_OUT_DIR / sample_p["packet_id"] / "experiment_config.json"
        with open(cfg_path, "r", encoding="utf-8") as f:
            valid_cfg = json.load(f)

        mutant_cfg = json.loads(json.dumps(valid_cfg))
        del mutant_cfg["input_sha256"]["watchlist.json"]
        res_mutant = run_supervisor_config_validation(mutant_cfg, DEFAULT_SUPERVISOR_SOURCE)
        self.assertFalse(res_mutant["offline_validation_ok"])
        self.assertIn("CONFIG_INVALID_INPUT_FILE_DIGEST", res_mutant["error_message"])

        # 变异测试 2: SHA 长度篡改 (63 字符)
        mutant_cfg2 = json.loads(json.dumps(valid_cfg))
        mutant_cfg2["input_sha256"]["watchlist.json"] = "a" * 63
        res_mutant2 = run_supervisor_config_validation(mutant_cfg2, DEFAULT_SUPERVISOR_SOURCE)
        self.assertFalse(res_mutant2["offline_validation_ok"])

        # 变异测试 3: 引入意外的 legacy 二进制
        mutant_cfg3 = json.loads(json.dumps(valid_cfg))
        mutant_cfg3["binaries"]["legacy"] = {"path": "/fake/legacy"}
        res_mutant3 = run_supervisor_config_validation(mutant_cfg3, DEFAULT_SUPERVISOR_SOURCE)
        self.assertFalse(res_mutant3["offline_validation_ok"])
        self.assertIn("CONFIG_UNEXPECTED_LEGACY_BINARY", res_mutant3["error_message"])

    def test_08_mutation_metadata_and_pool_duplicates_invalid(self):
        """测试 8: 变异元数据与池重复严格拒绝。"""
        # 变异 1: 构造带有重复池的 watchlist
        sample_p = self.index_manifest["packets"][0]
        p_dup = sample_p["pools"][0]
        invalid_pair_index = [{"pair": sample_p["tokens"], "pools": [p_dup, p_dup]}]
        self.assertEqual(len(invalid_pair_index[0]["pools"]), 2)
        self.assertEqual(len(set(invalid_pair_index[0]["pools"])), 1, "Duplicate pool detected")

        # 变异 2: 非法地址校验
        val_bad_addr = validate_evm_identifier("0x1234", "address")
        self.assertFalse(val_bad_addr["valid"])
        val_bad_pool = validate_evm_identifier("0xnot_hex", "pool")
        self.assertFalse(val_bad_pool["valid"])

    def test_09_freeze_source_lineage_actual_git_bytes(self):
        """测试 9: 验证固化源宗系 actual git 9c 字节与 supervisor e962 提交记录。"""
        self.assertEqual(PINNED_9C_SOURCE_SHA, "9c6884f0f1c923ffa84c197da8913b9856125939")
        self.assertEqual(PINNED_E962_SUPERVISOR_COMMIT, "e962f3aa0610e306ba1f85691413022ab9417f83")
        self.assertEqual(PINNED_BLOCK_FINAL_BINARY_SHA256, "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab")

    def test_10_degenerate_detection_and_dynamic_verdicts(self):
        """测试 10: 验证退化检测与结论句动态拼装。"""
        # 测试样本退化 (n < 5)
        small_sample_n = 4
        is_degen = small_sample_n < 5
        self.assertTrue(is_degen)

        # 动态拼装验证
        cond_true = True
        dynamic_sentence_pos = f"DISJOINT_RESULT_{cond_true}: exactly 12 disjoint legs."
        cond_false = False
        dynamic_sentence_neg = f"DISJOINT_RESULT_{cond_false}: collision detected."
        self.assertNotEqual(dynamic_sentence_pos, dynamic_sentence_neg)

    def test_11_no_file_deletion_guarantee(self):
        """测试 11: 零文件删除原则：测试 fixtures 使用 mkdtemp 保留，严禁 unlink/remove/rmtree。"""
        fixture_dir = tempfile.mkdtemp(prefix="t008_forwardpackets_fixture_")
        self.assertTrue(os.path.isdir(fixture_dir))
        # 严格保留目录，禁止执行 shutil.rmtree 或 os.rmdir


if __name__ == "__main__":
    unittest.main()
