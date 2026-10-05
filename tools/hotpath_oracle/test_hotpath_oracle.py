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
from pathlib import Path
from typing import Any, Dict, List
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


