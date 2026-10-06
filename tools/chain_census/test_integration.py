"""End-to-end: report.main with BOTH the on-chain quoter input and the chain-wide attribution input."""
import gzip
import json

from tools.chain_census import report as R
from tools.chain_census.test_chainwide import sample_attr
from tools.chain_census.test_report_r3 import C as POOL_C, E_ as POOL_E, f1_scenario


def test_report_main_renders_onchain_and_chainwide_sections(tmp_path):
    d, sh = f1_scenario(tmp_path)
    attr = tmp_path / "attr.json"
    attr.write_text(json.dumps({"summary": {"flags": []}, "episodes": [], "incumbents": sample_attr()["incumbents"]}))
    q = tmp_path / "onchain_quotes.jsonl.gz"
    rows = [{"status": "QUOTED", "category": "HOOKED", "block": 5, "head": 6, "pool_cheap": POOL_C, "pool_expensive": POOL_E,
             "direction": "d", "gross_usd": 3.0, "net_usd": 2.0, "still_positive_next_block": True},
            {"status": "HOOK_REVERT", "category": "HOOKED", "block": 5, "head": 6, "pool_cheap": "0xaa", "pool_expensive": "0xbb",
             "revert": {"status": "HOOK_REVERT", "hook_address": "0x" + "44" * 20, "hook_selector": "0x575e24b4",
                        "inner_reason_selector": "0x3b99b53d"}}]
    with gzip.open(q, "wt") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    out_json, out_md = tmp_path / "rep.json", tmp_path / "rep.md"
    rc = R.main(["--decisions", str(d), "--shards-dir", str(sh), "--attribution", str(attr), "--eth-usd", "2000",
                 "--onchain-quotes", str(q), "--static-min-blocks", "600", "--old-rel-tol", "0.02", "--old-dust-usd", "0.5",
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
    assert rep["chainwide_realized"]["available"] and rep["reconciliation"]["available"]
    # the pre-existing headline is still there
    assert "## 头条：机会簇" in md
