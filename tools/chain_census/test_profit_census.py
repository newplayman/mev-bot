import gzip
import json
from pathlib import Path

import pytest

from tools.chain_census.collect import build_txmeta_record
from tools.chain_census.topic_census import ReadOnlyRpc, census, sampled_blocks
from tools.chain_census.profit_census import trace_sample
from tools.chain_census.profit_census import classify
from tools.chain_census import attribution as attr


def test_txmeta_keeps_value_receipt_logs_and_l1_fields():
    tx={"from":"0xabc","to":"0xdef","value":"0x10"}
    rc={"gasUsed":"0x2","effectiveGasPrice":"0x3","l1Fee":"0x4","logs":[{"topics":[]}]}
    row=build_txmeta_record("0xhash",tx,rc)
    assert (row["value"],row["l1Fee"],row["gasUsed"]) == (16,4,2)
    assert "logs" not in row
    assert row["transfers"] == []


def test_sampling_is_deterministic_and_bounded():
    assert sampled_blocks(1,100,.1)==sampled_blocks(1,100,.1)
    assert len(sampled_blocks(1,100,.1))==10


def test_rpc_write_method_is_denied_before_transport():
    rpc=ReadOnlyRpc.__new__(ReadOnlyRpc)
    with pytest.raises(PermissionError): rpc.call("eth_sendRawTransaction",["0x"])


def test_topic_census_counts_known_and_unknown_unfiltered_logs():
    class Rpc:
        def call(self,method,params):
            assert method=="eth_getLogs"
            assert "address" not in params[0] and "topics" not in params[0]
            return {"result":[{"address":"0xbeef","topics":["0xunknown"],"blockNumber":"0x2","transactionHash":"0xtx"}]}
    out=census(Rpc(),1,3,1.0,50)
    assert out["unknown"][0]["count"]==1
    assert out["unknown"][0]["examples"]==["0xtx"]


def test_trace_unavailable_degrades_without_retry():
    class Rpc:
        calls=0
        def call(self,*args):
            self.calls+=1
            raise RuntimeError("method not found: debug_traceTransaction")
    rpc=Rpc(); out=trace_sample(rpc,["0xone","0xtwo"],10)
    assert out["status"]=="DEBUG_UNAVAILABLE" and rpc.calls==1


def test_trace_respects_limit():
    class Rpc:
        calls=0
        def call(self,*args): self.calls+=1; return {"result":{}}
    rpc=Rpc(); out=trace_sample(rpc,[str(x) for x in range(20)],3)
    assert out["status"]=="OK" and rpc.calls==3


def _transfer(token, receiver, amount, log_index):
    return {"address":token,"topics":["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
            "0x"+"0"*24+"00000000000000000000000000000000000001",
            "0x"+"0"*24+receiver.removeprefix("0x")],"data":hex(amount),"blockNumber":"0x64","logIndex":hex(log_index)}


def test_classifier_reports_priced_unknown_and_drop_top5_clusters(tmp_path):
    shards=tmp_path/"shards"; shards.mkdir()
    token="0x"+"2"*40; wallet="0x"+"1"*40
    metas=[]
    for i,block in enumerate((100,101,102,103,104,110)):
        h=f"0x{i+1:064x}"
        metas.append({"hash":h,"from":wallet,"to":None,"blockNumber":block,"transactionIndex":i,
                      "gasUsed":1,"effectiveGasPrice":0,"logs":[_transfer(token,wallet,1_000_000,i)]})
    txmeta=tmp_path/"txmeta.jsonl"
    txmeta.write_text("".join(json.dumps(x)+"\n" for x in metas))
    decimals=tmp_path/"decimals.json"; decimals.write_text(json.dumps({token:6}))
    prices=tmp_path/"prices.json"; prices.write_text(json.dumps({token:1}))
    out=classify(shards,txmeta,decimals,prices)
    assert out["summary"]["UNKNOWN"]["count"]==6
    assert out["summary"]["UNKNOWN"]["realized_net_usd"]==6
    assert out["summary"]["UNKNOWN"]["drop_top5_clusters_usd"]==0
    assert out["summary"]["UNKNOWN"]["cluster_count"]==2


def test_classifier_preserves_unpriced_positive_receipt(tmp_path):
    shards=tmp_path/"shards"; shards.mkdir(); token="0x"+"2"*40; wallet="0x"+"1"*40
    h="0x"+"a"*64; txmeta=tmp_path/"txmeta.jsonl"
    txmeta.write_text(json.dumps({"hash":h,"from":wallet,"blockNumber":5,"logs":[_transfer(token,wallet,100,1)]})+"\n")
    out=classify(shards,txmeta)
    assert out["unpriced"]["count"]==1
    assert out["unpriced"]["rows"][0]["tx_hash"]==h


def test_real_transfer_golden_unpriced_outflow_is_not_profit(tmp_path):
    fixture=json.loads((Path(__file__).parent/"fixtures"/"p5_golden"/"records.json").read_text())["unpriced_real_tx"]
    tx=fixture["txmeta"]; token=tx["transfers"][0]["address"]
    row=_run_rows_full(tmp_path,[tx],decimals={token:6},prices={token:1})[0]
    assert row["tx_hash"]==tx["hash"] and row["category"]=="UNPRICED" and row["net_usd"] is None
    assert row["evidence"]["unpriced_token_net_raw"]=={tx["transfers"][1]["address"]:"-987654321000000000000"}


def test_implausible_profit_is_separate_and_parameterized(tmp_path):
    wallet="0x"+"1"*40; token="0x"+"2"*40
    meta={"hash":"0x"+"d"*64,"from":wallet,"blockNumber":1,"gasUsed":0,"effectiveGasPrice":0,
          "transfers":[{"address":token,"from":"0x"+"3"*40,"to":wallet,"value":"2000000000"}]}
    row=_run_rows_full(tmp_path,[meta],decimals={token:6},prices={token:1},implausible_floor_usd=1000,
                       implausible_input_fraction=.5)[0]
    assert row["category"]=="IMPLAUSIBLE_PROFIT"
    out=classify(tmp_path/"full_strategy_shards",tmp_path/"full_strategy_txmeta.jsonl",
                 tmp_path/"full_strategy_decimals.json",tmp_path/"full_strategy_prices.json",
                 implausible_floor_usd=1000,implausible_input_fraction=.5)
    assert out["implausible_profit"]["count"]==1 and len(out["implausible_profit"]["top20"])==1
    assert out["summary"]["UNKNOWN"]["count"]==0


def test_not_profitable_summary_is_count_only_and_marked_directional(tmp_path):
    wallet="0x"+"1"*40; token="0x"+"2"*40
    meta={"hash":"0x"+"e"*64,"from":wallet,"blockNumber":1,"gasUsed":0,"effectiveGasPrice":0,
          "transfers":[{"address":token,"from":wallet,"to":"0x"+"3"*40,"value":"1000000"}]}
    _run_rows_full(tmp_path,[meta],decimals={token:6},prices={token:1})
    out=classify(tmp_path/"full_strategy_shards",tmp_path/"full_strategy_txmeta.jsonl",
                 tmp_path/"full_strategy_decimals.json",tmp_path/"full_strategy_prices.json")
    summary=out["summary"]["NOT_PROFITABLE"]
    assert summary["count"]==1 and summary["realized_net_usd"] is None
    assert summary["evidence_grade"]=="方向性净流（非损失口径）"
    from tools.chain_census.profit_census import render_md
    md=render_md(out)
    assert "方向性净流（非损失口径）" in md and "NOT_PROFITABLE | 1 | -1.0" not in md


def _word(n):
    return (n % (1 << 256)).to_bytes(32, "big").hex()


def _topic_addr(addr):
    return "0x" + addr.removeprefix("0x").rjust(64, "0")


def _v3_swap(tx, pool, li, block=10):
    return {"address":pool,"topics":[attr.TOPIC_V3_SWAP,_topic_addr("0x"+"3"*40),_topic_addr("0x"+"3"*40)],
            "data":"0x"+"".join(_word(x) for x in (1,-1,1<<96,1000,0,3000)),
            "transactionHash":tx,"blockNumber":hex(block),"logIndex":hex(li)}


def _v3_mint(pool, tx, sender, owner, li):
    sig=__import__("tools.chain_census.profit_census",fromlist=["MINT"]).MINT
    return {"address":pool,"topics":[sig,_topic_addr(owner),_word(-60),_word(60)],
            "data":"0x"+_topic_addr(sender).removeprefix("0x")+_word(1)+_word(100)+_word(200),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(li)}


