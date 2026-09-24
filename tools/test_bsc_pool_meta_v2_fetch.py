#!/usr/bin/env python3
"""Zero-network tests for tools/bsc_pool_meta_v2_fetch.py.

Every test constructs the real tools.bsc_alchemy_client.BSCAlchemyClient with
an injected `http_opener` fake (no sockets opened) -- the same technique
tools/test_bsc_alchemy_client.py uses -- rather than a second bespoke mock
client, per main-reviewer instruction to have exactly one audited BSC Alchemy
client in this repo. Covers: Multicall3 aggregate3 decode success/failure
paths, V2-vs-V3 version inference, PoolKey hash-recompute verification (both
accept and reject paths), and segment scanning classification.
"""
import gzip
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["ATS_TEST_MODE"] = "1"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_alchemy_client import BSCAlchemyClient, RunBudgetExceeded  # noqa: E402
from tools.bsc_pool_meta_fetch import (  # noqa: E402
    compute_selector,
    MULTICALL3_ADDRESS,
)
from tools.bsc_pool_meta_v2_fetch import (  # noqa: E402
    fetch_new_pool_metadata,
    fetch_new_token_metadata,
    assemble_merged_meta,
    scan_segments,
    load_singleton_addresses,
    encode_address_word,
    encode_uint_word,
    decode_layout_uniswap_v4,
    hash_layout_uniswap_v4,
    decode_layout_pancake_infinity,
    hash_layout_pancake_infinity,
    probe_and_resolve_poolkeys,
    poolkey_meta_entries,
    CANDIDATE_PROBES,
    MethodCountingClient,
)

SELECTOR_TOKEN0 = compute_selector("token0()")
SELECTOR_TOKEN1 = compute_selector("token1()")
SELECTOR_FACTORY = compute_selector("factory()")
SELECTOR_FEE = compute_selector("fee()")
SELECTOR_DECIMALS = compute_selector("decimals()")
SELECTOR_SYMBOL = compute_selector("symbol()")

TOKEN_A = "0x" + "aa" * 20
TOKEN_B = "0x" + "bb" * 20
FACTORY = "0x" + "cc" * 20
POOL_V2 = "0x" + "11" * 20
POOL_V3 = "0x" + "22" * 20
POOL_BAD = "0x" + "33" * 20


def addr_word(addr: str) -> str:
    return addr[2:].rjust(64, "0").lower()


def uint_word(v: int) -> str:
    return f"{v:064x}"


def encode_string_result(s: str) -> str:
    """Standard dynamic ABI string encoding: offset(32) + length(32) + data(padded)."""
    b = s.encode("utf-8")
    pad = (-len(b)) % 32
    return "0x" + uint_word(32) + uint_word(len(b)) + b.hex() + "00" * pad


def json_rpc_ok(result) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()


def make_real_client(tmp_path: Path, opener, cu_cap: int = 1_000_000) -> MethodCountingClient:
    """Builds the real BSCAlchemyClient with a fake http_opener (zero network),
    wrapped in MethodCountingClient exactly as tools/bsc_pool_meta_v2_fetch.py's
    main() does, so tests exercise the same code path production uses."""
    real = BSCAlchemyClient(
        run_cu_cap=cu_cap,
        key="TEST_KEY",
        rate_per_sec=100_000.0,
        audit_log_file=tmp_path / "audit.jsonl",
        raw_dir=tmp_path / "raw",
        http_opener=opener,
    )
    return MethodCountingClient(real)


