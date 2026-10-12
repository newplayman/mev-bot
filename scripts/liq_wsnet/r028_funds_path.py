#!/usr/bin/env python3
"""R028 offline-only funds-path prototype. No key loading or network transport."""
from __future__ import annotations

import hashlib
import json
import queue
import threading
import os
import re
import fcntl
import gzip
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterable

SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class GateError(RuntimeError):
    pass


def choose_target_pool(evidence: Iterable[dict]) -> dict:
    """Choose only among evidence rows with authentic count/address/topic provenance."""
    valid = []
    for row in evidence:
        address = row.get("pool_address", "")
        if (isinstance(address, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", address)
                and row.get("pair") == "WETH/USDG" and row.get("swap_topic", "").lower() == SWAP_TOPIC
                and type(row.get("swap_count")) is int and row["swap_count"] > 0
                and type(row.get("sample_topic_count")) is int and row["sample_topic_count"] > 0
                and row.get("source_sha256") and row.get("sample_sha256") and row.get("source_path")):
            valid.append(row)
    if not valid:
        raise GateError("pool target UNKNOWN: no address/topic/count evidence")
    return max(valid, key=lambda row: row["swap_count"])


def build_pool_evidence(report_path: Path, topic_registry_path: Path, sample_capture_path: Path) -> list[dict]:
    report_path, topic_registry_path, sample_capture_path = map(Path, (report_path, topic_registry_path, sample_capture_path))
    report_raw = report_path.read_bytes()
    topic_raw = topic_registry_path.read_bytes()
    sample_raw = sample_capture_path.read_bytes()
    report = json.loads(report_raw)
    if report.get("lp_top20_fees_and_lvr", {}).get("status") != "COMPUTED_FROM_AUTHENTIC_LOGS":
        raise GateError("pool frequency report lacks authentic-log status")
    if SWAP_TOPIC.encode() not in topic_raw.lower():
        raise GateError("Swap topic absent from registry source")
    pools = report["lp_top20_fees_and_lvr"].get("ranked_top20_pools", [])
    allowed = {str(row.get("pool_address", "")).lower(): row for row in pools
               if row.get("pair") == "WETH/USDG" and type(row.get("swap_count")) is int}
    topic_hits = {}
    for line in sample_raw.splitlines():
        if not line:
            continue
        frame = json.loads(line)
        payload = frame.get("payload_json") or {}
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, list):
            continue
        for log in result:
            if (isinstance(log, dict) and isinstance(log.get("topics"), list) and log["topics"]
                    and str(log["topics"][0]).lower() == SWAP_TOPIC):
                address = str(log.get("address", "")).lower()
                topic_hits[address] = topic_hits.get(address, 0) + 1
    return [{"pool_address": address, "pair": "WETH/USDG", "swap_count": row["swap_count"],
             "swap_topic": SWAP_TOPIC, "sample_topic_count": topic_hits.get(address, 0),
             "source_path": str(report_path), "source_sha256": hashlib.sha256(report_raw).hexdigest(),
             "topic_source_path": str(topic_registry_path),
             "topic_source_sha256": hashlib.sha256(topic_raw).hexdigest(),
             "sample_path": str(sample_capture_path), "sample_sha256": hashlib.sha256(sample_raw).hexdigest()}
            for address, row in allowed.items() if topic_hits.get(address, 0) > 0]


