from __future__ import annotations
import copy
import datetime
import hashlib
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import arb_runtime_adapter as runtime
import frozen_bridge as bridge
import test_t518_native_loader_authority as native_fixtures
from eth_utils import keccak, to_checksum_address

CANDIDATE = Path(__file__).resolve().parents[2]
TEST_ARTIFACTS = CANDIDATE / "test-artifacts"
BRIDGE_FIXTURES = CANDIDATE / "fixtures" / "bridge"
SYNTHETIC_CUMULATIVE = 70_810_646_466_000
SYNTHETIC_DAY_FEE = 665_544_816_000


def write_exclusive(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def fixture_items() -> list[dict]:
    outputs = json.loads((BRIDGE_FIXTURES / "bridge_verified_output.json").read_bytes())
    journals = [json.loads(line) for line in (BRIDGE_FIXTURES / "nodestate-would-send-journal.jsonl").read_bytes().splitlines() if line]
    events = [json.loads(line) for line in (BRIDGE_FIXTURES / "nodestate-events-would-send-selected.jsonl").read_bytes().splitlines() if line]
    by_id = {row["event_id"]: row for row in journals}
    by_block = {row["event"]["block"]: row for row in events}
    return [{"bridge_output": output, "journal_record": by_id[output["event_id"]],
             "event_record": by_block[output["block"]]} for output in outputs]


def synthetic_bound_record(template: dict, *, block: int, now_epoch: int, min_profit: int = 50_000_000_000_000) -> dict:
    """Build a fresh test-only sender-compatible BOUND record through the frozen bridge."""
    source_event = copy.deepcopy(template["event_record"]["event"])
    route = copy.deepcopy(template["bridge_output"]["route"])
    # Keep historical V2 records byte-frozen above. This separate coordinator
    # fixture is explicitly synthetic and normalizes every leg to keyless V3.
    for leg in route:
        leg["venue"] = 3
        leg["venue_str"] = "V3"
        leg["pool_key"] = "0x"
        leg["sqrt_price_limit_x96"] = (bridge.MIN_SQRT_RATIO if leg["zero_for_one"]
                                        else bridge.MAX_SQRT_RATIO)
        leg["fee_pips"] = 0
    discovery = source_event["discovery"]
    exec_sim = source_event["exec_sim"]
    event_id = f"T545-SYNTHETIC-{block}"
    amount = int(discovery["amount_in_wei"])
    deadline = now_epoch + 59
    source_event["block"] = block
    source_event["head_ts_s"] = now_epoch - 1
    source_event["discovery"]["legs"] = [
        {"venue": "V3", "pool": leg["pool"], "pool_key_hex": "0x",
         "token_in": leg["token_in"], "token_out": leg["token_out"],
         "zero_for_one": leg["zero_for_one"],
         "sqrt_price_limit_x96": leg["sqrt_price_limit_x96"],
         "min_out_wei": str(leg["min_out_wei"]), "fee_pips": 0}
        for leg in route]
    source_event["exec_sim"]["gas_cost_wei"] = min_profit - 10_000_000_000_000
    source_event["exec_sim"]["safety_margin_wei"] = 10_000_000_000_000
    source_event["exec_sim"]["max_block_number"] = block + 8
    result = bridge.build({"event_id": event_id, "block": block, "route": route,
                           "amount": str(amount), "minProfit": str(min_profit),
                           "deadline": deadline, "maxBlock": block + 8})
    if result.get("bound_status") != "BOUND" or not result.get("final_calldata_hex"):
        raise AssertionError("frozen bridge did not bind synthetic integration fixture")
    source_event["would_send"] = {"calldata_sha256": result["hash"], "calldata_bytes": result["bytes"]}
    return {"bridge_output": result,
            "journal_record": {"event_id": event_id, "calldata_sha256": result["hash"]},
            "event_record": {"event": source_event}}


class SyntheticChain:
    def __init__(self, first_block: int, second_block: int):
        self.head_number = first_block
        self.next_heads = [second_block, second_block + 14]
        self.nonce = 320
        self.balance = 10**18
        self.contract = to_checksum_address(runtime.ac.CONTRACT)
        self.owner = runtime.ac.EOA
        self.owner_word = "0x" + f"{int(self.owner, 16):064x}"
        self.code_bytes = (runtime.ac.BASE / "runtime.bin").read_bytes()
        self.blocks: dict[int, dict] = {}
        self.transactions: dict[str, dict] = {}
        self.receipts: dict[str, dict] = {}
        self.pending_transaction: dict | None = None
        self.pending_expected_hash: str | None = None
        self.requests: list[dict] = []
        self.submissions: list[dict] = []
        self.nonce_reads: list[tuple[str, int]] = []
        self.failures: list[str] = []
        self.lock = threading.Lock()

    @staticmethod
    def block_hash(number: int) -> str:
        digest = hashlib.sha256(f"T545-loopback-block-{number}".encode()).hexdigest()
        return "0x" + digest

    def block(self, number: int) -> dict:
        if number not in self.blocks:
            self.blocks[number] = {"number": hex(number), "hash": self.block_hash(number), "baseFeePerGas": "0x1"}
        return self.blocks[number]

    def handle(self, request: dict) -> object:
        method = request.get("method")
        params = request.get("params", [])
        request_id = request.get("id")
        with self.lock:
            self.requests.append({"method": method, "path": "/", "user_agent": request.get("_user_agent")})
            if method == "eth_chainId":
                return hex(runtime.CHAIN_ID)
            if method == "eth_getTransactionCount":
                self.nonce_reads.append((params[1], self.nonce))
                return hex(self.nonce)
            if method == "eth_getBalance":
                return hex(self.balance)
            if method == "eth_getBlockByNumber":
                number = self.head_number if params[0] == "latest" else int(params[0], 16)
                return self.block(number)
            if method == "eth_getCode":
                return "0x" + self.code_bytes.hex()
            if method == "eth_call":
                return self.owner_word
            if method == "eth_getTransactionReceipt":
                return self.receipts.get(params[0])
            if method == "eth_getTransactionByHash":
                return self.transactions.get(params[0])
            if method == "eth_blockNumber":
                return hex(self.head_number)
            if method == "eth_sendRawTransaction":
                raw = bytes.fromhex(params[0][2:])
                tx_hash = "0x" + keccak(raw).hex()
                if (self.pending_transaction is None or self.pending_expected_hash != tx_hash
                        or self.pending_transaction.get("nonce") != self.nonce):
                    raise AssertionError("synthetic submit did not match in-memory signer transaction")
                intent_tx = self.pending_transaction
                receipt_number = self.head_number
                receipt_block = self.block(receipt_number)
                fee = 21_000
                plan = runtime.ac.decode_arb_calldata(intent_tx["data"])
                profit = plan.min_profit + fee + 1
                topic = "0x" + keccak(text="ArbExecutedN(uint256,uint256,uint256)").hex()
                event_data = "0x" + "".join(f"{value:064x}" for value in (len(plan.legs), plan.amount_in, profit))
                tx = {"hash": tx_hash, "blockHash": receipt_block["hash"], "from": self.owner,
                      "to": intent_tx["to"], "nonce": hex(intent_tx["nonce"]), "value": hex(intent_tx["value"]),
                      "chainId": hex(intent_tx["chainId"]), "gas": hex(intent_tx["gas"]),
                      "maxFeePerGas": hex(intent_tx["maxFeePerGas"]),
                      "maxPriorityFeePerGas": hex(intent_tx["maxPriorityFeePerGas"]),
                      "input": intent_tx["data"]}
                receipt = {"transactionHash": tx_hash, "blockHash": receipt_block["hash"],
                           "blockNumber": hex(receipt_number), "status": "0x1", "gasUsed": hex(21_000),
                           "effectiveGasPrice": "0x1",
                           "logs": [{"address": self.contract, "topics": [topic], "data": event_data}]}
                self.transactions[tx_hash] = tx
                self.receipts[tx_hash] = receipt
                self.nonce += 1
                self.balance -= fee
                self.submissions.append({"nonce": intent_tx["nonce"], "tx_hash": tx_hash,
                                         "route": "loopback-mapped-official"})
                self.pending_transaction = None
                self.pending_expected_hash = None
                if self.next_heads:
                    self.head_number = self.next_heads.pop(0)
                return tx_hash
        raise AssertionError(f"unexpected synthetic RPC method: {method}")


class SyntheticRPCServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: SyntheticChain):
        self.state = state
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                request["_user_agent"] = self.headers.get("User-Agent")
                try:
                    result = owner.state.handle(request)
                    response = {"jsonrpc": "2.0", "id": request.get("id"), "result": result}
                except Exception as exc:
                    owner.state.failures.append(type(exc).__name__)
                    response = {"jsonrpc": "2.0", "id": request.get("id"),
                                "error": {"code": -32000, "message": type(exc).__name__}}
                payload = json.dumps(response, separators=(",", ":")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, fmt, *args):
                return
        super().__init__(("127.0.0.1", 0), Handler)


