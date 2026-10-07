"""单元测试：P3 跨段汇总脚本 (tools/chain_census/p3_aggregate.py)

测试覆盖:
1. 相加口径: 检验可加量正确相加，不可加量（中位数、集中度）绝不被相加或平均。
2. 缺桶补 0: 检验时间桶序列跳跃时正确补 0 并添加 missing 标注。
3. 段缺失报错: 检验缺少目录、缺少 report_final、缺少 report_cw2 时正确抛错并退出。
4. 注记挂载与速率计算: 检验 --notes 正确解析附带，$/h 正确计算。
5. 真实数据测试 (若可用): 用 seg1-seg4 真实 JSON 验证端到端跑通。
"""

import json
import os
import tempfile
import pytest

from tools.chain_census.p3_aggregate import (
    aggregate_metrics,
    extract_segment_metrics,
    load_single_segment,
    main,
    parse_notes_arg,
    stitch_hourly_series,
)


def make_dummy_final(from_b=100, to_b=200, win_sec=3600.0, n_cl=10, val_sum=100.0, p50=5.0):
    return {
        "from_block": from_b,
        "to_block": to_b,
        "blocks": to_b - from_b + 1,
        "window_seconds": win_sec,
        "report_flags": ["VENUE_UNHEALTHY"],
        "clusters": {
            "n_clusters": n_cl,
            "value_sum": val_sum,
            "value_p50": p50,
            "value_p90": p50 * 2,
            "duration_p50": 1.0,
            "duration_p90": 2.0,
            "ex_top5": {"value_sum": val_sum * 0.6},
        },
        "intra_block_only": {
            "post_dedup": {"clusters": 5, "value_sum_usd": 50.0},
            "pre_dedup": {"count": 12, "peak_sum_usd": 120.0},
        },
        "time_series": {
            "buckets": [
                {"bucket": 0, "clusters": 6, "cluster_value_usd": 60.0, "intra_block_value_usd": 30.0, "partial": False},
                {"bucket": 1, "clusters": 4, "cluster_value_usd": 40.0, "intra_block_value_usd": 20.0, "partial": False},
            ]
        },
    }


def make_dummy_cw2(from_b=100, to_b=200, win_sec=3600.0, cw_cnt=20, gross=200.0, gas=20.0, net=180.0, top1=0.3):
    return {
        "from_block": from_b,
        "to_block": to_b,
        "blocks": to_b - from_b + 1,
        "window_seconds": win_sec,
        "report_flags": ["VENUE_UNHEALTHY"],
        "chainwide_realized": {
            "total": {"count": cw_cnt, "gross_usd": gross, "gas_usd": gas, "net_usd": net},
            "tail_robustness": {
                "all": {"ex_top5_total_usd": net * 0.5},
                "hooked": {"ex_top5_total_usd": net * 0.2},
            },
            "concentration": {"top1_share": top1, "top3_share": top1 + 0.1, "top5_share": top1 + 0.2},
            "by_hooked": {
                "touches_hooked_v4": {"count": 8, "gross_usd": 80.0, "gas_usd": 8.0, "net_usd": 72.0}
            },
            "by_legs": {
                "2": {"count": 10, "net_usd": 90.0, "gross_usd": 100.0},
                "3": {"count": 8, "net_usd": 72.0, "gross_usd": 80.0},
                "4+": {"count": 2, "net_usd": 18.0, "gross_usd": 20.0},
            },
            "hourly": {
                "buckets": [
                    {"bucket": 0, "count": 11, "net_usd": 100.0, "partial": False},
                    {"bucket": 1, "count": 9, "net_usd": 80.0, "partial": False},
                ]
            },
        },
        "gap_waterfall": {
            "classes": [
                {"class": "hooked_v4", "count": 8, "gross_usd": 80.0, "gas_usd": 8.0, "net_usd": 72.0, "net_n": 8},
                {"class": "three_plus_leg", "count": 2, "gross_usd": 20.0, "gas_usd": 2.0, "net_usd": 18.0, "net_n": 2},
                {"class": "coverage_gap", "count": 0, "gross_usd": 0.0, "gas_usd": 0.0, "net_usd": 0.0, "net_n": 0},
                {"class": "comparable_matched", "count": 5, "gross_usd": 50.0, "gas_usd": 5.0, "net_usd": 45.0, "net_n": 5},
                {"class": "intra_block_neutralised", "count": 1, "gross_usd": 10.0, "gas_usd": 1.0, "net_usd": 9.0, "net_n": 1},
                {"class": "unknown", "count": 4, "gross_usd": 40.0, "gas_usd": 4.0, "net_usd": 36.0, "net_n": 4},
            ],
            "comparable_denominator": {"count": 10, "gross_usd": 100.0, "gas_usd": 10.0, "net_usd": 90.0, "net_n": 10},
        },
        "incumbent_actual_vs_theoretical": {
            "confirmed_only": {
                "matched": 5,
                "theoretical_sum": 60.0,
                "theoretical_median": 12.0,
                "actual_n": 5,
                "actual_sum": 50.0,
                "actual_median": 10.0,
            }
        },
        "cluster_actual_vs_theoretical": {
            "clusters_with_confirmed_incumbent": 4,
            "theoretical_sum": 70.0,
            "theoretical_median": 15.0,
            "actual_sum": 50.0,
            "actual_median": 10.0,
        },
    }


