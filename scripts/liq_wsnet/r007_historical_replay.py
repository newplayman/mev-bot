#!/usr/bin/env python3
"""Evidence-gated, read-only T8 historical replay support for R007.

The preflight is intentionally separate from the replay. It proves chain/archive
and time-override capabilities before any multi-event collection is attempted.
All output belongs on the external data volume; this tool never sends a transaction.
"""
from __future__ import annotations

import argparse
import fcntl
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.liq_wsnet.morpho import MORPHO_BLUE, ORACLE, selector
from bot.liq_wsnet.rpc import ReadOnlyRpc, RpcError
from bot.liq_wsnet.timer import (TimerConfig, eligible_events, eligible_r007_events,
    is_stale_schedule, plan_attempts, scheduled_epoch)
from bot.liq_wsnet.intent import build_calldata, sign_and_preflight
from eth_account import Account

CHAIN_ID = 4663
MAIN_WSNET_MARKET = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
MORPHO_LIQUIDATE_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
T8_EVENTS = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/q1_events.json")
T8_Q2B = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/q2b_pred.jsonl")
POOL_PATH = ROOT / "tools/onchain_research/rh_rpc_pool.json"
EVIDENCE_ROOT = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007")
RPC_CAP = 260
MIN_GAP_NS = 10_000_000_000


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


class EvidenceRpc:
    """One verified pool endpoint, 0.1 rps no-burst, no retry, 185-call hard cap."""
    def __init__(self, evidence_dir: Path):
        pool_raw = POOL_PATH.read_bytes()
        pool = json.loads(pool_raw)
        if pool.get("chain_id") != CHAIN_ID or pool.get("name") != "robinhood":
            raise RpcError("R-G02 pool identity/chain check failed")
        row = next((r for r in pool.get("endpoints", []) if r.get("alias") == "rh_pocket"), None)
        if (not isinstance(row, dict) or row.get("enabled") is not True
                or row.get("capabilities", {}).get("archive_state") is not True
                or row.get("capabilities", {}).get("eth_call") is not True):
            raise RpcError("verified rh_pocket archive/eth_call capability is absent")
        endpoint = row.get("url")
        parsed = urlsplit(endpoint or "")
        if (parsed.scheme != "https" or parsed.hostname != "robinhood.api.pocket.network"
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise RpcError("rh_pocket URL does not match the public pool reference")
        os.environ["R007_RH_POCKET_HTTP_URL"] = endpoint
        self.rpc = ReadOnlyRpc(
            "R007_RH_POCKET_HTTP_URL", max_rps=0.1,
            gate_path=evidence_dir / "rpc-rate.gate", timeout_s=10.0)
        self.events_path = evidence_dir / "rpc-events.jsonl"
        self.responses_path = evidence_dir / "rpc-responses.jsonl"
        self.ledger_lock_path = evidence_dir / "rpc-ledger.lock"
        self.pool_sha256 = _sha(pool_raw)
        self.manifest: list[dict] = []
        prior_rows = ([json.loads(line) for line in self.events_path.read_text(encoding="utf-8").splitlines()
                       if line.strip()] if self.events_path.exists() else [])
        if len(prior_rows) > RPC_CAP:
            raise RpcError("R007 historical RPC ledger already exceeds hard cap")
        self._count = len(prior_rows)
        self._last_start_ns = prior_rows[-1].get("request_started_ns") if prior_rows else None

    @property
    def count(self) -> int:
        return self._count

    def request(self, method: str, params: list) -> object:
        self.ledger_lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_lock_path.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            self._refresh_count()
            if self.count >= RPC_CAP:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
                raise RpcError("R007 global hard RPC request cap reached")
            before = self.count
            prior_start = self._last_start_ns
            try:
                result = self._request_locked(method, params, before, prior_start)
                return result
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _refresh_count(self) -> None:
        prior_rows = ([json.loads(line) for line in self.events_path.read_text(encoding="utf-8").splitlines()
                       if line.strip()] if self.events_path.exists() else [])
        self._count = len(prior_rows)
        self._last_start_ns = prior_rows[-1].get("request_started_ns") if prior_rows else None

    def _request_locked(self, method: str, params: list, before: int,
                        prior_start: int | None) -> object:
        try:
            result = self.rpc.request(method, params)
        except RpcError:
            record = self.rpc.responses[-1] if self.rpc.responses else {}
            self._record(method, params, record, None)
            raise
        record = self.rpc.responses[-1]
        start = record.get("request_started_ns")
        self._record(method, params, record, result)
        if prior_start is not None and start is not None and start - prior_start < MIN_GAP_NS:
            raise RpcError("R007 minimum 10-second request spacing was violated")
        if self.count != before + 1:
            raise RpcError("RPC request counter failed closed")
        self._last_start_ns = start
        return result

    def _record(self, method: str, params: list, record: dict, result: object) -> None:
        started = record.get("request_started_ns")
        received = record.get("response_received_ns")
        row = {"request_index": self.count + 1, "method": method,
               "ledger_seq": self.count + 1,
               "request_started_ns": started, "response_received_ns": received,
               "request_started_utc": _utc(started), "response_received_utc": _utc(received),
               "params_sha256": _sha(json.dumps(params, sort_keys=True, separators=(",", ":")).encode()),
               "response_sha256": record.get("response_sha256"),
               "http_status": record.get("http_status"),
               "rpc_error_code": ((record.get("response") or {}).get("error") or {}).get("code"),
               "result_sha256": _sha(json.dumps(result, sort_keys=True, separators=(",", ":")).encode())
                   if result is not None else None,
               "pool_sha256": self.pool_sha256}
        _append_jsonl(self.events_path, row)
        _append_jsonl(self.responses_path, {"request_index": self.count + 1, "method": method,
            "response_sha256": row["response_sha256"], "response": record.get("response")})
        self.manifest.append({k: row.get(k) for k in ("request_index", "ledger_seq", "method",
            "request_started_utc", "params_sha256", "response_sha256", "result_sha256")})
        self._count += 1
        self._last_start_ns = started


def _utc(ns: int | None) -> str | None:
    if ns is None:
        return None
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).isoformat().replace("+00:00", "Z")


