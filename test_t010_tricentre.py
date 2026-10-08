"""单元测试用例：T010 三腿利润集中度审查工具 (test_t010_tricentre.py).

严格覆盖：
1. 重复与冲突检测 (Duplicate & Conflict Detection)
2. 未知价格/无法折算 USD 处理 (Unknown Price & Unmapped Asset Handling)
3. 负净利润保留不截断 (Negative Net USD No Truncation)
4. 不足 3 种代币异常防御 (Insufficient Tokens Handling)
5. 缺失 Hook / None 字段鲁棒性 (Missing Hook & Pool Metadata)
6. 小样本退化判据自审计 (Small Sample Degeneracy n < 5)
7. 分母为 0 退化保护 (Zero Denominator / Time Window Protection)
8. 动态结论拼装与翻转性 (Dynamic Verdict Flipping Without Hardcoded Text)
9. 三大维度正交性与独立性 (Three Dimensions Strict Independence - Cannot Be Added)
"""

from decimal import Decimal
import json
from pathlib import Path
import pytest

from tools.chain_census.t010_tricentre import (
    DEFAULT_MIN_SAMPLE,
    ClusterStat,
    DimensionConcentration,
    FullCensusReport,
    SegmentInfo,
    TxRecord,
    analyze_dimension,
    check_tx_conflict,
    parse_raw_row_to_tx,
    process_census,
    safe_decimal,
)


def make_sample_row(
    tx_hash: str = "0x1111111111111111111111111111111111111111111111111111111111111111",
    block_number: int = 81710000,
    tokens: list[str] = None,
    pools: list[str] = None,
    invoker_from: str = "0xaaa",
    invoker_to: str = "0xbbb",
    swap_count: int = 3,
    validation_status: str = "CONFIRMED",
    net_usd: float = 10.0,
    gross_usd: float = 12.0,
    gas_usd: float = 2.0,
    touches_hooked: bool = False,
    segment: str = "seg1",
) -> dict:
    """生成一条测试用的 JSON 字典行。"""
    if tokens is None:
        tokens = [
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326",
        ]
    if pools is None:
        pools = [
            "0xpool111111111111111111111111111111111111",
            "0xpool222222222222222222222222222222222222",
            "0xpool333333333333333333333333333333333333",
        ]
    return {
        "type": "incumbent",
        "segment": segment,
        "tx_hash": tx_hash,
        "block_number": block_number,
        "transaction_index": 1,
        "invoker_from": invoker_from,
        "invoker_to": invoker_to,
        "swap_count": swap_count,
        "pools": pools,
        "tokens": tokens,
        "cycle_token": tokens[0] if tokens else None,
        "validation_status": validation_status,
        "confirmed_gross_usd": gross_usd,
        "gas_usd": gas_usd,
        "net_usd": net_usd,
        "touches_hooked": touches_hooked,
    }


def test_duplicate_and_conflict_detection(tmp_path: Path) -> None:
    """测试同一 tx_hash 的幂等去重与属性冲突检出。"""
    basis_file = tmp_path / "test_duplicate.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0}],
    }
    tx_identical_1 = make_sample_row(tx_hash="0xdup1", net_usd=10.0)
    tx_identical_2 = make_sample_row(tx_hash="0xdup1", net_usd=10.0)

    # 冲突行：同一 tx_hash 但 net_usd 不同
    tx_conflict_1 = make_sample_row(tx_hash="0xconf", net_usd=5.0)
    tx_conflict_2 = make_sample_row(tx_hash="0xconf", net_usd=99.0)

    with open(basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        f.write(json.dumps(tx_identical_1) + "\n")
        f.write(json.dumps(tx_identical_2) + "\n")
        f.write(json.dumps(tx_conflict_1) + "\n")
        f.write(json.dumps(tx_conflict_2) + "\n")

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path])
    assert report.total_eligible_rows == 4
    assert report.deduplicated_tx_count == 2
    assert report.duplicate_rows_count == 2
    assert report.conflicts_count == 1
    assert len(report.conflict_records) == 1
    assert report.conflict_records[0]["tx_hash"] == "0xconf"


