#!/usr/bin/env python3
"""Event-driven R028 runner. Safe by default; live transport is only explicit CLI mode."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from scripts.liq_wsnet import r011_send_prepare as r011

R028_EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"
R028_KEY_FILE = "/home/ubuntu/rh/secrets/probe_key"
R028_ROUTES = ("eira_az3", "blockrazor_us")
SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
SWAP_V2_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}")
ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")
WORD_RE = re.compile(r"0x(?:[0-9a-fA-F]{2})*")


def _swap_log_abi(log: dict, topic0: str) -> tuple[str, list[str]] | None:
    """Validate known Swap event ABI shape and static-word padding."""
    topics, data = log.get("topics"), log.get("data")
    if (not isinstance(topics, list) or any(not isinstance(x, str) or not HASH_RE.fullmatch(x)
                                            for x in topics)
            or not isinstance(data, str) or not WORD_RE.fullmatch(data)):
        return None
    raw = bytes.fromhex(data[2:])
    words = [raw[i:i + 32] for i in range(0, len(raw), 32)]
    if topic0 == SWAP_V2_TOPIC:
        kind, count, size = "V2", 3, 128
        indexed_addresses = topics[1:]
        if (len(topics) != count or len(raw) != size
                or any(t[:26].lower() != "0x" + "0" * 24 for t in indexed_addresses)):
            return None
    elif topic0 == SWAP_TOPIC:
        kind, count, size = "V3", 3, 160
        indexed_addresses = topics[1:]
        if (len(topics) != count or len(raw) != size
                or any(t[:26].lower() != "0x" + "0" * 24 for t in indexed_addresses)
                or words[2][:12] != b"\0" * 12 or words[3][:16] != b"\0" * 16
                or not _signed_padding_ok(words[4], 24)):
            return None
    elif topic0 == V4_SWAP_TOPIC.lower():
        kind, count, size = "V4", 3, 192
        if (len(topics) != count or len(raw) != size
                or topics[2][:26].lower() != "0x" + "0" * 24
                or not _signed_padding_ok(words[0], 128)
                or not _signed_padding_ok(words[1], 128)
                or words[2][:12] != b"\0" * 12 or words[3][:16] != b"\0" * 16
                or not _signed_padding_ok(words[4], 24)
                or words[5][:29] != b"\0" * 29):
            return None
    else:
        return None
    return kind, [t.lower() for t in topics]


def _signed_padding_ok(word: bytes, bits: int) -> bool:
    pad_len = 32 - bits // 8
    sign = bool(word[pad_len] & 0x80)
    expected = b"\xff" if sign else b"\0"
    return word[:pad_len] == expected * pad_len


class RunnerError(RuntimeError):
    def __init__(self, message: str, *, outcome_unknown: bool = False):
        super().__init__(message)
        self.outcome_unknown = outcome_unknown


@dataclass(frozen=True)
class PoolTrigger:
    seq: int | None
    recv_monotonic_ns: int
    tx_hash: str
    pool_address: str
    swap_topic: str
    match_method: str
    evidence_sha256: str
    router_address: str = ""
    selector: str = ""
    frame_ordinal: int | None = None
    tx_ordinal: int | None = None


def validate_live_config(config: dict) -> dict:
    """Apply the accepted R011C schema plus R028's narrower identity/route gates."""
    if config.get("eoa", "").lower() != R028_EOA.lower():
        raise RunnerError("R028 dedicated probe EOA mismatch")
    if config.get("key_file") != R028_KEY_FILE:
        raise RunnerError("R028 signer must use the single authorized key-file reference")
    registry = config.get("trusted_router_selectors")
    if not isinstance(registry, dict) or not registry or any(
            not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(address))
            or not isinstance(selectors, list) or not selectors
            or any(not re.fullmatch(r"0x[0-9a-fA-F]{8}", str(selector)) for selector in selectors)
            for address, selectors in registry.items()):
        raise RunnerError("trusted router and swap-selector registry required")
    if set(config.get("routes", {})) != set(r011.ROUTES):
        raise RunnerError("R011C route schema must include EIRA, BlockRazor, and canonical-only reference")
    route_arms = config.get("route_arms")
    if route_arms is not None:
        route_arms = validate_route_arms(route_arms, config["routes"])
    for route_name in R028_ROUTES:
        route = config["routes"][route_name]
        if route.get("send_method") != "eth_sendRawTransaction" or not r011._contains_raw_tx(route.get("send_params")):
            raise RunnerError(f"{route_name} raw-transaction adapter schema mismatch")
    # R011C's validator is reused for all fee, quote, chain, route, and endpoint invariants.
    # The small nonzero matchup tuple satisfies its shape check; R028 reserves by triggers below.
    config["pair_counts"] = [1, 1, 1]
    return r011.validate_live_config(config, acknowledged=True)


def validate_route_arms(route_arms, routes=None) -> tuple[str, ...]:
    """Validate the exact route set a caller authorizes for each C020 send."""
    if (not isinstance(route_arms, list) or not route_arms
            or any(not isinstance(name, str) or name not in r011.ROUTES for name in route_arms)):
        raise RunnerError("route_arms must be a non-empty list of supported route names")
    if routes is not None:
        for name in route_arms:
            route = routes.get(name)
            if (not isinstance(route, dict) or route.get("send_method") != "eth_sendRawTransaction"
                    or not r011._contains_raw_tx(route.get("send_params"))):
                raise RunnerError(f"authorized route is not send-capable: {name}")
    return tuple(route_arms)


def validate_trigger(value: dict, target_pool: str | list[str] | set[str], trusted_router_selectors=None) -> PoolTrigger:
    try:
        seq = value.get("seq")
        recv_ns = value["recv_monotonic_ns"]
        tx_hash = value["tx_hash"]
        pool = value["pool_address"]
        topic = value["swap_topic"]
        method = value["match_method"]
        evidence_sha = value["evidence_sha256"]
        router = value.get("router_address", "")
        selector = value.get("selector", "")
        calldata = value.get("calldata", "")
        frame_ordinal = value.get("frame_ordinal")
        tx_ordinal = value.get("tx_ordinal")
    except (KeyError, TypeError):
        raise RunnerError("feed trigger schema incomplete; event UNKNOWN") from None
    if ((seq is not None and (type(seq) is not int or seq <= 0)) or type(recv_ns) is not int or recv_ns <= 0
            or not isinstance(tx_hash, str) or not HASH_RE.fullmatch(tx_hash)
            or not isinstance(pool, str) or (pool and not re.fullmatch(r"0x[0-9a-fA-F]{40}", pool))
            or str(topic).lower() != SWAP_TOPIC
            or method not in {"calldata_verified", "router_selector_proxy"}
            or not re.fullmatch(r"[0-9a-fA-F]{64}", str(evidence_sha))):
        raise RunnerError("feed trigger lacks verified target-pool identity; event UNKNOWN")
    pools = ({str(x).lower() for x in target_pool} if isinstance(target_pool, (list, tuple, set))
             else {str(target_pool).lower()})
    if method == "calldata_verified" and pool.lower() not in pools:
        raise RunnerError("feed trigger target-pool identity mismatch; event UNKNOWN")
    if method == "router_selector_proxy":
        event_pools = {str(x).lower() for x in value.get("candidate_pools", [])}
        if not event_pools or not event_pools.issubset(pools) or pool:
            raise RunnerError("router-selector proxy candidate-pool set mismatch")
    if trusted_router_selectors is not None:
        allowed = trusted_router_selectors.get(str(router).lower(), ())
        if (not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(router))
                or not re.fullmatch(r"0x[0-9a-fA-F]{8,}", str(calldata))
                or str(calldata)[:10].lower() != str(selector).lower()
                or hashlib.sha256(bytes.fromhex(str(calldata)[2:])).hexdigest() != str(evidence_sha).lower()
                or str(selector).lower() not in {x.lower() for x in allowed}
                or (method == "calldata_verified" and pools and pool.lower() not in pools)):
            raise RunnerError("trigger router/selector is not in trusted calldata registry")
    return PoolTrigger(seq, recv_ns, tx_hash.lower(), pool.lower(), SWAP_TOPIC, method, evidence_sha.lower(),
                       str(router).lower(), str(selector).lower(), frame_ordinal, tx_ordinal)


def stale_reason(recv_ns: int, seq: int | None, now_ns: int, armed_ns: int,
                 latest_seq: int | None) -> tuple[str | None, int, int | None]:
    age_ns = now_ns - recv_ns
    seqdiff = latest_seq - seq if type(latest_seq) is int and type(seq) is int else None
    if recv_ns <= armed_ns:
        reason = "ARRIVED_BEFORE_ARMED"
    elif age_ns < 0:
        reason = "NEGATIVE_AGE"
    elif age_ns > 50_000_000:
        reason = "AGE_GT_50MS"
    elif seqdiff is None:
        reason = "SEQUENCE_UNKNOWN"
    elif seqdiff < 0:
        reason = "SEQ_ORDER_INVALID"
    elif seqdiff >= 2:
        reason = "SEQ_LAG_GE_2"
    else:
        reason = None
    return reason, age_ns, seqdiff


def cadence_remaining_seconds(last_send_start: float | None, now: float,
                              minimum_seconds: float = 30.0) -> float:
    if last_send_start is None:
        return 0.0
    remaining = minimum_seconds - (now - last_send_start)
    return 0.0 if remaining <= 1e-9 else remaining


def validate_r046_recording_manifest(manifest: dict, *, now_mono_ns: int, machine_id: str) -> dict:
    if not isinstance(manifest, dict) or manifest.get("recording_active") is not True:
        raise RunnerError("R046 recorder is not active")
    if manifest.get("recording_health") != "HEALTHY":
        raise RunnerError("R046 recorder health is not HEALTHY")
    try:
        elapsed = Decimal(str(manifest.get("elapsed_seconds")))
    except (InvalidOperation, ValueError, TypeError):
        raise RunnerError("R046 recording duration is invalid") from None
    if not elapsed.is_finite() or elapsed < 3600:
        raise RunnerError("R046 recording duration below 3600 seconds")
    observed = manifest.get("health_observed_mono_ns")
    if (type(observed) is not int or observed < 0 or now_mono_ns < observed
            or now_mono_ns - observed > 5_000_000_000):
        raise RunnerError("R046 recorder health observation is stale or invalid")
    if (not isinstance(machine_id, str) or not machine_id.strip()
            or not isinstance(manifest.get("machine_id"), str) or not manifest["machine_id"].strip()
            or manifest.get("machine_id") != machine_id
            or manifest.get("clock_source_id") != "CLOCK_MONOTONIC"):
        raise RunnerError("R046 recorder machine/clock source differs from sender")
    if any(not isinstance(manifest.get(field), str) or not manifest[field].strip()
           for field in ("source_id", "clock_run_id")):
        raise RunnerError("R046 recorder source/run identity missing")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(manifest.get("source_sha256", ""))):
        raise RunnerError("R046 recorder source SHA missing or malformed")
    return {"elapsed_seconds": str(elapsed), "health_observed_mono_ns": observed,
            "machine_id": machine_id, "clock_source_id": "CLOCK_MONOTONIC",
            "source_id": manifest["source_id"], "clock_run_id": manifest["clock_run_id"],
            "source_sha256": manifest["source_sha256"].lower()}


def validate_r046_offline_sample(doc: dict) -> dict:
    routes = doc.get("routes") if isinstance(doc, dict) else None
    official = routes.get("rh_official") if isinstance(routes, dict) else None
    blockrazor = routes.get("blockrazor_us") if isinstance(routes, dict) else None
    checks = {
        "schema": isinstance(doc, dict) and doc.get("schema") == "r046-scheduled-probe-sample-v1",
        "sender_unarmed": isinstance(doc, dict) and doc.get("sender_state") == "UNARMED",
        "fixed_eoa": isinstance(doc, dict) and doc.get("eoa", "").lower() == R028_EOA.lower(),
        "probe_key_path": isinstance(doc, dict) and doc.get("key_file") == R028_KEY_FILE,
        "route_names": isinstance(routes, dict) and set(routes) == {"rh_official", "blockrazor_us"},
        "official_url": isinstance(official, dict) and official.get("endpoint")
        == "https://rpc.mainnet.chain.robinhood.com",
        "blockrazor_url": isinstance(blockrazor, dict) and blockrazor.get("endpoint")
        == "https://robinhood.blockrazor.io",
        "runner_sha_policy": isinstance(doc, dict) and doc.get("runner_sha_policy")
        == "must match root-reviewed --accepted-runner-sha256; no self-SHA stored",
        "no_embedded_credentials": isinstance(doc, dict) and not any(
            token in json.dumps(doc).lower() for token in ("api_key", "bearer ", "private_key", "secret_value")),
    }
    return {"checks": checks, "status": "PASS" if all(checks.values()) else "BLOCKED",
            "sender_state": "UNARMED"}


class TriggerSource(Protocol):
    """next_event must block inside the process until data arrives or its deadline."""
    def next_event(self, deadline: float) -> dict | None: ...