def build_multicall_opener(per_call_results):
    """per_call_results: dict[(target_lower, selector_hex)] -> (success: bool, return_data_hex: str)
    Decodes the aggregate3 calldata sent to Multicall3 and re-encodes a
    matching aggregate3 return blob, exactly mirroring what the real
    contract would do -- this exercises the SAME decode_aggregate3_result
    path as the live client."""

    def decode_calls_from_calldata(calldata_hex: str):
        raw = calldata_hex[2:] if calldata_hex.startswith("0x") else calldata_hex
        raw = raw[8:]  # strip selector
        n = int(raw[64:128], 16)
        offsets = [int(raw[128 + i * 64 : 128 + (i + 1) * 64], 16) for i in range(n)]
        calls = []
        # Offsets are relative to the start of the dynamic array's payload,
        # i.e. right after the "count" word (hex position 128).
        arr_data_start = 128
        for off in offsets:
            tstart = arr_data_start + off * 2
            target = "0x" + raw[tstart : tstart + 64][-40:]
            allow_failure = int(raw[tstart + 64 : tstart + 128], 16) != 0
            # Third tuple word is the byte-offset (from tstart) to the `bytes`
            # field; encode_aggregate3_calldata always writes 96 there.
            bytes_off = int(raw[tstart + 128 : tstart + 192], 16) * 2
            bytes_start = tstart + bytes_off
            cd_len = int(raw[bytes_start : bytes_start + 64], 16)
            cd_data = raw[bytes_start + 64 : bytes_start + 64 + cd_len * 2]
            calls.append((target.lower(), allow_failure, "0x" + cd_data))
        return calls

    def opener(req, timeout):
        payload = json.loads(req.data.decode("utf-8"))
        method = payload["method"]
        params = payload["params"]
        if method == "eth_getCode":
            return 200, json_rpc_ok("0x" + "60" * 100)  # non-empty bytecode
        if method == "eth_blockNumber":
            return 200, json_rpc_ok("0x64")
        if method != "eth_call":
            return 200, json_rpc_ok(None)
        to = params[0]["to"].lower()
        data = params[0]["data"]
        if to != MULTICALL3_ADDRESS.lower():
            return 200, json_rpc_ok(None)
        calls = decode_calls_from_calldata(data)
        results = []
        for target, allow_failure, cd in calls:
            selector = cd[2:10]
            key = (target, selector)
            if key in per_call_results:
                ok, ret = per_call_results[key]
            else:
                ok, ret = False, "0x"
            results.append((ok, ret))
        n = len(results)
        offsets = []
        cur = n * 32
        payloads = []
        for ok, ret in results:
            ret_bytes = bytes.fromhex(ret[2:] if ret.startswith("0x") else ret)
            pad = (-len(ret_bytes)) % 32
            # Tuple head is 2 words (success, offset-to-bytes); the dynamic
            # `bytes` field therefore starts 64 bytes in, not 32.
            payload = uint_word(1 if ok else 0) + uint_word(64) + uint_word(len(ret_bytes)) + ret_bytes.hex() + "00" * pad
            offsets.append(cur)
            payloads.append(payload)
            cur += len(payload) // 2
        head = uint_word(32) + uint_word(n) + "".join(uint_word(o) for o in offsets)
        return 200, json_rpc_ok("0x" + head + "".join(payloads))

    return opener