def test_unknown_price_handling(tmp_path: Path) -> None:
    """测试价格未在字典中 (net_usd is None) 的交易处理，验证 unknown_count 累加且不污染 known_net_usd。"""
    basis_file = tmp_path / "test_unknown.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0}],
    }
    tx_known = make_sample_row(tx_hash="0xknown", net_usd=20.0, gross_usd=22.0)
    tx_unknown = make_sample_row(tx_hash="0xunknown", net_usd=None, gross_usd=None, gas_usd=0.05)

    with open(basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        f.write(json.dumps(tx_known) + "\n")
        f.write(json.dumps(tx_unknown) + "\n")

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path])
    assert report.deduplicated_tx_count == 2
    assert report.total_unknown_count == 1
    assert report.total_known_net_usd == Decimal("20.0")
    # 验证维度中的 unknown 统计
    top_cluster = report.token_triplet_dimension.top1_stat
    assert top_cluster is not None
    assert top_cluster.unknown_count == 1
    assert top_cluster.known_net_usd == Decimal("20.0")


def test_negative_net_usd_no_truncation(tmp_path: Path) -> None:
    """测试负净利润不截断，原样保留并参与累加求和。"""
    basis_file = tmp_path / "test_negative.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0}],
    }
    tx_pos = make_sample_row(tx_hash="0xpos", net_usd=10.0)
    tx_neg = make_sample_row(tx_hash="0xneg", net_usd=-3.5)

    with open(basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        f.write(json.dumps(tx_pos) + "\n")
        f.write(json.dumps(tx_neg) + "\n")

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path])
    assert report.deduplicated_tx_count == 2
    assert report.negative_net_count == 1
    assert report.negative_net_total_usd == Decimal("-3.5")
    # 10.0 + (-3.5) = 6.5，负净绝对不能被截断为 10.0
    assert report.total_known_net_usd == Decimal("6.5")


def test_insufficient_tokens_handling(tmp_path: Path) -> None:
    """测试代币不足 3 种时的规范三元组标记与异常隔离。"""
    basis_file = tmp_path / "test_tokens.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0}],
    }
    # 只有 2 种代币的异常三腿
    tx_two_tokens = make_sample_row(
        tx_hash="0xtwo",
        tokens=["0xtoken1", "0xtoken2", "0xtoken1"],
        net_usd=5.0,
    )

    with open(basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        f.write(json.dumps(tx_two_tokens) + "\n")

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path])
    assert report.insufficient_tokens_tx_count == 1
    assert "[INSUFFICIENT_2_TOKENS]" in recs[0].canonical_token_triplet


def test_missing_hook_and_pool_details(tmp_path: Path) -> None:
    """测试 touches_hooked 为 None 或缺失字段的健壮性。"""
    raw_data = {
        "type": "incumbent",
        "segment": "seg1",
        "tx_hash": "0xnohook",
        "block_number": 81710000,
        "swap_count": 3,
        "validation_status": "CONFIRMED_SINK",
        "tokens": ["0xa", "0xb", "0xc"],
        "pools": ["0xp1", "0xp2", "0xp3"],
        "touches_hooked": None,
        "confirmed_gross_usd": None,
        "gas_usd": None,
        "net_usd": None,
    }
    rec = parse_raw_row_to_tx(raw_data)
    assert rec is not None
    assert rec.touches_hooked is None
    assert rec.net_usd is None
    assert rec.swap_count == 3


