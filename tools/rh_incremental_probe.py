#!/usr/bin/env python3
"""Bounded read-only RH evidence probe. No signing, funding, or state overrides.

Examples (endpoint VALUE never appears in argv or evidence):
  python3 -B tools/rh_incremental_probe.py selftest
  python3 -B tools/rh_incremental_probe.py snapshot --enabled --rpc-env RH_RPC
  python3 -B tools/rh_incremental_probe.py fork-negative --enabled --rpc-env RH_RPC --block 90245994

All external RPC, including Anvil lazy fork reads, passes one serial 4-second
gate. This file deliberately does not import or write the shared CU ledger.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import http.server
import ipaddress
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

sys.dont_write_bytecode = True
JAR = "0x2aC03e14Cfe755426DaAEe0a4994184Ce81482F8"
SEED_RELEASER = "0x7a8f74C2585F84c781F951B7f2FF21337D5b630b"
MORPHO = "0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010"
# Last 20 bytes of keccak256("RH_INCREMENTAL_ATOMIC_ALPHA_V1_20261017_ZERO_CALLER").
# Its zero balance/allowance are still measured at the requested real block.
ZERO_CALLER = "0xabbf75548dbb7839a70e80e9ae37e8f5af84f431"
EXPECTED_CHAIN = 4663
MAX_RESPONSE = 2 * 1024 * 1024
MAX_EVIDENCE_BYTES = 256 * 1024 * 1024
EVIDENCE_STATUS_RESERVE = 64 * 1024
OVERNIGHT_BUDGET = 250000
OVERNIGHT_CREATION_BLOCK = 16676769
BORROW_TOPIC = "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
SOURCE_COMMIT = "0c071d199dc32556365c78e03ec3f4d09b9fbf37"
SOLMATE_COMMIT = "e5e0ed64c75e74974151780884e59071d026d84e"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ALLOW = frozenset({"eth_chainId", "net_version", "eth_blockNumber",
    "eth_getBlockByNumber", "eth_getBlockByHash", "eth_getCode", "eth_getStorageAt",
    "eth_getBalance", "eth_getTransactionCount", "eth_call", "eth_getLogs",
    "eth_getTransactionReceipt", "eth_getTransactionByHash", "eth_gasPrice"})


class UnknownData(Exception):
    """A missing or untrusted observation; never a zero value."""


def validate_request(method: str, params: Any) -> None:
    if method not in ALLOW or not isinstance(params, list):
        raise UnknownData("RPC_METHOD_DENIED")
    if method == "eth_call":
        if len(params) != 2 or not isinstance(params[0], dict):
            raise UnknownData("STATE_OVERRIDE_OR_UNPINNED_CALL_DENIED")
        if set(params[0]) - {"from", "to", "data", "input", "gas", "value"}:
            raise UnknownData("CALL_FIELD_DENIED")
        if int(params[0].get("value", "0x0"), 16) != 0:
            raise UnknownData("NONZERO_CALL_VALUE_DENIED")
    if method == "eth_getLogs" and (len(params) != 1 or not isinstance(params[0], dict)):
        raise UnknownData("INVALID_LOG_FILTER")


def revert_hex(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]*", value):
        return value
    if isinstance(value, dict):
        for key in ("data", "result", "return", "originalError"):
            found = revert_hex(value.get(key))
            if found is not None:
                return found
    return None


class RPCError(UnknownData):
    def __init__(self, error: dict[str, Any]):
        self.code = error.get("code")
        self.data = revert_hex(error.get("data"))
        msg = str(error.get("message", "")).lower()
        self.is_revert = self.code == 3 or "revert" in msg
        super().__init__("EVM_REVERT" if self.is_revert else "RPC_ERROR")

    def public(self) -> dict[str, Any]:
        # Never serialize provider messages, which may contain authenticated URLs.
        return {"kind": str(self), "code": self.code if isinstance(self.code, int) else None,
                "revert_data": self.data, "is_revert": self.is_revert}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class RPC:
    def __init__(self, endpoint: str, budget: int = 100, interval: float = 4.0,
                 deadline: float | None = None, external: bool = True,
                 lan_node: bool = False, overnight: bool = False):
        parsed = urllib.parse.urlsplit(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise UnknownData("INVALID_ENDPOINT")
        if lan_node:
            try:
                node_ip = ipaddress.ip_address(parsed.hostname)
            except ValueError:
                raise UnknownData("LAN_NODE_REQUIRES_LITERAL_RFC1918_IP") from None
            if not external or not isinstance(node_ip, ipaddress.IPv4Address) or not any(
                    node_ip in ipaddress.ip_network(network)
                    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
                raise UnknownData("LAN_NODE_REQUIRES_LITERAL_RFC1918_IP")
        minimum_interval = 0.25 if overnight else (0.05 if lan_node else 4.0)
        max_budget = OVERNIGHT_BUDGET if overnight else 100
        if not 1 <= budget <= max_budget or interval < 0 or (external and interval < minimum_interval):
            raise UnknownData("INVALID_RPC_LIMIT")
        self.endpoint = endpoint
        self.scope = "AUTHORIZED_LAN_RPC" if lan_node else ("PUBLIC_RPC" if external else "LOCAL_FORK")
        self.timeout = (10 if overnight else 15) if external else 120
        self.budget, self.interval = budget, interval
        self.deadline = deadline or time.monotonic() + 300
        self.count, self.last_started = 0, None
        self.lock = threading.Lock()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.methods: dict[str, int] = {}

    def call(self, method: str, params: list[Any]) -> Any:
        validate_request(method, params)
        with self.lock:
            if self.count >= self.budget:
                raise UnknownData("RPC_REQUEST_BUDGET_EXHAUSTED")
            if self.last_started is not None:
                delay = self.interval - (time.monotonic() - self.last_started)
                if delay > 0:
                    if time.monotonic() + delay >= self.deadline:
                        raise UnknownData("PROBE_DEADLINE")
                    time.sleep(delay)
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise UnknownData("PROBE_DEADLINE")
            self.last_started = time.monotonic()
            self.count += 1
            self.methods[method] = self.methods.get(method, 0) + 1
            payload = json.dumps({"jsonrpc": "2.0", "id": self.count,
                                  "method": method, "params": params}).encode()
            req = urllib.request.Request(self.endpoint, data=payload,
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": "rh-readonly-research/1"})
            try:
                with self.opener.open(req, timeout=min(self.timeout, remaining)) as response:
                    body = response.read(MAX_RESPONSE + 1)
            except Exception:
                raise UnknownData("RPC_TRANSPORT_ERROR") from None
            if len(body) > MAX_RESPONSE:
                raise UnknownData("RPC_RESPONSE_TOO_LARGE")
            try:
                answer = json.loads(body)
            except (ValueError, UnicodeError):
                raise UnknownData("RPC_INVALID_JSON") from None
            if not isinstance(answer, dict) or answer.get("id") != self.count:
                raise UnknownData("RPC_INVALID_ENVELOPE")
            if "error" in answer:
                if not isinstance(answer["error"], dict):
                    raise UnknownData("RPC_INVALID_ERROR")
                raise RPCError(answer["error"])
            if "result" not in answer or answer["result"] is None:
                raise UnknownData("RPC_MISSING_RESULT")
            return answer["result"]

    def usage(self) -> dict[str, Any]:
        return {"requests": self.count, "budget": self.budget,
                "minimum_start_interval_seconds": self.interval, "scope": self.scope,
                "methods": self.methods}


def cast(*args: str) -> str:
    if not shutil.which("cast"):
        raise UnknownData("CAST_UNAVAILABLE")
    try:
        result = subprocess.run(["cast", *args], capture_output=True, text=True,
                                timeout=10, check=True)
    except (subprocess.SubprocessError, OSError):
        raise UnknownData("CAST_LOCAL_ENCODING_ERROR") from None
    return result.stdout.strip()


def selector(signature: str) -> str:
    value = cast("sig", signature)
    if not re.fullmatch(r"0x[0-9a-fA-F]{8}", value):
        raise UnknownData("INVALID_SELECTOR")
    return value.lower()


def uint(value: Any) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        raise UnknownData("INVALID_UINT")
    return int(value, 16)


def address(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", value):
        raise UnknownData("INVALID_ABI_ADDRESS")
    if int(value[2:26], 16) != 0 or int(value[26:], 16) == 0:
        raise UnknownData("INVALID_ABI_ADDRESS")
    return "0x" + value[-40:].lower()


def contract_call(rpc: RPC, target: str, signature: str, block: str) -> Any:
    return rpc.call("eth_call", [{"to": target, "data": selector(signature)}, block])


def code_hash(rpc: RPC, target: str, block: str) -> str:
    code = rpc.call("eth_getCode", [target, block])
    if not isinstance(code, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})+", code):
        raise UnknownData("EMPTY_OR_INVALID_CODE")
    return cast("keccak", code).lower()


def identity(rpc: RPC, block: str, expected_hash: str | None = None) -> dict[str, Any]:
    chain = uint(rpc.call("eth_chainId", []))
    if chain != EXPECTED_CHAIN:
        raise UnknownData("CHAIN_ID_MISMATCH")
    header = rpc.call("eth_getBlockByNumber", [block, False])
    if not isinstance(header, dict):
        raise UnknownData("MISSING_BLOCK_HEADER")
    block_hash = header.get("hash")
    if not isinstance(block_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
        raise UnknownData("INVALID_BLOCK_HASH")
    number = uint(header.get("number"))
    if block != "latest" and number != uint(block):
        raise UnknownData("BLOCK_NUMBER_MISMATCH")
    if expected_hash and block_hash.lower() != expected_hash.lower():
        raise UnknownData("BLOCK_HASH_MISMATCH")
    return {"chain_id": chain, "block_number": number, "block_hash": block_hash.lower(),
            "block_timestamp": uint(header.get("timestamp"))}


def snapshot(rpc: RPC, block: int | None, expected_hash: str | None) -> dict[str, Any]:
    pinned = identity(rpc, hex(block) if block is not None else "latest", expected_hash)
    tag = hex(pinned["block_number"])
    releaser = address(contract_call(rpc, JAR, "releaser()", tag))
    result: dict[str, Any] = {"identity": pinned, "jar": JAR, "releaser": releaser,
        "seed_releaser_matches": releaser.lower() == SEED_RELEASER.lower(),
        "morpho_reference": MORPHO, "code_hashes": {
            "jar": code_hash(rpc, JAR, tag), "releaser": code_hash(rpc, releaser, tag)},
        "fields": {}}
    for label, signature, decoder in [
        ("resource", "RESOURCE()", address), ("threshold", "threshold()", uint),
        ("nonce", "nonce()", uint), ("token_jar", "TOKEN_JAR()", address),
        ("resource_recipient", "RESOURCE_RECIPIENT()", address),
        ("gateway_router", "L2_GATEWAY_ROUTER()", address),
        ("l1_resource", "L1_RESOURCE()", address)]:
        try:
            result["fields"][label] = {"status": "OBSERVED", "getter": signature,
                "value": decoder(contract_call(rpc, releaser, signature, tag))}
        except UnknownData as error:
            result["fields"][label] = {"status": "UNKNOWN_DATA", "getter": signature,
                "reason": str(error)}
    # Re-read the same numbered header to catch an upstream reorg during collection.
    identity(rpc, tag, pinned["block_hash"])
    result["status"] = ("OBSERVED" if all(x["status"] == "OBSERVED"
        for x in result["fields"].values()) else "UNKNOWN_DATA")
    return result


class ReadOnlyProxy(http.server.HTTPServer):
    allow_reuse_address = False

    def __init__(self, rpc: RPC):
        self.rpc = rpc
        self.denied = 0
        super().__init__(("127.0.0.1", 0), ProxyHandler)


class ProxyHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        ident = None
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                raise UnknownData("PROXY_BODY_DENIED")
            req = json.loads(self.rfile.read(size))
            if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
                raise UnknownData("PROXY_BATCH_OR_ENVELOPE_DENIED")
            ident = req.get("id")
            method, params = req.get("method"), req.get("params", [])
            validate_request(method, params)
            result = self.server.rpc.call(method, params)
            answer = {"jsonrpc": "2.0", "id": ident, "result": result}
        except RPCError as error:
            answer = {"jsonrpc": "2.0", "id": ident, "error": {
                "code": error.code if isinstance(error.code, int) else -32000,
                "message": str(error), "data": error.data}}
        except Exception:
            self.server.denied += 1
            answer = {"jsonrpc": "2.0", "id": ident, "error": {
                "code": -32099, "message": "READ_ONLY_PROXY_UNKNOWN_DATA"}}
        body = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def require_zero_funds(balance: Any, allowance: Any) -> dict[str, int]:
    values = {"resource_balance": uint(balance), "resource_allowance": uint(allowance)}
    if any(values.values()):
        raise UnknownData("CALLER_HAS_PREEXISTING_RESOURCE_OR_ALLOWANCE")
    return values


def release_data(nonce: int) -> str:
    # ABI: nonce, dynamic-array offset, recipient, array length zero.
    return selector("release(uint256,address[],address)") + (
        f"{nonce:064x}{96:064x}{int(ZERO_CALLER, 16):064x}{0:064x}")


def error_string(message: str) -> str:
    raw = message.encode("utf-8")
    return "0x08c379a0" + f"{32:064x}{len(raw):064x}" + raw.hex().ljust(((len(raw) + 31) // 32) * 64, "0")


def negative_call(rpc: RPC, releaser: str, nonce: int, block: str,
                  expected_payload: str) -> dict[str, Any]:
    try:
        rpc.call("eth_call", [{"from": ZERO_CALLER, "to": releaser,
            "data": release_data(nonce), "value": "0x0", "gas": "0x989680"}, block])
    except RPCError as error:
        return {"status": "EXPECTED_REVERT" if error.is_revert and
                error.data is not None and error.data.lower() == expected_payload.lower()
                else "UNKNOWN_DATA", "nonce": nonce, "error": error.public(),
                "expected_payload": expected_payload}
    return {"status": "UNEXPECTED_SUCCESS", "nonce": nonce}


def fork_negative(rpc: RPC, block: int, expected_hash: str | None) -> dict[str, Any]:
    observed = snapshot(rpc, block, expected_hash)
    fields = observed["fields"]
    for name in ("resource", "nonce", "token_jar"):
        if fields[name]["status"] != "OBSERVED":
            raise UnknownData("REQUIRED_GETTER_UNKNOWN")
    if fields["token_jar"]["value"].lower() != JAR.lower():
        raise UnknownData("TOKEN_JAR_MISMATCH")
    tag, releaser, resource = hex(block), observed["releaser"], fields["resource"]["value"]
    balance_data = selector("balanceOf(address)") + f"{int(ZERO_CALLER, 16):064x}"
    allowance_data = selector("allowance(address,address)") + (
        f"{int(ZERO_CALLER, 16):064x}{int(releaser, 16):064x}")
    balance = rpc.call("eth_call", [{"to": resource, "data": balance_data}, tag])
    allowance = rpc.call("eth_call", [{"to": resource, "data": allowance_data}, tag])
    funds = require_zero_funds(balance, allowance)
    native = uint(rpc.call("eth_getBalance", [ZERO_CALLER, tag]))
    if native != 0:
        raise UnknownData("CALLER_HAS_PREEXISTING_NATIVE_BALANCE")
    funds["native_balance"] = native
    nonce = fields["nonce"]["value"]
    if nonce == 0:
        raise UnknownData("NO_NONNEGATIVE_STALE_NONCE")
    if not shutil.which("anvil"):
        raise UnknownData("ANVIL_UNAVAILABLE")
    proxy = ReadOnlyProxy(rpc)
    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    thread.start()
    process = None
    try:
        port = free_port()
        command = ["anvil", "--host", "127.0.0.1", "--port", str(port), "--accounts", "0",
            "--no-mining", "--no-storage-caching", "--silent", "--retries", "0",
            "--timeout", "15000", "--fork-url", f"http://127.0.0.1:{proxy.server_port}",
            "--fork-block-number", str(block)]
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        local = RPC(f"http://127.0.0.1:{port}", interval=0, external=False, deadline=rpc.deadline)
        while True:
            if process.poll() is not None:
                raise UnknownData("ANVIL_EXITED_DURING_STARTUP")
            if time.monotonic() >= rpc.deadline:
                raise UnknownData("PROBE_DEADLINE")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.2)
        fork_id = identity(local, tag, observed["identity"]["block_hash"])
        for label, target in (("jar", JAR), ("releaser", releaser)):
            if code_hash(local, target, tag) != observed["code_hashes"][label]:
                raise UnknownData("FORK_CODE_HASH_MISMATCH")
        fork_funds = require_zero_funds(
            local.call("eth_call", [{"to": resource, "data": balance_data}, tag]),
            local.call("eth_call", [{"to": resource, "data": allowance_data}, tag]))
        if uint(local.call("eth_getBalance", [ZERO_CALLER, tag])) != 0:
            raise UnknownData("FORK_NATIVE_BALANCE_MISMATCH")
        # Exact dependency pin: solmate/src/utils/SafeTransferLib.sol line 60.
        active = negative_call(local, releaser, nonce, tag, error_string("TRANSFER_FROM_FAILED"))
        stale = negative_call(local, releaser, nonce - 1, tag, selector("InvalidNonce()"))
        # Confirm upstream identity still agrees after Anvil's lazy reads.
        identity(rpc, tag, observed["identity"]["block_hash"])
        return {"status": "EXPECTED_NEGATIVES_OBSERVED" if all(
            x["status"] == "EXPECTED_REVERT" for x in (active, stale)) else "UNKNOWN_DATA",
            "snapshot": observed, "fork_identity": fork_id, "caller": ZERO_CALLER,
            "original_funds": funds, "fork_funds": fork_funds,
            "active_nonce_zero_payment": active, "stale_nonce": stale,
            "proxy_denied_requests": proxy.denied, "state_mutations": 0,
            "scope": "Payment and nonce failure only; no profitable execution closure.",
            "nitro_precompile_and_fees": "UNKNOWN_DATA"}
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        proxy.shutdown()
        proxy.server_close()
        thread.join(timeout=16)


def cash_result(payout: int, spent: int, fee: int | None, gas: int | None,
                debt: int) -> dict[str, Any]:
    """Integer-only closure gate, not an EV estimator. Unknown costs stay unknown."""
    if any(type(x) is not int or x < 0 for x in (payout, spent, debt)):
        raise UnknownData("INVALID_INTEGER_LEDGER")
    if any(x is not None and (type(x) is not int or x < 0) for x in (fee, gas)):
        raise UnknownData("INVALID_INTEGER_COST")
    if fee is None or gas is None:
        return {"status": "UNKNOWN_DATA", "net": None, "profit": False}
    net = payout - spent - fee - gas - debt
    return {"status": "OPEN_LIABILITY" if debt else "CLOSED", "net": net,
            "profit": debt == 0 and net > 0}


def hex_address(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        raise UnknownData("INVALID_ADDRESS")
    return value.lower()


def hash_value(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", value):
        raise UnknownData("INVALID_HASH")
    return value.lower()


def transfer_address(topic: Any) -> str:
    if not isinstance(topic, str) or not re.fullmatch(r"0x0{24}[0-9a-fA-F]{40}", topic):
        raise UnknownData("INVALID_TRANSFER_ADDRESS")
    return "0x" + topic[-40:].lower()


def parse_receipt(tx_hash: str, tx: Any, receipt: Any,
                  pinned: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(tx, dict) or not isinstance(receipt, dict):
        raise UnknownData("MISSING_TRANSACTION_OR_RECEIPT")
    tx_hash = hash_value(tx_hash)
    if hash_value(tx.get("hash")) != tx_hash or hash_value(receipt.get("transactionHash")) != tx_hash:
        raise UnknownData("TRANSACTION_HASH_MISMATCH")
    for record in (tx, receipt):
        if (uint(record.get("blockNumber")) != pinned["block_number"] or
                hash_value(record.get("blockHash")) != pinned["block_hash"]):
            raise UnknownData("RECEIPT_BLOCK_IDENTITY_MISMATCH")
    status = uint(receipt.get("status"))
    if status not in (0, 1):
        raise UnknownData("INVALID_RECEIPT_STATUS")
    transaction_sender = hex_address(tx.get("from"))
    tx_to = hex_address(tx["to"]) if tx.get("to") is not None else None
    receipt_to = hex_address(receipt["to"]) if receipt.get("to") is not None else None
    if hex_address(receipt.get("from")) != transaction_sender or tx_to != receipt_to:
        raise UnknownData("RECEIPT_TRANSACTION_PARTY_MISMATCH")
    if tx_to is None:
        raise UnknownData("CONTRACT_CREATION_EXECUTOR_SCOPE_UNSUPPORTED")
    executor = tx_to
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        raise UnknownData("MISSING_RECEIPT_LOGS")
    if status == 0 and logs:
        raise UnknownData("FAILED_TRANSACTION_WITH_LOGS")
    deltas: dict[str, int] = {}
    released: dict[str, int] = {}
    transfers = []
    seen_indexes: set[int] = set()
    for log in logs:
        if not isinstance(log, dict) or log.get("removed", False) is not False:
            raise UnknownData("INVALID_OR_REMOVED_LOG")
        if (hash_value(log.get("transactionHash")) != tx_hash or
                hash_value(log.get("blockHash")) != pinned["block_hash"] or
                uint(log.get("blockNumber")) != pinned["block_number"]):
            raise UnknownData("LOG_IDENTITY_MISMATCH")
        index = uint(log.get("logIndex"))
        if index in seen_indexes:
            raise UnknownData("DUPLICATE_LOG_INDEX")
        seen_indexes.add(index)
        topics = log.get("topics")
        if not isinstance(topics, list):
            raise UnknownData("INVALID_LOG_TOPICS")
        if not topics or topics[0].lower() != TRANSFER_TOPIC:
            continue
        if len(topics) != 3:
            # ERC721 Transfer has an indexed token id. Do not count it as ERC20.
            continue
        token = hex_address(log.get("address"))
        transfer_sender, recipient = transfer_address(topics[1]), transfer_address(topics[2])
        data = log.get("data")
        if not isinstance(data, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", data):
            raise UnknownData("INVALID_ERC20_TRANSFER_AMOUNT")
        amount = uint(data)
        if transfer_sender == executor:
            deltas[token] = deltas.get(token, 0) - amount
        if recipient == executor:
            deltas[token] = deltas.get(token, 0) + amount
        if transfer_sender == JAR.lower():
            released[token] = released.get(token, 0) + amount
            transfers.append({"token": token, "recipient": recipient, "amount": amount,
                              "log_index": index})
    gas_used = uint(receipt.get("gasUsed"))
    gas_price = uint(receipt.get("effectiveGasPrice"))
    return {"status": "REFERENCE_OBSERVED", "evidence_class": "REFERENCE_OBSERVED",
        "identity": pinned, "transaction_hash": tx_hash, "receipt_status": status,
        "sender": transaction_sender, "executor": executor, "transaction_to": tx_to,
        "selected_executor_scope": "transaction.to only; transaction.from is the separate sender",
        "jar_erc20_recipients": sorted({item["recipient"] for item in transfers}),
        "jar_erc20_recipients_all_match_executor": bool(transfers) and all(
            item["recipient"] == executor for item in transfers),
        "scope_closure": "UNKNOWN_DATA; recipient equality alone does not establish economic closure",
        "transaction_value_wei": uint(tx.get("value")),
        "executor_erc20_net_delta": dict(sorted(deltas.items())),
        "executor_erc20_principal_outflows": {k: -v for k, v in sorted(deltas.items()) if v < 0},
        "jar_released_erc20_assets": dict(sorted(released.items())),
        "jar_release_transfers": transfers, "gas_used": gas_used,
        "effective_gas_price_wei": gas_price, "receipt_gas_cost_wei": gas_used * gas_price,
        "gas_cost_rule": "gasUsed * effectiveGasPrice; no additional L1 fee added",
        "native_internal_transfers": "UNKNOWN_DATA", "fee_token_or_valuation": "UNKNOWN_DATA",
        "net_profit": None, "accepted_positive_EV": False,
        "limitations": "Standard ERC20 Transfer logs only; logs do not establish own fills or economic profit."}


def receipt_evidence(rpc: RPC, tx_hash: str) -> dict[str, Any]:
    tx_hash = hash_value(tx_hash)
    receipt = rpc.call("eth_getTransactionReceipt", [tx_hash])
    tx = rpc.call("eth_getTransactionByHash", [tx_hash])
    if not isinstance(receipt, dict):
        raise UnknownData("MISSING_TRANSACTION_RECEIPT")
    tag = hex(uint(receipt.get("blockNumber")))
    pinned = identity(rpc, tag, hash_value(receipt.get("blockHash")))
    result = parse_receipt(tx_hash, tx, receipt, pinned)
    identity(rpc, tag, pinned["block_hash"])
    return result


MORPHO_MARKET = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
MORPHO_PARAMS = (
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea",
    "0xcde9599059f8ae6d6b9f33a0af7877827ec75f16",
    "0x2bd3d5965b26b51814ac95127b2b80dd6ccc0fa1",
    625000000000000000,
)


def abi_words(value: Any, count: int) -> list[int]:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{%d}" % (count * 64), value):
        raise UnknownData("INVALID_ABI_WORD_COUNT")
    return [int(value[i:i + 64], 16) for i in range(2, len(value), 64)]


def morpho_shadow(rpc: RPC, borrower: str, block: int | None,
                  expected_hash: str | None) -> dict[str, Any]:
    """One bounded observation of an explicit position, using Morpho's own accrual.

    This is not a complete borrower index or an execution simulation. The actual
    core performs interest accrual, rounding and health checks inside eth_call.
    Only its exact healthy-position error establishes health. Every other
    nonempty-debt outcome requires the isolated executor fork before promotion.
    """
    borrower = hex_address(borrower)
    pinned = identity(rpc, hex(block) if block is not None else "latest", expected_hash)
    tag = hex(pinned["block_number"])

    def read(target: str, signature: str, *args: str) -> Any:
        return rpc.call("eth_call", [{"to": target, "data": cast("calldata", signature, *args)}, tag])

    params = abi_words(read(MORPHO, "idToMarketParams(bytes32)", MORPHO_MARKET), 5)
    if params != [int(x, 16) for x in MORPHO_PARAMS[:4]] + [MORPHO_PARAMS[4]]:
        raise UnknownData("MORPHO_MARKET_PARAMS_CHANGED")
    state = abi_words(read(MORPHO, "market(bytes32)", MORPHO_MARKET), 6)
    position = abi_words(read(MORPHO, "position(bytes32,address)", MORPHO_MARKET, borrower), 3)
    price = abi_words(read(MORPHO_PARAMS[2], "price()"), 1)[0]
    if not price or state[4] > pinned["block_timestamp"]:
        raise UnknownData("ZERO_ORACLE_OR_FUTURE_ACCRUAL")
    require_zero_funds(
        read(MORPHO_PARAMS[0], "balanceOf(address)", ZERO_CALLER),
        read(MORPHO_PARAMS[0], "allowance(address,address)", ZERO_CALLER, MORPHO))
    result = {"status": "SHADOW_OBSERVED", "strategy_id": "RH_MORPHO_WWSNET",
        "resource_id": f"4663:{MORPHO_MARKET}:{borrower}",
        "observation_id": f"{MORPHO_MARKET}:{borrower}:{pinned['block_hash']}",
        "identity": pinned, "borrower": borrower, "market_id": MORPHO_MARKET,
        "market_state": dict(zip(("total_supply_assets", "total_supply_shares",
            "total_borrow_assets", "total_borrow_shares", "last_update", "fee"), state)),
        "position": dict(zip(("supply_shares", "borrow_shares", "collateral"), position)),
        "oracle_price_1e36": price, "trigger": "BOUNDED_HTTP_POLL",
        "first_seen_unix_ns": time.time_ns(), "broadcast": False,
        "funding_mode": "MORPHO_COLLATERAL_FIRST_CALLBACK_PENDING_FORK",
        "expected_fee": None, "expected_net_profit": None, "actual_chain_fee": 0,
        "accepted_positive_EV": False, "index_coverage": "EXPLICIT_BORROWER_ONLY",
        "hotpath_integration": "NONE_ISOLATED_OBSERVER",
        "morpho_source_commit": "9cf6d5b844625ba108e36d1cf911f5d2faf7c136"}
    if position[1] == 0:
        result["classification"] = "NO_DEBT"
    else:
        tuple_arg = "(" + ",".join(map(str, MORPHO_PARAMS)) + ")"
        data = cast("calldata", "liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)",
                    tuple_arg, borrower, "0", str(position[1]), "0x")
        try:
            rpc.call("eth_call", [{"from": ZERO_CALLER, "to": MORPHO,
                                  "data": data, "value": "0x0"}, tag])
            result["classification"] = "NEEDS_FORK_UNEXPECTED_SUCCESS"
        except RPCError as error:
            result["health_probe_error"] = error.public()
            result["classification"] = ("HEALTHY_AT_OBSERVED_BLOCK" if error.is_revert and
                error.data == error_string("position is healthy") else "NEEDS_FORK_UNKNOWN")
    identity(rpc, tag, pinned["block_hash"])
    return result


def _evidence_lock(path: pathlib.Path, exclusive: bool):
    lock_path = path.parent / "REPORT.md"
    if not lock_path.is_file():
        raise UnknownData("EVIDENCE_LOCK_FILE_MISSING")
    handle = open(lock_path, "rb")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
    return handle


def read_evidence(path: str | os.PathLike[str]) -> dict[str, Any]:
    target = pathlib.Path(path)
    lock = _evidence_lock(target, False)
    try:
        if target.is_symlink() or not target.is_file():
            raise UnknownData("EVIDENCE_PATH_NOT_REGULAR_FILE")
        if target.stat().st_size > MAX_EVIDENCE_BYTES:
            raise UnknownData("EVIDENCE_CAP_EXCEEDED")
        value = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise UnknownData("INVALID_EVIDENCE_ROOT")
        return value
    except (OSError, ValueError, UnicodeError):
        raise UnknownData("EVIDENCE_READ_FAILED") from None
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


def update_evidence(path: str | os.PathLike[str], mutator,
                    max_bytes: int = MAX_EVIDENCE_BYTES) -> dict[str, Any]:
    """Locked atomic read-modify-write; mutator must limit itself to overnight_b."""
    target = pathlib.Path(path)
    lock = _evidence_lock(target, True)
    temp_name = None
    try:
        if target.is_symlink() or not target.is_file():
            raise UnknownData("EVIDENCE_PATH_NOT_REGULAR_FILE")
        if target.stat().st_size > MAX_EVIDENCE_BYTES:
            raise UnknownData("EVIDENCE_CAP_EXCEEDED")
        evidence = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(evidence, dict):
            raise UnknownData("INVALID_EVIDENCE_ROOT")
        before = evidence.get("overnight_b")
        before_stop = before.get("stop_requested") if isinstance(before, dict) else None
        mutator(evidence)
        after = evidence.get("overnight_b")
        if not isinstance(after, dict):
            raise UnknownData("INVALID_OVERNIGHT_EVIDENCE")
        if before_stop is True:
            after["stop_requested"] = True
        rendered = json.dumps(evidence, indent=2, sort_keys=True) + "\n"
        encoded = rendered.encode("utf-8")
        if len(encoded) > max_bytes:
            raise UnknownData("EVIDENCE_CAP_EXCEEDED")
        fd, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
        os.fchmod(fd, target.stat().st_mode & 0o777)
        with os.fdopen(fd, "wb") as temp:
            temp.write(encoded)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_name, target)
        temp_name = None
        dir_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        return evidence
    except (OSError, ValueError, UnicodeError):
        raise UnknownData("EVIDENCE_WRITE_FAILED") from None
    finally:
        if temp_name:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


def parse_deadline(value: str) -> tuple[dt.datetime, float]:
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise UnknownData("INVALID_DEADLINE") from None
    if parsed.tzinfo is None:
        raise UnknownData("DEADLINE_REQUIRES_UTC_OFFSET")
    if parsed.utcoffset() != dt.timedelta(0):
        raise UnknownData("DEADLINE_MUST_BE_UTC")
    parsed = parsed.astimezone(dt.timezone.utc)
    now = dt.datetime.now(dt.timezone.utc)
    seconds = (parsed - now).total_seconds()
    if seconds <= 0 or seconds > 12 * 60 * 60:
        raise UnknownData("DEADLINE_OUTSIDE_FUTURE_12H_WINDOW")
    return parsed, time.monotonic() + seconds


def borrow_filter(start: int, end: int) -> dict[str, Any]:
    return {"address": MORPHO, "fromBlock": hex(start), "toBlock": hex(end),
            "topics": [BORROW_TOPIC, MORPHO_MARKET]}


def validate_borrow_logs(logs: Any, start: int, end: int) -> list[dict[str, Any]]:
    if not isinstance(logs, list):
        raise UnknownData("INVALID_LOG_RESULT")
    clean = []
    for item in logs:
        if not isinstance(item, dict) or not isinstance(item.get("address"), str) or item["address"].lower() != MORPHO.lower():
            raise UnknownData("BORROW_LOG_ADDRESS_MISMATCH")
        topics = item.get("topics")
        if not isinstance(topics, list) or len(topics) != 4 or any(
                not isinstance(x, str) for x in topics):
            raise UnknownData("BORROW_LOG_TOPICS_INVALID")
        if topics[0].lower() != BORROW_TOPIC or topics[1].lower() != MORPHO_MARKET.lower():
            raise UnknownData("BORROW_LOG_TOPIC_MISMATCH")
        borrower_topic = topics[2]
        if not re.fullmatch(r"0x0{24}[0-9a-fA-F]{40}", borrower_topic):
            raise UnknownData("BORROW_LOG_BORROWER_TOPIC_INVALID")
        block = uint(item.get("blockNumber"))
        log_index = uint(item.get("logIndex"))
        if not start <= block <= end:
            raise UnknownData("BORROW_LOG_OUT_OF_RANGE")
        tx_hash = item.get("transactionHash")
        if not isinstance(tx_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash):
            raise UnknownData("BORROW_LOG_TX_HASH_INVALID")
        if item.get("removed") is not False:
            raise UnknownData("BORROW_LOG_REMOVED_OR_UNCONFIRMED")
        clean.append({**item, "address": MORPHO.lower(), "block_number": block,
                      "log_index": log_index, "transactionHash": tx_hash.lower(),
                      "borrower": "0x" + borrower_topic[-40:].lower()})
    return clean


def _compact_shadow(result: dict[str, Any]) -> dict[str, Any]:
    fields = ("status", "classification", "borrower", "observation_id", "identity",
              "market_state", "position", "oracle_price_1e36", "health_probe_error",
              "first_seen_unix_ns", "reason")
    return {key: result[key] for key in fields if key in result}


def validate_saved_coverage(coverage: Any, cursor: int) -> None:
    if not isinstance(coverage, dict):
        raise UnknownData("INVALID_SAVED_COVERAGE")
    history = coverage.get("chunk_history", [])
    if not isinstance(history, list):
        raise UnknownData("INVALID_SAVED_COVERAGE_HISTORY")
    expected = OVERNIGHT_CREATION_BLOCK
    for entry in history:
        if not isinstance(entry, dict):
            raise UnknownData("INVALID_SAVED_COVERAGE_HISTORY")
        status = entry.get("status")
        if status == "ERROR":
            continue
        if status != "OK":
            raise UnknownData("INVALID_SAVED_COVERAGE_STATUS")
        start, end = entry.get("from"), entry.get("to")
        if not isinstance(start, int) or not isinstance(end, int) or start != expected or end < start:
            raise UnknownData("SAVED_INDEX_COVERAGE_GAP")
        expected = end + 1
    if expected - 1 != cursor or coverage.get("indexed_to", cursor) != cursor:
        if not history and cursor == OVERNIGHT_CREATION_BLOCK - 1:
            return
        raise UnknownData("SAVED_INDEX_COVERAGE_CURSOR_MISMATCH")


def bounded_load_pause(deadline_mono: float, stop_check, checkpoint,
                       pause_seconds: float = 30.0, load_provider=None,
                       clock=time.monotonic, sleep_fn=time.sleep) -> bool:
    """Pause locally for 30 seconds above load 12; return False on stop/deadline."""
    load_provider = load_provider or (lambda: os.getloadavg()[0])
    try:
        load = load_provider()
    except (AttributeError, OSError):
        return True
    if load <= 12:
        return True
    checkpoint()
    pause_until = min(clock() + pause_seconds, deadline_mono)
    while clock() < pause_until:
        if clock() >= deadline_mono or stop_check():
            return False
        sleep_fn(min(1.0, pause_until - clock(), deadline_mono - clock()))
    return clock() < deadline_mono and not stop_check()


def overnight_b(rpc: RPC, evidence_path: str, deadline_utc: dt.datetime,
                deadline_mono: float, index_chunks: int | None = None) -> dict[str, Any]:
    path = pathlib.Path(evidence_path)
    state = read_evidence(path).get("overnight_b")
    if state is not None and not isinstance(state, dict):
        raise UnknownData("INVALID_OVERNIGHT_EVIDENCE")
    state = state or {}
    existing_usage = state.get("request_usage", {})
    prior_requests = existing_usage.get("requests", 0) if isinstance(existing_usage, dict) else 0
    if not isinstance(prior_requests, int) or not 0 <= prior_requests <= OVERNIGHT_BUDGET:
        raise UnknownData("INVALID_SAVED_REQUEST_USAGE")
    rpc.count = prior_requests
    prior_methods = existing_usage.get("methods", {}) if isinstance(existing_usage, dict) else {}
    if isinstance(prior_methods, dict):
        rpc.methods = {str(k): int(v) for k, v in prior_methods.items()
                       if isinstance(v, int) and v >= 0}
    started_wall = state.get("started_utc") or dt.datetime.now(dt.timezone.utc).isoformat()
    elapsed_prior = state.get("elapsed_seconds", 0)
    if not isinstance(elapsed_prior, (int, float)) or elapsed_prior < 0:
        raise UnknownData("INVALID_SAVED_ELAPSED_TIME")
    start_mono = time.monotonic()
    fixed = state.get("fixed_head")
    old_sigterm = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        if fixed:
            if (not isinstance(fixed, dict) or not isinstance(fixed.get("block_number"), int) or
                    not isinstance(fixed.get("block_hash"), str) or
                    not re.fullmatch(r"0x[0-9a-fA-F]{64}", fixed["block_hash"])):
                raise UnknownData("INVALID_SAVED_FIXED_HEAD")
            pinned = identity(rpc, hex(fixed["block_number"]), fixed.get("block_hash"))
            if fixed.get("market_id") != MORPHO_MARKET or pinned["block_number"] != fixed["block_number"]:
                raise UnknownData("RESUME_PIN_OR_MARKET_MISMATCH")
            fixed_head = {**pinned, "market_id": MORPHO_MARKET}
        else:
            pinned = identity(rpc, "latest")
            fixed_head = {**pinned, "market_id": MORPHO_MARKET}
    except UnknownData as error:
        failure = {"pid": os.getpid(), "started_utc": started_wall,
            "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "deadline_utc": deadline_utc.isoformat().replace("+00:00", "Z"),
            "phase": "UNKNOWN_DATA", "completion_reason": str(error),
            "request_usage": {"requests": rpc.count, "budget": OVERNIGHT_BUDGET,
                              "methods": dict(rpc.methods)},
            "elapsed_seconds": round(elapsed_prior + time.monotonic() - start_mono, 3),
            "script_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}
        def record_failure(doc):
            old = doc.get("overnight_b")
            if not isinstance(old, dict):
                old = {}
            old.update(failure)
            doc["overnight_b"] = old
        try:
            update_evidence(path, record_failure,
                            max_bytes=MAX_EVIDENCE_BYTES - EVIDENCE_STATUS_RESERVE)
        except Exception:
            try:
                update_evidence(path, record_failure, max_bytes=MAX_EVIDENCE_BYTES)
            except Exception:
                pass
        signal.signal(signal.SIGTERM, old_sigterm)
        raise
    except KeyboardInterrupt:
        failure = {"pid": os.getpid(), "started_utc": started_wall,
            "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "deadline_utc": deadline_utc.isoformat().replace("+00:00", "Z"),
            "phase": "STOPPED", "completion_reason": "SIGNAL_OR_KEYBOARD_INTERRUPT",
            "request_usage": {"requests": rpc.count, "budget": OVERNIGHT_BUDGET,
                              "methods": dict(rpc.methods)},
            "elapsed_seconds": round(elapsed_prior + time.monotonic() - start_mono, 3),
            "script_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}
        def record_interrupt(doc):
            old = doc.get("overnight_b")
            if not isinstance(old, dict):
                old = {}
            old.update(failure)
            doc["overnight_b"] = old
        try:
            update_evidence(path, record_interrupt,
                            max_bytes=MAX_EVIDENCE_BYTES - EVIDENCE_STATUS_RESERVE)
        except Exception:
            try:
                update_evidence(path, record_interrupt, max_bytes=MAX_EVIDENCE_BYTES)
            except Exception:
                pass
        signal.signal(signal.SIGTERM, old_sigterm)
        return {"status": "STOPPED", "reason": "SIGNAL_OR_KEYBOARD_INTERRUPT"}
    indexed_head = state.get("indexed_head") or fixed_head
    if (not isinstance(indexed_head, dict) or indexed_head.get("market_id") != MORPHO_MARKET or
            not isinstance(indexed_head.get("block_number"), int) or
            not isinstance(indexed_head.get("block_hash"), str) or
            not re.fullmatch(r"0x[0-9a-fA-F]{64}", indexed_head["block_hash"])):
        signal.signal(signal.SIGTERM, old_sigterm)
        raise UnknownData("RESUME_INDEX_HEAD_OR_MARKET_MISMATCH")
    try:
        checked_index_head = identity(rpc, hex(indexed_head["block_number"]), indexed_head["block_hash"])
    except (KeyError, UnknownData):
        signal.signal(signal.SIGTERM, old_sigterm)
        raise UnknownData("RESUME_INDEX_HEAD_OR_MARKET_MISMATCH") from None
    indexed_head = {**checked_index_head, "market_id": MORPHO_MARKET}
    index = state.get("index") if isinstance(state.get("index"), dict) else {}
    cursor = index.get("cursor", OVERNIGHT_CREATION_BLOCK - 1)
    if not isinstance(cursor, int) or cursor < OVERNIGHT_CREATION_BLOCK - 1 or cursor > indexed_head["block_number"]:
        signal.signal(signal.SIGTERM, old_sigterm)
        raise UnknownData("INVALID_SAVED_INDEX_CURSOR")
    logs_by_id: dict[str, dict[str, Any]] = {}
    saved_logs = index.get("logs", [])
    saved_borrowers = index.get("borrowers", [])
    if not isinstance(saved_logs, list) or not isinstance(saved_borrowers, list):
        signal.signal(signal.SIGTERM, old_sigterm)
        raise UnknownData("INVALID_SAVED_BORROW_INDEX")
    borrowers: set[str] = set()
    try:
        for item in saved_logs:
            if not isinstance(item, dict):
                raise UnknownData("INVALID_SAVED_BORROW_LOG")
            block = uint(item.get("blockNumber"))
            checked = validate_borrow_logs([item], block, block)[0]
            if (item.get("block_number") != checked["block_number"] or
                    item.get("log_index") != checked["log_index"] or
                    item.get("borrower") != checked["borrower"]):
                raise UnknownData("SAVED_BORROW_LOG_DERIVED_FIELD_MISMATCH")
            key = checked["transactionHash"] + ":" + str(checked["log_index"])
            if key in logs_by_id and logs_by_id[key] != checked:
                raise UnknownData("SAVED_BORROW_LOG_DEDUP_CONFLICT")
            logs_by_id[key] = checked
            borrowers.add(checked["borrower"])
        if set(saved_borrowers) != borrowers:
            raise UnknownData("SAVED_BORROWER_DENOMINATOR_MISMATCH")
    except (TypeError, ValueError, UnknownData):
        signal.signal(signal.SIGTERM, old_sigterm)
        raise UnknownData("INVALID_SAVED_BORROW_INDEX") from None
    failures = 0
    chunk_count = 0
    observations_since_checkpoint = 0
    observations = state.get("observations", []) if isinstance(state.get("observations"), list) else []
    candidates = state.get("candidates", {}) if isinstance(state.get("candidates"), dict) else {}
    coverage = state.get("coverage", {"indexed_from": OVERNIGHT_CREATION_BLOCK, "indexed_to": cursor,
                                       "borrowers_total": len(borrowers), "rounds_complete": 0})
    try:
        validate_saved_coverage(coverage, cursor)
    except UnknownData:
        signal.signal(signal.SIGTERM, old_sigterm)
        raise
    script_sha = hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()
    proxy = ReadOnlyProxy(rpc)
    proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    proxy_thread.start()
    stop_requested = False
    persisted_log_count = len(logs_by_id)
    persisted_observation_count = len(observations)

    def persist(phase: str, reason: str | None = None) -> None:
        nonlocal persisted_log_count, persisted_observation_count
        payload = {"pid": os.getpid(), "started_utc": started_wall,
            "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "deadline_utc": deadline_utc.isoformat().replace("+00:00", "Z"),
            "phase": phase, "fixed_head": fixed_head,
            "indexed_head": indexed_head,
            "index": {"cursor": cursor, "logs": list(logs_by_id.values()),
                      "borrowers": sorted(borrowers)},
            "coverage": {**coverage, "indexed_to": cursor, "borrowers_total": len(borrowers)},
            "request_usage": {"requests": rpc.count, "budget": OVERNIGHT_BUDGET,
                              "methods": dict(rpc.methods)},
            "elapsed_seconds": round(elapsed_prior + time.monotonic() - start_mono, 3),
            "completion_reason": reason, "script_sha256": script_sha,
            "local_proxy_port": proxy.server_port, "stop_requested": stop_requested,
            "observations": observations, "candidates": candidates}
        def mutate(doc):
            doc["overnight_b"] = payload
        update_evidence(path, mutate, max_bytes=MAX_EVIDENCE_BYTES - EVIDENCE_STATUS_RESERVE)
        persisted_log_count = len(logs_by_id)
        persisted_observation_count = len(observations)

    def externally_stopped() -> bool:
        current = read_evidence(path).get("overnight_b", {})
        return isinstance(current, dict) and current.get("stop_requested") is True

    def emergency_persist(reason: str) -> bool:
        usage = {"requests": rpc.count, "budget": OVERNIGHT_BUDGET,
                 "methods": dict(rpc.methods)}
        def mutate(doc):
            old = doc.get("overnight_b")
            if not isinstance(old, dict):
                old = {}
            old_index = old.get("index") if isinstance(old.get("index"), dict) else {}
            old_coverage = old.get("coverage") if isinstance(old.get("coverage"), dict) else {}
            saved_cursor = old_index.get("cursor", OVERNIGHT_CREATION_BLOCK - 1)
            saved_chunks = old_coverage.get("chunks", 0)
            old.update({"pid": os.getpid(), "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "phase": "UNKNOWN_DATA", "completion_reason": reason,
                "request_usage": usage,
                "elapsed_seconds": round(elapsed_prior + time.monotonic() - start_mono, 3),
                "script_sha256": script_sha,
                "unpersisted_block_count": max(0, cursor - saved_cursor),
                "unpersisted_chunk_count": max(0, coverage.get("chunks", 0) - saved_chunks),
                "unpersisted_log_count": max(0, len(logs_by_id) - persisted_log_count),
                "unpersisted_observation_count": max(0, len(observations) - persisted_observation_count)})
            doc["overnight_b"] = old
        try:
            update_evidence(path, mutate, max_bytes=MAX_EVIDENCE_BYTES)
            return True
        except Exception:
            return False

    def checkpoint_after_error(phase: str, reason: str) -> None:
        try:
            persist(phase, reason)
        except Exception as save_error:
            emergency_persist(reason if str(save_error) != "EVIDENCE_CAP_EXCEEDED" else
                              "EVIDENCE_CAP_EXCEEDED")

    def pause_for_load(phase: str) -> bool:
        try:
            load = os.getloadavg()[0]
        except (AttributeError, OSError):
            return True
        if load <= 12:
            return True
        def checkpoint():
            persist("PAUSED_LOAD", "LOCAL_LOAD_ABOVE_12")
        resumed = bounded_load_pause(deadline_mono, externally_stopped, checkpoint,
                                     load_provider=lambda: load)
        if resumed:
            persist(phase, None)
        return resumed

    try:
        persist("INDEX", None)
        index_limit = index_chunks
        target_head = fixed_head["block_number"]
        step = 100000
        while cursor < target_head and (index_limit is None or chunk_count < index_limit):
            if not pause_for_load("INDEX"):
                if externally_stopped():
                    stop_requested = True
                    checkpoint_after_error("STOPPED", "STOP_REQUESTED")
                    return {"status": "STOPPED", "reason": "STOP_REQUESTED"}
                checkpoint_after_error("UNKNOWN_DATA", "PROBE_DEADLINE")
                return {"status": "UNKNOWN_DATA", "reason": "PROBE_DEADLINE"}
            if time.monotonic() >= deadline_mono:
                persist("INDEX", "DEADLINE_DURING_INDEX")
                return {"status": "UNKNOWN_DATA", "reason": "PROBE_DEADLINE"}
            if externally_stopped():
                stop_requested = True
                persist("STOPPED", "STOP_REQUESTED")
                return {"status": "STOPPED", "reason": "STOP_REQUESTED"}
            start, end = cursor + 1, min(cursor + step, target_head)
            began = time.monotonic()
            try:
                fetched = rpc.call("eth_getLogs", [borrow_filter(start, end)])
                clean = validate_borrow_logs(fetched, start, end)
                for item in clean:
                    key = item["transactionHash"] + ":" + str(item["log_index"])
                    if key not in logs_by_id:
                        logs_by_id[key] = item
                        borrowers.add(item["borrower"])
                cursor = end
                coverage["chunks"] = coverage.get("chunks", 0) + 1
                coverage["chunk_history"] = coverage.get("chunk_history", [])
                coverage["chunk_history"].append({"from": start, "to": end,
                    "logs": len(clean), "elapsed_seconds": round(time.monotonic() - began, 3),
                    "status": "OK"})
                failures = 0
                chunk_count += 1
                if end - start + 1 < 100000:
                    step = min(step, end - start + 1)
            except UnknownData as error:
                failures += 1
                coverage.setdefault("chunk_history", []).append({"from": start, "to": end,
                    "elapsed_seconds": round(time.monotonic() - began, 3),
                    "status": "ERROR", "reason": str(error)})
                if failures >= 3:
                    persist("UNKNOWN_DATA", "THREE_CONSECUTIVE_RPC_ERRORS")
                    return {"status": "UNKNOWN_DATA", "reason": "THREE_CONSECUTIVE_RPC_ERRORS"}
                if str(error) in {"RPC_TRANSPORT_ERROR", "RPC_ERROR", "RPC_RESPONSE_TOO_LARGE"}:
                    if end - start + 1 > 10000:
                        step = 10000
                    elif end - start + 1 > 1000:
                        step = 1000
                    else:
                        step = 1000
                else:
                    persist("UNKNOWN_DATA", str(error))
                    return {"status": "UNKNOWN_DATA", "reason": str(error)}
            if chunk_count and chunk_count % 5 == 0:
                persist("INDEX", None)
        if index_limit is not None:
            persist("INDEX", "INDEX_CHUNK_LIMIT")
            return {"status": "INDEXED", "cursor": cursor, "borrowers": len(borrowers)}
        if cursor < target_head:
            raise UnknownData("INCOMPLETE_INDEX")

        # Census every indexed borrower, including positions classified NO_DEBT.
        phase = "CENSUS"
        for borrower in sorted(borrowers):
            if not pause_for_load(phase):
                if externally_stopped():
                    stop_requested = True
                    checkpoint_after_error("STOPPED", "STOP_REQUESTED")
                    return {"status": "STOPPED", "reason": "STOP_REQUESTED"}
                checkpoint_after_error("UNKNOWN_DATA", "PROBE_DEADLINE")
                return {"status": "UNKNOWN_DATA", "reason": "PROBE_DEADLINE"}
            if time.monotonic() >= deadline_mono or externally_stopped():
                stop_requested = externally_stopped()
                persist("STOPPED" if stop_requested else phase,
                        "STOP_REQUESTED" if stop_requested else "DEADLINE_DURING_CENSUS")
                return {"status": "STOPPED" if stop_requested else "UNKNOWN_DATA",
                        "reason": "STOP_REQUESTED" if stop_requested else "PROBE_DEADLINE"}
            try:
                result = morpho_shadow(rpc, borrower, fixed_head["block_number"], fixed_head["block_hash"])
            except UnknownData as error:
                result = {"status": "UNKNOWN_DATA", "borrower": borrower, "reason": str(error)}
                failures += 1
                if failures >= 3:
                    persist("UNKNOWN_DATA", "THREE_CONSECUTIVE_RPC_ERRORS")
                    return {"status": "UNKNOWN_DATA", "reason": "THREE_CONSECUTIVE_RPC_ERRORS"}
            else:
                failures = 0
            compact = _compact_shadow(result)
            observations.append(compact)
            observations_since_checkpoint += 1
            if compact.get("classification", "").startswith("NEEDS_FORK") and borrower not in candidates:
                candidates[borrower] = {"first_seen_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                                        **compact}
            if observations_since_checkpoint >= 25:
                persist(phase, None)
                observations_since_checkpoint = 0
        coverage["rounds_complete"] = coverage.get("rounds_complete", 0) + 1
        persist("WATCH", None)
        if index_chunks is not None:
            return {"status": "INDEXED", "cursor": cursor, "borrowers": len(borrowers)}

        while time.monotonic() < deadline_mono:
            if externally_stopped():
                stop_requested = True
                persist("STOPPED", "STOP_REQUESTED")
                return {"status": "STOPPED", "reason": "STOP_REQUESTED"}
            # Scan new Borrow logs before each complete round; no borrower is omitted.
            latest = identity(rpc, "latest")
            if latest["block_number"] < cursor:
                persist("UNKNOWN_DATA", "INDEX_HEAD_REGRESSION")
                return {"status": "UNKNOWN_DATA", "reason": "INDEX_HEAD_REGRESSION"}
            indexed_head = {**latest, "market_id": MORPHO_MARKET}
            while cursor < latest["block_number"]:
                if not pause_for_load("WATCH_INDEX"):
                    if externally_stopped():
                        stop_requested = True
                        checkpoint_after_error("STOPPED", "STOP_REQUESTED")
                        return {"status": "STOPPED", "reason": "STOP_REQUESTED"}
                    checkpoint_after_error("UNKNOWN_DATA", "PROBE_DEADLINE")
                    return {"status": "UNKNOWN_DATA", "reason": "PROBE_DEADLINE"}
                start, end = cursor + 1, min(cursor + 100000, latest["block_number"])
                began = time.monotonic()
                try:
                    clean = validate_borrow_logs(rpc.call("eth_getLogs", [borrow_filter(start, end)]), start, end)
                    for item in clean:
                        key = item["transactionHash"] + ":" + str(item["log_index"])
                        if key not in logs_by_id:
                            logs_by_id[key] = item
                            borrowers.add(item["borrower"])
                    cursor = end
                    failures = 0
                    coverage.setdefault("chunk_history", []).append({"from": start, "to": end,
                        "logs": len(clean), "elapsed_seconds": round(time.monotonic() - began, 3), "status": "OK"})
                except UnknownData as error:
                    failures += 1
                    coverage.setdefault("chunk_history", []).append({"from": start, "to": end,
                        "elapsed_seconds": round(time.monotonic() - began, 3), "status": "ERROR",
                        "reason": str(error)})
                    if failures >= 3:
                        persist("UNKNOWN_DATA", "THREE_CONSECUTIVE_RPC_ERRORS")
                        return {"status": "UNKNOWN_DATA", "reason": "THREE_CONSECUTIVE_RPC_ERRORS"}
                    persist("UNKNOWN_DATA", str(error))
                    return {"status": "UNKNOWN_DATA", "reason": str(error)}
            head = {**latest, "market_id": MORPHO_MARKET}
            for borrower in sorted(borrowers):
                if not pause_for_load("WATCH"):
                    if externally_stopped():
                        stop_requested = True
                        checkpoint_after_error("STOPPED", "STOP_REQUESTED")
                        return {"status": "STOPPED", "reason": "STOP_REQUESTED"}
                    checkpoint_after_error("UNKNOWN_DATA", "PROBE_DEADLINE")
                    return {"status": "UNKNOWN_DATA", "reason": "PROBE_DEADLINE"}
                if time.monotonic() >= deadline_mono or externally_stopped():
                    stop_requested = externally_stopped()
                    persist("STOPPED" if stop_requested else "WATCH",
                            "STOP_REQUESTED" if stop_requested else "DEADLINE")
                    return {"status": "STOPPED" if stop_requested else "OBSERVED",
                            "reason": "STOP_REQUESTED" if stop_requested else "DEADLINE"}
                try:
                    result = morpho_shadow(rpc, borrower, head["block_number"], head["block_hash"])
                except UnknownData as error:
                    failures += 1
                    compact = {"status": "UNKNOWN_DATA", "borrower": borrower, "reason": str(error)}
                    if failures >= 3:
                        persist("UNKNOWN_DATA", "THREE_CONSECUTIVE_RPC_ERRORS")
                        return {"status": "UNKNOWN_DATA", "reason": "THREE_CONSECUTIVE_RPC_ERRORS"}
                else:
                    failures = 0
                    compact = _compact_shadow(result)
                observations.append(compact)
                observations_since_checkpoint += 1
                if compact.get("classification", "").startswith("NEEDS_FORK") and borrower not in candidates:
                    candidates[borrower] = {"first_seen_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                                            **compact}
                if observations_since_checkpoint >= 25:
                    persist("WATCH", None)
                    observations_since_checkpoint = 0
                if len(json.dumps({"observations": observations, "candidates": candidates})) > MAX_EVIDENCE_BYTES // 2:
                    persist("UNKNOWN_DATA", "OBSERVATION_SIZE_GUARD")
                    return {"status": "UNKNOWN_DATA", "reason": "OBSERVATION_SIZE_GUARD"}
            coverage["rounds_complete"] = coverage.get("rounds_complete", 0) + 1
            persist("WATCH", None)
            sleep_for = min(30.0, max(0.0, deadline_mono - time.monotonic()))
            time.sleep(sleep_for)
        persist("COMPLETE", "DEADLINE")
        return {"status": "OBSERVED", "reason": "DEADLINE"}
    except UnknownData as error:
        reason = str(error)
        checkpoint_after_error("UNKNOWN_DATA", reason)
        return {"status": "UNKNOWN_DATA", "reason": reason}
    except Exception:
        checkpoint_after_error("UNKNOWN_DATA", "UNEXPECTED_LOCAL_ERROR")
        return {"status": "UNKNOWN_DATA", "reason": "UNEXPECTED_LOCAL_ERROR"}
    except KeyboardInterrupt:
        checkpoint_after_error("STOPPED", "SIGNAL_OR_KEYBOARD_INTERRUPT")
        return {"status": "STOPPED", "reason": "SIGNAL_OR_KEYBOARD_INTERRUPT"}
    finally:
        signal.signal(signal.SIGTERM, old_sigterm)
        proxy.shutdown()
        proxy.server_close()


def selftest() -> dict[str, Any]:
    import unittest
    from unittest.mock import patch

    class Response:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, size):
            return self.body[:size]

    class Tests(unittest.TestCase):
        def shadow_fixture(self, error, price=10**36, balance=0):
            def encoded(values):
                return "0x" + "".join(f"{v:064x}" for v in values)
            values = {
                selector("idToMarketParams(bytes32)"): encoded(
                    [int(x, 16) for x in MORPHO_PARAMS[:4]] + [MORPHO_PARAMS[4]]),
                selector("market(bytes32)"): encoded([100, 100, 100, 100, 9, 0]),
                selector("position(bytes32,address)"): encoded([0, 10, 100]),
                selector("price()"): encoded([price]),
                selector("balanceOf(address)"): encoded([balance]),
                selector("allowance(address,address)"): encoded([0]),
            }
            class Fixture:
                def call(self, method, params):
                    key = params[0]["data"][:10]
                    if key in values:
                        return values[key]
                    raise error
            pin = {"block_number": 10, "block_hash": "0x" + "a" * 64,
                   "chain_id": 4663, "block_timestamp": 10}
            with patch(__name__ + ".identity", return_value=pin):
                return morpho_shadow(Fixture(), ZERO_CALLER, 10, None)

        def test_shadow_exact_health_and_error_boundary(self):
            result = self.shadow_fixture(RPCError({"code": 3, "data": error_string("position is healthy")}))
            self.assertEqual(result["classification"], "HEALTHY_AT_OBSERVED_BLOCK")
            result = self.shadow_fixture(RPCError({"code": -32000, "message": "unavailable"}))
            self.assertEqual(result["classification"], "NEEDS_FORK_UNKNOWN")
            self.assertIsNone(result["expected_net_profit"])
            self.assertFalse(result["accepted_positive_EV"])

        def test_shadow_zero_oracle_rejected(self):
            with self.assertRaisesRegex(UnknownData, "ZERO_ORACLE"):
                self.shadow_fixture(RPCError({"code": 3}), price=0)

        def test_shadow_cannot_borrow_preexisting_loan_assets(self):
            with self.assertRaisesRegex(UnknownData, "PREEXISTING"):
                self.shadow_fixture(RPCError({"code": 3}), balance=1)

        def test_unknown_costs_and_debt(self):
            self.assertIsNone(cash_result(100, 1, None, 1, 0)["net"])
            self.assertIsNone(cash_result(100, 1, 1, None, 0)["net"])
            self.assertFalse(cash_result(100, 1, 1, 1, 1)["profit"])
            self.assertTrue(cash_result(10**30, 1, 1, 1, 0)["profit"])
            with self.assertRaises(UnknownData):
                cash_result(2.5, 1, 0, 0, 0)

        def test_allowlist_and_override(self):
            for method in ("eth_sendRawTransaction", "eth_sign", "anvil_setBalance", "eth_sendTransaction"):
                with self.assertRaises(UnknownData):
                    validate_request(method, [])
            for params in ([{}, "latest", {}], [{"stateOverride": {}}, "0x1"],
                           [{"value": "0x1"}, "0x1"]):
                with self.assertRaises(UnknownData):
                    validate_request("eth_call", params)

        def test_budget_and_no_network_on_denial(self):
            rpc = RPC("http://127.0.0.1:1", budget=1)
            rpc.count = 1
            with patch.object(rpc.opener, "open") as network:
                with self.assertRaisesRegex(UnknownData, "BUDGET"):
                    rpc.call("eth_chainId", [])
                with self.assertRaisesRegex(UnknownData, "DENIED"):
                    rpc.call("eth_sendRawTransaction", [])
                network.assert_not_called()

        def test_borrow_empty_logs_and_wrong_range(self):
            self.assertEqual(validate_borrow_logs([], OVERNIGHT_CREATION_BLOCK,
                                                  OVERNIGHT_CREATION_BLOCK + 10), [])
            log = {"address": MORPHO, "topics": [BORROW_TOPIC, MORPHO_MARKET,
                "0x" + "0" * 24 + "1" * 40, "0x" + "2" * 64],
                "blockNumber": hex(OVERNIGHT_CREATION_BLOCK + 11), "logIndex": "0x0",
                "transactionHash": "0x" + "3" * 64, "removed": False}
            with self.assertRaisesRegex(UnknownData, "OUT_OF_RANGE"):
                validate_borrow_logs([log], OVERNIGHT_CREATION_BLOCK,
                                     OVERNIGHT_CREATION_BLOCK + 10)

        def test_atomic_evidence_preserves_other_fields_and_stop(self):
            import tempfile
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "evidence.json"
                (path.parent / "REPORT.md").write_text("shared lock\n")
                path.write_text(json.dumps({"keep": {"value": 7},
                    "overnight_b": {"stop_requested": True, "old": 1}}))
                update_evidence(path, lambda doc: doc.update(overnight_b={"new": 2,
                                                                           "stop_requested": False}))
                saved = json.loads(path.read_text())
                self.assertEqual(saved["keep"], {"value": 7})
                self.assertEqual(saved["overnight_b"]["stop_requested"], True)

        def test_overnight_empty_index_resume_and_budget_deadline(self):
            import tempfile
            pin_hash = "0x" + "a" * 64
            class FakeRPC:
                count = 0
                budget = OVERNIGHT_BUDGET
                methods = {}
                def call(self, method, params):
                    self.count += 1
                    self.methods[method] = self.methods.get(method, 0) + 1
                    if method == "eth_chainId": return "0x1237"
                    if method == "eth_getBlockByNumber":
                        block = params[0]
                        number = OVERNIGHT_CREATION_BLOCK + 2 if block == "latest" else int(block, 16)
                        return {"number": hex(number), "hash": pin_hash, "timestamp": "0x100"}
                    if method == "eth_getLogs": return []
                    raise AssertionError("unexpected RPC method")
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "evidence.json"
                (path.parent / "REPORT.md").write_text("shared lock\n")
                path.write_text(json.dumps({"other": "preserved"}))
                result = overnight_b(FakeRPC(), str(path),
                    dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5),
                    time.monotonic() + 300, index_chunks=1)
                saved = json.loads(path.read_text())
                self.assertEqual(result["status"], "INDEXED")
                self.assertEqual(saved["other"], "preserved")
                self.assertEqual(saved["overnight_b"]["index"]["logs"], [])
                self.assertEqual(saved["overnight_b"]["index"]["cursor"],
                                 OVERNIGHT_CREATION_BLOCK + 2)
                self.assertEqual(saved["overnight_b"]["fixed_head"]["block_hash"], pin_hash)
            with self.assertRaisesRegex(UnknownData, "12H"):
                parse_deadline((dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)).isoformat())
            with self.assertRaisesRegex(UnknownData, "INVALID_RPC_LIMIT"):
                RPC("http://192.168.1.2:8545", budget=OVERNIGHT_BUDGET + 1,
                    interval=0.25, lan_node=True)

        def test_overnight_bad_range_does_not_advance_cursor(self):
            import tempfile
            class FakeRPC:
                count = 0
                budget = OVERNIGHT_BUDGET
                methods = {}
                def call(self, method, params):
                    self.count += 1
                    self.methods[method] = self.methods.get(method, 0) + 1
                    if method == "eth_chainId": return "0x1237"
                    if method == "eth_getBlockByNumber":
                        block = params[0]
                        number = OVERNIGHT_CREATION_BLOCK + 2 if block == "latest" else int(block, 16)
                        return {"number": hex(number), "hash": "0x" + "b" * 64, "timestamp": "0x100"}
                    if method == "eth_getLogs":
                        return [{"address": MORPHO, "topics": [BORROW_TOPIC, MORPHO_MARKET,
                            "0x" + "0" * 24 + "1" * 40, "0x" + "2" * 64],
                            "blockNumber": hex(OVERNIGHT_CREATION_BLOCK + 3), "logIndex": "0x0",
                            "transactionHash": "0x" + "3" * 64, "removed": False}]
                    raise AssertionError("unexpected RPC method")
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "evidence.json"
                (path.parent / "REPORT.md").write_text("shared lock\n")
                path.write_text(json.dumps({"other": "preserved"}))
                result = overnight_b(FakeRPC(), str(path),
                    dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5),
                    time.monotonic() + 300, index_chunks=1)
                saved = json.loads(path.read_text())["overnight_b"]
                self.assertEqual(result["status"], "UNKNOWN_DATA")
                self.assertEqual(saved["index"]["cursor"], OVERNIGHT_CREATION_BLOCK - 1)
                self.assertEqual(saved["index"]["logs"], [])

        def test_saved_coverage_must_be_contiguous(self):
            validate_saved_coverage({"indexed_to": OVERNIGHT_CREATION_BLOCK - 1},
                                    OVERNIGHT_CREATION_BLOCK - 1)
            validate_saved_coverage({"indexed_to": OVERNIGHT_CREATION_BLOCK + 9,
                "chunk_history": [
                    {"from": OVERNIGHT_CREATION_BLOCK, "to": OVERNIGHT_CREATION_BLOCK + 99,
                     "status": "ERROR"},
                    {"from": OVERNIGHT_CREATION_BLOCK, "to": OVERNIGHT_CREATION_BLOCK + 9,
                     "status": "OK"}]}, OVERNIGHT_CREATION_BLOCK + 9)
            with self.assertRaisesRegex(UnknownData, "GAP"):
                validate_saved_coverage({"indexed_to": OVERNIGHT_CREATION_BLOCK + 9,
                    "chunk_history": [{"from": OVERNIGHT_CREATION_BLOCK + 1,
                        "to": OVERNIGHT_CREATION_BLOCK + 9, "status": "OK"}]},
                    OVERNIGHT_CREATION_BLOCK + 9)

        def test_load_pause_is_bounded_and_checkpoints(self):
            now = [0.0]
            checkpoints = []
            sleeps = []
            def sleep(seconds):
                sleeps.append(seconds)
                now[0] += seconds
            self.assertTrue(bounded_load_pause(100, lambda: False,
                lambda: checkpoints.append(True), pause_seconds=3,
                load_provider=lambda: 13, clock=lambda: now[0], sleep_fn=sleep))
            self.assertEqual(checkpoints, [True])
            self.assertEqual(sum(sleeps), 3)

        def test_latest_rpc_error_is_checkpointed_with_usage(self):
            import tempfile
            class FakeRPC:
                count = 0
                budget = OVERNIGHT_BUDGET
                methods = {}
                latest_headers = 0
                def call(self, method, params):
                    self.count += 1
                    self.methods[method] = self.methods.get(method, 0) + 1
                    if method == "eth_chainId": return "0x1237"
                    if method == "eth_getBlockByNumber":
                        if params[0] == "latest":
                            self.latest_headers += 1
                            if self.latest_headers > 1:
                                raise UnknownData("TEST_RPC_FAILURE")
                            number = OVERNIGHT_CREATION_BLOCK + 1
                        else:
                            number = int(params[0], 16)
                        return {"number": hex(number), "hash": "0x" + "c" * 64,
                                "timestamp": "0x100"}
                    if method == "eth_getLogs": return []
                    raise AssertionError("unexpected RPC method")
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "evidence.json"
                (path.parent / "REPORT.md").write_text("shared lock\n")
                path.write_text(json.dumps({"other": "preserved"}))
                rpc = FakeRPC()
                result = overnight_b(rpc, str(path),
                    dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5),
                    time.monotonic() + 300)
                saved = json.loads(path.read_text())
                self.assertEqual(result["reason"], "TEST_RPC_FAILURE")
                self.assertEqual(saved["overnight_b"]["completion_reason"], "TEST_RPC_FAILURE")
                self.assertEqual(saved["overnight_b"]["request_usage"]["requests"], rpc.count)
                self.assertEqual(saved["other"], "preserved")

        def test_evidence_cap_emergency_checkpoint_preserves_old_data(self):
            import tempfile
            class FakeRPC:
                count = 0
                budget = OVERNIGHT_BUDGET
                methods = {}
                def call(self, method, params):
                    self.count += 1
                    self.methods[method] = self.methods.get(method, 0) + 1
                    if method == "eth_chainId": return "0x1237"
                    if method == "eth_getBlockByNumber":
                        block = params[0]
                        number = OVERNIGHT_CREATION_BLOCK + 1 if block == "latest" else int(block, 16)
                        return {"number": hex(number), "hash": "0x" + "d" * 64,
                                "timestamp": "0x100"}
                    if method == "eth_getLogs":
                        return [{"address": MORPHO, "topics": [BORROW_TOPIC, MORPHO_MARKET,
                            "0x" + "0" * 24 + "1" * 40, "0x" + "2" * 64],
                            "blockNumber": hex(OVERNIGHT_CREATION_BLOCK), "logIndex": "0x0",
                            "transactionHash": "0x" + "4" * 64, "removed": False}]
                    raise AssertionError("unexpected RPC method")
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "evidence.json"
                (path.parent / "REPORT.md").write_text("shared lock\n")
                path.write_text(json.dumps({"keep": {"sentinel": 9}}))
                rpc = FakeRPC()
                real_update = update_evidence
                def capped_update(target, mutator, max_bytes=MAX_EVIDENCE_BYTES):
                    if max_bytes < MAX_EVIDENCE_BYTES and rpc.count >= 5:
                        raise UnknownData("EVIDENCE_CAP_EXCEEDED")
                    return real_update(target, mutator, max_bytes=max_bytes)
                with patch(__name__ + ".update_evidence", side_effect=capped_update):
                    result = overnight_b(rpc, str(path),
                        dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5),
                        time.monotonic() + 300, index_chunks=1)
                saved = json.loads(path.read_text())
                state = saved["overnight_b"]
                self.assertEqual(result["reason"], "EVIDENCE_CAP_EXCEEDED")
                self.assertEqual(saved["keep"], {"sentinel": 9})
                self.assertEqual(state["index"]["cursor"], OVERNIGHT_CREATION_BLOCK - 1)
                self.assertEqual(state["unpersisted_log_count"], 1)
                self.assertEqual(state["request_usage"]["requests"], rpc.count)

        def test_lan_node_rejects_public_or_hostname(self):
            for endpoint in ("https://example.invalid", "http://8.8.8.8", "http://127.0.0.1"):
                with self.assertRaisesRegex(UnknownData, "LAN_NODE_REQUIRES_LITERAL_RFC1918_IP"):
                    RPC(endpoint, interval=0.05, lan_node=True)

        def test_public_cannot_bypass_four_seconds(self):
            with self.assertRaisesRegex(UnknownData, "INVALID_RPC_LIMIT"):
                RPC("http://192.168.1.1", interval=0.05)

        def test_lan_node_allows_bounded_faster_reads(self):
            for endpoint in ("http://10.0.0.1", "http://172.16.0.1", "http://192.168.1.1"):
                rpc = RPC(endpoint, interval=0.05, lan_node=True)
                self.assertEqual(rpc.usage()["scope"], "AUTHORIZED_LAN_RPC")
                self.assertEqual(rpc.interval, 0.05)
                self.assertEqual(rpc.timeout, 15)
                self.assertNotIn(endpoint, json.dumps(rpc.usage()))
                with patch.object(rpc.opener, "open") as network:
                    with self.assertRaisesRegex(UnknownData, "DENIED"):
                        rpc.call("eth_sendRawTransaction", [])
                    network.assert_not_called()
            with self.assertRaisesRegex(UnknownData, "INVALID_RPC_LIMIT"):
                RPC("http://192.168.1.1", interval=0.049, lan_node=True)

        def test_rate_limit_uses_shared_start_clock(self):
            rpc = RPC("http://127.0.0.1:1")
            clock = [100.0]
            starts = []

            def sleep(seconds):
                clock[0] += seconds

            def response(*args, **kwargs):
                starts.append(clock[0])
                return Response(json.dumps({"id": rpc.count, "result": "0x1"}).encode())

            with patch.object(time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(time, "sleep", side_effect=sleep), \
                    patch.object(rpc.opener, "open", side_effect=response):
                rpc.call("eth_chainId", [])
                rpc.call("eth_blockNumber", [])
                rpc.call("eth_chainId", [])
            self.assertEqual(starts, [100.0, 104.0, 108.0])
            self.assertEqual(rpc.count, 3)

        def test_local_and_external_timeout_caps(self):
            for external, limit in ((True, 15), (False, 120)):
                rpc = RPC("http://127.0.0.1:1", external=external)
                with patch.object(rpc.opener, "open", return_value=Response(
                        b'{"id":1,"result":"0x1"}')) as network:
                    rpc.call("eth_chainId", [])
                    self.assertEqual(network.call_args.kwargs["timeout"], limit)

        def test_response_cap_and_rpc_error(self):
            for body, expected in ((b" " * (MAX_RESPONSE + 1), "TOO_LARGE"),
                    (b'{"id":1,"result":null}', "MISSING_RESULT"),
                    (b'{"id":99,"result":"0x0"}', "INVALID_ENVELOPE"),
                    (b'{"id":1,"error":{"code":-32000,"message":"missing trie node"}}', "RPC_ERROR")):
                rpc = RPC("http://127.0.0.1:1")
                with patch.object(rpc.opener, "open", return_value=Response(body)):
                    with self.assertRaisesRegex(UnknownData, expected):
                        rpc.call("eth_chainId", [])
                self.assertEqual(rpc.count, 1)

        def test_chain_and_hash(self):
            rpc = RPC("http://127.0.0.1:1")
            with patch.object(rpc, "call", return_value="0x1"):
                with self.assertRaisesRegex(UnknownData, "CHAIN_ID"):
                    identity(rpc, "0x1")
            header = {"number": "0x1", "hash": "0x" + "a" * 64, "timestamp": "0x1"}
            with patch.object(rpc, "call", side_effect=[hex(EXPECTED_CHAIN), header]):
                with self.assertRaisesRegex(UnknownData, "HASH_MISMATCH"):
                    identity(rpc, "0x1", "0x" + "b" * 64)

        def test_errors_are_not_reverts_or_zero(self):
            self.assertFalse(RPCError({"code": -32000, "message": "missing trie node"}).is_revert)
            self.assertTrue(RPCError({"code": 3, "message": "execution reverted", "data": "0xabcd"}).is_revert)
            with self.assertRaises(UnknownData):
                uint(None)

        def test_preexisting_funds(self):
            self.assertEqual(require_zero_funds("0x0", "0x0")["resource_balance"], 0)
            for balance, allowance in (("0x1", "0x0"), ("0x0", "0x1"), (None, "0x0")):
                with self.assertRaises(UnknownData):
                    require_zero_funds(balance, allowance)

        def test_release_encoding(self):
            data = release_data(1300)
            self.assertEqual(len(data), 2 + 8 + 4 * 64)
            self.assertEqual(int(data[10 + 64:10 + 128], 16), 96)
            self.assertEqual(int(data[-64:], 16), 0)

        def test_exact_transfer_failure(self):
            rpc = RPC("http://127.0.0.1:1")
            expected = error_string("TRANSFER_FROM_FAILED")
            self.assertEqual(expected, cast("calldata", "Error(string)", "TRANSFER_FROM_FAILED"))
            for payload, status in ((expected, "EXPECTED_REVERT"),
                    (error_string("OTHER_FAILURE"), "UNKNOWN_DATA"),
                    (expected + "00", "UNKNOWN_DATA"), ("0x08c379a0", "UNKNOWN_DATA")):
                with patch.object(rpc, "call", side_effect=RPCError({"code": 3, "data": payload})):
                    self.assertEqual(negative_call(rpc, SEED_RELEASER, 1300, "0x1", expected)["status"], status)

        def test_receipt_keeps_principal_outflow(self):
            tx_hash, block_hash = "0x" + "a" * 64, "0x" + "b" * 64
            executor, receiver = ZERO_CALLER.lower(), "0x" + "2" * 40
            sender = "0x" + "1" * 40
            resource, weth = "0x" + "3" * 40, "0x" + "4" * 40
            pinned = {"chain_id": EXPECTED_CHAIN, "block_number": 1, "block_hash": block_hash}
            common = {"blockNumber": "0x1", "blockHash": block_hash,
                      "from": sender, "to": executor}
            tx = dict(common, hash=tx_hash, value="0x0")

            def log(token, sender, recipient, amount, index):
                return {"transactionHash": tx_hash, "blockHash": block_hash, "blockNumber": "0x1",
                    "logIndex": hex(index), "address": token, "data": f"0x{amount:064x}",
                    "topics": [TRANSFER_TOPIC, f"0x{int(sender, 16):064x}", f"0x{int(recipient, 16):064x}"]}

            receipt = dict(common, transactionHash=tx_hash, status="0x1", gasUsed="0xa",
                effectiveGasPrice="0x3", logs=[log(resource, executor, SEED_RELEASER, 2000 * 10**18, 0),
                    log(weth, JAR, receiver, 6030343273975048165, 1)])
            result = parse_receipt(tx_hash, tx, receipt, pinned)
            self.assertEqual(result["sender"], sender)
            self.assertEqual(result["executor"], executor)
            self.assertNotEqual(result["sender"], result["executor"])
            self.assertEqual(result["executor_erc20_net_delta"][resource], -2000 * 10**18)
            self.assertEqual(result["executor_erc20_principal_outflows"][resource], 2000 * 10**18)
            self.assertEqual(result["jar_released_erc20_assets"][weth], 6030343273975048165)
            self.assertEqual(result["receipt_gas_cost_wei"], 30)
            self.assertIsNone(result["net_profit"])
            self.assertFalse(result["accepted_positive_EV"])
            self.assertFalse(result["jar_erc20_recipients_all_match_executor"])
            receipt["blockHash"] = "0x" + "c" * 64
            with self.assertRaisesRegex(UnknownData, "IDENTITY_MISMATCH"):
                parse_receipt(tx_hash, tx, receipt, pinned)

        def test_saved_real_reference_receipt(self):
            from pathlib import Path
            path = Path(__file__).resolve().parent.parent / "reports/rh_incremental_20261017/evidence.json"
            if not path.is_file():
                self.skipTest("Saved reference evidence is absent; no network replacement permitted")
            evidence = json.loads(path.read_text())
            tx_hash = "0xc9f65818e346e74e80f30ad8350c8f63e1c60ca0b0c315c9443ed40054f52614"
            probes = evidence["probes"]

            def saved(method, params):
                return next(p["result"] for p in probes if p.get("method") == method and p.get("params") == params)

            tx = saved("eth_getTransactionByHash", [tx_hash])
            receipt = saved("eth_getTransactionReceipt", [tx_hash])
            header = saved("eth_getBlockByNumber", [receipt["blockNumber"], False])
            pinned = {"chain_id": EXPECTED_CHAIN, "block_number": uint(header["number"]),
                      "block_hash": hash_value(header["hash"]), "block_timestamp": uint(header["timestamp"])}
            result = parse_receipt(tx_hash, tx, receipt, pinned)
            self.assertNotEqual(result["sender"], result["executor"])
            self.assertEqual(result["executor_erc20_net_delta"]["0xf177d86a28b520e3e396e4f3b96cd8e72d7dabd8"],
                             -2000000000000000000000)
            self.assertEqual(result["receipt_gas_cost_wei"], 324477995094000)
            self.assertEqual(len(result["jar_released_erc20_assets"]), 19)
            self.assertTrue(result["jar_erc20_recipients_all_match_executor"])
            self.assertIsNone(result["net_profit"])

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
    result = unittest.TestResult()
    suite.run(result)
    return {"status": "PASS" if result.wasSuccessful() else "FAIL", "tests": result.testsRun,
            "failures": len(result.failures), "errors": len(result.errors), "network_requests": 0,
            "skipped": len(result.skipped),
            "failed_tests": [str(test) + ": " + trace.strip().splitlines()[-1]
                             for test, trace in result.failures + result.errors]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("snapshot", "fork-negative", "receipt", "morpho-shadow",
                                               "overnight-b", "selftest"))
    parser.add_argument("--enabled", action="store_true", help="Explicitly enable bounded read-only networking")
    parser.add_argument("--rpc-env", help="Environment variable NAME holding the endpoint; never its value")
    parser.add_argument("--lan-node", action="store_true",
                        help="Explicitly enable authorized literal RFC1918 node reads at 0.05s minimum interval")
    parser.add_argument("--block", type=int)
    parser.add_argument("--expected-hash")
    parser.add_argument("--tx-hash", help="Transaction hash for read-only receipt evidence")
    parser.add_argument("--borrower", help="Explicit RH wwsNET-market borrower for one shadow observation")
    parser.add_argument("--budget", type=int, default=100)
    parser.add_argument("--out", help="Optional caller-owned JSON output path")
    parser.add_argument("--evidence", help="Existing evidence.json to update for overnight-b")
    parser.add_argument("--until-utc", help="Overnight deadline in ISO-8601 UTC, no more than 12 hours away")
    parser.add_argument("--index-chunks", type=int,
                        help="Offline/review mode: scan exactly N contiguous index chunks and exit")
    args = parser.parse_args()
    rpc = None
    output: dict[str, Any] = {"schema": "rh-incremental-probe/1", "command": args.command,
        "source_commit": SOURCE_COMMIT, "solmate_commit": SOLMATE_COMMIT,
        "accepted_positive_EV": False,
        "fees": "UNKNOWN_DATA"}
    try:
        if args.command == "selftest":
            output.update(selftest())
        elif not args.enabled:
            output.update(status="DISABLED", network_requests=0)
        else:
            if not args.rpc_env or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", args.rpc_env):
                raise UnknownData("RPC_ENV_NAME_REQUIRED")
            endpoint = os.environ.get(args.rpc_env)
            if not endpoint:
                raise UnknownData("RPC_ENV_MISSING")
            if args.block is not None and args.block < 0:
                raise UnknownData("INVALID_BLOCK")
            if args.expected_hash and not re.fullmatch(r"0x[0-9a-fA-F]{64}", args.expected_hash):
                raise UnknownData("INVALID_EXPECTED_HASH")
            if args.command == "overnight-b":
                if not args.lan_node or not args.evidence or not args.until_utc:
                    raise UnknownData("OVERNIGHT_B_REQUIRES_LAN_EVIDENCE_AND_DEADLINE")
                if args.index_chunks is not None and args.index_chunks < 1:
                    raise UnknownData("INVALID_INDEX_CHUNKS")
                deadline_utc, deadline_mono = parse_deadline(args.until_utc)
                existing = read_evidence(args.evidence).get("overnight_b", {})
                used = existing.get("request_usage", {}).get("requests", 0) if isinstance(existing, dict) else 0
                if not isinstance(used, int) or used < 0 or used >= OVERNIGHT_BUDGET:
                    raise UnknownData("OVERNIGHT_BUDGET_EXHAUSTED")
                rpc = RPC(endpoint, OVERNIGHT_BUDGET, interval=0.25, deadline=deadline_mono,
                          lan_node=True, overnight=True)
                output.update(overnight_b(rpc, args.evidence, deadline_utc, deadline_mono,
                                          args.index_chunks))
                output["rpc_usage"] = rpc.usage()
                output["budget_remaining"] = OVERNIGHT_BUDGET - rpc.count
                output["script_sha256"] = hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()
                rendered = json.dumps(output, indent=2, sort_keys=True) + "\n"
                if args.out:
                    with open(args.out, "x", encoding="utf-8") as handle:
                        handle.write(rendered)
                else:
                    sys.stdout.write(rendered)
                return 0 if output["status"] in {"INDEXED", "OBSERVED", "STOPPED"} else 2
            if args.command == "fork-negative" and args.block is None:
                raise UnknownData("EXPLICIT_PINNED_BLOCK_REQUIRED")
            rpc = RPC(endpoint, args.budget, interval=0.05 if args.lan_node else 4.0,
                      lan_node=args.lan_node)
            if args.command == "receipt":
                output.update(receipt_evidence(rpc, args.tx_hash))
            elif args.command == "morpho-shadow":
                output.update(morpho_shadow(rpc, args.borrower, args.block, args.expected_hash))
            elif args.command == "snapshot":
                output.update(snapshot(rpc, args.block, args.expected_hash))
            else:
                output.update(fork_negative(rpc, args.block, args.expected_hash))
    except UnknownData as error:
        output.update(status="UNKNOWN_DATA", reason=str(error))
    except Exception:
        output.update(status="UNKNOWN_DATA", reason="UNEXPECTED_LOCAL_ERROR")
    if rpc is not None:
        output["rpc_usage"] = rpc.usage()
    output["script_sha256"] = hashlib.sha256(open(__file__, "rb").read()).hexdigest()
    rendered = json.dumps(output, indent=2, sort_keys=True) + "\n"
    if args.out:
        with open(args.out, "x", encoding="utf-8") as handle:
            handle.write(rendered)
    else:
        sys.stdout.write(rendered)
    return 0 if output["status"] in {"PASS", "DISABLED", "OBSERVED", "SHADOW_OBSERVED", "REFERENCE_OBSERVED",
                                    "EXPECTED_NEGATIVES_OBSERVED"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
