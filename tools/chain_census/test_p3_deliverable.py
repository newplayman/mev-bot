"""单元测试与冒烟测试：P3 离线交付物渲染器 (tools/chain_census/p3_deliverable.py)

测试覆盖:
1. 动态判据测试: 合成修改 comparable 金额能够严格改变比率与速率 (验证无预先写死结论)；
2. 必需字段校验: 缺少必需 aggregate 字段立即失败抛错，绝不默默填 0；
3. 部分段防伪门禁: 少于 6 段且未带 --allow-partial 必须报错拒绝生成终版报告；带 --allow-partial 则通过；
4. 判据退化检测: 分母接近 0 或样本量为 0 时显式标记 DEGENERATE 并排除；
5. 真实数据离线冒烟测试: 使用外部磁盘真实的 seg1-4 数据进行离线端到端渲染，输出至 ops/t2/census/T002_drafts，核对输出文件与关键内容。
"""

import copy
import json
import os
import tempfile
import pytest

from tools.chain_census.p3_deliverable import (
    compute_sha256,
    evaluate_evidence_and_verdict,
    main,
    parse_args,
    render_p3_report_markdown,
    render_p5_opportunity_map_markdown,
    validate_and_load_aggregate,
)


def make_dummy_aggregate_data():
    """构造用于单元测试的标准合成 aggregate 字典骨架。"""
    return {
        "metadata": {
            "n_segments": 4,
            "segments": ["p3_seg1", "p3_seg2", "p3_seg3", "p3_seg4"],
        },
        "totals": {
            "n_segments": 4,
            "total_window_seconds": 57600.0,
            "total_window_hours": 16.0,
            "total_blocks": 560000,
            "rates_per_hour": {
                "clusters_value_usd_per_hour": 100.0,
                "chainwide_realized_net_usd_per_hour": 100.0,
                "intra_block_value_usd_per_hour": 200.0,
                "comparable_denominator_net_usd_per_hour": 10.0,
            },
            "clusters_total": {
                "n_clusters": 500,
                "value_sum": 1600.0,
            },
            "intra_block_total": {
                "clusters": 800,
                "value_sum_usd": 3200.0,
            },
            "chainwide_realized_total": {
                "count": 10000,
                "gross_usd": 2000.0,
                "gas_usd": 400.0,
                "net_usd": 1600.0,
            },
            "hooked_subset_total": {
                "count": 2000,
                "gross_usd": 1000.0,
                "gas_usd": 100.0,
                "net_usd": 900.0,
            },
            "legs_distribution_total": {
                "2": {"count": 4000, "gross_usd": 400.0, "net_usd": 300.0},
                "3": {"count": 5000, "gross_usd": 1200.0, "net_usd": 1000.0},
                "4+": {"count": 1000, "gross_usd": 400.0, "net_usd": 300.0},
            },
            "gap_waterfall_total": {
                "classes": {
                    "hooked_v4": {"count": 2000, "gross_usd": 1000.0, "gas_usd": 100.0, "net_usd": 900.0},
                    "three_plus_leg": {"count": 6000, "gross_usd": 1600.0, "gas_usd": 300.0, "net_usd": 1300.0},
                    "coverage_gap": {"count": 0, "gross_usd": 0.0, "gas_usd": 0.0, "net_usd": 0.0},
                    "comparable_matched": {"count": 1000, "gross_usd": 200.0, "gas_usd": 40.0, "net_usd": 160.0},
                    "intra_block_neutralised": {"count": 500, "gross_usd": 50.0, "gas_usd": 10.0, "net_usd": 40.0},
                    "unknown": {"count": 500, "gross_usd": 50.0, "gas_usd": 10.0, "net_usd": 40.0},
                },
                "comparable_denominator": {
                    "count": 2000,
                    "gross_usd": 300.0,
                    "gas_usd": 60.0,
                    "net_usd": 240.0,
                },
            },
            "incumbent_actual_vs_theoretical_total": {
                "matched": 1000,
                "theoretical_sum": 200.0,
                "actual_n": 1000,
                "actual_sum": 160.0,
            },
            "cluster_actual_vs_theoretical_total": {
                "clusters_with_confirmed": 400,
                "theoretical_sum": 1200.0,
                "actual_sum": 1000.0,
            },
            "top5_robustness": {
                "clusters_ex_top5_segment_sum": 1000.0,
                "chainwide_ex_top5_segment_sum": 1100.0,
                "hooked_ex_top5_segment_sum": 600.0,
            },
        },
        "segments": [
            {
                "seg_name": "p3_seg1",
                "from_block": 100,
                "to_block": 200,
                "blocks": 101,
                "window_seconds": 14400.0,
                "report_flags": ["VENUE_UNHEALTHY"],
                "clusters": {"value_sum": 400.0, "ex_top5_value_sum": 250.0},
                "intra_block": {"value_sum_usd": 800.0},
                "chainwide_realized": {"net_usd": 400.0, "ex_top5_net_usd": 275.0},
                "hooked_subset": {"net_usd": 225.0},
                "legs_distribution": {
                    "2": {"count": 1000},
                    "3": {"count": 1250},
                    "4+": {"count": 250},
                },
                "note": "正常",
            }
        ],
        "hourly_series": [
            {
                "global_hour": 1,
                "seg_name": "p3_seg1",
                "bucket": 0,
                "our_value_usd": 100.0,
                "intra_block_value_usd": 200.0,
                "chainwide_net_usd": 100.0,
                "chainwide_count": 250,
                "missing": False,
                "note": "",
            }
        ],
    }


