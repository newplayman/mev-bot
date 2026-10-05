"""
test_hotpath_oracle.py - Differential testing suite for P1-B.

Tests:
1. Source scan: capture_corpus.py only references eth_blockNumber and eth_getLogs.
2. capture_corpus sorting and metadata with mocked HTTP.
3. Oracle stub network isolation: offline mode raises OracleNoNetwork and logs 0 network calls.
4. Determinism: two consecutive oracle_dump runs yield identical sha256.
5. CLI help flag functionality.
"""
from __future__ import annotations

import ast
import gzip
import hashlib
import io
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.hotpath_oracle.capture_corpus as capture_mod
import tools.hotpath_oracle.oracle_dump as oracle_mod

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def test_capture_corpus_source_scan_allowed_methods() -> None:
    """Enforces that capture_corpus.py source code ONLY contains eth_blockNumber and eth_getLogs."""
    source_path = Path(__file__).resolve().parent / "capture_corpus.py"
    source_text = source_path.read_text(encoding="utf-8")

    # Match all string literals matching 'eth_[a-zA-Z0-9]+'
    tree = ast.parse(source_text, filename=str(source_path))
    eth_methods_found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.match(r"^eth_[a-zA-Z0-9]+$", node.value):
                eth_methods_found.add(node.value)

    allowed = {"eth_blockNumber", "eth_getLogs"}
    disallowed = eth_methods_found - allowed
    assert not disallowed, f"Disallowed eth_* RPC methods discovered in source: {disallowed}"
    assert allowed.issubset(eth_methods_found), f"Missing required eth_* RPC methods: {allowed - eth_methods_found}"


def test_capture_corpus_sorting_and_mocked_http(tmp_path: Path) -> None:
    """Verifies capture_corpus correctly sorts logs by (blockNumber, logIndex) and produces correct metadata."""
    out_file = tmp_path / "captured.jsonl.gz"
    addrs_file = FIXTURES_DIR / "addresses.json"

    # Mock RPC responses
    mock_logs = [
        {"blockNumber": "0x66", "logIndex": "0x2", "address": "0x1111111111111111111111111111111111111111", "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"], "data": "0x"},
        {"blockNumber": "0x64", "logIndex": "0x5", "address": "0x2222222222222222222222222222222222222222", "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"], "data": "0x"},
        {"blockNumber": "0x64", "logIndex": "0x1", "address": "0x3333333333333333333333333333333333333333", "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"], "data": "0x"},
        {"blockNumber": "0x65", "logIndex": "0x0", "address": "0x4444444444444444444444444444444444444444", "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"], "data": "0x"},
    ]

    calls_made = []

    def mocked_urlopen(req: Any, timeout: float = 60.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        method = body.get("method")
        calls_made.append(method)
        if method == "eth_blockNumber":
            res = {"jsonrpc": "2.0", "id": body.get("id"), "result": "0x66"}
        elif method == "eth_getLogs":
            res = {"jsonrpc": "2.0", "id": body.get("id"), "result": mock_logs}
        else:
            raise RuntimeError(f"Unexpected method: {method}")

        resp_bytes = json.dumps(res).encode("utf-8")
        mock_resp = MagicMock()
        mock_resp.read.return_value = resp_bytes
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    with patch("urllib.request.urlopen", side_effect=mocked_urlopen):
        args = capture_mod.parse_args([
            "--rpc-url", "http://127.0.0.1:8547",
            "--addresses-file", str(addrs_file),
            "--from-block", "100",
            "--to-block", "102",
            "--out", str(out_file),
        ])
        capture_mod.run_capture(args)

    assert out_file.exists()
    assert all(c in {"eth_blockNumber", "eth_getLogs"} for c in calls_made)

    # Read and inspect output
    lines = gzip.decompress(out_file.read_bytes()).decode("utf-8").splitlines()
    assert len(lines) == 5  # 1 meta + 4 logs

    meta = json.loads(lines[0])
    assert "_corpus_meta" in meta
    assert meta["_corpus_meta"]["rpc_host"] == "127.0.0.1:8547"
    assert meta["_corpus_meta"]["block_range"] == [100, 102]
    assert meta["_corpus_meta"]["log_count"] == 4

    # Verify sorting by (blockNumber, logIndex)
    parsed_logs = [json.loads(line) for line in lines[1:]]
    sort_keys = [
        (int(l["blockNumber"], 16), int(l["logIndex"], 16))
        for l in parsed_logs
    ]
    assert sort_keys == sorted(sort_keys), f"Logs not sorted correctly: {sort_keys}"
    assert sort_keys == [(100, 1), (100, 5), (101, 0), (102, 2)]


def test_oracle_stub_network_isolation() -> None:
    """Verifies OracleStubClient strictly rejects offline network calls and counts successful calls as 0."""
    client = oracle_mod.OracleStubClient(rpc_url=None)
    assert client.successful_calls == 0

    with pytest.raises(oracle_mod.OracleNoNetwork):
        client.call("eth_call", [{}, "latest"])

    with pytest.raises(oracle_mod.OracleNoNetwork):
        client.call("eth_getLogs", [{}])

    assert client.successful_calls == 0


def test_oracle_dump_determinism_sha256(tmp_path: Path) -> None:
    """Runs oracle_dump twice on the corpus fixture and asserts exact sha256 match."""
    corpus_file = FIXTURES_DIR / "corpus_fixture.jsonl.gz"
    reg_file = FIXTURES_DIR / "pool_registry.json"
    liq_file = FIXTURES_DIR / "liquidity_state.json"
    tax_file = FIXTURES_DIR / "tax_cache.json"
    pers_file = FIXTURES_DIR / "pair_persistence.json"

    out1 = tmp_path / "oracle_run1.jsonl.gz"
    out2 = tmp_path / "oracle_run2.jsonl.gz"

    cmd_args1 = [
        "--corpus", str(corpus_file),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(tax_file),
        "--pair-persistence-file", str(pers_file),
        "--out", str(out1),
    ]
    cmd_args2 = [
        "--corpus", str(corpus_file),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(tax_file),
        "--pair-persistence-file", str(pers_file),
        "--out", str(out2),
    ]

    oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(cmd_args1))
    oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(cmd_args2))

    bytes1 = out1.read_bytes()
    bytes2 = out2.read_bytes()

    sha1 = hashlib.sha256(bytes1).hexdigest()
    sha2 = hashlib.sha256(bytes2).hexdigest()

    assert sha1 == sha2, f"Oracle output non-deterministic: {sha1} vs {sha2}"

    # Verify uncompressed structure
    lines = gzip.decompress(bytes1).decode("utf-8").splitlines()
    assert len(lines) >= 2  # at least logs + summary
    last_line = json.loads(lines[-1])
    assert "_oracle_summary" in last_line

    first_log_rec = json.loads(lines[0])
    for required_key in ("i", "block", "log_index", "address", "applied", "pool_state_after", "signals"):
        assert required_key in first_log_rec, f"Missing key {required_key} in record"


