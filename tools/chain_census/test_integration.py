"""End-to-end: report.main with BOTH the on-chain quoter input and the chain-wide attribution input."""
import gzip
import json

from tools.chain_census import report as R
from tools.chain_census.test_chainwide import sample_attr
from tools.chain_census.test_report_r3 import C as POOL_C, E_ as POOL_E, f1_scenario
from tools.chain_census import onchain_stock_flow as SF


def test_report_main_renders_onchain_and_chainwide_sections(tmp_path):
    d, sh = f1_scenario(tmp_path)
    attr = tmp_path / "attr.json"
    attr.write_text(json.dumps({"summary": {"flags": []}, "episodes": [], "incumbents": sample_attr()["incumbents"]}))
    q = tmp_path / "onchain_quotes.jsonl.gz"
    tri = tmp_path / "tri_quotes.jsonl.gz"
    rows = [{"status": "QUOTED", "category": "HOOKED", "block": 5, "head": 6, "pool_cheap": POOL_C, "pool_expensive": POOL_E,
             "v2_fee_assumed": False, "direction": "d", "gross_usd": 3.0, "net_usd": 2.0, "still_positive_next_block": True},
            {"status": "HOOK_REVERT", "category": "HOOKED", "block": 5, "head": 6, "pool_cheap": "0xaa", "pool_expensive": "0xbb",
             "revert": {"status": "HOOK_REVERT", "hook_address": "0x" + "44" * 20, "hook_selector": "0x575e24b4",
                        "inner_reason_selector": "0x3b99b53d"}}]
    with gzip.open(q, "wt") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    with gzip.open(tri, "wt") as f:
        f.write(json.dumps({"status": "QUOTED", "head": 6, "net_usd": 5.0, "gross_usd": 6.0,
                            "pools": [POOL_C, POOL_E, "0x" + "55" * 20], "tokens": ["a", "b", "c", "a"],
                            "venue_combo": "v2+v3", "hooked_legs": 0}) + "\n")
    out_json, out_md = tmp_path / "rep.json", tmp_path / "rep.md"
    rc = R.main(["--decisions", str(d), "--shards-dir", str(sh), "--attribution", str(attr), "--eth-usd", "2000",
                 "--onchain-quotes", str(q), "--tri-quotes", str(tri), "--static-min-blocks", "600", "--old-rel-tol", "0.02", "--old-dust-usd", "0.5",
                 "--out-json", str(out_json), "--out-md", str(out_md)])
    assert rc == 0
    rep = json.loads(out_json.read_text())
    md = out_md.read_text()
    # on-chain side
    assert "## 链上精确报价（旁路）" in md and "对我方不可达" in md
    oq = rep["onchain_quotes"]
    assert oq["stock_flow"]["available"] is True and oq["hook_revert"]["hook_revert_rows"] == 1
    # chain-wide + reconciliation side
    assert "## 全链已实现套利（对手侧，模型无关）" in md and "## 对账：头条已实现对手总额的规则变更瀑布" in md
    assert "## 三角环路（链上精确报价）" in md and rep["tri_quotes"]["available"]
    assert rep["chainwide_realized"]["available"] and rep["reconciliation"]["available"]
    # the pre-existing headline is still there
    assert "## 头条：机会簇" in md
    # The realized headline, quote side-channel, and triangle remain separate report values.
    realized = rep["chainwide_realized"]["total"]["value_usd"]
    quoted = oq["non_control_total"]["clusters"]["value_sum_usd"]
    forbidden_sum = realized + quoted
    assert forbidden_sum != realized and forbidden_sum != quoted
    def contains_amount(value):
        if isinstance(value, dict):
            return any(contains_amount(v) for v in value.values())
        if isinstance(value, list):
            return any(contains_amount(v) for v in value)
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value == forbidden_sum
    assert not contains_amount(rep)
    conclusions = [rep[k].get("conclusion", "") for k in ("clusters", "attribution", "overall", "chainwide_realized", "onchain_quotes", "tri_quotes")]
    assert all(f"{forbidden_sum:.6g}" not in c for c in conclusions)
    assert not any("将两类金额相加" in c or "报价金额并入已实现" in c for c in conclusions)


def test_onchain_malformed_rows_counted_without_shards(tmp_path):
    malformed = [{"status": "QUOTED", "net_usd": 1.0, "pool_cheap": "0xa", "pool_expensive": "0xb"},
                 {"status": "QUOTED", "head": 2, "net_usd": "bad", "pool_cheap": "0xa", "pool_expensive": "0xb"},
                 {"status": "QUOTED", "head": 3, "net_usd": 2.0, "pool_cheap": "", "pool_expensive": "0xb"}]
    sec = R.onchain_quotes_section(malformed, None, versions=None)
    assert sec["malformed_rows"] == {"missing_head": 1, "missing_net_usd": 1, "missing_pool": 1, "total": 3}
    assert set(sec["flags"]) == {"ONCHAIN_ROWS_MALFORMED", "SHARDS_MISSING"}
    assert sec["stock_flow"]["available"] is False
    decisions, _ = f1_scenario(tmp_path)
    q = tmp_path / "malformed.jsonl.gz"
    with gzip.open(q, "wt") as f:
        f.write("".join(json.dumps(r) + "\n" for r in malformed))
    rep = R.build_report(decisions, None, None, {}, onchain_quotes=q)
    assert "ONCHAIN_ROWS_MALFORMED" in rep["onchain_quotes"]["flags"]
    assert "ONCHAIN_ROWS_MALFORMED" in rep["report_flags"]
    assert "SHARDS_MISSING" in R.render_md(rep)


def test_named_pool_rows_merge_versions_for_both_callers():
    p = "0x" + "ab" * 20
    groups = {(p, (10, 0)): [1, 2], (p, (20, 0)): [3]}
    values = {(p, (10, 0)): 4.0, (p, (20, 0)): 9.0}
    reasons = {(p, (10, 0)): {"reason": "SPAN_GE_STATIC_MIN_BLOCKS"},
               (p, (20, 0)): {"reason": "NEVER_TOUCHED_IN_WINDOW"}}
    named = SF._top_named(reasons, values, groups)
    assert named == [{"pool": p, "value_usd": 9.0, "versions": 2,
                      "deciding_reason": ["NEVER_TOUCHED_IN_WINDOW", "SPAN_GE_STATIC_MIN_BLOCKS"], "quote_rows": 3}]

    p2, p3 = "0x" + "bc" * 20, "0x" + "cd" * 20
    versions = SF.PoolVersions({p: [(10, 0), (20, 0)], p2: [(14, 0), (24, 0)], p3: [(14, 0), (24, 0)]}, (0, 100))
    cycles = [{"status": "QUOTED", "head": 15, "net_usd": 3.0, "pools": [p, p2, p3], "tokens": ["a", "b", "c", "a"]},
              {"status": "QUOTED", "head": 16, "net_usd": 4.0, "pools": [p, p2, p3], "tokens": ["a", "b", "c", "a"]},
              {"status": "QUOTED", "head": 25, "net_usd": 5.0, "pools": [p, p2, p3], "tokens": ["a", "b", "c", "a"]},
              {"status": "QUOTED", "head": 26, "net_usd": 6.0, "pools": [p, p2, p3], "tokens": ["a", "b", "c", "a"]}]
    tri_stock = SF.stock_flow_cycles(cycles, versions, 1)["stock"]["top_pools_named"]
    assert tri_stock == [{"pool": p, "value_usd": 6.0, "versions": 2,
                          "deciding_reason": ["SPAN_GE_STATIC_MIN_BLOCKS"], "quote_rows": 4}]