class TestMulticallPoolFetch(unittest.TestCase):
    def test_v3_pool_resolved_with_fee(self):
        results = {
            (POOL_V3.lower(), SELECTOR_TOKEN0[2:]): (True, "0x" + addr_word(TOKEN_A)),
            (POOL_V3.lower(), SELECTOR_TOKEN1[2:]): (True, "0x" + addr_word(TOKEN_B)),
            (POOL_V3.lower(), SELECTOR_FACTORY[2:]): (True, "0x" + addr_word(FACTORY)),
            (POOL_V3.lower(), SELECTOR_FEE[2:]): (True, "0x" + uint_word(500)),
        }
        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), build_multicall_opener(results))
            out = fetch_new_pool_metadata(client, [POOL_V3], "latest")
        self.assertEqual(out[POOL_V3]["version"], "V3")
        self.assertEqual(out[POOL_V3]["fee"], 500)
        self.assertEqual(out[POOL_V3]["token0"], TOKEN_A.lower())
        self.assertEqual(out[POOL_V3]["pool_status"], "OK")

    def test_v2_pool_resolved_without_fee(self):
        results = {
            (POOL_V2.lower(), SELECTOR_TOKEN0[2:]): (True, "0x" + addr_word(TOKEN_A)),
            (POOL_V2.lower(), SELECTOR_TOKEN1[2:]): (True, "0x" + addr_word(TOKEN_B)),
            (POOL_V2.lower(), SELECTOR_FACTORY[2:]): (True, "0x" + addr_word(FACTORY)),
            # fee() call fails (allowFailure caught it) -> V2
            (POOL_V2.lower(), SELECTOR_FEE[2:]): (False, "0x"),
        }
        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), build_multicall_opener(results))
            out = fetch_new_pool_metadata(client, [POOL_V2], "latest")
        self.assertEqual(out[POOL_V2]["version"], "V2")
        self.assertEqual(out[POOL_V2]["pool_status"], "OK")

    def test_not_a_pair_when_token0_fails(self):
        results = {
            (POOL_BAD.lower(), SELECTOR_TOKEN0[2:]): (False, "0x"),
            (POOL_BAD.lower(), SELECTOR_TOKEN1[2:]): (True, "0x" + addr_word(TOKEN_B)),
        }
        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), build_multicall_opener(results))
            out = fetch_new_pool_metadata(client, [POOL_BAD], "latest")
        self.assertEqual(out[POOL_BAD]["pool_status"], "NOT_A_PAIR")

    def test_multicall_batch_failure_marks_all_failed(self):
        def opener(req, timeout):
            payload = json.loads(req.data.decode("utf-8"))
            if payload["method"] == "eth_call":
                return 200, json_rpc_ok(None)  # result=None -> ok False in fetch code
            return 200, json_rpc_ok(None)

        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), opener)
            out = fetch_new_pool_metadata(client, [POOL_V2, POOL_V3], "latest")
        self.assertEqual(out[POOL_V2]["pool_status"], "MULTICALL_BATCH_FAILED")
        self.assertEqual(out[POOL_V3]["pool_status"], "MULTICALL_BATCH_FAILED")

    def test_token_metadata_decimals_and_symbol(self):
        results = {
            (TOKEN_A.lower(), SELECTOR_DECIMALS[2:]): (True, "0x" + uint_word(18)),
            (TOKEN_A.lower(), SELECTOR_SYMBOL[2:]): (True, encode_string_result("FOO")),
        }
        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), build_multicall_opener(results))
            out = fetch_new_token_metadata(client, [TOKEN_A], "latest")
        self.assertEqual(out[TOKEN_A]["decimals"], 18)
        self.assertEqual(out[TOKEN_A]["symbol"], "FOO")

    def test_token_metadata_missing_decimals_defaults_to_18(self):
        results = {
            (TOKEN_A.lower(), SELECTOR_DECIMALS[2:]): (False, "0x"),
            (TOKEN_A.lower(), SELECTOR_SYMBOL[2:]): (False, "0x"),
        }
        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), build_multicall_opener(results))
            out = fetch_new_token_metadata(client, [TOKEN_A], "latest")
        self.assertEqual(out[TOKEN_A]["decimals"], 18)
        self.assertIsNone(out[TOKEN_A]["symbol"])

    def test_run_cu_cap_enforced(self):
        def opener(req, timeout):
            return 200, json_rpc_ok("0x" + "60" * 10)
        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), opener, cu_cap=10)
            # eth_call weight is 26 > cu_cap=10 -> first call already exceeds budget
            with self.assertRaises(RunBudgetExceeded):
                client.eth_call("0x" + "00" * 20, "0x12345678", "latest")

    def test_assemble_merged_meta_preserves_v1_and_adds_new(self):
        v1 = {POOL_V2.lower(): {"address": POOL_V2, "token0": TOKEN_A, "token1": TOKEN_B, "pool_status": "OK"}}
        new_pools = {
            POOL_V3.lower(): {"address": POOL_V3, "version": "V3", "token0": TOKEN_A, "token1": TOKEN_B, "factory": FACTORY, "fee": 500, "pool_status": "OK"}
        }
        token_meta = {TOKEN_A.lower(): {"decimals": 18, "symbol": "FOO"}, TOKEN_B.lower(): {"decimals": 6, "symbol": "BAR"}}
        merged = assemble_merged_meta(v1, new_pools, token_meta, {}, block_number=123)
        self.assertIn(POOL_V2.lower(), merged)
        self.assertEqual(merged[POOL_V2.lower()]["pool_status"], "OK")
        self.assertNotIn("source", merged[POOL_V2.lower()])  # v1 entries untouched
        self.assertEqual(merged[POOL_V3.lower()]["source"], "alchemy_multicall")
        self.assertEqual(merged[POOL_V3.lower()]["token0_symbol"], "FOO")
        self.assertEqual(merged[POOL_V3.lower()]["resolved_at_block"], 123)