def test_oracle_stub_with_rpc_url_method_allowlist() -> None:
    """Verifies OracleStubClient with rpc_url pins block and enforces allowed methods allowlist."""
    client = oracle_mod.OracleStubClient(rpc_url="http://127.0.0.1:8547")
    client.current_log_block = 123456

    # eth_getLogs is forbidden for OracleStubClient
    with pytest.raises(oracle_mod.OracleRpcMethodForbidden):
        client.call_raw("eth_getLogs", [{}])

    # eth_sendRawTransaction is forbidden
    with pytest.raises(oracle_mod.OracleRpcMethodForbidden):
        client.call_raw("eth_sendRawTransaction", ["0x1234"])

    # eth_call pinning test with mocked urlopen
    captured_requests = []

    def mock_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        captured_requests.append(body)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": "0x"}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        res = client.call_raw("eth_call", [{"to": "0x1111111111111111111111111111111111111111"}, "latest"])
        assert res.get("ok") is True
        assert len(captured_requests) == 1
        # Block parameter must be pinned to hex(123456) == '0x1e240'
        assert captured_requests[0]["params"][1] == hex(123456)
        assert client.calls_by_method.get("eth_call") == 1
        assert client.errors_by_method.get("eth_getLogs") == 1
        assert client.errors_by_method.get("eth_sendRawTransaction") == 1


def test_oracle_dump_field_serialization_format(tmp_path: Path) -> None:
    """Verifies that floats in signals and pool state are formatted as float.hex()."""
    corpus_file = FIXTURES_DIR / "corpus_fixture.jsonl.gz"
    reg_file = FIXTURES_DIR / "pool_registry.json"
    liq_file = FIXTURES_DIR / "liquidity_state.json"
    tax_file = FIXTURES_DIR / "tax_cache.json"
    pers_file = FIXTURES_DIR / "pair_persistence.json"

    out = tmp_path / "oracle_format_check.jsonl.gz"
    oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args([
        "--corpus", str(corpus_file),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(tax_file),
        "--pair-persistence-file", str(pers_file),
        "--out", str(out),
    ]))

    lines = gzip.decompress(out.read_bytes()).decode("utf-8").splitlines()
    found_signal = False
    for line in lines[:-1]:
        rec = json.loads(line)
        for sig in rec.get("signals", []):
            found_signal = True
            for field in ("excess_bps", "gap_bps", "hurdle_bps"):
                val = sig.get(field)
                if val is not None:
                    assert isinstance(val, str), f"Float field {field} was not serialized as string: {type(val)}"
                    assert "p" in val or "0x" in val, f"Float field {field} is not in hex representation: {val}"
    assert found_signal, "Expected at least one signal in corpus fixture output"


def test_capture_corpus_address_limit(tmp_path: Path) -> None:
    """Verifies capture_corpus refuses addresses-file with more than 1000 addresses."""
    huge_addrs = [f"0x{i:040x}" for i in range(1001)]
    huge_file = tmp_path / "huge_addrs.json"
    huge_file.write_text(json.dumps(huge_addrs), encoding="utf-8")

    out_file = tmp_path / "out.jsonl.gz"
    args = capture_mod.parse_args([
        "--rpc-url", "http://127.0.0.1:8547",
        "--addresses-file", str(huge_file),
        "--from-block", "100",
        "--to-block", "101",
        "--out", str(out_file),
    ])
    with pytest.raises(ValueError, match="exceeds 1000 address limit"):
        capture_mod.run_capture(args)


def test_cli_help() -> None:
    """Verifies --help exits 0 for both tools."""
    p1 = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "capture_corpus.py"), "--help"], capture_output=True, text=True)
    assert p1.returncode == 0, f"capture_corpus --help failed: {p1.stderr}"
    assert "capture_corpus" in p1.stdout or "usage" in p1.stdout.lower()

    p2 = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "oracle_dump.py"), "--help"], capture_output=True, text=True)
    assert p2.returncode == 0, f"oracle_dump --help failed: {p2.stderr}"
    assert "oracle_dump" in p2.stdout or "usage" in p2.stdout.lower()