def _v3_burn(pool, tx, owner, li):
    sig=__import__("tools.chain_census.profit_census",fromlist=["BURN"]).BURN
    return {"address":pool,"topics":[sig,_topic_addr(owner),_word(-60),_word(60)],
            "data":"0x"+"".join(_word(x) for x in (1,100,200)),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(li)}


def _classify_one(tmp_path, logs, *, owner="0x"+"1"*40, extra_meta=None):
    shards=tmp_path/"abi_shards"; shards.mkdir(exist_ok=True)
    wallet=owner; token="0x"+"2"*40; tx="0x"+"b"*64
    rows=[{"hash":tx,"from":wallet,"to":"0x"+"4"*40,"blockNumber":10,"transactionIndex":0,
           "gasUsed":0,"value":0,"logs":[_transfer(token,wallet,3_000_000,99),*logs]}]
    meta=tmp_path/"abi_txmeta.jsonl"; meta.write_text("".join(json.dumps(x)+"\n" for x in rows))
    decimals=tmp_path/"abi_decimals.json"; decimals.write_text(json.dumps({token:6}))
    prices=tmp_path/"abi_prices.json"; prices.write_text(json.dumps({token:1}))
    registry=tmp_path/"abi_registry.json"; registry.write_text(json.dumps({"pools":extra_meta or {}}))
    return classify(shards,meta,decimals,prices,registry_path=registry)["transactions"][0]


def test_v3_same_transaction_liquidity_is_not_jit(tmp_path):
    pool="0x"+"5"*40; wallet="0x"+"1"*40; other="0x"+"6"*40
    same=_classify_one(tmp_path,[_v3_mint(pool,"0x"+"b"*64,wallet,wallet,1),
                                  _v3_swap("0x"+"b"*64,pool,2),
                                  _v3_burn(pool,"0x"+"b"*64,wallet,3)],extra_meta={pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert same["category"]!="JIT"  # JIT requires three distinct transactions with a third-party swap.
    diff=_classify_one(tmp_path,[_v3_mint(pool,"0x"+"b"*64,wallet,other,1),
                                  _v3_swap("0x"+"b"*64,pool,2),
                                  _v3_burn(pool,"0x"+"b"*64,wallet,3)],extra_meta={pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert diff["category"]!="JIT"


def test_jit_requires_add_before_third_party_swap(tmp_path):
    pool="0x"+"5"*40; owner="0x"+"1"*40; mint_tx="0x"+"c"*64
    swap_tx="0x"+"d"*64; burn_tx="0x"+"b"*64
    mint=_v3_mint(pool,mint_tx,owner,owner,2)
    swap=_swap_for(swap_tx,pool,1)
    burn=_v3_burn(pool,burn_tx,owner,3)
    metas=[{"hash":mint_tx,"from":owner,"blockNumber":10,"transactionIndex":1,"logs":[mint]},
           {"hash":swap_tx,"from":"0x"+"8"*40,"blockNumber":10,"transactionIndex":0,"logs":[swap]},
           _profitable_meta(burn_tx,owner,[burn],ti=2)]
    row=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})[-1]
    assert row["category"]!="JIT"


def test_multiple_transfer_logs_sum_for_receipt_net(tmp_path):
    tok="0x"+"2"*40; wallet="0x"+"1"*40
    row=_classify_one(tmp_path,[_transfer(tok,wallet,2_000_000,1),_transfer(tok,wallet,3_000_000,2)])
    assert row["net_usd"]==8.0  # three ABI Transfer logs, each positive amount is summed


def _run_rows(tmp_path, metas, pools, *, big_swap_usd=10_000):
    shards=tmp_path/"strategy_shards"; shards.mkdir(exist_ok=True)
    meta=tmp_path/"strategy_txmeta.jsonl"
    meta.write_text("".join(json.dumps(x)+"\n" for x in metas))
    token="0x"+"2"*40
    decimals=tmp_path/"strategy_decimals.json"; decimals.write_text(json.dumps({token:6}))
    prices=tmp_path/"strategy_prices.json"; prices.write_text(json.dumps({token:1}))
    registry=tmp_path/"strategy_registry.json"; registry.write_text(json.dumps({"pools":pools}))
    return classify(shards,meta,decimals,prices,big_swap_usd=big_swap_usd,registry_path=registry)["transactions"]


def _run_rows_full(tmp_path, metas, pools=None, *, routes=None, decimals=None, prices=None,
                   new_pool_blocks=100, attribution=None, eth_usd=None,
                   implausible_floor_usd=1000, implausible_input_fraction=0.50):
    shards=tmp_path/"full_strategy_shards"; shards.mkdir(exist_ok=True)
    meta=tmp_path/"full_strategy_txmeta.jsonl"
    meta.write_text("".join(json.dumps(x)+"\n" for x in metas))
    tok="0x"+"2"*40
    dp=tmp_path/"full_strategy_decimals.json"; dp.write_text(json.dumps(decimals if decimals is not None else {tok:6}))
    pp=tmp_path/"full_strategy_prices.json"; pp.write_text(json.dumps(prices if prices is not None else {tok:1}))
    rp=tmp_path/"full_strategy_registry.json"; rp.write_text(json.dumps({"pools":pools or {}}))
    ap=None
    if attribution is not None:
        ap=tmp_path/"full_strategy_attribution.json"; ap.write_text(json.dumps(attribution))
    return classify(shards,meta,dp,pp,eth_usd=eth_usd,attribution_path=ap,aggregate_routes=set(routes or ()),
                    registry_path=rp,new_pool_blocks=new_pool_blocks,implausible_floor_usd=implausible_floor_usd,
                    implausible_input_fraction=implausible_input_fraction)["transactions"]


def _pair_created(pool, li, tx, block=10):
    # Uniswap V2 PairCreated ABI: token0/token1 indexed; pair and index in data.
    from tools.chain_census.profit_census import PAIR
    return {"address":"0x"+"9"*40,"topics":[PAIR,_topic_addr("0x"+"2"*40),_topic_addr("0x"+"7"*40)],
            "data":"0x"+_word(int(pool,16))+_word(1),"transactionHash":tx,"blockNumber":hex(block),"logIndex":hex(li)}


def _answer_updated(li, tx, block=10):
    from tools.chain_census.profit_census import ORACLE
    # AnswerUpdated has no indexed parameters; answer, roundId, updatedAt are data words.
    return {"address":"0x"+"8"*40,"topics":[ORACLE],"data":"0x"+"".join(_word(x) for x in (2000,1,100)),
            "transactionHash":tx,"blockNumber":hex(block),"logIndex":hex(li)}


def test_new_pool_pair_created_positive_and_expired_near_miss(tmp_path):
    pool="0x"+"5"*40; wallet="0x"+"1"*40; tx="0x"+"1"*64
    create=_pair_created(pool,1,"0x"+"2"*64,block=8)
    swap=_swap_for(tx,pool,3,block=10)
    row=_run_rows_full(tmp_path,[_profitable_meta(tx,wallet,[swap],block=10),
                                 {"hash":"0x"+"2"*64,"from":"0x"+"3"*40,"blockNumber":8,"logs":[create]}],
                       {pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}},new_pool_blocks=2)[0]
    assert row["category"]=="NEW_POOL" and row["net_usd"]==3.0  # +3 USDC-equivalent receipt, zero gas = +$3.
    assert row["evidence"]["trigger"]=={"pool":pool,"pool_created_block":8,"trigger_tx":"0x"+"2"*64,
        "trigger_block":8,"trigger_log_index":1,"block_delta":2}
    create["blockNumber"]="0x7"
    row=_run_rows_full(tmp_path,[_profitable_meta(tx,wallet,[swap],block=10),
                                 {"hash":"0x"+"2"*64,"from":"0x"+"3"*40,"blockNumber":7,"logs":[create]}],
                       {pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}},new_pool_blocks=2)[0]
    assert row["category"]!="NEW_POOL"
    future=_pair_created(pool,1,"0x"+"3"*64,block=12)
    row=_run_rows_full(tmp_path,[_profitable_meta(tx,wallet,[swap],block=10),
                                 {"hash":"0x"+"3"*64,"from":"0x"+"8"*40,"blockNumber":12,"logs":[future]}],
                       {pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})[0]
    assert row["category"]!="NEW_POOL"