def test_additive_and_non_additive_distinction():
    """测试可加量相加 vs 不可加量不被相加。"""
    seg1 = extract_segment_metrics("p3_seg1", make_dummy_final(1, 100, 3600.0, 10, 100.0, p50=5.0),
                                   make_dummy_cw2(1, 100, 3600.0, 20, 200.0, 20.0, 180.0, top1=0.4))
    seg2 = extract_segment_metrics("p3_seg2", make_dummy_final(101, 200, 7200.0, 15, 150.0, p50=8.0),
                                   make_dummy_cw2(101, 200, 7200.0, 30, 300.0, 30.0, 270.0, top1=0.2))

    totals = aggregate_metrics([seg1, seg2])

    # 1. 验证可加量是各段相加
    assert totals["total_window_seconds"] == 3600.0 + 7200.0 == 10800.0
    assert totals["total_blocks"] == 100 + 100 == 200
    assert totals["clusters_total"]["count"] == 10 + 15 == 25
    assert totals["clusters_total"]["value_sum_usd"] == 100.0 + 150.0 == 250.0
    assert totals["chainwide_realized_total"]["count"] == 20 + 30 == 50
    assert totals["chainwide_realized_total"]["net_usd"] == 180.0 + 270.0 == 450.0

    # 2. 验证速率 $/h = 合计 / 总秒数 * 3600
    # 总小时 = 10800 / 3600 = 3.0 h
    # 我方簇 $/h = 250.0 / 3.0 = 83.333...
    assert pytest.approx(totals["rates_per_hour"]["clusters_value_usd_per_hour"], 0.01) == 250.0 / 3.0
    assert pytest.approx(totals["rates_per_hour"]["chainwide_realized_net_usd_per_hour"], 0.01) == 450.0 / 3.0

    # 3. 验证不可加量:
    # 汇总结果中不存在简单的 p50_sum 或 top1_share_sum
    assert "value_p50" not in totals["clusters_total"]
    assert "top1_share" not in totals["chainwide_realized_total"]
    # 不可加量仅在 non_additive_summary 中逐段列出
    na_list = totals["non_additive_summary"]["per_segment_non_additives"]
    assert len(na_list) == 2
    assert na_list[0]["clusters_value_p50"] == 5.0
    assert na_list[1]["clusters_value_p50"] == 8.0
    assert na_list[0]["chainwide_top1_share"] == 0.4
    assert na_list[1]["chainwide_top1_share"] == 0.2