def test_oracle_dump_rpc_url_bootstrap_local2(tmp_path: Path) -> None:
    """Tests P1-B2: mock RPC with V3/V4 canned responses, asserts pinned block tags,

    order/estimate extraction, and byte-level determinism.
    """
    from tools.test_shadow_local_batch import ChainModel, V3Model, V4Model, _w

    v3 = V3Model(
        spacing=60,
        tick=0,
        ticks={-60: (10**18, 10**18), 60: (10**18, -10**18)},
        liquidity=10**18,
    )
    v4 = V4Model(
        pool_id="0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
        spacing=60,
        tick=0,
        ticks={-60: (10**18, 10**18), 60: (10**18, -10**18)},
        liquidity=10**18,
    )
    chain = ChainModel(
        v3={"0x4444444444444444444444444444444444444444": v3},
        v4={v4.pool_id: v4},
    )

    orig_v3_field = chain._v3_field

    def mocked_v3_field(to: str, cd: bytes) -> Any:
        sel = "0x" + cd[:4].hex()
        if sel == "0xddca3f43":  # fee()
            return True, _w(3000)
        return orig_v3_field(to, cd)

    chain._v3_field = mocked_v3_field

    captured_calls: List[Dict[str, Any]] = []

    def mocked_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        method = body.get("method")
        params = body.get("params", [])
        captured_calls.append({"method": method, "params": params})

        if method == "eth_call":
            res = chain.call_raw(method, params)
        elif method == "eth_getBlockByNumber":
            res = {"ok": True, "result": {"timestamp": "0x65123456", "number": params[0]}}
        elif method == "eth_blockNumber":
            res = {"ok": True, "result": "0x67"}
        elif method == "eth_getStorageAt":
            res = {"ok": True, "result": "0x" + "00" * 32}
        elif method == "eth_gasPrice":
            res = {"ok": True, "result": hex(100_000_000)}
        else:
            res = {"ok": False, "error": f"Method {method} not handled"}

        resp_bytes = json.dumps({
            "jsonrpc": "2.0",
            "id": body.get("id"),
            "result": res.get("result"),
        }).encode("utf-8")
        mock_resp = MagicMock()
        mock_resp.read.return_value = resp_bytes
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    corpus_file = FIXTURES_DIR / "corpus_fixture.jsonl.gz"
    reg_file = FIXTURES_DIR / "pool_registry.json"
    liq_file = FIXTURES_DIR / "liquidity_state.json"
    tax_file = FIXTURES_DIR / "tax_cache.json"
    pers_file = FIXTURES_DIR / "pair_persistence.json"

    out1 = tmp_path / "run1.jsonl.gz"
    out2 = tmp_path / "run2.jsonl.gz"

    args1 = [
        "--corpus", str(corpus_file),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(tax_file),
        "--pair-persistence-file", str(pers_file),
        "--rpc-url", "http://127.0.0.1:8547",
        "--eth-price-usd", "2500.0",
        "--out", str(out1),
    ]
    args2 = [
        "--corpus", str(corpus_file),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(tax_file),
        "--pair-persistence-file", str(pers_file),
        "--rpc-url", "http://127.0.0.1:8547",
        "--eth-price-usd", "2500.0",
        "--out", str(out2),
    ]

    with patch("urllib.request.urlopen", side_effect=mocked_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args1))
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args2))

    # Assert 1: Only allowed read methods were called
    allowed = oracle_mod.OracleStubClient.ALLOWED_NODE_METHODS
    called_methods = {c["method"] for c in captured_calls}
    assert called_methods.issubset(allowed), f"Disallowed methods called: {called_methods - allowed}"

    # Assert 2: All calls pinned block tag to a hex block (never 'latest' / 'pending')
    for c in captured_calls:
        m = c["method"]
        p = c["params"]
        if m == "eth_call":
            assert len(p) >= 2, f"eth_call missing block param: {p}"
            blk_tag = p[1]
            assert isinstance(blk_tag, str) and blk_tag.startswith("0x") and blk_tag not in ("latest", "pending"), f"eth_call block not pinned: {blk_tag}"
        elif m == "eth_getStorageAt":
            assert len(p) >= 3, f"eth_getStorageAt missing block param: {p}"
            blk_tag = p[2]
            assert isinstance(blk_tag, str) and blk_tag.startswith("0x") and blk_tag not in ("latest", "pending"), f"eth_getStorageAt block not pinned: {blk_tag}"
        elif m == "eth_getBlockByNumber":
            assert len(p) >= 1, f"eth_getBlockByNumber missing block param: {p}"
            blk_tag = p[0]
            assert isinstance(blk_tag, str) and blk_tag.startswith("0x") and blk_tag not in ("latest", "pending"), f"eth_getBlockByNumber block not pinned: {blk_tag}"

    # Assert 3: Output determinism (byte-identical sha256)
    sha1 = hashlib.sha256(out1.read_bytes()).hexdigest()
    sha2 = hashlib.sha256(out2.read_bytes()).hexdigest()
    assert sha1 == sha2, f"Runs produced different sha256: {sha1} != {sha2}"

    # Assert 4: Signal reached local2, produced order & estimate fields
    lines = gzip.decompress(out1.read_bytes()).decode("utf-8").splitlines()
    found_order_signal = False
    for line in lines[:-1]:
        rec = json.loads(line)
        for sig in rec.get("signals", []):
            if sig.get("gate_outcome") == "order":
                found_order_signal = True
                assert "estimate" in sig, "Signal missing estimate dictionary"
                assert "order" in sig, "Signal missing order dictionary"

                est = sig["estimate"]
                for key in ("amount_in", "direction", "expected_gross_profit", "expected_net_profit_usd", "effective_excess"):
                    assert key in est, f"Estimate missing key {key}: {est}"
                    # Big ints as decimal strings
                    if key in ("amount_in", "expected_gross_profit"):
                        assert isinstance(est[key], str) and est[key].isdigit(), f"{key} not decimal string: {est[key]}"
                    # Floats as float.hex()
                    elif key in ("expected_net_profit_usd", "effective_excess"):
                        assert isinstance(est[key], str) and ("p" in est[key] or "0x" in est[key]), f"{key} not float.hex(): {est[key]}"

                order_dict = sig["order"]
                # Must exclude wall-clock fields
                for wc_field in oracle_mod.WALL_CLOCK_FIELDS:
                    assert wc_field not in order_dict, f"Wall-clock field {wc_field} leaked into order dictionary"

    assert found_order_signal, "Expected at least one signal to reach local2 and produce an order"

    # Assert 5: Summary line records rpc calls and errors by method
    summary_obj = json.loads(lines[-1])
    assert "rpc_calls_by_method" in summary_obj, "Summary missing rpc_calls_by_method"
    assert "rpc_errors_by_method" in summary_obj, "Summary missing rpc_errors_by_method"
    assert summary_obj["rpc_calls_by_method"].get("eth_call", 0) > 0, "No eth_call accounted in summary"