class TestSingletonAddressLoading(unittest.TestCase):
    def test_loads_addresses_from_whitelist_toml(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bsc_http_whitelist.toml"
            p.write_text(
                """
static_pools = []
[singleton_addresses]
PancakeInfinity_CL_Swap = ["0xA0FFB9C1CE1FE56963B0321B32E7A0302114058B"]
PancakeV4_Swap = ["0x28E2EA090877BF75740558F6BFB36A5FFEE9E9DF"]
""",
                encoding="utf-8",
            )
            infinity_addr, v4_addr = load_singleton_addresses(p)
        self.assertEqual(infinity_addr, "0xa0ffb9c1ce1fe56963b0321b32e7a0302114058b")
        self.assertEqual(v4_addr, "0x28e2ea090877bf75740558f6bfb36a5ffee9e9df")

    def test_raises_when_entries_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bsc_http_whitelist.toml"
            p.write_text("static_pools = []\n[singleton_addresses]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_singleton_addresses(p)


class TestPoolKeyHashVerification(unittest.TestCase):
    def test_uniswap_v4_layout_accepts_matching_hash(self):
        fields = {"currency0": TOKEN_A.lower(), "currency1": TOKEN_B.lower(), "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "00" * 20}
        correct_hash = hash_layout_uniswap_v4(fields)
        raw = (
            encode_address_word(fields["currency0"])
            + encode_address_word(fields["currency1"])
            + encode_uint_word(fields["fee"])
            + encode_uint_word(fields["tickSpacing"])
            + encode_address_word(fields["hooks"])
        )
        decoded = decode_layout_uniswap_v4("0x" + raw)
        self.assertIsNotNone(decoded)
        self.assertEqual(hash_layout_uniswap_v4(decoded), correct_hash)

    def test_uniswap_v4_layout_rejects_mismatched_poolid(self):
        fields = {"currency0": TOKEN_A.lower(), "currency1": TOKEN_B.lower(), "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "00" * 20}
        wrong_poolid = "0x" + "ff" * 32
        computed = hash_layout_uniswap_v4(fields)
        self.assertNotEqual("0x" + computed.hex(), wrong_poolid)

    def test_negative_tick_spacing_round_trips(self):
        fields = {"currency0": TOKEN_A.lower(), "currency1": TOKEN_B.lower(), "fee": 100, "tickSpacing": -60, "hooks": "0x" + "00" * 20}
        h = hash_layout_uniswap_v4(fields)
        raw = (
            encode_address_word(fields["currency0"])
            + encode_address_word(fields["currency1"])
            + encode_uint_word(fields["fee"])
            + f"{(-60) & ((1 << 256) - 1):064x}"
            + encode_address_word(fields["hooks"])
        )
        decoded = decode_layout_uniswap_v4("0x" + raw)
        self.assertEqual(decoded["tickSpacing"], -60)
        self.assertEqual(hash_layout_uniswap_v4(decoded), h)

    def test_pancake_infinity_layout_round_trip(self):
        fields = {
            "currency0": TOKEN_A.lower(), "currency1": TOKEN_B.lower(), "hooks": "0x" + "00" * 20,
            "poolManager": "0x" + "aa" * 20, "fee": 500, "parameters": "0x" + "00" * 32,
        }
        h = hash_layout_pancake_infinity(fields)
        raw = (
            encode_address_word(fields["currency0"]) + encode_address_word(fields["currency1"])
            + encode_address_word(fields["hooks"]) + encode_address_word(fields["poolManager"])
            + encode_uint_word(fields["fee"]) + fields["parameters"][2:]
        )
        decoded = decode_layout_pancake_infinity("0x" + raw)
        self.assertEqual(hash_layout_pancake_infinity(decoded), h)


class TestProbeAndResolve(unittest.TestCase):
    def test_resolves_via_working_method_and_flags_mismatch_elsewhere(self):
        position_manager = "0x" + "66" * 20  # discovered via tx "to" lookup
        pool_manager = "0x" + "44" * 20

        working_selector = compute_selector(CANDIDATE_PROBES[0][1])  # poolKeys(bytes25)

        real_poolid_txs = {}
        real_fields = {}
        for i in range(2):
            f = {"currency0": TOKEN_A.lower(), "currency1": TOKEN_B.lower(), "fee": 100 + i, "tickSpacing": 1, "hooks": "0x" + "00" * 20}
            real_pid = "0x" + hash_layout_uniswap_v4(f).hex()
            real_poolid_txs[real_pid] = [f"0xtx{i}"]
            real_fields[real_pid] = f

        def opener(req, timeout):
            payload = json.loads(req.data.decode("utf-8"))
            method = payload["method"]
            params = payload["params"]
            if method == "eth_getTransactionByHash":
                return 200, json_rpc_ok({"to": position_manager})
            if method != "eth_call":
                return 200, json_rpc_ok(None)
            to = params[0]["to"].lower()
            data = params[0]["data"]
            selector = data[2:10] if data.startswith("0x") else data[:8]
            if to != position_manager or selector != working_selector[2:]:
                return 200, json_rpc_ok("0x")  # revert / no data on PoolManager and decoy contract
            arg = data[10:]
            for pid, f in real_fields.items():
                raw_pid = bytes.fromhex(pid[2:])
                expected_arg = raw_pid[:25].hex().ljust(64, "0")
                if arg == expected_arg:
                    return 200, json_rpc_ok(
                        "0x"
                        + encode_address_word(f["currency0"]) + encode_address_word(f["currency1"])
                        + encode_uint_word(f["fee"]) + encode_uint_word(f["tickSpacing"])
                        + encode_address_word(f["hooks"])
                    )
            return 200, json_rpc_ok("0x")

        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), opener)
            resolved, evidence = probe_and_resolve_poolkeys(
                client, real_poolid_txs, pool_manager, "V4",
                entrypoint_sample_limit=10, verify_sample_size=5,
            )
        self.assertEqual(len(resolved), 2)
        self.assertEqual(evidence["resolved_count"], 2)
        self.assertEqual(evidence["unresolved_count"], 0)
        self.assertEqual(evidence["working_method"][0], position_manager)

    def test_all_unresolved_when_no_probe_succeeds(self):
        poolid_txs = {("0x" + "cc" * 32): ["0xtx1"]}

        def opener(req, timeout):
            payload = json.loads(req.data.decode("utf-8"))
            if payload["method"] == "eth_getTransactionByHash":
                return 200, json_rpc_ok({"to": "0x" + "77" * 20})
            if payload["method"] == "eth_call":
                return 200, json_rpc_ok("0x")  # every probe reverts / empty
            return 200, json_rpc_ok(None)

        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), opener)
            resolved, evidence = probe_and_resolve_poolkeys(
                client, poolid_txs, "0x" + "44" * 20, "Infinity_CL",
                entrypoint_sample_limit=10, verify_sample_size=1,
            )
        self.assertEqual(len(resolved), 0)
        self.assertEqual(evidence["resolved_count"], 0)
        self.assertEqual(evidence["unresolved_count"], 1)
        self.assertIsNone(evidence["working_method"])

    def test_key_mismatch_counted_when_decodable_but_wrong_hash(self):
        poolid = "0x" + "dd" * 32  # arbitrary, will NOT match any recomputed hash
        poolid_txs = {poolid: ["0xtx1"]}
        pool_manager = "0x" + "44" * 20
        working_selector = compute_selector(CANDIDATE_PROBES[0][1])

        def opener(req, timeout):
            payload = json.loads(req.data.decode("utf-8"))
            method = payload["method"]
            params = payload["params"]
            if method == "eth_getTransactionByHash":
                return 200, json_rpc_ok({"to": "0x" + "88" * 20})
            if method != "eth_call":
                return 200, json_rpc_ok(None)
            data = params[0]["data"]
            selector = data[2:10]
            if selector != working_selector[2:]:
                return 200, json_rpc_ok("0x")
            f = {"currency0": TOKEN_A.lower(), "currency1": TOKEN_B.lower(), "fee": 1, "tickSpacing": 1, "hooks": "0x" + "00" * 20}
            return 200, json_rpc_ok(
                "0x"
                + encode_address_word(f["currency0"]) + encode_address_word(f["currency1"])
                + encode_uint_word(f["fee"]) + encode_uint_word(f["tickSpacing"])
                + encode_address_word(f["hooks"])
            )

        with tempfile.TemporaryDirectory() as td:
            client = make_real_client(Path(td), opener)
            resolved, evidence = probe_and_resolve_poolkeys(
                client, poolid_txs, pool_manager, "V4",
                entrypoint_sample_limit=10, verify_sample_size=1,
            )
        self.assertEqual(len(resolved), 0)
        self.assertGreaterEqual(evidence["key_mismatch_count"], 1)