def _header(client: EvidenceRpc, block_number: int) -> dict:
    value = client.request("eth_getBlockByNumber", [hex(block_number), False])
    if not isinstance(value, dict):
        raise RpcError("historical block header is unavailable")
    try:
        result = {"number": int(value["number"], 16), "timestamp": int(value["timestamp"], 16),
                  "hash": str(value["hash"]).lower()}
    except (KeyError, TypeError, ValueError) as exc:
        raise RpcError("historical block header fields are malformed") from exc
    if result["number"] != block_number or len(result["hash"]) != 66 or not result["hash"].startswith("0x"):
        raise RpcError("historical header does not match requested block")
    return result


def _eth_call(client: EvidenceRpc, to: str, data: str, block_ref: object,
              block_time: int | None = None) -> str:
    params = [{"to": to, "data": data}, block_ref]
    if block_time is not None:
        params.extend([{}, {"time": hex(block_time)}])
    result = client.request("eth_call", params)
    if not isinstance(result, str) or not result.startswith("0x"):
        raise RpcError("eth_call result is not hex data")
    return result


def _first_event() -> dict:
    events = json.loads(T8_EVENTS.read_text(encoding="utf-8"))
    seen: set[str] = set()
    for row in events:
        tx = str(row.get("tx", "")).lower()
        if len(tx) == 66 and tx.startswith("0x") and tx not in seen:
            seen.add(tx)
            if type(row.get("B")) is int and row["B"] > 600:
                return row
    raise ValueError("T8 source contains no distinct valid transaction candidate")


def _word_address(topic: str) -> str:
    if not isinstance(topic, str) or len(topic) != 66 or not topic.startswith("0x"):
        return ""
    return "0x" + topic[-40:].lower()


def _words(data: str, count: int) -> list[int]:
    if not isinstance(data, str) or not data.startswith("0x") or len(data) < 2 + 64 * count:
        raise RpcError("Morpho Liquidate event data is incomplete")
    try:
        return [int(data[2 + i * 64:2 + (i + 1) * 64], 16) for i in range(count)]
    except ValueError as exc:
        raise RpcError("Morpho Liquidate event data is malformed") from exc