def make_mock_logs_for_blocks(start_block: int = 998) -> Dict[int, List[Dict[str, Any]]]:
    """Generates valid log records for testing by mapping fixture logs across given block numbers."""
    corpus_file = FIXTURES_DIR / "corpus_fixture.jsonl.gz"
    lines = gzip.decompress(corpus_file.read_bytes()).decode("utf-8").splitlines()
    raw_logs = [json.loads(line) for line in lines[1:] if "_corpus_meta" not in line]
    logs_by_block: Dict[int, List[Dict[str, Any]]] = {}
    for i, log in enumerate(raw_logs):
        blk_num = start_block + (i // 2)
        log_copy = dict(log)
        log_copy["blockNumber"] = hex(blk_num)
        log_copy["logIndex"] = hex(i % 2)
        logs_by_block.setdefault(blk_num, []).append(log_copy)
    return logs_by_block


class FakeNitroNode:
    """Mock Nitro full node that advances head over time and rejects reads older than head - 128."""

    def __init__(
        self,
        start_head: int = 1000,
        window_size: int = 128,
        advance_step: int = 1,
        logs_start_block: Optional[int] = None,
        per_request_latency: float = 0.0,
        latency_fn: Optional[Callable[[Dict[str, Any]], float]] = None,
    ):
        self.head = start_head
        self.window_size = window_size
        self.advance_step = advance_step
        self.per_request_latency = per_request_latency
        self.latency_fn = latency_fn
        self.calls: List[Dict[str, Any]] = []
        eff_start = logs_start_block if logs_start_block is not None else (start_head - 1)
        self.logs_by_block = make_mock_logs_for_blocks(start_block=eff_start)

        from tools.test_shadow_local_batch import ChainModel, V3Model, V4Model, _w

        v3 = V3Model(
            spacing=60,
            tick=0,
            ticks={-60: (10**18, 10**18), 60: (10**18, -10**18)},
            liquidity=10**18,
        )
        v4 = V4Model(
            pool_id="0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
            spacing=60,
            tick=0,
            ticks={-60: (10**18, 10**18), 60: (10**18, -10**18)},
            liquidity=10**18,
        )
        self.default_v3 = v3
        self.chain = ChainModel(
            v3={"0x4444444444444444444444444444444444444444": v3},
            v4={v4.pool_id: v4},
        )
        orig_v3_field = self.chain._v3_field

        def mocked_v3_field(to: str, cd: bytes) -> Any:
            sel = "0x" + cd[:4].hex()
            if sel == "0xddca3f43":  # fee()
                return True, _w(3000)
            if to.lower() not in self.chain.v3:
                self.chain.v3[to.lower()] = self.default_v3
            return orig_v3_field(to, cd)

        self.chain._v3_field = mocked_v3_field

    def handle_request(self, body: Dict[str, Any]) -> Dict[str, Any]:
        lat = self.per_request_latency
        if self.latency_fn is not None:
            lat = self.latency_fn(body)
        if lat > 0:
            time.sleep(lat)
        req_id = body.get("id", 1)
        method = body.get("method")
        params = body.get("params", [])
        self.calls.append({"method": method, "params": params, "head_at_call": self.head})

        if method == "eth_blockNumber":
            curr = self.head
            self.head += self.advance_step
            return {"jsonrpc": "2.0", "id": req_id, "result": hex(curr)}

        elif method == "eth_getLogs":
            filt = params[0] if params else {}
            from_b = int(filt.get("fromBlock", "0x0"), 16)
            to_b = int(filt.get("toBlock", hex(self.head)), 16)
            matched = []
            for b in range(from_b, to_b + 1):
                if b in self.logs_by_block:
                    matched.extend(self.logs_by_block[b])
            return {"jsonrpc": "2.0", "id": req_id, "result": matched}

        elif method in ("eth_call", "eth_getStorageAt", "eth_getBlockByNumber"):
            # Extract pinned block tag
            if method == "eth_call":
                tag = params[1] if len(params) > 1 else None
            elif method == "eth_getStorageAt":
                tag = params[2] if len(params) > 2 else None
            else:  # eth_getBlockByNumber
                tag = params[0] if len(params) > 0 else None

            pinned_blk = None
            if tag is not None and str(tag).startswith("0x"):
                try:
                    pinned_blk = int(tag, 16)
                except ValueError:
                    pass
            elif isinstance(tag, int):
                pinned_blk = tag

            # Enforce non-archive Nitro ~128 block in-memory window check
            if pinned_blk is not None and pinned_blk < (self.head - self.window_size):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": f"historical state {hex(pinned_blk)} is not available",
                    },
                }

            if method == "eth_call":
                res = self.chain.call_raw(method, params)
                return {"jsonrpc": "2.0", "id": req_id, "result": res.get("result")}
            elif method == "eth_getStorageAt":
                return {"jsonrpc": "2.0", "id": req_id, "result": "0x" + "00" * 32}
            elif method == "eth_getBlockByNumber":
                blk_num = pinned_blk if pinned_blk is not None else self.head
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "timestamp": hex(1700000000 + blk_num),
                        "number": hex(blk_num),
                    },
                }

        elif method == "eth_gasPrice":
            return {"jsonrpc": "2.0", "id": req_id, "result": hex(100_000_000)}  # 0.1 gwei

        return {"jsonrpc": "2.0", "id": req_id, "error": f"Method {method} not handled"}


def test_fake_node_rejection_of_historical_state() -> None:
    """Verifies that FakeNitroNode serves near-head reads and rejects reads older than head - 128."""
    fake_node = FakeNitroNode(start_head=1000, window_size=128, advance_step=0)

    # Near-head read at block 998 (1000 - 2) -> must succeed
    req_good = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_call",
        "params": [{"to": "0x4444444444444444444444444444444444444444", "data": "0xddca3f43"}, hex(998)],
    }
    resp_good = fake_node.handle_request(req_good)
    assert "result" in resp_good
    assert "error" not in resp_good

    # Stale read at block 870 (1000 - 130 < 1000 - 128) -> must reject with Nitro historical state error
    req_stale = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "eth_call",
        "params": [{"to": "0x4444444444444444444444444444444444444444", "data": "0xddca3f43"}, hex(870)],
    }
    resp_stale = fake_node.handle_request(req_stale)
    assert "error" in resp_stale
    assert resp_stale["error"]["code"] == -32000
    assert "historical state" in resp_stale["error"]["message"]
    assert "not available" in resp_stale["error"]["message"]


def test_oracle_follow_mode_window_and_tape_replay_sha256(tmp_path: Path) -> None:
    """Verifies follow mode stays within ~128 block window, records tape, and tape replay reproduces exact sha256."""
    fake_node = FakeNitroNode(start_head=1000, window_size=128, advance_step=1)

    corpus_out = tmp_path / "corpus_follow.jsonl.gz"
    tape_out = tmp_path / "tape_follow.jsonl.gz"
    out_follow = tmp_path / "out_follow.jsonl.gz"
    out_replay = tmp_path / "out_replay.jsonl.gz"
    addrs_file = FIXTURES_DIR / "addresses.json"

    def mock_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        resp_obj = fake_node.handle_request(body)
        resp_bytes = json.dumps(resp_obj).encode("utf-8")
        mock_resp = MagicMock()
        mock_resp.read.return_value = resp_bytes
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    follow_args = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "0.05",
        "--max-blocks", "4",
        "--poll-interval-ms", "10",
        "--addresses-file", str(addrs_file),
        "--corpus-out", str(corpus_out),
        "--tape-out", str(tape_out),
        "--out", str(out_follow),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
    ]

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(follow_args))

    assert corpus_out.exists(), f"Corpus output missing: {corpus_out}"
    assert tape_out.exists(), f"Tape output missing: {tape_out}"
    assert out_follow.exists(), f"Oracle dump output missing: {out_follow}"

    # Verify all calls stayed within window and only allowed methods were called
    allowed_methods = {"eth_blockNumber", "eth_getLogs", "eth_call", "eth_getStorageAt", "eth_getBlockByNumber", "eth_gasPrice"}
    called_methods = {c["method"] for c in fake_node.calls}
    assert called_methods.issubset(allowed_methods), f"Disallowed RPC methods called: {called_methods - allowed_methods}"

    # Verify follow mode kept within window (lag overrun count == 0) and eager bootstrap succeeded
    follow_bytes = out_follow.read_bytes()
    follow_lines = gzip.decompress(follow_bytes).decode("utf-8").splitlines()
    follow_summary = json.loads(follow_lines[-1])
    meta_path = Path(f"{out_follow}.follow_meta.json")
    assert meta_path.exists(), f"Follow meta missing: {meta_path}"
    follow_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert follow_meta["lag_overrun_count"] == 0, f"Expected 0 lag overruns, got {follow_meta['lag_overrun_count']}"
    assert follow_meta["eth_price_usd"] is not None and abs(follow_meta["eth_price_usd"] - 2500.0) < 0.01, f"Expected eth_price_usd ~2500.0 from first pricing pool state, got {follow_meta['eth_price_usd']}"
    assert follow_summary["rpc_calls_by_method"]["eth_call"] > 0
    assert follow_summary["_oracle_summary"]["local2"]["bootstrap_eager_succeeded"] > 0

    # Verify that at least one signal reached local2 and produced an order
    found_order_signal = False
    for line in follow_lines[:-1]:
        rec = json.loads(line)
        for sig in rec.get("signals", []):
            if sig.get("gate_outcome") == "order":
                found_order_signal = True
                assert "estimate" in sig
                assert "order" in sig
    assert found_order_signal, "Expected at least one signal in follow mode to produce an order"

    # Now execute batch replay with --corpus and --tape-in (URLLIB MUST NOT BE CALLED: strict offline isolation)
    replay_args = [
        "--corpus", str(corpus_out),
        "--tape-in", str(tape_out),
        "--out", str(out_replay),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
    ]

    def forbidden_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Network accessed during offline tape replay!")

    with patch("urllib.request.urlopen", side_effect=forbidden_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(replay_args))

    assert out_replay.exists(), f"Replay output missing: {out_replay}"
    replay_bytes = out_replay.read_bytes()

    sha_follow = hashlib.sha256(follow_bytes).hexdigest()
    sha_replay = hashlib.sha256(replay_bytes).hexdigest()

    assert sha_follow == sha_replay, f"Byte-for-byte mismatch: follow={sha_follow} vs replay={sha_replay}"


