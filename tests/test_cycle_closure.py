import json
from pathlib import Path

from tools.onchain_research.cycle_closure import (
    SWAP_SIGNATURES, TRANSFER, DEPOSIT, analyze,
)

FIX = Path(__file__).parents[1] / "tools/onchain_research/fixtures/cycle_closure"


def load(name):
    return json.loads((FIX / name).read_text())


def test_canonical_swap_signatures_and_sync_is_not_a_swap():
    assert SWAP_SIGNATURES["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"][0] == "UniswapV2 Swap(address,uint256,uint256,uint256,uint256,address)"
    assert SWAP_SIGNATURES["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"][0] == "UniswapV3 Swap(address,address,int256,int256,uint160,uint128,int24)"
    assert "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1" not in SWAP_SIGNATURES


def test_real_berachain_ordinary_swap_is_not_a_closed_cycle():
    x = load("ordinary_swap_berachain.json")
    out = analyze(x["tx"], x["receipt"], chain=x["chain"])
    assert out["swap_event_count"] == 1
    assert out["status"] == 1
    assert out["observed_token_cycle"] is None  # unsupported logs leave transfer completeness unknown
    assert out["closed_loop"] is None
    assert out["value_raw"] == "0"
    assert out["tx_hash"] == "0x32307dcd7ae1250ef016d258693ddcff1c97416bc10bc2987e683254abe853f4"


def test_real_berachain_failed_receipts_report_gas_without_execution_flows():
    for name in ("failed_berachain_00329.json", "failed_berachain_00331.json"):
        x = load(name)
        out = analyze(x["tx"], x["receipt"], chain=x["chain"])
        assert out["status"] == 0
        assert out["closed_loop"] is False
        assert out["observed_token_cycle"] is False
        assert all(not int(v["in"]) and not int(v["out"]) for actor in out["actors"].values() for v in actor["gross_raw"].values())
        assert int(out["gas"]["fee_wei"]) > 0


def test_swap_shape_and_duplicate_log_indices_are_evidence_checked():
    x = load("ordinary_swap_berachain.json")
    r = x["receipt"]
    # Real V2 event signature with impossible empty payload must not count as a swap.
    fake = dict(r["logs"][0]); fake["topics"] = ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822", *fake["topics"][1:3]]; fake["data"] = "0x"
    r["logs"] = [fake]
    out = analyze(x["tx"], r, chain=x["chain"])
    assert out["swap_event_count"] == 0
    assert any("malformed_swap" in why for why in out["unknown_reasons"])


def test_duplicate_or_nonhex_log_indices_are_not_accepted_as_order():
    x = load("ordinary_swap_berachain.json")
    x["receipt"]["logs"][0]["logIndex"] = "0x0"
    x["receipt"]["logs"][1]["logIndex"] = "0x0"
    x["receipt"]["logs"][2]["logIndex"] = "0xGG"
    out = analyze(x["tx"], x["receipt"], chain=x["chain"])
    assert "duplicate_log_index" in out["evidence_errors"]
    assert any("logindex_invalid" in e for e in out["evidence_errors"])


def test_observed_cycle_needs_single_actor_flows_and_explicit_other_asset_balance():
    h, bh = "0x" + "22" * 32, "0x" + "33" * 32
    actor, pool, token = "0x" + "11" * 20, "0x" + "44" * 20, "0x" + "aa" * 20
    swap = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    ta, tp = "0x" + "00" * 12 + actor[2:], "0x" + "00" * 12 + pool[2:]
    def lg(idx, topic, topics, data, address):
        return {"address":address,"topics":[topic,*topics],"data":data,"transactionHash":h,"blockHash":bh,"logIndex":hex(idx)}
    amount="0x"+"00"*31+"64"
    logs = [lg(0,TRANSFER,[ta,tp],amount,token), lg(1,swap,[ta,tp],"0x"+"00"*160,pool),
            lg(2,swap,[ta,tp],"0x"+"00"*160,pool), lg(3,TRANSFER,[tp,ta],amount,token)]
    tx={"hash":h,"from":actor,"to":pool,"value":"0x0","blockHash":bh,"blockNumber":"0x1"}
    rc={"transactionHash":h,"from":actor,"to":pool,"status":"0x1","blockHash":bh,"blockNumber":"0x1","gasUsed":"0x1","effectiveGasPrice":"0x1","logs":logs}
    out=analyze(tx,rc,chain="test",wrapped_native=set())
    assert out["actor_cycle_assets"][actor] == [token]
    assert out["observed_token_cycle"] is True
    assert out["closed_loop"] is None  # missing trace evidence keeps full closure unknown
    assert "internal_native_transfers_unobserved_without_trace" in out["unknown_reasons"]
    assert any("swap_pool_identity_unverified" in why for why in out["unknown_reasons"])


def test_weth_deposit_is_native_outflow_and_transfer_is_not_duplicated():
    h,bh="0x"+"55"*32,"0x"+"66"*32
    actor,weth="0x"+"11"*20,"0x"+"77"*20
    zero_topic="0x"+"00"*32; actor_topic="0x"+"00"*12+actor[2:]
    common={"transactionHash":h,"blockHash":bh}
    logs=[{"address":weth,"topics":[DEPOSIT,actor_topic],"data":"0x64","logIndex":"0x0",**common},
          {"address":weth,"topics":[TRANSFER,zero_topic,actor_topic],"data":"0x"+"00"*31+"64","logIndex":"0x1",**common}]
    tx={"hash":h,"from":actor,"to":weth,"value":"0x64","blockHash":bh,"blockNumber":"0x1"}
    rc={"transactionHash":h,"from":actor,"to":weth,"status":"0x1","blockHash":bh,"blockNumber":"0x1","gasUsed":"0x1","effectiveGasPrice":"0x1","logs":logs}
    out=analyze(tx,rc,chain="test",wrapped_native={weth})
    led=out["actors"]["from"]["gross_raw"]
    assert led[weth]["in"] == "100"
    assert led["native:test"]["out"] == "100"
    assert out["union_deltas_raw"]["native:test"] == "-100"