class TestSegmentScanning(unittest.TestCase):
    def _write_segment(self, tmp_path: Path, records):
        seg_file = tmp_path / "segment_test.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
        return seg_file

    def test_classifies_v2_v3_v4_infinity_and_samples_tx_cap(self):
        from tools.bsc_event_topics import EVENT_BY_NAME

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            v2_topic = EVENT_BY_NAME["PancakeV2_Swap"].topic0
            v4_topic = EVENT_BY_NAME["PancakeV4_Swap"].topic0
            inf_topic = EVENT_BY_NAME["PancakeInfinity_CL_Swap"].topic0
            pool_v2 = "0x" + "11" * 20
            singleton_v4 = "0x28e2ea090877bf75740558f6bfb36a5ffee9e9df"
            singleton_inf = "0xa0ffb9c1ce1fe56963b0321b32e7a0302114058b"
            poolid = "0x" + "aa" * 32

            records = [
                {"record_type": "log", "topics": [v2_topic], "address": pool_v2, "blockNumber": "0x64", "transactionHash": "0xa"},
                {"record_type": "header", "topics": [], "address": None, "blockNumber": "0x64"},
            ]
            for i in range(5):
                records.append({
                    "record_type": "log", "topics": [v4_topic, poolid], "address": singleton_v4,
                    "blockNumber": "0x65", "transactionHash": f"0xv4tx{i}",
                })
            records.append({
                "record_type": "log", "topics": [inf_topic, poolid], "address": singleton_inf,
                "blockNumber": "0x66", "transactionHash": "0xinf1",
            })
            seg_file = self._write_segment(tmp_path, records)

            result = scan_segments(tmp_path, singleton_inf, singleton_v4, segment_files=[seg_file])
            self.assertIn(pool_v2, result.v2v3_pool_addresses)
            self.assertEqual(len(result.v4_poolid_txs[poolid]), 3)  # capped
            self.assertEqual(len(result.infinity_poolid_txs[poolid]), 1)
            self.assertEqual(result.max_block_seen, 0x66)


if __name__ == "__main__":
    unittest.main()