def build_stage2_router_config(feed_raw_path: Path, pool_evidence: list[dict], template_path: Path,
                               config_out: Path, evidence_out: Path) -> dict:
    """Derive only observed router/selector/pool byte matches from local R029 feed frames."""
    from scripts.liq_wsnet.r028_feed_provider import signed_tx_fields
    from tools.r029_offline_decoder import stream_length_prefixed_frames, decode_single_frame

    feed_raw_path, template_path = Path(feed_raw_path), Path(template_path)
    digest = hashlib.sha256()
    with feed_raw_path.open("rb") as raw_file:
        for chunk in iter(lambda: raw_file.read(1024 * 1024), b""):
            digest.update(chunk)
    raw_sha = digest.hexdigest()
    template = json.loads(template_path.read_text(encoding="utf-8"))
    trusted_pools = {str(row["pool_address"]).lower(): row for row in pool_evidence
                     if row.get("pair") == "WETH/USDG" and row.get("swap_topic", "").lower() == SWAP_TOPIC
                     and int(row.get("sample_topic_count", 0)) > 0}
    counts: dict[tuple[str, str, str], dict] = {}
    seen_hashes = set()
    with gzip.open(feed_raw_path, "rb") as stream:
        for frame_index, frame in stream_length_prefixed_frames(stream):
            decoded = decode_single_frame(frame, frame_index)
            if decoded.decode_status != "SUCCESS":
                continue
            for message in decoded.messages:
                for tx in message.txs:
                    if tx.tx_hash in seen_hashes:
                        continue
                    seen_hashes.add(tx.tx_hash)
                    try:
                        to, calldata, _ = signed_tx_fields(tx.raw_bytes)
                    except (TypeError, ValueError):
                        continue
                    selector = calldata[:10].lower()
                    if not re.fullmatch(r"0x[0-9a-f]{8}", selector):
                        continue
                    for pool, basis in trusted_pools.items():
                        if pool[2:] not in calldata[2:].lower():
                            continue
                        key = (pool, to.lower(), selector)
                        row = counts.setdefault(key, {"unique_tx_count": 0, "tx_hashes": [], "sequences": []})
                        row["unique_tx_count"] += 1
                        if len(row["tx_hashes"]) < 5:
                            row["tx_hashes"].append(tx.tx_hash)
                            row["sequences"].append(message.sequence_number)
    ranked = []
    for (pool, router, selector), samples in counts.items():
        ranked.append({"pool_address": pool, "router_address": router, "selector": selector,
                       "unique_tx_count": samples["unique_tx_count"],
                       "sample_tx_hashes": samples["tx_hashes"][:5],
                       "sample_sequences": samples["sequences"][:5],
                       "pool_registry_basis": trusted_pools[pool]})
    ranked.sort(key=lambda row: (-row["unique_tx_count"], row["pool_address"], row["router_address"], row["selector"]))
    status = "PASS" if ranked and ranked[0]["unique_tx_count"] >= 5 else "UNKNOWN"
    report = {"status": status, "method": "unique_signed_tx_to_selector_calldata_contains_registry_pool",
              "claim": "feed calldata sampling proxy; not proof of successful swap or complete pool flow",
              "deviation": "calldata pool-byte match misses V2/V3 router calls that omit the pool address",
              "feed_raw_path": str(feed_raw_path), "feed_raw_sha256": raw_sha,
              "template_path": str(template_path), "template_sha256": hashlib.sha256(template_path.read_bytes()).hexdigest(),
              "minimum_unique_tx_required": 5, "unique_feed_tx_count": len(seen_hashes), "candidate_count": len(ranked),
              "top_candidates": ranked[:20]}
    report["candidates"] = [{**row, "router_match_count": sum(
        item["unique_tx_count"] for item in ranked if item["pool_address"] == row["pool_address"])}
        for row in pool_evidence]
    if status == "PASS":
        selected = ranked[0]
        report["target_pool"] = selected["pool_address"]
        report["trusted_router_selectors"] = {selected["router_address"]: [selected["selector"]]}
    Path(evidence_out).parent.mkdir(parents=True, exist_ok=True)
    Path(evidence_out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if status != "PASS":
        raise GateError("router-selector/pool statistics UNKNOWN; config not written")
    config = dict(template)
    config["target_pool"] = selected["pool_address"]
    config["trusted_router_selectors"] = report["trusted_router_selectors"]
    config["target_pool_evidence_path"] = str(Path(evidence_out))
    config["target_pool_evidence_sha256"] = hashlib.sha256(Path(evidence_out).read_bytes()).hexdigest()
    Path(config_out).parent.mkdir(parents=True, exist_ok=True)
    Path(config_out).write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return report


@dataclass(frozen=True)
class SeqBlockEvidence:
    seq: int
    block: int
    source: str
    tx_hash: str | None = None


class SeqBlockMapper:
    """Use only observed exact pairs; never assume one feed sequence per block."""
    def __init__(self, pairs: Iterable[SeqBlockEvidence]):
        self.pairs = {p.seq: p for p in pairs}
        self.block_to_seqs: dict[int, list[int]] = {}
        for p in self.pairs.values():
            self.block_to_seqs.setdefault(p.block, []).append(p.seq)

    def map(self, seq: int) -> int:
        if seq not in self.pairs:
            raise GateError("sequence-to-block mapping UNKNOWN")
        return self.pairs[seq].block


def recv_to_send_ns(recv_ns: int, decision_ns: int, sign_ns: int, send_ns: int) -> dict:
    if not (recv_ns <= decision_ns <= sign_ns <= send_ns):
        raise GateError("monotonic timing order invalid")
    return {"recv_to_decision_ns": decision_ns - recv_ns,
            "decision_to_sign_ns": sign_ns - decision_ns,
            "sign_to_send_ns": send_ns - sign_ns,
            "recv_to_send_ns": send_ns - recv_ns}


def plan_routes(*, eira_warm: bool, blockrazor_warm: bool, br_last_send_ns: int | None,
                now_ns: int, route_budget_ok: bool) -> tuple[str, ...]:
    if not route_budget_ok:
        raise GateError("budget or cumulative ledger UNKNOWN/over limit")
    if not eira_warm:
        raise GateError("EIRA socket is not warm")
    if not blockrazor_warm:
        raise GateError("BlockRazor socket is not warm")
    if br_last_send_ns is not None and now_ns - br_last_send_ns < 6_000_000_000:
        return ("eira_az3",)
    return ("eira_az3", "blockrazor_us")


class AppendOnlyJournal:
    """Durable audit facts only; does not accept signed bytes or credentials."""
    ALLOWED = {"RUN_PREFLIGHT", "RUN_START", "PENDING", "ROUTE_RESULT", "UNKNOWN", "CANONICAL_WINNER",
               "SETTLED", "NOT_SENT_DISCARDED", "RECONCILED_NOT_ONCHAIN", "COMPETITOR", "STOP", "INTENT", "SIGNED", "TRIGGER",
               "SEND_START", "ACK", "SKIPPED_THROTTLE", "RECEIPT", "ARMED", "TRIGGER_STALE",
               "CADENCE_WAIT", "SKIPPED_CADENCE", "CADENCE_RESUME", "EVALUATION_DELAY",
               "HEAD_GATE_PASS", "HEAD_GATE_PAUSE", "HEAD_GATE_UNKNOWN", "PRE_ARM_DRAIN"}

    def __init__(self, path: Path, run_id: str, *, reconcile_key: tuple[str, int] | None = None):
        if not SAFE_ID.fullmatch(run_id):
            raise GateError("unsafe run id")
        self.path, self.run_id = Path(path), run_id
        self._reconcile_key = reconcile_key
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        try:
            self.fd = os.open(self.path, flags, 0o600)
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._validate_existing(reconcile_key=reconcile_key)
        except GateError:
            if getattr(self, "fd", None) is not None:
                os.close(self.fd)
                self.fd = None
            raise
        except Exception:
            if getattr(self, "fd", None) is not None:
                os.close(self.fd)
                self.fd = None
            raise GateError("journal cannot be opened exclusively and safely") from None
        self.fsync_by_thread = {}
        self._fsync_lock = threading.Lock()
        os.fsync(self.fd)
        dfd = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    def _validate_existing(self, *, reconcile_key: tuple[str, int] | None = None):
        unresolved = set()
        terminal_keys = set()
        try:
            os.lseek(self.fd, 0, os.SEEK_SET)
            data = bytearray()
            while True:
                chunk = os.read(self.fd, 1024 * 1024)
                if not chunk:
                    break
                data.extend(chunk)
            records = [json.loads(line) for line in data.decode("utf-8").splitlines() if line]
            for row in records:
                key = (row["run_id"], row["nonce"])
                if row["status"] in {"SETTLED", "NOT_SENT_DISCARDED", "RECONCILED_NOT_ONCHAIN"}:
                    unresolved.discard(key)
                    terminal_keys.add(key)
                elif row["status"] in {"ARMED", "INTENT", "SIGNED", "PENDING", "SEND_START", "UNKNOWN",
                                        "CANONICAL_WINNER", "RECEIPT"}:
                    unresolved.add(key)
                # Cadence annotations are operational metadata, not nonce facts.
        except Exception:
            raise GateError("journal malformed; manual reconciliation required") from None
        finally:
            os.lseek(self.fd, 0, os.SEEK_END)
        if unresolved:
            if (reconcile_key is None or unresolved != {reconcile_key}
                    or reconcile_key in terminal_keys):
                raise GateError("journal has unresolved nonce/reservation; manual reconciliation required")
        elif reconcile_key is not None:
            raise GateError("reconciliation target is not an unresolved nonce")

    def append_reconciled_not_onchain(self, *, nonce: int, tx_hash: str, evidence: dict):
        """Append the sole terminal status that requires independent read-only proof."""
        endpoints = evidence.get("endpoints") if isinstance(evidence, dict) else None
        required = {"rh_official", "alchemy"}
        if (not isinstance(endpoints, dict) or set(endpoints) != required
                or evidence.get("status") != "PASS"
                or evidence.get("send_start_age_seconds", 0) < 120
                or evidence.get("recording", {}).get("tx_hash_or_sender_hit_count") != 0):
            raise GateError("RECONCILED_NOT_ONCHAIN requires validated evidence")
        recording = evidence.get("recording", {})
        files = recording.get("files")
        merged = recording.get("merged")
        policy = recording.get("coverage_policy")
        if (not isinstance(files, list) or not files
                or any(not item.get("path")
                       or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256", "")))
                       or type(item.get("row_count")) is not int or item["row_count"] <= 0
                       for item in files)
                or not isinstance(merged, dict)
                or type(merged.get("first_recv_wall_ns")) is not int
                or type(merged.get("last_recv_wall_ns")) is not int
                or merged["last_recv_wall_ns"] < merged["first_recv_wall_ns"]
                or merged.get("max_adjacent_gap_seconds", float("inf")) > 2.0
                or not isinstance(policy, dict) or not policy.get("start") or not policy.get("end")
                or policy.get("time_field") != "recv_wall_ns"
                or not evidence.get("send_start_utc")):
            raise GateError("RECONCILED_NOT_ONCHAIN recording/SEND_START evidence is incomplete")
        if not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash):
            raise GateError("reconciliation tx hash invalid")
        for proof in endpoints.values():
            if (proof.get("transaction", "missing") is not None
                    or proof.get("receipt", "missing") is not None
                    or proof.get("pending_nonce") != nonce or proof.get("latest_nonce") != nonce
                    or type(proof.get("block_number")) is not int
                    or not proof.get("query_utc")):
                raise GateError("RECONCILED_NOT_ONCHAIN endpoint evidence is incomplete")
        if self._reconcile_key != (self.run_id, nonce):
            raise GateError("reconciliation journal was not opened for this target")
        self._reconcile_append = True
        try:
            self.append("RECONCILED_NOT_ONCHAIN", nonce=nonce, tx_hash=tx_hash,
                        spend_usd="0", reconciliation_evidence=evidence)
        finally:
            self._reconcile_append = False

    def append(self, status: str, *, nonce: int, route: str = "*", tx_hash: str = "",
               spend_usd: str = "0", errorclass: str = "", **fields):
        if status not in self.ALLOWED:
            raise GateError("journal status not allowed")
        if status == "RECONCILED_NOT_ONCHAIN" and not getattr(self, "_reconcile_append", False):
            raise GateError("RECONCILED_NOT_ONCHAIN can only be written through reconciliation evidence")
        if any(k.lower() in {"raw", "raw_tx", "signature", "private_key", "token", "authorization"}
               for k in fields):
            raise GateError("sensitive journal field rejected")
        now = datetime.now(timezone.utc)
        row = {"run_id": self.run_id, "task_run_id": self.run_id, "status": status, "nonce": nonce,
               "route": route, "tx_hash": tx_hash, "spend_usd": str(spend_usd), "errorclass": errorclass,
               "timestamp_utc": now.isoformat(), "utc_date": now.date().isoformat(), **fields}
        try:
            payload = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()
            view = memoryview(payload)
            while view:
                view = view[os.write(self.fd, view):]
            os.fsync(self.fd)
            ident = threading.get_ident()
            with self._fsync_lock:
                self.fsync_by_thread[ident] = self.fsync_by_thread.get(ident, 0) + 1
        except Exception:
            raise GateError("journal durable flush failed; fail closed") from None

    def close(self):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