class InProcessFeedSource:
    """Blocking same-process feed reader with local monotonic receive timestamps."""
    def __init__(self, feed_reader):
        self.feed_reader = feed_reader

    def next_event(self, deadline: float) -> dict | None:
        message = self.feed_reader.recv_until(deadline)
        if message is None:
            return None
        event = dict(message)
        event["recv_monotonic_ns"] = time.monotonic_ns()
        return event


class Adapter(Protocol):
    def preflight(self) -> dict: ...
    def load_signer(self): ...
    def sign(self, signer, nonce: int) -> tuple[bytes, str]: ...
    def warm_status(self, route_name: str) -> dict: ...
    def send(self, route_name: str, raw: bytes, expected_hash: str, nonce: int) -> dict: ...
    def receipt(self, tx_hash: str, deadline: float): ...
    def block(self, block_number: int, deadline: float): ...
    def head(self, deadline: float): ...
    def latest_nonce(self, deadline: float): ...
    def estimate_gas(self, deadline: float) -> int: ...


class R011CProductionAdapter:
    """Real R011C HTTP/signing adapter; instantiated only after explicit live gates."""
    def __init__(self, config: dict, transport=None):
        self.config = config
        self.transport = transport or r011.JsonRpcTransport(timeout=float(config["timeout_seconds"]))
        self.route_by_name = config["routes"]
        self.canonical = config["canonical_rpc"]
        self.eoa = config["eoa"]
        self.last_prepare = {}

    def preflight(self) -> dict:
        result = r011.run_preflight(self.config, self.transport)
        latest = r011._strict_hex_int(self.transport.call(
            self.canonical, "eth_getTransactionCount", [self.eoa, "latest"]), "latest nonce")
        result["latest_nonce"] = latest
        if result["nonce"] != latest or result["nonce"] != self.config["starting_nonce"]:
            raise RunnerError("canonical latest/pending/configured nonce mismatch")
        expected = {"eira_az3": "PASS", "blockrazor_us": "SKIPPED_SEND_ONLY", "rh_official": "PASS"}
        for name, identity in expected.items():
            route = result["routes"].get(name)
            if not isinstance(route, dict) or route.get("identity") != identity or route.get("send_support") != "UNKNOWN":
                raise RunnerError("route identity/warm preflight not PASS; send support remains UNKNOWN")
        if result["key_opened"] is not False:
            raise RunnerError("R011C preflight must not open signer key")
        return result

    def load_signer(self):
        # This method is reachable only in explicit --live execution after checked preflight proof.
        from eth_account import Account
        key_text = r011.validate_key_text(Path(R028_KEY_FILE).read_text(encoding="utf-8"))
        return Account.from_key(key_text)

    def sign(self, signer, nonce: int) -> tuple[bytes, str]:
        tx = {"chainId": r011.CHAIN_ID, "nonce": nonce, "to": self.eoa, "value": 0,
              "data": "0x", "gas": int(self.config["gas_limit"]),
              "maxFeePerGas": int(self.config["max_fee_gwei"] * Decimal(10**9)),
              "maxPriorityFeePerGas": int(self.config["max_priority_fee_gwei"] * Decimal(10**9)),
              "type": 2}
        signed = signer.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", getattr(signed, "rawTransaction", None))
        raw = bytes(raw) if raw else b""
        rpc_data = r011._rpc_data(raw)
        tx_hash = "0x" + __import__("eth_utils").keccak(raw).hex()
        if signer.address.lower() != self.eoa.lower():
            raise RunnerError("signer EOA mismatch")
        if not HASH_RE.fullmatch(tx_hash) or not rpc_data.startswith("0x"):
            raise RunnerError("signed transaction encoding invalid")
        return raw, tx_hash

    def warm_status(self, route_name: str) -> dict:
        route = self.route_by_name[route_name]
        key = self.transport._endpoint_key(route["endpoint"])
        connection = self.transport.connections.get(key)
        state = self.transport.connection_state.get(key, {})
        sock = getattr(connection, "sock", None) if connection is not None else None
        identity = self.transport._socket_identity(sock)
        alive = identity is not None
        result = {"limiter_wait_seconds": 0.0, "socket_alive": alive,
                  "connection_reused": bool(alive and identity == state.get("socket_identity")),
                  "warm_seconds": max(0.0, time.monotonic() - state.get("warmed_at", time.monotonic()))}
        self.last_prepare[route_name] = result
        return result

    def send(self, route_name: str, raw: bytes, expected_hash: str, nonce: int) -> dict:
        route = self.route_by_name[route_name]
        wait = self.transport.prepare_send(route)
        meta = self.transport.metadata_on_current_thread()
        if (wait > 0.005 or not meta.get("socket_alive") or not meta.get("connection_reused")
                or meta.get("warm_seconds", 0.0) < 1.0):
            raise RunnerError("persistent warm socket gate failed; do not reconnect/retry", outcome_unknown=True)
        params = r011._fill_params(route["send_params"], r011._rpc_data(raw))
        started_ns = time.monotonic_ns()
        ack = self.transport.call(route, route["send_method"], params,
                                  deadline=time.monotonic() + float(self.config["timeout_seconds"]))
        ended_ns = time.monotonic_ns()
        if not isinstance(ack, str) or ack.lower() != expected_hash.lower():
            raise RunnerError("route ACK missing or mismatched; canonical outcome UNKNOWN", outcome_unknown=True)
        return {"ack_hash": ack.lower(), "send_start_ns": started_ns,
                "send_end_ns": ended_ns, "limiter_wait_seconds": wait,
                "warm_socket": True, "nonce": nonce}

    def receipt(self, tx_hash: str, deadline: float):
        return r011._transport_call(self.transport, self.canonical,
                                    "eth_getTransactionReceipt", [tx_hash], deadline)

    def block(self, block_number: int, deadline: float):
        return r011._transport_call(self.transport, self.canonical,
                                    "eth_getBlockByNumber", [hex(block_number), True], deadline)

    def head(self, deadline: float) -> int:
        return r011._hex_int(r011._transport_call(self.transport, self.canonical,
                                                  "eth_blockNumber", [], deadline))

    def latest_nonce(self, deadline: float) -> int:
        return r011._hex_int(r011._transport_call(
            self.transport, self.canonical, "eth_getTransactionCount", [self.eoa, "latest"], deadline))

    def estimate_gas(self, deadline: float) -> int:
        tx = {"from": self.eoa, "to": self.eoa, "value": "0x0", "data": "0x"}
        return r011._strict_hex_int(r011._transport_call(
            self.transport, self.canonical, "eth_estimateGas", [tx, "latest"], deadline), "estimateGas")

    def fee_status(self, deadline: float) -> tuple[int, int]:
        block = r011._transport_call(self.transport, self.canonical, "eth_getBlockByNumber", ["latest", False], deadline)
        if not isinstance(block, dict) or block.get("baseFeePerGas") is None:
            raise RunnerError("latest baseFee unavailable; presign cache fail closed")
        return r011._strict_hex_int(block["baseFeePerGas"], "baseFee"), int(
            self.config["max_priority_fee_gwei"] * Decimal(10**9))

    def close(self):
        connections = getattr(self.transport, "connections", {})
        for connection in list(connections.values()):
            try:
                connection.close()
            except Exception:
                pass
        connections.clear()


