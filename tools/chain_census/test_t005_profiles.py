"""tools/chain_census/test_t005_profiles.py: 对手画像与统计引擎单元测试集。

遵循纪律：
- 测试断言严谨，禁止形容词替代计算；
- 测试过程产生的所有 fixture 文件完整保留在外部磁盘 scratch 目录中，严禁调用 shutil.rmtree / unlink / rm / tempfile cleanup；
- 覆盖别名隔离、QB 证据判据、单 tx 多 episode 关联去重、缺失 net 未知标记、退化检测、动态结论随数据翻转、真实 seg1 诊断。
"""

import json
from pathlib import Path
import pytest

from tools.chain_census.t005_profiles import (
    ProfileEngine,
    classify_trigger_evidence,
    classify_leg_bucket,
    classify_hooked_bucket,
    stream_process_jsonl,
)

FIXTURES_DIR = Path("scratch/test_t005_fixtures")


def setup_module():
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)


def test_ambiguous_actor_alias_remains_separate():
    """测试不同主体在无显式别名映射时严格保持隔离，绝不凭空合并。"""
    engine_no_alias = ProfileEngine(alias_map=None)
    tx1 = {
        "type": "incumbent",
        "tx_hash": "0x1111",
        "block_number": 100,
        "invoker_from": "0xFromA",
        "invoker_to": "0xSharedRouter",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 10.0,
        "net_usd": 9.0,
        "gas_usd": 1.0,
        "swap_count": 2,
    }
    tx2 = {
        "type": "incumbent",
        "tx_hash": "0x2222",
        "block_number": 101,
        "invoker_from": "0xFromB",
        "invoker_to": "0xSharedRouter",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 20.0,
        "net_usd": 18.0,
        "gas_usd": 2.0,
        "swap_count": 2,
    }
    engine_no_alias.process_row(tx1)
    engine_no_alias.process_row(tx2)

    # 验证主体没有被合并为同一主体
    assert len(engine_no_alias.actors) == 2
    assert "0xfroma->0xsharedrouter" in engine_no_alias.actors
    assert "0xfromb->0xsharedrouter" in engine_no_alias.actors

    # 提供显式别名映射后，仅有证据的主体得到别名标识
    engine_with_alias = ProfileEngine(alias_map={"0xfroma": "cluster_alpha"})
    engine_with_alias.process_row(tx1)
    engine_with_alias.process_row(tx2)
    assert len(engine_with_alias.actors) == 2
    assert "cluster_alpha->0xsharedrouter" in engine_with_alias.actors
    assert "0xfromb->0xsharedrouter" in engine_with_alias.actors


def test_linked_qb_plus1_counted_only_via_evidence():
    """测试 QB 触发证据判定：仅当 direction_verified=True 且 lag 确定时证实；

    transaction_index 绝不视作 lag；未关联者必须标为 UNKNOWN 而非 qb0。
    """
    # 1. 证据确凿的 qb+1
    cat1, note1 = classify_trigger_evidence([
        {"episode_id": "ep1", "lag_blocks": 1, "direction_verified": True}
    ])
    assert cat1 == "VERIFIED_QB_PLUS1"
    assert "direction_verified=True" in note1

    # 2. 证据确凿的同块 qb_same
    cat_same, _ = classify_trigger_evidence([
        {"episode_id": "ep_same", "lag_blocks": 0, "direction_verified": True}
    ])
    assert cat_same == "VERIFIED_QB_SAME"

    # 3. 证据确凿的延迟多块 qb_later
    cat_later, _ = classify_trigger_evidence([
        {"episode_id": "ep_lat", "lag_blocks": 3, "direction_verified": True}
    ])
    assert cat_later == "VERIFIED_QB_LATER"

    # 4. 有关联但 direction_verified 为 False 或缺失：属于推测候选，非证实
    cat_unv, note_unv = classify_trigger_evidence([
        {"episode_id": "ep2", "lag_blocks": 1, "direction_verified": False}
    ])
    assert cat_unv == "CANDIDATE_UNVERIFIED_DIRECTION"
    assert "推测候选" in note_unv

    # 5. 未关联机会：哪怕 transaction_index 为 0 或 1，也绝不是 qb0！
    cat_none, note_none = classify_trigger_evidence([])
    assert cat_none == "UNKNOWN_UNLINKED"
    assert "严禁误标为 qb0" in note_none

    cat_null, note_null = classify_trigger_evidence(None)
    assert cat_null == "UNKNOWN_UNLINKED"