def test_small_sample_degeneracy_detection(tmp_path: Path) -> None:
    """测试样本量 n < min_sample 时显式标记 DEGENERATE_SAMPLE_TOO_SMALL。"""
    basis_file = tmp_path / "test_degen.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0}],
    }
    # 制造一个只有 2 笔交易的簇
    tx1 = make_sample_row(tx_hash="0xtx1", invoker_from="0xuser1", invoker_to="0xuser1", net_usd=10.0)
    tx2 = make_sample_row(tx_hash="0xtx2", invoker_from="0xuser1", invoker_to="0xuser1", net_usd=15.0)

    with open(basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        f.write(json.dumps(tx1) + "\n")
        f.write(json.dumps(tx2) + "\n")

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path], min_sample=5)
    inv_dim = report.invoker_pair_dimension
    assert inv_dim.total_clusters == 1
    assert inv_dim.top1_stat is not None
    assert inv_dim.top1_stat.is_degenerate is True
    assert "DEGENERATE_SAMPLE_TOO_SMALL(n=2<5)" in (inv_dim.top1_stat.degenerate_reason or "")
    assert inv_dim.degenerate_clusters_count == 1


def test_zero_denominator_degeneracy(tmp_path: Path) -> None:
    """测试窗口秒数为 0 或无有效交易时的除法保护与退化状态标记。"""
    basis_file = tmp_path / "test_zero_window.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 0.0}],
    }
    tx1 = make_sample_row(tx_hash="0xtx1", net_usd=10.0)

    with open(basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        f.write(json.dumps(tx1) + "\n")

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path])
    assert report.total_rate_usd_per_hour is None
    assert "DEGENERATE_ZERO_WINDOW_SECONDS" in report.degeneracy_status


def test_dynamic_verdict_flipping(tmp_path: Path) -> None:
    """验证动态裁决能够随 CR5 真实数值与正负净利客观翻转，无预先写死结论。"""
    # 1. 构造高集中度数据 (CR5 >= 60%)
    recs_high = [
        TxRecord(
            tx_hash=f"0x{i}",
            block_number=100,
            transaction_index=1,
            segment="seg1",
            invoker_from="0xa",
            invoker_to="0xb",
            swap_count=3,
            pools=["0xp1", "0xp2", "0xp3"],
            tokens=["0xt1", "0xt2", "0xt3"],
            cycle_token="0xt1",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("100"),
            gas_usd=Decimal("1"),
            net_usd=Decimal("90") if i == 0 else Decimal("1"),
            touches_hooked=False,
            venue_combo="v4",
            canonical_token_triplet=f"token_cluster_{i if i < 3 else 3}",
            pool_combination="pool_combo_1",
            invoker_pair="0xa->0xb",
        )
        for i in range(10)
    ]
    tot_net_high = sum((r.net_usd for r in recs_high), Decimal("0"))
    dim_high = analyze_dimension(
        "token", "test", lambda r: r.canonical_token_triplet, recs_high, tot_net_high, Decimal("1.0"), min_sample=1
    )
    assert "高度集中垄断" in dim_high.dynamic_verdict

    # 2. 构造扁平分散数据 (CR5 < 30%)
    recs_flat = [
        TxRecord(
            tx_hash=f"0x{i}",
            block_number=100,
            transaction_index=1,
            segment="seg1",
            invoker_from="0xa",
            invoker_to="0xb",
            swap_count=3,
            pools=["0xp1", "0xp2", "0xp3"],
            tokens=["0xt1", "0xt2", "0xt3"],
            cycle_token="0xt1",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("10"),
            gas_usd=Decimal("1"),
            net_usd=Decimal("10"),  # 每个簇净额相同
            touches_hooked=False,
            venue_combo="v4",
            canonical_token_triplet=f"token_cluster_{i}",
            pool_combination="pool_combo_1",
            invoker_pair="0xa->0xb",
        )
        for i in range(25)  # 25 个簇，每个 10 USD，Top 5 占 50/250 = 20% < 30%
    ]
    tot_net_flat = sum((r.net_usd for r in recs_flat), Decimal("0"))
    dim_flat = analyze_dimension(
        "token", "test", lambda r: r.canonical_token_triplet, recs_flat, tot_net_flat, Decimal("1.0"), min_sample=1
    )
    assert "扁平长尾分散" in dim_flat.dynamic_verdict

    # 3. 构造负净额翻转数据 (total_known_net <= 0)
    recs_neg = [
        TxRecord(
            tx_hash=f"0xneg_{i}",
            block_number=100,
            transaction_index=1,
            segment="seg1",
            invoker_from="0xa",
            invoker_to="0xb",
            swap_count=3,
            pools=["0xp1", "0xp2", "0xp3"],
            tokens=["0xt1", "0xt2", "0xt3"],
            cycle_token="0xt1",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("1"),
            gas_usd=Decimal("5"),
            net_usd=Decimal("-4"),
            touches_hooked=False,
            venue_combo="v4",
            canonical_token_triplet="token_cluster_neg",
            pool_combination="pool_combo_1",
            invoker_pair="0xa->0xb",
        )
        for i in range(5)
    ]
    tot_net_neg = sum((r.net_usd for r in recs_neg), Decimal("0"))
    dim_neg = analyze_dimension(
        "token", "test", lambda r: r.canonical_token_triplet, recs_neg, tot_net_neg, Decimal("1.0"), min_sample=1
    )
    assert "【退化/净利非正】" in dim_neg.dynamic_verdict
    assert "DEGENERATE_NON_POSITIVE_DENOMINATOR" in dim_neg.dynamic_verdict