class R028TriggerRunner:
    def __init__(self, config: dict, target_pool: str, adapter: Adapter,
                 trigger_source: TriggerSource, journal, *, clock=time.monotonic,
                 wall_clock=lambda: datetime.now(timezone.utc), sleep=time.sleep,
                 max_triggers: int = 20, observation_timeout_seconds: float = 30.0,
                 monotonic_ns=time.monotonic_ns,
                 results_path: Path | None = None, scheduled_mode: bool = False,
                 r046_triggered_mode: bool = False, seed: int | None = None,
                 r046_window: str | None = None):
        self.config = config
        self.target_pools = ({str(x).lower() for x in target_pool}
                             if isinstance(target_pool, (list, tuple, set)) else {target_pool.lower()})
        self.target_pool = next(iter(sorted(self.target_pools)))
        self.adapter, self.trigger_source, self.journal = adapter, trigger_source, journal
        self.clock, self.wall_clock, self.sleep = clock, wall_clock, sleep
        self.monotonic_ns = monotonic_ns
        self.max_triggers = max_triggers
        self.observation_timeout_seconds = observation_timeout_seconds
        self.results_path = results_path
        self.scheduled_mode = scheduled_mode
        self.r046_triggered_mode = r046_triggered_mode
        self.route_arms = (validate_route_arms(config["route_arms"])
                           if "route_arms" in config else None)
        self.seed = seed
        self.r046_window = r046_window
        if r046_triggered_mode:
            from scripts.liq_wsnet.r046_triggered_mode import MIN_SEND_INTERVAL_SECONDS
            self.minimum_send_interval_seconds = MIN_SEND_INTERVAL_SECONDS
        else:
            self.minimum_send_interval_seconds = 30.0
        self._r046_routes = ()
        self._r046_trial_plan = ()
        self.cadence_poll_interval_seconds = 0.1
        self.last_br_send_mono = None
        self.last_send_start_mono = None
        self.results = []
        self._current_nonce = None
        self._send_attempted = False
        self._nonce_settled = False
        self._cache = None
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        max_allowed = 50 if scheduled_mode or r046_triggered_mode else 20
        if type(max_triggers) is not int or not 1 <= max_triggers <= max_allowed:
            if scheduled_mode:
                raise RunnerError("scheduled campaign must be 1..50 items")
            raise RunnerError("initial campaign must be 1..20 triggers")
        if int(config.get("gas_limit", 0)) > int(config.get("gas_hard_limit", config.get("gas_limit", 0))):
            raise RunnerError("configured gas limit exceeds hard cap")
        if r046_triggered_mode:
            if not scheduled_mode and (type(seed) is not int or seed < 0 or not 1 <= max_triggers <= 50):
                raise RunnerError("R046 triggered mode requires seed and 1..50 triggers")
            from scripts.liq_wsnet.r046_triggered_mode import seeded_routes, seeded_trial_plan
            if r046_window in {"IMMEDIATE", "MARKET"}:
                self._r046_trial_plan = seeded_trial_plan(seed, r046_window)
                self._r046_routes = tuple(row["route"] for row in self._r046_trial_plan)
            elif r046_window is None:  # direct legacy unit harness; live CLI requires a window
                self._r046_routes = tuple(seeded_routes(seed))
                self._r046_trial_plan = tuple({"route": route, "evaluation_delay_ms": 0}
                                              for route in self._r046_routes)
            else:
                raise RunnerError("R046 two-window mode requires --r046-window IMMEDIATE|MARKET")

    def _reserve(self) -> Decimal:
        if self.wall_clock().date().isoformat() > "2026-10-16":
            raise RunnerError("R028 cumulative budget window ended at 2026-10-16 UTC")
        try:
            upper = Decimal(str(self.config["eth_usd_upper_bound"]))
            max_fee = Decimal(str(self.config["max_fee_gwei"]))
            reserve_factor = Decimal(str(self.config["reserve_factor"]))
            prior_spent = Decimal(str(self.journal.prior_spent))
            cumulative_spent = Decimal(str(getattr(self.journal, "cumulative_spent", self.journal.prior_spent)))
        except (InvalidOperation, ValueError, TypeError, AttributeError):
            raise RunnerError("budget inputs invalid; stop before signer load") from None
        gas_value = self.config.get("gas_hard_limit", self.config.get("gas_limit"))
        if type(gas_value) is not int:
            raise RunnerError("gas cap must be a positive integer; stop before signer load")
        gas = gas_value
        if (not all(x.is_finite() for x in (upper, max_fee, reserve_factor, prior_spent, cumulative_spent))
                or upper <= 0 or max_fee <= 0 or reserve_factor <= 0 or prior_spent < 0
                or cumulative_spent < 0 or gas <= 0):
            raise RunnerError("negative/nonfinite budget input or invalid gas cap; stop before signer load")
        reserve_each = Decimal(gas) * max_fee / Decimal(10**9) * upper * reserve_factor
        total = reserve_each * self.max_triggers
        if total + prior_spent > Decimal("1"):
            raise RunnerError("R028 daily budget plus worst-case reserve exceeds USD 1")
        if total + prior_spent > Decimal("3"):
            raise RunnerError("R028 cumulative budget through 2026-10-16 exceeds USD 3")
        if not getattr(self.journal, "ledger_ready", False):
            raise RunnerError("complete dated R028 budget ledger and carry-in evidence required before signer load")
        if cumulative_spent + total > Decimal("3"):
            raise RunnerError("R028 cumulative budget through 2026-10-16 exceeds USD 3")
        today_count = getattr(self.journal, "today_trigger_count", 0)
        if type(today_count) is not int or today_count < 0 or today_count + self.max_triggers > 100:
            raise RunnerError("R028 UTC-day trigger cap of 100 exceeded")
        return total

    def _run_r046_readonly_preflight(self):
        # Ohio uses its accepted independent official/canonical preflight; local Nitro
        # freshness leases apply only to amd-mi50 research RPC jobs.
        return self.adapter.preflight()

    def _estimate_and_check_fees(self, deadline: float) -> int:
        gas_estimate = self.adapter.estimate_gas(deadline)
        margin = self.config.get("gas_margin", 0)
        hard_cap = self.config.get("gas_hard_limit", 0)
        if (type(gas_estimate) is not int or type(margin) is not int or type(hard_cap) is not int
                or gas_estimate <= 0 or margin < 0 or hard_cap <= 0):
            raise RunnerError("estimateGas plus margin exceeds configured hard cap")
        gas_limit = gas_estimate + margin
        if gas_limit > hard_cap:
            raise RunnerError("estimateGas plus margin exceeds configured hard cap")
        self.config["gas_limit"] = gas_limit
        base_fee, tip = self.adapter.fee_status(deadline)
        try:
            max_fee = Decimal(str(self.config["max_fee_gwei"]))
            refresh = Decimal(str(self.config.get("fee_refresh_threshold_gwei", "0.005")))
        except (InvalidOperation, ValueError, TypeError):
            raise RunnerError("fee cap/threshold invalid") from None
        if (type(base_fee) is not int or type(tip) is not int or base_fee < 0 or tip < 0
                or not max_fee.is_finite() or max_fee <= 0 or not refresh.is_finite() or refresh < 0):
            raise RunnerError("fee inputs invalid or negative")
        cap = int(max_fee * Decimal(10**9))
        threshold = int(refresh * Decimal(10**9))
        if base_fee > cap or tip > cap or base_fee + tip > cap or cap - base_fee - tip <= threshold:
            raise RunnerError("baseFee/tip violates approved cap or refresh threshold")
        return gas_limit

    def _sign_candidate(self, signer, nonce: int) -> tuple[bytes, str]:
        raw, tx_hash = self.adapter.sign(signer, nonce)
        if not isinstance(raw, (bytes, bytearray)) or not raw or not HASH_RE.fullmatch(str(tx_hash)):
            raise RunnerError("candidate signing schema invalid before broadcast; nonce discarded")
        return bytes(raw), tx_hash.lower()

    def _choose_routes(self):
        if self.r046_triggered_mode:
            nonce = self._current_nonce
            nonce0 = self.config.get("starting_nonce")
            if type(nonce) is not int or type(nonce0) is not int:
                raise RunnerError("R046 route allocation nonce UNKNOWN")
            index = nonce - nonce0
            if not 0 <= index < len(self._r046_routes):
                raise RunnerError("R046 route allocation index outside seeded schedule")
            name = self._r046_routes[index]
            if self.route_arms is not None and name not in self.route_arms:
                raise RunnerError("R046 selected route is outside route_arms")
            state = self.adapter.warm_status(name)
            if (not state.get("socket_alive") or not state.get("connection_reused")
                    or state.get("warm_seconds", 0) < 1.0 or state.get("limiter_wait_seconds", 0) > 0.005):
                raise RunnerError(f"{name} persistent warm socket gate failed; no reconnect/retry")
            return (name,)
        if self.route_arms is not None:
            nonce0 = self.config.get("starting_nonce")
            index = self._current_nonce - nonce0 if type(nonce0) is int and type(self._current_nonce) is int else -1
            if not 0 <= index < len(self.route_arms):
                raise RunnerError("route_arms index is outside the authorized send schedule")
            name = self.route_arms[index]
            state = self.adapter.warm_status(name)
            if (not state.get("socket_alive") or not state.get("connection_reused")
                    or state.get("warm_seconds", 0) < 1.0 or state.get("limiter_wait_seconds", 0) > 0.005):
                raise RunnerError(f"{name} persistent warm socket gate failed; no reconnect/retry")
            return (name,)
        for name in R028_ROUTES:
            state = self.adapter.warm_status(name)
            if (not state.get("socket_alive") or not state.get("connection_reused")
                    or state.get("warm_seconds", 0) < 1.0 or state.get("limiter_wait_seconds", 0) > 0.005):
                raise RunnerError(f"{name} persistent warm socket gate failed; no reconnect/retry")
        if self.last_br_send_mono is not None and self.clock() - self.last_br_send_mono < 6.0:
            return ("eira_az3",)
        return R028_ROUTES

    def _send_routes(self, routes, raw, tx_hash, nonce):
        if self.route_arms is not None:
            nonce0 = self.config.get("starting_nonce")
            index = self._current_nonce - nonce0 if type(nonce0) is int and type(self._current_nonce) is int else -1
            expected = (self._r046_routes[index:index + 1] if self.r046_triggered_mode
                        and 0 <= index < len(self._r046_routes)
                        else ((self.route_arms[index],) if 0 <= index < len(self.route_arms) else ()))
            if tuple(routes) != tuple(expected):
                raise RunnerError("dispatch route set differs from route_arms; no send attempted")
        errors = {}
        outputs = {}
        cycle_started = self.clock()
        if self.last_send_start_mono is not None and cycle_started - self.last_send_start_mono < self.minimum_send_interval_seconds:
            raise RunnerError("global SEND_START cadence gate violated")
        prior = self.last_send_start_mono
        self.last_send_start_mono = cycle_started
        cycle_started_ns = self.monotonic_ns()
        self.journal.append(nonce=nonce, route="*", status="PENDING", result=tx_hash,
                            intent_routes=",".join(routes), spend_usd="0")
        def send_one(name):
            actual_start = cycle_started
            self.journal.append(nonce=nonce, route=name, status="SEND_START", result=tx_hash,
                                send_start_utc=self.wall_clock().isoformat(),
                                send_start_mono_ns=cycle_started_ns,
                                cadence_clock_seconds=actual_start,
                                seconds_since_prior_send_start=(None if prior is None else actual_start - prior))
            try:
                self._send_attempted = True
                result = self.adapter.send(name, raw, tx_hash, nonce)
                self.journal.append(nonce=nonce, route=name, status="ACK", result=tx_hash,
                                    ack_class="ACK", send_end_mono_ns=result.get("send_end_ns"),
                                    transport_send_start_mono_ns=result.get("send_start_ns"))
                return result
            except Exception as exc:
                diagnostics = r011._send_diagnostic_fields(exc)
                self.journal.append(nonce=nonce, route=name, status="UNKNOWN", result=tx_hash,
                                    errorclass="route_send", **diagnostics)
                raise RunnerError("route send outcome UNKNOWN; no resend") from None
        futures = {self.executor.submit(send_one, name): name for name in routes}
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                outputs[name] = future.result()
            except Exception:
                errors[name] = "UNKNOWN"
            if name == "blockrazor_us" and name in outputs:
                self.last_br_send_mono = self.clock()
        if errors and not self._send_attempted:
            raise RunnerError("journal failed before any broadcast; transaction NOT_SENT")
        return outputs, errors

    def _recover(self, nonce: int, tx_hash: str, trigger: PoolTrigger,
                 errors: dict, deadline: float) -> dict:
        seen_receipt = None
        receipt_hash = None
        while self.clock() < deadline:
            try:
                receipt = self.adapter.receipt(tx_hash, deadline)
            except Exception:
                receipt = None
            if not receipt:
                if seen_receipt is not None:
                    self.journal.append(nonce=nonce, route="*", status="UNKNOWN", result=tx_hash,
                                        errorclass="receipt_disappeared")
                    raise RunnerError("canonical receipt disappeared; reorg UNKNOWN")
                self.sleep(min(0.25, max(0.0, deadline - self.clock())))
                continue
            try:
                r011._validate_receipt(receipt, tx_hash, self.config["eoa"])
                block_num = r011._strict_hex_int(receipt["blockNumber"], "receipt block number")
                block_hash = r011._require_hash(receipt["blockHash"], "receipt block hash")
                if r011._strict_hex_int(receipt["status"], "receipt status") != 1:
                    raise RunnerError("canonical self-transfer receipt status is not success")
                block = self.adapter.block(block_num, deadline)
                if (not isinstance(block, dict) or r011._require_hash(block.get("hash"), "canonical block hash").lower() != block_hash.lower()
                        or r011._strict_hex_int(block.get("number"), "canonical block number") != block_num):
                    raise RunnerError("receipt block is not canonical")
                current_head = self.adapter.head(deadline)
                if current_head < block_num + int(self.config["confirmations"]) - 1:
                    seen_receipt, receipt_hash = receipt, block_hash
                    self.sleep(min(0.25, max(0.0, deadline - self.clock())))
                    continue
                latest = self.adapter.latest_nonce(deadline)
                if latest <= nonce:
                    self.sleep(min(0.25, max(0.0, deadline - self.clock())))
                    continue
                if seen_receipt is not None and seen_receipt["blockHash"].lower() != block_hash.lower():
                    raise RunnerError("receipt canonical block changed; reorg UNKNOWN")
                return receipt
            except Exception as exc:
                self.journal.append(nonce=nonce, route="*", status="UNKNOWN", result=tx_hash,
                                    errorclass="receipt_schema")
                raise RunnerError("canonical receipt validation UNKNOWN") from None
        self.journal.append(nonce=nonce, route="*", status="UNKNOWN", result=tx_hash,
                            errorclass="receipt_timeout", send_errors=len(errors))
        raise RunnerError("canonical outcome UNKNOWN; nonce remains reserved")

    def _settle_receipt(self, nonce: int, tx_hash: str, receipt: dict) -> Decimal:
        """Shared R028 canonical receipt, gas-cap, and durable settlement path."""
        gas_used = r011._strict_hex_int(receipt["gasUsed"], "receipt gas used")
        gas_l1 = r011._strict_hex_int(receipt.get("gasUsedForL1"), "receipt gasUsedForL1")
        if gas_used - gas_l1 != 21000 or gas_used > int(self.config.get("gas_hard_limit", self.config["gas_limit"])):
            self.journal.append(nonce=nonce, route="*", status="UNKNOWN", result=tx_hash,
                                errorclass="gas_accounting")
            raise RunnerError("receipt gas does not match capped self-transfer; stop UNKNOWN")
        effective = r011._strict_hex_int(receipt["effectiveGasPrice"], "effective gas price")
        actual_spend = Decimal(gas_used * effective) / Decimal(10**18) * Decimal(str(self.config["eth_usd_upper_bound"]))
        self.journal.append(nonce=nonce, route="*", status="CANONICAL_WINNER", result=tx_hash,
                            block_number=r011._strict_hex_int(receipt["blockNumber"], "block number"),
                            block_hash=receipt["blockHash"], transaction_index=r011._strict_hex_int(
                                receipt["transactionIndex"], "transaction index"))
        self.journal.append(nonce=nonce, route="*", status="RECEIPT", result=tx_hash,
                            gas_used=gas_used, gas_used_for_l1=gas_l1, effective_gas_price=effective)
        self.journal.append(nonce=nonce, route="*", status="SETTLED", result=tx_hash,
                            spend_usd=actual_spend, outcome="CANONICAL")
        self._nonce_settled = True
        return actual_spend

    def _observe_after(self, trigger: PoolTrigger, own_hash: str, deadline: float):
        competitor = None
        while self.clock() < deadline and competitor is None:
            row = self.trigger_source.next_event(deadline)
            if row is None:
                break
            try:
                event = validate_trigger(row, self.target_pool, self.config.get("trusted_router_selectors"))
            except RunnerError:
                continue
            if (event.tx_hash != own_hash.lower() and event.seq is not None
                    and trigger.seq is not None and event.seq > trigger.seq):
                competitor = {"seq": event.seq, "tx_hash": event.tx_hash,
                              "delta_seq": event.seq - trigger.seq,
                              "causal_claim": "same-pool later-touch proxy only"}
        return competitor

    def _canonical_positions(self, hashes: list[str], deadline: float) -> dict:
        positions = {}
        for tx_hash in hashes:
            try:
                receipt = self.adapter.receipt(tx_hash, deadline)
                if not receipt or receipt.get("transactionHash", "").lower() != tx_hash.lower():
                    positions[tx_hash.lower()] = None
                    continue
                block_number = r011._strict_hex_int(receipt["blockNumber"], "position block number")
                block_hash = r011._require_hash(receipt["blockHash"], "position block hash")
                transaction_index = r011._strict_hex_int(receipt["transactionIndex"], "position tx index")
                block = self.adapter.block(block_number, deadline)
                if (not isinstance(block, dict)
                        or r011._require_hash(block.get("hash"), "position canonical block hash").lower() != block_hash.lower()):
                    positions[tx_hash.lower()] = None
                    continue
                txs = block.get("transactions")
                if not isinstance(txs, list) or transaction_index >= len(txs):
                    positions[tx_hash.lower()] = None
                    continue
                item = txs[transaction_index]
                listed_hash = item.get("hash") if isinstance(item, dict) else item
                if not isinstance(listed_hash, str) or listed_hash.lower() != tx_hash.lower():
                    positions[tx_hash.lower()] = None
                    continue
                positions[tx_hash.lower()] = {"block_number": block_number,
                                               "transaction_index": transaction_index}
            except Exception:
                positions[tx_hash.lower()] = None
        return positions

    def _posthoc_trigger_swap_evidence(self, trigger_hash: str, deadline: float) -> dict:
        """Classify trigger only from its actual canonical receipt; never on the hot path."""
        try:
            receipt = self.adapter.receipt(trigger_hash, deadline)
            if (not isinstance(receipt, dict)
                    or str(receipt.get("transactionHash", "")).lower() != trigger_hash.lower()):
                return {"status": "UNKNOWN", "reason": "receipt_missing_or_hash_mismatch"}
            block_number = r011._strict_hex_int(receipt.get("blockNumber"), "trigger block number")
            block_hash = r011._require_hash(receipt.get("blockHash"), "trigger block hash")
            tx_index = r011._strict_hex_int(receipt.get("transactionIndex"), "trigger tx index")
            block = self.adapter.block(block_number, deadline)
            if (not isinstance(block, dict)
                    or r011._require_hash(block.get("hash"), "trigger canonical block hash").lower() != block_hash.lower()
                    or r011._strict_hex_int(block.get("number"), "trigger canonical block number") != block_number):
                return {"status": "UNKNOWN", "reason": "trigger_block_not_canonical"}
            txs = block.get("transactions")
            if not isinstance(txs, list) or tx_index >= len(txs):
                return {"status": "UNKNOWN", "reason": "trigger_block_index_missing",
                        "block_number": block_number}
            tx = txs[tx_index]
            tx_hash_at_index = tx.get("hash") if isinstance(tx, dict) else tx
            if not isinstance(tx_hash_at_index, str) or tx_hash_at_index.lower() != trigger_hash.lower():
                return {"status": "UNKNOWN", "reason": "trigger_block_index_hash_mismatch",
                        "block_number": block_number}
            logs = receipt.get("logs")
            if not isinstance(logs, list):
                return {"status": "UNKNOWN", "reason": "receipt_logs_missing", "block_number": block_number}
            receipt_status = r011._strict_hex_int(receipt.get("status"), "trigger receipt status")
            if receipt_status not in (0, 1):
                return {"status": "UNKNOWN", "reason": "trigger_receipt_status_invalid",
                        "block_number": block_number}
            recognized = []
            seen_log_indices = set()
            configured_protocols = {str(k).lower(): str(v).upper()
                                    for k, v in self.config.get("pool_protocols", {}).items()}
            for log in logs:
                topics = log.get("topics") if isinstance(log, dict) else None
                if not isinstance(topics, list) or not topics:
                    continue
                topic0 = str(topics[0]).lower()
                if topic0 not in {SWAP_TOPIC, SWAP_V2_TOPIC, V4_SWAP_TOPIC.lower()}:
                    continue
                decoded = _swap_log_abi(log, topic0)
                if decoded is None:
                    return {"status": "UNKNOWN", "reason": "swap_log_abi_invalid",
                            "block_number": block_number}
                kind, _ = decoded
                log_address = str(log.get("address", "")).lower()
                log_index = log.get("logIndex")
                strict_quantity = isinstance(log_index, str) and bool(
                    re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", log_index))
                log_block_raw, log_tx_index_raw = log.get("blockNumber"), log.get("transactionIndex")
                if (log.get("removed") is not False
                        or not HASH_RE.fullmatch(str(log.get("transactionHash", "")))
                        or log.get("transactionHash", "").lower() != trigger_hash.lower()
                        or not HASH_RE.fullmatch(str(log.get("blockHash", "")))
                        or log.get("blockHash", "").lower() != block_hash.lower()
                        or not strict_quantity
                        or not isinstance(log_block_raw, str)
                        or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", log_block_raw)
                        or not isinstance(log_tx_index_raw, str)
                        or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", log_tx_index_raw)
                        or not ADDRESS_RE.fullmatch(log_address)):
                    return {"status": "UNKNOWN", "reason": "swap_log_identity_invalid",
                            "block_number": block_number}
                try:
                    log_block = r011._strict_hex_int(log.get("blockNumber"), "swap log block number")
                    log_tx_index = r011._strict_hex_int(log.get("transactionIndex"), "swap log transaction index")
                    parsed_log_index = int(log_index, 16)
                except Exception:
                    return {"status": "UNKNOWN", "reason": "swap_log_identity_invalid",
                            "block_number": block_number}
                if log_block != block_number or log_tx_index != tx_index:
                    return {"status": "UNKNOWN", "reason": "swap_log_receipt_position_mismatch",
                            "block_number": block_number}
                if parsed_log_index in seen_log_indices:
                    return {"status": "UNKNOWN", "reason": "swap_log_index_duplicate",
                            "block_number": block_number}
                seen_log_indices.add(parsed_log_index)
                known_kind = configured_protocols.get(log_address)
                if known_kind and known_kind != kind:
                    return {"status": "UNKNOWN", "reason": "swap_log_protocol_registry_mismatch",
                            "block_number": block_number}
                recognized.append({"address": log_address, "protocol": kind,
                                   "topic0": topic0, "log_index": log_index,
                                   "transaction_hash": trigger_hash.lower(),
                                   "block_hash": block_hash.lower(), "block_number": block_number,
                                   "transaction_index": tx_index, "abi_valid": True,
                                   "pool_registry_protocol": known_kind or None,
                                   "pool_registry_binding": ("target_pool_evidence" if known_kind
                                                             else "canonical_event_abi")})
            if receipt_status == 0 and recognized:
                return {"status": "UNKNOWN", "reason": "failed_receipt_contains_swap_logs",
                        "block_number": block_number}
            return {"status": "SWAP" if recognized else "NO_SWAP", "basis": "canonical_receipt_logs",
                    "transaction_hash": trigger_hash.lower(),
                    "block_number": block_number, "block_hash": block_hash.lower(),
                    "transaction_index": tx_index, "receipt_status": receipt_status,
                    "swap_logs": recognized}
        except Exception:
            return {"status": "UNKNOWN", "reason": "trigger_receipt_or_canonical_check_failed"}

    def run(self) -> list[dict]:
        try:
            return self._run()
        except Exception:
            if (self._current_nonce is not None and not self._send_attempted
                    and not self._nonce_settled):
                self.journal.append(nonce=self._current_nonce, route="*",
                                    status="NOT_SENT_DISCARDED",
                                    result=(self._cache or {}).get("hash", "no broadcast attempt"),
                                    errorclass="pre_broadcast_stop")
                self._cache = None
            raise
        finally:
            self.executor.shutdown(wait=True)

    def run_scheduled(self, seed: int, *, recording_manifest,
                      schedule: list[dict] | None = None) -> list[dict]:
        """Run seeded, non-trigger probes through the existing guarded R028 primitives."""
        if not self.scheduled_mode or not 1 <= self.max_triggers <= 50:
            raise RunnerError("scheduled mode requires the bounded campaign")
        if type(seed) is not int or seed < 0:
            raise RunnerError("random seed must be a nonnegative integer")
        nonce0 = self.config.get("starting_nonce")
        if type(nonce0) is not int or nonce0 < 0:
            raise RunnerError("scheduled starting nonce must be a nonnegative integer")
        if self.config.get("eoa", "").lower() != R028_EOA.lower():
            raise RunnerError("scheduled EOA must be the fixed R028 probe EOA")
        machine_id = getattr(self.journal, "machine_id", "")
        manifest_identity = None
        def checked_manifest():
            current = recording_manifest() if callable(recording_manifest) else recording_manifest
            normalized = validate_r046_recording_manifest(current, now_mono_ns=self.monotonic_ns(),
                                                          machine_id=machine_id)
            if manifest_identity is not None and any(
                    normalized[field] != manifest_identity[field]
                    for field in ("source_id", "machine_id", "clock_run_id", "source_sha256")):
                raise RunnerError("R046 recording source/run identity changed during campaign")
            return normalized
        manifest = checked_manifest()
        manifest_identity = manifest
        ttl = self.config.get("presign_cache_seconds", 60)
        try:
            ttl = Decimal(str(ttl))
        except (InvalidOperation, ValueError, TypeError):
            raise RunnerError("presign TTL invalid") from None
        if not ttl.is_finite() or not 0 < ttl <= 60:
            raise RunnerError("presign TTL must be in (0, 60]")
        from scripts.liq_wsnet.r046_scheduled_probe import build_schedule

        reserve = self._reserve()
        preflight = self.adapter.preflight()
        if (preflight.get("status") != "READ_ONLY_PREFLIGHT" or preflight.get("chainId") != 4663
                or preflight.get("key_opened") is not False):
            raise RunnerError("R011C read-only preflight not PASS")
        start_ns = self.monotonic_ns()
        schedule = schedule if schedule is not None else build_schedule(seed, start_ns, nonce0, count=self.max_triggers)
        if not isinstance(schedule, list) or len(schedule) != self.max_triggers or any(
                not isinstance(row, dict) for row in schedule):
            raise RunnerError("scheduled plan shape/count invalid")
        if any(type(row.get("nonce")) is not int or row["nonce"] < 0
               or type(row.get("index")) is not int
               or row.get("route") not in {"rh_official", "blockrazor_us"}
               or type(row.get("t_send_offset_ns")) is not int or row["t_send_offset_ns"] < 0
               for row in schedule):
            raise RunnerError("scheduled nonce, route, or monotonic time invalid")
        if any(b["t_send_offset_ns"] - a["t_send_offset_ns"] < 5_000_000_000
               for a, b in zip(schedule, schedule[1:])):
            raise RunnerError("scheduled send interval below five seconds")
        routes = {row["route"] for row in schedule}
        route_counts = {route: sum(row.get("route") == route for row in schedule)
                        for route in ("rh_official", "blockrazor_us")}
        if (len(schedule) != self.max_triggers or (self.max_triggers == 50 and
                (routes != {"rh_official", "blockrazor_us"}
                 or route_counts != {"rh_official": 25, "blockrazor_us": 25}))
                or [row.get("nonce") for row in schedule] != list(range(nonce0, nonce0 + self.max_triggers))):
            raise RunnerError("seeded route/nonce allocation invalid")
        if [row.get("index") for row in schedule] != list(range(self.max_triggers)):
            raise RunnerError("scheduled indices invalid")
        self.journal.append(nonce=nonce0, route="*", status="RUN_START", result="R046_scheduled_probe",
                            spend_usd=reserve, max_triggers=self.max_triggers, seed=seed,
                            route_counts=route_counts)
        signer = None
        last_t_send_ns = None
        journal_run_id = getattr(self.journal, "run_id", "")
        run_id, source_id = manifest["clock_run_id"], manifest["source_id"]
        if not isinstance(journal_run_id, str) or not journal_run_id:
            raise RunnerError("append-only journal run id missing")
        try:
            for row in schedule:
                current_manifest = checked_manifest()
                nonce, route = row["nonce"], row["route"]
                self._current_nonce, self._send_attempted, self._nonce_settled = nonce, False, False
                due_ns = max(start_ns + row["t_send_offset_ns"],
                             last_t_send_ns + 30_000_000_000 if last_t_send_ns is not None else start_ns)
                wait_ns = due_ns - self.monotonic_ns()
                if wait_ns > 0:
                    self.sleep(wait_ns / 1_000_000_000)
                deadline = self.clock() + float(self.config["timeout_seconds"])
                gas_limit = self._estimate_and_check_fees(deadline)
                warm = self.adapter.warm_status(route)
                if (not warm.get("socket_alive") or not warm.get("connection_reused")
                        or warm.get("warm_seconds", 0) < 1.0 or warm.get("limiter_wait_seconds", 0) > 0.005):
                    raise RunnerError(f"{route} persistent warm socket gate failed; no reconnect/retry")
                checked_manifest()
                signer = signer if signer is not None else self.adapter.load_signer()
                raw, tx_hash = self._sign_candidate(signer, nonce)
                self.journal.append(nonce=nonce, route="*", status="SIGNED", result=tx_hash,
                                    spend_usd="0", tx_to=R028_EOA, tx_value_wei=0,
                                    calldata_bytes=0, cached=True, gas_limit=gas_limit)
                armed_ns = self.monotonic_ns()
                self.journal.append(nonce=nonce, route="*", status="ARMED", result=tx_hash,
                                    raw_hash=hashlib.sha256(bytes(raw)).hexdigest(), gas_limit=gas_limit,
                                    cache_prepared_mono_ns=armed_ns, arm_monotonic_ns=armed_ns,
                                    worst_reserve_usd=str(reserve / Decimal(self.max_triggers)),
                                    clock_source="CLOCK_MONOTONIC", seed=seed, route_selected=route,
                                    source_id=source_id, machine_id=machine_id, clock_run_id=run_id,
                                    source_sha256=manifest["source_sha256"])
                if self.monotonic_ns() - armed_ns > int(ttl * Decimal(1_000_000_000)):
                    raise RunnerError("presign TTL exceeded before scheduled send")
                checked_manifest()
                self.journal.append(nonce=nonce, route="*", status="INTENT", result=tx_hash,
                                    spend_usd=reserve / Decimal(self.max_triggers), gas_limit=gas_limit,
                                    tx_to=R028_EOA, route_selected=route, seed=seed)
                outputs, errors = self._send_routes((route,), bytes(raw), tx_hash, nonce)
                actual = outputs.get(route)
                t_send_ns = actual.get("send_start_ns") if isinstance(actual, dict) else None
                receipt = self._recover(nonce, tx_hash, None, errors,
                                        self.clock() + float(self.config["timeout_seconds"]))
                actual_spend = self._settle_receipt(nonce, tx_hash, receipt)
                if type(t_send_ns) is not int or t_send_ns < armed_ns:
                    self.journal.append(nonce=nonce, route="*", status="STOP", result=tx_hash,
                                        errorclass="transport_send_clock_unknown", funds_status="SETTLED")
                    raise RunnerError("first transport call CLOCK_MONOTONIC timestamp UNKNOWN")
                if last_t_send_ns is not None and t_send_ns - last_t_send_ns < 30_000_000_000:
                    self.journal.append(nonce=nonce, route="*", status="STOP", result=tx_hash,
                                        errorclass="send_spacing_violation", funds_status="SETTLED")
                    raise RunnerError("actual send spacing below 30 seconds; stop UNKNOWN")
                self.journal.append(nonce=nonce, route="*", status="ROUTE_RESULT", result=tx_hash,
                                    route_selected=route, t_send_mono_ns=t_send_ns, seed=seed,
                                    source_id=source_id, machine_id=machine_id, clock_run_id=run_id,
                                    source_sha256=manifest["source_sha256"])
                self.journal.prior_spent = Decimal(str(self.journal.prior_spent)) + actual_spend
                self.journal.cumulative_spent = Decimal(str(self.journal.cumulative_spent)) + actual_spend
                last_t_send_ns = t_send_ns
                self._current_nonce = None
                self.results.append({"nonce": nonce, "tx_hash": tx_hash, "route": route,
                                     "t_send_mono_ns": t_send_ns, "spend_usd": str(actual_spend),
                                     "source_id": source_id, "machine_id": machine_id,
                                     "clock_run_id": run_id, "source_sha256": manifest["source_sha256"]})
                if errors:
                    raise RunnerError("route outcome UNKNOWN after canonical settlement; stop before next nonce")
            return self.results
        except Exception:
            if self._current_nonce is not None and not self._send_attempted and not self._nonce_settled:
                self.journal.append(nonce=self._current_nonce, route="*", status="NOT_SENT_DISCARDED",
                                    result="scheduled pre-broadcast stop", errorclass="pre_broadcast_stop")
            raise
        finally:
            self.executor.shutdown(wait=True)

    def _run(self) -> list[dict]:
        if type(self.config.get("starting_nonce")) is int:
            self._current_nonce = self.config["starting_nonce"]
        reserve = self._reserve()
        preflight = self._run_r046_readonly_preflight()
        if (preflight.get("status") != "READ_ONLY_PREFLIGHT" or preflight.get("chainId") != 4663
                or preflight.get("key_opened") is not False):
            raise RunnerError("R011C read-only preflight not PASS")
        signer = None
        nonce = int(self.config["starting_nonce"])
        self.journal.append(nonce=nonce, route="*", status="RUN_START", result="R028_trigger_run",
                            spend_usd=reserve, max_triggers=self.max_triggers,
                            experiment_window=self.r046_window)
        run_timeout = float(self.config.get("run_timeout_seconds", 900))
        run_limit = 600 if self.r046_triggered_mode else 1800
        if not 0 < run_timeout <= run_limit or not 0 < float(self.config.get("timeout_seconds", 0)) <= 1800:
            raise RunnerError("run_timeout_seconds and timeout_seconds must be in (0, 1800]")
        run_deadline = self.clock() + run_timeout
        triggers = 0
        self._current_nonce = nonce
        while triggers < self.max_triggers and self.clock() < run_deadline:
            self._current_nonce, self._send_attempted, self._nonce_settled = nonce, False, False
            # Keep the independent reader running during the global cadence wait;
            # dequeue and explicitly discard arrivals so none can become a delayed send.
            if cadence_remaining_seconds(self.last_send_start_mono, self.clock(), self.minimum_send_interval_seconds) > 0:
                cadence_wait_start = self.clock()
                self.journal.append(nonce=nonce, route="*", status="CADENCE_WAIT",
                                    result=f"global_send_start_min_{self.minimum_send_interval_seconds:g}s",
                                    remaining_seconds=cadence_remaining_seconds(self.last_send_start_mono, cadence_wait_start, self.minimum_send_interval_seconds))
            else:
                cadence_wait_start = None
            while (cadence_remaining_seconds(self.last_send_start_mono, self.clock(), self.minimum_send_interval_seconds) > 0
                   and self.clock() < run_deadline):
                remaining = cadence_remaining_seconds(self.last_send_start_mono, self.clock(), self.minimum_send_interval_seconds)
                before = self.clock()
                row = self.trigger_source.next_event(
                    min(run_deadline, before + min(self.cadence_poll_interval_seconds, remaining)))
                if row is not None:
                    self.journal.append(nonce=nonce, route="*", status="SKIPPED_CADENCE",
                                        result=row.get("tx_hash", "unknown"),
                                        actual_interval_seconds=self.clock() - self.last_send_start_mono)
                elif self.clock() <= before:
                    self.sleep(min(0.05, remaining))
            if cadence_wait_start is not None:
                self.journal.append(nonce=nonce, route="*", status="CADENCE_RESUME",
                                    result="cadence_wait_complete",
                                    elapsed_seconds=self.clock() - cadence_wait_start)
            if self.clock() >= run_deadline:
                break
            if self._cache is None:
                prep_start = self.clock()
                gas_limit = self._estimate_and_check_fees(
                    self.clock() + float(self.config["timeout_seconds"]))
                routes = self._choose_routes()
                signer = signer or self.adapter.load_signer()
                raw, tx_hash = self._sign_candidate(signer, nonce)
                self._cache = {"raw": bytes(raw), "hash": tx_hash.lower(), "nonce": nonce,
                               "gas": gas_limit, "prepared": self.clock(),
                               "warm_ns": int((self.clock() - prep_start) * 1e9), "routes": routes}
                self.journal.append(nonce=nonce, route="*", status="SIGNED", result=tx_hash.lower(),
                                    spend_usd="0", tx_to=self.config["eoa"], tx_value_wei=0,
                                    calldata_bytes=0, cached=True, gas_limit=gas_limit)
                arm_start_ns = self.monotonic_ns()
                self.journal.append(nonce=nonce, route="*", status="ARMED", result=tx_hash.lower(),
                                    raw_hash=hashlib.sha256(bytes(raw)).hexdigest(), gas_limit=gas_limit,
                                    cache_prepared_mono_ns=self.monotonic_ns(),
                                    arm_monotonic_ns=arm_start_ns, arm_generation=triggers + 1,
                                    worst_reserve_usd=str(reserve / self.max_triggers),
                                    clock_source="time.monotonic_ns")
                arm_sequence = getattr(self.trigger_source, "arm_sequence", None)
                if callable(arm_sequence):
                    armed_seq, drained_count = arm_sequence()
                    self.journal.append(nonce=nonce, route="*", status="PRE_ARM_DRAIN",
                                        result="discarded queued feed events through armed_seq",
                                        count=drained_count, armed_seq=armed_seq)
                self._cache["armed_ns"] = self.monotonic_ns()
            refresh_deadline = self._cache["prepared"] + float(self.config.get("presign_cache_seconds", 60))
            event_row = self.trigger_source.next_event(min(run_deadline, refresh_deadline))
            if event_row is None:
                if self.clock() >= run_deadline:
                    self.journal.append(nonce=nonce, route="*", status="NOT_SENT_DISCARDED",
                                        result=self._cache["hash"], errorclass="no_trigger")
                    self._cache = None
                    break
                self.journal.append(nonce=nonce, route="*", status="NOT_SENT_DISCARDED",
                                    result=self._cache["hash"], errorclass="presign_refresh")
                self._cache = None
                continue
            trigger = validate_trigger(event_row, self.target_pools, self.config.get("trusted_router_selectors"))
            if self.r046_triggered_mode and (type(trigger.frame_ordinal) is not int
                    or trigger.frame_ordinal < 0 or type(trigger.tx_ordinal) is not int or trigger.tx_ordinal < 0):
                raise RunnerError("R046 trigger frame/transaction ordinal UNKNOWN")
            match_ns = event_row.get("match_monotonic_ns")
            if (type(match_ns) is not int or trigger.recv_monotonic_ns > match_ns
                    or match_ns > self.monotonic_ns()):
                self.journal.append(nonce=nonce, route="*", status="NOT_SENT_DISCARDED", result=trigger.tx_hash,
                                    errorclass="trigger_timing_unavailable", timing_status="UNKNOWN")
                raise RunnerError("trigger timing unavailable or nonmonotonic; NOT_SENT_DISCARDED")
            now_ns = self.monotonic_ns()
            latest_seq = getattr(self.trigger_source, "latest_seen_seq", trigger.seq)
            reason, age_ns, seqdiff = stale_reason(trigger.recv_monotonic_ns, trigger.seq,
                                                   now_ns, self._cache.get("armed_ns", 0), latest_seq)
            if reason:
                self.journal.append(nonce=nonce, route="*", status="TRIGGER_STALE",
                                    result=trigger.tx_hash, stale_reason=reason,
                                    age_ns=age_ns, seqdiff=seqdiff, event_seq=trigger.seq,
                                    latest_seen_seq=latest_seq)
                continue
            if self.clock() >= refresh_deadline:
                self.journal.append(nonce=nonce, route="*", status="NOT_SENT_DISCARDED",
                                    result=self._cache["hash"], errorclass="expired_trigger_cache")
                self._cache = None
                continue
            routes = self._cache["routes"]
            evaluation_delay_ms = 0
            evaluation_group = "A"
            if self.r046_triggered_mode and self.r046_window is not None:
                plan_index = nonce - int(self.config.get("starting_nonce", -1))
                if (type(plan_index) is not int or not 0 <= plan_index < len(self._r046_trial_plan)
                        or self._r046_trial_plan[plan_index]["route"] != routes[0]):
                    raise RunnerError("R046 window route/delay plan does not match nonce allocation")
                evaluation_delay_ms = self._r046_trial_plan[plan_index]["evaluation_delay_ms"]
                evaluation_group = self._r046_trial_plan[plan_index]["evaluation_group"]
            delay_start_ns = self.monotonic_ns()
            if evaluation_delay_ms:
                self.sleep(evaluation_delay_ms / 1000)
            evaluation_delay_actual_ns = max(0, self.monotonic_ns() - delay_start_ns)
            if self.r046_triggered_mode and self.r046_window is not None:
                self.journal.append(nonce=nonce, route=routes[0], status="EVALUATION_DELAY",
                                    result=self._cache["hash"], window=self.r046_window,
                                    evaluation_group=evaluation_group,
                                    requested_ms=evaluation_delay_ms,
                                    actual_ns=evaluation_delay_actual_ns,
                                    delay_start_mono_ns=delay_start_ns,
                                    delay_end_mono_ns=self.monotonic_ns())
                delayed_now_ns = self.monotonic_ns()
                delayed_latest_seq = getattr(self.trigger_source, "latest_seen_seq", trigger.seq)
                delayed_reason, delayed_age_ns, delayed_seqdiff = stale_reason(
                    trigger.recv_monotonic_ns, trigger.seq, delayed_now_ns,
                    self._cache.get("armed_ns", 0), delayed_latest_seq)
                if delayed_reason:
                    self.journal.append(nonce=nonce, route="*", status="TRIGGER_STALE",
                                        result=trigger.tx_hash, stale_reason=delayed_reason,
                                        age_ns=delayed_age_ns, seqdiff=delayed_seqdiff,
                                        event_seq=trigger.seq, latest_seen_seq=delayed_latest_seq,
                                        after_evaluation_delay=True)
                    continue
                age_ns, seqdiff = delayed_age_ns, delayed_seqdiff
                if self.clock() >= refresh_deadline:
                    self.journal.append(nonce=nonce, route="*", status="NOT_SENT_DISCARDED",
                                        result=self._cache["hash"],
                                        errorclass="expired_cache_after_evaluation_delay",
                                        evaluation_delay_requested_ms=evaluation_delay_ms,
                                        evaluation_delay_actual_ns=evaluation_delay_actual_ns)
                    self._cache = None
                    continue
            hot_fsync_start = getattr(self.journal, "all_fsync_count", getattr(self.journal, "caller_fsync_count", lambda: None))()
            self.journal.append(nonce=nonce, route="*", status="INTENT", result="zero-self-transfer",
                                spend_usd=reserve / self.max_triggers,
                                gas_limit=int(self.config["gas_limit"]), tx_to=self.config["eoa"])
            raw, tx_hash = self._cache["raw"], self._cache["hash"]
            self.journal.append(nonce=nonce, route="*", status="PENDING", result=tx_hash,
                                intent_routes=",".join(routes),
                                worst_reserve_usd=str(reserve / self.max_triggers))
            self.journal.append(nonce=nonce, route="*", status="TRIGGER", result=trigger.tx_hash,
                                trigger_seq=trigger.seq, trigger_recv_mono_ns=trigger.recv_monotonic_ns,
                                trigger_pool=trigger.pool_address, evidence_sha256=trigger.evidence_sha256,
                                age_ns=age_ns, seqdiff=seqdiff, frame_ordinal=trigger.frame_ordinal,
                                tx_ordinal=trigger.tx_ordinal, selector=trigger.selector,
                                trigger_classification="router_selector_proxy",
                                experiment_window=self.r046_window,
                                evaluation_delay_requested_ms=evaluation_delay_ms,
                                evaluation_delay_actual_ns=evaluation_delay_actual_ns)
            selected = set(routes)
            outputs, errors = self._send_routes(routes, bytes(raw), tx_hash, nonce)
            hot_fsync_end = getattr(self.journal, "all_fsync_count", getattr(self.journal, "caller_fsync_count", lambda: None))()
            if "blockrazor_us" not in selected and not self.r046_triggered_mode:
                self.journal.append(nonce=nonce, route="blockrazor_us", status="SKIPPED_THROTTLE",
                                    result=tx_hash, reason="last BR SEND_START < 6s")
            send_start_ns = min((x.get("send_start_ns", trigger.recv_monotonic_ns) for x in outputs.values()),
                                default=time.monotonic_ns())
            if type(match_ns) is not int or not trigger.recv_monotonic_ns <= match_ns <= send_start_ns:
                raise RunnerError("trigger timing unavailable or nonmonotonic; timing UNKNOWN")
            timing = {"recv_to_match_ns": match_ns-trigger.recv_monotonic_ns,
                      "recv_to_decode_ns": event_row.get("recv_to_decode_ns"),
                      "decode_to_match_ns": event_row.get("decode_to_match_ns"),
                      "queue_delay_ns": event_row.get("queue_delay_ns"),
                      "match_to_send_start_ns": send_start_ns-match_ns,
                      "arming_prep_ns": self._cache["warm_ns"],
                      "send_start_to_ack_ns": {name: (outputs[name].get("send_end_ns", 0)-outputs[name].get("send_start_ns", 0)
                                                       if name in outputs else None) for name in routes},
                      "presign_warm_ns": self._cache["warm_ns"],
                      "evaluation_delay_requested_ms": evaluation_delay_ms,
                      "evaluation_delay_actual_ns": evaluation_delay_actual_ns,
                      "recv_to_send_ns": send_start_ns-trigger.recv_monotonic_ns}
            receipt = self._recover(nonce, tx_hash, trigger, errors,
                                    self.clock() + float(self.config["timeout_seconds"]))
            actual_spend = self._settle_receipt(nonce, tx_hash, receipt)
            seq_deadline = self.clock() + self.observation_timeout_seconds
            competitor = None if self.r046_triggered_mode else self._observe_after(trigger, tx_hash, seq_deadline)
            block_number = r011._strict_hex_int(receipt["blockNumber"], "block number")
            positions = self._canonical_positions(
                [trigger.tx_hash, tx_hash] + ([competitor["tx_hash"]] if competitor else []),
                self.clock() + float(self.config["timeout_seconds"]))
            trigger_position, own_position = positions.get(trigger.tx_hash.lower()), positions.get(tx_hash.lower())
            if own_position is None:
                raise RunnerError("own tx absent from canonical block position; UNKNOWN")
            if competitor:
                competitor["canonical_position"] = positions.get(competitor["tx_hash"].lower())
            swap_evidence = (self._posthoc_trigger_swap_evidence(
                trigger.tx_hash, self.clock() + float(self.config["timeout_seconds"]))
                if self.r046_triggered_mode else None)
            trigger_block = swap_evidence.get("block_number") if swap_evidence else None
            own_block = own_position.get("block_number")
            block_delta = (own_block - trigger_block if type(own_block) is int and type(trigger_block) is int else None)
            row = {"nonce": nonce, "tx_hash": tx_hash, "trigger_seq": trigger.seq,
                   "frame_ordinal": trigger.frame_ordinal, "tx_ordinal": trigger.tx_ordinal,
                   "block_number": block_number,
                   "trigger_position": trigger_position, "own_canonical_position": own_position,
                   "competitor": competitor, "routes_attempted": list(routes),
                   "route_ack_count": len(outputs), "route_unknown_count": len(errors),
                   "timing_ns": timing, "settled_spend_usd": str(actual_spend),
                   "hotpath_fsync_count": (hot_fsync_end - hot_fsync_start
                                           if hot_fsync_start is not None and hot_fsync_end is not None else None),
                   "sample_quality": "OBSERVED_PROXY" if trigger_position is not None and competitor
                                     and competitor.get("canonical_position") is not None else "UNKNOWN"}
            if self.r046_triggered_mode:
                row.update({"route": routes[0], "trigger_ref": "feed_message_seq",
                            "trigger_hash": trigger.tx_hash, "frame_ordinal": trigger.frame_ordinal,
                            "tx_ordinal": trigger.tx_ordinal, "trigger_selector": trigger.selector,
                            "seed": self.seed, "frame_sampled": event_row.get("r046_frame_sampled", True),
                            "frame_sampling_probability": event_row.get("r046_sampling_probability", 1.0),
                   "trigger_selector_proof": {"router": trigger.router_address,
                                                       "selector": trigger.selector,
                                                       "calldata_sha256": trigger.evidence_sha256,
                                                       "classification": "router_selector_proxy_not_receipt_swap"},
                            "trigger_pool": trigger.pool_address,
                            "trigger_swap_receipt_proof": swap_evidence,
                            "evaluation_group": evaluation_group,
                            "evaluation_delay_requested_ms": evaluation_delay_ms,
                            "evaluation_delay_actual_ns": evaluation_delay_actual_ns,
                            "experiment_window": self.r046_window,
                            "trigger_block_n": trigger_block, "own_block_n_plus_k": own_block,
                            "k": block_delta,
                            "own_transaction_index": own_position.get("transaction_index"),
                            "candidate_in_n_plus_1": block_delta == 1})
            self.results.append(row)
            if self.r046_triggered_mode:
                self.journal.append(nonce=nonce, route=routes[0], status="ROUTE_RESULT",
                                    result=tx_hash, trigger_hash=trigger.tx_hash,
                                    trigger_ref="feed_message_seq",
                                    frame_ordinal=trigger.frame_ordinal, tx_ordinal=trigger.tx_ordinal,
                                    trigger_block_n=trigger_block, own_block_n_plus_k=own_block,
                                    k=block_delta, own_transaction_index=own_position.get("transaction_index"),
                                    selector=trigger.selector,
                                    trigger_pool=trigger.pool_address,
                                    experiment_window=self.r046_window,
                                    evaluation_group=evaluation_group,
                                    evaluation_delay_requested_ms=evaluation_delay_ms,
                                    evaluation_delay_actual_ns=evaluation_delay_actual_ns,
                                    swap_classification=swap_evidence.get("status"),
                                    swap_proof_basis=swap_evidence.get("basis", "UNKNOWN"))
            if self.results_path is not None:
                _persist_results(self.results_path, self.results)
            if self.r046_triggered_mode and swap_evidence.get("status") == "UNKNOWN":
                self.journal.append(nonce=nonce, route="*", status="STOP", result=trigger.tx_hash,
                                    errorclass="trigger_block_mapping_unknown", funds_status="SETTLED")
                raise RunnerError("R046 trigger receipt/block mapping UNKNOWN; stop after canonical own settlement")
            if errors:
                raise RunnerError("canonical fee settled but a route outcome was UNKNOWN; stop before next nonce")
            nonce += 1
            triggers += 1
            self._cache = None
        if self._cache is not None and not self._send_attempted and not self._nonce_settled:
            self.journal.append(nonce=self._cache["nonce"], route="*", status="NOT_SENT_DISCARDED",
                                result=self._cache["hash"], errorclass="run_end_without_broadcast")
            self._cache = None
        if triggers == 0 and self._current_nonce == nonce:
            self._current_nonce = None
        return self.results


def _config_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _persist_results(path: Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps({"results": rows}, sort_keys=True, separators=(",", ":")) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(payload)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)


def _load_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raise RunnerError("configuration/proof JSON unreadable") from None
    if not isinstance(value, dict):
        raise RunnerError("configuration/proof must be an object")
    return value


def validate_budget_ledger(ledger_path: Path, journal_path: Path, *, utc_today=None) -> dict:
    """Recompute carry-in from dated, hashed settled records before any signer access."""
    utc_today = utc_today or datetime.now(timezone.utc).date().isoformat()
    doc = _load_json(ledger_path)
    source = doc.get("source_journal")
    if not isinstance(source, dict) or not source.get("path") or not source.get("sha256"):
        raise RunnerError("budget carry-in source path/SHA missing; ledger UNKNOWN")
    source_path = Path(source["path"])
    if source_path.resolve() == Path(journal_path).resolve():
        raise RunnerError("R028 journal must be independent from carry-in source")
    try:
        raw = source_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["sha256"]:
            raise RunnerError("budget carry-in source SHA mismatch")
        rows = [json.loads(line) for line in raw.splitlines() if line]
        run_dates = {}
        for row in rows:
            run_id = row.get("task_run_id", "")
            match = re.search(r"(20\d{6})T", run_id)
            if not match:
                raise RunnerError("carry-in record has no real UTC run date")
            run_dates[run_id] = f"{match.group(1)[:4]}-{match.group(1)[4:6]}-{match.group(1)[6:8]}"
    except RunnerError:
        raise
    except Exception:
        raise RunnerError("budget carry-in source unreadable or malformed") from None
    settled = [row for row in rows if row.get("status") == "SETTLED"]
    cumulative = sum((Decimal(str(row.get("spend_usd", "0"))) for row in settled), Decimal("0"))
    today = sum((Decimal(str(row.get("spend_usd", "0"))) for row in settled
                 if run_dates.get(row.get("task_run_id")) == utc_today), Decimal("0"))
    unresolved = set()
    for row in rows:
        key = (row.get("task_run_id"), row.get("nonce"))
        if row.get("status") in {"SETTLED", "CONFIRMED", "NOT_SENT_DISCARDED", "RECONCILED_NOT_ONCHAIN"}:
            unresolved.discard(key)
        elif row.get("status") in {"ARMED", "INTENT", "SIGNED", "PENDING", "SEND_START", "UNKNOWN",
                                   "CANONICAL_WINNER", "RECEIPT", "LOSS_ACK", "INVALID"}:
            unresolved.add(key)
        # Cadence statuses are intentionally neutral to budget and nonce reducers.
    if unresolved:
        raise RunnerError("carry-in has unresolved spend/nonce reserve; UNKNOWN remains reserved")
    if doc.get("coverage_complete") is not True or doc.get("through_utc") != f"{utc_today}T00:00:00Z":
        raise RunnerError("complete dated carry-in ledger unavailable; fail closed before signer")
    if Decimal(str(doc.get("cumulative_settled_usd", "-1"))) != cumulative:
        raise RunnerError("budget ledger cumulative amount disagrees with source journal")
    if Decimal(str(doc.get("today_settled_usd", "-1"))) != today:
        raise RunnerError("budget ledger UTC-day amount disagrees with source journal")
    return {"cumulative_spent": cumulative, "today_spent": today,
            "source_sha256": source["sha256"], "settled_rows": len(settled)}


def summarize_r028_journal(path: Path, *, utc_today=None) -> dict:
    utc_today = utc_today or datetime.now(timezone.utc).date().isoformat()
    path = Path(path)
    if not path.exists():
        return {"cumulative_spent": Decimal("0"), "today_spent": Decimal("0"), "today_trigger_count": 0}
    try:
        rows = [json.loads(line) for line in path.read_bytes().splitlines() if line]
        for row in rows:
            stamp = datetime.fromisoformat(row["timestamp_utc"].replace("Z", "+00:00"))
            if stamp.tzinfo is None or row.get("utc_date") != stamp.astimezone(timezone.utc).date().isoformat():
                raise ValueError("invalid UTC timestamp/date")
    except Exception:
        raise RunnerError("R028 journal lacks valid per-record UTC timestamps; budget UNKNOWN") from None
    settled = [row for row in rows if row.get("status") == "SETTLED"]
    today_settled = [row for row in settled if row["utc_date"] == utc_today]
    triggers = sum(1 for row in rows if row.get("status") == "TRIGGER" and row["utc_date"] == utc_today)
    unresolved = set()
    for row in rows:
        key = (row.get("task_run_id"), row.get("nonce"))
        if row.get("status") in {"SETTLED", "CONFIRMED", "NOT_SENT_DISCARDED", "RECONCILED_NOT_ONCHAIN"}:
            unresolved.discard(key)
        elif row.get("status") in {"ARMED", "INTENT", "SIGNED", "PENDING", "SEND_START", "UNKNOWN",
                                    "CANONICAL_WINNER", "RECEIPT", "LOSS_ACK", "INVALID"}:
            unresolved.add(key)
    return {"cumulative_spent": sum((Decimal(str(r.get("spend_usd", "0"))) for r in settled), Decimal("0")),
            "today_spent": sum((Decimal(str(r.get("spend_usd", "0"))) for r in today_settled), Decimal("0")),
            "today_trigger_count": triggers, "unresolved_nonce_count": len(unresolved),
            "not_sent_discarded_count": sum(1 for row in rows if row.get("status") == "NOT_SENT_DISCARDED")}


def preflight_cli(config_path: Path, out_path: Path, deadline_epoch: float) -> int:
    config = validate_live_config(_load_json(config_path))
    adapter = R011CProductionAdapter(config)
    result = adapter.preflight()
    evidence = {"status": "PREFLIGHT_PASS", "runner_sha256": _config_sha(Path(__file__)),
                "config_sha256": _config_sha(config_path), "generated_utc": datetime.now(timezone.utc).isoformat(),
                "key_opened": False, "chainId": result["chainId"], "nonce": result["nonce"],
                "latest_nonce": result["latest_nonce"], "routes": result["routes"]}
    if evidence["nonce"] != evidence["latest_nonce"]:
        evidence["status"] = "PREFLIGHT_UNKNOWN"
    out_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, separators=(",", ":")))
    return 0 if evidence["status"] == "PREFLIGHT_PASS" else 2