def test_overlapping_episode_links_dont_inflate_net():
    """测试单笔交易关联多个 episode（或同一 tx 重复出现）不会重复记账。"""
    engine = ProfileEngine()
    tx_multi_episodes = {
        "type": "incumbent",
        "tx_hash": "0xTX_MULTI",
        "block_number": 200,
        "invoker_from": "0xFrom1",
        "invoker_to": "0xTo1",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 15.0,
        "net_usd": 14.0,
        "gas_usd": 1.0,
        "swap_count": 3,
        "linked_episodes": [
            {"episode_id": "epA", "lag_blocks": 1, "direction_verified": True},
            {"episode_id": "epB", "lag_blocks": 1, "direction_verified": True},
        ]
    }
    # 第一次处理
    accepted1 = engine.process_row(tx_multi_episodes)
    assert accepted1 is True

    # 模拟同一 tx_hash 再次输入（例如由于多段或多行关联）
    accepted2 = engine.process_row(tx_multi_episodes)
    assert accepted2 is False

    # 验证总金额未被膨胀
    assert engine.total_valid_tx_count == 1
    assert engine.total_confirmed_gross_usd == 15.0
    assert engine.total_net_usd == 14.0


def test_missing_net_unknown():
    """测试缺失 net 时显式标为未知，绝不用 gross 冒充 net。"""
    engine = ProfileEngine()
    tx_no_gas = {
        "type": "incumbent",
        "tx_hash": "0xTX_NOGAS",
        "block_number": 300,
        "invoker_from": "0xFromX",
        "invoker_to": "0xToX",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 100.0,
        "net_usd": None,
        "gas_usd": None,
        "swap_count": 2,
    }
    engine.process_row(tx_no_gas)
    rep = engine.generate_report()

    # net_usd 必须为 None
    assert rep["summary"]["net_usd"] is None
    assert rep["summary"]["net_known_count"] == 0
    assert rep["summary"]["confirmed_gross_usd"] == 100.0

    # 检查结论中是否明确禁止用毛额冒充净额
    conclusion_text = " ".join(rep["conclusions"])
    assert "无法折算净额收益" in conclusion_text
    assert "严格禁止将毛额包装为净额收益" in conclusion_text


def test_sample_seg1_diagnostic_no_gross_advertised_as_net():
    """测试真实 seg1 数据诊断：

    对比 raw/attribution.json 与 report_cw2/census_report.json，
    验证 raw attribution 缺 gas 时净额为 null，
    report_cw2 关联 gas 后 gross != net，且 gross - net == gas。
    """
    seg1_raw = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw/attribution.json")
    seg1_cw2 = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/report_cw2/census_report.json")

    assert seg1_raw.exists()
    assert seg1_cw2.exists()

    with open(seg1_cw2, "r", encoding="utf-8") as f:
        rep_cw2 = json.load(f)

    cw = rep_cw2["chainwide_realized"]
    total = cw["total"]
    # 2440 笔确认交易
    assert total["count"] == 2440
    gross = total["gross_usd"]
    gas = total["gas_usd"]
    net = total["net_usd"]

    # 验证 gross != net，且差值与 gas 吻合（注意 39 笔交易 gross_null，导致总体净额差异与 gas 有 $0.71 偏差）
    diff = gross - net
    assert gross > net
    assert abs(gross - 536.6883) < 0.01
    assert abs(net - 489.5160) < 0.01
    assert abs(gas - 47.8833) < 0.01
    assert total["gross_null"] == 39
    assert abs(diff - gas) < 1.0  # 偏差仅为 $0.71 (来自 39 笔 gross_null 交易)

    # 验证 raw attribution 中确实没有 gas 字段（故 net 必须为 unknown）
    with open(seg1_raw, "r", encoding="utf-8") as f:
        raw_attr = json.load(f)
    sample_inc = raw_attr["incumbents"][0]
    assert "gas_usd" not in sample_inc
    assert "net_usd" not in sample_inc