def test_synthetic_alteration_changes_ratio_and_rates():
    """测试要求 1: 合成修改 comparable 金额能够严格改变比率与速率，证明未写死。"""
    agg = make_dummy_aggregate_data()
    totals1 = copy.deepcopy(agg["totals"])

    # 场景 1: comparable_denominator net_usd = 160.0 (在 cw_net = 1600.0 下，比例应为 10.00%)
    totals1["gap_waterfall_total"]["comparable_denominator"]["net_usd"] = 160.0
    totals1["rates_per_hour"]["comparable_denominator_net_usd_per_hour"] = 160.0 / 16.0  # 10.0 $/h
    eval1 = evaluate_evidence_and_verdict(totals1)

    assert eval1["gates"]["comparable_ratio"]["status"] == "OK"
    assert pytest.approx(eval1["gates"]["comparable_ratio"]["value"], rel=1e-4) == 0.10
    assert "10.00%" in eval1["gates"]["comparable_ratio"]["formula"]
    assert "10.00%" in eval1["verdict_rationale"]
    assert pytest.approx(eval1["rates"]["comp_gap"], rel=1e-4) == (100.0 - 10.0)

    # 场景 2: comparable_denominator net_usd 修改为 800.0 (比例翻倍至 50.00%)
    totals2 = copy.deepcopy(agg["totals"])
    totals2["gap_waterfall_total"]["comparable_denominator"]["net_usd"] = 800.0
    totals2["rates_per_hour"]["comparable_denominator_net_usd_per_hour"] = 800.0 / 16.0  # 50.0 $/h
    eval2 = evaluate_evidence_and_verdict(totals2)

    assert eval2["gates"]["comparable_ratio"]["status"] == "OK"
    assert pytest.approx(eval2["gates"]["comparable_ratio"]["value"], rel=1e-4) == 0.50
    assert "50.00%" in eval2["gates"]["comparable_ratio"]["formula"]
    assert "50.00%" in eval2["verdict_rationale"]
    assert pytest.approx(eval2["rates"]["comp_gap"], rel=1e-4) == (100.0 - 50.0)

    # 验证 Markdown 渲染中反映了该动态变化
    agg1 = copy.deepcopy(agg)
    agg1["totals"] = totals1
    md1 = render_p3_report_markdown(
        agg_data=agg1,
        segs=["/dummy/p3_seg1"],
        agg_path="/dummy/agg.json",
        bypass_paths=[],
        allow_partial=True,
        eval_result=eval1,
    )
    assert "$160.00 / $1600.00 = 10.00%" in md1

    agg2 = copy.deepcopy(agg)
    agg2["totals"] = totals2
    md2 = render_p3_report_markdown(
        agg_data=agg2,
        segs=["/dummy/p3_seg1"],
        agg_path="/dummy/agg.json",
        bypass_paths=[],
        allow_partial=True,
        eval_result=eval2,
    )
    assert "$800.00 / $1600.00 = 50.00%" in md2
    assert "$160.00 / $1600.00 = 10.00%" not in md2


def test_missing_required_aggregate_field_fails():
    """测试要求 2: 缺少必需 aggregate 字段时失败抛错，绝不默认为 0。"""
    agg = make_dummy_aggregate_data()

    with tempfile.TemporaryDirectory() as tmpdir:
        # 1. 缺少顶层 totals
        bad_agg_1 = copy.deepcopy(agg)
        del bad_agg_1["totals"]
        path1 = os.path.join(tmpdir, "bad1.json")
        with open(path1, "w") as f:
            json.dump(bad_agg_1, f)

        with pytest.raises(KeyError) as exc_info:
            validate_and_load_aggregate(path1, ["/dummy/seg1"], allow_partial=True)
        assert "totals" in str(exc_info.value)

        # 2. 缺少 totals 中的 rates_per_hour
        bad_agg_2 = copy.deepcopy(agg)
        del bad_agg_2["totals"]["rates_per_hour"]
        path2 = os.path.join(tmpdir, "bad2.json")
        with open(path2, "w") as f:
            json.dump(bad_agg_2, f)

        with pytest.raises(KeyError) as exc_info:
            validate_and_load_aggregate(path2, ["/dummy/seg1"], allow_partial=True)
        assert "rates_per_hour" in str(exc_info.value)