def test_three_dimensions_conservation_and_independence() -> None:
    """测试三大维度完全独立聚合且保持总净额守恒，簇数与 Top 集中度不发生非法交叉相加。"""
    recs = [
        TxRecord(
            tx_hash=f"0x{i}",
            block_number=100,
            transaction_index=1,
            segment="seg1",
            invoker_from=f"0xinv_{i % 2}",
            invoker_to=f"0xto_{i % 2}",
            swap_count=3,
            pools=[f"0xpool_{i % 3}"],
            tokens=[f"0xtoken_{i % 4}"],
            cycle_token="0xcycle",
            validation_status="CONFIRMED",
            confirmed_gross_usd=Decimal("12"),
            gas_usd=Decimal("2"),
            net_usd=Decimal("10"),
            touches_hooked=False,
            venue_combo="v4",
            canonical_token_triplet=f"tok_{i % 4}",
            pool_combination=f"pool_{i % 3}",
            invoker_pair=f"0xinv_{i % 2}->0xto_{i % 2}",
        )
        for i in range(12)
    ]
    tot_net = Decimal("120")
    hours = Decimal("1.0")

    d_tok = analyze_dimension("tok", "tok", lambda r: r.canonical_token_triplet, recs, tot_net, hours)
    d_pool = analyze_dimension("pool", "pool", lambda r: r.pool_combination, recs, tot_net, hours)
    d_inv = analyze_dimension("inv", "inv", lambda r: r.invoker_pair, recs, tot_net, hours)

    assert d_tok.total_clusters == 4
    assert d_pool.total_clusters == 3
    assert d_inv.total_clusters == 2

    # 三大维度各自簇净额总和严格等于全盘 total_known_net (120 USD)，分母与总额完全守恒
    assert sum(s.known_net_usd for s in d_tok.top20_stats) == Decimal("120")
    assert sum(s.known_net_usd for s in d_pool.top20_stats) == Decimal("120")
    assert sum(s.known_net_usd for s in d_inv.top20_stats) == Decimal("120")

    # 严禁三大维度交叉相加 (3 * 120 = 360 != 120)
    assert sum(s.known_net_usd for s in d_tok.top20_stats) + sum(s.known_net_usd for s in d_pool.top20_stats) != Decimal("120")