def _validate_g018_pool_evidence(pool_doc: dict) -> tuple[str, dict]:
    """Validate hash-bound G018 samples; selector support comes from literal calldata hits."""
    if not isinstance(pool_doc, dict) or pool_doc.get("schema") != "r035-g018-calldata-pool-evidence-v1" or pool_doc.get("status") != "PASS":
        raise RunnerError("G018 evidence schema/status invalid")
    pool = str(pool_doc.get("target_pool", "")).lower()
    if not re.fullmatch(r"0x[0-9a-f]{40}", pool) or pool_doc.get("pool_kind") != "V3" or str(pool_doc.get("swap_topic", "")).lower() != SWAP_TOPIC:
        raise RunnerError("G018 target pool/topic identity invalid")
    sources = pool_doc.get("source_artifacts")
    required_sources = {"candidate_pairs.jsonl", "validated_swap_logs.jsonl", "analysis_result.json", "feed_raw_gzip"}
    if not isinstance(sources, dict) or set(sources) != required_sources or any(not re.fullmatch(r"[0-9a-f]{64}", str(v)) for v in sources.values()):
        raise RunnerError("G018 source artifact SHA set invalid")
    counts = pool_doc.get("typed_counts")
    fields = ("candidate_pair_rows", "unique_pair_tuples", "unique_candidate_tx_hashes", "recovered_unique_candidate_tx_hashes", "literal_match_unique_tx_hashes", "validated_same_pool_swap_join_count", "proxy_min_distinct_successful_swap_tx")
    if not isinstance(counts, dict) or any(type(counts.get(k)) is not int or counts[k] < 0 for k in fields):
        raise RunnerError("G018 typed counts invalid")
    rank_doc=pool_doc.get("rank_provenance", {})
    if rank_doc.get("rank_metric") != "unique_pool_trigger_candidate_sender_tuples":
        raise RunnerError("G018 ranking metric missing or unsupported")
    top = rank_doc.get("ranked_top5")
    if rank_doc.get("dedup_key") != ["pool_kind", "pool_address", "trigger_tx", "bot_tx", "bot_sender"]:
        raise RunnerError("G018 rank dedup key invalid")
    if (not isinstance(top,list) or not top or any(not isinstance(row,dict) or type(row.get("rank")) is not int or row["rank"] != i+1
            or type(row.get("candidate_pair_rows")) is not int or type(row.get("unique_pool_trigger_candidate_sender_tuples")) is not int
            for i,row in enumerate(top))
            or [(r["unique_pool_trigger_candidate_sender_tuples"],r["pool_address"]) for r in top] != sorted(
                [(r["unique_pool_trigger_candidate_sender_tuples"],r["pool_address"]) for r in top], key=lambda x:(-x[0],x[1]))):
        raise RunnerError("G018 ranked candidate provenance ordering invalid")
    if (type(pool_doc.get("rank")) is not int or pool_doc["rank"] != 1 or not isinstance(top, list) or not top
        or type(top[0].get("rank")) is not int or top[0]["rank"] != 1 or str(top[0].get("pool_address", "")).lower() != pool
        or type(top[0].get("candidate_pair_rows")) is not int or top[0]["candidate_pair_rows"] != counts["candidate_pair_rows"]
        or type(top[0].get("unique_pool_trigger_candidate_sender_tuples")) is not int
        or top[0]["unique_pool_trigger_candidate_sender_tuples"] != counts["unique_pair_tuples"]
        or counts["candidate_pair_rows"] < 5 or counts["unique_pair_tuples"] < 5
        or counts["unique_candidate_tx_hashes"] != counts["recovered_unique_candidate_tx_hashes"]):
        raise RunnerError("G018 pool rank/provenance invalid")
    threshold = pool_doc.get("proxy_threshold")
    if (not isinstance(threshold, dict) or type(threshold.get("minimum_distinct_tx")) is not int
            or threshold["minimum_distinct_tx"] < 5 or threshold["minimum_distinct_tx"] != counts["proxy_min_distinct_successful_swap_tx"]
            or threshold.get("basis") != "distinct signed tx hashes each independently matched to a validated V3 Swap log at exact target pool with canonical topic0; proxy threshold only, not causal priority evidence"):

        raise RunnerError("G018 proxy threshold invalid")
    samples = pool_doc.get("samples")
    if not isinstance(samples, list) or len(samples) < threshold["minimum_distinct_tx"]:
        raise RunnerError("G018 distinct sample threshold not met")
    seen, derived = set(), {}
    for sample in samples:
        if not isinstance(sample, dict): raise RunnerError("G018 sample malformed")
        tx = str(sample.get("tx_hash", "")).lower(); calldata = sample.get("calldata", "")
        if not re.fullmatch(r"0x[0-9a-f]{64}", tx) or tx in seen: raise RunnerError("G018 sample tx hash repeated or malformed")
        seen.add(tx)
        if not isinstance(calldata, str) or not re.fullmatch(r"0x(?:[0-9a-f]{2}){4,}", calldata): raise RunnerError("G018 signed calldata malformed")
        if hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest() != sample.get("calldata_sha256"): raise RunnerError("G018 calldata SHA mismatch")
        router=sample.get("router"); selector=sample.get("selector")
        if not isinstance(router,str) or not re.fullmatch(r"0x[0-9a-f]{40}",router) or selector != calldata[:10] or not re.fullmatch(r"0x[0-9a-f]{8}",str(selector)): raise RunnerError("G018 router-selector malformed or mismatched")
        offset=sample.get("pool_byte_offset")
        if type(offset) is not int or offset < 0 or calldata[2:].find(pool[2:]) != offset*2: raise RunnerError("G018 target pool literal/byte offset mismatch")
        candidate=sample.get("candidate_pair")
        if (not isinstance(candidate,dict) or candidate.get("pool_kind")!="V3"
                or str(candidate.get("pool_address","")).lower()!=pool
                or tx not in {str(candidate.get("trigger_tx","")).lower(),str(candidate.get("bot_tx","")).lower()}
                or not re.fullmatch(r"0x[0-9a-f]{40}",str(candidate.get("bot_sender","")).lower())):
            raise RunnerError("G018 sample is not bound to a same-pool candidate pair")
        log=sample.get("swap_log")
        if not isinstance(log,dict) or str(log.get("transaction_hash","")).lower()!=tx or str(log.get("pool_address","")).lower()!=pool or log.get("kind")!="V3" or log.get("removed") is not False or str(log.get("topic0","")).lower()!=SWAP_TOPIC or not re.fullmatch(r"0x[0-9a-f]{64}",str(log.get("block_hash","")).lower()) or not re.fullmatch(r"0x[0-9a-f]+",str(log.get("block_number","")).lower()) or not re.fullmatch(r"0x[0-9a-f]+",str(log.get("log_index","")).lower()): raise RunnerError("G018 same-pool validated Swap log join invalid")
        derived.setdefault(router,set()).add(selector)
    if len(seen)!=counts["literal_match_unique_tx_hashes"] or len(seen)!=counts["validated_same_pool_swap_join_count"] or len(seen)<threshold["minimum_distinct_tx"]: raise RunnerError("G018 sample counts do not meet distinct joined-tx threshold")
    trusted=pool_doc.get("trusted_router_selectors"); expected={r:sorted(v) for r,v in sorted(derived.items())}
    if trusted!=expected: raise RunnerError("G018 trusted router-selector set differs from joined samples")
    return pool,trusted