class AsyncAppendOnlyJournal:
    """Single FIFO writer for hot-path records; durable gates remain synchronous."""
    HOT = {"INTENT", "PENDING", "TRIGGER", "TRIGGER_STALE", "SEND_START", "ACK", "SKIPPED_THROTTLE",
           "CADENCE_WAIT", "SKIPPED_CADENCE", "CADENCE_RESUME", "EVALUATION_DELAY",
               "HEAD_GATE_PASS", "HEAD_GATE_PAUSE", "HEAD_GATE_UNKNOWN"}
    DRAIN = {"ARMED", "PRE_ARM_DRAIN", "NOT_SENT_DISCARDED", "RECONCILED_NOT_ONCHAIN", "UNKNOWN", "SETTLED", "CANONICAL_WINNER", "RECEIPT"}

    def __init__(self, journal, max_queue=512):
        self.journal = journal
        self.queue = queue.Queue(maxsize=max_queue)
        self.error = None
        self.closed = False
        self.caller_thread = threading.get_ident()
        self.worker = threading.Thread(target=self._run, name="r028-journal-writer", daemon=False)
        self.worker.start()

    def __getattr__(self, name):
        return getattr(self.journal, name)

    def caller_fsync_count(self):
        return self.journal.fsync_by_thread.get(self.caller_thread, 0)

    def all_fsync_count(self):
        with self.journal._fsync_lock:
            return sum(n for ident, n in self.journal.fsync_by_thread.items()
                       if ident != self.worker.ident)

    def _run(self):
        while True:
            item = self.queue.get()
            try:
                if item is None:
                    return
                args, kwargs = item
                if self.error is None:
                    self.journal.append(*args, **kwargs)
            except Exception as exc:
                self.error = exc
            finally:
                self.queue.task_done()

    def _check(self):
        if self.error is not None:
            raise GateError("asynchronous journal writer failed; fail closed") from self.error

    def append(self, *args, **kwargs):
        self._check()
        status = kwargs.get("status", args[0] if args else None)
        if status in self.DRAIN:
            self.flush()
        if status in self.HOT:
            try:
                self.queue.put_nowait((args, kwargs))
            except queue.Full:
                raise GateError("asynchronous journal queue full; fail closed") from None
            return
        self.journal.append(*args, **kwargs)

    def flush(self):
        self.queue.join()
        self._check()

    def close(self):
        if self.closed:
            return
        self.queue.join()
        self.closed = True
        self.queue.put(None)
        self.queue.join()
        self.worker.join()
        self.journal.close()
        self._check()