def test_source_sha256_and_provenance(tmp_path: Path) -> None:
    """验证输入文件 SHA256 哈希计算与数据溯源完整性。"""
    basis_file = tmp_path / "test_sha.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "seg1", "from_block": 100, "to_block": 200, "window_seconds": 3600.0}],
    }
    tx1 = make_sample_row(tx_hash="0xsha1", net_usd=10.0)
    content = json.dumps(meta) + "\n" + json.dumps(tx1) + "\n"
    basis_file.write_text(content, encoding="utf-8")

    import hashlib
    expected_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()

    report, recs = process_census(basis_file, finalbasis_search_roots=[tmp_path])
    assert report.provenance.basis_sha256 == expected_sha
    assert report.provenance.file_size_bytes == len(content.encode("utf-8"))
    assert report.provenance.total_raw_lines == 2
    assert report.provenance.metadata_records == 1


def test_real_basis_file_acceptance() -> None:
    """端到端验收测试：真实 T005_basis.jsonl.gz (seg1–5)，验证其审查指标与规范完全吻合。"""
    basis_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl.gz")
    if not basis_path.exists():
        pytest.skip("真实环境 T005_basis.jsonl.gz 不存在，跳过实盘全量测试")

    # 1. 验证可注入 search_roots 进行 discovery 隔离：若注入空 roots 则 status 为 NOT_FOUND
    report_isolated, _ = process_census(basis_path, finalbasis_search_roots=[])
    assert report_isolated.provenance.finalbasis_status == "NOT_FOUND"
    assert report_isolated.provenance.discovered_other_basis_status == "NOT_FOUND"

    # 2. 真实 workspace 全量发现审查：检测到盘中实际存在的 6 段 finalbasis
    report, recs = process_census(basis_path)
    assert report.total_eligible_rows == 5892
    assert report.deduplicated_tx_count == 5892
    assert report.conflicts_count == 0
    assert report.total_unknown_count == 15
    assert report.negative_net_count == 405
    assert report.insufficient_tokens_tx_count == 0
    assert len(report.provenance.segments) == 5
    assert report.provenance.total_window_hours > Decimal("19.99")
    # 查 actual discovery 描述，不硬写 workspace NOT_FOUND
    assert report.provenance.finalbasis_status == "FOUND"
    assert report.provenance.discovered_other_basis_status == "FOUND"
    assert "basis_final_six_segments.jsonl" in str(report.provenance.finalbasis_path)
    assert report.provenance.finalbasis_sha256 == "52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5"

    # 三大维度簇数验证
    assert report.token_triplet_dimension.total_clusters == 687
    assert report.pool_combo_dimension.total_clusters == 2686
    assert report.invoker_pair_dimension.total_clusters == 496

    # 验证净额与时薪
    assert report.total_known_net_usd > Decimal("1340.0")
    assert report.total_rate_usd_per_hour is not None
    assert report.total_rate_usd_per_hour > Decimal("65.0")


def test_real_final_six_basis_acceptance() -> None:
    """端到端验收测试：真实全六段 basis_final_six_segments.jsonl 指标核对。"""
    six_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl")
    if not six_path.exists():
        pytest.skip("真实环境 basis_final_six_segments.jsonl 不存在，跳过实盘全量测试")

    report, recs = process_census(six_path)
    assert report.total_eligible_rows == 6640
    assert report.deduplicated_tx_count == 6640
    assert report.conflicts_count == 0
    assert report.total_unknown_count == 30
    assert report.negative_net_count == 457
    assert report.insufficient_tokens_tx_count == 0
    assert len(report.provenance.segments) == 6
    assert report.provenance.total_window_seconds == Decimal("81514.862476403")
    assert report.provenance.basis_sha256 == "52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5"
    assert report.total_known_net_usd == Decimal("1584.868311403626605903448")
    assert report.provenance.finalbasis_status == "FOUND"
    assert report.provenance.is_full_six_segments is True
    assert "seg1–seg6" in report.overall_dynamic_verdict