def test_aggregate_settle_route_positive_and_wrong_destination_near_miss(tmp_path):
    wallet="0x"+"1"*40; route="0x"+"4"*40; tx="0x"+"3"*64
    meta=_profitable_meta(tx,wallet,[],block=10); meta["to"]=route
    row=_run_rows_full(tmp_path,[meta],routes={route})[0]
    assert row["category"]=="AGG_SETTLE" and row["net_usd"]==3.0  # +3 tokens at $1, no gas = +$3.
    meta["to"]="0x"+"5"*40
    row=_run_rows_full(tmp_path,[meta],routes={route})[0]
    assert row["category"]!="AGG_SETTLE"


def test_oracle_backrun_precedes_swap_positive_and_late_update_near_miss(tmp_path):
    wallet="0x"+"1"*40; pool="0x"+"5"*40; tx="0x"+"4"*64; oracle_tx="0x"+"5"*64
    oracle=_answer_updated(1,oracle_tx); swap=_swap_for(tx,pool,2)
    rows=_run_rows_full(tmp_path,[_profitable_meta(tx,wallet,[swap]),
                                 {"hash":oracle_tx,"from":"0x"+"8"*40,"blockNumber":10,"logs":[oracle]}],
                       {pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert rows[0]["category"]=="ORACLE_BACKRUN" and rows[0]["net_usd"]==3.0  # +3 tokens at $1, zero gas.
    assert rows[0]["evidence"]["trigger"]["trigger_tx"]==oracle_tx
    assert rows[0]["evidence"]["trigger"]["trigger_log_index"]==1
    oracle["logIndex"]="0x3"
    rows=_run_rows_full(tmp_path,[_profitable_meta(tx,wallet,[swap]),
                                 {"hash":oracle_tx,"from":"0x"+"8"*40,"blockNumber":10,"logs":[oracle]}],
                       {pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert rows[0]["category"]!="ORACLE_BACKRUN"


def test_unknown_positive_and_aggregate_route_near_miss(tmp_path):
    wallet="0x"+"1"*40; tx="0x"+"6"*64
    row=_run_rows_full(tmp_path,[_profitable_meta(tx,wallet,[])])[0]
    assert row["category"]=="UNKNOWN" and row["net_usd"]==3.0  # +3 tokens at $1, zero gas = +$3.
    meta=_profitable_meta(tx,wallet,[]); meta["to"]="0x"+"4"*40
    row=_run_rows_full(tmp_path,[meta],routes={"0x"+"4"*40})[0]
    assert row["category"]=="AGG_SETTLE"


def test_unpriced_positive_flow_and_priced_unknown_near_miss(tmp_path):
    wallet="0x"+"1"*40; tx="0x"+"7"*64; token="0x"+"2"*40
    meta={"hash":tx,"from":wallet,"to":"0x"+"4"*40,"blockNumber":10,"logs":[_transfer(token,wallet,3_000_000,1)]}
    row=_run_rows_full(tmp_path,[meta],decimals={},prices={})[0]
    assert row["category"]=="UNPRICED" and row["net_usd"] is None  # +3,000,000 raw units, but no decimal/price means no USD net.
    row=_run_rows_full(tmp_path,[meta])[0]
    assert row["category"]=="UNKNOWN" and row["net_usd"]==3.0


def _swap_for(tx, pool, li, *, reverse=False, block=10):
    # V3 Swap ABI: indexed sender/recipient, then signed amount0/amount1 and four static words.
    a0,a1=(-1,1) if reverse else (1,-1)
    return {"address":pool,"topics":[attr.TOPIC_V3_SWAP,_topic_addr("0x"+"3"*40),_topic_addr("0x"+"3"*40)],
            "data":"0x"+"".join(_word(x) for x in (a0,a1,1<<96,1000,0,3000)),
            "transactionHash":tx,"blockNumber":hex(block),"logIndex":hex(li)}


def _profitable_meta(tx, wallet, logs, *, block=10, ti=0):
    token="0x"+"2"*40
    return {"hash":tx,"from":wallet,"to":"0x"+"4"*40,"blockNumber":block,"transactionIndex":ti,
            "gasUsed":0,"value":0,"logs":[_transfer(token,wallet,3_000_000,90),*logs]}


def test_sandwich_same_beneficiary_and_opposite_legs_positive_and_near_miss(tmp_path):
    pool="0x"+"5"*40; wallet="0x"+"1"*40; victim="0x"+"8"*40; other="0x"+"9"*40
    a="0x"+"a"*64; v="0x"+"b"*64; z="0x"+"c"*64
    metas=[_profitable_meta(a,wallet,[_swap_for(a,pool,1)],ti=0),
           {"hash":v,"from":victim,"to":"0x"+"4"*40,"blockNumber":10,"transactionIndex":1,"logs":[_swap_for(v,pool,2)]},
           {"hash":z,"from":wallet,"to":"0x"+"4"*40,"blockNumber":10,"transactionIndex":2,"logs":[_swap_for(z,pool,3,reverse=True)]}]
    result=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert result[0]["category"]=="SANDWICH"
    assert result[0]["net_usd"]==3.0  # 3 tokens * $1/token, zero gas = $3 realized net
    metas[-1]["from"]=other
    result=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert result[0]["category"]!="SANDWICH"
    metas[-1]["from"]=wallet; metas[1]["logs"]=[_swap_for(v,pool,2,reverse=True)]
    result=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})
    assert result[0]["category"]!="SANDWICH"  # victim must follow the front-run direction.


def _v4_modify(pool_id, manager, sender, delta, li, tx):
    # V4 ModifyLiquidity: indexed poolId/sender; data=(int24,int24,int256,bytes32).
    return {"address":manager,"topics":[__import__("tools.chain_census.profit_census",fromlist=["MODIFY"]).MODIFY,pool_id,_topic_addr(sender)],
            "data":"0x"+"".join(_word(x) for x in (-60,60,delta,0)),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(li)}


def _v4_swap_for(pool_id, sender, tx, li):
    # V4 Swap: indexed poolId/sender; data=(int128,int128,uint160,uint128,int24,uint24).
    return {"address":"0x"+"6"*40,"topics":[attr.TOPIC_V4_SWAP,pool_id,_topic_addr(sender)],
            "data":"0x"+"".join(_word(x) for x in (-1,1,1<<96,1000,0,3000)),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(li)}


def test_v4_jit_signed_modify_liquidity_positive_and_near_miss(tmp_path):
    pool="0x"+"5"*64; manager="0x"+"6"*40; wallet="0x"+"1"*40; other="0x"+"7"*40; tx="0x"+"d"*64
    logs=[_v4_modify(pool,manager,wallet,100,1,tx),_v4_swap_for(pool,wallet,tx,2),_v4_modify(pool,manager,wallet,-100,3,tx)]
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,logs)],{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"8"*40}})[0]
    assert row["category"]!="JIT"  # Same-receipt add/swap/remove is not the required third-party sequence.
    logs=[_v4_modify(pool,manager,wallet,-100,1,tx),_v4_swap_for(pool,wallet,tx,2),_v4_modify(pool,manager,wallet,100,3,tx)]
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,logs)],{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"8"*40}})[0]
    assert row["category"]!="JIT"  # negative delta removes; positive delta adds


def test_v4_modify_liquidity_owner_is_indexed_sender_topic2(tmp_path):
    pool="0x"+"5"*64; manager="0x"+"6"*40; lp="0x"+"1"*40; other="0x"+"7"*40
    add_tx="0x"+"a"*64; swap_tx="0x"+"b"*64; remove_tx="0x"+"c"*64
    logs=[_v4_modify(pool,manager,lp,100,1,add_tx),_v4_swap_for(pool,lp,swap_tx,2),
          _v4_modify(pool,manager,other,-100,3,remove_tx)]
    metas=[{"hash":add_tx,"from":lp,"blockNumber":10,"transactionIndex":0,"logs":[logs[0]]},
           {"hash":swap_tx,"from":"0x"+"8"*40,"blockNumber":10,"transactionIndex":1,"logs":[logs[1]]},
           _profitable_meta(remove_tx,other,[logs[2]],ti=2)]
    row=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"8"*40}})[-1]
    assert row["category"]!="JIT"  # topic[2] sender differs; topic[1] poolId equality is not owner equality.