def test_missing_bucket_padding_with_zero():
    """测试缺桶补 0 与标注机制。"""
    # 构造一个有桶缺失的段: 有 bucket 0 和 bucket 2，缺少 bucket 1
    final_with_hole = {
        "from_block": 1,
        "to_block": 100,
        "blocks": 100,
        "window_seconds": 3600.0 * 3,
        "clusters": {"n_clusters": 5, "value_sum": 50.0},
        "intra_block_only": {"post_dedup": {"clusters": 2, "value_sum_usd": 20.0}},
        "time_series": {
            "buckets": [
                {"bucket": 0, "clusters": 3, "cluster_value_usd": 30.0, "intra_block_value_usd": 10.0, "partial": False},
                # bucket 1 缺失
                {"bucket": 2, "clusters": 2, "cluster_value_usd": 20.0, "intra_block_value_usd": 10.0, "partial": False},
            ]
        },
    }
    cw2_with_hole = {
        "from_block": 1,
        "to_block": 100,
        "blocks": 100,
        "window_seconds": 3600.0 * 3,
        "chainwide_realized": {
            "total": {"count": 10, "gross_usd": 100.0, "gas_usd": 10.0, "net_usd": 90.0},
            "hourly": {
                "buckets": [
                    {"bucket": 0, "count": 6, "net_usd": 60.0, "partial": False},
                    # bucket 1 缺失
                    {"bucket": 2, "count": 4, "net_usd": 30.0, "partial": False},
                ]
            },
        },
        "gap_waterfall": {"classes": [], "comparable_denominator": {}},
        "incumbent_actual_vs_theoretical": {},
        "cluster_actual_vs_theoretical": {},
    }

    seg = extract_segment_metrics("p3_seg_hole", final_with_hole, cw2_with_hole)
    series = stitch_hourly_series([seg])

    assert len(series) == 3
    # bucket 0 正常
    assert series[0]["bucket"] == 0
    assert series[0]["missing"] is False
    assert series[0]["our_clusters"] == 3
    assert series[0]["chainwide_count"] == 6

    # bucket 1 补 0 并标记 missing
    assert series[1]["bucket"] == 1
    assert series[1]["missing"] is True
    assert series[1]["our_clusters"] == 0
    assert series[1]["our_value_usd"] == 0.0
    assert series[1]["chainwide_count"] == 0
    assert series[1]["chainwide_net_usd"] == 0.0
    assert "补0" in series[1]["note"]

    # bucket 2 正常
    assert series[2]["bucket"] == 2
    assert series[2]["missing"] is False
    assert series[2]["our_clusters"] == 2


def test_segment_missing_raises_error():
    """测试段缺失（目录不存在、缺少 report_final、缺少 report_cw2）时报错。"""
    with tempfile.TemporaryDirectory() as tmpdir:
        non_existent_dir = os.path.join(tmpdir, "p3_seg99")

        # 1. 目录不存在
        with pytest.raises(FileNotFoundError, match="段目录不存在"):
            load_single_segment(non_existent_dir)

        # 2. 缺少 report_final
        seg_dir = os.path.join(tmpdir, "p3_seg1")
        os.makedirs(seg_dir, exist_ok=True)
        with pytest.raises(FileNotFoundError, match="段缺少引擎口径报告"):
            load_single_segment(seg_dir)

        # 3. 缺少 report_cw2
        os.makedirs(os.path.join(seg_dir, "report_final"), exist_ok=True)
        with open(os.path.join(seg_dir, "report_final", "census_report.json"), "w") as f:
            json.dump({}, f)
        with pytest.raises(FileNotFoundError, match="段缺少全链对手口径报告"):
            load_single_segment(seg_dir)


def test_notes_parsing_and_attachment():
    """测试 --notes 参数解析与段级注记挂载。"""
    # 1. JSON 字符串解析
    notes_json = '{"seg1": "注记1", "p3_seg2": "注记2"}'
    parsed = parse_notes_arg(notes_json)
    assert parsed.get("seg1") == "注记1"
    assert parsed.get("p3_seg2") == "注记2"

    # 2. JSON 文件解析
    with tempfile.NamedTemporaryFile("w", delete=False) as f:
        json.dump({"seg3": "降级窗口"}, f)
        f_path = f.name
    try:
        parsed_file = parse_notes_arg(f_path)
        assert parsed_file.get("seg3") == "降级窗口"
    finally:
        os.remove(f_path)


def test_real_segments_if_available():
    """如果本地存在真实的 seg1..seg4 数据，跑通端到端验证。"""
    base_ops = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census"
    segs = [os.path.join(base_ops, f"p3_seg{i}") for i in range(1, 5)]
    if not all(os.path.isdir(s) for s in segs):
        pytest.skip("真实 seg1-seg4 目录未挂载，跳过真实数据测试")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_json = os.path.join(tmpdir, "out.json")
        out_md = os.path.join(tmpdir, "out.md")
        notes_str = '{"seg3": "02:27–02:41Z 上游 feed 中断降级窗口", "seg1": "fix6 前段 PRE_SIGNAL 约偏低 4%"}'

        ret = main(["--segs"] + segs + ["--notes", notes_str, "--out-json", out_json, "--out-md", out_md])
        assert ret == 0
        assert os.path.isfile(out_json)
        assert os.path.isfile(out_md)

        with open(out_json, "r") as f:
            data = json.load(f)
        assert data["metadata"]["n_segments"] == 4
        assert len(data["segments"]) == 4
        assert len(data["hourly_series"]) == 20  # 4 段 * 5 桶

        with open(out_md, "r") as f:
            md_text = f.read()
        assert "P3 跨段汇总报告" in md_text
        assert "02:27–02:41Z 上游 feed 中断降级窗口" in md_text
        assert "fix6 前段 PRE_SIGNAL 约偏低 4%" in md_text