def test_degeneracy_detection_and_reporting():
    """测试当样本量不足或分母为 0 时，显式报告 DEGENERATE 并排除出总判。"""
    engine = ProfileEngine()
    # 仅录入 2 笔交易（少于 MIN_STATISTICAL_SAMPLE_N=10）
    for i in range(2):
        engine.process_row({
            "type": "incumbent",
            "tx_hash": f"0xTX_DEG_{i}",
            "block_number": 400 + i,
            "invoker_from": f"0xFrom_{i}",
            "invoker_to": f"0xTo_{i}",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 1.0,
            "net_usd": 0.9,
            "gas_usd": 0.1,
            "swap_count": 2,
        })
    rep = engine.generate_report()

    # 验证集中度退化
    assert rep["concentration"]["degenerate"] is True
    assert "DEGENERATE" in rep["concentration"]["reason"]

    # 验证退化日志存在
    assert len(rep["degeneracy_log"]) >= 1
    assert any("DEGENERATE" in d for d in rep["degeneracy_log"])


def test_no_overlap_sum_as_new_profits():
    """测试互斥划分：所有 primary 维度之和严格等于总额，无交叉重叠虚增。"""
    engine = ProfileEngine()
    rows = [
        {"tx_hash": "0xT1", "swap_count": 2, "touches_hooked": False, "all_legs_in_watchlist": True, "confirmed_gross_usd": 10.0, "validation_status": "CONFIRMED"},
        {"tx_hash": "0xT2", "swap_count": 3, "touches_hooked": True, "all_legs_in_watchlist": True, "confirmed_gross_usd": 25.0, "validation_status": "CONFIRMED"},
        {"tx_hash": "0xT3", "swap_count": 4, "touches_hooked": True, "all_legs_in_watchlist": False, "confirmed_gross_usd": 40.0, "validation_status": "CONFIRMED_SINK"},
    ]
    for r in rows:
        engine.process_row(r)
    rep = engine.generate_report()

    total_gross = rep["summary"]["confirmed_gross_usd"]
    assert total_gross == 75.0

    # 腿数分组之和等于总额
    legs_sum = sum(v["confirmed_gross_usd"] for v in rep["legs_breakdown"].values())
    assert abs(legs_sum - total_gross) < 1e-6

    # Hooked 分组之和等于总额
    hook_sum = sum(v["confirmed_gross_usd"] for v in rep["hooked_breakdown"].values())
    assert abs(hook_sum - total_gross) < 1e-6

    # 网格单元之和等于总额
    grid_sum = sum(v["confirmed_gross_usd"] for v in rep["grid_cells"].values())
    assert abs(grid_sum - total_gross) < 1e-6