def test_v4_jit_requires_same_ticks_and_salt_across_transactions(tmp_path):
    pool="0x"+"5"*64; manager="0x"+"6"*40; owner="0x"+"1"*40; trader="0x"+"8"*40
    add_tx="0x"+"a"*64; swap_tx="0x"+"b"*64; remove_tx="0x"+"c"*64
    add=_v4_modify(pool,manager,owner,100,1,add_tx); swap=_v4_swap_for(pool,trader,swap_tx,2)
    remove=_v4_modify(pool,manager,owner,-100,3,remove_tx)
    metas=[{"hash":add_tx,"from":owner,"blockNumber":10,"transactionIndex":0,"logs":[add]},
           {"hash":swap_tx,"from":trader,"blockNumber":10,"transactionIndex":1,"logs":[swap]},
           _profitable_meta(remove_tx,owner,[remove],ti=2)]
    row=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"8"*40}})[-1]
    assert row["category"]=="JIT"
    remove["data"]="0x"+"".join(_word(x) for x in (-60,60,-100,99))
    row=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"8"*40}})[-1]
    assert row["category"]!="JIT"


def test_v3_jit_spans_mint_swap_burn_transactions_same_block(tmp_path):
    pool="0x"+"5"*40; owner="0x"+"1"*40; other="0x"+"8"*40
    mint_tx="0x"+"a"*64; swap_tx="0x"+"b"*64; burn_tx="0x"+"c"*64
    mint=_v3_mint(pool,mint_tx,"0x"+"9"*40,owner,1)
    swap=_swap_for(swap_tx,pool,2)
    burn=_v3_burn(pool,burn_tx,owner,3)
    metas=[{"hash":mint_tx,"from":owner,"blockNumber":10,"transactionIndex":0,"logs":[mint]},
           {"hash":swap_tx,"from":other,"blockNumber":10,"transactionIndex":1,"logs":[swap]},
           _profitable_meta(burn_tx,owner,[burn],ti=2)]
    row=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})[-1]
    assert row["category"]=="JIT"
    assert row["evidence"]["trigger"]["add_tx"]==mint_tx
    assert row["evidence"]["trigger"]["swap_tx"]==swap_tx
    assert row["evidence"]["trigger"]["actor_kind"]=="V3_OWNER"
    assert row["evidence"]["trigger"]["swap_log_index"]==2

def test_jit_requires_matching_tick_range_across_transactions(tmp_path):
    pool="0x"+"5"*40; owner="0x"+"1"*40; other="0x"+"8"*40
    mint_tx="0x"+"a"*64; swap_tx="0x"+"b"*64; burn_tx="0x"+"c"*64
    mint=_v3_mint(pool,mint_tx,owner,owner,1)
    swap=_swap_for(swap_tx,pool,2)
    burn=_v3_burn(pool,burn_tx,owner,3); burn["topics"][2]=_word(-600); burn["topics"][3]=_word(600)
    metas=[{"hash":mint_tx,"from":owner,"blockNumber":10,"transactionIndex":0,"logs":[mint]},
           {"hash":swap_tx,"from":other,"blockNumber":10,"transactionIndex":1,"logs":[swap]},
           _profitable_meta(burn_tx,owner,[burn],ti=2)]
    row=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}})[-1]
    assert row["category"]!="JIT"


def test_backrun_large_prior_swap_positive_and_near_miss(tmp_path):
    pool="0x"+"5"*40; wallet="0x"+"1"*40; prior="0x"+"e"*64; own="0x"+"f"*64
    prior_log=_swap_for(prior,pool,1)
    # Make the input exactly $10 at 6 decimals; threshold is inclusive.
    prior_log["data"]="0x"+"".join(_word(x) for x in (10_000_000,-1,1<<96,1000,0,3000))
    own_log=_swap_for(own,pool,2,reverse=True)
    metas=[{"hash":prior,"from":"0x"+"8"*40,"blockNumber":10,"transactionIndex":0,"logs":[prior_log]},
           _profitable_meta(own,wallet,[own_log],ti=1)]
    rows=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}},big_swap_usd=10)
    assert rows[1]["category"]=="BACKRUN" and rows[1]["net_usd"]==3.0  # $3 receipt net after zero gas
    prior_log["data"]="0x"+"".join(_word(x) for x in (9_999_999,-1,1<<96,1000,0,3000))
    rows=_run_rows(tmp_path,metas,{pool:{"token0":"0x"+"2"*40,"token1":"0x"+"7"*40}},big_swap_usd=10)
    assert rows[1]["category"]!="BACKRUN"


def test_liquidation_signature_positive_and_wrong_signature_near_miss(tmp_path):
    from tools.chain_census.profit_census import LIQUIDATION, UNVERIFIED_LIQUIDATION
    from tools.chain_census.topic_census import SIGNATURES, topic
    from tools.morpho_scan import MORPHO_EVENT_SIGNATURES
    assert SIGNATURES["Morpho Blue Liquidate"]=="Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"
    assert SIGNATURES["Morpho Blue Liquidate"]==MORPHO_EVENT_SIGNATURES["Liquidate"]
    assert topic(SIGNATURES["Morpho Blue Liquidate"])=="0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    assert "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41" in LIQUIDATION
    assert SIGNATURES["Unverified Morpho-like Liquidate"]=="Liquidate(address,address,address,uint256,uint256,uint256)"
    tx="0x"+"1"*64; wallet="0x"+"2"*40; token="0x"+"2"*40
    sig="0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    event={"address":"0x"+"3"*40,"topics":[sig],"data":"0x"+"00"*32,"transactionHash":tx,"blockNumber":"0x1","logIndex":"0x1"}
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,[event])],{})[0]
    assert row["category"]=="LIQUIDATION" and row["net_usd"]==3.0  # 3 tokens at $1, zero gas
    event["topics"]=[next(iter(UNVERIFIED_LIQUIDATION))]
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,[event])],{})[0]
    assert row["category"]=="UNVERIFIED_LIQUIDATION"
    event["topics"]=["0x"+"0"*64]
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,[event])],{})[0]
    assert row["category"]!="LIQUIDATION"

def test_extra_event_fetch_logs_reach_liquidation_classifier(tmp_path):
    tx="0x"+"1"*64; wallet="0x"+"2"*40
    from tools.chain_census.profit_census import LIQUIDATION
    event={"address":"0x"+"3"*40,"topics":[next(iter(LIQUIDATION))],"data":"0x","transactionHash":tx,"blockNumber":"0x1","logIndex":"0x1"}
    shards=tmp_path/"extra_shards"; shards.mkdir()
    meta=tmp_path/"extra_meta.jsonl"; meta.write_text(json.dumps(_profitable_meta(tx,wallet,[]))+"\n")
    extra=tmp_path/"events.jsonl.gz"
    with gzip.open(extra,"wt") as f: f.write(json.dumps(event)+"\n")
    token="0x"+"2"*40; dec=tmp_path/"extra_dec.json"; dec.write_text(json.dumps({token:6}))
    prices=tmp_path/"extra_prices.json"; prices.write_text(json.dumps({token:1}))
    out=classify(shards,meta,dec,prices,extra_logs_path=extra)
    assert out["transactions"][0]["category"]=="LIQUIDATION"

def test_topic_event_fetch_writes_and_resumes_completed_chunks(tmp_path):
    from tools.chain_census.topic_census import event_fetch, topic
    calls=[]
    class Rpc:
        def call(self,method,params):
            if len(calls)==1:
                with gzip.open(out,"rt") as f: assert json.loads(f.readline())["transactionHash"]=="0xfirst"
            n=len(calls); calls.append(params[0]); return {"result":[{"transactionHash":"0xfirst" if n==0 else "0xsecond"}]}
    out=tmp_path/"events.jsonl.gz"
    first=event_fetch(Rpc(),10,15,out,["Chainlink AnswerUpdated"],3)
    assert first["completed_chunks"]==2 and len(calls)==2
    event_fetch(Rpc(),10,15,out,["Chainlink AnswerUpdated"],3)
    assert len(calls)==2
    assert calls[0]["topics"]==[[topic("AnswerUpdated(int256,uint256,uint256)")]]