def _validate_r037_router_evidence(doc: dict) -> tuple[list[str], dict]:
    """Verify top-five candidate pools and selector proxy samples without claiming actual pool touch."""
    if not isinstance(doc, dict) or doc.get("schema") != "r037-g018-router-selector-evidence-v1" or doc.get("status") != "PASS":
        raise RunnerError("R037 router-selector evidence schema/status invalid")
    pools = doc.get("candidate_pools"); ranked = doc.get("ranked_top5")
    if (not isinstance(pools, list) or not 2 <= len(pools) <= 5 or len(set(str(x).lower() for x in pools)) != len(pools)
            or any(not re.fullmatch(r"0x[0-9a-f]{40}", str(x)) for x in pools)
            or not isinstance(ranked, list) or [x.get("pool_address", "").lower() for x in ranked] != pools
            or any(x.get("rank") != i + 1 or type(x.get("unique_pool_trigger_candidate_sender_tuples")) is not int
                   or x["unique_pool_trigger_candidate_sender_tuples"] < 1 for i, x in enumerate(ranked))):
        raise RunnerError("R037 top-five candidate pool ranking invalid")
    sources = doc.get("source_artifacts")
    expected_sources = {"candidate_pairs.jsonl", "validated_swap_logs.jsonl", "analysis_result.json", "feed_tx_index.jsonl", "feed_raw_gzip"}
    if not isinstance(sources, dict) or set(sources) != expected_sources or any(not re.fullmatch(r"[0-9a-f]{64}", str(v)) for v in sources.values()):
        raise RunnerError("R037 source artifact SHA set invalid")
    samples = doc.get("samples"); derived = {}
    if not isinstance(samples, list) or len(samples) < 2:
        raise RunnerError("R037 selector proxy requires at least two actual joined samples")
    seen = set()
    for s in samples:
        tx, pool = str(s.get("tx_hash", "")).lower(), str(s.get("pool", "")).lower()
        calldata, router, selector = s.get("calldata", ""), str(s.get("router", "")).lower(), str(s.get("selector", "")).lower()
        sample_key = (pool, tx)
        if (not re.fullmatch(r"0x[0-9a-f]{64}", tx) or sample_key in seen or pool not in pools
                or not re.fullmatch(r"0x(?:[0-9a-f]{2}){4,}", str(calldata))
                or not re.fullmatch(r"0x[0-9a-f]{40}", router) or selector != calldata[:10]
                or hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest() != s.get("calldata_sha256")):
            raise RunnerError("R037 signed sample calldata/route binding invalid")
        pair, log = s.get("candidate_pair"), s.get("swap_log")
        if (not isinstance(pair, dict) or str(pair.get("pool", "")).lower() != pool
                or tx not in {str(pair.get("trigger_tx", "")).lower(), str(pair.get("bot_tx", "")).lower()}
                or not isinstance(log, dict) or str(log.get("transaction_hash", "")).lower() != tx
                or str(log.get("pool_address", "")).lower() != pool or log.get("removed") is not False
                or str(log.get("topic0", "")).lower() != (V4_SWAP_TOPIC if log.get("kind") == "V4" else SWAP_TOPIC)
                or str(log.get("kind", "")).upper() != str(s.get("pool_kind", "")).upper()
                or not re.fullmatch(r"0x[0-9a-f]{64}", str(log.get("block_hash", "")).lower())):
            raise RunnerError("R037 candidate / successful Swap log join invalid")
        seen.add(sample_key); derived.setdefault(router, set()).add(selector)
    trusted = doc.get("trusted_router_selectors")
    expected = {r: sorted(v) for r, v in sorted(derived.items())}
    if trusted != expected:
        raise RunnerError("R037 trusted selectors differ from actual successful samples")
    return pools, trusted


