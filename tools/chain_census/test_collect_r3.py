import gzip
import io
import json
import urllib.error

import pytest

from tools.chain_census import collect as C


class FakeResp:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_stats_count_retries_as_calls(monkeypatch):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x10"}).encode()
    seq = [urllib.error.URLError("boom"), urllib.error.URLError("boom2"), FakeResp(body)]

    def fake_urlopen(req, timeout=None):
        x = seq.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    st = C.RpcStats()
    cl = C.HttpRpcClient("http://x", C.RateLimiter(1000.0), stats=st)
    assert cl.call("eth_blockNumber", [])["result"] == "0x10"
    m = st.snapshot()["eth_blockNumber"]
    # 3 HTTP attempts: 2 failed + 1 ok  -> calls=3, retries=2, errors=2
    assert (m["calls"], m["retries"], m["errors"]) == (3, 2, 2)
    assert m["resp_bytes"] == len(body)
    assert st.total_calls() == 3


def test_stats_count_rpc_error_response(monkeypatch):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "limit"}}).encode()
    monkeypatch.setattr(C.urllib.request, "urlopen", lambda req, timeout=None: FakeResp(body))
    st = C.RpcStats()
    cl = C.HttpRpcClient("http://x", C.RateLimiter(1000.0), stats=st)
    with pytest.raises(C.RpcRangeOrLimitError):
        cl.call("eth_getLogs", [{}])
    m = st.snapshot()["eth_getLogs"]
    assert (m["calls"], m["retries"], m["errors"]) == (1, 0, 1)


class LogsClient:
    """eth_getLogs mock: one log per block; optional hook after N getLogs calls."""

    def __init__(self, head=2000, after=None):
        self.head, self.after, self.n = head, after, 0
        self.ranges = []

    def call(self, method, params):
        if method == "eth_blockNumber":
            return {"result": hex(self.head)}
        assert method == "eth_getLogs"
        q = params[0]
        a, b = int(q["fromBlock"], 16), int(q["toBlock"], 16)
        self.ranges.append((a, b))
        self.n += 1
        if self.after:
            self.after(self.n)
        return {"result": [{"blockNumber": hex(x), "topics": [C.TOPIC_V2_SYNC], "data": "0x"} for x in range(a, b + 1)]}


def test_stop_file_writes_partial_shard_and_marks_stopped(tmp_path):
    stop = tmp_path / "STOP"
    cl = LogsClient(after=lambda n: stop.touch() if n == 3 else None)
    out = tmp_path / "o"
    s = C.collect_census_shards(cl, 1000, 1099, out, batch_blocks=10, shard_blocks=100, stop_file=stop, verbose=False)
    # batches 1000-1009, 1010-1019, 1020-1029 fetched, then stop is seen before the 4th getLogs
    assert len(cl.ranges) == 3
    assert s["status"] == "STOPPED" and s["last_block"] == 1029
    assert s["total_logs"] == 30
    assert (out / "logs_1000_1029.jsonl.gz").exists() and (out / "logs_1000_1029.done").exists()
    assert not (out / "logs_1000_1099.jsonl.gz").exists()
    with gzip.open(out / "logs_1000_1029.jsonl.gz", "rt") as f:
        assert sum(1 for _ in f) == 30


def test_stop_file_absent_completes(tmp_path):
    cl = LogsClient()
    s = C.collect_census_shards(cl, 1000, 1049, tmp_path / "o", batch_blocks=25, shard_blocks=50,
                                stop_file=tmp_path / "nostop", verbose=False)
    assert s["status"] == "COMPLETE" and s["total_logs"] == 50 and s["last_block"] == 1049


def test_cli_to_block_head_manifest_stats_and_exit(tmp_path, monkeypatch):
    cl = LogsClient(head=1049)

    class Fake:
        def __init__(self, rpc_url, rate_limiter=None, stats=None, **k):
            self.stats = stats
            self.inner = cl

        def call(self, method, params):
            self.stats.record(method, False, False, 100, 0.01)
            return cl.call(method, params)

    monkeypatch.setattr(C, "HttpRpcClient", Fake)
    out = tmp_path / "o"
    rc = C.main(["collect", "--from-block", "1000", "--to-block", "head", "--out", str(out),
                 "--batch-blocks", "25", "--shard-blocks", "50", "--max-rps", "1000"])
    assert rc == 0
    man = json.loads((out / "collection_manifest.json").read_text())
    assert man["to_block"] == 1049 and man["to_block_arg"] == "head" and man["status"] == "COMPLETE"
    st = json.loads((out / "stats.json").read_text())
    # 1 eth_blockNumber + 2 getLogs (50 blocks / 25 per batch)
    assert st["rpc_calls_total"] == 3 and st["blocks"] == 50 and st["logs"] == 50
    assert st["gz_bytes_total"] == sum(f.stat().st_size for f in out.glob("logs_*.jsonl.gz")) > 0
    assert st["by_method"]["eth_getLogs"]["calls"] == 2


def test_cli_stop_file_exit_code_3(tmp_path, monkeypatch):
    stop = tmp_path / "STOP"
    stop.touch()
    cl = LogsClient(head=1049)

    class Fake:
        def __init__(self, rpc_url, rate_limiter=None, stats=None, **k):
            pass

        def call(self, method, params):
            return cl.call(method, params)

    monkeypatch.setattr(C, "HttpRpcClient", Fake)
    rc = C.main(["collect", "--from-block", "1000", "--to-block", "1049", "--out", str(tmp_path / "o"),
                 "--stop-file", str(stop)])
    assert rc == 3
    assert json.loads((tmp_path / "o" / "collection_manifest.json").read_text())["status"] == "STOPPED"


def _topic_pad(addr):
    return "0x" + addr[2:].rjust(64, "0")