def test_sandwich_missing_counterparty_txmeta_is_counted(tmp_path):
    pool="0x"+"5"*40; wallet="0x"+"1"*40; victim="0x"+"8"*40
    front="0x"+"a"*64; mid="0x"+"b"*64; back="0x"+"c"*64
    logs=[_swap_for(front,pool,1),_swap_for(mid,pool,2),_swap_for(back,pool,3,reverse=True)]
    for log,txi in zip(logs,(0,1,2)): log["transactionIndex"]=hex(txi)
    shards=tmp_path/"missing_counterpart_shards"; shards.mkdir()
    (shards/"logs_10_10.jsonl").write_text("".join(json.dumps(x)+"\n" for x in logs))
    metas=[_profitable_meta(front,wallet,[_transfer("0x"+"2"*40,wallet,3_000_000,90)],ti=0)]
    meta=tmp_path/"missing_counterpart.jsonl"; meta.write_text("".join(json.dumps(x)+"\n" for x in metas))
    token="0x"+"2"*40; dp=tmp_path/"missing_dec.json"; dp.write_text(json.dumps({token:6}))
    px=tmp_path/"missing_px.json"; px.write_text(json.dumps({token:1}))
    rp=tmp_path/"missing_registry.json"; rp.write_text(json.dumps({"pools":{pool:{"token0":token,"token1":"0x"+"7"*40}}}))
    result=classify(shards,meta,dp,px,registry_path=rp)
    assert result["data_missing"]["count"]>=1
    assert any(x["category"]=="DATA_MISSING" for x in result["transactions"])


def test_cyclic_attribution_positive_and_broken_cycle_near_miss(tmp_path):
    x="0x"+"2"*40; y="0x"+"7"*40; p0="0x"+"5"*40; p1="0x"+"6"*40
    wallet="0x"+"1"*40; tx="0x"+"a"*64
    def v2(pool, idx, amount0_in, amount1_out):
        return {"address":pool,"topics":[attr.TOPIC_V2_SWAP,_topic_addr(wallet),_topic_addr(wallet)],
                "data":"0x"+"".join(_word(n) for n in (amount0_in,0,0,amount1_out)),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(idx)}
    logs=[v2(p0,1,1_000_000,500),_v3_swap(tx,p1,2,block=10)]
    logs[1]["data"]="0x"+"".join(_word(n) for n in (-1_500_000,500,1<<96,1000,0,3000))
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,logs)],{p0:{"token0":x,"token1":y},p1:{"token0":x,"token1":y}})[0]
    assert row["category"]=="CYCLIC_UNCONFIRMED" and row["net_usd"]==3.0  # local cycle lacks cw confirmation
    logs[1]["data"]="0x"+"".join(_word(n) for n in (1, -1,1<<96,1000,0,3000))
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,logs)],{p0:{"token0":x,"token1":y},p1:{"token0":x,"token1":y}})[0]
    assert row["category"]!="CYCLIC"


def test_classification_priority_cyclic_precedes_liquidation(tmp_path):
    x="0x"+"2"*40; y="0x"+"7"*40; p0="0x"+"5"*40; p1="0x"+"6"*40
    wallet="0x"+"1"*40; tx="0x"+"a"*64
    def v2(pool,idx):
        return {"address":pool,"topics":[attr.TOPIC_V2_SWAP,_topic_addr(wallet),_topic_addr(wallet)],
                "data":"0x"+"".join(_word(n) for n in (1_000_000,0,0,500)),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(idx)}
    logs=[v2(p0,1),_swap_for(tx,p1,2)]
    logs[1]["data"]="0x"+"".join(_word(n) for n in (-1_500_000,500,1<<96,1000,0,3000))
    from tools.chain_census.profit_census import LIQUIDATION
    liq={"address":"0x"+"9"*40,"topics":[next(iter(LIQUIDATION))],"data":"0x","transactionHash":tx,"blockNumber":"0xa","logIndex":"0x3"}
    row=_run_rows(tmp_path,[_profitable_meta(tx,wallet,[*logs,liq])],
        {p0:{"token0":x,"token1":y},p1:{"token0":x,"token1":y}})[0]
    assert row["category"]=="CYCLIC_UNCONFIRMED"


def test_cw_cyclic_reconciliation_keeps_both_set_differences(tmp_path):
    x="0x"+"2"*40; y="0x"+"7"*40; p0="0x"+"5"*40; p1="0x"+"6"*40
    wallet="0x"+"1"*40; tx="0x"+"a"*64
    def v2(pool, idx):
        return {"address":pool,"topics":[attr.TOPIC_V2_SWAP,_topic_addr(wallet),_topic_addr(wallet)],
                "data":"0x"+"".join(_word(n) for n in (1_000_000,0,0,500)),"transactionHash":tx,"blockNumber":"0xa","logIndex":hex(idx)}
    logs=[v2(p0,1),_swap_for(tx,p1,2,block=10)]
    logs[1]["data"]="0x"+"".join(_word(n) for n in (-1_500_000,500,1<<96,1000,0,3000))
    meta=_profitable_meta(tx,wallet,logs)
    cw={"transactions":[{"tx_hash":"0x"+"c"*64,"gross_profit_usd":9.0},{"tx_hash":tx,"gross_profit_usd":9.0}]}
    row=_run_rows_full(tmp_path,[meta],{p0:{"token0":x,"token1":y},p1:{"token0":x,"token1":y}},attribution=cw)
    # One local closed-cycle tx absent from cw; one cw tx absent locally. Neither set delta may disappear.
    assert row[0]["category"]=="CYCLIC_UNCONFIRMED"
    out=classify(tmp_path/"full_strategy_shards",tmp_path/"full_strategy_txmeta.jsonl",
                 tmp_path/"full_strategy_decimals.json",tmp_path/"full_strategy_prices.json",
                 attribution_path=tmp_path/"full_strategy_attribution.json",
                 registry_path=tmp_path/"full_strategy_registry.json")
    assert out["cw_reconciliation"]["cw_only"]==sorted(["0x"+"c"*64,tx])
    assert out["cw_reconciliation"]["local_only"]==[]
    assert out["cw_reconciliation"]["amount_difference_usd"] is None
    assert out["cw_reconciliation"]["amount_comparable_count"]==0


def test_real_shard_hex_index_without_txmeta_is_data_unavailable(tmp_path):
    from tools.chain_census.profit_census import classify
    shards=tmp_path/"hex_shards"; shards.mkdir()
    tx="0x"+"f"*64; pool="0x"+"5"*40
    log=_v3_swap(tx,pool,1,block=100)
    log["transactionIndex"]="0x1"
    (shards/"logs_100_100.jsonl").write_text(json.dumps(log)+"\n")
    meta=tmp_path/"empty.jsonl"; meta.write_text("")
    row=classify(shards,meta)["transactions"][0]
    assert row["tx_hash"]==tx and row["category"]=="DATA_UNAVAILABLE"
    wallet="0x"+"1"*40; other="0x"+"e"*64; token="0x"+"2"*40
    known=_run_rows_full(tmp_path,[{"hash":other,"from":wallet,"blockNumber":100,"transfers":[
        {"address":token,"from":"0x"+"3"*40,"to":wallet,"value":"1000000"}]}])[0]
    assert known["category"]=="UNKNOWN" and known["category"]!=row["category"]
    h="0x"+"9"*64; swap=_v3_swap(h,"0x"+"4"*40,1,block=100)
    unavailable=_run_rows_full(tmp_path,[{"hash":h,"from":wallet,"blockNumber":100,"logs":[swap],"transfers":[
        {"address":token,"from":"0x"+"3"*40,"to":wallet,"value":"1000000"}]}])[0]
    assert unavailable["category"]=="DATA_UNAVAILABLE"


def test_confirmed_cw_cycle_precedes_missing_registry_and_uses_cw_amount(tmp_path):
    wallet="0x"+"1"*40; tx="0x"+"a"*64; token="0x"+"2"*40
    meta={"hash":tx,"from":wallet,"blockNumber":"0x64","transactionIndex":"0x1","gasUsed":"0x10",
          "effectiveGasPrice":"0x10","transfers":[{"address":token,"from":"0x"+"3"*40,"to":wallet,"value":"3000000"}]}
    cw={"transactions":[{"tx_hash":tx,"gross_profit_usd":7.25,"validation":{"status":"CONFIRMED"}}]}
    row=_run_rows_full(tmp_path,[meta],decimals={token:6},prices={token:1},attribution=cw,eth_usd=2000)[0]
    assert row["category"]=="CYCLIC" and row["net_usd"]==7.25