def test_tape_miss_raised(tmp_path: Path) -> None:
    """Verifies TapeMiss is raised when an unrecorded request is attempted."""
    tape_file = tmp_path / "test_tape.jsonl.gz"
    recorder = oracle_mod.TapeRecorder(tape_file)
    recorder.record("eth_call", [{"to": "0x1111"}, "0x64"], result="0x123")
    recorder.close()

    replayer = oracle_mod.TapeReplayer(tape_file)
    # Known request succeeds
    res = replayer.get_response("eth_call", [{"to": "0x1111"}, "0x64"])
    assert res["result"] == "0x123"

    # Subsequent request for same key (deque empty now) raises TapeMiss
    with pytest.raises(oracle_mod.TapeMiss, match="TAPE_MISS"):
        replayer.get_response("eth_call", [{"to": "0x1111"}, "0x64"])

    # Unknown key raises TapeMiss
    with pytest.raises(oracle_mod.TapeMiss, match="TAPE_MISS"):
        replayer.get_response("eth_call", [{"to": "0x9999"}, "0x64"])


def test_lag_overrun_recording(tmp_path: Path) -> None:
    """Verifies that follow mode records lag_overrun events when lag > 64 blocks and continues without crashing."""
    fake_node = FakeNitroNode(start_head=1000, window_size=128, advance_step=0)

    # Force a jump on second eth_blockNumber call
    call_count = 0
    orig_handle = fake_node.handle_request

    def jumping_handle(body: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal call_count
        if body.get("method") == "eth_blockNumber":
            call_count += 1
            if call_count >= 2:
                fake_node.head = 1080  # jump from 1000 to 1080 (lag = 1080 - 999 = 81 > 64)
        return orig_handle(body)

    fake_node.handle_request = jumping_handle

    corpus_out = tmp_path / "corpus_lag.jsonl.gz"
    out_lag = tmp_path / "out_lag.jsonl.gz"
    addrs_file = FIXTURES_DIR / "addresses.json"

    def mock_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        resp_obj = fake_node.handle_request(body)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(resp_obj).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    args = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "0.05",
        "--max-blocks", "3",
        "--poll-interval-ms", "10",
        "--addresses-file", str(addrs_file),
        "--corpus-out", str(corpus_out),
        "--out", str(out_lag),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--eth-price-usd", "2500.0",
    ]

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args))

    assert out_lag.exists()
    meta_path = Path(f"{out_lag}.follow_meta.json")
    assert meta_path.exists(), f"Follow meta missing: {meta_path}"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["lag_overrun_count"] >= 1, f"Expected at least 1 lag overrun, got {meta['lag_overrun_count']}"


def test_oracle_batch_mode_tape_record_and_replay_sha256(tmp_path: Path) -> None:
    """Verifies that batch mode with --rpc-url and --tape-out produces a tape, and --tape-in replay reproduces exact sha256."""
    from tools.test_shadow_local_batch import ChainModel, V3Model, V4Model, _w

    v3 = V3Model(
        spacing=60,
        tick=0,
        ticks={-60: (10**18, 10**18), 60: (10**18, -10**18)},
        liquidity=10**18,
    )
    v4 = V4Model(
        pool_id="0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
        spacing=60,
        tick=0,
        ticks={-60: (10**18, 10**18), 60: (10**18, -10**18)},
        liquidity=10**18,
    )
    chain = ChainModel(
        v3={"0x4444444444444444444444444444444444444444": v3},
        v4={v4.pool_id: v4},
    )
    orig_v3_field = chain._v3_field

    def mocked_v3_field(to: str, cd: bytes) -> Any:
        sel = "0x" + cd[:4].hex()
        if sel == "0xddca3f43":
            return True, _w(3000)
        return orig_v3_field(to, cd)

    chain._v3_field = mocked_v3_field

    def mocked_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        method = body.get("method")
        params = body.get("params", [])
        if method == "eth_call":
            res = chain.call_raw(method, params)
        elif method == "eth_getBlockByNumber":
            res = {"ok": True, "result": {"timestamp": "0x65123456", "number": params[0]}}
        elif method == "eth_blockNumber":
            res = {"ok": True, "result": "0x67"}
        elif method == "eth_getStorageAt":
            res = {"ok": True, "result": "0x" + "00" * 32}
        else:
            res = {"ok": False, "error": f"Method {method} not handled"}
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": res.get("result")}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    corpus_file = FIXTURES_DIR / "corpus_fixture.jsonl.gz"
    tape_out = tmp_path / "batch_tape.jsonl.gz"
    out_record = tmp_path / "batch_out_record.jsonl.gz"
    out_replay = tmp_path / "batch_out_replay.jsonl.gz"

    record_args = [
        "--corpus", str(corpus_file),
        "--rpc-url", "http://127.0.0.1:8547",
        "--tape-out", str(tape_out),
        "--out", str(out_record),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--eth-price-usd", "2500.0",
    ]

    with patch("urllib.request.urlopen", side_effect=mocked_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(record_args))

    assert tape_out.exists()
    assert out_record.exists()

    replay_args = [
        "--corpus", str(corpus_file),
        "--tape-in", str(tape_out),
        "--out", str(out_replay),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--eth-price-usd", "2500.0",
    ]

    def forbidden_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Network accessed during offline tape replay!")

    with patch("urllib.request.urlopen", side_effect=forbidden_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(replay_args))

    assert out_replay.exists()
    sha_rec = hashlib.sha256(out_record.read_bytes()).hexdigest()
    sha_rep = hashlib.sha256(out_replay.read_bytes()).hexdigest()
    assert sha_rec == sha_rep, f"Batch tape mismatch: {sha_rec} != {sha_rep}"