def test_txmeta_selects_multi_swap_txs_and_resumes(tmp_path):
    shards = tmp_path / "s"
    shards.mkdir()
    sw = C.TOPIC_V3_SWAP
    rows = [
        {"transactionHash": "0xaa", "topics": [sw], "blockNumber": "0x64"},
        {"transactionHash": "0xaa", "topics": [C.TOPIC_V2_SWAP], "blockNumber": "0x64"},
        {"transactionHash": "0xbb", "topics": [sw], "blockNumber": "0x65"},                 # single swap
        {"transactionHash": "0xcc", "topics": [sw], "blockNumber": "0x66"},
        {"transactionHash": "0xcc", "topics": [C.TOPIC_V2_SYNC], "blockNumber": "0x66"},    # swap + sync only
    ]
    with gzip.open(shards / "logs_100_199.jsonl.gz", "wt") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    calls = []

    class Cl:
        def call(self, method, params):
            calls.append((method, params[0]))
            if method == "eth_getTransactionByHash":
                return {"result": {"from": "0xABC", "to": "0xDEF", "nonce": "0x2a", "gasPrice": "0x3b9aca00",
                                   "maxFeePerGas": "0x77359400", "maxPriorityFeePerGas": "0x1"}}
            return {"result": {"gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00", "transactionIndex": "0x3",
                               "status": "0x1", "blockNumber": "0x64"}}

    out = tmp_path / "tm.jsonl.gz"
    r = C.collect_txmeta(Cl(), shards, out)
    assert r["candidates"] == 1 and r["fetched"] == 1
    assert [c[1] for c in calls] == ["0xaa", "0xaa"]
    rec = [json.loads(x) for x in gzip.open(out, "rt")]
    assert rec == [{"hash": "0xaa", "from": "0xabc", "to": "0xdef", "nonce": 42, "gasPrice": 10**9,
                    "maxFeePerGas": 2 * 10**9, "maxPriorityFeePerGas": 1, "gasUsed": 21000,
                    "effectiveGasPrice": 10**9, "transactionIndex": 3, "blockNumber": 100, "status": 1}]
    calls.clear()
    r2 = C.collect_txmeta(Cl(), shards, out)
    assert r2["fetched"] == 0 and r2["already_done"] == 1 and calls == []


def test_snapshot_subcommand_parses_to_gate_args():
    a = C.parse_args(["snapshot", "--final-state", "f.json.gz", "--out", "g.json"])
    assert a.subcommand == "snapshot" and str(a.final_state) == "f.json.gz"


def test_txmeta_single_swap_not_cycle_filtered_and_cap_is_reported(tmp_path):
    shards=tmp_path/"single"; shards.mkdir()
    row={"transactionHash":"0xaa","topics":[C.TOPIC_V3_SWAP],"blockNumber":"0x64"}
    with gzip.open(shards/"logs_100_199.jsonl.gz","wt") as f:
        f.write(json.dumps(row)+"\n")
    class Cl:
        def call(self,method,params):
            if method=="eth_getTransactionByHash": return {"result":{"from":"0x1","to":"0x2"}}
            return {"result":{"gasUsed":"0x0","effectiveGasPrice":"0x0","blockNumber":"0x64","logs":[]}}
    out=tmp_path/"single.jsonl.gz"
    result=C.collect_txmeta(Cl(),shards,out,pool_meta={"unused":{}},min_swaps=1,max_txs=1)
    assert result["candidate_count_before_cap"]==1 and result["max_txs_reached"]
    assert result["truncated"] is False and result["truncated_by_max_txs"]==0
    record=json.loads(gzip.open(out,"rt").readline())
    assert "logs" not in record  # Persist only compact receipt Transfer rows.


def test_txmeta_cap_truncation_is_explicit(tmp_path):
    shards=tmp_path/"cap"; shards.mkdir()
    with gzip.open(shards/"logs_1_3.jsonl.gz","wt") as f:
        for h in ("0xaa","0xbb"):
            f.write(json.dumps({"transactionHash":h,"topics":[C.TOPIC_V3_SWAP],"blockNumber":"0x1"})+"\n")
            f.write(json.dumps({"transactionHash":h,"topics":[C.TOPIC_V2_SWAP],"blockNumber":"0x1"})+"\n")
    class Cl:
        def call(self,method,params):
            if method=="eth_getTransactionByHash": return {"result":{"from":"0x1"}}
            return {"result":{"gasUsed":"0x0","effectiveGasPrice":"0x0","blockNumber":"0x1"}}
    result=C.collect_txmeta(Cl(),shards,tmp_path/"cap.jsonl.gz",max_txs=1)
    assert result["candidate_count_before_cap"]==2 and result["truncated"]
    assert result["truncated_by_max_txs"]==1


def test_receipt_storage_filters_to_transfer_and_weth_flow_rows():
    owner="0x"+"1"*40; zero="0x"+"0"*40
    from tools.chain_census.profit_census import WETH_DEPOSIT, WETH_WITHDRAW
    rc={"logs":[
        {"address":"0x"+"2"*40,"topics":[C.TRANSFER_TOPIC,"0x"+"0"*24+zero[2:],"0x"+"0"*24+owner[2:]],"data":hex(3)},
        {"address":"0x"+"3"*40,"topics":[WETH_DEPOSIT,"0x"+"0"*24+owner[2:]],"data":hex(4)},
        {"address":"0x"+"4"*40,"topics":["0x"+"0"*64],"data":"0x"},
    ]}
    rows=C.receipt_transfers(rc)
    assert len(rows)==2
    assert rows[0]["address"]=="0x"+"2"*40 and rows[0]["to"]==owner
    assert rows[1]["address"]=="native_eth" and rows[1]["from"]==owner