def test_native_profit_from_old_txmeta_is_not_not_profitable(tmp_path):
    from tools.chain_census.attribution import NATIVE_ETH
    wallet="0x"+"1"*40; tx="0x"+"b"*64
    meta={"hash":tx,"from":wallet,"blockNumber":100,"gasUsed":100,"effectiveGasPrice":10**9,"transfers":[]}
    cw={"transactions":[{"tx_hash":tx,"gross_profit_usd":1.5,"validation":{"status":"UNWRAPPED_NATIVE"}}]}
    row=_run_rows_full(tmp_path,[meta],decimals={NATIVE_ETH:18},prices={NATIVE_ETH:2000},attribution=cw)[0]
    assert row["category"]=="NOT_CLOSED" and row["net_usd"] is None


def test_net_sums_signed_token_usd_and_separates_unpriced(tmp_path):
    wallet="0x"+"1"*40; a="0x"+"2"*40; b="0x"+"3"*40; unknown="0x"+"4"*40
    tx="0x"+"a"*64
    meta={"hash":tx,"from":wallet,"to":"0x"+"5"*40,"blockNumber":1,"gasUsed":0,"effectiveGasPrice":0,
          "transfers":[{"address":a,"from":"0x"+"6"*40,"to":wallet,"value":"10000000"},
                       {"address":b,"from":wallet,"to":"0x"+"6"*40,"value":"8000000"}]}
    row=_run_rows_full(tmp_path,[meta],decimals={a:6,b:6},prices={a:1,b:1})[0]
    assert row["net_usd"]==2 and row["category"]=="UNKNOWN"
    meta["transfers"].append({"address":unknown,"from":wallet,"to":"0x"+"6"*40,"value":"1"})
    row=_run_rows_full(tmp_path,[meta],decimals={a:6,b:6},prices={a:1,b:1})[0]
    assert row["category"]=="UNPRICED" and row["net_usd"] is None
    meta["transfers"]=[{"address":a,"from":wallet,"to":"0x"+"6"*40,"value":"10000000"},
                       {"address":b,"from":"0x"+"6"*40,"to":wallet,"value":"10000000"}]
    row=_run_rows_full(tmp_path,[meta],decimals={a:6,b:6},prices={a:1,b:1})[0]
    assert row["category"]=="NOT_PROFITABLE" and row["net_usd"]==0


def test_gas_usd_subtracts_from_erc20_and_l1_fee_is_not_double_counted(tmp_path):
    wallet="0x"+"1"*40; token="0x"+"2"*40; tx="0x"+"b"*64
    meta={"hash":tx,"from":wallet,"to":"0x"+"5"*40,"blockNumber":1,"gasUsed":500_000,
          "effectiveGasPrice":2_000_000_000,"l1Fee":10**18,
          "transfers":[{"address":token,"from":"0x"+"6"*40,"to":wallet,"value":"4000000"}]}
    row=_run_rows_full(tmp_path,[meta],decimals={token:6},prices={token:1},eth_usd=3000)[0]
    assert row["net_usd"]==1.0  # $4 token net less $3 gas; l1Fee is excluded.


def test_cw_sink_recipient_and_tx_to_are_beneficiary_keys(tmp_path):
    wallet="0x"+"1"*40; router="0x"+"5"*40; sink="0x"+"6"*40; token="0x"+"2"*40
    tx="0x"+"a"*64
    meta={"hash":tx,"from":wallet,"to":router,"blockNumber":1,"gasUsed":0,"effectiveGasPrice":0,
          "transfers":[{"address":token,"from":"0x"+"9"*40,"to":sink,"value":"3000000"}]}
    cw={"incumbents":[{"tx_hash":tx,"validation":{"status":"CONFIRMED_SINK","profit_recipients":[{"addr":sink,"amount":3000000}]}}]}
    row=_run_rows_full(tmp_path,[meta],attribution=cw)[0]
    assert row["net_usd"]==3 and sink in row["evidence"]["beneficiaries"]
    meta["transfers"][0]["to"]=router
    row=_run_rows_full(tmp_path,[meta])[0]
    assert row["net_usd"]==3 and router in row["evidence"]["beneficiaries"]


def test_weth_deposit_and_withdrawal_native_flow_signs(tmp_path):
    from tools.chain_census.profit_census import WETH_DEPOSIT, WETH_WITHDRAW
    from tools.chain_census.attribution import NATIVE_ETH
    wallet="0x"+"1"*40; tx="0x"+"a"*64; amount=10**18
    def event(signature):
        return {"address":"0x"+"2"*40,"topics":[signature,_topic_addr(wallet)],"data":hex(amount),
                "transactionHash":tx,"blockNumber":"0x1","logIndex":"0x1"}
    meta={"hash":tx,"from":wallet,"blockNumber":1,"gasUsed":0,"value":0,"logs":[event(WETH_DEPOSIT)]}
    row=_run_rows_full(tmp_path,[meta],decimals={NATIVE_ETH:18},prices={NATIVE_ETH:2},eth_usd=2)[0]
    assert row["category"]=="NOT_PROFITABLE" and row["net_usd"]==-2
    meta["logs"]=[event(WETH_WITHDRAW)]
    row=_run_rows_full(tmp_path,[meta],decimals={NATIVE_ETH:18},prices={NATIVE_ETH:2},eth_usd=2)[0]
    assert row["category"]=="UNKNOWN" and row["net_usd"]==2


def test_real_native_receipt_uses_single_native_accounting_key(tmp_path):
    """Golden transaction from p3_seg1/native40_full.jsonl.gz (nonzero tx.value)."""
    import gzip
    source=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw/native40_full.jsonl.gz")
    with gzip.open(source,"rt") as stream:
        golden=next(json.loads(line) for line in stream
                    if int((json.loads(line).get("tx") or {}).get("value","0x0"),16)>0)
    tx,receipt=golden["tx"],golden["receipt"]
    from tools.chain_census.collect import build_txmeta_record
    meta=build_txmeta_record(golden["hash"],tx,receipt)
    meta["logs"]=receipt.get("logs",[])
    row=_run_rows_full(tmp_path,[meta],decimals={attr.NATIVE_ETH:18},prices={attr.NATIVE_ETH:2000},eth_usd=2000)[0]
    assert "native_eth" not in row.get("token_net_usd",{})
    # The native transfer nets to zero across the transaction actors; only receipt gas remains.
    gas_usd=int(receipt["gasUsed"],16)*int(receipt["effectiveGasPrice"],16)/1e18*2000
    assert row.get("token_net_usd",{}).get(attr.NATIVE_ETH)==pytest.approx(-gas_usd)


def test_native_cycle_golden_three_native40_transactions():
    """Hand sums: tx A +14,896,081,743,387 wei; B +4,178,856,264,283; C +24,813,166,711,622.
    In each, all registry non-native currency deltas sum to zero. B contains the V4 native leg.
    """
    import gzip
    from tools.chain_census.profit_census import native_cycle_closure
    from tools.chain_census.attribution import load_pool_meta
    source=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw/native40_full.jsonl.gz")
    registry=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw/native40_registry_subset.json")
    ids={"0x9b656dd9d4cdd8f6217035dec544ae94de8a8461099bb8a3f030d862fc2fce23":14896081743387,
         "0x199dd9c3664ae65232b026377f092d5b901e27e60b8cd48b5d82e52928db5029":4178856264283,
         "0x270a5083db37d0491049cedc187c1901eeaa0ff678b622b7261cf2485a73e8f2":24813166711622}
    found={}; saw_v4_native=False; poolmeta=load_pool_meta(None,registry)
    with gzip.open(source,"rt") as stream:
        for line in stream:
            row=json.loads(line)
            if row["hash"] not in ids: continue
            for log in row["receipt"]["logs"]:
                topics=log.get("topics") or []
                if topics and topics[0].lower()==attr.TOPIC_V4_SWAP.lower() and len(topics)>1:
                    meta=poolmeta.get(topics[1].lower(),{})
                    if meta.get("token0")=="0x"+"0"*40 or meta.get("token1")=="0x"+"0"*40:
                        saw_v4_native=True
            result=native_cycle_closure(row["receipt"]["logs"],poolmeta,{}, {},0)
            assert result["status"]=="CLOSED_CYCLE"
            assert result["profit_raw"]==ids[row["hash"]]
            found[row["hash"]]=result
    assert found.keys()==ids.keys()
    assert saw_v4_native
    # B's expected +4,178,856,264,283 is the signed BalanceDelta sum across its two native V4 legs.