def test_oracle_replay_fails_loudly_on_tape_miss(tmp_path: Path) -> None:
    """Verifies that running batch replay on a truncated/insufficient tape raises TapeMiss (TAPE_MISS)."""
    corpus_file = FIXTURES_DIR / "corpus_fixture.jsonl.gz"
    sparse_tape = tmp_path / "sparse_tape.jsonl.gz"
    out_file = tmp_path / "out_miss.jsonl.gz"

    # Write a tape containing only a single dummy call
    rec = oracle_mod.TapeRecorder(sparse_tape)
    rec.record("eth_call", [{"to": "0x0000000000000000000000000000000000000000"}, "0x1"], result="0x")
    rec.close()

    replay_args = [
        "--corpus", str(corpus_file),
        "--tape-in", str(sparse_tape),
        "--out", str(out_file),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--eth-price-usd", "2500.0",
    ]

    with pytest.raises(oracle_mod.TapeMiss, match="TAPE_MISS"):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(replay_args))


def test_oracle_dump_validation_errors(tmp_path: Path) -> None:
    """Verifies CLI argument validation rules for follow mode and tape mode."""
    # Follow mode requires rpc-url
    args1 = [
        "--follow",
        "--minutes", "1.0",
        "--addresses-file", str(FIXTURES_DIR / "addresses.json"),
        "--corpus-out", str(tmp_path / "c.jsonl.gz"),
        "--out", str(tmp_path / "o.jsonl.gz"),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
    ]
    with pytest.raises(ValueError, match="--rpc-url is required in --follow mode"):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args1))

    # Follow mode requires minutes
    args2 = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--addresses-file", str(FIXTURES_DIR / "addresses.json"),
        "--corpus-out", str(tmp_path / "c.jsonl.gz"),
        "--out", str(tmp_path / "o.jsonl.gz"),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
    ]
    with pytest.raises(ValueError, match="--minutes > 0 is required"):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args2))

    # Follow mode requires corpus-out
    args3 = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "1.0",
        "--addresses-file", str(FIXTURES_DIR / "addresses.json"),
        "--out", str(tmp_path / "o.jsonl.gz"),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
    ]
    with pytest.raises(ValueError, match="--corpus-out is required in --follow mode"):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args3))

    # Batch mode without corpus fails
    args4 = [
        "--out", str(tmp_path / "o.jsonl.gz"),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
    ]
    with pytest.raises(ValueError, match="--corpus is required in batch mode"):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(args4))


def test_oracle_follow_mode_bootstrap_advance_head_multi_round_and_replay_sha256(tmp_path: Path) -> None:
    """Verifies that follow mode re-runs bootstrap when head advances (>64 block lag),
    records rounds in follow_meta, and tape replay reproduces exact sha256 including summary."""
    fake_node = FakeNitroNode(start_head=1000, window_size=128, advance_step=1)

    # Populate logs_by_block for 1080..1085
    fake_node.logs_by_block = make_mock_logs_for_blocks(start_block=1080)

    call_count = 0
    orig_handle = fake_node.handle_request

    def jumping_handle(body: Dict[str, Any]) -> Dict[str, Any]:
        nonlocal call_count
        if body.get("method") == "eth_blockNumber":
            call_count += 1
            if call_count == 2:
                # After round 1 eager bootstrap finishes, head has jumped to 1080
                fake_node.head = 1080
        return orig_handle(body)

    fake_node.handle_request = jumping_handle

    corpus_out = tmp_path / "corpus_bootstrap_multi.jsonl.gz"
    tape_out = tmp_path / "tape_bootstrap_multi.jsonl.gz"
    out_follow = tmp_path / "out_bootstrap_multi.jsonl.gz"
    out_replay = tmp_path / "out_bootstrap_multi_replay.jsonl.gz"
    addrs_file = FIXTURES_DIR / "addresses.json"

    def mock_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        resp_obj = fake_node.handle_request(body)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(resp_obj).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    follow_args = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "0.05",
        "--max-blocks", "4",
        "--poll-interval-ms", "10",
        "--addresses-file", str(addrs_file),
        "--corpus-out", str(corpus_out),
        "--tape-out", str(tape_out),
        "--out", str(out_follow),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
    ]

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(follow_args))

    assert corpus_out.exists()
    assert tape_out.exists()
    assert out_follow.exists()

    meta_path = Path(f"{out_follow}.follow_meta.json")
    assert meta_path.exists()
    follow_meta = json.loads(meta_path.read_text(encoding="utf-8"))

    # Assert 2 bootstrap rounds occurred and recorded
    assert follow_meta["bootstrap_rounds"] == 2
    assert len(follow_meta["bootstrap_history"]) == 2
    assert follow_meta["bootstrap_history"][0]["round"] == 1
    assert follow_meta["bootstrap_history"][0]["pinned_block"] == 998
    assert follow_meta["bootstrap_history"][0]["lag"] == 82
    assert follow_meta["bootstrap_history"][1]["round"] == 2
    assert follow_meta["bootstrap_history"][1]["pinned_block"] == 1079
    assert follow_meta["bootstrap_history"][1]["lag"] <= 64
    assert follow_meta["final_pinned_block"] == 1079
    assert follow_meta["start_block"] == 1080

    # Assert ETH price was discovered from pool state and signal produced order
    assert follow_meta["eth_price_usd"] is not None and abs(follow_meta["eth_price_usd"] - 2500.0) < 0.01

    follow_bytes = out_follow.read_bytes()
    follow_lines = gzip.decompress(follow_bytes).decode("utf-8").splitlines()
    found_order_signal = False
    for line in follow_lines[:-1]:
        rec = json.loads(line)
        for sig in rec.get("signals", []):
            if sig.get("gate_outcome") == "order":
                found_order_signal = True
                assert "estimate" in sig
                assert "order" in sig
    assert found_order_signal, "Expected at least one signal to produce an order after multi-round bootstrap"

    # Now execute batch replay with --corpus and --tape-in (URLLIB MUST NOT BE CALLED: strict offline isolation)
    replay_args = [
        "--corpus", str(corpus_out),
        "--tape-in", str(tape_out),
        "--out", str(out_replay),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
    ]

    def forbidden_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Network accessed during offline tape replay!")

    with patch("urllib.request.urlopen", side_effect=forbidden_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(replay_args))

    assert out_replay.exists()
    replay_bytes = out_replay.read_bytes()

    sha_follow = hashlib.sha256(follow_bytes).hexdigest()
    sha_replay = hashlib.sha256(replay_bytes).hexdigest()

    if sha_follow != sha_replay:
        replay_lines = gzip.decompress(replay_bytes).decode("utf-8").splitlines()
        s_follow = json.loads(follow_lines[-1])
        s_replay = json.loads(replay_lines[-1])
        o_follow = s_follow.get("_oracle_summary", {})
        o_replay = s_replay.get("_oracle_summary", {})
        for k in o_follow:
            if o_follow[k] != o_replay.get(k):
                print(f"\n[ORACLE SUMMARY DIFF] {k}:\n  follow: {o_follow[k]}\n  replay: {o_replay.get(k)}")
        for k in s_follow:
            if k != "_oracle_summary" and s_follow[k] != s_replay.get(k):
                print(f"\n[SUMMARY DIFF] {k}:\n  follow: {s_follow[k]}\n  replay: {s_replay.get(k)}")

    assert sha_follow == sha_replay, f"Multi-round replay byte mismatch: follow={sha_follow} vs replay={sha_replay}"


