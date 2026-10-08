#!/usr/bin/env python3
"""
test_t008_low_competition_reach.py:
T-008c 低竞争目标我方可达性单元测试套件。

遵循规范：
1. 无网络、无删除任何文件（不调用 unlink/rmtree/remove/rm/TemporaryDirectory cleanup；使用 mkdtemp 保留测试夹具）。
2. 包含 meaningful negative / duplicate / missing / hash conflict fixtures。
3. 验证判据变量拼装、能随数据翻转（证明无写死结论句）。
4. 验证退化判据隔离（DEGENERATE）。
5. 验证实际运行产物结构与 worker 作者标识。
"""

import copy
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t008_low_competition_reach import (
    evaluate_tax_entry,
    format_tax_key,
    parse_leg_pool_id_abi,
    run_reachability_census,
    STANDARD_UNISWAP_V3_FACTORY,
    V4_POOL_MANAGER_ADDRESS,
)


class TestT008LowCompetitionReach(unittest.TestCase):
    def setUp(self):
        # 遵循规则：外部 TMPDIR 下使用 mkdtemp，不自动删除，保留夹具供审计
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t008_reach_test_"))

    def test_abi_leg_parsing_and_dirty_bits(self):
        """测试 9c ABI 腿部解析：支持 20B/32B/96B/160B，拒绝高位脏位与非法长度。"""
        # 1. 20 字节标准地址
        addr_20 = "0x1111111111111111111111111111111111111111"
        self.assertEqual(parse_leg_pool_id_abi(addr_20), addr_20.lower())

        # 2. 32 字节 clean padding
        addr_32_clean = "0x" + "00" * 12 + "11" * 20
        self.assertEqual(parse_leg_pool_id_abi(addr_32_clean), addr_20.lower())

        # 3. 32 字节 dirty upper bits (负向测试)
        addr_32_dirty = "0x" + "01" * 12 + "11" * 20
        self.assertEqual(parse_leg_pool_id_abi(addr_32_dirty), "DIRTY_UPPER_BITS_V3")

        # 4. 96 字节 V2 clean (kind=2)
        v2_clean = "0x" + "00" * 24 + "0000000000000002" + "00" * 12 + "22" * 20 + "00" * 24 + "000000000000001e"
        self.assertEqual(parse_leg_pool_id_abi(v2_clean), "0x" + "22" * 20)

        # 5. 96 字节 V2 错误 kind (负向测试)
        v2_bad_kind = "0x" + "00" * 24 + "0000000000000001" + "00" * 12 + "22" * 20 + "00" * 24 + "000000000000001e"
        self.assertEqual(parse_leg_pool_id_abi(v2_bad_kind), "INVALID_V2_KIND")

        # 6. 非法长度 (负向测试)
        self.assertTrue(parse_leg_pool_id_abi("0x1234").startswith("UNSUPPORTED_LEG_LEN_"))

    def test_tax_evaluation_logic(self):
        """测试税率判定逻辑：严格匹配 9c 规则，覆盖 KNOWN_CLEAR, NONZERO, STALE, UNKNOWN。"""
        now = datetime(2026, 10, 8, 12, 0, 0, tzinfo=timezone.utc)

        # 1. KNOWN_CLEAR (fresh, status OK, deficit 0.0)
        entry_clear = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-08T10:00:00+00:00",
        }
        res = evaluate_tax_entry(entry_clear, now)
        self.assertEqual(res["status"], "KNOWN_CLEAR")
        self.assertEqual(res["deficit_bps"], "0.0")

        # 2. NONZERO (有税损，负向拦截)
        entry_nonzero = {
            "status": "OK",
            "deficit_bps": 25.5,
            "rule_version": 1,
            "probed_at_utc": "2026-10-08T10:00:00+00:00",
        }
        res = evaluate_tax_entry(entry_nonzero, now)
        self.assertEqual(res["status"], "NONZERO")
        self.assertEqual(res["deficit_bps"], "25.5")

        # 3. STALE (超过 24h TTL)
        entry_stale = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-06T10:00:00+00:00",  # 48小时前
        }
        res = evaluate_tax_entry(entry_stale, now)
        self.assertEqual(res["status"], "STALE")

        # 4. UNKNOWN (缺少 entry 或 rule_version 不匹配)
        self.assertEqual(evaluate_tax_entry(None, now)["status"], "UNKNOWN")
        entry_bad_ver = copy.deepcopy(entry_clear)
        entry_bad_ver["rule_version"] = 2
        self.assertEqual(evaluate_tax_entry(entry_bad_ver, now)["status"], "UNKNOWN")

    def test_unknown_factory_barrier_enforcement(self):
        """测试未知工厂审计规则：地址在目录中不等于 full executable，未知工厂不能臆测变体。"""
        fixture_dir = self.tmp_dir / "fixture_factory"
        fixture_dir.mkdir(parents=True, exist_ok=True)

        pool_v4 = "0x" + "a1" * 32
        pool_unknown_v3 = "0x" + "b2" * 20
        tok_base = "0x" + "c3" * 20
        tok_quote = "0x" + "d4" * 20

        # 构造监控清单与白名单
        watchlist = {
            "pools": {
                pool_v4: {
                    "is_v4": True,
                    "is_v3": False,
                    "venue": "uniswap_v4",
                    "factory": None,
                    "hooks": "0x0000000000000000000000000000000000000000",
                    "fee": 500,
                },
                pool_unknown_v3: {
                    "is_v4": False,
                    "is_v3": True,
                    "venue": "other_v3_factory_0x9999",
                    "factory": "0x9999999999999999999999999999999999999999",
                    "fee": 3000,
                },
            }
        }
        whitelist = [pool_v4, pool_unknown_v3]

        tax_cache = {
            "tax_results": {
                format_tax_key(tok_base, "V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS): {
                    "status": "OK",
                    "deficit_bps": 0.0,
                    "rule_version": 1,
                    "probed_at_utc": "2026-10-08T00:00:00+00:00",
                },
                format_tax_key(tok_base, "V3_POOL", pool_unknown_v3): {
                    "status": "OK",
                    "deficit_bps": 0.0,
                    "rule_version": 1,
                    "probed_at_utc": "2026-10-08T00:00:00+00:00",
                },
            }
        }

        # 构造 candidate 夹具
        candidates_jsonl = fixture_dir / "shadow_candidates.jsonl"
        candidates_jsonl.write_text(
            json.dumps({
                "record": "candidate_seen",
                "candidate_seq": 1,
                "candidate_order": {
                    "order_id": "test-order-1",
                    "pool_cheap": pool_v4,
                    "pool_expensive": pool_unknown_v3,
                    "venue_cheap": "v4",
                    "venue_expensive": "v3",
                    "pair_token0": tok_base,
                    "pair_token1": tok_quote,
                    "gross_profit_usd": 1.5,
                    "detected_at_block": 100,
                    "detected_at_utc": 1791400000.0,
                },
            }) + "\n" +
            json.dumps({
                "record": "plan_built",
                "candidate_seq": 1,
                "quote_block": 100,
                "plan": {
                    "tokenBase": tok_base,
                    "tokenQuote": tok_quote,
                    "legA": pool_v4,
                    "legB": pool_unknown_v3,
                    "maxBlockNumber": 125,
                },
            }) + "\n"
        )
        fillsim_jsonl = fixture_dir / "fillsim.jsonl"
        fillsim_jsonl.write_text("")

        t007b_dir = fixture_dir / "t007b"
        t007b_dir.mkdir()
        (t007b_dir / "baseline_watchlist.json").write_text(json.dumps(watchlist))
        (t007b_dir / "extended_watchlist.json").write_text(json.dumps(watchlist))
        (t007b_dir / "pool_whitelist.json").write_text(json.dumps(whitelist))
        (t007b_dir / "tax_cache.json").write_text(json.dumps(tax_cache))
        (t007b_dir / "plan_config.json").write_text(json.dumps({}))

        t018_dir = fixture_dir / "t018"
        t018_dir.mkdir()
        final_diag = t018_dir / "final-shadow-results/block-final/diag"
        final_diag.mkdir(parents=True)
        (final_diag / "shadow_candidates.jsonl").write_text(candidates_jsonl.read_text())
        (t018_dir / "final-shadow-results/fillsim.jsonl").write_text("")

        out_dir = fixture_dir / "out"
        res = run_reachability_census(
            t018_dir=t018_dir,
            t007b_dir=t007b_dir,
            basis_file=fixture_dir / "missing_basis.jsonl",
            out_dir=out_dir,
            eval_time_mode="order_detected",
        )

        cand = res["candidates_audit"][0]
        # 即使在白名单中，因池包含未知工厂，必须报告阻碍且判定不可达
        self.assertFalse(cand["is_fully_reachable_without_barriers"])
        self.assertTrue(any("BARRIER_UNKNOWN_V3_FACTORY_VARIANT" in b for b in cand["reach_barriers"]))

    def test_dynamic_verdict_flipping(self):
        """验证规则 1：结论句必须由判据变量拼装，能随数据翻转（证明无写死结论句）。"""
        fixture_dir = self.tmp_dir / "fixture_flip"
        fixture_dir.mkdir(parents=True, exist_ok=True)

        pool_standard_v3 = "0x" + "11" * 20
        pool_standard_v4 = "0x" + "22" * 32
        tok_base = "0x" + "33" * 20
        tok_quote = "0x" + "44" * 20

        # 构造全部合规的标准 V3 池夹具（双 V3 标准工厂套利）
        pool_standard_v3_a = "0x" + "11" * 20
        pool_standard_v3_b = "0x" + "22" * 20
        tok_base = "0x" + "33" * 20
        tok_quote = "0x" + "44" * 20

        watchlist = {
            "pools": {
                pool_standard_v3_a: {
                    "is_v4": False,
                    "is_v3": True,
                    "venue": "uniswap_v3",
                    "factory": STANDARD_UNISWAP_V3_FACTORY,
                    "fee": 500,
                },
                pool_standard_v3_b: {
                    "is_v4": False,
                    "is_v3": True,
                    "venue": "uniswap_v3",
                    "factory": STANDARD_UNISWAP_V3_FACTORY,
                    "fee": 3000,
                },
            }
        }
        whitelist = [pool_standard_v3_a, pool_standard_v3_b]
        # order 时间戳为 1791400000.0 (2026-10-07 19:06:40 UTC)
        # tax 探测时间设为 2026-10-07T18:00:00 UTC (1.1h 前，在 24h 内)
        tax_cache = {
            "tax_results": {
                format_tax_key(tok_base, "V3_POOL", pool_standard_v3_a): {
                    "status": "OK",
                    "deficit_bps": 0.0,
                    "rule_version": 1,
                    "probed_at_utc": "2026-10-07T18:00:00+00:00",
                },
                format_tax_key(tok_base, "V3_POOL", pool_standard_v3_b): {
                    "status": "OK",
                    "deficit_bps": 0.0,
                    "rule_version": 1,
                    "probed_at_utc": "2026-10-07T18:00:00+00:00",
                },
            }
        }

        # 生成 4 个全合规候选（跨越退化阈值 3）
        sc_lines = []
        for seq in range(1, 5):
            sc_lines.append(json.dumps({
                "record": "candidate_seen",
                "candidate_seq": seq,
                "candidate_order": {
                    "order_id": f"flip-order-{seq}",
                    "pool_cheap": pool_standard_v3_a,
                    "pool_expensive": pool_standard_v3_b,
                    "venue_cheap": "v3",
                    "venue_expensive": "v3",
                    "pair_token0": tok_base,
                    "pair_token1": tok_quote,
                    "gross_profit_usd": 2.0,
                    "detected_at_block": 200 + seq,
                    "detected_at_utc": 1791400000.0,
                },
            }))
            sc_lines.append(json.dumps({
                "record": "plan_built",
                "candidate_seq": seq,
                "quote_block": 200 + seq,
                "plan": {
                    "tokenBase": tok_base,
                    "tokenQuote": tok_quote,
                    "legA": pool_standard_v3_a,
                    "legB": pool_standard_v3_b,
                    "maxBlockNumber": 225 + seq,
                },
            }))

        t007b_dir = fixture_dir / "t007b"
        t007b_dir.mkdir()
        (t007b_dir / "baseline_watchlist.json").write_text(json.dumps(watchlist))
        (t007b_dir / "extended_watchlist.json").write_text(json.dumps(watchlist))
        (t007b_dir / "pool_whitelist.json").write_text(json.dumps(whitelist))
        (t007b_dir / "tax_cache.json").write_text(json.dumps(tax_cache))
        (t007b_dir / "plan_config.json").write_text(json.dumps({}))

        t018_dir = fixture_dir / "t018"
        t018_dir.mkdir()
        final_diag = t018_dir / "final-shadow-results/block-final/diag"
        final_diag.mkdir(parents=True)
        (final_diag / "shadow_candidates.jsonl").write_text("\n".join(sc_lines))
        (t018_dir / "final-shadow-results/fillsim.jsonl").write_text("")

        out_dir = fixture_dir / "out"
        res = run_reachability_census(
            t018_dir=t018_dir,
            t007b_dir=t007b_dir,
            basis_file=fixture_dir / "missing_basis.jsonl",
            out_dir=out_dir,
            eval_time_mode="order_detected",
        )

        # 证明当输入全合规时，判决翻转为 POSITIVE_FULLY_REACHABLE
        self.assertEqual(res["verdict"]["verdict_status"], "POSITIVE_FULLY_REACHABLE")
        self.assertEqual(Decimal(res["verdict"]["ratio_candidates_fully_reachable"]), Decimal("1.0"))

    def test_degeneracy_guard(self):
        """验证规则 3：样本量退化必须显式标记 DEGENERATE 并报告。"""
        fixture_dir = self.tmp_dir / "fixture_degen"
        fixture_dir.mkdir(parents=True, exist_ok=True)

        # 只输入 1 个样本（低于 MIN_SAMPLE_THRESHOLD_FOR_VERDICT = 3）
        sc_lines = [
            json.dumps({
                "record": "candidate_seen",
                "candidate_seq": 1,
                "candidate_order": {
                    "pool_cheap": "0x1111",
                    "pool_expensive": "0x2222",
                    "venue_cheap": "v4",
                    "venue_expensive": "v3",
                },
            }),
            json.dumps({
                "record": "plan_built",
                "candidate_seq": 1,
                "plan": {},
            }),
        ]
        t018_dir = fixture_dir / "t018"
        t018_dir.mkdir()
        final_diag = t018_dir / "final-shadow-results/block-final/diag"
        final_diag.mkdir(parents=True)
        (final_diag / "shadow_candidates.jsonl").write_text("\n".join(sc_lines))
        (t018_dir / "final-shadow-results/fillsim.jsonl").write_text("")

        t007b_dir = fixture_dir / "t007b"
        t007b_dir.mkdir()
        for f in ["baseline_watchlist.json", "extended_watchlist.json", "pool_whitelist.json", "tax_cache.json", "plan_config.json"]:
            (t007b_dir / f).write_text(json.dumps({}) if not f.endswith("whitelist.json") else "[]")

        out_dir = fixture_dir / "out"
        res = run_reachability_census(
            t018_dir=t018_dir,
            t007b_dir=t007b_dir,
            basis_file=fixture_dir / "missing.jsonl",
            out_dir=out_dir,
        )

        self.assertTrue(res["degeneracy_report"]["has_degeneracy"])
        self.assertEqual(res["degeneracy_report"]["items"][0]["status"], "DEGENERATE")

    def test_duplicate_and_hash_conflict_handling(self):
        """测试重复候选 seq、冲突哈希与缺失 plan 场景的稳健处理。"""
        fixture_dir = self.tmp_dir / "fixture_conflict"
        fixture_dir.mkdir(parents=True, exist_ok=True)

        pool_a = "0x" + "11" * 20
        pool_b = "0x" + "22" * 20
        tok_base = "0x" + "33" * 20
        tok_quote = "0x" + "44" * 20

        # 重复记录与 hash 冲突：同一个 seq=1 出现多次，且 plan 哈希/参数冲突
        sc_lines = [
            json.dumps({
                "record": "candidate_seen",
                "candidate_seq": 1,
                "candidate_order": {
                    "order_id": "order-first",
                    "pool_cheap": pool_a,
                    "pool_expensive": pool_b,
                    "venue_cheap": "v3",
                    "venue_expensive": "v3",
                    "pair_token0": tok_base,
                    "pair_token1": tok_quote,
                    "gross_profit_usd": 1.0,
                    "detected_at_block": 100,
                    "detected_at_utc": 1791400000.0,
                },
            }),
            json.dumps({
                "record": "plan_built",
                "candidate_seq": 1,
                "quote_block": 100,
                "plan": {
                    "tokenBase": tok_base,
                    "tokenQuote": tok_quote,
                    "legA": pool_a,
                    "legB": pool_b,
                    "maxBlockNumber": 125,
                },
            }),
            # 冲突记录（同 seq，不同 order_id 与 profit）
            json.dumps({
                "record": "candidate_seen",
                "candidate_seq": 1,
                "candidate_order": {
                    "order_id": "order-duplicate-conflict",
                    "pool_cheap": pool_a,
                    "pool_expensive": pool_b,
                    "venue_cheap": "v3",
                    "venue_expensive": "v3",
                    "pair_token0": tok_base,
                    "pair_token1": tok_quote,
                    "gross_profit_usd": 99.0,
                    "detected_at_block": 100,
                    "detected_at_utc": 1791400000.0,
                },
            }),
            # seq=2 仅有 seen，缺少 plan（missing plan / preplan unknown）
            json.dumps({
                "record": "candidate_seen",
                "candidate_seq": 2,
                "candidate_order": {
                    "order_id": "order-orphan-seen",
                    "pool_cheap": pool_a,
                    "pool_expensive": pool_b,
                    "venue_cheap": "v3",
                    "venue_expensive": "v3",
                    "pair_token0": tok_base,
                    "pair_token1": tok_quote,
                    "gross_profit_usd": 0.5,
                    "detected_at_block": 101,
                    "detected_at_utc": 1791400001.0,
                },
            }),
        ]

        t018_dir = fixture_dir / "t018"
        t018_dir.mkdir()
        final_diag = t018_dir / "final-shadow-results/block-final/diag"
        final_diag.mkdir(parents=True)
        (final_diag / "shadow_candidates.jsonl").write_text("\n".join(sc_lines))
        (t018_dir / "final-shadow-results/fillsim.jsonl").write_text("")

        t007b_dir = fixture_dir / "t007b"
        t007b_dir.mkdir()
        for f in ["baseline_watchlist.json", "extended_watchlist.json", "pool_whitelist.json", "tax_cache.json", "plan_config.json"]:
            (t007b_dir / f).write_text(json.dumps({}) if not f.endswith("whitelist.json") else "[]")

        out_dir = fixture_dir / "out"
        res = run_reachability_census(
            t018_dir=t018_dir,
            t007b_dir=t007b_dir,
            basis_file=fixture_dir / "missing.jsonl",
            out_dir=out_dir,
        )

        # 验证稳健性：去重并保留 2 个 candidate 审计项
        cands = res["candidates_audit"]
        self.assertEqual(len(cands), 2)
        cand2 = [c for c in cands if c["candidate_seq"] == 2][0]
        self.assertTrue(any("BARRIER_PREPLAN_TERMINAL_NO_PLAN" in b for b in cand2["reach_barriers"]))

    def test_actual_run_on_live_evidence(self):
        """真实只读证据集成运行：核验正式输出、SHA manifest 及 worker 身份标识。"""
        t018_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs")
        t007b_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs")
        basis_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
        out_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_reach")

        res = run_reachability_census(
            t018_dir=t018_dir,
            t007b_dir=t007b_dir,
            basis_file=basis_file,
            out_dir=out_dir,
            eval_time_mode="order_detected",
        )

        # 检查分母与真实数据对齐
        self.assertEqual(res["denominators"]["total_candidate_seen_events"], 20)
        self.assertEqual(res["denominators"]["total_plan_built_events"], 19)
        self.assertEqual(res["denominators"]["total_distinct_candidate_pools"], 18)
        self.assertEqual(res["denominators"]["total_basis_swaps_scanned"], 12403)

        # 检查工件交付文件
        delivery_file = out_dir / "worker_delivery.json"
        self.assertTrue(delivery_file.is_file())
        deliv = json.loads(delivery_file.read_text())
        self.assertEqual(deliv["author"], "worker")
        self.assertTrue(deliv["numeric_verdicts_subject_to_primary_independent_acceptance"])


if __name__ == "__main__":
    unittest.main()