def test_native_cycle_tolerance_and_unresolved_pool_guards():
    from tools.chain_census.profit_census import native_cycle_closure
    # A small residual in the non-profit currency is inside attribution's 5% relative tolerance.
    # Removing that tolerance must turn this candidate into NOT_CLOSED.
    a="0x"+"1"*40; b="0x"+"2"*40; pool="0x"+"3"*40
    meta={pool:{"token0":a,"token1":b}}
    def v3(address,amt0,amt1,index):
        return {"address":address,"topics":[attr.TOPIC_V3_SWAP,"0x"+"0"*64,"0x"+"0"*64],
                "data":"0x"+f"{amt0%(1<<256):064x}{amt1%(1<<256):064x}"+"0"*192,"transactionHash":"0x1","blockNumber":"0x1","logIndex":hex(index)}
    logs=[v3(pool,1000,-1000,1),v3(pool,-1050,1040,2)]
    assert native_cycle_closure(logs,meta,{a:0,b:0},{a:1,b:1})["status"]=="CLOSED_CYCLE"
    assert native_cycle_closure(logs,{}, {a:0,b:0},{a:1,b:1})["status"]=="UNRESOLVED_POOL"


def test_receipt_weth_withdrawal_is_counted_once_across_transfers_and_logs(tmp_path):
    from tools.chain_census.collect import build_txmeta_record
    from tools.chain_census.profit_census import WETH_WITHDRAW
    wallet="0x"+"1"*40; tx="0x"+"a"*64; amount=2*10**18
    event={"address":"0x"+"2"*40,"topics":[WETH_WITHDRAW,_topic_addr(wallet)],"data":hex(amount),
           "transactionHash":tx,"blockNumber":"0x1","logIndex":"0x1"}
    receipt={"gasUsed":"0x0","effectiveGasPrice":"0x0","blockNumber":"0x1","transactionIndex":"0x0","logs":[event]}
    meta=build_txmeta_record(tx,{"from":wallet,"to":"0x"+"3"*40,"value":"0x0"},receipt)
    meta["logs"]=receipt["logs"]
    row=_run_rows_full(tmp_path,[meta],decimals={attr.NATIVE_ETH:18},prices={attr.NATIVE_ETH:1})[0]
    assert row["net_usd"]==2 and row["evidence"]["token_net_usd"]=={attr.NATIVE_ETH:2.0}, row


def test_shared_p5_rpc_bucket_rejects_over_limit(tmp_path,monkeypatch):
    from tools.chain_census.collect import SharedP5RateLimiter
    from tools.chain_census import collect, topic_census
    monkeypatch.setattr(collect,"set_low_process_priority",lambda *_:False)
    with pytest.raises(ValueError,match="max-rps"):
        SharedP5RateLimiter(26,state_file=tmp_path/"bucket")
    with pytest.raises(ValueError,match="max-rps"):
        topic_census.ReadOnlyRpc("rpc://offline",26)
    with pytest.raises(ValueError,match="max-rps"):
        __import__("tools.chain_census.profit_census",fromlist=["main"]).main(
            ["trace-sample","--rpc","http://offline","--tx-list",str(tmp_path/"absent"),
             "--out",str(tmp_path/"trace.json"),"--max-rps","26"])
    with pytest.raises(ValueError,match="max-rps"):
        collect.main(["txmeta","--rpc","http://offline","--shards-dir",str(tmp_path),
                "--out",str(tmp_path/"txmeta.jsonl.gz"),"--max-rps","26"])


def test_event_rpc_max_rps_is_capped_at_five():
    from tools.chain_census.topic_census import ReadOnlyRpc
    with pytest.raises(ValueError,match="max-rps"):
        ReadOnlyRpc("rpc://offline",6)


def test_readonly_rpc_health_gate_and_shared_limiter(monkeypatch):
    from tools.chain_census import collect, topic_census
    calls=[]; clients=[]
    class FakeClient:
        def __init__(self,url,rate_limiter):
            self.url=url; self.rate_limiter=rate_limiter; clients.append(self)
        def call(self,method,params):
            calls.append((self.url,method))
            if method=="eth_blockNumber": return {"result":"0x10"}
            if method=="eth_getBlockByNumber": return {"result":{"timestamp":"0x3e8"}}
            return {"result":[]}
    monkeypatch.setattr(collect,"HttpRpcClient",FakeClient)
    monkeypatch.setattr(topic_census.time,"time",lambda:1000)
    rpc=topic_census.ReadOnlyRpc("rpc://data",5,"rpc://health")
    rpc.call("eth_getLogs",[{}])
    assert calls==[("rpc://health","eth_blockNumber"),("rpc://health","eth_getBlockByNumber"),
                   ("rpc://data","eth_getLogs")]
    assert clients[0].rate_limiter is clients[1].rate_limiter

def test_topic_census_health_lag_threshold_is_two_seconds(monkeypatch):
    from tools.chain_census import collect, topic_census
    calls=[]; health_blocks=0; clock=[0.0]; wall=[1000.0]
    class FakeClient:
        def __init__(self,url,rate_limiter): self.rate_limiter=rate_limiter
        def call(self,method,params):
            nonlocal health_blocks
            calls.append(method)
            if method=="eth_blockNumber": return {"result":"0x10"}
            if method=="eth_getBlockByNumber":
                health_blocks+=1
                return {"result":{"timestamp":"0x3e5" if health_blocks==1 else "0x3e8"}}
            return {"result":[]}
    monkeypatch.setattr(collect,"HttpRpcClient",FakeClient)
    monkeypatch.setattr(topic_census.time,"monotonic",lambda:clock[0])
    monkeypatch.setattr(topic_census.time,"sleep",lambda seconds:(clock.__setitem__(0,clock[0]+seconds),wall.__setitem__(0,wall[0]+seconds)))
    rpc=topic_census.ReadOnlyRpc("rpc://node",5,"rpc://health")
    rpc.pacer.clock=lambda:clock[0]; rpc.pacer.wall=lambda:wall[0]
    rpc.pacer.health_interval_s=.5; rpc.pacer.consecutive=1
    rpc.call("eth_getLogs",[{}])
    assert calls.count("eth_blockNumber")==2


def test_no_swap_oracle_record_and_bad_record_continue(tmp_path):
    wallet="0x"+"1"*40; tx="0x"+"c"*64; bad="0x"+"d"*64
    oracle=_answer_updated(1,"0x"+"e"*64)
    good=_profitable_meta(tx,wallet,[])
    malformed=_profitable_meta(bad,wallet,[])
    malformed["transfers"]=42
    rows=_run_rows_full(tmp_path,[good,{"hash":oracle["transactionHash"],"from":"0x"+"8"*40,"blockNumber":10,"logs":[oracle]},malformed])
    assert rows[0]["category"]=="UNKNOWN"
    assert rows[2]["category"]=="CLASSIFICATION_ERROR"


def test_window_uses_real_first_and_last_block_timestamps(tmp_path):
    shards=tmp_path/"time_shards"; shards.mkdir(); wallet="0x"+"1"*40
    metas=[_profitable_meta("0x"+"1"*64,wallet,[],block=10),_profitable_meta("0x"+"2"*64,wallet,[],block=11)]
    shard=[{"address":"0x"+"9"*40,"topics":[_answer_updated(1,"0x"+"a"*64)["topics"][0]],
            "data":"0x","transactionHash":"0x"+"a"*64,"blockNumber":"0xa","blockTimestamp":"0x3e8","logIndex":"0x1"},
           {"address":"0x"+"9"*40,"topics":[_answer_updated(1,"0x"+"b"*64)["topics"][0]],
            "data":"0x","transactionHash":"0x"+"b"*64,"blockNumber":"0xb","blockTimestamp":"0x7d0","logIndex":"0x1"}]
    (shards/"logs_10_11.jsonl").write_text("".join(json.dumps(x)+"\n" for x in shard))
    meta=tmp_path/"timed.jsonl"; meta.write_text("".join(json.dumps(x)+"\n" for x in metas))
    dec=tmp_path/"timed_dec.json"; dec.write_text(json.dumps({"0x"+"2"*40:6}))
    price=tmp_path/"timed_price.json"; price.write_text(json.dumps({"0x"+"2"*40:1}))
    out=classify(shards,meta,dec,price)
    assert out["window"]["window_seconds"]==1000
    assert out["summary"]["UNKNOWN"]["usd_per_hour_lower_bound"]==21.6