def test_oracle_market_refs_refresh_cadence_and_tape_replay(tmp_path: Path) -> None:
    """P1-B5: Verifies that market-refs refresh interval is rate-limited by synthetic seconds,
    refreshes both eth_price_usd and eth_gasPrice, records gasPrice in tape, and replays identically."""
    fake_node = FakeNitroNode(start_head=1000, window_size=128, advance_step=1)

    corpus_out = tmp_path / "corpus_cadence.jsonl.gz"
    tape_out = tmp_path / "tape_cadence.jsonl.gz"
    out_follow = tmp_path / "out_cadence.jsonl.gz"
    out_replay = tmp_path / "out_cadence_replay.jsonl.gz"
    addrs_file = FIXTURES_DIR / "addresses.json"

    def mock_urlopen(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        resp_obj = fake_node.handle_request(body)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(resp_obj).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    # With interval 1.0s: block 999 refreshes to 2500.0, then block 1000 (delta=1.0s >= 1.0s) refreshes to 2674.15
    follow_args = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "0.05",
        "--max-blocks", "4",
        "--poll-interval-ms", "10",
        "--addresses-file", str(addrs_file),
        "--corpus-out", str(corpus_out),
        "--tape-out", str(tape_out),
        "--out", str(out_follow),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--market-refs-refresh-interval-seconds", "1.0",
    ]

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(follow_args))

    meta_path = Path(f"{out_follow}.follow_meta.json")
    assert meta_path.exists()
    follow_meta = json.loads(meta_path.read_text(encoding="utf-8"))

    # Verified: under 1.0s synthetic cadence, second pool update at block 1000 refreshed eth_price_usd
    assert follow_meta["eth_price_usd"] is not None and abs(follow_meta["eth_price_usd"] - 2674.1498) < 0.01

    # Verify eth_gasPrice was recorded to tape
    tape_lines = gzip.decompress(tape_out.read_bytes()).decode("utf-8").splitlines()
    tape_methods = [json.loads(line).get("method") for line in tape_lines]
    assert "eth_gasPrice" in tape_methods, f"eth_gasPrice not recorded in tape: {tape_methods}"

    # Replay offline from tape
    replay_args = [
        "--corpus", str(corpus_out),
        "--tape-in", str(tape_out),
        "--out", str(out_replay),
        "--registry-file", str(FIXTURES_DIR / "pool_registry.json"),
        "--liquidity-state-file", str(FIXTURES_DIR / "liquidity_state.json"),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--market-refs-refresh-interval-seconds", "1.0",
    ]

    def forbidden_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Network accessed during offline tape replay!")

    with patch("urllib.request.urlopen", side_effect=forbidden_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(replay_args))

    sha_follow = hashlib.sha256(out_follow.read_bytes()).hexdigest()
    sha_replay = hashlib.sha256(out_replay.read_bytes()).hexdigest()
    assert sha_follow == sha_replay, f"Cadence test tape mismatch: {sha_follow} != {sha_replay}"


