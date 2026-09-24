#!/usr/bin/env python3
"""
Hermetic Regression & Coverage Tests for Panel Chinese Localization (R14-ZH).

Validates:
1. Extracts JSON between ZH_GLOSSARY_BEGIN and ZH_GLOSSARY_END in ui/app.js and parses via json.loads.
2. Replicates zhLabel fallback rules in Python and verifies every key in tools/fixtures_panel_zh_keys.json
   resolves to a label containing at least one CJK character (or is explicitly exempted with reason).
3. Verifies ZH_GLOSSARY.enums covers all /^[A-Z][A-Z0-9_]*$/ enum string values from fixture.
4. Verifies ui/index.html retains the contract header <th>Amount Out Raw</th> and visible English headers are localized.
5. Verifies ui/app.js complies with safety constraints (no innerHTML, no https://, no ws://, no forbidden p95 identifiers).
6. Replicates zhText in Python and validates translation of embedded enums, lowercase status, sentence templates, formulas.
7. Asserts absence of "开仓", "平仓", and "[object Object]" in ui/app.js.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = ROOT / "ui" / "app.js"
INDEX_HTML_PATH = ROOT / "ui" / "index.html"
FIXTURE_PATH = ROOT / "tools" / "fixtures_panel_zh_keys.json"

CJK_PATTERN = re.compile(r"[\u4e00-\u9fff]")
ENUM_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")

# Explicit exemption map: {key_name: reason}. Empty because all keys resolve to CJK labels.
EXEMPT_KEYS_WITH_REASON: Dict[str, str] = {}

LOWER_STATUS_MAP = {
    "active": "运行中",
    "inactive": "未运行",
    "failed": "失败",
    "activating": "启动中",
}


def extract_glossary_from_app_js() -> Dict[str, Dict[str, str]]:
    """Extracts and parses the strict JSON object between ZH_GLOSSARY_BEGIN and ZH_GLOSSARY_END."""
    assert APP_JS_PATH.exists(), f"Missing {APP_JS_PATH}"
    content = APP_JS_PATH.read_text(encoding="utf-8")

    pattern = re.compile(
        r"/\*\s*ZH_GLOSSARY_BEGIN\s*\*/\s*const\s+ZH_GLOSSARY\s*=\s*(\{.*?\});\s*/\*\s*ZH_GLOSSARY_END\s*\*/",
        re.DOTALL,
    )
    match = pattern.search(content)
    assert match is not None, "Could not locate ZH_GLOSSARY_BEGIN / ZH_GLOSSARY_END block in ui/app.js"

    raw_json = match.group(1)
    glossary = json.loads(raw_json)
    assert isinstance(glossary, dict), "ZH_GLOSSARY must parse to a JSON object"
    assert "fields" in glossary and isinstance(glossary["fields"], dict), "Missing 'fields' dict in ZH_GLOSSARY"
    assert "enums" in glossary and isinstance(glossary["enums"], dict), "Missing 'enums' dict in ZH_GLOSSARY"
    assert "tokens" in glossary and isinstance(glossary["tokens"], dict), "Missing 'tokens' dict in ZH_GLOSSARY"
    return glossary


def py_zh_label(key: str, glossary: Dict[str, Dict[str, str]]) -> Tuple[str, str]:
    """
    Python replica of zhLabel(key) in ui/app.js.
    Returns (resolved_label, resolution_mode) where resolution_mode is 'exact', 'token', or 'miss'.
    """
    fields = glossary.get("fields", {})
    tokens = glossary.get("tokens", {})

    if key in fields:
        return fields[key], "exact"

    if "_" in key:
        parts = key.split("_")
        if parts and all(p in tokens for p in parts):
            return "".join(tokens[p] for p in parts), "token"

    return key, "miss"


def is_formula_string(s: str, k: str | None = None) -> bool:
    if k in ("calculation_method", "extrapolation_formula"):
        return True
    if "sum(positive net profits in day)" in s or "sum(positive net profit in day)" in s:
        return True
    if ("*" in s or "=" in s or "/" in s) and re.search(r"[a-z]+_[a-z]+", s) and not s.startswith("http") and not s.startswith("/"):
        return True
    return False


def py_zh_text(text: str, key: str | None = None, glossary: Dict[str, Dict[str, str]] | None = None) -> str:
    """Python replica of zhText(str, key) in ui/app.js."""
    if not isinstance(text, str) or not text:
        return text
    glossary = glossary or {}

    # Lowercase status values for keys containing status or is_active
    if key:
        lk = key.lower()
        if "status" in lk or "is_active" in lk:
            lower = text.strip().lower()
            if lower in LOWER_STATUS_MAP:
                return LOWER_STATUS_MAP[lower]

    t = text

    # Formula string translation
    if is_formula_string(t, key):
        t = t.replace("sum(positive net profits in day)", "当日正净利之和")
        t = t.replace("sum(positive net profit in day)", "当日正净利之和")

        def _rep_ident(match):
            ident = match.group(0)
            if "_" in ident:
                lbl, mode = py_zh_label(ident, glossary)
                return lbl if mode != "miss" else ident
            return ident

        t = re.sub(r"\b[a-z][a-z0-9_]+\b", _rep_ident, t)

    # Known English sentence regex templates
    t = re.sub(
        r"Continuous window of ([\d.]+)s \(([\d.]+)h\) with (\d+) samples \(since ([^)]+)\)",
        r"连续观测窗口 \1 秒（\2 小时），共 \3 个样本（起始于 \4）",
        t,
    )
    t = re.sub(
        r"(\d+)\s+records\s+captured\s+across\s+(\d+)\s+segment(?:\(s\)|s)?",
        r"共采集 \1 条记录，分布在 \2 个分段文件",
        t,
    )
    t = re.sub(
        r"(\d+)\s+records\s+captured\b",
        r"共采集 \1 条记录",
        t,
    )

    def _rep_p95_lag(m):
        x, op, y = m.group(1), m.group(2), m.group(3)
        if op == ">=":
            cmp_str = "不低于门槛"
        elif op == ">":
            cmp_str = "高于门槛"
        elif op == "<=":
            cmp_str = "不超过门槛"
        elif op == "=":
            cmp_str = "等于门槛"
        else:
            cmp_str = "低于门槛"
        prefix = "：" if m.group(0).startswith(":") or m.group(0).startswith("：") else ""
        return f"{prefix}95 分位落后 {x} 块，{cmp_str} {y} 块"

    t = re.sub(
        r"(?::\s*)?p95\s+lag\s+([\d.]+)\s+blocks\s*(<|<=|>=|>|=)\s*threshold\s+([\d.]+)\s+blocks(?:\.)?",
        _rep_p95_lag,
        t,
        flags=re.IGNORECASE,
    )

    # Embedded uppercase enums
    enums = glossary.get("enums", {})

    def _rep_enum(match):
        w = match.group(0)
        if w in enums and enums[w] != w:
            return enums[w]
        return w

    t = re.sub(r"\b[A-Z][A-Z0-9_]{2,}\b", _rep_enum, t)
    return t


def load_fixture() -> Dict[str, List[str]]:
    assert FIXTURE_PATH.exists(), f"Missing fixture file: {FIXTURE_PATH}"
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert "keys" in data and isinstance(data["keys"], list) and len(data["keys"]) > 0
    assert "enums" in data and isinstance(data["enums"], list) and len(data["enums"]) > 0
    return data


def test_a_glossary_strict_json_parse() -> None:
    """(a) Extracts JSON between ZH_GLOSSARY_BEGIN/END in ui/app.js and parses with json.loads."""
    glossary = extract_glossary_from_app_js()
    assert len(glossary["fields"]) >= 250, f"Expected >=250 field entries, got {len(glossary['fields'])}"
    assert len(glossary["enums"]) >= 40, f"Expected >=40 enum entries, got {len(glossary['enums'])}"
    assert len(glossary["tokens"]) >= 150, f"Expected >=150 token entries, got {len(glossary['tokens'])}"


def test_b_all_fixture_keys_resolve_to_cjk() -> None:
    """(b) Replicates zhLabel fallback rules and asserts every key resolves to a Chinese label containing CJK."""
    glossary = extract_glossary_from_app_js()
    fixture = load_fixture()
    keys: List[str] = fixture["keys"]

    # Ensure exemptions have non-empty explanations if any exist
    for ex_k, reason in EXEMPT_KEYS_WITH_REASON.items():
        assert isinstance(reason, str) and len(reason.strip()) >= 4, f"Exemption for {ex_k} lacks valid reason"

    unresolved: List[Tuple[str, str, str]] = []
    exact_count = 0
    token_count = 0

    for k in keys:
        if k in EXEMPT_KEYS_WITH_REASON:
            continue
        label, mode = py_zh_label(k, glossary)
        if mode == "exact":
            exact_count += 1
        elif mode == "token":
            token_count += 1

        if mode == "miss" or not CJK_PATTERN.search(label):
            unresolved.append((k, label, mode))

    total_non_exempt = len(keys) - len(EXEMPT_KEYS_WITH_REASON)
    covered_count = exact_count + token_count
    assert len(unresolved) == 0, (
        f"Key coverage failed: {covered_count}/{total_non_exempt} covered "
        f"(exact={exact_count}, token={token_count}), {len(unresolved)} unresolved: {unresolved[:20]}"
    )
    assert covered_count == total_non_exempt, f"Mismatch: covered {covered_count} != expected {total_non_exempt}"


def test_c_all_fixture_enums_covered() -> None:
    """(c) Asserts ZH_GLOSSARY.enums covers all /^[A-Z][A-Z0-9_]*$/ string values from fixture."""
    glossary = extract_glossary_from_app_js()
    fixture = load_fixture()
    enum_candidates: List[str] = fixture["enums"]
    enums_map = glossary["enums"]

    missing_enums: List[str] = []
    for val in enum_candidates:
        assert ENUM_PATTERN.match(val), f"Invalid enum format in fixture: {val}"
        if val not in enums_map:
            missing_enums.append(val)

    assert len(missing_enums) == 0, (
        f"Enum coverage failed: {len(enum_candidates) - len(missing_enums)}/{len(enum_candidates)} covered, "
        f"missing {len(missing_enums)}: {missing_enums}"
    )


def test_d_index_html_retains_contract_and_localizes_header() -> None:
    """(d) Asserts ui/index.html still contains <th>Amount Out Raw</th> and visible header is localized."""
    assert INDEX_HTML_PATH.exists(), f"Missing {INDEX_HTML_PATH}"
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")

    # Contract table headers must remain untouched
    assert "<th>Amount Out Raw</th>" in html, "Regression violation: <th>Amount Out Raw</th> removed from index.html"
    assert "<th>Episode ID</th>" in html, "Regression violation: <th>Episode ID</th> removed from index.html"
    assert "<th>Gross Profit</th>" not in html, "Regression violation: <th>Gross Profit</th> found in index.html"

    # Visible top headers localized
    assert "Robinhood 主网 · 原子套利影子观测" in html
    assert "仅本机访问 · 只读" in html
    assert "刷新不发起外部请求" in html
    assert "ROBINHOOD MAINNET" not in html
    assert "127.0.0.1 READONLY" not in html
    assert "0 RPC / RELOAD" not in html


def test_e_app_js_safety_and_p95_constraints() -> None:
    """(e) Verifies hard constraints on ui/app.js: no innerHTML, no https://, no ws://, no new p95 identifiers."""
    js = APP_JS_PATH.read_text(encoding="utf-8")
    assert "innerHTML" not in js, "Forbidden innerHTML found in ui/app.js"
    assert "https://" not in js, "Forbidden https:// literal found in ui/app.js"
    assert "ws://" not in js, "Forbidden ws:// literal found in ui/app.js"
    assert "amount_out_raw" in js, "Required amount_out_raw missing from ui/app.js"
    assert "gross_profit_raw" not in js, "Forbidden gross_profit_raw found in ui/app.js"

    allowed_p95: Set[str] = {"p95", "p95_lag_blocks", "p95val"}
    found_p95 = set(re.findall(r"p95\w*", js.lower()))
    assert found_p95 <= allowed_p95, f"Forbidden p95 identifiers in ui/app.js: {sorted(found_p95 - allowed_p95)}"
    assert "p95_lag_blocks" in js, "p95_lag_blocks must remain present in ui/app.js"