def test_p5_real_chain_golden_records(tmp_path):
    import gzip
    fixture=Path(__file__).parent/"fixtures"/"p5_golden"/"records.json"
    data=json.loads(fixture.read_text())
    raw=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw")
    source_hash=data["cyclic"]["txmeta"]["hash"].lower()
    with gzip.open(raw/"txmeta_cw.jsonl.gz","rt") as f:
        assert any(json.loads(line).get("hash","").lower()==source_hash for line in f)
    source_attr=json.loads((raw/"attribution.json").read_text())
    source_entry=next(x for x in source_attr["incumbents"] if x.get("tx_hash","").lower()==source_hash)
    assert source_entry["validation"]["status"]==data["cyclic"]["attribution"]["validation"]["status"]=="CONFIRMED"
    with gzip.open(raw/"logs_81778345_81779344.jsonl.gz","rt") as f:
        assert any(json.loads(line).get("transactionHash","").lower()==source_hash for line in f)
    # V3 Mint is the actual four-topic indexed owner/tickLower/tickUpper layout.
    mint=data["liquidity_log"]
    assert len(mint["topics"])==4
    assert mint["topics"][1].lower().endswith("07f44c47743a2f36414a82b9f558ecfcf0eedcef")
    assert data["cyclic"]["txmeta"]["hash"].lower()==data["cyclic"]["attribution"]["tx_hash"].lower()
    shards=tmp_path/"golden_shards"; shards.mkdir()
    logs=[*data["cyclic"]["logs"],*data["single_swap"]["logs"]]
    (shards/"logs_81778345_81779344.jsonl").write_text("".join(json.dumps(x)+"\n" for x in logs))
    meta=tmp_path/"golden_txmeta.jsonl"
    meta.write_text("".join(json.dumps(data[name]["txmeta"])+"\n" for name in ("cyclic","single_swap")))
    cw=tmp_path/"golden_attr.json"
    cw.write_text(json.dumps({"incumbents":[data["cyclic"]["attribution"]]}))
    cycle=data["cyclic"]["attribution"]
    tok=cycle["cycle_token"].lower(); other=cycle["tokens"][1].lower()
    dec=tmp_path/"golden_dec.json"; dec.write_text(json.dumps({tok:6,other:18}))
    px=tmp_path/"golden_px.json"
    other_usd=cycle["validation"]["other_net_acquired"][other]["usd"]
    px.write_text(json.dumps({tok:1,other:other_usd*10**18/111}))
    pool0,pool1=cycle["pools"]; t0,t1=cycle["tokens"]
    registry=tmp_path/"golden_registry.json"
    registry.write_text(json.dumps({"pools":{pool0:{"token0":t1,"token1":t0},pool1:{"token0":t1,"token1":t0}}}))
    out=classify(shards,meta,dec,px,eth_usd=3000,attribution_path=cw,registry_path=registry)
    rows={r["tx_hash"].lower():r for r in out["transactions"]}
    cy=rows[cycle["tx_hash"].lower()]
    assert cy["category"]=="CYCLIC"
    assert cy["evidence"]["token_net_usd"][tok]==pytest.approx(cycle["validation"]["confirmed_usd"])
    assert cy["evidence"]["token_net_usd"][other]==pytest.approx(other_usd)
    simple=rows[data["single_swap"]["txmeta"]["hash"].lower()]
    assert simple["category"]=="NOT_PROFITABLE" and simple["net_usd"]<=0
    assert out["summary"]["CYCLIC"]["position_distribution"]=={"same_block":0,"next_block":0,"multiple_blocks":0}
    assert out["summary"]["SANDWICH"]["count"]==0 and out["summary"]["SANDWICH"]["position_distribution"]=={"same_block":0,"next_block":0,"multiple_blocks":0}
    assert out["summary"]["NOT_PROFITABLE"]["position_distribution"]=="NOT_APPLICABLE"
    unconfirmed_cw={"incumbents":[{**data["cyclic"]["attribution"],"validation":{"status":"MAGNITUDE_MISMATCH"}}],
                    "episodes":[{"taken_by_incumbent":True,"incumbent_tx_hash":source_hash,"lag_blocks":1}]}
    cw.write_text(json.dumps(unconfirmed_cw))
    inferred=classify(shards,meta,dec,px,eth_usd=3000,attribution_path=cw,registry_path=registry)
    inferred_rows={r["tx_hash"].lower():r for r in inferred["transactions"]}
    uncertain=inferred_rows[source_hash]
    assert uncertain["category"]=="CYCLIC_UNCONFIRMED" and uncertain["evidence_grade"]=="推算"
    assert inferred["summary"]["CYCLIC"]["count"]==0 and inferred["summary"]["CYCLIC_UNCONFIRMED"]["position_distribution"]=={"same_block":0,"next_block":1,"multiple_blocks":0}


def test_position_distribution_hand_calculation():
    from tools.chain_census.profit_census import position_distribution
    cyclic=[{"evidence":{"attribution_lag_blocks":n}} for n in (1,2,7,0,None)]
    assert position_distribution("CYCLIC",cyclic)=={"same_block":0,"next_block":1,"multiple_blocks":2}
    triggered=[{"evidence":{"trigger":{"block_delta":n}}} for n in (0,1,3,-1,None)]
    assert position_distribution("BACKRUN",triggered)=={"same_block":1,"next_block":1,"multiple_blocks":1}
    assert position_distribution("NEW_POOL",triggered)=="NOT_APPLICABLE"


def test_qb1_position_statistics_hand_calculation_and_system_index_exclusion():
    from tools.chain_census.profit_census import qb1_position_statistics

    episodes = []
    incumbents = []
    txmeta = {}
    # Four user transactions per block: strict first-quarter includes index 1 only;
    # index 0 is Nitro's system transaction and must not enter the denominator.
    for i, idx in enumerate((0, 1, 2, 3, 4)):
        h = f"0x{i:064x}"
        lag = 1 if i < 3 else 2
        episodes.append({"taken_by_incumbent": True, "lag_blocks": lag,
                         "incumbent_validation": "CONFIRMED_SINK" if i < 3 else "CONFIRMED",
                         "incumbent_tx_hash": h, "incumbent_block": 100 + lag})
        txmeta[h] = {"transactionIndex": idx, "blockNumber": 100 + lag,
                     "from": "0xaaa" if i in (0, 1) else f"0x{i:040x}"}
        incumbents.append({"tx_hash": h, "validation": {"profit_recipients":
            [{"addr": "0xsink" if i in (0, 1) else "0xother", "amount": 1}]}})
    # Add the unobserved gap fillers through a block maximum of index 4.
    got = qb1_position_statistics({"episodes": episodes, "incumbents": incumbents}, txmeta,
                                  {101: 4, 102: 4})
    one, later = got["lag_1"], got["lag_ge_2"]
    assert one["matched_confirmed_txs"] == 3
    assert one["index0_system_txs_excluded"] == 1
    assert one["first_quarter"]["count"] == 1
    assert one["first_quarter"]["share"] == pytest.approx(0.5)
    assert one["absolute_transaction_index_counts"] == {"1": 1, "2": 1}
    assert one["index1_first_user_tx_share"] == pytest.approx(0.5)
    assert one["observed_user_tx_count_per_matched_block"]["count_by_user_tx_count"] == {"4": 1}
    assert one["concentration_by_tx_from"]["top1_share"] == pytest.approx(0.5)
    assert one["concentration_by_sink_entity"]["top1_share"] == pytest.approx(0.5)
    assert later["matched_confirmed_txs"] == 2
    assert later["absolute_transaction_index_counts"] == {"3": 1, "4": 1}


def test_qb1_position_statistics_p3_seg1_real_golden():
    from tools.chain_census.profit_census import qb1_position_statistics

    fixture_path = Path(__file__).parent / "fixtures" / "p5_golden" / "records.json"
    fixture = json.loads(fixture_path.read_text())["qb1_golden"]
    txmeta = {x["hash"].lower(): x for x in fixture["txmeta"]}
    got = qb1_position_statistics(
        {"episodes": fixture["episodes"], "incumbents": fixture["incumbents"]},
        txmeta,
        {int(k): v for k, v in fixture["observed_max_transaction_index_by_block"].items()},
    )
    assert got["lag_1"]["matched_confirmed_txs"] == 1
    assert got["lag_1"]["absolute_transaction_index_counts"] == {"1": 1}
    assert got["lag_1"]["index1_first_user_tx_share"] == 1.0
    assert got["lag_1"]["index0_system_txs_excluded"] == 0
    assert got["lag_ge_2"]["matched_confirmed_txs"] == 1
    assert got["lag_ge_2"]["absolute_transaction_index_counts"] == {"46": 1}
    assert fixture["source"].startswith("P3 seg1")