def campaign_budget(prior_settled: Decimal, prior_unknown_reserve: Decimal,
                    today_spend: Decimal, new_reserve: Decimal) -> None:
    if min(prior_settled, prior_unknown_reserve, today_spend, new_reserve) < 0:
        raise GateError("invalid budget ledger")
    if prior_unknown_reserve > 0:
        raise GateError("prior UNKNOWN reservation requires manual reconciliation")
    if today_spend + new_reserve > Decimal("1"):
        raise GateError("daily gas budget exceeds USD 1")
    if prior_settled + today_spend + new_reserve > Decimal("3"):
        raise GateError("cumulative budget through 2026-10-16 exceeds USD 3")


class PairLedgerMachine:
    """Offline reducer for mocked route outcomes; intentionally has no signer/transport."""
    def __init__(self, journal: AppendOnlyJournal):
        self.journal = journal

    def apply_mock_outcomes(self, nonce: int, route_hashes: dict[str, str], outcomes: dict[str, str],
                            spend_usd: str = "0") -> str:
        routes = tuple(route_hashes)
        if not routes or set(routes) != set(outcomes):
            raise GateError("mock outcome routes and hashes must match")
        if any(not re.fullmatch(r"0x[0-9a-fA-F]{64}", h) for h in route_hashes.values()):
            raise GateError("transaction hash schema invalid")
        if len(set(route_hashes.values())) != 1:
            raise GateError("paired routes must share one signed transaction hash")
        tx_hash = next(iter(route_hashes.values()))
        # This durable marker models the mandatory flush before any route send.
        self.journal.append("PENDING", nonce=nonce, route="*", tx_hash=tx_hash,
                            worst_reserve_usd=str(spend_usd))
        for route in routes:
            outcome = outcomes[route]
            if outcome not in {"ACK", "UNKNOWN", "CANONICAL", "LOSS_ACK"}:
                raise GateError("mock route outcome schema invalid")
            self.journal.append("ROUTE_RESULT", nonce=nonce, route=route, tx_hash=tx_hash,
                                result=outcome, spend_usd=spend_usd if outcome == "CANONICAL" else "0",
                                errorclass="timeout" if outcome == "UNKNOWN" else "")
        canonical = [route for route, value in outcomes.items() if value == "CANONICAL"]
        if len(canonical) > 1:
            self.journal.append("UNKNOWN", nonce=nonce, route="*", tx_hash=tx_hash,
                                errorclass="multiple_canonical_receipts")
            return "UNKNOWN"
        if any(value == "UNKNOWN" for value in outcomes.values()):
            self.journal.append("UNKNOWN", nonce=nonce, route="*", tx_hash=tx_hash,
                                errorclass="route_outcome_unknown")
            if canonical:
                self.journal.append("CANONICAL_WINNER", nonce=nonce, route=canonical[0], tx_hash=tx_hash)
            return "UNKNOWN"
        if len(canonical) != 1:
            self.journal.append("UNKNOWN", nonce=nonce, route="*", tx_hash=tx_hash,
                                errorclass="canonical_winner_missing")
            return "UNKNOWN"
        self.journal.append("CANONICAL_WINNER", nonce=nonce, route=canonical[0], tx_hash=tx_hash)
        self.journal.append("SETTLED", nonce=nonce, route="*", tx_hash=tx_hash, spend_usd=spend_usd)
        return "SETTLED"