def test_f_zhtext_embedded_enums_and_sentences() -> None:
    """(f) Validates zhText translation for embedded enums, lowercase status, sentence templates, and formulas."""
    glossary = extract_glossary_from_app_js()

    # 1. Embedded enum translations
    res1 = py_zh_text("股票代币=CENTRALLY_CONTROLLED（暂停风险）", glossary=glossary)
    assert "CENTRALLY_CONTROLLED" not in res1
    assert "中心化控制代币" in res1

    res2 = py_zh_text("CLEAN 日上界", glossary=glossary)
    assert "CLEAN" not in res2
    assert "干净样本组" in res2

    res3 = py_zh_text("按规则显式标 DEGENERATE", glossary=glossary)
    assert "DEGENERATE" not in res3
    assert "样本不足" in res3

    res4 = py_zh_text("PARTIAL_CAPTURE: 部分采集完成", glossary=glossary)
    assert "PARTIAL_CAPTURE" not in res4
    assert "部分采集" in res4

    res5 = py_zh_text("输入哈希: UNKNOWN", glossary=glossary)
    assert "UNKNOWN" not in res5
    assert "未知" in res5

    # Identity tokens (ticker symbols) must not be corrupted
    res_tickers = py_zh_text("代币清单: AAPL, NVDA, TSLA, USDG", glossary=glossary)
    assert "AAPL" in res_tickers
    assert "NVDA" in res_tickers
    assert "TSLA" in res_tickers
    assert "USDG" in res_tickers

    # 2. Lowercase status mapping
    assert py_zh_text("active", "is_active", glossary=glossary) == "运行中"
    assert py_zh_text("inactive", "status", glossary=glossary) == "未运行"
    assert py_zh_text("failed", "current_status", glossary=glossary) == "失败"
    assert py_zh_text("activating", "capture_status", glossary=glossary) == "启动中"
    # Should not touch non-status keys
    assert py_zh_text("active", "other_key", glossary=glossary) == "active"

    # 3. Known English sentence regex templates
    s1 = "Continuous window of 7200.0s (2.0h) with 1500 samples (since 2026-09-24T00:00:00Z)"
    r1 = py_zh_text(s1, glossary=glossary)
    assert "Continuous window" not in r1
    assert r1 == "连续观测窗口 7200.0 秒（2.0 小时），共 1500 个样本（起始于 2026-09-24T00:00:00Z）"

    s2 = "150 records captured across 3 segments"
    r2 = py_zh_text(s2, glossary=glossary)
    assert "records captured" not in r2
    assert r2 == "共采集 150 条记录，分布在 3 个分段文件"

    s3 = "p95 lag 318 blocks < threshold 600 blocks"
    r3 = py_zh_text(s3, glossary=glossary)
    assert r3 == "95 分位落后 318 块，低于门槛 600 块"

    s4 = "p95 lag 650 blocks >= threshold 600 blocks"
    r4 = py_zh_text(s4, glossary=glossary)
    assert r4 == "95 分位落后 650 块，不低于门槛 600 块"

    s5 = "Continuous window of 7246.1s (2.01h) with 236 samples (since 2026-09-23T19:20:30Z): p95 lag 318 blocks < threshold 600 blocks."
    r5 = py_zh_text(s5, glossary=glossary)
    assert r5 == "连续观测窗口 7246.1 秒（2.01 小时），共 236 个样本（起始于 2026-09-23T19:20:30Z）：95 分位落后 318 块，低于门槛 600 块"

    # 4. Formula strings
    f1 = py_zh_text("excess_bps * active_liquidity_proxy", "extrapolation_formula", glossary=glossary)
    assert "excess_bps" not in f1
    assert "active_liquidity_proxy" not in f1
    assert CJK_PATTERN.search(f1)

    f2 = py_zh_text(
        "daily_upper_bound = sum(positive net profits in day) * (total_day_episodes / sampled_day_episodes)",
        "calculation_method",
        glossary=glossary,
    )
    assert "sum(positive net profits in day)" not in f2
    assert "当日正净利之和" in f2
    assert "daily_upper_bound" not in f2