def test_oracle_concurrent_pinned_bootstrap_latency_determinism_and_replay_sha256(tmp_path: Path) -> None:
    """P1-B6: Verifies that concurrent pinned bootstrap finishes faster with a bounded worker pool
    under per-request latency, tape order is strictly deterministic (sorted by pool key) even under
    network completion jitter, and follow vs replay produces byte-identical files including the final summary."""
    # 1. Create a multi-pool watchlist (20 pools)
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    usdc = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"
    pools_dict: Dict[str, Any] = {}
    addrs_list: List[str] = []

    # Pricing reference pool
    pricing_pool = "0x9999999999999999999999999999999999999999"
    pools_dict[pricing_pool] = {
        "pool": pricing_pool,
        "token0": weth,
        "token1": usdc,
        "fee": 500,
        "tickSpacing": 10,
        "factory": "0x1f98431c8ad98523631ae4a59f267346ea31f984",
        "is_v3": True,
        "venue": "uniswap_v3",
        "status": "RESOLVED",
    }
    addrs_list.append(pricing_pool)

    # 19 additional pools sharing (weth, usdc) token pair so they enter pair_index
    for i in range(1, 20):
        p_addr = f"0x{i:02x}" + "a" * 38
        pools_dict[p_addr] = {
            "pool": p_addr,
            "token0": weth,
            "token1": usdc,
            "fee": 3000 + i,
            "tickSpacing": 60,
            "factory": "0x1f98431c8ad98523631ae4a59f267346ea31f984",
            "is_v3": True,
            "venue": "uniswap_v3",
            "status": "RESOLVED",
        }
        addrs_list.append(p_addr)

    reg_file = tmp_path / "pool_registry_multi.json"
    reg_file.write_text(json.dumps({"pools": pools_dict}), encoding="utf-8")
    liq_file = tmp_path / "liquidity_state_multi.json"
    liq_file.write_text(json.dumps({"pool_usd_volume": {p: 100000.0 for p in addrs_list}}), encoding="utf-8")
    addrs_file = tmp_path / "addresses_multi.json"
    addrs_file.write_text(json.dumps(addrs_list), encoding="utf-8")

    # Latency: 8ms per RPC request
    per_req_latency = 0.008

    # Test A: Measure serial bootstrap duration (concurrency=1)
    fake_node_serial = FakeNitroNode(start_head=1000, advance_step=0, per_request_latency=per_req_latency)
    out_serial = tmp_path / "out_serial.jsonl.gz"
    corpus_serial = tmp_path / "corpus_serial.jsonl.gz"

    def mock_urlopen_serial(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        resp_obj = fake_node_serial.handle_request(body)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(resp_obj).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    serial_args = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "0.01",
        "--max-blocks", "1",
        "--poll-interval-ms", "10",
        "--addresses-file", str(addrs_file),
        "--corpus-out", str(corpus_serial),
        "--out", str(out_serial),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--bootstrap-concurrency", "1",
        "--eth-price-usd", "2500.0",
    ]

    t0_serial = time.perf_counter()
    with patch("urllib.request.urlopen", side_effect=mock_urlopen_serial):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(serial_args))
    t_serial = time.perf_counter() - t0_serial

    # Test B: Measure concurrent bootstrap duration (concurrency=16) with intentional response latency jitter
    # Create latency fn that inverts completion order based on pool address
    sorted_addrs = sorted([a.lower() for a in addrs_list])
    # Map each address to an inverse latency: smallest address gets largest delay
    addr_delay_map = {addr: (len(sorted_addrs) - idx) * 0.001 for idx, addr in enumerate(sorted_addrs)}

    def jittered_latency_fn(body: Dict[str, Any]) -> float:
        method = body.get("method")
        if method == "eth_call":
            params = body.get("params", [])
            if params and isinstance(params[0], dict):
                to_addr = params[0].get("to", "").lower()
                data_hex = params[0].get("data", "").lower()
                for addr, delay in addr_delay_map.items():
                    if to_addr == addr or addr[2:].lower() in data_hex:
                        return per_req_latency + delay
        return per_req_latency

    fake_node_concurrent = FakeNitroNode(start_head=1000, advance_step=0, latency_fn=jittered_latency_fn)
    out_follow = tmp_path / "out_concurrent.jsonl.gz"
    corpus_out = tmp_path / "corpus_concurrent.jsonl.gz"
    tape_out = tmp_path / "tape_concurrent.jsonl.gz"
    out_replay = tmp_path / "out_concurrent_replay.jsonl.gz"

    def mock_urlopen_concurrent(req: Any, timeout: float = 10.0) -> Any:
        body = json.loads(req.data.decode("utf-8"))
        resp_obj = fake_node_concurrent.handle_request(body)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(resp_obj).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    concurrent_args = [
        "--follow",
        "--rpc-url", "http://127.0.0.1:8547",
        "--minutes", "0.01",
        "--max-blocks", "1",
        "--poll-interval-ms", "10",
        "--addresses-file", str(addrs_file),
        "--corpus-out", str(corpus_out),
        "--tape-out", str(tape_out),
        "--out", str(out_follow),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--bootstrap-concurrency", "16",
        "--eth-price-usd", "2500.0",
    ]

    t0_concurrent = time.perf_counter()
    with patch("urllib.request.urlopen", side_effect=mock_urlopen_concurrent):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(concurrent_args))
    t_total_concurrent = time.perf_counter() - t0_concurrent

    # Read precise pinned bootstrap round time from follow_meta
    meta_path_serial = Path(f"{out_serial}.follow_meta.json")
    assert meta_path_serial.exists(), "Serial follow_meta.json not created"
    meta_serial = json.loads(meta_path_serial.read_text(encoding="utf-8"))
    t_serial = float(meta_serial["wall_timings"]["bootstrap_duration_s"])

    meta_path_concurrent = Path(f"{out_follow}.follow_meta.json")
    assert meta_path_concurrent.exists(), "Concurrent follow_meta.json not created"
    meta_concurrent = json.loads(meta_path_concurrent.read_text(encoding="utf-8"))
    t_concurrent = float(meta_concurrent["wall_timings"]["bootstrap_duration_s"])

    # Anti-fabrication calculations
    n_pools = len(addrs_list)
    diff_s = round(t_serial - t_concurrent, 4)
    is_degenerate = (t_concurrent <= 0.0001 or n_pools < 5)
    speedup = round(t_serial / t_concurrent, 2) if not is_degenerate else 0.0
    verdict = "PASS" if (not is_degenerate and speedup > 1.2 and diff_s > 0) else ("DEGENERATE" if is_degenerate else "FAIL")

    metric_report = (
        f"[P1-B6 Metrics] n_pools={n_pools} per_request_latency={per_req_latency}s "
        f"t_serial={t_serial:.4f}s t_concurrent={t_concurrent:.4f}s "
        f"diff={diff_s:.4f}s speedup={speedup}x verdict={verdict}"
    )
    print(metric_report)

    assert not is_degenerate, f"DEGENERATE benchmark: t_concurrent={t_concurrent:.4f}s"
    assert t_concurrent < t_serial, f"Concurrent bootstrap {t_concurrent:.4f}s not faster than serial {t_serial:.4f}s (diff={diff_s:.4f}s)"
    assert speedup > 1.2, f"Speedup {speedup}x <= 1.2x"

    # Assert Deterministic Tape Order:
    # All bootstrap eth_call requests recorded in tape must be sorted by target pool address
    tape_lines = gzip.decompress(tape_out.read_bytes()).decode("utf-8").splitlines()
    tape_pool_calls = []
    for line in tape_lines:
        entry = json.loads(line)
        if entry.get("method") == "eth_call" and entry.get("params"):
            p0 = entry["params"][0]
            if isinstance(p0, dict):
                to_addr = p0.get("to", "").lower()
                data_hex = p0.get("data", "").lower()
                for p in sorted_addrs:
                    if (to_addr == p or p[2:].lower() in data_hex) and p not in tape_pool_calls:
                        tape_pool_calls.append(p)
                        break

    assert len(tape_pool_calls) == n_pools, f"Expected {n_pools} unique bootstrap pools in tape, got {len(tape_pool_calls)}"
    assert tape_pool_calls == sorted(tape_pool_calls), (
        f"Tape order is non-deterministic or not sorted by pool key:\n"
        f"Actual: {tape_pool_calls}\nExpected: {sorted(tape_pool_calls)}"
    )

    # Test C: Tape replay full-file byte-identical sha256 including summary line
    replay_args = [
        "--corpus", str(corpus_out),
        "--tape-in", str(tape_out),
        "--out", str(out_replay),
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--tax-cache-file", str(FIXTURES_DIR / "tax_cache.json"),
        "--pair-persistence-file", str(FIXTURES_DIR / "pair_persistence.json"),
        "--bootstrap-concurrency", "16",
        "--eth-price-usd", "2500.0",
    ]

    def forbidden_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Network accessed during offline tape replay!")

    with patch("urllib.request.urlopen", side_effect=forbidden_urlopen):
        oracle_mod.run_oracle_dump(oracle_mod.build_parser().parse_args(replay_args))

    sha_follow = hashlib.sha256(out_follow.read_bytes()).hexdigest()
    sha_replay = hashlib.sha256(out_replay.read_bytes()).hexdigest()
    assert sha_follow == sha_replay, f"Follow vs Replay full-file SHA256 mismatch: follow={sha_follow} vs replay={sha_replay}"

    # Verify summary specifics
    follow_lines = gzip.decompress(out_follow.read_bytes()).decode("utf-8").splitlines()
    follow_summary = json.loads(follow_lines[-1])
    oracle_summary = follow_summary["_oracle_summary"]

    # eth_price_never_set moved out of summary stats
    assert "eth_price_never_set" not in oracle_summary.get("stats", {})
    # open_closing_watches_at_write_time is 0
    assert oracle_summary.get("open_closing_watches_at_write_time") == 0

    # follow_meta has eth_price_never_set
    meta_path = Path(f"{out_follow}.follow_meta.json")
    assert meta_path.exists()
    follow_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert "eth_price_never_set" in follow_meta