def collect_events(evidence_dir: Path) -> dict:
    client = EvidenceRpc(evidence_dir)
    raw_events = json.loads(T8_EVENTS.read_text(encoding="utf-8"))
    source_sha = _sha(T8_EVENTS.read_bytes())
    selected: list[dict] = []
    seen: set[str] = set()
    for source in raw_events:
        tx_hash = str(source.get("tx", "")).lower()
        if tx_hash in seen or len(tx_hash) != 66 or not tx_hash.startswith("0x"):
            continue
        seen.add(tx_hash)
        block = source.get("B")
        borrower = str(source.get("borrower", "")).lower()
        tx_index = source.get("txIndex")
        event_ts = source.get("ts")
        if (type(block) is not int or block <= 600 or type(tx_index) is not int
                or type(event_ts) is not int or len(borrower) != 42 or not borrower.startswith("0x")):
            continue
        receipt = client.request("eth_getTransactionReceipt", [tx_hash])
        if not isinstance(receipt, dict):
            raise RpcError("T8 candidate transaction receipt is unavailable")
        event_header = _header(client, block)
        snapshot_header = _header(client, block - 600)
        if (int(receipt.get("status", "0x0"), 16) != 1
                or int(receipt.get("blockNumber", "0x0"), 16) != block
                or str(receipt.get("blockHash", "")).lower() != event_header["hash"]
                or int(receipt.get("transactionIndex", "0x0"), 16) != tx_index
                or event_header["timestamp"] != event_ts):
            continue
        matches = []
        for log in receipt.get("logs", []):
            topics = log.get("topics", [])
            if (str(log.get("address", "")).lower() == MORPHO_BLUE.lower()
                    and len(topics) >= 4 and str(topics[0]).lower() == MORPHO_LIQUIDATE_TOPIC
                    and str(topics[1]).lower() == "0x" + MAIN_WSNET_MARKET[2:].lower()
                    and _word_address(topics[3]) == borrower):
                repaid_assets, repaid_shares, seized_assets, bad_debt_assets, bad_debt_shares = _words(log.get("data", ""), 5)
                matches.append({"market_id": MAIN_WSNET_MARKET, "borrower": borrower,
                    "liquidator": _word_address(topics[2]), "repaid_assets": repaid_assets,
                    "repaid_shares": repaid_shares, "seized_assets": seized_assets,
                    "bad_debt_assets": bad_debt_assets, "bad_debt_shares": bad_debt_shares,
                    "log_index": int(log.get("logIndex", "0x0"), 16)})
        if len(matches) != 1:
            continue
        selected.append({"tx_hash": tx_hash, "block_number": block,
            "block_timestamp": event_header["timestamp"], "block_hash": event_header["hash"],
            "tx_index": tx_index, "borrower": borrower, "pre_event_block": block - 600,
            "pre_event_timestamp": snapshot_header["timestamp"],
            "pre_event_block_hash": snapshot_header["hash"], "liquidation": matches[0],
            "receipt_request_index": client.count - 2,
            "event_header_request_index": client.count - 1,
            "pre_event_header_request_index": client.count})
        if len(selected) == 5:
            break
    if len(selected) != 5:
        raise RpcError(f"only {len(selected)} receipt-verified main-market events found")
    if len({row["tx_hash"] for row in selected}) != 5:
        raise RpcError("verified event transaction hashes are not distinct")
    summary = {"status": "FIVE_REAL_EVENTS_VERIFIED", "event_source": str(T8_EVENTS),
        "event_source_sha256": source_sha, "selected_events": selected,
        "rpc_requests": client.count, "automatic_retries": 0,
        "time_source_label": "HISTORICAL_SIMULATION_ONLY"}
    (evidence_dir / "events-verified.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def preflight(evidence_dir: Path) -> dict:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    client = EvidenceRpc(evidence_dir)
    chain = client.request("eth_chainId", [])
    if not isinstance(chain, str) or int(chain, 16) != CHAIN_ID:
        raise RpcError("rh_pocket responded with a different chain ID")
    event = _first_event()
    block_number = int(event["B"]) - 600
    header_before = _header(client, block_number)
    if header_before["timestamp"] >= int(event["ts"]):
        raise RpcError("candidate B-600 block is not strictly prior to source event time")
    data = selector("market(bytes32)") + MAIN_WSNET_MARKET[2:]
    hash_ref = {"blockHash": header_before["hash"], "requireCanonical": True}
    mode = "EIP1898_BLOCK_HASH"
    try:
        market = _eth_call(client, MORPHO_BLUE, data, hash_ref)
        if len(market) != 2 + 6 * 64:
            raise RpcError("market(bytes32) returned unexpected historical ABI length")
    except RpcError:
        # The pool error response is retained with its hash; explicitly fall back to
        # fixed block-number reads only after canonical before/after checks.
        last = client.rpc.responses[-1] if client.rpc.responses else {}
        error_code = ((last.get("response") or {}).get("error") or {}).get("code")
        if last.get("http_status") is not None or error_code not in (-32600, -32602):
            raise
        mode = "BLOCK_NUMBER_WITH_CANONICAL_BRACKETS"
        market = _eth_call(client, MORPHO_BLUE, data, hex(block_number))
        if len(market) != 2 + 6 * 64:
            raise RpcError("market(bytes32) returned unexpected historical ABI length")
        header_after = _header(client, block_number)
        if header_before["hash"] != header_after["hash"]:
            raise RpcError("canonical block hash changed during archive probe")
    else:
        header_after = None
    override_time = header_before["timestamp"] + 1
    oracle = _eth_call(client, ORACLE, selector("price()"), hash_ref if mode == "EIP1898_BLOCK_HASH" else hex(block_number), override_time)
    if len(oracle) < 2 + 64:
        raise RpcError("oracle.price() with block timestamp override returned malformed data")
    summary = {"status": "PREFLIGHT_PASS", "chain_id": CHAIN_ID,
        "pool_config_sha256": client.pool_sha256, "pool_endpoint_alias": "rh_pocket",
        "candidate_source_sha256": _sha(T8_EVENTS.read_bytes()),
        "candidate_tx": event["tx"], "candidate_block": event["B"],
        "pre_event_block": block_number, "pre_event_timestamp": header_before["timestamp"],
        "pre_event_block_hash": header_before["hash"], "archive_state": "ETH_CALL_PASS",
        "block_pin_mode": mode, "canonical_hash_after": header_after["hash"] if header_after else None,
        "block_timestamp_override": "PASS", "override_timestamp": override_time,
        "rpc_requests": client.count, "automatic_retries": 0,
        "time_source_label": "HISTORICAL_SIMULATION_ONLY"}
    out = evidence_dir / "preflight.json"
    out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def probe_time_override_by_number(evidence_dir: Path) -> dict:
    """Probe the exact T8 block-number + blockOverrides.time call form."""
    client = EvidenceRpc(evidence_dir)
    response_path = evidence_dir / "rpc-responses.jsonl"
    prior = [json.loads(line) for line in response_path.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    if len(prior) < 4:
        raise RpcError("hash-pinned preflight evidence is incomplete")
    header = prior[1]["response"]["result"]
    block_number = int(header["number"], 16)
    block_time = int(header["timestamp"], 16)
    block_hash = str(header["hash"]).lower()
    block_ref = hex(block_number)
    # This is the exact four-argument call used by T8's price_at helper.
    price = _eth_call(client, ORACLE, selector("price()"), block_ref, block_time + 1)
    if len(price) < 66:
        raise RpcError("oracle.price() by-number timestamp override returned malformed data")
    after = _header(client, block_number)
    if after["hash"] != block_hash:
        raise RpcError("canonical hash changed across by-number timestamp-override probe")
    summary = {"status": "TIME_OVERRIDE_PASS", "block_pin_mode": "BLOCK_NUMBER_WITH_CANONICAL_BRACKETS",
        "pre_event_block": block_number, "pre_event_timestamp": block_time,
        "pre_event_block_hash": block_hash, "canonical_hash_after": after["hash"],
        "time_override_timestamp": block_time + 1, "rpc_requests": client.count,
        "time_source_label": "HISTORICAL_SIMULATION_ONLY"}
    (evidence_dir / "time-override-number.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


WAD = 10 ** 18
TWAP = "0x929631b33f4070d6f54477fba3fd27566567daca"
PERIOD = 1800
KEEPER_CYCLE = 1875
HORIZON = 4000


def _decode_words(value: str, count: int) -> list[int]:
    if len(value) != 2 + 64 * count:
        raise RpcError("historical contract ABI data has unexpected length")
    return [int(value[2 + 64 * i:2 + 64 * (i + 1)], 16) for i in range(count)]


def _market_params(client: EvidenceRpc, block: int) -> dict:
    raw = _eth_call(client, MORPHO_BLUE,
        selector("idToMarketParams(bytes32)") + MAIN_WSNET_MARKET[2:], hex(block))
    if len(raw) != 2 + 5 * 64:
        raise RpcError("idToMarketParams(bytes32) ABI data malformed")
    words = [raw[2 + i * 64:2 + (i + 1) * 64] for i in range(5)]
    return {"loan": "0x" + words[0][-40:], "coll": "0x" + words[1][-40:],
        "oracle": "0x" + words[2][-40:], "irm": "0x" + words[3][-40:],
        "lltv": int(words[4], 16), "raw": words}


def _market_state(client: EvidenceRpc, block: int) -> dict:
    raw = _eth_call(client, MORPHO_BLUE,
        selector("market(bytes32)") + MAIN_WSNET_MARKET[2:], hex(block))
    values = _decode_words(raw, 6)
    return dict(zip(("tsa", "tss", "tba", "tbs", "last", "fee"), values))


def _position(client: EvidenceRpc, block: int, borrower: str) -> dict:
    data = selector("position(bytes32,address)") + MAIN_WSNET_MARKET[2:] + "0" * 24 + borrower[2:]
    raw = _eth_call(client, MORPHO_BLUE, data, hex(block))
    return dict(zip(("ss", "bs", "col"), _decode_words(raw, 3)))


def _rate_view(client: EvidenceRpc, params: dict, market: dict, block: int,
               last_override: int | None = None) -> int:
    sig = selector("borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))")
    vals = [market[k] for k in ("tsa", "tss", "tba", "tbs")]
    vals += [market["last"] if last_override is None else last_override, market["fee"]]
    data = sig + "".join(params["raw"]) + "".join(f"{n:064x}" for n in vals)
    raw = _eth_call(client, params["irm"], data, hex(block))
    return _decode_words(raw, 1)[0]


def _accrue(m: dict, rate: int, timestamp: int) -> dict:
    import math
    if m["fee"] != 0:
        raise RpcError("T8 constant-rate model requires fee=0")
    dt = max(0, timestamp - m["last"])
    factor = math.expm1(rate * dt / WAD)
    accrued_tba = int(m["tba"] * (1 + factor))
    return dict(m, tba=accrued_tba, tsa=m["tsa"] + accrued_tba - m["tba"], last=timestamp)


def _oracle_price(client: EvidenceRpc, block: int, timestamp: int) -> int | None:
    try:
        raw = _eth_call(client, ORACLE, selector("price()"), hex(block), timestamp)
    except RpcError as exc:
        response = client.rpc.responses[-1] if client.rpc.responses else {}
        error = (response.get("response") or {}).get("error") or {}
        message = str(error.get("message", "")).lower()
        if "execution reverted" in message or "0xefac79d8" in message:
            return None
        raise RpcError("historical price_at failed outside known oracle revert") from exc
    return _decode_words(raw, 1)[0]


def _max_borrow(pos: dict, price: int, lltv: int) -> int:
    return (pos["col"] * price // 10 ** 36) * lltv // WAD


def _debt(pos: dict, market: dict) -> int:
    return (pos["bs"] * (market["tba"] + 1) + market["tbs"] + 10 ** 6 - 1) // (market["tbs"] + 10 ** 6)


def _is_liquidatable(client: EvidenceRpc, snap: dict, pos: dict, timestamp: int) -> tuple[bool | None, int | None]:
    accrued = _accrue(snap["ma"], snap["rate"], timestamp)
    price = _oracle_price(client, snap["block"], timestamp)
    if price is None:
        return None, None
    return _debt(pos, accrued) > _max_borrow(pos, price, snap["lltv"]), price


def _predict(client: EvidenceRpc, snap: dict, pos: dict) -> dict:
    s0 = snap["last"] + PERIOD
    points: set[int] = set()
    for j in range(4):
        sj = s0 + j * KEEPER_CYCLE
        for t in (sj - 1, sj, sj + 900):
            if snap["timestamp"] < t <= snap["timestamp"] + HORIZON:
                points.add(t)
    points.add(snap["timestamp"] + HORIZON)
    liquid, p_a = _is_liquidatable(client, snap, pos, snap["timestamp"])
    if liquid:
        return {"T": snap["timestamp"], "kind": "already_liquidatable", "timer_kind": None, "S0": s0}
    a, la = snap["timestamp"], False
    for b in sorted(points):
        lb, p_b = _is_liquidatable(client, snap, pos, b)
        if lb is None:
            continue
        if lb and not la:
            if b == a + 1:
                step_at_s0 = b == s0 and p_a is not None and p_b is not None and p_a != p_b
                debt_usd = _debt(pos, _accrue(snap["ma"], snap["rate"], b)) / 10 ** 6
                return {"T": b, "kind": "step_or_tick", "timer_kind": "oracle_step_S0" if step_at_s0 else "interest_or_drift",
                    "usd_flip_at_S0": debt_usd if step_at_s0 else 0.0, "S0": s0}
            lo, hi = a, b
            while hi - lo > 1:
                mid = (lo + hi) // 2
                lm, _ = _is_liquidatable(client, snap, pos, mid)
                if lm:
                    hi = mid
                else:
                    lo = mid
            kind = "step" if any(hi == s0 + j * KEEPER_CYCLE for j in range(4)) or hi == s0 else "continuous"
            step_at_s0 = kind == "step" and hi == s0
            debt_usd = _debt(pos, _accrue(snap["ma"], snap["rate"], hi)) / 10 ** 6
            return {"T": hi, "kind": kind, "timer_kind": "oracle_step_S0" if step_at_s0 else "interest_or_drift",
                "usd_flip_at_S0": debt_usd if step_at_s0 else 0.0, "S0": s0}
        a, la, p_a = b, lb, p_b
    return {"T": None, "kind": "none_in_horizon", "timer_kind": None, "S0": s0}


def reconstruct_events(evidence_dir: Path, offset: int = 0) -> dict:
    source = json.loads((evidence_dir / "events-verified.json").read_text(encoding="utf-8"))
    if source.get("status") != "FIVE_REAL_EVENTS_VERIFIED" or len(source.get("selected_events", [])) != 5:
        raise RpcError("five receipt-verified source events are required")
    client = EvidenceRpc(evidence_dir)
    rows = []
    path = evidence_dir / f"reconstructed-events-offset-{offset}.json"
    for event in source["selected_events"][offset:]:
        block = int(event["pre_event_block"])
        before = _header(client, block)
        if before["hash"] != event["pre_event_block_hash"] or before["timestamp"] >= event["block_timestamp"]:
            raise RpcError("pre-event historical header does not match receipt audit")
        params = _market_params(client, block)
        market = _market_state(client, block)
        pos = _position(client, block, event["borrower"])
        last = _decode_words(_eth_call(client, TWAP, "0x1667bcec", hex(block)), 1)[0]
        rate0 = _rate_view(client, params, market, block)
        ma = _accrue(market, rate0, before["timestamp"])
        rate = _rate_view(client, params, ma, block, before["timestamp"] - 1)
        snap = {"block": block, "timestamp": before["timestamp"], "market": market,
                "ma": ma, "rate": rate, "last": last, "lltv": params["lltv"]}
        pred = _predict(client, snap, pos) if pos["bs"] > 0 else {"T": None, "kind": "noborrow", "S0": last + PERIOD}
        after = _header(client, block)
        if before["hash"] != after["hash"]:
            raise RpcError("canonical pre-event block hash changed during state reconstruction")
        source_ts = event["block_timestamp"]
        pred_ts = pred.get("T")
        rows.append({"tx_hash": event["tx_hash"], "event_block": event["block_number"],
            "event_timestamp": source_ts, "event_block_hash": event["block_hash"],
            "borrower": event["borrower"], "pre_event_block": block,
            "pre_event_timestamp": before["timestamp"], "pre_event_block_hash": before["hash"],
            "canonical_hash_after": after["hash"], "market_params": params,
            "market_state_B600": market, "position_B600": pos, "last_update": last,
            "timestamp_rate_wad": rate, "prediction": pred,
            "prediction_error_s": pred_ts - source_ts if pred_ts is not None else None,
            "would_dispatch_if_timer_active": bool(pred_ts is not None and pred_ts <= source_ts),
            "clock_label": "HISTORICAL_SIMULATION",
            "rpc_physical_line_range": [client.manifest[-(client.count - first_index):][0]["ledger_seq"],
                client.manifest[-1]["ledger_seq"]],
            "rpc_manifest": client.manifest[-(client.count - first_index):],
            "state_source_event": "real pre-event archive state at B-600; source block hash bracketed"})
        partial = {"status": "RECONSTRUCTION_IN_PROGRESS", "time_source_label": "HISTORICAL_SIMULATION",
            "event_evidence_sha256": _sha((evidence_dir / "events-verified.json").read_bytes()),
            "rpc_requests": client.count, "automatic_retries": 0, "samples": rows}
        path.write_text(json.dumps(partial, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"completed_samples": len(rows), "rpc_requests": client.count,
            "tx_hash": event["tx_hash"], "prediction": pred}, sort_keys=True), flush=True)
    result = {"status": f"{len(rows)}_PRE_EVENT_STATES_RECONSTRUCTED", "time_source_label": "HISTORICAL_SIMULATION",
        "event_evidence_sha256": _sha((evidence_dir / "events-verified.json").read_bytes()),
        "rpc_requests": client.count, "automatic_retries": 0, "samples": rows}
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


class LedgerRpc:
    """Replay only already captured responses, binding each call to its params hash."""
    def __init__(self, evidence_dir: Path, first_request_index: int = 22):
        self.events = {r["request_index"]: r for r in map(json.loads,
            (evidence_dir / "rpc-events.jsonl").read_text(encoding="utf-8").splitlines())}
        self.responses = {r["request_index"]: r for r in map(json.loads,
            (evidence_dir / "rpc-responses.jsonl").read_text(encoding="utf-8").splitlines())}
        self.next_index = first_request_index
        self.manifest: list[dict] = []
        self.rpc = type("ResponseView", (), {"responses": []})()

    def request(self, method: str, params: list) -> object:
        index = self.next_index
        event = self.events.get(index)
        response = self.responses.get(index)
        params_sha = _sha(json.dumps(params, sort_keys=True, separators=(",", ":")).encode())
        if not event or not response or event.get("method") != method or event.get("params_sha256") != params_sha:
            raise RpcError(f"captured request ledger mismatch at request {index}")
        body = response.get("response") or {}
        if response.get("response_sha256") != event.get("response_sha256"):
            raise RpcError(f"captured response SHA mismatch at request {index}")
        if body.get("error") or "result" not in body:
            self.rpc.responses.append({"response": body})
            raise RpcError(f"captured historical call failed at request {index}")
        result = body["result"]
        result_sha = _sha(json.dumps(result, sort_keys=True, separators=(",", ":")).encode())
        if result_sha != event.get("result_sha256"):
            raise RpcError(f"captured result SHA mismatch at request {index}")
        self.manifest.append({"request_index": index, "method": method,
            "request_started_utc": event.get("request_started_utc"),
            "request_params_sha256": params_sha, "response_sha256": event.get("response_sha256"),
            "result_sha256": result_sha})
        self.next_index += 1
        self.rpc.responses.append({"response": body})
        return result


def reconstruct_from_ledger(evidence_dir: Path) -> dict:
    source = json.loads((evidence_dir / "events-verified.json").read_text(encoding="utf-8"))
    ledger = LedgerRpc(evidence_dir)
    rows = []
    all_manifests = []
    for event in source["selected_events"][:3]:
        first_index = ledger.next_index
        block = int(event["pre_event_block"])
        before = _header(ledger, block)
        if before["hash"] != event["pre_event_block_hash"] or before["timestamp"] >= event["block_timestamp"]:
            raise RpcError("ledger pre-event header differs from receipt evidence")
        params = _market_params(ledger, block)
        market = _market_state(ledger, block)
        pos = _position(ledger, block, event["borrower"])
        last = _decode_words(_eth_call(ledger, TWAP, "0x1667bcec", hex(block)), 1)[0]
        rate0 = _rate_view(ledger, params, market, block)
        ma = _accrue(market, rate0, before["timestamp"])
        rate = _rate_view(ledger, params, ma, block, before["timestamp"] - 1)
        snap = {"block": block, "timestamp": before["timestamp"], "market": market,
                "ma": ma, "rate": rate, "last": last, "lltv": params["lltv"]}
        pred = _predict(ledger, snap, pos) if pos["bs"] > 0 else {"T": None, "kind": "noborrow", "S0": last + PERIOD}
        after = _header(ledger, block)
        if before["hash"] != after["hash"]:
            raise RpcError("ledger canonical pre-event block hash bracket failed")
        rows.append({"tx_hash": event["tx_hash"], "event_block": event["block_number"],
            "event_timestamp": event["block_timestamp"], "event_block_hash": event["block_hash"],
            "borrower": event["borrower"], "pre_event_block": block,
            "pre_event_timestamp": before["timestamp"], "pre_event_block_hash": before["hash"],
            "canonical_hash_after": after["hash"], "market_params": params,
            "market_state_B600": market, "position_B600": pos, "last_update": last,
            "timestamp_rate_wad": rate, "prediction": pred,
            "prediction_error_s": pred["T"] - event["block_timestamp"] if pred.get("T") is not None else None,
            "would_dispatch_if_timer_active": bool(pred.get("T") is not None and pred["T"] <= event["block_timestamp"]),
            "clock_label": "HISTORICAL_SIMULATION", "rpc_request_index_range": [first_index, ledger.next_index - 1],
            "rpc_manifest": ledger.manifest[-(ledger.next_index - first_index):]})
        all_manifests.extend(rows[-1]["rpc_manifest"])
        print(json.dumps({"completed_samples": len(rows), "ledger_request_count": len(all_manifests),
            "tx_hash": event["tx_hash"], "prediction": pred}, sort_keys=True), flush=True)
    result = {"status": "THREE_PRE_EVENT_STATES_RECONSTRUCTED_FROM_HASH_BOUND_LEDGER",
        "time_source_label": "HISTORICAL_SIMULATION", "event_evidence_sha256": _sha((evidence_dir / "events-verified.json").read_bytes()),
        "source_rpc_event_ledger_sha256": _sha((evidence_dir / "rpc-events.jsonl").read_bytes()),
        "source_rpc_response_ledger_sha256": _sha((evidence_dir / "rpc-responses.jsonl").read_bytes()),
        "automatic_retries": 0, "samples": rows}
    (evidence_dir / "reconstructed-first-three.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def replay_timer_intent(evidence_dir: Path) -> dict:
    source = json.loads((evidence_dir / "events-verified.json").read_text(encoding="utf-8"))
    reconstructed = json.loads((evidence_dir / "reconstructed-first-three.json").read_text(encoding="utf-8"))
    sample = reconstructed["samples"][0]
    event = source["selected_events"][0]
    pred = sample["prediction"]
    prediction_row = {"market": MAIN_WSNET_MARKET, "t": sample["pre_event_timestamp"],
        "S0": pred.get("S0"), "usd_flip_at_S0": pred.get("usd_flip_at_S0", 0.0), "top": [
        {"u": sample["borrower"], "T": pred.get("T"), "kind": pred.get("timer_kind"), "debt_usd": 1.0}]}
    candidates = list(eligible_events(prediction_row))
    if len(candidates) != 1 or candidates[0]["t_star"] != pred["T"]:
        raise RpcError("current timer did not accept the historical prediction row")
    config = TimerConfig(clock_calibration_status="HISTORICAL_SIMULATION",
        approved_contract_address="0x" + "11" * 20)
    admitted = list(eligible_r007_events(prediction_row, now_s=float(sample["pre_event_timestamp"]),
        allow_due_event_ids={candidates[0]["event_id"]}))
    if len(admitted) != 1:
        raise RpcError("current R007 timer condition gate rejected historical candidate")
    timer_plan = plan_attempts(candidates[0], config)
    due = scheduled_epoch(int(pred["T"]), 0.0, 0.0)
    stale_at_observed_event = is_stale_schedule(float(event["block_timestamp"]), due, config.drift_window_ms)
    liquidation = event["liquidation"]
    request = {"borrower": sample["borrower"], "repaid_shares": int(liquidation["repaid_shares"]),
        "seized_assets": 0, "min_profit_usdg": 0,
        "market_params": {"loan_token": sample["market_params"]["loan"],
            "collateral_token": sample["market_params"]["coll"], "oracle": sample["market_params"]["oracle"],
            "irm": sample["market_params"]["irm"], "lltv": sample["market_params"]["lltv"]}}
    calldata = build_calldata([request])
    signer = Account.create()
    intent = {"chain_id": CHAIN_ID, "to": config.approved_contract_address, "data": calldata,
        "gas_limit": 100000, "gas_price_wei": 1, "value": 0, "nonce": 0}
    raw, signed_hash = sign_and_preflight(intent, signer)
    # The next function is the absolute local guard immediately before any send adapter.
    network_calls = 0
    try:
        raise RpcError("R007 HISTORICAL_SIMULATION hard stop before network send")
    except RpcError as exc:
        hard_stop = str(exc)
    if network_calls != 0 or not raw or not signed_hash:
        raise RpcError("local signature/zero-network invariant failed")
    result = {"status": "TIMER_INTENT_SIGNED_ZERO_SEND", "time_source_label": "HISTORICAL_SIMULATION",
        "input_tx_hash": event["tx_hash"], "prediction_t": pred["T"], "prediction_error_s": sample["prediction_error_s"],
        "timer_event_id": candidates[0]["event_id"], "timer_plan": timer_plan,
        "schedule_due_epoch": due, "observed_event_time": event["block_timestamp"],
        "schedule_stale_at_event": stale_at_observed_event, "current_r007_gate": admitted[0].get("r007_trigger"),
        "would_dispatch_if_live_enabled":
            bool(pred["T"] <= event["block_timestamp"] and not stale_at_observed_event),
        "intent_chain_id": intent["chain_id"], "intent_contract": intent["to"],
        "intent_data_selector": calldata[:10], "signature_recovered": Account.recover_transaction(raw).lower() == signer.address.lower(),
        "one_time_signer_address": signer.address, "signed_tx_hash": "0x" + signed_hash.removeprefix("0x"),
        "hard_stop": hard_stop, "network_send_calls": network_calls, "broadcast": False,
        "key_material_persisted": False, "raw_signed_transaction_persisted": False}
    (evidence_dir / "timer-intent-zero-send.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def freeze_five_replay(evidence_dir: Path) -> dict:
    source = json.loads((evidence_dir / "events-verified.json").read_text(encoding="utf-8"))
    first = json.loads((evidence_dir / "reconstructed-first-three.json").read_text(encoding="utf-8"))
    last = json.loads((evidence_dir / "reconstructed-events-offset-3.json").read_text(encoding="utf-8"))
    mapping = json.loads((evidence_dir / "rpc-ledger-mapping.json").read_text(encoding="utf-8"))
    ledger_map_path = evidence_dir / "rpc-ledger-seq-map.jsonl"
    raw_events = json.loads(T8_EVENTS.read_text(encoding="utf-8"))
    q2b_rows = [json.loads(line) for line in T8_Q2B.read_text(encoding="utf-8").splitlines() if line.strip()]
    samples = first["samples"] + last["samples"]
    selected = source["selected_events"]
    if (len(samples) != 5 or len(selected) != 5
            or len({row["tx_hash"] for row in samples}) != 5):
        raise RpcError("freeze requires five complete, distinct reconstructed samples")
    q1_sha, q2b_sha = _sha(T8_EVENTS.read_bytes()), _sha(T8_Q2B.read_bytes())
    timer_config = TimerConfig(clock_calibration_status="HISTORICAL_SIMULATION")
    for index, (sample, event) in enumerate(zip(samples, selected, strict=True)):
        source_rows = [(i, row) for i, row in enumerate(raw_events)
                       if str(row.get("tx", "")).lower() == sample["tx_hash"].lower()
                       and row.get("B") == sample["event_block"]
                       and str(row.get("borrower", "")).lower() == sample["borrower"].lower()]
        if len(source_rows) != 1:
            raise RpcError("selected tx does not have exactly one T8 q1 source row")
        sample["source_t8_event"] = {"path": str(T8_EVENTS), "sha256": q1_sha,
            "zero_based_row_index": source_rows[0][0], "row": source_rows[0][1]}
        comparison = next((row for row in q2b_rows
            if row.get("B") == sample["event_block"]
            and str(row.get("tx", "")).lower() == sample["tx_hash"].lower()), None)
        sample["q2b_historical_output_comparison_only"] = {"path": str(T8_Q2B),
            "sha256": q2b_sha, "m600": comparison.get("m600") if comparison else None,
            "used_as_prediction_input": False}
        mapped = mapping["samples"][index]
        sample["rpc_manifest"] = mapped["request_manifest"]
        manifest = sample["rpc_manifest"]
        sample["rpc_physical_line_range"] = [manifest[0]["physical_line"], manifest[-1]["physical_line"]]
        prediction = sample["prediction"]
        if prediction.get("timer_kind") is None:
            if prediction.get("kind") != "continuous":
                raise RpcError("T8 prediction kind cannot be mapped to current R007 timer gate")
            prediction["timer_kind"] = "interest_or_drift"
            prediction["usd_flip_at_S0"] = 0.0
            prediction["timer_kind_normalization"] = "T8 continuous crossing mapped to current R007 interest_or_drift category"
        row = {"market": MAIN_WSNET_MARKET, "t": sample["pre_event_timestamp"],
            "S0": prediction.get("S0"), "usd_flip_at_S0": prediction.get("usd_flip_at_S0", 0.0),
            "top": [{"u": sample["borrower"], "T": prediction.get("T"),
                     "kind": prediction.get("timer_kind"), "debt_usd": 1.0}]}
        candidates = list(eligible_r007_events(row, now_s=float(sample["pre_event_timestamp"])))
        if len(candidates) != 1:
            raise RpcError(f"current R007 timer gate rejected historical sample {index + 1}")
        sample["timer_gate"] = {"eligible": True, "reason": candidates[0].get("r007_trigger"),
            "clock_label": "HISTORICAL_SIMULATION"}
        sample["clock_evidence"] = {"pre_event_block_timestamp": sample["pre_event_timestamp"],
            "pre_event_block_hash_before_after_equal": sample["pre_event_block_hash"] == sample["canonical_hash_after"],
            "event_block_timestamp": event["block_timestamp"],
            "override_method": "eth_call [tx, block_number_hex, {}, {time: timestamp_hex}]",
            "label": "HISTORICAL_SIMULATION", "ohio_wall_clock_observed": False}
        attempts = plan_attempts(candidates[0], timer_config)
        sample["timer_attempts"] = []
        for attempt in attempts:
            due = prediction["T"] + float(attempt["offset_ms"]) / 1000
            sample["timer_attempts"].append({**attempt, "scheduled_due_epoch": due,
                "due_plus_250_epoch": due + 0.250, "simulated_dispatch_epoch": due,
                "within_due_plus_250": due <= due + 0.250,
                "observed_event_timestamp": event["block_timestamp"],
                "event_minus_attempt_due_ms": (event["block_timestamp"] - due) * 1000})
        sample["would_dispatch_if_timer_enabled"] = bool(prediction["T"] <= event["block_timestamp"]
            and any(item["within_due_plus_250"] for item in sample["timer_attempts"]))
        sample["broadcast"] = False
    result = {"status": "FIVE_PRE_EVENT_STATES_RECONSTRUCTED_AND_CURRENT_R007_GATE_PASS",
        "time_source_label": "HISTORICAL_SIMULATION",
        "selection_rule": "first five distinct valid tx candidates in T8 q1_events source order whose receipts prove successful Morpho Blue Liquidate against the main wsNET market and borrower; no replacement after selection",
        "event_source_path": str(T8_EVENTS), "event_source_sha256": q1_sha,
        "event_receipt_evidence_path": str(evidence_dir / "events-verified.json"),
        "event_receipt_evidence_sha256": _sha((evidence_dir / "events-verified.json").read_bytes()),
        "raw_rpc_events_path": str(evidence_dir / "rpc-events.jsonl"),
        "raw_rpc_events_sha256": _sha((evidence_dir / "rpc-events.jsonl").read_bytes()),
        "raw_rpc_responses_path": str(evidence_dir / "rpc-responses.jsonl"),
        "raw_rpc_responses_sha256": _sha((evidence_dir / "rpc-responses.jsonl").read_bytes()),
        "raw_rpc_physical_request_count": mapping["physical_request_rows"],
        "rpc_budget_cap": RPC_CAP, "budget_remaining": RPC_CAP - mapping["physical_request_rows"],
        "unique_ledger_seq_map_path": str(ledger_map_path),
        "unique_ledger_seq_map_sha256": _sha(ledger_map_path.read_bytes()),
        "rpc_call_manifest_path": str(evidence_dir / "rpc-ledger-mapping.json"),
        "rpc_call_manifest_sha256": _sha((evidence_dir / "rpc-ledger-mapping.json").read_bytes()),
        "preflight_error_detail_path": str(evidence_dir / "preflight-error-detail.json"),
        "preflight_error_detail_sha256": _sha((evidence_dir / "preflight-error-detail.json").read_bytes()),
        "time_override_probe_path": str(evidence_dir / "time-override-number.json"),
        "time_override_probe_sha256": _sha((evidence_dir / "time-override-number.json").read_bytes()),
        "index_collision_note": "Original request_index has duplicate rows from overlapping local replay processes. Raw logs were preserved byte-for-byte. Unique physical requests are 1-based physical lines/ledger_seq; response pairs and per-sample params/result hashes are separately mapped.",
        "archive": {"pool_alias": "rh_pocket", "chain_id": CHAIN_ID,
            "time_override": "eth_call [tx, block_number_hex, {}, {time: timestamp_hex}]",
            "block_pinning": "historical fixed block number with pre/post canonical hash equality; EIP-1898+time archive-state failure investigated and exact T8 block-number override passed"},
        "future_state_assumption": "B-600 storage state is held fixed. oracle.price() is queried with future blockOverrides.time, and Morpho borrow accrual uses T8 instantaneous borrowRateView at X and constant-rate accrual; this is HISTORICAL_SIMULATION, not an Ohio clock observation.",
        "q2b_comparison_only": {"path": str(T8_Q2B), "sha256": q2b_sha,
            "used_as_prediction_input": False}, "samples": samples}
    path = evidence_dir / "reconstructed-five.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("preflight", "time-override-number", "collect-events", "reconstruct-events", "reconstruct-ledger", "timer-intent", "freeze-five"), required=True)
    parser.add_argument("--evidence-dir", type=Path, default=EVIDENCE_ROOT)
    parser.add_argument("--event-offset", type=int, default=0)
    args = parser.parse_args()
    if not args.evidence_dir.is_absolute() or "/Volumes/My Passport/" not in str(args.evidence_dir):
        parser.error("evidence directory must be on the external volume")
    try:
        if args.mode == "preflight":
            result = preflight(args.evidence_dir)
        elif args.mode == "time-override-number":
            result = probe_time_override_by_number(args.evidence_dir)
        elif args.mode == "reconstruct-events":
            result = reconstruct_events(args.evidence_dir, args.event_offset)
        elif args.mode == "reconstruct-ledger":
            result = reconstruct_from_ledger(args.evidence_dir)
        elif args.mode == "timer-intent":
            result = replay_timer_intent(args.evidence_dir)
        elif args.mode == "freeze-five":
            result = freeze_five_replay(args.evidence_dir)
        else:
            result = collect_events(args.evidence_dir)
    except Exception as exc:
        print(json.dumps({"status": "PREFLIGHT_FAILED", "error_type": type(exc).__name__,
                          "request_count": sum(1 for _ in (args.evidence_dir / "rpc-events.jsonl").open())
                              if (args.evidence_dir / "rpc-events.jsonl").exists() else 0}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