def test_g_no_open_close_positions_and_object_object() -> None:
    """(g) Asserts app.js contains no "开仓", "平仓", "[object Object]", or mixed "样本不足（DEGENERATE）" literals."""
    js = APP_JS_PATH.read_text(encoding="utf-8")
    assert "开仓" not in js, 'Forbidden "开仓" found in ui/app.js'
    assert "平仓" not in js, 'Forbidden "平仓" found in ui/app.js'
    assert "[object Object]" not in js, 'Forbidden "[object Object]" found in ui/app.js'
    assert "样本不足（DEGENERATE）" not in js, 'Forbidden mixed "样本不足（DEGENERATE）" found in ui/app.js'


def test_h_r3_new_radar_fields_and_enums() -> None:
    """(h) Verifies R3 new radar fields and enums match exact specified Chinese translations."""
    glossary = extract_glossary_from_app_js()
    fixture = load_fixture()

    expected_fields = {
        "trading_day_basis": "交易日划分依据",
        "undated_opportunity_count": "缺区块时间的机会数",
        "undated_profit_usdg": "缺区块时间的机会净利（USDG）",
        "coverage_basis": "覆盖判定依据",
        "holiday_calendar": "美股假日日历",
        "min_after_hours_coverage": "盘后覆盖率门槛",
        "eligible_trading_days": "有效交易日",
        "insufficient_coverage_days": "覆盖不足的交易日",
        "per_day_after_hours_coverage": "各交易日盘后覆盖率",
        "censored_by_gap_count": "因采集缺口删失的机会数",
        "censoring": "删失处理",
        "quoter_revert_data": "报价回滚原始数据",
        "quoter_error": "报价错误",
    }
    for k, expected_zh in expected_fields.items():
        assert k in fixture["keys"], f"New field {k} missing from fixture keys"
        lbl, mode = py_zh_label(k, glossary)
        assert mode == "exact", f"New field {k} should be an exact match in fields"
        assert lbl == expected_zh, f"Mismatch for field {k}: got {lbl}, expected {expected_zh}"

    expected_enums = {
        "ET_BLOCK_TIME": "按美东区块时间",
        "CAPTURE_INTEGRITY_BLOCKS": "按采集完整性块区间",
        "NOT_EVALUATED": "未评估",
        "NOT_APPLIED": "未应用",
        "SKIPPED_NO_DECIMALS": "跳过（缺代币精度）",
        "SKIPPED_NO_REGISTRY_META": "跳过（注册表缺元数据）",
        "EMPTY_REVERT": "空回滚数据",
    }
    for e, expected_zh in expected_enums.items():
        assert e in fixture["enums"], f"New enum {e} missing from fixture enums"
        assert glossary["enums"].get(e) == expected_zh, f"Mismatch for enum {e}: got {glossary['enums'].get(e)}, expected {expected_zh}"
        assert py_zh_text(f"依据: {e}", glossary=glossary) == f"依据: {expected_zh}"