def next_nonce_after(nonce: int, pair_status: str) -> int:
    if pair_status != "SETTLED":
        raise GateError("unsettled nonce cannot advance")
    return nonce + 1


def qualify_competitor(trigger_seq: int, observed: list[dict]) -> dict:
    later = [x for x in observed if type(x.get("seq")) is int and x["seq"] > trigger_seq
             and x.get("pool_touch") is True]
    if not later:
        raise GateError("same-pool competitor missing; outcome UNKNOWN")
    first = min(later, key=lambda x: x["seq"])
    return {"competitor_seq": first["seq"], "delta_seq": first["seq"] - trigger_seq,
            "causal_claim": "proxy_only"}


def sequence_for_transaction(tx_hash: str, feed_records: Iterable[dict]) -> int:
    matches = set()
    for row in feed_records:
        for tx in row.get("transactions") or []:
            if str(tx.get("tx_hash", "")).lower() == tx_hash.lower():
                seq = row.get("sequence")
                if type(seq) is int and seq > 0:
                    matches.add(seq)
    if len(matches) != 1:
        raise GateError("transaction-to-feed-sequence mapping UNKNOWN or ambiguous")
    return next(iter(matches))


def trigger_from_swap_log(log: dict, pool_address: str, feed_records: Iterable[dict]) -> dict:
    tx_hash = str(log.get("transactionHash", "")).lower()
    topics = log.get("topics")
    if (str(log.get("address", "")).lower() != pool_address.lower()
            or not isinstance(topics, list) or not topics
            or str(topics[0]).lower() != SWAP_TOPIC
            or not re.fullmatch(r"0x[0-9a-f]{64}", tx_hash)):
        raise GateError("trigger swap log lacks pool/address/topic/hash evidence")
    return {"trigger_seq": sequence_for_transaction(tx_hash, feed_records), "trigger_tx_hash": tx_hash,
            "pool_address": pool_address.lower(), "topic0": SWAP_TOPIC,
            "claim": "pool_swap_trigger_proxy"}