def test_no_partial_dataset_advertised_as_final_six_segment():
    """测试要求 3: 部分数据集必须显式传 --allow-partial，否则阻止冒充 6 段终版。"""
    agg = make_dummy_aggregate_data()

    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "agg.json")
        with open(path, "w") as f:
            json.dump(agg, f)

        # 仅传入 4 段且未加 --allow-partial -> 必须抛出 ValueError
        four_segs = ["/dummy/seg1", "/dummy/seg2", "/dummy/seg3", "/dummy/seg4"]
        with pytest.raises(ValueError) as exc_info:
            validate_and_load_aggregate(path, four_segs, allow_partial=False)
        assert "--allow-partial" in str(exc_info.value)

        # 传入 --allow-partial=True -> 允许通过
        loaded = validate_and_load_aggregate(path, four_segs, allow_partial=True)
        assert loaded["totals"]["n_segments"] == 4


def test_verdict_degeneracy_detection():
    """测试要求: 分母接近 0 或样本量为 0 时，自动检测 DEGENERATE 并排除出总判。"""
    agg = make_dummy_aggregate_data()
    totals = copy.deepcopy(agg["totals"])

    # 分母 cw_net 置为 0
    totals["chainwide_realized_total"]["net_usd"] = 0.0
    totals["chainwide_realized_total"]["count"] = 0

    eval_res = evaluate_evidence_and_verdict(totals)
    assert eval_res["gates"]["comparable_ratio"]["status"] == "DEGENERATE"
    assert "判据退化" in eval_res["gates"]["comparable_ratio"]["reason"] or "接近零" in eval_res["gates"]["comparable_ratio"]["reason"]


def test_actual_offline_seg1_4_smoke():
    """测试要求 4: 真实离线 seg1-4 冒烟测试，输出到 ops/t2/census/T002_drafts。"""
    base_artifact = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census"
    agg_json = os.path.join(base_artifact, "p3_aggregate_seg1_4.json")
    seg_dirs = [
        os.path.join(base_artifact, "p3_seg1"),
        os.path.join(base_artifact, "p3_seg2"),
        os.path.join(base_artifact, "p3_seg3"),
        os.path.join(base_artifact, "p3_seg4"),
    ]
    out_drafts = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T002_drafts"

    if not os.path.isfile(agg_json) or not all(os.path.isdir(d) for d in seg_dirs):
        pytest.skip("外部磁盘数据路径不存在，跳过真实冒烟测试")

    cmd_args = [
        "--aggregate", agg_json,
        "--segs", *seg_dirs,
        "--out-dir", out_drafts,
        "--allow-partial",
    ]

    ret = main(cmd_args)
    assert ret == 0

    # 验证输出文件存在
    p3_report = os.path.join(out_drafts, "P3_REPORT_24H_CN.md")
    p5_map = os.path.join(out_drafts, "P5_OPPORTUNITY_MAP_CN.md")
    sums_file = os.path.join(out_drafts, "SHA256SUMS")

    assert os.path.isfile(p3_report)
    assert os.path.isfile(p5_map)
    assert os.path.isfile(sums_file)

    with open(p3_report, "r", encoding="utf-8") as f:
        p3_content = f.read()

    with open(p5_map, "r", encoding="utf-8") as f:
        p5_content = f.read()

    # 验证 P3 报告包含关键要素
    assert "VENUE_UNHEALTHY" in p3_content
    assert "ATTRIBUTION_LOW_COVERAGE" in p3_content
    assert "PARTIAL_DRAFT" in p3_content
    assert "段内口径，非全局去前5" in p3_content
    assert "$103.79/h" in p3_content or "$103.8" in p3_content
    assert "$107.14/h" in p3_content or "$107.1" in p3_content
    assert "$18.24/h" in p3_content or "$18.2" in p3_content
    assert "$1068.8" in p3_content
    assert "$396.9" in p3_content
    assert "$393.1" in p3_content
    assert "unallocated ~$13" in p3_content
    assert "继续观察（无实盘EV/live建议）" in p3_content

    # 验证 P5 地图要素
    assert "source-window-only" in p5_content
    assert "抽样为 0 并非不存在的证据" in p5_content
    assert "绝非 24 小时全局外推" in p5_content