def test_i_r4_fcfs_and_longtail_fields_and_enums() -> None:
    """(i) Verifies R4 FCFS and Longtail Census fields and enums match exact specified translations."""
    glossary = extract_glossary_from_app_js()
    fixture = load_fixture()

    expected_fields = {
        "win_count": "确定能赢笔数",
        "tie_uncertain_count": "胜负不确定笔数",
        "lose_count": "确定输笔数",
        "win_share_of_profit_pct": "确定能赢占比",
        "same_block_close": "同块关闭",
        "censored": "删失",
        "unclosed": "未关闭",
    }
    for k, expected_zh in expected_fields.items():
        assert k in fixture["keys"], f"New field {k} missing from fixture keys"
        lbl, mode = py_zh_label(k, glossary)
        assert mode == "exact", f"New field {k} should be an exact match in fields"
        assert lbl == expected_zh, f"Mismatch for field {k}: got {lbl}, expected {expected_zh}"

    expected_enums = {
        "UNKNOWN_CLOSER": "未知抢先成交者",
        "TIE_UNCERTAIN": "胜负不确定",
        "WIN": "胜",
        "LOSE": "负",
        "STOCK_TOKEN": "股票代币",
        "V4_HOOKS": "V4 带 Hook 池",
        "V4_DYNAMIC_FEE": "V4 动态费率池",
        "V4_PLAIN": "V4 普通池",
        "MAINSTREAM": "主流 WETH/USDG",
        "NICHE_V3_FORK": "小众 V3 分叉工厂",
        "OTHER_V2": "其它 V2 池",
        "LONGTAIL_OTHER": "其它长尾池",
    }
    for e, expected_zh in expected_enums.items():
        assert e in fixture["enums"], f"New enum {e} missing from fixture enums"
        assert glossary["enums"].get(e) == expected_zh, f"Mismatch for enum {e}: got {glossary['enums'].get(e)}, expected {expected_zh}"
        assert py_zh_text(f"分类: {e}", glossary=glossary) == f"分类: {expected_zh}"