class SyntheticSigningStub:
    def __init__(self, state: SyntheticChain):
        self.state = state
        self.address = runtime.ac.EOA
        self.transaction: dict | None = None
        self.raw: bytes | None = None

    def sign_transaction(self, transaction: dict) -> bytes:
        self.transaction = dict(transaction)
        nonce = transaction["nonce"]
        self.raw = b"\x7fT545-test-stub" + nonce.to_bytes(8, "big")
        self.state.pending_transaction = self.transaction
        self.state.pending_expected_hash = "0x" + keccak(self.raw).hex()
        return self.raw


class T545SerialSharedSenderTests(unittest.TestCase):
    def test_two_closed_serial_sends_share_native_sha_anchor_and_advance_extension_nonce(self):
        records = fixture_items()
        synthetic_now = int(time.time())
        synthetic_mono_ns = 5_000_000_000
        first_block = int(records[0]["bridge_output"]["block"])
        second_block = first_block + 20
        bound_records = [synthetic_bound_record(records[0], block=first_block, now_epoch=synthetic_now),
                         synthetic_bound_record(records[0], block=second_block, now_epoch=synthetic_now)]
        chain = SyntheticChain(first_block, second_block)
        server = SyntheticRPCServer(chain)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        folder = Path(__import__("tempfile").mkdtemp(prefix="t545-two-send-", dir=str(TEST_ARTIFACTS)))
        extension_path = folder / "arb-extension.jsonl"
        lock_path = folder / "synthetic-wallet.lock"
        write_exclusive(lock_path, b"synthetic lock file; not a production lock\n")
        with native_fixtures.offline_mapping():
            _, native, attempts = native_fixtures.load_adapter_state()
            native_raw_before = native_fixtures.LEDGER.read_bytes()
            attempt_raw = (CANDIDATE / "fixtures" / "synthetic" / "attempt-history-empty.json").read_bytes()
            attempt_sha = hashlib.sha256(attempt_raw).hexdigest()
            approval = {"allow_schema_create": True, "allow_arb_events": True,
                        "source_native_ledger_sha256": native.source_sha256,
                        "source_attempt_history_sha256": attempt_sha}
            approval_sha = runtime.sha256(runtime.canonical_json(approval))
            bundle = SimpleNamespace(
                manifest_path=folder / "synthetic-evidence-manifest.json", manifest_sha256="1" * 64,
                candidate_sha256="2" * 64, config_sha256="3" * 64,
                documents={"arb_ledger_extension_approval": approval,
                           "user_batch_authorization": {"scope": "T566_R7_BATCH"}},
                document_hashes={"arb_ledger_extension_approval": approval_sha},
                day_cap_wei=runtime.DAY_CAP_WEI,
                rollback_cap_wei=runtime.ROLLBACK_CAP_WEI)
            config = runtime.RuntimeConfig(
                path=folder / "synthetic-config.json", config_sha256="3" * 64,
                chain_id=runtime.CHAIN_ID, contract=to_checksum_address(runtime.ac.CONTRACT),
                owner=runtime.ac.EOA, runtime_sha256=runtime.ac.RUNTIME_SHA256,
                rpc_url=f"http://127.0.0.1:{server.server_address[1]}/",
                native_ledger_path=native_fixtures.LEDGER, extension_ledger_path=extension_path,
                attempt_history_path=CANDIDATE / "fixtures" / "synthetic" / "attempt-history-empty.json",
                wallet_lock_path=lock_path, signer_path=folder / "unused-synthetic-signer-reference",
                signer_sha256="4" * 64, stop_sentinels=(folder / "absent-stop-sentinel",),
                required_weth=bridge.WETH,
                approved_v3_pools=tuple(to_checksum_address(leg["pool"]) for leg in bound_records[0]["bridge_output"]["route"]),
                pool_registry_sha256="5" * 64, final_level1_record_path=folder / "reserved-final-level1.json",
                test_only_fixture=True)
            extension = runtime.ArbExtensionLedger(extension_path)
            class TestLock: held = True
            extension.initialize(config=config, native_state=native, attempts=attempts,
                                 lock=TestLock(), bundle=bundle, test_only_fixture=True)
            rpc = runtime.JsonRpcReadOnlyAdapter(config.rpc_url, post=runtime.loopback_post)
            coordinator = runtime.ArbCoordinator(config, rpc, bundle)
            coordinator._refresh_authority = lambda now_utc, allow_fixture: None
            signers: list[SyntheticSigningStub] = []
            official_routes: list[dict] = []

            def signer_factory():
                signer = SyntheticSigningStub(chain)
                signers.append(signer)
                return signer

            def offline_official_submit(r2_sender, url, body, headers):
                if (url != r2_sender.OFFICIAL_URL or headers.get("User-Agent") != r2_sender.USER_AGENT
                        or "Authorization" in headers):
                    raise AssertionError("frozen official route or unauthenticated header changed")
                official_routes.append({"url": url, "user_agent": headers["User-Agent"],
                                        "authorization_header": False, "timeout_ms": 8000,
                                        "retry_count": 0})
                return runtime.loopback_post(config.rpc_url, body, headers)

            def make_intent(record: dict, index: int):
                proof = runtime.bind_sender_record_tightened(
                    record, observed_head=int(record["bridge_output"]["block"]),
                    now_epoch=synthetic_now, provided_original_calldata=record["bridge_output"]["final_calldata_hex"])
                plan = runtime.ac.decode_arb_calldata(proof["transformed_calldata"])
                route = [{"venue": leg.venue, "pool": leg.pool, "token_in": leg.token_in,
                          "token_out": leg.token_out} for leg in plan.legs]
                tokens = sorted({plan.token_quote, *[leg.token_in for leg in plan.legs],
                                 *[leg.token_out for leg in plan.legs]})
                gas_path = folder / f"synthetic-gas-{index}.json"
                tax_path = folder / f"synthetic-tax-{index}.json"
                gas_doc = {"measured_gas": 50_000, "l1_included": True,
                           "calldata_sha256": proof["original_sha256"],
                           "route_sha256": runtime.sha256(runtime.canonical_json(route))}
                tax_doc = {"state": "known_zero_tax", "covered_tokens": tokens}
                gas_raw = runtime.canonical_json(gas_doc) + b"\n"
                tax_raw = runtime.canonical_json(tax_doc) + b"\n"
                write_exclusive(gas_path, gas_raw)
                write_exclusive(tax_path, tax_raw)
                return runtime.RuntimeIntent(
                    chain_id=runtime.CHAIN_ID, to=to_checksum_address(proof["target"]),
                    owner=to_checksum_address(proof["owner"]), value_wei=0,
                    calldata=proof["transformed_calldata"], prepared_block=proof["block"],
                    prepared_block_hash=chain.block_hash(proof["block"]), prepared_unix_ns=time.time_ns(),
                    prepared_max_fee_per_gas_wei=500_000_000, measured_gas=50_000,
                    gas_evidence_path=gas_path, gas_evidence_sha256=hashlib.sha256(gas_raw).hexdigest(),
                    tax_evidence_path=tax_path, tax_evidence_sha256=hashlib.sha256(tax_raw).hexdigest(),
                    kind="arb", tax_state="known_zero_tax", gas_includes_l1=True,
                    bridge_binding=record, bridge_final_sha256=proof["transformed_sha256"],
                    bridge_min_profit_wei=proof["min_profit_wei"], bridge_max_block=proof["transformed_max_block"],
                    bridge_original_sha256=proof["original_sha256"], bridge_observed_head=proof["observed_head"],
                    producer_constructed_mono_ns=synthetic_mono_ns,
                    producer_boot_id="T566-TEST-BOOT", producer_clock_basis="T566_TEST:CLOCK_MONOTONIC",
                    source_record_sha256=runtime.sha256(runtime.canonical_json(record)), test_only_producer=True)

            try:
                with mock.patch.object(runtime, "official_submit_post", side_effect=offline_official_submit), \
                        mock.patch.object(runtime.time, "clock_gettime_ns", return_value=synthetic_mono_ns + 100_000_000):
                    first_intent = make_intent(bound_records[0], 1)
                    first_utc = datetime.datetime.fromtimestamp(synthetic_now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    with mock.patch.object(runtime.time, "time", return_value=synthetic_now):
                        try:
                            first_result = coordinator.send_once(
                                first_intent, now_utc=first_utc, now_epoch=synthetic_now,
                                now_unix_ns=time.time_ns(), allow_fixture=True, signer_factory=signer_factory,
                                sleeper=lambda _: None)
                        except runtime.GateFailure as exc:
                            self.fail(f"first send rejected {exc.code}; fake_service_errors={chain.failures}; "
                                      f"request_methods={[row['method'] for row in chain.requests]}; "
                                      f"official_route_calls={len(official_routes)}")
                    self.assertEqual(first_result["status"], "settled")
                    self.assertEqual(signers[0].transaction["nonce"], 320)
                    self.assertEqual(chain.submissions[0]["nonce"], 320)
                    native_after_first, extension_after_first = coordinator._ledger_state()
                    self.assertEqual(extension_after_first["next_nonce"], 321)
                    self.assertEqual(extension_after_first["cumulative_spent_wei"], SYNTHETIC_CUMULATIVE + 21_000)
                    self.assertEqual(extension_after_first["daily_spent_wei"][first_utc[:10]], SYNTHETIC_DAY_FEE + 21_000)
                    self.assertEqual(extension_after_first["rollback_by_day"]["2026-10-16"], SYNTHETIC_DAY_FEE)
                    self.assertEqual(extension_after_first["consecutive_reverts"], 0)
                    self.assertEqual(native_after_first.next_nonce, 320)
                    self.assertEqual(native_after_first.cumulative_spent_wei, SYNTHETIC_CUMULATIVE)

                    second_intent = make_intent(bound_records[1], 2)
                    second_utc = first_utc
                    with mock.patch.object(runtime.time, "time", return_value=synthetic_now):
                        second_result = coordinator.send_once(
                            second_intent, now_utc=second_utc, now_epoch=synthetic_now,
                            now_unix_ns=time.time_ns(), allow_fixture=True, signer_factory=signer_factory,
                            sleeper=lambda _: None)
                    self.assertEqual(second_result["status"], "settled")
                    self.assertEqual([signer.transaction["nonce"] for signer in signers], [320, 321])
                    self.assertEqual([row["nonce"] for row in chain.submissions], [320, 321])
                    native_after_second, extension_after_second = coordinator._ledger_state()
                    self.assertEqual(extension_after_second["next_nonce"], 322)
                    self.assertEqual(extension_after_second["cumulative_spent_wei"], SYNTHETIC_CUMULATIVE + 42_000)
                    self.assertEqual(extension_after_second["daily_spent_wei"][first_utc[:10]], SYNTHETIC_DAY_FEE + 42_000)
                    self.assertEqual(extension_after_second["rollback_by_day"]["2026-10-16"], SYNTHETIC_DAY_FEE)
                    self.assertEqual(native_after_second.source_sha256, native.source_sha256)
                    self.assertEqual(native_after_second.next_nonce, 320)
                    self.assertEqual(native_after_second.cumulative_spent_wei, SYNTHETIC_CUMULATIVE)
                    self.assertEqual(hashlib.sha256(native_fixtures.LEDGER.read_bytes()).hexdigest(), native.source_sha256)
                    self.assertEqual(len(official_routes), 2)
                    self.assertTrue(all(row["url"] == runtime.ac.R2_SENDER.OFFICIAL_URL for row in official_routes))
                    self.assertEqual([row["nonce"] for row in chain.submissions], [320, 321])
                    self.assertEqual(chain.nonce_reads[:2], [("latest", 320), ("pending", 320)])
                    self.assertEqual(chain.nonce_reads[3:5], [("latest", 321), ("pending", 321)])
                    extension_raw = extension_path.read_bytes()
                    for signer in signers:
                        self.assertNotIn(signer.raw.hex().encode(), extension_raw)
                    events = [json.loads(line) for line in extension_raw.splitlines()]
                    settlements = [row for row in events if row.get("event") == "settled"]
                    self.assertEqual([row["nonce"] for row in settlements], [320, 321])
                    self.assertTrue(all(row["tx_hash"] == row["receipt_binding"]["transaction_hash"]
                                        for row in settlements))
                    self.assertEqual(len([row for row in chain.requests if row["method"] == "eth_sendRawTransaction"]), 2)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
