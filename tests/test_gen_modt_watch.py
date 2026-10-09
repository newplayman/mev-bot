"""Offline behavior tests; all generated records stay in external test_runs."""
import fcntl
import json
import pathlib
import tempfile
import unittest
from unittest import mock
from Crypto.Hash import keccak

from tools.onchain_research import gen_modt_watch as watch


TEST_ROOT = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/test_runs")
ENDPOINT = "https://ethereum-rpc.publicnode.com"
ADDR = "0x0000000000000000000000000000000000000001"


def fresh_dir():
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    return pathlib.Path(tempfile.mkdtemp(prefix="offline-", dir=TEST_ROOT))


class FakeClient:
    data = {}

    def __init__(self, endpoint, chain, raw, pacer):
        self.chain = chain

    def check_chain(self):
        return self.chain

    def get_code(self, address):
        return "0x60006000"

    def call(self, address, selector):
        if selector in self.data and isinstance(self.data[selector], Exception):
            raise self.data[selector]
        return self.data[selector]

    def aggregate_views(self, address, selectors):
        return [(True, self.call(address, selector)) for selector in selectors]


def word(value):
    if isinstance(value, str) and value.startswith("0x"):
        return value
    return "0x" + f"{value:064x}"


def fake_data(challenged=False, primary=True, primary_price=1000, backup_price=1000):
    threshold = 5_000_000_000_000_000
    deviation_raw = abs(primary_price - backup_price) * 10**18 // backup_price if backup_price else 0
    return {
        watch.VIEWS["isChallenged"]: word(int(challenged)),
        watch.VIEWS["isPrimary"]: word(int(primary)),
        watch.VIEWS["isDeviant"]: word(int(backup_price > 0 and abs(primary_price - backup_price) * 10**18 // backup_price > threshold)),
        watch.VIEWS["primaryOracle"]: word(2),
        watch.VIEWS["primaryPrice"]: word(primary_price),
        watch.VIEWS["backupOracle"]: word(3),
        watch.VIEWS["backupPrice"]: word(backup_price),
        watch.VIEWS["getDeviation"]: word(deviation_raw),
        watch.VIEWS["deviationThreshold"]: word(threshold),
        watch.VIEWS["challengeExpiresAt"]: word(0),
        watch.VIEWS["challengeTimelockDuration"]: word(57_600),
        watch.VIEWS["healingExpiresAt"]: word(0),
        watch.VIEWS["healingTimelockDuration"]: word(86_400),
    }


def one_manifest():
    return {"chains": [{"chain_id": 1, "endpoint": ENDPOINT}], "oracles": [{
        "chain_id": 1, "chain": "Ethereum", "address": ADDR,
        "markets": ["0xmarket"], "borrow_usd": 10.0, "snapshot_utc": "2026-10-09T08:32:14Z",
    }]}


class GenModtWatchTests(unittest.TestCase):
    def test_formula_boundary_and_zero_backup(self):
        self.assertEqual(watch.deviation(1003, 1000), watch.Decimal("0.003"))
        self.assertEqual(watch.deviation(1004, 1000), watch.Decimal("0.004"))
        self.assertEqual(watch.deviation(1004, 1000, "average"), watch.Decimal(4) / watch.Decimal(1002))
        self.assertEqual(watch.deviation_from_contract(3_000_000_000_000_000), watch.Decimal("0.003"))
        self.assertIsNone(watch.deviation(1, 0))
        self.assertEqual(watch.deviation(0, 0), watch.Decimal(0))
        self.assertNotIn("deviation_at_or_above_70pct_of_onchain_threshold", watch.evaluate_alert(
            {"values": {"deviationThreshold": 10**16}, "deviation": "0.006999"}, None))
        self.assertIn("deviation_at_or_above_70pct_of_onchain_threshold", watch.evaluate_alert(
            {"values": {"deviationThreshold": 10**16}, "deviation": "0.007"}, None))
        self.assertNotIn("deviation_at_or_above_70pct_of_onchain_threshold", watch.evaluate_alert(
            {"values": {"deviationThreshold": 5 * 10**16}, "deviation": "0.015595"}, None))

    def test_decode_selectors_and_integer_values(self):
        signatures = {
            "isChallenged": "isChallenged()", "isPrimary": "isPrimary()",
            "isDeviant": "isDeviant()", "primaryOracle": "primaryOracle()",
            "primaryPrice": "primaryPrice()", "backupOracle": "backupOracle()",
            "backupPrice": "backupPrice()", "getDeviation": "getDeviation()",
            "deviationThreshold": "deviationThreshold()", "challengeExpiresAt": "challengeExpiresAt()",
            "challengeTimelockDuration": "challengeTimelockDuration()",
            "healingExpiresAt": "healingExpiresAt()", "healingTimelockDuration": "healingTimelockDuration()",
        }
        for name, signature in signatures.items():
            digest = keccak.new(digest_bits=256)
            digest.update(signature.encode("ascii"))
            self.assertEqual(watch.VIEWS[name], "0x" + digest.hexdigest()[:8], name)
        heal = keccak.new(digest_bits=256); heal.update(b"heal()")
        self.assertEqual("0x" + heal.hexdigest()[:8], "0x0434fe0b")
        self.assertNotIn("0x0434fe0b", watch.VIEWS.values())
        self.assertEqual(watch.decode_view("isChallenged", word(1)), True)
        self.assertEqual(watch.decode_view("primaryOracle", word(0x1234)), "0x" + "0" * 36 + "1234")
        self.assertEqual(watch.decode_view("challengeTimelockDuration", word(57_600)), 57_600)

    def test_multicall3_abi_encodes_fixed_views_and_decodes_per_view_results(self):
        selectors = [watch.VIEWS["isChallenged"], watch.VIEWS["primaryPrice"]]
        calldata = watch.encode_aggregate3(ADDR, selectors)
        self.assertTrue(calldata.startswith(watch.MULTICALL3_AGGREGATE_SELECTOR))
        # aggregate3 returns an offset to a dynamic array of (bool,bytes) tuples.
        def dynamic_result(values):
            chunks = []
            for value in values:
                raw = value[2:].lower()
                chunks.append(watch._abi_word(1) + watch._abi_word(64) +
                              watch._abi_word(len(raw) // 2) + raw)
            offsets, cursor = [], len(values) * 32
            for chunk in chunks:
                offsets.append(watch._abi_word(cursor))
                cursor += len(chunk) // 2
            array = watch._abi_word(len(values)) + "".join(offsets) + "".join(chunks)
            return "0x" + watch._abi_word(32) + array
        decoded = watch.decode_aggregate3(dynamic_result([word(1), word(1234)]), 2)
        self.assertEqual(decoded, [(True, word(1)), (True, word(1234))])
        self.assertEqual(watch.decode_view("primaryPrice", decoded[1][1]), 1234)

    def test_global_pacer_minimum_gap(self):
        now = [0.0]
        def sleep(seconds): now[0] += seconds
        pacer = watch.GlobalPacer(clock=lambda: now[0], sleeper=sleep)
        pacer.wait(); pacer.wait(); pacer.wait()
        self.assertEqual(pacer.actual_gaps, [2.1, 2.1])

    def test_unverified_multicall_runtime_uses_cadence_budgeted_direct_fallback(self):
        root = fresh_dir()
        calls = []
        FakeClient.data = fake_data(primary_price=1000, backup_price=1000)
        result = watch.run_cycle(one_manifest(), root, watch.GlobalPacer(interval=0),
                                 FakeClient, lambda msg: (calls.append(msg) or True, None), interval_s=300,
                                 use_multicall=True)
        self.assertEqual(result["heartbeat"]["direct_fallback_chains"], [1])
        self.assertTrue(result["samples"][0]["complete"])
        self.assertEqual(result["alerts"], 0)
        self.assertEqual(calls, [])

    def test_next_poll_matches_cycle_start_schedule_and_reports_overrun(self):
        normal_root = fresh_dir()
        FakeClient.data = fake_data(primary_price=1000, backup_price=1000)
        with mock.patch.object(watch, "utc_now", side_effect=[
                "2026-10-09T10:00:00.000Z", "2026-10-09T10:00:20.000Z",
                "2026-10-09T10:00:20.010Z",
                "2026-10-09T10:01:00.000Z"]):
            normal = watch.run_cycle(one_manifest(), normal_root, watch.GlobalPacer(interval=0),
                                      FakeClient, lambda msg: (False, "unexpected"), interval_s=300)
        self.assertEqual(normal["heartbeat"]["next_poll_utc"], "2026-10-09T10:05:00.000Z")
        self.assertEqual(normal["heartbeat"]["next_poll_mode"], "cycle_start_plus_interval")

        overrun_root = fresh_dir()
        with mock.patch.object(watch, "utc_now", side_effect=[
                "2026-10-09T10:00:00.000Z", "2026-10-09T10:04:20.000Z",
                "2026-10-09T10:04:20.010Z",
                "2026-10-09T10:07:00.000Z"]):
            overrun = watch.run_cycle(one_manifest(), overrun_root, watch.GlobalPacer(interval=0),
                                       FakeClient, lambda msg: (False, "unexpected"), interval_s=300)
        self.assertEqual(overrun["heartbeat"]["next_poll_utc"], "2026-10-09T10:07:00.000Z")
        self.assertEqual(overrun["heartbeat"]["next_poll_mode"], "immediate_cycle_overrun")

    def test_initial_challenge_and_restart_baseline_survives_failed_sample(self):
        root = fresh_dir()
        alerts = []
        notify = lambda msg: (alerts.append(msg) or True, None)
        FakeClient.data = fake_data(challenged=True, primary_price=1004, backup_price=1000)
        first = watch.run_cycle(one_manifest(), root, watch.GlobalPacer(interval=0), FakeClient, notify)
        self.assertEqual(first["alerts"], 1)
        self.assertIn("[ALERT] MODT", alerts[0])
        self.assertIn("[ESCALATE]", alerts[0])
        self.assertIn("threshold=0.005", alerts[0])
        self.assertIn("isDeviant=False", alerts[0])
        state_file = root / "state.json"
        baseline_before = json.loads(state_file.read_text())["1:" + ADDR.lower()]

        FakeClient.data = fake_data(challenged=False, primary_price=1000, backup_price=1000)
        second = watch.run_cycle(one_manifest(), root, watch.GlobalPacer(interval=0), FakeClient, notify)
        self.assertEqual(second["alerts"], 1)
        self.assertIn("challenge_state_change", json.loads((root / "samples.jsonl").read_text().splitlines()[-1])["alert_reasons"])
        baseline_good = json.loads(state_file.read_text())["1:" + ADDR.lower()]

        FakeClient.data = fake_data(challenged=False)
        FakeClient.data[watch.VIEWS["isChallenged"]] = RuntimeError("temporary RPC failure")
        watch.run_cycle(one_manifest(), root, watch.GlobalPacer(interval=0), FakeClient, notify)
        baseline_after = json.loads(state_file.read_text())["1:" + ADDR.lower()]
        self.assertEqual(baseline_after["is_challenged"], baseline_good["is_challenged"])
        sample = json.loads((root / "samples.jsonl").read_text().splitlines()[-1])
        self.assertIsNone(sample["values"].get("isChallenged"))
        self.assertIn("isChallenged", sample["errors"])

    def test_rpc_error_retry_paces_and_logs_raw_response(self):
        root = fresh_dir()
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"jsonrpc":"2.0","id":2,"result":"0x1"}'
        calls = [0]
        def opener(req, timeout):
            calls[0] += 1
            if calls[0] == 1:
                raise __import__("urllib.error").error.HTTPError(req.full_url, 429, "rate", {"Retry-After": "0"}, None)
            return Response()
        pacer = watch.GlobalPacer(interval=0)
        client = watch.RpcClient(ENDPOINT, 1, root / "raw.jsonl", pacer, opener=opener)
        with mock.patch.object(watch.time, "sleep"):
            self.assertEqual(client.request("eth_chainId", []), "0x1")
        self.assertEqual(calls[0], 2)
        rows = [json.loads(x) for x in (root / "raw.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["http_status"], 429)
        with self.assertRaises(ValueError):
            client.request("eth_sendRawTransaction", [])
        with self.assertRaises(ValueError):
            client.call(ADDR, "0xdeadbeef")
        with self.assertRaises(ValueError):
            client.get_code("0x0000000000000000000000000000000000000001")

    def test_os_lock_rejects_reentry(self):
        root = fresh_dir()
        first = (root / "lock").open("a+")
        second = (root / "lock").open("a+")
        fcntl.flock(first.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaises(BlockingIOError):
            fcntl.flock(second.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(first.fileno(), fcntl.LOCK_UN)
        first.close(); second.close()


if __name__ == "__main__":
    unittest.main()