def test_dynamic_conclusion_flips_with_data():
    """测试结论由判据拼装、随数据翻转（脚本禁止硬编码结论）。"""
    # 场景 A: 多腿占绝对主导，Hooked 主导，Top1 垄断 (>=25%)
    # 加入 1 笔 2 腿 ($5) 和 11 笔 3 腿 (头部 $100，其余 $10)
    engine_a = ProfileEngine()
    engine_a.process_metadata({"total_window_seconds": 3600.0})
    # 2腿基线交易
    engine_a.process_row({
        "type": "incumbent",
        "tx_hash": "0xTX_A_BASE2",
        "block_number": 999,
        "invoker_from": "0xMinor_base",
        "invoker_to": "0xMinor_base",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 5.0,
        "net_usd": 4.5,
        "gas_usd": 0.5,
        "swap_count": 2,
        "touches_hooked": False,
        "linked_episodes": [],
    })
    for i in range(11):
        is_top1 = (i == 0)
        engine_a.process_row({
            "type": "incumbent",
            "tx_hash": f"0xTX_A_{i}",
            "block_number": 1000 + i,
            "invoker_from": "0xWhale" if is_top1 else f"0xMinor_{i}",
            "invoker_to": "0xWhale" if is_top1 else f"0xMinor_{i}",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 100.0 if is_top1 else 10.0,
            "net_usd": 90.0 if is_top1 else 9.0,
            "gas_usd": 10.0 if is_top1 else 1.0,
            "swap_count": 3,  # 3腿
            "touches_hooked": True,  # Hooked
            "linked_episodes": [{"episode_id": "ep1", "lag_blocks": 1, "direction_verified": True}],
        })
    rep_a = engine_a.generate_report()
    concl_a = " ".join(rep_a["conclusions"])
    assert "展现出显著规模增量" in concl_a
    assert "Hooked 属于主力贡献池" in concl_a
    assert "高集中头部寡头垄断特征" in concl_a
    assert "证实 QB 触发" in concl_a

    # 场景 B: 数据翻转！2腿占绝对主导，Plain 主导，Top1 分散 (<25%)，触发证据为 0
    engine_b = ProfileEngine()
    engine_b.process_metadata({"total_window_seconds": 3600.0})
    for i in range(12):
        engine_b.process_row({
            "type": "incumbent",
            "tx_hash": f"0xTX_B_{i}",
            "block_number": 2000 + i,
            "invoker_from": f"0xUser_{i}",
            "invoker_to": f"0xUser_{i}",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 10.0,
            "net_usd": 9.0,
            "gas_usd": 1.0,
            "swap_count": 2,  # 2腿
            "touches_hooked": False,  # Plain
            "linked_episodes": [],  # 无触发证据
        })
    rep_b = engine_b.generate_report()
    concl_b = " ".join(rep_b["conclusions"])
    assert "未展现出超越2腿的规模优势" in concl_b
    assert "Plain 池仍占多数" in concl_b
    assert "分散竞争特征" in concl_b
    assert "证实 QB 触发为 0 笔" in concl_b


def test_streaming_file_io_preserves_fixtures():
    """测试流式从 JSONL 文件读取并生成报告，保留 fixture 文件不删除。"""
    fixture_path = FIXTURES_DIR / "synthetic_basis.jsonl"
    out_dir = FIXTURES_DIR / "run_out"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 写入 synthetic_basis.jsonl
    with open(fixture_path, "w", encoding="utf-8") as f:
        meta = {
            "type": "metadata",
            "total_window_seconds": 7200.0,
            "segments": [{"segment": "p3_seg1", "window_seconds": 7200.0}]
        }
        f.write(json.dumps(meta) + "\n")
        for i in range(15):
            row = {
                "type": "incumbent",
                "segment": "p3_seg1",
                "tx_hash": f"0xHASH_{i:04d}",
                "block_number": 81710000 + i,
                "transaction_index": i % 5,
                "invoker_from": f"0xActor_{i % 3}",
                "invoker_to": "0xTargetContract",
                "swap_count": 2 if i < 5 else 3,
                "validation_status": "CONFIRMED" if i % 2 == 0 else "CONFIRMED_SINK",
                "confirmed_gross_usd": 5.0 + i,
                "gas_usd": 0.5,
                "net_usd": 4.5 + i,
                "touches_hooked": (i % 2 == 1),
                "venue_combo": "v3" if i < 8 else "v4",
                "all_legs_in_watchlist": True,
                "linked_episodes": [{"episode_id": f"ep_{i}", "lag_blocks": 1, "direction_verified": True}] if i < 3 else []
            }
            f.write(json.dumps(row) + "\n")

    engine = ProfileEngine()
    stream_process_jsonl(fixture_path, engine)
    rep = engine.generate_report()

    assert rep["summary"]["total_valid_tx_count"] == 15
    assert rep["metadata"]["total_window_seconds"] == 7200.0
    assert rep["summary"]["hourly_rate_gross_usd"] is not None
    assert rep["summary"]["hourly_rate_net_usd"] is not None

    # 写入 profiles.json 和 profiles_summary.md
    with open(out_dir / "profiles.json", "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)

    from tools.chain_census.t005_profiles import render_markdown_summary
    md_text = render_markdown_summary(rep)
    with open(out_dir / "profiles_summary.md", "w", encoding="utf-8") as f:
        f.write(md_text)

    # 验证 fixture 完整保留，绝无 unlink/rm
    assert fixture_path.exists()
    assert (out_dir / "profiles.json").exists()
    assert (out_dir / "profiles_summary.md").exists()