def block_position(block: dict, tx_hash: str) -> dict:
    txs = block.get("transactions")
    if not isinstance(txs, list):
        raise GateError("block transactions unavailable")
    matches = [(idx, tx) for idx, tx in enumerate(txs)
               if isinstance(tx, dict) and str(tx.get("hash", "")).lower() == tx_hash.lower()]
    if len(matches) != 1:
        raise GateError("transaction block position missing or ambiguous")
    idx, tx = matches[0]
    tx_index = tx.get("transactionIndex")
    try:
        canonical_index = int(tx_index, 16) if isinstance(tx_index, str) else int(tx_index)
    except (TypeError, ValueError):
        raise GateError("transactionIndex unavailable") from None
    if canonical_index != idx:
        raise GateError("transactionIndex disagrees with block ordering")
    return {"block_number": int(block["number"], 16), "block_hash": block["hash"].lower(),
            "transaction_index": canonical_index}


def sequence_delta(trigger_seq: int, our_seq: int) -> int:
    if min(trigger_seq, our_seq) <= 0:
        raise GateError("sequence delta requires positive observed values")
    return our_seq - trigger_seq


def main() -> int:
    print(json.dumps({"mode": "offline_prototype", "network": False, "key_read": False,
                      "signing": False, "broadcast": False, "pool_target": "requires evidence"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