def _pool_protocols_from_evidence(pool_doc: dict, target: dict) -> dict[str, str]:
    """Carry explicit pool/protocol bindings from the reviewed target evidence."""
    topic_kinds = {SWAP_V2_TOPIC: "V2", SWAP_TOPIC: "V3", V4_SWAP_TOPIC.lower(): "V4"}
    raw_pools = target.get("candidate_pools", [target.get("pool_address", "")])
    pools = {str(x).lower() for x in raw_pools if isinstance(x, str)}
    result = {}

    def add(row: dict, fallback_kind: str = ""):
        address = str(row.get("pool_address", row.get("address", ""))).lower()
        if address not in pools:
            return
        basis = row.get("pool_registry_basis", {})
        topic = str(row.get("swap_topic", basis.get("swap_topic", ""))).lower()
        kind = str(row.get("pool_kind", fallback_kind or topic_kinds.get(topic, ""))).upper()
        if kind in {"V2", "V3", "V4"}:
            result[address] = kind

    fallback = str(pool_doc.get("pool_kind", "")).upper()
    for address in pools:
        if fallback in {"V2", "V3", "V4"}:
            result[address] = fallback
    for key in ("ranked_top5", "candidates", "top_candidates", "samples"):
        rows = pool_doc.get(key, [])
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            add(row, fallback)
            sample_pool = row.get("pool")
            sample_kind = str(row.get("pool_kind", fallback)).upper()
            if isinstance(sample_pool, str) and sample_pool.lower() in pools:
                if sample_kind in {"V2", "V3", "V4"}:
                    result[sample_pool.lower()] = sample_kind
    return result