def test_j_r4b_longtail_census_fields_and_enums() -> None:
    """(j) Verifies R4b Longtail Census real output fields and enums match exact specified translations."""
    glossary = extract_glossary_from_app_js()
    fixture = load_fixture()

    expected_fields = {
        "duration_p50": "存续块数中位数",
        "duration_p90": "存续块数 90 分位",
        "duration_stats": "存续统计",
        "lte_2_blocks_ratio": "≤2 块关闭占比",
        "gap_censored_count": "缺口删失计数",
        "bad_close_lt_open_count": "关闭早于开启坏数据计数",
        "quote_status_distribution": "报价状态分布",
        "sample_net_positive_profit_sum_usdg": "样本净利和（USDG）",
        "weighted_net_positive_profit_sum_usdg": "加权净利和（USDG）",
        "total_sampled_episodes": "采样机会总数",
        "valid_segments_count": "有效分段数",
        "degenerate_segments_count": "样本不足分段数",
        "valid_segments": "有效分段",
        "degenerate_segments": "样本不足分段",
        "cross_segment_rankings": "跨分段排名",
        "methodology_note": "方法说明",
        "conclusion_title": "结论标题",
    }
    for k, expected_zh in expected_fields.items():
        assert k in fixture["keys"], f"New field {k} missing from fixture keys"
        lbl, mode = py_zh_label(k, glossary)
        assert mode == "exact", f"New field {k} should be an exact match in fields"
        assert lbl == expected_zh, f"Mismatch for field {k}: got {lbl}, expected {expected_zh}"

    expected_enums = {
        "QUOTER_REVERT": "报价回滚",
        "UNPRICED_TOKEN_PAIR": "未定价交易对",
    }
    for e, expected_zh in expected_enums.items():
        assert e in fixture["enums"], f"New enum {e} missing from fixture enums"
        assert glossary["enums"].get(e) == expected_zh, f"Mismatch for enum {e}: got {glossary['enums'].get(e)}, expected {expected_zh}"
        assert py_zh_text(f"状态: {e}", glossary=glossary) == f"状态: {expected_zh}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