def main(argv=None, *, _fake_deps=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="explicit live mode; default has no I/O")
    parser.add_argument("--ack-live-risk", action="store_true")
    parser.add_argument("--accepted-runner-sha256")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--preflight-output", type=Path)
    parser.add_argument("--deadline-utc")
    parser.add_argument("--preflight-proof", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--results-output", type=Path)
    parser.add_argument("--task-run-id")
    parser.add_argument("--target-pool-evidence", type=Path)
    parser.add_argument("--trigger-stream", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--budget-ledger", type=Path)
    parser.add_argument("--max-triggers", type=int, default=5)
    parser.add_argument("--scheduled-probe", action="store_true",
                        help="run the explicitly reviewed seeded non-trigger single-route campaign")
    parser.add_argument("--r046-triggered-probe", action="store_true",
                        help="run the R046 seeded 50-item single-route feed-triggered probe")
    parser.add_argument("--r046-mode-config", type=Path,
                        default=Path(__file__).with_name("r046_triggered_mode.json"))
    parser.add_argument("--seed", type=int)
    parser.add_argument("--r046-window", choices=("IMMEDIATE", "MARKET"))
    parser.add_argument("--recording-manifest", type=Path)
    parser.add_argument("--offline-sample-config", type=Path)
    args = parser.parse_args(argv)
    if not args.live:
        sample_result = None
        if args.offline_sample_config:
            sample_result = validate_r046_offline_sample(_load_json(args.offline_sample_config))
        print(json.dumps({"mode": "offline_prototype", "sender_state": "UNARMED", "network": False, "key_read": False,
                          "signing": False, "broadcast": False, "sample_check": sample_result},
                         sort_keys=True, separators=(",", ":")))
        return 0 if sample_result is None or sample_result["status"] == "PASS" else 2
    if not args.ack_live_risk or not args.config:
        raise RunnerError("live mode requires --ack-live-risk and config")
    runner_sha = _config_sha(Path(__file__))
    if args.accepted_runner_sha256 != runner_sha:
        raise RunnerError("new runner SHA has not been accepted")
    config = validate_live_config(_load_json(args.config))
    if args.preflight_only:
        if not args.preflight_output:
            raise RunnerError("--preflight-output is required")
        deadline_epoch = (datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00")).timestamp()
                          if args.deadline_utc else time.time()+60)
        return preflight_cli(args.config, args.preflight_output, deadline_epoch)
    if args.scheduled_probe and args.r046_triggered_probe:
        raise RunnerError("scheduled and R046 triggered probe modes are mutually exclusive")
    if args.r046_triggered_probe:
        from scripts.liq_wsnet.r046_triggered_mode import validate_mode_config
        validate_mode_config(_load_json(args.r046_mode_config))
        if args.r046_window not in {"IMMEDIATE", "MARKET"}:
            raise RunnerError("R046 triggered campaign requires --r046-window IMMEDIATE|MARKET")
        config["r046_window"] = args.r046_window
    if (args.scheduled_probe or args.r046_triggered_probe) and (type(args.seed) is not int or args.seed < 0):
        raise RunnerError("probe mode requires a nonnegative --seed")
    if args.trigger_stream is not None:
        raise RunnerError("file tail trigger source prohibited; feed reader must run in process with trigger recognition")
    required_paths = (args.preflight_proof, args.journal, args.task_run_id, args.budget_ledger)
    if args.scheduled_probe:
        required_paths += (args.recording_manifest,)
    if not all(required_paths) or (not args.scheduled_probe and not args.target_pool_evidence):
        raise RunnerError("live run requires proof, independent journal, and complete dated budget ledger")
    proof = _load_json(args.preflight_proof)
    if (proof.get("status") != "PREFLIGHT_PASS" or proof.get("key_opened") is not False
            or proof.get("runner_sha256") != runner_sha
            or proof.get("config_sha256") != _config_sha(args.config)):
        raise RunnerError("preflight proof does not match reviewed runner/config SHA")
    if args.scheduled_probe or args.r046_triggered_probe:
        if args.max_triggers != 50:
            raise RunnerError("R046 probe mode requires exactly 50 triggers")
    elif type(args.max_triggers) is not int or not 1 <= args.max_triggers <= (50 if args.r046_triggered_probe else 20):
        raise RunnerError("initial campaign must be 1..20 triggers")
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal, choose_target_pool
    pool_doc = _load_json(args.target_pool_evidence) if args.target_pool_evidence else None
    if not args.scheduled_probe and (Path(str(config.get("target_pool_evidence_path", ""))).resolve() != args.target_pool_evidence.resolve()
            or config.get("target_pool_evidence_sha256") != _config_sha(args.target_pool_evidence)):
        raise RunnerError("stage2 target-pool evidence is UNKNOWN or not config-SHA bound")
    if args.scheduled_probe:
        target = {"pool_address": ""}
    elif pool_doc.get("schema") == "r037-g018-router-selector-evidence-v1":
        g018_pools, g018_trusted = _validate_r037_router_evidence(pool_doc)
        if [str(x).lower() for x in config.get("candidate_pools", [])] != g018_pools:
            raise RunnerError("config candidate pool set differs from verified R037 evidence")
        if config.get("trusted_router_selectors") != g018_trusted:
            raise RunnerError("config router-selector set differs from verified R037 samples")
        target={"pool_address":g018_pools[0], "candidate_pools":g018_pools}
        config["trusted_router_selectors"]=g018_trusted; g018_schema=True
    elif pool_doc.get("schema") == "r035-g018-calldata-pool-evidence-v1":
        g018_pool, g018_trusted = _validate_g018_pool_evidence(pool_doc)
        if str(config.get("target_pool", "")).lower() != g018_pool:
            raise RunnerError("config target_pool differs from verified G018 top pool")
        if config.get("trusted_router_selectors") != g018_trusted:
            raise RunnerError("config router-selector set differs from verified G018 samples")
        target={"pool_address":g018_pool}; config["trusted_router_selectors"]=g018_trusted; g018_schema=True
    else:
        if (pool_doc.get("status")!="PASS" or pool_doc.get("method")!="unique_signed_tx_to_selector_calldata_contains_registry_pool"
                or not re.fullmatch(r"[0-9a-f]{64}",str(pool_doc.get("feed_raw_sha256","")))):
            raise RunnerError("legacy stage2 target-pool evidence malformed")
        evidence=pool_doc.get("candidates",[])
        if pool_doc.get("target_pool"):
            target=next((row for row in evidence if str(row.get("pool_address","" )).lower()==str(pool_doc["target_pool"]).lower()),None)
            if target is None: raise RunnerError("target_pool_evidence selection is absent from candidate registry")
        else: target=choose_target_pool(evidence)
        if str(config.get("target_pool",target["pool_address"])).lower()!=target["pool_address"].lower(): raise RunnerError("config target_pool differs from selected evidence")
        config["trusted_router_selectors"]=config.get("trusted_router_selectors",pool_doc.get("trusted_router_selectors",{})); trusted=config["trusted_router_selectors"]
        matching=[row for row in pool_doc.get("top_candidates",[]) if row.get("pool_address","").lower()==target["pool_address"].lower() and row.get("unique_tx_count",0)>=pool_doc.get("minimum_unique_tx_required",5) and {row.get("router_address"):[row.get("selector")]}==trusted and row.get("pool_registry_basis",{}).get("pair")=="WETH/USDG" and row.get("pool_registry_basis",{}).get("swap_topic","").lower()==SWAP_TOPIC and int(row.get("pool_registry_basis",{}).get("sample_topic_count",0))>0]
        if not matching: raise RunnerError("stage2 router/selector does not match sourced pool candidate")
    if args.r046_triggered_probe:
        config["pool_protocols"] = _pool_protocols_from_evidence(pool_doc, target)
    journal = AppendOnlyJournal(args.journal, args.task_run_id)
    try:
        ledger = validate_budget_ledger(args.budget_ledger, args.journal)
        own_ledger = summarize_r028_journal(args.journal)
        if ledger["cumulative_spent"] > Decimal("3") or ledger["today_spent"] > Decimal("1"):
            raise RunnerError("carry-in already exceeds R028 hard budget; signer must not load")
    except Exception:
        journal.append(nonce=config.get("starting_nonce", 0), status="NOT_SENT_DISCARDED",
                       result="budget gate failed before signer or send", errorclass="budget_gate")
        journal.close()
        raise
    journal.ledger_ready = True
    journal.cumulative_spent = ledger["cumulative_spent"] + own_ledger["cumulative_spent"]
    journal.today_trigger_count = own_ledger["today_trigger_count"]
    journal.prior_spent = ledger["today_spent"] + own_ledger["today_spent"]
    journal.clock_source_id = "CLOCK_MONOTONIC"
    journal.machine_id = os.uname().nodename
    journal = AsyncAppendOnlyJournal(journal)
    adapter = (_fake_deps or {}).get("adapter") if _fake_deps else None
    if adapter is None:
        adapter = R011CProductionAdapter(config)
    if args.scheduled_probe:
        scheduled = R028TriggerRunner(config, target["pool_address"], adapter, None, journal,
                                      max_triggers=args.max_triggers, scheduled_mode=True,
                                      clock=(_fake_deps or {}).get("clock", time.monotonic),
                                      sleep=(_fake_deps or {}).get("sleep", time.sleep),
                                      monotonic_ns=(_fake_deps or {}).get("monotonic_ns", time.monotonic_ns),
                                      results_path=args.results_output or Path(str(args.journal) + ".results.json"))
        try:
            results = scheduled.run_scheduled(args.seed,
                                              recording_manifest=lambda: _load_json(args.recording_manifest))
            _persist_results(args.results_output or Path(str(args.journal) + ".results.json"), results)
            print(json.dumps({"status": "COMPLETED", "sender_state": "ARMED_THEN_STOPPED",
                              "probe_count": len(results), "journal": str(args.journal)}, separators=(",", ":")))
            return 0
        finally:
            if hasattr(adapter, "close"):
                adapter.close()
            journal.close()
    if args.r046_triggered_probe:
        config["run_timeout_seconds"] = min(float(config.get("run_timeout_seconds", 600)), 600.0)
    client = (_fake_deps or {}).get("client") if _fake_deps else None
    lock_path = (_fake_deps or {}).get("lock_path") if _fake_deps else None
    provider = None
    try:
        from scripts.liq_wsnet.r028_feed_provider import build_feed_runner
        results_path = args.results_output or Path(str(args.journal) + ".results.json")
        feed_runner, provider = build_feed_runner(config, target.get("candidate_pools", target["pool_address"]), adapter, journal,
            client=client, lock_path=lock_path, max_triggers=args.max_triggers,
            results_path=results_path, r046_triggered_mode=args.r046_triggered_probe,
            seed=args.seed, r046_window=args.r046_window)
        try:
            provider.connect()
        except Exception:
            journal.append(nonce=config.get("starting_nonce", 0), status="NOT_SENT_DISCARDED",
                           result="feed connect failed before signer or send", errorclass="feed_connect")
            raise
        results = feed_runner.run()
        _persist_results(results_path, results)
        if args.r046_triggered_probe:
            from scripts.liq_wsnet.r046_triggered_mode import evaluate_results
            evaluation = evaluate_results(results)
            journal.append(nonce=max(0, config["starting_nonce"] + len(results) - 1), route="*",
                           status="ROUTE_RESULT", result="r046-coverage",
                           r046_coverage_status=evaluation["coverage_status"],
                           trigger_count=evaluation["trigger_count"], route_counts=evaluation["route_counts"],
                           canonical_swap_blocks=evaluation["canonical_swap_blocks"],
                           required_swap_blocks=evaluation["required_swap_blocks"],
                           included_in_total=evaluation["included_in_total"])
            print(json.dumps({"status": "COMPLETED", "mode": "r046_triggered_probe",
                              "sender_state": "ARMED_THEN_STOPPED", "trigger_count": len(results),
                              "route_counts": evaluation["route_counts"],
                              "canonical_swap_blocks": evaluation["canonical_swap_blocks"],
                              "coverage_status": evaluation["coverage_status"],
                              "included_in_total": evaluation["included_in_total"],
                              "fixture_scope": "FAKE_ONLY" if _fake_deps is not None else "runtime",
                              "journal": str(args.journal), "results": str(results_path)}, separators=(",", ":")))
            return 0 if evaluation["coverage_status"] == "PASS" else 2
        print(json.dumps({"status": "COMPLETED", "trigger_count": len(results),
                          "journal": str(args.journal), "results": str(results_path),
                          "pool": target["pool_address"]}, separators=(",", ":")))
        return 0
    finally:
        try:
            if provider is not None:
                provider.close()
        finally:
            try:
                if hasattr(adapter, "close"):
                    adapter.close()
            finally:
                journal.close()


def _utc_append(append):
    def wrapped(*args, **kwargs):
        now = datetime.now(timezone.utc)
        kwargs.setdefault("timestamp_utc", now.isoformat())
        kwargs.setdefault("utc_date", now.date().isoformat())
        return append(*args, **kwargs)
    return wrapped


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RunnerError as exc:
        print(json.dumps({"status": "UNKNOWN", "detail": str(exc)}), file=sys.stderr)
        raise SystemExit(2)
